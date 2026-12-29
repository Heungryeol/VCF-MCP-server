"""A stretch of days whose end is said by a week or a weekday: "지난주부터 어제까지", "지난주 월요일부터 금요일까지", "이번 주 화요일까지",
"월요일부터 수요일까지" -- and "지난주 월요일부터", up to now.

The readers beside this one take the first word they know: Operations read Monday alone of Monday to Friday, Logs the last
seven days, vCenter the whole of last week (2026-12-23).

One file in three products (product_mcp, logs_mcp, vcenter_mcp) and the gateway (brcm_mcp): a product server imports no other product,
so the copies are the same bytes, held so by gateway/tests/test_period_agree.py. Change all four.
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import NamedTuple, Optional, Tuple

_LAST = r"(?:(?<!지)지난|(?<!저)저번)\s*주(?![일말])"
_THIS = r"(?:이번\s*주(?!말)|금주)"
_WEEK = rf"(?:{_LAST}|{_THIS})"
_DAY = r"[월화수목금토일]요일"
_REL = r"어제|(?<!엊)그제|그저께|오늘|지금|현재"
_END = rf"(?:(?P<w2>{_WEEK})\s*(?P<d2>{_DAY})?|(?P<d3>{_DAY})|(?P<rel>{_REL}))"
_FROM_TO = re.compile(rf"(?P<w1>{_WEEK})\s*(?P<d1>{_DAY})?\s*(?:(?:부터|에서)(?P<mid>.*?)\s{{0,3}}{_END}\s*까지|~\s*{_END.replace('?P<', '?P<t')}(?:\s*까지)?)")
_UP_TO = re.compile(rf"(?P<w1>{_WEEK})\s*(?:(?P<d3>{_DAY})|(?P<rel>{_REL}))\s*까지")
_OPEN = re.compile(rf"(?P<w1>{_WEEK})\s*(?P<d1>{_DAY})\s*(?:부터|이후|이래)")
_BARE = re.compile(rf"(?P<d1>{_DAY})\s*(?:(?:부터|에서)(?P<mid>.*?)\s{{0,3}}(?P<d3>{_DAY})\s*까지|~\s*(?P<td3>{_DAY})(?:\s*까지)?)")
# An end that is a clock or a date, or a clock at the start: not read here, and the week alone would be another period.
_CLOCK_OR_DATE = r"(?:\d\s*(?:시|분|월|일)|\d[/:-]\d|요일|오전|오후|아침|저녁|새벽|밤|정오|자정)"
_OTHER_END = re.compile(rf"{_WEEK}\s*(?:{_DAY})?\s*(?:(?:오전|오후|새벽|밤)?\s*\d{{1,2}}\s*시(?:\s*\d{{1,2}}\s*분)?|정오|자정)?\s*(?:부터|에서|~)"
                        rf"(?:(?!까지).){{0,40}}?{_CLOCK_OR_DATE}\s*(?:\d{{1,2}}\s*분\s*)?까지")
_AGAINST = re.compile(r"비교|대비|보다|(?<![a-z])(?:vs|versus)(?![a-z])")
# Weekdays with no week are days of the week, not one stretch, beside these ("지난 30일 월요일부터 금요일까지 업무 시간").
_ANOTHER_PERIOD = re.compile(r"(?:지난|최근|past|last)\s*\d|\d\s*(?:월|일|주|개월|년)(?!\s*요일)|\d[/-]\d|매주|매일|날마다|마다|주간|평일|주말")
# "이번 주 금요일까지 보고할 오늘 에러 로그": the week is when the report is due, the period is the other one said.
_PERIOD_TOO = re.compile(rf"{_WEEK}|어제|오늘|그제|그저께|금일|어젯밤|(?:지난|최근|과거)\s*(?:\d|한|이틀|사흘|나흘|열흘|일주일|\S*\s*(?:달|밤))|(?:이번|저번)\s*달"
                         r"|\d\s*(?:분|시간|일|주|개월)\s*(?:전|간|동안)|\d\s*월\s*\d|(?<![a-z])(?:today|yesterday|(?:last|past)\s+\w+)(?![a-z])", re.I)
# A length under a week cannot hold days of the week that repeat, as "지난 30일" can: it is another period, not their frame.
_SHORT = r"(?:지난|최근|과거)\s*(?:\d{1,2}\s*시간|(?<!\d)[1-6]\s*일)"
_DAY_TOO = re.compile(rf"어제|오늘|(?<!엊)그제|그저께|금일|{_SHORT}")
# "월요일부터 목요일 18시까지": its end is a clock, and the weekdays alone would be another period.
_BARE_CLOCK = re.compile(rf"{_DAY}\s*(?:부터|에서)\s*{_DAY}\s*(?:오전|오후|새벽|밤)?\s*\d{{1,2}}\s*시(?:\s*\d{{1,2}}\s*분)?\s*까지")
# A start said before "이번 주 화요일까지" ("사흘 전부터 …"): the week's Monday is not where it begins.
_BEGUN = re.compile(r"부터|이후|이래|(?:전|후|초|말|때|어제|오늘|그제|그저께|요일|\d\s*일)\s*(?:에서|[~∼〜])")
_TURNED_DOWN = re.compile(r"\s*(?:는|은|가|이|것은|거는|건)?\s*(?:말고|빼고|제외|아[니닌](?!면)|대신)")
_LENGTH = re.compile(r"\d\s*(?:분|시간|일|주)\s*(?:간|동안)|(?:하루|이틀|사흘|나흘)\s*(?:간|동안)|까지|~")
_ONE_DAY = _dt.timedelta(days=1)

Read = Tuple[str, Optional[Tuple[_dt.datetime, _dt.datetime]]]

# "3일 전 9시부터 어제 18시까지": so long ago, up to now or to a day. Read as one table, start x its time x end x its time: word by word
# each form not yet known lost its start with no word of it, and only the end's day was read (QA, 2026-12-23).
_AGO_WORDS = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "닷새": 5, "엿새": 6, "일주일": 7, "열흘": 10, "보름": 15}
_SOME = {"한": 1, "두": 2, "세": 3, "석": 3, "네": 4}
_UNIT_DAYS = {"일": 1, "주": 7, "주일": 7, "개월": 30, "달": 30}
_PART = r"새벽|아침|오전|정오|점심|오후|저녁|밤|자정"


def _time_of(k: str) -> str:
    return rf"(?:(?P<{k}p>{_PART})?\s*(?:(?P<{k}h>\d{{1,2}})\s*시(?!간)(?:\s*(?P<{k}m>\d{{1,2}})\s*분)?|(?P<{k}h2>\d{{1,2}}):(?P<{k}m2>\d{{2}}))|(?P<{k}q>{_PART}))?"


_SINCE_AGO = re.compile(rf"(?P<count>(?:(?<![\d.])(?P<n>\d{{1,3}})\s*(?P<u>일|주일|주|개월|달)|(?P<word>{'|'.join(_AGO_WORDS)})|(?<![가-힣])(?P<some>한|두|세|석|네)\s*(?P<su>주일|주|달))\s*전)"
                        rf"\s*{_time_of('a')}\s*(?:부터|이후|이래)(?:\s*(?:(?P<day>어제|그제|그저께|오늘|금일)\s*{_time_of('b')}|(?P<now>지금|현재))"
                        r"(?:\s*까지|(?=\s(?!\s*(?:오늘|금일|지금|현재))|$)))?")          # "3일 전부터 어제 알림", and not "3일 전부터 어제 오늘"


class Ago(NamedTuple):
    said: str                   # the whole of it
    count: str                  # "3일 전"
    days: int
    start: _dt.datetime
    end: _dt.datetime
    closed: bool                # an end is said, now or a day
    rolling: bool               # those days back from the hour it is now, not from a midnight
    unread: Tuple[str, ...]     # the times of day not read ("저녁" is no hour): the whole day is read at that side
    start_unread: bool          # one of them is the start's: no moment something began can be told from it
    rest: str                   # the sentence without it


def _hour(m: "re.Match[str]", k: str, end: bool = False) -> Tuple[Optional[_dt.timedelta], str]:
    """(the time of day from midnight or None, the word not read). A morning and an afternoon meet at noon, as "어제 오후" is read."""
    return _clock_of(m.group(k + "p") or m.group(k + "q") or "", m.group(k + "h") or m.group(k + "h2"), int(m.group(k + "m") or m.group(k + "m2") or 0), end)


def _clock_of(part: str, at: Optional[str], minute: int, end: bool) -> Tuple[Optional[_dt.timedelta], str]:
    if at is None:
        known = {"오전": (0, 12), "정오": (12, 12), "오후": (12, 24), "자정": (0, 24)}.get(part)
        return (_dt.timedelta(hours=known[end]), "") if known else (None, part)
    hour = int(at)
    if part in ("오후", "저녁", "점심", "낮") and hour < 11 or part in ("오후", "저녁") and hour == 11 or part == "밤" and 6 <= hour < 12:
        hour += 12
    elif part == "밤" and (hour < 6 or hour == 12):
        hour = 24 + hour % 12                                     # after that midnight
    elif part in ("오전", "새벽", "아침") and hour == 12:
        hour = 0
    return (_dt.timedelta(hours=hour, minutes=minute), "") if int(at) <= 24 and minute < 60 else (None, at + "시")


def since_ago(request: str, now: _dt.datetime) -> Optional[Ago]:
    """So long ago up to now ("3일 전부터", "… 오늘까지": the hour it is now, those days back) or to a day; from a midnight where the end is a
    day that is over or a time of day is said. None when no such stretch is said, another end or length follows, or it is empty."""
    text = (request or "").lower()
    m = _SINCE_AGO.search(text)
    if not m:
        return None
    day = m.group("day")
    closed = bool(day or m.group("now"))
    if not closed and (_LENGTH.search(text, m.end()) or _AGAINST.search(text)):
        return None
    days = _AGO_WORDS[m.group("word")] if m.group("word") else (
        int(m.group("n")) * _UNIT_DAYS[m.group("u")] if m.group("n") else _SOME[m.group("some")] * _UNIT_DAYS[m.group("su")])
    (first, a_word), (last, b_word) = _hour(m, "a"), _hour(m, "b", end=True)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    back = {"어제": 1, "그제": 2, "그저께": 2}.get(day or "", 0)
    rolling = not back and first is None and last is None and not a_word
    start = (now if rolling else today) - days * _ONE_DAY + (first or _dt.timedelta())
    if back:
        end = today - back * _ONE_DAY + (_ONE_DAY if last is None else last)
    else:
        end = min(now, today + last) if last is not None else now
    if days < 1 or not start < end <= now:
        return None
    return Ago(" ".join(m.group(0).split()), " ".join(m.group("count").split()), days, start, end, closed, rolling, tuple(dict.fromkeys(w for w in (a_word, b_word) if w)),
               bool(a_word), text[:m.start()] + " " + text[m.end():])


# Any start x its time x any end x its time: a weekday with no week, a date, a month, so long ago, a day word. The forms above and the
# products' own readers know some of the pairs; of the others they read one side alone, or added the two ("5일 전부터 3일 전까지" was eight days).
_LONG = rf"(?:\d{{1,3}}\s*(?:분|시간|일|주일|주|개월|달)|{'|'.join(_AGO_WORDS)}|(?<![가-힣])(?:한|두|세|석|네)\s*(?:시간|주일|주|달))"


def _point_of(k: str) -> str:
    return (rf"(?:(?P<{k}ago>(?<![\d.]){_LONG})\s*전|(?P<{k}date>(?<![\w.:/-])\d{{4}}-\d{{1,2}}-\d{{1,2}}|(?<![\d.])(?:\d{{4}}\s*년\s*)?\d{{1,2}}\s*월\s*\d{{1,2}}\s*일)"
            rf"|(?P<{k}month>(?:지난|저번|이번)\s*달(?:\s*\d{{1,2}}\s*일)?|(?<![\d.])\d{{1,2}}\s*월(?!\s*\d))|(?P<{k}wd>{_DAY})|(?P<{k}rel>{_REL}|금일))\s*{_time_of(k)}")


_POINTS = re.compile(rf"{_point_of('a')}\s*(?:(?:부터|에서|이후|이래)(?:\s*{_point_of('b')}(?:\s*까지|(?=\s(?!\s*{_REL})|$)))?|[~∼〜]\s*{_point_of('c')}(?:\s*까지)?)")
# After a start with no end: a length or an end not read here ("12월 1일부터 1주일", "월요일부터 18시까지").
_MORE_SAID = re.compile(rf"(?<![a-z0-9_.-]){_LONG}(?!\s*(?:간격|단위|마다))|까지|~|동안|사이|안에|이내|(?<![a-z])(?:to|until|till)(?![a-z])")
# Of another year or of a week not named here ("지지난주 월요일부터").
_ELSEWHERE = re.compile(r"(?:작년|지난해|재작년|내년|\d\s*년|주)\s*$")


class Points(NamedTuple):
    said: str
    span: Optional[Tuple[_dt.datetime, _dt.datetime]]           # None when the end said is not after the start
    unread: Tuple[str, ...]
    start_unread: bool
    rest: str
    cut: bool = False                                           # its end is still to come: read up to now


def _length_of(said: str) -> _dt.timedelta:
    if said in _AGO_WORDS:
        return _AGO_WORDS[said] * _ONE_DAY
    n, unit = re.match(r"(\d+|[한두세석네])\s*(\S+)", said).groups()
    count = int(n) if n.isdigit() else _SOME[n]
    return _dt.timedelta(**{{"분": "minutes", "시간": "hours"}[unit]: count}) if unit in ("분", "시간") else count * _UNIT_DAYS[unit] * _ONE_DAY


def _unit_said(g: "dict[str, Optional[str]]", k: str, now: _dt.datetime) -> Optional[Tuple[_dt.datetime, _dt.datetime]]:
    """The day, month or moment a point names, as (its start, its end). A weekday is the nearest one begun, as `until` reads it."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    ago, date, month, wd = (g[k + w] for w in ("ago", "date", "month", "wd"))
    if ago:
        back = _length_of(ago)
        return (now - back, now - back) if re.search(r"분|시간", ago) else (today - back, today - back + _ONE_DAY)
    if wd:
        day = today - (today.weekday() - "월화수목금토일".index(wd[0])) % 7 * _ONE_DAY
        return day, day + _ONE_DAY
    if not date and not month:
        day = today - {"어제": 1, "그제": 2, "그저께": 2}.get(g[k + "rel"] or "", 0) * _ONE_DAY
        return (day, day + _ONE_DAY) if day < today else (today, now)
    numbers = [int(n) for n in re.findall(r"\d+", date or month or "")]
    year = numbers.pop(0) if date and len(numbers) == 3 else None
    try:
        if month and re.search("달", month):
            first = today.replace(day=1) if month.startswith("이번") else (today.replace(day=1) - _ONE_DAY).replace(day=1)
            numbers.insert(0, first.month)
            year = first.year
        day = today.replace(year=year or today.year, month=numbers[0], day=numbers[1] if len(numbers) > 1 else 1)
        if day > today and not year:
            day = day.replace(year=day.year - 1)                  # "12월 20일" on the 2nd of January
        return day, day + _ONE_DAY if len(numbers) > 1 else (day + 32 * _ONE_DAY).replace(day=1)
    except (ValueError, OverflowError):                             # "2월 30일", and the last day of the year 9999
        return None


