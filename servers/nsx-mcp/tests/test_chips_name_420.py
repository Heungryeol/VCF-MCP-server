"""#420: "DFW 룰 확인해줘" ended with the chips "Default Layer2 Section 규칙 보여줘", "Default Malicious IP Block Rules
규칙 보여줘" and "sc-showcase 규칙 보여줘" -- the first three policies NSX holds, whatever was asked, and one was a
showcase object (159, 2026-11-10).

A chip is a sentence the user may send next. A name is in one only when the user said it or the answer's table shows it.
When the question has no name, the names are in `candidates` (the model reads them) and the one chip is the list.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_chips_name_420
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
import test_dfw_between as T                              # noqa: E402

POLICIES = ("infra-policy", "app-3tier", "Default Layer3 Section")


def ask(sentence):
    return T.ask(T.service(demo_dryrun.FakeNsx()), sentence)


def chips_name_none_of(test, out, names):
    for chip in out.get("next") or []:
        for n in names:
            test.assertNotIn(n, chip, out.get("next"))


class TestAQuestionWithoutANameOffersTheList(unittest.TestCase):

    def test_rules_without_a_policy_name(self):
        out = ask("방화벽 규칙 보여줘")
        self.assertIn("어느 정책", out["headline"])
        self.assertEqual(out["next"][0], "분산 방화벽 정책 목록 보여줘")
        chips_name_none_of(self, out, POLICIES)
        self.assertFalse([c for c in out["next"] if c.endswith("규칙 보여줘")], out["next"])

    def test_the_names_are_still_there_for_the_model(self):
        out = ask("방화벽 규칙 보여줘")
        for n in POLICIES:
            self.assertIn(n, out["candidates"])

    def test_a_showcase_policy_is_never_a_chip(self):
        svc = T.service(demo_dryrun.FakeNsx())
        policies = [{"id": "p-1", "display_name": "sc-showcase", "category": "Application", "sequence_number": 1}]

        async def get_all(path, *a, **k):
            if path.endswith("/security-policies"):
                return policies
            return []
        svc.nsx.get_all = get_all
        out = T.ask(svc, "방화벽 규칙 보여줘")
        self.assertIn("sc-showcase", out["candidates"])
        chips_name_none_of(self, out, ("sc-showcase",))


class TestANameTheUserSaidStaysAChip(unittest.TestCase):

    def test_a_policy_that_does_not_exist_says_so_and_offers_the_list(self):
        out = ask("no-such-policy 정책의 규칙 보여줘")
        self.assertIn("없습니다", out["headline"])
        self.assertEqual(out["next"][0], "분산 방화벽 정책 목록 보여줘")
        chips_name_none_of(self, out, POLICIES)

    def test_an_unknown_edge_cluster_offers_the_list_not_two_names(self):
        out = ask("EC-99 엣지 클러스터는 어떤 노드로 구성돼 있어?")
        self.assertIn("없습니다", out["headline"])
        self.assertIn("edge-cluster-01", out["candidates"])
        self.assertEqual(out["next"][0], "엣지 클러스터 목록 보여줘")
        chips_name_none_of(self, out, ("edge-cluster-01",))

    def test_the_rules_of_a_named_policy_are_unchanged(self):
        out = ask("app-3tier 정책의 규칙 보여줘")
        self.assertTrue(out["headline"].startswith("app-3tier 정책의 규칙 4개"), out["headline"])


if __name__ == "__main__":
    unittest.main()
