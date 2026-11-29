"""vmotion.py -- "ks-mgmt-cl01 vMotion 몇 번 했어?" / "esx08 지난 7일 vMotion 횟수" / "vMotion 추이" (이슈 #767 O-48, 2026-11-27 B).

main 은 이 문장들에 no_match 였고, "ks-mgmt-cl01 vMotion 추이" 는 지표 경로가 클러스터의 기본 지표(CPU 사용률)로 답했다 --
vMotion 을 물었는데 CPU 표가 나가는 조용히 틀린 답(규칙 1). 관리자 결정(11-22): vMotion 은 vCenter 와 Operations 에서 취합하되
실패한 작업·사유는 vCenter(#777), **횟수·추세는 Operations** 가 맡는다. 이 모듈이 그 Operations 몫이고, 게이트웨이가 둘을 합치는
것(#768 G-68)은 GA 뒤 관리자 몫이다.

받는 문장은 좁다(관리자 11-27: "받는 문장이 넓으면 1회차 리뷰에 걸린다"): vMotion 낱말 + 횟수·추이 낱말이 있고, 그 밖의 낱말이 모두
허용 목록(기간 꼴·객체 이름·클러스터/호스트·전체/모든·묻는 말과 조사·아는 영어 낱말)에 들 때만(asks, 관리자 QA 2회차). 실패 사유·네트워크·
MTU·방법·설정·알림·취소·허용·정상 범위·호스트마다 같은 모르는 낱말이 하나라도 있으면 main 그대로다.

지표(158, VCF Operations 9.1, 11-27 statkeys 직접 조회 -- #767 O-48 ① 보고):
  클러스터  summary|number_vmotion (Summary|Number of vMotions), summary|number_drs_vmotion (Summary|DRS Initiated vMotion Count),
            vmop|vmotion|total_failures (Number of VM Operations|vMotion|vMotion Failures)
  호스트    summary|number_vmotion, vmop|vmotion|total_failures (DRS 수는 클러스터에만 있다)
값은 5분마다 센 수라 기간의 합(rollUpType SUM)으로 읽는다. 90일 SUM 이 클러스터 106회·성공 이벤트 108회·실패 9회로 서로 비슷했다
(세는 기준이 달라 꼭 같지는 않다 -- KB 446712). Operations 화면(클러스터 DRS·리소스 탭)의 값과는 아직 대조하지 못했다(159 몫) --
답에 "미대조" 라고 적는다. 못 읽은 지표는 0 이 아니라 "확인 못 함" 이고, 읽어서 0 이면 "0회(이 기간에 vMotion 없음)" 이다.

Main answered these with no_match, and "ks-mgmt-cl01 vMotion 추이" with the cluster's default metric (CPU usage) -- a quietly
wrong table (rule 1). Admin decision (11-22): vMotion is gathered from vCenter and Operations; failed tasks and their reasons
are vCenter's (#777), **counts and trends are Operations'**. This module is that share; the gateway join (#768 G-68) is the
admin's after GA. The accepted sentences are narrow on purpose (admin 11-27): a vMotion word plus a count/trend word, and
every other word on the allow list (period shapes, object names, cluster / host, all / every, asking words and particles, known
English words -- asks, admin QA round 2); one unknown word (failure reason, network, MTU, how-to, cancel, allowed, normal range,
per host …) leaves the sentence on main. Keys were read on 158 (9.1 statkeys, 11-27): clusters carry the
vMotion count, the DRS-initiated count and the failure count; hosts the first and the last. Values are per-5-minute counts,
read as the period's SUM. The Operations UI value has not been compared yet (159): the answer says "unverified". An unread
key is "확인 못 함", never 0; a read 0 is "0회(이 기간에 vMotion 없음)".
"""
from __future__ import annotations

import datetime as _dt
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from . import slowdown
from .timeofday import KST

N_VMOTION = "summary|number_vmotion"
N_DRS = "summary|number_drs_vmotion"
N_FAIL = "vmop|vmotion|total_failures"
CLUSTER = "ClusterComputeResource"
HOST = "HostSystem"
KINDS = (CLUSTER, HOST)
# (statKey, 표 이름, 그 키가 있는 종류) / (statKey, label, kinds that carry it)
KEYS: List[Tuple[str, str, Tuple[str, ...]]] = [
    (N_VMOTION, "vMotion", KINDS),
    (N_DRS, "DRS vMotion", (CLUSTER,)),
    (N_FAIL, "vMotion 실패(failures)", KINDS),
]
_WHAT = {N_VMOTION: "vMotion", N_DRS: "DRS vMotion", N_FAIL: "vMotion 실패"}
# "DRS vMotion 횟수" 를 물으면 첫 줄에 DRS 수도 적는다 -- 첫 줄이 전체 수뿐이라 모델이 56회를 DRS 수로 옮겼다(QA 4차). / DRS asked: line one carries the DRS count too.
_DRS_SAID = re.compile(r"(?<![A-Za-z])drs(?![A-Za-z])", re.I)
DEFAULT_DAYS = 7
HOUR_MS = 3600000
DAY_MS = 86400000
# 1시간 합계는 31일까지(744점) -- 응답의 목록은 1000개에서 잘린다(api_client.redact). 그 위는 서버의 1일 합계.
# Hourly sums up to 31 days (744 points): lists are cut at 1000 (api_client.redact). Longer periods take the server's daily sum.
HOURLY_MAX_MS = 31 * DAY_MS
OP = "post_suite_api_api_resources_stats_query"

# 낱말 전체가 vMotion 일 때만 -- "vmotion-test01 CPU 사용률" 의 vmotion-test01 은 객체 이름이다(alert_checks._vmotion_before_mtu 와 같은 경계).
# The whole word only: vmotion-test01 in "vmotion-test01 CPU 사용률" is an object name (same edge as alert_checks).
_WORD = re.compile(r"(?<![A-Za-z0-9_-])(?:vmotions?|브이모션)(?![A-Za-z0-9_-])", re.I)
# 경계는 영문·숫자만: 파이썬 `\w` 는 한글을 품어 "vMotion은 몇 번"·"브이모션이 몇 번" 의 조사가 낱말을 가렸다(QA 1회차 4번) -- 모델은 "vMotion은" 으로 자주 쓴다.
# ASCII edges only: Python's `\w` includes Hangul, so the particle in "vMotion은 몇 번" hid the word (QA round 1, item 4).
# 횟수·추이 낱말. "vMotion 했어?"·"vMotion 상태" 처럼 수를 묻지 않는 문장은 받지 않는다(main 그대로).
# Count / trend words. "vMotion 했어?" or "vMotion 상태", which ask no count, are not taken (as on main).
# 횟수 낱말은 수를 묻는 것만이다(관리자 QA Q820-1): "발생·있었·일어났·times" 를 넣었더니 "vMotion 오류 발생했어?"(main 의 알림 답)·"vMotion times out"·
# "vMotion 발생한 VM 보여줘" 가 횟수 표로 답했다. "vMotion 몇 번 발생했어" 는 "몇 번" 으로 받는다.
# Count words ask for a number only (admin QA Q820-1): with "발생·있었·일어났·times" in, "vMotion 오류 발생했어?" (main's alert answer),
# "vMotion times out" and "vMotion 발생한 VM 보여줘" got the count table. "vMotion 몇 번 발생했어" is still taken on "몇 번".
_COUNT = re.compile(r"몇\s*번|몇\s*회|몇\s*건|몇\s*차례|(?:(?<![가-힣])(?:한|된)\s*)?횟수|회수|건수|(?:vmotions?|브이모션)\s*개수|(?<![\w-])counts?(?![\w-])|how\s+many|number\s+of"
                    r"|추이|추세|(?<![\w-])trends?(?![\w-])|일별|날짜별|daily", re.I)
