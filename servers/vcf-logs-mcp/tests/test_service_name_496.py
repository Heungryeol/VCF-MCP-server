"""#496: a Supervisor service in the name argument ("harbor 로그에 오류 있어?" -> name="harbor") is a topic, not a host.

159, 2026-11-11 (VKS 32 sentences): the agent called logs_query with name="harbor"; the name was read as a hostname,
0 lines came back and the agent told the operator that no logs were collected. Without the name the same sentence
found 288 thousand lines holding the service's name.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from test_logs import FakeClient, KeywordClient, LINES, RESOURCES, line, run, service   # noqa: E402
from logs_mcp import service as logs_service, timewin                     # noqa: E402
from logs_mcp.service import service_word                                   # noqa: E402

VM = "423c8ee791df214a01895a643bacd3ab"
SVC_LINES = LINES + [
    line(VM, "harbor-core: ERROR: failed to connect to registry db: connection refused", 15),
    line(VM, "harbor-jobservice: error: job stopped unexpectedly", 25),
    line(VM, 'velero: level=error msg="backup failed"', 35),
]


def ask(how, request, name=""):
    return run(getattr(service(FakeClient(SVC_LINES, resources=RESOURCES)), how)(request, name))


def head_of(out):
    return next(x for x in out["reply"].splitlines() if x.startswith("로그(Logs)"))


class TestServiceNameField(unittest.TestCase):
    def setUp(self):
        # One moment for the answers compared: their first line names the window to the minute.
        now = timewin.now_ms()
        for module in (timewin, logs_service):
            still = mock.patch.object(module, "now_ms", lambda: now)
            still.start()
            self.addCleanup(still.stop)

    def test_only_a_whole_service_name_counts(self):
        for name, want in (("harbor", "harbor"), (" Harbor ", "harbor"), ("VELERO", "velero"), ("tkg", "tkg"),
                           ("tkg-controller", "tkg-controller")):
            with self.subTest(name):
                self.assertEqual(service_word(name), want)
        for name in ("", "esx08", "harbor-01", "harbor-core", "my-velero", "harbor.rainbow.lab", "tkgx"):
            with self.subTest(name):
                self.assertEqual(service_word(name), "")

    def test_the_same_answer_with_the_word_in_the_name_field_or_not(self):
        named, plain = ask("query", "harbor 로그에 오류 있어?", "harbor"), ask("query", "harbor 로그에 오류 있어?")
        self.assertEqual(named["used"]["hosts"], [])
        self.assertEqual(head_of(named), head_of(plain))
        self.assertIn("그 말이 든 줄 3줄", head_of(named))
        self.assertNotIn("받은 로그 0줄", named["reply"])
        # What differs is the one sentence saying why the name was not used as a host.
        lead = named["reply"].split("\n\n")[0]
        # Without a negation (gemma flips them) and "by the sentence" (admin QA on #504, F4·F8).
        self.assertEqual(lead, "'harbor' 는 Supervisor 서비스 이름으로 읽어 문장대로 찾음"
                               "(read as a Supervisor service, searched as the sentence says).")
        self.assertEqual(named["reply"].split("\n\n", 1)[1], plain["reply"])

    def test_a_sentence_without_the_word_gets_the_service_as_its_topic(self):
        out = ask("query", "오류 있어?", "velero")
        head = head_of(out)
        self.assertIn("주제 Supervisor 서비스", head)
        self.assertIn("그 말이 든 줄 3줄", head)
        self.assertIn("velero", out["reply"])

    def test_logs_incident_reads_it_in_the_text_too_not_as_an_object_or_an_alert(self):
        out = ask("incident", "harbor 원인", "harbor")
        self.assertNotIn("객체(object) 0개", out["reply"])
        self.assertIn("그 말이 든 줄 3줄", head_of(out))
        # An alert named in `alert` keeps the alert path: only the name field changes meaning.
        out = ask("incident", "harbor 알림 원인", "")
        self.assertNotIn("Supervisor 서비스 이름으로 읽어", out["reply"])

    def test_a_host_name_is_read_as_before(self):
        out = ask("query", "esx08 로그 오류", "esx08")
        self.assertEqual(out["used"]["hosts"], ["esx08"])
        self.assertTrue(head_of(out).startswith("로그(Logs) esx08 "))
        self.assertNotIn("호스트가 없음", out["reply"])


class TestNoHostSentLogs(unittest.TestCase):
    def test_a_name_no_host_has_says_what_is_known_and_both_readings(self):
        # 0 lines under the name and no such Operations object -- not whether syslog stopped (admin QA on #504, F1).
        out = ask("query", "nosuchhost 로그 오류", "nosuchhost")
        lead = out["reply"].split("\n\n")[0]
        self.assertTrue(lead.startswith("'nosuchhost' 호스트 이름으로 이 기간 받은 로그 0줄"), lead)
        self.assertIn("syslog 전달 대상을 확인하세요", lead)
        self.assertNotIn("멈춘 것과는 다름", out["reply"])
        self.assertNotIn("보낸 호스트가 없음", out["reply"])
        self.assertIn("VCF Operations 에도 'nosuchhost' 이름의 객체 없음", lead)
        self.assertNotIn("서비스·파드 이름이면", lead)

    def test_a_pod_name_with_no_line_of_its_own_is_read_in_the_text_in_the_same_call(self):
        # #850 L-10: the answer used to end "이름 칸 없이 문장으로 물어보세요" -- a second call for what this one reads.
        out = ask("query", "harbor-core 로그 오류", "harbor-core")
        lead = out["reply"].split("\n\n")[0]
        self.assertIn("'harbor-core' 호스트 이름으로 이 기간 받은 로그 0줄, VCF Operations 에도 같은 이름 객체 없음", lead)
        self.assertIn("장비 이름이면 그 장비의 syslog 전달 대상을 확인하세요", lead)
        self.assertIn("본문에서 'harbor-core' 를 찾음(read in the text)", lead)
        self.assertNotIn("이름 칸 없이 문장으로", out["reply"])
        self.assertIn("registry db", out["reply"])
        self.assertEqual(out["used"]["hosts"], [])

    def test_a_pod_name_found_nowhere_still_points_at_the_sentence_form(self):
        lead = ask("query", "harbor-portal 로그 오류", "harbor-portal")["reply"].split("\n\n")[0]
        self.assertIn("'harbor-portal' 호스트 이름으로 이 기간 받은 로그 0줄", lead)
        self.assertIn("이름 칸 없이 문장으로 물어보세요('harbor 로그에 오류 있어?')", lead)

    def test_a_host_that_sent_other_lines_is_not_said_to_have_sent_none(self):
        # esx10 sent a line, none holding the topic's words: 0 topic lines, but the host exists in the store.
        out = ask("query", "esx10 vMotion 로그 오류", "esx10")
        self.assertNotIn("호스트가 없음", out["reply"])


class TestPodNamesReadInTheText850(unittest.TestCase):
    """#850 L-02b·L-06·L-10: a pod's or namespace's name finds 0 lines as a hostname; it is read in the text instead.
    A name that sent lines of its own stays a host whatever its shape, and a host-shaped name found nowhere keeps
    the old answer (QA L1: "esx99 로그" checks syslog forwarding)."""

    LINES = SVC_LINES + [
        line(VM, "velero-minio-0: ERROR: unable to write to /export: no space left on device", 12),
        line(VM, "kube-system/coredns-7d8f9c6b5-x2k4p: error: plugin/errors: timeout", 14),
        line(VM, "harbor-redis-master-0: error: OOM command not allowed", 16),
        line("harbor-core-1.rainbow.lab", "nginx: upstream timed out (110: Connection timed out)", 18),
    ]

    def ask(self, request, name):
        return run(service(FakeClient(self.LINES, resources=RESOURCES)).query(request, name))

    def test_statefulset_and_namespace_names_are_read_in_the_text(self):
        for name, said in (("velero-minio-0", "no space left"), ("harbor-redis-master-0", "OOM command"),
                           ("kube-system", "plugin/errors"), ("coredns-7d8f9c6b5-x2k4p", "plugin/errors")):
            with self.subTest(name):
                out = self.ask(f"{name} 로그 오류", name)
                self.assertIn("(read in the text)", out["reply"].split("\n\n")[0])
                self.assertIn(said, out["reply"])
                self.assertNotIn("이름 칸 없이 문장으로", out["reply"])

    def test_a_host_that_sent_lines_is_a_host_whatever_its_shape(self):
        # L-02b's other half: a VM named like a Harbor component kept the word as the topic, "그 말이 든 줄 0줄".
        for request in ("harbor-core-1 로그 보여줘", "harbor-core-1 로그 오류"):
            with self.subTest(request):
                out = self.ask(request, "harbor-core-1")
                self.assertNotIn("(read in the text)", out["reply"])
                self.assertEqual(out["used"]["hosts"], ["harbor-core-1"])
                self.assertNotIn("그 말이 든 줄 0줄", out["reply"])
                lead = out["reply"].split("\n\n")[0]
                self.assertIn("(read as a host)", lead)
                # R908 P3-2: not "이름을 확인하세요" right before reading it as a host.
                self.assertNotIn("이름을 확인하세요", lead)
                self.assertIn("VCF Operations 에는 없지만", lead)
                self.assertNotIn("주제 Supervisor 서비스", out["reply"])

    def test_a_service_word_outside_the_name_stays_the_topic(self):
        out = self.ask("harbor-core-1 의 harbor 오류", "harbor-core-1")
        self.assertNotIn("(read as a host)", out["reply"])
        self.assertIn("주제 Supervisor 서비스", out["reply"])

    def test_the_head_counts_the_kubernetes_lines_read_not_the_whole_store(self):
        # R908-3: "이 기간 로그 23줄 중" was every host's count, read as the pod's.
        out = self.ask("velero-minio-0 로그 오류", "velero-minio-0")
        head = next(x for x in out["reply"].splitlines() if x.startswith("로그(Logs)"))
        self.assertIn("본문에 'velero-minio-0' 가 든 쿠버네티스 줄의 오류 후보만 읽음", head)
        self.assertIn("그중 오류 후보 1줄", head)
        self.assertNotIn("이 기간 로그", head)

    def test_the_candidates_are_the_kubernetes_lines_kept_not_the_stores(self):
        # R908 round 2: the store's candidate count held vCenter's lines naming the pod, dropped here ("15줄 이상, 그중
        # 오류 후보 90줄"). Its INFO lines are not candidates and are not counted either.
        lines = self.LINES + [line("vc01.rainbow.lab", f"vpxd: error: velero-minio-0 lookup failed {k}", 30 + k)
                              for k in range(6)] + [line(VM, "velero-minio-0: INFO: serving on :9000", 40 + k)
                                                    for k in range(5)]
        out = run(service(FakeClient(lines, resources=RESOURCES)).query("velero-minio-0 로그 오류", "velero-minio-0"))
        head = next(x for x in out["reply"].splitlines() if x.startswith("로그(Logs)"))
        self.assertIn("그중 오류 후보 1줄", head)
        self.assertNotIn("lookup failed", out["reply"])

    def test_the_name_and_the_topic_are_both_required(self):
        # Review M2: the name AND the sentence's own words -- "CrashLoopBackOff" on a line without the name is not it.
        # The fixture's velero-minio-0 line ("no space left") does not hold the state: the name alone would bring it.
        out = self.ask("velero-minio-0 CrashLoopBackOff", "velero-minio-0")
        self.assertNotIn("no space left", out["reply"])

    def test_a_dotted_name_is_never_read_in_the_text(self):
        lines = self.LINES + [line(VM, "kubelet: error: dial velero-minio-0.velero.svc failed", 21)]
        out = run(service(FakeClient(lines, resources=RESOURCES)).query("velero-minio-0.velero.svc 로그 오류",
                                                                        "velero-minio-0.velero.svc"))
        self.assertNotIn("(read in the text)", out["reply"])

    def test_a_host_shaped_name_found_nowhere_keeps_its_answer(self):
        for name in ("esx99", "ks-tor-09"):
            with self.subTest(name):
                out = self.ask(f"{name} 로그 오류", name)
                lead = out["reply"].split("\n\n")[0]
                self.assertNotIn("(read in the text)", lead)
                self.assertIn(f"VCF Operations 에도 '{name}' 이름의 객체 없음", lead)


class TestReviewR908(unittest.TestCase):
    """R908: what the text read must not take -- a device's name in another host's line, a common word, a VM's
    name in vCenter's line -- and what the host read must not take (a VIP node's lines, a failed count)."""

    VC = "vc01.rainbow.lab"
    LINES = SVC_LINES + [
        line(VC, "vpxd: error: failed to connect to ks-vsp: connection refused", 13),
        line("esx09.rainbow.lab", "lldpd: error: lldp neighbor spine-a link down", 14),
        line("esx08.rainbow.lab", "hostd: error: default gateway unreachable", 15),
        line(VC, "vpxd: error: tkg-mgmt-1 heartbeat failed", 16),
        line("harbor-core-1.rainbow.lab", "nginx: upstream timed out (110: Connection timed out)", 18),
        line("spine-b", "Ebra: %LINEPROTO-5-UPDOWN: Ethernet12 changed state to down", 19),
    ]

    def ask(self, request, name, how="query", client=FakeClient):
        return run(getattr(service(client(self.LINES, resources=RESOURCES)), how)(request, name))

    def test_a_device_that_stopped_is_not_answered_with_another_hosts_line_naming_it(self):
        for name, request in (("ks-vsp", "ks-vsp 로그 안 들어와"), ("spine-a", "spine-a syslog 안 와"),
                              ("default", "default 네임스페이스 오류"), ("tkg-mgmt-1", "tkg-mgmt-1 로그 오류")):
            with self.subTest(name):
                out = self.ask(request, name)
                lead = out["reply"].split("\n\n")[0]
                self.assertNotIn("(read in the text)", lead)
                self.assertIn(f"VCF Operations 에도 '{name}' 이름의 객체 없음", lead)
                self.assertIn("syslog 전달 대상을 확인하세요", lead)

    def test_a_digit_free_host_that_sent_lines_is_read_as_a_host(self):
        # Review M6: a name with lines of its own is never read in the text, topic or not.
        out = self.ask("spine-b 링크 다운 로그", "spine-b")
        self.assertNotIn("(read in the text)", out["reply"])

    def test_a_vip_node_does_not_make_a_pod_name_a_host(self):
        # R908-4: harbor-core took harbor-core-1's lines through same_host's VIP rule and lost its pod's line.
        # The lab's keyword host field (KeywordClient): a tokenising store cannot tell harbor-core from harbor-core-1.
        out = self.ask("harbor-core 로그 오류", "harbor-core", client=KeywordClient)
        self.assertNotIn("(read as a host)", out["reply"])
        self.assertNotIn("upstream timed out", out["reply"])

    def test_a_host_read_needs_lines_under_that_exact_name(self):
        # Review M8: harbor-core-2 sent nothing -- not "a host that sent lines".
        out = self.ask("harbor-core-2 로그 오류", "harbor-core-2")
        self.assertNotIn("(read as a host)", out["reply"])

    def test_operations_miss_is_said_only_when_operations_said_it(self):
        # R908 round 3: "Operations 에는 없지만" for a VM Operations knows, or when Operations was not read.
        from test_logs import R
        known = RESOURCES + [R("vm-h1", "harbor-core-1", "VirtualMachine")]
        for label, client in (("known", FakeClient(self.LINES, resources=known)),
                              ("ops failed", FakeClient(self.LINES, resources=RESOURCES, fail="ops"))):
            with self.subTest(label):
                out = run(service(client).query("harbor-core-1 로그 오류", "harbor-core-1"))
                self.assertIn("(read as a host)", out["reply"])
                self.assertNotIn("Operations 에는 없지만", out["reply"])

    def test_an_fqdn_in_the_name_field_with_the_short_name_in_the_sentence(self):
        # R908-5: the sentence's short name kept the service word as the topic.
        for client in (FakeClient, KeywordClient):
            out = self.ask("harbor-core-1 로그 오류", "harbor-core-1.rainbow.lab", client=client)
            self.assertIn("(read as a host)", out["reply"])
        # And the short name on the keyword field, whose lines are stored under the FQDN.
        out = self.ask("harbor-core-1 로그 오류", "harbor-core-1", client=KeywordClient)
        self.assertIn("(read as a host)", out["reply"])
        self.assertNotIn("그 말이 든 줄 0줄", out["reply"])


class TestOpsKnowsKubernetesObjects159(unittest.TestCase):
    """159 run on a487c00 (#908): "kube-system" and "harbor-core" are Operations objects -- a Kubernetes namespace and a
    deployment -- so "not in Operations" never held, the text was never read, and both answered 0 lines. A Kubernetes
    object sends no syslog under its own name whatever Operations knows; a VM or a host of that name does."""

    LINES = TestReviewR908.LINES + [line(VM, "kube-system/coredns-7d8f9c6b5-x2k4p: error: plugin/errors: timeout", 14)]

    def ask(self, request, name, extra, client=FakeClient):
        return run(service(client(self.LINES, resources=RESOURCES + extra)).query(request, name))

    def test_a_namespace_or_deployment_operations_knows_is_read_in_the_text(self):
        from test_logs import R
        for name, kind, request, said in (
                ("kube-system", "KubernetesNamespace", "kube-system 로그 오류", "plugin/errors"),
                ("harbor-core", "Deployment", "harbor-core 최근 로그", "registry db"),
                ("harbor-core", "K8S-Pod", "harbor-core 로그 오류", "registry db")):
            for client in (FakeClient, KeywordClient):
                with self.subTest(f"{name} {kind} {client.__name__}"):
                    out = self.ask(request, name, [R("k8s-1", name, kind)], client)
                    lead = out["reply"].split("\n\n")[0]
                    self.assertIn("(read in the text)", lead)
                    self.assertIn(f"쿠버네티스 객체({kind})", lead)
                    self.assertNotIn("Operations 에도", lead)
                    self.assertIn(said, out["reply"])

    def test_a_kubernetes_object_no_line_names_is_said_as_that(self):
        from test_logs import R
        out = self.ask("harbor-portal 로그 오류", "harbor-portal", [R("k8s-2", "harbor-portal", "Deployment")])
        self.assertIn("본문에 'harbor-portal' 가 든 쿠버네티스 줄 중 오류 후보 0줄", out["reply"])
        self.assertNotIn("(read in the text)", out["reply"])

    def test_info_lines_only_are_not_said_as_no_line(self):
        # R908 round 4 P2: only error candidates are read, so a pod with INFO lines is not "in no line".
        from test_logs import R
        lines = self.LINES + [line(VM, "harbor-portal: INFO: GET /api/v2.0/ping 200", 11)]
        for request in ("harbor-portal 로그 오류", "harbor-portal 최근 로그"):
            with self.subTest(request):
                out = run(service(FakeClient(lines, resources=RESOURCES + [R("k8s-2", "harbor-portal", "Deployment")]))
                          .query(request, "harbor-portal"))
                self.assertNotIn("없음(not in the text", out["reply"])
                self.assertIn("오류 후보 0줄(error candidates only", out["reply"])

    def test_supervisor_nodes_and_operations_containers_are_not_kubernetes_objects(self):
        # R908 round 4 M6/M7: a K8S-Minion or K8S-Master is a node VM that sends syslog; "Container" is Operations'
        # own adapter group.
        from test_logs import R
        for kind in ("K8S-Minion", "K8S-Master", "Container"):
            with self.subTest(kind):
                out = self.ask("ks-vsp 로그 안 들어와", "ks-vsp", [R("x-1", "ks-vsp", kind)])
                self.assertNotIn("쿠버네티스 객체", out["reply"])
                self.assertNotIn("(read in the text)", out["reply"])

    def test_a_sender_kind_of_that_name_keeps_the_host_answer(self):
        # A Supervisor node (KubernetesNode) or a VM of the same name is a syslog sender: its 0 lines are not read
        # from other hosts' text (R908-1), and one sender among the exact objects is enough.
        from test_logs import R
        for extra in ([R("n-1", "ks-vsp", "KubernetesNode")],
                      [R("vm-9", "ks-vsp", "VirtualMachine"), R("k8s-3", "ks-vsp", "Deployment")]):
            with self.subTest(extra[0]):
                out = self.ask("ks-vsp 로그 안 들어와", "ks-vsp", extra)
                self.assertNotIn("(read in the text)", out["reply"])
                self.assertNotIn("쿠버네티스 객체", out["reply"])


class TestAdminQaFixes504(unittest.TestCase):
    """관리자 QA #504 의 1차 수정 / first-pass fixes for the admin's QA on #504."""

    def test_a_device_that_stopped_before_the_window_is_not_said_to_be_collecting(self):
        # F1: Operations 밖 ToR 이 3시간 전까지 보내고 멈췄다 -- "로그 수집이 멈춘 것과는 다름" 은 반대였다.
        lines = SVC_LINES + [line("ks-tor-01.rainbow.lab", "Ebra: %LINEPROTO-5-UPDOWN: Ethernet12 changed state to down",
                                  180 + k) for k in range(3)]
        out = run(service(FakeClient(lines, resources=RESOURCES)).query("지난 1시간 ks-tor-01 로그 안 들어와", "ks-tor-01"))
        self.assertNotIn("멈춘 것과는 다름", out["reply"])
        self.assertIn("syslog 전달 대상을 확인하세요", out["reply"])

    def test_a_host_named_in_the_sentence_is_read_without_the_service_lead(self):
        # F4: name="harbor" + "harbor.rainbow.lab 로그 오류" read the host; the lead said "searched in the text".
        out = ask("query", "harbor.rainbow.lab 로그 오류", "harbor")
        self.assertNotIn("Supervisor 서비스 이름", out["reply"])

    def test_an_alert_word_beside_a_service_name_says_the_alerts_were_not_read(self):
        # F3: "harbor 심각 알림 원인" answered the logs alone and said nothing of the alert half.
        out = ask("incident", "harbor 심각 알림 원인", "harbor")
        self.assertIn("Operations 알림은 이 답에 없음(alerts not read here)", out["reply"].split("\n\n")[0])
        out = ask("incident", "harbor 원인", "harbor")
        self.assertNotIn("Operations 알림은 이 답에 없음", out["reply"])

    def test_an_alert_argument_keeps_the_alert_path(self):
        # F6: the `and not alert` condition had no test of its own -- the alert path answers, not the service's logs.
        out = run(service(FakeClient(SVC_LINES, resources=RESOURCES)).incident("harbor 원인", "harbor", "harbor"))
        self.assertNotIn("Supervisor 서비스 이름", out.get("reply") or out.get("suggested_reply") or "")


if __name__ == "__main__":
    unittest.main()
