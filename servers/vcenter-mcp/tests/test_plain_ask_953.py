"""#953 K-59 ③, C-13, K-76: "esx08 상태 괜찮아?", "AD 10.0.0.2 VM 상태", "호스트 목록 말고 데이터스토어 목록".

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_plain_ask_953
"""
import asyncio
import time
import unittest
from unittest import mock

import demo_dryrun
from test_vm_by_ip import Addresses, names
from vcenter_mcp import plainask as P
from vcenter_mcp.tools import korean_headline, wire_len


def ask(text, name="", cap=2800):
    return asyncio.run(demo_dryrun.build(cap).query(request=text, name=name, limit=20))


def answer(out):
    return out.get("ok"), out.get("error"), out.get("resolved_name"), out.get("data"), (out.get("used") or {}).get("op_id"), (out.get("used") or {}).get("query")


class TestIsItFine(unittest.TestCase):
    AS_STATE = (("esx08 상태 괜찮아?", "esx08"), ("esx08 괜찮아?", "esx08"), ("esx08 상태 괜찮나요?", "esx08"), ("esx08은 괜찮은지 확인해줘", "esx08"), ("esx08 정상이야?", "esx08"),
                ("esx08 문제없어?", "esx08"), ("esx08 상태 문제 없나요?", "esx08"), ("bvx-mcp 상태 괜찮아?", "bvx-mcp"), ("vcf-db-01 괜찮아?", "vcf-db-01"),
                ("호스트 상태 괜찮아?", "호스트"), ("데이터스토어 상태 괜찮나요?", "데이터스토어"), ("클러스터 상태 정상이야?", "클러스터"), ("VM 상태 괜찮아?", "VM"), ("ESXi 호스트 괜찮아?", "호스트"))
    AS_BEFORE = ("esx08 문제 있어?", "esx08 상태 괜찮았어?", "esx08 상태 괜찮지 않아?", "esx08 정상 아니야?", "esx08 vmnic 괜찮은가요?", "esx08 메모리 괜찮아?", "esx08 재부팅해도 괜찮아?",
                 "esx08 랑 esx09 상태 괜찮아?", "esx08 말고 esx09 괜찮아?", "esx08 어제 괜찮아?", "vCenter 상태 괜찮아?", "NSX-T 괜찮아?", "vmnic0 괜찮아?", "ESXi-8.0U3 괜찮아?", "esxi8 괜찮아?",
                 "KB-123456 괜찮아?", "vSphere-8 괜찮아?", "링크랑 경로 상태 괜찮아?", "상태 괜찮아?", "인프라 상태 괜찮아?", "네트워크 상태 괜찮아?", "이 호스트 상태 괜찮아?", "모든 호스트 괜찮아?",
                 "esx08 상태", "esx08 상태 어때?")

    def test_the_sentence(self):
        for text, what in self.AS_STATE:
            self.assertEqual(P.fine_as_state(text), f"{what} 상태 보여줘", text)
        for text in self.AS_BEFORE:
            self.assertEqual(P.fine_as_state(text), "", text)
        self.assertEqual(P.fine_as_state("esx08 괜찮아?", "ESX08"), "esx08 상태 보여줘")
        self.assertEqual(P.fine_as_state("esx08 괜찮아?", "esx09"), "")                   # another object than the one said
        self.assertEqual(P.fine_as_state("호스트 상태 괜찮아?", "esx08"), "")

    def test_the_answer(self):
        for text, name, plain in (("esx08 상태 괜찮아?", "", "esx08 상태 보여줘"), ("esx08 괜찮아?", "esx08", "esx08 상태 보여줘"), ("esx08 괜찮아?", "esx08 괜찮아?", "esx08 상태 보여줘"),
                                  ("호스트 상태 괜찮아?", "", "호스트 상태 보여줘"), ("데이터스토어 상태 괜찮나요?", "", "데이터스토어 상태 보여줘"), ("클러스터 상태 괜찮아?", "", "클러스터 상태 보여줘")):
            out = ask(text, name)
            self.assertTrue(out.get("ok"), text)
            self.assertEqual(answer(out), answer(ask(plain)), text)


    def test_a_name_of_another_kind_is_not_said_to_be_missing(self):
        # QA P2-1: a datastore, a port group, a switch, NSX's objects -- and a name of nothing -- go on as they were said.
        async def chat(*asked):
            svc = demo_dryrun.build(2800)
            for text, name in asked:
                out = await svc.query(request=text, name=name, limit=20)
            return out
        stores, nets = ({o["name"] for o in kind} for kind in (demo_dryrun.STORES, demo_dryrun.NETS))
        self.assertTrue("rainbow-sr02-ds-02" in stores and "pg-vlan-101" in nets and any(d["name"] == "ks-mgmt-vds01" for d in demo_dryrun.DVS))
        for text, name in (("rainbow-sr02-ds-02 괜찮아?", ""), ("rainbow-sr02-ds-02 괜찮아?", "rainbow-sr02-ds-02"), ("pg-vlan-101 괜찮아?", ""), ("VDS-ESX09-PG 문제 없어?", ""),
                           ("ks-mgmt-vds01 상태 괜찮아?", ""), ("edge-01 상태 괜찮아?", ""), ("t0-mgmt 괜찮아?", ""), ("esx99 괜찮아?", "")):
            for before in ((), (("VM 목록 보여줘", ""),)):
                for after in ((), (("나머지 보여줘", ""),), (("이 VM 상태", ""),)):
                    now = asyncio.run(chat(*before, (text, name), *after))
                    with mock.patch.object(P, "fine_as_state", return_value=""):
                        self.assertEqual(now, asyncio.run(chat(*before, (text, name), *after)), (before, text, after))
                    self.assertNotEqual(now.get("error"), "not_found", text)
        for text, name in (("esx08 괜찮아?", "esx08"), ("bvx-testvm01 정상이야?", "bvx-testvm01"), ("mgmt-cluster 괜찮아?", "mgmt-cluster")):
            self.assertEqual(ask(text).get("resolved_name"), name)


