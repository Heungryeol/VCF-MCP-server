"""Issue #765 row N-24: "NSX 상태가 어때?" and "BFD/TEP 터널 상태" answered without reading anything.

On main "NSX 상태가 어때?" was the manager cluster table alone, "NSX 괜찮아?" a document miss, "NSX 정상이야?" / "nsx health" /
"NSX 헬스 체크" no_match, and "BFD 터널 상태" / "TEP 터널 상태" / "BFD/TEP 터널 상태" the troubleshooting article KB 379112
(or the manual's p.3956) with nothing read. Two new answers, each behind an allow-list in the shape of #811's edge_ntp:

- nsx_health (routes.nsx_health_lookup): NSX + a state/health word or a fine-word + asking words, nothing else. One summary
  from the reads the product already makes -- GET /api/v1/cluster/status (+ /node/version), /transport-nodes and
  /transport-nodes/state (hosts and Edges apart), /alarms -- each part with its source; an unread part is "확인 못 함" with
  its reason and the headline never says "모두 정상" then.
- nsx_tunnels (routes.tunnel_status_lookup): the tunnel word + BFD/TEP + a state word, or "다운된 거 있어?". One paged
  GET /api/v1/transport-zones/transport-node-status (TransportNodeStatus.tunnel_status, specs/nsx_api.json 9.1.1.0 --
  not seen on a lab yet), one row per node, DOWN first; a table cut to the cap offers no continuation.

Pinned here: those sentences and their answers; main's match_route key for the neighbours (how-to, cause, names, a second
topic, actions, English), which the gateway's nsx_sweep_key / nsx_asks_vm_pair / nsx_asks_backup_setting read too; a `name`
call is main's route.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_ga4_765
"""
from __future__ import annotations

import asyncio
import copy
import os
import sys
import unittest

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                                             # noqa: E402
from nsx_mcp.config import Config                                              # noqa: E402
from nsx_mcp.routes import match_route                                         # noqa: E402
from nsx_mcp.spec_index import ApiIndex                                        # noqa: E402
from nsx_mcp.tools import ToolService, slim_result, wire_len                   # noqa: E402

M = "/api/v1"
STATUS = f"{M}/transport-zones/transport-node-status"
REFUSED = (403, {"error_code": 403, "error_message": "Forbidden"})
TIMEOUT = "timeout"
CONNECTION_REFUSED = "refused"


class Nsx(demo_dryrun.FakeNsx):
    """The demo manager with some paths answered from `answers` (path -> (status, body) or TIMEOUT)."""

    def __init__(self, answers=None):
        super().__init__()
        self.answers = answers or {}

    async def send(self, prepared):
        path = prepared.url.split("https://nsx", 1)[1].split("?")[0]
        if path in self.answers:
            self.calls.append(path)
            if self.answers[path] == TIMEOUT:
                raise httpx.ReadTimeout("read timed out")
            if self.answers[path] == CONNECTION_REFUSED:
                raise httpx.ConnectError("[Errno 111] Connection refused")
            status, body = self.answers[path]
            return status, body, {}
        return await super().send(prepared)


def config(cap=2800):
    return Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=cap, lean_tools=True,
                  read_only=True, spec_source="/nonexistent")


def ask(question, fake=None, name="", svc=None, cap=2800):
    svc = svc or ToolService(config(cap), ApiIndex(), fake or Nsx())
    kwargs = {"name": name} if name else {}
    return slim_result(asyncio.run(svc.query(request=question, limit=15, **kwargs)))


def paged(rows):
    return (200, {"results": rows, "result_count": len(rows)})


def fine_lab():
    """The demo lab with every node configured and no alarm open."""
    states = [dict(s, state="success") for s in demo_dryrun.STATES]
    return {f"{M}/transport-nodes/state": paged(states), f"{M}/alarms": paged([])}


HEALTH = (
    "NSX 상태가 어때?", "NSX 상태 어때", "NSX 상태 알려줘", "NSX 괜찮아?", "NSX 정상이야?", "nsx health", "NSX 헬스 체크",
    "NSX 상태", "NSX 상태는 어때?", "NSX의 상태 어때", "NSX 상태 보여줘", "NSX 상태 확인해줘", "NSX 헬스 상태",
    "NSX 헬스체크 해줘", "nsx 괜찮나요?", "NSX 정상인가요?", "NSX 괜찮은지 알려줘", "지금 NSX 상태 어때?", "NSX 상태 괜찮아?",
    "nsx status", "show nsx health", "check nsx health", "is nsx healthy?", "is nsx ok?", "NSX health check",
)
TUNNELS = (
    "BFD 터널 상태", "TEP 터널 상태", "터널 상태 보여줘", "BFD/TEP 터널 상태", "NSX 터널 다운된 거 있어?", "TEP 터널 상태 보여줘",
    "BFD 터널 상태 알려줘", "NSX 터널 상태 어때?", "터널 상태", "다운된 터널 있어?", "BFD 터널 다운된 거 있어?",
    "TEP 터널 다운 있어?", "bfd tunnel status", "tep tunnel status", "show tunnel status", "tunnels down?", "GENEVE 터널 상태",
)

