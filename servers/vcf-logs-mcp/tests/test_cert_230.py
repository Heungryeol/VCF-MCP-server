"""#230 -- a certification question is not a log question.

This server turns any sentence into a log window, so "VCF 가 CC 인증 받았어?" answered with the last 24 hours of
GPU errors. It now says how to check the certification and reads no log.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_logs import FakeClient, run, service  # noqa: E402


class TestCertificationQuestion(unittest.TestCase):
    def test_every_phrasing_gets_the_way_to_check_and_no_log_is_read(self):
        for text in ("vSphere 보안기능확인서 있어?", "보안기능확인서 / CC 인증", "VCF 가 CC 인증 받았어?",
                     "ESXi 가 CSAP 인증 받았는지 알려줘", "Common Criteria 인증 범위", "CC 인증서 발급 현황",
                     "esx11 CC 인증 받았어?"):
            with self.subTest(text):
                client = FakeClient()
                out = run(service(client).query(text))
                self.assertIn("KISA", out["reply"])
                self.assertNotIn("출처별", out["reply"])
                self.assertNotIn("Xid", out["reply"])

    def test_the_reply_names_no_owner(self):
        out = run(service().query("VCF 가 CC 인증 받았어?"))
        self.assertNotIn("Where to check", out["reply"])
        self.assertIn("이 서버는 이 환경의 로그만 읽습니다", out["reply"])

    def test_a_certificate_log_question_still_reads_the_log(self):
        for text in ("vCenter ECC 인증서 적용 방법", "지난 24시간 인증서 오류 로그"):
            with self.subTest(text):
                self.assertNotIn("KISA", run(service().query(text))["reply"])

    def test_csap_as_the_reason_for_a_feature_question_is_not_taken(self):
        out = run(service().query("CSAP 인증 모의침투 점검 시 특정 경로 리다이렉션 가능 여부"))
        self.assertNotIn("KISA", out["reply"])

    def test_the_examples_in_the_reply_are_questions_this_server_answers(self):
        reply = run(service().query("CC 인증 받았어?"))["reply"]
        for example in ("지난 24시간 오류 로그", "NSX 지난 1시간 오류 로그"):
            self.assertIn(example, reply)
            self.assertIn("로그(Logs)", run(service().query(example))["reply"])


if __name__ == "__main__":
    unittest.main()
