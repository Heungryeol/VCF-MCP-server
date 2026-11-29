"""#395, NSX copy of the KB: "VM 전원이 안 켜져" must not put the Lenovo / Arista manuals in context (the weak hints of a
hardware manual do not count in a sentence about a virtual machine). The vCenter copy has the ranking test over a bundle.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_vm_not_server_395
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from nsx_mcp.kb import manual_in_context   # noqa: E402


class TestTheManualIsInContextOnlyForTheServer(unittest.TestCase):

    def test_a_vm_sentence_does_not_put_a_hardware_manual_in_context(self):
        for q in ("VM 전원이 안 켜져", "VM 이 부팅이 안 돼", "가상 머신 전원이 안 켜져요", "esx08 에서 VM 전원이 안 켜져"):
            for prefix in ("sr650v4", "sr650v4msg", "eos422", "arista7050"):
                with self.subTest(q=q, prefix=prefix):
                    self.assertFalse(manual_in_context(prefix, q))

    def test_a_server_sentence_or_a_name_still_does(self):
        for q in ("서버 전원이 안 켜져", "SR650 전원이 안 켜져", "Lenovo 서버에 올린 VM 전원이 안 켜져"):
            with self.subTest(q=q):
                self.assertTrue(manual_in_context("sr650v4", q))
        self.assertTrue(manual_in_context("arista7050", "VM 이 붙은 Arista 스위치 포트 LED"))

    def test_the_other_manuals_are_not_touched(self):
        self.assertTrue(manual_in_context("vgpu19", "VM 에 vGPU 프로파일 붙이는 법"))


if __name__ == "__main__":
    unittest.main()
