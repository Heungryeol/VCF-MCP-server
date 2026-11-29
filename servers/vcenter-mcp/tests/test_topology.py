"""The vSphere inventory chart (2026-10-20): which sentences draw, what the
picture holds, folding under the cap, text mode, and pointing at a number.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_topology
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
from vcenter_mcp.tools import slim_result, wire_len       # noqa: E402
from vcenter_mcp.topology import asks_vsphere_topology, safe, counts_line   # noqa: E402

CHART = re.compile(r"```mermaid\n(?:---\ntitle: .*?\n---\n)?(flowchart LR\n.*?)\n```", re.S)


def ask(svc, question, **kw):
    return slim_result(asyncio.run(svc.query(request=question, limit=kw.pop("limit", 20), **kw)))


class TestWhichSentencesDraw(unittest.TestCase):

    def test_vcenter_pictures(self):
        for q in ("vSphere 구성도 그려줘", "vCenter 인벤토리 토폴로지", "esx08 구성도", "ks-mgmt-cl01 토폴로지",
                  "클러스터와 호스트 구성도 그려줘", "호스트별 VM 다이어그램"):
            self.assertTrue(asks_vsphere_topology(q), q)

    def test_other_products_and_other_questions_are_left_alone(self):
        for q in ("VCF 구성도 그려줘", "인프라 상태 요약", "NSX 토폴로지 그려줘", "ks-mgmt-cl01 관계 보여줘",
                  "토폴로지 구성 방법", "VM 목록 보여줘", "호스트별 VM 수 보여줘", "세그먼트 구성도"):
            self.assertFalse(asks_vsphere_topology(q), q)


class TestTheChart(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_the_whole_inventory_is_a_fenced_chart_with_counts(self):
        out = ask(self.svc, "vSphere 구성도 그려줘")
        self.assertEqual(out["used"]["source"], "vsphere-sdk", out)
        chart = CHART.search(out["reply"])
        self.assertIsNotNone(chart, out["reply"])
        self.assertIn("n1{{① vc}}", chart.group(1))             # no "vCenter:" -- the hexagon says it
        self.assertIn("n3[③ 호스트: esx08.rainbow.lab", chart.group(1))
        self.assertIn("[⑥ 호스트: esx09.rainbow.lab", chart.group(1))   # numbers follow the tree (one VM and a fold under each host: 3, 6, 9, 12)
        self.assertIn("클러스터: rainbow-cluster)", chart.group(1))
        self.assertIn("호스트: esx08.rainbow.lab · GPU", chart.group(1))
        self.assertRegex(chart.group(1), r"\[\[. VM ×\d+\]\]")
        self.assertIn("class n1 root", chart.group(1))
        self.assertRegex(out["reply"], r"클러스터 2, 호스트 4\(GPU 2\), VM 188\(켜짐 \d+\)")
        self.assertIn("접었습니다", out["reply"])
        self.assertEqual(out["data"], [])
        self.assertLessEqual(wire_len(out), 2800)

    def test_a_named_host_is_outlined_with_its_vms_only(self):
        out = ask(self.svc, "esx09 구성도")
        chart = CHART.search(out["reply"]).group(1)
        self.assertEqual(chart.count("호스트:"), 1)
        self.assertIn("호스트: esx09.rainbow.lab", chart)
        self.assertRegex(chart, r"style n3 stroke:#2563eb,stroke-width:4px")
        self.assertEqual(out.get("resolved_name"), "esx09")

    def test_a_named_vm_shows_its_place(self):
        # "bvx-testvm01 토폴로지" is the VM's own picture since 2026-10-21 (test_vm_topology);
        # with "vSphere" in the sentence it is the inventory chart with the VM outlined.
        self.assertIn("vm_topology", ask(self.svc, "bvx-testvm01 토폴로지"))
        out = ask(self.svc, "bvx-testvm01 vSphere 구성도")
        chart = CHART.search(out["reply"]).group(1)
        self.assertEqual(chart.count("bvx-testvm01"), 1)               # the VM box carries its name alone, no "VM:" in front
        self.assertIn("n3-->n4", chart)
        self.assertIn("style n4 stroke", chart)

    def test_the_hint_names_numbers_that_are_on_the_chart(self):
        # A four-node chart offered "7번 정보" (157, 2026-10-20).
        out = ask(self.svc, "bvx-testvm01 vSphere 구성도")
        self.assertIn('이어 물을 수 있습니다: "3번 구성도", "4번 정보", "4번은 어느 호스트에서 돌고 있어?"', out["reply"])
        self.assertNotIn("펼쳐줘", out["reply"])                 # nothing folded, no unfold example
        out = ask(self.svc, "vSphere 구성도 그려줘")
        self.assertIn('"3번 구성도", "4번 정보", "4번은 어느 호스트에서 돌고 있어?", 접힌 칸은 "5번 펼쳐줘"', out["reply"])

    def test_an_unknown_name_is_handed_to_the_product_that_may_hold_it(self):
        # QA #14 M1: not "없습니다" -- a datastore or VKS cluster is Operations'
        # relationship chart, an NSX object's picture is nsx_query's.
        out = ask(self.svc, "no-such-host 구성도")
        self.assertEqual(out.get("redirect"), "other_tool", out)
        self.assertEqual(out.get("other_tool"), "ops_query")
        self.assertIn("vSphere 인벤토리에 없습니다", out["fallback_reply"])
        out = ask(self.svc, "t1-gw01 토폴로지")
        self.assertEqual(out.get("other_tool"), "nsx_query")

    def test_an_empty_cluster_is_drawn_and_counted(self):
        # QA #14 M4: the overview says 2 clusters; the chart said 1.
        out = ask(self.svc, "vSphere 구성도 그려줘")
        self.assertIn("클러스터 2, 호스트 4", out["reply"])
        self.assertIn("클러스터: mgmt-cluster", out["reply"])
        out = ask(self.svc, "mgmt-cluster 구성도")
        self.assertEqual(out.get("resolved_name"), "mgmt-cluster", out)
        self.assertIn("클러스터 1, 호스트 0, VM 0", out["reply"])

    def test_the_counts_are_the_title_and_the_numbering_hint_is_the_reading_line(self):
        """dev-A 2026-11-04: a title like the line charts' and a "읽는 법" line under every chart (renamed "참고" 11-04); the counts line and the numbering
        hint that stood under this chart moved into them."""
        out = ask(self.svc, "vSphere 구성도 그려줘")
        reply = out["reply"]
        self.assertRegex(reply, r'(?s)^```mermaid\n---\ntitle: "『 vc 구성도 -- 클러스터 2, 호스트 4\(GPU 2\), VM 188\(켜짐 \d+\) 』"\nconfig:\n.*?\n---\nflowchart LR\n')
        self.assertRegex(reply, r"\n```\n※ 참고: 왼쪽부터 vCenter, 클러스터, 호스트, VM 순이고 칸마다 번호가 있습니다\. 그림의 번호로 이어 물을 수 있습니다: ")
        self.assertNotIn("\n\n클러스터 2, 호스트 4", reply)                       # no counts line of its own any more
        self.assertNotIn("\n\n그림의 번호로", reply)                               # nor a hint line of its own
        self.assertIn("the ※ 참고 line under it", out["note"])
        # The 4K profile's 1,000 chars: the title loses its counts and the line its sentence before the chart is dropped.
        small = ask(demo_dryrun.build(cap=1000), "vSphere 구성도 그려줘")["reply"]
        self.assertIn('title: "『 vc 구성도 』"', small)
        self.assertIn("※ 참고: 왼쪽부터 vCenter, 클러스터, 호스트, VM 순입니다.", small)

    def test_the_chart_runs_left_to_right_and_stays_short_enough_to_read(self):
        """159 11-04 (#250): top to bottom, 4 hosts and 110 VMs drew 6,041px, which the chat window scaled to 2px text. Left to right it stays four
        columns wide and grows downwards, so the VMs per host shrink until the lines fit _ROW_BUDGET."""
        from vcenter_mcp import topology as T

        def drawn(n_hosts, n_vms, mode="mermaid"):
            hosts = [{"name": f"esx{i:02d}", "cluster": "cl01", "gpu": ""} for i in range(1, n_hosts + 1)]
            vms = [{"name": f"vm-{h['name']}-{j:03d}", "host": h["name"], "power_state": "POWERED_ON"} for h in hosts for j in range(n_vms)]
            out = T.chart_result("vc", hosts, vms, {}, lambda r: True, mode=mode)
            kept = re.findall(r"호스트마다 (\d+)대", out["reply"])
            return out["reply"], int(kept[0]) if kept else None, hosts, vms

        reply, keep, hosts, vms = drawn(4, 27)                                  # the 159 case
        self.assertIn("\nflowchart LR\n", reply)
        self.assertNotIn("flowchart TB", reply)
        self.assertEqual(keep, 1)                                               # 159 11-09: three per host drew 16 lines (1,250px), one draws 8 (600px)
        self.assertLessEqual(T.rows_of(hosts, vms, keep), T._ROW_BUDGET)
        self.assertGreater(T.rows_of(hosts, vms, 2), T._ROW_BUDGET)             # two per host would have been too tall
        self.assertGreater(T.rows_of(hosts, vms, 5), T._ROW_BUDGET)
        self.assertEqual(drawn(2, 4)[1], None)                                  # a small inventory draws every VM, nothing folded
        self.assertEqual(drawn(2, 27)[1], 3)                                    # fewer hosts, more VMs under each
        self.assertEqual(drawn(8, 10)[1], 0)                                    # eight hosts: hosts only, a fold under each
        reply, keep, hosts, vms = drawn(30, 10)                                 # past the budget even at one: hosts only, VMs folded
        self.assertEqual(keep, 0)
        self.assertEqual(reply.count("호스트:"), 30)
        self.assertEqual(T.rows_of(hosts, vms, 0), 30)
        # The line under it says which way it reads; the text tree still reads down.
        self.assertIn("※ 참고: 왼쪽부터 vCenter, 클러스터, 호스트, VM 순", drawn(4, 27)[0])
        text, _, _, _ = drawn(4, 27, mode="text")
        self.assertIn("※ 참고: 위에서 아래로 vCenter, 클러스터, 호스트, VM 순", text)
        self.assertNotIn("flowchart", text)
        self.assertEqual(T.rows_of([{"name": "a"}], [], 5), 1)                  # a host with no VM is still one line

    def test_the_picture_is_narrow_enough_for_the_chat_window_to_keep_its_text_readable(self):
        """159 11-04 (dev-A: "글씨를 읽어볼 수가 없네"): a picture wider than the chat window (770px) is scaled down, and 1,138px made 16px text
        11px. The coloured chart asks for bigger text with tighter gaps and leaves out the "vCenter:" and "VM:" prefixes its hexagon and
        boxes already say (about 940px, text near 16px); the plain chart (no shapes or colours) keeps every prefix."""
        from vcenter_mcp import topology as T
        hosts = [{"name": f"esx{i:02d}", "cluster": "cl01", "gpu": ""} for i in range(1, 5)]
        vms = [{"name": f"vm-{h['name']}-{j:03d}", "host": h["name"], "power_state": "POWERED_ON"} for h in hosts for j in range(27)]
        reply = T.chart_result("vc", hosts, vms, {}, lambda r: True)["reply"]
        self.assertRegex(reply, r"(?s)\n---\n.*fontSize: 20px.*rankSpacing: 20.*\n---\nflowchart LR\n")
        self.assertIn("{{① vc}}", reply)
        self.assertIn("[④ vm-esx01-000]", reply)
        self.assertNotIn("VM: ", reply)
        self.assertIn("(② 클러스터: cl01)", reply)
        self.assertIn("호스트: esx01", reply)
        g, _, _ = T.build("vc", hosts, vms, 3)
        self.assertIn("n1[① vCenter: vc]", g.mermaid(plain=True))
        self.assertIn("VM: vm-esx01-000", g.mermaid(plain=True))
        self.assertNotIn("fontSize", ask(demo_dryrun.build(cap=1000), "vSphere 구성도 그려줘")["reply"])   # the smallest cap drops the config
        text = T.chart_result("vc", hosts, vms, {}, lambda r: True, mode="text")["reply"]
        self.assertIn("VM: vm-esx01-000", text)
        self.assertNotIn("fontSize", text)

    def test_metric_and_other_products_pictures_are_not_this_chart(self):
        # QA #14 H1: "그려줘" on a metric went to the chart instead of Operations.
        for q in ("esx08 CPU 추이 그래프 그려줘", "데이터스토어 사용량 그려줘", "VM 메모리 사용률 추이 그려줘",
                  "CPU 사용률 높은 VM 그림으로", "분산 스위치 구성도 그려줘", "vSAN 구성도", "vMotion 네트워크 구성도"):
            self.assertFalse(asks_vsphere_topology(q), q)
            out = ask(self.svc, q)
            self.assertNotIn("reply", out, q)

    def test_the_chart_fits_each_profile_cap(self):
        for cap in (1000, 1500, 2800):
            svc = demo_dryrun.build(cap=cap)
            out = ask(svc, "vSphere 구성도 그려줘")
            self.assertIn("```mermaid", out.get("reply", ""), cap)
            self.assertLessEqual(wire_len(out), cap, cap)

    def test_text_mode_draws_the_same_tree(self):
        svc = demo_dryrun.build(cap=2800)
        svc.config.topology_chart = "text"
        out = ask(svc, "esx09 구성도")
        # Plain "1." numbers in the tree: circled digits are unreadable in a code font.
        self.assertIn("```text\n『 vc 구성도 -- 클러스터 1, 호스트 1", out["reply"])
        self.assertIn(" 』\n\n1. vCenter: vc\n└─ 2. 클러스터: rainbow-cluster\n   └─ 3. 호스트: esx09.rainbow.lab  ◀ 대상\n      ├─ 4. VM:", out["reply"])
        self.assertIn("\n      └─ 9. VM ×42\n```", out["reply"])
        self.assertNotIn("mermaid", out["reply"])

    def test_charts_off_falls_through(self):
        svc = demo_dryrun.build(cap=2800)
        svc.config.topology_chart = "off"
        out = ask(svc, "vSphere 구성도 그려줘")
        self.assertNotIn("reply", out)

    def test_labels_carry_no_mermaid_syntax(self):
        out = ask(self.svc, "vSphere 구성도 그려줘")
        chart = CHART.search(out["reply"]).group(1)
        for line in chart.split("\n")[1:]:
            node = re.match(r"^n\d+(?:\{\{|\[\[|\(|\[)(.*?)(?:\}\}|\]\]|\)|\])$", line)
            if node is None:
                continue
            self.assertNotRegex(node.group(1), r"[()\"'<>\[\]{}|@`#;\\]", line)


class TestPointingAtANumber(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)
        ask(self.svc, "vSphere 구성도 그려줘")
        # Numbers run down the picture: ① vc, ② rainbow-cluster, ③ esx08,
        # ④ its one VM (the chart is drawn left to right and at most _ROW_BUDGET lines tall), ⑤ "VM ×46", ⑥ esx09, ⑦ its VM, ⑧ fold, ⑨ esx10 ...

    def test_a_host_number_draws_that_host(self):
        out = ask(self.svc, "6번 구성도")
        self.assertEqual(out.get("resolved_name"), "esx09.rainbow.lab", out)
        self.assertIn("esx09.rainbow.lab", out["headline"])

    def test_a_bare_vm_number_is_its_profile(self):
        out = ask(self.svc, "4번")
        self.assertEqual(out.get("used", {}).get("op_id"), "get_api_vcenter_vm", out)
        self.assertTrue(out.get("headline", "").startswith("[260905] esx09a-esx-08a"), out.get("headline"))

    def test_the_number_is_replaced_inside_a_longer_sentence(self):
        out = ask(self.svc, "4번은 어느 호스트에서 돌고 있어?")
        self.assertEqual(out["used"]["source"], "vsphere-sdk", out)
        self.assertIn("esx08", str(out.get("data")), out)

    def test_the_root_is_left_alone(self):
        out = ask(self.svc, "1번 구성도")                    # ① is the vCenter itself
        self.assertIsNone(out.get("resolved_name"))
        self.assertIn("```mermaid", out.get("reply", ""))

    def test_a_folded_group_unfolds_into_that_hosts_vm_list(self):
        # ⑤ is "VM ×46" under esx08 on the whole chart (④ its one VM).
        # "VM ×46" unfolds to those 46: the one drawn above it is left out.
        out = ask(self.svc, "5번 펼쳐줘")
        self.assertTrue(out["headline"].startswith("esx08.rainbow.lab 의 접힌 VM 46대 (구성도에 그린 1대 제외)"), out.get("headline"))
        table = out["data"]["table"]
        self.assertNotIn("esx09a-esx-08a", table)               # ④, drawn
        self.assertEqual(table.count("\n| "), 20)                # 20 rows under the header
        out = ask(self.svc, "나머지 보여줘")                 # pages on inside those 42 (limit 20 here)
        self.assertRegex(out.get("page", ""), r"^21-40 of 46$")
        self.assertNotIn("esx09a-esx-08a", out["data"]["table"])   # ④, drawn
        # "펼쳐줘" on a host (③) lists the same; on a VM (④) it is the VM's
        # profile, never "<vm> 펼쳐줘" (no_match on 157, 2026-10-20).
        out = ask(self.svc, "3번 펼쳐줘")
        self.assertTrue(out["headline"].startswith("esx08.rainbow.lab 의 VM 47대"), out.get("headline"))
        self.assertIn("esx09a-esx-08a", out["data"]["table"])
        out = ask(self.svc, "4번 펼쳐줘")
        self.assertEqual(out.get("used", {}).get("op_id"), "get_api_vcenter_vm", out)
        ask(self.svc, "esx09 구성도")                        # one fold -> no number needed
        out = ask(self.svc, "접힌 VM 보여줘")
        self.assertTrue(out["headline"].startswith("esx09.rainbow.lab 의 접힌 VM 42대"), out.get("headline"))

    def test_a_cut_unfold_says_so_and_a_fresh_chart_wins_over_an_old_list(self):
        # 157, 2026-10-20: under "17대 중 15대" the model offered no way on,
        # and "나머지" after a NEW chart paged an OLD host's list (16~17번째).
        out = ask(self.svc, "5번 펼쳐줘", limit=15)
        self.assertIn("Cut: 15 of 46", out["note"])
        self.assertIn("나머지 31대는 '나머지 보여줘' 로", out["note"])
        self.assertEqual(out["next"][0], "나머지 보여줘")
        ask(self.svc, "vSphere 구성도 그려줘")               # a fresh chart ...
        out = ask(self.svc, "나머지 보여줘", limit=15)        # ... is what "나머지" refers to
        self.assertIn("접힌 칸은 5·8·11·14번", out["headline"])
        self.assertNotIn("page", out)

    def test_the_rest_after_a_chart_names_the_folded_boxes(self):
        # Gemma turned "5번 펼쳐줘" into "나머지 보여줘" (157, 2026-10-20): a
        # chart has no page to continue, so the answer names the boxes.
        out = ask(self.svc, "나머지 보여줘")
        self.assertIn("접힌 칸은 5·8·11·14번", out["headline"])
        self.assertEqual(out["next"][0], "5번 펼쳐줘")
        self.assertNotIn("redirect", out)
        ask(self.svc, "esx09 구성도")                        # one box: it just unfolds
        out = ask(self.svc, "나머지 보여줘")
        self.assertTrue(out["headline"].startswith("esx09.rainbow.lab 의 접힌 VM 42대"), out.get("headline"))
        out = ask(self.svc, "나머지 보여줘")                 # and then pages on
        self.assertRegex(out.get("page", ""), r"^21-40 of 42$")

    def test_numbers_mean_nothing_without_a_chart(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "10번 구성도")
        self.assertIsNone(out.get("resolved_name"))


class TestHelpers(unittest.TestCase):

    def test_safe_and_counts(self):
        self.assertEqual(safe('[260905] esx "a" (b)'), "260905 esx a b")
        hosts = [{"name": "h1", "cluster": "c", "gpu": "L40S"}, {"name": "h2", "cluster": "c", "gpu": ""}]
        vms = [{"name": "a", "host": "h1", "power_state": "poweredOn"},
               {"name": "b", "host": "h1", "power_state": "poweredOff"}]
        self.assertEqual(counts_line(hosts, vms), "클러스터 1, 호스트 2(GPU 1), VM 2(켜짐 1)")


if __name__ == "__main__":
    unittest.main()


class TestChartsThatAreNotTheInventoryPicture(unittest.TestCase):
    """QA 2 on #14: "esx08 GPU 구성도" is the vGPU table, "vSAN 구성도" is
    Operations' -- neither the vCenter inventory picture, nor a VM list.
    ("vMotion 네트워크 구성도" is the vmk table: dev-a/vmk-mtu, #25.)"""

    def test_gpu_vmotion_and_vsan_charts(self):
        from vcenter_mcp.topology import asks_vsphere_topology
        for q in ("esx08 GPU 구성도", "vMotion 네트워크 구성도", "vSAN 구성도"):
            self.assertFalse(asks_vsphere_topology(q), q)
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "esx08 GPU 구성도")
        self.assertIn("vgpu_profile", out["data"]["columns"], out)
        out = ask(svc, "vMotion 네트워크 구성도")          # the vmk table, not a VM list (QA 2 on #14)
        self.assertIn("VMkernel 어댑터", out["headline"], out)
        out = ask(svc, "vSAN 구성도")
        self.assertEqual(out.get("error"), "not_available_yet", out)
        self.assertEqual(out.get("other_tool"), "ops_query", out)


class TestEdgeClustersAreNsx(unittest.TestCase):
    """157: "Edge 클러스터 구성도" drew the vSphere chart and "NSX Edge 클러스터
    구성도" listed vSphere clusters. Edge clusters are NSX's."""

    def test_edge_cluster_sentences_go_to_nsx(self):
        from vcenter_mcp.topology import asks_vsphere_topology
        svc = demo_dryrun.build(cap=2800)
        for q in ("Edge 클러스터 구성도", "NSX Edge 클러스터 구성도", "Edge 클러스터 토폴로지 그려줘",
                  "엣지 클러스터 구성도"):
            self.assertFalse(asks_vsphere_topology(q), q)
            out = ask(svc, q)
            self.assertEqual(out.get("other_tool"), "nsx_query", (q, out))
        self.assertTrue(asks_vsphere_topology("ks-mgmt-cl01 클러스터 구성도"))

