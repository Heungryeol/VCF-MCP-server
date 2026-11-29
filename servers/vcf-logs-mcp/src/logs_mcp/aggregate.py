"""Counts of log lines by time, by host and by the value of a field, asked of the store as an aggregation.

The tools count by reading lines (the first and last 1,000 of a window), so a count by hour or by client was
"not supported" (fieldquery.py, #738). `brcm-setup logs-probe` on the 159 lab (2026-11-19) showed that the store
answers `aggregations` of the 9.1 QueryRequest, one aggregation a request, with the answer under
`aggregations` as {"buckets": [...], "truncated": false, "total": n}:

- date_histogram (fixed_interval "1h"): bucket {"key": ["<epoch ms>"], "field": [...], "doc_count": n, "values": []}
- multi_terms (terms [{"field": f}], size 5): the same bucket with the value in "key"
- value_count on a field that exists: {"buckets": [{"key": [], "field": [], "values": [{"name": "n", "value": N}]}]}
- the counts are the store's, not capped at the 10,000 of `events.total` (one host: 17,757,171 lines in a day)

Not wired: max / avg / sum. `max` answered HTTP 500 on a text field and the lab has no numeric field to try, so a
sentence that filters or ranks on a value ("ServerTime 60초 넘는") stays "not supported". A field the store does not
have answered TIMEOUT (ServerTime, TotalTime on the lab); a field it has answered at once (hostname).
size 10 of multi_terms was not run on a store (the probe asked for 5).

로그 줄을 읽어서 세지 않고 저장소의 집계(aggregations)로 세는 질문: 시간대별, 호스트별, 필드 값별, 필드가 있는 줄 수.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from .fieldquery import THRESHOLD, _FIELD

# multi_terms rows asked for: the probe asked 5; a host or value table of ten still fits the cap.
TOP_VALUES = 10
# Rows of a time table shown: a day by the hour is 24; more are the busiest ones, in time order.
TIME_ROWS = 24

_COUNT = re.compile(r"몇\s*건|몇\s*개|몇\s*줄|건수|줄\s*수|세어|세\s*줘|센\s*다|\bcount\b|집계|how\s*many", re.I)
_TIME_BY = re.compile(r"시간대\s*별|시간\s*별|시간\s*단위|시간당|\bhourly\b|per\s*hour|by\s*hour", re.I)
_HOST_BY = re.compile(r"호스트\s*별|서버\s*별|장비\s*별|per\s*host|by\s*host", re.I)
_FIELD_BY = re.compile(r"(?P<f>" + _FIELD.pattern + r")\s*(?:값\s*)?(?:별|마다)", re.I)
_HAS = re.compile(r"찍힌|있는|들어\s*있는|추출(?:된|돼)|채워진|값이\s*있는", re.I)


@dataclass(frozen=True)
class CountAsk:
    kind: str           # "time" | "host" | "field" | "has"
    field: str = ""     # the field named, as the sentence spells it ("ServerTime")


def asks_counts(request: str, quoted: bool = False) -> Optional[CountAsk]:
    """The count the sentence asks for, or None when it asks for anything else.

    `quoted`: the sentence quotes a phrase, so a field name inside the quotes is the text the lines must hold, not
    a field to count by. A field named without being counted by ("ServerTime 이 찍힌 로그를 시간대별로") is not
    answered: counting every line by the hour would read as the count of the lines that hold it.
    """
    r = request or ""
    if not _COUNT.search(r) or THRESHOLD.search(r):
        return None
    by = _FIELD_BY.search(r)
    if by:
        return CountAsk("field", by.group("f"))
    named = _FIELD.search(r)
    if named and not quoted:
        if _HAS.search(r) and not (_TIME_BY.search(r) or _HOST_BY.search(r)):
            return CountAsk("has", named.group(0))
        return None
    if _HOST_BY.search(r):
        return CountAsk("host")
    if _TIME_BY.search(r):
        return CountAsk("time")
    return None


def interval_of(span_ms: int) -> Optional[Tuple[str, str]]:
    """(fixed_interval, how it is said) for a window, or None when it is too long for a time table.
    Whole-hour steps, so the bucket labels in KST are round times."""
    hours = span_ms / 3_600_000
    if hours <= 3:
        return "10m", "10분"
    if hours <= 72:
        return "1h", "1시간"
    if hours <= 24 * 14:
        return "6h", "6시간"
    return None


def aggregation_of(ask: CountAsk, time_field: str, host_field: str, step: str = "1h") -> Dict[str, Any]:
    """The one aggregation of a request (the probe sent one at a time, so the answer has one shape)."""
    if ask.kind == "time":
        return {"per_time": {"date_histogram": {"field": time_field, "fixed_interval": step}}}
    if ask.kind == "host":
        return {"by_host": {"multi_terms": {"terms": [{"field": host_field}], "size": TOP_VALUES}}}
    if ask.kind == "field":
        return {"by_value": {"multi_terms": {"terms": [{"field": ask.field}], "size": TOP_VALUES}}}
    return {"n": {"value_count": {"field": ask.field}}}


def read_buckets(response: Dict[str, Any]) -> Optional[Tuple[List[Dict[str, Any]], bool, Optional[int]]]:
    """(buckets, truncated, total) of an aggregation answer, or None when the store answered without one.
    `total` is the store's own number of groups (None when it did not say): more than the buckets received means the
    answer is a part of it (#746 Q746-3)."""
    agg = (response or {}).get("aggregations")
    if not isinstance(agg, dict):
        return None
    total = agg.get("total")
    total = total if isinstance(total, int) and not isinstance(total, bool) and total >= 0 else None
    return [b for b in agg.get("buckets") or [] if isinstance(b, dict)], bool(agg.get("truncated")), total


def received_part(kind: str, got: int, truncated: bool, total: Optional[int]) -> Optional[str]:
    """How much of the groups the store sent, said as "k/m", when the answer is a part of it; None when it is whole.
    A time table is whole only when no bucket is missing. A host or value table asks for the top TOP_VALUES, so
    more groups than rows is what it asked for: it is partial only when the store sent fewer rows than it asked."""
    if kind == "time":
        missing = total is not None and total > got
    else:
        missing = total is not None and total > got and got < TOP_VALUES
    if not (truncated or missing):
        return None
    return f"{got}/{total}" if total is not None and total > got else f"{got}"


def _count(bucket: Dict[str, Any]) -> int:
    try:
        return int(bucket.get("doc_count") or 0)
    except (TypeError, ValueError):
        return 0


def time_rows(buckets: List[Dict[str, Any]]) -> List[Tuple[int, int]]:
    """(bucket start ms, lines) in time order; a bucket whose key is not a time is dropped."""
    out: List[Tuple[int, int]] = []
    for b in buckets:
        key = b.get("key")
        try:
            out.append((int(str(key[0] if isinstance(key, list) else key)), _count(b)))
        except (TypeError, ValueError, IndexError):
            continue
    return sorted(out)


def value_rows(buckets: List[Dict[str, Any]]) -> List[Tuple[str, int]]:
    """(value, lines), the busiest first. A bucket with several keys joins them."""
    out: List[Tuple[str, int]] = []
    for b in buckets:
        key = b.get("key")
        label = " / ".join(str(k) for k in key) if isinstance(key, list) else str(key)
        out.append((label, _count(b)))
    return sorted(out, key=lambda r: (-r[1], r[0]))


def counted_lines(buckets: List[Dict[str, Any]]) -> Optional[int]:
    """The N of a value_count answer ({"values": [{"name": "n", "value": N}]}), or None."""
    for b in buckets:
        for v in b.get("values") or []:
            if isinstance(v, dict) and v.get("name") == "n":
                try:
                    return int(v.get("value") or 0)
                except (TypeError, ValueError):
                    return None
    return None


def busiest(rows: List[Tuple[int, int]], keep: int) -> List[Tuple[int, int]]:
    """At most `keep` rows of a time table: the busiest ones, shown in time order."""
    if len(rows) <= keep:
        return rows
    top = sorted(rows, key=lambda r: (-r[1], r[0]))[:keep]
    return sorted(top)
