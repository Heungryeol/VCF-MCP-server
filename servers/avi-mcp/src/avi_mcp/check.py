"""Avi answers that read more than one inventory: the fleet summary, one service's check, pool members.

The gateway's main-issues and cause answers (issues.py, incident.py) and the operator's "VIP 10.0.0.10 접속이 안 돼"
need more than one table: is the VS up, which service engines carry it and are they connected, on which host, are
the pool's servers up, what has Avi alerted about them. Each answer here is still one tool call; behind it a few
read-only GETs, each failure said as "읽지 못함" in its own line -- never filled in (the server's rule 1).

Shapes read (Avi API guide; every field is optional here -- a field that is not there is "읽지 못함", never a fault):
  VsInventory.runtime.vip_summary[].service_engine[]   {uuid | url, primary, standby, connected}
  ServiceEngine.config.host_ref                         the ESXi host the engine runs on (vCenter clouds)
  GET /api/pool?fields=name,servers,uuid                servers[] {ip.addr, port, hostname, enabled}
  GET /api/pool/{uuid}/runtime/server                   [{server_ip.addr, port, hostname, oper_status}]

Every answer is fitted to AVI_MAX_RESPONSE_CHARS as the whole JSON payload on the wire (indent 2, as test_avi.py
measures): the rows that matter (not UP) come first, a table loses rows from its end and says how many ("…외 N"), and
the fields the gateway reads (problems, members, engines) carry the rows shown plus the whole count (#930 review P1-1,
P2-1).
"""
from __future__ import annotations

import asyncio
import base64
import json
import math
import re
from itertools import zip_longest as _zip_longest
from typing import Any, Callable, Dict, List, Optional, Tuple

from .api_client import AviError

# "Avi 상태 요약", "Avi 문제점 정리해줘", "Avi 전체 현황", "Avi overview": the whole controller, not one kind's table.
# Only without a kind noun and without an object name -- "Avi VS 목록 정리해줘", "web-vs 상태 정리해줘" stay (#930 P3-4).
SUMMARY = re.compile(r"요약|종합|정리|전반|전체\s*(?:상태|현황|점검)|(?<![a-z])(?:summary|summari[sz]e|overview)(?![a-z])", re.I)
KIND_NOUN = re.compile(r"가상\s*서비스|virtual\s*services?|(?<![\w-])vs(?![\w-])|(?<![\w-])vips?(?![\w-])|"
                       r"서비스\s*엔진|service\s*engines?|(?<![\w-])ses?(?![\w-])|(?<![가-힣])풀(?![이어었렸])|pools?\b|"
                       r"멤버|members?\b|알림|알람|경보|alerts?\b|alarms?\b", re.I)
# A past time: the summary reads the state now and says so (#930 P3-5).
TIME_WORD = re.compile(r"어제|그제|지난\s*(?:주|달|번|밤)|지난주|지난달|오전|오후|새벽|(?<![a-z])(?:yesterday|last\s+(?:week|night|month))(?![a-z])", re.I)
# One service checked end to end: "VIP 10.0.0.10 접속이 안 돼", "web-vs 연결 안 됨 원인", "web-vs 점검해줘".
CHECK = re.compile(r"접속|연결\s*(?:이|은|가)?\s*(?:안|불가|실패|끊|문제|오류|에러|확인)|통신|점검|진단|원인|왜|"
                   r"(?<![a-z])(?:unreachable|reachable|connect(?:s|ed|ion|ivity)?|reach|check|troubleshoot|why)(?![a-z])", re.I)
# A pool's servers one by one, not its UP/total count: "web-pool 멤버 상태", "app-pool 서버 중 다운된 거".
MEMBER = re.compile(r"멤버|members?\b|(?:풀|pool)\s*서버|백엔드|backends?\b|real\s*servers?|서버\s*(?:목록|상태|별|중)", re.I)
IPV4 = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?!\.?\d)")

OPER_KO = {"OPER_UP": "UP", "OPER_DOWN": "DOWN", "OPER_DISABLED": "비활성", "OPER_INACTIVE": "비활성",
           "OPER_INITIALIZING": "초기화 중", "OPER_UNAVAIL": "사용 불가", "OPER_PARTITIONED": "분리됨",
           "OPER_RESOURCES": "자원 부족", "OPER_PROCESSING": "처리 중", "OPER_UNUSED": "미사용"}
# States that are no fault: a pool no VS uses, a disabled object (#930 P3-3).
QUIET = {"UP", "비활성", "미사용"}
# Checked services and pools at most; more names than this are said, not read (each costs a few GETs).
MAX_CHECK = 3
MAX_POOLS = 6
# A members answer that goes on: a server not UP shown ahead of its place comes once more in its place on a later page.
AGAIN_IN_PLACE = "UP 아닌 서버는 앞에서 먼저 보였습니다 — 이어지는 쪽은 풀·서버 순서라 제 자리에서 한 번 더 나옵니다"
# ... and the last line of one that goes on with no mark (a long pool name at a low cap): nothing after it to ask for.
NO_MORE_HERE = "여기서 더 이어 볼 수 없습니다(상한) — 풀 이름이 길어 다음 쪽을 이을 자리 표식이 들어가지 않습니다"
# ... said short where the whole line would take the room of the page's only row (#1106 QA r1 Q1: a row before a note).
NO_MORE_SHORT = "여기서 더 이어 볼 수 없습니다(상한)"


# A word negated in its clause asks for something else ("점검 말고 목록만", "요약 말고 VS 목록", "점검 필요 없어").
# Not "not"/"cannot" before the word: "I cannot connect to VIP …" is the check itself (#930 P3-6).
_NOT_AFTER = re.compile(r"^[^,.?!]{0,10}?(?:말고|빼고|제외|없이|아니(?:라|고)|필요\s*없|안\s*해도|except)", re.I)
_NOT_BEFORE = re.compile(r"(?:except|other\s*than|without)\s*$", re.I)
# "do not / don't / no need to" negate a request ("don't check web-vs"), never a symptom ("clients don't connect to VIP …"
# is the fault itself, #930 review r3 P2-2): only before the request verbs.
_DONT = re.compile(r"(?:do\s*not|don'?t|no\s*need\s*to)\s*$", re.I)
_REQUEST_VERB = re.compile(r"^(?:check|troubleshoot|summary|summari[sz]e|overview)$", re.I)


def said(rx: "re.Pattern[str]", text: str) -> bool:
    """True when the pattern appears at least once not negated around it."""
    for m in rx.finditer(text or ""):
        before = text[max(0, m.start() - 14):m.start()]
        if _NOT_AFTER.search(text[m.end():m.end() + 16]) or _NOT_BEFORE.search(before):
            continue
        if _REQUEST_VERB.match(m.group(0)) and _DONT.search(before):
            continue
        return True
    return False


def ips_in(text: str) -> List[str]:
    """Addresses standing alone ("vs-10.1.1.1" is a name, a version number is no address)."""
    if re.search(r"버전|version", text or "", re.I):
        return []
    # "VIP10.0.0.10" glued to the word VIP is still the address -- not "web-vip10.0.0.10", a name (#933 review P3-1).
    # A number right after a product word is its version ("VCF 9.0.1.0", "NSX 4.2.1.0", "Avi 22.1.6.1"; #933 review P2-1).
    t = text or ""
    return [m.group(1) for m in IPV4.finditer(t)
            if (not re.search(r"[\w-]$", t[:m.start()]) or re.search(r"(?<![\w-])vip$", t[:m.start()], re.I))
            and not _is_version(t[:m.start()], m.group(1))]


# A product whose version reads like an address. Avi's own name is also said before a VIP ("Avi 10.0.0.10 접속 안 돼"), so
# after Avi/ALB only Avi's own release shape counts as a version (22.1.6.1, 31.1.1.0, 32.1.3.0: 2x/3x, a one-digit minor).
# Operators name the product in full ("vCenter Server 8.0.3.0", "NSX Manager 4.2.1.0", "VCF Operations 9.0.1.0", "ESXi 호스트
# 8.0.3.0"): one such word between the product and the number is still a version, else the summary turns into an empty
# VIP filter (#933 review r3 P2). An allow-list, so "NSX 쪽 VIP 10.0.0.10" stays an address. Korean words may be glued
# ("NSX매니저 4.2.1.0", #934 r1 P2). No "버전": ips_in already returns nothing for a sentence that says it.
# Up to three such words ("vCenter Server Appliance 8.0.3.0", "Aria Operations for Networks 6.14.0.0", "NSX Edge 4.2.1.0"
# read as an empty VIP filter -- review #934 r1-r2 P3); still an allow-list, and a one-digit major only.
# English "Host"/"Node" and two Korean words ("vCenter 서버 어플라이언스", "NSX 엣지 매니저") as well (#938 review r1 P3-2).
# The boundary stays the one-digit major: a one-digit public address after these names ("NSX Edge 1.1.1.1") reads as a
# version (#938 review r1 P3-1, as #933 r3 P3).
_PRODUCT_WORD = (r"(?:(?:\s+(?:server|appliance|manager|operations|for|logs|networks|ops|automation|orchestrator|edge|host|node))"
                 r"{1,3}|(?:\s*(?:서버|매니저|호스트|환경|엣지|노드|어플라이언스)){1,2})?")
_VERSION_BEFORE = re.compile(r"(?<![a-z])(?:vcf|cloud\s+foundation|nsx(?:-t)?|esxi?|vcenter|vsphere|sddc(?:\s*manager)?|vks|vvf"
                             r"|aria|photon)" + _PRODUCT_WORD + r"\s*v?$", re.I)
