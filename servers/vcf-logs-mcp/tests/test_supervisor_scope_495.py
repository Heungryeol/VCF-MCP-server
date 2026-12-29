"""#495: a Kubernetes sentence asked of logs_incident picks among the Supervisor's own alerts and reads its
nodes' logs; a pod state named in the sentence (CrashLoopBackOff) is searched as text.

159, 2026-11-11 (VKS 32 sentences): "Supervisor 심각 문제 원인" was answered with the vSAN cluster's vMotion ping
alert while ks-sup01 had a Critical alert of its own, and "CrashLoopBackOff 원인 로그" either with that same vSAN
alert (logs_incident) or with every host's error candidates and no word on whether a line held the state.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from test_logs import (ALERTS, CHILDREN, FakeClient, K8S_ESX_NODE, K8S_VM_NODE, LINES, MIN, NOW, RESOURCES, R,  # noqa: E402
                       line, run, service)
from logs_mcp.service import SUPERVISOR, SUPERVISOR_ALERT_SCOPES, SUPERVISOR_ONLY, k8s_states   # noqa: E402


def RA(i, name, kind, adapter):
    r = R(i, name, kind)
    r["resourceKey"]["adapterKindKey"] = adapter
    return r


VM = K8S_VM_NODE["resourceKey"]["name"]
SUP = RA("s1", "ks-sup01", "SupervisorCluster", "SupervisorAdapter")
VSAN = RA("vs1", "vSAN Cluster(ks-mgmt-cl01)", "VirtualSANDCCluster", "VirtualAndPhysicalSANAdapter")
RES = RESOURCES + [SUP, VSAN, K8S_VM_NODE, K8S_ESX_NODE]
VSAN_ALERT = {"alertId": "v1", "alertDefinitionName": "vSAN vMotion ping test failed", "alertLevel": "CRITICAL",
              "status": "ACTIVE", "resourceId": "vs1", "startTimeUTC": NOW - 10 * MIN}
SUP_ALERT = {"alertId": "s1", "alertDefinitionName": "Operations for Networks-Supervisor Cluster status is not healthy",
             "alertLevel": "CRITICAL", "status": "ACTIVE", "resourceId": "s1", "startTimeUTC": NOW - 40 * MIN}
K8S_LINES = LINES + [
    line(VM, 'kubelet: E1111 pod_workers.go:1301] "Error syncing pod, skipping" err="failed to StartContainer for web '
             'with CrashLoopBackOff: back-off 5m0s restarting failed container"', 12),
    line(VM, "kube-apiserver: E1111 error: etcdserver: request timed out", 30),
    line("esx09.rainbow.lab", "spherelet: pod web-1 failed to start", 25),
    line("esx09.rainbow.lab", "vmkernel: vsan: vMotion ping failed to 10.0.0.9", 9),
    line("esx08.rainbow.lab", "vmkernel: vsan: vMotion ping failed to 10.0.0.9", 9),
]
KIDS = dict(CHILDREN, vs1=[R("h8", "esx08.rainbow.lab", "HostSystem")])
NODES = [VM, "esx09.rainbow.lab"]


def client(alerts=(VSAN_ALERT, SUP_ALERT), resources=RES, cls=FakeClient):
    return cls(K8S_LINES, alerts=list(alerts), resources=resources, children=KIDS)


def alert_scopes(c):
    return [j.get("resource-query") for _m, path, _p, j in c.ops_calls if path == "/alerts/query"]


class IgnoresTheScope(FakeClient):
    """A build whose alert query does not filter by adapter or kind."""

    async def ops(self, method, path, params=None, json=None):
        if path == "/alerts/query" and json:
            json = {k: v for k, v in json.items() if k != "resource-query"}
        return await super().ops(method, path, params, json)


class TestSupervisorAlertScope(unittest.TestCase):
    Q = "Supervisor 심각 문제 원인"

    def test_with_no_node_nothing_is_said_of_its_logs(self):
        """An alert of another time than the one asked: its logs are not read here, and were said to stand around it."""
        out = run(service(client(resources=RESOURCES + [SUP])).incident("그제 " + self.Q))
        self.assertIn("에 시작한 알림이 아님", out["reply"])
        self.assertIn("로그를 읽을 호스트를 정하지 못함", out["reply"])
        self.assertIn("지금 진행 중이라 고른 것임.", out["reply"])
        self.assertNotIn("앞뒤의 것임", out["reply"])

    def test_the_supervisors_alert_answers_not_the_worst_alert_anywhere(self):
        c = client()
        out = run(service(c).incident(self.Q))
        head = out["reply"].splitlines()[0]
        self.assertTrue(head.startswith(SUPERVISOR_ONLY + "알림(Alert) Operations for Networks-Supervisor Cluster"), head)
        self.assertIn("대상(Object) ks-sup01 (SupervisorCluster)", head)
        self.assertEqual(out["used"]["alert"], "s1")
        self.assertNotIn("vSAN vMotion ping test failed", out["reply"])
        self.assertNotIn("범위로 쓰지 않음", out["reply"])

    def test_its_nodes_logs_are_read_the_esxi_ones_for_their_kubernetes_lines(self):
        out = run(service(client()).incident(self.Q))
        self.assertEqual(out["used"]["hosts"], NODES)
        self.assertIn("로그는 Supervisor 노드(Kubernetes nodes) 2대에서 읽음(ESXi 노드는 spherelet·파드 줄만).", out["reply"])
        self.assertIn("로그(Logs) Supervisor 노드(Kubernetes nodes) 2대 ", out["reply"])
        self.assertIn("CrashLoopBackOff", out["reply"])
        self.assertIn("etcd", out["reply"])
        # esx09 is a Supervisor node and a vSAN host: its vsan line is not a Kubernetes line.
        self.assertNotIn("vMotion ping failed", out["reply"])

    def test_every_alert_query_carries_the_supervisor_scope(self):
        c = client()
        run(service(c).incident(self.Q))
        asked = alert_scopes(c)
        self.assertTrue(asked)
        for rq in asked:
            self.assertIn(rq, SUPERVISOR_ALERT_SCOPES)
        for scope in SUPERVISOR_ALERT_SCOPES:
            self.assertIn(scope, asked)

    def test_no_supervisor_alert_is_said_and_its_logs_are_read(self):
        out = run(service(client(alerts=[VSAN_ALERT])).incident(self.Q))
        first = out["reply"].split("\n\n")[0]
        self.assertIn("대상 VKS·Supervisor 객체, 심각도 CRITICAL/IMMEDIATE: 0건", first)
        self.assertIn("다른 객체의 가장 심각한 알림으로 대신 답하지 않음", first)
        self.assertNotIn("vSAN vMotion ping test failed", out["reply"])
        self.assertNotIn("alert", out["used"])
        night = run(service(client(alerts=[VSAN_ALERT])).incident("야간 " + self.Q))["reply"]
        self.assertTrue(night.startswith("말한 때 중 '야간' 은(는) "), night[:120])
        self.assertEqual(out["used"]["hosts"], NODES)

    def test_no_supervisor_alert_and_no_node_reads_no_host_at_all(self):
        c = client(alerts=[VSAN_ALERT], resources=RESOURCES + [VSAN])
        out = run(service(c).incident(self.Q))
        self.assertIn("0건", out["reply"])
        self.assertIn("로그는 읽지 않음", out["reply"])
        self.assertEqual(c.bodies, [])

    def test_an_alert_with_no_node_list_stands_and_no_other_host_is_read(self):
        c = client(resources=RESOURCES + [SUP, VSAN])
        out = run(service(c).incident(self.Q))
        self.assertIn("알림(Alert) Operations for Networks-Supervisor Cluster", out["reply"])
        self.assertIn("로그를 읽을 호스트를 정하지 못함", out["reply"])
        self.assertEqual(c.bodies, [])

    def test_a_build_that_ignores_the_scope_does_not_pass_another_objects_alert(self):
        # The vSAN alert is newer, so it sorts first among the Criticals the unfiltered query returns.
        out = run(service(client(cls=IgnoresTheScope)).incident(self.Q))
        self.assertEqual(out["used"]["alert"], "s1")
        self.assertIn("(조건에 맞는 알림 1건", out["reply"])
        out = run(service(client(alerts=[VSAN_ALERT], cls=IgnoresTheScope)).incident(self.Q))
        self.assertIn("대상 VKS·Supervisor 객체", out["reply"])
        self.assertNotIn("vSAN vMotion ping test failed", out["reply"])

    def test_an_alert_on_one_node_reads_that_node(self):
        res = [r for r in RES if r["identifier"] not in ("k1", "k2")] + [
            RA("k1", VM, "KubernetesNode", "SupervisorAdapter"),
            RA("k2", "esx09.rainbow.lab", "KubernetesNode", "SupervisorAdapter")]
        node = {"alertId": "n1", "alertDefinitionName": "Kubernetes node is not ready", "alertLevel": "CRITICAL",
                "status": "ACTIVE", "resourceId": "k2", "startTimeUTC": NOW - 5 * MIN}
        out = run(service(client(alerts=[VSAN_ALERT, SUP_ALERT, node], resources=res)).incident(self.Q))
        self.assertEqual(out["used"]["alert"], "n1")
        self.assertEqual(out["used"]["hosts"], ["esx09.rainbow.lab"])
        self.assertIn("로그(Logs) esx09 (Supervisor 노드) ", out["reply"])

    def test_a_named_object_and_a_sentence_without_kubernetes_are_as_before(self):
        out = run(service(client(alerts=ALERTS + [VSAN_ALERT, SUP_ALERT])).incident("esx08 심각 알림 원인 로그", "esx08"))
        self.assertTrue(out["reply"].startswith("알림(Alert) GPU is not responding"), out["reply"][:80])
        c = client()
        out = run(service(c).incident("심각 알림 원인 분석해줘"))
        self.assertEqual(out["used"]["alert"], "v1")
        self.assertEqual(alert_scopes(c), [None, None])


class TestPodStateWord(unittest.TestCase):
    def test_the_words_and_only_whole_ones(self):
        self.assertEqual(k8s_states("CrashLoopBackOff 원인 로그"), ("CrashLoopBackOff",))
        self.assertEqual(k8s_states("파드가 oomkilled 됐어, imagepullbackoff 도"), ("ImagePullBackOff", "OOMKilled"))
        for q in ("esx08 OOM 로그", "파드가 계속 재시작되는 원인", "BackOff 가 뭐야", "xCrashLoopBackOff2"):
            with self.subTest(q):
                self.assertEqual(k8s_states(q), ())
        # Kubernetes sentences: the Supervisor's nodes are the scope.
        self.assertTrue(SUPERVISOR.search("CrashLoopBackOff 원인 로그"))
        self.assertFalse(SUPERVISOR.search("esx08 OOM 로그"))

    def test_the_state_is_searched_as_text_on_the_supervisors_nodes(self):
        out = run(service(client()).query("CrashLoopBackOff 원인 로그"))
        head = out["reply"].splitlines()[0]
        self.assertTrue(head.startswith("로그(Logs) Supervisor 노드(Kubernetes nodes) 2대"), head)
        self.assertIn("본문에 CrashLoopBackOff 포함(text has)", head)
        self.assertIn("그 말이 든 줄 1줄", head)
        self.assertEqual(out["used"]["hosts"], NODES)
        # Only the line that holds it: not the etcd line of the same node, not esx08's GPU lines.
        self.assertNotIn("etcd", out["reply"])
        self.assertNotIn("Xid", out["reply"])

    def test_no_line_with_the_state_is_said_as_zero_lines(self):
        head = run(service(client()).query("OOMKilled 원인 로그"))["reply"].splitlines()[0]
        self.assertIn("본문에 OOMKilled 포함(text has)", head)
        self.assertIn("그 말이 든 줄 0줄", head)

    def test_asked_of_logs_incident_it_is_the_same_search_and_no_alert(self):
        c = client()
        out = run(service(c).incident("CrashLoopBackOff 원인 로그"))
        lead, _, rest = out["reply"].partition("\n\n")
        self.assertEqual(lead, "문장의 CrashLoopBackOff 는 Operations 알림 이름이 아니라 Supervisor 노드 로그 본문에서 찾음"
                               "(searched in the Supervisor's log text).")
        self.assertIn("그 말이 든 줄 1줄", rest.splitlines()[0])
        self.assertNotIn("알림(Alert)", out["reply"])
        self.assertNotIn("alert", out["used"])
        self.assertEqual(alert_scopes(c), [])

    def test_a_state_in_an_alert_sentence_keeps_the_alert_path_within_the_supervisor(self):
        out = run(service(client()).incident("파드 CrashLoopBackOff 심각 알림 원인"))
        self.assertEqual(out["used"]["alert"], "s1")


class NodeListFails(FakeClient):
    """Operations answers every read but the Supervisor's KubernetesNode list (503)."""

    async def ops(self, method, path, params=None, json=None):
        if path == "/resources" and (params or {}).get("resourceKind") == "KubernetesNode":
            from logs_mcp.api_client import LogsError
            raise LogsError("ops", "HTTP 503 /resources", 503)
        return await super().ops(method, path, params, json)