_TREND = re.compile(r"추이|추세|(?<![\w-])trends?(?![\w-])|일별|날짜별|daily", re.I)
# ---------------------------------------------------------------------------------------------------------------------------
# 받는 문장의 판정은 허용 목록이다(관리자 QA 2회차 11-27, Q820b-1·Q820-1·Q820-3 의 한 뿌리). 1회차까지는 금지 낱말 목록(_NOT_OURS)과
# 이름 사전(_KNOWN_ASCII)이었는데 한쪽을 막으면 다른 쪽이 샜다: "vMotion 취소 횟수"·"vMotion 허용 횟수"·"호스트마다 vMotion 몇 번" 은
# 받아 전체 합계로 답했고(새는 쪽), "지난 7일 클러스터 vMotion 횟수"·"how many vMotions yesterday"·"VMware vMotion 횟수" 는 사전 밖
# 낱말을 이름으로 읽어 되물었다(막는 쪽). 그래서 뒤집는다: 문장에서 vMotion 낱말·횟수 낱말·객체 이름·기간 꼴·종류·범위 낱말·아는 영어
# 낱말을 뗀 뒤 남은 글자가 모두 묻는 말·조사의 음절일 때만 받는다. 모르는 낱말이 하나라도 남으면 main 그대로(no_match) -- 되묻지도
# 합계로 답하지도 않는다. 게이트웨이 handover._urgent_alert_action·eos_words_only 와 같은 방식이다.
# Whether a sentence is taken is an allow list (admin QA round 2, 11-27 -- the one root of Q820b-1, Q820-1 and Q820-3). Up to round 1
# it was a deny list (_NOT_OURS) plus a name vocabulary (_KNOWN_ASCII), and closing one side opened the other: "vMotion 취소 횟수",
# "vMotion 허용 횟수", "호스트마다 vMotion 몇 번" were taken and answered with the all-cluster total, while "지난 7일 클러스터 vMotion
# 횟수", "how many vMotions yesterday", "VMware vMotion 횟수" had an out-of-vocabulary word read as a name and were asked back. So it
# is turned around: strip the vMotion word, the count word, object names, period shapes, kind / scope words and known English words,
# and take the sentence only if every character left is an asking syllable or a particle. One unknown word leaves it on main
# (no_match) -- no ask-back, no total. The gateway's handover._urgent_alert_action and eos_words_only work the same way.
# ---------------------------------------------------------------------------------------------------------------------------
# 기간 꼴: Operations 의 기간 읽기(_read_time_range)가 읽는 낱말과 "N일 전부터"(period_of). 수 뒤의 단위, 날짜, 시각, 때 낱말.
# "요즘"·"현재"·"지금"·"지난번"·"하루에" 는 기간 읽기가 모르는 말이라 넣지 않는다 -- 넣으면 기본 7일이 그 말의 답으로 나간다(올해·분기·작년·요일은 읽는다, QA 4차).
# Period shapes: what _read_time_range reads, plus "N days ago" (period_of). "요즘", "현재", "지금", "지난번", "하루에" are not read by the
# period reader and are left out -- with them in, the default 7 days would answer for those words (올해, 분기, 작년, weekdays are read; QA 4th pass).
# 때 낱말(오전·밤·새벽…)은 시각이나 날 낱말과 붙었을 때만이다("어제 오후 6시부터", "어제 밤") -- 홀로 쓴 "오전에 vMotion 몇 번" 은 기간 읽기가 읽지
# 못해 기본 7일이 그 말의 답으로 나갔다(QA 서브에이전트 3회차 6번). "하루에 몇 번" 은 평균 질문, "지난번" 은 때가 아니다.
# Time-of-day words only next to a clock or a day word: alone, "오전에 vMotion 몇 번" fell to the default 7 days (QA subagent, item 6).
# (#820 admin QA round 3, Q820c-1) No clock and no night words: the period reader reads "10/26 09:00~18:00" as one hour,
# "어젯밤 2시~3시" as 18:00~09:00 and "어제 밤 2시~3시" as the afternoon, and the answer called that window "요청한 기간"
# with a wrong count or "0회(이 기간에 vMotion 없음)". Those sentences are main's again (no_match).
_PERIOD = re.compile(
    r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}|(?:오늘|어제)\s*하루"
    r"|작년|올해|(?:지난|이번|전)\s*분기|상반기|하반기|반년|(?:두|세|네)\s*(?:달|주|시간)|[월화수목금토일]요일"
    r"|\d+\s*(?:주일|일|시간|분|주|개월|달|년|월)(?:\s*(?:간|동안|이내|치|째))?"
    r"|(?<!지)(?:지난|저번|이번|금)\s*(?:주|달|월(?!요일))|전주|전월|(?<!지)지난주|(?<!지)지난달|이번주|요번주|이번달|금주|금월|그저께|그제|어제|오늘|최근|(?<!지)지난(?!번)"
    r"|(?:일주일|이틀|사흘|한\s*주|한\s*달|한\s*시간)(?:\s*(?:간|동안))?"
    r"|\d+\s*(?:days?|hours?|weeks?|months?|minutes?|years?)(?![a-z])"
    r"|(?:지금|현재)\s*까지|동안|이내|사이|전부터|이후|이래|부터|까지|기간", re.I)
# 기간 읽기가 꼭 읽어야 하는 때 낱말(최근·지난·부터·까지 같은 느슨한 말은 빼고). 이것이 있는데 _parse_time_range 가 못 읽으면 기본 7일로 답하지 않고
# 거절한다 -- "ks-mgmt-cl01 vMotion 횟수 20일부터 25일까지" 가 날짜를 버리고 7일 합계로 나갔다(QA 서브에이전트 3회차 6번, 규칙 1).
# Time words the period reader must read (not the loose 최근·지난·부터·까지): with one present and _parse_time_range reading nothing, the
# answer refuses instead of the default 7 days -- "… 20일부터 25일까지" dropped the dates and gave a 7-day sum (QA subagent, item 6; rule 1).
_TIME_SAID = re.compile(
    r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}|\d{1,2}:\d{2}|(?:오늘|어제)\s*하루|\d+\s*(?:주일|일|시간|시|분|주|개월|달|년|월)|(?<!\d)(?:19|20)\d{2}(?!\d)"
    r"|작년|올해|(?:지난|이번|전)\s*분기|상반기|하반기|반년|(?:두|세|네)\s*(?:달|주|시간)|[월화수목금토일]요일"
    r"|(?<!지)(?:지난|저번|이번|금)\s*(?:주|달|월(?!요일))|전주|전월|(?<!지)지난주|(?<!지)지난달|이번주|요번주|이번달|금주|금월|어젯밤|그저께|그제|어제|오늘"
    r"|이틀|사흘|일주일|한\s*주|한\s*달|한\s*시간|오전|오후|아침|저녁|밤|새벽|자정|정오"
    r"|(?<![a-z])(?:yesterday|today|last\s+\w+|past(?:\s+\w+)?|this\s+(?:week|month|year)|\d+\s*(?:days?|hours?|weeks?|months?))(?![a-z])", re.I)
# 종류·범위 낱말: 클러스터·호스트(대상 없으면 answer() 가 클러스터마다 답한다), 전체·모든. / Kind and scope words.
# "각" 은 낱말 하나일 때만 -- 부분 매치는 "시각" 의 각을 지워 "몇 번 했는지 시각이랑 같이" 가 합계로 답했다(QA 서브에이전트 3회차 5번).
# "각" only as a word of its own: a partial match erased it from "시각" and "… 시각이랑 같이" was answered with the total (QA subagent, item 5).
_KIND_SCOPE = re.compile(r"클러스터|호스트|전체적|전체|모두|모든|전부|(?<![가-힣])각(?![가-힣])|합계|총합|총계|총|합산|합쳐")
# 묻는 낱말(통째로): 알려줘·보여줘·정리해줘 류. 음절 집합(_ASKING_SYLLABLES)에 들지 않는 글자(려·리·약…)가 있어 낱말로 뗀다.
# Asking words as wholes -- their letters (려, 리, 약 …) are not asking syllables, so they are stripped as words.
# 2차 QA 서브에이전트(11-27)가 main 으로 떨어졌다고 짚은 평범한 표현을 낱말로 뗀다: 정도·쯤·대략, "몇 번 한 거야", 어때·얼마나 돼·얼마야, "보고 싶어"(보고서는 아님),
# "에 대한·쪽", 수행·파악·공유·카운트·바랍니다·요청·통틀어·합해서·전달. 음절에는 하·인·한·되·돼 가 없어("이하"·"0 인"·"한도"·"몇 번까지 돼" 가 합계로 답했다) 낱말로만 받는다.
# Ordinary phrasings the 2nd QA pass found fallen to main are stripped as words. The syllables deliberately lack 하·인·한·되·돼 ("10회 이하",
# "0 인 클러스터", "한도", "몇 번까지 돼" answered with the total), so these shapes are taken as whole words only.
_ASKING_WORDS = re.compile(r"알려|보여|말해|정리|요약|조회|집계|통계|확인|체크|뽑아|출력|표시|표로|그래프|차트|세어|세줘|셀|궁금한|궁금|부탁|주실|주세요|주십시오|주시기|주시면|주시|좀|혹시"
                           r"|(?:발생|수행|실행|진행)한|일어난|발생|일어|있었|했|(?:얼마나|어떻게)\s*(?:돼|되나요|되죠|되는지)|어때|얼마야|얼마|뭐야|이야|한\s*거야|한거야|된\s*거|한\s*번(?!\s*에)|거야|인가요|인지|한지|하는|합니다|합니까|습니까"
                           r"|줄래|줄\s*수|싶|보고(?!서)|정도|쯤|대략|에\s*대한|대한|쪽|수행된|수행|파악|공유|카운트|바랍니다|요청|드립니다|통틀어|합해서|전달\s*(?:해|부탁|요청)|가\s*한(?![가-힣])"
                           # 3차 QA 서브에이전트: 추이 문장에 "확인하고 싶어"·"어떻게 되나요" 같은 어미가 붙자 main 의 CPU 표(이 PR 이 고치는 조용히 틀린 답)로 떨어졌다. 어미와
                           # 운영 명사(현황·정보·이력·기록·내역·결과·데이터·값·수치·실행·진행·작업·동작·처리·누적·서버)는 낱말로 받는다 -- 음절 하·되 는 여전히 없다(한도·되나).
                           # 3rd QA pass: with an ending like "확인하고 싶어" or "어떻게 되나요" a trend sentence fell to main's CPU table (the quietly wrong answer
                           # this PR fixes). Endings and operations nouns are whole words here; the syllables 하·되 stay out (한도, 되나).
                           r"|하고|하네|하자|하세요|하십시오|하십|해보자|되었|됐나요|실행|진행|돌았|작업|동작|처리|누적|현황|정보|이력|기록|내역|결과|데이터|수치"
                           r"|(?<![가-힣])값|좋겠|감사하겠|주라|줘라|서버|어떤지|어떤가요|어떻게|드려요|살펴|이루어(?:진|졌)|돌렸|나왔|나와")
# 묻는 말·조사의 음절. 이 밖의 글자가 하나라도 남으면 모르는 낱말이다(안·취·소·허·용·정·상·마·권·갑 … 은 없다).
# Asking / particle syllables; any other character left is an unknown word (안, 취, 소, 허, 용, 정, 상, 마, 권, 갑 … are not here).
# 없는 음절(의도): 한·되·돼·된(한도·몇 번까지 돼·되나 -- 한도 질문, QA 3회차 3번), 줄(줄었어 -- 추세 비교, 4번; "줄래·줄 수" 는 낱말로 뗀다), 시(시각·몇 시에, 5번),
# 안·취소·허용·정상·마·권·갑(관리자 Q820-1). 있는 음절은 조사·어미·묻는 말이다.
# Deliberately absent: 한·되·돼·된 (limit questions, QA item 3), 줄 (trend comparison, item 4; 줄래/줄 수 are stripped as words), 시 (clock, item 5),
# 안·취소·허용·정상·마·권·갑 (admin Q820-1). What is here is particles, endings and asking words.
_ASKING_SYLLABLES = frozenset("줘주세요겠어나니냐지는을를이가의에서도로으은와과랑거건데예습니다요봐래수했됐었던든것아해음임까죠네구군만났뭔고들알"
                              "뭐무엇몇번회좀볼게있는했였")
