"""The gateway's questions back as the last answer the user got (#1025, the admin's decisions of 2026-12-22).

"'ks-sddd9-mgr' … 뜻하셨나요?" (infratypo.question), "어느 인프라의 주요 이슈를 분석할까요?" (issues.ask_back) and "무엇의 상태를
볼까요?" (statefine.ask_what) read nothing, so nothing can go on from them. What was asked next went on from the answer
before the question instead, and each tool in its own way: right after a VM list and the summary's question,
vcenter_query's "나머지 보여줘" gave rows 16~30 while ops_query said it had no list, and "해결 방법 알려줘" opened a document
about the problem from before the question.

The question is kept in Turn.not_found, whose doors hold a rest, a remedy and "더 자세히" already (logdiskother.NotFound says
which, and how long); only the words and the chips are the question's. Not kept: the question back about a period that has
not come (future.py) -- there "나머지" goes on with the list the user saw, by review R900r2 P2-1.

Held is what names nothing. A rest that says which list it means -- the one shown right before the question ("VM 나머지 보여줘"
after "VM 목록 보여줘") -- goes on with it (named_list), as a document named by its number does. And the question is kept as
long as a product keeps the list it would have gone on with (ttl): the conversation is one for every chat today, and
somebody else's question held "나머지" for good (the admin's decisions on the QA of 12-22).
"""
from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, List, Optional

from . import infra, issues, ledger, logdiskother, statefine

HELD_SOURCE = "gateway-question-held"
# The first words of every answer held after a question back (Asked._payload).
MISREAD = "문맥을 이해하지 못했습니다"
# The question's `used.source` -> what it asked, what has not been done yet, and how to answer it.
_QUESTIONS = {
    issues.ASK_SOURCE: ("어느 인프라의 주요 이슈를 볼지", "분석", "인프라를 골라 다시 물어 주세요."),
    statefine.ASK_SOURCE: ("무엇의 상태를 볼지", "조회", "볼 것을 골라 다시 물어 주세요."),
}


class Asked(logdiskother.NotFound):
    """A question back: `asked` what it asked ("… 볼지"), `undone` the verb of what was not done, `how` the way to answer it,
    `chips` its own chips, `listed` the question of the list the user was reading before it ("" for none), `product` whose list that was.
    `read`: the section the user had read of the document a "찾지 못했습니다" right before this question had found
    (NotFound.read) -- vCenter may hold the section it did not show."""

    __slots__ = ("asked", "undone", "how", "chips", "listed", "product", "source", "at")

    def __init__(self, asked: str, undone: str, how: str, chips: List[str], before: str = "", ended: bool = False,
                 read: str = "", listed: str = "", product: Optional[str] = None, source: str = HELD_SOURCE) -> None:
        super().__init__("", "", read=read, before=before, ended=ended)
        self.product, self.at = product, time.monotonic()
        self.asked, self.undone, self.how, self.source = asked, undone, how, source
        self.chips, self.listed = [c for c in chips if isinstance(c, str)], listed

    def names_before(self, request: str) -> bool:
        """Also a sentence with a registered infrastructure's name in it: the user's answer to the question, and it goes
        where that name sends it ("ks-vcs7 나머지 보여줘" is ks-vcs7's own vCenter's)."""
        return bool(infra.named(request or "", infra.infras(infra._no_call))[0]) or self._names_document(request)

    def _names_document(self, request: str) -> bool:
        """The document read before the question, by its number -- not where vCenter would go on with the section of it that
        was found and never shown (the follow off): that rest stays held, as NotFound.chosen_in holds it."""
        return super().names_before(request) and (
            not self.read or "doc" in ledger.follow_groups() or bool(logdiskother.names_section(request, self.read)))

    def _payload(self, none: str, returned: str) -> Dict[str, Any]:
        # The admin, 2026-12-24: "되묻기 뒤에 나머지를 말할 이유가 있나? 이상한 문맥이면 문맥을 이해하지 못했다고 답변해". The
        # answer used to open with what there was none of and go on "아직 아무것도 <분석>하지 않았습니다" -- which was not
        # even true right after a summary (#1146). It now says the context was not understood, and why.
        said = (f"앞서 {self.asked} 되물었고, 그 뒤로" if self.again else f"직전 답은 {self.asked} 되물은 것이라")
        # The answers to the question first; then the way back to what the user was reading, which is no longer continued.
        back = (f"{self.read.replace(' · ', ' ')} 보여줘" if self.read else
                f"{self.before.split(' · ')[0].strip()} {'' if self.ended else '나머지 '}보여줘" if self.before
                else self.listed)
        chips = self.chips + ([back] if back and back not in self.chips else [])
        return {"status": "ok", "ok": True, "reply": f"{MISREAD} — {said} {none}. {self.how}",
                **({"next": chips} if chips else {}), "note": "Print `reply` as is. Do not call another tool for it.",
                "used": {"source": self.source, "view": "held", "returned": returned}}

    def rest_held(self, request: str = "", detail: bool = False) -> Dict[str, Any]:
        return self._payload("더 자세히 볼 내용이 없습니다" if detail else "이어 볼 내용이 없습니다",
                             "nothing to detail" if detail else "nothing to continue")

    def solution_held(self) -> Dict[str, Any]:
        return self._payload("이어 볼 해결 방법이 없습니다", "nothing to follow up")


