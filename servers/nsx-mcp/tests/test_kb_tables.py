"""A table the PDF extraction broke is not printed as fragments.

Table 47 of the Edge Cluster Models page came out as "vCenter or NSX
Manager. | management by using VCF size might not have the best" rows: the
wrapped cells became rows of their own. Laid out as a markdown table it
could not be read (2026-10-07). The notice replaces it, and the scraps
that follow it are swallowed until the next real paragraph.
"""
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from nsx_mcp.kb import (KnowledgeBase, _table, _fence_commands, _BROKEN_TABLE,   # noqa: E402
                        _cut_at_boundary, shape_excerpt)


class TestBrokenTables(unittest.TestCase):
    def test_a_regular_table_is_laid_out(self):
        rows = ["Shutdown Order | SDDC Component", "1 | Virtualized customer workloads",
                "2 | Protection and recovery", "4 | NSX Edge nodes"]
        out = _table(rows)
        self.assertTrue(out.startswith("| Shutdown Order | SDDC Component |"))
        self.assertIn("| --- | --- |", out)

    def test_a_ragged_table_becomes_a_notice(self):
        rows = ["Model | Attributes | Benefits | Implications",
                "NSX Edge Virtual Appliance | Can be deployed by using | Automated password | Workloads with small packet",
                "vCenter or NSX Manager. | management by using VCF size might not have the best",
                "Centralized password",
                "management through VCF | Protected by vSphere HA."]
        self.assertTrue(_table(rows).startswith(_BROKEN_TABLE))

    def test_scraps_after_a_broken_table_are_swallowed(self):
        lines = ["Table 47: NSX Edge Form Factors in VMware Cloud Foundation",
                 "$ROW$ Model | Attributes | Benefits | Implications",
                 "$ROW$ NSX Edge Virtual Appliance | Can be deployed by using | Automated password | Workloads",
                 "$ROW$ vCenter or NSX Manager. | management by using VCF",
                 "$ROW$ Centralized password",
                 "- | Supports four (4) data path",
                 "$ROW$ virtual NICs. | vSphere HA.",
                 "$ROW$ | Xlarge size supports the | | Easy to scale up by",
                 "**Profile (requires version**",
                 "9.1.1).",
                 "NSX Edge Cluster Models are a grouping of one or more NSX Edge nodes, representing a pool of capacity for NSX network services.",
                 "$ROW$ Name | Value", "$ROW$ a | 1", "$ROW$ b | 2"]
        out = _fence_commands(lines)
        self.assertEqual(out.count(_BROKEN_TABLE), 1, out)
        self.assertNotIn("virtual NICs", out)
        self.assertNotIn("9.1.1)", out)
        self.assertIn("NSX Edge Cluster Models are a grouping", out)
        self.assertIn("| Name | Value |", out)     # a real table after the paragraph survives


class TestARowIsNeverSplitOverPages(unittest.TestCase):
    """The Bare-Metal row of Table 47 opened the second chunk of the page.
    The page before it had 485 characters to spare, so the row's first two
    cells went out as a preview, and the next page opened with the rest of
    the row under a two-column header made of those cells (2026-10-07)."""

    ROW = ("NSX Edge Bare-Metal Appliance | Physical server where the NSX Edge "
           "software is installed by mounting the ISO. After the image "
           "installation, it requires manual registration. | Automated password "
           "management. Independent from ESX lifecycle. | Has hardware "
           "compatibility requirements. Must be manually deployed.")

    def test_a_passage_that_opens_with_a_long_row_yields_nothing(self):
        text = self.ROW + "\nNSX Edge Cluster Models are a grouping of nodes."
        self.assertEqual(_cut_at_boundary(text, 120), "")

    def test_the_cut_moves_back_to_before_the_row(self):
        text = "An NSX Edge node can be deployed as a virtual appliance.\n" + self.ROW
        cut = _cut_at_boundary(text, 160)
        self.assertEqual(cut, "An NSX Edge node can be deployed as a virtual appliance.")

    def test_a_row_that_fits_stays_whole(self):
        text = "Model | Attributes\n" + self.ROW + "\nMore text follows here."
        self.assertTrue(_cut_at_boundary(text, len(self.ROW) + 40).endswith("deployed."))


