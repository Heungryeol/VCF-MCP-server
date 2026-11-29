"""A figure caption in a manual passage (157, 2026-10-26).

The manuals are text taken from the PDF: "Figure 475: VCF Management Services Tile in VCF
Health" reached the screen as a bare line with no picture. It now says what the figure is
and on which page of the original it is.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_figure
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import KnowledgeBase, figure_notes  # noqa: E402

PAGE = (
    "# Monitor Your Environment with VCF Health\n\n"
    "## VCF Management Services Health in VCF Operations Health and Diagnostics (p.5341)\n\n"
    "From the VCF View you can see the summary of critical issues for management services.\n"
    "Figure 475: VCF Management Services Tile in VCF Health\n\n"
    "The VCF Management Services dashboard provides health metrics for components.\n")

KB = (
    "# Some KB article\n\n## Resolution\n\n"
    "Figure 1: a line that a KB article happens to start with stays as written in the article.\n")


class TestFigureNotes(unittest.TestCase):
    def test_the_line(self):
        self.assertEqual(figure_notes("A.\nFigure 475: Tile in VCF Health\nB.", "5341"),
                         "A.\n(그림: Tile in VCF Health — p.5341)\nB.")

    def test_the_caption_the_pdf_repeats(self):
        self.assertEqual(figure_notes("Figure 474: Structure of X Structure of X", "5341"),
                         "(그림: Structure of X — p.5341)")
        self.assertEqual(figure_notes("Figure 474: Structure of X\nStructure of X\nB.", "5341"),
                         "(그림: Structure of X — p.5341)\nB.")

    def test_a_figure_named_in_a_sentence_is_left_alone(self):
        line = "See Figure 569: Install Stage 2 Workflow . You can run the setup."
        self.assertEqual(figure_notes(line, "1"), line)

    def test_a_caption_run_into_the_next_sentence_is_left_alone(self):
        line = "Figure 17: Zonal datastore A zonal datastore is local to a single vSphere Zone."
        self.assertEqual(figure_notes(line, "1"), line)

    def test_without_a_page(self):
        self.assertEqual(figure_notes("- Figure 12. Some caption", ""), "- (그림: Some caption)")


class TestInAnAnswer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        with tarfile.open(os.path.join(cls.dir, "addon-figure.tar"), "w") as archive:
            for name, body in (("vcf91-monitor-your-environment-with-vcf-health.md", PAGE),
                               ("kb-990001.md", KB)):
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        cls.kb = KnowledgeBase(source=cls.dir, min_score=0.1).load()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_the_manual_page_says_where_the_figure_is(self):
        out = self.kb.answer("VCF Management Services Health 대시보드", limit=1, max_chars=2400, lean=True)
        text = str(out.get("data"))
        self.assertIn("(그림: VCF Management Services Tile in VCF Health — p.5341)", text)
        self.assertNotIn("Figure 475", text)
