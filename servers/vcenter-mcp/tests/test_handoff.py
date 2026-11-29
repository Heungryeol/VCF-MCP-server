"""'나머지 보여줘' reaches the server that answered last (see nsx-mcp's
test_handoff.py for the story). Here: vcenter hands over when nsx answered
later, and notes its own answers."""
import asyncio
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                            # noqa: E402
from vcenter_mcp.config import Config                         # noqa: E402
from vcenter_mcp.handoff import Handoff                       # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                   # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result        # noqa: E402


class TestHandoff(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        demo_dryrun.build(2800)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800,
                     enable_vim=True, lean_tools=True, turn_memory="global", handoff_dir=self.dir)
        self.svc = ToolService(cfg, index, demo_dryrun.Rest())
        self.svc.vim = demo_dryrun.Vim()
        self.nsx = Handoff(self.dir, "nsx", "nsx_query")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_answers_are_noted(self):
        out = self._ask("VM 목록 보여줘")
        self.assertTrue(out.get("ok"))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "last-vcenter.json")))
        self.assertEqual(self.nsx.other_answered_later(), "vcenter_query")

    def test_the_rest_is_handed_over_when_nsx_answered_later(self):
        self._ask("VM 목록 보여줘")
        time.sleep(0.01)
        self.nsx.note_answer()
        rest = self._ask("나머지 보여줘")
        self.assertEqual(rest.get("redirect"), "other_tool", rest)
        self.assertIn("nsx_query", rest["note"])

    def test_the_rest_stays_here_when_this_server_answered_last(self):
        self._ask("VM 목록 보여줘")
        rest = self._ask("나머지 보여줘")
        self.assertNotIn("redirect", rest)
        self.assertTrue(rest.get("ok"), rest)

    def test_the_note_is_readable_by_the_other_user_under_umask_0077(self):
        # The units run with UMask=0077; the note came out 0600 and the
        # other server, another user, could not read it (2026-10-07).
        old = os.umask(0o077)
        try:
            self._ask("VM 목록 보여줘")
        finally:
            os.umask(old)
        mode = os.stat(os.path.join(self.dir, "last-vcenter.json")).st_mode & 0o777
        self.assertEqual(mode & 0o044, 0o044, oct(mode))

    def test_a_hand_off_carries_no_printable_reply(self):
        # Given a `suggested_reply`, the model printed it instead of calling
        # the other tool. With nothing to print it has to call.
        self._ask("VM 목록 보여줘")
        import time; time.sleep(0.01)
        self.nsx.note_answer()
        rest = self._ask("나머지 보여줘")
        self.assertEqual(rest.get("redirect"), "other_tool", rest)
        self.assertNotIn("suggested_reply", rest)
        self.assertIn("nsx_query", rest["note"])



class TestKbNumberHandoff(unittest.TestCase):
    """"KB 456648" (an NSX article) went to vcenter_query and the user saw
    "찾지 못했습니다" although nsx_query holds it (2026-10-12)."""

    def setUp(self):
        from test_kb import build_tar
        self.dir = tempfile.mkdtemp()
        self.kbdir = tempfile.mkdtemp()
        build_tar(self.kbdir)
        demo_dryrun.build(2800)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800,
                     enable_vim=True, lean_tools=True, turn_memory="global",
                     handoff_dir=self.dir, kb_source=self.kbdir, kb_min_score=0.5)
        self.svc = ToolService(cfg, index, demo_dryrun.Rest())
        self.svc.vim = demo_dryrun.Vim()
        self.assertTrue(self.svc.kb.available())
        self.nsx = Handoff(self.dir, "nsx", "nsx_query")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)
        shutil.rmtree(self.kbdir, ignore_errors=True)

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_an_article_this_server_lacks_is_handed_to_nsx_once(self):
        out = self._ask("KB 456648")
        self.assertEqual(out.get("redirect"), "other_tool", out)
        self.assertIn("nsx_query", out.get("note", ""))
        self.assertNotIn("suggested_reply", out)
        self.assertTrue(self.nsx.other_missed("456648"))      # the note the other server reads

    def test_a_miss_the_other_server_already_reported_is_not_bounced_back(self):
        self.nsx.note_kb_miss("456648")
        out = self._ask("KB 456648")
        self.assertNotIn("redirect", out)
        self.assertEqual(out.get("headline"), "문서에서 해당 내용을 찾지 못했습니다.")

    def test_a_loaded_article_is_answered_here(self):
        out = self._ask("KB 2150152 보여줘")
        self.assertEqual(out.get("source"), "kb", out)
        self.assertNotIn("redirect", out)

    def test_a_sentence_without_a_number_is_not_handed_over(self):
        out = self._ask("존재하지 않는 절차를 알려줘")
        self.assertNotIn("redirect", out)


if __name__ == "__main__":
    unittest.main()
