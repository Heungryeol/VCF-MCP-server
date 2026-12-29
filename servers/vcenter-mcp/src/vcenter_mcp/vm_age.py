"""Which VMs a sentence picks by when they were made ("만든 지 3개월 넘은 VM", "작년에 만든 VM", "3개월 된 VM"; #1195).

"만든 지 90일 이상 된 VM" was answered with the VMs of the last ninety days: the table's reader took every number of days as "at most".
"1년 넘은" and "작년에 만든" gave all 188 VMs with no word of it, and "3개월 된 VM" the plain list.

**One reader** (`read`): three in a row gave a sentence the first did not know to the next, which read it as something else ("작년 9월에 만든" was
this year's September, "생성 후 90일 넘은" the last ninety days). A period that is said and not read is said not to be applied, and nothing is
picked. The periods are the ones the snapshots are picked by (snapshot_ask._period), so one length means one thing in both lists.

A sentence is read whole (docs/KOREAN-PHRASING-CHECKLIST.md), or else its period only where it stands right beside the making: "만든 지 90일
넘은 web VM". "30일 이상 꺼진 VM 중 최근 만든 것" says the time of something else.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from . import snapshot_ask, vm_counts
from .snapshot_ask import _FILL, _LIST, _ON_OFF, _ORDERS, _SNAP, _TURNED_DOWN, _VM, _WITHIN, OLD, Asked

_TIME_SAID = re.compile(rf"{snapshot_ask._TIME_SAID.pattern}|(?:조금|좀|잠깐|잠시)\s*전", re.I)

Row = Dict[str, Any]

_SET_UP = r"(?:구축|배포|설치)(?:한|된|했던|됐던)"
# "올해 추가된 꺼진 VM", and not "올해 추가된 호스트의 VM": those are of the hosts that were added.
_ONE_BETWEEN = r"(?:(?!\S*(?:호스트|서버|클러스터|스토어|네트워크|포트|스위치|디스크|폴더|풀(?:의|에)|스냅))\S+\s+)?"
_MADE = re.compile(rf"(?:새로\s*)?(?:만든|만들어진|만들었던|생성된|생성한|생성했던|추가된(?=\s*{_ONE_BETWEEN}{_VM})|{_SET_UP}|(?<=새로)\s*생긴|(?<=새로 )생긴)(?:\s*(?:지|이후|후)(?=\s*(?:이제\s*)?\d|\s))?"
                   r"|생성\s*(?:일|날짜|시각)(?:이|가|은|는)?|생성\s*(?:이후|후)|생성(?=\s*\d)|(?<![a-z])created(?![a-z])", re.I)
# The period follows these, and stands before the others ("9월에 만든").
_THEN_THE_PERIOD = re.compile(r"(?:지|후|일|날짜|시각)(?:이|가|은|는)?$|^생성$|^created$", re.I)
# "3개월 된 VM", "90일 넘은 VM", "3일 안 된 VM": an age with nothing said of what. "1년 넘게", "3개월 동안" need a verb of their own.
_AN_AGE = re.compile(rf"(?:된|지난|넘은|경과한|않은)\s*(?={_VM})|(?<![a-z])(?:old|older|newer|younger)(?![a-z])", re.I)
_ALL_OF = re.compile(rf"^\s*(?:(?:이|우리)\s*vcenter\s*(?:의|에서?)?\s*)?(?:(?:전체|모든)\s*)?{_VM}\s*(?:중에?서?|가운데)\s*", re.I)
_OLD_ONES = _ORDERS[0][1]
_RECENTLY = re.compile(r"최근|(?<![a-z])recent(?:ly)?(?![a-z])|새로", re.I)
_EN = r"(\d+\s*(?:min(?:ute)?|hour|day|week|month|year)s?)"
_ENGLISH = ((re.compile(rf"(?:no\s+more|less|fewer)\s+than\s+{_EN}(?:\s+(?:old|ago))?|within\s+(?:the\s+)?(?:last\s+|past\s+)?{_EN}", re.I), r"\1\2 이내 old"),
            (re.compile(rf"(?:more\s+than|over|at\s+least)\s+{_EN}(?:\s+(?:old|ago))", re.I), r"\1 이상 old"),
            (re.compile(r"(?<![a-z])before\s+(\d{4}(?:-\d{1,2}-\d{1,2})?)(?![\d-])", re.I), r"\1 이전"), (re.compile(r"(?<![a-z])(?:after|since)\s+(\d{4}(?:-\d{1,2}-\d{1,2})?)(?![\d-])", re.I), r"\1 이후"),
            (re.compile(r"(?<![a-z])(?:in|during)\s+(\d{4})(?![\d-])", re.I), r"\1년"), (re.compile(r"(?<![\d-])(\d{4})(?= 이[전후])"), r"\1년"))
_POINT = (r"(?:(?:\d{4}\s*년|작년|지난해|올해|금년)\s*)?\d{1,2}\s*월(?:\s*\d{1,2}\s*일)?|\d{4}\s*[-./]\s*\d{1,2}\s*[-./]\s*\d{1,2}|\d{4}\s*년|작년|지난해|올해|금년|지난\s*달|이번\s*달")
_FROM_TO = re.compile(rf"(?P<a>{_POINT})\s*(?:부터|에서|~)\s*(?P<b>{_POINT}|(?<=[\s~])\d{{1,2}}\s*일)(?:\s*(?:까지|사이))?(?:에)?(?![가-힣])", re.I)


class Reading(NamedTuple):
    ask: Optional[Asked]                        # the period, or the order alone; None when none is read
    unread: Tuple[str, ...] = ()                # a period said of the making that is not read
    whole: bool = False                         # every word of the sentence is read
    elsewhere: Tuple[str, ...] = ()             # words of time said of something else, beside a period that is read


_PART_OF_A_YEAR = re.compile(r"(?:(?P<y>\d{4})\s*년\s*|(?P<ly>작년|지난해)\s*|(?:올해|금년)\s*)?(?:(?P<half>[상하])반기|(?P<q>[1-4])\s*분기)")


def _in_korean(request: str, now: Optional[datetime] = None) -> str:
    text = snapshot_ask.written_out(" ".join((request or "").lower().split()))
    if now is not None:
        def months(m: "re.Match[str]") -> str:
            year = int(m.group("y")) if m.group("y") else now.year - bool(m.group("ly"))
            first, last = ((1, 6) if m.group("half") == "상" else (7, 12)) if m.group("half") else (int(m.group("q")) * 3 - 2, int(m.group("q")) * 3)
            return f"{year}년 {first}월부터 {year}년 {last}월까지"
        before = now.year * 12 + now.month - 3                                     # "지지난달", counted in months
        text = re.sub(r"(?:지지난|저저번|전전)\s*달", f"{before // 12}년 {before % 12 + 1}월", re.sub(r"(?<![\d./-])(\d{1,2})\s*[~∼〜-]\s*(?=\d{1,2}\s*월(?!\s*\d))", r"\1월~", text))
        text = _PART_OF_A_YEAR.sub(months, re.sub(r"재작년", f"{now.year - 2}년", re.sub(r"(?:올해|금년)\s*(?=\d{1,2}\s*월)", f"{now.year}년 ", text)))
    for rx, said in _ENGLISH:
        text = rx.sub(said if r"\2" not in said else lambda m: f"{m.group(1) or m.group(2)} 이내 old", text)
    return text


# "5월 이후 9월 이전": from May on, and before September.
_ON_AND_BEFORE = re.compile(rf"(?P<a>{_POINT})\s*(?:이후|이래|부터)(?:에|로)?\s*(?P<b>{_POINT})\s*(?P<to>이전|전|까지)(?:에)?(?![가-힣])", re.I)


def _from_to(text: str, now: datetime) -> Tuple[str, Optional[Asked]]:
    """"2025년 9월부터 12월까지", "작년 9월부터 올해 6월까지": both ends of the calendar; the second is of the first one's year, or the next."""
    m = _ON_AND_BEFORE.search(text) or _FROM_TO.search(text)
    if not m:
        return text, None
    first, last = m.group("a"), m.group("b")
    if re.fullmatch(r"\d{1,2}\s*일", last):
        month = re.match(r"(.*월)\s*\d{1,2}\s*일$", first)      # "12월 20일부터 24일까지"
        if not month:
            return text, None
        last = f"{month.group(1)} {last}"
    one, before = snapshot_ask._calendar(first, now), m.groupdict().get("to") in ("이전", "전")
    if not one or not one[1][0]:
        return text, None

    def end_of(said_: str) -> Optional[datetime]:
        two = snapshot_ask._calendar(said_, now)
        return (two[1][0] if before else two[1][1]) if two else None
    start, end = one[1][0], end_of(last)
    if re.fullmatch(r"\d{1,2}\s*월(?:\s*\d{1,2}\s*일)?", last):
        # Of the first one's year, or the next: read again with it, for a year put into a date may be one without that day (2028-02-29).
        end = end_of(f"{start.year}년 {last}")
        end = end_of(f"{start.year + 1}년 {last}") if end is None or end <= start else end
    if end is None or end <= start:
        return text, None
    said = re.sub(r"\s*에$", "", m.group(0)).strip()
    return f"{text[:m.start()]} {text[m.end():]}", Asked(start, end, said=f"{said}({start:%Y-%m-%d}부터)" if end > now else f"{said}({start:%Y-%m-%d}~{(end - snapshot_ask.timedelta(seconds=1)):%Y-%m-%d})")


