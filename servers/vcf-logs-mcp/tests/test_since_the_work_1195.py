"""An hour, the work done then, and "이후" (#1195 T-19): "어젯밤 2시 배포 이후 esx08 에러 로그" was 01:00~03:00, where "어젯밤 2시 이후" ran up to now.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_since_the_work_1195
"""
import datetime as dt
import time
import unittest

from logs_mcp import timewin

NOW = int(dt.datetime(2026, 12, 28, 10, 30, tzinfo=timewin.KST).timestamp() * 1000)
SAME = (("어젯밤 2시 배포 이후 esx08 에러 로그", "어젯밤 2시 이후 esx08 에러 로그"), ("어젯밤 2시 배포 후 로그", "어젯밤 2시 이후 로그"),
        ("어제 14시 패치한 뒤 에러 로그", "어제 14시 이후 에러 로그"), ("어제 14:00 배포 이후 에러 로그", "어제 14:00 이후 에러 로그"),
        ("오늘 9시 재부팅 이후 esx08 로그", "오늘 9시 이후 esx08 로그"), ("어제 오후 3시 긴급 점검 뒤 로그", "어제 오후 3시 이후 로그"),
        ("12월 27일 14시 업그레이드 이후 로그", "12월 27일 14시 이후 로그"), ("어젯밤 2시에 배포 이후부터 에러 로그", "어젯밤 2시 이후 에러 로그"))
# An end, a length, a second clock, the work itself, before it: read as they were.
KEPT = ("어젯밤 2시 배포 전 esx08 에러 로그", "어젯밤 2시 배포한 esx08 에러 로그", "어젯밤 2시 배포 중 에러 로그", "어젯밤 2시 배포 이후 3시까지 에러 로그",
        "어젯밤 2시 배포 이후 2시간 에러 로그", "어젯밤 2시 배포 이후 오늘 9시 점검 이전 에러 로그", "어젯밤 2시~4시 배포 이후 에러 로그", "2시간 전 배포 이후 에러 로그",
        "어제 배포 이후 에러 로그", "어젯밤 2시 esx08 에러 로그", "어젯밤 2시 회의 이후 에러 로그", "어제 14시 배포 후보 로그", "어제 14시 이후 배포 로그", "")


class TestSinceTheWork(unittest.TestCase):
    def test_it_runs_up_to_now(self):
        for said, plain in SAME:
            self.assertEqual(timewin.parse_window(said, NOW), timewin.parse_window(plain, NOW), said)
        a, b, how = timewin.parse_window(SAME[0][0], NOW)
        self.assertEqual((timewin.kst(a, True), timewin.kst(b, True), how), ("12-28 02:00", "12-28 10:30", "그 시각부터 지금까지"))

    def test_other_sentences_are_as_they_were(self):
        for said in KEPT:
            self.assertEqual(timewin._work_left_out(said), said)

    def test_a_long_sentence_is_read_at_once(self):
        for text in ("2시 배포 " * 2000, "2시" + " " * 20000 + "배포", "12:30 " * 3000):
            began = time.perf_counter()
            timewin._work_left_out(text)
            self.assertLess(time.perf_counter() - began, 1.0)


if __name__ == "__main__":
    unittest.main()
