"""Events a log question asks for that no topic of service.TOPICS holds: a reboot, an SSH session, BGP, a full disk, a hardware fault; and two questions about
the log store itself (159 sweep, 12-29).

"esx08 재부팅 로그 찾아줘", "디스크 full 로그 있어?" and "ks-nsx9-edge-01 로그에 BGP down 있어?" showed the newest lines of everything, and "어제 root 로 SSH 접속한
사람 있어?" the errors of every host; no word said that the condition was dropped.

Not in TOPICS: the gateway asks topic_terms of pattern titles, and logs_incident of cause questions. Only a sentence that is plainly a request for these lines
is read here: with the event's own words out, nothing but names, periods and words of asking may be left. Any other word ("재부팅 방법", "재부팅 후 오류",
"SSH 접속 안 돼") keeps the reading it had.

The phrases are ones this repository can show: KB 317245 (what vmksummary, vobd and hostd write around a reboot) and the hints of patterns/*.json. What has no
known wording (a vCenter restart, a login that succeeded) is said not to be applied, never guessed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple

from .timewin import in_digits, object_name, other_words, without_periods


@dataclass(frozen=True)
class Event:
    label: str
    phrases: Tuple[str, ...] = ()       # a line holds any one of them; () where no wording is known
    both: str = ""                      # and this word too ("root")
    lines: bool = False                 # shown as lines at any level: they are INFO records, not error candidates
    said: str = ""                      # put beside the period, in the first line
    none: str = ""                      # said where no line was found
    first: bool = False                 # its lines are put before the analysis of every error, not in its place: no list of words holds every line of a fault
    patterns: Tuple[str, ...] = ()      # ids (or their beginnings) of packs' patterns whose lines are this event too, in whatever words


_ASKS_LOG = re.compile(r"로그(?!인)|기록|이력|내역|이벤트|(?<![가-힣])적(?=\s|이|은|$)|있|언제|(?<![a-z])logs?(?![a-z])", re.I)
_NOT = re.compile(r"말고|빼고|빼줘|뺀|제외|이외|외에|아닌|아니|않|없는|(?<![가-힣])(?:안|못)(?![가-힣])|(?<![a-z])(?:not|no(?!\s+space)|except|excluding|without|other\s+than)(?![a-z])", re.I)
# Plain words of asking that ask for something else than the lines. "해 줘" right behind the event is an order ("esx08 재부팅해줘").
_ELSE = re.compile(r"원인|이유|왜|분석|요약|추이|추세|그래프|차트|히트맵|순위|건수|갯수|개수|횟수|몇|얼마|통계|수치|비교|상위|하위|호스트별|종류|알림|알람|경보|평균|최대|최소|실패|지연|타임아웃|인증|메모리|네트워크"
                   r"|(?<![a-z])(?:how|why|count|number|trend|chart|graph|alerts?|alarms?)(?![a-z])", re.I)
# A part or a service named beside the event: other_words takes them for plain words, and "CPU 하드웨어 오류" would be answered without the CPU.
_OTHER_PART = re.compile(r"사용[률율량]|프로세서|스토리지|데이터스토어|드롭|커널|파드|포트|링크|인증서|디스크|(?<![a-z])(?:cpu|gpu|mem|memory|ram|disk|storage|network|nic|vsan|nfs|iscsi|nvme|scsi|psod|apd|pdl|ntp|oom|vmotion|hostd|vpxa|vpxd|vobd|fdm|vmkernel|kubelet|harbor|syslog)(?![a-z])", re.I)
_ORDER = re.compile(r"(?:재부팅|재시작|재기동|리부팅|리부트|접속|로그인)\s*(?:을|를)?\s*(?:좀\s*)?(?:해\s*(?:줘|주|봐|라|도)|시켜|하자|하고\s*싶)")
_BESIDE = re.compile(r"(?:적|사람|누가|누구|누군지|언제|시각|시간|시점|이벤트|줄|엣지|edges?|nodes?|노드|vcsa|manager|매니저|sddc|서비스|어플라이언스|인프라|장비|혹시|최신)(?:은|는|이|가|을|를|의|에서|에|만|도)?", re.I)
_ENDING = r"(?:한|된|됐던|했던|되었던|하는|되는|됐는지|했는지|됐었어|했었어|됐었는지|됐어|했어|되었어|됐나|했나|됐나요|했나요|됐었나요|했었나요|함|됨|ed|s)?(?![가-힣])"

_REBOOT = re.compile(r"(?:(?:재부팅|재기동|재시작|리부팅|리부트)|(?<![a-z])(?:reboot|restart))(?:이|가|을|를|은|는)?" + _ENDING, re.I)
_SSH = re.compile(r"(?<![a-z])ssh(?![a-z])\s*(?:로|으로|에|를)?\s*(?:접속|로그인|세션|접근|(?<![a-z])(?:logins?|sessions?)(?![a-z]))(?:\s*(?:시도|성공))?(?:이|가|을|를|은|는)?" + _ENDING, re.I)
_LOGIN = re.compile(r"로그인(?:\s*(?:시도|성공))?(?:이|가|을|를|은|는)?" + _ENDING)
_ROOT = re.compile(r"(?<![a-z0-9_.@-])root(?![a-z0-9_.@-])\s*(?:계정|사용자|유저|user)?\s*(?:으로|로|가|이|의)?(?![가-힣])", re.I)
_BGP = re.compile(r"(?<![a-z])bgp(?![a-z])\s*(?:피어|이웃|네이버|세션|(?:neighbou?r|peer|session)s?(?![a-z]))?(?:이|가|의|은|는)?\s*"
                  r"(?P<down>(?:down|다운|flap|플랩|끊김|끊긴|끊어진|끊겼던|단절|오류|에러|장애|errors?)(?![a-z]))?(?:이|가|을|를|은|는)?" + _ENDING, re.I)
_FULL = re.compile(r"(?<![a-z])no\s+space\s+left(?:\s+on\s+device)?(?![a-z])|(?<![a-z])disk\s*(?:is\s*)?full(?![a-z])"
                   r"|(?:디스크|파티션|데이터스토어|스토리지|볼륨|(?<![a-z])(?:disk|partition|datastore)(?![a-z]))\s*(?:공간|용량)?\s*(?:이|가)?\s*"
                   r"(?:full(?![a-z])|풀(?![가-힣])|꽉\s*(?:찬|참|찼던|찼어|차서|차)|가득\s*(?:찬|참|찼던|찼어|차)|부족한?|부족했던)(?:은|는|이|가|을|를)?(?![가-힣])", re.I)
_HARDWARE = re.compile(r"(?:하드웨어|(?<![a-z])hardware(?![a-z]))\s*(?:관련\s*)?(?:오류|에러|장애|고장|결함|문제|이상|(?<![a-z])(?:errors?|faults?|failures?)(?![a-z]))(?:이|가|을|를|은|는)?" + _ENDING, re.I)

BOOT_PHRASES = ("Host is rebooting", "Host is halting", "Host has booted", "file core dump found", "Power button pressed", "powered off through hostd",
                "esx.audit.host.poweroff.reason.unavailable")
# Wide on purpose: a line the analysis of everything showed must not be lost by asking for it (QA of 0b19a781). "99% full" is a vCenter's, "at or near capacity" a
# Windows disk's (event 2013), "database space exceeded" etcd's.
_FULL_PHRASES = ("No space left", "disk full", "is full", "out of space", "no more space", "not enough space", "insufficient space", "insufficient disk space", "low disk space", "low on disk space",
                 "out of disk space", "datastore full", "filesystem full", "file system full", "no free space", "database space exceeded", "at or near capacity", "transaction log for database", "Datastore usage on disk",
                 *(f"{n}% full" for n in range(80, 101)))
_FULL_PATTERNS = ("esxi.datastore_full", "vc.disk_full", "db.oracle_archiver")
_HARDWARE_PHRASES = ("MCE", "Machine Check", "Hardware Error", "EDAC", "CMCI", "Xid", "uncorrectable", "PFA", "IERR", "CATERR", "thermal trip", "FQX", "esx.problem.hardware",
                     "hardware failure", "hardware fault", "power supply", "PSU", "fan failed", "fan failure", "fan fault", "predictive", "drive failed", "drive failure", "drive fault", "bad block",
                     "PCIe error", "PCIe Bus Error", "fallen off the bus", "ECC", "DIMM", "logging limit")
_HARDWARE_PATTERNS = ("intel.", "xcc.", "esxi.mce", "nvidia.", "linux.io", "win.disk", "arista.env", "esxi.vsan_disk")
_DISK_PART = re.compile(r"(?:디스크|드라이브|(?<![a-z])(?:disks?|drives?)(?![a-z]))(?:의)?", re.I)
_DISK_PHRASES = ("PFA", "predictive", "I/O error", "bad block", "bad sector", "LSOM", "drive failed", "drive failure", "drive fault", "disk failed", "disk failure")
_DISK_PATTERNS = ("xcc.drive", "linux.io", "win.disk", "esxi.vsan_disk")
ESXI_REBOOT = "ESXi 재부팅"
# Whose restart is asked: only an ESXi host's is worded in KB 317245.
_NOT_A_HOST = re.compile(r"(?<![a-z])(?:vcenter|vcsa|nsx|sddc|edges?|vms?|avi|operations)(?![a-z])|엣지|v센터|브이센터|가상\s*머신|서비스|어플라이언스|매니저", re.I)
# "스토리지 끊긴 로그", "네트워크 단절 로그" (158 sweep, 12-29). The phrases are those of the topics APD and PDL and of the packs' esxi.vmfs_hb, esxi.path_dead,
# esxi.net_lost, esxi.nic_down and arista.link_down.
_LOST = r"\s*(?:와의|과의|의)?\s*(?:연결|접속|경로|링크|(?<![a-z])(?:connections?|paths?|links?)(?![a-z]))?\s*(?:이|가|을|를)?\s*" \
        r"(?:끊(?:긴|김|어진|어짐|겼던|겼어|겼나|겼는지)|단절(?:된|됐던|됐어)?|(?<![a-z])(?:lost|loss|disconnect(?:ed|s|ion)?)(?![a-z]))(?:이|가|을|를|은|는)?(?![가-힣])"
_STORAGE = re.compile(r"(?:스토리지|데이터스토어|(?<![a-z])(?:storage|datastore)(?![a-z]))" + _LOST, re.I)
_NETWORK = re.compile(r"(?:네트워크|네트웍|(?<![a-z])network(?![a-z]))" + _LOST, re.I)
_STORAGE_PHRASES = ("APD", "All Paths Down", "PDL", "Permanent Device Loss", "Lost access to volume", "Path redundancy", "state in doubt",
                    "Lost connection to server", "Lost connection to the server", "nfs: server", "nfs.server.disconnect")
_NETWORK_PHRASES = ("Lost network connectivity", "uplink redundancy", "Link is Down", "changed state to down")
# The topic "연결 끊김" that "스토리지 연결 끊김" names too, and its phrases: kept beside, so that no line it found is lost.
_DISCONNECT, _DISCONNECT_PHRASES = "연결 끊김", ("lost connection", "not responding", "disconnected")
# Topics of service.TOPICS that a BGP sentence also names by its own words ("BGP 끊김", "스위치 BGP 플랩"), and whose phrases are of something else.
_LESS_THAN_BGP = frozenset({"연결 끊김", "스위치 포트"})


def _alone(text: str, *shapes: "re.Pattern[str]") -> bool:
    """Whether the sentence is these words, names, a period and words of asking, and nothing more."""
    for shape in shapes:
        text = shape.sub(" ", text)
    return not _ELSE.search(text) and all(_BESIDE.fullmatch(w) for w in other_words(without_periods(text)))


def _only(text: str, *shapes: "re.Pattern[str]") -> bool:
    """_alone, and no part or service named beside the event."""
    left = text
    for shape in shapes:
        left = shape.sub(" ", left)
    return _alone(text, *shapes) and not _OTHER_PART.search(re.sub(r"(?<![a-z0-9])[a-z][a-z0-9.-]*\d[a-z0-9.-]*", " ", left, flags=re.I))


def event_of(request: str, topic: str = "", host: str = "", product_host: bool = False) -> Optional[Event]:
    """The event whose lines the sentence asks for, or None. `topic`: the topic of service.TOPICS it names already, `host`: the host read, `product_host`:
    that host was picked by a product word."""
    text = re.sub(r"\s{2,}", " ", request or "").strip()
    if len(text) > 200 or not _ASKS_LOG.search(text) or _NOT.search(text) or _ORDER.search(text):
        return None
    bgp = _BGP.search(text)
    if bgp and topic in _LESS_THAN_BGP | {""} and _only(text, _BGP, re.compile(r"스위치(?:의)?")):
        return Event("BGP", ("BGP", "bgpd"), lines=not any(m["down"] for m in _BGP.finditer(text)))
    for shape, label, phrases, patterns in ((_STORAGE, "스토리지 단절", _STORAGE_PHRASES, ("esxi.apd", "esxi.pdl", "esxi.vmfs_hb", "esxi.path_dead", "linux.multipath", "linux.nfs")),
                                            (_NETWORK, "네트워크 단절", _NETWORK_PHRASES, ("esxi.net_lost", "esxi.nic_down", "linux.link", "arista.link_down"))):
        if topic in ("", _DISCONNECT) and shape.search(text) and _only(text, shape):
            return Event(label, phrases + (_DISCONNECT_PHRASES if topic else ()), patterns=patterns)
    if topic:
        return None
    if _SSH.search(text) and _only(text, _SSH, _ROOT):
        return Event("SSH 접속", ("sshd",), both="root" if _ROOT.search(text) else "", lines=True,
                     said="; sshd 가 남긴 줄이며 접속 성공·실패로는 거르지 않음(success or failure not applied)")
    if _LOGIN.search(text) and _only(text, _LOGIN, _ROOT):
        word = "root 로그인" if _ROOT.search(text) else "로그인"
        return Event(word, said=f"; '{word}' 으로는 거르지 않음(not applied) -- SSH 접속은 'SSH 접속 로그' 로, 실패는 '로그인 실패 로그' 로 물으면 그 줄만 찾음")
    if _REBOOT.search(text) and _only(text, _REBOOT):
        if product_host or _NOT_A_HOST.search(re.sub(r"[a-z][a-z0-9.-]*\d[a-z0-9.-]*", " ", text, flags=re.I)):
            return reboot_of_another(text)
        return Event(ESXI_REBOOT, BOOT_PHRASES, lines=True,
                     none=" 재부팅 앞뒤의 줄은 원격 syslog 로 안 나갈 수 있음(may not be sent) -- 0줄만으로 재부팅이 없었다고 보지 말고 호스트 가동 시간(uptime)으로 확인하세요.")
    if _FULL.search(text) and not re.search(r"로그\s*(?:용\s*)?(?:디스크|파티션|볼륨|저장)|/var/log|/storage", text) and _only(text, _FULL):
        return Event("디스크 가득 참", _FULL_PHRASES, first=True, patterns=_FULL_PATTERNS)
    if _HARDWARE.search(text) and _only(text, _HARDWARE):
        return Event("하드웨어 오류", _HARDWARE_PHRASES, first=True, patterns=_HARDWARE_PATTERNS)
    if _HARDWARE.search(text) and _DISK_PART.search(text) and _only(text, _HARDWARE, _DISK_PART):
        return Event("디스크 하드웨어 오류", _DISK_PHRASES, first=True, patterns=_DISK_PATTERNS)
    return None


def reboot_of_another(request: str) -> Event:
    """The reboot of what is no ESXi host (an appliance, a VM): its lines have no wording known here, and those of KB 317245 found 0 of them."""
    word = _REBOOT.search(request).group(0)
    word = next((w for w in ("재부팅", "재기동", "재시작", "리부팅", "리부트") if w in word), word)
    return Event(word, said=f"; '{word}' 으로는 거르지 않음(not applied) -- 재부팅 줄은 ESXi 호스트의 것만 찾을 수 있음")


# --- the log store itself ------------------------------------------------
_ASKING = r"\s*(?:은|는|이|가|을|를)?\s*(?:(?:현재|지금)\s*)?(?:얼마(?:야|나|예요|인가요|인지|나\s*(?:돼|되나요|됩니까))?|며칠(?:이야|이지|이에요|인가요|인지)?|몇\s*일(?:이야|인가요)?|어떻게\s*(?:돼|되나요|됩니까)|뭐야)?" \
          r"\s*(?:알려\s*줘요?|알려\s*주세요|보여\s*줘요?|보여\s*주세요|확인해\s*줘|궁금해)?\s*[?.!~？]*\s*$"
_WHOSE = r"^\s*(?:(?:vcf\s*)?operations\s*for\s*logs\s*(?:의|에서|에)?\s*)?로그(?:는|를|가|의)?\s*"
_KEPT = re.compile(_WHOSE + r"(?:(?:보관|보존|저장)\s*(?:기간|일수)" + _ASKING +
                   r"|(?:며칠|몇\s*일|얼마나|얼마\s*동안|언제)(?:까지|동안|간|치)?\s*(?:보관|보존|저장)(?:돼|되나요|됩니까|해|하나요|하고\s*있어|되고\s*있어|되는지\s*알려\s*줘)?\s*[?.!~？]*\s*$)", re.I)
_FILLED = re.compile(_WHOSE + r"(?:저장소|저장\s*공간|스토리지|디스크|파티션)\s*(?:이|가|은|는|의)?\s*(?:(?:지금|현재)\s*)?(?:(?:얼마나|몇\s*%?)\s*(?:찼어|찼나요|찼는지|차\s*있어|남았어|남았나요|남아\s*있어|썼어|쓰고\s*있어|사용\s*중이야)"
                     r"(?:\s*(?:알려\s*줘|보여\s*줘))?\s*[?.!~？]*\s*$|(?:사용\s*(?:량|률|율)|남은\s*(?:공간|용량)|여유\s*(?:공간|용량)|용량)" + _ASKING + r")", re.I)


def store_reply(request: str) -> str:
    """What to say of a question about the log store's own settings and room, which this server does not read, or ""."""
    text = re.sub(r"\s{2,}", " ", request or "")
    if len(text) > 120:
        return ""
    if _KEPT.search(text):
        return ("로그 보관 기간(retention) 설정값은 이 서버가 읽지 않습니다(not read) -- VCF Operations for Logs 화면의 설정에서 확인하세요. "
                "바꾸는 방법은 '로그 보존 기간 변경 방법' 으로 물으면 문서에서 찾습니다.")
    if _FILLED.search(text):
        return ("로그 저장소의 사용량은 이 서버가 읽지 않습니다(not read) -- VCF Operations for Logs 화면에서 확인하세요. "
                "로그가 들어오는 양은 '로그 제일 많이 보내는 호스트' 로 볼 수 있습니다.")
    return ""


