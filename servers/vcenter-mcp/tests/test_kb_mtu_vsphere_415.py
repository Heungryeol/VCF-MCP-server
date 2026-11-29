"""#415: "MTU 값 변경 절차나 방법 알려줘" opened the NSX MTU guidance page (VCF 9.1 p.3228), and on 159 (11-10) the same
question after a VMkernel MTU table still did: the loaded set had no vSphere page that changes an MTU. The vSphere 9.0
networking pages that do (addon-vsphere90-mtu-20261110.tar.gz in kb/vcenter) are titled with jumbo frames, so the MTU-change
words now also search "jumbo frames", 점보 프레임 has an English side, and the spaced 분산 스위치 means distributed switch.
With the real bundle loaded: "MTU 값 변경 절차" -> Change the Size of the MTU on a vSphere Standard Switch, "VMkernel MTU
변경 방법" -> Enable Jumbo Frames for a VMkernel Adapter, "MTU 권장값" still p.3228 (measured in the PR).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import kb as K                                         # noqa: E402


class TestTheVsphereMtuPages(unittest.TestCase):
    def test_the_manual_has_a_name(self):
        self.assertEqual(K.MANUALS["vsphere90"], "vSphere 9.0 문서")

    def test_changing_an_mtu_also_searches_jumbo_frames(self):
        for q in ("MTU 값 변경 절차나 방법 알려줘", "VMkernel MTU 변경 방법", "MTU 설정"):
            got = K.expand_kb_terms(q)
            self.assertIn("jumbo", got, q)
            self.assertIn("frames", got, q)
        self.assertIn("jumbo", K.expand_kb_terms("점보 프레임 설정 방법"))

    def test_the_recommended_value_is_not_a_change(self):
        self.assertNotIn("jumbo", K.expand_kb_terms("MTU 권장값"))

    def test_the_spaced_distributed_switch(self):
        self.assertIn("distributed", K.expand_kb_terms("분산 스위치 MTU 변경 방법"))

    def test_a_summary_chip_names_a_page_without_a_page_number_by_its_title(self):
        # 159, 11-10: the chip read "vSphere 9.0 문서 요약해줘" -- every vSphere 9.0 page has that name.
        self.assertEqual(K._summary_target("KB 318352 · Resolution"), "KB 318352")
        self.assertEqual(K._summary_target("VCF 9.1 문서 p.3228 · Guidance to Set Maximum Transmission Unit"), "VCF 9.1 문서 p.3228")
        self.assertEqual(K._summary_target("vSphere 9.0 문서 · Enable Jumbo Frames for a VMkernel Adapter"),
                         "vSphere 9.0 문서 · Enable Jumbo Frames for a VMkernel Adapter")
        # (#482 admin QA, fifth) cut at 60 now, not 48: this title is 55 characters and is kept whole
        self.assertEqual(K._summary_target("vSphere 9.0 문서 · Change the Size of the MTU on a vSphere Standard Switch"),
                         "vSphere 9.0 문서 · Change the Size of the MTU on a vSphere Standard Switch")
        long = K._summary_target("vSphere 9.0 문서 · Change the Size of the MTU on a vSphere Standard Switch of a Host in a Cluster")
        self.assertTrue(long.startswith("vSphere 9.0 문서 · Change the Size of the MTU") and long.endswith("…"), long)
        self.assertEqual(K._summary_target("no separator"), "")

    def test_nothing_is_added_without_the_words(self):
        for english in ("jumbo", "distributed"):
            self.assertNotIn(english, K.expand_kb_terms("데이터스토어 여유 공간 보여줘"), english)


if __name__ == "__main__":
    unittest.main()
