"""시간대 조건: 기간 안에서 어느 시각·요일만 볼지("업무 시간", "주말", "야간", "매일 14시~16시"),
그리고 시각(0~23시)별 평균("하루 중 가장 높은 시간대").

2026-10-19 사용자: "시간대" 같은 조건을 더 읽어야 함. 기간(언제부터 언제까지)과 달리 그 기간 안에서
어느 시각만 볼지다 -- 기간을 1시간 묶음으로 받아 KST 시각·요일로 거른다.

tools.py 의 ToolService 에서 옮겼다(2026-10-19 리팩토링). ToolService 의 같은 이름(_time_mask,
_asks_hour_profile, _mask_series, _hour_profile …)은 얇은 위임으로 남는다 -- _metric_query 와
기간을 못 읽었을 때의 안내, 테스트가 그 이름을 부른다. 기간 해석(_parse_time_range)은 tools.py 에 그대로 둔다.
"""
from __future__ import annotations

from contextvars import ContextVar
import datetime as _dt
import re
import sys
import time
import types
from typing import NamedTuple, Optional, Tuple

from . import phrases, suggest, timeofday_before, weekuntil
from .api_client import unit_of

KST = _dt.timezone(_dt.timedelta(hours=9))

WEEKDAYS = frozenset(range(5))
DAILY = re.compile(r"매일|날마다|시간대|마다|every\s*day|daily")
# 과거·저번 + 수는 "지난" + 수와 같은 상대 기간이다(#767 O-53) -- 없으면 "과거 7일 오후 2시부터 4시까지" 가 오늘 14~16시로 읽혔다.
# 과거/저번 + a count is the same relative period as 지난 + a count (#767 O-53): without it "과거 7일 오후 2시부터 4시까지"
# was read as today 14:00-16:00.
RELATIVE_SPAN = re.compile(r"(?:지난|최근|past|last)\s*\d+(?!\d|\s*시(?!간))|(?<![가-힣])(?:과거|저번)\s*\d+|\d+\s*(?:개월|달|주|일)\s*(?:간|동안)")


# "9시부터 18시까지" 를 쓰는 꼴들("9~18시", "09:00~18:00", "9am to 6pm")과, 그것이 어느 날의 것인지 정하는 말. / The ways a range of hours is
# written, and the words that say which day or days it is of.
_PART = r"오전|오후|아침|점심|낮|저녁|밤|새벽"
CLOCKS = re.compile(
    rf"(?<![0-9A-Za-z_:./-])(?:(?<!어젯)(?<!지난)(?<!간)(?P<pa>{_PART})\s*)?(?P<ha>\d{{1,2}})(?:\s*시(?!간|작|스)(?:\s*(?P<ma>\d{{1,2}})\s*분|\s*(?P<xa>반))?|:(?P<ca>[0-5]\d)|(?=\s*[~∼〜–-]\s*\d{{1,2}}\s*시(?!간|작|스)))"
    rf"\s*(?:부터|에서|[~∼〜–-])\s*(?:(?P<pb>{_PART})\s*)?(?P<hb>\d{{1,2}})(?:\s*시(?!간|작|스)(?:\s*(?P<mb>\d{{1,2}})\s*분|\s*(?P<xb>반))?|:(?P<cb>[0-5]\d))(?![\d:])(?:\s*(?:까지|사이))?"
    r"|(?<![0-9A-Za-z_:./-])(?:from\s+)?(?P<he>\d{1,2})(?::(?P<ce>[0-5]\d))?\s*(?P<ae>am|pm)\s*(?:to|until|till|through|[~-])\s*(?P<hf>\d{1,2})(?::(?P<cf>[0-5]\d))?\s*(?P<af>am|pm)(?![a-z])", re.I)
_BARE_CLOCKS = r"(?:" + re.sub(r"\(\?P<\w+>", "(?:", CLOCKS.pattern).replace("(?<![0-9A-Za-z_:./-])", "") + r")"
HOUR_RANGE = CLOCKS          # 두 벌이던 때에는 분이 붙은 범위를 한쪽만 읽었다 / two patterns read the minutes in one place only
# 여러 날: 그 시간대는 날마다의 것이다. / Many days: the hours are of each of them.
_MANY_DAYS = re.compile(r"(?:지난|저번|이번)\s*(?:주(?![가-힣])|달|분기|해)|금주|전월|금월|올해|금년|작년|지난해|\d\s*월(?!\s*\d)(?!요일)|\d\s*분기|[상하]반기|\d{4}\s*년(?!\s*\d)|"
                        r"(?<![a-z])(?:last|this)\s+(?:month|quarter|year)(?![a-z])|일주일|보름|이틀|사흘|나흘|닷새|열흘|며칠|[일이삼사오육칠팔구십]일(?=\s|간|동안)|"
                        r"(?:\d+|한|두|세|석|네|넉|다섯|여섯|일곱|여덟|아홉|열)\s*(?:주일?|달|개월|년)(?!일?\s*전|도|말|요일)")
