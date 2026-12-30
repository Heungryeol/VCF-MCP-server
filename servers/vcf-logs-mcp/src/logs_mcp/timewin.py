"""The time window a Korean or English sentence asks about, in KST.

Logs are stored in UTC epoch milliseconds; people ask in KST ("어젯밤",
"오늘 02시", "지난 6시간"). Every answer prints the window it used, so a
wrong reading shows instead of passing as "no errors".

Numbers that belong to a name are not periods: "esx08 시간 동기화" is not "the
last 8 hours", "vmnic1 일시적 다운" is not "the last day" (QA 2026-10-14). A
period number stands on its own -- not glued to letters before it.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import NamedTuple, Optional, Tuple

from . import phrases, timewin_before, weekuntil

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
_HOUR = re.compile(r"(새벽|아침|오전|점심|낮|오후|저녁|밤)?\s*(?<![0-9A-Za-z])(\d{1,2})\s*시(?!간|작)(?:\s*(\d{1,2})\s*분)?")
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
    if hour == 12 and m.group(1) in ("오전", "새벽"):
        hour = 0                                                        # "18시부터 오전 12시까지"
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
        if now is not None and a >= now and not re.search(r"오늘|today", text):
            # "오후 2시부터 4시" asked at 03:00 means yesterday afternoon.
            a, b = a - dt.timedelta(days=1), b - dt.timedelta(days=1)
        return _ms(a), _ms(b), "그 시간대"
    h = hours[0] if hours else None
    if not h:
        return None
    at = _start_of_range(h, text, base)
    # "오늘 9시부터" is 9:00 until now, "어제 18시까지" midnight until 18:00 -- not 9:00 +-1h (QA M3).
    tail = text[h.end():h.end() + 6]
    long = dt.timedelta(milliseconds=length_from(text[h.end():]))
    if long and (now is None or at < now):
        over = now is not None and at + long > now
        return _ms(at), _ms(now if over else at + long), "그 시각부터 말한 길이만큼" + ("; 끝은 아직 오지 않아 지금까지만 읽음" if over else "")
    if now is not None and re.match(r"\s*(?:부터|이후|from|since)", tail) and at < now:
        return _ms(at), _ms(now), "그 시각부터 지금까지"
    if re.match(r"\s*(?:까지|이전|전까지|until)", tail):
        if int(h.group(2)) == 24:                                       # "월요일 24시까지" ends that day; from its midnight to the same one it held nothing
            over = now is not None and at + dt.timedelta(days=1) > now
            return _ms(at), _ms(now if over else at + dt.timedelta(days=1)), "그 날 0시부터 그 시각까지" + ("; 끝은 아직 오지 않아 지금까지만 읽음" if over else "")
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


_TURNED_DOWN = re.compile(r"\s*(?:은|는|을|를|만)?\s*(?:빼고|빼|뺀|제외|말고|아닌|이외|외(?=[에의\s])|" + _MOVED_PAST + r")")


# "삼일 전", "삼일간", "2주 전" as weekuntil reads them: unread, they left the hours to the nearest day.
_DAYS_SPELLED = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9, "십": 10}


# "이틀 전 esx08 9시부터 18시까지": with a name between them the day and its hours were read apart, or not at all. The name goes behind the hours.
_NAME_BETWEEN = re.compile(r"(?P<day>(?<![가-힣\w])(?:어제|오늘|그제|그저께|내일|모레|어젯밤|지난밤|간밤|매일|날마다|평일|(?:(?:지난|저번|이번)\s*주\s*)?[월화수목금토일]요일|(?:지난|저번|이번)\s*(?:주|달)"
                           r"|(?:이틀|사흘|나흘|닷새|엿새|일주일|열흘|보름|[일이삼사오육칠팔구십]일|\d{1,3}\s*(?:일|주일?))\s*전|(?:지난|최근)\s*\d{1,3}\s*(?:일|주일?)|(?:\d{1,2}\s*월\s*)?\d{1,2}\s*일|\d{4}-\d\d-\d\d))(?:에)?"
                           rf"(?P<what>(?:\s+(?:[A-Za-z][\w.-]*|메모리|사용률)){{1,3}})\s+(?P<hours>{_HOURS.pattern}|(?:업무|근무)\s*시간|(?:(?:오전|오후|새벽|밤|저녁|아침)\s*)?\d{{1,2}}\s*시(?!간|작|스)(?:\s*까지)?)(?=\s|$|에)", re.I)


def _name_behind(text: str) -> str:
    # "어제 esx08 업무 시간 이후": moved there the name would part "이후" from its hours.
    return _NAME_BETWEEN.sub(lambda m: m[0] if _NOT_THOSE.match(text, m.end()) else f"{m['day']} {m['hours']}{m['what']}", text, count=1)


# The "시" left off one end of a range: "어제 9~18시" was asked back in Operations, and "9시~18", "월요일 오후 2~4시" were read as something else in silence.
# The first number stands free of letters, digits, dates and versions ("esx9~18", "12/9~18시", "8.0~9.0"); the second is no count ("9시~18개").
_FIRST_SHORT = re.compile(r"(?<![\w.:/~∼〜–-])((?:(?:오전|오후|아침|점심|낮|저녁|밤|새벽)\s*)?(?:2[0-4]|[01]?\d))(\s*[~∼〜–-]\s*(?:2[0-4]|[01]?\d)\s*시(?!간|작|스))")
_SECOND_SHORT = re.compile(r"(?<![\w.:/~∼〜–-])((?:2[0-4]|[01]?\d)\s*시\s*(?:부터\s*(?=\d+\s*까지)|[~∼〜–-]\s*)(?:2[0-4]|[01]?\d))(?=\s*까지|\s|$|[,)])"
                           r"(?!\s*(?:시|분|초|일|월|주|년|개|대|명|번|회|배|건|줄|위|%|퍼센트|GB|MB|ms))", re.I)


def _both_ends(text: str) -> str:
    # "9~18시" is read already, and its answer quotes it; "9-18시" was the date 09-18, and a part of the day was lost on the way to its hour.
    def first(m: re.Match) -> str:
        return m[1] + "시" + m[2] if not m[1][0].isdigit() or m[2].lstrip()[0] != "~" else m[0]
    # A pasted "∼" or "–" between two hours is no sign the readers below know: "9시∼18시" ran from 09:00 up to now.
    return re.sub(r"(\d\s*시\s*)[∼〜–](?=\s*\d)", r"\1~", _SECOND_SHORT.sub(r"\1시", _FIRST_SHORT.sub(first, text)))


# A start past twelve is of the 24-hour clock and so is the end: "월요일 18시부터 9시까지" was asked back, "어제 …" stopped at 21:00, "… 다음 날 9시까지" ran to now.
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


def _spelled(request: str) -> str:
    # "2026.12.21 9시~18시" was today's hours: the date was not seen. "간밤" is "지난밤", which every reader below knows.
    request = re.sub(r"(?<![가-힣])간밤", "지난밤", request or "")
    request = re.sub(r"(?<![가-힣])(?:지난|어젯)\s*밤\s*자정(?=\s*(?:부터|[~∼〜–-]))", "오늘 0시", request)          # "간밤 자정부터 6시까지"
    # "간밤부터 오늘 9시까지" ran to 21:00 of the day before: as the start of a stretch the night begins where it does alone.
    request = re.sub(r"(?<![가-힣])(?:지난|어젯)\s*밤\s*(?:부터|에서|[~∼〜–-])\s*(?=(?:지금|현재)|(?:(?:오늘|금일)\s*)?(?:(?:새벽|아침|오전|오후|낮|저녁|밤)\s*)?\d{1,2}(?:\s*시(?!간)|:\d))", "어제 18시부터 ", request)
    request = _name_behind(_OF_A_MEETING.sub(" ", _into_the_morning(_both_ends(_utc_as_kst(re.sub(r"(\d\s*시)\s*반(?=\s|부터|까지|에|[~∼〜–-]|$)", r"\1 30분", re.sub(r"\s{2,}", " ", request)))))))
    # "월요일 업무 외 시간(20시~8시)": the clocks said are the hours meant; the name between them and their day hid the day.
    request = _OFF_FOR_CLOCKS.sub(lambda m: f" {m[1]} ", request)
    text = re.sub(r"(?<![\w.])(20\d\d)\.\s?(1[0-2]|0?[1-9])\.\s?(3[01]|[12]\d|0?[1-9])(?![\d.]*\d)\.?(?![a-z-])", lambda m: f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}", request or "", flags=re.I)
    text = re.sub(r"(?<![가-힣])(닷새|엿새)(?=\s*(?:전|간|동안))", lambda m: {"닷새": "5일", "엿새": "6일"}[m[1]], _english_days(text))
    text = re.sub(r"(?<![가-힣\d])([일이삼사오육칠팔구십])일(?=\s*(?:전|간|동안))", lambda m: f"{_DAYS_SPELLED[m[1]]}일", text)
    if not _HOURS.search(text) and _MONTHS_AGO.search(text):          # "한 달 전 에러 로그" as "1개월 전", and as Operations; with hours it is asked back in the asker's own words
        text = _MONTHS_AGO.sub(lambda m: re.sub(r"(한|두|세|네)\s*(?:달|개월)", lambda n: f"{'한두세네'.index(n[1]) + 1}개월", m[0]), text)
    return re.sub(r"(?<![\d.])(\d{1,2})\s*주일?(?=\s*전(?!부터))", lambda m: f"{int(m[1]) * 7}일", text)


# A sentence is read anew only when it is clear as a whole: with its time taken out, nothing may be left but names, metrics and the words of asking. "내일 장애 보고용 …",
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
            return (dt.datetime.fromisoformat(f"{m[1]}T{m[2]}") + dt.timedelta(hours=9)).strftime("%Y-%m-%d %H:%M")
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
                dt.date(y, int(month), int(day))
                break
            except ValueError:
                continue
        else:
            return m[0].strip()
    return ""


# Asked of a day to come: the word right before what is asked for, a name between them at most. "내일 점검인데 알림 있어?" asks of now.
_AHEAD = re.compile(r"(?<![가-힣])(내일|모레|익일|(?:다음|돌아오는)\s*(?:주말|주|달|분기)|차주)(?:\s*(?:에|의))?\s+(?:[A-Za-z0-9][\w.-]*\s+)?(?:(?:심각|주요|새|에러|오류|경고)(?:한)?\s+)?(?:에러|오류|로그|경고|알림|알람|경보|이벤트|이슈|장애)(?!\s*(?:설정|규칙|정의|정책|예정|예약|전송|발송|수신))")


def asked_ahead(request: str) -> str:
    # "다음 주 장애 보고서용 지난 7일 에러 로그", "내일 장애 훈련인데 지금 에러 로그" ask of the past and of now.
    m = _AHEAD.search(request or "")
    return m[1] if m and not other_words(_CLOCK_BESIDE.sub(" ", _HOURS.sub(" ", request[:m.start(1)] + " " + request[m.end(1):]))) else ""


# "야간" of the night's work or batch is no time.
_NIGHT = re.compile(r"(?<![가-힣])야간(?:\s*시간대?)?(?!\s*(?:시간|배치|작업|점검|백업|근무|당직|빌드|패치|정산|모드))")
# "심야" has no hours of its own anywhere; the last 24 hours, or the whole of the day said, were read for it.
_LATE_NIGHT = re.compile(r"(?<![가-힣])심야(?:\s*시간대?)?(?!\s*(?:시간|배치|작업|점검|백업|근무|당직|빌드|패치|정산|모드))")
_OFF_BUSINESS = re.compile(r"비\s?(?:업무|근무)\s*시간대?|(?:업무|근무)\s*(?:이외|외)\s*(?:의\s*)?시간대?")
_OFF_FOR_CLOCKS = re.compile(rf"(?:{_OFF_BUSINESS.pattern}|(?:업무|근무)\s*시간\s*(?:이외|외)(?:에|의)?)\s*(?:인|은|는)?\s*\(?\s*({_HOURS.pattern})\s*\)?")
# "월요일 9시 회의인데 에러 로그": the time is the meeting's.
_OF_A_MEETING = re.compile(r"(?:(?:이번|다음)\s*주\s*)?(?<![가-힣])[월화수목금토일]요일\s*(?:에\s*)?(?:(?:오전|오후|아침|점심|낮|저녁|밤|새벽)\s*)?(?:\d{1,2}\s*시(?:\s*(?:\d{1,2}\s*분|반))?\s*(?:에\s*)?)?"
                           r"(?:회의|미팅|보고|발표|데모)(?:인데|이라서?|라서|이니까?|이\s*있는데|이\s*있어서|가\s*있는데|가\s*있어서|\s*있는데|\s*있어서),?(?=\s)")
# Hours said beside a length: they are of each of its days. "2주 전부터 9~18시" and "2주 9~18시" were today's hours, "한 달 전 9~18시" as well.
_LENGTH = r"(?:이틀|사흘|나흘|닷새|엿새|일주일|열흘|보름|(?:\d{1,3}|한|두|세|네)\s*(?:일|주일?|개월|달))"
_LENGTH_HOURS = re.compile(rf"(?<![\d가-힣])(?:{_LENGTH}\s*전\s*부터|(?:\d{{1,2}}|한|두|세|네)\s*(?:주일?|개월|달))\s*(?:에|의)?(?:\s+[A-Za-z][\w.-]*)?\s*$")
_MONTHS_AGO = re.compile(r"(?<![\d가-힣])(?:\d{1,2}|한|두|세|네|몇)\s*(?:개월|달)\s*전(?:에|의)?(?=\s+(?:[A-Za-z][\w.-]*\s+)?(?:에러|오류|경고|로그|이벤트|장애|알림|알람|이슈|문제|원인|\d{1,2}\s*(?:시|~|:)))")
_DAY_BESIDE = re.compile(r"어제|어젯밤|지난밤|오늘|그제|그저께|\d\s*(?:일|주|달|개월|시간)(?!간)|\d\s*월|\d[/-]\d|지난\s*\d|최근|매주|비교|대비")


_CLOCK_BESIDE = re.compile(rf"(?<![0-9A-Za-z_:./-]){_A_CLOCK}(?:에|의|쯤|경)?(?![가-힣])")
_A_RANGE, _dt = _HOURS, dt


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


def _weekday_dated(text: str, now: dt.datetime) -> str:
    """The sentence with its one weekday written as a date. "월요일 에러 로그" was the last 24 hours, "지난주 월요일" the last seven days."""
    found = sole_weekday(text, now)
    return text if found is None or found.ahead else _dated(text, found, now)


def the_one_day(request: str) -> str:
    """The one past day of the sentence, for an example that names it, else "": two days, a week or a stretch have none, and tonight is to come."""
    days = [m for m in _A_DAY.finditer(request or "")]
    if len(days) != 1 or re.search(r"오늘|금일|today|\d-\d|/", days[0][0], re.I) or re.search(r"(?:주|달)\s*$", request[:days[0].start()]) or re.match(r"\s*(?:부터|까지|이후)", request[days[0].end():]):
        return ""
    year = re.search(r"(?<!\d)\d{4}\s*년\s*$", request[:days[0].start()])                  # "2025년 12월 22일": another day without it
    return (year[0] if year else "") + days[0][0]


def late_night(said: str) -> bool:
    return _LATE_NIGHT.match(said) is not None


def to_come(said: str) -> bool:
    if _TO_COME.match(said):
        return True
    found = sole_weekday(said, dt.datetime.fromtimestamp(now_ms() / 1000, tz=KST))            # "이번 주 금요일" on a Thursday, as Operations says
    return found is not None and found.ahead


# "어제 9시부터 2시간", as Operations reads it (product_mcp/timeofday.py): up to now was read.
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
    """The length said right after a start, in ms, else 0."""
    m = _FOR_SO_LONG.match(text)
    if m is None:
        return 0
    hours = 0 if not m[1] else int(m[1]) if m[1].isdigit() else "한두세네".index(m[1]) + 1
    return (hours * 60 + int(m[2] or m[4] or 30 * bool(m[3]))) * 60_000


# "업무 시간" is 09-18, as Operations filters by it (product_mcp/timeofday.py BUSINESS_HOURS). Of one day it is a window; of no day or of many it is
# the hours of each day, which this server does not filter by. The word was dropped: "업무 시간 에러 로그" was the last 24 hours, the night with them.
BUSINESS_HOURS = (9, 18)
_BUSINESS = re.compile(r"(?:업무|근무)\s*시간대?|(?<![a-z])(?:business|working)\s*hours", re.I)
_NOT_THOSE = re.compile(r"\s*(?:이|을|만|은)?\s*(?:이?외(?=[에의\s]|$)|밖|빼|뺀|제외|말고|아닌|아니|끝|지나|지난|이?전(?![가-힣])|이?후(?![가-힣])|이전|이후|부터|까지)")
_A_DAY = re.compile(r"어제|오늘|금일|그제|그저께|[월화수목금토일]요일|(?:이틀|사흘|나흘|닷새|엿새|일주일|열흘|보름|(?<!\d)\d{1,3}\s*일)\s*전|(?<!\d)\d{1,2}\s*월\s*\d{1,2}\s*일|(?<![\w.:/-])(?:1[0-2]|0?[1-9])/(?:3[01]|[12]\d|0?[1-9])(?=\s*(?:에|의)?\s*업무시간)|(?<![\w-])(?:\d{4}-)?\d{1,2}-\d{1,2}(?![\w-])|yesterday|today", re.I)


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
    """The sentence of a cause question with "업무 시간", "야간" and the like made words no reader takes. A cause is looked for in the lines around the alert, whatever hours are
    named: asked back or cut to 09-18, "업무 시간 esx08 장애 원인" lost the analysis it had. A range of clocks beside it is still read."""
    return request if _HOURS.search(request or "") else _BUSINESS.sub("업무", _OFF_BUSINESS.sub("업무", _LATE_NIGHT.sub("밤중", _NIGHT.sub("밤중", request or ""))))


def _clocked(text: str) -> bool:
    # "어제 22시부터 오늘 6시까지 야간 로그": two clocks with a day between them say the hours as a range does.
    return bool(_HOURS.search(text)) or len(re.findall(_A_CLOCK, text)) > 1


# A cause is looked for in the lines around an alert, whatever hours are named (without_business_hours): "야간 esx08 장애 원인" is not asked back.
_CAUSE = re.compile(r"원인|이유|왜(?![가-힣])")


def _beside_the_night(text: str, m: "re.Match[str]") -> bool:
    # "야간에 재부팅된 호스트 에러 로그", "야간 말고 …": the lines asked for are not those of the night alone. Read as before, the word said not to be filtered by.
    return bool(_CAUSE.search(text) or other_words(without_periods(text[:m.start()] + " " + text[m.end():])))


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


def business_hours_set_aside(request: str) -> str:
    """The words of business hours that without_business_hours takes away, else ""."""
    text = _OFF_BUSINESS.sub(lambda m: " " * len(m[0]), request or "")
    m = None if _HOURS.search(text) else re.search(rf"(?:{_BUSINESS.pattern})(?:\s*(?:이?외(?=[에의\s]|$)|이전|이후))?", text, re.I)
    return m[0].strip() if m else ""


def months_ago(request: str) -> str:
    """"한 달 전", which is read as no period where a cause is asked, else ""."""
    m = re.search(r"(?<![\d가-힣])(?:\d{1,2}|한|두|세|네|몇)\s*(?:개월|달)\s*전(?!\s*부터)", request or "")
    return m[0] if m else ""


def aside_in_a_cause(request: str) -> Tuple[str, str]:
    """(the sentence of a cause question without the days it names that are no one period, those words), or the sentence as it is and "". "월요일 화요일 esx08 장애 원인"
    and "2주 9시~18시 …" are analysed as "야간 …" is, the words said not to be applied. A day to come and a time zone are still asked back."""
    text = request or ""
    if not _CAUSE.search(text):
        return text, ""
    found = _HOURS.search(text)
    length = _LENGTH_HOURS.search(text[:found.start()]) if found else None
    if length and not _TURNED_DOWN.match(text, found.end()) and len(_HOURS.findall(text)) == 1:
        return f"{text[:length.start()]} {text[found.end():]}".strip(), " ".join(text[length.start():found.end()].split())
    days = [] if found or re.search(r"부터|까지|[~∼〜]|비교|대비", text) or zone_unread(text, "") else list(re.finditer(_WEEKDAY_SAID, text))
    if len({re.search(r"[월화수목금토일]요일", m[0])[0] for m in days}) > 1:
        beside = text[days[0].start():days[-1].end()]
        side_by_side = re.fullmatch(rf"{_WEEKDAY_SAID}(?:[\s,·/&]*(?:와|과|이랑|랑|하고|및|또는|이나|말고)?[\s,·/&]*{_WEEKDAY_SAID})+", beside)
        return " ".join(re.sub(_WEEKDAY_SAID, " ", text).split()), " ".join(beside.split()) if side_by_side else ", ".join(" ".join(m[0].split()) for m in days)
    return text, ""


_WEEKDAY_SAID = r"(?:(?:지난|저번|이번)\s*주\s*)?(?<![가-힣])[월화수목금토일]요일(?:\s*(?:(?:오전|오후|아침|저녁|밤|새벽)\s*)?\d{1,2}\s*시(?!간))?"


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
    length = _LENGTH_HOURS.search(text[:first])
    if length:
        return text[length.start():last].strip(), True
    if len(found) == 2 and found[0].group(0) != found[1].group(0) and re.fullmatch(r"\s*(?:와|과|이랑|랑|하고|및|그리고|,|·|/|&)?\s*", text[found[0].end():found[1].start()]) and not re.search(r"비교|대비", text):
        return text[first:last].strip(), False          # "어제 9시~12시와 13시~18시": the first alone was read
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
    now = now if now is not None else now_ms()
    minute = _NO_MINUTE.search(request or "")
    if minute:
        return minute[0], False                         # "9시 99분": no such time, and the readers below raised on it
    if not _day_not_read(request or "", dt.datetime.fromtimestamp(now / 1000, tz=KST).date()):
        request = dated(request, now)
    text, learnt = _learnt(request, now)
    if not learnt:
        return timewin_before.unread_stretch(request, now)
    request = text
    at = dt.datetime.fromtimestamp(now / 1000, tz=KST)
    text = weekuntil.without_deadline(_hour_to_now(_next_day_dated(_spelled(request), at), at), at)
    each_day = weekuntil.daily(text)
    if each_day:
        return each_day, True
    ranges = list(_HOURS.finditer(text))
    down = _TURNED_DOWN.match(text, ranges[-1].end()) if ranges else None
    if down:
        return text[ranges[0].start():down.end()].strip(), False        # "월요일 9시~18시 끝난 뒤" is read by weekuntil as the very hours it is after
    said = weekuntil.points(text, at)
    if said and said.span is None and weekuntil.clocked(text, at):
        return said.said, False
    read = weekuntil.until(text, at)
    other = zone_unread(_utc_as_kst(request), said.said if said else "") or no_such_date(text, at.year)
    if other:
        return other, False
    if said:
        return "", False
    ahead = asked_ahead(text)
    if ahead:
        return ahead, False
    text = " ".join(text.split())
    night = _NIGHT.search(text)
    if night and not _clocked(text) and not _beside_the_night(text, night):
        # Its hours are known (22-06 in Operations), which night is meant is not; the last 24 hours were read for it.
        return night[0].strip(), True
    late = _LATE_NIGHT.search(text)
    if late and not _clocked(text) and not _beside_the_night(text, late):
        return late[0].strip(), False
    off = _OFF_BUSINESS.search(text)
    if off and not _clocked(text) and not _CAUSE.search(text):                       # the clocks said with it are the hours meant, as in Operations
        return off[0].strip(), True
    months = _MONTHS_AGO.search(text)
    if months and (months[0].startswith("몇") or _clocked(text)):           # "3개월 전 에러 로그" is the last three months, as in Operations
        return months[0].strip(), False
    business = _business(text)[0]
    hours = (business, True) if business else _unread_hours(text)
    # "이번 주 금요일" on a Thursday, "월요일 화요일", "월요일마다": no one past day, and the last 24 hours were read for them.
    days = list(re.finditer(r"(?:(?:지난|저번|이번)\s*주\s*)?(?<![가-힣])[월화수목금토일]요일(?:\s*마다)?", text))
    if hours[0] or read and read[1] or not days or _DAY_BESIDE.search(text) or _weekday_dated(text, at) != text or re.search(r"[월화수목금토일]요일\s*(?:부터|까지)", text):
        return hours
    if other_words(_CLOCK_BESIDE.sub(" ", _HOURS.sub(" ", text[:days[0].start()] + " " + text[days[-1].end():]))):
        return hours                                    # not about that day alone: read as before, the day said not to be (parse_window)
    with_clock = _SOLE_WEEKDAY.match(text, days[0].start()) if len(days) == 1 else None                  # "이번 주 목요일 15시" at 14:20 is still to come, the day is not
    return text[days[0].start():max(days[-1].end(), with_clock.end() if with_clock and with_clock["clock"] else 0)].strip(), "마다" in days[0][0]


def _learnt(request: str, now: int) -> Tuple[str, bool]:
    """(the sentence to read, whether by this file). More than one time in it, or one of something done to a thing, and it is read as before (timewin_before):
    it was decided by what stands around the words learnt lately, and each of four reviews found a sentence more."""
    text = request or ""
    kept = phrases.set_aside(text)
    if kept != text and not phrases.phrases(kept):
        return text, _default(_parsed(text, now, 24))   # "간밤 말고 에러 로그": the one period is what is not asked for, and is no more read than it was
    if kept != text and phrases.one_time(kept) and _default(timewin_before.parse_window(kept, now)) and not _default(_parsed(kept, now, 24)):
        return kept, True                               # "어제 말고 간밤": read as before it was the very day set aside
    # "간밤부터 오늘까지", "… 오늘 오전까지": no end that is read here, and it stopped at nine.
    open_end = re.search(r"(?<![가-힣])간밤\s*(?:부터|에서|[~∼〜–-])\s*(?:(?:오늘|금일)\s*)?(?:(?:오전|낮|점심|정오|오후|저녁|밤)\s*)?까지", text)
    return text, phrases.one_time(text) and not open_end


def _default(window: Tuple[int, int, str]) -> bool:
    return window[2].startswith("기본 ")


def several_times(request: str) -> bool:
    """Whether the sentence is read as before."""
    return not _learnt(request, now_ms())[1]


# "어젯밤 2시 배포 이후 esx08 에러 로그" was the hour on either side of 2: the work's name stood between the hour and its "이후" (#1195 T-19).
# Of the one clock of a sentence only, with no other end or length said; the work is left out, and "2시 이후" is read as it always was.
_WORK_SINCE = re.compile(rf"(?P<at>(?<![0-9A-Za-z_:./-]){_A_CLOCK})\s*(?:에\s*)?(?:(?:긴급|정기|서버|펌웨어|시스템|서비스|esxi|vcenter|nsx)\s*)?{_WORK}\s*(?:작업\s*)?(?:한|된|하고|끝난)?\s*(?:이후|후|뒤)(?:\s*(?:부터|로))?(?![가-힣])(?!\s*\d)", re.I)


def _work_left_out(text: str) -> str:
    found = list(_WORK_SINCE.finditer(text))
    if len(found) != 1 or len(re.findall(r"\d\s*시(?!간|작|스)|\d:[0-5]\d", text)) != 1 or re.search(r"까지|이전|동안|비교|대비|보다|[~∼〜]|\d\s*(?:시간|분|일)\s*(?:간|동안|이내|만)", text):
        return text
    m = found[0]
    return f"{text[:m.start()]}{m['at']} 이후{text[m.end():]}"


# "12/25 esx08 에러 로그" was the last 24 hours. Read as "12월 25일" only where it can be no port or slot: a two-digit month or a day past 12, nothing
# but names and the words of asking beside it, and no other time that is read -- or a clock right behind it.
_SLASH_DAY = re.compile(r"(?<![\w.:/~∼〜–-])(1[0-2]|0?[1-9])/(3[01]|[12]\d|0?[1-9])(?![\w./:~∼〜–-]|\s*[~∼〜–-])(?:일)?(?=\s|에|의|$)")
_CLOCK_NEXT = re.compile(rf"\s*(?:에|의)?\s*{_A_CLOCK}")
_A_PORT = re.compile(r"포트|슬롯|인터페이스|스위치|링크|디스크|코어|vlan|(?<![a-z])(?:port|slot|ethernet|eth|gi|te|link|nic|disk|uplink)(?![a-z])", re.I)


def _slash_day(text: str, end: int) -> str:
    found = list(_SLASH_DAY.finditer(text))
    if len(found) != 1 or _A_PORT.search(text):
        return text
    m = found[0]
    if int(m[1]) < 10 and int(m[2]) < 13 or other_words(text[:m.start()] + " " + _CLOCK_BESIDE.sub(" ", text[m.end():])):
        return text
    if not _CLOCK_NEXT.match(text, m.end()) and not _default(timewin_before.parse_window(text, end)):
        return text
    return f"{text[:m.start()]}{int(m[1])}월 {int(m[2])}일{text[m.end():]}"


# A part of one day, or a weekend, said as the one time of a plain sentence ("새벽 에러 로그", "지난 주말 esx08 오류 로그"): the last 24 hours were read, or all
# of that day. The hours and the days are Operations' (tools._parse_time_range), so that the alerts and the logs of one sentence are of one period.
_PART_OR_WEEKEND = re.compile(r"(?<![가-힣])(?:(?P<day>오늘|금일|어제|(?<!엊)그제|그저께)?\s*(?P<small>새벽)|(?P<eve>어제\s*저녁)|(?P<week>지난|저번|이번)?\s*주말)(?:\s*(?:동안|내내))?(?:에는?|의)?(?![가-힣])")
_TOPIC_BESIDE = re.compile(r"[a-z][a-z]+(?:에서|의|은|는|이|가|을|를)?", re.I)
_EN_MOVES = re.compile(r"(?<![a-z])(?:since|until|till|before|after|from|to|not|except|excluding|without|vs|versus|every|each)(?![a-z])", re.I)


def _part_or_weekend(request: str, end: int) -> Optional[Tuple[int, int, str]]:
    """Its window, or None: any word beside it that is no name, topic or word of asking ("이후", "빼고", "매일", "재부팅한") leaves the sentence read as before."""
    text = " ".join((request or "").split())
    found = list(_PART_OR_WEEKEND.finditer(text))
    if len(found) != 1 or _EN_MOVES.search(text):
        return None
    m = found[0]
    if any(not _TOPIC_BESIDE.fullmatch(w) for w in other_words(f"{text[:m.start()]} {text[m.end():]}")) or not phrases.one_time(text):
        return None
    now = dt.datetime.fromtimestamp(end / 1000, tz=KST)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if m["small"]:
        back = _DAY_BACK.get((m["day"] or "오늘").replace("금일", "오늘"), 0)
        a = today - dt.timedelta(days=back)
        b, how = a + dt.timedelta(hours=6), f"{('오늘', '어제', '그저께')[back]} 새벽(0~6시)"
    elif m["eve"]:
        a, b, how = today - dt.timedelta(hours=6), today, "어제 저녁(18~24시)"
    else:
        a = today - dt.timedelta(days=today.weekday()) + dt.timedelta(days=5 if today.weekday() >= 5 else -2)
        if m["week"] in ("지난", "저번") and today.weekday() >= 5:
            a -= dt.timedelta(days=7)
        b = a + dt.timedelta(days=2)
        how = f"주말 {a.month}월 {a.day}일 토요일~일요일"
    if a >= now:
        return None                                         # at midnight sharp the day has no dawn yet
    return _ms(a), min(_ms(b), end), how + ("; 끝은 아직 오지 않아 지금까지만 읽음" if b > now else "")


# A length said in words. "지난 한 시간" was the last 24 hours, 110 million lines, and "최근 두 시간" the last hour (158 sweep, 12-29): only digits were counted.
_NATIVE = {"한": 1, "두": 2, "세": 3, "석": 3, "네": 4, "넉": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열한": 11, "열두": 12, "열": 10, "스물네": 24}
_SINO = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9, "십오": 15, "십": 10, "이십": 20, "삼십": 30, "사십": 40, "오십": 50}
_DAYS_NAMED = {"하루": "1일", "닷새": "5일", "엿새": "6일", "이레": "7일", "여드레": "8일", "아흐레": "9일", "보름": "15일", "반년": "6개월"}
_EN_COUNT = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
# Not "최근 한 일" (what was done), "최근 이 주" (this week) and "최근 이분" (this person), nor "한 주", which is read already.
_COUNTED_KO = (rf"(?:(?P<native>{'|'.join(sorted(_NATIVE, key=len, reverse=True))})\s*(?P<nu>시간|개월|달|(?<!한)(?<!한\s)주(?:일|간)?)"
               rf"|(?P<sino>{'|'.join(sorted(_SINO, key=len, reverse=True))})(?P<su>\s?분|일|개월|(?<!일)(?<!일\s)(?:주일|주간))|(?P<named>{'|'.join(_DAYS_NAMED)}))")
_COUNT_ENDS = (r"(?P<half>\s*반(?=\s|동안|간|의|$))?(?P<within>\s*이내(?:에|의)?)?"
               r"(?=$|[\s,.?!)]|동안|간(?!격)|의|에|치|안에|내에|에러|오류|로그)"
               r"(?!\s*(?:간|동안|의|에)?\s*(?:단위|간격|마다|씩|주기|말고|빼고|빼|제외|이외|외(?=[에의\s])|아닌|아니|이상|넘|초과|이전|전(?!\s*부터)|대비|보다))")
_LENGTH_KO = re.compile(rf"(?P<said>(?<![가-힣])(?:지난|최근|과거))\s*{_COUNTED_KO}{_COUNT_ENDS}")
_HOURS_AGO_ON = re.compile(rf"(?<![가-힣])(?P<native>{'|'.join(sorted(_NATIVE, key=len, reverse=True))})\s*시간(?P<half>\s*반)?(?=\s*(?P<how>전\s*부터|동안(?!\s*(?:끊|멈|다운|죽|안\s|못\s))))")
_LENGTH_EN = re.compile(rf"(?<![a-z-])(?:last|past)\s+(?:(?P<n>{'|'.join(_EN_COUNT)})\s+(?P<nu>hour|day|week|month|minute)s?|(?P<u>hour|day))(?![a-z-]|\s+(?:of|before)(?![a-z]))", re.I)
_EN_NOT = re.compile(r"(?<![a-z])(?:except|excluding|without|not|before|until|than|vs|versus|every|each)\s+(?:(?:in|for|from)\s+)?(?:the\s+)?$", re.I)
_EN_UNIT = {"hour": "시간", "day": "일", "week": "주", "month": "개월", "minute": "분"}
# "최근 2시간 이내" was the last hour and "지난 1시간 이내" the last 24: a number before "이내" is not counted, for it may be a condition ("1시간 이내 복구된").
_WITHIN = re.compile(r"((?<![가-힣])(?:지난|최근|과거)\s*\d{1,3}\s*(?:분|시간|일|주일?|개월|달))\s*이내(?:에|의)?(?=\s)(?!\s*(?:복구|해결|재부팅|완료|조치))")
_QUOTE = re.compile(r"['\"“”‘’`]")


def in_digits(request: str) -> str:
    """The sentence with the one length it says in words up to now written in digits ("지난 한 시간" -> "지난 1시간", "in the last hour" -> "in the 지난 1시간"), so that it is
    read as it would be with digits. As it was where another time is said beside it: which of the two is asked is not told by the number."""
    text = _WITHIN.sub(r"\1", request or "")
    request = text or request
    found = [m for shape in (_LENGTH_KO, _LENGTH_EN) for m in shape.finditer(text)] or list(_HOURS_AGO_ON.finditer(text))
    if len(text) > 300 or len(found) != 1 or len(_QUOTE.findall(text[:found[0].start()])) % 2:
        return request
    m = found[0]
    named = m.groupdict()
    if m.re is _LENGTH_EN:
        if _EN_NOT.search(text[:m.start()]):
            return request
        length = f"지난 {_EN_COUNT[m['n'].lower()] if m['n'] else 1}{_EN_UNIT[(m['nu'] or m['u']).lower()]}"
    elif m.re is _LENGTH_KO:
        length = named["named"] and _DAYS_NAMED[named["named"]] or (f"{_NATIVE[m['native']]}{m['nu']}" if m["native"] else f"{_SINO[m['sino']]}{m['su'].strip()}")
        if m["sino"] == "이" and m["su"].strip() == "분" or m["half"] and m["nu"] != "시간":
            return request
        length = f"{m['said']} {length}{' 30분' if m['half'] else ''}"
    else:
        if "까지" in re.sub(r"(?:지금|현재)\s*까지", "", text) or m["how"] == "동안" and other_words(without_periods(f"{text[:m.start()]} {text[m.end('how'):]}")):
            return request
        length = f"{_NATIVE[m['native']]}시간{' 30분' if m['half'] else ''}"
    beside = phrases.phrases(phrases.set_aside(f"{text[:m.start()]} {text[m.end():]}"))
    return f"{text[:m.start()]}{length}{text[m.end():]}" if all(set(p.kinds) == {"now"} for p in beside) else request


# "4분기" was "the last 4 minutes". No quarter is read here; the hours read in its place are said to be that.
_QUARTER = re.compile(r"(?<![가-힣\w.])(?:(?:올해|작년|금년|지난해|지난|저번|이번|최근|\d{4}\s*년)\s*)?[1-4]\s*분기(?![가-힣]*점)|(?<![가-힣])(?:지난|저번|이번)\s*분기(?=\s|에|의|$)")


# "지난달 오류 로그" and "11월 오류 로그" were the last 24 hours with no word of it (159 sweep, 12-29). A calendar month, 1st to 1st, as Operations reads it.
# Only where nothing else in the sentence was read as its period, and only a whole month: "11월 초", "11월 이후", "지난달 말고" and "지난달 매일" are said not to be read.
_MONTH = re.compile(r"(?<![가-힣\w.:/~∼〜-])(?:(?P<rel>(?:지난|저번|이번)\s*달|전월|금월|당월)|(?P<en>(?:last|this)\s+month(?![a-z]))|(?:(?P<year>작년|지난해|올해|금년|\d{4}\s*년)\s*)?(?<!\d)(?P<mon>1[0-2]|0?[1-9])\s*월(?:\s*달)?)"
                    r"(?:\s*(?:한\s*달\s*)?(?:동안|내내|간)|\s*한\s*달)?(?:에는?|의|에\s*(?:난|뜬|발생한|나온))?(?=[\s,.?!~]|$)", re.I)
_MONTH_WORD = re.compile(r"(?:(?:지지난|저저번|지난|저번|이번|다음)\s*달|전월|금월|당월|(?:last|this|next)\s+month(?![a-z])|(?<![\w.])\d{1,2}\s*월(?!호|[가-힣]*요일))", re.I)
_YEAR_WORD = re.compile(r"(?<![가-힣])(?:재작년|작년|지난\s*해|올해|금년|내년)(?![가-힣]*\d)|(?<![a-z])(?:last|this)\s+year(?![a-z])", re.I)
_NOT_THE_WHOLE = re.compile(r"\s*(?:초(?![가-힣])|초순|중순|상순|하순|말(?![가-힣])|말일|말에|말고|중반|후반|전반|첫|마지막|둘째|셋째|넷째|\d|이후|이전|이래|전(?![가-힣])|후(?![가-힣])|부터|까지|빼|뺀|제외|이외|외(?=[에의\s])|아닌|아니|[~∼〜–-])"
                            r"|.*(?:대비|비교|보다|재작년|내년|(?<![a-z])(?:vs|versus)(?![a-z]))", re.I | re.S)


def _calendar_month(request: str, end: int) -> Optional[Tuple[int, int, str]]:
    """The one whole month the sentence asks about, or None. A month with no year is the last one that has begun: "12월" in January is last year's."""
    text = " ".join((request or "").split())
    if len(text) > 300 or len(_MONTH_WORD.findall(text)) != 1 or not phrases.one_time(text):
        return None
    m, said = _MONTH.search(text), phrases.phrases(text)
    if m is None or _NOT_THE_WHOLE.match(text, m.end()) or re.search(r"대비|비교|보다|재작년|내년|(?<![a-z])(?:except|excluding|without|not|before|until|since|after|than|vs|every|each)(?![a-z])", text[:m.start()], re.I) \
            or any(set(p.kinds) != {"day"} for p in said):
        return None
    now = dt.datetime.fromtimestamp(end / 1000, tz=KST)
    first = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    word = re.sub(r"\s+", "", m["rel"] or m["en"] or "").lower()
    if word:
        start = first if word in ("이번달", "금월", "당월", "thismonth") else (first - dt.timedelta(days=1)).replace(day=1)
    else:
        month, year = int(m["mon"]), re.sub(r"\s+", "", m["year"] or "")
        if year[:1].isdigit():
            of = int(year[:4])
        elif year:
            of = now.year - (year in ("작년", "지난해"))
        else:
            of = now.year - (month > now.month)
        if not 2000 <= of <= now.year:
            return None
        start = first.replace(year=of, month=month)
    if start >= now:
        return None                                         # to come, or at midnight sharp of the 1st
    until = (start + dt.timedelta(days=32)).replace(day=1)
    how = f"{start.year}년 {start.month}월"
    return _ms(start), min(_ms(until), end), how + (" 1일부터 지금까지" if until > now else " 한 달")


