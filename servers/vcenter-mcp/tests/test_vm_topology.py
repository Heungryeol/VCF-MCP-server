"""One VM's picture (2026-10-21): which sentences draw it, what each NIC line
says, NSX segments left for NSX, folding under the cap, text mode.

"ks-translate 와 연관된 개체와 topology 보여줘" had no answer that drew the VM:
the agent drew placeholder boxes ("Distributed Port Group", "Datastore").

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vm_topology
"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import lab_vm_topology as lab                             # noqa: E402
from vcenter_mcp.tools import slim_result, wire_len       # noqa: E402
from vcenter_mcp.topology import asks_vsphere_topology    # noqa: E402
from vcenter_mcp.vmtopology import DRAW_MARK, PROBE_MARK, asks_vm_topology  # noqa: E402

CHART = re.compile(r"```mermaid\n(?:---\ntitle: .*?\n---\n)?(flowchart LR\n.*?)\n```", re.S)


def ask(svc, question, **kw):
    return slim_result(asyncio.run(svc.query(request=question, limit=15, **kw)))


class TestWhichSentencesDrawAVm(unittest.TestCase):

    def test_picture_relationship_and_network_path_sentences(self):
        for q in ("ks-translate 토폴로지", "ks-translate 구성도", "ks-translate 와 연관된 개체와 topology 보여줘",
                  "sc-fill01 네트워크 경로", "sc-fill01 네트워크 토폴로지", "sc-fill01 은 어느 포트그룹, T1, T0 를 통해?",
                  "show the network path of sc-fill01", "sc-fill01 topology", "sc-fill01 관계 보여줘"):
            self.assertTrue(asks_vm_topology(q), q)

    def test_metrics_logs_documents_and_lists_are_not_it(self):
        for q in ("sc-fill01 CPU 추이 그래프 그려줘", "sc-fill01 로그 보여줘", "VM 목록 보여줘",
                  "토폴로지 구성 방법", "sc-fill01 스냅샷 관계", "t1-vks-data 와 연결된 세그먼트",
                  "sc-fill01 은 어느 포트그룹에 붙어 있어?"):
            self.assertFalse(asks_vm_topology(q), q)

    def test_a_named_vm_draws_its_own_topology_from_every_phrasing(self):
        svc = lab.build()
        for q in ("ks-translate 토폴로지", "ks-translate 와 연관된 개체와 topology 보여줘", "ks-translate 구성도"):
            out = ask(svc, q)
            self.assertEqual(out.get("vm_topology", {}).get("vm"), "ks-translate", q)
        out = ask(svc, "토폴로지 보여줘", name="ks-translate")
        self.assertEqual(out["vm_topology"]["vm"], "ks-translate")

    def test_hosts_clusters_and_the_inventory_keep_the_vsphere_chart(self):
        svc = lab.build()
        for q in ("esx08 구성도", "ks-mgmt-cl01 토폴로지", "esx08 VM 구성도"):
            out = ask(svc, q)
            self.assertNotIn("vm_topology", out, q)
            self.assertIn("vSphere 구성도", out.get("headline", ""), q)

    def test_a_name_that_is_no_vm_falls_through_unless_the_sentence_says_vm(self):
        svc = lab.build()
        out = ask(svc, "ks-vsan-ds01 관계 보여줘")
        self.assertNotIn("vm_topology", out)
        out = ask(svc, "nope-01 VM 토폴로지")
        self.assertEqual(out.get("redirect"), "other_tool")
        self.assertEqual(out.get("other_tool"), "ops_query")
        self.assertIn("VM 이 vSphere 인벤토리에 없습니다", out["fallback_reply"])

    def test_two_vms_with_one_name_are_not_guessed_between(self):
        out = ask(lab.build(), "sc-twin 토폴로지")
        self.assertNotIn("reply", out)
        self.assertIn("2대", out["headline"])


class TestWhatTheLinesSay(unittest.TestCase):

    def setUp(self):
        self.svc = lab.build()

    def test_a_vlan_port_group_names_switch_and_vlan_and_says_it_is_not_nsx(self):
        out = ask(self.svc, "ks-translate 토폴로지")
        reply = out["reply"]
        # dev-A 2026-11-04: the summary line that stood under the chart is the chart's title now.
        self.assertIn('title: "『 ks-translate (켜짐) 구성도 -- 호스트 esx08.rainbow.lab · 클러스터 ks-mgmt-cl01 · 데이터스토어 vsanDatastore 』"',
                      reply)
        self.assertNotIn("ks-translate (켜짐) — 호스트", reply)
        self.assertRegex(reply, r"\n```\n※ 참고: 왼쪽에서 오른쪽으로 클러스터, 호스트, VM 순이고")
        self.assertIn("NIC 1 → 포트그룹 vCenter-Management-Network (vDS ks-mgmt-cl01-vds01, VLAN 111) — NSX 아님",
                      reply)
        chart = CHART.search(reply).group(1)
        for line in ("c1(클러스터: ks-mgmt-cl01)", "h1[호스트: esx08.rainbow.lab]", "v1[VM: ks-translate · 켜짐]",
                     "p1[포트그룹: vCenter-Management-Network · vDS ks-mgmt-cl01-vds01 · VLAN 111]",
                     "d1[(데이터스토어: vsanDatastore)]", "c1-->h1", "h1-->v1", "v1-->n1", "n1-->p1", "v1-->d1"):
            self.assertIn(line, chart.split("\n"), line)
        self.assertEqual(out["vm_topology"]["nsx"], [])
        self.assertNotIn("Distributed Port Group", reply)

    def test_an_nsx_port_group_is_drawn_to_its_segment_and_the_rest_is_left_to_nsx(self):
        out = ask(self.svc, "sc-fill01 은 어느 포트그룹, T1, T0 를 통해?")
        reply = out["reply"]
        self.assertIn("NIC 1 → 포트그룹 seg-test (vDS ks-mgmt-cl01-vds02) → NSX 세그먼트 seg-test — "
                      "Tier-1·Tier-0 는 NSX 에서: \"seg-test 세그먼트의 T1 T0 경로\"", reply)
        self.assertIn("p1-->s1", reply)
        self.assertIn("s1[NSX 세그먼트: seg-test]", reply)
        # vCenter does not know the gateways: no Tier-1/Tier-0 drawn or named.
        self.assertNotIn("t1-vks-data", reply)
        self.assertNotIn("VLAN", CHART.search(reply).group(1).split("p1[")[1].split("]")[0])
        # Both ids, apart (A's review #2): the policy path and the logical switch id.
        self.assertEqual(out["vm_topology"]["nsx"], [{"nic": 1, "segment": "seg-test", "id": "/infra/segments/seg-test",
                                                      "ls": "uuid-seg-test",
                                                      "switch": "ks-mgmt-cl01-vds02", "kind": "dvpg"}])
        self.assertEqual(out["next"][0], "seg-test 세그먼트의 T1 T0 경로")

    def test_two_nics_one_vlan_one_nsx(self):
        out = ask(self.svc, "sc-two01 토폴로지")
        lines = [ln for ln in out["reply"].split("\n") if ln.startswith("NIC ")]
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].endswith("— NSX 아님"), lines[0])
        self.assertIn("NSX 세그먼트 seg-test", lines[1])
        self.assertEqual([s["nic"] for s in out["vm_topology"]["nsx"]], [2])

    def test_a_standard_switch_nic_and_a_disconnected_one(self):
        out = ask(self.svc, "sc-std01 토폴로지")
        self.assertIn("NIC 1 (연결 끊김) → 포트그룹 VM Network (표준 vSwitch vSwitch0, VLAN 없음) — NSX 아님", out["reply"])

    def test_an_nvds_opaque_network_is_an_nsx_segment(self):
        out = ask(self.svc, "sc-nvds01 구성도")
        self.assertIn("NIC 1 → NSX 네트워크 seg-nvds-web (N-VDS)", out["reply"])
        self.assertEqual(out["vm_topology"]["nsx"][0]["kind"], "opaque")
        self.assertEqual(out["vm_topology"]["nsx"][0]["ls"], "ls-uuid-77")

    def test_an_older_vcenter_without_nsx_properties_says_it_could_not_tell(self):
        svc = lab.build(nsx_props=False)
        out = ask(svc, "sc-fill01 토폴로지")
        self.assertIn("NSX 여부는 읽지 못했습니다", out["reply"])
        self.assertNotIn("NSX 아님", out["reply"])
        self.assertEqual(out["vm_topology"]["nsx"], [])

    def test_the_device_list_is_read_for_the_one_vm_only(self):
        ask(self.svc, "ks-translate 토폴로지")
        ones = [r for r in self.svc.vim.reads if r[0] == "one" and r[1] == "VirtualMachine"]
        self.assertEqual(ones, [("one", "VirtualMachine", "vm-101")])

    def test_labels_carry_no_mermaid_syntax(self):
        out = ask(self.svc, "sc-two01 토폴로지")
        for line in CHART.search(out["reply"]).group(1).split("\n")[1:]:
            node = re.match(r"^\w+(?:\[\(|\[\[|\(|\[)(.*?)(?:\)\]|\]\]|\)|\])$", line)
            if node:
                self.assertNotRegex(node.group(1), r"[()\"'<>\[\]{}|@`#;\\]", line)


class TestTheCap(unittest.TestCase):

    def test_every_profile_cap_holds_and_the_gateway_has_room_at_2800(self):
        for cap in (1000, 1500, 2400, 2800):
            svc = lab.build(cap=cap)
            for q in ("ks-translate 토폴로지", "sc-two01 토폴로지", "sc-wide01 토폴로지"):
                out = ask(svc, q)
                self.assertIn("reply", out, (cap, q))
                self.assertLessEqual(wire_len(out), cap, (cap, q))
        out = ask(lab.build(cap=2800), "sc-two01 토폴로지")
        self.assertLessEqual(wire_len(out) + 150 + 220, 2800)

    def test_many_nics_and_datastores_fold_and_say_so(self):
        out = ask(lab.build(cap=1500), "sc-wide01 토폴로지")
        self.assertIn("접었습니다", out["reply"])
        self.assertRegex(out["reply"], r"NIC ×\d")
        self.assertIn("sc-wide01 정보 전부 알려줘", out["reply"])

    def test_a_tight_cap_keeps_the_nic_lines_and_drops_the_chart_first(self):
        out = ask(lab.build(cap=1000), "sc-two01 토폴로지")
        self.assertNotIn("```", out["reply"])
        self.assertEqual(len([ln for ln in out["reply"].split("\n") if ln.startswith("NIC ")]), 2)
        self.assertIn("그림은 응답 상한을 넘어 줄로만 답합니다", out["reply"])
        self.assertEqual(out["vm_topology"]["chart"], "")


class TestThisVmAfterItsPicture(unittest.TestCase):
    """"이 VM" under one VM's picture is the VM drawn (#953 C-09): it was the VM asked about before it, or a question back."""

    def setUp(self):
        self.svc = lab.build()
        self.svc.turns.mode = "global"

    def seen(self):
        held = self.svc.turns.recall()
        return held.name if held else ""

    def test_the_picture_moves_the_object_and_nothing_else(self):
        self.svc.turns.remember("another-vm", "/api/vcenter/vm", "vm-1")
        page = {"op_id": "get_api_vcenter_vm", "shown": 15}
        self.svc.turns.remember_rest_page(page)
        self.assertEqual(ask(self.svc, "ks-translate 토폴로지")["vm_topology"]["vm"], "ks-translate")
        held = self.svc.turns.recall()
        self.assertEqual((held.name, held.collection, held.identifier), ("ks-translate", "/api/vcenter/vm", ""))
        self.assertEqual(self.svc.turns.recall_rest_page(), page)

    def test_the_first_answer_of_a_conversation_and_the_gateways_drawing(self):
        ask(self.svc, "ks-translate 토폴로지")
        self.assertEqual(self.seen(), "ks-translate")
        svc = self.svc = lab.build()
        svc.turns.mode = "global"
        ask(svc, "ks-translate 관계 " + PROBE_MARK)                      # a check: nobody saw an answer
        self.assertEqual(self.seen(), "")
        self.assertIn("vm_topology", ask(svc, "ks-translate 관계 " + DRAW_MARK))
        self.assertEqual(self.seen(), "ks-translate")

    def test_no_picture_moves_nothing(self):
        self.svc.turns.remember("another-vm", "/api/vcenter/vm")
        self.assertNotIn("vm_topology", ask(self.svc, "no-such-vm01 VM 토폴로지"))
        self.assertEqual(self.seen(), "another-vm")

    def test_with_the_memory_off_nothing_is_kept(self):
        self.svc.turns.mode = "off"
        ask(self.svc, "ks-translate 토폴로지")
        self.svc.turns.mode = "global"
        self.assertEqual(self.seen(), "")


