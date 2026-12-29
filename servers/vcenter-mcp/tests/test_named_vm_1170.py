"""#1170 Q-1: "bvx-mcp VM 상태 알려줘" with no `name` listed fifteen of 134 VMs, the asked one not among them (159, 12-22).

The word VM kept the name from being lifted. The names are the inventory's own (vmnamed.py), so a name that is there is
that VM, a word shaped like a name that is not there is "없습니다" with how far it looked, and any other word keeps the
answer the sentence had. Also here: the Tier-0 uplink and Edge drop questions this tool hands to nsx_query (Q-2, Q-3).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_named_vm_1170
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp import vmnamed                           # noqa: E402
from vcenter_mcp.roadmap import unsupported_topic         # noqa: E402
from vcenter_mcp.tools import slim_result, wire_len       # noqa: E402

VM = "bvx-testvm01"


def ask(question, name="", cap=2800, svc=None):
    return asyncio.run((svc or demo_dryrun.build(cap)).query(request=question, name=name, limit=15))


def main_answer(question):
    """What the sentence is answered with the named-VM step taken out: main's answer, whole."""
    with mock.patch.object(vmnamed, "may_name_one", return_value=False):
        return ask(question)


class TestTheNameTheInventoryHas(unittest.TestCase):
    def test_the_159_sentence_and_its_forms(self):
        for q in (f"{VM} VM 상태 알려줘", f"{VM} VM 상태", f"{VM}는 VM 상태가 어때?", f"{VM}의 VM 상태 보여줘", f"VM {VM} 상태 알려줘",
                  f"{VM} 가상 머신 상태 알려줘", f"{VM.upper()} VM 상태 알려줘", f"{VM}.lab.local VM 상태 알려줘", f"{VM} VM 켜져 있어?",
                  f"{VM} VM IP 알려줘", f"show {VM} VM status", f"status of VM {VM}"):
            out = ask(q)
            self.assertEqual(out.get("resolved_name"), VM, q)
            self.assertIn(VM, out["headline"], q)

    def test_a_name_in_another_case_in_the_argument(self):
        self.assertEqual(ask("상태 알려줘", name=VM.upper()).get("resolved_name"), VM)

    def test_two_names_one_table(self):
        out = ask(f"{VM} 과 bvx-testvm02 VM 상태 알려줘")
        self.assertIn("VM 2대의 상태", out["headline"])
        self.assertIn(VM, str(out["data"]))
        self.assertIn("bvx-testvm02", str(out["data"]))
        self.assertNotIn("ks-llmtest3win", str(out["data"]))

    def test_the_one_that_is_missing_is_said_beside_the_ones_that_are_there(self):
        out = ask(f"{VM}, bvx-testvm02, bvx-nothere99 VM 상태 알려줘")
        self.assertIn("VM 2대의 상태", out["headline"])
        self.assertIn("'bvx-nothere99' 이라는 이름의 VM 이 이 vCenter 에 없습니다", out["headline"])

    def test_several_names_and_something_their_table_does_not_show(self):
        for what in ("IP 알려줘", "네트워크 정보", "tools 상태", "데이터스토어 정보", "디스크 용량", "os 정보"):
            q = f"{VM}, bvx-testvm02 VM {what}"
            self.assertEqual(ask(q), main_answer(q), q)
        self.assertIn("VM 2대의 상태", ask(f"{VM}, bvx-testvm02 VM 전원 상태")["headline"])

    def test_which_of_them_are_off_is_no_question_about_one(self):
        names = [VM, "web"]
        self.assertFalse(vmnamed.read(names, "꺼진 web VM 있어?").known)
        self.assertFalse(vmnamed.read(names, "켜진 web VM 상태").known)
        self.assertEqual(vmnamed.read(names, "web VM 꺼져 있어?"), (["web"], [], True, False))
        q = f"꺼진 {VM} VM 있어?"
        self.assertEqual(ask(q), main_answer(q))
        for q in ("켜진 VM 상태", "꺼진 VM 상태 보여줘", q):
            self.assertFalse(vmnamed.may_name_one(q), q)         # and no inventory read for it

    def test_an_order_is_not_answered_with_the_state_alone(self):
        for q in (f"power off {VM} vm", f"Power on vm {VM}", f"{VM} VM 전원 꺼줘", f"{VM} VM 재부팅해줘"):
            self.assertEqual(ask(q), main_answer(q), q)
        self.assertEqual(ask(f"{VM} vm power status").get("resolved_name"), VM)

    def test_the_answer_keeps_the_cap(self):
        for cap in (1000, 1500, 2800):
            for q in (f"{VM} VM 상태 알려줘", f"{VM} 과 bvx-testvm02 VM 상태 알려줘", "bvx-nothere99 VM 상태 알려줘"):
                self.assertLessEqual(wire_len(slim_result(ask(q, cap=cap))), cap, (cap, q))


