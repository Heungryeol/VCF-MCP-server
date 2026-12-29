"""The readers of hours and days, as they were on main f4ad7f77 before this change: the words of time learnt lately (last night by "간밤", weekdays, "다음 날 9시까지", a length after a start, time
zones, hours by name ...) are unknown here.

A sentence that says more than one time is read by these (ToolService.query, phrases.one_time): which of the times is the one asked of is not for a list of words to say,
and what was right before stays right. Taken over word for word and not to be mended here; tests/test_two_times_1227 holds the answers to a table made on main.
(한국어: 때를 둘 이상 말한 문장은 이 PR 전의 읽기 그대로 읽는다. main 의 코드를 글자 그대로 옮긴 것이라 여기서 고치지 않는다.)
"""
from __future__ import annotations

import datetime as _dt
import re
import time
from contextvars import ContextVar
from typing import NamedTuple, Optional, Tuple

from . import suggest, weekuntil
from .api_client import unit_of

KST = _dt.timezone(_dt.timedelta(hours=9))

WEEKDAYS = frozenset(range(5))
DAILY = re.compile(r"매일|날마다|시간대|마다|every\s*day|daily")
# 과거·저번 + 수는 "지난" + 수와 같은 상대 기간이다(#767 O-53) -- 없으면 "과거 7일 오후 2시부터 4시까지" 가 오늘 14~16시로 읽혔다.
# 과거/저번 + a count is the same relative period as 지난 + a count (#767 O-53): without it "과거 7일 오후 2시부터 4시까지"
# was read as today 14:00-16:00.
RELATIVE_SPAN = re.compile(r"(?:지난|최근|past|last)\s*\d+(?!\d|\s*시(?!간))|(?<![가-힣])(?:과거|저번)\s*\d+|\d+\s*(?:개월|달|주|일)\s*(?:간|동안)")


# 이름으로 말한 시간대("업무 시간", "야간", "평일")가 든 지표 질문을 답하는 동안 참이다: 시각의 범위가 함께 있어도 12-25 전의 읽기 그대로 읽는다(관리자 결정 12-25). 이름과 시각을
# 함께 읽는 규칙이 정해질 때까지다: 새 읽기로는 "지난주 야간 22시부터 6시까지" 의 기간이 달라지고 "어제 업무 시간(9~18시)" 을 거절했다(QA b971aaf1).
# True while a metric question whose hours or days are said by name is answered: it is read as before 12-25, a range of clocks beside the name or not,
# until there is a rule for the two together. Read the new way, "지난주 야간 22시부터 6시까지" was of another period and "어제 업무 시간(9~18시)" was refused.
AS_BEFORE: ContextVar[bool] = ContextVar("hours_as_before", default=False)
_HOUR_RANGE_BEFORE = re.compile(
    r"(오전|오후|아침|저녁|밤|새벽|am|pm)?\s*(\d{1,2})\s*시\s*(?:부터|~|-|에서)\s*"
    r"(오전|오후|아침|저녁|밤|새벽|am|pm)?\s*(\d{1,2})\s*시(?:\s*(?:까지|사이))?")
_RELATIVE_SPAN_BEFORE = re.compile(r"(?:지난|최근|past|last)\s*\d+|(?<![가-힣])(?:과거|저번)\s*\d+|\d+\s*(?:개월|달|주|일)\s*(?:간|동안)")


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


# "9시부터 18시까지 빼고": 그 밖의 시각이다. / Every hour but those.
_HOURS_TURNED_DOWN = re.compile(r"\s*(?:은|는|을|를|만)?\s*(?:빼|뺀|제외|말고|아닌|이외|외(?=[에의\s]))")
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
    if AS_BEFORE.get() or len(found) != 1 or _ANOTHER_TIME.search(rest) or _MANY_DAYS.search(rest) or _named_day(text, found[0]):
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
    return found[0].group(0).strip() if not AS_BEFORE.get() and len(found) == 1 and _each_day(low, CLOCKS.sub(" ", low)) else ""


_LAST_NIGHT = re.compile(r"(?<![가-힣])(?:어젯\s*밤|지난\s*밤|간밤)\s*(?:에|의)?\s*")
_BUSINESS = re.compile(r"(?:업무|근무)\s*시간대?|(?:business|working)\s*hours", re.I)
BUSINESS_HOURS = (9, 18)          # time_mask 의 업무 시간과 같다 / the ones time_mask filters by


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

    def said(at: int) -> str:
        return f"{'오늘' if at >= 1440 else '어제'} {at % 1440 // 60}시" + (f" {at % 60}분" if at % 60 else "")
    return f"{request[:night.start()]}{said(begin)}부터 {said(end)}까지{request[m.end():]}"


