"""Issue #520 (B, 11-11; 159 re-check 11-12): vCenter did not read "모범 사례 · best practice" as a document question.

"알림 정의 모범 사례 보여줘" and "비밀번호 관리 best practice" carry an alert or a password word, and the topic gate handed
them to Operations ("not_available_yet"), which says a best practice is a document (#514, #522) -- the sentence went
round. The ones that did reach the documents found the wrong page: "알림" is searched as notification and "정의" as
nothing, so "VCF Operations 알림 정의 모범 사례" opened p.6566 Creating Notification Rules for Tenant.

  - wants_kb rung 5'''' (kb.asks_best_practice_520): a best practice is a document, next to "보여줘" too, unless the
    sentence holds this environment up to it (위반 · 준수 · 점수 · 대로 · 맞아 · 돼 있어 …, B's list on #522) or names an
    object ("esx08 알림 best practice").
  - tools.query: a best practice the documents did not answer says "not found" instead of handing it to Operations.
  - kb._page_before_on_the_same_page (admin QA P2-1): a manual page opened part-way pages through its own earlier
    chunks first, then on to where the answer would have gone next.
  - kb._far_from_the_page (admin QA P2-1): the pages offered under a manual page are within ten pages of it, not the
    first headings of its chapter ("Infrastructure Modernization (p.805)" under p.1306).
  - kb.KB_TERMS: "알림 정의" -> alert definition, "<…>정의 모범 사례" -> definition best practices, "비밀번호 관리 모범 사례"
    -> password management recommendations. The bare "모범 사례" is not mapped: as "best practices" it outranked the
    subject ("vSAN 암호화 모범사례" took a Python client page).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_best_practice_520
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from vcenter_mcp.kb import asks_best_practice_520, wants_kb   # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
KBDIR = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "vcenter"))
HAS_BUNDLE = os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR))

# The issue's sentences, and the same question in other words.
ISSUE = ("알림 정의 모범 사례 보여줘", "알림 정의 best practice", "비밀번호 관리 best practice",
         "VCF Operations 알림 정의 모범 사례")
DOCUMENT = ISSUE + ("VCF Operations 알림 정의 모범 사례 보여줘", "Alert 정의 모범 사례", "경보 정의 모범 사례",
                    "알림 정의 모범사례 알려줘", "Operations 알림 정의 베스트 프랙티스", "알림 정의 모범 사례 그대로 알려줘",
                    "비밀번호 관리 모범 사례", "패스워드 관리 Best Practice 보여줘", "알림 정의 권장 구성 알려줘",
                    "vSAN 모범 사례", "스냅샷 모범 사례 보여줘", "알람 모범 사례 보여줘")
# This environment held up to the practice, an Operations row picked by it, or a named object: not this rung.
NOT_THIS = ("HA 설정 best practice 맞아?", "NSX Manager 백업 모범 사례대로 되고 있어?", "esx08 알림 best practice 대로 설정됐어?",
            "ks-mgmt-cl01 HA 설정 모범 사례대로 되어 있어?", "best practice 위반 VM 보여줘", "모범 사례 미흡 호스트",
            "보안 모범 사례 준수율", "best practice score 낮은 클러스터", "best practice 대비 현재 설정 점검",
            "가장 시급한 개선 항목 best practice 기준으로 알려줘", "30일 이내 만료 인증서 모범 사례 기준으로 있어?",
            "bestpractice-test VM 상태", "oversized VM 권장 구성 보여줘", "VM 목록 보여줘")


class TestTheTone(unittest.TestCase):

    def test_a_best_practice_is_a_document(self):
        for q in DOCUMENT:
            with self.subTest(q=q):
                self.assertTrue(asks_best_practice_520(q), q)
                self.assertTrue(wants_kb(q), q)

    def test_this_environment_held_up_to_it_is_not_this_rung(self):
        for q in NOT_THIS:
            with self.subTest(q=q):
                self.assertFalse(asks_best_practice_520(q), q)

    def test_a_name_with_the_words_inside_is_no_best_practice(self):
        self.assertFalse(wants_kb("bestpractice-test VM 상태"))


@unittest.skipUnless(HAS_BUNDLE, "kb/vcenter bundle not in this checkout")
class TestWithTheLoadedDocuments(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._saved = os.environ.get("VC_KB_CACHE")
        os.environ["VC_KB_CACHE"] = os.path.join(cls._tmp.name, "kb.json")
        import demo_dryrun
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService, slim_result
        demo_dryrun.build(2800)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True,
                        lean_tools=True, turn_memory="none", kb_source=KBDIR, kb_response_chars=2400, kb_translate="all")
        cls.service = ToolService(config, index, demo_dryrun.Rest())
        cls.service.vim = demo_dryrun.Vim()
        paging = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True,
                        lean_tools=True, turn_memory="global", kb_source=KBDIR, kb_response_chars=2400, kb_translate="kb")
        cls.paging = ToolService(paging, index, demo_dryrun.Rest())
        cls.paging.vim = demo_dryrun.Vim()
        cls.slim = staticmethod(slim_result)

    @classmethod
    def tearDownClass(cls):
        if cls._saved is None:
            os.environ.pop("VC_KB_CACHE", None)
        else:
            os.environ["VC_KB_CACHE"] = cls._saved
        cls._tmp.cleanup()

    def ask(self, q):
        return self.slim(asyncio.run(self.service.query(request=q, limit=15)))

    def test_the_alert_definition_sentences_open_the_best_practices_page(self):
        # Before: not_available_yet (handed to Operations), p.6566 Notification Rules for Tenant, p.4614, p.1317.
        for q in ("알림 정의 모범 사례 보여줘", "알림 정의 best practice", "VCF Operations 알림 정의 모범 사례",
                  "VCF Operations 알림 정의 모범 사례 보여줘", "경보 정의 모범 사례", "알림 정의 모범사례 알려줘"):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertEqual(out.get("source"), "kb", out)
                self.assertIn("Alert Definition Best Practices", out.get("headline", ""), out.get("headline"))

    def test_the_password_sentence_opens_the_recommendations(self):
        out = self.ask("비밀번호 관리 best practice")
        self.assertEqual(out.get("source"), "kb", out)
        self.assertIn("Recommendations for VCF Account and Password Management", out.get("headline", ""))

    def test_the_rest_of_the_recommendations_page_is_its_beginning(self):
        # #570 admin QA P2-1: the answer opened the last chunk of p.1306 (the table's rotation rows) and "나머지 보여줘"
        # went on to p.1307 Fleet Configuration Management -- the guidelines and the table head were never shown.
        ask = lambda q: self.slim(asyncio.run(self.paging.query(request=q, limit=15)))
        first = ask("비밀번호 관리 best practice")
        self.assertIn("p.1306", first.get("headline", ""))
        seen = []
        for _ in range(2):
            out = ask("나머지 보여줘")
            self.assertIn("p.1306", out.get("headline", ""), out.get("headline"))
            self.assertNotIn("p.1307", out.get("headline", ""))
            seen.append(" ".join((r.get("excerpt") or "") for r in out.get("data") or []))
        self.assertIn("Follow these guidelines", seen[0])
        self.assertIn("| Category | Recommendation |", seen[1])

    def test_the_lead_line_does_not_get_into_the_chips(self):
        # #614 QA 614-1: the lead was pasted on the front of `headline`, where the tool layer reads the document
        # reference for its "… 요약해줘" chip -- the chip became the whole lead sentence.
        ask = lambda q: self.slim(asyncio.run(self.service.query(request=q, limit=15)))
        for q in ("vSAN 모범 사례", "알림 정의 모범 사례 보여줘", "네트워킹 모범 사례", "비밀번호 관리 best practice", "모범 사례"):
            with self.subTest(q=q):
                out = ask(q)
                for chip in out.get("next") or []:
                    self.assertNotIn("모범 사례(Best Practices)", chip)
                    self.assertLess(len(chip), 110, chip)
        self.assertIn("2편입니다", ask("vSAN 모범 사례").get("lead", ""))

    def test_the_rest_after_the_list_is_not_the_document_before_it(self):
        # #614 QA 614-5: the list opens no document, yet "나머지 보여줘" read on from the one before it.
        ask = lambda q: self.slim(asyncio.run(self.paging.query(request=q, limit=15)))
        self.assertIn("p.3023", ask("vSAN 암호화 켜는 법").get("headline", ""))
        self.assertEqual((ask("HA 모범 사례").get("used") or {}).get("source"), "knowledge-base")
        rest = ask("나머지 보여줘")
        self.assertNotIn("p.3023", str(rest.get("headline", "")))
        self.assertIn("모범 사례 목록", str(rest))

    def test_the_offers_under_a_manual_page_are_near_it(self):
        # #570 admin QA P2-1: under p.1306 the second chip was "Infrastructure Modernization (p.805) 보여줘" -- the first
        # heading of a chapter of 1,011 sections. With the deployed setting (VC_KB_TRANSLATE=kb) it showed every time.
        import re
        for q, page in (("비밀번호 관리 best practice", 1306), ("vSAN ESA 요구사항이 뭐야?", 860)):
            with self.subTest(q=q):
                out = self.slim(asyncio.run(self.paging.query(request=q, limit=15)))
                self.assertIn(f"p.{page} ", out.get("headline", ""))
                offers = out.get("next") or []
                self.assertTrue(offers, out)
                self.assertFalse([o for o in offers if "(p.805)" in o], offers)
                for offer in offers:
                    found = re.search(r"\(p\.(\d+)\) 보여줘$", offer)
                    if found:
                        self.assertLessEqual(abs(int(found.group(1)) - page), 10, offer)

    def test_a_password_management_fault_keeps_its_page(self):
        # "비밀번호 관리" alone is not mapped: it moved this sentence off p.4185 Remediate Passwords.
        out = self.ask("NSX Compute Manager 가 VCF 비밀번호 관리에서 Disconnected 로 나오는 원인")
        self.assertIn("Remediate Passwords", out.get("headline", ""))

    def test_a_best_practice_the_documents_lack_is_not_handed_to_operations(self):
        # The documents found nothing (as "알림 정의 best practice" did before the terms): "not found", not Operations --
        # which would say it is a document question and hand it back.
        from unittest import mock
        with mock.patch.object(self.service.kb, "answer", return_value=None):
            out = self.ask("알림 정의 best practice")
        self.assertNotEqual(out.get("error"), "not_available_yet", out)
        self.assertIn("찾지 못했습니다", str(out.get("headline") or out.get("reply") or out))

    def test_an_alert_best_practice_without_definition_is_the_same_page(self):
        for q in ("알람 모범 사례 보여줘", "vCenter 알람 모범 사례"):
            with self.subTest(q=q):
                self.assertIn("Alert Definition Best Practices", self.ask(q).get("headline", ""))

    def test_an_operations_row_question_is_still_handed_over(self):
        out = self.ask("가장 시급한 개선 항목 best practice 기준으로 알려줘")
        self.assertEqual(out.get("error"), "not_available_yet", out)


if __name__ == "__main__":
    unittest.main()
