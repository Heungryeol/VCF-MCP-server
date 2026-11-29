"""제안 질문: 지어내지 않고, 행·열보다 뒤로 물러난다."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import suggest                              # noqa: E402


class TestItNeverInvents(unittest.TestCase):
    def test_a_table_with_nothing_to_offer_gets_nothing(self):
        self.assertEqual(suggest.for_rows(columns=["name"]), [])

    def test_an_unknown_column_is_not_turned_into_a_question(self):
        self.assertEqual(suggest.for_rows(columns=["weird_field_x"]), [])

    def test_only_the_fields_the_answer_carries_are_offered(self):
        picked = suggest.for_profile(fields=["name", "hardware_disk"])
        self.assertEqual(picked, ["디스크 목록 보여줘"])

    def test_a_document_with_no_sections_and_no_rest_offers_nothing(self):
        self.assertEqual(suggest.for_document(), [])


class TestWhatItOffers(unittest.TestCase):
    def test_a_list_puts_the_rest_first(self):
        # 목록 답도 꼬리를 하나로 합쳤다. "나머지 N대는 ..." 줄을 따로 두면
        # 모델이 블록을 둘 찍다가 4K 창에서 턴이 죽는다.
        picked = suggest.for_rows(columns=["name", "cpu_count"], has_more=True)
        self.assertEqual(picked[0], "나머지 보여줘")

    def test_a_whole_list_does_not_offer_the_rest(self):
        picked = suggest.for_rows(columns=["name", "cpu_count"], has_more=False)
        self.assertNotIn("나머지 보여줘", picked)

    def test_a_document_puts_the_rest_first_in_the_list(self):
        # 문서 답은 꼬리를 하나로 합쳤다. "이어서 보려면 ..." 줄을 따로 두면
        # 모델이 블록을 둘 찍다가 4K 창에서 턴이 죽는다.
        picked = suggest.for_document(siblings=["Symptoms"], has_more=True)
        self.assertEqual(picked[0], "나머지 보여줘")

    def test_a_document_that_fits_does_not_offer_the_rest(self):
        picked = suggest.for_document(siblings=["Symptoms"], has_more=False)
        self.assertNotIn("나머지 보여줘", picked)

    def test_sibling_sections_become_questions_verbatim(self):
        # 절 이름을 그대로 치면 그 절이 열린다 -- 그래서 그대로 질문이 된다.
        picked = suggest.for_document(siblings=["Replace All Certificates"])
        self.assertIn("Replace All Certificates", picked)

    def test_an_english_question_gets_english_suggestions(self):
        picked = suggest.for_rows(columns=["cpu_count"], has_more=True,
                                  korean=False)
        self.assertTrue(picked)
        self.assertTrue(all(ord(c) < 0x1100 for s in picked for c in s))

    def test_at_most_three(self):
        picked = suggest.for_rows(
            columns=["cpu_count", "memory_size_MiB", "power_state",
                     "connection_state", "type"], has_more=True)
        self.assertLessEqual(len(picked), 3)

    def test_the_whole_offer_stays_small(self):
        picked = suggest.for_document(
            siblings=["a" * 40, "b" * 40, "c" * 40], has_more=True)
        self.assertLessEqual(sum(len(p) for p in picked), suggest.BUDGET)


class TestTheShapeHelpers(unittest.TestCase):
    def test_a_compact_table(self):
        data = {"columns": ["name", "power_state"], "rows": [["a", "ON"]]}
        self.assertEqual(suggest.columns_of(data), ["name", "power_state"])
        self.assertEqual(suggest.row_count_of(data), 1)

    def test_a_list_of_records(self):
        self.assertEqual(suggest.columns_of([{"name": 1, "cpu_count": 2}]),
                         ["name", "cpu_count"])
        self.assertEqual(suggest.row_count_of([{"a": 1}, {"a": 2}]), 2)

    def test_something_it_cannot_read(self):
        self.assertEqual(suggest.columns_of("plain text"), [])
        self.assertEqual(suggest.row_count_of("plain text"), 0)

    def test_korean_is_detected_from_the_question(self):
        self.assertTrue(suggest.wants_korean("VM 목록"))
        self.assertFalse(suggest.wants_korean("list virtual machines"))

    def test_an_empty_offer_adds_no_key(self):
        out = {}
        suggest.attach(out, [])
        self.assertNotIn("next", out)


class TestInventoryAnswersOfferTwo(unittest.TestCase):
    """인벤토리 답에도 이어서 물을 것이 두 개는 나온다.

    열 이름이 답에 실제로 있을 때만 만든다 -- 지어내면 눌렀을 때 답이 없다.
    """

    def test_a_vm_table_offers_two(self):
        picked = suggest.for_rows(
            columns=["name", "cpu_count", "memory_GiB"], has_more=False)
        self.assertGreaterEqual(len(picked), 2, picked)

    def test_a_datastore_table_offers_two(self):
        picked = suggest.for_rows(
            columns=["name", "type", "free_pct", "capacity_GB", "free_GB"],
            has_more=False)
        self.assertGreaterEqual(len(picked), 2, picked)

    def test_a_tools_table_offers_two(self):
        picked = suggest.for_rows(
            columns=["name", "power_state", "tools_status"], has_more=False)
        self.assertGreaterEqual(len(picked), 2, picked)

    def test_columns_we_have_no_question_for_offer_nothing(self):
        self.assertEqual(
            suggest.for_rows(columns=["name", "drs_enabled"], has_more=False), [])

    def test_no_suggestion_repeats(self):
        picked = suggest.for_rows(
            columns=["name", "memory_GiB", "memory_size_MiB", "cpu_count"],
            has_more=False)
        self.assertEqual(len(picked), len(set(picked)), picked)
