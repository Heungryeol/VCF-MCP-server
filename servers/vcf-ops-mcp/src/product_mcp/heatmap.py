""""db-01 CPU 히트맵" -- 요일 × 시 표로 그린 사용률 히트맵 (관리자, 이슈 #98, 2026-10-29).
"db-01 CPU heatmap" -- a usage heatmap drawn as a weekday x hour table (admin, issue #98).

Open WebUI 가 그리는 것은 mermaid 와 markdown 표뿐이고 mermaid 에는 히트맵이 없다. 그래서 24행(시) × 7열(요일)
표에 칸마다 색 이모지 + 값("⚠️86")을 둔다 -- 모델이 셀 안의 이모지를 그대로 찍는 것은 표 꾸밈(🔴🟡)에서 확인했다.
색은 표 꾸밈과 같은 절대 기준이라 다른 답과 일관된다. 지표당 한 답(상한 2,800 안, 약 1,500자); CPU 와
메모리는 칩으로 잇는다. 데이터는 slowdown._series 의 1시간 롤업, 기간은 1주·2주(기본, 칸당 2표본)·한 달(4주) 셋.
Open WebUI draws only mermaid and markdown tables, and mermaid has no heatmap, so this is a 24-row (hour) x
7-column (weekday) table with a colour emoji plus the value in each cell. Colours use the same absolute
thresholds as the table decoration, so they read like every other answer. One metric per answer (about 1,500
chars under the 2,800 cap); CPU and memory are linked by chips. Hourly roll-up from slowdown._series; the period
is one of three: one week, two weeks (default, two samples per cell) or one month (four weeks).
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from . import baseline as B
from . import slowdown, timeofday, weekspan
from .timeofday import KST
from .trend import CAPTION_MARK

METRICS: Dict[str, Tuple[str, str]] = {          # word -> (statKey, label)
    "cpu": ("cpu|usage_average", "CPU 사용률"),
    "mem": ("mem|usage_average", "메모리 사용률"),
}
# 그 키가 없는 종류에서 대신 읽는 이름. 클러스터(ClusterComputeResource)에는 cpu|usage_average 가 아예 없고
# cpu|capacity_usagepct_average 만 있다(9.1.1, tools._STAT_KEYS 의 기록) -- "ks-mgmt-cl01 CPU 히트맵" 이 no_data 였다
# (159, #639; 같은 클러스터의 메모리 히트맵과 호스트 CPU 히트맵은 그려졌다). 두 이름은 같은 한 번의 호출에 함께 묻고, 먼저 읽는
# 이름은 종류가 정한다(12-09 O-33): 호스트·클러스터는 Capacity Usage, VM 은 표의 이름 -- answer() 의 `first`. 호스트에서 두 값이
# 같다고 적었던 것은 틀렸다: 158 의 esx09 는 DEP 33%, Capacity Usage 66% 였다.
# The name read instead where a kind lacks the key. A cluster has no cpu|usage_average at all, only
# cpu|capacity_usagepct_average (9.1.1; see tools._STAT_KEYS) -- "ks-mgmt-cl01 CPU 히트맵" answered no_data on 159
# (#639) while the same cluster's memory heatmap and a host's CPU heatmap drew. Both names go in the one stats call
# and the kind picks the one read first (O-33, 12-09): Capacity Usage for hosts and clusters, the table's key for
# VMs -- `first` in answer(). The old note that the two agree on hosts was wrong: esx09 on 158 read DEP 33%, Capacity
# Usage 66%.
FALLBACK_KEYS: Dict[str, Tuple[str, ...]] = {"cpu|usage_average": ("cpu|capacity_usagepct_average",)}
_ASK = re.compile(r"히트\s*맵|heat\s*map|요일별\s*시간대|시간대별\s*요일", re.I)
# 영문 낱말의 경계는 ASCII 로 본다 -- 파이썬의 \b 는 한글도 낱말 글자로 쳐 붙여 쓴 "ks-mgmt-cl01 CPU히트맵" 의 CPU 를 못 읽고
# metric_unknown 으로 되물었다(#658 O-34, QA R693-4).
# Word edges for the English words are ASCII: Python's \b counts Hangul as a word character, so "CPU" in the run-together
# "ks-mgmt-cl01 CPU히트맵" was not read and the answer asked which metric (#658 O-34, QA R693-4).
# 붙여 쓴 영문 낱말은 허용 목록으로만 읽는다(리뷰 R806-1): 바로 뒤가 히트맵 낱말이거나 사용률 낱말, 또는 이 히트맵이 그리지 않는다고
# 되묻는 지표 낱말(_NOT_DRAWN 의 한글 낱말 -- 그래야 "CPU레디 히트맵" 이 metric_not_offered 로 간다)일 때뿐이다. 뒤에 오는 한글을
# 모두 받았더니 "esx08 CPU온도 히트맵"·"CPU전력"·"CPU클럭"·"CPU지연"·"CPU코어" 가 묻지 않은 CPU **사용률** 히트맵으로 나갔다 -- main 은
# 어떤 지표인지 되물었다. 목록 밖의 붙여 쓴 꼴은 main 그대로(\b 와 같은 판정)다.
# A run-together English word is read by an allow list only (review R806-1): what follows at once is the heatmap word, a
# usage word, or a metric word this heatmap asks back about (the Hangul words of _NOT_DRAWN, so "CPU레디 히트맵" still
# answers metric_not_offered). With any Hangul accepted, "esx08 CPU온도 히트맵", "CPU전력", "CPU클럭", "CPU지연" and
# "CPU코어" went out as the CPU *usage* heatmap nobody asked for, where main asked which metric. Any other glued form
# is main's (the same call \b made).
_GLUED_ON = r"(?:(?!\w)|(?=히트\s*맵|heat\s*map|사용률|사용량|usage|utili[sz]ation|레디|경합|코스톱|수요(?!일)|스왑|벌룬|소비량|대기\s?시간))"
_MEM = re.compile(r"메모리|memory|(?<![a-z0-9_])(?:mem|ram)" + _GLUED_ON, re.I)
_CPU = re.compile(r"(?<![a-z0-9_])cpu" + _GLUED_ON + r"|프로세서", re.I)
# 이름 끝 숫자에 붙여 쓴 지표 낱말("ks-mgmt-cl01CPU히트맵", "esx08 메모리히트맵" 은 위가 읽는다): 대상이 "ks-mgmt-cl01CPU" 가 되어
# 없는 이름으로 되물었다(QA R693-4). 바로 뒤가 히트맵 낱말일 때만 띄운다 -- "app2cpu-01 히트맵" 같은 이름은 그대로다.
# A metric word run onto a name that ends in a digit: the target became "ks-mgmt-cl01CPU", a name nobody has. Split only
# when the heatmap word follows at once, so a name such as "app2cpu-01 히트맵" stays whole.
_GLUED = re.compile(r"(?<=\d)(cpu|메모리|memory)(?=\s*(?:히트\s*맵|heat\s*map))", re.I)


def unglue(request: str) -> str:
    """이름 끝 숫자에 붙은 지표 낱말을 띄운 문장. / The sentence with a metric word run onto a name's digits set apart."""
    return _GLUED.sub(lambda m: " " + m.group(1) + " ", request or "")
# 기간 "N주": 숫자가 이름의 끝이 아니고("esx08", "db-01"), "주" 가 다른 낱말의 첫 글자가 아닐 때만("주말", "주기", "주요", "주의").
# "esx08 주말 CPU 히트맵" 이 "지난 8주", "db-01 주말 …" 이 "지난 1주" 로 답했다 -- 기간을 말한 적이 없는데 말없이 바뀌었다(#599).
# 다만 "주말" 뒤가 "고" 면 붙여 쓴 "2주 말고" 다: "2주말고" 가 주말로 읽혀 기간이 사라지고 말없이 2주였다(독립 재QA 611-R6-5).
# "N weeks": the number is not the tail of a name ("esx08", "db-01") and "주" does not start another word ("주말" weekend,
# "주기", "주요", "주의"). "esx08 주말 CPU 히트맵" answered "last 8 weeks" and "db-01 주말 …" "last 1 week" -- a period
# nobody asked for, silently (#599). But "주말" followed by "고" is "2주 말고" written without the space: read as a
# weekend it lost the period and silently drew the default (re-QA 611-R6-5).
DAYS = ["월", "화", "수", "목", "금", "토", "일"]
# 기간은 세 가지뿐이다: 1주, 2주(기본), 한 달(4주) -- 관리자 결정 2026-11-13. 그 전에는 1~8주를 받았고, 읽지 못한 기간 말
# ("지난달", "3일 전")을 정규식 목록으로 찾아 되물었는데 그 목록이 두 번의 QA 에서 두 번 다 멀쩡한 문장을 거절했다
# ("24시간 전체" 의 "전", "7일간 요일별" 의 "간" -- 히트맵에서는 시간·일·요일이 축을 가리키는 말이기도 하다, #611).
# 그래서 반대로 한다: 세 가지로 읽히는 말만 읽고, 나머지는 기본 2주로 그리되 **모든 답이 세 가지를 칩과 머리줄로 안내한다**.
# 되묻는 것은 세 가지가 아닌 기간을 숫자로 분명히 말했을 때뿐이다("3주", "지난 5일", "6개월").
# Three periods only: one week, two weeks (default), one month (four weeks) -- admin decision 2026-11-13. It took 1-8
# weeks before and asked back on a regex list of period words it could not read; that list refused good sentences in
# two QA rounds running ("전" in "24시간 전체", "간" in "7일간 요일별": hours, days and weekdays also name this
# picture's axes, #611). So the other way round: read only what maps onto the three, draw the default otherwise, and
# say the three choices in every answer. It asks back only when another period is stated as a plain number.
CHOICES = (1, 2, 4)
DEFAULT_WEEKS, MAX_WEEKS = 2, 4
CHOICE_WORDS = {1: "1주", 2: "2주", 4: "한 달"}
GUIDE = "기간 선택: 1주·2주·한 달."
# 달력 주로 그린 답의 첫 줄·읽는 법이 말하는 기간. / The period as the head and the caption say it when a calendar week is drawn.
WEEK_WORDS = {weekspan.LAST: "지난주 월~일", weekspan.THIS: "이번 주 월요일부터", weekspan.BOTH: "지난주 월요일부터",
              weekspan.SINCE: "지난주 월요일부터"}
