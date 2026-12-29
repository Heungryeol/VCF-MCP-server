"""What a snapshot question picks and in what order ("가장 오래된 스냅샷 3개", "어제 만든 스냅샷"; QA of #1206).

Both were answered with the first rows by name: the three "oldest" were made today, a month and two months ago, and nothing said
that the order or the period had not been read.

An allow-list of the **whole** sentence (docs/KOREAN-PHRASING-CHECKLIST.md): the period, the order, the snapshots and the words of a
list question, and nothing else. "오래된 VM 의 스냅샷" and "9월에 만든 VM 스냅샷" say it of the VM, "어제 만든 스냅샷 말고" turns it down: those
keep the list they had, and the answer says which words were not applied.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from . import weekspan, weekuntil
from .pointing import NOT_NARROWED
from .vmotion_tasks import _COUNTED_DAYS, _DAY_BEFORE, _TODAY, _YESTERDAY, _day_span

Row = Dict[str, Any]
OLD, NEW = "old", "new"
SORTED = {OLD: "생성 시각이 오래된 순", NEW: "생성 시각이 최근인 순"}


class Stamp(str):
    """The creation time as the table shows it, with the moment itself. The text stops at the minute, and two snapshots of one minute
    have an order; a column of its own would have to be taken out again at every place that reads these rows."""
    at: Optional[datetime] = None

    @classmethod
    def of(cls, text: str, at: Any) -> "Stamp":
        out = cls(text)
        if isinstance(at, datetime):
            out.at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)      # pyVmomi's naive values are UTC (_local_stamp)
        return out


class ByCount(NamedTuple):
    """The VMs with so many snapshots: "스냅샷 없는 VM" 0~0, "스냅샷 2개 이상인 VM" 2 and up, "스냅샷 많은 VM" 1 and up."""
    low: int
    high: Optional[int]
    said: str                                   # "스냅샷이 2개 이상인 VM"
    number: int = 0                             # the number said, which is no number of rows


class Asked(NamedTuple):
    start: Optional[datetime] = None            # from here on
    end: Optional[datetime] = None              # and before here
    min_days: Optional[int] = None              # or at least this old
    said: str = ""                              # the period as the answer says it
    order: str = ""                             # OLD, NEW
    unread: Tuple[str, ...] = ()                # the words of a period or an order that were not applied
    of_vms: bool = False                        # "스냅샷이 가장 오래된 VM": rows are snapshots, and one VM may have several
    vms: Optional["ByCount"] = None             # the VMs by how many they have; the rows are VMs then

    @property
    def picks(self) -> bool:
        return bool(self.said)

    @property
    def aged(self) -> bool:
        """Picked by how old they are, not by a stretch of the calendar."""
        return self.said.startswith("만든 지")


_SNAP = r"(?:스냅\s*[샷샵]|스냅(?![가-힣])|snapshots?)(?:들)?"
_ON_OFF = r"(?:전원\s*(?:이\s*)?)?(?:꺼진|켜진|꺼져\s*있는|켜져\s*있는)"            # tools.power_filter reads it
_VM = r"(?:vms?(?![a-z])|가상\s*머신)(?:들)?"
# VM before the snapshots only where the sentence starts with it: after a period or "오래된" those words are the VM's.
_LEAD = re.compile(rf"^\s*(?:(?:전체|모든)\s*)?(?:{_ON_OFF}\s*)?{_VM}\s*(?:의|에서?|중에?서?)?\s*(?={_SNAP}|(?:가장|제일)|\S.*{_SNAP})", re.I)
_LEAD_IN = re.compile(rf"^\s*(?:(?:전체|모든)\s*)?(?:{_ON_OFF}\s*)?{_VM}\s*(?:의|에서?|중에?서?)?\s*", re.I)
_VMS_WITH = re.compile(rf"(?P<snap>{_SNAP})(?:이|가|을|를)?\s*(?:있는|가진|가지고\s*있는|보유한|남아\s*있는)\s*(?:{_ON_OFF}\s*)?{_VM}", re.I)

_MADE = re.compile(r"(?:만든|만들어진|만들었던|만들어졌던|생성된|생성한|생성했던|생성됐던|찍은|찍힌|찍었던|작성된|작성한)(?:\s*지)?"
                   r"|(?<![a-z])(?:created|taken|made)(?![a-z])", re.I)
_LIST = re.compile(
    # "가장 오래된 스냅샷 언제 만들었어?", "며칠 됐어?": the two columns every row has. Before the bare "언제" below, which would leave their verb.
    r"언제\s*(?:만든|찍은|생성(?:된|한))\s*(?:거|것)(?:야|예요|인가요|인지|지)|언제\s*(?:만들(?:었|어졌)|찍(?:었|혔)|생성(?:했|됐|되었))(?:어요?|나요?|는지|습니까|지)?"
    r"|(?:만든|만들어진|생성된|생성한|찍은)?\s*(?:지\s*)?(?:며칠|몇\s*(?:일|달|개월)|얼마나?)\s*(?:이나\s*)?(?:됐|되었|지났|된\s*거)(?:어요?|나요?|는지|습니까|지|야|예요)?"
    r"|목록|리스트|현황|(?:이름|생성일|생성\s*시각|생성\s*날짜|날짜)(?:\s*(?:이?랑|과|와|도))?|정렬(?:해서|해|한)?|(?:몇\s*(?:개|대|건)|개수)(?:야|예요|인가요|인지|나)?"
    r"|(?:상위|하위|top)?\s*(?<![\w./-])\d{1,3}\s*(?:개|건|대)(?!월)(?:씩|만)?|(?<![\w./-])\d{1,3}(?=\s*snapshots?)"
    r"|있(?:어요?|나요?|는지|습니까|을까요?)|없(?:어요?|나요?|는지|습니까)|(?:뭐|무엇|언제|어떤\s*(?:것|거))(?:야|예요|인가요|인지|지)?|어떤|무슨"
    r"|(?:조회|확인|정리)해|(?:보여|알려|뽑아|찾아)?\s*(?:줘요?|주세요|줄래요?)|보여|조회|확인|(?<![가-힣])(?:것|거|게|건)(?:들|만)?|중(?:에서?)?|혹시|하나"
    r"|(?<![a-z])(?:list|show|get|which|what|how\s+many|are|there|any|me|the|all|of|is|were|was|in|on|vcenter|please|by|date|sort(?:ed)?)(?![a-z])", re.I)
_FILL = re.compile(r"전체|모든|모두|전부|좀|만|[과와의을를은는이가도에로]|[\s?.!,~·]+")

_NTH = r"(?:순서?(?:대로|으로|로)?|것\s*부터|거\s*부터|부터)"
_ORDERS = (
    (OLD, re.compile(rf"(?:(?:가장|제일)\s*)?오래된(?:\s*{_NTH})?|경과(?:일|\s*일수)?\s*(?:가|이)?\s*(?:많은|큰|긴)\s*{_NTH}"
                     rf"|(?:생성\s*(?:일|시각|날짜)|날짜)\s*(?:오름차순|순서?(?:대로|로)?)(?:으로)?"
                     rf"|(?:만든|만들어진|생성된?|생성한|찍은)\s*순(?!간)(?:서?(?:대로|으로|로)?)|나이\s*(?:가\s*)?(?:많은\s*)?순(?:서?(?:대로|으로|로)?)|(?<![a-z])oldest(?:\s+first)?(?![a-z])", re.I)),
    (NEW, re.compile(rf"(?:(?:가장|제일)\s*)?(?:최근|최신|마지막)(?:에|으로|의)?(?:\s*(?:만든|생성된|생성한|찍은)\s*{_NTH}|\s*{_NTH})?"
                     rf"|경과(?:일|\s*일수)?\s*(?:가|이)?\s*(?:적은|작은|짧은)\s*{_NTH}|(?:생성\s*(?:일|시각|날짜)|날짜)\s*(?:내림차순|역순)(?:으로)?|나이\s*(?:가\s*)?(?:적은|어린)\s*순(?:서?(?:대로|으로|로)?)"
                     r"|(?<![a-z])(?:newest|latest|most\s+recent)(?:\s+first)?(?![a-z])", re.I)),
)
# A direction no order above took ("오래되지 않은", "예전 것부터"): said not to be applied.
_ORDER_SAID = re.compile(r"오래(?:된|되지|됐)|최신|최근|마지막|(?:(?:이름|크기|용량|상태|전원)\s*|[가-힣]+)순(?=\s|$|으로|서|대로|[.?!])|(?<![a-z])(?:oldest|newest|latest|recent)(?![a-z])", re.I)
# Conditions this list has no answer for ("용량 큰 스냅샷": vCenter gives a snapshot no size), said not to be applied.
_OTHER_SAID = re.compile(r"\d+\s*개\s*(?:이상|이하|초과|미만|넘는)|여러\s*개|(?:용량|크기|사이즈)(?:이|가|을|를)?(?:\s*(?:가장|제일|많이))?(?:\s*(?:큰|작은|많은|적은|차지하는))?"
                         r"|(?:(?:가장|제일)\s*)?(?:많은|적은|큰|작은)(?![가-힣])|없는(?!지)|(?<!빠짐)(?<!틀림)없이|없음|미보유|(?<!동)안\s*(?:찍은|찍힌|만든)|(?<![a-z])(?:without|largest|biggest|smallest)(?![a-z])", re.I)

_UNIT = {"시간": 1 / 24, "일": 1, "주": 7, "주일": 7, "개월": 30, "달": 30, "년": 365,
         "hour": 1 / 24, "day": 1, "week": 7, "month": 30, "year": 365}
_FEW = {"한": 1, "두": 2, "세": 3, "석": 3, "네": 4}
_COUNTED = dict(_COUNTED_DAYS, 일주일=7, 반년=182)
# Three or four digits before "년" are a year of the calendar: "지난 2025년에 만든" was the last 2,025 years, and every snapshot was in it.
_LENGTH = (rf"(?:(?<![\d.])(?!\d{{3,4}}\s*년)(?P<n>\d{{1,4}})\s*(?P<unit>시간|일|주일|주|개월|달|년|(?:hour|day|week|month|year)s?)|(?P<few>한|두|세|석|네)\s*(?P<funit>시간|주|달|개월|해)"
           rf"|(?P<word>{'|'.join(_COUNTED)}))")
# What a snapshot of some age is said to have been until now: "30일 이상 방치된", "30일 넘게 안 지운".
_KEPT = r"(?:(?:그대로\s*)?(?:방치|유지|보관|보존)\s*(?:된|한|돼\s*있는|되어\s*있는|하고\s*있는|중인)|(?:그대로\s*)?남아\s*있는|그대로\s*(?:둔|있는)|안\s*(?:지운|지워진|삭제한|삭제된)|(?:삭제|정리)\s*안\s*(?:한|된)|(?:지우|삭제하|삭제되)지\s*않은)"
_RECENT = re.compile(rf"(?:(?:최근|지난|과거|(?:(?:in|within|over|during)\s+)?(?:the\s+)?(?:last|past))\s*{_LENGTH}(?!\s*(?:전|이상|넘|된|이전|지난))"
                     r"\s*(?:이내|안|내|동안|사이|간)?(?:에|의)?)", re.I)
_WITHIN = re.compile(rf"{_LENGTH}\s*(?:(?:이|도|가)?\s*안\s*(?:된|지난|넘은)|(?:이내|이하|미만)(?:인|\s*된)?|안|(?:이|도|가)?\s*(?:되|지나|넘)지\s*않은)(?:에|의)?"
                     # "not older than 3 days": the way round "older than" is, one word earlier.
                     rf"|(?:(?:no|not)\s+older|newer|younger|less|no\s+more)\s+than\s+{_LENGTH.replace('?P<', '?P<w')}(?:\s+old)?", re.I)
# "3일 전부터", "3일 전 이후", "3일간": up to now. They were read as at least three days old, the other way round.
_SINCE = re.compile(rf"{_LENGTH}\s*(?:전\s*(?:부터|이후|이래)(?:에|로)?(?:\s*(?:오늘|금일|지금|현재)\s*까지)?|(?:간|동안)(?:에)?(?!\s*(?:에|{_KEPT})))", re.I)
_OLDER = re.compile(rf"(?:older\s+than\s+)?{_LENGTH}\s*(?:이|가|도|을|를)?\s*(?:(?:이상|초과|넘게)(?:\s*(?:된|지난|오래된|경과(?:한|된)?))?|보다\s*(?:더\s*)?오래(?:된|\s*전(?:에)?)|넘은|지난|지났는데|된|경과(?:한|된)?"
                    rf"|이전(?:에)?|(?P<ago>전)(?!\s*(?:부터|이후|이래|이내|기준))(?:에|까지)?|(?:간|동안|째)(?=\s*{_KEPT})|or\s+older|(?P<ago_en>ago)|old)(?:\s*{_KEPT})?"
                    rf"|older\s+than\s+{_LENGTH.replace('?P<', '?P<o')}", re.I)
_BETWEEN = re.compile(rf"{_LENGTH}\s*(?:(?:이상|초과|넘고|지나고)(?:\s*(?:된|지난|이고|이면서|되고))?\s*,?|에서|부터|[~∼〜-])\s*{_LENGTH.replace('?P<', '?P<o')}"
                      r"\s*(?P<to>이하|미만|이내|(?:까지\s*)?사이|까지)(?:의|인|에|\s*된)?", re.I)
_ONWARD = r"(?P<on>\s*(?:부터|이후|이래)(?:에|로)?(?:\s*(?:오늘|금일|지금|현재)\s*까지)?)"
_AFTER = rf"(?:{_ONWARD}|(?P<before>\s*(?:이전|전)(?:에)?)|(?P<until>\s*까지))?"
_PAST = r"(?:(?:지난|과거)\s*)?"
_DATE = re.compile(rf"(?:{_PAST}(?P<y>\d{{4}})\s*년\s*|(?P<ly>작년|지난해)\s*)?(?<!\d)(?P<m>\d{{1,2}})\s*월\s*(?P<d>\d{{1,2}})\s*일{_AFTER}"
                   rf"|(?<![\d.])(?P<iy>\d{{4}})\s*[-./]\s*(?P<im>\d{{1,2}})\s*[-./]\s*(?P<id>\d{{1,2}})(?![\d])\.?{_AFTER.replace('?P<', '?P<i')}", re.I)
_MONTH = re.compile(rf"(?:{_PAST}(?P<y>\d{{4}})\s*년\s*|(?P<ly>작년|지난해)\s*|(?P<past>지난)\s*)?(?<!\d)(?P<m>\d{{1,2}})\s*월(?!요일)(?:\s*(?:달|중))?{_AFTER}", re.I)
_NAMED = re.compile(rf"(?:(?P<month>지난\s*달|저번\s*달|전월|이번\s*달|금월|last\s+month|this\s+month)|{_PAST}(?P<year>작년|지난해|올해|금년|last\s+year|this\s+year|(?<!\d)\d{{4}}\s*년(?!\s*\d)))"
                    rf"(?:\s*(?:중|한\s*해))?{_AFTER}", re.I)
_WEEK = re.compile(rf"(?:{weekspan._LAST}|{weekspan._THIS}){_AFTER}", re.I)
_DAY = re.compile(rf"(?P<day>{_DAY_BEFORE}|{_YESTERDAY}|{_TODAY}){_AFTER}", re.I)
# "30일 넘은 스냅샷 지워도 돼?": an age was read in any sentence before this file, and still is where a word says that it is one
# (_OLDER, "3일 전" aside), and not where the sentence turns it down.
_TURNED_DOWN = re.compile(r"말고|빼고|제외|아[니닌]|않|(?<![가-힣])안\s|(?<![a-z])(?:not|except|without|excluding)(?![a-z])", re.I)
# Words of time no reader above took: the list says that they were not applied.
_TIME_SAID = re.compile(
    r"(?:지난|저번|이번|다음|지지난)\s*(?:주말?|달|분기|해|번)|\d{4}\s*년(?:\s*\d{1,2}\s*월)?|\d{1,2}\s*월(?:\s*\d{1,2}\s*일|\s*(?:초|중순|말))?|\d{4}\s*[-./]\s*\d{1,2}(?:\s*[-./]\s*\d{1,2})?|(?<![\d.])\d{1,2}\.\d{1,2}(?![\d.]*\d)|\d{1,2}/\d{1,2}(?!\d)"
    r"|[월화수목금토일]요일|주말|평일|월초|월말|연초|연말|(?:\d\s*)?분기|상반기|하반기|올해|금년|작년|지난해|재작년|어제|엊?그제|그저께|오늘|금일|금주|어젯밤|간밤"
    r"|새벽|오전|오후|아침|저녁|정오|자정|(?<!\d)\d{1,2}\s*시(?!간)|\d+\s*(?:분|시간|일|주일?|개월|달|년)(?![가-힣]*\s*버전)|(?:한|두|세|몇)\s*(?:시간|주|달|해)"
    r"|" + "|".join(_COUNTED) + r"|방금|아까|요즘|(?:봄|여름|가을|겨울)(?=에|철)|(?<![a-z])(?:today|yesterday|(?:last|this|past)\s+\w+"
    r"|(?:january|february|march|april|june|july|august|september|october|november|december))(?![a-z])", re.I)


def _days(g: Dict[str, Optional[str]], pre: str = "") -> float:
    if g.get(pre + "word"):
        return _COUNTED[str(g[pre + "word"])]
    if g.get(pre + "few"):
        return _FEW[str(g[pre + "few"])] * _UNIT.get(str(g[pre + "funit"]), 365)
    return int(str(g[pre + "n"])) * _UNIT[str(g[pre + "unit"]).lower().rstrip("s")]


def _age_days(m: "re.Match[str]") -> int:
    g = m.groupdict()
    return int(_days(g, "o" if not (g["n"] or g["few"] or g["word"]) else ""))


_KO_UNIT = {"hour": "시간", "day": "일", "week": "주", "month": "개월", "year": "년"}


def _length_said(g: Dict[str, Optional[str]]) -> str:
    """"3일", "한 달", "일주일" -- the length alone: the words around it ("3일이 안 지난") do not go before a date."""
    if g.get("word"):
        return str(g["word"])
    if g.get("few"):
        return f"{g['few']} {g['funit']}"
    unit = str(g["unit"]).lower().rstrip("s")
    return f"{g['n']}{_KO_UNIT.get(unit, unit)}"


def _midnight(now: datetime, year: int, month: int, day: int = 1) -> datetime:
    return now.replace(year=year, month=month, day=day, hour=0, minute=0, second=0, microsecond=0, fold=0)


def _next_month(first: datetime) -> datetime:
    return first.replace(year=first.year + first.month // 12, month=first.month % 12 + 1)


_Span = Tuple[Optional[datetime], Optional[datetime]]


def _turned(g: Dict[str, Optional[str]], span: Tuple[datetime, datetime], now: datetime, pre: str = "") -> _Span:
    """The stretch itself, from it on, up to it, or through it."""
    if g.get(pre + "on"):
        return span[0], now
    if g.get(pre + "before"):
        return None, span[0]
    return (None, span[1]) if g.get(pre + "until") else span


def _calendar(text: str, now: datetime) -> Optional[Tuple["re.Match[str]", _Span]]:
    """A date, a month, a year, a week or a day of the calendar of `now`. A month still to come is last year's, as in "9월에 만든 VM"
    (vim_client._created_refine)."""
    m = _DATE.search(text)
    if m:
        g, pre = m.groupdict(), "i" if m.group("im") else ""
        month, day = int(g[pre + "m"]), int(g[pre + "d"])
        year = int(g[pre + "y"]) if g[pre + "y"] else now.year - 1 if g.get("ly") else now.year
        try:
            start = _midnight(now, year, month, day)
            if start > now and not g[pre + "y"] and not g.get("ly"):
                start = _midnight(now, year - 1, month, day)
        except ValueError:                                   # "9월 31일"
            return None
        return m, _turned(g, (start, start + timedelta(days=1)), now, pre)
    m = _MONTH.search(text)
    if m:
        month = int(m.group("m"))
        if not 1 <= month <= 12:
            return None
        year = int(m.group("y")) if m.group("y") else now.year - (
            1 if m.group("ly") or month > now.month or m.group("past") and month == now.month else 0)
        start = _midnight(now, year, month)
        return m, _turned(m.groupdict(), (start, _next_month(start)), now)
    m = _NAMED.search(text)
    if m:
        if m.group("month"):
            start = _midnight(now, now.year, now.month)
            if not re.match(r"이번|금월|this", m.group("month"), re.I):
                start = _midnight(now, now.year - (now.month == 1), (now.month - 2) % 12 + 1)
            return m, _turned(m.groupdict(), (start, _next_month(start)), now)
        said = m.group("year")
        year = int(said[:4]) if said[:4].isdigit() else now.year - bool(re.match(r"작년|지난해|last", said, re.I))
        return m, _turned(m.groupdict(), (_midnight(now, year, 1), _midnight(now, year + 1, 1)), now)
    m = _WEEK.search(text)
    if m:
        # The words alone: beside "부터" weekspan has turned the stretch already.
        span = weekspan.span(re.sub(r"\s*(?:부터|이후|이래|이전|전|까지).*$", "", m.group(0)), now)
        return (m, _turned(m.groupdict(), span, now)) if span and weekspan.kind(text) != weekspan.SEVEN else None
    m = _DAY.search(text)
    if m:
        day_ = _day_span(m.group("day"), now)
        return (m, _turned(m.groupdict(), (day_.start, day_.end), now)) if day_ else None
    return None


def _shown(when: datetime) -> str:
    return f"{when:%Y-%m-%d}" if not (when.hour or when.minute) else f"{when:%Y-%m-%d %H:%M}"


def _in_words(phrase: str, span: _Span, now: datetime) -> str:
    start, end = span
    phrase = re.sub(r"(?<=까지|부터)(?:에|로)$|(?<=[가-힣\d])(?:에|의)$", "", " ".join(phrase.split()))
    if start is None:
        return f"{phrase}({_shown(end)} 전)" if end else phrase
    if end is None or end >= now:
        return f"{phrase}({_shown(start)}부터)"
    last = end - timedelta(seconds=1)
    return f"{phrase}({_shown(start)})" if last.date() == start.date() and not start.hour else f"{phrase}({_shown(start)}~{last:%Y-%m-%d})"


def _back(now: datetime, days: float) -> datetime:
    return (now.astimezone(timezone.utc) - timedelta(days=days)).astimezone(now.tzinfo)


# "12/1 이전", "11/15부터 12/1까지": a month and a day only where a word of a date or the making follows, not "1/2" of something. The other: "90일 전 이전".
_SLASHED = re.compile(r"(?<![\w./-])(0?[1-9]|1[0-2])/(0?[1-9]|[12]\d|3[01])(?![\w./-]*[\d/])(?=\s*(?:이전|이후|이래|부터|까지|전(?![가-힣])|에(?![가-힣])|~|(?:만든|만들어진|생성된|생성한|찍은)))")
_AGO_AND_BEFORE = re.compile(rf"({_LENGTH})\s*전\s*(?=이전)", re.I)


def written_out(text: str) -> str:
    """A date and an age the readers below know, for two ways of writing them that they do not."""
    return _AGO_AND_BEFORE.sub(r"\1 ", _SLASHED.sub(lambda m: f"{int(m.group(1))}월 {int(m.group(2))}일", text))


def _period(text: str, now: datetime) -> Tuple[str, Asked]:
    """(the sentence without its period, what the period picks). A year or a length the calendar does not have ("9999년") is not read."""
    text = written_out(text)
    try:
        return _period_said(text, now)
    except (ValueError, OverflowError):
        return text, Asked()


def _period_said(text: str, now: datetime) -> Tuple[str, Asked]:
    m = _BETWEEN.search(text)
    if m:
        g = m.groupdict()
        young, old = _days(g), _days(g, "o")
        if young < old:
            if g["to"] != "미만" and _UNIT.get(str(g["ounit"]).lower().rstrip("s"), 1) >= 1 and g["ofunit"] != "시간":
                old += 1                                   # "14일 이하" holds the fifteenth day's hours: 14 days and 5 hours are 14 days old
            said = f"만든 지 {_length_said(g)} 이상 {_length_said({k[1:]: v for k, v in g.items() if k.startswith('o')})} {'미만' if g['to'] == '미만' else '이하'}인"
            return _cut(text, m), Asked(_back(now, old), _back(now, young), said=said)
    stretch = weekuntil.points(text, now)
    if stretch is not None and stretch.span and not stretch.unread:
        return stretch.rest, Asked(*stretch.span, said=_in_words(stretch.said, stretch.span, now))
    said = weekuntil.until(text, now)
    if said and said[1] and said[0] in text:
        return text.replace(said[0], " ", 1), Asked(*said[1], said=_in_words(said[0], said[1], now))
    if _DATE.search(text):
        # Before the lengths: "12월 1일 이전" was read as "1일 이전", a day old at least.
        found = _calendar(text, now)
        return (_cut(text, found[0]), Asked(*found[1], said=_in_words(found[0].group(0), found[1], now))) if found else (text, Asked())
    for rx in (_RECENT, _SINCE, _WITHIN):
        m = rx.search(text)
        if m:
            g = m.groupdict()
            g = {k[1:]: v for k, v in g.items() if k.startswith("w") and k != "word"} if g.get("wn") or g.get("wfew") or g.get("wword") else g
            span = _back(now, _days(g)), None
            return _cut(text, m), Asked(*span, said=f"최근 {_length_said(g)}({_shown(span[0])}부터)")
    m = _OLDER.search(text)
    if m:
        g = {k[1:]: v for k, v in m.groupdict().items() if k.startswith("o")} if m.group("on") or m.group("ofew") or m.group("oword") else m.groupdict()
        if "시간" in str(g.get("unit") or g.get("funit") or "") or str(g.get("unit") or "").lower().startswith("hour"):
            # By the hour: "36시간 이상" in whole days was one day.
            return _cut(text, m), Asked(end=_back(now, _days(g)), said=f"만든 지 {_length_said(g)} 이상 지난")
        days = _age_days(m)
        return (_cut(text, m), Asked(min_days=days, said=f"만든 지 {days}일 이상 지난")) if days else (text, Asked())
    found = _calendar(text, now)
    if found:
        return _cut(text, found[0]), Asked(*found[1], said=_in_words(found[0].group(0), found[1], now))
    return text, Asked()


def _cut(text: str, m: "re.Match[str]") -> str:
    return f"{text[:m.start()]} {text[m.end():]}"


def without_name(request: str, name: str) -> str:
    """The sentence without the VM it names: the rows are that VM's already."""
    full = (name or "").strip()
    if not full:
        return request
    names = "|".join(re.escape(n) for n in dict.fromkeys((full, full.split(".", 1)[0])))
    return re.sub(rf"(?<![\w.-])(?:{names})(?![a-z0-9_-]|\.[a-z0-9])\s*(?:(?:호스트|클러스터)\s*)?(?:에\s*(?:있는|올라간|올라가\s*있는)\s*)?(?:{_VM}(?!\w)(?!\s*별))?"
                  r"\s*(?:의|에서|에|은|는)?(?=\s|$|스냅)", " ", request or "", flags=re.I)


