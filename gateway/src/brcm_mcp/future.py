"""A question about records or figures of a period that has not come yet ("다음 주 알림", "내일 로그") is answered with a
polite request to ask again (admin 12-02: "미래에 대한 질문을 받으면 미래에 대한 답변을 할 수 없다고 알리고 다시 질문해
달라고 정중하게 되물어").

Why the gateway: the history tools read a window into the past. Given "다음 주" most of them drop the word and answer
their default window (vMotion counts did, #889/#898; alert history, logs and metric trends could), so last week's numbers
went out as next week's -- rule 1, a quiet wrong answer.

An ALLOW list, not a block list (KOREAN-PHRASING-CHECKLIST principles 1 and 2, review R900-P1): the sentence is asked
again only when, with the future time word, the object names and the particles taken off, every word left is a known
record or asking word ("알림 이력 보여줘", "몇 건", "errors show"). One word outside it -- a forecast ("모자라", "버틸",
"time remaining"), an expiry ("만료되는", "끝나는"), a plan ("보고할", "패치", "점검"), a how-to, a condition, a past
period ("지난", "어제", "지금") -- and the sentence goes to the tool as on main. vmotion.py went the same way (rounds 1-4).

Judged on the tool the hand-over will call (handover.py calls `future_word` with pre_route's target): "내일 vCenter 에러
로그" asked of vcenter_query is a logs question (review R900-P2-2). The ask-again is an answer like any other there: the
flow log and the ledger record it (R900-P2-3). Switch: BRCM_FUTURE_ASK=off.
"""
from __future__ import annotations

import os
import re
from typing import Dict, Optional

# The tools that read a window of past records.
HISTORY_TOOLS = frozenset({"ops_query", "ops_get_metric", "ops_top_n", "logs_query", "logs_incident", "logs_correlate",
                           "ni_query", "avi_query"})

# What may follow a time word: the end, a space or punctuation, or a particle that ends it. "요" only before the end of the
# sentence ("다음 주요?" is next week; "다음 주요 알림" is major alerts -- #898).
_END = r"(?=$|[\s?.!,~？]|(?:에는|에도|에|의|엔|은|는|도|부터|까지|쯤|동안|간)(?=$|[\s?.!,~？])|요(?=$|[?.!,~？]))"
_NUM = r"(?:\d{1,3}|한|두|세|네|일)"
_UNIT = r"(?:분|시간|일|주|주일|달|개월|년)"
_KO_FUTURE = re.compile(
    r"(?<![가-힣])("
    r"(?:다음|오는)\s*주\s*[월화수목금토일]요일" + _END +
    r"|(?:다음|오는)\s*(?:주말|주|달|분기|해|년)" + _END +
    r"|(?:다음|오는)\s*[월화수목금토일]요일" + _END +
    r"|(?:차주|익일|익월|익년|내일|모레|내년|명년|내달)" + _END +
    r"|(?:향후|앞으로)\s*" + _NUM + r"\s*" + _UNIT + _END +
    r"|" + _NUM + r"\s*" + _UNIT + r"\s*(?:후|뒤)" + _END + r")")
_EN_FUTURE = re.compile(
    r"\b(next\s+(?:week|month|quarter|year|weekend|monday|tuesday|wednesday|thursday|friday|saturday|sunday"
    r"|\d{1,3}\s+(?:minutes?|hours?|days?|weeks?|months?|years?))|tomorrow"
    r"|\d{1,3}\s+(?:hours?|days?|weeks?|months?)\s+from\s+now)\b", re.I)

# An object name: what has a separator, or digits and Latin letters together (esx08, ks-mgmt-cl01, 10.0.0.5, tomorrow-vm).
_NAME_LIKE = re.compile(r"[-_./:@]|(?=.*\d)(?=.*[A-Za-z])")
# "ks-sddc9-mgr.rainbow.lab" is one name: split at its dots, "rainbow" and "lab" were words that are not known, and "… 다음 주 주요 이슈" got last week's.
_DOTTED = re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z][A-Za-z0-9_-]*(?:\.[A-Za-z0-9][A-Za-z0-9_-]*)+")
_SPLIT = re.compile(r"[\s,?!.~()\"'`？！]+")
_PARTICLES = ("에서는", "에서", "에는", "에도", "으로", "이랑", "랑", "하고", "까지", "부터",
              "은", "는", "이", "가", "을", "를", "의", "에", "도", "만", "로", "과", "와", "좀", "요")