class TestQaOn43(unittest.TestCase):
    """Independent QA on 19bf770, vCenter's findings."""

    def test_med4_a_tight_cap_still_writes_nic_lines_and_says_how_many(self):
        out = ask(lab.build(cap=1000), "sc-wide01 토폴로지")
        lines = [ln for ln in out["reply"].split("\n") if ln.startswith("NIC ")]
        self.assertGreater(len(lines), 0, out["reply"])
        self.assertIn(f"NIC 8개 중 {len(lines)}개만 적었습니다", out["reply"])
        self.assertLessEqual(wire_len(out), 1000)

    def test_med5_names_holding_stop_words_are_still_pictures(self):
        for q in ("ks-gpu01 토폴로지", "pais-gpu-vm01 구성도", "ks-vsan-witness01 토폴로지", "ks-log01 토폴로지",
                  "ks-list-app 토폴로지"):
            self.assertTrue(asks_vm_topology(q), q)
        for q in ("ks-gpu01 GPU 토폴로지", "ks-log01 로그 관계"):
            self.assertFalse(asks_vm_topology(q), q)

    def test_med6_the_admins_own_words(self):
        svc = lab.build()
        for q in ("ks-translate 어떤 포트그룹에 맵핑되어 있어?", "ks-translate topology", "ks-translate tier-1 tier-0 경로"):
            self.assertEqual(ask(svc, q).get("vm_topology", {}).get("vm"), "ks-translate", q)
        self.assertNotIn("vm_topology", ask(svc, "ks-translate 은 어느 포트그룹에 붙어 있어?"))

    def test_med7_group_tag_and_capacity_relations_are_not_the_picture(self):
        for q in ("ks-translate 그룹 관계", "ks-translate 태그 관계", "ks-translate 용량 관계", "ks-translate DFW 관계"):
            self.assertFalse(asks_vm_topology(q), q)
        self.assertTrue(asks_vm_topology("ks-translate 포트그룹 관계"))

    def test_low_two_vms_with_one_name_offer_no_way_that_does_not_exist(self):
        out = ask(lab.build(), "sc-twin 토폴로지")
        self.assertNotIn("호스트를 붙여", out["headline"])

    def test_low_an_nsx_vlan_segment_keeps_its_vlan(self):
        out = ask(lab.build(), "sc-wide01 토폴로지")
        self.assertIn("포트그룹 seg-avi-data (vDS ks-mgmt-cl01-vds02, VLAN 130) → NSX 세그먼트 seg-avi-data", out["reply"])

    def test_the_probe_answers_only_vm_or_not_a_vm(self):
        svc = lab.build()
        self.assertEqual(ask(svc, "esx08 구성도 [vm-topology-only]", name="esx08").get("error"), "not_a_vm")
        self.assertEqual(ask(svc, "sc-twin 관계 [vm-topology-only]", name="sc-twin").get("error"), "not_a_vm")
        # The check is names only (A's review, low): no picture, one sweep of names.
        svc.vim.reads.clear()
        out = ask(svc, "ks-translate 관계 [vm-topology-only]", name="ks-translate")
        self.assertEqual(out.get("vm_check"), "vm")
        self.assertNotIn("reply", out)
        self.assertEqual(svc.vim.reads, [("collect", "VirtualMachine")])
        self.assertEqual(ask(svc, "ks-translate 관계 [vm-topology]", name="ks-translate")["vm_topology"]["vm"],
                         "ks-translate")

    def test_the_probe_says_when_it_could_not_read_the_names(self):
        """#790 / R791-1: "no VM of this name" must not be said when the names were not read -- the gateway reads a
        one-letter-off infrastructure name as the infrastructure only when every form of it is known to be no VM's."""
        svc = lab.build()

        async def broken(kind, properties):
            raise RuntimeError("session expired")
        svc.vim.collect = broken
        out = ask(svc, "ks-translate 관계 [vm-topology-only]", name="ks-translate")
        self.assertEqual(out.get("error"), "vm_check_failed")
        self.assertNotIn("vm_check", out)
        self.assertFalse(out.get("ok"))
        svc.vim = None                                         # VC_ENABLE_VIM off: the product's own default
        out = ask(svc, "ks-translate 관계 [vm-topology-only]", name="ks-translate")
        self.assertEqual(out.get("error"), "vm_check_failed")

    def test_the_probe_keeps_not_a_vm_for_what_it_did_read(self):
        svc = lab.build()
        self.assertEqual(ask(svc, "no-such-vm 관계 [vm-topology-only]", name="no-such-vm").get("error"), "not_a_vm")
        self.assertEqual(ask(svc, "sc-twin 관계 [vm-topology-only]", name="sc-twin").get("error"), "not_a_vm")   # two VMs
        self.assertEqual(ask(svc, "ks-translate 관계 [vm-topology-only]", name="ks-translate").get("vm_check"), "vm")

    def test_review3_the_check_keeps_vcenters_exclusions(self):
        svc = lab.build()
        for q in ("sc-fill01 GPU 관계", "sc-fill01 IOPS 관계도", "ks-translate 의 T1 NAT 규칙",
                  "sc-fill01 T1 라우팅 테이블 보여줘", "sc-fill01 BGP 경로", "sc-fill01 DHCP 관계"):
            for mark in ("[vm-topology-only]", "[vm-topology]"):
                with self.subTest(q=q, mark=mark):
                    out = ask(svc, f"{q} {mark}", name=q.split()[0])
                    self.assertEqual(out.get("error"), "not_a_vm")
            self.assertFalse(asks_vm_topology(q), q)

    def test_low_a_network_name_keeps_mains_network_filtered_vm_list(self):
        out = ask(lab.build(), "vCenter-Management-Network VM 구성도")
        self.assertNotIn("이라는 이름의 VM 이", str(out.get("fallback_reply", "")))
        self.assertNotEqual(out.get("error"), "not_available_yet")


