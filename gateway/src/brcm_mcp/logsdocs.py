"""A document question asked of logs_query: only a clear procedure goes to the documents; any other how-to keeps Logs'
answer, with one line and a chip to the documents (#766 L-14, the admin's plan on PR #782, 2026-11-21).

Logs reads every sentence with 로그 in it as a request for lines, so "로그 번들 수집 방법 알려줘" was answered with the last
24 hours' summary (the #769 baseline). Twice (review R782 round 1 and 2) the gateway tried to CHOOSE, by the shape of the
sentence alone, between "a document question" and "a value question" -- and each time the choice lost the other side:
with kb/vcenter loaded the documents find SOME page for nearly any log sentence, so "로그인 실패 어떻게 확인해?", "로그 수집
상태 확인 방법", "hostd 에러 어떻게 봐?" got an unrelated KB in place of Logs' topic and collection answers (89 of 111 worse
than main in round 2). So the gateway does not choose where it cannot tell (handover.logs_document_shape):

- DOCUMENTS -- a clear procedure: a procedure word heading the ask (수집·설정·구성·설치·번들·보존·전달·포워딩·활성화 +
  방법·절차·법·가이드·매뉴얼 / 어떻게 + a requesting verb / 하려면). The place of a named log file ("hostd 로그 위치") was
  here until review R782r3-2 and is COMPONENT now (below). It goes to the documents, as the first commit did, and the
  document answer gets the chip "<the sentence> 로그에서 찾아줘" -- whoever wanted this environment's lines gets them in
  one press (procedure_chip).
- COMPONENT -- the place of a named log ("hostd 로그 위치", "vpxa 로그 경로", handover.WHERE_SHAPE). The operations note
  the vCenter bundle carries has a table of where each component writes (#764 K-61, PR #801), and which sentence names a
  component of it only the product that loaded the note can say. So vcenter_query is asked the sentence under a mark
  (LOG_PLACE_MARK), once, inside BRCM_LOGS_WHERE_TIMEOUT, and that one call is the whole of it: vCenter answers with
  the rows -- they are the user's answer, a vCenter turn like any other, with the chip back to the lines -- or with
  "not a component", having remembered nothing. Anything but the rows -- no, a failure, a slow vCenter, an NSX word
  (kb/nsx has no note), vcenter_query not mounted -- is AMBIGUOUS exactly as before, with no other call. No answer is
  asked for and dropped: both earlier shapes of this did that and left the dropped answer in vCenter's follow-up
  memory (reviews R807-2 and R807b-1 of PR #807), and the first had no time limit (R807-3).
- AMBIGUOUS -- any other how-to shape ("…확인 방법", "…어떻게 봐/확인해", "…보는 법/찾는 법", a how-to with a Logs topic or a
  fault word, a named object's): Logs' answer is NOT changed. One line and one chip are added (with_document_chip):
  "절차·문서를 찾으시면 아래 질문으로 물어보세요." and "<the sentence> 문서에서 찾아줘", which asked of logs_query (or
  vcenter_query) goes to the documents (CHIP). The way #768 G-51 ended (logdiskother.py), after the same two failures.
- anything else is a value question, and nothing here touches it: main's answer, byte for byte.

The chip does not search the documents first (one question, one call): pressed, it is the documents' answer -- a page,
or their "찾지 못했습니다". When the documents' tool does not search at all (it declines the sentence, or answers it with a
value), that is what is said -- "문서 검색이 이 문장을 받지 않았습니다 …", not "찾지 못했습니다" (not_searched, review R782r3-3)
-- and never Logs' summary again.

Over the answering product's cap the chip goes first, then the line; the product's answer is never cut.
BRCM_LOGS_DOCS=off is main: no route, no line, no chip.
"""
from __future__ import annotations

import copy
import os
import re
from typing import Any, Dict, List, Optional

from .plain import finished_chips, with_chips
from .vmtopo import wire_len

DOCUMENTS = "documents"
AMBIGUOUS = "ambiguous"
COMPONENT = "component"
CHIP = "chip"

# A copy of vcenter_mcp.tools.LOG_PLACE_MARK; gateway/tests/test_gateway.py (test_the_log_place_mark_is_the_products)
# checks the two are the same. The request STARTS with it: the text elsewhere in a sentence is the user's (R807b-2).
LOG_PLACE_MARK = "[log-place]"
WHERE_SECONDS = 5.0