# "3일 전에 만든": that day, as "그제" is (decided 12-25). From thirty days on nobody counts to the day: "at least that old", and said so.
_DAYS_AGO = re.compile(rf"(?<!월 )(?<!월){snapshot_ask._LENGTH}\s*(?:전(?:쯤|경)?(?:에|의)?(?![가-힣])(?!\s*(?:부터|이후|이래|이전|까지|이내|기준|보다|[~-]))|ago(?![a-z]))", re.I)


# "2시간 전에 만든", "30분 전", "2 hours ago" (decided 12-25): of less than a day, the VMs made since then. "At least two hours old" left out the
# very VM just made, 187 of 188. The minutes are read here alone, for the snapshots' lengths have none.
_A_WHILE = r"(?:(?<![\d.])(?P<n>\d{1,4})\s*(?P<unit>시간|분|hours?|min(?:ute)?s?)|(?P<few>한|두|세|네)\s*시간)"
_WHILE_AGO = re.compile(rf"{_A_WHILE}\s*(?:전(?:쯤|경)?(?:에|의)?(?![가-힣])(?!\s*(?:부터|이후|이래|이전|까지|이내|기준|보다|[~-]))|ago(?![a-z]))", re.I)
_LAST_MINUTES = re.compile(rf"(?:(?:최근|지난|(?:within\s+|in\s+)?(?:the\s+)?(?:last|past))\s*{_A_WHILE}(?:\s*(?:이내|안|내|동안|사이|간))?|{_A_WHILE.replace('?P<', '?P<w')}\s*(?:이내|안|전\s*(?:부터|이후)))(?:에|의)?(?![가-힣])", re.I)


