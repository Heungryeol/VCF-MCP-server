"""baseline.py -- 기준선 프로파일 비교와 변화점 탐색 (이슈 #98 1단계, 2026-10-27).

순수 함수만 본다. 점은 (ms, 값) 이고 시각은 KST 로 해석한다.
"""
from __future__ import annotations

import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import baseline as B                 # noqa: E402

KST = dt.timezone(dt.timedelta(hours=9))
HOUR = 3600000


def ms(y, m, d, h=0):
    return int(dt.datetime(y, m, d, h, tzinfo=KST).timestamp() * 1000)


def hourly(start_ms: int, hours: int, value):
    """value 는 상수이거나 (t, kst_datetime) -> float 함수."""
    out = []
    for i in range(hours):
        t = start_ms + i * HOUR
        d = dt.datetime.fromtimestamp(t / 1000, KST)
        out.append((t, value(t, d) if callable(value) else float(value)))
    return out


def workday_peak(t, d):
    """평일 09~18시는 60, 그 밖은 10 -- 주간 주기가 있는 정상 부하."""
    if d.weekday() < 5 and 9 <= d.hour < 18:
        return 60.0 + (d.hour % 3)
    return 10.0 + (d.hour % 2)


class TestHolidaysAndCells(unittest.TestCase):
    def test_saturday_sunday_and_a_public_holiday_are_holiday_cells(self):
        hol = B.holidays_kr([2026])
        self.assertIn(dt.date(2026, 10, 9), hol)                     # 한글날
        self.assertEqual(B.day_kind(ms(2026, 10, 9, 14), hol), B.HOLIDAY)
        self.assertEqual(B.day_kind(ms(2026, 10, 10, 14), hol), B.HOLIDAY)   # 토
        self.assertEqual(B.day_kind(ms(2026, 10, 12, 14), hol), B.WORKDAY)   # 월
        self.assertEqual(B.cell_of(ms(2026, 10, 12, 14), hol), (B.WORKDAY, 14))

    def test_api_holidays_env_adds_a_company_day(self):
        old = os.environ.get("API_HOLIDAYS")
        os.environ["API_HOLIDAYS"] = "2026-10-30, 2026-12-24"
        try:
            hol = B.holidays_kr([2026])
            self.assertIn(dt.date(2026, 10, 30), hol)
            self.assertEqual(B.day_kind(ms(2026, 10, 30, 10), hol), B.HOLIDAY)
        finally:
            if old is None:
                os.environ.pop("API_HOLIDAYS", None)
            else:
                os.environ["API_HOLIDAYS"] = old

    def test_without_the_package_the_static_table_answers(self):
        saved = sys.modules.get("holidays")
        sys.modules["holidays"] = None          # import raises -> fallback table
        try:
            hol = B.holidays_kr([2026, 2027])
            self.assertIn(dt.date(2026, 10, 5), hol)       # 개천절 대체 휴일
            self.assertIn(dt.date(2027, 9, 15), hol)       # 추석
        finally:
            if saved is None:
                sys.modules.pop("holidays", None)
            else:
                sys.modules["holidays"] = saved

    def test_the_static_table_matches_the_package_when_both_exist(self):
        try:
            import holidays as pkg
        except ImportError:
            self.skipTest("holidays package not installed")
        import json
        table = json.load(open(B._HOLIDAY_FILE, encoding="utf-8"))
        want = sorted(d.isoformat() for d in pkg.KR(years=[2026]) if d.year == 2026)
        self.assertEqual(table["2026"], want)


class TestProfileCompare(unittest.TestCase):
    T = ms(2026, 10, 26, 15)                                         # 월요일 15시

    def setUp(self):
        self.hol = B.holidays_kr([2026])
        b0, _ = B.baseline_window(self.T)
        self.before = hourly(b0, 14 * 24, workday_peak)
        self.prof = B.profile(self.before, self.hol)

    def test_a_workday_peak_is_normal_in_its_own_cell(self):
        # T 이후 하루가 평소 주기 그대로면 "달라짐" 이 아니다 -- 평균 하나와 비교하면 낮 60 이 이상으로 보인다.
        after = hourly(self.T, 24, workday_peak)
        got = B.compare(after, self.prof, self.hol)
        self.assertFalse(got["changed"])
        self.assertEqual(B.fmt_ratio(got["ratio"]), "같음")

    def test_a_sustained_rise_after_t_is_flagged_with_ratio_and_when(self):
        after = hourly(self.T, 24, lambda t, d: workday_peak(t, d) * 14)
        got = B.compare(after, self.prof, self.hol)
        self.assertTrue(got["changed"])
        self.assertGreater(got["ratio"], 10)
        self.assertEqual(got["when"], "항상")
        self.assertEqual(B.fmt_ratio(got["ratio"]), "14배")

    def test_a_single_spike_is_not_a_change(self):
        after = hourly(self.T, 24, workday_peak)
        after[3] = (after[3][0], 900.0)
        got = B.compare(after, self.prof, self.hol)
        self.assertFalse(got["changed"])

    def test_night_only_rise_says_night(self):
        def night(t, d):
            base = workday_peak(t, d)
            return base * 20 if (d.hour >= 22 or d.hour < 6) else base
        after = hourly(self.T, 48, night)
        got = B.compare(after, self.prof, self.hol)
        self.assertFalse(got["changed"])          # 전체의 80% 는 아니다
        self.assertEqual(got["when"], "야간만")

    def test_thin_cells_are_excluded_and_counted(self):
        prof = B.profile(self.before[:30], self.hol)       # 30시간치만: 대부분 칸이 표본 1~2
        after = hourly(self.T, 24, workday_peak)
        got = B.compare(after, prof, self.hol)
        self.assertTrue(got is None or got["thin"] > 0)

    def test_holiday_points_compare_against_holiday_cells(self):
        # 한글날(10-09 금, 휴일) 14시의 10 은 휴일 칸(평소 10) 기준으로 정상이다.
        t = ms(2026, 10, 9, 14)
        prof = B.profile(hourly(ms(2026, 9, 25), 14 * 24, workday_peak), self.hol)
        got = B.compare([(t, 10.0)], prof, self.hol)
        self.assertIsNotNone(got)
        self.assertFalse(got["changed"])


