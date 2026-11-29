"""Named targets beside the hand-over: legacy vCenters stay on vCenter tools, and one answer from every vCenter.

Legacy vCenters (FLEET_LEGACY_VCENTERS) are fleet domains with a vCenter copy only (fleet.py). On 159 (2026-11-17,
main) a sentence naming one was answered from somewhere else: "ks-vcs7 vSAN 상태 보여줘" was handed over to ops_query
and came back with VCF 9's vSAN state under ks-vcs7's name, "ks-vcs7 최근 로그인 실패 기록" searched the VCF Logs
("0줄"), "ks-vcs7 CPU 사용률" got Operations' no_match. Operations and Logs are the VCF fleet's; nothing here says they
know a hand-listed vCenter, so an answer of theirs cannot be called that vCenter's (rule 4). Developer A's design
(PR #597 comment, 2026-11-13), applied by the admin:

1. A sentence (or `name`) that names a legacy vCenter is asked of vCenter tools only. Any other tool gets a finished
   reply that says so, with that vCenter's own questions as chips, and nothing is called (gate / legacy_reply). The
   hand-over keeps such a sentence on vcenter_query: its routes to other products are dropped, and when the vCenter
   copy itself says the question is another product's, the same reply is the answer -- not the other product's
   (handover.py). The fleet router says it too, for any call that reaches Operations, Logs or NSX by another way. A
   how-to is the one sentence asked first: its answer passes only when it is a document (review R705r2-2).
2. The name that picked a target is taken out of the sentence the copy gets (fleet.without_target_name), unless the
   copy holds a VM of that name (fleet.copy_vm_candidate, review R705r4-1); the default vCenter's VM answers only the
   single-VM shapes (fleet.vm_candidate, review R705r3-1) -- the router's VM checks, R705r2-1; a bare name or "<name> 상세
   정보/정보/상태/현황" is a VM of that name, else that infrastructure's summary (infra.py's one-infrastructure answer).
3. "전체 환경 …", "모든 vCenter …", "vCenter별 …", "환경별 …" with no target named asks the configured vCenter and every
   copy at once and answers a section per target (make_all_targets_middleware); vcenter_query only.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from . import infra
from .fleet import (Target, mentioned_targets, named_targets, names_an_object, names_target, note_side_call, scrubbed,
                    without_target_name)

log = logging.getLogger("brcm_mcp.targets")

# The fleet's targets, set once by server.compose; [] when no fleet is configured (then nothing here acts).
_TARGETS: List[Target] = []


def configure(targets) -> None:
    global _TARGETS
    _TARGETS = list(targets or [])


def configured() -> List[Target]:
    return list(_TARGETS)


# ------------------------------------------------------------------ legacy vCenters: vCenter tools only
def legacy_named(targets: List[Target], request: str, name: str = "") -> List[Target]:
    """Every hand-listed legacy vCenter the sentence or `name` names, in the targets' order; [] for none.

    Any mention counts, beside another target or not: "ks-wld01 과 ks-vcs7 vSAN 비교" went to Operations whole because
    the longer label named the workload domain alone (review R705-6). Not the mounted vCenter (a legacy primary): its
    Operations and Logs are the ones this env was set up beside."""
    return [t for t in mentioned_targets(targets, request or "", name or "") if t.domain.legacy and not t.primary]


def _host(target: Target) -> str:
    dom = target.domain
    return dom.vcenter.host if dom.vcenter and dom.vcenter.host else dom.name


def chip_name(target: Target, targets: Optional[List[Target]] = None) -> str:
    """What names the target in a chip: its short name when that is one of its labels and names no other target, else
    its key ("sddc-b/ks-m01" when two instances have a ks-m01) or, for a short name that is a product word ("vcsa",
    R705-5), its host."""
    dom = target.domain
    labels = dom.labels()
    if dom.name.lower() in labels:
        others = [t for t in (_TARGETS if targets is None else targets)
                  if t is not target and dom.name.lower() in t.domain.labels()]
        return dom.key if others else dom.name
    return _host(target) if _host(target).lower() in labels else dom.key


# A chip that starts with a VM word ("VM 디스크 type 보여줘", from a VM list).
_VM_FIRST = re.compile(r"\s*(?:vms?|가상\s*머신|virtual\s*machines?)(?![a-z0-9_-])", re.I)


def chip_for(target: Target, chip: str) -> str:
    """A copy's chip as a question that names its target, so pressing it is asked of that copy again (R705-14). A chip
    that already names it stays; one about an object of that vCenter gets the target in front ("ks-vcs8
    ks-esx8-01.rainbow.lab 상세 정보") -- the router takes the first mention out again. In front of a VM word it is
    "<이름> 의 …": "ks-vcs7 VM 디스크 type 보여줘" reads as the VM called ks-vcs7 (the router then asks the inventories),
    while the chip was about the copy's VMs (review R705r2-1)."""
    if names_target(target, chip):
        return chip
    joint = " 의 " if _VM_FIRST.match(chip) else " "
    return f"{chip_name(target)}{joint}{chip}"


def vcenter_chips(target: Target, vm: bool = False) -> List[str]:
    """What the vCenter copy of a legacy target answers, as questions that name it (the router sends them there)."""
    name = chip_name(target)
    chips = [f"{name} 호스트 목록 보여줘", f"{name} 클러스터 목록 보여줘", f"{name} 트리거된 알람 보여줘",
             f"{name} 인프라 현황 보여줘"]
    return ([f"{name} VM 상세 정보"] + chips[:3]) if vm else chips


_PRODUCT = {"ops": "VCF Operations", "logs": "VCF Operations for Logs", "nsx": "NSX"}


def legacy_reply(found, tool: str, handed_to: str = "", request: str = "") -> Dict[str, Any]:
    """The finished reply for a legacy vCenter asked of a tool that is not vCenter's. No call is made for it.

    `found` is the legacy target(s) the sentence names (one Target or a list). `handed_to` is the tool vCenter itself
    handed the question to ("ks-vcs7 vSAN 상태" -> ops_query): then the sentence says the question is that product's. A
    VM word beside the name ("ks-vcs7 VM CPU 사용률") is said too: the VM is in that vCenter, not in VCF's metrics
    (R705-1). The version is the one infra.py last read (vcenter_server_info), else none.
    """
    found = list(found) if isinstance(found, (list, tuple)) else [found]
    target = found[0]
    names = ", ".join(f"'{t.domain.name}'" for t in found)
    kind = infra.kind_label(_host(target)) if len(found) == 1 else ""
    what = f"{kind} 인프라(레거시 vCenter)로" if kind else "레거시 vCenter 로"
    product = _PRODUCT.get((handed_to or tool).split("_", 1)[0], handed_to or tool)
    vm = any(names_an_object(t, request or "") for t in found)
    lines = [f"{names} 은 {what} 등록돼 있어 vCenter 도구로만 조회합니다."]
    if (handed_to or tool).startswith("nsx_"):
        lines.append("레거시 vCenter 에는 NSX 가 없음(FLEET_LEGACY_VCENTERS 는 vCenter 만 연결).")
    else:
        asked = f"이 질문은 vCenter 가 {product}({handed_to})에 넘기는 질문인데, " if handed_to else ""
        lines.append(f"{asked}이 게이트웨이에 {names} 은 vCenter 로만 연결돼 있어(FLEET_LEGACY_VCENTERS) {product} 의 답이 "
                     f"{names} 의 값이라고 확인할 수 없으므로 묻지 않았습니다 — 다른 환경(VCF)의 값이 {names} 의 값으로 "
                     "보이지 않도록.")
    if vm:
        lines.append(f"{product} 의 VM 지표는 VCF 의 VM 것입니다 — 레거시 vCenter 안의 VM 은 vCenter 도구로 조회합니다.")
    others = [t.domain.name for t in mentioned_targets(_TARGETS, request or "") if t not in found and not t.primary]
    if others:
        lines.append(f"함께 적은 {', '.join(others)} 은 따로 물어보세요.")
    lines.append(f"'{target.domain.name}' 의 vCenter 에서 볼 수 있는 것은 아래 질문으로 물어보세요.")
    text = " ".join(lines)
    return {"status": "ok", "ok": False, "error": "legacy_vcenter_only", "reply": text, "suggested_reply": text,
            "next": vcenter_chips(target, vm=vm),
            "note": ("Print `reply` as is. This is the answer: do not ask ops_*, logs_* or nsx_* about this vCenter; "
                     "its questions go to vcenter_query (the `next` ones)."),
            "used": {"source": "gateway-legacy", "target": target.domain.key, "tool": tool,
                     **({"targets": [t.domain.key for t in found]} if len(found) > 1 else {}),
                     **({"handed_to": handed_to} if handed_to else {})}}


def nothing_to_continue(target: Target, tool: str, relist: str = "", deep: bool = False) -> Dict[str, Any]:
    """"나머지 보여줘" with nothing of the user's to continue for a legacy target, said instead of another environment's
    list (review R705r2-3). `relist` is the question the user last asked that copy (a chip asks it again); `deep`: the
    copy's continuation was replaced by the gateway's own questions and the user was more pages into it than the router
    replays (fleet.REPLAY_PAGES)."""
    name = target.domain.name
    nsx = tool.startswith("nsx_")
    if deep and nsx:
        # A workload domain's NSX copy, read by the state verdict (statefine.read_nsx_places, review A783r2-1): its words
        # and its chip are NSX's -- "의 vCenter 에 … (인프라 현황 등)" and the vCenter questions were not what happened.
        text = (f"'{name}' 에서 보던 NSX 목록을 이어서 보여줄 수 없습니다 — 그 사이 상태 확인이 '{name}' 의 NSX 알람을 읽어 "
                "이어보기가 바뀌었고, 보던 목록이 다시 펼칠 수 있는 쪽보다 깊습니다. 목록을 다시 물어보세요.")
    elif deep:
        text = (f"'{name}' 에서 보던 목록을 이어서 보여줄 수 없습니다 — 그 사이 게이트웨이가 '{name}' 의 vCenter 에 다른 것"
                "(인프라 현황 등)을 물어 이어보기가 바뀌었고, 보던 목록이 다시 펼칠 수 있는 쪽보다 깊습니다. 목록을 다시 물어보세요.")
    else:
        # No product name: the tool is whichever one the model picked for "나머지" (nsx_query on 159), and "VCF 의 NSX
        # 목록을 잇지 않았습니다" under a vCenter list read as if NSX had been asked (demo 11-19, B3).
        text = (f"'{name}' 에서 이어서 보여줄 내용이 없습니다 — 직전 답은 '{name}'(레거시 vCenter)의 vCenter 가 냈고, "
                "다른 환경(VCF)의 목록을 그 뒤로 잇지 않았습니다. 아래 질문으로 다시 물어보세요.")
    chips = ([chip_for(target, relist)] if relist and not _rest_words(relist) else []) + (
        [] if deep and nsx else vcenter_chips(target))
    chips = list(dict.fromkeys(chips))[:4]
    return {"status": "ok", "ok": False, "error": "nothing_to_continue", "reply": text, "suggested_reply": text,
            "next": chips, "note": "Print `reply` as is. Nothing was continued; the `next` questions ask that vCenter.",
            "used": {"source": "gateway-legacy", "target": target.domain.key, "tool": tool, "continued": False}}


# The default vCenter's "나머지 보여줘" past fleet.REPLAY_PAGES after the gateway read it for an answer of its own: only the
# state verdict does (statefine.py, fleet.SIDE_READ), so the reply says that, and names no domain or infrastructure.
DEFAULT_TOO_DEEP = ("앞 답을 이어서 보여줄 수 없습니다 — 방금 상태 확인이 같은 vCenter 를 읽었습니다. 아래 질문으로 다시 물어 주세요.")
# The same for the default domain's NSX: the verdict reads the mounted NSX's alarms too (review A783-1).
DEFAULT_NSX_TOO_DEEP = DEFAULT_TOO_DEEP.replace("같은 vCenter", "같은 NSX")


def default_too_deep(tool: str, relist: str = "") -> Dict[str, Any]:
    """"나머지 보여줘" on the default vCenter (or NSX) deeper than the router replays (fleet.REPLAY_PAGES) after a side
    read; `relist` is the user's last list question there, the chip that asks it again."""
    chips = [relist] if relist and not _rest_words(relist) else []
    text = DEFAULT_NSX_TOO_DEEP if tool.startswith("nsx_") else DEFAULT_TOO_DEEP
    return {"status": "ok", "ok": False, "error": "nothing_to_continue", "reply": text,
            "suggested_reply": text, "next": chips,
            "note": "Print `reply` as is. Nothing was continued; the `next` question asks the list again.",
            "used": {"source": "gateway-default-replay", "tool": tool, "continued": False}}


def _rest_words(text: str) -> bool:
    from .handover import asks_for_rest
    return asks_for_rest(text)


# ------------------------------------------------------------------ legacy vCenters: a cause analysis is upgrade guidance
# The admin, 2026-11-17 18:41: a cause analysis of a legacy vCenter ("ks-vcs7 응답없음 원인 분석") got the vCenter-tools
# refusal above, which reads as "ask again elsewhere". There is nowhere else: the analysis reads Operations' alerts and
# metrics and the logs (incident.py), and neither is connected for a hand-listed vCenter. So the answer says the analysis
# cannot be done there, recommends VCF 9, and lists the upgrade documents the loaded KB really holds -- found by the
# vCenter product's own document search, with that product's titles and chips (rule 1: nothing written here about an
# upgrade path). Which sentence is a cause analysis is not decided here: the hand-over passes its own judgement
# (handover.asks_legacy_cause, the incident / slowdown / health-colour / logs cause routes), so the two cannot drift.
#
# The fixed document questions, picked by asking the vCenter product over kb/vcenter (2026-11-17): the first headlines
# KB 440630 "Upgrade Paths to VCF 9.1." (its table starts with "vCenter and ESX only deployment"), the second VCF 9.1
# p.2517 "Supported Components and Scenarios to Converge to VCF". "기존 vSphere 환경을 VCF 로 전환하는 방법",
# "vCenter 7.0 to VCF 9 upgrade path" and "Converge a vCenter Instance to VCF" found nothing; "VCF 9 업그레이드 방법"
# headlined VCF Operations' own upgrade (p.2540).
UPGRADE_QUESTIONS = ("VCF 9.1 업그레이드 순서", "기존 vCenter 를 VCF 로 converge 하는 방법")
UPGRADE_SOURCE = "gateway-legacy-upgrade"
UPGRADE_DOCS = 4
# The product's two document headlines ("KB 440630 · Upgrade Paths to VCF 9.1.", "VCF 9.1 문서 p.2517 · Supported …")
# and its document chips ("KB 440630 Issue/Introduction 보여줘", "Upgrading to VCF Operations 9.1 (p.2540) 보여줘",
# "KB 442290 요약해줘"). A chip is reused only in a form the product itself writes, so pressing it opens that document.
_KB_HEAD = re.compile(r"KB\s*(\d{5,7})\s*·\s*(\S.*)")
_PAGE_HEAD = re.compile(r"(\S.*?)\s*문서\s*p\.(\d+)\s*·\s*(\S.*)")
_DOC_CHIP = re.compile(r"(?:(KB\s*\d{5,7})\b.*|(.+?\s*\(p\.\d+\)))\s+(?:보여줘|요약해줘)")


def upgrade_enabled() -> bool:
    """BRCM_LEGACY_UPGRADE=off: a legacy cause analysis gets main's refusal (legacy_reply) or vCenter copy answer."""
    return os.getenv("BRCM_LEGACY_UPGRADE", "on").strip().lower() not in ("off", "0", "false", "no")


def upgrade_timeout() -> float:
    """BRCM_LEGACY_UPGRADE_TIMEOUT (8 s): on the alarm read and on both document questions together, each (they run
    side by side); past it the answer goes without that part."""
    try:
        value = float(os.getenv("BRCM_LEGACY_UPGRADE_TIMEOUT", "") or 8.0)
    except ValueError:
        value = 8.0
    return value if value > 0 else 8.0


def upgrade_cap() -> int:
    from .incident import _chars
    return _chars("BRCM_LEGACY_UPGRADE_CHARS", "VC_MAX_RESPONSE_CHARS", default=2800)


@dataclass
class Doc:
    line: str    # what the product called it: its headline, or its chip without the verb
    chip: str    # the product's own question that opens it
    key: str     # one entry per document: "kb:440630", "page:2517"


def _doc_of_answer(payload: Any) -> Optional[Doc]:
    """The document a product's document answer opened, as its headline names it; None for any other answer."""
    if not isinstance(payload, dict) or payload.get("error") or payload.get("source") != "kb":
        return None
    if not isinstance(payload.get("data"), list) or not payload["data"]:
        return None                  # "문서에서 해당 내용을 찾지 못했습니다." has no passage
    head = " ".join(str(payload.get("headline") or "").split())
    kb = _KB_HEAD.fullmatch(head)
    if kb:
        return Doc(head, f"KB {kb.group(1)} {kb.group(2)} 보여줘", f"kb:{kb.group(1)}")
    page = _PAGE_HEAD.fullmatch(head)
    if page:
        return Doc(head, f"{page.group(3)} (p.{page.group(2)}) 보여줘", f"page:{page.group(2)}")
    return None


def _docs_of_chips(payload: Any) -> List[Doc]:
    """The other documents the product offered under that answer, in its own chip words."""
    out = []
    for chip in (payload.get("next") or []) if isinstance(payload, dict) else []:
        found = _DOC_CHIP.fullmatch(" ".join(str(chip).split())) if isinstance(chip, str) else None
        if not found:
            continue
        if found.group(1):
            number = re.sub(r"\D", "", found.group(1))
            out.append(Doc(re.sub(r"\s+(?:보여줘|요약해줘)$", "", chip.strip()), chip.strip(), f"kb:{number}"))
        else:
            page = re.search(r"\(p\.(\d+)\)", found.group(2))
            out.append(Doc(found.group(2), chip.strip(), f"page:{page.group(1)}"))
    return out


async def upgrade_documents(target: Target) -> Tuple[List[Doc], str]:
    """The upgrade documents the loaded KB holds, asked of the target's own vCenter copy, and why the search did not run
    or failed ("" when it ran: then [] means the KB has none).

    The copy, not the mounted vCenter: it is the same vCenter product over the same KB (one VC_KB_SOURCE), and asking it
    outside the router is infra.py's tested way -- fleet.note_side_call makes the router replay the user's list on the
    next "나머지 보여줘" (R705r2-3). Through the mounted vcenter_query the router would clear its `last` and the
    primary's continuation would become these documents, with nothing to replay it."""
    server = target.servers.get("vcenter")
    if server is None:
        return [], "vCenter 사본 없음"
    call = infra._copy_call(server, target.domain.vcenter, target)

    async def ask_all():
        return [await call("vcenter_query", {"request": q}) for q in UPGRADE_QUESTIONS]
    try:
        answers = await asyncio.wait_for(ask_all(), upgrade_timeout())
    except asyncio.TimeoutError:
        return [], "시간 초과"
    except Exception as exc:  # noqa: BLE001 - the guidance stands without its documents
        log.info("legacy upgrade: document search on %s failed: %s", target.domain.key, type(exc).__name__)
        return [], f"문서 검색 실패: {type(exc).__name__}"
    docs: List[Doc] = []
    heads = [_doc_of_answer(a) for a in answers]
    # A failed call is not "the KB has none": say which (a vCenter copy that cannot sign in still has its KB, but a
    # product that raised gives an error payload, not a miss).
    failed = [a for a in answers if not isinstance(a, dict) or (a.get("error") and a.get("error") != "no_match")]
    # Each question's own document first, then what the product offered beside it.
    for doc in [d for d in heads if d] + [d for a in answers for d in _docs_of_chips(a)]:
        if doc.key not in {d.key for d in docs}:
            docs.append(doc)
    if not docs and failed:
        what = failed[0].get("error") if isinstance(failed[0], dict) else "no answer"
        return [], f"문서 검색 실패: {_one_line(str(what), 60)}"
    return docs[:UPGRADE_DOCS], ""


# The admin, 2026-11-17 21:39: "일부 분석만 가능합니다" and the legacy vCenter's own alarms, not a bare "cannot". The one
# thing connected for a hand-listed vCenter is that vCenter, and its triggered alarms are what it can say about a fault.
# Alarm-to-KB pairs are not shown: over the loaded kb/vcenter (VCF 9.1) the top document was the right one for 13 of
# 43 alarms, and for none of the three 159 raises (the admin's measurement, 11-17) -- a wrong KB beside an alarm reads
# as its cause. The alarms are read once, from the target's copy outside the router as the documents are.
ALARM_QUESTION = "트리거된 알람 보여줘"
# Rows of the alarm table by cap; the rest is one line with the chip that lists them all.
ALARM_ROWS = (8, 5, 3, 1, 0)
_ALARM_COUNTS = re.compile(r"알람\s*([\d,]+)개\s*—\s*red\s*([\d,]+),\s*yellow\s*([\d,]+)")


@dataclass
class Alarms:
    rows: List[Dict[str, str]]     # incident.alarm_rows, the copy's order (the product's own: red first, latest first)
    total: int                      # the headline's count (the whole list), else the rows'
    red: int
    yellow: int
    why: str = ""                  # not read, and why ("" when read)
    # The object the sentence named, as that vCenter answered for it: None when none was named or the copy did not
    # say it is one of its objects; else its own alarms (Alarms, possibly none).
    named: Optional["Alarms"] = None
    resolved: str = ""             # the object's inventory name, as the product resolved it


def _alarms_of(payload: Any, named: bool = False) -> Optional[Alarms]:
    """Alarms from the product's alarm answer; an Alarms with `why` when it is not one. For a named read, None when
    the answer is not an alarm answer: the product hands a name its inventory does not have back to its other routes
    (vcenter_mcp.tools, "Back to the old road") -- then the word was not one of this vCenter's objects."""
    from .incident import read_vc_alarms
    head = " ".join(str((payload or {}).get("headline") or "").split()) if isinstance(payload, dict) else ""
    read = read_vc_alarms(payload)
    if "error" in read:
        return None if named else Alarms([], 0, 0, 0, read["error"])
    resolved = str(payload.get("resolved_name") or "")
    if named and not resolved:
        return None
    if "없습니다" in head:
        return Alarms([], 0, 0, 0, resolved=resolved)
    rows = [r for r in read["rows"] if r.get("alarm")]
    counts = _ALARM_COUNTS.search(head)
    if counts:
        total, red, yellow = (int(g.replace(",", "")) for g in counts.groups())
    else:
        total = len(rows)
        red = sum(1 for r in rows if r.get("status", "").lower() == "red")
        yellow = sum(1 for r in rows if r.get("status", "").lower() == "yellow")
    return Alarms(rows, max(total, len(rows)), red, yellow, resolved=resolved)


async def legacy_alarms(target: Target, obj: str = "") -> Alarms:
    """The target's triggered alarms, asked of its own vCenter copy (as upgrade_documents asks it, and for the same
    reason: outside the router, the user's list is replayed on the next "나머지 보여줘").

    With `obj` (an object the sentence named) the copy is asked for that object too, side by side: the product picks
    its rows from the whole list, not from the table it cut to its cap, and says whether its inventory has that name
    at all -- matched in the cut table, a host with a red alarm past the cut read as "no alarm" (review R721c-1), and
    any hyphenated word ("vSphere-HA", "CVE-2024-37079") was taken for an object (R721c-2)."""
    server = target.servers.get("vcenter")
    if server is None:
        return Alarms([], 0, 0, 0, "vCenter 사본 없음")
    call = infra._copy_call(server, target.domain.vcenter, target)
    # Each under its own timeout: a slow named read must not take the whole table with it (review R721d-1) -- it is
    # then only "not an object we could confirm", and the first sentence names none.
    asks = [asyncio.wait_for(call("vcenter_query", {"request": ALARM_QUESTION}), upgrade_timeout())]
    if obj:
        asks.append(asyncio.wait_for(call("vcenter_query", {"request": ALARM_QUESTION, "name": obj}), upgrade_timeout()))
    answers = await asyncio.gather(*asks, return_exceptions=True)
    if isinstance(answers[0], asyncio.TimeoutError):
        return Alarms([], 0, 0, 0, "시간 초과")
    if isinstance(answers[0], BaseException):
        log.info("legacy cause: alarm read on %s failed: %s", target.domain.key, type(answers[0]).__name__)
        return Alarms([], 0, 0, 0, f"읽기 실패: {type(answers[0]).__name__}")
    whole = _alarms_of(answers[0])
    if obj and len(answers) > 1 and not isinstance(answers[1], BaseException) and not whole.why:
        whole.named = _alarms_of(answers[1], named=True)
    return whole


def _cell(text: str, size: int = 60) -> str:
    return _one_line(str(text or "-"), size).replace("|", "/") or "-"


def upgrade_reply(target: Target, tool: str, docs: List[Doc], missing: str = "",
                  limit: Optional[int] = None, alarms: Optional[Alarms] = None, obj: str = "") -> Dict[str, Any]:
    """The finished answer to a legacy vCenter's cause analysis: only part of it can be done here, the vCenter's own
    triggered alarms (of `obj` when the sentence named one of its objects), why no more, and VCF 9 with the upgrade
    documents the loaded KB holds.

    Within the cap the documents go from the last, then the alarm rows, then the reason; the first sentence always
    stays and always says what the alarms are -- a small model relays it alone (re-QA 605-45)."""
    limit = limit or upgrade_cap()
    name = target.domain.name
    kind = infra.kind_label(_host(target))
    alarms = alarms if alarms is not None else Alarms([], 0, 0, 0, "읽지 않음")
    # The sentence's object, only when that vCenter answered for it (legacy_alarms): its own rows. One of its objects
    # with none: the whole table, said so -- never "no problem" (the table is what the vCenter raised, not a health
    # verdict). A word the vCenter did not take for an object is not named at all.
    of = alarms.named
    # A long FQDN broke the 1,000 cap (R721c-3): cut, with the mark that says so (R721d-2).
    obj = (of.resolved or obj).strip() if of is not None else ""
    obj = obj if len(obj) <= 40 else obj[:39] + "…"
    mine = of.rows if of is not None else []
    rows = mine or alarms.rows
    who = f"{name}({kind or '레거시 vCenter'})"
    head = f"{who}은 vCenter 정보만 연결돼 있어 원인 분석은 일부만 가능합니다."
    if alarms.why:
        lead = f"{head} vCenter 의 트리거된 알람도 읽지 못했습니다({alarms.why}) — 원인을 단정하지 않습니다."
    elif not alarms.rows and not alarms.total:
        lead = (f"{head} 이 vCenter 에 트리거된 알람은 없습니다 — 문제가 없다는 뜻은 아니며, 원인을 단정하지 않습니다.")
    elif of is not None and not mine:
        lead = (f"{head} '{obj}' 에 걸린 트리거된 알람은 없고(이 vCenter 전체 {alarms.total}개), 아래는 vCenter 전체 알람입니다 — "
                "원인을 단정하지 않습니다.")
    elif mine:
        lead = f"{head} 아래는 vCenter 가 '{obj}' 에 띄운 트리거된 알람이고, 원인을 단정하지 않습니다."
    else:
        lead = f"{head} 아래는 vCenter 가 띄운 트리거된 알람이고, 원인을 단정하지 않습니다."
    why = (f"이유: '{name}' 은 vCenter 로만 연결돼 있어(Operations·Logs 없음) 원인 분석에 쓰는 Operations 알림·지표와 로그를 읽을 수 "
           "없습니다. 전체 원인 분석(지표·로그 상관)은 VCF 9 으로 업그레이드하면 가능합니다.")
    short = "전체 원인 분석은 VCF 9 으로 업그레이드하면 가능합니다(Operations·Logs 연결)."
    alarm = f"{chip_name(target)} 트리거된 알람 보여줘"
    used = {"source": UPGRADE_SOURCE, "target": target.domain.key, "tool": tool, "documents": [d.key for d in docs],
            **({"documents_missing": missing} if missing else {}),
            "alarms": {"total": alarms.total, "red": alarms.red, "yellow": alarms.yellow,
                       **({"object": obj, "of_object": of.total} if of is not None else {}),
                       **({"not_read": alarms.why} if alarms.why else {})}}
    note = ("Print `reply` as is. Only this vCenter's triggered alarms were read, no cause analysis: never name a cause "
            "and ask no ops_*, logs_* or nsx_* tool about it. No alarm is not 'no problem'. Open a document with its "
            "`next` question; no upgrade path from memory.")

    def table(count: int) -> List[str]:
        if count < 0 or (not rows and not alarms.total):
            return []                  # -1: not even the count line (the last shape, R721d-2)
        part = rows[:count]
        text = []
        if part:
            text.append("| 알람 | 대상 | 상태 | 시각 | 확인 |\n|---|---|---|---|---|" + "".join(
                f"\n| {_cell(r.get('alarm'))} | {_cell(r.get('entity'), 40)} | {_cell(r.get('status'), 10)} | "
                f"{_cell(r.get('time'), 20)} | {_cell(r.get('acknowledged'), 6)} |" for r in part))
        listed = of.total if mine else alarms.total
        rest = listed - len(part)
        if rest > 0:
            # Not the name again: the first sentence said it (a second copy broke the 1,000 cap, R721d-2).
            what = f"그 객체의 red {of.red}, yellow {of.yellow}" if mine else f"red {alarms.red}, yellow {alarms.yellow} — vCenter 전체"
            text.append(f"{'표에 없는' if part else '트리거된'} 알람 {rest}개{' 더' if part else ''}"
                        f"({what}) — 전체는 아래 질문 \"{alarm}\".")
        return text

    def build(rows_shown: int, shown: int, lines: bool, reason: int, twice: bool, docline: bool = True) -> Dict[str, Any]:
        part = docs[:shown]
        text = [lead] + table(rows_shown) + ([why] if reason == 2 else [short] if reason == 1 else [])
        if not docline:
            pass
        elif part and lines:
            text.append("업그레이드 관련 문서(적재된 KB 의 vCenter 문서 검색 결과):"
                        + "".join(f"\n{i}. {d.line}" for i, d in enumerate(part, 1)))
            text.append("업그레이드 경로·순서는 문서를 열어 확인하세요.")
        elif part:
            text.append(f"업그레이드 관련 문서 {len(part)}편(적재된 KB 검색 결과) — 아래 질문으로 열어 경로·순서를 확인하세요.")
        elif docs:
            text.append(f"업그레이드 관련 문서 {len(docs)}편은 답의 크기 상한 때문에 싣지 못했습니다.")
        elif missing:
            text.append(f"업그레이드 관련 문서를 찾지 못했습니다({missing}).")
        else:
            text.append("업그레이드 관련 문서: 적재된 KB 에서 업그레이드 문서를 찾지 못했습니다.")
        reply = "\n".join(text)
        out = {"status": "ok", "ok": False, "error": "legacy_cause_upgrade", "reply": reply,
               **({"suggested_reply": reply} if twice else {}),
               "next": [d.chip for d in part] + [alarm], "note": note,
               "used": dict(used, shown=len(part), alarms_shown=max(0, min(rows_shown, len(rows))))}
        return out

    # What goes first past the cap: the second copy of the reply, then the numbered titles (the chips still open every
    # document), then documents from the last down to one, then the reason to its short form -- the alarms are what
    # the admin asked to see -- then alarm rows down to the count line, then the reason, the last document and the
    # documents' line. The first sentence -- with what the alarms are -- always stays.
    count = len(docs)
    one = min(count, 1)
    most = ALARM_ROWS[0]
    shapes = [(most, count, True, 2, True), (most, count, False, 2, True)] \
        + [(most, n, False, 2, True) for n in range(count - 1, 0, -1)] \
        + [(r, one, False, 1, True) for r in ALARM_ROWS] \
        + [(0, one, False, 0, True), (0, 0, False, 0, True), (0, 0, False, 0, False), (-1, 0, False, 0, False)]
    for rows_shown, shown, lines, reason, docline in shapes:
        for twice in (True, False):
            out = build(rows_shown, shown, lines, reason, twice, docline)
            if _wire_len(out) <= limit:
                return out
    return build(-1, 0, False, 0, False, False)


_VERB = r"(?:(?:보여|알려|확인해|조회해|정리해)\s*(?:줘|줘요|주세요|줄래|줄래요)?|조회|확인|어때|어때요)?\s*[?.!]*"
# "ks-vcs7", "ks-vcs7 상세 정보", "ks-vcs7 현황 보여줘", "ks-vcs7 상태 보여줘": what is left once the name is out asks about
# the thing the name names. The admin's decision (11-17, review R705-4): a VM of that name first -- a VCSA is a VM of
# its vCenter's name, in its own vCenter or in VCF's management cluster -- else the infrastructure (handover
# _target_summary asks both vCenters with the VM probe mark). "요약"/"개요" are not in it: they go on as the sentence was.
_SUMMARY_ONLY = re.compile(rf"(?:(?:상세\s*정보|정보|상태|현황)\s*(?:을|를|은|는|좀)?\s*)?{_VERB}")
_STATE_ONLY = re.compile(rf"(?:상태|현황|요약|개요)\s*(?:을|를|은|는|좀)?\s*{_VERB}")


def _short_rest(rest: str) -> str:
    # Blanks folded first and a long remainder refused outright: the patterns' optional parts each end in \s*, and over
    # an uncut run of blanks they would try every split of it (#640's 20,000-blank sentences).
    rest = " ".join((rest or "").split())
    return rest if len(rest) <= 40 else "\x00"


def summary_only(rest: str) -> bool:
    return bool(_SUMMARY_ONLY.fullmatch(_short_rest(rest)))


def state_only(rest: str) -> bool:
    """Only a word of state is left ("현황 보여줘"): the name may be a VM's, so the copy gets the sentence whole."""
    return bool(_STATE_ONLY.fullmatch(_short_rest(rest)))


@dataclass
class Gate:
    """What the hand-over does with a sentence naming a target: "refuse" (payload is the answer), "summary" (that
    infrastructure's summary), "vcenter" (a legacy vCenter on vcenter_query: keep it there)."""
    kind: str
    target: Target
    payload: Optional[Dict[str, Any]] = None


def gate(tool: str, request: str, name: str = "", cause=None) -> Optional[Gate]:
    """The hand-over's decision for a call naming a target of the fleet, or None for any other call.

    `cause` (the hand-over's judgement, called only when a legacy vCenter is named) says whether the sentence is a cause
    analysis: then the kind is "upgrade" (upgrade_reply) from every tool, instead of the refusal or the copy's answer."""
    if not _TARGETS:
        return None
    from .handover import is_how_to
    if is_how_to(request or ""):
        # A how-to is not refused here, ahead of its answer: its words cannot say whether the product answers it with a
        # document or with a value ("ks-vcs7 심각 알림 어떻게 확인해?" got VCF's alerts, review R705r2-2). The fleet
        # router's last door asks it and lets only a document through (FleetRouter._legacy_door), on every route --
        # this call, vCenter's hand-over to Operations or Logs, a merge. NSX's how-to finds no NSX copy there.
        return None
    if infra.enabled() and infra.asks_for_infra(request or "", name or ""):
        # "ks-vcs7 인프라 현황 보여줘" from any query tool: the overview reads vCenter alone (infra.py).
        return None
    product = (tool or "").split("_", 1)[0]
    legacy = legacy_named(_TARGETS, request or "", name or "")
    if (legacy and cause is not None and upgrade_enabled() and (product in _PRODUCT or tool == "vcenter_query")
            and len(mentioned_targets(_TARGETS, request or "", name or "")) == 1 and cause(legacy[0])):
        # One legacy vCenter and nothing else named: two targets keep the refusal, which names them all.
        return Gate("upgrade", legacy[0])
    if legacy and product in _PRODUCT:
        return Gate("refuse", legacy[0], legacy_reply(legacy, tool, request=request or ""))
    if product != "vcenter":
        return None
    hits = named_targets(_TARGETS, request or "", name or "")
    if tool == "vcenter_query" and infra.enabled() and len(hits) == 1 and not hits[0].primary:
        target = hits[0]
        rest = without_target_name(target, request or "")
        # A `name` that is the target itself adds nothing; any other name is an object ("상세 정보" of a VM).
        own = not (name or "").strip() or (name or "").strip().lower() in target.domain.labels()
        if own and not names_target(target, rest) and summary_only(rest):
            return Gate("summary", target)
    return Gate("vcenter", legacy[0]) if legacy else None


# ------------------------------------------------------------------ one answer from every vCenter
# The four shapes that ask for every registered environment (developer A's list on #597): "전체 환경 …", "모든 vCenter
# …", "vCenter별 …", "환경별 …" -- with "각/전체/등록된 vCenter" and the English "across/all vCenters" beside them. Not a
# bare "전체"/"모든", nor "대상"/"사이트": "클러스터 전체 목록", "모든 VM", "VM 대상별 백업 상태", "모든 대상 VM 스냅샷 목록",
# "전체 사이트 목록" are one vCenter's ordinary questions, and they stay byte-identical (review R705-9).
_ALL_VC = re.compile(r"(?:전체|모든|각|등록된)\s*v\s*centers?(?![a-z])|v\s*center\s*(?:별|마다)"
                     r"|(?<![a-z])(?:all|every|each)\s+v\s*centers?(?![a-z])", re.I)
_ALL_ENV = re.compile(r"(?:전체|모든)\s*환경(?!\s*(?:설정|변수))|환경\s*(?:별|마다)"
                      r"|across\s+(?:all\s+)?(?:v\s*centers?|environments?)|(?<![a-z])(?:all|every|each)\s+environments?",
                      re.I)
# The particle left standing once those words are out ("모든 vCenter 의 …", "환경별로 …").
_ALL_TAIL = re.compile(r"\x00\s*(?:(?:로|의|에서|에|마다)(?![가-힣]))?")
# "모든 vCenter 목록", "등록된 vCenter 목록 보여줘": the registered vCenters themselves -- the infrastructure list.
_VC_LIST = re.compile(r"\s*vCenter\s*(?:목록|리스트|list)\s*(?:을|를)?\s*(?:보여\s*(?:줘|주세요)?|알려\s*(?:줘|주세요)?)?\s*[?.!]*",
                      re.I)

PRIMARY_LABEL = "기본(configured)"
NOT_SUMMED = "대상끼리 합산하지 않음(not summed)."


def enabled() -> bool:
    return os.getenv("BRCM_TARGETS", "on").strip().lower() not in ("off", "0", "false", "no")


def vm_timeout() -> float:
    """BRCM_TARGET_VM_TIMEOUT (5 s): each "is it a VM?" probe before a target's bare name is answered. Both vCenters are
    probed at once, so the wait is one timeout, and a probe past it reads as "not confirmed" -- the infrastructure."""
    try:
        value = float(os.getenv("BRCM_TARGET_VM_TIMEOUT", "") or 5.0)
    except ValueError:
        value = 5.0
    return value if value > 0 else 5.0


def mentioned_label(target: Target, request: str, name: str = "") -> str:
    """The target's name as the sentence (or `name`) wrote it: what a VM of that name would be called."""
    from .fleet import _first_mention
    _, bare = _first_mention(target, request or "")
    return bare.group(0) if bare is not None else (name or "").strip() or target.domain.name


def timeout() -> float:
    try:
        value = float(os.getenv("BRCM_TARGETS_TIMEOUT", "") or 20.0)
    except ValueError:
        value = 20.0
    return value if value > 0 else 20.0


def cap() -> int:
    from .incident import _chars
    return _chars("BRCM_TARGETS_CHARS", default=2800)


def asks_all(request: str) -> bool:
    return bool(_ALL_VC.search(request or "") or _ALL_ENV.search(request or ""))


def plain_question(request: str) -> str:
    """The sentence without the words that asked for every environment: what each vCenter is asked, and what a
    chip asks one target. "전체 환경" is no object of a vCenter and goes; "모든 vCenter" leaves "vCenter" -- "모든 vCenter
    버전 알려줘" without it was "버전 알려줘", which no vCenter answers (review R705-3)."""
    text = _ALL_ENV.sub("\x00", request or "")
    text = _ALL_VC.sub("\x01", text)
    text = _ALL_TAIL.sub(" ", text)
    text = re.sub(r"\x01\s*(?:(?:의|에서|에|마다|로)(?![가-힣]))?", " vCenter ", text).replace("\x00", " ")
    return " ".join(text.split()) or (request or "")


def asks_vcenter_list(request: str) -> bool:
    """"모든/등록된 vCenter 목록 (보여줘)": the list of registered infrastructures (infra.py), not a question to each."""
    return bool(_ALL_VC.search(request or "")) and bool(_VC_LIST.fullmatch(plain_question(request)))


def _wire_len(payload: Dict[str, Any]) -> int:
    from .vmtopo import wire_len
    return wire_len(payload)


def _one_line(text: str, size: int = 200) -> str:
    return " ".join(str(text or "").split())[:size]


def _parts(payload: Dict[str, Any]) -> Tuple[str, str]:
    """(the headline, the rest: the table) of one product answer. vCenter's lists carry the table in data.table;
    others write headline and table into `reply`, which is split so the table can go and the headline stay."""
    head = payload.get("headline") if isinstance(payload.get("headline"), str) else ""
    reply = payload.get("reply") if isinstance(payload.get("reply"), str) else ""
    head = (head or reply.split("\n\n", 1)[0]).strip()
    body = ""
    if reply.strip() and reply.strip() != head:
        body = reply.strip()[len(head):].strip() if reply.strip().startswith(head) else reply.strip()
    if not body:
        data = payload.get("data")
        if isinstance(data, dict) and isinstance(data.get("table"), str):
            body = data["table"].strip()
    return head, body


@dataclass
class Asked:
    key: str             # the target's domain key, PRIMARY_LABEL for an env-configured vCenter with no fleet domain
    chip_name: str       # what names it in a chip ("" for the configured one: the plain question asks it)
    payload: Optional[Dict[str, Any]] = None
    why: str = ""        # why there is no payload
    version: str = ""


def merge(request: str, answers: List[Asked], limit: int) -> Dict[str, Any]:
    """One reply, a section per target in the order given; nothing summed across them.

    A target that did not answer has its line with the reason -- never left out. Over `limit` the largest tables go
    first, each replaced by a chip that asks that target alone: every target's headline (its counts) is worth more
    than one target's rows."""
    plain = plain_question(request)
    sections = []
    for a in answers:
        label = f"[대상(target): {a.key}{' · ' + a.version if a.version else ''}]"
        chip = f"{a.chip_name} {plain}" if a.chip_name else plain
        p = a.payload
        if p is None:
            sections.append({"key": a.key, "ok": False, "head": f"{label} 응답 없음(no answer): {a.why}", "table": "",
                             "chip": chip})
            continue
        if p.get("error") or p.get("redirect") or p.get("ok") is False:
            reason = _one_line(p.get("suggested_reply") or p.get("headline") or p.get("detail") or p.get("error")
                               or p.get("redirect") or "")
            sections.append({"key": a.key, "ok": False, "head": f"{label} 답하지 못함(not answered): {reason}",
                             "table": "", "chip": chip})
            continue
        head, table = _parts(p)
        sections.append({"key": a.key, "ok": True, "head": f"{label} {head}".rstrip(), "table": table, "chip": chip})
    answered = sum(1 for s in sections if s["ok"])
    opener = (f"등록된 대상 {len(sections)}곳에 물음(asked {len(sections)} targets): {answered}곳이 답함"
              + ("" if answered == len(sections) else f", {len(sections) - answered}곳은 답하지 못함(아래에 이유)")
              + f". {NOT_SUMMED}")

    def build(cut: set, shown: Optional[int] = None) -> Dict[str, Any]:
        parts, chips = [opener], []
        kept = sections if shown is None else sections[:shown]
        for s in kept:
            parts.append(s["head"])
            if s["table"] and s["key"] not in cut:
                parts.append(s["table"])
            elif s["table"]:
                parts.append(f"(표는 상한 때문에 생략 — '{s['chip']}' 로 물으면 이 대상만 답합니다)")
                chips.append(s["chip"])
        folded = sections[len(kept):]
        if folded:
            # Every target is still said: by its key in one line, and how to ask it alone (review R705-8: seventeen
            # targets were 5,085 chars with every table gone).
            keys = [s["key"] for s in folded]
            parts.append(f"(상한 때문에 {len(folded)}곳 더 접음: {', '.join(keys[:8])}{' 외' if len(keys) > 8 else ''} — "
                         f"'{folded[0]['chip']}' 처럼 대상 이름을 넣어 물으면 그 대상만 답합니다)")
            chips = [s["chip"] for s in folded] + chips
        used = {"source": "gateway-targets", "asked": [s["key"] for s in sections],
                "answered": [s["key"] for s in sections if s["ok"]]}
        if folded:
            used = {"source": "gateway-targets", "asked": len(sections), "answered": answered, "folded": len(folded)}
        return {"status": "ok", "ok": answered > 0, "reply": "\n\n".join(parts),
                "note": ("Print `reply` as is, every [대상(target): …] section. Do not add up numbers across targets; "
                         "a section that says it did not answer did not."),
                "used": used, **({"next": chips[:3]} if chips else {})}
    cut: set = set()
    out = build(cut)
    for s in sorted((s for s in sections if s["table"]), key=lambda s: -len(s["table"])):
        if _wire_len(out) <= limit:
            break
        cut.add(s["key"])
        out = build(cut)
    if _wire_len(out) > limit:
        # Still over with every table gone (many targets, long heads): each head to its first line.
        for s in sections:
            s["head"] = _one_line(s["head"])
        out = build(cut)
    for shown in range(len(sections) - 1, 0, -1):
        # Still over: the last sections fold into one line that names them.
        if _wire_len(out) <= limit:
            break
        out = build(cut, shown)
    return out


_MARKS = ("[vm-topology-only]", "[vm-topology]", "[supervisor-presence-only]")


def make_all_targets_middleware(targets: List[Target]):
    """Fan an every-environment vcenter_query out to the configured vCenter and every copy, and merge.

    Between the hand-over and the fleet router: a forwarded call is fanned out too, and the configured vCenter is
    asked through the router like any call. A sentence that names a target, continues a list, asks a how-to or
    carries a gateway mark falls through unchanged -- so does everything when BRCM_TARGETS=off.
    """
    from fastmcp import Client
    from fastmcp.server.middleware import Middleware
    from mcp.types import CallToolRequestParams

    from .flow import note_route
    from .handover import as_result, asks_for_rest, is_how_to, result_payload

    class AllTargets(Middleware):
        async def on_call_tool(self, context, call_next):
            tool = context.message.name or ""
            args = dict(context.message.arguments or {})
            request = args.get("request", "") if isinstance(args.get("request"), str) else ""
            others = [t for t in targets if not t.primary]
            if (tool != "vcenter_query" or not enabled() or not others or not asks_all(request)
                    or any(m in request for m in _MARKS) or asks_for_rest(request) or is_how_to(request)
                    or named_targets(targets, request, args.get("name", "") or "")):
                return await call_next(context)
            try:
                return await self._fan_out(context, call_next, tool, args, request)
            except Exception:  # noqa: BLE001 - the configured vCenter's own answer beats a crash of the merge (rule 3)
                log.exception("targets: fanning %r out failed; the configured vCenter answers", request)
                note_route("targets: fan-out failed; configured vCenter only")
                return await call_next(context)

        async def _vcenter_list(self, context, call_next, request):
            """"모든 vCenter 목록": the registered infrastructures' list (infra.py), the configured vCenter asked through
            the router and the others through their copies, as "VMware 인프라 목록 보여줘" reads them."""
            async def call(name, arguments):
                return result_payload(await call_next(context.copy(
                    message=CallToolRequestParams(name=name, arguments=arguments))))
            estate = infra.infras(call, targets)
            note_route(f"targets: {request!r} is the vCenter list; infra list of {len(estate)}")
            return as_result(await infra.run_list("all", estate, estate))

        async def _fan_out(self, context, call_next, tool, args, request):
            if infra.enabled() and asks_vcenter_list(request):
                return await self._vcenter_list(context, call_next, request)
            others = [t for t in targets if not t.primary]
            plain = plain_question(request)
            sent = dict(args, request=plain)
            wait = timeout()

            def ask_primary(name: str, arguments: Dict[str, Any]):
                async def run():
                    return result_payload(await call_next(context.copy(
                        message=CallToolRequestParams(name=name, arguments=arguments))))
                return run()

            def ask_copy(target: Target, name: str, arguments: Dict[str, Any]):
                async def run():
                    # Outside the router: the copy's "나머지" memory is now this question's (Target.side_calls).
                    note_side_call(target)
                    async with Client(target.servers["vcenter"]) as client:
                        result = await client.call_tool(name, arguments, raise_on_error=False)
                    return scrubbed(result_payload(result), target.domain.vcenter)
                return run()

            async def guarded(coro) -> Tuple[Optional[Dict[str, Any]], str]:
                try:
                    payload = await asyncio.wait_for(coro, wait)
                except asyncio.TimeoutError:
                    return None, f"{wait:g}초 안에 답이 없음(timeout)"
                except Exception as exc:  # noqa: BLE001 - one target must not take the others' answers with it
                    log.warning("targets: %s failed: %s", tool, type(exc).__name__)
                    return None, f"연결 실패({type(exc).__name__})"
                return (payload, "") if isinstance(payload, dict) else (None, "답을 읽지 못함(no payload)")

            primary = next((t for t in targets if t.primary), None)
            vc_host = os.getenv("VC_HOST", "").strip().split("://")[-1].strip("/")
            jobs: List[Tuple[Asked, Any, Any]] = []        # (entry, the question, the version check or None)
            entry = Asked(primary.domain.key if primary else PRIMARY_LABEL, "")
            host = _host(primary) if primary else vc_host
            jobs.append((entry, ask_primary(tool, sent), None if infra.known_release(host) or not host
                         else ask_primary(infra.INFO_TOOL, {})))
            hosts = [host]
            for t in others:
                entry = Asked(t.domain.key, chip_name(t, targets))
                server = t.servers.get("vcenter")
                hosts.append(_host(t))
                if server is None:
                    entry.why = ("연결 안 됨(레거시 vCenter 의 계정이 없거나 연결 실패 — brcm-setup fleet-probe)"
                                 if t.domain.legacy else "연결 안 됨(SDDC Manager 에서 계정을 못 찾았거나 연결 실패)")
                    jobs.append((entry, None, None))
                    continue
                jobs.append((entry, ask_copy(t, tool, sent), None if infra.known_release(_host(t))
                             else ask_copy(t, infra.INFO_TOOL, {})))

            async def nothing():
                return None, ""
            flat = []
            for _e, q, v in jobs:
                flat += [guarded(q) if q is not None else nothing(), guarded(v) if v is not None else nothing()]
            got = await asyncio.gather(*flat)
            answers = []
            for i, (entry, q, _v) in enumerate(jobs):
                (payload, why), (info, _w) = got[2 * i], got[2 * i + 1]
                if q is not None:
                    entry.payload, entry.why = payload, why
                if isinstance(info, dict):
                    infra.note_release(hosts[i], infra.read_info(info))
                entry.version = infra.kind_label(hosts[i]) if hosts[i] else ""
                answers.append(entry)
            note_route(f"targets {tool} -> {', '.join(a.key for a in answers)}")
            merged = merge(request, answers, cap())
            if not merged["ok"]:
                # No vCenter answered ("모든 vCenter 인증서 만료일", "전체 환경 vSAN 상태" -- each one says it is another
                # product's): three refusals are no answer. The configured vCenter answers the sentence as it was, and
                # the hand-over moves a refusal as it did before (review R705-3).
                note_route("targets: no vCenter answered; the configured one answers the sentence as it was")
                return await call_next(context)
            return as_result(merged)

    return AllTargets()
