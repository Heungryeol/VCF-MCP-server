"""#463: "DFW 규칙 추가하는 법" was "문서에서 해당 내용을 찾지 못했습니다": the NSX bundle held the firewall's Antrea,
PowerCLI and design pages but not the vDefend administration chapter. addon-vdefend91-dfw-20261110.tar.gz (kb/nsx,
deploy/kb/make-vdefend91-dfw.py) carries its 18 pages as "vDefend 9.1 문서", in context only when the sentence has a
firewall word (MANUAL_HINTS), and "dfw" / "분산 방화벽" now search "distributed firewall", the words the pages use.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from nsx_mcp.kb import MANUALS, KnowledgeBase, expand_kb_terms, manual_in_context, manual_prefix   # noqa: E402

KBDIR = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "nsx"))
ADDON = os.path.join(KBDIR, "addon-vdefend91-dfw-20261110.tar.gz")


class TestTheVdefendManual(unittest.TestCase):
    def test_the_manual_has_a_name(self):
        self.assertEqual(MANUALS["vdefend91"], "vDefend 9.1 문서")
        self.assertEqual(manual_prefix("vdefend91-add-a-distributed-firewall-policy"), "vdefend91")

    def test_dfw_searches_the_words_the_pages_use(self):
        for q in ("DFW 규칙 추가하는 법", "분산 방화벽 정책 추가 방법", "분산방화벽 규칙"):
            got = expand_kb_terms(q)
            self.assertIn("distributed", got, q)
            self.assertIn("firewall", got, q)

    def test_in_context_only_with_a_firewall_word(self):
        for q in ("DFW 규칙 추가하는 법", "방화벽 규칙이 적용됐는지 확인하는 방법", "보안 정책 만드는 방법", "DFW 제외 목록"):
            self.assertTrue(manual_in_context("vdefend91", q), q)
        # "규칙" alone is DRS's, an alarm's or a storage policy's word too.
        for q in ("세그먼트 만드는 방법", "DRS 규칙 추가 방법", "알람 규칙 설정", "NSX 매니저 백업 설정 방법"):
            self.assertFalse(manual_in_context("vdefend91", q), q)

    def test_nothing_is_added_without_the_words(self):
        self.assertNotIn("distributed", expand_kb_terms("세그먼트 만드는 방법"))


@unittest.skipUnless(os.path.isfile(ADDON), "the vDefend bundle is not in this checkout")
class TestWithTheLoadedDocuments(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._saved = os.environ.get("NSX_KB_CACHE")
        os.environ["NSX_KB_CACHE"] = os.path.join(cls._tmp.name, "kb.json")
        cls.kb = KnowledgeBase(source=KBDIR, min_score=0.5).load()

    @classmethod
    def tearDownClass(cls):
        if cls._saved is None:
            os.environ.pop("NSX_KB_CACHE", None)
        else:
            os.environ["NSX_KB_CACHE"] = cls._saved
        cls._tmp.cleanup()

    def first(self, q, n=1):
        return [s.kb_id for s, _ in self.kb.search(q, limit=n)]

    def test_every_page_of_the_bundle_is_loaded(self):
        # The loader skips a member silently (the docs tooling rule 3): all 18 must be there.
        self.assertEqual(len({s.kb_id for s in self.kb.sections if s.kb_id.startswith("vdefend91-")}), 18)

    def test_the_firewall_how_tos_open_the_vdefend_pages(self):
        self.assertEqual(self.first("DFW 규칙 추가하는 법"), ["vdefend91-add-a-distributed-firewall-policy"])
        self.assertEqual(self.first("방화벽 규칙이 적용됐는지 확인하는 방법"), ["vdefend91-check-rule-realization-status"])
        self.assertEqual(self.first("클러스터별 DFW 활성화 방법"), ["vdefend91-enable-dfw-per-cluster"])

    def test_other_nsx_questions_keep_their_pages(self):
        for q in ("세그먼트 만드는 방법", "NSX 매니저 백업 설정 방법", "T1 게이트웨이 생성 방법 알려줘", "엣지 노드 배포 방법"):
            with self.subTest(q=q):
                self.assertFalse(any(k.startswith("vdefend91-") for k in self.first(q, 3)), (q, self.first(q, 3)))


if __name__ == "__main__":
    unittest.main()
