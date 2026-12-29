"""#1170 Q-5 on the NSX bundle: the same kb.py rules, where the article of one of them is and another's is not.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_doc_choice_1170
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from nsx_mcp import kb                                    # noqa: E402

REAL = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "kb", "nsx"))


@unittest.skipUnless(os.path.isdir(REAL) and any(n.startswith("nsx-kb") for n in os.listdir(REAL)), "no document bundle here")
class TestOnTheNsxBundle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kb = kb.KnowledgeBase(source=REAL).load()

    def first(self, question):
        return self.kb.search(question, limit=1)[0][0]

    def test_a_flapping_session_is_its_article(self):
        for q in ("BGP 세션이 계속 flap 해", "BGP flap 원인"):
            self.assertIn("troubleshooting BGP session flaps", self.first(q).title, q)
        for q in ("포트 flapping 해결 방법", "TEP 터널이 계속 flap 해"):
            self.assertNotIn("BGP session flaps", self.first(q).title, q)

    def test_one_encryption_question_is_one_page(self):
        for q, page in (("VM 암호화 방법", "p.8846"), ("VM 암호화 방법 알려줘", "p.8846"), ("VM 암호화 해제 방법", "p.8847")):   # #1185 review P3
            self.assertIn(page, self.kb.answer(q, lean=True)["headline"], q)

    def test_no_gateway_deletion_page(self):
        for q in ("게이트웨이 삭제 방법", "T1 게이트웨이 삭제 방법"):
            head = self.kb.answer(q, lean=True)["headline"]
            self.assertTrue(head.startswith(kb.NOT_FOUND["headline"]), head)
            self.assertIn("Remove NSX Edge Nodes from an Edge Cluster", head)
            self.assertIn("게이트웨이 삭제 절차는 아닙니다", head)
            self.assertIn("쪽 제목에서 찾지 못했습니다", head)
            self.assertNotIn("없습니다", head)

    def test_how_a_segment_is_deleted(self):
        out = self.kb.answer("세그먼트 삭제 방법", lean=True, max_chars=2000)
        self.assertIn("p.3157", out["headline"])
        self.assertIn("자식·부모 세그먼트를 쓰는 경우", out["lead"])
        self.assertIn("Workflow to delete a parent segment", out["data"][0]["excerpt"])
        self.assertIn("KB 369037 보여줘", out["next"])                # the stale segment in vCenter's inventory
        # "나머지 보여줘" reads on behind the steps, and does not say the document has ended.
        self.assertEqual(out["next"][0], "나머지 보여줘")
        rest = self.kb.continue_from(dict(out["_continue"]), lean=True, max_chars=2000)
        self.assertIn("p.3157", rest["headline"])
        self.assertIn("segment-connection-binding-maps", str(rest["data"]))
        self.assertLessEqual(kb._wire({k: v for k, v in out.items() if not k.startswith("_")}), 2000)

    def test_a_best_practice_page_is_not_said_to_be_missing(self):
        for q, page in (("alerts tuning best practice", "p.4639"), ("encrypted VMs best practice", "p.8850")):
            self.assertIn(page, self.kb.answer(q, lean=True)["headline"], q)

    def test_the_peers_said_to_flap_keep_their_table(self):
        # QA D-8: the flap words found the article, and its title took the sentence from the table.
        import asyncio
        import demo_dryrun
        from nsx_mcp.config import Config
        from nsx_mcp.spec_index import ApiIndex
        from nsx_mcp.tools import ToolService
        svc = ToolService(Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2000, lean_tools=True, read_only=True,
                                 spec_source="/nonexistent", kb_source=REAL, kb_response_chars=2400), ApiIndex(), demo_dryrun.FakeNsx())
        for q in ("BGP 피어 플래핑", "BGP 피어 flapping", "BGP 네이버 플래핑", "BGP 피어가 자꾸 플래핑돼"):
            out = asyncio.run(svc.query(q))
            self.assertEqual(out["used"].get("query"), "bgp_neighbors", q)
            self.assertEqual(out["next"][0], "KB 322408 보여줘", q)
        for q in ("BGP 세션이 계속 flap 해", "BGP flap 원인", "BGP 피어 플래핑 해결 방법"):
            self.assertIn("KB 322408", asyncio.run(svc.query(q))["headline"], q)

    def test_without_the_power_on_article_the_sentence_is_searched_as_typed(self):
        # The words of KB 323188, which only vCenter's bundle has, found the API books' sample code here.
        self.assertFalse(self.kb._holds_power_on_failures())
        q = "VM 이 재시작하지 않을 때 방법"
        typed = [(s.heading, score) for s, score in self.kb.search(q)]
        with mock.patch.object(kb, "_VM_NOT_UP", kb.re.compile(r"(?!)")):
            self.assertEqual(typed, [(s.heading, score) for s, score in self.kb.search(q)])


if __name__ == "__main__":
    unittest.main()
