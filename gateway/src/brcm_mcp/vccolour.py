"""Why the vCenter is RED/ORANGE/YELLOW, asked as "왜 vc가 레드야" (demo, 2026-11-19).

The fleet summary paints the vCenter ORANGE and offers "<object> 이 왜 RED 상태야?" chips, but which objects get a chip
moved with the alert order (the vSAN cluster and esx11 came first on 11-19), so the vCenter's own chip was gone and the
admin typed the question instead. Typed, it reached no answer: Operations knows neither "vc" nor "레드" ("no_match"),
and with "vCenter" it looked the word up as an object kind and failed. The model then wrote the colour's reason itself.

What the question wants is two facts the products already give, side by side and with their sources (no verdict):
  ① Operations: the ACTIVE alerts behind the vCenter object's colour -- the same "<name> 이 왜 RED 상태야?" answer the
     chip asks (incident.ops_request), for the vCenter this gateway mounts (VC_HOST, the name Operations knows it by).
  ② vCenter: its triggered alarms. A vCenter goes ORANGE in Operations mostly because of what it manages -- on 11-19 a
     host that stopped responding (esx11) -- and only vCenter's own alarm list says which host. A host whose alarm is a
     connection fault gets the chip that opens the three-product analysis of that host ("<host> 응답없음 원인 분석").

Which vCenter: Operations is asked first as it answers the vCenter kind itself ("vCenter 이 왜 RED 상태야?", no name) --
with one vCenter it names it, with two or more (a VCF management and workload domain) it asks which, and that question
is the answer (review R743-1: picking VC_HOST read the clean management vCenter while the workload one was RED). Only
when that read fails is the mounted vCenter (VC_HOST) asked by name. vCenter's alarms are the mounted vCenter's, so when
Operations named another vCenter they are not shown beside it.

Limit: Operations has no marked call, so this answer's ops_query replaces Operations' "나머지 보여줘" memory (infrafleet's
limit too).

Only a sentence that names the vCenter by the word ("vc", "vCenter", "브이센터") and no object, with a colour and a
cause word, and no how-to, log or change word (asks). BRCM_VC_COLOUR=off turns it off; the merged reply's cap is
BRCM_VC_COLOUR_CHARS (default: Operations' cap, then 2800); each product call has BRCM_INCIDENT_TIMEOUT.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

from . import incident
from .vmtopo import fullest_fitting

ROUTE = "vcenter-colour"

# The vCenter said as a word, not inside a name ("ks-vcs9" holds "vc"). Korean particles may follow ("vc가", "vc 는").
_VC_WORD = re.compile(r"(?<![A-Za-z0-9_.\-])(?:vc|vcsa|vcenter|v\s*센터|브이\s*센터)(?![A-Za-z0-9_.\-])", re.I)
# The colours, in letters and in Hangul transliteration ("레드" was what the admin typed).
_COLOURS = (("RED", re.compile(r"(?<![a-z])red(?![a-z])|레드|빨간|빨강|빨갛|붉", re.I)),
            ("ORANGE", re.compile(r"(?<![a-z])orange(?![a-z])|오렌지|주황", re.I)),
            ("YELLOW", re.compile(r"(?<![a-z])yellow(?![a-z])|옐로우?|노란|노랑|노랗", re.I)))
_CAUSE = re.compile(r"원인|이유|왜|무슨\s*일|\bwhy\b|root\s*cause", re.I)
# Not this answer: a procedure, the logs, a change history, a fix or a document (handover._COLOUR_NOT's words), or a
# comparison -- each keeps the route it had.
# Another object said by its kind ("vCenter 에서 호스트가 왜 빨간색이야", "vCenter 의 VKS 클러스터"), a past time ("어젯밤 2시",
# "이었어"), another subject (certificates, packet drops) or every vCenter: each was answered elsewhere on main (R743-3, -8).
_OTHER_THING = re.compile(
    r"호스트|(?<![a-z])hosts?(?![a-z])|esxi?(?![a-z])|클러스터|clusters?|(?<![a-z])vms?(?![a-z])|가상\s*머신|데이터\s*스토어|"
    r"datastores?|데이터\s*센터|datacenters?|vsan|supervisor|슈퍼바이저|vks|tkg|파드|pods?(?![a-z])|nsx|엣지|edge|"
    r"인증서|certificates?|드롭|drops?(?![a-z])|패킷|packets?|"
    r"어제|어젯|지난|그제|이었|였어|였나|였던|\d+\s*시(?![간작])|ago(?![a-z])|yesterday|"
    r"모든|전체|별로|각\s*vcenter|(?<![a-z])all(?![a-z])|every", re.I)
_NOT = re.compile(r"로그|logs?\b|syslog|이벤트|events?\b|변경|바뀐|바뀌|수정|changed?\b|해결|조치|kb\b|문서|가이드|guide|"
                  r"방법|절차|어떻게|하려면|how\b|비교|compare|설정|config", re.I)


def enabled() -> bool:
    return os.getenv("BRCM_VC_COLOUR", "on").strip().lower() not in ("0", "off", "false", "no")


def cap() -> int:
    return incident._chars("BRCM_VC_COLOUR_CHARS", "OPS_MAX_RESPONSE_CHARS")


def vcenter_name() -> str:
    """The mounted vCenter as Operations names it: VC_HOST without scheme, port or path (IPv6 brackets too)."""
    value = (os.getenv("VC_HOST") or "").split("://")[-1].strip().split("/", 1)[0]
    if value.startswith("["):
        return value[1:].split("]", 1)[0]
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


def is_vcenter_word(name: str) -> bool:
    """A `name` that is the vCenter itself ("vc", "vCenter", VC_HOST): no other object named (R743-5)."""
    value = (name or "").strip()
    return bool(value) and (bool(_VC_WORD.fullmatch(value)) or value.lower() == vcenter_name().lower())


def colour_of(text: str) -> str:
    """The colour the sentence asks about, "" when none."""
    for name, pattern in _COLOURS:
        if pattern.search(text or ""):
            return name
    return ""


def asks(request: str, name: str, names_in_sentence: bool) -> bool:
    """"왜 vc가 레드야", "vCenter 왜 ORANGE 야?" -- the vCenter's colour by the word, with no object named."""
    text = request or ""
    if not enabled() or not vcenter_name():
        return False
    if (name and not is_vcenter_word(name)) or names_in_sentence:
        return False                      # an object is named (one or several): its own colour route answers for it
    return bool(_VC_WORD.search(text) and colour_of(text) and _CAUSE.search(text) and not _NOT.search(text)
                and not _OTHER_THING.search(text))


