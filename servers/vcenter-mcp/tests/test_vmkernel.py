"""VMkernel adapters per host (issue #18, showcase F5, 2026-10-20): the
sentences that reach the sweep, the table, the service filter, the host
filter, and the first line that names the odd vmk.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vmkernel
"""
from __future__ import annotations

import asyncio
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp.tools import slim_result                 # noqa: E402
from vcenter_mcp.vim_client import (match_fleet_query, _vmk_rows,   # noqa: E402
                                    vmk_mtu_mismatch, vmk_odd_ones)


def ask(svc, question, **kw):
    return slim_result(asyncio.run(svc.query(request=question, limit=kw.pop("limit", 20), **kw)))


class TestWhichSentences(unittest.TestCase):

    def test_the_three_sentences_of_the_issue_reach_the_sweep(self):
        for q in ("VMkernel 어댑터 MTU 보여줘", "esx11 VMkernel 어댑터 MTU 보여줘", "vMotion vmk MTU 보여줘",
                  "호스트별 vmk 목록", "esx08 의 VMkernel 어댑터 IP 알려줘", "넷스택별 vmk"):
            fleet = match_fleet_query(q)
            self.assertIsNotNone(fleet, q)
            self.assertEqual(fleet.key, "host_vmk", q)

    def test_other_network_questions_keep_their_own_path(self):
        for q in ("분산 스위치 MTU 보여줘", "호스트들이 어느 상단 스위치에 연결되어 있어?", "vmnic 링크 상태",
                  "VM 네트워크 어댑터 보여줘"):
            fleet = match_fleet_query(q)
            self.assertNotEqual(getattr(fleet, "key", ""), "host_vmk", q)