# "지난달 20일 로그" was the last 20 days, "11월 한 달" the last 24 hours, and "크리스마스 에러 로그" as well (159 sweep, 12-29, fourth round). Each is written as the date or the month
# it is, before any reader sees it, so that all of them read it as they read "11월 20일" and "11월".
_DAY_OF_MONTH = re.compile(r"(?<![가-힣\w.])(?P<rel>(?:지지난|저저번|지난|저번|이번|다음)\s*달|전월|금월|당월)(?:의)?\s*(?P<d>3[01]|[12]\d|0?[1-9])\s*일"
                           r"(?!\s*(?:간(?!밤)|동안|치(?![가-힣])|이상|이내|연속|째|넘|마다|정도))")
_ONE_WHOLE_MONTH = re.compile(r"(?P<month>(?<![가-힣\w.])(?:(?:지난|저번|이번)\s*달|전월|금월|당월|(?:1[0-2]|0?[1-9])\s*월))\s*한\s*달(?:\s*(?:동안|내내|간(?=의|\s|$)))?(?!\s*(?:전|뒤|후|이상|이내|넘|쯤|정도|마다))(?=의|에|\s|$|[,.?!])")
# The holidays of one date in every year. Those of the lunar calendar have none, and a run of days ("크리스마스 연휴") is no one day: said not to be read.
_HOLIDAYS = {"크리스마스이브": (12, 24), "성탄전야": (12, 24), "christmaseve": (12, 24), "크리스마스": (12, 25), "성탄절": (12, 25), "christmasday": (12, 25), "christmas": (12, 25), "신정": (1, 1), "새해첫날": (1, 1),
             "삼일절": (3, 1), "3.1절": (3, 1), "근로자의날": (5, 1), "노동절": (5, 1), "어린이날": (5, 5), "현충일": (6, 6), "제헌절": (7, 17), "광복절": (8, 15), "개천절": (10, 3), "한글날": (10, 9)}