_AGE_OR_PERIOD = re.compile(rf"{_LENGTH}\s*(?:짜리|치|째)?\s*(?:의\s*)?{_SNAP}", re.I)


def either_way(request: str, ask: Asked) -> List[str]:
    """"30일 스냅샷", "30일짜리 스냅샷": that old, or of the last thirty days. Both are offered."""
    m = _AGE_OR_PERIOD.search(_DATE.sub(" ", request or "")) if ask.unread and not ask.picks else None
    if not m or not any(re.fullmatch(_LENGTH, w, re.I) for w in ask.unread) or _TURNED_DOWN.search(request or ""):
        return []
    length = _length_said(m.groupdict())
    return [f"{length} 이상 지난 스냅샷 보여줘", f"최근 {length} 스냅샷 보여줘"]


# ---- the VMs by how many snapshots they have ----
_IT = r"(?:이|가|은|는|도|을|를)?"
_ON = rf"(?:{_ON_OFF}\s*)?"
_WITHOUT_VERB = r"(?:없는(?!지)|없음(?:인)?|미보유(?:한|인)?|없이|안\s*(?:찍은|찍힌|만든|만들어진)|(?:찍은|만든|생성한|생성된)\s*적\s*(?:이\s*)?없는|(?:찍|만들)지\s*않은)"
_WITHOUT = re.compile(rf"{_SNAP}{_IT}\s*(?:하나도|전혀|아예|한\s*(?:개|번)도)?\s*{_WITHOUT_VERB}|(?:without|with\s+no|(?:have|has|having)\s+no)\s+(?:any\s+)?snapshots?", re.I)
_NO_SNAPSHOT = re.compile(rf"(?:{_WITHOUT.pattern.split('|(?:without')[0]})\s*{_ON}(?:{_VM}|(?:것|거|게)(?=\s|$|[?.!]))"
                          rf"|{_VM}\s+(?:that\s+)?(?:without|with\s+no|(?:have|has|having)\s+no)\s+(?:any\s+)?snapshots?", re.I)
