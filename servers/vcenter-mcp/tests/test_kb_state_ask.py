"""#204 item 1: "<state noun> 어떻게 돼?" asks what a setting IS -- the environment's, not a manual's.

"vCenter 버전이 어떻게 돼?" went to the documents (KB 318256) and "vCenter 버전 알려줘" to the builds table: 어떻게 is
in _DOC_WORDS and in _ASKS_HOW as a how-to word, so it voted for the manual whatever else the sentence was. The
sentence 폴트 도메인 구성 어떻게 돼 있어? was worse -- wants_kb was already False, but the route's own exclude list
holds 어떻게, so no route took it and the answer was `no_match`.

The fix reads the sentence without the phrase when a state noun stands RIGHT before it (kb.without_state_ask), in
wants_kb from rung 5 on and in match_fleet_queries. The classes below are the point of this file:

  * StateAsksAreLive        the sentences that flip, and the routes that now take them
  * HowToAndConsequenceStay the neighbours that must keep their document. A noun not right before 어떻게 돼 ("순서가
                            어떻게 돼", "설정하면 어떻게 돼", "어떻게 하면 돼") is not a state question.
  * LeftOpen                what this does NOT fix, pinned so a change shows (a state noun outside the list)

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_state_ask
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import wants_kb, without_state_ask   # noqa: E402
from vcenter_mcp.vim_client import match_fleet_query   # noqa: E402

# The five of the issue (QA 2026-11-03) and the polite forms of the same questions.
STATE_ASKS = (
    "vCenter 버전이 어떻게 돼?",
    "ESXi 버전 어떻게 돼?",
    "NSX 노드 OS 버전 어떻게 돼?",
    "NSX admin 비밀번호 정책이 어떻게 돼?",
    "폴트 도메인 구성 어떻게 돼 있어?",
    "DRS 설정은 어떻게 돼?",
    "vCenter 버전이 어떻게 되나요?",     # "되나요" is in _GUIDANCE (rung 5): read without the phrase too
    "NSX Manager 버전 어떻게 되나요",
)
# Same shapes that were already live (a weak-live word like 돼 있어 or 상태): they must not move.
ALREADY_LIVE = (
    "ESXi 호스트 설정이 어떻게 돼 있어?",
    "클러스터 HA 설정 어떻게 되어 있어?",
    "bvx-testvm01 부팅 옵션 어떻게 되어 있어?",
    "esx11 상태가 어떻게 돼?",
    "라이선스 상태 어떻게 돼?",
)
# 어떻게 is a how-to, a consequence, or "what happened" here: the document keeps them.
STAY_DOCUMENT = (
    "9.1 로 업그레이드하는 순서가 어떻게 돼?",    # the noun before 어떻게 is 순서, a procedure (baseline K19)
    "인증서 교체 방법이 어떻게 돼?",
    "vCenter 설정을 바꾸면 어떻게 돼?",           # a consequence: 설정 is not right before 어떻게
    "VM 구성을 변경하려면 어떻게 돼?",
    "스냅샷 통합이 실패하면 어떻게 돼?",
    "ESXi 업그레이드는 어떻게 해?",
    "HA 설정은 어떻게 하면 돼?",                  # 어떻게 하면: how to, whatever follows
    "로그 보관 정책은 어떻게 하면 돼?",
    "설정 어떻게 해야 돼?",
    "버전 업그레이드는 어떻게 돼?",               # 업그레이드 stands between the noun and 어떻게
    "vSAN 중복제거는 어떻게 돼?",                  # how a feature works: no state noun
    "esx11 연결이 어떻게 된 거야?",               # 된: what happened, deliberately not a state phrase
)


class StateAsksAreLive(unittest.TestCase):
    def test_each_state_question_is_no_longer_a_document_question(self):
        for q in STATE_ASKS:
            with self.subTest(q):
                self.assertFalse(wants_kb(q), q)

    def test_the_ones_that_were_live_already_stay_live(self):
        for q in ALREADY_LIVE:
            with self.subTest(q):
                self.assertFalse(wants_kb(q), q)

    def test_the_vcenter_version_and_the_fault_domain_questions_reach_their_routes(self):
        # wants_kb alone is not the fix for the last one: its route excluded 어떻게 and the answer was no_match.
        for q, key in (("vCenter 버전이 어떻게 돼?", "host_builds"), ("ESXi 버전 어떻게 돼?", "host_builds"),
                       ("vCenter 버전이 어떻게 되나요?", "host_builds"),
                       ("폴트 도메인 구성 어떻게 돼 있어?", "vsan_fault_domains")):
            with self.subTest(q):
                found = match_fleet_query(q)
                self.assertIsNotNone(found, q)
                self.assertEqual(found.key, key)


class HowToAndConsequenceStay(unittest.TestCase):
    def test_how_to_and_consequence_sentences_keep_their_document(self):
        for q in STAY_DOCUMENT:
            with self.subTest(q):
                self.assertTrue(wants_kb(q), q)

    def test_a_how_to_still_leaves_the_routes_that_exclude_it(self):
        # The routes' exclude lists keep 어떻게: only the state phrase is read without it.
        for q in ("ESXi 버전 업그레이드는 어떻게 해?", "폴트 도메인 구성은 어떻게 하면 돼?", "호스트 인증서 갱신 어떻게 해?"):
            with self.subTest(q):
                found = match_fleet_query(q)
                self.assertFalse(found is not None and found.key in ("host_builds", "vsan_fault_domains", "host_certs"), q)

    def test_the_helper_removes_only_the_phrase_and_only_after_a_state_noun(self):
        self.assertEqual(without_state_ask("vCenter 버전이 어떻게 돼?"), "vCenter 버전 ?")
        self.assertEqual(without_state_ask("구성 어떻게 돼 있어?"), "구성  있어?")
        for untouched in ("설정하면 어떻게 돼?", "구성 방법이 어떻게 돼?", "어떻게 하면 돼?", "esx11 연결이 어떻게 된 거야?",
                          "9.1 로 업그레이드하는 순서가 어떻게 돼?", ""):
            with self.subTest(untouched):
                self.assertEqual(without_state_ask(untouched), untouched)


class LeftOpen(unittest.TestCase):
    """A state noun that is not in the list keeps today's answer. Widening the list is a decision about each noun."""

    def test_nouns_outside_the_list_are_still_read_as_how_to(self):
        for q in ("디스크 용량이 어떻게 돼?", "네트워크 토폴로지가 어떻게 돼?"):
            with self.subTest(q):
                self.assertTrue(wants_kb(q), q)


if __name__ == "__main__":
    unittest.main()
