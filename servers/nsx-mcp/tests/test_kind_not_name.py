"""A `name` argument that only names a KIND must not become a false "없음".

159 demo rehearsal, 2026-11-03: "Tier-0 게이트웨이 상태 보여줘" came back as

    'Tier-0 게이트웨이' 이름의 Tier-0 게이트웨이(은)는 없습니다.

over an environment that has one (ks-vcf9-external-gw). `name_in_sentence` reads the
sentence correctly and returns "" -- the model had filled the `name` argument with the
kind words, and `_route` trusted it. Rule 1 forbids that answer: a kind is not a name.
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))
from nsx_mcp.shape import is_kind_not_name, name_in_sentence   # noqa: E402


class TestAKindIsNotAName(unittest.TestCase):
    def test_the_kinds_the_model_sent(self):
        for given in ("Tier-0 게이트웨이", "Tier-0 게이트웨이 상태", "Tier-1 게이트웨이",
                      "엣지 노드", "엣지 클러스터", "IP 풀", "전송 존", "세그먼트 목록",
                      "전체 세그먼트", "T0", "T1", "Tier-0"):
            self.assertTrue(is_kind_not_name(given), given)

    def test_the_labs_real_names_stay_names(self):
        for given in ("ks-vcf9-external-gw", "t1-avi-mgmt", "t1-vks-data", "seg-test",
                      "seg-avi-mgmt", "ks-nsx9-edge-01", "ks-nsx9-mgr-01", "EC-01",
                      "VLAN121-Edge-Uplink", "Default Transit Gateway", "vks-tgw"):
            self.assertFalse(is_kind_not_name(given), given)

    def test_a_name_that_merely_contains_a_kind_word_stays_a_name(self):
        """이름 안에 종류 낱말이 든 것과, 종류 낱말만인 것은 다르다."""
        for given in ("tier-0-prod", "EC-01 엣지 클러스터", "edge-01", "seg-overlay-01"):
            self.assertFalse(is_kind_not_name(given), given)

    def test_the_product_a_sentence_is_about_is_not_the_object_it_asks_for(self):
        """제품 이름 접두어(#240): 종류 낱말을 떼고 제품 이름만 남으면 종류를 말한 것이다.
        Demo script E2 "NSX 네트워크 토폴로지 보여줘" came back "없습니다" when the model sent name="NSX 네트워크"
        (admin QA, 2026-11-04) -- the same shape as Tier-0 in rehearsal i."""
        for given in ("NSX 네트워크", "NSX 네트워크 토폴로지", "NSX 세그먼트", "NSX 그룹", "NSX 엣지 노드",
                      "NSX Manager", "VMware NSX 세그먼트", "보안 그룹", "방화벽 규칙", "NSX"):
            self.assertTrue(is_kind_not_name(given), given)

    def test_a_real_name_that_carries_a_product_or_kind_word_stays_a_name(self):
        for given in ("nsx-edge-01", "ks-nsx9-edge-01", "ks-nsx9-mgr-01", "my-network", "security-profile-01",
                      "web-service", "ks-vcf9-external-gw", "Default Transit Gateway"):
            self.assertFalse(is_kind_not_name(given), given)

    def test_the_demo_script_topology_question_draws_the_picture_with_either_argument(self):
        """E2: 모델이 name 을 채워도 안 채워도 같은 그림."""
        import asyncio
        import demo_dryrun
        from nsx_mcp.tools import slim_result
        svc = demo_dryrun.build()
        for name in (None, "NSX 네트워크", "NSX 네트워크 토폴로지"):
            kw = {"request": "NSX 네트워크 토폴로지 보여줘", "limit": 50}
            if name:
                kw["name"] = name
            out = slim_result(asyncio.run(svc.query(**kw)))
            text = str(out.get("reply") or out.get("note") or out)
            self.assertIn("flowchart", text, name)
            self.assertNotIn("No object by that name", text, name)

    def test_an_empty_argument_is_not_a_kind(self):
        """빈 인자는 "이름 없음" 이고, 이 판정이 끼어들 자리가 아니다."""
        self.assertFalse(is_kind_not_name(""))
        self.assertFalse(is_kind_not_name("   "))

    def test_the_sentence_reader_already_agreed(self):
        """문장 쪽은 처음부터 맞게 읽고 있었다 -- 인자만 막으면 된다."""
        self.assertEqual("", name_in_sentence("Tier-0 게이트웨이 상태 보여줘"))
        self.assertEqual("ks-vcf9-external-gw", name_in_sentence("ks-vcf9-external-gw 상태 보여줘"))


if __name__ == "__main__":
    unittest.main()


class TestModeWordsAreNotNames187(unittest.TestCase):
    """#187: hyphenated mode/setting words read as object names gave a false "없음" on security questions
    ("No-SNAT 규칙 있어?" -> "'No-SNAT' 이름의 정책(은)는 없습니다"). A list of words never ends; the shape does."""

    def test_mode_words_in_any_position(self):
        from nsx_mcp.shape import name_in_sentence
        for q in ("distributed-only 모드 세그먼트 있어?", "No-SNAT 규칙 있어?", "Reflexive-NAT 설정된 T0 있어?",
                  "stateful-active-standby 모드 T1 있어?", "route-based VPN 있어?", "edge-only 세그먼트 있어?",
                  "fail-closed 정책 있어?", "L2-VPN 세션 있어?", "inter-SR 라우팅 켜진 T0 있어?", "multi-tier 앱 그룹 있어?",
                  "security-only 모드인 호스트 있어?"):
            with self.subTest(q=q):
                self.assertEqual(name_in_sentence(q), "", q)

    def test_real_names_still_are_names(self):
        from nsx_mcp.shape import name_in_sentence
        for q, n in (("tier-0-prod 상태 보여줘", "tier-0-prod"), ("ks-vcf9-external-gw 상태 보여줘", "ks-vcf9-external-gw"),
                     ("seg-test 세그먼트 보여줘", "seg-test"), ("edge-ha-01 BGP 상태", "edge-ha-01"),
                     ("t1-vks-data 게이트웨이 상태", "t1-vks-data"), ("VLAN121-Edge-Uplink 세그먼트", "VLAN121-Edge-Uplink"),
                     ("seg-avi-mgmt 는 어느 T1 에 붙어있어?", "seg-avi-mgmt"), ("web-01 어느 세그먼트야", "web-01")):
            with self.subTest(q=q):
                self.assertEqual(name_in_sentence(q), n, q)

    def test_a_real_name_stays_a_name_before_a_mode_noun_or_with_a_mode_word_in_it(self):
        # A 리뷰(#367): 이름 뒤의 모드 명사, 마디 하나가 모드 낱말인 이름.
        from nsx_mcp.shape import name_in_sentence
        for q, n in (("t1-vks-data 라우팅 보여줘", "t1-vks-data"), ("ks-vcf9-external-gw 라우팅 상태", "ks-vcf9-external-gw"),
                     ("seg-test 설정 보여줘", "seg-test"), ("t1-vks-data 모드 알려줘", "t1-vks-data"),
                     ("web-tier 세그먼트 보여줘", "web-tier"), ("app-tier 세그먼트 상태", "app-tier"),
                     ("corp-vpn 세션 상태", "corp-vpn"), ("edge-ha 상태", "edge-ha")):
            with self.subTest(q=q):
                self.assertEqual(name_in_sentence(q), n, q)
