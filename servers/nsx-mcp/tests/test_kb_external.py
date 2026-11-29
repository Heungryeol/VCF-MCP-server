"""NSX_KB_MODE=external: the documents live on the platform, not here.

With the Private AI Services knowledge base attached to the agent, the
server's tars stay unread and a documentation question is handed over --
never answered from the inventory, never declared "not found".
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                            # noqa: E402
from nsx_mcp.config import Config, _kb_mode                   # noqa: E402
from nsx_mcp.spec_index import ApiIndex                       # noqa: E402
from nsx_mcp.tools import ToolService, slim_result            # noqa: E402


def _service(kb_mode: str, kb_dir: str = "/nonexistent-kb") -> ToolService:
    cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                 lean_tools=True, read_only=True, spec_source="/nonexistent",
                 kb_source=kb_dir, kb_mode=kb_mode)
    return ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())


def _ask(svc, sentence, **kw):
    return slim_result(asyncio.run(svc.query(request=sentence, limit=15, **kw)))


class TestExternalMode(unittest.TestCase):
    def setUp(self):
        self.svc = _service("external")

    def test_server_info_says_so(self):
        self.assertFalse(self.svc.kb.available())
        info = asyncio.run(self.svc.server_info())
        kb = info["knowledge_base"]
        self.assertFalse(kb["enabled"])
        self.assertEqual(kb["mode"], "external")
        self.assertEqual(kb["source_unread"], "/nonexistent-kb")

    def test_a_document_question_is_handed_to_the_platform(self):
        for sentence in ("NSX 업그레이드 사전 작업은 어떻게 해?",
                         "NSX Manager 인증서를 교체하려면?",
                         "KB 313077 내용 알려줘"):
            out = _ask(self.svc, sentence)
            self.assertEqual(out.get("redirect"), "knowledge_base", (sentence, out))
            self.assertTrue(out.get("ok"))
            self.assertNotIn("error", out)
            self.assertEqual(out["data"], [])
            self.assertIn("지식 베이스", out["headline"])

    def test_a_pinned_route_still_answers(self):
        out = _ask(self.svc, "세그먼트 목록 보여줘")
        self.assertNotIn("redirect", out)
        self.assertEqual(out["used"]["query"], "segments")

    def test_a_named_object_is_never_a_document_question(self):
        out = _ask(self.svc, "업그레이드 절차", name="seg-web")
        self.assertNotIn("redirect", out)


class TestBuiltinModeIsUnchanged(unittest.TestCase):
    def test_no_redirect_without_the_flag(self):
        svc = _service("builtin", kb_dir="")
        out = _ask(svc, "NSX 업그레이드 사전 작업은 어떻게 해?")
        self.assertNotIn("redirect", out)
        info = asyncio.run(svc.server_info())
        self.assertEqual(info["knowledge_base"]["mode"], "builtin")


class TestTheFlagSpelling(unittest.TestCase):
    def test_aliases(self):
        for raw in ("", "builtin", "on", "internal"):
            self.assertEqual(_kb_mode(raw), "builtin", raw)
        for raw in ("external", "off", "OFF", "platform", "none"):
            self.assertEqual(_kb_mode(raw), "external", raw)


if __name__ == "__main__":
    unittest.main()