class TestTheNameNoVmHas(unittest.TestCase):
    def test_it_is_said_with_how_far_it_looked(self):
        for q in ("bvx-nothere99 VM 상태 알려줘", "bvx-nothere99는 VM 상태가 어때?"):
            out = ask(q)
            self.assertEqual(out.get("error"), "not_found", q)
            self.assertIn("이 vCenter 에 없습니다(VM 188대의 이름만 확인 — 폴더·vApp·태그·데이터센터·분산 스위치 이름은 확인하지 않음)", out["suggested_reply"], q)
            self.assertIn("다른 vCenter 의 VM 이면", out["suggested_reply"], q)
            self.assertEqual(out["next"], ["이름에 bvx 들어간 VM 목록 보여줘"], q)
        self.assertIn("bvx-testvm00", str(ask("이름에 bvx 들어간 VM 목록 보여줘")["data"]))

    def test_only_a_name_that_starts_as_a_vm_here_and_has_a_digit_is_said_missing(self):
        # QA round 1: each of these was "없습니다", some over the filter main applies (turned-off, prod-pool).
        for q in ("prod-pool", "turned-off", "powered_off", "powered-off", "DRS-off", "nsx-edge", "postgres16", "folder-prod",
                  "vm-1001", "web-tier", "app25", "bvx-nothere", "bvx-testvm", "tag-prod1", "legacy-app01", "RTX6000", "tier1"):
            self.assertEqual(ask(f"{q} VM 상태"), main_answer(f"{q} VM 상태"), q)

    def test_a_filter_the_sentence_already_picks_comes_first(self):
        for q in ("bvx-nothere99 VM IP 알려줘", "꺼진 bvx-nothere99 VM 상태", "bvx-nothere99 VM 켜져 있어?"):
            self.assertEqual(ask(q), main_answer(q), q)

    def test_a_host_by_its_short_name_is_not_a_missing_vm(self):
        for q, says_missing in (("bvx-esx11 VM 상태", False), ("bvx-esx11.rainbow.lab VM 상태", False), ("bvx-esx1 VM 상태", True)):
            svc = demo_dryrun.build(2800)
            real = svc.vim.collect_map

            async def with_host(kind, props):
                table = dict(await real(kind, props))
                if kind == svc.vim_type("HostSystem"):
                    table["host-kr"] = {"name": "bvx-esx11.rainbow.lab"}
                return table
            with mock.patch.object(svc.vim, "collect_map", new=with_host):
                self.assertEqual(ask(q, svc=svc).get("error") == "not_found", says_missing, q)

    def test_several_missing_names_read_each_list_once(self):
        svc = demo_dryrun.build(2800)
        with mock.patch.object(svc.vim, "collect_map", wraps=svc.vim.collect_map) as reads:
            out = ask("bvx-nothere97, bvx-nothere98, bvx-nothere99 VM 상태", svc=svc)
        self.assertEqual(out.get("error"), "not_found")
        self.assertEqual(reads.call_count, 6)                    # the VMs, and the five other kinds

    def test_a_kind_that_could_not_be_read_claims_nothing(self):
        svc = demo_dryrun.build(2800)
        real = svc.vim.collect_map

        async def no_pools(kind, props):
            if kind == svc.vim_type("ResourcePool"):
                raise RuntimeError("NoPermission")
            return await real(kind, props)
        with mock.patch.object(svc.vim, "collect_map", new=no_pools):
            q = "bvx-nothere99 VM 상태 알려줘"
            self.assertEqual(ask(q, svc=svc), main_answer(q))

    def test_a_part_of_a_name_and_a_longer_name_are_not_that_vm(self):
        for q in ("bvx-testvm0 VM 상태 알려줘", "bvx-testvm010 VM 상태 알려줘"):
            self.assertEqual(ask(q).get("error"), "not_found", q)
        self.assertEqual(ask("bvx-testvm0 VM 상태 알려줘")["next"], ["이름에 bvx-testvm0 들어간 VM 목록 보여줘"])

    def test_an_inventory_that_cannot_be_read_claims_nothing(self):
        def unread(question):
            svc = demo_dryrun.build(2800)
            with mock.patch.object(type(svc), "_vm_names", new=mock.AsyncMock(return_value=None)):
                return ask(question, svc=svc)
        # The whole answer is main's: "그 객체가 없습니다" of the REST filter was a claim too.
        for q in ("bvx-nothere99 VM 상태 알려줘", "BVX-TESTVM01 VM 상태", "bvx-testvm01.lab.local VM 상태", "postgres16 VM 상태",
                  f"{VM}, bvx-testvm02 VM 상태"):
            self.assertEqual(unread(q), main_answer(q), q)
        self.assertEqual(unread(f"{VM} VM 상태 알려줘").get("resolved_name"), VM)


