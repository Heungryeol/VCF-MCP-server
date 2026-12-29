"""#943 5번 (B, 158 스위프 12-07): "esx08 어제 오후 CPU 사용률 추이" 가 어제 하루 전체(00:00~24:00)로 읽혀 "오후" 가 말없이 빠졌다.

날짜 낱말(어제·오늘·그제·그저께)과 함께 쓴 시각 없는 오전·오후는 그 날의 앞·뒤 반나절(0~12시, 12~24시)이다 -- 오전·오후가 가르는 낮
12시 그대로이고 시각을 지어내지 않는다. 범위의 한 끝("그제 오후부터 어제 오전까지")·뒤에 붙은 경계 말("오후 이후"), 아직 오지 않은
"오늘 오후" 는 main 그대로다.

#943 item 5: a bare 오전/오후 beside a day word is that day's half (0-12, 12-24); ends of ranges, bound words and a
half-day still to come stay as on main. The clock is fixed with now_ms.
"""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_slowdown as S  # noqa: E402

KST = dt.timezone(dt.timedelta(hours=9))


def at(d, h, mi=0):
    return int(dt.datetime(2026, 12, d, h, mi, tzinfo=KST).timestamp() * 1000)


MORNING = at(9, 6, 2)          # 06:02 KST, before noon
EVENING = at(9, 20, 0)         # 20:00 KST, after noon


class TestAHalfDayBesideADayWord(unittest.TestCase):
    svc = S.lab_service()

    def read(self, q, now=MORNING):
        return self.svc._parse_time_range(q, now_ms=now)

    def test_yesterday_afternoon_is_noon_to_midnight(self):
        for q in ("esx08 어제 오후 CPU 사용률 추이", "esx08 어제오후 CPU 사용률", "어제 오후에 알림"):
            with self.subTest(q=q):
                self.assertEqual(self.read(q), (at(8, 12), at(9, 0)))       # main: (at(8, 0), at(9, 0))

    def test_the_morning_is_midnight_to_noon_and_the_other_day_words_read_alike(self):
        self.assertEqual(self.read("어제 오전 알림"), (at(8, 0), at(8, 12)))
        self.assertEqual(self.read("그저께 오후 CPU 사용률"), (at(7, 12), at(8, 0)))
        self.assertEqual(self.read("그제 오전 CPU 사용률"), (at(7, 0), at(7, 12)))

    def test_today_reads_the_half_day_up_to_now(self):
        self.assertEqual(self.read("오늘 오전 CPU 사용률"), (at(9, 0), MORNING))
        self.assertEqual(self.read("오늘 오후 CPU 사용률", now=EVENING), (at(9, 12), EVENING))

    def test_what_stays_as_on_main(self):
        # 아직 오지 않은 오늘 오후, 범위의 끝, 경계 말, 시각이 붙은 오후. / Still to come, range ends, bound words, a clock.
        self.assertEqual(self.read("오늘 오후 CPU 사용률"), (at(9, 0), MORNING))
        self.assertEqual(self.read("그제 오후부터 어제 오전까지"), (at(7, 0), at(9, 0)))
        self.assertEqual(self.read("어제 오후 사이 CPU"), (at(8, 0), at(9, 0)))
        self.assertEqual(self.read("어제 오후 6시부터 오늘 오전 8시까지"), (at(8, 18), MORNING))
        self.assertEqual(self.read("어제 오후 3시 CPU")[0], at(8, 15))
        self.assertEqual(self.read("어제 CPU 사용률"), (at(8, 0), at(9, 0)))


    def test_another_time_phrase_keeps_mains_reading(self):
        # R979-1·2: 범위의 끝("~ 오늘 오전", "부터 … 오전")·나열("와"·"·")·다른 날 낱말이 있으면 main 그대로 -- 끝의 반나절이 0시가 되어
        # 물은 구간이 창 밖으로 나갔고, 나열의 둘째가 빠졌다. / Range ends, lists and other day words keep main's reading.
        for q, now, want in (("esx08 어제 오후 ~ 오늘 오전 CPU", EVENING, (at(8, 0), EVENING)),
                             ("esx08 어제 오후부터 오늘 오전 CPU 추이", EVENING, (at(8, 0), EVENING)),
                             ("esx08 그제 오후부터 어제 오전 CPU 추이", EVENING, (at(7, 0), at(9, 0))),
                             ("esx08 그제 오후와 어제 오후 CPU 비교", EVENING, (at(7, 0), at(9, 0))),
                             ("esx08 어제 오전·오후 CPU 비교", EVENING, (at(8, 0), at(9, 0))),
                             ("esx08 어제오늘 오후 CPU", EVENING, (at(8, 0), EVENING)),
                             ("esx08 어제 오후 전 CPU", EVENING, (at(8, 0), at(9, 0)))):
            with self.subTest(q=q):
                self.assertEqual(self.read(q, now=now), want)

    def test_list_and_scope_words_elsewhere_do_not_block_it(self):
        # R979b P2: 문장 전체의 나열·범위 말로 막으니 기본꼴 이웃에서 "오후" 가 다시 빠졌다 -- 막는 것은 반나절 바로 옆 말뿐.
        # List and scope words elsewhere in the sentence no longer block it; only words right beside the half-day do.
        for q in ("esx08 어제 오후 CPU·메모리 사용률", "ks-mgmt-cl01 에서 어제 오후 CPU 사용률 높은 VM top 5",
                  "esx08 어제 오후 CPU 사용률 확인하고 싶어", "esx08 어제 오후 CPU와 메모리 추이"):
            with self.subTest(q=q):
                self.assertEqual(self.read(q, now=EVENING), (at(8, 12), at(9, 0)))

    def test_each_blocking_shape_with_one_day_word(self):
        # 날 낱말이 하나인 문장으로 막는 말 하나하나를 고정한다(R979b P3-2). / Each blocker pinned with a single day word.
        for q in ("esx08 어제 오전과 오후 CPU", "esx08 어제 오후 ~ 저녁 CPU", "esx08 어제 오후 이후 CPU", "~ 어제 오후 CPU"):
            with self.subTest(q=q):
                self.assertEqual(self.read(q, now=EVENING), (at(8, 0), at(9, 0)))

    def test_today_afternoon_at_noon_sharp_is_mains_reading(self):
        # R979 P3-1: 정각 12:00 에 "오늘 오후" 는 폭 0 인 창이었다. / At 12:00 sharp it was a zero-width window.
        noon = at(9, 12)
        self.assertEqual(self.read("오늘 오후 CPU 사용률", now=noon), (at(9, 0), noon))


if __name__ == "__main__":
    unittest.main()
