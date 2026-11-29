"""11-09 전체 점검: 종류 낱말 없이 이름만 말한 용량 질문.

"ks-prod-cl77 남은 용량" 이 없는 클러스터를 말했는데 ks-mgmt-cl01 값으로 답했다(같은 말에 "클러스터" 를 붙이면 #353 대로 0 match).
A cluster name given without the kind word: an unknown one answered another cluster's figures (with 클러스터 it was 0 match, #353).
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import test_usage_runway_346 as U                              # noqa: E402  the lab-shaped fake with one cluster, ks-mgmt-cl01

ask = U.ask


class TestNameWithoutKindWord(unittest.TestCase):
    def test_an_unknown_name_is_zero_match_not_another_clusters_figures(self):
        for q in ("ks-prod-cl77 남은 용량", "ks-prod-cl77 메모리 언제 부족해져?", "ks-prod-cl77 CPU 남은 용량"):
            out = ask(q)
            self.assertEqual(out.get("error"), "not_found", q)
            self.assertIn("'ks-prod-cl77' 이름의 클러스터 0개(0 match)", out["detail"], q)
            self.assertNotIn("ks-mgmt-cl01 남은 용량", out["detail"], q)

    def test_the_same_sentence_with_the_kind_word_is_unchanged(self):
        out = ask("ks-prod-cl77 클러스터 남은 용량")
        self.assertEqual(out.get("error"), "not_found")
        self.assertIn("0 match", out["detail"])

    def test_a_cluster_name_alone_still_answers_for_that_cluster(self):
        out = ask("ks-mgmt-cl01 남은 용량")
        self.assertTrue(out.get("ok"), out)
        self.assertIn("ks-mgmt-cl01 남은 용량", out["reply"])
        out = ask("ks-mgmt-cl01 메모리 언제 부족해져?")
        self.assertIn("ks-mgmt-cl01 메모리(Memory)는", out["reply"])

    def test_a_host_name_is_not_answered_with_a_cluster_and_says_how_to_ask(self):
        out = ask("esx99 메모리 언제 부족해져?")
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertIn("호스트", out["next_step"])
        out = ask("esx08 호스트 메모리 언제 부족해져?")          # with the kind word the host route is as before
        self.assertNotEqual(out.get("error"), "not_found", out)

    def test_sentences_without_any_name_are_as_before(self):
        for q in ("클러스터 남은 용량", "VCF 클러스터 남은 용량", "클러스터 메모리는 언제 부족해져?"):
            out = ask(q)
            self.assertTrue(out.get("ok"), (q, out))


if __name__ == "__main__":
    unittest.main()