# 낱말 속 글자를 기간으로 읽지 않는다: "제한 달성"·"권한 주체" 의 "한 달"·"한 주", "일주일에 한 번"(주기), "3주차"(몇째 주),
# "6개월 된 VM"(나이), "지난 13일 장애 이후"(날짜) -- 독립 재QA 611-R3-4·R3-5.
# Not a period: "한 달"/"한 주" inside another word, "일주일에 한 번" (a frequency), "3주차" (the third week),
# "6개월 된" (an age), "지난 13일 장애 이후" (a date) -- re-QA 611-R3-4, R3-5.
_NUM = r"(?<![A-Za-z0-9_.\-~])"
_NOT_WEEK = r"(?!말(?!고)|[기요의차])"           # what may not follow "주"
_WEEKS = re.compile(_NUM + r"(\d{1,9})\s*(?:주" + _NOT_WEEK + r"|weeks?\b)", re.I)
_WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "두": 2, "세": 3, "석": 3, "네": 4, "넉": 4}
_WORD_WEEKS = re.compile(r"\b(one|two|three|four|five|six|seven|eight)\s+weeks?\b|(?<![가-힣])(두|세|석|네|넉)\s*주" + _NOT_WEEK, re.I)
_ODD_WEEKS = re.compile(r"(?<!\d)\d{1,9}\s*[-~]\s*\d{1,9}\s*주" + _NOT_WEEK + r"|(?<!\d)\d{1,9}\.\d{1,9}\s*주" + _NOT_WEEK)
_ONE_WEEK = re.compile(r"일주일(?!에)|(?<![가-힣])한\s*주(?!말(?!고)|[기요의일차])|지난\s*주(?!말(?!고)|[기요의])|저번\s*주(?!말(?!고)|[기요의])"
                       r"|\b(?:a|last|past)\s+week\b", re.I)
_TWO_WEEKS = re.compile(r"보름|\bfortnight\b", re.I)
_MONTH = re.compile(r"(?<![가-힣])한\s*달(?![성러력])|지난\s*달|저번\s*달|전월|" + _NUM + r"1\s*(?:개월(?!\s*된)|달(?![러력성]))"
                    r"|\b(?:a|one|1|last|past)\s+month\b", re.I)
# 일수는 기간을 말하는 낱말이 앞에 있을 때만 읽는다 -- 맨 "7일"·"24시간" 은 축을 말한 것일 수 있다.
# A number of days is read only after a period word: a bare "7일" or "24시간" may name the axes.
_SAID_DAYS = re.compile(r"(?:지난|최근|과거|저번|last|past)\s*(\d{1,9})\s*(?:일(?![주요])(?!\s*(?:에|장애|이후|부터))|days?\b)", re.I)
_SAID_MONTHS = re.compile(_NUM + r"(\d{1,9})\s*(?:개월(?!\s*된)|달(?![러력성])|months?\b)"
                          r"|\b(two|three|four|five|six)\s+months?\b|(?<![가-힣])(두|세|석|네|넉)\s*달(?![러력성])", re.I)
_DAYS_AS_WEEKS = {7: 1, 14: 2, 28: 4, 30: 4, 31: 4}
# "2주 말고 한 달로", "4 weeks instead of 2 weeks": 어느 쪽을 고른 것인지 읽지 않는다 -- 읽으려던 두 회차에서 영어 어순
# ("A instead of B" 는 A)과 "1주일 말고"·"2주치 말고" 를 틀렸다(독립 재QA 611-R4-1·R4-2). 그래서 그 낱말을 빼고 세 기간 중
# 하나만 말해 달라고 되묻는다(관리자 결정 2026-11-14). 되묻는 것은 그 낱말이 기간을 물리칠 때뿐이다(`_turned_down`):
#  (가) 서로 다른 기간이 둘 이상이고 그 낱말이 있다. 같은 기간을 두 번 말한 것("한 달(4주)", "지난 7일 1주")은 하나다 --
#       둘로 세었더니 "한 달(4주) 요약하지 말고 표로" 가 되묻기였다(611-R6-4).
#  (나) 기간이 하나이고 그 낱말이 그 기간을 물리친다:
#       ① 낱말이 기간 말 뒤에 있고 사이에 조사·겹조사, 기간 말의 꼬리, 그 기간을 가리키는 말(거·것·그건·기준·단위·정도),
#          따옴표·괄호뿐. 조사 하나만 받던 때 "2주로는 말고"·"2주 거 말고"·'"2주" 말고' 등 34문이 그 기간으로 그려졌다
#          (611-R6-1 -- "한 달로는 말고" 가 한 달). "히트맵"·"표" 와 쉼표·마침표·줄표가 낀 것은 그 낱말로 문장이 끝나거나 ②일
#          때만: "1주 표 말고 html 로"·"한 달, 대신 html 로" 는 형식을 말한 것이다. 사이에 다른 말이 있어도 낱말 바로 앞이
#          지시어(그건·그거)이고 문장이 거기서 끝나면 그 기간을 가리킨 것이다("한 달은 너무 길어 그건 말고").
#       ② 낱말 뒤 가까이에 "다른 기간·다른 걸·something else/longer" 가 있다("1주 표는 말고 다른 기간").
#       ③ 영어는 낱말이 앞에 온다: "instead of 2 weeks", "rather than a month", "not a month"(611-R6-2·R6-3). "not" 은
#          여기서만 본다(관리자 11-14 08:00 "not 이 기간 바로 앞일 때만") -- 일반 낱말로 두면 "do not summarize" 를
#          되묻는다(611-R5-2). 그래서 "2 weeks is not what I want" 는 2주로 그린다.
#       ④ "~지 말고"(요약하지 말고, 줄이지 말고)는 동사 부정이라 (나)에서 보지 않는다("까지 말고" 는 조사다).
# 그 밖 -- 낱말이 기간 말 앞에서 다른 것을 물리치거나("그래프 말고 히트맵 1주", "주말 빼고 2주", "기본 말고 한 달") 사이에
# 다른 대상이 낀 것("2주 메모리 말고 CPU", "한 달 html 대신 표로") -- 은 고를 것이 없으니 말한 기간으로 그린다: 같이 있기만
# 해도 되물었더니 그런 25문장이 전부 되묻기였다(611-R5-1).
# Which side a "not X but Y" sentence picks is not guessed: two rounds of guessing got English word order and
# "1주일 말고" wrong (re-QA 611-R4-1, R4-2), so the sentence is asked again without that word (admin 2026-11-14) --
# but only where the word turns a period down (`_turned_down`):
#  (a) two or more DIFFERENT periods and a turning word. One period said twice ("한 달(4주)", "지난 7일 1주") is one:
#      counted as two, "한 달(4주) 요약하지 말고 표로" was asked back (611-R6-4).
#  (b) one period, and the word turns that period down:
#      1. the word is behind the period with nothing between but particles (stacked ones too), the period's own tail,
#         a word that points at the period (거, 것, 그건, 기준, 단위, 정도), quotes and brackets. Taking one particle only
#         drew the very period being turned down in 34 sentences -- "2주로는 말고", "2주 거 말고", '"2주" 말고'
#         (611-R6-1). "히트맵"/"표" and a comma, full stop or dash in between count only when the sentence ends at
#         the word or case 2 holds: "1주 표 말고 html 로" and "한 달, 대신 html 로" are about the format. Other words
#         in between are fine when a pointer (그건, 그거) sits right before the word and the sentence ends there.
#      2. "다른 기간", "다른 걸", "something else/longer" follows the word closely.
#      3. English puts the word first: "instead of 2 weeks", "rather than a month", "not a month" (611-R6-2, R6-3).
#         "not" is looked at here only (admin 11-14 08:00: only right before a period) -- as a general turning word
#         it asked back on "do not summarize" (611-R5-2). So "2 weeks is not what I want" draws two weeks.
#      4. "~지 말고" (요약하지 말고) negates a verb and is never case (b); "까지 말고" is a particle, not that.
# Anything else -- the word in front of the period turning something else down ("그래프 말고 히트맵 1주", "주말 빼고
# 2주"), or another thing between ("2주 메모리 말고 CPU") -- leaves nothing to choose and draws the period said:
# asking whenever the word and a period merely shared a sentence refused 25 of 25 such sentences (611-R5-1).
_TURN_DOWN = re.compile(r"말고|대신|아니라|아니고|아닌|빼고|\binstead\b|\brather\s+than\b", re.I)
_PARTICLE = r"(?:으로|로|은|는|이나|이|가|을|를|도|만|까지|랑|요|의)"
_TAIL = r"(?:일|치|간|동안|짜리|분)"                    # "1주일", "2주치", "2주간", "한 달 동안", "2주짜리", "2주분"
_POINTER = r"(?:그거|그건|그것|그런\s*[건거것]|거|것|건|기준|단위|정도)"
_QUOTE = r"[\"'“”‘’`()\[\]「」『』]"
# One character, not a run: the outer "(...)*" already repeats it, and a "+" inside a "*" backtracks
# exponentially on a row of dots ("2주.......................... 그래프 말고" took 15.8 s -- review R611-1).
_LOOSE = r"(?:히트\s*맵|표|[,.…·—–\-])"
_BEHIND = re.compile(r"\s*(?:(?:" + "|".join((_TAIL, _PARTICLE, _POINTER, _QUOTE)) + r")\s*)*")
_BEHIND_LOOSE = re.compile(r"\s*(?:(?:" + "|".join((_TAIL, _PARTICLE, _POINTER, _QUOTE, _LOOSE)) + r")\s*)*")
# 30 chars: a pointer further away than one short clause is no longer about this period.
_POINTS_BACK = re.compile(r".{0,30}?(?<![가-힣])(?:그거|그건|그것|그런\s*[건거것])\s*" + _PARTICLE + r"*\s*", re.S)
_ENDS = re.compile(r"(?:에|" + _PARTICLE + r")*[\s.?!~…]*$")
_ELSE = re.compile(r"[^.?!\n]{0,12}?(?:다른\s*(?:기간|걸|거|것|건)"
                   r"|\b(?:something\s+(?:else|longer|shorter)|(?:an)?other\s+period)\b)", re.I)
