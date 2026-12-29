"""순위 도구(ops_top_n)로 온 목록 질문 -- 159 12-23: ops_top_n(kind="HostSystem", metric="reboot", request="월요일부터 금요일까지
재부팅할 호스트 목록") 이 no_metric 으로 끝나 모델이 "couldn't find a metric" 이라고 영어로 답했다. 순위를 묻지 않은 문장에는
ops_query 가 그 문장에 내는 답을 준다. 순위 문장의 모르는 지표("스왑 상위 5개")는 no_metric 그대로다: 다른 지표로 답하지 않는 것이 먼저다.
A list question sent to the ranking tool. It ended in no_metric and the model said so in English; a sentence that asks for no
ranking gets what ops_query answers to it. An unknown metric in a ranking sentence keeps no_metric: no other metric first.
"""
import re
from typing import Any, Dict, Optional

from . import paging, scope
from .tools import METRICS_READ, wire_len

_LIST = re.compile(r"목록|리스트|명단|(?<![a-z])lists?(?![a-z])", re.I)
# 순위·정도·개수·문턱을 말하는 낱말이 하나라도 있으면 지표가 있어야 답할 수 있는 문장이다. / Any of these needs a metric to be answered.
_BY_VALUE = re.compile(
    r"많|높|낮|적은|적게|큰|크게|작은|느린|빠른|심한|심하|바쁜|상위|하위|가장|제일|최고|최대|최악|최저|최소|순(?![가-힣])|순으로|순서|순위|랭킹|톱(?![가-힣])"
    r"|늘어|줄어|증가|감소|급증|급감|이상|이하|초과|미만|\d+\s*(?:개(?!월)|대(?!역)|%|퍼센트)"
    r"|(?<![a-z])(?:top|bottom|most|least|worst|best|busiest|heaviest|largest|biggest|smallest|slowest|fastest|high(?:est)?|low(?:est)?|rank\w*|sort\w*"
    r"|more|less|over|under|above|below|by)(?![a-z])", re.I)
# 조건이 아닌 말: 종류·목록·묻는 말과 조사. 이름을 빼고 이것만 남으면("호스트 목록", "esx08 에 있는 VM 목록") 거를 조건이 없는 문장이다.
# What is no condition: kind, list and asking words, particles. A sentence of these and a name has nothing to filter by.
_NO_CONDITION = re.compile(
    r"가상\s*머신|데이터\s*스토어|호스트|서버|클러스터|(?<![a-z])(?:vms?|virtual\s*machines?|esxi?|hosts?|servers?|datastores?|clusters?|all|the|an?|show|give|get|me|us|our|please|lists?|names?|of)(?![a-z])"
    r"|등록된|(?<![가-힣])환경|(?<![가-힣])이름|목록|리스트|명단|모든|모두|전체|현재|지금|우리|보여\s*(?:줘요?|주세요|줄래)|알려\s*(?:줘요?|주세요|줄래)|조회(?:해\s*(?:줘요?|주세요))?|뽑아\s*줘|출력"
    r"|에\s*있는|에\s*속한|안의|들(?=[\s은는이가을를의]|$)|(?<=\s)(?:은|는|이|가|을|를|의|좀)(?=\s|$)|[\s?.!,~]", re.I)


def asks_list(request: str) -> bool:
    """The sentence asks for a list, and by no value."""
    return bool(_LIST.search(request or "")) and not _BY_VALUE.search(request or "")


def has_condition(service: Any, request: str) -> bool:
    """Anything in the sentence besides the kind, the asking and an object's name ("재부팅할", "스왑 쓰는")."""
    rest = service._without_names(request or "", service._alert_name_tokens(request or ""))
    return bool(re.search(r"[A-Za-z0-9가-힣]{2,}", " ".join(_NO_CONDITION.sub(" ", rest).split())))


def _is_every_object(used: Dict[str, Any]) -> bool:
    """The answer is the resource collection itself, read by its kind and at most a name: both list paths (_kind_list_answer
    and the raw one) name that operation."""
    return str(used.get("path") or "").rstrip("/").endswith("/resources") and str(used.get("method") or "").upper() == "GET"


async def answer(service: Any, request: str, metric: str) -> Optional[Dict[str, Any]]:
    """What ops_query says to the sentence, or None when that would be a metric's table: the metric asked for is one this
    server does not know, so any it read is another (the kind's default, or the catalog's nearest: "CPU 재부팅할 VM 목록" gets a
    table of CPU MHz), unless it is the catalog's item for the metric the sentence names."""
    if not asks_list(request):
        return None
    out = await service.query(request=request)
    used = out.get("used") if isinstance(out, dict) else None
    used = used if isinstance(used, dict) else {}
    # 카탈로그는 이제 물은 지표의 항목만 낸다(스왑·경합 …, #1188): "스왑 쓰는 VM 목록" 의 Swap Used 는 다른 지표가 아니다.
    # The catalogue now gives only the item of the metric asked (#1188): Swap Used is no other metric for "스왑 쓰는 VM 목록".
    asked = bool(used.get("attributes")) and service._other_metric_said(request.lower()) is not None
    if not isinstance(out, dict) or METRICS_READ.get() or (used.get("attributes") and not asked) or used.get("statKey"):
        paging.clear()
        return None
    # "ks-prod 로 시작하는" 은 거른 조건이다(used.name_filter): 그 밖의 조건이 있을 때만. / A name condition it applied is not one left out.
    left = scope.without_name_filter(request) if used.get("name_filter") else request
    if not (isinstance(out.get("reply"), str) and _is_every_object(used) and has_condition(service, left)):
        return out
    # 거르지 않은 목록은 "재부팅할" 을 보지 않았다 -- 그 말 없이 내면 전체 호스트가 재부팅할 호스트로 읽힌다(규칙 1).
    # A list of every object did not look at "재부팅할": without a word each host would read as one to reboot (rule 1).
    word = " ".join((metric or "").split())[:40]
    note = (f" '{word}' 조건으로 거른 목록이 아닙니다(not filtered by it)." if word else " 질문의 조건으로 거른 목록이 아닙니다(not filtered).")
    cap = service.config.max_response_chars

    def told(o: Dict[str, Any]) -> Dict[str, Any]:
        first, sep, rest = o["reply"].partition("\n")
        return dict(o, reply=first + note + sep + rest)
    if wire_len(told(out)) > cap:
        # 행이 상한을 다 쓴 답: 이 말의 자리를 빼고 다시 그린다(행이 줄고 "N개 중 k개" 도 맞는다).
        # The rows used the cap up: drawn again with this sentence's room taken off, so rows go and the counts agree.
        smaller = await service.query(request=request, budget=cap - (wire_len(told(out)) - wire_len(out)))
        out = smaller if isinstance(smaller, dict) and isinstance(smaller.get("reply"), str) else out
    paging.also_say(note)
    return told(out)