def where_timeout() -> float:
    """Seconds the marked call may take (BRCM_LOGS_WHERE_TIMEOUT, default 5, 1 to 30): past it the sentence is Logs', as
    on main (review R807-3: with no limit a hung vCenter held Logs' answer for as long as it hung). Zero, a negative
    number, nan and anything unreadable are the default, not the shortest limit (R807b-3): 0 does not switch the
    feature off -- BRCM_LOGS_DOCS=off does -- and read as 1 s it would only have made vCenter look slow."""
    try:
        seconds = float(os.getenv("BRCM_LOGS_WHERE_TIMEOUT", "") or WHERE_SECONDS)
    except ValueError:
        return WHERE_SECONDS
    if not seconds > 0:                     # 0, negatives and nan
        return WHERE_SECONDS
    return min(30.0, max(1.0, seconds))


def where_request(sentence: str) -> str:
    return f"{LOG_PLACE_MARK} {sentence}"


def names_component(payload: Any) -> bool:
    """True only for the rows vCenter answered the marked sentence with (`log_component: true`). Its "not a component",
    a failure, a refusal, an answer of any other shape (an older vCenter that does not know the mark reads the request
    as a sentence of its own) leave the sentence to Logs."""
    return isinstance(payload, dict) and not payload.get("error") and payload.get("log_component") is True


# The two chips' endings. Each is the other's mirror, and neither is a sentence a user writes for lines or for a KB of
# lines: "esx08 오류 로그 KB 찾아줘" is the KB Logs attaches to its patterns and stays with Logs, so the chip says where
# to search, not what to find.
TO_LOGS = "로그에서 찾아줘"
TO_DOCS = "문서에서 찾아줘"
_CHIP_SAID = re.compile(r"^\s*(?P<core>.+?)\s*문서에서\s*찾아\s*(?:줘|주세요|줄래요?|주실래요?)?\s*[.?!？]*\s*$")

LINE = "절차·문서를 찾으시면 아래 질문으로 물어보세요."
# The line when the chip did not fit: it must not point at a question that is not there.
LINE_ALONE = f"절차·문서를 찾으시면 문장 끝에 \"{TO_DOCS}\" 를 붙여 물어보세요."

# Chips in all on an answer a chip is added to (logdiskother.MAX_CHIPS, infrafleet.MAX_CHIPS): the product's own are
# never pushed out.
MAX_CHIPS = 6


def enabled() -> bool:
    return os.getenv("BRCM_LOGS_DOCS", "on").strip().lower() not in ("off", "0", "false", "no")


def cap(tool: str) -> int:
    """The answering product's own cap (the answer is its answer)."""
    from .incident import _chars
    return _chars({"nsx_query": "NSX_MAX_RESPONSE_CHARS", "logs_query": "LOGS_MAX_RESPONSE_CHARS"}.get(
        tool, "VC_MAX_RESPONSE_CHARS"))


def chip_core(request: str) -> Optional[str]:
    """What the documents chip asks about when the sentence is that chip ("로그 확인 방법 문서에서 찾아줘" -> "로그 확인 방법").
    The chip of a sentence that ended on a document word (related_chip) has its 문서 back: "로그 수집 관련 문서에서 찾아줘" ->
    "로그 수집 관련 문서"."""
    m = _CHIP_SAID.match(request or "")
    if not m:
        return None
    core = m.group("core").strip()
    return f"{core} 문서" if re.search(r"(?<![가-힣])관련$", core) and core != "관련" else core


_LINES_SAID = re.compile(r"^\s*(?P<core>.+?)\s*로그에서\s*찾아\s*(?:줘|주세요|줄래요?|주실래요?)?\s*[.?!？]*\s*$")


def lines_core(request: str) -> Optional[str]:
    """What the chip back to the lines asks about when the sentence is that chip ("로그 번들 수집 방법 로그에서 찾아줘")."""
    m = _LINES_SAID.match(request or "")
    return m.group("core").strip() if m else None


def procedure_chip(core: str) -> str:
    return f"{core} {TO_LOGS}"


def document_chip(core: str) -> str:
    return f"{core} {TO_DOCS}"


def related_chip(stem: str) -> str:
    """The documents chip of a sentence that itself ends on a document word ("로그 수집 문서", "syslog 설정 KB" -- `stem` is
    the sentence without it): the word once, not "… 문서 문서에서 찾아줘" (review R782r3-6). chip_core reads it back."""
    return f"{stem} 관련 {TO_DOCS}"


def _chips(payload: Dict[str, Any]) -> List[str]:
    nxt = payload.get("next")
    return [c for c in nxt if isinstance(c, str)] if isinstance(nxt, list) else []