def _a_while(text: str, now: datetime) -> Optional[Tuple[str, Asked]]:
    text = re.sub(r"(?<![\d.])(\d{1,2})\s*시간\s*(\d{1,2})\s*분", lambda m: f"{int(m.group(1)) * 60 + int(m.group(2))}분", text)     # "1시간 30분 전"
    for rx in (_WHILE_AGO, _LAST_MINUTES):
        m = rx.search(text)
        if not m:
            continue
        g = m.groupdict()
        few, unit = g.get("few") or g.get("wfew"), str(g.get("unit") or g.get("wunit") or "시간").lower()
        many = snapshot_ask._FEW[few] if few else int(g.get("n") or g.get("wn") or 0)
        by_minutes = unit.startswith(("분", "min"))
        minutes = many * (1 if by_minutes else 60)
        if not 0 < minutes < 24 * 60 or rx is _LAST_MINUTES and not by_minutes:
            continue                                       # "24시간 전" is a day of the calendar, "최근 2시간" snapshot_ask's
        start = snapshot_ask._back(now, minutes / 1440)
        return f"{text[:m.start()]} {text[m.end():]}", Asked(start, None, said=f"최근 {f'{few} ' if few else many}{'분' if by_minutes else '시간'}({snapshot_ask._shown(start)}부터)")
    return None


_WEEKEND = re.compile(rf"(?:(?P<last>지난|저번)|이번)\s*주말{snapshot_ask._AFTER}", re.I)