# What the time word leaves behind ("다음주|에", "다음 주|요?", "3일 후|에").
_TIME_TAILS = frozenset({"에는", "에도", "엔", "은", "쯤", "동안", "간"})

# The words a record question is made of. Anything else sends the sentence to the tool.
_KO_WORDS = frozenset("""
알림 알람 경고 경보 이벤트 이력 기록 로그 에러 오류 장애 문제 이슈 추이 추세 변화 그래프 차트 횟수 건수 개수 몇 건 개 번 수
사용률 사용량 사용 성능 상태 지표 메트릭 수치 값 cpu 메모리 디스크 스토리지 네트워크 트래픽 지연 latency iops 처리량
vmotion 마이그레이션 critical warning info immediate 심각 주의 top 상위 많이 높은 큰 쓰는 사용하는 주요
vm 가상머신 가상 머신 호스트 클러스터 데이터스토어 서비스 vs 풀 pool 노드 패킷 드롭 플로우 흐름 연결 세션 응답 원인 연관
vcenter nsx ops operations logs avi ni vsan esx esxi manager 매니저 edge 엣지 controller 컨트롤러 전체 모든 각 목록 리스트 현황 내역 통계 요약 정리
보여줘 보여 보여주세요 줘 주세요 알려줘 알려 알려주세요 줄래 있어 있나 있나요 있어요 있습니까 어때 얼마 얼마나 조회 확인
뭐야 뭐 무엇 어떤 와 올까 날까 생길까 있을까 나올까 몇개 몇건 몇번 보여줄 알려줄 보여줄래 알려줄래 있니 있는지 개야 건이야
""".split())
_EN_WORDS = frozenset("""
show me the a an list of for in on at what how many much are is there any will be get give tell
alerts alert alarms alarm errors error logs log events event history count number trend trends usage utilization
cpu memory disk storage network traffic latency iops top vms vm hosts host clusters cluster vmotion vmotions
critical warning warnings status health problems problems issues issue failures failure main pool pools virtual service services
""".split())


# Where the Ops ask-again points. Each example must be a sentence Operations answers as runway -- a word of
# capacity.RUNWAY_WORDS in it (test_the_hints_are_runway_sentences); "when will the cluster fill up?" was not, and the
# English reader got a resource list (R904 P2-1), "다음 달 용량 예측" was no_match on 159.
HINT_KO_EXAMPLE = "클러스터 언제 꽉 차?"
HINT_EN_EXAMPLE = "when will the cluster run out of capacity?"
HINT_KO = f"앞으로의 사용량이 궁금하시면 '{HINT_KO_EXAMPLE}' 로 물어보실 수 있습니다."
HINT_EN = f"For what lies ahead, you can ask when a cluster will run out of capacity (e.g. '{HINT_EN_EXAMPLE}')."


def enabled() -> bool:
    return os.getenv("BRCM_FUTURE_ASK", "on").strip().lower() not in ("off", "0", "false", "no")


# Asking endings glued to a known word ("조회해줘", "확인해 주세요", "몇 개야", "있니"): taken off once (R900r2 P2-3).
_ASK_TAILS = ("주세요", "줄래", "인가요", "인가", "이야", "야", "니", "나요")
# "해·해줘" only on the asking verbs: on a record word they make an order ("vMotion해줘", "연결해", "마이그레이션해줘"),
# which the tool answers or refuses for what it is -- "no records for that period" would be the wrong reason (R900r3 P3-1).
_DO_TAILS = ("해주세요", "해줄래", "해줘", "해")
_ASKING_VERBS = frozenset({"조회", "확인", "정리", "요약", "집계"})
_VERB_SPACE = re.compile(r"(조회|확인|정리|요약|집계)\s+(해(?:주세요|줄래|줘)?)(?=$|\s)")
# A count, or a clock time on the future day ("내일 10시 알림", "내일 오후 3시 30분") -- R900r3 P3-3.
_COUNT = re.compile(r"\d{1,4}(?:개|건|대|번|위)?|\d{1,2}시(?:\d{1,2}분)?|\d{1,2}분|오전|오후|아침|저녁|밤|새벽|\d{1,2}:\d{2}")


