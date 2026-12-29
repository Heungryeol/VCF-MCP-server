"""The vSphere 9.0 books (2026-12-24) are in kb/vcenter, not in kb/nsx; this copy of kb.py only has to name and hold them back
the same way, and their search words must not reach an NSX sentence ("BFD 하트비트 간격")."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from nsx_mcp import kb as K                                              # noqa: E402

BUNDLE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "kb", "vcenter",
                                      "addon-vsphere90-manuals-20261224.tar.gz"))


class TestTheVsphereBooks(unittest.TestCase):
    def test_each_book_is_registered_and_held_back(self):
        for prefix in ("vsphere90ha", "vsphere90rm", "vsphere90vm"):
            with self.subTest(prefix):
                self.assertRegex(K.MANUALS[prefix], r"^vSphere 9\.0 .+ 문서$")
                self.assertFalse(K.manual_in_context(prefix, "분산 방화벽 규칙 추가하는 법"))

    def test_the_words_are_whole_names(self):
        self.assertIn("heartbeat", K.expand_kb_terms("하트비트 데이터스토어 설정 방법"))
        self.assertNotIn("heartbeat", K.expand_kb_terms("BFD 하트비트 간격"))


@unittest.skipUnless(os.path.isfile(BUNDLE), "kb/vcenter bundle not in this checkout")
class TestTheBooksInASmallFolder(unittest.TestCase):
    """The bundle beside one unrelated article (#1194): the books' own words were counted over the books' sections and weighed
    against a total that leaves the books out, so every such weight was negative and no page was found."""

    def test_the_books_still_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            shutil.copy(BUNDLE, folder)
            with open(os.path.join(folder, "kb-1.md"), "w", encoding="utf-8") as handle:
                handle.write("# Printer tray\n\n## Resolution\n\nOpen the printer tray, remove the jammed paper and close it.\n")
            with mock.patch.dict(os.environ, {"NSX_KB_CACHE": os.path.join(folder, ".kb.json")}):
                small = K.KnowledgeBase(source=folder).load()
        self.assertEqual([t for t, row in small._postings.items() if min(row.values()) <= 0], [])
        # The reported sentence only. "Fault Tolerance 켜는 방법" is held in the vCenter copy: with this product's glossary it opens
        # "Turn Off Fault Tolerance", a matter of ranking and not of the weights, and kb/nsx does not carry the books.
        out = small.answer("HA Admission Control 이 뭐야?", limit=2, max_chars=2400, lean=True) or {}
        self.assertIn("vSphere HA Admission Control", str(out.get("headline")))


if __name__ == "__main__":
    unittest.main()
