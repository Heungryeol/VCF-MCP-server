"""A day written "12/25" (12-28 sweep): "12/25 esx08 에러 로그" was the last 24 hours, where "12월 25일 …" is that day.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_slash_day_1228
"""
import datetime as dt
import unittest

from logs_mcp import timewin

NOW = int(dt.datetime(2026, 12, 28, 10, 30, tzinfo=timewin.KST).timestamp() * 1000)


class TestASlashDay(unittest.TestCase):
    def test_it_is_that_day(self):
        for said, plain in (("12/25 esx08 에러 로그", "12월 25일 esx08 에러 로그"), ("esx08 12/25 에러 로그 보여줘", "esx08 12월 25일 에러 로그 보여줘"),
                            ("12/25 로그인 실패 로그", "12월 25일 로그인 실패 로그"), ("12/25 14시 에러 로그", "12월 25일 14시 에러 로그"),
                            ("12/25 14시~16시 에러 로그", "12월 25일 14시~16시 에러 로그"), ("9/21 에러 로그", "9월 21일 에러 로그"), ("11/3 에러 로그", "11월 3일 에러 로그")):
            self.assertEqual(timewin.parse_window(said, NOW), timewin.parse_window(plain, NOW), said)
        self.assertEqual(timewin.parse_window("12/25 에러 로그", NOW)[2], "그날 하루")

    def test_a_port_or_another_time_is_left(self):
        for q in ("포트 12/25 에러 로그", "Ethernet 12/25 다운 로그", "1/12 에러 로그", "12/25 지난 1시간 에러 로그", "12/20~12/22 에러 로그", "12/25/2026 에러 로그", "13/25 에러 로그",
                  "12/25 점검한 esx08 에러 로그", "어제 12/25 에러 로그", "/var/log/12/25 에러 로그", "12/25 이후 에러 로그", "10.0.0.0/24 에러 로그", "스위치 12/25 에러 로그"):
            self.assertEqual(timewin._slash_day(q, NOW), q)


if __name__ == "__main__":
    unittest.main()