# --- now against the same time yesterday ----------------------------------
_YESTERDAY = re.compile(r"(?:(?<![가-힣])(?:지금|현재)\s*(?=어제))?(?<![가-힣])어제\s*(?:의\s*)?(?:이\s*시간|같은\s*시간|동\s*시간|이맘때)(?:대)?\s*(?:이랑|랑|와|과|하고|에|로그와|오류와)?\s*"
                        r"(?:대비|비교)\s*(?:해\s*서?|하면|한)?\s*(?:줘요?|주세요|봐\s*줘|알려\s*줘요?|알려\s*주세요|보여\s*줘요?|보여\s*주세요|어때)?")
_NOW = re.compile(r"(?<![가-힣])(?:지금|현재)(?:의)?(?![가-힣])")


def against_yesterday(request: str) -> str:
    """The sentence without "어제 같은 시간이랑 비교해줘", where that is all it asks beside its lines, or "". Read as it stood, "어제" was the period and the
    answer was all of yesterday (159 sweep, 12-29)."""
    text = re.sub(r"\s{2,}", " ", request or "").strip()
    if len(text) > 200 or _NOT.search(text) or len(_YESTERDAY.findall(text)) != 1:
        return ""
    rest = in_digits(" ".join(_NOW.sub(" ", _YESTERDAY.sub(" ", text)).split()))          # "지난 한 시간 …": the one period left
    return rest if re.search(r"오류|에러|로그|errors?|logs?", rest, re.I) and "어제" not in rest and _alone(rest) else ""