_HAVING = r"(?:인|있는|가진|가지고\s*있는|보유한|남아\s*있는|달린)"
_SO_MANY = re.compile(rf"{_SNAP}{_IT}\s*(?:(?P<n>\d{{1,3}})\s*개|(?P<some>여러\s*개))(?:\s*(?P<how>이상|초과|넘는|넘게|이하|미만))?(?:이나)?\s*{_HAVING}?\s*{_ON}{_VM}"
                      rf"|(?:(?P<n2>\d{{1,3}})\s*개|(?P<some2>여러\s*개))(?:\s*(?P<how2>이상|초과|넘는|이하|미만))?(?:의)?\s*{_SNAP}{_IT}\s*{_HAVING}\s*{_ON}{_VM}", re.I)
_NTH_VM = r"(?:순(?:서)?(?:으로|대로)?)"
_MOST = re.compile(rf"{_SNAP}(?:\s*(?:개수|갯수|수))?{_IT}\s*(?:(?:가장|제일)\s*)?많(?:은|이\s*(?:있는|가진|보유한|찍은))\s*(?:{_NTH_VM}\s*)?{_ON}{_VM}(?:\s*{_NTH_VM})?"
                   rf"|{_VM}\s*별(?:로)?\s*{_SNAP}\s*(?:개수|갯수|수)", re.I)