_HOUR_TO_NOW = re.compile(rf"(?<![0-9A-Za-z가-힣_:./-])(?:(?P<part>{_PART})\s*)?(?P<h>\d{{1,2}})(?:\s*시(?!간|작|스)(?:\s*(?P<m>\d{{1,2}})\s*분|\s*(?P<half>반))?|:(?P<c>[0-5]\d)(?![\d:]))\s*(?:부터|에서|[~∼〜–-])\s*(?:지금|현재)(?:\s*까지)?(?![가-힣]|\s*(?:빼|뺀|제외|말고|아닌|이외))")


def _hour_to_now(text: str) -> str:
    # "9시부터 지금까지 알림": 날이 없어 진행 중인 알림 전부, 지표는 1년이었다. 오늘 아직 오지 않은 시각이면 어제의 것이다. Logs 에도 같은 규칙이 있다. / With no day
    # said it was every active alert, and a year of a metric. An hour not come yet today is yesterday's. Logs has the same.
    # "오늘 9시~지금까지": the "까지" after the sign was taken for the hour's own, and 00:00 to 09:00 was read. / "까지" 를 9시의 것으로 읽었다.
    text = re.sub(r"(\d\s*시(?:\s*\d{1,2}\s*분|\s*반)?|\d:[0-5]\d)\s*[~∼〜–-]\s*(지금|현재)(?=\s*까지|\s|$)", r"\1부터 \2", text)
    text = re.sub(r"(\d\s*시)\s*반(?=\s*(?:부터|에서)\s*(?:지금|현재))", r"\1 30분", text)
    # "어제 9:30부터 지금까지": 쌍점으로 쓴 분은 읽히지 않고 9시부터였다. / Minutes behind a colon were dropped.
    text = re.sub(r"(?<![\w:./-])([01]?\d|2[0-3]):([0-5]\d)(?=\s*(?:부터|에서)\s*(?:지금|현재))", lambda c: f"{int(c[1])}시" + (f" {int(c[2])}분" if int(c[2]) else ""), text)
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


def as_read(request: str) -> str:
    """기간 읽기가 아는 꼴로 쓴 문장: 어젯밤의 시각, 점으로 쓴 날짜. "2026.12.21 9시~18시" 는 날짜를 못 보고 오늘의 9시~18시였다. / The sentence with last night's hours
    and a dotted date as the readers know them: the date in "2026.12.21 9시~18시" was not seen, so today's hours were read."""
    dotted = re.sub(r"(?<![\w.])(20\d\d)\.\s?(1[0-2]|0?[1-9])\.\s?(3[01]|[12]\d|0?[1-9])(?![\d.]*\d)\.?(?![a-z-])", lambda m: f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}", request or "", flags=re.I)
    return _hour_to_now(last_night(dotted))


# 다른 기간에 견주는 말. / Set against another period.
COMPARED = re.compile(r"(?:주|달|분기|해|년|월|어제|오늘|그제|전월|전주)\s*(?:와|과|랑|이랑|하고)?\s*(?:의\s*)?비교|대비|(?<![a-z])(?:vs|versus)(?![a-z])", re.I)


