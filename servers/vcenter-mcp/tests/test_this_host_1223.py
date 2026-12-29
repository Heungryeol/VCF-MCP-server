"""The pointers "이 호스트", "이 클러스터", "이 데이터스토어", "이 네트워크" are the one of that kind just shown, else asked back (QA of #1178, 12-23).

"bvx-testvm02 VM 정보" -> "esx08 호스트 정보" -> "이 호스트 상태" was answered with bvx-testvm02. The rule and why: src/vcenter_mcp/pointing.py.
"이 VM" is as it was (TestThisVmIsAsItWas). The gateway's part (another vCenter, another product in between) is in
gateway/tests/test_legacy_targets.py.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_this_host_1223
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import time
import unittest
from unittest import mock

import test_name_fill_1176 as fill
from test_name_fill_1176 import demo_dryrun
from test_vm_short_ask import talk
from vcenter_mcp import turn_memory
from vcenter_mcp.pointing import after, digest, host_of_asked, is_about, names_another, objects_of, owner_named, pointed, with_name, which_host
from vcenter_mcp.tools import slim_result, wire_len
from vcenter_mcp.turn_memory import CONTEXT_BOX, SHADOW_GROUPS, ContextBox, TurnMemory

VM1, VM2, VM1_PAGE = "bvx-testvm01", "bvx-testvm02", "bvx-testvm01 VM 정보"        # VM1 runs on esx09, VM2 on esx10
H8, H9, H10 = (f"esx{n}.rainbow.lab" for n in ("08", "09", "10"))
HOST, STORE, CLUSTER, NET = "esx08 호스트 정보", "rainbow-sr01-ds-01", "rainbow-cluster", "pg-vlan-101"
STORE_ASKED = f"{STORE} 데이터스토어 용량"
BACK = "no_previous_object"
WAYS = ({}, {"box": False})                        # behind the gateway's context box, and a server of its own


def about(out):
    return out.get("error") or out.get("resolved_name") or out.get("headline")


# What was asked before: what "이 호스트", "이 클러스터", "이 데이터스토어" are then.
GRID = (
    ((), BACK, BACK, BACK),
    ((HOST,), H8, CLUSTER, BACK),
    ((VM1_PAGE,), H9, CLUSTER, STORE),
    ((VM1_PAGE, HOST), H8, CLUSTER, STORE),
    ((HOST, VM1_PAGE), H9, CLUSTER, STORE),
    ((HOST, f"{VM1} 토폴로지 보여줘"), H9, CLUSTER, STORE),
    ((HOST, f"{VM2} 어느 호스트에 있어?"), H10, CLUSTER, BACK),
    ((HOST, f"{VM1} 스냅샷 있어?"), H8, CLUSTER, BACK),
    ((HOST, "VM 목록 보여줘"), H8, CLUSTER, BACK),
    ((HOST, "esx08 VM 목록 보여줘"), H8, BACK, BACK),                              # 15 of 47 rows: the others' cluster is not shown
    ((HOST, STORE_ASKED), H8, CLUSTER, STORE),
    ((HOST, "esx10 호스트 정보"), H10, CLUSTER, BACK),
    ((VM1_PAGE, "호스트 목록 보여줘"), BACK, CLUSTER, STORE),                       # every host here is in the one cluster
    ((HOST, "esx10 구성도"), H10, CLUSTER, BACK),
    ((HOST, "vSphere 구성도 그려줘"), BACK, BACK, BACK),
    ((VM1_PAGE, f"{CLUSTER} 구성도"), BACK, CLUSTER, STORE),
    ((HOST, "esx09, esx10 호스트 비교"), BACK, CLUSTER, BACK),
    ((VM1_PAGE, "esx99 호스트 정보"), BACK, CLUSTER, STORE),                        # no such host: the other kinds are as they were
    ((VM1_PAGE, "bvx-nothere99 VM 상태"), BACK, BACK, BACK),                        # the word beside a name is not its kind (NAMED)
    ((VM1_PAGE, "mgmt-x9 정보"), BACK, BACK, BACK),                                 # a name of no known kind, not found
    ((HOST, "esx10 CPU 사용률"), BACK, CLUSTER, BACK),                              # Operations' question, about another host
    ((HOST, "esx08 CPU 사용률"), H8, CLUSTER, BACK),
    ((HOST, "esx10 데이터스토어 목록"), BACK, CLUSTER, BACK),                       # every datastore, esx10 not among what it shows
    ((HOST, "esx10 네트워크 목록 보여줘"), BACK, CLUSTER, BACK),
    ((HOST, "esx10 VM 스냅샷"), BACK, CLUSTER, BACK),
    ((HOST, "고마워"), H8, CLUSTER, BACK),
    ((HOST, "이 VM 상태"), H8, CLUSTER, BACK),
    ((HOST, "이 호스트 상태"), H8, CLUSTER, BACK),
    ((STORE_ASKED, "데이터스토어 목록 보여줘"), BACK, BACK, BACK),
    ((f"{CLUSTER} 클러스터 상태",), BACK, BACK, BACK),                              # its answer is the list of both clusters
    ((f"{CLUSTER} 클러스터 현황",), BACK, CLUSTER, BACK),
)
ASKED = ("이 호스트 상태", "이 클러스터 상태", "이 데이터스토어 왜 공간이 부족해?")


# Another object is asked about by name between: what is asked of it (the word after it) says nothing of its kind, so the older one
# must not answer for it (admin's QA, third round). {pointer's question: (what it meant, a part of that one's answer, other names)}.
NAMED = {
    "이 클러스터 HA 상태": (HOST, CLUSTER, ("mgmt-cluster", "ks-dev-cl1", "mgmt01", "cluster2")),
    "이 데이터스토어 쓰는 VM": (STORE_ASKED, STORE, ("rainbow-sr02-ds-02", "nfs-old_1", "datastore1", "nfs01")),
    "이 네트워크 쓰는 VM": (f"{NET} 쓰는 VM", NET, ("pg-vlan-102", "dvpg-web-3", "vlan-102", "seg-web-01")),
    "이 호스트 상태": (HOST, "esx08", ("esx10", "ks-node-7")),
}
ASKED_OF_IT = ("상태", "VM 목록", "VM 몇 대야?", "호스트 목록", "호스트", "알람 있어?", "데이터스토어", "데이터스토어 알람", "데이터스토어 사용률 추이", "클러스터", "클러스터 알람 있어?",
               "네트워크", "VLAN", "CPU 사용률", "스냅샷 있는 VM", "가상머신", "hosts")


class TestTheGrid(unittest.TestCase):
    def test_another_name_between_does_not_leave_the_older_one(self):
        for q, (first, old, others) in NAMED.items():
            self.assertIn(old, str(talk(first, q)), q)
            for other in others:
                for asked in ASKED_OF_IT:
                    out = talk(first, f"{other} {asked}", q)
                    said = f"{out.get('resolved_name')} {out.get('assumed')} {out.get('headline')}"
                    self.assertTrue(out.get("error") == BACK or old not in said, (first, other, asked, q, said))
        for chat in ((HOST, "mgmt-cluster VM 목록"), (HOST, "mgmt-cluster 호스트 목록"), (HOST, "mgmt-cluster VM 몇 대야?"), (HOST, "mgmt-cluster 알람 있어?")):
            self.assertEqual(talk(*chat, "이 클러스터 HA 상태").get("error"), BACK, chat)
        for asked in ("알람", "호스트 목록"):
            self.assertEqual(talk(STORE_ASKED, f"rainbow-sr02-ds-02 {asked}", "이 데이터스토어 쓰는 VM").get("error"), BACK, asked)
        for asked in ("상태", "VLAN", "호스트"):
            self.assertEqual(talk(f"{NET} 쓰는 VM", f"pg-vlan-102 {asked}", "이 네트워크 쓰는 VM").get("error"), BACK, asked)

    def test_another_name_that_was_shown_is_the_one(self):
        for chat, name in (((STORE_ASKED, "rainbow-sr02-ds-02 VM 목록", "이 데이터스토어 쓰는 VM"), "rainbow-sr02-ds-02"),
                           ((f"{NET} 쓰는 VM", "pg-vlan-102 연결된 VM", "이 네트워크 쓰는 VM"), "pg-vlan-102")):
            self.assertIn(name, talk(*chat)["assumed"], chat)
        self.assertEqual(about(talk(HOST, "mgmt-cluster HA 상태", "이 클러스터 HA 상태")), "mgmt-cluster")

    def test_a_name_of_letters_and_a_number(self):
        for chat in ((HOST, "mgmt01 VM 목록", "이 클러스터 HA 상태"), (HOST, "cluster2 호스트 목록", "이 클러스터 HA 상태"),
                     (STORE_ASKED, "datastore1 알람", "이 데이터스토어 쓰는 VM"), (STORE_ASKED, "datastore1에 있는 VM", "이 데이터스토어 쓰는 VM")):
            self.assertEqual(talk(*chat).get("error"), BACK, chat)
        for between in ("esx08 vSphere8 버전 맞아?", "TOP10 VM", "KB 440685 보여줘", "KB440685 보여줘", "vcf9 업그레이드 방법", "NSX4 지원 종료일", "esxi8 지원 종료일", "ipv4 설정 방법",
                        "esx08 vmnic2 상태", "vmfs6 이란?", "TLS1 설정", "최근 24h 이벤트", "p99 지연"):
            self.assertEqual(about(talk(HOST, between, "이 호스트 상태")), H8, between)
        # A host may be named esxi10: only one digit is a version of ESXi.
        for between in ("esxi10 알람 있어?", "esxi10 CPU 사용률", "esxi10 데이터스토어 목록", "esxi1 상태", "esxi08 알람"):
            self.assertEqual(talk(HOST, between, "이 호스트 상태").get("error"), BACK, between)
        self.assertEqual(digest({"headline": "x"}, "RAID5 정책")["missing"], [])
        held = {"host": "esx08.lab", "datastore": "datastore1"}
        self.assertEqual(after(held, digest({"error": "x"}, "datastore1 알람"), True), held)           # the one meant itself
        for q in ("이 호스트에 web01 있어?", "이 데이터스토어 vmfs6 맞아?"):                                   # beside a pointer they are not read
            self.assertFalse(names_another(q, "host" if "호스트" in q else "datastore"), q)

    def test_after_a_short_question(self):
        # A's review of #1185, P2-1: "호스트는?" shows the VM's host, "데이터스토어는?" its datastore.
        state, short = f"{VM1} VM 상태", "호스트는?"
        for q in ("이 호스트에 있는 VM 목록", "이 호스트 버전은?", "그 호스트 상태는?"):
            self.assertEqual(about(talk(state, short, q)), H9, q)
        for before in ((state, "데이터스토어는?"), (state, short, "데이터스토어는?")):
            self.assertEqual(talk(*before, "이 데이터스토어를 쓰는 VM")["headline"], talk(f"{STORE} 데이터스토어 쓰는 VM")["headline"], before)
            self.assertIn("남은 508 GB", talk(*before, "이 데이터스토어 여유 공간은?")["headline"], before)
        self.assertEqual(about(talk("esx09 상태 보여줘", "이 호스트에 있는 VM 목록 보여줘")), H9)
        two = digest({"resolved_name": VM1}, "데이터스토어는?", VM1, {}, {"vm": {VM1}, "host": {H9}, "datastore": {"ds-1", "ds-2"}})
        self.assertEqual(after({"datastore": "ds-1"}, two, True), {"host": H9, "of:host": VM1})                       # on two: neither is "이 데이터스토어"

    def test_the_room_of_the_datastore(self):
        for q in ("이 데이터스토어 여유 공간은?", "이 데이터스토어의 남은 용량 얼마야?", "그 데이터스토어 용량 알려줘", "이 데이터스토어 전체 용량", "this datastore free space"):
            self.assertIn("남은 508 GB", talk(STORE_ASKED, q)["headline"], q)
        for q in ("이 데이터스토어 쓰는 VM", "이 데이터스토어 용량 추이", "이 데이터스토어 용량 늘리는 방법", "이 데이터스토어 여유 공간 부족한 VM", "이 데이터스토어 용량 말고 타입"):
            self.assertNotIn("남은 508 GB", str(talk(STORE_ASKED, q).get("headline")), q)

    def test_a_port_group_ends_only_the_network(self):
        self.assertEqual(about(talk(HOST, "pg-vlan-102 상태", "이 호스트 상태")), H8)
        self.assertEqual(about(talk(HOST, "이 호스트 포트그룹 pg-vlan-101", "이 호스트 상태")), H8)

    def test_what_each_pointer_is_after_each_conversation(self):
        for way in WAYS:
            for before, *wanted in GRID:
                for q, want in zip(ASKED, wanted):
                    self.assertEqual(about(talk(*before, q, **way)), want, (way, before, q))

    def test_the_other_questions_with_a_pointer(self):
        for q in ("이 호스트 정보", "이 호스트 하드웨어 정보", "그 호스트 NIC 상태", "이 호스트 구성도", "this host status", "이 호스트에 있는 VM", "이 호스트 알람 있어?",
                  ("상태 알려줘", "이 호스트"), "이 호스트 vmnic2 상태", "이 호스트 CPU 와 메모리 비교", "이 호스트 포트그룹 pg-vlan-101", "이 호스트의 VMware-Tools 상태"):
            for way in WAYS:
                self.assertEqual(about(talk(VM1_PAGE, HOST, q, **way)), H8, (way, q))
        self.assertEqual(talk(STORE_ASKED, "이 데이터스토어 쓰는 VM")["headline"], talk(f"{STORE} 데이터스토어 쓰는 VM")["headline"])
        self.assertEqual(talk(f"{NET} 쓰는 VM", "이 네트워크 쓰는 VM")["headline"], talk(f"{NET} 네트워크 쓰는 VM")["headline"])

    def test_none_is_asked_back_and_not_answered_with_everything(self):
        for q in ("이 호스트 정보", "이 호스트에 있는 VM", "이 호스트 알람 있어?", "이 클러스터 호스트 목록", "이 클러스터 구성도", "이 데이터스토어 쓰는 VM", "이 네트워크 쓰는 VM",
                  "이 네트워크 사양"):
            for way in WAYS:
                self.assertEqual(talk(q, **way).get("error"), BACK, (way, q))

    def test_the_rest_goes_on(self):
        for before, q in ((HOST, "이 호스트 VM 목록"), (STORE_ASKED, "이 데이터스토어 쓰는 VM"), (f"{NET} 쓰는 VM", "이 네트워크 쓰는 VM")):
            for way in WAYS:
                self.assertIn("16~30", talk(before, q, "나머지 보여줘", **way)["headline"], (way, q))

    def test_a_question_about_more_than_the_pointer(self):
        for q in ("이 호스트랑 esx10 비교해줘", "그 호스트 말고 esx10 상태", "이 호스트에 bvx-testvm00 있어?", "이 호스트 외에 다른 호스트", "이 호스트들 상태",
                  "이 호스트와 esx10 비교"):
            self.assertEqual(talk(HOST, q).get("error"), BACK, q)

    def test_a_name_in_front_of_the_pointer(self):
        # VM1 runs on esx09 and on STORE: esx10 and rainbow-sr02-ds-02 were answered, being the ones shown last (#1190).
        other = "rainbow-sr02-ds-02 데이터스토어 여유 공간은?"
        for before, q in (("esx10 호스트 정보", f"{VM1} 의 해당 호스트 버전"), ("esx10 호스트 정보", "web01 이 있는 그 호스트 버전"),
                          ("esx10 호스트 정보", "esx09 말고 이 호스트 버전"), (other, f"{VM1} 과 같은 데이터스토어를 쓰는 VM"), (other, f"{VM1} 이 쓰는 그 데이터스토어 여유 공간은?"),
                          (VM1_PAGE, "pg-vlan-103 과 같은 네트워크 쓰는 VM")):
            for way in WAYS:
                self.assertEqual(talk(before, q, **way).get("error"), BACK, (q, way))
        # The VM is said, so "그 호스트" is the one it is on (decided 2026-12-25; asked back before).
        for q in (f"{VM1} 이 있는 그 호스트 버전", f"{VM1} 돌고 있는 그 호스트 버전"):
            for way in WAYS:
                self.assertEqual(talk("esx10 호스트 정보", q, **way).get("resolved_name"), H9, (q, way))
        for q in ("esx10 이 호스트 버전", "지금 이 호스트 버전", "방금 본 이 호스트 버전"):                          # its own name, or none
            self.assertEqual(talk("esx10 호스트 정보", q).get("resolved_name"), H10, q)

    def test_a_verb_that_says_where_the_name_is(self):
        # "돌고 있는 그 호스트" has no particle to join the two: esx10, shown last, was answered for a VM on esx09.
        for verb in ("돌고 있는", "돌고있는", "돌아가는", "실행 중인", "실행되고 있는", "구동 중인", "떠 있는", "올라가 있는", "올라와 있는", "켜져 있는", "배치된", "위치한", "옮긴", "옮겨 간", "이동한",
                     "호스팅 중인", "소속된", "지금 있는", "지금 실행 중인", "현재 돌고 있는", "VM 돌고 있는", "가상 머신 돌던", "만든"):
            for kind, word in (("host", "호스트"), ("cluster", "클러스터")):
                self.assertEqual(owner_named(f"{VM1} {verb} 그 {word} 버전", kind, H10), VM1, (verb, kind))
        for verb in ("저장된", "디스크 들어 있는", "올라가 있는", "연결된", "붙어 있는"):
            for kind, word in (("datastore", "데이터스토어"), ("network", "네트워크")):
                self.assertEqual(owner_named(f"{VM1} {verb} 이 {word}", kind, "other"), VM1, (verb, kind))
        for q in ("Xeon6 들어간 이 호스트 버전", "NVIDIA-L40S 꽂힌 이 호스트 버전", "DDR5-5600 쓰고 있는 이 호스트 버전", "TLS-1.3 지원하는 이 호스트 버전", "SR650-V4 확인된 이 호스트 버전",        # what the host has
                  f"{VM1} 옮길 이 호스트 버전", f"{VM1} 이동 시간 이 호스트", "esx10 돌고 있는 그 호스트 버전", "방금 본 이 호스트 버전", "돌고 있는 그 호스트 버전"):                       # where it is to go, its own name, no name
            self.assertEqual(owner_named(q, "host", H10), "", q)
        other = "rainbow-sr02-ds-02 데이터스토어 여유 공간은?"
        for way in WAYS:
            self.assertEqual(talk(other, f"{VM1} 저장된 그 데이터스토어 여유 공간은?", **way).get("error"), BACK, way)
            # Not asked back: with the VM said it can only be the host that VM is on (decided 12-25).
            for before, q, host in (("esx10 호스트 정보", f"{VM1} 돌고 있는 그 호스트 버전", H9), (VM1_PAGE, f"{VM2} 실행 중인 그 호스트 버전", H10)):
                self.assertIn(f"에 있습니다. {host}: VMware ESXi", str(talk(before, q, **way).get("headline")), (q, way))
        for flow in ((f"{VM1} 호스트 어디야?", f"{VM1} 돌고 있는 그 호스트 버전"), (VM1_PAGE, f"{VM1} 실행 중인 그 호스트 버전")):
            self.assertIn(H9, str(talk(*flow).get("headline")), flow)
        at = time.process_time()
        for q in (f"{VM1}{' ' * 3000}돌고 있는 그 호스트", f"{VM1} {'돌고 ' * 2000}있는 그 호스트", f"{VM1} {'돌는' * 2000} 그 호스트"):
            owner_named(q, "host", H10)
        self.assertLess(time.process_time() - at, 1.5)

    def test_the_host_a_vm_is_on(self):
        # "no host named 'bvx-testvm01'", or all 188 VMs, was the answer: the host is the one that VM is on.
        on = f"{VM1} 은(는) {H9} 에 있습니다. "
        for q, key in ((f"{VM1} 돌고 있는 호스트 버전", "host_builds"), (f"{VM1} 이 있는 호스트 버전 알려줘", "host_builds"), (f"{VM1} 현재 올라가 있는 호스트 버전이 뭐야?", "host_builds"),
                       (f"{VM1} 가상머신이 돌고 있는 호스트 업링크", "host_uplinks"), (f"{VM1} 이 있는 호스트 정보", "host_info"), (f"{VM1} VM 실행 중인 호스트 하드웨어", "host_hardware"),
                       (f"{VM1} 이 있는 호스트 vmkernel 어댑터", "host_vmk"), (f"{VM1} 이 있는 호스트 스토리지 경로 상태", "host_storage_paths"), (f"{VM1} 이 있는 호스트 VM 목록", "vm_placement"),
                       (f"{VM1} 이 있는 호스트 유지보수 모드야?", "host_state"), (f"{VM1} 이 있는 호스트 유지 보수 모드 상태 알려줘", "host_state"), (f"{VM1} 돌고 있는 호스트 IP 주소가 뭐야?", "host_ip")):
            out = talk(q)
            self.assertTrue(out["headline"].startswith(on + ("" if key == "vm_placement" else H9)), (q, out.get("headline")))
            self.assertEqual((out["used"]["query"], out["resolved_name"]), (key, H9), q)
        self.assertIn(f"{H9} 의 VM 47대", talk(f"{VM1} 이 있는 호스트 VM 목록")["headline"])
        # What the model put in `name`: the VM, with or without it in the sentence, or the host shown before, which it is not on.
        for q in (("돌고 있는 호스트 버전", VM1), (f"{VM1} 돌고 있는 호스트 버전", VM1), (f"{VM1} 돌고 있는 호스트 버전", "esx10"), (f"{VM1} 돌고 있는 그 호스트 버전", VM1)):
            self.assertTrue(talk("esx10 호스트 정보", q)["headline"].startswith(on + H9), q)

    def test_no_such_vm_on_a_host(self):
        for q in ("bvx-testvm99 돌고 있는 호스트 버전", "bvx-testvm99 이 실행 중인 호스트 정보"):
            out = talk(q)
            self.assertEqual((out["error"], out["suggested_reply"]), ("not_found", "'bvx-testvm99' 이라는 이름의 VM 이나 클러스터가 없습니다. 이름을 확인해 주세요."), q)

    def test_the_next_question_after_it(self):
        asked = f"{VM1} 돌고 있는 호스트 버전"
        self.assertIn(H9, talk(asked, "이 호스트 업링크")["headline"])
        self.assertIn(H9, talk(asked, f"{VM1} 돌고 있는 그 호스트 하드웨어")["headline"])
        self.assertIn(VM1, talk(asked, "이 VM 스냅샷 있어?")["headline"])
        self.assertIn(f"{H9} 의 VM 47대 — 47대 중 16~30번째", talk(f"{VM1} 이 있는 호스트 VM 목록", "나머지 보여줘")["headline"])

    def test_sentences_that_are_not_of_a_vms_host(self):
        for q in (f"{VM1} 호스트 어디야?", f"{VM1} 돌고 있는 호스트", f"{VM1} 이 있는 호스트 메모리 사용량", f"{VM1} 이 있는 호스트 NTP 설정", f"{VM1} 있는 호스트 연결 끊겼어?", f"{VM1} 이 있는 호스트 유지보수 모드로 바꿔줘", f"{VM1} 이 있는 호스트 IP 변경 방법", f"{VM1} 옮길 호스트 버전",
                  f"{VM1} 이 없는 호스트 버전", f"{VM1} 이 있는 호스트 말고 esx10 버전", f"{VM1} 이 있는 esx09 호스트 버전", "esx09 호스트 버전", "호스트 버전", "이 호스트 버전", "pg-vlan-101 호스트 목록",
                  f"{VM1} 이 있는 호스트랑 esx10 버전 비교", "ks-vcs7 호스트 버전", "ks-vcs7 의 호스트 버전", "ks-vcs7 에 있는 호스트 정보", "ks-vcs7 호스트 목록 보여줘", "TEP 있는 호스트 목록",
                  "web01 돌고 있는 호스트 목록", "esx08 돌고 있는 호스트 버전", "pg-vlan-101 배치된 호스트 버전", ""):
            self.assertEqual(host_of_asked(q)[0], "", q)
        for q, name in (("호스트 버전", "이 호스트"), ("돌고 있는 호스트 버전", "이 호스트"), ("esx10 돌고 있는 호스트 버전", VM1), (f"{VM1} 이 있는 호스트 버전", VM2), (f"{VM1} 이 있는 esx09 호스트 버전", "esx09")):
            self.assertEqual(host_of_asked(q, name)[0], "", (q, name))
        for q in ("TEP 있는 호스트 버전", "NVIDIA-L40S 있는 호스트 정보", "vSphere-HA 켜진 호스트 상태", "TEP 돌고 있는 호스트 버전"):       # what the hosts have: not "no VM of that name"
            self.assertFalse(host_of_asked(q)[2], q)
            self.assertNotIn("이라는 이름의 VM", str(talk(q)), q)
        # A name that is no VM's keeps the answer it had.
        self.assertEqual(talk("mgmt-cluster 호스트 버전")["used"]["query"], "cluster_hosts")
        self.assertEqual(talk("KB-440685 호스트 버전").get("detail"), "no host named 'KB-440685'")

    def test_which_host_is_said_in_the_first_line(self):
        for q in (f"{VM1} 이 떠 있는 호스트 뭐야?", f"{VM1} 돌고 있는 호스트", f"{VM1} 이 올라가 있는 호스트 알려줘"):
            # And what the host is, with the next questions of it: "esx09 에 있습니다." alone was less than the older rule had (QA of 149ab454).
            out = talk(q)
            for said in (str(out.get("headline")), str(out.get("reply"))):
                self.assertRegex(said, rf"^{VM1} 은\(는\) esx09\.rainbow\.lab 에 있습니다\. esx09\.rainbow\.lab: Lenovo ThinkSystem SR650 V4 — CPU 40%, 메모리 30%, VM 47대\(켜짐 32\)\.", q)
            self.assertIn("esx09 하드웨어 정보 보여줘", out.get("next"))
        self.assertRegex(str(talk(f"{VM1} 이 있는 호스트 메모리 얼마나 남았어?").get("reply")), rf"^VM {VM1} 은\(는\) 호스트 esx09\.rainbow\.lab 에 있습니다\. ")
        self.assertRegex(str(talk(f"{VM1} 이 있는 호스트 NIC").get("headline")), rf"^{VM1} 은\(는\) esx09\.rainbow\.lab 에 있습니다\. esx09\.rainbow\.lab: 물리 NIC")
        for q in (f"{VM1} 이 돌고 있지 않은 호스트", f"{VM1} 이 돌던 호스트", f"{VM1} 이 떠 있는 호스트 재부팅해줘", f"{VM1} VM 목록", "돌고 있는 호스트"):
            self.assertFalse(which_host(q, VM1), q)

    def test_the_host_is_not_known(self):
        def silent(svc):
            real = svc.vim.collect_map

            async def collect_map(kind, properties):
                table = dict(await real(kind, properties))
                return {k: {} if v.get("name") == H9 else v for k, v in table.items()}
            svc.vim.collect_map = collect_map
        svc = demo_dryrun.build(2800)
        silent(svc)
        out = asyncio.run(svc.query(request=f"{VM1} 돌고 있는 호스트 버전"))
        self.assertNotIn("에 있습니다", str(out.get("headline")))

        def nameless(svc):                                 # a VM whose name was not read may be the one asked for
            real = svc.vim.collect

            async def collect(kind, properties):
                rows = await real(kind, properties)
                return [dict(rows[0], name=None), *rows[1:]] if "runtime.host" in properties else rows
            svc.vim.collect = collect
        svc = demo_dryrun.build(2800)
        nameless(svc)
        self.assertNotIn("이라는 이름의 VM 이나 클러스터가 없습니다", str(asyncio.run(svc.query(request="bvx-testvm99 돌고 있는 호스트 버전"))))

    def test_a_name_whose_answer_showed_it(self):
        # QA r1 of #1208: the VM just answered is the one named, and its datastore was asked back.
        for flow, want in (((VM1_PAGE, f"{VM1} 과 같은 데이터스토어를 쓰는 VM"), "32대가"), ((VM1_PAGE, f"{VM1} 과 같은 네트워크를 쓰는 VM"), "38대가"), ((f"{VM1} 호스트 어디야?", f"{VM1} 이 있는 그 호스트 버전"), H9),
                           ((VM1_PAGE, "esx09 호스트 정보", f"{VM1} 이 있는 그 호스트 버전"), H9), (("esx10 호스트 정보", "rainbow-cluster 의 이 호스트 버전"), H10),
                           (("esx10 호스트 정보", "rainbow-cluster 이 호스트 버전"), H10), (("esx10 호스트 정보", "PCIe5 이 호스트 버전"), H10)):
            for way in WAYS:
                self.assertIn(want, str(talk(*flow, **way).get("headline")), (flow, way))
        for flow in ((VM1_PAGE, f"{VM2} 과 같은 데이터스토어를 쓰는 VM"), ("esx10 호스트 정보", "mgmt-cluster 의 이 호스트 버전")):
            self.assertEqual(talk(*flow).get("error"), BACK, flow)

    def test_the_name_the_model_filled_in(self):
        def last(before, name):
            async def run():
                svc = demo_dryrun.build(2800)
                await svc.query(request=before)
                return await svc.query(request=f"{VM1} 이 있는 그 호스트 버전", name=name)
            return asyncio.run(run())
        self.assertIn(H9, last("esx10 호스트 정보", "esx10")["headline"])                          # the one shown last, copied: the VM's still
        self.assertIn(H9, last("esx10 호스트 정보", "esx09")["headline"])                          # another: the model knows more than this server
        self.assertIn(H9, last(VM1_PAGE, "esx09")["headline"])

    def test_the_alarms_of_a_datastore(self):
        out = talk(STORE_ASKED, "이 데이터스토어 알람")
        self.assertTrue(out["headline"].startswith(f"{STORE} 의 트리거된 데이터스토어 알람이 없습니다"), out["headline"])
        self.assertIn(STORE, out["assumed"])

    def test_none_is_an_answer(self):
        for before, q, who, state in ((STORE_ASKED, "이 데이터스토어에 꺼진 VM 있어?", STORE, "꺼진"), (STORE_ASKED, "이 데이터스토어에 꺼진 VM 몇 대야?", STORE, "꺼진"),
                                      (STORE_ASKED, "이 데이터스토어에 안 켜진 VM 있어?", STORE, "켜지지 않은"), (VM1_PAGE, "이 네트워크에 일시 중지된 VM 있어?", NET, "일시 중지된")):
            out = talk(before, q)
            self.assertEqual((out["headline"], out["data"]), (f"{who}: {state} VM 이 없습니다(VM 188대 확인).", []), q)
            self.assertIn(who, out["assumed"])
        self.assertIsNone(talk(STORE_ASKED, "이 데이터스토어에 꺼진 VM 있어?", "이 데이터스토어 여유 공간은?").get("error"))
        # Filtered by the power alone: none of that is no "none" of what was asked (QA r1 of #1208).
        for q in ("이 데이터스토어에 CBT 꺼진 VM", "이 데이터스토어에 보안 부팅 꺼진 VM", "이 데이터스토어에 꺼진 지 30일 넘은 VM"):
            self.assertEqual(talk(STORE_ASKED, q).get("error"), BACK, q)
        # The guest OS is read beside the power since 2026-12-24 (vm_scope): of that datastore's VMs, by both.
        self.assertEqual(talk(STORE_ASKED, "이 데이터스토어에 꺼진 윈도우 VM 있어?")["headline"], f"{STORE} 데이터스토어의 VM 32대 — 32대 중 0대가 해당합니다.")

    def test_none_is_not_said_of_what_was_not_read(self):
        for lost in ("datastore", "runtime.powerState"):
            real = demo_dryrun.Vim.collect

            async def collect(vim, kind, props, *more, **named):
                return [{k: v for k, v in r.items() if k != lost} if i % 12 == 1 else r for i, r in enumerate(await real(vim, kind, props, *more, **named))]
            with mock.patch.object(demo_dryrun.Vim, "collect", collect):
                out = talk(STORE_ASKED, "이 데이터스토어에 꺼진 VM 있어?")
            self.assertEqual(out["headline"], f"{STORE} 에서 꺼진 VM 을 찾지 못했습니다. VM 188대 중 16대는 데이터스토어나 전원 상태를 읽지 못해, 없다고 할 수 없습니다.", lost)

    def test_an_answer_that_is_not_about_it(self):
        # The snapshot sweep does not narrow by a host: eighteen VMs' snapshots are not "이 호스트의 VM 스냅샷".
        self.assertEqual(talk(HOST, "이 호스트의 VM 스냅샷").get("error"), BACK)

    def test_another_products_question_is_handed_over(self):
        for before in ((), (HOST,)):
            self.assertEqual(talk(*before, "이 호스트 CPU 사용률").get("redirect"), "other_tool", before)

    def test_the_note_and_the_cap(self):
        for cap in (1000, 1500, 2800):
            self.assertLessEqual(wire_len(slim_result(talk(HOST, "이 호스트 VM 목록", cap=cap))), cap)
        self.assertIn(H8, talk(HOST, "이 호스트 상태")["assumed"])
        self.assertNotIn("assumed", talk(HOST, "esx08 VM 목록 보여줘"))

    def test_the_time_is_each_objects_own(self):
        async def run(*steps):
            svc, start = demo_dryrun.build(2800), time.time()
            for at, q in steps:
                with mock.patch.object(turn_memory.time, "time", lambda: start + at):
                    out = await svc.query(request=q, name="", limit=15)
            return about(out)
        with mock.patch.object(demo_dryrun, "SPEC", fill.real_like_spec()):
            self.assertEqual(asyncio.run(run((0, STORE_ASKED), (500, HOST), (1000, "이 데이터스토어 쓰는 VM"))), BACK)
            self.assertEqual(asyncio.run(run((0, VM1_PAGE), (500, HOST), (1000, "이 호스트 상태"))), H8)
            self.assertEqual(asyncio.run(run((0, HOST), (500, "esx08 CPU 사용률"), (1000, "이 호스트 상태"))), BACK)

    def test_a_row_of_the_ledger_with_anything_in_it(self):
        async def run(seen):
            svc = demo_dryrun.build(2800)
            slot = {"name": VM1, "collection": "/api/vcenter/vm", "identifier": "vm-1", "seen": seen}
            token = CONTEXT_BOX.set(ContextBox(json.loads(json.dumps({"": {"ts": time.time(), "slot": slot}})), read=tuple(SHADOW_GROUPS)))
            try:
                return [about(await svc.query(request=q, name="", limit=15)) for q in ("이 호스트 상태", HOST, "이 호스트 상태")]
            finally:
                CONTEXT_BOX.reset(token)
        for seen in (None, [], "x", [1, None], {"host": None}, {"host": [None, 1]}, {"host": ["a", "b"]}, {"host": 3}):
            self.assertEqual(asyncio.run(run(seen)), [BACK, H8, H8], seen)


class TestTheHostsOfThisVcenter(unittest.TestCase):
    """#1195 T-02: "ks-vcs9-mgmt 실행 중인 호스트 유지보수 모드야?" was "no VM or cluster of that name". The name is this vCenter's own, and
    where it is no VM of its own inventory the hosts it runs are all of them here."""
    OWN = "ks-vcs9-mgmt.rainbow.lab"
    NO_VM = "이라는 이름의 VM 이나 클러스터가 없습니다"

    def ask(self, *questions, vc_host=OWN, cap=2800):
        async def run():
            svc = demo_dryrun.build(cap)
            svc.config = dataclasses.replace(svc.config, vc_host=vc_host)
            out = None
            for q in questions:
                sentence, name = q if isinstance(q, tuple) else (q, "")
                out = await svc.query(request=sentence, name=name, limit=15)
            return out
        return asyncio.run(run())

    def said(self, *questions, **kw):
        out = self.ask(*questions, **kw)
        return (out.get("used") or {}).get("query"), str(out.get("suggested_reply") or out.get("headline") or out.get("detail") or "")

    ALL = "이 vCenter(ks-vcs9-mgmt) 의 호스트 전체: "

    def test_the_hosts_are_answered(self):
        for q, query, line in (("ks-vcs9-mgmt 실행 중인 호스트 유지보수 모드야?", "host_state", "전체 4대 중 0대가 해당합니다."),
                               ("ks-vcs9-mgmt 실행중인 호스트 유지보수 모드 상태", "host_state", "전체 4대 중 0대가 해당합니다."),
                               ("ks-vcs9-mgmt 실행 중인 호스트 버전", "host_builds", "호스트 4대를 표시합니다."),
                               ("ks-vcs9-mgmt.rainbow.lab 실행 중인 호스트 버전", "host_builds", "호스트 4대를 표시합니다."),
                               ("KS-VCS9-MGMT 돌고 있는 호스트 버전 알려줘", "host_builds", "호스트 4대를 표시합니다."),
                               ("ks-vcs9-mgmt 실행 중인 호스트 정보", "host_info", "호스트 4대 — CPU 평균"),
                               ("ks-vcs9-mgmt 실행 중인 호스트 모델", "host_hardware", "호스트 4대: "),
                               ("ks-vcs9-mgmt 실행 중인 호스트 업링크", "host_uplinks", "호스트 4대 업링크"),
                               ("ks-vcs9-mgmt 실행 중인 호스트 IP", "host_vmk", "호스트 4대 VMkernel 어댑터")):
            with self.subTest(sentence=q):
                used, reply = self.said(q)
                self.assertEqual(used, query)
                said = q.split()[0]
                self.assertTrue(reply.startswith(f"이 vCenter({said}) 의 호스트 전체: {line}"), reply)       # said to be all of them (QA of #1251)
                self.assertNotIn(self.NO_VM, reply)

    def test_the_name_the_model_filled_in(self):
        for name in ("ks-vcs9-mgmt", self.OWN):
            with self.subTest(name=name):
                used, reply = self.said(("실행 중인 호스트 버전", name))
                self.assertEqual((used, reply.split(": ", 1)[1]), ("host_builds", "호스트 4대를 표시합니다."))
                self.assertIn(f"이 vCenter({name}) 의 호스트 전체", reply)

    def test_the_address_as_it_is_configured(self):
        for vc_host in ("https://ks-vcs9-mgmt.rainbow.lab:443", "KS-VCS9-MGMT.rainbow.lab", "ks-vcs9-mgmt"):
            with self.subTest(vc_host=vc_host):
                self.assertEqual(self.said("ks-vcs9-mgmt 실행 중인 호스트 버전", vc_host=vc_host), ("host_builds", self.ALL + "호스트 4대를 표시합니다."))

    def test_another_name_is_still_no_vm(self):
        for q, kw in (("bvx-testvm99 실행 중인 호스트 유지보수 모드야?", {}), ("ks-vcs7 실행 중인 호스트 버전", {}), ("ks-vcs9 실행 중인 호스트 버전", {}),
                      ("ks-vcs9-mgmt 실행 중인 호스트 버전", {"vc_host": "vc"}), ("ks-vcs9-mgmt 실행 중인 호스트 버전", {"vc_host": ""})):
            with self.subTest(sentence=q, **kw):
                out = self.ask(q, **kw)
                self.assertEqual(out.get("error"), "not_found")
                self.assertIn(self.NO_VM, out.get("suggested_reply"))

    def test_said_to_be_a_vm_it_is_no_vm(self):
        """QA of #1251 (P2): "ks-vcs9-mgmt VM이 실행 중인 호스트 버전" was every host. The sentence says it is a VM, and none has that name."""
        for q in ("ks-vcs9-mgmt VM이 실행 중인 호스트 버전", "ks-vcs9-mgmt VM 실행 중인 호스트 버전", "ks-vcs9-mgmt 가상머신이 실행 중인 호스트 버전",
                  "ks-vcs9-mgmt 가상 머신 돌고 있는 호스트 유지보수 모드야?", ("VM이 실행 중인 호스트 버전", "ks-vcs9-mgmt")):
            with self.subTest(sentence=q):
                out = self.ask(q)
                self.assertEqual(out.get("error"), "not_found")
                self.assertIn("'ks-vcs9-mgmt' " + self.NO_VM, out.get("suggested_reply"))
        # "VM" after the hosts is what is asked of them.
        used, reply = self.said("ks-vcs9-mgmt 실행 중인 호스트 VM 목록")
        self.assertEqual((used, reply), ("vm_placement", "전체 188대 중 15대를 표시합니다."))

    def test_a_vm_of_that_name_is_the_vm(self):
        """Where vCenter runs in a VM of its own inventory (159), it is that VM's host, as it was."""
        used, reply = self.said("bvx-testvm01 실행 중인 호스트 유지보수 모드야?", vc_host="bvx-testvm01.rainbow.lab")
        self.assertEqual(used, "host_state")
        self.assertIn(f"{VM1} 은(는) {H9} 에 있습니다.", reply)
        self.assertNotIn("호스트 전체", reply)

    def test_the_pointer_and_the_uptime_are_as_they_were(self):
        """One host, and the hosts' bare list: neither is asked again, and the answer is the one it was."""
        self.assertIn(H10, self.said("esx10 호스트 정보", "ks-vcs9-mgmt 의 이 호스트 버전")[1])
        for q in ("ks-vcs9-mgmt 실행 중인 그 호스트 버전", "ks-vcs9-mgmt 실행 중인 호스트 업타임"):
            with self.subTest(sentence=q):
                self.assertIn(self.NO_VM, self.said(q)[1])

    def test_what_is_not_of_the_hosts_is_not_said_to_be(self):
        used, reply = self.said("ks-vcs9-mgmt 실행 중인 호스트 하드웨어")        # the VMs' hardware version, as "호스트 하드웨어" alone is
        self.assertEqual(used, "vm_hardware_version+vm_placement")
        self.assertNotIn("호스트 전체", reply)
        out = self.ask("ks-vcs9-mgmt 실행 중인 호스트 CPU 사용률")               # Operations' question is handed over as it is
        self.assertEqual((out.get("error"), out.get("redirect")), ("not_available_yet", "other_tool"))

    def test_the_line_is_within_the_cap(self):
        for cap in (1000, 1500, 2800):
            for asked in ("IP", "정보", "업링크"):
                with self.subTest(cap=cap, asked=asked):
                    out = self.ask(f"ks-vcs9-mgmt 실행 중인 호스트 {asked}", cap=cap)
                    self.assertTrue(out["headline"].startswith(self.ALL))
                    self.assertLessEqual(wire_len(slim_result(out)), cap)

    def test_the_list_before_goes_on(self):
        """QA of #1251 (P3): an answer asked and thrown away took the list before it out of "나머지 보여줘"."""
        for between in ("ks-vcs9-mgmt 실행 중인 호스트 업타임", "ks-vcs9-mgmt VM이 실행 중인 호스트 버전", "ks-vcs9-mgmt 실행 중인 그 호스트 버전"):
            with self.subTest(between=between):
                self.assertIn("VM 이어서: 전체 188대 중 16~30번째", self.said("VM 목록", between, "나머지 보여줘")[1])
        self.assertIn("16~30번째", self.said("ks-vcs9-mgmt 실행 중인 호스트 VM 목록", "나머지 보여줘")[1])


