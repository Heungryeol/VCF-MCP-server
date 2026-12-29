"""답이 물은 것과 다르면 말하거나 그 답을 하지 않는다(#1177 뒤 QA 의 다섯 꼴). / An answer that is not what was asked says so, or is not given."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import overall                                                                # noqa: E402
from test_whole_period_1223 import R, SAID, SVC, ops, wire_len                                       # noqa: E402

NOT_APPLIED = "'전체 기간' 은(는) 적용하지 않음"


class TestThePeriodReadIsTheOneSaid(unittest.TestCase):
    def test_a_time_of_day_is_not_a_period(self):
        for q in ("esx08 CPU 전체 기간 주말", "esx08 CPU 사용률 전체 기간 주말 추이"):
            first = R.first(ops(q))
            self.assertIn("시간대 조건(time filter): 주말", first, q)
            self.assertIn(NOT_APPLIED, first, q)

    def test_a_period_said_beside_it_needs_no_note(self):
        for q in ("esx08 CPU 전체 기간 말고 지난 7일", "esx08 CPU 지난주 전체 기간", "esx08 CPU 지난 7일 주말"):
            reply = ops(q)
            self.assertFalse(reply.get("error"), q)
            self.assertNotIn("적용하지 않음", R.first(reply), q)

    def test_active_alerts_say_that_resolved_ones_are_not_counted(self):
        for used, note in (("get_suite_api_api_alerts", "진행 중인 알림만 봤고 해소된 알림은 세지 않음(active alerts only)."), ("x", "범위는 이 답에 적힌 대로")):
            out = {"reply": "알람 10건(진행 중 10건, 해소 0건)이 있습니다.\n\n표", "used": {"op_id": used}}
            SVC._say_whole_period_not_applied("전체 기간 가장 많이 발생한 알림", out, 2_800)
            self.assertIn(NOT_APPLIED + " -- " + note, out["reply"].splitlines()[0])


class TestTheResourceLeftOut(unittest.TestCase):
    def test_it_is_said_on_the_first_line(self):
        for q, name, left in (("esx08 CPU 메모리 지난 7일", "", "CPU"), ("esx08 CPU, 메모리 전체 기간 추이", "", "CPU"), ("CPU와 메모리 사용률 추이", "esx08", "CPU"),
                              ("esx08 CPU 사용률, 메모리 사용률 지난 7일", "", "메모리"), ("esx08 CPU 메모리 네트워크 지난 7일", "", "CPU·네트워크")):
            first = R.first(ops(q, name))
            self.assertRegex(first, rf"{left}(?: 은\(는\)|:) 이 답에 없음", q)

    def test_nothing_is_said_when_the_answer_is_what_was_asked(self):
        for q in ("esx08 CPU 지난 7일", "esx08 CPU 추이 말고 메모리 추이", "esx08 메모리 사용률 추이", "esx08 CPU 빼고 메모리 지난 7일"):
            self.assertNotIn("이 답에 없음", ops(q)["reply"], q)

    def test_the_resource_turned_down_is_not_left_out(self):
        for q in ("esx08 CPU 대신 메모리 추이", "esx08 CPU는 됐고 메모리 추이", "esx08 CPU 없이 메모리 추이", "esx08 CPU 가 아닌 메모리 추이",
                  "esx08 메모리 추이 (CPU 아님)", "esx08 메모리 추이 not CPU"):
            self.assertNotIn("이 답에 없음", ops(q)["reply"], q)

    def test_a_full_table_keeps_its_rows_and_the_note(self):
        """The table had used up the cap and the note was dropped: the period remark gives its place, not a row."""
        for q, plain in (("esx08 CPU 메모리 추이", "esx08 메모리 추이"), ("esx08 CPU 메모리 디스크 네트워크 추이", "esx08 메모리 추이"),
                         ("esx08 CPU 메모리 추이 그래프", "esx08 메모리 추이 그래프"), ("esx08 CPU 메모리 어제", "esx08 메모리 어제")):
            for cap in (1_000, 1_200, 1_500, 2_000, 2_800):
                with self.subTest(q, cap=cap):
                    out, was = ops(q, cap=cap), ops(plain, cap=cap)
                    self.assertIn("이 답에 없음", R.first(out))
                    self.assertEqual(out["reply"].count("\n|"), was["reply"].count("\n|"))
                    self.assertLessEqual(wire_len(out), cap)

    def test_the_note_is_its_own_sentence(self):
        self.assertIn("구간 최대. CPU 은(는)", R.first(ops("esx08 CPU 메모리 90% 초과 지난 7일")))


class TestTheObjectNamedIsTheObject(unittest.TestCase):
    def test_a_name_with_its_particle(self):
        for q in ("esx08의 CPU 전체 추이 보여줘", "esx08 CPU 전체 추이", "esx08의 전체 CPU 추이", "esx08은 전체 메모리 추이가 어때"):
            first = R.first(ops(q))
            self.assertTrue(first.startswith("esx08.rainbow.lab"), first)
            self.assertTrue(first.endswith(SAID), first)

    def test_the_whole_usage_of_one_object(self):
        same = ops("esx08의 리소스 사용량 추이")["reply"]
        for q in ("esx08의 전체 리소스 사용량 추이", "esx08 전체 리소스 사용량 추이", "esx08의 전체 사용량 추이", "esx08의 전체 자원 사용률 추이"):
            self.assertEqual(ops(q).get("reply"), same, q)
        self.assertTrue(R.first(ops("esx08의 전체 디스크 사용량 추이")).startswith("esx08.rainbow.lab 디스크 사용량"))
        self.assertEqual(SVC._whole_trend_named("esx08의 전체 메모리 용량 추이"), "esx08의 전체 메모리 용량 추이")     # capacity is not usage

    def test_a_product_a_group_and_a_cluster_are_not_one_object(self):
        for q in ("VCF9의 전체 리소스 사용량 추이", "VCF9는 전체 리소스 사용량 추이가 어때", "vSphere8의 전체 CPU 추이", "cl01의 전체 CPU 추이", "dc1의 전체 리소스 사용량 추이",
                  "q4의 전체 CPU 추이", "esx08의 클러스터 전체 CPU 추이", "esx08의 클러스터 전체 리소스 사용량 추이"):
            self.assertTrue(R.first(ops(q)).startswith("클러스터 전체"), q)

    def test_the_environment_stays_the_environment(self):
        for q in ("전체 CPU 추이", "클러스터 전체 CPU 추이", "esx08이 있는 클러스터 전체 CPU 추이"):
            self.assertTrue(overall.asks(SVC, q), q)
            self.assertEqual(SVC._whole_trend_named(q), q)


class TestAMetricNotKnown(unittest.TestCase):
    def refused(self, q):
        """No answer at all in this lab, which has no metric catalogue; with one, the metric itself is the answer (#1068).
        no_metric names "CPU 사용률" among the words to use in next_step, so that field is no answer to look in."""
        out = ops(q)
        self.assertIn(out.get("error"), ("no_match", "no_metric"), q)
        self.assertNotIn("CPU 사용률", str({k: v for k, v in out.items() if k != "next_step"}), q)

    def test_it_is_not_answered_with_cpu(self):
        for q in ("esx08 swap 추이", "esx08 balloon 추이", "esx08 fan 추이", "esx08 net usage 추이", "esx08 스왑 추이"):
            self.refused(q)

    def test_a_kind_word_beside_it_brings_no_list(self):
        for q in ("esx08 호스트 swap 추이", "esx08 호스트 스왑 추이", "호스트 스왑 추이", "esx08 host fan trend"):
            self.refused(q)

    def test_a_bare_net_is_the_network(self):
        same = ops("esx08 네트워크 추이")["reply"]
        for q in ("esx08 net 추이", "esx08 net trend"):
            self.assertEqual(ops(q)["reply"], same, q)

    def test_nor_when_the_resource_and_the_word_name_one_metric(self):
        for q in ("esx08 CPU contention 추이", "esx08 memory balloon 추이", "esx08 disk queue 추이"):
            self.refused(q)

    def test_a_word_that_is_no_metric_does_not_take_the_answer_away(self):
        for q in ("esx08 cpu percent trend", "esx08 CPU/Memory 추이", "esx08 CPU/RAM 추이", "esx08 cpu stats trend", "esx08 cpu metrics trend", "esx08 cpu historical trend",
                  "esx08 cpu consumption trend", "esx08 server trend", "esx08 node trend", "esx08 recent trend", "esx08 current trend", "esx08 long term trend",
                  "esx08 usage trend", "esx08 CPU 사용률, swap 추이"):
            self.assertTrue(R.first(ops(q)).startswith("esx08.rainbow.lab CPU 사용률"), q)
        self.assertIn("CPU 사용률 추이", R.first(ops("VM cpu percent trend")))

    def test_the_vague_words_keep_the_default(self):
        for q in ("esx08 추이", "esx08 usage 추이", "esx08 부하 추이", "esx08 performance trend"):
            self.assertTrue(str(SVC._detect_stat_key(q)).startswith("cpu|"), q)


class TestAnEnglishPeriod(unittest.TestCase):
    def test_it_is_a_series(self):
        for q, since in (("esx08 CPU last 7 days", "2026-10-20 13:00"), ("esx08 CPU past 24 hours", "2026-10-26 13:00"), ("esx08 memory yesterday", "2026-10-26 00:00")):
            first = R.first(ops(q))
            self.assertTrue(first.startswith("esx08.rainbow.lab"), first)
            self.assertIn("기간(period) " + since, first)

    def test_a_word_not_known_leaves_the_answer_as_it_was(self):
        """The filter knows "weekdays", not "except friday": the Fridays went into the answer without a word."""
        for q in ("esx08 cpu usage last 14 days weekdays except friday", "esx08 CPU usage not last 7 days", "esx08 CPU usage last 7 days between 9 and 18"):
            self.assertEqual(ops(q).get("error"), "no_match", q)


if __name__ == "__main__":
    unittest.main()
