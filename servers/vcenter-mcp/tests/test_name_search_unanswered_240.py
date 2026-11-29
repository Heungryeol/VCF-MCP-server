"""#240 cause 1: the name-search verdict was read back from its own Korean sentence.

`name_search_headline` returned only a sentence, and the caller decided the once-key and the later-page tail by
looking for "거르지 못했습니다" in it and splitting at " 로는" -- the shape of a sentence standing in for a fact,
the pattern #240 counted behind four repeats of the same defect. The verdict (which subjects the table could not
filter by) is now data, `name_search_unanswered`, and the sentence is made from it. These tests pin the answers
as they were before the change (written and run green on main first), so the change is a pure refactor.
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from test_sweep_1103 import build_global                                      # noqa: E402
from vcenter_mcp.tools import name_search_headline, name_search_unanswered, slim_result   # noqa: E402


class TestTheAnswersStayTheSame(unittest.TestCase):
    def setUp(self):
        self.svc = build_global()

    def head(self, q, **kw):
        out = slim_result(asyncio.run(self.svc.query(request=q, limit=kw.pop("limit", 5), **kw)))
        return out.get("headline") or ""

    def test_two_subjects_on_the_first_page_and_the_tail_of_the_next(self):
        self.assertEqual(self.head("메모리 64GB CPU 8개 포함 VM 목록"),
                         '메모리 · CPU 로는 거르지 못했습니다 — 아래는 거르지 않은 VM 188대입니다. '
                         '이름으로 찾으려면 "이름에 <찾을 말> 들어간 VM 보여줘" 로 물어봐 주세요.')
        later = self.head("나머지 보여줘")
        self.assertTrue(later.endswith(" (메모리 · CPU 로 거르지 않은 목록입니다.)"), later)
        self.assertIn("번째", later)

    def test_the_name_hint_is_said_once_but_a_new_unfiltered_sentence_still_speaks(self):
        first = self.head("이름 들어간 VM 보여줘")
        self.assertTrue(first.startswith("문장에서 찾을 이름을 뽑지 못해 거르지 않은 VM 188대"), first)
        self.assertEqual(self.head("이름 들어간 VM 보여줘"), "전체 188대 중 5대를 표시합니다.")
        self.assertIn("게스트 OS 로는 거르지 못했습니다", self.head("Windows 포함 VM 보여줘"))
        self.assertNotIn("거르지 못했습니다", self.head("Windows 포함 VM 보여줘"))


class TestTheVerdictIsData(unittest.TestCase):
    VMS = [{"name": "vm1", "전원": "poweredOn"}]
    VMS_RP = [{"name": "vm1", "resource_pool": "rp1"}]

    def test_the_subjects_no_column_carries(self):
        self.assertEqual(name_search_unanswered(self.VMS, "메모리 64GB CPU 8개 포함 VM 목록"), ["메모리", "CPU"])
        self.assertEqual(name_search_unanswered(self.VMS, "Windows 포함 VM 보여줘"), ["게스트 OS"])

    def test_nothing_when_a_column_answers_or_a_name_is_searched(self):
        self.assertEqual(name_search_unanswered(self.VMS_RP, "리소스풀에 포함된 VM 보여줘"), [])
        self.assertEqual(name_search_unanswered(self.VMS, "bvx 들어간 이름 보여줘"), [])
        self.assertEqual(name_search_unanswered(self.VMS, "이름 들어간 VM 보여줘"), [])

    def test_the_headline_is_made_from_the_verdict(self):
        for q in ("메모리 64GB CPU 8개 포함 VM 목록", "Windows 포함 VM 보여줘", "리소스풀에 포함된 VM 보여줘",
                  "이름 들어간 VM 보여줘", "bvx 들어간 이름 보여줘"):
            for rows in (self.VMS, self.VMS_RP):
                miss, line = name_search_unanswered(rows, q), name_search_headline(rows, q)
                self.assertEqual(bool(miss), "거르지 못했습니다" in line, q)
                if miss:
                    self.assertTrue(line.startswith(" · ".join(miss) + " 로는 거르지 못했습니다"), q)


if __name__ == "__main__":
    unittest.main()
