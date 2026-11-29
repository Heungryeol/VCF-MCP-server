"""#48 R2: the knowledge base on disk (kb_store.DiskStore), the same answers as in memory.

VC_KB_STORE=disk keeps the sections and the inverted index in one SQLite file (VC_KB_STORE_PATH, by default beside
the JSON cache: <cache>.store.sqlite). The first load builds in memory as before and writes the file; later loads open it when it
was written from the same files. The engine is the one in kb.py; only the store differs (#48 R1, MemoryStore).

On the repository's bundles: every vCenter and NSX test passes with VC_KB_STORE=disk / NSX_KB_STORE=disk, kb-line
and route-t10 have no diff, the demo dry-runs flag nothing, and 1,558 document sentences give byte-identical search
scores, answers and continuation pages (the PR body says how).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_store_r2
"""
from __future__ import annotations

import io
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from vcenter_mcp import kb as kbmod, kb_store                         # noqa: E402
from vcenter_mcp.kb import KnowledgeBase, MemoryStore               # noqa: E402
from test_kb import UPGRADE, build_tar                               # noqa: E402

QUESTIONS = ("snapshot retention", "how long to keep a snapshot", "ESXi upgrade requirements", "KB 2150152",
             "Removing an old snapshot", "nothing like this anywhere")


def load(folder: str, disk: bool, path: str = "") -> KnowledgeBase:
    # A JSON cache of its own for each mode: a cache-restored index has no Section.tokens and 4-decimal weights
    # (reported on #48, 11-13), so the two would differ for that reason alone.
    env = {"VC_KB_STORE": "disk" if disk else "memory",
           "VC_KB_CACHE": os.path.join(folder, ".cache-disk.json" if disk else ".cache-memory.json")}
    if path:
        env["VC_KB_STORE_PATH"] = path
    kbmod._SHARED.clear()
    with mock.patch.dict(os.environ, env):
        return KnowledgeBase(source=folder, min_score=0.5).load()