# 시간대 낱말 바로 뒤에 올 수 있는 것: 조사, 대상 이름, 지표, 기간, 묻는 말, 문장 끝. 뺀다는 말을 목록으로 모았더니 "야간 시간은 빼고", "업무 시간 끝난 뒤" 가 빠져 바로 그
# 시각의 값을 냈다(QA 12-25). 그 밖의 말이 붙으면 거르지 않고 거절한다. 조사 뒤도 같이 보므로 "야간은 esx08" 은 읽고 "야간은 빼고" 는 아니다.
# What may stand right after a word for hours or days: a particle, a name, a metric, a period, an asking word, the end. A list of the ways to turn hours
# down missed "야간 시간은 빼고" and "업무 시간 끝난 뒤", and the very hours left out were answered. Anything else there is refused; what follows the
# particle is held to the same list.
_HOURS_WORD = re.compile(r"(?:업무|근무)\s*시간대?|(?<![가-힣])(?:야간|새벽(?!\s*\d+(?!\d|\s*시간))|심야|주말|평일|주중)(?:\s*시간(?:대)?)?|(?<![a-z])(?:business|working)\s*hours|(?<![a-z-])(?:night(?:\s*hours|time)?|weekends?|weekdays?)(?![\w-])", re.I)
_HOURS_PARTICLE = re.compile(r"\s*(?:에만|에는|에|의|동안|만|은|는)(?![가-힣])|[\s,.?!)~]*$")
_AFTER_HOURS = re.compile(
    r"[\s,.?!(]*(?:$|(?:업무|근무)\s*시간|야간|새벽|심야|주말|평일|주중|business|working|night|week"
    r"|메모리|디스크|네트워크|스토리지|데이터스토어|프로세서|사용[률율량]|추이|추세|그래프|차트|평균|최대|최소|최고|최저|피크|가장|값|현황|요약|보여|알려|어땠|어때|알림|여유|부족|높|낮|느려|느린|상태"
    r"|(?:cpu|mem(?:ory)?|ram|disk|network|storage|datastore|usage|trend|chart|graph|average|avg|max|min|peak|for|of|on|last|this|past|only|hosts?|vms?|clusters?)(?![a-z])"
    r"|호스트|서버|클러스터|가상\s*머신|(?:지난|최근|이번|저번|과거)\s*(?:\d|주|달|분기|해|한|두|세|일주일)|올해|작년|금년|금주|금월|전월|어제|오늘|그제|그저께|매일|날마다|[월화수목금토일]요일"
    r"|\d+\s*(?:월|일|주|개월|년|분기)|\d{4}-\d|\d{1,2}/\d)", re.I)
_BEFORE_ENGLISH_HOURS = re.compile(r"(?:^|(?<![a-z])(?:excluding|except|without|outside|before|after|beyond|besides|non|not|no|until|till|since|off|out\s+of|other\s+than|but|ignoring|minus|skip(?:ping)?)(?:\s+(?:the|of))?)[\s-]*$", re.I)


def named(request: str) -> bool:
    """시간대나 요일을 이름으로 말했는가("업무 시간", "야간", "평일", "새벽 2시부터 4시까지"). 끝 시각의 새벽("오늘 새벽 6시까지")은 이름이 아니다. / Whether hours or days are
    said by name. "새벽" of the clock a range ends at is no name."""
    low = (request or "").lower()
    return bool(_HOURS_WORD.search(low) or re.search(r"(?<![가-힣])새벽(?!\s*\d{1,2}\s*시(?:\s*(?:\d{1,2}\s*분|반))?\s*까지)", low))


def hours_misplaced(request: str, name: str = "") -> str:
    """시간대·요일 낱말과 그 뒤의 읽지 못하는 말("야간 시간은 빼고", "업무 시간 이후"), 없으면 "". 뒤집어 거르는 "주말 빼고" 는 읽는 말이다.
    A word for hours or days with what follows it when that is not read, else "". "주말 빼고" is read: it is filtered the other way round."""
    low = (request or "").lower()
    for read in (_NOT_TURNED_DOWN, _NOT_THESE_DAYS):       # "평일은 제외하지 마" 도 time_mask 가 읽는다 / read by time_mask as well
        low = read.sub(lambda m: " " * len(m[0]), low)
    named = tuple(filter(None, ((name or "").lower(), (name or "").lower().split(".")[0])))
    for m in _HOURS_WORD.finditer(low):
        if m[0][0].isascii():
            turned = _BEFORE_ENGLISH_HOURS.search(low[:m.start()])
            if turned and turned[0].strip(" -"):
                return low[turned.start():m.end()].strip()
        particle = _HOURS_PARTICLE.match(low, m.end())
        at = particle.end() if particle else m.end()
        rest = low[at:]
        clock = CLOCKS.search(rest)
        if clock and not rest[:clock.start()].strip(" ,(은인"):
            continue                                    # "업무 시간 9시~18시": 같은 시각을 다시 말했다 / the same hours said again
        word = re.match(r"[\s,.?!(]*([^\s,.?!]*(?:\.[^\s,.?!]+)*)", rest)
        # 이름은 숫자·점·붙임표가 든 낱말이거나 물은 대상 그 이름이다. / A name is a token with a digit, a dot or a hyphen, or the very object asked of.
        a_name = re.match(r"[a-z][a-z_]*[\d._-]", word[1]) or any(word[1].startswith(n) or rest.strip().startswith(n) for n in named)
        if (particle or not low[m.end():m.end() + 1].strip(" ,.?!()~") ) and (a_name or _AFTER_HOURS.match(rest)):
            continue
        return low[m.start():at + word.end()].strip()
    return ""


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
    return not AS_BEFORE.get() and bool(each_days_hours(request) or re.search(r"(?:업무|근무)\s*시간|(?:business|working)\s*hours|야간", (request or "").lower()))