class TestWhatIsNoNameKeepsItsAnswer(unittest.TestCase):
    def test_words_that_are_no_machine_are_never_said_missing(self):
        for q in ("web VM 상태", "운영 VM 상태 알려줘", "켜진 VM 상태 보여줘", "windows VM 상태", "RHEL9 VM 상태", "IPv6 VM 상태",
                  "RAID5 VM 상태", "non-prod VM 상태", "2026-12-21 VM 상태", "8vCPU VM 상태", "v9.1-test VM 상태", "bvx-nothere99 VM 만들어줘", "VM 상태 알려줘", "전체 VM 상태", "10.0.0.5 VM 상태"):
            out = ask(q)
            self.assertNotEqual((out.get("used") or {}).get("query"), "vm_names", q)
            self.assertNotIn("이름만 확인", str(out), q)

    def test_the_name_of_a_host_a_cluster_or_a_datastore(self):
        for q in ("esx08 VM 상태", "esx08.rainbow.lab VM 상태", "rainbow-cluster VM 상태", "rainbow-sr01-ds-01 VM 상태",
                  "pg-vlan-101 VM 상태"):
            self.assertNotIn("이름만 확인", str(ask(q)), q)

    def test_another_word_beside_the_name_keeps_mains_route(self):
        for q in (f"{VM} 말고 다른 VM 상태", f"{VM} 보다 메모리 큰 VM", f"{VM} VM 상태 확인 방법", f"어제 {VM} VM 상태",
                  f"최근 7일 {VM} VM 상태", f"만약 {VM} VM 이 꺼지면?", f"{VM} VM 다운됐어", f"{VM} VM 상태랑 esx08 상태"):
            self.assertNotEqual(ask(q).get("resolved_name"), VM, q)


class TestReadingTheSentence(unittest.TestCase):
    NAMES = ["vm-01", "vm-010", "web", "web-01", "[260905] esx09a", "운영서버", "db.corp.lab", "App-1", "app-1"]

    def test_whole_names_only_and_the_longest(self):
        for q, found in (("vm-01 VM 상태", ["vm-01"]), ("vm-010 VM 상태", ["vm-010"]), ("web VM 상태", ["web"]),
                         ("web-01 VM 상태", ["web-01"]), ("web-01, vm-01 VM 상태", ["web-01", "vm-01"]),
                         ("운영서버는 VM 상태가 어때", ["운영서버"]), ("esx09a VM 상태", ["[260905] esx09a"]),
                         ("[260905] esx09a VM 상태", ["[260905] esx09a"]), ("db VM 상태", ["db.corp.lab"]),
                         ("App-1 VM 상태", ["App-1"]), ("app-1 VM 상태", ["app-1"])):
            got = vmnamed.read(self.NAMES, q)
            self.assertEqual((got.found, got.absent, got.known), (found, [], True), q)

    def test_a_managed_object_id_is_no_missing_name(self):
        self.assertEqual(vmnamed.read(["vm-01"], "vm-1001 VM 상태"), ([], [], False, False))
        self.assertEqual(vmnamed.read(["vm1-01"], "vm1-1001 VM 상태").absent, ["vm1-1001"])

    def test_a_korean_name_inside_a_longer_word(self):
        self.assertEqual(vmnamed.read(["운영"], "운영체제별 VM 상태").found, [])

    def test_two_that_differ_only_in_case_are_not_chosen_between(self):
        self.assertEqual(vmnamed.resolve(self.NAMES, "APP-1"), "")
        self.assertEqual(vmnamed.resolve(self.NAMES, "app-1"), "app-1")
        # Neither chosen nor said to be missing (Codex on #1176): the sentence goes on as it did.
        for q in ("APP-1 VM 상태", "APP-1는 VM 상태가 어때?", "APP-1.corp.lab VM 상태"):
            self.assertEqual(vmnamed.read(self.NAMES, q)[:3], ([], [], False), q)
        self.assertEqual(vmnamed.read(self.NAMES, "app-1, App-1 VM 상태").found, ["app-1", "App-1"])

    def test_a_service_with_two_such_names_answers_as_it_did(self):
        def asked(question, base=False):
            svc = demo_dryrun.build(2800)
            names = [VM, "bvx-testvm02", "Bvx-App-1", "bvx-app-1"]
            with mock.patch.object(type(svc), "_vm_names", new=mock.AsyncMock(return_value=names)):
                if base:
                    with mock.patch.object(vmnamed, "may_name_one", return_value=False):
                        return ask(question, svc=svc)
                return ask(question, svc=svc)
        q = "BVX-APP-1 VM 상태"
        self.assertEqual(asked(q), asked(q, base=True))

    def test_only_a_sentence_with_the_vm_word_and_an_unknown_word_reads_the_inventory(self):
        self.assertTrue(vmnamed.may_name_one("vm-x1 VM 상태"))
        for q in ("VM 상태 알려줘", "vm-01 상태", "가나 다라 마바 사아 자차 카타 파하 VM 상태"):
            self.assertFalse(vmnamed.may_name_one(q), q)


