"""bom.py -- VCF BOM 대조 (2026-11-10 B). 버전 문자열 읽기와 판정만 본다; 버전 표와의 결합은 test_smoke 의 VCF 버전 시험에."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import bom                                 # noqa: E402


class TestParse(unittest.TestCase):
    def test_operations_version_strings_give_release_and_build(self):
        self.assertEqual(bom.parse("9.1.1.0.25713928"), ("9.1.1", "25713928"))   # VCF_Version / VCVersion / NSXVersion
        self.assertEqual(bom.parse("9.1.1-25714478"), ("9.1.1", "25714478"))     # summary|version (ESXi)
        self.assertEqual(bom.parse("9.1.0.0.25370922"), ("9.1.0", "25370922"))
        self.assertEqual(bom.parse("-"), ("", ""))
        self.assertEqual(bom.parse(""), ("", ""))

    def test_the_lab_builds_are_the_911_bom(self):
        # ks-ops.rainbow.lab 11-10: VCF 25713928, vCenter 25712839, NSX 25691509, ESXi 25714478 -- 공식 9.1.1 표와 같다.
        for comp, ver in (("sddc", "9.1.1.0.25713928"), ("vcenter", "9.1.1.0.25712839"),
                          ("nsx", "9.1.1.0.25691509"), ("esx", "9.1.1-25714478")):
            self.assertEqual(bom.judge("9.1.1", comp, ver)[0], "match", comp)


class TestJudge(unittest.TestCase):
    def test_a_build_from_the_other_release_is_said_not_called_wrong(self):
        st, text = bom.judge("9.1.1", "vcenter", "9.1.0.0.25370922")
        self.assertEqual(st, "other_release")
        self.assertIn("9.1.0 BOM 빌드", text)
        self.assertNotIn("틀", text)

    def test_an_unlisted_build_is_outside_the_bom_possibly_a_patch(self):
        st, text = bom.judge("9.1.1", "nsx", "9.1.1.0.25800001")
        self.assertEqual(st, "unknown")
        self.assertIn("BOM 표에 없음", text)
        self.assertIn("패치 빌드일 수 있음", text)

    def test_an_unread_version_is_unread_not_a_mismatch(self):
        self.assertEqual(bom.judge("9.1.1", "esx", "-")[0], "unread")

    def test_a_release_without_a_table_gives_no_line(self):
        self.assertEqual(bom.verdict("ks-vcf", "9.0.1.0.24900000", [("d", "9.0.1.0.1", "9.0.1.0.2", [])]), ("", "", {}))

    def test_the_verdict_counts_every_esxi_version_once(self):
        line, short, states = bom.verdict("ks-vcf", "9.1.1.0.25713928",
                                          [("ks-mgmt", "9.1.1.0.25712839", "9.1.1.0.25691509",
                                            ["9.1.1-25714478", "9.1.1-25714478", "9.1.0-25370933"])])
        self.assertIn("4/5개 일치, 다른 것 1개", line)
        self.assertIn("ESXi 9.1.0-25370933 는 9.1.0 BOM 빌드(같은 계열 다른 유지보수 릴리스) (1대)", line)
        self.assertEqual(states["ks-mgmt/esx/9.1.0-25370933"], "other_release")
        self.assertEqual(short, "VCF 9.1.1 BOM 대조: 4/5개 일치, 다른 것 1, 읽지 못함 0 (ks-mgmt ESXi 9.1.0 BOM).")

    def test_no_domain_build_read_is_not_judged(self):
        # 관리자 QA #439 1번: 도메인 없음 / 도메인은 있으나 빌드 셋 다 못 읽음 -> "모두 BOM 빌드" 가 아니라 "판정 못 함".
        line, short, states = bom.verdict("ks-vcf", "9.1.1.0.25713928", [])
        self.assertIn("판정 못 함(not judged)", line)
        self.assertNotIn("모두", line)
        self.assertIn("판정 못 함", short)
        line, _, states = bom.verdict("ks-vcf", "9.1.1.0.25713928", [("ks-mgmt", "-", "-", [])])
        self.assertIn("판정 못 함(not judged)", line)
        self.assertIn("ks-mgmt: ESXi 빌드 못 읽음(호스트 0대)", line)
        self.assertEqual(states["ks-mgmt/vcenter"], "unread")

    def test_unread_is_counted_apart_from_other(self):
        # QA 4번: 빌드를 못 읽은 제품은 "다른 것" 이 아니다.
        line, short, _ = bom.verdict("ks-vcf", "9.1.1.0.25713928",
                                     [("ks-mgmt", "9.1.1.0.25712839", "-", ["9.1.1-25714478"])])
        self.assertIn("3/4개 일치, 읽지 못함 1개(판정 밖, not read) -- ks-mgmt: NSX 빌드 못 읽음", line)
        self.assertNotIn("다른 것", line)
        self.assertEqual(short, "VCF 9.1.1 BOM 대조: 3/4개 일치, 다른 것 0, 읽지 못함 1 (ks-mgmt NSX 못 읽음).")


if __name__ == "__main__":
    unittest.main()
