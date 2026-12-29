"""#850 L-04c and L-11: a name is told apart by what Operations and the store know of it, not by its shape.

L-04c (#678 R678r3-2~4): harbor-prd-srv42, tkg-mgmt-ctrl2, harbor-db-1 and a Cluster API node VM have a pod's shape
(_POD_NAME); a Supervisor controller pod lost its topic; an empty Supervisor node list handed a Supervisor question to
vCenter while Operations had the Supervisor. L-11 (#533 F2): a real host called "harbor" (an air-gapped site's
standalone registry VM) was read as the Supervisor service and its own lines were never read."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from test_logs import FakeClient, KeywordClient, LINES, RESOURCES, R, line, run, service   # noqa: E402

VM = "423c8ee7aa11bb22cc33dd44ee55ff66"
HARBOR_LINE = line("harbor.airgap.local", "nginx: error: upstream timed out (110: Connection timed out)", 10)
SUP_HARBOR = line("harbor-core-1.rainbow.lab", "harbor-core: error: registry db connection refused", 12)


def head(out):
    return out["reply"].split("\n\n")[0]


class TestAHostCalledHarbor(unittest.TestCase):
    """L-11."""

    def ask(self, request, lines, client=FakeClient, extra=()):
        return run(service(client(LINES + lines, resources=RESOURCES + list(extra))).query(request, "harbor"))

    def test_a_host_called_harbor_that_sent_lines_is_read_as_a_host(self):
        for client in (FakeClient, KeywordClient):
            for request in ("harbor 로그 오류", "harbor 로그 보여줘 최근 24시간 오류"):
                with self.subTest(f"{client.__name__} {request}"):
                    out = self.ask(request, [HARBOR_LINE, SUP_HARBOR], client)
                    self.assertIn("(read as a host)", head(out))
                    self.assertIn("upstream timed out", out["reply"])
                    self.assertNotIn("registry db connection refused", out["reply"])
                    self.assertNotIn("주제 Supervisor 서비스", out["reply"])

    def test_the_hint_names_the_service_asked(self):
        # R910 P3-1: a host called velero was told to ask about Harbor.
        out = run(service(FakeClient(LINES + [line("velero", "minio: error: disk full", 9)], resources=RESOURCES))
                  .query("velero 로그 오류", "velero"))
        self.assertIn("(read as a host)", head(out))
        self.assertIn("'Supervisor velero 로그 오류'", head(out))
        self.assertNotIn("Harbor", head(out))

    def test_a_named_host_in_the_sentence_is_read_as_before(self):
        # R910 P3-3 M11: "harbor.airgap.local 로그 오류" with name="harbor" -- the sentence's host is read (#504 F4).
        out = run(service(FakeClient(LINES + [HARBOR_LINE], resources=RESOURCES))
                  .query("harbor.airgap.local 로그 오류", "harbor"))
        self.assertNotIn("Supervisor 서비스 낱말이지만", out["reply"])
        self.assertIn("upstream timed out", out["reply"])

    def test_without_such_a_host_harbor_is_the_service(self):
        # A Supervisor's Harbor sends under its nodes' names: a tokenising store matches "harbor" inside
        # harbor-core-1.rainbow.lab, and that is no host called harbor.
        for client in (FakeClient, KeywordClient):
            with self.subTest(client.__name__):
                out = self.ask("harbor 로그 오류", [SUP_HARBOR], client)
                self.assertIn("(read as a Supervisor service", head(out))
                self.assertNotIn("(read as a host)", out["reply"])

    def test_a_sentence_that_names_kubernetes_keeps_the_service(self):
        for request in ("Supervisor harbor 로그 오류", "harbor 파드 로그 오류"):
            with self.subTest(request):
                out = self.ask(request, [HARBOR_LINE, SUP_HARBOR])
                self.assertNotIn("(read as a host)", out["reply"])

    def test_a_failed_read_of_the_host_keeps_the_service(self):
        out = run(service(FakeClient(LINES + [HARBOR_LINE], resources=RESOURCES, fail="search"))
                  .query("harbor 로그 오류", "harbor"))
        # Every search fails here, so the answer is the failure -- never a host read on a count that did not happen.
        self.assertNotIn("(read as a host)", str(out))
        self.assertIn("error", out)


class TestPodShapedHostNames(unittest.TestCase):
    """L-04c: Operations' inventory, or lines under the name, make it a host; its shape does not."""

    def test_a_vm_operations_knows_is_a_host_with_no_line(self):
        for name in ("harbor-prd-srv42", "tkg-mgmt-ctrl2", "harbor-db-1"):
            for client in (FakeClient, KeywordClient):
                with self.subTest(f"{name} {client.__name__}"):
                    out = run(service(client(LINES, resources=RESOURCES + [R("v1", name, "VirtualMachine")]))
                              .query(f"{name} 로그 오류", name))
                    self.assertIn("VCF Operations 에서 VirtualMachine 라 호스트로 보고", head(out))
                    self.assertNotIn("그 말이 든 줄", out["reply"])
                    self.assertNotIn("주제 Supervisor 서비스", out["reply"])

    def test_a_supervisor_node_operations_knows_is_a_host(self):
        # R910 round 2 P3-3 N1: a Supervisor node VM (KubernetesNode) is a sender.
        out = run(service(FakeClient(LINES, resources=RESOURCES + [R("kn1", "tkg-mgmt-ctrl2", "KubernetesNode")]))
                  .query("tkg-mgmt-ctrl2 로그 오류", "tkg-mgmt-ctrl2"))
        self.assertIn("VCF Operations 에서 KubernetesNode 라 호스트로 보고", head(out))

    def test_kinds_that_send_no_syslog_are_not_hosts(self):
        # R910 P1-1: a VKS cluster, a resource pool, Operations' Container group, a folder.
        for name, kind in (("tkg-cluster", "GuestCluster"), ("harbor-registry", "ResourcePool"),
                           ("harbor-prd-srv42", "Container"), ("tkg-mgmt-ctrl2", "Folder")):
            for client in (FakeClient, KeywordClient):
                with self.subTest(f"{kind} {client.__name__}"):
                    out = run(service(client(LINES, resources=RESOURCES + [R("x1", name, kind)]))
                              .query(f"{name} 로그 오류", name))
                    self.assertNotIn("호스트로 보고", out["reply"])
                    self.assertNotIn("(read as a host)", out["reply"])

    def test_a_vm_with_a_pod_name_alongside_stays_a_pod(self):
        # Every exact object a Kubernetes one: the text read of #908, not a host.
        out = run(service(FakeClient(LINES, resources=RESOURCES + [R("k1", "harbor-db-1", "K8S-Pod")]))
                  .query("harbor-db-1 로그 오류", "harbor-db-1"))
        self.assertNotIn("VirtualMachine 라", out["reply"])

    def test_names_that_sent_lines_are_hosts(self):
        lines = LINES + [
            line("harbor-prd-srv42.rainbow.lab", "nginx: error: upstream timed out (110: Connection timed out)", 5),
            line("tkg-mgmt-ctrl2.rainbow.lab", "kubelet: error: failed to sync pod", 6),
            line("harbor-db-1", "postgres: FATAL: too many connections", 7),
            line("tkg-wld01-np1-7d8f9c6b5-x2k4p", "kubelet: E1204 error: failed to pull image", 8)]
        for name, said in (("harbor-prd-srv42", "upstream timed out"), ("tkg-mgmt-ctrl2", "failed to sync pod"),
                           ("harbor-db-1", "too many connections"), ("tkg-wld01-np1-7d8f9c6b5-x2k4p", "이미지")):
            with self.subTest(name):
                out = run(service(FakeClient(lines, resources=RESOURCES)).query(f"{name} 로그 오류", name))
                self.assertIn("(read as a host)", head(out))
                self.assertIn(said, out["reply"])

    def test_a_supervisor_controller_pod_is_read_in_the_text(self):
        pod = "vmware-system-tkg-controller-manager-6c8f9b7d4-k2m8q"
        lines = LINES + [line(VM, f"{pod}: error: reconcile failed for cluster wld01", 9)]
        out = run(service(FakeClient(lines, resources=RESOURCES)).query(f"{pod} 로그 오류", pod))
        self.assertIn("(read in the text)", head(out))
        self.assertIn("reconcile failed", out["reply"])


