"""A VM's load balancer, asked by the VM's name (admin 12-07 18:06, #959 A-01: "어떻게 묻든 VM + IP 로 답").

"web01 VM 이 붙은 로드밸런서 상태 알려줘" reached no answer: vCenter knows the VM and not Avi, and Avi knows pool
servers by their address and has no service called "web01" ("없습니다"). The two halves the products already give meet
here, in one call from the model's side:
  1. vCenter: the VM's guest address -- `vcenter_query("게스트 IP 보여줘", name=<VM>)`, `data.ip_address`.
  2. Avi: every pool that has that address as a server, the virtual service in front of each and the server's state --
     `avi_query("<address> 풀 멤버 상태")` (avi_mcp.check.members).
The answer is one table: VM, address, pool, virtual service, state.

What it never says: that the VM is behind no load balancer. vCenter reads the ONE primary address VMware Tools reports,
so a pool server on a second NIC's address is not found by it (admin decision 12-15: say so, do not conclude), and Avi
does not list the servers of a pool that takes them from an NSX group. A VM vCenter does not know, an address it could
not read and an Avi that did not answer are each said as that -- "확인 못 함", with what was read beside it.

Only a sentence that names ONE VM by the word ("web01 VM", "VM web01" -- a name with a digit, hyphen or dot in it --
or the tool's `name` with the VM word in the sentence) beside a load-balancer word of its own, with no address in it
(an address is Avi's own members answer), and nothing else but the words of an allow-list (asks): a cause, a how-to, a
time, a negation, an alarm, NSX's own load balancer and a second VM each keep the route they had.

A bare "로드밸런서"·"LB" with a VM's name went to NSX's own load balancer before (nsx_query, sweep lb_config). Where Avi is
mounted it is this answer now, and a miss says that NSX's load balancer was not looked at; with "NSX" in the sentence
it is NSX's as before. Only where avi_query and vcenter_query are both mounted. BRCM_VM_LB=off turns it off;
the reply's cap is BRCM_VM_LB_CHARS (default: vCenter's cap, then 2800); each product call has BRCM_INCIDENT_TIMEOUT.
BRCM_VM_LB_CHARS is this first step's cap only, read as written. The second step's room is BRCM_VM_LB_MEMBERS_CHARS, also
read as written (no model-length factor), else Avi's own cap x 1.3 (members_cap; QA r2 N2: one variable meant two things).

The second step (admin 12-15 14:54, cut to 12-16 13:48 "안 1"): Avi's OWN members answer ("Avi 10.9.8.7 풀 멤버 상태",
"web-pool 풀 멤버 상태", asked any way Avi already answers it) gets a VM column -- with_vm_names below. No new sentence is
taken: the payload decides (Avi's `kind` "members"), not the words.

Not here (the rest of A-01): "나머지 보여줘" past the members Avi's answer carries. Avi folds its table to its own cap
(AVI_MAX_RESPONSE_CHARS) and its `pools` field holds the rows shown only, so the addresses of the rest never reach the
gateway; Avi has no way yet to be asked "from the 16th on" (asked of A separately).
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from . import envswitch, incident
from .vmtopo import fullest_fitting, wire_len

ROUTE = "vm-load-balancer"

# The load balancer said as a word of its own -- never a part of a name ("Avi-se-kqzpr", "ks-lb01", "vip-web01" are VMs
# whose state, host and snapshots are vCenter's: QA r1 P1-1), so it is looked for after the VM's name is taken out, and a
# hyphen, a dot or a digit beside it makes it a name's part.
_LB = re.compile(r"로드\s*밸런[서싱]|load\s*balanc(?:er|ing)|(?<![\w.\-])(?:lb|alb|avi|vip)(?![\w.\-])|가상\s*서비스|"
                 r"virtual\s*services?|(?:풀|pool)\s*(?:멤버|서버|members?)|백엔드\s*풀", re.I)
# A VM's name as this answer reads one: a letter and a digit, hyphen, underscore or dot in it ("web01", "ks-web-01").
# A bare word next to "VM" is a word of the sentence, not a name ("Avi SE VM 상태" asked vCenter for a VM called "SE",
# "NSX Manager VM 의 VIP" for "Manager": QA r1 P1-1) -- a VM named by a bare word is taken from the tool's `name` only.
_NAME = r"[A-Za-z0-9][A-Za-z0-9_.\-]{1,62}"
_VM = r"(?:vm|가상\s*머신)"
_VM_AFTER = re.compile(rf"(?<![\w.\-])({_NAME})\s*(?:이라는|라는)?\s*{_VM}(?![a-z])", re.I)
_VM_BEFORE = re.compile(rf"(?<![a-z]){_VM}\s+({_NAME})(?![A-Za-z0-9_.\-])", re.I)
_VM_WORD = re.compile(rf"(?<![a-z]){_VM}(?![a-z])", re.I)
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
# A version is no VM's name ("v9.1 VM", "vSphere8 VM", "esxi-8.0 VM": checklist row 8, QA r2 P3-2) -- vCenter would be
# asked for an object called "v9.1". A VM really named so is taken from the tool's `name`.
_VERSION = re.compile(r"(?:v|ver|version|vsphere|vcenter|vcsa|esxi?|nsx(?:-?t)?|vcf|vsan|avi|pais)?[\s_.\-]*\d+(?:[._\-]\d+)*[a-z]?", re.I)
# The rest of the sentence is an allow-list (docs/KOREAN-PHRASING-CHECKLIST.md, rule 1): with the VM, the VM word and
# the load-balancer words out, every word left must be one of these. A time ("어제"), a negation ("말고"), an alarm, a
# change, NSX's own load balancer ("NSX", "세션테이블"), a second VM, a paging word -- none is here, so each keeps the
# route it had (QA r1 P1-2, P2-1). A forbid-list let all of those through.
_KNOWN = frozenset("""
이 그 해당 저 어느 어떤 무슨 뭐 뭐야 뭔지 어디 어디에
붙은 붙어 붙어있는 붙어있어 붙어있나 붙어있는지 있는 있어 있나 있는지 연결된 연결 속한 속해 들어간 든 쓰는 쓰고 사용 사용하는 사용중인 받는 타는 물린
뒤 뒤의 뒤에 앞 앞단 앞의 앞에 쪽 것 거 건
상태 현황 정보 확인 확인해줘 확인해주세요 조회 조회해줘 조회해주세요 알려줘 알려주세요 알려줄래 알려 보여줘 보여주세요 보여줄래 보여
줘 주세요 해줘 해주세요 부탁 부탁해 부탁해요 부탁드립니다 좀 지금 현재
a an the is are of for to in on behind which what show me tell status state current this that its it does do have has with
""".split())
_PARTICLES = re.compile(r"(?:이라는|라는|에서의|에서|으로|에게|한테|이랑|이|가|은|는|을|를|의|에|로|도|만|요)$")
_SPLIT = re.compile(r"[\s?!.,~:;()\[\]{}'\"`？！。、·/]+")
NOTE_PRIMARY = ("vCenter 는 VMware Tools 가 알려 준 대표 주소 하나만 읽습니다 — 둘째 NIC 의 주소로 풀에 든 서버, "
                "NSX 그룹으로 서버를 받는 풀은 여기서 찾지 못합니다.")


def enabled() -> bool:
    return envswitch.on("BRCM_VM_LB")


def cap() -> int:
    for key in ("BRCM_VM_LB_CHARS", "VC_MAX_RESPONSE_CHARS"):
        raw = (os.getenv(key) or "").strip()
        if raw.isdigit() and int(raw) > 0:
            return int(raw)
    return 2800


def _names(text: str) -> List[str]:
    found = [m.group(1) for rx in (_VM_AFTER, _VM_BEFORE) for m in rx.finditer(text)]
    return list(dict.fromkeys(n for n in found if re.search(r"[A-Za-z]", n) and re.search(r"[\d_.\-]", n)
                              and not _IPV4.fullmatch(n) and not _VERSION.fullmatch(n)))


def vm_named(request: str, name: str = "") -> str:
    """The one VM the sentence names by the word, or the tool's `name` when the sentence says "VM" and names none
    itself; "" for none or two."""
    text = request or ""
    found = _names(text)
    given = (name or "").strip()
    if len(found) == 1 and (not given or given.lower() == found[0].lower()):
        return found[0]
    if not found and given and not _IPV4.fullmatch(given) and _VM_WORD.search(text):
        return given
    return ""


def _known(word: str) -> bool:
    low = word.lower()
    once = _PARTICLES.sub("", low)
    # A particle standing alone is what was left of "VM 의", "VM 이" once the VM word went out.
    return low in _KNOWN or once in _KNOWN or once == "" or _PARTICLES.sub("", once) in _KNOWN


def asks(request: str, name: str = "") -> str:
    """The VM whose load balancer the sentence asks for, or "" when it is not this answer (see the module note)."""
    text = request or ""
    if not enabled() or _IPV4.search(text):
        return ""
    vm = vm_named(text, name)
    if not vm:
        return ""
    # The name out first: a load-balancer word inside it is the name's, and the name is no word to know.
    # ("web01VM": the VM word may be glued to it.)
    rest = re.sub(rf"(?<![\w.\-]){re.escape(vm)}(?=vm|[^A-Za-z0-9_.\-]|$)", " ", text, flags=re.I)
    if not _LB.search(rest):
        return ""
    rest = _VM_WORD.sub(" ", _LB.sub(" ", rest))
    return vm if all(_known(w) for w in _SPLIT.split(rest) if w) else ""


def compose(vm: str, ip: str, vc: Dict[str, Any], avi: Dict[str, Any], rows_n: int) -> str:
    """The reply for what was read. `vc`: {"ip"} / {"missing": line} / {"said": line} / {"no_ip": True} / {"error": why};
    `avi`: {"rows", "found", "complete"} / {"error": why}."""
    if "missing" in vc:
        return f"{vc['missing']} — Avi 풀 서버는 찾지 않았습니다."
    if "said" in vc:
        # vCenter's own sentence for what it could not answer (several of that name, no permission): kept as it wrote it.
        said = str(vc["said"]).strip()
        stop = "" if said.endswith((".", "!", "?")) else "."
        return f"VM '{vm}' 의 주소를 확인 못 함 — vCenter 의 답: {said}{stop} Avi 풀 서버는 찾지 않았습니다."
    if "error" in vc:
        return (f"VM '{vm}' 의 주소를 확인 못 함 — vCenter 가 {vc['error']}. 주소를 알아야 Avi 풀 서버를 찾을 수 있어 "
                "로드밸런서 쪽은 읽지 않았습니다.")
    if vc.get("no_ip"):
        # No cause is named: the name may be no VM, the VM off or without Tools, or its address not an IPv4 one.
        return (f"'{vm}' 의 게스트 IPv4 대표 주소를 확인 못 함 — vCenter 가 주소를 돌려주지 않았습니다(VM 이 아니거나, 꺼져 "
                "있거나, VMware Tools 가 IPv4 주소를 알려 주지 않은 경우). 주소를 알아야 Avi 풀 서버를 찾을 수 있어 "
                "로드밸런서 쪽은 읽지 않았습니다.")
    if "error" in avi:
        return (f"VM '{vm}' 의 게스트 대표 주소는 {ip} 입니다. Avi 풀·가상 서비스는 확인 못 함 — Avi 가 {avi['error']}.")
    rows = avi.get("rows") or []
    found = avi.get("found") if isinstance(avi.get("found"), int) else None
    if not rows and found:
        # Avi found pools with the address and its own cap left no server line in the payload: not read, never
        # "찾지 못했습니다" (QA r1 P2-2 -- an empty hand is not "none").
        return (f"VM '{vm}'(게스트 대표 주소 {ip})를 서버로 가진 Avi 풀이 {found}개 있습니다. 풀·가상 서비스·상태는 확인 못 함 — "
                f"Avi 의 답이 상한으로 줄어 서버 줄이 오지 않았습니다. Avi 컨트롤러에서 직접 확인이 필요합니다.")
    if not rows:
        # Never "붙어 있지 않습니다": the primary address alone was looked for, and Avi does not list every pool's servers.
        partly = "" if avi.get("complete", True) else " Avi 의 풀을 일부만 읽었습니다."
        return (f"VM '{vm}'(게스트 대표 주소 {ip})를 서버로 가진 Avi 풀을 찾지 못했습니다.{partly}\n\n"
                f"{NOTE_PRIMARY} 그래서 로드밸런서에 붙어 있지 않다고 단정하지 않습니다. NSX 자신의 로드밸런서는 여기서 보지 "
                "않았습니다.")
    # One line per pool, virtual service and state: a server on two ports is two of Avi's lines with the same three
    # values (the payload carries no port), shown once with the count (QA r1 P2-3).
    counted: Dict[tuple, int] = {}
    for r in rows:
        key = (str(r.get("pool") or "-"), str(r.get("vs") or "-"), str(r.get("state") or "?"))
        counted[key] = counted.get(key, 0) + 1
    pools = list(dict.fromkeys(k[0] for k in counted))
    down = sum(n for (_p, _v, st), n in counted.items() if st not in ("UP", "?"))
    unknown = sum(n for (_p, _v, st), n in counted.items() if st == "?")
    # What Avi found and what its answer carried are two numbers: only the pools shown are spoken for (P2-2).
    cut = found is not None and found > len(pools)
    head = (f"VM '{vm}'(게스트 대표 주소 {ip}) — 이 주소를 서버로 가진 Avi 풀 "
            + (f"{found}개 중 {len(pools)}개" if cut else f"{len(pools)}개")
            + (f", UP 아님 {down}곳" if down else ((", 보인 것은 모두 UP" if cut else ", 모두 UP") if not unknown else "")))
    keys = list(counted)[:rows_n]
    lines = [head, "", "| 풀 | 가상 서비스 | 상태 |", "|---|---|---|"]
    lines += [f"| {p} | {v} | {st}" + (f" (서버 줄 {counted[(p, v, st)]}개)" if counted[(p, v, st)] > 1 else "") + " |" for p, v, st in keys]
    tail: List[str] = []
    if len(counted) > len(keys):
        tail.append(f"…외 {len(counted) - len(keys)}줄은 줄였습니다.")
    if cut:
        tail.append(f"나머지 풀 {found - len(pools)}개는 Avi 의 답에 실리지 않아 확인 못 함.")
    if unknown:
        tail.append(f"상태를 읽지 못한 {unknown}곳(?)은 판정하지 않았습니다.")
    if not avi.get("complete", True):
        tail.append("Avi 의 풀을 일부만 읽었습니다 — 그 밖의 풀은 판단하지 않았습니다.")
    if down or any(n > 1 for n in counted.values()):
        tail.append(f"포트·DOWN 사유는 'Avi {ip} 풀 멤버 상태' 로.")
    # Where both load balancers are in use the bare word came here: say which one was read (QA r2 P3-6).
    tail.append("Avi 만 보았습니다(NSX 자신의 로드밸런서는 보지 않음).")
    tail.append(NOTE_PRIMARY)
    return "\n".join(lines) + "\n\n" + " ".join(tail)


def followups(vm: str, ip: str, avi: Dict[str, Any]) -> List[str]:
    rows = avi.get("rows") or []
    out: List[str] = []
    vs = next((str(r.get("vs")) for r in rows if str(r.get("vs") or "-") not in ("-", "")), "")
    if vs:
        # Avi reads a name with a check word as its one-service check.
        out.append(f"Avi 가상 서비스 {vs.split(',')[0].strip()} 점검해줘")
    if ip and rows:
        out.append(f"Avi {ip} 풀 멤버 상태")
    # No chip for NSX's own load balancer on a miss (QA r2 P3-6 asked for one): on lab159 the agent called nsx_query with
    # the chip's sentence itself, twice in two runs (49503652852, 49507495996), and wrote that call's error into the
    # answer -- the note did not stop it. The reply's sentence says NSX was not looked at; the user asks if they want it.
    out.append(f"{vm} VM 토폴로지 보여줘")
    return out[:3]


async def run(vm: str, call: incident.Call, limit: Optional[int] = None) -> Dict[str, Any]:
    """vCenter's guest address for `vm`, then Avi's pools with that address as a server (see the module note)."""
    ask = incident.Asker(call, incident.CALL_TIMEOUT, incident.TOTAL_BUDGET)
    vc: Dict[str, Any] = {}
    avi: Dict[str, Any] = {}
    ip = ""
    got, why = await ask("vcenter_guest", "vcenter_query", {"request": "게스트 IP 보여줘", "name": vm})
    if why:
        vc = {"error": why}
    elif not isinstance(got, dict) or got.get("error") or got.get("ok") is False:
        # vCenter's own sentence for a name it does not know ("… 이라는 이름의 객체가 없습니다"), as it wrote it.
        line = str((got or {}).get("headline") or (got or {}).get("suggested_reply") or "") if isinstance(got, dict) else ""
        vc = ({"missing": line} if line and (got or {}).get("error") == "not_found"
              else {"said": line} if line else {"error": incident.FAILED})
    else:
        data = got.get("data")
        ip = str((data or {}).get("ip_address") or "").strip() if isinstance(data, dict) else ""
        vm = str(got.get("resolved_name") or vm)
        vc = {"ip": ip} if _IPV4.fullmatch(ip) else {"no_ip": True}
    if vc.get("ip"):
        got, why = await ask("avi_members", "avi_query", {"request": f"{ip} 풀 멤버 상태"})
        if why:
            avi = {"error": why}
        elif not isinstance(got, dict) or got.get("error") or got.get("kind") != "members":
            avi = {"error": incident.FAILED}
        else:
            avi = {"rows": [r for r in (got.get("pools") or []) if isinstance(r, dict) and str(r.get("ip") or "") == ip],
                          "found": got.get("found") if isinstance(got.get("found"), int) else None,
                   "complete": bool(got.get("complete", True))}
    base = {"status": "ok", "ok": True,
            # 159 (run 49503652852, agent): the model went on to call nsx_query for the chip itself and reworded the
            # reply around that call's 403 -- two calls for one question. The chip is the user's to ask.
            "note": ("vCenter and Avi read in one call. Print `reply` as is, then the `next` lines. This is the answer: do "
                     "not call another tool for this question -- a line in `next` is for the user to ask, not for you "
                     "to call. A part that says 확인 못 함 or 찾지 못했습니다 was not read or not found: do not say the VM "
                     "has no load balancer."),
            "used": {"source": "gateway-vm-load-balancer", "vm": vm, "ip": ip, "read": ask.read}}
    replies = (compose(vm, ip, vc, avi, n) for n in (15, 8, 4, 2))
    return fullest_fitting(base, replies, followups(vm, ip, avi) if vc.get("ip") else [], limit or cap())



# ---- The second step: a VM column on Avi's own members answer -------------------------------------------------------
#
# Avi's members answer (avi_mcp.check.members) is a table of pool / virtual service / server / name / state / reason
# with a `pools` field of the same rows in the same order (pool / vs / ip / state). The gateway asks vCenter ONCE for
# the VMs of those addresses -- joined by commas into one sentence, the form #1076's guest-address filter takes as a
# list ("IP 가 10.9.8.7, 10.9.8.8 인 VM") -- and writes each row's VM into a column after the server. Every other cell of
# Avi's table, its head and its notes stay as Avi wrote them.
#
# What is weak here: the gateway reads Avi's REPLY table line by line (the `pools` field has no port, host or reason, so
# a table rebuilt from it would lose them). When the table is not the shape expected -- header, row count, or a row whose
# server is not that row's address -- Avi's answer goes out as it came: a silently wrong table is worse than the
# answer without the column.

MEMBERS_LOOKUP = 15                    # admin 12-15 14:54: VM names for 15 members at most
MEMBER_VM_NOT_FOUND = "찾지 못함"        # vCenter answered and no VM has that guest address (as far as it reads)
MEMBER_VM_NOT_READ = "확인 못 함"        # vCenter failed, timed out, or its answer did not carry that address's row
MEMBER_VM_NOT_ASKED = "찾지 않음"        # past the 15 addresses looked up (only when Avi's own caps were raised)
_AVI_HEAD = ["풀", "가상 서비스", "서버", "이름", "상태", "사유"]
_SERVER_AT = 2                          # the column the VM column goes after
MEMBERS_NOTE = ("VM 칸은 vCenter 가 읽는 게스트 대표 주소(VMware Tools)로 찾았습니다 — 둘째 NIC 의 주소인 서버는 "
                f"'{MEMBER_VM_NOT_FOUND}' 이어도 VM 이 아니라고 단정하지 않습니다.")


# The room of the answer with the column (admin 12-16 15:04, "A안"): the user asked for the members' state and the VM is
# added to it, so not one of the rows Avi carried is given up for the column. The room is Avi's own cap -- the cap its
# answer was fitted to, scaled by the model length as Avi scales it (incident._chars, #990) -- times MEMBERS_ROOM. 1.3:
# in the lab's 40-member pool Avi's answer is 2,693 of its 2,800 and the column with its lines adds about 700 (15 VM
# names of up to ~25 characters, the count line, the note), 3,400 -- within 3,640; a column that needs more than 30% of
# Avi's cap is not worth the context. Measured on Avi's CAP, not on the answer's size: a 3-member answer of 900 characters
# would get 1,170 and the fixed lines alone would not fit. Past the room: Avi's answer as it came, never fewer rows.
# BRCM_VM_LB_MEMBERS_CHARS, when set, is the room instead -- the number the operator wrote, no model-length factor (a
# variable of its own: BRCM_VM_LB_CHARS is the first step's, read as written; read here scaled it meant another number,
# and an operator's 2800 there narrowed this room below its default and turned the column off -- QA r2 N2).
MEMBERS_ROOM = 1.3
MEMBERS_TOO_BIG = "VM 칸은 답의 상한 때문에 붙이지 않았습니다."


def members_cap() -> int:
    raw = (os.getenv("BRCM_VM_LB_MEMBERS_CHARS") or "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return int(incident._chars("AVI_MAX_RESPONSE_CHARS") * MEMBERS_ROOM)


def members_enabled() -> bool:
    """BRCM_VM_LB_MEMBERS=off turns the column off; BRCM_VM_LB=off turns both steps off."""
    own = envswitch.on("BRCM_VM_LB_MEMBERS")
    return enabled() and own


def is_members_answer(payload: Any) -> bool:
    """Avi's members answer with rows -- nothing else gets the column (a service check's `members`, A-04, is not this)."""
    return (isinstance(payload, dict) and payload.get("kind") == "members" and not payload.get("error")
            and isinstance(payload.get("reply"), str) and isinstance(payload.get("pools"), list)
            and any(isinstance(r, dict) for r in payload["pools"]))


def _cells(line: str) -> List[str]:
    return [c.strip() for c in line.strip()[1:-1].split("|")] if line.strip().startswith("|") and line.strip().endswith("|") else []


def _server_is(cell: str, ip: str) -> bool:
    # Avi writes "ip:port" or the address alone ("-" for none).
    return bool(ip) and (cell == ip or cell.startswith(ip + ":"))


def avi_table(reply: str, pools: List[Dict[str, Any]]) -> Optional[Tuple[List[str], int, int]]:
    """(lines, first row, end) of Avi's members table when it is the shape this reads, else None. The rows must be as
    many as `pools` and each row's server must be that pool row's address -- the two are one list in Avi's code."""
    lines = reply.split("\n")
    for i, line in enumerate(lines):
        if _cells(line) == _AVI_HEAD:
            break
    else:
        return None
    if i + 1 >= len(lines) or not re.fullmatch(r"\|(?:-{3,}\|)+", lines[i + 1].strip()):
        return None
    start = end = i + 2
    while end < len(lines) and lines[end].strip().startswith("|"):
        end += 1
    rows = lines[start:end]
    if len(rows) != len(pools) or not rows:
        return None
    for line, p in zip(rows, pools):
        cells = _cells(line)
        if len(cells) != len(_AVI_HEAD) or not _server_is(cells[_SERVER_AT], str(p.get("ip") or "")):
            return None
    return lines, start, end


