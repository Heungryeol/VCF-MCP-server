"""#482 sixth admin QA (0461970): a page chip's answer goes through query()'s tail like any other answer.

  F-1  The page chip returned from the front of query() and skipped its tail. In the gateway "나머지 보여줘" after a vCenter page
       chip continued the NSX document read before it (no handoff note); a long page lost the "Document continues" note; after a
       vSAN pre-check, chip, "나머지 보여줘" answered "vSAN 사전 점검 답은 한 번에…"; and "해결 방법" after the chip was the
       remedy of the question before the chip.
  F-2  "p.68 나머지" and "show the rest of p.68" opened the page again from its start instead of reading on.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_page_chip_tail_482
"""
import asyncio
import io
import os
import shutil
import sys
import tarfile
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                    # noqa: E402
from test_chip_page_first_482 import FILES, _page     # noqa: E402
from vcenter_mcp.config import Config                  # noqa: E402
from vcenter_mcp.handoff import Handoff                # noqa: E402
from vcenter_mcp.spec_index import ApiIndex            # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result   # noqa: E402

# A page longer than one answer, so it has a next part; its title holds a paging word ("Next").
_STEPS = " ".join(f"Step {n}: check the VMware Tools service on the guest and confirm the upgrade finished." for n in range(1, 80))
LONG = dict(FILES)
LONG["vmtools125-next-steps-after-upgrading-vmware-tools.html"] = _page(
    "Next Steps After Upgrading VMware Tools", ("Next Steps After Upgrading VMware Tools (p.70)", _STEPS))


def _tar(directory):
    with tarfile.open(os.path.join(directory, "docs.tar"), "w") as archive:
        for name, body in LONG.items():
            data = body.encode()
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


class TestAPageChipGoesThroughTheTail(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.handoff = tempfile.mkdtemp()
        _tar(self.dir)
        demo_dryrun.build(2800)
        config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True, lean_tools=True,
                        turn_memory="global", kb_source=self.dir, kb_min_score=0.5, handoff_dir=self.handoff)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        self.svc = ToolService(config, index, demo_dryrun.Rest())
        self.svc.vim = demo_dryrun.Vim()
        self.nsx = Handoff(self.handoff, "nsx", "nsx_query")
        self.assertTrue(self.svc.kb.available())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)
        shutil.rmtree(self.handoff, ignore_errors=True)

    def _raw(self, sentence):
        return asyncio.run(self.svc.query(request=sentence, limit=15))

    def _ask(self, sentence):
        return slim_result(self._raw(sentence))

    def test_the_rest_after_a_page_chip_is_this_servers_document(self):
        # The other server answered first (the NSX document being read), then this server's chip.
        self.nsx.note_answer()
        time.sleep(0.01)
        self.assertEqual(self._ask("Next Steps After Upgrading VMware Tools (p.70) 보여줘").get("source"), "kb")
        rest = self._ask("나머지 보여줘")
        self.assertNotEqual(rest.get("redirect"), "other_tool", rest)
        self.assertEqual(rest.get("source"), "kb", rest)

    def test_a_long_page_says_how_it_continues(self):
        out = self._raw("Next Steps After Upgrading VMware Tools (p.70) 보여줘")
        self.assertEqual(out.get("source"), "kb", out)
        self.assertTrue(out.get("next"), out)
        self.assertIn("only continuation offer", out.get("note", ""))

    def test_a_chip_after_a_vsan_precheck_pages_on(self):
        # What the pre-check leaves behind: answered in this turn, in one piece.
        self.svc._vsan_answered = self.svc._turn_key()
        self.assertEqual(self._ask("Next Steps After Upgrading VMware Tools (p.70) 보여줘").get("source"), "kb")
        rest = self._ask("나머지 보여줘")
        self.assertNotIn("vSAN", str(rest.get("reply", "")), rest)
        self.assertEqual(rest.get("source"), "kb", rest)

    def test_the_question_a_remedy_refers_to_is_the_chip(self):
        self._ask("esx08 상태 보여줘")
        chip = "Upgrading VMware Tools (p.68) 보여줘"
        self.assertEqual(self._ask(chip).get("source"), "kb")
        self.assertEqual(self.svc._last_question[0], chip)


class TestTheRestOfAPageReadsOn(unittest.TestCase):

    setUp = TestAPageChipGoesThroughTheTail.setUp
    tearDown = TestAPageChipGoesThroughTheTail.tearDown
    _ask = TestAPageChipGoesThroughTheTail._ask
    _raw = TestAPageChipGoesThroughTheTail._raw

    def test_the_page_number_with_more_is_the_next_part(self):
        for more in ("p.70 나머지", "p.70 나머지 보여줘", "show the rest of p.70"):
            with self.subTest(more=more):
                first = self._ask("Next Steps After Upgrading VMware Tools (p.70) 보여줘")
                rest = self._ask(more)
                self.assertEqual(rest.get("source"), "kb", rest)
                self.assertNotEqual(rest.get("headline"), first.get("headline"))
                self.assertNotIn("Step 1:", str(rest), "began the page again")

    def test_a_paging_word_in_the_title_is_still_the_page(self):
        self._ask("Upgrading VMware Tools (p.68) 보여줘")
        out = self._ask("Next Steps After Upgrading VMware Tools (p.70) 보여줘")
        self.assertEqual(str(out.get("headline", "")).split(" · ")[0], "VMware Tools 12.5 문서 p.70", out)


if __name__ == "__main__":
    unittest.main()