# main's match_route key for each (None = no route): the neighbours of the two allow-lists. The gateway reads match_route
# for nsx_sweep_key / nsx_asks_vm_pair / nsx_asks_backup_setting, so these keys are what it sees as well.
MAINS_ROUTE = {
    'NSX 전체 상태 어때?': 'nsx_overview',
    'NSX 상태 요약해줘': 'cluster_status',
    'NSX 상태 요약': 'cluster_status',
    'NSX 상태정보 보여줘': 'cluster_status',
    'how is nsx': None,
    'NSX 상태 점검 방법': 'cluster_status',
    'NSX 상태 확인 방법': 'cluster_status',
    'NSX 상태 어떻게 확인해?': 'cluster_status',
    'NSX 상태 확인하는 법': 'cluster_status',
    'NSX 헬스 체크 방법': None,
    'NSX 상태가 이상해': 'cluster_status',
    'NSX 상태가 왜 이래?': 'cluster_status',
    'NSX 상태 안 좋은 원인': 'cluster_status',
    'NSX 상태 이상 원인 분석해줘': 'cluster_status',
    'NSX 상태 DEGRADED 원인': 'cluster_status',
    'NSX 상태가 DOWN 이야': 'cluster_status',
    'NSX Manager 상태 어때?': 'cluster_status',
    'NSX 매니저 상태 알려줘': 'cluster_status',
    'NSX Manager 클러스터 상태': 'cluster_status',
    'NSX 클러스터 상태 어때?': 'cluster_status',
    'NSX 엣지 상태 어때?': 'transport_nodes',
    'NSX Edge 상태 알려줘': 'transport_nodes',
    '엣지 노드 상태 보여줘': 'transport_nodes',
    'NSX 호스트 상태 어때?': 'transport_nodes',
    '트랜스포트 노드 상태': 'transport_nodes',
    '트랜스포트 노드 상태 괜찮아?': 'transport_nodes',
    'NSX 알람 보여줘': 'alarms',
    'NSX 알람 상태 어때?': 'alarms',
    'NSX 상태와 알람 보여줘': 'alarms',
    'NSX 상태랑 알람 알려줘': 'alarms',
    'NSX 상태 및 라이선스': 'licenses',
    'NSX 상태 그리고 버전': 'cluster_status',
    'NSX 버전 알려줘': 'cluster_status',
    'NSX 상태 변경해줘': 'cluster_status',
    'NSX 상태 재시작해줘': 'cluster_status',
    'NSX 서비스 상태 어때?': None,
    'NSX 백업 상태 어때?': 'nsx_backup',
    'NSX NTP 상태 어때?': 'nsx_ntp',
    'NSX 라이선스 상태': 'licenses',
    'NSX 인증서 상태 괜찮아?': None,
    'NSX LB 상태 어때?': 'lb_config',
    'NSX 로드밸런서 상태 괜찮아?': 'lb_config',
    'NSX BGP 상태 어때?': 'bgp_neighbors',
    'NSX DFW 상태': 'security_policies',
    'NSX 세그먼트 상태 어때?': 'segments',
    'NSX Tier-0 상태 어때?': 'tier0s',
    'ks-nsx9-mgr 상태 어때?': None,
    'ks-nsx9-mgr 괜찮아?': None,
    'edge-01 상태 어때?': None,
    'esx10 NSX 상태 어때?': 'cluster_status',
    'NSX 2 상태': None,
    'NSX 9.1 상태 어때?': None,
    'NSX 상태 10분 전': 'cluster_status',
    '어제 NSX 상태 어땠어?': 'cluster_status',
    'NSX 상태 이력': 'cluster_status',
    'NSX 상태 변화 보여줘': 'cluster_status',
    'NSX 상태 대시보드': 'cluster_status',
    'NSX 상태 리포트 만들어줘': 'cluster_status',
    'NSX health check script': None,
    'NSX health check 방법': None,
    'nsx health status api': None,
    'nsx health of edge nodes': 'edge_status',
    'vCenter 상태 어때?': None,
    'vSAN 상태 괜찮아?': None,
    'VCF 상태 어때?': None,
    '인프라 상태 어때?': None,
    '전체 상태 어때?': None,
    '상태 어때?': None,
    '괜찮아?': None,
    '정상이야?': None,
    'BFD 상태': None,
    'TEP 상태': None,
    'TEP 상태 보여줘': None,
    'BFD 세션 상태': None,
    'BGP BFD 상태': 'bgp_neighbors',
    'BFD 터널 다운 해결 방법': None,
    'TEP 터널 장애 원인': 'alarms',
    'BFD 터널 다운 원인': None,
    'TEP 터널 다운됐어': None,
    '터널이 안 떠': None,
    '엣지와 호스트 사이 터널이 안 떠': None,
    'BFD 터널 상태 확인 방법': None,
    'TEP 터널 상태 확인하는 법': None,
    '터널 상태 어떻게 봐?': None,
    'TEP 터널 상태 API': None,
    'BFD 터널 down 트러블슈팅': None,
    '터널 다운 알람': 'alarms',
    '터널 알람 보여줘': 'alarms',
    'edge-01 터널 상태': None,
    'esx10 터널 상태': None,
    'esx10.rainbow.lab 의 TEP 터널 상태': None,
    '엣지 터널 상태': None,
    '호스트 터널 상태': None,
    'Edge 노드 터널 상태 보여줘': 'transport_nodes',
    'TEP 터널 목록': None,
    'TEP IP 목록': None,
    'TEP 풀 보여줘': None,
    'TEP 터널 MTU': None,
    '터널 상태와 알람': 'alarms',
    'TEP 터널 상태랑 BGP 상태': 'bgp_neighbors',
    '터널 상태 그리고 엣지 상태': 'transport_nodes',
    '터널 latency 보여줘': None,
    '터널 상태 재시작해줘': None,
    'BFD 터널 상태 변경': None,
    'VPN 터널 상태': None,
    'IPsec 터널 상태 보여줘': None,
    'IPsec VPN 터널 다운': None,
    '터널 2개 다운': None,
    'BFD 터널 상태 kb': None,
    'TEP 터널 상태 문서': None,
    'KB 379112 보여줘': None,
    'NSX 터널 다운 문서': None,
    'NSX 상태 문서': 'cluster_status',
    'NSX 상태 관련 KB': 'cluster_status',
    'NSX Edge 노드 OS 버전 보여줘': 'node_os',
    'NSX Edge 노드 비밀번호 정책 보여줘': 'node_password_policy',
    'sc-fill01 VM 과 sc-mig01 VM 통신 상태': 'dfw_between',
    'NSX 백업 상태': 'nsx_backup',
    'NSX 매니저 백업 상태 어때?': 'nsx_backup',
    'NSX LB 상태 보여줘': 'lb_config',
    'NSX LB 세션테이블 보여줘': 'lb_config',
    'ip가 10.1.0.11인 LB 서버 세션테이블 보여줘': 'lb_config',
    'NSX 호스트 스위치 모드 상태': 'host_switch_mode',
    'NSX 터널 상태와 OS 버전': 'node_os',
    'NSX 상태랑 비밀번호 정책': 'node_password_policy',
    'BFD 터널 상태랑 LB 상태': 'lb_config',
    'NSX 상태 알려줘 그리고 백업': 'nsx_backup',
    'nsx health and backup': None,
    'nsx tunnel status and lb': None,
}


