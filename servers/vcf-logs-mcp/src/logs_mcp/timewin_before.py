"""The readers of a period, as they were on main f4ad7f77 before this change: the words of time learnt lately (last night by "간밤", weekdays, "다음 날 9시까지", a length after a start, time
zones, hours by name ...) are unknown here.

A sentence that says more than one time is read by these (timewin.parse_window, phrases.one_time): which of the times is the one asked of is not for a list of words to say,
and what was right before stays right. Taken over word for word and not to be mended here; tests/test_two_times_1227 holds the answers to a table made on main.
(한국어: 때를 둘 이상 말한 문장은 이 PR 전의 읽기 그대로 읽는다. main 의 코드를 글자 그대로 옮긴 것이라 여기서 고치지 않는다.)
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Optional, Tuple

from . import weekuntil

KST = dt.timezone(dt.timedelta(hours=9))
DAY = 86400 * 1000


def now_ms() -> int:
    return int(dt.datetime.now(tz=KST).timestamp() * 1000)


def kst(ms: int, short: bool = False) -> str:
    t = dt.datetime.fromtimestamp(ms / 1000, tz=KST)
    return t.strftime("%m-%d %H:%M") if short else t.strftime("%Y-%m-%d %H:%M KST")


def _ms(t: dt.datetime) -> int:
    return int(t.timestamp() * 1000)


def _day(today: dt.datetime, month: int, day: int, year: Optional[int] = None) -> Optional[dt.datetime]:
    try:
        d = today.replace(year=year or today.year, month=month, day=day)
    except ValueError:              # 2월 30일, 13월 -- not a date, and not a crash
        return None
    if year is None and d > today:
        d = d.replace(year=d.year - 1)
    return d


_NUM = r"(?<![0-9A-Za-z_.:/-])(\d+)\s*"
_UNITS = (("개월", 30 * DAY), ("달", 30 * DAY), ("주", 7 * DAY), ("일", DAY), ("시간", 3600_000),
          ("분(?!기(?!록))", 60_000), ("months?", 30 * DAY), ("weeks?", 7 * DAY), ("days?", DAY),
          ("hours?", 3600_000), ("hrs?", 3600_000), ("min(?:ute)?s?", 60_000))
_HOUR = re.compile(r"(새벽|아침|오전|점심|낮|오후|저녁|밤)?\s*(?<![0-9A-Za-z])(\d{1,2})\s*시(?!간)(?:\s*(\d{1,2})\s*분)?")
_PM = ("오후", "저녁", "밤")


def _of_noon_on(part: Optional[str], hour: int) -> bool:
    return part in _PM and hour < 12 or part in ("낮", "점심") and hour < 7


def _night_or_day(hour: int, part: Optional[str], text: str, base: dt.datetime) -> dt.datetime:
    """The day and hour one clock time means. 어젯밤 11시 = yesterday 23:00, 어젯밤 8시 =
    yesterday 20:00, 어젯밤 2시 = today 02:00; otherwise 어제 shifts the day and
    오후/저녁/밤 add 12."""
    if "어젯밤" in text or "지난밤" in text:
        if hour == 12:
            hour = 0                                                    # last night's twelve is the midnight, not the noon before it
        elif hour >= 6:
            base -= dt.timedelta(days=1)
            if hour < 12:
                hour += 12
    else:
        if "어제" in text:
            base -= dt.timedelta(days=1)
        if part == "밤" and hour < 5:
            # "어제 밤 2시" is 02:00 after that evening, not 14:00 (QA 7c5bad6 M3).
            base += dt.timedelta(days=1)
        elif _of_noon_on(part, hour):
            hour += 12
    return base.replace(hour=hour)


def _start_of_range(m, text: str, base: dt.datetime) -> dt.datetime:
    return _night_or_day(int(m.group(2)) % 24, m.group(1), text, base).replace(minute=int(m.group(3) or 0))


def _after(a: dt.datetime, m, first=None) -> dt.datetime:
    """The end of a range: the first time after the start that the second clock time can
    mean. Taking the first's 오후 blindly made "어제 밤 11시부터 1시까지" end at 13:00 and
    "어젯밤 2시~3시" start at 14:00 (QA 2026-10-17)."""
    hour, minute = int(m.group(2)) % 24, int(m.group(3) or 0)
    midnight = hour == 12 and a.hour > 12 and m.group(1) in (None, "밤")
    if midnight:
        hour = 0                                                        # "어젯밤 10시부터 12시까지"
    # A start past twelve is of the 24-hour clock, and so is the end: "18시부터 9시까지" stopped at 21:00 and "19:00~08:00" at 20:00, the night left out.
    hours = [0] if midnight else [hour + 12] if _of_noon_on(m.group(1), hour) else (
        [hour] if m.group(1) or hour >= 12 or first is not None and int(first.group(2)) > 12 else [hour, hour + 12])
    cands = [a.replace(hour=h % 24, minute=minute) + dt.timedelta(days=d) for d in (0, 1) for h in hours]
    return min(c for c in cands if c > a)


_DAY_BACK = {"오늘": 0, "어제": 1, "그제": 2, "그저께": 2}
_DAYS = r"(?:어제|오늘|(?<!엊)그제|그저께)"


def _clock(text: str, base: dt.datetime, now: Optional[dt.datetime] = None) -> Optional[Tuple[int, int, str]]:
    hours = list(_HOUR.finditer(text))
    today, said = base, text
    ranged = len(hours) >= 2 and re.search(r"부터|~|에서|from|-|–|〜", text[hours[0].end():hours[1].start()])
    first = re.findall(_DAYS, text[:hours[0].start()]) if hours else []
    if first and _DAY_BACK[first[-1]] == 2 and (ranged or len(re.findall(_DAYS, text)) == 1):
        # "그제 15시": counted from that day; the "어제" of "그제 22시부터 어제 2시까지" is the end's (blanked, positions kept).
        base, text = base - dt.timedelta(days=2), text.replace("어제", "  ")
    if ranged:
        # "오늘 오전 9시부터 10시까지" was read as 9시 +-1h (100-question run, 2026-10-17):
        # a range of two clock times is that range.
        a = _start_of_range(hours[0], text, base)
        b = _after(a, hours[1], hours[0])
        last = re.findall(_DAYS, said[hours[0].end():hours[1].start()])
        if last:
            # The end names its day: "그제 9시부터 어제 18시까지" ended on the day it began.
            named = _start_of_range(hours[1], " ", today - dt.timedelta(days=_DAY_BACK[last[-1]]))
            b = named if named > a else b
        if now is not None and a > now and not re.search(r"오늘|today", text):
            # "오후 2시부터 4시" asked at 03:00 means yesterday afternoon.
            a, b = a - dt.timedelta(days=1), b - dt.timedelta(days=1)
        return _ms(a), _ms(b), "그 시간대"
    h = hours[0] if hours else None
    if not h:
        return None
    at = _start_of_range(h, text, base)
    # "오늘 9시부터" is 9:00 until now, "어제 18시까지" midnight until 18:00 -- not 9:00 +-1h (QA M3).
    tail = text[h.end():h.end() + 6]
    if now is not None and re.match(r"\s*(?:부터|이후|from|since)", tail) and at < now:
        return _ms(at), _ms(now), "그 시각부터 지금까지"
    if re.match(r"\s*(?:까지|이전|전까지|until)", tail):
        return _ms(at.replace(hour=0, minute=0)), _ms(at), "그 날 0시부터 그 시각까지"
    return _ms(at - dt.timedelta(hours=1)), _ms(at + dt.timedelta(hours=1)), "그 시각 앞뒤 1시간"


# "지난주" is last Monday 00:00 to this Monday 00:00 and "이번 주" this Monday 00:00 to now, as Operations and vCenter read
# them (admin decision 2026-12-22): the same question over the logs and over the alerts must name one week. "일주일" is a
# length and stays seven days. "지난 주"·"저번 주"·"이번 주" with a space fell to the default 24 hours before.
_LAST_WEEK = r"(?:(?:지난|저번)\s*주(?![일말])|\blast\s+week\b)"
_THIS_WEEK = r"(?:이번\s*주(?!말)|금주|\bthis\s+week\b)"
# Left on the reading they had: a weekday or a weekend of the week, the week before last, "지난 주요 로그" (the main ones),
# the base of a comparison ("지난주 대비"), whose window has to reach now, and "in the last week", a length as "past week" is.
_WEEK_NOT = re.compile(r"[월화수목금토일]요일|주말|(?:지지난|저저번)\s*주|(?:지난|저번|이번)\s*주요\s*[가-힣a-z]"
                       r"|(?<![a-z])(?:in|over|during|for|within)\s+the\s+last\s+week(?!end|['’]s)"
                       rf"|(?:{_LAST_WEEK}|{_THIS_WEEK})\s*(?:의|과|와|랑|이랑|하고|에)?\s*(?:대비|보다|비해|비하|비교|vs|versus)"
                       rf"|(?<![a-z0-9_.-])(?:vs\.?|versus|than|compared\s+(?:to|with))\s+(?:{_LAST_WEEK}|{_THIS_WEEK})")
# "지난주 말고 이번 주" is this week. With no other week said ("지난주 말고") the reading stays the one it had. "아니면" is "or".
_WEEK_DOWN = re.compile(rf"(?:{_LAST_WEEK}|{_THIS_WEEK})\s*(?:는|은|가|것은|거는|건)?\s*(?:말고|빼고|제외|아[니닌](?!면)|대신)"
                        rf"|(?<![a-z])(?:not|except)\s+(?:{_LAST_WEEK}|{_THIS_WEEK})")
_SINCE_WEEK = re.compile(_LAST_WEEK + r"\s*(?:부터|이후|이래)|\b(?:since|from)\s+" + _LAST_WEEK)


# "past week", "지난 한 주" are lengths like "일주일"; they fell to the default 24 hours.
_PAST_WEEK = re.compile(r"\bpast\s+week\b|(?:지난|최근)\s*한\s*주(?:일?간|일|의|\s*동안)?(?![가-힣])")


def _week(text: str, today: dt.datetime, end: int) -> Optional[Tuple[int, int, str]]:
    text = _WEEK_DOWN.sub(" ", text)
    last, this = re.search(_LAST_WEEK, text), re.search(_THIS_WEEK, text)
    if not (last or this) or _WEEK_NOT.search(text):
        return None
    monday = today - dt.timedelta(days=today.weekday())
    before = _ms(monday - dt.timedelta(days=7))
    if last and (this or _SINCE_WEEK.search(text)):
        return before, end, "지난주 월요일 0시부터"
    if last:
        return before, _ms(monday), "지난주(월~일)"
    return _ms(monday), end, "이번 주 월요일 0시부터"


# "어제 말고 오늘" is today; "어제" anywhere in the sentence made it yesterday (#1170 Q-8).
# Only where the other day follows at once and no clock, range, comparison or third day is said. Operations' words
# (product_mcp/timeofday.py), copied: a product server imports no other product; gateway/tests/test_period_agree holds the two together.
_DAY_KEPT = re.compile(rf"({_DAYS})\s*(?:이|가|은|는)?\s*(?:말고|빼고|제외하고|대신|아니라|아니고|아닌)\s*,?\s*(?=(?!\1){_DAYS})")
_MORE_THAN_DAYS = re.compile(r"\d\s*시(?!간)|\d:\d\d|오전|오후|아침|점심|저녁|새벽|밤|낮|정오|자정|부터|까지|이후|이전|~|대비|비교|보다|요일|주말"
                             r"|(?<![a-z])(?:vs|versus|yesterday|today)(?![a-z])", re.I)


# "어제부터", "어제부터 오늘까지" lost today as well. Another end or a length after it is read as it was.
# "logs from yesterday" are yesterday's: "from" is up to now only where the sentence says so.
_SINCE_YESTERDAY = re.compile(r"어제\s*(?:부터|이후|이래)"
                              r"|(?<![a-z])since\s+yesterday(?![a-z])(?!\s*(?:\d|(?:at|morning|noon|afternoon|evening|night|(?:until|till|to)(?!\s+(?:now|today)))(?![a-z])))"
                               r"|(?<![a-z])from\s+yesterday\s+(?:(?:to|until|till)\s+(?:now|today)|onwards?|on(?!\s*[a-z0-9]))(?![a-z])|(?<![a-z])starting\s+from\s+yesterday(?![a-z])")
_SINCE_DAY_BEFORE = re.compile(r"(?:(?<!엊)그제|그저께)\s*(?:부터|이후|이래)")
_TO_NOW = re.compile(r"(?:오늘|금일|지금|현재)\s*까지")
_COUNTED_DAYS = {"이틀": 2, "사흘": 3, "나흘": 4, "열흘": 10}
_AN_END = re.compile(rf"까지|~|(?:\d+\s*(?:분|시간|일|주|개월|달)|하루|{'|'.join(_COUNTED_DAYS)})\s*(?:간|동안)|비교|대비")
# "지난 이틀 동안" is "지난 2일 동안"; alone ("이틀에 한 번", "이틀 전") the word is no length back from now.
_COUNTED = re.compile(rf"(지난|최근)\s*({'|'.join(_COUNTED_DAYS)})(?!\s*(?:간격|마다|주기))|(?<![가-힣])({'|'.join(_COUNTED_DAYS)})(?=\s*(?:동안|간(?![가-힣])|전부터))")


# Two days said together, in either order ("어제와 오늘", "오늘과 어제", "그제~어제"). Set against each other ("어제와 오늘 비교") or
# with a clock beside them they are read as they were.
_TWO_DAYS = re.compile(rf"({_DAYS})(?:\s*이?\s*아니면|\s*(?:와|과|랑|이랑|하고|및|그리고|[,·~]))?\s*({_DAYS})")
_DAY_TO_DAY = re.compile(rf"({_DAYS})\s*부터\s*({_DAYS})")
_COMPARED = re.compile(r"대비|비교|보다|차이|다른|달라|(?<![a-z])(?:vs|versus)(?![a-z])")
_PART_OF_DAY = re.compile(r"\d\s*시(?!간)|\d:\d\d|오전|오후|아침|점심|저녁|새벽|밤|낮|정오|자정")
# The half of the one day said, split at noon as Operations splits it ("어제 오후 로그" was all of yesterday).
_HALF = re.compile(rf"({_DAYS})\s*(오전|오후)(?!\s*(?:\d|부터|까지|~|-|에서|이후|이전|이래|사이|대비|전(?![가-힣])|후(?![가-힣])))")


_DAY_BEFORE = re.compile(r"(?<!엊)그제|그저께")


def _since(day: "re.Pattern[str]", text: str) -> bool:
    m = day.search(text)
    return bool(m) and not _AN_END.search(_TO_NOW.sub(" ", text[m.end():]))


# "그제 패치 후부터 로그" begins that day, "그제 업그레이드한 esx08 로그" is not about that day's lines at all.
_WORK = r"(?:업그레이드|패치|점검|교체|설치|재부팅|재시작|배포|추가|변경|작업|이전|마이그레이션|업데이트|등록|생성)"
_AFTER_WORK = re.compile(rf"(?:(?<!엊)그제|그저께)\s*(?:\S+\s+)?{_WORK}\s*(?:한|된)?\s*(?:이후|후|뒤)(?:\s*(?:부터|로))?(?![가-힣])")
_WORKED_ON = re.compile(rf"(?:(?<!엊)그제|그저께)\s*(?:에\s*)?(?:\S+\s+)?{_WORK}\s*(?:한|된|했던|됐던|시킨)(?![가-힣])")


def _whole_days(text: str, today: dt.datetime, end: int) -> Optional[Tuple[int, int, str]]:
    """The day before yesterday, half a day, and two days said together. "그제" was not read at all (the default 24 hours, or
    the other day of the sentence), and "어제와 오늘" lost today."""
    said = re.findall(r"어제|오늘|그제|그저께", text)
    if not 1 <= len(said) <= 2 or _COMPARED.search(text) or re.search(rf"{_LAST_WEEK}|{_THIS_WEEK}", text):
        return None

    def start(back: int) -> int:
        return _ms(today - dt.timedelta(days=back))
    half = _HALF.search(text)
    if half and len(said) == 1 and len(re.findall(r"오전|오후", text)) == 1:
        a = start(_DAY_BACK[half.group(1)])
        a, b = (a, a + DAY // 2) if half.group(2) == "오전" else (a + DAY // 2, a + DAY)
        return (a, min(b, end), " ".join(half.groups())) if a < end else None
    if len(said) == 2:
        if _PART_OF_DAY.search(text):
            return None
        two = _DAY_TO_DAY.search(text)
        two = two if two and _DAY_BACK[two.group(1)] > _DAY_BACK[two.group(2)] else _TWO_DAYS.search(text)
        if not two or "까지" in re.sub(rf"{_DAYS}\s*까지", " ", text):
            return None
        far, near = sorted((_DAY_BACK[d] for d in two.groups()), reverse=True)
        if far == near:
            return None
        names = ("오늘", "어제", "그저께")
        return (start(far), end, f"{names[far]} 0시부터") if near == 0 else (start(far), start(near - 1), f"{names[far]}~{names[near]}")
    if not _DAY_BEFORE.search(text):
        return None
    if _since(_SINCE_DAY_BEFORE, text) or _AFTER_WORK.search(text):
        return start(2), end, "그저께 0시부터"
    return None if _WORKED_ON.search(text) else (start(2), start(1), "그저께 하루")


def _said_hour(at: dt.datetime) -> str:
    return f"{at.hour}시" + (f" {at.minute}분" if at.minute else "")


def _said_end(end: dt.datetime, now: dt.datetime) -> str:
    if end >= now:
        return "지금"
    whole = end.hour == end.minute == 0                               # that midnight closes the day before
    back = (now.date() - end.date()).days + whole
    return {0: "오늘", 1: "어제", 2: "그저께"}.get(back, f"{back}일 전") + ("" if whole else f" {_said_hour(end)}")


# A range of hours ("9시부터 18시까지", "9~18시", "09:00~18:00") and the words that make it the hours of each of many days. Operations reads
# the same ones (product_mcp/timeofday.py; a product imports no other), held together by gateway/tests/test_period_agree.
_A_CLOCK = r"(?:(?:새벽|아침|오전|점심|낮|오후|저녁|밤)\s*)?\d{1,2}(?:\s*시(?!간|작|스)(?:\s*\d{1,2}\s*분|\s*반)?|:[0-5]\d(?![\d:]))"
_HOURS = re.compile(rf"(?<![0-9A-Za-z_:./-])(?:{_A_CLOCK}|\d{{1,2}}(?=\s*[~∼〜-]\s*\d{{1,2}}\s*시(?!간|작|스)))\s*(?:부터|에서|[~∼〜-])\s*{_A_CLOCK}(?:\s*(?:까지|사이))?")
_MANY_DAYS = re.compile(r"매일|날마다|평일|주중|주말|올해|금년|작년|지난해|(?:지난|저번|이번)\s*(?:분기|해)|\d\s*분기|[상하]반기|(?<!\d)\d{1,2}\s*월(?!\s*\d)(?!요일)(?!\s*[^\s\d]+\s*(?:이후|이전|뒤|후|전)(?![가-힣]))|(?:이틀|사흘|나흘|닷새|엿새|일주일|열흘|보름|며칠|\d\s*(?:일|주일?|개월|달))\s*(?:간|동안)|\d{4}\s*년(?!\s*\d)")
_ONE_DAY = re.compile(r"어제|오늘|금일|그제|그저께|어젯밤|지난밤|[월화수목금토일]요일|\d\s*일(?![가-힣])|\d\s*일\s*전|\d-\d")
# Another time said beside "9시부터 지금까지": the hour is that day's.
_PERIOD_BESIDE = re.compile(r"어제|오늘|금일|그제|그저께|어젯밤|지난|간밤|내일|모레|익일|매일|날마다|평일|주중|주말|올해|금년|작년|이번|저번|최근|과거|다음|금주|금월|전월|[월화수목금토일]요일|이틀|사흘|나흘|닷새|엿새|열흘|보름|며칠|(?:한|두|세|네|몇)\s*(?:주|달|개월)|주일|(?<![가-힣])전(?=부터|\s|에)"
                            r"|\d\s*(?:일|주|개월|달|년|월|분기)|\d\s*(?:분|시간)\s*(?:전|동안|간|이내)|\d-\d|\d/\d|\d\s*시(?!간)|\d:\d\d|(?<![a-z])(?:yesterday|today|last|past|this|since)(?![a-z])", re.I)
_TO_COME = re.compile(r"내일|모레|익일|다음\s*(?:주|달)")
_TURNED_DOWN = re.compile(r"\s*(?:은|는|을|를|만)?\s*(?:빼고|빼|뺀|제외|말고|아닌|이외|외(?=[에의\s]))")


# "삼일 전", "삼일간", "2주 전" as weekuntil reads them: unread, they left the hours to the nearest day.
_DAYS_SPELLED = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9, "십": 10}


def _spelled(request: str) -> str:
    # "2026.12.21 9시~18시" was today's hours: the date was not seen.
    text = re.sub(r"(?<![\w.])(20\d\d)\.\s?(1[0-2]|0?[1-9])\.\s?(3[01]|[12]\d|0?[1-9])(?![\d.]*\d)\.?(?![a-z-])", lambda m: f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}", request or "", flags=re.I)
    text = re.sub(r"(?<![가-힣\d])([일이삼사오육칠팔구십])일(?=\s*(?:전|간|동안))", lambda m: f"{_DAYS_SPELLED[m[1]]}일", text)
    return re.sub(r"(?<![\d.])(\d{1,2})\s*주일?(?=\s*전(?!부터))", lambda m: f"{int(m[1]) * 7}일", text)


def to_come(said: str) -> bool:
    return _TO_COME.match(said) is not None


# "업무 시간" is 09-18, as Operations filters by it (product_mcp/timeofday.py BUSINESS_HOURS). Of one day it is a window; of no day or of many it is
# the hours of each day, which this server does not filter by. The word was dropped: "업무 시간 에러 로그" was the last 24 hours, the night with them.
BUSINESS_HOURS = (9, 18)
_BUSINESS = re.compile(r"(?:업무|근무)\s*시간대?|(?<![a-z])(?:business|working)\s*hours", re.I)
_NOT_THOSE = re.compile(r"\s*(?:이|을|만|은)?\s*(?:이?외(?=[에의\s]|$)|밖|빼|뺀|제외|말고|아닌|아니|끝|지나|지난|이?전(?![가-힣])|이?후(?![가-힣])|이전|이후|부터|까지)")
_A_DAY = re.compile(r"어제|오늘|금일|그제|그저께|[월화수목금토일]요일|(?:이틀|사흘|나흘|닷새|엿새|일주일|열흘|보름|\d\s*일)\s*전|\d\s*월\s*\d{1,2}\s*일|(?<![\w.:/-])(?:1[0-2]|0?[1-9])/(?:3[01]|[12]\d|0?[1-9])(?=\s*(?:에|의)?\s*업무시간)|(?<![\w-])(?:\d{4}-)?\d{1,2}-\d{1,2}(?![\w-])|yesterday|today", re.I)


def _business(text: str) -> Tuple[str, str]:
    """(the words of business hours that are not read, "") or ("", the sentence with one day's written as clocks); ("", "") when none is said or a
    range of clocks says which hours."""
    text = _DAY_KEPT.sub("", text)                                        # "어제 말고 오늘 업무 시간": one day
    m = _BUSINESS.search(text)
    if not m or _HOURS.search(text):
        return "", ""
    down = _NOT_THOSE.match(text, m.end())
    if down:
        return text[m.start():down.end()].strip(), ""
    rest = f"{text[:m.start()]} 업무시간 {text[m.end():]}"                   # 12/21 is a day only right before it: "1/1 포트" is a port
    if len(_A_DAY.findall(rest)) != 1 or _MANY_DAYS.search(rest) or re.search(r"부터|까지|[~∼〜]|\d\s*시(?!간)|\d:\d\d", rest):
        return m.group(0), ""
    clocks = f"{text[:m.start()]}{BUSINESS_HOURS[0]}시부터 {BUSINESS_HOURS[1]}시까지{text[m.end():]}"
    # The clocks beside an English day word were read as the nearest ones.
    return "", re.sub(r"(?<![a-z])today(?![a-z])", "오늘", re.sub(r"(?<![a-z])yesterday(?![a-z])", "어제", clocks, flags=re.I), flags=re.I)


def without_business_hours(request: str) -> str:
    """The sentence of a cause question with "업무 시간" made a word no reader takes. A cause is looked for in the lines around the alert, whatever hours are
    named: asked back or cut to 09-18, "업무 시간 esx08 장애 원인" lost the analysis it had. A range of clocks beside it is still read."""
    return request if _HOURS.search(request or "") else _BUSINESS.sub("업무", request or "")


_HOUR_TO_NOW = re.compile(rf"(?<![0-9A-Za-z가-힣_:./-])({_A_CLOCK})\s*(?:부터|에서|[~∼〜–-])\s*(?:지금|현재)(?:\s*까지)?(?![가-힣]|\s*(?:빼|뺀|제외|말고|아닌|이외))")


def _hour_to_now(text: str, now: dt.datetime) -> str:
    """"9시부터 지금까지 에러 로그" with its day: by "지금" alone it was the last hour. An hour not come yet today is yesterday's. Operations has the same."""
    # "오늘 9시~지금까지" was the hour around 09:00: with the sign no reader below knows the hour for a start.
    text = re.sub(r"(\d\s*시(?:\s*\d{1,2}\s*분|\s*반)?|\d:[0-5]\d)\s*[~∼〜–-]\s*(지금|현재)(?=\s*까지|\s|$)", r"\1부터 \2", text)
    text = re.sub(r"(\d\s*시)\s*반(?=\s*(?:부터|에서)\s*(?:지금|현재))", r"\1 30분", text)
    asked, text = text, re.sub(r"(?<![가-힣])(어젯|지난)\s+밤", r"\1밤", text)          # "어젯 밤 11시": the "밤" is not the hour's
    m = _HOUR_TO_NOW.search(text)
    h = _HOUR.search(re.sub(r"시\s*반", "시 30분", re.sub(r"(\d{1,2}):(\d\d)", r"\1시 \2분", m[1]))) if m else None
    if h is None or int(h.group(2)) > 24:
        return asked
    hour, minute = int(h.group(2)) % 24, int(h.group(3) or 0)
    night = re.search(r"(?<![가-힣])(?:어젯\s*밤|지난\s*밤|간밤)\s*(?:에|의)?\s*$", text[:m.start()])
    if night and h.group(1) in (None, "밤"):
        # "어젯밤 11시부터 지금까지": yesterday's night, asked at 23:50 too.
        hour = 0 if hour == 12 else hour + 12 if 6 <= hour < 12 else hour
        begin, today = night.start(), hour < 6 and (hour, minute) < (now.hour, now.minute)
    elif _PERIOD_BESIDE.search(text[:m.start()] + " " + text[m.end():]):
        return asked
    else:
        hour = 0 if hour == 12 and h.group(1) in ("오전", "새벽", "아침", "밤") else hour + 12 if _of_noon_on(h.group(1), hour) else hour
        begin, today = m.start(), (hour, minute) < (now.hour, now.minute)
    return f"{text[:begin]}{'오늘' if today else '어제'} {hour}시" + (f" {minute}분" if minute else "") + f"부터 지금까지{text[m.end():]}"


def _unread_hours(text: str) -> Tuple[str, bool]:
    """(the words of hours that are of no one past day, whether of each day), or ("", False). "매일 9시부터 18시까지" and "11월 9시~18시" were read as
    those hours of the nearest day, "… 빼고" as the very hours left out, "내일 …" as yesterday's, and of two ranges the first alone."""
    found = list(_HOURS.finditer(text))
    if not found:
        return "", False
    first, last = found[0].start(), found[-1].end()
    down = _TURNED_DOWN.match(text, last)
    if down:
        return text[first:down.end()].strip(), False
    rest = _HOURS.sub(" ", text)
    if _ONE_DAY.search(rest):
        return "", False                                                # read with the day that is said
    # "내일 점검인데 9시~10시 에러 로그": the hours are tomorrow's only right before them, or right after.
    ahead = re.search(rf"(?:{_TO_COME.pattern})\s*(?:에|의)?\s*$", text[:first]) or re.match(rf"\s*(?:에|의)?\s*(?:{_TO_COME.pattern})", text[last:])
    many = _MANY_DAYS.search(rest)
    if ahead or len(found) > 1:
        day = re.search(rf"(?:{_TO_COME.pattern})\s*(?:에|의)?\s*$", text[:first])
        return text[day.start() if day else first:last].strip(), False
    if not many:
        return "", False
    before = re.search(rf"(?:{_MANY_DAYS.pattern})\s*(?:에|의)?\s*$", text[:first])
    return text[before.start() if before else first:last].strip(), True


def unread_stretch(request: str, now: Optional[int] = None) -> Tuple[str, bool]:
    """(the words of a stretch of days with hours that cannot be read, whether they are hours of each day), or ("", False).

    "금요일 저녁부터 월요일 아침까지" was answered over the last 24 hours and "월요일부터 수요일까지 매일 9시~18시" over today's 9 to 18: the caller
    asks back, since lines of another period look like the ones asked for."""
    at = dt.datetime.fromtimestamp((now if now is not None else now_ms()) / 1000, tz=KST)
    text = weekuntil.without_deadline(_hour_to_now(_spelled(request), at), at)
    each_day = weekuntil.daily(text)
    if each_day:
        return each_day, True
    said = weekuntil.points(text, at)
    if said and said.span is None and weekuntil.clocked(text, at):
        return said.said, False
    if said:
        return "", False
    text = " ".join(text.split())
    business = _business(text)[0]
    return (business, True) if business else _unread_hours(text)


def parse_window(request: str, now: Optional[int] = None,
                 default_hours: int = 24) -> Tuple[int, int, str]:
    """(start ms, end ms, how it was read)."""
    end = now if now is not None else now_ms()
    at = dt.datetime.fromtimestamp(end / 1000, tz=KST)
    request = weekuntil.without_deadline(_hour_to_now(_spelled(request), at), at)
    business = _business(" ".join((request or "").split()))[1]
    if business:
        a, b, how = parse_window(business, end, default_hours)
        return a, b, f"{how}; 업무 시간은 {BUSINESS_HOURS[0]:02d}~{BUSINESS_HOURS[1]}시로 읽음(business hours)"
    said = weekuntil.until(request, at)
    points = weekuntil.points(request, at)
    if said and said[1]:
        unread = points.unread if points else ()
        return (_ms(said[1][0]), min(_ms(said[1][1]), end),
                said[0] + (f"; '{'·'.join(unread)}' 은(는) 몇 시인지 읽지 못함" if unread else "")
                + ("; 끝은 아직 오지 않아 지금까지만 읽음" if points and points.cut else ""))
    ago = weekuntil.since_ago(request, at)
    if ago and (ago.closed or not ago.rolling or not ago.count[0].isdigit()):          # "3일 전부터" alone is the length "지난 3일" below
        to_now = ago.end >= at
        beside = _PART_OF_DAY.search(ago.rest)                        # "3일 전부터 어제까지 밤 11시": an hour of each day, not read here
        unread = ago.unread + ((beside.group(0),) if beside else ())
        how = f"지난 {ago.days}일" if ago.rolling else f"{ago.days}일 전 {_said_hour(ago.start)}부터 {_said_end(ago.end, at)}까지"
        return (end - ago.days * DAY if ago.rolling else _ms(ago.start), end if to_now else _ms(ago.end),
                how + (f"; '{'·'.join(unread)}' 은(는) 몇 시인지 읽지 못함" if unread else ""))
    # "3일 전부터 5일 전까지", said not to be read: its two lengths added up were eight days.
    try:
        a, b, how = _window(points.rest if points else request, end, default_hours)
    except OverflowError:                                               # "9999-12-31": no calendar holds the day after
        a, b, how = end - default_hours * 3600 * 1000, end, f"기본 {default_hours}시간(default); 말한 날짜는 읽지 못함"
    whole = weekuntil.clocked(request, at)
    if whole and whole.cut and a < end < b:                             # "어제 9시부터 오늘 18시까지"
        b, how = end, how + "; 끝은 아직 오지 않아 지금까지만 읽음"
    elif how == "그 시간대" and a < end < b and not _ONE_DAY.search(request or ""):                             # "9시부터 18시까지" at ten: the hours still running
        b, how = end, how + "; 끝은 아직 오지 않아 지금까지만 읽음"
    return (a, b, f"{how}; '{said[0]}' 의 끝은 읽지 못함") if said else (a, b, how)


def _window(request: str, end: int, default_hours: int) -> Tuple[int, int, str]:
    text = (request or "").lower()
    t_end = dt.datetime.fromtimestamp(end / 1000, tz=KST)
    today = t_end.replace(hour=0, minute=0, second=0, microsecond=0)
    # "어제 말고 오늘 9시부터 12시까지" was yesterday's: the hours are of the day that is kept.
    if len(re.findall(r"어제|오늘|그제|그저께", text)) == 2 and not _MORE_THAN_DAYS.search(
            re.sub(_A_CLOCK, " ", _HOURS.sub(" ", text, count=1), count=1)):
        text = _DAY_KEPT.sub("", text)

    # "12월 20일부터 22일까지", "12월 20일~22일": the end's month is the start's, or the next ("11월 28일부터 3일까지"), as Operations reads
    # it. Only a closed end: "부터 3일" may be a length. That one day alone was read.
    text = re.sub(r"((\d{1,2})\s*월\s*(\d{1,2})\s*일\s*)(부터\s*(?=\d{1,2}\s*일\s*까지)|[~∼〜]\s*(?=\d{1,2}\s*일(?!\s*(?:간|동안|전))))(\d{1,2})(?=\s*일)",
                  lambda m: f"{m[1]}{m[4]}{int(m[2]) if int(m[5]) >= int(m[3]) else int(m[2]) % 12 + 1}월 {m[5]}", text)

    # "12/20~12/22", as Operations reads it: only as a range, and not ports, slots or VLANs ("포트 1/1~1/12"). The last 24 hours were read.
    text = re.sub(r"(?<![\w.:/-])(\d{4})/(1[0-2]|0?[1-9])/(3[01]|[12]\d|0?[1-9])(?![\d/])", r"\1-\2-\3", text)
    text = re.sub(r"(?<![\w.:/-])(1[0-2]|0?[1-9])/(3[01]|[12]\d|0?[1-9])(\s*(?:부터|[~∼〜]|(?<=\s)-(?=\s))\s*)(1[0-2]|0?[1-9])/(3[01]|[12]\d|0?[1-9])(?![\d./:-])",
                  lambda m: m[0] if re.search(r"(?:포트|port|슬롯|slot|vlan|eth\w*|gi|te|디스크|코어|인터페이스)\s*$", text[:m.start()])
                  else f"{int(m[1])}월 {int(m[2])}일{m[3].strip()} {int(m[4])}월 {int(m[5])}일", text)

    # Dates: ISO "2026-10-14 02:00", "10-14 02:00", "9월 21일 (부터 9월 23일까지)".
    # Slashes are left out: "포트 1/31", "디스크 2/3" are not dates.
    dates = []
    for m in re.finditer(r"(?<![\w.:/-])(?:(\d{4})-)?(\d{1,2})-(\d{1,2})(?![\d.:/-])"
                         r"(?:[ t]+(\d{1,2}):(\d{2}))?", text):
        d = _day(today, int(m.group(2)), int(m.group(3)), int(m.group(1)) if m.group(1) else None)
        if d is not None:
            dates.append((d, m.group(4), m.group(5)))
    year = None
    for m in re.finditer(r"(?:(작년|지난해|올해|금년|(?<!\d)\d{4}\s*년)\s*)?(?<![\w.])(\d{1,2})\s*월\s*(\d{1,2})\s*일", text):
        # "작년 12월 20일부터 22일까지" was this December: the year said goes for the end too, unless it has its own.
        if m.group(1):
            year = int(m.group(1)[:4]) if m.group(1)[0].isdigit() else today.year - (m.group(1) in ("작년", "지난해"))
        d = _day(today, int(m.group(2)), int(m.group(3)), year)
        if d is not None and year is not None and not m.group(1) and dates and d < dates[-1][0] and d.month < dates[-1][0].month:
            d = _day(today, d.month, d.day, year + 1) or d              # "작년 12월 30일부터 1월 2일까지": into the next year, as weekuntil._date_said
        if d is not None:
            dates.append((d, None, None))
    if len(dates) >= 2 and any(w in text for w in ("부터", "~", "에서", "from", "until", "까지")):
        a, b = dates[0][0], dates[1][0]
        if b < a and _ms(b + dt.timedelta(days=366)) > end:
            return _ms(a), end, "그 기간"                               # "12월 20일부터 25일까지" on the 23rd: its end is to come, not last year's
        a, b = sorted([a, b])
        return _ms(a), _ms(b + dt.timedelta(days=1)), "그 기간"
    if dates:
        d, hh, mm = dates[0]
        if hh is not None:
            at = d.replace(hour=int(hh) % 24, minute=int(mm or 0))
            return _ms(at - dt.timedelta(hours=1)), _ms(at + dt.timedelta(hours=1)), "그 시각 앞뒤 1시간"
        clock = _clock(text, d, t_end)
        if clock:
            return clock
        return _ms(d), _ms(d + dt.timedelta(days=1)), "그날 하루"

    # "어제 14:00~15:00": a clock written with a colon is the same clock time. Without this the
    # range was not read and the whole of yesterday was searched (developer A, 2026-10-19). Dates
    # with a time ("10-14 02:00") were taken above.
    # Not after a letter, a dot or a dash: "10.0.0.1:22" and "vm-01:23" are an address and a name (QA M3).
    text = re.sub(r"(?<![A-Za-z0-9_.:\-])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])",
                  lambda m: f"{int(m.group(1))}시 {int(m.group(2))}분", text)
    # "9~18시": the first hour has its "시" at the end of the range. It was the default 24 hours, and "어제 9~18시" an hour around 18:00.
    text = re.sub(r"(?<![\w:./-])(\d{1,2})(?=\s*[~∼〜-]\s*\d{1,2}\s*시(?!간|작|스))", r"\1시", text)
    # "어젯밤 2시", "오늘 새벽 3시", "어제 오후 6시": that hour, one hour either side.
    if any(w in text for w in ("어제", "어젯밤", "지난밤", "오늘", "새벽")) or _DAY_BEFORE.search(text):
        clock = _clock(text, today, t_end)
        if clock:
            return clock
    # A clock range with no day word ("오후 2시부터 4시 esx08") went to the default 24 hours;
    # a single bare "2시" stays unread (it is too often part of a name or a count).
    if len(_HOUR.findall(text)) >= 2:
        clock = _clock(text, today, t_end)
        if clock and clock[2] == "그 시간대":
            return clock

    # Durations: "지난 6시간", "1시간 30분", "2일 3시간", "최근 3개월". A date
    # that did not exist ("2월 30일") is not "the last 30 days".
    text = re.sub(r"\d{1,2}\s*월\s*\d{1,2}\s*일", " ", text)
    if not re.search(rf"어제|오늘|그제|그저께|{_LAST_WEEK}|{_THIS_WEEK}", text):
        text = _COUNTED.sub(lambda m: f"{m.group(1) or ''} {_COUNTED_DAYS[m.group(2) or m.group(3)]}일", text)
    total, said = 0, []
    for unit, size in _UNITS:
        for m in re.finditer(_NUM + rf"({unit})(?![a-z])", text):
            if re.match(r"\s*(이상|넘|이내)", text[m.end():]):
                continue
            total += int(m.group(1)) * size
            said.append(m.group(0).strip())
    if total:
        return end - total, end, "지난 " + " ".join(said)
    if "어젯밤" in text or "지난밤" in text or "last night" in text:
        start = today - dt.timedelta(hours=6)            # 18:00 yesterday
        return _ms(start), _ms(today + dt.timedelta(hours=9)), "어젯밤(전날 18:00 ~ 오늘 09:00)"
    if _since(_SINCE_YESTERDAY, text):
        return _ms(today - dt.timedelta(days=1)), end, "어제 0시부터"
    days = _whole_days(text, today, end)
    if days:
        return days
    if "어제" in text or re.search(r"\byesterday\b", text):
        return _ms(today - dt.timedelta(days=1)), _ms(today), "어제 하루"
    if "오늘" in text or re.search(r"\btoday\b", text):
        return _ms(today), end, "오늘 0시부터"
    week = _week(text, today, end)
    if week:
        return week
    if "지난주" in text or "일주일" in text or re.search(r"\blast week\b", text) or _PAST_WEEK.search(text):
        return end - 7 * DAY, end, "지난 7일"
    if any(w in text for w in ("방금", "지금", "현재", "최근")) or re.search(r"\b(recent|now)\b", text):
        return end - 3600 * 1000, end, "지난 1시간"
    return end - default_hours * 3600 * 1000, end, f"기본 {default_hours}시간(default)"
