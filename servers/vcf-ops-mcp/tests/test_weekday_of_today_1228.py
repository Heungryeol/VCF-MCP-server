"""묻는 날이 바로 그 요일일 때의 "월요일 9시부터 18시까지 esx08 CPU 어땠어?"(159 12-28 월요일 15:50, #1195)와 "월요일 오전".
요일을 빼도 오늘의 그 시각이라 "월요일" 을 못 읽은 말로 보고 답하는 길을 못 찾았고, "월요일 오전" 은 온 하루로 답하면서 말하지 않았다.
A weekday asked about on that very weekday, and the morning of a weekday (#1195)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_hours_of_a_day_1225 as H  # noqa: E402
import test_week_calendar_1222 as W  # noqa: E402

MONDAY, THURSDAY = "2026-12-28T15:50", "2026-12-24T14:20"


def at(text):
    return W.at(f"2026-12-{text}")


class TestAWeekdayThatIsToday(unittest.TestCase):
    def reads(self, q, begin, end, now, **more):
        _out, said, lab = H.ask(q, now, **more)
        self.assertIn((at(begin), at(end)), lab.windows + lab.alert_ranges, (q, now, said[:160]))
        return said

    def test_a_bare_cpu_up_to_now_and_said_so(self):
        for q, more in (("월요일 9시부터 18시까지 esx08 CPU 어땠어?", {}), ("esx08 월요일 9시부터 18시까지 CPU 어땠어?", {}), ("월요일 9~18시 esx08 CPU 평균", {}), ("월요일에 9시부터 18시까지 esx08 CPU 어땠어", {}),
                        ("월요일 오전 9시부터 오후 6시까지 esx08 CPU 어땠어?", {}), ("월요일 9시부터 18시까지 CPU 어땠어?", {"name": "esx08"}), ("월요일 9시부터 18시까지 esx08 CPU 어땠어?", {"tool": "ops_query"})):
            self.assertIn("끝은 아직 오지 않아 지금까지만", self.reads(q, "28T09:00", "28T15:50", MONDAY, **more).splitlines()[0], q)
        for now in (MONDAY, "2026-12-28T19:00"):
            self.assertNotIn("아직 오지 않아", self.reads("월요일 9시부터 12시까지 esx08 CPU 어땠어?", "28T09:00", "28T12:00", now))
        self.reads("월요일 9시부터 18시까지 esx08 CPU 어땠어?", "28T09:00", "28T18:00", "2026-12-28T19:00")
        self.reads("월요일 9시부터 18시까지 esx08 CPU 어땠어?", "21T09:00", "21T18:00", "2026-12-28T08:30")          # not begun: the last one
        self.reads("월요일 9시부터 18시까지 esx08 CPU 어땠어?", "21T09:00", "21T18:00", THURSDAY)

    def test_the_morning_and_the_afternoon_of_a_weekday(self):
        for q in ("월요일 오전 esx08 CPU 어땠어?", "월요일 오전 esx08 CPU 사용률 추이", "월요일 오전에 esx08 메모리 어땠어?", "월요일 오전 알림", "월요일 오전 esx08 알림 원인"):
            self.reads(q, "28T00:00", "28T12:00", MONDAY)
            self.reads(q, "21T00:00", "21T12:00", THURSDAY)
        self.reads("월요일 오후 esx08 CPU 어땠어?", "28T12:00", "28T15:50", MONDAY)
        self.reads("월요일 오후 esx08 CPU 어땠어?", "21T12:00", "22T00:00", "2026-12-28T08:30")
        self.reads("지난주 월요일 오전 esx08 CPU 사용률", "14T00:00", "14T12:00", THURSDAY)

    def test_a_ranking_of_that_morning(self):
        """"월요일 오전 CPU 사용률 높은 VM" ranked the whole Monday where "… 상위 5개 VM" ranked its morning."""
        for q in ("월요일 오전 CPU 사용률 높은 VM", "월요일 오전에 CPU 사용률 높은 VM 알려줘", "월요일 오전 메모리 많이 쓰는 VM", "월요일 오전 CPU 사용률 가장 높은 VM 5개", "월요일 오전 메모리 사용률 높은 순 호스트"):
            self.reads(q, "28T00:00", "28T12:00", MONDAY)
            self.reads(q, "21T00:00", "21T12:00", THURSDAY)
        self.reads("월요일 오전 CPU 사용률 높은 VM", "28T00:00", "28T12:00", MONDAY, tool="ops_top_n")
        self.reads("오늘 오전 CPU 높은 VM", "28T00:00", "28T12:00", MONDAY)
        for q in ("월요일 CPU 사용률 높은 VM", "월요일 오전 말고 CPU 사용률 높은 VM", "월요일 오전 점검 때 CPU 사용률 높은 VM", "월요일 오전 배포 후 CPU 사용률 높은 VM", "다음 주 월요일 오전 CPU 사용률 높은 VM"):
            self.reads(q, "21T00:00", "22T00:00", THURSDAY)

    def test_the_neighbours_are_as_before(self):
        self.reads("월요일 오전 9시 esx08 CPU 사용률", "21T09:00", "21T10:00", THURSDAY)
        self.reads("월요일 오전 10시부터 11시까지 esx08 CPU 사용률", "21T10:00", "21T11:00", THURSDAY)
        self.reads("월요일 esx08 CPU 어땠어?", "21T00:00", "22T00:00", MONDAY)
        self.assertTrue(H.ask("월요일 오전 esx08 CPU 히트맵", THURSDAY)[1].startswith("esx08.rainbow.lab CPU 사용률 히트맵(heatmap) -- 지난 2주"))
        for q in ("이번 주 월요일 오후 esx08 CPU 사용률", "이번 주 월요일 오후 알림"):                 # asked in its morning: not come yet
            self.reads(q, "28T00:00", "28T08:30", "2026-12-28T08:30")
        self.reads("지지난주 월요일 오전 esx08 CPU 사용률", "14T00:00", "15T00:00", MONDAY)
        self.assertIn("'이번 주 수요일' 은(는) 아직 오지 않아", H.ask("이번 주 수요일 오전 esx08 CPU 사용률", MONDAY)[1])
        for q in ("월요일 말고 화요일 esx08 CPU 어땠어?", "월요일 점검 때 esx08 CPU 어땠어?", "월요일 9시부터 18시까지 esx08 CPU 코어 수", "월요일 오전 말고 esx08 CPU 어땠어?"):
            self.assertNotIn((at("28T09:00"), at(MONDAY[8:])), H.ask(q, MONDAY)[2].windows, q)
        for q in ("월요일 오전 배포 후 esx08 알림", "월요일 오전 대비 오후 esx08 CPU 사용률", "월요일 오전 점검 예정 esx08 알림"):
            lab = H.ask(q, THURSDAY)[2]
            self.assertNotIn((at("21T00:00"), at("21T12:00")), lab.windows + lab.alert_ranges, q)


if __name__ == "__main__":
    unittest.main()