_VERB_NOT = re.compile(r"(?<!까)지\s*$")
_BEFORE = re.compile(r"\b(instead)\s+of\s+|\b(rather\s+than)\s+|\b(not)\s+", re.I)
_ARTICLE = re.compile(r"(?:(?:a|the|last|past)\s+)*", re.I)
TURNED = "turned"       # the marker period_of returns for such a sentence
SEVERAL = "several"     # ... and for a sentence naming two of the three
UNTIL = "until"         # ... and for a week whose end cannot be read ("지난주부터 수요일까지")


def _mentions(text: str) -> List[Tuple[int, int, Optional[int], str]]:
    """문장에 든 기간 말 전부: (시작, 끝, 주 수 또는 None=셋이 아닌 기간, 쓴 말). 겹치는 것은 앞의 것만.
    Every period phrase in the sentence: (start, end, weeks or None when it is not one of the three, as written)."""
    found: List[Tuple[int, int, Optional[int], str]] = []

    def add(m, weeks):
        if not any(s < m.end() and m.start() < e for s, e, _w, _t in found):
            found.append((m.start(), m.end(), weeks if weeks in CHOICES else None, m.group(0).strip()))
    for m in _ODD_WEEKS.finditer(text):
        add(m, None)
    for m in _WEEKS.finditer(text):
        add(m, int(m.group(1)))
    for m in _WORD_WEEKS.finditer(text):
        add(m, _WORD_NUM[(m.group(1) or m.group(2)).lower()])
    for rx, weeks in ((_ONE_WEEK, 1), (_TWO_WEEKS, 2), (_MONTH, 4)):
        for m in rx.finditer(text):
            add(m, weeks)
    for m in _SAID_DAYS.finditer(text):
        add(m, _DAYS_AS_WEEKS.get(int(m.group(1))))
    for m in _SAID_MONTHS.finditer(text):
        add(m, None)                                     # "1개월" was read above; this is two months or more
    return sorted(found)


def _turned_down(text: str, said: List[Tuple[int, int, Optional[int], str]]) -> str:
    """되물을 낱말, 없으면 "". (나) 한 기간을 물리친 것이 먼저(①② 뒤의 낱말, ③ 영어의 앞 낱말), 그다음 (가) 서로 다른
    기간이 둘 이상일 때의 첫 낱말. 규칙과 까닭은 `_TURN_DOWN` 위.
    The turning word to ask back about, or "": (b) one that turns a single period down first, else (a) the first one
    in a sentence naming two or more different periods. The rules and why are above `_TURN_DOWN`."""
    if not said:
        return ""
    words = list(_TURN_DOWN.finditer(text))
    for m in words:
        if m.group(0) == "말고" and _VERB_NOT.search(text, 0, m.start()):
            continue                                                   # (b)4
        ends = [end for _s, end, _w, _t in said if end <= m.start()]
        if not ends:
            continue
        end = max(ends)                                                # the nearest period in front of the word
        if _BEHIND.fullmatch(text, end, m.start()) or _ELSE.match(text, m.end()):
            return m.group(0).strip()                                  # (b)1, (b)2
        if _ENDS.match(text, m.end()) and (_BEHIND_LOOSE.fullmatch(text, end, m.start())
                                           or _POINTS_BACK.fullmatch(text, end, m.start())):
            return m.group(0).strip()                                  # (b)1, the looser fillers
    starts = {s for s, _e, _w, _t in said}
    for m in _BEFORE.finditer(text):                                   # (b)3
        # "a month", "last week" carry their article in the period phrase itself, "the last 2 weeks" does not.
        if any(m.end() <= s <= _ARTICLE.match(text, m.end()).end() for s in starts):
            return " ".join((m.group(1) or m.group(2) or m.group(3)).lower().split())
    different = {w if w else t for _s, _e, w, t in said}
    return words[0].group(0).strip() if words and len(different) > 1 else ""


def period_of(request: str, name: str = "") -> Tuple[int, str]:
    """(주 수, 그릴 수 없는 기간 말). 둘째가 비어 있지 않으면 되묻는다. 대상 이름과 머리줄의 안내 문구는 먼저 뺀다
    ("vm-30일" 은 이름이고, 안내를 되받은 문장은 셋을 다 말한다).

    문장의 기간 말을 다 모아 정한다 -- 첫 "N주" 에서 끝냈더니 "2주 말고 한 달로" 가 2주, "3주 말고 한 달로" 가 되묻기였다
    (독립 재QA 611-R3-1). 고른 선택지가 하나면 그것, 서로 다른 선택지 둘이면 되묻고, 선택지가 없고 다른 기간이 있으면 되묻는다.
    "말고·대신"·"not <기간>" 이 기간을 물리치면(`_turned_down`) 그보다 먼저 되묻는다.
    (weeks, the period it cannot draw); a non-empty second value is asked back. Every period phrase is collected:
    stopping at the first "N주" drew two weeks for "2주 말고 한 달로" (re-QA 611-R3-1). One choice wins, two different
    choices are asked back, and so is another period with no choice beside it. A turning word that turns a period
    down (`_turned_down`) is asked back before any of that."""
    text = (request or "").replace(GUIDE, " ").replace("1주·2주·한 달", " ")
    if name:
        text = text.replace(name, " ")
    said = _mentions(text)
    turned = _turned_down(text, said)
    if turned:
        return DEFAULT_WEEKS, f"{TURNED}:{turned}"
    picked = sorted({w for _s, _e, w, _t in said if w})
    if not _lengths(said):
        week = timeofday.until(text, int(time.time() * 1000))
        if week is not None:
            return (1, "") if week[1] else (DEFAULT_WEEKS, f"{UNTIL}:{week[0]}")
    if len(picked) == 1:
        return picked[0], ""
    if len(picked) > 1:
        return DEFAULT_WEEKS, f"{SEVERAL}:" + "·".join(t for _s, _e, w, t in said if w)
    return (DEFAULT_WEEKS, said[0][3]) if said else (DEFAULT_WEEKS, "")


def _lengths(said: List[Tuple[int, int, Optional[int], str]]) -> List[str]:
    """길이로 말한 기간("2주", "지난 7일")만. 달력 주("지난주")는 길이가 아니다. / The lengths said; a calendar week is none."""
    return [t for _s, _e, w, t in said if w and not weekspan.kind(t)]


def says_length(request: str, name: str) -> bool:
    return bool(_lengths(_mentions(_period_text(request, name))))


def _period_text(request: str, name: str) -> str:
    """기간을 읽을 글: 안내 문구와 대상 이름을 뺀 문장. / The sentence without the guide and the target's name."""
    text = (request or "").replace(GUIDE, " ").replace("1주·2주·한 달", " ")
    return text.replace(name, " ") if name else text


def _until_said(request: str, name: str, now: int):
    """끝을 말한 기간(timeofday.until)이 이 그림을 정할 때만 그 값, 길이("2주")를 함께 말하면 그 길이가 정한다. / The stretch whose end is said,
    only when it sets the period drawn: a length said wins."""
    text = _period_text(request, name)
    said = None if _lengths(_mentions(text)) else timeofday.until(text, now)
    return said if said and said[1] else None


def week_said(request: str, name: str = "") -> str:
    """말한 "지난주"·"이번 주" 의 종류(weekspan.kind), 그 낱말이 이 그림의 기간을 정할 때만. 아니면 "".

    관리자 결정 12-22: 지난주는 지난주 월~일, 이번 주는 월요일 0시부터 지금. 이 히트맵만 "지난주" 를 최근 7일로 그렸고 "이번 주" 는 읽지
    않아 말없이 기본 2주였다. 고를 수 있는 길이 셋(1주·2주·한 달)은 그대로다: 길이를 함께 말하면("이번 주 2주 히트맵", "지난 7일") 그 길이가 정한다.
    Which week the sentence says (weekspan.kind), only when that word sets the period drawn; else "". Admin decision 12-22:
    지난주 is last Monday to Sunday, 이번 주 this Monday to now. This heatmap alone drew "지난주" as the last seven days and did
    not read "이번 주", silently drawing two weeks. The three lengths on offer are unchanged, and a length said wins."""
    text = _period_text(request, name)
    return "" if _lengths(_mentions(text)) or period_of(request, name)[1] else weekspan.kind(text)


