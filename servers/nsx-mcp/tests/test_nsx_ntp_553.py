"""Issue #553 (admin, #515 re-QA 5, 2026-11-12): NSX had no way to answer an NTP question. "NSX Manager NTP 서버 설정
보여줘" answered the manager cluster status (the sentence names the manager), "NTP 서버 보여줘" had no route, and
"NSX NTP 설정 보여줘" opened an unrelated DHCP page. The manager says it per node: GET /api/v1/cluster/{node-id}/node/
services/ntp (servers, start on boot) and .../ntp/status (running or stopped).

The sentences that reach the route, the ones that do not (how to change it, a time problem, another product's NTP), the
answer with the demo manager, and the ways the reads can come back (three nodes that differ, a stopped service, no
servers, a node that refuses, a refused node list, everything refused).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_nsx_ntp_553
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                                             # noqa: E402
from nsx_mcp.config import Config                                              # noqa: E402
from nsx_mcp.routes import match_route, ntp_headline, ntp_row                  # noqa: E402
from nsx_mcp.spec_index import ApiIndex                                        # noqa: E402
from nsx_mcp.tools import ToolService, slim_result                             # noqa: E402

MANAGER = "/api/v1"
REFUSED = {"error_code": 403, "error_message": "Forbidden"}


class Nsx(demo_dryrun.FakeNsx):
    """The demo manager with its node list and NTP answers replaced: `answers` maps a path to (status, body)."""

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


def ntp(servers, boot=True):
    return 200, {"service_name": "ntp", "service_properties": {"servers": servers, "start_on_boot": boot}}


def state(runtime, health="STABLE", reason=""):
    body = {"runtime_state": runtime, "health": health}
    if reason:
        body["reason"] = reason
    return 200, body


def three_nodes(**per_node):
    nodes = [{"id": f"n{i}", "display_name": f"ks-nsx9-mgr-0{i}", "manager_role": {"type": "ManagementClusterRoleConfig"}}
             for i in (1, 2, 3)]
    answers = {f"{MANAGER}/cluster/nodes": (200, {"results": nodes, "result_count": 3})}
    for i in (1, 2, 3):
        base = f"{MANAGER}/cluster/n{i}/node/services/ntp"
        config, status = per_node.get(f"n{i}", (ntp(["ntp1.rainbow.lab"]), state("running")))
        answers[base], answers[f"{base}/status"] = config, status
    return Nsx(answers)


def ask(question, fake=None, name=""):
    cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800, lean_tools=True,
                 read_only=True, spec_source="/nonexistent")
    svc = ToolService(cfg, ApiIndex(), fake or demo_dryrun.FakeNsx())
    kwargs = {"name": name} if name else {}
    return slim_result(asyncio.run(svc.query(request=question, limit=15, **kwargs)))


def table_of(out):
    return out["data"]["table"]


class TestWhichSentences(unittest.TestCase):

    def test_the_ntp_setting_or_its_state(self):
        # The issue's four sentences first, then other wordings.
        for q in ("NSX Manager NTP 서버 설정 보여줘", "NSX Manager NTP 상태", "NTP 서버 보여줘", "NSX NTP 설정 보여줘",
                  "NSX Manager 는 NTP 서버를 어디서 받아?", "nsx 매니저 ntp 서버 뭐야", "NSX 시간 동기화 서버 알려줘",
                  "NSX Manager NTP servers", "NTP 서비스 켜져 있어?", "ks-nsx9-mgr NTP 서버 알려줘", "NSX NTP서버 알려줘"):
            with self.subTest(q=q):
                self.assertEqual(getattr(match_route(q), "key", ""), "nsx_ntp", q)

    def test_not_a_how_to_a_time_problem_or_another_products_ntp(self):
        for q in ("NSX Manager NTP 서버 변경 방법", "NTP 서버 바꾸려면 어떻게 해?", "NSX NTP 서버 추가하는 법",
                  "NSX NTP 동기화가 안 돼", "NSX Manager 시간이 NTP 랑 어긋나 원인", "NTP 오류", "NTP 알람",
                  "NSX NTP 문서 알려줘", "vCenter NTP 서버", "ESXi 호스트 NTP 설정", "엣지 노드 NTP 서버",
                  "SDDC Manager NTP 설정", "Operations NTP 설정",
                  # Found by comparing the routes of every Korean sentence in the tests and regression files with main.
                  "NTP 로그 보여줘", "NTP 경고 로그 보여줘", "NTP 서버 설치 파일 다운로드 어디서 받아?",
                  "Installing and Automatically Upgrading VMware Tools Component (p.73) 보여줘"):
            with self.subTest(q=q):
                self.assertNotEqual(getattr(match_route(q), "key", ""), "nsx_ntp", q)

    def test_the_manager_status_stays(self):
        for q in ("NSX Manager 상태", "NSX 매니저 클러스터 상태 알려줘", "NSX 버전"):
            with self.subTest(q=q):
                self.assertEqual(getattr(match_route(q), "key", ""), "cluster_status", q)

    def test_the_chips_go_somewhere(self):
        out = ask("NSX Manager NTP 서버 설정 보여줘")
        for chip in out["next"]:
            with self.subTest(chip=chip):
                self.assertIsNotNone(match_route(chip), chip)
                self.assertNotEqual(match_route(chip).key, "nsx_ntp")


class TestTheAnswer(unittest.TestCase):

    def test_the_demo_manager(self):
        out = ask("NSX Manager NTP 서버 설정 보여줘")
        self.assertEqual(out["used"]["query"], "nsx_ntp")
        self.assertEqual(out["headline"], "NSX 매니저 NTP 서버 ntp1.rainbow.lab, 192.168.110.1 · 노드 1대 · "
                                          "NTP 서비스 모두 실행 중. 시각 오차는 이 API 에 없습니다(추정하지 않음).")
        self.assertIn("| ks-nsx9-mgr-01 | ntp1.rainbow.lab, 192.168.110.1 | 실행 중 | 예 |", table_of(out))

    def test_the_same_answer_for_the_issues_sentences(self):
        base = ask("NSX Manager NTP 서버 설정 보여줘")["headline"]
        for q in ("NSX Manager NTP 상태", "NTP 서버 보여줘", "NSX NTP 설정 보여줘", "NSX Manager 는 NTP 서버를 어디서 받아?"):
            with self.subTest(q=q):
                self.assertEqual(ask(q)["headline"], base)

    def test_the_managers_name_is_not_a_node_filter(self):
        # "ks-nsx9-mgr" names the manager cluster; the node is ks-nsx9-mgr-01 (the same rule as the backup, #453).
        base = ask("NSX Manager NTP 서버 설정 보여줘")
        for q, name in (("ks-nsx9-mgr NTP 서버 알려줘", ""), ("NSX Manager NTP 서버 설정 보여줘", "ks-nsx9-mgr")):
            with self.subTest(q=q, name=name):
                out = ask(q, name=name)
                self.assertEqual(out["used"]["query"], "nsx_ntp", out)
                self.assertEqual(out["headline"], base["headline"])

    def test_three_nodes_that_differ_one_stopped_one_refused(self):
        fake = three_nodes(n2=(ntp(["10.0.0.1"], boot=False), state("stopped")),
                           n3=((403, REFUSED), (403, REFUSED)))
        out = ask("NSX Manager NTP 상태", fake)
        head = out["headline"]
        self.assertTrue(head.startswith("NSX 매니저 NTP 서버가 노드마다 다릅니다(표) · 노드 3대 · "
                                        "NTP 서비스 실행 중 1 · 멈춤 1 · 상태 미확인 1 · 읽지 못한 노드 1: ks-nsx9-mgr-03"), head)
        table = table_of(out)
        for line in ("| ks-nsx9-mgr-01 | ntp1.rainbow.lab | 실행 중 | 예 |", "| ks-nsx9-mgr-02 | 10.0.0.1 | 멈춤 | 아니오 |",
                     "| ks-nsx9-mgr-03 | 읽지 못함 | 읽지 못함 |  |"):
            self.assertIn(line, table)

    def test_three_nodes_the_same(self):
        out = ask("NTP 서버 보여줘", three_nodes())
        self.assertTrue(out["headline"].startswith("NSX 매니저 NTP 서버 ntp1.rainbow.lab · 노드 3대 · NTP 서비스 모두 실행 중"),
                        out["headline"])

    def test_a_degraded_service_says_why(self):
        out = ask("NTP 서버 보여줘", three_nodes(n1=(ntp(["ntp1.rainbow.lab"]), state("running", "DEGRADED", "no reachable server"))))
        self.assertIn("| ks-nsx9-mgr-01 | ntp1.rainbow.lab | 실행 중 · DEGRADED (no reachable server) | 예 |", table_of(out))
        self.assertIn("NTP 서비스 실행 중 3", out["headline"])

    def test_no_servers(self):
        out = ask("NTP 서버 보여줘", three_nodes(**{f"n{i}": (ntp([]), state("running")) for i in (1, 2, 3)}))
        self.assertTrue(out["headline"].startswith("NSX 매니저 NTP 서버 설정 없음 · 노드 3대"), out["headline"])
        self.assertIn("| ks-nsx9-mgr-01 | (없음) | 실행 중 | 예 |", table_of(out))

    def test_a_refused_node_list_reads_the_connected_node(self):
        out = ask("NTP 서버 보여줘", Nsx({f"{MANAGER}/cluster/nodes": (403, REFUSED)}))
        self.assertIn("| 연결된 노드 | ntp1.rainbow.lab, 192.168.110.1 | 실행 중 | 예 |", table_of(out))
        self.assertIn("노드 1대", out["headline"])

    def test_everything_refused_is_said_not_made_up(self):
        out = ask("NTP 서버 보여줘", Nsx({f"{MANAGER}/cluster/nodes": (403, REFUSED),
                                          f"{MANAGER}/node/services/ntp": (403, REFUSED)}))
        self.assertNotIn("ntp1.rainbow.lab", str(out))
        self.assertFalse(out.get("ok", False) and "table" in (out.get("data") or {}), out)


class TestOtherSettingsAskedBeside(unittest.TestCase):
    """Admin QA of #558: "NSX Manager NTP 와 DNS 설정 보여줘" took this route and the answer said nothing of DNS."""

    def test_the_part_not_read_is_named(self):
        for q, said in (("NSX Manager NTP 와 DNS 설정 보여줘", "DNS 설정은 이 답에 없습니다(NTP 만 읽음)."),
                        ("NSX Manager 의 NTP, syslog 설정 보여줘", "syslog 설정은 이 답에 없습니다"),
                        ("NSX 매니저 NTP·DNS·SNMP 설정", "DNS·SNMP 설정은 이 답에 없습니다"),
                        ("NSX Manager NTP 서버와 타임존", "시간대 설정은 이 답에 없습니다"),
                        ("NSX Manager NTP 서버와 시간대 별도 설정 여부", "시간대 설정은 이 답에 없습니다")):
            with self.subTest(q=q):
                out = ask(q)
                self.assertTrue(out["headline"].startswith("NSX 매니저 NTP 서버"), out["headline"])
                self.assertIn(said, out["headline"])

    def test_an_ntp_only_sentence_has_no_such_line(self):
        # "시간대별" is "by time slot", not the time-zone setting (#656 N-09, A's check on #558).
        for q in ("NSX Manager NTP 서버 설정 보여줘", "NTP 서버 보여줘", "ks-nsx9-mgr NTP 서버",
                  "NSX Manager NTP 시간대별 상태", "NSX Manager NTP 시간대 별 상태"):
            with self.subTest(q=q):
                self.assertNotIn("설정은 이 답에 없습니다", ask(q)["headline"])


class TestTheRows(unittest.TestCase):

    def test_unread_rows(self):
        rows = [ntp_row("a", {"error": "x"}, {"error": "x"})]
        self.assertEqual(rows[0], {"node": "a", "servers": "읽지 못함", "service": "읽지 못함", "start_on_boot": ""})
        self.assertEqual(ntp_headline(rows), "NSX 매니저 NTP 설정을 읽지 못했습니다 · 노드 1대 · NTP 서비스 실행 중 0 · "
                                             "상태 미확인 1 · 읽지 못한 노드 1: a. 시각 오차는 이 API 에 없습니다(추정하지 않음).")


if __name__ == "__main__":
    unittest.main()
