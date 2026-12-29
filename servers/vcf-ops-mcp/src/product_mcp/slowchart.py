"""느려진 대상의 변화 시점 T ±2시간 그래프 (관리자, 2026-10-30 -- 이슈 #98 후속, B 리뷰 필요).
Slowdown change-point charts: the metrics around T ±2 hours (admin, 2026-10-30, follow-up to #98).

slowdown.py 가 T 를 찾거나(변화점 탐색) 받으면(T 전후 비교) 표 하나로 끝났다. 운영자는 "그 시점에 네트워크가
어땠는지" 를 보고 싶어 한다(10-30 관리자): 네트워크 드롭이 변했으면 rx/tx 그래프도, CPU·메모리가 변했으면 그 지표의
T ±2시간 그래프를. 변화점이 여럿이면 그래프는 가장 이른 것만 그리고 "N개 더" 라고 말하며, "다음 변화점 보여줘" 가
다음 것을 그린다(15분 기억, paging.py 와 같은 선택 -- Open WebUI 는 질문마다 MCP 세션을 새로 연다).
A table alone was the whole answer; operators want to see the metric around T. Network drops -> rx/tx chart too;
CPU/memory -> that metric's chart. Several change points -> draw only the earliest, say "N more", and "next change
point" draws the next one (15-minute memory, the same choice as paging.py).

그래프는 15분 롤업(stats/query intervalType MINUTES) 17점의 mermaid xychart-beta 한 블록 -- 같은 단위의 지표끼리
(rx/tx, 드롭 rx/tx) 한 그림에 선 여럿. 상한 안이면 표 밑에 붙이고, 아니면 "<대상> 변화 시점 그래프 보여줘" 칩을 남긴다
(게이트웨이 charts.py 와 같은 규칙: 표와 그래프가 다 들어가면 둘 다, 아니면 후속 질문).
The chart is one mermaid xychart-beta block of 17 points at 15-minute roll-up; metrics sharing a unit share the
picture as several lines. Attached under the table when it fits, else left as a chip (the gateway charts.py rule).
"""
from __future__ import annotations

import datetime as _dt
import logging
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from .chartfit import (MAX_AXIS_LABELS, _BLANKS, _INIT_LINE, _blank, chart_init, lean_init,  # noqa: F401 (re-exported)
                       thin_labels)
from .objname import first_label
from .timeofday import KST

log = logging.getLogger("product_mcp.slowchart")

WINDOW_MS = 2 * 3600000
STEP_MIN = 15
TTL = 15 * 60
# 선 색: 파랑, 빨강, 초록 -- Open WebUI 기본 테마에서 기본 연보라는 거의 안 보였다(trend.py 와 같은 이유).
# Line colours: blue, red, green -- the default pale purple was nearly invisible on Open WebUI (as in trend.py).
_PALETTE = ("#2563eb", "#dc2626", "#16a34a")
_COLOUR_KO = ("파랑", "빨강", "초록")

# Anchored like paging._ASKS: "esx08 알림 더 보여줘" within the 15 minutes is an alert question, not the
# next chart (QA F2). "변화 시점 더 보여줘" / "다음 그래프 보여줘" / "더 보여줘" are the next chart.
_NEXT = re.compile(r"^\s*(?:변화\s*(?:점|시점)\s*)?(?:다음|그다음|나머지|더)\s*(?:변화\s*점|변화\s*시점|시점|그래프|차트|것|거)?"
                   r"\s*(?:도|을|를|은|는)?\s*(?:보여|그려|알려)\s*(?:줘|주세요|줄래|봐)?\s*[.?!]*\s*$", re.I)
# The explicit phrase anywhere: the model rewrote the chip to "esx09 CPU 사용률 다음 변화점 보여줘" (159,
# 2026-10-30 16:11) and the anchored form above missed it. Safe only while a chart is pending.
# "다음 성능 변화 시점을 찾아줘": the model's paraphrase of the chip (159, 2026-10-30 21:17) -- an optional
# word between 다음 and 변화, and the sentence may end in 찾아/알려 rather than 보여.
_NEXT_PHRASE = re.compile(r"(?:다음|그다음|더)\s*(?:성능\s*|지표\s*)?(?:변화\s*(?:점|시점)|그래프|차트)"
                          r"|변화\s*(?:점|시점)\s*(?:더|다음|하나\s*더)", re.I)
# What brings a set-aside memory back, or answers "none" with no memory: the change-point words only --
# "다음 그래프 설명해줘" after another question is that question's (QA A-2). A sentence that still names
# another object ("db-02 다음 변화점 보여줘") is about that object, not the memory.
_REVIVE = re.compile(r"(?:다음|그다음|더)\s*(?:성능\s*|지표\s*)?변화\s*(?:점|시점)|변화\s*(?:점|시점)\s*(?:더|다음|하나\s*더)", re.I)
_OTHER_NAME = re.compile(r"(?<![A-Za-z0-9_.\-])[A-Za-z][A-Za-z0-9_.\-]*\d[A-Za-z0-9_.\-]*")
# "T" as a whole letter only: with re.I a bare T matched the end of "alert", "percent", "count" and
# stole "db-01 alert 그래프" from the alert route (QA F1).
_CHART_ONLY = re.compile(r"(변화\s*(점|시점)|느려진\s*시점|(?<![A-Za-z])T(?![A-Za-z]))\s*(의|에\s*대한|주변|전후)?\s*(그래프|차트)",
                         re.I)

_LOCK = threading.Lock()
_PENDING: Dict[str, Any] = {}
# What `clear()` set aside: the model turned one "다음 변화점 보여줘" into a metric question in between
# (159, 2026-10-30 21:17: "ks-ops의 다음 성능 변화 시점을 찾아줘" -> no_match cleared the memory, and the
# next "(다음 변화점 보여줘)" got an empty stats table). The explicit phrase brings it back within TTL;
# the bare "더 보여줘" does not, since that one really may mean the list in between.
_SET_ASIDE: Dict[str, Any] = {}