def before(turn, product: Optional[str]) -> Dict[str, Any]:
    """What the user was reading when the question came, as Asked takes it. Asked again with nothing else in between, it is
    still what came before the first question -- the turn's own list is the question by then."""
    last = turn.not_found
    if isinstance(last, Asked):
        listed, product = last.listed, last.product
    else:
        listed, product = (turn.listed or "") if turn.more else "", product
    return {"before": logdiskother.page_head(turn.last_ref), "ended": turn.last_ref_ended,
            "read": last.read if last is not None else "", "listed": listed, "product": product}


def ttl() -> float:
    """Seconds a question is kept: vCenter's own memory of what it would have gone on with (VC_TURN_MEMORY_TTL)."""
    try:
        return float(os.getenv("VC_TURN_MEMORY_TTL", "600") or 600)
    except ValueError:
        return 600.0


def expire(turn) -> None:
    """Forget a question older than ttl(): what is asked next is answered as before it was kept -- the summary's and the
    state's left no product to go on with, the one about a name left the turn as it was."""
    last = turn.not_found
    if isinstance(last, Asked) and time.monotonic() - last.at > ttl():
        turn.not_found = None
        if last.source != HELD_SOURCE:
            turn.last_product, turn.listed, turn.more = last.product, last.listed or None, bool(last.listed)


_ONLY = re.compile(r"((?:나머지|남은\s*(?:거|것)?))\s*만(?=\s|$)")


def _kinds(text: str) -> List[str]:
    """The kinds of list named in `text`, in the order they are said (handover._LIST_NOUNS; "목록" and the like name none)."""
    from .handover import _LIST_NOUNS
    found = [(m.start(), kind) for kind, noun, _owners in _LIST_NOUNS if kind not in ("list", "member")
             for m in noun.finditer(text)]
    return [kind for _at, kind in sorted(found)]


def named_list(turn, request: str, args: Dict[str, Any], ops_alerts: bool = False) -> str:
    """When `request` is the rest of the very list shown right before the question, by that list's name, the turn is put
    back to that list -- the hand-over then takes the sentence for its continuation (bare_continuation), whichever tool was
    called -- and the sentence comes back without the "만" that does not read. Any other sentence comes back as it is: a
    rest with no name, another list's ("호스트 나머지") or an object's ("esx08 나머지") stays held.

    The list's name is the last one its question says ("esx08 호스트의 VM 목록": VMs, not hosts)."""
    last = turn.not_found
    if args.get("name") or not isinstance(last, Asked) or not last.listed or last.product not in ("vcenter", "ops", "nsx", "logs"):
        return request
    from .handover import bare_continuation, fold_blank_runs, strip_question_label
    text = _ONLY.sub(r"\1", strip_question_label(fold_blank_runs(request or "")))
    plain = bare_continuation(text, last.product, last.listed, ops_alerts)
    said, shown = set(_kinds(text)), _kinds(last.listed)[-1:]
    if not plain or not said or (said != set(shown) and not (ops_alerts and not shown and said == {"alert"})):
        return request
    turn.not_found, turn.last_product = None, last.product
    turn.listed, turn.more = last.listed, True
    return text


def note(turn, payload: Any, product: Optional[str] = None) -> None:
    """Keep the summary's or the state's question in the turn when `payload`, the answer the user gets, is one of them.
    `product`: whose answer the user had before it (the question has cleared Turn.last_product by now)."""
    used = payload.get("used") if isinstance(payload, dict) else None
    if not isinstance(used, dict) or used.get("view") != "question" or used.get("source") not in _QUESTIONS:
        return
    asked, undone, how = _QUESTIONS[used["source"]]
    turn.not_found = Asked(asked, undone, how, payload.get("next") or [], **before(turn, product))
