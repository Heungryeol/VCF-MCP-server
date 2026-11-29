"""Issue #449 (159, 2026-11-10 evening): "nsx 매니저 백업을 하려면 어떻게 해?" opened p.4262 with Table 1150 cut after its first
rows, and the manual page that answers -- "Configure Backups" (p.3820) -- was not the first page.

Causes, in the documents' search:
  1. Sections of p.4262 headed for another component ("Configure a Backup Schedule for vCenter", "Backup SDDC Manager
     Credential Store") scored on the document's TITLE, which names all three components, and beat the NSX pages.
  2. The restore pages repeat "backup" in every line and ranked above the pages that set a backup up.
  3. `백업` is only `backup backups`; the pages that answer a "how do I back up" say configure, start, schedule.
  4. The table excerpt kept the rows from the top, so the NSX Manager row (the last) did not reach the page.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_backup_449
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import (KnowledgeBase, asks_to_back_up, components_named, expand_kb_terms,   # noqa: E402
                    _rows_of_the_subject)

HERE = os.path.dirname(os.path.abspath(__file__))
KBDIR = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "vcenter"))

HOW_TO = ("nsx 매니저 백업을 하려면 어떻게 해?", "NSX 백업 설정 방법", "NSX 백업 켜는 방법")


class TestWhichComponentsAndWhichAsk(unittest.TestCase):

    def test_components_named(self):
        self.assertEqual(components_named("Configure a Backup Schedule for vCenter"), {"vcenter"})
        self.assertEqual(components_named("Backup SDDC Manager Credential Store (p.4263)"), {"sddc manager"})
        self.assertEqual(components_named("File-Based Backups for SDDC Manager NSX Manager and vCenter"),
                         {"nsx", "sddc manager", "vcenter"})
        self.assertEqual(components_named("Export the Configuration of the vSphere Distributed Switches"), {"vcenter"})
        self.assertEqual(components_named("Configure Backups"), set())
        self.assertEqual(components_named("nsx 매니저 백업"), {"nsx"})

    def test_a_backup_asked_for(self):
        for q in HOW_TO + ("vCenter 백업 어떻게 해?", "how do I back up NSX Manager", "NSX 백업 일정 설정하는 법"):
            with self.subTest(q=q):
                self.assertTrue(asks_to_back_up(q), q)

    def test_not_a_restore_not_a_failure_not_a_sentence_without_backup(self):
        for q in ("NSX Manager 백업 복원 방법", "NSX 백업을 복구하는 절차", "NSX 백업이 실패했어", "restore NSX from a backup",
                  "NSX 매니저 재부팅 방법", "VCF 재부팅 절차 알려줘", "NSX Manager 백업 주기", "NSX Manager 백업 상태도 확인해줘",
                  "마지막 백업 성공 시각은?", "nsx 매니저 백업", "백업 설정 여부 알려줘"):
            with self.subTest(q=q):
                self.assertFalse(asks_to_back_up(q), q)

    def test_the_pages_that_set_a_backup_up_are_asked_for(self):
        for q in HOW_TO:
            with self.subTest(q=q):
                self.assertTrue({"configure", "start", "schedule"} <= set(expand_kb_terms(q)), q)
        for q in ("NSX Manager 백업 복원 방법", "NSX 백업이 실패했어", "NSX 매니저 상태 알려줘"):
            with self.subTest(q=q):
                self.assertFalse({"configure", "start", "schedule"} & set(expand_kb_terms(q)), q)


class TestTheRowOfTheThingAskedAbout(unittest.TestCase):
    TEXT = ("Intro line.\n"
            "Table 1150: File-Based Backup Jobs\n"
            "Component | Recommended Frequency | Recommended Retention | Notes\n"
            "SDDC Manager | Daily | 7 days | You must configure the backup jobs for the SDDC Manager\n"
            "vCenter | Daily | 7 days | instance and all vCenter instances to start within the same 5-minute window.\n"
            "vSphere Distributed Switch | On-demand | Retain last 3 configurations. | -\n"
            "NSX Manager | Hourly | 7 days | Configured by SDDC Manager during the bring-up process.\n"
            "Note:\n"
            "- Watch the space on the SFTP server.")
    CUT = TEXT[:TEXT.index("vSphere Distributed Switch")].rstrip("\n")

    def test_the_nsx_row_follows_the_rows_shown(self):
        out = _rows_of_the_subject(self.CUT, self.TEXT, "nsx 매니저 백업을 하려면 어떻게 해?")
        self.assertTrue(out.startswith(self.CUT))
        self.assertTrue(out.endswith("NSX Manager | Hourly | 7 days | Configured by SDDC Manager during the bring-up process."))
        self.assertNotIn("vSphere Distributed Switch", out)

    def test_left_alone_when_the_row_is_already_shown_or_nothing_is_named_or_it_does_not_fit(self):
        shown = self.TEXT[:self.TEXT.index("Note:")].rstrip("\n")
        self.assertEqual(_rows_of_the_subject(shown, self.TEXT, "NSX Manager 백업 주기"), shown)
        self.assertEqual(_rows_of_the_subject(self.CUT, self.TEXT, "백업 주기"), self.CUT)
        self.assertEqual(_rows_of_the_subject(self.CUT, self.TEXT, "NSX 백업 방법", room=len(self.CUT) - 200), self.CUT)

    def test_a_window_that_does_not_end_on_a_row_is_left_alone(self):
        prose = self.TEXT[:self.TEXT.index("Table 1150")].rstrip("\n")
        self.assertEqual(_rows_of_the_subject(prose, self.TEXT, "NSX Manager 백업 주기"), prose)


@unittest.skipUnless(os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR)),
                     "the real documents are not in this checkout")
class TestWithTheLoadedDocuments(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._saved = os.environ.get("VC_KB_CACHE")
        os.environ["VC_KB_CACHE"] = os.path.join(cls._tmp.name, "kb.json")
        cls.kb = KnowledgeBase(source=KBDIR, min_score=0.5).load()

    @classmethod
    def tearDownClass(cls):
        if cls._saved is None:
            os.environ.pop("VC_KB_CACHE", None)
        else:
            os.environ["VC_KB_CACHE"] = cls._saved
        cls._tmp.cleanup()

    def first(self, q, n=1):
        return [s.kb_id for s, _ in self.kb.search(q, limit=n)]

    def test_how_to_back_up_nsx_opens_configure_backups_then_start_or_schedule(self):
        got = self.first("nsx 매니저 백업을 하려면 어떻게 해?", 3)
        self.assertEqual(got[0], "vcf91-configure-backups", got)
        self.assertIn("vcf91-start-or-schedule-backups", got)

    def test_the_page_is_shown_from_its_first_chunk(self):
        section = self.kb.search("nsx 매니저 백업을 하려면 어떻게 해?", limit=3)[0][0]
        self.assertTrue(section.text.startswith("By default, VCF configures NSX Manager backups"), section.text[:80])

    def test_the_other_components_pages_do_not_lead_an_nsx_question(self):
        for q in HOW_TO + ("NSX Manager 백업 주기",):
            with self.subTest(q=q):
                for section, _ in self.kb.search(q, limit=3):
                    heading = section.heading.lower()
                    self.assertFalse("for vcenter" in heading or "sddc manager credential" in heading, (q, heading))
                    self.assertFalse(heading.startswith("restore"), (q, heading))

    def test_the_period_is_asked_of_the_page_with_the_table(self):
        got = self.first("NSX Manager 백업 주기", 3)
        self.assertIn("vcf91-file-based-backups-for-sddc-manager-nsx-manager-and-vcenter", got, got)

    def test_the_other_components_keep_their_own_pages(self):
        self.assertIn("Back Up SDDC Manager", " ".join(s.heading for s, _ in self.kb.search("SDDC Manager 백업 방법", limit=3)))
        self.assertIn("vCenter", self.kb.search("vCenter 백업 어떻게 해?", limit=1)[0][0].heading)

    def test_a_restore_is_still_a_restore(self):
        top = self.kb.search("NSX Manager 백업 복원 방법", limit=5)[0][0]
        self.assertTrue("restor" in f"{top.kb_id} {top.heading}".lower(), (top.kb_id, top.heading))

    def test_the_nsx_row_reaches_the_page(self):
        section = next(s for s in self.kb.sections if s.heading.startswith("File-Based Backups for SDDC Manager")
                       and "Table 1150" in s.text)
        for room in (1100, 1300):
            with self.subTest(room=room):
                out = self.kb.excerpt(section, "nsx 매니저 백업을 하려면 어떻게 해?", room)
                self.assertIn("NSX Manager | Hourly | 7 days", out)


if __name__ == "__main__":
    unittest.main()