class TestTextMode(unittest.TestCase):

    def test_the_tree_holds_the_same_path(self):
        out = ask(lab.build(mode="text"), "sc-two01 토폴로지")
        self.assertIn("```text\n『 sc-two01 (켜짐) 구성도 -- 호스트 esx08.rainbow.lab · 클러스터 ks-mgmt-cl01 · 데이터스토어 ", out["reply"])
        self.assertIn(" 』\n\n클러스터: ks-mgmt-cl01\n└─ 호스트: esx08.rainbow.lab\n   └─ VM: sc-two01 · 켜짐\n"
                      "      ├─ NIC 1\n", out["reply"])
        self.assertIn("\n```\n※ 참고: 위에서 아래로 클러스터, 호스트, VM 순이고", out["reply"])
        self.assertIn("      │  └─ 포트그룹: seg-test · vDS ks-mgmt-cl01-vds02\n"
                      "      │     └─ NSX 세그먼트: seg-test\n", out["reply"])
        self.assertNotIn("mermaid", out["reply"])
        self.assertEqual(out["vm_topology"]["chart"], "text")


class TestTheVsphereChartIsUnchanged(unittest.TestCase):

    def test_vsphere_sentences_still_draw_the_inventory(self):
        for q in ("vSphere 구성도 그려줘", "esx08 구성도", "ks-mgmt-cl01 토폴로지"):
            self.assertTrue(asks_vsphere_topology(q), q)


if __name__ == "__main__":
    unittest.main()


class TestDigitLeadingNames(unittest.TestCase):
    """"261018-esx09-vcf911-esx-04a VM의 토폴로지" drew the whole vSphere chart: no name was seen (demo chat, 2026-10-29)."""

    def test_a_name_that_starts_with_digits_is_a_name(self):
        from vcenter_mcp import vmtopology
        from vcenter_mcp.turn_memory import name_in_sentence
        q = "261018-esx09-vcf911-esx-04a VM의 토폴로지 보여줘"
        self.assertEqual(name_in_sentence(q), "261018-esx09-vcf911-esx-04a")
        self.assertEqual(vmtopology.name_in(q), "261018-esx09-vcf911-esx-04a")
        # Dates, versions and addresses are still not names.
        for q in ("2026-10-28 10:05 이후 오류", "VCF 9.1.1-25714478 업그레이드", "192.168.201.159 상태"):
            self.assertEqual(name_in_sentence(q), "", q)
            self.assertEqual(vmtopology.name_in(q), "", q)
