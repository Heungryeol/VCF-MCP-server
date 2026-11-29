"""#230 -- a product's security certification (CC / 보안기능확인서 / CSAP) is answered with how to check it.

Operations holds no such value. Before, "vCenter CC 인증 받았어?" called a stray operation and failed, and
"ESXi 가 CSAP 인증 받았는지" ended in an empty no_match. Same words and sentence as the NSX and vCenter servers.
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_slowdown import lab_service  # noqa: E402


def ask(text):
    return asyncio.run(lab_service().query(text))


class TestCertificationQuestion(unittest.TestCase):
    def test_every_phrasing_gets_the_way_to_check(self):
        for text in ("vSphere 보안기능확인서 있어?", "보안기능확인서 / CC 인증", "VCF 가 CC 인증 받았어?",
                     "vCenter CC 인증 받았어?", "ESXi 가 CSAP 인증 받았는지 알려줘", "Common Criteria 인증 범위",
                     "CC 인증서 발급 현황", "esx11 CC 인증 받았어?"):
            with self.subTest(text):
                out = ask(text)
                self.assertEqual(out.get("error"), "not_available_yet")
                self.assertEqual(out.get("topic"), "security-certification")
                self.assertIn("KISA", out["suggested_reply"])

    def test_it_names_no_owner_and_sends_nowhere(self):
        out = ask("VCF 가 CC 인증 받았어?")
        self.assertNotIn("owner", out)
        self.assertNotIn("redirect", out)
        self.assertNotIn("Where to check", out["suggested_reply"])
        self.assertIn("Do not name a product as the owner", out["next_step"])

    def test_an_elliptic_curve_certificate_is_not_a_certification_question(self):
        for text in ("vCenter ECC 인증서 적용 방법", "RSA 와 ECC 인증서 차이"):
            with self.subTest(text):
                self.assertNotEqual(ask(text).get("topic"), "security-certification")

    def test_csap_as_the_reason_for_a_feature_question_is_not_taken(self):
        out = ask("CSAP 인증 모의침투 점검 시 특정 경로 리다이렉션 가능 여부")
        self.assertNotEqual(out.get("topic"), "security-certification")

    def test_the_examples_in_the_reply_are_questions_this_server_answers(self):
        """문구만 보던 시험이다. 안내문은 "이 서버가 답한다" 고 단언하는데, 셋째 예시는 두 하네스에서
        no_match 였다(QA 2026-11-03, F8). Logs 쪽처럼 실제로 돌려 본다."""
        import test_scope_trend as trend

        reply = ask("CC 인증 받았어?")["suggested_reply"]
        service = trend.service()
        for example in ("알림 보여줘", "클러스터 알림 보여줘", "전체 리소스 사용량 추이 보여줘"):
            self.assertIn(example, reply)
            answered = trend.ask(service, example)
            self.assertNotIn("error", answered, f"{example}: {answered}")


if __name__ == "__main__":
    unittest.main()
