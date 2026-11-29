"""세 읽기 도구(ops_query·ops_get_metric·ops_top_n -- lean 의 ops_query 까지 함수 넷)의 문 -- 아주 긴 입력이 문장 판정에 닿기 전에 막는다(#640).

서버를 따로 띄웠을 때(게이트웨이가 문장을 먼저 자르지 않을 때) 긴 입력 하나가 수십 초씩 판정에 묶였다. 이벤트 루프가 하나라
그동안 다른 호출도 모두 기다린다. 두 가지 꼴이 있었다:
  1. 긴 공백: "알림" + 공백 20,000 + "x" → 60초 넘게 답 없음. 문장 판정의 "\\s*(…)?\\s*" 꼴이 수백 곳이고 각각 공백 길이의
     제곱이 든다. vCenter·NSX(#627)·Logs(#640)와 같이 BLANK_RUN 을 넘는 공백 묶음을 BLANK_RUN 으로 줄인다.
  2. 공백 아닌 되풀이: "1" × 20,000 → 40초, "a" × 20,000 → 50초. 제곱이 드는 판정이 한두 곳이 아니라(4,000자에서 search 190번
     가운데 여럿) 정규식을 하나씩 고치면 다음 판정에서 다시 생긴다. 그래서 길이를 본다: 줄인 뒤에도 문장 칸(SENTENCE_ARGS)의 합이 MAX_CHARS 를 넘으면
     판정하지 않고 "너무 깁니다" 라고 답한다. 잘라서 답하지 않는다 -- 잘린 문장은 묻지 않은 질문일 수 있다.

The door of the three read tools (four functions with the lean ops_query): a very long input is stopped before it reaches the sentence patterns (#640).

Run alone (no gateway to cut the sentence first), one long input held the judgement for tens of seconds, and with one
event loop every other call waited meanwhile. Two shapes:
  1. A long blank run: "알림" + 20,000 blanks + "x" -> no answer in 60 s. The sentence patterns read "\\s*(…)?\\s*" in
     hundreds of places, each the square of the run. As vCenter·NSX (#627) and Logs (#640) do, a run of more than
     BLANK_RUN blanks is cut to BLANK_RUN.
  2. A non-blank repeat: "1" x 20,000 -> 40 s, "a" x 20,000 -> 50 s. The square is not in one pattern but in many, so
     mending patterns one by one only moves it. The length is checked instead: the sentence arguments together still over MAX_CHARS after the
     cut, the input is not judged and the answer says it is too long. It is not truncated and answered -- a cut sentence may be
     a question nobody asked.
"""
from __future__ import annotations

import copy
import functools
import logging
import re
from typing import Any, Dict, Optional

from .tools import wire_len

log = logging.getLogger("product_mcp.door")

# 문장도 이름도 32칸을 넘는 공백이 필요 없다(vCenter·NSX·Logs·게이트웨이와 같은 값).
# No sentence or name needs more than 32 blanks in a row (the value vCenter, NSX, Logs and the gateway use).
BLANK_RUN = 32
_LONG_BLANKS = re.compile(r"\s{%d,}" % (BLANK_RUN + 1))

# 질문 파일들에서 가장 긴 실제 문장이 183자다(scripts/routing-regress, 11-16). 그러나 운영자는 알림 설명이나 로그 몇 줄을 붙여
# 넣고 묻기도 한다 -- 2,000자로 두면 그런 2,100~4,000자 입력(멈춘 적 없는 보통 글)이 막혔다(QA 1회차). 4,000자의 최악 입력
# (숫자 되풀이)은 혼자 돌려 1.3~2.9초이고 길이의 제곱으로 는다(2,000자 0.3~0.8초, 20,000자 40초 이상) -- #640 이 게이트웨이에
# 권한 값과 같다. 보통 글은 4,000자여도 0.1초 안이다.
# The longest real sentence in the question files is 183 characters, but an operator may paste an alert description or
# a few log lines with the question: at 2,000 such 2,100-4,000 character inputs (ordinary prose that never stalled)
# were refused (QA round 1). The worst input at 4,000 (a digit run) takes 1.3-2.9 s alone and grows with the square
# (2,000: 0.3-0.8 s, 20,000: over 40 s) -- the value #640 suggests for the gateway too. Ordinary prose of 4,000
# characters stays under 0.1 s.
MAX_CHARS = 4_000

