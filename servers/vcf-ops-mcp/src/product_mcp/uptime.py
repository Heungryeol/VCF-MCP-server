"""업타임 표의 순서·자르기·기준(#956 O-59, 2026-12-09 관리자 — B 리뷰 필요).

"업타임 긴 호스트 3대"·"업타임 30일 넘은 호스트"·"지난 7일 호스트 업타임" 이 조건 없이 이름순 전체 표였다(#970 리뷰). 호스트가 많으면
가장 긴 것이 표 밖으로 잘렸고, 운영자는 "3대"·"30일 넘은" 이 적용된 표로 읽었다(규칙 1: 조용히 틀린 표가 에러보다 나쁘다).
카탈로그 표(_catalog_reply)가 업타임 한 열만 낼 때만 이 모듈을 부른다 -- 문장 경로는 그대로다.
예외 하나(12-19): name 인자 없이 "esx08 업타임" 처럼 이름 하나를 말한 문장은 named() 의 허용 목록에 들 때만 그 호스트·VM 의 카탈로그로 간다.

받는 꼴은 허용 목록이다(docs/KOREAN-PHRASING-CHECKLIST.md):
- 순서: 업타임 낱말 바로 뒤(조사·"가장" 하나 사이)의 긴·오래된 / 짧은, 영어 longest·shortest uptime. 부정("안 긴", "길지 않은")은 순서로
  읽지 않는다.
- 개수: 순서를 말한 문장의 "N대·N개·상위/top N" -- 순서 없이 수만 있으면 자르지 않고 첫 줄에 그렇다고 적는다.
- 기준: "N일 이상·넘은·넘는·넘게·초과·보다 긴" / "N일 미만·이하·안 된·보다 짧은". 그 밖의 비교 낱말은 읽지 않는다.
- 기간: "지난·최근·과거 N일/주/달"·어제·지난주·지난달 -- 업타임은 지금 값이라 쓰지 않고 첫 줄에 그렇다고 적는다.
업타임을 읽지 못한(초로 읽히지 않는) 행은 순서·기준에서 빼지 않고 맨 뒤에 두고 센다 -- "없음" 이 아니라 "모름" 이다.

Uptime table order, cut and threshold (#956 O-59). "업타임 긴 호스트 3대", "업타임 30일 넘은 호스트" and "지난 7일 호스트 업타임"
were the full table in name order with no condition: with many hosts the longest fell off the table, and the operator
read it as the 3 / the over-30-days table. Called only when the catalog table is one uptime column; the routing is
unchanged except named(): one name said with no `name` argument, inside its allow list, goes to that host's or VM's catalog. The shapes taken are an allow list (see above); a row whose uptime is not read is kept at the end and
counted -- unknown, not absent.
"""
from __future__ import annotations

import contextvars
import re
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from . import phrases, scope