def _added(payload: Dict[str, Any], line: str, chips: List[str]) -> Dict[str, Any]:
    """`payload` with `line` written where the model writes it and `chips` after the product's own (logdiskother._with_line)."""
    out = copy.deepcopy(payload)
    have = _chips(out)
    more = [c for c in chips if c not in have]
    if more:
        out["next"] = have + more
    note = out.get("note")
    block = finished_chips(note)
    if block is not None:
        # vCenter's lean server wrote its chips out as lines the model copies (#236): the line before the list, the chip
        # in it -- `next` alone is not printed there (infraline._into_note, R717-1).
        out["note"] = with_chips(note, block[1] + [c for c in more if c not in block[1]], line)
    elif line and isinstance(out.get("reply"), str) and out["reply"].strip():
        # A finished reply (Logs' answer): 159's plain layer sends the model `reply` and the chips only, so the line is
        # in `reply`; plain.py writes `next` under it.
        out["reply"] = out["reply"].rstrip() + "\n\n" + line
    elif line:
        told = "After everything above, after a blank line, write this line exactly as written: " + line
        out["note"] = f"{note} {told}" if isinstance(note, str) and note.strip() else told
    return out


def _room(payload: Dict[str, Any]) -> bool:
    return len(_chips(payload)) < MAX_CHIPS


def with_document_chip(payload: Any, chip: str, limit: int) -> Optional[Dict[str, Any]]:
    """Logs' own answer to an ambiguous how-to, with the line and the documents chip; None to leave it as it was."""
    if not isinstance(payload, dict) or payload.get("error") or payload.get("redirect") or not chip:
        return None
    shapes = ([(LINE, [chip])] if _room(payload) else []) + [(LINE_ALONE, [])]
    for line, chips in shapes:
        out = _added(payload, line, chips)
        if wire_len(out) <= limit:
            return out
    return None


def with_logs_chip(payload: Any, chip: str, limit: int) -> Optional[Dict[str, Any]]:
    """The documents' answer to a clear procedure, with the chip back to the lines; None to leave it as it was. No line:
    the page answers what was asked, and the chip says what else it can be."""
    if not isinstance(payload, dict) or payload.get("error") or payload.get("redirect") or not chip or not _room(payload):
        return None
    out = _added(payload, "", [chip])
    return out if wire_len(out) <= limit else None


def not_searched(core: str, asked: str, declined: str, lines_chip: str = "") -> Dict[str, Any]:
    """The documents chip, pressed, and the documents' tool did not search for the sentence: it declined it (`declined`:
    vCenter's not_available_yet for a sentence with a log word, a question back) or answered it with a value of the
    environment (`declined` empty). Said as exactly that. "찾지 못했습니다" would say a search found nothing when none was
    made (review R782r3-3: "hostd 로그 수집 방법" is refused while the same KB has a page for "hostd 로그 위치") -- and the
    answer is still not Logs' summary again, which the user already had."""
    kind = re.sub(r"[^\w.-]+", "_", declined or "")[:40]
    why = (f"문서 도구({asked})가 이 문장을 문서 질문으로 읽지 않고 거절했습니다: {kind}" if kind
           else f"문서 도구({asked})가 이 문장을 문서 질문으로 읽지 않고 이 환경의 값으로 답했습니다")
    reply = (f"문서 검색이 이 문장을 받지 않았습니다 — \"{core}\": {why}. "
             "문서를 검색하지 않았으므로 문서가 없다는 뜻은 아닙니다. 낱말을 바꿔 다시 물어 주세요.")
    if lines_chip:
        reply += f" 이 환경의 로그를 보시려면 \"{lines_chip}\" 로 물어보세요."
    out = {"status": "ok", "ok": True, "reply": reply,
           "note": "Print `reply` as is. The documents were not searched: do not say that no document exists, and do not "
                   "call another tool with this sentence.",
           "used": {"route": "logs document chip", "asked": asked, "returned": kind or "a value answer",
                    "searched": False, "source": "gateway-logs-docs"}}
    if lines_chip:
        out["next"] = [lines_chip]
    return out


def unread(core: str, asked: str, kind: str) -> Dict[str, Any]:
    """The documents chip, pressed, and the documents' tool failed: said so -- not "no document"."""
    kind = re.sub(r"[^\w.-]+", "_", kind or "")[:40] or "unknown"
    return {"error": "query_failed", "detail": f"{asked}: {kind}",
            "suggested_reply": (f"문서 도구({asked}) 호출이 실패해 \"{core}\" 문서를 확인하지 못했습니다(실패: {kind}). "
                                "문서가 없다는 뜻은 아닙니다."),
            "note": "Reply with `suggested_reply` only.",
            "used": {"route": "logs document chip", "asked": asked, "returned": f"failed: {kind}", "source": "gateway-logs-docs"}}