def points(request: str, now: _dt.datetime) -> Optional[Points]:
    """The stretch from one point to another, or to now where only the start is said. None when none is said, another period is said beside
    it, or the pair is one of those `since_ago` or the products read."""
    low = (request or "").lower()
    said = _beside_the_products(low, now)
    if said:
        return said
    m = _POINTS.search(low)
    if not m:
        return None
    g = m.groupdict()
    b = "c" if any(g["c" + w] for w in ("ago", "date", "month", "wd", "rel")) else "b" if any(g["b" + w] for w in ("ago", "date", "month", "wd", "rel")) else ""
    rest = low[:m.start()] + " " + low[m.end():]
    days_ago = bool(g["aago"]) and not re.search(r"분|시간", g["aago"])
    if (_AGAINST.search(low) or _ELSEWHERE.search(low[:m.start()]) or _PERIOD_TOO.search(rest) or _ANOTHER_PERIOD.search(rest) or re.search(_WEEK, rest)
            or not b and (_MORE_SAID.search(low, m.end()) or g["aago"] or g["arel"])
            or b and (days_ago and g[b + "rel"] or g["arel"] and g[b + "rel"] or g["awd"] and g[b + "wd"] or g["adate"] and g[b + "date"])):
        return None
    first, last = _unit_said(g, "a", now), _unit_said(g, b, now) if b else (now, now)
    if first is None or last is None:
        return None
    (a_time, a_word), (b_time, b_word) = _hour(m, "a"), _hour(m, b, end=True) if b else (None, "")
    start = first[0] if a_time is None else first[0] + a_time
    if days_ago and a_time is None and not a_word and last[0] == last[1]:
        start = now - _length_of(g["aago"])                       # both ends are moments: "5일 전부터 2시간 전까지"
    until_said = last[1] if b_time is None else last[0] + b_time
    end = min(until_said, now)
    if g["awd"] and (b and start >= end or re.search(r"(?:지난|저번)\s*$", low[:m.start()]) and first[1] > now):
        start -= 7 * _ONE_DAY                                       # "월요일부터 어제까지", "지난 월요일부터" on a Monday
    if not b and (start >= now or g["adate"] and start.year < now.year and not re.search(r"\d{4}", g["adate"])):
        return None                                                # moved to last year or to come: the products read that day alone (R813c-1)
    return Points(" ".join(m.group(0).split()), (start, end) if start < end else None,
                  tuple(dict.fromkeys(w for w in (a_word, b_word) if w)), bool(a_word), rest,
                  b_time is not None and until_said > now)