_HOLIDAY_NAMES = (r"크리스마스\s*이브|성탄\s*전야|크리스마스|성탄절|신정|새해\s*첫\s*날"
                  r"|삼일절|3\.1절|근로자의\s*날|노동절|어린이날|현충일|제헌절|광복절|개천절|한글날|christmas(?:\s+(?:eve|day))?(?![a-z0-9_.-])")
_HOLIDAY = re.compile(rf"(?<![가-힣A-Za-z0-9_.-])(?P<day>{_HOLIDAY_NAMES})(?:\s*(?:당일|날))?"
                      r"(?!\s*(?:연휴|전날|전야|다음\s*날|이튿날|주간|주말|시즌|기간|특수|때마다|마다|이벤트\s*(?:서버|페이지)))(?=\s|에|의|은|는|날|랑|이랑|와|과|하고|부터|까지|이후|$|[,.?!~])", re.I)
_NO_DATE = re.compile(r"(?<![가-힣A-Za-z0-9_.-])(?:(?:(?:설날?|추석|크리스마스|성탄절|신정|구정)\s*)?연휴|설날|추석|한가위|구정|부처님\s*오신\s*날|석가\s*탄신일|명절|" + _HOLIDAY_NAMES
                      + r")(?=\s|에|의|은|는|때|날|부터|까지|이후|전날|$|[,.?!~])", re.I)