def window(request: str, name: str, now: int) -> Tuple[int, int, int, str]:
    """(시작, 끝, 주 수, 첫 줄의 기간 말). 끝은 들어가지 않는다. / (start, end exclusive, weeks, the period as the head says it)."""
    weeks = period_of(request, name)[0]
    # 말한 글 그대로 읽는다: 주의 종류로 다시 지은 말("지난주부터")은 "어제까지" 를 버려 오늘 표본이 섞였다.
    # The sentence itself is read: rebuilt from the kind of week it lost its "어제까지", and today's samples came in.
    text = _period_text(request, name)
    ended = _until_said(request, name, now)
    if ended:
        begin, end = ended[1]
        return begin, end, 1 if end - begin <= 7 * 86_400_000 else 2, ended[0]
    week = week_said(request, name)
    if week and week != weekspan.SEVEN:
        begin, end = weekspan.span(text, now, KST)
        return begin, end, 1 if week in (weekspan.LAST, weekspan.THIS) else 2, WEEK_WORDS[week]
    # "지난주 대비" 처럼 달력 주로 읽지 않는 "지난주" 는 그렇다고 적는다. / A "지난주" not read as the calendar week says so.
    said = "최근 7일" if week and weeks == 1 else f"지난 {weeks}주"
    return now - weeks * 7 * 86_400_000, now, weeks, said


def ask_back(odd: str) -> str:
    """되묻는 문장. 셋이 아닌 기간, "말고·대신" 이 든 문장, 선택지를 둘 말한 문장이 각각 다르다 -- 선택지 둘을 "그리지
    않습니다" 라고 하면 틀린 말이다(독립 재QA 611-R4-4).
    The sentence asked back: another period, a "not X but Y" sentence, and two choices at once each say their own."""
    kind, _, word = odd.partition(":")
    if kind == TURNED:
        return (f"'{word}' 을(를) 빼고 1주·2주·한 달 가운데 하나만 말해 주세요 -- 어느 기간인지 서버가 짐작하지 않습니다"
                "(not guessed).")
    if kind == UNTIL:
        return f"'{word}' 부분을 {timeofday.UNTIL_EXAMPLES} 같은 형식으로 바꿔 다시 물어봐 주세요."
    if kind == SEVERAL:
        return f"히트맵은 한 번에 한 기간만 그립니다 -- '{word}' 중 하나만 골라 주세요(1주·2주·한 달)."
    return (f"히트맵 기간은 1주·2주·한 달 가운데 하나입니다 -- '{odd}' 은(는) 그리지 않습니다(not offered). "
            "셋 중에서 골라 주세요.")


def _said_suffix(request: str, name: str) -> str:
    weeks, odd = period_of(request, name)
    # 고른 것이 없으면 지표 칩은 기간을 싣지 않는다. 그리지 않는 기간("3주")도 싣지 않는다 -- 실었더니 칩을 누르면 또
    # 되묻기였다(독립 재QA 611-R5-6); 기간 없는 칩은 기본 2주를 그리고 그 답이 세 기간을 안내한다.
    # Nothing picked, no period in the metric chips -- and no period that is not drawn either: a chip carrying "3주"
    # only asked back again when pressed (re-QA 611-R5-6). The bare chip draws the default, which offers the three.
    if odd:
        return ""
    ended = _until_said(request, name, int(time.time() * 1000))
    if ended:
        return " " + ended[0]
    week = week_said(request, name)
    if week and week != weekspan.SEVEN:
        # 칩이 "1주" 를 실으면 누른 답이 최근 7일이 된다. / A chip carrying "1주" would draw the last seven days when pressed.
        return {weekspan.LAST: " 지난주", weekspan.THIS: " 이번 주"}.get(week, " 지난주부터")
    return "" if weeks == DEFAULT_WEEKS else " " + CHOICE_WORDS[weeks]


def period_chips(target: str, metric_word: str, weeks: Optional[int] = None) -> List[str]:
    """고를 수 있는 기간의 칩(지금 그린 기간은 뺀다). / The chips of the periods on offer, less the one just drawn."""
    return [f"{target} {metric_word} 히트맵 {CHOICE_WORDS[n]}" for n in CHOICES if n != weeks]
# 그리는 방식(관리자 10-29): table(기본, markdown 표) / mermaid(flowchart 격자, classDef 색) / html(CSS grid -- Open WebUI 가
# ```html 블록을 Artifacts 패널에 그린다). env API_HEATMAP 이 기본이고 문장의 "html 로"·"mermaid 로" 가 그 답만 바꾼다.
# 상한을 넘으면 표로 돌아간다.
# How the grid is drawn: a markdown table (default), a mermaid flowchart grid coloured by classDef, or a CSS grid
# in a ```html block (Open WebUI renders those in its Artifacts pane). API_HEATMAP sets the default, "html 로" /
# "mermaid 로" in the sentence override it for that answer; past the cap it falls back to the table.
MODES = ("table", "mermaid", "html")
# 모드 낱말은 이름 안을 보지 않는다 -- "html-web01 CPU 히트맵" 의 html 이 모드로 읽혔다(#339 2-8).
# The mode word must not match inside a name (#339 2-8): "html-web01" names a VM, not a mode.
# 밑줄과 점도 이름의 글자다(밑줄은 suspect._W 의 경계와 같고, 점은 여기서만 본다) -- "ks_html_01 CPU 히트맵", "web.html.lab CPU 히트맵" 이 html 모드가 됐다
# (#372 8, #658 O-22). 문장 끝의 마침표("… html.")는 이름이 아니라 그대로 모드다.
# An underscore and a dot are name characters too (the underscore as in suspect._W; the dot only here): "ks_html_01" and "web.html.lab"
# switched the mode. A full stop ending the sentence ("… html.") is not a name and still is the mode.
_MODE_WORD = re.compile(r"(?<![A-Za-z0-9_-])(?<![A-Za-z0-9]\.)(html|mermaid|머메이드)(?![A-Za-z0-9_-])(?!\.[A-Za-z0-9])", re.I)
# 칸 표식 두 벌(BRCM_EMOJI, 11-02 관리자): "legacy"(기본) 는 2019년 이전 이모지 글꼴에도 있는 ✅ 🔶 ⚠️ 🔴, "modern" 은
# 🟢 🟡 🟠 🔴. 운영자 PC(오래된 Windows 10)에서 🟢🟡🟠 가 검은 네모로 찍혀 기본을 옛 이모지로 둔다.
# Two glyph sets (BRCM_EMOJI, admin 11-02): "legacy" (default) is drawable by pre-2019 emoji fonts (✅ 🔶 ⚠️ 🔴),
# "modern" is 🟢 🟡 🟠 🔴. The operator's PC (an older Windows 10) drew 🟢🟡🟠 as black boxes, hence the default.
_GLYPHS = {"legacy": ("✅", "🔶", "⚠️", "🔴"), "modern": ("🟢", "🟡", "🟠", "🔴")}
_COLOUR = ("#2e7d32", "#f9a825", "#ef6c00", "#c62828")        # low, mid, high, red -- the same in both sets


def glyphs() -> Tuple[str, str, str, str]:
    """(low, mid, high, red) for BRCM_EMOJI; anything but "modern" is the legacy set."""
    return _GLYPHS["modern" if os.getenv("BRCM_EMOJI", "").strip().lower() == "modern" else "legacy"]


def asks(request: str, name: str = "") -> bool:
    text = request or ""
    return bool(_ASK.search(text)) and not _turned_to_another_view(text) and bool(name or slowdown._object_tokens(text))


# 히트맵의 축을 가리키는 말. "요일별 시간대" 의 "요일" 은 기간이 아닌데 기간 말로 읽혀, 문서가 예문으로 든
# "db-01 메모리 사용률 요일별 시간대 히트맵" 이 "'요일' 을 이해하지 못했다" 로 끝났다(#590).
# The words that name the heatmap's axes: "weekday" in "요일별 시간대" is no period, yet it was read as an unread one
# and the documented example sentence ended in "time phrase '요일' was not understood" (#590).
_AXES = re.compile(r"요일\s*(?:별|마다|[x×·*]\s*시(?:간대?)?(?:별)?)|시간대별\s*요일|weekday\s*(?:by|x|×)\s*hour", re.I)


def without_axis_words(request: str, name: str = "") -> str:
    """히트맵 경로가 받는 질문(`asks`: 히트맵 낱말 + 대상 이름)이면 축 낱말을 뺀 문장, 아니면 그대로.
    기간 말("지난 4주", "수요일")은 남는다. 조건이 히트맵 낱말뿐이었을 때는 대상 없는 "VM CPU 사용률 요일별 히트맵
    상위 5개" 가 거절 대신 현재값 순위로 샜다(독립 QA 594-1) -- 히트맵이 받지 않을 문장은 건드리지 않는다.
    Only for a question the heatmap route takes (`asks`: the word and an object); anything else is unchanged.
    With the word alone as the condition, an object-less sentence leaked into a current ranking (QA 594-1)."""
    text = request or ""
    return _AXES.sub(" ", text) if asks(text, name) else text