def asks_next(request: str) -> bool:
    """"다음 변화점 보여줘"·"더 보여줘" 이고 맡겨 둔 변화점이 남아 있을 때만 -- 목록의 "나머지 보여줘"(paging.py)
    와 겹치는 문장이라, 기억이 없으면 그쪽이 받는다. 모델이 앞에 붙인 맡긴 대상의 이름은 떼고 본다
    ("esx09.rainbow.lab 다음 변화점 보여줘", 159 2026-10-30).
    "Next change point" / "show more" only while a change point is pending -- the sentence overlaps the list
    paging's, so without a memory the list route takes it. The pending target's name the model prepends
    is stripped first ("esx09.rainbow.lab 다음 변화점 보여줘", 159, 2026-10-30)."""
    with _LOCK:
        if not _PENDING or time.time() - _PENDING["at"] > TTL:
            if not _REVIVE.search(request or ""):
                return False
            if not (_SET_ASIDE and time.time() - _SET_ASIDE["at"] <= TTL):
                # No memory at all (the TTL passed, 159 "빈 지표 표"): still this route, which answers
                # "nothing to draw" instead of the stats path's empty table (QA A-4).
                return not _OTHER_NAME.search(request or "")
            aside = str((_SET_ASIDE.get("picked") or {}).get("name") or "")
            rest = re.sub(re.escape(aside), " ", request or "", flags=re.I) if aside else (request or "")
            rest = re.sub(re.escape(first_label(aside)), " ", rest, flags=re.I) if aside else rest
            if _OTHER_NAME.search(rest):
                return False
            _PENDING.clear()
            _PENDING.update(_SET_ASIDE)
            _SET_ASIDE.clear()
        target = str((_PENDING.get("picked") or {}).get("name") or "")
    text = request or ""
    if target:
        text = re.sub(r"(?<![A-Za-z0-9_.\-])" + re.escape(target) + r"(?![A-Za-z0-9_.\-])\s*(?:의|은|는|도)?\s*", " ", text,
                      flags=re.I)
        short = first_label(target)
        if short and short != target.lower():
            text = re.sub(r"(?<![A-Za-z0-9_.\-])" + re.escape(short) + r"(?![A-Za-z0-9_.\-])\s*(?:의|은|는|도)?\s*", " ", text,
                          flags=re.I)
    return bool(_NEXT.search(text) or _NEXT_PHRASE.search(text))


def asks_chart_only(request: str) -> bool:
    return bool(_CHART_ONLY.search(request or ""))


def pending_for(name: str) -> bool:
    """The model fills `name` with the VM of the last table ("다음 변화점 보여줘", name="db-01"): that is
    still the next chart when the name is the pending target's (QA F3)."""
    with _LOCK:
        target = str((_PENDING.get("picked") or {}).get("name") or "") if _PENDING else ""
    return bool(name) and bool(target) and name.strip().lower() in target.lower()


def forget_aside() -> None:
    """새 느려짐 분석이 시작됐다: 옆에 둔 것은 이제 이전 대상의 것이라 버린다(QA A-1: db-02 분석이 변화점 없음으로
    끝난 뒤 "다음 변화점" 이 db-01 을 되살렸다). / A new slowdown analysis drops what was set aside."""
    with _LOCK:
        _SET_ASIDE.clear()


def clear() -> None:
    """다른 질문이 왔다: 맡긴 것을 치우되, 명시적인 "다음 변화점" 이 TTL 안에 오면 되살릴 수 있게 옆에 둔다.
    Another question came: the memory steps aside, recoverable by an explicit "next change point" within TTL."""
    with _LOCK:
        if _PENDING:
            _SET_ASIDE.clear()
            _SET_ASIDE.update(_PENDING)
        _PENDING.clear()


class Group(list):
    """그림 하나의 키들 + 그 그림의 주인공 라벨("" 면 주인공이 그 그림에 없다).
    `_to_scale` 이 이것을 필요로 한다: 주인공은 그 그림이 존재하는 이유인데, HOST_KEYS 에서는
    주인공(`cpu|readyPct`)이 제 계열의 첫 키가 아니다 -- `cpu|capacity_usagepct_average` 가 먼저다. 첫 선을
    주인공으로 가정했더니 호스트 질문에서는 아무 선도 빠지지 않아 #225 가 그대로 남아 있었다
    (QA, 2026-11-03). 주인공이 없는 그림(네트워크 드롭이 끌고 온 처리량 rx/tx)에서는 뺄 기준이
    없으므로 아무것도 빼지 않는다 -- 거기서는 큰 선이 바로 답이다.
    A chart's keys plus the lead's label ("" when the lead is not in this chart). The lead is not the
    first key of its family in HOST_KEYS, so assuming lines[0] dropped nothing for hosts."""

    lead: str = ""


def groups_for(lead_key: str, keys) -> List[List[Tuple[str, str, str, bool]]]:
    """먼저 변한 지표가 끌고 올 그래프 묶음: 같은 계열(net·cpu·mem·virtualDisk…)·같은 단위의 키끼리 한 그림.
    네트워크 드롭이 변했으면 처리량(rx/tx) 그림을 먼저 -- 드롭 수만으로는 트래픽이 늘어서인지 알 수 없다(10-30 관리자).
    The chart groups a lead metric brings: keys of the same family and unit share one picture. A network-drop
    lead puts the throughput (rx/tx) picture first -- drop counts alone do not say whether traffic grew."""
    family = lead_key.split("|", 1)[0]
    lead_unit = next((u for k, _, u, _ in keys if k == lead_key), "")
    family_keys = [k for k in keys if k[0].split("|", 1)[0] == family and k[2] == lead_unit]
    # 주인공을 맨 앞으로 놓고 나서 세 개로 자른다. 자른 뒤에 정렬하면 계열의 네 번째인 주인공이
    # 잘려 나가 제 그림에서 빠진다. 그림에서도 주인공이 먼저 오고, `_to_scale` 이 그것을 기준으로 삼는다.
    # The lead goes first, then the slice: slicing first would cut a lead that is fourth in its family.
    same = ([k for k in family_keys if k[0] == lead_key] + [k for k in family_keys if k[0] != lead_key])[:3]
    out = []
    if same:
        ordered = Group(same)
        ordered.lead = next((label for key, label, _u, _f in ordered if key == lead_key), "")
        out.append(ordered)
    if family == "net" and lead_unit == "개":
        rate = [k for k in keys if k[0].startswith("net|") and k[2] != "개"][:3]
        if rate:
            out.insert(0, Group(rate))        # 주인공이 없는 그림 / no lead in this one
    return out