def _by_count(text: str) -> Optional[ByCount]:
    """The VMs picked by the number of their snapshots, when that is the whole sentence."""
    found = None
    for rx in (_NO_SNAPSHOT, _SO_MANY, _MOST):
        found = rx.search(text)
        if found:
            break
    if found and "없이" in found.group(0):
        return None                                        # "스냅샷 없이 도는 VM": how it runs is not read here
    if not found:
        return None
    rest = _cut(text, found)
    lead = _LEAD_IN.match(rest)
    rest = rest[lead.end():] if lead else rest
    if _FILL.sub("", _LIST.sub(" ", rest)):
        return None
    if found.re is _NO_SNAPSHOT:
        return ByCount(0, 0, "스냅샷이 없는 VM")
    if found.re is _MOST:
        return ByCount(1, None, "스냅샷이 있는 VM")
    g = found.groupdict()
    n, how = int(g["n"] or g["n2"] or 2), g["how"] or g["how2"] or ("이상" if g["some"] or g["some2"] else "")
    how = "초과" if how in ("넘는", "넘게") else how
    low, high = {"이상": (n, None), "초과": (n + 1, None), "이하": (0, n), "미만": (0, n - 1), "": (n, n)}[how]
    return ByCount(low, high, f"스냅샷이 {n}개{f' {how}' if how else ''}인 VM", n)


