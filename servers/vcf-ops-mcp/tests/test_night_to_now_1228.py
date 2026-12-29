"""#1195 T-11·T-21: "간밤부터 오늘까지" 는 오늘 0시부터, "어젯밤부터 오늘까지" 는 09:00 까지였고, 23시 40분에 물은 "간밤 오후 11시 배포 이후" 는 오늘 23시부터였다.
Last night up to today lost its evening or everything after nine, and that night's eleven o'clock became today's."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_hours_of_a_day_1225 as H  # noqa: E402
import test_week_calendar_1222 as W  # noqa: E402

NOW, LATE = "2026-12-24T14:20", "2026-12-24T23:40"


def at(text):
    return W.at(f"2026-12-{text}")


class TestTheNightUpToNow(unittest.TestCase):
    def reads(self, q, begin, end, now=NOW, **more):
        _out, said, lab = H.ask(q, now, **more)
        self.assertIn((at(begin), at(end)), lab.alert_ranges + lab.windows, (q, now, said[:160]))

    def test_from_the_evening_up_to_now(self):
        for night in ("간밤", "어젯밤", "지난밤", "어제 밤"):
            for rest in ("esx08 알림", "esx08 CPU 사용률 추이"):
                self.reads(f"{night}부터 오늘까지 {rest}", "23T18:00", NOW[8:])
        self.reads("간밤부터 지금까지 esx08 알림", "23T18:00", NOW[8:])
        self.reads("간밤부터 오늘까지 esx08 알림", "23T18:00", "24T00:20", "2026-12-24T00:20")
        self.reads("간밤부터 오늘까지 esx08 CPU 사용률 추이", "23T18:00", NOW[8:], tool="ops_get_metric", name="esx08", metric="cpu usage")
        self.reads("간밤부터 오늘 9시까지 esx08 알림", "23T18:00", "24T09:00")

    def test_the_eleven_of_that_night(self):
        for now in (NOW, LATE, "2026-12-24T00:20"):
            self.reads("간밤 오후 11시 배포 이후 esx08 알림", "23T23:00", now[8:], now)
            self.reads("간밤 오후 10시 30분 배포 이후 esx08 CPU 사용률 추이", "23T22:30", now[8:], now)
        self.reads("오늘 오후 11시 배포 이후 esx08 알림", "24T23:00", LATE[8:], LATE)
        self.reads("간밤 새벽 2시 배포 이후 esx08 알림", "24T02:00", NOW[8:])

    def test_the_neighbours_are_as_before(self):
        self.reads("간밤 esx08 알림", "23T18:00", "24T09:00")
        self.reads("어제부터 오늘까지 esx08 알림", "23T00:00", NOW[8:])
        self.reads("간밤 11시부터 오늘까지 esx08 알림", "23T23:00", NOW[8:])
        self.assertIn("진행 중(ACTIVE", H.ask("간밤부터 esx08 알림", NOW)[1])
        self.assertIn("지난 2주", H.ask("간밤부터 오늘까지 esx08 CPU 히트맵", NOW)[1].splitlines()[0])


if __name__ == "__main__":
    unittest.main()
