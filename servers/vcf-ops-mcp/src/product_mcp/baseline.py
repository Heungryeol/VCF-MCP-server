""""T 전후로 뭐가 달라졌나" -- 기준선 프로파일 비교와 변화점 탐색 (관리자, 이슈 #98, 2026-10-27).
"What changed around T" -- baseline-profile comparison and change-point search (admin, issue #98).

운영자의 "A VM 이 느려졌어" 는 "어느 지표가 평소와 달라졌나" 로 시작한다. 평균 하나와 비교하면 월요일
09시의 정상 피크가 이상으로 잡히므로, 기준선은 T 이전 14일을 (평일/휴일) × (시) 48칸으로 나눈
프로파일이고, T 이후의 점은 같은 칸의 평균·σ 와 비교한다. 공휴일(한국)은 휴일 칸이다.
Comparing against one mean flags Monday 09:00's normal peak, so the baseline is the 14 days before T
split into (workday/holiday) × hour cells, and each point after T is judged against its own cell.
Korean public holidays count as holidays.

이 모듈은 순수 함수다 -- Operations 를 부르지 않고, 점(시각 ms, 값) 목록만 받는다. 부르는 쪽
(tools.py) 이 stats/query 로 시간 롤업을 가져온다.
Pure functions only: no Operations calls, just (timestamp ms, value) points; tools.py fetches the
hourly roll-up through stats/query.
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import os
import re
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .timeofday import KST

Point = Tuple[int, float]
Cell = Tuple[str, int]          # ("평일" | "휴일", hour 0-23)

WORKDAY, HOLIDAY = "평일", "휴일"
# 판정 문턱: 같은 칸 평균 + 2σ 를 넘는 점이 T 이후의 80% 이상이면 "달라짐". 한 번 튄 것(백업 피크)은
# 여기서 떨어진다. 배수는 평균끼리.
# Threshold: a metric "changed" when 80%+ of the points after T exceed cell mean + 2σ. A single spike
# (a backup peak) fails this. The ratio compares means.
SIGMA = 2.0
PERSIST = 0.8
MIN_CELL_SAMPLES = 3            # 칸에 표본이 이보다 적으면 "표본 부족" / fewer -> "insufficient"
# σ 바닥: 평평한 기준선(σ=0)에서는 어떤 차이도 평균+2σ 를 넘어 "40.00 % → 40.05 % (같음)" 이 달라짐이 되었다(#389).
# 칸 σ 가 평균의 REL_FLOOR 나 호출자가 준 단위별 바닥(%·ms 1 등)보다 작으면 그 값을 σ 로 쓴다.
# Sigma floor: on a flat baseline any difference beat mean+2σ, so "40.00 → 40.05 (same)" was flagged (#389). A cell
# sd below REL_FLOOR of the mean, or below the caller's per-unit floor, is raised to that value.
REL_FLOOR = 0.05
MIN_AFTER_POINTS = 3            # T 이후 점이 이보다 적으면 "점 N개 기준" 이라고 적는다 / fewer -> said in the verdict
BASELINE_DAYS = 14
# 변화점 탐색: 앞 구간 7일 이상, 뒤 구간 1일 이상, 후보는 하루씩.
# Change-point search: before >= 7 days, after >= 1 day, candidates one day apart.
CP_MIN_BEFORE_H = 7 * 24
CP_MIN_AFTER_H = 24
CP_STEP_H = 24

_HOLIDAY_FILE = os.path.join(os.path.dirname(__file__), "holidays_kr.json")


def holidays_kr(years: Iterable[int]) -> set:
    """그 해들의 한국 공휴일 날짜(date) 집합. `holidays` 패키지(음력·대체공휴일 포함)가 있으면 그것,
    없으면 저장소의 정적 표, 둘 다에 `API_HOLIDAYS=YYYY-MM-DD,…` 를 더한다.
    Korean public holidays for those years: the `holidays` package when installed (lunar and substitute
    days included), else the static table shipped here; `API_HOLIDAYS` adds company or ad-hoc days."""
    out: set = set()
    years = sorted(set(int(y) for y in years))
    try:
        import holidays as _hol                               # type: ignore
        out.update(_dt.date(d.year, d.month, d.day) for d in _hol.KR(years=years))
    except Exception:                                          # noqa: BLE001 -- package absent or old
        try:
            with open(_HOLIDAY_FILE, encoding="utf-8") as f:
                table = json.load(f)
            for y in years:
                for s in table.get(str(y), []):
                    out.add(_dt.date.fromisoformat(s))
        except (OSError, ValueError):
            pass
    for s in re.split(r"[,\s]+", os.environ.get("API_HOLIDAYS", "").strip()):
        if s:
            try:
                out.add(_dt.date.fromisoformat(s))
            except ValueError:
                pass
    return out


def day_kind(ms: int, holidays: set) -> str:
    """그 시각(KST)이 평일인지 휴일(토·일·공휴일)인지. / Workday or holiday (Sat, Sun, public) in KST."""
    d = _dt.datetime.fromtimestamp(ms / 1000.0, KST)
    return HOLIDAY if d.weekday() >= 5 or d.date() in holidays else WORKDAY


def cell_of(ms: int, holidays: set) -> Cell:
    d = _dt.datetime.fromtimestamp(ms / 1000.0, KST)
    return (day_kind(ms, holidays), d.hour)


def profile(points: Sequence[Point], holidays: set) -> Dict[Cell, Tuple[float, float, int]]:
    """칸마다 (평균, σ, 표본 수). / Per cell: (mean, sd, n)."""
    cells: Dict[Cell, List[float]] = {}
    for t, x in points:
        cells.setdefault(cell_of(t, holidays), []).append(float(x))
    out = {}
    for cell, xs in cells.items():
        n = len(xs)
        mean = sum(xs) / n
        sd = math.sqrt(sum((x - mean) ** 2 for x in xs) / n) if n > 1 else 0.0
        out[cell] = (mean, sd, n)
    return out


def sigma_floor(sd: float, mean: float, floor: float = 0.0) -> float:
    """비교에 쓰는 σ: 칸 σ, 평균의 REL_FLOOR, 단위별 바닥 중 큰 것(#389). / The sd used: max of cell sd, REL_FLOOR·|mean|, floor."""
    return max(float(sd), REL_FLOOR * abs(float(mean)), float(floor), 1e-9)


def compare(after: Sequence[Point], prof: Dict[Cell, Tuple[float, float, int]],
            holidays: set, floor: float = 0.0) -> Optional[Dict[str, object]]:
    """T 이후의 점을 같은 칸과 비교한다. / Judge the points after T against their own cells.

    Returns None when there is nothing to compare (no points after T, or every point falls in a cell
    without enough samples). Otherwise:
      base: 같은 칸 평균의 평균(점마다 자기 칸) / mean of the matching cell means
      base_sd: 그 칸 σ 의 평균 / mean of the matching cell sds
      now: T 이후 평균 / mean after T
      ratio: now / base (base 가 0 이면 None) / None when base is 0
      over: 칸 평균 + SIGMA·σ 를 넘은 점의 비율 / share of points above cell mean + SIGMA·sd
      changed: over >= PERSIST
      thin: 표본 부족 칸에 떨어진 점 수 / points that landed in thin cells (excluded)
      when: 달라진 점이 어느 시간대에 몰렸는지 / where the changed points sit: 업무 시간만·야간만·휴일만·항상
      few: 판정에 쓴 점이 MIN_AFTER_POINTS 보다 적음(#389) / fewer points than MIN_AFTER_POINTS went into the verdict
    floor: 단위별 σ 바닥(sigma_floor) / the per-unit sd floor
    """
    judged: List[Tuple[int, float, float, float]] = []       # (t, x, mean, sd)
    thin = 0
    for t, x in after:
        cell = cell_of(t, holidays)
        got = prof.get(cell)
        if not got or got[2] < MIN_CELL_SAMPLES:
            thin += 1
            continue
        judged.append((t, float(x), got[0], got[1]))
    if not judged:
        return None
    n = len(judged)
    base = sum(m for _, _, m, _ in judged) / n
    base_sd = sum(s for _, _, _, s in judged) / n
    now = sum(x for _, x, _, _ in judged) / n
    over_pts = [t for t, x, m, s in judged if x > m + SIGMA * sigma_floor(s, m, floor)]
    over = len(over_pts) / n
    changed = over >= PERSIST
    return {"base": base, "base_sd": base_sd, "now": now,
            "ratio": (now / base) if base else None,
            "over": over, "changed": changed, "n": n, "thin": thin, "few": n < MIN_AFTER_POINTS,
            "when": _when(over_pts, [t for t, *_ in judged], holidays) if over_pts else ""}


def _when(over: Sequence[int], all_pts: Sequence[int], holidays: set) -> str:
    """달라진 점이 업무 시간(평일 09~18)·야간(22~06)·휴일에 몰렸는지, 아니면 항상인지.
    Whether the changed points cluster in work hours (weekday 09-18), at night (22-06), on holidays, or always."""
    def kind(t: int) -> str:
        d = _dt.datetime.fromtimestamp(t / 1000.0, KST)
        if day_kind(t, holidays) == HOLIDAY:
            return "휴일"
        if 9 <= d.hour < 18:
            return "업무 시간"
        if d.hour >= 22 or d.hour < 6:
            return "야간"
        return "그 외"
    over_kinds = {k: 0 for k in ("업무 시간", "야간", "휴일", "그 외")}
    for t in over:
        over_kinds[kind(t)] += 1
    all_kinds = {k: 0 for k in over_kinds}
    for t in all_pts:
        all_kinds[kind(t)] += 1
    share = len(over) / max(1, len(all_pts))
    if share >= PERSIST:
        return "항상"
    best = max(over_kinds, key=lambda k: over_kinds[k])
    if over_kinds[best] >= 0.8 * len(over) and all_kinds[best]:
        return f"{best}만"
    return "고르지 않음"


def split_at(points: Sequence[Point], t_ms: int) -> Tuple[List[Point], List[Point]]:
    before = [(t, x) for t, x in points if t < t_ms]
    after = [(t, x) for t, x in points if t >= t_ms]
    return before, after


def baseline_window(t_ms: int, days: int = BASELINE_DAYS) -> Tuple[int, int]:
    return (t_ms - days * 86400000, t_ms)


def residuals(points: Sequence[Point], prof: Dict[Cell, Tuple[float, float, int]],
              holidays: set) -> List[Point]:
    """점 − 그 칸 평균. 요일·시간 주기를 뺀 뒤 변화점을 찾는다(칸이 없으면 점 그대로).
    Point minus its cell mean, so the change-point search does not see the weekly cycle."""
    out = []
    for t, x in points:
        got = prof.get(cell_of(t, holidays))
        out.append((t, float(x) - (got[0] if got and got[2] >= MIN_CELL_SAMPLES else 0.0)))
    return out


def change_point(points: Sequence[Point], window: Optional[Tuple[int, int]] = None,
                 step_h: int = CP_STEP_H, floor: float = 0.0) -> Optional[Dict[str, object]]:
    """이진 분할로 변화점 하나: 앞 구간 평균·σ 대비 뒤 구간 평균이 가장 크게 오른 t. 지속성 검사(뒤 구간
    점의 PERSIST 이상이 앞 평균 + SIGMA·σ 초과)를 통과해야 한다.
    One change point by binary segmentation: the t where the mean after rises most against the mean and
    sd before; it must pass the persistence test (PERSIST of the points after above mean + SIGMA·sd).

    Returns {"t", "score", "before", "after", "over"} or None (too short, or nothing persistent).
    Points must be in time order; the step between candidates is CP_STEP_H.
    window=(lo, hi), step_h: candidates only in [lo, hi] at that step -- the second, finer pass that
    puts T within an hour of the day the first pass found (the T±2h chart missed the step otherwise,
    159, 2026-10-30).
    """
    pts = sorted((int(t), float(x)) for t, x in points)
    if len(pts) < 3:
        return None
    t0, t1 = pts[0][0], pts[-1][0]
    best = None
    t = t0 + CP_MIN_BEFORE_H * 3600000
    stop = t1 - CP_MIN_AFTER_H * 3600000
    if window:
        t, stop = max(t, int(window[0])), min(stop, int(window[1]))
    while t <= stop:
        before = [x for s, x in pts if s < t]
        after = [x for s, x in pts if s >= t]
        if len(before) >= 2 and after:
            m0 = sum(before) / len(before)
            sd0 = math.sqrt(sum((x - m0) ** 2 for x in before) / len(before))
            m1 = sum(after) / len(after)
            # 점은 잔차(칸 평균을 뺀 값)라 m0 는 0 근처다 -- 평균의 1% 는 바닥 구실을 못 했고, σ=0 이면 0.002 의 차이도
            # 변화점이 되었다("10.00 % → 10.00 %, 100% 가 넘음", #389). 지속성 검사(over)도 같은 바닥을 써야 한다.
            # Points are residuals, so m0 sits near 0: 1% of the mean was no floor, and with sd 0 a 0.002 rise became a
            # change point (#389). The persistence test must use the same floor as the score.
            sd_floor = sigma_floor(sd0, m0, floor)
            score = (m1 - m0) / sd_floor
            over = sum(1 for x in after if x > m0 + SIGMA * sd_floor) / len(after)
            if over >= PERSIST and (best is None or score > best["score"]):
                best = {"t": t, "score": score, "before": m0, "after": m1, "over": over}
        t += step_h * 3600000
    return best


def refine_change_point(points: Sequence[Point], cp: Dict[str, object], hours: int = 1,
                        floor: float = 0.0) -> Dict[str, object]:
    """The day-step change point moved to the hour, searched a day either side at `hours` steps; the
    coarse one when the fine pass finds nothing. / The coarse T refined to the hour (else kept)."""
    t = int(cp["t"])
    fine = change_point(points, window=(t - CP_STEP_H * 3600000, t + CP_STEP_H * 3600000), step_h=hours, floor=floor)
    return fine or cp


def onset_in(request: str) -> Optional[str]:
    """문장에 "…부터/이후로/이후" 꼴의 시점 표현이 있는지(있으면 그 조각, 파싱은 _parse_time_range 몫).
    Whether the sentence names an onset ("…부터", "…이후로"); the fragment, parsing is _parse_time_range's."""
    m = re.search(r"([0-9가-힣:\s\-/.]{1,24}?)\s*(부터|이후로|이후|이래로|이래|부로)(?![가-힣])", request or "")
    return m.group(0).strip() if m else None


def knows_not_when(request: str) -> bool:
    """"언제부터인지 모르겠어" / does not know when."""
    packed = re.sub(r"[^0-9a-z가-힣]+", "", (request or "").lower())
    return any(w in packed for w in ("모르겠", "모름", "몰라", "언제인지", "언제부터인지", "시점을모"))


def fmt_ratio(ratio: Optional[float]) -> str:
    if ratio is None:
        return "-"
    if ratio >= 10:
        return f"{ratio:.0f}배"
    if ratio >= 1.05:
        return f"{ratio:.1f}배"
    if ratio <= 0.95:
        return f"{ratio:.2f}배(감소)"
    return "같음"