# What makes the day said not the one asked of, or not the only one: "빼고", "이전", "사흘 전", "랑 21일".
_NOT_THAT_DAY = re.compile(r"\s*(?:에\s*(?:난|뜬|발생한|나온)|에|의|자)?\s*(?:(?:에러|오류|경고)\s*)?(?:로그|기록|메시지|이벤트|에러|오류|것|거|건|날)\s*(?:들)?\s*(?:은|는|이|가|을|를|만)?\s*(?:말고|빼고|빼|뺀|제외|아닌|아니|이외|외(?=[에의\s]))"
                           r"|\s*(?:에|은|는|이|가|을|를|만|의|자|날|당일)?\s*(?:되기\s*(?:이?전|직전)|전후|앞뒤|전날|다음\s*날|이튿날|익일|말고|빼고|빼|뺀|제외하고|제외|아닌|아니|이외|외(?=[에의\s])|이전|전(?=\s|에|까지|의|부터|$)|사이|대비|보다"
                           r"|(?:하루|이틀|사흘|나흘|며칠|일주일|\d{1,3}\s*(?:일|주일?|시간|개월|달))\s*(?:이?전|이?후|뒤|동안|간)|(?:이랑|랑|와|과|하고|및|,)\s*(?:(?:\d{1,2}\s*월\s*)?\d{1,2}\s*일|어제|오늘|그제|이브|크리스마스|[월화수목금토일]요일))", re.I)