def _status(value: str) -> str:
    v = (value or "").lower()
    if any(w in v for w in ("red", "빨강", "critical")):
        return "red"
    if any(w in v for w in ("yellow", "노랑", "warning")):
        return "yellow"
    return v


def connection_hosts(rows: List[Dict[str, str]]) -> List[str]:
    """ESXi hosts whose triggered alarm is a link fault (incident's own reading of such an alarm), worst first."""
    out: List[str] = []
    for r in sorted(rows, key=lambda r: _status(r.get("status", "")) != "red"):
        entity = r.get("entity", "")
        if incident.HOST_LIKE.search(entity) and (incident.CONNECTION_FAULT.search(r.get("alarm", ""))
                                                  or incident._CONN_ALERT.search(r.get("alarm", ""))):
            if entity not in out:
                out.append(entity)
    return out


def _ops_part(vc: str, ops: Dict[str, Any], rows: int) -> str:
    head = f"### ① Operations — '{vc}' 의 진행 중(ACTIVE) 알림 (상태 색의 근거)"
    if "error" in ops:
        return f"{head}\n읽지 못함 — {ops['error']}."
    if not ops.get("total"):
        return f"{head}\n이 객체에 진행 중 알림 없음 — 색의 근거는 확인하지 못함."
    lines = [f"{head}\n알림 {ops['total']}건" + (f" ({ops['levels']})" if ops.get("levels") else "") + "."]
    if rows:
        lines.append("| 알림 | 심각도 | 건수 | 최근 |\n|---|---|---|---|")
        lines += [f"| {r['alert']} | {r['severity']} | {r['count']} | {r['last']} |" for r in ops["rows"][:rows]]
        if len(ops["rows"]) > rows:
            lines.append(f"(표에 없는 알림 {len(ops['rows']) - rows}건 더)")
        elif ops.get("shown") and len(ops["rows"]) < ops["total"]:
            # Operations lists the worst level only; the rest are counted above, not hidden.
            lines.append(f"(Operations 가 {ops['shown']} 단계만 표에 보임 — 전체는 \"{vc} 알림 보여줘\")")
    return "\n".join(lines)


