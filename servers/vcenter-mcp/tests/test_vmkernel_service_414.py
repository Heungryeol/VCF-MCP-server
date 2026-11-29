"""#414: "ks-mgmt-cl01 클러스터에서 vMotion 트래픽 담당하는 Vmkernel NIC MTU 값 정리해서 보여줘" lost "vMotion 담당".

The long sentence did not reach the VMkernel table, for three reasons that each looked like "the condition dropped":
  - "vmkernel" holds the letters "vm": a cluster, a "VM" and "정리" made the inventory overview (wants_overview);
  - "트래픽" (the word for the service's traffic) sent it to Operations for Networks' flow topic;
  - when it did get there, only the first service word was read ("vMotion 이랑 vSAN" kept vMotion only).
The short "vmotion vmkernel NIC mTU 값 보여줘" worked, so the same question gave two different answers (159, 2026-11-10).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vmkernel_service_414
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp.overview import wants_overview           # noqa: E402
from vcenter_mcp.tools import slim_result                 # noqa: E402
from vcenter_mcp.vim_client import _vmk_refine            # noqa: E402


def ask(svc, question):
    return slim_result(asyncio.run(svc.query(request=question, limit=20)))


def services(out):
    table = (out.get("data") or {}).get("table", "") if isinstance(out.get("data"), dict) else ""
    cols = [c.strip() for c in table.split("\n")[0].strip("|").split("|")]
    at = cols.index("services")
    return [line.strip("|").split("|")[at].strip() for line in table.split("\n")
            if line.startswith("| esx")]


LONG = (
    ("ks-mgmt-cl01 클러스터에서 vMotion 트래픽 담당하는 Vmkernel NIC MTU 값 정리해서 보여줘", {"vMotion"}),
    ("ks-mgmt-cl01 클러스터에서 vMotion 담당하는 Vmkernel NIC MTU 값 정리해서 보여줘", {"vMotion"}),
    ("vMotion 트래픽 담당하는 Vmkernel NIC MTU 값 정리해서 보여줘", {"vMotion"}),
    ("vSAN 트래픽 담당 vmk MTU 보여줘", {"vSAN"}),
    ("관리 트래픽 VMkernel 어댑터 MTU", {"Management"}),
    ("ks-mgmt-cl01 클러스터에서 vSAN 담당하는 VMkernel 어댑터 MTU 정리해서 보여줘", {"vSAN"}),
)


class TestTheServiceInALongSentence(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_only_the_adapters_with_that_service(self):
        for q, want in LONG:
            with self.subTest(q=q):
                out = ask(self.svc, q)
                self.assertNotIn("error", out, out)
                self.assertEqual(set(services(out)), want, services(out))

    def test_the_long_and_the_short_sentence_agree(self):
        short = ask(self.svc, "vmotion vmkernel NIC mTU 값 보여줘")
        long = ask(self.svc, LONG[0][0])
        self.assertEqual(short["data"]["table"], long["data"]["table"])

    def test_two_services_keep_both(self):
        out = ask(self.svc, "vMotion 이랑 vSAN VMkernel MTU 비교")
        self.assertEqual(set(services(out)), {"vMotion", "vSAN"})
        self.assertEqual(len(services(out)), 8)

    def test_a_service_nothing_runs_keeps_the_table(self):
        # unchanged: an unknown service word does not empty the table
        rows = [{"host": "h", "vmk": "vmk0", "services": "Management"}]
        self.assertEqual(_vmk_refine(rows, "FT VMkernel MTU"), rows)


class TestTheInventoryOverviewIsNotAVmkernelQuestion(unittest.TestCase):

    def test_vmkernel_is_not_a_vm(self):
        for q in ("ks-mgmt-cl01 클러스터에서 vMotion 담당하는 Vmkernel NIC MTU 값 정리해서 보여줘",
                  "클러스터 vmk1 정리", "클러스터 vmnic0 과 vMotion 정리"):
            with self.subTest(q=q):
                self.assertFalse(wants_overview(q))

    def test_the_overview_questions_are_still_the_overview(self):
        for q in ("vCenter 전체 규모 알려줘", "호스트 대수, VM 대수, 데이터스토어 여유를 한 장으로 요약해줘",
                  "호스트와 VM 과 클러스터 정리해줘", "인벤토리 한눈에 보여줘"):
            with self.subTest(q=q):
                self.assertTrue(wants_overview(q))


class TestFlowQuestionsStayWithOperations(unittest.TestCase):

    def test_packets_flows_and_topology_are_not_the_vmk_table(self):
        svc = demo_dryrun.build(cap=2800)
        for q in ("vmk 패킷 드롭 보여줘", "VMkernel 트래픽 플로우 분석", "호스트 토폴로지 VMkernel", "vmkernel 통신 경로"):
            with self.subTest(q=q):
                out = ask(svc, q)
                self.assertEqual(out.get("other_tool"), "ops_query", out)


if __name__ == "__main__":
    unittest.main()