def _known(token: str) -> bool:
    low = token.lower()
    if low in _KO_WORDS or low in _EN_WORDS or low in _PARTICLES or low in _TIME_TAILS or _COUNT.fullmatch(low):
        return True
    for t in _ASK_TAILS:
        if low.endswith(t) and len(low) > len(t) and _known(low[:-len(t)]):
            return True
    for t in _DO_TAILS:
        if low.endswith(t) and low[:-len(t)] in _ASKING_VERBS:
            return True
    for p in _PARTICLES:
        if low.endswith(p) and len(low) > len(p) and _known(low[:-len(p)]):
            return True
    return False


# Records and what is made of them, whichever tool the model picked: "다음 주 알림 보여줘" and "내일 주요 이슈 정리해줘" asked of vcenter_query were today's
# alerts and last week's logs, with no word of it (12-25). Not "내일 VM 목록": an inventory is of now.
_RECORDS = re.compile(r"알림|알람|경고|경보|이벤트|로그|이슈|문제|장애|에러|오류|이력|(?<![a-z])(?:alerts?|alarms?|errors?|logs?|events?|issues?|problems?)(?![a-z])", re.I)


def asks_records(request: str) -> bool:
    return bool(_RECORDS.search(request or ""))


def mentions_future(request: str) -> bool:
    """A cheap first look: a future time word anywhere (names not yet taken off). False -> future_word is None."""
    return bool(request) and bool(_KO_FUTURE.search(request) or _EN_FUTURE.search(request))


def future_word(tool: str, request: str, name: str = "") -> Optional[str]:
    """The future time word to quote, or None when the sentence goes to the tool (see the module's allow list)."""
    if not enabled() or tool not in HISTORY_TOOLS or not request:
        return None
    # Names first: "tomorrow-vm", "esx-내일01", the `name` argument are objects, not times (R900 P3-1).
    words = [w for w in _SPLIT.split(_DOTTED.sub("esx-name", request)) if w and not _NAME_LIKE.search(w) and (not name or w != name)]
    text = " ".join(words)
    found = [m.group(1) for m in _KO_FUTURE.finditer(text)] + [m.group(1) for m in _EN_FUTURE.finditer(text)]
    if not found:
        return None
    rest = _EN_FUTURE.sub(" ", _KO_FUTURE.sub(" ", text))
    rest = _VERB_SPACE.sub(r"\1\2", rest)      # "확인 해줘" is "확인해줘" (form 2)
    if not all(_known(w) for w in _SPLIT.split(rest) if w):
        return None
    return re.sub(r"\s+", " ", found[0]).strip()


def reply(word: str, tool: str, english: bool) -> str:
    """The polite ask-again. Operations' forecasts are pointed to, as Operations answers them."""
    if english:
        text = (f"Sorry -- '{word}' is a period that has not come yet, so there are no records or figures for it to "
                "show. Could you ask again with a past period, such as 'last 7 days', 'yesterday' or 'last week'?")
        if tool.startswith("ops_"):
            text += " " + HINT_EN
        return text
    text = (f"죄송합니다. '{word}'처럼 아직 오지 않은 기간은 기록이나 수치가 없어 답해 드릴 수 없습니다. "
            "지난 기간으로 바꿔 다시 질문해 주시겠어요? 예: '지난 7일', '어제', '지난주'")
    if tool.startswith("ops_"):
        text += "\n" + HINT_KO
    return text


def answer(word: str, tool: str, english: bool) -> Dict[str, object]:
    """The ask-again as a product-shaped payload, so plain.py, the flow log and the ledger treat it as an answer."""
    return {"ok": True, "reply": reply(word, tool, english), "used": {"source": "gateway future period", "word": word}}
