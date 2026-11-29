"""QA #66 E5c (2026-10-24), reproduced offline through the gateway harness.

E5c: "NSX 세그먼트 서브넷 변경 이력", "T1 게이트웨이 IP 변경 이력" answered
today's segment / Tier-1 table as if it were the history. This server never
reads NSX's audit trail, so it says so and points at what it can show.

Also QA on #72 N3, which outlived the remedy-to-document rule (removed before
merge, to be redesigned on search): a failed answer forgets the question
before it.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_qa66_e5
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

import demo_dryrun                                        # noqa: E402
from nsx_mcp.query import asks_change_log                 # noqa: E402
from nsx_mcp.shape import wire_len                        # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402

KBDIR = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "nsx"))

CHANGE_LOG = (
    "NSX 세그먼트 서브넷 변경 이력",
    "T1 게이트웨이 IP 변경 이력",
    "NSX Manager 네트워크 변경 기록",
    "세그먼트 설정 누가 바꿨어?",
    "방화벽 규칙 바뀐 기록 보여줘",
    "Tier-0 BGP 설정 변경 내역",
)


def ask(svc, question):
    out = slim_result(asyncio.run(svc.query(request=question, limit=15)))
    return out


@unittest.skipUnless(os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR)),
                     "kb/nsx bundle not in this checkout")
class TestFollowUpsWithTheDocumentsLoaded(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from nsx_mcp.config import Config
        from nsx_mcp.spec_index import ApiIndex
        from nsx_mcp.tools import ToolService
        cls._cache = tempfile.TemporaryDirectory()
        cls._saved = os.environ.get("NSX_KB_CACHE")
        os.environ["NSX_KB_CACHE"] = os.path.join(cls._cache.name, "kb.json")
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                     lean_tools=True, read_only=True, spec_source="/nonexistent", kb_source=KBDIR,
                     kb_response_chars=2400)
        cls.svc = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())

    @classmethod
    def tearDownClass(cls):
        if cls._saved is None:
            os.environ.pop("NSX_KB_CACHE", None)
        else:
            os.environ["NSX_KB_CACHE"] = cls._saved
        cls._cache.cleanup()

    def test_a_failed_answer_forgets_the_question_before_it(self):
        # QA on #72 N3: a failed answer is the last one for "해결 방법".
        self.assertFalse(ask(self.svc, "엣지 노드 상태 보여줘").get("error"))
        self.assertTrue(ask(self.svc, "NSX 세그먼트 서브넷 변경 이력").get("error"))
        self.assertEqual(ask(self.svc, "해결 방법").get("error"), "no_previous_question")


class TestChangeHistoryIsSaidNotFaked(unittest.TestCase):

    def test_which_sentences_are_change_history(self):
        for q in CHANGE_LOG:
            self.assertTrue(asks_change_log(q), q)
        # Release notes, a how-to, and plain lists are not.
        for q in ("NSX 9.1 변경 내역", "NSX 4.2.1 변경사항", "NSX 감사 로그 확인 방법",
                  "세그먼트 목록 보여줘", "T1 게이트웨이 목록", "세그먼트 서브넷 보여줘",
                  # An ESXi host's change is not NSX's to point at (gwharness nsx #94).
                  "esx08 vmk IP 누가 바꿨어?"):
            self.assertFalse(asks_change_log(q), q)

    def test_change_history_says_this_server_does_not_read_it(self):
        svc = demo_dryrun.build(2800)
        for q in CHANGE_LOG:
            out = ask(svc, q)
            self.assertEqual(out.get("error"), "not_available_yet", q)
            self.assertEqual(out.get("topic"), "change-history", q)
            self.assertNotIn("table", str(out.get("data")), q)
            reply = out.get("suggested_reply", "")
            self.assertIn("변경 이력", reply, q)
            self.assertIn("VCF Operations for Logs", reply, q)
            # No owner/redirect: the gateway must not hand this to logs_query (M3).
            self.assertNotIn("owner", out, q)
            self.assertNotIn("redirect", out, q)

    def test_change_history_fits_the_small_cap(self):
        out = ask(demo_dryrun.build(1000), "NSX 세그먼트 서브넷 변경 이력")
        self.assertLessEqual(wire_len(out), 1000)

    def test_the_lists_themselves_are_unchanged(self):
        svc = demo_dryrun.build(2800)
        self.assertEqual(ask(svc, "세그먼트 목록 보여줘")["used"]["query"], "segments")
        self.assertEqual(ask(svc, "T1 게이트웨이 목록")["used"]["query"], "tier1s")


if __name__ == "__main__":
    unittest.main()
