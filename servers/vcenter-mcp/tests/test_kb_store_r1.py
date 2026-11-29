"""#48 R1: the knowledge base keeps its sections and inverted index behind a store (MemoryStore).

The design (issue #48, 2026-11-12, admin answer the same day) keeps one engine and two stores: ranking, answers,
paging and chips stay in kb.py; only where the sections and postings are read from changes. R1 moves the read path
onto the store's methods with the answers unchanged (byte for byte on the document sentences of the test, regress
and 159 question files); R2 adds a store on disk with the same methods.

  - MemoryStore: count, section, all_sections, position_of, positions, has, doc_ids, postings, df.
  - KnowledgeBase.store holds one; `sections`, `_postings` and `_by_id` are properties on it for the build path,
    the scripts, the tests and the Ops VKS module.
  - The read path never touches the containers: TestTheReadPath reads kb.py and fails on a new direct use, so a
    DiskStore in R2 cannot be bypassed by a later change.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_store_r1
"""
from __future__ import annotations

import ast
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import kb as kbmod                                   # noqa: E402
from vcenter_mcp.kb import KnowledgeBase, MemoryStore, Section       # noqa: E402

# The functions that fill the store. Everything else in KnowledgeBase reads it through its methods.
BUILD = {"__init__", "_read_cache", "_write_cache", "load", "_load", "_strip_summary_markers", "_build", "_build_memory",
         "_apply_korean", "_add_document", "_resolve_links", "_index",
         "sections", "_postings", "_by_id", "_own_store"}           # the compatibility properties themselves


def store_of(*rows):
    """A MemoryStore holding (kb_id, heading) rows in this order, with a posting per heading word."""
    store = MemoryStore()
    for kb_id, heading in rows:
        position = len(store.sections)
        store.sections.append(Section(kb_id=kb_id, title=kb_id, heading=heading, text=heading, source="t"))
        store.by_id[kb_id].append(position)
        for word in heading.lower().split():
            store.postings_map[word][position] = 1.0 + position
    return store


class TestMemoryStore(unittest.TestCase):

    def setUp(self):
        self.store = store_of(("kb-1", "Issue"), ("kb-1", "Resolution steps"), ("vcf91-x", "Resolution"))

    def test_sections_by_position(self):
        self.assertEqual(self.store.count(), 3)
        self.assertEqual(self.store.section(1).heading, "Resolution steps")
        self.assertEqual(self.store.section(-1).kb_id, "vcf91-x")         # list indexing, as the paging code had
        self.assertEqual(self.store.position_of(self.store.section(2)), 2)
        with self.assertRaises(ValueError):
            self.store.position_of(Section(kb_id="kb-9", title="", heading="", text="", source=""))
        self.assertEqual([s.heading for s in self.store.all_sections()], ["Issue", "Resolution steps", "Resolution"])

    def test_documents(self):
        self.assertEqual(self.store.positions("kb-1"), [0, 1])
        self.assertTrue(self.store.has("kb-1"))
        self.assertEqual(list(self.store.doc_ids()), ["kb-1", "vcf91-x"])

    def test_an_id_it_does_not_hold_is_not_added(self):
        # The defaultdict behind `_by_id` added a key on `self._by_id[id]`; the store only reads.
        self.assertEqual(self.store.positions("kb-404"), [])
        self.assertFalse(self.store.has("kb-404"))
        self.assertNotIn("kb-404", list(self.store.doc_ids()))

    def test_postings(self):
        self.assertEqual(self.store.postings("resolution"), {1: 2.0, 2: 3.0})
        self.assertEqual(self.store.df("resolution"), 2)
        self.assertEqual(self.store.postings("absent"), {})
        self.assertEqual(self.store.df("absent"), 0)
        self.assertNotIn("absent", self.store.postings_map)


class TestTheKnowledgeBaseUsesItsStore(unittest.TestCase):

    def test_the_old_names_are_the_store(self):
        kb = KnowledgeBase("")
        self.assertIsInstance(kb.store, MemoryStore)
        self.assertIs(kb.sections, kb.store.sections)
        self.assertIs(kb._postings, kb.store.postings_map)
        self.assertIs(kb._by_id, kb.store.by_id)
        rows = [Section(kb_id="kb-7", title="t", heading="h", text="x", source="s")]
        kb.sections = rows                                              # the build path and tests assign
        self.assertIs(kb.store.sections, rows)
        self.assertEqual(kb.store.count(), 1)

    def test_instances_share_one_store(self):
        # _SHARED hands a second instance on the same folder the built index: now the store object itself.
        self.assertIn("store", kbmod._SHARED_FIELDS)
        for gone in ("sections", "_postings", "_by_id"):
            self.assertNotIn(gone, kbmod._SHARED_FIELDS)

    def test_a_loaded_store_answers_like_the_old_names(self):
        kb = KnowledgeBase("")
        kb.store = store_of(("kb-1", "Issue"), ("kb-1", "Resolution steps"))
        self.assertTrue(kb.available())
        self.assertTrue(kb.has("kb-1"))
        self.assertEqual([s.heading for s in kb.sections_of("kb-1")], ["Issue", "Resolution steps"])
        self.assertEqual(kb.first_section("kb-1").heading, "Issue")
        self.assertFalse(kb.has("kb-2"))


class TestTheReadPath(unittest.TestCase):

    def test_no_direct_use_of_the_containers(self):
        path = kbmod.__file__
        source = open(path, encoding="utf-8").read()
        lines = source.splitlines()
        tree = ast.parse(source)
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "KnowledgeBase")
        # The store's own containers too: `self.store.sections[...]` bypasses a DiskStore as surely (#583 QA P3-1).
        direct = re.compile(r"self\.(sections|_by_id|_postings)\b|self\.store\.(sections|by_id|postings_map)\b")
        found = [f"{fn.name}:{i + 1}: {lines[i].strip()}"
                 for fn in cls.body if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name not in BUILD
                 for i in range(fn.lineno - 1, fn.end_lineno) if direct.search(lines[i])]
        self.assertEqual(found, [], "the read path must call self.store (#48 R1), not the containers")


if __name__ == "__main__":
    unittest.main()