DAY = 86400
# 업타임 낱말. "가동 시간" 은 띄어 써도 같고 "가동 기간" 도 같은 말이다(#1179: "esx08 가동 기간" 이 no_match 였다).
# The uptime word, "가동 시간" spaced or not; "가동 기간" says the same (#1179: it was no_match).
# "업 타임" 을 띄어 쓴 꼴은 앞이 한글이 아닐 때만, 어느 꼴이든 뒤가 "아웃" 이 아닐 때만 -- "호스트 작업 타임아웃 보여줘" 의
# "작[업 타임]아웃" 이 업타임으로 읽혀 전체 업타임 표가 나갔다(#1192 QA U-3).
# The spaced form only after a non-Hangul character, and neither form before "아웃": the "업 타임" inside "작업 타임아웃"
# was read as uptime and the whole uptime table answered "호스트 작업 타임아웃 보여줘" (#1192 QA U-3).
_WORD = r"(?:업타임(?!아웃)|(?<![가-힣])업\s타임(?!아웃)|uptime|가동\s?(?:시간|기간|일수))"
# 업타임 낱말 바로 뒤 조사 하나와 "가장/제일" 하나까지만 사이에 둔다(멀리 떨어진 "긴" 은 다른 것의 말일 수 있다).
# Only one particle and one "가장/제일" between the uptime word and the order word: a "긴" further off may be another thing's.
_GAP = r"\s*(?:이|가|은|는|이\s?가장|이\s?제일|가\s?가장|가\s?제일|가장|제일)?\s*"
_LONG = re.compile(_WORD + _GAP + r"(?:긴|길고|오래된|오래\s?된)(?![가-힣])|longest\s+uptime|uptime\s+longest", re.I)
_SHORT = re.compile(_WORD + _GAP + r"(?:짧은|짧고)(?![가-힣])|shortest\s+uptime|uptime\s+shortest", re.I)
# 업타임 낱말에서 떨어져도 순서임이 분명한 말: "긴 순·오래된 순·짧은 순", "가장/제일 긴·짧은" -- "30일 넘은 호스트 중 긴 순 3대" 가
# 순서 없는 것으로 읽혔다(R993 P2-4). / Order said away from the uptime word but plainly: "긴 순", "가장 긴" (R993 P2-4).
_LONG_FAR = re.compile(r"(?<![가-힣])(?:긴|오래된|오래\s?된)\s*순(?![가-힣])|(?:가장|제일)\s*(?:긴|오래된|오래\s?된)(?![가-힣])", re.I)
_SHORT_FAR = re.compile(r"(?<![가-힣])짧은\s*순(?![가-힣])|(?:가장|제일)\s*짧은(?![가-힣])", re.I)
# 부정은 순서로 읽지 않는다 -- "업타임 안 긴"·"길지 않은" 은 긴 쪽이 아니다. 앞뒤 경계를 둔다: "보안 긴급" 의 "안 긴" 은 부정이 아니다(R993 P3-1).
# A negation is no order. Bounded on both sides: "안 긴" inside "보안 긴급" is none (R993 P3-1).
_NEGATED = re.compile(r"(?<![가-힣])(?:안|못)\s*(?:긴|짧은)(?![가-힣])|(?<![가-힣])(?:길|짧)지\s*(?:않은|않는|않|마)", re.I)
# "호스트 2대 중" 의 수는 몇 대 가운데인지(모집단)이지 상위 N 이 아니다(R993 P3-2). / "2대 중" is the population, not top N.
_COUNT = re.compile(r"(?:(?:상위|top)\s*(\d{1,3}))|(?<![\d.])(\d{1,3})\s*(?:대|개|곳)(?![가-힣])(?!\s*(?:중|가운데|에서))", re.I)
# 기준: 수 + 단위(일·주·개월·달·년) + 비교 낱말. 비교 낱말 뒤의 "인·된·한" 과 수 뒤의 "이·가" 를 받는다 -- "30일 이상인"·"30일이 넘은"·
# "초과한" 이 걸러지지 않은 전체 표로 나갔다(R993 P2-1). / Threshold: number + unit + comparison, with "인·된·한" after and
# "이·가" before the comparison -- "30일 이상인", "30일이 넘은", "초과한" went out as the unfiltered table (R993 P2-1).
_UNIT = r"(일|주|개월|달|년)"
_OVER = re.compile(r"(?<![\d.])(\d{1,5})\s*" + _UNIT + r"\s*(?:이|가)?\s*(이상|넘은|넘는|넘게|넘고|넘|초과|보다\s*긴|보다\s*오래)(?:인|된|한)?(?![가-힣])")
_UNDER = re.compile(r"(?<![\d.])(\d{1,5})\s*" + _UNIT + r"\s*(?:이|가)?\s*(미만|이하|안\s?된|안\s?넘은|보다\s*짧은)(?:인|된|한)?(?![가-힣])")
# 붙여 쓴 접미(인·된·한)만 받는다 -- 띄어 쓴 "10일 이상 한 달 미만" 의 "한" 을 먹고 "한 달 미만" 을 버렸다(R993 3회차 P2-1).
# "이상한" 은 비정상이라는 말일 수 있어 기준으로 읽지 않는다(P3-2). / Only a glued suffix; "이상한" may mean abnormal.
_ABNORMAL = re.compile(r"이상한|이상하")
_UNIT_DAYS = {"일": 1, "주": 7, "개월": 30, "달": 30, "년": 365}
# 업타임과 비교 낱말이 다 있는데 위 꼴로 못 읽으면 그렇다고 적는다 -- 조용히 거르지 않은 표가 규칙 1 의 사고다(R993 P2-1).
# Uptime and a comparison word both said but not read above: said so -- a silently unfiltered table is the rule-1 failure.
# 수와 단위가 있어야 기준으로 본다 -- "업타임 이상한 호스트"(비정상)·"수집 안 된" 에 기준 문구가 붙었다(R993 P2-C, 여러 뜻).
# A number and a unit make it a threshold: "업타임 이상한"(abnormal) and "수집 안 된" got the threshold note (R993 P2-C).
_COMPARE = re.compile(r"(?:\d+|한|두|세|네|몇)\s*(?:일|주|개월|달|년|days?|weeks?|months?|years?)\s*(?:이|가)?\s*"
                      r"(?:이상(?![하한])|넘|초과|미만|이하|보다)"
                      r"|(?:over|more\s+than|under|less\s+than|at\s+least)\s+\d+(?:\s*[a-z]+)?", re.I)
