"""Avi questions answered in one tool call: which object kind the sentence asks about, one inventory read,
and a short table.

Kinds (first match wins, in this order -- an alert sentence names a VS too, a pool sentence often says "서버"):
  alert           알림·알람·경보·alert·alarm                    GET /api/alert
  service engine  서비스 엔진·SE·service engine                 GET /api/serviceengine-inventory
  pool            풀·pool·멤버·member·백엔드 서버               GET /api/pool-inventory
  virtual service everything else (VS·VIP·가상 서비스·health)   GET /api/virtualservice-inventory

The inventory APIs carry config, runtime state and health score of every object in one answer, so a
"which VS is down" question is one read however many VSs there are (paged: see MAX_PAGES).
Anything else Avi has (health monitors, certificates, GSLB, WAF, traffic metrics, configuration how-tos) is
said to be out of this server's reach -- never answered with a VS table (#878 review P2).
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import logging
import os
import re
import time as _time
from typing import Any, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

from . import check, named, vrf
from .api_client import AviClient, AviError
from .config import Config

log = logging.getLogger("avi_mcp.service")

PAGE_SIZE = 200
# Room left in the cap for the JSON fields around the reply (kind, count, used ...), measured at about 300 with indent 2.
ENVELOPE = 600       # 400 + the follow-up questions (`next`, about 150 characters with JSON quoting)
_SHOWN = "\x00shown\x00"
# Pages read before the answer says it read only part (5 x 200 = 1,000 objects).
MAX_PAGES = 5

# "SE heartbeat 지연": Avi raises heartbeat trouble as alerts, which this server reads (#888 round 2 P3-b).
_ALERT = re.compile(r"알림|알람|경보|alerts?\b|alarms?\b", re.I)
# A heartbeat question is an alert one -- Avi raises heartbeat trouble as alerts, and an SE can stay UP while they fire, so
# the SE table would read "none down" (#892 round 2 P2-A: "heartbeat 장애 난 SE", "SE heartbeat timeout"). Only the
# heartbeat's state asked plainly ("SE heartbeat 상태", "heartbeat status") is the engines' connection, the SE table.
_HEARTBEAT = re.compile(r"heart\s*beat|하트\s*비트", re.I)
# Alert topics matched on what the alert says (159, 12-02 round 2: "라이선스 만료 알림" and "인증서 관련 알림" listed all 24).
_ALERT_TOPICS = (
    (re.compile(r"라이선스|라이센스|licen[cs]e", re.I), re.compile(r"licen[cs]e", re.I), "라이선스"),
    (re.compile(r"인증서|certificates?|(?<![a-z])(?:ssl|tls)(?![a-z])", re.I), re.compile(r"certificate|(?<![a-z])(?:ssl|tls)(?![a-z])", re.I), "인증서"),
    # "메모리 부족 알림 있어?" listed every alert with no word of memory (#894 review round 3 P3-4).
    # Name bounds as in _OUT_OF_SCOPE ("app-memory-vs 관련 알림" is that VS, #897 review P1-2), in ASCII: Python's \w is
    # Hangul too, so "CPU랑 메모리 알림" lost its CPU (#897 review round 2 P1). The alert side is read with the object's
    # own name taken out (_topic_text), so an event id like SE_HIGH_CPU still counts.
    (re.compile(r"메모리|(?<![A-Za-z0-9_-])(?:memory|mem)(?![A-Za-z0-9_-])", re.I), re.compile(r"(?<![A-Za-z0-9])(?:memory|mem)(?![A-Za-z0-9])", re.I), "메모리"),
    (re.compile(r"(?<![A-Za-z0-9_-])v?cpu(?![A-Za-z0-9_-])", re.I), re.compile(r"(?<![A-Za-z0-9])v?cpu(?![A-Za-z0-9])", re.I), "CPU"),
)
# "harbor 관련 Avi 알림": the word before 관련 is an object; in English the word after "about" is ("alerts about
# harbor" took 'alerts' -- #893 review P1-2). The product's and the sentence's own words are not objects.
_ALERT_ABOUT = re.compile(r"([A-Za-z][\w.-]{2,})\s*(?:관련|에\s*대한)|about\s+([A-Za-z][\w.-]{2,})", re.I)
_ALERT_ABOUT_NOT = re.compile(r"(?i)^(?:avi|alb|se|vs|nsx(?:-t)?|controller|gslb|pool|pools|virtual|service|services|engine|v?cpu|memory|mem|"
                              r"heartbeat|ssl|tls|license|licence|certificates?|alerts?|alarms?|events?|what|any|the|all)$")
# The negation may sit a few words on in the same clause ("라이선스 만료 알림 말고", "BGP 관련 문제는 빼고") -- one word
# only took the neighbours of the tested sentence the wrong way (#893 review round 2 P2-A). "아닌지" asks, it does not negate.
_TOPIC_NOT_AFTER = re.compile(r"^[^,.?!]{0,15}?(?:말고|빼고|뺀(?!다)|제외|외에|외의|외(?![부국래])\s|아닌(?!지)|아니라|except)", re.I)
_TOPIC_NOT_BEFORE = re.compile(r"(?:except|other\s*than|besides|not)\s*$", re.I)


def said_unless_negated(rx: "re.Pattern[str]", text: str) -> "re.Match[str] | None":
    """The first match not negated around it: "라이선스 알림 말고" asked for the others and got only those (#893 P2-1)."""
    for m in rx.finditer(text):
        if not _TOPIC_NOT_AFTER.search(text[m.end():m.end() + 20]) and not _TOPIC_NOT_BEFORE.search(text[max(0, m.start() - 12):m.start()]):
            return m
    return None


def _topic_text(row: Dict[str, Any]) -> str:
    """The alert's text without its object's name: "app-memory-vs is down" is no memory alert."""
    text, name = str(row.get("summary", "")), str(row.get("object", "") or "")
    return text.replace(name, " ") if len(name) > 2 else text


def about_word(text: str) -> str:
    for m in _ALERT_ABOUT.finditer(text):
        word = m.group(1) or m.group(2)
        if not _ALERT_ABOUT_NOT.match(word) and not _TOPIC_NOT_AFTER.search(text[m.end():m.end() + 20]):
            return word
    return ""
_A_MINUTES = re.compile(r"(?:최근|지난|last)\s*(\d{1,3})\s*(?:분|minutes?|min\b)", re.I)
_A_HOURS = re.compile(r"(?:최근|지난|last)\s*(\d{1,3})\s*(?:시간|hours?|h\b)", re.I)
_A_DAYS = re.compile(r"(?:최근|지난|last)\s*(\d{1,2})\s*(?:일|days?|d\b)", re.I)
# Solution words only: "인증서 관련 알림" is an alert question, not a how-to (it got "해결 방법은 답하지 않음").
_HOW_TO = re.compile(r"해결|조치|고치|방법|어떻게\s*(?:해|하)|how\s+(?:to|do)|fix", re.I)
_HEARTBEAT_STATE = re.compile(r"(?:heart\s*beat|하트\s*비트)\s*(?:의\s*)?(?:상태|status|연결)(?!.*(?:지연|끊|실패|장애|오류|문제|이상|timeout|타임아웃|lost|miss|fail|delay|down))", re.I)
# "SE" as a word only: not inside "reserved", "web-se-vs" or "se1" (#878 review P3). A bare "엔진" is not
# enough either ("검색 엔진", "다른 엔진", review P2).
_SE = re.compile(r"서비스\s*엔진|service\s*engines?|(?<![\w-])ses?(?![\w-])|SE\s*그룹", re.I)
# "풀" alone is also the stem of 풀다 ("풀어줘", "풀렸어", "풀었어"): only the noun counts -- 풀 before a space,
# a particle or a pool word. Not before 이: "문제 풀이" is a solution, and "app-pool 풀이 다운" is caught by "pool".
_POOL = re.compile(r"(?<![가-힣])풀(?=$|[\s,.?!)]|[은는을를에의별들]|목록|상태|멤버|서버|이름)|pools?\b|멤버|members?\b|백엔드|backends?\b|"
                   r"(?:풀|pool)\s*서버|real\s*servers?", re.I)
# What this server cannot answer. Asked anyway, it says so instead of listing VSs.
_OUT_OF_SCOPE = re.compile(
    r"헬스\s*모니터|health\s*monitors?|인증서|certificates?|\bssl\b|\btls\b|gslb|\bwaf\b|보안\s*정책|"
    r"(?:컨트롤러|controller)\s*(?:클러스터|cluster)|트래픽|traffic|throughput|처리량|대역폭|연결\s*수|요청\s*수|"
    # "SE CPU 사용률" showed the SE table as if it answered (159, 12-02 round 2): resource metrics are not read here.
    # Word bounds keep VS names ("app-memory-vs"); memory as a reason for a fault stays a state question (#894 P2-1).
    # After the word only an English name token stops it: "CPU가 높은" is a metric question (#894 review round 2 P1-B).
    # 메모리 stays a state question only beside a fault word ("메모리 부족으로 다운된 SE"); "메모리 부족 있어?" asks the
    # metric this server does not read, and the SE table would let the agent invent one (#894 round 2 P2-A).
    # "_" too after the word: "cpu_heavy_vs 상태" is a VS name (#894 review round 3 P3-1).
    # but "cpu_usage" / "memory_usage" are metric names, not object names (#897 review P2-1).
    r"(?<![\w-])(?:cpu|memory|usage|utilization)(?:(?![a-z0-9_-])|(?=_(?:usage|util|pct|avg|max)))|메모리(?![^,.?!]{0,14}(?:다운|죽|장애|down))|사용률|"
    r"latency|응답\s*시간|느[리려린]|지연|slow(?:ness)?\b|(?<![가-힣])로그(?!인)|(?<![a-z])logs?\b|설정\s*(?:방법|변경|어떻게|하려면)|"
    # "어떻게" alone is also "how is it" ("VS 상태 어떻게 돼?"): only "어떻게 해/하/설정/만들/바꾸/구성" is a how-to.
    r"어떻게\s*(?:해|하|설정|만들|바꾸|바꿔|구성|추가|삭제)|방법|하려면|"
    r"how\s+(?:to|do)|configure|\bconfig\b|만들어|생성해|추가해|삭제해|지워|변경해|바꿔", re.I)
# Rows that are not healthy. Word starts matter: "다운로드", "다운그레이드" and "failover" are no failure.
_NOT_UP = re.compile(r"다운(?!로드|그레이드)|(?<![a-z])down\b|shut\s*down|죽|안\s*(?:되|돼|된|올라)|비정상|문제|장애|에러|오류|"
                     r"실패|비활성|unhealthy|not\s+healthy|이상\s*(?:이|가|은|는)?\s*(?:있|없|여부)|(?<![a-z])fail(?!over)|not\s+up|inactive|disabled?|꺼진|중지|"
                     # "이상한 VS" (weird, not "or more"), "응답 없는 VS" / "not responding" (P3 after #878).
                     r"이상한|이상해|이상하(?!게)|응답\s*(?:이|을)?\s*(?:없|안\s*(?:하|해|와|오|옴))|not\s+respond|unresponsive|no\s+response", re.I)
# The same words negated ("문제 없는", "다운 아닌", "장애 없는", "not down") ask for the healthy ones.
# Only the adnominal form ("문제 없는 VS", "다운 아닌 것") names the healthy ones. A question ("문제 없어?", "장애 없지?")
# asks whether there ARE any -- it must show them (#878 review round 2, P1) -- and "없는데" is a clause, not a filter.
_NEGATED = re.compile(r"(?:다운|문제|장애|에러|오류|이상|실패)\s*(?:이|가|은|는)?\s*(?:없는(?!데|지|\s*(?:거|것)\s*(?:맞|확인))|아닌(?!데|가|지))|"
                      # "다운 안 된 VS" listed the not-UP ones, 0 of 5 (159, 12-02 round 2): "안 된/안 난/되지 않은" negate too.
                      r"(?:다운|장애|에러|오류|실패)\s*(?:이|가)?\s*(?:안\s*(?:된|난)|(?:되|나)지\s*않은)(?!\s*(?:거|것)\s*(?:맞|확인))|"
                      # "다운은 안 된", "down 안 된", "죽지 않은", "not down" still listed the not-UP ones (#894 review P3-2).
                      r"(?:다운|장애|에러|오류|실패|down)\s*(?:이|가|은|는)?\s*(?:안\s*(?:된|난|한)|(?:되|나|하)지\s*않은)(?!\s*(?:거|것)\s*(?:맞|확인))|"
                      r"(?<![a-z])down\s*(?:이|가|은|는)?\s*아닌(?!데|가|지)|"
                      r"(?:죽지\s*않은|안\s*죽은|안\s*죽는|죽어\s*있지\s*않은)(?!\s*(?:거|것)\s*(?:맞|확인))|"
                      r"(?<![a-z])not\s+(?:down|failed)(?![a-z])|"
                      r"(?:with\s+no|without)\s+(?:problems?|issues?|errors?)|(?<!not\s)(?<!un)\bhealthy\s+(?:ones|vs|virtual|pools?|ses?)",
                      re.I)
# The filter "how" for alerts: configuring alerts is out of reach, a cause/fix question still shows the alerts.
_ALERT_CONFIG = re.compile(r"(?:알림|알람|경보|alerts?|alarms?)\s*(?:설정|config|구성|규칙|rules?)", re.I)
# "헬스 80 이상", "점수 50 미만", "health below 70": a filter on the score, not only an order (P3 after #878).
# 0-100 only (an Avi health score). Every condition of the sentence is read: "헬스 50 이상 80 미만" is both (#888 P2-2).
_HWORD = r"(?:헬스|health|점수|score)\s*(?:점수|score)?"
_NUM = r"(\d{1,3}(?:\.\d)?)\s*(?:%|점(?!대))?"
# "넘지 않는" before "넘는": the negated verb is the low side itself.
_KO_WORD = r"(넘지\s*않[는은]|이상|이하|미만|초과|넘는|넘은|넘게|아래|밑|안\s*되는|보다\s*(?:높|크|많|낮|작|적))"
# "헬스 80 이상 아닌": the condition turned round (#888 P2-1). Not "이상인지" (a question about the same side).
# "80 이상 안 되는" / "90 이상 아님" too (#888 round 2 P2) -- the turned words are taken out with the span, so the state
# filter does not read "안 되" as a fault.
_NOT_AFTER = re.compile(r"\s*(?:이|가|인)?\s*(?:아닌|아니|아님|않|안\s*(?:되|돼|된))")
_THRESHOLDS = (
    # "헬스 80이 안 되는": a particle after the number too -- else it fell to "80 아닌" (#894 review P1-1).
    ("ko", re.compile(_HWORD + r"\s*(?:가|이|는|을|를)?\s*" + _NUM + r"\s*(?:이|가)?\s*" + _KO_WORD, re.I)),
    # "80 이상 헬스", "80점 이상인 헬스" (#888 P3-2).
    ("ko_before", re.compile(_NUM + r"\s*" + _KO_WORD + r"\s*(?:인|의)?\s*" + _HWORD, re.I)),
    ("en", re.compile(_HWORD + r"\s*(?:is\s+)?(below|under|less\s+than|lower\s+than|above|over|more\s+than|"
                      r"greater\s+than|higher\s+than|at\s+least|at\s+most|<=|>=|<|>)\s*(\d{1,3}(?:\.\d)?)", re.I)),
    # "헬스 50~80", "헬스 50에서 80 사이" -> both ends kept.
    # Not a rank ("1-3위", "1~5등") or a change ("80에서 50으로 떨어진"): those are no score range (#888 round 2 P3-a).
    ("range", re.compile(_HWORD + r"\s*(?:가|이|는)?\s*" + _NUM + r"\s*(?:~|-|에서|부터)\s*" + _NUM
                         + r"(?![\d.])(?!\s*(?:위|등|으로|로|까지\s*떨))", re.I)),
    # "헬스 80점대" -> [80, 90).
    ("decade", re.compile(_HWORD + r"\s*(?:가|이|는)?\s*(\d)0\s*점대", re.I)),
)
# A second bare condition right after the first ("헬스 50 이상 80 미만").
_BARE = re.compile(r"\s*(?:이고|이면서|그리고|and|,)?\s*" + _NUM + r"\s*" + _KO_WORD, re.I)
_LOW_SIDE = re.compile(r"넘지|이하|미만|아래|밑|안\s*되는|낮|작|적|below|under|less|lower|at\s+most|<", re.I)
_INCLUSIVE = re.compile(r"넘지|이상|이하|at\s+least|at\s+most|<=|>=", re.I)
_TURNED = {">=": "<", ">": "<=", "<": ">=", "<=": ">"}
# A health question sorts by score: lowest first, highest first when asked.
_HEALTH = re.compile(r"헬스|health|점수|score|worst", re.I)
_HIGH_FIRST = re.compile(r"높은\s*순|높은\s*것|best|highest", re.I)
# An alert question about the severe ones only.
_SEVERE = re.compile(r"심각|중요|높음|크리티컬|critical|high\b|severe", re.I)

_OPER_KO = {
    "OPER_UP": "UP", "OPER_DOWN": "DOWN", "OPER_DISABLED": "비활성", "OPER_INACTIVE": "비활성",
    "OPER_RESOURCES": "자원 부족", "OPER_FAILED": "실패", "OPER_UNAVAIL": "사용 불가",
    "OPER_PARTITIONED": "분리됨", "OPER_AGGREGATE_DOWN": "일부 DOWN", "OPER_CREATING": "생성 중",
    "OPER_PROCESSING": "처리 중", "OPER_INITIALIZING": "초기화 중", "OPER_UPGRADING": "업그레이드 중",
    "OPER_UNKNOWN": "알 수 없음", "OPER_UNUSED": "미사용", "OPER_ERROR_DISABLED": "오류로 비활성",
}
_LEVEL_KO = {"ALERT_HIGH": "높음", "ALERT_MEDIUM": "중간", "ALERT_LOW": "낮음"}

# --- 159, 12-29 (#1195) ---
# "어제 VS 다운된 적 있어?" was "0개 (UP 이 아닌 것만)": the inventories hold the state of now, and it read as "none yesterday".
_PAST = re.compile(r"엊그제|그저께|그제|어제|어젯밤|지난\s*(?:주|달|밤|번)|저번\s*(?:주|달)|(?:최근|지난)\s*\d{1,3}\s*(?:분|시간|일|주|개월|달)|이력|히스토리|(?<=[가-힣])\s적(?:이|은|도)?\s*(?:있|없)"
                   r"|(?<![\w-])(?:yesterday|history|last\s+(?:night|week|month))(?![\w-])", re.I)
# The controller itself: these fell to the service list, five VSs under "Avi 버전 뭐야?".
_VERSION = re.compile(r"버전|버젼|(?<![\w-])versions?(?![\w-])", re.I)
_BACKUP = re.compile(r"백업|(?<![\w-])backups?(?![\w-])", re.I)
_CONTROLLER = re.compile(r"(?:컨트롤러|(?<![\w-])controllers?)\s*(?:의|는|은|가)?\s*(?:노드|상태|헬스|현황|리더|nodes?|status|health|state)", re.I)
_CLUSTER = re.compile(r"클러스터|(?<![\w-])clusters?(?![\w-])|노드|(?<![\w-])nodes?(?![\w-])", re.I)
_VS_SAID = re.compile(r"가상\s*서비스|(?<![A-Za-z0-9_-])(?:vs|vips?)(?![A-Za-z0-9_-])|virtual\s*services?", re.I)
# The whole ask, not a word of it: "web-vs 버전", "HTTP 버전" are not the controller's.
_CONTROLLER_WORDS = re.compile(
    r"(?<![\w-])(?:nsx|avi|alb|vmware|controllers?|clusters?|nodes?|versions?|backups?|status|health|state|what|is|the|of|show|last)(?![\w-])|어드밴스드\s*로드\s*밸런서|컨트롤러|클러스터|노드|버전|버젼|백업"
    r"|상태|헬스|현황|리더|정보|시각|시간|날짜|이력|기록|일정|설정|마지막|최근|최신|현재|지금|언제|몇|며칠|뭐|무엇|어떻게\s*(?:돼|되)|성공|실패|했|됐|되었|알려|보여|확인|조회"
    r"|(?:해\s*)?(?:줘|주세요|줄래)|있|이랑|하고|그리고|(?:이?야|이?에요|예요|인가|인지|입니까|나요|어요|어|나|요|는지|지|은|는|이|가|을|를|의|에|랑|와|과|및|좀|도)(?![가-힣])|[\s?.!,~·/]+", re.I)
_EVENT = re.compile(r"이벤트(?=\s*(?:$|[?.!,]|[은는이가을를도]|로그|목록|이력|내역|기록|있|보여|알려|조회))|(?<![\w-])events?(?![\w-])", re.I)
_HOST_OF_SE = re.compile(r"호스트(?!\s*(?:네임|이름))|(?<![\w-])(?:hosts?|esxi)(?![\w-])", re.I)
_VS_PER_GROUP = re.compile(r"그룹\s*(?:별|마다|당)|per\s+(?:se\s+)?group|by\s+(?:se\s+)?group", re.I)


# The period of something else than the state: "어제 추가한 web-vs", "지난번에 본 VS". And a sentence that says it wants the state of now.
_PAST_OF_A_DEED = re.compile(r"\s*(?:에|부터)?\s*(?:새로\s*|내가\s*|제가\s*|우리가\s*)?(?:만든|만들었던|추가(?:한|된|했던)|생성(?:한|된|했던)|등록(?:한|된)|배포(?:한|된)|구성(?:한|된)|올린|본|봤던|보던|말한|물어본|물어봤던|알려준)(?![가-힣])", re.I)
_NOW = re.compile(r"(?:지금|현재)(?!\s*까지)|(?<![\w-])(?:now|current(?:ly)?)(?![\w-])", re.I)


def past_said(text: str) -> str:
    m = _PAST.search(text or "")
    if not m or _NOW.search(text) or _PAST_OF_A_DEED.match(text, m.end()):
        return ""
    word = " ".join(m.group(0).split())
    return "지난" if re.match(r"적|이력|히스토리|history", word, re.I) else word


# The dash of the host column; the gateway takes the line off when vCenter filled every one (avisehost.py has the same words).
NO_HOST = "호스트 칸의 \"-\" 는 Avi 가 배치 호스트를 주지 않은 서비스 엔진입니다."


SCOPE = "Avi 서버는 가상 서비스(상태·헬스 점수·VIP·포트·풀), 풀(서버 UP/전체), 서비스 엔진, VRF 컨텍스트, 최근 Avi 알림만 답합니다"


def _op(word: str) -> str:
    low, inclusive = bool(_LOW_SIDE.search(word)), bool(_INCLUSIVE.search(word))
    return ("<=" if inclusive else "<") if low else (">=" if inclusive else ">")


def health_conditions(text: str) -> Tuple[List[Tuple[str, float]], List[Tuple[int, int]]]:
    """([(op, score), ...], the spans they were read from). Empty when the sentence filters no score."""
    text = text or ""
    for kind, rx in _THRESHOLDS:
        m = rx.search(text)
        if not m:
            continue
        if kind == "range":
            lo, hi = sorted((float(m.group(1)), float(m.group(2))))
            conds, end = [(">=", lo), ("<=", hi)], m.end()
        elif kind == "decade":
            d = float(m.group(1)) * 10
            conds, end = [(">=", d), ("<", d + 10)], m.end()
        else:
            num, word = (m.group(2), m.group(1)) if kind == "en" else (m.group(1), m.group(2))
            op = _op(word)
            end = m.end()
            turned = _NOT_AFTER.match(text, end) if kind != "en" else None
            if turned:
                op, end = _TURNED[op], turned.end()
            conds = [(op, float(num))]
            if kind == "ko":
                more = _BARE.match(text, end)
                if more:
                    conds.append((_op(more.group(2)), float(more.group(1))))
                    end = more.end()
        if all(0 <= v <= 100 for _, v in conds):
            return conds, [(m.start(), end)]
        return [], []
    return [], []


def health_threshold(text: str) -> Optional[Tuple[str, float]]:
    """The first condition of health_conditions, or None (kept for the single-condition callers and tests)."""
    conds, _ = health_conditions(text)
    return conds[0] if conds else None


def _passes(health: Optional[float], op: str, value: float) -> bool:
    if health is None:
        return False
    return {"<": health < value, "<=": health <= value, ">": health > value, ">=": health >= value, "!=": health != value}[op]


# "헬스 100 아닌 VS" listed all five (159, 12-02 round 2): a score that is not N, with no comparison word in between.
# "아닌" only as the negating adnominal: "헬스 100 아니야?" checks, it does not filter (#894 review P2-3).
_HEALTH_NOT = re.compile(r"(?:헬스|health|점수)\s*(?:점수\s*)?(?:가|이)?\s*(\d{1,3})\s*(?:점\s*)?(?:이|가|인\s*게)?\s*(?:아닌(?!데|가|지)|아니고)"
                         r"|health\s*(?:score\s*)?(?:is\s*)?(?:not|!=)\s*(\d{1,3})", re.I)
# "포트 6443 쓰는 VS" listed all five; digits glued to a name are no port (NI #893 P1-1), nor a count ("포트 2개").
_VS_PORT = re.compile(r"(?:포트|(?<![a-z])port)\s*(?:번호\s*)?(?:가|는|이|:)?\s*(\d{1,5})(?![\d.])(?!\s*(?:개(?!방)|가지|종류))"
                      r"|(?<!상위\s)(?<![\w.-])(\d{1,5})\s*(?:번\s*)?포트", re.I)
# "이름에 dns 들어간 VS" listed all five: the word is the name filter, as `name` would be.
# "포트 443 아닌 VS" / "443 포트 안 쓰는" asked for the others and got the 443 ones (#894 review P1-2).
# The formal and the "other than" forms too (#894 review round 2 P1-A); "아닌가?" asks and is left out.
_PORT_NOT = re.compile(r"^\s*(?:번\s*)?(?:포트)?\s*(?:이|가|을|를|은|는)?\s*(?:아닌(?!지|가|데)|아니고|말고|빼고|제외|이외|외에(?!도)(?!\s*(?:포트\s*)?\d)(?!\s*다른\s*포트)|외의|"
                       r"안\s*쓰|쓰지\s*않|안\s*쓴|사용\s*(?:하지\s*않|안\s*하)|미사용|안\s*열|열리지\s*않)")
# "443 외에 80도 / 외에도 80 / 외에 다른 포트도": both ports, not "not 443" (#897 review P2-2).
_CONFIRM_NOT_DOWN = re.compile(r"^(?!.*\b(?:which|what|show|list|any|there|that|ones)\b).*\bnot\s+(?:down|failed)\b(?:\s+yet)?\s*\?\s*$", re.I)
# A count is no port ("외에 2개 더", #897 review round 2 P2-A); "외의 다른 포트도" is the same (round 2 P3).
_PORT_ALSO = re.compile(r"^\s*(?:번\s*)?(?:포트)?\s*(?:이|가|을|를|은|는)?\s*외(?:에(?:도)?|의)\s*"
                        r"(?:(?:포트\s*)?(\d{1,5})(?![\d.])(?!\s*(?:개|가지|종류))|(다른\s*포트))")
# "외에 다른 포트는 안 쓰는", "외에 80은 안 쓰는": the second part is negated (#897 review round 2 P2-B).
# Right after the second item only, never with "도" on it: "80도 쓰는 VS 없어?" and "80도 쓰고 문제 없는" keep both ports
# (#897 review round 3 P2).
# 이/가 too ("다른 포트가 없는"), "없는지" (a check still wants the 443-only ones) and "안 열린" as in _PORT_NOT (#897 round 4).
_ALSO_NOT = re.compile(r"^\s*(?:번\s*)?(?:포트\s*)?(?:은|는|을|를|이|가)?\s*(?:안\s*쓰|쓰지\s*않|안\s*쓴|사용\s*(?:하지\s*않|안\s*하)|"
                       r"말고|빼고|없는|안\s*열|열리지\s*않)")
# After an address: it is not the VIP wanted ("는 VIP 아니야", "말고", "빼고", "제외").
# A question is no exclusion: "VIP 아닌가?", "VIP 아니야?" ask whether it is one (#1072 review r2 P3-b).
# "제외하지마" read as "제외" and left out the very address the sentence kept in (12-28): named.KEEP_IN is how that is said.
_KEEP_IN = named.KEEP_IN
# "10.0.0.10 외에 다른 VS" kept that one alone. Read only where the VSs are all the sentence goes on to ask for, to its end:
# "외에 다른 건 관심 없어 VS" wants that one, "외에 다른 데서 접속 안 돼" names a place, "외에 10.0.0.11 도" wants both.
_BESIDES = re.compile(r"\s*(?:은|는|이|가)?\s*외(?:에|의)(?=\s*(?:다른|나머지)?\s*(?:avi\s*)?(?:vs|가상\s*서비스)(?:\s*들)?\s*(?:만|를|을|가|이|도)?\s*"
                      r"(?:목록|리스트|상태)?\s*(?:만|를|을)?\s*(?:좀\s*)?(?:점검\s*(?:해\s*(?:줘|주세요)(?:요)?)?|있(?:어|나|나요|어요)|"
                      r"(?:보여|알려)\s*(?:줘|주세요|줄래)(?:요)?)?\s*[.?!~]*\s*$)", re.I)
_VIP_NOT = re.compile(r"\s*(?:은|는|이|가|을|를)?\s*(?:(?:vip|주소)\s*(?:가|는|이)?\s*)?"
                      # Not: "아니면" (or), and the words of _VIP_SAID below -- each read the address as the one to
                      # leave out and the check or the filter lost it (A's review of #1072, P3 1~4). "아니었고" is a plain
                      # negation and stays one (QA r4 P3-1).
                      r"(?:아니(?!야\s*\?|에요\s*\?|죠\s*\?|지\s*\?|면|었(?:나|던가|어\s*\?|지\s*\?|을)|겠)|"
                      r"아닌(?![지가]|\s*(?:(?:것|거)\s*같|듯))|말고(?!도)|빼고(?!도)|"
                      r"(?!" + _KEEP_IN + r")제외|이외(?!에도|도))", re.I)
# ...and an address those words follow is only spoken of: "10.0.0.10 말고도 다른 VS" wants that one AND the others,
# "제외하지 말고" the same, "아닌 것 같은데"·"아니었나" doubt it. Left as the filter it answered with that one VS alone
# -- the opposite of the question (QA r4 P2-1). Neither kept nor left out: the list is whole.
_VIP_SAID = re.compile(r"\s*(?:은|는|이|가|을|를)?\s*(?:(?:vip|주소)\s*(?:가|는|이)?\s*)?"
                       r"(?:말고도|빼고도|이외(?:에도|도)|외에도|" + _KEEP_IN + r"|아닌\s*(?:(?:것|거)\s*같|듯)|"
                       r"아니었(?:나|던가|어\s*\?|지\s*\?|을)|아니겠)", re.I)


# Of those, the ones that say "that one too" -- not the ones that doubt it ("아닌 것 같은데", "아니었나").
_VIP_ALSO = re.compile(r"\s*(?:은|는|이|가|을|를)?\s*(?:(?:vip|주소)\s*(?:가|는|이)?\s*)?"
                       r"(?:말고도|빼고도|이외(?:에도|도)|외에도|" + _KEEP_IN + r")", re.I)
# "10.0.0.10 말고도 다른 VS 점검": the others are asked for as well, and the check read the one address alone and said nothing
# of them. Only this whole shape, with an ask for a check at its end: a fault told ("말고도 다른 VS 접속 안 돼") still
# checks the address it names.
_OTHERS_TOO = re.compile(r"\s*(?:vip\s*)?(?:말고도|빼고도|이?외에도)\s*(?:다른|나머지)\s*(?:avi\s*)?(?:vs|가상\s*서비스)(?:\s*들)?\s*(?:도|를|을)?\s*"
                         r"(?:다|모두|전부|전체)?\s*(?:상태\s*)?점검\s*(?:좀\s*)?(?:해\s*(?:줘|주세요|봐|줄래)(?:요)?)?\s*[.?!~]*\s*$", re.I)
CHECK_ONE = "점검은 VS 하나씩 — 여기는 목록이고, 점검은 VIP 나 이름을 하나 넣어 물어보세요"


def asks_the_others_too(text: str, ips: List[str]) -> bool:
    """A check asked of one address and of "the other VSs" that the sentence does not name: the list answers it."""
    found = [m for m in check.IPV4.finditer(text or "") if m.group(1) in ips]
    return len(found) == 1 and bool(_OTHERS_TOO.match(text[found[0].end():]))


def spoken_of_addresses(text: str, ips: List[str], also_only: bool = False) -> List[str]:
    """The addresses the sentence only speaks of (see _VIP_SAID): no filter either way. Addresses joined before one
    count with it, as they do before a negation: "10.0.0.10 이랑 10.0.0.11 말고도 다른 VS" kept the first as the filter
    and answered with that one VS (A's review of #1072 at 2e34a10, P2)."""
    found = [m for m in check.IPV4.finditer(text or "") if m.group(1) in ips]
    out: List[str] = []
    carried = False                                   # the address after this one is spoken of
    for i in range(len(found) - 1, -1, -1):
        m = found[i]
        gap = text[m.end():found[i + 1].start()] if i + 1 < len(found) else ""
        carried = bool((_VIP_ALSO if also_only else _VIP_SAID).match(text[m.end():m.end() + 16])
                       or (carried and _VIP_AND.fullmatch(gap if gap.strip() else " ,")))
        if carried:
            out.append(m.group(1))
    return list(dict.fromkeys(reversed(out)))


# "아닌 듯한데" doubts the address: no filter for the list, but a check goes on not taking it as its target ("10.0.0.10 아닌
# 듯한데 10.0.0.11 점검" checks the second one alone).
_VIP_SEEMS_NOT = re.compile(r"\s*(?:은|는|이|가)?\s*(?:(?:vip|주소)\s*(?:가|는|이)?\s*)?아닌\s*듯", re.I)
# Addresses joined before the one that is negated: "10.0.0.10 이랑 10.0.0.11 말고" leaves both out.
_VIP_AND = re.compile(r"\s*(?:이랑|랑|와|과|하고|및|,|·)\s*(?:vip\s*)?$", re.I)


def negated_addresses(text: str, ips: List[str], seems: bool = False) -> List[Tuple[str, int, int]]:
    """(address, start, end of its negation) for each address the sentence says is not the one wanted, in order."""
    found = [m for m in check.IPV4.finditer(text or "") if m.group(1) in ips]
    out: List[Tuple[str, int, int]] = []
    for i in range(len(found) - 1, -1, -1):
        m = found[i]
        neg = _VIP_NOT.match(text[m.end():m.end() + 16]) or (seems and _VIP_SEEMS_NOT.match(text[m.end():m.end() + 16]))
        besides = None if neg else _BESIDES.match(text[m.end():])       # to the sentence's end, not the 16 characters
        if neg or besides:
            out.append((m.group(1), m.start(), m.end() + (neg or besides).end()))
        elif out and i + 1 < len(found) and out[-1][1] == found[i + 1].start() and _VIP_AND.fullmatch(
                text[m.end():found[i + 1].start()] if not text[m.end():found[i + 1].start()].strip() == "" else " ,"):
            out.append((m.group(1), m.start(), out[-1][2]))
    return list(reversed(out))


def without_spans(text: str, spans: List[Tuple[int, int]]) -> str:
    """The text with each span cut out, every offset read against the text as given. Addresses joined before one
    negation share its end ("10.0.0.12 이랑 10.0.0.11 말고": both spans end after "말고"), so the spans overlap; cut one
    by one, the first cut moved the text under the second and it took the address to check with it, and the check
    became the list of the addresses it was told to leave out (#1072 review r9 P2-1)."""
    merged: List[List[int]] = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    out, at = [], 0
    for a, b in merged:
        out.append(text[at:a])
        at = b
    out.append(text[at:])
    return " ".join(out)


_WHOLE = re.compile(r"(?<![a-z])(?:avi|alb|controller|all)(?![a-z])|컨트롤러|전체|전부|모두", re.I)
_NAME_IN = re.compile(r"이름에\s*['\"]?([\w.-]+?)['\"]?\s*(?:이|가|을|를)?\s*(?:들어간|들어가는|들어있는|포함된|포함|있는|든)"
                      r"|([\w.-]+)\s*(?:이|가)\s*이름에\s*(?:들어간|든|포함된|있는)"
                      # Not "name with": "VS name with status" is a column, not a name (#894 review P2-2).
                      r"|name\s*(?:contains|containing|like)\s*['\"]?([\w.-]+)", re.I)


def next_questions(kind: str, notes: str) -> List[str]:
    """Follow-up questions (no Avi answer carried any on 159's 12-02 operator run). Each names Avi, so the agent sends it
    back here, and each is one of this server's kinds; the one just answered is left out."""
    offers = {
        "virtualservice": ["Avi 다운된 가상 서비스 있어?", "Avi 풀 상태 보여줘", "Avi 서비스 엔진 상태 보여줘", "Avi 알림 보여줘"],
        "pool": ["Avi 가상 서비스 목록 보여줘", "Avi 서비스 엔진 상태 보여줘", "Avi 알림 보여줘"],
        "serviceengine": ["Avi 가상 서비스 목록 보여줘", "Avi 풀 상태 보여줘", "Avi 알림 보여줘"],
        "alert": ["Avi 심각한 알림만 보여줘", "Avi 다운된 가상 서비스 있어?", "Avi 서비스 엔진 상태 보여줘"],
        "out_of_scope": ["Avi 가상 서비스 목록 보여줘", "Avi 알림 보여줘"],
    }.get(kind, [])
    if "UP 이 아닌 것만" in notes:
        offers = [o for o in offers if "다운된" not in o]
    if "수준 높음만" in notes:
        offers = [o for o in offers if "심각한" not in o]
    return offers[:3]


def kind_of(request: str) -> str:
    text = request or ""
    if (_ALERT.search(text) or (_HEARTBEAT.search(text) and not _HEARTBEAT_STATE.search(text))) and not _ALERT_CONFIG.search(text):
        return "alert"
    if _ALERT_CONFIG.search(text) or _OUT_OF_SCOPE.search(text):
        return "out_of_scope"
    if _SE.search(text) or _HEARTBEAT.search(text):
        # A heartbeat is the engines' -- "heartbeat status" with no SE word is still the SE table, not the VS one (#892 r3).
        return "serviceengine"
    if _POOL.search(text):
        return "pool"
    return "virtualservice"


def _g(obj: Any, *path: str, default: Any = None) -> Any:
    for key in path:
        if not isinstance(obj, dict):
            return default
        obj = obj.get(key)
    return default if obj is None else obj


def _ref_name(ref: Any) -> str:
    """A reference's name. A string ref: "https://ctl/api/pool/pool-1234#web-pool" -> "web-pool"
    (include_name=true adds the #name). An object ref (VsRefs / PoolRefs in the inventory APIs carry
    {"uuid": ...}, sometimes a "ref" or "name" too; #878 review P2): its name, else its ref, else its uuid."""
    if isinstance(ref, dict):
        return str(ref.get("name") or _ref_name(ref.get("ref")) or ref.get("uuid") or "")
    if not isinstance(ref, str):
        return ""
    return ref.split("#", 1)[1] if "#" in ref else ref.rstrip("/").rsplit("/", 1)[-1]


def _refs(items: Any) -> str:
    names = [n for n in (_ref_name(r) for r in (items or [])) if n]
    return ", ".join(names) or "-"


def _state(runtime: Any) -> str:
    raw = _g(runtime, "oper_status", "state", default="")
    return _OPER_KO.get(raw, raw.replace("OPER_", "") if raw else "-")


def _is_up(row: Dict[str, Any]) -> bool:
    return row.get("state") == "UP"


def _score(hs: Any) -> Optional[float]:
    v = _g(hs, "health_score")
    try:
        return round(float(v), 1)
    except (TypeError, ValueError):
        return None


def _as_list(v: Any) -> List[Any]:
    if isinstance(v, list):
        return v
    return [v] if isinstance(v, dict) else []


def _vip(config: Dict[str, Any], runtime: Dict[str, Any]) -> str:
    addrs = [_g(v, "ip_address", "addr") or _g(v, "ip6_address", "addr") for v in _as_list(config.get("vip"))]
    if not any(addrs):
        # Shared VIPs live on the VsVip; the runtime summary still names the address. The SDK models it as one
        # object, older answers as a list -- read both (#878 review P2).
        addrs = [_g(v, "ip_address", "addr") for v in _as_list(runtime.get("vip_summary"))]
    return ", ".join(a for a in addrs if a) or "-"


def _ports(config: Dict[str, Any]) -> str:
    ports = []
    for s in config.get("services") or []:
        p = s.get("port")
        if p is not None:
            ports.append(f"{p}{'/ssl' if s.get('enable_ssl') else ''}")
    return ",".join(ports) or "-"


def _reason(runtime: Any) -> str:
    r = _g(runtime, "oper_status", "reason", default=[])
    if isinstance(r, list):
        r = "; ".join(str(x) for x in r if x)
    return str(r or "")[:120]


def vs_row(item: Dict[str, Any]) -> Dict[str, Any]:
    cfg, rt = item.get("config") or {}, item.get("runtime") or {}
    return {"name": cfg.get("name") or "-", "state": _state(rt), "health": _score(item.get("health_score")),
            "vip": _vip(cfg, rt), "ports": _ports(cfg), "enabled": cfg.get("enabled", True),
            "pool": _ref_name(cfg.get("pool_ref")) or _refs(item.get("pools")),
            "reason": _reason(rt)}


def pool_row(item: Dict[str, Any]) -> Dict[str, Any]:
    cfg, rt = item.get("config") or {}, item.get("runtime") or {}
    total = rt.get("num_servers", len(cfg.get("servers") or []))
    up = rt.get("num_servers_up")
    return {"name": cfg.get("name") or "-", "state": _state(rt), "health": _score(item.get("health_score")),
            "servers_up": f"{up}/{total}" if up is not None else f"?/{total}",
            "vs": _refs(item.get("virtualservices")), "reason": _reason(rt)}


def se_row(item: Dict[str, Any]) -> Dict[str, Any]:
    cfg, rt = item.get("config") or {}, item.get("runtime") or {}
    # 32.1.3 (159 lab, 12-01): config.mgmt_ip_address.addr; older answers carry it on the mgmt vNIC.
    ip = _g(cfg, "mgmt_ip_address", "addr")
    if not ip:
        mgmt = _g(cfg, "mgmt_vnic", "vnic_networks", default=[])
        ip = _g(mgmt[0], "ip", "ip_addr", "addr") if mgmt else None
    return {"name": cfg.get("name") or "-", "state": _state(rt), "health": _score(item.get("health_score")),
            "connected": rt.get("se_connected"), "power": re.sub(r"^(?:SE_POWER_|OPER_)", "", str(rt.get("power_state") or "-")),
            "version": str(rt.get("version") or "-").split("(")[0].strip() or "-",
            "group": _ref_name(cfg.get("se_group_ref")) or "-", "mgmt_ip": ip or "-", "host": _ref_name(cfg.get("host_ref")) or "-",
            "reason": _reason(rt)}


def _when(ts: Any) -> str:
    # With the zone: a Photon VM on UTC would otherwise be read as Korean time (#878 review P3).
    try:
        return _dt.datetime.fromtimestamp(float(ts)).astimezone().strftime("%m-%d %H:%M %Z").strip()
    except (TypeError, ValueError, OSError, OverflowError):
        return str(ts or "-")[:16]


def alert_row(item: Dict[str, Any]) -> Dict[str, Any]:
    return {"time": _when(item.get("timestamp")), "level": _LEVEL_KO.get(item.get("level"), item.get("level") or "-"),
            "raw_level": item.get("level") or "",
            "object": item.get("obj_name") or _ref_name(item.get("obj_uuid")) or "-",
            "summary": _alert_text(item), "epoch": _epoch(item.get("timestamp"))}


def _epoch(ts: Any) -> float:
    try:
        return float(ts)
    except (TypeError, ValueError):
        return 0.0


_FIXED_ZONES = {"Asia/Seoul": _dt.timezone(_dt.timedelta(hours=9), "KST"),
                "Asia/Tokyo": _dt.timezone(_dt.timedelta(hours=9), "JST"), "UTC": _dt.timezone.utc}


def alert_window(text: str, now: Optional[float] = None) -> Tuple[float, float, str]:
    """(start, end, label) when the sentence names a period; (0, 0, "") when it does not ("최근 1시간 Avi 알림" and
    "어제 Avi 알림" listed the same 24 -- 159, 12-02 round 2)."""
    now = _time.time() if now is None else now
    for rx, unit, word in ((_A_MINUTES, 60, "분"), (_A_HOURS, 3600, "시간"), (_A_DAYS, 86400, "일")):
        m = rx.search(text)
        if m:
            n = max(1, int(m.group(1)))
            return now - n * unit, now, f"최근 {n}{word}"
    # The user's calendar: AVI_TZ, default Asia/Seoul like VC_TZ/NSX_TZ (a UTC VM began "오늘" at 09:00 KST, #893 P2-2).
    tz_name = os.getenv("AVI_TZ", "Asia/Seoul").strip() or "Asia/Seoul"
    try:
        zone: Any = ZoneInfo(tz_name)
    except Exception:  # noqa: BLE001 -- a bad zone name is a setting, not a failure of the answer
        # No tzdata on the VM: a fixed offset, as NSX does (_FIXED_ZONES there; #893 review round 2 P2-C).
        zone = _FIXED_ZONES.get(tz_name)
    local = _dt.datetime.fromtimestamp(now, zone) if zone else _dt.datetime.fromtimestamp(now).astimezone()
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    tz = local.strftime("%Z")
    if re.search(r"어제[^,.?!]{0,8}?(?:부터|이후)|since\s*yesterday", text, re.I):
        return midnight - 86400, now, f"어제부터({tz})"
    if re.search(r"어제|yesterday", text, re.I):
        return midnight - 86400, midnight, f"{YESTERDAY_LABEL}({tz})"
    if re.search(r"오늘|today", text, re.I):
        return midnight, now, f"오늘({tz})"
    return 0.0, 0.0, ""


# The one alert window that ends at a past boundary (midnight), not now: the filter does not stretch its end by a second.
YESTERDAY_LABEL = "어제"


def _alert_text(item: Dict[str, Any]) -> str:
    """What the alert is about. On 32.1.3 `summary` is the alert config's generic line ("System-Controller-Alert
    System Alert Triggered", 159 lab 12-01); the event under it says what happened ("License expiry notification.")."""
    events = item.get("events") if isinstance(item.get("events"), list) else []
    said = [str(e.get("event_description") or e.get("event_id") or "").strip().strip("'\"") for e in events if isinstance(e, dict)]
    said = [s for s in said if s]
    head = str(item.get("summary") or item.get("description") or "").strip()
    text = said[0] if said else head
    if said and events[0].get("event_id"):
        text += f" ({events[0]['event_id']})"
    return (text or "-")[:160]


KINDS = {
    "virtualservice": ("/api/virtualservice-inventory", vs_row, "가상 서비스", "개",
                       [("name", "이름"), ("state", "상태"), ("health", "헬스"), ("vip", "VIP"),
                        ("ports", "포트"), ("pool", "풀")]),
    "pool": ("/api/pool-inventory", pool_row, "풀", "개",
             [("name", "이름"), ("state", "상태"), ("health", "헬스"), ("servers_up", "서버 UP/전체"), ("vs", "가상 서비스")]),
    "serviceengine": ("/api/serviceengine-inventory", se_row, "서비스 엔진", "대",
                      [("name", "이름"), ("state", "상태"), ("health", "헬스"), ("connected", "연결"),
                       ("group", "SE 그룹"), ("mgmt_ip", "관리 IP"), ("version", "버전")]),
    "alert": ("/api/alert", alert_row, "알림", "건",
              [("time", "시각"), ("level", "수준"), ("object", "대상"), ("summary", "내용")]),
}


def _cell(v: Any) -> str:
    if v is None:
        return "-"
    if v is True:
        return "예"
    if v is False:
        return "아니오"
    # A 3,000-character name would hold one row over the cap however few rows are left (#882 review P3).
    return str(v).replace("|", "/").replace("\n", " ")[:120]


def _table(rows: List[Dict[str, Any]], cols: List[Tuple[str, str]]) -> str:
    head = "| " + " | ".join(t for _k, t in cols) + " |"
    sep = "|" + "|".join("---" for _ in cols) + "|"
    body = ["| " + " | ".join(_cell(r.get(k)) for k, _t in cols) + " |" for r in rows]
    return "\n".join([head, sep] + body)


class AviService:
    def __init__(self, config: Config, client: AviClient):
        self.config = config
        self.client = client
        self.last_rows: List[Dict[str, Any]] = []

    async def _read(self, path: str, params: Dict[str, Any], pages: int = MAX_PAGES,
                    tenant: Optional[str] = None) -> Tuple[List[Dict[str, Any]], int]:
        """Read up to `pages` pages. Returns the items and the controller's total count -- the caller compares
        the two: an answer from 200 of 350 VSs must say so, never "모두 UP" or "없습니다" (#878 review P1)."""
        items: List[Dict[str, Any]] = []
        count = 0
        for page in range(1, pages + 1):
            data = await (self.client.get(path, dict(params, page=page), tenant=tenant) if tenant
                          else self.client.get(path, dict(params, page=page)))
            results = data.get("results") if isinstance(data, dict) else data
            got = [r for r in (results or []) if isinstance(r, dict)]
            count = int((data.get("count") if isinstance(data, dict) else None) or count or len(got))
            items.extend(got)
            more = isinstance(data, dict) and bool(data.get("next"))
            if not got or len(items) >= count or not more:
                break
        return items, max(count, len(items))

    # Helpers the multi-read answers (check.py) share with the tables here.
    def why(self, e: AviError, path: str) -> str:
        if e.kind == "login":
            return ("Avi Controller 에 로그인하지 못했습니다 (계정·암호 확인 — AVI_USER/AVI_PASSWORD)"
                    if e.status in (401, 403) else f"Avi Controller 에 닿지 못했습니다 ({e.detail})")
        if e.status in (401, 403):
            return f"이 계정으로는 {path} 를 읽을 권한이 없습니다 (HTTP {e.status})"
        return f"Avi 조회 실패 ({e.detail})"

    def failed_text(self, why: str, path: str) -> Dict[str, Any]:
        log.warning("avi %s failed: %s", path, why)
        return {"error": "avi_read", "reply": why + ". 답을 지어내지 않고 여기서 멈춥니다.", "source": "avi",
                "used": {"path": path}}

    @staticmethod
    def vip_text(item: Dict[str, Any]) -> str:
        return _vip(item.get("config") or {}, item.get("runtime") or {})

    @staticmethod
    def vip_of(item: Dict[str, Any]) -> List[str]:
        return [a.strip() for a in AviService.vip_text(item).split(",") if a.strip() and a.strip() != "-"]

    @staticmethod
    def ports_text(config: Dict[str, Any]) -> str:
        return _ports(config)

    @staticmethod
    def when(ts: Any) -> str:
        return _when(ts)

    async def query(self, request: str, name: str = "") -> Dict[str, Any]:
        # The place a members answer goes on from, off the sentence before anything reads it (check.MEMBERS_AFTER): an
        # address or a word inside the mark is no part of the question.
        request, after = check.split_after(request)
        out = await self._query(request, name, after)
        if out.get("kind") != "vrf" and "error" not in out and vrf.chip_for(request):
            # The VRF table offered, never swapped in: which of the two the sentence is about is not guessed (#1071 r3).
            out["next"] = [vrf.CHIP] + [q for q in (out.get("next") or []) if q != vrf.CHIP][:2]
        return out

    async def _query(self, request: str, name: str = "", after: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        kind = kind_of(request)
        name = check.clean_name(name)
        if vrf.takes(request, kind, others=(_SE, _POOL), has_address=bool(check.ips_in(request or ""))
                     or check.IPV4.fullmatch(name or "") is not None,
                     out_of_scope=lambda t: bool(_OUT_OF_SCOPE.search(t) or _ALERT_CONFIG.search(t)),
                     # Asked of the words after the reason clause only: "VRF 상태 요약" and "VrfContext 점검" are about
                     # the VRF, and the summary / check words in them took 16 of 21 VRF sentences (#1072 review P2-1).
                     other_answer=kind == "virtualservice" and self._asked_after_the_vrf_reason(request, name)):
            # Before the out-of-scope words, and only for the sentences vrf.takes says: "VrfContext 가 안 만들어졌어" has
            # "만들어" in it and is the very question that table answers (#1070). A VRF named as the scope of another
            # object, an address to check, an alert or a how-to keeps the answer it had (#1071 review P2).
            return await vrf.answer(self, request, name)
        negated = negated_addresses(request or "", check.ips_in(request or ""), seems=True) if kind == "virtualservice" else []
        only_negated = False
        others_too = (kind == "virtualservice" and (not name or name in check.ips_in(request or ""))
                      and asks_the_others_too(request, check.ips_in(request or "")))
        if negated and check.asks_check(request, name) and not name:
            # The check reads every address in the sentence as its target: one said not to be it is taken out first,
            # as the list leaves it out ("VIP 10.0.0.10 말고 10.0.0.11 접속 안 돼" checked both -- #1072 review r2 P3-c).
            # With no address left the sentence is no check, and the list answers "… 아닌 VS".
            kept = without_spans(request, [(a, b) for _ip, a, b in negated])
            if check.ips_in(kept):
                request = kept
            else:
                only_negated = True
        if check.IPV4.fullmatch(name or "") and (kind == "virtualservice" or (kind == "pool" and check.asks_members(request, ""))):
            # An address given as the name is a VIP (services, a check) or a server's address (members) to look for, not a
            # name ("Avi 에 '10.0.0.10' 인 … 없습니다" -- #932 r2). Only there: an engine, an alert or the pool table keeps it as
            # the name filter it says it applies (#932 review r3 P1-1). Not twice when the sentence has it already (r3 P3-1).
            request, name = (request if name in check.ips_in(request) else f"{request} {name}"), ""
        out_names, out_word = named.names_left_out(request or "") if kind != "out_of_scope" else ([], "")
        if kind == "virtualservice" and name.lower() in [n.lower() for n in out_names] and check.asks_check(request, name):
            # "web-vs 말고 VS 점검" with name=web-vs checked the very service it leaves out (QA of 12-28, P2-4).
            others_too, name = not check.ips_in(request), ""
        # Answers that read more than one inventory (check.py): asked by their own words, never instead of a table the
        # sentence names -- an alert or out-of-scope sentence keeps its answer.
        if kind not in ("alert", "out_of_scope"):
            # name is clean above for every answer, alerts too (#932 review r1 P2-A, r2 P2-1).
            obj = name
            if kind == "virtualservice" and check.asks_summary(request, obj):
                return await check.summary(self, request)
            if kind == "pool" and check.asks_members(request, obj):
                return await check.members(self, request, obj, after)
            if kind in ("virtualservice",) and not only_negated and not others_too and check.asks_check(request, obj):
                return await check.service_check(self, request, obj)
        if kind == "virtualservice" and not name and not _VS_SAID.search(request or "") and not check.ips_in(request or ""):
            if ((_VERSION.search(request or "") or _BACKUP.search(request or "") or _CONTROLLER.search(request or ""))
                    and not _CONTROLLER_WORDS.sub("", request or "")):
                return await self._controller(request)
        of_events = kind in ("virtualservice", "pool", "serviceengine") and bool(_EVENT.search(request or ""))
        if of_events and not name and not named.names(request or "") and not check.ips_in(request or ""):
            return {"reply": "Avi 이벤트 로그는 이 서버가 읽지 않습니다 — 이벤트에서 올라온 알림만 최근 것부터 답합니다(\"Avi 알림 보여줘\").",
                    "kind": "out_of_scope", "source": "avi", "used": {}, "next": ["Avi 알림 보여줘", "Avi 심각한 알림만 보여줘"]}
        if kind == "out_of_scope":
            return {"reply": SCOPE + ". 이 질문(헬스 모니터·인증서·GSLB·WAF·트래픽 지표·설정 방법 등)은 이 서버가 읽지 "
                             "않습니다 — 지어내지 않습니다.", "kind": kind, "source": "avi", "used": {},
                    "next": next_questions(kind, "")}
        path, shape, subject, unit, cols = KINDS[kind]
        with_host = kind == "serviceengine" and bool(_HOST_OF_SE.search(request or ""))
        if with_host:
            cols = cols + [("host", "호스트")]
        name = (name or "").strip()
        # Conditions this table has no filter for are said, each in a line of its own under the head (named.py).
        unapplied: List[str] = []
        if of_events:                     # an object is named: its row as before, and what of the sentence it does not answer
            unapplied.append("Avi 이벤트 로그는 이 서버가 읽지 않습니다 — 아래는 지금 상태입니다.")
        if out_names:
            if name and name.lower() in [n.lower() for n in out_names]:
                name = ""                 # the model gave the very name the sentence leaves out: it was the filter
            if not name:
                unapplied.append(named.not_applied(f"{', '.join(out_names)} {out_word}"))
        not_in = named.name_not_in(request or "") if kind != "alert" else ""
        if not_in and not name:
            unapplied.append(named.not_applied(f"이름에 {not_in} 없음"))
        named_in = _NAME_IN.search(request or "") if kind != "alert" and not name and not not_in else None
        if named_in:
            name = next(g for g in named_in.groups() if g)
        lone = named.lone_names(request or "") if not name and not check.ips_in(request or "") else []
        exact: List[Dict[str, Any]] = []
        asked, one = named.lone_ask(request or "") if not (name or lone or out_names or kind == "alert" or check.ips_in(request or "")) else ("", "")
        lone = [one] if one else lone
        if lone:
            found_kind, exact, missing, broken = await self._objects_named(lone, kind, request or "", any_case=bool(asked))
            if broken and (broken.kind == "login" or (kind != "alert" and not broken.status and path in broken.detail)):
                return self._failed(broken, path)      # the table's own read is this one again: not a second timeout
            if broken:
                unapplied.append(f"{', '.join(repr(n[:60]) for n in lone)} 이름을 찾는 조회가 실패해 이름으로 좁히지 않았습니다.")
            if exact and kind != "alert":
                kind = found_kind
                path, shape, subject, unit, cols = KINDS[kind]
            if exact and asked == "check" and kind == "virtualservice":
                return await check.service_check(self, request, one, exact=True)
            absent = named.absent_line(missing, self.config.tenant)
            if broken or not (exact or absent):
                asked = ""                 # not narrowed to it: "다운됐어?" stays the ones that are not UP
            if absent:
                unapplied.append(absent)
        if kind == "alert":
            params: Dict[str, Any] = {"sort": "-timestamp", "page_size": 100}
            pages = 1
        else:
            params = {"include_name": "true", "page_size": PAGE_SIZE}
            # The name is filtered by the controller, so a VS on page 4 is found (#878 review P1).
            if name:
                params["name.icontains"] = name
            pages = MAX_PAGES
        try:
            items, count = (exact, len(exact)) if exact and kind != "alert" else await self._read(path, params, pages)
        except AviError as e:
            return self._failed(e, path)
        partial = kind != "alert" and len(items) < count
        rows = [shape(i) for i in items]
        notes: List[str] = []
        if kind == "alert" and _OUT_OF_SCOPE.search(request or "") and _HOW_TO.search(request or ""):
            notes.append("해결 방법은 이 서버가 답하지 않음 — 알림만")
        if name:
            key = name.lower()
            field = "object" if kind == "alert" else "name"
            rows = [r for r in rows if key in str(r.get(field, "")).lower()]
            notes.append(f"'{name[:60]}' 가 이름에 든 것만")
        elif exact:
            said = ", ".join(f"'{n[:60]}'" for n in lone)
            if kind == "alert":
                # Bounded as a name: the alerts of "web-vs-2" are not those of "web-vs".
                rx = [re.compile(r"(?<![\w.-])" + re.escape(n) + r"(?![\w-]|\.\w)", re.A) for n in lone]
                rows = [r for r in rows if any(x.search(f"{r.get('object', '')} {r.get('summary', '')}") for x in rx)]
                notes.append(f"{said} 가 대상·내용에 든 것만")
            else:
                notes.append(f"이름이 {said} 인 것만")
        text = request or ""
        # An address standing alone is a VIP; inside a name ("vs-10.1.1.1") or after a version word it is not (#892 P3-3).
        # One reading of "an address in the sentence" with check.py ("VIP10.0.0.10" glued to VIP is the address too): the
        # IP-as-name step above trusts check.ips_in, and two readings dropped the filter in silence (#932 review r4 P2-1).
        ips = check.ips_in(text) if kind == "virtualservice" else []
        if ips:
            # "VIP 192.168.130.3 인 가상 서비스는?" listed all five (159, 12-02 operator run): the address is the filter.
            unknown = sum(1 for r in rows if str(r.get("vip", "-")).strip() in ("", "-"))
            # "10.0.0.5 는 VIP 아니야", "VIP 10.0.0.5 말고": the address is what to leave out, and it was the filter
            # (#1072 review P3-4).
            out_ips = list(dict.fromkeys(ip for ip, _a, _b in negated_addresses(text, ips)))
            spoken = spoken_of_addresses(text, ips)
            in_ips = [ip for ip in ips if ip not in out_ips and ip not in spoken]
            also = [ip for ip in spoken_of_addresses(text, ips, also_only=True) if ip not in out_ips]
            if in_ips and also:
                # "10.0.0.10 말고도 10.0.0.11 인 VS 도": with another address kept, the one said "too" is wanted too --
                # left out, the answer was the other one alone (same review, P3-1). Not one that is doubted ("아닌 것
                # 같은데 10.0.0.11 VS"): that one stays out of the filter (QA r6 P3-2).
                in_ips = [ip for ip in ips if ip in in_ips or ip in also]

            def vips(r: Dict[str, Any]) -> List[str]:
                return str(r.get("vip", "")).replace(" ", "").split(",")
            if in_ips:
                rows = [r for r in rows if any(ip in vips(r) for ip in in_ips)]
            if out_ips:
                # A VS whose VIP was not read is not known to be "not that address": it is counted in the note below,
                # not listed as one -- as the port filter does (#1072 review r9 P3-1).
                rows = [r for r in rows if str(r.get("vip", "-")).strip() not in ("", "-")
                        and not any(ip in vips(r) for ip in out_ips)]
            said = " · ".join(([f"VIP {', '.join(in_ips)} 인 것만"] if in_ips else [])
                              + ([f"VIP {', '.join(out_ips)} {'이' if out_ips[-1][-1] in '013678' else '가'} 아닌 것만"] if out_ips else []))
            if said:
                notes.append(said + (f" — VIP 를 읽지 못한 {unknown}개는 비교하지 못함" if unknown else ""))
        if others_too:
            notes.append(CHECK_ONE)
        if ips:
            # "제외하면 안 돼" keeps the address in; its "안 돼" is no fault word (it cut the list to the ones not UP).
            text = named.KEEP_IN_FAULT.sub(" ", text)
        # "heartbeat 말고 알림", "심각하지 않은 알림" listed the very ones they leave out (12-28). Not without an alert word:
        # "heartbeat 말고 SE 상태" asks for no alerts at all.
        beat = named.heartbeat_aside(text, _HEARTBEAT) if kind == "alert" and _ALERT.search(text) else ""
        severe = named.severe_aside(text, _SEVERE) if kind == "alert" else ""
        if beat == "out":
            rows = [r for r in rows if not _HEARTBEAT.search(str(r.get("summary", "")))]
            notes.append("heartbeat 관련 빼고")
        if severe == "out":
            unread = sum(1 for r in rows if not r.get("raw_level"))
            rows = [r for r in rows if r.get("raw_level") and r["raw_level"] != "ALERT_HIGH"]
            notes.append("수준 높음 빼고" + (f" — 수준을 읽지 못한 {unread}건은 비교하지 못함" if unread else ""))
        if kind == "alert" and _HEARTBEAT.search(text) and not beat:
            # "SE heartbeat 알림 있어?" listed the 24 licence alerts (159, 12-02): only the heartbeat ones, and none is said.
            rows = [r for r in rows if _HEARTBEAT.search(str(r.get("summary", "")))]
            notes.append("heartbeat 관련만")
        alert_cut = "out" in (beat, severe) or bool(exact and kind == "alert")
        alert_short = ""
        if kind == "alert":
            # Topics named together are either one: "CPU, 메모리 알림" ANDed to 0 and said none (#897 review P1-1).
            hit = [(said, label) for asked, said, label in _ALERT_TOPICS if said_unless_negated(asked, text)]
            if hit:
                rows = [r for r in rows if any(said.search(_topic_text(r)) for said, _ in hit)]
                notes.append("·".join(label for _, label in hit) + " 관련만")
                alert_cut = True
            about = about_word(text)
            if about and not name:
                key = about.lower()
                rows = [r for r in rows if key in str(r.get("object", "")).lower() or key in str(r.get("summary", "")).lower()]
                notes.append(f"'{about[:60]}' 가 대상·내용에 든 것만")
                alert_cut = True
            start, end, label = alert_window(text)
            if label:
                # A window that ends now takes the alert of this second (+1); yesterday ends at midnight, and an alert at
                # 00:00:00 is today's only -- with +1 it was in both "어제" and "오늘" (#902, #901 review P3-2).
                # "어제(" exactly: "어제부터(KST)" also starts with "어제" and ends now (R913 P2-1).
                upper = end if label.startswith(YESTERDAY_LABEL + "(") else end + 1
                rows = [r for r in rows if r.get("epoch") and start <= r["epoch"] < upper]
                notes.append(f"{label} 안의 것만")
                alert_cut = True
                oldest = min((r_["epoch"] for r_ in (alert_row(i) for i in items) if r_.get("epoch")), default=0.0)
                if count > len(items) and oldest > start:
                    # Only the newest page is read: when it does not reach back to the period, "none" is not known
                    # (#893 review P1-3).
                    alert_short = (f"읽은 최근 {len(items)}건은 {_when(oldest)} 이후의 것뿐이라 그 앞은 판단하지 못했습니다 — "
                                   f"컨트롤러의 알림은 모두 {count}건입니다.")
            if alert_cut and count > len(items) and not alert_short:
                alert_short = f"컨트롤러의 알림 {count}건 중 최근 {len(items)}건 안에서만 찾았습니다."
        conds, spans = health_conditions(text) if kind != "alert" else ([], [])
        if not conds and kind != "alert":
            m = _HEALTH_NOT.search(text)
            if m and 0 <= float(m.group(1) or m.group(2)) <= 100:
                conds, spans = [("!=", float(m.group(1) or m.group(2)))], [m.span()]
        if kind == "virtualservice":
            pm = _VS_PORT.search(text)
            if pm:
                port = pm.group(1) or pm.group(2)
                also = _PORT_ALSO.match(text[pm.end():pm.end() + 24])
                nm = None if also else _PORT_NOT.match(text[pm.end():pm.end() + 14])
                negated = bool(nm)

                def _ports(r: Dict[str, Any]) -> List[str]:
                    # "443/ssl,80": the port is before the slash.
                    return [p.split("/")[0] for p in str(r.get("ports", "")).replace(" ", "").split(",") if p]
                # A VS whose ports were not read is counted, not dropped silently.
                unknown = sum(1 for r in rows if str(r.get("ports", "-")).strip() in ("", "-"))
                rows = [r for r in rows if str(r.get("ports", "-")).strip() not in ("", "-")
                        and (port in _ports(r)) != negated]
                also_not = bool(also and _ALSO_NOT.match(text[pm.end() + also.end():pm.end() + also.end() + 16]))
                if also and also.group(1) and also_not:
                    rows = [r for r in rows if also.group(1) not in _ports(r)]
                    head_note = f"포트 {port} 쓰고 {also.group(1)} 안 쓰는 것만"
                elif also and also.group(1):
                    rows = [r for r in rows if also.group(1) in _ports(r)]
                    head_note = f"포트 {port}·{also.group(1)} 둘 다 쓰는 것만"
                elif also and also_not:
                    rows = [r for r in rows if all(p == port for p in _ports(r))]
                    head_note = f"포트 {port} 만 쓰는 것만"
                elif also:
                    rows = [r for r in rows if any(p != port for p in _ports(r))]
                    head_note = f"포트 {port} 말고 다른 포트도 쓰는 것만"
                else:
                    head_note = f"포트 {port} " + ("이 아닌 것만" if negated else "인 것만")
                notes.append(head_note + (f" — 포트를 읽지 못한 {unknown}개는 비교하지 못함" if unknown else ""))
                if also:
                    nm = also
                stop = pm.end() + (nm.end() if nm else 0)   # the negation too: "안 쓰는" is no fault word here
                text = text[:pm.start()] + " " * (stop - pm.start()) + text[stop:]   # same length: health spans stay true
        threshold = conds[0] if conds else None
        if conds:
            # "헬스 80 이상": the number is the filter; "이상" here is "or more", never a fault word -- the span read is
            # taken out before the state words are looked at.
            rows = [r for r in rows if all(_passes(r.get("health"), op, value) for op, value in conds)]
            label = {"<": "미만", "<=": "이하", ">": "초과", ">=": "이상", "!=": "아닌 것"}
            notes.append("헬스 " + " · ".join(f"{value:g} {label[op]}" for op, value in conds) + "만")
            for a, b in reversed(spans):
                text = text[:a] + " " + text[b:]
        # After every filter that narrows the set: "UP 아님 N개는 뺐습니다" counts within what was asked (#894 review P1-3).
        all_rows = list(rows)
        if kind == "alert":
            if _SEVERE.search(text) and not severe:
                rows = [r for r in rows if r.get("raw_level") == "ALERT_HIGH"]
                notes.append("수준 높음만")
        elif asked:
            pass                           # "web-vs 다운됐어?" of a service that is UP: its row, not "none"
        elif (_NEGATED.search(text) and not _NOT_UP.search(_NEGATED.sub(" ", text))
              # "web-vs not down?" checks one VS; "which VS are not down?" asks for the list (#897 review P2-3).
              and not _CONFIRM_NOT_DOWN.search(text)):
            # "문제 없는 VS 중 다운된 거": a not-up word outside the negated phrase still asks for the not-up ones.
            rows = [r for r in rows if _is_up(r)]
            notes.append("UP 인 것만")
        elif _NOT_UP.search(_NEGATED.sub(" ", text)):
            rows = [r for r in rows if not _is_up(r)]
            notes.append("UP 이 아닌 것만")
            if re.search(r"이상한|이상해|이상하(?!게)", text) and not threshold:
                # "이상한" may mean an UP one with a low score too: the state is what was filtered, said so.
                notes.append("헬스가 낮은 UP 은 \"헬스 70 미만 VS\" 처럼 점수로 물어보세요")
        if kind != "alert" and (_HEALTH.search(text) or threshold):
            high = bool(_HIGH_FIRST.search(text)) or bool(threshold and threshold[0][0] == ">")
            rows.sort(key=lambda r: (r.get("health") is None,
                                     -(r.get("health") or 0) if high else (r.get("health") or 0)))
            notes.append("헬스 높은 순" if high else "헬스 낮은 순")
        elif kind != "alert":
            rows.sort(key=lambda r: (_is_up(r), str(r.get("name"))))
        shown = rows[: self.config.max_rows]
        filtered = bool(notes) and not (name and len(notes) == 1)
        if kind == "alert":
            # The count is filled in by _fit once it knows how many rows fit (#882 review P2).
            # "(최근 24건 중)" beside "최근 24건" said the same number twice (159, 12-02): only when a filter left fewer.
            head = f"Avi 알림 최근 {_SHOWN}건" + (f" (최근 {len(items)}건 중)" if len(rows) < len(items) else "")
        else:
            total = len(rows) if filtered else (count if not name else len(rows))
            down = sum(1 for r in rows if not _is_up(r))
            if "UP 인 것만" in notes:
                # Never "모두 UP" over a list that was filtered to the UP ones: say what was left out (round 2 P1).
                left_out = sum(1 for r in all_rows if not _is_up(r))
                head = f"Avi {subject} UP {total}{unit}" + (f" — UP 아님 {left_out}{unit}{'은' if unit == '건' else '는'} 뺐습니다" if left_out else "")
            else:
                head = f"Avi {subject} {total}{unit}"
                if rows and not partial:
                    head += f" — UP 아님 {down}{unit}" if down else " — 모두 UP"
                elif rows and down:
                    head += f" — 읽은 것 중 UP 아님 {down}{unit}"
        if notes:
            head += f" ({', '.join(notes)})"
        if kind != "alert" and named.up_not(request or "") and not {"UP 이 아닌 것만", "UP 인 것만"} & set(notes):
            unapplied.append(named.not_applied("UP 아님", f"UP 이 아닌 것만 보려면 \"다운된 Avi {subject} 목록\""))
        if kind == "pool" and named.no_member(request or ""):
            unapplied.append(named.not_applied(named.NO_MEMBER, "서버 UP/전체 칸이 0/0 인 풀입니다"))
        if kind == "serviceengine" and _VS_PER_GROUP.search(request or "") and _VS_SAID.search(request or ""):
            unapplied.append("SE 그룹별 가상 서비스 수는 세지 않았습니다 — 아래는 서비스 엔진과 그 그룹입니다.")
        past = past_said(request) if kind != "alert" else ""
        if past:
            head = (f"지금 상태만 읽습니다 — {'지난 상태의 이력은' if past == '지난' else f'{past}의 상태는'} 이 서버가 알지 못합니다(그때 문제가 없었다는 뜻이 아님). "
                    f"그때 올라온 알림은 \"Avi 알림 보여줘\" 로 볼 수 있습니다.\n\n") + head
        if with_host and any(r["host"] == "-" for r in shown):
            unapplied.append(NO_HOST)
        for line in unapplied:
            head += "\n\n" + line
        if partial:
            head += (f"\n\n주의: 전체 {count}{unit} 중 {len(items)}{unit}만 읽었습니다(한 번에 {PAGE_SIZE * MAX_PAGES}{unit}까지) — "
                     "나머지는 판단하지 않았습니다. 이름(name)으로 좁혀 물어보세요.")
        tenant = f"(테넌트 {self.config.tenant} 기준)" if (self.config.tenant != "admin" or kind != "alert") else ""
        if alert_short and shown:
            head += "\n\n주의: " + alert_short
        if not shown:
            head = head.replace(_SHOWN, "0")
            reply = head + ("\n\n읽은 범위에서 조건에 맞는 것이 없습니다." if (partial or alert_short) else "\n\n지금은 조건에 맞는 것이 없습니다." if past else "\n\n조건에 맞는 것이 없습니다.")
            own = self._controller_addresses(request, ips) if kind == "virtualservice" else []
            if own:
                # Why a VIP list asked by the controller's address may be empty (#959 A-02, A-06).
                reply += "\n\n" + check.controller_hint(own, self.config.host)
            reply += ("\n\n" + alert_short) if alert_short else ""
            reply += ("\n\n" + tenant) if tenant else ""
        else:
            reply, n = self._fit(head, rows, shown, cols, unit, tenant,
                                 each=max(len(str(r["name"])) for r in shown) + 90 if with_host else 0)
            shown = shown[:n]
        # The table is the answer; the same rows again as JSON doubled the size past the cap (NI review #881 P1-3).
        # Tests read them here.
        self.last_rows = [{k: v for k, v in r.items() if k != "raw_level"} for r in shown]
        nxt = next_questions(kind, ", ".join(notes))
        if not shown and kind == "virtualservice" and self._controller_addresses(request, ips) and check.CONTROLLER_NEXT not in nxt:
            nxt = [check.CONTROLLER_NEXT] + list(nxt)       # the hint's question as a chip (#959 A-06)
        if past:
            again = "어제 Avi 알림 보여줘" if past == "어제" else "Avi 알림 보여줘"
            nxt = [again] + [q for q in nxt if q not in (again, "Avi 알림 보여줘")][:2]
        out = {"next": nxt,
               "reply": reply, "kind": kind, "count": count, "read": len(items), "shown": len(shown),
               "source": "avi", "used": {"path": path, "version": self.client.version or "",
                                         "tenant": self.config.tenant}}
        if partial:
            out["partial"] = True
        if with_host and kind == "serviceengine":
            # For the gateway, which reads the host Avi leaves out from vCenter (avisehost.py), as in the check's `engines`.
            out["engines"] = [{"se": r["name"], "state": r["state"], "host": r["host"]} for r in shown]
        return out

    async def _controller(self, request: str) -> Dict[str, Any]:
        """The controller's version, which every sign-in answers with, and what of the controller is not read here."""
        said, text = [], request or ""
        if _VERSION.search(text):
            try:
                # `client.version` may be the API version of the settings, not the controller's own.
                found = self.client.version if self.client.signed_in and not self.config.api_version else await self.client.login(force=True)
            except AviError as e:
                return self._failed(e, "/login")
            said.append(f"Avi Controller 버전은 {found} 입니다(로그인 응답의 값)." if found else "Avi Controller 가 로그인 응답에 버전을 주지 않았습니다.")
        used = {"path": "/login"} if said else {}
        if _CONTROLLER.search(text) or _CLUSTER.search(text):
            said.append("Avi Controller 의 노드·클러스터 상태는 이 서버가 읽지 않습니다 — Avi Controller 화면에서 확인하세요.")
        if _BACKUP.search(text):
            said.append("Avi Controller 의 백업 시각과 설정은 이 서버가 읽지 않습니다 — Avi Controller 화면에서 확인하세요.")
        return {"reply": " ".join(said), "kind": "out_of_scope", "source": "avi", "used": used,
                "next": next_questions("out_of_scope", "")}

    async def _objects_named(self, lone: List[str], kind: str, request: str, any_case: bool = False
                             ) -> Tuple[str, List[Dict[str, Any]], List[str], Optional[AviError]]:
        """(kind, its objects whose names are exactly `lone`, the names that are in no inventory, the read that failed).
        The kind the sentence says is the only one that may answer; with none said ("ks-avi-se2 상태") the one that has
        the name does. A name is called absent only when every inventory was read and none has it even as a part of a name.

        The first inventory is read alone: with the controller down, each further read is another timeout to wait for
        (QA of 12-28, P2-3)."""
        rest = named.without_names(request)
        said = kind == "alert" or bool(_SE.search(rest) or _POOL.search(rest) or re.search(
            r"가상\s*서비스|(?<![A-Za-z0-9])vs(?![A-Za-z0-9])", rest, re.I))
        if said and kind != "alert" and kind_of(rest) != kind:
            return kind, [], [], None      # "web-pool VS 상태": the kind was read off the name itself; left as it was
        order = [kind] if kind in ("virtualservice", "pool", "serviceengine") else []
        order += [k for k in ("virtualservice", "pool", "serviceengine") if k not in order]
        same: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}       # (kind, name) -> the objects of exactly that name
        seen: set = set()
        sure = True

        async def read(k: str, n: str) -> None:
            nonlocal sure
            items, count = await self._read(KINDS[k][0], {"include_name": "true", "page_size": PAGE_SIZE, "name.icontains": n})
            sure = sure and len(items) >= count
            named_so = [(str(_g(i, "config", "name") or ""), i) for i in items]
            if any(n.lower() in have.lower() for have, _ in named_so):
                seen.add(n)
            hits = [i for have, i in named_so if have == n]
            if any_case and not hits:                                          # "WEB-VS 이상 없어?" showed the service that is down
                hits = [i for have, i in named_so if have.lower() == n.lower()]
            if hits:
                same[(k, n)] = hits

        def found(k: str) -> List[Dict[str, Any]]:
            return [i for n in lone for i in same[(k, n)]] if all((k, n) in same for n in lone) else []

        try:
            for n in lone:
                await read(order[0], n)
        except AviError as e:
            return kind, [], [], e
        if kind != "alert" and found(kind):
            return kind, found(kind), [], None
        if kind == "alert" and found(order[0]):
            return kind, found(order[0]), [], None
        got = await asyncio.gather(*(read(k, n) for k in order[1:] for n in lone), return_exceptions=True)
        for g in got:
            if isinstance(g, BaseException) and not isinstance(g, AviError):
                raise g
        if kind == "alert":
            if all(any((k, n) in same for k in order) for n in lone):
                return kind, [i for v in same.values() for i in v], [], None
        elif not said:
            for k in order[1:]:
                if found(k):
                    return k, found(k), [], None
        failed = next((g for g in got if isinstance(g, AviError)), None)
        if failed:
            return kind, [], [], failed
        return kind, [], [n for n in lone if n not in seen] if sure else [], None

    @staticmethod
    def _asked_after_the_vrf_reason(request: str, name: str) -> bool:
        """"VRF 없어서 web-vs 점검", "VRF 없어서 Avi 상태 요약": a check or the summary asked after the VRF as the reason.
        The words after the reason must name what is asked -- the service to check, or Avi / the controller / all of
        it for the summary: "VRF 없는데 왜 그래?" with name "global" and "VRF 없어서 요약하면?" are still about the VRF
        (#1072 review r2 P3-a)."""
        after = vrf.after_the_reason(request)
        if not after or vrf.says_vrf(after):
            # The VRF again after the reason ("VRF 없어서 VRF 전체 정리") is the VRF asked about (#1072 review r3 P3-1).
            return False
        if name and name.lower() in after.lower() and check.asks_check(after, name):
            return True
        return bool(_WHOLE.search(after)) and check.asks_summary(after, "")

    def _controller_addresses(self, request: str, ips: List[str]) -> List[str]:
        """Addresses in the sentence that are, or may be, the controller's: the ones after a controller word, and the
        configured controller's own address though no word says so ("VIP 10.0.0.5 인 VS 목록") -- the check answer knew
        it and the empty list did not (#959 A-06b ②)."""
        own = check.controller_ips(request or "")
        host = check.configured(self.config.host)
        if host and host in ips and host not in own:
            own = own + [host]
        return own

    def _fit(self, head: str, rows: List[Dict[str, Any]], shown: List[Dict[str, Any]], cols, unit: str,
             tenant: str, each: int = 0) -> Tuple[str, int]:
        """The largest table that fits the cap with every note kept -- a cut text once dropped the "read only part"
        and "…외 N" lines it most needed (NI review #881 P1-3 applies here too)."""
        # The cap is for the whole answer on the wire (json, indent 2); the reply leaves room for the fields around it
        # (#882 review P1).
        cap = self.config.max_response_chars - ENVELOPE
        n = len(shown)
        while True:
            part = shown[:n]
            text = head.replace(_SHOWN, str(n)) + "\n\n" + _table(part, cols)
            if len(rows) > n:
                text += f"\n\n…외 {len(rows) - n}{unit}{'은' if unit == '건' else '는'} 줄였습니다."
            reasons = [f"- {r['name']}: {r['reason']}" for r in part if r.get("reason") and not _is_up(r)][:5]
            if reasons:
                text += "\n\nUP 아님 사유:\n" + "\n".join(reasons)
            if tenant:
                text += "\n\n" + tenant
            if len(text) + each * n <= cap or n <= 1:         # `each`: the row's entry in `engines`
                return text, n
            n -= 1

    def _failed(self, e: AviError, path: str) -> Dict[str, Any]:
        if e.kind == "login":
            why = ("Avi Controller 에 로그인하지 못했습니다 (계정·암호 확인 — AVI_USER/AVI_PASSWORD)"
                   if e.status in (401, 403) else f"Avi Controller 에 닿지 못했습니다 ({e.detail})")
        elif e.status in (401, 403):
            why = f"이 계정으로는 {path} 를 읽을 권한이 없습니다 (HTTP {e.status})"
        else:
            why = f"Avi 조회 실패 ({e.detail})"
        log.warning("avi %s failed: %s", path, e)
        return {"error": "avi_" + e.kind, "reply": why + ". 답을 지어내지 않고 여기서 멈춥니다.", "source": "avi",
                "used": {"path": path}}

    async def server_info(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"host": self.config.host, "tenant": self.config.tenant}
        try:
            out["controller_version"] = await self.client.login(force=True)
            out["api_version"] = self.client.version
            for kind in ("virtualservice", "pool", "serviceengine"):
                _items, count = await self._read(KINDS[kind][0], {"page_size": 1}, pages=1)
                out[kind + "_count"] = count
        except AviError as e:
            out["error"] = str(e)
        return out


def iter_kinds() -> Iterable[str]:
    return KINDS.keys()