class TestTheSameAnswers(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        build_tar(self.dir)
        self.addCleanup(kbmod._SHARED.clear)

    def tearDown(self):
        self._tmp.cleanup()

    def test_disk_answers_as_memory_does(self):
        memory = load(self.dir, disk=False)
        disk = load(self.dir, disk=True)
        self.assertIsInstance(memory.store, MemoryStore)
        self.assertIsInstance(disk.store, kb_store.DiskStore)
        self.assertTrue(os.path.isfile(os.path.join(self.dir, ".cache-disk.store.sqlite")))
        for q in QUESTIONS:
            with self.subTest(q=q):
                self.assertEqual([(s.kb_id, s.heading, round(v, 9)) for s, v in disk.search(q, limit=5)],
                                 [(s.kb_id, s.heading, round(v, 9)) for s, v in memory.search(q, limit=5)])
                self.assertEqual(disk.answer(q, limit=1, max_chars=1200), memory.answer(q, limit=1, max_chars=1200))
        self.assertEqual(disk.status()["sections"], memory.status()["sections"])
        self.assertEqual(disk.documents, memory.documents)

    def test_the_methods_agree(self):
        memory = load(self.dir, disk=False).store
        disk = load(self.dir, disk=True).store
        self.assertEqual(disk.count(), memory.count())
        for p in range(memory.count()):
            self.assertEqual(disk.section(p), memory.section(p))
        self.assertEqual(disk.section(-1), memory.section(-1))
        self.assertEqual(list(disk.doc_ids()), list(memory.doc_ids()))
        for doc in memory.doc_ids():
            self.assertEqual(disk.positions(doc), memory.positions(doc))
            self.assertTrue(disk.has(doc))
        self.assertEqual(disk.positions("kb-404"), [])
        self.assertFalse(disk.has("kb-404"))
        for term in list(memory.postings_map)[:200] + ["absent-term"]:
            self.assertEqual(disk.postings(term), memory.postings(term))   # float64: the same weights
            self.assertEqual(disk.df(term), memory.df(term))
        self.assertEqual(disk.position_of(memory.section(1)), memory.position_of(memory.section(1)))
        for needle in ("72 hours", "interoperability", "ESXi".lower(), "not in any section"):
            self.assertEqual(disk.any_text_contains(needle), memory.any_text_contains(needle), needle)
        self.assertEqual(len(disk.sections), len(memory.sections))
        self.assertEqual(disk.by_id, dict(memory.by_id))


class TestASharedStoreIsNotChanged(unittest.TestCase):
    """#583 admin QA P3-2: with _SHARED handing one store to every instance on a folder, assigning a container or a
    failed second load() emptied all of them; before R1 an assignment rebound only that instance's attribute."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        build_tar(self.dir)
        self.addCleanup(kbmod._SHARED.clear)

    def tearDown(self):
        self._tmp.cleanup()

    def pair(self, disk=False):
        first = load(self.dir, disk=disk)
        env = {"VC_KB_STORE": "disk" if disk else "memory",
               "VC_KB_CACHE": os.path.join(self.dir, ".cache-disk.json" if disk else ".cache-memory.json")}
        with mock.patch.dict(os.environ, env):
            second = KnowledgeBase(source=self.dir, min_score=0.5).load()          # shared, not cleared
        self.assertIs(second.store, first.store)
        return first, second

    def test_assigning_a_container_changes_only_that_instance(self):
        for disk in (False, True):
            with self.subTest(disk=disk):
                first, second = self.pair(disk)
                second.sections = []
                self.assertFalse(second.available())
                self.assertTrue(first.available())
                self.assertTrue(first.answer("snapshot retention", limit=1))
                third = load_shared(self.dir, disk)
                self.assertTrue(third.available())

    def test_a_failed_load_changes_only_that_instance(self):
        first, second = self.pair()
        with mock.patch.object(KnowledgeBase, "_load", side_effect=OSError("gone")):
            second.load()
        self.assertFalse(second.available())
        self.assertTrue(first.available())

    def test_loading_again_does_not_double_the_sections(self):
        kb = load(self.dir, disk=False)
        count = kb.store.count()
        kbmod._SHARED.clear()
        with mock.patch.dict(os.environ, {"VC_KB_CACHE": os.path.join(self.dir, ".cache-memory.json")}):
            kb.load()
        self.assertEqual(kb.store.count(), count)


def load_shared(folder: str, disk: bool) -> KnowledgeBase:
    """Another instance on the folder without clearing _SHARED."""
    env = {"VC_KB_STORE": "disk" if disk else "memory",
           "VC_KB_CACHE": os.path.join(folder, ".cache-disk.json" if disk else ".cache-memory.json")}
    with mock.patch.dict(os.environ, env):
        return KnowledgeBase(source=folder, min_score=0.5).load()


class TestTheFile(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        build_tar(self.dir)
        self.path = os.path.join(self.dir, ".cache-disk.store.sqlite")      # beside load()'s cache file
        self.addCleanup(kbmod._SHARED.clear)

    def tearDown(self):
        self._tmp.cleanup()

    def test_a_second_load_opens_the_file_without_building(self):
        load(self.dir, disk=True)
        with mock.patch.object(KnowledgeBase, "_build_memory", side_effect=AssertionError("built again")):
            again = load(self.dir, disk=True)
        self.assertIsInstance(again.store, kb_store.DiskStore)
        self.assertTrue(again.available())
        self.assertTrue(again.has("kb-2150152"))
        self.assertEqual(again.pre_translated, load(self.dir, disk=False).pre_translated)

    def test_changed_files_build_it_again(self):
        first = load(self.dir, disk=True)
        with open(os.path.join(self.dir, "kb-extra.md"), "w", encoding="utf-8") as handle:
            handle.write(UPGRADE.replace("ESXi upgrade", "vCenter patch"))
        second = load(self.dir, disk=True)
        self.assertGreater(second.store.count(), first.store.count())
        self.assertTrue(second.has("kb-extra"))
        self.assertIsInstance(second.store, kb_store.DiskStore)

    def test_a_broken_file_is_not_used(self):
        with open(self.path, "wb") as handle:
            handle.write(b"not a database")
        kb = load(self.dir, disk=True)
        self.assertTrue(kb.available())
        self.assertIsInstance(kb.store, kb_store.DiskStore)              # rebuilt over it
        self.assertEqual(kb.store.format, kb_store.FORMAT)

    def test_another_format_is_not_used(self):
        load(self.dir, disk=True)
        db = sqlite3.connect(self.path)
        db.execute("UPDATE meta SET value='0' WHERE key='format'")
        db.commit()
        db.close()
        self.assertIsNone(kb_store.open_current(self.path, KnowledgeBase(self.dir)._fingerprint()))

    def test_a_store_that_cannot_be_written_leaves_memory(self):
        with mock.patch.object(kb_store, "write", side_effect=OSError("read-only")):
            kb = load(self.dir, disk=True)
        self.assertIsInstance(kb.store, MemoryStore)
        self.assertTrue(kb.answer("snapshot retention", limit=1))

    def test_its_own_path(self):
        other = os.path.join(self.dir, "elsewhere.sqlite")
        load(self.dir, disk=True, path=other)
        self.assertTrue(os.path.isfile(other))
        self.assertFalse(os.path.exists(self.path))

    def test_no_temporary_file_is_left(self):
        load(self.dir, disk=True)
        self.assertEqual([n for n in os.listdir(self.dir) if ".tmp-" in n], [])

    def test_memory_stays_the_default(self):
        with mock.patch.dict(os.environ, {"VC_KB_CACHE": os.path.join(self.dir, ".cache.json")}):
            os.environ.pop("VC_KB_STORE", None)
            kbmod._SHARED.clear()
            kb = KnowledgeBase(source=self.dir, min_score=0.5).load()
        self.assertIsInstance(kb.store, MemoryStore)
        self.assertEqual([n for n in os.listdir(self.dir) if n.endswith(".sqlite")], [])

    def test_the_cli_builds_and_reports(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"VC_KB_CACHE": os.path.join(self.dir, ".cache.json")}), redirect_stdout(out):
            self.assertEqual(kb_store.main(["build", self.dir, self.path]), 0)
            self.assertEqual(kb_store.main(["stat", self.path]), 0)
        self.assertIn('"sections"', out.getvalue())
        self.assertIsNotNone(kb_store.open_current(self.path, KnowledgeBase(self.dir)._fingerprint()))


if __name__ == "__main__":
    unittest.main()