# 아는 영어 낱말: 횟수·기간·종류·제품·묻는 말. "per"·"vm"·"list" 는 없다 -- VM 당·호스트별 묶음과 목록은 횟수 합계가 답이 아니다.
# Known English words: count, period, kind, product and asking words. No "per", "vm", "list": per-object groupings and lists are no count sum.
_KNOWN_EN = frozenset(
    "drs how many times count counts number of trend trends daily total sum "
    "last past recent recently yesterday today so far ago until till over across during within in on at for from to "
    "week weeks day days hour hours month months year kst utc "
    "cluster clusters host hosts esxi esx vsan all whole entire "
    "vmware vsphere vcenter vrops operations ops vcf aria "
    "can could would you please show me give tell us what is are was were did do does done happen happened happens occur occurred "
    "performed there any been have has had get see know i we our my it this that these those the and or with about".split())
# "클러스터·호스트" 바로 앞의 영문 낱말은 이름일 수 있다("Production 클러스터 vMotion 횟수"): 허용 목록의 대상 토큰으로 치고, answer() 가
# 객체 이름으로 읽지 못하면 되묻는다(_unread_name). / An ASCII word right before the kind word may be a name: a target token here, asked back in answer().
_ASCII_BEFORE_KIND = re.compile(r"(?<![A-Za-z0-9_.-])([A-Za-z][A-Za-z0-9_]*)\s*(?:클러스터|호스트|clusters?|hosts?)(?![A-Za-z])", re.I)


def _name_before_kind(text: str) -> str:
    """"클러스터/호스트" 바로 앞의 영문 낱말 가운데 이름 꼴인 것: 아는 영어 낱말이 아니고 대문자로 시작하거나 숫자가 있다("Production", "Prod2").
    소문자 보통 낱말("per host", "management cluster")은 이름이 아니라 모르는 낱말이다 -- "per" 가 이름으로 읽혀 되물었다(QA 서브에이전트 3회차 1번).
    The ASCII word right before the kind word when it looks like a name: not a known English word, and capitalised or carrying a digit.
    A lower-case common word ("per host") is an unknown word, not a name -- "per" was asked back as a name (QA subagent, item 1)."""
    for m in _ASCII_BEFORE_KIND.finditer(text or ""):
        word = m.group(1)
        if word.lower() in _KNOWN_EN or _WORD.fullmatch(word) or _COUNT.fullmatch(word):
            continue
        if not (word[0].isupper() or re.search(r"\d", word)):
            continue
        return word
    return ""


def _left_over(text: str, name: str = "") -> str:
    """허용 목록을 뗀 나머지(공백 없이). 비어 있으면 받는 문장이다. / What the allow list leaves (no spaces); empty means taken."""
    rest = text or ""
    if name:
        rest = rest.replace(name, " ")
    for tok in slowdown._object_tokens(rest):
        rest = rest.replace(tok, " ")
    before = _name_before_kind(rest)
    if before:
        rest = re.sub(r"(?<![A-Za-z0-9_.-])" + re.escape(before) + r"(?![A-Za-z0-9_.-])", " ", rest)
    # 점으로 이은 수("192.168.10.11", 버전 "9.0")는 기간도 이름 토큰도 아니다 -- 모르는 낱말로 남긴다. / A dotted number (IP, version) is neither a period nor a name: unknown.
    dotted = re.findall(r"\d+(?:\.\d+)+", rest)
    rest = re.sub(r"\d+(?:\.\d+)+", " ", rest)
    # 제품 낱말 뒤의 수("ESXi 8 호스트", "vSphere 8")는 버전 조건이다 -- 그 버전만의 수는 이 답에 없다(QA 4차). / A version after a product word is a filter: unknown.
    versioned = re.findall(r"(?<![A-Za-z])(?:esxi?|vsphere|vcenter|vcf|vrops|nsx)\s*\d+", rest, re.I)
    rest = re.sub(r"(?<![A-Za-z])(?:esxi?|vsphere|vcenter|vcf|vrops|nsx)\s*\d+", " ", rest, flags=re.I)
    rest = re.sub(r"(?<=[A-Za-z])'s(?![A-Za-z])", " ", rest)      # "What's the vMotion count": the 's is no word / not a word
    rest = _COUNT.sub(" ", rest)            # "vMotion 개수" 는 둘을 한 구절로 뗀다 -- vMotion 낱말을 먼저 떼면 "개수" 만 남는다 / the count phrase first
    rest = _WORD.sub(" ", rest)
    rest = _PERIOD.sub(" ", rest)
    rest = _KIND_SCOPE.sub(" ", rest)
    rest = _ASKING_WORDS.sub(" ", rest)
    words = list(dotted) + list(versioned)
    for w in re.findall(r"[A-Za-z]+|[^A-Za-z\s\W_]+", rest):
        if re.fullmatch(r"[A-Za-z]+", w):
            if w.lower() not in _KNOWN_EN:
                words.append(w)
        elif not all(ch in _ASKING_SYLLABLES for ch in w):
            words.append(w)
    return "".join(words)


def refuses(svc, request: str, name: str = "") -> Optional[Dict[str, Any]]:
    """이름 + 추이 낱말 + vMotion 낱말인데 허용 목록 밖 낱말이 있는 문장("ks-mgmt-cl01 vMotion 추이 그려줘"): main 으로 보내면 지표 경로가 클러스터의
    기본 지표(CPU 사용률) 표를 낸다 -- 이 모듈이 고치는 조용히 틀린 답 그대로다(QA 서브에이전트 3·4차: 어미·요청 동사 하나로 되살아났다). 낱말을 더 넣어
    막는 데는 끝이 없어, 그 꼴은 main 대신 못 읽은 낱말을 적어 거절한다(규칙 1: 틀린 답보다 거절). 횟수만 묻는 문장은 main 이 no_match 라 그대로 둔다.
    A named trend sentence with a vMotion word and a word outside the allow list: on main the metric path answers with the cluster's
    default metric (CPU usage) -- the quietly wrong table this module fixes (QA passes 3-4: one ending or verb brought it back). No word
    list closes that, so this shape is refused with the unread words instead of going to main (rule 1). Count-only sentences stay on main
    (no_match there)."""
    text = request or ""
    if not (_WORD.search(text) and _TREND.search(text) and slowdown._object_tokens(text)) or asks(text, name):
        return None
    if _names_a_metric(svc, text) or _OTHER_ROUTE.search(text):
        # "esx08 지난 24시간 CPU 사용률 추이 vMotion 이후"·"esx08 CPU 추이 vMotion 이후": 다른 지표의 추이에 vMotion 은 짐작이다 -- main 의 그 지표 답이 맞다
        # (test_kind_boundary_638, QA 5차 H-1). 알림·이벤트·관계·로그 낱말은 main 의 자기 경로가 답한다(QA 5차 M-2) -- 그 답은 CPU 표가 아니다.
        # Another metric's trend with vMotion as the hunch: main's answer for that metric is right (QA 5th pass H-1). Alert / event /
        # relationship / log words have their own routes on main (M-2) -- not the CPU table.
        return None
    left = _left_over(text, name)
    if not left:
        return None                 # 이름 둘·순위 낱말·장치 이름: main 은 no_match 다 -- "'' 부분을" 이 나갔다(QA 5차 M-1) / nothing to quote: main (no_match)
    target = slowdown.target_of(text, name)
    return svc._cannot_answer(f"vMotion trend sentence with words outside the allow list: {left!r}",
                              f"'{left}' 부분을 읽지 못해 vMotion 추이를 내지 않았습니다. \"{target} vMotion 추이\" 또는 "
                              f"\"{target} 지난 30일 vMotion 추이\" 처럼 물어 주세요(다른 지표 표로 대신 답하지 않습니다).")


# main 의 다른 경로가 답하는 낱말(알림·이벤트·관계·로그·느려짐·드롭·히트맵·방법): 그 답은 CPU 표가 아니라 거절로 가리지 않는다(QA 5차 M-2).
# Words main's other routes answer (alerts, events, relationships, logs, slowdown, drops, heat map, how-to): not hidden behind the refusal.
_OTHER_ROUTE = re.compile(r"알림|알람|경보|경고|(?<![a-z])alerts?(?![a-z])|(?<![a-z])alarms?(?![a-z])|이벤트|(?<![a-z])events?(?![a-z])|로그|(?<![a-z])logs?(?![a-z])"
                          r"|관계|relation|느려|(?<![a-z])slow|패킷|드롭|(?<![a-z])drops?(?![a-z])|히트맵|heatmap|방법|how\s+to|설정", re.I)
# 지표를 한 낱말로 말한 꼴("CPU 추이", "메모리 추이"): 표의 구절("cpu 사용률")만 보면 놓친다(QA 5차 H-1). / Bare metric words the table's phrases miss.
_BARE_METRIC = re.compile(r"(?<![a-z])(?:cpu|gpu|mem|memory|ram|disk|iops|latency|ready|swap|net|network|throughput)(?![a-z])"
                          r"|메모리|디스크|네트워크|지연|스왑|대역폭|처리량|트래픽|사용률|사용량", re.I)