class TestAnEmptyNodeListIsNotNoSupervisor(unittest.TestCase):
    """L-04c (R678r3-4): the vCenter scope is for a site with no Supervisor in Operations at all, or for a sentence
    about enabling one (R678-3, R910 P2-2)."""

    Q = "vCenter Supervisor 심각 알림 원인"

    def svc(self, extra, client=FakeClient):
        from test_logs import Config, LogsService, PatternIndex
        from test_scope_657 import VC_ALERT, VC_HOST
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p", max_response_chars=2800,
                     product_hosts={"vcenter": VC_HOST})
        lines = LINES + [line(VC_HOST, "wcpsvc: error: Failed to enable Supervisor on cluster domain-c8", 4)]
        res = RESOURCES + [R("vcvm", "ks-vcs9-mgmt", "VirtualMachine")] + extra
        return LogsService(cfg, PatternIndex.load([]), client(lines, alerts=[VC_ALERT], resources=res))

    def test_with_no_supervisor_object_the_vcenter_word_scopes(self):
        out = run(self.svc([]).incident(self.Q))
        self.assertTrue(head(out).startswith("VCF Operations 에서 Supervisor 객체·알림·노드를 찾지 못해"), head(out))

    def test_a_supervisor_operations_knows_keeps_the_supervisor_answer(self):
        adapter_obj = {"identifier": "sa1", "resourceKey": {"name": "ks-sup01", "resourceKindKey": "SupervisorCluster",
                                                            "adapterKindKey": "SupervisorAdapter"}}
        for label, extra in (("vCenter SupervisorCluster", [R("sc1", "ks-sup01", "SupervisorCluster")]),
                             ("Supervisor adapter's SupervisorCluster", [adapter_obj])):
            with self.subTest(label):
                out = run(self.svc(extra).incident(self.Q))
                self.assertNotIn("범위로 답함", out["reply"])
                self.assertNotIn("Disk", out["reply"])
                self.assertIn("Supervisor 노드(KubernetesNode)도 Operations 에서 찾지 못해", out["reply"])

    def test_another_supervisor_adapter_object_is_no_supervisor(self):
        # R910 P2-1: the adapter's SupervisorWorld is there with no Supervisor.
        world = {"identifier": "w1", "resourceKey": {"name": "world", "resourceKindKey": "SupervisorWorld",
                                                     "adapterKindKey": "SupervisorAdapter"}}
        out = run(self.svc([world]).incident(self.Q))
        self.assertIn("범위로 답함", head(out))

    def test_a_removed_supervisor_object_is_none(self):
        gone = R("sc1", "ks-sup01", "SupervisorCluster")
        gone["resourceStatusStates"] = [{"resourceState": "NOT_EXISTING"}]
        out = run(self.svc([gone]).incident(self.Q))
        self.assertIn("범위로 답함", head(out))

    def test_an_unread_supervisor_object_list_does_not_hand_it_to_vcenter(self):
        # R910 P3-3 M5: what was not read is not "none".
        class SupervisorListFails(FakeClient):
            async def ops(self, method, path, params=None, json=None):
                if path == "/resources" and (params or {}).get("resourceKind") == "SupervisorCluster":
                    from logs_mcp.api_client import LogsError
                    raise LogsError("ops", "HTTP 503 /resources", 503)
                return await super().ops(method, path, params, json)
        out = run(self.svc([], SupervisorListFails).incident(self.Q))
        self.assertNotIn("범위로 답함", out["reply"])

    def test_any_sentence_reads_vcenters_wcpsvc_lines_not_its_alerts(self):
        # #850 L-04d·L-04e (admin 12-04 "문장 판정 없이 둘 다 읽기"): with the Supervisor in Operations, no node and no
        # alert, it may be enabling or failed to enable -- vCenter's wcpsvc lines are read whatever the sentence says,
        # since two reviews of word lists leaked both ways (R910c, R912). The appliance's alerts are never the answer.
        for q in ("vCenter Supervisor 활성화 실패 알림 원인", "vCenter 슈퍼바이저 활성화가 계속 실패 알림 원인",
                  "vCenter Enable Supervisor failed alert cause", "vCenter 활성화된 Supervisor 오류 알림 원인",
                  "vCenter Supervisor 활성화 이후 에러 알림 원인", "vCenter Supervisor 배포한 harbor 오류 알림 원인",
                  "vCenter Supervisor 심각 알림 원인", "Supervisor 알림 원인"):
            with self.subTest(q):
                out = run(self.svc([R("sc1", "ks-sup01", "SupervisorCluster")]).incident(q))
                self.assertIn("Supervisor 노드(KubernetesNode)도 Operations 에서 찾지 못해", out["reply"])
                self.assertIn("wcpsvc", out["reply"])
                self.assertIn("Failed to enable Supervisor", out["reply"])
                self.assertNotIn("Disk space usage", out["reply"])
                self.assertNotIn("범위로 답함", out["reply"])

    def test_the_failure_line_is_found_under_hundreds_of_info_lines(self):
        # R912 round 3 P1-1: a plain view of the newest 10 wcpsvc lines hid the failure under the reconcile loop's INFO.
        from test_logs import Config, LogsService, PatternIndex
        from test_scope_657 import VC_ALERT, VC_HOST
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p", max_response_chars=2800,
                     product_hosts={"vcenter": VC_HOST})
        lines = LINES + [line(VC_HOST, "wcpsvc: error: Failed to enable Supervisor on cluster domain-c8", 40)] + [
            line(VC_HOST, f"wcpsvc: info: Reconciling namespace ns{i} ok", 30 - i * 0.05) for i in range(300)]
        svc = LogsService(cfg, PatternIndex.load([]), FakeClient(lines, alerts=[VC_ALERT],
                                                                 resources=RESOURCES + [R("sc1", "ks-sup01", "SupervisorCluster")]))
        for q in ("vCenter Supervisor 활성화 실패 알림 원인", "Supervisor 알림 원인"):
            with self.subTest(q):
                out = run(svc.incident(q))
                self.assertIn("Failed to enable Supervisor", out["reply"])
                self.assertIn("오류 후보 1줄", out["reply"])
                self.assertNotIn("Reconciling namespace", out["reply"])

    def test_a_failed_log_search_keeps_the_alert_half(self):
        # R912 round 3 P2-2.
        class SearchFails(FakeClient):
            async def search(self, body):
                from logs_mcp.api_client import LogsError
                raise LogsError("search", "HTTP 503", 503)
        out = run(self.svc([R("sc1", "ks-sup01", "SupervisorCluster")], SearchFails).incident(self.Q))
        self.assertIn("error", out)
        self.assertIn("Supervisor 객체, 심각도", out["suggested_reply"])
        self.assertIn("조회 실패", out["suggested_reply"])

    def test_an_unread_supervisor_list_is_said_as_unread(self):
        # R912 round 3 P3: not the same sentence as a Supervisor that is there.
        class SupervisorListFails(FakeClient):
            async def ops(self, method, path, params=None, json=None):
                if path == "/resources" and (params or {}).get("resourceKind") == "SupervisorCluster":
                    from logs_mcp.api_client import LogsError
                    raise LogsError("ops", "HTTP 503 /resources", 503)
                return await super().ops(method, path, params, json)
        out = run(self.svc([], SupervisorListFails).incident(self.Q))
        self.assertIn("Supervisor 객체를 Operations 에서 읽지 못했고", out["reply"])

    def test_without_a_vcenter_host_nothing_is_read(self):
        from test_logs import Config, LogsService, PatternIndex
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p", max_response_chars=2800)
        svc = LogsService(cfg, PatternIndex.load([]), FakeClient(LINES, resources=RESOURCES
                                                                 + [R("sc1", "ks-sup01", "SupervisorCluster")]))
        out = run(svc.incident("vCenter Supervisor 활성화 실패 알림 원인"))
        self.assertIn("로그는 읽지 않음", out["reply"])

if __name__ == "__main__":
    unittest.main()