# vCenter's guest table names its columns `name` and `ip`; with VC_TABLE_LABELS=ko (vcenter_mcp.tabledeco, run on every
# finished table) the header reads tabledeco.LABELS' label instead -- "이름" and "IP", no unit, the cells untouched. 159
# runs with the labels on (run 49743004410: every VM cell 확인 못 함 because only `name`/`ip` were read). These are the
# only two spellings the source gives; test_avi_members_vm checks them against tabledeco.LABELS so a change there fails.
# Compared lower-cased ("IP" -> "ip").
_VC_NAME_COLUMN = frozenset({"name", "이름"})
_VC_IP_COLUMN = frozenset({"ip"})


def vcenter_vms(got: Any) -> Optional[Tuple[Dict[str, List[str]], str]]:
    """({address: [VM names]}, "") from vCenter's guest-address answer, or with "15 of 24" when vCenter carried only a page
    of the matching VMs; None when it is no such answer (a failure, a refusal, another shape). An empty list with its
    "찾지 못했습니다" headline is ({}, "")."""
    if not isinstance(got, dict) or got.get("error") or got.get("ok") is False:
        return None
    data = got.get("data")
    rows: List[Tuple[str, str]] = []
    if isinstance(data, list):
        for r in data:
            if not isinstance(r, dict):
                return None
            rows.append((str(r.get("name") or ""), str(r.get("ip") or "")))
    elif isinstance(data, dict) and isinstance(data.get("table"), str):
        lines = data["table"].split("\n")
        head = [c.lower() for c in (_cells(lines[0]) if lines else [])]
        n = next((i for i, c in enumerate(head) if c in _VC_NAME_COLUMN), None)
        a = next((i for i, c in enumerate(head) if c in _VC_IP_COLUMN), None)
        if n is None or a is None:
            return None
        for line in lines[2:]:
            cells = _cells(line)
            if len(cells) == len(head):         # not a "…" line under the table
                rows.append((cells[n], cells[a]))
    else:
        return None
    # A page of the matches is not all of them: an address whose VM is on vCenter's next page is not "none", and an
    # address shown with one VM may have another there (two VMs reporting one address).
    shown = str(got.get("showing") or "")
    m = re.fullmatch(r"\s*(\d+)\s+of\s+(\d+)\s*", shown)
    page = shown.strip() if (m and int(m.group(1)) < int(m.group(2))) else ("cut" if got.get("truncated") else "")
    found: Dict[str, List[str]] = {}
    for name, ip in rows:
        if name and ip:
            found.setdefault(ip, []).append(name)
    return found, page