def _vc_part(vc: str, alarms: Dict[str, Any], rows: int) -> str:
    head = f"### ② vCenter({vc}) — 트리거된 알람"
    if "error" in alarms:
        return f"{head}\n읽지 못함 — {alarms['error']}."
    if alarms.get("skipped"):
        return f"{head}\n{alarms['skipped']}"
    if alarms.get("unsure"):
        head = f"{head}\n{alarms['unsure']}"
    found = alarms.get("rows") or []
    if not found:
        return f"{head}\n트리거된 알람 0건 — 문제가 없다는 뜻은 아닙니다(알람이 정의되지 않은 상태는 여기 나오지 않음)."
    # The headline's counts are the whole list's; the rows are what fit the product's cap (R743-2: 22 rows of 34).
    total, red, yellow = alarms.get("total") or len(found), alarms.get("red"), alarms.get("yellow")
    if red is None:
        red = sum(1 for r in found if _status(r.get("status", "")) == "red")
        yellow = sum(1 for r in found if _status(r.get("status", "")) == "yellow")
    lines = [f"{head} {total}건 (red {red} · yellow {yellow})"
             + (f" — vCenter 가 표에 준 것은 {len(found)}건" if total > len(found) else "") + "."]
    ordered = sorted(found, key=lambda r: {"red": 0, "yellow": 1}.get(_status(r.get("status", "")), 2))
    if rows:
        lines.append("| 알람 | 대상 | 상태 | 시각 |\n|---|---|---|---|")
        lines += [f"| {r['alarm']} | {r['entity']} | {r['status']} | {r['time']} |" for r in ordered[:rows]]
        if total > rows:
            lines.append(f"(표에 없는 알람 {total - min(rows, len(ordered))}건 더 — 전체는 \"vCenter 트리거된 알람 보여줘\")")
    hosts = connection_hosts(found)
    if hosts:
        some = f" 외 {len(hosts) - 3}대(표에 받은 것 기준 {len(hosts)}대)" if len(hosts) > 3 else ""
        lines.append(f"연결 문제 알람이 걸린 호스트: {', '.join(hosts[:3])}{some} — 이 호스트의 원인 분석은 아래 질문으로 이어집니다.")
    return "\n".join(lines)


def compose(vc: str, colour: str, ops: Dict[str, Any], alarms: Dict[str, Any], detail: int) -> str:
    # Neutral: the colour asked is the user's word, not Operations' (R743-4 -- the fleet picture had it ORANGE).
    first = (f"**vCenter({vc}) 상태 색의 근거** — 물으신 색({colour})의 근거로 Operations 진행 중 알림과 vCenter 트리거된 "
             "알람을 나란히 적습니다. 원인을 단정하지 않습니다.")
    if detail < 0:
        # The smallest: one line per product (R743-7, a 600 cap).
        o = ops.get("error") or f"알림 {ops.get('total', 0)}건" + (f" ({ops['levels']})" if ops.get("levels") else "")
        a = alarms.get("error") or alarms.get("skipped") or f"트리거된 알람 {alarms.get('total') or len(alarms.get('rows') or [])}건"
        return f"**vCenter({vc}) 상태 색의 근거**(물은 색 {colour}, 원인 단정 안 함)\n① Operations: {o}\n② vCenter: {a}"
    sizes = {3: (5, 6), 2: (3, 4), 1: (2, 2), 0: (0, 0)}[detail]
    return "\n\n".join([first, _ops_part(vc, ops, sizes[0]), _vc_part(vc, alarms, sizes[1])])


def followups(vc: str, ops: Dict[str, Any], alarms: Dict[str, Any]) -> List[str]:
    hosts = connection_hosts(alarms.get("rows") or [])
    chips = [f"{h} 응답없음 원인 분석" for h in hosts[:2]]
    more = (["vCenter 트리거된 알람 보여줘"] if "rows" in alarms else []) + \
        ([f"{vc} 알림 보여줘"] if "error" not in ops else []) + ["VCF 인프라 현황 보여줘"]   # no chip for a name Ops lacks
    return (chips + more)[:4]


_OPS_NAMED = re.compile(r"'([^']+)'\s*상태 색의 근거")
# Two or more: "vCenter 0개" is no question a name answers (R743b-3).
_OPS_ASKS_WHICH = re.compile(r"vCenter\s*(?:[2-9]|\d{2,})개.*어느 vCenter")


def _short(name: str) -> str:
    return (name or "").lower().split(".", 1)[0]


