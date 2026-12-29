"""The conversation ledger's context box, NSX's side (W-779; #1025, the NSX part, step 1).

대화 원장의 맥락 상자 -- NSX 쪽. 게이트웨이는 "사용자에게 간 답" 뒤에 제품의 이어보기 기억이 무엇이었는지를 원장 줄의
follow 칸에 적는다. vCenter 는 W-779 2단계부터 그렇게 한다(vcenter_mcp.turn_memory.CONTEXT_BOX). NSX 의 이어보기 기억
(읽던 문서와 그 다음 쪽, 잘린 목록의 다음 줄)은 프로세스 하나의 것이라, 게이트웨이가 묻고 버린 NSX 답이 그 기억을 바꾸면
다음 "나머지 보여줘" 가 사용자가 보지 않은 쪽을 이었다 -- 그것을 게이트웨이의 덮개(Turn.dropped)가 막고 있다(#982 12-14).
이 단계는 적기만 한다: 읽는 곳이 없어 답은 그대로다. 견주기(그림자)와 읽기는 다음 단계다.

Why: the gateway records, in the ledger row of an answer the user got, what the product's continuation memory held after
it. vCenter has done so since W-779 step 2. NSX's continuation memory -- the document being read and where its next page
starts, the cut list and how much of it was shown -- belongs to one process, so an NSX answer the gateway asked for and
dropped changed it, and the next "나머지 보여줘" continued a page the user never saw; a cover in the gateway (Turn.dropped)
stops that today. This step only writes: nothing reads the value, so the answers are the same. The comparison (shadow)
and the read are the steps after it.

How: the gateway sets CONTEXT_BOX around its call to the box it keeps for that answer (brcm_mcp.handover.follow_box and
follow_call) and this server puts its slot in `box.out[TARGET]`; the gateway keeps the one that reached the user. A
variable of this package: no import crosses the two products. A server run on its own never sees a box, and publish()
does nothing.

호출 하나의 것만 내놓는다(#1080 QA P2-1). 기억은 프로세스 하나의 것이지만 상자는 호출마다 따로다. "이 호출이 기억을
썼는가" 를 프로세스 전체의 쓰기 횟수로, "무엇을 내놓는가" 를 호출이 끝날 때의 기억으로 정했더니, 같은 때 돌던 다른 호출이
쓴 목록 표식이 아무것도 쓰지 않은 호출의 상자에 들어갔다. 그래서 쓰는 자리가 그 맥락의 호출 장부(_CALL)에 쓴 값을 알린다
(note_write).
그 호출이 쓰지 않은 필드는 원장의 것이다(#1082 QA P2-1). 프로세스의 기억으로 채웠더니, 게이트웨이가 묻고 버린 NSX 문서가
그 뒤 목록 답의 줄에 "읽던 문서" 로 실렸다 -- 사용자가 보지 않은 문서다. 호출이 내놓는 것은 "원장이 말하는, 사용자가
마지막으로 본 것(상자의 시드, 이 답이 이미 쓴 것이 있으면 그것) 위에 이 호출이 쓴 값" 이다(hand_over). 줄이 없으면 빈 값이다.
One call's own: the memory is the process's, the box is the call's. Telling "did this call write" by a count kept for
the whole process and "what to hand over" by the memory as it stood when the call ended put the list mark a call
running at the same time had written into the box of a call that wrote nothing (#1080 QA P2-1). So the place that
writes tells the call of its own context what it wrote (note_write).
The fields a call did not write are the ledger's (#1082 QA P2-1). Filled from the process's memory, an NSX document the
gateway had asked for and dropped rode into the row of the next list answer as "the article being read" -- one the user
never saw. What a call hands over is what the ledger says the user last saw (the box's seed, or what this answer has
already written) with the call's own writes over it (hand_over); with no row, nothing.
"""
from __future__ import annotations

import contextvars
import copy
import logging
import time
from typing import Any, Dict, Optional, Tuple

log = logging.getLogger("nsx_mcp.turn_context")

