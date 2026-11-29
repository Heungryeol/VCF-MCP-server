"""#395 (B, 2026-11-11): document questions whose action word the glossary lacked opened an unrelated page first.

"응답 없는 VM 강제로 끄는 방법" opened the STS signing-certificate page, "HA 장애조치로 재시작된 VM 확인하는 법" an NSX Edge HA
page, "Private AI Services 지원 번들 수집 방법" "Import a CA Trust Bundle", "vsphere 인증서 다시 생성하는 방법" a custom web
certificate page. The English each article uses is given to those words only (kb.KB_TERMS, measured on the loaded index); a
forced power-off is neither "force" (Force provisioning) nor a guest shutdown.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import kb as K  # noqa: E402


def words(q):
    return set(K.expand_kb_terms(q))


class TestTheActionWords(unittest.TestCase):
    def test_each_word_gets_the_english_its_article_uses(self):
        for q, want in (("응답 없는 VM 강제로 끄는 방법", {"unresponsive", "powering", "poweroff"}),
                        ("HA 장애조치로 재시작된 VM 확인하는 법", {"restarted", "failover"}),
                        ("Private AI Services 지원 번들 수집 방법", {"gathering", "gather", "bundle"}),
                        ("vsphere 인증서 다시 생성하는 방법", {"regenerate"}),
                        ("vMotion 네트워크 대역폭 요구사항", {"bandwidth"}),
                        ("가상 디스크 축소(shrink) 하는 방법", {"vmdk", "shrink"})):
            with self.subTest(q=q):
                self.assertTrue(want <= words(q), (q, sorted(words(q))))

    def test_a_forced_power_off_is_not_force_provisioning_nor_a_shutdown(self):
        for q in ("응답 없는 VM 강제로 끄는 방법", "VM 강제 종료 방법", "VM 강제종료"):
            with self.subTest(q=q):
                got = words(q)
                self.assertFalse({"force", "forced"} & got, (q, sorted(got)))
                self.assertFalse({"shutdown", "shutting"} & got, (q, sorted(got)))
        # Force and shutdown are still what the plain words mean.
        self.assertIn("force", words("강제 동기화 방법"))
        self.assertIn("shutdown", words("vCenter 종료 절차"))

    def test_a_host_that_does_not_respond_is_not_the_vm_article(self):
        # Only a VM that does not respond: "응답 없는 호스트 목록" went to the VM power-off article when every 응답 없 did.
        self.assertNotIn("unresponsive", words("응답 없는 호스트 목록"))

    def test_a_restarted_service_is_not_the_ha_restart_article(self):
        # A's review of #554: "재시작된" on every sentence sent "재시작된 서비스 확인" away from KB 344633 (services).
        self.assertNotIn("restarted", words("재시작된 서비스 확인"))
        self.assertIn("restarted", words("HA 로 재시작된 가상 머신 찾기"))

    def test_the_words_left_out_stay_out(self):
        # Measured and left out (see the comment above the entries in kb.py): each sent other questions to wrong pages.
        for q, token in (("VM 메모리 늘리는 방법", "increase"), ("VM IP 주소 찾는 방법", "identify"),
                         ("VM 데이터 다른 데이터스토어로 옮기려면?", "migrate")):
            with self.subTest(q=q):
                self.assertNotIn(token, words(q))


if __name__ == "__main__":
    unittest.main()
