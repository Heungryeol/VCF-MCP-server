"""This product's own name in the sentence is where one product's logs are looked for, not a reason to leave the product
unread (158, 2026-12-28): "VCF Operations for Logs 에서 NSX Manager 로그 보여줘" showed the newest lines of every host."""
import os
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.dirname(__file__))
from test_logs import FakeClient, LINES, line, run, service  # noqa: E402

HOSTS = {"vcenter": "ks-vcs9-mgmt.rainbow.lab", "nsx": "ks-nsx9-mgr.rainbow.lab", "sddc": "ks-sddc.rainbow.lab",
         "operations": "ks-ops.rainbow.lab"}
OWN = [line(h, f"app: {k} line of its own", 5) for k, h in HOSTS.items()]


def asked(cap=2800):
    svc = service(FakeClient(LINES + OWN), cap)
    svc.config = replace(svc.config, product_hosts=HOSTS)
    return svc


class TestTheProductNamedBesideOurOwnName(unittest.TestCase):
    def test_the_products_own_lines_are_shown(self):
        for text, key in (("VCF Operations for Logs 에서 NSX Manager 로그 보여줘", "nsx"),
                          ("vcf operations for logs에서 NSX 매니저의 로그 보여줘", "nsx"),
                          ("Ops for Logs 에서 vCenter 로그 보여줘", "vcenter"),
                          ("Aria Operations for Logs 에서 최근 1시간 vCenter 로그", "vcenter"),
                          ("VCF Operations for Logs SDDC Manager 로그 보여줘", "sddc"),
                          ("Log Insight 에 쌓인 vCenter 서버 로그 보여줘", "vcenter"),
                          ("Operations for Logs 에서 VCF Operations 로그 보여줘", "operations")):
            with self.subTest(text):
                out = run(asked(1500).query(text))
                self.assertIn(f"로그(Logs) {HOSTS[key]} ", out["reply"])
                self.assertIn(f"{key} line of its own", out["reply"])
                self.assertNotIn("전체 호스트", out["reply"])
                self.assertNotIn("Xid", out["reply"])

    def test_the_alert_question_is_scoped_to_the_product_too(self):
        self.assertEqual(asked()._product_word("vcf operations for logs 에서 nsx manager 알림 원인"), ("NSX Manager", "nsx"))

    def test_any_other_sentence_is_read_as_before(self):
        svc = asked()
        for text in ("VCF Operations for Logs 에서 로그 보여줘", "VCF Operations for Logs 로그 보여줘",
                     "VCF Operations for Logs 에서 vCenter 말고 NSX 로그", "VCF Operations for Logs 에서 NSX 제외한 로그",
                     "VCF Operations for Logs 에서 NSX 로그 말고 전부", "VCF Operations for Logs 에서 vCenter 와 NSX 로그",
                     "VCF Operations for Logs 에서 vCenter 로그와 NSX 로그", "VCF Operations for Logs 에서 NSX Edge 로그",
                     "VCF Operations for Logs 로 vCenter 로그 보내는 방법", "vCenter 로그를 VCF Operations for Logs 로 전송",
                     "VCF Operations for Logs 에서 vCenter 로그 수집 상태", "VCF Operations for Logs 에 vCenter 로그 안 들어와",
                     "VCF Operations for Logs 와 vCenter 연동 로그", "VCF Operations for Networks 에서 NSX 로그"):
            with self.subTest(text):
                self.assertEqual(svc._product_host(text), "")
                self.assertIsNone(svc._product_word(text.lower()))


if __name__ == "__main__":
    unittest.main()