def _names_a_metric(svc, text: str) -> bool:
    """문장이 지표 낱말 표(_STAT_KEYS)의 낱말이나 맨 지표 낱말(CPU·메모리…)을 말하는가. _detect_stat_key 는 낱말이 없어도 종류 기본값(CPU)을 돌려주므로
    쓸 수 없다 -- 그 기본값이 바로 "vMotion 추이" 가 CPU 표가 된 길이다. 영문 구절은 낱말 경계로 본다("already" 의 ready 가 지표로 읽혔다, QA 5차).
    Whether the sentence names a word of the metric table or a bare metric word; _detect_stat_key falls back to the kind default (CPU).
    ASCII phrases are matched on word edges ("already" read as ready, QA 5th pass)."""
    low = (text or "").lower()
    if _BARE_METRIC.search(low):
        return True
    ns = low.replace(" ", "")
    for w in getattr(svc, "_STAT_KEYS", {}):
        if _WORD.fullmatch(w):
            continue
        if re.fullmatch(r"[a-z0-9 |_.-]+", w):
            if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", low) or re.search(r"(?<![a-z])" + re.escape(w.replace(" ", "")) + r"(?![a-z])", ns):
                return True
        elif w in low or w.replace(" ", "") in ns:
            return True
    return False


def asks(request: str, name: str = "") -> bool:
    """vMotion 낱말 + 횟수·추이 낱말이 있고, 그 밖의 낱말이 모두 허용 목록(기간·대상·종류·범위·묻는 말·아는 영어)에 들 때만. 대상이 없어도
    True -- answer() 가 클러스터마다 답한다. 이름이 둘이면 받지 않는다(scope.py 도 둘은 거절한다, QA 1회차 3번).
    A vMotion word plus a count/trend word, and every other word on the allow list. True without a target too (answer() goes per
    cluster); two names are not taken (scope.py refuses two as well, QA round 1 item 3)."""
    text = request or ""
    if not _WORD.search(text) or not _COUNT.search(text):
        return False
    if slowdown._RANKED.search(text):
        return False                    # "vMotion 횟수 top5" -- top5 는 이름 토큰으로 읽혀 not_found 가 됐다(QA 3회차) / "top5" read as a name token
    if not name and len(slowdown._object_tokens(text)) > 1:
        return False
    return _left_over(text, name) == ""


# 기간을 둘 말한 문장("vMotion 횟수 지난 7일 지난 30일", "어제 vMotion 횟수 오늘 vMotion 횟수")은 한 창의 수가 두 기간의 답처럼 보인다(QA 6차 M-3) --
# 기간 읽기는 하나만 고른다. 이어 주는 말(부터·까지·~·사이)이 없이 때 낱말이 둘이면 되묻는 거절이다(히트맵 period_of 의 규칙 ②와 같은 뜻).
# Two periods in one sentence read as one window's count (QA 6th pass M-3): without a joining word (부터, 까지, ~, 사이) two time
# anchors are refused -- one period at a time (as the heat map's period_of does).
_ANCHOR = re.compile(r"(?<!지)지난주|이번주|요번주|(?<!지)지난달|이번달|어제|오늘|그저께|그제|(?<!지)(?:지난|최근)\s*\d+\s*(?:일|주|개월|달|시간|분)"
                     r"|(?<![a-z])(?:yesterday|today|(?:last|past)\s+(?:\d+\s+)?[a-z]+|this\s+(?:week|month|year))(?![a-z])", re.I)
_JOIN = re.compile(r"부터|까지|~|사이|(?<![가-힣])(?:와|과|랑|및|그리고|하고)(?![가-힣])|(?<![a-z])(?:to|until|till|between|and)(?![a-z])|\d+\s*(?:일|시간|분|주|개월|달)\s*(?:간|동안)", re.I)


def _two_periods(request: str) -> str:
    found: Dict[str, str] = {}
    for m in _ANCHOR.finditer(request or ""):
        found.setdefault(re.sub(r"\s+", "", m.group(0).lower()), m.group(0).strip())
    if set(found) <= {"그제", "그저께", "어제", "오늘"}:
        return ""                                 # "어제 오늘 vMotion 횟수": 이어진 날들은 기간 읽기가 한 창으로 읽는다(QA 7차 M-6) / adjacent days read as one window
    if len(found) >= 2 and not _JOIN.search(request or ""):
        return "·".join(found.values())          # 말한 그대로 인용 / quoted as said ("지난 7일·지난 30일")
    return ""


def _span_mismatch(text: str, span, now_ms: int) -> str:
    """말한 때와 기간 읽기가 읽은 창이 어긋나면 그 말을 돌려준다(거절 사유). 기간 읽기(main)는 요일·날 낱말로 끝나는 범위에서 끝을 버리고, "작년 10월" 을
    올해로, "어제 이후" 를 그 하루로 읽는다 -- 그 창을 "요청한 기간" 이라 적어 내면 조용히 틀린 수다(QA 5~7차). 네 가지 검사: (1) 시작만 말했는데(부터·이래·이후·from,
    끝말 없음) 읽은 끝이 지금이 아님, (2) 끝말(까지·to·사이)이 있는데 읽은 창이 꼭 하루(자정~자정)뿐, (3) 말한 길이("오늘까지 7일", "3일간")보다 읽은 창이 짧음,
    (4) 작년·지난해를 말했는데 읽은 시작이 올해. 모두 거절이고 기본 7일로 떨어지지 않는다.
    The time said against the window main's reader read; the reason to refuse when they disagree. The reader drops the end of a
    range that ends in a weekday / day word, reads "작년 10월" as this year and "어제 이후" as that one day -- labelled "requested
    period", that is a quietly wrong count (QA passes 5-7). Four checks: a start alone whose read end is not now; an end word with a
    window of exactly one day; a window shorter than the length said; last year said but this year read."""
    begin, end = span[0], span[1]
    said_start = re.search(r"([가-힣A-Za-z0-9./:-]+)\s*(?:부터|이래로|이래|이후로|이후)|(?<![a-z])from\s+(\S+)", text, re.I)
    said_end = re.search(r"(\S+)\s*까지|~\s*(\S+)|(?<![a-z])(?:until|till|to)\s+(\S+)|(\S+)\s*사이", text, re.I)
    said_len = re.search(r"(?:지난|최근|까지|부터)\s*(\d+)\s*(일|주|개월|달|시간)(?!\s*(?:까지|부터|에|의|~|-))|(\d+)\s*(일|주|개월|달|시간)\s*(?:간|동안)", text)
    clocked = bool(re.search(r"\d{1,2}\s*시(?!간)|자정|정오|\d{1,2}:\d{2}", text))
    # (0) 말한 날짜·달·해가 읽은 창의 경계(시작, 끝 직전)에 없으면 그 창이 아니다: "지난달 20일" 을 9월 전체로, "2025년 10월" 을 올해 10월로, "1월부터 6월까지" 를
    #     1월로, "10월 20일과 21일" 을 20일 하루로 읽었다(QA 8차 B-1~B-5). / Every day, month and year said must sit on a boundary of the window read.
    b = _dt.datetime.fromtimestamp(begin / 1000.0, KST)
    e = _dt.datetime.fromtimestamp((end - 1) / 1000.0, KST)
    e2 = _dt.datetime.fromtimestamp(end / 1000.0, KST)          # 시각을 말한 문장에서 자정 끝은 그 날도 경계다("20일 00:00부터 21일 00:00까지", QA 9차 M-2)
    now_dt = _dt.datetime.fromtimestamp(now_ms / 1000.0, KST)
    open_end = end >= now_ms - HOUR_MS
    plain = re.sub(r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}", lambda m: " ".join(f"{int(x)}{u}" for x, u in zip(m.group(0).replace("/", "-").split("-"), ("년", "월", "일")[-len(m.group(0).split("-") if "-" in m.group(0) else m.group(0).split("/")):])), text)
    years = {int(y) for y in re.findall(r"(?<!\d)(\d{4})\s*년", plain)}
    months = {int(x) for x in re.findall(r"(?<![\d])(\d{1,2})\s*월(?!\s*(?:간|동안|째|치))", plain)}
    days = {int(x) for x in re.findall(r"(?<![\d])(?<!지난\s)(?<!최근\s)(?<!지난)(?<!최근)(\d{1,2})\s*일(?!\s*(?:간|동안|전|이내|째|치|분|시간))", plain)}
    for said, at, cur in ((years, {b.year, e.year} | ({e2.year} if clocked else set()), now_dt.year),
                          (months, {b.month, e.month} | ({e2.month} if clocked else set()), now_dt.month),
                          (days, {b.day, e.day} | ({e2.day} if clocked else set()), now_dt.day)):
        missing = said - at
        if open_end:
            missing = {x for x in missing if x <= cur}       # "10월 20일부터 31일까지": 아직 오지 않은 끝은 지금까지로 잘린 창이다(QA 9차 M-1) / a future end is cut at now
        if missing:
            return next(m.group(0) for m in re.finditer(r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}|\d{1,4}\s*(?:년|월|일)", text)
                        if any(str(x) in m.group(0) for x in missing)) if any(str(x) in text for x in missing) else "·".join(f"{x}" for x in sorted(missing))
    # "9월 한 달": 그 달 전체인데 기간 읽기는 최근 30일을 읽었다(QA 8차 B-4). / "N월 한 달" is that calendar month, not the last 30 days.
    if re.search(r"\d{1,2}\s*월\s*(?:한\s*달|전체|내내)", text) and b.day != 1:
        return re.search(r"\d{1,2}\s*월\s*(?:한\s*달|전체|내내)", text).group(0)
    # 이어진 날 낱말이 둘인데 창이 하루뿐("어제와 그제" → 어제만, QA 8차 B-5) / two adjacent day words but a one-day window
    day_words = {w for w in ("그제", "그저께", "어제", "오늘") if w in text}
    if "그저께" in day_words and "그제" in day_words:
        day_words.discard("그제")
    if len(day_words) >= 2 and end - begin < (len(day_words) - 1) * DAY_MS + HOUR_MS             and not re.search(r"부터|까지|사이|~|\d+\s*시(?!간)|자정|정오|\d{1,2}:\d{2}", text):      # "어제 18시부터 오늘 9시 사이" 는 시각 범위 / a clock range is not two days
        return "·".join(w for w in ("그저께", "그제", "어제", "오늘") if w in day_words)
    # 시각 한 점("어제 오후 6시 vMotion 횟수"): 기간 읽기는 그때부터 지금까지로 읽는다 -- 묻지 않은 창(QA 8차 B-6). / A clock alone reads as "since then": refused.
    if re.search(r"\d{1,2}\s*시(?!간)|자정|정오|\d{1,2}:\d{2}", text) and not re.search(r"부터|이후|이래|까지|사이|~|-|(?<![a-z])(?:from|since|to|until|till|between)(?![a-z])", text, re.I):
        return re.search(r"(?:오전|오후|아침|저녁|밤|새벽)?\s*\d{1,2}\s*시(?!간)|자정|정오|\d{1,2}:\d{2}", text).group(0).strip()
    if said_start and not said_end and not said_len and end < now_ms - HOUR_MS:
        return said_start.group(0).strip()
    if said_end and end - begin == DAY_MS and begin == _day_start(begin):
        endw = next(g for g in said_end.groups() if g)
        # 끝말이 시각(0시·24시·자정·00:00)이면 자정~자정 하루는 말한 그대로다(QA 8차 A-1). / A clock end word makes the one-day window what was said.
        if not re.fullmatch(r"(?:지금|현재|오늘|today|now)\W*", endw) and not re.search(r"\d+\s*시|자정|정오|\d{1,2}:\d{2}", endw) or end <= now_ms - HOUR_MS and not re.search(r"\d+\s*시|자정|정오|\d{1,2}:\d{2}", endw):
            return f"{said_start.group(0).strip() + ' ' if said_start else ''}{said_end.group(0).strip()}"
    if said_len:
        n = int(said_len.group(1) or said_len.group(3))
        unit = {"일": DAY_MS, "주": 7 * DAY_MS, "개월": 30 * DAY_MS, "달": 30 * DAY_MS, "시간": HOUR_MS}[said_len.group(2) or said_len.group(4)]
        # 짧아도 길어도 그 길이가 아니다: "10월 20일 0시부터 48시간" 을 기간 읽기가 지금까지(7.5일)로 읽었다(QA 9차 H-1). / Shorter or longer than said: refused.
        if not 0.9 * n * unit <= end - begin <= 1.1 * n * unit + HOUR_MS:
            return said_len.group(0).strip()
    # 끝말이 자정·0시·24시·00:00 인데 읽은 끝이 자정이 아니면("오늘 자정까지" → 지금) 그 창이 아니다(QA 9차 M-3). / A midnight end word with a non-midnight end: refused.
    if said_end:
        endw = next(g for g in said_end.groups() if g)
        if re.search(r"자정|(?<!\d)0\s*시|24\s*시|00:00", endw) and end != _day_start(end):
            return said_end.group(0).strip()
    if re.search(r"작년|지난해|전년", text) and _dt.datetime.fromtimestamp(begin / 1000.0, KST).year >= _dt.datetime.fromtimestamp(now_ms / 1000.0, KST).year:
        return re.search(r"작년|지난해|전년", text).group(0)
    return ""


