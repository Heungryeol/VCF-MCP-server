"""Korean sidecars for a section the index cut into several chunks (2026-10-23).

A long section is indexed as several chunks under one heading (KB 344682 has three
"Resolution" chunks). One Korean text per heading landed on every chunk, so a page of
two chunks showed the same Korean twice. A list gives each chunk its own text, in order.
And a sidecar line is served as written: cutting it at ". " split a quoted error in two.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_ko_chunks
"""
from __future__ import annotations

import io
import json
import logging
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import KnowledgeBase, shape_excerpt   # noqa: E402

STEPS = "".join(f"<p>{n}. Step {n}: check the vmkernel adapter and the uplink of host number {n} "
                f"before the next migration, and write down what you changed on it.</p>"
                for n in range(1, 61))
HTML = ("<html><head><title>vMotion fails</title></head><body>"
        "<h2>Issue/Introduction</h2><p>vMotion fails with an error on the vMotion network of the hosts.</p>"
        f"<h2>Resolution</h2>{STEPS}</body></html>")


def _corpus(sidecar=None):
    directory = tempfile.mkdtemp()
    members = [("kb-900010.html", HTML.encode("utf-8"))]
    if sidecar is not None:
        members.append(("ko/kb-900010.json", json.dumps(sidecar, ensure_ascii=False).encode("utf-8")))
    with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
        for name, blob in members:
            info = tarfile.TarInfo(name)
            info.size = len(blob)
            archive.addfile(info, io.BytesIO(blob))
    return directory


def _chunks(kb, heading):
    return [kb.sections[p] for p in kb._by_id["kb-900010"] if kb.sections[p].heading == heading]


class TestChunkLists(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        directory = _corpus()
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            cls.count = len(_chunks(kb, "Resolution"))
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_the_fixture_has_several_chunks(self):
        self.assertGreaterEqual(self.count, 2)

    def test_each_chunk_gets_its_own_text(self):
        texts = [f"{i + 1}번째 조각의 한국어입니다." for i in range(self.count)]
        directory = _corpus({"Resolution": texts, "Issue/Introduction": "vMotion 이 실패합니다."})
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            chunks = _chunks(kb, "Resolution")
            self.assertEqual([c.text for c in chunks], texts)
            self.assertTrue(all("Step" in c.english for c in chunks))
            self.assertIn("kb-900010", kb.pre_translated)
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_a_list_of_the_wrong_length_leaves_the_heading_in_english(self):
        directory = _corpus({"Resolution": ["하나뿐입니다."] * (self.count + 1),
                             "Issue/Introduction": "vMotion 이 실패합니다."})
        try:
            with self.assertLogs("vcenter_mcp.kb", level=logging.WARNING) as logs:
                kb = KnowledgeBase(source=directory, min_score=0.5).load()
            self.assertTrue(any("left in English" in line for line in logs.output), logs.output)
            self.assertTrue(all("Step" in c.text for c in _chunks(kb, "Resolution")))
            self.assertEqual(_chunks(kb, "Issue/Introduction")[0].text, "vMotion 이 실패합니다.")
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_an_empty_entry_drops_the_list(self):
        directory = _corpus({"Resolution": ["가"] + [""] * (self.count - 1)})
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            self.assertTrue(all("Step" in c.text for c in _chunks(kb, "Resolution")))
        finally:
            shutil.rmtree(directory, ignore_errors=True)


class TestAsWritten(unittest.TestCase):

    def test_a_quoted_error_stays_on_its_line(self):
        text = ("vSphere Client 로그인이 다음 메시지와 함께 실패합니다:\n"
                '"User account is locked. Please contact your administrator."')
        shaped = shape_excerpt(text, as_written=True)
        self.assertIn('- "User account is locked. Please contact your administrator."', shaped)
        cut = shape_excerpt(text)
        self.assertNotIn('- "User account is locked. Please contact your administrator."', cut)

    def test_code_lines_still_fence(self):
        shaped = shape_excerpt("root 로 로그인한 뒤 실행합니다:\n\x04/etc/init.d/hostd restart", as_written=True)
        self.assertIn("```", shaped)
        self.assertIn("/etc/init.d/hostd restart", shaped)


if __name__ == "__main__":
    unittest.main()