class TestThisVmIsAsItWas(unittest.TestCase):
    """The admin's QA, second round: "이 VM" goes on through lists, other VMs' tables, failures and other products' answers, as it did."""

    def test_whatever_came_between(self):
        for between in (HOST, "호스트 목록 보여줘", "VM 목록 보여줘", "꺼진 VM 목록", "데이터스토어 목록 보여줘", f"{STORE} 쓰는 VM", "vCenter 알람 있어?", "라이선스 보여줘", "고마워",
                        "esx10 CPU 사용률", "bvx-nothere99 VM 상태", f"bvx-testvm00, {VM2} VM 상태", "가장 메모리 큰 VM", "rainbow-cluster 구성도"):
            for q in ("이 VM 상태", "그 VM 스냅샷", "이 VM 사양"):
                for way in WAYS:
                    self.assertEqual(talk(VM1_PAGE, between, q, **way).get("resolved_name"), VM1, (way, between, q))

    def test_a_pointer_of_another_kind_does_not_take_its_place(self):
        for between in ("이 호스트 상태", "이 호스트 VM 목록", "이 클러스터 상태", "이 데이터스토어 쓰는 VM"):
            for q in ("이 VM 상태", "이 VM 사양", "디스크는?"):
                for way in WAYS:
                    self.assertEqual(talk(VM1_PAGE, between, q, **way).get("resolved_name"), VM1, (way, between, q))
        self.assertEqual(talk(HOST, "이 호스트 상태", "이 VM 상태").get("error"), BACK)
        # "이 VM 사양" is the VM named last, before the one last looked up.
        chat = (VM1_PAGE, HOST, f"{VM2} 알람 있어?", "이 호스트 상태", "이 VM 사양")
        self.assertEqual(talk(*chat).get("resolved_name"), talk(*chat[:3], chat[4]).get("resolved_name"))