# "Avi Controller 31.1.1.0", "NSX Advanced Load Balancer 31.1.1.0" (#934 r1 P2) -- still only Avi's release shape, so
# "Avi Controller 10.0.0.10" stays an address.
_AVI_BEFORE = re.compile(r"(?<![a-z])(?:avi|alb|advanced\s+load\s+balancer)(?:\s+controller|\s*컨트롤러)?\s*v?$", re.I)
_AVI_RELEASE = re.compile(r"^[23]\d\.\d\.\d{1,2}\.\d{1,4}$")


# The words an operator puts between the controller word and its address (#959 A-06, #976 review): "Avi 컨트롤러 IP 1.2.3.4",
# "컨트롤러 주소 1.2.3.4", "컨트롤러 주소는 1.2.3.4", "컨트롤러인 1.2.3.4", "컨트롤러(1.2.3.4)", "컨트롤러: 1.2.3.4", "controller IP:
# 1.2.3.4", "컨트롤러 IP 는 1.2.3.4" (a spaced particle, as this repo writes them), an address in brackets or quotes. An
# allow-list: "컨트롤러 말고 1.2.3.4" or "컨트롤러 뒤의 1.2.3.4" names another address and gets no hint.
_CONTROLLER_BEFORE = re.compile(
    r"(?:(?<![\w-])(?:avi|alb)\s*|(?<![\w-]))(?:controller|컨트롤러)(?:인|의)?"
    r"(?:\s*(?:ip|address|addr|주소|아이피)(?:\s*(?:는|가))?)?"
    r"\s*[(:=\[\"'“‘]?\s*$", re.I)


def controller_ips(text: str) -> List[str]:
    """Addresses right after a controller word ("Avi 컨트롤러 192.168.1.5") -- possibly the controller's own; "no such VIP"
    alone left the operator stuck (#959 A-02, #931 review). Each address is judged at its own position (A-06: `t.find`
    looked at the first place a repeated or prefix-sharing address appeared -- "…1.50 말고 컨트롤러 …1.5")."""
    t = text or ""
    found = []
    for m in IPV4.finditer(t):
        ip = m.group(1)
        if ip in found or ip not in ips_in(t):
            continue
        if _CONTROLLER_BEFORE.search(t[:m.start()]):
            found.append(ip)
    return found


def controller_hint(ips: List[str], host: str = "") -> str:
    """The hint for an address that may be the controller's. When it is the configured controller's own address
    (`AVI_HOST`, scheme and port stripped) the hint says so instead of "if" (#959 A-06)."""
    own = configured(host)
    def maybe(addresses: List[str]) -> str:
        # The address is named: with a VIP in the same sentence "그 주소" read as either (#1057 QA P3-1).
        # Three at most: the not-found answer has no cap of its own and listed every address twice (#1072 review P3-3).
        said = ", ".join(addresses[:3]) + (f" 등 {len(addresses)}개" if len(addresses) > 3 else "")
        if not addresses:
            return CONTROLLER_HINT
        return CONTROLLER_HINT.replace("그 주소가", (f"{said} {_after(said, '이', '가')}" if len(addresses) <= 3 else f"{said}가"), 1)
    if own and own in ips:
        text = (f"{own} {_after(own, '은', '는')} 이 연결이 붙어 있는 Avi 컨트롤러의 주소입니다 -- 컨트롤러 상태는 "
                "\"Avi 상태 요약해줘\" 로 물어보세요.")
        # A three-node cluster: AVI_HOST is the cluster's address and the sentence also names a node ("컨트롤러 10.0.0.5
        # 랑 컨트롤러 10.0.0.6") -- the node kept only the pool-member advice (#959 A-06b ①).
        rest = [ip for ip in ips if ip != own]
        return text + (" " + maybe(rest) if rest else "")
    return maybe(ips)


def _after(said: str, closed: str, open_: str) -> str:
    """The particle after an address read aloud: its last digit 0 1 3 6 7 8 ends in a consonant (영 일 삼 육 칠 팔)
    (#1057 QA r2 P3-a: "10.1.1.1 가"). / Korean particle by the last digit's reading."""
    return closed if said and said[-1] in "013678" else open_


def configured(host: str) -> str:
    """The configured controller's address without scheme, port or path ("" for none). / AVI_HOST bare."""
    return re.sub(r"^\w+://", "", host or "").split("/")[0].split(":")[0]


CONTROLLER_HINT = ("그 주소가 Avi 컨트롤러 자신의 주소라면 \"Avi 상태 요약해줘\" 로 물어보세요 -- 이 연결은 설정된 컨트롤러 하나에 붙어 있어 "
                   "컨트롤러를 주소로 고르지 않습니다.")
CONTROLLER_NEXT = "Avi 상태 요약해줘"


def _is_version(before: str, number: str) -> bool:
    # VCF/NSX/ESXi/vCenter/Aria/Photon/VKS majors are one digit (9.0.1.0, 4.2.1.0, 8.0.3.0): "NSX 10.0.0.10 VIP 접속 안 돼"
    # is an address after the product's name (#933 review r2 P1). The boundary: a one-digit public address after a product
    # word ("NSX 8.8.8.8") reads as a version -- Avi VIPs in a VCF lab sit in 10/172/192 (#933 review r3 P3).
    return bool((_VERSION_BEFORE.search(before) and re.match(r"^\d\.", number))
                or (_AVI_BEFORE.search(before) and _AVI_RELEASE.match(number)))


# An object name: ASCII letters, digits and . _ - only -- Hangul is a particle glued on ("web-pool의", #930 P1-2).
_NAME = r"[A-Za-z0-9_.-]"
POOL_NAME = re.compile(rf"(?<!{_NAME})([A-Za-z]{_NAME}*(?:pool){_NAME}*|pool[-_]{_NAME}+)(?!{_NAME})", re.I)
OBJECT_NAME = re.compile(rf"(?<!{_NAME})([A-Za-z]{_NAME}*[-_]{_NAME}+)(?!{_NAME})")
# A hyphenated word in a summary sentence: only these keep it a summary (an allow-list, docs/KOREAN-PHRASING-CHECKLIST.md
# rule 1) -- the product's names, the controller's own host, a few plain English words. Any other name ("web-vs01",
# "shop-frontend", "web01-https") is an object the summary would not answer for (#930 review r3 P2-1, N-1 before it).
# The controller's host: a name with avi/alb and ctl/ctrl/controller in it, a number or a domain after ("ks-avi-ctl-01",
# "avi-ctl01.corp.local") -- not every "*-ctl" ("billing-controller" may be a VS, #932 review P3-a).
_SUMMARY_WORD = re.compile(r"^(?:nsx-?alb|avi-?alb|avi-?lb|nsx-?avi|load-?balancers?|e-?mail|read-?only|one-?page|high-?level|"
                           r"pre-?check|post-?check|change-?window|high-?severity|vcf-?\d+(?:\.\d+)*|vsphere-?\d+(?:\.\d+)*|"
                           # avi/alb as their own part ("navigation-controller", "gravity-ctrl" are no controller), a number or a domain after the
# controller word only (#932 review r2 P3-3).
r"(?:[a-z0-9]+[-_.])*(?:avi|alb)(?:[-_.][a-z0-9]+)*?[-_.]?(?:ctl|ctrl|controller)(?:[-_]?\d+)?(?:\.[a-z0-9-]+)*)$", re.I)


def names_an_object(text: str) -> bool:
    return any(not _SUMMARY_WORD.match(m.group(1)) for m in OBJECT_NAME.finditer(text or ""))


# `name` words that are the product, not an object: name="Avi" or "NSX-ALB" asks of the whole controller (r3 P3-5).
_PRODUCT_NAME = re.compile(r"^(?:vmware\s*)?(?:avi|alb|nsx[-\s]?alb|avi[-\s]?lb|avi\s*load\s*balancer|load\s*balancer|로드\s*밸런서|"
                           r"nsx\s*advanced\s*load\s*balancer|avi\s*networks|avi\s*vantage)"
                           r"(?:\s*(?:controller|컨트롤러))?$", re.I)
_PARTICLE = re.compile(r"\s*(?:의|에서|에|은|는|이|가|을|를|으로|로)$")


def clean_name(name: str) -> str:
    """The object name the model gave, without a Hangul particle glued on ("app1100-pool의") and without the product's own
    name (r3 P3-5)."""
    n = (name or "").strip()
    m = re.match(rf"^({_NAME}+)\s*[가-힣]+$", n)
    n = m.group(1) if m else n
    # A particle after a spaced product name ("NSX ALB의", "Avi Controller 의") -- #932 review r2 P3-5.
    bare = _PARTICLE.sub("", n) if _PRODUCT_NAME.match(_PARTICLE.sub("", n)) else n
    return "" if _PRODUCT_NAME.match(bare) else n


def asks_summary(text: str, name: str = "") -> bool:
    # An address asks of one service, never the whole controller (#932 review r4 P2-2: "10.0.0.10 상태 요약해줘").
    return (said(SUMMARY, text) and not KIND_NOUN.search(text or "") and not (name or "").strip()
            and not names_an_object(text) and not ips_in(text))


def asks_check(text: str, name: str = "") -> bool:
    """A check needs a target: a name or a VIP. "접속 안 돼" alone has nothing to look at."""
    return said(CHECK, text) and bool((name or "").strip() or ips_in(text))