class TheSentencesThatReachTheRoutes(unittest.TestCase):

    def test_a_bare_health_question_takes_the_health_summary(self):
        for q in HEALTH:
            with self.subTest(q=q):
                route = match_route(q)
                self.assertEqual(route and route.key, "nsx_health")

    def test_a_bare_tunnel_question_takes_the_tunnel_table(self):
        for q in TUNNELS:
            with self.subTest(q=q):
                route = match_route(q)
                self.assertEqual(route and route.key, "nsx_tunnels")

    def test_every_other_sentence_keeps_mains_route(self):
        self.assertGreaterEqual(len(MAINS_ROUTE), 60)
        for q, key in MAINS_ROUTE.items():
            with self.subTest(q=q):
                route = match_route(q)
                self.assertEqual(route and route.key, key)

    def test_the_keys_the_gateway_reads_do_not_move(self):
        # backends.SWEEP_NSX_KEYS, dfw_between (nsx_asks_vm_pair) and nsx_backup (nsx_asks_backup_setting): a sentence the
        # new routes take had none of them on main, and none of the neighbours moved (above).
        read = ("lb_config", "node_password_policy", "host_switch_mode", "node_os", "dfw_between", "nsx_backup")
        for q in HEALTH + TUNNELS:
            with self.subTest(q=q):
                self.assertNotIn(match_route(q).key, read)
        for q, key in MAINS_ROUTE.items():
            if key in read:
                with self.subTest(q=q):
                    self.assertEqual(match_route(q).key, key)


