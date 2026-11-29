"""#517: "암호화" 질문에 비밀번호 만료 계정 표가 나왔다 -- "암호화" 안의 "암호" 가 비밀번호 낱말로 읽혔다.
#517: an encryption question got the expiring-password-accounts table; the "암호" inside "암호화" read as "password".
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import test_fix1026 as F                                           # noqa: E402
from test_best_practice_514 import ask                             # noqa: E402
from product_mcp.tools import ToolService, wire_len                # noqa: E402
from product_mcp.topics import asks_encryption                     # noqa: E402

ENCRYPTION = ("vSAN 암호화 켜져 있어?", "vSAN 암호화 상태 보여줘", "VM 암호화 상태 보여줘", "암호화된 VM 목록",
              "데이터 암호화 설정 확인", "vSAN 데이터 암호화 여부", "sc-fill01 암호화돼 있어?", "암호화 상태 요약",
              "전체 클러스터 암호화 여부 요약", "ks-log01 암호화 상태", "catalog VM 암호화 상태")
PASSWORD = ("비밀번호 만료 계정 목록", "암호 만료 임박 계정", "root 암호 언제 만료돼?", "암호가 만료된 계정 있어?",
            "password 만료 계정")


class TestEncryptionIsNotAPasswordQuestion(unittest.TestCase):
    def test_an_encryption_question_never_reads_the_password_accounts(self):
        for q in ENCRYPTION:
            with self.subTest(q=q):
                fake = F.Fake()
                out = ask(q, F.service(fake))
                self.assertFalse([p for _, p in fake.calls if "password-management" in p], fake.calls)
                self.assertNotIn("만료 임박 계정", out.get("reply") or out.get("suggested_reply") or "")

    def test_it_says_in_one_call_that_the_state_is_not_read_and_where_to_look(self):
        for q in ENCRYPTION:
            with self.subTest(q=q):
                fake = F.Fake()
                out = ask(q, F.service(fake))
                self.assertEqual(out.get("topic"), "encryption", out)
                self.assertEqual(fake.calls, [])
                text = out.get("reply") or out.get("suggested_reply") or out.get("detail") or ""
                self.assertIn("읽지 못한 것이지 꺼져 있다는 뜻이", text)
                # "Operations 에 값이 없다" 가 아니다 -- SPM 은 읽는다(QA H1) / not "Operations lacks it": SPM reads it
                self.assertIn("이 MCP 서버(ops_query)에는", text)
                self.assertIn("Security Posture Management", text)
                self.assertIn("Where to check", text)
                self.assertNotIn("owner", out)
                self.assertLessEqual(wire_len(out), 2_800)
                # 인증 주제의 "certified" 가 아니라 이 주제의 지시(리뷰 R598-1) / this subject's instruction, not the certification one
                self.assertIn("whether encryption is on or off", out.get("next_step", ""))
                self.assertNotIn("certified", out.get("next_step", ""))
                self.assertIn("'vSAN 암호화 가이드 문서 알려줘'", text)

    def test_a_password_question_still_reads_the_password_accounts(self):
        for q in PASSWORD:
            with self.subTest(q=q):
                fake = F.Fake()
                ask(q, F.service(fake))
                self.assertTrue([p for _, p in fake.calls if "password-management" in p], fake.calls)

    def test_the_password_word_test_skips_the_word_inside_encryption(self):
        self.assertFalse(ToolService._asks_password("vsan 암호화 켜져 있어?"))
        self.assertTrue(ToolService._asks_password("암호화된 vm 의 root 암호 만료"))
        self.assertTrue(ToolService._asks_password("root 암호"))

    def test_other_questions_that_mention_encryption_keep_their_route(self):
        # 알림·모범 사례는 그쪽 질문이다 / alerts and best practice keep their own route
        fake = F.Fake()
        out = ask("암호화 관련 알림 있어?", F.service(fake))
        self.assertNotEqual(out.get("topic"), "encryption")
        self.assertTrue([p for _, p in fake.calls if "alerts" in p], fake.calls)
        self.assertEqual(ask("vSAN 암호화 베스트 프랙티스 알려줘", F.service()).get("topic"), "best_practice")
        self.assertEqual(ask("VM 암호화 방법 알려줘", F.service()).get("topic"), "documentation")
        fake = F.Fake()
        ask("인증서 암호화 알고리즘", F.service(fake))
        self.assertTrue([p for _, p in fake.calls if "certificate" in p], fake.calls)

    def test_alert_and_password_sentences_are_answered_before_this_spot(self):
        # QA: 알림 경로와 비밀번호 검사가 이 자리보다 앞이다 / the alert route and the password test come first
        fake = F.Fake()
        ask("암호화 실패 경고 있어?", F.service(fake))
        self.assertTrue([p for _, p in fake.calls if "alerts" in p], fake.calls)
        fake = F.Fake()
        ask("암호화된 VM 의 root 암호 만료", F.service(fake))
        self.assertTrue([p for _, p in fake.calls if "password-management" in p], fake.calls)

    def test_routes_ahead_of_the_password_spot_keep_their_answers(self):
        # QA: 게이트에 두었을 때 "vSAN 상태랑 암호화 여부"·"암호화 이슈 있어?" 가 vSAN·알림 답을 잃었다
        # QA: in the topic gate these lost their vSAN and alert answers
        for q, hit in (("vSAN 상태랑 암호화 여부 알려줘", "resources"), ("vSAN 상태, 암호화 여부 알려줘", "resources"),
                       ("vSAN 암호화 이슈 있어?", "alerts"), ("vSAN 암호화 오류", "alerts")):
            with self.subTest(q=q):
                fake = F.Fake()
                out = ask(q, F.service(fake))
                self.assertNotEqual(out.get("topic"), "encryption")
                self.assertTrue([p for _, p in fake.calls if hit in p], fake.calls)

    def test_english_words_and_names_are_not_looked_at(self):
        # 셋째 QA M1·M2: 영어 낱말을 보니 VM 이름 "vm-encrypt" 와 "host CPU 사용률 encryption" 이 이 답으로 가려졌다.
        # Third QA M1/M2: matching the English words hid the VM name "vm-encrypt" and metric questions behind this answer.
        for q in ("vm-encrypt CPU 사용률", "VM-Encryption 상태", "encrypt-test-01 CPU 사용률", "encrypted VM list",
                  "host CPU 사용률 encryption", "encrypted datastore 용량", "vSAN encryption enabled?"):
            with self.subTest(q=q):
                self.assertFalse(asks_encryption(q))
                self.assertNotEqual(ask(q, F.service()).get("topic"), "encryption")
        fake = F.Fake()
        ask("encrypt-test-01 CPU 사용률", F.service(fake))
        self.assertTrue([p for _, p in fake.calls if "stats" in p], fake.calls)     # the metric route, as on main


if __name__ == "__main__":
    unittest.main()