# "db-01 CPU 히트맵 말고 추이": 히트맵을 물리치고 다른 보기를 말한 문장은 히트맵 질문이 아니다. 히트맵 낱말만 보고 받아,
# 방금 본 히트맵을 다시 그려 줬다(#658 O-34, QA R693-4). 물리치는 낱말이 히트맵 낱말 바로 뒤(조사만 사이에)이고 그 뒤에
# 다른 보기(추이·그래프·차트)가 있을 때만이다 -- "2주 히트맵 말고"(기간 되묻기), "그래프 말고 히트맵", "히트맵 말고 표로"
# (표가 이 히트맵이다)는 그대로 히트맵 경로다. "히트맵 말고 추이도"·"추이까지 같이" 는 추이**도** 달라는 말이라 전처럼 히트맵을
# 그린다(611-R6 의 결정). 물리친 뒤에 히트맵 낱말이 또 나오면 다른 히트맵을 달라는 말이다("CPU 히트맵 대신 메모리 히트맵
# 차트로", "말고 mermaid 그래프로 히트맵") -- 그것도 히트맵 경로다(리뷰 712 F2: 메모리 히트맵 대신 메모리 추이가 나갔다).
# "… 히트맵 말고 추이": a sentence that turns the heatmap down for another view is not a heatmap question. Taken on the
# word alone, it redrew the heatmap the user had just declined (#658 O-34). Only when the turning-down word comes right
# after the heatmap word (particles between) and another view (trend, graph, chart) follows: "2주 히트맵 말고" (the
# period ask-back), "그래프 말고 히트맵" and "히트맵 말고 표로" (the table is this heatmap) stay on this route, and so
# do "히트맵 말고 추이도" and "추이까지 같이" ("the trend as well"), which the 611-R6 decision draws. A heatmap word
# after the turning-down word asks for another heatmap ("CPU 히트맵 대신 메모리 히트맵 차트로", "말고 mermaid 그래프로
# 히트맵"): that stays on this route too (review 712 F2: it got the memory trend in place of the memory heatmap).
_HEAT_WORD = r"(?:히트\s?맵|heat\s?map)"
_OTHER_VIEW = re.compile(
    _HEAT_WORD + r"\s?(?:은|는|이|가|으로|로)?\s?(?P<off>말고|대신|아니라|아니고|빼고)[^.?!\n]{0,20}?"
    r"(?:추이|추세|그래프|차트|(?<![a-z])(?:trend|graph|chart)s?(?![a-z]))(?!도|까지)", re.I)
_HEAT_AGAIN = re.compile(_HEAT_WORD, re.I)


def _turned_to_another_view(text: str) -> bool:
    m = _OTHER_VIEW.search(text)
    return m is not None and _HEAT_AGAIN.search(text, m.end("off")) is None


# 이 히트맵이 그리지 않는 CPU·메모리 지표를 말한 낱말. metric_of 는 cpu·메모리 낱말만 보므로 "ks-mgmt-cl01 CPU ready 히트맵"
# 이 CPU **사용률** 히트맵으로 나갔다 -- 물은 지표가 아닌 값을 그 이름으로 그린 것이다(#658 O-34, QA R693-3). 대상 이름 속의
# 낱말("ready-01")은 보지 않도록 answer() 가 이름을 뺀 문장으로 묻는다.
# Words for a CPU / memory metric this heatmap does not draw. metric_of looks at the cpu / memory word alone, so
# "ks-mgmt-cl01 CPU ready 히트맵" went out as the CPU *usage* heatmap: another metric's values under the asked name
# (#658 O-34). answer() asks with the object's name removed, so a word inside a name ("ready-01") is not read.
_NOT_DRAWN = re.compile(
    r"(?<![a-z0-9_.-])(?:ready|co-?stop|contention|demand|swap(?:ped|ping)?|balloon(?:ing|ed)?|consumed|"
    r"entitlement|overhead|iowait|wait)(?![a-z0-9_.-])"
    r"|레디|경합|코스톱|수요(?!일)|스왑|벌룬|소비량|대기\s?시간", re.I)
_USAGE = re.compile(r"사용률|사용량|(?<![a-z])(?:usage|utili[sz]ation)(?![a-z])", re.I)


def not_drawn(request: str, target: str = "") -> str:
    """문장이 **히트맵의 지표로** 말한, 이 히트맵이 그리지 않는 지표 낱말(없으면 "").

    낱말이 문장 어디에 있든 받았더니 뜻을 가리지 못했다: "CPU ready 말고 사용률 히트맵", "메모리 사용률 히트맵 (스왑 제외)",
    "CPU 사용률 히트맵으로 수요 패턴 보여줘", "CPU 히트맵 그려줘 wait 없이 바로" 가 모두 되묻기였다(리뷰 712 F4). 히트맵의 지표는
    "<CPU·메모리> … 히트맵" 한 구절이 말한다 -- 그 구절 안, 물리치는 낱말(말고·대신 …)이 있으면 그 뒤만 본다. 거기에 사용률을
    말했으면 그릴 수 있는 지표이고, 구절 밖의 낱말(히트맵 뒤, CPU 앞)은 지표가 아니다.

    The metric word this heatmap does not draw, said *as the heatmap's metric*. Taken anywhere in the sentence the word's
    sense was not told apart: "CPU ready 말고 사용률 히트맵", "메모리 사용률 히트맵 (스왑 제외)", "… 히트맵으로 수요 패턴
    보여줘" and "… 히트맵 그려줘 wait 없이 바로" were all asked back (review 712 F4). The heatmap's metric is said by the
    one phrase "<CPU / memory> … heatmap": only that phrase is read, and of it only what follows a turning-down word.
    Usage said there is a metric this draws; a word outside the phrase (after the heatmap word, before CPU) is no metric.
    """
    text = request or ""
    if target:
        text = re.sub(re.escape(target), " ", text, flags=re.I)
    after = 0
    for heat in _HEAT_AGAIN.finditer(text):
        # The phrase runs from the nearest CPU / memory word before this heatmap word (and after the previous one).
        start = max((m.end() for rx in (_CPU, _MEM) for m in rx.finditer(text, after, heat.start())), default=None)
        after = heat.end()
        if start is None:
            continue
        said = text[start:heat.start()]
        turned = [m.end() for m in _TURN_DOWN.finditer(said)]
        if turned:
            said = said[turned[-1]:]
        if _USAGE.search(said):
            continue
        m = _NOT_DRAWN.search(said)
        if m:
            return m.group(0)
    return ""


def metric_of(request: str) -> Optional[str]:
    text = request or ""
    if _MEM.search(text):
        return "mem"
    if _CPU.search(text):
        return "cpu"
    return None


def weeks_of(request: str) -> int:
    return period_of(request)[0]


def level(v: float) -> int:
    """0 low (<50), 1 mid (50~80), 2 high (80~95), 3 red (>=95) -- the table decoration's thresholds."""
    return 3 if v >= 95 else 2 if v >= 80 else 1 if v >= 50 else 0


def mark(v: float) -> str:
    """표 꾸밈과 같은 기준. 동그라미(🔴🟡)는 159 운영자 PC 에서 색으로 보였고 색 사각형(🟥🟨)은 흑백 ▦ 로
    떨어졌다(10-29 16:55) -- 그래서 동그라미. 10-31·11-02 에 같은 PC 에서 🟡🟠🟢(유니코드 12, 2019) 가 검은 네모로
    찍혀 기본을 옛 이모지로 바꿨다(glyphs(), BRCM_EMOJI) -- 80 이상 둘은 vcenter tabledeco 와 같다.
    The table decoration's thresholds. 🟡🟠🟢 (Unicode 12, 2019) rendered as black boxes on the operator's PC
    (10-31, 11-02), so the default set is older emoji (glyphs(), BRCM_EMOJI); the top two match vcenter's tabledeco."""
    return glyphs()[level(v)]


def cells(points: List[B.Point]) -> Dict[Tuple[int, int], Tuple[float, int]]:
    """(weekday, hour) -> (mean, n). 요일은 KST. / Weekday in KST."""
    acc: Dict[Tuple[int, int], List[float]] = {}
    for t, x in points:
        d = _dt.datetime.fromtimestamp(t / 1000.0, KST)
        acc.setdefault((d.weekday(), d.hour), []).append(float(x))
    return {k: (sum(v) / len(v), len(v)) for k, v in acc.items()}


def mode_of(request: str) -> str:
    m = _MODE_WORD.search(request or "")
    if m:
        return "mermaid" if m.group(1).lower() != "html" else "html"
    env = os.getenv("API_HEATMAP", "table").strip().lower()
    return env if env in MODES else "table"


def mermaid(grid: Dict[Tuple[int, int], Tuple[float, int]]) -> str:
    """요일마다 subgraph 한 줄, 칸은 값만 적은 노드에 classDef 색. 선이 없는 노드는 dagre 가 세로로 쌓으므로 보이지 않는
    링크(~~~)로 한 줄에 잇고, 행 사이도 첫 노드끼리 보이지 않게 이어야 8줄이 위아래로 선다(없으면 가로로 늘어섬, QA F1).
    subgraph id 는 노드 id 와 겹치면 안 된다 -- 목요일 노드 d0 과 subgraph d0 이 겹쳐 mermaid 11 이 cycle 오류를 냈다(QA F1).
    One subgraph per weekday, each cell a node carrying the value and a classDef colour. Unlinked nodes stack
    vertically in dagre, so invisible links (~~~) hold each row, and the rows' first nodes are linked too or
    dagre lays the eight rows side by side (QA F1). Subgraph ids must not collide with node ids: Thursday's
    d0 and subgraph d0 made mermaid 11 report a cycle (QA F1)."""
    # 초록이 기본 클래스: 칸 대부분이 초록이라 ":::g" 를 안 적는 만큼 글자가 준다(168칸 × 4자). 빈 칸은 회색.
    # Green is the default class: most cells are green, and leaving ":::g" off them saves 4 chars a cell. Empty is grey.
    cls = {1: "y", 2: "o", 3: "r"}
    out = ["flowchart TB", f"classDef default fill:{_COLOUR[0]},color:#fff,stroke:none",
           "classDef n fill:#9e9e9e,color:#fff,stroke:none", "classDef h fill:none,stroke:none"]
    for k, v in cls.items():
        out.append(f"classDef {v} fill:{_COLOUR[k]},color:#fff,stroke:none")
    out += ["subgraph hs[시]", "direction LR", "~~~".join(f"H{h}[{h:02d}]:::h" for h in range(24)), "end"]
    for d in range(7):
        cells = []
        for h in range(24):
            got = grid.get((d, h))
            if got is None:
                cells.append(f"{'abcdefg'[d]}{h}[-]:::n")
            else:
                tag = cls.get(level(got[0]), "")
                cells.append(f"{'abcdefg'[d]}{h}[{got[0]:.0f}]" + (f":::{tag}" if tag else ""))
        out += [f"subgraph w{d}[{DAYS[d]}]", "direction LR", "~~~".join(cells), "end"]
    # 행 사이 보이지 않는 사슬: 시 머리 -> 월 -> 화 -> … / the invisible chain down the first column
    out.append("~~~".join(["H0"] + [f"{'abcdefg'[d]}0" for d in range(7)]))
    return "```mermaid\n" + "\n".join(out) + "\n```"