# Day x its time to day x its time, of the pairs `points` leaves to the products: "월요일 9시부터 수요일 18시까지", "12/20 9시~12/22 18시", "지난주
# 금요일 18시부터 월요일 9시까지". They read one side: Operations all of Monday, Logs 9 to 18 of today, with no word of it (2026-12-24).
_CP = rf"{_PART}|낮"


def _day_said(k: str) -> str:
    bare = rf"|(?<![\d.])(?P<{k}d5>\d{{1,2}})\s?일(?!\s?(?:전|간|동안|후|뒤|째|이내|치|요일))" if k == "b" else ""          # "12월 20일 9시부터 22일 18시까지"
    return (rf"(?:(?P<{k}w>{_WEEK})(?:의|\s)*(?P<{k}wd1>{_DAY})?|(?:(?P<{k}past>지난|저번)\s?)?(?P<{k}wd>{_DAY})"
            rf"|(?:(?P<{k}ly>작년|지난해|올해|금년)\s?|(?P<{k}y1>\d{{4}})\s?년\s?)?(?<![\d.])(?P<{k}mo1>\d{{1,2}})\s?월\s?(?P<{k}d1>\d{{1,2}})\s?일"
            rf"|(?<![\w.:/-])(?P<{k}y2>\d{{4}})[-./](?P<{k}mo2>\d{{1,2}})[-./](?P<{k}d2>\d{{1,2}})(?![\d:/])"
            rf"|(?<![\w.:/-])(?P<{k}mo3>\d{{1,2}})[-/](?P<{k}d3>\d{{1,2}})(?![\d:./-])"
            rf"|(?P<{k}mo4>지난|저번|이번)\s?달\s?(?P<{k}d4>\d{{1,2}})\s?일|(?P<{k}rel>{_REL}|금일){bare})(?:\s?\([월화수목금토일](?:요일)?\))?")


def _time_said(k: str) -> str:
    return (rf"(?:(?P<{k}p>{_CP})?\s?(?:(?P<{k}h>\d{{1,2}})\s?시(?!간)(?:\s?(?:(?P<{k}m>\d{{1,2}})\s?분|(?P<{k}half>반)))?|(?P<{k}h2>\d{{1,2}}):(?P<{k}m2>\d{{2}})(?::\d{{2}})?)"
            rf"(?:\s?(?:쯤|경|정각))?|(?P<{k}q>{_CP}))")


_CLOCKED = re.compile(rf"{_day_said('a')}(?:에|의|t|\s)?\s?{_time_said('a')}?\s?(?:(?P<by>부터|에서)|[~∼〜–]|(?<=\s)-(?=\s)|(?<=요일)-(?=[월화수목금토일]요일))\s?{_day_said('b')}(?:에|의|t|\s)?\s?{_time_said('b')}?"
                      r"(?P<closed>\s?까지)?", re.I)
_CLOCK_OPEN = re.compile(rf"(?P<aw>{_WEEK})(?:의|\s)*(?P<awd1>{_DAY})\s?{_time_said('a')}\s?(?:부터|이후|이래)", re.I)
_CLOCK_UP_TO = re.compile(rf"(?P<aw>{_WEEK})(?:의|\s)*(?P<awd1>{_DAY})\s?{_time_said('b')}\s?까지", re.I)
# The same with words between that are not read ("월요일 출근 후 9시부터 다음 주 수요일 18시까지"): said not to be read, and no other period for it.
_ANY_DAY = rf"(?:{_WEEK}|{_DAY}|\d{{1,2}}\s?월\s?\d{{1,2}}\s?일|(?<![\w.:/-])(?:\d{{4}}-)?\d{{1,2}}[-/]\d{{1,2}}(?![\d:./-]))"
_ANY_TIME = rf"(?:\d\s?시(?!간)|\d:\d\d|\d\s?[ap]m(?![a-z])|{_CP})"
_CLOCK_LOOSE = re.compile(rf"{_ANY_DAY}(?P<x>[^,.?!~]{{0,15}}?)\s?(?:부터|에서|[~∼〜])(?P<y>[^,.?!~]{{0,10}}?){_ANY_DAY}(?P<z>[^,.?!]{{0,15}}?)까지", re.I)
_NOT_THIS_ONE = re.compile(rf"(?:{_ELSEWHERE.pattern}|(?:주|년|달|개월)\s?전\s?$|분기\s?$)")
_EVERY_DAY = r"매일|날마다|매주"
_SPACED = re.compile(r"\d+\s?(?:분|시간|일)\s?(?:간격|단위|마다)")
_ONE_MORE = re.compile(rf"{_DAY}|(?:지난|최근|과거)\s?\d+\s?(?:분|시간|일|주|개월|달)|지지난|지난\s?(?:달|분기)|{_EVERY_DAY}")


