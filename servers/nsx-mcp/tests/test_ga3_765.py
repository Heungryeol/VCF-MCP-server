"""Issue #765 row N-08: the NTP servers of the NSX Edge nodes.

"NSX Edge NTP 서버 보여줘" was no_match and "엣지 노드 NTP 서버" the transport-node table ("전체 6대 중 2대가 해당합니다", no NTP
in it): nsx_ntp vetoes the Edge words, as the manager's NTP is not the Edges', and nothing read an Edge's. Each Edge
transport node answers GET /api/v1/transport-nodes/{id}/node/services/ntp and .../ntp/status -- NodeNtpServiceProperties
and NodeServiceStatusProperties in specs/nsx_api.json (9.1.1.0), the same schemas as the manager node's (not yet seen on a
lab: the fake below follows the spec).

The route is an allow-list (review R811): only a sentence made of an Edge word, an NTP word and known lookup words takes it.
Pinned here: those lookups and their answer; main's match_route key for 99 mixed sentences (the reviewer's gateway steps,
two-subject sweep sentences the gateway hands to NSX by their other route, issues, events, writes, actions, how-tos, names);
a `name` call is main's route; an unread node leads the headline and is never "no NTP"; the first EDGE_NTP_MAX Edges are
read and a partial or cut table says so without offering a continuation that would count the read rows as the whole.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_ga3_765
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                                             # noqa: E402
from nsx_mcp import routes as _routes                                         # noqa: E402
from nsx_mcp.config import Config                                              # noqa: E402
from nsx_mcp.routes import match_route, ntp_headline, ntp_row                  # noqa: E402
from nsx_mcp.spec_index import ApiIndex                                        # noqa: E402
from nsx_mcp.tools import ToolService, slim_result, wire_len                   # noqa: E402

# Read softly so that on main (no Edge NTP) each test fails for its own reason instead of the module failing to import.
EDGE_NTP_MAX = getattr(_routes, "EDGE_NTP_MAX", 8)
M = "/api/v1"
REFUSED = (403, {"error_code": 403, "error_message": "Forbidden"})


class Nsx(demo_dryrun.FakeNsx):
    """The demo manager with some paths answered from `answers` (path -> (status, body))."""

    def __init__(self, answers=None):
        super().__init__()
        self.answers = answers or {}

    async def send(self, prepared):
        path = prepared.url.split("https://nsx", 1)[1].split("?")[0]
        if path in self.answers:
            self.calls.append(path)
            status, body = self.answers[path]
            return status, body, {}
        return await super().send(prepared)


def edges(n, servers=None):
    """A manager listing n Edges (and one host), each Edge answering NTP with its own server."""
    nodes = [{"id": "tn-esx01", "display_name": "esx01",
              "node_deployment_info": {"resource_type": "HostNode", "os_type": "ESXI"}}]
    nodes += [{"id": f"tn-en{i:02d}", "display_name": f"ks-en{i:02d}",
               "node_deployment_info": {"resource_type": "EdgeNode"}} for i in range(1, n + 1)]
    answers = {f"{M}/transport-nodes": (200, {"results": nodes, "result_count": len(nodes)})}
    for i in range(1, n + 1):
        base = f"{M}/transport-nodes/tn-en{i:02d}/node/services/ntp"
        answers[base] = (200, {"service_name": "ntp", "service_properties": {
            "servers": servers or [f"ntp{i}.lab"], "start_on_boot": True}})
        answers[f"{base}/status"] = (200, {"runtime_state": "running", "health": "STABLE"})
    return answers


def service(cap=2800):
    cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=cap, lean_tools=True,
                 read_only=True, spec_source="/nonexistent")
    return cfg


def ask(question, fake=None, name="", svc=None):
    svc = svc or ToolService(service(), ApiIndex(), fake or demo_dryrun.FakeNsx())
    kwargs = {"name": name} if name else {}
    return slim_result(asyncio.run(svc.query(request=question, limit=15, **kwargs)))


# An Edge word, an NTP word, lookup words: nothing else.
EDGE_NTP_LOOKUPS = (
    "NSX Edge NTP 서버 보여줘", "엣지 노드 NTP 서버", "Edge NTP 설정", "edge node ntp servers", "Edge 노드 NTP 동기화 상태",
    "엣지 노드 NTP 서버 알려줘", "Edge 노드 NTP 서버 보여줘", "show edge ntp servers", "Edge NTP 상태 확인해 줘",
    "Edge NTP 서버 주소 뭐야?", "엣지 노드 시간 서버 목록", "NSX 엣지 NTP 상태", "Edge NTP 서버 목록 보여줘", "edge ntp status",
    "엣지 노드 NTP 서버 주소 알려줘", "which ntp servers on edge nodes",
)

# main's match_route key for each (None = no route), which the gateway's nsx_sweep_key / nsx_asks_vm_pair read too.
MAINS_ROUTE = {
    # R811b-2: two questions made of allowed pieces; R811b-5: two particles, Edge inside another token.
    'NSX Edge 노드 상태와 NTP': 'transport_nodes',
    'Edge 노드 상태 보여줘 NTP': 'transport_nodes',
    'NTP 설정 확인 Edge 노드 상태 확인': 'transport_nodes',
    'Edge 노드 정보 NTP 설정': 'transport_nodes',
    'Edge 노드 현황 NTP': 'transport_nodes',
    'Edge 노드 주소와 NTP 서버': 'transport_nodes',
    '엣지들의 NTP 서버': None,
    # R811c-1: each kept on main's route by one positional rule alone -- 과·와·랑·이랑; nothing after the asking words;
    # English lead words only first; no Edge/node word between the NTP word and a state/list word.
    'Edge 노드와 NTP 서버': 'transport_nodes',
    '엣지 노드와 NTP 서버 목록': 'transport_nodes',
    '엣지와 NTP': None,
    'Edge 확인 NTP': None,
    'Edge NTP 보여줘 노드': None,
    'edge ntp show': None,
    'show edge node list ntp': 'transport_nodes',
    'edge node list ntp server status': 'transport_nodes',
    'NTP 서버 Edge 노드 상태 보여줘': 'transport_nodes',
    'NTP 서버 Edge 노드 목록': 'transport_nodes',
    'nsx.edge NTP': None,
    '엣지에서의 NTP 서버': None,
    'NTP 서버와의 Edge': None,
    'Edge 노드 OS 버전과 NTP 서버': 'node_os',
    'NSX Edge 노드 비밀번호 정책과 NTP': 'node_password_policy',
    'ESXi 호스트 NTP 서버 보여줘': None,
    '호스트 NTP 상태': None,
    '호스트 NTP 서버 보여줘': None,
    'Edge NTP 이슈': 'alarms',
    'Edge NTP 서버 응답 없음': None,
    'Edge NTP 이벤트': 'alarms',
    'Edge NTP syslog': None,
    'NTP 설정 안 된 Edge 있어?': None,
    'Edge NTP 서버 IP 대신 FQDN 써도 돼?': None,
    'Edge NTP 서비스 시작': None,
    '엣지 NTP 서버 넣는 법': None,
    'Edge 노드 NTP 서버 10.0.0.1 넣어줘': 'transport_nodes',
    'Edge NTP 상태 점검해줘': None,
    'Edge NTP 이슈 있어?': 'alarms',
    'Edge 배포 시 NTP 필요해?': None,
    'NSX Edge NTP 설정 CLI': None,
    'NSX Edge 노드 OS 버전과 NTP 서버': 'node_os',
    'NSX 엣지 커널 버전이랑 NTP 서버 보여줘': 'node_os',
    'NSX Edge 노드 비밀번호 정책이랑 NTP 설정': 'node_password_policy',
    'NSX 엣지 노드 버전 및 NTP 서버 알려줘': 'transport_nodes',
    'NSX Edge 비밀번호 만료 정책, NTP 설정 보여줘': 'node_password_policy',
    'NSX Edge 노드 비밀번호 정책 보여줘': 'node_password_policy',
    'NSX Edge 노드 OS 버전 보여줘': 'node_os',
    'NSX Edge OS 버전하고 NTP': 'node_os',
    'Edge 노드 커널 버전 NTP': 'node_os',
    '엣지 노드 OS 버전이랑 NTP 서버 보여줘': 'node_os',
    'Edge 노드 비밀번호 정책과 NTP': 'node_password_policy',
    'Edge 노드 비밀번호 만료 NTP': 'node_password_policy',
    '엣지 비밀번호 정책 NTP 서버': None,
    'Edge LB NTP': None,
    '엣지 로드밸런서 NTP 서버': 'lb_config',
    '호스트 스위치 모드 엣지 NTP': 'host_switch_mode',
    'Edge 노드 버전 NTP 서버 같이': 'transport_nodes',
    'NSX Edge NTP 서버랑 OS 버전': 'node_os',
    'sc-fill01 VM 과 sc-mig01 VM 통신 엣지 NTP': 'dfw_between',
    'VM 두 대 통신 Edge NTP 서버': None,
    'edge-01 과 edge-02 NTP 비교': None,
    'Edge 노드 NTP 서버 및 노드 사용자 정책': 'transport_nodes',
    'Edge NTP 관련 이슈': 'alarms',
    'edge ntp issue': 'alarms',
    'Edge NTP 이벤트 있어?': 'alarms',
    'edge ntp events': 'alarms',
    'Edge NTP 장애 이력': 'alarms',
    '엣지 NTP 쪽 이슈 확인해줘': 'alarms',
    'Edge 노드 NTP 이슈 보여줘': 'transport_nodes',
    'Edge NTP 재기동해줘': None,
    'Edge NTP 서비스 켜줘': None,
    '엣지 NTP 서비스 꺼줘': None,
    'Edge NTP 서비스 enable 해줘': None,
    'start ntp service on edge nodes': 'transport_nodes',
    'Edge NTP 리셋해줘': None,
    '엣지 NTP 서버 10.10.10.1 추가해줘': None,
    'Edge NTP 서버 지워줘': None,
    'Edge NTP 서버 추가해줘': None,
    '엣지 노드에 NTP 서버 추가해 줘': 'transport_nodes',
    'Edge 노드 NTP 서버 10.0.0.5 추가 해줘': 'transport_nodes',
    '엣지 NTP 서버 192.168.1.1 등록해줘': None,
    'Edge 노드 NTP 서버 하나 더 넣어줘': 'transport_nodes',
    'Edge NTP 서버 ntp2.lab 로 교체해줘': None,
    '엣지 NTP 설정 방법': None,
    'Edge 노드 NTP 알람 원인': 'transport_nodes',
    'Edge NTP 때문에 BGP 가 끊겨': 'edge_status',
    'NTP 서버 Edge 로 옮기는 방법': None,
    'Edge NTP 어떻게 설정해?': None,
    'how to configure ntp on nsx edge': None,
    'Edge NTP 설정 문서': None,
    'Edge NTP 재시작해줘': None,
    'NSX Manager 와 Edge NTP 서버 보여줘': None,
    'Edge NTP 가 vCenter 랑 같은지': None,
    'Edge NTP 이상 없어?': 'alarms',
    'edge-cluster-01 NTP 서버': 'edge_clusters',
    '엣지 클러스터 NTP 설정 보여줘': 'edge_clusters',
    'Edge 노드 DNS 서버': 'transport_nodes',
    'Edge ntpd 로그': None,
    'Edge NTP 시각 오차': None,
    'NSX Manager NTP 서버 보여줘': 'nsx_ntp',
    'NTP 서버 보여줘': 'nsx_ntp',
    'NSX NTP 동기화 상태': 'nsx_ntp',
    'esx08 NTP 서버': None,
    '트랜스포트 노드 NTP': 'transport_nodes',
    'NTP 서버 변경 방법': None,
    '엣지 노드 상태 보여줘': 'transport_nodes',
    'Edge 노드 OS 버전': 'node_os',
    'ks-edge-01 NTP 서버 보여줘': None,
    'en10 엣지 NTP 서버': None,
    'edge-01 NTP 서버': None,
    'ledger NTP 설정': None,
    'Edge NTP API': None,
    'Edge NTP 필수야?': None,
    'edge ntp unreachable': None,
    'stratum 16 edge ntp': None,
    '엣지 노드 NTP 와 DNS 설정 보여줘': 'transport_nodes',
    'Edge 노드에 설정된 NTP 서버 보여줘': 'transport_nodes',
    'what NTP servers are the edges using': 'transport_nodes',
    '엣지 시간 동기화 상태': None,
    'NSX Edge NTP 현황 요약': 'nsx_overview',
    'Edge NTP 구성도': 'topology',
}


class TheSentencesThatReachTheRoute(unittest.TestCase):

    def test_a_bare_edge_ntp_lookup_takes_the_edge_ntp_route(self):
        for q in EDGE_NTP_LOOKUPS:
            with self.subTest(q=q):
                route = match_route(q)
                self.assertEqual(route and route.key, "edge_ntp")

    def test_every_other_sentence_keeps_mains_route(self):
        self.assertGreaterEqual(len(MAINS_ROUTE), 40)
        for q, key in MAINS_ROUTE.items():
            with self.subTest(q=q):
                route = match_route(q)
                self.assertEqual(route and route.key, key)

    def test_the_gateways_two_subject_sentences_keep_their_route(self):
        # R811-3: the gateway hands these to NSX by node_os / node_password_policy (nsx_sweep_key).
        for q, key in (("NSX Edge 노드 OS 버전과 NTP 서버", "node_os"), ("NSX 엣지 커널 버전이랑 NTP 서버 보여줘", "node_os"),
                       ("NSX Edge 비밀번호 만료 정책, NTP 설정 보여줘", "node_password_policy")):
            with self.subTest(q=q):
                self.assertEqual(match_route(q).key, key)


class TheAnswer(unittest.TestCase):

    def test_the_row_sentence_is_one_row_per_edge_with_its_servers_and_state(self):
        out = ask("NSX Edge NTP 서버 보여줘")
        self.assertNotIn("error", out)                       # main: no_match
        self.assertEqual(out["used"]["query"], "edge_ntp")
        table = out["data"]["table"]
        self.assertIn("| edge-01 | ntp1.rainbow.lab, 192.168.110.1 | 실행 중 | 예 |", table)
        self.assertIn("| edge-02 |", table)
        self.assertNotIn("esx09", table)                     # host transport nodes are not Edges
        self.assertTrue(out["headline"].startswith("Edge 노드 NTP 서버 ntp1.rainbow.lab, 192.168.110.1 · 노드 2대"))
        self.assertIn("시각 오차는 이 API 에 없습니다", out["headline"])

    def test_the_transport_node_count_is_no_longer_the_answer(self):
        out = ask("엣지 노드 NTP 서버")
        self.assertNotIn("6대 중 2대", out.get("headline", ""))   # main: "전체 6대 중 2대가 해당합니다."
        self.assertEqual(out["used"]["query"], "edge_ntp")

    def test_a_name_call_is_mains_route_and_reads_no_edge_ntp(self):
        fake = demo_dryrun.FakeNsx()
        out = ask("NSX Edge NTP 서버 보여줘", fake, name="edge-01")
        self.assertNotEqual((out.get("used") or {}).get("query"), "edge_ntp")
        self.assertFalse([c for c in fake.calls if "/services/ntp" in c and "transport-nodes" in c])

    def test_a_node_that_refuses_leads_the_headline_and_is_not_no_ntp(self):
        answers = edges(2)
        answers[f"{M}/transport-nodes/tn-en02/node/services/ntp"] = REFUSED
        answers[f"{M}/transport-nodes/tn-en02/node/services/ntp/status"] = REFUSED
        out = ask("엣지 노드 NTP 서버", Nsx(answers))
        table, head = out["data"]["table"], out["headline"]
        self.assertIn("| ks-en02 | 읽지 못함(HTTP 403 Forbidden) | 읽지 못함(HTTP 403 Forbidden) |", table)
        self.assertNotIn("(없음)", table)
        self.assertTrue(head.startswith("Edge 노드 2대 중 1대의 NTP 를 읽지 못함: ks-en02"), head)
        self.assertIn("읽은 노드 1대: NTP 서버 ntp1.lab", head)

    def test_an_unread_node_beside_an_empty_one_does_not_start_with_no_setting(self):
        answers = edges(2)
        answers[f"{M}/transport-nodes/tn-en01/node/services/ntp"] = (
            200, {"service_name": "ntp", "service_properties": {"servers": [], "start_on_boot": True}})
        answers[f"{M}/transport-nodes/tn-en02/node/services/ntp"] = REFUSED
        head = ask("엣지 노드 NTP 서버", Nsx(answers))["headline"]
        self.assertFalse(head.startswith("Edge 노드 NTP 서버 설정 없음"), head)
        self.assertTrue(head.startswith("Edge 노드 2대 중 1대의 NTP 를 읽지 못함"), head)

    def test_a_node_whose_state_alone_was_unread_is_counted_once_as_read(self):
        answers = edges(2)
        answers[f"{M}/transport-nodes/tn-en02/node/services/ntp/status"] = REFUSED
        head = ask("엣지 노드 NTP 서버", Nsx(answers))["headline"]
        self.assertNotIn("NTP 를 읽지 못함", head)
        self.assertTrue(head.startswith("Edge 노드 NTP 서버가 노드마다 다릅니다(표) · 노드 2대"), head)
        self.assertIn("서비스 상태를 읽지 못함: ks-en02", head)

    def test_a_stopped_service_is_said(self):
        answers = edges(2)
        answers[f"{M}/transport-nodes/tn-en01/node/services/ntp/status"] = (200, {"runtime_state": "stopped"})
        out = ask("Edge NTP 설정", Nsx(answers))
        self.assertIn("NTP 서비스 실행 중 1 · 멈춤 1", out["headline"])
        self.assertIn("노드마다 다릅니다", out["headline"])

    def test_no_servers_is_said_as_no_servers(self):
        answers = edges(1)
        answers[f"{M}/transport-nodes/tn-en01/node/services/ntp"] = (
            200, {"service_name": "ntp", "service_properties": {"servers": [], "start_on_boot": False}})
        out = ask("엣지 노드 NTP 서버", Nsx(answers))
        self.assertTrue(out["headline"].startswith("Edge 노드 NTP 서버 설정 없음"))

    def test_a_refused_node_list_is_the_error_not_an_empty_table(self):
        out = ask("엣지 노드 NTP 서버", Nsx({f"{M}/transport-nodes": REFUSED}))
        self.assertEqual(out.get("error"), "nsx_request_failed")

    def test_no_edges_is_said_as_none(self):
        out = ask("엣지 노드 NTP 서버", Nsx(edges(0)))
        self.assertIn("Edge 트랜스포트 노드가 없습니다 (0대)", out["headline"])

    def test_the_reads_are_bounded_and_a_partial_table_says_so(self):
        n = EDGE_NTP_MAX + 3
        fake = Nsx(edges(n))
        out = ask("엣지 노드 NTP 서버", fake)
        ntp_reads = [c for c in fake.calls if "/services/ntp" in c]
        self.assertEqual(len(ntp_reads), 2 * EDGE_NTP_MAX)
        self.assertEqual(out["data"]["table"].count("| ks-en"), EDGE_NTP_MAX)
        self.assertTrue(out["headline"].startswith(f"표는 Edge 노드 {n}대 중 앞의 {EDGE_NTP_MAX}대"), out["headline"])
        self.assertIn("ks-en11", out["headline"])
        self.assertNotIn("이름을 붙여", out["headline"])

    def test_a_table_cut_to_the_cap_offers_no_continuation_that_counts_the_read_rows_as_all(self):
        long = [f"ntp-{i}.very-long-ntp-server-name.example.internal.lab" for i in range(6)]
        svc = ToolService(service(), ApiIndex(), Nsx(edges(EDGE_NTP_MAX + 2, servers=long)))
        out = ask("엣지 노드 NTP 서버", svc=svc)
        self.assertLessEqual(wire_len(out), 2800)
        shown = out["data"]["table"].count("| ks-en")
        self.assertLess(shown, EDGE_NTP_MAX)                 # the premise: the cap cut the table
        self.assertIn(f"표에는 읽은 {EDGE_NTP_MAX}대 중 {shown}대만 적음", out["headline"])
        self.assertNotIn("나머지 보여줘", out.get("next") or [])
        for rest_sentence in ("나머지 보여줘", "다음"):
            with self.subTest(rest=rest_sentence):
                rest = ask(rest_sentence, svc=svc)
                # The ordinary end of the list, never a hand-over: with nothing remembered the gateway continued an
                # older vCenter list (R811b-1).
                self.assertNotIn("redirect", rest)
                self.assertEqual(rest.get("headline"), "목록의 끝입니다. 더 보여줄 행이 없습니다.")

    def test_after_an_uncut_table_the_rest_is_the_end_of_the_list_too(self):
        svc = ToolService(service(), ApiIndex(), Nsx(edges(EDGE_NTP_MAX + 3)))
        ask("엣지 노드 NTP 서버", svc=svc)
        rest = ask("나머지 보여줘", svc=svc)
        self.assertNotIn("redirect", rest)
        self.assertEqual(rest.get("headline"), "목록의 끝입니다. 더 보여줄 행이 없습니다.")

    def test_the_answer_is_under_the_cap(self):
        out = ask("엣지 노드 NTP 서버", Nsx(edges(EDGE_NTP_MAX + 3)))
        self.assertLessEqual(wire_len(out), 2800)


class TheManagerAnswerIsUnchanged(unittest.TestCase):

    def test_the_manager_headline_is_mains(self):
        rows = [ntp_row("ks-nsx9-mgr-01", {"service_properties": {"servers": ["a"], "start_on_boot": True}},
                        {"runtime_state": "running", "health": "STABLE"})]
        self.assertEqual(ntp_headline(rows),
                         "NSX 매니저 NTP 서버 a · 노드 1대 · NTP 서비스 모두 실행 중. 시각 오차는 이 API 에 없습니다(추정하지 않음).")

    def test_the_manager_sentence_reads_no_edge(self):
        fake = demo_dryrun.FakeNsx()
        out = ask("NSX Manager NTP 서버 보여줘", fake)
        self.assertEqual(out["used"]["query"], "nsx_ntp")
        self.assertFalse([c for c in fake.calls if "transport-nodes" in c])


if __name__ == "__main__":
    unittest.main()
