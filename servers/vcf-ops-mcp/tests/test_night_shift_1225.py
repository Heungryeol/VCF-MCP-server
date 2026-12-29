"""밤 근무의 시각과 "지금까지"(#1221 리뷰 R4·G6, 2026-12-25). 세 제품이 같은 창을 읽는지는 gateway/tests/test_period_agree 가 본다.

The hours of a night shift and an hour up to now, by the answers of ops_query; that Logs reads the same window is held by gateway/tests/test_period_agree."""
import unittest

import test_hours_of_a_day_1225 as H
import test_week_calendar_1222 as W

NOW = "2026-12-24T14:20"


class TestANightShift(unittest.TestCase):
    def test_the_end_is_the_next_morning(self):
        for said, begin, end in (("18시부터 9시까지", "23T18:00", "24T09:00"), ("어제 18시부터 9시까지", "23T18:00", "24T09:00"), ("어제 17시~9시", "23T17:00", "24T09:00"), ("어젯밤 18시부터 9시까지", "23T18:00", "24T09:00"),
                                 ("어제 9시부터 6시까지", "23T09:00", "23T18:00"), ("9시부터 지금까지", "24T09:00", "24T14:20"), ("15시부터 지금까지", "23T15:00", "24T14:20")):
            lab = H.ask(f"{said} esx08 CPU 사용률 추이", NOW)[2]
            self.assertEqual((min(a for a, _ in lab.windows), max(b for _, b in lab.windows)), (W.at("2026-12-" + begin), W.at("2026-12-" + end)), said)
            self.assertIn(f"{begin[:2]} {begin[3:]}", H.ask(f"{said} 알림", NOW)[1].split("\n")[0], said)

    def test_a_clock_with_no_hour_the_night_can_have(self):
        self.assertIn("어젯밤 17시~9시"[4:], H.ask("어젯밤 17시~9시 알림", NOW)[1])          # asked back, no error


if __name__ == "__main__":
    unittest.main()
