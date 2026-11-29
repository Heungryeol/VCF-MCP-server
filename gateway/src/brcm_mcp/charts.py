"""Mermaid charts beside the tables (admin, 2026-10-29): gantt for what has a start and an end, pie for
what has a share of a whole -- drawn in the gateway from the products' own answers.

Open WebUI draws mermaid, so an answer that already carries the rows of a chart gets the chart too:
Operations' ACTIVE alert list (severity pie, alerts on a time axis), the logs' pattern table (first~last
spans, counts), vCenter's triggered alarms (fired-at axis, red/yellow), and the gateway's own issues/incident
merges, and one datastore's space composition (its VMs, the files no VM owns, the free space: admin 10-31 02:16 --
not the fleet's used-space shares, which say nothing). The rule the admin set: both the table and
the charts when they fit the cap; past the cap the charts become follow-up chips ("진행 중 알림 간트
차트로 그려줘") that answer with the chart alone -- a second question, not a second call inside one.

Nothing in servers/ changes for this (root CLAUDE.md rule 1): the gateway reads the answer the product
gave and appends to it, and a chart follow-up re-asks the product the base question it was drawn from.
Mermaid's parsers take ":" "," "#" ";" as syntax in task names and quotes in pie labels, so every label
passes through `safe` -- an alert title with a colon broke the whole gantt, not one row.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from .incident import _chars, _rows, _trim
from .vmtopo import first_fitting, wire_len

ROUTE = "gateway:chart"                          # pre_route's target for a chart follow-up sentence
KST = _dt.timezone(_dt.timedelta(hours=9))
# 159 (2026-11-04, #271): #255 took the 읽는 법 line off the pie (the legend's [16] and the slice's 62% say it
# already), but these two notes still told the model to print "the `※ 읽는 법` line under each". A pie-only answer
# has none, so the note named a line that is not in `reply` -- and that answer is the one that looped, 3 times in 6,
# repeating one headline sentence 587 times for 78 seconds until the connection dropped. A note must describe the
# reply it travels with: what READING holds is the one truth about which charts carry that line.
NOTE = ("Print the chart blocks exactly as they are, after the table: the ```mermaid "
        "fenced block, and, where the block has one, the `※ 읽는 법` line under it; do not retype, reorder or summarise them. "
        "A chart the user asks for later is a NEW tool call with their sentence as written -- never draw one from memory.")
# The 159 run (2026-10-29): after the pie, "진행 중 알림 간트 차트로 그려줘" got a gantt the model invented
# (dates in 2025) with no tool call, and "지난 7일 로그 패턴 간트 차트로 그려줘" went to Logs reworded
# without the chart words. The note under a chart answer says it in so many words.
ALONE_NOTE = ("Print `reply` as is -- every line of it verbatim, the mermaid block(s) included, and nothing else. Any other chart the user asks "
              "for next (간트/원형) is a NEW tool call with their sentence unchanged; never draw it yourself.")
GANTT_ROWS = max(3, int(os.getenv("BRCM_CHART_ROWS", "12") or 12))      # a row is ~60 chars under the cap
# chart_only's shrink ladder -- the ONLY place a chart shrinks to fit the cap (attach() is whole-or-chip;
# its docstring names that policy). Each step re-renders the gantt and its table together, so the title's
# "n/m" and the table rows cannot disagree about what was drawn. One named tuple instead of two inline
# copies: unnamed, the two fitting policies read as one (#319, 2026-11-06).
SHRINK_ROWS = (GANTT_ROWS, 8, 5, 3)
# A chart drawn once is remembered for a while (BRCM_CHART_MEMORY seconds, default 15 min) under the question
# its chip re-asks: "지난 7일 로그 패턴 간트 차트로 그려줘" after the issues summary re-asked Logs the same 7-day
# question and got no pattern rows the second time (Logs samples 2,000 of 44M lines; 159 11-02 02:13), so the
# chip said "그릴 데이터가 없음" for a gantt the summary had just left as a chip. The remembered chart answers then.
MEMORY_SECS = max(0, int(os.getenv("BRCM_CHART_MEMORY", "900") or 0))
_REMEMBERED: Dict[Tuple[str, str, str], Tuple[float, "Chart"]] = {}      # (kind, tool, base) -> (when, chart)
_ALL_TOOLS = ("vcenter_query", "ops_query", "logs_query")


def _remember(charts: List["Chart"]) -> None:
    import time
    # 한 답이 남긴 차트는 같은 시각 -- "주요 이슈" 답은 알림 간트와 로그 패턴 간트 둘을 남기는데, 따로 찍으면 뒤에 기억된
    # Logs 것이 "가장 새것" 이 되어 "해당 알람 간트" 가 로그 패턴을 그렸다(A 리뷰 #366). recent_any 의 동률은 답의 순서로.
    # One answer, one timestamp: the issues summary leaves two gantts, and separate stamps made the later Logs one
    # the newest (A's review on #366); recent_any keeps the first on a tie.
    now = time.time()
    for c in charts:
        base = base_question(c.followup, _ALL_TOOLS)
        if base:
            # 같은 키를 덮어쓰면 dict 의 자리(삽입 순서)가 그대로라 동률에서 먼저 들어간 옛 키가 이긴다 -- 로그 패턴을 먼저 본
            # 뒤 "주요 이슈" → "해당 알람 간트" 가 다시 로그 패턴을 그렸다(리팩토링 분석 11-07 B-1). 빼고 다시 넣어 답의 순서로.
            # Overwriting keeps the old dict position, so an older key won the tie (refactor analysis 11-07 B-1):
            # pop and re-insert so the order is the answer's.
            _REMEMBERED.pop((c.kind, base[0], base[1]), None)
            _REMEMBERED[(c.kind, base[0], base[1])] = (now, c)


def remembered(kind: str, tool: str, base: str) -> Optional["Chart"]:
    """The chart drawn for (kind, tool, base) within MEMORY_SECS, else None."""
    import time
    got = _REMEMBERED.get((kind, tool, base))
    if not got or MEMORY_SECS <= 0 or time.time() - got[0] > MEMORY_SECS:
        return None
    return got[1]


def forget() -> None:
    _REMEMBERED.clear()


def recent(kind: str, tool: str) -> Optional["Chart"]:
    """The newest remembered chart of `kind` for `tool`, whatever base question drew it, within
    MEMORY_SECS -- what "해당 알람 간트 차트로" points at after a WARNING list (159 11-02 13:05: the chip's
    base question re-asked the tiered list and drew the CRITICAL page instead)."""
    import time
    best = None
    for (k, t, _base), (when, chart) in _REMEMBERED.items():
        if k == kind and t == tool and MEMORY_SECS > 0 and time.time() - when <= MEMORY_SECS:
            if best is None or when > best[0]:
                best = (when, chart)
    return best[1] if best else None


# "해당/이/위/방금/앞의 알람 간트 차트로": the drawing of what was just shown, not of the base question.
_REFERS_BACK = re.compile(r"해당|이\s*(?:알림|알람|표|목록|결과)|위\s*(?:알림|알람|표|목록|결과)|방금|앞의|앞에|지금\s*(?:본|보여)|these|this|above", re.I)


def refers_back(request: str) -> bool:
    return bool(_REFERS_BACK.search(request or ""))


# What a referring sentence names as its subject: "해당 알람 간트" is the alerts' chart, "위 로그 패턴 간트" the patterns'.
# After "주요 이슈" both are remembered, and a chip drawing the log patterns made them the newest: "해당 알람 간트 차트로
# 나타내줘" then drew the patterns (review R750-2 -- A's #366 symptom by another road).
_ALERT_SUBJECT = re.compile(r"알람|알림|경보|alarms?|alerts?", re.I)
# As words: "로그인 실패 알림", "syslog 알람", "login" are no log subject (review R750r2-1).
_LOG_SUBJECT = re.compile(r"로그(?!인)|패턴|(?<![a-z])(?:logs?|patterns?)(?![a-z])", re.I)
ALERT_TOOLS = ("ops_query", "vcenter_query", "nsx_query")


def subject_tools(request: str) -> Optional[Tuple[str, ...]]:
    """The tools whose chart a referring sentence can mean, or None when it names neither alerts nor logs (or both)."""
    alerts, logs = bool(_ALERT_SUBJECT.search(request or "")), bool(_LOG_SUBJECT.search(request or ""))
    if alerts == logs:
        return None
    return ALERT_TOOLS if alerts else ("logs_query",)


def recent_any(kind: str, tools: Optional[Tuple[str, ...]] = None) -> Optional[Tuple[str, "Chart"]]:
    """(tool, chart): the newest remembered chart of `kind` from any tool (or from `tools`) -- a bare "원형 차트로 보여줘"
    after a datastore answer (159 11-02 13:50) names nothing, and the answer just given is what it means."""
    import time
    best = None
    for (k, t, _base), (when, chart) in _REMEMBERED.items():
        if tools is not None and t not in tools:
            continue
        if k == kind and MEMORY_SECS > 0 and time.time() - when <= MEMORY_SECS:
            if best is None or when > best[0]:
                best = (when, t, chart)
    return (best[1], best[2]) if best else None


def bare_chart_ask(request: str) -> bool:
    """A chart sentence with no subject of its own ("원형 차트로 보여줘", "간트로 그려줘")."""
    # _BARE_STRIP is assembled beside the routing patterns it derives from (the follow-up section below).
    return bool(kind_of(request)) and not _BARE_STRIP.sub("", request or "")
PIE_SLICES = 8                                                           # the rest is one "기타" slice


def enabled() -> bool:
    return os.getenv("BRCM_CHARTS", "on").strip().lower() not in ("off", "0", "false", "no")


# The gateway's env file spells Operations' cap OPS_MAX_RESPONSE_CHARS (backends maps it onto API_*): read
# that first -- 159 has OPS_=1500 and no API_, and the charts were measured against the 2,800 default.
_CAP_ENV = {"vcenter": ("VC_MAX_RESPONSE_CHARS",), "ops": ("OPS_MAX_RESPONSE_CHARS", "API_MAX_RESPONSE_CHARS"),
            "logs": ("LOGS_MAX_RESPONSE_CHARS",), "nsx": ("NSX_MAX_RESPONSE_CHARS",)}


def cap(tool: str) -> int:
    """The cap a chart must fit under with its answer: BRCM_CHART_CHARS, else the answering product's own."""
    return _chars("BRCM_CHART_CHARS", *_CAP_ENV.get(tool.split("_", 1)[0], ()))


