"""Admin QA of #428 (PR #428, admin): two things the first fix left.

  1. "sc-fill01 과 sc-mig01 ping 이 안 돼" went to dfw_between in routing but, with the documents loaded, still opened a
     document ("VCF 9.1 문서 p.2156 · Stretched vSAN Storage Model"): "안 돼" is a trouble word, and a trouble sentence
     the knowledge base can answer is answered by it before the route is looked at. The unit tests ran on a service with no
     knowledge base and never saw it. Two VMs said not to talk are now asked for the rules between them whatever the
     trouble word; a why or a fix ("이유", "해결 방법") is still a document question.
  2. "seg-test 와 seg-web 통신이 안 돼" read as two VMs. A segment-shaped name (seg-…, segment-…) is a segment, not a
     VM, like a host-, cluster- or switch-shaped one.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_two_names_talk_428_review
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp.config import Config                         # noqa: E402
from nsx_mcp.routes import match_route, two_vms_ask_rules  # noqa: E402
from nsx_mcp.spec_index import ApiIndex                   # noqa: E402
from nsx_mcp.tools import ToolService, slim_result        # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
KBDIR = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "nsx"))


@unittest.skipUnless(os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR)),
                     "kb/nsx bundle not in this checkout")
class TestTwoVmsThatCannotTalkWithTheDocumentsLoaded(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._saved = os.environ.get("NSX_KB_CACHE")
        os.environ["NSX_KB_CACHE"] = os.path.join(cls._tmp.name, "kb.json")
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800, lean_tools=True,
                     read_only=True, spec_source="/nonexistent", kb_source=KBDIR, kb_response_chars=2400)
        cls.svc = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())

    @classmethod
    def tearDownClass(cls):
        if cls._saved is None:
            os.environ.pop("NSX_KB_CACHE", None)
        else:
            os.environ["NSX_KB_CACHE"] = cls._saved
        cls._tmp.cleanup()

    def ask(self, question):
        self.svc._kb_article = ""
        return slim_result(asyncio.run(self.svc.query(request=question, limit=15)))

    def test_ping_that_does_not_work_is_the_rules_between_the_two(self):
        # Before: "VCF 9.1 문서 p.2156 · Stretched vSAN Storage Model".
        for q in ("sc-fill01 과 sc-mig01 ping 이 안 돼",
                  "sc-fill01 VM 과 sc-mig01 VM ping 이 안 돼",
                  "sc-fill01 과 sc-mig01 통신이 안 돼",
                  "web-01 과 db-01 접속이 안 돼"):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertEqual((out.get("used") or {}).get("query"), "dfw_between", out.get("headline"))

    def test_a_fix_asked_for_is_still_a_document(self):
        for q in ("sc-fill01 과 sc-mig01 통신 안 될 때 해결 방법", "sc-fill01 과 sc-mig01 ping 이 안 돼 해결 방법"):
            with self.subTest(q=q):
                self.assertFalse(two_vms_ask_rules(q), q)
                out = self.ask(q)
                self.assertNotEqual((out.get("used") or {}).get("query"), "dfw_between", out.get("headline"))

    def test_hosts_with_trouble_words_are_not_pulled_to_the_rules(self):
        for q in ("esx08 과 esx09 ping 이 안 돼", "sc-fill01 통신 문제가 있어"):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertNotEqual((out.get("used") or {}).get("query"), "dfw_between", out.get("headline"))


class TestASegmentIsNotAVm(unittest.TestCase):

    def test_segment_shaped_names_are_not_two_vms(self):
        for q in ("seg-test 와 seg-web 통신이 안 돼", "seg-web 과 seg-db 통신 확인해줘",
                  "segment-a 와 segment-b 핑 안 돼"):
            with self.subTest(q=q):
                route = match_route(q)
                self.assertNotEqual(route.key if route else None, "dfw_between", q)

    def test_vm_names_with_the_same_letters_inside_still_are(self):
        for q in ("sc-fill01 과 sc-mig01 ping 이 안 돼", "segal-01 과 segdb-01 통신 확인해줘"):
            with self.subTest(q=q):
                route = match_route(q)
                self.assertEqual(route.key if route else None, "dfw_between", q)

    def test_with_the_word_vm_the_names_are_vms(self):
        route = match_route("seg-test VM 과 seg-web VM 통신 확인해줘")
        self.assertEqual(route.key if route else None, "dfw_between")


if __name__ == "__main__":
    unittest.main()
