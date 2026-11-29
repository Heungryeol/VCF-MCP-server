"""158 Open WebUI 2026-11-04 04:01 (dev-b-agent, Ops 단독): "NSX edge 클러스터 현황 정보 보여줘" 가
error:no_match ("matched Cluster Configuration|WM Configuration|Workload Network|Edge Cluster but Operations
holds no value for ClusterComputeResource") 로 나갔다 -- VKS 의 "Edge Cluster" 속성에 걸린 것이다. NSX 전용
객체(edge 클러스터·노드, tier-0/1, 전송 영역, 분산 방화벽)의 상태는 Operations 에 없고 NSX 소관이다. 게이트웨이는
owner 가 "nsx" 로 시작하면 nsx_query 로 넘긴다(handover.owner_tool).
An Ops-only agent answered "NSX edge 클러스터 현황" with no_match from a VKS property; NSX-only objects are
NSX's, and the gateway hands an owner starting with "nsx" to nsx_query.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_nsx_object_gate
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp.topics import unsupported_topic          # noqa: E402

from test_smoke import service                             # noqa: E402


class TestNsxObjectsAreHandedToNsx(unittest.TestCase):
    def test_an_nsx_edge_cluster_question_names_nsx_as_the_owner_without_calling_anything(self):
        for q in ("NSX edge 클러스터 현황 정보 보여줘",
                  "엣지 클러스터 상태 알려줘",
                  "NSX edge node 목록",
                  "tier-0 게이트웨이 상태",
                  "edge-cluster 상태",
                  "NSX엣지클러스터 목록",
                  "NSX-Edge 클러스터 상태",
                  "nsx-edge cluster 상태",
                  "T0 게이트웨이 BGP 상태",
                  "티어0 게이트웨이 상태",
                  "T0 라우터 상태",
                  "분산 방화벽 상태"):
            with self.subTest(q):
                svc = service([])
                out = asyncio.run(svc.query(request=q))
                self.assertEqual(out.get("error"), "not_available_yet", out)
                self.assertEqual(out["topic"], "nsx_objects", out)
                self.assertTrue(out["owner"].lower().startswith("nsx"), out)   # gateway: owner_tool -> nsx_query
                # Operations may hold edge/transport nodes through the NSX adapter: never "0건" (QA 11-04).
                self.assertIn("NSX 객체 상태는 NSX 에서", out["suggested_reply"])
                self.assertNotIn("0건", out["suggested_reply"])
                self.assertEqual(svc.client.sent, [])

    def test_nsx_things_operations_does_hold_still_pass_the_gate(self):
        # NSX Manager backup time, version and certificates are Operations data (2026-10-08 질문 16);
        # "edge-ha-01" is a VM name, not an edge cluster.
        for q in ("관리 컴포넌트(vCenter, NSX Manager, VCF Operations)의 마지막 백업 성공 시각은?",
                  "NSX Manager 버전",
                  "NSX 인증서 만료일",
                  "edge-ha-01 관계 보여줘",
                  "edge-ha-01 VM 의 지난 24시간 메모리 추이"):
            with self.subTest(q):
                self.assertIsNone(unsupported_topic(q))

    def test_an_operations_alert_named_after_an_nsx_object_stays_here(self):
        # QA 11-04 (high): "Tier0 Gateway Failover", "Edge Tunnels Down" are alert definitions the NSX adapter raises
        # in Operations (kb_links.json); their history and KB live only in Operations.
        for q in ("Tier0 Gateway Failover 알림 발생한 거 있어?",
                  "Tier0 Gateway Failover 알림 상세",
                  "edge 클러스터 관련 알람 있어?",
                  "Edge Cluster 경고 목록"):
            with self.subTest(q):
                self.assertIsNone(unsupported_topic(q))

    def test_a_name_that_contains_tier1_or_edge_node_is_a_vm_not_an_nsx_object(self):
        # QA 11-04 (medium): 3-tier demo VMs (tier1-web01), edge VMs (nsx-edge-node-01) and DFW test VMs are
        # VirtualMachine metric questions; "acknowledge cluster" contains "edge cluster" after stripping.
        for q in ("tier1-web01 CPU 사용률",
                  "tier1 web 서버 CPU top3",
                  "tier 1 VM들 CPU 사용률",
                  "vSAN tier 1 스토리지",
                  "nsx-edge-node-01 VM CPU 추이",
                  "dfw-test-vm 메모리 사용률",
                  "frontier1 VM 상태",
                  "acknowledge cluster alerts"):
            with self.subTest(q):
                self.assertIsNone(unsupported_topic(q))


if __name__ == "__main__":
    unittest.main()