def asks_members(text: str, name: str = "") -> bool:
    """Servers one by one. Without a pool named, the pools with a server down come first (ranked by the inventory)."""
    return said(MEMBER, text)


def _g(obj: Any, *path: str, default: Any = None) -> Any:
    for key in path:
        if not isinstance(obj, dict):
            return default
        obj = obj.get(key)
    return default if obj is None else obj


def ref_uuid(ref: Any) -> str:
    """"https://ctl/api/pool/pool-1#web-pool" -> "pool-1"; {"uuid": ...} -> its uuid."""
    if isinstance(ref, dict):
        return str(ref.get("uuid") or ref_uuid(ref.get("ref") or ref.get("url")) or "")
    if not isinstance(ref, str) or not ref:
        return ""
    return ref.split("#", 1)[0].rstrip("/").rsplit("/", 1)[-1]


def ref_name(ref: Any) -> str:
    if isinstance(ref, dict):
        return str(ref.get("name") or ref_name(ref.get("ref") or ref.get("url")) or "")
    if not isinstance(ref, str):
        return ""
    return ref.split("#", 1)[1] if "#" in ref else ""


def oper(obj: Any) -> str:
    raw = _g(obj, "oper_status", "state", default="")
    return OPER_KO.get(raw, raw.replace("OPER_", "") if raw else "-")


def reason(obj: Any) -> str:
    r = _g(obj, "oper_status", "reason", default=[])
    if isinstance(r, list):
        r = "; ".join(str(x) for x in r if x)
    return str(r or "")[:100]


def _rows(data: Any) -> List[Dict[str, Any]]:
    if isinstance(data, dict):
        data = data.get("results", data.get("servers", []))
    return [r for r in (data or []) if isinstance(r, dict)]