# 하루를 말한 것. / One day is said.
_A_DAY = re.compile(r"어제|어젯밤|간밤|지난\s*밤|엊저녁|오늘|금일|그제|그저께|내일|모레|익일|[월화수목금토일]요일|\d\s*일(?:\s*전)?(?![가-힣])|\d\s*일\s*전|\d{4}-\d|\d/\d|yesterday|today|tomorrow|"
                    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day", re.I)
_EVERY_DAY = re.compile(r"매일|날마다|(?:날|요일)\s*마다|every\s*day|daily", re.I)
# 이름으로 말한 날("크리스마스", "추석"): 어느 날인지 읽지 못한다. / A day said by its name, which is not read.
_NAMED_DAY = re.compile(r"크리스마스|성탄|(?<![가-힣])설(?:날|\s*연휴)?(?=\s|에)|추석|연휴|명절|(?<![가-힣])신정|휴일|(?<![가-힣])[가-힣]{2,3}절(?=\s|에|날)|(?<![가-힣])[가-힣]{0,4}날(?=\s|에)|christmas|holiday", re.I)
# "월말 9시부터 18시까지" 의 월말은 날이지만 "월말 보고용" 은 아니다: 시각 바로 앞에서만 본다. / A part of a month is the day only right before the hours, not in "월말 보고용".
_NAMED_PART = re.compile(r"(?:월말|월초|연말|연초|주초)\s*(?:에|의)?\s*$")


def _named_day(text: str, clock) -> Optional["re.Match"]:
    return _NAMED_PART.search(text[:clock.start()]) or _NAMED_DAY.search(CLOCKS.sub(lambda m: " " * len(m.group(0)), text))


# 다른 때를 말한 문장: 날을 말하지 않은 것이 아니다. / Some other time is said, so the day is not left out.
_ANOTHER_TIME = re.compile(
    r"어제|어젯밤|간밤|지난\s*밤|엊저녁|오늘|금일|그제|그저께|내일|낼|모레|익일|당일|전날|이튿날|yesterday|today|tomorrow|tonight|[월화수목금토일]요일|(?:mon|tues|wednes|thurs|fri|satur|sun)day|주말|평일|주중|weekend|weekday|"
    r"매일|날마다|(?:날|요일)\s*마다|시간대|every\s*day|daily|(?:업무|근무)\s*시간|(?:business|working)\s*hours|야간|(?<![\w-])night(?![\w-])|새벽|자정|정오|"
    r"(?:지난|저번|이번|최근|과거|다음|돌아오는|오는)\s*(?:\d|주|달|해|분기|며칠|몇|[한두세석네넉]\s|일주일)|금주|차주|일주일|보름|이틀|사흘|나흘|열흘|반년|며칠|"
    r"(?<![a-z])(?:last|past|this|next|since)\s|\d\s*(?:일|주|개월|달|년|월|분기)(?![가-힣]*\s*사용률)|\d\s*(?:분|시간)\s*(?:전|동안|간(?!격)|이내)|\d{4}-\d|\d/\d|"
    r"[한두세석네]\s*달|\d\s*시(?!간)|\d:\d\d", re.I)


# What is asked for, or the end, right behind a word. "전" there is "before", and a zone's name the zone of the hours; before a thing they are of that thing: "9시~18시 전 호스트" is
# of every host and "어제 CST 클러스터" of a cluster of that name. "이전 작업" and "이전 중" are a migration. The same in Operations and Logs (gateway/tests/test_period_agree).
_ASKED_NEXT = (r"(?=\s*(?:$|[,.?!)\]]|에러|오류|경고|심각|치명|주요|중요|새로|미해결|로그|알림|알람|경보|이벤트|이슈|문제|장애|메시지|기록|내역|원인|추이|추세|사용(?!자)|평균|최대|최소|최고|피크|상태|현황|요약|메모리|드롭|재부팅|재시작"
               r"|보여|알려|있|어땠|어때|뭐|몇|(?i:(?:cpu|gpu|mem(?:ory)?|errors?|warnings?|alerts?|alarms?|events?|issues?|logs?|usage|trend|critical|show|list)(?![a-z])|[a-z][\w.-]*\d)))")
# The words a sentence is asked with, up to its end. Behind a range of hours "전" is "every" ("전 호스트", "전 로그 서버", "전 CPU 높은 VM", "전 H100 서버") unless nothing but
# these follows it ("전 알림", "전 에러 로그", "전 esx08 CPU"). It was the other way round, by a list of the things there may be one of every, and each review found things not in it.
# No word here may be read two ways (one the start of another, or a digit that may be either of two): each doubles the time of a long sentence.
_TO_THE_END = (r"(?=\s*[,.?!)\]]|(?:[\s,]*(?:(?<![A-Za-z0-9_.-])[A-Za-z][A-Za-z_.-]*\d[A-Za-z0-9_.-]*(?![A-Za-z0-9_.-])|에러|오류|경고|심각한?|치명적?인?|주요|중요한?|새로운?|미해결|로그|알림|알람|경보|이벤트|이슈|문제|장애|메시지|기록|내역|원인|분석|추이|추세|사용[률율량]?"
               r"|평균|최대|최소|최고|피크|상태|현황|요약|목록|건수|메모리|드롭|재부팅|재시작|조회|확인|정리|보여|알려|줘|주세요|해|좀|있었?|어땠|어때|뭐|몇|건|야|어|나|요|지"
               r"|(?<![A-Za-z])(?i:cpu|gpu|mem(?:ory)?|errors?|warnings?|alerts?|alarms?|events?|issues?|logs?|usage|trend|critical|show|list)(?![A-Za-z]))(?:은|는|이|가|을|를|의|에서|에|도|만|와|과)?)*[\s,.?!~)\]]*$)")
_MOVED_PAST = (r"이후|이전(?:에|의|까지|부터|(?!\s*이벤트)" + _TO_THE_END + r")|직전|직후|전(?:에|의|까지|부터|(?![가-힣])" + _TO_THE_END + r")|후(?![가-힣])|뒤(?!쪽|\s*(?:랙|열|단|칸)(?![가-힣]))|끝난|지나|지난\s*(?:뒤|후)")
# End of what the two share.


# "9시부터 18시까지 빼고": 그 밖의 시각이다. / Every hour but those.
_HOURS_TURNED_DOWN = re.compile(r"\s*(?:은|는|을|를|만)?\s*(?:빼|뺀|제외|말고|아닌|이외|외(?=[에의\s])|" + _MOVED_PAST + r")")
_TO_COME = r"(?:내일|낼(?![가-힣])|모레|익일|tomorrow|다음\s*(?:주|달))"


class Hours(NamedTuple):
    said: str                   # "9시부터 18시까지"
    span: Tuple[int, int]
    running: bool               # begun and not over: read up to now


def _minute(part: Optional[str], hour: str, minute: Optional[str], half: Optional[str] = None) -> Optional[int]:
    h, m = int(hour), 30 if half else int(minute or 0)
    if part in ("오후", "저녁", "밤", "낮", "점심", "pm") and h < 12 and not (part in ("낮", "점심") and h > 6):
        h += 12
    elif part in ("오전", "새벽", "아침", "am", "밤") and h == 12:
        h = 0
    return h * 60 + m if h * 60 + m <= 1440 and m < 60 else None


def _clock_minutes(m) -> Optional[Tuple[int, int]]:
    """범위의 (시작, 끝)을 0시부터의 분으로; 끝이 시작보다 이르면 다음 날이다. / The range in minutes from midnight; an end before the start is the next day's."""
    if m["he"]:
        a, b, bare = _minute(m["ae"].lower(), m["he"], m["ce"]), _minute(m["af"].lower(), m["hf"], m["cf"]), False
    else:
        a = _minute(m["pa"], m["ha"], m["ma"] or m["ca"], m["xa"])
        b, bare = _minute(m["pb"], m["hb"], m["mb"] or m["cb"], m["xb"]), not m["pb"]
    if a is None or b is None or a == 1440 and b != 0:
        return None
    if a == b or a % 1440 == b % 1440:
        return a % 1440, a % 1440 + 1440      # "9시부터 9시까지", "0시부터 0시까지": a day round
    if bare and m["hb"] == "12" and a >= 780 and b >= 720:
        b -= 720                # "18시부터 12시까지" 의 12시는 "낮" 이 없으면 자정이다 / midnight, with no "낮" said
    elif b < a and bare and a < b + 720 and (int(m["ha"]) <= 12):
        b += 720                # "9시부터 6시까지", "오후 2시부터 4시까지"; not "22시부터 6시까지"
    return a, b + 1440 if b < a else b


def nearest_hours(request: str, now_ms: int) -> Optional[Hours]:
    """날을 말하지 않은 "9시부터 18시까지": 가장 가까운 지난 그 시간대. 오늘 것이 시작했으면 오늘(끝나지 않았으면 지금까지), 아니면 어제 시작한 것.

    오늘의 시각으로만 읽던 때에는 같은 문장이 자정부터 9시까지는 기간 없음(1년 전체, 기본 7일, 모든 알림)이었고 9시 1분에는 1분이었다(QA 12-25).
    날·주·달·길이·다른 시각을 함께 말했으면 None -- 그 말이 어느 날인지 정한다.

    "9시부터 18시까지" with no day said: the nearest one past. Today's once it has begun (up to now while it lasts), else the one that began yesterday.
    Read as today's only, the same sentence had no period at all from midnight to nine (a year, seven days, every alert) and one minute at 9:01."""
    text = (request or "").lower()
    found = list(CLOCKS.finditer(text))
    rest = CLOCKS.sub(" ", text)
    if len(found) != 1 or _ANOTHER_TIME.search(rest) or _MANY_DAYS.search(rest) or _named_day(text, found[0]):
        return None
    clock = _clock_minutes(found[0])
    if clock is None or _HOURS_TURNED_DOWN.match(text, found[0].end()):
        return None
    midnight = (now_ms + 9 * 3_600_000) // 86_400_000 * 86_400_000 - 9 * 3_600_000
    begin, end = (midnight + x * 60_000 for x in clock)
    # 어젯밤에 시작해 아직 끝나지 않은 것이 오늘 밤보다 먼저다(00:15 의 "22시부터 6시까지"). / Last night's, still running, comes before tonight's.
    if begin >= now_ms:
        begin, end = begin - 86_400_000, end - 86_400_000
    return Hours(found[0].group(0).strip(), (begin, min(end, now_ms)), end > now_ms)


def hours_line(hours: Hours) -> str:
    """읽은 날짜를 말하는 한 줄. / The line that says which day was read."""
    a, b = (_dt.datetime.fromtimestamp(ms / 1000, KST) for ms in hours.span)
    to = b.strftime("%H:%M" if a.date() == b.date() else "%m-%d %H:%M")
    if hours.running:
        return f"'{hours.said}' 는 날을 말하지 않아 지금 진행 중인 {a:%m-%d %H:%M} ~ {to}(지금까지)로 읽었습니다(still running, read up to now)."
    return f"'{hours.said}' 는 날을 말하지 않아 가장 가까운 지난 {a:%m-%d %H:%M} ~ {to} 로 읽었습니다(the nearest past one)."


def each_days_hours(request: str) -> str:
    """여러 날의 날마다의 시간대("지난달 9시부터 18시까지", "매일 9시~18시")면 그 시각의 말, 아니면 "". / The hours, where they are of each of many days."""
    low = (request or "").lower()
    found = list(CLOCKS.finditer(low))
    return found[0].group(0).strip() if len(found) == 1 and _each_day(low, CLOCKS.sub(" ", low)) else ""


_LAST_NIGHT = re.compile(r"(?<![가-힣])(?:어젯\s*밤|지난\s*밤|간밤)\s*(?:에|의)?\s*")
_BUSINESS = re.compile(r"(?:업무|근무)\s*시간대?|(?:business|working)\s*hours", re.I)
BUSINESS_HOURS = (9, 18)          # time_mask 의 업무 시간과 같다 / the ones time_mask filters by


# "간밤부터 오늘까지": 오늘 0시부터였고, "어젯밤부터 오늘까지" 는 아침 9시에서 끝났다(#1195 T-11). 그 밤이 시작하는 어제 18시부터다. 히트맵은 제 기간을 스스로 읽는다.
# It began at midnight, and "어젯밤부터 오늘까지" ended at nine this morning: from 18:00 yesterday, when that night begins. The heatmap reads its own periods.
_NIGHT_TO_TODAY = re.compile(r"(?<![가-힣])(?:어젯\s*밤|어제\s*밤|지난\s*밤|간밤)\s*(?:부터|이후로?)\s*(?P<end>(?:오늘|지금|현재)\s*까지|오늘\s*(?:(?:오전|오후|아침|새벽|저녁|밤)\s*)?\d{1,2}\s*시(?:\s*\d{1,2}\s*분|\s*반)?\s*까지)(?!\s*(?:말고|빼고|제외))")


def night_to_today(request: str) -> str:
    text = request or ""
    found = list(_NIGHT_TO_TODAY.finditer(text))
    if len(found) != 1 or not phrases.one_time(text) or COMPARED.search(text) or "비교" in text or re.search(r"히트맵|heat\s*map", text, re.I):
        return text
    m = found[0]
    end = re.sub(r"^(?:오늘|현재)(?=\s*까지)", "지금", m["end"])           # outside the f-string: no backslash in one before Python 3.12
    return f"{text[:m.start()]}어제 18시부터 {end}{text[m.end():]}"


def last_night(request: str) -> str:
    """"어젯밤 22시부터 6시까지" 를 "어제 22시부터 오늘 6시까지" 로 쓴 문장, 그런 말이 없거나 밤의 시각이 아니면("어젯밤 14시부터") 그대로. 어젯밤은 하나라 어느 날인지
    정해져 있는데 날을 못 읽었다고 되물었다(결정 12-25). 시작은 어제 18시부터 오늘 9시 사이의 그 시각, 끝은 그 뒤 처음 오는 그 시각이다.
    The sentence with last night's hours written with their days, or as it was. There is one last night, so the day is settled; it was asked back as
    unread. The start is that clock between yesterday 18:00 and today 9:00, the end the first such clock after it."""
    night = _LAST_NIGHT.search(request or "")
    if night:
        # "어젯밤 22시부터 오늘 6시까지": 끝의 "오늘" 이 끼면 범위로 보이지 않아 18시~9시를 읽었다. / With "오늘" at its end it was no range, and 18:00-09:00 was read.
        head = re.match(rf"(?:(?:{_PART})\s*)?(?:\d{{1,2}}\s*시(?:\s*(?:\d{{1,2}}\s*분|반))?|\d{{1,2}}:[0-5]\d)\s*(?:부터|에서|[~∼〜–-])\s*(?=오늘)", request[night.end():])
        if head:
            at = night.end() + head.end()
            read = last_night(request[:at] + re.sub(r"^오늘\s*(?:의\s*)?", "", request[at:]))
            return read if re.search(r"부터 오늘 \d", read) and not _LAST_NIGHT.search(read) else request
    m = CLOCKS.match(request, night.end()) if night else None
    if m is None or m["he"] or len(list(CLOCKS.finditer(request))) != 1 or _HOURS_TURNED_DOWN.match(request, m.end()):
        return request

    def after(floor: int, part, hour, minute, half, of_24=False):
        bare = part in (None, "밤")
        first = _minute(None if bare else part, hour, minute, half)
        if first is None:
            return None
        if of_24 and bare and int(hour) == 12:
            first -= 720                                # 자정 / midnight
        hours = [first % 1440] + ([(first + 720) % 1440] if bare and int(hour) <= 12 and not of_24 else [])
        return min((h + day for h in hours for day in (0, 1440) if h + day >= floor), default=None)
    begin = after(1080, m["pa"], m["ha"], m["ma"] or m["ca"], m["xa"])          # minutes from yesterday's midnight; 18:00 on
    end = after(begin + 1, m["pb"], m["hb"], m["mb"] or m["cb"], m["xb"], int(m["ha"]) > 12) if begin is not None else None       # "18시부터 9시까지" 의 9시는 아침이다 / the morning's
    if end is None or begin >= 1440 + 540 or end > 1440 + 720:
        return request

    # 자정 직후의 "지난밤 1시부터 3시까지": 오늘 1시는 아직 오지 않았으니 하루 앞의 밤이다. Logs 도 그렇게 읽는다. / Just after midnight today's one o'clock has not come:
    # the night before, as Logs reads it.
    now = _dt.datetime.fromtimestamp(time.time(), KST)
    today = ("오늘", "어제") if begin < 1440 or begin - 1440 < now.hour * 60 + now.minute else ("어제", "그제")

    def said(at: int) -> str:
        return f"{today[0] if at >= 1440 else today[1]} {at % 1440 // 60}시" + (f" {at % 60}분" if at % 60 else "")
    return f"{request[:night.start()]}{said(begin)}부터 {said(end)}까지{request[m.end():]}"


_NIGHT_HOUR = re.compile(r"(?<![가-힣])(?:어젯\s*밤|지난\s*밤|간밤)\s*(?:에|의)?\s*(?P<part>새벽|오전|오후|밤)?\s*(?<!\d)(?P<h>\d{1,2})(?:\s*시(?!간)(?:\s*(?P<m>[0-5]?\d)\s*분(?!\s*(?:간|동안))|\s*(?P<half>반)(?:(?![가-힣])|(?=(?:에는?|의|부터|이후|전후|까지|쯤|경)(?![가-힣]))))?|:(?P<c>[0-5]\d)(?![\d:]))(?:\s*(?:쯤|경(?![가-힣])))?")
# "간밤 esx08 2시 알림": 이름이 밤과 그 시각을 떼어 놓아 시각이 말없이 버려졌다(#1195 T-16). / With a name between them the hour of the night was dropped unsaid.
_NAME_IN_NIGHT = re.compile(r"(?<![가-힣])(?P<night>(?:어젯\s*밤|지난\s*밤|간밤)(?:에)?)\s+(?P<name>(?=[\w.-]*\d)[A-Za-z][\w.-]*)\s+(?P<hour>(?:(?:새벽|밤)\s*)?\d{1,2}\s*시(?!간)(?:\s*(?:[0-5]?\d\s*분|반))?(?:에|쯤|부터)?)(?=\s)", re.A)
_AT_THAT_HOUR = re.compile(r"(?:\s*전후(?:로|에)?|에는|에|의)?(?=[\s,.?!]|$)(?!\s*(?:부터|에서|까지|이후|이래|이전|[전후뒤](?:에(?:는)?)?(?![가-힣])|동안|말고|빼고|제외|[와과](?![가-힣])|이?랑(?![가-힣])|하고(?![가-힣])|및|[~∼〜–,·/&-]))")
# 그 시각부터: 길이를 말하면 그만큼, 아니면 지금까지. "까지"·"전" 은 읽지 않는다: 그 밤의 18시부터인지 그 날 0시부터인지 두 뜻이다. / From that clock on, for as long as is said or up to
# now. "까지" and "전" are not read: from that evening on, or from midnight?
_LONG_FROM = re.compile(r"\s*부터\s*\d{1,2}\s*시간(?!\s*(?:단위|간격|마다|평균|전))(?:\s*동안)?")
_FROM_ON = re.compile(r"\s*(?:부터(?:\s*오늘\s*까지)?|이후(?:에는|에|로|부터)?)(?=[\s,.?!]|$)(?!.*까지)")         # "2시부터 오늘 오전까지": 끝이 따로 있다 / an end of its own
_ANOTHER_CLOCK = re.compile(r"\d\s*시(?!간)|\d:\d\d|자정|정오|\d\s*(?:시간|분)(?![가-힣]*\s*(?:단위|간격))")


def night_hour(request: str) -> Tuple[str, str]:
    """("간밤 2시", 그 앞뒤 1시간을 날과 함께 쓴 문장). 읽지 못하면 말만, 그런 말이 없으면 둘 다 "". 낮 2시부터 지금까지를 읽었다. 하루의 한 시각을 앞뒤 1시간으로 읽는 것은 Logs 와
    같다: 6~11시는 어제 저녁, 12·1~5시는 오늘 새벽.
    The words, and the sentence with the hour either side of that clock written with its day; the words alone where they are not read. Two in the afternoon up to now was
    answered. Logs reads the same: six to eleven are yesterday evening's, twelve and one to five this morning's."""
    text = _NAME_IN_NIGHT.sub(lambda m: f"{m['night']} {m['hour']} {m['name']}", request or "", count=1)
    m = _NIGHT_HOUR.search(text)
    if m is None or CLOCKS.match(text, _LAST_NIGHT.match(text, m.start()).end()) or not phrases.one_time(text) or COMPARED.search(text) or "비교" in text or _ZONED.search(text):
        return "", ""                                       # "간밤 2시부터 4시까지" 는 last_night 가 읽는다 / a range is last_night's
    said, hour, part = m[0].strip(), int(m["h"]), m["part"]
    at, long = _AT_THAT_HOUR.match(text, m.end()), _LONG_FROM.match(text, m.end())
    on = None if long else _FROM_ON.match(text, m.end())
    rest = text[:m.start()] + " " + text[(long or on or at or m).end():]
    if (at or long or on) and not said.startswith("어젯") and part in ("새벽", "오전", "오후") and not _ANOTHER_CLOCK.search(rest) and not _asks_no_more(rest):
        if part == "오후" and 6 <= hour <= 11 and not (long or on):
            # 23시 40분에 물은 "간밤 오후 11시 배포 이후" 가 오늘 23시부터였다(#1195 T-21): 간밤의 오후 11시는 어제다. / Asked at 23:40 it was today's 23:00; that night's is yesterday's.
            half = " 30분" if m["half"] else f" {int(m['m'] or m['c'])}분" if int(m["m"] or m["c"] or 0) else ""
            return "", f"{text[:m.start()]}어제 {hour + 12}시{half}{text[m.end():]}"
        return "", ""                                       # "간밤 새벽 2시 배포 이후": 새벽 2시부터 지금까지로 옳게 읽혔다 / was read rightly, from two in the morning up to now
    if not (at or long or on) or _ANOTHER_CLOCK.search(rest) or not _asks_no_more(rest):
        return (said + re.match(r"[^\s,.?!]*(?:\s+(?:부터|이후|이전|까지|전에?|후에?|뒤에?|말고)(?![가-힣]))?", text[m.end():])[0]).strip(), ""
    today = hour in (0, 12) and part != "오후" or 1 <= hour <= 5 and part != "오후" or hour == 6 and part in ("새벽", "오전")
    evening = 6 <= hour <= 11 and part in (None, "밤", "오후") or 18 <= hour <= 23 and part in (None, "밤")
    if not today and not evening:
        return said, ""                                     # "간밤 14시", "간밤 오전 9시"
    now = _dt.datetime.fromtimestamp(time.time(), KST)
    minute = 30 if m["half"] else int(m["m"] or m["c"] or 0)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    clock = midnight + _dt.timedelta(hours=hour % 12 if today else hour % 12 + 12 - 24, minutes=minute)

    def written(t):
        return f"{'오늘' if t >= midnight else '어제'} {t.hour}시" + (f" {t.minute}분" if t.minute else "")
    if clock > now:
        # 아직 오지 않았다고 답한다. 분을 버리면 2시 15분에 물은 "간밤 2시 30분" 이 2시부터였다. / It is answered that it has not come; with its minutes dropped, "간밤 2시 30분" asked at 02:15 was from two on.
        return said, f"{text[:m.start()]}{written(clock)} {text[(long or on or at).end():]}"
    if long:
        return "", f"{text[:m.start()]}{written(clock)}{text[m.end():]}"
    if on:
        return "", f"{text[:m.start()]}{written(clock)}부터 지금까지 {text[on.end():]}"
    hour_ = _dt.timedelta(hours=1)
    return said, f"{text[:m.start()]}{written(clock - hour_)}부터 {written(clock + hour_)}까지 {text[at.end():]}"


def night_deed(request: str) -> str:
    """"간밤 2시에 재부팅한 esx08 알림" 을 "오늘 새벽 2시에 …" 로 쓴 문장, 그런 꼴이 아니면 그대로. 무엇을 한 때라 night_hour 는 읽지 않고, 낮 2시부터의 알림이 나갔다(#1195 T-16). 때를 하나만 말한
    문장만: 둘이면 그 시각은 물은 때가 아니다.
    The sentence with the hour of the night written with its day, or as it was: night_hour leaves the time of a deed alone, and the alerts from two in the afternoon were given.
    Of a sentence with one time only: of two, that hour is not the one asked of."""
    text = request or ""
    m = _NIGHT_HOUR.search(text)
    if m is None or m["part"] in ("오전", "오후") or not re.match(r"\s*에\s", text[m.end():]) or phrases.one_time(text) or len(phrases.times(text)) != 1:
        return request
    hour, minute = int(m["h"]), 30 if m["half"] else int(m["m"] or m["c"] or 0)
    if not (hour in (0, 12) or 1 <= hour <= 5 or 6 <= hour <= 11 and m["part"] != "새벽"):
        return request
    today = hour in (0, 12) or hour <= 5
    clock = hour % 12 if today else hour + 12
    now = _dt.datetime.fromtimestamp(time.time(), KST)
    if today and (clock, minute) > (now.hour, now.minute):
        return request                                      # 아직 오지 않은 때 / not come yet
    return f"{text[:m.start()]}{'오늘' if today else '어제'} {clock:02d}:{minute:02d}{text[m.end():]}"


# 문장 전체가 분명할 때만 새로 읽는다. / A sentence is read anew only when it is clear as a whole: with its time taken out, nothing may be left but names, metrics and the words of asking. "내일 장애 보고용 …",
# "월요일 점검한 esx08 …" and "월요일 9시 전 …" were read by the time word alone. The same words in both products (gateway/tests/test_period_agree).
_PLAIN_KO = (r"에러|오류|경고|심각한?|치명적?인?|주요|중요한?|새로?운?|미해결|미해소|진행|열린|열려|알림|알람|경보|이벤트|이슈|문제|장애|로그|메시지|기록|내역|이력|패턴|원인|드롭|재부팅|재시작|실패|연결|끊김|끊긴|다운|인증서?|접속|로그인|커널|응답|타임아웃|파드|포트|링크|지연"
             r"|메모리|디스크|네트워크|스토리지|데이터스토어|프로세서|사용[률율량]|추이|추세|그래프|차트|히트맵|평균|최대|최소|최고|최저|피크|값|현황|요약|부하|성능|상태|통계|수치|데이터"
             r"|전체|모든|호스트|서버|클러스터|가상|머신|가상머신|상위|하위|순위|개수|건수|갯수|목록|리스트|종류|제품|것만?|거|중|동안|하루|하루치|각|쪽|만"
             r"|보여|알려|찾아|뽑아|조회|확인|정리|분석|요약|말해|궁금|줘요?|주세요|주라|줄래요?|해줘요?|해주세요|해|해봐|봐줘|부탁해?|좀|뭐야?|뭐가|뭐뭐|무엇|무슨|어떤|어떻게|어때요?|어땠어요?|어땠나요?|얼마나?|얼마야|얼마였어|몇|건|개"
             r"|있어요?|있었어요?|있나요?|있었나요?|있는지|있었는지|있을까|없어|없었어|없나요?|발생한?|발생했어|났어|난|떴어|뜬|나온|나왔어|생긴|였는데|났는데|있었는데|높아|높았어|낮아|낮았어|돼|됐어|야|이야")
_PLAIN_EN = (r"errors?|warnings?|critical|alerts?|alarms?|events?|issues?|logs?|messages?|show|list|get|give|find|see|me|us|the|a|an|any|all|of|on|for|at|in|is|are|was|were|there|what|which|how|many|much|did|do|we|have|had|please|count|number"
             r"|cpu|gpu|memory|mem|ram|disk|network|storage|usage|utili[sz]ation|hostd|vpxa|vpxd|vmkernel|vobd|fdm|syslog|psod|apd|pdl|ntp|ssh|nic|link|vsan|nfs|iscsi|nvme|scsi|esxi?|vcenter|nsx|harbor|kubelet|vmotion|oom|reboot|trend|chart|graph|average|avg|max|min|peak|hosts?|vms?|clusters?|servers?")
_PLAIN = re.compile(rf"(?:(?:{_PLAIN_KO}){{1,6}}|{_PLAIN_EN}|[a-z][\w.-]*[\d.-][\w.-]*|\d{{1,3}}(?:\.\d{{1,3}}){{3}}|\d{{1,3}}\s*(?:개|건|위|줄))"
                    r"(?:에서는|에서|에는|에|의|은|는|이|가|을|를|도|만|으로|로|와|과|이랑|랑)?|에는?|의|에서|에만|에서만|은|는|만|동안|자|분|쯤|경|내내|종일", re.I)


def other_words(text: str) -> Tuple[str, ...]:
    """The words of the text that are no name, metric or word of asking."""
    words = (w.strip(",.?!()[]\"'~:·") for w in (text or "").split())
    return tuple(w for w in words if w and not _PLAIN.fullmatch(w))


_OF_A_PERIOD = re.compile(r"(?<![가-힣A-Za-z0-9_.-])(?:(?:지지난|지난|최근|과거|이번|저번|올해|금년|작년|재작년|지난해|금주|금월|전월|오늘|어제|그제|그저께|어젯밤|간밤|이틀|사흘|나흘|열흘|일주일|보름|한|두|세|주말|평일|주중|주|달|분기|해|[상하]반기|[월화수목금토일]요일"
                          r"|\d{4}-\d\d-\d\d|\d{1,2}/\d{1,2}|\d{1,2}:\d\d|\d{1,4}\s*(?:년|개월|월|일|주일?|달|시간|시|분기|분)|오전|오후|새벽|저녁|밤|지금|현재|last|past|this|today|yesterday|week|month|year|days?|weeks?|hours?|months?|\d{1,3}(?!\d))"
                          r"\s*(?:(?:동안|간|전|부터|까지|이후|이래|에|의|[~∼〜–-])\s*){0,3}){1,8}(?![가-힣A-Za-z0-9_.])", re.I)


def without_periods(text: str) -> str:
    return _OF_A_PERIOD.sub(" ", text)


# 밤의 한 시각을 새로 읽는 문장에 남아도 되는 말: 대상, 무엇을, 보여 달라는 말뿐이다. "어젯밤 2시 배포 이후 알림" 을 앞뒤 1시간으로 읽어 있던 알림이 0건이었다. 일어난 일의 말을 모아
# 빼면 끝이 없으므로, 여기 없는 말이 하나라도 있으면 읽지 않는다.
# What may be left of a sentence whose hour of the night is read anew: the object, what of it, and the asking. "어젯밤 2시 배포 이후 알림" was read as the hour either side and its
# alerts were none. Words for what happened have no end, so with any word not here the hour is not read.
_HAPPENED = {"진행", "열린", "열려", "문제", "장애", "재부팅", "재시작", "실패", "연결", "끊김", "끊긴", "다운", "접속", "로그인", "중", "동안", "하루", "하루치", "난", "생긴", "였는데", "났는데", "있었는데"}
_ASKED = re.compile(rf"(?:(?:{'|'.join(w for w in _PLAIN_KO.split('|') if w not in _HAPPENED)}|왜|이유|해결|조치|방법|계속){{1,6}}|{'|'.join(w for w in _PLAIN_EN.split('|') if w != 'reboot')}"
                    r"|(?!(?:utc|gmt)[+-]?\d)[a-z][a-z0-9_.-]*[\d-][a-z0-9_.-]*|\d{1,3}(?:\.\d{1,3}){3}|\d{1,3}(?:개|건|위|줄))(?:에서|의|은|는|이|가|을|를|도|만|로|와|과|이랑|랑)?", re.I)


def _asks_no_more(text: str) -> bool:
    text = re.sub(r"(?:장애|연결\s*끊긴)\s*(?=원인|이유|해결|조치)|\d+\s*(?:분|시간)\s*(?:단위|간격)(?:으?로)?", " ", text)
    return all(_ASKED.fullmatch(w) for w in (w.strip(",.?!()[]\"'~:·") for w in text.split()) if w)


def hours_named_twice(request: str) -> bool:
    """"야간 업무 시간": 서로 다른 두 시간대의 이름. / The names of two different stretches of hours."""
    low = request.lower()
    return sum(bool(re.search(p, low)) for p in (r"(?:업무|근무)\s*시간|(?:business|working)\s*hours", r"야간|(?<![\w-])night(?![\w-])", r"새벽(?!\s*\d)")) > 1


# "Monday to Wednesday", "Monday 9 to 18", "Monday": weekuntil reads English days only with an hour that has am, pm or a colon; the rest was dropped.
_EN_WD = r"(?P<{k}>mon|tues|wednes|thurs|fri|satur|sun)day"
_EN_KO = dict(zip(("mon", "tues", "wednes", "thurs", "fri", "satur", "sun"), "월화수목금토일"))
_EN_FROM_TO = re.compile(rf"(?<![\w-])(?:from\s+)?{_EN_WD.format(k='a')}\s*(?:to|through|until|till|[~–-])\s*{_EN_WD.format(k='b')}(?![\w-])", re.I)
_EN_HOURS = re.compile(rf"(?<![\w-])(?:on\s+)?{_EN_WD.format(k='a')}\s+(?:from\s+)?(\d{{1,2}})\s*(?:to|until|till|[~–-])\s*(\d{{1,2}})(?!\s*[ap]\.?m|[\w:.-])", re.I)
_EN_ALONE = re.compile(rf"(?<![\w-])(?<!by )(?<!next )(?<!last )(?<!this )(?<!every )(?<!until )(?<!till )(?<!except )(?<!excluding )(?<!without )(?<!before )(?:on\s+)?{_EN_WD.format(k='a')}(?![\w-])", re.I)


def _english_days(text: str) -> str:
    if not re.search(r"day", text, re.I) or re.search(r"\d\s*[ap]\.?m|\d:\d\d", text, re.I):
        return text                                 # weekuntil's own
    def ko(m: "re.Match[str]", k: str) -> str:
        return _EN_KO[m[k].lower()] + "요일"
    for shape, said in ((_EN_FROM_TO, lambda m: f"{ko(m, 'a')}부터 {ko(m, 'b')}까지"), (_EN_HOURS, lambda m: f"{ko(m, 'a')} {m[2]}시부터 {m[3]}시까지"), (_EN_ALONE, lambda m: ko(m, "a"))):
        found = list(shape.finditer(text))
        if found:
            # "alerts last week Monday", "Sunday backup alerts last 7 days": the day alone took the place of the period that is said.
            return shape.sub(said, text) if len(found) == 1 and not other_words(shape.sub(" ", text)) else text
    return text


# A zone the readers do not apply: a name other than UTC and GMT, or one beside a day or a single clock with no range. KST's hours were read for it.
_ZONE_NAME = r"(?:EST|EDT|PST|PDT|CST|CDT|MST|MDT|CET|CEST|BST|IST)"
_ZONED = re.compile(rf"(?P<said>(?:(?P<clock>\d{{1,2}}\s*시(?:\s*(?:부터|까지))?|\d{{1,2}}:\d\d(?:\s*까지)?|[ap]m)|어제|오늘|그제|그저께|\d\s*일|yesterday|today|\d{{4}}-\d\d-\d\d)\s*\(?(?P<zone>{_ZONE_NAME}|(?:[Uu][Tt][Cc]|[Gg][Mm][Tt])(?:\s?[+-]\s?\d{{1,2}}(?::?\d\d)?)?)(?![A-Za-z0-9_-])"
                    # Right after a clock it is the zone of the clock, whatever follows ("어제 9시~10시 EST 호스트 알림"); after a day it may be a thing's name ("어제 CST 클러스터").
                    r"(?(clock)(?!\s*\)?\s*(?:시간\s*)?(?:오차|차이|동기|드리프트))|(?:(?=\s*\)?\s*(?:으?로|에(?!서)|의|기준|\d|\)|시간(?!\s*(?:오차|차이|동기|대|설정|서버|드리프트))))|" + _ASKED_NEXT + r")))")


# A pasted line's "2026-12-23T09:00:00.123Z" is written in UTC: refused as a zone not read, a question about the line lost its answer.
_ISO_UTC = re.compile(r"(?<![\w-])(\d{4}-\d\d-\d\d)T(\d\d:\d\d)(?::\d\d(?:\.\d+)?)?Z(?![\w-])")


def _utc_as_kst(text: str) -> str:
    def kst(m: "re.Match[str]") -> str:
        try:
            return (_dt.datetime.fromisoformat(f"{m[1]}T{m[2]}") + _dt.timedelta(hours=9)).strftime("%Y-%m-%d %H:%M")
        except (ValueError, OverflowError):               # "9999-12-31T23:59:59Z": no calendar holds nine hours later
            return m[0][:-1]                             # and no zone is said by the "Z" left on it: "9999-12-31T23:59:59Z" was asked back as one
    # "UTC+09:00", "GMT+09:00": Operations took them for UTC, nine hours away. / Both are Korea's own.
    return _ISO_UTC.sub(kst, re.sub(r"(?<![\w-])(?:utc|gmt)\s?\+\s?0?9(?::?00)?(?![\d:.])", "UTC+9", text, flags=re.I))


def zone_unread(request: str, read: str) -> str:
    """The words of a time zone that is not applied, else "". `read`: the words of the stretch weekuntil read, where a zone it applied is said."""
    m = _ZONED.search(request or "")
    return "" if m is None or "utc" in read.lower() and not re.match(_ZONE_NAME, m["zone"] or "") or (m["zone"] or "").replace(" ", "").upper() == "UTC+9" else m["said"].strip()


# "2/29~3/1" in a year with no 29 February: one date was dropped and the other read alone.
_TWO_DATES = re.compile(r"(?<![\w.:/-])(?:(\d{4})\s*년\s*)?(?:(\d{1,2})/(\d{1,2})|(\d{1,2})\s*월\s*(\d{1,2})\s*일)\s*(?:부터|에서|[~∼〜])\s*(?:(\d{1,2})/(\d{1,2})|(\d{1,2})\s*월\s*(\d{1,2})\s*일)(?![\d./:-])")


def no_such_date(request: str, year: int) -> str:
    """The two dates of a stretch when one of them is in no calendar of that year or the one before, else ""."""
    m = _TWO_DATES.search(request or "")
    if m is None or re.search(r"(?:포트|port|슬롯|slot|vlan|디스크|코어|인터페이스)\s*$", request[:m.start()], re.I) or any(int(x) > 12 for x in (m[2] or m[4], m[6] or m[8])):
        return ""
    beside = re.search(r"(?<![\w.-])([A-Za-z]+)\s*$", request[:m.start()])
    if beside and beside[1].lower() not in ("from", "between", "since") and other_words(beside[1]):
        return ""                                       # "Ethernet 2/30 ~ 3/1": the ports of an interface
    for month, day in ((m[2] or m[4], m[3] or m[5]), (m[6] or m[8], m[7] or m[9])):
        for y in ((int(m[1]),) if m[1] else (year, year - 1)):
            try:
                _dt.date(y, int(month), int(day))
                break
            except ValueError:
                continue
        else:
            return m[0].strip()
    return ""


# Asked of a day to come: the word right before what is asked for, a name between them at most. "내일 점검인데 알림 있어?" asks of now.
_AHEAD = re.compile(r"(?<![가-힣])(내일|모레|익일|(?:다음|돌아오는)\s*(?:주말|주|달)|차주)(?:\s*(?:에|의))?\s+(?:[A-Za-z0-9][\w.-]*\s+)?(?:(?:심각|주요|새|에러|오류|경고)(?:한)?\s+)?(?:에러|오류|로그|경고|알림|알람|경보|이벤트|이슈|장애|(?:cpu|CPU|메모리|네트워크|디스크)\s*(?:사용률|사용량|추이|현황)(?![^?]*(?:예측|예상|전망)))(?!\s*(?:설정|규칙|정의|정책|예정|예약|전송|발송|수신))")


def _weekday_ahead(request: str) -> str:
    # 목요일 14:20 의 "이번 주 목요일 15시 알림": 지금의 알림 전부를 답했다. / Every alert of now was answered for an hour of this week still to come.
    found = sole_weekday(request, _dt.datetime.fromtimestamp(time.time(), KST))
    return found.said[0].strip() if found and found.ahead else ""


def asked_ahead(request: str) -> str:
    # "내일 CPU 보고용 esx08 CPU 지난 7일 추이", "내일 장애 훈련인데 지금 알림 있어?" ask of the past and of now. / 지난 때나 지금을 묻는다.
    m = _AHEAD.search(request or "")
    return m[1] if m and not other_words(_A_CLOCK.sub(" ", CLOCKS.sub(" ", request[:m.start(1)] + " " + request[m.end(1):]))) else _weekday_ahead(request or "")


_A_RANGE = CLOCKS
_A_CLOCK = re.compile(rf"(?:(?:{_PART})\s*)?(?<![\w:.-])\d{{1,2}}(?:\s*시(?!간|작|스)(?:\s*(?:\d{{1,2}}\s*분|반))?|:[0-5]\d(?![\d:]))(?:에|의|쯤|경)?(?![가-힣])")


# The one weekday of a sentence. It is read as a date only where it is the sentence's one time: no other time and nothing like "이후", "빼고" or "점검한" may stand beside it, and what is
# left is read as before. By the day word alone "월요일 9시 전" was 9 to 10, "12월 14일 월요일 9시" ran a week, and "월요일 점검한 esx08" was that day's.
# This block is the same, word for word, in Operations and Logs (gateway/tests/test_period_agree).
_SOLE_WEEKDAY = re.compile(r"(?<![가-힣])(?:(?P<week>지지난|저저번|지난|저번|이번)\s*주\s*|(?P<last>지난)\s+)?(?P<d>[월화수목금토일])요일(?:에(?![가-힣])|의(?![가-힣])|\s)*"
                           r"(?P<clock>(?:(?P<part>새벽|아침|오전|점심|낮|오후|저녁|밤)\s*)?(?P<h>\d{1,2})(?:\s*시(?!간|작|스)(?:\s*(?:(?P<m>\d{1,2})\s*분|(?P<half>반)))?|:(?P<c>[0-5]\d)(?![\d:]))"
                           r"(?P<to>\s*까지)?(?:에|의|쯤|경)?(?![가-힣]))?")
_PART_ALONE = re.compile(r"(?<![가-힣])(?:새벽|아침|오전|점심|낮|오후|저녁|밤)(?=에|의|\s|$)")


class SoleWeekday(NamedTuple):
    day: "_dt.date"
    ahead: bool                 # of this week and not come yet
    said: "re.Match[str]"
    minute: Optional[int]       # of the clock said with it


def sole_weekday(text: str, now: "_dt.datetime") -> Optional[SoleWeekday]:
    found = list(_SOLE_WEEKDAY.finditer(text))
    if len(found) != 1 or _A_RANGE.search(text):
        return None
    m = found[0]
    if other_words(_PART_ALONE.sub(" ", text[:m.start()] + " " + text[m.end():])) or m["week"] and m["to"]:
        return None                                     # "이번 주 수요일 18시까지" is from the beginning of that week
    at = None
    if m["clock"]:
        h, at = int(m["h"]), 30 if m["half"] else int(m["m"] or m["c"] or 0)
        if h > 24 or at > 59 or m["part"] == "밤" and (h < 6 or h == 12):
            return None                                 # "월요일 밤 12시", "밤 2시": of the next day, which no date beside it would say
        h += 12 if m["part"] in ("오후", "저녁", "밤", "낮", "점심") and h < 12 and not (m["part"] in ("낮", "점심") and h > 6) else 0
        at += (0 if m["part"] in ("오전", "새벽", "아침") and h == 12 else h) * 60
    today, clock = now.date(), now.hour * 60 + now.minute
    day = today + _dt.timedelta(days="월화수목금토일".index(m["d"]) - today.weekday())
    if m["week"] == "이번":
        return SoleWeekday(day, day > today or day == today and at is not None and at >= clock, m, at)
    if m["week"]:
        day -= _dt.timedelta(days=14 if m["week"] in ("지지난", "저저번") else 7)
    elif day > today or day == today and (m["last"] or at is None or at >= clock):
        day -= _dt.timedelta(days=7)                    # "목요일 15시" at 14:20 on a Thursday, "지난 목요일", "목요일": the last one past
    return SoleWeekday(day, False, m, at)


def _dated(text: str, found: SoleWeekday, now: "_dt.datetime") -> str:
    m, at = found.said, found.minute
    clock = "" if at is None else f" {at // 60}시" + (f" {at % 60}분" if at % 60 else "") + ("까지" if m["to"] else "")
    day = found.day
    if at == 1440 and not m["to"]:
        day, clock = day + _dt.timedelta(days=1), " 0시"             # "월요일 24시" is the midnight that ends it
    # No year is written: a date is read as the last one past, and "2026년 12월 21일 esx08 CPU" found no value where "12월 21일 …" did.
    return f"{text[:m.start()]}{day.month}월 {day.day}일{clock} {text[m.end():]}"


# "그제 9시부터 다음 날 18시까지": the day after the one said. Logs stopped at 18:00 of the same day and Operations ran up to now.
_OVER_TO_NEXT = re.compile(r"(?<![가-힣\d/])(?:(?P<ago>어제|그제|그저께)|(?P<n>이틀|사흘|\d{1,2}\s*일)\s*전|(?:지난\s*)?(?P<d>[월화수목금토일])요일|(?:(?P<y>\d{4})\s*년\s*)?(?P<mon>\d{1,2})\s*월\s*(?P<day>\d{1,2})\s*일)(?:에)?"
                           r"(?P<start>\s*(?:(?:오전|아침|새벽|낮|오후|저녁|밤)\s*)?\d{1,2}(?:\s*시(?!간)(?:\s*\d{1,2}\s*분)?|:[0-5]\d))\s*(?:부터|에서|[~∼〜–-])\s*(?:다음\s*날|익일|이튿날)\s*(?=(?:(?:오전|아침|새벽|낮|오후|저녁|밤)\s*)?\d{1,2}(?:\s*시(?!간)|:[0-5]\d))")


def _next_day_dated(text: str, now: "_dt.datetime") -> str:
    m = _OVER_TO_NEXT.search(text)
    if m is None or re.search(r"[주달]\s*$", text[:m.start()]):
        return text                                     # "지난주 월요일 9시부터 다음 날 …" is of another week
    today = now.date()
    try:
        if m["d"]:
            back = (today.weekday() - "월화수목금토일".index(m["d"])) % 7
            day = today - _dt.timedelta(days=back or 7)
        elif m["mon"]:
            day = _dt.date(int(m["y"] or now.year), int(m["mon"]), int(m["day"]))
            day = day.replace(year=day.year - 1) if day > today and not m["y"] else day
        else:
            day = today - _dt.timedelta(days=1 if m["ago"] == "어제" else 2 if m["ago"] or m["n"] == "이틀" else 3 if m["n"] == "사흘" else int(re.sub(r"\D", "", m["n"])))
        begin, end = (f"{f'{d.year}년 ' if m['y'] else ''}{d.month}월 {d.day}일" for d in (day, day + _dt.timedelta(days=1)))
    except (ValueError, OverflowError):
        return text                                     # in no calendar: said by the reader of dates
    return f"{text[:m.start()]}{begin}{m['start']}부터 {end} {text[m.end():]}"


def _weekday_dated(text: str) -> str:
    """요일과 시각, "지지난주 ○요일" 을 날짜로 쓴 문장: 기간 읽기는 "월요일 9시" 의 요일만 읽는다. / The sentence with a weekday and its hour, or one of the week before last, written as
    a date: the reader takes the weekday alone."""
    now = _dt.datetime.fromtimestamp(time.time(), KST)
    found = sole_weekday(text, now)
    if found is None or found.ahead or found.minute is None and found.said["week"] not in ("지지난", "저저번"):
        return text
    return _dated(text, found, now)


# 순위의 말("CPU 사용률 높은 VM", "메모리 많이 쓰는 호스트")은 때를 흐리지 않는다: 아는 말에 없어 "월요일 오전 … 높은 VM" 이 그 요일 온 하루, "… 주말 제외하지 마세요" 가 주말만이었다(12-28).
# The words of a ranking blur no time: not among the known ones, they made "월요일 오전 … 높은 VM" the whole day, and "주말 제외하지 마세요" the weekend alone.
_RANKS = re.compile(r"(?<![가-힣])(?:(?:가장|제일)\s*)?(?:높은|낮은|많은|적은|(?:많이|적게)\s*(?:쓰는|쓴|사용하는|사용한))(?:\s*순(?:서대로|으로)?)?(?![가-힣])")


_WEEKDAY_PART = re.compile(r"(?<=[월화수목금토일]요일)(?:에|의)?\s+(?P<part>오전|오후)(?:에는|에|의)?(?=\s+(?!\d{1,2}\s*시|\d{1,2}:\d))")


def _weekday_part_clocked(text: str) -> str:
    """"월요일 오전 esx08 CPU" 의 오전을 "0시부터 12시까지" 로 쓴 문장("어제 오전" 과 같은 정의): 그 요일 온 하루가 말없이 나갔다(#1195, 159 12-28). 때가 그것 하나고 나머지가 아는
    말뿐일 때만. 히트맵은 시각을 거르지 않는 표라 전처럼 둔다. / The sentence with the morning or afternoon of its one weekday written as hours, as "어제 오전" is read: that whole day was answered with no word of it."""
    now = _dt.datetime.fromtimestamp(time.time(), KST)
    m = _WEEKDAY_PART.search(text)
    if m is None or len(_PART_ALONE.findall(text)) != 1 or re.search(r"히트맵|heat\s*map", text, re.I) or CLOCKS.search(text) or not phrases.one_time(text):
        return text
    found = sole_weekday(_RANKS.sub(lambda r: " " * len(r[0]), text), now)
    if found is None or found.ahead or found.said["week"] in ("지지난", "저저번") or found.day == now.date() and m["part"] == "오후" and now.hour < 12 and found.said["week"]:
        return text                                     # 아직 오지 않은 요일과 지지난주는 전의 답이 있다 / a weekday to come, and the week before last, have their answers already
    return f"{text[:m.start()]} {'0시부터 12시까지' if m['part'] == '오전' else '12시부터 24시까지'}{text[m.end():]}"


def weekday_part_unread(text: str) -> str:
    """읽지 못한 요일의 시각의 말("월요일 9시 전"), 없으면 "": 그날 하루로 답하면서 말하지 않았다. / The words of a weekday's hour that are not read, else "": the whole day
    was answered with no word of it."""
    found = list(_SOLE_WEEKDAY.finditer(text or ""))
    if len(found) != 1 or not found[0]["clock"] or _A_RANGE.search(text):
        return ""
    after = re.match(r"\s*(?:직전|직후|이전|이후|전|후|뒤|빼고|말고|제외(?:하고)?)(?![가-힣])", text[found[0].end():])
    return text[found[0].start():found[0].end() + (after.end() if after else 0)].strip()


# "이틀 전 esx08 9시부터 18시까지": with a name between them the day and its hours were read apart, or not at all. The name goes behind the hours.
_NAME_BETWEEN = re.compile(r"(?P<day>(?<![가-힣\w])(?:어제|오늘|그제|그저께|내일|모레|어젯밤|지난밤|간밤|매일|날마다|평일|(?:(?:지난|저번|이번)\s*주\s*)?[월화수목금토일]요일|(?:지난|저번|이번)\s*(?:주|달)"
                           r"|(?:이틀|사흘|나흘|닷새|엿새|일주일|열흘|보름|[일이삼사오육칠팔구십]일|\d{1,3}\s*(?:일|주일?))\s*전|(?:지난|최근)\s*\d{1,3}\s*(?:일|주일?)|(?:\d{1,2}\s*월\s*)?\d{1,2}\s*일|\d{4}-\d\d-\d\d))(?:에)?"
                           rf"(?P<what>(?:\s+(?:[A-Za-z][\w.-]*|메모리|사용률)){{1,3}})\s+(?P<hours>{_BARE_CLOCKS}|(?:업무|근무)\s*시간|(?:(?:오전|오후|새벽|밤|저녁|아침)\s*)?\d{{1,2}}\s*시(?!간|작|스)\s*까지)(?=\s|$|에)", re.I)


def _name_behind(text: str) -> str:
    # "지난 7일 esx08 업무 시간 이후": 이름이 사이에 들면 "이후" 가 시각에서 떨어진다. / Moved there the name would part "이후" from its hours.
    return _NAME_BETWEEN.sub(lambda m: m[0] if _LEFT_OUT_OR_MOVED.match(text, m.end()) or len(re.findall(r"\s[A-Za-z][\w.-]*[\d-]", m["what"])) > 1 else f"{m['day']} {m['hours']}{m['what']}", text, count=1)


# 이름과 시각을 함께 말하면 말한 시각이 그 시간대다("업무 시간(8~17시)"). 둘이 한 시간도 겹치지 않으면("야간 9시~18시") 어느 쪽인지 되묻는다.
# Said together, the clocks are the hours meant ("업무 시간(8~17시)"). With no hour in common ("야간 9시~18시") it is asked which.
_HOURS_BY_NAME = re.compile(r"\(?\s*(?:(?P<business>(?<!비)(?<!비 )(?:업무|근무)\s*시간대?|(?<![a-z])(?:business|working)\s*hours)|(?P<night>(?<![가-힣])야간(?:\s*시간대?|대)?)|(?P<small>(?<![가-힣])새벽(?:\s*시간대?)?))", re.I)


def _hours_said_with(text: str):
    """(이름, 시각의 범위, 이름의 시각, 말한 시각), 하나씩 함께 말하지 않았으면 None. / (the name, the range, the name's hours, those said), None unless one of each is said."""
    if _OFF_BUSINESS.search(text):
        return None                                     # "업무 시간 외(18시~9시)": 09~18시와 견주어 어긋난다고 했다 / held against 09-18 it "disagreed"
    names, ranges = list(_HOURS_BY_NAME.finditer(text)), list(CLOCKS.finditer(text))
    clock = _clock_minutes(ranges[0]) if len(ranges) == 1 else None
    if len(names) != 1 or clock is None or _LEFT_OUT_OR_MOVED.match(text[names[0].end():]) and not CLOCKS.match(text, names[0].end() + len(text[names[0].end():]) - len(text[names[0].end():].lstrip(" ("))):
        return None
    own = range(*BUSINESS_HOURS) if names[0]["business"] else (22, 23, 0, 1, 2, 3, 4, 5) if names[0]["night"] else range(12 if clock[1] <= 720 else 6)          # "새벽 6시~9시" 의 새벽은 오전이라는 말이다 / says it is the morning
    return names[0], ranges[0], frozenset(own), frozenset(h % 24 for h in range(clock[0] // 60, -(-clock[1] // 60)))


def hours_at_odds(request: str) -> str:
    both = _hours_said_with((request or "").lower())
    off = _off_at_odds(request)
    if off and (off.startswith("심야") or _days_said(CLOCKS.sub(" ", request)) != 1):
        return off                                      # "업무시간 외(야간 10시~6시)": 시각을 말없이 버리고 18~09시와 주말로 걸렀다 / the clocks were dropped unsaid, and 18-09 and the weekends filtered by
    if both is None or both[2] & both[3] or _days_said(CLOCKS.sub(" ", request)) == 1:
        return ""                                       # 하루를 말했으면 말한 시각이다 / of one day the clocks are what is asked
    words = (request or "")[min(both[0].start(), both[1].start()):max(both[0].end(), both[1].end())].strip()
    return words + ")" * (words.count("(") - words.count(")"))


def _days_said(text: str) -> int:
    return len(_A_DAY.findall(RELATIVE_SPAN.sub(" ", re.sub(r"(?:지지난|지난|저번|이번)\s*주\s*(?=[월화수목금토일]요일)", "", text))))


_DAY_BEHIND = re.compile(r"(?<![가-힣\w])(?P<day>어제|오늘|그제|그저께|(?:(?:지난|저번|이번)\s*주\s*)?[월화수목금토일]요일|\d{1,2}\s*월\s*\d{1,2}\s*일|\d{1,3}\s*일\s*전|\d{4}-\d\d-\d\d)(?:에|의|\s*것)?(?![가-힣\w])")


def _one_days_clock(text: str) -> str:
    """하루를 말했으면 이름을 뗀다: "어제 야간 22시부터 6시까지" 는 어제 22시부터 오늘 6시까지다. / The name taken off where one day is said: the range is that night's."""
    if len(list(CLOCKS.finditer(text))) == 1 and _LATE_NIGHT.search(text) and not _LEFT_OUT_OR_MOVED.match(text, _LATE_NIGHT.search(text).end()):
        # "심야 2시부터 4시까지": 시각이 그 심야다. / The clocks are the late night that is meant.
        return " ".join(re.sub(r"\(\s*(" + _BARE_CLOCKS + r")\s*\)", r" \1 ", _LATE_NIGHT.sub(" ", text, count=1)).split())
    both = _hours_said_with(text)
    if both is None or both[0]["small"] and both[0].end() > both[1].start():
        return text
    rest = text[:both[0].start()] + " " + re.sub(r"^\s*인(?=\s)", "", text[both[0].end():])             # "업무 시간인 9시~18시"
    bare = re.sub(r"(?:지난|저번|이번)\s*주\s*(?=[월화수목금토일]요일)", "", CLOCKS.sub(" ", rest))          # "지난주 월요일": 하루다 / one day
    ranked = not _ANOTHER_TIME.search(bare) and re.search(r"높은|낮은|많은|적은|상위|하위|(?<![a-z])top(?![a-z])", bare, re.I)       # 순위는 날마다의 시각을 거르지 않는다: 가장 가까운 그 시각 / a ranking filters by no hour of each day
    if _days_said(bare) != 1 and not (ranked and both[2] & both[3]) or re.search(r"부터|까지|[~∼〜]", bare) or _MANY_DAYS.search(bare) or RELATIVE_SPAN.search(bare) or _EVERY_DAY.search(bare) or re.search(r"주말|평일|주중", bare):
        return text
    if both[0]["night"] and re.search(r"오늘|금일", rest) and _clock_minutes(both[1])[1] > 1440:
        # "오늘 야간(22~06시)": 오늘 밤이 아니라 "오늘 야간" 과 같다. / The hours "야간" stands for say nothing more: read as "오늘 야간", not as the night to come.
        return " ".join(re.sub(r"\(\s*\)", " ", CLOCKS.sub(" ", text)).split()) if _clock_minutes(both[1]) == (22 * 60, 30 * 60) else text
    # "어제 9~18시" 의 9 는 기간 읽기가 시각으로 보지 않는다. / The period reader takes the 9 of "어제 9~18시" for no hour.
    begin, end = (f"{at // 60 % 24}시" + (f" {at % 60}분" if at % 60 else "") for at in _clock_minutes(both[1]))
    # "esx08 업무 시간(9~18시) CPU 사용률 어제": 날이 시각 뒤에 떨어져 있으면 읽지 못한다. / A day apart behind its hours is not read.
    behind = _DAY_BEHIND.search(rest, CLOCKS.search(rest).end())
    if behind:
        rest = rest[:behind.start()] + " " + rest[behind.end():]
    return " ".join(re.sub(r"\(?\s*" + _BARE_CLOCKS + r"\s*\)?", f" {behind['day'] if behind else ''} {begin}부터 {end}까지 ", rest, count=1).split())


# "야간 말고 9시부터 18시까지": 말한 시각만 남는다. / The clocks alone are left.
_OFF_FOR_CLOCKS = re.compile(r"(?:비\s?(?:업무|근무)\s*시간대?|(?:업무|근무)\s*(?:이외|외)\s*(?:의\s*)?시간대?|(?:업무|근무)\s*시간\s*(?:이외|외)(?:에|의)?)\s*(?:인|은|는)?\s*(\(?)\s*((?:야간|심야)(?:\s*시간대?)?\s*)?(" + _BARE_CLOCKS + r")\s*(\)?)")


def _clocks_for_off(m) -> str:
    """말한 시각만 남긴다. "야간" 은 그 시각이 모두 밤(18~6시)이거나 18시 이후에서 다음 날 오전까지("18시~9시")일 때만 뗀다: "야간 10시~6시" 의 10시는 오전인지 밤인지 정해지지 않아 전처럼 되묻는다. "밤"·"새벽"·"오전" 은 시각의 말이라 함께 남는다.
    The clocks alone. "야간" is taken off only from clocks of the night, or from 18:00 or later into the morning: whether the ten of "야간 10시~6시" is of the morning is not settled, and it is asked back as before. "밤", "새벽"
    and "오전" belong to the clock and stay with it: dropped, "밤 10시~12시" was ten in the morning."""
    at = _clock_minutes(CLOCKS.search(m[3])) if m[2] else None
    return m[0] if m[2] and (at is None or not (at[0] % 1440 >= 1080 and at[1] % 1440 <= 720 or all(x % 1440 >= 1080 or x % 1440 <= 360 for x in at))) else f" {m[3]} "


def _off_at_odds(text: str) -> str:
    off = _OFF_FOR_CLOCKS.search(text or "")
    return f"{off[2].strip()} {off[3].strip()}" if off and _clocks_for_off(off) == off[0] else ""


_NAME_FOR_CLOCKS = re.compile(r"(?:(?:업무|근무)\s*시간대?|(?<![가-힣])(?:야간|새벽|심야)(?:\s*시간대?)?)\s*(?:이|가|은|는)?\s*(?:말고|빼고|제외하고|아니라|대신)\s*(?=" + _BARE_CLOCKS + r"|(?:업무|근무)\s*시간(?!\s*(?:이?외|말고|빼고))|야간(?!\s*(?:말고|빼고)))")


# 한쪽 끝의 "시" 를 뺀 범위. 이름·날짜·버전의 숫자와 개수는 아니다. / The "시" left off one end of a range: "어제 9~18시" was asked back in Operations, and "9시~18", "월요일 오후 2~4시" were read as something else in silence.
# The first number stands free of letters, digits, dates and versions ("esx9~18", "12/9~18시", "8.0~9.0"); the second is no count ("9시~18개").
_FIRST_SHORT = re.compile(r"(?<![\w.:/~∼〜–-])((?:(?:오전|오후|아침|점심|낮|저녁|밤|새벽)\s*)?(?:2[0-4]|[01]?\d))(\s*[~∼〜–-]\s*(?:2[0-4]|[01]?\d)\s*시(?!간|작|스))")
_SECOND_SHORT = re.compile(r"(?<![\w.:/~∼〜–-])((?:2[0-4]|[01]?\d)\s*시\s*(?:부터\s*(?=\d+\s*까지)|[~∼〜–-]\s*)(?:2[0-4]|[01]?\d))(?=\s*까지|\s|$|[,)])"
                           r"(?!\s*(?:시|분|초|일|월|주|년|개|대|명|번|회|배|건|줄|위|%|퍼센트|GB|MB|ms))", re.I)


def _both_ends(text: str) -> str:
    # Two ranges, or what comes before or after one, are read wrongly in full spelling too ("9시~18시 이후" is answered with 9 to 18): not made one of those.
    short = [*_FIRST_SHORT.finditer(text), *_SECOND_SHORT.finditer(text)]
    if len(short) > 1 or short and COMPARED.search(text) or short and re.match(r"\s*(?:까지\s*)?(?:" + _MOVED_PAST + r"|외)", text[short[0].end():]):
        return text
    # With no day, no part of one, or many days "9~18시" is read already, and its answer quotes it: the asker's own words stay.
    def first(m: re.Match) -> str:
        rest = text[:m.start()] + " " + text[m.end():]
        said = not m[1][0].isdigit() or m[2].lstrip()[0] not in "~-" or (_A_DAY.search(rest) and not _MANY_DAYS.search(rest) and not RELATIVE_SPAN.search(rest))
        return m[1] + "시" + m[2] if said else m[0]
    # A pasted "∼" or "–" between two hours is no sign the readers below know: "9시∼18시" ran from 09:00 up to now.
    return re.sub(r"(\d\s*시\s*)[∼〜–](?=\s*\d)", r"\1~", _SECOND_SHORT.sub(r"\1시", _FIRST_SHORT.sub(first, text)))


# 밤 근무 인계의 시각. / A start past twelve is of the 24-hour clock and so is the end: "월요일 18시부터 9시까지" was asked back, "어제 …" stopped at 21:00, "… 다음 날 9시까지" ran to now.
_INTO_THE_MORNING = re.compile(r"(?<![\w.:/~∼〜–-])(?P<a>1[3-9]|2[0-3])(?P<from>(?:(?:\s*시|:[0-5]\d)\s*(?:부터|에서|[~∼〜–-])|\s*[~∼〜–-])\s*)(?:(?:다음\s*날|익일|이튿날)\s*)?(?P<b>0?\d|1[0-2])(?=\s*시(?!간|작|스)|:[0-5]\d(?![\d:]))")


def _into_the_morning(text: str) -> str:
    def morning(m: "re.Match[str]") -> str:
        if re.search(r"(?:어젯|지난|간)\s*밤\s*(?:에|의)?\s*$", text[:m.start()]) and int(m["a"]) < 18:
            return m[0]                                 # no hour of last night
        if int(m["b"]) + 12 <= int(m["a"]) and "날" not in m[0] and "익일" not in m[0]:
            return m[0]                                 # "22시부터 6시까지" is read already, and quoted
        if int(m["b"]) == 12 and "날" not in m[0] and "익일" not in m[0]:
            return m[0]                                 # midnight; "다음 날 12시" is that day's noon
        between = m["from"] if re.match(r"\s*시|:", m["from"]) else "시" + m["from"]
        return f"{m['a']}{between}{'오전' if int(m['b']) < 12 else '낮'} {int(m['b'])}"
    said = re.search(r"어젯밤|지난\s*밤|간밤|다음\s*날|익일|이튿날|(?:이틀|사흘|나흘|열흘|보름)\s*전", text) or _A_DAY.search(_INTO_THE_MORNING.sub(" ", text))
    return _INTO_THE_MORNING.sub(morning, text) if said else text


_HOUR_TO_NOW = re.compile(rf"(?<![0-9A-Za-z가-힣_:./-])(?:(?P<part>{_PART})\s*)?(?P<h>\d{{1,2}})(?:\s*시(?!간|작|스)(?:\s*(?P<m>\d{{1,2}})\s*분|\s*(?P<half>반))?|:(?P<c>[0-5]\d)(?![\d:]))\s*(?:부터|에서|[~∼〜–-])\s*(?:지금|현재)(?:\s*까지)?(?![가-힣]|\s*(?:빼|뺀|제외|말고|아닌|이외))")


def _hour_to_now(text: str) -> str:
    # "9시부터 지금까지 알림": 날이 없어 진행 중인 알림 전부, 지표는 1년이었다. 오늘 아직 오지 않은 시각이면 어제의 것이다. Logs 에도 같은 규칙이 있다. / With no day
    # said it was every active alert, and a year of a metric. An hour not come yet today is yesterday's. Logs has the same.
    # "오늘 9시~지금까지": the "까지" after the sign was taken for the hour's own, and 00:00 to 09:00 was read. / "까지" 를 9시의 것으로 읽었다.
    text = re.sub(r"(\d\s*시(?:\s*\d{1,2}\s*분|\s*반)?|\d:[0-5]\d)\s*[~∼〜–-]\s*(지금|현재)(?=\s*까지|\s|$)", r"\1부터 \2", text)
    text = re.sub(r"(\d\s*시)\s*반(?=\s*(?:부터|에서)\s*(?:지금|현재))", r"\1 30분", text)
    # "어제 9:30부터 지금까지": 쌍점으로 쓴 분은 읽히지 않고 9시부터였다. / Minutes behind a colon were dropped.
    text = re.sub(r"(?<![\w:./-])([01]?\d|2[0-3]):([0-5]\d)(?=\s*(?:부터|에서)\s*(?:지금|현재))", lambda c: f"{int(c[1])}시" + (f" {int(c[2])}분" if int(c[2]) else ""), text)
    # "어제 낮 2시부터 지금까지": 기간 읽기는 "낮" 을 몰라 어제 하루였다. / The period reader knows no "낮", and all of yesterday was read.
    text = re.sub(r"(?<![가-힣])(?:낮|점심)\s*(\d{1,2})(?=(?:\s*시(?:\s*\d{1,2}\s*분)?|:[0-5]\d)\s*(?:부터|에서)\s*(?:지금|현재))", lambda c: f"오후 {c[1]}" if int(c[1]) < 7 else c[1], text)
    asked, text = text, re.sub(r"(?<![가-힣])(어젯|지난)\s+밤", r"\1밤", text)          # "어젯 밤 11시": the "밤" is not the hour's
    m = _HOUR_TO_NOW.search(text)
    at = _minute(m["part"], m["h"], m["m"] or m["c"], m["half"]) if m else None
    if at is None:
        return asked
    now = _dt.datetime.fromtimestamp(time.time(), KST)
    begin, today = m.start(), at < now.hour * 60 + now.minute
    night = _LAST_NIGHT.search(text)
    if night and night.end() == m.start() and m["part"] in (None, "밤"):
        # "어젯밤 11시부터 지금까지": 어제의 밤이다. 23:50 에 물어도 오늘 23시가 아니다. / Yesterday's night, asked at 23:50 too.
        hour = int(m["h"]) % 24
        at = at % 60 + 60 * (0 if hour == 12 else hour + 12 if 6 <= hour < 12 else hour)
        begin, today = night.start(), at < 360 and at < now.hour * 60 + now.minute
    elif _ANOTHER_TIME.search(text[:m.start()] + " " + text[m.end():]):
        return asked
    return f"{text[:begin]}{'오늘' if today else '어제'} {at // 60}시" + (f" {at % 60}분" if at % 60 else "") + f"부터 지금까지{text[m.end():]}"          # "9시~지금까지" 는 0시~9시로 읽혔다 / was read as 00:00 to 09:00


# "어제 밤 12시" 는 그 밤이 끝나는 자정, 곧 다음 날 0시다: 낮 12시로 읽었다(159 12-29). "낮 12시"·"정오"·"새벽 12시" 는 전부터 제대로 읽는다. 시각이 둘이면 범위로 이미 읽는다.
# That night's midnight, 0:00 of the next day; it was read as noon. A sentence with two clocks is a range, which was read rightly.
_NIGHT_TWELVE = re.compile(r"(?<![가-힣\d-])(?:(?P<word>어제|그제|그저께)|(?P<iso>20\d\d-\d\d-\d\d)|(?P<y>20\d\d\s*년\s*)?(?P<mo>\d{1,2})\s*월\s*(?P<d>\d{1,2})\s*일)(?:의)?\s*밤\s*(?:에\s*)?12(?:\s*시(?!간)|(?=:[0-5]\d))(?P<to>\s*까지)?")


_AROUND = re.compile(r"\s*(?:에\s*)?(?:전후|앞뒤)(?:로|에|의)?(?![가-힣])")


def night_twelve(request: str) -> str:
    text = request or ""
    m = _NIGHT_TWELVE.search(text)
    if m is None or len(re.findall(r"\d\s*시(?!간)|\d:[0-5]\d", text)) != 1 or not m["to"] and re.match(r"\s*(?::?[0-5]?\d\s*분?|반)?\s*(?:이전|전(?!후)|직전|까지|부터(?!\s*(?:지금|현재)\s*까지).*까지)", text[m.end():]):
        return text                                         # "밤 12시 이전", "12시 30분까지": 어디서부터인지 모른다 / from when is not said
    if m["to"] and m["word"]:
        return f"{text[:m.start()]}{re.sub(r'밤.*', '', m[0]).rstrip()} 24시까지{text[m.end():]}"
    if m["word"]:
        day = "오늘" if m["word"] == "어제" else "어제"
        around = _AROUND.match(text, m.end())
        if around:                                          # 0시부터만 읽었다: 자정의 앞뒤 한 시간 / only what is after it was read
            return f"{text[:m.start()]}{m['word']} 23시부터 {day} 1시까지{text[around.end():]}"
    else:
        today = _dt.datetime.fromtimestamp(time.time(), KST).date()
        try:
            said = _dt.date.fromisoformat(m["iso"]) if m["iso"] else _dt.date(int(m["y"][:4]) if m["y"] else today.year, int(m["mo"]), int(m["d"]))
            if said > today and not (m["iso"] or m["y"]):
                if (said - today).days <= 180:
                    return text                             # 아직 오지 않은 날 / a day to come
                said = said.replace(year=said.year - 1)
        except ValueError:
            return text                                     # in no calendar: said by the reader of dates
        if said == today:
            return text if m["to"] else f"{text[:m.start()]}오늘 밤 12시{text[m.end():]}"           # 아직 오지 않았다고 답한다 / answered as one to come, as "오늘 밤 12시" is
        if m["to"]:
            return f"{text[:m.start()]}{re.sub(r'밤.*', '', m[0]).rstrip()} 24시까지{text[m.end():]}"
        next_day = said + _dt.timedelta(days=1)
        day = f"{f'{next_day.year}년 ' if m['y'] or m['iso'] else ''}{next_day.month}월 {next_day.day}일"
    return f"{text[:m.start()]}{day} 0{'' if text[m.end():m.end() + 1] == ':' else '시'}{text[m.end():]}"


# 고쳐 쓰기 전의 말: 기간을 쓰지 않은 답이 "요청한 기간('어제 밤 12시')은 …" 이라고 말할 때 쓴다. / The words before they were rewritten, for the line that says the period was not used.
NIGHT_SAID: ContextVar[str] = ContextVar("night_twelve_said", default="")


def night_twelve_said(request: str) -> str:
    return _NIGHT_TWELVE.search(request)[0].strip() if night_twelve(request or "") != (request or "") else ""


def as_read(request: str) -> str:
    """기간 읽기가 아는 꼴로 쓴 문장: 어젯밤의 시각, 점으로 쓴 날짜. "2026.12.21 9시~18시" 는 날짜를 못 보고 오늘의 9시~18시였다. / The sentence with last night's hours
    and a dotted date as the readers know them: the date in "2026.12.21 9시~18시" was not seen, so today's hours were read."""
    dotted = re.sub(r"(?<![\w.])(20\d\d)\.\s?(1[0-2]|0?[1-9])\.\s?(3[01]|[12]\d|0?[1-9])(?![\d.]*\d)\.?(?![a-z-])", lambda m: f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}", _utc_as_kst(re.sub(r"\s{2,}", " ", request or "")), flags=re.I)
    dotted = night_to_today(night_twelve(dotted))
    dotted = _days_kept(_of_a_meeting(_hour_to_now(_next_day_dated(_into_the_morning(_both_ends(dotted)), _dt.datetime.fromtimestamp(time.time(), KST)))))
    if filters_hours(dotted) or CLOCKS.search(dotted) or re.search(r"평일|주중|주말", dotted) and not re.search(r"알림|알람|경보|alert|alarm", dotted, re.I):       # 알림은 요일로 거르지 않는다 / alerts are filtered by no weekday
        rest = _HOURS_WORD.sub(" ", _OFF_BUSINESS.sub(" ", CLOCKS.sub(" ", _BARE_LENGTH.sub(" ", dotted))))
        if len(_BARE_LENGTH.findall(dotted)) == 1 and not other_words(re.sub(r"매일|날마다", " ", rest)):          # "다음 2주", "11월 2주", "3주 연속" 은 지난 2주가 아니다 / no last two weeks
            dotted = _BARE_LENGTH.sub(r"지난 \1\2", dotted)
    # 이름+시각을 먼저: 이름을 뒤로 옮기면 "어제 esx08 업무 시간(9~18시)" 의 시각이 떨어진다. / The name with its clocks first: moved behind, "업무 시간" left its "(9~18시)".
    # "업무 외 시간(20시~8시)": 말한 시각이다. 그 말을 두면 18~09시와 주말로 걸렀다. / The clocks said; with the name left in, 18-09 and the weekends were filtered by.
    dotted = _OFF_FOR_CLOCKS.sub(_clocks_for_off, dotted)
    if not _off_at_odds(dotted):                        # "심야" 를 떼면 어긋난다는 것을 알 수 없다 / with "심야" off it is no longer seen that they disagree
        dotted = _one_days_clock(_NAME_FOR_CLOCKS.sub("", _name_behind(_one_days_clock(dotted))))
    dotted = re.sub(r"(?<![가-힣])(닷새|엿새)(?=\s*전(?!부터))", lambda m: {"닷새": "5일", "엿새": "6일"}[m[1]], dotted)
    dotted = re.sub(r"(?<![가-힣\d])([이삼사오육칠팔구십])일(?=\s*전)", lambda m: f"{_DAYS_SPELLED[m[1]]}일", dotted)
    return _weekday_dated(_weekday_part_clocked(last_night(_english_days(dotted))))


# 다른 기간에 견주는 말. / Set against another period.
COMPARED = re.compile(r"(?:주|달|분기|해|년|월|어제|오늘|그제|전월|전주)\s*(?:와|과|랑|이랑|하고)?\s*(?:의\s*)?비교|대비|(?<![a-z])(?:vs|versus)(?![a-z])", re.I)


# 시간대 낱말 바로 뒤에 올 수 있는 것: 조사, 대상 이름, 지표, 기간, 묻는 말, 문장 끝. 뺀다는 말을 목록으로 모았더니 "야간 시간은 빼고", "업무 시간 끝난 뒤" 가 빠져 바로 그
# 시각의 값을 냈다(QA 12-25). 그 밖의 말이 붙으면 거르지 않고 거절한다. 조사 뒤도 같이 보므로 "야간은 esx08" 은 읽고 "야간은 빼고" 는 아니다.
# What may stand right after a word for hours or days: a particle, a name, a metric, a period, an asking word, the end. A list of the ways to turn hours
# down missed "야간 시간은 빼고" and "업무 시간 끝난 뒤", and the very hours left out were answered. Anything else there is refused; what follows the
# particle is held to the same list.
_HOURS_WORD = re.compile(r"(?:업무|근무)\s*시간대?|(?<![가-힣])(?:야간|새벽(?!\s*\d+(?!\d|\s*시간))|심야|주말|평일|주중)(?:\s*시간(?:대)?|대(?![가-힣]))?|(?<![a-z])(?:business|working)\s*hours|(?<![a-z-])(?:night(?:\s*hours|time)?|weekends?|weekdays?)(?![\w-])", re.I)
_HOURS_PARTICLE = re.compile(r"\s*(?:에만|에는|에도|에서|에|의|동안의?|만의?|은|는|도|으로|로|인데)(?![가-힣])|[\s,.?!)~]*$")
_AFTER_HOURS = re.compile(
    r"[\s,.?!()\[\]\"':-]*(?:$|(?:업무|근무)\s*시간|야간|새벽|심야|주말|평일|주중|business|working|night|week"
    r"|메모리|디스크|네트워크|스토리지|데이터스토어|프로세서|사용[률율량]|추이|추세|그래프|차트|평균|최대|최소|최고|최저|피크|가장|값|현황|요약|보여|알려|어땠|어때|알림|여유|부족|높|낮(?=[은게아았])|구간|사이|동안|때(?:에|의)?(?![가-힣])|이내|전\s*(?:구간|기간)|(?:시작부터\s*)?끝까지|kst|느려|느린|상태|중에?(?![가-힣])|내내|내(?:에|의|에서)?(?![가-힣])|안(?:에|에서)?(?![가-힣])|기준|기간|전체|평소|하루|좀|얼마|몇|어느|어떤|확인|조회|분석|통계|리포트|정리|말해|줘|부탁|데이터|것만?(?![가-힣])|우리|한정|골라"
    r"|부하|성능|점유율|활용률|리소스|자원|온도|대역폭|레디|대기|물리|시피유|씨피유|램|일별|월별|시간별|지연|레이턴시|총|좁혀"
    r"|(?:cpu|gpu|iops|ready|latency|mem(?:ory)?|ram|disk|network|storage|datastore|usage|trend|chart|graph|average|avg|max|min|peak|for|of|on|last|this|past|yesterday|today|only|hosts?|vms?|clusters?)(?![a-z])"
    r"|호스트|서버|클러스터|가상\s*머신|(?:지난|최근|이번|저번|과거)\s*(?:\d|주|달|분기|해|한|두|세|일주일)|올해|작년|금년|금주|금월|전월|어제|오늘|그제|그저께|매일|날마다|[월화수목금토일]요일"
    r"|\d+\s*(?:월|일|주|개월|년|분기)|\d{4}-\d|\d{1,2}/\d)", re.I)
_BEFORE_ENGLISH_HOURS = re.compile(r"(?:^|(?<![a-z])(?:excluding|except|without|outside|before|after|beyond|besides|non|not|no|until|till|since|off|out\s+of|other\s+than|but|ignoring|minus|skip(?:ping)?)(?:\s+(?:the|of))?)[\s-]*$", re.I)


# "업무 외 시간", "업무 시간 외에", "비업무 시간": 평일 09~18시를 뺀 모든 때다. / Every hour but 09-18 of a weekday.
_OFF_BUSINESS = re.compile(r"비\s?(?:업무|근무)\s*시간대?|(?:업무|근무)\s*(?:이외|외)\s*(?:의\s*)?시간대?|(?:업무|근무)\s*시간\s*(?:이외|외)(?:\s*(?:의\s*)?시간대?)?(?=에|의|[\s()]|$)", re.I)


class _OffHours(frozenset):
    """업무 시간이 아닌 시각. 평일에는 이 시각만이고 주말에는 온종일이라 시각과 요일을 따로 거를 수 없다(mask_series).
    The hours outside business hours: on a weekday these alone, on a weekend the whole day, so hours and days cannot be judged apart."""


# "심야" 는 몇 시부터 몇 시까지인지 정해져 있지 않다. 버리고 온 기간을 답했다. / Its hours are defined nowhere; it was dropped and the whole period answered.
_LATE_NIGHT = re.compile(r"(?<![가-힣])심야(?:\s*시간대?)?(?!\s*(?:시간|배치|작업|점검|백업|근무|당직|빌드|패치|정산|모드))")


def late_night(request: str) -> str:
    m = _LATE_NIGHT.search(request or "")
    return m.group(0) if m and not CLOCKS.search(request) else ""


def weekdays_apart(request: str) -> str:
    """한 구간이 아닌 두 요일의 말("월요일 9시와 화요일 9시"), 아니면 "". 월요일만 답했다. / The words of two weekdays that are no one stretch, else "": Monday alone was
    answered."""
    found = list(re.finditer(r"(?<![가-힣])[월화수목금토일]요일", request or ""))
    if len({m.group(0) for m in found}) < 2 or COMPARED.search(request) or re.search(r"부터|까지|에서\s|[~∼〜]|비교|요일\s*[-–]", request):
        return ""
    # 나란히 말한 것만: "월요일 알림 화요일에 보고해야 해" 의 화요일은 물은 때가 아니다. / Only said side by side: the Tuesday of "… 화요일에 보고해야 해" is not asked about.
    if any(re.sub(r"이나|이랑|하고|또는|아니면|그리고|아니라|말고|빼고|대신|[이과와랑및,·/&]", " ", re.sub(r"(?:(?:오전|오후|아침|저녁|밤|새벽)\s*)?(?:\d{1,2}\s*시(?!간)(?:\s*\d{1,2}\s*분|\s*반)?|\d{1,2}:\d\d)", " ", request[x.end():y.start()])).strip() for x, y in zip(found, found[1:])):
        return ""
    tail = re.match(r"\s*(?:(?:오전|오후|아침|저녁|밤|새벽)\s*)?\d{1,2}\s*시(?!간)", request[found[-1].end():])
    return request[found[0].start():found[-1].end() + (tail.end() if tail else 0)]


# "주말 제외하지 마세요": 주말도 넣으라는 말이다. 낱말만 보고 주말만 걸렀다(#956 O-54, 관리자 12-25). 같은 요일을 다른 데서도 말했으면 그대로 둔다.
# The weekend is to be kept in; by the word alone only the weekend was answered. Left as it is where the same days are said elsewhere too.
_KEEP_THE_DAYS = re.compile(r"(?:주말|평일|주중)\s*(?:은|는|을|를|도)?\s*(?:(?:제외\s*(?:하|시키)?|빼)지\s*(?:는\s*)?(?:말아\s*(?:줘요?|주세요)|말고|마세요|마십시오|말아요|말아라|마라|않고|마)|제외\s*없이)(?![가-힣])")


def days_kept(text: str) -> str:
    """때를 세기 전에 본다: "지난 7일 esx08 CPU 추이 주말 제외하지 마세요" 는 "주말" 이 둘째 때로 세어져 전의 읽기(주말만)로 갔다(#956 O-54, 12-28). 아는 말뿐인 문장만.
    Seen before the times are counted: a weekend standing apart from its period counted as a second time, and the readers of before gave the weekend alone."""
    kept = _days_kept(text or "")
    # "… 주말 제외하지 말고 야간만": 야간은 날마다의 시각이지 둘째 때가 아니다. 업무 시간은 그 자체가 평일이라 전처럼 둔다. / The night is an hour of every day, no second time.
    # Business hours are of weekdays by themselves, so they are left as before.
    bare = re.sub(r"(?<![가-힣])(?:야간|새벽)(?:\s*시간대?)?(?=[\s에만의]|$)", " ", kept)
    # "평일 빼지 말고 2주 …": 맨 "2주" 는 읽지 못하는 기간이라 하루를 답한다. 전의 거절이 낫다. / A bare "2주" is not read and a day would be answered: the refusal of before is better.
    return kept if kept != text and phrases.one_time(bare) and not other_words(_RANKS.sub(" ", without_periods(bare))) and not _BARE_LENGTH.search(kept) else text


def _days_kept(text: str) -> str:
    found = list(_KEEP_THE_DAYS.finditer(text))
    if len(found) != 1:
        return text
    rest = text[:found[0].start()] + " " + text[found[0].end():]
    if _NOT_THESE_DAYS.search(rest.lower()):
        return text                                     # "평일 빼고 주말은 제외하지 마": 뺀 요일은 time_mask 가 읽는다 / the days turned down are read by time_mask
    return " ".join(rest.split()) if not re.search("주말" if "주말" in found[0].group(0) else "평일|주중", rest) else text


# "월요일 9시 회의인데 알림 있어?": 회의의 때다. / The time is the meeting's.
_OF_A_MEETING = re.compile(rf"(?:(?:이번|다음)\s*주\s*)?(?<![가-힣])[월화수목금토일]요일\s*(?:에\s*)?(?:(?:{_PART})\s*)?(?:\d{{1,2}}\s*시(?:\s*(?:\d{{1,2}}\s*분|반))?\s*(?:에\s*)?)?(?:회의|미팅|보고|발표|데모)(?:인데|이라서?|라서|이니까?|이\s*있는데|이\s*있어서|가\s*있는데|가\s*있어서|\s*있는데|\s*있어서),?(?=\s)")
def _of_a_meeting(text: str) -> str:
    m = _OF_A_MEETING.search(text)
    # 시각을 말한 회의만: "이번 주 월요일 회의라서 알림 정리해줘" 는 그 월요일일 수 있다. / Only with its hour said: without one that Monday may be what is asked.
    return f"{text[:m.start()]} {text[m.end():]}" if m and (re.search(r"\d", m[0]) or m[0].startswith("다음")) and not other_words(text[:m.start()] + " " + text[m.end():]) else text


# "2주 9~18시": "지난" 이 없으면 기간으로 읽지 않아 지난 7일이었다. 날마다의 시각·요일이 함께 있을 때만. / Without "지난" it was no period and seven days were answered.
_BARE_LENGTH = re.compile(r"(?<![\d.])(?<!지난 )(?<!최근 )(?<!과거 )(?<!지난)(?<!최근)(?<!과거)(\d{1,2})\s*(주일?|개월)(?=\s+(?!전|뒤|후|차|이내|안))")


# 그 시각을 빼거나 앞뒤로 옮기는 말, 한 낱말 건너까지("야간 백업 제외"). / Words that leave the hours out or move before or after them, one word away at most.
_LEFT_OUT_OR_MOVED = re.compile(r"\s*(?:만|은|는|을|를|이|가)?\s*(?:[^\s,]+\s+)?(?:이?외(?=[에의\s]|$)|밖|빼|뺀|제외|제하|미포함|생략|(?:필요|관심)\s*없|무시|제껴|됐고|벗어난|바깥|넘어서|말고|아닌|아니|없이|대신|끝(?:난|나|에|\s|$)|지나|지난\s*(?:뒤|후|다음)|직전|직후|이전(?!\s*(?:작업|중(?![가-힣])|완료|대상|진행|일정|계획))|이후"
                                # "업무 시간 전 구간", "시작부터 끝까지", "뒤쪽 랙", "야간 시작되는 배치" 는 시각을 옮기지 않는다. / These move no hours.
                                r"|(?<!이)전(?![가-힣]|\s*(?:구간|기간|시간|체))|후(?![가-힣])|뒤(?!쪽)|다음|시작\s*(?:전|후|하기|되기|직)|부터|까지)")


_JOINED_HOURS = re.compile(r"\s*(?:과|와|및|이나|나|이랑|랑|하고|그리고|[/·&+,])\s*(?:(?P<days>주말|평일|주중)|(?:업무|근무)\s*시간|야간|새벽(?!\s*\d))(?:\s*시간대?)?")


def hours_followed(request: str, name: str = "") -> Tuple[str, bool]:
    """(시간대·요일 낱말과 그 뒤의 읽지 못하는 말, 그 말이 시각을 빼거나 옮기는가), 없으면 ("", False). "야간 빼고" 에는 야간의 값이 답이 아니고, "야간 무렵" 에는 그 말을
    읽지 못했다고 하면 된다. 뒤집어 거르는 "주말 빼고" 는 읽는 말이다.
    (a word for hours or days with what follows it when that is not read, whether it leaves the hours out or moves them), else ("", False). The night's
    values are no answer to "야간 빼고"; to "야간 무렵" they are, with the word said not to be read. "주말 빼고" is read: filtered the other way round."""
    whole = low = (request or "").lower()
    if name and _HOURS_WORD.search(name.lower()):        # "야간배치-01" 이라는 대상의 이름 속 낱말은 시간대가 아니다 / a word inside the very object's name says no hours
        low = low.replace(name.lower(), "x" * len(name))
    for read in (_NOT_TURNED_DOWN, _NOT_THESE_DAYS):       # "평일은 제외하지 마" 도 time_mask 가 읽는다 / read by time_mask as well
        low = read.sub(lambda m: " " * len(m[0]), low)
    low = _OFF_BUSINESS.sub(lambda m: "야간".ljust(len(m[0])), low)      # read like the night: what stands after it is held to the same list
    named = tuple(filter(None, ((name or "").lower(), (name or "").lower().split(".")[0])))
    for m in _HOURS_WORD.finditer(low):
        if m[0][0].isascii():
            turned = _BEFORE_ENGLISH_HOURS.search(low[max(m.start() - 40, 0):m.start()])
            if turned and turned[0].strip(" -"):
                return whole[max(m.start() - 40, 0) + turned.start():m.end()].strip(), True
        particle = _HOURS_PARTICLE.match(low, m.end())
        at = particle.end() if particle else m.end()
        rest = low[at:]
        beside = at + len(rest) - len(rest.lstrip(" ,(은인"))
        clock = CLOCKS.match(low, beside)              # 바로 곁의 것만: 낱말마다 끝까지 찾으면 긴 글에서 제곱이 된다 / the one right beside: a search to the end at every word is quadratic
        if re.match(r"업무|근무", m[0]) and re.match(r"\s*\(?\s*0?9\s*[-~]\s*18(?!\d)", rest):
            continue
        if clock:
            continue                                    # "업무 시간 9시~18시": 같은 시각을 다시 말했다 / the same hours said again
        if re.fullmatch(r"\s*(?:제외|빼고)\s*", low[:m.start()]):
            return whole[:m.end()].strip(), True
        word = re.match(r"[\s,.?!()\[\]\"':-]*([^\s,.?!]*(?:\.[^\s,.?!]+)*)", rest)
        # 이름은 숫자·점·붙임표가 든 낱말이거나 물은 대상 그 이름이다. / A name is a token with a digit, a dot or a hyphen, or the very object asked of.
        a_name = re.match(r"[a-z][a-z_]*[\d._-]", word[1]) or any(word[1].startswith(n) or rest.strip(" ,.?!()[]\"':-").startswith(n) for n in named)
        if low.count(m[0].strip()) > 1 and re.search(r"비교|대비|(?<![a-z])vs(?![a-z])", low) and re.match(r"\s*(?:대비|vs(?![a-z])|비교|과|와|이랑|랑|하고)", low[m.end():]):
            continue                                    # "지난주 평일 대비 이번 주 평일": 견주는 두 쪽이다 / the two sides of a comparison
        joined = _JOINED_HOURS.match(low, m.end())
        if joined and bool(joined["days"]) != bool(re.match(r"주말|평일|주중|week", m[0])) and not _LEFT_OUT_OR_MOVED.match(low, joined.end()):
            continue                                    # "야간과 주말": 요일과 시각을 함께 거른다 / a day and an hour, both filtered by
        if (particle or not low[m.end():m.end() + 1].strip(" ,.?!()[]~\"':-") or re.match(r"[a-z]", low[m.end():])) and (a_name or _AFTER_HOURS.match(rest)):
            continue
        return whole[m.start():at + word.end()].strip(), _LEFT_OUT_OR_MOVED.match(low, m.end()) is not None
    return "", False


def hours_misplaced(request: str, name: str = "") -> str:
    return hours_followed(request, name)[0]


def business_hours_compared(request: str) -> str:
    """두 날의 업무 시간을 견주는 문장("어제 업무시간 대비 오늘 업무시간 esx08 CPU")을 시각으로 쓴 것, 아니면 "". / Two days' business hours set against each other, written as
    clocks; else ""."""
    found = list(_BUSINESS.finditer(request or ""))
    if len(found) != 2 or CLOCKS.search(request) or not re.search(r"비교|대비", request):
        return ""
    text = " ".join(_BUSINESS.sub(" {}시부터 {}시까지 ".format(*BUSINESS_HOURS), request).split())
    # "어제 업무 시간과 오늘 업무 시간 esx08 CPU 사용률 비교해줘": the name and the metric may stand before the comparing word.
    text = re.sub(r"까지\s*(?:과|와|이랑|랑|하고)\s*(.*?까지)\s*(?:을|를)?\s*([^,.]*?)\s*비교(?:해\s*(?:줘|주세요)?)?",
                  lambda m: m[0] if other_words(m[2]) else f"까지 대비 {m[1]} {m[2]} ", text)
    return " ".join(re.sub(r"(?<![a-z가-힣])(cpu|메모리)(?=\s|$)(?!\s*사용)", r"\1 사용률", text, count=1, flags=re.I).split())


def business_hours_of(request: str) -> Optional[Tuple[str, str]]:
    """("업무 시간" 을 뗀 문장, 그 자리에 시각을 쓴 문장), 말하지 않았거나 물리쳤으면("업무 시간 외") None. 시각을 따로 말했으면 그 시각이다.
    (the sentence without "업무 시간", the one with the hours in its place), or None when it is not said or turned down. A range said beside it stands."""
    found = list(_BUSINESS.finditer(request or ""))
    if len(found) != 1 or re.match(r"\s*(?:이|을|만|은)?\s*(?:이?외(?=[에의\s]|$)|밖|빼|뺀|제외|말고|아닌|아니|끝|지나|지난|이?전(?![가-힣])|이?후(?![가-힣])|이전|이후|부터|까지)", request[found[0].end():]):
        return None
    before, after = request[:found[0].start()], re.sub(r"^\s*(?:에|의|동안)(?=\s)", "", request[found[0].end():])
    hours = "" if CLOCKS.search(request) else "{}시부터 {}시까지".format(*BUSINESS_HOURS)
    return " ".join(f"{before} {after}".split()), " ".join(f"{before} {hours} {after}".split())


def filters_hours(request: str) -> bool:
    """날마다의 시각을 말했는가: 시간대, 업무 시간, 야간. "새벽" 은 어느 날의 한때로도 쓰여 그 말을 읽는 쪽이 스스로 말한다. / Hours of each day: a range, business
    hours, the night. "새벽" is as often a part of one day, and what reads it says so itself."""
    return bool(each_days_hours(request) or _OFF_BUSINESS.search(request or "") or re.search(r"(?:업무|근무)\s*시간|(?:business|working)\s*hours|야간", (request or "").lower()))


def hours_beside_a_name(request: str) -> bool:
    """"오늘 야간(23~5시)": time_mask 가 말한 시각으로 거른다. / Hours that time_mask filters by, said beside their name."""
    both = _hours_said_with((request or "").lower())
    return both is not None and bool(both[2] & both[3])


def hours_with_minutes(request: str) -> str:
    """날마다의 시간대 가운데 정시가 아닌 것("지난 7일 09:30~18:00"), 아니면 "": 1시간 묶음으로는 거를 수 없다. 말없이 버렸다. / The hours of each day that are not whole
    ones: an hour's average cannot be cut at half past, and they were dropped without a word."""
    if not each_days_hours(request):
        # "지난주 업무 시간(08:30~17:30)" 은 이름의 09~18시로 걸렀다. / Beside a name the name's own hours were filtered by.
        both = _hours_said_with((request or "").lower())
        said = _clock_minutes(both[1]) if both and both[2] & both[3] and _days_said(CLOCKS.sub(" ", request)) != 1 else None
        return both[1][0].strip() if said and (said[0] % 60 or said[1] % 60) else ""
    clock = _clock_minutes(next(CLOCKS.finditer((request or "").lower())))
    return each_days_hours(request) if clock is None or clock[0] % 60 or clock[1] % 60 else ""


# "삼일 전", "1주일 전" 을 weekuntil 이 읽는 꼴로. / As weekuntil reads them.
_DAYS_SPELLED = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9, "십": 10}


def _spelled(request: str) -> str:
    text = re.sub(r"(?<![가-힣\d])([일이삼사오육칠팔구십])일(?=\s*전)", lambda m: f"{_DAYS_SPELLED[m[1]]}일", request or "")
    # 시각의 범위 앞에서만: 그 밖의 길은 물은 말("1주일 전 9시부터")을 그대로 되돌려 준다. / Only before a range of hours: the other routes quote the words that were asked.
    return re.sub(r"(?<![\d.])(\d{1,2})\s*주일?(?P<ago>\s*전\s*(?:에|의)?\s*)", lambda m: f"{int(m[1]) * 7}일{m['ago']}" if CLOCKS.match(text, m.end()) else m[0], text)


def _one_day_ago(low: str) -> bool:
    """시각이 "이틀 전"·"보름 전" 같은 그 하루의 것인가: 기간 읽기(points)가 하루 안으로 읽은 대목이면 그렇다. 낱말로 정했더니 "이틀" 만 보고 여러 날로 읽었다(QA 725d5b1f).
    Whether the hours are of the one day "이틀 전" says: so when the period reader (points) reads them inside a day. By the words alone "이틀" was many."""
    if "전" not in low:
        return False
    said = points(low, int(time.time() * 1000))
    return bool(said and said.span and said.span[1] - said.span[0] <= _dt.timedelta(days=1) and CLOCKS.search(said.said))


def _each_day(low: str, rest: str) -> bool:
    # 앞의 셋은 범위와 이어진 글로 본다("지난 7일 9시~"); 달·분기·해는 날을 함께 말하지 않았을 때만("11월 20일 9시~18시" 는 그 하루다).
    # The first three as they were; a month, a quarter or a year only with no day beside it ("11월 20일 9시~18시" is that day).
    # "시간대" 는 날을 말하지 않았을 때만 날마다의 것이다: "어제 9시부터 18시까지 시간대별 알림" 은 어제다. "마다" 는 날에 붙은 것만("VM마다" 는 아니다).
    # "시간대" is of each day only with no day said; "마다" only after a day's word.
    if not _EVERY_DAY.search(rest) and _one_day_ago(low):
        return False
    if RELATIVE_SPAN.search(rest) or _EVERY_DAY.search(rest) or re.search(r"주말|평일|주중|weekend|weekday", rest):
        return True
    return bool(re.search(r"시간대|(?:업무|근무)\s*시간", rest) or _MANY_DAYS.search(rest)) and not _A_DAY.search(rest)


def unread_hours(request: str, now_ms: int) -> str:
    """어느 날의 것인지 읽지 못한 시간대의 말("9시부터 12시까지와 14시부터 18시까지", "내일 9시~18시"), 없으면 "". / The hours no day is read for, else ""."""
    low = (request or "").lower()
    found = list(CLOCKS.finditer(low))
    if not found:
        return ""
    down = _HOURS_TURNED_DOWN.match(low, found[-1].end())
    if down:
        return low[found[0].start():down.end()].strip()
    if nearest_hours(low, now_ms) or each_days_hours(low):
        return ""
    ahead = re.search(_TO_COME + r"\s*(?:에|의)?\s*$", low[:found[0].start()])
    if len(found) == 1 and not ahead and not re.search(_TO_COME, low):
        named = _named_day(low, found[0]) if not _A_DAY.search(CLOCKS.sub(" ", low)) else None
        if named:
            return f"{named.group(0).strip()} {found[0].group(0).strip()}" if named.end() <= found[0].start() else found[0].group(0).strip()
        return ""               # 말한 날과 함께 기간 읽기가 읽는다 / read with the day that is said
    return low[ahead.start() if ahead else found[0].start():found[-1].end()].strip()


def hours_beyond(request: str) -> str:
    """읽은 범위로는 답이 아닌 시각의 말: 뺐거나 앞뒤로 옮긴 범위("월요일 9시~18시 끝난 뒤"), 나란히 말한 두 범위("9시~12시와 13시~18시"), 없으면 "".
    The words of hours a single range does not answer: one turned down or moved past, or two side by side, else ""."""
    text = request or ""
    found = list(CLOCKS.finditer(text))
    if not found or COMPARED.search(text) or "비교" in text:
        return ""
    down = _HOURS_TURNED_DOWN.match(text, found[-1].end())
    if down:
        return text[found[0].start():down.end()].strip()
    apart = len(found) == 2 and _clock_minutes(found[0]) != _clock_minutes(found[1]) and re.fullmatch(r"\s*(?:와|과|이랑|랑|하고|및|그리고|,|·|/|&)?\s*", text[found[0].end():found[1].start()])
    return text[found[0].start():found[1].end()].strip() if apart else ""


# "2시간 esx08 CPU" 는 길이, "1시간 간격"·"5분 평균" 은 묶음이다. / A length before what is asked; an interval or "5분 평균" is how the points are grouped.
# What happens at a moment ("30분 에러 로그", "2시간 발생한 알림") has a length and no points to group; a word that says by what the points are drawn ("5분 데이터로",
# "1시간 롤업으로") ends in "로", less the forms an answer is given in.
_HAPPENS = r"(?:알림|알람|경보|로그|에러|오류|이벤트|장애|이슈|문제|메시지|발생|뜬|난(?![가-힣])|생긴|나온|울린|터진|(?<![A-Za-z])(?i:errors?|alerts?|alarms?|events?|issues?|logs?)(?![A-Za-z]))"
_DRAWN_BY = r"(?:(?!새로(?=\s|$)|\S*(?:그래프|차트|히트맵|그림|표|별|순)(?:으)?로(?=\s|$))\S*로(?=\s|$))"
_FOR_SO_LONG = re.compile(r"\s*(?:부터|에서)\s*(?:(\d{1,3}|한|두|세|네)\s*시간(?:\s*(\d{1,2})\s*분|\s*(반)(?=\s|동안|간|$))?|(\d{1,3})\s*분)"
                          # Said to be one: "30분간", "1시간 30분 동안", "5분짜리 창".
                          r"(?:\s*(?:동안|간(?!격)|짜리\s*(?:창|구간)|치(?=\s|$))"
                          r"|(?!\s*(?:\d+\s*분|반(?=\s|동안|간|$)|마다|간격|단위|주기|씩|별|당(?![가-힣])|대(?![가-힣])|이상|이하|초과|미만|넘|에\s*(?:한|\d)|평균|최대|최소|최고|피크|집계|롤업|통계|합계|(?:뒤|후)(?![가-힣])|(?:뒤|후)에|전(?:에|까지|(?![가-힣])" + _TO_THE_END + r")))"
                          # Else only where the sentence can mean nothing else. Minutes: right before what happens; "어제 9시부터 5분 데이터로" was five minutes of the day.
                          r"(?(4)(?!.*\s" + _DRAWN_BY + r")\s*(?:(?:심각한|치명적인|중요한|주요|새로|critical|[A-Za-z][A-Za-z_.-]*\d[A-Za-z0-9_.-]*)\s+){0,2}" + _HAPPENS +
                          # Hours: what happens, whatever stands between; or, of values, a thing, a metric or the end right behind.
                          r"|(?:\S{0,3}(?:\s+(?!" + _DRAWN_BY + r")\S+){0,8}?\s+\S*?" + _HAPPENS + r"|(?:의|만)?(?=\s|$)(?!.*\s" + _DRAWN_BY + r")(?:" + _ASKED_NEXT +
                          r"|(?=\s*(?:디스크|네트워크|패킷|스토리지|데이터\s?스토어|호스트|서버|클러스터|전체|모든|(?i:vms?|hosts?|vcenters?|esxi?|disk|network)(?![a-z])))))))", re.S)


def length_from(text: str) -> int:
    """"(14시)부터 1시간 동안" 의 길이(ms), 없으면 0. "1시" 로 읽어 다음 날 01시까지였다. / The length said right after a start, in ms, else 0: it was taken for one o'clock."""
    m = _FOR_SO_LONG.match(text)
    if m is None:
        return 0
    hours = 0 if not m[1] else int(m[1]) if m[1].isdigit() else "한두세네".index(m[1]) + 1
    return (hours * 60 + int(m[2] or m[4] or 30 * bool(m[3]))) * 60_000


def hours_turned_down(request: str) -> bool:
    return any(_HOURS_TURNED_DOWN.match(request, m.end()) for m in CLOCKS.finditer(request))


def without_clocks(request: str) -> str:
    """하루의 일부인 시간대 하나를 뗀 글, 없거나 온종일("0시부터 24시까지")이면 "". / The text without its one range of hours; "" for none or a whole day."""
    found = list(CLOCKS.finditer(request))
    clock = _clock_minutes(found[0]) if len(found) == 1 else None
    return CLOCKS.sub(" ", request) if clock and clock[1] - clock[0] < 1440 else ""


# 한 문장의 두 날 중 물리친 날("어제 말고 오늘", "오늘이 아니라 어제")과 빈도("이틀에 한 번")는 기간이 아니다(#1170 Q-8·Q-9). 물리치는 말 바로 뒤에
# 다른 날이 오고, 시각·범위·비교·다른 날이 없을 때만 -- 그 밖은 읽던 대로다. "일주일에 한 번" 은 세 제품이 모두 7일로 읽어 그대로 둔다.
# Of two days in one sentence the one turned down is no period, nor is how often something happens (#1170 Q-8, Q-9). Only where
# the other day follows the turning-down word at once and no clock, range, comparison or third day is said; the rest is read as it
# was. The two day patterns are Logs' too (logs_mcp/timewin.py; a product imports no other), held together by gateway/tests/test_period_agree.
_DAYS = r"(?:어제|오늘|(?<!엊)그제|그저께)"
_DAY_KEPT = re.compile(rf"({_DAYS})\s*(?:이|가|은|는)?\s*(?:말고|빼고|제외하고|대신|아니라|아니고|아닌)\s*,?\s*(?=(?!\1){_DAYS})")
# 두 날을 함께 말하면 순서와 상관없이 두 날이다: 기간 읽기는 앞에서 뒤로만 읽어 "오늘과 어제" 가 오늘뿐이었다. / Two days said together, in either
# order: the reader goes from the first to the second only, so "오늘과 어제" was today alone.
_TWO_DAYS = re.compile(rf"({_DAYS})(?:\s*이?\s*아니면|\s*(?:와|과|랑|이랑|하고|및|그리고|[,·~]))?\s*({_DAYS})")
_DAY_BACK = {"오늘": 0, "어제": 1, "그제": 2, "그저께": 2}
_CLOCK_OR_COMPARED = re.compile(r"\d\s*시(?!간)|\d:\d\d|오전|오후|아침|점심|저녁|새벽|밤|낮|정오|자정|부터|까지|대비|비교|보다|차이|다른|달라|(?<![a-z])(?:vs|versus)(?![a-z])", re.I)
_MORE_THAN_DAYS = re.compile(r"\d\s*시(?!간)|\d:\d\d|오전|오후|아침|점심|저녁|새벽|밤|낮|정오|자정|부터|까지|이후|이전|~|대비|비교|보다|요일|주말"
                             r"|(?<![a-z])(?:vs|versus|yesterday|today)(?![a-z])", re.I)
_ONE_CLOCK = re.compile(rf"(?:(?:{_PART})\s*)?(?<![\d:])(?:\d{{1,2}}\s*시(?!간)(?:\s*\d{{1,2}}\s*분|\s*반)?|\d{{1,2}}:[0-5]\d(?![\d:]))")
_COUNTED = r"(?:하루|이틀|사흘|나흘|닷새|엿새|열흘|보름|한\s*달)"
_HOW_OFTEN = re.compile(rf"(?<!지난)(?<!최근)(?<!지난 )(?<!최근 ){_COUNTED}\s*에\s*(?:\d+|한두|두세|서너|한|두|세|네|몇|여러)\s*(?:번|회|차례)"
                        rf"|{_COUNTED}\s*(?:간격|마다|주기)")


# "어제부터" 뒤에 끝이나 길이를 말하지 않았거나 끝이 지금이면 지금까지다. / Open-ended, or ended at now: up to now.
_TO_NOW = re.compile(r"(?:오늘|금일|지금|현재)\s*까지")
_AN_END = re.compile(r"까지|~|\d+\s*(?:분|시간|일|주|개월|달)\s*(?:간|동안)|하루\s*(?:간|동안)|비교|대비")


# 아직 오지 않은 때일 수 있는 오늘의 시각. / A clock of today, which may not have come.
CLOCK_TODAY = re.compile(r"(?:오늘\s*)?(?:오전|오후|아침|저녁|밤|새벽)\s*\d{1,2}\s*시(?!간)|오늘\s*\d{1,2}\s*시(?!간)")
# "alerts from yesterday" 는 어제의 것이다: "from" 은 지금까지라고 말했을 때만. / "from" is up to now only where the sentence says so.
SINCE_YESTERDAY = re.compile(r"(?<![a-z])since\s+yesterday(?![a-z])(?!\s*(?:\d|(?:at|morning|noon|afternoon|evening|night|(?:until|till|to)(?!\s+(?:now|today)))(?![a-z])))"
                             r"|(?<![a-z])from\s+yesterday\s+(?:(?:to|until|till)\s+(?:now|today)|onwards?|on(?!\s*[a-z0-9]))(?![a-z])|(?<![a-z])starting\s+from\s+yesterday(?![a-z])")


UNTIL_EXAMPLES = "지난주 월요일부터 금요일까지, 지난주부터 이번 주 화요일까지, 지난주부터 어제까지"


class Ago(NamedTuple):
    count: str                  # "3일 전"
    span: Tuple[int, int]
    closed: bool
    rolling: bool               # so many days back from now, not from a midnight
    unread: Tuple[str, ...]
    start_unread: bool          # "3일 전 저녁부터": 시작이 몇 시인지 모른다 / the hour it starts at is not read
    said: str                   # "3일 전 9시부터 어제 18시까지"


def ago(request: str, now_ms: int) -> Optional[Ago]:
    """"3일 전부터"·"3일 전 9시부터 어제 18시까지"(weekuntil.since_ago)를 epoch ms 로, 아니면 None. / weekuntil.since_ago in epoch ms."""
    said = weekuntil.since_ago(_spelled(request), _dt.datetime.fromtimestamp(now_ms / 1000, KST))
    if said is None:
        return None
    end = now_ms if said.end >= _dt.datetime.fromtimestamp(now_ms / 1000, KST) else int(said.end.timestamp() * 1000)
    begin = now_ms - said.days * 86_400_000 if said.rolling else int(said.start.timestamp() * 1000)
    return Ago(said.count, (begin, end), said.closed, said.rolling, said.unread, said.start_unread, said.said)


def points(request: str, now_ms: int) -> Optional[weekuntil.Points]:
    """시작·끝을 요일·날짜·달·"N일 전" 으로 말한 구간(weekuntil.points). / weekuntil.points on the clock of `now_ms`."""
    return weekuntil.points(_spelled(request), _dt.datetime.fromtimestamp(now_ms / 1000, KST))


def daily(request: str) -> str:
    """"월요일부터 수요일까지 매일 9시~18시" 처럼 여러 날의 날마다의 시각을 말한 대목, 없으면 "". / The words of hours said of each day of some days."""
    return weekuntil.daily(request)


def of_a_length(said: str) -> bool:
    """그 날들을 길이·주·달로 말했는가("지난 7일 매일 9시~18시"), 두 날 사이("월~수 9시~18시")가 아니라. / Whether those days are a length, a week or a month, not from a
    day to a day."""
    return weekuntil._DAILY.search(said) is None and weekuntil._DAILY_OF.search(said) is not None


def end_to_come(request: str, now_ms: int) -> str:
    """시각까지 말한 여러 날의 기간의 끝이 아직 오지 않았으면 그 대목, 아니면 "". / The stretch said with its hours whose end is still to come, else ""."""
    said = weekuntil.clocked(without_deadline(request, now_ms), _dt.datetime.fromtimestamp(now_ms / 1000, KST)) or points(request, now_ms)
    return said.said if said and said.span and said.cut else ""


def without_deadline(request: str, now_ms: int) -> str:
    return weekuntil.without_deadline(request, _dt.datetime.fromtimestamp(now_ms / 1000, KST))


def until(request: str, now_ms: int) -> Optional[Tuple[str, Optional[Tuple[int, int]]]]:
    """끝을 말한 주·요일의 기간(weekuntil.until)을 epoch ms 로: (말한 대목, (시작, 끝) 또는 끝을 못 읽었으면 None), 말하지 않았으면 None.
    weekuntil.until in epoch ms: (the phrase, (start, end) or None when its end is not read), None when none is said."""
    said = weekuntil.until(request, _dt.datetime.fromtimestamp(now_ms / 1000, KST))
    if said is None or said[1] is None:
        return said
    start, end = said[1]
    return said[0], (int(start.timestamp() * 1000), min(int(round(end.timestamp() * 1000)), now_ms))


def ends_at_midnight(ms: float) -> bool:
    """창이 자정에 끝났는가. "지난 N시간" 의 끝은 지금이라 자정이 아니다 -- 00:20 에 "어제" 가 끝난 지 한 시간이 안 됐다고 "지난 24시간" 이라 적었다.
    Whether a window ends at a midnight. "The last N hours" end now; at 00:20 "어제", over for less than an hour, was called that."""
    return (int(ms) + 9 * 3_600_000) % 86_400_000 == 0


def open_ended(after: str) -> bool:
    """날 낱말 바로 뒤의 글이 "부터"·"이후" 이고 다른 끝을 말하지 않았는가. / Whether the text right after a day word leaves the period open."""
    m = re.match(r"\s*(?:부터|이후|이래)", after)
    return bool(m) and not _AN_END.search(_TO_NOW.sub(" ", after[m.end():]))


def periods_only(request: str) -> str:
    """기간으로 읽을 글: 빈도와 물리친 날을 뺀 문장. / The sentence to read a period from: without how often and the day turned down."""
    text = _HOW_OFTEN.sub(" ", request or "")
    if len(re.findall(r"어제|오늘|그제|그저께", text)) != 2:
        return text
    # 시각은 남은 날의 것이다: "어제 말고 오늘 9시부터 12시까지" 가 어제부터였다. / A clock is of the day that is kept: that was from yesterday on.
    if not _MORE_THAN_DAYS.search(_ONE_CLOCK.sub(" ", CLOCKS.sub(" ", text, count=1), count=1)):
        text = _DAY_KEPT.sub("", text)
    if _CLOCK_OR_COMPARED.search(text):
        return text
    return _TWO_DAYS.sub(lambda m: f"{m.group(2)} {m.group(1)}" if _DAY_BACK[m.group(1)] < _DAY_BACK[m.group(2)] else m.group(0), text)


# "주말 빼고"·"주말 제외"·"excluding weekends" 는 주말을 **뺀** 날이다 -- 낱말만 보고 주말만 걸러 뜻이 반대인 답이 "주말만" 과
# 같은 수로 나갔다(#942, B 의 158 제보; 점검표 꼴 1 부정). 낱말 바로 뒤(조사 하나 사이)의 물리치는 말과 영어 앞말만 본다:
# "평일 말고 주말" 의 "말고" 는 평일을 물리친다.
# "weekend" turned down right after it (one particle between) or by an English word right before it is the other days:
# the word alone filtered the weekend, so the opposite question got the weekend-only answer (#942).
_DAY_WORD = r"(?:주말|(?<![\w-])weekends?(?![\w-])|평일|주중|(?<![\w-])weekdays?(?![\w-]))"
_PARTICLE = r"\s*(?:은|는|을|를|만|이|도|에는|엔)?\s*"
_TURNED_DOWN = _PARTICLE + (r"(?:빼고|빼면|빼서|뺀|빼줘|빼놓고|제외|미포함|말고|없이|아닌|아니라|아니고|이외|"
                            r"외(?=에|엔|의|\s|$|[^가-힣a-z])|excluded)")
# English turns down before the word. No "no" ("is there no weekend spike?"), no bare "not" ("was it not weekend load?")
# and no "except" after the word ("weekdays except Friday" leaves out what follows): each turned an answer that was
# right into its opposite (#946 r1 P2-3, r2 P3-1).
_TURNS_DOWN = r"(?<![a-z])(?:excluding|excludes?|except(?:\s+for)?|without|w/o|not\s+on)\s+(?:the\s+)?"
_NOT_THESE_DAYS = re.compile(_DAY_WORD + _TURNED_DOWN + r"|" + _TURNS_DOWN + _DAY_WORD)
# Turned down twice, or "not only": not the days left out -- and what it is instead takes reading the whole sentence
# ("주말 제외하지 말고", "주말만 말고 평일도", "주말 말고도"). These are left as main reads them (the day word alone, with
# its label on the first line): a rule that read them as "every day" took "주말만 빼고" and "주말 빼고도" with it and
# dropped the condition unsaid (#946 r1 P2-2, r2 P1-1 -- two rounds of patching one neighbour broke the other).
# "마" 뒤가 이 낱말들의 첫머리면 금지 "마" 가 아니다("제외하지 마스터 노드만", #956 O-54). 끝맺음 목록으로 바꿨더니
# "마시고·마시오·마십시오·마셔요·마셈·마렴" 이 정반대(평일)로 뒤집혔다(R997 P1) -- 그래서 막는 쪽만 적는다.
# "마" starting one of these words is no "don't" ("마스터"); an allow-list of endings flipped "마시고·마십시오…" (R997 P1).
_MA_WORD = r"(?:는|다|지막|스터|감|이그|이크|크|운트|우스|켓|트|진|을|리|라톤|일|음|치|우|케팅|술|약)"
# "제외 않고는 안 돼"·"없이는 안 됩니다" 는 "빼야 한다"(물리침 그대로). 평서 끝맺음만 -- "없이는 안 돼?"·"안 되나요?" 는
# 넣어 달라는 물음이라 main 대로 둔다(R997 P2-1). 않고서는·않고선 도 같다.
# "…않고는 안 돼" / "없이는 안 됩니다" say the days must be left out -- declarative endings only: "안 돼?" asks to keep them.
_MUST = r"\s*(?:서는|선|는)?\s*안\s*(?:돼요|돼|됩니다|됨|된다)(?![?가-힣])"
_NOT_TURNED_DOWN = re.compile(
    _DAY_WORD + r"\s*만\s*(?:말고|아니라|아니고)"                                    # 주말만 말고 / 아니라
    r"|" + _DAY_WORD + _PARTICLE + r"(?:말고도|이외에도|외에도)"                          # 주말 말고도
    # "제외하지만"(역접)·"제외하지?"(확인)·"제외 안 해줘?"(요청)는 물리침 그대로다 -- 뒤에 부정어(말·않·마)가 있어야 한다(#948 r1 P1-2).
    # "제외하지만" (but), "제외하지?" (a check), "제외 안 해줘?" (a request) still turn the days down: the negation must be there.
    # "마" 가 낱말 첫머리(_MA_WORD)면 금지가 아니고, 평서의 "않고는/없이는 안 돼"(_MUST)는 두 번 부정이라 물리침 그대로(#956 O-54).
    # A "마" starting a word (_MA_WORD) is no "don't"; a declarative "…는 안 돼" (_MUST) negates twice and stays turned down.
    r"|" + _DAY_WORD + _PARTICLE + r"제외\s*(?:(?:[은는을를도]\s*)?(?:(?:하지|시키지)(?:는|도)?\s*(?:말|않|마(?!" + _MA_WORD + r")|맙)|하진\s*(?:말|않|마(?!" + _MA_WORD + r"))"
    r"|않고(?!" + _MUST + r")|없이(?!" + _MUST + r"))"
    # "안 하…" 는 main 그대로다(뒤집지 않음). "안 한/했/해" 는 여기서 받지 않는다 -- "안 한 평균"(넣어 달라)과 "안 한 것 아닌가요?"
    # (빼 달라)를 어미로 가르려던 세 회차가 매번 한쪽을 막고 반대쪽을 열었다(#948 r1~r3). 그 꼴은 #946 대로 뺀 날이다.
    # "안 하…" stays as main reads it. "안 한/했/해" is not taken here: three rounds of telling "안 한 평균" from "안 한 것
    # 아닌가요?" by the ending closed one side and opened the other each time.
    # 조사는 위 가지에만 -- "제외를 안 하셨네요"(불만)가 조사 하나로 뒤집혔다(#948 r4 N4-1). "없이는" 도 main 의 "없이" 그대로.
    # The particle belongs to the branches above only; "없이는" stays main's "없이".
    r"|안\s*하)")


def _day_family(text: str) -> str:
    # 정규식이 맞춘 대목에만 부른다 -- 경계 없는 부분 문자열이라 문장 전체에 부르면 이름 "weekend-db01" 을 주말로 읽는다(#962 r2 N5).
    # Call it on a regex match only: an unbounded substring test would read the name "weekend-db01" as the weekend.
    return "weekend" if re.search(r"주말|weekend", text) else "weekdays"


def turned_down(low: str) -> list:
    """물리친 요일 대목 가운데 뒤집지 않는 판정에 걸리지 않은 것. overall 도 이것을 쓴다 -- 판정이 두 벌이면 어긋난다.

    The turning-down matches that still stand. overall reads this too: two copies of the judgement drifted (#962 r1 F1).
    """
    # 뒤집지 않는 판정은 요일 계열에 걸린다. 문장 전체에 걸었더니 "주말 빼고 평일은 제외하지 마" 의 "주말 빼고" 까지 지워져
    # 주말만으로 답했고(#948 r3·r4), 글자 구간에만 걸었더니 "지난번엔 주말 빼고 봤는데 이번엔 주말 제외하지 말고" 가
    # 하지 말라는 바로 그 필터(평일)로 답했다(#962 r1 F2). 같은 요일은 문장 어디서 물리쳐도 main 이 읽는 그대로 둔다.
    # The left-as-main reading covers its own day family: over the whole sentence it took "주말 빼고" away from
    # "주말 빼고 평일은 제외하지 마"; over its own characters only, "... 주말 빼고 봤는데 이번엔 주말 제외하지 말고"
    # answered with the very filter it was told not to apply.
    left = {_day_family(m.group(0)) for m in _NOT_TURNED_DOWN.finditer(low)}
    return [m for m in _NOT_THESE_DAYS.finditer(low) if _day_family(m.group(0)) not in left]


def _said_or_own(low: str, own: frozenset, words: str):
    """(거를 시각, 시각을 뗀 문장, 그 시각의 말): 이름 옆에 정시의 범위를 말했으면 그것, 아니면 이름의 시각. / The hours to filter by, the sentence without the range, and
    their words: the range said beside the name when it is on the hour, else the name's own."""
    both = _hours_said_with(low)
    clock = _clock_minutes(both[1]) if both and both[2] & both[3] else None
    if clock is None or clock[0] % 60 or clock[1] % 60:
        return own, low, words
    return both[3], low[:both[1].start()] + " " + low[both[1].end():], f"{clock[0] // 60 % 24:02d}~{clock[1] // 60 % 24 or 24:02d}시"


def time_mask(request: str):
    """(설명, 볼 시각 집합, 볼 요일 집합, 시간대 말을 뺀 질문) 또는 None. 요일은 월=0."""
    low = (request or "").lower()
    days = hours = None
    label = []
    weekend, weekdays = frozenset({5, 6}), WEEKDAYS
    downs = turned_down(low)
    turned = next(iter(downs), None)
    # 둘 다 물리친 것은 두 대목이 이어 붙어 있을 때만("평일 빼고 주말 빼고", 쉼표·그리고·and 사이) -- 떨어진 두 절("지난번엔 평일 빼고
    # 봤는데 이번엔 주말 빼고")은 전처럼 첫 대목을 읽는다(R997 P3-2).
    # Both turned down only when the two pieces are joined (blank, comma, 그리고, and); two clauses apart keep the old reading.
    # 또·및·다시·/·+ 도 잇는 말이다 -- 빠뜨리니 "평일 빼고 또 주말 빼고" 가 첫 대목만 읽혀 지난 주말이 답이었다(R997 2회차 P2).
    # 또·및·다시·/·+ join too: without them "평일 빼고 또 주말 빼고" read the first piece only and answered last weekend.
    joined = len(downs) > 1 and all(re.fullmatch(r"[\s,·/+]*(?:그리고|and|또|및|다시)?[\s,·/+]*", low[a.end():b.start()])
                                     for a, b in zip(downs, downs[1:]))
    if joined and len({_day_family(m.group(0)) for m in downs}) > 1:
        # "평일 빼고 주말 빼고" 는 남는 요일이 없다 -- 첫 대목만 읽어 주말(지난 주말)로 답했다(#956 O-54). 요일 조건을 버리되 첫 줄에 밝힌다.
        # Both turned down leaves no day: reading the first only answered the weekend. The condition is dropped, said so.
        days, label = frozenset(range(7)), ["평일·주말을 둘 다 빼라고 읽혀 요일 조건은 적용하지 않음(all days, both turned down)"]
        # 두 대목 사이의 잇는 말까지 함께 뗀다 -- 대목만 떼니 되묻기 문장에 ", 그리고 전체 CPU 추이" 가 남았다(R997 2회차 P3).
        # The joiner between the pieces goes with them; removing the pieces alone left ", 그리고 …" in the offered sentence.
        first, last = min(m.start() for m in downs), max(m.end() for m in downs)
        low = low[:first] + " " + low[last:]
    elif turned:
        # The days named are the ones left out; a second day word after it ("주말 말고 평일만") says the same.
        if re.search(r"주말|weekend", turned.group(0)):
            days, label = weekdays, ["주말 빼고 = 평일(weekdays, weekend excluded)"]
        else:
            days, label = weekend, ["평일 빼고 = 주말(weekend, weekdays excluded)"]
        low = low[:turned.start()] + " " + low[turned.end():]
    elif re.search(r"주말|(?<![\w-])weekends?(?![\w-])", low):
        days, label = weekend, ["주말(weekend)"]
    elif re.search(r"평일|주중|weekday", low):
        days, label = weekdays, ["평일(weekdays)"]
    if _OFF_BUSINESS.search(low):
        hours = _OffHours(h for h in range(24) if h not in range(*BUSINESS_HOURS))
        label.append("업무 시간 밖 = 평일 18~09시와 주말(outside business hours)")
        low = _OFF_BUSINESS.sub(" ", low)
    elif re.search(r"업무\s*시간|근무\s*시간|business\s*hours|working\s*hours", low):
        hours, low, said = _said_or_own(low, frozenset(range(*BUSINESS_HOURS)), "09~18시")
        if days is None:
            days, label = WEEKDAYS, ["평일(weekdays)"]
        label.append(f"업무 시간 {said}(business hours)")
    elif re.search(r"야간|(?<![\w-])night(?![\w-])", low):
        hours, low, said = _said_or_own(low, frozenset(list(range(22, 24)) + list(range(0, 6))), "22~06시")
        label.append(f"야간 {said}(night)")
    elif re.search(r"새벽(?!\s*\d)", low):
        hours, low, said = _said_or_own(low, frozenset(range(6)), "00~06시")          # "새벽(2~4시)" 의 2~4시를 버렸다 / its clocks were dropped
        label.append(f"새벽 {said}(early morning)")
    else:
        # 범위를 읽는 것은 CLOCKS 하나다("9-18시", "9am-6pm", "09:00~18:00"). / One pattern reads a range.
        # "오후 2시부터 4시까지" 만 있으면 가장 가까운 지난 그 시각(기간)이다. 매일·시간대·요일·상대 기간이
        # 함께 있을 때만 매일의 그 시각(시간대)으로 본다. 정시가 아니면 1시간 묶음으로 거를 수 없다(hours_with_minutes 가 거절한다).
        # Alone it is a period; a filter only beside many days. Not on the hour, an hourly point cannot be cut (refused by hours_with_minutes).
        m = CLOCKS.search(low)
        clock = _clock_minutes(m) if m and (days is not None or _each_day(low, low[:m.start()] + " " + low[m.end():])) else None
        if clock and not clock[0] % 60 and not clock[1] % 60:
            h1, h2 = clock[0] // 60 % 24, clock[1] // 60 % 24
            hours = frozenset(h % 24 for h in range(clock[0] // 60, clock[1] // 60))
            label.append(f"매일 {h1:02d}~{h2:02d}시(daily)")
            low = low[:m.start()] + " " + low[m.end():]
    if days is None and hours is None:
        return None
    if hours is not None:
        # "지난주 업무시간 9시~18시": 이미 거른 시각을 다시 말한 것이다. 남겨 두면 그 주를 못 읽어 지난 7일이 됐다. / The hours filtered by, said again: left
        # in, they made the week unread and the default seven days were answered.
        low = re.sub(r"((?:업무|근무)\s*시간대?\s*(?:에|인|은|\()?\s*)" + _BARE_CLOCKS + r"\)?", r"\1 ", low)
    rest = re.sub(r"주말|weekend|평일|주중|weekdays?|업무\s*시간대?|근무\s*시간대?|business\s*hours|"
                  r"working\s*hours|야간|night|새벽(?!\s*\d)|매일|날마다|시간대|마다", " ", low)
    return " ".join(label), hours, days, rest


_TOD_WORDS = re.compile(
    r"(?:(?<![\w-])(?:\d{1,2})\s*(?:am|pm)\s*(?:-|~|to)\s*\d{1,2}\s*(?:am|pm)(?![a-z])"
    r"|(?:오전|오후|아침|저녁|밤|새벽)?\s*\d{1,2}\s*시?\s*(?:부터|~|-|에서)\s*(?:오전|오후|아침|저녁|밤|새벽)?\s*"
    r"\d{1,2}\s*시(?!간)(?:\s*(?:까지|사이))?"
    # A weekend after 지난/이번 is the period itself ("지난 주말 업무 시간"), not a filter to drop.
    r"|매일|날마다|평일|주중|(?<!지난 )(?<!이번 )(?<!저번 )(?<!지난)(?<!이번)주말|weekdays?|(?<!last )(?<!this )weekends?"
    r"|(?:야간|새벽(?!\s*\d)|업무|근무)\s*시간대?|야간|새벽(?!\s*\d)"
    r"|(?:(?<![\w-])(?:at|during|in|over)\s+)?(?:business\s*hours|working\s*hours|(?<!last )night(?![\w-])))"
    # The particle goes with the word: "야간에 전체 …" offered "'에 전체 …'" (independent QA #54).
    r"(?:\s*(?:동안|중에?|기준(?:으로)?|에는|에서는?|에|의)(?![가-힣]))?", re.I)
# "업무시간 외" is the complement, not a filter on top of the period: dropping it would offer a sentence with
# a different meaning, so no sentence is offered. "last night" is a period word pair, not a filter.
_NOT_A_FILTER = re.compile(r"(?:업무|근무)\s*시간\S*\s*(?:외|이외|밖|제외|아닌|이후|이전)|outside|after\s+hours"
                           r"|last\s+night|" + _NOT_THESE_DAYS.pattern, re.I)


def without_time_of_day(request: str) -> str:
    """The question with its time-of-day words removed, keeping the user's own wording and the period;
    "" when the words cannot be dropped without changing what was asked.

    The overall-trend notice offers this sentence so the agent sees what is answerable instead of
    concluding the whole question is unsupported (2026-10-22 159)."""
    if _NOT_A_FILTER.search(request):
        return ""
    s = _TOD_WORDS.sub(" ", request)
    s = re.sub(r"\(\s*(?:[,/]\s*)+", "(", s)
    s = re.sub(r"(?:\s*[,/])+\s*\)", ")", s)
    s = re.sub(r"\(\s*\)", " ", s)
    s = re.sub(r"\s+([,)])", r"\1", s)
    s = re.sub(r"\(\s+", "(", s)
    return re.sub(r"\s{2,}", " ", s).strip(" ,")


PROFILE = re.compile(r"시간대별|시간대\s*패턴|시간별\s*패턴|(?:가장|제일)\s*(?:바쁜|높은|많은|낮은|한가한)\s*시간|"
                     r"어느\s*시간|(?:높은|바쁜|낮은)\s*시간대|피크\s*(?:시간|타임)|몇\s*시에|하루\s*중|"
                     r"언제\s*(?:가장|제일)\s*(?:바빠|바쁘|높|많)|peak\s*(?:hours?|time)|busiest\s*hours?|hour\s*of\s*day")


def asks_hour_profile(request: str) -> bool:
    """"하루 중 CPU 가 가장 높은 시간대는?" -- 시각(0~23시)별 평균을 묻는지."""
    return bool(PROFILE.search(request.lower()))


def hour_profile(svc, payload, mask, bucket_ms: int, stat_key: str, name: str, measured_on, span):
    """시각(0~23시 KST)별 평균. 가장 높은 시각을 첫 줄에, 높은 순 6개와 낮은 순 3개를 표로."""
    _, hours, days, _ = mask if mask else (None, None, None, None)
    by = {}
    for v in (payload.get("values") or []) if isinstance(payload, dict) else []:
        for st in ((v.get("stat-list") or {}).get("stat") or []):
            for t, x in zip(st.get("timestamps") or [], st.get("data") or []):
                if isinstance(t, (int, float)) and isinstance(x, (int, float)):
                    d = _dt.datetime.fromtimestamp((t - bucket_ms) / 1000, KST)
                    if (hours is None or d.hour in hours or isinstance(hours, _OffHours) and d.weekday() > 4) and (days is None or d.weekday() in days):
                        by.setdefault(d.hour, []).append(x)
            break
    if not by:
        return None
    unit = unit_of(stat_key) or ""
    avg = {h: sum(xs) / len(xs) for h, xs in by.items()}
    order = sorted(avg, key=lambda h: -avg[h])
    lowest = sorted(avg, key=lambda h: avg[h])[:3]
    rows = [{"시각(Hour, KST)": f"{h:02d}~{(h + 1) % 24:02d}시", f"평균(avg{', ' + unit if unit else ''})": round(avg[h], 2),
             "최대(max)": round(max(by[h]), 2), "일수(days)": len(by[h])} for h in order[:6]]
    rows += [{"시각(Hour, KST)": f"{h:02d}~{(h + 1) % 24:02d}시 (낮음, low)",
              f"평균(avg{', ' + unit if unit else ''})": round(avg[h], 2), "최대(max)": round(max(by[h]), 2),
              "일수(days)": len(by[h])} for h in lowest if h not in order[:6]]
    top = order[0]
    head = (f"{measured_on or name} {suggest.metric_word(stat_key)} 시각별 평균(hour-of-day avg), "
            f"{svc._kst(span[0])[:16]} ~ {svc._kst(span[1])[:16]} KST"
            + (f", {mask[0]}" if mask else "")
            + f": 가장 높은 시각(peak) {top:02d}~{(top + 1) % 24:02d}시 평균 {avg[top]:.2f}{unit}, "
            f"가장 낮은 시각(lowest) {lowest[0]:02d}~{(lowest[0] + 1) % 24:02d}시 평균 {avg[lowest[0]]:.2f}{unit}.")
    return {"status": "ok", "ok": True, "reply": svc._reply_with_table(head, rows)}


def mask_series(payload, mask, bucket_ms: int):
    """stats 응답의 점 중 시간대 조건에 맞는 것만 남긴다(제자리). (남긴 수, 전체 수).

    1시간 묶음의 시각은 구간 끝이다 -- bucket_ms 만큼 빼서 그 구간이 시작한 시각으로 거른다."""
    _, hours, days, _ = mask
    kept = total = 0
    for v in (payload.get("values") or []) if isinstance(payload, dict) else []:
        for st in ((v.get("stat-list") or {}).get("stat") or []):
            ts, xs = st.get("timestamps") or [], st.get("data") or []
            keep_t, keep_x = [], []
            for t, x in zip(ts, xs):
                if not isinstance(t, (int, float)):
                    continue
                total += 1
                d = _dt.datetime.fromtimestamp((t - bucket_ms) / 1000, KST)
                if (hours is None or d.hour in hours or isinstance(hours, _OffHours) and d.weekday() > 4) and (days is None or d.weekday() in days):
                    keep_t.append(t)
                    keep_x.append(x)
            kept += len(keep_t)
            st["timestamps"], st["data"] = keep_t, keep_x
    return kept, total


class _BySentence(types.ModuleType):
    """때를 둘 이상 말한 문장을 답하는 동안(phrases.LEARNT_OFF) 다른 모듈이 부르는 이 파일의 이름은 전의 것(timeofday_before)이다: 읽는 자리가 여럿이라, 부르는 곳마다 가리면
    하나를 빠뜨렸다. While a sentence of more than one time is answered, the names other modules ask of this one are those of before. They are asked for in many places,
    and choosing at each of them left one out in every round."""

    def __getattribute__(self, name):
        if name[:2] != "__" and phrases.LEARNT_OFF.get() and hasattr(timeofday_before, name):
            return getattr(timeofday_before, name)
        return super().__getattribute__(name)


sys.modules[__name__].__class__ = _BySentence
