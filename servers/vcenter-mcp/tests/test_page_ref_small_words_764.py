"""Issue #764 K-24: "show the rest of p.68" is the page being read, not the page that shares "the" and "of" with the sentence.

  A page number repeats across manuals. Where the sentence does not say which manual, the one being read is meant -- but the
  headings were scored by the words they share with the sentence first, and the asking words ("show", "open", "summarize") are in
  some headings: a page of another manual whose heading held one beat the page being read. The small words ("the", "of") stay
  counted: leaving them out sent "p.41 of the vGPU guide" to another manual's page 41 (#815 QA Q815-2).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_page_ref_small_words_764
"""
import io
import os
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from vcenter_mcp.kb import KnowledgeBase   # noqa: E402

FILES = {
    "vcf91-backup-overview.html": ("Backup Overview", "Open and Summarize the Backup Service (p.68)",
                                   "The service backs up the configuration of the appliance."),
    "vmtools125-upgrading-vmware-tools.html": ("Upgrading VMware Tools", "Notes (p.68)",
                                               "Upgrade VMware Tools from the vSphere Client."),
}


class TestSmallWordsDoNotPickThePage(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        with tarfile.open(os.path.join(cls.tmp.name, "docs.tar"), "w") as archive:
            for name, (title, head, text) in FILES.items():
                data = f"<html><head><title>{title}</title></head><body><h2>{head}</h2><p>{text}</p></body></html>".encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        cls.kb = KnowledgeBase(source=cls.tmp.name).load()
        cls.tools = next(i for i in cls.kb.store.doc_ids() if "vmtools" in str(i) or "tools" in str(i).lower())
        cls.backup = next(i for i in cls.kb.store.doc_ids() if i != cls.tools)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _doc(self, page):
        return self.kb.store.section(page["pos"]).kb_id

    def test_the_page_being_read_wins_for_the_rest_of_it(self):
        for ask in ("show rest of p.68", "p.68 나머지 보여줘", "show p.68", "open p.68", "summarize p.68", "p.68 요약해줘"):
            with self.subTest(ask=ask):
                self.assertEqual(self._doc(self.kb.page_ref_in(ask, self.tools)), self.tools)
                self.assertEqual(self._doc(self.kb.page_ref_in(ask, self.backup)), self.backup)

    def test_the_small_words_still_count(self):
        # "of the Backup Service" shares "the" with the backup page and nothing with the tools page.
        self.assertEqual(self._doc(self.kb.page_ref_in("p.68 of the guide", self.tools)), self.backup)

    def test_a_title_word_still_picks_the_page(self):
        # A word that names the section is not a small word: it still decides.
        self.assertEqual(self._doc(self.kb.page_ref_in("Notes p.68 보여줘", self.backup)), self.tools)
        self.assertEqual(self._doc(self.kb.page_ref_in("Backup Service p.68 보여줘", self.tools)), self.backup)


if __name__ == "__main__":
    unittest.main()
