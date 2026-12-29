"""A range of hours with "시" at one end only (2026-12-25).

"어제 9시~18 에러 로그" was an hour around 09:00, "9시부터 18까지" ran up to now, "월요일 오후 2~4시" was 03:00~05:00, "9-18시" the 18th of September,
and the "18 시" of "VLAN 9~18 시작" an hour of the day.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_short_hours_1225
"""
import unittest

import test_hours_of_a_day_1225 as H
from logs_mcp import timewin

NOW = "2026-12-24T14:20"          # a Thursday
NINE = ("9~18시", "9-18시", "9–18시", "09~18시", "9 ~ 18시", "9~18시까지", "9시~18", "9시-18", "9시∼18시", "9시–18시", "9시부터 18까지", "9시부터 18시까지", "오전 9~18시")


def head(question):
    return H.ask(question, H.at(NOW)).split("\n")[0]


class TestOneSiOfTwo(unittest.TestCase):
    def test_a_day_and_its_hours(self):
        for day, date in (("어제", "12-23"), ("12월 21일", "12-21"), ("월요일", "12-21")):
            for hours in NINE:
                self.assertIn(f"{date} 09:00 ~ {date} 18:00 KST (", head(f"{day} {hours} 에러 로그"), (day, hours))

    def test_over_midnight_a_part_of_the_day_and_no_day(self):
        for said, window in (("어제 22~06시", "12-23 22:00 ~ 12-24 06:00"), ("월요일 22시~06", "12-21 22:00 ~ 12-22 06:00"), ("월요일 오후 2~4시", "12-21 14:00 ~ 12-21 16:00"),
                             ("9-18시", "12-24 09:00 ~ 12-24 14:20"), ("9시~18", "12-24 09:00 ~ 12-24 14:20")):
            self.assertIn(f"{window} KST (", head(f"{said} 에러 로그"), said)

    def test_of_many_days_nothing_is_read(self):
        for hours in ("9~18시", "9시~18", "9시부터 18까지", "오전 9~18시"):
            self.assertIn("지원하지 않음(hours of each day)", H.ask(f"지난 7일 {hours} 에러 로그", H.at(NOW), read=False), hours)

    def test_what_is_no_hour_is_left_alone(self):
        for q in ("어제 esx9~18 로그", "어제 VLAN 9~18 로그", "어제 9~18 로그", "어제 CPU 10~20% 로그", "12/9~18 로그", "12/9-18시 로그", "12월 9~18일 로그", "2026-12-09~18 로그", "09-18 로그",
                  "2026-09-18시 로그", "어제 8.0~9.0 버전 로그", "어제 2-3시간 로그", "vmnic0-3 어제 로그", "어제 9시~18개 로그", "어제 9시~18 줄 로그", "어제 9시~18일 로그", "어제 9시부터 5 로그",
                  "어제 10.0.0.9-18 로그", "어제 9-18 시스템 로그", "어제 9시~10:30 로그", "어제 9시~18:30 로그"):
            self.assertEqual(timewin._both_ends(q), q)
        for q in ("어제 VLAN 9~18 시작 로그", "어제 포트 18 시작 로그"):
            self.assertIn("12-23 00:00 ~ 12-24 00:00 KST (어제 하루)", head(q), q)


if __name__ == "__main__":
    unittest.main()