def _other_period(rest: str) -> bool:
    rest = _SPACED.sub(" ", rest)
    return bool(_PERIOD_TOO.search(rest) or _ONE_MORE.search(rest))


def _date_said(g: "dict[str, Optional[str]]", k: str, now: _dt.datetime, after: Optional[_dt.datetime]) -> Optional[_dt.datetime]:
    """The midnight of the date said; with no year the last one that has come, and an end the first one from its start on."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    day = int(next(d for d in (g.get(k + "d" + i) for i in "12345") if d))
    year = g[k + "y1"] or g[k + "y2"]
    try:
        if g[k + "mo4"]:
            first = today.replace(day=1)
            return (first if g[k + "mo4"] == "이번" else (first - _ONE_DAY).replace(day=1)).replace(day=day)
        month = next((g[k + "mo" + i] for i in "123" if g[k + "mo" + i]), None)
        if month is None:                                             # "22일": of the start's month, or the next
            if after is None:
                return None
            first = after.replace(day=1)
            return (first if day >= after.day else (first + 32 * _ONE_DAY).replace(day=1)).replace(day=day)
        if year or g[k + "ly"]:
            return today.replace(year=int(year) if year else today.year - (g[k + "ly"] in ("작년", "지난해")), month=int(month), day=day)
        if after is not None:
            found = after.replace(month=int(month), day=day)
            return found.replace(year=found.year + 1) if found < after and found.month < after.month else found
        found = today.replace(month=int(month), day=day)
        return found.replace(year=found.year - 1) if found > today else found
    except ValueError:                                                # "2월 30일"
        return None


def clocked(request: str, now: _dt.datetime) -> Optional[Points]:
    """A stretch from a day to another where an hour is said: its hours, never past now. `span` is None when it cannot be told -- an hour said by
    "저녁", a week not named here, an end before its start, weekdays whose end is to come ("금요일 18시까지" on a Thursday: this week's or
    the last?), another period beside it -- and the caller says so. None when none is said, or `points` or a product reads it whole."""
    low, said, words = _written_out(" ".join((request or "").lower().split()))
    low, zone = _zone_said(low)                                       # "… 9시부터 18시까지 UTC": that calendar and those hours, not KST's
    try:
        found = _clocked(low, now.astimezone(_dt.timezone(_dt.timedelta(minutes=zone[1]))) if zone else now)
    except (OverflowError, ValueError):                               # "9999년 12월 31일 9시부터 24시까지": no calendar holds its end
        shape = _CLOCKED.search(low) or _ONE_DAY_HOURS.search(low)
        found = Points(shape.group(0).strip() if shape else low, None, (), False, "")
    if found is None:
        return None
    if zone and found.span:
        found = found._replace(span=(found.span[0].astimezone(now.tzinfo), found.span[1].astimezone(now.tzinfo)))
    return found._replace(said=(found.said.replace(words, said) if said else found.said) + (f" {zone[0]}" if zone else ""))


_ZONE = re.compile(r"\s?\(?(?<![a-z0-9_.-])(?:kst|(?:utc|gmt)(?:\s?(?P<sign>[+-])\s?(?P<h>\d{1,2})(?::?(?P<m>\d{2}))?(?!\d|\s?시))?)(?![a-z0-9_])\)?", re.I)


def _zone_said(low: str) -> Tuple[str, Optional[Tuple[str, int]]]:
    """The sentence without its zone, and the zone as (its words, minutes east of UTC); None for KST and where none is said."""
    marks = list(_ZONE.finditer(low))
    if not marks:
        return low, None
    first = marks[0]
    # "09:00 UTC-18:00 UTC" is a range and no offset.
    offset = first.group("sign") and len(marks) == 1 and int(first.group("h")) <= 14
    if not offset:
        plain = " ".join(re.sub(r"\s?\(?(?<![a-z0-9_.-])(?:kst|utc|gmt)(?![a-z0-9_])\)?", " ", low).split())
        return plain, None if "kst" in first.group(0) else ("UTC", 0)
    minutes = (int(first.group("h")) * 60 + int(first.group("m") or 0)) * (1 if first.group("sign") == "+" else -1)
    said = f"UTC{first.group('sign')}{int(first.group('h'))}" + (f":{first.group('m')}" if int(first.group("m") or 0) else "")
    return " ".join(_ZONE.sub(" ", low).split()), None if minutes == 540 else (said, minutes)


def _clocked(low: str, now: _dt.datetime) -> Optional[Points]:
    shape = next((m for m in _CLOCKED.finditer(low) if any(m.group(k) for k in ("ah", "ah2", "aq", "bh", "bh2", "bq"))
                  and (m.group("closed") or not m.group("by") or m.group("bh") or m.group("bh2"))), None)
    if shape is None:
        return _one_day(low, now) or _one_end(low, now) or _loose(low)
    g = shape.groupdict()
    forms = (("week", ("w",)), ("wd", ("wd",)), ("rel", ("rel",)), ("date", ("mo1", "mo2", "mo3", "mo4", "d5")))
    kinds = [next(form for form, keys in forms if any(g.get(k + x) for x in keys)) for k in "ab"]
    if g["bd5"] and kinds[0] != "date" or "week" not in kinds and kinds[0] != kinds[1] and not (g["amo3"] or g["bmo3"]):
        return None                                                    # of two kinds, "월요일 9시부터 어제 18시까지": `points` reads them
    (a_time, a_word), (b_time, b_word) = (_said_at(g, k) for k in "ab")
    words = tuple(dict.fromkeys(w for w in (a_word, b_word) if w))
    over = g["brel"] in ("어제", "그제", "그저께") and a_time is not None              # "그제 9시부터 어제까지": Logs read it from yesterday's nine
    if kinds == ["rel", "rel"] and (b_time is None and not b_word and not over or a_time is None and not a_word and (b_word or not (g["bh"] or g["bh2"]))):
        return None                                                    # "어제 9시부터 오늘까지": the products' own
    rest = low[:shape.start()] + " , " + low[shape.end():]

    before = low[:shape.start()] if _NOT_THIS_ONE.search(low[:shape.start()]) else ""            # "다음 주 ", "2주 전 "

    def told(span: Optional[Tuple[_dt.datetime, _dt.datetime]], cut: bool = False) -> Points:
        return Points(" ".join((before.split()[-2:] if before else []) + [shape.group(0).strip()]), span, words, bool(a_word), rest, cut)
    on = _HOURS_ON.match(low, shape.end())                             # "월요일~수요일 9시~18시": the end's hour begins hours of each day
    if on and not g["closed"]:
        return told(None)._replace(said=low[shape.start():on.end()].strip())
    if words or before or _other_period(rest) or _HOURS_BESIDE.search(rest):
        return told(None)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    monday = today - today.weekday() * _ONE_DAY
    a_at, b_at = a_time or _dt.timedelta(), _ONE_DAY if b_time is None else b_time

    def index(name: Optional[str]) -> int:
        return "월화수목금토일".index((name or " ")[0])

    def fixed(k: str, after: Optional[_dt.datetime]) -> Optional[_dt.datetime]:
        """The midnight of a day that needs no other to be told, or None."""
        if g[k + "w"]:
            week = monday - (7 if re.match(_LAST, g[k + "w"] or "") else 0) * _ONE_DAY
            if g[k + "wd1"]:
                return week + index(g[k + "wd1"]) * _ONE_DAY
            return None if g[k + "h"] or g[k + "h2"] or g[k + "q"] else week + (6 if k == "b" else 0) * _ONE_DAY
        if g[k + "rel"]:
            return today - {"어제": 1, "그제": 2, "그저께": 2}.get(g[k + "rel"] or "", 0) * _ONE_DAY
        return None if g[k + "wd"] else _date_said(g, k, now, after)
    first, last = fixed("a", None), None
    if first is None and not g["awd"] or g["aw"] and not g["awd1"] and g["bwd"]:
        return told(None)                                              # "지난주부터 수요일 18시까지": of which week?
    if g["awd"] and g["bwd"]:                                          # neither names its week: the nearest stretch begun, over or ending today
        first = today - (today.weekday() - index(g["awd"])) % 7 * _ONE_DAY
        if first + a_at >= now or g["apast"] and first == today:
            first -= 7 * _ONE_DAY
        last = first + (index(g["bwd"]) - index(g["awd"])) % 7 * _ONE_DAY
        if last > today or first == last and (a_time is None or b_time is None):
            return told(None)
    elif g["awd"]:
        last = fixed("b", None)
        if last is not None:
            first = last - (last.weekday() - index(g["awd"])) % 7 * _ONE_DAY
            if first + a_at >= last + b_at:
                first -= 7 * _ONE_DAY
    elif first is not None:
        last = first + (index(g["bwd"]) - first.weekday()) % 7 * _ONE_DAY if g["bwd"] else fixed("b", first)
    if first is None or last is None:
        return told(None)
    start, end = first + a_at, now if g["brel"] in ("지금", "현재") else last + b_at
    return told((start, min(end, now)) if start < min(end, now) else None, end > now)


def _beside_the_products(low: str, now: _dt.datetime) -> Optional[Points]:
    """`clocked`, less day words with their hours, which Operations and Logs read ("어제 22시부터 오늘 6시까지", "어제 9시~18시"): of those only an hour
    of two days that is no hour ("어제 저녁부터 오늘 아침까지") is told here, minutes, which Operations drops, and 낮 and 밤, which
    they read as other hours ("어제 낮 2시부터 4시까지" was 2 to 4 in Logs and all day in Operations)."""
    said = clocked(low, now)
    if said is None or re.search(rf"{_DAY}|{_WEEK}|[월달/-]|(?<!오)전|[a-zA-Z]|\d일|[월화수목금토일]\s?(?:\d|부터)", said.said):
        return said
    if said.span is None and re.search(rf"(?:{_REL}|금일)\s?(?:과|와|이랑|랑|하고|및|[,·])\s?(?:{_REL}|금일)", said.said):
        return said                                                    # "어제와 오늘 9시부터 18시까지": the hours are of both days
    if len(re.findall(rf"{_REL}|금일", said.said)) < 2 and said.span is None:
        return None
    # "어제 밤 12시부터 오늘 새벽 1시까지" was noon in Operations and Logs, and "어제부터 오늘 9시까지" yesterday up to nine in Logs.
    if said.span and re.search(rf"밤\s?(?:12|[1-5])\s?시|(?:부터|에서|[~∼〜])\s?(?:어제|그제|그저께)(?:\s?까지)?$|(?:{_REL})\s?(?:부터|에서|[~∼〜])\s?(?:{_REL}|금일)", said.said):
        return said
    over_midnight = said.span and said.span[0].date() < said.span[1].date() and len(re.findall(rf"{_REL}|금일", said.said)) < 2
    by_day_or_night = said.span and re.search(r"낮|(?:밤|저녁|정오|자정)\s?(?:\d|부터|까지|[~-]|$)", said.said) and len(re.findall(rf"{_REL}|금일", said.said)) < 2
    return said if said.unread or over_midnight or by_day_or_night or re.search(r":(?!00)\d|\d\s?분|시\s?반", said.said) else None


def _said_at(g: "dict[str, Optional[str]]", k: str) -> Tuple[Optional[_dt.timedelta], str]:
    at = g[k + "h"] or g[k + "h2"]
    part = g[k + "p"] or g[k + "q"] or ""
    return _clock_of(part, at, 30 if g[k + "half"] else int(g[k + "m"] or g[k + "m2"] or 0), k == "b") if at or part else (None, "")


def _one_end(low: str, now: _dt.datetime) -> Optional[Points]:
    """"지난주 금요일 18시부터", up to now, and "이번 주 수요일 18시까지", from that week's Monday: that one day was read."""
    m, k = _CLOCK_OPEN.search(low), "a"
    if m is None or _MORE_SAID.search(low, m.end()):
        m, k = _CLOCK_UP_TO.search(low), "b"
        if m is None or _BEGUN.search(low[:m.start()]):
            return None
    g = m.groupdict()
    at, word = _said_at(g, k)
    rest = low[:m.start()] + " , " + low[m.end():]
    today = now.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    week = today - (today.weekday() + (7 if re.match(_LAST, g["aw"]) else 0)) * _ONE_DAY
    span, end = None, now
    if not _other_period(rest):                                       # "저녁부터": the whole of that day, and said, as `points` reads "월요일 저녁부터"
        there = week + "월화수목금토일".index(g["awd1"][0]) * _ONE_DAY + (at if at is not None else (0 if k == "a" else 1) * _ONE_DAY)
        start, end = (there, now) if k == "a" else (week, there)
        span = (start, min(end, now)) if start < min(end, now) else None
    return Points(m.group(0).strip(), span, (word,) if word else (), bool(word) and k == "a", rest, end > now)


