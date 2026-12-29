"""Which week a sentence means: "지난주" is last Monday 00:00 to this Monday 00:00, "이번 주" this Monday 00:00 to now, on the
calendar of VC_TZ (admin decision 2026-12-22; "지난주 생성된 VM", vim_client._created_refine, read it so already).

The words are Operations' (vcf-ops-mcp, product_mcp/weekspan.py), copied: a product server imports no other product.
test_week_calendar_1222 reads both files and holds the two to one reading.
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


def span(request: str, now: _dt.datetime) -> Optional[Tuple[_dt.datetime, _dt.datetime]]:
    """(start, end) of the calendar week said, in the zone of `now`; None when no week is said or its words keep the seven
    days (SEVEN)."""
    which = kind(request)
    if which in ("", SEVEN):
        return None
    today = now.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    monday = today - _dt.timedelta(days=today.weekday())
    before = monday - _dt.timedelta(days=7)
    if which == THIS:
        return monday, now
    if which == LAST:
        return before, monday
    return before, today if which == SINCE and _TO_YESTERDAY.search((request or "").lower()) else now
