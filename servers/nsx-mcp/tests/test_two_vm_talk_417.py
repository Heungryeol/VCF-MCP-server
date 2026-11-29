"""#417: "web-01 VM 과 db-01 VM 통신에 문제가 있는지 확인해봐" went to the alarms list.

Two VM names plus a word about the two of them talking ("통신", "ping", "접속", "막혀" ...) is the question
dfw_between answers: which firewall rules touch the two. It used to need a firewall word ("방화벽", "규칙") in
the same sentence, and "문제가 있는지" pulled the sentence to `alarms`. The route is now also chosen for two
names + a VM word + a talk word, unless the sentence is about something else (alarms, logs, gateways, segments,
routing, how-to, performance).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_two_vm_talk_417
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from nsx_mcp.routes import match_route                    # noqa: E402
import test_dfw_between as T                              # noqa: E402

TWO_VMS = (
    "sc-fill01 VM 과 sc-mig01 VM 통신에 문제가 있는지 확인해봐",
    "web-01 VM 과 db-01 VM 통신에 문제가 있는지 확인해봐.",
    "web-01 VM 과 db-01 VM 이 ping 안 돼",
    "web-01 VM 이랑 db-01 VM 연결 확인해줘",
    "web-01 VM 과 db-01 VM 통신 확인",
    "web-01 과 db-01 VM 접속이 막혀",
)

ELSEWHERE = (
    ("web-01 VM 과 db-01 VM 알람 있어?", "alarms"),
    ("web-01 VM 과 db-01 VM 통신 로그 보여줘", None),
    ("web-01 VM 과 db-01 VM 이 t1-gw01 게이트웨이로 통신해?", "tier1s"),
    ("web-01 VM 과 db-01 VM 이 연결된 세그먼트", "segments"),
    ("web-01 VM 이 연결된 세그먼트", "segments"),
    ("web-01 VM 과 db-01 VM 통신 방법 알려줘", None),
    ("web-01 VM 과 db-01 VM CPU 비교", None),
    ("sc-fill01 VM 통신 문제가 있어", "alarms"),     # one name: not a question about two
    ("seg-web 와 연결된 VM 보여줘", None),
)


def key(sentence):
    route = match_route(sentence)
    return route.key if route else None


class TestTwoVmsTalkingGoToTheFirewallRead(unittest.TestCase):

    def test_the_route_is_dfw_between(self):
        for s in TWO_VMS:
            with self.subTest(s=s):
                self.assertEqual(key(s), "dfw_between")

    def test_the_answer_reads_the_rules_between_the_two(self):
        svc = T.service(T.ManyGroups())
        out = T.ask(svc, "web-01 VM 과 db-01 VM 통신에 문제가 있는지 확인해봐")
        self.assertEqual(out["used"]["query"], "dfw_between", out)

    def test_the_old_firewall_wording_still_goes_there(self):
        self.assertEqual(key(T.QUESTION), "dfw_between")
        self.assertEqual(key("web-01 VM, db-01 VM 의 트래픽 차단 규칙 보여줘"), "dfw_between")


class TestOtherQuestionsAreLeftAlone(unittest.TestCase):

    def test_sentences_about_something_else_keep_their_route(self):
        for s, want in ELSEWHERE:
            with self.subTest(s=s):
                self.assertEqual(key(s), want)

    def test_no_vm_word_and_a_bare_connect_is_not_enough(self):
        # without "VM" the talk word must be 통신/ping/핑/접속/막혀 (test_two_names_talk_417 has the rest)
        self.assertIsNone(key("web-01 과 db-01 연결 확인해줘"))


if __name__ == "__main__":
    unittest.main()