def hours_with_minutes(request: str) -> str:
    """날마다의 시간대 가운데 정시가 아닌 것("지난 7일 09:30~18:00"), 아니면 "": 1시간 묶음으로는 거를 수 없다. 말없이 버렸다. / The hours of each day that are not whole
    ones: an hour's average cannot be cut at half past, and they were dropped without a word."""
    if not each_days_hours(request):
        return ""
    clock = _clock_minutes(next(CLOCKS.finditer((request or "").lower())))
    return each_days_hours(request) if clock is None or clock[0] % 60 or clock[1] % 60 else ""


# "삼일 전", "1주일 전" 을 weekuntil 이 읽는 꼴로. / As weekuntil reads them.
_DAYS_SPELLED = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9, "십": 10}


def _spelled(request: str) -> str:
    if AS_BEFORE.get():
        return request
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
    if not _MORE_THAN_DAYS.search(text if AS_BEFORE.get() else _ONE_CLOCK.sub(" ", CLOCKS.sub(" ", text, count=1), count=1)):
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


def time_mask(request: str):
    """(설명, 볼 시각 집합, 볼 요일 집합, 시간대 말을 뺀 질문) 또는 None. 요일은 월=0."""
    low = request.lower()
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
    if re.search(r"업무\s*시간|근무\s*시간|business\s*hours|working\s*hours", low):
        hours = frozenset(range(*BUSINESS_HOURS))
        if days is None:
            days, label = WEEKDAYS, ["평일(weekdays)"]
        label.append("업무 시간 09~18시(business hours)")
    elif re.search(r"야간|(?<![\w-])night(?![\w-])", low):
        hours = frozenset(list(range(22, 24)) + list(range(0, 6)))
        label.append("야간 22~06시(night)")
    elif re.search(r"새벽(?!\s*\d)", low):
        hours = frozenset(range(0, 6))
        label.append("새벽 00~06시(early morning)")
    elif AS_BEFORE.get():
        low = re.sub(r"(?<![\d:])(\d{1,2})\s*(am|pm)\s*(?:-|~|to)\s*(\d{1,2})\s*(am|pm)(?![a-z])",
                     lambda g: f"{'오전' if g[2] == 'am' else '오후'} {g[1]}시~{'오전' if g[4] == 'am' else '오후'} {g[3]}시", low)
        low = re.sub(r"(?<![\d:.])(\d{1,2})\s*-\s*(\d{1,2})\s*시(?!간)", r"\1시~\2시", low)
        m = _HOUR_RANGE_BEFORE.search(low)
        if m and (DAILY.search(low) or days is not None or _RELATIVE_SPAN_BEFORE.search(low)):
            h1, h2 = (int(h) + 12 * (part in ("오후", "저녁", "밤", "pm") and int(h) < 12) for part, h in
                      ((m[1], m[2]), (m[3] or (m[1] if int(m[4]) > int(m[2]) else None), m[4])))
            h1, h2 = h1 % 24, h2 % 24
            if h2 == h1:
                h2 = (h1 + 1) % 24
            hours = frozenset(range(h1, h2) if h1 < h2 else list(range(h1, 24)) + list(range(0, h2)))
            label.append(f"매일 {h1:02d}~{h2:02d}시(daily)")
            low = low[:m.start()] + " " + low[m.end():]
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
        low = re.sub(r"((?:업무|근무)\s*시간대?\s*(?:에|인|은|\()?\s*)" + (_HOUR_RANGE_BEFORE.pattern if AS_BEFORE.get() else _BARE_CLOCKS) + r"\)?", r"\1 ", low)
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
                    if (hours is None or d.hour in hours) and (days is None or d.weekday() in days):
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
                if (hours is None or d.hour in hours) and (days is None or d.weekday() in days):
                    keep_t.append(t)
                    keep_x.append(x)
            kept += len(keep_t)
            st["timestamps"], st["data"] = keep_t, keep_x
    return kept, total