CONTEXT_BOX: "contextvars.ContextVar[Optional[Any]]" = contextvars.ContextVar("nsx_turn_context", default=None)

# 이 서버의 슬롯이 상자와 원장 follow 칸에서 쓰는 키. vCenter 는 "" (마운트된 것)와 사본의 도메인 이름을 쓴다 -- 도메인
# 이름에는 콜론이 없으므로 겹치지 않는다.
# The key of this server's slot in the box and in the ledger's follow column. vCenter's are "" (the mounted one) and a
# copy's domain name; a domain name has no colon, so the two never meet.
TARGET = "nsx:"

# 묶음과 필드. doc: 읽던 문서(kb_article), 그 다음 쪽의 자리(kb_page -- {} 는 끝까지 봤다는 뜻), 마지막 답이 문서였는지.
# rest: 기억한 목록의 표식(list_id -- 목록을 기억할 때마다 새 값, "" 는 기억한 목록 없음), 보여 준 줄 수, 전체 줄 수.
# 목록의 줄 자체는 싣지 않는다: 수백 줄이고 고객 환경의 이름이라 원장에 둘 것이 아니다. 표식과 자리만 있으면 "프로세스가
# 쥔 목록이 사용자가 본 그 목록인가, 어디까지 봤나" 를 가릴 수 있다.
# The groups and their fields. doc: the article being read, where its next page starts ({} = read to its end), whether
# the last answer was a document. rest: the mark of the remembered list (a new value every time a list is remembered,
# "" = none), the rows shown, the rows it has. The rows themselves are not carried: hundreds of them, names of the
# customer's environment, nothing for the ledger. The mark and the place are enough to tell whether the list the
# process holds is the one the user saw, and how far.
FOLLOW_GROUPS: Dict[str, tuple] = {
    "doc": ("kb_article", "kb_page", "last_was_kb"),
    "rest": ("list_id", "list_shown", "list_total"),
}
FOLLOW_FIELDS = tuple(name for names in FOLLOW_GROUPS.values() for name in names)
# 그림자 비교와 읽기에서 이 서버의 묶음을 부르는 이름: "nsx.doc", "nsx.rest". vCenter 의 묶음도 doc·rest 라, 게이트웨이의
# 집계(handover.follow_shadow_report)와 BRCM_LEDGER_FOLLOW_GROUPS 에서 둘이 섞이지 않게 한다.
# What this server's groups are called in the shadow comparison and, later, in the read: vCenter has a doc and a rest of
# its own, and the gateway's counts and BRCM_LEDGER_FOLLOW_GROUPS must not take one for the other.
GROUP_PREFIX = "nsx."


# 원장에 아무것도 없을 때의 슬롯. The slot when the ledger holds nothing of this server's.
EMPTY_SLOT: Dict[str, Any] = {"kb_article": "", "kb_page": {}, "last_was_kb": False,
                              "list_id": "", "list_shown": 0, "list_total": 0}

# 호출 하나의 장부: 그 호출이 쓴 값(wrote), 그림자(2단계)가 이미 견준 묶음(done). ToolService.query 가 건다. 호출 밖에서는 None.
# One call's own notes: what it wrote, and the groups the shadow (step 2) has already compared. Set by ToolService.query
# around the call; None outside one. A context variable: two calls running at the same time each have their own.
_CALL: "contextvars.ContextVar[Optional[Dict[str, Any]]]" = contextvars.ContextVar("nsx_turn_call", default=None)


def begin():
    """The start of a call. Returns what end() takes. A call inside a call is the same call: its writes are the outer
    one's."""
    if _CALL.get() is not None:
        return None
    return _CALL.set({"wrote": {}, "done": set()})


def end(token) -> None:
    if token is not None:
        _CALL.reset(token)


