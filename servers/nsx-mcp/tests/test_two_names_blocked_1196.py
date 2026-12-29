"""#1196 (159, 2026-12-24): "brcm-mcp01 과 ks-ops 사이 막혔어?" was answered by Operations for Networks with "통신 기록이 없습니다" --
the talk words held "막혀"·"막히" and not "막혔"·"막힌"·"차단됐", so NSX did not take the sentence and no tool handed it over.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_two_names_blocked_1196
"""
from __future__ import annotations

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from nsx_mcp.routes import match_route                    # noqa: E402
import test_dfw_between as T                              # noqa: E402

BLOCKED = ("web-01 과 db-01 사이 막혔어?", "web-01 과 db-01 막혔어?", "web-01과 db-01 사이 막혔어?", "web-01 db-01 막혔어?", "web-01 과 db-01 사이 막혀 있어?",
           "web-01 과 db-01 사이 막힌 거야?", "web-01 이랑 db-01 사이가 막혔나요?", "web-01 과 db-01 막혔는지 확인해줘", "web-01 에서 db-01 로 가는 게 막혔어?",
           "web-01 과 db-01 사이 차단됐어?", "web-01 과 db-01 차단된 거야?", "web-01 과 db-01 사이 차단돼 있어?", "web-01 과 db-01 방화벽에 걸려?",
           "web-01 과 db-01 사이 방화벽에 걸려 있어?", "web-01 과 db-01 방화벽에 안 걸려?", "web-01 과 db-01 사이 안 막혔지?", "web-01 VM 과 db-01 VM 사이 막혔어?",
           "web-01 → db-01 막혔어?", "지금 web-01 과 db-01 서로 막힌 상태야?")
NOT_ASKED = (
    # a time, a record, something left out, the most: the traffic record's
    "어제 web-01 과 db-01 사이 막혔어?", "web-01 과 db-01 사이 지난 7일 막혔어?", "web-01 과 db-01 사이 막힌 기록", "web-01 과 db-01 빼고 막혔어?",
    "web-01 과 db-01 사이 가장 많이 막힌 포트", "NI 에서 web-01 과 db-01 사이 막혔어?",
    # a why, a how-to, an order, a port
    "web-01 과 db-01 사이 왜 막혔어?", "web-01 과 db-01 사이 막혔을 때 방법", "web-01 과 db-01 사이 막아줘", "web-01 과 db-01 사이 차단해줘",
    "web-01 과 db-01 사이 443 포트 막혔어?", "web-01 과 db-01 트래픽 차단",
    # one name, three, hosts, a segment, addresses, a FQDN, a disk
    "web-01 막혔어?", "web-01 과 db-01 과 app-01 사이 막혔어?", "esx08 과 esx09 사이 막혔어?", "seg-web01 과 seg-db01 사이 막혔어?",
    "10.0.0.1 과 10.0.0.2 사이 막혔어?", "web.corp.lab 과 db.corp.lab 사이 막혔어?", "db-01 디스크 막혔어?")


def key(sentence):
    route = match_route(sentence)
    return route.key if route else None


class TestTwoNamesAndWhetherTheyAreBlocked(unittest.TestCase):
    def test_the_rules_between_the_two_answer(self):
        for s in BLOCKED:
            with self.subTest(s=s):
                self.assertEqual(key(s), "dfw_between")

    def test_any_other_word_keeps_its_way(self):
        for s in NOT_ASKED:
            with self.subTest(s=s):
                self.assertNotEqual(key(s), "dfw_between")

    def test_the_answer_reads_the_two(self):
        for s in ("web-01 과 db-01 사이 막혔어?", "web-01 과 db-01 방화벽에 걸려?"):
            out = T.ask(T.service(T.demo_dryrun.FakeNsx()), s)
            self.assertEqual(out["used"]["query"], "dfw_between", out)
            self.assertIn("'web-01' 와 'db-01' 에 걸리는 분산 방화벽 규칙", out["headline"], s)

    def test_a_long_word_is_read_at_once(self):
        for word in ("확인해줘", "가상머신", "막혔어", "에서는"):
            began = time.perf_counter()
            key("web-01 과 db-01 막혔어 " + word * 800 + "x")
            self.assertLess(time.perf_counter() - began, 1.0, word)


if __name__ == "__main__":
    unittest.main()