def vm_rows(raw: List[Row], counts: List[List[Row]]) -> List[Row]:
    """One row per VM of the sweep. `snapshots` is None where neither the VM's snapshots nor its configuration came: vCenter leaves both out
    for a VM it may not or cannot read, and that VM is not one without snapshots."""
    out = []
    for r, snaps in zip(raw, counts):
        ages = [s["age_days"] for s in snaps if s.get("age_days") is not None]
        out.append({"name": r.get("name"), "snapshots": len(snaps) if snaps or r.get("config.version") else None,
                    "oldest_snapshot_days": max(ages) if ages else None, "power_state": str(r.get("runtime.powerState") or "")})
    return out


def pick_vms(rows: List[Row], ask: ByCount) -> List[Row]:
    """The VMs with so many, those with the most first."""
    kept = [r for r in rows if r["snapshots"] is not None and ask.low <= r["snapshots"] <= (ask.high if ask.high is not None else r["snapshots"])]
    kept.sort(key=lambda r: (-r["snapshots"], str(r["name"]).lower()))
    return [{k: v for k, v in r.items() if k in ("name", "power_state")} for r in kept] if ask.high == 0 else kept


def not_narrowed(place: str) -> str:
    return f"{place} 로 {NOT_NARROWED} 찾았습니다."