_PERIOD = re.compile(r"(?:지난|최근|과거|last|past)\s*\d+\s*(?:일|주|개월|달|시간|days?|weeks?|months?|hours?)(?![가-힣a-z])"
                     r"|어제|지난\s?주|지난\s?달|yesterday|last\s+week|last\s+month", re.I)


def asked(request: str) -> bool:
    """문장이 업타임을 말했는가. / Whether the sentence names uptime."""
    return bool(re.search(_WORD, request or "", re.I))


# 속성 이름의 끝 마디가 업타임 낱말인가 -- 부분 문자열로 보면 "HeartbeatUptimeCheckInterval"(초 단위 간격) 같은 측정값을 일수로
# 적는다(#956 O-59). 앞뒤가 영문자가 아닐 때만 낱말이다("System|Uptime", "OS Uptime").
# Whether the attribute's last segment is the uptime word. As a substring, an interval in seconds such as
# "HeartbeatUptimeCheckInterval" would be written as days (#956 O-59); a word only with no letter either side.
_ATTR_WORD = re.compile(r"(?<![a-z])uptime(?![a-z])", re.I)


def is_attribute(name: str) -> bool:
    """"System|Uptime" 의 끝 마디가 업타임 낱말인가. / Whether the last "|" segment is the uptime word."""
    return bool(_ATTR_WORD.search(str(name or "").split("|")[-1]))


# "esx08 업타임" 처럼 name 인자 없이 이름을 문장에 말한 꼴(#956 O-59): 받는 것은 이름 하나 + 업타임 낱말 + 아래 낱말뿐이다(허용 목록,
# docs/KOREAN-PHRASING-CHECKLIST.md 원칙 1). 남은 낱말이 하나라도 이 밖이면("긴 순", "말고", "0이면 정상이야", 두 번째 이름) main 그대로다 --
# 틀린 대상으로 시작하는 것이 막히는 것보다 나쁘다.
# A name said in the sentence with no `name` argument ("esx08 업타임", #956 O-59): taken only when what is left after the one
# name, the uptime word and a period is these words (an allow list). Any other word keeps main's route.
# Only the kind words the catalog itself reads (`_catalog_kind`): a plural ("esx08 VMs uptime") was taken here but read
# as no kind there, so a conflicting kind passed as unspecified (#1127 Codex P2) -- the plural stays outside, main's route.
# 카탈로그가 읽는 종류 낱말만 -- 복수형은 여기서 받고 카탈로그는 종류 없음으로 읽어 어긋난 종류가 통과했다.
_NAMED_KIND = re.compile(r"가상\s?머신|호스트|(?<![a-z])(?:host|esxi|vm)(?![a-z])", re.I)
_NAMED_KNOWN = frozenset({
    "좀", "현재", "지금", "현재값", "값", "알려줘", "알려", "줘", "주세요", "알려주세요", "보여줘", "보여", "보여주세요", "확인",
    "확인해줘", "조회", "조회해줘", "얼마", "얼마야", "얼마나", "돼", "됐어", "며칠", "며칠이야", "몇", "일", "일이야",
    "what", "is", "the", "show", "of", "current", "for",
    # #1167 Codex·QA 5회차: 이 끝맺음을 몰라 "esx08 호스트 업타임 보여줘요" 의 이름을 읽지 못했고 호스트 전체 표가 나갔다.
    # Endings this list lacked: "esx08 호스트 업타임 보여줘요" lost its name and every host was listed (Codex on #1167).
    "보여줘요", "보여줄래", "알려줘요", "알려줄래", "되나요", "돼요", "확인해", "어때", "어때요", "정보", "정리", "정리해줘",
    "일째", "일째야", "며칠째", "며칠째야"})
_PARTICLES = ("은", "는", "이", "가", "의", "을", "를")


