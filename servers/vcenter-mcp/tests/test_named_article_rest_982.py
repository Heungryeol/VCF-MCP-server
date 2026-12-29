""""KB <번호> 나머지 보여줘" names its document: it is not the next rows of a list.

159 (2026-12-11, #982 G-61 ②): "KB 440685 Cause 보여줘" -> "VM 목록 보여줘" -> "KB 440685 나머지 보여줘" came back as rows
16~30 of the VM list. The list had replaced the page being read, the sentence was read as a bare "나머지", and the number in
it was not looked at. A rest sentence that names an article other than the page being read is a question about that article.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_named_article_rest_982
"""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from test_kb_pages import SPEC, _offers_the_rest, _tar         # noqa: E402
from vcenter_mcp.config import Config                          # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                    # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result         # noqa: E402


class ManyVms:
    """A VM list too long for one answer, so that there is a list to continue."""

    async def send(self, prepared):
        return 200, [{"vm": f"vm-{i}", "name": f"web-{i:02d}", "power_state": "POWERED_ON"} for i in range(1, 61)], {}


class TestTheRestOfAnArticleNamedByItsNumber(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")
        config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=1000, kb_source=self.dir,
                        kb_min_score=0.5, lean_tools=True, turn_memory="global")
        self.svc = ToolService(config, index, ManyVms())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, request):
        return slim_result(asyncio.run(self.svc.query(request=request, limit=15)))

    def _a_cut_list(self):
        out = self._ask("VM 목록 보여줘")
        self.assertNotEqual(out.get("source"), "kb", out)
        self.assertTrue(_offers_the_rest(out), out)
        return out

    def test_the_article_is_opened_not_the_next_rows_of_the_list(self):
        self.assertTrue(self._ask("KB 440630 보여줘")["headline"].startswith("KB 440630"))
        self._a_cut_list()
        out = self._ask("KB 440630 나머지 보여줘")
        self.assertEqual(out.get("source"), "kb", out)
        self.assertTrue(out["headline"].startswith("KB 440630"), out["headline"])
        self.assertNotIn("web-", str(out.get("data")))
        # The article is what is being read now: the bare sentence goes on with it, and a remedy asked next is this one's.
        self.assertEqual(self.svc._last_question[0], "KB 440630 나머지 보여줘")
        nxt = self._ask("나머지 보여줘")
        self.assertEqual(nxt.get("source"), "kb", nxt)
        self.assertTrue(nxt["headline"].startswith("KB 440630") and nxt["headline"].endswith("(이어서)"), nxt["headline"])

    def test_an_article_never_read_is_opened_too(self):
        self._a_cut_list()
        out = self._ask("KB 440630 나머지 보여줘")
        self.assertEqual(out.get("source"), "kb", out)
        self.assertTrue(out["headline"].startswith("KB 440630"), out["headline"])

    def test_an_article_that_is_not_loaded_is_a_miss_not_the_list(self):
        self._a_cut_list()
        out = self._ask("KB 999999 나머지 보여줘")
        self.assertNotIn("web-", str(out.get("data")))
        self.assertFalse(str(out.get("headline", "")).endswith("(이어서)"), out)

    def test_the_bare_sentence_still_continues_the_list(self):
        self.assertTrue(self._ask("KB 440630 보여줘")["headline"].startswith("KB 440630"))
        first = self._a_cut_list()
        out = self._ask("나머지 보여줘")
        self.assertNotEqual(out.get("source"), "kb", out)
        self.assertIn("web-", str(out.get("data")))
        self.assertNotEqual(out.get("data"), first.get("data"))

    def test_the_article_being_read_is_continued_as_before(self):
        first = self._ask("KB 440630 보여줘")
        self.assertTrue(_offers_the_rest(first), first)
        asked = self.svc._last_question[0]
        out = self._ask("KB 440630 나머지 보여줘")
        self.assertTrue(out["headline"].startswith("KB 440630") and out["headline"].endswith("(이어서)"), out["headline"])
        self.assertEqual(self.svc._last_question[0], asked)                       # a page turned is not a new question

    def test_the_article_read_to_its_end_is_still_at_its_end(self):
        out = self._ask("KB 440630 보여줘")
        for _ in range(40):
            if not _offers_the_rest(out):
                break
            out = self._ask("나머지 보여줘")
        self.assertFalse(_offers_the_rest(out), out)
        done = self._ask("KB 440630 나머지 보여줘")
        self.assertEqual(done["headline"], "문서의 끝입니다. 더 볼 내용이 없습니다.")

    def test_the_number_alone_names_a_loaded_article(self):
        # QA of #1026, P3: "440685 나머지 보여줘" (no "KB") still went on with the list.
        self._a_cut_list()
        out = self._ask("440630 나머지 보여줘")
        self.assertEqual(out.get("source"), "kb", out)
        self.assertTrue(out["headline"].startswith("KB 440630"), out["headline"])
        self.assertNotIn("web-", str(out.get("data")))
        # ... and read on as before while it is the article being read.
        nxt = self._ask("440630 나머지 보여줘")
        self.assertTrue(nxt["headline"].startswith("KB 440630") and nxt["headline"].endswith("(이어서)"), nxt["headline"])

    def test_a_number_that_is_no_loaded_article_or_a_count_still_pages_the_list(self):
        # Without "KB" only a loaded article's number is a name: "KB 999999 나머지" is a miss, "999999 나머지" is the list's rest.
        first = self._a_cut_list()
        out = self._ask("999999 나머지 보여줘")
        self.assertNotEqual(out.get("source"), "kb", out)
        self.assertIn("web-", str(out.get("data")))
        self.assertNotEqual(out.get("data"), first.get("data"))
        bare = ToolService._BARE_ARTICLE
        self.assertEqual(bare.findall("440630 나머지 보여줘"), ["440630"])
        for counted in ("440630개 더 보여줘", "440630 대 나머지", "10240MB 나머지 보여줘", "vm-440630 나머지 보여줘", "10.0.440630.1 나머지",
                        "4406 나머지 보여줘", "440630% 나머지", "440630번째 나머지", "440630 번 나머지"):
            with self.subTest(counted):
                self.assertEqual(bare.findall(counted), [])

    def test_the_number_said_with_its_counter_is_the_article_too(self):
        # QA of #1032, P3: "440685번 나머지" went on with the list -- the counter after an article's number is how it is said.
        for said in ("440630번 나머지 보여줘", "문서 440630 나머지 보여줘", "문서 번호 440630 나머지", "article 440630 나머지 보여줘",
                     "#440630 나머지 보여줘", "'440630' 나머지 보여줘"):
            with self.subTest(said):
                self._a_cut_list()
                out = self._ask(said)
                self.assertEqual(out.get("source"), "kb", out)
                self.assertTrue(out["headline"].startswith("KB 440630"), out["headline"])
                self.assertNotIn("web-", str(out.get("data")))

    def test_a_number_after_another_word_is_that_things_number(self):
        # QA of #1032, P3: "VM 312440 나머지" opened KB 312440 -- a VM's number that happens to be a loaded article's. The
        # number names an article at the head of the sentence or after a word for a document; after anything else the
        # sentence is the rest of what is open, as it was before the number alone was read.
        for said in ("VM 440630 나머지 보여줘", "호스트 440630 나머지", "포트 440630 나머지 보여줘", "vlan 440630 나머지 보여줘",
                     "web 440630 나머지 보여줘", "나머지 440630 보여줘"):
            with self.subTest(said):
                first = self._a_cut_list()
                out = self._ask(said)
                self.assertNotEqual(out.get("source"), "kb", out)
                self.assertIn("web-", str(out.get("data")))
                self.assertNotEqual(out.get("data"), first.get("data"))
        # With "KB" the article is named wherever it stands.
        self._a_cut_list()
        self.assertTrue(self._ask("VM 목록 말고 KB 440630 나머지 보여줘")["headline"].startswith("KB 440630"))

    def _the_lists_rest(self):
        """What a bare "나머지 보여줘" gets after the cut list, without its chips (they leave out the sentence just asked): a
        sentence that names no article answers the same, to the byte."""
        self._a_cut_list()
        out = self._ask("나머지 보여줘")
        self.assertIn("web-", str(out.get("data")))
        return self._but_chips(out)

    @staticmethod
    def _but_chips(out):
        return {key: value for key, value in out.items() if key != "next"}

    def test_a_word_that_points_back_before_the_number_is_still_the_article(self):
        # QA of #1035, P3-1: "아까 440630 나머지 보여줘", "그 440630 나머지 보여줘" went on with the VM list -- before #1035 they
        # opened the article. A head of the sentence made only of words that point back at what was read is still its head.
        for said in ("아까 440630 나머지 보여줘", "그 440630 나머지 보여줘", "이 440630 나머지 보여줘", "방금 440630 나머지 보여줘",
                     "앞서 440630 나머지 보여줘", "아까 본 440630 나머지 보여줘", "방금 본 440630 나머지 보여줘", "아까 그 440630 나머지 보여줘",
                     "방금 본 그 440630 나머지", "위의 440630 나머지", "해당 440630 나머지 보여줘", "조금 전 440630 나머지 보여줘",
                     "좀 전에 본 440630 나머지 보여줘", "방금 전에 읽던 440630 나머지", "앞에서 본 440630 나머지 보여줘",
                     "지난번 440630 나머지 보여줘", "저번에 본 440630 나머지 보여줘", "전에 본 440630 나머지 보여줘", "어제 본 440630 나머지 보여줘",
                     "아까 열었던 440630 나머지 보여줘", "아까 말한 440630 나머지 보여줘", "아까 나온 440630 나머지 보여줘",
                     # the counter, a particle, the ending, the spacing, a comma
                     "아까 440630번 나머지 보여줘", "아까 440630의 나머지 보여줘", "그 440630 나머지 좀 보여주세요", "아까 440630 나머지 보여줄래?",
                     "아까  440630  나머지 보여줘", "아까, 440630 나머지 보여줘", "아까본 440630 나머지 보여줘", "방금본 그 440630 나머지",
                     # with a word for a document, as before
                     "아까 본 문서 440630 나머지 보여줘", "방금 그 아티클 440630 나머지 보여줘",
                     # English, and the English order
                     "that 440630 나머지 보여줘", "THAT 440630 나머지 보여줘", "the 440630 show me the rest",
                     "earlier 440630 show me the rest", "show me the rest of 440630", "the rest of the 440630",
                     "Show me the rest of article 440630"):
            with self.subTest(said):
                self._a_cut_list()
                out = self._ask(said)
                self.assertEqual(out.get("source"), "kb", out)
                self.assertTrue(out["headline"].startswith("KB 440630"), out["headline"])
                self.assertNotIn("web-", str(out.get("data")))

    def test_a_head_with_any_other_word_in_it_is_the_lists_rest_as_before(self):
        # The words that point back are an allow-list: with one word that is not in it the number is another thing's, or
        # not known to be the article's -- the list goes on, and the answer is the bare sentence's to the byte.
        rest = self._the_lists_rest()
        for said in ("아까 VM 440630 나머지 보여줘", "그 VM 440630 나머지 보여줘", "방금 본 호스트 440630 나머지 보여줘",
                     "아까 그 포트 440630 나머지 보여줘", "그 esx08 440630 나머지 보여줘", "이 중 440630 나머지 보여줘",
                     "vCenter 440630 나머지 보여줘", "아까 전체 440630 나머지 보여줘", "예전 440630 나머지 보여줘",
                     "문제의 440630 나머지 보여줘", "그때 440630 나머지 보여줘", "아까 찾은 440630 나머지 보여줘", "지난주 440630 나머지 보여줘",
                     # written together, a count, a number that is no article's
                     "아까440630 나머지 보여줘", "그-440630 나머지 보여줘", "그VM 440630 나머지 보여줘", "아까찾은 440630 나머지 보여줘",
                     "아까 440630개 더 보여줘", "방금 440630번째 나머지 보여줘",
                     "아까 999999 나머지 보여줘", "그 4406 나머지 보여줘",
                     "that VM 440630 show me the rest", "my 440630 show me the rest", "show me the rest of VM 440630",
                     "VM 목록 말고 아까 440630 나머지 보여줘"):
            with self.subTest(said):
                self._a_cut_list()
                self.assertEqual(self._but_chips(self._ask(said)), rest)

    def test_a_number_the_sentence_sets_aside_is_not_the_one_asked_for(self):
        # "440630 말고 나머지 보여줘" opened KB 440630 -- the one document the sentence did not ask for. A number followed by a
        # word that sets it aside names nothing: the rest of what is open.
        rest = self._the_lists_rest()
        for said in ("440630 말고 나머지 보여줘", "440630은 빼고 나머지 보여줘", "440630번 제외하고 나머지 보여줘", "440630 외에 나머지 보여줘",
                     "아까 440630 말고 나머지 보여줘", "그 440630 빼고 나머지 보여줘", "아까 440630이 아니라 나머지 보여줘",
                     "문서 440630 말고 나머지 보여줘"):
            with self.subTest(said):
                self._a_cut_list()
                self.assertEqual(self._but_chips(self._ask(said)), rest)
        # ... and the article is still named where nothing sets it aside ("말고" belongs to the list).
        self._a_cut_list()
        self.assertTrue(self._ask("VM 목록 말고 문서 440630 나머지 보여줘")["headline"].startswith("KB 440630"))

    def test_another_section_named_is_opened_and_the_one_being_read_goes_on(self):
        # QA of #1026, P3: "KB 440685 Resolution 나머지" while Cause was read went on with Cause. A section named by its
        # heading that is not the one being read is that section, from its top.
        first = self._ask("KB 440630 보여줘")
        self.assertEqual(first["headline"], "KB 440630 · Issue/Introduction")
        # The section being read -- here read to its end by the first answer: what follows is its rest, not the section again.
        same = self._ask("KB 440630 Introduction 나머지 보여줘")
        self.assertTrue(same["headline"].endswith("(이어서)"), same["headline"])
        self.assertNotEqual(same.get("data"), first.get("data"))
        # Once the reading is no longer in that section nor right behind it (here the article has been read to its end),
        # the same sentence names a section of its own: that section, from its top -- where the sentence without a heading
        # is still "문서의 끝".
        self.assertEqual(self._ask("KB 440630 나머지 보여줘")["headline"], "문서의 끝입니다. 더 볼 내용이 없습니다.")
        back = self._ask("KB 440630 Introduction 나머지 보여줘")
        self.assertEqual(back["headline"], "KB 440630 · Issue/Introduction")
        self.assertEqual(back.get("data"), first.get("data"))
        # A sentence with no heading in it is the rest of what is open, whatever section that is.
        self.assertTrue(self._ask("KB 440630 나머지 보여줘")["headline"].endswith("(이어서)"))

    def test_a_manual_page_said_by_its_number_is_that_page(self):
        # #982, admin decision of 12-11: the answer that holds the rest after the chip offers the way back to the page read
        # before it ("VCF 9.1 문서 p.529 나머지 보여줘"). With something else held by then, the sentence is that page -- not
        # the next rows of a list; while the page is the one being read it is its rest, as before.
        first = self._ask("VCF Operations 에서 라이선스 추가하는 방법")
        self.assertTrue(first["headline"].startswith("VCF 9.1 문서 p.2657"), first["headline"])
        self.assertTrue(_offers_the_rest(first), first)
        rest = self._ask("VCF 9.1 문서 p.2657 나머지 보여줘")
        self.assertTrue(rest["headline"].startswith("VCF 9.1 문서 p.2657") and rest["headline"].endswith("(이어서)"), rest["headline"])
        self._a_cut_list()
        back = self._ask("VCF 9.1 문서 p.2657 나머지 보여줘")
        self.assertEqual(back.get("source"), "kb", back)
        self.assertTrue(back["headline"].startswith("VCF 9.1 문서 p.2657"), back["headline"])
        self.assertNotIn("web-", str(back.get("data")))
        # From its top: the place in it went with the list.
        self.assertFalse(back["headline"].endswith("(이어서)"), back["headline"])
        self.assertTrue(back["data"][0]["excerpt"].startswith("- To license your environment"), back["data"][0]["excerpt"][:80])


if __name__ == "__main__":
    unittest.main()