class TestTheTable(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_every_adapter_with_its_columns(self):
        out = ask(self.svc, "VMkernel 어댑터 MTU 보여줘")
        self.assertEqual(out["used"]["source"], "vsphere-sdk", out)
        table = out["data"]["table"]
        self.assertTrue(table.startswith("| host | vmk | portgroup | switch | ip | mtu | netstack | services | vds_mtu |"), table)
        # The prefix rides on the address; the dotted mask only when asked (#25 follow-up).
        self.assertEqual(table.count("\n| "), 14)
        self.assertIn("| esx08.rainbow.lab | vmk10 | nsx-tep-pg | ks-mgmt-vds01 | 192.168.140.10/24 | 1600 | vxlan | NSX TEP | 9000 |", table)
        self.assertIn("| vmk0 | Management Network | vSwitch | 192.168.110.10/24 | 1500 | defaultTcpipStack | Management |  |", table)
        self.assertTrue(out["headline"].startswith("호스트 4대 VMkernel 어댑터 14개 — MTU 9000 ×7, MTU 1500 ×5, MTU 1600 ×2."), out["headline"])
        # The showcase line: the one host whose vMotion vmk is unlike the others'.
        self.assertIn("같은 포트그룹의 다른 호스트와 다른 MTU: esx11 vmk1 1500 (vmotion-pg, 나머지 9000).", out["headline"])

    def test_a_named_host(self):
        out = ask(self.svc, "esx11 VMkernel 어댑터 MTU 보여줘")
        self.assertEqual(out["data"]["table"].count("\n| "), 3)
        self.assertTrue(out["headline"].startswith("esx11.rainbow.lab VMkernel 어댑터 3개 — MTU 1500 ×2, MTU 9000 ×1."), out["headline"])
        self.assertNotIn("esx08", out["data"]["table"])

    def test_a_service_narrows_the_rows(self):
        out = ask(self.svc, "vMotion vmk MTU 보여줘")
        table = out["data"]["table"]
        self.assertEqual(table.count("\n| "), 4)
        self.assertNotIn("vmk0", table)
        self.assertIn("esx11 vmk1 1500 (vmotion-pg, 나머지 9000)", out["headline"])
        out = ask(self.svc, "NSX TEP vmk 보여줘")
        self.assertEqual(out["data"]["table"].count("\n| "), 2)
        self.assertIn("vxlan", out["data"]["table"])


class TestHelpers(unittest.TestCase):

    def test_shaping_names_the_tep_and_sorts_by_number(self):
        rows = _vmk_rows([{"host": "h", "vmk": "vmk10", "netstack": "vxlan", "services": [], "mtu": 1600, "switch_mtu": 9000},
                          {"host": "h", "vmk": "vmk2", "netstack": "", "services": ["vsan", "vmotion"], "mtu": 9000}])
        self.assertEqual([r["vmk"] for r in rows], ["vmk2", "vmk10"])
        self.assertEqual(rows[0]["services"], "vSAN, vMotion")
        self.assertEqual(rows[0]["netstack"], "defaultTcpipStack")
        self.assertEqual(rows[1]["services"], "NSX TEP")
        self.assertEqual(rows[1]["vds_mtu"], 9000)
        # 157: the TEP and hyperbus vmks sit on opaque vDS ports with no port group.
        rows = _vmk_rows([{"host": "h", "vmk": "vmk50", "netstack": "hyperbus", "services": [], "mtu": 1500,
                           "switch": "vds02", "portgroup": ""}])
        self.assertEqual((rows[0]["portgroup"], rows[0]["services"]), ("(NSX 포트)", "NSX hyperbus"))

    def test_mismatch_is_only_a_vmk_larger_than_its_vds(self):
        self.assertTrue(vmk_mtu_mismatch({"mtu": 9000, "vds_mtu": 1500}))
        self.assertFalse(vmk_mtu_mismatch({"mtu": 1600, "vds_mtu": 9000}))     # a TEP on a jumbo vDS is fine
        self.assertFalse(vmk_mtu_mismatch({"mtu": 1500, "vds_mtu": ""}))       # a standard vSwitch
        odd = vmk_odd_ones([{"host": "a", "vmk": "vmk1", "portgroup": "pg", "mtu": 9000},
                            {"host": "b", "vmk": "vmk1", "portgroup": "pg", "mtu": 9000},
                            {"host": "c", "vmk": "vmk1", "portgroup": "pg", "mtu": 1500}])
        self.assertEqual([(r["host"], r["_common"]) for r in odd], [("c", 9000)])


def _f5_rows(nine):
    """Four hosts on vmotion-pg; the hosts in `nine` at 9000, the rest 1500."""
    return [{"host": f"{h}.rainbow.lab", "vmk": "vmk1", "portgroup": "vmotion-pg",
             "mtu": 9000 if h in nine else 1500, "vds_mtu": 9000}
            for h in ("esx08", "esx09", "esx10", "esx11")]


class TestEvenSplit(unittest.TestCase):
    """QA on #25: showcase F5 is a 2:2 split (esx08·esx11 at 9000). Picking a
    "majority" named esx09·esx10 as the odd ones -- the opposite of F5."""

    def test_a_tie_names_both_sides(self):
        from vcenter_mcp.tools import physical_headline
        from vcenter_mcp.vim_client import vmk_odd_ones, vmk_split_portgroups
        rows = _f5_rows({"esx08", "esx11"})
        self.assertEqual(vmk_odd_ones(rows), [])
        self.assertEqual(vmk_split_portgroups(rows),
                         [("vmotion-pg", [(9000, ["esx08", "esx11"]), (1500, ["esx09", "esx10"])])])
        line = physical_headline("host_vmk", rows)
        self.assertIn("vmotion-pg: MTU 9000 = esx08·esx11, MTU 1500 = esx09·esx10", line)
        self.assertNotIn("다른 호스트와 다른 MTU", line)

    def test_a_clear_majority_still_names_the_odd_one(self):
        from vcenter_mcp.tools import physical_headline
        line = physical_headline("host_vmk", _f5_rows({"esx08", "esx09", "esx10"}))
        self.assertIn("다른 호스트와 다른 MTU: esx11 vmk1 1500 (vmotion-pg, 나머지 9000)", line)
        self.assertNotIn("갈림", line)

    def test_a_named_host_keeps_the_comparison(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "esx11 VMkernel 어댑터 MTU 보여줘")
        self.assertIn("같은 포트그룹의 다른 호스트와 다름: vmotion-pg 이 호스트 1500, 다른 호스트 9000 (esx08·esx09·esx10)",
                      out["headline"])
        self.assertNotIn("vsan-pg", out["headline"])                       # same MTU: not listed
        self.assertTrue(all("esx11" in line for line in out["data"]["table"].split("\n")[2:]), out)
        out = ask(svc, "esx09 VMkernel 어댑터 MTU 보여줘")
        # Only the hosts that differ (QA2 on #25: "다른 호스트 9000" beside "이 호스트 9000").
        self.assertIn("같은 포트그룹의 다른 호스트와 다름: vmotion-pg 이 호스트 9000, 다른 호스트 1500 (esx11).",
                      out["headline"])

    def test_vmotion_mtu_is_the_vmk_table(self):
        self.assertEqual(match_fleet_query("vMotion MTU 확인해줘").key, "host_vmk")


class TestNsxPortsGoByNetstack(unittest.TestCase):
    """157 (2026-10-21): NSX's opaque ports all read "(NSX 포트)"; TEPs at 9000
    and hyperbus at 1500 were compared as one port group and every vmk50
    came out as the odd one. They compare by netstack."""

    def test_tep_and_hyperbus_are_not_one_group(self):
        from vcenter_mcp.tools import physical_headline
        rows = []
        for h in ("esx08", "esx09", "esx10", "esx11"):
            rows += [{"host": f"{h}.rainbow.lab", "vmk": "vmk10", "portgroup": "(NSX 포트)", "netstack": "vxlan",
                      "mtu": 9000, "vds_mtu": 9000},
                     {"host": f"{h}.rainbow.lab", "vmk": "vmk11", "portgroup": "(NSX 포트)", "netstack": "vxlan",
                      "mtu": 9000, "vds_mtu": 9000},
                     {"host": f"{h}.rainbow.lab", "vmk": "vmk50", "portgroup": "(NSX 포트)", "netstack": "hyperbus",
                      "mtu": 1500, "vds_mtu": 9000}]
        line = physical_headline("host_vmk", rows)
        self.assertNotIn("다른 MTU", line)
        self.assertNotIn("갈림", line)
        rows[0]["mtu"] = 1500                               # one TEP really is off
        line = physical_headline("host_vmk", rows)
        self.assertIn("esx08 vmk10 1500 (NSX TEP, 나머지 9000)", line)
        self.assertNotIn("vmk50", line)

    def test_one_host_is_not_compared_with_itself(self):
        from vcenter_mcp.tools import physical_headline
        rows = []
        for h in ("esx08", "esx09", "esx10", "esx11"):
            rows += [{"host": f"{h}.rainbow.lab", "vmk": "vmk10", "portgroup": "(NSX 포트)", "netstack": "vxlan",
                      "mtu": 9000, "vds_mtu": 9000},
                     {"host": f"{h}.rainbow.lab", "vmk": "vmk50", "portgroup": "(NSX 포트)", "netstack": "hyperbus",
                      "mtu": 1500, "vds_mtu": 9000}]
        mine = [r for r in rows if r["host"].startswith("esx11")]
        line = physical_headline("host_vmk", mine, name="esx11.rainbow.lab", peers=rows)
        self.assertNotIn("다른 MTU", line)
        self.assertIn("같은 포트그룹의 다른 호스트와 MTU 가 같습니다", line)



class TestCountsAgreeWithTheTable(unittest.TestCase):
    """157: "showing 15 of 24" over a 14-row table (limit 15, then the fit
    dropped a row); QA on #25: the table note said "17 of 20" against 32."""

    def test_showing_and_note_follow_the_rows(self):
        svc = demo_dryrun.build(cap=1500)
        out = ask(svc, "VMkernel 어댑터 MTU 보여줘", limit=10)
        rows = out["data"]["table"].count("\n") - 1
        self.assertEqual(out.get("showing"), f"{rows} of 14")
        self.assertTrue(out["data"]["_note"].startswith(f"{rows} of 14 rows"), out["data"]["_note"])
        self.assertIn(f"나머지 {14 - rows}개는", out["note"])
        if "_total_items" in out["data"]:
            self.assertEqual(out["data"]["_total_items"], 14)          # not the limit (QA2 on #25)


def _f5_subnet(svc):
    """Showcase F5 after the #25 follow-up: esx11's vMotion vmk on a /30
    inside the others' /24 (and at 1500)."""
    orig = svc.vim.collect_vmkernel

    async def rows():
        out = await orig()
        for r in out:
            if r["vmk"] == "vmk1":
                n = r["host"].split(".")[0]
                if n == "esx11":
                    r.update(ip="192.168.113.25", mask="255.255.255.252", prefix=30)
                else:
                    r.update(ip=f"192.168.113.{int(n[3:])}", mask="255.255.255.0", prefix=24)
        return out
    svc.vim.collect_vmkernel = rows
    return svc


class TestSubnets(unittest.TestCase):
    """#25 follow-up (admin, 2026-10-21): mask/prefix, the subnet split in
    the first line, and the subnet words."""

    def setUp(self):
        self.svc = _f5_subnet(demo_dryrun.build(cap=2800))

    def test_the_split_is_in_the_first_line(self):
        out = ask(self.svc, "VMkernel 어댑터 MTU 보여줘")
        self.assertIn("같은 포트그룹 안에서 서브넷이 갈림: vmotion-pg: 192.168.113.0/24 = esx08·esx09·esx10, "
                      "192.168.113.24/30 = esx11.", out["headline"])
        self.assertIn("| ❗192.168.113.25/30 | ❗1500 |", out["data"]["table"])      # the odd cells carry ❗ (admin 10-29)
        self.assertNotIn("| mask |", out["data"]["table"])

    def test_subnet_words_reach_the_table_and_lead_with_subnets(self):
        for q in ("vMotion 서브넷 보여줘", "vMotion IP 대역", "vMotion 마스크 확인", "VMkernel 어댑터 서브넷 마스크",
                  "vmk prefix 보여줘"):
            self.assertEqual(getattr(match_fleet_query(q), "key", ""), "host_vmk", q)
        out = ask(self.svc, "vMotion 서브넷 보여줘")
        self.assertTrue(out["headline"].startswith(
            "호스트 4대 VMkernel 어댑터 4개 — 192.168.113.0/24 ×3, 192.168.113.24/30 ×1. 같은 포트그룹 안에서 서브넷이 갈림"),
            out["headline"])
        self.assertIn("| ❗192.168.113.25/30 | 255.255.255.252 |", out["data"]["table"])
        for q in ("vMotion 이 뭐야", "vMotion 실패 해결 방법"):
            self.assertNotEqual(getattr(match_fleet_query(q), "key", ""), "host_vmk", q)

    def test_one_adapter_by_name(self):
        out = ask(self.svc, "esx11 vmk1 서브넷 마스크 알려줘")
        self.assertEqual(out["data"]["table"].count("\n| "), 1)
        self.assertTrue(out["headline"].startswith(
            "esx11 vmk1: IP 192.168.113.25, 마스크 255.255.255.252 (/30), 서브넷 192.168.113.24/30, MTU 1500. "
            "같은 포트그룹의 다른 호스트와 서브넷 다름: vmotion-pg 이 호스트 192.168.113.24/30, "
            "다른 호스트 192.168.113.0/24 (esx08·esx09·esx10)."), out["headline"])
        self.assertIn("MTU 다름: vmotion-pg 이 호스트 1500", out["headline"])
        self.assertNotIn("vsan-pg", out["headline"])                 # vmk1's port group only

    def test_helpers(self):
        from vcenter_mcp.vim_client import mask_prefix, vmk_subnet
        self.assertEqual(mask_prefix("255.255.255.252"), 30)
        self.assertIsNone(mask_prefix("255.0.255.0"))
        self.assertIsNone(mask_prefix(""))
        self.assertEqual(vmk_subnet({"ip": "192.168.113.25/30"}), "192.168.113.24/30")
        self.assertEqual(vmk_subnet({"ip": "192.168.113.25", "prefix": 24}), "192.168.113.0/24")
        self.assertEqual(vmk_subnet({"ip": "2001:db8::5/64"}), "2001:db8::/64")
        self.assertEqual(vmk_subnet({"ip": "192.168.113.25"}), "")

    def test_the_collector_reads_mask_and_ipv6(self):
        from types import SimpleNamespace as NS
        from vcenter_mcp.vim_client import _vmk_address
        v4 = NS(ip=NS(ipAddress="192.168.113.25", subnetMask="255.255.255.252", ipV6Config=None))
        self.assertEqual(_vmk_address(v4), {"ip": "192.168.113.25", "mask": "255.255.255.252", "prefix": 30})
        v6 = NS(ip=NS(ipAddress="", subnetMask="", ipV6Config=NS(ipV6Address=[
            NS(ipAddress="fe80::1", prefixLength=64), NS(ipAddress="2001:db8::5", prefixLength=64)])))
        self.assertEqual(_vmk_address(v6), {"ip": "2001:db8::5", "mask": "", "prefix": 64})


class TestTheFaultSentenceIsKept(unittest.TestCase):
    """157: Gemma rewrote "esx11 vmk1 서브넷 마스크" as "마스크는 255.255.255.0 (/24)
    입니다"; with the F5 /30 that loses the sentence naming the fault."""

    def test_note_only_when_something_differs(self):
        out = ask(_f5_subnet(demo_dryrun.build(cap=2400)), "esx11 vmk1 서브넷 마스크 알려줘")
        self.assertTrue(out.get("note", "").startswith("Start with `headline` word for word"), out)
        out = ask(demo_dryrun.build(cap=2400), "esx09 vmk2 서브넷 마스크 알려줘")
        self.assertNotIn("word for word", out.get("note") or "")


class TestQAOn36(unittest.TestCase):
    """Admin QA on PR #36 (2026-10-21)."""

    def test_a_cut_table_keeps_the_faulty_row(self):
        svc = _f5_subnet(demo_dryrun.build(cap=2400))
        out = ask(svc, "VMkernel 어댑터 보여줘")
        self.assertIn("192.168.113.24/30 = esx11", out["headline"])
        table = out["data"]["table"]
        self.assertLess(table.count("\n| "), 14)                         # cut
        self.assertIn("| esx11.rainbow.lab | vmk1 |", table)
        # The rest continues the same order: every adapter once.
        rest = ask(svc, "나머지 보여줘")["data"]["table"]
        rows = [line for line in (table + "\n" + rest).split("\n") if line.startswith("| esx")]
        self.assertEqual(len(rows), 14)
        self.assertEqual(len(set(rows)), 14)

    def test_bandwidth_is_not_an_address_range(self):
        for q in ("vmotion 대역폭", "vMotion 대역폭 제한 설정"):
            self.assertNotEqual(getattr(match_fleet_query(q), "key", ""), "host_vmk", q)
        for q in ("vMotion 넷마스크", "vmotion netmask", "vMotion CIDR", "vmotion 아이피",
                  "esx11 vmotion 설정 확인", "vMotion IP 대역"):
            self.assertEqual(getattr(match_fleet_query(q), "key", ""), "host_vmk", q)

    def test_one_sentence_per_group_and_tep_pools_are_no_fault(self):
        from vcenter_mcp.tools import physical_headline
        rows = []
        for n, h in enumerate(("esx08", "esx09", "esx10", "esx11")):
            for vmk, off in (("vmk10", 0), ("vmk11", 50)):
                rows.append({"host": f"{h}.rainbow.lab", "vmk": vmk, "portgroup": "(NSX 포트)", "netstack": "vxlan",
                             "switch": "vds-a" if n < 2 else "vds-b", "mtu": 9000,
                             "ip": f"192.168.{115 if n < 2 else 116}.{20 + n + off}/24"})
        mine = [r for r in rows if r["host"].startswith("esx11")]
        line = physical_headline("host_vmk", mine, name="esx11.rainbow.lab",
                                 request="esx11 VMkernel 어댑터 서브넷", peers=rows)
        self.assertNotIn("서브넷 다름", line)
        self.assertNotIn("갈림", physical_headline("host_vmk", rows, request="VMkernel 어댑터 서브넷"))

    def test_two_clusters_each_with_their_own_vmotion_pool(self):
        from vcenter_mcp.tools import physical_headline
        rows = [{"host": f"esx0{n}.lab", "vmk": "vmk1", "portgroup": "vmotion-pg", "netstack": "vmotion",
                 "switch": "ks-mgmt-vds01" if n < 3 else "ks-wld-vds01", "mtu": 9000,
                 "ip": f"192.168.{113 if n < 3 else 114}.{n}/24"} for n in range(1, 5)]
        line = physical_headline("host_vmk", rows, request="vMotion 서브넷 보여줘")
        self.assertNotIn("갈림", line)
        rows[1]["ip"] = "192.168.113.24/30"                                 # now a real split inside one vDS
        rows.append(dict(rows[0], host="esx05.lab", ip="192.168.113.5/24"))
        self.assertIn("vmotion-pg@ks-mgmt-vds01: 192.168.113.0/24 = esx01·esx05, 192.168.113.24/30 = esx02",
                      physical_headline("host_vmk", rows, request="vMotion 서브넷 보여줘"))

    def test_a_missing_vmk_and_the_edge_address(self):
        svc = _f5_subnet(demo_dryrun.build(cap=2400))
        self.assertEqual(ask(svc, "esx11 vmk5 서브넷")["headline"],
                         "esx11.rainbow.lab 에 vmk5 가 없습니다. 있는 VMkernel 어댑터: vmk0, vmk1, vmk2.")
        from vcenter_mcp.tools import physical_headline
        row = {"host": "esx11.lab", "vmk": "vmk1", "portgroup": "vmotion-pg", "ip": "192.168.113.24/30",
               "mask": "255.255.255.252", "mtu": 9000}
        self.assertIn("서브넷 192.168.113.24/30 — IP 가 이 서브넷의 네트워크 주소입니다",
                      physical_headline("host_vmk", [row], name="esx11.lab", request="esx11 vmk1 서브넷 마스크"))
        v6 = {"host": "esx11.lab", "vmk": "vmk3", "portgroup": "v6-pg", "ip": "2001:db8::5/126", "mask": "", "mtu": 1500}
        self.assertIn("prefix /126", physical_headline("host_vmk", [v6], name="esx11.lab", request="vmk3 서브넷"))


class TestQA2On36(unittest.TestCase):
    """Admin QA 2 on PR #36 (2026-10-21)."""

    def test_how_to_set_vmotion_up_is_the_documents(self):
        for q in ("vMotion 설정 방법", "vMotion 설정 방법 알려줘", "vMotion 설정하는 법", "vmotion 설정 변경",
                  "EVC 와 vMotion 설정 요구사항"):
            self.assertNotEqual(getattr(match_fleet_query(q), "key", ""), "host_vmk", q)
        self.assertEqual(getattr(match_fleet_query("esx11 vmotion 설정 확인"), "key", ""), "host_vmk")

    def test_same_subnets_says_teps_were_not_compared(self):
        out = ask(demo_dryrun.build(cap=2400), "esx08 VMkernel 어댑터 서브넷")
        self.assertIn("서브넷이 같습니다 (NSX TEP 은 비교하지 않음).", out["headline"])


def _f5_rehearsal(svc):
    """159 rehearsal F5 (10-22): vMotion vmk1 on 192.168.113.21-24, every one
    at MTU 9000; esx08's mask was set to 255.255.255.254 (/31), the rest /24."""
    orig = svc.vim.collect_vmkernel

    async def rows():
        out = await orig()
        for r in out:
            if r["vmk"] == "vmk1":
                n = int(r["host"].split(".")[0][3:])
                odd = n == 8
                r.update(ip=f"192.168.113.{n + 13}", mtu=9000,
                         mask="255.255.255.254" if odd else "255.255.255.0", prefix=31 if odd else 24)
        return out
    svc.vim.collect_vmkernel = rows
    return svc


class TestRehearsalF5Slash31(unittest.TestCase):
    """The sentence developer B typed on 159; before #36 the table had no mask."""

    def test_the_vmotion_subnet_table_has_the_mask_and_names_esx08(self):
        out = ask(_f5_rehearsal(demo_dryrun.build(cap=2800)), "vmotion vmkernel 어댑터 서브넷 보여줘")
        self.assertEqual(out["used"]["source"], "vsphere-sdk", out)
        table = out["data"]["table"]
        self.assertTrue(table.startswith("| host | vmk | portgroup | switch | ip | mask |"), table)
        self.assertEqual(table.count("\n| "), 4)
        self.assertIn("| esx08.rainbow.lab | vmk1 | vmotion-pg | ks-mgmt-vds01 | ❗192.168.113.21/31 | 255.255.255.254 |", table)
        self.assertIn("| esx09.rainbow.lab | vmk1 | vmotion-pg | ks-mgmt-vds01 | 192.168.113.22/24 | 255.255.255.0 |", table)
        self.assertIn("서브넷이 갈림: vmotion-pg: 192.168.113.0/24 = esx09·esx10·esx11, 192.168.113.20/31 = esx08.",
                      out["headline"])
        self.assertIn("word for word", out.get("note", ""))
        # /31 is a point-to-point link (RFC 3021): no network/broadcast warning.
        self.assertNotIn("네트워크 주소", out["headline"])
        self.assertNotIn("브로드캐스트", out["headline"])

    def test_the_mask_words_reach_the_same_table(self):
        for q in ("vMotion 서브넷 보여줘", "vMotion 넷마스크", "vmotion netmask", "vmk prefix 보여줘",
                  "VMkernel 어댑터 마스크", "vmotion vmkernel 어댑터 서브넷 보여줘"):
            self.assertEqual(getattr(match_fleet_query(q), "key", ""), "host_vmk", q)

    def test_the_named_adapter(self):
        out = ask(_f5_rehearsal(demo_dryrun.build(cap=2800)), "esx08 vmk1 서브넷 마스크 알려줘")
        self.assertTrue(out["headline"].startswith(
            "esx08 vmk1: IP 192.168.113.21, 마스크 255.255.255.254 (/31), 서브넷 192.168.113.20/31, MTU 9000. "
            "같은 포트그룹의 다른 호스트와 서브넷 다름: vmotion-pg 이 호스트 192.168.113.20/31, "
            "다른 호스트 192.168.113.0/24 (esx09·esx10·esx11)."), out["headline"])


if __name__ == "__main__":
    unittest.main()


class TestFaultMarks(unittest.TestCase):
    """Admin, 2026-10-29: the cell that is out of line carries ❗ so the eye finds it in the table --
    the MTU alone at 1500, the /30 among /24s -- in the fleet table and in one host's."""

    def test_the_odd_cells_are_marked_and_the_rest_are_not(self):
        from vcenter_mcp.vim_client import vmk_mark_faults
        rows = _f5_rows({"esx08", "esx09", "esx10"})
        marked = {r["host"].split(".")[0]: r["mtu"] for r in vmk_mark_faults(rows)}
        self.assertEqual(marked, {"esx08": 9000, "esx09": 9000, "esx10": 9000, "esx11": "❗1500"})
        # An even split marks both sides: there is no "rest" to differ from (QA on #25).
        tie = {r["host"].split(".")[0]: r["mtu"] for r in vmk_mark_faults(_f5_rows({"esx08", "esx11"}))}
        self.assertEqual(tie, {"esx08": "❗9000", "esx09": "❗1500", "esx10": "❗1500", "esx11": "❗9000"})
        # One host's rows compared among every host's: esx11 alone is still marked.
        mine = [r for r in rows if r["host"].startswith("esx11")]
        self.assertEqual(vmk_mark_faults(mine, among=rows)[0]["mtu"], "❗1500")
        self.assertEqual(vmk_mark_faults([r for r in rows if r["host"].startswith("esx08")], among=rows)[0]["mtu"], 9000)
        # Nothing differs: nothing is marked.
        self.assertTrue(all(r["mtu"] == 9000 for r in vmk_mark_faults(_f5_rows({"esx08", "esx09", "esx10", "esx11"}))))

    def test_a_named_hosts_table_carries_the_marks_too(self):
        svc = _f5_subnet(demo_dryrun.build(cap=2800))
        out = ask(svc, "esx11 VMkernel 어댑터 MTU 보여줘")
        self.assertIn("| ❗192.168.113.25/30 | ❗1500 |", out["data"]["table"])
        self.assertIn("| 192.168.130.13/24 | 9000 |", out["data"]["table"])            # its vSAN vmk is fine
        self.assertIn("다른 호스트와 다름", out["headline"])                              # the first line as before

    def test_the_marks_do_not_break_a_sort_on_mtu(self):
        # QA round 2 F1: marked before the sort, "❗9000" read as 0 and "MTU 가 가장 큰 것" answered a 1500 row.
        svc = _f5_subnet(demo_dryrun.build(cap=2800))
        out = ask(svc, "vMotion vmk 중 MTU 가 가장 큰 것 1개", sort="mtu desc", top=1)
        self.assertIn("| 9000 |", out["data"]["table"])
        self.assertNotIn("1500", out["data"]["table"])
        out = ask(svc, "MTU 가 가장 작은 VMkernel 어댑터 3개", sort="mtu", top=3)
        self.assertTrue(out["data"]["table"].split("\n")[2].startswith("| esx11.rainbow.lab | vmk1 |"))
        self.assertIn("| ❗1500 |", out["data"]["table"])


class TestOps200Run(unittest.TestCase):
    """The 200-question operator run (2026-10-29): sentences the model sends with a host or a cluster
    in `name`, a named VM's creation date, "재시작 명령어", "어느 세그먼트".

    Placed here for the shared demo lab; the subjects are vCenter's routing, not vmk."""

    def test_a_host_or_cluster_in_name_does_not_turn_a_vm_sweep_into_not_found(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "esx10 에 올라간 VM 전부 보여줘", name="esx10")
        self.assertTrue(out.get("headline", "").startswith("esx10.rainbow.lab 의 VM"), out)
        out = ask(svc, "ks-mgmt-cl01 클러스터에 호스트 몇 대야?", name="ks-mgmt-cl01")
        self.assertIn("호스트 4대", out.get("headline", ""))
        self.assertEqual(ask(svc, "no-such-vm 스냅샷 있어?", name="no-such-vm").get("error"), "not_found")   # a real miss stays

    def test_a_named_vms_creation_date(self):
        svc = demo_dryrun.build(cap=2800)
        for q, n in (("bvx-testvm00 생성일", "bvx-testvm00"), ("bvx-testvm00 언제 만들어졌어?", "")):
            out = ask(svc, q, name=n)
            self.assertIn("| created |", out["data"]["table"], q)
            self.assertIn("bvx-testvm00", out["data"]["table"])
        self.assertIn("데이터스토어", ask(svc, "데이터스토어 생성일").get("headline", ""))     # not the VM sweep

    def test_a_command_question_is_a_how_to_and_a_segment_question_is_the_picture(self):
        from vcenter_mcp import kb
        self.assertTrue(kb.wants_kb("vCenter 서비스 재시작 명령어"))       # the demo lab holds no KB
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "bvx-testvm00 어느 세그먼트에 붙어 있어?", name="bvx-testvm00")
        self.assertIn("토폴로지", out.get("headline", ""))


