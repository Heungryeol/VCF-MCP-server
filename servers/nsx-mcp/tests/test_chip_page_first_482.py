"""#482 admin QA (fifth, bd683f1), the NSX server's half: a chip that names a manual page opens that page.

  F1  (vCenter's: the licence table answered a chip; the NSX gate for documents comes first and was not affected)
  F2  In the same conversation "VMware Tools 12.5.2 Release Notes (p.18) 보여줘" opened p.25 and "Upgrading VMware Tools (p.68) 보여줘"
      reopened the page being read: the title words picked a section of the open document, and the page number was not looked at.
  F3  Without the manual's name, "VMware Tools 12.5.4 Release Notes (p.4)" opened the 12.3 manual's page 4: the first of the pages
      numbered 4 that shared as many words.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_chip_page_first_482
"""
import asyncio
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                    # noqa: E402
from nsx_mcp.config import Config                      # noqa: E402
from nsx_mcp.kb import KnowledgeBase                   # noqa: E402
from nsx_mcp.spec_index import ApiIndex                # noqa: E402
from nsx_mcp.tools import ToolService, slim_result     # noqa: E402


def _page(title, *sections):
    body = "".join(f"<h2>{head}</h2><p>{text}</p>" for head, text in sections)
    return f"<html><head><title>{title}</title></head><body>{body}</body></html>"


FILES = {
    "vmtools123-vmware-tools-12-3-5-release-notes.html": _page("VMware Tools 12.3.5 Release Notes", (
        "VMware Tools 12.3.5 Release Notes (p.4)", "VMware Tools 12.3.5 fixes these problems in the 12.3 line."),
        ("VMware Tools 12.3.5: What's New (p.4)", "What is new in VMware Tools 12.3.5.")),
    "vmtools125-vmware-tools-12-5-4-release-notes.html": _page("VMware Tools 12.5.4 Release Notes", (
        "VMware Tools 12.5.4 Release Notes (p.4)", "VMware Tools 12.5.4 fixes these problems in the 12.5 line."),
        ("VMware Tools 12.5.4: What's New (p.4)", "What is new in VMware Tools 12.5.4.")),
    "vmtools125-vmware-tools-12-5-2-release-notes.html": _page("VMware Tools 12.5.2 Release Notes", (
        "VMware Tools 12.5.2 Release Notes (p.18)", "VMware Tools 12.5.2 adds support for the new guest operating systems."),
        ("VMware Tools 12.5.2: What's New (p.18)", "What is new in VMware Tools 12.5.2.")),
    "vmtools125-vmware-tools-12-5-1-release-notes.html": _page("VMware Tools 12.5.1 Release Notes", (
        "VMware Tools 12.5.1 Release Notes (p.25)", "VMware Tools 12.5.1 is the first release of the 12.5 line."),
        ("VMware Tools 12.5.1: What's New (p.25)", "What is new in VMware Tools 12.5.1.")),
    "vmtools125-upgrading-vmware-tools.html": _page("Upgrading VMware Tools", (
        "Upgrading VMware Tools (p.68)", "Upgrade VMware Tools from the vSphere Client or from inside the guest.")),
    "vmtools125-installing-and-automatically-upgrading-vmware-tools-component.html": _page(
        "Installing and Automatically Upgrading VMware Tools Component", (
            "Installing and Automatically Upgrading VMware Tools Component (p.73)",
            "Install the VMware Tools component and let it upgrade itself automatically.")),
}


def _tar(directory):
    with tarfile.open(os.path.join(directory, "docs.tar"), "w") as archive:
        for name, body in FILES.items():
            data = body.encode()
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


class TestAChipIsItsPage(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800, lean_tools=True, read_only=True,
                     spec_source="/nonexistent", kb_source=self.dir, kb_min_score=0.5)
        self.svc = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())
        self.assertTrue(self.svc.kb.available())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _opens(self, sentence):
        out = slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))
        self.assertEqual(out.get("source"), "kb", out)
        return str(out.get("headline", "")).split(" · ")[:2]

    def test_the_page_asked_for_in_the_same_conversation(self):
        self._opens("VMware Tools 12.5.1 Release Notes (p.25) 보여줘")
        self.assertEqual(self._opens("VMware Tools 12.5.2 Release Notes (p.18) 보여줘"),
                         ["VMware Tools 12.5 문서 p.18", "VMware Tools 12.5.2 Release Notes"])

    def test_the_page_being_read_is_not_reopened(self):
        self._opens("Installing and Automatically Upgrading VMware Tools Component (p.73) 보여줘")
        self.assertEqual(self._opens("Upgrading VMware Tools (p.68) 보여줘"),
                         ["VMware Tools 12.5 문서 p.68", "Upgrading VMware Tools"])

    def test_the_manual_that_is_not_named_is_the_one_whose_title_is_written(self):
        self.assertEqual(self._opens("VMware Tools 12.5.4 Release Notes (p.4) 보여줘")[0], "VMware Tools 12.5 문서 p.4")
        self.assertEqual(self._opens("VMware Tools 12.3.5 Release Notes (p.4) 보여줘")[0], "VMware Tools 12.3 문서 p.4")


class TestWhichManualANumberMeans(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _kb_id(self, sentence, near=""):
        return self.kb.page_ref_in(sentence, near).get("kb_id")

    def test_the_title_written_out_comes_first(self):
        self.assertEqual(self._kb_id("VMware Tools 12.5.4 Release Notes (p.4)"), "vmtools125-vmware-tools-12-5-4-release-notes")
        self.assertEqual(self._kb_id("VMware Tools 12.3.5 Release Notes (p.4)"), "vmtools123-vmware-tools-12-3-5-release-notes")

    def test_then_the_document_being_read(self):
        self.assertEqual(self._kb_id("(p.4)", "vmtools125-vmware-tools-12-5-4-release-notes"), "vmtools125-vmware-tools-12-5-4-release-notes")
        self.assertEqual(self._kb_id("(p.4)", "vmtools123-vmware-tools-12-3-5-release-notes"), "vmtools123-vmware-tools-12-3-5-release-notes")

    def test_the_manual_named_still_decides(self):
        self.assertEqual(self._kb_id("VMware Tools 12.3 문서 p.4 · Release Notes", "vmtools125-vmware-tools-12-5-4-release-notes"), "vmtools123-vmware-tools-12-3-5-release-notes")


if __name__ == "__main__":
    unittest.main()
