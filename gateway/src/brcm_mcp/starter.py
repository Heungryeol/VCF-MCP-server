"""A finished answer ends with questions to ask next -- also the ones no product wrote any for.

Why: the chat shows the questions under an answer as follow-up chips (the PAIS pipe cuts the "이어서 물어볼 만한 것:" list
off the answer's end and hands it to Open WebUI). An answer that has no `next` has no chips: an error, a name that
does not exist, a document that was not found, the gateway's own "이어서 보여줄 내용이 없습니다", the state verdict that
could not read everything. 159, 2026-11-23: the user saw the chips go missing under such answers and asked for them to
be there every time. A person who got "아무것도 찾지 못했습니다" and nothing to press has to type a new question from
scratch; the products know what they can answer, so the gateway offers those.

What is added: three of the product's own starting questions, only to an answer that

- is finished text (`reply`, or the `suggested_reply` of a failure the product phrased) -- that is what plain.py sends as
  text with the chips under it; a table or a hand-over note stays as the product made it;
- has no chip of its own, in `next` or written out in its text or `note` as the finished list;
- is not a hand-over (`redirect`: the model is sent to another tool, there is nothing to print) and is not "입력이 너무
  깁니다" (nothing was read, the user asks again shorter);
- still fits the product's cap with them (the same cap the answer was fitted to).
- is not a fleet copy's answer (`target`: a chip with no target in it would be asked of the default vCenter, R705-14) and
  not the router's "ambiguous domain" question back.

The questions are the ones the products answer on every environment ("VM 목록 보여줘", "알림 보여줘", ...), never one
that names an object or a time, and never the one just asked. An answer that says "'나머지 보여줘' 로" gets that chip first. They are only added when nothing else is offered, so a
product's or a route's own chips are never replaced or pushed out. BRCM_STARTER_CHIPS=off is main.
"""
from __future__ import annotations

import contextvars
import logging
import re
from typing import Any, Dict, List, Optional

from . import envswitch
from .incident import _chars, scaled
from .plain import NEXT_TITLE
from .vmtopo import wire_len

log = logging.getLogger("brcm_mcp.starter")

# Every sentence here is answered by its product on any lab (the 159 smoke file and the products' demo questions ask
# them), names nothing of the environment and asks for nothing the user must first know.
STARTERS: Dict[str, List[str]] = {
    "vcenter": ["VM 목록 보여줘", "데이터스토어 목록 보여줘", "호스트 목록 보여줘"],
    "nsx": ["세그먼트 목록 보여줘", "트랜스포트 노드 상태 보여줘", "열린 알람 보여줘"],
    "ops": ["알림 보여줘", "인프라 상태 괜찮아?", "VM 목록 보여줘"],
    "logs": ["지난 7일 오류 로그 보여줘", "알림 보여줘", "인프라 상태 괜찮아?"],
}
SHOWN = 3

# Answers that read nothing: asking again shorter is the one thing to do.
NOT_FOR = {"request_too_long"}
# `used.source` of answers that offer nothing on purpose -- a source named here is left as it is. The gateway's own
# questions back already carry the chip that answers them (or would be replaced by a starter if their own chip ever fell
# off at a cap), "all vCenters" is not the default vCenter's list, and the documents chip pressed with nothing searched
# ("문서 검색이 이 문장을 받지 않았습니다 … 낱말을 바꿔 다시 물어 주세요", logsdocs.not_searched) says to ask again, with the chip back to the
# lines when it has a log word in it (review Q792r2-1).
QUIET = {"gateway-issues-ask", "gateway-state-ask", "gateway-infra-name-ask", "gateway-targets", "gateway-logs-docs"}
MORE = "나머지 보여줘"

# The product whose answer the hand-over forwarded to this call's user (set by the hand-over where it takes an answer
# from another product's tool); None when the tool the model called answered. An error answer has no `Turn.last_product`.
FROM: "contextvars.ContextVar[Optional[str]]" = contextvars.ContextVar("starter_from", default=None)

_CAP_ENV = {"vcenter": ("VC_MAX_RESPONSE_CHARS",), "nsx": ("NSX_MAX_RESPONSE_CHARS",),
            "ops": ("OPS_MAX_RESPONSE_CHARS", "API_MAX_RESPONSE_CHARS"), "logs": ("LOGS_MAX_RESPONSE_CHARS",)}