class TestThePieces(unittest.TestCase):
    def test_the_kind(self):
        for name, request, kind in (("", "이 호스트 상태", "host"), ("이 호스트", "상태", "host"), ("", "그럼 그 클러스터 구성도", "cluster"),
                                    ("", "해당 데이터스토어 용량", "datastore"), ("", "이VM 상태", ""), ("", "그 장비 상태", ""),
                                    ("", "호스트 상태", ""), ("esx10", "이 호스트 상태", ""), ("", "메모리 큰 VM 5개와 그 호스트", ""),
                                    ("", "VM 이 올라간 호스트", ""), ("", "이 환경 호스트 목록", "")):
            self.assertEqual(pointed(name, request), kind, (name, request))

    def test_the_name_in_its_place(self):
        self.assertEqual(with_name("이 데이터스토어 쓰는 VM", "datastore", "ds-1"), "ds-1 데이터스토어 쓰는 VM")
        self.assertEqual(with_name("방금 그 호스트의 VM", "host", "esx08"), "esx08 호스트의 VM")
        self.assertEqual(with_name("상태 알려줘", "host", "esx08"), "esx08 호스트 상태 알려줘")

    def test_something_beside_it(self):
        for q in ("이 호스트 vmnic2 상태", "이 호스트 상태", "이 호스트의 VM 목록", "이 호스트 ESXi 버전", "이 호스트 NTP 서버", "이 호스트 포트그룹 pg-vlan-101",
                  "이 호스트 vmx-19 VM", "이 호스트 VMware-Tools", "이 호스트 CPU 와 메모리 비교", "이 호스트 상태 말고 하드웨어"):
            self.assertFalse(names_another(q, "host"), q)
        for q in ("이 호스트랑 esx10", "이 호스트 말고", "이 호스트에 ks-web 있어?", "이 호스트 esx10 비교", "this host vs esx10", "이 호스트 외에"):
            self.assertTrue(names_another(q, "host"), q)
        for q, kind, held, another in (("esx08 이 호스트", "host", H8, False), ("esx08 이 호스트", "host", H9, True), ("pg-vlan-101 쓰는 이 호스트 VM", "host", H8, False),
                                       ("pg-vlan-101 과 같은 네트워크", "network", "pg-vlan-103", True), ("vSphere8 이 호스트", "host", H8, False), ("vSAN-ESA 의 이 호스트", "host", H8, False), ("web01 의 그 호스트", "host", H8, True)):
            self.assertIs(names_another(q, kind, held), another, q)

    def test_what_an_answer_shows(self):
        rows = {"vm_placement": "vm", "host_info": "host"}

        def shown(result, request="", said=None):
            return objects_of({"ok": True, **result}, request, "", rows, said or {})
        table = {"_format": "markdown", "table": "| name | host |\n|---|---|\n| a | h1 |\n| b | h1 |"}
        self.assertEqual(shown({"used": {"query": "vm_placement"}, "data": table}), {"vm": {"a", "b"}, "host": {"h1"}})
        cut = {"used": {"query": "vm_placement"}, "data": table, "truncated": True}
        self.assertEqual(len(shown(cut)["host"]), 2)                               # the rows left out may be on another host
        self.assertEqual(shown(dict(cut, resolved_name="h1"))["host"], {"h1"})
        self.assertEqual(shown({}, said={"host": {"esx08", "esx08.lab.local"}}), {"host": {"esx08.lab.local"}})
        self.assertEqual(shown({"data": [{"entity": "h2", "entity_type": "HostSystem"}, {"entity": "v", "entity_type": "VirtualMachine"}]}),
                         {"host": {"h2"}, "vm": {"v"}})
        for nothing in ({"error": "not_found", "resolved_name": "x"}, {"redirect": "other_tool"}, {"headline": "라이선스 3개"}):
            self.assertEqual(shown(nothing), {}, nothing)

    def test_what_is_meant_after_an_answer(self):
        held = {"host": "esx08.lab", "cluster": "c1"}
        table = {"reply": "| 호스트 | CPU |\n|---|---|\n| esx10 | 90% |"}
        for own, result, request, want in (
                (False, table, "CPU 사용률 가장 높은 호스트", {"cluster": "c1"}),                       # another product showed another host
                (False, {"reply": table["reply"].replace("esx10", "esx08")}, "CPU 사용률 가장 높은 호스트", held),
                (False, {"headline": "esx10.lab CPU 90%"}, "CPU 제일 바쁜 곳", {"cluster": "c1"}),
                (False, {"headline": "esx08 CPU 90%"}, "esx08 CPU", held), (False, {"headline": "알림 3건"}, "알림 보여줘", held),
                (False, {"error": "no_match"}, "esx10 상태", {"cluster": "c1"}), (False, {"error": "x"}, "c2-x 클러스터 상태", {}),
                (False, {"error": "x"}, "bvx-1 VM 상태", {}), (False, {"error": "x"}, "pg-2 상태", held),
                (True, {"resolved_name": "c2-x", "headline": "알람 0건"}, "c2-x 알람", {}), (True, {"resolved_name": "c1"}, "c1 알람", held), (False, {"error": "x"}, "bvx-1 상태", {}),
                (True, {"source": "kb"}, "esx10 오류 KB", held), (True, None, "고마워", held),
                (False, {}, "[vm-topology-draw] 토폴로지", held)):
            self.assertEqual(after(held, digest(result, request), own), want, (own, result, request))
        self.assertEqual(after({}, digest(table, ""), False), {})                                 # another's answer gives nothing
        self.assertEqual(after({}, digest(table, ""), True), {"host": "esx10"})
        owned = {"host": "esx08.lab", "of:host": "bvx-1", "cluster": "c1", "of:cluster": "bvx-1"}
        self.assertEqual(after(owned, digest({"error": "x"}, "bvx-1 상태"), False), {})                      # an owner is not the object: as it was
        self.assertEqual(after(owned, digest({"headline": "esx10.lab CPU 90%"}, "CPU"), False), {"cluster": "c1", "of:cluster": "bvx-1"})

    def test_whether_an_answer_is_about_a_name(self):
        self.assertTrue(is_about({"resolved_name": "esx08.lab"}, "esx08.lab"))
        self.assertTrue(is_about({"headline": "esx08: 정상"}, "esx08.lab"))
        self.assertTrue(is_about({"data": [{"name": "a", "datastores": "ds-1, ds-2"}, {"name": "b", "datastores": "ds-1"}]}, "ds-1"))
        self.assertFalse(is_about({"headline": "esx081: 정상", "data": [{"name": "a", "host": "esx08.lab"}, {"name": "b", "host": "h"}]}, "esx08.lab"))

    def test_the_memory(self):
        memory = TurnMemory(mode="global")
        memory.remember("vm-a", "/api/vcenter/vm")
        memory.saw(lambda held: ({"host": "h1", "cluster": "c1"}, ("host", "cluster")))
        memory.remember("vm-b", "/api/vcenter/vm")
        self.assertEqual((memory.recall_seen("host"), memory.recall_seen("cluster"), memory.recall().name), ("h1", "c1", "vm-b"))
        memory.saw(lambda held: ({"cluster": held["cluster"]}, ()))
        self.assertEqual((memory.recall_seen("host"), memory.recall_seen("cluster")), ("", "c1"))
        memory.put_object_back("vm-a", "/api/vcenter/vm", "")
        self.assertEqual((memory.recall().name, memory.recall_seen("cluster")), ("vm-a", "c1"))


if __name__ == "__main__":
    unittest.main()
