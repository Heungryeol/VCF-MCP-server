"""Three questions for the manuals that were answered with a table of this environment (#1195): the guests', the vGPU VMs' and the hosts'."""
import unittest

from vcenter_mcp import manual_ask
from vcenter_mcp.tools import wants_kb


class TestAQuestionForTheManuals(unittest.TestCase):
    def test_the_three(self):
        for q in ("multipath 구성 단계 알려줘", "스토리지 multipath 설정 단계 알려줘", "GPU Operator v25.3.1 로 올려도 돼?", "GPU Operator 25.3 버전으로 올려도 될까요?", "license server down impact on vCenter", "license server down impact",
                  "what is the impact of license server outage"):
            with self.subTest(sentence=q):
                self.assertTrue(wants_kb(q))

    def test_no_wider(self):
        # Read by the shape alone these opened articles of something else at three stars (QA of bbd0a300).
        for q in ("HA 구성 단계", "vMotion 설정 단계", "VLAN 설정 단계", "backup 설정 단계", "NSX 9.1 로 올려도 돼?", "Avi 31.2.1 로 올려도 돼?", "iSCSI 구성 단계", "EVC 모드 설정 단계", "vSphere HA 구성 단계", "vCenter 9.1 로 올려도 돼?",
                  "NSX Edge 배포 단계", "DRS 설정 단계 보여줘"):
            with self.subTest(sentence=q):
                self.assertFalse(manual_ask.asks(q))

    def test_what_is_of_this_environment(self):
        for q in ("현재 업그레이드 단계 알려줘", "지금 어떤 설치 단계야?", "esx08 구성 단계 알려줘", "VM 생성 단계 알려줘", "경로 이중화 구성 단계 알려줘", "esx08 9.1 로 올려도 돼?", "esx08 을 9.1.1 로 올려도 돼?", "VM 하드웨어 21 로 올려도 돼?",
                  "vGPU 쓰는 VM 목록", "GPU Operator v25.3.1 VM 목록", "vCenter down impact", "host down impact", "vCenter 9.1.1 로 올려줘", "GPU Operator v25.3.1 로 올려도 되는 호스트"):
            with self.subTest(sentence=q):
                self.assertFalse(manual_ask.asks(q))

    def test_a_long_sentence_costs_nothing(self):
        import time
        start = time.monotonic()
        for q in ("multipath" + " " * 2000 + "구성 단계", " " * 4000, "a 구성 " * 2000, "v1.2.3 로 " * 2000, "license server down " * 1000):
            manual_ask.asks(q)
        self.assertLess(time.monotonic() - start, 1.0)


if __name__ == "__main__":
    unittest.main()