def _loose(low: str) -> Optional[Points]:
    m = _CLOCK_LOOSE.search(low)
    if m is None or not re.search(_ANY_TIME, " ".join((m.group("x"), m.group("y"), m.group("z")))):
        return None
    return Points(m.group(0).strip(), None, (), False, low[:m.start()] + " , " + low[m.end():])


# "월요일부터 수요일까지 매일 9시~18시": those hours of each day, and no one stretch. A product that cannot keep to them says so.
_DAY_ONLY = rf"(?:{_WEEK}\s?(?:{_DAY})?|{_DAY}|(?:\d{{4}}\s?년\s?)?\d{{1,2}}\s?월\s?\d{{1,2}}\s?일|(?<![\w.:/-])(?:\d{{4}}[-/])?\d{{1,2}}[-/]\d{{1,2}}(?![\d:./-]))"
_DAYS_ONLY = rf"{_DAY_ONLY}\s?(?:부터|에서|[~∼〜]|(?<=요일)-(?=[월화수목금토일]))\s?(?:{_DAY_ONLY}|\d{{1,2}}\s?일)(?:\s?까지)?"
_AN_HOUR_SAID = rf"(?:{_CP})?\s?(?:\d{{1,2}}\s?시(?!간)(?:\s?\d{{1,2}}\s?분|\s?반)?|\d{{1,2}}:\d{{2}})"
_HOURS_SAID = rf"(?:{_AN_HOUR_SAID}|(?<![\d:.-])\d{{1,2}}(?=\s?[~-]))\s?(?:부터|에서|[~∼〜-])\s?{_AN_HOUR_SAID}(?:\s?까지)?"
_HOURS_BESIDE = re.compile(_HOURS_SAID)                        # "월요일 9시부터 수요일 18시까지 9시~10시": which hours?
_DAILY = re.compile(rf"{_DAYS_ONLY}\s?(?:(?:{_EVERY_DAY})[^,.?!]{{0,12}}?)?{_HOURS_SAID}|(?:{_EVERY_DAY})\s?{_HOURS_SAID}[^,.?!]{{0,12}}?{_DAYS_ONLY}")
# "지난주 매일 9시부터 18시까지", "지난 7일 9시~18시", "지난주 업무시간 9시~18시": the days are a week, a month or a length.
_DAILY_OF = re.compile(rf"(?:(?:지난|최근|과거)\s?(?:\d{{1,3}}\s?(?:일|주일?|개월|달)|{'|'.join(_AGO_WORDS)})\s?(?:간|동안|중|의)?|{_WEEK}|일주일|(?:지난|저번|이번)\s?달)"
                       rf"\s?(?:(?:{_EVERY_DAY}|평일|주말|(?:업무|근무)\s?시간)(?:에|에만|만)?\s?)?{_HOURS_SAID}")


