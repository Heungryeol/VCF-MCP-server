"""Which week a sentence means: "지난주" is last Monday 00:00 to this Monday 00:00, "이번 주" this Monday 00:00 to now.

Admin decision 2026-12-22, replacing the one of 2026-10-20 that read both as the last seven days. The two then named one
window, so "이번 주 알림" and "지난주 알림" had the same answer, and vCenter ("지난주 생성된 VM") read the calendar week
while Operations did not. "지난 7일", "최근 일주일" and "지난 1주" are lengths and stay the last seven days.

One place decides the kind so that the window and the words that explain it (the alert head line, the vMotion label)
cannot disagree.
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Optional, Tuple

_LAST = r"(?:(?:지난|저번)\s*주(?![일말])|last\s+week(?!end))"
_THIS = r"(?:이번\s*주(?!말)|금주|this\s+week(?!end))"
_LAST_RE, _THIS_RE = re.compile(_LAST), re.compile(_THIS)
# "지난주부터" is open-ended: cut at this Monday it would lose the days up to now, which is what is asked.
_SINCE = re.compile(_LAST + r"\s*(?:부터|이후|이래)|(?<![a-z])(?:since|from)\s+" + _LAST)
_TO_YESTERDAY = re.compile(r"어제\s*까지|(?<![a-z])(?:until|till|to|through)\s+yesterday")
# The base of a comparison with no second period read beside it ("지난주 대비 늘어난 VM", "지난주보다"): the answer has to
# reach now, and last week alone would measure the change inside last week. These keep the last seven days.
# Two weeks set against each other are read one side at a time (trend.split_periods) and do not come here.
_BASE = re.compile(rf"(?:{_LAST}|{_THIS})\s*(?:의|과|와|랑|이랑|하고|에)?\s*(?:대비|보다|비해|비하|비교|(?:vs|versus)(?![a-z0-9_-]))"
                   rf"|(?<![a-z0-9_.-])(?:vs\.?|versus|than|compared\s+(?:to|with))\s+(?:{_LAST}|{_THIS})")
# The week words are inside another word here: "지지난주" is the week before last, "지난 주요 알림" the past main alerts.
# "last weekend" / "this weekend" too. No calendar week was asked, so they keep the seven days they had. "in the last week" is
# a length, as "past week" is: the article makes it the week up to now ("last week's" and a bare "last week" stay the calendar's).
_NOT_A_WEEK = re.compile(r"(?:지지난|저저번)\s*주|(?:지난|저번|이번)\s*주요\s*[가-힣a-z]|(?:last|this)\s+weekend"
                         r"|(?<![a-z])(?:in|over|during|for|within)\s+the\s+last\s+week(?!end|['’]s)")

# "지난주 말고 이번 주" is this week. With no other week said ("지난주 말고 오늘") the seven days stay: last week alone would be
# exactly the days turned down. "지난주 아니면 이번 주" is "or": both.
_TURNED_DOWN = re.compile(rf"(?:{_LAST}|{_THIS})\s*(?:는|은|가|것은|거는|건)?\s*(?:말고|빼고|제외|아[니닌](?!면)|대신)|(?<![a-z])(?:not|except)\s+(?:{_LAST}|{_THIS})")

SEVEN, LAST, THIS, BOTH, SINCE = "seven", "last", "this", "both", "since"


def kind(request: str) -> str:
    """The week the sentence says: one of the five above, "" for none. Weekdays, weekends and dates are the caller's."""
    low = (request or "").lower()
    if _NOT_A_WEEK.search(low):
        return SEVEN
    kept = _TURNED_DOWN.sub(" ", low)
    if kept != low:
        return kind(kept) or SEVEN
    last, this = _LAST_RE.search(low), _THIS_RE.search(low)
    if not last and not this:
        return ""
    if _BASE.search(low):
        return SEVEN
    if last and _SINCE.search(low):
        return SINCE
    return BOTH if last and this else LAST if last else THIS


def span(request: str, now_ms: int, tz: _dt.tzinfo) -> Optional[Tuple[int, int]]:
    """(start, end) in epoch ms for the week said, on the calendar of `tz`; None when no week is said."""
    which = kind(request)
    if not which:
        return None

    def ms(d: _dt.datetime) -> int:
        return int(d.timestamp() * 1000)
    if which == SEVEN:
        return now_ms - 7 * 86_400_000, now_ms
    today = _dt.datetime.fromtimestamp(now_ms / 1000, tz).replace(hour=0, minute=0, second=0, microsecond=0)
    monday = today - _dt.timedelta(days=today.weekday())
    before = monday - _dt.timedelta(days=7)
    if which == LAST:
        return ms(before), ms(monday)
    if which == THIS:
        return ms(monday), now_ms
    return ms(before), (ms(today) if which == SINCE and _TO_YESTERDAY.search((request or "").lower()) else now_ms)


def words(request: str) -> str:
    """How the week was read, for the first line. A model once dropped the reading and kept the dates, so the dates
    are always printed beside it."""
    which = kind(request)
    if which == SEVEN:
        return ("지난주" if re.search(r"지난|저번|last", (request or "").lower()) else "이번 주") + "(last 7 days)"
    return {LAST: "지난주(last week, 월~일)", THIS: "이번 주(this week, 월요일 0시부터)",
            BOTH: "지난주~이번 주(last week and this week)",
            SINCE: "지난주부터(since last week, 월요일 0시부터)"}.get(which, "")


def as_seven_days(request: str) -> str:
    """The sentence with its week words written as "지난 7일", for the two-period table (tools._compare_periods) only.

    That table sets totals side by side (alert counts, CRITICAL+IMMEDIATE) and reads one-day buckets cut at 09:00 KST:
    on a Tuesday the day and a half of this week against seven days of last week shows a drop nobody had, and on a
    Monday morning this week has no bucket at all. It keeps seven days against the seven before, as it was; the dates
    are in its first line. A weekday beside the week ("지난주 수요일") is that day and is left alone.
    """
    if re.search(r"[월화수목금토일]요일", request or "") or not kind(request):
        return request
    return re.sub(f"{_LAST}|{_THIS}", "지난 7일", request, flags=re.I)
