"""Two answers to one question, compared whole: the clock between them allowed for, and nothing else.

An answer names its window to the minute ("12-25 05:26 ~ 12-26 05:26"), in its lines, its chart titles and its chips, and two answers asked one
after the other may stand on either side of a minute. Each test that compared them had a mask of its own or none, and main went red on one after
another (#912, #1221, #1225, #1230). A mask over each text by itself was no cure: what it hid turned with the hour too (#1231 QA, 00:59 -> 01:01).
So the two are read together: `still(a) == still(b)` when the words are the same and each time in one is the time at that place in the other or
went on from it by a few minutes. A minute, an hour and midnight that turned between them all are; another day or a window of another length is
not, since a wrong period is what such a test is there to see.

What it cannot tell from the text and lets pass: a window or a time that lies wholly a few minutes off ("09:00 ~ 18:00" and "09:10 ~ 18:10"), one
from the same start to an end that is now or a few minutes ago, and two digits with a colon that are no time ("10:20" and "10:21"). What it calls
different though both are right: "today" and "yesterday" asked on either side of midnight, and a chart that writes the year from New Year on.
To find a comparison without it, run the tests with a clock that goes a second at every reading.

(한국어: 같은 질문의 두 답을 통째로 견줄 때, 같은 자리의 시각이 20분 안에서 흘러간 것만 봐준다. 다른 날짜·다른 길이의 기간은 다르다고 한다.)
"""
import datetime
import re

KST = datetime.timezone(datetime.timedelta(hours=9))
APART = datetime.timedelta(minutes=20)                                      # what two answers of one test may be apart. Two periods may be nearer: see _window
_GROWN = datetime.timedelta(minutes=5)                                     # and a window that grows up to now: less, since only its end tells it from another
_MINUTE, _A_DAY = datetime.timedelta(minutes=1), datetime.timedelta(days=1)
_WEEK = "월화수목금토일"
_HOUR = r"\d\d:\d\d(?::\d\d)?(?![\d:])"
_DATE = rf"(?:\d{{4}}-)?\d\d-\d\d(?:\([{_WEEK}]\))?"                       # Operations writes the weekday: "12-19(토) 07:36"
_NO_MORE = r"(?![0-9A-Za-z:-])"
_FREE = r"(?:(?<![\w.:-])|(?<=\\n))"                                        # "esx01-02" is a name; a line's first word in a dumped answer stands behind "\\n"
_STAMP = rf"{_DATE}(?:[ T]{_HOUR}|{_NO_MORE})"
_TITLE = rf"{_DATE}(?:[ T]{_HOUR}| \d\d \d\d(?!\d)|{_NO_MORE})"                # a pie's title has no colon ("12-25 13 48 ~ 12-26 13 48")
_TIME = re.compile(rf"{_FREE}(?:(?P<start>{_TITLE}) ~ (?P<end>{_TITLE}|{_HOUR})|(?P<stamp>{_STAMP})|(?P<hour>{_HOUR}))"
                   r"|\b(?P<epoch>1[78]\d{11})\b|(?P<ago>(?<=직전 )\d+(?=분))")
_PARTS = re.compile(rf"(?:(\d{{4}})-)?(\d\d)-(\d\d)(?:\(([{_WEEK}])\))?(?:[ T](.+))?")


def _now():
    return datetime.datetime.now(KST).replace(tzinfo=None)


def _of_day(clock):
    hour, minute, second = ([int(n) for n in re.split("[: ]", clock or "00:00")] + [0])[:3]      # vCenter writes no hour at 00:00
    return datetime.timedelta(hours=hour, minutes=minute, seconds=second)


def _moments(stamp):
    """The moments a stamp may be: one with no year is of any of three, so that 12-31 and 01-01 are neighbours."""
    year, month, day, _, clock = _PARTS.fullmatch(stamp).groups()
    this = _now().year
    for one in [int(year)] if year else (this - 1, this, this + 1):
        try:
            yield datetime.datetime(one, int(month), int(day)) + _of_day(clock)
        except ValueError:                                                  # 02-29 of another year, or no date at all ("10-45")
            continue


def _went(a, b):
    """How far the clock went from stamp a to stamp b; None for two that are not one stamp a while later."""
    if a == b:
        return datetime.timedelta(0)
    (year_a, *_, week_a, clock_a), (year_b, *_, week_b, clock_b) = (_PARTS.fullmatch(stamp).groups() for stamp in (a, b))
    apart = [y - x for x in _moments(a) for y in _moments(b)]
    if not apart or bool(year_a) != bool(year_b) or bool(week_a) != bool(week_b):
        return None
    apart = min(apart, key=abs)
    if week_a:
        days = round((apart + _of_day(clock_a) - _of_day(clock_b)) / _A_DAY)
        if (_WEEK.index(week_b) - _WEEK.index(week_a) - days) % 7:
            return None
    if clock_a or clock_b:
        return apart if abs(apart) <= APART else None
    # Two dates with no hour: yesterday's and today's, right after midnight, or they are two days.
    now = _now()
    midnight = now - _of_day(f"{now:%H:%M:%S}") - datetime.timedelta(microseconds=now.microsecond)
    turned = now - midnight <= APART and {midnight, midnight - _A_DAY} <= {*_moments(a), *_moments(b)}
    return apart if turned and abs(apart) == _A_DAY else None


def _window(a, b):
    """Both ends went on alike, or only the end did and it is now. A start that went on under an end that stands is another window."""
    ends = [found["end"] if "-" in found["end"] else f"{_day(found['start'])} {found['end']}" for found in (a, b)]
    start, end = _went(a["start"], b["start"]), _went(*ends)
    if start is None or end is None:
        return False
    if start:
        return abs(end - start) <= _MINUTE and bool(end)
    return not end or abs(end) <= _GROWN and any(-_MINUTE <= _now() - moment <= _GROWN for moment in _moments(ends[end > datetime.timedelta(0)]))


def _day(stamp):
    return re.match(_DATE, stamp)[0]


def _near(a, b):
    if a[0] == b[0]:
        return True
    if a["start"]:
        return _window(a, b)
    if a["stamp"]:
        return _went(a["stamp"], b["stamp"]) is not None
    if a["hour"]:
        apart = abs(_of_day(a["hour"]) - _of_day(b["hour"]))
        return min(apart, _A_DAY - apart) <= APART
    return abs(int(a[0]) - int(b[0])) * (datetime.timedelta(milliseconds=1) if a["epoch"] else _MINUTE) <= APART


def _kind(found):
    return f"\0{'start' if found['start'] else found.lastgroup}\0"


def same(a, b):
    a, b = str.__str__(a), str.__str__(b)
    if _TIME.sub(_kind, a) != _TIME.sub(_kind, b):
        return False
    return all(_near(x, y) for x, y in zip(_TIME.finditer(a), _TIME.finditer(b)))


class Still(str):
    """A text that equals another by `same`, so that it can stand in the tuples, lists and dicts the tests compare."""

    __hash__ = None                                                         # near is not transitive: no key of a set or a dict

    def __eq__(self, other):
        return same(self, other) if isinstance(other, str) else NotImplemented

    def __ne__(self, other):
        return not self == other

    def split(self, *args):
        return [Still(part) for part in super().split(*args)]


def still(text):
    return Still(text)


def kinds(texts):
    """The different ones among them, as a set of them would be."""
    found = []
    for text in map(still, texts):
        if text not in found:
            found.append(text)
    return found


def chips(out):
    """The next questions of an answer, still: a chart's chip names its window too."""
    return None if out.get("next") is None else [still(q) for q in out["next"]]
