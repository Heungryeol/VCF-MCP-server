"""#682, #655 K-33: an article put in as Markdown has a title, its first "# " line.

The loader read none, so the Edge deploy-failure KBs (77), the vDefend ones (18) and the VKS certificate ones (9) were titled
"kb-<n>" and the rules that ask what an article is about -- is_error_article, names_subject -- passed over them. Taken as the
title everywhere (the index, the rerank), the same titles moved eleven kb-line / route answers, most to worse pages; so it is
kept apart (KnowledgeBase.read_titles) and only those two rules read it, while the indexed title stays "kb-<n>".
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from vcenter_mcp import kb, kb_store                   # noqa: E402

ARTICLES = {
    "kb-900001.md": "# NSX Edge deployment fails with error 'OVF certificate validation failed'\n\n"
                    "> Product: VMware NSX | Source: Broadcom KB 900001\n\n## Issue/Introduction\n"
                    "Deploying an NSX Edge node from NSX Manager fails and the task reports the OVF certificate error.\n",
    "kb-900002.md": "## Resolution\nNo title line here: the second line is a section, not a title.\n"
                    "The text under it is long enough to be kept as a section of its own.\n",
}


class TestTheFirstLineIsTheTitle(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with tarfile.open(os.path.join(self.dir, "addon.tar"), "w") as archive:
            for name, text in ARTICLES.items():
                data = text.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        self.kb = kb.KnowledgeBase(self.dir)
        self.kb.load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_title_is_read_and_the_indexed_one_is_the_id(self):
        self.assertEqual(self.kb.read_titles.get("kb-900001"),
                         "NSX Edge deployment fails with error 'OVF certificate validation failed'")
        self.assertNotIn("kb-900002", self.kb.read_titles)
        for position in self.kb.store.positions("kb-900001"):
            self.assertEqual(self.kb.store.section(position).title, "kb-900001")

    def test_the_failure_rule_sees_it(self):
        title = self.kb.read_titles.get("kb-900001", "kb-900001")
        self.assertTrue(kb.is_error_article("kb-900001", title))

    def test_it_survives_the_cache(self):
        # Read back from the JSON cache the first load wrote, not from this process's shared index.
        self.assertTrue(os.path.exists(os.path.join(self.dir, ".kb-index.json")))
        kb._SHARED.clear()
        again = kb.KnowledgeBase(self.dir)
        again.load()
        self.assertEqual(again.read_titles, self.kb.read_titles)

    def test_a_restart_from_the_disk_store_reads_the_same_titles(self):
        # Review R804-4: the disk store carried no read_titles, so the start that built it answered with the titles and
        # every restart after it without them (kb_store.FORMAT 3: a store written by main is built again).
        env = {"VC_KB_STORE": "disk", "VC_KB_CACHE": os.path.join(self.dir, ".disk.json")}
        with mock.patch.dict(os.environ, env):
            kb._SHARED.clear()
            first = kb.KnowledgeBase(self.dir)
            first.load()
            self.assertIsInstance(first.store, kb_store.DiskStore)
            kb._SHARED.clear()
            again = kb.KnowledgeBase(self.dir)
            again.load()
            self.assertIsInstance(again.store, kb_store.DiskStore)
            self.assertEqual(again.read_titles, first.read_titles)
            self.assertIn("kb-900001", again.read_titles)
            first.store.close()
            again.store.close()
        kb._SHARED.clear()


if __name__ == "__main__":
    unittest.main()