def same_vcenter(ops_name: str, mounted: str) -> Optional[bool]:
    """Is Operations' vCenter object the mounted vCenter? True / False when the names say so, None when they cannot
    (an IP, a display name an operator gave the adapter): then the alarms are shown with that said, not dropped as
    another vCenter's (R743b-1 -- a guess either way was the R743-1 axis again)."""
    a, b = (ops_name or "").strip().lower(), (mounted or "").strip().lower()
    if not a or not b:
        return None
    if a == b:
        return True
    def fqdn(x: str) -> bool:
        return bool(re.match(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+$", x)) and not re.match(r"^[\d.]+$", x)

    def ip(x: str) -> bool:
        return bool(re.match(r"^[\d.]+$", x)) or ":" in x
    if fqdn(a) and fqdn(b):
        return False                     # two full names that differ: two machines
    if not ip(a) and not ip(b) and _short(a) == _short(b):
        return True                      # "ks-vcs9-mgmt" and "ks-vcs9-mgmt.rainbow.lab"
    return None


_ASKED_NAMES = re.compile(r"vCenter\s*\d+개\(([^)]*)\)")


async def run(request: str, mounted: Dict[str, bool], call: incident.Call, limit: Optional[int] = None) -> Dict[str, Any]:
    """Operations' colour basis for the mounted vCenter and vCenter's triggered alarms, merged (see the module note)."""
    import asyncio
    from .targets import _alarms_of
    vc = vcenter_name()
    colour = colour_of(request) or "RED"
    ask = incident.Asker(call, incident.CALL_TIMEOUT, incident.TOTAL_BUDGET)
    ops: Dict[str, Any] = {"error": incident.NOT_MOUNTED}
    alarms: Dict[str, Any] = {"error": incident.NOT_MOUNTED}

    async def nothing():
        return None, ""
    # The two products side by side (R743b-2: one after the other, a slow Operations ate the vCenter's time).
    ops_read, vc_read = await asyncio.gather(
        ask("ops_alerts", "ops_query", {"request": f"vCenter 이 왜 {colour} 상태야?"}) if mounted.get("ops") else nothing(),
        ask("vcenter_alarms", "vcenter_query", {"request": incident.VC_ALARM_REQUEST}) if mounted.get("vcenter") else nothing())
    if mounted.get("ops"):
        got, why = ops_read
        text = str((got or {}).get("reply") or (got or {}).get("suggested_reply") or "") if isinstance(got, dict) else ""
        if not why and _OPS_ASKS_WHICH.search(text):
            # Two or more vCenters in Operations: its question is the answer (R743-1), with a chip per vCenter it named
            # in the words its colour route reads (R743b-3).
            names = [n.strip() for n in (_ASKED_NAMES.search(text).group(1).split(",") if _ASKED_NAMES.search(text) else [])
                     if n.strip()]
            out = dict(got)
            if names:
                out["next"] = [f"{n} 이 왜 {colour} 상태야?" for n in names[:4]]
            return out
        ops = incident.read_ops(got) if not why else {"error": f"Operations 가 {why}"}
        named = _OPS_NAMED.search(text) if "error" not in ops else None
        if named:
            vc = named.group(1)
        elif not why:
            # Only an answer that came back without the basis is asked again by name; a timeout or a failed call is
            # said, not repeated (R743b-2).
            got, why = await ask("ops_alerts_named", "ops_query", {"request": incident.ops_request(vc), "name": vc})
            ops = incident.read_ops(got) if not why else {"error": f"Operations 가 {why}"}
    if mounted.get("vcenter"):
        same = same_vcenter(vc, vcenter_name())
        got, why = vc_read
        read = _alarms_of(got) if not why else None
        if same is False:
            alarms = {"skipped": f"Operations 가 고른 vCenter('{vc}')는 이 게이트웨이에 연결된 vCenter({vcenter_name()})와 "
                                 "이름이 달라 그 알람을 옆에 두지 않음."}
        elif why:
            alarms = {"error": f"vCenter 가 {why}"}
        elif read is None or read.why:
            alarms = {"error": (read.why if read else incident.FAILED)}
        else:
            alarms = {"rows": read.rows, "total": read.total, "red": read.red, "yellow": read.yellow}
            if same is None:
                alarms["unsure"] = (f"Operations 의 '{vc}' 와 연결된 vCenter({vcenter_name()})가 같은 장비인지 이름으로 "
                                    "확인하지 못함 — 아래 알람은 연결된 vCenter 의 것.")
    base = {"status": "ok", "ok": True,
            "note": ("Operations and vCenter read in one call; print `reply` as is and add no cause of your own. A part "
                     "that says 읽지 못함 was not read: do not fill it in."),
            "used": {"source": "gateway-vcenter-colour", "vcenter": vc, "colour": colour, "read": ask.read}}
    replies = (compose(vc, colour, ops, alarms, detail) for detail in (3, 2, 1, 0, -1))
    return fullest_fitting(base, replies, followups(vc, ops, alarms), limit or cap())
