"""The time window a Korean or English sentence asks about, in KST.

Logs are stored in UTC epoch milliseconds; people ask in KST ("어젯밤",
"오늘 02시", "지난 6시간"). Every answer prints the window it used, so a
wrong reading shows instead of passing as "no errors".

Numbers that belong to a name are not periods: "esx08 시간 동기화" is not "the
last 8 hours", "vmnic1 일시적 다운" is not "the last day" (QA 2026-10-14). A
period number stands on its own -- not glued to letters before it.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Optional, Tuple

KST = dt.timezone(dt.timedelta(hours=9))
DAY = 86400 * 1000


def now_ms() -> int:
    return int(dt.datetime.now(tz=KST).timestamp() * 1000)


def kst(ms: int, short: bool = False) -> str:
    t = dt.datetime.fromtimestamp(ms / 1000, tz=KST)
    return t.strftime("%m-%d %H:%M") if short else t.strftime("%Y-%m-%d %H:%M KST")


def _ms(t: dt.datetime) -> int:
    return int(t.timestamp() * 1000)


def _day(today: dt.datetime, month: int, day: int, year: Optional[int] = None) -> Optional[dt.datetime]:
    try:
        d = today.replace(year=year or today.year, month=month, day=day)
    except ValueError:              # 2월 30일, 13월 -- not a date, and not a crash
        return None
    if year is None and d > today:
        d = d.replace(year=d.year - 1)
    return d


_NUM = r"(?<![0-9A-Za-z_.:/-])(\d+)\s*"
_UNITS = (("개월", 30 * DAY), ("달", 30 * DAY), ("주", 7 * DAY), ("일", DAY), ("시간", 3600_000),
          ("분", 60_000), ("months?", 30 * DAY), ("weeks?", 7 * DAY), ("days?", DAY),
          ("hours?", 3600_000), ("hrs?", 3600_000), ("min(?:ute)?s?", 60_000))
_HOUR = re.compile(r"(새벽|오전|오후|저녁|밤)?\s*(?<![0-9A-Za-z])(\d{1,2})\s*시(?!간)(?:\s*(\d{1,2})\s*분)?")
_PM = ("오후", "저녁", "밤")


def _night_or_day(hour: int, part: Optional[str], text: str, base: dt.datetime) -> dt.datetime:
    """The day and hour one clock time means. 어젯밤 11시 = yesterday 23:00, 어젯밤 8시 =
    yesterday 20:00, 어젯밤 2시 = today 02:00; otherwise 어제 shifts the day and
    오후/저녁/밤 add 12."""
    if "어젯밤" in text or "지난밤" in text:
        if hour >= 6:
            base -= dt.timedelta(days=1)
            if hour < 12:
                hour += 12
    else:
        if "어제" in text:
            base -= dt.timedelta(days=1)
        if part == "밤" and hour < 5:
            # "어제 밤 2시" is 02:00 after that evening, not 14:00 (QA 7c5bad6 M3).
            base += dt.timedelta(days=1)
        elif part in _PM and hour < 12:
            hour += 12
    return base.replace(hour=hour)


def _start_of_range(m, text: str, base: dt.datetime) -> dt.datetime:
    return _night_or_day(int(m.group(2)) % 24, m.group(1), text, base).replace(minute=int(m.group(3) or 0))


def _after(a: dt.datetime, m) -> dt.datetime:
    """The end of a range: the first time after the start that the second clock time can
    mean. Taking the first's 오후 blindly made "어제 밤 11시부터 1시까지" end at 13:00 and
    "어젯밤 2시~3시" start at 14:00 (QA 2026-10-17)."""
    hour, minute = int(m.group(2)) % 24, int(m.group(3) or 0)
    hours = [hour + 12] if (m.group(1) in _PM and hour < 12) else (
        [hour] if m.group(1) or hour >= 12 else [hour, hour + 12])
    cands = [a.replace(hour=h % 24, minute=minute) + dt.timedelta(days=d) for d in (0, 1) for h in hours]
    return min(c for c in cands if c > a)


def _clock(text: str, base: dt.datetime, now: Optional[dt.datetime] = None) -> Optional[Tuple[int, int, str]]:
    hours = list(_HOUR.finditer(text))
    if len(hours) >= 2 and re.search(r"부터|~|에서|from|-|–|〜", text[hours[0].end():hours[1].start()]):
        # "오늘 오전 9시부터 10시까지" was read as 9시 +-1h (100-question run, 2026-10-17):
        # a range of two clock times is that range.
        a = _start_of_range(hours[0], text, base)
        b = _after(a, hours[1])
        if now is not None and a > now and not re.search(r"오늘|today", text):
            # "오후 2시부터 4시" asked at 03:00 means yesterday afternoon.
            a, b = a - dt.timedelta(days=1), b - dt.timedelta(days=1)
        return _ms(a), _ms(b), "그 시간대"
    h = hours[0] if hours else None
    if not h:
        return None
    at = _start_of_range(h, text, base)
    # "오늘 9시부터" is 9:00 until now, "어제 18시까지" midnight until 18:00 -- not 9:00 +-1h (QA M3).
    tail = text[h.end():h.end() + 6]
    if now is not None and re.match(r"\s*(?:부터|이후|from|since)", tail) and at < now:
        return _ms(at), _ms(now), "그 시각부터 지금까지"
    if re.match(r"\s*(?:까지|이전|전까지|until)", tail):
        return _ms(at.replace(hour=0, minute=0)), _ms(at), "그 날 0시부터 그 시각까지"
    return _ms(at - dt.timedelta(hours=1)), _ms(at + dt.timedelta(hours=1)), "그 시각 앞뒤 1시간"


def parse_window(request: str, now: Optional[int] = None,
                 default_hours: int = 24) -> Tuple[int, int, str]:
    """(start ms, end ms, how it was read)."""
    text = (request or "").lower()
    end = now if now is not None else now_ms()
    t_end = dt.datetime.fromtimestamp(end / 1000, tz=KST)
    today = t_end.replace(hour=0, minute=0, second=0, microsecond=0)

    # Dates: ISO "2026-10-14 02:00", "10-14 02:00", "9월 21일 (부터 9월 23일까지)".
    # Slashes are left out: "포트 1/31", "디스크 2/3" are not dates.
    dates = []
    for m in re.finditer(r"(?<![\w.:/-])(?:(\d{4})-)?(\d{1,2})-(\d{1,2})(?![\d.:/-])"
                         r"(?:[ t]+(\d{1,2}):(\d{2}))?", text):
        d = _day(today, int(m.group(2)), int(m.group(3)), int(m.group(1)) if m.group(1) else None)
        if d is not None:
            dates.append((d, m.group(4), m.group(5)))
    for m in re.finditer(r"(?<![\w.])(\d{1,2})\s*월\s*(\d{1,2})\s*일", text):
        d = _day(today, int(m.group(1)), int(m.group(2)))
        if d is not None:
            dates.append((d, None, None))
    if len(dates) >= 2 and any(w in text for w in ("부터", "~", "에서", "from", "until", "까지")):
        a, b = sorted([dates[0][0], dates[1][0]])
        return _ms(a), _ms(b + dt.timedelta(days=1)), "그 기간"
    if dates:
        d, hh, mm = dates[0]
        if hh is not None:
            at = d.replace(hour=int(hh) % 24, minute=int(mm or 0))
            return _ms(at - dt.timedelta(hours=1)), _ms(at + dt.timedelta(hours=1)), "그 시각 앞뒤 1시간"
        clock = _clock(text, d, t_end)
        if clock:
            return clock
        return _ms(d), _ms(d + dt.timedelta(days=1)), "그날 하루"

    # "어제 14:00~15:00": a clock written with a colon is the same clock time. Without this the
    # range was not read and the whole of yesterday was searched (developer A, 2026-10-19). Dates
    # with a time ("10-14 02:00") were taken above.
    # Not after a letter, a dot or a dash: "10.0.0.1:22" and "vm-01:23" are an address and a name (QA M3).
    text = re.sub(r"(?<![A-Za-z0-9_.:\-])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])",
                  lambda m: f"{int(m.group(1))}시 {int(m.group(2))}분", text)
    # "어젯밤 2시", "오늘 새벽 3시", "어제 오후 6시": that hour, one hour either side.
    if any(w in text for w in ("어제", "어젯밤", "지난밤", "오늘", "새벽")):
        clock = _clock(text, today, t_end)
        if clock:
            return clock
    # A clock range with no day word ("오후 2시부터 4시 esx08") went to the default 24 hours;
    # a single bare "2시" stays unread (it is too often part of a name or a count).
    if len(_HOUR.findall(text)) >= 2:
        clock = _clock(text, today, t_end)
        if clock and clock[2] == "그 시간대":
            return clock

    # Durations: "지난 6시간", "1시간 30분", "2일 3시간", "최근 3개월". A date
    # that did not exist ("2월 30일") is not "the last 30 days".
    text = re.sub(r"\d{1,2}\s*월\s*\d{1,2}\s*일", " ", text)
    total, said = 0, []
    for unit, size in _UNITS:
        for m in re.finditer(_NUM + rf"({unit})(?![a-z])", text):
            if re.match(r"\s*(이상|넘|이내)", text[m.end():]):
                continue
            total += int(m.group(1)) * size
            said.append(m.group(0).strip())
    if total:
        return end - total, end, "지난 " + " ".join(said)
    if "어젯밤" in text or "지난밤" in text or "last night" in text:
        start = today - dt.timedelta(hours=6)            # 18:00 yesterday
        return _ms(start), _ms(today + dt.timedelta(hours=9)), "어젯밤(전날 18:00 ~ 오늘 09:00)"
    if "어제" in text or re.search(r"\byesterday\b", text):
        return _ms(today - dt.timedelta(days=1)), _ms(today), "어제 하루"
    if "오늘" in text or re.search(r"\btoday\b", text):
        return _ms(today), end, "오늘 0시부터"
    if "지난주" in text or "일주일" in text or re.search(r"\blast week\b", text):
        return end - 7 * DAY, end, "지난 7일"
    if any(w in text for w in ("방금", "지금", "현재", "최근")) or re.search(r"\b(recent|now)\b", text):
        return end - 3600 * 1000, end, "지난 1시간"
    return end - default_hours * 3600 * 1000, end, f"기본 {default_hours}시간(default)"


# Device, protocol and product words that look like a host name but are not
# one: "vmnic0", "Ethernet12", "XCC3", "Tier-0", "VCF9", "TLS1.2", "AS65001".
_NOT_A_HOST = re.compile(
    r"(vmnic|vmk|vmhba|vmxnet|nvme|ethernet|et|eth|ens|eno|port-channel|po|xcc|imm|tier-?|t|vcf|"
    r"tls|ssl|as|vlan|gen|pcie|x|v|ipv|sr|l|h|a|top|fqx\w*|xid|raid|vsan|esa|osa|ddr|gpu|cpu)"
    r"-?\d[\d.]*[a-z]?")
# Driver names: "지난 1시간 i40en 링크 다운 로그" searched hostname i40en, said
# 0 lines and pointed at syslog forwarding (QA 2026-10-16). A driver prints
# its own name in every line it writes (vmkernel: i40en: vmnic2: Link is
# Down), so the name is a phrase to find in the text (tech_terms). Ones
# without a digit (ixgben, lpfc ...) never read as a host, but are listed so
# that they are still searched as text.
_DRIVER = re.compile(
    r"i40en|i40e|icen|ixgben?|e1000e?|igbn|nmlx\d+(?:_\w+)?|mlx\d+\w*|bnxtnet|bnxtroce|nvmxnet\d|"
    r"lpfc|qlnativefc|qla\d+\w*|nvme_pcie|vmw_ahci|vmw_pvscsi|pvscsi|iavmd|ntg3|nenic|nfnic|"
    r"elxnet|lsi_mr3|lsi_msgpt3\d?|smartpqi")
# Words that only look like a host name (k8s, log4j, sha256, vsphere8). They
# are not hosts, but not body phrases either: the line about them rarely
# carries the word itself -- a required "sha256" narrowed "vCenter sha256
# 인증서 오류 로그" to nothing (QA round 2, 2026-10-16). NTP is not here:
# "ntp01" is an NTP server's host name, and a bare "ntp" has no digit, so it
# never reads as one; required as text it lost every ntpd/chronyd line.
_NAME_LIKE = re.compile(r"k8s|k3s|log4j\d?|sha\d+|md5|vsphere\d+|p2v|v2v|w2k\d+")
# A file name or a version is not a host: vmkernel.log, vpxd.cfg, 8.0.2, tls1.2.
_FILE_EXT = re.compile(r"log|conf|cfg|json|ya?ml|xml|ini|txt|csv|gz|tgz|zip|tar|bak|sh|py|"
                       r"ova|ovf|iso|vmx|vmdk|crt|pem|key|csr|out|err|html?")
# One token of a name: the lookahead also refuses "." followed by more of a
# name, so "ntp01" is never taken out of "ntp01.rainbow.lab" (QA round 2).
_END = r"(?![a-z0-9_-]|\.[a-z0-9])"


def tech_terms(request: str) -> Tuple[str, ...]:
    """Driver names, event IDs and vendor domains in the sentence, to be
    searched in the log text."""
    low = (request or "").lower()
    host = object_name(request)
    words = re.findall(r"(?<![a-z0-9_.-])([a-z][a-z0-9_]*)" + _END, low)
    # The host the sentence names is searched as the host; also wanting it in
    # the text would keep only lines that print their own name.
    out = [w for w in words if _DRIVER.fullmatch(w) and w != host and not host.startswith(w + ".")]
    # An event ID or a vendor domain is printed in the line itself (vobd:
    # esx.problem.storage.connectivity.lost: ..., lcm: Failed to connect to
    # depot.broadcom.com), on whichever host hit it -- so it is the phrase to
    # find, read on every host (QA round 3, 2026-10-16).
    # Same rule as for drivers: the named host is never also a required phrase
    # ("esx.corp.local 로그" wanted its own name in the text, final review).
    out += [w for w in _dotted(low) if (_EVENT_ID.fullmatch(w) or _vendor_domain(w)) and w != host]
    return tuple(dict.fromkeys(out))


def _dotted(low: str):
    """Dotted words (a.b.c), not taken out of a longer name or an e-mail
    address: after '@' is the user's domain, not a host or a phrase."""
    return re.findall(r"(?<![a-z0-9_.@-])([a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)+)(?![a-z0-9_-])", low)


