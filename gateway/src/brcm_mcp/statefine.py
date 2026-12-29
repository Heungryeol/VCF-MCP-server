"""Two answers about "상태" the main-issues summary gives (the admin's decisions, 2026-11-22).

G-65, "괜찮아?" answered: "인프라 상태 괜찮아?", "Fleet 상태 괜찮아?", "전체 상태 좋아?" are yes/no questions, and the summary
(issues.py) answered them with four sections and no yes or no. The admin: "헬스가 모두 정상상태이면 모두 정상이라고 답변하고,
아니면 전체 이슈 중 주요이슈 브리핑". So the first sentence answers -- from what the summary reads (Operations' ACTIVE alerts,
vCenter's triggered alarms) and from the other vCenters of the same infrastructure (a VCF instance's workload domains, each
through its own fleet copy) -- and the summary stays under it. Nothing not looked at is called fine: "모두 정상" is said only when
every vCenter of the infrastructure and Operations were connected, asked and read as zero (CLAUDE.md rule 4; on 159 the model
wrote "모두 정상" over 32 active alerts, 11-17; review R783-1: a workload domain's red alarm unread under "모두 정상"). A product
not connected is said ("vCenter 트리거된 알람만 확인했습니다 — …", R783-6). The log patterns are not in the verdict -- some are always
there -- and stay in the briefing. The verdict is in `reply`'s first line, not in `note`: on 159 the plain layer sends the model
`reply` and the chips only (plain.py).

With two or more infrastructures the summary asks which one first (issues.ask_back) and reads nothing. Asked whether they are fine,
the answer is one line an infrastructure instead: the mounted one's Operations list and vCenter alarms, every other vCenter's
alarms through its own fleet copy (read_sites). Five calls on the lab's three. None of them is the user's turn: the copies are
asked outside the router, the mounted vCenter under fleet.SIDE_READ, and Operations is asked last a list it shows whole (R783-5).

G-67, "무엇의 상태?": "vMotion 이후 상태 어때?", "DNS 바꾼 뒤 상태 어때?" name a product word as a time, a condition or the thing
set aside -- the state asked about is no one's. #780 took them out of the summary (handover._HOW_SUBJECT) and the product answered
no_match. The admin: "구체적으로 무엇을 상태를 묻는지 되물어보게". So they are asked back, nothing read: the summary's chip and, for a
few words, the product question main answers for that word. Only that shape (handover._STATE_ASKED); a product word as the subject
("vMotion 상태 어때?", "스냅샷상태 어때?", "HA 구성 상태 어때?") stays the product's (review R783-2, R783-3).
"""
from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import envswitch, infra, issues
from .fleet import SIDE_READ
from .incident import FAILED, VC_ALARM_REQUEST, Asker, Call
from .vmtopo import wire_len

ROUTE = "state-ask"
FINE_SOURCE = "gateway-issues-fine"
ASK_SOURCE = "gateway-state-ask"
# More infrastructures than this are named as not asked: each is a call, and the summary's call limit is shared.
FINE_INFRAS = 6


def fine_enabled() -> bool:
    """BRCM_ISSUES_FINE=off: "괜찮아?" is the summary as #780 answered it."""
    return envswitch.on("BRCM_ISSUES_FINE")


def ask_enabled() -> bool:
    """BRCM_STATE_ASK=off: "vMotion 이후 상태 어때?" is the product's answer as on #780."""
    return envswitch.on("BRCM_STATE_ASK")


# ------------------------------------------------------------------ G-65: is it fine?
# The health words of asks_fleet_fine that ask yes or no. "어때"/"어떤지" ask how it is, and keep the summary as it was.
_YES_NO = re.compile(r"괜찮|좋|정상")
# The health word asked in the negative, of the past or of a change -- "괜찮지않아?", "정상아니야?", "괜찮았어?", "좋아졌어?",
# "정상화됐어?" (review R783-8): "모두 정상입니다 (지금 값)" does not answer them. Written apart or together, they are the
# summary as on d034fa3, without a verdict.
_NOT_NOW = re.compile(r"(?:괜찮|좋|정상)[가-힣]*?(?:지\s*(?:않|안)|\s*아니|\s*아닌|았|었|였|졌|됐|되었|화|던)", re.I)


def asks_fine(text: str) -> bool:
    """"상태 괜찮아?", "인프라 상태 정상이야?", "Fleet 상태 괜찮아?": a sentence asks_fleet_fine takes whose health word asks yes or
    no, now. Every word of such a sentence is one of asks_fleet_fine's, so the yes/no word can only be its health word."""
    from .handover import asks_fleet_fine
    text = text or ""
    return (fine_enabled() and asks_fleet_fine(text) and bool(_YES_NO.search(text))
            and not _NOT_NOW.search(text))


# "알림(Alerts) 진행 중(ACTIVE) 10건 -- CRITICAL 3, …" (the tiered list) and "지금 진행 중(ACTIVE now) 알람 0건입니다." (no alert
# at all): the only two heads whose count is the whole ACTIVE list. Any other head is a count not read.
_OPS_TOTAL = re.compile(r"진행 중\s*\(ACTIVE(?:\s+now)?\)\s*(?:알[림람]\s*)?(\d+)\s*건")
_OPS_CRITICAL = re.compile(r"(?<![A-Z])CRITICAL\s+(\d+)")
# "vCenter 에 트리거된 알람 2개 — red 1, yellow 1, 미확인 1." / "vCenter 에 트리거된 알람이 없습니다 (…)".
_VC_COUNT = re.compile(r"트리거된\s*알람\s*(\d+)개\s*—\s*red\s*(\d+)")


