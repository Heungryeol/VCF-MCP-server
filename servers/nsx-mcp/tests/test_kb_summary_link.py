"""Issue #13 (2026-10-20): a KB answer carries the article's public link, and
a "해결 방법" answer that opens on the Resolution carries a three-line summary
(Issue / Cause / Resolution, first sentence each) -- only on 16K caps, only
on the first page, never for a manual.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_summary_link
"""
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

from nsx_mcp.kb import KnowledgeBase          # noqa: E402

URL = "https://knowledge.broadcom.com/external/article/375439"


def corpus() -> str:
    directory = tempfile.mkdtemp()
    body = ("## Issue/Introduction\n"
            "Setting up an alarm for when a VM is running on a snapshot can be useful. "
            "It prevents a datastore from filling up unnoticed.\n"
            "## Cause\n"
            "VMs may consume all of the space on a datastore if snapshots are not consolidated.\n"
            "## Resolution\n"
            + " ".join(f"Step {n}: open the alarm definition and set the threshold as described here."
                       for n in range(1, 40))
            + "\n").encode()
    howto = ("## Issue/Introduction\nProcedure to restart the management agents on an ESXi host.\n"
             "## Restart management agents using the Host Client:\n"
             "In the Host Client select Host > Manage > Services and restart vpxa.\n").encode()
    with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
        for name, data in (("kb-375439.md", body), ("kb-320280.md", howto)):
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return directory


def wire(out) -> int:
    return len(json.dumps({k: v for k, v in out.items() if not k.startswith("_")},
                          ensure_ascii=False, indent=2))


class TestSummaryAndLink(unittest.TestCase):

    def setUp(self):
        self.dir = corpus()
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()
        self.kb.translate_cap = 2400                 # the 16K deployments' VC_KB_TRANSLATE_CHARS

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_resolution_answer_carries_summary_and_link(self):
        out = self.kb.answer("KB 375439 해결 방법 알려줘", max_chars=2400, lean=True)
        self.assertEqual(out["headline"], "KB 375439 · Resolution")        # the baseline compares headlines
        self.assertEqual(out["source_url"], URL)
        self.assertIn("`source_url`: append it to the headline line", out["note"])
        lines = out["summary"].split("\n\n")
        self.assertEqual([line.split(":")[0] for line in lines], ["Issue", "Cause", "Resolution"])
        self.assertTrue(lines[0].startswith("Issue: Setting up an alarm for when a VM is running on a snapshot can be useful."), lines[0])
        self.assertNotIn("It prevents", lines[0])                       # first sentence only
        self.assertLessEqual(len(out["summary"]), 350)
        self.assertIn("`summary`: after the headline line put a blank line", out["note"])
        self.assertLessEqual(wire(out), 2400)

    def test_the_summary_fits_inside_the_cap_and_the_rest_pages_on(self):
        out = self.kb.answer("KB 375439 해결 방법 알려줘", max_chars=1100 + 1000, lean=True)
        self.assertLessEqual(wire(out), 2100)
        self.assertIn("summary", out)
        page = out.get("_continue")
        self.assertIsNotNone(page, out)
        rest = self.kb.continue_from(page, max_chars=2100, lean=True)
        self.assertNotIn("summary", rest)                               # not on a continuation
        self.assertEqual(rest["source_url"], URL)

    def test_the_article_itself_carries_the_link_but_no_summary(self):
        out = self.kb.answer("KB 375439", max_chars=2400, lean=True)
        self.assertEqual(out["source_url"], URL)
        self.assertNotIn("summary", out)                                # opens on the Issue, the summary would repeat it

    def test_a_how_to_article_has_no_summary(self):
        out = self.kb.answer("KB 320280 해결 방법", max_chars=2400, lean=True)
        self.assertEqual(out["source_url"], URL.replace("375439", "320280"))
        self.assertNotIn("summary", out)                                # no Cause/Resolution section

    def test_the_4k_profile_keeps_the_old_shape(self):
        out = self.kb.answer("KB 375439 해결 방법 알려줘", max_chars=1000, lean=True)
        self.assertNotIn("source_url", out)
        self.assertNotIn("summary", out)

    def test_summary_lines_helper(self):
        self.assertEqual(self.kb.summary_lines("kb-320280"), [])
        self.assertEqual(len(self.kb.summary_lines("kb-375439")), 3)
        self.assertEqual(KnowledgeBase.kb_url("kb-375439"), URL)
        self.assertEqual(KnowledgeBase.kb_url("vcf91-license-server-overview"), "")

class TestNothingIsLostToTheSummary(unittest.TestCase):
    """QA on #19: KB 313077's first screen carried the summary and the
    third Resolution chunk (a known-issue list); the procedure chunk was
    dropped to make room and no "나머지" page ever showed it."""

    def test_every_line_is_on_some_page(self):
        import re as _re
        from nsx_mcp.kb import CODE_LINE
        directory = tempfile.mkdtemp()
        steps = "\n".join(
            [f"Step {n}: run the check number {n} on the appliance and note the result carefully."
             for n in range(1, 18)])
        issues = "\n".join(
            [f"| 7.{n} | /storage/log partition full due to log file number {n} growing (31{n:04d}) |"
             for n in range(1, 18)])
        tail = "\n".join([f"/storage/log full: known issue {n} is listed in KB 32{n:04d}." for n in range(1, 8)])
        body = ("## Issue/Introduction\nThe /storage/log partition of the appliance is full and services stop.\n"
                "## Cause\nLog files are not rotated and grow until the partition is full.\n"
                "## Resolution\nTo investigate, follow these steps:\n" + steps + "\n" + issues + "\n" + tail + "\n")
        with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
            data = body.encode()
            info = tarfile.TarInfo(name="kb-313077.md")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            for cap in (1600, 2000, 2400):
                kb.translate_cap = cap
                out = kb.answer("vCenter /storage/log partition full 해결 방법", max_chars=cap, lean=True)
                if cap >= 2000:
                    self.assertIn("summary", out)
                texts = []
                for _ in range(20):
                    texts += [r["excerpt"] for r in out["data"]]
                    if not out.get("_continue"):
                        break
                    out = kb.continue_from(out["_continue"], max_chars=cap, lean=True)
                seen = _re.sub(r"[^a-z0-9]+", "", " ".join(texts).lower())
                for line in body.split("\n"):
                    if line.startswith(("Step", "|", "/storage")):
                        key = _re.sub(r"[^a-z0-9]+", "", line.replace(CODE_LINE, "").lower())[:50]
                        self.assertIn(key, seen, (cap, line))
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_a_lead_in_or_a_warning_is_no_summary_line(self):
        directory = tempfile.mkdtemp()
        body = ("## Issue/Introduction\nSymptoms:\nThe ESXi host shows as not responding in vCenter.\n"
                "## Cause\nImportant : Before proceeding review the backup policy.\n"
                "The management agents stopped after a storage outage.\n"
                "## Resolution\nA.\nRestart the management agents from the host client.\n")
        with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
            data = body.encode()
            info = tarfile.TarInfo(name="kb-344682.md")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            self.assertEqual(kb.summary_lines("kb-344682"), [
                "Issue: The ESXi host shows as not responding in vCenter.",
                "Cause: The management agents stopped after a storage outage.",
                "Resolution: Restart the management agents from the host client."])
        finally:
            shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