# 문장으로 읽히는 칸만 센다. `query`(필터 JSON)·`select` 는 문장 판정에 들어가지 않아 20,000자여도 0.1초였는데, 함께 세면
# 같은 필터가 JSON 문자열이면 막히고 dict 면 지나갔다(QA 1회차 P3-1). 공백 줄이기는 모든 문자열 칸에 한다(해가 없다).
# Only the arguments read as a sentence are counted. `query` (a filter JSON) and `select` never reach the sentence
# patterns (0.1 s at 20,000 characters); counted, the same filter was refused as a JSON string and passed as a dict
# (QA round 1, P3-1). The blank cut is applied to every string argument (harmless).
SENTENCE_ARGS = ("request", "name", "metric", "kind", "sort")

TOO_LONG = "request_too_long"


def fold_blank_runs(text):
    """BLANK_RUN 을 넘는 공백 묶음을 앞 BLANK_RUN 칸으로 줄인 글. 문자열이 아니면 그대로.
    The text with every run of more than BLANK_RUN blanks cut to its first BLANK_RUN; a non-string as it is."""
    return _LONG_BLANKS.sub(lambda m: m.group()[:BLANK_RUN], text) if isinstance(text, str) and text else text


def too_long(**texts) -> Optional[Dict[str, Any]]:
    """문장으로 읽히는 칸(SENTENCE_ARGS)을 모두 더해 MAX_CHARS 를 넘으면 그 답, 아니면 None. 입력을 되풀이해 적지 않는다(답 상한).
    칸마다가 아니라 합으로 본다 -- 도구는 request 와 metric 을 한 문장으로 이어 붙여 판정한다.
    The answer when the sentence arguments (SENTENCE_ARGS) together are over MAX_CHARS, else None. The input is not echoed (the response
    cap). The sum, not each one: the tools join request and metric into one sentence before judging it."""
    sizes = {k: len(v) for k, v in texts.items() if k in SENTENCE_ARGS and isinstance(v, str) and v}
    total = sum(sizes.values())
    if total <= MAX_CHARS:
        return None
    arg = max(sizes, key=sizes.get)
    reply = (f"입력이 너무 깁니다(긴 공백을 줄인 뒤 {total:,}자, 상한 {MAX_CHARS:,}자). 읽지 않았습니다 -- "
             "질문을 줄여 다시 물어봐 주세요.")
    return {"error": TOO_LONG, "detail": f"입력이 {total:,}자입니다(가장 긴 칸 `{arg}` {sizes[arg]:,}자, 상한 {MAX_CHARS:,}자). "
                                         "판정하지 않았습니다(not read).",
            "suggested_reply": reply, "used": {"argument": arg, "chars": total, "max_chars": MAX_CHARS}}