def html(grid: Dict[Tuple[int, int], Tuple[float, int]], title: str) -> str:
    """CSS grid, 24행×7열, 값은 배열로 넣고 짧은 스크립트가 칸을 만든다(표 전체를 HTML 로 적으면 7KB 가 넘는다).
    A CSS grid built by a short script from a value array -- the cells written out as HTML pass 7KB."""
    rows = []
    for h in range(24):
        # 빈 칸은 JS 배열의 구멍([,,]): 2주치가 거의 비는 VM 에서 "null," 168개가 상한(159 Ops 1,500자)을 넘겼다.
        # Empty cells are array holes ([,,]): 168 "null,"s pushed a nearly empty fortnight past the 1,500 cap.
        cells = ["" if grid.get((d, h)) is None else f"{grid[(d, h)][0]:.0f}" for d in range(7)]
        # JS drops one trailing comma: an empty Sunday needs the extra comma or the row is six long.
        rows.append("[" + ",".join(cells) + ("," if cells[-1] == "" else "") + "]")
    thresholds = ",".join(f"[{t},'{_COLOUR[m]}']" for t, m in ((95, 3), (80, 2), (50, 1), (0, 0)))
    # 제목(VM 이름)은 JSON 리터럴로 넣고 textContent 로 쓴다: 이름의 따옴표·태그가 스크립트로 들어가지 않게(QA F3).
    # The title (a VM name) goes in as a JSON literal and is set through textContent: a quote or a tag in a
    # VM name must not become script (QA F3). "</script" cannot appear in a json.dumps string with "/" escaped.
    safe_title = json.dumps(title, ensure_ascii=False).replace("/", "\\/")
    code = (f"<style>.h{{display:grid;grid-template-columns:auto repeat(7,1fr);gap:2px;font:12px sans-serif;text-align:center}}"
            f".h b{{grid-column:1/-1}}</style><div class=h id=h></div>"
            f"<script>const d=[{','.join(rows)}],t=[{thresholds}],c=v=>t.find(x=>v>=x[0])[1],g=document.getElementById('h'),"
            f"b=document.createElement('b');b.textContent={safe_title};g.appendChild(b);"
            f"let s='<div></div>'+'{''.join(DAYS)}'.split('').map(x=>'<div>'+x+'</div>').join('');"
            # Array.from, not map: map skips array holes and the row came out six cells wide (QA round 2 F3).
            "d.forEach((r,h)=>{s+='<div>'+String(h).padStart(2,'0')+'</div>'+Array.from(r,v=>v==null?'<div>-</div>':"
            "'<div style=\"background:'+c(v)+';color:#fff\">'+v+'</div>').join('')});"
            "g.insertAdjacentHTML('beforeend',s)</script>")
    return "```html\n" + code + "\n```"


def table(grid: Dict[Tuple[int, int], Tuple[float, int]], step: int = 1) -> str:
    lines = ["| 시(Hour) | " + " | ".join(DAYS) + " |", "|---|" + "---|" * 7]
    for h in range(0, 24, step):
        row = []
        for d in range(7):
            got = grid.get((d, h))
            # 색은 찍는 숫자(반올림)로 -- 94.6 이 "⚠️95" 로 찍혀 범례(🔴≥95)와 어긋났다(M7 QA L3).
            # Colour by the printed, rounded number: 94.6 printed "⚠️95" against the legend's 🔴≥95 (M7 QA L3).
            row.append("-" if got is None else f"{mark(round(got[0]))}{got[0]:.0f}")
        label = f"{h:02d}" if step == 1 else f"{h:02d}-{h + step - 1:02d}"
        lines.append(f"| {label} | " + " | ".join(row) + " |")
    return "\n".join(lines)


def fold(grid: Dict[Tuple[int, int], Tuple[float, int]], step: int = 2) -> Dict[Tuple[int, int], Tuple[float, int]]:
    """24행이 상한에 안 들어갈 때 step 시간을 한 칸으로 접는다(#338) -- 키는 (요일, 첫 시), 값은 그 시간들 중 가장 높은 칸.
    평균으로 접었더니 96·12 가 54(🔶)가 되어 🔴 칸이 사라지고, 머리줄의 "가장 높은 칸: 14시 96%" 와 표가 다른 말을
    했다(#391 M7). 가장 높은 칸이면 머리줄의 값이 접은 표에도 그대로 있다. 표본 수는 합.
    Fold step hours into one cell when 24 rows do not fit (#338); the value is the highest of those hours. Means
    turned 96 and 12 into 54 (🔶), so the 🔴 cell vanished and the table contradicted the head line's peak (#391 M7);
    with the highest hour the head line's value is in the folded table too. Sample counts add up."""
    out: Dict[Tuple[int, int], Tuple[float, int]] = {}
    for d in range(7):
        for h in range(0, 24, step):
            got = [grid[(d, hh)] for hh in range(h, h + step) if (d, hh) in grid]
            if got:
                out[(d, h)] = (max(v for v, _ in got), sum(n for _, n in got))
    return out


def fold_week(grid: Dict[Tuple[int, int], Tuple[float, int]]) -> Dict[Tuple[int, int], Tuple[float, int]]:
    """요일을 평일(0)·주말(1) 두 열로 접는다 -- 값은 그중 가장 높은 칸(fold 와 같은 까닭, #391 M6·M7).
    Fold the weekdays into weekday (0) and weekend (1) columns, highest cell kept (as fold, #391 M6/M7)."""
    out: Dict[Tuple[int, int], Tuple[float, int]] = {}
    for (d, h), (v, n) in grid.items():
        k = (0 if d < 5 else 1, h)
        out[k] = (max(v, out[k][0]), out[k][1] + n) if k in out else (v, n)
    return out


def week_table(grid: Dict[Tuple[int, int], Tuple[float, int]], step: int) -> str:
    lines = ["| 시(Hour) | 평일(Mon-Fri) | 주말(Sat-Sun) |", "|---|---|---|"]
    for h in range(0, 24, step):
        row = ["-" if grid.get((c, h)) is None else f"{mark(round(grid[(c, h)][0]))}{grid[(c, h)][0]:.0f}"
               for c in (0, 1)]
        lines.append(f"| {h:02d}-{h + step - 1:02d} | " + " | ".join(row) + " |")
    return "\n".join(lines)


def caption(mode: str, weeks: int, folded: int = 0, said: str = "") -> str:
    """히트맵 바로 아래 한 줄(읽는 법). mermaid 격자만 요일이 세로, 시가 가로다 -- 표·html 은 반대다. 숫자는 싣지 않는다.
    One line under the heatmap. Only the mermaid grid has weekdays down and hours across; the table and the html grid are the other
    way round. No numbers."""
    said = said or f"지난 {weeks}주"
    axes = "가로는 시(KST), 세로는 요일" if mode == "mermaid" else "가로는 요일, 세로는 시(KST)"
    if folded:
        # 접힌 단은 캡션도 줄인다 -- 24행 표의 캡션·note 그대로면 12행으로 접어도 74자가 남아 넘쳤다(#338).
        # The folded rung trims the caption too: with the full caption and note it still ran 74 chars over.
        # "평균으로 접음" 이 아니다 -- 접은 칸은 그 시간들 중 가장 높은 칸이다(#391 M7).
        # Not "averaged": a folded cell is the highest of its hours (#391 M7).
        # "가장 높은 1시간" -- "높은 시간의 평균" 은 "높은 시간들의 평균" 으로도 읽혔다(M7 QA L1).
        # "the single highest hour": the shorter wording also read as a mean of the high hours (M7 QA L1).
        return (f"{CAPTION_MARK}읽는 법: {axes} -- 상한에 맞춰 {folded}시간을 한 칸으로 접음(그중 가장 높은 1시간의 값, "
                f"{said}), 색은 위 구간.")
    return (f"{CAPTION_MARK}읽는 법: {axes}, 칸 하나는 {said} 그 요일·시의 평균(%)이고 색은 위에 적은 "
            f"구간입니다.")


DRAWN_FOR_ANOTHER_KIND = ("VirtualMachine", "HostSystem", "ClusterComputeResource")


