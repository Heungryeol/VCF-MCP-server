"""A question that filters or counts on a value inside the log lines is answered "not supported", with no log read.

159 lab, 2026-11-19 (customer LB latency inquiry): "HttpResponse.ServerTime 이 60초 넘는 로그를 시간대별로" answered with
a 24-hour error summary of every host and the ten newest lines, and nothing said the question was not answered.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_logs import FakeClient, run, service  # noqa: E402

ASKED = (
    "같은 URI 요청 중 HttpResponse.ServerTime 이 60초 넘는 로그를 시간대별로 몇 건인지 알려줘",
    "LB 접속 로그에서 ServerTime 과 TotalTime 이 큰 요청을 클라이언트 IP 별로 모아줘",
    "로그에서 응답이 30초 넘는 요청을 시간대별로 보여줘",
    "TotalTime 5초 이상인 로그 top 10",
)
NOT_ASKED = (
    "지난 24시간 오류 로그",
    "esx08 어제 17시부터 22시까지 오류 로그 시간대별로 몇 건이야",
    "로그가 60초 넘게 안 들어와",
    "ServerTime 이 들어간 로그 찾아줘",
)


class TestFieldAnalysisIsSaidNotSupported(unittest.TestCase):
    def test_each_phrasing_says_it_cannot_and_reads_no_log(self):
        for text in ASKED:
            with self.subTest(text):
                client = FakeClient()
                out = run(service(client).query(text))
                self.assertEqual(out["used"], {"query": "field analysis"})
                self.assertIn("하지 않습니다(not supported)", out["reply"])
                self.assertNotIn("출처별", out["reply"])
                self.assertNotIn("오류 후보", out["reply"])

    def test_the_things_it_can_do_are_said(self):
        reply = run(service().query(ASKED[0]))["reply"]
        self.assertIn("문구가 들어간 줄 찾기", reply)
        self.assertIn("Explore Logs", reply)

    def test_an_ordinary_log_question_is_read_as_before(self):
        for text in NOT_ASKED:
            with self.subTest(text):
                out = run(service().query(text))
                self.assertNotIn("not supported", out.get("reply", ""))

    def test_a_quoted_phrase_is_still_searched(self):
        out = run(service().query('"ServerTime" 들어간 로그를 시간대별로 몇 건인지 찾아줘'))
        self.assertNotIn("not supported", out.get("reply", ""))

    def test_the_example_in_the_reply_is_a_question_this_server_answers(self):
        out = run(service().query('"ServerTime" 들어간 로그 찾아줘'))
        self.assertNotIn("not supported", out.get("reply", ""))


if __name__ == "__main__":
    unittest.main()