# "업타임 추이": 업타임은 켜진 뒤 흐른 시간이라 추이로 그리지 않는다. 추이 낱말 때문에 지표 추이 경로로 가서 호스트 기본값인 CPU 사용률
# 추이가 답이 됐다(#1179, 158 12-23). 추이 낱말을 뗀 문장으로 지금 값을 답하고 첫 줄에 그 사실을 적는다(관리자 결정 12-23).
# "업타임 추이": uptime is the time since power-on and is not drawn as a trend. The trend word sent the sentence to the metric
# trend route, where the host default answered -- the CPU usage trend (#1179). The sentence is read without the trend word and
# the first line says so (manager decision 12-23).
# 이름 속의 낱말은 떼지 않는다: "trend-vm01 업타임" 이 "-vm01 업타임" 이 되어 이름을 잃었다(#1192 Codex). "트렌드마이크로" 도 낱말이 아니다.
# A word inside a name is not taken off: "trend-vm01 업타임" became "-vm01 업타임" and lost its name (Codex on #1192).
_TREND = re.compile(r"\s*(?:(?:추이|추세)(?:를|을|는|은|도)?|트렌드(?:를|을|는|은|도)?(?![가-힣])"
                    r"|(?<![a-z0-9_.-])trends?(?![a-z0-9_.-]))", re.I)
NO_TREND = "업타임은 추이로 보여 주지 않습니다(uptime is not shown as a trend) -- 지금 값입니다. "


# 업타임과 추이 낱말 사이에 올 수 있는 말: 조사와 기간뿐이다("업타임 지난 7일 추이"). 다른 말이 끼면 그 말의 추이다 -- "업타임 긴 호스트 트래픽 추이"
# 에서도 떼어 네트워크·프로비저닝·부하의 추이가 업타임 표가 됐다(#1192 QA 2회차). 지표 낱말을 하나씩 더하는 대신 붙은 자리를 본다.
# What may stand between the uptime word and the trend word: a particle and a period. With anything else there the trend is that
# thing's: "업타임 긴 호스트 트래픽 추이" lost its network trend to the uptime table (#1192 QA r2). The place is read, not a list of metrics.
_BETWEEN = re.compile(r"\d|[~./:-]|지난|최근|과거|이번|저번|오늘|어제|그제|올해|작년|지난해|일주일|열흘|보름|사흘|나흘|이틀|개월|시간|분기|동안|부터|까지|변화|[한두세네]\s?(?=달|주|시간)"
                      r"|[년월달주일시간별값의이가은는을를도]|(?<![a-z])(?:last|past|this|over|for|the|hours?|days?|weeks?|months?|years?|today|yesterday)(?![a-z])", re.I)
# "부하랑 업타임 추이", "업타임 추이랑 알림": 둘을 물었으니 업타임만의 문장이 아니다. / Two things are asked; the sentence is not uptime's alone.
_JOINED_BEFORE = re.compile(r"[가-힣](?:이?랑|하고|과|와)\s*$|(?<!호스트)(?<!머신)(?<=[가-힣])\s*[,·]\s*$|(?<![가-힣])및\s*$|(?<![a-z])and\s+$", re.I)
_JOINED_AFTER = re.compile(r"\s*(?:이?랑|하고|와|과|및|and(?![a-z]))(?!\s*(?:현재|지금|값))", re.I)
_EN_TREND_OF = re.compile(r"(?<![a-z0-9_.-])trends?\s+(?:of|in|for)\s+(?:the\s+)?(?:(?!and\s)[a-z0-9_.-]+\s+){0,2}$", re.I)
_CHANGE = re.compile(_TREND.pattern + r"|\s*변화(?!\s*(?:추이|추세))", re.I)


_NEAR = 200           # 붙은 자리는 이 안에서만 본다 / how far from the uptime word its joint and its trend word are looked for


def trend_is_uptimes(text: str, words=_CHANGE) -> bool:
    """추이("변화" 도)를 물은 것이 업타임인가: 두 낱말이 붙어 있을 때만. / Whether the trend, or the change, asked is the uptime's: only where the two stand together."""
    text = re.sub(r"\s+", " ", text)
    trends = list(words.finditer(text))         # once: searched from every uptime word, 1,000 of them took 1.5 s of a loaded machine (QA 12-28)
    at = 0
    for m in re.finditer(_WORD, text, re.I):
        before = text[max(0, m.start() - _NEAR):m.start()]
        if _JOINED_BEFORE.search(before):
            continue
        if _EN_TREND_OF.search(before):
            return True
        while at < len(trends) and trends[at].start() < m.end():
            at += 1
        if at == len(trends) or at + 1 < len(trends) or trends[at].start() - m.end() > _NEAR:
            continue                        # "업타임 추이 말고 호스트 부하 추이": 다른 것의 추이도 물었다 / the trend of something else is asked as well
        t = trends[at]
        if not _BETWEEN.sub("", text[m.end():t.start()]).strip() and not _JOINED_AFTER.match(text, t.end()):
            return True
    return False