class TestAdminQaFixes503(unittest.TestCase):
    """관리자 QA #503 의 1차 수정 / first-pass fixes for the admin's QA on #503."""

    def test_an_unread_node_list_is_not_said_as_no_node(self):
        # QA-1: 알림 0건 + 노드 목록 503 이 "찾지 못해(no Supervisor node found)" 로 나가 어댑터 문제로 읽혔다.
        c = client(alerts=[VSAN_ALERT], cls=NodeListFails)
        out = run(service(c).incident("Supervisor 심각 문제 원인"))
        self.assertIn("Supervisor 노드 목록을 Operations 에서 읽지 못해(node list unreadable) 로그는 읽지 않음", out["reply"])
        self.assertNotIn("찾지 못해", out["reply"])
        self.assertEqual(c.bodies, [])

    def test_silent_control_plane_vms_are_said_as_no_logs_received(self):
        # QA-2: 제어 VM 이 한 줄도 안 보내고 esx09 는 vSAN 줄만 보낼 때 "그 말이 든 줄 0줄 -- 다른 로그의 수집과는
        # 별개" 였다. 제어 VM 의 syslog 전달이 확인할 곳이다. / The control-plane VMs sent nothing: say no logs received.
        quiet = LINES + [line("esx09.rainbow.lab", "vmkernel: vsan: vMotion ping failed to 10.0.0.9", 9)]
        c = FakeClient(quiet, alerts=[VSAN_ALERT, SUP_ALERT], resources=RES, children=KIDS)
        for ask in (lambda svc: svc.query("CrashLoopBackOff 원인 로그"), lambda svc: svc.incident("CrashLoopBackOff 원인 로그")):
            out = run(ask(service(c)))
            self.assertIn("받은 로그 0줄", out["reply"])
            self.assertIn("로그 전달(syslog)", out["reply"])
            self.assertNotIn("다른 로그는 들어옴", out["reply"])

    def test_a_topic_missing_from_lines_that_came_in_says_the_rest_came_in(self):
        # 제어 VM 이 다른 줄은 보냈으면 "이 기간 로그 N줄 중 … 0줄 … 다른 로그는 들어옴" / other lines did come in
        head = run(service(client()).query("OOMKilled 원인 로그"))["reply"].splitlines()[0]
        self.assertRegex(head, r"이 기간 로그 \d+줄 중 그 말이 든 줄 0줄")
        self.assertIn("다른 로그는 들어옴", head)


