"""Issue #30: the first screen of KB 345254 ended with "cd /vmfs" inside a
closed fence -- the cap fell in the middle of a <pre> block. A page never
ends inside a block, nor in the middle of a command line."""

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
from vcenter_mcp.kb import CODE_LINE, KnowledgeBase, _cut_at_boundary       # noqa: E402

PROSE = ("Compare the CID= and parentCID= values along the chain. The mismatch is where a child's "
         "parentCID does not equal its parent's CID. Sequence numbers do not matter, only the links.\n")
BLOCK = (CODE_LINE + "cd /vmfs/volumes/<datastore>/<vm>\n"
         + CODE_LINE + "cp examplevm.vmdk examplevm.vmdk.bak\n"
         + CODE_LINE + "cp examplevm-000001.vmdk examplevm-000001.vmdk.bak\n"
         + CODE_LINE + 'grep -E "^(CID|parentCID)=" examplevm.vmdk examplevm-000001.vmdk\n')
AFTER = "Correct the Content ID mismatch: confirm that each child's parentCID equals its parent's CID.\n"


class TestCutAroundCode(unittest.TestCase):

    def test_a_cut_inside_the_block_moves_before_it(self):
        text = PROSE * 2 + BLOCK + AFTER
        for room in range(len(PROSE * 2) + 5, len(PROSE * 2) + len(BLOCK) - 1, 7):
            cut = _cut_at_boundary(text, room)
            self.assertNotIn(CODE_LINE, cut, room)                     # the block went whole to the next page
            self.assertTrue(text.startswith(cut), room)                # still a prefix: the next page resumes there
            self.assertTrue(text[len(cut):].lstrip().startswith(CODE_LINE), room)

    def test_a_passage_that_opens_with_a_long_block_cuts_on_a_line(self):
        text = BLOCK + AFTER
        cut = _cut_at_boundary(text, len(BLOCK) - 20)
        self.assertTrue(cut.endswith("examplevm-000001.vmdk.bak"), cut)   # whole lines only
        self.assertTrue(text.startswith(cut))

    def test_the_first_screen_never_shows_a_stump_in_a_fence(self):
        directory = tempfile.mkdtemp()
        html = ("<html><head><title>CID mismatch</title></head><body><h1>Resolution</h1>"
                + "".join(f"<p>{PROSE}</p>" for _ in range(6))
                + "<pre>cd /vmfs/volumes/&lt;datastore&gt;/&lt;vm&gt;\ncp examplevm.vmdk examplevm.vmdk.bak\n"
                "cp examplevm-000001.vmdk examplevm-000001.vmdk.bak\n"
                'grep -E "^(CID|parentCID)=" examplevm.vmdk examplevm-000001.vmdk</pre>'
                + "".join(f"<p>{AFTER}</p>" for _ in range(6)) + "</body></html>").encode()
        with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
            info = tarfile.TarInfo(name="kb-345254.html")
            info.size = len(html)
            archive.addfile(info, io.BytesIO(html))
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            kb.translate_cap = 2400
            seen_whole = 0
            for cap in range(700, 2000, 50):          # whatever the cap, no page ends inside the block
                out = kb.answer("CID mismatch 해결 방법", max_chars=cap)
                for _ in range(6):                    # this page and the ones "나머지 보여줘" brings
                    text = json.dumps(out, ensure_ascii=False)
                    self.assertNotIn("cp examplevm-000001.vm\n", text, cap)
                    joined = "\n".join(r["excerpt"] for r in out["data"])
                    code = [line for line in joined.split("\n") if line.startswith(CODE_LINE)]
                    if code:                                              # whole or absent, never a stump
                        self.assertEqual(len(code), 4, (cap, code))
                        self.assertTrue(code[-1].endswith("examplevm-000001.vmdk"), (cap, code))
                        seen_whole += 1
                    if not out.get("_continue"):
                        break
                    out = kb.continue_from(out["_continue"], max_chars=cap)
            self.assertGreater(seen_whole, 5)
        finally:
            shutil.rmtree(directory, ignore_errors=True)


    def test_the_resolution_pulled_in_beside_the_hit_keeps_its_block_whole(self):
        # The first screen of the issue: the Issue section matched, and the
        # Resolution section came along cut at a plain character count --
        # right through "cp examplevm-000001.vmdk" (KB 345254, issue #30).
        directory = tempfile.mkdtemp()
        prose = "Compare the CID= and parentCID= values along the chain of descriptors. "
        html = ("<html><head><title>CID mismatch</title></head><body>"
                "<h1>Issue/Introduction</h1><p>Snapshot removal fails with The parent virtual disk has been "
                "modified since the child was created.</p>"
                "<h1>Resolution</h1>" + "".join(f"<p>{prose * 3}</p>" for _ in range(4))
                + "<pre>cd /vmfs/volumes/&lt;datastore&gt;/&lt;vm&gt;\ncp examplevm.vmdk examplevm.vmdk.bak\n"
                "cp examplevm-000001.vmdk examplevm-000001.vmdk.bak\n"
                'grep -E "^(CID|parentCID)=" examplevm.vmdk examplevm-000001.vmdk</pre>'
                + "".join(f"<p>{AFTER}</p>" for _ in range(6)) + "</body></html>").encode()
        with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
            info = tarfile.TarInfo(name="kb-345254.html")
            info.size = len(html)
            archive.addfile(info, io.BytesIO(html))
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            kb.translate_cap = 2400
            for chars in (300, 450, 600):                   # excerpt_chars * 2 lands around the block
                kb.excerpt_chars = chars
                out = kb.answer("The parent virtual disk has been modified since the child was created 해결 방법",
                                max_chars=2800, lean=True)   # the 16K shape: fenced, translated
                joined = "\n".join(r["excerpt"] for r in out["data"])
                self.assertNotIn("cp examplevm\n```", joined, chars)
                for fence in joined.split("```")[1::2]:
                    lines = [line for line in fence.strip().split("\n") if line.strip()]
                    self.assertEqual(len(lines), 4, (chars, lines))
                    self.assertTrue(lines[-1].endswith("examplevm-000001.vmdk"), (chars, lines))
        finally:
            shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
