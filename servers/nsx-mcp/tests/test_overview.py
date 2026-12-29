"""NSX at a glance (admin request, 159, 2026-11-02): "NSX edge 클러스터 현황 정보
보여줘" answered with the one-line edge cluster table. The overview route
answers edge clusters and nodes, Tier-0/Tier-1 with their HA mode, ten
segments and an alarm count in one call -- which sentences reach it and which
stay with their own route, the tables, the chips, a failed read, and the cut
order under the cap.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_overview
"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp.query import NsxQuery                        # noqa: E402
from nsx_mcp.routes import ha_label, match_route          # noqa: E402
from nsx_mcp.shape import wire_len                        # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402


def ask(svc, question, **kw):
    return slim_result(asyncio.run(svc.query(request=question, limit=15, **kw)))


def refusing(suffixes):
    """A FakeNsx.send that answers 403 for paths ending in any of `suffixes`."""
    real = demo_dryrun.FakeNsx.send

    async def send(this, prepared):
        path = prepared.url.split("?")[0]
        if any(path.endswith(s) for s in suffixes):
            return 403, {"error_code": 403, "error_message": "Forbidden"}, {}
        return await real(this, prepared)
    return real, send


class TestWhichSentences(unittest.TestCase):

    def test_an_overview_sentence_reaches_the_route(self):
        for q in ("NSX edge 클러스터 현황 정보 보여줘", "NSX 현황 보여줘", "NSX 전체 구성 요약", "NSX overview",
                  "엣지 클러스터 현황", "NSX 구성 정보 알려줘", "NSX 전체 현황 알려줘"):
            with self.subTest(q=q):
                self.assertEqual(getattr(match_route(q), "key", None), "nsx_overview", q)

    def test_the_other_routes_keep_their_own_sentences(self):
        for q, key in (("엣지 클러스터 목록 보여줘", "edge_clusters"), ("엣지 클러스터 보여줘", "edge_clusters"),
                       # QA F5/F7 on the first cut:
                       ("NSX 호스트 현황", "transport_nodes"), ("NSX 노드 현황", "transport_nodes"),
                       ("NSX 상태정보", "cluster_status"), ("NSX 상태 정보", "cluster_status"), ("NSX 상태 요약", "cluster_status"),
                       ("nsx 이슈 현황", "alarms"), ("NSX 전체 이슈", "alarms"), ("NSX 문제 있어?", "alarms"),
                       ("edge-cluster-01 엣지 클러스터 현황 보여줘", "edge_clusters"),
                       ("NSX 전체 VM", None), ("NSX VM 현황", None), ("NSX 전체 트래픽", None), ("nsx 전체 스냅샷", None),
                       ("NSX 알람 보여줘", "alarms"), ("전체 알람 보여줘", "alarms"), ("NSX 전체 알람", "alarms"),
                       ("세그먼트 목록 보여줘", "segments"), ("NSX 네트워크 토폴로지 보여줘", "topology"),
                       ("VCF 인프라 전체 네트워크 토폴로지 보여줘", "topology"),
                       ("NSX edge 상태 정보 보여줘", "transport_nodes"), ("엣지 노드 상태 보여줘", "transport_nodes"),
                       ("NSX 매니저 클러스터 상태 알려줘", "cluster_status"), ("NSX 버전 알려줘", "cluster_status"),
                       ("NSX 라이선스 전체 보여줘", "licenses"), ("게이트웨이 목록 전부 보여줘", "gateways"),
                       ("edge-cluster-01 엣지 클러스터 멤버 노드 보여줘", "edge_cluster_members")):
            with self.subTest(q=q):
                self.assertEqual(getattr(match_route(q), "key", None), key, q)

    def test_every_chip_is_a_sentence_its_own_route_takes(self):
        for q, key in zip(NsxQuery.OVERVIEW_NEXT, ("transport_nodes", "topology", "alarms", "tier0s", "tier1s", "segments")):
            with self.subTest(q=q):
                self.assertEqual(match_route(q).key, key, q)


class TestTheAnswer(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build(2800)
        self.out = ask(self.svc, "NSX edge 클러스터 현황 정보 보여줘")

    def test_the_four_tables_and_the_alarm_line(self):
        out = self.out
        self.assertEqual(out["used"]["query"], "nsx_overview")
        reply = out["reply"]
        self.assertIn("### 엣지 클러스터\n| name | members | deployment_type |\n|---|---|---|\n| edge-cluster-01 | 2 | VIRTUAL_MACHINE |", reply)
        # The segment table carries the subnet (admin, 11-02 15:20).
        self.assertIn("| name | gateway | subnet | type |", reply)
        self.assertIn("### 엣지 노드\n| name | state | maintenance | cluster |", reply)
        self.assertIn("| edge-01 | success |  | edge-cluster-01 |", reply)
        self.assertIn("| t0-mgmt | Active/Standby | edge-cluster-01 | NON_PREEMPTIVE |", reply)
        self.assertIn("### Tier-1 게이트웨이\n| name | ha_mode | tier0 |", reply)
        self.assertIn("| t1-prod | Active/Standby | t0-mgmt |", reply)
        self.assertIn("### 세그먼트 (10/19 표시)", reply)
        # VPC transit gateways and VPCs (admin, 11-02 15:21), between Tier-1 and the segments.
        self.assertIn("### VPC 전송 게이트웨이(Transit Gateway)\n| name | transit_subnets | default | tier0 |", reply)
        self.assertIn("| default-tgw | 100.64.0.0/16 | 예 | t0-mgmt |", reply)          # through its attachment
        self.assertIn("### VPC\n| name | transit_gateway | private_ips | ip_type |", reply)
        self.assertIn("| vmware-system-supervisor-services-vpc | default-tgw | 172.16.0.0/16 | IPV4 |", reply)   # through its attachment's profile
        self.assertLess(reply.index("### Tier-1"), reply.index("### VPC 전송"))
        self.assertLess(reply.index("### VPC\n"), reply.index("### 세그먼트"))
        self.assertIn("전송 게이트웨이 1, VPC 1", out["headline"])
        self.assertIn("| seg-web | t1-prod | 10.1.0.0/24 | 오버레이 |", reply)
        self.assertNotIn("seg-vlan100", reply)                      # the 19th segment is on the next page
        self.assertIn("### 알람\n알람 OPEN 2건 (CRITICAL 1, MEDIUM 1) — 표는 \"NSX 알람 보여줘\" 로.", reply)
        self.assertNotIn("```mermaid", reply)                       # the chart is a chip, not the body
        self.assertEqual(out["data"], [])

    def test_the_headline_says_the_ha_mode_and_the_cut(self):
        self.assertEqual(self.out["headline"], "NSX 현황 — 엣지 클러스터 1, 엣지 노드 2, Tier-0 1 [Active/Standby 1], Tier-1 3, 전송 게이트웨이 1, VPC 1, "
                                               "세그먼트 19 · 알람 OPEN 2건 (CRITICAL 1, MEDIUM 1). 표는 세그먼트 10/19 표시 — "
                                               "나머지는 아래 질문으로.")

    def test_the_chips(self):
        self.assertEqual(self.out["next"], NsxQuery.OVERVIEW_NEXT)
        self.assertLessEqual(wire_len(self.out), 2800)

    def test_the_rest_pages_the_segments_on(self):
        rest = ask(self.svc, "나머지 보여줘")
        self.assertEqual(rest["headline"], "세그먼트 이어서: 전체 19개 중 11~19번째를 표시합니다.")
        self.assertIn("| seg-vlan100 |  | VLAN |", rest["data"]["table"])

    def test_active_active_is_said_in_words(self):
        self.assertEqual(ha_label("ACTIVE_ACTIVE"), "Active/Active")
        self.assertEqual(ha_label("ACTIVE_STANDBY"), "Active/Standby")
        self.assertEqual(ha_label(None), "")
        self.assertEqual(ha_label("SOMETHING_NEW"), "SOMETHING_NEW")    # shown as sent, not guessed
        saved = [dict(g) for g in demo_dryrun.T0]
        try:
            demo_dryrun.T0[0]["ha_mode"] = "ACTIVE_ACTIVE"
            out = ask(demo_dryrun.build(2800), "NSX 현황 보여줘")
        finally:
            demo_dryrun.T0[:] = saved
        self.assertIn("Tier-0 1 [Active/Active 1]", out["headline"])
        self.assertIn("| t0-mgmt | Active/Active | edge-cluster-01 |", out["reply"])

    def test_acknowledged_alarms_are_counted_apart(self):
        saved = [dict(a) for a in demo_dryrun.ALARMS]
        try:
            demo_dryrun.ALARMS[1]["status"] = "ACKNOWLEDGED"
            out = ask(demo_dryrun.build(2800), "NSX 현황 보여줘")
        finally:
            demo_dryrun.ALARMS[:] = saved
        self.assertIn("알람 OPEN 1건 (CRITICAL 1) · 확인됨(ACKNOWLEDGED) 1건", out["reply"])

    def test_a_login_failure_ends_the_answer_at_the_first_read(self):
        # Six "읽지 못함 (HTTP 0)" sections under ok:true, six timeouts long (QA F3).
        fake = demo_dryrun.FakeNsx
        real = fake.send
        calls = []

        async def refused(this, prepared):
            calls.append(prepared.url)
            raise RuntimeError("session login failed: HTTP 403")
        fake.send = refused
        try:
            out = ask(demo_dryrun.build(2800), "NSX 현황 보여줘")
        finally:
            fake.send = real
        self.assertEqual(out.get("error"), "nsx_auth_failed", out)
        self.assertIn("suggested_reply", out)
        self.assertNotIn("reply", out)
        self.assertEqual(len(calls), 1)

    def test_a_failed_read_leaves_its_section_and_the_others_answer(self):
        real, send = refusing(("/infra/segments", "/api/v1/alarms"))
        demo_dryrun.FakeNsx.send = send
        try:
            out = ask(demo_dryrun.build(2800), "NSX 현황 보여줘")
        finally:
            demo_dryrun.FakeNsx.send = real
        self.assertIn("### 세그먼트\n읽지 못함 (HTTP 403)", out["reply"])
        self.assertIn("### 알람\n알람 읽지 못함 (HTTP 403)", out["reply"])
        self.assertIn("| t0-mgmt | Active/Standby |", out["reply"])
        self.assertIn("세그먼트 읽지 못함 (HTTP 403) · 알람 읽지 못함 (HTTP 403)", out["headline"])
        self.assertNotIn("세그먼트 0", out["headline"])
        self.assertFalse(out.get("error"))


class TestTheCap(unittest.TestCase):
    """A lab too big for the cap: 30 Tier-1, 8 edges, 19 segments."""

    def _big(self):
        saved = (demo_dryrun.T1[:], demo_dryrun.NODES[:], demo_dryrun.EDGE_CLUSTERS[:])
        demo_dryrun.T1[:] = [dict(demo_dryrun.T1[0], id=f"t1-{i:02d}", display_name=f"t1-tenant-{i:02d}") for i in range(30)]
        demo_dryrun.NODES[:] = [n for n in saved[1] if n["id"].startswith("tn-esx")] + [
            {"id": f"tn-edge{i}", "display_name": f"edge-{i:02d}",
             "node_deployment_info": {"resource_type": "EdgeNode", "ip_addresses": [f"192.168.110.{20 + i}"]}}
            for i in range(1, 9)]
        demo_dryrun.STATES[:] = [{"transport_node_id": n["id"], "state": "success", "maintenance_mode_state": "DISABLED"}
                                 for n in demo_dryrun.NODES]
        return saved

    def _restore(self, saved):
        demo_dryrun.T1[:], demo_dryrun.NODES[:], demo_dryrun.EDGE_CLUSTERS[:] = saved
        demo_dryrun.STATES[:] = [{"transport_node_id": n["id"], "state": "success", "maintenance_mode_state": "DISABLED"}
                                 for n in demo_dryrun.NODES]
        demo_dryrun.STATES[1]["state"] = "failed"

    @staticmethod
    def _shown(reply):
        """{section: (shown, total)} for every section that says "(n/m 표시)"."""
        return {m.group(1): (int(m.group(2)), int(m.group(3)))
                for m in re.finditer(r"### (\S+)[^\n]*?\((\d+)/(\d+) 표시\)", reply)}

    def test_segments_go_first_then_tier1_then_edge_nodes_and_the_alarm_line_stays(self):
        saved = self._big()
        try:
            answers = {cap: ask(demo_dryrun.build(cap), "NSX 현황 보여줘") for cap in (2800, 2000, 1500, 1000)}
        finally:
            self._restore(saved)
        for cap, out in answers.items():
            with self.subTest(cap=cap):
                self.assertLessEqual(wire_len(out), cap)
                shown = self._shown(out["reply"])
                segs = shown.get("세그먼트", (10, 19))[0]
                t1 = shown.get("Tier-1", (30, 30))[0]
                edges = shown.get("엣지", (8, 8))[0]
                # The admin's order: segments (10, 5, 3) before any Tier-1 row goes,
                # Tier-1 before any edge node row, and segments to 0 only last.
                if t1 < 30:
                    self.assertLessEqual(segs, 3, (cap, shown))
                if edges < 8:
                    self.assertEqual(t1, 0, (cap, shown))
                if segs == 0:
                    self.assertEqual((t1, edges), (0, 0), (cap, shown))
                if cap >= 1500:
                    self.assertIn("| t0-mgmt | Active/Standby |", out["reply"])      # Tier-0 goes last of all
                self.assertIn("알람 OPEN 2건 (CRITICAL 1, MEDIUM 1)", out["reply"])  # the alarm line never goes
                for title, (n, m) in shown.items():
                    self.assertIn(f"{n}/{m}", out["headline"], (cap, title))
        # 30 Tier-1 push the full answer over 2,800: segments are the first to go.
        self.assertIn("세그먼트", self._shown(answers[2800]["reply"]))
        self.assertLess(self._shown(answers[2800]["reply"])["세그먼트"][0], 10)
        self.assertEqual(self._shown(answers[1500]["reply"]).get("Tier-1"), (0, 30))
        self.assertIn("### Tier-1 게이트웨이 (0/30 표시)\n(표 생략: 30개 — 아래 질문으로)", answers[1500]["reply"])
        # 1,000 is below even the empty sections: the headline and the alarm line alone (QA F4).
        self.assertEqual(answers[1000]["reply"], "### 알람\n알람 OPEN 2건 (CRITICAL 1, MEDIUM 1) — 표는 \"NSX 알람 보여줘\" 로.")
        self.assertIn("표는 응답 상한을 넘어 생략", answers[1000]["headline"])

    def test_the_rest_continues_from_the_segment_shown_last(self):
        # Cut to 5 or 3 for the cap, "나머지 보여줘" still began at the 11th (QA F1).
        saved = self._big()
        try:
            svc = demo_dryrun.build(2800)
            first = ask(svc, "NSX 현황 보여줘")
            shown = self._shown(first["reply"])["세그먼트"][0]
            rest = ask(svc, "나머지 보여줘")
        finally:
            self._restore(saved)
        self.assertIn(shown, (5, 3))
        self.assertEqual(rest["headline"], f"세그먼트 이어서: 전체 19개 중 {shown + 1}~{min(shown + 15, 19)}번째를 표시합니다.")
        self.assertIn(f"| {demo_dryrun.SEGMENTS[shown]['display_name']} |", rest["data"]["table"])

    def test_many_edge_clusters_and_tier0s_still_fit(self):
        # 12 edge clusters and 8 Tier-0 came to 1,876 at a 1,000 cap (QA F4).
        saved = (demo_dryrun.EDGE_CLUSTERS[:], demo_dryrun.T0[:])
        try:
            demo_dryrun.EDGE_CLUSTERS[:] = [dict(saved[0][0], id=f"ec-{i}", display_name=f"edge-cluster-{i:02d}") for i in range(12)]
            demo_dryrun.T0[:] = [dict(saved[1][0], id=f"t0-{i}", display_name=f"t0-gw-{i:02d}", path=f"/infra/tier-0s/t0-{i}")
                                 for i in range(8)]
            at_1000 = ask(demo_dryrun.build(1000), "NSX 현황 보여줘")
            at_1400 = ask(demo_dryrun.build(1400), "NSX 현황 보여줘")
        finally:
            demo_dryrun.EDGE_CLUSTERS[:], demo_dryrun.T0[:] = saved
        self.assertLessEqual(wire_len(at_1000), 1000)
        self.assertLessEqual(wire_len(at_1400), 1400)
        shown = self._shown(at_1400["reply"])
        self.assertIn(shown.get("Tier-0", (8, 8))[0], (8, 5, 3, 0))
        self.assertIn(shown.get("엣지", (12, 12))[0], (12, 5, 3, 0))
        self.assertIn("알람 OPEN 2건", at_1000["reply"])

    def test_more_tier0s_than_are_read_are_counted_not_hidden(self):
        # Ten Tier-0, eight read: "Tier-0 8" was false (QA F2).
        saved = demo_dryrun.T0[:]
        try:
            demo_dryrun.T0[:] = [dict(saved[0], id=f"t0-{i}", display_name=f"t0-gw-{i:02d}", path=f"/infra/tier-0s/t0-{i}")
                                 for i in range(10)]
            out = ask(demo_dryrun.build(2800), "NSX 현황 보여줘")
        finally:
            demo_dryrun.T0[:] = saved
        self.assertIn("Tier-0 10 [Active/Standby 8]", out["headline"])
        self.assertIn("### Tier-0 게이트웨이 (8/10 표시)", out["reply"])
        self.assertIn("Tier-0 게이트웨이 8/10", out["headline"])


class TestTheHeadlineCountsEdgeNodeState(unittest.TestCase):
    """QA 2026-11-03: with an edge node in state "failed", the headline said "엣지 노드 2" and the only
    table that said otherwise was cut for the cap. At 1,000 -- the demo server's value -- every table
    goes and the answer is the headline plus the alarm line, so an operator read a healthy fabric off a
    broken one. The headline already counted alarms; node state belongs there too (rule 1)."""

    def _hurt(self, state="failed", held="ENABLED"):
        """tn-edge1 in `state`, tn-edge2 in maintenance. Returns the STATES to put back."""
        saved = [dict(x) for x in demo_dryrun.STATES]
        for st in demo_dryrun.STATES:
            if st["transport_node_id"] == "tn-edge1":
                st["state"] = state
            if st["transport_node_id"] == "tn-edge2":
                st["maintenance_mode_state"] = held
        return saved

    def _restore(self, saved):
        demo_dryrun.STATES[:] = saved

    def test_a_failed_edge_node_is_in_the_headline_at_every_cap(self):
        saved = self._hurt()
        try:
            answers = {cap: ask(demo_dryrun.build(cap), "NSX 현황") for cap in (2800, 1500, 1000)}
        finally:
            self._restore(saved)
        for cap, out in answers.items():
            with self.subTest(cap=cap):
                self.assertIn("엣지 노드 2 (failed 1, 유지보수 1)", out["headline"])
                self.assertLessEqual(wire_len(out), cap)

    def test_at_the_demo_cap_the_table_is_gone_and_the_headline_still_says_it(self):
        """The case that made this a defect: nothing but the headline and the alarm line survive."""
        saved = self._hurt()
        try:
            out = ask(demo_dryrun.build(1000), "NSX 현황")
        finally:
            self._restore(saved)
        self.assertNotIn("### 엣지 노드\n|", out["reply"])     # the table that carried it is cut
        self.assertIn("failed 1", out["headline"])

    def test_a_state_that_could_not_be_read_is_not_fine(self):
        """A node with no state row prints "-" in the table; the headline must not call that healthy."""
        saved = [dict(x) for x in demo_dryrun.STATES]
        try:
            demo_dryrun.STATES[:] = [x for x in demo_dryrun.STATES if x["transport_node_id"] != "tn-edge1"]
            out = ask(demo_dryrun.build(2800), "NSX 현황")
        finally:
            self._restore(saved)
        self.assertIn("엣지 노드 2 (상태 미확인 1)", out["headline"])

    def test_a_healthy_fleet_adds_nothing(self):
        """Every edge node success and none in maintenance: the headline is as it was."""
        out = ask(demo_dryrun.build(2800), "NSX 현황")
        self.assertIn("엣지 노드 2,", out["headline"])
        for word in ("failed", "유지보수", "상태 미확인"):
            self.assertNotIn(word, out["headline"].split("·")[0])

    def test_a_host_node_failure_is_not_counted_as_an_edge_node(self):
        """demo_dryrun has tn-esx10 in state "failed" -- a HostNode. The edge node line is about
        edge nodes, and saying "failed 1" for a host would be a different wrong answer."""
        out = ask(demo_dryrun.build(2800), "NSX 현황")
        self.assertIn("엣지 노드 2,", out["headline"])


if __name__ == "__main__":
    unittest.main()