def without_trend(request: str):
    """업타임에 붙은 추이 낱말을 뗀 문장, 붙은 것이 없으면 None. / The sentence without the trend word said of the uptime, or None."""
    text = request or ""
    if not trend_is_uptimes(text, _TREND):
        return None
    return re.sub(r"\s+", " ", _TREND.sub(" ", text)).strip()


# 업타임 곁에 말한 다른 지표: "업타임 긴 호스트 CPU 추이"·"호스트 CPU 추이랑 업타임" 은 CPU 의 추이를 물었는데, 두 낱말 구절("CPU 사용률")만
# 다른 지표로 봐서 "추이로 보여 주지 않습니다" 와 지금 업타임이 나갔다(#1192 QA U-1). 업타임 낱말과 추이 낱말을 뺀 나머지에 자원·지표
# 낱말이 있으면 그 문장은 그 지표의 것이다. 영어 낱말은 이름 속이 아닐 때만("ks-mem-01", "disk01" 은 이름).
# Another metric said beside uptime: "업타임 긴 호스트 CPU 추이" asks the CPU trend, but only a two-word phrase counted as another
# metric, so the sentence got "not shown as a trend" and the uptime now (#1192 QA U-1). With the uptime and trend words taken
# off, a resource or metric word left makes the sentence that metric's. An English word only outside a name.
_OTHER = re.compile(r"씨피유|메모리|램(?![가-힣])|디스크|네트워크|스왑|스토리지|지연|사용률|사용량|경합|벌룬|패킷|드롭|처리량"
                    r"|(?<![a-z0-9_.-])(?:cpu|gpu|memory|mem|ram|disk|network|net|swap|storage|iops|latency|usage|utilization"
                    r"|contention|balloon|packets?|drops?|throughput|ready|demand)(?![a-z0-9_.-])", re.I)


def answered(reply: str) -> bool:
    """이 답이 업타임을 실었는가: 답의 열 이름("System Uptime")으로 본다. / Whether the reply holds an uptime, by the name its column has."""
    return bool(_ATTR_WORD.search(reply or ""))


# "ESXi-8.0" 은 제품의 버전이지 객체의 이름이 아니다. / A product's version, not the name of an object.
_VERSION = re.compile(r"(?:esxi?|vm|host)[-_]?v?\d{1,2}(?:\.\d+)+(?:[-_]?u\d+[a-z]?)?", re.I)


def is_product_version(name: str) -> bool:
    return bool(_VERSION.fullmatch(name or ""))


def other_metric(request: str) -> bool:
    """업타임·추이 낱말을 뺀 나머지가 다른 지표를 말하는가. / Whether what is left without the uptime and trend words names another metric."""
    rest = _TREND.sub(" ", re.sub(_WORD, " ", request or "", flags=re.I))
    return bool(_OTHER.search(rest))


# 주소로 등록된 호스트("10.10.10.8 호스트 업타임"). 대역("10.10.10.0/24")·범위("10.10.10.8~10")는 한 대가 아니다.
# A host registered by its address; a block or a range is no one host.
_ADDRESS = re.compile(r"(?<![\w.\-/~])\d{1,3}(?:\.\d{1,3}){3}(?![\w/~\-]|\s*[~/]|\.\d)", re.A)


def is_address(name: str) -> bool:
    return bool(_ADDRESS.fullmatch(name or ""))


def is_version(name: str) -> bool:
    """"9.1.1.0": 앞의 세 수가 모두 한 자리면 주소보다 버전이다. 그 이름의 객체가 있으면 부르는 쪽이 그 객체로 답한다.
    A version sooner than an address where the first three numbers are single digits; an object of that very name goes before this."""
    return bool(re.fullmatch(r"\d\.\d\.\d\.\d{1,3}", name or ""))


def named(request: str, more: frozenset = frozenset()) -> str:
    """name 인자 없이 온 "<이름> 업타임" 의 이름(scope.candidates 의 이름처럼 생긴 낱말이 꼭 하나), 허용 목록 밖이면 "".
    The name in "<name> uptime" that came without `name` (exactly one name-like token), or "" outside the allow list."""
    text = request or ""
    strong, loose = scope.candidates(text)
    found = list(dict.fromkeys(strong + loose)) or list(dict.fromkeys(_ADDRESS.findall(text)))
    if not asked(text) or len(found) != 1:
        return ""
    rest = re.sub(r"(?<![A-Za-z0-9_.\-])" + re.escape(found[0]) + r"(?![A-Za-z0-9_.\-])", " ", text, flags=re.I)
    # The uptime word must be said outside the name: "esx08-uptime01 호스트 알려줘" names no uptime (#1127 QA F2).
    if rest == text or not asked(rest):
        return ""
    if is_address(found[0]):
        rest = rest.replace("서버", " ")                             # "서버10.10.10.8 업타임"
    return found[0] if _nothing_more(rest, more) else ""