def kst(ms: int) -> str:
    return _dt.datetime.fromtimestamp(ms / 1000.0, KST).strftime("%m-%d %H:%M")


# T ±2시간 안에서 선이 평평하면(폭이 최댓값의 10% 미만) 급증이 그 창 밖에 있다: 159 10-31 02:15, "CPU 5.67 → 40.54 %
# (7.2배)" 표 밑에 37~38% 평선만 그려졌다(하루 단위 변화점의 시 단위 보정이 뒤쪽 평지에 놓였다). 그때는 T ±24시간 3시간 평균.
# A flat line inside T ±2h (range under 10% of the top) means the jump lies outside the window (159 10-31
# 02:15: a 5.67 -> 40.54 % table over a 37~38 % flat line). Then T ±24h at 3-hour averages is drawn instead.
WIDE_MS = 24 * 3600 * 1000
FLAT_RATIO = 0.10


# 같은 단위가 같은 눈금은 아니다. CPU ready(0.1% 대)와 CPU 사용률(40% 대)은 둘 다 "%" 라 `groups_for` 가 한 그림에
# 넣었고, 축이 0~47.7 로 잡혀 "0.06 → 0.14 % (2.3배)" 라고 적어 놓은 주인공 선이 바닥에 깔려 보이지 않았다
# (데모 리허설 2026-11-03, #225). `_flat` 아래 주석이 같은 사실을 알고 있었지만 평평 판정에만 쓰고 있었다.
# 그림의 목적은 주인공의 변화를 보이는 것이므로, 주인공을 가릴 만큼 큰 동반 선은 뺀다.
# Same unit is not same scale: the lead's change was invisible under a companion an order of magnitude larger.
SCALE_GAP = 10.0


def _to_scale(lines: List[Tuple[str, List[Tuple[int, float]]]], lead: str = ""
              ) -> Tuple[List[Tuple[str, List[Tuple[int, float]]]], List[str]]:
    """(그릴 선, 뺀 선의 이름). 주인공 선은 언제나 남는다. 주인공을 못 찾으면 아무것도 빼지 않는다 --
    그림에 주인공이 없는 묶음(처리량 rx/tx)에서는 큰 선이 바로 답이다.
    (lines to draw, names dropped). The lead is always kept; with no lead in the chart nothing is
    dropped -- there the large line is the answer."""
    if len(lines) < 2 or not lead:
        return lines, []
    at = next((i for i, (label, _pts) in enumerate(lines) if label == lead), -1)
    if at < 0:
        return lines, []
    lead_top = max((x for _, x in lines[at][1]), default=0.0)
    if lead_top <= 0:
        return lines, []          # 주인공이 0 이면 견줄 수가 없다 / nothing to compare against
    kept, dropped = [lines[at]], []
    for index, (label, pts) in enumerate(lines):
        if index == at:
            continue
        if max((x for _, x in pts), default=0.0) > lead_top * SCALE_GAP:
            dropped.append(label)
        else:
            kept.append((label, pts))
    return kept, dropped


def _flat(lines: List[Tuple[str, List[Tuple[int, float]]]]) -> bool:
    """묶음의 어느 선도 창 안에서 뚜렷이 움직이지 않는가 -- 폭은 묶음 전체의 최댓값(y 축 상한)에 견준다: CPU ready 가
    0.4↔0.6 으로 흔들리는 것은 40% 축에서 보이지 않는데 선 자체 기준으로는 "움직임" 이었다(QA F4 on #159).
    No line of the group moves inside the window -- range against the group's top (the y-axis), not each
    line's own: CPU ready wobbling 0.4-0.6 is invisible on a 40% axis but read as movement by its own top."""
    top = max((x for _, pts in lines for _, x in pts), default=0.0)
    if top <= 0:
        return True
    return all((max(x for _, x in pts) - min(x for _, x in pts)) / top < FLAT_RATIO for _, pts in lines)


async def draw(svc, picked: Dict[str, Any], t_ms: int, group) -> str:
    """T ±2시간, 15분 평균, 묶음의 선 여럿 -- 한 호출; 평평하면 T ±24시간 1시간 평균으로 한 번 더(호출 하나 더).
    점이 3개 미만이면 빈 문자열.
    T ±2 hours at 15-minute averages, one line per key of the group -- one call; a flat window is redrawn as
    T ±24 hours at 3-hour averages (one more call). Under 3 points: empty."""
    lines, gone = await _span_lines(svc, picked, group, t_ms - WINDOW_MS, t_ms + WINDOW_MS, minutes=STEP_MIN,
                                    tail=f"변화 시점 {kst(t_ms)} 전후 2시간")
    if lines and _flat(lines):
        # 3-hour averages: 16 points, the same count as the ±2h chart, so the answer stays the same size.
        wide, wide_gone = await _span_lines(svc, picked, group, t_ms - WIDE_MS, t_ms + WIDE_MS, hours=3,
                                            tail=f"변화 시점 {kst(t_ms)} 전후 24시간")
        if wide and not _flat(wide):
            return _render(picked, group, wide, tail=f"변화 시점 {kst(t_ms)} 전후 24시간", label_fmt="%d일%H시",
                           dropped=wide_gone, step=_step_words(3, 0))
    return (_render(picked, group, lines, tail=f"변화 시점 {kst(t_ms)} 전후 2시간", label_fmt="%H:%M", dropped=gone,
                    step=_step_words(0, STEP_MIN))
            if lines else "")


async def draw_week(svc, picked: Dict[str, Any], group, now: int) -> str:
    """최근 7일, 12시간 평균(14점) -- 의심한 층에 변화점이 없을 때 그 층의 추이(suspect.py, 2026-10-30).
    6시간(28점)은 축 글자가 겹쳤다(mmdc 1100px). / 6-hour (28 points) overlapped the axis labels; 12-hour fits.
    The last 7 days at 12-hour averages (14 points) -- the suspected layer's trend when it has no change point."""
    return await draw_span(svc, picked, group, now - 7 * 86400000, now, hours=12, tail="최근 7일(last 7 days)",
                           label_fmt="%d일%H시")


