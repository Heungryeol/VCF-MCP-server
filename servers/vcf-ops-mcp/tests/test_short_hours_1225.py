"""시각 범위의 한쪽 끝에만 "시" 를 붙인 문장(2026-12-25).

"어제 9~18시 esx08 CPU 추이" 는 되물었고, "어제 9시~18" 은 9시부터 지금까지를, "월요일 9시~18" 은 하루 전체를 말없이 답했다.
A range of hours with "시" at one end only: asked back, or answered over another period with no word of it."""
import unittest

import test_hours_of_a_day_1225 as H
import test_week_calendar_1222 as W
from product_mcp import timeofday

NOW = "2026-12-24T14:20"          # a Thursday
NINE = ("9~18시", "9-18시", "9∼18시", "9–18시", "09~18시", "9 ~ 18시", "9~18시까지", "9시~18", "9시-18", "9시∼18시", "9시–18시", "9시 ~ 18", "9시부터 18까지", "9시부터 18시까지", "오전 9~18시")
DAYS = {"어제": "2026-12-23", "12월 21일": "2026-12-21", "2026-12-21": "2026-12-21", "월요일": "2026-12-21", "이틀 전": "2026-12-22"}


def window(question):
    lab = H.ask(question, NOW)[2]
    return (min(a for a, _ in lab.windows), max(b for _, b in lab.windows)) if lab.windows else None


class TestOneSiOfTwo(unittest.TestCase):
    def test_a_day_and_its_hours(self):
        for day, date in DAYS.items():
            for hours in NINE:
                for q in (f"{day} {hours} esx08 CPU 추이", f"esx08 {day} {hours} CPU 추이"):
                    self.assertEqual(window(q), (W.at(f"{date}T09:00"), W.at(f"{date}T18:00")), q)
                self.assertIn(f"{date[5:]} 09:00 ~ {date[5:]} 18:00 KST 알람", H.ask(f"{day} {hours} 알림", NOW)[1], (day, hours))

    def test_over_midnight_and_a_part_of_the_day(self):
        for said, begin, end in (("어제 22~06시", "12-23T22:00", "12-24T06:00"), ("월요일 22시~06", "12-21T22:00", "12-22T06:00"), ("월요일 오후 2~4시", "12-21T14:00", "12-21T16:00"),
                                 ("월요일 새벽 2~4시", "12-21T02:00", "12-21T04:00"), ("오늘 9~18시", "12-24T09:00", "12-24T14:20"), ("9시~18", "12-24T09:00", "12-24T14:20")):
            self.assertEqual(window(f"{said} esx08 CPU 추이"), (W.at(f"2026-{begin}"), W.at(f"2026-{end}")), said)
        self.assertIn("아직 오지 않은", H.ask("오늘 22~06시 esx08 CPU 추이", NOW)[1])

    def test_of_many_days_they_are_of_each(self):
        for hours in ("9~18시", "9시~18", "9시부터 18까지", "오전 9~18시"):
            self.assertIn("매일 09~18시(daily)", H.ask(f"지난 7일 {hours} esx08 CPU 추이", NOW)[1], hours)

    def test_with_no_day_the_answer_quotes_the_question(self):
        self.assertIn("'9~18시' 는 날을 말하지 않아", H.ask("9~18시 알림", NOW)[1])

    def test_what_is_no_hour_is_left_alone(self):
        for q in ("어제 esx9~18 CPU 추이", "어제 VLAN 9~18 알림", "어제 9~18 esx08 CPU 추이", "어제 CPU 10~20% 알림", "12/9~18 알림", "12/9~18시 알림", "12/9~12/18 알림", "12월 9~18일 알림",
                  "2026-12-09~18 알림", "어제 8.0~9.0 버전 알림", "어제 3~4시간 알림", "어제 2-3시간 알림", "esx08~esx11 어제 CPU 추이", "vmnic0-3 어제 알림", "어제 5~10개 알림",
                  "어제 9시~18개 알림", "어제 9시~18% 알림", "어제 9시~18일 알림", "어제 9시~18 개 알림", "어제 9시~180 알림", "어제 9시부터 5 esx08 CPU 추이", "어제 10.0.0.9-18 알림",
                  "어제 포트 9~18 시작 알림", "어제 9~18 시스템 알림", "어제 9~25시 알림", "어제 9시~10:30 알림", "어제 9시~18:30 알림",
                  "어제 9~12시와 13~18시 알림", "어제 9~18시 이후 알림", "어제 9시~18 이후 알림", "어제 9~18시 끝난 뒤 알림"):
            self.assertEqual(timeofday._both_ends(q), q)


if __name__ == "__main__":
    unittest.main()