class TestHostCertificates(unittest.TestCase):
    """ops200 #20 (159, 2026-10-30): "ESXi 호스트 인증서 만료일" came back as the vCenter
    Machine SSL certificate -- the host sweep did not exist."""

    def test_the_host_sentences_reach_the_sweep_and_vcenters_own_stays_pinned(self):
        for q in ("ESXi 호스트 인증서 만료일 보여줘", "호스트 인증서 상태", "esx08 인증서 만료일", "호스트 SSL 인증서 발급자"):
            self.assertEqual(getattr(match_fleet_query(q), "key", None), "host_certs", q)
        for q in ("vCenter 인증서 만료일", "인증서 만료 상태 확인", "ESXi 호스트 인증서 교체 방법", "NSX 인증서 만료일"):
            self.assertNotEqual(getattr(match_fleet_query(q), "key", None), "host_certs", q)

    def test_the_soonest_expiry_leads_with_a_mark(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "ESXi 호스트 인증서 만료일 보여줘")
        self.assertEqual(out["used"]["source"], "vsphere-sdk")
        table = out["data"]["table"]
        first = [ln for ln in table.split("\n") if ln.startswith("| esx")][0]
        self.assertIn("esx11.rainbow.lab", first)
        self.assertIn("❗ 만료 임박", first)
        self.assertRegex(first, r"\| (19|20) \|")
        self.assertEqual(table.count("❗"), 1)
        # A's review of #130 (M1): the first line names the soonest expiry; (M2) "good" under 30 days is 만료 임박.
        self.assertRegex(out["headline"], r"^호스트 4대 인증서 — 가장 빠른 만료 esx11\.rainbow\.lab \d{4}-\d{2}-\d{2} \((19|20)일, ❗ 만료 임박\) · 발급자 CA\.$")
        one = ask(svc, "esx11 인증서 만료일")
        self.assertRegex(one["headline"], r"^esx11\.rainbow\.lab 인증서 만료 \d{4}-\d{2}-\d{2} \((19|20)일, ❗ 만료 임박\) · 발급자 CA\.$")
        for q in ("교체 필요한 호스트 인증서", "호스트 인증서 갱신 상태"):
            self.assertEqual(getattr(match_fleet_query(q), "key", None), "host_certs", q)        # L3
        self.assertEqual(len([ln for ln in one["data"]["table"].split("\n") if ln.startswith("| esx")]), 1)

    def test_an_unreadable_host_keeps_its_row(self):
        from datetime import datetime, timedelta, timezone
        from vcenter_mcp.vim_client import _host_cert_rows
        now = datetime.now(timezone.utc)
        rows = _host_cert_rows([{"host": "esx09", "error": "permission denied"},
                                {"host": "esx08", "subject": "CN=esx08", "issuer": "CN=CA",
                                 "not_after": now + timedelta(days=400), "status": "good"},
                                {"host": "esx10", "subject": "CN=esx10", "issuer": "CN=CA",
                                 "not_after": now + timedelta(days=12), "status": "good"},
                                {"host": "esx12", "subject": "CN=esx12", "issuer": "CN=CA"}])
        self.assertEqual([r["host"] for r in rows], ["esx10", "esx08", "esx09", "esx12"])
        self.assertEqual(rows[0]["status"], "❗ 만료 임박")                 # M2: good but under 30 days
        self.assertEqual(rows[1]["status"], "정상")
        self.assertTrue(rows[2]["status"].startswith("읽지 못함"))
        self.assertEqual(rows[3]["status"], "알 수 없음")                   # L4: neither status nor date