async def draw_span(svc, picked: Dict[str, Any], group, begin: int, end: int, hours: int = 1, minutes: int = 0,
                    tail: str = "", label_fmt: str = "%H:%M") -> str:
    """한 구간의 묶음 선 그래프 -- draw(T±2h)·draw_week(7일)가 함께 쓴다. / One span's multi-line chart."""
    lines, gone = await _span_lines(svc, picked, group, begin, end, hours, minutes, tail)
    return (_render(picked, group, lines, tail, label_fmt, dropped=gone,
                    step=_step_words(hours, minutes)) if lines else "")


async def _span_lines(svc, picked: Dict[str, Any], group, begin: int, end: int, hours: int = 1, minutes: int = 0,
                      tail: str = "") -> Tuple[List[Tuple[str, List[Tuple[int, float]]]], List[str]]:
    """한 구간의 선들(라벨, 점)과 눈금이 달라 뺀 선의 이름. 점 3개 미만인 선도 뺀다.
    The span's (label, points) lines plus the names dropped for scale; under 3 points also dropped."""
    from . import slowdown
    series = await slowdown._series(svc, picked["id"], group, begin, end, hours, minutes=minutes)
    # Name each line from the read just made, as the answer's table rows are: a datastore line read from the
    # physical-disk alternate under the plain datastore label named another thing in the title and the
    # glossary while the row beside it said "(물리 디스크 기준)" (#391 M10, QA on #872). Read right after
    # this _series call -- the next call overwrites what it records.
    named = {label: slowdown.row_label(key, label) for key, label, _u, _f in group}
    lines: List[Tuple[str, List[Tuple[int, float]]]] = []
    for key, label, unit, _ in group:
        pts = [(t, x) for t, x in series.get(key) or [] if begin <= t <= end]
        if len(pts) >= 3:
            lines.append((named[label], pts))
    # 159 showed a chip and no chart with nothing to say why (2026-10-30): the point counts tell
    # "no 15-minute data at T" from "did not fit the cap" (attach logs the latter).
    log.info("slowchart %s %s points=%s", picked.get("name"), tail,
             {k.split("|", 1)[1]: len(series.get(k) or []) for k, *_ in group})
    # 뺀 선의 이름만 알리면 "그 지표는 안 변했나?" 로 읽혀 한 번 더 묻게 된다 -- "한 질문 한 호출" 과
    # 어긋난다. 그 선이 이 창에서 어디에 있었는지 한 조각 붙인다(QA O5 on #225, 2026-11-03).
    # The name alone reads as "did it not move?", costing another turn: carry its range in this window.
    points = dict(lines)
    units = {named[label]: unit for _key, label, unit, _flag in group}
    lead = getattr(group, "lead", "")
    lines, dropped = _to_scale(lines, named.get(lead, lead))
    dropped = [f"{label}(이 창에서 {min(x for _t, x in points[label]):.1f}"
               f"~{max(x for _t, x in points[label]):.1f} {units.get(label, '')})".replace(" )", ")")
               for label in dropped]
    if dropped:
        log.info("slowchart %s %s dropped (scale): %s", picked.get("name"), tail, dropped)
    return lines, dropped


# 초보 운영자가 그림만 보고 알 수 있도록, 그린 지표의 뜻을 한 줄로 붙인다(관리자 2026-11-03).
# 그린 선의 것만 붙인다 -- 전부 붙이면 답이 상한에 걸려 그림이 잘린다.
# One line per metric actually drawn, so an operator new to vSphere can read the picture.
TERMS = {
    "CPU ready": "VM 이 CPU 를 받으려고 기다린 시간의 비율 — 높으면 호스트 CPU 경합",
    "CPU co-stop": "여러 vCPU 가 서로를 기다린 시간의 비율 — 높으면 vCPU 를 너무 많이 준 것",
    "CPU 사용률": "준 CPU 중 실제로 쓴 비율",
    "메모리 사용률": "할당된 메모리 중 실제로 쓰고 있는 비율",
    "메모리 ballooning": "호스트가 VM 안에서 회수해 간 메모리 양 — 0 이 아니면 호스트 메모리가 모자람",
    "메모리 swapped": "호스트가 VM 메모리를 디스크로 내린 양 — 0 이 아니면 이미 느려짐",
    "메모리 swap 사용": "호스트가 디스크로 내려 둔 메모리 양 — 0 이 아니면 메모리가 모자람",
    "디스크 읽기 지연": "읽기 한 번에 걸린 시간",
    "디스크 쓰기 지연": "쓰기 한 번에 걸린 시간",
    "데이터스토어 읽기 지연": "데이터스토어에서 읽기 한 번에 걸린 시간",
    "데이터스토어 쓰기 지연": "데이터스토어에 쓰기 한 번에 걸린 시간",
    "디스크 읽기 IOPS": "초당 읽기 횟수 — 지연과 함께 본다",
    "디스크 쓰기 IOPS": "초당 쓰기 횟수 — 지연과 함께 본다",
    "네트워크 수신(rx)": "받은 트래픽(rx = receive, 들어오는 쪽)",
    "네트워크 송신(tx)": "보낸 트래픽(tx = transmit, 나가는 쪽)",
    "네트워크 사용": "주고받은 트래픽의 합",
    "네트워크 수신 드롭": "받다가 버린 패킷 수(rx drop) — 0 이 아니면 포트·MTU·버퍼를 본다",
    "네트워크 송신 드롭": "보내다가 버린 패킷 수(tx drop) — 0 이 아니면 포트·MTU·버퍼를 본다",
}
# A datastore line read from the physical-disk alternate (#391 M10) is not "time on the datastore": say what
# it is, so the glossary does not explain the LUN value with the datastore meaning.
for _verb in ("읽기", "쓰기"):
    TERMS[f"데이터스토어 {_verb} 지연 (물리 디스크 기준)"] = (
        f"호스트가 본 물리 디스크(LUN)의 {_verb} 한 번에 걸린 시간 — 데이터스토어 지연 지표를 읽지 못해 대신 보인 값")


def _step_words(hours: int, minutes: int) -> str:
    """"15분 평균" / "3시간 평균" -- 가로축 이름에 붙여 한 점이 무엇인지 말한다."""
    if minutes:
        return f"{minutes}분 평균"
    if hours >= 24:
        return f"{hours // 24}일 평균"
    return f"{hours}시간 평균" if hours else ""