def now() -> _dt.datetime:
    """The right edge of an open gantt bar; tests pin it."""
    return _dt.datetime.now(KST)


# ------------------------------------------------------------------ mermaid text
_UNSAFE = re.compile(r"[:;#\"`|\[\]{}]")


# A gantt TITLE may hold a colon ("10-26 14:20"): mermaid reads the whole line after `title`; only a task line is split at its colon.
_UNSAFE_TITLE = re.compile(r"[;#\"`|\[\]{}]")


def safe(text: str, n: int = 48, title: bool = False) -> str:
    """A label mermaid will not read as syntax: no colon, semicolon, hash, quote or bracket, cut to `n`.
    title=True keeps the colon (a time of day in a gantt title)."""
    return _trim(re.sub(r"\s+", " ", (_UNSAFE_TITLE if title else _UNSAFE).sub(" ", str(text or ""))).strip(), n) or "-"


_STAMP = re.compile(r"(?:(\d{4})-)?(\d{2})-(\d{2})[ T](\d{2}):(\d{2})")
_CLOCK = re.compile(r"^(\d{2}):(\d{2})$")


def when(text: str, base: Optional[_dt.datetime] = None) -> Optional[_dt.datetime]:
    """A KST datetime from the products' stamps: "2026-10-29 16:00 KST", "10-27 17:03" (the current year),
    or "17:08" on `base`'s day (the logs' span drops the date of a last time on the first's day)."""
    text = (text or "").strip()
    m = _STAMP.search(text)
    if m:
        year = int(m.group(1)) if m.group(1) else now().year
        try:
            got = _dt.datetime(year, int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5)), tzinfo=KST)
        except ValueError:
            return None
        if not m.group(1) and got > now() + _dt.timedelta(days=1):
            # "12-30 23:50" read on January 2nd is last year's December, not this year's (QA F6).
            got = got.replace(year=year - 1)
        return got
    m = _CLOCK.match(text)
    if m and base is not None:
        try:
            return base.replace(hour=int(m.group(1)), minute=int(m.group(2)))
        except ValueError:
            return None
    return None


def _stamp(t: _dt.datetime) -> str:
    return t.astimezone(KST).strftime("%Y-%m-%d %H:%M")


# 간트 제목의 "시작부터 지금까지" 는 어디서 어디까지인지 말하지 않았다(dev-A, 159 11-06: "정확한 시간을 표시해줘"). 제목에 SPAN 을 적어 두면
# Chart.render 가 그려지는 막대의 가장 이른 시작과 가장 늦은 끝(열린 막대는 지금)으로 바꾼다. 막대를 줄여 그리면 구간도 따라 줄어든다.
# A gantt title says SPAN where the time range goes; render() fills it from the bars it draws (a shrunk page's range shrinks with it).
SPAN = "{구간}"


def span_text(bars: List[Tuple[str, str, _dt.datetime, _dt.datetime, str]]) -> str:
    """"10-26 14:20 ~ 11-06 15:05": the first start to the last end of the bars, in KST at the minute, as the axis writes it.
    A range that crosses a year says both years ("2025-10-01 09:00 ~ 2026-10-29 21:00"): without them 13 months read as four weeks
    (#355 QA P3-2). Only then -- the usual title stays as short as it was."""
    if not bars:
        return ""
    first = min(b[2] for b in bars).astimezone(KST)
    last = max(b[3] for b in bars).astimezone(KST)
    fmt = "%Y-%m-%d %H:%M" if first.year != last.year else "%m-%d %H:%M"
    return f"{first.strftime(fmt)} ~ {last.strftime(fmt)}"


# 제목 앞뒤의 겹낫표와 제목 글자 크기는 Operations 선그래프와 같다(trend.TITLE_OPEN, titleFontSize 16). 게이트웨이는 그 패키지를 부르지
# 않으므로 같은 값을 여기 적는다. / The title's corner brackets and size are the Operations line chart's; the gateway does not import that package.
TITLE_OPEN = "『 "
TITLE_CLOSE = " 』"
TITLE_PX = 16
# 제목 글자 수 상한. 보통 가장 긴 제목이 71자("INFORMATION 알림 11~13번째 (전체 26건) -- 10-01 09:00 ~ 11-06 16:37")이고, 해를 넘는 구간은 연도 두 개로 10자가 늘어
# 81자라 84 로 둔다(800 폭 캔버스에 mmdc 로 그려 확인). / The usual longest title is 71 chars; a range across a year adds 10 (two years): 81 fits 84.
TITLE_MAX = 84
# 간트: 캔버스 800(선그래프와 같다), 글자 16, 막대 32. 제목(기본 18px)과 시간 눈금(기본 10px)은 설정이 없어 CSS 로 정한다.
# Gantt: 800 canvas (the line chart's), 16px text, 32px bars; the title (18px) and the axis ticks (10px) have no setting, so CSS.
_GANTT_CSS = f".titleText{{font-size:{TITLE_PX}px!important}}.tick text{{font-size:13px!important}}"


GANTT_BAR, GANTT_GAP = 32, 10      # a row's height and the gap under it: one row is GANTT_BAR + GANTT_GAP tall in a band


def section_titles_top(rows: List[Tuple[str, str, _dt.datetime, _dt.datetime, str]]) -> str:
    """themeCSS that puts each section's name ("CRITICAL 4건") at the top left of its band, level with the band's first bar
    (dev-A, 159 11-18). Mermaid centres the name in its band, so on a band of eight rows it floated between the fourth and the
    fifth; the name is moved up by half of what the band is taller than one row. Mermaid has no setting for it, so it is a
    CSS `translate` on the title (shorter than a transform: the directive counts against the answer's cap), which it classes "sectionTitle<n>" (n = the section's place, round again after four: with more
    than four sections one class would be two bands' name, so none is moved and the names stay centred, as they were)."""
    sizes: List[int] = []
    seen: List[str] = []
    for r in rows:
        if r[0] not in seen:
            seen.append(r[0])
            sizes.append(0)
        sizes[seen.index(r[0])] += 1
    if len(sizes) > 4:
        return ""
    half = (GANTT_BAR + GANTT_GAP) / 2
    return "".join(f".sectionTitle{i}{{translate:0 {-(n - 1) * half:g}px}}" for i, n in enumerate(sizes) if n > 1)


def gantt_init(extra_css: str = "") -> str:
    """The gantt's init directive; `extra_css` is appended to its themeCSS (the severity colours, see severity_css)."""
    return "%%{init: " + json.dumps({
        "gantt": {"useWidth": 800, "leftPadding": 190, "barHeight": GANTT_BAR, "barGap": GANTT_GAP, "fontSize": 16,
                  "sectionFontSize": 16, "topPadding": 64},
        "themeCSS": _GANTT_CSS + extra_css,
    }, ensure_ascii=False, separators=(",", ":")) + "}%%"


GANTT_INIT = gantt_init()
# 원형: mermaid 의 pie 는 크기 설정이 없다(캔버스 450, 반지름 185 고정). 바깥 그룹(translate(225,225)) 하나를 CSS 로 0.7배 해서 지금의
# 70% 로 그린다. 글자도 같이 줄어드니 제목 크기를 그만큼 키운다(23px × 0.7 ≈ 16px; 범례·조각 글자 17px 은 12px 가 된다). 크기를 직접 정할 수 없어 그림이 놓인 자리(캔버스)는
# 그대로이고 사방이 비는 것으로 줄어 보인다.
# Mermaid's pie has no size option (a 450 canvas, a 185 radius). One CSS scale of the outer group draws it at 70%; the text shrinks with it,
# so the title size below is raised by 1/0.7 (the legend and slice text, 17px, come out at 12). The canvas is unchanged: the pie sits in it with blank space round it.
PIE_SCALE = 0.7


def pie_init(palette: Optional[List[Optional[str]]] = None) -> str:
    """The pie's init directive. `palette` pins the colour of slice 1, 2, ... (None keeps mermaid's own for that slice)."""
    theme: Dict[str, str] = {"pieTitleTextSize": f"{round(TITLE_PX / PIE_SCALE)}px"}
    for i, colour in enumerate(palette or [], 1):
        if colour:
            theme[f"pie{i}"] = colour
    return "%%{init: " + json.dumps({
        "themeVariables": theme,
        "themeCSS": f'g[transform="translate(225,225)"]{{transform:translate(225px,225px) scale({PIE_SCALE})}}',  # not '': mermaid turns every ' in an init into "
    }, ensure_ascii=False, separators=(",", ":")) + "}%%"


PIE_INIT = pie_init()
# Operations' alert severities, one colour each whatever their sizes (dev-A, 2026-11-04): Critical red, Immediate orange
# (between red and yellow, the order Operations ranks them), Warning yellow, Information grey. Mermaid colours slice 1, 2, ...
# in the order they are written -- the largest first -- so the colour of each slice is looked up by its name.
SEVERITY_COLORS = {"CRITICAL": "#e53935", "IMMEDIATE": "#fb8c00", "WARNING": "#fdd835",
                   "INFORMATION": "#9e9e9e", "INFO": "#9e9e9e"}


# The gantt of the alert severities wears the pie's colours, one per section (dev-A 11-04): Critical red, Immediate orange, Warning yellow,
# Information grey -- the bar, a faint band behind its rows, and the bar's text (dark on the yellow). Mermaid has no per-task colour, but it
# classes a plain bar "task<n>" and its band "section<n>" by the section's place (n = 0, 1, 2, 3, then round again), so the CSS is written
# for the sections as they come, in the same order as the pie: CRITICAL, IMMEDIATE, WARNING, INFORMATION.
SEVERITY_BORDERS = {"CRITICAL": "#b71c1c", "IMMEDIATE": "#e65100", "WARNING": "#f9a825", "INFORMATION": "#616161", "INFO": "#616161"}
_DARK_TEXT = {"WARNING"}


def severity_rank(name: str) -> int:
    """The place of a severity in the fixed order (the colours' order); anything else after them."""
    order = list(SEVERITY_COLORS)
    return order.index(name.upper()) if name.upper() in order else len(order)


def severity_css(sections: List[str], colors: Dict[str, str]) -> str:
    """themeCSS for sections in the order they are drawn: bar, band and bar text per severity (first four sections)."""
    css = ""
    for i, sec in enumerate(sections[:4]):
        colour = colors.get(sec.upper())
        if not colour:
            continue
        css += (f".task{i}{{fill:{colour}!important;stroke:{SEVERITY_BORDERS.get(sec.upper(), colour)}!important}}"
                f".section{i}{{fill:{colour}!important;opacity:.14!important}}"
                f".taskText{i}{{fill:{'#212121' if sec.upper() in _DARK_TEXT else '#ffffff'}!important}}")
    return css


