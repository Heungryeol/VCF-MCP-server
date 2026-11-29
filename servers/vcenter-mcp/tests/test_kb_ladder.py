"""The ledger of wants_kb()'s rung order.

Not a test of what the routing *should* do -- a record of what the rung order *does*, so a change
to it cannot pass unnoticed. Six defects in one day (2026-11-02/03) were each a rule moved without
anyone seeing which neighbouring sentences moved with it, and all six shipped with the unit tests
green: they run with kb_source="" and an empty KB finds nothing, so the question falls through to
the live route and the answer looks unchanged.

wants_kb() is a ladder: each rung returns, so a rung cannot see what a rung above it would have
decided. kb.py's docstring lists the thirteen in order. The two facts below are the ones that have
actually cost us answers; if either changes, this fails and whoever changed it says so in the commit.

kb.py is held identical in the two products by gateway/tests/test_gateway.py::TestSharedCopies
(prefix aside), so one copy of this ledger covers both.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_ladder
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import _DOC_WORDS, _HOWTO, alert_symptom, wants_kb   # noqa: E402


class TestAWeakLiveWordBeatsADocumentWord(unittest.TestCase):
    """Rung 11 (_WEAK_LIVE_WORDS: 보여, 조회 ...) is above rung 12 (_DOC_WORDS: 방법, 절차, 순서 ...),
    so a bare "보여줘" sends a document question to the live route:

        vCenter 인증서 교체 방법        -> KB 322249 · Resolution
        vCenter 인증서 교체 절차 보여줘  -> "무엇의 목록인지 알려 주세요. VM, 호스트, 클러스터..."

    That is #204 item 3. It is not a corner: of the 103 words in _DOC_WORDS, 98 lose to "보여줘".
    The five that survive do so from a different rung, not from _DOC_WORDS ("best practice" since #520).

    Fixing it means swapping rungs 11 and 12, which moves a great many neighbouring sentences, so it
    is deliberately NOT done here. This test is the ledger until it is."""

    # The only _DOC_WORDS entries that still reach the documents next to "보여줘", and why.
    SURVIVE = {
        "문서": "rung 10, _DOCUMENT_ONLY -- above the weak live words",
        "하는법": "rung 5, _HOWTO -- above them too",
        "지원되": "rung 6, _CONCEPT",
        "지원하": "rung 6, _CONCEPT",
        "best practice": "rung 5'''', asks_best_practice_520 -- a best practice is a document next to 보여줘 too (#520)",
    }

    def test_the_count_of_document_words_a_show_me_beats_has_not_changed(self):
        beaten = [w for w in _DOC_WORDS if not wants_kb(f"{w} 보여줘")]
        survive = [w for w in _DOC_WORDS if wants_kb(f"{w} 보여줘")]
        self.assertEqual(sorted(survive), sorted(self.SURVIVE),
                         "A rung moved, or a word was added to _DOC_WORDS. If rungs 11 and 12 were "
                         "swapped (#204 item 3), say so in the commit and rewrite this ledger; if a "
                         "word was added, note that next to 보여줘 it changes nothing on its own.")
        self.assertEqual(len(beaten), len(_DOC_WORDS) - len(self.SURVIVE))

    def test_the_sentences_that_made_this_a_defect(self):
        """The customer-shaped pairs from #204. The left one is right; the right one is the defect."""
        for doc, live in (("vCenter 인증서 교체 방법", "vCenter 인증서 교체 절차 보여줘"),
                          ("9.1 업그레이드 순서", "9.1 업그레이드 순서 보여줘"),
                          ("VCF 종료 절차", "VCF 종료 절차 보여줘"),
                          ("릴리스 노트 알려줘", "릴리스 노트 보여줘"),
                          ("알려진 이슈 알려줘", "알려진 이슈 보여줘")):
            with self.subTest(doc=doc):
                self.assertTrue(wants_kb(doc), doc)
            with self.subTest(live=live):
                self.assertFalse(wants_kb(live), f"{live} now wants the documents -- #204 item 3 "
                                                 "may be fixed; if so, rewrite this ledger.")

    def test_the_only_way_past_rung_11_is_a_closed_eight_word_list(self):
        """_HOWTO is the escape hatch, and it is spelled out word by word -- "교체 방법", "설정 절차"
        and "업그레이드 순서" are not in it, which is why the sentences above fall through."""
        self.assertEqual(len(_HOWTO), 8, "If _HOWTO grew, some of the sentences above may now reach "
                                         "the documents; check them and rewrite this ledger.")
        for shape in ("교체방법", "설정절차", "업그레이드순서", "종료절차"):
            with self.subTest(shape=shape):
                self.assertNotIn(shape, _HOWTO)


class TestTheStrongSignalIsReadFromOnePlace(unittest.TestCase):
    """The "strong" half of the decision -- by number, by page, by title -- was written out by hand at
    every call site. #185 shipped with its nsx half doing nothing because that hand-copied formula was
    never finished (found by scripts/routing-regress/kb_line.py, fixed in #197), so it now lives on the
    KB object as names_a_document() and the call sites read it."""

    def test_the_helper_is_the_three_conditions(self):
        from vcenter_mcp.kb import KnowledgeBase                # noqa: PLC0415
        kb = KnowledgeBase("")
        for sentence in ("KB 318256", "p.2710", "Create vSAN Fault Domains", "호스트 목록 보여줘"):
            with self.subTest(sentence=sentence):
                self.assertEqual(
                    kb.names_a_document(sentence),
                    bool(kb.article_id_in(sentence) or kb.page_ref_in(sentence)
                         or kb.titles_a_document(sentence)), sentence)


class TestAnAlertToldByItsNameIsADocumentQuestion(unittest.TestCase):
    """Rung 5' (#393). "TRUSTED_ROOTS 인증서 만료 alarm 이 떠" has no rung of its own: the live word 인증서/알림
    sent it down to live, and the roadmap gate then handed it to Operations, whose Fleet certificate table
    answered "만료 임박 없음" -- KB 326288 explains the alarm. Three signs at once (a name, the word alert/alarm,
    a verb that says it is showing) and no word for a record or a state."""

    DOCUMENT = (
        "TRUSTED_ROOTS 인증서 만료 alarm 이 떠",
        "TRUSTED_ROOTS 인증서 만료 알람이 떠서 어떻게 해야 해?",
        "Operations 에 NSX password expired 경고가 계속 떠",
        "VCF Operations 에 Certificate Status 알림이 계속 나와",
    )
    STAYS_LIVE = (
        "TRUSTED_ROOTS 알람 목록 보여줘",             # a list
        "TRUSTED_ROOTS 알람 현황",                     # a state
        "Certificate Status 알람 몇 건",               # a count
        "어제 발생한 TRUSTED_ROOTS 알람",              # a record
        "VSAN 알람이 떴어",                            # no product-given name
        "알람이 떴어",                                  # no name at all
        "경고가 계속 떠",                               # no name at all
        "Datastore usage 알람이 떴어",                  # a name, but not in the closed list
        "vCenter 알람 보여줘",
        "esx08 알림 있어?",
    )

    def test_the_alert_named_and_showing_is_a_document_question(self):
        for sentence in self.DOCUMENT:
            with self.subTest(sentence=sentence):
                self.assertTrue(wants_kb(sentence), sentence)

    def test_a_record_a_state_or_a_nameless_alert_stays_live(self):
        for sentence in self.STAYS_LIVE:
            with self.subTest(sentence=sentence):
                self.assertFalse(wants_kb(sentence), sentence)

    def test_the_title_alone_is_not_a_question_shape(self):
        """"VCF Operations 이미지 기반 백업" came from a KB title, not an operator's sentence; the operator's
        ("... 백업 어떻게 해") already reaches the documents. Left as it was (admin's QA on #393)."""
        self.assertFalse(wants_kb("VCF Operations 이미지 기반 백업"))
        self.assertTrue(wants_kb("VCF Operations 이미지 기반 백업 어떻게 해"))


class TestALostPasswordIsASymptom(unittest.TestCase):
    """"vCenter root 비밀번호 잊어버렸어" read 비밀번호 as the live word and came back as the Fleet password
    table (#393). 잊어버 joins the symptom words; "잊었" is not added with it."""

    def test_the_lost_password_reaches_the_documents(self):
        for sentence in ("vCenter root 비밀번호 잊어버렸어", "vcenter root password 잊어버렸어", "비밀번호를 잊어버렸는데 어떻게 해"):
            with self.subTest(sentence=sentence):
                self.assertTrue(wants_kb(sentence), sentence)

    def test_a_password_record_is_still_live(self):
        for sentence in ("비밀번호 만료 임박 목록 보여줘", "vCenter 비밀번호 만료 상태"):
            with self.subTest(sentence=sentence):
                self.assertFalse(wants_kb(sentence), sentence)


class TestHowToATermAndATaleOfASymptom(unittest.TestCase):
    """#394 / #396: three shapes the ladder read as a live question because a live noun sat in them.
    "…는 법" (a how-to), "<TERM> 이 뭐야" (a glossary question) and a symptom told as it is
    ("안 맞아", "너무 높아", "났어") all reach the documents; a record word, a named thing or a
    ranking word keeps the question live."""

    DOCUMENT = (
        "Recent Tasks 에 멈춘 작업 지우는 법", "vCenter 라이선스 바꾸는 법", "vm-support 로그 받는 법",
        "CBT 가 뭐야?", "vMotion 이 뭐야",
        "ESXi NTP 시간이 안 맞아", "VM 이 orphaned 로 보여",
        "vGPU 게스트 드라이버가 unlicensed 로 나와", "ESXi root 비밀번호 분실했어",
        "Failed to lock the file 오류가 났어", "Windows 가 BSOD 났어",
    )
    STAYS_LIVE = (
        "esx08 NTP 시간이 안 맞아", "호스트 상태가 뭐야", "esx08 메모리 사용량이 너무 높아",
        "시간이 안 맞는 호스트 목록 보여줘", "메모리 사용량이 너무 높은 VM 상위 5개",
        "orphaned 로 보이는 VM 현황", "어제 오류가 났어 건수",
        # #403 QA (admin) H1: a level told about a metric is Operations'; the KB route sits above the roadmap gate
        "DFW 메모리 사용량이 너무 높아", "호스트 메모리 사용률이 너무 높아", "클러스터 CPU 가 너무 높아",
        "데이터스토어 지연시간이 너무 높아", "CPU 사용률이 너무 높아",
        # M2: a bare "오류가 났어" is better answered by the live alarm table than by "not found in the documents"
        "오류가 났어",
    )
    CAPTIONS = ("※ 읽는 법: 막대는 최근 7일", "읽는 법")

    def test_the_document_shapes_reach_the_documents(self):
        for sentence in self.DOCUMENT:
            with self.subTest(sentence=sentence):
                self.assertTrue(wants_kb(sentence), sentence)

    def test_a_record_a_named_thing_or_a_ranking_stays_live(self):
        for sentence in self.STAYS_LIVE:
            with self.subTest(sentence=sentence):
                self.assertFalse(wants_kb(sentence), sentence)

    def test_a_showing_alert_told_as_a_statement_stays_a_document(self):
        for sentence in ("Operations 에 NSX password expired 경고가 계속 떠 있어", "TRUSTED_ROOTS 인증서 만료 alarm 이 떠"):
            with self.subTest(sentence=sentence):
                self.assertTrue(wants_kb(sentence), sentence)

    def test_a_chart_caption_is_not_a_how_to(self):
        for sentence in self.CAPTIONS:
            with self.subTest(sentence=sentence):
                self.assertFalse(wants_kb(sentence), sentence)


class TestAnAlertAskedAboutNowIsLive(unittest.TestCase):
    """#403 QA (admin) M1: "TRUSTED_ROOTS 알람 현재 떠 있어?" asks the state now -- the live answer, not the article."""

    def test_the_state_now_stays_live(self):
        for sentence in ("TRUSTED_ROOTS 알람 현재 떠 있어?", "TRUSTED_ROOTS 알람 떠 있어?",
                         "Certificate Status 알람 떠 있는 호스트 있어?", "지금 TRUSTED_ROOTS 알람이 떠"):
            with self.subTest(sentence=sentence):
                self.assertFalse(alert_symptom(sentence), sentence)
                self.assertFalse(wants_kb(sentence), sentence)


class TestAlertSymptomIsOneFunction(unittest.TestCase):
    """The gateway's pre_route reads a sentence with the same test as rung 5' (#393): one function, not two copies."""

    def test_the_function_says_what_rung_5_says(self):
        for sentence in ("TRUSTED_ROOTS 인증서 만료 alarm 이 떠", "Operations 에 NSX password expired 경고가 계속 떠"):
            with self.subTest(sentence=sentence):
                self.assertTrue(alert_symptom(sentence), sentence)
                self.assertTrue(wants_kb(sentence), sentence)

    def test_a_record_word_or_a_missing_name_is_not_a_symptom(self):
        for sentence in ("TRUSTED_ROOTS 알람 몇 건 떴어", "알람이 떴어", "VSAN 알람 떴어", "", None):
            with self.subTest(sentence=sentence):
                self.assertFalse(alert_symptom(sentence), sentence)


if __name__ == "__main__":
    unittest.main()
