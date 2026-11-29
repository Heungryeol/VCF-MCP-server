"""시간대 조건: 기간 안에서 어느 시각·요일만 볼지("업무 시간", "주말", "야간", "매일 14시~16시"),
그리고 시각(0~23시)별 평균("하루 중 가장 높은 시간대").

2026-10-19 사용자: "시간대" 같은 조건을 더 읽어야 함. 기간(언제부터 언제까지)과 달리 그 기간 안에서
어느 시각만 볼지다 -- 기간을 1시간 묶음으로 받아 KST 시각·요일로 거른다.

tools.py 의 ToolService 에서 옮겼다(2026-10-19 리팩토링). ToolService 의 같은 이름(_time_mask,
_asks_hour_profile, _mask_series, _hour_profile …)은 얇은 위임으로 남는다 -- _metric_query 와
기간을 못 읽었을 때의 안내, 테스트가 그 이름을 부른다. 기간 해석(_parse_time_range)은 tools.py 에 그대로 둔다.
"""
from __future__ import annotations

import datetime as _dt
import re

from . import suggest
from .api_client import unit_of

KST = _dt.timezone(_dt.timedelta(hours=9))

WEEKDAYS = frozenset(range(5))
HOUR_RANGE = re.compile(
    r"(오전|오후|아침|저녁|밤|새벽|am|pm)?\s*(\d{1,2})\s*시\s*(?:부터|~|-|에서)\s*"
    r"(오전|오후|아침|저녁|밤|새벽|am|pm)?\s*(\d{1,2})\s*시(?:\s*(?:까지|사이))?")
DAILY = re.compile(r"매일|날마다|시간대|마다|every\s*day|daily")
# 과거·저번 + 수는 "지난" + 수와 같은 상대 기간이다(#767 O-53) -- 없으면 "과거 7일 오후 2시부터 4시까지" 가 오늘 14~16시로 읽혔다.
# 과거/저번 + a count is the same relative period as 지난 + a count (#767 O-53): without it "과거 7일 오후 2시부터 4시까지"
# was read as today 14:00-16:00.
RELATIVE_SPAN = re.compile(r"(?:지난|최근|past|last)\s*\d+|(?<![가-힣])(?:과거|저번)\s*\d+|\d+\s*(?:개월|달|주|일)\s*(?:간|동안)")


def time_mask(request: str):
    """(설명, 볼 시각 집합, 볼 요일 집합, 시간대 말을 뺀 질문) 또는 None. 요일은 월=0."""
    low = request.lower()
    days = hours = None
    label = []
    if re.search(r"주말|(?<![\w-])weekends?(?![\w-])", low):
        days, label = frozenset({5, 6}), ["주말(weekend)"]
    elif re.search(r"평일|주중|weekday", low):
        days, label = WEEKDAYS, ["평일(weekdays)"]
    if re.search(r"업무\s*시간|근무\s*시간|business\s*hours|working\s*hours", low):
        hours = frozenset(range(9, 18))
        if days is None:
            days, label = WEEKDAYS, ["평일(weekdays)"]
        label.append("업무 시간 09~18시(business hours)")
    elif re.search(r"야간|(?<![\w-])night(?![\w-])", low):
        hours = frozenset(list(range(22, 24)) + list(range(0, 6)))
        label.append("야간 22~06시(night)")
    elif re.search(r"새벽(?!\s*\d)", low):
        hours = frozenset(range(0, 6))
        label.append("새벽 00~06시(early morning)")
    else:
        # Hyphen and am/pm ranges ("매일 9-18시", "9am-6pm") were not read, so the answer silently covered whole
        # days (independent QA #41). Rewrite them into the 시~시 form HOUR_RANGE knows; "3-4시간" is a duration.
        low = re.sub(r"(?<![\d:])(\d{1,2})\s*(am|pm)\s*(?:-|~|to)\s*(\d{1,2})\s*(am|pm)(?![a-z])",
                     lambda g: f"{'오전' if g[2] == 'am' else '오후'} {g[1]}시~{'오전' if g[4] == 'am' else '오후'} {g[3]}시",
                     low)
        low = re.sub(r"(?<![\d:.])(\d{1,2})\s*-\s*(\d{1,2})\s*시(?!간)", r"\1시~\2시", low)
        m = HOUR_RANGE.search(low)
        # "오후 2시부터 4시까지" 만 있으면 오늘의 그 시각(기간)이다. 매일·시간대·요일·상대 기간이
        # 함께 있을 때만 매일의 그 시각(시간대)으로 본다.
        if m and (DAILY.search(low) or days is not None or RELATIVE_SPAN.search(low)):
            def hour(ampm, h):
                h = int(h)
                if ampm in ("오후", "저녁", "밤", "pm") and h < 12:
                    h += 12
                return h % 24
            h1 = hour(m.group(1), m.group(2))
            h2 = hour(m.group(3) or (m.group(1) if int(m.group(4)) > int(m.group(2)) else None),
                      m.group(4))
            if h2 == h1:
                h2 = (h1 + 1) % 24
            hours = frozenset(range(h1, h2) if h1 < h2 else list(range(h1, 24)) + list(range(0, h2)))
            label.append(f"매일 {h1:02d}~{h2:02d}시(daily)")
            low = low[:m.start()] + " " + low[m.end():]
    if days is None and hours is None:
        return None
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
                           r"|last\s+night", re.I)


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
