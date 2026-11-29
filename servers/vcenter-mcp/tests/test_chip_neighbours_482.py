"""#482 admin QA (fifth, bd683f1), F5: the chips of a manual whose pages carry no numbers.

  - The summary chip of a page named it by its first 48 characters: "Enable Jumbo Frames on a vSphere Distributed…" opened the Standard
    Switch page -- the word that told them apart was cut off.
  - "vSphere 9.0 문서" is the citation of every page of that manual, so comparing citations dropped every neighbour as "the same page":
    the answer to a summary chip carried no chips at all.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_chip_neighbours_482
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
from vcenter_mcp.kb import _summary_target             # noqa: E402
from vcenter_mcp.spec_index import ApiIndex            # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result   # noqa: E402

PAGES = {
    "vsphere90-change-the-size-of-the-mtu-on-a-vsphere-standard-switch.html": (
        "Change the Size of the MTU on a vSphere Standard Switch",
        "Change the MTU of a vSphere Standard Switch: select the host, open the virtual switches and edit the MTU in bytes."),
    "vsphere90-enable-jumbo-frames-on-a-vsphere-standard-switch.html": (
        "Enable Jumbo Frames on a vSphere Standard Switch",
        "Enable jumbo frames on a vSphere Standard Switch by changing the MTU of the switch to a value greater than 1500 bytes."),
    "vsphere90-enable-jumbo-frames-on-a-vsphere-distributed-switch.html": (
        "Enable Jumbo Frames on a vSphere Distributed Switch",
        "Enable jumbo frames on a vSphere Distributed Switch by changing the maximum MTU of the switch to a value greater than 1500."),
}


def _tar(directory):
    with tarfile.open(os.path.join(directory, "vsphere90.tar"), "w") as archive:
        for name, (title, text) in PAGES.items():
            data = f"<html><head><title>{title}</title></head><body><h2>{title}</h2><p>{text}</p></body></html>".encode()
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


class TestTheSummaryChipKeepsTheWordThatTellsPagesApart(unittest.TestCase):

    def test_a_title_of_fifty_two_characters_is_kept(self):
        got = _summary_target("vSphere 9.0 문서 · Enable Jumbo Frames on a vSphere Distributed Switch · 본문")
        self.assertEqual(got, "vSphere 9.0 문서 · Enable Jumbo Frames on a vSphere Distributed Switch")

    def test_a_longer_one_is_cut_at_a_word(self):
        got = _summary_target("vSphere 9.0 문서 · " + "Word " * 20)
        self.assertTrue(got.endswith("Word…"), got)
        self.assertLessEqual(len(got.split(" · ", 1)[1]), 60)

    def test_a_numbered_page_keeps_its_citation(self):
        self.assertEqual(_summary_target("VCF 9.1 문서 p.4241 · Shut Down"), "VCF 9.1 문서 p.4241")


class TestTheAnswerToASummaryChipHasChips(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        demo_dryrun.build(2800)
        config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True, lean_tools=True,
                        turn_memory="global", kb_source=self.dir, kb_min_score=0.5)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        self.svc = ToolService(config, index, demo_dryrun.Rest())
        self.svc.vim = demo_dryrun.Vim()
        self.assertTrue(self.svc.kb.available())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_the_neighbours_of_a_page_without_a_number_are_offered(self):
        first = self._ask("vSphere Standard Switch MTU 변경 방법")
        self.assertEqual(first.get("source"), "kb", first)
        summary = [n for n in first.get("next") or [] if n.endswith("요약해줘") and "Change the Size" in n]
        self.assertTrue(summary, first.get("next"))
        again = self._ask(summary[0])
        self.assertIn("Change the Size of the MTU", str(again.get("headline")))
        others = [n for n in again.get("next") or [] if n != "나머지 보여줘"]
        self.assertTrue(others, again.get("next"))
        self.assertTrue(all("Change the Size of the MTU" not in n for n in others), others)

    def test_the_chip_for_the_distributed_switch_opens_the_distributed_switch(self):
        out = self._ask("vSphere 9.0 문서 · Enable Jumbo Frames on a vSphere Distributed Switch 요약해줘")
        self.assertIn("Distributed Switch", str(out.get("headline")), out)


if __name__ == "__main__":
    unittest.main()