def ops_count(ops: Dict[str, Any]) -> Optional[Tuple[int, int]]:
    """(ACTIVE alerts, CRITICAL among them) from issues.read_ops_list's reading, or None when not read."""
    head = str(ops.get("head") or "")
    m = _OPS_TOTAL.search(head)
    if "error" in ops or not m:
        return None
    levels = head[m.end():].split(".", 1)[0]          # "-- CRITICAL 3, IMMEDIATE 3, WARNING 4"
    crit = _OPS_CRITICAL.search(levels)
    return int(m.group(1)), int(crit.group(1)) if crit else 0


def vc_count(alarms: Dict[str, Any]) -> Optional[Tuple[int, int]]:
    """(triggered alarms, red among them) from issues.read_vc_alarms's reading, or None when not read."""
    if "rows" not in alarms:
        return None
    head = str(alarms.get("head") or "")
    m = _VC_COUNT.search(head)
    if m:
        return int(m.group(1)), int(m.group(2))
    rows = alarms["rows"]
    if not rows and "알람이 없습니다" in head:
        return 0, 0
    return (len(rows), sum(1 for r in rows if str(r.get("status", "")).lower() == "red")) if rows else None


# NSX's two answers that say no alarm is open (nsx_mcp.query: no alarm at all; only resolved ones). Any other answer
# without rows is a count not read -- a condition the sentence did not give, a head this reader does not know.
_NSX_ZERO = re.compile(r"(?:해당하는 알람\(이\)가 없습니다\.|열린 NSX 알람 0개 \(해결된 것 포함 전체 \d+개\)\."
                       r"(?: 해결된 알람까지 보려면: '[^']*'\.)?)")
_NSX_LEVELS = ("CRITICAL", "HIGH", "MEDIUM", "LOW")


