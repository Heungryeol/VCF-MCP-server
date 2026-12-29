"""#1138 (B, 159 12-21): "우리 인프라 상황 어제랑 달라진점?" 이 no_match 로 떨어졌다 -- 기간 비교 표(용량·성능·장애)가 답할 질문인데
"달라진" 이 비교 낱말 목록에 없었다. 같은 경로에서 "어제 대비 오늘" 은 날 낱말 둘을 한 구간(이틀)으로 읽어 "그저께·어제 대 어제·오늘"
을 견줬다(158). 날 낱말 둘은 각각 하루다. 잇는 말("어제 6시부터 오늘 8시까지")은 지금처럼 한 구간.

#1138: "어제랑 달라진점?" fell to no_match because 달라진 was not a comparison word; "어제 대비 오늘" read two day words as one
two-day span and compared the two days before it (158). Two day words are one day each; a joined span stays one span.
"""
import datetime as dt
import unittest

import test_scope_trend as T

KST = dt.timezone(dt.timedelta(hours=9))
DAY = 86_400_000


def ms(y, mo, d, h=0, mi=0):
    return int(dt.datetime(y, mo, d, h, mi, tzinfo=KST).timestamp() * 1000)


NOW = ms(2026, 12, 21, 15, 0)          # 월요일 오후 3시 KST
TODAY0, YDAY0, EVE0 = ms(2026, 12, 21), ms(2026, 12, 20), ms(2026, 12, 19)


class TestChangedSinceYesterdayIsAComparison(unittest.TestCase):
    def setUp(self):
        self.svc = T.service(T.Lab())

    def test_the_reported_sentence_and_its_neighbours_enter_the_comparison(self):
        for q in ("우리 인프라 상황 어제랑 달라진점?", "어제랑 뭐가 바뀌었어?", "어제랑 차이 있어?", "지난주랑 변화 있어?",
                  "어제 대비 오늘 인프라 상태 비교", "어제랑 비교해서 인프라에 달라진 게 있어?"):
            with self.subTest(q=q):
                self.assertTrue(self.svc._asks_to_compare(q), q)

    def test_a_metric_or_kind_sentence_is_not_taken_by_the_new_words(self):
        # 종류·지표가 있는 문장은 지금처럼 그쪽 경로다(목록은 종류 특정 없는 전체 비교에만 쓰인다).
        for q in ("호스트 CPU 사용률 어제랑 달라진 거 있어?", "VM 목록 어제랑 차이"):
            with self.subTest(q=q):
                self.assertFalse(self.svc._asks_to_compare(q), q)

    def test_a_named_vmotion_change_question_is_mains_answer(self):
        # A name and a vMotion word are outside the frame's allow-list (QA of #1140, F1 C'): the sentence is not a comparison
        # and gets main's "do not know", not the whole table with its name dropped.
        out = T.ask(self.svc, "ks-mgmt-cl01 vMotion 어제랑 달라진 거 있어?")
        self.assertEqual(out.get("error"), "no_match")
        self.assertFalse(out.get("reply"), out)


class TestTwoDayWordsAreOneDayEach(unittest.TestCase):
    def setUp(self):
        self.svc = T.service(T.Lab())

    def test_yesterday_versus_today_is_yesterday_versus_today(self):
        for q in ("어제 대비 오늘 인프라 상태 비교", "어제랑 오늘 비교", "오늘은 어제랑 뭐가 달라졌어?", "yesterday vs today"):
            with self.subTest(q=q):
                p1, p2 = self.svc._compare_windows(q, NOW)
                self.assertEqual(p1, (YDAY0, TODAY0), q)
                self.assertEqual(p2, (TODAY0, NOW), q)

    def test_the_day_before_versus_yesterday(self):
        p1, p2 = self.svc._compare_windows("그제 대비 어제", NOW)
        self.assertEqual((p1, p2), ((EVE0, YDAY0), (YDAY0, TODAY0)))

    def test_one_day_word_keeps_the_main_reading(self):
        # "어제랑 비교해서": 어제 하루 대 오늘 0시부터 지금 (main 그대로)
        p1, p2 = self.svc._compare_windows("어제랑 비교해서 인프라에 달라진 게 있어?", NOW)
        self.assertEqual((p1, p2), ((YDAY0, TODAY0), (TODAY0, NOW)))

    def test_a_joined_span_stays_one_span(self):
        # "어제 6시부터 오늘 8시까지" 는 한 구간이다(main 그대로): 그 구간이 앞 기간, 그 끝부터 지금까지가 뒤 기간.
        p1, p2 = self.svc._compare_windows("어제 6시부터 오늘 8시까지 대비", NOW)
        self.assertEqual(p1, (YDAY0 + 6 * 3_600_000, TODAY0 + 8 * 3_600_000))
        self.assertEqual(p2, (TODAY0 + 8 * 3_600_000, NOW))

    def test_last_seven_days_keeps_the_main_reading(self):
        p1, p2 = self.svc._compare_windows("지난 7일 대비 전체 비교", NOW)
        self.assertEqual(p2, (NOW - 7 * DAY, NOW))
        self.assertEqual(p1, (NOW - 14 * DAY, NOW - 7 * DAY))


