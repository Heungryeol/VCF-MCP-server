"""159 11-24 (the admin's demo screenshot): "esx08 과 esx09 사이 방화벽 규칙 보여줘".

Two names shaped like ESXi hosts, asked as a pair with a firewall-rule word, read the first as a policy: "'esx08' 이름의 정책(은)는
없습니다" -- the first line of an answer that then explained the rest. A distributed firewall rule is enforced at a VM's vNIC, so
there is no rule between two hosts; the pair check (dfw_between) reads VM names and #765 left host-shaped names out on purpose.
The answer now says so in its first line and points at the two ways on. Any other sentence keeps its answer.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_host_pair_rules
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp.query import _host_pair_headline            # noqa: E402
from nsx_mcp.routes import match_route                    # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402


def ask(question, **kw):
    return slim_result(asyncio.run(demo_dryrun.build().query(request=question, limit=15, **kw)))


class TestHostPairRules(unittest.TestCase):

    def test_two_hosts_get_the_guidance_not_a_missing_policy(self):
        for q in ("esx08 과 esx09 사이 방화벽 규칙 보여줘", "esx08 과 esx09 간 방화벽 규칙", "esx08 와 esx09 끼리 DFW 규칙 보여줘",
                  "ks-esx9-01.rainbow.lab 과 ks-esx9-02.rainbow.lab 사이 방화벽 규칙"):
            with self.subTest(q=q):
                self.assertEqual(getattr(match_route(q), "key", None), "security_rules")
                out = ask(q)
                self.assertNotIn("이름의 정책(은)는 없습니다", out["headline"])
                self.assertIn("호스트(인프라) 이름 꼴", out["headline"])
                self.assertIn("호스트 사이의 규칙은 없습니다", out["headline"])
                self.assertIn("사이 방화벽 규칙", out["headline"])

    def test_the_names_are_said(self):
        out = ask("esx08 과 esx09 사이 방화벽 규칙 보여줘")
        self.assertTrue(out["headline"].startswith("'esx08' 와 'esx09' 는"), out["headline"])
        self.assertEqual(out["next"][0], "분산 방화벽 정책 목록 보여줘")

    def test_the_tool_mode_name_is_the_same_answer(self):
        # The model lifts "esx08" into `name` (the screenshot's answer): the same line as with no name.
        text = "esx08 과 esx09 사이 방화벽 규칙 보여줘"
        self.assertEqual(ask(text, name="esx08")["headline"], ask(text)["headline"])

    def test_other_sentences_keep_their_answer(self):
        # One host-shaped name, no pair word, or a pair of VMs (the #765 path): unchanged.
        for q, name in (("esx08 정책의 규칙 보여줘", "esx08"), ("esx08 방화벽 규칙 보여줘", "esx08"),
                        ("datastore1 정책의 규칙", "datastore1")):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(out["headline"], f"'{name}' 이름의 정책(은)는 없습니다.")
        self.assertEqual(_host_pair_headline("web-01 과 db-01 사이 방화벽 규칙", "web-01"), "")
        self.assertEqual(_host_pair_headline("esx08 과 esx09 사이 알림", "esx08"), "")
        self.assertEqual(_host_pair_headline("esx08 과 esx09 사이 방화벽 규칙", "sc-showcase"), "")

    def test_a_named_policy_is_not_touched(self):
        out = ask("sc-showcase 정책의 규칙 보여줘")
        self.assertIn("sc-showcase", out["headline"])
        self.assertNotIn("호스트", out["headline"])


if __name__ == "__main__":
    unittest.main()