def period_of(svc, request: str, now_ms: int) -> Tuple[int, int, str]:
    """(begin, end, 표시 문구). "N일 전부터" 는 여기서, 다른 기간은 _parse_time_range(못 읽은 기간은 query() 가 먼저 거절한다),
    없으면 지난 7일 -- 랩에서 24시간 안의 vMotion 은 대개 0 이라 하루는 너무 짧고, 추이 기본(TREND_DEFAULT_DAYS)과 같다.
    (begin, end, label): "N days ago" here, other periods via _parse_time_range, else the last 7 days -- a day is mostly 0
    in the lab and 7 is the trend default."""
    m = slowdown._AGO.search(request or "")
    if m:
        n, unit = int(m.group(1)), m.group(2)
        begin = now_ms - n * {"일": DAY_MS, "시간": HOUR_MS, "분": 60000}[unit]
        tail = (request or "")[m.end():]
        if re.search(r"까지|어제|그제|그저께|지난주|(?<![가-힣])\d+\s*(?:일|시간|분|주|개월|달)\s*(?:간|동안)", tail) and not re.search(r"(?:지금|현재|오늘)\s*까지", tail):
            # "5일 전부터 3일간"·"10일 전부터 어제까지": 이 분기는 끝을 지금으로 두므로 그 창을 읽지 못한다 -- 5일 합계가 3일 창의 수로 읽혔다(QA 6차 M-1). 거절.
            # "5 days ago for 3 days" / "from 10 days ago until yesterday": this branch ends at now and cannot read that window (QA 6th pass M-1).
            end_said = re.search(r"\S+\s*까지|어제|그제|그저께|지난주|\d+\s*(?:일|시간|분|주|개월|달)\s*(?:간|동안)", tail)
            return None, None, f"{m.group(0)} {end_said.group(0).strip()}"
        if not svc._FIRST_MS <= begin <= svc._LAST_MS:
            # "99999999999일 전부터" 는 날짜가 담지 못해 OverflowError·ValueError 문구가 답으로 나갔다(QA 1회차 1번; 느려짐 경로의 #767 O-41 과
            # 같은 구멍). 시작이 달력 밖이면 못 읽은 시점으로 돌려 answer() 가 기간 거절과 같은 말로 답한다.
            # An onset no date holds ("99999999999 days ago") left as an OverflowError / ValueError text (QA round 1, item 1 --
            # the slowdown route's #767 O-41 hole). Off the calendar it is an unread onset; answer() refuses in the period-refusal words.
            return None, None, m.group(0)
        return begin, now_ms, f"{n}{unit} 전부터"
    two = _two_periods(request)
    if two:
        return None, None, two
    span = svc._parse_time_range(request, now_ms=now_ms)
    if span:
        # "작년부터"·"어제부터"·"지난달부터" 를 기간 읽기는 그 해·그 날·그 달 하나로 읽는다 -- "부터" 뒤에 끝말이 없는데 읽은 끝이 지금이 아니면 묻지 않은 창이다
        # (QA 5차 M-4): "요청한 기간" 이라 적고 좁은 수를 내지 않고 거절한다. "N일 전부터"(_AGO)와 "10월 1일부터" 는 지금까지로 바르게 읽는다.
        # "작년부터", "어제부터", "지난달부터" are read as that one year / day / month; with no end word after 부터 and the read end not now,
        # that is a window nobody asked for (QA 5th pass M-4): refused instead of a narrow sum labelled "요청한 기간".
        bad = _span_mismatch(request or "", span, now_ms)
        if bad:
            return None, None, bad
        label = "요청한 기간"
        weekday = re.search(r"[월화수목금토일]요일", request or "")
        if weekday:
            label = "요청한 기간"                                  # "지난주 수요일" 은 그 하루 -- 7일 라벨을 달지 않는다(QA 9차 M-4) / a weekday is that day
        elif re.search(r"이번\s*주|요번주|금주|this\s+week", request or "", re.I):
            label = "요청한 기간(이번 주는 최근 7일로 읽음)"     # main 의 기간 읽기 뜻(2026-10-20 사용자 결정) -- 첫 줄에 그렇다고 적는다(QA 7차 M-3) / main's reader: said on line one
        elif re.search(r"(?<!지)지난\s*주|저번\s*주|(?<!지)지난주|last\s+week", request or "", re.I):
            label = "요청한 기간(지난 주는 최근 7일로 읽음)"     # 같은 뜻, 같은 표시(QA 8차 B-8) / the same reading, said the same way
        return span[0], span[1], label
    said = _TIME_SAID.search(request or "")
    if said:
        return None, None, said.group(0)    # 때를 말했는데 못 읽었다: 기본 7일이 아니라 거절 / a time said but not read: refuse, no default
    return now_ms - DEFAULT_DAYS * DAY_MS, now_ms, f"지난 {DEFAULT_DAYS}일(기본)"


# answer() 의 되묻기가 쓰는 이름: 1회차의 사전 검사(_KNOWN_ASCII)는 허용 목록으로 들어갔다. / The ask-back's name; round 1's vocabulary check is now the allow list.
_unread_name = _name_before_kind


def _n(x: float) -> str:
    """횟수: 정수로. 합계가 소수로 오면(평균 롤업이 섞였을 때) 한 자리 -- 0 아닌 작은 값은 0 으로 적지 않는다.
    A count as an integer; a fractional sum keeps one decimal, and a small non-zero value is never written 0."""
    if 0 < x < 0.05:
        return "<0.1"
    return f"{x:,.0f}" if abs(x - round(x)) < 0.05 else f"{x:,.1f}"


def count_text(total: Optional[float], read: Optional[int] = None, expected: Optional[int] = None, what: str = "vMotion") -> str:
    """관리자 문구(11-27): 0 은 "0회(이 기간에 vMotion 없음)", 못 읽으면 "확인 못 함". 칸이 모자라면(관리자 QA 2회차 Q820-4: 168칸 중 1칸만
    돌아와도 "0회(이 기간에 vMotion 없음)" 이라 적어 "1칸만 데이터" 와 어긋났다) 0 은 "읽은 N칸에서 0회" 다 -- 없는 칸은 모름이다.
    Admin wording: 0 and unread. With buckets missing (admin QA round 2, Q820-4: one bucket of 168 still read "0 -- no vMotion in the
    period", contradicting "1 of 168"), a 0 is "0 in the N buckets read" -- the missing ones are unknown."""
    if total is None:
        return "확인 못 함(not read)"
    if total == 0:
        if read is not None and expected is not None and _missing(read, expected):
            return f"읽은 {read}칸에서 0회(없는 칸은 모름)"
        return f"0회(이 기간에 {what} 없음)"        # 실패·DRS 행은 자기 이름으로 -- "vMotion 없음" 이 28회 옆에 있었다(QA 4차) / per-key wording (QA 4th pass)
    return f"{_n(total)}회"