_NOT_FROM_IT = re.compile(r"(?<![a-z])(?:since|before|until|till|except|excluding|without|not|after|by|from)\s+(?:the\s+)?$", re.I)
_ENDS_THERE = re.compile(r"\s*(?:에|의)?\s*(?:까지|부터|이후|후(?![가-힣])|뒤)")
_ANOTHER_DAY = re.compile(r"어제|오늘|그제|그저께|(?<![\d월])\s\d{1,2}\s*일(?![가-힣]*\s*(?:간|동안))|[월화수목금토일]요일|비교|대비")
# The year a holiday or a date is said to be of. Only these three are read, and right before it; "지난 크리스마스" is the last one past, as it is with no word.
_ITS_YEAR = re.compile(r"(?:(?P<read>올해|금년|작년|지난해|\d{4}\s*년)|(?P<this>이번)|(?P<last>지난(?:번)?|last)|(?P<other>재작년|내년|후년|내후년|다음|next|this|\d+\s*년\s*(?:전|후)|몇\s*년\s*전|(?<![\d.])(?:20)?\d\d\s*년?))(?:의)?\s*$", re.I)
# "christmas 2025 errors": a year not written as one was dropped, and the last Christmas shown.
_BARE_YEAR = re.compile(r"(?<![\w.:/-])(?:20\d\d(?![\w.:/-]|\s*(?:년|건|개|줄))|\d\d\s*년(?!\s*(?:전|후|간|동안)))")
_DATE_SAID = re.compile(r"(?<![\d.])(?:1[0-2]|0?[1-9])\s*월\s*(?:3[01]|[12]\d|0?[1-9])\s*일")
_DATE_LEFT_OUT = re.compile(r"\s*(?:은|는|을|를|만)?\s*(?:말고|빼고|빼|뺀|제외하고|제외)")
# "11월 20일 이전", "2026-11-20까지": only an end, and that day alone was read. "전 호스트" is every host.
_ONLY_AN_END = re.compile(r"\s*(?:은|는|의|에)?\s*(?:되기\s*(?:이?전|직전)|전후|앞뒤|직전|이전(?!한|된|할|하[는던다고면여]|되[는던다고면어었]|됐|했|\s*(?:작업|중(?![가-힣])|완료|실패|된|되는|하는|하던|후(?![가-힣])|대상|절차|계획|(?i:vmotion|migration)))|까지|전(?:에|의|까지|(?![가-힣])" + _TO_THE_END + r"))")
_A_DATE = re.compile(_DATE_SAID.pattern + r"|(?<![\w.:/-])20\d\d-\d\d-\d\d(?![0-9A-Za-z_:/-])")
# "에서" is a start only behind a time: "esx08 에서 11월 20일까지" has none.
_A_START = re.compile(r"부터|[~∼〜]|(?:\d\s*[일월시]|\d-\d\d|달|주|요일|어제|그제|그저께|오늘|크리스마스|신정)\s*에서")
_HOLIDAY_ASIDE = re.compile(r"\s*(?:은|는|을|를)?\s*(?P<how>말고|빼고|제외하고|대비|보다)")
_YEAR_NOT_READ = re.compile(r"(?:재작년|내년|후년)(?:의)?\s*$")
_NO_MINUTE = re.compile(r"\d{1,2}\s*시(?!간|작|스)\s*(?:[6-9]\d)\s*분")


