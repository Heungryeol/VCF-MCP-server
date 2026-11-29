"""A summary article (addon-snapshot-cid) opens every section with
"[Summary of KB 368913 -- full article: …]"; the marker is dropped at load so
excerpts (and, with #19, the summary lines) start with the sentence (157)."""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from vcenter_mcp.kb import KnowledgeBase          # noqa: E402


class TestSummaryArticles(unittest.TestCase):

    def test_the_marker_is_gone(self):
        directory = tempfile.mkdtemp()
        marker = "[Summary of KB 368913 -- full article: knowledge.broadcom.com/external/article/368913] "
        body = ("## Issue/Introduction\n" + marker + "The virtual machine fails to power on; snapshot consolidation fails.\n"
                "## Cause\n" + marker + "Each snapshot descriptor has a Content ID (CID) and the next snapshot stores it as parentCID.\n"
                "## Resolution\n" + marker + "Back up the virtual machine first and do a dry run. "
                + " ".join(f"Step {n}: run the script again as described." for n in range(1, 30)) + "\n").encode()
        with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
            info = tarfile.TarInfo(name="kb-368913.md")
            info.size = len(body)
            archive.addfile(info, io.BytesIO(body))
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            kb.translate_cap = 2400
            self.assertFalse(any("[Summary of" in s.text for s in kb.sections))
            if hasattr(kb, "summary_lines"):                              # #19 kb-summary-link
                lines = kb.summary_lines("kb-368913")
                self.assertEqual(lines[0], "Issue: The virtual machine fails to power on; snapshot consolidation fails.")
            out = kb.answer("CID mismatch 해결 방법", max_chars=2400)
            self.assertNotIn("[Summary of", json.dumps(out, ensure_ascii=False))
        finally:
            shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