_THE_VMS_WITH_ONE = re.compile(
    rf"(?:[A-Za-z0-9][\w.-]*\s*(?:호스트|클러스터)?\s*(?:의|에\s*있는|에서\s*도는)\s+)?(?:(?:전체|모든|{_ON_OFF})\s+)*{_SNAP}\s*(?:이|가|을|를)?\s*(?:있는|가진|가지고\s*있는|남아\s*있는|존재하는)\s*(?:{_ON_OFF}\s*)?{_VM}"
    r"(?:은|는|이|가|을|를|만)?(?:\s*(?:목록|리스트|현황|이름|개수|대수|수))?(?:은|는|이|가|을|를|만)?(?:\s*(?:모두|전부|다))?(?:\s*(?:총\s*)?몇\s*(?:대|개)(?:야|예요|인가요|인지|(?:나|가)?\s*있(?:어요?|나요?|지))?)?(?:\s*있(?:어요?|나요?))?"
    r"(?:\s*(?:뭐|뭐가|어떤\s*게)\s*있(?:어요?|나요?|지))?(?:\s*(?:좀\s*)?(?:보여|알려|찾아)\s*(?:줘요?|주세요))?(?:\s*\d{1,3}\s*(?:개|대)만?)?\s*[?.!~]*"
    r"|(?:(?:list|show(?:\s+me)?)\s+)?(?:how\s+many\s+|which\s+)?(?:(?:all|the)\s+)*vms\s+(?:(?:that|which)\s+)?(?:with|have|having)\s+(?:a\s+)?snapshots?(?:\s+(?:are\s+there|do\s+we\s+have))?\s*[?.!]*", re.I)