def _holiday(text: str) -> "Optional[re.Match[str]]":
    found = [m for m in _HOLIDAY.finditer(text) if not len(_QUOTE.findall(text[:m.start()])) % 2]
    return found[0] if len(found) == 1 else None


def _day_not_read(text: str, today: dt.date) -> str:
    """The day said in a way that is not read: the day itself was shown for "빼고 …", "… 이전" and a holiday of another year."""
    if len(text) > 300:
        return ""
    bad = _NO_MINUTE.search(text)
    if bad:
        return bad[0]
    for m in _DATE_SAID.finditer(text):
        aside, year = _DATE_LEFT_OUT.match(text, m.end()), _YEAR_NOT_READ.search(text[:m.start()])
        if aside or year:
            return text[year.start() if year else m.start():aside.end() if aside else m.end()].strip()
    holiday = _holiday(text)
    for m in list(_DAY_OF_MONTH.finditer(text)) + ([holiday] if holiday else []):
        aside = _NOT_THAT_DAY.match(text, m.end())
        start = _A_START.search(text[:m.start()])
        if not aside and not start:
            aside = re.compile(r"\s*까지").match(text, m.end())
        if aside:
            return text[m.start():aside.end()].strip()
        before = _NOT_FROM_IT.search(text[:m.start()])
        if before:
            return text[before.start():m.end()].strip()
    if holiday:
        head = text[:holiday.start()]
        year = _ITS_YEAR.search(head)
        if year and year["this"]:
            month, day = _HOLIDAYS[re.sub(r"\s+", "", holiday["day"]).lower()]
            past = min((today - dt.date(y, month, day)).days for y in (today.year, today.year - 1) if dt.date(y, month, day) <= today)
            if past > 60:
                return text[year.start():holiday.end()].strip()          # the one to come, or the one past: not told by the word
        elif year and year["other"] or _BARE_YEAR.search(head) or _BARE_YEAR.search(text[holiday.end():]) or not (year and year["read"]) and (_YEAR_WORD.search(text) or re.search(r"\d{4}\s*년", text)):
            return text[year.start() if year else holiday.start():holiday.end()].strip()
    return ""