def _x_title(step: str, label_fmt: str) -> str:
    """가로축 이름. A 의 #229 형식: "시간 (KST, 15분 평균)", 하루 이상이면 "날짜 (KST, 1일 평균)"."""
    what = "날짜" if "일" in label_fmt else "시간"
    return f"{what} (KST, {step})" if step else f"{what} (KST)"


def _y_title(group, lines, unit: str) -> str:
    """세로축 이름: 단위가 있으면 단위만("(ms)", "(KB)") -- 무엇의 값인지는 제목이 색과 함께 말한다.

    긴 이름은 눈금 숫자를 덮는다. 선 2개의 24자짜리 "디스크 읽기 지연·디스크 쓰기 지연 (ms)" 가 1.8·1.6 을
    ".8, .6" 으로 보이게 했고(159 화면 2026-11-13, #578), 선 1개의 "메모리 swapped (KB)" 도 눈금이 소수
    ("0.25")일 때 0.3·0.25·0.2 를 덮었다(같은 날, df04c28 화면 확인). 전체 init 줄의 여백으로는 막지 못한다:
    "(%)" 처럼 짧은 이름도 눈금에 닿을 만큼 붙어 그려진다. A 의 #229 형식("CPU 사용률 (%)")은 제목이 선의
    이름을 말하지 않는 용량 추이 그래프의 것이고, 이 그래프의 제목은 늘 "<대상> <지표>(색)" 이다.
    단위가 없으면 줄일 말이 없어 이름을 그대로 둔다(너무 길면 주인공만).
    The unit alone when there is one: a long title is drawn over the tick numbers -- two lines' 24 characters hid
    1.8 and 1.6 (#578), and one line's "메모리 swapped (KB)" hid 0.3, 0.25 and 0.2 once the ticks were decimals
    (159 screen, df04c28). The init line's padding does not prevent it; even "(%)" touches the ticks. The #229
    form belongs to the capacity charts, whose title does not name the line; this chart's title always does.
    """
    if unit:
        return f"({unit})"
    names = [label for label, _pts in lines]
    joined = "·".join(names)
    if len(joined) > 24:                       # 축 이름이 너무 길면 주인공만 / too long: the lead alone
        joined = getattr(group, "lead", "") or names[0]
    return joined

def _render(picked: Dict[str, Any], group, lines: List[Tuple[str, List[Tuple[int, float]]]], tail: str,
            label_fmt: str, dropped: Optional[List[str]] = None, step: str = "") -> str:
    """선들을 mermaid xychart 로. 눈금이 달라 뺀 선이 있으면 그림 밑에 그렇게 적는다 -- 말없이 빼면
    "그 지표는 안 변했나?" 로 읽힌다. / The lines as a mermaid xychart, saying which were dropped for scale."""
    unit = group[0][2]
    # x 축은 가장 긴 선의 시각; 다른 선은 그 시각에 맞춰 놓고 빈 자리는 0 이 아니라 앞 값(선이 바닥으로 꺼지지 않게).
    # The x axis is the longest line's clock; the others align to it, a hole repeats the previous value.
    base = max(lines, key=lambda ln: len(ln[1]))[1]
    stamps = [t for t, _ in base]
    labels = ", ".join(f'"{x}"' for x in thin_labels(
        [_dt.datetime.fromtimestamp(t / 1000.0, KST).strftime(label_fmt) for t in stamps]))
    lo = min(x for _, pts in lines for _, x in pts)
    hi = max(x for _, pts in lines for _, x in pts)
    pad = max((hi - lo) * 0.1, 0.5)
    y0, y1 = max(0.0, lo - pad), hi + pad
    if unit == "%" and hi <= 100.0:
        y1 = min(100.0, y1)
    body = []
    for _, pts in lines:
        by_t = dict(pts)
        last = pts[0][1]
        vals = []
        for t in stamps:
            last = by_t.get(t, last)
            vals.append(f"{last:.2f}")
        body.append(f"  line [{', '.join(vals)}]")
    legend = "·".join(f"{lb}({_COLOUR_KO[i]})" for i, (lb, _) in enumerate(lines))
    title = f"{picked['name']} {legend} -- {tail}".replace('"', "'")
    palette = ", ".join(_PALETTE[:len(lines)])
    # 가로축 제목이 없으면 렌더러가 날짜 줄 밑에 자리를 잡아 주지 않아 159 화면에서 날짜가 반쯤
    # 잘렸다. 세로축도 (축 여백 없이) 단위만 적어 두었더니 눈금 숫자와 겹쳤다(2026-11-03). 제목을 주면 둘 다 풀린다
    # -- _y_title 은 단위가 있으면 단위만 준다(#578: 긴 이름은 눈금을 덮는다).
    # x·y 라벨은 글자가 아니라 자리를 만든다: 없으면 날짜 줄이 잘리고 단위가 눈금과 겹친다.
    x_title = _x_title(step, label_fmt)
    return ("```mermaid\n"
            # 캔버스·글자 크기·여유는 `chart_init` 한 곳에서 -- 159 에서 1100x460 은 너무 크고 글자가 잘렸다.
            + chart_init(palette, uniform=False) +
            "xychart-beta\n"
            f'  title "{title}"\n'
            f'  x-axis "{x_title}" [{labels}]\n'
            f'  y-axis "{_y_title(group, lines, unit)}" {y0:.1f} --> {y1:.1f}\n'
            + "\n".join(body) + "\n```"
            + (f"\n함께 그리지 않음(not drawn, different scale): {', '.join(dropped)}"
               " -- 같은 축에 두면 위 선이 가려집니다." if dropped else "")
            + _reading(lines, step))


# 용어 블록의 표식. 답이 상한을 넘으면 그림보다 이것을 먼저 뗀다 -- 그림이 답이고 용어는 거들 뿐이다.
# The glossary's marker: dropped before the chart when the answer is over the cap.
READING_MARK = "\n읽는 법: "