# 판정이 읽는 칸의 공백 묶음은 한 칸으로 만든다(#658 후속, #696 QA 기존-1). 문장 판정은 낱말 사이 공백을 곳마다 달리 읽는다
# ("\s", "\s?", "\s*", 빈칸 한 칸 리터럴) -- "클러스터  남은 용량 알려줘"(2칸)는 no_match, 한 칸은 클러스터 용량 길이었고,
# "esx08" + 9칸 + "warning 뜬 이유" 는 문서 넘김, 1~5칸은 esx08 을 찾는 길이었다. 판정마다 고치지 않고 문에서 한 꼴로 만든다:
# 공백 묶음은 빈칸 하나, 앞뒤 공백은 뗀다. 전각 공백·NBSP·탭도, 줄바꿈도 빈칸 하나가 된다. 줄바꿈을 남겼더니 같은 꼴이
# 남았다 -- "db-01 에 문제가 있는 것\n같아" 는 no_match, 한 칸은 느려짐 차트였고, 낱말마다 줄을 바꾼 "클러스터\n남은\n용량\n
# 알려줘" 는 고치려던 그 no_match 였다(QA 1회차 3번).
# 알려진 한계: 줄 끝을 문장 끝으로 읽던 판정 둘(suspect._HUNCH, heatmap._ELSE 의 `[^.?!\n]`)은 이제 마침표 없는 줄을 넘어 읽는다 --
# "db-01 메모리 사용률 추이\n원인: 배치 작업 때문\n같습니다" 가 지표 길이 아니라 변화 시점 탐색으로 간다(같은 글을 한 줄로 친 것과
# 같은 답, QA 2회차 B-1). 줄바꿈이 문장 중간의 줄넘김인지 문장 끝인지는 글만으로 가릴 수 없다.
# `name` 은 앞뒤 공백만 뗀다 -- 객체 이름은 적힌 그대로 찾는다(이름 안의 두 칸도 이름이다). 앞뒤 공백은 이름이 아닌데
# 지표 길의 이름 찾기가 떼지 않아 name=" prod-web " 이 not_found 였다(QA 1회차 2번).
# 보이지 않는 U+200B(폭 없는 공백)·U+FEFF 는 지운다 -- 웹·메신저에서 복사한 문장에 섞이고 `\s` 가 아니라 낱말을 갈랐다
# ("VCF 가 CC 인증 …" 옆에 하나 붙으면 안내 대신 no_match, QA 1회차 4번).
# A blank run in an argument the judgement reads becomes one blank (#658 follow-up, #696 QA). The sentence patterns
# read the blanks between words differently from place to place: two blanks in "클러스터  남은 용량 알려줘" gave
# no_match where one gave the cluster capacity route, nine after "esx08" a document hand-over where one to five
# looked esx08 up. Not mended pattern by pattern but made one shape at the door: a run is one space, a newline
# too, the ends are stripped. Keeping the newline kept the defect: "db-01 에 문제가 있는 것\n같아" was no_match where
# one blank gave the slowdown chart (QA round 1). Known limit: the two judgements that took a line end for a sentence end
# (`[^.?!\n]` in suspect._HUNCH and heatmap._ELSE) now read across a line without a full stop, so a pasted note line
# can join the question line -- the answer the same text typed on one line gets (QA round 2, B-1). Whether a newline
# is a wrap inside a sentence or its end cannot be told from the text. `name` only loses the blanks at its ends: an object name is
# looked up as written (two blanks inside are the name), but the metric route did not strip it and name=" prod-web "
# was not_found (QA round 1). The invisible U+200B and U+FEFF are removed: they come with text copied from the web
# or a messenger, are not `\s`, and split a word (one beside "VCF 가 CC 인증 …" gave no_match for the notice).
SQUEEZED_ARGS = ("request", "metric", "kind", "sort")
_BLANKS = re.compile(r"\s+")
_UNSEEN = re.compile("[\u200b\ufeff]")


def squeeze(text):
    """공백 묶음(줄바꿈 포함)을 한 칸으로, 앞뒤 공백은 뗀 글. 문자열이 아니면 그대로.
    Every blank run, a newline too, as one space, the ends stripped; a non-string as it is."""
    if not isinstance(text, str) or not text:
        return text
    return _BLANKS.sub(" ", _UNSEEN.sub("", text)).strip()


# 오류 답이 입력을 되풀이해 답 상한을 넘었다(#658 후속, #696 QA 기존-2): 1,900자 입력에 no_match 5,348자, 3,900자 입력
# 14,000호출 가운데 6,602건이 상한 2,800 초과(가장 큰 것 11,799자) -- no_metric·no_match·not_found 의 detail,
# suggested_reply. 되풀이는 원문 그대로가 아닐 때도 있어(소문자, 이어 붙인 문장) 입력을 찾아 지우지 않고, 상한을 넘은
# 오류 답의 가장 긴 글부터 앞뒤만 남긴다. 성공 답은 건드리지 않는다 -- 그쪽은 길마다 상한에 맞춰 만든다.
# An error answer repeated the input past the response cap (#658 follow-up, #696 QA): 5,348 characters of no_match for
# a 1,900-character input; of 14,000 calls with 3,900 characters 6,602 went over 2,800 (the largest 11,799) -- the
# detail and suggested_reply of no_metric, no_match, not_found. The repeat is not always verbatim (lower-cased, joined
# sentences), so the input is not searched for: in an error answer over the cap the longest text keeps its head and
# tail only. An answer that is not an error is left alone -- each route shapes those to the cap itself.
CLIP_KEEP = (300, 150, 80, 40)


