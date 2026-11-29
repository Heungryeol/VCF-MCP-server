"""Issue #764 K-22: the words of a chip's title are not what the chip asks.

  "Capacity Summary Dashboard (p.5959) 보여줘" read "Summary" in the title as a request for the outline and opened the outline of
  the manual (p.5942 · 개요) instead of the page it names. What is not the page's own title is the ask: "보여줘" opens the page,
  "요약해줘" is still the outline, before or after the "(p.N)".

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_chip_title_is_not_the_ask_764
"""
import asyncio
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                    # noqa: E402
from vcenter_mcp.config import Config                  # noqa: E402
from vcenter_mcp.kb import _asked_apart_from_the_title, wants_outline   # noqa: E402
from vcenter_mcp.spec_index import ApiIndex            # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result   # noqa: E402


def _page(title, *sections):
    return f"<html><head><title>{title}</title></head><body>" + "".join(f"<h2>{h}</h2><p>{t}</p>" for h, t in sections) + "</body></html>"


FILES = {
    "vcf91-capacity-overview.html": _page(
        "Capacity Overview",
        ("Capacity Overview (p.5942)", "Capacity overview of the VCF Operations dashboards."),
        ("Capacity Summary Dashboard (p.5959)", "The summary dashboard shows the capacity used and remaining.")),
}


class TestTheTitleIsNotTheAsk(unittest.TestCase):

    HEADING = "Capacity Summary Dashboard (p.5959)"

    def test_the_words_of_the_title_are_not_the_ask(self):
        self.assertFalse(wants_outline(_asked_apart_from_the_title("Capacity Summary Dashboard (p.5959) 보여줘", self.HEADING)))
        self.assertTrue(wants_outline(_asked_apart_from_the_title("Capacity Summary Dashboard (p.5959) 요약해줘", self.HEADING)))

    def test_an_ask_written_before_the_page_mark_still_counts(self):
        # #815 QA Q815-3: the ask is what is not the title, wherever it stands.
        for text in ("Capacity Summary Dashboard 요약해줘 (p.5959)", "요약해줘 Capacity Summary Dashboard (p.5959)",
                     "summarize Capacity Summary Dashboard (p.5959)"):
            with self.subTest(text=text):
                self.assertTrue(wants_outline(_asked_apart_from_the_title(text, self.HEADING)), text)
        # Only whole words of the heading go: "summarize" is not "Summary".
        self.assertTrue(wants_outline(_asked_apart_from_the_title("summarize Datastore Summary Tab (p.4713)",
                                                                  "Datastore Summary Tab (p.4713)")))

    def test_a_heading_with_no_outline_word_changes_nothing(self):
        for text in ("vCenter 업그레이드 절차 요약해줘", "VCF 9.1 문서 p.5942 · 개요 요약해줘", "요약해줘 p.68"):
            with self.subTest(text=text):
                self.assertEqual(_asked_apart_from_the_title(text, "Backup Service (p.68)"), text)

    def test_the_chip_opens_the_page_and_the_summary_ask_the_outline(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with tarfile.open(os.path.join(tmp, "docs.tar"), "w") as archive:
            for name, body in FILES.items():
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        demo_dryrun.build(2800)
        config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True, lean_tools=True,
                        turn_memory="global", kb_source=tmp, kb_min_score=0.5)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        svc = ToolService(config, index, demo_dryrun.Rest())
        svc.vim = demo_dryrun.Vim()

        def ask(sentence):
            return slim_result(asyncio.run(svc.query(request=sentence, limit=15)))
        page = ask("Capacity Summary Dashboard (p.5959) 보여줘")
        self.assertIn("p.5959", str(page.get("headline")), page)
        self.assertNotIn("개요", str(page.get("headline")), page)
        for sentence in ("Capacity Summary Dashboard (p.5959) 요약해줘", "요약해줘 Capacity Summary Dashboard (p.5959)",
                         "Capacity Summary Dashboard 요약해줘 (p.5959)", "summarize Capacity Summary Dashboard (p.5959)"):
            outline = ask(sentence)
            self.assertIn("개요", str(outline.get("headline")), (sentence, outline))


if __name__ == "__main__":
    unittest.main()