class TestChangePoint(unittest.TestCase):
    def test_finds_the_day_the_level_rose_and_ignores_the_weekly_cycle(self):
        hol = B.holidays_kr([2026])
        start = ms(2026, 9, 28)                              # 월
        onset = ms(2026, 10, 19, 14)
        pts = hourly(start, 30 * 24, lambda t, d: workday_peak(t, d) * (13 if t >= onset else 1))
        res = B.residuals(pts, B.profile(pts[: 14 * 24], hol), hol)
        got = B.change_point(res)
        self.assertIsNotNone(got)
        self.assertLessEqual(abs(got["t"] - onset), 24 * HOUR)
        self.assertGreater(got["over"], 0.8)

    def test_a_flat_month_has_no_change_point(self):
        hol = B.holidays_kr([2026])
        pts = hourly(ms(2026, 9, 28), 30 * 24, workday_peak)
        res = B.residuals(pts, B.profile(pts[: 14 * 24], hol), hol)
        self.assertIsNone(B.change_point(res))

    def test_too_short_a_series_is_none(self):
        self.assertIsNone(B.change_point(hourly(ms(2026, 10, 1), 3 * 24, 5.0)))


class TestSentenceBits(unittest.TestCase):
    def test_onset_phrases_and_not_knowing(self):
        self.assertTrue(B.onset_in("db-01 어제 15시부터 느려졌어"))
        self.assertTrue(B.onset_in("web-02 가 2시간 전 이후로 응답이 느려"))
        self.assertIsNone(B.onset_in("db-01 느려졌어 원인 분석해줘"))
        self.assertTrue(B.knows_not_when("언제부터인지 모르겠어"))
        self.assertTrue(B.knows_not_when("시점은 몰라"))
        self.assertFalse(B.knows_not_when("어제부터"))

    def test_ratio_wording(self):
        self.assertEqual(B.fmt_ratio(14.2), "14배")
        self.assertEqual(B.fmt_ratio(1.6), "1.6배")
        self.assertEqual(B.fmt_ratio(0.5), "0.50배(감소)")
        self.assertEqual(B.fmt_ratio(1.0), "같음")
        self.assertEqual(B.fmt_ratio(None), "-")


if __name__ == "__main__":
    unittest.main()


class TestSigmaFloor389(unittest.TestCase):
    """#389: 평평한 기준선(σ=0)에서는 0.05 차이도 "달라짐" 이었고 잔차의 변화점 탐색도 0.002 의 계단을 잡았다.
    A flat baseline flagged a 0.05 difference, and the residual change-point search caught a 0.002 step (#389)."""

    def setUp(self):
        self.hol = B.holidays_kr([2026])
        self.T = ms(2026, 10, 19, 14)
        self.prof = B.profile(hourly(ms(2026, 10, 5), 14 * 24, 40.0), self.hol)      # 소수점까지 상수 / constant

    def test_a_tiny_difference_on_a_flat_baseline_is_not_a_change(self):
        got = B.compare(hourly(self.T, 24, 40.05), self.prof, self.hol, floor=1.0)
        self.assertFalse(got["changed"], got)
        self.assertEqual(B.fmt_ratio(got["ratio"]), "같음")

    def test_the_relative_floor_alone_also_holds_without_a_unit_floor(self):
        got = B.compare(hourly(self.T, 24, 40.5), self.prof, self.hol)                # 5% 바닥 = 2.0 → 문턱 44
        self.assertFalse(got["changed"], got)

    def test_a_real_rise_is_still_a_change(self):
        got = B.compare(hourly(self.T, 24, 46.0), self.prof, self.hol, floor=1.0)
        self.assertTrue(got["changed"], got)
        self.assertNotEqual(B.fmt_ratio(got["ratio"]), "같음")

    def test_one_point_after_t_is_marked_few(self):
        got = B.compare(hourly(self.T, 1, 46.0), self.prof, self.hol, floor=1.0)
        self.assertTrue(got["few"], got)
        self.assertFalse(B.compare(hourly(self.T, 3, 46.0), self.prof, self.hol, floor=1.0)["few"])

    def test_a_hair_step_in_a_flat_month_is_no_change_point(self):
        step = ms(2026, 10, 23)
        pts = hourly(ms(2026, 9, 28), 30 * 24, lambda t, d: 10.002 if t >= step else 10.0)
        res = B.residuals(pts, B.profile(pts[: 14 * 24], self.hol), self.hol)
        self.assertIsNone(B.change_point(res, floor=1.0))
        # 눈금 이상의 계단은 그대로 찾는다 / a step above the tick is still found
        pts = hourly(ms(2026, 9, 28), 30 * 24, lambda t, d: 13.0 if t >= step else 10.0)
        res = B.residuals(pts, B.profile(pts[: 14 * 24], self.hol), self.hol)
        self.assertIsNotNone(B.change_point(res, floor=1.0))