class TestALongPageReadsOnPastItsFirstChunk(unittest.TestCase):
    """A manual page longer than one chunk is indexed as several sections
    that all carry the page title as their heading. Shipped sections were
    tracked by heading, so once the first chunk had gone out the rest
    counted as shipped too: the answer ended with "문서의 끝입니다" while
    four chunks of p.790 remained, and a table that opened the third chunk
    lost its header to the chunk before (2026-10-07)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        paragraphs = [f"Paragraph {n} of the page explains one more aspect of the "
                      f"Edge cluster model in enough words to fill a line or two of text."
                      for n in range(1, 60)]
        header = "Deployment Model | Attributes | Benefits | Implications"
        rows = [f"Model {n} | Suited to the {w} case. Uses the {w} cluster model. | "
                f"Allows for the {w} footprint. Supports all domains. | "
                f"No protection against a {w} failure. Throughput is limited to the {w} rack."
                for n, w in enumerate("alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo".split(), start=1)]
        body = "\n".join(paragraphs[:20]) + "\nTable 48: Edge Cluster Models\n" + header + "\n" + "\n".join(rows) + "\n" + "\n".join(paragraphs[20:])
        page = ("<html><head><title>NSX Edge Cluster Models</title></head><body>"
                "<h1>NSX Edge Cluster Models</h1>" + "".join(f"<p>{line}</p>" for line in body.split("\n")) + "</body></html>")
        raw = page.encode()
        with tarfile.open(os.path.join(self.dir, "vcf91-docs-test.tar"), "w") as archive:
            info = tarfile.TarInfo("vcf91-nsx-edge-cluster-models.html")
            info.size = len(raw)
            archive.addfile(info, io.BytesIO(raw))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_every_chunk_is_reached_and_every_table_page_has_its_header(self):
        chunks = [s for s in self.kb.sections if s.kb_id.startswith("vcf91-nsx-edge")]
        self.assertGreater(len(chunks), 3, [len(s.text) for s in chunks])
        out = self.kb.answer("Edge 클러스터 모델을 알려줘", max_chars=2400, lean=True)
        self.assertIsNotNone(out)
        pages = [out]
        page = out.get("_continue")
        while page and len(pages) < 30:
            out = self.kb.continue_from(page, max_chars=2400, lean=True)
            pages.append(out)
            page = out.get("_continue")
        text = "\n".join(r["excerpt"] for p in pages for r in p["data"])
        self.assertIn("Paragraph 59 ", text, len(pages))     # read to the end
        for n in range(1, 12):
            self.assertEqual(text.count(f"| Model {n} |"), 1, n)
        for p in pages:
            body = "\n".join(r["excerpt"] for r in p["data"])
            lines = body.split("\n")
            for j, line in enumerate(lines):
                if line.startswith("| --- |"):
                    self.assertTrue(lines[j - 1].startswith("| Deployment Model |"), lines[j - 1])


class TestTheLayoutFlagSurvivesACommand(unittest.TestCase):
    """shape_excerpt(prose=True) reused the name `prose` for the sentence
    after a command, so once a command had gone by the page layout was off
    and the label markers leaked to the screen as "§ Cluster Configuration"
    (2026-10-07)."""

    def test_no_marker_leaks_after_a_command_line(self):
        text = ("Run this command: esxcli vsan cluster get\n"
                "Cluster Configuration\nSite Disaster Tolerance\nFailures to Tolerate\n"
                "Two-node cluster\nThe policy applies to every object in the cluster.")
        out = shape_excerpt(text, prose=True)
        self.assertNotIn("§", out, out)
        self.assertNotIn("¶", out, out)
        self.assertIn("- Cluster Configuration", out, out)


if __name__ == "__main__":
    unittest.main()


class TestLegacyNumbers(unittest.TestCase):
    """옛 VMware 번호와 지금 Broadcom 번호는 같은 문서다 (kb.py 는 vcenter 와 같은
    파일이므로 여기서도 지킨다, 2026-10-13)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        body = ("<html><head><title>VMware support for open-vm-tools</title></head>"
                "<body><h1>VMware support for open-vm-tools</h1>"
                "<p>Intro paragraph that is long enough to be indexed as a real section.</p>"
                "<h2>Support policy</h2><p>open-vm-tools is supported through the "
                "operating system vendor. Install the package from the distribution "
                "and keep it current with the guest patches.</p>"
                "</body></html>")
        with tarfile.open(os.path.join(self.dir, "kb.tar"), "w") as archive:
            data = body.encode()
            info = tarfile.TarInfo(name="kb-2073803.html")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=1_000).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_either_number_opens_the_loaded_file(self):
        self.assertEqual(self.kb.article_id_in("KB 313456"), "kb-2073803")
        self.assertEqual(self.kb.article_id_in("KB 2073803"), "kb-2073803")
        self.assertEqual(self.kb.article_id_in("KB 2004018"), "")