def of_the_vms(request: str) -> bool:
    """"스냅샷 있는 VM": the VMs, and a template is none of them. The whole sentence; "스냅샷 목록" is of every snapshot, a template's too."""
    text = " ".join((request or "").split())
    return len(text) <= 120 and _THE_VMS_WITH_ONE.fullmatch(text) is not None


def of_templates(names: List[str], alone: bool = False) -> str:
    """What such a list says of the snapshots it leaves out."""
    which = f"템플릿 {len(names)}개({', '.join(names[:3])}{f' 외 {len(names) - 3}개' if len(names) > 3 else ''})"
    return f"스냅샷이 있는 VM 은 없습니다. 스냅샷은 {which}에 있습니다." if alone else f"{which}의 스냅샷은 넣지 않았습니다."


def vms_line(ask: ByCount, rows: List[Row], picked: List[Row], asked_of: List[Row]) -> str:
    """What the first line says of the VMs picked, and of those whose snapshots were not read. `asked_of`: the VMs left by the sentence's
    other condition ("꺼진"), whose unread ones alone matter."""
    unread = [str(r["name"]) for r in asked_of if r["snapshots"] is None]
    said = (f"{ask.said} 만 골랐습니다." if picked else f"{ask.said} 은 없습니다(전체 {len(rows)}대)." if not unread else
            f"스냅샷을 확인한 VM {len(asked_of) - len(unread)}대 가운데 {ask.said} 은 없습니다.")
    if picked and ask.high != 0:
        said += " 스냅샷이 많은 순입니다."
    if unread:
        said += (f" 구성 정보를 읽지 못한 VM {len(unread)}대({', '.join(unread[:3])}{' 등' if len(unread) > 3 else ''})는 스냅샷이 있는지 알 수 없어 넣지 않았습니다.")
    return said


# ---- beside a condition on VMware Tools ("30일 넘은 스냅샷 있고 Tools 안 돌고 있는 VM") ----
_TOOLS = re.compile(r"(?:vm\s*ware\s*)?(?:tools|툴즈?)", re.I)
_JOINT = re.compile(r"(?:고|면서|며|인데|는데)\s+|,\s*|(?:과|와|랑|하고|및)\s+")
_HAS_AND = re.compile(rf"({_SNAP}){_IT}\s*(?:있고|있으면서|있는데|있지만|있으며|있는|가지고\s*있고|가지고)\s*(?:{_VM})?\s*(?:의|중에?서?)?\s*$", re.I)
_HAS_NOT_AND = re.compile(rf"({_SNAP}){_IT}\s*(?:없고|없으면서|없는데|없지만|없으며|없는|안\s*찍(?:고|은))(?:\s*{_VM})?\s*$", re.I)


def beside_tools(request: str, now: datetime) -> Tuple[Asked, bool]:
    """(what the snapshot half of the sentence picks, whether it asks for the VMs without such a snapshot)."""
    low = (request or "").lower()
    tools, snap = _TOOLS.search(low), re.search(_SNAP, low, re.I)
    if not tools or not snap:
        return Asked(), False
    if snap.start() < tools.start():
        half = low[:tools.start()]
    else:
        joints = [m.end() for m in _JOINT.finditer(low, tools.end(), snap.start())]
        half = low[joints[-1] if joints else tools.end():]
    half = half.strip(" ,")
    absent = bool(_HAS_NOT_AND.search(half) or _NO_SNAPSHOT.search(half))
    half = _HAS_NOT_AND.sub(r"\1", _HAS_AND.sub(r"\1", half))
    if absent:
        half = _NO_SNAPSHOT.sub("스냅샷", half)
    read = asked(half, now)
    if read.order or read.vms:
        # The rows are VMs by name: neither an order of snapshots nor a number of them is applied here.
        words = [m.group(0).strip() for rx in (_ORDER_SAID, _OTHER_SAID) for m in rx.finditer(half)]
        read = read._replace(order="", vms=None, unread=tuple(dict.fromkeys(words))[:3])
    return read, absent


def asked(request: str, now: datetime) -> Asked:
    """What the sentence picks the snapshots by, and their order.

    Args:
        request: The user's sentence, without the name of the VM it is about (without_name).
        now: This moment on the user's calendar (vim_client._local_now).

    Returns:
        Asked. Nothing is picked or ordered when any other word is in the sentence; `unread` then has its words of time and of order.
    """
    text = (request or "").lower()
    by_count = _by_count(text)
    if by_count is not None:
        return Asked(vms=by_count)
    rest = _LEAD_IN.sub("", text, count=1) if _LEAD.match(text) else text
    rest = _VMS_WITH.sub(lambda m: f" {m.group('snap')} ", rest)
    rest, picked = _period(rest, now)
    order = ""
    for way, rx in _ORDERS:
        m = rx.search(rest)
        if m and not order:
            order, rest = way, _cut(rest, m)
            again = rx.search(rest)                          # "오래된 스냅샷을 오래된 순으로"
            rest = _cut(rest, again) if again else rest
    if order and not picked.picks:
        rest = re.sub(rf"({_SNAP})\s*부터", r"\1", rest, flags=re.I)      # "오래된 스냅샷부터"
    snap = re.search(_SNAP, rest, re.I)
    of_vms = bool(snap and (order or picked.aged) and re.search(rf"{_VM}", rest[snap.end():], re.I))
    if of_vms:
        rest = rest[:snap.end()] + re.sub(_VM, " ", rest[snap.end():], count=1, flags=re.I)
    made = bool(_MADE.search(rest))
    left = _FILL.sub("", re.sub(_SNAP, " ", _LIST.sub(" ", _MADE.sub(" ", rest)), flags=re.I))
    # "오늘 스냅샷 있어?" may ask how it is today, not which were made today.
    today_only = bool(picked.picks and not made and re.match(r"오늘|금일|today", picked.said, re.I))
    without = _WITHOUT.search(text)                          # "3일이 지난 스냅샷이 없는 VM": not the VMs that have one
    if left or today_only or without:
        m = None if picked.picks and not picked.aged or without or _TURNED_DOWN.search(text) else _OLDER.search(_DATE.sub(" ", text))
        days = _age_days(m) if m and not (m.group("ago") or m.group("ago_en")) else 0
        words = [w.group(0).strip() for w in _TIME_SAID.finditer(text)]
        words += [w.group(0).strip() for rx in (_ORDER_SAID, _OTHER_SAID) for w in rx.finditer(text)] if left or without else []
        kept = [w for i, w in enumerate(words) if w not in words[:i]]
        if m and days:
            kept = [w for w in kept if w not in m.group(0)]
            return Asked(min_days=days, said=f"만든 지 {days}일 이상 지난", unread=tuple(kept[:3]))
        return Asked(order="" if left or without else order, unread=tuple(kept[:3]))
    return picked._replace(order=order, of_vms=of_vms)


