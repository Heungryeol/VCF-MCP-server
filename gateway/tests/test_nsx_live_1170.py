"""#1170: the vCenter server hands a Tier-0 uplink / Edge drop question to nsx_query by its own copy of the rule
(vcenter_mcp/roadmap.py), and nsx_query answers it by another (nsx_mcp/uplinks.py). The two servers cannot import each other,
so the copies are held together here: a sentence handed over that NSX does not take is answered with a list, or by nobody.
"""
from __future__ import annotations

import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first

from nsx_mcp import uplinks                                          # noqa: E402
from vcenter_mcp import roadmap                                      # noqa: E402

ASKS = ("", " 상태", " 상태 보여줘", " 현황 알려줘", " 정보", " 목록", " 있어?", " 확인해줘", " 어때?", " status", "의 상태", " 원인", " 해결 방법",
        " 최근 1시간", " 그리고 BGP 상태", " 말고 T1", " 거 있나요?", "이 정상이야?", " 정상 상태", " ip", " 목록 보여주세요", " 조회해줘요",
        " check", " show the status", " 있는지 점검해줘", "가 있어요?", "을 현재 보여줘", "은 어때요?", "에서 상태", " state")


class TestTheTwoCopiesOfTheRule(unittest.TestCase):
    def both(self, sentences, handed, taken, least):
        sent = 0
        for q in sentences:
            here, there = bool(handed.search(q.lower())), taken(q) is not None
            sent += here
            self.assertFalse(here and not there, f"handed to nsx_query, which does not take it: {q!r}")
        self.assertGreater(sent, least)

    def test_every_uplink_sentence_handed_over_is_taken(self):
        heads = [a + b + c for a, b, c in itertools.product(
            ("", "NSX ", "지금 "), ("T0", "Tier-0", "tier 0", "티어 0", "t0-mgmt", "T1", "esx10", "T0 vmnic"),
            (" 업링크", " 게이트웨이 업링크", "의 업링크 인터페이스", " uplink", " 업링크 다운된 거", " uplink interface", " 업 링크"))]
        self.both((h + a for h in heads for a in ASKS), roadmap.NSX_UPLINKS, uplinks.tier0_uplinks_asked, 300)

    def test_every_drop_sentence_handed_over_is_taken(self):
        heads = [a + b + c for a, b, c in itertools.product(
            ("", "NSX ", "지금 "), ("엣지", "에지 노드", "엣지 노드별", "edge", "edge node", "엣지 노드에서", "호스트", "엣지 방화벽"),
            (" 패킷 드롭", " 드롭 카운터", " 패킷 손실", " packet drops", " 드랍 통계", " 패킷 유실 발생하고", " 드롭 수"))]
        self.both((h + a for h in heads for a in ASKS), roadmap.NSX_EDGE_DROPS, uplinks.edge_drops_asked, 300)


if __name__ == "__main__":
    unittest.main()