def note_write(values: Dict[str, Any]) -> None:
    """A write of the continuation memory, told where it happens: {field: the value written}, a copy. The same value
    written again is a write too. Outside a call nothing is noted. Never fails the write."""
    call = _CALL.get()
    if call is None:
        return
    try:
        call["wrote"].update(copy.deepcopy({name: values[name] for name in values if name in FOLLOW_FIELDS}))
    except Exception:                       # noqa: BLE001
        log.debug("turn context: a write was not noted", exc_info=True)


def wrote() -> Dict[str, Any]:
    """What this call wrote so far ({} outside a call, or when it wrote nothing)."""
    call = _CALL.get()
    return dict(call["wrote"]) if call is not None else {}


def _row() -> Optional[Dict[str, Any]]:
    """The slot the gateway's box holds for this server: what this answer has already written in it, else the seed's
    row; None with no box or no row. Not copied. Never raises: a row that is not a row is no row."""
    try:
        box = CONTEXT_BOX.get()
        if box is None:
            return None
        slot = (getattr(box, "out", None) or {}).get(TARGET)
        if not isinstance(slot, dict):
            entry = (getattr(box, "seed", None) or {}).get(TARGET)
            slot = entry.get("slot") if isinstance(entry, dict) else None
        return slot if isinstance(slot, dict) else None
    except Exception:                       # noqa: BLE001
        log.debug("turn context: the ledger's row was not read", exc_info=True)
        return None


def last_seen() -> Dict[str, Any]:
    """What the ledger says the user last saw of this server's memory, as the gateway's box carries it: what this answer
    has already written in the box, else the seed's row -- else nothing (EMPTY_SLOT). The six fields, a copy. Never
    raises."""
    slot = _row()
    seen = copy.deepcopy(EMPTY_SLOT)
    if slot is not None:
        for name in FOLLOW_FIELDS:
            if name in slot and isinstance(slot[name], type(EMPTY_SLOT[name])):
                seen[name] = copy.deepcopy(slot[name])
    return seen


def hand_over() -> None:
    """The end of a call that answered: if it wrote the memory, its slot goes to the gateway's box -- what the ledger
    says the user last saw (last_seen) with the call's own writes over it. Not the process's memory for the fields the
    call left alone: that may hold what another call wrote meanwhile, or a document an answer the gateway dropped
    opened. A call that wrote nothing hands nothing over."""
    call = _CALL.get()
    if call is None or not call["wrote"]:
        return
    publish({**last_seen(), **call["wrote"]})


def unread(group: str) -> bool:
    """Whether this call has yet to read the group -- the one read worth comparing is the first. False outside a call."""
    call = _CALL.get()
    return call is not None and group not in call["done"]


