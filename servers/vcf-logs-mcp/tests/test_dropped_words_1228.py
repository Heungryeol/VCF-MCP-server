"""Words of a log question that were dropped, with a wider answer in their place (12-28, round 4).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_dropped_words_1228
"""
import asyncio
import time
import unittest
from unittest import mock

import test_logs as T
from logs_mcp import saidwords, service, timewin
from test_hours_of_a_day_1225 import at

MONDAY, SUNDAY = at("2026-12-28T14:20"), at("2026-12-27T15:00")


class TestAPartOfADayOrAWeekend(unittest.TestCase):
    """"새벽 에러 로그" and "지난 주말 에러 로그" read the last 24 hours, "어제 새벽 …" all of yesterday; Operations reads 0-6 and Saturday to Sunday."""

    def test_it_is_read(self):
        for now, q, a, b in ((MONDAY, "새벽 에러 로그", "28T00:00", "28T06:00"), (MONDAY, "새벽에 난 esx08 오류 로그 보여줘", "28T00:00", "28T06:00"), (MONDAY, "오늘 새벽 vMotion 실패 로그", "28T00:00", "28T06:00"),
                             (MONDAY, "어제 새벽 에러 로그", "27T00:00", "27T06:00"), (MONDAY, "어제 저녁 esx09 오류 로그", "27T18:00", "28T00:00"), (at("2026-12-28T03:30"), "새벽 에러 로그", "28T00:00", "28T03:30"),
                             (MONDAY, "지난 주말 에러 로그", "26T00:00", "28T00:00"), (MONDAY, "주말 동안 esx08 오류 로그", "26T00:00", "28T00:00"),
                             (SUNDAY, "지난 주말 에러 로그", "19T00:00", "21T00:00"), (SUNDAY, "이번 주말 에러 로그", "26T00:00", "27T15:00")):
            self.assertEqual(timewin.parse_window(q, now)[:2], (at(f"2026-12-{a}"), at(f"2026-12-{b}")), q)
        self.assertIn("지금까지만 읽음", timewin.parse_window("주말 에러 로그", SUNDAY)[2])
        self.assertEqual(timewin.parse_window("오늘 오전 에러 로그", MONDAY)[:2], (at("2026-12-28T00:00"), at("2026-12-28T12:00")))

    def test_with_another_word_beside_it_the_sentence_is_read_as_before(self):
        for q in ("새벽 이후 에러 로그", "새벽부터 에러 로그", "새벽 말고 에러 로그", "주말 빼고 에러 로그", "매일 새벽 에러 로그", "주말마다 에러 로그", "새벽에 재부팅한 esx08 로그", "지난 주말 대비 에러 로그",
                  "새벽과 저녁 에러 로그", "새벽 배치 작업 로그", "평일 말고 주말 에러 로그", "지지난 주말 에러 로그", "esx08 주말 로그 since patch"):
            self.assertTrue(timewin.parse_window(q, MONDAY)[2].startswith("기본 24시간"), q)
        for q, how in (("새벽 2시 에러 로그", "그 시각 앞뒤 1시간"), ("새벽 3시부터 5시까지 에러 로그", "그 시간대"), ("지난 7일 새벽 에러 로그", "지난 7일"), ("어제와 오늘 새벽 로그", "어제 하루")):
            self.assertEqual(timewin.parse_window(q, MONDAY)[2], how, q)


LINES = [T.line("esx08.rainbow.lab", "hostd: something failed error eight", 30), T.line("esx09.rainbow.lab", "vmkernel: a task failed error nine", 25),
         T.line("esx10.rainbow.lab", "sshd[123]: connection timeout failed error ten", 20), T.line("esx10.rainbow.lab", "sshd[9]: session opened", 18),
         T.line("ks-vc01", "vpxd 77 - - operation failed error vc", 22)]
WORDS = ("error eight", "error nine", "error ten", "opened", "error vc")


def ask(q, client=None, **kw):
    return T.run(T.service(client or T.KeywordClient(lines=LINES)).query(q, **kw))


def said(reply):
    return {w.split()[-1] for w in WORDS if w in reply}


