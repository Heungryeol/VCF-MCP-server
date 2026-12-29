"""#1195 T-12·T-14·T-16·T-18·T-28: 말한 때·대상·조건을 버리고 다른 것을 답하던 문장들과, 그대로여야 하는 이웃들.
Sentences whose time, object or condition was dropped and another answered (#1195), and the neighbours that must stay as they were."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_alert_scope_447 as S  # noqa: E402
import test_hours_of_a_day_1225 as H  # noqa: E402
import test_week_calendar_1222 as W  # noqa: E402

NOW = "2026-12-24T14:20"          # a Thursday


def first(q, **kw):
    return S._ask(S.WideLabClient(), q, **kw)["reply"].splitlines()[0]


def at(text):
    return W.at(text if len(text) > 8 else f"2026-12-{text}")


class TestOneInsteadOfAnother(unittest.TestCase):
    def test_a_list_with_or_and_another_ending_is_left_out(self):
        for q in ("esx08이나 esx09 빼고 알림", "esx08, esx09 빼줘 알림", "esx08 또는 esx09 제외해줘 알림", "esx08이나 esx09 제외하고 알림 보여줘", "alerts except esx08 or esx09"):
            for kw in ({}, {"name": "esx08"}):
                with self.subTest(q=q, **kw):
                    self.assertTrue(first(q, **kw).startswith("'esx08·esx09' 을(를) 빼는 조건은 적용하지 않았습니다"), first(q, **kw))
                    self.assertIn("알람 7건", first(q, **kw))
        self.assertTrue(first("esx08 빼줘 알림").startswith("'esx08' 을(를) 빼는 조건은"))

    def test_one_said_instead_of_another_is_the_only_one(self):
        for q in ("esx08 말고 esx09 알림", "esx08 말고 esx09만 알림 보여줘", "esx08, esx10 말고 esx09 알림"):
            for kw in ({}, {"name": "esx08"}, {"name": "esx09"}):
                with self.subTest(q=q, **kw):
                    self.assertTrue(first(q, **kw).startswith("대상(object) 'esx09' 알람 1건"), first(q, **kw))

        self.assertTrue(first("esx08이나 esx09 말고 esx10 알림").startswith("지금 진행 중(ACTIVE now) 대상(object) 'esx10' 알람 0건"))
        self.assertIn("대상(object) 'esx08·esx09·esx10'", first("esx08 esx09 말고 esx10 알림"))          # joined by a space alone: as before

    def test_the_neighbours_are_answered_as_before(self):
        for q in ("esx08이나 esx09 알림", "esx08 말고도 esx09 알림", "esx08 외에도 esx09 알림", "esx08 말고 esx09도 알림", "esx08 말고 esx09에도 알림 있어?", "esx08 24h 말고 esx09 알림", "esx08 빼고 esx09도 알림",
                  "esx08이랑 esx09 빼지 말고 알림", "esx08 말고 esx09 알림도 보여줘"):
            with self.subTest(q=q):
                self.assertTrue(first(q).startswith("대상(object) 'esx08·esx09'"), first(q))
        for q in ("esx08 24h 말고 7d 알림", "esx08 알림 빼줘"):
            self.assertTrue(first(q).startswith("대상(object) 'esx08' "), q)
        self.assertTrue(first("esx08 말고 esx09 알림 원인").startswith("대상(object) 'esx08·esx09'"))      # the branch with how to fix them (test_period_words_1225)
        for q in ("빼고 알림", "외 알림", "이외 알림", "이외의 알림", "외에 알림", "아닌 알림"):
            self.assertTrue(first(f"esx08 말고 esx09 {q}").startswith("'esx08·esx09' 을(를) 빼는"), q)
        self.assertTrue(first("esx08 말고 esx09 없이 알림").startswith("대상(object) 'esx08·esx09'"))


class TestAnHourOfTheNight(unittest.TestCase):
    def reads(self, q, begin, end, now=NOW):
        said, lab = H.ask(q, now)[1:]
        self.assertIn((at(begin), at(end)), lab.alert_ranges, (q, said[:160]))

    def test_half_past_with_a_particle(self):
        for q in ("간밤 2시 반에 esx08 알림", "간밤 2시 반쯤 esx08 알림", "지난밤 2시 반에 알림", "간밤 esx08 2시 반에 알림"):
            self.reads(q, "24T01:30", "24T03:30")
        for q in ("간밤 2시 반부터 esx08 알림", "간밤 2시 반 이후 esx08 알림"):
            self.reads(q, "24T02:30", NOW)
        self.assertIn("'간밤 2시 반까지' 부분을", H.ask("간밤 2시 반까지 esx08 알림", NOW)[1])
        self.assertIn("아직 오지 않은", H.ask("간밤 2시 반에 esx08 알림", "2026-12-24T02:15")[1])

    def test_when_a_thing_was_done_is_not_in_the_afternoon(self):
        self.reads("간밤 2시에 재부팅한 esx08 알림", "24T02:00", NOW)
        self.reads("지난밤 11시에 재부팅한 esx08 알림", "23T23:00", NOW)
        self.reads("간밤 2시에 재부팅한 esx08 어제 알림", "23T00:00", "24T00:00")                    # two times: as before
        self.assertIn("'밤 3시' 는 아직 오지 않은", H.ask("간밤 3시에 재부팅한 esx08 알림", "2026-12-24T02:15")[1])
        self.reads("간밤 오전 9시에 재부팅한 esx08 알림", "24T09:00", NOW)
        self.reads("간밤 오후 2시에 재부팅한 esx08 알림", "24T14:00", NOW)                          # a part of the day said: as before
        self.reads("어제 14시에 재부팅한 esx08 알림", "23T14:00", NOW)
        self.assertIn("진행 중(ACTIVE", H.ask("간밤에 재부팅한 esx08 알림", NOW)[1])

    def test_a_name_between_the_night_and_its_hour(self):
        for q in ("간밤 esx08 2시 알림", "간밤에 esx08 2시에 알림", "어젯밤 esx08 2시 알림"):
            self.reads(q, "24T01:00", "24T03:00")
        self.reads("간밤 esx08 2시부터 알림", "24T02:00", NOW)
        self.reads("간밤 esx08 2시부터 4시까지 알림", "24T02:00", "24T04:00")
        self.reads("간밤 esx08 알림", "23T18:00", "24T09:00")
        self.assertIn("진행 중(ACTIVE", H.ask("간밤 esx08 2시간 알림", NOW)[1])                     # a length is no hour


class TestWhatIsNotAppliedIsSaid(unittest.TestCase):
    def test_a_licence_beside_a_name(self):
        for kw in ({}, {"name": "esx08"}):
            head = first("esx08 라이선스 알림", **kw)
            self.assertTrue(head.startswith("질문의 라이선스 조건은 거르지 않음(filter not applied) -- 대상(object) 'esx08'"), head)
            self.assertIn("'esx08' 만 따로 거르지 않음", H.ask("esx08 라이선스 알림", NOW, **kw)[1])          # a server with alert definitions
        self.assertNotIn("거르지 않음", first("esx08 알림"))
        self.assertNotIn("만 따로", H.ask("라이선스 알림", NOW)[1])

    def test_a_night_and_a_week_go_where_they_went(self):
        """A refusal of "last night against last week" came before the slowdown and the heatmap (QA)."""
        said = H.ask("어젯밤부터 db-01이 느려졌어. 전주 대비 원인 분석", NOW)[1]
        self.assertTrue(said.startswith("db-01 12-23 18:00 KST 전후 비교"), said[:200])
        said = H.ask("어젯밤 esx08 CPU 히트맵 전주와 비교", NOW)[1]
        self.assertTrue(said.startswith("esx08.rainbow.lab CPU 사용률 히트맵(heatmap)"), said[:200])

    def test_the_table_of_everything_says_it_is_not_of_the_name(self):
        """T-15: said only where that table is made, after every other analysis has passed the sentence by."""
        for q, names in (("어젯밤 esx08 CPU 사용률 전주와 비교", "esx08"), ("esx08 지난주 대비 비교", "esx08"), ("ks-mgmt-cl01 지난달 대비 용량, 성능, 장애 비교", "ks-mgmt-cl01")):
            head = H.ask(q, NOW)[1].splitlines()[0]
            self.assertIn(f"비교 결과입니다. 환경 전체의 값이며 {names} 만의 비교는 하지 않았습니다", head, q)
        for q in ("지난달 대비 용량, 성능, 장애 비교", "2026-11-01 ~ 2026-11-30 대비 비교", "vcf9.1 지난달 대비 비교", "esx08 빼고 지난달 대비 용량, 성능, 장애 비교", "어제 대비 오늘 비교", "Q3 대비 비교 지난달"):
            self.assertTrue(H.ask(q, NOW)[1].splitlines()[0].endswith("비교 결과입니다."), q)
        self.assertTrue(H.ask("esx08 CPU 사용률 지난주 대비 이번 주", NOW)[1].startswith("esx08.rainbow.lab CPU 사용률 기간 비교"))


class TestTwoHalves(unittest.TestCase):
    def test_each_half_is_of_its_own_year(self):
        for q, a, b, c, d in (("작년 상반기 대비 올해 상반기", "2025-01-01", "2025-07-01", "2026-01-01", "2026-07-01"), ("작년 하반기 대비 올해 상반기 CPU 사용률", "2025-07-01", "2026-01-01", "2026-01-01", "2026-07-01"),
                              ("2025년 상반기와 2026년 상반기 비교", "2025-01-01", "2025-07-01", "2026-01-01", "2026-07-01"), ("올해 하반기 대비 작년 하반기", "2025-07-01", "2026-01-01", "2026-07-01", NOW),
                              ("재작년 상반기 대비 작년 상반기", "2024-01-01", "2024-07-01", "2025-01-01", "2025-07-01")):
            end = d if d == NOW else f"{d}T00:00"
            self.assertEqual(set(H.ask(q, NOW)[2].windows), {(at(f"{a}T00:00"), at(f"{b}T00:00")), (at(f"{c}T00:00"), at(end))}, q)

    def test_others_are_as_before(self):
        for q in ("상반기 대비 하반기 CPU 사용률", "올해 상반기 대비 하반기 CPU 사용률"):
            self.assertEqual(set(H.ask(q, NOW)[2].windows), {(at("2026-01-01T00:00"), at("2026-07-01T00:00")), (at("2026-07-01T00:00"), at(NOW))}, q)
        self.assertEqual(set(H.ask("작년 상반기부터 올해 상반기까지 비교", NOW)[2].windows), {(at("2025-01-01T00:00"), at("2025-07-01T00:00")), (at("2025-07-01T00:00"), at(NOW))})
        self.assertEqual(set(H.ask("작년 대비 올해 CPU 사용률", NOW)[2].windows), {(at("2025-01-01T00:00"), at("2026-01-01T00:00")), (at("2026-01-01T00:00"), at(NOW))})


if __name__ == "__main__":
    unittest.main()