def member_rows(pool: str, runtime: Any, config_servers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per server. The runtime answer says the state; the config is the fallback (state unknown)."""
    rows = []
    for r in _rows(runtime):
        ip = _g(r, "server_ip", "addr") or _g(r, "ip_addr", "addr") or _g(r, "ip", "addr") or "-"
        # No oper_status is no state read: "?", never a server down (#932 review note; header rule above).
        state = oper(r) if _g(r, "oper_status", "state") else "?"
        rows.append({"pool": pool, "member": f"{ip}:{r.get('port')}" if r.get("port") else ip, "ip": ip,
                     "host": r.get("hostname") or "-", "state": state, "reason": reason(r)})
    if rows:
        return rows
    for s in config_servers:
        ip = _g(s, "ip", "addr") or "-"
        rows.append({"pool": pool, "member": f"{ip}:{s.get('port')}" if s.get("port") else ip, "ip": ip,
                     "host": s.get("hostname") or "-", "state": "비활성" if s.get("enabled") is False else "?",
                     "reason": ""})
    return rows


def se_info(item: Dict[str, Any]) -> Dict[str, Any]:
    cfg, rt = item.get("config") or {}, item.get("runtime") or {}
    return {"uuid": item.get("uuid") or cfg.get("uuid") or "", "name": cfg.get("name") or "-", "state": oper(rt),
            "connected": rt.get("se_connected"), "host": ref_name(cfg.get("host_ref")) or ref_uuid(cfg.get("host_ref")) or "-",
            "reason": reason(rt)}


def vs_engines(item: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """The engines a VS is placed on, from its runtime VIP summary; None when the answer has no such field at all --
    that is "읽지 못함", not "no engine" (#930 review P2-3)."""
    rt = item.get("runtime") or {}
    summaries = rt.get("vip_summary")
    vips = summaries if isinstance(summaries, list) else [summaries] if isinstance(summaries, dict) else []
    if not any(isinstance(v, dict) and "service_engine" in v for v in vips):
        return None
    seen, out = set(), []
    for vip in vips:
        for se in (vip.get("service_engine") or []) if isinstance(vip, dict) else []:
            uid = ref_uuid(se)
            if uid and uid not in seen:
                seen.add(uid)
                out.append({"uuid": uid, "primary": se.get("primary"), "standby": se.get("standby"),
                            "connected": se.get("connected")})
    return out


def yes_no(v: Any) -> str:
    return "-" if v is None else ("예" if v else "아니오")


def table(rows: List[Dict[str, Any]], cols: List[Tuple[str, str]]) -> str:
    def cell(v: Any) -> str:
        return "-" if v is None else str(v).replace("|", "/").replace("\n", " ")[:80]
    head = "| " + " | ".join(t for _k, t in cols) + " |"
    sep = "|" + "|".join("---" for _ in cols) + "|"
    return "\n".join([head, sep] + ["| " + " | ".join(cell(r.get(k)) for k, _t in cols) + " |" for r in rows])


def _rank(row: Dict[str, Any]) -> int:
    """0 not UP, 1 unknown, 2 the rest."""
    state = row.get("state")
    return 1 if state == "?" else (2 if state in QUIET else 0)


def bad_first(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Not-UP rows first, then unknown, then the rest -- the cut takes from the end (#930 P1-1)."""
    return sorted(rows, key=_rank)


# ---- The members table from a row on (#959 A-01: "나머지 보여줘" past the rows one answer carries) ----------------------
#
# This server keeps no memory of what it showed. The caller says where the last answer stopped -- the last row shown,
# by the pool's name and the server's "address:port" -- in a mark at the end of the same question, and the answer goes
# on from the row after it. The mark is the gateway's to write (it keeps the place with the conversation); a model that
# copies `more.after` into the mark gets the same answer.
#
# What a row's place is. The first answer shows the rows that matter first (bad_first): part "N" -- not UP, then
# unknown -- and after them part "A", the rest in the order read (pool by pool, each pool's servers as the controller
# lists them). A place in A says: every row up to here in the order read has been shown, and so has every row that was
# not UP. From there the answer goes on IN THE ORDER READ and leaves no row out -- so a server that was not UP in the
# first answer comes once more where it stands, and one that went down in between is not skipped (the count alone,
# "from the 16th on", would skip or repeat rows whenever a state changed between the two answers). A place in N (more
# rows not UP than one answer holds) goes on with the rest of N and then all of A from its start.
MEMBERS_AFTER = re.compile(r"\s*\[avi-members-after ([A-Za-z0-9_-]*)\]")


def after_token(part: str, pool: str, member: str, index: Optional[int] = None, rank: int = 2,
                pools: Optional[Dict[str, Any]] = None) -> str:
    """The place of one shown row: `part` "N" or "A", the row's pool and "address:port", its place in the order read
    (used only when the row is gone when asked again; None when the caller does not know it), in N its rank, and --
    only where the answer chose some of more pools than it shows (MAX_POOLS) -- which: {"n": how many pools there were,
    "idx": the chosen ones' places in the name order}. The choice puts pools with a server down first, so it is the
    state's; the answer that goes on reads the same pools in the same order whatever the state is then (#1094 QA F2)."""
    raw = json.dumps([part, pool, member, index, rank] + ([pools] if pools else []), ensure_ascii=False, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def split_after(request: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    """(the question without the mark, the place it names). None: no mark. {}: a mark that cannot be read -- the answer
    then starts from the top and says so, never guesses a place."""
    m = MEMBERS_AFTER.search(request or "")
    if not m:
        return request, None
    clean = MEMBERS_AFTER.sub(" ", request).strip()
    try:
        text = m.group(1)
        got = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)).decode("utf-8"))
        part, pool, member, index, rank = got[:5]
        if part not in ("N", "A") or not isinstance(pool, str) or not isinstance(member, str) or not member or len(got) > 6:
            return clean, {}
        index = index if type(index) is int else None      # a place outside its pool's rows is none (members_from)
        chosen = got[5] if len(got) == 6 else None
        if chosen is not None and not (isinstance(chosen, dict) and type(chosen.get("n")) is int
                                       and isinstance(chosen.get("idx"), list) and chosen["idx"]
                                       and all(type(j) is int and 0 <= j < chosen["n"] for j in chosen["idx"])):
            return clean, {}
        return clean, {"part": part, "pool": pool, "member": member, "index": index, "rank": 1 if rank == 1 else 0,
                       "pools": chosen}
    except Exception:  # noqa: BLE001 - any text can stand in the mark
        return clean, {}


def members_from(rows: List[Dict[str, Any]], after: Optional[Dict[str, Any]]) -> Tuple[List[Tuple[str, int, Dict[str, Any]]], str, bool]:
    """`rows` (in the order read) as the answer shows them from `after` on -- each (part, place in the order read, row)
    -- what to say when the place could not be used ("" otherwise), and whether the answer goes on from a place (False:
    the whole table, bad_first -- no `after`, or one that could not be used)."""
    based = list(enumerate(rows))
    front = sorted(((i, r) for i, r in based if _rank(r) < 2), key=lambda x: (_rank(x[1]), x[0]))
    whole = [("N", i, r) for i, r in front] + [("A", i, r) for i, r in based if _rank(r) == 2]
    if after is None:
        return whole, "", False
    if not after:
        return whole, "이어 볼 자리를 읽지 못해 처음부터 보였습니다", False
    said, gone = "", False
    at = next((i for i, r in based if r.get("pool") == after["pool"] and r.get("member") == after["member"]), None)
    if at is None:
        # The server the answer stopped at is not in the list now. Its place stands for it only inside its own pool's
        # rows -- the rows after it moved up by one, so the next is AT its place, not after it (#1094 QA F1). A pool
        # that is not in this answer, or a place outside that pool's rows, is no place: from the top, said (QA F3).
        mine = [i for i, r in based if r.get("pool") == after["pool"]]
        if not mine:
            return whole, f"이어 볼 자리의 풀({after['pool']})이 지금 답에 없어 처음부터 보였습니다", False
        if after["index"] is None or not mine[0] <= after["index"] <= mine[-1] + 1:
            return whole, f"이어 볼 자리의 서버({after['member']})가 지금 목록에 없어 처음부터 보였습니다", False
        at, gone = after["index"], True
        said = f"이어 볼 자리의 서버({after['member']})가 지금 목록에 없어 그 자리({at + 1}번째)부터 보였습니다"
    if after["part"] == "A":
        return [("A", i, r) for i, r in based[at if gone else at + 1:]], said, True
    rest = [(i, r) for i, r in front if (_rank(r), i) >= (after["rank"], at + (0 if gone else 1))]
    held = {i for i, _r in rest}
    return [("N", i, r) for i, r in rest] + [("A", i, r) for i, r in based if i not in held], said, True


class Table:
    """One table of an answer: its rows (already ordered), columns and unit; `n` is how many are shown."""

    def __init__(self, rows: List[Dict[str, Any]], cols: List[Tuple[str, str]], unit: str, n: Optional[int] = None,
                 title: str = ""):
        self.rows, self.cols, self.unit, self.title = rows, cols, unit, title or cols[0][1]
        self.n = len(rows) if n is None else min(n, len(rows))

    def text(self) -> str:
        if not self.rows:
            return ""
        out = table(self.rows[:self.n], self.cols) if self.n else ""
        cut = len(self.rows) - self.n
        if cut > 0:
            # A table folded to no row still says which table it was (r3 P3-2); 건 takes 은, the others 는.
            josa = "은" if self.unit == "건" else "는"
            out += ("\n" if out else "") + (f"…외 {cut}{self.unit}{josa} 줄였습니다(상한)." if self.n
                                              else f"({self.title} {cut}{self.unit}{josa} 상한으로 줄였습니다.)")
        return out


def wire(payload: Dict[str, Any]) -> int:
    return len(json.dumps(payload, ensure_ascii=False, indent=2))


def fit(svc, head: List[str], tables: List[Table], tail: List[str],
        extra: Callable[[List[Table], int], Dict[str, Any]], lines: Optional[List[str]] = None) -> Dict[str, Any]:
    """The payload as full as fits the cap on the wire. In order: the largest shown table gives up a row at a time; then
    the notes from the end (the last note -- what was not looked at -- stays) folded into "…외 N개"; then the verdict
    `lines` from the end (never the first). The head's first line always stays. `extra(tables, verdict_shown)` makes the
    other fields from what is shown (#930 review R-1)."""
    cap = svc.config.max_response_chars
    lines = list(lines or [])
    keep_tail, keep_lines = len(tail), len(lines)

    def build() -> Dict[str, Any]:
        shown_lines = lines[:keep_lines] + ([f"…외 {len(lines) - keep_lines}건"] if keep_lines < len(lines) else [])
        notes = tail[:max(0, keep_tail - 1)] + ([f"(노트 {len(tail) - keep_tail}개 줄임)"] if keep_tail < len(tail) else []) \
            + (tail[-1:] if tail else [])
        parts = ["\n".join(head + (["\n".join(shown_lines)] if shown_lines else []))] + [t.text() for t in tables if t.rows] \
            + (["\n".join(f"- {x}" for x in notes)] if notes else [])
        return dict(extra(tables, keep_lines), reply="\n\n".join(p for p in parts if p))
    out = build()
    while wire(out) > cap:
        if any(t.n for t in tables):
            max(tables, key=lambda t: t.n).n -= 1
        elif keep_tail > 1:
            keep_tail -= 1
        elif keep_lines > 1:
            keep_lines -= 1
        else:
            break
        out = build()
    return out


class Reader:
    """The few reads the answers below share. Each returns (rows, count, error-text); nothing raises past here."""

    def __init__(self, service):
        self.svc = service

    async def inventory(self, path: str, params: Optional[Dict[str, Any]] = None, pages: int = 5):
        try:
            items, count = await self.svc._read(path, dict({"include_name": "true", "page_size": 200}, **(params or {})), pages)
            return items, count, ""
        except AviError as e:
            return [], 0, self.svc.why(e, path)

    async def one(self, path: str, params: Optional[Dict[str, Any]] = None):
        try:
            return await self.svc.client.get(path, params or {}), ""
        except AviError as e:
            return None, self.svc.why(e, path)

    async def members(self, pool_item: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
        uid = pool_item.get("uuid") or _g(pool_item, "config", "uuid") or ""
        name = _g(pool_item, "config", "name") or pool_item.get("name") or uid or "-"
        servers = _g(pool_item, "config", "servers", default=[]) or pool_item.get("servers") or []
        if not uid:
            return member_rows(name, [], servers), ""
        data, err = await self.one(f"/api/pool/{uid}/runtime/server", {"include_name": "true"})
        rows = member_rows(name, data or [], servers)
        if err:
            err = (f"풀 {name} 멤버 상태 읽지 못함({err}) — 설정의 서버만 표시(상태 ?)" if rows
                   else f"풀 {name} 멤버 읽지 못함({err})")
        return rows, err


def _used(svc) -> Dict[str, Any]:
    return {"version": svc.client.version or "", "tenant": svc.config.tenant}


async def summary(svc, request: str = "") -> Dict[str, Any]:
    """The controller at a glance: not-UP services, pools with a server down, engines not UP or disconnected, high alerts.

    `problems` lists the ones shown for the gateway's main-issues answer, `problem_count` all of them, and `complete`
    is False whenever an inventory was not read or read only in part (#930 review P2-2)."""
    rd = Reader(svc)
    (vs, vs_n, vs_e), (pools, pool_n, pool_e), (ses, se_n, se_e), (alerts, _an, al_e) = await asyncio.gather(
        rd.inventory("/api/virtualservice-inventory"), rd.inventory("/api/pool-inventory"),
        rd.inventory("/api/serviceengine-inventory"), rd.inventory("/api/alert", {"sort": "-timestamp", "page_size": 100}, 1))
    problems: List[Dict[str, Any]] = []
    lines: List[str] = []
    partial = []

    def part(n: int, got: List[Any], what: str) -> str:
        if len(got) < n:
            partial.append(what)
            return f" — {n}개 중 {len(got)}개만 읽음"
        return ""
    if vs_e:
        lines.append(f"- 가상 서비스: 읽지 못함 ({vs_e})")
    else:
        bad = [i for i in vs if oper(i.get("runtime")) not in QUIET and _g(i, "config", "enabled", default=True) is not False]
        off = sum(1 for i in vs if _g(i, "config", "enabled", default=True) is False)
        for i in bad:
            problems.append({"kind": "가상 서비스", "name": _g(i, "config", "name") or "-", "state": oper(i.get("runtime")),
                             "why": reason(i.get("runtime"))})
        lines.append(f"- 가상 서비스 {vs_n}개 중 UP 아님 {len(bad)}개" + (f" (꺼 둔 것 {off}개 제외)" if off else "")
                     + part(vs_n, vs, "가상 서비스"))
    if pool_e:
        lines.append(f"- 풀: 읽지 못함 ({pool_e})")
    else:
        hurt = 0
        for i in pools:
            rt = i.get("runtime") or {}
            total, up, state = rt.get("num_servers"), rt.get("num_servers_up"), oper(rt)
            short = isinstance(total, int) and isinstance(up, int) and up < total
            # A pool no VS uses, a disabled one, or one with no state read is no fault by itself (#930 P3-3).
            if (state not in QUIET and state != "-") or (short and state != "미사용"):
                hurt += 1
                problems.append({"kind": "풀", "name": _g(i, "config", "name") or "-", "state": state,
                                 "why": (f"서버 UP {up}/{total}" if isinstance(total, int) and isinstance(up, int) else "")
                                        + (f"; {reason(rt)}" if reason(rt) else "")})
        lines.append(f"- 풀 {pool_n}개 중 서버가 내려갔거나 UP 아님 {hurt}개" + part(pool_n, pools, "풀"))
    if se_e:
        lines.append(f"- 서비스 엔진: 읽지 못함 ({se_e})")
    else:
        sick = [s for s in (se_info(i) for i in ses) if s["state"] not in QUIET or s["connected"] is False]
        for s in sick:
            problems.append({"kind": "서비스 엔진", "name": s["name"], "state": s["state"] + ("" if s["connected"] is not False else ", 끊김"),
                             "why": s["reason"] + (f" (호스트 {s['host']})" if s["host"] != "-" else "")})
        lines.append(f"- 서비스 엔진 {se_n}대 중 UP 아님·끊김 {len(sick)}대" + part(se_n, ses, "서비스 엔진"))
    if al_e:
        lines.append(f"- 알림: 읽지 못함 ({al_e})")
    else:
        high = [a for a in alerts if a.get("level") == "ALERT_HIGH"]
        lines.append(f"- 최근 알림 {len(alerts)}건 중 수준 높음 {len(high)}건")
        for a in high:
            problems.append({"kind": "알림(높음)", "name": a.get("obj_name") or "-", "state": "-",
                             "why": str(a.get("summary") or "")[:80]})
    complete = not (vs_e or pool_e or se_e or al_e or partial)
    # One of each kind in turn: forty services down must not push the disconnected engine out of the rows shown (N-7).
    by_kind: Dict[str, List[Dict[str, Any]]] = {}
    for p in problems:
        by_kind.setdefault(p["kind"], []).append(p)
    problems = [p for group in _zip_longest(*by_kind.values()) for p in group if p is not None]
    head = ["Avi 요약 — 문제 객체 " + (f"{len(problems)}개" if problems else "없음")
            + ("" if complete else " (일부를 읽지 못했거나 일부만 읽어 판단이 빠진 곳이 있습니다)"), "\n".join(lines)]
    tail = [f"테넌트 {svc.config.tenant} 기준, 읽기 전용."]
    if TIME_WORD.search(request or ""):
        tail.insert(0, "지금 상태입니다 — 지난 시점의 상태는 읽지 않습니다(지난 일은 'Avi 어제 알림' 처럼 알림으로).")
    t = Table(problems, [("kind", "종류"), ("name", "이름"), ("state", "상태"), ("why", "사유")], "개", title="문제 객체", n=svc.config.max_rows)
    return fit(svc, head, [t], tail, lambda ts, _v: {
        "kind": "summary", "source": "avi", "complete": complete, "problem_count": len(problems),
        "problems": problems[:ts[0].n], "next": ["Avi 다운된 가상 서비스 있어?", "Avi 풀 멤버 상태 보여줘", "Avi 심각한 알림만 보여줘"],
        "used": _used(svc)})


# Client-side traffic of a service, the 5-minute average the controller keeps (Avi analytics API): connections completed
# a second, bandwidth, connections that ended in an error. A service UP with every server UP still fails users when its
# connections error -- the check said "이상 없음" without looking (admin 12-06 "트래픽 지표까지").
TRAFFIC = (("l4_client.avg_complete_conns", "conns"), ("l4_client.avg_bandwidth", "bw"),
           ("l4_client.avg_errored_connections", "errs"))


# An errored connection a second is no failure by itself: a service open to many clients always has some (resets, time-outs,
# scanners), and "> 0" put a caution on every busy healthy service (#936 review r1 P1-1). A caution when at least 1% of the
# connections errored and at least 10 in the five minutes.
ERROR_SHARE = 0.01
ERROR_FLOOR = 10 / 300


def traffic_values(data: Any) -> Dict[str, Optional[float]]:
    """{conns, bw, errs} from a metrics answer -- the last point with a value; a series with no point is None, never 0."""
    out: Dict[str, Optional[float]] = {key: None for _m, key in TRAFFIC}
    names = dict(TRAFFIC)
    for series in (data.get("series") or []) if isinstance(data, dict) else []:
        if not isinstance(series, dict):
            continue
        key = names.get(str(_g(series, "header", "name") or ""))
        values = []
        for d in series.get("data") or []:
            try:
                v = float(d.get("value")) if isinstance(d, dict) and d.get("value") is not None else None
            except (TypeError, ValueError):
                v = None
            if v is not None and math.isfinite(v):
                values.append(v)
        if key and values:
            out[key] = values[-1]
    return out


def short_reason(why_: str) -> str:
    """The controller's reason without the path it names: "권한 없음 (HTTP 403)", "Avi 조회 실패 (…)"."""
    if "권한" in why_:
        m = re.search(r"HTTP \d+", why_)
        return f"권한 없음{' (' + m.group(0) + ')' if m else ''}"
    return re.sub(r"\(\s+", "(", re.sub(r"\s*/api/\S+", "", why_)).strip()[:60] or "알 수 없음"


def group_reasons(pairs: List[Tuple[str, str]]) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for why_, who in pairs:
        out.setdefault(why_, []).append(who)
    return out


def errors_matter(tv: Dict[str, Optional[float]]) -> bool:
    errs, conns = tv.get("errs"), tv.get("conns")
    if not errs or errs < ERROR_FLOOR:
        return False
    return conns is None or errs >= ERROR_SHARE * (conns + errs)


def rate(v: Optional[float]) -> Optional[str]:
    if v is None:
        return None
    if 0 < v < 0.1:
        return f"{v:.2f}/s" if v >= 0.01 else "0.01/s 미만"
    return f"{v:.1f}/s" if v < 100 else f"{v:,.0f}/s"


def bits(v: Optional[float]) -> Optional[str]:
    if v is None:
        return None
    for unit, size in (("Gbps", 1e9), ("Mbps", 1e6), ("kbps", 1e3)):
        if v >= size:
            return f"{v / size:.1f} {unit}"
    return f"{v:.0f} bps"


async def service_check(svc, request: str, name: str = "", exact: bool = False) -> Dict[str, Any]:
    """One service end to end: VS state -> its engines (state, connected, host) -> its pools' servers -> its alerts.

    `exact`: the name was read off the sentence and is a service's whole name -- "web-vs" is not web-vs-2 too."""
    rd = Reader(svc)
    ips = ips_in(request)
    params: Dict[str, Any] = {}
    if name:
        params["name.icontains"] = name
    vs, vs_count, err = await rd.inventory("/api/virtualservice-inventory", params)
    if err:
        return svc.failed_text(err, "/api/virtualservice-inventory")
    read_part = len(vs) < vs_count
    if name:
        # The controller filters too; this keeps an older controller that ignores name.icontains from checking every VS.
        vs = [i for i in vs if name.lower() in str(_g(i, "config", "name") or "").lower()]
        if exact:
            vs = [i for i in vs if str(_g(i, "config", "name") or "") == name]
    if ips:
        vs = [i for i in vs if any(ip in svc.vip_of(i) for ip in ips)]
    target = name or ", ".join(ips)
    if not vs:
        where = f" — 가상 서비스 {vs_count}개 중 {len(vs) if not read_part else '일부'}만 읽어 그 밖은 판단하지 못했습니다" if read_part else ""
        hint = (f"그 주소가 풀 멤버라면 \"Avi 풀 멤버 {target}\"" if ips else
                f"풀이면 \"{target} 멤버 상태\", 서비스 엔진이면 \"Avi 서비스 엔진 상태\"")
        own = controller_ips(request) if ips else []
        host = configured(getattr(getattr(svc, "config", None), "host", ""))
        if host and host in ips and host not in own:
            # The configured controller's own address needs no controller word to be known (#1057 QA r2 P2: "VIP
            # 10.0.0.5 접속 안 돼" lost the pool-member advice and got nothing in its place).
            own = own + [host]
        ctl = " " + controller_hint(own, host) if own else ""
        if host and host in own:
            # Said plainly to be the controller: it is no pool member to ask about (#1057 QA P3-2, r2 P3-b).
            rest = [ip for ip in ips if ip != host]
            member = ", ".join(rest)
            hint = f"그 주소가 풀 멤버라면 \"Avi 풀 멤버 {member}\"" if rest else ""
            nxt = ([f"Avi 풀 멤버 {member}"] if rest else []) + ["Avi 가상 서비스 목록 보여줘"]
        else:
            nxt = [f"Avi 풀 멤버 {target}" if ips else f"{target} 멤버 상태", "Avi 가상 서비스 목록 보여줘"]
        if own:
            # The question the hint recommends is offered as a chip too (#959 A-06).
            nxt.insert(0, CONTROLLER_NEXT)
        ask = f" {hint} 로 물어보세요." if hint else ""
        return {"reply": f"Avi 에 '{target}' 인 가상 서비스(이름·VIP)가 없습니다{where}.{ask}{ctl}",
                "kind": "check", "source": "avi", "found": 0, "complete": not read_part, "next": nxt}
    more = len(vs) - MAX_CHECK
    vs = vs[:MAX_CHECK]
    pool_ids: List[str] = []
    for i in vs:
        for ref in [_g(i, "config", "pool_ref")] + list(i.get("pools") or []):
            uid = ref_uuid(ref)
            if uid and uid not in pool_ids:
                pool_ids.append(uid)

    async def pool_and_members(uid: str):
        data, perr = await rd.one(f"/api/pool/{uid}", {"include_name": "true"})
        item = {"uuid": uid, "config": data if isinstance(data, dict) else {"name": uid}}
        rows, merr = await rd.members(item)
        return item, perr, rows, merr, isinstance(data, dict) and isinstance(data.get("servers"), list)
    async def traffic_of(item: Dict[str, Any]):
        uid = item.get("uuid") or _g(item, "config", "uuid") or ""
        if not uid:
            return {}, "uuid 없음"
        data, terr = await rd.one(f"/api/analytics/metrics/virtualservice/{uid}",
                                  {"metric_id": ",".join(m for m, _k in TRAFFIC), "step": "300", "limit": "2",
                                   # The 5-minute slot just opened can come padded with no value: two points, the
                                   # last valued one is read (#936 review r1 P2-3).
                                   "pad_missing_data": "false"})
        tv = traffic_values(data)
        # Only a caution in waiting needs the protocol: no extra read for a service with no errors (#937 review r1 P3-1).
        return tv, terr, (await udp_of(item, uid)) if errors_matter(tv) else None

    async def udp_of(item: Dict[str, Any], uid: str) -> Optional[bool]:
        # A UDP flow never "completes": Avi counts it under errored connections, and kube-dns-lb (DNS on 53/UDP+TCP, on
        # every Supervisor) read "오류로 끝난 연결 0.8/s, 연결의 100%" on 159 (12-07, run 47710190356). The profiles say UDP.
        # The inventory's config may carry the profiles already (#937 review r1 P3-2); read the VS only when it does not.
        cfg_ = item.get("config") or {}
        if "network_profile_ref" not in cfg_:
            cfg_, perr = await rd.one(f"/api/virtualservice/{uid}",
                                      {"fields": "network_profile_ref,services", "include_name": "true"})
            if perr or not isinstance(cfg_, dict):
                return None
        refs = [cfg_.get("network_profile_ref")] + [x.get("override_network_profile_ref")
                                                    for x in cfg_.get("services") or [] if isinstance(x, dict)]
        return any("udp" in ref_name(r).lower() for r in refs if r)
    (ses, _sn, se_err), (alerts, _a, al_err), pooled, traffic = await asyncio.gather(
        rd.inventory("/api/serviceengine-inventory"),
        rd.inventory("/api/alert", {"sort": "-timestamp", "page_size": 100}, 1),
        asyncio.gather(*(pool_and_members(uid) for uid in pool_ids[:MAX_POOLS])),
        asyncio.gather(*(traffic_of(i) for i in vs)))
    se_by = {s["uuid"]: s for s in (se_info(i) for i in ses) if s["uuid"]}
    members: List[Dict[str, Any]] = []
    notes: List[str] = []
    verdict: List[str] = []
    names = set()
    unread_cfg, unread_state = [], []
    for item, perr, rows, merr, read_servers in pooled:
        pname = item["config"].get("name") or item["uuid"]
        names.add(pname)
        if perr:
            unread_cfg.append(pname)
        if merr:
            unread_state.append(pname)
        if not rows and read_servers and not merr:
            verdict.append(f"⚠ 풀 {pname}: 서버가 없음(설정의 servers 0대)")
        members.extend(rows)
    # One line for every pool alike, not two a pool (#930 review R-1).
    if unread_cfg:
        notes.append(f"풀 설정 읽지 못함: {', '.join(unread_cfg[:4])}" + (f" 외 {len(unread_cfg) - 4}개" if len(unread_cfg) > 4 else ""))
    if unread_state:
        notes.append(f"풀 서버 상태 읽지 못함(설정의 서버만, 상태 ? — 서버별 판정 안 함): {', '.join(unread_state[:4])}"
                     + (f" 외 {len(unread_state) - 4}개" if len(unread_state) > 4 else ""))
    if len(pool_ids) > MAX_POOLS:
        notes.append(f"풀이 {len(pool_ids) - MAX_POOLS}개 더 있어 앞의 {MAX_POOLS}개만 읽었습니다")
    vs_rows, se_rows = [], []
    se_said = set()       # one verdict an engine, however many services share it (#930 review N-3)
    unread_traffic, no_points, traffic_said, udp_skipped = [], [], [], []
    for i, (tv, terr, udp) in zip(vs, traffic):
        cfg, rt = i.get("config") or {}, i.get("runtime") or {}
        vname = cfg.get("name") or "-"
        names.add(vname)
        state = oper(rt)
        if cfg.get("enabled") is False:
            tv = {}                       # a service switched off has no traffic to read: nothing said of it
        elif terr:
            unread_traffic.append((short_reason(terr), vname))
        elif all(v is None for v in tv.values()):
            no_points.append(vname)
        vs_rows.append({"name": vname, "state": state, "vip": svc.vip_text(i), "ports": svc.ports_text(cfg),
                        "health": _g(i, "health_score", "health_score"),
                        "conns": rate(tv.get("conns")), "bw": bits(tv.get("bw")), "errs": rate(tv.get("errs"))})
        if udp and errors_matter(tv):
            udp_skipped.append(vname)
        elif errors_matter(tv):
            # Errored connections are users failing, whatever the states say -- a caution, not the cause: a client reset
            # counts too. Said with their share of the connections.
            share = f", 연결의 {100 * tv['errs'] / (tv['conns'] + tv['errs']):.1f}%" if tv.get("conns") is not None else ""
            traffic_said.append(f"⚠ {vname}: 오류로 끝난 연결 {rate(tv['errs'])}{share} (최근 5분 평균, L4)")
        if cfg.get("enabled") is False:
            verdict.append(f"✖ {vname}: 꺼 둔(disabled) 가상 서비스")
        elif state != "UP":
            verdict.append(f"✖ {vname}: 상태 {state}" + (f" — {reason(rt)}" if reason(rt) else ""))
        engines = vs_engines(i)
        if engines is None:
            notes.append(f"{vname} 의 서비스 엔진 배치를 읽지 못함(응답에 vip_summary.service_engine 없음)")
            engines = []
        elif not engines:
            verdict.append(f"✖ {vname}: 배치된 서비스 엔진이 없음")
        for e in engines:
            s = se_by.get(e["uuid"], {"name": e["uuid"], "state": "?", "connected": None, "host": "-", "reason": ""})
            names.add(s["name"])
            role = "주" if e.get("primary") else ("대기" if e.get("standby") else "-")
            se_rows.append({"vs": vname, "se": s["name"], "role": role, "state": s["state"],
                            "connected": yes_no(s["connected"] if s["connected"] is not None else e.get("connected")),
                            "host": s["host"]})
            if (s["state"] not in ("UP", "?") or s["connected"] is False) and s["name"] not in se_said:
                se_said.add(s["name"])
                # A standby engine down is redundancy lost, not the cause of a failed connection (#930 P3-1).
                mark = "⚠" if role == "대기" else "✖"
                verdict.append(f"{mark} 서비스 엔진 {s['name']}({role}): {s['state']}" + (", 끊김" if s["connected"] is False else ""))
    for pool in dict.fromkeys(m["pool"] for m in members):
        mine = [m for m in members if m["pool"] == pool]
        judged = [m for m in mine if m["state"] not in ("?", "비활성")]
        bad = [m for m in judged if m["state"] != "UP"]
        unknown_n = sum(1 for m in mine if m["state"] == "?")
        if bad and len(bad) == len(judged) and unknown_n:
            # "모두" only over servers whose state was read: one unknown keeps it a caution (#932 review r2 P3-1).
            verdict.append(f"⚠ 풀 {pool}: 서버 {len(bad)}/{len(mine)}대 UP 아님, {unknown_n}대 상태 모름")
        elif bad and len(bad) == len(judged):
            verdict.append(f"✖ 풀 {pool}: 서버 {len(bad)}대 모두 UP 아님")
        elif bad:
            verdict.append(f"⚠ 풀 {pool}: 서버 {len(bad)}/{len(mine)}대 UP 아님 ({', '.join(m['member'] for m in bad[:3])})")
        elif not judged and mine and pool not in unread_state:
            notes.append(f"풀 {pool} 의 서버 상태를 읽지 못해 서버별 판정은 하지 않았습니다")
    if not pool_ids:
        verdict.append("⚠ 연결된 풀이 없음(읽은 설정 기준)")
    open_alerts = [] if al_err else [a for a in alerts if (a.get("obj_name") or "") in names]
    if open_alerts:
        verdict.append(f"⚠ 관련 최근 알림 {len(open_alerts)}건")
    # One line a reason, without the per-service path: a read-only role refuses every service alike, and the reason
    # repeated with each uuid path took 430 characters of every check (#936 review r2 P3-a).
    for why_, who in group_reasons(unread_traffic).items():
        notes.append(f"트래픽 지표 읽지 못함({why_}): {', '.join(who[:4])}" + (f" 외 {len(who) - 4}개" if len(who) > 4 else ""))
    if udp_skipped:
        # The VS's L4 metrics are not split by protocol: with UDP in it, its TCP errors cannot be judged either -- said so
        # (#937 review r1 P2-1).
        notes.append(f"UDP 가 있는 서비스는 오류 연결로 판정하지 않음(Avi 는 UDP 흐름을 유휴 시간 초과로 닫아 오류로 셈 — "
                     f"같은 서비스의 TCP 오류도 따로 볼 수 없음): {', '.join(udp_skipped[:4])}"
                     + (f" 외 {len(udp_skipped) - 4}개" if len(udp_skipped) > 4 else ""))
    if no_points:
        notes.append(f"트래픽 지표에 최근 값 없음(새 VS·SE 미배치일 수 있음): {', '.join(no_points[:4])}"
                     + (f" 외 {len(no_points) - 4}개" if len(no_points) > 4 else ""))
    if se_err:
        notes.append(f"서비스 엔진 읽지 못함({se_err})")
    if al_err:
        notes.append(f"알림 읽지 못함({al_err})")
    # The traffic caution last among the cautions: a pool server down or an engine down says more, and a cut keeps the
    # first lines (#936 review r1 P2-1).
    verdict.extend(traffic_said)
    verdict.sort(key=lambda v: 0 if v.startswith("✖") else 1)
    x, w = sum(1 for v in verdict if v.startswith("✖")), sum(1 for v in verdict if v.startswith("⚠"))
    head = [f"Avi '{target}' 점검 — " + (f"이상 {x}건, 주의 {w}건" if verdict else "확인한 항목에서는 이상이 없습니다")]
    # What could not be read first: the cap folds notes from the end, and those are the ones that qualify the verdict
    # (#930 review r3 P3-1).
    unread = [n for n in notes if "읽지 못함" in n]
    tail = unread + ([f"이름에 맞는 가상 서비스가 {more}개 더 있어 앞의 {MAX_CHECK}개만 점검했습니다."] if more > 0 else []) \
        + [n for n in notes if n not in unread]
    tail.append("Avi 안쪽만 본 결과입니다 — 클라이언트에서 VIP 까지의 네트워크(NSX·물리)는 확인하지 않았습니다.")
    members = bad_first(members)
    # No service's traffic read: the three columns would be "-" only and only take width the cap needs (r2 P3-a).
    traffic_cols = [("conns", "연결/s"), ("bw", "대역폭"), ("errs", "오류/s")] if any(
        r[k] is not None for r in vs_rows for k in ("conns", "bw", "errs")) else []
    tables = [Table(vs_rows, [("name", "가상 서비스"), ("state", "상태"), ("health", "헬스"), ("vip", "VIP"), ("ports", "포트")]
                    + traffic_cols, "개", title="가상 서비스"),
              Table(bad_first(se_rows), [("vs", "가상 서비스"), ("se", "서비스 엔진"), ("role", "역할"), ("state", "상태"),
                                         ("connected", "연결"), ("host", "호스트")], "개", title="서비스 엔진 배치"),
              Table(members, [("pool", "풀"), ("member", "서버"), ("host", "이름"), ("state", "상태"), ("reason", "사유")], "대",
                    svc.config.max_rows, title="풀 서버"),
              Table([{"time": svc.when(a.get("timestamp")), "object": a.get("obj_name"), "summary": str(a.get("summary") or "")[:70]}
                     for a in open_alerts], [("time", "시각"), ("object", "대상"), ("summary", "내용")], "건", 5, title="관련 알림")]
    return fit(svc, head, tables, tail, lambda ts, v: {
        "kind": "check", "source": "avi", "found": len(vs), "complete": not (unread or read_part or more > 0 or len(pool_ids) > MAX_POOLS),
        "verdict": verdict[:v], "verdict_count": len(verdict),
        "members": [{k: m[k] for k in ("pool", "ip", "state")} for m in members[:ts[2].n]], "member_count": len(members),
        "engines": [{k: r[k] for k in ("vs", "se", "state", "host")} for r in ts[1].rows[:ts[1].n]],
        "traffic": [{k: r[k] for k in ("name", "conns", "bw", "errs")} for r in ts[0].rows[:ts[0].n]
                    if r["conns"] is not None or r["errs"] is not None],
        "next": ["Avi 알림 보여줘", "Avi 서비스 엔진 상태 보여줘"], "used": _used(svc)}, lines=verdict)


async def members(svc, request: str, name: str = "", after: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A pool's servers one by one, every pool that has the asked address as a server, or -- no pool named -- the pools
    with a server down first. A VS's name finds the pools behind it (#930 P3-10). `after`: the place the answer before
    stopped at (split_after) -- the rows from there on (members_from)."""
    from . import named                    # named.py reads this module's name patterns
    rd = Reader(svc)
    ips = ips_in(request)
    if not name and not ips:
        m = POOL_NAME.search(request or "") or OBJECT_NAME.search(request or "")
        name = m.group(1) if m else ""
    params: Dict[str, Any] = {"fields": "name,servers,uuid"}
    if name and not ips:
        # Filtered by the controller (the particle is already off the name): a pool past the first 1,000 is found
        # (#930 review N-2); the result is filtered again below for a controller that ignores the filter.
        params["name.icontains"] = name
    pools, count, err = await rd.inventory("/api/pool", params)
    if err:
        return svc.failed_text(err, "/api/pool")
    read_part = len(pools) < count
    via_vs = ""
    chosen_before = False
    lookup_notes: List[str] = []       # what the VS-name lookup could not read (#930 review r3 P2-3)
    if ips:
        pools = [p for p in pools if any(_g(s, "ip", "addr") in ips for s in (p.get("servers") or []))]
    elif name:
        named = [p for p in pools if name.lower() in str(p.get("name") or "").lower()]
        if not named:
            # Not a pool: the pools of the VSs of that name ("web-vs 의 풀 서버 상태"), each read by its uuid.
            fvs, _n, fvs_err = await rd.inventory("/api/virtualservice-inventory", {"name.icontains": name})
            ids = [u for u in dict.fromkeys(ref_uuid(ref) for i in fvs if name.lower() in str(_g(i, "config", "name") or "").lower()
                                            for ref in [_g(i, "config", "pool_ref")] + list(i.get("pools") or [])) if u]
            got = await asyncio.gather(*(rd.one(f"/api/pool/{u}", {"include_name": "true"}) for u in ids[:MAX_POOLS]))
            named = [dict(data, uuid=data.get("uuid") or u) for u, (data, _e) in zip(ids, got) if isinstance(data, dict)]
            failed = [u for u, (data, e) in zip(ids, got) if e or not isinstance(data, dict)]
            if fvs_err:
                lookup_notes.append(f"'{name}' 가상 서비스 읽지 못함({fvs_err})")
            if failed:
                lookup_notes.append(f"'{name}' 뒤의 풀 {len(ids[:MAX_POOLS])}개 중 {len(failed)}개 읽지 못함")
            if len(ids) > MAX_POOLS:
                lookup_notes.append(f"'{name}' 뒤의 풀 {len(ids)}개 중 앞의 {MAX_POOLS}개만 읽었습니다")
            via_vs = name if named else ""
            read_part = (read_part and not named) or bool(fvs_err or failed or len(ids) > MAX_POOLS)
        pools = named
    elif len(pools) > MAX_POOLS and after and after.get("pools"):
        # Going on from an answer that chose some of the pools: the same ones in the same order, whatever their state now
        # (#1094 QA F2). A different number of pools is another list: from the top, said.
        listed = sorted(pools, key=lambda p: (str(p.get("name") or ""), str(p.get("uuid") or "")))
        if after["pools"]["n"] == len(pools):
            pools = [listed[j] for j in after["pools"]["idx"]] + [p for j, p in enumerate(listed) if j not in after["pools"]["idx"]]
            chosen_before = True
        else:
            lookup_notes.append(f"풀 수가 바뀌어({after['pools']['n']}개 → {len(pools)}개) 처음부터 보였습니다")
            after = None
    hurt: set = set()
    if len(pools) > MAX_POOLS and not ips and not name:
        # No pool named: the ones the inventory counts a server down in first, so the cut never hides them. Going on from
        # a choice made before, the choice stands, and the pools it left out that are hurt now are said (#1094 QA F2).
        inv, _c, inv_err = await rd.inventory("/api/pool-inventory")
        for i in inv:
            rt = i.get("runtime") or {}
            if oper(rt) not in QUIET or (isinstance(rt.get("num_servers_up"), int) and isinstance(rt.get("num_servers"), int)
                                         and rt["num_servers_up"] < rt["num_servers"]):
                hurt.add(str(i.get("uuid") or _g(i, "config", "uuid") or ""))
        if not inv_err and not chosen_before:
            pools.sort(key=lambda p: (str(p.get("uuid")) not in hurt, str(p.get("name"))))
    target = via_vs or name or ", ".join(ips)
    if not pools:
        scope = f"(풀 {count}개 중 {'일부만 ' if read_part else ''}읽은 범위)" if count else ""
        what = ("를 서버로 가진 풀이 없습니다" if ips else "인 풀이 없습니다") if target else ""
        note = (" — NSX 그룹·IP 주소 그룹으로 서버를 받는 풀은 설정의 servers 에 주소가 없어 여기서 찾지 못합니다" if ips else "")
        if lookup_notes:
            # Never "없습니다" over a read that failed: what could not be read is the answer (r3 P2-3).
            return {"reply": f"Avi 에서 '{target}' 의 풀을 찾지 못했습니다 — " + "; ".join(lookup_notes) + ". 답을 지어내지 않습니다.",
                    "kind": "members", "source": "avi", "found": 0, "complete": False, "pools": [],
                    "next": ["Avi 풀 상태 보여줘"]}
        return {"reply": (f"Avi 에 '{target}' {what}" if target else "Avi 에 풀이 없습니다") + scope + note + ".",
                "kind": "members", "source": "avi", "found": 0, "complete": not read_part, "pools": [],
                "next": ["Avi 풀 상태 보여줘"]}
    more = len(pools) - MAX_POOLS
    shown_pools = pools[:MAX_POOLS]
    chosen = None
    if more > 0 and not ips and not name:
        listed = sorted(pools, key=lambda p: (str(p.get("name") or ""), str(p.get("uuid") or "")))
        chosen = {"n": len(pools), "idx": [next(j for j, q in enumerate(listed) if q is p) for p in shown_pools]}
    got = await asyncio.gather(*(rd.members({"uuid": p.get("uuid"), "config": p}) for p in shown_pools))
    rows: List[Dict[str, Any]] = []
    notes: List[str] = list(lookup_notes)
    if not ips and not name and named.no_member(request):
        # This table is of servers: a pool without one is in none of its rows, and nothing said so (12-28).
        notes.append(named.not_applied(named.NO_MEMBER, "\"Avi 풀 상태\" 의 서버 UP/전체 칸이 0/0 인 풀입니다"))
    for p, (prow, merr) in zip(shown_pools, got):
        if ips:
            prow = [g for g in prow if g["ip"] in ips] or prow
        if not prow and not merr:
            notes.append(f"풀 {p.get('name') or p.get('uuid')} 에 서버가 없음")
        rows.extend(prow)
        if merr:
            notes.append(merr)
    vs, _n, vs_err = await rd.inventory("/api/virtualservice-inventory")
    front: Dict[str, List[str]] = {}
    wanted = {str(p.get("uuid") or "") for p in shown_pools}
    for i in vs:
        for ref in [_g(i, "config", "pool_ref")] + list(i.get("pools") or []):
            uid = ref_uuid(ref)
            if uid in wanted:
                front.setdefault(uid, []).append(_g(i, "config", "name") or "-")
    def fronts(uid: str) -> str:
        got = front.get(uid, [])
        return ", ".join(got[:2]) + (f" 외 {len(got) - 2}개" if len(got) > 2 else "") if got else "-"
    by_name = {str(p.get("name") or p.get("uuid")): fronts(str(p.get("uuid") or "")) for p in shown_pools}
    for r in rows:
        r["vs"] = by_name.get(r["pool"], "-")
    seq, lost, on = members_from(rows, after)
    down = [r for r in rows if r["state"] not in QUIET and r["state"] != "?"]
    unknown = sum(1 for r in rows if r["state"] == "?")
    head = [(f"Avi 에서 {target} 를 서버로 가진 풀 {len(pools)}개" if ips else
             f"Avi 가상 서비스 '{via_vs}' 뒤의 풀 서버 {len(rows)}대" if via_vs else
             f"Avi 풀 '{target}' 서버 {len(rows)}대" if target else f"Avi 풀 {len(shown_pools)}개의 서버 {len(rows)}대")
            + (f" — UP 아님 {len(down)}대" if down else (" — 모두 UP" if rows and not unknown else ""))]
    base = {"kind": "members", "source": "avi", "found": len(pools), "member_count": len(rows), "complete": not read_part}
    # Every server not UP now, at the head of every answer that goes on, whenever its state changed and wherever it stands
    # in the order (#1094 QA F2, F4; the admin's decision of 12-16 18:10); the table still shows each in its place. A
    # state not read (?) is said apart, as the first line counts it apart (QA r2 N3). The pools the choice left out that
    # are hurt now come after (F2).
    now_down = [r for r in rows if _rank(r) < 2] if on else []
    left_out = [str(p.get("name") or p.get("uuid")) for p in pools[MAX_POOLS:] if str(p.get("uuid")) in hurt] \
        if on and chosen_before else []

    def down_line(k: int) -> str:
        d, u = sum(1 for r in now_down if _rank(r) == 0), sum(1 for r in now_down if _rank(r) == 1)
        said = (f"지금 UP 아닌 서버 {d}대" + (f" · 상태 못 읽음 {u}대" if u else "")) if d else f"지금 상태를 읽지 못한 서버 {u}대"
        if not k:
            return said + " — 이름은 표의 제 자리에"
        return (said + ": " + ", ".join(f"{r['pool']} {r['member']} {r['state']}" for r in now_down[:k])
                + (f" 외 {len(now_down) - k}대" if k < len(now_down) else ""))

    def left_line(named: bool) -> str:
        return (f"이 표에 없는 풀 중 지금 서버가 UP 아닌 풀 {len(left_out)}개"
                + ((": " + ", ".join(left_out[:3]) + (f" 외 {len(left_out) - 3}개" if len(left_out) > 3 else "")) if named else "")
                + " — 풀 이름으로 물어 주세요")

    def heads(first: str, k: Optional[int], named: bool = True) -> List[str]:
        if k is None:
            return [first]
        return [first] + ([down_line(k)] if now_down else []) + ([left_line(named)] if left_out else [])

    if on and not seq:
        # Asked to go on past the last row: said, with nothing made up to show -- and what could not be used, said too.
        # The head as full as the cap holds.
        def past(k: Optional[int], named: bool = True) -> Dict[str, Any]:
            return dict(base, reply="\n".join(heads(head[0] + " · 더 보여줄 서버가 없습니다(마지막 서버까지 보였습니다).", k, named)
                                              + ([f"- {lost}"] if lost else [])), pools=[],
                        next=["Avi 풀 상태 보여줘", "Avi 가상 서비스 목록 보여줘"], used=_used(svc))
        for k, named in [(k, True) for k in range(len(now_down), -1, -1)] + [(0, False)]:
            out = past(k, named)
            if wire(out) <= svc.config.max_response_chars:
                return out
        return out
    tail = []
    if on:
        head[0] += (f" · 이어서 {seq[0][1] + 1}번째부터(풀·서버 순서)" if seq[0][0] == "A" else " · 이어서(UP 아닌 서버부터)")
        if any(part == "A" and _rank(r) < 2 for part, _i, r in seq):
            tail.append(AGAIN_IN_PLACE)
    if lost:
        tail.append(lost)
    tail += notes
    if unknown:
        tail.append(f"상태를 읽지 못한 서버 {unknown}대(?)는 판정하지 않았습니다")
    if more > 0:
        tail.append(f"풀이 {more}개 더 있어 앞의 {MAX_POOLS}개만 보였습니다" + (f"(읽은 {len(pools)}개 기준)" if read_part else ""))
    if read_part and not lookup_notes:
        # A failed VS-name lookup says what it could not read itself; "풀 0개 중 일부" beside it contradicted it (#932 P3-c).
        tail.append(f"풀 {count}개 중 일부만 읽었습니다 — 그 밖은 판단하지 않았습니다")
    if vs_err:
        tail.append(f"가상 서비스 읽지 못함({vs_err}) — 앞단 가상 서비스 칸은 비었습니다")
    shown = [r for _part, _i, r in seq]

    marked = [True]                    # False: the answer as main gave it, no mark (see last_resort below)

    def fields(ts: List[Table], _verdict: int) -> Dict[str, Any]:
        n = ts[0].n
        out = dict(base, pools=[{"pool": r["pool"], "vs": r["vs"], "ip": r["ip"], "state": r["state"]} for r in shown[:n]])
        if 0 < n < len(seq) and marked[0]:
            # Where this answer stops, for the one that goes on (the mark, MEMBERS_AFTER) -- and how many rows the order
            # from there holds: the next answer's own `seq`, made from the mark it will be asked with (QA r2 N1). A server
            # not UP shown ahead of its place there may come once more in its place after it: `left` does not count that.
            part, i, r = seq[n - 1]
            token = after_token(part, r["pool"], r["member"], i, _rank(r), chosen)
            out["more"] = {"after": token, "left": len(members_from(rows, split_after(f"[avi-members-after {token}]")[1])[0])}
        out.update(next=["Avi 풀 상태 보여줘", "Avi 가상 서비스 목록 보여줘"], used=_used(svc))
        return out

    def attempt(k: Optional[int], named: bool = True, fold: bool = False, mark: bool = True,
                stop: Optional[str] = NO_MORE_HERE) -> Tuple[Dict[str, Any], int]:
        marked[0] = mark
        t = Table(shown, [("pool", "풀"), ("vs", "가상 서비스"), ("member", "서버"), ("host", "이름"), ("state", "상태"), ("reason", "사유")],
                  "대", svc.config.max_rows, title="풀 서버")
        said = tail
        if on and not mark:
            # An answer that goes on with no mark (last_resort) is the last one: what the pages after it would do is
            # not said, and that this is where it stops is -- last, so a fold keeps it (#1094 QA r4 P3-1).
            said = [line for line in tail if line != AGAIN_IN_PLACE] + ([stop] if stop else [])
        notes_kept = (([f"(노트 {len(said) - 1}개 줄임)"] if len(said) > 1 else []) + said[-1:]) if fold else said
        return fit(svc, heads(head[0], k, named), [t], notes_kept, fields), t.n

    def last_resort(out: Dict[str, Any], n: int, k: Optional[int]) -> Dict[str, Any]:
        # The mark itself (a pool's long name in it) can take the last row's room at a low cap: then the rows as main
        # showed them, cut and said so, with no mark to go on -- a row rather than an answer of none (QA r3 Q2).
        if n or not seq:
            return out
        # An answer that goes on says it stops here (NO_MORE_HERE) -- but a row comes before that note: said short where
        # the line takes the only row's room, and not said where even that does (the cut line under the table stays,
        # "…외 N대는 줄였습니다(상한)"; #1106 QA r1 Q1). A first answer says none of it: main's.
        stopped = None
        for stop in ((NO_MORE_HERE, NO_MORE_SHORT, None) if on else (NO_MORE_HERE,)):
            for fold in (False, True):
                plain, m = attempt(k, False, fold, mark=False, stop=stop)
                if m:
                    return plain
                if stop == NO_MORE_HERE:
                    stopped = plain
        # Not one row beside the head whatever is said: the answer that goes on says it stops here (the whole line).
        return stopped if on else out

    if not (now_down or left_out):
        out, n = attempt(None)
        if n or not seq:
            return out
        # Notes that leave the table no row (a long list of what could not be read): folded, so the page has a row and
        # the mark to go on (QA r2 N2).
        folded, m = attempt(None, fold=True)
        return folded if m else last_resort(out, 0, None)
    # The head takes what the table leaves (QA r2 N2, N4): the table keeps at least half the rows it would hold without
    # the head's lines (one at least), and the names fill what is left, no more than a quarter of the cap -- as many as
    # fit, then by their number; the left-out pools by their number; the notes folded. Never a page of no row and no mark.
    _o, bare = attempt(None)
    want = min(len(seq), max(1, (bare + 1) // 2))
    most = 0
    while most < len(now_down) and len(down_line(most + 1)) <= svc.config.max_response_chars // 4:
        most += 1
    lo, hi, best = 0, most, None
    while lo <= hi:
        mid = (lo + hi) // 2
        out, n = attempt(mid)
        if n >= want:
            best, lo = out, mid + 1
        else:
            hi = mid - 1
    if best is not None:
        return best
    tried = [attempt(0, False), attempt(0, False, True)]
    out, n = next(((out, n) for out, n in tried if n >= want), max(tried, key=lambda x: x[1]))
    return last_resort(out, n, 0)