# First labels of names written in a dotted namespace, not DNS: vCenter/ESXi
# event IDs (esx.problem.*, vob.*, vprob.*, vim.fault.*), Java and vAPI names
# (java.lang.*, com.vmware.*), config keys (config.vpxd.*) and service names
# (applmgmt.service.status). Without a digit in the first label, the old rule
# read "esx.problem.storage.connectivity.lost" as a host, searched that
# hostname, found 0 lines and blamed syslog forwarding (QA round 3).
_NAMESPACE = frozenset((
    "esx", "vob", "vobd", "vprob", "vim", "vmware", "vapi", "vpxd", "hostd", "vmkernel", "vmfs",
    "config", "applmgmt", "vami", "lcm", "psod", "nsx", "vc", "vsan", "cis", "sso"))
# Reverse-DNS namespaces: never the start of a host name.
_REVERSE_DNS = frozenset(("com", "org", "net", "io", "java", "javax"))
# A namespace word may still start a real FQDN (nsx.corp.local, vc.rainbow.lab
# are plausible appliance names); a DNS suffix as the last label tells them
# apart -- no event ID or config key ends in "local" or "lab".
_DNS_SUFFIX = frozenset((
    "local", "lab", "labs", "lan", "corp", "internal", "intranet", "intra", "home", "arpa", "test",
    "example", "localdomain", "domain", "private", "com", "net", "org", "io", "kr", "jp", "us", "uk",
    "de", "cn"))
