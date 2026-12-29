# -*- coding: utf-8 -*-
"""A follow-up that names nothing: "구체적인 해결 방법 VMware KB 문서를 확인".

Private AI Services opens a new session every turn, so the model sees that
sentence alone and -- having nothing to call a tool about -- asked the user
what problem they meant (2026-10-16). The server, which remembers the last
question it answered, can turn the sentence into a document search for
that question's remedy. This module only decides whether a sentence is
such a follow-up; the tool service does the rest.

Identical in vcenter-mcp and nsx-mcp.
"""
from __future__ import annotations

import re

from .turn_memory import coming_date

# The asks: a remedy, a cause, a KB/document for "it".
_SOLUTION = re.compile(
    r"해결\s*(방법|책|방안)|조치\s*(방법|방안)|대응\s*방법|대처\s*방법|"
    r"kb\s*(문서|article)?|문서(를|로|에서)?\s*(확인|찾|검색|보여|알려)|"
    r"어떻게\s*(해결|고치|조치|대처)|원인(이|은|을)?\s*(뭐|무엇|알려|확인|찾)|"
    r"troubleshoot|resolution|how to fix|root cause",
    re.IGNORECASE)

# Words that carry no subject of their own.
_FILLER = re.compile(
    r"구체적인|구체적으로|자세한|자세히|관련된|관련|해당|위의|이것|그것|"
    r"vmware|broadcom|kb|문서|확인|찾아|검색|알려|보여|부탁|주세요|해줘|해\s*줘|"
    r"좀|대한|대해|방법|있어|있나|있는지|뭐야|무엇|뭔지|줘|문제|이슈|오류|에러|증상|"
    r"this|that|it|please|the|for|of|me",
    re.IGNORECASE)
# Particles after a Hangul syllable, at a word end.
_PARTICLE = re.compile(r"(?<![A-Za-z0-9])(을|를|이|가|은|는|에서|로|으로|의|도|과|와)(?=\s|$|[?.!,])")
# An object name (bvx-dev, esx09.rainbow.lab) or a number that names a KB
# or a page: the sentence has a subject of its own.
_HAS_SUBJECT = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[-_.][A-Za-z0-9]+)+|\d{3,}")


def asks_for_solution(request: str) -> bool:
    """Is this "the remedy / the cause / the KB for what we just discussed"?

    Args:
        request: The user's sentence.

    Returns:
        True when the sentence asks for a solution, cause or document and
        names no subject of its own -- so the only thing it can refer to
        is the previous answer.
    """
    text = (request or "").strip()
    if not text or len(text) > 80 or not _SOLUTION.search(text):
        return False
    if _HAS_SUBJECT.search(text):
        return False
    rest = _SOLUTION.sub(" ", text)
    rest = _PARTICLE.sub("", rest)
    rest = _FILLER.sub(" ", rest)
    rest = " ".join(t for t in re.split(r"[?.!,·\-\s]+", rest) if len(t) > 1)
    return len(rest) < 4


def solution_query(last_request: str) -> str:
    """The document search for the remedy of `last_request`.

    Object names are dropped (no document mentions bvx-dev) and the ask is
    appended so the search leans to Resolution/troubleshooting pages.
    """
    text = re.sub(r"[A-Za-z][A-Za-z0-9]*(?:[-_.][A-Za-z0-9]+)+", " ", last_request or "")
    text = re.sub(r"(?<!\S)(과|와|이|가|은|는|을|를|의|도)(?!\S)", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return f"{text} 해결 방법 troubleshooting".strip()


# "상위 5개", "top 5", "가장 큰 VM 3대": the count the user asked for. Not the digits of an address -- "IP 10.0.0.0/24 대역
# … 이름순 상위 5개" said "상위 24대를 요청하셨지만" (#1077): no digit, "." or "/" right before, and 대 not the start of 대역.
_TOP_ASK = re.compile(
    r"(?:상위|하위|top|bottom)\s*(\d{1,3})|(?<![0-9./])(\d{1,3})\s*(?:개|대(?!역)|건|곳)(?!\s*(?:이상|이하|초과|미만|넘))",
    re.IGNORECASE)
_SUPERLATIVE = re.compile(r"상위|하위|top\b|bottom\b|가장|제일|최대|최소|largest|biggest|most|highest|smallest|lowest",
                          re.IGNORECASE)


def asked_top(request: str) -> int:
    """The N of a top-N question, or 0 when the sentence is not one."""
    text = request or ""
    if not _SUPERLATIVE.search(text):
        return 0
    for m in _TOP_ASK.finditer(text):
        return int(next(g for g in m.groups() if g))
    return 0


def note_short_top(result: dict, request: str, rows: int) -> None:
    """When fewer rows exist than the top-N asked for, say so in the headline.

    "호스트 메모리 사용률 상위 5개는?" on a lab with four hosts answered
    "상위 4개입니다" and read like a miscount (2026-10-16). The answer is
    right; the sentence has to say why it is four.
    """
    top = asked_top(request)
    if not top or not rows or rows >= top or not isinstance(result, dict):
        return
    if not result.get("ok") or result.get("error") or result.get("more") == "yes" \
            or result.get("source") == "kb" or result.get("redirect"):
        return
    head = str(result.get("headline") or "")
    unit = "대" if ("대" in head or re.search(r"호스트|host|vm|머신|서버|엣지|노드|edge|node", request or "", re.I)) else "개"
    # "7 of 188" that fitted the answer are not all there are: "전체가 7대뿐" was said of 188.
    counts = [int(m.group(n)) for key, n in (("matched", 1), ("showing", 2)) for m in [re.match(r"(\d+) of (\d+)", str(result.get(key) or ""))] if m]
    if counts and counts[0] > rows:
        tail = f" 상위 {top}{unit}를 요청하셨지만 응답 크기 때문에 {rows}{unit}만 표시했습니다. \"나머지 보여줘\" 로 이어서 볼 수 있습니다."
    else:
        tail = f" 상위 {top}{unit}를 요청하셨지만 전체가 {rows}{unit}뿐이라 모두 표시했습니다."
    if tail.strip() in head:
        return
    result["headline"] = (head.rstrip() + tail).strip()


def note_coming_date(result: dict, request: str) -> None:
    """Say that a time ahead was not read when the answer is what stands now (#764 K-71).

    "다음 달 인증서 만료" · "다음 주 패치 일정" are answered from the state read now: there is no schedule ahead on
    this server, and an answer that does not say so reads as the plan for next week. The first sentence says it (before the reply or the headline) in the
    words the other "not read" notes use ("요청 지난달 → 달 단위는 읽지 못함"); the answer is not refused, because a
    certificate's expiry date is read as it stands and answers "다음 달" too.
    """
    ahead = coming_date(request)
    if not ahead or not isinstance(result, dict):
        return
    if not result.get("ok") or result.get("error") or result.get("redirect") or result.get("source") == "kb":
        return
    line = f"요청 {ahead} → 미래 시점은 읽지 못함, 지금 상태입니다."
    reply, head = result.get("reply"), result.get("headline")
    if isinstance(reply, str) and reply.strip():
        if line not in reply:
            result["reply"] = f"{line}\n\n{reply}"
    elif isinstance(head, str) and head.strip():
        # First, not last (#823 QA F3): on a list the headline is "전체 188대 중 20대를 표시합니다." and a model that
        # copies the first sentence left the line out.
        if line not in head:
            result["headline"] = f"{line} {head.lstrip()}"
    elif result.get("data"):
        result["headline"] = line