def gantt(title: str, rows: List[Tuple[str, str, _dt.datetime, _dt.datetime, str]], rows_n: int = GANTT_ROWS,
          colors: Optional[Dict[str, str]] = None, counts: Optional[Dict[str, int]] = None) -> str:
    """rows: (section, label, start, end, tags) -- tags "crit, active" etc. A bar shorter than a minute is
    widened to one so it draws. The time axis is whole days when the span is long, hours when short.
    colors: section name -> colour (the alert severities): those bars are plain, coloured by section as the pie is.
    counts: section name -> how many of that section the whole list has; the band says it ("CRITICAL 4건") like the pie's slice does
    (dev-A, 159 11-05)."""
    rows = rows[:rows_n]
    if not rows:
        return ""
    init = gantt_init(section_titles_top(rows))
    if colors:
        seen: List[str] = []
        for r in rows:
            if r[0] not in seen:
                seen.append(r[0])
        init = gantt_init(severity_css(seen, colors) + section_titles_top(rows))
        rows = [(r[0], r[1], r[2], r[3], "" if r[0].upper() in colors else r[4]) for r in rows]
    span = max(r[3] for r in rows) - min(r[2] for r in rows)
    # The axis ticks follow the span (159 10-29: a one-minute span got mermaid's automatic ticks, dozens of
    # "10-28 00:00" labels on top of each other). tickInterval and axisFormat are mermaid gantt syntax.
    if span <= _dt.timedelta(minutes=30):
        tick, axis = "5minute", "%H:%M"
    elif span <= _dt.timedelta(hours=3):
        tick, axis = "30minute", "%H:%M"
    elif span <= _dt.timedelta(days=1):
        tick, axis = "4hour", "%m-%d %H:%M"
    elif span <= _dt.timedelta(days=3):
        tick, axis = "12hour", "%m-%d %H:%M"
    elif span <= _dt.timedelta(days=10):
        tick, axis = "1day", "%m-%d"
    elif span <= _dt.timedelta(days=84):
        # "10-3111-0111-02 ..." ran into each other at 19 days (159 11-18): the plot is ~540px and a label ~40px, so a day tick is
        # for ten days at most. Not "2day": it counts from the first of each month, so "10-31" and "11-01" stand side by side.
        tick, axis = "1week", "%m-%d"
    else:
        # A month a tick up to 13 months, then as many months as keep it at 13 ticks or fewer (R729b-2: 800 days were 26 labels). Only a
        # divisor of 12: d3 puts the ticks of "Nmonth" on the months whose number is a multiple of N, so 5 gives January, June, November,
        # January ... -- the gap after November is two months, and 7 gives January, August, January (a gap of five, then seven).
        months = -(-span.days // 395)
        tick, axis = f"{next((d for d in (1, 2, 3, 4, 6, 12) if d >= months), 12)}month", "%y-%m"
    # 800 wide, the line charts' canvas, so a font size is the same on screen in every chart: Open WebUI scales a
    # canvas to the chat column, and the 1100-wide gantt came out at two thirds of its fonts (9px labels) beside a
    # pie at full size (dev-A, 2026-11-04). Room for the section names on the left: the default-size gantt came out
    # about 250px wide with the labels on top of each other (159 10-29). The init directive is mermaid's own.
    out = [init, "gantt", f"  title {TITLE_OPEN}{safe(title, TITLE_MAX, title=True)}{TITLE_CLOSE}", "  dateFormat YYYY-MM-DD HH:mm",
           f"  axisFormat {axis}", f"  tickInterval {tick}", "  todayMarker stroke-width:2px,stroke:#d33"]
    section = None
    for sec, label, start, end, tags in rows:
        # Compared at minute precision, as the stamps are written: a 12-second bar came out as
        # "22:59, 22:59" and vanished (QA round 2 F8).
        if _stamp(end) <= _stamp(start):
            end = start.replace(second=0, microsecond=0) + _dt.timedelta(minutes=1)
        if sec != section:
            section = sec
            out.append(f"  section {safe(f'{sec} {counts[sec]}건' if counts and sec in counts else sec, 30)}")
        # 48 chars: a 72-char label pushed the bars into a sliver on 159.
        out.append(f"  {safe(label, 48)} :{(tags + ', ') if tags else ''}{_stamp(start)}, {_stamp(end)}")
    return "\n".join(out)


def pie(title: str, slices: List[Tuple[str, float]], top: int = PIE_SLICES, colors: Optional[Dict[str, str]] = None) -> str:
    """slices: (label, value) -- the largest first, the tail folded into 기타; zero values dropped.
    colors: label -> colour, for slices whose colour means something (a slice not named keeps mermaid's); such a pie is written in
    the order of `colors` instead of by size (the alert severities: Critical, Immediate, Warning, Information)."""
    slices = sorted([(k, v) for k, v in slices if v and v > 0], key=lambda kv: -kv[1])
    if not slices:
        return ""
    if len(slices) > top:
        rest = sum(v for _, v in slices[top:])
        slices = slices[:top] + [(f"기타 {len(slices) - top}종", rest)]
    if colors:
        # A pie whose colours mean something is also read in a fixed order, not by size: the legend of the alert severities runs Critical,
        # Immediate, Warning, Information whatever the counts (dev-A 11-04: "알람의 갯수가 많은 순으로 정렬이 되어서 나오네"). The order is the
        # one `colors` is written in; a slice it does not name goes after those, in size order; the folded tail stays last. Mermaid 11 keeps
        # the order the slices are written in (and colours slice 1, 2, ... in that order, so the palette below follows).
        place = {k: i for i, k in enumerate(colors)}
        slices = sorted(slices, key=lambda kv: (kv[0].startswith("기타 "), place.get(kv[0], len(place))))
    palette = [(colors or {}).get(k) for k, _ in slices] if colors else None
    out = [pie_init(palette), "pie showData", f"  title {TITLE_OPEN}{safe(title, 60)}{TITLE_CLOSE}"]
    used: Dict[str, int] = {}
    for k, v in slices:
        label = safe(k, 40)
        # Two long pattern names cut to the same 40 chars: mermaid keeps the first slice and drops the rest
        # without a word (QA F5), so the second gets a suffix.
        n = used.get(label, 0)
        used[label] = n + 1
        if n:
            label = f"{label[:36]} ({n + 1})"
        # 1e+06 is a syntax error to mermaid's pie (QA F5): integers as integers, the rest to one decimal.
        value = str(int(v)) if float(v).is_integer() else f"{v:.1f}"
        out.append(f'  "{label}" : {value}')
    return "\n".join(out)


# 그래프 위 한 줄은 평범한 문단 사이 빈 줄이다. 전에는 `&nbsp;` 만 있는 문단을 두었는데 159 의 Open WebUI 가 그 글자를 그대로 화면에 찍었다(dev-A 11-04).
# 보이지 않는 글자는 모델이 옮겨 쓰며 지우므로(trend.py 의 기록) 비워 둔다. 값을 문자열로 바꾸면 그 한 줄이 다시 생긴다(Operations 선그래프와 같다).
# The line above the chart is now an ordinary paragraph break: the `&nbsp;` paragraph printed as text in the 159 WebUI, and an invisible
# character gets dropped by the model, so SPACER is empty. Setting a string brings the extra line back.
SPACER = ""
CAPTION_MARK = "※ "
GANTT_READING = "읽는 법: 가로는 시간(KST), 막대 하나는 항목 하나이고 길이는 시작부터 끝(끝나지 않은 것은 지금)까지입니다. 붉은 선은 지금입니다."
# 원형 그래프에는 읽는 법 줄을 두지 않는다 (dev-A 2026-11-04): 범례의 [ ] 안 값과 조각 안 %가 그대로 읽힌다.
# 다만 159 의 루프(#271)는 이 줄이 빠진 뒤에만 나왔다(11-04 17:48 4회 0건 -> 21:2x 6회 3건). 원인이
# 데모(11-10) 전까지 안 가려지면 되돌려야 하므로, 코드를 다시 고치지 않고 BRCM_PIE_READING=on 으로
# 되살린다. 기본은 꺼짐 = 지금 동작. 어느 쪽이든 note 와 어긋나지 않는다(reading_of 가 READING 을 본다).
# The pie's reading line, off by default (dev-A); BRCM_PIE_READING=on puts it back for the demo if #271's
# cause is still open -- that state is the only one measured loop-free.
PIE_READING = "읽는 법: 조각 하나는 항목 하나이고 클수록 비율이 큽니다. 범례의 [ ] 안은 값, 조각 안 %는 비율입니다."
READING = {"gantt": GANTT_READING}
_RED_LINE = "붉은 선은 지금입니다."


def gantt_reading(at: Optional[_dt.datetime] = None) -> str:
    """The gantt's 읽는 법 line with the time of the red line in it (dev-A, 159 11-05: "빨간색의 시간도 표시해줘").
    The line is mermaid's todayMarker, which cannot carry a label (a milestone put at its x was cut off at the chart's
    right edge), so the time goes in the sentence that explains it. It is the time this answer was made -- the same
    `now()` the open bars end at -- and says so ("기준"), because the browser draws the marker at the time it is viewed.
    GANTT_READING itself stays digit-free (#153: a number in this line is one the model may read off the picture)."""
    return GANTT_READING.replace(_RED_LINE, f"붉은 선은 지금({(at or now()).strftime('%m-%d %H:%M')} KST 기준)입니다.")
if (os.getenv("BRCM_PIE_READING", "") or "").strip().lower() in ("1", "on", "true", "yes"):
    READING["pie"] = PIE_READING


def reading_of(code: str, at: Optional[_dt.datetime] = None) -> str:
    """The ※ 읽는 법 line for a chart's mermaid source (after its init line); "" for any other diagram."""
    body = re.sub(r"^\s*%%\{.*?\}%%\s*", "", code, count=1, flags=re.S)
    kind = (body.split(None, 1) or [""])[0]
    if kind == "gantt":
        return CAPTION_MARK + gantt_reading(at)
    return CAPTION_MARK + READING[kind] if kind in READING else ""


def fence(code: str, at: Optional[_dt.datetime] = None) -> str:
    """A chart block: the blank line above, the fenced mermaid source, the 읽는 법 line right under it.
    `at`: the time the chart was made, for a remembered one (the red line's time in the line is the chart's, not the asking's)."""
    line = reading_of(code, at)
    return f"{SPACER}\n\n```mermaid\n{code}\n```" + (f"\n{line}" if line else "")


# ------------------------------------------------------------------ the charts an answer can carry
Bar = Tuple[str, str, _dt.datetime, _dt.datetime, str]


class Chart:
    """A chart as data: a pie's slices or a gantt's bars, rendered at a row count by `render` -- the
    follow-up answer shrinks a gantt by rows and needs the title's "n/m" and the axis to follow (QA round 2:
    cut as text, the title still said 6/6 and empty sections stayed)."""
    __slots__ = ("kind", "title", "followup", "bars", "slices", "whole", "title_fn", "unit", "colors", "details", "counts",
                 "table_rows", "table_below", "made")

    def __init__(self, kind: str, title: str, followup: str, *, bars: Optional[List[Bar]] = None,
                 slices: Optional[List[Tuple[str, float]]] = None, title_fn=None, whole: int = 0,
                 colors: Optional[Dict[str, str]] = None, counts: Optional[Dict[str, int]] = None):
        self.kind, self.title, self.followup = kind, title, followup
        # When this chart was made: its open bars end here and its title's range ends here, so a remembered chart's 읽는 법
        # names this time and not the time it was asked for again (#355 QA P3-1).
        self.made = now()
        self.colors = colors
        self.counts = counts
        # The source rows in the bars' order, for the table under the gantt (alert_table): the bar label is
        # cut to 48 chars for the picture, the table says the whole name (dev-A, 159 11-05).
        self.table_rows: List[Dict[str, str]] = []
        # The product's own table goes UNDER this chart, not above it (a "나머지 보여줘" page, dev-A 11-05): see `_decorated`.
        self.table_below = False
        self.bars, self.slices, self.whole, self.title_fn = bars or [], slices or [], whole, title_fn
        # (bar label, start) -> the whole "object - alert" a detail chip asks about (the bar's label is cut to fit the picture)
        self.details: Dict[Tuple[str, _dt.datetime], str] = {}

    def render(self, rows_n: int = GANTT_ROWS) -> str:
        if self.kind == "pie":
            return pie(self.title, self.slices, colors=self.colors)
        shown = min(len(self.bars), rows_n)
        title = self.title_fn(shown, self.whole or len(self.bars)) if self.title_fn else self.title
        title = title.replace(SPAN, span_text(self.bars[:shown]))
        return gantt(title, self.bars, rows_n, colors=self.colors, counts=self.counts)

    @property
    def code(self) -> str:
        return self.render()


def _by_section(bars: List[Bar]) -> List[Bar]:
    """Grouped by section (one each), the earliest section first, the earliest bar first within it."""
    first: Dict[str, _dt.datetime] = {}
    for b in bars:
        first[b[0]] = min(first.get(b[0], b[2]), b[2])
    return sorted(bars, key=lambda b: (first[b[0]], b[0], b[2]))


# INFORMATION too: "INFO\s+" never matched "INFORMATION 4", so the pie lacked that slice (159 11-02, 26건 vs 22).
_SEV = re.compile(r"\b(CRITICAL|IMMEDIATE|WARNING|INFORMATION|INFO)\s+(\d+)", re.I)
_SHOWN_LEVELS = re.compile(r"((?:CRITICAL|IMMEDIATE|WARNING|INFORMATION|INFO)(?:/(?:CRITICAL|IMMEDIATE|WARNING|INFORMATION|INFO))*)\s+\d+건 중 \d+건 표시", re.I)
_SEV_CHART_ASK = re.compile(r"(critical|immediate|warning|information|info)\s*(?:알림|알람|alerts?)", re.I)
_SEV_TAG = {"CRITICAL": "crit, active", "IMMEDIATE": "crit, active", "WARNING": "active", "INFO": "active"}


_INNER_NAME = re.compile(r"^[^()]*\(([^()]+)\)\s*$")
OBJECT_CLIP = 24


DETAIL_ASK = " 알림 상세 보여줘"
DETAIL_CHIP = 72
GANTT_DETAILS = 3          # the gantt answer asks about the three oldest alerts (admin 11-02) ...
PIE_DETAILS = 5            # ... the pie answer about the most severe ones, the chart being about severity (dev-A 11-04)


def alert_summary(chart: Optional["Chart"]) -> str:
    """One line for an alert answer, built from the severity pie: "진행 중 알림 26건: CRITICAL 3건, IMMEDIATE 3건, WARNING 16건, INFORMATION 4건."
    Operations' own first line (glosses, paging, the tiers) was a paragraph over a chart (dev-A, 159 11-04): the chart shows the rest, and each
    alert is a detail chip under the answer. "" when there is no pie to count (the caller keeps the product's own line)."""
    if chart is None or chart.kind != "pie" or not chart.slices:
        return ""
    total = sum(int(v) for _, v in chart.slices)
    parts = [f"{name} {int(v)}건" for name, v in sorted(chart.slices, key=lambda kv: severity_rank(kv[0]))]
    return f"진행 중 알림 {total}건: " + ", ".join(parts) + "."


# Operations 의 머리줄은 대상 이름을 못 읽었으면 "대상 이름 조회 실패(...)" 한 문장을 단다 -- 간트 막대에 이름이 없을 때 "없는 것" 이 아니라 "못 읽은 것" 임을
# 알리는 유일한 자리다(저장소 규칙 1). 한 줄 요약이 머리줄을 통째로 바꾸므로 그 문장을 요약 뒤에 그대로 붙인다.
# Operations' head carries "대상 이름 조회 실패(...)" when it could not read the object names: the only place that says a bare "-" is "not read",
# not "not absent" (repo rule 1). The one-line summary replaces the whole head, so the sentence is kept after it.
NAMES_UNREAD = "대상 이름 조회 실패(객체 이름 미표시 -- not read, not absent)."


def keep_names_unread(line: str, head: str) -> str:
    """`line` with the names-not-read sentence after it when the head it replaces had one."""
    return f"{line} {NAMES_UNREAD}" if line and "대상 이름 조회 실패" in (head or "") else line


def detail_chips(gantt_chart: Optional["Chart"], n: int, by_severity: bool) -> List[str]:
    """The alerts as detail questions ("<object> - <alert> 알림 상세 보여줘"), `n` at most: the oldest first, or the most severe first
    (the oldest within a level). The question names the whole "object - alert" (the bar's label is cut to fit the picture); one that
    would not fit a chip line is skipped for the next."""
    if gantt_chart is None or not gantt_chart.bars:
        return []
    key = (lambda b: (severity_rank(b[0]), b[2])) if by_severity else (lambda b: b[2])
    details = getattr(gantt_chart, "details", {}) or {}
    out: List[str] = []
    for b in sorted(gantt_chart.bars, key=key):
        text = details.get((b[1], b[2]), b[1])
        if not 0 < len(text) + len(DETAIL_ASK) <= DETAIL_CHIP:
            continue
        q = f"{text}{DETAIL_ASK}"
        if q not in out:
            out.append(q)
        if len(out) == n:
            break
    return out


def object_name(obj: Any) -> str:
    """The name an Operations 대상(Object) cell stands for, whole: the short host name (no domain), and for "vSAN Cluster(ks-mgmt-cl01)" the name
    inside the brackets. "" when the cell has none ("-")."""
    text = str(obj or "").strip()
    if not text or text == "-":
        return ""
    inner = _INNER_NAME.match(text)
    if inner:
        text = inner.group(1).strip()
    return text.split(".")[0].strip() or text


def clip_name(name: str, limit: int = OBJECT_CLIP) -> str:
    """A name cut for a bar label at a word (or hyphen) and never inside a bracket -- not at a fixed width ("Operations for N", "vSAN Cluster(ks-")."""
    if len(name) <= limit:
        return name
    cut = name[:limit]
    if "(" in cut and ")" not in cut[cut.rindex("("):]:
        cut = cut[:cut.rindex("(")]
    if len(cut) < len(name) and name[len(cut)] not in " -_":
        parts = re.split(r"(?<=[ \-_])", cut)
        if len(parts) > 1:
            cut = "".join(parts[:-1])
    return cut.rstrip(" -_(") + "…"


def ops_alert_charts(head: str, rows: List[Dict[str, str]], total: int = 0) -> List[Chart]:
    """Operations' tiered ACTIVE list: the severity pie from its head line ("CRITICAL 3, IMMEDIATE 1,
    WARNING 14" counts the whole list, not the page), the alerts on a time axis from its rows."""
    out: List[Chart] = []
    # The first count per level: the head says "CRITICAL 3, IMMEDIATE 1, WARNING 14" once for the whole list
    # and again for the page ("CRITICAL 3건 중 3건 표시", "IMMEDIATE 1건, WARNING 14건은 ...").
    seen: Dict[str, int] = {}
    for m in _SEV.finditer(head or ""):
        seen.setdefault(m.group(1).upper(), int(m.group(2)))
    counts = list(seen.items())
    whole = total or sum(v for _, v in counts)
    if counts:
        out.append(Chart("pie", f"진행 중 알림 {whole}건 심각도", "알림 심각도 원형 그래프로 그려줘", slices=counts,
                         colors=SEVERITY_COLORS))
    bars = []
    details: Dict[Tuple[str, _dt.datetime], str] = {}
    right = now()
    for r in rows:
        start = when(r.get("start", ""))
        if start is None:
            continue
        sev = (r.get("severity") or "").upper()
        # The object (Operations' 대상(Object) column, 11-02) names the bar too: two "Host NTP out of sync"
        # bars are otherwise indistinguishable.
        # The short host name comes first: the 48-char label cap would otherwise cut the object off.
        obj = object_name(r.get("object"))
        alert = r.get("alert", "")
        label = f"{clip_name(obj)} - {alert}" if obj else alert
        bars.append(((sev or "알림", label, start, right, _SEV_TAG.get(sev, "active")), r))
        details[(label, start)] = f"{obj} - {alert}" if obj else alert
    if bars:
        # One section per level, in the pie's order (CRITICAL, IMMEDIATE, WARNING, INFORMATION), the earliest alert first within it.
        # The source row rides along: gantt() cuts rows[:rows_n], and the table under it must cut the SAME rows,
        # so one sort decides both (the table built from the unsorted list said other alerts than the bars).
        bars.sort(key=lambda b: (severity_rank(b[0][0]), b[0][2]))
        table_rows = [r for _bar, r in bars]
        bars = [bar for bar, _r in bars]
        # The rows are the page Operations showed (its CRITICAL tier, say), not every ACTIVE alert (QA F8).
        # A page below the top level ("WARNING 16건 중 15건 표시") names its level in the chip, so the
        # chip re-asks that level's list and not the tiered list's first page (159 11-02 13:05).
        levels = _SHOWN_LEVELS.search(head or "")
        names = [x for x in (levels.group(1).upper().split("/") if levels else []) if x]
        level = names[0] if names and names != ["CRITICAL"] else ""
        label = f"{level} 알림" if level else "진행 중 알림"
        # The title says every level the bars are of ("WARNING/INFORMATION 알림 8/8건"): the count is theirs together, and the chip
        # (label) asks for the first level's list (#729 review, low).
        named = f"{'/'.join(names)} 알림" if len(names) > 1 else label
        gantt_chart = Chart("gantt", f"{label} 시작 시각", f"{label} 간트 차트로 그려줘", bars=bars,
                            whole=(sum(seen.get("INFORMATION" if n == "INFO" else n, 0) for n in names) if level else 0) or whole or len(bars),
                            title_fn=lambda n, m: f"{named} {n}/{m}건 -- {SPAN}",
                            colors=SEVERITY_COLORS, counts=dict(seen))
        gantt_chart.details = details
        gantt_chart.table_rows = table_rows
        out.append(gantt_chart)
    return out


# "알림(Alerts) 이어서(continued): IMMEDIATE 3건 중 1 ~ 3번째(전체 10건). WARNING 4건은 '나머지 보여줘' 로." -- Operations' next page of the tiered list
# (paging.py); an untiered list says "전체 10건 중 4~8번째." The page is one level's rows (or a run of them), not the whole list.
_PAGE_OF_LEVEL = re.compile(r"이어서\(continued\):\s*(CRITICAL|IMMEDIATE|WARNING|INFORMATION|INFO)\s+(\d+)건 중\s*(\d+)\s*~\s*(\d+)번째\s*\(전체\s*(\d+)건\)", re.I)
_PAGE_OF_ALL = re.compile(r"이어서\(continued\):\s*전체\s*(\d+)건 중\s*(\d+)\s*~\s*(\d+)번째", re.I)


def ops_page_charts(head: str, rows: List[Dict[str, str]]) -> List[Chart]:
    """The gantt of a "나머지 보여줘" page (dev-A, 159 11-05: after the gantt, "나머지 보여줘" answered only a table). The page's rows go on the same
    kind of time axis, its level named with its whole count like the first page's bands. No pie: the head counts this page, not the list.
    [] when the head is not a page head this reads, or the page has no row with a start."""
    m = _PAGE_OF_LEVEL.search(head or "")
    if m:
        level, in_level, first, whole = m.group(1).upper(), int(m.group(2)), int(m.group(3)), int(m.group(5))
        label, counts = f"{level} 알림", {level: in_level}
    else:
        a = _PAGE_OF_ALL.search(head or "")
        if not a:
            return []
        whole, first = int(a.group(1)), int(a.group(2))
        level, label, counts = "", "진행 중 알림", {}
    got = ops_alert_charts("", rows, whole)
    gantt_chart = next((c for c in got if c.kind == "gantt"), None)
    if gantt_chart is None:
        return []
    gantt_chart.counts = counts or None
    gantt_chart.title_fn = lambda n, m, a=first, w=whole, lb=label: (
        f"{lb} {a}~{a + n - 1}번째 (전체 {w}건) -- {SPAN}")
    gantt_chart.followup = f"{label} 간트 차트로 그려줘" if level else gantt_chart.followup
    gantt_chart.table_below = True
    return [gantt_chart]


def rest_gantt(found: List[Chart], level: str, drawn: int) -> List[Chart]:
    """The gantt of one level's rows a gantt left out ("나머지 보여줘" asked that level by name; a level asked by name lists the levels above it too, so
    only `level`'s bars count), minus the first `drawn` of them (already drawn), named like a page ("CRITICAL 알림 6~7번째 (전체 7건)"). No pie: the
    head counts the level, not the list, and a one-slice pie says nothing. [] when no row is left."""
    chart = next((c for c in found if c.kind == "gantt" and c.bars), None)
    if chart is None:
        return []
    keep = [i for i, b in enumerate(chart.bars) if str(b[0]).upper() == level.upper()][drawn:]
    if not keep:
        return []
    whole = (chart.counts or {}).get(level.upper()) or (drawn + len(keep))
    rows = chart.table_rows
    chart.bars = [chart.bars[i] for i in keep]
    chart.table_rows = [rows[i] for i in keep] if rows else rows
    first = drawn + 1
    chart.title_fn = lambda n, m: f"{level.upper()} 알림 {first}~{first + n - 1}번째 (전체 {whole}건) -- {SPAN}"
    chart.table_below = True
    # No chip when it does not fit: the chart's own follow-up re-asks the level's first rows and draws them again -- it cannot draw
    # "the rest" (independent review R728b-3). The level's table above already shows every row.
    chart.followup = ""
    return [chart]


def logs_pattern_charts(period: str, patterns: List[Dict[str, Any]], window: str = "", host: str = "") -> List[Chart]:
    """The logs' pattern table: each pattern's first~last span as a bar (section = its hosts), the counts
    as a pie. A span is "10-27 17:03 ~ 17:08" or "10-25 14:40 ~ 10-26 09:00". `window` names the window
    read when the period word does not (the incident analysis reads from an hour before the alert, QA F8)."""
    out: List[Chart] = []
    shown_as = f"{period} 로그 패턴" if not window else f"로그 패턴({window})"
    bars = []
    for p in patterns:
        span = str(p.get("span") or p.get("when") or "")
        if "~" not in span:
            continue
        a, b = [s.strip() for s in span.split("~", 1)]
        start = when(a)
        end = when(b, base=start) if start else None
        if start is None or end is None:
            continue
        sev = str(p.get("severity") or "").upper()
        # One host's answer has no hosts column: its name from the first line is the section (159 10-29: "section -").
        bars.append((p.get("hosts") or host or "-", p.get("pattern", ""), start, end,
                     "crit" if sev in ("CRITICAL", "FATAL", "ERROR") else ""))
    if bars:
        out.append(Chart("gantt", f"{shown_as} 구간", f"{period} 로그 패턴 간트 차트로 그려줘", bars=_by_section(bars),
                         whole=len(patterns), title_fn=lambda n, m: f"{shown_as} {n}/{m}종 -- {SPAN}"))
    counts = []
    for p in patterns:
        try:
            counts.append((p.get("pattern", ""), float(str(p.get("count", "0")).replace(",", ""))))
        except ValueError:
            continue
    if counts:
        out.append(Chart("pie", f"{shown_as} 건수", f"{period} 로그 패턴 원형 그래프로 그려줘", slices=counts))
    return out


# vCenter's alarm colours are the severities: red is CRITICAL, yellow is WARNING (dev-A, 2026-11-05) -- one name and one colour for a level in every
# chart, so the vCenter pie and gantt read like Operations'. A status that is neither (a grey one) keeps its own name and mermaid's colour.
VC_SEVERITY = {"red": "CRITICAL", "yellow": "WARNING"}


def vc_severity(status: str) -> str:
    low = (status or "").strip().lower()
    return VC_SEVERITY.get(low, low.upper())


def vc_alarm_charts(rows: List[Dict[str, str]]) -> List[Chart]:
    """vCenter's triggered alarms: the severity pie (red = CRITICAL, yellow = WARNING, the same colours as Operations'), and the alarms from
    fired-at to now, one section per severity like Operations' alert gantt."""
    out: List[Chart] = []
    bars = []
    right = now()
    for r in rows:
        start = when(r.get("time", ""))
        if start is None:
            continue
        sev = vc_severity(r.get("status", ""))
        obj = object_name(r.get("entity"))
        alarm = r.get("alarm", "")
        # The object first, as in Operations' bars: "alarm -- entity" labels ran past the bars (159 10-29), and the 48-char cap would cut the object.
        label = f"{clip_name(obj)} - {alarm}" if obj else alarm
        bars.append((sev or "알람", label, start, right, "crit, active" if sev == "CRITICAL" else "active"))
    if bars:
        bars.sort(key=lambda b: (severity_rank(b[0]), b[2]))
        out.append(Chart("gantt", "vCenter 트리거된 알람 간트", "vCenter 알람 간트 차트로 그려줘", bars=bars,
                         colors=SEVERITY_COLORS, title_fn=lambda n, m: f"vCenter 트리거된 알람 -- {SPAN}"))
    counts: Dict[str, int] = {}
    for r in rows:
        sev = vc_severity(r.get("status", ""))
        if sev:
            counts[sev] = counts.get(sev, 0) + 1
    if counts:
        ordered = sorted(counts.items(), key=lambda kv: severity_rank(kv[0]))
        out.append(Chart("pie", f"vCenter 트리거된 알람 {sum(counts.values())}건 심각도 (red=CRITICAL, yellow=WARNING)",
                         "vCenter 알람 원형 그래프로 그려줘", slices=ordered, colors=SEVERITY_COLORS))
    return out


def vc_alarm_summary(pie_chart: Optional["Chart"], head: str) -> str:
    """One line for the vCenter alarm answer, the counts in the severity order ("트리거된 알람 6건: CRITICAL 4건, WARNING 2건."); the unacknowledged count the
    product's head carries stays. "" when there is no pie to count -- the product's own line then stands."""
    if pie_chart is None or pie_chart.kind != "pie" or not pie_chart.slices:
        return ""
    total = sum(int(v) for _, v in pie_chart.slices)
    parts = ", ".join(f"{name} {int(v)}건" for name, v in sorted(pie_chart.slices, key=lambda kv: severity_rank(kv[0])))
    seen = re.search(r"미확인\s*(\d+)", head or "")
    return f"vCenter 트리거된 알람 {total}건: {parts}." + (f" 미확인 {seen.group(1)}건." if seen else "")


# NSX's alarm severities in the colours' order: Critical red, High orange, Medium yellow, Low grey -- Operations' four tiers (dev-A, 2026-11-05).
NSX_SEVERITY_COLORS = {"CRITICAL": SEVERITY_COLORS["CRITICAL"], "HIGH": SEVERITY_COLORS["IMMEDIATE"],
                       "MEDIUM": SEVERITY_COLORS["WARNING"], "LOW": SEVERITY_COLORS["INFORMATION"]}


def nsx_alarm_charts(rows: List[Dict[str, str]], total: int = 0) -> List[Chart]:
    """NSX's alarm table as a severity pie. No gantt: the table carries when an alarm was last reported, not when it began.
    `total`: the rows the answer says match (a page shorter than that is the page's own count, and the title says so)."""
    order = list(NSX_SEVERITY_COLORS)
    counts: Dict[str, int] = {}
    for r in rows:
        sev = (r.get("severity") or "").strip().upper()
        if sev:
            counts[sev] = counts.get(sev, 0) + 1
    if not counts:
        return []
    ordered = sorted(counts.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else len(order))
    n = sum(counts.values())
    title = f"NSX 알람 {n}건 심각도" if not total or total == n else f"NSX 알람 {total}건 중 표시된 {n}건 심각도"
    return [Chart("pie", title, "NSX 알람 원형 그래프로 그려줘", slices=ordered, colors=NSX_SEVERITY_COLORS)]


def table_as_reply(payload: Dict[str, Any]) -> bool:
    """A table answer (the product's `data.table`, laid out by the model) as one finished `reply`: the head line, the table, and then -- when
    attach() adds them -- the chart blocks, every line of it the gateway's own. True when the answer changed.

    Why (dev-A, 159 11-15): a chart in the separate `charts` field is retyped by the model, and Gemma dropped the first line of the pie, its
    `%%{init: ...}%%`, so the NSX alarm pie came back with mermaid's own washed-out colour, full size and a large title -- the colours,
    70% size and 16px title were in the code and never reached the screen. Operations' alert pie travels in `reply`, which is printed as is
    (ALONE_NOTE), and was right in the same chat. Only a plain markdown table is converted; anything else stays as the product made it."""
    data = payload.get("data")
    if payload.get("reply") or not isinstance(data, dict) or data.get("_format") != "markdown":
        return False
    table = str(data.get("table") or "").strip()
    if not table or not table.startswith("|"):
        return False
    head = str(payload.get("headline") or "").strip()
    payload["reply"] = (head + "\n\n" if head else "") + table
    del payload["data"]
    payload["note"] = ALONE_NOTE.replace("the mermaid block(s) included", "the table and the mermaid block(s) under it included")
    return True


DS_PIE_TOP = 5
DS_PIE_FOLLOWUP = "{name} 사용 공간 원형 그래프로 그려줘"
DS_USERS_REQUEST = "{name} 사용률이 높은 이유"
# Not anchored: after the list, "왜 공간이 부족해?" puts an "assumed" line before the figures (QA F5 on #159);
# a full datastore says "남은 <0.01 GB".
_DS_USERS_HEAD = re.compile(r"(?P<name>\S+):\s*전체\s*(?P<total>[\d.,]+)\s*GB\s*중\s*(?P<used>[\d.,]+)\s*GB\s*사용\([\d.]+%\),\s*남은\s*(?P<free><?[\d.,]+)\s*GB")
_DS_PIE_ASK = re.compile(r"(?P<name>[A-Za-z0-9][A-Za-z0-9_.\-]*)\s*(?:의|은|는|을|를)?\s*(?:데이터\s*스토어\s*)?(?:사용\s*공간|공간\s*구성|사용량|사용률|용량)\s*(?:구성\s*)?(?:을|를)?\s*(?:원형|파이|pie)", re.I)
# A format or scope word is not a datastore name: "VMFS 데이터스토어 사용 공간 원형" would ask vCenter about "VMFS" (QA F3).
_DS_SCOPE = re.compile(r"^(?:vmfs|nfs|vsan|vvol|cluster|host|esx\d*|vcenter|datastore|ds)$", re.I)


def _gb(cell: str) -> Optional[float]:
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", cell or "")
    return float(m.group(0).replace(",", "")) if m else None


def vc_datastore_space_charts(payload: Dict[str, Any]) -> List[Chart]:
    """One datastore's space as a pie: its biggest VMs, the rest of what is used (other VMs and the files no
    VM owns), and the free space -- from vCenter's "사용률이 높은 이유" answer (headline "<ds>: 전체 T GB 중 U GB
    사용(p%), 남은 F GB." + the VM table). The admin wanted this, not the fleet's used-space shares (10-31 02:16)."""
    head = str(payload.get("headline") or "")
    m = _DS_USERS_HEAD.search(head)
    data = payload.get("data")
    if not m or not isinstance(data, dict) or not data.get("table"):
        return []
    if "VM 전체 디스크 기준" in head:
        # The VM figures are whole-disk sizes, not what sits on this datastore (this vCenter gives no
        # per-datastore usage): slices would exceed the total and the free share would lie (QA F2 on #159).
        return []
    total, used, free = (_gb(m.group(k)) for k in ("total", "used", "free"))
    if total is None or used is None or free is None or total <= 0:
        return []
    rows = _rows(str(data["table"]))
    if not rows:
        return []
    header = list(rows[0].keys())
    vm_col = next((h for h in header if h in ("vm", "VM", "이름", "name")), header[0])
    used_col = next((h for h in header if h.startswith("used_GB") or h.startswith("사용량")), None)
    if not used_col:
        return []
    vms = [(r.get(vm_col, ""), _gb(r.get(used_col, ""))) for r in rows]
    vms = sorted([(n, v) for n, v in vms if n and v is not None and v > 0], key=lambda p: -p[1])
    shown = vms[:DS_PIE_TOP]
    if sum(v for _, v in shown) > used * 1.02:                  # the same lie by another route
        return []
    slices: List[Tuple[str, float]] = list(shown)
    rest = round(used - sum(v for _, v in shown), 1)
    if rest > 0:
        # The table lists VMs only; what is left of the used space is other VMs (past the top five or the
        # page) and the files no VM owns -- the headline says which, the pie does not pretend to know.
        slices.append(("그 밖의 VM·VM 외 파일" if len(vms) > len(shown) else "VM 외 파일(ISO·로그 등)", rest))
    slices.append(("여유", round(free, 1)))
    name = m.group("name")
    return [Chart("pie", f"{name} 공간 구성(GB) -- 전체 {total:,.0f} GB", DS_PIE_FOLLOWUP.format(name=name), slices=slices)]


def composite_charts(ops: Dict[str, Any], logs: Dict[str, Any], period: str) -> List[Chart]:
    """The gateway merges' charts (issues.py, incident.py) from the rows they already parsed."""
    out: List[Chart] = []
    if "rows" in (ops or {}):
        out += ops_alert_charts(ops.get("head", ""), ops["rows"], ops.get("total", 0))
    if (logs or {}).get("patterns"):
        out += [c for c in logs_pattern_charts(period, logs["patterns"]) if c.kind == "gantt"]
    return out


# ------------------------------------------------------------------ reading a product's answer
def _reply_of(payload: Dict[str, Any]) -> str:
    return str(payload.get("reply") or "")


def charts_of(payload: Optional[Dict[str, Any]], tool: str, request: str = "") -> List[Chart]:
    """The charts a product's answer can carry, from the rows it already shows; [] for any other answer.
    `request` (the sentence that got the answer) names the period the logs chips repeat; without it the
    answer's first line is read -- which gave "오늘 0시" and a chip Logs could not answer (QA round 2 F7)."""
    if not isinstance(payload, dict) or payload.get("error") or payload.get("ok") is False:
        return []
    from . import issues           # the readers of these answers live with the merge that first needed them
    product = tool.split("_", 1)[0]
    reply = _reply_of(payload)
    head = reply.split("\n", 1)[0].strip()
    if product == "ops" and head.startswith("알림(Alerts)"):
        got = issues.read_ops_list(payload)
        if "rows" not in got:
            return []
        if "이어서" in head:
            return ops_page_charts(got["head"], got["rows"])
        return ops_alert_charts(got["head"], got["rows"], got.get("total", 0))
    if product == "logs" and head.startswith("로그(Logs)"):
        got = issues.read_logs_fleet(payload)
        if got.get("patterns"):
            period = issues.period_of(request) if request else issues.period_of(head)
            who = re.match(r"로그\(Logs\)\s+(\S+)\s+\d{2}-\d{2}", head)
            host = who.group(1) if who and not who.group(1).startswith("전체") else ""
            return logs_pattern_charts(period, got["patterns"], host=host)
        return []
    if product == "nsx":
        got = issues.read_nsx_alarms(payload)
        return nsx_alarm_charts(got["rows"], got.get("total", 0)) if "rows" in got else []
    if product == "vcenter":
        if "트리거된" in str(payload.get("headline") or ""):
            got = issues.read_vc_alarms(payload)
            return vc_alarm_charts(got.get("rows") or []) if "rows" in got else []
        # One datastore's composition (10-31 02:16): the "사용률이 높은 이유" answer. The datastore list
        # itself stays a table (admin 10-29): the fleet's used-space shares say nothing.
        if _DS_USERS_HEAD.match(str(payload.get("headline") or "")):
            return vc_datastore_space_charts(payload)
    return []


def _decorated(payload: Dict[str, Any], blocks: List[str], table_below: bool = False) -> Dict[str, Any]:
    """`payload` with the chart blocks under it: in `reply` when the answer is a reply, else as `charts`
    (a table answer the model lays out itself). The trial that is measured and the final answer are the
    same function, so what was measured is what is sent.
    `table_below`: a reply's own first line stays first, then the charts, then the product's table (what follows the
    first line) -- the order of the chart-only gantt answer, summary, graph, 읽는 법, table (dev-A, 159 11-05)."""
    out = dict(payload)
    if payload.get("reply"):
        reply = str(payload["reply"]).rstrip()
        if table_below and blocks and "\n" in reply:
            head, rest = reply.split("\n", 1)
            out["reply"] = head + "\n\n" + "\n\n".join(blocks) + "\n\n" + rest.strip() + "\n\n" + SPACER
        else:
            out["reply"] = reply + "\n\n" + "\n\n".join(blocks) + "\n\n" + SPACER
    else:
        out["charts"] = blocks
    out["note"] = (str(payload.get("note") or "") + " " + NOTE).strip()
    return out


def attach(payload: Dict[str, Any], charts: List[Chart], cap: int, chips_too: bool = True) -> bool:
    """The admin's rule: every chart that fits the cap goes under the answer (reply-based answers get
    them in `reply`, table answers in `charts`); the rest become follow-up chips after the answer's own
    (`chips_too`: the incident merge has no base question a chip could re-ask, so it leaves none).
    WHOLE-OR-CHIP: a chart attaches whole or becomes a chip; it is never shrunk here. Shrinking lives
    only in chart_only's SHRINK_ROWS ladder, where the chart IS the answer. Unnamed, the two fitting
    policies read as one -- #319 measured that confusion (2026-11-06) -- so the name marks the boundary.
    True when the payload changed."""
    if not charts:
        return False
    _remember(charts)
    kept: List[str] = []
    chips: List[str] = []
    below = any(c.table_below for c in charts)
    for c in charts:
        code = c.code
        if not code:
            continue
        if wire_len(_decorated(payload, kept + [fence(code)], below)) <= cap:
            kept.append(fence(code))
        elif c.followup:
            chips.append(c.followup)
    changed = False
    if kept:
        payload.update(_decorated(payload, kept, below))
        changed = True
    if chips and chips_too:
        # After the answer's own chips: "나머지 보여줘" and the cause questions come first, the drawings last.
        # At the cap the product's own chips go before the chart chips do (159 11-02 13:31: the WARNING
        # list kept Operations' three chips and lost "WARNING 알림 간트 차트로 그려줘"): "나머지 보여줘" stays,
        # the other product chips drop from the end one by one, the chart chips last of all.
        nxt = [c for c in (payload.get("next") or []) if isinstance(c, str)]
        keep = list(nxt)
        while True:
            trial = dict(payload, next=keep + [c for c in chips if c not in keep])
            if wire_len(trial) <= cap:
                payload["next"] = trial["next"]
                changed = True
                break
            droppable = [i for i, c in enumerate(keep) if c != "나머지 보여줘"]
            if not droppable:
                break          # even the chart chips alone do not fit: the sentence still works typed
            keep.pop(droppable[-1])
    return changed


# ------------------------------------------------------------------ the follow-up sentence
_GANTT = re.compile(r"간트|gantt|타임\s*라인|timeline", re.I)
_PIE = re.compile(r"원형|파이(?!프)|도넛|\bpie\b|donut", re.I)     # 파이프라인 is not a pie (QA F4)
_DRAW = re.compile(r"차트|그래프|그림|그려|chart|graph|draw", re.I)


def _alternatives(pattern: str) -> List[str]:
    """`pattern`'s top-level alternatives. It reads what the routing patterns use -- backslash escapes
    and (?:...)/(?!...) groups -- not full regex syntax, so the drop lists below stay per-word."""
    out: List[str] = []
    part, depth, escaped = "", 0, False
    for ch in pattern:
        if escaped:
            part, escaped = part + ch, False
            continue
        if ch == "\\":
            part, escaped = part + ch, True
            continue
        if ch == "|" and depth == 0:
            out.append(part)
            part = ""
            continue
        depth += (ch == "(") - (ch == ")")
        part += ch
    out.append(part)
    return out


_GUARDS = re.compile(r"\(\?![^)]*\)|\\b")        # a lookahead or word boundary guarding a routing word
_NOUN_BODY = re.compile(r"\\s\*\(\?:[^)]*\)$")   # the noun a _REFERS_BACK head word requires after it


def _bare_words(compiled: "re.Pattern[str]", drop: Tuple[str, ...] = ()) -> str:
    """`compiled`'s alternatives as bare strip words for _BARE_STRIP, the `drop`ped ones left out.
    A drop must name an alternative that is still there: a reworded pattern would otherwise stop
    dropping it without a sound, which is the silent drift this assembly exists to end."""
    alts = _alternatives(compiled.pattern)
    gone = [d for d in drop if d not in alts]
    if gone:
        raise ValueError(f"_bare_words: {gone} not in {compiled.pattern!r}")
    return "|".join(_NOUN_BODY.sub("", _GUARDS.sub("", a)) for a in alts if a not in drop)


# bare_chart_ask's strip list, assembled from the routing patterns above (and _REFERS_BACK) instead of a
# second hand-written copy of their words: a word added to a pattern used to need a twin edit that was
# easy to forget (P1-4, 2026-11-06). The pieces are joined in the hand-written list's order, so the
# assembled pattern is the identical string -- identical matching was the acceptance bar. The transforms
# keep that measured behaviour on purpose:
#  * guards come off (_PIE's (?!프) and \b): kind_of has already ruled the sentence a chart ask, and the
#    strip wants the word gone wherever it stands ("파이차트", "piechart").
#  * a required noun comes off (_REFERS_BACK's 이\s*(?:알림|...) -> 이): the noun is a subject and must
#    SURVIVE the strip -- "이 알림 간트로 그려줘" keeps 알림 and is not bare.
#  * _DRAW's bare verbs (그려, draw) are dropped: "간트 그려" without 줘 keeps a word and stays non-bare;
#    the polite 그려줘 falls with the other -줘 verbs among the fillers.
#  * _REFERS_BACK's 앞에, 지금 본/보여, these, this, above are dropped: the measured strip list never had
#    them, and widening it is a routing change, not this assembly's job.
_BARE_STRIP = re.compile("|".join((
    _bare_words(_DRAW, drop=("그려", "draw")),
    _bare_words(_PIE),
    _bare_words(_GANTT),
    r"으로|로|보여\s*줘|그려\s*줘|나타내\s*줘|해\s*줘|주세요|줘",      # strip-only: particles, the -줘 verbs
    _bare_words(_REFERS_BACK, drop=("앞에", r"지금\s*(?:본|보여)", "these", "this", "above")),
    # strip-only: 다시/좀, the pointing words (그거 그것 그 저 -- "방금 그 간트 차트 다시 보여줘", #360 P3), spaces, sentence marks
    r"다시|좀|그거|그것|그|저|\s|[.!?]",
)), re.I)


def kind_of(request: str) -> str:
    """"gantt" / "pie" for a chart follow-up sentence, "" otherwise."""
    text = request or ""
    if not _DRAW.search(text):
        return ""
    if _GANTT.search(text):
        return "gantt"
    if _PIE.search(text):
        return "pie"
    return ""


_ALERT_WORD = re.compile(r"알림|알람|alert|심각도|severity")
_PRODUCT_ISSUE = re.compile(r"vcenter|vsan|(?<![a-z])vms?(?![a-z])|가상\s*머신")


def base_question(request: str, mounted_tools) -> Optional[Tuple[str, str]]:
    """(tool, the question the chart is drawn from) for a chart follow-up: the same sentences the
    chips name, so the drawing re-reads what the table answered."""
    from . import issues
    from .handover import _NSX_WORD, sentence_names      # late: handover imports this module
    low = (request or "").lower()
    # A named object ("esx11 로그 타임라인", "ks-gpu-vm01 알림 간트") is that object's question, which the base
    # questions here (the fleet's list, the fleet's week) would answer for the whole fleet (QA F4) -- two
    # names too ("esx11 esx08 로그 타임라인", refactor review). NSX's alarms are nsx_query's (QA F4).
    # "<ds> 사용 공간 원형 그래프로 그려줘": that datastore's composition from vCenter's space-users answer.
    ds = _DS_PIE_ASK.search(request or "")
    if ds and kind_of(request) == "pie" and "vcenter_query" in mounted_tools and not _NSX_WORD.search(request or ""):
        if _DS_SCOPE.match(ds.group("name")):
            return None
        return "vcenter_query", DS_USERS_REQUEST.format(name=ds.group("name"))
    # "NSX 알람 원형 그래프로 그려줘": NSX's alarm table as a severity pie (159 11-05: it answered the table and the model drew nothing). Only the
    # pie -- the table has no start time to draw a gantt from -- and not a named object's alarms (that is its own question).
    if (kind_of(request) == "pie" and _NSX_WORD.search(request or "") and re.search(r"알람|알림|alarm|이슈|issue", low)
            and not sentence_names(request or "") and "nsx_query" in mounted_tools):
        return "nsx_query", issues.NSX_ALARM_REQUEST
    if sentence_names(request or "") or _NSX_WORD.search(request or ""):
        return None
    # "vCenter 이슈" is vCenter's alarms too: the sentence people type after the alarm list (159 11-05: the model drew its own pie of it).
    if re.search(r"vcenter\s*알람|vcenter\s*alarm", low) and "vcenter_query" in mounted_tools:
        return "vcenter_query", issues.VC_ALARM_REQUEST
    if re.search(r"데이터\s*스토어|datastore", low):
        return None                                   # the fleet's list has no chart; a named datastore is handled above
    if re.search(r"로그|log|패턴|pattern", low) and "logs_query" in mounted_tools:
        return "logs_query", issues.logs_request(issues.period_of(request))
    # "이슈" 도 여기다. 세 제품 요약의 머리줄이 "VCF 인프라 주요 이슈 -- …" 라서, 화면을 보고 이어 묻는
    # 사람은 칩(`알림 심각도 원형 그래프로 그려줘`)이 아니라 "주요 이슈 원형 그래프로 그려줘" 를 친다.
    # 그 문장은 여기서 None 이 되어 차트 경로를 타지 못했고, 원래 문장이 ops_query 로 가 같은 요약표가
    # 다시 나왔다 -- 그리고 159 에서 모델이 그 표의 숫자로 파이를 제 손으로 그렸다(관리자 2026-11-04).
    # 칩을 눌러야만 되는 기능은 안 되는 기능이다.
    # "이슈" belongs here too: the three-product summary's first line says 주요 이슈, so the sentence people
    # type back names the summary, not the chip. Without this it fell through and the model drew its own pie.
    if re.search(r"알림|알람|alert|심각도|severity|이슈|issue", low) and "ops_query" in mounted_tools:
        # 단 "이슈" 하나로만 걸린 문장에 vCenter·vSAN·VM 이 들어 있으면 그 제품 쪽 질문이다 -- "vCenter 이슈 원형 그래프로 그려줘" 를
        # Operations 알림 파이로 보내면 vCenter 를 물은 사람이 다른 그림을 받는다(PR #257 리뷰, 관리자 2026-11-04). 알림·알람·심각도가
        # 함께 있으면 전과 같다. Only "이슈" matched and a vCenter/vSAN/VM word is in the sentence: not the Operations pie.
        if not _ALERT_WORD.search(low) and _PRODUCT_ISSUE.search(low):
            return None
        lv = _SEV_CHART_ASK.search(request or "")
        if lv and kind_of(request) == "gantt":
            # "WARNING 알림 간트 차트로 그려줘": that level's list (Operations' severity filter), not page one.
            return "ops_query", f"{lv.group(1).upper()} 알림 보여줘"
        return "ops_query", issues.OPS_LIST_REQUEST
    return None


# The base question as a chip: "현재 인프라 주요 이슈" typed by the user is the three-product summary, not
# Operations' list it names inside the gateway (QA round 2 F6).
_SHOWN_BASE = {"현재 인프라 주요 이슈": "진행 중 알림 보여줘"}


# 차트 답의 머리줄에서 영어 설명 괄호를 뺀다("(showing 4 of 4)", "(Alerts)", "(ACTIVE)", "(severity filter)"): 159 11-04 21시, #260 이 영어 종결구를
# 지운 뒤 알림 원형 그래프 답 6번 중 3번에서 모델이 "CRITICAL 4건 중 4건 표시(showing 4 of 4)." 를 587번 되풀이하며 mermaid 블록으로 넘어가지
# 못했다(78초·21,800자, #271). 남은 영어 조각이 되풀이할 자리가 되는 것으로 보고, 모델이 그대로 옮길 이 줄에서 영어 괄호를 없앤다. 표 답(진행 중 알림
# 보여줘)은 같은 머리줄로도 정상이었으므로 그 답은 그대로 두고, 차트 답만 줄인다. 괄호 안이 영어·숫자뿐이고 영어 글자가 있을 때만 걷어 낸다.
# The English gloss parentheses leave the head line of a chart answer: after #260 the pie answer looped on "(showing 4 of 4)." 3 times in 6 (#271).
# The table answer keeps them; only an all-ASCII parenthesis holding a letter goes ("(2건)" and "(12)" stay).
_ENGLISH_GLOSS = re.compile(r"\s*\((?=[^)]*[A-Za-z])[A-Za-z0-9 ,:/_.\-]+\)")


def plain_head(head: str) -> str:
    """A chart answer's head line without its English gloss parentheses."""
    return _ENGLISH_GLOSS.sub("", head or "")


# The ops product's own column names, so the table under the gantt reads like the list answer it came from.
_ALERT_COLS = (("alert", "알림(Alert)"), ("object", "대상(Object)"), ("severity", "심각도(Criticality)"),
               ("status", "상태(Status)"), ("start", "시작(Start)"))


def alert_table(chart: Optional["Chart"], rows_n: int) -> str:
    """The alerts the gantt draws, as the product's table: same rows, same order, first `rows_n` of them
    (gantt() cuts rows[:rows_n] after one shared sort). The bar label is cut to 48 chars for the picture;
    here the whole alert and object names are read (dev-A, 159 11-05). "" when the chart carries no rows.
    A missing cell stays empty -- nothing is invented for it (rule 1)."""
    if chart is None or not chart.table_rows:
        return ""
    rows = chart.table_rows[:rows_n]
    out = ["| " + " | ".join(name for _k, name in _ALERT_COLS) + " |",
           "|" + "---|" * len(_ALERT_COLS)]
    for r in rows:
        out.append("| " + " | ".join(str(r.get(k) or "") for k, _name in _ALERT_COLS) + " |")
    return "\n".join(out)


def cut_level(chart: Optional["Chart"], rows_n: int) -> Optional[Tuple[str, int, int]]:
    """(level, rows the level has, rows left out) when the gantt of ONE alert level is drawn with fewer rows than the level has
    (the shrink ladder cut it); None for a whole picture, for a gantt of several levels (its title says n/m) and for any other chart."""
    if chart is None or chart.kind != "gantt" or not chart.bars:
        return None
    sections = {b[0] for b in chart.bars}
    if len(sections) != 1:
        return None
    level = next(iter(sections)).upper()
    if level not in SEVERITY_COLORS or len(chart.bars) <= rows_n:
        return None
    total = max((chart.counts or {}).get(level) or 0, len(chart.bars))   # the level's own count: Operations may have shown a page of it
    return level, total, total - rows_n


def chart_only(payload: Optional[Dict[str, Any]], tool: str, base: str, kind: str, cap: int,
               back: bool = False) -> Dict[str, Any]:
    """The follow-up's answer: the base answer's first line, the charts of `kind`, and -- under an alert
    gantt -- the drawn alerts as the product's table (alert_table).
    `back`: the sentence points at what was just shown ("해당 알람 간트"), so the newest remembered chart of
    this kind answers before anything re-asked."""
    found = charts_of(payload, tool, request=base) if payload is not None else []
    charts = [c for c in found if c.kind == kind]
    if charts:
        # A chart drawn here is the answer just shown too: "방금 그 간트 차트 다시 보여줘" after a chip's gantt found
        # nothing, or the alert gantt of an earlier answer, because only attach() remembered (#659 G-12·G-13).
        _remember(found)
    head = (_reply_of(payload) or str(payload.get("headline") or "") if isinstance(payload, dict) else "").split("\n", 1)[0]
    if tool == "ops_query":
        head = plain_head(head)
    word = "간트" if kind == "gantt" else "원형"
    used = {"source": "gateway-chart", "from": tool, "base": base}
    if back:
        kept = recent(kind, tool)
        if kept is None:
            got = recent_any(kind)
            kept = got[1] if got else None
        if kept is not None:
            charts, found = [kept], [kept]
            head = f"{kept.title} -- 방금 본 답의 차트(the chart of the answer just shown)."
            used = dict(used, source="gateway-chart-memory")
    if not charts:
        kept = remembered(kind, tool, base)
        if kept is not None:
            # The re-asked answer has nothing to draw (or failed): the chart the earlier answer drew, said so.
            charts, found = [kept], [kept]
            head = f"{kept.title} -- 직전 답에서 그린 것(from the earlier answer; the question re-asked had no rows to draw)."
            used = dict(used, source="gateway-chart-memory")
    if not charts:
        why = ("그릴 데이터가 없음" if isinstance(payload, dict) and not payload.get("error")
               else f"조회 실패({payload.get('error') if isinstance(payload, dict) else 'no answer'})")
        return {"ok": True, "status": 200, "data": [], "error": "no_chart",
                "suggested_reply": f"'{base}' 의 답에서 {word} 차트를 그리지 못했습니다 -- {why}.",
                # 159 11-07 리허설: "지난 7일 로그 패턴 간트" 에 그릴 행이 없자 모델이 앞 답의 요약으로 2025년 날짜의 간트를
                # 지어 그렸다(#259 꼴). 그리지 말라는 말을 그 자리에 적는다.
                # 159 rehearsal 11-07: with no rows to draw the model invented a gantt (2025 dates) from the earlier summary.
                "note": ("Reply with `suggested_reply` only. There is NO chart data: do not draw, invent or reconstruct a "
                         "mermaid chart from any earlier answer, and do not add a table."),
                "used": used}
    other = [c.followup for c in found if c.kind != kind]
    # Re-asking Operations' list reset its paging to page one (QA F7): the chip shows what "나머지" now means.
    chips = other + [_SHOWN_BASE.get(base, base)] + (["나머지 보여줘"] if tool == "ops_query" else [])
    # An alert answer: the alerts as detail questions under it (admin, 11-02 13:33; dev-A, 11-04 -- instead of a tooltip a gantt cannot have). Operations'
    # alert detail answers "<definition name> 알림 상세 보여줘". The gantt asks about the oldest three, the pie about the most severe five.
    if tool == "ops_query" and kind in ("gantt", "pie"):
        gantt_chart = next((c for c in found if c.kind == "gantt"), None)
        chips = detail_chips(gantt_chart, PIE_DETAILS if kind == "pie" else GANTT_DETAILS, by_severity=kind == "pie") + chips
        # The head is one line about the whole list; the product's own first line stays only when there is no pie to count.
        line = alert_summary(next((c for c in found if c.kind == "pie"), None))
        if line and used["source"] == "gateway-chart":
            head = keep_names_unread(line, head)

    # The vCenter alarm answer's own line says "red 4, yellow 2": the same count in the severity names, like Operations'.
    if tool == "vcenter_query" and used["source"] == "gateway-chart" and "트리거된" in head:
        line = vc_alarm_summary(next((c for c in found if c.kind == "pie"), None), head)
        if line:
            head = line

    # The alerts the gantt draws, as a table under it (dev-A's sketch, 159 11-05): 요약, 간트, 읽는 법, 표 --
    # the bar name is cut to 48 chars in the picture, the table says the whole of it. Gantt only; the pie's
    # legend already reads as text. The gantt and the table shrink TOGETHER down the SHRINK_ROWS ladder,
    # or the title's "n/m건" and the table would disagree about what was drawn.
    tabled = next((c for c in charts if c.kind == "gantt" and c.table_rows), None) if kind == "gantt" else None

    def sized(rows_n: int, with_table: bool = True) -> Dict[str, Any]:
        table = alert_table(tabled, rows_n) if with_table else ""
        body = head + "\n\n" + "\n\n".join(fence(c.render(rows_n), at=c.made) for c in charts)
        if table:
            body += "\n\n" + table
        # A level the ladder cut: the rows left out are in nobody's memory (Operations showed the whole level and dropped its
        # paging), so the answer says how many and where they come back -- 159 11-18, "INFORMATION 6건" drawn as five and
        # "나머지 보여줘" answered "모두 표시되었습니다".
        # Only a gantt drawn from the answer just asked: a remembered one may be a later page ("나머지 보여줘" then "해당 알림 간트" drew rows
        # 16~23), and the rows it left out are not the level's first ones -- the count said 30-8 and the next "나머지" went back to page one
        # (independent review R728b-1).
        fresh = used["source"] == "gateway-chart"
        left = cut_level(tabled or next((c for c in charts if c.kind == "gantt"), None), rows_n) if fresh else None
        out_used = used
        if left:
            body += (f"\n\n{left[0]} {left[1]}건 중 {left[1] - left[2]}건을 그렸습니다. "
                     f"나머지 {left[2]}건은 '나머지 보여줘' 로(이 단계 전체를 표로 보여 줍니다).")
            out_used = dict(used, gantt_cut=left[0], gantt_drawn=left[1] - left[2])
        # #271's lesson: a note must describe the reply it travels with -- it names the table only when one is there.
        note = ALONE_NOTE if not table else ALONE_NOTE.replace("the mermaid block(s) included",
                                                               "the mermaid block(s) and the table under them included")
        return {"ok": True, "status": 200, "reply": body + "\n\n" + SPACER,
                "note": note, "used": out_used, "next": chips}
    out = first_fitting((sized(n) for n in SHRINK_ROWS), cap)
    if out is None and tabled is not None:
        # Even three rows with their table did not fit: the chart is the asked-for thing, so the table goes first.
        out = first_fitting((sized(n, with_table=False) for n in SHRINK_ROWS), cap)
    if out is not None:
        return out
    # Even three rows did not fit (QA F9): the cap is the rule, so say so instead of sending more.
    return {"ok": True, "status": 200, "data": [], "error": "no_chart",
            "suggested_reply": f"'{base}' 의 {word} 차트가 응답 상한({cap}자)을 넘어 그리지 못했습니다.",
            "note": "Reply with `suggested_reply` only.", "used": used}
