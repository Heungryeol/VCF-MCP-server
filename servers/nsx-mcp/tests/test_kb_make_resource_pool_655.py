"""#691 QA F691-2, #655 K-44: "만들어"/"만들기" of a resource pool are the create page, not the IP Pool one.

"만들어"/"만들기" are 만+들 and the glossary had "만드" only, so "리소스 풀 만들기 절차" and "리소스 풀은 어떻게 만들어?" searched no
create word and opened p.3226 Create an IP Pool for Tunnel Endpoint IP Addresses. Keyed with the noun: a bare "만들" moved
"인증서 서명 요청 만들기" off the CSR page on NSX.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                     # noqa: E402
from nsx_mcp import kb                             # noqa: E402
from nsx_mcp.config import Config                  # noqa: E402
from nsx_mcp.spec_index import ApiIndex            # noqa: E402
from nsx_mcp.tools import ToolService, slim_result  # noqa: E402

KBDIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "kb", "nsx"))


class TestTheCreateWordIsTheResourcePools(unittest.TestCase):

    def test_making_a_resource_pool_searches_create(self):
        for sentence in ("리소스 풀 만들기 절차", "리소스 풀은 어떻게 만들어?", "리소스풀 만들어"):
            with self.subTest(sentence):
                self.assertIn("create", kb.expand_kb_terms(sentence))

    def test_making_something_else_is_left_as_it_was(self):
        for sentence in ("인증서 서명 요청 만들기", "스냅샷 만들기", "VM 템플릿 만들기"):
            with self.subTest(sentence):
                self.assertNotIn("create", kb.expand_kb_terms(sentence))


@unittest.skipUnless(os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR)),
                     "kb/nsx bundle not in this checkout")
class TestWithTheLoadedDocuments(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._saved = os.environ.get("NSX_KB_CACHE")
        os.environ["NSX_KB_CACHE"] = os.path.join(cls._tmp.name, "kb.json")

    @classmethod
    def tearDownClass(cls):
        if cls._saved is None:
            os.environ.pop("NSX_KB_CACHE", None)
        else:
            os.environ["NSX_KB_CACHE"] = cls._saved
        cls._tmp.cleanup()

    def _headline(self, sentence):
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800, lean_tools=True, read_only=True,
                     spec_source="/nonexistent", kb_source=KBDIR)
        service = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())
        out = slim_result(asyncio.run(service.query(request=sentence, limit=20)))
        self.assertEqual(out.get("source"), "kb", out)
        return str(out.get("headline"))

    def test_the_resource_pool_page_opens(self):
        for sentence in ("리소스 풀 만들기 절차", "리소스 풀은 어떻게 만들어?", "리소스 풀 만들기 절차 알려줘"):
            with self.subTest(sentence):
                self.assertIn("Creating and Configuring Resource Pools", self._headline(sentence))


if __name__ == "__main__":
    unittest.main()