class TestAConditionOnTheLines(unittest.TestCase):
    def test_a_severity_is_said_not_to_be_applied(self):
        for q, word in (("경고 로그만", "경고"), ("critical 로그", "critical"), ("esx08 warning 이상 로그 보여줘", "warning"), ("심각 레벨 에러 로그", "심각"), ("info 로그 보여줘", "info")):
            first = ask(q)["reply"].split("\n")[0]
            self.assertTrue(first.startswith("로그(Logs) "), first)                                 # the gateway reads an answer by this
            self.assertIn(f"'{word}' 심각도로는 거르지 않음(severity not applied)", first, q)
        for q in ("심각한 오류 로그 보여줘", "경고 알림 관련 로그", "오류 로그", "정보 로그", "esx08 에러 로그", "critical-app-01 로그"):
            self.assertEqual(saidwords.severity(q), "", q)

    def test_a_word_said_without_quotes(self):
        for q in ("timeout 포함된 로그", "timeout 이 들어간 로그 보여줘", "esx10 timeout 이 들어간 로그", "timeout 포함된 에러 로그", "timeout 이라는 단어가 들어간 로그 몇 건"):
            self.assertEqual(said(ask(q)["reply"]), {"ten"}, q)
        for q, left in (("connection timeout 포함된 로그", "connection timeout"), ("vMotion 로그 중 timeout 포함된 로그", "timeout"), ("sshd timeout 포함된 로그", "timeout")):
            self.assertIn(f"'{left}' 이(가) 든 줄만 거르지 않음(not applied)", ask(q)["reply"].split("\n")[0], q)
        for q in ("error 포함된 로그", "esx08 이 포함된 로그", "timeout 포함되지 않은 로그", "timeout 포함된 로그 빼고 에러 로그", "'timeout' 포함된 로그", "vCenter 가 포함된 로그", "포함된 로그"):
            self.assertEqual(saidwords.held_word(q, lambda w: False), ("", ""), q)

    def test_a_program(self):
        for q, lines in (("sshd 로그", {"ten", "opened"}), ("sshd 로그 오류", {"ten"}), ("vpxd 로그 오류", {"vc"}), ("esx10 sshd 로그 보여줘", {"ten", "opened"}), ("'sshd' 들어간 로그 찾아줘", {"ten", "opened"})):
            self.assertEqual(said(ask(q)["reply"]), lines, q)
        self.assertIn("그 말이 든 줄 0줄", ask("esx08 sshd 로그")["reply"])                          # said of the word, the host's lines came in
        self.assertIn("esx08, esx09 의 로그", ask("ks-mgmt-cl01 sshd 로그 보여줘")["reply"])            # a cluster through its hosts still
        self.assertTrue(ask("sshd 빼고 에러 로그")["reply"].startswith("'sshd' 만 빼고 찾는 조회는 지원하지 않아"))
        for q in ("vpxd-svcs 로그", "my-sshd 로그", "sshd-01 로그", "hostd 로그"):
            self.assertEqual(saidwords.programs(q), (), q)
        self.assertEqual(ask("vpxd 로그 오류", client=T.FakeClient(fail="search"))["error"], "search")


NODE = "423c8ee791df214a01895a643bacd3ab"
KUBE = LINES + [T.line(NODE, "kubelet: pod kube-system/coredns failed error kube", 12), T.line(NODE, "harbor-core failed error harbor", 11)]
OBJECTS = T.RESOURCES + [T.R("n1", "kube-system", "K8S-Namespace"), T.R("n2", "harbor-core", "Deployment"), T.R("f1", "real-time", "Folder")]


class TestANameWithNoDigit(unittest.TestCase):
    """"kube-system 로그 오류" with the name field empty was answered with the errors of every host (158, 12-28)."""

    def client(self, **kw):
        return T.KeywordClient(lines=KUBE, resources=OBJECTS, **kw)

    def test_it_is_answered_as_with_the_name_filled(self):
        for q, name in (("kube-system 로그 오류", "kube-system"), ("kube-system 로그 보여줘", "kube-system"), ("지난 24시간 kube-system 오류 로그", "kube-system"), ("kube-system의 오류 로그", "kube-system"),
                        ("harbor-core 로그 오류", "harbor-core"), ("kube-system 네임스페이스 파드 오류 로그", "kube-system"), ("kube-system 오류 로그 시간대별 몇 건", "kube-system")):
            got = ask(q, client=self.client())["reply"]
            self.assertEqual(got, ask(q, client=self.client(), name=name)["reply"], q)
            self.assertIn(f"본문에서 '{name}' 를 찾음", got, q)
            self.assertEqual(said(got), set(), q)

    def test_a_word_that_is_no_object_or_is_not_asked_for_is_left(self):
        for q in ("cert-manager 로그 오류", "cross-site vMotion 오류 로그", "real-time 로그 오류", "kube-system 빼고 오류 로그", "kube-system 외 오류 로그", "power-on 실패 로그", "gpu-operator 로그 오류",
                  "kube-system 과 harbor-core 오류 로그", "'kube-system' 들어간 로그", "/var/kube-system 로그 오류", "root@kube-system 로그 오류"):
            self.assertEqual(T.run(T.service(self.client())._known_name(q)), ("", ""), q)

    def test_a_lookup_that_fails_leaves_the_answer(self):
        class Slow(T.KeywordClient):
            async def ops(self, *a, **kw):
                await asyncio.sleep(30)
        began = time.perf_counter()
        with mock.patch.object(service, "NAME_LOOKUP_S", 0.05):
            for client in (self.client(fail="ops"), Slow(lines=KUBE)):
                for q in ("kube-system 로그 오류", "kube-system 로그 보여줘"):
                    out = ask(q, client=client)["reply"]
                    self.assertLessEqual({"eight", "nine", "ten", "vc"}, said(out), q)
                    first = out.split("\n")[0]
                    self.assertTrue(first.startswith("로그(Logs) 전체 호스트"), first)
                    self.assertIn("'kube-system' 이름을 Operations 에서 확인하지 못해 이름으로 좁히지 않고 읽음(name not checked)", first)
        self.assertLess(time.perf_counter() - began, 10)
        self.assertNotIn("확인하지 못해", ask("cert-manager 로그 오류", client=self.client())["reply"])                # looked up, and no such object

    def test_operations_is_asked_only_for_such_a_word(self):
        for q in ("오류 로그", "real-time 로그", "esx08 kube-system 오류 로그", "Link-Down 로그"):
            c = self.client()
            ask(q, client=c)
            self.assertEqual(c.ops_calls, [], q)


if __name__ == "__main__":
    unittest.main()