class TestAdminReQa503(unittest.TestCase):
    """관리자 재QA #503 의 후속(503-1) / follow-up for the admin's re-QA on #503 (503-1): the window count's ESXi part is
    the ESXi nodes' Kubernetes lines, not the lines that also hold the phrase."""

    def ask(self, lines):
        c = FakeClient(lines, alerts=[VSAN_ALERT, SUP_ALERT], resources=RES, children=KIDS)
        return run(service(c).query("CrashLoopBackOff 원인 로그"))["reply"].splitlines()[0]

    def test_a_kubernetes_line_from_an_esxi_node_is_a_line_received(self):
        # The control-plane VMs sent nothing; esx09 sent a spherelet line without the word.
        head = self.ask(LINES + [line("esx09.rainbow.lab", "spherelet: pod web-1 failed to start", 25)])
        self.assertIn("이 기간 로그 1줄 중 그 말이 든 줄 0줄", head)
        self.assertIn("다른 로그는 들어옴", head)
        self.assertNotIn("받은 로그 0줄", head)

    def test_the_window_counts_every_kubernetes_line_of_the_esxi_nodes(self):
        # Two spherelet lines, one with the word: the window is 2, not the 1 that holds the word.
        head = self.ask(LINES + [line("esx09.rainbow.lab", "spherelet: pod web-1 failed to start", 25),
                                 line("esx09.rainbow.lab", "spherelet: pod web-2 CrashLoopBackOff back-off restarting", 20)])
        self.assertIn("이 기간 로그 2줄 중 그 말이 든 줄 1줄", head)

    def test_other_esxi_lines_are_still_not_counted(self):
        # vSAN lines of an ESXi node are no Kubernetes line: still "받은 로그 0줄" (QA-2 holds).
        head = self.ask(LINES + [line("esx09.rainbow.lab", "vmkernel: vsan: vMotion ping failed to 10.0.0.9", 9)])
        self.assertIn("받은 로그 0줄", head)


if __name__ == "__main__":
    unittest.main()