def _missing(points: int, expected: int) -> bool:
    """돌아온 칸이 기간의 칸 수보다 두 칸 이상 적은가(경계 정렬로 한 칸 차이는 보통). / Two or more buckets short (one is edge alignment)."""
    return bool(points) and points < expected - 1


def _gap(points: int, begin: int, end: int, hourly: bool) -> str:
    """돌아온 칸이 기간의 칸 수보다 적으면 첫 줄 끝에 적는다: 보존 기간 밖·수집 중단 구간은 0회가 아니라 모름이다(규칙 1). 158 의 90일 추이가
    73일치만 있는데 90일 합계처럼 읽혔다(QA 1회차 2번). 경계 정렬로 한 칸 차이는 보통이라 두 칸 이상 모자랄 때만.
    Said at the end of line one when fewer buckets came back than the period holds: outside retention or an unmonitored stretch is
    unknown, not 0 (rule 1) -- the 90-day trend on 158 had 73 days and read as 90 (QA round 1, item 2). One bucket off is edge alignment."""
    expected = _expected(begin, end, hourly)
    if not _missing(points, expected):
        return ""
    return f" 기간 {expected}칸 중 {points}칸만 데이터(없는 칸은 0 이 아니라 모름, not read)."


def _expected(begin: int, end: int, hourly: bool) -> int:
    width = HOUR_MS if hourly else DAY_MS
    return max(1, -(-(end - begin) // width))


def _span(begin: int, end: int) -> str:
    """첫 줄의 기간. 해를 넘거나 180일을 넘으면 연도를 붙인다 -- slowdown.kst 는 월-일만 적어 "지난 1년" 이 "10-27 13:00 ~ 10-27 13:00" 으로 보였다(QA 서브에이전트 3차).
    The period on line one, with the year when it crosses a year or exceeds 180 days -- slowdown.kst writes month-day only, and "지난 1년"
    read as "10-27 13:00 ~ 10-27 13:00" (QA subagent, 3rd pass)."""
    a, b = (_dt.datetime.fromtimestamp(t / 1000.0, KST) for t in (begin, end))
    if a.year != b.year or end - begin > 180 * DAY_MS or a.year != _dt.datetime.now(KST).year:
        return f"{a:%Y-%m-%d %H:%M} ~ {b:%Y-%m-%d %H:%M}"
    return f"{slowdown.kst(begin)} ~ {slowdown.kst(end)}"


def _day_label(ms: int) -> str:
    return _dt.datetime.fromtimestamp(ms / 1000.0, KST).strftime("%m-%d")


def _day_start(ms: int) -> int:
    d = _dt.datetime.fromtimestamp(ms / 1000.0, KST)
    return int(d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)


def _fold(pts: List[Tuple[int, float]], begin: int, width_days: int) -> Dict[int, float]:
    """점들을 KST 날짜(또는 N일 묶음) 칸의 합으로. 서버의 1일 합계는 UTC 자정 경계라 날짜 표는 1시간 합계를 여기서 KST 로 접는다.
    Fold points into KST day (or N-day) buckets. The server's daily sum uses UTC midnight, so the date table folds hourly sums here."""
    first = _day_start(begin)
    width = width_days * DAY_MS
    acc: Dict[int, float] = {}
    for t, x in pts:
        k = first + ((t - first) // width) * width
        acc[k] = acc.get(k, 0.0) + x
    return acc


async def answer(svc, request: str, name: str, budget: Optional[int]) -> Dict[str, Any]:
    cap = budget or svc.config.max_response_chars
    now = int(time.time() * 1000)
    if slowdown._YEARS_AGO.search(request or ""):
        # "2년 전부터" 는 두 도구가 같은 거절(slowdown._YEARS_AGO 의 주석) -- 기본 7일로 바꿔 답하지 않는다.
        # "N years ago" is refused on both tools (see slowdown._YEARS_AGO): never silently the default 7 days.
        said = slowdown._YEARS_AGO.search(request).group(0)
        return svc._cannot_answer(f"onset {said!r} is not read; refusing to fall back to a default period.",
                                  f"'{said}' 부분을 3일 전부터, 지난 30일, 9월 21일부터 같은 형식으로 바꿔 다시 물어봐 주세요.")
    begin, end, period_label = period_of(svc, request, now)
    if begin is None:
        # 긴 숫자는 통째로 되풀이하지 않는다(#699): 11자리 넘는 수는 앞 네 자리만. / Long digit runs are not echoed whole (#699).
        said = re.sub(r"\d{11,}", lambda m: m.group(0)[:4] + "…", period_label)
        return svc._cannot_answer(f"period {said!r} is not read; refusing to fall back to a default period.",
                                  f"'{said}' 부분을 3일 전부터, 지난 30일, 9월 21일부터 같은 형식으로 바꿔 다시 물어봐 주세요.")
    target = slowdown.target_of(request, name)
    if not target:
        unread = _unread_name(request)
        if unread:
            # "Production 클러스터 vMotion 몇 번 했어?"·"esxprod vMotion 횟수"·"192.168.10.11 vMotion 횟수": 이름 낱말이 있는데 객체 이름으로 읽지
            # 못했다 -- 말없이 클러스터 전체 합계로 답하지 않고 되묻는다(관리자 QA Q820-3). 호출 없음.
            # A name-like word the target reader did not take: never silently the all-cluster total (admin QA Q820-3). No call.
            return {"ok": True, "status": 200, "data": [], "error": "target_unknown",
                    "suggested_reply": (f"'{unread}' 을(를) Operations 객체 이름으로 읽지 못했습니다. 클러스터·호스트의 정확한 이름을 알려 주세요"
                                        f"(예: \"ks-mgmt-cl01 vMotion 몇 번 했어?\"). 전체를 보려면 \"vMotion 추이\" 라고만 물으세요."),
                    "note": "Reply with `suggested_reply` only; the next sentence is a NEW tool call.",
                    "used": {"source": "follow-up", "unread_name": unread}}
        return await _all_clusters(svc, request, begin, end, period_label, cap)
    # 되묻기 후보는 vMotion 수가 있는 종류(클러스터·호스트)만(#638 namepick). / Ask-back candidates: the kinds with the counts.
    picked = await svc._perf_resource(target, request, named_only=True, answerable=KINDS, cap=cap)
    if picked.get("error"):
        return picked
    if not slowdown.named(target, picked):
        # 겹치는 이름의 다른 객체의 수는 조용히 틀린 답 -- 패킷 드롭과 같은 검사("esx1" 이 esx10 의 값으로, 관리자 QA #430).
        # Another object's count under an overlapping name is a quietly wrong answer -- the packet-drop check (#430).
        return slowdown.not_named(target, picked, kinds="클러스터·호스트")
    kind = picked.get("kind")
    if kind not in KINDS:
        return svc._cannot_answer(
            f"no vMotion count metric for kind {kind!r}",
            f"'{picked['name']}' 은(는) {slowdown.kind_label(kind) or kind} 종류라 이 답이 읽는 vMotion 횟수 지표({N_VMOTION})가 없습니다. "
            "클러스터나 호스트 이름으로 물어 주세요.", prefix=False)
    kind_note = slowdown.kind_note(target, picked)
    lead = f"{kind_note} " if kind_note else ""
    keys = [(k, label) for k, label, kinds in KEYS if kind in kinds]
    hourly = end - begin <= HOURLY_MAX_MS
    got, why = await _series(svc, [picked["id"]], [k for k, _ in keys], begin, end, hourly)
    series = got.get(picked["id"], {})
    if why and not series:
        return slowdown.noted(_read_failed(svc, why, picked["name"], kind, keys, begin, end), kind_note)
    totals: Dict[str, Optional[float]] = {}
    for k, _ in keys:
        pts = series.get(k) or []
        totals[k] = sum(x for _, x in pts) if pts else None
    # 점 수·결손은 vMotion 수 키 기준이다 -- 셋 중 최댓값으로 셌더니 vMotion 키만 비어도 다른 키의 168점이 찍히고 결손 안내가 빠졌다(관리자 QA Q820-4).
    # Points and gaps are the vMotion key's: counted as the max of three, an empty vMotion key still showed 168 points (admin QA Q820-4).
    points = len(series.get(N_VMOTION) or [])
    if all(v is None for v in totals.values()):
        return slowdown.noted({
            "ok": True, "status": 200, "data": [], "error": "no_data",
            "detail": f"{picked['name']} 의 {'·'.join(k for k, _ in keys)} 가 비어 있음({slowdown.kst(begin)} ~ {slowdown.kst(end)}).",
            "suggested_reply": (f"{picked['name']} 의 vMotion 횟수 지표({N_VMOTION} 등)를 Operations 에서 읽지 못했습니다 -- "
                                "0회라는 뜻이 아닙니다. 수집 대상인지(VMWARE 어댑터)를 확인하세요."),
            "used": {"op_id": OP, "resource": picked["name"], "resolved_kind": kind,
                     "statKey": [k for k, _ in keys], "period": [begin, end]}}, kind_note)
    unit = "1시간" if hourly else "1일"
    src = f"출처 Operations {N_VMOTION} {unit} 합계 {points}점(화면 값과 미대조, unverified)"
    expected = _expected(begin, end, hourly)
    drs = ""
    if _DRS_SAID.search(request or "") and kind == HOST:
        drs = "(DRS 수는 호스트에 없는 지표, 클러스터에만)"      # 첫 줄만 옮기는 모델이 28회를 DRS 수로 쓰지 않게(QA 5차 M-5) / so line one is not read as the DRS count
    if _DRS_SAID.search(request or "") and N_DRS in totals:
        # 첫 줄에는 수만 -- "0회(이 기간에 vMotion 없음)(그중 DRS 0회(이 기간에 …))" 는 읽기 어려웠다(158 11-27). / Line one takes the bare count.
        drs = f"(그중 DRS {_n(totals[N_DRS])}회)" if totals[N_DRS] is not None else "(그중 DRS 확인 못 함)"
    head = (f"{lead}{picked['name']} vMotion {count_text(totals.get(N_VMOTION), points, expected)}{drs} -- {period_label} "
            f"{_span(begin, end)} KST, {src}.{_gap(points, begin, end, hourly)}")
    rows = [f"| {label} | {count_text(totals[k], points if k == N_VMOTION else None, expected, _WHAT[k])} | {k} |" for k, label in keys]
    if kind == HOST:
        rows.append(f"| DRS vMotion | 호스트에는 없는 지표(cluster only) | {N_DRS} |")
    table = "| 지표(Metric) | 횟수(Count) | statKey |\n|---|---|---|\n" + "\n".join(rows)
    daily = ""
    if _TREND.search(request or ""):
        daily = _daily_table(series, keys, begin, end)
    tail = ("횟수는 Operations 가 5분마다 센 값을 더한 것입니다. 실패한 작업의 사유는 이 서버에 없고 vCenter 에 있습니다"
            "(failure reasons: vCenter).")
    other = "30일" if abs((end - begin) - 30 * DAY_MS) > HOUR_MS else "7일"
    out = {"status": "ok", "ok": True,
           "reply": "\n\n".join(p for p in (head, table, daily, tail) if p),
           "data": {"target": picked["name"], "kind": kind, "period": [begin, end], "points": points,
                    "counts": {k: totals[k] for k, _ in keys}},
           "note": ("Your FIRST line must be line 1 of `reply` copied word for word -- including '확인 못 함(not read)' when "
                    "present; never turn it into 0. Then print `reply` as is (table and all)."),
           "used": {"op_id": OP, "resource": picked["name"], "resolved_kind": kind, "statKey": [k for k, _ in keys],
                    "rollUp": f"{'HOURS' if hourly else 'DAYS'} SUM (server)", "period": [begin, end]},
           "next": [f"{picked['name']} 지난 {other} vMotion 횟수", f"{picked['name']} vMotion 추이"]}
    return _fit(out, cap, head, table, daily, tail, picked["name"])


def _daily_table(series: Dict[str, List[Tuple[int, float]]], keys, begin: int, end: int) -> str:
    """날짜별 횟수 표: 14일까지 하루 한 줄, 98일까지 7일 묶음, 그 위 28일 묶음. 못 읽은 키는 "-". 31일 넘는 기간의 점은 서버의 1일 합계(UTC
    자정 경계)라 하루 단위로는 KST 날짜와 어긋나지만 7일 이상 묶음에서는 그 차이(9시간)가 묶음 경계에만 걸려 그대로 접는다. 마지막 묶음의 끝은
    기간의 끝 날이다(158 11-27: "11-25~12-01" 처럼 아직 오지 않은 날이 찍혔다).
    Counts per KST day up to 14 days, 7-day groups up to 98, 28-day groups beyond; unread keys "-". Past 31 days the points are
    the server's daily sums (UTC midnight), which misalign with KST days by 9 hours -- in groups of 7 days or more that only
    touches the group edges, so they are folded as they are. The last group's label ends on the period's last day (158, 11-27:
    "11-25~12-01" named a day that had not come)."""
    span = end - begin
    # 묶음 폭: 14일까지 하루, 56일까지 7일, 196일까지 14일, 그 위 28일 -- 90일을 7일로 접은 13행은 상한 1,500 에서 표가 통째로 빠졌다(158 11-27).
    # Group width: a day up to 14 days, 7 to 56, 14 to 196, 28 beyond -- 13 weekly rows for 90 days lost the whole table at cap 1,500.
    width_days = 1 if span <= 14 * DAY_MS else 7 if span <= 56 * DAY_MS else 14 if span <= 196 * DAY_MS else 28
    folded = {k: _fold(series.get(k) or [], begin, width_days) for k, _ in keys}
    if not any(folded.values()):
        return ""
    # 기간의 모든 칸을 행으로 둔다 -- 데이터 없는 칸을 빼면 결손 구간이 보이지 않아 90일 중 73일만 있는 표가 90일 표로 읽혔다(QA 1회차 2번).
    # Every bucket of the period is a row: dropping empty ones hid the gap, and a 73-of-90-day table read as 90 days (QA round 1, item 2).
    first, width = _day_start(begin), width_days * DAY_MS
    last_day = _day_start(end - 1)             # 끝이 자정이면 그 날은 기간 밖이다 -- "어제" 표에 오늘 행이 "-" 로 붙었다(QA 7차) / midnight end: next day is outside
    starts = [first + i * width for i in range((last_day - first) // width + 1)]
    head = "| 날짜(KST) | " + " | ".join(label for _, label in keys) + " |\n|---|" + "---|" * len(keys)
    lines = []
    for t in starts:
        last = min(t + width_days * DAY_MS - DAY_MS, last_day)
        label = _day_label(t) if width_days == 1 else f"{_day_label(t)}~{_day_label(last)}"
        cells = [(_n(folded[k][t]) if t in folded[k] else "-") for k, _ in keys]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return head + "\n" + "\n".join(lines)


async def _all_clusters(svc, request: str, begin: int, end: int, period_label: str, cap: int) -> Dict[str, Any]:
    """대상 없는 "vMotion 추이"·"vMotion 몇 번 일어났어?": 클러스터마다 한 줄(overall.py 가 CPU·메모리 추이에 하는 것과 같은 꼴).
    No target: one row per cluster, as overall.py does for the CPU/memory trend."""
    from . import scope
    rows, why, cut = await scope.list_kind(svc, CLUSTER)
    clusters = {(r.get("id") or r.get("identifier")): str(r.get("name") or "") for r in rows
                if (r.get("id") or r.get("identifier")) and str(r.get("state") or "").upper() != "NOT_EXISTING"}
    if why and not clusters:
        return {"ok": False, "status": 502, "data": [], "error": "read_failed",
                "detail": f"클러스터 목록을 읽지 못함: {why}",
                "suggested_reply": f"클러스터 목록을 Operations 에서 읽지 못해 vMotion 횟수를 확인하지 못했습니다({why}).",
                "used": {"op_id": "getResources", "resourceKind": CLUSTER}}
    if not clusters:
        return svc._cannot_answer("no cluster objects", f"Operations 에 클러스터({CLUSTER}) 객체가 없어 vMotion 횟수를 확인하지 못했습니다.",
                                  prefix=False)
    keys = [(k, label) for k, label, kinds in KEYS if CLUSTER in kinds]
    hourly = end - begin <= HOURLY_MAX_MS
    series, why = await _series(svc, list(clusters), [k for k, _ in keys], begin, end, hourly)
    if why and not series:
        return _read_failed(svc, why, f"클러스터 {len(clusters)}개", CLUSTER, keys, begin, end)
    unit = "1시간" if hourly else "1일"
    expected = _expected(begin, end, hourly)
    # (정렬 키, vMotion 수 또는 None, 이름, 표 행). 확인 못 한 행은 맨 앞이다 -- 수가 많은 순으로만 두면 0 으로 센 못 읽은 행이 먼저 잘려
    # "나머지 N개(합계 X회)" 가 그 수를 0 으로 삼았다(관리자 QA 2회차 Q820-8: 42개 중 20개 못 읽음 → "나머지 21개(합계 28회)").
    # (sort key, vMotion count or None, name, row). Unread rows come first: ordered by count alone they counted as 0, were cut first,
    # and "N more (X in all)" took them as 0 (admin QA round 2, Q820-8: 20 of 42 unread → "21 more (28 in all)").
    rows_by: List[Tuple[Tuple[int, float, str], Optional[float], str, str]] = []
    data, points, gaps = {}, 0, 0
    total_vm = 0.0
    for rid, cname in sorted(clusters.items(), key=lambda p: p[1]):
        got = series.get(rid, {})
        totals = {k: (sum(x for _, x in got[k]) if got.get(k) else None) for k, _ in keys}
        # 점 수·결손은 클러스터마다 vMotion 수 키로 센다(관리자 QA Q820-4): 한 클러스터의 결손이 다른 클러스터의 점 수에 가려졌다.
        # Points and gaps per cluster, on the vMotion key (admin QA Q820-4): one cluster's gap hid behind another's points.
        mine = len(got.get(N_VMOTION) or [])
        points = max(points, mine)
        cells = [count_text(totals[k], mine if k == N_VMOTION else None, expected, _WHAT[k]) for k, _ in keys]
        if _missing(mine, expected):
            gaps += 1
            cells[0] += f" ({expected}칸 중 {mine}칸)"
        if totals.get(N_VMOTION) is not None:
            total_vm += totals[N_VMOTION]
        data[cname] = dict(totals, points=mine)
        vm = totals.get(N_VMOTION)
        rows_by.append(((0, 0.0, cname) if vm is None else (1, -vm, cname), vm, cname, f"| {cname} | " + " | ".join(cells) + " |"))
    read = sum(1 for t in data.values() if t.get(N_VMOTION) is not None)
    scope_txt = f"클러스터 {len(clusters)}개" + (" (목록이 잘려 일부)" if cut else "")
    if read == len(clusters):
        # 결손이 있는 0 은 첫 줄에서도 "읽은 칸에서 0회" 다 -- 표 행만 고치고 첫 줄은 "0회(이 기간에 vMotion 없음)" 이었다(QA 서브에이전트 3회차 2번; 모델은 첫 줄만 옮긴다).
        # A 0 over gaps reads "0 in the buckets read" on line one too: the rows were fixed and line one still said "no vMotion" (QA subagent, item 2).
        total_txt = "읽은 칸에서 0회(없는 칸은 모름)" if gaps and total_vm == 0 else count_text(total_vm)
    else:
        total_txt = f"{_n(total_vm)}회 이상 -- {len(clusters) - read}개 클러스터는 확인 못 함(not read)" if read else "확인 못 함(not read)"
    gap_txt = f" {gaps}개 클러스터는 기간 일부만 데이터(표의 칸 수; 없는 칸은 0 이 아니라 모름)." if gaps else ""
    drs = ""
    if _DRS_SAID.search(request or ""):
        drs_read = [t[N_DRS] for t in data.values() if t.get(N_DRS) is not None]
        drs = f"(그중 DRS {_n(sum(drs_read))}회{'' if len(drs_read) == len(data) else ' 이상, 일부 확인 못 함'})" if drs_read else "(그중 DRS 확인 못 함)"
    head = (f"{scope_txt} vMotion 합계 {total_txt}{drs} -- {period_label} {_span(begin, end)} KST, "
            f"출처 Operations {N_VMOTION} {unit} 합계 {points}점(화면 값과 미대조, unverified).{gap_txt}")
    table_head = "| 클러스터(Cluster) | " + " | ".join(label for _, label in keys) + " |\n|---|" + "---|" * len(keys) + "\n"
    tail = "횟수는 Operations 가 5분마다 센 값을 더한 것입니다. 한 클러스터의 날짜별 추이는 이름을 붙여 물으세요(예: 첫 칩)."
    first = sorted(clusters.values())[0]
    out = {"status": "ok", "ok": True,
           "reply": "",
           "data": {"clusters": data, "period": [begin, end], "points": points},
           "note": ("Your FIRST line must be line 1 of `reply` copied word for word -- including '확인 못 함(not read)' when "
                    "present; never turn it into 0. Then print `reply` as is (table and all)."),
           "used": {"op_id": OP, "resourceKind": CLUSTER, "resources": len(clusters), "statKey": [k for k, _ in keys],
                    "rollUp": f"{'HOURS' if hourly else 'DAYS'} SUM (server)", "period": [begin, end]},
           "next": [f"{first} vMotion 추이", f"{first} 지난 30일 vMotion 횟수"]}
    # 클러스터가 많으면 표를 통째로 빼지 않고 vMotion 수가 많은 쪽부터 남긴다(관리자 QA Q820-8: 42개면 상한 1,000·1,500 에서 첫 줄만 남았다).
    # 뺀 행은 "나머지 N개(vMotion 합계 X회)" 한 줄 -- 읽은 행만 센다. 확인 못 한 클러스터는 그 수에 섞지 않고(2회차: 못 읽은 행을 0 으로 세어 먼저 잘랐다)
    # 줄여야 할 때 "확인 못 함 K개: 이름…" 한 줄로 따로 남긴다 -- 맨 앞에 행으로 두면 상한 1,000·1,500 에서 수 있는 행이 하나도 안 남았다(QA 서브에이전트 3회차 8번).
    # Many clusters: keep the rows with most vMotions instead of dropping the table (admin QA Q820-8). The rows left out are one
    # "N more (X in all)" line over the READ rows only; unread clusters never enter that sum (round 2 counted them as 0 and cut them
    # first) and, when the table must shrink, become their own "unread K: names" line -- as leading rows they left no counted row at
    # caps 1,000 and 1,500 (QA subagent, item 8).
    from .tools import wire_len
    read_rows = sorted((r for r in rows_by if r[1] is not None), key=lambda r: r[0])
    unread_rows = sorted((r for r in rows_by if r[1] is None), key=lambda r: r[2])
    shown, folded = len(read_rows), False
    while True:
        rest = read_rows[shown:]
        lines = [r[3] for r in read_rows[:shown]]
        if rest:
            lines.append(f"| 나머지 {len(rest)}개(vMotion 합계 {_n(sum(r[1] for r in rest))}회) | 표에서 생략(over cap) -- 이름을 붙여 물으세요 | | |")
        if unread_rows and not folded:
            lines.extend(r[3] for r in unread_rows)
        elif unread_rows:
            names = ", ".join(r[2] for r in unread_rows[:4]) + (f" 외 {len(unread_rows) - 4}개" if len(unread_rows) > 4 else "")
            lines.append(f"| 확인 못 함(not read) {len(unread_rows)}개 | {names} -- 0 이 아니라 모름 | | |")
        table = table_head + "\n".join(lines)
        out["reply"] = "\n\n".join((head, table, tail))
        if wire_len({"reply": out["reply"], "note": out["note"], "used": out["used"], "next": out["next"]}) <= cap:
            break
        if unread_rows and not folded:
            folded = True
            continue
        if shown <= 3:
            break
        shown = max(3, shown // 2)
    if shown < len(read_rows) or folded:
        out["used"]["shown"] = f"{shown} of {len(read_rows)} read" + (f", {len(unread_rows)} unread folded" if folded else "")
    return _fit(out, cap, head, table, "", tail, "")


def _read_failed(svc, why: str, who: str, kind: str, keys, begin: int, end: int) -> Dict[str, Any]:
    """stats/query 가 실패(403·시간 초과…)한 것은 "값이 없음" 이 아니다 -- 이유와 함께 read_failed 로(관리자 QA Q820-6; 전에는 no_data
    + "수집 대상인지 확인" 안내가 나갔다). / A failed stats/query (403, timeout …) is not "no values": read_failed with the reason (admin QA Q820-6)."""
    return {"ok": False, "status": 502, "data": [], "error": "read_failed",
            "detail": f"{who} 의 vMotion 지표 조회 실패({slowdown.kst(begin)} ~ {slowdown.kst(end)}): {why}",
            "suggested_reply": f"{who} 의 vMotion 횟수를 Operations 에서 읽지 못했습니다({why}). 0회라는 뜻이 아닙니다. 잠시 뒤 다시 물어보거나 Operations 상태를 확인하세요.",
            "used": {"op_id": OP, "resource": who, "resolved_kind": kind, "statKey": [k for k, _ in keys], "period": [begin, end]}}


def _fit(out: Dict[str, Any], cap: int, head: str, table: str, daily: str, tail: str, name: str) -> Dict[str, Any]:
    """사다리: data -> 꼬리 줄 -> 날짜 표 -> 칩 -> 안내 줄이기 -> used 줄이기 -> 횟수 표. 첫 줄(합계)은 끝까지 남는다. 추이를 물은 답에서
    날짜 표는 답의 요지라 꼬리 줄보다 뒤에 뺀다(처음엔 앞에 뺐고, 상한 1,500 의 90일 추이가 표 없이 꼬리 줄만 남았다 -- 158 11-27).
    Ladder: data, the tail, the date table, the chips, a shorter note, a smaller `used`, then the count table. Line one stays. On
    a trend question the date table is the point, so it goes after the tail (dropped before it at first, the 90-day trend at cap
    1,500 kept the tail and lost the table -- 158, 11-27)."""
    from .tools import wire_len
    if wire_len(out) > cap:
        out.pop("data", None)
    if wire_len(out) > cap:
        out["reply"] = "\n\n".join(p for p in (head, table, daily) if p)
        out["used"]["shrunk"] = "tail dropped (over cap)"
    if wire_len(out) > cap and daily:
        out["reply"] = "\n\n".join((head, table))
        out["used"]["shrunk"] = "tail and date table dropped (over cap)"
    if wire_len(out) > cap:
        out.pop("next", None)
    if wire_len(out) > cap:
        out["note"] = "Copy line 1 of `reply` word for word first (never turn '확인 못 함' into 0), then the rest as is."
    if wire_len(out) > cap:
        out["used"] = {"op_id": out["used"]["op_id"], "resource": name or out["used"].get("resourceKind"), "shrunk": "over cap"}
    if wire_len(out) > cap:
        out["reply"] = head
    return out


async def _series(svc, rids: List[str], keys: List[str], begin: int, end: int, hourly: bool
                  ) -> Tuple[Dict[str, Dict[str, List[Tuple[int, float]]]], str]:
    """한 호출: 객체들 × 키들의 기간 합계(서버 롤업 SUM, 31일까지 1시간·그 위는 1일). ({resourceId: {statKey: [(t, x)]}}, 실패 이유 또는 "").
    One call: the period sums of every object x key (server SUM; hourly up to 31 days, daily beyond). ({rid: {key: points}}, failure reason or "")."""
    interval = ({"intervalType": "HOURS", "intervalQuantifier": 1} if hourly else {"intervalType": "DAYS", "intervalQuantifier": 1})
    # 예산은 객체 수에 비례한다(관리자 QA Q820-7): 400만 고정이면 가짜 응답 기준 30일 질문이 클러스터 47개부터 잘려 전부 "확인 못 함" 이 됐다.
    # The budget grows with the object count (admin QA Q820-7): a fixed 4,000,000 cut a 30-day answer from 47 clusters on.
    out = await svc.invoke_api(OP, body={"resourceId": rids, "statKey": keys, "begin": begin, "end": end,
                                         "rollUpType": "SUM", **interval}, budget=4_000_000 + 400_000 * len(rids))
    got: Dict[str, Dict[str, List[Tuple[int, float]]]] = {}
    why = svc._read_failed(out) if isinstance(out, dict) else type(out).__name__
    payload = out.get("data") if isinstance(out, dict) else None
    if not isinstance(payload, dict) or not payload.get("values"):
        from .tools import log
        log.info("vmotion stats/query %s: no values (%s)", rids[:3], why or "empty")
        return got, why
    for v in payload.get("values") or []:
        rid = str(v.get("resourceId") or "")
        for s in ((v.get("stat-list") or {}).get("stat") or []):
            key = ((s.get("statKey") or {}).get("key")) or ""
            pts = [(int(t), float(x)) for t, x in zip(s.get("timestamps") or [], s.get("data") or [])
                   if isinstance(t, (int, float)) and isinstance(x, (int, float))]
            if key and pts:
                got.setdefault(rid, {}).setdefault(key, []).extend(pts)
    for per in got.values():
        for pts in per.values():
            pts.sort()
    return got, ""
