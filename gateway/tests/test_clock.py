"""What `_clock.still` allows between two answers a moment apart, and what it does not."""
import datetime
import unittest
from unittest import mock

import _clock
from _clock import chips, kinds, still

NOON = datetime.datetime(2026, 12, 26, 14, 0, tzinfo=_clock.KST)


class TestStill(unittest.TestCase):
    def equal(self, a, b, at=NOON):
        class At(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return at
        with mock.patch.object(_clock.datetime, "datetime", At):
            self.assertEqual(still(a) == still(b), still(b) == still(a))
            return still(a) == still(b)

    def test_a_minute_between_them_is_allowed(self):
        for a, b in (("12-25 05:26 ~ 12-26 05:26 로그", "12-25 05:27 ~ 12-26 05:27 로그"), ("12-25 05 59 ~ 12-26 05 59", "12-25 06 00 ~ 12-26 06 00"), ("12-26 05:26 ~ 05:40", "12-26 05:27 ~ 05:41"),
                     ("12-19(토) 07:36 ~ 12-26(토) 07:36 KST", "12-19(토) 07:37 ~ 12-26(토) 07:37 KST"), ("12-26 05:26:59 KST", "12-26 05:27:00 KST"), ("줄 ~ 16:47", "줄 ~ 16:48"),
                     ("직전 59분", "직전 60분"), ("\\n12-26 05:26 줄", "\\n12-26 05:27 줄"), ("2026-12-26T05:26:59", "2026-12-26T05:27:00")):
            self.assertTrue(self.equal(a, b), (a, b))

    def test_an_hour_a_day_or_a_year_that_turned_between_them_too(self):
        # The minutes of a day the mask over each text by itself got wrong (#1231 QA).
        for a, b in (("12-26 23:59 ~ 12-27 00:59 KST (지난 1시간)", "12-27 00:01 ~ 12-27 01:01 KST (지난 1시간)"), 
                     ("12-26 23:49 ~ 12-27 23:49", "12-26 23:50 ~ 12-27 23:50"), ("12-26 00:09 ~ 12-27 00:09", "12-26 00:10 ~ 12-27 00:10"),
                     ("12-25(금) 23:59 ~ 12-26(토) 23:59", "12-26(토) 00:00 ~ 12-27(일) 00:00"), ("12-30 23:59 ~ 12-31 23:59", "12-31 00:00 ~ 01-01 00:00"),
                     ("2026-12-31 23:59 KST", "2027-01-01 00:00 KST"), ("최근 7일(2026-12-19 23:59부터)", "최근 7일(2026-12-20부터)"), ("~ 23:59", "~ 00:00"), ("02-28 23:59 ~", "03-01 00:00 ~")):
            self.assertTrue(self.equal(a, b), (a, b))

    def test_a_window_from_a_moment_that_stands_grows_up_to_now_only(self):
        for a, b, at in (("10-14 14:20 ~ 12-26 13:59", "10-14 14:20 ~ 12-26 14:00", NOON), ("2026-12-26 00:00 ~ 2026-12-26 13:59 KST", "2026-12-26 00:00 ~ 2026-12-26 14:00 KST", NOON),
                         ("12-26 00:00 ~ 13:59", "12-26 00:00 ~ 14:00", NOON), ("10-15 08:00 ~ 12-26 07:59", "10-15 08:00 ~ 12-26 08:01", NOON.replace(hour=8, minute=1)),
                         ("10-15 08:00 ~ 12-25 23:59", "10-15 08:00 ~ 12-26 00:00", NOON.replace(hour=0, minute=0)),
                         ("10-15 08:00 ~ 12-31 23:59", "10-15 08:00 ~ 01-01 00:00", datetime.datetime(2027, 1, 1, 0, 0, tzinfo=_clock.KST))):
            self.assertTrue(self.equal(a, b, at), (a, b))
            self.assertFalse(self.equal(a, b, at + datetime.timedelta(hours=2)), (a, b))       # an end that is not now
            self.assertFalse(self.equal(a, b, at - datetime.timedelta(minutes=5)), (a, b))     # nor one to come

    def test_two_periods_a_few_minutes_different_are_two(self):
        # #1233 QA: within the twenty minutes, and main's masks had told them apart.
        for a, b in (("12-26 08:29 ~ 09:29", "12-26 08:44 ~ 09:29"), ("12-25 09:00 ~ 18:00", "12-25 09:10 ~ 18:00"), ("12-25 00:00 ~ 12-26 00:00", "12-25 00:00 ~ 12-26 00:15"),
                     ("12-25 06:00 ~ 12-26 06:10", "12-25 06:00 ~ 06:10"), ("12-25 22:00 ~ 12-26 06:00", "12-25 22:00 ~ 06:00"), ("12-26 08:59 ~ 09:29", "12-26 09:19 ~ 09:29"),
                     ("12-26 08:29 ~ 09:29", "12-26 08:31 ~ 09:34"), ("12-26 13:00 ~ 14:00", "12-26 13:00 ~ 13:50"), ("12-26 08:30 ~ 09:20", "12-26 08:30 ~ 09:30"), ("12-25(금) 05:26", "12-25(목) 05:26"), ("12-25(금) 23:59", "12-26(금) 00:00"), ("12-25(금)", "12-25")):
            for at in (NOON, NOON.replace(hour=9, minute=30), NOON.replace(hour=0, minute=10)):
                self.assertFalse(self.equal(a, b, at), (a, b, at))

    def test_what_looks_like_a_time_and_is_none(self):
        for a, b in (("VLAN 10-20", "VLAN 10-21"), ("esx01-02", "esx01-03"), ("8.0-12-25", "8.0-12-26"), ("a-12-25", "a-12-26"), ("10.0.0.1:10:20", "10.0.0.1:10:21"), ("00:50:56:12:34:56", "00:50:56:12:34:57"),
                     ("rack 01-02 03 04", "rack 01-02 03 05")):
            for at in (NOON, NOON.replace(hour=0, minute=10)):
                self.assertFalse(self.equal(a, b, at), (a, b, at))

    def test_milliseconds_of_this_year_and_the_next(self):
        # 2027-01-15 17:00 KST is 1800000000000: a mask of 17… alone would have failed main from then on.
        for ms in (1766700000000, 1799999990000, 1800000010000, 1830000000000):
            self.assertTrue(self.equal(f'"begin": {ms}', f'"begin": {ms + 60_000}'), ms)
            self.assertFalse(self.equal(f'"begin": {ms}', f'"begin": {ms + 3_600_000}'), ms)

    def test_another_day_or_another_length_is_not(self):
        for a, b in (("12-25 05:26 ~ 12-26 05:26", "12-24 05:26 ~ 12-26 05:26"), ("12-25 05:26 ~ 12-26 05:26", "12-25 05:26 ~ 12-26 04:26"), ("12-26 05:26 ~ 06:26", "12-26 05:26 ~ 07:26"),
                     ("12-19(토) 07:36 ~ 12-26(토) 07:36", "12-20(일) 07:36 ~ 12-26(토) 07:36"), ("12-25 00:00 ~ 12-26 00:00", "12-25 00:00 ~ 12-26 05:26"), ("2026-12-26 05:26", "2025-12-26 05:26"),
                     ("12-25 05:26 KST", "12-26 05:26 KST"), ("10-14 14:20 ~ 12-26 05:26", "10-15 14:20 ~ 12-26 05:26"), ("12-25", "12-26"), ("2026-12-25 하루", "2026-12-25 05:26 하루"),
                     ("12-26 05:26", "12-26"), ("05:26", "12-26"), ("esx-12 25 20 VM", "esx-12 25 21 VM"), ("VLAN 10-45", "VLAN 10-46"), ("VM 26대", "VM 27대"), ("~ 16:47 a", "~ 16:47 b")):
            self.assertFalse(self.equal(a, b), (a, b))

    def test_a_date_with_no_hour_may_turn_right_after_midnight_only(self):
        for at, turned in ((NOON.replace(hour=0, minute=1), True), (NOON.replace(hour=0, minute=30), False), (NOON.replace(hour=23, minute=59), False)):
            self.assertEqual(self.equal("오늘(12-25)", "오늘(12-26)", at), turned, at)
            self.assertEqual(self.equal("오늘 2026-12-25(금)", "오늘 2026-12-26(토)", at), turned, at)
            for a, b in (("12-25", "12-27"), ("12-24", "12-25"), ("12-26", "12-27"), ("12-25(금)", "12-26(금)")):
                self.assertFalse(self.equal(f"어제({a})", f"어제({b})", at), (a, b, at))

    def test_it_stands_in_what_the_tests_compare(self):
        a, b, other = ({"reply": f"head\n12-26 {t}", "next": [f"12-26 {t} 차트"]} for t in ("05:26", "05:27", "09:27"))
        self.assertEqual((still(a["reply"]), chips(a)), (still(b["reply"]), chips(b)))
        self.assertEqual({"next": chips(a)}, {"next": chips(b)})
        self.assertNotEqual((still(a["reply"]), chips(a)), (still(a["reply"]), chips(other)))
        self.assertEqual(still(a["reply"]).split("\n")[1:], still(b["reply"]).split("\n")[1:])
        self.assertNotEqual(still(a["reply"]).split("\n")[1:], still(other["reply"]).split("\n")[1:])
        self.assertIsNone(chips({}))
        self.assertEqual(len(kinds([a["reply"], b["reply"], other["reply"]])), 2)


if __name__ == "__main__":
    unittest.main()
