"""#651 QA F651-1, #655 K-46: the words of the note do not come out of the translated first page.

The translation cap (650) was set with the note it carried then. #651 added "no 요약" to the note, and because every answer is
measured with its note in it, 22 of 178 KB answers lost a sentence: NSX "Tier-1 게이트웨이 추가 방법" 281 -> 154 characters,
"VDS 생성 방법" its "Note: This workaround requires additional vmnic(s)" line. Run against the repository's own bundle: only a
real page is long enough to be cut.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                     # noqa: E402
from nsx_mcp import kb                             # noqa: E402
from nsx_mcp.config import Config                  # noqa: E402
from nsx_mcp.spec_index import ApiIndex            # noqa: E402
from nsx_mcp.tools import ToolService, slim_result  # noqa: E402

# NOTE_LEAN before #651: the note the cap (650) was set with.
BASE = "Docs, not this environment. Paste `headline`; translate `excerpt` line by line; add nothing."
KBDIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "kb", "nsx"))


@unittest.skipUnless(os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR)),
                     "kb/nsx bundle not in this checkout")
class TestTheNoteIsNotTheFirstPagesToSpend(unittest.TestCase):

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

    def _excerpt(self, sentence):
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800, lean_tools=True, read_only=True,
                     spec_source="/nonexistent", kb_source=KBDIR)
        out = slim_result(asyncio.run(ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx()).query(request=sentence, limit=20)))
        self.assertEqual(out.get("source"), "kb", out)
        return "\n".join(row.get("excerpt", "") for row in out.get("data") or [])

    def test_a_longer_note_leaves_the_first_page_as_it_was(self):
        for sentence in ("Tier-1 게이트웨이 추가 방법", "VDS 생성 방법"):
            with self.subTest(sentence):
                with mock.patch.object(kb, "NOTE_LEAN", BASE):
                    before = self._excerpt(sentence)
                self.assertEqual(self._excerpt(sentence), before)
                with mock.patch.object(kb, "NOTE_LEAN", BASE + " No 요약, no summary, no closing line."):
                    self.assertEqual(self._excerpt(sentence), before)


if __name__ == "__main__":
    unittest.main()
