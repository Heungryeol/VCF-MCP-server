"""Issue #520 item 5 (159, main c8c1085): "vSAN 모범 사례" -> "문서에서 해당 내용을 찾지 못했습니다."

The page is in the bundle (VCF 9.1 p.2895 Best Practices for vSAN Networking) and "vSAN best practices" opens it. The
Korean sentence searched "v san" only: "모범 사례" is not a search word, because as "best practices" in every sentence it
outranked the subject (#570: 54 of 92 sentences worse). "vSAN 모범 사례 보여줘" opened p.3058 Using Esxcli Commands with vSAN.

  - kb.best_practice_retry_520: a second search with "best practices" added, only when the first had nothing to give --
    it found nothing, or the sentence names nothing but the product and the page is not a best-practices page.
  - kb.best_practice_fits_520: the second answer is kept only when it is a best-practices page about the product the
    sentence names ("vCenter 모범 사례" is not answered by Best Practices for vSAN Networking).
  - Every other sentence searches once, as before (47 best-practice sentences of the test, regress and 159 files: one
    answer changed, "vSAN 모범 사례").

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_best_practice_retry_520
"""
from __future__ import annotations

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import BP_PICK, KnowledgeBase, _wire, best_practice_fits_520, best_practice_named_520, best_practice_page_fits_520, best_practice_retry_520, best_practice_subject_520, best_practice_unread_520   # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
KBDIR = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "vcenter"))
HAS_BUNDLE = os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR))

VSAN_BP = "VCF 9.1 문서 p.2895 · Best Practices for vSAN Networking"
# What the answer says when it opens the search's page, and when the search and the titles found nothing (#601 re-QA
# 601R-1: no "there is no such page" -- the title match is by words and misses a title that says it otherwise).
NEAR = "질문에 가장 가까운 문서를 보여 드립니다. "
MISSING = "모범 사례(Best Practices)는 문서 검색과 모범 사례 쪽 제목에서 찾지 못했습니다(not found)."


class TestWhenToSearchAgain(unittest.TestCase):

    def test_nothing_found(self):
        self.assertEqual(best_practice_retry_520("vSAN 모범 사례", found=False), "vSAN 모범 사례 best practices")
        self.assertEqual(best_practice_retry_520("스냅샷 모범 사례?", found=False), "스냅샷 모범 사례 best practices")

    def test_only_the_product_named_and_another_page_found(self):
        for q in ("vSAN 모범 사례 보여줘", "vSAN 모범사례 알려줘", "vSAN의 모범 사례는?", "NSX 베스트 프랙티스 좀 알려줘"):
            with self.subTest(q=q):
                self.assertTrue(best_practice_retry_520(q, "VCF 9.1 문서 p.3058 · Using Esxcli Commands with vSAN"))

    def test_not_again(self):
        # A subject beside the product: the first page is about it ("vSAN 암호화 모범사례" -> p.3023, #570).
        self.assertEqual(best_practice_retry_520("vSAN 암호화 모범사례", "VCF 9.1 문서 p.3023 · Design Considerations"), "")
        # A best-practices page already.
        self.assertEqual(best_practice_retry_520("알림 정의 모범 사례", "VCF 9.1 문서 p.4639 · Alert Definition Best Practices"), "")
        # The English words were there.
        self.assertEqual(best_practice_retry_520("vSAN best practice", found=False), "")
        # Not a best-practice question, or this environment held up to one.
        self.assertEqual(best_practice_retry_520("vSAN 상태", found=False), "")
        self.assertEqual(best_practice_retry_520("vSAN 모범 사례대로 돼 있어?", found=False), "")


class TestWhichSecondAnswerIsKept(unittest.TestCase):

    def test_a_best_practices_page_about_the_named_product(self):
        self.assertTrue(best_practice_fits_520("vSAN 모범 사례", VSAN_BP))
        self.assertTrue(best_practice_fits_520("VCF 9 vSAN 모범 사례", VSAN_BP))
        self.assertTrue(best_practice_fits_520("스냅샷 모범 사례", "KB 1 · Best practices for using snapshots"))

    def test_not_another_products_page_or_a_plain_page(self):
        self.assertFalse(best_practice_fits_520("vCenter 모범 사례", VSAN_BP))
        self.assertFalse(best_practice_fits_520("vSphere8 모범 사례", VSAN_BP))      # the version is not the product
        self.assertFalse(best_practice_fits_520("vSAN 모범 사례", "VCF 9.1 문서 p.3058 · Using Esxcli Commands with vSAN"))
        # The product's name in the headline's number part is not the page ("VCF 9.1 문서" for "VCF …").
        self.assertFalse(best_practice_fits_520("vSAN 모범 사례", "vSAN 9.1 문서 p.1 · Introduction"))


