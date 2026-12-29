"""A host's own address by its name (159, 2026-12-25): "esx08 관리 IP 알려줘" was the guests' table, 15 of 145 VMs, the name dropped."""
import asyncio
import unittest
from unittest import mock

import demo_dryrun
from test_this_host_1223 import WAYS, talk
from vcenter_mcp import host_ip as H
from vcenter_mcp.tools import slim_result

ONE = {
    "management": ("esx08 관리 IP 알려줘", "esx08 관리 IP", "esx08의 관리 IP는?", "esx08 관리용 IP 주소 뭐야", "esx08 관리망 아이피 알려줘", "esx08 호스트 관리 IP 보여줘", "호스트 esx08 관리 IP", "ESXi esx08 Management IP",
                   "esx08 mgmt ip", "그럼 esx08 관리 IP 는?", "esx08 관리 네트워크 IP 주소 확인해줘", "what is the management IP of esx08?"),
    "": ("esx08 IP", "esx08 IP 주소 뭐야", "esx08 아이피 알려줘", "esx08 주소 뭐야?", "esx08 호스트 IP 알려줘", "ip address of esx08"),
    "vmotion": ("esx08 vMotion IP", "esx08 의 vMotion 네트워크 IP 알려줘"), "vsan": ("esx08 vSAN IP", "esx08 vSAN 망 IP 주소"), "tep": ("esx08 TEP IP", "esx08 NSX TEP IP 알려줘")}
EVERY = ("호스트 관리 IP 목록", "ESXi 관리 IP 보여줘", "ESXi 서버 IP 목록", "모든 호스트 관리 IP", "호스트별 관리 IP 알려줘", "전체 호스트 IP 목록", "호스트들의 vSAN IP 목록", "호스트 IP")
NOT = ("bvx-testvm01 IP", "bvx-testvm01 IP 주소 알려줘", "esx08 VM IP 목록", "esx08 에 있는 VM IP", "VM IP 목록", "vCenter IP", "NSX 매니저 관리 IP", "esx08 게이트웨이 IP", "esx08 DNS IP", "esx08 iDRAC IP", "esx08 관리 IP 말고 vMotion IP",
       "esx08 관리 IP 빼고 IP", "esx08 IP 바꿔줘", "esx08 IP 변경 방법", "esx08 IP 중복 있어?", "esx08 IP 언제 바뀌었어?", "esx08 관리 IP 핑 안 돼", "관리 IP 10.0.0.10 인 호스트", "esx08 IP 이면 어떻게 돼?",
       "esx08 관리 IP 랑 상태", "관리 IP 알려줘", "IP", "서버 IP 목록 보여줘", "서버 IP 알려줘", "모든 서버 IP", "서버별 IP 목록")


def ask(text, name="", svc=None, cap=2800):
    return asyncio.run((svc or demo_dryrun.build(cap)).query(request=text, name=name, limit=20))


class TestWhichSentences(unittest.TestCase):
    def test_one_host(self):
        for service, texts in ONE.items():
            for text in texts:
                for name in ("", "esx08", "esx08.rainbow.lab", text):
                    self.assertEqual(H.asked(text, name), ("esx08", service, "", True), (text, name))
        self.assertEqual(H.asked("esx08 의 vmk1 IP"), ("esx08", "", "vmk1", True))
        for text in ("관리 IP 알려줘", "IP", "이 IP"):
            self.assertEqual(bool(H.asked(text, "esx08")), text != "이 IP", text)
        for name in ("esx09", "bvx-testvm01"):
            self.assertIsNone(H.asked("esx08 관리 IP", name), name)

    def test_two_hosts(self):
        for text in ("esx08 esx09 관리 IP", "esx08, esx09 관리 IP 알려줘", "esx08이랑 esx09 관리 IP", "esx08과 esx09 호스트 관리 IP 있어?"):
            self.assertEqual(H.asked(text), ("esx08,esx09", "management", "", True), text)
        for text in ("esx08 esx09 관리 IP 비교", "esx08 bvx-testvm01 관리 IP", "esx08 말고 esx09 관리 IP"):
            self.assertIsNone(H.asked(text), text)
        self.assertFalse(H.asked("esx09-holodeck-911b IP").sure)

    def test_every_host_and_the_others(self):
        for text in EVERY:
            self.assertEqual(H.asked(text).who, "", text)
        for text in NOT:
            self.assertIsNone(H.asked(text), text)
        self.assertIsNone(H.asked("관리 IP 알려줘", "bvx-testvm01"))


