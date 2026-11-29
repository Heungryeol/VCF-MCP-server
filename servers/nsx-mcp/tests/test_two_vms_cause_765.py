"""Two named VMs asked for their cause or for the rules between them are the rules between them (#765, 159 11-24).

Admin QA of #795/#796: "VM sc-fill01 과 sc-mig01이 통신이 안돼 원인 파악해줘" sent whole to nsx_query answered a vSAN page
(p.2155; in agent mode the model shortens the sentence and gets dfw_between), and "sc-fill01 과 sc-mig01 사이 방화벽 규칙
보여줘" was asked back "어느 정책의 규칙인지" (security_rules) -- no word for talking, so two_vms_talk said no.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_two_vms_cause_765
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp import routes as R                           # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402


def route_key(question):
    found = R.match_route(question)
    return found.key if found else None


class TestFindTheCause(unittest.TestCase):
    ASKED = ("VM sc-fill01 과 sc-mig01이 통신이 안돼 원인 파악해줘", "sc-fill01 과 sc-mig01 통신 안 되는 원인 분석해줘",
             "sc-fill01 과 sc-mig01 VM 통신이 안 되는 원인을 찾아줘", "web-01 과 db-01 불통 원인 확인해줘")
    # A why, a fix, a plain "what is the cause": still a document question (admin QA of #428), as before.
    DOCUMENTS = ("sc-fill01 과 sc-mig01 통신이 안 되는 이유 알려줘", "sc-fill01 과 sc-mig01 VM 통신이 왜 안돼?",
                 "sc-fill01 과 sc-mig01 VM 통신 원인이 뭐야", "sc-fill01 과 sc-mig01 통신 안 되는 문제 해결 방법",
                 "sc-fill01 과 sc-mig01 통신 복구해줘")

    def test_the_cause_of_two_vms_not_talking_is_the_rules_between_them(self):
        for q in self.ASKED:
            with self.subTest(q=q):
                self.assertEqual(route_key(q), "dfw_between")
                self.assertTrue(R.two_vms_ask_rules(q))

    def test_a_why_or_a_fix_is_still_a_document_question(self):
        for q in self.DOCUMENTS:
            with self.subTest(q=q):
                self.assertFalse(R.two_vms_ask_rules(q))


class TestTheRulesBetween(unittest.TestCase):
    ASKED = ("sc-fill01 과 sc-mig01 사이 방화벽 규칙 보여줘", "VM sc-fill01 과 sc-mig01 사이 규칙", "web-01 과 db-01 간 방화벽 룰 알려줘",
             "web-01 과 db-01 끼리 적용되는 DFW 규칙", "web-01 ↔ db-01 방화벽 규칙")
    # Hosts, segments, a gateway, a policy's own rules, one name: not two VMs.
    NOT = ("esx01 과 esx02 사이 방화벽 규칙", "esx08.rainbow.lab 과 esx09.rainbow.lab 사이 방화벽 규칙",
           "segment-a 과 segment-b 사이 방화벽 규칙", "게이트웨이 사이 방화벽 규칙",
           "Default Malicious IP Block Rules 정책의 규칙 보여줘", "web-01 방화벽 규칙 보여줘",
           "sc-fill01 과 sc-mig01 사이 방화벽 규칙 만드는 방법", "sc-fill01 과 sc-mig01 사이 방화벽 로그 보여줘")

    def test_two_vms_and_a_word_for_the_firewall_read_the_rules_between_them(self):
        for q in self.ASKED:
            with self.subTest(q=q):
                self.assertEqual(route_key(q), "dfw_between")
                self.assertTrue(R.two_vms_ask_rules(q))

    def test_anything_else_stays_where_it_was(self):
        for q in self.NOT:
            with self.subTest(q=q):
                self.assertFalse(R.two_vms_talk(q))
                self.assertNotEqual(route_key(q), "dfw_between")

    def test_the_server_answers_with_the_rules_between_the_two(self):
        svc = demo_dryrun.build(cap=2800)
        for q in ("web-01 과 db-01 사이 방화벽 규칙 보여줘", "web-01 과 db-01이 통신이 안돼 원인 파악해줘"):
            with self.subTest(q=q):
                out = slim_result(asyncio.run(svc.query(request=q, limit=50)))
                self.assertEqual((out.get("used") or {}).get("query"), "dfw_between")
                self.assertIn("규칙 1개", out["headline"])


if __name__ == "__main__":
    unittest.main()
