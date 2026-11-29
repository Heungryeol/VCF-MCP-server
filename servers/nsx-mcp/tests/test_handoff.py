"""'나머지 보여줘' reaches the server that answered last, whichever the
model calls.

Two servers on one agent: after an NSX document answer the model called
vcenter_query with "나머지 보여줘" (no chat history, so it could not know),
and even told to call "the tool that answered last" it asked the user which
that was (2026-10-07). With MCP_HANDOFF_DIR both servers note their answers
in one directory, and the one that did not answer last hands the sentence
over -- so any first guess works.
"""
import asyncio
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                            # noqa: E402
from nsx_mcp.config import Config                             # noqa: E402
from nsx_mcp.handoff import Handoff                           # noqa: E402
from nsx_mcp.spec_index import ApiIndex                       # noqa: E402
from nsx_mcp.tools import ToolService, slim_result            # noqa: E402


class TestHandoff(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                     lean_tools=True, read_only=True, spec_source="/nonexistent",
                     handoff_dir=self.dir)
        self.svc = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())
        # The other server, as far as the directory is concerned.
        self.vcenter = Handoff(self.dir, "vcenter", "vcenter_query")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_an_answer_is_noted_and_the_rest_stays_here(self):
        out = self._ask("세그먼트 목록 보여줘")
        self.assertTrue(out.get("ok"))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "last-nsx.json")))
        self.assertEqual(self.vcenter.other_answered_later(), "nsx_query")
        rest = self._ask("나머지 보여줘")
        self.assertNotIn("redirect", rest)
        self.assertEqual(rest["used"]["query"], "segments", rest)

    def test_the_rest_is_handed_over_when_vcenter_answered_later(self):
        self._ask("세그먼트 목록 보여줘")
        import time; time.sleep(0.01)
        self.vcenter.note_answer()                 # vCenter answered after us
        rest = self._ask("나머지 보여줘")
        self.assertEqual(rest.get("redirect"), "other_tool", rest)
        self.assertIn("vcenter_query", rest["note"])
        self.assertEqual(rest.get("data"), [])

    def test_a_hand_off_is_not_an_answer(self):
        self._ask("세그먼트 목록 보여줘")
        import time; time.sleep(0.01)
        self.vcenter.note_answer()
        before = os.path.getmtime(os.path.join(self.dir, "last-nsx.json"))
        self._ask("나머지 보여줘")                  # handed over: must not re-note
        self.assertEqual(os.path.getmtime(os.path.join(self.dir, "last-nsx.json")), before)

    def test_off_without_the_directory(self):
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                     lean_tools=True, read_only=True, spec_source="/nonexistent")
        svc = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())
        self.assertFalse(svc.handoff.enabled)
        out = slim_result(asyncio.run(svc.query(request="세그먼트 목록 보여줘", limit=15)))
        self.assertTrue(out.get("ok"))
        self.assertEqual(os.listdir(self.dir), [])

    def test_the_note_is_readable_by_the_other_user_under_umask_0077(self):
        # The units run with UMask=0077; the note came out 0600 and the
        # other server, another user, could not read it (2026-10-07).
        old = os.umask(0o077)
        try:
            self._ask("세그먼트 목록 보여줘")
        finally:
            os.umask(old)
        mode = os.stat(os.path.join(self.dir, "last-nsx.json")).st_mode & 0o777
        self.assertEqual(mode & 0o044, 0o044, oct(mode))

    def test_a_hand_off_carries_no_printable_reply(self):
        # Given a `suggested_reply`, the model printed it instead of calling
        # the other tool. With nothing to print it has to call.
        self._ask("세그먼트 목록 보여줘")
        import time; time.sleep(0.01)
        self.vcenter.note_answer()
        rest = self._ask("나머지 보여줘")
        self.assertEqual(rest.get("redirect"), "other_tool", rest)
        self.assertNotIn("suggested_reply", rest)
        self.assertIn("vcenter_query", rest["note"])



class TestKbNumberHandoff(unittest.TestCase):
    """Mirror of vcenter's: an article asked by number that this server does
    not hold goes to vcenter_query once, and a miss vcenter already reported
    is answered "not found" here (2026-10-12)."""

    def setUp(self):
        from test_kb_bridge import _tar
        self.dir = tempfile.mkdtemp()
        self.kbdir = tempfile.mkdtemp()
        _tar(self.kbdir)
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                     lean_tools=True, read_only=True, spec_source="/nonexistent",
                     handoff_dir=self.dir, kb_source=self.kbdir, kb_min_score=0.5)
        self.svc = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())
        self.assertTrue(self.svc.kb.available())
        self.vcenter = Handoff(self.dir, "vcenter", "vcenter_query")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)
        shutil.rmtree(self.kbdir, ignore_errors=True)

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_an_article_this_server_lacks_is_handed_to_vcenter_once(self):
        out = self._ask("KB 318352 보여줘")
        self.assertEqual(out.get("redirect"), "other_tool", out)
        self.assertIn("vcenter_query", out.get("note", ""))
        self.assertNotIn("suggested_reply", out)
        self.assertTrue(self.vcenter.other_missed("318352"))

    def test_a_miss_vcenter_already_reported_is_not_bounced_back(self):
        self.vcenter.note_kb_miss("318352")
        out = self._ask("KB 318352 보여줘")
        self.assertNotIn("redirect", out)
        self.assertEqual(out.get("headline"), "문서에서 해당 내용을 찾지 못했습니다.")

    def test_a_loaded_article_is_answered_here(self):
        out = self._ask("KB 324194 보여줘")
        self.assertEqual(out.get("source"), "kb", out)
        self.assertNotIn("redirect", out)


if __name__ == "__main__":
    unittest.main()
