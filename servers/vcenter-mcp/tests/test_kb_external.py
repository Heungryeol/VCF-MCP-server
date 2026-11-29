"""VC_KB_MODE=external: the documents live on the platform, not here.

When the agent carries its own knowledge base (the Private AI Services vector
DB), the server's tars must stay unread and a documentation question must be
handed over -- not answered from the inventory ("why upgrade Tools?" -> a
Tools status list), and not declared "not found" either.
"""
import asyncio
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from test_kb import SPEC, FakeClient, build_tar                # noqa: E402
from vcenter_mcp.config import Config, _kb_mode                # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                    # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result         # noqa: E402


def _service(kb_mode: str, kb_dir: str) -> ToolService:
    index = ApiIndex()
    index.add_spec(SPEC, "vcenter")
    config = Config(vc_host="vc", vc_user="u", vc_password="p",
                    max_response_chars=2_800, kb_source=kb_dir,
                    kb_min_score=0.5, kb_mode=kb_mode)
    return ToolService(config, index, FakeClient())


class TestExternalMode(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        build_tar(self.dir)
        self.svc = _service("external", self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, request, **kw):
        return slim_result(asyncio.run(self.svc.query(request=request, **kw)))

    def test_the_tars_are_left_unread(self):
        self.assertFalse(self.svc.kb.available())
        info = asyncio.run(self.svc.server_info())
        kb = info["knowledge_base"]
        self.assertFalse(kb["enabled"])
        self.assertEqual(kb["mode"], "external")
        self.assertEqual(kb["source_unread"], self.dir)

    def test_a_document_question_is_handed_to_the_platform(self):
        out = self._ask("스냅샷을 며칠까지 두는 것이 권장이야?")
        self.assertEqual(out.get("redirect"), "knowledge_base", out)
        self.assertEqual(out.get("source"), "kb")
        self.assertTrue(out.get("ok"))
        self.assertNotIn("error", out)
        self.assertNotIn("suggested_reply", out)
        self.assertEqual(out["data"], [])
        self.assertIn("지식 베이스", out["headline"])
        self.assertIn("knowledge base", out["note"])

    def test_a_kb_number_and_an_error_text_are_documentation_too(self):
        for sentence in ("KB 313077 내용 알려줘",
                         "An error occurred while communicating with the remote host 원인"):
            out = self._ask(sentence)
            self.assertEqual(out.get("redirect"), "knowledge_base", (sentence, out))

    def test_an_inventory_question_is_untouched(self):
        out = self._ask("VM 목록 보여줘")
        self.assertNotIn("redirect", out)
        self.assertTrue(out.get("ok"))
        self.assertNotEqual(out.get("source"), "kb")

    def test_a_named_object_is_never_a_document_question(self):
        out = self._ask("업그레이드 절차", name="example-01")
        self.assertNotIn("redirect", out)

    def test_a_topic_another_product_owns_keeps_its_roadmap_answer(self):
        # The roadmap gate speaks first: "why is CPU high?" belongs to
        # VCF Operations in both modes, documentation or not.
        out = self._ask("CPU 사용률이 왜 높아?")
        self.assertEqual(out.get("error"), "not_available_yet", out)


class TestBuiltinModeIsUnchanged(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        build_tar(self.dir)
        self.svc = _service("builtin", self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_documents_are_still_read_and_answered_here(self):
        self.assertTrue(self.svc.kb.available())
        out = slim_result(asyncio.run(self.svc.query(
            request="스냅샷을 며칠까지 두는 것이 권장이야?")))
        self.assertEqual(out.get("source"), "kb")
        self.assertNotIn("redirect", out)
        info = asyncio.run(self.svc.server_info())
        self.assertEqual(info["knowledge_base"]["mode"], "builtin")


class TestTheFlagSpelling(unittest.TestCase):
    def test_aliases(self):
        for raw in ("", "builtin", "on", "ON", "internal", "garbage"):
            self.assertEqual(_kb_mode(raw), "builtin", raw)
        for raw in ("external", "off", "OFF", "platform", "none", "0", " external "):
            self.assertEqual(_kb_mode(raw), "external", raw)


if __name__ == "__main__":
    unittest.main()
