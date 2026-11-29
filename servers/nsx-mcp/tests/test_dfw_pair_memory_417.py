"""#417 (second part): "DFW 룰 확인해줘" right after "web-01 과 db-01 통신 ..." forgot the two VMs.

The user asked about two VMs, then said only "DFW 룰 확인해줘" -- and got the first policy's rules. NsxQuery now keeps
the two VMs the last dfw_between read (for turn_memory_ttl seconds) and a sentence that is nothing but the rules
question reads them again. Any other subject, a list word, a policy name or a VM name leaves the sentence alone.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_dfw_pair_memory_417
"""
from __future__ import annotations

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
import test_dfw_between as T                              # noqa: E402

PAIR = "web-01 과 db-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘"
BARE = ("DFW 룰 확인해줘", "DFW 룰 확인해줘.", "DFW 규칙 확인해줘", "방화벽 룰 보여줘", "그럼 DFW 룰 확인해줘",
        "그 두 VM 의 DFW 룰 확인해줘", "룰 확인해줘")
PREFIX = "직전에 물으신 두 VM 기준입니다"


def fresh():
    return T.service(demo_dryrun.FakeNsx())


def used(svc, sentence):
    return T.ask(svc, sentence)


class TestTheTwoVmsAreKept(unittest.TestCase):

    def test_a_bare_rules_question_reads_the_same_two_vms(self):
        for s in BARE:
            with self.subTest(s=s):
                svc = fresh()
                used(svc, PAIR)
                out = used(svc, s)
                self.assertEqual(out["used"]["query"], "dfw_between", out)
                self.assertTrue(out["headline"].startswith(PREFIX), out["headline"])
                self.assertIn("'web-01' 와 'db-01'", out["headline"])

    def test_the_answer_is_the_one_the_two_names_would_give(self):
        svc = fresh()
        first = used(svc, PAIR)
        again = used(svc, "DFW 룰 확인해줘")
        self.assertEqual(first["data"]["table"], again["data"]["table"])

    def test_the_question_asked_with_no_two_vms_before_it_is_unchanged(self):
        for s in BARE[:4]:
            with self.subTest(s=s):
                out = used(fresh(), s)
                self.assertNotEqual(out["used"]["query"], "dfw_between")
                self.assertNotIn(PREFIX, out["headline"])

    def test_it_is_kept_for_the_turn_memory_time_only(self):
        svc = fresh()
        used(svc, PAIR)
        svc.nsx._pair_at = time.time() - float(svc.nsx.config.turn_memory_ttl) - 5
        self.assertNotEqual(used(svc, "DFW 룰 확인해줘")["used"]["query"], "dfw_between")

    def test_vms_nsx_does_not_know_are_not_kept(self):
        svc = fresh()
        used(svc, "sc-fill01 VM 과 sc-mig01 VM 통신에 문제가 있는지 확인해봐")
        self.assertNotEqual(used(svc, "DFW 룰 확인해줘")["used"]["query"], "dfw_between")

    def test_a_new_pair_replaces_the_old_one(self):
        svc = fresh()
        used(svc, PAIR)
        used(svc, "web-02 와 app-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        out = used(svc, "DFW 룰 확인해줘")
        self.assertEqual(out["used"]["query"], "dfw_between")
        self.assertIn("'web-02' 와 'app-01'", out["headline"])


class TestOtherSentencesKeepTheirRoute(unittest.TestCase):

    def test_a_list_a_name_or_a_policy_is_not_a_bare_question(self):
        for s in ("분산 방화벽 정책 목록 보여줘", "DFW 룰 전체 보여줘", "Default Layer3 Section 정책의 룰 확인해줘",
                  "web-02 DFW 룰 확인해줘", "DFW 룰 확인해줘 정책 이름도 같이"):
            with self.subTest(s=s):
                svc = fresh()
                used(svc, PAIR)
                self.assertNotIn(PREFIX, used(svc, s)["headline"])

    def test_another_subject_in_between_ends_it(self):
        svc = fresh()
        used(svc, PAIR)
        used(svc, "분산 방화벽 정책 목록 보여줘")
        out = used(svc, "DFW 룰 확인해줘")
        self.assertNotEqual(out["used"]["query"], "dfw_between")

    def test_a_name_argument_is_left_alone(self):
        svc = fresh()
        used(svc, PAIR)
        from nsx_mcp.tools import slim_result
        import asyncio
        out = slim_result(asyncio.run(svc.query(request="DFW 룰 확인해줘", name="Default Layer3 Section", limit=50)))
        self.assertNotIn(PREFIX, out["headline"])


if __name__ == "__main__":
    unittest.main()
