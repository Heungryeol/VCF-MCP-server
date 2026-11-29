"""#482 admin QA (fifth, bd683f1): a chip that names a manual page opens that page.

  F1  "Assign a Primary License to a vCenter Instance (p.2658) 보여줘" went to vCenter's licence table ("'p.2658' 이라는 이름의 객체가 라이선스
      할당 목록에 없습니다"): "License" in the title read as a live word, and the gates for live words come before the document gate.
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
from vcenter_mcp.config import Config                  # noqa: E402
from vcenter_mcp.kb import KnowledgeBase               # noqa: E402
from vcenter_mcp.spec_index import ApiIndex            # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result   # noqa: E402


def _page(title, *sections):
    body = "".join(f"<h2>{head}</h2><p>{text}</p>" for head, text in sections)
    return f"<html><head><title>{title}</title></head><body>{body}</body></html>"


FILES = {
    "vcf91-licensing-vcenter.html": _page("Licensing", (
        "Assign a Primary License to a vCenter Instance (p.2658)",
        "Assign the license to the vCenter instance from the license server. Select the vCenter instance and the license."),
        ("Remove a License from a vCenter Instance (p.2668)", "Remove the license assignment from the vCenter instance.")),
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
        demo_dryrun.build(2800)            # switches the SDK on for the fakes: the licence table is answered from it
        config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True, lean_tools=True,
                        turn_memory="global", kb_source=self.dir, kb_min_score=0.5)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        self.svc = ToolService(config, index, demo_dryrun.Rest())
        self.svc.vim = demo_dryrun.Vim()
        self.assertTrue(self.svc.kb.available())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def _opens(self, sentence):
        out = self._ask(sentence)
        self.assertEqual(out.get("source"), "kb", out)
        return str(out.get("headline", "")).split(" · ")[:2]

    def test_a_licence_page_is_not_the_licence_table(self):
        for sentence in ("Assign a Primary License to a vCenter Instance (p.2658) 보여줘", "show Assign a Primary License to a vCenter Instance (p.2658)",
                         "Remove a License from a vCenter Instance (p.2668) 보여줘"):
            with self.subTest(sentence=sentence):
                self.assertEqual(self._opens(sentence)[0], "VCF 9.1 문서 p." + sentence.split("(p.")[1].split(")")[0])

    def test_the_licence_table_is_still_the_licence_table(self):
        out = asyncio.run(self.svc.query(request="현재 라이선스 내역 알려줘", limit=15))
        self.assertEqual(out["used"]["query"], "vcenter_licenses")

    def test_the_page_asked_for_in_the_same_conversation(self):
        # The release notes of one version are a document of their own: the chip under 12.5.1's page names 12.5.2's
        self._ask("VMware Tools 12.5.1 Release Notes (p.25) 보여줘")
        self.assertEqual(self._opens("VMware Tools 12.5.2 Release Notes (p.18) 보여줘"),
                         ["VMware Tools 12.5 문서 p.18", "VMware Tools 12.5.2 Release Notes"])
        self.assertEqual(self._opens("VMware Tools 12.5.1 Release Notes (p.25) 보여줘")[0], "VMware Tools 12.5 문서 p.25")

    def test_the_page_being_read_is_not_reopened(self):
        self._ask("Installing and Automatically Upgrading VMware Tools Component (p.73) 보여줘")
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
        # p.4 with no title words at all: the manual being read
        self.assertEqual(self._kb_id("(p.4)", "vmtools125-vmware-tools-12-5-4-release-notes"), "vmtools125-vmware-tools-12-5-4-release-notes")
        self.assertEqual(self._kb_id("(p.4)", "vmtools123-vmware-tools-12-3-5-release-notes"), "vmtools123-vmware-tools-12-3-5-release-notes")

    def test_the_manual_named_still_decides(self):
        self.assertEqual(self._kb_id("VMware Tools 12.3 문서 p.4 · Release Notes", "vmtools125-vmware-tools-12-5-4-release-notes"), "vmtools123-vmware-tools-12-3-5-release-notes")


if __name__ == "__main__":
    unittest.main()