def read_nsx(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """issues.read_nsx_alarms's reading of nsx_query's alarm list, or {"rows": [], "total": 0} for NSX's own "no open
    alarm" answer (which has no table, so the shared reader calls it not an alarm table)."""
    if (isinstance(payload, dict) and not payload.get("error") and payload.get("data") == []
            and (payload.get("used") or {}).get("query") == "alarms"
            and _NSX_ZERO.fullmatch(str(payload.get("headline") or "").strip())):
        return {"head": str(payload["headline"]), "rows": [], "total": 0}
    return issues.read_nsx_alarms(payload)


def nsx_count(alarms: Dict[str, Any]) -> Optional[Tuple[int, Dict[str, int]]]:
    """(the alarms NSX lists -- open and acknowledged, its default -- and their count per severity) from read_nsx, or
    None when not read. The severities only when every row was shown: a page of them is not the whole's levels. A
    table read as no rows is not read either -- zero is said only by NSX's own zero answer (as ops_count, R783-7)."""
    if "rows" not in alarms:
        return None
    rows = alarms["rows"]
    if not rows:
        return (0, {}) if _NSX_ZERO.fullmatch(str(alarms.get("head") or "").strip()) else None
    total = max(int(alarms.get("total") or 0), len(rows))
    levels: Dict[str, int] = {}
    if len(rows) == total:
        for r in rows:
            sev = str(r.get("severity") or "").strip().upper()
            if sev:
                levels[sev] = levels.get(sev, 0) + 1
    return total, levels


FINE, NOT_FINE, UNKNOWN = "fine", "not fine", "unknown"
# Every product read said zero, but a product is not connected to this infrastructure (a legacy vCenter has no
# Operations; a gateway may mount one product of the two): what was seen is zero, and that is all it says (R783-6).
PARTIAL = "zero where seen"
OPS_KIND, VC_KIND = "Operations 진행 중 알림", "vCenter 트리거된 알람"
# NSX's open alarms, read only where nsx_query is mounted (review A783-1: an OPEN alarm there sat under "모두 정상"). An
# NSX this gateway does not mount is not said: the gateway cannot tell an infrastructure without NSX from one whose NSX
# is not connected, and Logs, mounted or not, is not in the verdict either. The instance's other NSX Managers (a workload
# domain's own, a fleet copy) are read too, each by name (review A783r2-1); they exist only where NSX is mounted
# (fleet.build_targets builds a copy from the mounted product).
NSX_KIND = "NSX 알람"
NSX_KEY = "nsx_alarms"


@dataclass
class Look:
    """What one infrastructure's reads say: the parts read as zero, the parts with something, the parts not read (with
    why), the vCenters among them by name, and the products this gateway does not ask about it."""
    zero: List[str] = field(default_factory=list)
    some: List[str] = field(default_factory=list)
    unread: List[str] = field(default_factory=list)
    absent: List[str] = field(default_factory=list)
    missed: List[str] = field(default_factory=list)      # vCenters of the infrastructure not read, by name
    kinds: List[str] = field(default_factory=list)       # what was read, OPS_KIND / VC_KIND
    # Said after the verdict, before the pointer to the summary: whose alarms the summary's section 3 shows, when the
    # verdict read more vCenters than the summary does.
    note: str = ""
    # Where the absent products are not connected: a legacy vCenter has no Operations of its own ("이 인프라에"); a gateway
    # may mount only one of the two ("이 게이트웨이에").
    where: str = "이 인프라에"
    # The other registered infrastructures this answer did not look at: with BRCM_ISSUES_ASK=off or BRCM_INFRA=off the
    # one-infrastructure summary answers a gateway that registers several, and "모두 정상" over the mounted one alone
    # was said with a legacy vCenter's red alarm unread (review R783r2-1). Zero where seen, never fine.
    unseen: List[str] = field(default_factory=list)

    @property
    def state(self) -> str:
        if self.some:
            return NOT_FINE
        if self.unread or not self.zero:
            return UNKNOWN
        return PARTIAL if self.absent or self.unseen else FINE

    def seen(self) -> str:
        return "·".join(self.kinds)


def _why(read: Dict[str, Any]) -> str:
    why = str(read.get("error") or FAILED)
    return why.replace("Operations 가 ", "").replace("vCenter 가 ", "").replace("NSX 가 ", "")


def _ops_part(look: Look, ops: Dict[str, Any]) -> None:
    got = ops_count(ops)
    if got is None:
        look.unread.append(f"Operations 진행 중 알림({_why(ops) if 'error' in ops else '알림 수를 읽지 못함'})")
        return
    look.kinds.append(OPS_KIND)
    if got[0]:
        look.some.append(f"Operations 진행 중 알림 {got[0]}건" + (f"(CRITICAL {got[1]})" if got[1] else ""))
    else:
        look.zero.append("Operations 진행 중 알림 0건")


def _vc_part(look: Look, alarms: Dict[str, Any], whose: str = "") -> None:
    got = vc_count(alarms)
    label = f"vCenter{f'({whose})' if whose else ''} 트리거된 알람"
    if got is None:
        look.unread.append(f"{label}({_why(alarms) if 'error' in alarms else '알람 수를 읽지 못함'})")
        if whose:
            look.missed.append(whose)
        return
    if VC_KIND not in look.kinds:
        look.kinds.append(VC_KIND)
    if got[0]:
        look.some.append(f"{label} {got[0]}건" + (f"(red {got[1]})" if got[1] else ""))
    else:
        look.zero.append(f"{label} 0건")
    # The clusters the summary under this verdict calls red or yellow (issues.read_vcenter_only): never beside "정상".
    bad = (alarms.get("clusters") or {}).get("bad")
    if bad:
        look.some.append(f"vCenter{f'({whose})' if whose else ''} 클러스터 상태 주의 {issues.clusters_said(bad)}")


NSX_NOT_SUMMED = f" NSX 알람은 정리에 들지 않습니다 — '{issues.NSX_ALARM_REQUEST}' 로 봅니다."


def _nsx_part(look: Look, alarms: Dict[str, Any], whose: str = "") -> None:
    got = nsx_count(alarms)
    # Named as the vCenters are when the instance has more than one domain: "NSX 알람 0건" beside a workload domain's
    # NSX read as if every NSX of the instance had been looked at (review A783r2-1).
    label = f"NSX({whose}) 알람" if whose else NSX_KIND
    if got is None:
        look.unread.append(f"{label}({_why(alarms) if 'error' in alarms else '알람 수를 읽지 못함'})")
        return
    if NSX_KIND not in look.kinds:
        look.kinds.append(NSX_KIND)
    n, levels = got
    if not n:
        look.zero.append(f"{label} 0건")
        return
    order = list(_NSX_LEVELS) + sorted(k for k in levels if k not in _NSX_LEVELS)
    said = ", ".join(f"{k} {levels[k]}" for k in order if levels.get(k))
    look.some.append(f"{label} {n}건" + (f"({said})" if said else ""))
    # The summary under the verdict has no NSX section: the line says where the alarms it counts are seen -- once.
    if NSX_NOT_SUMMED not in look.note:
        look.note += NSX_NOT_SUMMED


AVI_KIND = "Avi 문제 객체"


def _avi_part(look: Look, avi: Optional[Dict[str, Any]]) -> None:
    """Avi's problem objects (issues.read_avi), counted only where avi_query is mounted (admin 12-06 21:11)."""
    avi = avi if isinstance(avi, dict) else {"error": FAILED}
    if "problems" not in avi:
        look.unread.append(f"Avi 문제 객체({str(avi.get('error') or FAILED).replace('Avi 가 ', '')})")
        return
    look.kinds.append(AVI_KIND)
    rows = avi["problems"]
    if rows:
        look.some.append(f"Avi 문제 객체 {avi.get('count', len(rows))}개")
    elif not avi.get("complete"):
        # A summary that could not read every inventory says nothing is wrong only where it looked.
        look.unread.append("Avi 문제 객체(일부 목록을 읽지 못함)")
    else:
        look.zero.append("Avi 문제 객체 0개")


def _password_part(look: Look, pw: Optional[Dict[str, Any]]) -> None:
    """Expired passwords (issues.read_passwords, the read the summary's line shows) are something not fine: "모두 정상"
    was said over "비밀번호 만료 4개 계정" in the summary under it (admin 12-16 23:00 put them in the summary). Expiring
    ones alone and a read that failed leave the verdict as it was: the verdict's parts are alerts and alarms, and a
    password read Operations could not answer is not one of the reads "모두 정상" lists."""
    if isinstance(pw, dict) and "error" not in pw and pw.get("expired"):
        look.some.append(f"비밀번호 만료 계정 {pw['expired']}개")


@dataclass
class NsxPlace:
    """One NSX Manager of the mounted instance other than the mounted one: a domain's fleet copy (its own client)."""
    name: str            # the NSX Manager's short name, its host when two share it; the domains' names without a host
    host: str            # what used.read is keyed by
    call: Any = None     # infra._copy_call on the copy


def _nsx_host(host: str) -> str:
    return (host or "").strip().split("://")[-1].split("/")[0].strip().lower().rstrip(".")


def nsx_places(one: Optional["infra.Infra"]) -> Tuple[str, List[NsxPlace]]:
    """(the mounted NSX's name, the instance's other NSX Managers to read) for the mounted infrastructure `one`.

    Each other domain of the same SDDC Manager with an NSX copy whose NSX Manager is not the mounted one, once per
    appliance: workload domains sharing an NSX Manager (fleet.same_appliance) are one read, and a domain sharing the
    mounted NSX is none. A mounted NSX whose host is not known (no NSX_HOST, SDDC Manager gave the management domain
    none) is not compared -- every other domain's NSX is read, as same_appliance answers None for a domain without
    one. A domain with no NSX account or no copy is left as it was (the reviewer's proposal): nothing can ask it."""
    from .fleet import _is_ip, _same_host, _short
    if one is None or one.platform != infra.VCF:
        return "", []
    mine = [t for t in infra._TARGETS
            if not t.domain.legacy and (t.domain.instance or "").lower() == one.name.lower()]
    primary = next((t for t in mine if t.primary), None)
    mounted = _nsx_host(os.getenv("NSX_HOST", "")) or (
        _nsx_host(primary.domain.nsx.host) if primary is not None and primary.domain.nsx else "")
    places: List[NsxPlace] = []
    for t in mine:
        acc, server = t.domain.nsx, t.servers.get("nsx")
        host = _nsx_host(acc.host) if acc is not None else ""
        if t.primary or not host or server is None:
            continue
        if mounted and _same_host(host, mounted):
            continue
        if any(_same_host(p.host, host) for p in places):
            continue
        places.append(NsxPlace(host if _is_ip(host) else _short(host), host,
                               infra._copy_call(server, acc, t)))
    own = (mounted if _is_ip(mounted) else _short(mounted)) if mounted else (primary.domain.name if primary else "")
    shorts = [p.name for p in places] + [own]
    for p in places:
        if shorts.count(p.name) > 1:
            p.name = p.host
    if own and shorts.count(own) > 1:
        own = mounted or own
    return own, places


async def read_nsx_places(places: List[NsxPlace], ask: Asker) -> List[Tuple[NsxPlace, Dict[str, Any]]]:
    """Each NSX Manager's alarm list, asked of its own fleet copy under `ask`'s limits, as read_sites asks the vCenters.

    Outside the router, so not the user's turn; infra._copy_call tells the copy's target (fleet.note_side_call), and
    the router asks the user's NSX list of that domain again on the next "나머지 보여줘" (FleetRouter._replay)."""
    async def read(place: NsxPlace) -> Tuple[NsxPlace, Dict[str, Any]]:
        key = f"{NSX_KEY}:{place.host}"
        got, why = await ask(key, "nsx_query", {"request": issues.NSX_ALARM_REQUEST}, via=place.call)
        if why:
            return place, {"error": OVER_LIMIT if ask.read.get(key) == "skipped" else why}
        return place, read_nsx(got)
    return list(await asyncio.gather(*(read(place) for place in places)))


Reads = List[Tuple["infra.Site", Dict[str, Any]]]


def look_mounted(mounted: Dict[str, bool], ops: Dict[str, Any], alarms: Dict[str, Any],
                 others: Optional[Reads] = None, own: str = "", nsx: Optional[Dict[str, Any]] = None,
                 nsx_others: Optional[List[Tuple[NsxPlace, Dict[str, Any]]]] = None, nsx_own: str = "",
                 avi: Optional[Dict[str, Any]] = None) -> Look:
    """The infrastructure the mounted products read: Operations' list and vCenter's alarms, as issues.run read them --
    its other vCenters (`others`: a VCF instance's workload domains, read_sites), each by name, and the mounted NSX's
    alarms (`nsx`, read_nsx_alarms) when nsx_query is mounted, with the instance's other NSX Managers (`nsx_others`,
    read_nsx_places). `own` names the mounted vCenter when there are others, so every vCenter line says whose;
    `nsx_own` the mounted NSX on the same rule -- an instance of more than one domain."""
    look = Look(where="이 게이트웨이에")
    if mounted.get("ops"):
        _ops_part(look, ops)
    else:
        look.absent.append("Operations")
    if mounted.get("vcenter"):
        _vc_part(look, alarms, own if others else "")
    else:
        look.absent.append("vCenter")
    for site, read in others or []:
        _vc_part(look, read, site.name)
    if others and mounted.get("vcenter"):
        look.note = f" 아래 정리의 vCenter 알람(3절)은 {own} 의 것입니다."
    if mounted.get("nsx"):
        named = bool(others or nsx_others)
        _nsx_part(look, nsx if nsx is not None else {"error": FAILED}, nsx_own if named else "")
        for place, read in nsx_others or []:
            _nsx_part(look, read, place.name)
    if mounted.get("avi"):
        _avi_part(look, avi)
    return look


def look_sites(one: "infra.Infra", reads: Reads) -> Look:
    """An infrastructure only its vCenters are asked about: each vCenter's alarms; a vCenter not asked is not read."""
    look = Look(absent=["Operations"])
    named = len(one.sites) > 1
    for site, alarms in reads:
        _vc_part(look, alarms, site.name if named else "")
    for site in one.sites[len(reads):]:
        look.unread.append(f"vCenter({site.name}) 트리거된 알람(묻지 않음 — 한 번에 {issues.VC_ONLY_SITES}대까지)")
        look.missed.append(site.name)
    return look


OVER_LIMIT = "묻지 않음 — 한 답에서 묻는 수를 넘음"


async def read_sites(sites: List["infra.Site"], ask: Asker) -> Reads:
    """Each vCenter's triggered alarms, asked of its own fleet copy (infra.Site.call) under `ask`'s limits; a vCenter
    past VC_ONLY_SITES, or past the call limit, is a read that says it was not asked -- never left out.

    The copy's own client, not the mounted vcenter_query: through the router the gateway's question became the user's
    last one, and the next "나머지 보여줘" continued that copy instead of the list the user was reading (review R783-5).
    infra._copy_call tells the copy's target of the question (fleet.note_side_call), so the router replays the user's
    list there instead."""
    async def read(site: "infra.Site") -> Tuple["infra.Site", Dict[str, Any]]:
        if site.call is None:
            return site, {"error": infra.NO_ACCOUNT}
        key = f"vcenter_alarms:{site.host}"
        got, why = await ask(key, "vcenter_query", {"request": VC_ALARM_REQUEST}, via=site.call)
        if why:
            return site, {"error": OVER_LIMIT if ask.read.get(key) == "skipped" else why}
        return site, issues.read_vc_alarms(got)
    asked = sites[:issues.VC_ONLY_SITES]
    reads = list(await asyncio.gather(*(read(site) for site in asked)))
    return reads + [(site, {"error": f"묻지 않음 — 한 번에 {issues.VC_ONLY_SITES}대까지"})
                    for site in sites[issues.VC_ONLY_SITES:]]


async def read_nsx_alarms(ask: Asker, key: str = NSX_KEY) -> Dict[str, Any]:
    """The mounted NSX's alarm list, under `ask`'s limits, read for its count alone.

    Not a turn of the conversation (fleet.SIDE_READ): NSX has no marked call, so its "나머지 보여줘" memory becomes this
    table. Behind the fleet router the default domain's NSX is a per-domain product like vCenter, and the router then
    asks the user's last NSX list again and pages to where the user was (FleetRouter._on_default). Without a router
    the hand-over answers that continuation itself (handover.NSX_SIDE_REST): the table is one the user never saw."""
    token = SIDE_READ.set(True)
    try:
        got, why = await ask(key, "nsx_query", {"request": issues.NSX_ALARM_REQUEST})
    finally:
        SIDE_READ.reset(token)
    if why:
        return {"error": OVER_LIMIT if ask.read.get(key) == "skipped" else why}
    return read_nsx(got)


def nsx_asked(read: Dict[str, str]) -> bool:
    """Whether this answer's reads put a question to the mounted NSX (`used.read` keys; a skipped one asked nothing)."""
    return any((key == NSX_KEY or key.endswith(":" + NSX_KEY)) and how != "skipped" for key, how in (read or {}).items())


def _absent(look: Look) -> str:
    return f", {'·'.join(look.absent)} 는 {look.where} 연결돼 있지 않아 보지 않음" if look.absent else ""


# The names of the infrastructures not looked at, this many at most; the count is always the whole.
UNSEEN_NAMES = 4


def _unseen(look: Look) -> str:
    if not look.unseen:
        return ""
    names = ", ".join(look.unseen[:UNSEEN_NAMES]) + (f" 외 {len(look.unseen) - UNSEEN_NAMES}개" if len(look.unseen) > UNSEEN_NAMES else "")
    return f"등록된 다른 인프라 {len(look.unseen)}개({names})는 보지 않음"


def _missed(look: Look) -> str:
    return f"확인하지 못한 vCenter {len(look.missed)}대: {', '.join(look.missed)}; " if look.missed else ""


def lead_line(look: Look, who: str = "") -> str:
    """The first sentence for one infrastructure: the answer to "괜찮아?" from what was read, and nothing more -- "모두
    정상" only when every product was connected, asked and read as zero; what was not looked at is said, never passed
    over (a small model copies this sentence alone)."""
    state = look.state
    if state == FINE:
        return (f"{who}모두 정상입니다 — {' · '.join(look.zero)}(지금 값, 로그 패턴은 판정에 넣지 않음).{look.note} "
                "아래는 같은 것을 읽은 정리입니다.")
    unseen = _unseen(look)
    if state == PARTIAL:
        why = "; ".join(part for part in (
            f"{'·'.join(look.absent)} 는 {look.where} 연결돼 있지 않아 보지 않음" if look.absent else "", unseen) if part)
        return (f"{who}{'이 인프라의 ' if unseen else ''}{look.seen()}만 확인했습니다 — {' · '.join(look.zero)}; {why}"
                "(지금 값, 로그 패턴은 판정에 넣지 않음)."
                f"{look.note} 아래는 같은 것을 읽은 정리입니다.")
    if state == NOT_FINE:
        return (f"{who}정상이 아닌 것이 있습니다 — {' · '.join(look.some)}"
                + (f"; {_missed(look)}읽지 못한 것: {' · '.join(look.unread)}" if look.unread else "")
                + (f"; {unseen}" if unseen else "") + f".{look.note} 아래는 주요 이슈 정리입니다.")
    told = " · ".join(look.unread) or "읽은 것이 없음"
    return (f"{who}확인하지 못한 것이 있어 정상이라고 말할 수 없습니다 — {_missed(look)}읽지 못한 것: {told}"
            + (f"; 읽은 것: {' · '.join(look.zero)}" if look.zero else "") + (f"; {unseen}" if unseen else "")
            + f".{look.note} 아래는 읽은 것의 정리입니다.")


# ------------------------------------------------------------------ G-65 with two or more infrastructures
FINE_NOTE = ("Each line is that infrastructure's Operations ACTIVE alerts and vCenter triggered alarms now (and its "
             "NSX Managers' open alarms where the line names them), read for this answer. Print `reply` as is. A line that says 확인 못 함 was not read: never call it normal; a line that says "
             "…만 확인 saw only that product. Do not add issues or causes of your own; `next` analyses one infrastructure.")


def _line(one: "infra.Infra", look: Look, short: bool) -> str:
    name = one.shown
    state = look.state
    if state == FINE:
        return f"- {name}: 정상" + ("" if short else f" — {' · '.join(look.zero)}")
    if state == PARTIAL:
        return f"- {name}: {look.seen()}만 확인 — " + ("0건" if short else f"{' · '.join(look.zero)}{_absent(look)}")
    if state == NOT_FINE:
        return f"- {name}: 정상 아님 — {' · '.join(look.some)}" + (
            "" if short or not look.unread else f"; 읽지 못한 것: {' · '.join(look.unread)}")
    return f"- {name}: 확인 못 함" + ("" if short else f" — {' · '.join(look.unread) or '읽은 것이 없음'}")


def _first(looks: List[Tuple["infra.Infra", Look]]) -> str:
    n = len(looks)
    bad = [one.shown for one, look in looks if look.state == NOT_FINE]
    unknown = [one.shown for one, look in looks if look.state == UNKNOWN]
    missed = [name for _, look in looks for name in look.missed]
    told = f" 확인하지 못한 vCenter {len(missed)}대: {', '.join(missed)}." if missed else ""
    if bad:
        return (f"등록된 인프라 {n}개 중 {len(bad)}개에 정상이 아닌 것이 있습니다: {', '.join(bad)}."
                + (f" 확인하지 못한 인프라 {len(unknown)}개: {', '.join(unknown)}." if unknown else "") + told)
    if unknown:
        return (f"확인하지 못한 인프라가 있어 모두 정상이라고 말할 수 없습니다 — 확인 못 함 {len(unknown)}개: "
                f"{', '.join(unknown)}.{told}")
    partial = [(one, look) for one, look in looks if look.state == PARTIAL]
    if partial:
        # Zero wherever it looked, but not everything was looked at. The "cannot say" comes first: "읽은 것은 모두
        # 0건입니다" at the head of the sentence is the shape a small model copies as "모두 정상" (review R783r2-4).
        by_seen: Dict[Tuple[str, str], List[str]] = {}
        for one, look in partial:
            by_seen.setdefault(("·".join(look.absent), look.seen()), []).append(one.shown)
        why = "; ".join(f"{', '.join(names)} 은 {absent} 에 연결돼 있지 않아 {seen}만 봤습니다"
                        for (absent, seen), names in by_seen.items())
        # What each fully read infrastructure was read for: the mounted one's NSX alarms too, when NSX is mounted.
        by_full: Dict[str, List[str]] = {}
        for one, look in looks:
            if look.state == FINE:
                by_full.setdefault(look.seen(), []).append(one.shown)
        both = (" — " + "; ".join(f"{', '.join(names)}: {seen}" for seen, names in by_full.items())) if by_full else ""
        return (f"모두 정상인지는 말할 수 없습니다 — {why}. 읽은 것은 모두 0건입니다{both}"
                "(로그 패턴은 판정에 넣지 않음).")
    kinds: List[str] = []
    for _one, look in looks:
        kinds += [kind for kind in look.kinds if kind not in kinds]
    return (f"등록된 인프라 {n}개 모두 정상입니다 — 인프라마다 지금의 {'·'.join(kinds)}을 봤습니다"
            "(로그 패턴은 판정에 넣지 않음).")


def _same_instance(one: "infra.Infra", call: Call) -> List["infra.Site"]:
    """The vCenters of `one` other than the mounted one (a VCF instance's workload domains)."""
    return [site for site in one.sites if site.call is not call]


def _overall(looks: List[Tuple["infra.Infra", Look]]) -> str:
    states = [look.state for _, look in looks]
    for state in (NOT_FINE, UNKNOWN, PARTIAL):
        if state in states:
            return state
    return FINE


async def estate_fine(call: Call, mounted: Dict[str, bool], estate: List["infra.Infra"],
                      limit: Optional[int] = None) -> Dict[str, Any]:
    """One line an infrastructure, the verdict over all of them first, chips for those that are not fine (then those
    not read): the summary of that one. The mounted products are asked issues.run's sentences; every other vCenter --
    a legacy one, another VCF instance's, a workload domain of the mounted instance -- its own copy (read_sites), all
    in parallel under the summary's time and call limits."""
    limit = limit or issues.cap()
    ask = Asker(call, issues.CALL_TIMEOUT, issues.TOTAL_BUDGET, issues.MAX_CALLS + (1 if mounted.get("avi") else 0))

    async def one_of(one: "infra.Infra") -> Look:
        own = next((site for site in one.sites if site.call is call), None)
        if own is not None:
            async def ops_lane():
                if not mounted.get("ops"):
                    return {}
                got, why = await ask(f"{one.shown}:ops_alerts", "ops_query", {"request": issues.OPS_LIST_REQUEST})
                listed = issues.read_ops_list(got) if not why else {"error": why}
                # Asked last, an answer Operations shows whole: its "나머지 보여줘" memory is then nothing, not the
                # second level of a list the user never saw -- this answer shows counts only (review R783-5). Not
                # read; its failure changes nothing here. Operations has no marked call, so the list the user was
                # reading before is not continued either (CLAUDE.md, the limit).
                await ask(f"{one.shown}:ops_objects", "ops_query", {"request": issues.OPS_BY_OBJECT_REQUEST})
                return listed

            async def vc_lane():
                if not mounted.get("vcenter"):
                    return {}
                # Not a turn of the conversation (fleet.SIDE_READ): the router keeps the user's list to continue.
                token = SIDE_READ.set(True)
                try:
                    got, why = await ask(f"{one.shown}:vcenter_alarms", "vcenter_query", {"request": VC_ALARM_REQUEST})
                finally:
                    SIDE_READ.reset(token)
                return issues.read_vc_alarms(got) if not why else {"error": why}

            async def nsx_lane():
                return await read_nsx_alarms(ask, f"{one.shown}:{NSX_KEY}") if mounted.get("nsx") else None

            async def avi_lane():
                if not mounted.get("avi"):
                    return None
                got, why = await ask(f"{one.shown}:avi_summary", "avi_query", {"request": issues.AVI_SUMMARY_REQUEST})
                return issues.read_avi(got) if not why else {"error": why}
            others = _same_instance(one, call)
            nsx_own, places = nsx_places(one) if mounted.get("nsx") else ("", [])
            ops, alarms, nsx, reads, nsx_reads, avi = await asyncio.gather(
                ops_lane(), vc_lane(), nsx_lane(), read_sites(others, ask), read_nsx_places(places, ask), avi_lane())
            return look_mounted(mounted, ops, alarms, reads, own.name, nsx, nsx_reads, nsx_own, avi)
        reads = await read_sites(one.sites, ask)
        return look_sites(one, reads)

    asked = estate[:FINE_INFRAS]
    looks = list(zip(asked, await asyncio.gather(*(one_of(one) for one in asked))))
    for one in estate[FINE_INFRAS:]:
        looks.append((one, Look(unread=[f"묻지 않음(한 번에 인프라 {FINE_INFRAS}개까지)"])))

    def chip(one: "infra.Infra") -> str:
        found = issues.named_pick(issues.chip_for(one), "", estate)
        return issues.chip_for(one) if found is not None and found[0] is one else ""
    ordered = ([one for one, look in looks if look.state == NOT_FINE]
               + [one for one, look in looks if look.state == UNKNOWN])
    chips = [c for c in (chip(one) for one in ordered) if c][:infra.CHIPS]
    base = {"status": "ok", "ok": True, "note": FINE_NOTE,
            "used": {"source": FINE_SOURCE, "view": "verdict", "verdict": _overall(looks),
                     "infrastructures": {one.shown: look.state for one, look in looks}, "read": ask.read}}
    first = _first(looks)

    def shaped(short: bool, n: int, lines: bool = True) -> Dict[str, Any]:
        body = [first] + ([_line(one, look, short) for one, look in looks] if lines else [])
        return dict(base, reply="\n".join(body), **({"next": chips[:n]} if n else {}))
    # The lines say which infrastructure is which; the chips are the way on. Past the cap the detail of each line goes
    # first, then chips from the last, then the lines; the first sentence -- the answer -- stays.
    for short in (False, True):
        out = shaped(short, len(chips))
        if wire_len(out) <= limit:
            return out
    for n in range(len(chips) - 1, -1, -1):
        out = shaped(True, n)
        if wire_len(out) <= limit:
            return out
    return shaped(True, 0, lines=False)


async def answer(call: Call, mounted: Dict[str, bool], request: str, name: str = "",
                 limit: Optional[int] = None) -> Dict[str, Any]:
    """issues.answer for a "괜찮아?" sentence: the same reads and the same summary, with the verdict as the first line; with
    two or more infrastructures and none chosen, the line an infrastructure (estate_fine) in place of the question.
    The mounted infrastructure's other vCenters are read beside the summary (issues.run's `side`): a verdict over the
    management domain alone said "모두 정상" with a workload domain's red alarm unread (review R783-1)."""
    estate = infra.infras(call) if mounted.get("vcenter") else []
    mine = next((one for one in estate if any(site.call is call for site in one.sites)), None)
    def lead_of(who: str = "", unseen: Tuple[str, ...] = ()):
        own = next((site.name for site in (mine.sites if mine else []) if site.call is call), "")

        def lead(ops, alarms, besides=None):
            besides = besides or {}
            look = look_mounted(mounted, ops, alarms, besides.get("sites"), own, besides.get("nsx"),
                                besides.get("nsx_sites"), besides.get("nsx_own", ""), besides.get("avi"))
            _password_part(look, besides.get("passwords"))
            look.unseen = list(unseen)
            # The verdict in `used` as with several infrastructures, measured with the answer (review A783-2: with one
            # infrastructure it was in the reply's words alone).
            return lead_line(look, who), {"verdict": look.state}
        return lead

    def side_of(one: Optional["infra.Infra"]):
        # Beside the summary's three lanes, under its Asker: the instance's other vCenters, and the mounted NSX's alarms
        # (review A783-1) -- the summary itself reads neither.
        others = _same_instance(one, call) if one is not None else []
        # The instance's other NSX Managers beside the mounted one (review A783r2-1), on the same rule as its vCenters.
        nsx_own, places = nsx_places(one) if mounted.get("nsx") else ("", [])

        async def side(ask: Asker) -> Dict[str, Any]:
            nsx, sites, nsx_sites = await asyncio.gather(
                read_nsx_alarms(ask) if mounted.get("nsx") else _nothing(), read_sites(others, ask),
                read_nsx_places(places, ask))
            return {"sites": sites, "nsx": nsx, "nsx_sites": nsx_sites, "nsx_own": nsx_own}
        return side

    if not (issues.ask_enabled() and infra.enabled() and mounted.get("vcenter")) or len(estate) < 2:
        # The mounted infrastructure's summary. With BRCM_ISSUES_ASK=off or BRCM_INFRA=off it answers a gateway that
        # registers several (infra.infras reads the configuration whatever the switches), so the line says whose it is
        # and the ones it did not look at, and is never "모두 정상" (review R783r2-1).
        unseen = tuple(one.shown for one in estate if one is not mine)
        who = f"{mine.shown} 인프라: " if unseen and mine is not None else ""
        return await issues.run(call, mounted, request, limit, lead_of(who, unseen), side_of(mine))
    found = issues.named_pick(request, name, estate) or await issues.family_pick(request, estate)
    if found is None:
        return await estate_fine(call, mounted, estate, limit)
    one, rest = found
    who = f"{one.shown} 인프라: "
    if one is mine:
        return await issues.run_one(one, call, mounted, rest, limit, lead_of(who), side_of(one))

    def lead_sites(reads: Reads) -> Tuple[str, Dict[str, Any]]:
        look = look_sites(one, reads)
        return lead_line(look, who), {"verdict": look.state}
    return await issues.run_vcenter_only(one, estate, call, limit, lead_sites)


async def _nothing() -> None:
    return None


# ------------------------------------------------------------------ G-67: the state of what?
ASK_REPLY = "무엇의 상태를 볼까요? 아직 아무것도 조회하지 않았습니다 — 아래에서 골라 주세요."
ASK_NOTE = ("This is a question to the user, not a result: nothing was looked up. Show the reply as written with the "
            "choices, and do not add findings, counts or a verdict.")
# The product question for a word of the sentence: only a sentence main answers with that word's own table (each chip
# pressed on the admin's three-infrastructure lab, test_state_fine). The first three answer on vcenter_query and on
# ops_query; the last four are vCenter's tables and no_match on ops_query, as on main -- the chip is a question of
# vCenter's, which the model sends to vcenter_query. Other words get the summary's chip alone: "DRS 설정 보여줘",
# "리소스 풀 목록 보여줘", "실패한 작업 보여줘" are no_match on both; "ESXi 호스트 하드웨어 상태 보여줘" answers VM hardware versions.
PRODUCT_CHIPS: Tuple[Tuple["re.Pattern[str]", str], ...] = (
    (re.compile(r"(?<![a-z])(?:vmotion|vmk|vmkernel)(?![a-z])", re.I), "호스트별 vMotion VMkernel MTU 보여줘"),
    (re.compile(r"(?<![a-z])(?:ha|drs)(?![a-z])", re.I), "클러스터 목록 HA DRS 보여줘"),
    (re.compile(r"(?<![a-z])tools(?![a-z])", re.I), "VMware Tools 상태 보여줘"),
    (re.compile(r"스냅\s*샷|(?<![a-z])snapshots?(?![a-z])", re.I), "스냅샷 있는 VM 보여줘"),
    (re.compile(r"전원|(?<![a-z])power(?![a-z])", re.I), "VM 전원 상태별 개수"),
    (re.compile(r"업링크|(?<![a-z])(?:uplinks?|vmnic|nic)(?![a-z])", re.I), "호스트 업링크 상태 보여줘"),
    (re.compile(r"연결(?!\s*(?:된|돼|되어|되는))|(?<![a-z])connection(?![a-z])", re.I), "ESXi 호스트 연결 상태 보여줘"),
)
# The chips that answer on ops_query too (the test presses them there as well).
BOTH_TOOLS = 3
def chips_for(request: str, estate: List["infra.Infra"], vcenter_mounted: bool) -> List[str]:
    """The summary first -- of each infrastructure by name when the summary would ask which (two or more registered),
    so the chip is not a second question -- then the product question for the sentence's word, if the table has one."""
    if issues.ask_enabled() and infra.enabled() and vcenter_mounted and len(estate) >= 2:
        def chip(one: "infra.Infra") -> str:
            found = issues.named_pick(issues.chip_for(one), "", estate)
            return issues.chip_for(one) if found is not None and found[0] is one else ""
        out = [c for c in (chip(one) for one in estate) if c][:3]
    else:
        out = [issues.BACK_CHIP]
    product = next((chip for rx, chip in PRODUCT_CHIPS if rx.search(request or "")), "")
    return out + ([product] if product else [])


def ask_what(request: str, mounted_tools) -> Dict[str, Any]:
    """The question back: nothing is called (the registered infrastructures are read from the configuration only)."""
    estate = infra.infras(infra._no_call) if infra.enabled() else []
    return {"status": "ok", "ok": True, "reply": ASK_REPLY, "note": ASK_NOTE,
            "next": chips_for(request, estate, "vcenter_query" in mounted_tools),
            "used": {"source": ASK_SOURCE, "view": "question"}}