class TheHealthSummary(unittest.TestCase):

    def test_the_summary_reads_the_four_parts_and_names_what_is_not_normal(self):
        fake = Nsx()
        out = ask("NSX 상태가 어때?", fake)
        self.assertEqual(out["used"]["query"], "nsx_health")
        head = out["headline"]
        self.assertTrue(head.startswith("NSX 상태 — 읽은 4가지 중 정상이 아닌 것 2가지"), head)
        self.assertIn("esx10.rainbow.lab failed", head)
        self.assertIn("열린 알람 2건(CRITICAL 1, MEDIUM 1)", head)
        self.assertIn("NSX Manager 클러스터 STABLE", head)
        self.assertNotIn("모두 정상", head)
        table = out["data"]["table"]
        for part in ("NSX Manager 클러스터", "호스트 트랜스포트 노드", "Edge 노드", "열린 알람", "GET /api/v1/cluster/status",
                     "GET /api/v1/alarms", "ks-nsx9-mgr-01.rainbow.lab", "9.1.1.0.0.24681234"):
            self.assertIn(part, table)
        for path in (f"{M}/cluster/status", f"{M}/transport-nodes", f"{M}/transport-nodes/state", f"{M}/alarms"):
            self.assertIn(path, fake.calls)
        self.assertLessEqual(len(fake.calls), 6)
        self.assertEqual(out["next"][:2], ["트랜스포트 노드 상태 보여줘", "열린 알람 보여줘"])

    def test_all_normal_only_when_every_part_was_read_and_none_is_abnormal(self):
        out = ask("NSX 괜찮아?", Nsx(fine_lab()))
        self.assertTrue(out["headline"].startswith("NSX 상태 — 읽은 4가지 모두 정상"), out["headline"])
        self.assertIn("열린 알람 0건", out["headline"])
        self.assertIn("터널(BFD)·서비스 상태는 이 요약에 없습니다", out["headline"])

    def test_a_refused_part_is_not_read_and_the_summary_is_not_normal(self):
        answers = fine_lab()
        answers[f"{M}/alarms"] = REFUSED
        out = ask("NSX 정상이야?", Nsx(answers))
        head = out["headline"]
        self.assertTrue(head.startswith("NSX 상태 — 4가지 중 1가지를 확인하지 못함: 열린 알람(HTTP 403 Forbidden)"), head)
        self.assertNotIn("모두 정상", head)
        self.assertIn("전체가 정상인지는 말할 수 없습니다", head)
        self.assertIn("| 열린 알람 | 확인 못 함 | HTTP 403 Forbidden |", out["data"]["table"])

    def test_one_timeout_is_said_and_the_other_reads_go_on(self):
        fake = Nsx({f"{M}/transport-nodes": TIMEOUT})
        out = ask("nsx health", fake)
        head = out["headline"]
        self.assertTrue(head.startswith("NSX 상태 — 3가지 중 1가지를 확인하지 못함: 트랜스포트 노드(시간 초과)"), head)
        self.assertIn(f"{M}/alarms", fake.calls)
        self.assertNotIn("모두 정상", head)

    def test_a_second_timeout_stops_the_reads(self):
        fake = Nsx({f"{M}/node/version": TIMEOUT, f"{M}/transport-nodes": TIMEOUT})
        out = ask("nsx health", fake)
        self.assertIn("열린 알람(앞 읽기가 실패해 읽지 않음)", out["headline"])
        self.assertNotIn(f"{M}/alarms", fake.calls)

    def test_a_version_timeout_is_said_and_the_nodes_and_alarms_are_still_read(self):
        # R818-4: the version read timing out stopped everything after it.
        fake = Nsx(dict(fine_lab(), **{f"{M}/node/version": TIMEOUT}))
        out = ask("NSX 상태가 어때?", fake)
        self.assertIn("버전 읽기 실패 — 시간 초과", out["data"]["table"])
        self.assertTrue(out["headline"].startswith("NSX 상태 — 읽은 4가지 모두 정상: NSX Manager 클러스터 STABLE(버전 읽기 실패 — "
                                                   "시간 초과)"), out["headline"])
        for path in (f"{M}/transport-nodes", f"{M}/transport-nodes/state", f"{M}/alarms"):
            self.assertIn(path, fake.calls)

    def test_a_refused_connection_stops_the_reads_and_is_the_error_as_on_main(self):
        fake = Nsx({f"{M}/cluster/status": CONNECTION_REFUSED})
        out = ask("NSX 상태 어때", fake)
        self.assertEqual(out.get("error"), "nsx_unreachable")
        self.assertEqual(fake.calls, [f"{M}/cluster/status"])

    def test_a_degraded_cluster_with_every_node_online_is_not_normal(self):
        # R818-3: `fine = not offline` survived the first tests.
        cluster = copy.deepcopy(demo_dryrun.CLUSTER)
        cluster["detailed_cluster_status"]["overall_status"] = "DEGRADED"
        out = ask("NSX 괜찮아?", Nsx(dict(fine_lab(), **{f"{M}/cluster/status": (200, cluster)})))
        self.assertTrue(out["headline"].startswith("NSX 상태 — 읽은 4가지 중 정상이 아닌 것 1가지: NSX Manager 클러스터 DEGRADED"),
                        out["headline"])
        self.assertNotIn("모두 정상", out["headline"])

    def test_an_unstable_control_cluster_is_not_normal(self):
        cluster = copy.deepcopy(demo_dryrun.CLUSTER)
        cluster["control_cluster_status"]["status"] = "UNSTABLE"
        out = ask("NSX 정상이야?", Nsx(dict(fine_lab(), **{f"{M}/cluster/status": (200, cluster)})))
        self.assertIn("NSX Manager 클러스터 STABLE(컨트롤 클러스터 UNSTABLE)", out["headline"])
        self.assertNotIn("모두 정상", out["headline"])

    def test_a_missing_control_cluster_status_is_unread_not_normal(self):
        # R818b-1: ClusterStatus does not require control_cluster_status; without it the summary said "모두 정상".
        cluster = copy.deepcopy(demo_dryrun.CLUSTER)
        cluster.pop("control_cluster_status", None)
        out = ask("NSX 상태가 어때?", Nsx(dict(fine_lab(), **{f"{M}/cluster/status": (200, cluster)})))
        self.assertIn("컨트롤 클러스터 상태 미상", out["headline"])
        self.assertNotIn("모두 정상", out["headline"])
        # #849 N-30: unread, not abnormal -- the headline opens with what it could not tell.
        self.assertIn("확인하지 못함: NSX Manager 클러스터 STABLE(컨트롤 클러스터 상태 미상)", out["headline"])
        self.assertIn("정상이 아닌 것 0가지", out["headline"])

    def test_every_roll_up_of_the_cluster_counts(self):
        # R818-5: the management cluster's own status and a top-level overall_status.
        for where in ("mgmt", "top"):
            with self.subTest(where=where):
                cluster = copy.deepcopy(demo_dryrun.CLUSTER)
                if where == "mgmt":
                    cluster["mgmt_cluster_status"]["status"] = "DEGRADED"
                else:
                    cluster["detailed_cluster_status"].pop("overall_status")
                    cluster["overall_status"] = "DEGRADED"
                out = ask("NSX 상태", Nsx(dict(fine_lab(), **{f"{M}/cluster/status": (200, cluster)})))
                self.assertNotIn("모두 정상", out["headline"])
                self.assertIn("DEGRADED", out["headline"])

    def test_an_alarm_without_severity_is_said_as_such(self):
        alarm = dict(demo_dryrun.ALARMS[0], severity="")
        out = ask("NSX 상태", Nsx(dict(fine_lab(), **{f"{M}/alarms": paged([alarm])})))
        self.assertIn("열린 알람 1건(심각도 없음 1)", out["headline"])

    def test_a_lookup_question_takes_the_summary(self):
        for q in ("NSX 상태 조회해줘", "NSX 상태 조회"):
            with self.subTest(q=q):
                self.assertEqual(match_route(q).key, "nsx_health")

    def test_a_refused_node_state_read_leaves_both_node_parts_unread(self):
        out = ask("NSX 상태 알려줘", Nsx({f"{M}/transport-nodes/state": REFUSED}))
        self.assertIn("호스트 트랜스포트 노드 4대의 구성 상태(HTTP 403 Forbidden)", out["headline"])
        self.assertIn("Edge 노드 2대의 구성 상태(HTTP 403 Forbidden)", out["headline"])

    def test_a_node_without_a_state_record_is_not_success(self):
        answers = fine_lab()
        answers[f"{M}/transport-nodes/state"] = paged([dict(s, state="success") for s in demo_dryrun.STATES[:3]])
        out = ask("NSX 상태", Nsx(answers))
        self.assertIn("호스트 트랜스포트 노드 4대 중 1대 구성 상태가 success 아님(esx12.rainbow.lab 기록 없음)", out["headline"])
        self.assertIn("Edge 노드 2대 중 2대", out["headline"])

    def test_an_offline_manager_node_and_a_degraded_cluster_are_said(self):
        cluster = copy.deepcopy(demo_dryrun.CLUSTER)
        cluster["mgmt_cluster_status"]["offline_nodes"] = [{"uuid": "n2", "fqdn": "ks-nsx9-mgr-02.rainbow.lab"}]
        cluster["detailed_cluster_status"]["overall_status"] = "DEGRADED"
        answers = fine_lab()
        answers[f"{M}/cluster/status"] = (200, cluster)
        out = ask("NSX 상태가 어때?", Nsx(answers))
        self.assertTrue(out["headline"].startswith("NSX 상태 — 읽은 4가지 중 정상이 아닌 것 1가지: NSX Manager 클러스터 DEGRADED"
                                                   "(OFFLINE 노드 1대: ks-nsx9-mgr-02.rainbow.lab)"), out["headline"])

    def test_no_edges_is_said_as_none(self):
        hosts = [n for n in demo_dryrun.NODES if n["node_deployment_info"]["resource_type"] != "EdgeNode"]
        answers = fine_lab()
        answers[f"{M}/transport-nodes"] = paged(hosts)
        out = ask("NSX 상태 어때", Nsx(answers))
        self.assertIn("Edge 노드 0대", out["headline"])

    def test_a_name_call_is_mains_route(self):
        out = ask("NSX 상태 어때", name="ks-nsx9-mgr-01.rainbow.lab")
        self.assertEqual(out["used"]["query"], "cluster_status")

    def test_the_summary_is_under_the_cap(self):
        for cap in (1200, 2800):
            with self.subTest(cap=cap):
                out = ask("NSX 상태가 어때?", cap=cap)
                self.assertLessEqual(wire_len(out), cap)