# --- one of the rows just shown -------------------------------------------
_NTH = {"첫": 1, "두": 2, "세": 3, "1": 1, "2": 2, "3": 3}
_OF_THE_ROWS = re.compile(r"^\s*(?:(?:그\s*중(?:에서?)?|거기서|위에서)\s*)?(?P<n>첫|두|세|[123])\s*번?째?\s*(?:거|것|꺼|패턴|오류|에러|줄|항목)?\s*(?:은|는|의|이|가)?\s*"
                          r"(?:원인(?:이|은)?\s*(?:뭐(?:야|예요|지|인가요|인지)?|무엇(?:이야|인가요|인지)|왜)?|왜\s*(?:그래|이래|나는\s*거야|나와|생겨|발생해))\s*(?:알려\s*줘요?|알려\s*주세요|설명해\s*줘)?\s*[?.!~？]*\s*$")


def row_asked(request: str) -> int:
    """1 to 3 where the sentence is only "첫 번째 거 원인이 뭐야?", else 0. "1 원인" and "두 원인" are no row: the ordinal needs its 번 or 째."""
    m = _OF_THE_ROWS.match(request or "")
    return _NTH[m["n"]] if m and re.search(r"(?:첫|두|세|[123])\s*(?:번|째)", request) else 0


# --- which hosts send more than before ------------------------------------
# "로그 급증한 호스트", "어제보다 로그 많아진 호스트", "로그가 갑자기 늘었는데 어디서 나는 거야?" showed the newest lines of everything (158 sweep, 12-29).
_THAN_YESTERDAY = re.compile(r"(?<![가-힣])(?:어제|전날|전일|하루\s*전)\s*(?:에\s*)?(?:보다|대비|에\s*비해(?:서)?)|(?<![a-z])(?:than|compared\s+to)\s+yesterday(?![a-z])", re.I)
_THAN = re.compile(r"보다|대비|비해|(?<![a-z])than(?![a-z])", re.I)
_GREW = re.compile(r"(?:(?:갑자기|급격히|급격하게|많이|더|확|크게|훨씬|부쩍)\s*)*(?:(?:급증|폭증|급등|증가)\s*(?:한|하는|했던|했어|했는데|했나|했는지|했다)?|(?:늘어|많아)\s*(?:난|나는|났는데|났어|났던|진|지는|졌는데|졌어|졌던)|늘(?:은|었는데|었어|었던|었는지))(?![가-힣])")
_LINES = re.compile(r"(?:(?:오류|에러)\s*)?(?:로그|오류|에러)\s*(?:의\s*)?(?:발생\s*)?(?:양|량|건수|수|줄\s*수|수집량|발생량)?\s*(?:이|가|은|는|을|를)?(?![가-힣])")
_WHICH_HOST = re.compile(r"(?:어느|어떤|무슨)?\s*(?:호스트|서버|장비|(?<![a-z])hosts?(?![a-z]))(?:들)?(?:에서|이|가|은|는|을|를)?\s*(?:가\s*)?(?:어디|뭐|누구)?(?:야|이야|지|예요|인가요|인지)?(?![가-힣])"
                         r"|어디(?:에서|서)?\s*(?:나는|나온|온|오는|생긴|발생한|늘어난|늘었)?\s*(?:거야|건지|거지|것인지|거예요|어|야|지|인지|인가요)?(?![가-힣])", re.I)