# "Production 업타임": 숫자도 줄표도 없는 이름은 이름 꼴이 아니라 답이 없었다(#1195 O-66). 업타임과 아는 말뿐인 문장에 낱말이 하나 남을 때만 내주고, 부르는 쪽이 그 이름의 호스트·VM 이 있는지 본다.
# A name with no digit and no hyphen is not name-shaped and had no answer. Given only when it is the one word left beside the uptime and the words known; the caller looks it up.
_PLAIN_NAME = re.compile(r"(?<![A-Za-z0-9_.\-])[A-Za-z]{3,}(?![A-Za-z0-9_.\-])")
_NO_NAME = frozenset({"uptime", "host", "hosts", "vms", "esx", "esxi", "vmware", "vcenter", "vsphere", "nsx", "vsan", "vcf", "operations", "ops", "system", "server", "servers", "cluster", "clusters", "datastore", "datastores", "all", "total", "longest", "shortest"})


def plain_name(request: str) -> str:
    text = request or ""
    if not asked(text) or scope.candidates(text) != ([], []):
        return ""
    left = [w for w in dict.fromkeys(_PLAIN_NAME.findall(re.sub(_WORD, " ", text, flags=re.I))) if w.lower() not in _NO_NAME | _NAMED_KNOWN]
    return left[0] if len(left) == 1 and _nothing_more(re.sub(rf"(?<![A-Za-z]){left[0]}(?![A-Za-z])", " ", text)) else ""


# 이름을 뺀 나머지가 이 말들뿐이거나 다른 지표를 말할 때만 업타임을 물은 것이 아니다: "app-uptime VM 얼마나 켜져 있어?" 는 업타임을 묻는다.
# Only with these words alone left, or another metric said, is no uptime asked for: "how long has the VM been on" asks for it.
_LISTED = re.compile(r"(?:가상|머신|vms?|호스트|hosts?|좀|현재|지금|목록|리스트|정보|상태|조회|확인|(?:조회|확인)?해\s?(?:줘|주세요)|(?:보여|알려)(?:줘요?|주세요)?|줘요?|주세요|show|list|status|info)(?:은|는|을|를|의)?", re.I)


def only_in_a_name(request: str) -> str:
    """업타임 낱말이 이름 속에만 있으면("app-uptime VM 조회") 그 이름, 아니면 "": 물은 것은 업타임이 아니다(#1195 O-68). / The name that alone holds the uptime word, else "": no uptime is asked for."""
    text = request or ""
    held = [t for t in dict.fromkeys(sum(scope.candidates(text), [])) if asked(t)]
    if len(held) != 1 or scope.excluded(text):
        return ""
    rest = re.sub(r"(?<![A-Za-z0-9_.\-])" + re.escape(held[0]) + r"(?![A-Za-z0-9_.\-])", " ", text, flags=re.I)
    return held[0] if not asked(rest) and (other_metric(rest) or all(_LISTED.fullmatch(w) for w in re.findall(r"[^\s?？.!,]+", rest))) else ""


def _nothing_more(rest: str, more: frozenset = frozenset()) -> bool:
    """이름을 뺀 나머지가 업타임·종류·기간 낱말과 아는 말뿐인가. / Whether what is left without the name is the uptime, a kind, a period and the words known."""
    rest = _PERIOD.sub(" ", _NAMED_KIND.sub(" ", re.sub(_WORD, " ", rest, flags=re.I)))
    for token in re.findall(r"[^\s?？.!,]+", rest):
        bare = token[:-1] if len(token) > 1 and token.endswith(_PARTICLES) else token
        if token not in _PARTICLES and not {token.lower(), bare.lower()} & (_NAMED_KNOWN | more):
            return False
    return True


# 업타임 추이를 묻는 문장에 남아도 되는 말. / Words that may stand beside an uptime trend that is asked for.
_BESIDE_TREND = frozenset({"변화", "와", "과", "간", "간의", "동안", "에", "일별", "주별", "월별", "시간별", "전체", "모든", "그래프", "그래프로", "차트", "차트로", "들", "들의", "별", "별로"})
# "이 호스트", "그 VM": 어느 것인지는 앞의 답이 안다. "이" 가 조사로 읽혀 전체 표가 될 말이다. / Which one is known by the answer before; "이" reads as a particle, and all of them would answer.
_POINTED = re.compile(r"(?<![가-힣A-Za-z0-9])(?:이|그|저|해당|위|앞)\s*(?:호스트|서버|장비|가상|vm|esxi?(?![\w-])|host)", re.I)
AS_MAIN: contextvars.ContextVar = contextvars.ContextVar("uptime_trend_as_main", default=False)