def _weekend(text: str, now: datetime) -> Optional[Tuple[str, Asked]]:
    """Saturday and Sunday: "지난 주말" is the last one that is over, "이번 주말" this week's once it has begun."""
    m = _WEEKEND.search(text)
    if not m:
        return None
    today = now.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    saturday = today + snapshot_ask.timedelta(days=(-2 if m.group("last") else 5) - today.weekday())
    if saturday > now:
        return None
    span = snapshot_ask._turned(m.groupdict(), (saturday, saturday + snapshot_ask.timedelta(days=2)), now)
    return f"{text[:m.start()]} {text[m.end():]}", Asked(*span, said=snapshot_ask._in_words(m.group(0), span, now))


def _period(text: str, now: datetime) -> Tuple[str, Asked]:
    rest, both = _from_to(text, now)
    if both is not None:
        return rest, both
    lately = _a_while(text, now)
    if lately is not None:
        return lately
    weekend = _weekend(text, now)
    if weekend is not None:
        return weekend
    ago = _DAYS_AGO.search(text)
    days = snapshot_ask._days(ago.groupdict()) if ago else 0
    if ago and days == int(days) and 1 <= days < 30:
        start = (now - snapshot_ask.timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
        return (f"{text[:ago.start()]} {text[ago.end():]}",
                Asked(start, start + snapshot_ask.timedelta(days=1), said=f"{snapshot_ask._length_said(ago.groupdict())} 전({start:%Y-%m-%d})"))
    return snapshot_ask._period(text, now)


def _whole(text: str, now: datetime) -> Optional[Asked]:
    if _TURNED_DOWN.search(_WITHIN.sub(" ", text)):
        return None
    made = _MADE.search(text)
    if not made and not _AN_AGE.search(text):
        return None
    rest, picked = _period(_ALL_OF.sub(" ", text) if len(re.findall(_VM, text, re.I)) > 1 else text, now)
    if not picked.picks and not made:
        return None
    # The power state is power_filter's, and only beside the making: "1년 넘게 꺼진 VM" is how long it has been off.
    rest = re.sub(rf"{_ON_OFF}\s*(?={_VM})", " ", _MADE.sub(" ", rest), flags=re.I) if made else rest
    old = _OLD_ONES.search(rest) if made else None
    rest = f"{rest[:old.start()]} {rest[old.end():]}" if old else rest
    rest = re.sub(r"(?<=\s)(?:인|이고)(?=\s)", " ", rest)
    left = _FILL.sub("", re.sub(_VM, " ", _LIST.sub(" ", re.sub(r"이름만|(?<![a-z])(?:that|have|been|old)(?![a-z])", " ", rest)), flags=re.I))
    if left or not picked.picks and not old:
        return None
    return picked._replace(order=OLD if old else "")


def _beside(text: str, now: datetime) -> Tuple[Optional[Asked], str, str]:
    """(the period right beside the making, the words there that say one and are not read, the sentence without that piece)."""
    for made in _MADE.finditer(text):
        if _THEN_THE_PERIOD.search(made.group(0)):
            vm = re.search(_VM, text[made.end():], re.I)
            piece = text[made.end():made.end() + vm.start()] if vm else text[made.end():]
            rest, picked = _period(piece, now)
            # Nothing but a particle between the two: what is left of the piece is its other end.
            near = piece.rstrip().endswith(re.sub(r"^\s*(?:에|의|인|된)?\s+", "", rest).strip())
        else:
            piece = text[:made.start()]
            rest, picked = _period(piece, now)
            near = piece.lstrip().startswith(re.sub(r"\s+(?:에|의|인|된)?\s*$", "", rest).strip())
        if picked.picks and near:
            old = _OLD_ONES.search(text[made.end():])
            return picked._replace(order=OLD if old and "보다" not in text else ""), "", text.replace(piece, f" {rest} ", 1)
        words = [m.group(0).strip() for m in _TIME_SAID.finditer(piece if len(piece) < 60 else piece[-60:])]
        if words:
            return None, ", ".join(repr(w) for w in dict.fromkeys(words[:3])), ""
    return None, "", ""


# Any way to say that VMs were made ("이번 달 VM 생성 현황", "9월에 VM 몇 대 생성됐어?"): the sentence is the creation table's whatever the verb's form.
_ANY_MAKING = re.compile(r"생성|만들|만든|신규|새로|추가된|구축|배포|설치|(?<![a-z])(?:creat[a-z]*|new(?:ly|est)?|made|built)(?![a-z])", re.I)
# What a time may be said of instead.
_ANOTHER_EVENT = re.compile(r"꺼|껐|끄|켜|켰|부팅|재시작|삭제|지운|지워|변경|바뀐|바꾼|수정|백업|실패|오류|에러|옮|이동|이관|vmotion|마이그|업데이트|업그레이드|패치|로그인|사용률|사용량|(?<![a-z])(?:off|on|deleted|changed|backup)(?![a-z])", re.I)


def _anywhere(text: str, now: datetime) -> Reading:
    """The one period of a sentence that says the making in no form known above; every word of time in it otherwise, as not applied."""
    if not _ANY_MAKING.search(text) or re.search(r"가능|수\s*(?:있|없)", text):         # how many more could be
        return Reading(None)
    words = tuple(dict.fromkeys(repr(m.group(0).strip()) for m in _TIME_SAID.finditer(text)))[:3]
    if _TURNED_DOWN.search(_WITHIN.sub(" ", text)) or _ANOTHER_EVENT.search(re.sub(rf"^\s*{_ON_OFF}\s", " ", text)):
        return Reading(None, words)
    rest, picked = _period(text, now)
    return Reading(picked) if picked.picks and not _TIME_SAID.search(rest) else Reading(None, words)


# "3개월 이상 된 VM 중 꺼진 것": of the VMs' own age, as "3개월 이상 된 VM" alone is. Only in front of them, with nothing before it.
_AGED_ONES = re.compile(rf"\s*{snapshot_ask._LENGTH}\s*(?:이상|넘게)?\s*(?:된|지난|넘은)\s*{_VM}\s+\S", re.I)
# "이번 주 새로 생긴 VM 지워도 돼?": the VMs are this week's, and what is asked is whether they may go; none was deleted.
_MAY_THEY = re.compile(rf"(?P<vm>{_VM})\s*(?:들)?(?:은|는|을|를)?\s*(?:다\s*|모두\s*)?(?:지워|삭제해|꺼|옮겨|끄면|지우면)(?:도)?\s*(?:돼|되|될|괜찮|안\s*돼|안\s*되)[가-힣]*\s*[?.!~]*\s*$", re.I)


THIRTY = 30
# "최근 만든 VM": the making with no length of time. The whole sentence, for "최근" and "새로" go with anything ("esx08 호스트 최근 알람", "최근 추가된 호스트").
_MADE_THEN = r"(?:만든|만들어진|만들었던|생성된|생성한|추가된|생긴|신규(?:\s*생성(?:된|한)?)?)"
_LISTED_THEN = (r"(?:\s*(?:들|만|은|는|이|가|을|를))?(?:\s*(?:목록|리스트|현황|이름))?(?:\s*(?:몇\s*(?:대|개)[가-힣]*|있(?:어요?|나요?)|뭐야|뭐\s*있어))?"
                r"(?:\s*(?:좀\s*)?(?:알려|보여)\s*(?:줘요?|주세요))?\s*[?.!~]*")
_LATELY = r"(?:최근|요즘)(?:에)?"
_LATELY_MADE = re.compile(rf"\s*(?:(?:{_LATELY}(?:\s*새로)?|새로)\s*{_MADE_THEN}\s*{_VM}{_LISTED_THEN}"
                          rf"|{_LATELY}\s*{_VM}\s*생성\s*(?:현황|목록|이력|내역){_LISTED_THEN}|(?:{_LATELY}\s*{_VM}|{_VM}\s*{_LATELY})(?:은|는|이|가|을|를)?\s*(?:신규{_LISTED_THEN}|몇\s*(?:대|개)(?:나)?\s*(?:만들었|만들어졌|생성했|생성됐|생겼)(?:어요?|나요?|지)\s*[?.!~]*))", re.I)


def _thirty(now: datetime) -> Asked:
    return _period(f"최근 {THIRTY}일", now)[1]


def with_no_length(request: str) -> bool:
    """Whether the thirty days are ours and not the sentence's: "최근 만든 VM"."""
    return _LATELY_MADE.fullmatch(request or "") is not None


def _lately(request: str, now: datetime) -> Optional[Asked]:
    """**The one judgement** of whether a sentence with no length of time asks when VMs were made, and the length it is read as. `read` answers by it, and with
    `read` the table's rows, what is said of them, and the list "꺼진 것만" goes on from: three patterns of it disagreed, and "최근 추가된 호스트" was thirty days
    of VMs (review of 8ddda46f)."""
    return _thirty(now) if with_no_length(request) else None


# "오늘도 켜져 있는", "아직 꺼져 있는": how they are now, which is all a list has. The "오늘" was taken for the day the VMs were made, and there were none.
_STILL = re.compile(r"(?<![가-힣])(?:오늘|지금|현재|아직|여전히)(?:에)?(?:도|까지도?)?\s+(?=(?:전원\s*(?:이\s*)?)?(?:켜져|꺼져)\s*있는)")
# "최근 만든 VM 중 오늘 켜진 거": the day is of the switching on.
_SWITCHED_THEN = re.compile(rf"(?P<vms>.*?{_VM})\s*(?:들\s*)?(?:중(?:에서?)?|가운데(?:서)?)\s+(?P<when>\S.{{0,30}}?)\s*(?:에|에도|도)?\s*{_ON_OFF}\s*(?:것|거|{_VM})(?:들)?(?:만)?{_LISTED_THEN}", re.I)


def as_they_are(text: str) -> str:
    """The sentence without the "오늘도" of "오늘도 켜져 있는"."""
    return _STILL.sub("", text)


def read(request: str, now: datetime) -> Reading:
    request = as_they_are(request or "")
    lately = _lately(request, now)
    if lately is not None:
        return Reading(lately, whole=True)
    then = _SWITCHED_THEN.fullmatch(request)
    if then and with_no_length(then.group("vms")) and _TIME_SAID.fullmatch(then.group("when")):
        return Reading(_thirty(now), elsewhere=(repr(then.group("when")),))
    text = _MAY_THEY.sub(r"\g<vm>", _in_korean(request, now))
    text = f"만든 지 {text.strip()}" if not _MADE.search(text) and _AGED_ONES.match(text) else text
    if len(text) > 200 or not re.search(_VM + r"|생성일|머신|장비", text, re.I) or re.search(_SNAP, text, re.I):
        return Reading(None)
    ask = _whole(text, now) if re.search(_VM, text, re.I) else None
    if ask is not None:
        return Reading(ask, whole=True)
    if not _MADE.search(text) or _TURNED_DOWN.search(_WITHIN.sub(" ", text)):
        return _anywhere(text, now)
    ask, unread, rest = _beside(text, now)
    if ask is None and not unread:
        return _anywhere(text, now)
    # "올해 만든 VM 중 30일 넘은 것", "… 꺼진 지 30일 넘은 것": the second of two.
    return Reading(ask, (unread,) if unread else (), elsewhere=tuple(dict.fromkeys(repr(m.group(0).strip()) for m in _TIME_SAID.finditer(rest)))[:3])


def asked(request: str, now: datetime) -> Optional[Asked]:
    """The period the whole sentence picks the VMs by, or None."""
    found = read(request, now)
    return found.ask if found.whole and found.ask is not None and found.ask.picks else None


_SAME_IN_OTHER_WORDS = ((re.compile(r"만들었"), "만들어졌"), (re.compile(r"신규"), "신규 생성"), (re.compile(r"(?<![a-z])creation(?![a-z])", re.I), "created"), (re.compile(r"(?<![a-z])(?:new|made)(?![a-z])", re.I), "created"))


def order_of(request: str, now: datetime) -> str:
    """OLD where the rows are asked for oldest first, "" for the sweep's own order."""
    ask = read(request, now).ask
    return ask.order if ask is not None else ""


_ADDED = re.compile(rf"(?:새로\s*)?추가된\s+(?={_ONE_BETWEEN}{_VM})", re.I)


def as_made(request: str, now: datetime) -> str:
    """"3개월 된 VM" with the making said, which is what sends a sentence to the table of creation dates; "" for any other."""
    if _ADDED.search(request or "") and read(request, now).ask is not None:
        # "올해 추가된 VM": the VMs made then, and from here on the same sentence as with "만든".
        return _ADDED.sub("새로 생긴 ", request, count=1)
    if _AGED_ONES.match(request or "") and read(request, now).ask is not None:
        return f"만든 지 {request.strip()}"
    set_up = re.search(_SET_UP, request or "") and read(request, now)
    if set_up and (set_up.whole or set_up.ask is not None and re.search(rf"{_SET_UP}\s*{_VM}(?!\s*(?:tools|툴))", request, re.I)):
        return re.sub(_SET_UP, "만든", request, count=1)       # "배포한 지 90일 넘은 VM", "작년에 배포한 VM 중 IP 없는 것"
    if not re.search(r"생성|만들어|만든|created|새로|수\s*있|가능|계획|예정|방법|하는\s*법", request or "", re.I) and read(request, now).ask is not None:
        # "이번 달에 VM 몇 대 만들었어?", "지난주 신규 VM", "new VMs this week": the same question in words that table is not chosen by.
        for rx, said in _SAME_IN_OTHER_WORDS:
            if rx.search(request):
                return rx.sub(said, request, count=1)
    return f"만든 지 {request.strip()}" if not _MADE.search(_in_korean(request, now)) and asked(request, now) else ""


def of_the_table(request: str, now: datetime) -> Optional[Asked]:
    """The period the table of creation dates is cut by once a sentence was sent to it: `read`'s, or thirty days for a "최근"·"새로" beside words that `read`
    does not know ("최근 생성 순으로 VM 보여줘"), as that table always was. Only for its own rows and first line: it sends no sentence there."""
    found = read(request, now)
    return found.ask if found.ask is not None or found.unread or not _RECENTLY.search(request or "") else _thirty(now)


def pick(rows: List[Row], hours: List[Optional[float]], request: str, now: datetime) -> List[Row]:
    """The rows of the sentence's period, by the hours since each was made; one whose time is not known is in none. `rows` itself where no
    period is read. "최근 만든 VM" with no length is the last thirty days, as it was."""
    ask = of_the_table(request, now)
    if ask is None:
        return rows
    kept = list(zip(rows, hours))
    if ask.min_days is not None:
        kept = [(r, h) for r, h in kept if r.get("age_days") is not None and r["age_days"] >= ask.min_days]
    elif ask.picks:
        low = ask.start.timestamp() if ask.start else float("-inf")
        high = ask.end.timestamp() if ask.end else float("inf")
        kept = [(r, h) for r, h in kept if h is not None and low <= now.timestamp() - h * 3600 < high]
    if ask.order == OLD:
        kept.sort(key=lambda x: (x[1] is None, -(x[1] or 0)))
    return [r for r, _ in kept]


# A stretch the table read before, said by itself ("9월에 만든", "지난주", "최근 30일"): its first line is left as it was.
_PLAIN = re.compile(r"(?<!년 )(?<!작년 )(?<!해 )\d{1,2}\s*월(?!\s*\d)|(?:지난|이번)\s*(?:주|달)(?!말)|올해|(?:last|this)\s*(?:week|month)|this\s*year|(?:최근|지난|last|past)\s*(?:\d+\s*(?:개월|일|시간|days?|hours?))", re.I)
_TURNED = re.compile(r"부터|이후|이래|이전|까지|사이|전에|~")
_ONLY_LISTED = re.compile(rf"(?P<mod>.*?)\s*(?<![a-z0-9_.-]){_VM}\s*(?:만|은|는|이|가|을|를|도)?(?:\s*(?:목록|리스트|이름만?))?(?:\s*\d{{1,3}}\s*(?:개|대)(?:만)?)?(?:\s*(?:몇\s*(?:대|개)[가-힣]*|있(?:어요?|나요?)))?(?:\s*(?:알려|보여)\s*(?:줘요?|주세요))?\s*[?.!~]*", re.I)


_BARE_SIZE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s*(?:gib|gb|tib|tb|mb|기가|테라)(?:\s*(?:이상|이하|초과|미만|넘는|짜리))?|(?<![\w.])\d+\s*v?cpu(?:\s*(?:이상|이하|초과|미만|넘는))?", re.I)


def sizes_unread(text: str) -> Tuple[str, ...]:
    """"16GB 이상" with no word on whether it is memory or disk, "4cpu": no condition of this list."""
    return tuple(dict.fromkeys(m.group(0).strip() for m in _BARE_SIZE.finditer(text or "")))[:2]


def beside(request: str, now: datetime) -> str:
    """Every word of the sentence beside its period that no condition here reads, "" for none."""
    others = _others(request, now)
    return ", ".join(filter(None, (others, *(s for s in sizes_unread(request) if s not in others.lower()))))


def _others(request: str, now: datetime) -> str:
    """The words of a list's sentence beside its period, before the VMs: "web" of "만든 지 90일 넘은 web VM"."""
    text = _in_korean(request, now)
    made = _MADE.search(text)
    m = _ONLY_LISTED.fullmatch(text)
    if not made or not m or re.search(_VM, m.group("mod"), re.I):
        return ""
    rest = _period(_MADE.sub(" ", m.group("mod"), count=1), now)[0]
    rest = re.sub(rf"(?:^|(?<=\s)){_ON_OFF}(?=\s|$)", " ", rest)
    rest = re.sub(r"^\s*(?:에|의|인|된)?\s+|\s+(?:에|의|인|된)?\s*$", " ", f" {rest} ")
    rest = re.sub(r"\s*(?:에\s*있는|에서|의)\s*$", "", rest.strip())
    words = " ".join(w for w in rest.split() if _FILL.sub("", _LIST.sub(" ", w)))
    return words if words and not _OLD_ONES.search(words) else ""


def picked_said(ask: Asked) -> str:
    """"작년(2025-01-01~2025-12-31)에 만든 VM", the VMs a period picks."""
    return f"{ask.said} VM" if ask.aged else f"{ask.said}{'' if re.search(r'(?:부터|까지)(?:[(]|$)', ask.said) else '에'} 만든 VM"


def line(request: str, now: datetime, before: List[Row], rows: List[Row]) -> str:
    """What the first line says of the period: which VMs these are, those whose creation time vCenter does not have, and what was not read."""
    found = read(request, now)
    no_length = with_no_length(request) or found.ask is None and of_the_table(request, now) is not None
    ask, said = (None if rows else of_the_table(request, now)) if no_length else found.ask, []
    if found.unread:
        said.append(f"문장의 {', '.join(found.unread)} 은(는) 생성일 조건으로 적용하지 않았습니다.")
    if ask is not None and ask.picks:
        what = picked_said(ask)
        unknown = sum(1 for r in before if r.get("age_days") is None)
        if not rows:
            return (f"{what}이 있는지 확인할 수 없습니다 — VM {unknown}대 모두 생성일을 알 수 없습니다." if unknown == len(before) else
                    f"{what}은 없습니다(전체 VM {len(before)}대)." + (f" 생성일을 모르는 {unknown}대는 확인하지 못했습니다." if unknown else ""))
        text = _in_korean(request, now)
        if ask.aged or not found.whole or re.search(r"지지난|저저번|전전|생긴|추가된", request or "") or not _PLAIN.search(text) or _TURNED.search(text):
            said.append(f"{what}만 골랐습니다." + (f" 생성일을 모르는 {unknown}대는 넣지 않았습니다." if unknown else ""))
    if no_length and rows and not re.search(r"만들어\s*(?:줘|주|달라)", request):         # not "VM 하나 새로 만들어주세요"
        said.append(f"기간을 말하지 않아 최근 {THIRTY}일({now - snapshot_ask.timedelta(days=THIRTY):%Y-%m-%d}부터)로 읽었습니다.")
    if order_of(request, now) == OLD and rows:
        said.append("생성일이 오래된 순입니다.")
    if found.elsewhere:
        said.append(f"문장의 {', '.join(found.elsewhere)} 은(는) 조건으로 적용하지 않았습니다.")
    others = beside(vm_counts._bounds((request or "").lower())[1] if sizes_unread(request) else request, now) if not found.elsewhere and ask is not None and ask.picks and not found.whole else ""
    if others:
        said.append(f"문장의 '{others}' 은(는) 조건으로 적용하지 않았습니다.")
    return " ".join(said)


def not_applied_beside(request: str, now: datetime) -> str:
    """For the table of another sweep, which has no creation date ("esx08 에 있는 만든 지 90일 넘은 VM")."""
    found = read(request, now)
    if found.unread or found.ask is None or not found.ask.picks:
        return ""
    said = re.sub(r"[(].*?[)]", "", found.ask.said)
    return f"문장의 '{said}' 은(는) 생성일 조건으로 적용하지 않았습니다."