def only_the_words(name: str, now: datetime) -> bool:
    """Whether what the model sent as a name is no name but words of the question ("가장 오래된 스냅샷", "어제")."""
    read = asked(name, now)
    if read.vms is not None:                               # "스냅샷 없는 VM"
        return True
    if not re.search(r"[가-힣]", name or ""):
        return False
    return bool(read.picks or read.order or re.fullmatch(rf"\s*{_SNAP}\s*", name, re.I) or re.fullmatch(rf"\s*{_TODAY}\s*", name, re.I))


def _at(row: Row) -> Optional[datetime]:
    return getattr(row.get("created"), "at", None)


def pick(rows: List[Row], ask: Asked) -> List[Row]:
    """The snapshots of the period; one whose time is not known is in none, and `line` counts it."""
    if ask.min_days is not None:
        return [r for r in rows if r.get("age_days") is not None and r["age_days"] >= ask.min_days]
    if not ask.picks:
        return rows
    # As instants: two times of one zone compare by the clock on the wall, which a daylight-saving change repeats.
    low = ask.start.timestamp() if ask.start else float("-inf")
    high = ask.end.timestamp() if ask.end else float("inf")
    return [r for r in rows if (at := _at(r)) is not None and low <= at.timestamp() < high]


def in_order(rows: List[Row], order: str) -> List[Row]:
    """By the second, an unknown time last in either direction."""
    known = sorted((r for r in rows if _at(r) is not None), key=lambda r: (str(r.get("vm")).lower(), str(r.get("snapshot")).lower()))
    known.sort(key=lambda r: _at(r).timestamp(), reverse=order == NEW)          # type: ignore[union-attr]
    return known + [r for r in rows if _at(r) is None]


def order_of_sort(sort: str) -> str:
    """The order a resolved sort ("created asc", "age_days desc") means, "" for one of another column."""
    column, _, way = (sort or "").partition(" ")
    if column not in ("created", "age_days"):
        return ""
    down = way.strip().lower().startswith("desc")
    return NEW if down == (column == "created") else OLD


def _picked(ask: Asked) -> str:
    if ask.aged:
        return f"{ask.said} 스냅샷"
    return f"{ask.said}{'' if re.search(r'(?:부터|까지)[(]', ask.said) else '에'} 만든 스냅샷"


def picked_said(ask: Asked) -> str:
    """"만든 지 30일 이상 지난 스냅샷", or "스냅샷" when none is picked."""
    return _picked(ask) if ask.picks else "스냅샷"


def not_applied(ask: Asked) -> str:
    return f"문장의 {', '.join(repr(w) for w in ask.unread)} 은(는) 스냅샷의 조건·순서로 적용하지 않았습니다."


def line(ask: Asked, order: str, before: List[Row], rows: List[Row]) -> str:
    """What the first line adds: what was picked, in what order, and what was not applied."""
    said = []
    unknown = sum(1 for r in before if r.get("age_days") is None)
    if ask.picks and before:
        said.append(f"{_picked(ask)}만 골랐습니다." + (f" 생성 시각을 모르는 {unknown}개는 넣지 않았습니다." if unknown else ""))
    if order and rows:
        last = sum(1 for r in rows if _at(r) is None)
        said.append(f"{SORTED[order]}입니다" + (f"(시각을 모르는 {last}개는 맨 끝)." if last else "."))
        if ask.of_vms and len({r.get("vm") for r in rows}) < len(rows):
            said.append("한 줄이 스냅샷 하나라 같은 VM 이 여러 번 나올 수 있습니다.")
    if ask.unread:
        said.append(not_applied(ask))
    return " ".join(said)


def none_line(ask: Asked, name: str, before: List[Row]) -> str:
    """No snapshot of the period: said of the period, and with those whose time is not known. None known is no answer of "none"."""
    unknown = sum(1 for r in before if r.get("age_days") is None)
    where = f"{name} 에 " if name else ""
    if unknown == len(before):
        return f"{where}{_picked(ask)}이 있는지 확인할 수 없습니다 — 스냅샷 {unknown}개 모두 생성 시각을 알 수 없습니다."
    return (f"{where}{_picked(ask)}은 없습니다(전체 스냅샷 {len(before)}개)."
            + (f" 생성 시각을 모르는 {unknown}개는 확인하지 못했습니다." if unknown else ""))


_NEXT_ONES = re.compile(r"\s*(?:그\s*)?다음\s*스냅샷(?:들)?(?:\s*목록)?(?:을|를|은|는|도)?(?:\s*(?:좀\s*)?(?:보여|알려)\s*(?:줘요?|주세요|줄래요?))?\s*[?.!~]*\s*")


def next_ones(request: str) -> bool:
    """"다음 스냅샷": the next page, right under a list of snapshots that was cut (K-70). The word in it asked for the first page over again. Whether such a list is on screen is the
    caller's to see: by the words alone "다음 …" is not to be read (docs/GATEWAY-RULES.md 2)."""
    return len(request or "") <= 40 and _NEXT_ONES.fullmatch(request or "") is not None