class _Scripted(KnowledgeBase):
    """answer() over scripted first answers: request -> answer."""

    def __init__(self, script):
        super().__init__("")
        self.script = script
        self.asked = []

    def _answer_once(self, request, **_):
        self.asked.append(request)
        return self.script.get(request)


def _page(headline):
    return {"ok": True, "source": "kb", "headline": headline, "data": [{"excerpt": headline}]}


class TestTheAnswer(unittest.TestCase):

    def test_found_nothing_then_the_page(self):
        kb = _Scripted({"vSAN 모범 사례 best practices": _page(VSAN_BP)})
        self.assertEqual(kb.answer("vSAN 모범 사례")["headline"], VSAN_BP)

    def test_an_unrelated_page_then_the_page(self):
        kb = _Scripted({"vSAN 모범 사례 보여줘": _page("VCF 9.1 문서 p.3058 · Using Esxcli Commands with vSAN"),
                        "vSAN 모범 사례 보여줘 best practices": _page(VSAN_BP)})
        self.assertEqual(kb.answer("vSAN 모범 사례 보여줘")["headline"], VSAN_BP)

    def test_the_first_answer_stands_and_is_asked_last(self):
        # The second answer is no fit: the first one is answered again, so its state (withheld, paging) is its own.
        first = _page("VCF 9.1 문서 p.3058 · Using Esxcli Commands with vSAN")
        kb = _Scripted({"vSAN 모범 사례 보여줘": first,
                        "vSAN 모범 사례 보여줘 best practices": _page("VCF 9.1 문서 p.1 · Storage Policies")})
        self.assertIs(kb.answer("vSAN 모범 사례 보여줘"), first)
        self.assertEqual(kb.asked[-1], "vSAN 모범 사례 보여줘")
        kb = _Scripted({"vCenter 모범 사례 best practices": _page(VSAN_BP)})
        self.assertIsNone(kb.answer("vCenter 모범 사례"))

    def test_other_sentences_are_asked_once(self):
        kb = _Scripted({"vSAN 암호화 모범사례": _page("VCF 9.1 문서 p.3023 · Design Considerations")})
        kb.answer("vSAN 암호화 모범사례")
        kb.answer("KB 318352 보여줘")
        self.assertEqual(kb.asked, ["vSAN 암호화 모범사례", "KB 318352 보여줘"])