# The gateway's own answers (the summaries, the merged analysis, the colour and the chart answers) are fitted to whichever of
# these a site set: no starting questions under one that is already near the smallest.
_ALL_CAPS = ("BRCM_ISSUES_CHARS", "BRCM_INCIDENT_CHARS", "BRCM_CHART_CHARS", "BRCM_INFRA_CHARS", "BRCM_INFRA_LINE_CHARS",
             "BRCM_LEGACY_UPGRADE_CHARS", "BRCM_TARGETS_CHARS", "BRCM_VC_COLOUR_CHARS", "VC_MAX_RESPONSE_CHARS",
             "NSX_MAX_RESPONSE_CHARS", "OPS_MAX_RESPONSE_CHARS", "API_MAX_RESPONSE_CHARS", "LOGS_MAX_RESPONSE_CHARS")


def enabled() -> bool:
    return envswitch.on("BRCM_STARTER_CHIPS")


def _same(a: str, b: str) -> bool:
    def fold(s: str) -> str:
        return re.sub(r"[\s?!.]+", "", (s or "").lower())
    return bool(fold(a)) and fold(a) == fold(b)


def _text(payload: Dict[str, Any]) -> str:
    """The finished sentence the model prints, '' when the answer is not one."""
    reply = payload.get("reply")
    if isinstance(reply, str) and reply.strip():
        return reply
    if not payload.get("redirect"):
        said = payload.get("suggested_reply") or payload.get("fallback_reply")
        if isinstance(said, str) and said.strip():
            return said
    return ""


def has_chips(payload: Dict[str, Any]) -> bool:
    """Whether the answer offers a question already: a `next` chip, or the finished list written into its text."""
    chips = payload.get("next")
    if isinstance(chips, list) and any(isinstance(c, str) and c.strip() for c in chips):
        return True
    return any(NEXT_TITLE in str(payload.get(key) or "") for key in ("reply", "suggested_reply", "fallback_reply", "note"))


def chips_for(product: str, request: str = "") -> List[str]:
    return [c for c in STARTERS.get(product or "", []) if not _same(c, request)][:SHOWN]


def _limit(product: str, own: bool = False) -> int:
    """The cap this answer was fitted to: its product's, or -- for an answer the gateway made, which no single product's
    cap fits -- the smallest one a site set."""
    if not own:
        return _chars(*_CAP_ENV[product])
    set_ = [c for c in (_chars(env, default=0) for env in _ALL_CAPS) if c > 0]
    # 코드 기본값도 모델 길이에 비례(#990) -- 곱하지 않았더니 env 가 없는 설치에서 다른 상한만 커져 칩 자리가 어긋났다(R999 P3-a).
    # The code default scales too: unscaled, an install with no cap env kept 2800 while every other cap grew.
    return min(set_) if set_ else scaled(2800)


def ensure(payload: Any, product: Optional[str], request: str = "", own: bool = False, more: bool = False) -> bool:
    """Add the product's starting questions to a finished answer that offers none; True when `payload` changed.

    `more`: the answer says it has more of its list ("... '나머지 보여줘' 로"): that continuation is the first chip."""
    if not enabled() or not isinstance(payload, dict) or product not in STARTERS:
        return False
    if payload.get("error") in NOT_FOR or not _text(payload) or has_chips(payload):
        return False
    if payload.get("target") or str(payload.get("detail") or "").startswith("ambiguous domain"):
        return False
    used = payload.get("used")
    if isinstance(used, dict) and used.get("source") in QUIET:
        return False
    limit = _limit(product, own)
    chips = chips_for(product, request)
    if more:
        chips = ([MORE] + chips)[:SHOWN]
    while chips:
        if wire_len(dict(payload, next=chips)) <= limit:
            payload["next"] = chips
            return True
        chips = chips[:-1]                      # no room: fewer, then none -- the answer is never cut for them
    return False


def ensured(result: Any, tool: str, answered_by: Optional[str], request: str = "") -> Any:
    """`result` with the starting questions added when it is a finished answer without any, or as it was.

    The questions are those of the product that answered. An answer the gateway made itself (`used.source` "gateway-…":
    the verdicts, the summaries, the questions back) names no product: the tool the model called is the one to
    ask about, as the user sees it. An error the hand-over took from another product's tool is that product's (`FROM`)."""
    from .handover import as_result, offers_more, product_of, result_payload
    try:
        payload = result_payload(result)
        if payload is None:
            return result
        payload = dict(payload)
        used = payload.get("used")
        own = isinstance(used, dict) and str(used.get("source") or "").startswith("gateway")
        product = product_of(tool) if own else (answered_by or FROM.get() or product_of(tool))
        # What the user reads says there is more: not the note -- a table's note may quote "나머지 보여줘" to tell the model
        # that it is a new call.
        if not ensure(payload, product, request, own, offers_more(dict(payload, note=""))):
            return result
        return as_result(payload)
    except Exception:  # noqa: BLE001 - the chips are a courtesy: the answer is delivered without them
        log.exception("starter chips: not added")
        return result