class TheTunnelTable(unittest.TestCase):

    def test_one_read_gives_every_nodes_tunnels_down_first(self):
        fake = Nsx()
        out = ask("BFD 터널 상태", fake)
        self.assertEqual(out["used"]["query"], "nsx_tunnels")
        self.assertEqual([c for c in fake.calls if "tunnel" in c or "transport-node-status" in c], [STATUS])
        head = out["headline"]
        self.assertTrue(head.startswith("트랜스포트 노드 6대의 터널 상태 — 이상 있는 노드 1대: esx10.rainbow.lab(터널 DOWN, down 2, "
                                        "BFD down 2, 노드 DEGRADED)"), head)
        self.assertIn("터널 상태를 확인하지 못한 노드 1대: esx12.rainbow.lab", head)
        lines = out["data"]["table"].split("\n")
        self.assertEqual(lines[0], "| node | tunnel | up | down | bfd | node_status | type |")
        self.assertTrue(lines[2].startswith("| esx10.rainbow.lab | DOWN | 3 | 2 | UP 3 · DOWN 2 | DEGRADED | host |"), lines[2])
        self.assertIn("| esx12.rainbow.lab | - | - | - | - | UNKNOWN | host |", out["data"]["table"])

    def test_the_document_main_gave_is_the_next_question_when_a_tunnel_is_down(self):
        svc = ToolService(Config(nsx_host="nsx", nsx_user="u", nsx_password="p", lean_tools=True, read_only=True,
                                 spec_source="/nonexistent", kb_source=os.path.join(os.path.dirname(__file__), "..", "..",
                                                                                   "..", "kb", "nsx")),
                          ApiIndex(), Nsx())
        if svc.kb is None or not svc.kb.available():
            self.skipTest("kb/nsx not in this tree")
        out = ask("TEP 터널 상태", svc=svc)
        self.assertEqual(out["used"]["query"], "nsx_tunnels")
        self.assertRegex(out["next"][0], r"^(KB \d+|VCF 9\.1 문서 p\.\d+) · ")

    def test_no_tunnel_down_is_a_count_not_all_normal(self):
        rows = [dict(r, status="UP", tunnel_status={"status": "UP", "up_count": 4, "down_count": 0})
                for r in demo_dryrun.TN_STATUS]
        out = ask("TEP 터널 상태 보여줘", Nsx({STATUS: paged(rows)}))
        self.assertTrue(out["headline"].startswith("트랜스포트 노드 6대의 터널 상태 — 이상 있는 노드 0대 · UP 만 있는 노드 6대"),
                        out["headline"])
        self.assertNotIn("정상", out["headline"])

    def test_every_sign_of_a_bad_tunnel_makes_the_node_abnormal_first(self):
        # R818-2 (a)-(e): the headline read down_count alone and opened with "DOWN 터널 0개" over a DOWN node.
        def node(name, tunnel, status="UP"):
            return {"node_uuid": name, "node_display_name": name, "node_type": "HostNode", "status": status,
                    **({"tunnel_status": tunnel} if tunnel is not None else {})}
        fine = {"status": "UP", "up_count": 4, "down_count": 0, "bfd_status": {"bfd_up_count": 4, "bfd_down_count": 0}}
        cases = {
            "a roll-up DOWN, no down count": ({"status": "DOWN", "up_count": 4, "down_count": 0}, "UP", "esx02(터널 DOWN)"),
            "b roll-up DOWN, counts missing": ({"status": "DOWN"}, "UP", "esx02(터널 DOWN)"),
            "c node DOWN, tunnels UP": (fine, "DOWN", "esx02(노드 DOWN)"),
            "d BFD down only": ({"status": "UP", "up_count": 4, "down_count": 0,
                                 "bfd_status": {"bfd_up_count": 2, "bfd_down_count": 2}}, "UP", "esx02(BFD down 2)"),
            "e degraded count": ({"status": "DEGRADED", "up_count": 4, "down_count": 0, "degraded_count": 1}, "UP",
                                 "esx02(터널 DEGRADED, degraded 1)"),
            "f node DOWN, no tunnel data": (None, "DOWN", "esx02(노드 DOWN)"),
        }
        for case, (tunnel, status, said) in cases.items():
            with self.subTest(case=case):
                out = ask("BFD 터널 상태", Nsx({STATUS: paged([node("esx01", fine), node("esx02", tunnel, status)])}))
                self.assertTrue(out["headline"].startswith(f"트랜스포트 노드 2대의 터널 상태 — 이상 있는 노드 1대: {said}"),
                                out["headline"])
                self.assertNotIn("이상 있는 노드 0대", out["headline"])
                self.assertTrue(out["data"]["table"].split("\n")[2].startswith("| esx02 |"))

    def test_unknown_with_nothing_counted_is_unread_not_up(self):
        out = ask("BFD 터널 상태", Nsx({STATUS: paged([{"node_uuid": "esx01", "node_display_name": "esx01", "status": "UP",
                                                       "tunnel_status": {"status": "UNKNOWN", "up_count": 0,
                                                                         "down_count": 0}}])}))
        self.assertIn("터널 상태를 확인하지 못한 노드 1대: esx01", out["headline"])
        self.assertIn("이상 있는 노드 0대(터널 상태를 읽은 0대 기준)", out["headline"])
        self.assertIn("UP 만 있는 노드 0대", out["headline"])

    def test_a_failed_read_is_said_with_its_reason(self):
        for answer, why in ((REFUSED, "HTTP 403 Forbidden"), ((404, {"error_message": "not found"}), "HTTP 404 not found"),
                            (TIMEOUT, "시간 초과")):
            with self.subTest(why=why):
                out = ask("BFD/TEP 터널 상태", Nsx({STATUS: answer}))
                self.assertTrue(out["headline"].startswith(f"터널 상태를 읽지 못했습니다 — {why}"), out["headline"])
                self.assertIn("확인하지 못했습니다", out["headline"])

    def test_no_nodes_is_said_as_none(self):
        out = ask("터널 상태", Nsx({STATUS: paged([])}))
        self.assertTrue(out["headline"].startswith("트랜스포트 노드 상태 목록이 비어 있습니다 (0대"), out["headline"])

    def test_the_cap_never_sheds_a_tunnel_value_and_says_what_it_folded(self):
        # R818-1: at 2800 with FQDN names 32 nodes kept only `node | type`, and nothing said the table was cut.
        def rows(n):
            return [{"node_uuid": f"u{i}", "node_display_name": f"ks-vcf-wld01-esx-host-{i:03d}.rainbow.lab",
                     "node_type": "HostNode", "status": "UP",
                     "tunnel_status": {"status": "DOWN" if i in (3, n - 2) else "UP", "up_count": 40,
                                       "down_count": 2 if i in (3, n - 2) else 0}} for i in range(n)]
        for n in (20, 24, 32, 80, 200):
            for cap in (1200, 2800):
                with self.subTest(n=n, cap=cap):
                    svc = ToolService(config(cap), ApiIndex(), Nsx({STATUS: paged(rows(n))}))
                    out = ask("BFD 터널 상태", svc=svc)
                    self.assertLessEqual(wire_len(out), cap)
                    table = out["data"]["table"].split("\n")
                    self.assertTrue(table[0].startswith("| node | tunnel | up | down | bfd |"), table[0])
                    self.assertTrue(table[2].startswith("| ks-vcf-wld01-esx-host-003.rainbow.lab | DOWN | 40 | 2 |"))
                    if len(table) - 2 < n:
                        self.assertIn(f"표에는 {len(table) - 2}대만 적음", out["headline"])
                    self.assertTrue(out["headline"].startswith(f"트랜스포트 노드 {n}대의 터널 상태 — 이상 있는 노드 2대"))
                    self.assertNotIn("more", out)
                    rest = ask("나머지 보여줘", svc=svc)
                    if "| ks-vcf-wld01-esx-host-" + f"{n - 2:03d}" in out["data"]["table"]:
                        # Both abnormal nodes in the table: the list was read to its end.
                        self.assertNotIn("나머지 보여줘", out.get("next") or [])
                        self.assertIn("목록의 끝", str(rest.get("headline") or rest.get("suggested_reply") or ""))
                    else:
                        # The cap left one abnormal node out: it is the next page's first row (R818b-2).
                        self.assertTrue(rest["data"]["table"].split("\n")[2].startswith(
                            f"| ks-vcf-wld01-esx-host-{n - 2:03d}.rainbow.lab | DOWN | 40 | 2 |"), rest["data"]["table"])
        out = ask("BFD 터널 상태", Nsx({STATUS: paged(rows(80))}))
        shown = len(out["data"]["table"].split("\n")) - 2
        self.assertGreater(shown, 2)
        self.assertIn(f"표에는 {shown}대만 적음 — 그 밖에 UP 만 있는 노드 {80 - shown}대: ", out["headline"])
        self.assertIn("상한 때문에 node_status·type 열은 뺌", out["headline"])

    def test_abnormal_nodes_left_out_by_the_cap_are_the_next_page(self):
        # R818b-2: 40 of 80 nodes down (a TEP VLAN fault) kept 23 in the table at 2800 and "나머지 보여줘" said "목록의
        # 끝" -- 17 abnormal nodes were never named. R818b-3: no abnormal node may be folded with the UP ones.
        rows = [{"node_uuid": f"u{i}", "node_display_name": f"ks-vcf-wld01-esx-host-{i:03d}.rainbow.lab",
                 "node_type": "HostNode", "status": "UP",
                 "tunnel_status": {"status": "DOWN" if i < 40 else "UP", "up_count": 40, "down_count": 2 if i < 40 else 0}}
                for i in range(80)]
        bad = {f"ks-vcf-wld01-esx-host-{i:03d}.rainbow.lab" for i in range(40)}
        for cap in (1200, 1500, 2800):
            with self.subTest(cap=cap):
                svc = ToolService(config(cap), ApiIndex(), Nsx({STATUS: paged(rows)}))
                out = ask("BFD 터널 상태", svc=svc)
                self.assertLessEqual(wire_len(out), cap)
                lines = out["data"]["table"].split("\n")[2:]
                names = [line.split("|")[1].strip() for line in lines]
                self.assertTrue(set(names) <= bad, names)
                self.assertIn(f"응답 상한 때문에 표에는 이상 있는 노드 40대 중 {len(names)}대만 적음", out["headline"])
                self.assertNotIn("UP 만 있음(", out["headline"].split("이상 있는 노드 40대")[0])
                seen = list(names)
                for _ in range(40):
                    rest = ask("나머지 보여줘", svc=svc)
                    table = (rest.get("data") or {}).get("table") if isinstance(rest.get("data"), dict) else ""
                    if not table:
                        break
                    self.assertLessEqual(wire_len(rest), cap)
                    head = table.split("\n")[0]
                    for col in ("node", "tunnel", "up", "down", "bfd"):
                        self.assertIn(f" {col} ", head)
                    seen += [line.split("|")[1].strip() for line in table.split("\n")[2:]]
                    if bad <= set(seen):
                        break
                self.assertTrue(bad <= set(seen), sorted(bad - set(seen))[:3])
                self.assertEqual(len(seen), len(set(seen)))

    def test_with_every_node_up_and_too_many_for_the_cap_there_is_no_empty_table(self):
        rows = [{"node_uuid": f"u{i}", "node_display_name": f"ks-vcf-wld01-esx-host-{i:03d}.rainbow.lab", "status": "UP",
                 "tunnel_status": {"status": "UP", "up_count": 6, "down_count": 0}} for i in range(200)]
        out = ask("BFD 터널 상태", Nsx({STATUS: paged(rows)}), cap=1200)
        self.assertLessEqual(wire_len(out), 1200)
        self.assertTrue(out["headline"].startswith("트랜스포트 노드 200대의 터널 상태 — 이상 있는 노드 0대 · UP 만 있는 노드 200대"))
        if not out.get("data"):
            self.assertIn("표 없음 — 모든 노드가 UP 만 있음(200대", out["headline"])

    def test_a_name_call_is_mains_route(self):
        # #830 N-31: a `name` that is a transport node of the list is that node's row (test_tunnel_node_n31); any other
        # name keeps main's route.
        out = ask("BFD 터널 상태", name="t0-mgmt")
        self.assertNotEqual((out.get("used") or {}).get("query"), "nsx_tunnels")
        out = ask("BFD 터널 상태", name="esx10.rainbow.lab")
        self.assertTrue(out["headline"].startswith("esx10.rainbow.lab: 트랜스포트 노드 1대"), out["headline"])