def _reading_steps(reading: str):
    """용어 블록을 줄여 가는 단계: 전부 -> 지표 뜻만 -> 없음.

    배포 기본값(OPS_MAX_RESPONSE_CHARS=1500)에서는 전부가 안 들어간다. 한 번에 버리면 운영자가
    달라고 한 지표 뜻까지 사라진다 -- "읽는 법" 한 줄을 먼저 뗀다(QA 2026-11-03, F12).
    Steps for trimming the glossary: all, terms only, none.
    """
    if not reading:
        return ("",)
    whole = READING_MARK + reading
    terms = [ln for ln in reading.split("\n") if ln.startswith("· ")]
    return (whole, "\n" + "\n".join(terms) if terms else "", "")


def _trials(body: str, reading: str):
    """상한에 맞출 때 (그림, 용어) 를 시도하는 순서. 용어는 운영자가 달라고 한 것이라 그림 꾸밈보다 먼저
    지킨다: 전체 그림 + 용어(전부, 뜻만) -> 간단한 그림 + 용어 -> 전체 그림 -> 간단한 그림.
    The order tried: the full chart with the glossary, the lean chart with it, then without it."""
    steps = _reading_steps(reading)
    with_gloss = [t for t in steps[:-1] if t]
    lean = lean_init(body)
    out = [(body, t) for t in with_gloss] + [(lean, t) for t in with_gloss] + [(body, ""), (lean, "")]
    seen, uniq = set(), []
    for item in out:
        if item not in seen:
            seen.add(item)
            uniq.append(item)
    return uniq


def _reading(lines, step: str) -> str:
    """그림 읽는 법 한 줄 + 그린 지표의 뜻. 초보 운영자가 그림만 보고 알 수 있게(관리자 2026-11-03)."""
    said = [f"{label} = {TERMS[label]}" for label, _pts in lines if label in TERMS]
    if not said:
        return ""
    how = f"가로는 시간(KST){', 한 점은 ' + step if step else ''}, 세로는 아래 지표의 값입니다."
    return READING_MARK + how + "\n" + "\n".join(f"· {line}" for line in said)


