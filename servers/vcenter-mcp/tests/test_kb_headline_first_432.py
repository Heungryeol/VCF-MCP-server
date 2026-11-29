"""Issue #432 (159, 2026-11-10): "ESXi 인증서 만료된다는데 교체 방법 알려줘" -- the first page of KB 322249
opened on "Resolution", with no KB number, title or link; the second page ("나머지 보여줘") had them.

The server's answer already carried the citation (`headline`, with the link), but (1) the two notes for a
page with Korean text (NOTE_LEAN_KO, NOTE_LEAN_MIXED) never told the model to paste it, unlike the other
three, and (2) `headline` sat behind `data` and `note` in the JSON. The headline and every route baseline
that compares it are unchanged; only the notes and the key order moved.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_headline_first_432
"""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import kb as kbmod                      # noqa: E402
from vcenter_mcp.kb import KnowledgeBase                 # noqa: E402


def _tar(files) -> str:
    directory = tempfile.mkdtemp()
    with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
        for name, blob in files:
            info = tarfile.TarInfo(name)
            info.size = len(blob)
            archive.addfile(info, io.BytesIO(blob))
    return directory


def sidecar_corpus() -> str:
    paragraph = " ".join(f"Clear unwanted data number {n} to free space on the datastore." for n in range(12))
    html = ("<html><body><h1>KB 900001 datastore full</h1>"
            f"<h2>Resolution</h2><p>{paragraph}</p></body></html>").encode("utf-8")
    ko = json.dumps({"Resolution": "필요 없는 데이터를 지워 공간을 확보합니다."}, ensure_ascii=False).encode("utf-8")
    return _tar((("kb-900001.html", html), ("ko/kb-900001.json", ko)))


def english_corpus() -> str:
    body = ("## Issue/Introduction\nSetting up an alarm for when a VM is running on a snapshot can be useful. "
            "It prevents a datastore from filling up unnoticed.\n"
            "## Cause\nVMs may consume all of the space on a datastore if snapshots are not consolidated.\n"
            "## Resolution\n"
            + " ".join(f"Step {n}: open the alarm definition and set the threshold as described here." for n in range(1, 40))
            + "\n").encode()
    return _tar((("kb-375439.md", body),))


def keys(out) -> list:
    return [k for k in out if not k.startswith("_")]


class TestTheNotesAllSayToPasteTheHeadline(unittest.TestCase):

    def test_every_lean_note_names_the_headline(self):
        for name in ("NOTE_LEAN", "NOTE_LEAN_VERBATIM", "NOTE_LEAN_LITERAL", "NOTE_LEAN_KO", "NOTE_LEAN_MIXED"):
            self.assertIn("`headline`", getattr(kbmod, name), name)

    def test_the_korean_notes_still_say_it_is_already_korean(self):
        self.assertIn("ALREADY Korean", kbmod.NOTE_LEAN_KO)
        self.assertNotIn("in English", kbmod.NOTE_LEAN_KO)
        self.assertIn("English passages: translate", kbmod.NOTE_LEAN_MIXED)


class TestTheCitationLeadsTheAnswer(unittest.TestCase):

    def test_a_korean_sidecar_page_says_paste_the_headline_and_leads_with_it(self):
        directory = sidecar_corpus()
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            out = kb.answer("KB 900001 해결 방법 알려줘", max_chars=1000, lean=True)
            self.assertEqual(out["note"], kbmod.NOTE_LEAN_KO)
            self.assertEqual(out["headline"], "KB 900001 · Resolution")        # the baseline compares headlines
            self.assertLess(keys(out).index("headline"), keys(out).index("data"))
            self.assertLess(keys(out).index("headline"), keys(out).index("note"))
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_headline_then_summary_then_the_passages_on_a_16k_opening_page(self):
        directory = english_corpus()
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            kb.translate_cap = 2400
            out = kb.answer("KB 375439 해결 방법 알려줘", max_chars=2400, lean=True)
            order = keys(out)
            self.assertEqual(order[:3], ["status", "ok", "source"])
            self.assertLess(order.index("headline"), order.index("summary"))
            self.assertLess(order.index("summary"), order.index("data"))
            self.assertLess(order.index("headline"), order.index("note"))
            self.assertEqual(out["source_url"], "https://knowledge.broadcom.com/external/article/375439")
            self.assertLess(order.index("source_url"), order.index("data"))
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_the_keys_and_values_are_the_same_only_the_order_moved(self):
        directory = english_corpus()
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            kb.translate_cap = 2400
            out = kb.answer("KB 375439 해결 방법 알려줘", max_chars=2400, lean=True)
            self.assertEqual(sorted(keys(out)), sorted(set(keys(out))))
            for key in ("headline", "data", "note"):
                self.assertTrue(out[key], key)
            self.assertEqual(out["headline"], "KB 375439 · Resolution")
        finally:
            shutil.rmtree(directory, ignore_errors=True)


class TestCitationFirstHelper(unittest.TestCase):

    def test_the_order_changes_in_place_and_nothing_else(self):
        out = {"data": [1], "note": "n", "headline": "h", "next": ["x"], "summary": "s", "source": "kb", "ok": True, "status": 200}
        before = dict(out)
        same = out
        KnowledgeBase._citation_first(out)
        self.assertIs(out, same)
        self.assertEqual(out, before)
        self.assertEqual(list(out), ["status", "ok", "source", "headline", "summary", "data", "note", "next"])


if __name__ == "__main__":
    unittest.main()
