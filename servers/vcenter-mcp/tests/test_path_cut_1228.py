"""KB 313416 (where a CNS volume's files lie) is not the page for "스토리지 경로 끊김" (158, 2026-12-28, sweep question 453)."""
from __future__ import annotations

import unittest

from vcenter_mcp.kb import KnowledgeBase, Section


class Ranked(KnowledgeBase):
    """The order the lab's documents came in."""

    def _ranked(self, request, limit=3, drop=()):
        self.asked = limit
        return [(Section(kb_id=k, title="", heading="", text="", source=""), 9.0 - n) for n, k in
                enumerate(["kb-313416", "kb-318850", "kb-313416", "kb-318850", "kb-317689"])][:limit]


def ids(q, **more):
    return [s.kb_id for s, _ in Ranked("").search(q, **more)]


class TestPathCut(unittest.TestCase):

    def test_that_page_is_left_out_of_those_sentences(self):
        for q in ("스토리지 경로 끊김", "스토리지경로 끊어짐", " 스토리지 경로가 끊겼어? ", "스토리지 경로 단절"):
            with self.subTest(q):
                self.assertEqual(ids(q), ["kb-318850", "kb-318850", "kb-317689"])
        self.assertEqual(ids("스토리지 경로 끊김", limit=1), ["kb-318850"])

    def test_every_other_sentence_has_the_ranking_as_it_is(self):
        for q in ("CNS 볼륨 경로", "CNS 스토리지 경로 끊김", "스토리지 경로 끊김 방지", "스토리지 경로 하나 죽으면 어떤 영향", "데이터스토어 경로 끊김",
                  "스토리지 경로 끊김 KB 313416", "스토리지 경로", "네트워크 끊김", "", None):
            with self.subTest(q):
                self.assertEqual(ids(q), ["kb-313416", "kb-318850", "kb-313416"])


if __name__ == "__main__":
    unittest.main()