def _texts(node, found):
    """(길이, 담긴 곳, 키) 를 모은다. / Collect (length, holder, key) of every string inside."""
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, value in items:
        if isinstance(value, str):
            found.append((len(value), node, key))
        else:
            _texts(value, found)
    return found


def clip_error(out, cap: int, measure):
    """상한을 넘은 오류 답의 긴 글을 앞뒤만 남긴 답. 넘지 않았거나 오류 답이 아니면 그대로(같은 객체).
    An error answer over the cap with its long texts cut to head and tail; anything else as it is (the same object)."""
    if not (cap and isinstance(out, dict) and out.get("error") and measure(out) > cap):
        return out
    out = copy.deepcopy(out)
    whole = {}                         # (holder, key) -> the text as it came: a second cut is made from it, not from the first cut
    for keep in CLIP_KEEP:
        while measure(out) > cap:
            size, holder, key = max(_texts(out, []), key=lambda t: t[0], default=(0, None, None))
            if size <= 2 * keep + 40:
                break
            text = whole.setdefault((id(holder), key), holder[key])
            holder[key] = f"{text[:keep]} …({len(text):,}자 가운데 {len(text) - 2 * keep:,}자 줄임)… {text[-keep:]}"
        if measure(out) <= cap:
            break
    return out


# float 나 날짜에 담기지 않는 수는 부른 쪽의 문장이지 서버의 결함이 아니고, 계산에 닿는 자리는 다 적을 수 없을 만큼 많다:
# "분 간격" 앞의 400자리 수는 OverflowError "int too large to convert to float", "일 전부터" 앞의 수는 "timestamp out of range
# for platform time_t" 로 ops_get_metric 을 빠져나갔고, MCP 층은 빠져나간 예외의 문구를 답으로 건넨다(#767 O-41, QA Q696-3).
# 찾은 자리는 그 자리에서 고쳤고(tools._parse_time_range, slowdown.answer, netdrop.answer) 이것은 못 찾은 자리 밑의 그물이다.
# OverflowError 만 받는다 -- 다른 예외는 결함이므로 시끄럽게 남는다. 꼴은 _cannot_answer(no_match)와 같다.
# A number too large for a float or a date is the caller's sentence, not a fault of the server, and it reaches
# arithmetic in more places than can be listed: a 400-digit run before "분 간격" left ops_get_metric as OverflowError
# "int too large to convert to float", one before "일 전부터" as "timestamp out of range for platform time_t" -- and the
# MCP layer hands an escaped exception's text to the caller as the answer (#767 O-41, QA Q696-3). The places found are
# mended where they are (tools._parse_time_range, slowdown.answer, netdrop.answer); this is the net under the ones not found. Only
# OverflowError: any other exception is a defect that should stay loud. The shape is _cannot_answer's (no_match), so
# the instructions' suggested_reply rule and the gateway read it as they read every other unread question.
NUMBER_TOO_LARGE = {
    "error": "no_match",
    "detail": "a number in the input is too large to compute with (overflow); the question was not answered.",
    "suggested_reply": "이 서버가 아직 답하는 방법을 모르는 질문입니다(no route). 문장의 숫자가 너무 커서 계산하지 못했습니다 -- "
                       "숫자를 줄여 다시 물어봐 주세요.",
}