def trend_alone(request: str, name: str = "") -> Optional[Tuple[str, str, str]]:
    """(추이 낱말을 뗀 문장, 말한 이름, 쓰지 않는 때), 문장 전체가 업타임의 추이만 물은 것이 확실하지 않으면 None -- 그 문장은 전처럼 답한다.
    "esxi01 업타임 추이 표로"·"esx08 esx09 업타임 추이" 처럼 하나라도 모르는 말이나 두 번째 이름이 있으면, 대상을 버린 호스트 전체 표가 나갔다.
    (the sentence without the trend word, the name said, the time that is not used), or None unless the whole sentence is surely an uptime
    trend alone: anything else is answered as it was. With one word not known, or a second name, the whole table came out for the object asked."""
    text = " ".join((request or "").split())
    if AS_MAIN.get() or not trend_is_uptimes(text) or other_metric(text) or _POINTED.search(text):
        return None
    times, unused = phrases.times(text), ""
    if len(times) > 1:
        return None                         # "어제 대비 오늘", "어제부터 오늘까지" 를 견주거나 잇는 문장 / two times are set against each other
    if times:
        # 표가 스스로 말하는 기간("지난 7일")은 그대로 두고, 그 밖의 때("간밤", "월요일")는 떼어 첫 줄이 말한다. / A period the table remarks on itself
        # stays; any other time is taken off and the first line says so.
        said = text[times[0].start:times[0].end].strip()
        if not _PERIOD.fullmatch(said):
            unused = said + ")" * (said.count("(") - said.count(")"))
            text = text[:times[0].start] + " " + re.sub(r"^\)?(?:에는|에|엔|의)?(?![가-힣])", " ", text[times[0].end:])
    text = _TREND.sub(" ", text)
    said_names = [n for n in dict.fromkeys(sum(scope.candidates(text), [])) if n.lower() != name.lower()] if name else None
    one = named(text, _BESIDE_TREND)
    if said_names or not one and (scope.candidates(text) != ([], []) or _ADDRESS.search(text)) and not name:
        return None
    if not one and not (_nothing_more(re.sub(re.escape(name), " ", text, flags=re.I) if name else text, _BESIDE_TREND) and (name or _NAMED_KIND.search(text))):
        return None
    text = " ".join(w for w in text.split() if w.strip(",.?!") not in _BESIDE_TREND)
    return text, name or one, unused


