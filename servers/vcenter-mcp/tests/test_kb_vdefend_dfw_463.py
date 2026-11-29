"""#463 (the vCenter twin of kb.py; the bundle itself is in kb/nsx only): "DFW 규칙 추가하는 법" was "문서에서 해당 내용을 찾지 못했습니다": the NSX bundle held the firewall's Antrea,
PowerCLI and design pages but not the vDefend administration chapter. addon-vdefend91-dfw-20261110.tar.gz (kb/nsx,
deploy/kb/make-vdefend91-dfw.py) carries its 18 pages as "vDefend 9.1 문서", in context only when the sentence has a
firewall word (MANUAL_HINTS), and "dfw" / "분산 방화벽" now search "distributed firewall", the words the pages use.
"""
from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from vcenter_mcp.kb import MANUALS, expand_kb_terms, manual_in_context, manual_prefix   # noqa: E402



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


if __name__ == "__main__":
    unittest.main()