def _vm_cell(names: List[str]) -> str:
    names = list(dict.fromkeys(names))
    return ", ".join(names[:2]) + (f" 외 {len(names) - 2}대" if len(names) > 2 else "")


def members_reply(reply: str, table: Tuple[List[str], int, int], pools: List[Dict[str, Any]], cells: List[str],
                  total: Optional[int], page: str = "") -> str:
    """Avi's reply with a VM column on every row Avi carried, and the lines that say what the column holds. Every count is of the cells SHOWN, by what each one says -- never the number of addresses asked (QA r1 F1:
    "15개의 VM 이름을 찾음" over fifteen cells of 확인 못 함 when vCenter failed)."""
    lines, start, end = table
    head = lines[start - 2].split("|")
    head.insert(_SERVER_AT + 2, " VM ")
    sep = lines[start - 1].split("|")
    sep.insert(_SERVER_AT + 2, "---")
    rows = []
    for line, vm in zip(lines[start:end], cells):
        parts = line.split("|")
        parts.insert(_SERVER_AT + 2, f" {vm.replace('|', '/')} ")
        rows.append("|".join(parts))
    shown = cells[:len(rows)]
    said: List[str] = []
    marks = (MEMBER_VM_NOT_FOUND, MEMBER_VM_NOT_READ, MEMBER_VM_NOT_ASKED)
    named = sum(1 for c in shown if c not in marks)
    parts_said = [f"VM 이름 {named}개"] + [f"{m} {n}개" for m, n in ((m, shown.count(m)) for m in marks) if n]
    said.append(f"표의 {len(shown)}줄 중 " + ", ".join(parts_said) + ".")
    carried = len(pools)
    if total is not None and total > carried:
        # Not "나머지 …": that word leads to "나머지 보여줘", and there is no continuation here (QA r1 F3).
        said.append(f"Avi 의 답에 실리지 않은 {total - carried}개는 VM 을 찾지 않았습니다(전체 {total}개).")
    if page:
        m = re.fullmatch(r"(\d+) of (\d+)", page)
        said.append((f"vCenter 가 이 주소들의 VM {m.group(2)}대 중 {m.group(1)}대만 실어" if m else "vCenter 의 답이 줄어")
                    + " 같은 주소의 VM 이 더 있을 수 있습니다.")
    said.append(MEMBERS_NOTE)
    body = lines[:start - 2] + ["|".join(head), "|".join(sep)] + rows
    after = lines[end:]
    # Avi's own "…외 N대는 줄였습니다(상한)." stays right under the table, ours under it.
    keep = 0
    while keep < len(after) and after[keep].startswith("…"):
        keep += 1
    # A blank line first: a plain line right under a markdown table is read as one more row of it.
    rest = after[keep:]
    return "\n".join(body + after[:keep] + ["", " ".join(said)] + ([""] if rest and rest[0].strip() else []) + rest)


