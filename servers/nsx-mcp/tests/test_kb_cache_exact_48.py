"""#48 (admin QA on #588, admin's decision 11-13): a start from the JSON cache must answer like the build that wrote it.

The cache rounded every posting weight to 4 places and left each section's index words out. Restored from it, the
knowledge base ranked differently from a fresh build: on the 1,568 document sentences 1,454 had other top-8 scores
(9 digits) and 3 answers changed (vCenter); the admin found 6 of 660 (vCenter) and 3 (NSX). 159 always starts from
the cache, CI always builds, so the two disagreed after every change to the bundle.

  - _write_cache keeps the weights whole (a float goes through JSON exactly); version 4.
  - _read_cache gives every section back its index words, from the postings (each word the build counted for a
    section has a posting there), so the file does not grow by the words a second time.
  - A version-3 cache is not read: the first start after the update builds and writes version 4.
  - kb_store.FORMAT 2: a disk store written from a version-3 start carried the rounded weights; it is written again.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_cache_exact_48
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from nsx_mcp import kb as kbmod                                   # noqa: E402
from nsx_mcp import kb_store                                      # noqa: E402
from nsx_mcp.kb import KnowledgeBase                              # noqa: E402

QUESTIONS = ("how long to keep a snapshot", "edge node upgrade order", "tier-0 gateway bgp", "nsx manager log")


def build_tar(directory: str) -> None:
    """Three short articles as Markdown files."""
    docs = {
        "kb-10001.md": "# Snapshot retention\n\n## Resolution\nKeep a snapshot no longer than 72 hours. Consolidate "
                       "snapshots after a backup. Large snapshot chains slow the virtual machine down.\n",
        "kb-10002.md": "# Upgrading NSX Edge nodes\n\n## Resolution\nUpgrade the edge nodes before the hosts. The upgrade "
                       "order is edge, hosts, then the NSX Manager cluster. Check the tier-0 gateway BGP sessions.\n",
        "kb-10003.md": "# NSX Manager log files\n\n## Resolution\nThe NSX Manager log is /var/log/syslog. The edge "
                       "node log is /var/log/syslog on the edge. Collect a support bundle for the manager log.\n",
    }
    for name, text in docs.items():
        with open(os.path.join(directory, name), "w", encoding="utf-8") as handle:
            handle.write(text)


class TestTheCacheIsTheBuild(unittest.TestCase):

    def setUp(self):
        # The JSON cache is what is tested: with the disk store on, a start opens the store file instead.
        self._store = os.environ.pop("NSX_KB_STORE", None)
        self.dir = tempfile.mkdtemp()
        build_tar(self.dir)
        kbmod._SHARED.clear()

    def tearDown(self):
        kbmod._SHARED.clear()
        shutil.rmtree(self.dir, ignore_errors=True)
        if self._store is not None:
            os.environ["NSX_KB_STORE"] = self._store

    def restored(self):
        kbmod._SHARED.clear()                 # a new process: the second instance reads the file, not the first one
        kb = KnowledgeBase(source=self.dir).load()
        return kb

    def test_weights_and_words_come_back_exactly(self):
        built = KnowledgeBase(source=self.dir).load()
        again = self.restored()
        self.assertEqual(dict(again._postings), dict(built._postings))      # every weight, not 4 places
        self.assertEqual([set(s.tokens) for s in again.sections], [set(s.tokens) for s in built.sections])
        self.assertTrue(all(s.tokens for s in again.sections))

    def test_the_answers_are_the_builds(self):
        built = KnowledgeBase(source=self.dir).load()
        first = {q: ([(s.kb_id, s.heading, f"{score:.9f}") for s, score in built.search(q, limit=8)], built.answer(q))
                 for q in QUESTIONS}
        again = self.restored()
        for q in QUESTIONS:
            with self.subTest(q=q):
                self.assertEqual([(s.kb_id, s.heading, f"{score:.9f}") for s, score in again.search(q, limit=8)],
                                 first[q][0])
                self.assertEqual(again.answer(q), first[q][1])

    def test_the_file_says_version_4_and_holds_whole_weights(self):
        KnowledgeBase(source=self.dir).load()
        with open(os.path.join(self.dir, ".kb-index.json"), encoding="utf-8") as handle:
            blob = json.load(handle)
        # 5 since #655 K-33 (the Markdown titles kept in read_titles); the whole weights of 4 are unchanged.
        self.assertEqual(blob["version"], 5)
        weights = [w for pairs in blob["postings"].values() for _, w in pairs]
        self.assertTrue(any(round(w, 4) != w for w in weights))

    def test_a_version_3_cache_is_built_again(self):
        KnowledgeBase(source=self.dir).load()
        path = os.path.join(self.dir, ".kb-index.json")
        with open(path, encoding="utf-8") as handle:
            blob = json.load(handle)
        blob["version"] = 3
        blob["postings"] = {t: [[p, round(w, 4)] for p, w in pairs] for t, pairs in blob["postings"].items()}
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(blob, handle)
        kb = KnowledgeBase(source=self.dir)
        self.assertFalse(kb._read_cache(kb._fingerprint()))
        self.restored()
        with open(path, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["version"], 5)

    def test_the_disk_store_format_moved_on(self):
        # 3 since #764 K-33 (R804-4): the store carries read_titles; one written before it is written again.
        self.assertEqual(kb_store.FORMAT, "3")


if __name__ == "__main__":
    unittest.main()