_HOURS_ON = re.compile(rf"\s?(?:부터|[~∼〜-])\s?{_AN_HOUR_SAID}(?:\s?까지)?")
# The hours of one day: "월요일 9시부터 18시까지". Operations read all of that Monday, Logs 9 to 18 of today, with no word of it (2026-12-24).
_NEXT_TIME = r"(?:시|:\d\d)"
_ONE_DAY_HOURS = re.compile(rf"(?:{_day_said('a')}|(?P<ago>(?<![\d.])\d{{1,3}}\s?일|{'|'.join(_AGO_WORDS)})\s?전|(?<![\d.월달])(?P<bare>\d{{1,2}}일))(?:에|의|\s)?\s?(?:{_time_said('a')}|(?P<ab>\d{{1,2}})(?=\s?[~-]\s?\d{{1,2}}\s?{_NEXT_TIME}))"
                            rf"\s?(?:(?P<by>부터|에서)|[~∼〜–-])\s?(?:(?P<day2>\d{{1,2}}일)\s?)?{_time_said('b')}(?P<closed>\s?(?:까지|사이))?", re.I)
# "월요일과 수요일 9시부터 18시까지": the hours are of both days.
_DAY_BEFORE_IT = re.compile(rf"(?:{_ANY_DAY}|어제|그제|그저께|오늘)\s?(?:과|와|이랑|랑|하고|및|또는|이나|[,·/])?\s?$", re.I)


def _one_day(low: str, now: _dt.datetime) -> Optional[Points]:
    """The hours of one day, into the next day where the second is the earlier ("월요일 22시부터 6시까지")."""
    m = _ONE_DAY_HOURS.search(low)
    if m is None:
        return None
    g = m.groupdict()
    rest = low[:m.start()] + " , " + low[m.end():]
    if g["bare"] and re.search(r"(?:월|달|주|지난|최근|과거|last|past)\s?$", low[:m.start()]):
        return None                                                    # "이번 달 20일 …" is a date, read above, and "지난 7일 9시부터 18시까지" a length
    (a_time, a_word), (b_time, b_word) = _said_at(dict(g, ah=g["ah"] or g["ab"]), "a"), _said_at(g, "b")
    listed = _DAY_BEFORE_IT.search(low[:m.start()])
    before = low[:m.start()].split()[-2:] if listed or _NOT_THIS_ONE.search(low[:m.start()]) else []
    words = tuple(dict.fromkeys(w for w in (a_word, b_word) if w))
    told = Points(" ".join(before + [m.group(0).strip()]), None, words, bool(a_word), rest)
    b_part = g["bp"] or g["bq"] or ""
    if (g["bare"] or g["day2"] or words or before or a_time is None or b_time is None or _other_period(rest) or _HOURS_BESIDE.search(rest)
            or g["aw"] and not g["awd1"] or g["bq"] and b_part not in ("정오", "자정")):
        return told                                                    # "20일 9시부터 …" with no month is asked for, not guessed
    today = now.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    if g["awd"]:
        day = today - (today.weekday() - "월화수목금토일".index(g["awd"][0])) % 7 * _ONE_DAY
        if day + a_time >= now or g["apast"] and day == today:
            day -= 7 * _ONE_DAY
    elif g["aw"]:
        day = today + ("월화수목금토일".index(g["awd1"][0]) - today.weekday() - (7 if re.match(_LAST, g["aw"]) else 0)) * _ONE_DAY
    elif g["arel"]:
        day = today - {"어제": 1, "그제": 2, "그저께": 2}.get(g["arel"], 0) * _ONE_DAY
    elif g["ago"]:                                                     # "3일 전 9시부터 18시까지"
        day = today - (_AGO_WORDS.get(g["ago"]) or int(re.sub(r"\D", "", g["ago"]))) * _ONE_DAY
    else:
        said = _date_said(g, "a", now, None)
        if said is None:
            return told
        day = said
    # With no 오전·오후 said the first time after the start it can mean, as Logs reads "9시부터 6시까지".
    half = _dt.timedelta(hours=12)
    twelve = not b_part and b_time < _dt.timedelta(hours=13)            # said on a clock of twelve: 6시 is 6 or 18, 12시 noon or midnight
    if twelve and not g["ap"] and a_time > half and b_time + half > a_time:
        return told                                                    # "18시부터 9시까지": 21시, or 9시 of the next day?
    ends = [b_time + shift for shift in ((_dt.timedelta(), half, _ONE_DAY) if twelve else (_dt.timedelta(), _ONE_DAY))]
    start, end = day + a_time, day + min(e for e in ends + [b_time + 2 * _ONE_DAY] if e > a_time)
    return told._replace(span=(start, min(end, now)), cut=end > now) if start < now else told


# "월 9시부터 수 18시까지" and "Monday 9am to Wednesday 6pm", written out as the forms above; the words said are kept for the answer.
# Two letters at least: "VM 수 9시부터 18시까지" is a count.
_LETTER = r"(?<![가-힣\d.])(?<!\d\s)[월화수목금토일](?:요일)?"
_AN_HOUR = r"(?:(?:오전|오후|새벽|아침|낮|저녁|밤)\s?)?(?:\d{1,2}\s?시(?!간)(?:\s?\d{1,2}\s?분|\s?반)?|\d{1,2}:\d{2})"
_LETTERS = re.compile(rf"{_LETTER}\s?(?:{_AN_HOUR}\s?(?:부터|에서|[~∼〜-])\s?[월화수목금토일](?:요일)?\s?{_AN_HOUR}(?:\s?까지)?"
                      rf"|(?:부터|[~∼〜-])\s?[월화수목금토일](?:요일)?(?:\s?까지)?\s?(?:매일\s?)?(?:{_AN_HOUR}|\d{{1,2}}(?=\s?[~-]))(?:\s?(?:부터|[~∼〜-])\s?{_AN_HOUR})?(?:\s?까지)?)")
_EN_DAYS = dict(zip(("mon", "tue", "wed", "thu", "fri", "sat", "sun"), "월화수목금토일"))
_EN_DAY = (r"(?:(?:(?P<{k}week>last|this|next)\s(?:week(?:'s)?\s)?)?(?:on\s)?(?P<{k}wd>mon|tue|wed|thu|fri|sat|sun)(?:s|nes|rs|ur)?(?:day)?"
           r"|(?P<{k}rel>yesterday|today)|(?P<{k}num>(?:\d{{4}}-)?\d{{1,2}}[-/]\d{{1,2}}))(?![a-z\d])")