_SURGE_ASKING = re.compile(r"(?:최근|지금|현재|전체|모든|혹시|좀|목록|순위|있어|있나|있나요|있는지|뭐야|동안|(?:알려|보여|찾아|뽑아|확인해|말해)(?:줘요?|주세요|봐줘)?|줘요?|주세요|show|me|list|the|which)", re.I)


_TOP = re.compile(r"(?:상위\s*)?(?<![\w.])([1-9]|10)\s*(?:개|대|곳)(?!\s*(?:이상|이하|초과|미만|월))만?(?![가-힣])")


@dataclass(frozen=True)
class Surge:
    rest: str                           # the sentence with the comparison out: its period, and the word of error
    top: int                            # "급증한 호스트 3대": the rows asked for, 0 where none is said
    yesterday: bool                     # against the same hours of the day before, else against the stretch right before


def surge_asked(request: str) -> Optional[Surge]:
    """What is compared where the whole sentence asks which hosts' lines grew, or None."""
    text = re.sub(r"\s{2,}", " ", request or "").strip()
    if len(text) > 120 or _NOT.search(text) or not (_GREW.search(text) and _LINES.search(text)):
        return None
    rest = in_digits(_THAN_YESTERDAY.sub(" ", text))              # "지난 한 시간 … 어제보다": the one period, once the day compared with is out
    many = _TOP.search(rest)
    rest = _TOP.sub(" ", rest, count=1)
    where = _WHICH_HOST.search(rest)
    if not where or _THAN.search(rest):
        return None
    error = re.search(r"오류|에러", rest)
    rest = _WHICH_HOST.sub(" ", _GREW.sub(" ", rest))
    left = _LINES.sub(" ", rest)
    if any(not _SURGE_ASKING.fullmatch(w) for w in re.findall(r"[^\s,.?!~？]+", without_periods(left))):
        return None                                        # a host, a product, a topic, a cause: not counted here, so not taken
    return Surge(" ".join(f"{left} {'오류 ' if error else ''}로그".split()), int(many[1]) if many else 0, bool(_THAN_YESTERDAY.search(text)))