# Vendor and update sites: an operator asks "depot.broadcom.com 연결 실패" about
# the URL the lines carry, never about a host that sends syslog.
_VENDOR_DOMAINS = ("broadcom.com", "vmware.com", "vmware.org", "vmware.net", "nvidia.com",
                   "lenovo.com", "microsoft.com", "windowsupdate.com", "redhat.com", "ubuntu.com",
                   "photonos.org", "github.com", "docker.io", "docker.com")
# Dotted IDs that are printed verbatim in the log text: event IDs and Java
# throwables. Config keys and service names are not here: the line about them
# rarely spells the key, and a required phrase would narrow to nothing (as
# "sha256" did, see _NAME_LIKE).
_EVENT_ID = re.compile(r"(?:esx|vob|vprob)\.[a-z0-9_.-]+|(?:vmware\.)?vim\.fault\.[a-z0-9_]+"
                       r"|(?:java|javax)\.[a-z0-9_.]*(?:error|exception)")


def _vendor_domain(word: str) -> bool:
    return any(word == d or word.endswith("." + d) for d in _VENDOR_DOMAINS)


def _host_like(word: str) -> bool:
    labels = word.split(".")
    if re.search(r"\d", labels[0]):
        # esx08, ks-nsx9-edge-01, esx08.rainbow.lab -- unless a device,
        # protocol, driver or product word (vmnic0, TLS1.2, i40en, VCF9).
        return not (_NOT_A_HOST.fullmatch(word) or _DRIVER.fullmatch(word) or _NAME_LIKE.fullmatch(word)
                    or re.fullmatch(r"[a-z]\d", word))
    # No digit in the first label: a host only as an FQDN (vcsa.corp.local,
    # nsx-mgr.corp.local). "vcsa.corp.local 로그 보여줘" read every host (QA
    # round 2). Two dots, a letters-only last label, not a file name, not a
    # dotted namespace name (event ID, Java class, config key) and not a
    # vendor site (see _NAMESPACE, _VENDOR_DOMAINS).
    if labels[0] in _REVERSE_DNS or _vendor_domain(word):
        return False
    if labels[0] in _NAMESPACE and labels[-1] not in _DNS_SUFFIX:
        return False
    return (len(labels) >= 3 and re.fullmatch(r"[a-z]{2,}", labels[-1]) is not None
            and not _FILE_EXT.fullmatch(labels[-1])
            and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", x) for x in labels))


def object_name(request: str) -> str:
    """A host-like name in the sentence (esx08, ks-nsx9-edge-01, vc01.lab.local,
    vcsa.corp.local, 10.0.0.15). Pure: the gateway calls it too, to tell
    whether a cause question names a target."""
    low = (request or "").lower()
    ip = re.search(r"(?<![\d.])((?:\d{1,3}\.){3}\d{1,3})(?![\d.])", low)
    if ip:
        return ip.group(1)
    # ASCII boundaries, not \w: Hangul is \w, so "esx09의 로그" found no name and
    # the search ran over every host (lab 2026-10-16).
    for m in re.finditer(r"(?<![a-z0-9_.-])([a-z][a-z0-9-]*(?:\.[a-z0-9-]+)*)(?![a-z0-9_-])", low):
        word = m.group(1)
        # administrator@corp.example.local: the account's SSO/AD domain, not a
        # host. Only a digit-free dotted name -- root@esx08 still names esx08.
        if m.start() and low[m.start() - 1] == "@" and "." in word and not re.search(r"\d", word.split(".")[0]):
            continue
        if _host_like(word):
            return word
    return ""
