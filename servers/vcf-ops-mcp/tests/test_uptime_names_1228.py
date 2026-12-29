"""#1195 O-66·O-68·O-72: 이름을 버리고 전체의 업타임을 말없이 냈거나("esxi7 호스트 업타임", "app-uptime VM 조회"), 숫자 없는 이름에 답이 없었다("Production 업타임").
A name dropped with no word of it, a word inside a name read as what is asked, and a name with no digit left unanswered."""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_scope_trend as T  # noqa: E402
import test_uptime_trend_alone_1228 as U  # noqa: E402
from product_mcp import uptime  # noqa: E402


class WithProduction(U.Lab):
    def __init__(self, *a):
        super().__init__(*a)
        for kind, rid, name in (("VirtualMachine", "x7", "Production"), ("ClusterComputeResource", "x8", "Staging")):
            self.kinds.setdefault(kind, []).append(T.res(rid, name, kind))
        self.SECONDS = dict(self.SECONDS, x7=86400 * 4.0)


def ask(q, lab=None):
    svc = U.service()
    if lab:
        svc.client = lab()
    out = asyncio.run(svc.query(request=q)) or {}
    return str(out.get("reply") or out.get("suggested_reply") or out)


class TestANameIsNotDroppedUnsaid(unittest.TestCase):
    def test_a_host_name_that_is_not_there(self):
        for name in ("esxi7", "esxi-01", "ESXi8"):
            head = ask(f"{name} 호스트 업타임").splitlines()[0]
            self.assertEqual(head, f"호스트 3개의 System Uptime입니다. '{name}' 이름의 객체를 찾지 못해 거르지 않은 전체입니다(no such name found, not filtered).")
        for q, n in (("호스트 업타임", 3), ("esx08 호스트 업타임", 1), ("esxi7.0 호스트 업타임", 3), ("ESXi 7 호스트 업타임", 3), ("ks-mgmt-cl01 호스트 업타임", 3)):
            self.assertEqual(ask(q).splitlines()[0], f"호스트 {n}개의 System Uptime입니다.", q)
        self.assertIn("이름의 객체가 Operations 에 없습니다", ask("esxi7 업타임"))

    def test_a_lookup_that_failed_is_not_absent(self):
        self.assertNotIn("찾지 못해", U.ask("esxi7 호스트 업타임", down=True))

    def test_the_word_inside_a_name(self):
        said = ask("app-uptime VM 조회")
        self.assertNotIn("System Uptime", said)
        self.assertEqual(said.splitlines()[0], ask("ks-ops VM 조회").splitlines()[0])            # the list any other VM's name gets
        self.assertTrue(ask("app-uptime VM CPU 사용률").startswith("가상 머신 12개의 CPU Usage (%)입니다. 'app-uptime' 로 거르지 않은 전체입니다"))
        for q in ("app-uptime VM 얼마나 켜져 있어?", "app-uptime VM 며칠째 켜져 있어?", "app-uptime VM 마지막 재부팅"):          # asked in other words
            self.assertEqual(uptime.only_in_a_name(q), "", q)
        self.assertTrue(ask("app-uptime VM 얼마나 켜져 있어?").startswith("가상 머신 12개의 System Uptime입니다."))
        for q in ("app-uptime VM 업타임", "app-uptime 업타임"):
            self.assertTrue(ask(q).startswith("가상 머신 1개의 System Uptime입니다."), q)
        self.assertTrue(ask("VM uptime 조회").startswith("가상 머신 12개의 System Uptime입니다."))

    def test_a_name_with_no_digit(self):
        for q in ("Production 업타임", "Production VM 업타임", "production 가동 시간 알려줘"):
            said = ask(q, WithProduction)
            self.assertTrue(said.startswith("가상 머신 1개의 System Uptime입니다."), (q, said[:120]))
            self.assertIn("| Production | 4일", said)
        for q in ("Production 호스트 업타임", "Staging 업타임", "Oracle 업타임", "운영 업타임", "Production 빼고 VM 업타임", "Production 업타임 긴 순", "web 업타임"):
            self.assertNotIn("가상 머신 1개의", ask(q, WithProduction), q)
        for q in ("vCenter 업타임", "ESXi 업타임", "Host uptime", "show the uptime", "Production 서버 점검 업타임", "Production CPU 업타임"):
            self.assertEqual(uptime.plain_name(q), "", q)


if __name__ == "__main__":
    unittest.main()