_EN_TIME = r"(?:(?:at\s)?(?:(?P<{k}h>\d{{1,2}})(?::(?P<{k}m>\d{{2}}))?\s?(?P<{k}ap>[ap])\.?m\.?(?![a-z])|(?P<{k}h2>\d{{1,2}}):(?P<{k}m2>\d{{2}})(?![\d:])|(?P<{k}q>noon|midnight)(?![a-z])))"
_ENGLISH = re.compile(rf"(?<![a-z\d.-])(?:(?:from|between|since)\s)?(?:{_EN_DAY.format(k='l')}\s?(?:and|,)\s)?{_EN_DAY.format(k='a')}(?:\s{_EN_TIME.format(k='a')})?"
                      rf"\s?(?:to|until|till|through|and|[~–-])\s?(?:{_EN_DAY.format(k='b')}\s?)?(?:{_EN_TIME.format(k='b')})?", re.I)


def _in_korean(m: "re.Match[str]") -> str:
    g = m.groupdict()

    def day(k: str) -> str:
        if g[k + "wd"]:
            week = {"last": "지난주 " if "week" in m.group(0) else "지난 ", "this": "이번 주 ", "next": "다음 주 "}.get(g[k + "week"] or "", "")
            return f"{week}{_EN_DAYS[g[k + 'wd']]}요일"
        return {"yesterday": "어제", "today": "오늘"}.get(g[k + "rel"] or "", g[k + "num"] or "")

    def at(k: str) -> str:
        if g[k + "q"]:
            return " " + {"noon": "정오", "midnight": "자정"}[g[k + "q"]]
        hour = g[k + "h"] or g[k + "h2"]
        return "" if not hour else f" {({'a': '오전 ', 'p': '오후 '}[g[k + 'ap']] if g[k + 'ap'] else '')}{int(hour)}시 {int(g[k + 'm'] or g[k + 'm2'] or 0)}분"
    return (f"{day('l')}과 " if day("l") else "") + f"{day('a')}{at('a')}부터 {day('b')}{at('b')}까지".replace("부터  ", "부터 ")


def _written_out(low: str) -> Tuple[str, str, str]:
    """(the sentence with such a stretch written out, the words as they were said, the words written), ("", "") when it holds none."""
    m = _ENGLISH.search(low) if re.search(r"[a-z]{3}", low) else None
    if m and any(m.group(k) for k in ("ah", "ah2", "aq", "bh", "bh2", "bq")) and (m.group("aap") or m.group("bap") or m.group("awd") or m.group("arel")):
        said, words = m.group(0).strip(), _in_korean(m)
    else:
        m = _LETTERS.search(low)
        if m is None or "요일" in m.group(0) and not re.search(r"[월화수목금토일](?!요일|[가-힣])", m.group(0)):
            return low, "", ""
        said = m.group(0).strip()
        words = re.sub(r"(?<![가-힣\d])(?<!부터)([월화수목금토일])(?!요일|[가-힣])|(?<=부터)([월화수목금토일])(?!요일|[가-힣])|(?<![가-힣\d])([월화수목금토일])(?=부터|까지)",
                       lambda d: f"{d.group(1) or d.group(2) or d.group(3)}요일", said)
    return low[:m.start()] + words + low[m.start() + len(m.group(0).rstrip()):], said, words


# Days alone, with no hour: "12/20~12/22", "월요일부터 수요일까지", "어제부터 오늘까지". Not ports or VLANs.
_JUST_DAYS = re.compile(rf"(?:(?:작년|지난해)\s?)?(?:{_DAY_ONLY}|{_REL}|금일)\s?(?:부터|에서|[~∼〜]|(?<=\s)-(?=\s))\s?(?:{_DAY_ONLY}|{_REL}|금일|\d{{1,2}}\s?일(?!\s?(?:간|동안)))(?:\s?까지)?"
                        rf"|(?:작년|지난해)\s?\d{{1,2}}\s?월\s?\d{{1,2}}\s?일")
_FROM_AN_HOUR = re.compile(rf"(?:{_REL}|금일)\s?{_time_said('a')}\s?(?:부터|이후|이래)", re.I)
_NO_DAYS = re.compile(r"(?:vlan|포트|port|슬롯|slot|eth\w*|디스크|코어)\s?$", re.I)


def said_of(request: str, now: _dt.datetime) -> str:
    """The words of the stretch the sentence names, whole, for a caller that hands them on to a product to read; "" when it names none of
    these. A stretch that cannot be read is given too: the product asks back."""
    text = " ".join((request or "").split())
    asked = without_deadline(text, now)
    found = clocked(asked, now)
    said = daily(asked) or (found.said if found else "")
    if not said:                                                       # "어제 9시부터 지금까지", "어제 9시부터": Logs' own to read, and "어제 9시" is another period
        low = asked.lower()
        shape = next((m for m in _CLOCKED.finditer(low) if m.group("closed") or not m.group("by")), None) or _FROM_AN_HOUR.search(low)
        if shape and (shape.re is _CLOCKED or not _MORE_SAID.search(low, shape.end())) and not _NO_DAYS.search(low[:shape.start()]):
            said = shape.group(0).strip()
    if not said:
        days = _JUST_DAYS.search(asked)
        if days and not _NO_DAYS.search(asked[:days.start()]):
            said = days.group(0).strip()
        else:
            ended, ago = until(asked, now), since_ago(asked, now)
            said = ended[0] if ended else ago.said if ago else ""
    at = text.lower().find(said)
    return text[at:at + len(said)] if said and at >= 0 else said


def daily(request: str) -> str:
    """The words of hours said of each day of a stretch of days, else ""."""
    low, said, words = _written_out(" ".join((request or "").lower().split()))
    m = _DAILY.search(low) or _DAILY_OF.search(low)
    return (m.group(0).strip().replace(words, said) if said else m.group(0).strip()) if m else ""


# When the answer is due or a meeting is, said with what is to be done by then: "금요일까지 보고할 어제 알림", "오후 5시 회의인데 지금 …".
# The task is told by its form (a verb still to be done, "…해야", a report or a meeting), not by a list of verbs.
_CLOCK_SAID = rf"(?:(?:{_PART})\s*)?(?:\d{{1,2}}\s*시(?!간)(?:\s*\d{{1,2}}\s*분|\s*반)?|\d{{1,2}}:\d{{2}})|정오|자정"
_DUE_DAY = (rf"(?:(?:{_THIS}|(?:다음|담|돌아오는|오는)\s*주?|차주)\s*(?:{_DAY}|오늘|초|말)?|{_DAY}|오늘|금일|내일|낼|모레|(?:이번|다음)\s*달(?:\s*(?:\d{{1,2}}\s*일|초|말))?|월말|연말|주말"
            r"|(?:\d{1,2}\s*월\s*)?(?<!\d)\d{1,2}\s*일)")
