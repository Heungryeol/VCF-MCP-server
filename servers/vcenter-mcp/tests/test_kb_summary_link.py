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

from vcenter_mcp.kb import KnowledgeBase          # noqa: E402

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
        from vcenter_mcp.kb import CODE_LINE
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



def _walk(kb, question, cap):
    """Every page of one answer: the excerpts in order."""
    kb.translate_cap = cap
    out = kb.answer(question, max_chars=cap, lean=True)
    pages = []
    for _ in range(25):
        pages.append("\n".join(r["excerpt"] for r in out["data"]))
        if not out.get("_continue"):
            break
        out = kb.continue_from(out["_continue"], max_chars=cap, lean=True)
    return out, pages


def _one_article(name, body):
    directory = tempfile.mkdtemp()
    with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
        data = body.encode()
        info = tarfile.TarInfo(name=name)
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    return directory


class TestQA2On19(unittest.TestCase):
    """Admin QA 2 on #19 (2026-10-21): what the summary displaced still
    disappeared -- KB 403904 stopped at "A similar Backtrace is shown below:"
    under more:"no", KB 318352's Symptoms were on no page, KB 345254's
    steps ran out of order and repeated."""

    def _norm(self, text):
        import re as _re
        from vcenter_mcp.kb import CODE_LINE
        return _re.sub(r"[^a-z0-9]+", "", text.replace(CODE_LINE, "").lower())

    def test_the_issue_backtrace_is_paged_to(self):
        trace = " ".join(f"[2026-10-21T01:00:{n:02d}] cpu50:2097202)0x4539c191b9a0:[0x42002cb7be80]Frame{n}@vmkernel+0x20c"
                         for n in range(60))
        log = " ".join(f"[2026-10-21T01:01:{n:02d}] cpu58:2098008)WARNING: HBX: 2723: Failed to cleanup key {n}"
                       for n in range(40))
        body = ("## Issue/Introduction\nESXi host crashes with a PSOD error 'Tried to Unlock Non-Locked Lock' as shown below.\n"
                "A similar Backtrace is shown below:\n" + trace + "\n"
                "There are similar errors just before the PSOD in var/run/log/vmkernel.log:\n" + log + "\n"
                "## Cause\nA conflict between the iLO driver and other software interrupts ESXi on AMD processors.\n"
                "## Resolution\nThis is a hardware issue and not related to VMware vSphere ESXi.\n"
                "Go to System Configuration and select the Virtualization - Max Performance workload profile.\n"
                "For Power Regulator select Static High Performance Mode and disable C-states.\n")
        directory = _one_article("kb-403904.md", body)
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            for cap in (1600, 2000, 2400):
                first = kb.answer("ESXi PSOD 났어 어떻게 해?", max_chars=cap, lean=True)
                self.assertEqual(first.get("more"), "yes", cap)
                _, pages = _walk(kb, "ESXi PSOD 났어 어떻게 해?", cap)
                seen = self._norm(" ".join(pages))
                for line in ("There are similar errors just before the PSOD in var/run/log/vmkernel.log:",
                             "A conflict between the iLO driver and other software interrupts ESXi",
                             "Frame59@vmkernel", "Failed to cleanup key 39"):
                    self.assertIn(self._norm(line), seen, (cap, line))
                # The Resolution shown first is not shown again at the end.
                self.assertEqual(sum(self._norm("For Power Regulator select Static High") in self._norm(p)
                                     for p in pages), 1, cap)
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_steps_stay_in_order_and_are_not_repeated(self):
        first = ("Back up the descriptor files, set the child's parentCID to the parent's CID, reload, then consolidate.\n"
                 + "\n".join(f"Identify step {n}: search vmware.log for Content ID mismatch and note disk {n} of the chain."
                             for n in range(1, 14)) + "\n"
                 "Back up every descriptor file you will edit.\n"
                 "    cd /vmfs/volumes/datastore1/examplevm\n"
                 "    cp examplevm.vmdk examplevm.vmdk.bak\n"
                 "    grep -E \"^(CID|parentCID)=\" examplevm.vmdk examplevm-000001.vmdk\n"
                 + "\n".join(f"Correct step {n}: set the parentCID of child {n} to the CID of its parent descriptor."
                             for n in range(1, 10)) + "\n")
        second = ("If there is a mismatch, edit the snapshot descriptor with vi and set parentCID.\n"
                  "Reload the virtual machine configuration:\n"
                  "    vim-cmd vmsvc/reload 42\n"
                  "Power on the virtual machine and use Delete All snapshots to consolidate the disks.\n")
        body = ("## Issue/Introduction\nThe parent virtual disk has been modified since the child was created.\n"
                "## Cause\nThe parentCID in a child delta descriptor no longer matches the CID of its parent.\n"
                "## Resolution\n" + first + second)
        directory = _one_article("kb-345254.md", body)
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            for cap in (1200, 1600, 2000):
                _, pages = _walk(kb, "The parent virtual disk has been modified since the child was created 해결 방법", cap)
                text = self._norm("\n".join(pages))
                self.assertLess(text.find(self._norm("cp examplevm.vmdk examplevm.vmdk.bak")),
                                text.find(self._norm("vim-cmd vmsvc/reload 42")), cap)
                self.assertEqual(text.count(self._norm("vim-cmd vmsvc/reload 42")), 1, cap)
                self.assertIn(self._norm("no longer matches the CID of its parent"), text, cap)
        finally:
            shutil.rmtree(directory, ignore_errors=True)



class TestLogPagesOn157(unittest.TestCase):
    """KB 403904 on 157 (2026-10-21): the second "나머지 보여줘" page of a
    backtrace started mid-block with no fence, and every page was one wall
    of log records."""

    def test_bare_dump_gets_a_fence(self):
        from vcenter_mcp.kb import fence_bare_literal
        dump = "cpu50:2097202)0x4539:[0x4200]IDT_IntrHandler@vmkernel stack: 0x0"
        self.assertEqual(fence_bare_literal(dump), "```\n" + dump + "\n```")
        fenced = "Similar errors:\n\n```\n[YYYY-MM-DDTHH:MM:SS] x\n```"
        self.assertEqual(fence_bare_literal(fenced), fenced)
        for structured in ("**근거 일치도: ★★☆ 보통**\n\n/var/log/a", "- /var/log/a\n- /var/log/b"):
            self.assertEqual(fence_bare_literal(structured), structured)

    def test_records_one_per_line_inside_fences_only(self):
        from vcenter_mcp.kb import split_log_lines
        text = ("Before [YYYY-MM-DDTHH:MM:SS] stays.\n\n```\n[YYYY-MM-DDTHH:MM:SS] a: one "
                "[YYYY-MM-DDTHH:MM:SS] b: two [2026-10-21T01:02:03.456Z] c: three\n```")
        out = split_log_lines(text)
        self.assertEqual(len(out), len(text))
        self.assertIn("Before [YYYY-MM-DDTHH:MM:SS] stays.", out)
        self.assertIn("a: one\n[YYYY-MM-DDTHH:MM:SS] b: two\n[2026-10-21T01:02:03.456Z] c: three", out)
        self.assertEqual(split_log_lines("no fence [YYYY-MM-DDTHH:MM:SS] x"), "no fence [YYYY-MM-DDTHH:MM:SS] x")
        cut = "```\n[YYYY-MM-DDTHH:MM:SS] a: one 0x0 [YYYY-MM-DDTHH:MM:SS]\n```"
        self.assertEqual(split_log_lines(cut), cut)


if __name__ == "__main__":
    unittest.main()
