"""The agent's calls on 159 (12-23): logs_query(name="host", request="어제 에러 로그 많이 낸 호스트") was answered "'host' 호스트
이름으로 이 기간 받은 로그 0줄". A kind word is no object's name, and the sentence asks which hosts have the most error lines.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kind_name_1224
"""
import unittest
from unittest import mock

from test_counts import AggClient, asked, terms
import test_logs
from test_logs import FakeClient, line, run, service

from logs_mcp import service as logs_service, timewin
from logs_mcp.aggregate import asks_counts
from logs_mcp.api_client import LogsError
from logs_mcp.service import without_kind

ASKED = "어제 에러 로그 많이 낸 호스트"
ROWS = [("esx09.rainbow.lab", 120), ("esx08.rainbow.lab", 7)]


class TestAKindWordInTheNameField(test_logs._FixedClock):
    def test_the_159_call(self):
        client = AggClient(terms(ROWS))
        reply = run(service(client).query(ASKED, name="host"))["reply"]
        self.assertNotIn("'host'", reply)
        self.assertRegex(reply.splitlines()[0], r"전체 호스트\(all hosts\) 오류 후보 줄.*호스트별 줄 수 상위 2개")
        self.assertLess(reply.index("esx09"), reply.index("esx08"))
        self.assertNotIn('"host"', str(asked(client)[0].get("query")))

    def test_every_kind_word_reads_as_no_name_in_the_three_tools(self):
        for q in ("esx09 에러 로그 보여줘", "오류 로그 보여줘", "esx08 과 주변 객체 로그 비교해줘"):
            for tool in ("query", "incident", "correlate"):
                want = run(getattr(service(FakeClient()), tool)(q))
                for name in ("host", "Hosts", "호스트", "vm", "VMs", "server", "서버", "esxi", "ESXi 호스트", "가상 머신", "HostSystem", " host "):
                    with self.subTest(q, tool=tool, name=name):
                        self.assertEqual(run(getattr(service(FakeClient()), tool)(q, name=name)), want)

    def test_a_name_stays_a_name(self):
        for name in ("esx08", "esx", "host01", "prod-host", "db-server", "vm-7", "ks-dsm-01", "web 서버", "vCenter", "harbor", ""):
            self.assertEqual(without_kind("오류 로그 보여줘", name), name)

    def test_something_the_sentence_says_is_called_that(self):
        for q in ("host 라는 VM 의 로그", "host라는 VM 로그 보여줘", "'host' 로그 보여줘", "이름이 host 인 장비 로그", "logs of the VM named host"):
            self.assertEqual(without_kind(q, "host"), "host", q)
        lines = [line("host", "vmkernel: device failed with code 1", 5)]
        self.assertIn("로그(Logs) host ", run(service(FakeClient(lines=lines)).query("host 라는 VM 의 에러 로그", name="host"))["reply"])
        for q in ("host 이름별 로그 보여줘", "호스트 로그", "localhost 라는 말이 든 로그"):
            self.assertEqual(without_kind(q, "host"), "", q)


class TestAMachineReallyCalledThat(unittest.TestCase):
    LINES = [line("server", "nginx: worker process failed", 5), line("esx08.rainbow.lab", "vmkernel: device failed with code 1", 5)]

    def test_lines_under_exactly_that_name_make_it_a_name(self):
        head = run(service(FakeClient(lines=self.LINES)).query("에러 로그 보여줘", name="server"))["reply"]
        self.assertIn("'server' 는 종류 낱말이지만 이 이름으로 이 기간 받은 줄이 있어", head)
        self.assertRegex(head, r"로그\(Logs\) server .*전체 1줄")

    def test_only_an_exact_name_and_only_where_the_sentence_leaves_it_open(self):
        for lines, q in (([line("server-01", "nginx: failed", 5)], "에러 로그 보여줘"), (self.LINES, "esx08 에러 로그 보여줘"), (self.LINES, "오류가 가장 많은 호스트"),
                         *((self.LINES, q) for q in ("모든 서버 에러 로그", "전체 호스트 에러 로그", "호스트별 에러 로그 보여줘", "vCenter 에러 로그",
                                                     "NSX 에러 로그", "ESXi 에러 로그", "all servers error logs", "VKS 파드 에러 로그"))):
            with self.subTest(q):
                reply = run(service(FakeClient(lines=lines)).query(q, name="server"))["reply"]
                self.assertNotIn("종류 낱말이지만", reply)
                self.assertNotIn("로그(Logs) server ", reply)

    def test_the_sentence_that_says_so_needs_no_remark(self):
        self.assertNotIn("종류 낱말이지만", run(service(FakeClient(lines=self.LINES)).query("server 라는 VM 의 에러 로그", name="server"))["reply"])


class TestWhichHostsHaveTheMostErrors(unittest.TestCase):
    def setUp(self):
        # One moment for the answers compared: their first line names the window to the minute.
        now = timewin.now_ms()
        for module in (timewin, logs_service):
            still = mock.patch.object(module, "now_ms", lambda: now)
            still.start()
            self.addCleanup(still.stop)

    def test_the_sentences(self):
        for q in (ASKED, "오류가 가장 많은 호스트 어디야?", "지난 24시간 에러 많은 서버 알려줘", "최근 7일 동안 오류 로그 제일 많이 난 호스트 순위"):
            got = asks_counts(q)
            self.assertTrue(got is not None and got.kind == "host" and got.most_errors, q)
        for q in ("로그 많이 보내는 호스트", "에러 로그 보여줘", "esx08 에러 로그 많이 났어?", "에러 로그 많은 호스트 말고 적은 호스트", "디스크 에러 로그 많이 낸 호스트",
                  "vSAN 오류가 가장 많은 호스트", "에러 로그 많이 낸 VM", "에러 많은 호스트의 원인", "오류가 많은 시간대"):
            self.assertIsNone(asks_counts(q), q)

    def test_a_store_that_does_not_count_answers_as_before(self):
        before = run(service(FakeClient()).query("에러 로그 보여줘"))["reply"].splitlines()[0]
        for client in (AggClient(error=LogsError("search", "HTTP 500")), AggClient({"events": {"total": 5, "hits": []}}), AggClient(terms([]))):
            reply = run(service(client).query("오류가 가장 많은 호스트"))["reply"]
            self.assertEqual(reply.splitlines()[0], before)
            self.assertIn("패턴(Pattern)", reply)


if __name__ == "__main__":
    unittest.main()
