"""#657 L-02·L-03·L-04: which words pick the topic and the alert scope.

L-02 (#533 P-1): "harbor-01 로그 오류" -- the `harbor` inside the host's name turned the Supervisor service topic on,
  the search ran for harbor/velero/tkg-controller in harbor-01's lines and found 0, and nginx's timeout lines were
  hidden behind "그 말이 든 줄 0줄 ... 다른 로그는 들어옴".
L-03 (#532 QA-8): "vCenter Supervisor 심각 알림 원인" -- the vCenter word scoped the alert to the appliance before the
  Supervisor word could, and the answer was the vCenter appliance's disk alert.
L-04 (#532 QA-7): "VKS 알림 원인", "Supervisor 긴급 알림 원인" -- the gateway (handover) sends them here; these are the
  product half: logs_incident answers them inside the Supervisor's scope.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from test_logs import LINES, MIN, NOW, RESOURCES, Config, FakeClient, LogsService, PatternIndex, R, line, run, service  # noqa: E402
from test_supervisor_scope_495 import K8S_LINES, KIDS, NODES, RES, SUP_ALERT, VSAN_ALERT, NodeListFails        # noqa: E402
from logs_mcp.service import SERVICE_TOPIC, SUPERVISOR_ONLY, topic_terms                                          # noqa: E402

HARBOR = "harbor-01.rainbow.lab"
NGINX = [line(HARBOR, "nginx: upstream timed out (110: Connection timed out) while reading response header", 5),
         line(HARBOR, "nginx: connect() failed (111: Connection refused) while connecting to upstream", 6)]
SVC = [line("423c8ee791df214a01895a643bacd3ab", "harbor-core: ERROR: failed to connect to registry db", 15)]


def head_of(out):
    return next(x for x in out["reply"].splitlines() if x.startswith("로그(Logs)"))


class TestAServiceWordInsideAHostName(unittest.TestCase):
    """L-02."""

    def ask(self, request, name=""):
        c = FakeClient(LINES + NGINX + SVC, resources=RESOURCES + [R("hb", "harbor-01", "VirtualMachine")])
        return run(service(c).query(request, name))

    def test_harbor_01s_error_lines_answer_not_the_services_zero(self):
        for name in ("", "harbor-01"):
            with self.subTest(name=name):
                out = self.ask("harbor-01 로그 오류", name)
                head = head_of(out)
                self.assertNotIn("Supervisor 서비스", head)
                self.assertNotIn("그 말이 든 줄 0줄", head)
                self.assertIn("오류 후보 2줄", head)
                self.assertIn("upstream timed out", out["reply"])

    def test_a_host_like_name_in_the_sentence_does_not_name_the_service_topic(self):
        for q in ("harbor-01 로그 오류", "Harbor-01 로그 오류", "harbor01 로그 보여줘", "harbor-01.rainbow.lab 오류",
                  "harbor.rainbow.lab 로그 오류", "velero-02 오류 로그", "ks-tkg-01 로그 오류"):
            with self.subTest(q=q):
                self.assertEqual(topic_terms(q), ("", ()))

    def test_the_service_word_said_on_its_own_still_names_the_topic(self):
        for q in ("harbor 로그 오류", "Harbor 로그에 오류 있어?", "velero 백업 오류 로그", "tkg-controller 로그",
                  "harbor-core 로그 오류",            # a pod's name (no digit, no domain): not a host's
                  "harbor-01 의 harbor 로그 오류",      # the word said again outside the name
                  "esx08 harbor 로그 오류"):
            with self.subTest(q=q):
                self.assertEqual(topic_terms(q)[0], SERVICE_TOPIC)

    def test_a_pod_name_with_its_hash_or_ordinal_keeps_the_service_topic(self):
        # R678-4: real pod names carry a ReplicaSet hash and a 5-character suffix (Deployment) or an ordinal
        # (StatefulSet), so they have digits and looked host-like; the topic was lost for them.
        for q in ("harbor-core-5d9f8c7b6-x2k4p 로그 오류", "harbor-jobservice-0 로그", "harbor-database-0 오류 로그",
                  "velero-7b9c4d-abcde 로그 오류", "tkg-controller-manager-6c8f9 로그"):
            with self.subTest(q=q):
                self.assertEqual(topic_terms(q)[0], SERVICE_TOPIC)
        # Host shapes stay hosts: a zero-padded number, a domain, a name that does not start with the service word.
        for q in ("harbor-01 로그 오류", "harbor-node-01 로그", "harbor-02.rainbow.lab 로그", "ks-harbor-core-0 로그"):
            with self.subTest(q=q):
                self.assertEqual(topic_terms(q), ("", ()))

    def test_a_vm_numbered_like_a_statefulset_or_with_a_short_suffix_stays_a_host(self):
        # R678r2-1: the round-1 pod shape (any ordinal, any 5 characters with a digit) took these VM and appliance names
        # for pods, and "harbor-vm-1 로그 오류" was again "주제 Supervisor 서비스 … 그 말이 든 줄 0줄" (L-02).
        for q in ("harbor-vm-1 로그 오류", "harbor-node-1 로그 오류", "tkg-mgmt-1 로그 오류", "tkg-cp-3 로그 오류",
                  "velero-srv-2 로그 오류", "harbor-prod-12 로그 오류", "harbor-esx-10 로그 오류", "harbor-prod-web01 로그 오류",
                  "harbor-prd-vm001 로그 오류", "velero-backup-srv01 로그 오류", "harbor-vm-0 로그 오류"):
            with self.subTest(q=q):
                self.assertEqual(topic_terms(q), ("", ()))
        # The pod shapes Kubernetes makes still keep the topic: a ReplicaSet hash, a DaemonSet's 5, Harbor's StatefulSets.
        for q in ("harbor-registry-7c9d5b8f4-q8w2z 로그", "velero-node-agent-x2k4p 로그", "harbor-trivy-0 로그",
                  "harbor-redis-0 로그"):
            with self.subTest(q=q):
                self.assertEqual(topic_terms(q)[0], SERVICE_TOPIC)

    def test_harbor_vm_1s_error_lines_answer_not_the_services_zero(self):
        # R678r2-1, the answer: the reviewer's repro with nginx timeout lines on the VM, asked with and without the name.
        for vm in ("harbor-vm-1", "harbor-prod-web01", "tkg-mgmt-1"):
            nginx = [line(f"{vm}.rainbow.lab", t, 5 + i) for i, t in enumerate(
                ("nginx: upstream timed out (110: Connection timed out) while reading response header",
                 "nginx: connect() failed (111: Connection refused) while connecting to upstream"))]
            for name in ("", vm):
                with self.subTest(vm=vm, name=name):
                    c = FakeClient(LINES + nginx + SVC, resources=RESOURCES + [R("hb", vm, "VirtualMachine")])
                    out = run(service(c).query(f"{vm} 로그 오류", name))
                    head = head_of(out)
                    self.assertNotIn("Supervisor 서비스", head)
                    self.assertNotIn("그 말이 든 줄 0줄", head)
                    self.assertIn("오류 후보 2줄", head)
                    self.assertIn("upstream timed out", out["reply"])

    def test_another_topic_inside_the_sentence_is_as_before(self):
        self.assertEqual(topic_terms("esx08 vMotion 로그")[0], "vMotion")
        self.assertEqual(topic_terms("harbor-01 vmkernel 로그")[0], "vmkernel")

    def test_the_unnamed_service_question_is_as_before(self):
        out = run(service(FakeClient(LINES + NGINX + SVC, resources=RESOURCES)).query("harbor 로그 오류"))
        head = head_of(out)
        self.assertIn("주제 Supervisor 서비스", head)
        self.assertIn("그 말이 든 줄 1줄", head)

    def test_the_name_field_alone_is_as_before(self):
        head = head_of(self.ask("로그 오류", "harbor-01"))
        self.assertTrue(head.startswith("로그(Logs) harbor-01 "), head)
        self.assertIn("오류 후보 2줄", head)


VC_HOST = "ks-vcs9-mgmt.rainbow.lab"
VC_ALERT = {"alertId": "vc1", "alertDefinitionName": "Disk space usage on the vCenter appliance is critical",
            "alertLevel": "CRITICAL", "status": "ACTIVE", "resourceId": "vcvm", "startTimeUTC": NOW - 5 * MIN}
VC_RES = RES + [R("vcvm", "ks-vcs9-mgmt", "VirtualMachine")]
VC_LINES = K8S_LINES + [line(VC_HOST, "vpxd: error: /storage/log is 98% full", 4)]


def vc_service(alerts):
    cfg = Config(ops_host="ops", ops_user="u", ops_password="p", max_response_chars=2800,
                 product_hosts={"vcenter": VC_HOST})
    c = FakeClient(VC_LINES, alerts=list(alerts), resources=VC_RES, children=KIDS)
    return LogsService(cfg, PatternIndex.load([]), c), c


class TestTheSupervisorWordBeforeTheVCenterWord(unittest.TestCase):
    """L-03."""

    Q = "vCenter Supervisor 심각 알림 원인"

    def test_the_supervisors_alert_answers_not_the_vcenter_appliances(self):
        svc, _ = vc_service([VSAN_ALERT, SUP_ALERT, VC_ALERT])
        out = run(svc.incident(self.Q))
        head = out["reply"].splitlines()[0]
        self.assertTrue(head.startswith(SUPERVISOR_ONLY), head)
        self.assertIn("대상(Object) ks-sup01 (SupervisorCluster)", head)
        self.assertEqual(out["used"]["alert"], "s1")
        self.assertEqual(out["used"]["hosts"], NODES)
        self.assertNotIn("Disk space usage on the vCenter appliance", out["reply"])

    def test_no_supervisor_alert_reads_the_supervisors_nodes_not_the_appliance(self):
        svc, c = vc_service([VC_ALERT])
        out = run(svc.incident(self.Q))
        self.assertIn("대상 VKS·Supervisor 객체, 심각도 CRITICAL/IMMEDIATE: 0건", out["reply"])
        self.assertNotIn("Disk space usage on the vCenter appliance", out["reply"])
        self.assertEqual(out["used"]["hosts"], NODES)
        self.assertNotIn("98% full", out["reply"])

    def test_the_other_word_orders_and_spellings_are_the_same(self):
        for q in ("Supervisor vCenter 심각 알림 원인", "vcenter 의 VKS 심각 알림 원인", "VCSA Supervisor 심각 알림 원인"):
            with self.subTest(q=q):
                svc, _ = vc_service([VSAN_ALERT, SUP_ALERT, VC_ALERT])
                self.assertEqual(run(svc.incident(q))["used"]["alert"], "s1")

    def test_the_vcenter_sentence_without_kubernetes_is_as_before(self):
        svc, _ = vc_service([VSAN_ALERT, SUP_ALERT, VC_ALERT])
        out = run(svc.incident("vCenter 심각 알림 원인"))
        self.assertEqual(out["used"]["alert"], "vc1")
        self.assertNotIn(SUPERVISOR_ONLY, out["reply"])

    def test_with_no_supervisor_at_all_the_vcenter_word_scopes_as_before(self):
        # R678-3: "vCenter Supervisor 활성화 실패 알림 원인" is asked when there is no Supervisor yet; its cause is in
        # vCenter's wcpsvc log. With no Supervisor alert and no Supervisor node, the vCenter word decides as on main,
        # and the first line says why.
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p", max_response_chars=2800,
                     product_hosts={"vcenter": VC_HOST})
        lines = LINES + [line(VC_HOST, "wcpsvc: error: Failed to enable Supervisor on cluster domain-c8: "
                                       "Workload Management enable failed", 4)]
        res = RESOURCES + [R("vcvm", "ks-vcs9-mgmt", "VirtualMachine")]
        svc = LogsService(cfg, PatternIndex.load([]), FakeClient(lines, alerts=[VC_ALERT], resources=res))
        out = run(svc.incident("vCenter Supervisor 활성화 실패 알림 원인"))
        first = out["reply"].split("\n\n")[0]
        self.assertTrue(first.startswith("VCF Operations 에서 Supervisor 객체·알림·노드를 찾지 못해"), first)
        self.assertEqual(out["used"]["hosts"], ["ks-vcs9-mgmt"])
        self.assertIn("wcpsvc", out["reply"])
        self.assertNotIn("로그는 읽지 않음", out["reply"])
        # Without a product word the answer is as before: no Supervisor, no host read.
        c = FakeClient(lines, alerts=[VC_ALERT], resources=res)
        out = run(LogsService(cfg, PatternIndex.load([]), c).incident("Supervisor 활성화 실패 알림 원인"))
        self.assertIn("로그는 읽지 않음", out["reply"])
        self.assertEqual(c.bodies, [])

    def test_an_unread_node_list_does_not_hand_the_sentence_to_vcenter(self):
        # R678r2-4: with the Supervisor there and only its KubernetesNode list failing (503), round 2 handed the sentence to
        # the vCenter word and answered with the appliance's disk alert -- L-03's wrong answer. Unread is not "none".
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p", max_response_chars=2800,
                     product_hosts={"vcenter": VC_HOST})
        c = NodeListFails(VC_LINES, alerts=[VSAN_ALERT, VC_ALERT], resources=VC_RES, children=KIDS)
        out = run(LogsService(cfg, PatternIndex.load([]), c).incident(self.Q))
        self.assertIn("노드 목록을 Operations 에서 읽지 못해(node list unreadable) 로그는 읽지 않음", out["reply"])
        self.assertNotIn("Disk space usage on the vCenter appliance", out["reply"])
        self.assertNotIn("범위로 답함", out["reply"])
        self.assertEqual(c.bodies, [])

    def test_a_named_object_still_wins_over_the_supervisor_word(self):
        svc, _ = vc_service([VSAN_ALERT, SUP_ALERT, VC_ALERT])
        out = run(svc.incident("ks-vcs9-mgmt Supervisor 심각 알림 원인", "ks-vcs9-mgmt"))
        self.assertEqual(out["used"]["alert"], "vc1")


class TestSupervisorAlertCausesOfEverySeverity(unittest.TestCase):
    """L-04, the product half: what logs_incident answers once the gateway sends these sentences here."""

    def ask(self, q, alerts=(VSAN_ALERT, SUP_ALERT)):
        c = FakeClient(K8S_LINES, alerts=list(alerts), resources=RES, children=KIDS)
        return run(service(c).incident(q))

    def test_an_alert_cause_with_no_severity_is_the_supervisors_worst_alert(self):
        for q in ("VKS 알림 원인", "Supervisor 알림 이유", "파드 알림 원인"):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertTrue(out["reply"].startswith(SUPERVISOR_ONLY), out["reply"][:120])
                self.assertEqual(out["used"]["alert"], "s1")
                self.assertEqual(out["used"]["hosts"], NODES)

    def test_an_immediate_alert_cause_looks_at_immediate_alerts_of_the_supervisor(self):
        imm = dict(SUP_ALERT, alertId="s2", alertLevel="IMMEDIATE")
        out = self.ask("Supervisor 긴급 알림 원인", alerts=(VSAN_ALERT, SUP_ALERT, imm))
        self.assertEqual(out["used"]["alert"], "s2")
        self.assertIn("심각도 IMMEDIATE", out["reply"])
        out = self.ask("Supervisor 긴급 알림 원인", alerts=(VSAN_ALERT, SUP_ALERT))
        self.assertIn("대상 VKS·Supervisor 객체, 심각도 IMMEDIATE: 0건", out["reply"])
        self.assertNotIn("vSAN vMotion ping test failed", out["reply"])


if __name__ == "__main__":
    unittest.main()