@unittest.skipUnless(HAS_BUNDLE, "KB bundle not in the checkout")
class TestOnTheBundle(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.kb = KnowledgeBase(KBDIR, translate="kb").load()

    def test_the_issue_sentence(self):
        for q in ("vSAN 모범 사례", "vSAN 모범 사례 보여줘", "vSAN 모범사례 알려줘"):
            with self.subTest(q=q):
                self.assertEqual((self.kb.answer(q, limit=1, max_chars=2400, lean=True) or {}).get("headline"), VSAN_BP)

    def test_the_full_answer_has_no_headline_and_is_still_retried(self):
        """Without MCP_LEAN_TOOLS the answer carries passages and no headline: the second search read the headline
        alone, so it never passed its own check and "vSAN 모범 사례" stayed unanswered (#601 QA 601-1)."""
        for q in ("vSAN 모범 사례", "vSAN 모범 사례 보여줘", "vSAN 모범사례 알려줘"):
            with self.subTest(q=q):
                out = self.kb.answer(q, limit=1, max_chars=2400) or {}
                self.assertNotIn("headline", out)
                self.assertIn("Best Practices for vSAN Networking", (out.get("data") or [{}])[0].get("section", ""))
        self.assertIn("p.3023", self.kb.answer("vSAN 암호화 모범사례", limit=1, max_chars=2400)["data"][0]["section"])

    def test_the_pages_that_were_right_stay(self):
        self.assertIn("p.3023", self.kb.answer("vSAN 암호화 모범사례", limit=1, max_chars=2400, lean=True)["headline"])
        self.assertIn("p.4639", self.kb.answer("알림 정의 모범 사례 보여줘", limit=1, max_chars=2400, lean=True)["headline"])


class TestTheAnswerStartsWithWhatTheDocumentsHold(unittest.TestCase):
    """Admin, 2026-11-14: "모범 사례를 물으면 '문서에는 A, B, C 에 대한 모범 사례가 있습니다. 그중 B 를 설명해 드립니다' 로
    시작하면 제대로 된 답인지 바로 안다." The page opened was a judgement made here and it was wrong three times
    (#601 QA 601-2, 601-3, 601-4); said in the first line, the reader sees which page this is."""

    @classmethod
    def setUpClass(cls):
        cls.kb = KnowledgeBase(KBDIR, translate="kb").load()
        cls.pages = cls.kb.best_practice_pages_520()

    def ask(self, q, lean=True, cap=2400):
        return self.kb.answer(q, limit=1, max_chars=cap, lean=lean)

    def test_the_list_is_read_from_the_bundle_and_every_entry_opens_as_it_did(self):
        self.assertGreaterEqual(len(self.pages), 10)
        refs = [p["ref"] for p in self.pages]
        self.assertIn("p.2895", refs)
        self.assertIn("p.2915", refs)
        self.assertEqual(len(refs), len(set(refs)))
        manual = [int(r[2:]) for r in refs if r.startswith("p.")]
        self.assertEqual(manual, sorted(manual))                          # the same order on every start
        for page in self.pages:
            with self.subTest(ask=page["ask"]):
                # A chip of this answer points at a page: it opens that page, with no lead of its own (#614 QA 614-2:
                # "문서의 for vSAN Networking p 모범 사례는 1편").
                out = self.ask(page["ask"]) or {}
                self.assertEqual(out, self.kb._answer_once(page["ask"], limit=1, max_chars=2400, lean=True))
                self.assertTrue(out.get("data"), page["ask"])
                self.assertIn(page["ref"], out.get("headline", ""))

    def test_a_subject_with_pages_says_how_many_and_which_one_this_is(self):
        for lean in (True, False):
            for q in ("vSAN 모범 사례", "vSAN 모범 사례 보여줘", "vSAN best practices"):
                with self.subTest(q=q, lean=lean):
                    out = self.ask(q, lean)
                    lead = out["lead"]
                    self.assertTrue(lead.startswith("문서의 vSAN 모범 사례(Best Practices)는 2편입니다: "), lead)
                    self.assertIn("vSAN Networking (p.2895)", lead)
                    self.assertIn("Working with vSAN Stretched Clusters (p.2915)", lead)
                    self.assertTrue(lead.endswith("그중 p.2895 를 보여 드립니다."), lead)
                    self.assertTrue(out["note"].startswith("Line 1: paste `lead` unchanged"))
                    self.assertLess(list(out).index("lead"), list(out).index("data"))
        out = self.ask("vSAN 모범 사례")
        self.assertEqual(out["headline"], VSAN_BP)                         # the reference the tool layer reads (614-1)
        out = self.ask("vSAN 스트레치 클러스터 모범 사례")                   # it opened KB 326849 Steps (601-6)
        self.assertIn("1편입니다: Working with vSAN Stretched Clusters (p.2915).", out["lead"])
        self.assertTrue(out["headline"].endswith("p.2915 · Best Practices for Working with vSAN Stretched Clusters"))

    def test_several_pages_and_none_opened_is_the_readers_to_pick(self):
        # 614-6: "스냅샷 모범 사례" opened the lowest-numbered article and "스냅샷 best practices" another.
        for q, n in (("vSAN 모범사례는 뭐가 있어?", 2), ("vSAN 모범 사례 몇 개야?", 2), ("vSAN 쪽 모범 사례", 2)):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertEqual(out["headline"], f"문서의 vSAN 모범 사례(Best Practices)는 {n}편입니다. {BP_PICK}")
                self.assertEqual(out["next"], ["Best Practices for vSAN Networking (p.2895) 보여줘",
                                               "Best Practices for Working with vSAN Stretched Clusters (p.2915) 보여줘"])
                self.assertNotIn("p.4639", out["data"][0]["excerpt"])

    def test_a_sentence_with_no_subject_gets_the_list_and_no_page(self):
        # 601-3: "VCF 모범 사례 알려줘" opened Alert Definition Best Practices, "VMware 모범 사례" a configuration-file page.
        for q in ("모범 사례", "VCF 모범 사례 알려줘", "VCF 9 모범 사례", "VMware 모범 사례", "Aria 모범 사례",
                  "VCF Operations 모범 사례", "모범 사례 목록 보여줘"):
            for lean in (True, False):
                with self.subTest(q=q, lean=lean):
                    out = self.ask(q, lean)
                    self.assertEqual(out["headline"], f"문서의 모범 사례(Best Practices)는 {len(self.pages)}편입니다. {BP_PICK}")
                    self.assertEqual(out["used"]["matched_by"], "best-practice-list")
                    listed = out["data"][0]["excerpt"]
                    for page in self.pages:
                        self.assertIn(f"({page['ref']})", listed)
                    self.assertEqual(out["next"], [p["ask"] for p in self.pages[:3]])
                    self.assertLessEqual(_wire(out), 2400)

    def test_a_subject_no_page_names_is_said_to_be_missing_with_the_list(self):
        # 601-2: "HA 모범 사례" opened Alert Definition Best Practices, "DRS 모범 사례" a Supervisor storage page.
        # Said as what was checked -- the search and the titles -- not "there is no such page" (#601 re-QA 601R-1).
        for q, said in (("HA 모범 사례", "HA"), ("DRS 모범 사례", "DRS")):
            for lean in (True, False):
                with self.subTest(q=q, lean=lean):
                    out = self.ask(q, lean)
                    self.assertTrue(out["headline"].startswith(f"'{said}' {MISSING} 문서의 모범 사례는 "), out["headline"])
                    self.assertEqual(out["used"]["matched_by"], "best-practice-list")
                    self.assertEqual(self.kb._answer_once(q, limit=1, max_chars=2400, lean=lean), None)   # the search: 0

    def test_a_near_document_that_is_no_best_practices_page_says_so(self):
        said = self.ask("vSAN 암호화 모범사례", lean=False)
        # (the NSX dictionary has no word for 암호화: there the subject is vSAN alone and the two vSAN pages are offered)
        self.assertRegex(said.get("lead", "") + said.get("headline", ""),
                         "^" + NEAR + "|vSAN 모범 사례\\(Best Practices\\)는 2편입니다")
        # 614-4: "log" matched "catalog" in a document slug, and a page the subject does not name was called the subject's.
        for q in ("로그 모범 사례", "performance best practices"):
            out = self.ask(q)
            self.assertNotIn("1편입니다", out.get("lead", "") + out.get("headline", ""), q)
        out = self.ask("performance best practices")
        self.assertTrue(out.get("lead", NEAR).startswith(NEAR), out.get("lead"))

    def test_a_word_the_dictionary_does_not_know_is_no_subject(self):
        # 614-3: "vSAN 모범 사례 몇 개야?" said "vSAN 개야 모범 사례 쪽은 없습니다" over a list holding two vSAN pages.
        for q in ("vSAN 모범 사례 몇 개야?", "vSAN 모범 사례 문서 찾아줘"):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertNotIn("없습니다", out.get("headline", "") + out.get("lead", ""))

    def test_the_words_the_titles_say_in_english(self):
        # #614 re-QA 614-11·12: "VM 암호화 모범 사례" said "'VM 암호화' 쪽은 없어" with Best Practices for Virtual Machine
        # Encryption in the list; "콘텐츠 라이브러리 모범 사례" opened Migrating Content on the word "content".
        pages = {p["ref"]: p for p in self.pages}
        fits = lambda q: [p["ref"] for p in self.pages if best_practice_page_fits_520(best_practice_subject_520(q), p["text"])]
        for q, ref in (("VM 암호화 모범 사례", "p.8850"), ("가상머신 암호화 모범 사례", "p.8850"),
                       ("VM encryption best practices", "p.8850"), ("문제 해결 모범 사례", "p.8922"),
                       ("트러블슈팅 모범 사례", "p.8922"), ("메트릭 모범 사례", "p.6392"), ("워크플로 모범 사례", "p.7756")):
            if ref in pages:                                              # (the NSX bundle holds fewer of these pages)
                with self.subTest(q=q):
                    self.assertIn(ref, fits(q))
        self.assertEqual(fits("콘텐츠 라이브러리 모범 사례"), [])
        self.assertEqual(fits("로그 모범 사례"), [])
        self.assertIn("p.2915 보여줘", BP_PICK)
        self.assertIn("p.2915", (self.ask("p.2915 보여줘") or {}).get("headline", ""))   # the example it gives opens

    def test_a_subject_no_title_says_is_named_as_missing_not_dropped(self):
        # 614-13: "보안 모범 사례" answered the whole list without a word about 보안.
        out = self.ask("보안 모범 사례")
        self.assertIn("'보안' " + MISSING, out.get("headline", "") + out.get("lead", ""))

    def test_the_lead_gives_way_to_the_cap_and_the_chip_that_reads_on_stays(self):
        # Sizing the passage smaller to make room moved where "나머지 보여줘" reads on from; the lead shortens instead,
        # and never at the cost of the chip that reads on (614-8).
        for q in ("vSAN 모범 사례", "스냅샷 모범 사례", "알림 정의 모범 사례 보여줘", "vCenter 모범 사례", "네트워킹 모범 사례",
                  "vSAN 암호화 모범사례"):
            for lean in (True, False):
                for cap in (2400, 1500, 1000):
                    with self.subTest(q=q, lean=lean, cap=cap):
                        out = self.ask(q, lean, cap) or {}
                        plain = self.kb._answer_once(q, limit=1, max_chars=cap, lean=lean) or {}
                        seen = lambda d: _wire({k: v for k, v in d.items() if not k.startswith("_")})
                        if "lead" in out or out.get("used", {}).get("matched_by") == "best-practice-list":
                            self.assertLessEqual(seen(out), cap)          # what this answer adds never passes the cap
                        if "나머지 보여줘" in (plain.get("next") or []) and out.get("data") == plain.get("data"):
                            self.assertIn("나머지 보여줘", out.get("next") or [])

    def test_other_document_questions_are_untouched(self):
        for q in ("vSAN 암호화 켜는 법", "ESXi 업그레이드 전 확인할 것 알려줘", "나머지 보여줘"):
            with self.subTest(q=q):
                self.assertEqual(self.kb.answer(q, limit=1, max_chars=2400, lean=True),
                                 self.kb._answer_once(q, limit=1, max_chars=2400, lean=True))


class TestNothingIsSaidToBeMissingAndUnreadWordsKeepTheSearch(unittest.TestCase):
    """#601 re-QA 601R-1, 601R-2 (admin, 2026-11-15): the answer does not say a best-practices page is missing -- the
    title match is by words, and a title that says the subject otherwise, or one word more, fails it. A subject it
    cannot read keeps the search's answer, as before #520, instead of the whole list. The word match is not made finer."""

    # Each has a best-practices page in the vCenter list that the word match misses (KB 318825, p.2915, p.2895, KB 378125).
    NEAR_MISSES = ("VM 스냅샷 모범 사례", "가상 머신 스냅샷 모범 사례", "vSAN 스트레치 클러스터 구성 모범 사례",
                   "vSAN 네트워크 설계 모범 사례", "vSAN 클러스터 네트워크 모범 사례", "vCenter 재시작 모범 사례")
    # Korean words the search dictionary does not know: before, they vanished and the whole list was the answer.
    UNREAD = ("점보 프레임 모범 사례", "승인 제어 모범 사례", "하트비트 모범 사례", "로드 밸런싱 모범 사례", "오버레이 모범 사례",
              "마이크로 세그멘테이션 모범 사례", "씬 프로비저닝 모범 사례", "리소스 풀 모범 사례")
    NOTHING_LEFT = ("모범 사례", "모범 사례 알려줘", "모범 사례 목록 보여줘", "모범 사례에는 뭐가 있어?", "VCF 모범 사례",
                    "VCF 모범 사례 알려줘", "VCF 9 모범 사례", "VMware 모범 사례", "Aria 모범 사례", "VCF Operations 모범 사례",
                    # A bare particle is no word left, and the product name in front is no subject (647-5).
                    "VCF 모범 사례에는 뭐가 있어?")
    SAYS_NONE = re.compile(r"없어|없습니다|없음")

    @classmethod
    def setUpClass(cls):
        cls.kb = KnowledgeBase(KBDIR, translate="kb").load()
        cls.pages = cls.kb.best_practice_pages_520()

    def ask(self, q, lean=True, cap=2400):
        return self.kb.answer(q, limit=1, max_chars=cap, lean=lean)

    def test_which_words_are_left(self):
        self.assertEqual(best_practice_unread_520("점보 프레임 모범 사례"), ["점보", "프레임"])
        # Quoted as typed: "오버레이" is no "오버레" + particle, and "씬" counts though it is one syllable.
        self.assertEqual(best_practice_unread_520("오버레이 모범 사례"), ["오버레이"])
        self.assertEqual(best_practice_unread_520("씬 프로비저닝 모범 사례"), ["씬", "프로비저닝"])
        for q in self.NOTHING_LEFT:
            with self.subTest(q=q):
                self.assertEqual(best_practice_subject_520(q), [])
                self.assertEqual(best_practice_unread_520(q), [])
        # Only the words that say "best practice" go: "알림 권장 구성" kept its alert word (601R-4).
        self.assertEqual([w for w, _t in best_practice_subject_520("알림 권장 구성")], ["알림"])

    def test_a_page_the_word_match_missed_is_not_said_to_be_missing(self):
        for q in self.NEAR_MISSES:
            for lean in (True, False):
                with self.subTest(q=q, lean=lean):
                    out = self.ask(q, lean) or {}
                    said = str(out.get("lead") or "") + str(out.get("headline") or "")
                    self.assertNotRegex(said, self.SAYS_NONE)
                    if out.get("lead", "").startswith(NEAR):
                        self.assertIn("'모범 사례 목록 보여줘'", out["lead"])
        # The sentence the lead points at answers the list.
        listed = self.ask("모범 사례 목록 보여줘")
        self.assertEqual(listed["used"]["matched_by"], "best-practice-list")

    def test_words_no_title_can_be_checked_keep_the_search(self):
        for q in self.UNREAD:
            for lean in (True, False):
                with self.subTest(q=q, lean=lean):
                    out = self.ask(q, lean) or {}
                    plain = self.kb._answer_once(q, limit=1, max_chars=2400, lean=lean)
                    if plain:
                        # The page the search opens, as before #520, and no list.
                        self.assertNotEqual((out.get("used") or {}).get("matched_by"), "best-practice-list")
                        self.assertEqual(out.get("data"), plain.get("data"))
                        self.assertTrue(out.get("lead", NEAR).startswith(NEAR), out.get("lead"))
                    else:
                        typed = " ".join(best_practice_unread_520(q))
                        self.assertTrue(out["headline"].startswith(f"'{typed}' {MISSING}"), out["headline"])
        jumbo = self.ask("점보 프레임 모범 사례") or {}
        self.assertIn("jumbo", f"{jumbo.get('headline')} {(jumbo.get('data') or [{}])[0].get('section')}".lower())

    # Only asking words left, after "모범 사례": quoted as the subject, they read "'몇 개야' 모범 사례 … 찾지 못했습니다"
    # where #601 gave the whole list (#647 QA 647-1).
    ASKING_ONLY = ("모범 사례 몇 개야?", "모범 사례 어떤 게 있어?", "모범 사례 궁금해", "모범 사례 가이드")
    # Only a general product name or a version in front: quoted, they read "'VCF' 모범 사례 … 찾지 못했습니다" over a
    # list of VCF pages, where #601 gave the whole list (#647 re-QA 647b-1).
    GENERAL_IN_FRONT = ("VCF 모범 사례 몇 개야?", "VCF 모범 사례 궁금해", "VMware 모범 사례 어떤 게 있어?",
                        "VCF 9 모범 사례 가이드", "Aria 모범 사례 궁금해", "VCF Operations 모범 사례 몇 개야?")

    def test_words_after_best_practice_are_the_asking_not_the_subject(self):
        for q in self.ASKING_ONLY + self.GENERAL_IN_FRONT:
            with self.subTest(q=q):
                self.assertTrue(best_practice_unread_520(q))          # the words are left, as before
                self.assertEqual(best_practice_named_520(q, best_practice_unread_520(q)), [])
        for q in self.UNREAD:
            with self.subTest(q=q):
                self.assertEqual(best_practice_named_520(q, best_practice_unread_520(q)), best_practice_unread_520(q))
        q = "승인 제어 모범 사례 궁금해"
        self.assertEqual(best_practice_named_520(q, best_practice_unread_520(q)), ["승인", "제어"])
        if not self.kb._answer_once(q, limit=1, max_chars=2400, lean=True):
            self.assertTrue(self.ask(q)["headline"].startswith(f"'승인 제어' {MISSING}"), self.ask(q)["headline"])
        # A subject beside a general name is still quoted, as typed.
        q = "VCF 9 승인 제어 모범 사례 궁금해"
        self.assertEqual(best_practice_named_520(q, best_practice_unread_520(q)), ["VCF", "9", "승인", "제어"])

    def test_a_sentence_of_asking_words_gets_the_whole_list_unquoted(self):
        everything = f"문서의 모범 사례(Best Practices)는 {len(self.pages)}편입니다. " + BP_PICK
        listed = set()
        for q in self.ASKING_ONLY + self.GENERAL_IN_FRONT:
            for lean in (True, False):
                for cap in (2800, 1500):
                    with self.subTest(q=q, lean=lean, cap=cap):
                        if self.kb._answer_once(q, limit=1, max_chars=cap, lean=lean):
                            continue                                  # the search's page: not this branch
                        out = self.ask(q, lean, cap) or {}
                        self.assertEqual((out.get("used") or {}).get("matched_by"), "best-practice-list")
                        self.assertEqual(out.get("headline"), everything)
                        listed.add(q)
        # The skip above must not empty the check: the six of 647b-1 found nothing in every mode.
        self.assertTrue(set(self.GENERAL_IN_FRONT) <= listed, set(self.GENERAL_IN_FRONT) - listed)

    def test_the_short_lead_fits_where_it_had_lost_to_the_cap(self):
        # At 2,800 lean the lead with the count was too long and these went out with none (647-4: "HA 구성" on vCenter,
        # "인증서" on NSX); the short form must keep fitting (647b-3).
        for q in ("HA 구성 모범 사례", "인증서 모범 사례"):
            with self.subTest(q=q):
                out = self.ask(q, lean=True, cap=2800) or {}
                self.assertTrue(str(out.get("lead") or "").startswith(("질문에 가장", "가장 가까운")), out.get("lead"))

    def test_no_form_of_the_lead_says_none_whatever_the_cap(self):
        # The lead gives way to the cap form by form; each form is checked, the short one included (647-5).
        short = 0
        for q in self.NEAR_MISSES + self.UNREAD:
            for lean in (True, False):
                for cap in (2800, 1500, 1000):
                    with self.subTest(q=q, lean=lean, cap=cap):
                        out = self.ask(q, lean, cap) or {}
                        lead = str(out.get("lead") or "")
                        self.assertNotRegex(lead + str(out.get("headline") or ""), self.SAYS_NONE)
                        if lead.startswith(("질문에 가장", "가장 가까운")):
                            self.assertIn("'모범 사례 목록 보여줘'", lead)
                            short += lead.startswith("가장 가까운")
        self.assertGreater(short, 0, "no answer took the short lead -- the check above did not see it")

    def test_nothing_left_is_the_list(self):
        for q in self.NOTHING_LEFT:
            with self.subTest(q=q):
                self.assertEqual(self.ask(q)["used"]["matched_by"], "best-practice-list")

    def test_an_alert_recommended_configuration_is_the_alert_page(self):
        if "p.4639" not in [p["ref"] for p in self.pages]:
            self.skipTest("no p.4639 in this bundle")
        for lean in (True, False):
            with self.subTest(lean=lean):
                out = self.ask("알림 권장 구성", lean)
                self.assertIn("p.4639", f"{out.get('headline')} {out['data'][0].get('section')}")


if __name__ == "__main__":
    unittest.main()
