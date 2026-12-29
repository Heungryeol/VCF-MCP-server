"""A stretch of days with its hours ("월요일 9시부터 수요일 18시까지") was read as 9 to 18 of today, with no word of it (review of #1190).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_days_with_hours_1224
"""
import asyncio
import datetime as dt
import unittest
from unittest import mock

import test_logs as T
from logs_mcp import service as logs_service
from logs_mcp import timewin


def at(text):
    return int(dt.datetime.fromisoformat(text).replace(tzinfo=timewin.KST).timestamp() * 1000)


NOW = at("2026-12-24T13:00")                                       # a Thursday


class TestDaysWithTheirHours(unittest.TestCase):

    def test_from_the_hour_to_the_hour(self):
        for said, a, b in (("월요일 9시부터 수요일 18시까지", "21T09:00", "23T18:00"), ("이번 주 월요일 9시부터 수요일 18시까지", "21T09:00", "23T18:00"),
                           ("지난주 월요일 9시부터 수요일 18시까지", "14T09:00", "16T18:00"), ("지난주 금요일 18시부터 월요일 9시까지", "18T18:00", "21T09:00"),
                           ("어제 22시부터 오늘 6시까지", "23T22:00", "24T06:00"), ("12/20 9시~12/22 18시", "20T09:00", "22T18:00"),
                           ("12월 20일 9시부터 12월 22일 18시까지", "20T09:00", "22T18:00"), ("2026-12-20 09:00 ~ 2026-12-22 18:00", "20T09:00", "22T18:00"),
                           ("월요일 9:30부터 수요일 18:30까지", "21T09:30", "23T18:30"), ("지난주 금요일 18시부터", "18T18:00", "24T13:00"),
                           ("월요일 9시부터 18시까지", "21T09:00", "21T18:00"), ("어제 9시~18시", "23T09:00", "23T18:00"), ("어제 낮 2시부터 4시까지", "23T14:00", "23T16:00"), ("12/20 9시부터 18시까지", "20T09:00", "20T18:00"),
                           ("월요일 22시부터 6시까지", "21T22:00", "22T06:00"), ("12/20~12/22", "20T00:00", "23T00:00"), ("2026/12/20~2026/12/22", "20T00:00", "23T00:00"), ("12/20부터 12/22까지", "20T00:00", "23T00:00"),
                           ("3일 전 9시부터 18시까지", "21T09:00", "21T18:00"), ("어제부터 오늘 9시까지", "23T00:00", "24T09:00"), ("어제 밤 12시부터 오늘 새벽 1시까지", "24T00:00", "24T01:00"),
                           ("포트 1/1~1/12", "23T13:00", "24T13:00"), ("월 9시부터 수 18시까지", "21T09:00", "23T18:00"), ("Monday 9am to Wednesday 6pm", "21T09:00", "23T18:00"),
                           ("월요일부터 수요일까지", "21T00:00", "24T00:00"), ("월요일부터 수요일까지 매일", "21T00:00", "24T00:00")):
            with self.subTest(said):
                self.assertEqual(timewin.parse_window(f"{said} 에러 로그", NOW)[:2], (at("2026-12-" + a), at("2026-12-" + b)))
                self.assertEqual(timewin.unread_stretch(f"{said} 에러 로그", NOW), ("", False))

    def test_the_year_said_and_the_new_year(self):
        for now, said, a, b in (("2026-12-24T13:00", "작년 12월 20일", "2025-12-20T00:00", "2025-12-21T00:00"), ("2026-12-24T13:00", "작년 12월 20일부터 22일까지", "2025-12-20T00:00", "2025-12-23T00:00"),
                                ("2026-12-24T13:00", "작년 12월 20일 9시부터 18시까지", "2025-12-20T09:00", "2025-12-20T18:00"), ("2026-12-24T13:00", "2025년 12월 20일", "2025-12-20T00:00", "2025-12-21T00:00"),
                                ("2027-01-01T00:10", "12월 31일 22시부터 1월 1일 2시까지", "2026-12-31T22:00", "2027-01-01T00:10"), ("2027-01-01T13:00", "작년 12월 31일", "2026-12-31T00:00", "2027-01-01T00:00"),
                                ("2027-01-03T10:00", "작년 12월 30일부터 1월 2일까지", "2026-12-30T00:00", "2027-01-03T00:00"),
                                ("2027-01-03T10:00", "2026년 12월 30일부터 1월 2일까지", "2026-12-30T00:00", "2027-01-03T00:00"), ("2027-01-03T10:00", "12월 30일부터 1월 2일까지", "2026-12-30T00:00", "2027-01-03T00:00"),
                                ("2027-01-03T10:00", "12/30~1/2", "2026-12-30T00:00", "2027-01-03T00:00"), ("2027-01-03T10:00", "작년 12월 30일 9시부터 1월 2일 18시까지", "2026-12-30T09:00", "2027-01-02T18:00"),
                                ("2027-01-03T10:00", "작년 12월 20일부터 22일까지", "2026-12-20T00:00", "2026-12-23T00:00"), ("2027-01-01T10:00", "작년 12월 30일부터 1월 2일까지", "2026-12-30T00:00", "2027-01-01T10:00"),
                                ("2027-01-03T10:00", "2025년 12월 30일부터 1월 2일까지", "2025-12-30T00:00", "2026-01-03T00:00"),
                                ("2026-12-24T13:00", "월요일 9시부터 18시까지 UTC+8", "2026-12-21T10:00", "2026-12-21T19:00"), ("2026-12-24T13:00", "월요일 9시부터 18시까지 (UTC-5)", "2026-12-21T23:00", "2026-12-22T08:00"),
                                ("2026-12-24T13:00", "월요일 9시부터 18시까지 UTC+9", "2026-12-21T09:00", "2026-12-21T18:00"), ("2026-12-24T13:00", "2026-12-21 09:00 UTC-11:00 UTC", "2026-12-21T18:00", "2026-12-21T20:00"),
                                ("2026-12-24T13:00", "월요일 18시부터 9시까지", "2026-12-21T18:00", "2026-12-22T09:00"),          # asked back until 12-25: the end is the next morning's
                                ("2026-12-24T13:00", "그제 9시부터 어제까지", "2026-12-22T09:00", "2026-12-24T00:00"), ("2026-12-24T13:00", "어젯밤 12시부터 새벽 2시까지", "2026-12-24T00:00", "2026-12-24T02:00"),
                                ("2026-12-24T13:00", "어젯밤 10시부터 12시까지", "2026-12-23T22:00", "2026-12-24T00:00"), ("2026-12-24T13:00", "어젯밤 2시~3시", "2026-12-24T02:00", "2026-12-24T03:00"),
                                ("2027-01-01T13:00", "12/30~1/1", "2026-12-30T00:00", "2027-01-01T13:00"), ("2026-12-24T13:00", "월요일 9시부터 18시까지 UTC", "2026-12-21T18:00", "2026-12-22T03:00")):
            with self.subTest(said, now=now):
                start, end, _how = timewin.parse_window(f"{said} 에러 로그", at(now))
                self.assertEqual((start, min(end, at(now))), (at(a), at(b)))

    def test_a_date_no_calendar_holds(self):
        for said in ("9999년 12월 31일 9시부터 24시까지", "9999년 12월 31일부터", "9999년 12월 31일", "9999-12-31"):
            with self.subTest(said):                                       # an OverflowError was the answer
                self.assertTrue(asyncio.run(T.service().query(f"{said} 에러 로그"))["reply"])
        self.assertEqual(timewin.unread_stretch("9999년 12월 31일 9시부터 24시까지 에러 로그", NOW)[1], False)

    def test_an_end_to_come_is_cut_to_now_and_said(self):
        for said, a in (("이번 주 월요일 9시부터 금요일 18시까지", "21T09:00"), ("월요일 9시부터 오늘 18시까지", "21T09:00"), ("어제 9시부터 오늘 18시까지", "23T09:00")):
            with self.subTest(said):
                start, end, how = timewin.parse_window(f"{said} 에러 로그", NOW)
                self.assertEqual((start, end), (at("2026-12-" + a), NOW))
                self.assertIn("끝은 아직 오지 않아 지금까지만 읽음", how)

    def test_what_is_not_read_is_asked_back_and_nothing_is_searched(self):
        for said, each_day in (("금요일 저녁부터 월요일 아침까지", False), ("어제 저녁부터 오늘 아침까지", False), ("월요일 9시부터 금요일 18시까지", False), ("지지난주 월요일 9시부터 수요일 18시까지", False),
                               ("월요일 출근 후 9시부터 수요일 18시까지", False), ("월요일과 수요일 9시부터 18시까지", False), ("20일 9시부터 22일 18시까지", False),
                               ("어제와 오늘 9시부터 18시까지", False), ("월~수 9시~18시", True), ("지난주 매일 9시부터 18시까지", True), ("지난 7일 9시부터 18시까지", True), ("지난주 업무시간 9시~18시", True),
                               ("월요일부터 수요일까지 매일 9시~18시", True), ("월요일부터 수요일까지 9시~18시", True),
                               ("매일 9시~18시 월요일부터 수요일까지", True)):
            self.assertEqual(timewin.unread_stretch(f"{said} 에러 로그", NOW), (said, each_day))
            svc = T.service()
            with self.subTest(said), mock.patch.object(timewin, "now_ms", lambda: NOW), mock.patch.object(logs_service, "now_ms", lambda: NOW), \
                    mock.patch.object(svc, "_lines", side_effect=AssertionError("lines of another period were read")):
                for out in (asyncio.run(svc.query(f"{said} 에러 로그")), asyncio.run(svc.incident(f"{said} esx08 알림 원인", name="esx08")),
                            asyncio.run(svc.correlate(f"{said} esx08 비교", name="esx08"))):
                    self.assertIn(f"로그(Logs) '{said}'", out["reply"])
                    self.assertIn("다시 물어보세요", out["reply"])
                    self.assertEqual(out["used"], {"query": "period not read"})


if __name__ == "__main__":
    unittest.main()
