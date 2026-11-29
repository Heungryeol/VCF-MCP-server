"""The gateway's topology hand-over and Operations' own decision must agree.

handover.asks_for_topology is a copy of ops topology.asks_relations / ToolService._asks_vcf_overview
(root CLAUDE.md rule 1: gateway src does not import product code). When the copies drift, a sentence
moved from vCenter/NSX/logs_correlate to ops_query lands on an Ops answer that is not a chart --
"VCF Operations 구성도 그려줘" became invalid_arguments, "ks-vsan-ds01 지연 관계" a refusal
(refactor review 2026-10-20). This test runs the real Ops code against the same sentences; tests may
import product code.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first (#659 G-33, R677-2)
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
for p in (os.path.join(ROOT, "gateway", "src"), os.path.join(ROOT, "servers", "vcf-ops-mcp", "src")):
    if p not in sys.path:
        sys.path.insert(0, p)

from brcm_mcp.handover import pre_route                      # noqa: E402
from product_mcp import topology                              # noqa: E402
from product_mcp.config import Config                         # noqa: E402
from product_mcp.spec_index import ApiIndex                   # noqa: E402
from product_mcp.tools import ToolService                     # noqa: E402

MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_correlate"}

# (source tool, sentence, name argument)
SENTENCES = [
    ("vcenter_query", "ks-mgmt-cl01 관계 보여줘", ""),
    ("vcenter_query", "edge-ha-01 관계 보여줘", ""),
    ("vcenter_query", "ks-vsan-ds01 관계 보여줘", ""),
    ("vcenter_query", "supervisor-01 관계", ""),
    ("vcenter_query", "10.0.0.15 관계 보여줘", ""),
    ("vcenter_query", "관계 보여줘", "esx08.rainbow.lab"),
    ("vcenter_query", "bvx-testvm01 topology", ""),
    ("vcenter_query", "seg-web01 부모와 자식 객체", ""),
    ("vcenter_query", "ks-mgmt-cl01 구성도 그려줘", ""),
    ("logs_correlate", "esx08.rainbow.lab 의 부모와 자식 객체", ""),
    ("vcenter_query", "VCF 인프라 상태 요약", ""),
    ("vcenter_query", "VCF 인프라 상태 개요", ""),
    ("vcenter_query", "VCF 플릿 구성도 그려줘", ""),
    # Not moved (or, if moved, Ops would not draw them):
    ("vcenter_query", "VCF Operations 구성도 그려줘", ""),
    ("vcenter_query", "ks-vcf-ops01 구성도", ""),
    ("vcenter_query", "VCF 클러스터 구성도", ""),
    ("vcenter_query", "ks-vsan-ds01 지연 관계", ""),
    ("vcenter_query", "CPU 사용률 top5 VM 의 부모 호스트", ""),
    ("vcenter_query", "esx08 재시작 관계", ""),
    ("nsx_query", "T0-gw01 BGP 이웃 관계", ""),
    ("vcenter_query", "VCF 인프라 건강 상태 요약", ""),
    ("vcenter_query", "오늘 인프라 상태 요약", ""),
    ("logs_correlate", "esx08.rainbow.lab 주변 객체 로그 비교", ""),
]


def ops():
    config = Config(api_host="product", api_user="u", api_password="p", max_response_chars=1500)
    return ToolService(config, ApiIndex(), None)


def ops_draws(svc, sentence: str, name: str) -> bool:
    if svc._asks_vcf_overview(sentence):
        return True
    return topology.asks_relations(sentence, name) and bool(name or topology.name_in(sentence))


class TestTheCopiesAgree(unittest.TestCase):
    def test_every_sentence_moved_to_ops_is_one_ops_draws(self):
        svc = ops()
        for source, sentence, name in SENTENCES:
            with self.subTest(sentence=sentence):
                moved = ("ops_query", "topology") in pre_route(
                    source, sentence, {"name": name} if name else {}, None, MOUNTED)
                if moved:
                    self.assertTrue(ops_draws(svc, sentence, name),
                                    f"gateway moves {sentence!r} to ops_query, which does not draw it")

    def test_the_relationship_and_fleet_sentences_do_move(self):
        must = {s for _, s, _ in SENTENCES[:13]}
        for source, sentence, name in SENTENCES:
            if sentence in must:
                with self.subTest(sentence=sentence):
                    self.assertIn(("ops_query", "topology"),
                                  pre_route(source, sentence, {"name": name} if name else {}, None, MOUNTED))


if __name__ == "__main__":
    unittest.main()