_DUE_WHEN = rf"(?<![가-힣\d])(?:{_DUE_DAY}(?:\s*(?:{_CLOCK_SAID}|{_PART}))?|{_CLOCK_SAID})"
_REPORT = r"(?:보고|제출|공유|회의|미팅|발표|브리핑|마감)"
_DUE = re.compile(rf"(?P<due>{_DUE_WHEN}\s*까지)(?:는|은|로)?\s*(?=(?:[가-힣]+(?:을|를|에|에게|께)\s+)?(?:[가-힣]*(?:할|볼|낼|릴|길|칠|쓸|줄)(?=\s)|[가-힣]*(?:해야|하려|하기로|려야|봐야|내야|쳐야|줘야)|{_REPORT}(?!\s*(?:된|됐|한(?![가-힣])|했|받))))"
                  rf"|(?P<at>{_DUE_WHEN})\s*(?:에\s*)?(?=(?:[가-힣a-z]+\s+)?{_REPORT}\s*(?:용|자료|인데|이라|이야|이에요|예정|전에|(?:이|가)?\s*있))")
_NOW_TOO = re.compile(rf"{_PERIOD_TOO.pattern}|최근|방금|지금|현재", re.I)


def _without_due(text: str, today: int) -> str:
    for m in _DUE.finditer(text):
        week = _UP_TO.search(m.group(0))
        if week and not _still_due(week, today):
            continue                                                # "이번 주 월요일까지 보고할 …" on a Wednesday: those days
        # "어제부터 오늘까지 볼 알림": the end of what began before it, and "어제 오후 5시 회의" is no due hour.
        if not _BEGUN.search(text[:m.start()]) and not re.search(rf"(?:어제|그제|그저께|{_LAST}|[~∼〜])\s*$", text[:m.start()]) and _NOW_TOO.search(text[:m.start()] + " " + text[m.end():]):
            return text[:m.start()] + " " + text[m.end():]
    return text


def _still_due(m: "re.Match[str]", today: int) -> bool:
    """Whether the end said is today or still to come. One that is over is no due date: "오늘 보고할 지난주 수요일까지 에러 로그" asks of
    those days, for a report today. Weekdays with no week are the nearest stretch begun, as `until` reads them."""
    said = m.groupdict()
    last = "월화수목금토일".find((said.get("d3") or said.get("td3") or " ")[0])
    if not said.get("w1"):
        first = "월화수목금토일".index(said["d1"][0])
        return (last - first) % 7 >= (today - first) % 7
    if re.match(_LAST, said["w1"]):
        return False
    return last >= today if last >= 0 else said["rel"] in ("오늘", "지금", "현재")


def without_deadline(request: str, now: _dt.datetime) -> str:
    """The sentence without a week said as a due date: "이번 주 금요일까지 보고할 오늘 에러 로그" asks of today. Only where another
    period is said beside it; with weekdays alone ("월요일부터 금요일까지 점검할 …") only a day word or a length under a
    week is one for sure."""
    text = request or ""
    for shape in (_CLOCKED, _FROM_TO, _UP_TO, _BARE, _POINTS):
        m = shape.search(text)
        # "이번 주 어제까지 말고 오늘" asks of today. With no other period said the reading stays the one it had.
        if m and _TURNED_DOWN.match(text[m.end():]) and _PERIOD_TOO.search(text[m.end():]):
            text = text[:m.start()] + " " + text[m.end():]
    ago = _SINCE_AGO.search(text)
    if ago and (ago.group("day") or ago.group("now")) and _TURNED_DOWN.match(text[ago.end():]) and _PERIOD_TOO.search(text[ago.end():]):
        text = text[:ago.start()] + " " + text[ago.end():]         # "이틀 전부터 오늘까지 말고 어제"
    if _FROM_TO.search(text) or _AGAINST.search(text):
        return text
    text = _without_due(text, now.weekday())
    for shape, others in ((_UP_TO, _PERIOD_TOO), (_BARE, _DAY_TOO)):
        m = shape.search(text)
        if m and _BEGUN.search(text[:m.start()]):
            continue                                            # "어제 패치 이후 이번 주 수요일까지": the end of what began before it
        if m and _still_due(m, now.weekday()) and others.search(text[:m.start()] + " " + text[m.end():]):
            return text[:m.start()] + " " + text[m.end():]
    return text


def until(request: str, now: _dt.datetime) -> Optional[Read]:
    """(the phrase, (start, end)): whole days on the calendar of `now`, never past it. The second is None when the end cannot
    be told ("지난주부터 수요일까지": of which week? "월요일부터 금요일까지" on a Wednesday: this week's or the last?), nor of a start this
    does not read ("사흘 전부터 이번 주 화요일까지") -- the caller says so. None when no such stretch is said, or two periods are set against each other."""
    low = without_deadline(request, now).lower()
    said = _beside_the_products(low, now)
    if said:                                                        # before the forms of whole days: "월요일~수요일 18시" lost its hour
        return said.said, said.span
    if _AGAINST.search(low):
        return None
    today = now.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)

    def monday(week: str) -> _dt.datetime:
        return today - (today.weekday() + (7 if re.match(_LAST, week) else 0)) * _ONE_DAY

    def index(name: str) -> int:
        return "월화수목금토일".index(name[0])

    def read(m: "re.Match[str]", start: _dt.datetime, end: Optional[_dt.datetime]) -> Read:
        end = min(end, now) if end else None
        return " ".join(m.group(0).split()), (start, end) if end and end > start else None

    def back_to(word: str) -> _dt.datetime:
        return {"어제": today, "그제": today - _ONE_DAY, "그저께": today - _ONE_DAY}.get(word, now)
    m = _FROM_TO.search(low)
    if m:
        first, (w2, d2, d3, rel) = m.group("d1"), (m.group(k) or m.group("t" + k) for k in ("w2", "d2", "d3", "rel"))
        start = monday(m.group("w1")) + (index(first) if first else 0) * _ONE_DAY
        if re.search(_CLOCK_OR_DATE, m.group("mid") or ""):
            return read(m, start, None)
        if rel:
            return read(m, start, back_to(rel))
        if w2:
            return read(m, start, monday(w2) + (index(d2) + 1 if d2 else 7) * _ONE_DAY)
        if first:                                                     # the next one after the start; the same weekday tells no week
            ahead = (index(d3) - index(first)) % 7
            return read(m, start, start + (ahead + 1) * _ONE_DAY if ahead else None)
        return read(m, start, None if re.match(_LAST, m.group("w1")) else start + (index(d3) + 1) * _ONE_DAY)
    m = _UP_TO.search(low)
    if m:
        start = monday(m.group("w1"))
        if _BEGUN.search(low[:m.start()]):
            return read(m, start, None)
        return read(m, start, back_to(m.group("rel")) if m.group("rel") else start + (index(m.group("d3")) + 1) * _ONE_DAY)
    m = _OTHER_END.search(low) or _BARE_CLOCK.search(low)
    if m:
        return read(m, today, None)
    m = _OPEN.search(low)
    if m:
        return None if _LENGTH.search(low, m.end()) else read(m, monday(m.group("w1")) + index(m.group("d1")) * _ONE_DAY, now)
    m = _BARE.search(low)
    if not m:
        said = points(low, now)
        return (said.said, said.span) if said else None
    # "월요일부터 수요일까지 매일 알림": every day of them, no weekdays that repeat. Monday alone was read.
    if re.search(_WEEK, low) or _ANOTHER_PERIOD.search(re.sub(rf"{_SHORT}|매일|날마다", " ", low)) or re.search(_CLOCK_OR_DATE, m.group("mid") or ""):
        return None
    first, last = index(m.group("d1")), index(m.group("d3") or m.group("td3"))
    start = today - ((today.weekday() - first) % 7) * _ONE_DAY
    end = start + ((last - first) % 7 + 1) * _ONE_DAY
    return read(m, start, end if first != last and end <= today + _ONE_DAY else None)
