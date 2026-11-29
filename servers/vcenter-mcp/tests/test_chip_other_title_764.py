"""Issue #764 K-23: a chip that carries another page's whole title opens that page, not a section of the page being read.

  "점보 프레임 설정 방법" opens "Enable Jumbo Frames on a vSphere Standard Switch" and offers "… Distributed Switch 요약해줘".
  Pressed in the same conversation, that chip read as a section of the Standard Switch page -- all its words but "distributed"
  sit in that page's heading -- and opened the Standard Switch page again (main did the same). The one word the open page
  lacks is the word that tells the pages apart when another document's title carries all of them: then the search answers.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_chip_other_title_764
"""
import asyncio
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                    # noqa: E402
from test_chip_neighbours_482 import _tar              # noqa: E402
from vcenter_mcp.config import Config                  # noqa: E402
from vcenter_mcp.kb import KnowledgeBase, content_words               # noqa: E402
from vcenter_mcp.spec_index import ApiIndex            # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result   # noqa: E402

DISTRIBUTED = "vSphere 9.0 문서 · Enable Jumbo Frames on a vSphere Distributed Switch 요약해줘"
STANDARD = "vSphere 9.0 문서 · Enable Jumbo Frames on a vSphere Standard Switch 요약해줘"


class TestAChipWithAnotherTitleOpensThatPage(unittest.TestCase):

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

    def test_the_distributed_chip_after_the_standard_page(self):
        first = self._ask("점보 프레임 설정 방법")
        self.assertIn("Standard Switch", str(first.get("headline")), first)
        self.assertIn(DISTRIBUTED, first.get("next") or [], first.get("next"))
        again = self._ask(DISTRIBUTED)
        self.assertIn("Distributed Switch", str(again.get("headline")), again)
        self.assertNotIn("Standard Switch", str(again.get("headline")), again)

    def test_and_the_other_way(self):
        self._ask("vSphere 9.0 문서 · Enable Jumbo Frames on a vSphere Distributed Switch 요약해줘")
        back = self._ask(STANDARD)
        self.assertIn("Standard Switch", str(back.get("headline")), back)

    def test_the_other_document_is_looked_for_among_other_documents_only(self):
        kb = KnowledgeBase(source=self.dir).load()
        some = kb.store.section(0)
        # The open page's own title carries the words, but it is the open page: nothing else does.
        words = {"nonexistentword", "alsomissing"}
        self.assertFalse(kb._another_title_names_all(words, some.kb_id, "nonexistentword alsomissing"))

    def test_a_section_that_names_every_word_is_not_given_up_for_another_title(self):
        # The condition is "one word short": a section whose heading carries ALL the words stays the section even when another
        # document's title carries them all too (#815 QA Q815-7: a version without the condition passed every other test).
        kb = KnowledgeBase(source=self.dir, min_score=0.5).load()
        sentence = "Enable Jumbo Frames vSphere"
        for kb_id in kb.store.doc_ids():
            if "jumbo-frames-on-a-vsphere-standard" not in str(kb_id).lower():
                continue
            position = kb.section_named(kb_id, sentence)
            self.assertIsNotNone(position, kb_id)
            self.assertIn("Standard Switch", kb.store.section(position).heading)
            self.assertTrue(kb._another_title_names_all(content_words(sentence), kb_id, sentence))
            return
        self.fail("no Standard Switch document in the fixture")

if __name__ == "__main__":
    unittest.main()