class TestTheChangeWordsAreTakenByShape(unittest.TestCase):
    """QA of #1140, F1: as plain list words 달라진·바뀐·변한·차이·변화 took every sentence with a period. They are an allow-list:
    a base time joined by 랑·와·보다, a change word, and nothing else but 인프라·상태·뭐가·있어 … left."""

    def setUp(self):
        self.svc = T.service(T.Lab())

    def test_an_alert_sentence_is_not_a_comparison(self):
        for q in ("어제 심각도 바뀐 알림 보여줘", "오늘 상태가 변한 알림 있어?", "NTP 시간 차이 오늘 발생한 경고", "어제부터 클럭 차이 경고 떠",
                  "오늘 경고 변화 있어?", "지난 24시간 vSAN 알림 변화", "어제랑 달라진 알림 있어?"):
            with self.subTest(q=q):
                self.assertFalse(self.svc._asks_to_compare(q), q)

    def test_a_password_sentence_is_not_a_comparison(self):
        self.assertFalse(self.svc._asks_to_compare("어제 바뀐 비밀번호"))

    def test_a_sentence_main_did_not_know_is_not_a_comparison(self):
        for q in ("지난 7일 설정 변화 이력 보여줘", "어제 오늘 버전 차이", "어제 변한 IP 주소", "지난 30일 CPU 변화점 알려줘",
                  "지난 1시간 변화량 큰 지표", "어제 바뀐 권한 사용자", "지난주 CPU 사용률 변화 추이 그래프", "지난 7일 용량 변화 예측",
                  "어제 바뀐 설정 있어?"):
            with self.subTest(q=q):
                self.assertFalse(self.svc._asks_to_compare(q), q)

    def test_a_named_sentence_does_not_become_the_whole_table(self):
        for q in ("ks-mgmt-cl01 어제랑 달라진 거 있어?", "vsan-ds01 어제랑 변화 있어?", "esx08 어제랑 달라진 거 있어?",
                  "ks-mgmt-cl01 vMotion 어제랑 달라진 거 있어?"):
            with self.subTest(q=q):
                self.assertFalse(self.svc._asks_to_compare(q), q)

    def test_the_frame_needs_its_three_parts(self):
        self.assertTrue(self.svc._change_since("어제랑 달라진 거 있어?"))
        self.assertFalse(self.svc._change_since("어제 달라진 거 있어?"))             # no joining word
        self.assertFalse(self.svc._change_since("어제랑 뭐가 있어?"))               # no change word
        self.assertFalse(self.svc._change_since("어제랑 달라진 서버 있어?"))          # a word outside the list
        self.assertFalse(self.svc._change_since("뭐가 달라졌어?"))                 # no base time

    def test_the_old_words_are_as_on_main(self):
        for q in ("지난달 대비 용량, 성능, 장애 추이를 비교해줘", "지난 7일 대비 전체 비교", "yesterday vs today", "어제랑 오늘 비교"):
            with self.subTest(q=q):
                self.assertTrue(self.svc._asks_to_compare(q), q)


class TestAClockTimeKeepsTheMainReading(unittest.TestCase):
    """QA of #1140, F2 (and Codex): two day words with hours written were answered midnight to midnight."""

    H = 3_600_000

    def setUp(self):
        self.svc = T.service(T.Lab())

    def test_the_sentences_of_the_qa_are_not_whole_days(self):
        whole = ((YDAY0, TODAY0), (TODAY0, NOW))
        for q in ("어제 18시와 오늘 8시 사이의 인프라 상태 비교", "어제 오후 3시 대비 오늘 오후 3시", "어제 9시랑 오늘 9시 비교",
                  "어제 밤이랑 오늘 낮 인프라 비교", "어제 오전 대비 오늘 오전", "어제 18:00 대비 오늘 08:00"):
            with self.subTest(q=q):
                self.assertNotEqual(self.svc._compare_windows(q, NOW), whole, q)

    def test_a_span_word_after_the_second_day_is_one_span(self):
        p1, p2 = self.svc._compare_windows("어제 18시와 오늘 8시 사이의 인프라 상태 비교", NOW)
        self.assertEqual(p1, (YDAY0 + 18 * self.H, TODAY0 + 8 * self.H))
        self.assertEqual(p2, (TODAY0 + 8 * self.H, NOW))

    def test_days_only_are_still_one_day_each(self):
        for q in ("어제랑 오늘 비교", "어제 대비 오늘 인프라 상태 비교", "오늘은 어제랑 뭐가 달라졌어?", "yesterday vs today",
                  "어제 대비 오늘 낮은 값 비교"):
            with self.subTest(q=q):
                self.assertEqual(self.svc._compare_windows(q, NOW), ((YDAY0, TODAY0), (TODAY0, NOW)), q)
        self.assertEqual(self.svc._compare_windows("그제 대비 어제 뭐가 바뀌었어?", NOW), ((EVE0, YDAY0), (YDAY0, TODAY0)))


if __name__ == "__main__":
    unittest.main()