async def answer(svc, request: str, name: str, budget: Optional[int]) -> Dict[str, Any]:
    cap = budget or svc.config.max_response_chars
    request = unglue(request)
    target = slowdown.target_of(request, name)
    if not target:
        return svc._cannot_answer("heatmap without a target",
                                  "어느 VM·호스트의 히트맵인지 이름을 말해 주세요. 예: \"db-01 CPU 히트맵\"", prefix=False)
    which = metric_of(request)
    if which is None:
        return {"ok": True, "status": 200, "data": [], "error": "metric_unknown",
                "suggested_reply": f"{target} 의 어떤 지표 히트맵인가요? CPU 사용률과 메모리 사용률을 그릴 수 있습니다.",
                "note": "Reply with `suggested_reply` only.",
                # 칩이 말한 기간을 버리지 않는다 -- "db-01 히트맵 한 달" 의 칩을 누르면 2주가 그려졌다(독립 재QA 611-R3-6).
                # The chips keep the period said: pressing one drew two weeks for "db-01 히트맵 한 달" (re-QA 611-R3-6).
                "next": [f"{target} {m} 히트맵{_said_suffix(request, target)}" for m in ("CPU", "메모리")],
                "used": {"source": "follow-up"}}
    word = "메모리" if which == "mem" else "CPU"
    other = not_drawn(request, target)
    if other:
        # 사용률로 바꿔 그리지 않고 되묻는다(호출 없음) -- 지표 되묻기(metric_unknown)와 같은 꼴, 칩은 그릴 수 있는 둘.
        # Asked back, not redrawn as usage (no call): the shape of the metric ask-back, chips for the two it draws.
        return {"ok": True, "status": 200, "data": [], "error": "metric_not_offered",
                "suggested_reply": (f"'{other}' 지표의 히트맵은 그리지 않습니다 -- 이 히트맵은 CPU 사용률과 메모리 사용률만 "
                                    f"그립니다. {target} 의 어느 쪽을 그릴까요?"),
                "note": "Reply with `suggested_reply` only.",
                "next": [f"{target} {m} 히트맵{_said_suffix(request, target)}" for m in ("CPU", "메모리")],
                "used": {"source": "follow-up"}}
    weeks, odd = period_of(request, target)
    if odd:
        return {"ok": True, "status": 200, "data": [], "error": "period_not_offered",
                "suggested_reply": ask_back(odd),
                "note": "Reply with `suggested_reply` only.",
                "next": period_chips(target, word), "used": {"source": "follow-up"}}
    # 되묻기 후보는 이 히트맵을 그리는 종류(VM·호스트·클러스터)만 -- 데이터스토어의 "CPU 히트맵" 칩은 답이 없다(#638).
    # Ask-back candidates are the kinds this heatmap draws (VM, host, cluster): a datastore's "CPU heatmap" chip has no answer.
    picked = await svc._perf_resource(target, request, named_only=True, answerable=DRAWN_FOR_ANOTHER_KIND, cap=cap)
    if picked.get("error"):
        return picked
    if not slowdown.named(target, picked):
        return slowdown.not_named(target, picked, "객체")
    # 말한 종류(VM·호스트)에 그 이름이 없어 다른 종류를 골랐는데 그것이 VM·호스트·클러스터가 아니면 그리지 않는다:
    # "esx30 호스트 CPU 히트맵" 이 데이터스토어 esx30 의 "CPU 히트맵" 을 냈다(main 은 not_found, 리뷰 636b-2). 이름이 말한
    # 종류 그대로인 문장과 종류를 말하지 않은 문장은 전과 같다(종류 검사 없음).
    # A pick of another kind than the one said (VM / host) is drawn only when it is a VM, host or cluster: "esx30 호스트
    # CPU 히트맵" drew a "CPU heatmap" of datastore esx30 (main: not_found; review 636b-2). A sentence whose kind word
    # is the object's kind, or with no kind word, is as before (no kind gate).
    if picked.get("stated_kind") and picked.get("kind") not in DRAWN_FOR_ANOTHER_KIND:
        return svc._cannot_answer(
            f"no heatmap for kind {picked.get('kind')!r} picked instead of {picked.get('stated_kind')!r}",
            f"{slowdown.none_of_kind(target, picked)}, 그 이름의 객체 '{picked['name']}' 은(는) "
            f"{slowdown.kind_label(picked.get('kind'))} 종류라 이 히트맵(VM·호스트·클러스터의 CPU·메모리 사용률)을 그리지 않습니다.",
            prefix=False)
    # "esx08 VM CPU 히트맵" 인데 esx08 은 호스트뿐: 첫 줄에 밝히고, 표는 그 줄만큼 작은 상한에 맞춘다(리뷰 636-2).
    # "esx08 VM CPU 히트맵" where esx08 is a host only: said on line one, the table fitted to a cap that much smaller.
    kind_note = slowdown.kind_note(target, picked)
    cap -= slowdown.note_cost(kind_note)
    key, label = METRICS[which]
    now = int(time.time() * 1000)
    begin, end, weeks, said = window(request, target, now)
    # 종류마다 먼저 읽는 CPU 키는 추이·용량·overall 과 같은 규칙(_latency_key_for_kind: 호스트·클러스터는 Capacity Usage,
    # VM 은 (DEP) Usage)으로 고른다 -- 히트맵만 표의 키(DEP)를 먼저 읽어 같은 esx09 가 히트맵 33%, 추이 66% 였고, DEP 가 3점뿐인
    # 클러스터는 3칸 히트맵이었다(#956 O-33, 관리자 결정 12-09 "Capacity Usage 우선"). 다른 이름은 그 키가 없을 때의 대체로 남는다.
    # The CPU key read first per kind follows the trend/capacity/overall rule (_latency_key_for_kind: Capacity Usage for
    # hosts and clusters, (DEP) Usage for VMs). The heatmap alone read the table's key (DEP) first, so the same esx09
    # was 33% on the heatmap and 66% on the trend, and a cluster with 3 DEP points drew 3 cells (#956 O-33, admin
    # 12-09 "Capacity Usage first"). The other name stays as the fallback for an object without that key.
    first = svc._latency_key_for_kind(key, picked.get("kind"))
    tried = (first,) + tuple(k for k in (key,) + FALLBACK_KEYS.get(key, ()) if k != first)
    series = await slowdown._series(svc, picked["id"], [(k, label, "%", True) for k in tried], begin, end, 1)
    # 읽은 이름을 답에 남긴다 -- used·data 의 statKey 는 실제로 값을 준 이름이다.
    # The key that actually answered is the one recorded in used/data.
    key = next((k for k in tried if series.get(k)), key)
    # 묶음 시각은 구간의 끝이다(trend.stats_of·timeofday.mask_series 와 같음). 158 의 하루 묶음은 23:59 로 찍혀 제 시간의 칸에 들지만,
    # 정각으로 찍히면 월요일 0시가 일요일 23~24시의 값이다 -- 1ms 당겨 두 꼴을 같은 칸에 둔다(#1176 Codex: 닫힌 주의 마지막 시간을 버렸다).
    # A roll-up is stamped at its end. Stamped 23:59:59.999 it is in its own hour already; stamped on the hour, Monday 00:00
    # is Sunday's last hour, which a closed week lost. One millisecond back puts both in the same cell.
    # The start bounds an open window too: "this week" would otherwise show last Sunday's 23:00 cell (Codex, e4d398b).
    pts = [(t - 1, x) for t, x in series.get(key) or [] if begin <= t - 1 and (end == now or t - 1 < end)]
    if not pts:
        # 이 히트맵이 그리는 종류(VM·호스트·클러스터)가 아니면 그렇다고 같은 줄에 -- "데이터스토어 CPU 히트맵" 의 "읽지 못했습니다" 가
        # 수집이 끊긴 것과 그 종류에 지표가 없는 것을 가르지 못했다(#658 O-34, QA R693-5). 판정은 하지 않는다: 값 0개는 사실이고
        # 종류는 Operations 가 준 것이다. / Not one of the kinds this heatmap draws: said on the same line. "Could not read"
        # told a broken collection apart from a kind without the metric in no way. No verdict: zero values is the fact,
        # the kind is what Operations gave.
        why = ("" if picked.get("kind") in DRAWN_FOR_ANOTHER_KIND else
               f" -- {slowdown.kind_label(picked.get('kind'))} 종류에는 이 지표가 없을 수 있습니다"
               f"(이 히트맵은 VM·호스트·클러스터의 CPU·메모리 사용률을 그립니다)")
        # 월요일 0시대의 "이번 주" 는 못 읽은 것이 아니라 아직 묶음이 없다(QA P3). / Before Monday 01:00 no hour of this week has closed: nothing failed.
        early = end == now and now - begin < 3_600_000
        return slowdown.noted({"ok": True, "status": 200, "data": [], "error": "no_data",
                "detail": f"{picked['name']} 의 {label}({', '.join(tried)}) {said} 데이터가 없습니다.",
                "suggested_reply": (f"{picked['name']} 의 {label} 히트맵 -- 이번 주는 아직 끝난 1시간 구간이 없습니다(월요일 0시부터 지금까지)." if early else
                                    f"{picked['name']} 의 {label} {said} 데이터를 Operations 에서 읽지 못했습니다{why}."),
                # 물은 이름을 모두 -- detail 은 둘을 말하는데 used 는 하나만 남겼다(리뷰 F3).
                # Every name asked: the detail named both while `used` kept one (review F3).
                "used": {"op_id": "post_suite_api_api_resources_stats_query", "resource": picked["name"],
                         "statKey": ", ".join(tried)}}, kind_note)
    grid = cells(pts)
    ns = [n for _, n in grid.values()]
    years = {_dt.datetime.fromtimestamp(x / 1000.0, KST).year for x in (begin, end - 1)}
    hol = B.holidays_kr(years)
    hol_days = sorted(d.strftime("%m-%d") for d in hol
                      if _dt.datetime.fromtimestamp(begin / 1000.0, KST).date() <= d
                      <= _dt.datetime.fromtimestamp((end - 1) / 1000.0, KST).date() and d.weekday() < 5)
    # 동률이면 이른 요일·시 / ties go to the earliest weekday and hour, so the head line is deterministic.
    # 동률이 여럿이면 그렇다고 말한다 -- 158 에서 월~금 14시 90% 다섯 칸을 한 칸인 듯 단언했다(#339 2-6).
    # With several cells tied the head says so (#339 2-6): five 90% cells read as one on 158.
    peak = min(grid.items(), key=lambda kv: (-round(kv[1][0], 6), kv[0][0], kv[0][1]))
    ties = sum(1 for v, _ in grid.values() if round(v, 6) == round(peak[1][0], 6))
    tie_said = f" (동률 {ties}칸 중 첫째)" if ties > 1 else ""
    # 168칸이 다 차지 않았으면 몇 칸에 값이 있는지 적는다 -- 고른 키("값이 한 점이라도 있는 첫 키")가 듬성하면 칸이 비고,
    # 빈 표를 "부하 없음" 으로 읽을 수 있었다(#992 2번, R989 P3-1).
    # Say how many of the 168 cells hold a value when not all do: a sparse first key left cells empty, readable as no load.
    # 한 칸 모자람은 경계 정렬로 보통이다(vmotion 의 결손 판정과 같은 까닭 -- 정시가 아닌 때의 1주는 167칸, R1000 P3-2).
    # One cell short is the usual boundary alignment (a 1-week grid asked off the hour has 167 -- R1000 P3-2).
    filled = len(grid)
    # 이번 주의 빈 칸은 대개 아직 오지 않은 요일이다. / In this week's grid a blank is mostly a day still to come.
    blank = "아직 안 온 시간이거나 모름, 0 이 아님" if week_said(request, target) == weekspan.THIS else "0 이 아니라 모름"
    filled_said = f", 168칸 중 {filled}칸에 값(빈 칸은 {blank})" if filled < 167 else ""
    head = (f"{picked['name']} {label} 히트맵(heatmap) -- {said}({slowdown.kst(begin)[:5]}~{slowdown.kst(end - 1)[:5]} KST) "
            f"요일×시 평균(%), 1시간 롤업, 칸당 표본 {min(ns)}~{max(ns)}개{{filled}}. "
            f"가장 높은 칸: {DAYS[peak[0][0]]} {peak[0][1]:02d}시 {peak[1][0]:.0f}%{tie_said}. "
            f"색: {glyphs()[0]}<50 {glyphs()[1]}50~80 {glyphs()[2]}80~95 {glyphs()[3]}≥95"
            + (f". 휴일 처리(holidays, 요일 열에 포함): {', '.join(hol_days)}" if hol_days else "") + "."
            )
    # 접은 표의 단에서는 안내 문구를 머리줄에서 뺀다(칩이 안내한다) -- 머리줄이 길어져 긴 이름의 표가 상한 1,000 에서
    # 한 단 내려가 사라졌다(독립 재QA 611-R3-2).
    # The folded rungs drop the guide from the head (the chips carry it): the longer head cost long names their table
    # at a 1,000 cap (re-QA 611-R3-2).
    # 칸 수 구절은 접지 않은 표의 머리줄에만 -- 접는 단의 머리줄(bare)에 넣었더니 상한 1,000 에서 듬성한 표 149개가 머리줄만 남았고
    # (R1000 P2), 접은 칸은 빈 시간을 보이지 않아 "빈 칸" 이 표와 맞지 않았다(P3-1). 접는 단은 끝에서 짧은 꼴을 자리가 있을 때만 넣는다.
    # The cell count goes in the unfolded head only: in the folded rungs' head (bare) it cost 149 sparse tables at a 1,000
    # cap (R1000 P2), and a folded cell shows no blank hour (P3-1). The folded rungs get a short form at the end if it fits.
    hours = timeofday.time_mask(request)
    if hours is not None and hours[1] is not None and len(hours[1]) < 24:
        # "매일 9시~18시 히트맵": 24시간을 다 그리면서 그 말을 버렸다. / All 24 hours were drawn and the words dropped in silence.
        head += f" 시간대 '{hours[0]}' 은(는) 거르지 않음(all hours drawn)."
    elif hours is None and timeofday.CLOCKS.search(request):
        # 날을 말하지 않은 "9시부터 18시까지 히트맵" 도 같다. / The same with no day said.
        head += f" 시간대 '{timeofday.CLOCKS.search(request).group(0).strip()}' 은(는) 거르지 않음(all hours drawn)."
    bare = head.replace("{filled}", "")
    head = head.replace("{filled}", filled_said) + " " + GUIDE
    mode = mode_of(request)
    body = {"mermaid": lambda: mermaid(grid), "html": lambda: html(grid, f"{picked['name']} {label}"),
            "table": lambda: table(grid)}[mode]()
    reply = head + "\n\n" + body + "\n\n" + caption(mode, weeks, said=said)
    other = "메모리" if which == "cpu" else "CPU"
    out = {"status": "ok", "ok": True, "reply": reply,
           "data": {"target": picked["name"], "statKey": key, "weeks": weeks,
                    "peak": {"weekday": DAYS[peak[0][0]], "hour": peak[0][1], "value": round(peak[1][0], 1)}},
           "note": ("Print `reply` as is -- the head line, the whole 24-row table with the emoji in each cell "
                    "(or the ```mermaid / ```html block verbatim) and the ※ 읽는 법 line under it. Do not summarise it into prose."),
           "used": {"op_id": "post_suite_api_api_resources_stats_query", "resource": picked["name"],
                    "resolved_kind": picked["kind"], "statKey": key, "points": len(pts)},
           # 칩은 고를 수 있는 다른 두 기간과 다른 지표 -- 기간이 셋뿐임을 답마다 보인다(관리자 11-13).
           # The chips are the two other periods and the other metric: every answer shows that there are three.
           "next": period_chips(picked["name"], word, weeks) + [f"{picked['name']} {other} 히트맵"]}
    from .tools import wire_len
    if mode != "table" and wire_len(out) > cap:
        # 격자 그림이 상한을 넘으면 표로 (mermaid 는 약 2,900자, html 약 1,400자). / Past the cap the table is the answer.
        out["reply"] = head + "\n\n" + table(grid) + "\n\n" + caption("table", weeks, said=said)
        out["used"]["heatmap_mode"] = f"{mode} -> table (over cap)"
    else:
        out["used"]["heatmap_mode"] = mode
    # 표 모드엔 상한 검사가 없어 배포 상한(env 템플릿 1,500)에서 wire 2,066 이 그대로 나갔다(#338) --
    # 규칙 5(wire_len 계약) 위반. 사다리: data 제거 -> 24행을 2시간 평균 12행으로 접기 -> 표 없이
    # 머리줄만(가장 높은 칸·기간·표본은 머리줄이 이미 말한다).
    # The table mode shipped past the cap unchecked (#338), breaking rule 5. The ladder: drop data,
    # fold the 24 rows into 12 two-hour means, then the head line alone -- the peak lives in the head.
    if wire_len(out) > cap:
        out.pop("data", None)
    # 단 이름은 이어 붙이지 않고 마지막 단만 -- 단이 늘자 used 가 길어져 머리줄만 단이 700 을 넘었다(#391 M6 QA).
    # Only the last rung is named: with more rungs the appended trail pushed the head-only rung past 700.
    base = out["used"]["heatmap_mode"]
    # 12행 다음에 6행(4시간) 단 -- 상한 1,000 에서는 12행(≈1,460)과 머리줄만(≈650) 사이에 단이 없어 늘 표가 없었다(#391 M6).
    # A 6-row (4-hour) rung after the 12 rows: at a 1,000 cap there was no rung between ~1,460 and ~650 (#391 M6).
    for step in (2, 4):
        if wire_len(out) <= cap:
            break
        rows = 24 // step
        out["reply"] = bare + "\n\n" + table(fold(grid, step), step=step) + "\n\n" + caption("table", weeks, folded=step, said=said)
        out["note"] = (f"Print `reply` as is -- the head line, the {rows}-row folded table with the emoji in each "
                       "cell and the ※ line. Do not summarise.")
        out["used"]["heatmap_mode"] = f"{base} -> folded {rows} rows (over cap)"
    if wire_len(out) > cap:
        # 요일까지 평일·주말 두 열로 -- 6행 표도 1,000 에 안 들어갔다(≈1,190, #391 M6).
        # Weekdays folded into weekday/weekend too: the 6-row table still missed a 1,000 cap (#391 M6).
        out["reply"] = (bare + "\n\n" + week_table(fold(fold_week(grid), 4), 4) + "\n\n" + CAPTION_MARK
                        + "읽는 법: 상한에 맞춰 평일·주말과 4시간으로 접음 -- 칸은 그 요일·시간 중 가장 높은 "
                        "요일·1시간의 값(그 시간 내내가 아님), 색은 위 구간.").replace("요일 열에 포함", "평일 열에 포함")
        out["note"] = "Print `reply` as is -- the head line, the 6-row weekday/weekend table and the ※ line."
        out["used"]["heatmap_mode"] = f"{base} -> weekday/weekend 6 rows (over cap)"
    if filled_said and out["reply"].startswith(bare) and wire_len(out) <= cap:
        short = bare.replace(f"칸당 표본 {min(ns)}~{max(ns)}개", f"칸당 표본 {min(ns)}~{max(ns)}개, 값 있는 1시간 칸 {filled}/168", 1)
        tried = dict(out, reply=short + out["reply"][len(bare):])
        if wire_len(tried) <= cap:
            out["reply"] = tried["reply"]
    if wire_len(out) > cap:
        out["reply"] = bare + "\n\n(표가 상한에 들어가지 않아 생략했습니다 -- 가장 높은 칸은 첫 줄에 있습니다.)"
        out["note"] = "Print `reply` as is."
        out["used"]["heatmap_mode"] = f"{base} -> head only (over cap)"
    if wire_len(out) > cap:
        # 끝 단도 넘으면(긴 이름·휴일 목록·종류 줄 -- 상한 700 에서 706·709, #658 O-33, QA R693-1) 머리줄은 두고 used 의 덧말,
        # 그다음 칩을 뒤에서부터 던다. 문장을 막지 않는다. / The last rung over too (long names, the holiday list, the kind
        # line): the head stays; used's extras go, then the chips from the end. No sentence is refused.
        out["used"].pop("points", None)
        out["used"].pop("op_id", None)
        out["used"]["heatmap_mode"] = "head only (over cap)"
        slowdown.tighten(out, cap)
    return slowdown.noted(out, kind_note)