def dated(request: str, now: Optional[int] = None) -> str:
    text = request or ""
    if len(text) > 300 or not (_DAY_OF_MONTH.search(text) or _ONE_WHOLE_MONTH.search(text) or _HOLIDAY.search(text)):
        return request
    if _DAY_OF_MONTH.search(text):
        read = _read_window(in_digits(text), now, 24)[2]
        if not read.startswith("기본 ") and _DAY_OF_MONTH.search(read):
            return request                                  # "지난달 20일 이후", "11월 20일부터 이번 달 30일까지": read as it stands
    today = dt.datetime.fromtimestamp((now if now is not None else now_ms()) / 1000, tz=KST).date()
    month = _ONE_WHOLE_MONTH.sub(lambda m: m["month"], text)

    def day(m: "re.Match[str]") -> str:
        word = re.sub(r"\s+", "", m["rel"])
        back = {"지지난달": 2, "저저번달": 2, "지난달": 1, "저번달": 1, "전월": 1, "다음달": -1}.get(word, 0)
        at = today.year * 12 + today.month - 1 - back
        try:
            said = dt.date(at // 12, at % 12 + 1, int(m["d"]))
        except ValueError:
            return m[0]
        # The year only where it is another one: "12월 30일부터" in January is read as that day alone.
        return m[0] if said > today else f"{f'{said.year}년 ' if said.year != today.year else ''}{said.month}월 {said.day}일"

    def holiday(m: "re.Match[str]") -> str:
        month_, day_ = _HOLIDAYS[re.sub(r"\s+", "", m["day"]).lower()]
        year = "" if (month_, day_) <= (today.month, today.day) or _YEAR_WORD.search(text) or re.search(r"\d{4}\s*년", text) else f"{today.year - 1}년 "
        return f"{year}{month_}월 {day_}일"
    out = month if len(_ONE_WHOLE_MONTH.findall(text)) == 1 else text
    if not _YEAR_WORD.search(out):
        out = _DAY_OF_MONTH.sub(day, out)
    one = _holiday(out)
    return re.sub(r"이번\s*$", "", out[:one.start()]) + holiday(one) + out[one.end():] if one else out


def undated(request: str) -> str:
    """The day the sentence says that `dated` could not write as a date: to come, in no calendar, or with a date of its own each year."""
    m = _DAY_OF_MONTH.search(request or "") or _NO_DATE.search(request or "") if len(request or "") <= 300 else None
    return "" if m is None or len(_QUOTE.findall(request[:m.start()])) % 2 else m[0].strip()


def parse_window(request: str, now: Optional[int] = None,
                 default_hours: int = 24) -> Tuple[int, int, str]:
    """(start ms, end ms, how it was read)."""
    now = now if now is not None else now_ms()
    today = dt.datetime.fromtimestamp(now / 1000, tz=KST).date()
    aside = _day_not_read(request or "", today)
    if aside:
        holiday = _holiday(request)
        turn = _HOLIDAY_ASIDE.match(request, holiday.end()) if holiday else None
        rest = f"{request[:holiday.start()]} {request[turn.end():]}" if holiday and turn and not _ITS_YEAR.search(request[:holiday.start()]) else ""      # "작년 크리스마스 말고 11월 20일": of which year the date is, is not told
        if rest:
            # "크리스마스 말고 어제 오류": the time that is left is the one asked of.
            a, b, how = parse_window(rest, now, default_hours)
            if not _default((a, b, how)):
                month, of = _HOLIDAYS[re.sub(r"\s+", "", holiday["day"]).lower()]
                there = any(a < _ms(dt.datetime(y, month, of, tzinfo=KST)) + DAY and _ms(dt.datetime(y, month, of, tzinfo=KST)) < b for y in (today.year - 1, today.year))
                compared = turn["how"] in ("대비", "보다")
                said = request[holiday.start():turn.end()].strip()
                return a, b, how + (f"; '{said}' 은(는) 비교하지 않음" if compared else f"; '{said}' 은(는) 적용하지 않음(not left out)" if there else "")
        return now - default_hours * 3600 * 1000, now, f"기본 {default_hours}시간(default); '{aside}' 은(는) 읽지 못함(not read)"
    said, request = request or "", dated(request, now)
    left = undated(request)
    day = _holiday(said) if left == "" and request != said and len(said) <= 300 else None
    if left and _DAY_OF_MONTH.search(left):
        read = _read_window(in_digits(request), now, default_hours)
        if not _default(read) and _DAY_OF_MONTH.search(read[2]):
            return read
        return now - default_hours * 3600 * 1000, now, f"기본 {default_hours}시간(default); '{left}' 은(는) 읽지 못함(not read)"      # its "30일" is no length
    a, b, how = _read_window(in_digits(request), now, default_hours)
    one = day or (_DAY_OF_MONTH.search(said) if request != said and len(said) <= 300 else None)
    if one and how == "그날 하루" and (_ENDS_THERE.match(said, one.end()) or _ANOTHER_DAY.search(f"{said[:one.start()]} {said[one.end():]}")):
        # The one day alone was read of "지난달 20일이랑 21일", "크리스마스와 어제 비교".
        return now - default_hours * 3600 * 1000, now, f"기본 {default_hours}시간(default); '{one[0].strip()}' 은(는) 읽지 못함(not read)"
    part = _PART_ALONE.match(said[one.end():].lstrip("에의 ")) if one and how == "그날 하루" else None
    if how == "그날 하루":
        for m in _A_DATE.finditer(request):
            end = _ONLY_AN_END.match(request, m.end())
            if end:                                         # with a start too ("배포부터 11월 20일까지"): it was not read, or how would be the stretch
                return now - default_hours * 3600 * 1000, now, f"기본 {default_hours}시간(default); '{request[m.start():end.end()].strip()}' 은(는) 읽지 못함(not read)"
    if day and not how.startswith("기본 "):
        # Which day was read, for the reader and for the gateway (backends.logs_reads_period); the year where it is another one.
        month, of = _HOLIDAYS[re.sub(r"\s+", "", day["day"]).lower()]
        year = re.search(rf"(\d{{4}})년 {month}월 {of}일", request)
        its = int(year[1]) if year else today.year - 1 if re.search(r"작년|지난해", said[:day.start()]) else today.year
        shown = f"{day['day']}({f'{its}년 ' if its != today.year else ''}{month}월 {of}일)"
        written = re.search(rf"(?:\d{{4}}년\s*|작년\s*|지난해\s*|올해\s*|금년\s*)?{month}월 {of}일", how)
        how = f"{shown} 하루" if how == "그날 하루" else how.replace(written[0], shown, 1) if written else f"{how}; {shown}"
    if part:
        how += f"; '{part[0]}' 은(는) 몇 시인지 읽지 못함"                        # "크리스마스 밤": all of that day, as "월요일 밤"
    if how == f"기본 {default_hours}시간(default)":
        whole = _calendar_month(request, now)
        if whole:
            return whole
        # Of a sentence with two times, which is asked of is not judged (_learnt): it is read, and said, as before.
        unread = (_MONTH_WORD.search(request or "") or _YEAR_WORD.search(request or "")) if len(request or "") <= 300 and len(phrases.phrases(request)) < 2 else None
        if left or unread:
            how += f"; '{left or unread[0].strip()}' 은(는) 읽지 못함(not read)"
    quarter = _QUARTER.search(request or "") if how.startswith("기본 ") or how == "지난 1시간" else None
    return a, b, how + (f"; '{quarter[0].strip()}' 은(는) 읽지 못함(quarter not read)" if quarter else "")


def _read_window(request: str, now: Optional[int], default_hours: int) -> Tuple[int, int, str]:
    end = now if now is not None else now_ms()
    part = _part_or_weekend(request, end)
    if part:
        return part
    request = _slash_day(_work_left_out(request or ""), end)
    text, learnt = _learnt(request, end)
    return _parsed(text, end, default_hours) if learnt else timewin_before.parse_window(request, end, default_hours)


def _parsed(request: str, end: int, default_hours: int) -> Tuple[int, int, str]:
    at = dt.datetime.fromtimestamp(end / 1000, tz=KST)
    request = weekuntil.without_deadline(_hour_to_now(_next_day_dated(_spelled(request), at), at), at)
    business = _business(" ".join((request or "").split()))[1]
    if business:
        a, b, how = _parsed(business, end, default_hours)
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
        a, b, how = _window(points.rest if points else _weekday_dated(request, at), end, default_hours)
    except OverflowError:                                               # "9999-12-31": no calendar holds the day after
        a, b, how = end - default_hours * 3600 * 1000, end, f"기본 {default_hours}시간(default); 말한 날짜는 읽지 못함"
    whole = weekuntil.clocked(request, at)
    if whole and whole.cut and a < end < b:                             # "어제 9시부터 오늘 18시까지"
        b, how = end, how + "; 끝은 아직 오지 않아 지금까지만 읽음"
    elif how.startswith("어젯밤(") and a < end < b:                     # asked at three in the morning, its end was written as a nine o'clock to come
        b, how = end, how + "; 끝은 아직 오지 않아 지금까지만 읽음"
    elif how == "그 시간대" and a < end < b and not _ONE_DAY.search(re.sub(r"어젯밤|지난밤", " ", request or "")):          # "9시부터 18시까지" at ten, "간밤 10시부터 2시까지" at 00:15: the hours still running
        b, how = end, how + "; 끝은 아직 오지 않아 지금까지만 읽음"
    part = _PART_ALONE.search(request or "") if how == "그날 하루" and _SOLE_WEEKDAY.search(request or "") else None
    if part:
        how += f"; '{part[0]}' 은(는) 몇 시인지 읽지 못함"                        # "월요일 밤": all of that day
    weekdays = re.search(r"(?<![가-힣])(?:평일|주중)(?![가-힣]*\s*(?:빼|제외|말고))", request or "")
    if weekdays:
        how += f"; '{weekdays[0]}' 은(는) 거르지 않음"
    night = not _clocked(request or "") and (_NIGHT.search(request or "") or _LATE_NIGHT.search(request or "") or _OFF_BUSINESS.search(request or ""))
    if night:
        how += f"; '{night[0].strip()}' 은(는) 거르지 않음"
    day = (_SOLE_WEEKDAY.search(request or "") or _EN_ALONE.search(request or "")) if how.startswith("기본 ") and not said else None
    if day:
        how += f"; '{day[0].strip()}' 은(는) 읽지 못함"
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


# Device, protocol and product words that look like a host name but are not
# one: "vmnic0", "Ethernet12", "XCC3", "Tier-0", "VCF9", "TLS1.2", "AS65001".
_NOT_A_HOST = re.compile(
    r"(vmnic|vmk|vmhba|vmxnet|nvme|ethernet|et|eth|ens|eno|port-channel|po|xcc|imm|tier-?|t|vcf|"
    r"tls|ssl|as|vlan|gen|pcie|x|v|ipv|sr|l|h|a|top|fqx\w*|xid|raid|vsan|esa|osa|ddr|gpu|cpu)"
    r"-?\d[\d.]*[a-z]?")
# Driver names: "지난 1시간 i40en 링크 다운 로그" searched hostname i40en, said
# 0 lines and pointed at syslog forwarding (QA 2026-10-16). A driver prints
# its own name in every line it writes (vmkernel: i40en: vmnic2: Link is
# Down), so the name is a phrase to find in the text (tech_terms). Ones
# without a digit (ixgben, lpfc ...) never read as a host, but are listed so
# that they are still searched as text.
_DRIVER = re.compile(
    r"i40en|i40e|icen|ixgben?|e1000e?|igbn|nmlx\d+(?:_\w+)?|mlx\d+\w*|bnxtnet|bnxtroce|nvmxnet\d|"
    r"lpfc|qlnativefc|qla\d+\w*|nvme_pcie|vmw_ahci|vmw_pvscsi|pvscsi|iavmd|ntg3|nenic|nfnic|"
    r"elxnet|lsi_mr3|lsi_msgpt3\d?|smartpqi")
# Words that only look like a host name (k8s, log4j, sha256, vsphere8). They
# are not hosts, but not body phrases either: the line about them rarely
# carries the word itself -- a required "sha256" narrowed "vCenter sha256
# 인증서 오류 로그" to nothing (QA round 2, 2026-10-16). NTP is not here:
# "ntp01" is an NTP server's host name, and a bare "ntp" has no digit, so it
# never reads as one; required as text it lost every ntpd/chronyd line.
_NAME_LIKE = re.compile(r"k8s|k3s|log4j\d?|sha\d+|md5|vsphere\d+|p2v|v2v|w2k\d+")
# A file name or a version is not a host: vmkernel.log, vpxd.cfg, 8.0.2, tls1.2.
_FILE_EXT = re.compile(r"log|conf|cfg|json|ya?ml|xml|ini|txt|csv|gz|tgz|zip|tar|bak|sh|py|"
                       r"ova|ovf|iso|vmx|vmdk|crt|pem|key|csr|out|err|html?")
# One token of a name: the lookahead also refuses "." followed by more of a
# name, so "ntp01" is never taken out of "ntp01.rainbow.lab" (QA round 2).
_END = r"(?![a-z0-9_-]|\.[a-z0-9])"


def tech_terms(request: str) -> Tuple[str, ...]:
    """Driver names, event IDs and vendor domains in the sentence, to be
    searched in the log text."""
    low = (request or "").lower()
    host = object_name(request)
    words = re.findall(r"(?<![a-z0-9_.-])([a-z][a-z0-9_]*)" + _END, low)
    # The host the sentence names is searched as the host; also wanting it in
    # the text would keep only lines that print their own name.
    out = [w for w in words if _DRIVER.fullmatch(w) and w != host and not host.startswith(w + ".")]
    # An event ID or a vendor domain is printed in the line itself (vobd:
    # esx.problem.storage.connectivity.lost: ..., lcm: Failed to connect to
    # depot.broadcom.com), on whichever host hit it -- so it is the phrase to
    # find, read on every host (QA round 3, 2026-10-16).
    # Same rule as for drivers: the named host is never also a required phrase
    # ("esx.corp.local 로그" wanted its own name in the text, final review).
    out += [w for w in _dotted(low) if (_EVENT_ID.fullmatch(w) or _vendor_domain(w)) and w != host]
    return tuple(dict.fromkeys(out))


def _dotted(low: str):
    """Dotted words (a.b.c), not taken out of a longer name or an e-mail
    address: after '@' is the user's domain, not a host or a phrase."""
    return re.findall(r"(?<![a-z0-9_.@-])([a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)+)(?![a-z0-9_-])", low)


# First labels of names written in a dotted namespace, not DNS: vCenter/ESXi
# event IDs (esx.problem.*, vob.*, vprob.*, vim.fault.*), Java and vAPI names
# (java.lang.*, com.vmware.*), config keys (config.vpxd.*) and service names
# (applmgmt.service.status). Without a digit in the first label, the old rule
# read "esx.problem.storage.connectivity.lost" as a host, searched that
# hostname, found 0 lines and blamed syslog forwarding (QA round 3).
_NAMESPACE = frozenset((
    "esx", "vob", "vobd", "vprob", "vim", "vmware", "vapi", "vpxd", "hostd", "vmkernel", "vmfs",
    "config", "applmgmt", "vami", "lcm", "psod", "nsx", "vc", "vsan", "cis", "sso"))
# Reverse-DNS namespaces: never the start of a host name.
_REVERSE_DNS = frozenset(("com", "org", "net", "io", "java", "javax"))
# A namespace word may still start a real FQDN (nsx.corp.local, vc.rainbow.lab
# are plausible appliance names); a DNS suffix as the last label tells them
# apart -- no event ID or config key ends in "local" or "lab".
_DNS_SUFFIX = frozenset((
    "local", "lab", "labs", "lan", "corp", "internal", "intranet", "intra", "home", "arpa", "test",
    "example", "localdomain", "domain", "private", "com", "net", "org", "io", "kr", "jp", "us", "uk",
    "de", "cn"))
# Vendor and update sites: an operator asks "depot.broadcom.com 연결 실패" about
# the URL the lines carry, never about a host that sends syslog.
_VENDOR_DOMAINS = ("broadcom.com", "vmware.com", "vmware.org", "vmware.net", "nvidia.com",
                   "lenovo.com", "microsoft.com", "windowsupdate.com", "redhat.com", "ubuntu.com",
                   "photonos.org", "github.com", "docker.io", "docker.com")
# Dotted IDs that are printed verbatim in the log text: event IDs and Java
# throwables. Config keys and service names are not here: the line about them
# rarely spells the key, and a required phrase would narrow to nothing (as
# "sha256" did, see _NAME_LIKE).
_EVENT_ID = re.compile(r"(?:esx|vob|vprob)\.[a-z0-9_.-]+|(?:vmware\.)?vim\.fault\.[a-z0-9_]+"
                       r"|(?:java|javax)\.[a-z0-9_.]*(?:error|exception)")


def _vendor_domain(word: str) -> bool:
    return any(word == d or word.endswith("." + d) for d in _VENDOR_DOMAINS)


def _host_like(word: str) -> bool:
    labels = word.split(".")
    if re.search(r"\d", labels[0]):
        # esx08, ks-nsx9-edge-01, esx08.rainbow.lab -- unless a device,
        # protocol, driver or product word (vmnic0, TLS1.2, i40en, VCF9).
        return not (_NOT_A_HOST.fullmatch(word) or _DRIVER.fullmatch(word) or _NAME_LIKE.fullmatch(word)
                    or re.fullmatch(r"[a-z]\d", word))
    # No digit in the first label: a host only as an FQDN (vcsa.corp.local,
    # nsx-mgr.corp.local). "vcsa.corp.local 로그 보여줘" read every host (QA
    # round 2). Two dots, a letters-only last label, not a file name, not a
    # dotted namespace name (event ID, Java class, config key) and not a
    # vendor site (see _NAMESPACE, _VENDOR_DOMAINS).
    if labels[0] in _REVERSE_DNS or _vendor_domain(word):
        return False
    if labels[0] in _NAMESPACE and labels[-1] not in _DNS_SUFFIX:
        return False
    return (len(labels) >= 3 and re.fullmatch(r"[a-z]{2,}", labels[-1]) is not None
            and not _FILE_EXT.fullmatch(labels[-1])
            and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", x) for x in labels))


def object_name(request: str) -> str:
    """A host-like name in the sentence (esx08, ks-nsx9-edge-01, vc01.lab.local,
    vcsa.corp.local, 10.0.0.15). Pure: the gateway calls it too, to tell
    whether a cause question names a target."""
    low = (request or "").lower()
    ip = re.search(r"(?<![\d.])((?:\d{1,3}\.){3}\d{1,3})(?![\d.])", low)
    if ip:
        return ip.group(1)
    # ASCII boundaries, not \w: Hangul is \w, so "esx09의 로그" found no name and
    # the search ran over every host (lab 2026-10-16).
    for m in re.finditer(r"(?<![a-z0-9_.-])([a-z][a-z0-9-]*(?:\.[a-z0-9-]+)*)(?![a-z0-9_-])", low):
        word = m.group(1)
        if re.fullmatch(r"(?:utc|gmt)(?:-?\d{1,2})?", word) and re.search(r"(?:\d\s*시(?:\s*까지)?|:\d\d|[ap]m|어제|오늘|그제|\d\s*일)\s*\(?$", low[:m.start()]):              # "어제 9시~10시 GMT-5": a zone, looked for as a host
            continue
        # administrator@corp.example.local: the account's SSO/AD domain, not a
        # host. Only a digit-free dotted name -- root@esx08 still names esx08.
        if m.start() and low[m.start() - 1] == "@" and "." in word and not re.search(r"\d", word.split(".")[0]):
            continue
        if _host_like(word):
            return word
    return ""