def shape(request: str, rows: Sequence[Tuple[str, str]],
          seconds: Callable[[str], Optional[float]]) -> Tuple[List[Tuple[str, str]], str, Dict[str, object]]:
    """(rid, name) 행을 문장에 맞게 고르고 줄 세운다 -> (행, 첫 줄에 붙일 말, used 에 적을 것).

    seconds(rid) 는 그 행의 업타임(초) 또는 None(읽지 못함). 조건이 없으면 행은 그대로(이름순)이고 붙일 말은 "".
    (rid, name) rows picked and ordered for the sentence -> (rows, words for the first line, what goes in `used`).
    seconds(rid) is the row's uptime in seconds or None (not read). With no condition the rows stay (name order)."""
    text = request or ""
    rows = list(rows)
    if not asked(text):
        return rows, "", {}
    notes: List[str] = []
    used: Dict[str, object] = {}
    known = [(r, seconds(r[0])) for r in rows]
    unread = [r for r, s in known if s is None]
    over, under = _OVER.search(text), _UNDER.search(text)
    if over and _ABNORMAL.match(text, over.start(3)):
        over = None
    if over or under:
        # 둘 다 있으면("10일 이상 30일 미만") 둘 다 적용한다 -- 하나만 쓰고 다른 하나를 버리면 운영자는 범위 표로 읽는다(R993 P2-B).
        # Both bounds said ("10일 이상 30일 미만"): both apply -- dropping one reads as the range table (R993 P2-B).
        saids = []
        for m, is_over in ((over, True), (under, False)):
            if not m:
                continue
            days = int(m.group(1)) * _UNIT_DAYS[m.group(2)]
            word = re.sub(r"\s+", "", m.group(3))
            if is_over:
                keep = (lambda s, d=days: s >= d * DAY) if word == "이상" else (lambda s, d=days: s > d * DAY)
            else:
                keep = (lambda s, d=days: s <= d * DAY) if word == "이하" else (lambda s, d=days: s < d * DAY)
            known = [(r, s) for r, s in known if s is None or keep(s)]
            saids.append(m.group(0).strip() + (" (1달=30일·1년=365일 기준)" if m.group(2) in ("개월", "달", "년") else ""))
        hit = sum(1 for _, s in known if s is not None)
        said = "' + '".join(saids)
        notes.append(f"업타임 '{said}' 조건에 맞는 것만 {hit}개(uptime filter)")
        used["uptime_filter"] = said
        used["uptime_hits"] = hit
        # 읽은 경계를 지운 나머지에 또 비교가 있으면 그 경계는 적용하지 않았다고 적는다 -- "10일 이상 한 달 미만" 의 "한 달 미만" 이
        # 말없이 버려졌다(R993 3회차 P2-1). / A comparison left after the read bounds are taken out is said not applied.
        rest = text
        for m in (over, under):
            if m:
                rest = rest.replace(m.group(0), " ")
        left = _COMPARE.search(rest)
        if left:
            notes.append(f"'{left.group(0).strip()}' 기준은 읽지 못해 적용하지 않음(threshold not read, not applied)")
    elif _COMPARE.search(text):
        notes.append(f"'{_COMPARE.search(text).group(0)}' 기준은 읽지 못해 거르지 않음(threshold not read, not filtered)")
    negated = _NEGATED.search(text)
    order = None
    if negated:
        notes.append(f"'{negated.group(0)}' 은(는) 순서로 읽지 않음(negation, no order)")
    else:
        def far(rx):
            # "이름 긴 순" 은 이름의 순서다(R993 P3-1). / "이름 긴 순" orders by name length, not uptime.
            m = rx.search(text)
            return bool(m) and not re.search(r"이름\s*(?:이|가)?\s*$", text[:m.start()])
        if _LONG.search(text) or far(_LONG_FAR):
            order = "long"
        elif _SHORT.search(text) or far(_SHORT_FAR):
            order = "short"
    if order:
        read = [(r, s) for r, s in known if s is not None]
        read.sort(key=lambda x: (-x[1] if order == "long" else x[1], str(x[0][1])))
        known = read + [(r, s) for r, s in known if s is None]
        notes.append("업타임 긴 순(longest first)" if order == "long" else "업타임 짧은 순(shortest first)")
        used["uptime_order"] = order
    count = _COUNT.search(text)
    cut_unread = 0
    if count:
        n = int(count.group(1) or count.group(2))
        if order and n > 0:
            read_n = sum(1 for _, s in known if s is not None)
            if n < read_n:
                cut_unread = sum(1 for _, s in known if s is None)
                known = [x for x in known if x[1] is not None][:n]
                notes.append(f"읽은 {read_n}개 중 {n}개(top {n})")
                used["uptime_top"] = n
        elif not order:
            notes.append(f"'{count.group(0).strip()}' 은(는) 긴·짧은 순서를 읽지 못해 자르지 않음(order not read, not cut)")
    period = _PERIOD.search(text)
    if period:
        notes.append(f"업타임은 지금 값이라 '{period.group(0).strip()}' 기간은 쓰지 않음(current value, period not applied)")
    # 거르거나 줄 세웠으면 읽지 못한 행은 맨 뒤로 -- 이름순 자리에 두면 "30일 넘은" 표 맨 위에 n/a 가 왔다. 상위 N 으로 잘랐으면
    # 그 행들은 표에 없지만 순위에서 뺐다고 적는다 -- 모르는 것 가운데 더 긴 것이 있을 수 있다(R993 P2-3).
    # Filtered or ordered: unread rows go last. Cut to top N, they are not in the table but the line says they were left
    # out of the ranking -- a longer one may be among them (R993 P2-3).
    if over or under or order:
        known = [x for x in known if x[1] is not None] + [x for x in known if x[1] is None]
        left_unread = sum(1 for _, s in known if s is None)
        if cut_unread:
            notes.append(f"업타임을 읽지 못한 {cut_unread}개는 순위에서 뺌(not read, unknown)")
            used["uptime_unread_cut"] = cut_unread
        elif left_unread:
            notes.append(f"업타임을 읽지 못한 {left_unread}개는 맨 뒤(not read, unknown)")
            used["uptime_unread"] = left_unread
    return [r for r, _ in known], (" " + ", ".join(notes) + "." if notes else ""), used


# 100년(초) 넘는 업타임은 수집 오류다 -- 일수로 적지 않고 줄 세우지도 않는다(#970 리뷰).
# An uptime past a hundred years (in seconds) is a collection error: neither written as days nor ordered.
LONGEST = 100 * 365 * DAY
