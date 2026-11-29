"""#588-1 (admin QA on #588): a disk store damaged in the middle answered every document question with an exception,
and every start opened it again.

The admin overwrote 2,000 bytes at several places between 1/4 and 3/4 of the NSX file: `open_current` passed (the
meta table and the fingerprint were intact) and 5 of 5 questions ended in `IndexError: 15787`. The way it can happen
for real: `write` ran with synchronous=OFF and renamed the file without flushing it, so a VM that stops right after
indexing can leave a renamed file with part of its content missing.

  - write: the temporary file is flushed (fsync) before the rename, and `<file>.sha256` (its SHA-256) is written,
    flushed and renamed after it.
  - open_current: a file whose bytes do not match the checksum, or with no checksum beside it, is not opened; the
    start builds in memory and writes both again (as for another fingerprint).
  - DiskStore: every read takes a lock (four threads on one store failed with "bad parameter or other API misuse").

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_store_integrity_588
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from nsx_mcp import kb as kbmod, kb_store                         # noqa: E402
from nsx_mcp.kb import KnowledgeBase, MemoryStore               # noqa: E402

QUESTIONS = ("how long to keep a snapshot", "edge node upgrade order", "nsx manager log")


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


def load(folder: str) -> KnowledgeBase:
    env = {"NSX_KB_STORE": "disk", "NSX_KB_CACHE": os.path.join(folder, ".cache.json")}
    kbmod._SHARED.clear()
    with mock.patch.dict(os.environ, env):
        return KnowledgeBase(source=folder, min_score=0.5).load()


class TestADamagedFileIsNotUsed(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        build_tar(self.dir)
        self.path = os.path.join(self.dir, ".cache.store.sqlite")
        self.addCleanup(kbmod._SHARED.clear)

    def tearDown(self):
        self._tmp.cleanup()

    def answers(self, kb):
        return [kb.answer(q, limit=1, max_chars=1200) for q in QUESTIONS]

    def test_the_file_comes_with_its_checksum(self):
        kb = load(self.dir)
        self.assertIsInstance(kb.store, kb_store.DiskStore)
        self.assertTrue(os.path.isfile(self.path + ".sha256"))
        self.assertTrue(kb_store.intact(self.path))
        self.assertIsInstance(load(self.dir).store, kb_store.DiskStore)       # the next start opens it

    def damage(self):
        size = os.path.getsize(self.path)
        with open(self.path, "r+b") as handle:
            for at in (size // 4, size // 2, size * 3 // 4):
                handle.seek(at)
                handle.write(os.urandom(min(2000, size // 8)))

    def test_a_file_damaged_in_the_middle_is_built_again(self):
        first = self.answers(load(self.dir))
        kbmod._SHARED.clear()
        self.damage()
        self.assertFalse(kb_store.intact(self.path))
        self.assertIsNone(kb_store.open_current(self.path, KnowledgeBase(source=self.dir)._fingerprint()))
        again = load(self.dir)                         # no exception: built in memory, the file written again
        self.assertEqual(self.answers(again), first)
        self.assertTrue(kb_store.intact(self.path))
        self.assertIsInstance(load(self.dir).store, kb_store.DiskStore)

    def test_a_file_without_its_checksum_is_built_again(self):
        load(self.dir)
        os.remove(self.path + ".sha256")
        self.assertIsNone(kb_store.open_current(self.path, KnowledgeBase(source=self.dir)._fingerprint()))
        load(self.dir)
        self.assertTrue(kb_store.intact(self.path))

    def test_a_checksum_that_is_not_text_is_built_again(self):
        # One byte above 0x7f in <file>.sha256 turned the knowledge base off on every start (#609 QA 609-1).
        load(self.dir)
        with open(self.path + ".sha256", "r+b") as handle:
            handle.write(b"\x80")
        self.assertFalse(kb_store.intact(self.path))
        kb = load(self.dir)
        self.assertTrue(kb.available())
        self.assertEqual(len(self.answers(kb)), len(QUESTIONS))
        self.assertTrue(kb_store.intact(self.path))

    def test_a_word_in_every_section_is_found_at_once(self):
        store = load(self.dir).store
        self.assertIsInstance(store, kb_store.DiskStore)
        self.assertTrue(store.any_text_contains("the"))
        self.assertFalse(store.any_text_contains("zzzz-not-there"))

    def test_a_file_that_cannot_be_written_leaves_memory(self):
        with mock.patch.object(kb_store, "_fsync_and_hash", side_effect=OSError("disk full")):
            kb = load(self.dir)
        self.assertIsInstance(kb.store, MemoryStore)
        self.assertEqual(len(self.answers(kb)), len(QUESTIONS))
        self.assertEqual([n for n in os.listdir(self.dir) if ".tmp-" in n], [])


class TestThreads(unittest.TestCase):

    def test_four_threads_on_one_store(self):
        with tempfile.TemporaryDirectory() as folder:
            build_tar(folder)
            kb = load(folder)
            self.assertIsInstance(kb.store, kb_store.DiskStore)
            errors = []

            def ask():
                try:
                    for _ in range(30):
                        for q in QUESTIONS:
                            kb.search(q, limit=5)
                except Exception as exc:                # noqa: BLE001
                    errors.append(exc)
            threads = [threading.Thread(target=ask) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            kbmod._SHARED.clear()
            self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
