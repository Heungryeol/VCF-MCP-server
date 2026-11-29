"""The NSX topology chart (BACKLOG #103): which sentences draw, what the
picture holds, how it folds under the cap, and what stays a table.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_topology
The charts can be checked against mermaid 11 itself with
scripts/mermaid-check.mjs (node, optional; not run here).
"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp.routes import match_route                    # noqa: E402
from nsx_mcp.shape import wire_len                        # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402
from nsx_mcp.topology import safe, counts_line            # noqa: E402

DRAW = ["NSX 네트워크 토폴로지 그려줘", "NSX 토폴로지 보여줘", "T0-gw01 토폴로지", "ks-t0-gw01 구성도",
        "T1-gw01 와 T0 관계", "seg-web01 토폴로지", "게이트웨이와 세그먼트 구성도 그려줘"]
KEEP = {"T0-gw01 BGP 이웃 관계": "tier0s", "edge-01 HA 관계 상태": None,
        "seg-web 세그먼트는 어느 게이트웨이에 붙어 있어?": "segments",
        "NSX 토폴로지 구성 방법": None, "두 VM 사이에 적용되는 방화벽 규칙": "security_rules",
        "T0, T1 게이트웨이 정보와 세그먼트 보여줘": "gateways_segments"}
CHART = re.compile(r"```mermaid\n(?:---\ntitle: .*?\n---\n)?(flowchart TB\n.*?)\n```", re.S)


def ask(svc, question, **kw):
    return slim_result(asyncio.run(svc.query(request=question, limit=kw.pop("limit", 15), **kw)))


def many_segments(n, gateway="t1-dev", names=None):
    names = names or [f"bulk-{i:02d}" for i in range(n)]
    return [{"id": f"seg-x{i}", "display_name": name,
             "connectivity_path": f"/infra/tier-1s/{gateway}",
             "transport_zone_path": "/infra/sites/default/enforcement-points/default/transport-zones/tz-overlay",
             "subnets": [{"gateway_address": f"10.{100 + i}.0.1/24", "network": f"10.{100 + i}.0.0/24"}],
             "admin_state": "UP", "path": f"/infra/segments/seg-x{i}"}
            for i, name in enumerate(names)]


class TestWhichSentencesDraw(unittest.TestCase):

    def test_drawing_sentences_take_the_topology_route(self):
        for q in DRAW:
            self.assertEqual(match_route(q).key, "topology", q)

    def test_the_other_sentences_keep_their_route(self):
        for q, key in KEEP.items():
            route = match_route(q)
            self.assertEqual(route.key if route else None, key, q)


class TestTheChart(unittest.TestCase):

    def setUp(self):
        self._segments = list(demo_dryrun.SEGMENTS)
        self.svc = demo_dryrun.build(cap=2800)

    def tearDown(self):
        demo_dryrun.SEGMENTS[:] = self._segments

    def test_the_whole_topology_is_a_fenced_chart_with_a_counts_line(self):
        out = ask(self.svc, "NSX 네트워크 토폴로지 그려줘")
        self.assertEqual(out["used"]["query"], "topology", out)
        chart = CHART.search(out["reply"])
        self.assertIsNotNone(chart, out["reply"])
        self.assertIn("n1{{① Tier-0: t0-mgmt}}", chart.group(1))
        self.assertIn("Tier-1: t1-prod)", chart.group(1))
        self.assertIn("n1==>n", chart.group(1))
        self.assertIn("class n1 t0", chart.group(1))
        self.assertIn("classDef vlan", chart.group(1))
        self.assertIn("그림의 번호로 이어 물을 수 있습니다", out["reply"])
        self.assertIn("Tier-0 1, Tier-1 3, 세그먼트 19(VLAN 1)", out["reply"])
        # dev-A 2026-11-04: the counts are the title, the numbering hint is in the 읽는 법 line right under the chart.
        self.assertIn('---\ntitle: "『 NSX 토폴로지 -- Tier-0 1, Tier-1 3, 세그먼트 19(VLAN 1) 』"\nconfig:\n', out["reply"])
        # 159 11-09: bigger text, tighter gaps and boxes wrapping at 130px keep the picture near 1,100px (6px text at 1,944px before).
        self.assertRegex(out["reply"], r"(?s)fontSize: 20px.*rankSpacing: 20.*wrappingWidth: 130\n---\nflowchart TB\n")
        self.assertRegex(out["reply"], r"\n```\n※ 읽는 법: 위에서 아래로 Tier-0, Tier-1, 세그먼트 순이고 칸마다 번호가 있습니다\. 그림의 번호로")
        self.assertNotIn("\n\nTier-0 1, Tier-1 3", out["reply"])                  # no separate counts line any more
        self.assertEqual(out["data"], [])
        self.assertLessEqual(wire_len(out), 2800)

    def test_a_small_cap_keeps_the_chart_with_a_short_title_and_reading_line(self):
        svc = demo_dryrun.build(cap=900)             # the 4K profile's 1,000 holds the whole title; 900 is where it is shortened
        out = ask(svc, "NSX 네트워크 토폴로지 그려줘")
        self.assertIn("```mermaid", out["reply"])
        self.assertIn('title: "『 NSX 토폴로지 』"', out["reply"])
        self.assertNotIn("wrappingWidth", out["reply"])                               # the brief round drops the text-size config too
        self.assertIn("\n```\n※ 읽는 법: 위에서 아래로 Tier-0, Tier-1, 세그먼트 순입니다.", out["reply"])
        self.assertLessEqual(wire_len(out), 900)

    def test_a_named_gateway_is_outlined_and_only_its_subtree_is_drawn(self):
        out = ask(self.svc, "t1-prod 토폴로지")
        chart = CHART.search(out["reply"]).group(1)
        self.assertIn("Tier-0: t0-mgmt", chart)          # the parent, so the place is shown
        self.assertIn("Tier-1: t1-prod", chart)
        self.assertNotIn("t1-dev", chart)
        self.assertRegex(chart, r"style n2 stroke:#2563eb,stroke-width:4px")
        self.assertIn("Tier-0 1, Tier-1 1, 세그먼트 9", out["reply"])

    def test_a_named_segment_shows_its_gateway_chain(self):
        out = ask(self.svc, "seg-web 토폴로지")
        chart = CHART.search(out["reply"]).group(1)
        self.assertEqual(chart.count("세그먼트:"), 1)
        self.assertIn("n1==>n2", chart)
        self.assertIn("n2-->n3", chart)
        self.assertIn("style n3 stroke", chart)

    def test_vsphere_pictures_go_to_vcenter_query(self):
        # QA #14 H2: the drawing words alone drew the T0/T1 picture for these.
        for q in ("vSphere 구성도 그려줘", "vCenter 구성도", "클러스터 구성도 그려줘", "호스트 구성도",
                  "vcenter 토폴로지 그려줘", "esx08 구성도"):
            out = ask(self.svc, q)
            self.assertEqual(out.get("other_tool"), "vcenter_query", (q, out))
            self.assertNotIn("reply", out)
        # A name no gateway or segment has, asked as a picture: the same
        # redirect (M1) -- unless it reads as an NSX name.
        out = ask(self.svc, "ks-mgmt-cl01 토폴로지")
        self.assertEqual(out.get("other_tool"), "vcenter_query", out)
        self.assertIn("게이트웨이·세그먼트(은)는 없습니다", out["fallback_reply"])
        out = ask(self.svc, "t1-nope 토폴로지")
        self.assertNotIn("other_tool", out)
        # L2: "topology" contains "log"; the exclude is a whole word now.
        out = ask(self.svc, "NSX topology 알려줘")
        self.assertEqual(out["used"]["query"], "topology", out)

    def test_an_unknown_name_is_not_found_not_a_picture(self):
        out = ask(self.svc, "T1-gw01 와 T0 관계")
        self.assertNotIn("reply", out)
        self.assertIn("없습니다", out["headline"])

    def test_many_segments_fold_and_the_answer_says_so(self):
        demo_dryrun.SEGMENTS.extend(many_segments(30))
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "t1-dev 토폴로지")
        chart = CHART.search(out["reply"]).group(1)
        self.assertRegex(chart, r"\[\[. 세그먼트 ×\d+\]\]")
        self.assertIn("-.->", chart)
        self.assertIn("접었습니다", out["reply"])
        self.assertLessEqual(wire_len(out), 2800)

    def test_the_chart_fits_each_profile_cap(self):
        demo_dryrun.SEGMENTS.extend(many_segments(30))
        for cap in (1000, 1500, 2800):
            svc = demo_dryrun.build(cap=cap)
            out = ask(svc, "NSX 네트워크 토폴로지 그려줘")
            self.assertIn("```mermaid", out.get("reply", ""), cap)
            self.assertLessEqual(wire_len(out), cap, cap)

    def test_the_table_follows_the_chart_when_there_is_room(self):
        out = ask(self.svc, "seg-web 토폴로지")
        self.assertIn("| kind | name | connected_to |", out["reply"])
        self.assertLess(out["reply"].index("```"), out["reply"].index("| kind |"))

    def test_labels_carry_no_mermaid_syntax(self):
        demo_dryrun.SEGMENTS.extend(many_segments(
            7, names=["app@prod", "web (east)", "/vpc/seg-1", 'db "main"', "seg<5>", "a|b", "{x};y#1"]))
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "t1-dev 토폴로지")
        chart = CHART.search(out["reply"]).group(1)
        for line in chart.split("\n")[1:]:
            node = re.match(r"^n\d+(?:\{\{|\[\[|\(|\[)(.*?)(?:\}\}|\]\]|\)|\])$", line)
            if node is None:
                continue
            label = node.group(1)
            self.assertNotRegex(label, r"[()\"'<>\[\]{}|@`#;\\]", line)
            self.assertFalse(label.lstrip("①-⑳ ").startswith("/"), line)

    def test_the_hint_names_numbers_that_are_on_the_chart(self):
        out = ask(self.svc, "seg-app 토폴로지")                   # t0 ① -> t1 ② -> seg ③, nothing folded
        self.assertIn('이어 물을 수 있습니다: "2번 토폴로지", "3번 정보", "3번 세그먼트는 어느 게이트웨이에 붙어 있어?"', out["reply"])
        self.assertNotIn("펼쳐줘", out["reply"])
        out = ask(self.svc, "NSX 네트워크 토폴로지 그려줘")
        self.assertIn('접힌 칸은 "8번 펼쳐줘"', out["reply"])

    def test_text_mode_draws_the_same_tree_in_a_plain_code_block(self):
        # The PAIS Playground shows a ```mermaid block as source (2026-10-20).
        svc = demo_dryrun.build(cap=2800)
        svc.config.topology_chart = "text"
        out = ask(svc, "t1-prod 토폴로지")
        # Plain "1." numbers in the tree: circled digits are unreadable in a code font.
        self.assertIn("```text\n『 NSX 토폴로지 -- Tier-0 1, Tier-1 1, 세그먼트 9", out["reply"])
        self.assertIn(" 』\n\n1. Tier-0: t0-mgmt\n└─ 2. Tier-1: t1-prod  ◀ 대상\n   ├─ 3. 세그먼트: seg-backup", out["reply"])
        self.assertIn("\n   └─ 8. 세그먼트 ×4\n```", out["reply"])
        self.assertNotIn("mermaid", out["reply"])
        out = ask(svc, "NSX 네트워크 토폴로지 그려줘")
        self.assertIn("게이트웨이 없음\n└─", out["reply"])          # the VLAN segment without a gateway
        self.assertLessEqual(wire_len(out), 2800)
        out = ask(svc, "10번 토폴로지")                               # numbers work in text mode too
        self.assertEqual(out.get("resolved_name"), "t1-prod", out)

    def test_charts_off_answers_with_the_table(self):
        svc = demo_dryrun.build(cap=2800)
        svc.config.topology_chart = "off"
        out = ask(svc, "NSX 네트워크 토폴로지 그려줘")
        self.assertNotIn("reply", out)
        self.assertIn("table", out["data"])
        self.assertIn("게이트웨이 4개", out["headline"])


class TestPointingAtANumber(unittest.TestCase):
    """"2번 토폴로지" after a chart names what ② is (the user's pick)."""

    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)
        self.chart = ask(self.svc, "NSX 네트워크 토폴로지 그려줘")

    def test_a_gateway_number_draws_that_gateway(self):
        # Numbers run down the tree: ① t0-mgmt, ② t1-dev, ③..⑦ its segments,
        # ⑧ "세그먼트 ×4", ⑨ t1-lab, ⑩ t1-prod, ⑪..⑮, ⑯ fold, ⑰ seg-vlan100.
        out = ask(self.svc, "10번 토폴로지")
        self.assertEqual(out.get("resolved_name"), "t1-prod", out)
        self.assertIn("t1-prod", out["headline"])

    def test_a_bare_number_is_that_objects_own_question(self):
        out = ask(self.svc, "2번")
        self.assertEqual(out.get("resolved_name"), "t1-dev", out)
        self.assertEqual(out["used"]["query"], "topology")
        # "2번" drew t1-dev's own chart, so the numbers are that chart's:
        # ① t0-mgmt, ② t1-dev, ③ seg-app …
        out = ask(self.svc, "③ 정보")
        self.assertEqual(out["used"]["query"], "segments", out)
        self.assertEqual(out.get("resolved_name"), "seg-app", out)

    def test_the_number_is_replaced_inside_a_longer_sentence(self):
        out = ask(self.svc, "3번 세그먼트는 어느 게이트웨이에 붙어 있어?")
        self.assertEqual(out["used"]["query"], "segments", out)
        self.assertEqual(out.get("resolved_name"), "seg-app", out)

    def test_a_number_off_the_chart_is_left_alone(self):
        # Gemma turned "9번 펼쳐줘" into "나머지 보여줘" (157, 2026-10-20): a
        # chart has no page to continue, so the answer names the boxes.
        out = ask(self.svc, "나머지 보여줘")
        self.assertIn("접힌 칸은 8·16번", out["headline"])
        ask(self.svc, "t1-prod 토폴로지")                   # one box: it just unfolds
        out = ask(self.svc, "나머지 보여줘")
        self.assertTrue(out["headline"].endswith("(구성도에 그린 5개 제외)"), out["headline"])
        self.assertNotIn("seg-backup", out["data"]["table"])
        self.chart = ask(self.svc, "NSX 네트워크 토폴로지 그려줘")
        out = ask(self.svc, "99번 토폴로지")
        self.assertIsNone(out.get("resolved_name"))

    def test_a_folded_group_unfolds_into_that_gateways_segments(self):
        # ⑧ is "세그먼트 ×4" under t1-dev on the whole chart.
        out = ask(self.svc, "8번 펼쳐줘")
        self.assertEqual(out["used"]["query"], "segments", out)
        self.assertIn("t1-dev", out["data"]["table"])
        self.assertNotIn("t1-prod", out["data"]["table"])
        # "×4" unfolds to those 4: the five drawn above it (③..⑦) are left out.
        self.assertTrue(out["headline"].endswith("4개가 해당합니다. (구성도에 그린 5개 제외)"), out["headline"])
        self.assertNotIn("seg-app", out["data"]["table"])
        # "펼쳐줘" on a gateway (②) lists its segments; on a segment (③) it
        # is that segment's row, never "<segment> 펼쳐줘" (a no_match).
        out = ask(self.svc, "2번 펼쳐줘")
        self.assertEqual(out["used"]["query"], "segments", out)
        self.assertIn("seg-app", out["data"]["table"])          # every segment of t1-dev
        out = ask(self.svc, "3번 펼쳐줘")
        self.assertEqual(out.get("resolved_name"), "seg-app", out)
        ask(self.svc, "t1-prod 토폴로지")            # one fold on this chart -> no number needed
        out = ask(self.svc, "접힌 세그먼트 보여줘")
        self.assertEqual(out["used"]["query"], "segments", out)
        self.assertIn("t1-prod", out["data"]["table"])

    def test_numbers_mean_nothing_without_a_chart(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "2번 토폴로지")
        self.assertIsNone(out.get("resolved_name"))


