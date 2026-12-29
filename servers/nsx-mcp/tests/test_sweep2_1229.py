"""The 158 sweep of 12-29, second round (#1195): what each of these said before is in docs/changes/2026-12-29-dev-b-s2-nsx-avi.md.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_sweep2_1229
"""
import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun as D                                   # noqa: E402
from nsx_mcp import asked_short as A                      # noqa: E402
from nsx_mcp.tools import slim_result, wire_len           # noqa: E402
from test_sweep_1229 import ask, column, refusing         # noqa: E402


def talk(*turns, cap=9000, **last):
    svc = D.build(cap)
    for i, q in enumerate(turns):
        out = slim_result(asyncio.run(svc.query(request=q, limit=50, **(last if i == len(turns) - 1 else {}))))
    return out


class TestThePast(unittest.TestCase):
    def test_a_table_of_now_says_so(self):
        plain = ask("BGP 피어 상태")
        for q in ("어제 BGP 다운됐었어?", "BGP 끊긴 적 있어?", "지난주에 BGP 끊겼었어?"):
            out = ask(q)
            self.assertTrue(out["headline"].startswith("지금 상태만 읽습니다"), q)
            self.assertIn("BGP 피어 3개 중 2개 ESTABLISHED", out["headline"], q)
            self.assertIn("since 5d 0h", out["headline"], q)
            self.assertEqual(out["data"], plain["data"], q)
        self.assertLessEqual(wire_len(ask("어제 BGP 다운됐었어?", cap=1500)), 1500)

    def test_a_question_of_now_is_as_it_was(self):
        self.assertEqual(ask("BGP 피어 상태")["headline"], "BGP 피어 3개 중 2개 ESTABLISHED")
        for q in ("BGP 다운됐어?", "BGP 상태", "BGP 이웃 다 붙어 있어?", "BGP 끊긴 거 있어?"):
            self.assertFalse(A.of_the_past(q), q)

    def test_no_age_given_is_not_made_up(self):
        self.assertNotIn("since", A.past_bgp("BGP 피어 1개 중 0개 ESTABLISHED", "", ["-", ""]))
        self.assertNotIn("drops", A.past_bgp("BGP 피어 1개 중 0개 ESTABLISHED", "", [0]))


class TestSaidAnotherWay(unittest.TestCase):
    def test_the_answer_there_is(self):
        for q, same in (("엣지 다운된 거 있어?", "다운된 엣지 노드 있어?"), ("엣지 노드 중에 죽은 거 있나요?", "다운된 엣지 노드 있어?"), ("NSX", "NSX 상태"), ("nsx?", "NSX 상태")):
            self.assertEqual(ask(q)["headline"], ask(same)["headline"], q)
        for q in ("TEP 연결 문제 있어?", "TEP 통신 끊긴 데 있어?"):
            self.assertEqual(ask(q)["headline"], "TEP 사이의 연결은 터널 상태로 답합니다. " + ask("BFD 터널 상태 보여줘")["headline"], q)

    def test_a_tunnel_question_that_had_its_answer_keeps_it(self):
        self.assertTrue(ask("TEP 터널 상태")["headline"].startswith("트랜스포트 노드 6대의 터널 상태"))

    def test_other_sentences_are_left(self):
        for q in ("엣지 다운된 원인", "엣지 다운됐을 때 조치 방법", "엣지 다운된 적 있어?", "엣지 다운 안 된 거 있어?", "TEP 연결 문제 해결 방법", "TEP IP 목록", "TEP 연결 안 되는 이유", "esx10 TEP 연결 문제 있어?",
                  "NSX 버전", "NSX Manager", "NSX 도움말", "NSX 세그먼트"):
            self.assertIsNone(A.known_as(q), q)


class TestAnAlarmByItsNumber(unittest.TestCase):
    def test_that_row_of_the_table_on_screen(self):
        for q, event in (("1번 원인이 뭐야?", "Manager CPU Usage Very High"), ("2번 원인", "Certificate Expiration Approaching"), ("두 번째 알람 원인 알려줘", "Certificate Expiration Approaching")):
            out = talk("NSX 알람 있어?", q)
            self.assertIn("번 알람입니다. 알람 1건의 상세 — " + event, out["headline"], q)
        self.assertIn("2번 알람입니다", talk("NSX 알람 있어?", "1번 원인이 뭐야?", "2번 원인")["headline"])
        self.assertIn("1번 알람입니다", talk("NSX 알람 있어?", "원인이 뭐야?", name="1번")["headline"])

    def test_not_of_a_table_that_is_not_there(self):
        for turns in (("1번 원인이 뭐야?",), ("NSX 알람 있어?", "9번 원인"), ("NSX 알람 있어?", "Tier-0 게이트웨이 목록", "1번 원인이 뭐야?")):
            self.assertNotIn("번 알람입니다", str(talk(*turns)), turns)
        for q in ("1번 펼쳐줘", "1번 토폴로지", "1번 알람 삭제", "10월 1번 원인 분석", "원인이 뭐야?"):
            self.assertEqual(A.nth_alarm(q), 0, q)


class TestThere(unittest.TestCase):
    def test_every_segment_is_said_to_be_that(self):
        for q in ("거기 연결된 세그먼트", "거기 세그먼트 뭐 있어?", "그 게이트웨이에 연결된 세그먼트 목록"):
            out = talk("Tier-0 게이트웨이 목록", q)
            self.assertIn("조건으로 적용하지 않았습니다 — 어느 게이트웨이인지", out["headline"], q)
            self.assertEqual(len(column(out)), 19, q)
        for q in ("세그먼트 목록", "t1-prod 에 연결된 세그먼트", "연결된 세그먼트", "거기 빼고 세그먼트 목록"):
            self.assertEqual(A.there_note(q), "", q)


class TestARuleByItsName(unittest.TestCase):
    def test_the_rule_and_its_policy(self):
        out = ask("deny-db-in 규칙 보여줘")
        self.assertIn("app-3tier 정책의 규칙 이름입니다 — 1개", out["headline"])
        self.assertEqual((column(out), column(out, "policy")), (["deny-db-in"], ["app-3tier"]))
        self.assertEqual(ask("규칙 보여줘", name="deny-db-in")["data"], out["data"])

    def test_a_policy_comes_first_and_none_is_none(self):
        self.assertIn("app-3tier 정책의 규칙 4개", ask("app-3tier 규칙 보여줘")["headline"])
        for q in ("no-such 규칙 보여줘", "web-01 에 적용되는 방화벽 규칙"):
            self.assertNotIn("규칙도 없습니다", ask(q)["headline"], q)
            self.assertIn("이름의 분산 방화벽 정책은 없습니다", ask(q)["headline"], q)

    def test_a_policy_that_was_not_read_is_said(self):
        with refusing("/security-policies/p-app/rules"):
            out = ask("deny-db-in 규칙 보여줘")
            self.assertIn("규칙을 읽지 못한 정책이 있습니다(app-3tier", out["headline"])
            self.assertNotIn("규칙도 없습니다", out["headline"])


if __name__ == "__main__":
    unittest.main()