class TestAListInsteadOfAnother(unittest.TestCase):
    def test_the_sentence(self):
        for text, plain in (("호스트 목록 말고 데이터스토어 목록", "데이터스토어"), ("VM 목록 말고 호스트 목록 보여줘", "호스트"), ("VM 목록 빼고 데이터스토어 목록", "데이터스토어"), ("VM 목록 대신 호스트 목록 알려줘", "호스트"),
                            ("클러스터 목록 말고 VM 목록", "VM"), ("호스트 리스트 말고 가상 머신 리스트", "VM")):
            self.assertEqual(P.list_instead(text), f"{plain} 목록 보여줘", text)
        # What #922 failed on, and what narrows, adds or goes on.
        for text in ("VM 목록 말고 VM 목록", "호스트 목록 말고도 데이터스토어 목록", "호스트 목록 말고 데이터스토어", "호스트 말고 데이터스토어 목록", "꺼진 VM 목록 말고 호스트 목록", "호스트 목록 말고 알람 목록",
                     "호스트 목록 말고 데이터스토어 목록이랑 VM 목록", "호스트 목록은 필요 없어, 데이터스토어 목록", "호스트 목록 말고 esx08 VM 목록", "호스트 목록 말고 데이터스토어 목록 용량순",
                     "호스트 목록 말고 총 몇 대야?", "호스트 목록 말고 최근 이벤트", "데이터스토어 목록 호스트 목록 말고", "VM 목록 보여줘 템플릿 제외"):
            self.assertEqual(P.list_instead(text), "", text)

    def test_the_answer(self):
        for text, plain in (("호스트 목록 말고 데이터스토어 목록", "데이터스토어 목록 보여줘"), ("VM 목록 말고 호스트 목록 보여줘", "호스트 목록 보여줘")):
            self.assertEqual(answer(ask(text)), answer(ask(plain)), text)


class TestAnAddressInTheSentence(unittest.TestCase):
    def test_the_vm_with_it(self):
        with Addresses() as a:
            address = a.ips[0]
            for text, name in ((f"{address} VM 상태", ""), (f"AD {address} VM 상태", ""), (f"VIP {address} VM 정보", ""), (f"AD {address} VM 상태", address)):
                out = ask(text, name)
                self.assertEqual(names(out), a.names[:1], text)
                head = str(out.get("headline") or korean_headline(out))
                self.assertEqual("조건으로 쓰지 않고 주소로만" in head, not text[0].isdigit(), head)

    def test_none_with_it(self):
        for text, role in (("10.9.9.9 VM 정보", ""), ("10.0.0.10 VM 상태", ""), ("AD 10.0.0.2 VM 상태", "AD"), ("VIP 10.0.0.40 VM 상태", "VIP")):
            out = ask(text)
            self.assertEqual(out["data"], [])
            self.assertIn("VM 을 찾지 못했습니다(VM 188대 확인", out["headline"])
            self.assertEqual(f"'{role}' 은(는) 조건으로 쓰지 않고" in out["headline"], bool(role))

    def test_another_machine_s_address_goes_as_before(self):
        for text in ("호스트 10.0.0.21 VM 상태", "vCenter 10.0.0.10 VM 상태", "10.9.9.9 VM 스냅샷", "10.9.9.9 말고 VM 상태", "꺼진 10.9.9.9 VM 상태",
                     "로드밸런서 VIP 10.0.0.40 뒤 VM 상태", "999.9.9.9 VM 상태"):
            self.assertNotIn("찾지 못했습니다", str(ask(text).get("headline")), text)
        # The VMs on an address: the host's, and no list of every VM where no host has it (12-24, test_vm_addr_1224).
        for text in ("10.0.0.21 의 VM 상태", "10.0.0.21 에 있는 VM"):
            self.assertTrue(ask(text)["headline"].startswith("이 주소(10.0.0.21)의 호스트를 찾지 못했습니다."), text)

    def test_the_first_line_is_inside_the_cap(self):
        for cap in range(1000, 2900, 300):
            self.assertLessEqual(wire_len(ask("AD 10.0.0.0/24 VM 상태", cap=cap)), cap, cap)
            self.assertLessEqual(wire_len(ask("AD 10.0.0.5 VM 상태", cap=cap)), cap, cap)

    def test_a_long_name_is_read_at_once(self):
        # Each "_1" doubled the time (QA on #1198): 24 of them took two seconds, and the whole gateway waited.
        for name in ("esxi" + "1_" * 200 + "a", "esxi" + "u1" * 200 + "-a"):
            start = time.monotonic()
            P.fine_as_state(f"{name} 괜찮아?")
            self.assertLess(time.monotonic() - start, 1.0)


if __name__ == "__main__":
    unittest.main()