class TestTunnelTableNarrowCaps849(unittest.TestCase):
    """#849 N-30: at 1200 the "나머지 보여줘" chip fell off (the rest was reached only by typing it), at 1000 the first page
    was 1,097 characters and the later pages shed up/down/bfd."""

    @staticmethod
    def rows(n, bad):
        return [{"node_uuid": f"u{i}", "node_display_name": f"ks-vcf-wld01-esx-host-{i:03d}.rainbow.lab",
                 "node_type": "HostNode", "status": "UP",
                 "tunnel_status": {"status": "DOWN" if i < bad else "UP", "up_count": 40, "down_count": 2 if i < bad else 0}}
                for i in range(n)]

    def test_every_page_fits_keeps_the_values_and_offers_the_rest(self):
        for n, bad in ((80, 40), (32, 8), (200, 3)):
            for cap in (1000, 1200):
                with self.subTest(n=n, bad=bad, cap=cap):
                    svc = ToolService(config(cap), ApiIndex(), Nsx({STATUS: paged(self.rows(n, bad))}))
                    out = ask("BFD 터널 상태", svc=svc)
                    self.assertLessEqual(wire_len(out), cap)
                    shown = len(out["data"]["table"].split("\n")) - 2
                    if shown < bad:
                        self.assertEqual((out.get("next") or [None])[0], "나머지 보여줘")
                    for _ in range(60):
                        rest = ask("나머지 보여줘", svc=svc)
                        if not isinstance(rest.get("data"), dict):
                            break
                        self.assertLessEqual(wire_len(rest), cap)
                        self.assertTrue(rest["data"]["table"].startswith("| node | tunnel | up | down | bfd |"),
                                        rest["data"]["table"][:60])

    def test_the_wide_cap_keeps_the_long_column_guide(self):
        out = ask("BFD 터널 상태", Nsx({STATUS: paged(self.rows(32, 8))}))
        self.assertIn("`bfd` the BFD session counts", out["note"])

    def test_the_short_guide_keeps_the_two_facts_and_wide_later_pages_keep_the_long_one(self):
        svc = ToolService(config(1000), ApiIndex(), Nsx({STATUS: paged(self.rows(80, 40))}))
        out = ask("BFD 터널 상태", svc=svc)
        self.assertIn("'-' means NSX gave no tunnel data for that node: unknown, not zero.", out["note"])
        self.assertIn("Which tunnel is down is not in this read.", out["note"])
        self.assertEqual(out["data"]["_note"], "Paste `table` as-is.")
        svc = ToolService(config(2800), ApiIndex(), Nsx({STATUS: paged(self.rows(80, 40))}))
        ask("BFD 터널 상태", svc=svc)
        rest = ask("나머지 보여줘", svc=svc)
        self.assertIn("`bfd` the BFD session counts", str(rest.get("note")))

if __name__ == "__main__":
    unittest.main()