def lookup_request(ips: List[str]) -> str:
    """vCenter's guest-address filter, the addresses joined by commas (#1076 counts an address after a joining word)."""
    return f"IP 가 {', '.join(ips)} 인 VM"


async def with_vm_names(payload: Dict[str, Any], call: incident.Call,
                        limit: Optional[int] = None) -> Tuple[Optional[Dict[str, Any]], str]:
    """(Avi's members answer with a VM column, ""), or (None, "shape") when Avi's table is not the shape read here (Avi's
    answer then goes out as it came), or (Avi's answer with one line saying the column was left off, "room") when the
    answer with the column does not fit members_cap -- the line too only where it fits (QA r2 N1: the column went off
    with no word of why). One vCenter call for up to MEMBERS_LOOKUP addresses."""
    pools = [r for r in payload.get("pools") or [] if isinstance(r, dict)]
    table = avi_table(str(payload.get("reply") or ""), pools)
    if table is None:
        return None, "shape"
    ips: List[str] = []
    for r in pools:
        ip = str(r.get("ip") or "")
        if _IPV4.fullmatch(ip) and ip not in ips:
            ips.append(ip)
    asked = ips[:MEMBERS_LOOKUP]
    ask = incident.Asker(call, incident.CALL_TIMEOUT, incident.TOTAL_BUDGET)
    found: Optional[Tuple[Dict[str, List[str]], bool]] = None
    if asked:
        got, why = await ask("vcenter_vms", "vcenter_query", {"request": lookup_request(asked)})
        found = None if why else vcenter_vms(got)
    cells: List[str] = []
    for r in pools:
        ip = str(r.get("ip") or "")
        if ip not in asked:
            # Not an IPv4 address vCenter's guest table can be asked for, or past the 15 looked up.
            cells.append(MEMBER_VM_NOT_READ if not _IPV4.fullmatch(ip) else MEMBER_VM_NOT_ASKED)
            continue
        if found is None:
            cells.append(MEMBER_VM_NOT_READ)
        elif found[0].get(ip):
            cells.append(_vm_cell(found[0][ip]))
        else:
            cells.append(MEMBER_VM_NOT_READ if found[1] else MEMBER_VM_NOT_FOUND)
    total = payload.get("member_count") if isinstance(payload.get("member_count"), int) else None
    # Every field of Avi's answer stays and none is added (the tool's answer contract is not this PR's to change): `pools`
    # and `next` whole, `used` only where Avi sent one. What the model must not do is said in the reply (MEMBERS_NOTE),
    # not in a new field.
    base = {k: v for k, v in payload.items() if k not in ("reply", "pools", "next")}
    if isinstance(payload.get("used"), dict):
        base["used"] = dict(payload["used"], vm_names=ask.read.get("vcenter_vms", "skipped"))
    chips = [c for c in (payload.get("next") or []) if isinstance(c, str)]
    page = found[1] if found is not None else ""
    out = dict(base, reply=members_reply(str(payload["reply"]), table, pools, cells, total, page), pools=pools,
               **({"next": chips} if "next" in payload else {}))
    # Every row Avi carried, with its chips, or Avi's answer as it came: no row and no chip is dropped for the column.
    room = limit or members_cap()
    if wire_len(out) <= room:
        return out, ""
    said = dict(payload, reply=f"{str(payload['reply']).rstrip()}\n\n{MEMBERS_TOO_BIG}")
    return (said if wire_len(said) <= room else payload), "room"