class TestHelpers(unittest.TestCase):

    def test_safe_strips_syntax_and_a_leading_slash(self):
        self.assertEqual(safe('/vpc/seg "1" (east) @x'), "vpc/seg 1 east x")
        self.assertEqual(safe(""), "-")

    def test_counts_line(self):
        rows = [{"kind": "Tier-0"}, {"kind": "Tier-1"}, {"kind": "Tier-1"},
                {"kind": "세그먼트", "detail": "overlay"}, {"kind": "세그먼트", "detail": "vlan VLAN 10"}]
        self.assertEqual(counts_line(rows), "Tier-0 1, Tier-1 2, 세그먼트 2(VLAN 1)")


if __name__ == "__main__":
    unittest.main()


class TestNsxWordsStayHere(unittest.TestCase):
    """QA 2 on #14: "NSX Edge 클러스터 구성도" glued "클러스터구성도" and went to
    vcenter_query; an NSX word keeps the question here (or an honest
    no_match), and "전송 노드 토폴로지" is the transport-node table."""

    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_edge_and_inventory_charts_are_not_sent_to_vcenter(self):
        for q in ("NSX Edge 클러스터 구성도", "Edge 클러스터 토폴로지 그려줘", "NSX 인벤토리 구성도"):
            out = ask(self.svc, q)
            self.assertNotEqual(out.get("error"), "not_available_yet", q)
            self.assertNotEqual(out.get("other_tool"), "vcenter_query", q)

    def test_edge_cluster_chart_is_the_member_table(self):
        # "Edge 클러스터 구성도" fell to the manual's Edge pages on 157: the
        # picture people mean is which edge nodes the cluster holds.
        for q in ("Edge 클러스터 구성도", "NSX Edge 클러스터 구성도", "Edge 클러스터 토폴로지 그려줘",
                  "엣지 클러스터 구성도"):
            out = ask(self.svc, q)
            self.assertEqual(out["used"]["query"], "edge_cluster_members", (q, out))
        for q in ("NSX Edge 클러스터 구성 방법", "Edge 클러스터 구성하는 절차"):      # the manual's
            self.assertNotIn(match_route(q).key if match_route(q) else "",
                             ("edge_cluster_members", "edge_clusters"), q)

    def test_transport_node_topology_is_the_table(self):
        out = ask(self.svc, "전송 노드 토폴로지")
        self.assertNotIn("mermaid", str(out.get("reply", "")))
        self.assertEqual(out["used"]["query"], "transport_nodes")

    def test_vsphere_chart_still_goes_to_vcenter(self):
        for q in ("vSphere 구성도 그려줘", "esx08 구성도", "클러스터 구성도"):
            out = ask(self.svc, q)
            self.assertEqual(out.get("other_tool"), "vcenter_query", q)
