"""#496: a Supervisor service in the name argument ("harbor 로그에 오류 있어?" -> name="harbor") is a topic, not a host.

159, 2026-11-11 (VKS 32 sentences): the agent called logs_query with name="harbor"; the name was read as a hostname,
0 lines came back and the agent told the operator that no logs were collected. Without the name the same sentence
found 288 thousand lines holding the service's name.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from test_logs import FakeClient, LINES, RESOURCES, line, run, service   # noqa: E402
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

    def test_a_pod_name_is_pointed_at_the_sentence_form(self):
        lead = ask("query", "harbor-core 로그 오류", "harbor-core")["reply"].split("\n\n")[0]
        self.assertIn("'harbor-core' 호스트 이름으로 이 기간 받은 로그 0줄", lead)
        self.assertIn("이름 칸 없이 문장으로 물어보세요('harbor 로그에 오류 있어?')", lead)

    def test_a_host_that_sent_other_lines_is_not_said_to_have_sent_none(self):
        # esx10 sent a line, none holding the topic's words: 0 topic lines, but the host exists in the store.
        out = ask("query", "esx10 vMotion 로그 오류", "esx10")
        self.assertNotIn("호스트가 없음", out["reply"])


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