# 넘침이 입력의 수 때문인지는 예외만으로는 모른다 -- Operations 가 준 값에서도 넘칠 수 있다. 입력에 원인이 될 만큼 긴 숫자 줄이
# 없는데 "문장의 숫자가 너무 커서 … 숫자를 줄여" 라고 하면 사용자는 없는 숫자를 찾는다(리뷰 R806-4). 아는 만큼만 말한다:
# 긴 숫자 줄이 있으면 위 문장, 없으면 "계산하지 못했다" -- "답하는 방법을 모르는 질문(no route)" 도 아니다, 길은 있었다.
# 16자리: 어느 단위를 곱해도 달력 밖인 길이로 tools._off_calendar 가 쓰는 값과 같다.
# The exception alone does not say the input's number caused the overflow: a value Operations returned can overflow
# too. With no digit run long enough to be the cause, "the number in your sentence is too large, make it smaller" sends
# the user looking for a number that is not there (review R806-4). Only what is known is said: with a long run, the
# sentence above; without, "could not be computed" -- and not "no route" either, the route was found.
# 16 digits: the length tools._off_calendar treats as off the calendar under any unit.
NOT_COMPUTED = {
    "error": "no_match",
    "detail": "a value overflowed while computing the answer (no long number in the input); the question was not answered.",
    "suggested_reply": "이 질문의 값을 계산하다 수가 계산 범위를 넘어 답을 만들지 못했습니다(overflow) -- 값이 없다는 뜻이 아닙니다. "
                       "기간이나 대상을 바꿔 다시 물어봐 주세요.",
}
# 긴 숫자 줄이 있다는 것만으로 문장을 탓하지 않는다(#767 O-50, 리뷰 R806b-4): "VM 1234567890123456 알림 보여줘" 의 숫자 줄은
# 이름이지 계산에 들어간 수가 아닌데, 넘침이 데이터에서 났어도 "문장의 숫자가 너무 커서 … 숫자를 줄여" 라고 했다. 문은 무엇이
# 수로 읽혔는지 모르므로 꼴로 가른다: 수로 쓴 것(바로 뒤에 단위, 또는 바로 앞에 기간·순위 낱말)일 때만 문장의 수다. 낱말로 혼자
# 서 있거나 이름에 붙은 숫자 줄은 이름으로 본다.
# A long digit run alone does not put the blame on the sentence (#767 O-50, review R806b-4): the run in "VM
# 1234567890123456 알림 보여줘" is a name, not a number that was computed with, yet an overflow that came from data
# was answered "the number in your sentence is too large, make it smaller". The door does not know what was read as a
# number, so the shape decides: only a run written as a count (a unit right after it, or a period / rank word right
# before it) is the sentence's number. A run standing alone as a word, or glued into a name, is taken for a name.
_LONG_NUMBER = re.compile(
    r"\d{16,}\s*(?:분|시간|일|주|개월|달|년|초|개|건|대|회|번|위|배|%|퍼센트|min|sec|hour|day|week|month|year|gb|mb|tb|kb|ms)"
    r"|(?:지난|최근|과거|상위|하위|past|last|top|bottom)\s*\d{16,}", re.I)


def long_number(**texts) -> bool:
    """문장으로 읽히는 칸에 넘침의 원인이 될 만큼 긴 **수로 쓴** 숫자 줄이 있는가. / A digit run long enough to overflow and written as a count, in a sentence argument."""
    return any(isinstance(v, str) and _LONG_NUMBER.search(v) for k, v in texts.items() if k in SENTENCE_ARGS)


def guarded(fn=None, *, cap: int = 0):
    """도구 함수의 문자열 인자를 줄이고, 그래도 길면 부르지 않고 답한다. 판정은 이 한 곳뿐이다 -- 서비스(ToolService.query)는
    세 도구(함수 넷)를 거쳐서만 불린다(게이트웨이도 마운트된 도구를 부른다). `cap` 을 주면 그 상한을 넘은 오류 답을 줄인다.
    Fold the tool's string arguments; still too long, answer without calling it. The one place that judges: the
    service is reached only through the three tools, four functions (the gateway calls the mounted tools too). With `cap`, an error
    answer over it is clipped."""
    if fn is None:
        return functools.partial(guarded, cap=cap)

    @functools.wraps(fn)
    async def wrapper(**kwargs):
        kwargs = {k: (squeeze(v) if k in SQUEEZED_ARGS else fold_blank_runs(v)) for k, v in kwargs.items()}
        if isinstance(kwargs.get("name"), str):
            kwargs["name"] = kwargs["name"].strip()
        refused = too_long(**kwargs)
        if refused is not None:
            return refused
        try:
            out = await fn(**kwargs)
        except OverflowError as exc:
            asked = long_number(**kwargs)
            log.warning("overflow while answering (%s); %s", exc,
                        "a long number is in the input" if asked else "no long number in the input", exc_info=True)
            out = copy.deepcopy(NUMBER_TOO_LARGE if asked else NOT_COMPUTED)
        return clip_error(out, cap, wire_len)
    return wrapper
