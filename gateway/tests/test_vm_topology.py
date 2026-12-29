"""A VM's topology in one reply: vCenter's half (NICs, port groups, NSX segment)
and NSX's half (segment -> Tier-1 -> Tier-0), joined in the gateway (2026-10-21).

159 lab: "ks-translate 와 연관된 개체와 topology 보여줘" came back as a chart the
agent drew itself, with placeholder boxes. The real products answer here --
vcenter_mcp's ToolService on the lab's SDK shapes (servers/vcenter-mcp/tests/
lab_vm_topology.py) and nsx_mcp's on the lab's gateways and segments
(servers/nsx-mcp/tests/lab_segments.py) -- mounted as plain tools behind the
gateway's middleware, so the contract between the two halves is the one the
products really keep. Tests may import product code; gateway src does not.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first (#659 G-33, R677-2)
from _caches import forget_tool_caches  # noqa: E402 - fastmcp's tool caches kept every lab built (#1118)
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
VC_TESTS = os.path.join(ROOT, "servers", "vcenter-mcp", "tests")
NSX_TESTS = os.path.join(ROOT, "servers", "nsx-mcp", "tests")
for p in (os.path.join(ROOT, "gateway", "src"), os.path.join(ROOT, "servers", "vcenter-mcp", "src"),
          os.path.join(ROOT, "servers", "nsx-mcp", "src"), os.path.join(ROOT, "servers", "vcf-logs-mcp", "src")):
    if p not in sys.path:
        sys.path.insert(0, p)
# vCenter's test helpers (lab_vm_topology, demo_dryrun) are found by name, so their directory goes LAST: at the
# front it holds a test_vm_topology.py of its own, and gateway names read after it found vCenter's (BACKLOG #104).
if VC_TESTS not in sys.path:
    sys.path.append(VC_TESTS)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Both products' test directories hold a demo_dryrun.py: vCenter's is imported
# by name (lab_vm_topology needs it), NSX's under another name.
from _hung import hang, waits                                                 # noqa: E402
import lab_vm_topology as vc_lab                                          # noqa: E402
NSX_DEMO = _load("nsx_demo_dryrun", os.path.join(NSX_TESTS, "demo_dryrun.py"))
NSX_LAB = _load("nsx_lab_segments", os.path.join(NSX_TESTS, "lab_segments.py"))

from brcm_mcp import vmtopo                                               # noqa: E402
from brcm_mcp.handover import make_middleware, pre_route                  # noqa: E402

CHART = re.compile(r"```mermaid\n(?:---\ntitle: .*?\n---\n)?(flowchart LR\n.*?)\n```", re.S)


class Lab:
    """vcenter_query / nsx_query / ops_query behind the handover middleware."""

    def __init__(self, cap=2800, nsx="lab", mode="mermaid", plain=False, vc_mode="ok", extra_segments=()):
        from fastmcp import FastMCP
        forget_tool_caches()  # fastmcp's tool caches kept every lab built (#1118, _caches.py)
        from vcenter_mcp.tools import slim_result as vc_slim
        from nsx_mcp.tools import slim_result as nsx_slim
        self.calls = []
        calls = self.calls
        vc_svc = vc_lab.build(cap=cap, mode=mode)
        self._saved = (list(NSX_DEMO.T0), list(NSX_DEMO.T1), list(NSX_DEMO.SEGMENTS))
        NSX_DEMO.T0[:], NSX_DEMO.T1[:], NSX_DEMO.SEGMENTS[:] = (NSX_LAB.LAB_T0, NSX_LAB.LAB_T1,
                                                               NSX_LAB.LAB_SEGMENTS + list(extra_segments))
        nsx_svc = NSX_DEMO.build(cap=2800)
        vc, nsx_server, ops = FastMCP("vc"), FastMCP("nsx"), FastMCP("ops")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter_query", request))
            if vc_mode == "hang":
                await hang()
            return vc_slim(await vc_svc.query(request=request, name=name, limit=15))

        @nsx_server.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            calls.append(("nsx_query", request))
            if nsx == "hang":
                await hang()
            if nsx == "down":
                raise RuntimeError("NSX Manager unreachable")
            return nsx_slim(await nsx_svc.query(request=request, name=name, limit=15))

        @ops.tool(name="ops_query")
        async def ops_query(request: str, name: str = ""):
            calls.append(("ops_query", request))
            return {"status": "ok", "ok": True, "reply": "Operations 관계도"}

        self.parent = FastMCP("brcm")
        mounted = {"vcenter_query", "ops_query"}
        for m in (vc, ops):
            self.parent.mount(m)
        if nsx in ("lab", "down", "hang"):
            self.parent.mount(nsx_server)
            mounted.add("nsx_query")
        if plain:
            from brcm_mcp.plain import make_plain_middleware
            self.parent.add_middleware(make_plain_middleware())
        self.parent.add_middleware(make_middleware(mounted))

    def close(self):
        NSX_DEMO.T0[:], NSX_DEMO.T1[:], NSX_DEMO.SEGMENTS[:] = self._saved

    def text(self, tool, request, **args):
        from fastmcp import Client

        async def _call():
            async with Client(self.parent) as client:
                result = await client.call_tool(tool, {"request": request, **args}, raise_on_error=False)
                return "".join(getattr(c, "text", "") for c in result.content)
        return asyncio.run(_call())

    def ask(self, tool, request, **args):
        return json.loads(self.text(tool, request, **args))


class LabCase(unittest.TestCase):
    cap = 2800

    def setUp(self):
        self._env = os.environ.get("VC_MAX_RESPONSE_CHARS")
        os.environ["VC_MAX_RESPONSE_CHARS"] = str(self.cap)

    def tearDown(self):
        if self._env is None:
            os.environ.pop("VC_MAX_RESPONSE_CHARS", None)
        else:
            os.environ["VC_MAX_RESPONSE_CHARS"] = self._env

    def lab(self, **kw):
        lab = Lab(cap=self.cap, **kw)
        self.addCleanup(lab.close)
        return lab


class TestTheWholePath(LabCase):

    def test_an_nsx_overlay_nic_reaches_its_tier1_and_tier0(self):
        lab = self.lab()
        out = lab.ask("vcenter_query", "sc-fill01 토폴로지")
        self.assertIn("NIC 1 → seg-test (NSX 오버레이 세그먼트, 192.168.202.1/24) → Tier-1 t1-vks-data → "
                      "Tier-0 ks-vcf9-external-gw", out["reply"])
        chart = CHART.search(out["reply"]).group(1).split("\n")
        for line in ("s1[NSX 세그먼트: seg-test · 오버레이 · 192.168.202.1/24]", "g11(Tier-1: t1-vks-data)",
                     "g01{{Tier-0: ks-vcf9-external-gw}}", "p1-->s1", "s1-->g11", "g11==>g01",
                     "class g11 t1", "class g01 t0"):
            self.assertIn(line, chart, line)
        # One NSX read for the one segment, and the "ask NSX" hint is gone from the line and `next`.
        self.assertEqual([c for c in lab.calls if c[0] == "nsx_query"],
                         [("nsx_query", "/infra/segments/seg-test 세그먼트의 Tier-1 Tier-0 경로 [segment-path]")])
        self.assertNotIn("NSX 에서:", out["reply"])
        self.assertNotIn("seg-test 세그먼트의 T1 T0 경로", out.get("next", []))
        self.assertLessEqual(vmtopo.wire_len(out), self.cap)

    def test_a_vlan_port_group_needs_no_nsx(self):
        lab = self.lab()
        out = lab.ask("vcenter_query", "ks-translate 와 연관된 개체와 topology 보여줘")
        self.assertIn("NIC 1 → 포트그룹 vCenter-Management-Network (vDS ks-mgmt-cl01-vds01, VLAN 111) — NSX 아님",
                      out["reply"])
        # The summary that stood under the chart is its title now (dev-A 2026-11-04).
        self.assertIn("ks-translate (켜짐) 구성도 -- 호스트 esx08.rainbow.lab · 클러스터 ks-mgmt-cl01 · 데이터스토어 vsanDatastore 』",
                      out["reply"])
        self.assertFalse([c for c in lab.calls if c[0] == "nsx_query"])

    def test_two_nics_one_each(self):
        out = self.lab().ask("vcenter_query", "sc-two01 은 어느 포트그룹, T1, T0 를 통해?")
        lines = [ln for ln in out["reply"].split("\n") if ln.startswith("NIC ")]
        self.assertEqual(lines, [
            "NIC 1 → 포트그룹 ks-mgmt-cl01-vds01-pg-vm-mgmt (vDS ks-mgmt-cl01-vds01, VLAN 1611) — NSX 아님",
            "NIC 2 → seg-test (NSX 오버레이 세그먼트, 192.168.202.1/24) → Tier-1 t1-vks-data → Tier-0 ks-vcf9-external-gw"])
        self.assertIn("s2-->g11", out["reply"])

    def test_a_segment_with_no_gateway_is_said_so(self):
        out = self.lab().ask("vcenter_query", "sc-iso01 토폴로지")
        self.assertIn("NIC 1 → seg-iso (NSX 오버레이 세그먼트, 10.99.0.1/24) — 게이트웨이에 연결되지 않음 (격리된 세그먼트)",
                      out["reply"])
        self.assertIn("s1[NSX 세그먼트: seg-iso · 오버레이 · 10.99.0.1/24 · 게이트웨이 없음]", out["reply"])
        self.assertNotIn("Tier-0:", out["reply"])

    def test_nsx_not_mounted_keeps_vcenters_half_and_says_why(self):
        lab = self.lab(nsx="none")
        out = lab.ask("vcenter_query", "sc-fill01 토폴로지")
        self.assertIn("NIC 1 → 포트그룹 seg-test (vDS ks-mgmt-cl01-vds02) → NSX 세그먼트 seg-test — "
                      + vmtopo.NOT_MOUNTED, out["reply"])
        self.assertNotIn("Tier-1:", out["reply"])
        self.assertNotIn("t1-vks-data", out["reply"])

    def test_a_failing_nsx_lookup_keeps_vcenters_half_and_says_so(self):
        lab = self.lab(nsx="down")
        out = lab.ask("vcenter_query", "sc-fill01 토폴로지")
        self.assertIn("NSX 세그먼트 seg-test — " + vmtopo.FAILED, out["reply"])
        self.assertNotIn("t1-vks-data", out["reply"])
        self.assertIn("```mermaid", out["reply"])
        # A failed lookup may work next time: the question to retry stays offered.
        self.assertIn("seg-test 세그먼트의 T1 T0 경로", out.get("next", []))

    def test_what_the_model_sees_is_the_reply_text(self):
        text = self.lab(plain=True).text("vcenter_query", "sc-fill01 토폴로지")
        self.assertTrue(text.startswith('```mermaid\n---\ntitle: "『 sc-fill01 (켜짐) 구성도 -- '), text[:60])
        self.assertIn("\nflowchart LR\n", text)
        self.assertIn("\n```\n※ 참고: 왼쪽에서 오른쪽으로 클러스터, 호스트, VM 순이고", text)
        self.assertIn("→ Tier-1 t1-vks-data → Tier-0 ks-vcf9-external-gw", text)
        self.assertNotIn("vm_topology", text)

    def test_text_mode_hangs_the_gateways_under_the_segment(self):
        out = self.lab(mode="text").ask("vcenter_query", "sc-two01 토폴로지")
        self.assertIn("      │  └─ 포트그룹: seg-test · vDS ks-mgmt-cl01-vds02\n"
                      "      │     └─ NSX 세그먼트: seg-test · 오버레이 · 192.168.202.1/24\n"
                      "      │        └─ Tier-1: t1-vks-data\n"
                      "      │           └─ Tier-0: ks-vcf9-external-gw\n", out["reply"])


class TestTheModelPickedAnotherTool(LabCase):

    def test_asked_of_operations_a_vm_is_drawn_by_vcenter(self):
        lab = self.lab()
        out = lab.ask("ops_query", "ks-translate 와 연관된 개체와 topology 보여줘")
        self.assertIn("NIC 1 → 포트그룹 vCenter-Management-Network", out["reply"])
        # A name check (inside the time limit), then the picture (A's review, low).
        self.assertEqual([c[1] for c in lab.calls],
                         ["ks-translate 와 연관된 개체와 topology 보여줘 [vm-topology-only]",
                          "ks-translate 와 연관된 개체와 topology 보여줘 [vm-topology]"])

    def test_asked_of_nsx_a_vm_path_is_drawn_by_vcenter_and_finished_by_nsx(self):
        lab = self.lab()
        out = lab.ask("nsx_query", "sc-fill01 은 어느 T1, T0 를 통해?")
        self.assertIn("→ Tier-1 t1-vks-data → Tier-0 ks-vcf9-external-gw", out["reply"])
        self.assertEqual([c[0] for c in lab.calls], ["vcenter_query", "vcenter_query", "nsx_query"])

    def test_a_name_that_is_no_vm_goes_on_to_the_relationship_chart(self):
        lab = self.lab()
        text = lab.text("ops_query", "ks-app-x01 관계 보여줘")
        self.assertIn("Operations 관계도", text)
        self.assertEqual([c[0] for c in lab.calls], ["vcenter_query", "ops_query"])
        lab.calls.clear()
        text = lab.text("vcenter_query", "ks-app-x01 관계 보여줘")
        self.assertIn("Operations 관계도", text)
        self.assertEqual([c[0] for c in lab.calls], ["vcenter_query", "ops_query"])

    def test_names_that_are_no_vm_are_not_asked_about(self):
        # QA on #43 (cost): clusters, datastores, FQDNs, IPs, Ops/NSX appliances go straight on.
        for q in ("ks-vsan-ds01 관계 보여줘", "ks-mgmt-cl01 관계 보여줘", "esx08.rainbow.lab 관계 보여줘",
                  "10.0.0.15 관계 보여줘", "ks-mgmt-cl01-vds01 관계 보여줘", "ks-vcf-ops01 관계 보여줘",
                  "ks-nsx9-mgr 관계 보여줘"):
            with self.subTest(q=q):
                lab = self.lab()
                lab.text("ops_query", q)
                self.assertEqual([c[0] for c in lab.calls], ["ops_query"])

    def test_nsx_keeps_its_own_objects(self):
        lab = self.lab()
        out = lab.ask("nsx_query", "seg-test 세그먼트의 Tier-1 Tier-0 경로")
        self.assertIn("Tier-1 t1-vks-data", out["headline"])
        self.assertEqual([c[0] for c in lab.calls], ["nsx_query"])


class TestRoutesThatStay(unittest.TestCase):
    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_correlate", "logs_incident"}

    def test_new_sentences_ask_vcenter_first(self):
        for src in ("ops_query", "nsx_query"):
            for q in ("ks-translate 토폴로지", "ks-translate 와 연관된 개체와 topology 보여줘", "sc-fill01 네트워크 경로",
                      "sc-fill01 은 어느 포트그룹, T1, T0 를 통해?", "show the network path of sc-fill01"):
                with self.subTest(src=src, q=q):
                    self.assertEqual(pre_route(src, q, {}, None, self.MOUNTED)[0], ("vcenter_query", "vm topology"))

    def test_asked_of_vcenter_it_answers_itself(self):
        for q in ("ks-translate 토폴로지", "sc-fill01 은 어느 포트그룹, T1, T0 를 통해?", "sc-fill01 네트워크 경로"):
            self.assertEqual(pre_route("vcenter_query", q, {}, None, self.MOUNTED), [], q)

    def test_vsphere_nsx_fleet_and_other_questions_are_unchanged(self):
        same = {("vcenter_query", "vSphere 구성도 그려줘"): [], ("nsx_query", "NSX 토폴로지 그려줘"): [],
                ("nsx_query", "seg-test 토폴로지"): [], ("nsx_query", "t1-vks-data 구성도"): [],
                ("nsx_query", "ks-vcf9-external-gw 토폴로지"): [],
                ("vcenter_query", "VCF 구성도 그려줘"): [("ops_query", "topology")],
                ("ops_query", "VCF 플릿 구성도 그려줘"): [],
                ("vcenter_query", "sc-fill01 은 어느 포트그룹에 붙어 있어?"): [],
                ("ops_query", "sc-fill01 CPU 추이 그래프 그려줘"): [],
                ("ops_query", "sc-fill01 로그 경로 어디야"): [],
                ("ops_query", "토폴로지 구성 방법"): []}
        for (src, q), want in same.items():
            with self.subTest(src=src, q=q):
                self.assertEqual(pre_route(src, q, {}, None, self.MOUNTED), want)

    def test_without_vcenter_nothing_is_probed(self):
        self.assertEqual(pre_route("ops_query", "ks-translate 토폴로지", {}, None, {"ops_query", "nsx_query"}), [])


class TestAnotherDomain(unittest.TestCase):

    def test_the_nsx_lookup_names_the_domain_the_picture_came_from(self):
        # fleet.py tags an answer from another VCF domain with "target"; NSX must be asked there too.
        asked = []

        async def lookup(request, name):
            asked.append(request)
            return {"segment_path": []}
        payload = {"reply": "x\n\nNIC 1 → 포트그룹 seg-a (vDS d) → NSX 세그먼트 seg-a — ask NSX", "target": "sddc-b/ks-wld01",
                   "vm_topology": {"vm": "x", "chart": "", "nsx": [{"nic": 1, "segment": "seg-a"}]}}
        out = asyncio.run(vmtopo.complete(payload, lookup, cap=5000))
        self.assertEqual(asked, ["sddc-b/ks-wld01 seg-a 세그먼트의 Tier-1 Tier-0 경로 [segment-path]"])
        self.assertIn(vmtopo.UNKNOWN, out["reply"])


def _with_vms(case, dvpgs, vms):
    """Add port groups and VMs to the vCenter lab for one test."""
    saved = (dict(vc_lab.DVPGS), dict(vc_lab.VMS))
    vc_lab.DVPGS.update(dvpgs)
    vc_lab.VMS.update(vms)

    def restore():
        vc_lab.DVPGS.clear(), vc_lab.DVPGS.update(saved[0])
        vc_lab.VMS.clear(), vc_lab.VMS.update(saved[1])
    case.addCleanup(restore)


def _seg(name, gw, subnet, **kw):
    out = {"id": name, "display_name": name, "transport_zone_path": NSX_LAB.OVERLAY_TZ, "admin_state": "UP",
           "path": f"/infra/segments/{name}", "subnets": [{"gateway_address": subnet}],
           "connectivity_path": gw}
    out.update(kw)
    return out


DUPS = [_seg("seg-dup", "/infra/tier-1s/t1-avi-mgmt", "10.70.0.1/24", id="seg-dup-a", path="/infra/segments/seg-dup-a"),
        _seg("seg-dup", "/infra/tier-1s/6c1f0e9a-uuid", "10.71.0.1/24", id="seg-dup-b", path="/infra/segments/seg-dup-b")]


class TestQaOn43(LabCase):
    """Independent QA on 19bf770: each finding reproduced."""

    def test_high1_two_segments_with_one_name_are_told_apart_by_vcenters_id(self):
        nic, dv, disk = vc_lab.nic, vc_lab.dv, vc_lab.DISK
        _with_vms(self, {"dvportgroup-34": ("seg-dup", "dvs-2", 0, "nsx", "/infra/segments/seg-dup-b")},
                  {"sc-dup01": ("vm-205", "host-9", "poweredOn", ["datastore-1"], [disk, nic(1, dv("dvportgroup-34"))])})
        out = self.lab(extra_segments=DUPS).ask("vcenter_query", "sc-dup01 토폴로지")
        self.assertIn("→ Tier-1 t1-vks-data → Tier-0 ks-vcf9-external-gw", out["reply"])
        self.assertNotIn("t1-avi-mgmt", out["reply"])

    def test_high1_a_shared_name_without_an_id_is_not_picked(self):
        # The lab fake gives an NSX port group a logical switch id NSX does not list: only the name is left.
        nic, dv, disk = vc_lab.nic, vc_lab.dv, vc_lab.DISK
        _with_vms(self, {"dvportgroup-34": ("seg-dup", "dvs-2", 0, "nsx", "")},
                  {"sc-dup01": ("vm-205", "host-9", "poweredOn", ["datastore-1"], [disk, nic(1, dv("dvportgroup-34"))])})
        out = self.lab(extra_segments=DUPS).ask("vcenter_query", "sc-dup01 토폴로지")
        self.assertIn(vmtopo.AMBIGUOUS, out["reply"])
        self.assertNotIn("Tier-1:", out["reply"])

    def test_review3_the_check_keeps_vcenters_exclusions(self):
        lab = self.lab()
        for src, q in (("ops_query", "sc-fill01 GPU 관계"), ("ops_query", "sc-fill01 IOPS 관계도"),
                       ("nsx_query", "ks-translate 의 T1 NAT 규칙"), ("nsx_query", "sc-fill01 T1 라우팅 테이블 보여줘")):
            with self.subTest(q=q):
                lab.calls.clear()
                out = lab.text(src, q)
                self.assertNotIn("vm_topology", out)
                self.assertNotIn(("vcenter_query", f"{q} [vm-topology]"), lab.calls)

    def test_high1_a_partial_name_is_not_the_segment(self):
        row = {"name": "seg-test", "match": "partial", "attached": "tier1", "tier1": "t1", "tier0": "t0"}
        self.assertEqual(vmtopo.path_row({"segment_path": [row]}, {"segment": "seg-te"}), ("unknown", None))

    def test_high2_a_discarded_check_does_not_move_the_chart_numbers(self):
        lab = self.lab()
        lab.ask("vcenter_query", "vSphere 구성도 그려줘")
        before = lab.ask("vcenter_query", "3번 구성도").get("headline")
        lab.ask("vcenter_query", "vSphere 구성도 그려줘")
        lab.text("ops_query", "ks-app-x01 관계 보여줘")          # asks vCenter first, not a VM
        self.assertIn(("vcenter_query", "ks-app-x01 관계 보여줘 [vm-topology-only]"), lab.calls)
        self.assertEqual(lab.ask("vcenter_query", "3번 구성도").get("headline"), before)

    def test_high2_the_check_runs_no_other_vcenter_route(self):
        svc = vc_lab.build()
        from vcenter_mcp.tools import slim_result
        out = slim_result(asyncio.run(svc.query(request="ks-mgmt-cl01 관계 보여줘 [vm-topology-only]",
                                                name="ks-mgmt-cl01")))
        self.assertEqual(out.get("error"), "not_a_vm")
        self.assertEqual([r[1] for r in svc.vim.reads], ["VirtualMachine"])   # the name sweep, nothing else

    def test_the_marker_is_the_same_in_both_copies(self):
        from brcm_mcp.handover import VM_PROBE_MARK
        from vcenter_mcp.vmtopology import PROBE_MARK
        from nsx_mcp.query import SEGMENT_PATH_MARK
        self.assertEqual(VM_PROBE_MARK, PROBE_MARK)
        self.assertEqual(vmtopo.SEGMENT_PATH_MARK, SEGMENT_PATH_MARK)

    def test_review2_a_project_segment_is_not_the_infra_one_of_the_same_name(self):
        # A's review #2: id /orgs/default/projects/p1/infra/segments/seg-test is not in /infra/segments,
        # where another "seg-test" lives on t1-vks-data -- that one must not be drawn.
        nic, dv, disk = vc_lab.nic, vc_lab.dv, vc_lab.DISK
        _with_vms(self, {"dvportgroup-39": ("seg-test", "dvs-2", 0, "nsx",
                                            "/orgs/default/projects/p1/infra/segments/seg-test")},
                  {"sc-proj01": ("vm-210", "host-9", "poweredOn", ["datastore-1"], [disk, nic(1, dv("dvportgroup-39"))])})
        lab = self.lab()
        out = lab.ask("vcenter_query", "sc-proj01 토폴로지")
        self.assertIn(vmtopo.UNKNOWN, out["reply"])
        self.assertNotIn("t1-vks-data", out["reply"])
        self.assertEqual(len([c for c in lab.calls if c[0] == "nsx_query"]), 1)      # no retry by name

    def test_review2_a_logical_switch_id_alone_may_still_be_found_by_name(self):
        payload = {"reply": "x\n\nNIC 1 → NSX 네트워크 seg-test (N-VDS) — ask", "vm_topology": {
            "vm": "x", "chart": "", "nsx": [{"nic": 1, "segment": "seg-test", "id": "", "ls": "ls-77", "kind": "opaque"}]}}
        asked = []

        async def lookup(request, name):
            asked.append(name)
            return {"segment_path": [] if name == "ls-77" else [
                {"name": "seg-test", "match": "name", "attached": "tier1", "tier1": "t1", "tier0": "t0",
                 "type": "overlay", "subnet": "", "vlan": ""}]}
        out = asyncio.run(vmtopo.complete(payload, lookup, cap=5000))
        self.assertEqual(asked, ["ls-77", "seg-test"])
        self.assertIn("→ Tier-1 t1 → Tier-0 t0", out["reply"])

    def test_med1_a_hung_vcenter_does_not_hold_an_operations_question(self):
        from brcm_mcp import handover
        saved = handover.VM_PROBE_TIMEOUT
        handover.VM_PROBE_TIMEOUT = 0.3   # the hung fake never answers, so expiring early is the path under test
        self.addCleanup(setattr, handover, "VM_PROBE_TIMEOUT", saved)
        lab = self.lab(vc_mode="hang")
        with waits() as waited:
            text = lab.text("ops_query", "ks-translate 와 연관된 개체와 topology 보여줘")
        self.assertIn("Operations 관계도", text)
        self.assertLess(waited.span, 5)

    def test_med3_one_lookup_per_segment_and_the_limit_said_as_a_limit(self):
        nic, dv, disk = vc_lab.nic, vc_lab.dv, vc_lab.DISK
        pgs = {f"dvportgroup-{k}": (f"seg-app{k}", "dvs-2", 0, "nsx", f"/infra/segments/seg-app{k}") for k in range(41, 47)}
        _with_vms(self, pgs, {
            "sc-six01": ("vm-301", "host-9", "poweredOn", ["datastore-1"],
                         [disk] + [nic(i, dv(f"dvportgroup-{40 + i}")) for i in range(1, 7)]),
            "sc-same01": ("vm-302", "host-9", "poweredOn", ["datastore-1"],
                          [disk, nic(1, dv("dvportgroup-21")), nic(2, dv("dvportgroup-21"))])})
        segs = [_seg(f"seg-app{k}", "/infra/tier-1s/t1-avi-mgmt", f"10.{k}.0.1/24") for k in range(41, 47)]
        os.environ["VC_MAX_RESPONSE_CHARS"] = "6000"
        lab = Lab(cap=6000, extra_segments=segs)
        self.addCleanup(lab.close)
        out = lab.ask("vcenter_query", "sc-six01 토폴로지")
        self.assertEqual(len([c for c in lab.calls if c[0] == "nsx_query"]), vmtopo.MAX_LOOKUPS)
        self.assertIn("한 번에 세그먼트 4개까지만 NSX 에 묻습니다", out["reply"])
        self.assertNotIn(vmtopo.FAILED, out["reply"])
        lab.calls.clear()
        out = lab.ask("vcenter_query", "sc-same01 토폴로지")
        self.assertEqual(len([c for c in lab.calls if c[0] == "nsx_query"]), 1)
        self.assertEqual(out["reply"].count("→ Tier-1 t1-vks-data"), 2)

    def test_med6_the_admins_own_words_reach_the_vm_picture(self):
        lab = self.lab()
        for q in ("ks-translate 어떤 포트그룹에 맵핑되어 있어?", "ks-translate topology", "ks-translate tier-1 tier-0 경로",
                  "ks-translate 어느 세그먼트에 붙어 있어?"):
            with self.subTest(q=q):
                out = lab.ask("vcenter_query", q)
                self.assertEqual(out.get("vm_topology", {}).get("vm"), "ks-translate", out.get("headline"))
        # ops200 #193 (159, 10-30): the model sent "어느 세그먼트에 붙어 있어?" to nsx_query, which answered
        # "no segment of that name" -- the VM probe must fire from there too.
        out = lab.ask("nsx_query", "ks-translate 어느 세그먼트에 붙어 있어?")
        self.assertEqual(out.get("vm_topology", {}).get("vm"), "ks-translate", out.get("headline"))

    def test_med7_group_tag_and_capacity_relations_stay_where_they_were(self):
        mounted = {"vcenter_query", "nsx_query", "ops_query"}
        for src, q in (("nsx_query", "ks-translate 그룹 관계"), ("nsx_query", "ks-translate 태그 관계"),
                       ("nsx_query", "ks-translate DFW 관계"), ("ops_query", "ks-translate 용량 관계")):
            with self.subTest(q=q):
                self.assertNotIn(("vcenter_query", "vm topology"), pre_route(src, q, {}, None, mounted))
        self.assertIn(("vcenter_query", "vm topology"),
                      pre_route("ops_query", "ks-translate 포트그룹 관계", {}, None, mounted))

    def test_low_a_suffixed_port_group_shows_nsxs_segment_name(self):
        nic, dv, disk = vc_lab.nic, vc_lab.dv, vc_lab.DISK
        _with_vms(self, {"dvportgroup-31": ("seg-test-6c1f0e9a", "dvs-2", 0, "nsx", "/infra/segments/seg-test")},
                  {"sc-sfx01": ("vm-202", "host-9", "poweredOn", ["datastore-1"], [disk, nic(1, dv("dvportgroup-31"))])})
        out = self.lab().ask("vcenter_query", "sc-sfx01 토폴로지")
        self.assertIn("NIC 1 → seg-test (NSX 오버레이 세그먼트, 192.168.202.1/24, 포트그룹 seg-test-6c1f0e9a) → "
                      "Tier-1 t1-vks-data", out["reply"])
        self.assertIn("s1[NSX 세그먼트: seg-test · ", out["reply"])

    def test_low_a_vlan_segment_keeps_its_vlan_when_nsx_is_down(self):
        nic, dv, disk = vc_lab.nic, vc_lab.dv, vc_lab.DISK
        _with_vms(self, {}, {"sc-avi01": ("vm-201", "host-9", "poweredOn", ["datastore-1"],
                                          [disk, nic(1, dv("dvportgroup-24"))])})
        out = self.lab(nsx="down").ask("vcenter_query", "sc-avi01 토폴로지")
        self.assertIn("NIC 1 → 포트그룹 seg-avi-data (vDS ks-mgmt-cl01-vds02, VLAN 130) → NSX 세그먼트 seg-avi-data — "
                      + vmtopo.FAILED, out["reply"])

    def test_low_a_vpc_subnet_is_not_said_missing_from_nsx(self):
        nic, dv, disk = vc_lab.nic, vc_lab.dv, vc_lab.DISK
        _with_vms(self, {"dvportgroup-38": ("vpc-sub1", "dvs-2", 0, "nsx",
                                            "/orgs/default/projects/p1/vpcs/v1/subnets/vpc-sub1")},
                  {"sc-vpc01": ("vm-209", "host-9", "poweredOn", ["datastore-1"], [disk, nic(1, dv("dvportgroup-38"))])})
        out = self.lab().ask("vcenter_query", "sc-vpc01 토폴로지")
        self.assertIn("프로젝트·VPC 서브넷일 수 있음", out["reply"])
        self.assertNotIn("NSX 에 이 세그먼트가 없", out["reply"])


class TestTheSegmentAVmIsOn(LabCase):
    def test_said_from_the_segment(self):
        # 159, 12-29: the route was right and vCenter, asked in the user's words, said "not_a_vm": NSX's "no such segment" stood.
        for q in ("sc-fill01 이 붙은 세그먼트 이름이랑 게이트웨이 IP", "sc-fill01 이 연결된 세그먼트는?", "sc-fill01이 붙은 세그먼트",
                  "sc-fill01이 붙은 세그먼트 이름이랑 게이트웨이 IP"):
            text = json.dumps(self.lab().ask("nsx_query", q), ensure_ascii=False)
            self.assertIn("seg-test", text, q)
            self.assertNotIn("세그먼트(은)는 없습니다", text, q)
        self.assertIn("없습니다", json.dumps(self.lab().ask("nsx_query", "no-such-vm 이 붙은 세그먼트"), ensure_ascii=False))


class TestQa2On43(LabCase):
    """Re-QA on 1ff5feb: the remaining findings."""

    def test_a_hung_nsx_costs_one_budget_not_one_per_segment(self):
        saved = vmtopo.LOOKUP_TIMEOUT
        # One budget against three, measured with room for a loaded runner: 0.4 s each with a 2.5 s bound was
        # decided by the runner's load, not by the code (#659 G-35, R665-2). Three budgets would be 3 x LIMIT.
        LIMIT = 1.5
        vmtopo.LOOKUP_TIMEOUT = LIMIT
        self.addCleanup(setattr, vmtopo, "LOOKUP_TIMEOUT", saved)
        nic, dv, disk = vc_lab.nic, vc_lab.dv, vc_lab.DISK
        pgs = {f"dvportgroup-{k}": (f"seg-app{k}", "dvs-2", 0, "nsx", f"/infra/segments/seg-app{k}") for k in (41, 42, 43)}
        _with_vms(self, pgs, {"sc-three01": ("vm-303", "host-9", "poweredOn", ["datastore-1"],
                                             [disk] + [nic(i, dv(f"dvportgroup-{40 + i}")) for i in (1, 2, 3)])})
        lab = self.lab(nsx="hang")
        with waits() as waited:                                # the wait alone: the whole answer took 3.5 s on a busy runner with one budget kept
            out = lab.ask("vcenter_query", "sc-three01 토폴로지")
        self.assertLess(waited.span, 2 * LIMIT)
        self.assertEqual(len([c for c in lab.calls if c[0] == "nsx_query"]), 1)
        self.assertEqual(out["reply"].count(vmtopo.SLOW), 3)

    def test_appliance_like_vm_names_get_the_picture_from_vcenter_query(self):
        nic, dv, disk = vc_lab.nic, vc_lab.dv, vc_lab.DISK
        vms = {name: (f"vm-4{i}", "host-8", "poweredOn", ["datastore-1"], [disk, nic(1, dv("dvportgroup-11"))])
               for i, name in enumerate(("app01.corp.local", "ks-vc01", "ks-ops-vm01", "ks-edge01", "db-cl01",
                                         "ks-vsan-witness01"))}
        _with_vms(self, {}, vms)
        lab = self.lab()
        for name in vms:
            with self.subTest(name=name):
                out = lab.ask("vcenter_query", f"{name} 관계 보여줘")
                self.assertEqual(out.get("vm_topology", {}).get("vm"), name)

    def test_from_operations_an_appliance_like_name_is_checked_once_vcenter_drew_it(self):
        from brcm_mcp import handover
        handover._KNOWN_VMS.clear()
        self.addCleanup(handover._KNOWN_VMS.clear)
        nic, dv, disk = vc_lab.nic, vc_lab.dv, vc_lab.DISK
        _with_vms(self, {}, {"ks-vc01": ("vm-410", "host-8", "poweredOn", ["datastore-1"],
                                         [disk, nic(1, dv("dvportgroup-11"))])})
        lab = self.lab()
        self.assertIn("Operations 관계도", lab.text("ops_query", "ks-vc01 관계 보여줘"))
        lab.ask("vcenter_query", "ks-vc01 토폴로지")
        lab.calls.clear()
        out = lab.ask("ops_query", "ks-vc01 관계 보여줘")
        self.assertEqual(out["vm_topology"]["vm"], "ks-vc01")
        self.assertEqual([c[0] for c in lab.calls], ["vcenter_query", "vcenter_query"])     # check, then draw

    def test_a_discarded_check_in_another_domain_is_not_where_paging_continues(self):
        import types
        from fastmcp import FastMCP
        from brcm_mcp.fleet import Account, Domain, Target, make_fleet_middleware
        wld_server = FastMCP("wld01")

        @wld_server.tool(name="vcenter_query")
        async def wld_query(request: str, name: str = ""):
            if "[vm-topology-only]" in request:
                return {"ok": True, "status": 200, "data": [], "error": "not_a_vm"}
            return {"ok": True, "status": 200, "reply": "wld01 답"}
        wld = Target(Domain("sddc-a.lab.test", "ks-wld01", vcenter=Account("wld01-vc.lab.test", "u", "p")),
                     servers={"vcenter": wld_server})
        router = make_fleet_middleware([wld])

        async def call(request):
            ctx = types.SimpleNamespace(message=types.SimpleNamespace(
                name="vcenter_query", arguments={"request": request, "name": "ks-app-x01"}))
            return await router.on_call_tool(ctx, call_next=None)
        asyncio.run(call("ks-wld01 의 관계 보여줘 [vm-topology-only]"))
        self.assertIsNone(router.last.get("vcenter"))
        asyncio.run(call("ks-wld01 의 VM 목록"))
        self.assertIs(router.last.get("vcenter"), wld)


class TestTheCap(LabCase):
    cap = 1500

    def test_the_merged_answer_keeps_vcenters_cap(self):
        for vm in ("sc-fill01", "sc-two01", "sc-wide01"):
            out = self.lab().ask("vcenter_query", f"{vm} 토폴로지")
            self.assertLessEqual(vmtopo.wire_len(out), self.cap, vm)
            self.assertIn("reply", out)

    def test_no_room_in_the_chart_puts_the_gateways_in_the_line_and_says_so(self):
        payload = {"reply": "```mermaid\nflowchart LR\nv1[VM: x]\nn1[NIC 1]\np1[포트그룹: seg-test]\ns1[NSX 세그먼트: seg-test]\n"
                            "v1-->n1\nn1-->p1\np1-->s1\n```\n\nx (켜짐) — 호스트 h\n\n"
                            "NIC 1 → 포트그룹 seg-test (vDS d) → NSX 세그먼트 seg-test — ask NSX",
                   "vm_topology": {"vm": "x", "chart": "mermaid", "nsx": [{"nic": 1, "segment": "seg-test"}]}}
        row = {"name": "seg-test", "type": "overlay", "subnet": "192.168.202.1/24", "vlan": "", "tier1": "t1-vks-data",
               "tier0": "ks-vcf9-external-gw", "attached": "tier1"}
        roomy = vmtopo.merge(payload, [(payload["vm_topology"]["nsx"][0], "ok", row, "")], cap=5000)
        self.assertIn("g11[Tier-1: t1-vks-data]", roomy["reply"])          # a plain chart stays plain
        tight = vmtopo.merge(payload, [(payload["vm_topology"]["nsx"][0], "ok", row, "")],
                             cap=vmtopo.wire_len(payload) + 40)
        self.assertNotIn("g11", tight["reply"])
        self.assertIn("→ Tier-1 t1-vks-data → Tier-0 ks-vcf9-external-gw", tight["reply"])
        self.assertIn(vmtopo.FOLDED, tight["reply"])


class TestFullestFitting(unittest.TestCase):
    """The ladder itself (review R615b-2): the cap tests of incident and issues always landed on the smallest
    reply once the chips were gone, so "the fullest reply that fits alone" was never pinned."""

    def setUp(self):
        from brcm_mcp import vmtopo
        self.v = vmtopo
        self.base, self.chips = {"tool": "t"}, ["chip " + "c" * 60]
        self.replies = ["a" * 400, "b" * 300, "c" * 280]

    def size(self, reply, chips=None):
        out = dict(self.base, reply=reply)
        if chips is not None:
            out["next"] = chips
        return self.v.wire_len(out)

    def test_without_chips_the_fullest_reply_that_fits_alone_goes_out_not_the_smallest(self):
        # The middle reply fits alone; no reply fits beside the chips.
        limit = self.size(self.replies[1])
        self.assertGreater(self.size(self.replies[2], self.chips), limit)
        out = self.v.fullest_fitting(self.base, iter(self.replies), self.chips, limit)
        self.assertEqual(out["reply"], self.replies[1])
        self.assertNotIn("next", out)

    def test_a_reply_exactly_at_the_cap_fits(self):
        limit = self.size(self.replies[0], self.chips)
        out = self.v.fullest_fitting(self.base, self.replies, self.chips, limit)
        self.assertEqual((out["reply"], out["next"]), (self.replies[0], self.chips))
        out = self.v.fullest_fitting(self.base, self.replies, self.chips, limit - 1)
        self.assertEqual(out["reply"], self.replies[1])

    def test_each_reply_is_composed_once_and_past_every_size_the_smallest_goes_without_chips(self):
        made = []

        def ladder():
            for r in self.replies:
                made.append(r)
                yield r
        out = self.v.fullest_fitting(self.base, ladder(), self.chips, 10)
        self.assertEqual(made, self.replies)
        self.assertEqual(out, dict(self.base, reply=self.replies[2]))
        self.assertEqual(self.chips, ["chip " + "c" * 60])


class TestFittingOrLast(unittest.TestCase):
    """The ladder of the infrastructure answers (infra's tables and lists, the versions table): the first shape
    within the cap, and past every shape the last one -- the smallest still answers, so it is never None."""

    def setUp(self):
        from brcm_mcp import vmtopo
        self.v = vmtopo
        self.shapes = [{"reply": "a" * 400, "next": ["chip"]}, {"reply": "b" * 300}, {"reply": "c" * 200}]

    def test_the_first_shape_within_the_cap_goes_out_and_exactly_at_the_cap_fits(self):
        limit = self.v.wire_len(self.shapes[1])
        self.assertIs(self.v.fitting_or_last(self.shapes, limit), self.shapes[1])
        self.assertIs(self.v.fitting_or_last(self.shapes, limit - 1), self.shapes[2])
        self.assertIs(self.v.fitting_or_last(self.shapes, 10 ** 6), self.shapes[0])

    def test_past_every_shape_the_last_one_goes_out_where_first_fitting_has_none(self):
        self.assertIs(self.v.fitting_or_last(self.shapes, 10), self.shapes[2])
        self.assertIsNone(self.v.first_fitting(self.shapes, 10))

    def test_the_shapes_after_the_one_that_fits_are_never_composed(self):
        made = []

        def ladder():
            for shape in self.shapes:
                made.append(shape)
                yield shape
        self.v.fitting_or_last(ladder(), self.v.wire_len(self.shapes[1]))
        self.assertEqual(made, self.shapes[:2])

    def test_with_no_shape_at_all_what_the_caller_gave_for_that_goes_out(self):
        self.assertIsNone(self.v.fitting_or_last([], 100))
        base = {"status": "ok"}
        self.assertIs(self.v.fitting_or_last(iter(()), 100, base), base)


if __name__ == "__main__":
    unittest.main()