class TestTheAnswer(unittest.TestCase):
    def test_one_address(self):
        for text, want in (("esx08 관리 IP 알려줘", "esx08.rainbow.lab 의 관리 IP 192.168.110.10/24 (vmk0, Management)"), ("esx08 vMotion IP", "esx08.rainbow.lab 의 vMotion IP 192.168.120.10/24 (vmk1, vMotion)"),
                           ("esx08 vSAN IP", "esx08.rainbow.lab 의 vSAN IP 192.168.130.10/24 (vmk2, vSAN)"), ("esx08 의 vmk1 IP", "esx08.rainbow.lab 의 vmk1 IP 192.168.120.10/24 (vmk1, vMotion)"),
                           ("esx08 IP", "esx08.rainbow.lab 의 IP — 192.168.110.10/24 (vmk0, Management), 192.168.120.10/24 (vmk1, vMotion), 192.168.130.10/24 (vmk2, vSAN), 192.168.140.10/24 (vmk10, NSX TEP)")):
            self.assertEqual(slim_result(ask(text))["headline"], want)
        self.assertEqual(ask("관리 IP 알려줘", "esx08")["headline"], ask("esx08 관리 IP 알려줘")["headline"])

    def test_a_vm_named_like_a_host(self):
        with mock.patch.dict(demo_dryrun.VMS[4], {"name": "esx09-holodeck-911b"}), mock.patch.dict(demo_dryrun.VMS[7], {"name": "261018-esx10-vcf911b-esx-02a"}):
            for vm in ("esx09-holodeck-911b", "261018-esx10-vcf911b-esx-02a"):
                for text in (f"{vm} IP", f"{vm} 관리 IP 알려줘"):
                    self.assertTrue(ask(text)["headline"].startswith(f"{vm} 은(는) 호스트가 아니라 VM 입니다. {vm} IP: "), text)
                for text in (f"{vm} 유지보수 모드야?", f"{vm} 호스트 유지보수 모드 상태"):
                    self.assertTrue(ask(text)["headline"].startswith(f"{vm} 은(는) 호스트가 아니라 VM 입니다. 유지보수 모드는 호스트의 상태라 VM 에는 없습니다. {vm}: 켜짐"), text)
                for way in WAYS:
                    self.assertEqual(talk("bvx-testvm02 VM 정보", f"{vm} IP", "이 VM 상태", **way).get("resolved_name"), vm)
        self.assertIn("[260905] esx09a-esx-08a IP: 10.0.0.5", ask("esx09a-esx-08a IP")["headline"])      # written without its folder tag
        for text in ("esx99 IP", "esx99 유지보수 모드야?"):
            self.assertEqual(ask(text)["headline"], "'esx99' 라는 이름의 호스트는 찾지 못했습니다.")

    def test_two_hosts_and_one_that_is_not_there(self):
        self.assertEqual(ask("esx08 esx09 관리 IP")["headline"], "esx08.rainbow.lab 의 관리 IP 192.168.110.10/24 (vmk0, Management)\nesx09.rainbow.lab 의 관리 IP 192.168.110.11/24 (vmk0, Management)")
        self.assertIn("'esx99' 라는 이름의 호스트는 찾지 못했습니다.", ask("esx08, esx99 관리 IP")["headline"])

    def test_which_address_of_the_host_just_answered(self):
        for way in WAYS:
            for before in (("esx08 호스트 정보",), ("esx08 유지보수 모드야?",), ("esx08 관리 IP", "vSAN IP 는?")):
                out = talk("esx10 호스트 정보", *before, "vMotion IP 는?", **way)
                self.assertIn("esx08.rainbow.lab 의 vMotion IP 192.168.120.10/24", str(out), (way, before))
                self.assertIn("직전에 다룬 esx08", out["assumed"])
        for before in ("bvx-testvm01 VM 정보", "호스트 목록 보여줘", "데이터스토어 목록"):
            self.assertNotIn("의 관리 IP", str(talk("esx08 호스트 정보", before, "관리 IP 는?", **WAYS[0]).get("headline")), before)

    def test_an_address_that_is_not_there(self):
        self.assertIn("esx09.rainbow.lab 에서 NSX TEP vmk 를 찾지 못했습니다. 이 호스트의 vmk 3개를 확인했습니다: vmk0(Management)", ask("esx09 TEP IP")["headline"])
        self.assertIn("esx08.rainbow.lab 에 vmk5 이(가) 없습니다.", ask("esx08 vmk5 IP")["headline"])
        self.assertEqual(ask("esx99 관리 IP")["headline"], "'esx99' 라는 이름의 호스트는 찾지 못했습니다.")

    def test_what_was_not_read(self):
        svc = demo_dryrun.build(2800)
        rows = [r for r in asyncio.run(svc.vim.collect_vmkernel()) if not r["host"].startswith("esx08")]
        with mock.patch.object(svc.vim, "collect_vmkernel", mock.AsyncMock(return_value=rows)):
            self.assertEqual(ask("esx08 관리 IP", svc=svc)["headline"], "esx08 의 vmk 주소를 읽지 못했습니다.")      # a host, whose vmks were not given
        with mock.patch.object(svc.vim, "collect_vmkernel", mock.AsyncMock(side_effect=OSError("down"))):
            self.assertEqual(ask("esx08 관리 IP", svc=svc)["headline"], "esx08 의 vmk 주소를 읽지 못했습니다.")

    def test_a_name_that_is_no_host(self):
        # A cluster in front of the hosts, a VM, and a VM named like a host.
        for text in ("rainbow-cluster 호스트 관리 IP", "bvx-testvm01 호스트 IP"):
            self.assertNotEqual((ask(text).get("used") or {}).get("query"), "host_ip", text)
        with mock.patch.dict(demo_dryrun.VMS[4], {"name": "esx77"}):
            self.assertNotEqual((ask("esx77 IP").get("used") or {}).get("query"), "host_ip")
        with mock.patch.dict(demo_dryrun.HOSTS[0], {"name": "ks-host-07"}):
            self.assertEqual(ask("ks-host-07 호스트 관리 IP")["headline"], "ks-host-07 의 관리 IP 192.168.110.10/24 (vmk0, Management)")

    def test_every_host_is_the_vmk_table(self):
        out = ask("호스트 관리 IP 목록")
        self.assertEqual(out["used"]["query"], "host_vmk")
        table = out["data"]["table"]
        for i in range(4):
            self.assertIn(f"192.168.110.{10 + i}", table)
        self.assertNotIn("192.168.120.", table)
        table = ask("호스트 vMotion IP 목록")["data"]["table"]
        self.assertIn("192.168.120.10", table)
        self.assertNotIn("192.168.110.", table)
        self.assertIn("192.168.120.", ask("호스트 IP 목록")["data"]["table"])

    def test_servers_are_the_guests_table_as_before(self):
        for text in ("서버 IP 목록 보여줘", "서버 IP 알려줘"):
            self.assertEqual(ask(text)["used"]["query"], "vm_guest", text)

    def test_what_comes_after(self):
        for way in WAYS:
            self.assertEqual(talk("bvx-testvm02 VM 정보", "esx08 관리 IP 알려줘", "이 VM 상태", **way).get("resolved_name"), "bvx-testvm02", way)
            self.assertEqual(talk("esx10 호스트 정보", "esx08 관리 IP 알려줘", "이 호스트 정보", **way).get("resolved_name"), "esx08.rainbow.lab", way)
        svc = demo_dryrun.build(2800)
        ask("VM 목록 보여줘", svc=svc)
        ask("esx08 관리 IP 알려줘", svc=svc)
        self.assertIn(H.NO_MORE, str(ask("나머지 보여줘", svc=svc)))


if __name__ == "__main__":
    unittest.main()
