"""Issue #603 (admin, 159 11-13): "vSAN 암호화 켜져 있어?" -> the appliance's local accounts ("1대를 표시합니다.", root).

vcenter_query has no route that reads encryption state. The sentence fell into the API search; on 159 that chose
get_api_appliance_local_accounts. Operations had the same shape (#517: "암호" inside "암호화" read as a password word),
fixed in #598 with a "not read, where to check" answer.

  - roadmap.TOPICS "encryption": the Korean 암호화 -> that answer, in Operations' words, no owner named (Operations
    does not read it either; a hand-over would come back, #520). Last in the table: a sentence with another topic
    ("vSAN 상태랑 암호화 여부") keeps that topic's hand-over.
  - Not the English "encrypt": VM names such as "vm-encrypt" (#598 third QA).
  - A document question goes to the documents first; one they do not answer is "not found", not this reply.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_encryption_603
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                                     # noqa: E402
from vcenter_mcp.config import Config                                 # noqa: E402
from vcenter_mcp.roadmap import TOPICS, as_result, unsupported_topic  # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                           # noqa: E402
from vcenter_mcp.tools import ToolService                             # noqa: E402

STATE = ("vSAN 암호화 켜져 있어?", "VM 암호화 상태 보여줘", "sc-fill01 암호화돼 있어?", "암호화된 VM 목록",
         "암호화 상태 요약", "vCenter 키 공급자 암호화 상태")


class TestTheTopic(unittest.TestCase):

    def test_encryption_state_sentences(self):
        for q in STATE:
            with self.subTest(q=q):
                topic = unsupported_topic(q)
                self.assertIsNotNone(topic)
                self.assertEqual(topic.key, "encryption")

    def test_english_beside_a_word_asking_for_state(self):
        # Admin QA 607-2: "vSAN encryption 켜져 있어?" stayed needs_identifiers / no_match.
        for q in ("vSAN encryption 켜져 있어?", "vSAN 인크립션 켜져 있어?", "is vSAN encryption enabled?",
                  "show vSAN encryption status", "list encrypted VMs", "encrypted VM 목록"):
            with self.subTest(q=q):
                topic = unsupported_topic(q)
                self.assertIsNotNone(topic, q)
                self.assertEqual(topic.key, "encryption")

    def test_not_these(self):
        for q in ("root 암호 언제 만료돼?", "암호 변경 절차", "vm-encrypt 상태", "VM 목록 보여줘",
                  "VM Encryption Policy 스토리지 정책 상세", "이름에 encrypted 들어간 VM", "vm-encryption-01 상태 보여줘"):
            with self.subTest(q=q):
                topic = unsupported_topic(q)
                self.assertTrue(topic is None or topic.key != "encryption", q)

    def test_another_topic_keeps_its_hand_over(self):
        self.assertEqual(TOPICS[-1].key, "encryption")
        self.assertNotEqual(unsupported_topic("vSAN 상태랑 암호화 여부").key, "encryption")

    def test_the_reply(self):
        out = as_result(unsupported_topic("vSAN 암호화 켜져 있어?"))
        self.assertEqual(out["error"], "not_available_yet")
        self.assertNotIn("owned_by", out)
        self.assertNotIn("redirect", out)
        reply = out["suggested_reply"]
        for said in ("읽지 못한 것이지 꺼져 있다는 뜻이 아닙니다", "Security Posture Management", "키 공급자",
                     "그 밖의 암호화(vMotion·호스트·백업·NSX)는 그 제품의 설정 화면"):
            self.assertIn(said, reply)
        self.assertIn("on or off", out["note"])
        self.assertNotIn("certified", out["note"])


class TestTheTool(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        demo_dryrun.build(2800)
        config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True,
                        lean_tools=True, turn_memory="none")
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        cls.svc = ToolService(config, index, demo_dryrun.Rest())
        cls.svc.vim = demo_dryrun.Vim()

    def ask(self, q):
        return asyncio.run(self.svc.query(request=q, limit=15))

    def test_state_is_not_a_list(self):
        for q in STATE:
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertEqual(out.get("error"), "not_available_yet", out)
                self.assertNotIn("1대를 표시합니다", str(out))

    def test_a_storage_policy_question_is_the_policy_list(self):
        # Admin QA 607-1: VM Encryption Policy is a storage policy this server lists; these answered "not read".
        for q in ("암호화 스토리지 정책 보여줘", "스토리지 정책 중 암호화 정책 있어?",
                  "vSAN Default Storage Policy 에 암호화 들어 있어?", "VM Encryption Policy 스토리지 정책 상세"):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertNotEqual(out.get("error"), "not_available_yet", q)
                self.assertEqual((out.get("used") or {}).get("op_id"), "get_api_vcenter_storage_policies", out.get("used"))

    def test_english_state_sentences_get_the_reply(self):
        for q in ("vSAN encryption 켜져 있어?", "list encrypted VMs"):
            with self.subTest(q=q):
                self.assertEqual(self.ask(q).get("error"), "not_available_yet", q)

    def test_a_document_question_is_not_this_reply(self):
        # No documents loaded here: the how-to is "not found", not "not read".
        out = self.ask("VM 암호화 설정 방법")
        self.assertNotEqual(out.get("topic"), "암호화 상태(vSAN 저장 데이터·VM·키 공급자)")


if __name__ == "__main__":
    unittest.main()