class TestClusterList(unittest.TestCase):
    """Issue #94 item 2 (show 10-27): the cluster list had only the DRS/HA flags."""

    def test_the_korean_list_question_reads_the_sdk_and_leads_with_counts(self):
        svc = demo_dryrun.build(cap=2800)
        for q in ("클러스터 목록 보여줘", "클러스터 조회", "클러스터 정보 알려줘", "클러스터 현황"):
            with self.subTest(q=q):
                out = ask(svc, q)
                self.assertEqual(out["used"]["source"], "vsphere-sdk", q)
                self.assertEqual(out["headline"], "클러스터 2개 — 호스트 4대, VM 188대(템플릿 포함). 상태 주의: mgmt-cluster.")
                self.assertIn("| rainbow-cluster | 3 | 141 | 172.8 | 1536 | on | on | green |", out["data"]["table"])
        # The routing baseline's English sentence and a DRS-settings question keep the REST list.
        for q in ("list clusters", "클러스터 DRS 설정 보여줘"):
            self.assertEqual(ask(svc, q)["used"].get("op_id"), "get_api_vcenter_cluster", q)

    def test_a_named_cluster_gets_its_own_row_and_line(self):
        # A's review of #142 (M1, L2): name=mgmt-cluster answered the REST flags; an unknown name the datastore list.
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "mgmt-cluster 클러스터 정보", name="mgmt-cluster")
        self.assertEqual(out["headline"], "mgmt-cluster: 호스트 1대, VM 47대(템플릿 포함), CPU 57.6 GHz, 메모리 512 GB, DRS off, HA on, 상태 yellow.")
        self.assertEqual(len([ln for ln in out["data"]["table"].split("\n") if ln.startswith("| ") and "name" not in ln]), 1)
        self.assertEqual(ask(svc, "mgmt-cluster 클러스터 호스트 수", name="mgmt-cluster")["headline"].startswith("mgmt-cluster: 호스트 1대"), True)
        self.assertEqual(ask(svc, "nope-cluster 클러스터 정보", name="nope-cluster").get("error"), "not_found")

    def test_an_evc_question_is_answered_in_the_first_sentence(self):
        # #591 (159, 2026-11-13): "우리 클러스터에 evc모드 적용되어 있어?" got the cluster table with no EVC column, and
        # the model wrote "EVC 여부를 확인할 수 있는 정보가 제공되지 않습니다" under it -- its own sentence, not the server's.
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "우리 클러스터에 evc모드 적용되어 있어?")
        self.assertEqual(out["used"]["source"], "vsphere-sdk")
        self.assertTrue(out["headline"].startswith(
            "EVC 모드(EVC mode): mgmt-cluster 꺼짐(off), rainbow-cluster 꺼짐(off). 클러스터 2개"), out["headline"])
        self.assertIn("| evc |", out["data"]["table"])
        self.assertIn("| rainbow-cluster | 3 | 141 | 172.8 | 1536 | on | on | off | green |", out["data"]["table"])
        one = ask(svc, "mgmt-cluster 클러스터 EVC 켜져 있어?", name="mgmt-cluster")
        self.assertTrue(one["headline"].startswith("EVC 모드(EVC mode): mgmt-cluster 꺼짐(off). mgmt-cluster: 호스트 1대"))

    def test_the_other_cluster_answers_keep_their_eight_columns(self):
        svc = demo_dryrun.build(cap=2800)
        self.assertNotIn("evc", ask(svc, "클러스터 목록 보여줘")["data"]["table"])
        # a how-to stays a document question, not the table
        self.assertNotIn("EVC 모드(EVC mode)", str(ask(svc, "클러스터 EVC 모드 설정 방법").get("headline")))

    def test_a_mode_key_is_on_and_a_summary_that_was_not_read_is_not_off(self):
        import types
        from vcenter_mcp.vim_client import _cluster_rows, _cluster_evc_column
        from vcenter_mcp.tools import evc_line
        summ = lambda key: types.SimpleNamespace(currentEVCModeKey=key)                      # noqa: E731
        rows = _cluster_rows([{"name": "a", "summary.numHosts": 2, "summary": summ("intel-cascadelake")},
                              {"name": "b", "summary.numHosts": 2, "summary": summ(None)},   # unset while EVC is off
                              # QA 595-1: the hosts were read but the summary object was not (a refused or dropped
                              # property). The first version said "off" here -- for a cluster whose EVC was on.
                              {"name": "c", "summary.numHosts": 2},
                              {"name": "d", "summary.numHosts": 2, "summary": types.SimpleNamespace()}])
        self.assertEqual([r["evc"] for r in rows], ["intel-cascadelake", "off", "", ""])
        self.assertEqual(evc_line(rows), "EVC 모드(EVC mode): a 켜짐(intel-cascadelake), b 꺼짐(off), "
                                         "c 읽지 못함(not read), d 읽지 못함(not read).")
        self.assertNotIn("evc", _cluster_evc_column(rows, "클러스터 목록")[0])
        self.assertIn("evc", _cluster_evc_column(rows, "클러스터 EVC 모드 알려줘")[0])
        many = _cluster_rows([{"name": f"c{i}", "summary.numHosts": 1, "summary": summ(None)} for i in range(8)])
        self.assertIn("외 2개(표 참조)", evc_line(many))

    def test_the_answer_reads_what_the_sweep_asked_for(self):
        # QA 595-2: with the EVC property deleted from the sweep every test still passed -- the stand-in never
        # looked at the requested properties. Here it answers only what is asked, and one cluster has EVC on.
        import types
        from vcenter_mcp.vim_client import FLEET_QUERIES
        clusters = next(q for q in FLEET_QUERIES if q.key == "clusters")
        self.assertIn("summary", clusters.properties)
        self.assertNotIn("summary.currentEVCModeKey", clusters.properties)                   # the subtype path is refused
        svc = demo_dryrun.build(cap=2800)
        inner = svc.vim.collect

        async def collect(kind, properties):
            rows = await inner(kind, properties)
            if kind == "ClusterComputeResource" and "summary" in properties:
                next(r for r in rows if r["name"] == "rainbow-cluster")["summary"] = types.SimpleNamespace(
                    currentEVCModeKey="intel-cascadelake")
            return [{k: v for k, v in r.items() if k.startswith("_") or k in properties} for r in rows]
        svc.vim.collect = collect
        out = ask(svc, "우리 클러스터에 evc모드 적용되어 있어?")
        self.assertTrue(out["headline"].startswith(
            "EVC 모드(EVC mode): mgmt-cluster 꺼짐(off), rainbow-cluster 켜짐(intel-cascadelake)."), out["headline"])
        self.assertIn("| on | on | intel-cascadelake | green |", out["data"]["table"])

        async def without_summary(kind, properties):                                         # the property was dropped
            return await collect(kind, [p for p in properties if p != "summary"])
        svc.vim.collect = without_summary
        out = ask(svc, "우리 클러스터에 evc모드 적용되어 있어?")
        self.assertIn("mgmt-cluster 읽지 못함(not read), rainbow-cluster 읽지 못함(not read)", out["headline"])
        self.assertNotIn("꺼짐", out["headline"])

    def test_a_missing_summary_leaves_blanks_not_zeros(self):
        from vcenter_mcp.vim_client import _cluster_rows
        rows = _cluster_rows([{"name": "c1", "summary.numHosts": 2}])
        self.assertEqual((rows[0]["hosts"], rows[0]["vms"], rows[0]["cpu_GHz"], rows[0]["drs"]), (2, "", "", ""))

    def test_vms_are_counted_through_the_hosts_not_a_summary_property(self):
        # `summary.usageSummary` raised InvalidProperty on the lab's vCenter 9.x (159, 2026-10-30): the
        # count comes from HostSystem.vm of the hosts whose parent is the cluster. A host read without
        # its vm list leaves the cell blank; a cluster with zero hosts is 0.
        from vcenter_mcp.vim_client import _cluster_rows
        from vcenter_mcp.vim_client import FLEET_QUERIES
        clusters = next(q for q in FLEET_QUERIES if q.key == "clusters")
        self.assertNotIn("summary.usageSummary", clusters.properties)
        # No `parent` in the join: its name is one round trip per host (QA B-1); the cluster's `host` list is used.
        self.assertEqual((clusters.join_kind_name, clusters.join_properties), ("HostSystem", ["name", "vm"]))
        self.assertIn("host", clusters.properties)
        ref = lambda m: types.SimpleNamespace(_moId=m)                                              # noqa: E731
        hosts = {"host-1": {"name": "a", "vm": [1, 2, 3]}, "host-2": {"name": "b", "vm": []}, "host-3": {"name": "c"}}
        rows = _cluster_rows([{"name": "c1", "_moid": "domain-c1", "host": [ref("host-1"), ref("host-2")], "summary.numHosts": 2},
                              {"name": "c2", "_moid": "domain-c2", "host": [ref("host-3")], "summary.numHosts": 1},
                              {"name": "c3", "_moid": "domain-c3", "host": [], "summary.numHosts": 0}], hosts)
        self.assertEqual([r["vms"] for r in rows], [3, "", 0])
        # The headline names the cluster whose VM count was not read instead of leaving it out of the sum (QA B-2).
        from vcenter_mcp.tools import physical_headline
        self.assertIn("VM 수를 읽지 못한 클러스터 1개(c2)", physical_headline("clusters", rows, ""))