_HOST_AND = re.compile(r"(?:이랑|랑|와|과|하고|및|and|vs|호스트|서버|장비|둘|중|중에서?|의|에서|은|는|이|가|을|를|기록|줄|errors?|logs?)", re.I)


_A_HOST = re.compile(r"(?<![A-Za-z0-9_.-])(?:[A-Za-z][A-Za-z0-9.-]*\d[A-Za-z0-9.-]*|\d{1,3}(?:\.\d{1,3}){3})(?![A-Za-z0-9_-])(?:\s*(?:,|·|이랑|랑|와|과|하고|및|and(?![a-z])))?")


def without_hosts(request: str) -> str:
    """The sentence without the hosts it names and what joins them: "esx08 이랑 esx09 재부팅 로그" asks for the lines "재부팅 로그" does."""
    return " ".join(_A_HOST.sub(" ", request or "").split())


def uncounted(request: str) -> str:
    """The words of a count's sentence that are no host, no period, no "오류 로그" and no asking: a condition that the count would drop ("CPU 사용률", "경고"), or ""."""
    left = _LINES.sub(" ", without_periods(without_hosts(request)))
    return " ".join(w for w in re.findall(r"[^\s,·.?!~？]+", left) if not (_HOST_AND.fullmatch(w) or _SURGE_ASKING.fullmatch(w)))