def entries_for(points: List[Tuple[int, str]], keys, lines: Optional[Dict[Tuple[int, str], str]] = None
                ) -> List[Dict[str, Any]]:
    """변화점 목록 [(t, key)] (시간순) -> 그릴 묶음 목록. 같은 시각(1시간 안)·같은 묶음은 하나로. `lines` 는 변화점마다
    "지표 전 → 후 (배수)" 한 줄 -- 다음 변화점 답의 머리에 적어, 모델이 그래프 점을 전/후로 읽어 적지 않게(159 10-30 23:12·00:04).
    Change points [(t, key)] in time order -> the chart entries; same hour and same group collapse. `lines` gives each
    change point its "metric before → after (ratio)" line, printed in the next-point head so the model has the
    server's numbers instead of reading two chart points (159, 2026-10-30 23:12 and 00:04 -- the note alone did not hold)."""
    out: List[Dict[str, Any]] = []
    seen = set()
    for t, key in points:
        for group in groups_for(key, keys):
            mark = (t // 3600000, tuple(k for k, *_ in group))
            if mark in seen:
                continue
            seen.add(mark)
            # The lead's own line too: a drop change draws the rx/tx group first, whose keys are not the
            # drop's -- its line says why that chart is shown, and the drop group that follows repeats it
            # on purpose (QA F2 weighed the repeat against a chart with no numbers).
            said = [lines[(t2, k)] for (t2, k) in (lines or {}) if t2 // 3600000 == t // 3600000
                    and (k == key or k in {g[0] for g in group})]
            out.append({"t": t, "group": group, "lead": key, "lines": said})
    return out


# 159 10-30 23:12: the model dropped the block and wrote "85.19% -> 85.10%, 0.99배" read off two chart points
# as if the server had compared them. The chart is the answer; its points are not a before/after.
CHART_NOTE = ("`reply` holds a ```mermaid block: your answer MUST contain that block verbatim, fences and "
              "all, at the same place -- an answer without it is wrong. Never turn the chart into a table or "
              "quote its points as before/after values or a ratio: the only numbers you may state are the "
              "ones written in `reply` outside the block.")


def remember(picked: Dict[str, Any], entries: List[Dict[str, Any]], shown: int) -> None:
    """맡긴다. 다 보였어도 15분은 기억해 "다음 변화점 보여줘" 가 지표 표가 아니라 "더 없음" 으로 답하게(159 10-30).
    Kept even when every entry was shown, so "next change point" answers "no more" instead of a metric table."""
    with _LOCK:
        _PENDING.clear()
        _SET_ASIDE.clear()
        if entries:
            _PENDING.update(picked=dict(picked), entries=list(entries), shown=shown, at=time.time())


def more_line(entries: List[Dict[str, Any]], shown: int) -> Tuple[str, str]:
    """(the "N more" line, the chip). Entries at the same hour as the one shown are other metric
    families of one T, not further change points -- the operator reads "다음 변화점" as another
    time (QA F5), so those are called "같은 시점의 다른 지표 그래프"."""
    left = entries[shown:]
    if not left:
        return "", ""
    same_t = all(e["t"] // 3600000 == entries[shown - 1]["t"] // 3600000 for e in left) if shown else False
    if same_t:
        return (f"같은 시점의 다른 지표 그래프 {len(left)}개 더 있음(more charts at that time) -- '다음 그래프 보여줘' 로 그립니다.",
                "다음 그래프 보여줘")
    return (f"변화 시점 그래프 {len(left)}개 더 있음(more change points) -- '다음 변화점 보여줘' 로 다음 것을 그립니다.",
            "다음 변화점 보여줘")


def onset_ko(ms: int) -> str:
    """칩에 넣는 시점 "10월 26일 15시" -- "…부터" 가 붙으면 baseline.onset_in 이 다시 읽는다(분은 버린다: 변화점은 정시).
    The onset for a chip, "10월 26일 15시" -- with "…부터" baseline.onset_in reads it back (minutes dropped)."""
    d = _dt.datetime.fromtimestamp(ms / 1000.0, KST)
    # An onset with minutes keeps them: the chip "9시부터 …" asked again at 09:00 and contradicted the 09:30 answer
    # (review R924 P2-2); slowdown.onset_ms now reads "9시 30분부터" back.
    return f"{d.month}월 {d.day}일 {d.hour}시" + (f" {d.minute}분" if d.minute else "")


async def attach(svc, picked, entries: List[Dict[str, Any]], out: Dict[str, Any], cap: int,
                 chip: str = "") -> None:
    """첫 묶음을 그려 답(out) 전체가 wire_len 으로 상한 안이면 reply 밑에 붙이고, 아니면 칩(chip, 기본 "<대상> 변화
    시점 그래프 보여줘")을 next 앞에 둔다. 크기는 reply 길이가 아니라 답 전체의 wire_len 으로 잰다(QA F4).
    Draw the first entry: when the whole answer still fits the cap by wire_len it goes under the reply,
    else the chip goes first in `next`. Measured on the whole answer, not the reply's length (QA F4)."""
    if not entries:
        return
    chart = await draw(svc, picked, entries[0]["t"], entries[0]["group"])
    line, next_chip = more_line(entries, 1)
    fitted, wire = open_with_chart(out, chart, cap, line=line, next_chip=next_chip)
    if not fitted and chart and "data" in out:
        # data 를 빼고 한 번 더(7일 그래프의 slowdown._attach_week 와 같은 규칙): 간단한 그림이 축 여백을 남기느라
        # 66자 길어져, 상한을 7자 넘긴 변화 그래프가 칩으로 밀렸다(#578). _finish 도 상한을 넘으면 data 를 뺀다.
        # Once more without `data`, as _attach_week does: the lean chart keeps its axis padding now (+66 chars) and a
        # change chart 7 characters over the cap went out to a chip. _finish drops data over the cap anyway.
        slim = {k: v for k, v in out.items() if k != "data"}
        fitted, wire = open_with_chart(slim, chart, cap, line=line, next_chip=next_chip)
        if fitted:
            out.clear()
            out.update(slim)
    if not fitted and chart:
        fitted, wire = fit_without_chips(out, chart, cap, line=line, next_chip=next_chip)
    if fitted:
        remember(picked, entries, 1)
        log.info("slowchart %s attached (%d <= cap %d, %d entries)", picked.get("name"), wire, cap, len(entries))
        return
    log.info("slowchart %s chip: %s (wire %d > cap %d)", picked.get("name"),
             "no points" if not chart else "too big", wire, cap)
    leave_chip(picked, entries, out, chip)


def open_with_chart(out: Dict[str, Any], chart: str, cap: int, line: str = "", next_chip: str = "",
                    spare_chips: bool = True) -> Tuple[bool, int]:
    """그래프를 답(out) 맨 앞에 둔 시험본을 만들어 wire_len 이 상한 안이면 out 에 반영한다 -> (붙였는가, 시험본 wire_len).
    attach(T±2h)와 slowdown._attach_week(7일)가 같은 규칙을 쓴다. 빈 그래프는 (False, 0).
    The chart opens the reply: placed after the table and the 읽지 못함 line, the 159 model dropped it
    while paraphrasing (2026-10-30 15:46). The note names the block as required too.
    First of all: after the first line the esx09 chart was still dropped once in two while ks-ops's
    survived (159, 16:11) -- the opening block of a reply is what the model keeps.
    Build the answer with the chart in front and apply it when it fits the cap by wire_len (QA F4: the whole
    answer, not the reply's length) -> (applied, the trial's wire_len). Shared by attach and _attach_week."""
    if not chart:
        return False, 0
    from .tools import wire_len
    # 용어 설명은 그림 바로 밑이 아니라 답의 맨 끝에 둔다. 그림과 판정 사이에 끼면 "판정은 그림 바로
    # 뒤" 라는 약속이 깨지고(QA F8), 모델이 옮겨 적다가 판정을 흘린다.
    # The glossary goes last, not between the chart and the verdict the model must keep next to it.
    body, _, reading = chart.partition(READING_MARK)
    # 상한을 넘으면 용어를 한 번에 버리지 않고 줄인다: 전부 -> 지표 뜻만 -> 없음. 배포 기본값
    # 1500 에서는 전부가 안 들어가는데, 지표 뜻만이면 들어간다 -- 운영자가 달라고 한 것이 그것이다
    # (QA 2026-11-03, F12).
    # The glossary degrades in steps instead of all-or-nothing: at the deployed cap the terms fit
    # even when the "how to read" line does not.
    # 다 안 들어가면 그래프를 버리기 전에 칩을 뒤에서부터 뺀다(A 의 #578 의견): 축 글자가 겹친 그래프나 그래프 없는
    # 답보다 칩이 적은 답이 낫다. 첫 칩 하나는 남긴다. 하나만 빼서는 모자랐다: 선 3개인 sc-fill01 의 CPU 그래프가
    # 159 에서 칩 하나를 빼고도 상한을 넘겨 "chart did not fit" 이 됐다(2026-11-13).
    # Before giving the chart up, drop chips from the end (A on #578), never the first one. One was not enough:
    # the three-line CPU chart of sc-fill01 still missed the cap on 159 with a single chip gone.
    # `spare_chips` (기본): 칩은 건드리지 않는다 -- 부르는 쪽이 data 를 먼저 빼 보고(모델은 reply 만 옮긴다),
    # 그래도 안 될 때 spare_chips=False 로 다시 부른다. 칩이 data 보다 먼저 빠지면 2,800 에서 멀쩡하던 답이 칩 둘을 잃었다.
    # By default the chips stay: callers try without `data` first (the model relays only the reply) and come back
    # with spare_chips=False last -- chips going before data cost a roomy 2,800 answer two of its three chips.
    chips = list(out.get("next") or [])
    for keep in ([chips] if spare_chips else [chips[:n] for n in range(len(chips), 0, -1)] or [chips]):
        for pic, tail_note in _trials(body, reading):
            trial = dict(out, reply=pic + "\n\n" + out["reply"] + ("\n\n" + line if line else "") + tail_note,
                         note=CHART_NOTE + " " + str(out.get("note") or ""))
            if next_chip or keep != chips:
                trial["next"] = ([next_chip] if next_chip else []) + keep
            wire = wire_len(trial)
            if wire <= cap:
                out.update(trial)
                return True, wire
    return False, wire


def fit_without_chips(out: Dict[str, Any], chart: str, cap: int, line: str = "", next_chip: str = "") -> Tuple[bool, int]:
    """마지막 수단: data 없이, 칩을 뒤에서부터 빼 가며 그래프를 붙인다 -> (붙였는가, wire_len). attach 와 _attach_week 공용.
    The last resort shared by attach and _attach_week: without `data`, dropping chips from the end."""
    slim = {k: v for k, v in out.items() if k != "data"}
    fitted, wire = open_with_chart(slim, chart, cap, line=line, next_chip=next_chip, spare_chips=False)
    if fitted:
        out.clear()
        out.update(slim)
    return fitted, wire


def leave_chip(picked, entries: List[Dict[str, Any]], out: Dict[str, Any], chip: str = "") -> None:
    """그래프를 안 붙인 답에 "변화 시점 그래프 보여줘" 칩과 기억만 남긴다(의심 층이 조용할 때, QA F3).
    Leave only the chart chip and the memory on an answer that attached no chart (quiet suspected layer, QA F3)."""
    if not entries:
        return
    out["next"] = [chip or f"{picked['name']} 변화 시점 그래프 보여줘"] + list(out.get("next") or [])
    remember(picked, entries, 0)


async def chart_only(svc, picked, entries: List[Dict[str, Any]], head: str, cap: int) -> Dict[str, Any]:
    """"<대상> 변화 시점 그래프 보여줘": 머리 한 줄 + 그래프만. / Head line + the chart only."""
    used = {"op_id": "post_suite_api_api_resources_stats_query", "resource": picked["name"], "chart": "xychart"}
    tail = [f"{picked['name']} 느려진 원인 분석", f"{picked['name']} 알림 보여줘"]
    if not entries:
        return {"status": "ok", "ok": True, "reply": head + " 그릴 변화점이 없습니다(no change point to draw).",
                "note": "Print `reply` as is.", "used": used, "next": tail}
    if entries[0].get("lines"):
        head += " 변화(change): " + "; ".join(entries[0]["lines"]) + "."     # the numbers, so none are read off the chart (QA F1)
    chart = await draw(svc, picked, entries[0]["t"], entries[0]["group"])
    if not chart:
        return {"status": "ok", "ok": True,
                "reply": head + f" {kst(entries[0]['t'])} 앞뒤 2시간의 15분 점을 읽지 못해 그래프를 그리지 못했습니다(no points).",
                "note": "Print `reply` as is.", "used": used, "next": tail}
    line, next_chip = more_line(entries, 1)
    body, _, reading = chart.partition(READING_MARK)
    remember(picked, entries, 1)
    out = {"status": "ok", "ok": True, "reply": "",
           "note": CHART_NOTE + " The next chart is a NEW tool call.",
           "used": used, "next": ([next_chip] if next_chip else []) + tail}
    from .tools import wire_len
    # 그림·용어 조합마다 칩을 뒤에서부터 빼 본다(첫 칩은 남긴다). init 줄을 줄이지 않게 되면서(#578, chartfit.lean_init)
    # 상한 1,500 에서 지표 뜻이 들어갈 자리가 없어졌다 -- 운영자가 달라고 한 것은 용어이고(QA F12) 칩은 그다음이다.
    # For each chart/glossary pair, chips go from the end (never the first): with the init line no longer trimmed
    # the terms had no room at the 1500 cap, and the operator asked for the terms before the chips (QA F12).
    chips = list(out["next"])
    for pic, tail_note in _trials(body, reading):
        out["reply"] = head + "\n\n" + pic + ("\n\n" + line if line else "") + tail_note
        for n in range(len(chips), 0, -1):
            out["next"] = chips[:n]
            if wire_len(out) <= cap:
                return out
    out["next"] = chips
    out["reply"] = head + " 그래프가 응답 상한을 넘어 생략(chart over the cap)."
    return out


async def next_point(svc, request: str, budget: Optional[int]) -> Dict[str, Any]:
    """"다음 변화점 보여줘" -- 맡겨 둔 다음 묶음을 그린다. / Draw the next pending entry."""
    cap = budget or svc.config.max_response_chars
    with _LOCK:
        if not _PENDING or time.time() - _PENDING["at"] > TTL:
            _PENDING.clear()
            return {"status": "ok", "ok": True,
                    "reply": "이어서 그릴 변화 시점이 없습니다(이전 탐색이 끝났거나 15분이 지남). 다시 물어봐 주세요.",
                    "note": "Print `reply` as is."}
        picked, entries, i = _PENDING["picked"], _PENDING["entries"], _PENDING["shown"]
    if i >= len(entries):
        return {"status": "ok", "ok": True,
                "reply": (f"{picked['name']} 의 변화 시점 그래프는 {len(entries)}개뿐이고 모두 보여 드렸습니다"
                          "(no more change points). 다른 기간은 \"지난 3개월에서 느려진 시점 찾아줘\" 로."),
                "note": "Print `reply` as is.",
                "next": [f"{picked['name']} 지난 3개월에서 느려진 시점 찾아줘", f"{picked['name']} 느려진 원인 분석"]}
    entry = entries[i]
    chart = await draw(svc, picked, entry["t"], entry["group"])
    head = (f"{picked['name']} 변화 시점 {i + 1}/{len(entries)}: {kst(entry['t'])} KST "
            f"({entry['group'][0][1].split('(')[0].strip()} 계열).")
    if entry.get("lines"):
        head += " 변화(change): " + "; ".join(entry["lines"]) + "."
    text = head + ("\n\n" + chart if chart else " 15분 점을 읽지 못해 그래프를 그리지 못했습니다(no points).")
    remember(picked, entries, i + 1)
    line, next_chip = more_line(entries, i + 1)
    nxt = [next_chip] if next_chip else []
    if line:
        text += "\n\n" + line
    out = {"status": "ok", "ok": True, "reply": text,
           "note": "Print `reply` as is, the mermaid block unchanged. The next chart is a NEW tool call.",
           "used": {"op_id": "post_suite_api_api_resources_stats_query", "resource": picked["name"], "chart": "xychart"},
           "next": nxt + [f"{picked['name']} 느려진 원인 분석"]}
    from .tools import wire_len
    if wire_len(out) > cap:
        out["reply"] = head + " 그래프가 응답 상한을 넘어 생략(chart over the cap)."
    return out