def group_value(group: str, slot: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A group of a slot as the comparison holds it: its fields, or None when it holds nothing -- no article, no page and
    the last answer no document; no list. None on both sides is "the same", and the gateway's log tells "the ledger has
    nothing" from "they differ" by it."""
    values = {name: slot.get(name) for name in FOLLOW_GROUPS[group]}
    if group == "rest":
        return values if values.get("list_id") else None
    return values if (values.get("kb_article") or values.get("kb_page") or values.get("last_was_kb")) else None


def wanted(group: str) -> bool:
    """Whether this read of the group is one the shadow compares -- asked before the value to compare is made, so that a
    call nobody compares (no box, a box without the shadow, a server on its own) does no work for it and cannot fail by
    it (QA of #1082, P3-1). The call's first read of the group, of a group the box does not read from the ledger and
    the call has not written itself. Marks the group as read by this call either way. Never raises."""
    try:
        call = _CALL.get()
        if call is None or group in call["done"]:
            return False
        call["done"].add(group)
        box = CONTEXT_BOX.get()
        if box is None or not getattr(box, "shadow", False):
            return False
        if (GROUP_PREFIX + group) in (getattr(box, "read", None) or ()):
            return False
        return not any(name in call["wrote"] for name in FOLLOW_GROUPS[group])
    except Exception:                       # noqa: BLE001
        log.debug("turn context: shadow comparison failed", exc_info=True)
        return False


def compare(group: str, method: str, mine: Any, expires_after: Optional[float] = None) -> None:
    """Shadow (step 2): the first time a call reads a group of the continuation memory, what the memory holds (`mine`,
    as group_value gives it -- or a function that makes it, called only when the read is one to compare and inside this
    function's own guard, QA of #1082 P3-1) against what the ledger says the user last saw. A line in `box.compared` for the gateway to
    count and log; the memory and the answer are not touched.

    그림자(2단계): 호출이 묶음을 처음 읽을 때, 제품이 쥔 값과 원장이 "사용자가 마지막으로 본 것" 이라고 하는 값을 견준다.
    게이트웨이가 세고 로그에 남길 줄 하나를 상자에 남길 뿐, 기억도 답도 건드리지 않는다.

    Not compared: a group this call wrote before it read it (one of its fields is among the call's own writes -- the
    value is the call's own, the seed is the answer before it; what another call wrote meanwhile is not this call's
    write, #1080 QA P2-1); a box that does not ask for the shadow; a group the box says is
    read from the ledger (the step after this one). `expires_after`: for a memory that is dropped by age (the list, after
    the product's TTL) a seed older than that is "nothing", as the memory itself is by then."""
    try:
        if not wanted(group):
            return
        if callable(mine):
            mine = mine()
        box = CONTEXT_BOX.get()
        now = time.time()
        entry = (getattr(box, "seed", None) or {}).get(TARGET)
        theirs, seed_age = None, None
        if isinstance(entry, dict):
            age = now - float(entry.get("ts") or 0)
            if expires_after is None or age <= expires_after:
                theirs, seed_age = group_value(group, entry.get("slot") or {}), age
        box.compared.append((TARGET, GROUP_PREFIX + group, method, mine == theirs, copy.deepcopy(mine),
                             copy.deepcopy(theirs), seed_age, None))
    except Exception:                       # noqa: BLE001 - a comparison never fails the answer
        log.debug("turn context: shadow comparison failed", exc_info=True)


def reading() -> Tuple[Tuple[str, ...], Optional[Dict[str, Any]]]:
    """Read (step 3): the groups the gateway's box tells this call to read from the ledger instead of the process's memory
    (`box.read` holds "nsx.doc", "nsx.rest"), and the slot to read them from -- what this answer has already written in the
    box, else the ledger's row of what the user last saw (the seed); None when there is none, and the groups are then
    empty. ((), None) with no box, or a box that asks for none of this server's groups: the memory is the process's, as before.

    읽기(3단계): 상자가 원장에서 읽으라고 한 이 서버의 묶음과, 읽을 슬롯. 이 답이 상자에 이미 쓴 것이 먼저고, 없으면 원장의
    "사용자가 마지막으로 본 것"(시드)이다. 줄이 없으면 None -- 그 묶음은 빈 것으로 읽는다. 게이트웨이가 묻고 버린 NSX 답은
    시드에 없으므로, 그 답이 프로세스의 기억에 남긴 쪽은 다음 "나머지" 에서 이어지지 않는다."""
    box = CONTEXT_BOX.get()
    if box is None:
        return (), None
    try:
        asked = getattr(box, "read", None) or ()
        groups = tuple(group for group in FOLLOW_GROUPS if (GROUP_PREFIX + group) in asked)
        if not groups:
            return (), None
        return groups, (last_seen() if _row() is not None else None)
    except Exception:                       # noqa: BLE001 - the product answers from what it has
        log.debug("turn context: reading the ledger's values failed", exc_info=True)
        return (), None


def publish(slot: Dict[str, Any]) -> None:
    """Hand this server's slot to the gateway's context box, if there is one. A copy: a later write of the memory does
    not change what was handed over. Never fails the answer -- the box is the gateway's record, not this server's."""
    box = CONTEXT_BOX.get()
    if box is None:
        return
    try:
        box.out[TARGET] = copy.deepcopy({name: slot[name] for name in FOLLOW_FIELDS})
    except Exception:                       # noqa: BLE001
        log.debug("turn context: the context box did not take the slot", exc_info=True)