# --- a sentence that leans on the one before ------------------------------
_SHOW = r"\s*(?:좀\s*)?(?:보여\s*줘요?|보여\s*주세요|알려\s*줘요?|알려\s*주세요|뽑아\s*줘|찾아\s*줘)?\s*[?.!~？]*\s*"
_THEN = r"\s*(?:(?:그럼|그러면|그리고|그중에서?|그\s*중에서?|아니)\s*)?"
_ONLY_THAT = re.compile(rf"{_THEN}(?P<what>\S+(?:\s+\S+){{0,3}}?)\s*(?:것|거|꺼)?\s*(?:만|은|는)\s*(?:요)?{_SHOW}", re.I)
_ONLY_WHY = re.compile(rf"{_THEN}(?:왜(?:\s*(?:그래|이래|그런\s*거야|그런\s*거지|그렇지))?|누가\s*(?:했어|그랬어|한\s*거야|한\s*거지|했는지)|원인은?|이유는?|몇\s*(?:건|개|줄)(?:이야|이지|인데|인가요)?){_SHOW}", re.I)


def leans_on_the_last(request: str, name: str = "") -> str:
    """What to say, in the first line, of a sentence that means nothing without the question before it ("에러만", "esx10 만", "그럼 어제는?", "왜?"), or "".

    Several people ask one server at a time and no id of the conversation arrives, so the last host and period kept here would be another person's. The sentence is
    read alone; "> 에러만" after vCenter's lines answered the errors of every host with only "전체 호스트" to tell it by (158 sweep, 12-29)."""
    text = re.sub(r"\s{2,}", " ", request or "").strip()
    if len(text) > 60:
        return ""
    host = object_name(text)
    period = error = False
    if not _ONLY_WHY.fullmatch(text):
        m = _ONLY_THAT.fullmatch(text)
        if not m:
            return ""
        rest = without_periods(m["what"])
        period = rest != m["what"]
        rest = " ".join(w for w in rest.split() if not object_name(w))
        if not re.fullmatch(r"(?:에러|오류|errors?)?\s*(?:것|거|꺼)?", rest, re.I):
            return ""
        error = bool(re.match(r"에러|오류|error", rest, re.I))
        if bool(host) + period + error > 1:
            return ""                                      # "esx10 오류만 보여줘" is a whole question
    lost = "·".join(w for w, said in (("호스트", host or name), ("기간", period), ("주제", False)) if not said)
    return f"; 앞 질문의 {lost}는 이어받지 않음(not carried over) -- 'esx08 지난 1시간 오류 로그' 처럼 한 문장으로 물어보세요"