class TestNsxQuestionsGoToNsx(unittest.TestCase):
    def test_the_tier0_uplinks_and_the_edge_drops(self):
        for q, name in (("T0 업링크 상태 보여줘", ""), ("T0 업링크 상태", "T0"), ("Tier-0 게이트웨이의 업링크 인터페이스 상태", ""),
                        ("t0-mgmt 업링크 상태", ""), ("엣지 노드 패킷 드롭 있어?", ""), ("edge node packet drops", "")):
            out = ask(q, name)
            self.assertEqual((out.get("error"), out.get("other_tool")), ("not_available_yet", "nsx_query"), q)

    def test_a_host_that_is_called_like_a_tier0_keeps_its_uplinks(self):
        svc = demo_dryrun.build(2800)
        real = svc.vim.collect_map

        async def with_host(kind, props):
            table = dict(await real(kind, props))
            if kind == svc.vim_type("HostSystem"):
                table["host-t0"] = {"name": "t0-esx01.rainbow.lab"}
            return table
        with mock.patch.object(svc.vim, "collect_map", new=with_host):
            for q, name in (("t0-esx01 업링크 상태", ""), ("t0-esx01.rainbow.lab 업링크 상태", ""), ("업링크 상태", "t0-esx01")):
                self.assertNotEqual(ask(q, name, svc=svc).get("other_tool"), "nsx_query", q)
            self.assertEqual(ask("t0-mgmt 업링크 상태", svc=svc).get("other_tool"), "nsx_query")

    def test_with_no_nsx_server_the_reply_says_so_and_what_is_left(self):
        self.assertIn('연결돼 있지 않아 읽지 못했습니다. ESXi 호스트의 물리 업링크는 "호스트 업링크 상태 보여줘"',
                      ask("T0 업링크 상태 보여줘")["fallback_reply"])
        self.assertTrue(ask("호스트 업링크 상태 보여줘").get("ok"))
        self.assertIn('"호스트 NIC 패킷 드롭 있어?"', ask("엣지 노드 패킷 드롭 있어?")["fallback_reply"])
        self.assertTrue(ask("호스트 NIC 패킷 드롭 있어?").get("ok"))

    def test_the_physical_uplinks_stay(self):
        for q, name in (("호스트 업링크 상태 보여줘", ""), ("업링크 상태 보여줘", ""), ("T0 업링크 vmnic 상태", ""),
                        ("T0 업링크 스위치 어디야", ""), ("T0 가 쓰는 호스트 vmnic 상태", ""), ("T0 업링크 상태", "esx10.rainbow.lab")):
            out = ask(q, name)
            self.assertTrue(out.get("ok"), q)
            self.assertNotIn("other_tool", out, q)
        for q in ("esxt0 업링크 상태", "T0 업링크 구성 방법", "엣지 노드 패킷 드롭 원인", "호스트 패킷 드롭 있어?", "edge 방화벽 드롭"):
            topic = unsupported_topic(q)
            self.assertTrue(topic is None or topic.key not in ("nsx_uplinks", "nsx_edge_drops"), q)


if __name__ == "__main__":
    unittest.main()
