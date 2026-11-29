"""#657 follow-ups L-01c, L-07, L-08, L-09 (one batch; the rows are independent).

L-01c (#668 review R668-2b): "ks-nsx9-mgr 오류 로그" -- the VIP's `-lb` lines fill the sample and node -02's five
  error lines lie past it; the exact count reaches neither stored form and the answer said "전체 0줄 중 오류 후보 5줄
  (받은 로그 0줄 … syslog 확인)". Plus the two guards R668-1/2 never had (a case-sensitive store, a VIP node's topic).
L-07 (#532 QA-3): no word asked, and the answer counted "그 말이 든 줄 N줄" -- "그 말" was the Kubernetes phrase list
  the ESXi nodes are read with.
L-08 (#532 QA-4): no KubernetesNode in Operations: the lead said "Supervisor 노드 로그 본문에서 찾음" over a read of
  every host, with nothing saying so.
L-09 (#532 QA-5): a build that ignores the alert query's adapter filter: "조건에 맞는 알림 N건" counted the other
  objects' alerts that sorted after the Supervisor's.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_followups_657_batch
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from test_logs import (FakeClient, K8S_ESX_NODE, K8S_VM_NODE, KeywordClient, LINES, MIN, NOW, RESOURCES, R,   # noqa: E402
                       line, run, service)
from test_supervisor_scope_495 import (IgnoresTheScope, K8S_LINES, KIDS, RA, RES, SUP_ALERT, VM, VSAN_ALERT,   # noqa: E402
                                       client)
from logs_mcp.service import ALERT_SCAN, NO_SUPERVISOR_NODE, SMALL_CAP, wire_len                                           # noqa: E402

CAPS = (2800, 1500, 1000)


def head_of(out):
    return next(x for x in out["reply"].splitlines() if x.startswith("로그(Logs)"))


class CaseSensitiveKeywordClient(KeywordClient):
    """A keyword store that compares the host field as stored, case included (not verified on a lab: R668-1)."""

    async def search(self, body):
        import test_logs
        orig = test_logs._matches

        def m(c, host, text):
            if "match_phrase" in c and "hostname" in c["match_phrase"]:
                return host == c["match_phrase"]["hostname"]
            if "prefix" in c and "hostname" in c["prefix"]:
                return host.startswith(c["prefix"]["hostname"])
            return orig(c, host, text)
        test_logs._matches = m
        try:
            return await FakeClient.search(self, body)
        finally:
            test_logs._matches = orig


class TestTheTotalIsNeverBelowTheLinesRead(unittest.TestCase):
    """L-01c."""

    LB = [line("ks-nsx9-mgr-lb.rainbow.lab", f"nsx-lb: routine health probe {i}", 300 + i * 0.1) for i in range(1100)]
    NODE = [line("ks-nsx9-mgr-02.rainbow.lab", f"proton: ERROR request {i} failed with timeout", 1 + i) for i in range(5)]

    def test_a_vip_nodes_error_lines_past_the_sample_are_not_said_as_no_logs_received(self):
        for store in (FakeClient, KeywordClient):
            with self.subTest(store=store.__name__):
                out = run(service(store(lines=self.LB + self.NODE)).query("ks-nsx9-mgr 오류 로그"))
                head = head_of(out)
                self.assertIn("오류 후보 5줄", head)
                self.assertNotIn("전체 0줄", head)
                self.assertNotIn("받은 로그 0줄", head)
                self.assertNotIn("syslog", head)
                if store is KeywordClient:
                    # R715-2: the store's count missed the node; the total is a floor and said as one.
                    self.assertIn("전체 5줄 이상 중 오류 후보 5줄", head)

    def test_the_same_with_a_topic_does_not_say_zero_of_the_window(self):
        # R668-2: the topic's lines found on the node while the window count misses it -- never "0줄 중 5줄".
        lines = self.LB + [line("ks-nsx9-mgr-02.rainbow.lab", f"proton: vMotion migration {i} failed", 1 + i)
                           for i in range(5)]
        for store in (FakeClient, KeywordClient):
            with self.subTest(store=store.__name__):
                head = head_of(run(service(store(lines=lines)).query("ks-nsx9-mgr vMotion 로그")))
                self.assertIn("그 말이 든 줄 5줄", head)
                self.assertNotIn("이 기간 로그 0줄", head)
                self.assertNotIn("받은 로그 0줄", head)

    def test_another_hosts_error_lines_do_not_raise_a_silent_hosts_total(self):
        # L-01 holds: esx10's errors are read through the esx1 prefix and are not esx1's lines.
        noise = [line("esx10.rainbow.lab", f"hostd: task {i} failed with error", 3 + i) for i in range(30)]
        for store in (FakeClient, KeywordClient):
            with self.subTest(store=store.__name__):
                head = head_of(run(service(store(lines=noise)).query("esx1 오류 로그")))
                self.assertIn("전체 0줄 중 오류 후보 0줄", head)
                self.assertIn("받은 로그 0줄", head)

    def test_a_host_whose_total_was_counted_keeps_its_count(self):
        # The floor only lifts a total that is below the lines read: esx08's four lines stay four.
        head = head_of(run(service(FakeClient()).query("esx08 오류 로그")))
        self.assertRegex(head, r"전체 4줄 중 오류 후보 \d줄")

    def test_a_case_sensitive_store_never_says_lines_without_candidates_it_cannot_search(self):
        # R668-1: an upper-case stored name counted in the total alone read "전체 20줄 중 오류 후보 0줄" while the
        # candidates were searched in lower case. Total and candidates come from the same forms.
        own = [line("ESX1.rainbow.lab", f"hostd: task {i} failed with error", 1 + i * 0.01) for i in range(20)]
        noise = [line("esx10.rainbow.lab", f"hostd: routine {i}", 100 + i) for i in range(1100)]
        head = head_of(run(service(CaseSensitiveKeywordClient(lines=own + noise)).query("esx1 오류 로그")))
        self.assertNotRegex(head, r"전체 [1-9]\d*줄 중 오류 후보 0줄")
        # Stored in lower case, the same store counts and reads them.
        own = [line("esx1.rainbow.lab", f"hostd: task {i} failed with error", 1 + i * 0.01) for i in range(20)]
        head = head_of(run(service(CaseSensitiveKeywordClient(lines=own + noise)).query("esx1 오류 로그")))
        self.assertIn("전체 20줄 중 오류 후보 20줄", head)


class TestNoWordAskedIsNotCountedAsThatWord(unittest.TestCase):
    """L-07."""

    BOTH = "범위 안 줄 {n}줄(제어 VM 전체 + ESXi 노드의 Kubernetes 줄)"

    def test_logs_query_says_what_was_read(self):
        head = head_of(run(service(client()).query("VKS 파드 로그 오류")))
        self.assertIn(self.BOTH.format(n=3), head)           # the VM's 2 lines + esx09's spherelet line
        self.assertNotIn("그 말이 든 줄", head)
        self.assertIn("그중 오류 후보 3줄", head)

    def test_logs_incident_says_it_in_the_alert_window_too(self):
        out = run(service(client()).incident("Supervisor 심각 문제 원인"))
        self.assertEqual(out["used"]["alert"], "s1")
        self.assertIn("범위 안 줄", head_of(out))
        self.assertIn("(제어 VM 전체 + ESXi 노드의 Kubernetes 줄)", head_of(out))
        self.assertNotIn("그 말이 든 줄", out["reply"])

    def test_esxi_nodes_alone_are_said_as_their_kubernetes_lines(self):
        lines = LINES + [line("esx09.rainbow.lab", "spherelet: error syncing pod kube-apiserver failed", 6)]
        c = FakeClient(lines, resources=RESOURCES + [K8S_ESX_NODE])
        head = head_of(run(service(c).query("VKS 파드 로그 오류")))
        self.assertIn("범위 안 줄 1줄(ESXi 노드의 Kubernetes 줄)", head)
        self.assertNotIn("제어 VM", head)
        self.assertNotIn("그 말이 든 줄", head)

    def test_zero_lines_read_names_no_topic(self):
        # esx09 sends only vSAN lines: none of what is read. Not "그 주제의 로그 없음" -- no topic was asked.
        c = FakeClient(LINES, resources=RESOURCES + [K8S_ESX_NODE])
        head = head_of(run(service(c).query("VKS 파드 로그 오류")))
        self.assertIn("범위 안 줄 0줄(ESXi 노드의 Kubernetes 줄)", head)
        self.assertNotIn("그 주제", head)
        self.assertNotIn("그 말이 든 줄", head)
        # With control-plane VMs and nothing from anyone: no logs received, as before (#503 QA-2).
        c = FakeClient(LINES, resources=RESOURCES + [K8S_VM_NODE, K8S_ESX_NODE])
        head = head_of(run(service(c).query("VKS 파드 로그 오류")))
        self.assertIn("받은 로그 0줄", head)

    def test_a_word_that_was_asked_is_still_counted_as_that_word(self):
        for q, said in (("CrashLoopBackOff 원인 로그", "그 말이 든 줄 1줄"), ("OOMKilled 원인 로그", "그 말이 든 줄 0줄"),
                        ("파드 OOM 원인 로그", "그 말이 든 줄 0줄")):
            with self.subTest(q=q):
                head = head_of(run(service(client()).query(q)))
                self.assertIn(said, head)
                self.assertNotIn("범위 안 줄", head)

    def test_control_plane_vms_alone_and_a_named_host_are_as_before(self):
        c = FakeClient(K8S_LINES, resources=RESOURCES + [K8S_VM_NODE])
        self.assertIn("전체 2줄 중 오류 후보 2줄", head_of(run(service(c).query("VKS 파드 로그 오류"))))
        head = head_of(run(service(FakeClient()).query("esx08 vMotion 로그")))
        self.assertIn("그 말이 든 줄 0줄", head)
        self.assertNotIn("범위 안 줄", head)

    def test_the_answer_fits_every_cap(self):
        for cap in CAPS:
            with self.subTest(cap=cap):
                out = run(service(client(), cap=cap).query("VKS 파드 로그 오류"))
                self.assertLessEqual(wire_len(out), cap)
                self.assertIn("범위 안 줄 3줄", out["reply"])
                # The bracket only where there is room for it: the first line cannot shrink.
                self.assertEqual("제어 VM 전체" in out["reply"], cap >= SMALL_CAP)

    def test_the_alert_answer_is_not_longer_than_it_was(self):
        # At 1,000 the Supervisor alert answer is over the cap on main too (its head alone does not shrink, 1,030);
        # the new wording must not add to it. "범위 안 줄" is shorter than "그 말이 든 줄".
        for cap in CAPS:
            with self.subTest(cap=cap):
                out = run(service(client(), cap=cap).incident("Supervisor 심각 문제 원인"))
                self.assertIn("범위 안 줄 3줄", out["reply"])
                self.assertNotIn("그 말이 든 줄", out["reply"])
                if cap >= SMALL_CAP:
                    self.assertLessEqual(wire_len(out), cap)
                else:
                    self.assertNotIn("제어 VM 전체", out["reply"])

    def test_a_days_old_alert_says_the_bracket_once(self):
        old = dict(SUP_ALERT, startTimeUTC=NOW - 5 * 24 * 60 * MIN)
        lines = K8S_LINES + [line(VM, "kube-apiserver: E1106 error: etcdserver: request timed out", 5 * 24 * 60 - 10)]
        c = FakeClient(lines, alerts=[old], resources=RES, children=KIDS)
        reply = run(service(c).incident("Supervisor 심각 문제 원인"))["reply"]
        self.assertIn("지금(최근 1시간): 범위 안 줄", reply)
        self.assertEqual(reply.count("(제어 VM 전체 + ESXi 노드의 Kubernetes 줄)"), 1)


class TestNoSupervisorNodeIsSaid(unittest.TestCase):
    """L-08."""

    def test_logs_query_says_every_host_was_read(self):
        c = FakeClient()                                      # RESOURCES holds no KubernetesNode
        out = run(service(c).query("VKS 파드 로그 오류"))
        # Inside the first line, which still opens "로그(Logs)": the gateway reads only such answers (review R715-1).
        self.assertTrue(out["reply"].startswith("로그(Logs) " + NO_SUPERVISOR_NODE), out["reply"][:120])
        self.assertEqual(out["used"]["hosts"], [])

    def test_the_incident_lead_is_followed_by_what_was_really_read(self):
        for q in ("파드가 계속 재시작되는 원인", "CrashLoopBackOff 원인 로그"):
            with self.subTest(q=q):
                out = run(service(FakeClient()).incident(q))
                self.assertIn("Supervisor", out["reply"].split("\n\n")[0])
                self.assertIn("로그(Logs) " + NO_SUPERVISOR_NODE, out["reply"])

    def test_nodes_that_exist_are_read_with_no_such_note(self):
        out = run(service(client()).query("VKS 파드 로그 오류"))
        self.assertNotIn("KubernetesNode", out["reply"])
        self.assertTrue(out["reply"].startswith("로그(Logs) Supervisor 노드(Kubernetes nodes) 2대"), out["reply"][:60])

    def test_an_unreadable_list_keeps_its_own_wording(self):
        from test_supervisor_scope_495 import NodeListFails
        out = run(service(NodeListFails()).query("VKS 파드 로그 오류"))
        self.assertIn("읽지 못해 전체 호스트를 읽음(node list unreadable)", out["reply"])
        self.assertNotIn(NO_SUPERVISOR_NODE, out["reply"])

    def test_an_edge_or_sddc_scope_is_not_called_every_host(self):
        edge = R("e1", "ks-nsx9-edge-01", "TransportNode")
        lines = LINES + [line("ks-nsx9-edge-01", "datapathd: ERROR bfd session failed", 5)]
        out = run(service(FakeClient(lines, resources=RESOURCES + [edge])).query("NSX Edge 와 VKS 파드 로그 오류"))
        self.assertNotIn("전체 호스트를 읽음", out["reply"])
        self.assertEqual(out["used"]["hosts"], ["ks-nsx9-edge-01"])

    def test_a_sentence_without_kubernetes_has_no_note(self):
        for q in ("esx08 로그에 오류 있어?", "최근 1시간 에러 로그 보여줘"):
            with self.subTest(q=q):
                self.assertNotIn("KubernetesNode", run(service(FakeClient()).query(q))["reply"])

    def test_the_note_fits_every_cap(self):
        for cap in CAPS:
            with self.subTest(cap=cap):
                out = run(service(FakeClient(), cap=cap).query("VKS 파드 로그 오류"))
                self.assertLessEqual(wire_len(out), cap)
                self.assertTrue(out["reply"].startswith("로그(Logs) " + NO_SUPERVISOR_NODE))


    def test_a_plain_view_that_gives_up_a_line_to_the_note_leaves_the_chip_that_reaches_it(self):
        # At 1,000 the note costs the paged view its seventh line: the answer says so and "다음 10줄 보여줘" shows it.
        svc = service(FakeClient(), cap=1000)
        first = run(svc.query("VKS 파드 로그 보여줘"))
        self.assertLessEqual(wire_len(first), 1000)
        self.assertTrue(first["reply"].startswith("로그(Logs) " + NO_SUPERVISOR_NODE), first["reply"][:120])
        shown_to, total = int(first["used"]["shown"].split("-")[1]), first["used"]["total"]
        self.assertLess(shown_to, total)
        self.assertEqual(first["next"], ["다음 10줄 보여줘"])
        rest = run(svc.query(first["next"][0]))
        self.assertEqual(rest["used"]["shown"], f"{shown_to + 1}-{total}")
        self.assertIn("마지막 줄입니다", rest["reply"])


def older(alert, minutes):
    return dict(alert, startTimeUTC=NOW - minutes * MIN)


class TestAnotherObjectsAlertIsNotCounted(unittest.TestCase):
    """L-09."""

    Q = "Supervisor 심각 문제 원인"

    def test_an_alert_that_sorts_after_the_supervisors_is_not_counted(self):
        # The Supervisor's alert is the newer one, so it is first and the vSAN one follows it.
        c = client(alerts=[SUP_ALERT, older(VSAN_ALERT, 90)], cls=IgnoresTheScope)
        out = run(service(c).incident(self.Q))
        self.assertEqual(out["used"]["alert"], "s1")
        self.assertIn("(조건에 맞는 알림 1건, 심각도", out["reply"])

    def test_two_supervisor_alerts_among_others_count_two(self):
        ns = RA("n1", "ns-web", "Namespace", "SupervisorAdapter")
        second = {"alertId": "s2", "alertDefinitionName": "Namespace is not ready", "alertLevel": "CRITICAL",
                  "status": "ACTIVE", "resourceId": "n1", "startTimeUTC": NOW - 120 * MIN}
        c = client(alerts=[SUP_ALERT, older(VSAN_ALERT, 90), second], resources=RES + [ns], cls=IgnoresTheScope)
        out = run(service(c).incident(self.Q))
        self.assertEqual(out["used"]["alert"], "s1")
        self.assertIn("(조건에 맞는 알림 2건, 심각도", out["reply"])

    def test_past_the_scan_a_build_that_does_not_filter_is_not_taken_at_its_word(self):
        many = [dict(VSAN_ALERT, alertId=f"v{i}", startTimeUTC=NOW - (50 + i) * MIN) for i in range(ALERT_SCAN + 3)]
        out = run(service(client(alerts=[SUP_ALERT] + many, cls=IgnoresTheScope)).incident(self.Q))
        self.assertEqual(out["used"]["alert"], "s1")
        self.assertIn(f"(조건에 맞는 알림 1건 이상 -- 대상을 확인한 앞 {ALERT_SCAN}건 기준, 나머지 4건은 확인 안 함, 심각도",
                      out["reply"])

    def test_a_build_that_filters_counts_as_before_and_reads_each_object_once(self):
        ns = RA("n1", "ns-web", "Namespace", "SupervisorAdapter")
        more = [{"alertId": f"m{i}", "alertDefinitionName": "Namespace is not ready", "alertLevel": "CRITICAL",
                 "status": "ACTIVE", "resourceId": "n1", "startTimeUTC": NOW - (60 + i) * MIN} for i in range(ALERT_SCAN + 2)]
        c = client(alerts=[SUP_ALERT, VSAN_ALERT] + more, resources=RES + [ns])
        out = run(service(c).incident(self.Q))
        self.assertIn(f"(조건에 맞는 알림 {ALERT_SCAN + 3}건, 심각도", out["reply"])
        self.assertNotIn("확인 안 함", out["reply"])
        reads = [path for _m, path, _p, _j in c.ops_calls if path in ("/resources/s1", "/resources/n1", "/resources/vs1")]
        self.assertEqual(sorted(reads), ["/resources/n1", "/resources/s1"])

    def test_none_of_the_supervisors_is_still_zero_and_not_the_other_objects_alert(self):
        out = run(service(client(alerts=[VSAN_ALERT], cls=IgnoresTheScope)).incident(self.Q))
        self.assertIn("대상 VKS·Supervisor 객체", out["reply"])
        self.assertIn("0건", out["reply"])
        self.assertNotIn("vSAN vMotion ping test failed", out["reply"])

    def test_an_object_that_cannot_be_read_is_taken_on_the_querys_word(self):
        # The alert query returned it under the Supervisor scope and its object's read fails: as before, kept.
        from logs_mcp.api_client import LogsError

        class OneObjectUnreadable(FakeClient):
            async def ops(self, method, path, params=None, json=None):
                if path == "/resources/gone":
                    raise LogsError("ops", "HTTP 500 /resources/gone", 500)
                return await super().ops(method, path, params, json)
        gone = RA("gone", "ns-gone", "Namespace", "SupervisorAdapter")
        ghost = dict(SUP_ALERT, alertId="g1", resourceId="gone", startTimeUTC=NOW - 60 * MIN)
        c = client(alerts=[SUP_ALERT, ghost], resources=RES + [gone], cls=OneObjectUnreadable)
        out = run(service(c).incident(self.Q))
        self.assertEqual(out["used"]["alert"], "s1")
        self.assertIn("(조건에 맞는 알림 2건, 심각도", out["reply"])


if __name__ == "__main__":
    unittest.main()
