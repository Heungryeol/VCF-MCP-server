"""The infrastructure overview: the list of registered infrastructures, then one of them (infra.py).

"VMware 인프라 현황 보여줘" went to Operations' VCF fleet picture, which never shows a vSphere 7
vCenter kept beside VCF. The admin's rule (2026-11-14): an infrastructure is one VCF instance (named by
its SDDC Manager) or one legacy vCenter; with two or more the answer is a table of them, newest version
first, with the vCenters each holds and chips for the first four, and "<이름> 인프라 현황 보여줘" reads
that one alone (five tables). A kind or a version chooses too ("7버전 환경 보여줘") -- a name alone does
not. With one infrastructure the VMware sentence is not taken. "VCF 인프라 현황" stays Operations' picture. The vCenters here are vcenter_mcp's real ToolService on the demo shapes (as in
test_incident), mounted behind the gateway's middleware; the others are unmounted copies, as
fleet.build_targets makes them -- a virtual estate of any shape.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first (#659 G-33, R677-2)
from _caches import forget_tool_caches  # noqa: E402 - fastmcp's tool caches kept every lab built (#1118)
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_incident as TI                                                        # noqa: E402

from brcm_mcp import fleet, infra, infraver                                       # noqa: E402
from brcm_mcp import infrafleet                                                   # noqa: E402
from brcm_mcp.handover import make_middleware, pre_route                          # noqa: E402
from brcm_mcp.starter import STARTERS                                             # noqa: E402

VC_DEMO = TI.VC_DEMO
VMWARE = "VMware 인프라 현황 보여줘"
# One infrastructure is not a list: its tables are asked for by item, by its name or by its kind.
ITEMS = "VCF 인프라 항목별 현황 보여줘"
# The lab's SDDC Manager (fleet.py: Operations' "ks-sddc9-mgr").
SDDC = "ks-sddc9-mgr.rainbow.lab"
MOUNTED = {"vcenter_query", "ops_query"}
# Why "VCF 8" is none: there never was such a generation (re-QA 605-50).
NO_VCF_8 = "(VCF 에 8 세대는 없음 — vCenter 8.0 은 VCF 5.x)"
# What one infrastructure's answer asks each of its vCenters with vcenter_query: the overview and the alarms, and a
# legacy vCenter its topology too (infratopo, the admin 11-17).
TABLE_ASKS = sorted([infra.OVERVIEW_REQUEST, infra.ALARM_REQUEST])
LEGACY_ASKS = sorted(TABLE_ASKS + list(infra.infratopo.REQUESTS))
# "<이름> 인프라 토폴로지 보여줘": the three topology answers and the alarms its colours are read from.
CHIP_ASKS = sorted([infra.ALARM_REQUEST] + list(infra.infratopo.REQUESTS))


# The suite runs with the default: the fleet picture on. Until R716 a module-wide BRCM_INFRA_FLEET=off stood here,
# and under it none of the older tests could see what the default did to the sentences they hold -- R716-1 (the
# site without an SDDC Manager said "Operations 조회 실패" of an Operations nobody had asked) was in a Gateway([])
# test's output all along. A test that pins a VCF infrastructure's answer as main sent it (five tables, no picture,
# Operations not asked) now says so itself, with main_vcf_answer.
FLEET_OFF = {"BRCM_INFRA_FLEET": "off"}


def main_vcf_answer(test):
    """The switch's answer: what a VCF infrastructure's answer was before 11-17 14:10, held to main's bytes."""
    return mock.patch.dict(os.environ, FLEET_OFF)(test)


def vc_server(name="vc", down=False, version="9.0.1.0", cap=2800, svc=None):
    """vcenter_query and vcenter_server_info on the demo vCenter (or `svc`, a ToolService of another inventory), or a
    vCenter that does not answer. `calls` are the vcenter_query sentences it got, `info` counts its
    vcenter_server_info calls."""
    from fastmcp import FastMCP
    from vcenter_mcp.tools import slim_result
    svc = svc or VC_DEMO.build(cap)
    m = FastMCP(name)
    calls, info = [], []

    @m.tool(name="vcenter_query")
    async def vcenter_query(request: str, name: str = ""):
        calls.append(request)
        if down:
            raise RuntimeError("vCenter unreachable")
        return slim_result(await svc.query(request=request, name=name, limit=15))

    @m.tool(name="vcenter_server_info")
    async def vcenter_server_info():
        info.append(1)
        if down:
            raise RuntimeError("vCenter unreachable")
        return {"vcenter": {"host": f"{name}.lab", "authenticated": True,
                            "appliance": {"version": version, "build": "24957454"}}}
    m.calls, m.info = calls, info
    return m


def legacy_target(host="ks-vcs7.rainbow.lab", down=False, connected=True, version="7.0.3.01800", svc=None):
    dom = fleet.Domain(instance=fleet.LEGACY_INSTANCE, name=host.split(".")[0], kind=fleet.LEGACY_KIND,
                       vcenter=fleet.Account(host, "u", "p"))
    servers = {"vcenter": vc_server("legacy", down=down, version=version, svc=svc)} if connected else {}
    return fleet.Target(dom, servers=servers)


def vcf_target(host="ks-wld01-vc01.rainbow.lab", name="ks-wld01", instance="sddc-a.lab", version="9.0.1.0", down=False):
    dom = fleet.Domain(instance=instance, name=name, kind="VI", vcenter=fleet.Account(host, "u", "p"))
    return fleet.Target(dom, servers={"vcenter": vc_server("wld", version=version, down=down)})


def primary_target(host, name="ks-m01", instance="sddc-a.lab"):
    """The fleet domain the mounted vCenter (VC_HOST) matched: no copy, the mounted product answers."""
    return fleet.Target(fleet.Domain(instance=instance, name=name, kind="MANAGEMENT",
                                     vcenter=fleet.Account(host, "u", "p")), primary=True)


class Gateway:
    """The mounted vCenter and a stand-in ops_query behind the hand-over middleware."""

    def __init__(self, targets=(), mounted_vc=True, version="9.0.1.0", down=False):
        from fastmcp import FastMCP
        forget_tool_caches()  # fastmcp's tool caches kept every gateway built (#1118, _caches.py)
        self.parent = FastMCP("brcm")
        self.ops_calls = []
        ops = FastMCP("ops")
        calls = self.ops_calls

        @ops.tool(name="ops_query")
        async def ops_query(request: str, name: str = ""):
            calls.append(request)
            return {"ok": True, "reply": "Operations VCF fleet picture"}
        tools = {"ops_query"}
        if mounted_vc:
            self.vc = vc_server("primary", version=version, down=down)
            self.parent.mount(self.vc)
            tools.add("vcenter_query")
        self.parent.mount(ops)
        self.parent.add_middleware(make_middleware(tools))
        infra.configure(list(targets))

    def ask(self, tool, request, **more):
        from fastmcp import Client

        async def _call():
            async with Client(self.parent) as client:
                result = await client.call_tool(tool, dict(more, request=request), raise_on_error=False)
                return json.loads("".join(getattr(c, "text", "") for c in result.content))
        return asyncio.run(_call())


def route(tool, request, args=None):
    return (pre_route(tool, request, args or {}, None, MOUNTED) or [("",)])[0][0]


def table(reply):
    """The cells of every table row of a reply, header and rule lines left out."""
    out = []
    for ln in reply.split("\n"):
        if ln.startswith("| ") and not ln.startswith("| 종류") and not ln.startswith("| 구분"):
            out.append([c.strip() for c in ln.strip("|").split("|")])
    return out


LAB_ENV = {"VC_HOST": "ks-vcs9-mgmt.rainbow.lab", "OPS_HOST": "ks-ops.rainbow.lab", "API_HOST": "",
           "BRCM_PRIMARY_PLATFORM": "vcf", "BRCM_INFRA_CHARS": "2800"}
# These tests pin what the overview and the stand-in products answer; the line that says which infrastructure an
# answer is from (infraline.py) is test_infra_line's, and is off here.
LAB_ENV["BRCM_INFRA_LINE"] = "off"


class TestReadingTheVcentersAnswers(unittest.TestCase):
    """The readers take the counts the vCenter product wrote itself, from the lean answer (no `counts`)."""

    def setUp(self):
        from vcenter_mcp.tools import slim_result
        self.svc = VC_DEMO.build(2800)
        self.slim = slim_result

    def answer(self, request):
        return self.slim(asyncio.run(self.svc.query(request=request, name="", limit=15)))

    def test_the_overview_gives_every_count_and_the_free_space(self):
        got = infra.read_overview(self.answer(infra.OVERVIEW_REQUEST))
        self.assertEqual({k: got[k] for k in ("vms", "on", "off", "datacenters", "clusters", "hosts", "datastores")},
                         {"vms": 188, "on": 125, "off": 63, "datacenters": 1, "clusters": 2, "hosts": 4, "datastores": 6})
        self.assertEqual((got["capacity_gb"], got["free_gb"], got["free_pct"]), (89423.0, 23608.0, 26.4))
        self.assertFalse(got["floor"])

    def test_the_alarm_counts_are_the_headlines_and_the_top_one_is_red(self):
        got = infra.read_alarms(self.answer(infra.ALARM_REQUEST))
        self.assertEqual((got["red"], got["yellow"]), (1, 1))
        self.assertEqual(got["top"], "Host connection and power state (esx11.rainbow.lab)")

    def test_another_answer_is_not_read_as_the_overview(self):
        self.assertIn("error", infra.read_overview(self.answer("VM 목록 보여줘")))
        self.assertIn("error", infra.read_alarms(self.answer("VM 목록 보여줘")))

    def test_a_truncated_collection_makes_the_counts_a_floor(self):
        out = self.answer(infra.OVERVIEW_REQUEST)
        out["note"] = "These lists came back truncated, so their counts are a floor, not a total: /api/vcenter/vm."
        self.assertTrue(infra.read_overview(out)["floor"])

    def test_no_alarm_is_zero_not_unread(self):
        got = infra.read_alarms({"headline": "vCenter 에 트리거된 알람이 없습니다 (vCenter 의 triggeredAlarmState 를 읽음).",
                                 "used": {"source": "vsphere-sdk"}})
        self.assertEqual(got, {"red": 0, "yellow": 0, "top": ""})

    def test_the_version_and_a_failed_login(self):
        self.assertEqual(infra.read_info({"vcenter": {"authenticated": True,
                                                      "appliance": {"version": "7.0.3", "build": "1"}}}),
                         {"version": "7.0.3 (1)", "connected": True, "release": "7.0.3"})
        self.assertFalse(infra.read_info({"vcenter": {"authenticated": False, "error": "401"}})["connected"])


class TestWhichSentences(unittest.TestCase):
    """The shapes that are taken and nothing else: every word of the sentence must be one the overview knows.
    What picks an infrastructure is a sentence any site can say (a kind, a version), not a name alone."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, LAB_ENV)
        self.env.start()
        infra.configure([legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400"), legacy_target()])

    def tearDown(self):
        infra.configure([])
        self.env.stop()

    def refused(self, q):
        self.assertEqual(infra.asks_for_infra(q), "", q)
        for tool in ("ops_query", "vcenter_query"):
            self.assertNotEqual(route(tool, q), infra.ROUTE, q)

    def taken(self, q, scope):
        self.assertEqual(infra.asks_for_infra(q), scope, q)
        for tool in ("ops_query", "vcenter_query"):
            self.assertEqual(route(tool, q), infra.ROUTE, q)

    def test_a_vmware_word_an_estate_word_and_an_overview_word_is_every_infrastructure(self):
        for q in (VMWARE, "VMware 인프라 현황 알려줘", "레거시 포함 인프라 현황 요약해줘",
                  "내 VMware 인프라 현황 보여줘", "VMware 환경 현황 요약해줘", "현재 VMware 인프라 현황을 정리해줘",
                  "show me the VMware infrastructure overview"):
            self.taken(q, "all")

    def test_re_qa_605_31_the_list_by_its_name_and_the_filler_words(self):
        for q in ("VMware 인프라 목록 보여줘", "등록된 인프라 목록 보여줘", "인프라 리스트 보여줘",
                  "VMware 인프라 현황 다시 보여줘", "VMware 인프라 현황 표로 보여줘", "VMware 인프라 현황 자세히 보여줘",
                  "VMware 인프라 현황 어때"):
            self.taken(q, "all")
        # A subject's list is the subject's.
        for q in ("VM 목록 보여줘", "호스트 목록 보여줘", "인프라 VM 목록 보여줘", "VMware 인프라 호스트 목록",
                  "vCenter 목록 보여줘", "VCF 인프라 목록 보여줘"):
            self.refused(q)

    def test_with_one_infrastructure_the_vmware_sentence_keeps_the_answer_it_had(self):
        # The admin (11-14): a single VCF site's "VMware 인프라 현황" is Operations' fleet picture, as on main.
        infra.configure([])
        for q in (VMWARE, "VMware 환경 현황 요약해줘", "VMware 인프라 목록 보여줘", "인프라 리스트 보여줘"):
            self.refused(q)
        self.assertEqual(pre_route("ops_query", VMWARE, {}, None, MOUNTED), [])
        # What chooses that one, or asks for the tables by item, is still answered.
        self.taken("VCF 인프라 항목별 현황 보여줘", "vcf")
        self.taken("VMware 인프라 항목별로 보여줘", "all")
        self.taken("ks-ops 인프라 현황 보여줘", "one")
        self.taken("VCF 환경만 보여줘", "kind")
        self.taken("9버전 환경 보여줘", "kind")

    def test_two_infrastructures_are_a_list_with_no_legacy_at_all(self):
        infra.configure([primary_target("ks-vcs9-mgmt.rainbow.lab"),
                         vcf_target("ks-b-m01-vc.rainbow.lab", "ks-b-m01", "sddc-b.lab")])
        self.assertFalse(infra.has_legacy())
        self.taken(VMWARE, "all")

    def test_brcm_infra_off_leaves_every_sentence_where_it_was(self):
        with mock.patch.dict(os.environ, {"BRCM_INFRA": "off"}):
            for q in (VMWARE, "7버전 환경 보여줘", "ks-vcs7 인프라 현황 보여줘"):
                self.assertEqual(pre_route("ops_query", q, {}, None, MOUNTED), [], q)

    def test_plain_vcf_overview_stays_operations_fleet_picture(self):
        for q in ("VCF 인프라 전체 현황 정보 상세 요약해봐", "VMware Cloud Foundation 현황", "VCF 현황", "VCF 환경 보여줘"):
            self.refused(q)
        # "VCF 인프라 현황" itself is Operations' alone only with the switch off (test_vcf_infra_overview_is_the_vcf_answer).
        with mock.patch.dict(os.environ, FLEET_OFF):
            for q in ("VCF 인프라 현황 보여줘", "VCF 환경 현황 보여줘", "VCF 인프라 전체 현황", "VCF infrastructure overview"):
                self.refused(q)

    def test_vcf_infra_overview_is_the_vcf_answer(self):
        """11-17 14:14: the sentence that was Operations' fleet answer is the VCF infrastructure's answer under that
        picture. The six after the first four are the ones the R716 corpus found taking it too -- the same question
        in other words, so meant."""
        for q in ("VCF 인프라 현황 보여줘", "VCF 인프라 현황요약해줘", "VCF 환경 현황 보여줘", "VCF 인프라 개요",
                  "VCF 인프라 전체 현황", "VCF 인프라 현황 어때", "VCF 인프라의 현황을 요약해줘", "VCF infrastructure overview",
                  "VCF 인프라 summary", "VCF 환경 overview"):
            self.taken(q, infra.FLEET)
        # A word more is another question, and it keeps the answer it had: a list, a kind, a version, a state, a
        # picture, an inventory -- none of them is this answer (the guards of ask(), R716 mutants a and b).
        for q, scope in (("VCF 인프라 목록 요약", ""), ("VCF 인프라 목록 현황", ""), ("VCF 인프라 상태 요약", ""),
                         ("VCF 인프라 현황 한눈에", ""), ("VCF 인프라 인벤토리 요약", ""), ("VCF 인프라 status summary", ""),
                         ("VCF 인프라 전체 현황 정보 상세 요약해봐", ""), ("VCF 인프라 구성도 보여줘", ""),
                         ("vSphere 인프라 현황 요약", "kind"), ("VCF 9 인프라 현황", "kind"), ("VCF 환경만 현황 요약", "kind"),
                         ("vCenter 8 VCF 환경 현황", "kind"), ("VCF 인프라 항목별 현황", "vcf"), (VMWARE, "all")):
            self.assertEqual(infra.asks_for_infra(q), scope, q)
            self.assertNotEqual(infra.asks_for_infra(q), infra.FLEET, q)
        # Only where a VCF infrastructure is registered: with legacy vCenters alone it is Operations' own, as on main.
        with mock.patch.dict(os.environ, {"BRCM_PRIMARY_PLATFORM": "legacy"}):
            self.refused("VCF 인프라 현황 보여줘")

    def test_item_by_item_is_this_view(self):
        for q, scope in (("VCF 인프라 항목별 현황 보여줘", "vcf"), ("인프라 현황 항목별로 정리해줘", "vcf"),
                         ("VMware 인프라 항목별로 보여줘", "all"),
                         # Re-QA 605-18: no estate word needed beside VCF.
                         ("VCF 항목별 현황", "vcf"), ("VCF 현황 항목별로 보여줘", "vcf"),
                         # Re-QA 605-15: the tables named as one separated list are still the overview.
                         ("VMware 인프라 현황을 호스트·VM·스토리지 항목별로 보여줘", "all"),
                         ("VMware 인프라 현황 — vCenter, 클러스터, 호스트, VM 항목별로", "all"),
                         ("VMware 인프라 호스트와 VM 및 알람 항목별 현황", "all"),
                         ("VCF 인프라 호스트 항목별 현황", "vcf")):
            self.taken(q, scope)

    def test_an_infrastructures_name_an_estate_word_and_an_overview_word_is_that_infrastructure(self):
        for q in ("ks-vcs7.rainbow.lab 인프라 현황 보여줘", "ks-vcs7 인프라 현황 보여줘", "KS-VCS7 환경 현황 요약",
                  "ks-ops.rainbow.lab 인프라 현황 보여줘", "ks-ops 환경 현황", "ks-vcs8 인프라 현황을 알려줘",
                  "ks-vcs7 vSphere 인프라 항목별 현황"):
            self.taken(q, "one")
        self.assertEqual([i.name for i in infra.ask("ks-vcs8 환경 현황 요약")[1]], ["ks-vcs8.rainbow.lab"])

    def test_re_qa_605_26_a_name_alone_is_not_an_infrastructure(self):
        # An Operations appliance or a VCSA is usually a VM of the same name: "<이름> 현황 보여줘" is not this
        # module's sentence unless it says 인프라/환경. The admin's decision (11-17): for a fleet target's name the
        # hand-over asks whether such a VM exists and only then gives this module's answer (test_legacy_targets
        # TestTheAdminsDecision1117) -- the overview itself still does not take the sentence.
        for q in ("ks-vcs7 현황 보여줘", "ks-ops 현황", "ks-ops 요약", "ks-ops 현황 보여줘", "ks-vcs8의 현황을 알려줘",
                  "ks-vcs7 상태 보여줘", "ks-vcs7 VM 현황", "ks-ops.rainbow.lab 현황 보여줘"):
            self.refused(q)

    KINDS = (("vSphere 7 환경 현황 보여줘", "vSphere 7.x"), ("7버전 환경 보여줘", "7.x"), ("7.0 환경 보여줘", "7.0"),
             ("vSphere 8.0 인프라 현황", "vSphere 8.0"), ("8버전 인프라 보여줘", "8.x"),
             ("VCF 9 환경 현황 보여줘", "VCF 9.x"), ("9.x 환경 보여줘", "9.x"), ("VCF 환경만 보여줘", "VCF"),
             ("vSphere 환경 현황", "vSphere"), ("vSphere 환경 보여줘", "vSphere"), ("vSphere 인프라 보여줘", "vSphere"),
             ("레거시 환경 현황 보여줘", "vSphere"), ("레거시 인프라 현황 보여줘", "vSphere"),
             ("vSphere 전체 인프라 현황", "vSphere"), ("VMware 7버전 환경 보여줘", "7.x"), ("8.0.3 환경 보여줘", "8.0"),
             # The by-kind line's own sentences.
             ("VCF 9.x 환경 보여줘", "VCF 9.x"), ("vSphere 8.0 환경 보여줘", "vSphere 8.0"),
             ("vSphere 7.0 환경 보여줘", "vSphere 7.0"))

    def test_a_kind_or_a_version_with_an_estate_word_chooses_by_kind(self):
        for q, label in self.KINDS:
            self.taken(q, "kind")
            self.assertEqual(infra.pick_of(q).label, label, q)

    def test_a_version_without_an_estate_word_or_with_a_subject_is_not_taken(self):
        for q in ("7버전 호스트 보여줘", "vSphere 7 VM 목록", "7버전 보여줘", "vSphere 7 환경 호스트 현황",
                  "8.0 환경 업그레이드 방법", "9.x 환경 VM 목록 보여줘", "VCF 9 현황", "vSphere 8 호스트 전체 현황",
                  "최근 7일 환경 현황", "esx11 환경 보여줘", "VCF vSphere 환경만 보여줘", "vSphere 보여줘", "vSphere 현황", "vSphere 환경", "레거시 환경"):
            self.refused(q)

    def test_a_number_beside_vcf_is_the_vcf_generation(self):
        # The admin (11-14): "VCF 5 환경" is the instances on vCenter 8, not a vCenter 5.
        for q, label in (("VCF 5 환경 보여줘", "VCF 5.x"), ("VCF 5.2 환경 현황 보여줘", "VCF 5.x"), ("VCF 4 환경 보여줘", "VCF 4.x"),
                         ("VCF 5.x 환경 보여줘", "VCF 5.x"), ("VCF 9.1 환경 보여줘", "VCF 9.1"), ("VCF 8 환경 보여줘", "VCF 8.x"),
                         ("5버전 환경 보여줘", "5.x"), ("8.0 환경 보여줘", "8.0")):
            self.taken(q, "kind")
            self.assertEqual(infra.pick_of(q).label, label, q)
        self.assertEqual([infra.pick_of(q).by for q in ("VCF 5 환경 보여줘", "8버전 환경 보여줘", "vSphere 8 환경 현황")],
                         ["vcf", "", "vcenter"])

    def test_re_qa_605_41_a_vcenter_version_and_an_update_choose_a_kind(self):
        for q, label, update in (("vCenter 7 환경 보여줘", "vCenter 7.x", ""), ("vCenter 8.0 환경 현황", "vCenter 8.0", ""),
                                 ("vSphere 8.0 U3 환경 보여줘", "vSphere 8.0", "U3"), ("vSphere 8.0u3 환경 현황", "vSphere 8.0", "U3"),
                                 ("vSphere 7.0 Update 3 환경 보여줘", "vSphere 7.0", "U3")):
            self.taken(q, "kind")
            pick = infra.pick_of(q)
            self.assertEqual((pick.label, pick.update), (label, update), q)
        # Left as they were (the admin): a question, two versions at once, no kind at all.
        for q in ("7버전 환경 있어?", "7버전과 8버전 환경 보여줘", "인프라 현황 보여줘", "vSphere 7, 8 환경 보여줘"):
            self.refused(q)

    def test_a_kind_sentence_about_something_else_is_not_taken(self):
        # Each widening so far took another subject's sentences: these stay where they were.
        for q in ("VCF 5 업그레이드 환경 준비", "vCenter 7 환경 변수 설정", "VCF 5.2 환경 알려진 이슈", "VCF 5 환경 구성도",
                  "VCF 4 환경 인증서 현황", "vCenter 7 환경 VM 목록", "vCenter 8.0 버전 호환성", "vCenter 7 호스트 보여줘",
                  "vCenter 환경 보여줘", "vCenter 7 보여줘", "vSphere 8.0 U3 환경 업그레이드 방법", "vSphere 8.0 U3 릴리스 노트",
                  "7.0 U3 에서 8.0 U3 업그레이드 경로", "8.0 U3 환경 알려진 이슈", "VCF 5.2 환경 BOM", "VCF 5 현황",
                  "vCenter 7 환경 알람 현황", "vCenter 8 인프라 백업 현황", "U3 환경 보여줘", "vCenter 01 서버 환경 보여줘",
                  "VCF 9 환경 구성도", "9.1 환경 알려진 이슈", "NSX 4 환경 현황", "11/14 인프라 현황", "3개 환경 현황",
                  "ESXi 7.0 환경 호스트 목록", "vSphere 8 업그레이드 환경 준비", "8버전 환경 VM 몇 대야"):
            self.refused(q)

    def test_re_qa_605_40_an_address_is_not_a_version(self):
        for q in ("10.20.30.7 환경 현황 보여줘", "192.168.201.159 환경 현황", "10.20.30.7 인프라 현황", "8.0.3.00400 환경 보여줘"):
            self.refused(q)
            self.assertIsNone(infra.pick_of(q), q)
        self.assertEqual(infra.pick_of("8.0.3 환경 보여줘").label, "8.0")

    def test_re_qa_605_46_a_number_and_a_version_word_apart_are_not_a_version(self):
        # "환경" taken away left "8 버전": the question about a version was answered as the kind "8버전". Since 11-18
        # it is the versions of that kind (infraver.py) -- still never the kind's overview.
        for q in ("vCenter 8 환경 버전 알려줘", "VCF 9 환경 버전 알려줘", "vSphere 8 환경 버전 보여줘", "9 환경 버전",
                  "7 인프라 버전 현황", "vSphere 8 환경 version 보여줘"):
            self.taken(q, infra.VERSIONS)
        for q, label in (("7버전 환경 보여줘", "7.x"), ("8 버전 환경 보여줘", "8.x"), ("환경 8 버전 보여줘", "8.x"),
                         ("vCenter 8 버전 환경 보여줘", "vCenter 8.x"), ("VCF9 환경 현황", "VCF 9.x")):
            self.taken(q, "kind")
            self.assertEqual(infra.pick_of(q).label, label, q)

    def test_the_version_word_before_the_number_is_a_version(self):
        # 159 (11-18): "버전8 환경보여줘" left "버전" over and was answered with Operations' alert list.
        for q, label in (("버전8 환경보여줘", "8.x"), ("버전 8 환경 보여줘", "8.x"), ("8버전 환경보여줘", "8.x"),
                         ("버전8.0 환경 보여줘", "8.0"), ("버전 7 인프라 현황", "7.x"), ("version 8 환경 보여줘", "8.x"), ("version8 환경 보여줘", "8.x"),
                         ("vSphere 버전8 환경 보여줘", "vSphere 8.x"), ("vCenter 버전 8 환경 보여줘", "vCenter 8.x"),
                         ("VCF 버전9 환경 보여줘", "VCF 9.x")):
            self.taken(q, "kind")
            self.assertEqual(infra.pick_of(q).label, label, q)
        # Still not a version: the word apart from the number, a second version, a subject, an address.
        self.taken("버전 8 환경 버전 알려줘", infra.VERSIONS)
        for q in ("버전8과 버전7 환경 보여줘", "버전8 호스트 보여줘", "버전 8.0.3.004 환경",
                  "구버전 8 환경 보여줘", "하드웨어 버전 8 VM 목록", "esx08 환경 보여줘", "ks-vcs7 환경 보여줘",
                  "버전 환경 보여줘", "버전 알려줘", "버전8 환경 VM 몇 대야"):
            self.refused(q)

    def test_re_qa_605_49_a_number_no_major_version_is_is_not_a_kind(self):
        for q in ("0 환경 보여줘", "1 환경", "2 환경", "99 환경", "vCenter 80 환경 보여줘", "1 환경 보여줘", "2버전 환경 보여줘",
                  "11 환경 현황", "VCF 2 환경 보여줘", "vSphere 12 환경 보여줘", "0.9 환경 보여줘"):
            self.refused(q)
            self.assertIsNone(infra._words(q, []).version, q)
        # A major version there was is still asked of every vCenter, and answered "none" when none is.
        for q, label in (("6버전 환경 보여줘", "6.x"), ("3버전 환경", "3.x"), ("10버전 환경 보여줘", "10.x")):
            self.taken(q, "kind")
            self.assertEqual(infra.pick_of(q).label, label, q)

    def test_re_qa_605_47_the_third_part_said_is_kept_to_be_said_back(self):
        for q, patch in (("8.0.1 환경 보여줘", "8.0.1"), ("9.1.0 환경 현황", "9.1.0"), ("8.0 환경 보여줘", ""),
                         ("8.0.x 환경 보여줘", ""), ("8.x.1 환경 보여줘", ""), ("8버전 환경 보여줘", "")):
            self.taken(q, "kind")
            self.assertEqual(infra.pick_of(q).patch, patch, q)

    def test_re_qa_605_39_a_name_that_repeats_the_sentences_kind_is_no_object(self):
        # The model filled `name` from the sentence: "7버전 환경 보여줘" with name "7버전" fell back to main's answer.
        for q, name, scope in (("7버전 환경 보여줘", "7버전", "kind"), ("7버전 환경 보여줘", "7", "kind"),
                               (VMWARE, "VMware", "all"), (VMWARE, "VMware 인프라", "all"), ("VCF 9 환경 현황 보여줘", "VCF 9", "kind"),
                               ("VCF 환경만 보여줘", "VCF", "kind"), ("vSphere 8.0 인프라 현황", "vSphere 8.0", "kind"),
                               ("vSphere 환경 현황", "vSphere", "kind"), ("VMware 인프라 목록 보여줘", "vmware", "all"),
                               ("VCF 인프라 항목별 현황", "VCF", "vcf")):
            self.assertEqual(infra.asks_for_infra(q, name), scope, (q, name))
            for tool in ("ops_query", "vcenter_query"):
                self.assertEqual(route(tool, q, {"name": name}), infra.ROUTE, (q, name))
        # A name that is an object, or says another kind than the sentence, still refuses.
        for q, name in (("7버전 환경 보여줘", "8버전"), ("7버전 환경 보여줘", "esx11"), (VMWARE, "VCF"), ("7버전 환경 보여줘", "ks-vcs8"),
                        ("VCF 현황", "VCF"), ("7버전 호스트 보여줘", "7버전"), ("인프라 현황 보여줘", "인프라"),
                        (VMWARE, "sc-fill01"), ("vSphere 환경 현황", "vSphere 클러스터")):
            self.assertNotEqual(route("ops_query", q, {"name": name}), infra.ROUTE, (q, name))
        # "VCF 인프라 현황" with the kind word repeated as the name: the sentence alone, which is the VCF answer
        # since 11-17 and Operations' own with the switch off.
        self.assertEqual(infra.asks_for_infra("VCF 인프라 현황 보여줘", "VCF"), infra.FLEET)
        with mock.patch.dict(os.environ, FLEET_OFF):
            self.assertNotEqual(route("ops_query", "VCF 인프라 현황 보여줘", {"name": "VCF"}), infra.ROUTE)

    def test_a_digit_of_a_name_is_not_a_version(self):
        self.assertIsNone(infra.pick_of("ks-vcs7 인프라 현황 보여줘"))
        self.assertEqual(infra.ask("ks-vcs7 인프라 현황 보여줘")[0], "one")

    def test_a_name_with_another_subject_keeps_its_own_answer(self):
        # "ks-vcs7 VM 목록 보여줘" is the fleet router's, as before; a name is not a licence.
        for q in ("ks-vcs7 VM 목록 보여줘", "ks-vcs7 호스트 현황 보여줘", "ks-vcs7 알람 현황", "ks-vcs7 버전 알려줘",
                  "ks-vcs7 인프라 현황 구성도", "ks-vcs7", "ks-vcs7 보여줘", "ks-vcs70 현황 보여줘",
                  "ks-vcs7.rainbow.lab.bak 현황 보여줘", "ks-vcs7 클러스터 목록 요약", "ks-ops 알림 보여줘", "ks-ops 버전",
                  "ks-vcs70 인프라 현황 보여줘"):
            self.refused(q)

    def test_the_named_object_beside_the_sentence_must_be_that_infrastructure(self):
        chip = "ks-vcs7.rainbow.lab 인프라 현황 보여줘"
        self.assertEqual(route("vcenter_query", chip, {"name": "ks-vcs7"}), infra.ROUTE)
        self.assertEqual(route("ops_query", chip, {"name": "ks-vcs7.rainbow.lab"}), infra.ROUTE)
        self.assertNotEqual(route("ops_query", chip, {"name": "esx11"}), infra.ROUTE)
        self.assertNotEqual(route("ops_query", chip, {"name": "ks-vcs8"}), infra.ROUTE)

    def test_re_qa_605_27_the_name_argument_alone_picks_the_infrastructure(self):
        # The model split the chip into request="인프라 현황 보여줘" and name="ks-ops".
        for q in ("인프라 현황 보여줘", "환경 현황 요약", VMWARE):
            for name in ("ks-ops", "ks-ops.rainbow.lab", "KS-VCS7", "ks-vcs8.rainbow.lab"):
                self.assertEqual(route("ops_query", q, {"name": name}), infra.ROUTE, (q, name))
                self.assertEqual(infra.asks_for_infra(q, name), "one", (q, name))
        self.assertEqual([i.name for i in infra.resolve("인프라 현황 보여줘", "ks-vcs7")[1]], ["ks-vcs7.rainbow.lab"])
        # Not an infrastructure, not this sentence, or a sentence that chooses something else.
        for q, name in (("인프라 현황 보여줘", "esx11"), ("인프라 현황 보여줘", "ks-vcs70"), ("인프라 현황 보여줘", "ks-vcs7-vm01"),
                        (VMWARE, "sc-fill01"), ("현황 보여줘", "ks-vcs7"), ("VM 목록 보여줘", "ks-vcs7"),
                        ("인프라 호스트 현황 보여줘", "ks-vcs7"), ("VCF 인프라 현황 보여줘", "ks-ops"),
                        ("8버전 환경 보여줘", "ks-vcs7"), ("VCF 인프라 항목별 현황", "ks-vcs7")):
            self.assertNotEqual(route("ops_query", q, {"name": name}), infra.ROUTE, (q, name))
        # Without a name the bare sentence is nobody's choice.
        self.refused("인프라 현황 보여줘")

    def test_other_answers_keep_their_routes(self):
        for q in ("VMware 인프라 주요 이슈 정리해봐", "VMware 인프라 구성도 그려줘", "VMware 인프라 라이선스 현황",
                  "VMware 인프라 NSX 현황", "VMware 인프라 현황 확인 방법", "VMware 인프라 CPU 사용률 추이",
                  "VMware 인프라 버전 현황", "VMware 인프라 호스트 버전 현황", "VMware 환경 호스트 VM 버전 요약",
                  "VMware 현황", "VMware 인프라", "VMware 인프라 보여줘"):
            self.refused(q)

    def test_qa_605_1_subject_questions_are_not_taken(self):
        # With a legacy vCenter configured, a VMware word plus 현황/요약 took questions about one subject
        # (hosts, VMs, snapshots, Tools, HA) away from the lists that answer them on main.
        for q in ("vSphere 전체 호스트 버전 요약", "VMware 환경 전원 꺼진 VM 요약", "VMware 전체 스냅샷 요약",
                  "VMware 인프라 스냅샷 현황", "레거시 vCenter 호스트 현황 보여줘", "vSphere 8 호스트 전체 현황",
                  "VMware Tools 전체 현황", "vSphere HA 현황 전체 클러스터", "VMware 환경 전체 VM 목록 요약",
                  "전체 vCenter 호스트 상태 요약", "vCenter 전체 VM 현황 보여줘"):
            self.refused(q)

    def test_re_qa_605_20_itemized_or_two_items_do_not_lift_a_subject(self):
        # 항목별 lifted the subject refusal whole, and two items side by side counted as a list: 38 of the
        # QA's 87 sentences went to the five tables. Only the tables' own names, joined by separators, pass.
        for q in ("VCF 인프라 꺼진 VM 목록 항목별로", "VCF 인프라 호스트 버전 항목별 현황", "esx11 호스트 인프라 항목별 현황",
                  "VMware 환경 호스트별 VM 수 요약", "VMware 환경 호스트 알람 현황", "VMware 환경 클러스터별 호스트 현황",
                  "VMware 환경 연결 끊긴 호스트와 VM 현황",
                  # 605-21: the tables have no capacity/CPU/memory answer.
                  "VMware 인프라 용량·CPU·메모리 항목별 현황",
                  # Items without 항목별, items with no separator, an item and an attribute.
                  "VMware 인프라 현황 클러스터, 호스트, VM 으로 보여줘", "VCF 인프라 호스트 VM 항목별 현황",
                  "VMware 인프라 호스트·VM 전원 항목별 현황", "VCF 호스트 버전 항목별 현황", "VCF 라이선스 항목별 현황",
                  "VMware 인프라 호스트·스냅샷 항목별 현황", "VMware 인프라 항목별 현황 추이"):
            self.refused(q)

    def test_subjects_keep_their_own_answers(self):
        # Re-QA 605-19: "VMware 인프라 용량 현황 보여줘" was the five tables, which have no capacity answer.
        for word in ("용량", "CPU", "메모리", "네트워크", "포트그룹", "리소스 풀", "템플릿", "분산 스위치", "VDS", "태그",
                     "vMotion", "유지보수", "스토리지", "알람", "VM"):
            self.refused(f"VMware 인프라 {word} 현황 보여줘")
            self.refused(f"7버전 환경 {word} 현황 보여줘")

    def test_the_rung_takes_it_from_ops_or_vcenter_only_with_vcenter_mounted(self):
        self.assertNotEqual(route("nsx_query", VMWARE), infra.ROUTE)
        self.assertEqual(pre_route("ops_query", VMWARE, {}, None, {"ops_query"}), [])
        self.assertEqual(pre_route("ops_query", "ks-vcs7 인프라 현황 보여줘", {}, None, {"ops_query"}), [])
        self.assertEqual(pre_route("ops_query", "7버전 환경 보여줘", {}, None, {"ops_query"}), [])


def is_infra(out):
    return (out.get("used") or {}).get("source") == "gateway-infra"


class TestOurLab(unittest.TestCase):
    """The admin's example: one VCF 9.x, one vSphere 8.0, one vSphere 7.0 -- with the VCF instance's SDDC
    Manager known (the fleet found the mounted vCenter's domain) and without (no fleet over the mounted one)."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, LAB_ENV)
        self.env.start()

    def tearDown(self):
        infra.configure([])
        self.env.stop()

    def lab(self, sddc=True):
        # Configured oldest first: the order of the answer is the versions', not the configuration's.
        self.vcs7 = legacy_target("ks-vcs7.rainbow.lab", version="7.0.3.01800")
        self.vcs8 = legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400")
        first = [primary_target("ks-vcs9-mgmt.rainbow.lab", instance=SDDC)] if sddc else []
        self.gw = Gateway([self.vcs7, self.vcs8] + first, version="9.1.1.0")
        self.vcf = SDDC if sddc else "ks-ops.rainbow.lab"
        self.servers = {self.vcf: self.gw.vc, "ks-vcs8.rainbow.lab": self.vcs8.servers["vcenter"],
                        "ks-vcs7.rainbow.lab": self.vcs7.servers["vcenter"]}
        return self.gw

    def asked(self):
        return {name: (sorted(vc.calls), len(vc.info)) for name, vc in self.servers.items()}

    def forget(self):
        for vc in self.servers.values():
            del vc.calls[:], vc.info[:]

    def test_the_list_names_the_vcf_infrastructure_by_its_sddc_manager(self):
        out = self.lab().ask("ops_query", VMWARE)
        reply = out["reply"]
        self.assertEqual(self.gw.ops_calls, [])                  # Operations' picture was not the answer
        self.assertEqual(reply.split("\n")[0],
                         "등록된 인프라 3개 — VCF 9.x 환경 1개, vSphere 8.0 환경 1개, vSphere 7.0 환경 1개. "
                         "어느 인프라의 현황을 볼까요?")
        self.assertIn("| 종류 | 이름 | vCenter | 버전 | 연결 |", reply)
        self.assertEqual(table(reply), [["VCF 9.x", SDDC, "ks-vcs9-mgmt", "9.1.1.0", "연결됨"],
                                        ["vSphere 8.0", "ks-vcs8.rainbow.lab", "ks-vcs8", "8.0.3.00400", "연결됨"],
                                        ["vSphere 7.0", "ks-vcs7.rainbow.lab", "ks-vcs7", "7.0.3.01800", "연결됨"]])
        self.assertEqual(out["next"], [f"{SDDC} 인프라 현황 보여줘", "ks-vcs8.rainbow.lab 인프라 현황 보여줘",
                                       "ks-vcs7.rainbow.lab 인프라 현황 보여줘"])
        self.assertNotIn("①", reply)
        self.assertNotIn("종류별로 보기", reply)                    # three fit their chips
        self.assertLessEqual(infra.wire_len(out), 2800)
        self.assertEqual(out["used"]["calls"], "3 read, 0 failed")
        # The list reads each vCenter's version and connection, nothing else.
        self.assertEqual(list(self.asked().values()), [([], 1)] * 3)

    def test_without_an_sddc_manager_the_name_says_what_it_is(self):
        out = self.lab(sddc=False).ask("ops_query", VMWARE)
        self.assertEqual(table(out["reply"])[0], ["VCF 9.x", "ks-ops.rainbow.lab (Operations)", "ks-vcs9-mgmt", "9.1.1.0", "연결됨"])
        self.assertNotIn("SDDC", out["reply"])
        # The chip is the name alone.
        self.assertEqual(out["next"][0], "ks-ops.rainbow.lab 인프라 현황 보여줘")
        with mock.patch.dict(os.environ, {"OPS_HOST": "", "API_HOST": ""}):
            out = self.gw.ask("ops_query", VMWARE)
        self.assertEqual(table(out["reply"])[0][:3], ["VCF 9.x", "ks-vcs9-mgmt.rainbow.lab (vCenter)", "ks-vcs9-mgmt"])
        self.assertEqual(out["next"][0], "ks-vcs9-mgmt.rainbow.lab 인프라 현황 보여줘")

    @main_vcf_answer
    def test_each_chip_answers_that_infrastructure_and_reads_only_its_vcenter(self):
        for sddc in (True, False):
            chips = self.lab(sddc).ask("ops_query", VMWARE)["next"]
            kinds = {self.vcf: ("VCF 9.x", "VCF", "ks-vcs9-mgmt (ks-m01)" if sddc else "ks-vcs9-mgmt", "9.1.1.0"),
                     "ks-vcs8.rainbow.lab": ("vSphere 8.0", "레거시", "ks-vcs8", "8.0.3.00400"),
                     "ks-vcs7.rainbow.lab": ("vSphere 7.0", "레거시", "ks-vcs7", "7.0.3.01800")}
            for tool, chip in zip(("ops_query", "vcenter_query", "ops_query"), chips):
                self.forget()
                name = chip.split(" ")[0]
                kind, tag, vcenter, version = kinds[name]
                out = self.gw.ask(tool, chip)
                # A legacy infrastructure's answer starts with its topology (the admin, 11-17 11:29); under it, as before.
                self.assertEqual(topology_at(out["reply"]), 0 if tag == "레거시" else None)
                reply = without_topology(out["reply"])
                self.assertEqual(reply.split("\n")[0], f"**{name} 인프라 현황** — {kind}, vCenter 1개, 항목별.")
                for section in ("① vCenter", "② 클러스터·호스트", "③ 가상 머신", "④ 스토리지", "⑤ 트리거된 알람"):
                    self.assertIn(section, reply)
                rows = table(reply)
                self.assertEqual(len(rows), 5, reply)
                self.assertEqual({(r[0], r[1].split(" ")[0]) for r in rows}, {(tag, vcenter.split(" ")[0])})
                self.assertEqual(rows[0], [tag, vcenter, f"{version} (24957454)", "연결됨"])
                self.assertEqual(rows[2], [tag, vcenter.split(" ")[0], "188", "125", "63"])
                self.assertEqual(out["used"]["infra"], name)
                for other, got in self.asked().items():
                    self.assertEqual(got, ((LEGACY_ASKS if tag == "레거시" else TABLE_ASKS), 1) if other == name
                                     else ([], 0), (name, other))
                self.assertEqual(self.gw.ops_calls, [])
                # The way back to the list.
                self.assertIn(infra.ALL_CHIP, out["next"])
                self.assertLessEqual(infra.wire_len(out), 2800)

    @main_vcf_answer
    def test_a_kind_of_which_there_is_one_is_answered_at_once(self):
        gw = self.lab()
        for q, name, kind in (("7버전 환경 보여줘", "ks-vcs7.rainbow.lab", "vSphere 7.0"),
                              ("vSphere 7 환경 현황 보여줘", "ks-vcs7.rainbow.lab", "vSphere 7.0"),
                              ("7.0 환경 보여줘", "ks-vcs7.rainbow.lab", "vSphere 7.0"),
                              ("vSphere 8.0 인프라 현황", "ks-vcs8.rainbow.lab", "vSphere 8.0"),
                              ("8버전 인프라 보여줘", "ks-vcs8.rainbow.lab", "vSphere 8.0"),
                              ("VCF 9 환경 현황 보여줘", SDDC, "VCF 9.x"), ("9.x 환경 보여줘", SDDC, "VCF 9.x"),
                              ("VCF 환경만 보여줘", SDDC, "VCF 9.x")):
            for tool in ("ops_query", "vcenter_query"):
                self.forget()
                out = gw.ask(tool, q)
                self.assertEqual(without_topology(out["reply"]).split("\n")[0], f"**{name} 인프라 현황** — {kind}, vCenter 1개, 항목별.", q)
                self.assertIn("⑤ 트리거된 알람", out["reply"])
                # The tables are that infrastructure's alone.
                self.assertEqual(self.asked()[name][0], TABLE_ASKS if name == SDDC else LEGACY_ASKS, q)
                self.assertEqual([got[0] for other, got in self.asked().items() if other != name], [[], []], q)
        self.assertEqual(gw.ops_calls, [])

    def test_the_vsphere_kind_is_what_is_not_vcf(self):
        # Re-QA 605-34: "레거시 인프라 현황" listed the VCF instance too.
        gw = self.lab()
        for q in ("레거시 환경 현황 보여줘", "vSphere 환경 현황", "레거시 인프라 현황 보여줘"):
            self.forget()
            out = gw.ask("ops_query", q)
            self.assertEqual(out["reply"].split("\n")[0],
                             "등록된 인프라 3개 중 vSphere 환경 2개 — vSphere 8.0 환경 1개, vSphere 7.0 환경 1개. "
                             "어느 인프라의 현황을 볼까요?", q)
            self.assertEqual([r[1] for r in table(out["reply"])], ["ks-vcs8.rainbow.lab", "ks-vcs7.rainbow.lab"])
            self.assertEqual(out["next"], ["ks-vcs8.rainbow.lab 인프라 현황 보여줘", "ks-vcs7.rainbow.lab 인프라 현황 보여줘"])
            self.assertEqual(self.asked()[SDDC], ([], 0))         # the VCF vCenter is not even asked

    def test_a_kind_none_is_of_says_so_and_lists_what_is_connected(self):
        # The admin (11-14): not one line of counts -- two sentences, then the list and its chips.
        whole = self.lab().ask("ops_query", VMWARE)
        for q, label, why in (("6버전 환경 보여줘", "6.x", ""), ("vSphere 9 환경 보여줘", "vSphere 9.x", ""),
                              ("VCF 8 환경 보여줘", "VCF 8 세대", NO_VCF_8)):
            out = self.gw.ask("ops_query", q)
            lines = out["reply"].split("\n")
            self.assertEqual(lines[0], f"연동된 {label} 환경이 없습니다{why}. 연동된 VMware 인프라는 다음과 같습니다.", q)
            self.assertEqual(lines[1], "연동된 인프라 3개 — VCF 9.x 환경 1개, vSphere 8.0 환경 1개, vSphere 7.0 환경 1개. "
                                       "어느 인프라의 현황을 볼까요?", q)
            self.assertNotIn("등록된", out["reply"])
            self.assertEqual(table(out["reply"]), table(whole["reply"]), q)
            self.assertEqual(out["next"], whole["next"], q)
            self.assertEqual(out["used"]["none"], label)
            self.assertLessEqual(infra.wire_len(out), 2800)

    def test_a_name_without_the_estate_word_is_not_the_overview(self):
        gw = self.lab(sddc=False)
        for q in ("ks-vcs7 현황 보여줘", "ks-ops 현황", "ks-ops 요약", "ks-vcs7 VM 목록 보여줘", "ks-ops 알림 보여줘", "ks-ops 버전"):
            for tool in ("ops_query", "vcenter_query"):
                self.assertFalse(is_infra(gw.ask(tool, q)), q)
        for q in ("ks-vcs7 인프라 현황 보여줘", "KS-VCS7 환경 현황 요약"):
            self.assertIn("**ks-vcs7.rainbow.lab 인프라 현황** — vSphere 7.0", gw.ask("vcenter_query", q)["reply"], q)

    def test_re_qa_605_27_the_name_argument_picks_the_infrastructure(self):
        gw = self.lab()
        out = gw.ask("ops_query", "인프라 현황 보여줘", name="ks-vcs7")
        self.assertIn("**ks-vcs7.rainbow.lab 인프라 현황** — vSphere 7.0", out["reply"])
        out = gw.ask("vcenter_query", "인프라 현황 보여줘", name="ks-sddc9-mgr")
        self.assertIn(f"**{SDDC} 인프라 현황** — VCF 9.x", out["reply"])
        # The model put the name beside the chip as well.
        out = gw.ask("ops_query", "ks-vcs8 인프라 현황 보여줘", name="ks-vcs8")
        self.assertIn("**ks-vcs8.rainbow.lab 인프라 현황** — vSphere 8.0", out["reply"])
        self.assertFalse(is_infra(gw.ask("ops_query", "인프라 현황 보여줘", name="esx11")))
        self.assertFalse(is_infra(gw.ask("ops_query", "인프라 현황 보여줘")))

    def test_re_qa_605_39_a_name_repeating_the_kind_is_answered_as_the_sentence_alone(self):
        gw = self.lab()
        for tool, q, name in (("ops_query", "7버전 환경 보여줘", "7버전"), ("vcenter_query", "7버전 환경 보여줘", "7"),
                              ("ops_query", VMWARE, "VMware"), ("vcenter_query", "VCF 환경만 보여줘", "VCF")):
            self.assertEqual(gw.ask(tool, q, name=name)["reply"], gw.ask(tool, q)["reply"], (q, name))
            self.assertTrue(is_infra(gw.ask(tool, q, name=name)), (q, name))
        self.assertFalse(is_infra(gw.ask("ops_query", "7버전 환경 보여줘", name="esx11")))

    @main_vcf_answer
    def test_vcf_item_by_item_is_the_one_vcf_infrastructure(self):
        out = self.lab().ask("ops_query", ITEMS)
        self.assertIn(f"**{SDDC} 인프라 현황** — VCF 9.x, vCenter 1개, 항목별.", out["reply"])
        self.assertIn("⑤ 트리거된 알람", out["reply"])
        self.assertNotIn("레거시 |", out["reply"])
        self.assertEqual([len(t.servers["vcenter"].info) for t in (self.vcs7, self.vcs8)], [0, 0])   # not even asked
        self.assertEqual(out["next"], [infra.ALL_CHIP, infra.VCF_CHIP])

    def test_plain_vcf_overview_is_still_operations(self):
        out = self.lab().ask("ops_query", "VCF 인프라 현황 보여줘")
        self.assertEqual(out["reply"], "Operations VCF fleet picture")


def many_hosts_server(hosts, host="ks-vcs8.rainbow.lab", version="8.0.3"):
    """A vCenter of `hosts` ESXi hosts that answers the builds question as the product does past its 15 rows: the
    first 15 host rows (vCenter's row, last, cut off), "15 of N+1 rows" and the headline that counts them all."""
    from fastmcp import FastMCP
    m = FastMCP("many")
    calls, info = [], []
    old = hosts * 3 // 8

    @m.tool(name="vcenter_query")
    async def vcenter_query(request: str, name: str = ""):
        calls.append(request)
        rows = [f"| esx{n:02d}.rainbow.lab | VMware ESXi | {'8.0.2' if n < old else '8.0.3'} | "
                f"{'23305546' if n < old else '24022510'} | connected | cl01 |" for n in range(15)]
        return {"ok": True, "headline": f"❗ ESXi 버전 2종 — 8.0.3 build 24022510 ×{hosts - old}, 8.0.2 build 23305546 ×{old}"
                                        f" · vCenter: VMware vCenter Server {version} build 24022515. 호스트 빌드가 섞여 있습니다.",
                "data": {"table": "| 이름 | 제품 | 버전 | 빌드 | 연결 상태 | 클러스터 |\n|---|---|---|---|---|---|\n" + "\n".join(rows),
                         "_note": f"15 of {hosts + 1} rows; paste `table` as-is."}}

    @m.tool(name="vcenter_server_info")
    async def vcenter_server_info():
        info.append(1)
        return {"vcenter": {"host": host, "authenticated": True, "appliance": {"version": version, "build": "24022515"}}}
    m.calls, m.info = calls, info
    return m


class TestEnvironmentVersions(unittest.TestCase):
    """"vCenter 8 환경 버전 알려줘" (the admin, 11-18): 159 answered with the mounted vCenter's own version (9.1.1) and no
    word of which infrastructure. The environment the kind words choose answers: its vCenters' and ESXi hosts' versions
    in one table, from one builds question to each of its vCenters (infraver.py)."""

    setUp, tearDown, lab, asked, forget = (TestOurLab.setUp, TestOurLab.tearDown, TestOurLab.lab, TestOurLab.asked,
                                           TestOurLab.forget)

    TAKEN = ("vCenter 8 환경 버전 알려줘", "vSphere 8 환경 버전 보여줘", "8버전 환경 버전 알려줘", "버전8 환경 버전 알려줘",
             "VCF 9 환경 버전 알려줘", "VCF 환경 버전 알려줘", "vSphere 환경 버전 정보 알려줘", "7 인프라 버전 현황",
             "ks-vcs8 환경 버전 알려줘", "ks-vcs8 인프라 버전을 알려줘", "vSphere 8 환경 version 보여줘")
    # The version word beside another subject, no kind, the list, a VMware word: the answers they had.
    LEFT = ("vCenter 8 환경 버전 호환성", "버전 8 환경 업그레이드", "환경 버전 알려줘", "VMware 환경 버전 알려줘",
            "모든 vCenter 버전 알려줘", "vCenter 버전 알려줘", "vSphere 8 환경 버전 목록", "esx08 환경 버전",
            "vCenter 환경 버전 알려줘", "VCF vSphere 환경 버전", "vSphere 8 환경 VM 버전 알려줘", "ks-vcs8 버전 알려줘")

    def test_which_sentences(self):
        self.lab()
        for q in self.TAKEN:
            self.assertEqual(infra.asks_for_infra(q), infra.VERSIONS, q)
            self.assertEqual(route("vcenter_query", q), infra.ROUTE, q)
            self.assertEqual(route("ops_query", q), infra.ROUTE, q)
        for q in self.LEFT:
            self.assertNotEqual(infra.asks_for_infra(q), infra.VERSIONS, q)
        with mock.patch.dict(os.environ, {"BRCM_INFRA_VERSIONS": "off"}):
            self.assertEqual(infra.asks_for_infra("vCenter 8 환경 버전 알려줘"), "")

    def test_the_vsphere_8_environment_answers_with_its_vcenter_and_its_hosts(self):
        gw = self.lab()
        for tool in ("vcenter_query", "ops_query"):
            self.forget()
            out = gw.ask(tool, "vCenter 8 환경 버전 알려줘")
            reply = out["reply"]
            self.assertEqual(reply.split("\n")[0], "**vCenter 8.x 환경 버전** — ks-vcs8.rainbow.lab(vSphere 8.0): "
                                                    "vCenter 1대, ESXi 4대(버전 2종).")
            self.assertIn("| 구분 | 이름 | 버전 | 빌드 | 클러스터 |", reply)
            rows = [r for r in table(reply)]
            self.assertEqual([r[0] for r in rows], ["vCenter", "ESXi", "ESXi", "ESXi", "ESXi"])
            # The vCenter's own version, as vcenter_server_info says it (not the builds table's last row).
            self.assertEqual(rows[0], ["vCenter", "ks-vcs8.rainbow.lab", "8.0.3.00400", "24957454", "-"])
            self.assertEqual(rows[1], ["ESXi", "esx08.rainbow.lab", "9.1.0", "24500000", "rainbow-cluster"])
            self.assertEqual(out["used"]["view"], infra.VERSIONS)
            self.assertEqual(out["used"]["infra"], ["ks-vcs8.rainbow.lab"])
            self.assertEqual(out["next"], ["ks-vcs8.rainbow.lab 인프라 현황 보여줘", infra.ALL_CHIP])
            # The versions read once each; only the chosen vCenter is asked its builds.
            # Its version from vcenter_server_info (the choice's read and this one), its hosts from the builds table.
            self.assertEqual(self.asked(), {self.vcf: ([], 1), "ks-vcs8.rainbow.lab": ([infraver.REQUEST], 2),
                                            "ks-vcs7.rainbow.lab": ([], 1)})
            self.assertLessEqual(infra.wire_len(out), 2800)
            self.assertEqual(gw.ops_calls, [])

    def test_a_name_or_a_family_chooses_without_asking_every_version(self):
        self.lab()
        out = self.gw.ask("vcenter_query", "ks-vcs8 환경 버전 알려줘")
        self.assertTrue(out["reply"].startswith("**ks-vcs8.rainbow.lab 버전** — ks-vcs8.rainbow.lab"), out["reply"][:80])
        self.assertEqual(self.asked()["ks-vcs7.rainbow.lab"], ([], 0))
        self.forget()
        out = self.gw.ask("vcenter_query", "vSphere 환경 버전 알려줘")
        self.assertIn("| 인프라 | 구분 | 이름 | 버전 | 빌드 | 클러스터 |", out["reply"])
        self.assertEqual(sorted({r[0] for r in table(out["reply"]) if r[0] != "인프라"}), ["ks-vcs7", "ks-vcs8"])
        self.assertEqual(self.asked()[self.vcf], ([], 0))

    def test_no_such_environment_says_so_over_what_is_connected(self):
        out = self.lab().ask("vcenter_query", "vSphere 9 환경 버전 알려줘")
        self.assertTrue(out["reply"].startswith("연동된 vSphere 9.x 환경이 없습니다."), out["reply"][:60])

    def test_a_vcenter_that_does_not_answer_is_a_row_that_says_so(self):
        gw = Gateway([legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400"),
                      legacy_target("ks-vcs7.rainbow.lab", version="7.0.3.01800"),
                      primary_target("ks-vcs9-mgmt.rainbow.lab", instance=SDDC)], version="9.1.1.0")
        vc8 = infra._TARGETS[0].servers["vcenter"]
        with mock.patch.object(infraver, "REQUEST", "이 문장은 버전 표가 아님"):
            out = gw.ask("vcenter_query", "vCenter 8 환경 버전 알려줘")
        self.assertIn("| ESXi | 확인 못 함 | error=no_match | - | - |", out["reply"])
        self.assertEqual(out["used"]["read"], {"ks-vcs8.rainbow.lab:versions": "unread"})
        self.assertTrue(vc8.calls)
        # Not read is not none (review R725b-3).
        self.assertIn("vCenter 1대, ESXi 확인 못 함", out["reply"].split("\n")[0])
        self.assertNotIn("0대", out["reply"])

    def test_a_vcenter_that_is_down_says_neither_version_nor_hosts(self):
        gw = Gateway([legacy_target("ks-vcs8.rainbow.lab", down=True),
                      legacy_target("ks-vcs7.rainbow.lab", version="7.0.3.01800"),
                      primary_target("ks-vcs9-mgmt.rainbow.lab", instance=SDDC)], version="9.1.1.0")
        out = gw.ask("vcenter_query", "ks-vcs8 환경 버전 알려줘")
        first = out["reply"].split("\n")[0]
        self.assertIn("vCenter 1대(그중 1대 버전 확인 못 함), ESXi 확인 못 함", first)
        self.assertIn("| vCenter | ks-vcs8.rainbow.lab | 확인 못 함:", out["reply"])
        self.assertNotIn("0대", out["reply"])

    def test_hosts_give_way_to_the_cap_before_any_vcenter_row(self):
        gw = self.lab()
        with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "1000"}):
            out = gw.ask("vcenter_query", "vSphere 환경 버전 알려줘")
        self.assertLessEqual(infra.wire_len(out), 1000)
        rows = table(out["reply"])
        self.assertEqual([r[:2] for r in rows if r[1] == "vCenter"], [["ks-vcs7", "vCenter"], ["ks-vcs8", "vCenter"]])
        self.assertIn("※ 상한 때문에 ESXi 호스트는", out["reply"])

    def test_a_vcenter_of_many_hosts_keeps_its_row_and_counts_every_host(self):
        # Review R725b-1·2: the product lists 15 rows, vCenter's last -- with 40 hosts its row was cut off and the
        # count was the product's 41 rows. The headline counts every host; vcenter_server_info says the vCenter.
        gw = Gateway([legacy_target("ks-vcs8.rainbow.lab"), legacy_target("ks-vcs7.rainbow.lab", version="7.0.3.01800"),
                      primary_target("ks-vcs9-mgmt.rainbow.lab", instance=SDDC)], version="9.1.1.0")
        big = many_hosts_server(40)
        infra._TARGETS[0].servers["vcenter"] = big
        out = gw.ask("vcenter_query", "ks-vcs8 환경 버전 알려줘")
        reply = out["reply"]
        self.assertEqual(reply.split("\n")[0], "**ks-vcs8.rainbow.lab 버전** — ks-vcs8.rainbow.lab(vSphere 8.0): "
                                                "vCenter 1대, ESXi 40대(버전 2종).")
        self.assertIn("| vCenter | ks-vcs8.rainbow.lab | 8.0.3 | 24022515 | - |", reply)
        self.assertIn("ks-vcs8.rainbow.lab: ESXi 40대 중 15대만 표에 적음 — 대수·버전 분포는 첫 줄이 전체", reply)
        self.assertLessEqual(infra.wire_len(out), 2800)
        with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "800"}):
            out = gw.ask("vcenter_query", "ks-vcs8 환경 버전 알려줘")
        # Counted on one line, the whole estate's mix -- not the 15 rows that came back.
        self.assertIn("| ESXi | 40대 | 8.0.3 build 24022510 ×25, 8.0.2 build 23305546 ×15 | - | - |", out["reply"])
        self.assertLessEqual(infra.wire_len(out), 800)

    def test_past_six_infrastructures_the_rest_are_named_and_the_cap_holds(self):
        legacy = [legacy_target(f"ks-legacy-vcenter-{n:02d}.rainbow.lab", version="7.0.3.01800") for n in range(8)]
        gw = Gateway(legacy + [primary_target("ks-vcs9-mgmt.rainbow.lab", instance=SDDC)], version="9.1.1.0")
        for t in legacy:
            t.servers["vcenter"] = many_hosts_server(40, host=t.domain.vcenter.host, version="7.0.3")
        out = gw.ask("vcenter_query", "vSphere 환경 버전 알려줘")
        self.assertLessEqual(infra.wire_len(out), 2800)
        self.assertIn("표에 없는 인프라", out["reply"])
        for t in legacy:
            self.assertIn(t.domain.name, out["reply"], t.domain.name)

    def test_the_builds_table_is_read_with_the_sites_korean_labels(self):
        payload = {"ok": True, "data": {"table": "| 이름 | 제품 | 버전 | 빌드 | 연결 상태 | 클러스터 |\n|---|---|---|---|---|---|\n"
                                                 "| esx1 | VMware ESXi 8.0.3 | 8.0.3 | 24022510 | connected | dev-cl01 |\n"
                                                 "| ks-vcs8 | VMware vCenter Server 8.0.3 | 8.0.3.00400 | 24022515 |  | (vCenter) |",
                                        "_note": "2 of 9 rows; paste `table` as-is."}}
        got = infraver.read_builds(payload)
        # Cut short with no headline count: how many hosts is not known (one of the 9 rows may be the vCenter's).
        self.assertEqual(([h["name"] for h in got["hosts"]], got["total"], got["partial"]), (["esx1"], None, True))
        payload["headline"] = ("❗ ESXi 버전 2종 — 8.0.3 build 24022510 ×25, 8.0.2 build 23305546 ×15 · vCenter: VMware "
                               "vCenter Server 8.0.3 build 24022515. 호스트 빌드가 섞여 있습니다.")
        got = infraver.read_builds(payload)
        self.assertEqual((got["total"], got["mix"]), (40, [("8.0.3 build 24022510", 25), ("8.0.2 build 23305546", 15)]))
        self.assertIn("error", infraver.read_builds({"ok": True, "data": {"table": "| name | hosts |\n|---|---|\n| a | 1 |"}}))


class TestVcfGenerations(unittest.TestCase):
    """The admin's 11-14 decision: a VCF instance's kind is its generation, worked out from its vCenter's
    major version and shown with it -- VCF 9 + VCF 5 (vCenter 8.0.3) + VCF 4 (vCenter 7.0.3) + vSphere 8 + vSphere 7."""

    V5, V4 = "sddc-v5.old.lab", "sddc-v4.old.lab"
    KIND5, KIND4 = "VCF 5.x (vCenter 8.0)", "VCF 4.x (vCenter 7.0)"
    ORDER = [SDDC, V5, "ks-vcs8.rainbow.lab", V4, "ks-vcs7.rainbow.lab"]

    def setUp(self):
        self.env = mock.patch.dict(os.environ, LAB_ENV)
        self.env.start()
        self.gw = Gateway([legacy_target("ks-vcs7.rainbow.lab", version="7.0.3.01800"),
                           vcf_target("v4-m01-vc.old.lab", "v4-m01", self.V4, version="7.0.3.01700"),
                           legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400"),
                           vcf_target("v5-m01-vc.old.lab", "v5-m01", self.V5, version="8.0.3.00400"),
                           primary_target("ks-vcs9-mgmt.rainbow.lab", instance=SDDC)], version="9.1.1.0")

    def tearDown(self):
        infra.configure([])
        self.env.stop()

    def test_the_kind_is_the_generation_with_the_vcenter_version_it_came_from(self):
        for release, kind in (("9.1.1.0", "VCF 9.x"), ("8.0.3.00400", self.KIND5), ("7.0.3.01800", self.KIND4),
                              ("6.7.0.48000", "VCF 3.x (vCenter 6.7)"), ("10.0.0.0", "VCF (vCenter 10.0)"),
                              ("5.5.0", "VCF (vCenter 5.5)")):
            self.assertEqual(infra.kind_of(infra.VCF, [{"release": release}])[0], kind)
        # vSphere is its vCenter's version, as it was; nothing read is no kind.
        self.assertEqual(infra.kind_of(infra.LEGACY, [{"release": "8.0.3.00400"}])[0], "vSphere 8.0")
        self.assertEqual(infra.kind_of(infra.VCF, [{"error": "x"}])[0], "VCF (버전 읽지 못함)")

    def test_the_list_shows_each_generation_newest_vcenter_first(self):
        out = self.gw.ask("ops_query", VMWARE)
        reply = out["reply"]
        self.assertEqual(reply.split("\n")[0],
                         f"등록된 인프라 5개 — VCF 9.x 환경 1개, {self.KIND5} 환경 1개, vSphere 8.0 환경 1개, "
                         f"{self.KIND4} 환경 1개, vSphere 7.0 환경 1개. 어느 인프라의 현황을 볼까요?")
        self.assertEqual([r[:2] for r in table(reply)],
                         [["VCF 9.x", SDDC], [self.KIND5, self.V5], ["vSphere 8.0", "ks-vcs8.rainbow.lab"],
                          [self.KIND4, self.V4], ["vSphere 7.0", "ks-vcs7.rainbow.lab"]])
        self.assertNotIn("VCF 8.x", reply)
        self.assertNotIn("VCF 7.x", reply)
        self.assertEqual(out["next"], [f"{n} 인프라 현황 보여줘" for n in self.ORDER[:4]])
        # The by-kind sentences name the generation, without the brackets, and each chooses its kind.
        self.assertEqual(reply.split("\n")[-1], "종류별로 보기: 'VCF 9.x 환경 보여줘', 'VCF 5.x 환경 보여줘', "
                                                "'vSphere 8.0 환경 보여줘', 'VCF 4.x 환경 보여줘', 'vSphere 7.0 환경 보여줘'")
        for q, name in zip(reply.split("\n")[-1].split(": ", 1)[1].strip("'").split("', '"), self.ORDER):
            self.assertIn(f"**{name} 인프라 현황** — ", without_topology(self.gw.ask("vcenter_query", q)["reply"]).split("\n")[0], q)
        self.assertLessEqual(infra.wire_len(out), 2800)

    def one(self, q, tool="ops_query"):
        out = self.gw.ask(tool, q)
        self.assertTrue(is_infra(out), q)
        return without_topology(out["reply"]).split("\n")

    def test_vcf_and_a_number_choose_by_generation(self):
        for q in ("VCF 5 환경 보여줘", "VCF 5.x 환경 보여줘"):
            self.assertEqual(self.one(q)[:2], [f"**{self.V5} 인프라 현황** — {self.KIND5}, vCenter 1개, 항목별.", ""], q)
        self.assertEqual(self.one("VCF 4 환경 보여줘")[0], f"**{self.V4} 인프라 현황** — {self.KIND4}, vCenter 1개, 항목별.")
        self.assertEqual(self.one("VCF 9 환경 보여줘")[0], f"**{SDDC} 인프라 현황** — VCF 9.x, vCenter 1개, 항목별.")
        # The minor of a generation before 9 is not in a vCenter's version: answered by the major, and said.
        lines = self.one("VCF 5.2 환경 현황 보여줘")
        self.assertEqual(lines[:3], [f"**{self.V5} 인프라 현황** — {self.KIND5}, vCenter 1개, 항목별.",
                                     "VCF 5.2 의 부 버전은 vCenter 버전으로 가릴 수 없어 VCF 5.x 환경 전체를 보여줌.", ""])
        self.assertIn("**⑤ 트리거된 알람**", lines)
        # VCF 9's minor is its vCenter's.
        self.assertEqual(self.one("VCF 9.1 환경 보여줘")[:2], [f"**{SDDC} 인프라 현황** — VCF 9.x, vCenter 1개, 항목별.", ""])
        self.assertEqual(self.one("VCF 9.0 환경 보여줘")[0], "연동된 VCF 9.0 환경이 없습니다. 연동된 VMware 인프라는 다음과 같습니다.")

    def test_vcf_8_is_no_generation(self):
        tail = " 연동된 VMware 인프라는 다음과 같습니다."
        lines = self.one("VCF 8 환경 보여줘")
        self.assertEqual(lines[0], f"연동된 VCF 8 세대 환경이 없습니다{NO_VCF_8}.{tail}")
        self.assertTrue(lines[1].startswith("연동된 인프라 5개 — VCF 9.x 환경 1개, VCF 5.x (vCenter 8.0) 환경 1개, "))
        self.assertEqual(len(table("\n".join(lines))), 5)
        # re-QA 605-50: every number that is a vCenter's and no generation says which generation that is.
        self.assertEqual(self.one("VCF 7 환경 보여줘")[0],
                         f"연동된 VCF 7 세대 환경이 없습니다(VCF 에 7 세대는 없음 — vCenter 7.0 은 VCF 4.x).{tail}")
        self.assertEqual(self.one("VCF 6 환경 보여줘")[0],
                         f"연동된 VCF 6 세대 환경이 없습니다(VCF 에 6 세대는 없음 — vCenter 6.7 은 VCF 3.x).{tail}")
        self.assertEqual(self.gw.ask("ops_query", "VCF 8.0 환경 현황")["used"]["none"], "VCF 8 세대")
        # A generation there is, or a number that is no vCenter's either, claims nothing of the kind.
        self.assertEqual(self.one("VCF 3 환경 보여줘")[0], f"연동된 VCF 3.x 환경이 없습니다.{tail}")
        self.assertEqual(self.one("VCF 10 환경 보여줘")[0], f"연동된 VCF 10.x 환경이 없습니다.{tail}")
        # Beside nothing or "vSphere" the number is a vCenter's version: 8 is one.
        self.assertIsNone(infra.pick_of("8버전 환경 보여줘").no_such_generation())
        self.assertIsNone(infra.pick_of("vSphere 8 환경 보여줘").no_such_generation())

    def test_re_qa_605_50_a_generation_never_had_is_none_whatever_was_not_read(self):
        gw = Gateway([vcf_target("v5-m01-vc.old.lab", "v5-m01", self.V5, down=True), legacy_target()], version="9.1.1.0")
        out = gw.ask("ops_query", "VCF 8 환경 보여줘")
        self.assertEqual(out["reply"].split("\n")[0],
                         f"연동된 VCF 8 세대 환경이 없습니다{NO_VCF_8}. 연동된 VMware 인프라는 다음과 같습니다.")
        self.assertNotIn("확인하지 못했습니다", out["reply"])
        # VCF 5 is a generation, and the instance that did not answer may be one.
        self.assertTrue(gw.ask("ops_query", "VCF 5 환경 보여줘")["reply"].startswith(
            f"연동된 VCF 5.x 환경을 확인하지 못했습니다 — 버전을 읽지 못한 인프라 1개: {self.V5}. 연동된 VMware"))

    def test_re_qa_605_50_what_was_not_told_apart_is_one_line_in_the_terms_it_was_chosen_by(self):
        head = f"**{self.V5} 인프라 현황** — {self.KIND5}, vCenter 1개, 항목별."
        # Two lines said VCF 5.x was shown and then that 5.2 was.
        self.assertEqual(self.one("VCF 5.2 U1 환경 보여줘")[:3],
                         [head, "VCF 5.2 의 부 버전·업데이트(U1)는 vCenter 버전으로 가릴 수 없어 VCF 5.x 환경 전체를 보여줌.", ""])
        self.assertEqual(self.one("VCF 5 U1 환경 보여줘")[:3], [head, "업데이트(U1)는 가리지 않고 VCF 5.x 환경 전체를 보여줌.", ""])
        self.assertEqual(self.one("VCF 5.2.1 환경 보여줘")[:3],
                         [head, "VCF 5.2 의 부 버전·패치 자리(5.2.1)는 vCenter 버전으로 가릴 수 없어 VCF 5.x 환경 전체를 보여줌.", ""])

    def test_re_qa_605_47_a_third_part_is_not_told_apart_and_says_so(self):
        self.assertEqual(self.one("vSphere 8.0.1 환경 보여줘")[:3],
                         ["**ks-vcs8.rainbow.lab 인프라 현황** — vSphere 8.0, vCenter 1개, 항목별.",
                          "패치 자리(8.0.1)는 가리지 않고 8.0 환경 전체를 보여줌.", ""])
        self.assertEqual(self.one("9.1.0 환경 현황")[:3],
                         [f"**{SDDC} 인프라 현황** — VCF 9.x, vCenter 1개, 항목별.",
                          "패치 자리(9.1.0)는 가리지 않고 9.1 환경 전체를 보여줌.", ""])
        lines = self.one("8.0.1 환경 보여줘")
        self.assertEqual(lines[:2], [f"등록된 인프라 5개 중 8.0 환경 2개 — {self.KIND5} 환경 1개, vSphere 8.0 환경 1개. "
                                     "어느 인프라의 현황을 볼까요?", "패치 자리(8.0.1)는 가리지 않고 8.0 환경 전체를 보여줌."])
        self.assertEqual(self.one("vSphere 8.0.3 U3 환경 보여줘")[1], "패치 자리(8.0.3)·업데이트(U3)는 가리지 않고 8.0 환경 전체를 보여줌.")
        # No third part, or "x" for it, has nothing to say.
        for q in ("8.0 환경 보여줘", "8.0.x 환경 보여줘", "8버전 환경 보여줘"):
            self.assertNotIn("가리지 않고", self.gw.ask("ops_query", q)["reply"], q)

    def test_a_number_alone_is_the_vcenter_version_or_the_generation(self):
        for q, label in (("8버전 환경 보여줘", "8.x"), ("8.0 환경 보여줘", "8.0"), ("vCenter 8 환경 보여줘", "vCenter 8.x")):
            out = self.gw.ask("ops_query", q)
            self.assertEqual(out["reply"].split("\n")[0],
                             f"등록된 인프라 5개 중 {label} 환경 2개 — {self.KIND5} 환경 1개, vSphere 8.0 환경 1개. "
                             "어느 인프라의 현황을 볼까요?", q)
            self.assertEqual([r[1] for r in table(out["reply"])], [self.V5, "ks-vcs8.rainbow.lab"], q)
            self.assertEqual(out["next"], [f"{self.V5} 인프라 현황 보여줘", "ks-vcs8.rainbow.lab 인프라 현황 보여줘"])
        self.assertEqual([r[1] for r in table("\n".join(self.one("7버전 환경 보여줘")))], [self.V4, "ks-vcs7.rainbow.lab"])
        # 5 and 4 are no vCenter here: the generation alone.
        self.assertEqual(self.one("5버전 환경 보여줘")[0], f"**{self.V5} 인프라 현황** — {self.KIND5}, vCenter 1개, 항목별.")
        self.assertEqual(self.one("4버전 환경 보여줘")[0], f"**{self.V4} 인프라 현황** — {self.KIND4}, vCenter 1개, 항목별.")
        lines = self.one("5.2 환경 보여줘")
        self.assertEqual(lines[:2], [f"**{self.V5} 인프라 현황** — {self.KIND5}, vCenter 1개, 항목별.",
                                     "VCF 5.2 의 부 버전은 vCenter 버전으로 가릴 수 없어 VCF 5.x 환경 전체를 보여줌."])
        # vSphere and a number is the vSphere kind alone.
        self.assertEqual(self.one("vSphere 8 환경 현황 보여줘")[0], "**ks-vcs8.rainbow.lab 인프라 현황** — vSphere 8.0, vCenter 1개, 항목별.")

    def test_an_update_is_not_told_apart_and_says_so(self):
        lines = self.one("vSphere 8.0 U3 환경 보여줘")
        self.assertEqual(lines[:2], ["**ks-vcs8.rainbow.lab 인프라 현황** — vSphere 8.0, vCenter 1개, 항목별.",
                                     "업데이트(U3)는 가리지 않고 8.0 환경 전체를 보여줌."])

    def test_the_vcf_kind_lists_every_generation(self):
        out = self.gw.ask("ops_query", "VCF 환경만 보여줘")
        self.assertEqual(out["reply"].split("\n")[0],
                         f"등록된 인프라 5개 중 VCF 환경 3개 — VCF 9.x 환경 1개, {self.KIND5} 환경 1개, {self.KIND4} 환경 1개. "
                         "어느 인프라의 현황을 볼까요?")

    def test_every_answer_stays_within_the_caps(self):
        for limit in ("2800", "1500", "1000"):
            with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": limit}):
                for q in (VMWARE, "VCF 5.2 환경 현황 보여줘", "8버전 환경 보여줘", "VCF 8 환경 보여줘", "6버전 환경 보여줘",
                          "VCF 환경만 보여줘", "vSphere 8.0 U3 환경 보여줘", "8.0.1 환경 보여줘", "VCF 5.2 U1 환경 보여줘"):
                    out = self.gw.ask("ops_query", q)
                    self.assertTrue(is_infra(out), q)
                    self.assertLessEqual(infra.wire_len(out), int(limit), (q, limit))


def nine():
    """Three VCF 9.x instances, two vSphere 8.0 and four vSphere 7.0 vCenters, configured out of order.

    The mounted vCenter is the management domain of sddc-a (with a workload domain beside it); sddc-b
    has three domains and three vCenters, sddc-c one. Twelve vCenters in all.
    Returns (gateway, {infrastructure: (kind, [(vCenter row label, version, server)])})."""
    t = {
        "a-wld": vcf_target("ks-a-wld01-vc.rainbow.lab", "ks-a-wld01", "sddc-a.rainbow.lab", "9.0.1.0"),
        "b-m": vcf_target("ks-b-m01-vc.rainbow.lab", "ks-b-m01", "sddc-b.rainbow.lab", "9.0.0.0"),
        "b-wld": vcf_target("ks-b-wld01-vc.rainbow.lab", "ks-b-wld01", "sddc-b.rainbow.lab", "9.1.0.0"),
        "b-wld2": vcf_target("ks-b-wld02-vc.rainbow.lab", "ks-b-wld02", "sddc-b.rainbow.lab", "9.1.0.0"),
        "c-m": vcf_target("ks-c-m01-vc.rainbow.lab", "ks-c-m01", "sddc-c.rainbow.lab", "9.0.2.0"),
        "8a": legacy_target("ks-vcs8a.rainbow.lab", version="8.0.3.00400"),
        "8b": legacy_target("ks-vcs8b.rainbow.lab", version="8.0.2.00100"),
        "7a": legacy_target("ks-vcs7a.rainbow.lab", version="7.0.3.01800"),
        "7b": legacy_target("ks-vcs7b.rainbow.lab", version="7.0.3.01700"),
        "7c": legacy_target("ks-vcs7c.rainbow.lab", version="7.0.2.00500"),
        "7d": legacy_target("ks-vcs7d.rainbow.lab", version="7.0.3.02000"),
    }
    order = ["7c", "8b", "c-m", "7a", "b-m", "7d", "a-wld", "8a", "b-wld", "7b", "b-wld2"]
    gw = Gateway([primary_target("ks-vcs9-mgmt.rainbow.lab", instance="sddc-a.rainbow.lab")] + [t[k] for k in order],
                 version="9.1.1.0")

    def vc(key):
        target = t[key]
        return (target.domain.vcenter.host.split(".")[0], target.servers["vcenter"])
    estate = {
        "sddc-a.rainbow.lab": ("VCF 9.x", [("ks-vcs9-mgmt", gw.vc), vc("a-wld")]),
        "sddc-b.rainbow.lab": ("VCF 9.x", [vc("b-m"), vc("b-wld"), vc("b-wld2")]),
        "sddc-c.rainbow.lab": ("VCF 9.x", [vc("c-m")]),
        "ks-vcs8a.rainbow.lab": ("vSphere 8.0", [vc("8a")]), "ks-vcs8b.rainbow.lab": ("vSphere 8.0", [vc("8b")]),
        "ks-vcs7a.rainbow.lab": ("vSphere 7.0", [vc("7a")]), "ks-vcs7b.rainbow.lab": ("vSphere 7.0", [vc("7b")]),
        "ks-vcs7c.rainbow.lab": ("vSphere 7.0", [vc("7c")]), "ks-vcs7d.rainbow.lab": ("vSphere 7.0", [vc("7d")]),
    }
    return gw, estate


class TestNineInfrastructures(unittest.TestCase):
    """The admin's second case: 9.x three, 8.x two, 7.x four -- the list, the four chips, the kinds, each of the nine."""

    # Newest first by the whole version (re-QA 605-28): 9.1.1 (sddc-a), 9.1.0 (sddc-b), 9.0.2 (sddc-c);
    # 8.0.3, 8.0.2; 7.0.3.02000, .01800, .01700, 7.0.2.
    ORDER = ["sddc-a.rainbow.lab", "sddc-b.rainbow.lab", "sddc-c.rainbow.lab", "ks-vcs8a.rainbow.lab",
             "ks-vcs8b.rainbow.lab", "ks-vcs7d.rainbow.lab", "ks-vcs7a.rainbow.lab", "ks-vcs7b.rainbow.lab",
             "ks-vcs7c.rainbow.lab"]
    HINT = "종류별로 보기: 'VCF 9.x 환경 보여줘', 'vSphere 8.0 환경 보여줘', 'vSphere 7.0 환경 보여줘'"

    def setUp(self):
        self.env = mock.patch.dict(os.environ, LAB_ENV)
        self.env.start()
        self.gw, self.estate = nine()

    def tearDown(self):
        infra.configure([])
        self.env.stop()

    def servers(self):
        return [vc for _, vcs in self.estate.values() for _, vc in vcs]

    def forget(self):
        for vc in self.servers():
            del vc.calls[:], vc.info[:]

    def test_the_list_counts_each_kind_and_orders_newest_first(self):
        out = self.gw.ask("ops_query", VMWARE)
        reply = out["reply"]
        self.assertEqual(reply.split("\n")[0],
                         "등록된 인프라 9개 — VCF 9.x 환경 3개, vSphere 8.0 환경 2개, vSphere 7.0 환경 4개. "
                         "어느 인프라의 현황을 볼까요?")
        rows = table(reply)
        self.assertEqual([r[1] for r in rows], self.ORDER)
        self.assertEqual([r[0] for r in rows], ["VCF 9.x"] * 3 + ["vSphere 8.0"] * 2 + ["vSphere 7.0"] * 4)
        # Which vCenters each holds: by domain where an instance has several, the vCenter itself for vSphere.
        self.assertEqual([r[2] for r in rows],
                         ["2대: ks-m01:ks-vcs9-mgmt, ks-a-wld01:ks-a-wld01-vc",
                          "3대: ks-b-m01:ks-b-m01-vc, ks-b-wld01:ks-b-wld01-vc, ks-b-wld02:ks-b-wld02-vc",
                          "ks-c-m01-vc", "ks-vcs8a", "ks-vcs8b", "ks-vcs7d", "ks-vcs7a", "ks-vcs7b", "ks-vcs7c"])
        # Re-QA 605-29: an instance's version is its vCenters' range, the highest when they agree.
        self.assertEqual([r[3] for r in rows[:3]], ["9.0.1.0~9.1.1.0", "9.0.0.0~9.1.0.0", "9.0.2.0"])
        self.assertEqual({r[4] for r in rows}, {"연결됨"})
        self.assertNotIn("showing", reply)
        self.assertEqual(out["used"]["calls"], "12 read, 0 failed")
        for vc in self.servers():
            self.assertEqual((vc.calls, len(vc.info)), ([], 1))
        self.assertLessEqual(infra.wire_len(out), 2800)

    def test_the_chips_are_the_first_four_newest_first(self):
        out = self.gw.ask("vcenter_query", VMWARE)
        self.assertEqual(out["next"], [f"{name} 인프라 현황 보여줘" for name in self.ORDER[:4]])

    def test_more_infrastructures_than_chips_get_the_by_kind_line(self):
        reply = self.gw.ask("ops_query", VMWARE)["reply"]
        self.assertEqual(reply.split("\n")[-1], self.HINT)

    def test_every_sentence_of_the_by_kind_line_is_answered_with_that_kind(self):
        line = self.gw.ask("ops_query", VMWARE)["reply"].split("\n")[-1]
        asks = line.split(": ", 1)[1].strip("'").split("', '")
        self.assertEqual(len(asks), 3)
        for q, (kind, names) in zip(asks, (("VCF 9.x", self.ORDER[:3]), ("vSphere 8.0", self.ORDER[3:5]),
                                           ("vSphere 7.0", self.ORDER[5:]))):
            self.assertEqual(infra.asks_for_infra(q), "kind", q)
            for tool in ("ops_query", "vcenter_query"):
                out = self.gw.ask(tool, q)
                self.assertEqual([(r[0], r[1]) for r in table(out["reply"])], [(kind, n) for n in names], q)
                self.assertNotIn("종류별로 보기", out["reply"])

    def test_a_version_lists_that_kind_alone(self):
        for q, label, kinds, names in (
                ("7버전 환경 보여줘", "7.x", "vSphere 7.0 환경 4개", self.ORDER[5:]),
                ("vSphere 7 환경 현황 보여줘", "vSphere 7.x", "vSphere 7.0 환경 4개", self.ORDER[5:]),
                ("8.0 환경 보여줘", "8.0", "vSphere 8.0 환경 2개", self.ORDER[3:5]),
                # 159 (11-18): the version word before the number.
                ("버전8 환경보여줘", "8.x", "vSphere 8.0 환경 2개", self.ORDER[3:5]),
                # Re-QA 605-44: the kind asked for is the kind read -- said once.
                ("VCF 9 환경 현황 보여줘", "VCF 9.x", "", self.ORDER[:3]),
                ("9.x 환경 보여줘", "9.x", "VCF 9.x 환경 3개", self.ORDER[:3]),
                ("VCF 환경만 보여줘", "VCF", "VCF 9.x 환경 3개", self.ORDER[:3]),
                ("레거시 환경 현황 보여줘", "vSphere", "vSphere 8.0 환경 2개, vSphere 7.0 환경 4개", self.ORDER[3:])):
            out = self.gw.ask("ops_query", q)
            reply = out["reply"]
            self.assertEqual(reply.split("\n")[0], f"등록된 인프라 9개 중 {label} 환경 {len(names)}개"
                                                   + (f" — {kinds}" if kinds else "") + ". 어느 인프라의 현황을 볼까요?", q)
            self.assertEqual([r[1] for r in table(reply)], names, q)
            self.assertEqual(out["next"], [f"{n} 인프라 현황 보여줘" for n in names[:4]], q)
            self.assertEqual(out["used"]["kind"], label)
            self.assertLessEqual(infra.wire_len(out), 2800)
        self.assertEqual(self.gw.ops_calls, [])

    @main_vcf_answer
    def test_a_chip_of_a_kinds_list_opens_that_infrastructure(self):
        chips = self.gw.ask("ops_query", "7버전 환경 보여줘")["next"]
        self.forget()
        out = self.gw.ask("vcenter_query", chips[0])
        self.assertEqual(without_topology(out["reply"]).split("\n")[0], "**ks-vcs7d.rainbow.lab 인프라 현황** — vSphere 7.0, vCenter 1개, 항목별.")
        self.assertIn("| 레거시 | ks-vcs7d | 7.0.3.02000 (24957454) | 연결됨 |", out["reply"])
        mine = self.estate["ks-vcs7d.rainbow.lab"][1][0][1]
        self.assertEqual([(len(vc.calls), len(vc.info)) for vc in self.servers() if vc is not mine], [(0, 0)] * 11)
        self.assertEqual((len(mine.calls), len(mine.info)), (len(LEGACY_ASKS), 1))
        chips = self.gw.ask("ops_query", "VCF 9 환경 현황 보여줘")["next"]
        out = self.gw.ask("ops_query", chips[1])
        self.assertEqual(out["reply"].split("\n")[0], "**sddc-b.rainbow.lab 인프라 현황** — VCF 9.x, vCenter 3개, 항목별.")

    @main_vcf_answer
    def test_a_kind_of_which_there_is_one_is_answered_at_once(self):
        # 9.1 is sddc-a (9.1.1) and sddc-b (9.1.0); 9.0 is sddc-c alone.
        out = self.gw.ask("ops_query", "9.0 환경 보여줘")
        self.assertEqual(out["reply"].split("\n")[0], "**sddc-c.rainbow.lab 인프라 현황** — VCF 9.x, vCenter 1개, 항목별.")
        self.assertEqual([r[1] for r in table(self.gw.ask("ops_query", "9.1 환경 보여줘")["reply"])], self.ORDER[:2])

    def test_a_kind_none_is_of_is_the_whole_list_under_two_sentences(self):
        whole = self.gw.ask("ops_query", VMWARE)
        for limit in ("2800", "1500", "1000"):
            for q, label in (("6버전 환경 보여줘", "6.x"), ("vSphere 9 환경 보여줘", "vSphere 9.x"),
                             ("VCF 8.0 환경 현황", "VCF 8 세대 환경이 없습니다" + NO_VCF_8 + ". ")):
                with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": limit}):
                    out = self.gw.ask("ops_query", q)
                lines = out["reply"].split("\n")
                said = label if "없습니다" in label else f"{label} 환경이 없습니다. "
                self.assertEqual(lines[0], f"연동된 {said}연동된 VMware 인프라는 다음과 같습니다.", q)
                self.assertTrue(lines[1].startswith("연동된 인프라 9개 — VCF 9.x 환경 3개, vSphere 8.0 환경 2개, vSphere 7.0 환경 4개."), q)
                self.assertLessEqual(infra.wire_len(out), int(limit), (q, limit))
                shown = [r[1] for r in table(out["reply"])]
                self.assertEqual(shown, self.ORDER[:len(shown)])
                if limit == "2800":
                    self.assertEqual((shown, out["next"]), (self.ORDER, whole["next"]), q)
                    self.assertEqual(lines[-1], self.HINT)
                elif len(shown) < 9:                             # the list's own shrinking, said
                    self.assertIn(f"인프라 9개 중 {len(shown)}개 표시", out["reply"])

    @main_vcf_answer
    def test_each_of_the_nine_answers_itself_by_its_name(self):
        for name, (kind, vcenters) in self.estate.items():
            for q in (f"{name} 인프라 현황 보여줘", f"{name.split('.')[0]} 인프라 현황 보여줘"):
                self.forget()
                out = self.gw.ask("ops_query", q)
                reply = without_topology(out["reply"])
                self.assertEqual(reply.split("\n")[0],
                                 f"**{name} 인프라 현황** — {kind}, vCenter {len(vcenters)}개, 항목별.", q)
                rows = table(reply)
                self.assertEqual(len(rows), 5 * len(vcenters), reply)
                self.assertEqual({r[1].split(" ")[0] for r in rows}, {label for label, _ in vcenters}, q)
                # The version of every vCenter of it is the one that vCenter answered.
                self.assertEqual(out["used"]["calls"], f"{3 * len(vcenters)} read, 0 failed")
                mine = [vc for _, vc in vcenters]
                for vc in self.servers():
                    asks = len(LEGACY_ASKS if kind.startswith("vSphere") else TABLE_ASKS)
                    self.assertEqual((len(vc.calls), len(vc.info)), (asks, 1) if any(vc is m for m in mine) else (0, 0), q)
                self.assertLessEqual(infra.wire_len(out), 2800, q)
                self.assertEqual(self.gw.ops_calls, [])

    def test_the_versions_shown_are_the_chosen_infrastructures(self):
        rows = table(self.gw.ask("ops_query", "sddc-b 인프라 현황 보여줘")["reply"])[:3]
        self.assertEqual(rows, [["VCF", "ks-b-m01-vc (ks-b-m01)", "9.0.0.0 (24957454)", "연결됨"],
                                ["VCF", "ks-b-wld01-vc (ks-b-wld01)", "9.1.0.0 (24957454)", "연결됨"],
                                ["VCF", "ks-b-wld02-vc (ks-b-wld02)", "9.1.0.0 (24957454)", "연결됨"]])
        rows = table(self.gw.ask("ops_query", "ks-vcs7d 환경 현황 보여줘")["reply"])[:1]
        self.assertEqual(rows, [["레거시", "ks-vcs7d", "7.0.3.02000 (24957454)", "연결됨"]])

    def test_the_list_is_within_the_cap_at_2800_and_1500(self):
        with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "2800"}):
            out = self.gw.ask("ops_query", VMWARE)
        self.assertLessEqual(infra.wire_len(out), 2800)
        self.assertEqual((len(table(out["reply"])), len(out["next"])), (9, 4))
        self.assertIn(self.HINT, out["reply"])
        with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "1500"}):
            small = self.gw.ask("ops_query", VMWARE)
        self.assertLessEqual(infra.wire_len(small), 1500)
        # Rows before chips: all nine are still there, with the vCenters named and as many chips as fit.
        self.assertEqual([r[1] for r in table(small["reply"])], self.ORDER)
        self.assertEqual([r[2] for r in table(small["reply"])], [r[2] for r in table(out["reply"])])
        self.assertEqual(small.get("next", []), out["next"][:len(small.get("next", []))])

    def test_a_cap_under_nine_rows_says_how_many_and_names_some_of_the_rest(self):
        with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "1000"}):
            out = self.gw.ask("ops_query", VMWARE)
        self.assertLessEqual(infra.wire_len(out), 1000)
        reply = out["reply"]
        shown = [r[1] for r in table(reply)]
        self.assertTrue(0 < len(shown) < 9, reply)
        self.assertEqual(shown, self.ORDER[:len(shown)])
        self.assertNotIn("next", out)                            # chips went before any row
        self.assertNotIn("종류별로 보기", reply)                   # and so did the by-kind line
        # ... and the vCenters' names: a count stands for them.
        self.assertEqual([r[2] for r in table(reply)][:2], ["2대", "3대"])
        self.assertIn(f"인프라 9개 중 {len(shown)}개 표시(showing {len(shown)} of 9)", reply)
        line = next(ln for ln in reply.split("\n") if ln.startswith("표에 없는 인프라: "))
        rest = self.ORDER[len(shown):]
        # Named (three of them at most) when the names fit beside the rows, counted when they do not.
        self.assertIn(line.split(": ", 1)[1],
                      (", ".join(rest[:3]) + (f" 외 {len(rest) - 3}개" if len(rest) > 3 else ""), f"{len(rest)}개"))
        # The headline still counts all nine.
        self.assertIn("등록된 인프라 9개 — VCF 9.x 환경 3개, vSphere 8.0 환경 2개, vSphere 7.0 환경 4개", reply)

    def test_the_kinds_lists_stay_within_the_caps(self):
        for limit in ("2800", "1500", "1000"):
            with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": limit}):
                for q in ("7버전 환경 보여줘", "8.0 환경 보여줘", "VCF 9 환경 현황 보여줘", "6버전 환경 보여줘",
                          "레거시 환경 현황 보여줘", "sddc-b 인프라 현황 보여줘", "ks-vcs7a 인프라 현황 보여줘"):
                    out = self.gw.ask("ops_query", q)
                    self.assertTrue(is_infra(out), q)
                    self.assertLessEqual(infra.wire_len(out), int(limit), (q, limit))

    def test_vcf_item_by_item_lists_the_vcf_infrastructures_alone(self):
        out = self.gw.ask("ops_query", "VCF 인프라 항목별 현황")
        self.assertEqual(out["reply"].split("\n")[0],
                         "등록된 VCF 인프라 3개 — VCF 9.x 환경 3개. 어느 인프라의 현황을 볼까요?")
        self.assertEqual([r[1] for r in table(out["reply"])], self.ORDER[:3])
        self.assertEqual(out["next"], [f"{name} 인프라 현황 보여줘" for name in self.ORDER[:3]])
        for name, (kind, vcenters) in self.estate.items():
            for _, vc in vcenters:
                self.assertEqual(len(vc.info), 1 if kind == "VCF 9.x" else 0, name)


class TestTheShapesOfAnEstate(unittest.TestCase):
    """One infrastructure, no legacy, an unread version, shared names, a vCenter with no account."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, LAB_ENV)
        self.env.start()

    def tearDown(self):
        infra.configure([])
        self.env.stop()

    def test_one_infrastructure_leaves_the_vmware_sentence_to_operations(self):
        # The admin (11-14): a single VCF site keeps main's answer -- the round before turned it into five tables.
        gw = Gateway([])
        self.assertEqual(pre_route("ops_query", VMWARE, {}, None, MOUNTED), [])
        self.assertEqual(gw.ask("ops_query", VMWARE)["reply"], "Operations VCF fleet picture")
        self.assertFalse(is_infra(gw.ask("vcenter_query", VMWARE)))
        self.assertFalse(is_infra(gw.ask("ops_query", "등록된 인프라 목록 보여줘")))
        self.assertEqual((gw.vc.info, len(gw.ops_calls)), ([], 2))

    def test_the_one_infrastructure_is_still_answered_when_chosen(self):
        gw = Gateway([])
        for q in (ITEMS, "ks-ops 인프라 현황 보여줘", "VCF 환경만 보여줘", "9버전 환경 보여줘", "VCF 9 환경 현황 보여줘"):
            for tool in ("ops_query", "vcenter_query"):
                gw.ops_calls.clear()
                out = gw.ask(tool, q)
                # With the default (fleet picture on) Operations is asked -- R716-1: here it was not, and the answer
                # said it had failed. This stand-in answers without a picture, so the vCenter's own topology is on
                # top and its first line says exactly that; the tables under it are the ones there were.
                self.assertEqual(gw.ops_calls, FLEET_ASKS, q)
                self.assertEqual((out["used"]["topology"], out["used"]["fleet"]), ("drawn", "no chart"), q)
                self.assertEqual(out["reply"].split("\n")[0], f"**ks-ops.rainbow.lab 인프라 토폴로지** — VCF 9.x, {infra.infratopo.SHAPE}"
                                 "(VM 은 그리지 않음) — 플릿 구성도 대신 vCenter 의 토폴로지: Operations 답에 플릿 구성도가 없음. "
                                 "항목별 현황은 그림 아래.", q)
                self.assertNotIn("조회 실패", out["reply"], q)
                self.assertEqual(without_topology(out["reply"]).split("\n")[0],
                                 "**ks-ops.rainbow.lab 인프라 현황** — VCF 9.x, vCenter 1개, 항목별.", q)
                self.assertIn("⑤ 트리거된 알람", out["reply"])
                # No list to go back to, and "VCF 인프라 현황" is this very answer now: no chip to it, only the starting questions.
                self.assertEqual(out["next"], STARTERS[tool.split("_")[0]], q)
                with mock.patch.dict(os.environ, FLEET_OFF):
                    off = gw.ask(tool, q)
                self.assertEqual(without_topology(out["reply"]), off["reply"], q)
                self.assertEqual(off["next"], [infra.VCF_CHIP])       # main: Operations' picture is the other view
        self.assertEqual(gw.ops_calls, FLEET_ASKS)                    # the switched-off answer asked Operations nothing

    def test_re_qa_605_38_a_kind_the_one_infrastructure_is_not_is_that_infrastructure_under_two_sentences(self):
        # "vSphere 인프라 현황 보여줘" on a site with no legacy vCenter was one line where main drew
        # Operations' picture. The admin (11-14): say none is connected, then show the one there is.
        gw = Gateway([])
        chosen = gw.ask("ops_query", "VCF 환경만 보여줘")
        for q, label in (("vSphere 인프라 현황 보여줘", "vSphere"), ("vSphere 환경 보여줘", "vSphere"),
                         ("레거시 환경 현황 보여줘", "vSphere"), ("7버전 환경 보여줘", "7.x"), ("VCF 5 환경 보여줘", "VCF 5.x")):
            for tool in ("ops_query", "vcenter_query"):
                out = gw.ask(tool, q)
                lines = out["reply"].split("\n")
                self.assertEqual(lines[0], f"연동된 {label} 환경이 없습니다. 연동된 VMware 인프라는 다음과 같습니다.", q)
                self.assertEqual("\n".join(lines[1:]), chosen["reply"], q)
                # No list to go to, and the VCF chip is this answer: only the starting questions of the tool asked.
                self.assertEqual(out["next"], STARTERS[tool.split("_")[0]], q)
                self.assertEqual((out["used"]["none"], out["used"]["infra"]), (label, "ks-ops.rainbow.lab"))
                # Operations was asked and answered without a picture: said so, never as a failure (R716-1).
                self.assertEqual(out["used"]["fleet"], "no chart", q)
                self.assertNotIn("조회 실패", out["reply"], q)
                self.assertLessEqual(infra.wire_len(out), 2800)
        self.assertEqual(gw.ops_calls, FLEET_ASKS * 11)
        # The sentences that are not a kind are main's, as before.
        for q in (VMWARE, "인프라 목록 보여줘", "VMware 인프라 목록 보여줘", "VCF 인프라 현황 보여줘"):
            self.assertEqual(gw.ask("ops_query", q)["reply"], "Operations VCF fleet picture", q)

    def test_two_vcf_instances_asked_for_vsphere_are_the_list_under_two_sentences(self):
        gw = Gateway([primary_target("ks-vcs9-mgmt.rainbow.lab", instance="sddc-a.rainbow.lab"),
                      vcf_target("ks-b-m01-vc.rainbow.lab", "ks-b-m01", "sddc-b.rainbow.lab", version="9.1.0.0")])
        out = gw.ask("ops_query", "vSphere 환경 보여줘")
        lines = out["reply"].split("\n")
        self.assertEqual(lines[:2], ["연동된 vSphere 환경이 없습니다. 연동된 VMware 인프라는 다음과 같습니다.",
                                     "연동된 인프라 2개 — VCF 9.x 환경 2개. 어느 인프라의 현황을 볼까요?"])
        self.assertEqual([r[1] for r in table(out["reply"])], ["sddc-b.rainbow.lab", "sddc-a.rainbow.lab"])
        self.assertEqual(out["next"], ["sddc-b.rainbow.lab 인프라 현황 보여줘", "sddc-a.rainbow.lab 인프라 현황 보여줘"])
        # Each vCenter was asked its version once: the family alone needs no reading to find none.
        self.assertEqual((len(gw.vc.info), gw.vc.calls), (1, []))

    def test_two_vcf_instances_and_no_legacy_are_a_list(self):
        gw = Gateway([primary_target("ks-vcs9-mgmt.rainbow.lab", instance="sddc-a.rainbow.lab"),
                      vcf_target("ks-a-wld01-vc.rainbow.lab", "ks-a-wld01", "sddc-a.rainbow.lab"),
                      vcf_target("ks-b-m01-vc.rainbow.lab", "ks-b-m01", "sddc-b.rainbow.lab", version="9.1.0.0")],
                     version="9.0.2.0")
        self.assertFalse(infra.has_legacy())
        out = gw.ask("ops_query", VMWARE)
        self.assertEqual(out["reply"].split("\n")[0], "등록된 인프라 2개 — VCF 9.x 환경 2개. 어느 인프라의 현황을 볼까요?")
        self.assertEqual(table(out["reply"]),
                         [["VCF 9.x", "sddc-b.rainbow.lab", "ks-b-m01-vc", "9.1.0.0", "연결됨"],
                          ["VCF 9.x", "sddc-a.rainbow.lab", "2대: ks-m01:ks-vcs9-mgmt, ks-a-wld01:ks-a-wld01-vc",
                           "9.0.1.0~9.0.2.0", "연결됨"]])
        self.assertEqual(out["next"], ["sddc-b.rainbow.lab 인프라 현황 보여줘", "sddc-a.rainbow.lab 인프라 현황 보여줘"])
        self.assertEqual(gw.ops_calls, [])
        self.assertEqual(gw.ask("ops_query", "VCF 인프라 현황 보여줘")["reply"], "Operations VCF fleet picture")

    def test_one_vcf_instance_with_two_vcenters_is_one_infrastructure(self):
        gw = Gateway([primary_target("ks-vcs9-mgmt.rainbow.lab"), vcf_target()])
        self.assertEqual(pre_route("ops_query", VMWARE, {}, None, MOUNTED), [])
        reply = gw.ask("ops_query", ITEMS)["reply"]
        self.assertIn("**sddc-a.lab 인프라 현황** — VCF 9.x, vCenter 2개, 항목별.", reply)
        self.assertIn("| VCF | ks-wld01-vc01 (ks-wld01) | 9.0.1.0 (24957454) | 연결됨 |", reply)
        self.assertIn("| VCF | ks-vcs9-mgmt (ks-m01) | 9.0.1.0 (24957454) | 연결됨 |", reply)

    def test_the_only_infrastructure_is_legacy_when_the_env_says_so(self):
        with mock.patch.dict(os.environ, {"BRCM_PRIMARY_PLATFORM": "legacy", "VC_HOST": "ks-vcs7.rainbow.lab"}):
            gw = Gateway([], version="7.0.3.01800")
            self.assertTrue(infra.has_legacy())
            self.assertFalse(is_infra(gw.ask("vcenter_query", VMWARE)))
            for q in ("ks-vcs7 인프라 현황 보여줘", "vSphere 환경 현황", "7버전 환경 보여줘"):
                out = gw.ask("vcenter_query", q)
                self.assertIn("**ks-vcs7.rainbow.lab 인프라 현황** — vSphere 7.0, vCenter 1개", out["reply"], q)
                self.assertIn("| 레거시 | ks-vcs7 |", out["reply"])
                self.assertEqual(out["next"], STARTERS["vcenter"])
            # QA 605-6: VCF alone was asked and nothing is VCF -- never tables with no row. Since the
            # admin's 11-14 decision: that none is VCF, then the one infrastructure there is.
            mine = gw.ask("vcenter_query", "vSphere 환경 현황")["reply"]
            for q in (ITEMS, "VCF 환경만 보여줘", "VCF 9 환경 현황 보여줘"):
                out = gw.ask("ops_query", q)
                label = "VCF 9.x" if "9" in q else "VCF"
                self.assertEqual(without_topology(out["reply"]),
                                 f"연동된 {label} 환경이 없습니다. 연동된 VMware 인프라는 다음과 같습니다.\n" + without_topology(mine), q)
                # The sentence that says no VCF is connected stays first (re-QA 605-45); the topology right under it.
                self.assertEqual(topology_at(out["reply"]), 1, q)
                self.assertEqual(out["next"], STARTERS["ops"])      # only the starting questions: no chip to a VCF picture

    def test_an_infrastructure_whose_version_was_not_read_stays_last_and_says_so(self):
        dead = legacy_target("ks-vcs8.rainbow.lab", down=True)
        gw = Gateway([dead, legacy_target()])
        out = gw.ask("ops_query", VMWARE)
        reply = out["reply"]
        self.assertEqual(reply.split("\n")[0],
                         "등록된 인프라 3개 — VCF 9.x 환경 1개, vSphere 7.0 환경 1개, vSphere (버전 읽지 못함) 환경 1개. "
                         "어느 인프라의 현황을 볼까요?")
        self.assertEqual(table(reply)[-1], ["vSphere (버전 읽지 못함)", "ks-vcs8.rainbow.lab", "ks-vcs8", "읽지 못함", "읽지 못함"])
        self.assertEqual([r[1] for r in table(reply)],
                         ["ks-ops.rainbow.lab (Operations)", "ks-vcs7.rainbow.lab", "ks-vcs8.rainbow.lab"])
        self.assertNotIn("8.0", reply)                           # the name is not a version
        self.assertEqual(out["next"][-1], "ks-vcs8.rainbow.lab 인프라 현황 보여줘")
        self.assertEqual(out["used"]["calls"], "2 read, 1 failed")
        self.assertEqual(out["used"]["read"], {"ks-vcs8.rainbow.lab": "unread"})
        # Asked for, it is still an answer: rows that say they were not read.
        one = gw.ask("ops_query", out["next"][-1])
        self.assertIn("**ks-vcs8.rainbow.lab 인프라 현황** — vSphere (버전 읽지 못함), vCenter 1개", one["reply"])
        self.assertIn("| 레거시 | ks-vcs8 | - | 읽지 못함: 조회가 실패해 읽지 못함 |", one["reply"])
        self.assertEqual(one["used"]["read"], {"ks-vcs8.rainbow.lab": "unread"})

    def test_a_version_is_never_chosen_for_an_infrastructure_that_did_not_say_it(self):
        gw = Gateway([legacy_target("ks-vcs8.rainbow.lab", down=True), legacy_target()])
        # It may be an 8: not listed as one, not passed over in silence.
        out = gw.ask("ops_query", "8버전 환경 보여줘")
        # re-QA 605-45: the first sentence is all a small model may pass on -- it must not say "none".
        self.assertEqual(out["reply"].split("\n")[:2],
                         ["연동된 8.x 환경을 확인하지 못했습니다 — 버전을 읽지 못한 인프라 1개: ks-vcs8.rainbow.lab. "
                          "연동된 VMware 인프라는 다음과 같습니다.",
                          "연동된 인프라 3개 — VCF 9.x 환경 1개, vSphere 7.0 환경 1개, vSphere (버전 읽지 못함) 환경 1개. "
                          "어느 인프라의 현황을 볼까요?"])
        self.assertNotIn("없습니다", out["reply"])
        self.assertEqual(out["used"]["none"], "8.x: not confirmed, 1 unread")
        self.assertEqual(len(table(out["reply"])), 3)
        # One 7 was read, but the unread one may be another: the list, with the line, not that one's tables.
        out = gw.ask("ops_query", "7버전 환경 보여줘")
        lines = out["reply"].split("\n")
        # re-QA 605-53: the count is of those read, and the first sentence says so itself.
        self.assertEqual(lines[0], "등록된 인프라 3개 중 7.x 환경 1개(버전을 읽지 못한 1개 제외) — vSphere 7.0 환경 1개. "
                                   "어느 인프라의 현황을 볼까요?")
        self.assertEqual(lines[1], "버전을 읽지 못해 종류를 모르는 인프라 1개는 뺌: ks-vcs8.rainbow.lab")
        self.assertEqual([r[1] for r in table(out["reply"])], ["ks-vcs7.rainbow.lab"])
        # The VCF family is known without a version: the unread vSphere one is not in question.
        out = gw.ask("ops_query", "VCF 9 환경 현황 보여줘")
        self.assertIn("**ks-ops.rainbow.lab 인프라 현황** — VCF 9.x", out["reply"])
        # (Another estate, so last.) Every version read and none of them a 6: that is known.
        out = Gateway([legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400"), legacy_target()]).ask("ops_query", "6버전 환경 보여줘")
        self.assertEqual(out["reply"].split("\n")[0], "연동된 6.x 환경이 없습니다. 연동된 VMware 인프라는 다음과 같습니다.")
        self.assertEqual(out["used"]["none"], "6.x")

    def test_re_qa_605_45_unconfirmed_stays_within_the_caps_and_is_never_a_flat_none(self):
        lab = [primary_target("ks-vcs9-mgmt.rainbow.lab", instance=SDDC), legacy_target(down=True),
               legacy_target("ks-vcs8.rainbow.lab", down=True)]
        for limit in ("2800", "1500", "1000"):
            with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": limit}):
                gw = Gateway(lab, version="9.1.1.0")
                for q, label in (("7버전 환경 보여줘", "7.x"), ("vSphere 8 환경 보여줘", "vSphere 8.x")):
                    out = gw.ask("ops_query", q)
                    lines = out["reply"].split("\n")
                    self.assertEqual(lines[0], f"연동된 {label} 환경을 확인하지 못했습니다 — 버전을 읽지 못한 인프라 2개: "
                                               "ks-vcs7.rainbow.lab, ks-vcs8.rainbow.lab. 연동된 VMware 인프라는 다음과 같습니다.", q)
                    self.assertTrue(lines[1].startswith("연동된 인프라 3개 — "), q)
                    self.assertNotIn("없습니다", out["reply"], q)
                    self.assertEqual(len(table(out["reply"])), 3, (q, limit))
                    self.assertEqual(out["used"]["none"], f"{label}: not confirmed, 2 unread")
                    self.assertLessEqual(infra.wire_len(out), int(limit), (q, limit))
                # The VCF family is known from the configuration: the unread vSphere ones are not in question.
                self.assertEqual(gw.ask("ops_query", "VCF 5 환경 보여줘")["reply"].split("\n")[0],
                                 "연동된 VCF 5.x 환경이 없습니다. 연동된 VMware 인프라는 다음과 같습니다.")
                # The one infrastructure there is did not answer: its tables under the same first sentence.
                solo = Gateway([], down=True).ask("ops_query", "7버전 환경 보여줘")
                self.assertTrue(without_topology(solo["reply"]).startswith(
                    "연동된 7.x 환경을 확인하지 못했습니다 — 버전을 읽지 못한 인프라 1개: ks-ops.rainbow.lab. "
                    "연동된 VMware 인프라는 다음과 같습니다.\n"
                    "**ks-ops.rainbow.lab 인프라 현황** — VCF (버전 읽지 못함), vCenter 1개, "), solo["reply"][:200])
                # The topology line says what each source did: Operations answered without a picture (it was asked --
                # R716-1 had "Operations 조회 실패" here with no call made), the vCenter did not answer.
                self.assertEqual(solo["reply"].split("\n")[1], "**ks-ops.rainbow.lab 인프라 토폴로지** — VCF (버전 읽지 못함), 토폴로지를 "
                                 "읽지 못함: 플릿 구성도는 Operations 답에 플릿 구성도가 없음, vCenter 토폴로지는 조회가 실패해 읽지 못함. "
                                 "항목별 현황은 아래.")
                self.assertLessEqual(infra.wire_len(solo), int(limit), limit)

    def test_a_vcf_instance_none_of_whose_vcenters_answered_is_vcf_unread_after_the_read_ones(self):
        gw = Gateway([vcf_target("ks-b-m01-vc.rainbow.lab", "ks-b-m01", "sddc-b.rainbow.lab", down=True),
                      legacy_target()])
        rows = table(gw.ask("ops_query", VMWARE)["reply"])
        self.assertEqual([r[:2] for r in rows], [["VCF 9.x", "ks-ops.rainbow.lab (Operations)"],
                                                 ["vSphere 7.0", "ks-vcs7.rainbow.lab"],
                                                 ["VCF (버전 읽지 못함)", "sddc-b.rainbow.lab"]])

    def test_a_vcenter_that_refuses_the_login_has_no_kind(self):
        row = infra.list_row(infra.Infra("ks-vcs8.rainbow.lab", infra.LEGACY, [infra.Site("ks-vcs8", infra.LEGACY, call=1)]),
                             [infra.read_info({"vcenter": {"authenticated": False, "error": "401"}})])
        self.assertEqual((row.kind, row.versions, row.state), ("vSphere (버전 읽지 못함)", "읽지 못함", "연결·로그인 실패"))

    def test_a_legacy_vcenter_with_no_copy_says_it_was_not_connected(self):
        gw = Gateway([legacy_target(connected=False)])
        out = gw.ask("ops_query", VMWARE)
        self.assertEqual(table(out["reply"])[-1],
                         ["vSphere (버전 읽지 못함)", "ks-vcs7.rainbow.lab", "ks-vcs7", "-", "연결 안 됨(계정 없음)"])
        # Re-QA 605-33: chosen, it is the vCenter's row and one line -- not four tables with no row.
        reply = gw.ask("ops_query", "ks-vcs7 인프라 현황 보여줘")["reply"]
        self.assertIn("| 레거시 | ks-vcs7 | - | 연결 안 됨(계정 없음) |", reply)
        self.assertEqual(reply.split("\n")[-1], "vCenter 계정이 없어 ②~⑤(클러스터·호스트, 가상 머신, 스토리지, 알람)는 읽지 못함.")
        self.assertEqual(len(table(reply)), 1)
        for mark in ("**②", "**③", "**④", "**⑤"):
            self.assertNotIn(mark, reply)

    def test_re_qa_605_30_a_domain_sddc_manager_gave_no_account_for_is_still_listed(self):
        bare = fleet.Target(fleet.Domain(instance="sddc-c.rainbow.lab", name="ks-c-m01", kind="MANAGEMENT"))
        also = fleet.Target(fleet.Domain(instance="sddc-b.rainbow.lab", name="ks-b-wld09", kind="VI"))
        gw = Gateway([vcf_target("ks-b-m01-vc.rainbow.lab", "ks-b-m01", "sddc-b.rainbow.lab"), also, bare, legacy_target()])
        out = gw.ask("ops_query", VMWARE)
        rows = {r[1]: r for r in table(out["reply"])}
        self.assertEqual(len(rows), 4)
        # The instance whose only domain has no account does not vanish; its vCenter is not guessed.
        self.assertEqual(rows["sddc-c.rainbow.lab"], ["VCF (버전 읽지 못함)", "sddc-c.rainbow.lab", "-", "-", "연결 안 됨(계정 없음)"])
        self.assertEqual(rows["sddc-b.rainbow.lab"],
                         ["VCF 9.x", "sddc-b.rainbow.lab", "2대: ks-b-m01:ks-b-m01-vc, ks-b-wld09:-", "9.0.1.0", "2대 중 1대 연결됨"])
        reply = gw.ask("ops_query", "sddc-b 인프라 현황 보여줘")["reply"]
        self.assertIn("VCF 9.x, vCenter 2개", reply)
        # Re-QA 605-43: the vCenter is not known, so the cell does not put the domain's name in its place.
        self.assertIn("| VCF | - (ks-b-wld09) | - | 연결 안 됨(계정 없음) |", reply)
        reply = gw.ask("ops_query", "sddc-c 인프라 현황 보여줘")["reply"]
        self.assertIn("| VCF | - (ks-c-m01) | - | 연결 안 됨(계정 없음) |", reply)
        self.assertNotIn("**②", reply)

    def test_some_of_an_instances_vcenters_down_is_counted_in_the_row(self):
        gw = Gateway([primary_target("ks-vcs9-mgmt.rainbow.lab"), vcf_target(down=True), legacy_target()])
        rows = table(gw.ask("ops_query", VMWARE)["reply"])
        self.assertEqual(rows[0], ["VCF 9.x", "sddc-a.lab", "2대: ks-m01:ks-vcs9-mgmt, ks-wld01:ks-wld01-vc01",
                                   "9.0.1.0", "2대 중 1대 연결됨"])

    def test_re_qa_605_28_newest_first_is_by_the_whole_version(self):
        def row(name, platform, release):
            one = infra.Infra(name, platform, [infra.Site(name, platform, call=1)])
            return infra.list_row(one, [{"release": release, "connected": True}] if release else [{"error": "x"}])
        rows = [row("b", infra.VCF, "9.0.2.0"), row("z", infra.LEGACY, "9.1.5.0"), row("a", infra.VCF, "9.1.0.0"),
                row("c", infra.VCF, "9.1.1.0"), row("e", infra.LEGACY, "8.0.3.00400"), row("d", infra.LEGACY, "8.0.3.00400"),
                row("f", infra.VCF, ""), row("g", infra.LEGACY, "10.0.0.0"), row("h", infra.LEGACY, "8.1.0.0")]
        got = [r.infra.name for r in sorted(rows, key=lambda r: r.order)]
        # 10 first; within 9, VCF before vSphere and 9.1.1 > 9.1.0 > 9.0.2; the name only breaks a tie; unread last.
        self.assertEqual(got, ["g", "c", "a", "b", "z", "h", "d", "e", "f"])

    def test_re_qa_605_29_the_version_of_several_vcenters_is_the_highest_or_the_range(self):
        def versions(*releases):
            sites = [infra.Site(f"vc{i}", infra.VCF, f"d{i}", call=1) for i in range(len(releases))]
            return infra.list_row(infra.Infra("sddc", infra.VCF, sites),
                                  [{"release": r, "connected": True} if r else {"error": "x"} for r in releases])
        self.assertEqual(versions("9.0.0.0", "9.1.1.0", "9.0.2.0").versions, "9.0.0.0~9.1.1.0")
        self.assertEqual(versions("9.1.1.0", "9.1.1.0").versions, "9.1.1.0")
        self.assertEqual(versions("9.1.1.0", "", "9.0.0.0").versions, "9.0.0.0~9.1.1.0")
        self.assertEqual(versions("9.1.1.0", "9.0.0.0").kind, "VCF 9.x")
        self.assertEqual(versions("", "").versions, "읽지 못함")

    def test_the_vcenter_column_names_four_and_counts_the_rest(self):
        sites = [infra.Site(f"ks-w{i}-vc", infra.VCF, f"ks-w{i}", call=1) for i in range(6)]
        many = infra.Infra("sddc-a.lab", infra.VCF, sites)
        self.assertEqual(infra.vcenters_cell(many), "6대: ks-w0:ks-w0-vc, ks-w1:ks-w1-vc, ks-w2:ks-w2-vc, ks-w3:ks-w3-vc 외 2")
        self.assertEqual(infra.vcenters_cell(many, brief=True), "6대")
        # One domain: the vCenter alone. A vSphere infrastructure: the vCenter itself.
        self.assertEqual(infra.vcenters_cell(infra.Infra("sddc-a.lab", infra.VCF, sites[:1])), "ks-w0-vc")
        self.assertEqual(infra.vcenters_cell(infra.Infra("ks-vcs7.lab", infra.LEGACY, [infra.Site("ks-vcs7", infra.LEGACY)])),
                         "ks-vcs7")

    def test_four_infrastructures_or_one_kind_get_no_by_kind_line(self):
        gw = Gateway([legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400"), legacy_target(),
                      legacy_target("ks-vcs7b.rainbow.lab")])
        self.assertNotIn("종류별로 보기", gw.ask("ops_query", VMWARE)["reply"])           # four: every one has a chip
        gw = Gateway([legacy_target(f"ks-vcs7{c}.rainbow.lab") for c in "abcde"], version="7.0.3.01800")
        with mock.patch.dict(os.environ, {"BRCM_PRIMARY_PLATFORM": "legacy", "VC_HOST": "ks-vcs7.rainbow.lab"}):
            out = gw.ask("ops_query", VMWARE)
        self.assertEqual(len(table(out["reply"])), 6)
        self.assertNotIn("종류별로 보기", out["reply"])                                  # six of one kind
        # A kind whose version was not read has no sentence to choose it by.
        gw = Gateway([legacy_target(f"ks-vcs7{c}.rainbow.lab") for c in "abc"]
                     + [legacy_target("ks-vcs8.rainbow.lab", down=True)])
        self.assertEqual(gw.ask("ops_query", VMWARE)["reply"].split("\n")[-1],
                         "종류별로 보기: 'VCF 9.x 환경 보여줘', 'vSphere 7.0 환경 보여줘'")

    def test_re_qa_605_32_the_list_stays_within_the_cap_at_the_extremes(self):
        # Nine long names none of which answers, at 1,000 (was 1,108); twenty-seven at 1,500 (was 1,654).
        long9 = [legacy_target(f"ks-datacenter-seoul-vcenter-legacy-{i:02d}.infra.rainbow.lab", down=True) for i in range(8)]
        many = [legacy_target(f"ks-vcs7-{i:02d}.rainbow.lab", version=f"7.0.{i % 4}.0") for i in range(26)]
        for targets, limit, total in ((long9, "1000", 9), (many, "1500", 27), (many, "1000", 27), (long9, "1500", 9)):
            with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": limit}):
                gw = Gateway(targets, down=targets is long9)
                out = gw.ask("ops_query", VMWARE)
            self.assertLessEqual(infra.wire_len(out), int(limit), (limit, total))
            reply = out["reply"]
            self.assertIn(f"등록된 인프라 {total}개 — ", reply)
            shown = len(table(reply))
            self.assertTrue(0 < shown < total, (limit, total, reply))
            self.assertIn(f"인프라 {total}개 중 {shown}개 표시(showing {shown} of {total})", reply)
            # What is left out is named in part or counted, never unsaid.
            self.assertRegex(reply, rf"표에 없는 인프라: (?:[^\n]+ 외 {total - shown - 3}|{total - shown})개(?:\n|$)")

    def test_re_qa_605_52_a_list_of_one_row_stays_within_the_cap(self):
        # One vSphere 8.0 that answers, six long names that do not, and the patch / update note: a list of
        # one row had no step left to take and was 15 to 57 chars over 1,000.
        dead = [legacy_target(f"seoul-legacy-vcenter7-{i:02d}.corp.example.lab", down=True) for i in range(6)]
        estate = [legacy_target("hq-vc8-a.corp.lab", version="8.0.3.00500")] + dead
        for q, note in (("vSphere 8.0.1 환경 현황", "패치 자리(8.0.1)는 가리지 않고 8.0 환경 전체를 보여줌."),
                        ("vSphere 8.0.3 U3 환경 현황", "패치 자리(8.0.3)·업데이트(U3)는 가리지 않고 8.0 환경 전체를 보여줌.")):
            with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "1000"}):
                out = Gateway(estate).ask("ops_query", q)
            self.assertLessEqual(infra.wire_len(out), 1000, q)
            lines = out["reply"].split("\n")
            self.assertEqual(lines[:3], ["등록된 인프라 8개 중 vSphere 8.0 환경 1개(버전을 읽지 못한 6개 제외). "
                                         "어느 인프라의 현황을 볼까요?", note,
                                         "버전을 읽지 못해 종류를 모르는 인프라 6개는 뺌."], q)
            self.assertEqual([r[1] for r in table(out["reply"])], ["hq-vc8-a.corp.lab"], q)
            self.assertEqual(out["used"]["calls"], "2 read, 6 failed")
            # The last step: used.read as a count too.
            with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "800"}):
                tight = Gateway(estate).ask("ops_query", q)
            self.assertLessEqual(infra.wire_len(tight), 800, q)
            self.assertEqual(tight["reply"], out["reply"], q)
            self.assertEqual(tight["used"]["read"], {"…": "vCenter 6대"})
        # With room, the names: the count alone is what a tight cap leaves.
        with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "2800"}):
            out = Gateway(estate).ask("ops_query", "vSphere 8.0.1 환경 현황")
        self.assertIn("버전을 읽지 못해 종류를 모르는 인프라 6개는 뺌: seoul-legacy-vcenter7-00.corp.example.lab, ", out["reply"])
        self.assertEqual(len(out["used"]["read"]), 5)

    def test_two_vcenters_of_one_short_name_are_two_infrastructures(self):
        # Re-QA 605-23: ks-vc01.site-a and ks-vc01.site-b shared a key ("6 read, 0 failed" with one dead)
        # and a row label.
        gw = Gateway([legacy_target("ks-vc01.site-a.lab"), legacy_target("ks-vc01.site-b.lab", down=True)])
        out = gw.ask("ops_query", VMWARE)
        self.assertEqual([r[1] for r in table(out["reply"])],
                         ["ks-ops.rainbow.lab (Operations)", "ks-vc01.site-a.lab", "ks-vc01.site-b.lab"])
        self.assertEqual(out["used"]["calls"], "2 read, 1 failed")
        self.assertEqual(out["used"]["read"], {"ks-vc01.site-b.lab": "unread"})
        # The FQDN picks one, and its row is the FQDN: the short name is not a label of one vCenter.
        one = gw.ask("ops_query", "ks-vc01.site-a.lab 인프라 현황 보여줘")
        self.assertIn("**ks-vc01.site-a.lab 인프라 현황** — vSphere 7.0", one["reply"])
        self.assertIn("| 레거시 | ks-vc01.site-a.lab | 188 | 125 | 63 |", one["reply"])
        self.assertEqual(one["used"]["calls"], "3 read, 0 failed")
        dead = gw.ask("ops_query", "ks-vc01.site-b.lab 인프라 현황 보여줘")
        self.assertEqual((dead["used"]["calls"], dead["used"]["read"]), ("0 read, 3 failed", {"ks-vc01.site-b.lab": "unread"}))
        # The short name alone names both: the two of them, and how to say which.
        both = gw.ask("ops_query", "ks-vc01 인프라 현황 보여줘")
        self.assertTrue(both["reply"].startswith("'ks-vc01' 이름의 인프라 2개 — "), both["reply"])
        self.assertEqual([r[1] for r in table(both["reply"])], ["ks-vc01.site-a.lab", "ks-vc01.site-b.lab"])
        self.assertEqual(both["next"], ["ks-vc01.site-a.lab 인프라 현황 보여줘", "ks-vc01.site-b.lab 인프라 현황 보여줘"])
        # As the name argument it picks neither.
        self.assertFalse(is_infra(gw.ask("ops_query", "인프라 현황 보여줘", name="ks-vc01")))

    def test_two_vcenters_of_one_short_name_in_one_instance_are_two_rows_and_two_keys(self):
        gw = Gateway([vcf_target("ks-vc01.site-a.lab", "ks-a", "sddc-b.lab"),
                      vcf_target("ks-vc01.site-b.lab", "ks-b", "sddc-b.lab", down=True)])
        out = gw.ask("ops_query", "sddc-b 인프라 현황 보여줘")
        self.assertEqual(out["used"]["calls"], "3 read, 3 failed")
        self.assertEqual(out["used"]["read"], {"ks-vc01.site-b.lab": "unread"})
        self.assertIn("| VCF | ks-vc01.site-a.lab (ks-a) | 9.0.1.0 (24957454) | 연결됨 |", out["reply"])
        self.assertIn("| VCF | ks-vc01.site-b.lab (ks-b) | - | 읽지 못함", out["reply"])

    def test_no_chip_for_an_infrastructure_a_sentence_cannot_name(self):
        # No VC_HOST and no Operations: the mounted vCenter's placeholder name would open nothing.
        with mock.patch.dict(os.environ, {"VC_HOST": "", "OPS_HOST": "", "API_HOST": ""}):
            gw = Gateway([legacy_target()])
            out = gw.ask("ops_query", VMWARE)
        self.assertEqual([r[1] for r in table(out["reply"])], ["vcenter (vCenter)", "ks-vcs7.rainbow.lab"])
        self.assertEqual(out["next"], ["ks-vcs7.rainbow.lab 인프라 현황 보여줘"])


class TestOneInfrastructureWithinTheCap(unittest.TestCase):
    """A VCF instance with many vCenters: the five tables, then one table, then as many rows as fit -- said."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, LAB_ENV)
        self.env.start()

    def tearDown(self):
        infra.configure([])
        self.env.stop()

    @staticmethod
    def many(n):
        """One VCF instance of n vCenters as a large site reads: long names, every one with alarms whose
        names are long (the shape QA 605-2 measured 2,920 chars with at 7)."""
        read = []
        for i in range(n):
            site = infra.Site(f"ks-wld{i:02d}-vc01", infra.VCF, f"ks-wld{i:02d}", call=lambda *a: None,
                              host=f"ks-wld{i:02d}-vc01.rainbow.lab")
            ov = {"vms": 1188 + i, "on": 1025, "off": 163 + i, "datacenters": 1, "clusters": 12, "hosts": 164,
                  "datastores": 36, "capacity_gb": 894230.0, "free_gb": 236080.0, "free_pct": 26.4, "floor": False}
            al = {"red": 11, "yellow": 23, "top": "Host connection and power state (esx11.rainbow.lab)"}
            read.append((site, ov, al, {"version": "9.0.1.0 (24957454)", "release": "9.0.1.0", "connected": True}))
        return infra.Infra("ks-ops.rainbow.lab", infra.VCF, [s for s, *_ in read]), read

    @staticmethod
    def rows(reply):
        return [r[1].split(" ")[0] for r in table(reply)]

    @staticmethod
    def instance(n, down=False):
        """A gateway whose mounted vCenter is the management domain of an instance with n vCenters in all."""
        targets = [primary_target("ks-vcs9-mgmt.rainbow.lab")]
        targets += [vcf_target(f"ks-wld{i:02d}-vc01.rainbow.lab", f"ks-wld{i:02d}", down=down) for i in range(1, n)]
        return Gateway(targets, down=down), targets

    def test_a_small_cap_drops_the_alarm_names_before_any_row(self):
        site = infra.Site("ks-vcs7", infra.LEGACY, call=lambda *a: None)
        ov = {"vms": 3, "on": 2, "off": 1, "datacenters": 1, "clusters": 1, "hosts": 2, "datastores": 1}
        al = {"red": 1, "yellow": 0, "top": "Host connection and power state (esx01.rainbow.lab)" * 3}
        read = [(site, ov, al, {"version": "7.0.3", "release": "7.0.3", "connected": True})]
        one = infra.Infra("ks-vcs7.rainbow.lab", infra.LEGACY, [site])
        full = infra.build(one, read, limit=99999)
        small = infra.build(one, read, limit=infra.wire_len(full) - 10)
        self.assertIn("대표 알람", full["reply"])
        self.assertNotIn("대표 알람", small["reply"])
        self.assertIn("| 레거시 | ks-vcs7 | 1 | 0 |", small["reply"])

    def test_many_vcenters_stay_within_the_cap(self):
        # QA 605-2: the last resort had no cap, so 7 vCenters answered 2,920 chars and 12 answered 5,373.
        for n in (7, 9, 12):
            one, read = self.many(n)
            out = infra.build(one, read, limit=2800)
            self.assertLessEqual(infra.wire_len(out), 2800, n)
            shown = self.rows(out["reply"])
            self.assertTrue(shown, n)
            if len(shown) < n:                                   # never cut silently
                self.assertIn(f"{n}개 중 {len(shown)}개 표시(showing {len(shown)} of {n})", out["reply"])
            self.assertIn(f"VCF 9.x, vCenter {n}개", out["reply"])

    def test_a_cap_too_small_for_every_vcenter_says_how_many_and_names_the_rest(self):
        # Re-QA 605-17: the vCenters left out are named, not "ask by name".
        one, read = self.many(12)
        out = infra.build(one, read, limit=1500)
        self.assertLessEqual(infra.wire_len(out), 1500)
        reply = out["reply"]
        shown = self.rows(reply)
        self.assertRegex(reply, r"12개 중 (\d+)개 표시\(showing \1 of 12\)")
        self.assertEqual(shown[0], "ks-wld00-vc01")
        line = next(ln for ln in reply.split("\n") if ln.startswith("표에 없는 vCenter: "))
        rest = [s.name for s in one.sites][len(shown):]
        # A row before a name (re-QA 605-42): every name when they fit beside the rows, some, or their count.
        self.assertIn(line.split(": ", 1)[1],
                      (", ".join(rest), ", ".join(rest[:3]) + f" 외 {len(rest) - 3}개", f"{len(rest)}개"))

    def test_re_qa_605_42_fourteen_long_named_vcenters_fit_1000(self):
        # 1,085 chars against 1,000 (1,346 when none answered): the names of what was not read or not
        # shown were listed whole.
        for down in (False, True):
            sites = [infra.Site(f"pusan-workload{i:02d}-vcenter", infra.VCF, f"pusan-workload-domain{i:02d}",
                                call=lambda *a: None, host=f"pusan-workload{i:02d}-vcenter.corp.example.lab")
                     for i in range(14)]
            one = infra.Infra("sddc-manager-pusan.corp.example.lab", infra.VCF, sites)
            ok = ({"vms": 1188, "on": 1025, "off": 163, "datacenters": 1, "clusters": 12, "hosts": 164, "datastores": 36,
                   "capacity_gb": 894230.0, "free_gb": 236080.0, "free_pct": 26.4, "floor": False},
                  {"red": 11, "yellow": 23, "top": "Host connection and power state (esx11.rainbow.lab)"},
                  {"version": "9.0.1.0 (24957454)", "release": "9.0.1.0", "connected": True})
            bad = ({"error": "x"},) * 3
            read = [(s,) + (bad if down else ok) for s in sites[:infra.MAX_SITES]]
            asked = {f"{s.host}:{k}": "failed" if down else "ok" for s in sites[:infra.MAX_SITES] for k in ("overview", "alarms", "info")}
            out = infra.build(one, read, sites[infra.MAX_SITES:], asked, limit=1000, estate=[one, one])
            self.assertLessEqual(infra.wire_len(out), 1000, down)
            reply = out["reply"]
            self.assertIn("vCenter 14개", reply)
            shown = len(self.rows(reply))
            self.assertTrue(0 < shown < 12, reply)
            self.assertIn(f"12개 중 {shown}개 표시(showing {shown} of 12)", reply)
            self.assertRegex(reply, r"읽지 않은 vCenter: (?:\S+, \S+|2개) — ")
            self.assertRegex(reply, rf"표에 없는 vCenter: (?:[^\n]+ 외 {12 - shown - 3}|{12 - shown})개")

    def test_twelve_vcenters_through_the_gateway_are_twelve_rows(self):
        # Re-QA 605-13: build() alone was measured, but the reply the model gets also carries used.read,
        # which listed three lines per vCenter -- 1,291 of 2,797 chars -- and cost a row.
        gw, _ = self.instance(12)
        out = gw.ask("ops_query", ITEMS)
        self.assertLessEqual(infra.wire_len(out), 2800)
        self.assertIn("VCF 9.x, vCenter 12개", out["reply"])
        self.assertEqual(len(self.rows(out["reply"])), 12, out["reply"])
        self.assertNotIn("showing", out["reply"])
        self.assertEqual(out["used"]["calls"], "36 read, 0 failed")
        self.assertEqual(out["used"]["read"], {})

    def test_eight_vcenters_at_1500_are_eight_rows(self):
        with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "1500"}):
            gw, _ = self.instance(8)
            out = gw.ask("ops_query", ITEMS)
        self.assertLessEqual(infra.wire_len(out), 1500)
        self.assertEqual(len(self.rows(out["reply"])), 8, out["reply"])
        self.assertNotIn("showing", out["reply"])

    def test_twelve_vcenters_that_do_not_answer_stay_within_the_cap(self):
        # Re-QA 605-22: every failed vCenter was an entry of used.read -- twelve dead ones answered 1,623
        # chars against 1,500. The first few are named, the rest counted; every one is still a row or named.
        for limit in ("2800", "1500"):
            with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": limit}):
                gw, _ = self.instance(12, down=True)
                out = gw.ask("ops_query", ITEMS)
            self.assertLessEqual(infra.wire_len(out), int(limit), limit)
            self.assertEqual(out["used"]["calls"], "0 read, 36 failed")
            self.assertEqual(len(out["used"]["read"]), infra.READ_NAMED + 1)
            self.assertEqual(out["used"]["read"]["…"], f"외 vCenter {12 - infra.READ_NAMED}대")
            shown = self.rows(out["reply"])
            if len(shown) < 12:
                self.assertIn(f"12개 중 {len(shown)}개 표시", out["reply"])
            self.assertIn("vCenter 12개", out["reply"])

    def test_what_was_not_read_is_one_short_entry_a_vcenter(self):
        calls, read = infra.read_summary({"a.lab:overview": "ok", "a.lab:alarms": "timeout", "a.lab:info": "ok",
                                          "b.lab:overview": "failed", "b.lab:alarms": "failed", "b.lab:info": "failed",
                                          "c.lab:info": "ok"})
        self.assertEqual(calls, "3 read, 4 failed")
        self.assertEqual(read, {"a.lab": "alarms timeout", "b.lab": "failed"})

    def test_vcenters_past_the_site_limit_are_counted_and_named(self):
        # Re-QA 605-14: the vCenters past MAX_SITES are in the count and named, not silently absent.
        gw, targets = self.instance(14)
        reply = gw.ask("ops_query", ITEMS)["reply"]
        self.assertIn("VCF 9.x, vCenter 14개", reply)
        line = next(ln for ln in reply.split("\n") if ln.startswith("읽지 않은 vCenter: "))
        self.assertEqual(line.split(": ", 1)[1].split(" — ")[0].split(", "), ["ks-wld12-vc01", "ks-wld13-vc01"])
        self.assertEqual([t.servers["vcenter"].calls for t in targets[-2:]], [[], []])

    def test_the_chip_goes_before_a_vcenters_row(self):
        # Re-QA 605-16: 12 vCenters answered 11 rows with the chip still on.
        one, read = self.many(12)
        limit = 2800
        while True:
            out = infra.build(one, read, limit=limit)
            self.assertEqual(len(self.rows(out["reply"])), 12, limit)
            if "next" not in out:
                break
            limit = infra.wire_len(out) - 1
        self.assertNotIn("showing", out["reply"])
        self.assertNotIn("⑤", out["reply"])

    def test_three_vcenters_keep_the_five_tables(self):
        out = infra.build(*self.many(3), limit=2800)
        self.assertIn("⑤ 트리거된 알람", out["reply"])
        self.assertNotIn("showing", out["reply"])

    def one(self, info=None):
        site = infra.Site("ks-vcs7", infra.LEGACY, call=lambda *a: None)
        ov = {"vms": 3, "on": 2, "off": 1, "datacenters": 1, "clusters": 1, "hosts": 2, "datastores": 1}
        return (infra.Infra("ks-vcs7.rainbow.lab", infra.LEGACY, [site]),
                [(site, ov, {"red": 1, "yellow": 2, "top": ""}, info or {"version": "7.0.3", "release": "7.0.3", "connected": True})])

    def test_the_yellow_mark_follows_brcm_emoji(self):
        # QA 605-7: 🟡 is Emoji 12 and the operators' PCs draw it as a black box; the products default to ⚠️.
        with mock.patch.dict(os.environ, {"BRCM_EMOJI": ""}):
            reply = infra.build(*self.one(), limit=99999)["reply"]
        self.assertIn("⚠️ yellow", reply)
        self.assertNotIn("🟡", reply)
        with mock.patch.dict(os.environ, {"BRCM_EMOJI": "modern"}):
            self.assertIn("🟡 yellow", infra.build(*self.one(), limit=99999)["reply"])

    def test_the_products_default_yellow_is_the_gateways(self):
        from vcenter_mcp import tabledeco
        for value in ("", "modern", "legacy"):
            with mock.patch.dict(os.environ, {"BRCM_EMOJI": value}):
                self.assertEqual(infra.yellow(), tabledeco.yellow(), value)

    def test_an_unreachable_vcenter_is_not_called_a_failed_login(self):
        # QA 605-8: a DNS failure also arrives as authenticated False.
        info = infra.read_info({"vcenter": {"authenticated": False, "error": "Name or service not known"}})
        reply = infra.build(*self.one(info), limit=99999)["reply"]
        self.assertIn("| 레거시 | ks-vcs7 | - | 연결·로그인 실패: Name or service not known |", reply)

    def test_the_way_back_to_the_list_is_offered_only_when_there_is_a_list(self):
        # QA 605-11, in the new flow: with one infrastructure the VMware sentence is this same answer again.
        one, read = self.one()
        self.assertNotIn("next", infra.build(one, read, limit=99999))
        other = infra.Infra("ks-vcs8.rainbow.lab", infra.LEGACY, [])
        self.assertEqual(infra.build(one, read, limit=99999, estate=[one, other])["next"], [infra.ALL_CHIP])


class TestLegacyVcentersInTheFleet(unittest.TestCase):
    """FLEET_LEGACY_VCENTERS: hand-listed vCenters become LEGACY domains with a vCenter account only."""

    ENV = {"FLEET_LEGACY_VCENTERS": "ks-vcs7.rainbow.lab, https://10.0.0.5/", "VC_USER": "admin", "VC_PASSWORD": "pw"}

    def config(self, **extra):
        env = dict(self.ENV, **extra)
        with mock.patch.dict(os.environ, env, clear=False):
            for k in ("FLEET_SDDC_MANAGERS", "FLEET_LEGACY_USER", "FLEET_LEGACY_PASSWORD"):
                if k not in env:
                    os.environ.pop(k, None)
            return fleet.FleetConfig.from_env()

    def test_legacy_alone_enables_the_fleet_without_an_sddc_account(self):
        cfg = self.config()
        self.assertTrue(cfg.enabled)
        self.assertFalse(cfg.sddc)
        self.assertEqual(cfg.problems(), [])
        self.assertEqual(cfg.legacy, ["ks-vcs7.rainbow.lab", "10.0.0.5"])

    def test_discovery_adds_one_legacy_domain_each_with_no_network_call(self):
        doms, errors = asyncio.run(fleet.discover(self.config()))
        self.assertEqual(errors, [])
        self.assertEqual([d.key for d in doms], ["legacy/ks-vcs7", "legacy/10.0.0.5"])
        self.assertTrue(all(d.legacy and d.nsx is None for d in doms))
        self.assertEqual(doms[0].vcenter.user, "admin")

    def test_a_question_naming_the_legacy_vcenter_reaches_its_copy(self):
        doms, _ = asyncio.run(fleet.discover(self.config()))
        targets = [fleet.Target(d) for d in doms]
        self.assertEqual(fleet.pick_target(targets, "ks-vcs7 VM 목록 보여줘").domain.key, "legacy/ks-vcs7")

    def test_a_legacy_entry_that_is_a_vcf_domains_vcenter_is_listed_once_as_vcf(self):
        vcf = fleet.Domain("sddc-a.lab", "ks-m01", "MANAGEMENT", vcenter=fleet.Account("ks-vcs7.rainbow.lab", "a", "b"))

        async def found(host, config, transport=None):
            return [vcf]
        with mock.patch.object(fleet, "_discover_one", found):
            doms, _ = asyncio.run(fleet.discover(self.config(FLEET_SDDC_MANAGERS="sddc-a.lab", FLEET_SDDC_USER="x",
                                                             FLEET_SDDC_PASSWORD="y")))
        self.assertEqual([d.key for d in doms], ["sddc-a/ks-m01", "legacy/10.0.0.5"])

    def test_a_short_legacy_name_is_the_mounted_vcenter_not_a_second_row(self):
        # QA 605-10: FLEET_LEGACY_VCENTERS=ks-vcs7 beside VC_HOST=ks-vcs7.rainbow.lab made the one vCenter
        # a VCF row (mounted) and a legacy row (copy).
        with mock.patch.dict(os.environ, {"FLEET_LEGACY_VCENTERS": "ks-vcs7", "VC_HOST": "ks-vcs7.rainbow.lab",
                                          "NSX_HOST": ""}):
            doms, _ = asyncio.run(fleet.discover(self.config(FLEET_LEGACY_VCENTERS="ks-vcs7")))
            targets = fleet.build_targets(doms, [], fleet.PER_DOMAIN)
            self.assertEqual([(t.domain.key, t.primary) for t in targets], [("legacy/ks-vcs7", True)])

            async def call(tool, arguments):
                return None
            found = infra.infras(call, targets)
        self.assertEqual([(i.name, i.platform, [s.name for s in i.sites]) for i in found],
                         [("ks-vcs7", infra.LEGACY, ["ks-vcs7"])])

    def test_another_sites_vcenter_of_the_same_short_name_is_not_the_mounted_one(self):
        with mock.patch.dict(os.environ, {"VC_HOST": "ks-vcs7.site-b.lab", "NSX_HOST": ""}):
            doms, _ = asyncio.run(fleet.discover(self.config(FLEET_LEGACY_VCENTERS="ks-vcs7.site-a.lab")))
            targets = fleet.build_targets(doms, [], fleet.PER_DOMAIN)
        self.assertEqual([t.primary for t in targets], [False])

    def test_nsx_asked_of_a_legacy_vcenter_says_legacy_has_no_nsx(self):
        # QA 605-9: the answer blamed SDDC Manager's accounts, which a legacy vCenter never had.
        from fastmcp import Client, FastMCP
        parent = FastMCP("brcm")

        @parent.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            return {"reply": "the mounted NSX"}
        parent.add_middleware(fleet.make_fleet_middleware([legacy_target(connected=False)]))

        async def ask():
            async with Client(parent) as client:
                result = await client.call_tool("nsx_query", {"request": "ks-vcs7 세그먼트 목록 보여줘"},
                                                raise_on_error=False)
                return json.loads("".join(getattr(c, "text", "") for c in result.content))
        out = asyncio.run(ask())
        self.assertIn("레거시 vCenter 에는 NSX 가 없음", out["suggested_reply"])
        self.assertNotIn("SDDC Manager", out["suggested_reply"])

    def test_the_probe_lists_the_legacy_vcenters_without_signing_in(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = asyncio.run(fleet._probe(self.config()))
        self.assertEqual(code, 0)
        self.assertIn("legacy/ks-vcs7 (LEGACY): vCenter ks-vcs7.rainbow.lab as admin; NSX no NSX account", buf.getvalue())

    def test_a_missing_legacy_password_names_the_shared_entry_and_does_not_stop_the_fleet(self):
        # Re-QA 605-57: one rule whether one legacy vCenter or all of them lack an account -- the vCenter is
        # left out with a warning, the fleet loads.
        with mock.patch.dict(os.environ, {"FLEET_LEGACY_VCENTERS": "ks-vcs7", "VC_USER": "", "VC_PASSWORD": "", "VC_HOST": ""}):
            os.environ.pop("FLEET_LEGACY_USER", None)
            os.environ.pop("FLEET_LEGACY_PASSWORD", None)
            os.environ.pop("FLEET_SDDC_MANAGERS", None)
            cfg = fleet.FleetConfig.from_env()
            with self.assertLogs("brcm_mcp.fleet", level="INFO") as logs:
                doms, _ = asyncio.run(fleet.discover(cfg))
        self.assertEqual(cfg.problems(), [])
        self.assertEqual(cfg.legacy_missing(0), ["FLEET_LEGACY_USER", "FLEET_LEGACY_PASSWORD"])
        self.assertEqual([r.getMessage() for r in logs.records if r.levelname == "WARNING"],
                         ["fleet: legacy ks-vcs7: FLEET_LEGACY_USER, FLEET_LEGACY_PASSWORD are not set -- this vCenter is skipped"])
        self.assertEqual([d.key for d in doms], ["legacy/ks-vcs7"])


class TestLegacyAccountsPerVcenter(unittest.TestCase):
    """FLEET_LEGACY_<n>_USER / _PASSWORD: a legacy vCenter's own account, by its place in the list (the
    admin, 2026-11-14: the lab's share one account, a customer's need not). Each half falls through
    numbered -> FLEET_LEGACY_* -> VC_* on its own, and no log line, answer or error carries a password."""

    HOSTS = "ks-vcs8.rainbow.lab,ks-vcs7.rainbow.lab"
    SECRETS = ("pw-eight-0001", "pw-seven-0002", "pw-shared-0003", "pw-vc-0004", "pw-stray-0005")
    # The names every case starts without: the developer's own shell must not decide a place's account.
    CLEAN = {f"FLEET_LEGACY_{n}_{half}": "" for n in range(1, 10) for half in ("USER", "PASSWORD")}

    def config(self, **env):
        base = {"FLEET_LEGACY_VCENTERS": self.HOSTS, "VC_USER": "vc-user", "VC_PASSWORD": "pw-vc-0004",
                "FLEET_SDDC_MANAGERS": "", "FLEET_LEGACY_USER": "", "FLEET_LEGACY_PASSWORD": "", "VC_HOST": ""}
        patch = mock.patch.dict(os.environ, dict(self.CLEAN, **dict(base, **env)))
        patch.start()
        self.addCleanup(patch.stop)
        return fleet.FleetConfig.from_env()

    def accounts(self, cfg):
        return [(d.vcenter.host.split(".")[0], d.vcenter.user, d.vcenter.password) for d in fleet.legacy_domains(cfg)]

    def test_the_three_steps_numbered_then_shared_then_the_vcenters(self):
        cfg = self.config()
        self.assertEqual(self.accounts(cfg), [("ks-vcs8", "vc-user", "pw-vc-0004"), ("ks-vcs7", "vc-user", "pw-vc-0004")])
        self.assertEqual([a.source for a in cfg.legacy_accounts], ["VC_*", "VC_*"])
        cfg = self.config(FLEET_LEGACY_USER="shared", FLEET_LEGACY_PASSWORD="pw-shared-0003")
        self.assertEqual(self.accounts(cfg), [("ks-vcs8", "shared", "pw-shared-0003"), ("ks-vcs7", "shared", "pw-shared-0003")])
        self.assertEqual([a.source for a in cfg.legacy_accounts], ["FLEET_LEGACY_*", "FLEET_LEGACY_*"])
        cfg = self.config(FLEET_LEGACY_USER="shared", FLEET_LEGACY_PASSWORD="pw-shared-0003",
                          FLEET_LEGACY_2_USER="seven", FLEET_LEGACY_2_PASSWORD="pw-seven-0002")
        self.assertEqual(self.accounts(cfg), [("ks-vcs8", "shared", "pw-shared-0003"), ("ks-vcs7", "seven", "pw-seven-0002")])
        self.assertEqual([a.source for a in cfg.legacy_accounts], ["FLEET_LEGACY_*", "FLEET_LEGACY_2_*"])
        self.assertEqual(cfg.problems(), [])

    def test_the_user_and_the_password_fall_through_separately(self):
        # A numbered user alone: its password is the next step's, and the other way round.
        cfg = self.config(FLEET_LEGACY_1_USER="eight", FLEET_LEGACY_PASSWORD="pw-shared-0003",
                          FLEET_LEGACY_2_PASSWORD="pw-seven-0002")
        self.assertEqual(self.accounts(cfg), [("ks-vcs8", "eight", "pw-shared-0003"), ("ks-vcs7", "vc-user", "pw-seven-0002")])
        self.assertEqual([a.source for a in cfg.legacy_accounts],
                         ["user from FLEET_LEGACY_1_USER, password from FLEET_LEGACY_PASSWORD",
                          "user from VC_USER, password from FLEET_LEGACY_2_PASSWORD"])
        # An empty numbered value is unset: the template ships the names empty.
        cfg = self.config(FLEET_LEGACY_1_USER="", FLEET_LEGACY_1_PASSWORD="pw-eight-0001")
        self.assertEqual(self.accounts(cfg)[0], ("ks-vcs8", "vc-user", "pw-eight-0001"))

    def test_a_number_past_the_list_is_one_warning_and_ignored_and_zero_and_words_are_ignored(self):
        cfg = self.config(FLEET_LEGACY_5_USER="five", FLEET_LEGACY_5_PASSWORD="pw-stray-0005",
                          FLEET_LEGACY_0_USER="zero", FLEET_LEGACY_0_PASSWORD="pw-stray-0005",
                          FLEET_LEGACY_X_USER="word", FLEET_LEGACY_ONE_PASSWORD="pw-stray-0005")
        self.assertEqual(cfg.legacy_stray, ["FLEET_LEGACY_5_PASSWORD", "FLEET_LEGACY_5_USER"])
        self.assertEqual(self.accounts(cfg), [("ks-vcs8", "vc-user", "pw-vc-0004"), ("ks-vcs7", "vc-user", "pw-vc-0004")])
        with self.assertLogs("brcm_mcp.fleet", level="INFO") as logs:
            doms, errors = asyncio.run(fleet.discover(cfg))
        warnings = [r.getMessage() for r in logs.records if r.levelname == "WARNING"]
        self.assertEqual(warnings, ["fleet: FLEET_LEGACY_5_PASSWORD, FLEET_LEGACY_5_USER ignored: no such place in "
                                    "FLEET_LEGACY_VCENTERS -- places: 1=ks-vcs8.rainbow.lab, 2=ks-vcs7.rainbow.lab"])
        self.assertEqual((len(doms), errors), (2, []))
        text = "\n".join(logs.output)
        self.assertNotIn("five", text)
        self.assertNotIn("FLEET_LEGACY_0", text)
        self.assertNotIn("FLEET_LEGACY_X", text)

    def test_the_log_says_which_step_and_never_a_password(self):
        import contextlib
        import io
        cfg = self.config(FLEET_LEGACY_USER="shared", FLEET_LEGACY_PASSWORD="pw-shared-0003",
                          FLEET_LEGACY_1_PASSWORD="pw-eight-0001",
                          FLEET_LEGACY_2_USER="seven", FLEET_LEGACY_2_PASSWORD="pw-seven-0002",
                          FLEET_LEGACY_9_PASSWORD="pw-stray-0005")
        buf = io.StringIO()
        with self.assertLogs("brcm_mcp", level="DEBUG") as logs, contextlib.redirect_stdout(buf):
            doms, _ = asyncio.run(fleet.discover(cfg))
            fleet.build_targets(doms, [], fleet.PER_DOMAIN)
            asyncio.run(fleet._probe(cfg))
        messages = [r.getMessage() for r in logs.records]
        self.assertIn("fleet: legacy ks-vcs7: credentials from FLEET_LEGACY_2_*", messages)
        self.assertIn("fleet: legacy ks-vcs8: credentials from user from FLEET_LEGACY_USER, "
                      "password from FLEET_LEGACY_1_PASSWORD -- the two halves come from different steps", messages)
        self.assertIn("    legacy ks-vcs7: credentials from FLEET_LEGACY_2_*", buf.getvalue().split("\n"))
        everything = "\n".join(logs.output) + buf.getvalue() + repr(cfg) + repr(doms) + "; ".join(cfg.problems())
        for secret in self.SECRETS:
            self.assertNotIn(secret, everything)
        # Not its length either: nothing in a line about the account but the names.
        for line in messages:
            if "credentials from" in line:
                self.assertNotRegex(line, r"\d{2,}|len")

    def test_a_vcenter_listed_twice_keeps_the_account_of_its_first_place(self):
        cfg = self.config(FLEET_LEGACY_VCENTERS="ks-vcs7.rainbow.lab,ks-vcs8.rainbow.lab,ks-vcs7",
                          FLEET_LEGACY_1_USER="first", FLEET_LEGACY_1_PASSWORD="pw-seven-0002",
                          FLEET_LEGACY_3_USER="third", FLEET_LEGACY_3_PASSWORD="pw-stray-0005")
        self.assertEqual(self.accounts(cfg), [("ks-vcs7", "first", "pw-seven-0002"), ("ks-vcs8", "vc-user", "pw-vc-0004")])
        # The third place is a place in the list: not a stray number.
        self.assertEqual(cfg.legacy_stray, [])

    def test_a_vcenter_with_no_account_at_any_step_is_named_by_its_number(self):
        cfg = self.config(VC_USER="", VC_PASSWORD="", FLEET_LEGACY_1_USER="eight", FLEET_LEGACY_1_PASSWORD="pw-eight-0001")
        self.assertEqual(cfg.problems(), [])                 # not the fleet's problem: that vCenter's (605-57)
        self.assertEqual((cfg.legacy_missing(0), cfg.legacy_missing(1)),
                         ([], ["FLEET_LEGACY_2_USER", "FLEET_LEGACY_2_PASSWORD"]))

    EXPECT = {"ks-vcs8.rainbow.lab": ("eight", "pw-eight-0001", "8.0.3.00400"),
              "ks-vcs7.rainbow.lab": ("seven", "pw-seven-0002", "7.0.3.01800"),
              "ks-vcs6.rainbow.lab": ("six", "pw-six-0006", "6.7.0.54000")}

    def product(self, said="Cannot complete login due to an incorrect user name or password."):
        """(sys.modules entries, the backend, the accounts each copy was built with): a stand-in vCenter
        product whose copies are real build_targets copies and sign in only with the account in EXPECT.
        `said` is the reason a refused login gives, formatted with the account that was tried."""
        import types
        from fastmcp import FastMCP
        expect, built = self.EXPECT, []

        class Config:
            def __init__(self):
                self.host, self.user, self.password = (os.environ[k] for k in ("VC_HOST", "VC_USER", "VC_PASSWORD"))
                built.append((self.host, self.user, self.password))

            @classmethod
            def from_env(cls):
                return cls()

        def build_server(config, index, client):
            m = FastMCP(config.host)

            def answer():
                user, password, version = expect[config.host]
                if (config.user, config.password) != (user, password):
                    return {"vcenter": {"host": config.host, "authenticated": False,
                                        "error": said.format(user=config.user, password=config.password)}}
                return {"vcenter": {"host": config.host, "authenticated": True,
                                    "appliance": {"version": version, "build": "24000000"}}}

            @m.tool(name="vcenter_server_info")
            async def vcenter_server_info():
                return answer()

            @m.tool(name="vcenter_query")
            async def vcenter_query(request: str, name: str = ""):
                got = answer()["vcenter"]
                if got["authenticated"]:
                    return {"reply": f"{config.host} 의 VM 목록", "used": {"source": "vsphere-sdk"}}
                return {"error": "query_failed", "detail": got["error"], "suggested_reply": "vCenter 로그인 실패: " + got["error"]}
            return m
        mods = {"fake_vc": types.ModuleType("fake_vc"),
                "fake_vc.config": types.SimpleNamespace(Config=Config),
                "fake_vc.server": types.SimpleNamespace(build_server=build_server, load_index=lambda c: object()),
                "fake_vc.client": types.SimpleNamespace(Client=lambda config: object())}
        backend = types.SimpleNamespace(mcp=object(), index=object(), spec=types.SimpleNamespace(
            name="vcenter", package="fake_vc", client_module="client", client_class="Client"))
        return mods, backend, built

    def started(self, cfg, mods, backend):
        """(domains, targets, every log line and probe line) of a start with `cfg`."""
        import contextlib
        import io
        buf = io.StringIO()
        with mock.patch.dict(sys.modules, mods), self.assertLogs("brcm_mcp", level="DEBUG") as logs, \
                contextlib.redirect_stdout(buf):
            doms, errors = asyncio.run(fleet.discover(cfg))
            targets = fleet.build_targets(doms, [backend], ("vcenter",))
            asyncio.run(fleet._probe(cfg))
        self.assertEqual(errors, [])
        return doms, targets, logs, buf.getvalue()

    def assert_no_secret(self, *texts):
        said = "\n".join(texts)
        for secret in self.SECRETS + ("pw-six-0006", "pw-blank-0007"):
            self.assertNotIn(secret, said)

    def test_the_number_is_the_comma_place_as_written(self):
        # Re-QA 605-56: "a,,b,c" with the empty item dropped first made c the third, and c signed in with
        # the account written for b.
        three = "ks-vcs8.rainbow.lab,,ks-vcs7.rainbow.lab,ks-vcs6.rainbow.lab"
        own = dict(FLEET_LEGACY_1_USER="eight", FLEET_LEGACY_1_PASSWORD="pw-eight-0001",
                   FLEET_LEGACY_3_USER="seven", FLEET_LEGACY_3_PASSWORD="pw-seven-0002",
                   FLEET_LEGACY_4_USER="six", FLEET_LEGACY_4_PASSWORD="pw-six-0006")
        want = [("ks-vcs8", "eight", "pw-eight-0001"), ("ks-vcs7", "seven", "pw-seven-0002"), ("ks-vcs6", "six", "pw-six-0006")]
        cfg = self.config(FLEET_LEGACY_VCENTERS=three, **own)
        self.assertEqual(self.accounts(cfg), want)
        self.assertEqual((cfg.legacy_places, cfg.legacy_slots, cfg.legacy_stray, cfg.legacy_empty), ([1, 3, 4], 4, [], []))
        # Spaces between the commas are an empty place too, and so is one at the front.
        cfg = self.config(FLEET_LEGACY_VCENTERS=three.replace(",,", ", ,"), **own)
        self.assertEqual(self.accounts(cfg), want)
        cfg = self.config(FLEET_LEGACY_VCENTERS=",ks-vcs8.rainbow.lab,ks-vcs7.rainbow.lab",
                          FLEET_LEGACY_2_USER="eight", FLEET_LEGACY_2_PASSWORD="pw-eight-0001",
                          FLEET_LEGACY_3_USER="seven", FLEET_LEGACY_3_PASSWORD="pw-seven-0002")
        self.assertEqual(self.accounts(cfg), want[:2])
        self.assertEqual((cfg.legacy_places, cfg.legacy_slots), ([2, 3], 3))
        # A comma at the end moves no number and is no place: a name numbered past it is past the list.
        cfg = self.config(FLEET_LEGACY_VCENTERS=self.HOSTS + ", ,", FLEET_LEGACY_2_USER="seven",
                          FLEET_LEGACY_2_PASSWORD="pw-seven-0002", FLEET_LEGACY_3_PASSWORD="pw-stray-0005")
        self.assertEqual(self.accounts(cfg), [("ks-vcs8", "vc-user", "pw-vc-0004"), ("ks-vcs7", "seven", "pw-seven-0002")])
        self.assertEqual((cfg.legacy_places, cfg.legacy_slots, cfg.legacy_stray, cfg.legacy_empty),
                         ([1, 2], 2, ["FLEET_LEGACY_3_PASSWORD"], []))

    def test_the_places_are_logged_once_when_any_numbered_entry_is_set_and_carry_no_value(self):
        mods, backend, _ = self.product()
        cfg = self.config(FLEET_LEGACY_VCENTERS="ks-vcs8.rainbow.lab,,ks-vcs7.rainbow.lab,ks-vcs6.rainbow.lab,ks-vcs8",
                          FLEET_LEGACY_1_USER="eight", FLEET_LEGACY_1_PASSWORD="pw-eight-0001",
                          FLEET_LEGACY_2_USER="two", FLEET_LEGACY_2_PASSWORD="pw-stray-0005",      # the empty place
                          FLEET_LEGACY_5_USER="again", FLEET_LEGACY_5_PASSWORD="pw-stray-0005",    # ks-vcs8 a second time
                          FLEET_LEGACY_7_PASSWORD="pw-stray-0005", FLEET_LEGACY_03_USER="seven")   # past the list, "03"
        doms, targets, logs, probe = self.started(cfg, mods, backend)
        places = "1=ks-vcs8.rainbow.lab, 3=ks-vcs7.rainbow.lab, 4=ks-vcs6.rainbow.lab, 5=ks-vcs8 (place 2 is empty)"
        lines = [(r.levelname, r.getMessage()) for r in logs.records if "legacy" in r.getMessage().lower()
                 and "ready" not in r.getMessage()]
        self.assertEqual(lines, [
            ("INFO", f"fleet: legacy places: {places}"),
            ("WARNING", f"fleet: FLEET_LEGACY_03_USER, FLEET_LEGACY_7_PASSWORD ignored: no such place in FLEET_LEGACY_VCENTERS -- places: {places}"),
            ("WARNING", f"fleet: FLEET_LEGACY_2_PASSWORD, FLEET_LEGACY_2_USER ignored: that place in FLEET_LEGACY_VCENTERS is empty -- places: {places}"),
            ("WARNING", f"fleet: FLEET_LEGACY_5_* not used: same vCenter as place 1 -- places: {places}"),
            ("INFO", "fleet: legacy ks-vcs8: credentials from FLEET_LEGACY_1_*"),
            ("INFO", "fleet: legacy ks-vcs7: credentials from VC_*"),
            ("INFO", "fleet: legacy ks-vcs6: credentials from VC_*")])
        # The probe says the same lines, so a miscount shows before the service starts.
        for level, line in lines:
            self.assertIn(("    WARNING: " if level == "WARNING" else "    ") + line[len("fleet: "):], probe.split("\n"))
        self.assertEqual([d.key for d in doms], ["legacy/ks-vcs8", "legacy/ks-vcs7", "legacy/ks-vcs6"])
        self.assert_no_secret("\n".join(logs.output), probe, repr(cfg), repr(doms), repr(targets))
        for word in ("eight", "two", "again", "seven", "vc-user"):
            self.assertNotIn(word, "\n".join(r.getMessage() for r in logs.records))
        # No numbered entry: no line about places (the lab's shape -- one shared account).
        cfg = self.config(FLEET_LEGACY_USER="shared", FLEET_LEGACY_PASSWORD="pw-shared-0003", FLEET_LEGACY_03_USER="")
        _, _, logs, probe = self.started(cfg, mods, backend)
        self.assertNotIn("places", "\n".join(logs.output) + probe)
        self.assertEqual([r.getMessage() for r in logs.records if "credentials" in r.getMessage()],
                         ["fleet: legacy ks-vcs8: credentials from FLEET_LEGACY_*",
                          "fleet: legacy ks-vcs7: credentials from FLEET_LEGACY_*"])

    def test_a_vcenter_taken_out_of_the_list_with_the_numbers_left_shows_in_the_places(self):
        # "a,b,c" -> "a,c" with _3_ left for c: the code cannot know, the warning and the places say it.
        cfg = self.config(FLEET_LEGACY_VCENTERS="ks-vcs8.rainbow.lab,ks-vcs6.rainbow.lab",
                          FLEET_LEGACY_3_USER="six", FLEET_LEGACY_3_PASSWORD="pw-six-0006")
        with self.assertLogs("brcm_mcp.fleet", level="INFO") as logs:
            asyncio.run(fleet.discover(cfg))
        self.assertIn("fleet: FLEET_LEGACY_3_PASSWORD, FLEET_LEGACY_3_USER ignored: no such place in FLEET_LEGACY_VCENTERS "
                      "-- places: 1=ks-vcs8.rainbow.lab, 2=ks-vcs6.rainbow.lab", [r.getMessage() for r in logs.records])
        self.assertEqual(self.accounts(cfg)[1], ("ks-vcs6", "vc-user", "pw-vc-0004"))
        self.assert_no_secret("\n".join(logs.output))

    def test_one_vcenter_with_no_account_is_left_out_alone_and_never_signed_in_to(self):
        # Re-QA 605-57: `_2_PASSWORD` missing took the whole fleet down, the VCF domains with it.
        mods, backend, built = self.product()
        cfg = self.config(VC_HOST="ks-vcs9-mgmt.rainbow.lab", OPS_HOST="ks-ops.rainbow.lab", API_HOST="",
                          BRCM_PRIMARY_PLATFORM="vcf", BRCM_INFRA_CHARS="2800", VC_USER="", VC_PASSWORD="",
                          FLEET_SDDC_MANAGERS="sddc-a.lab", FLEET_SDDC_USER="admin@local", FLEET_SDDC_PASSWORD="pw-shared-0003",
                          FLEET_LEGACY_1_USER="eight", FLEET_LEGACY_1_PASSWORD="pw-eight-0001", FLEET_LEGACY_2_USER="seven")
        self.assertEqual(cfg.problems(), [])                 # server.build_fleet goes on to discovery
        with mock.patch.object(fleet, "_discover_one", new=mock.AsyncMock(return_value=[])):
            # The SDDC Manager answers (no domain of its own here); a VCF domain is added below.
            doms, targets, logs = self.discovered(cfg, mods, backend)
        warnings = [r.getMessage() for r in logs.records if r.levelname == "WARNING"]
        self.assertEqual(warnings, ["fleet: legacy ks-vcs7: FLEET_LEGACY_2_PASSWORD is not set -- this vCenter is skipped"])
        self.assertEqual([(t.domain.key, sorted(t.servers)) for t in targets],
                         [("legacy/ks-vcs8", ["vcenter"]), ("legacy/ks-vcs7", [])])
        # Not one copy built for it: nothing can sign in with a blank password.
        self.assertEqual(built, [("ks-vcs8.rainbow.lab", "eight", "pw-eight-0001")])
        with mock.patch.dict(sys.modules, mods):
            gw = Gateway(targets + [vcf_target()])
            out = gw.ask("ops_query", VMWARE)
            one = gw.ask("ops_query", "ks-vcs7 인프라 현황 보여줘")
        rows = {r[1]: r for r in table(out["reply"])}
        self.assertEqual(rows["ks-vcs8.rainbow.lab"][3:], ["8.0.3.00400", "연결됨"])
        self.assertEqual(rows["ks-vcs7.rainbow.lab"][2:], ["ks-vcs7", "-", infra.NO_ACCOUNT])
        self.assertEqual(rows["sddc-a.lab"][4], "연결됨")                                        # the VCF domain
        self.assertEqual(rows["ks-ops.rainbow.lab (Operations)"][3:], ["9.0.1.0", "연결됨"])     # the mounted vCenter
        self.assertIn(infra.NO_ACCOUNT, one["reply"])
        self.assertEqual(built, [("ks-vcs8.rainbow.lab", "eight", "pw-eight-0001")])
        self.assert_no_secret(json.dumps([out, one], ensure_ascii=False), "\n".join(logs.output), repr(targets))

    def discovered(self, cfg, mods, backend):
        with mock.patch.dict(sys.modules, mods), self.assertLogs("brcm_mcp", level="DEBUG") as logs:
            doms, _ = asyncio.run(fleet.discover(cfg))
            targets = fleet.build_targets(doms, [backend], ("vcenter",))
        return doms, targets, logs

    def test_a_named_question_to_a_vcenter_with_no_account_says_so_and_not_sddc_manager(self):
        from fastmcp import Client, FastMCP
        mods, backend, built = self.product()
        cfg = self.config(FLEET_LEGACY_2_USER="seven", VC_PASSWORD="")
        _, targets, _ = self.discovered(cfg, mods, backend)
        parent = FastMCP("brcm")

        @parent.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            return {"reply": "the mounted vCenter"}
        parent.add_middleware(fleet.make_fleet_middleware(targets))

        async def ask():
            async with Client(parent) as client:
                result = await client.call_tool("vcenter_query", {"request": "ks-vcs7 VM 목록 보여줘"}, raise_on_error=False)
                return json.loads("".join(getattr(c, "text", "") for c in result.content))
        out = asyncio.run(ask())
        self.assertIn("레거시 vCenter 의 계정이 없거나", out["suggested_reply"])
        self.assertNotIn("SDDC Manager", out["suggested_reply"])
        self.assertEqual(built, [])

    def test_a_legacy_entry_that_is_the_mounted_vcenter_says_its_numbered_account_is_not_used(self):
        # Re-QA 605-58: the log named FLEET_LEGACY_2_* for a vCenter the mounted product answers with VC_*.
        mods, backend, built = self.product()
        cfg = self.config(VC_HOST="ks-vcs7.rainbow.lab", FLEET_LEGACY_VCENTERS="ks-vcs8.rainbow.lab,ks-vcs7",
                          FLEET_LEGACY_1_USER="eight", FLEET_LEGACY_1_PASSWORD="pw-eight-0001",
                          FLEET_LEGACY_2_USER="seven", FLEET_LEGACY_2_PASSWORD="pw-seven-0002")
        doms, targets, logs, probe = self.started(cfg, mods, backend)
        self.assertIn(("INFO", "fleet: legacy ks-vcs7: mounted vCenter (VC_*); FLEET_LEGACY_2_* not used"),
                      [(r.levelname, r.getMessage()) for r in logs.records])
        self.assertIn("    legacy ks-vcs7: mounted vCenter (VC_*); FLEET_LEGACY_2_* not used", probe.split("\n"))
        self.assertNotIn("credentials from FLEET_LEGACY_2", "\n".join(logs.output) + probe)
        self.assertEqual([(t.domain.key, t.primary) for t in targets], [("legacy/ks-vcs8", False), ("legacy/ks-vcs7", True)])
        self.assertEqual([b[0] for b in built], ["ks-vcs8.rainbow.lab"])
        self.assert_no_secret("\n".join(logs.output), probe)
        # Its own account missing is nothing to warn of either: it is not signed in to with it.
        cfg = self.config(VC_HOST="ks-vcs7.rainbow.lab", FLEET_LEGACY_VCENTERS="ks-vcs7.rainbow.lab", VC_USER="", VC_PASSWORD="")
        _, _, logs, _ = self.started(cfg, mods, backend)
        self.assertEqual([r.getMessage() for r in logs.records if "ks-vcs7:" in r.getMessage()],
                         ["fleet: legacy ks-vcs7: mounted vCenter (VC_*)"])

    def test_a_vcenters_own_words_for_a_failed_login_are_cleared_of_its_account(self):
        # Re-QA 605-59: the reason goes into the answer; a client that puts the login in it must not hand
        # the account to the model. The second vCenter's password is a slip, and its product says so in full.
        said = "login failed for https://{user}:{password}@host/sdk (user {user})"
        mods, backend, _ = self.product(said)
        cfg = self.config(VC_HOST="ks-vcs9-mgmt.rainbow.lab", OPS_HOST="ks-ops.rainbow.lab", API_HOST="",
                          BRCM_PRIMARY_PLATFORM="vcf", BRCM_INFRA_CHARS="2800",
                          FLEET_LEGACY_1_USER="eight", FLEET_LEGACY_1_PASSWORD="pw-eight-0001",
                          FLEET_LEGACY_2_USER="svc-seven@legacy7.local", FLEET_LEGACY_2_PASSWORD="pw-stray-0005")
        from fastmcp import Client, FastMCP
        _, targets, logs = self.discovered(cfg, mods, backend)
        parent = FastMCP("brcm")

        @parent.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            return {"reply": "the mounted vCenter"}
        parent.add_middleware(fleet.make_fleet_middleware(targets))

        async def ask(request):
            async with Client(parent) as client:
                result = await client.call_tool("vcenter_query", {"request": request}, raise_on_error=False)
                return json.loads("".join(getattr(c, "text", "") for c in result.content))
        with mock.patch.dict(sys.modules, mods):
            gw = Gateway(targets)
            answers = [gw.ask("ops_query", "ks-vcs7 인프라 현황 보여줘"), gw.ask("ops_query", VMWARE),
                       asyncio.run(ask("ks-vcs7 VM 목록 보여줘")), asyncio.run(ask("ks-vcs8 VM 목록 보여줘"))]
        said = json.dumps(answers, ensure_ascii=False)
        self.assertIn(f"{infra.NOT_CONNECTED}: login failed for https://****:****@host/sdk", answers[0]["reply"])
        self.assertIn("[대상(target): legacy/ks-vcs7] vCenter 로그인 실패: login failed for https://****:****@host/sdk (user ****)",
                      answers[2]["suggested_reply"])
        # An answer that did not fail is the product's, untouched.
        self.assertEqual(answers[3]["reply"], "[대상(target): legacy/ks-vcs8] ks-vcs8.rainbow.lab 의 VM 목록")
        self.assertNotIn("svc-seven", said)
        self.assert_no_secret(said, "\n".join(logs.output))
        # The helper alone: only what went wrong is touched, and an account-less call is returned as it came.
        acc = fleet.Account("h", "admin", "pw-eight-0001")
        fine = {"reply": "admin 계정 목록 pw-eight-0001", "vcenter": {"authenticated": True}}
        self.assertEqual(fleet.scrubbed(fine, acc), fine)
        self.assertEqual(fleet.scrubbed({"vcenter": {"authenticated": False, "error": "admin / pw-eight-0001", "host": "h"}}, acc),
                         {"vcenter": {"authenticated": False, "error": "admin / ****", "host": "h"}})
        # Re-QA 605-62: a bare user name is a word. The NSX account SDDC Manager hands out is "admin", and a
        # failed NSX answer lost it everywhere: "the NSX ****istrator", the segment "****-seg-01".
        nsx = {"error": "not_found", "detail": "no object named 'admin-seg-01'", "did_you_mean": ["admin-seg-02"],
               "message": "Ask the NSX administrator to enable writes."}
        self.assertEqual(fleet.scrubbed(nsx, acc), nsx)
        short = fleet.Account("h", "vcenter", "1234")
        plain = {"error": "esx1234 build 24021234 vcenter_query get_api_vcenter_vm", "target": "legacy/vcenter"}
        self.assertEqual(fleet.scrubbed(plain, short), plain)
        # A full sign-in name is taken out, as a whole name only.
        full = fleet.Account("h", "svc-seven@legacy7.local", "pw-eight-0001")
        self.assertEqual(fleet.scrubbed({"error": "user svc-seven@legacy7.local; xsvc-seven@legacy7.locals stays"}, full),
                         {"error": "user ****; xsvc-seven@legacy7.locals stays"})
        self.assertIsNone(fleet.scrubbed(None, acc))
        self.assertEqual(fleet.scrubbed({"error": "x"}, None), {"error": "x"})

    def test_review_r605_3_a_listed_item_is_its_host_alone_and_one_with_a_login_is_refused_by_its_number(self):
        # Review R605-3: "https://user:password@vc/" stayed whole and was the vCenter's name -- in the start
        # log, the domain key, the infrastructure's name, the chip. The item is refused by its place number
        # and nothing of it is kept; the places after it keep their numbers (as an empty place does).
        marker, login = "pw-url-0008", "svc-url"
        mods, backend, built = self.product()
        cfg = self.config(VC_HOST="ks-vcs9-mgmt.rainbow.lab", OPS_HOST="ks-ops.rainbow.lab", API_HOST="",
                          BRCM_PRIMARY_PLATFORM="vcf", BRCM_INFRA_CHARS="2800",
                          FLEET_LEGACY_VCENTERS=f"https://{login}:{marker}@ks-vcs8.rainbow.lab/,"
                                                "https://ks-vcs7.rainbow.lab:443/ui, ks-vcs6.rainbow.lab/",
                          FLEET_LEGACY_1_USER="eight", FLEET_LEGACY_1_PASSWORD="pw-eight-0001",
                          FLEET_LEGACY_2_USER="seven", FLEET_LEGACY_2_PASSWORD="pw-seven-0002",
                          FLEET_LEGACY_3_USER="six", FLEET_LEGACY_3_PASSWORD="pw-six-0006")
        self.assertEqual(cfg.legacy, ["ks-vcs7.rainbow.lab", "ks-vcs6.rainbow.lab"])
        self.assertEqual((cfg.legacy_places, cfg.legacy_slots, cfg.legacy_rejected), ([2, 3], 3, [1]))
        # The second and third still sign in with the accounts numbered 2 and 3.
        self.assertEqual(self.accounts(cfg), [("ks-vcs7", "seven", "pw-seven-0002"), ("ks-vcs6", "six", "pw-six-0006")])
        doms, targets, logs, probe = self.started(cfg, mods, backend)
        self.assertEqual([d.key for d in doms], ["legacy/ks-vcs7", "legacy/ks-vcs6"])
        places = "2=ks-vcs7.rainbow.lab, 3=ks-vcs6.rainbow.lab (place 1 is not a host name)"
        lines = [(r.levelname, r.getMessage()) for r in logs.records if "legacy" in r.getMessage().lower()
                 and "ready" not in r.getMessage()]
        self.assertEqual(lines[:3], [
            ("WARNING", "fleet: FLEET_LEGACY_VCENTERS place 1 is not a host name -- skipped (write the host alone: "
                        "no user@, no spaces, no ';'; its value is not logged)"),
            ("INFO", f"fleet: legacy places: {places}"),
            ("WARNING", "fleet: FLEET_LEGACY_1_PASSWORD, FLEET_LEGACY_1_USER ignored: that place in "
                        f"FLEET_LEGACY_VCENTERS is not a host name -- places: {places}")])
        for level, line in lines:
            self.assertIn(("    WARNING: " if level == "WARNING" else "    ") + line[len("fleet: "):], probe.split("\n"))
        with mock.patch.dict(sys.modules, mods):
            gw = Gateway(targets)
            estate = infra.infras(None, targets)
            answers = [gw.ask("ops_query", VMWARE), gw.ask("ops_query", "vSphere 환경 보여줘")]
        self.assertEqual([i.name for i in estate], ["ks-vcs7.rainbow.lab", "ks-vcs6.rainbow.lab"])
        self.assertIn("ks-vcs7.rainbow.lab 인프라 현황 보여줘", answers[0]["next"])
        # Nowhere: the logs, the probe, the config, the domains and their keys, the names, the answers, the
        # accounts the copies were built with.
        everywhere = "\n".join([*logs.output, probe, repr(cfg), repr(doms), repr(targets), repr(estate),
                                " ".join(d.key for d in doms), " ".join(lb for d in doms for lb in d.labels()),
                                json.dumps(answers, ensure_ascii=False), repr(built)])
        for word in (marker, login, "ks-vcs8"):
            self.assertNotIn(word, everywhere)
        self.assert_no_secret("\n".join(logs.output), probe, repr(cfg), repr(doms), repr(targets))

    def test_review_r605_16_scheme_port_and_path_are_taken_off_and_what_is_no_host_is_refused(self):
        for written, host in (("vc7.lab", "vc7.lab"), ("https://vc7.lab/", "vc7.lab"), ("vc7.lab:443", "vc7.lab"),
                              ("vc7.lab/ui", "vc7.lab"), ("HTTPS://vc7.lab:8443/sdk?a=1#b", "vc7.lab"),
                              ("  ks-vcs7  ", "ks-vcs7"), ("10.0.0.5:443", "10.0.0.5"), ("https://10.0.0.5/", "10.0.0.5"),
                              ("[fe80::1]:443", "fe80::1"), ("fe80::1", "fe80::1"), ("", ""), ("   ", "")):
            self.assertEqual(fleet._legacy_host(written), host, written)
        for written in ("a.lab;b.lab", "a.lab b.lab", "a.lab\tb.lab", "user@vc7.lab", "https://u:p@vc7.lab/",
                        "vc7.lab/ui@x", "vc7.lab:https", "https://", ":443", "vc7.lab:", "[fe80::1]x", "vc7!.lab"):
            self.assertIsNone(fleet._legacy_host(written), written)
        # One host a place: two written together are no vCenter, and the places beside them keep their numbers.
        self.assertEqual(fleet._legacy_places("a.lab;b.lab, c.lab ,d.lab e.lab,,f.lab:443,"),
                         (["c.lab", "f.lab"], [2, 5], 5, [1, 3]))
        # A refused item at the end is a place (something was written there); an empty one is not.
        self.assertEqual(fleet._legacy_places("a.lab,b@c.lab,,"), (["a.lab"], [1], 2, [2]))

    def test_review_r605_16_the_same_host_written_two_ways_is_one_vcenter_and_said(self):
        # "a.lab:443,a.lab" were two domains of one key: the same vCenter twice in every list.
        cfg = self.config(FLEET_LEGACY_VCENTERS="ks-vcs8.rainbow.lab:443,https://ks-vcs8.rainbow.lab/ui,ks-vcs7.rainbow.lab")
        with self.assertLogs("brcm_mcp.fleet", level="INFO") as logs:
            doms, _ = asyncio.run(fleet.discover(cfg))
        self.assertEqual([d.key for d in doms], ["legacy/ks-vcs8", "legacy/ks-vcs7"])
        self.assertEqual([d.vcenter.host for d in doms], ["ks-vcs8.rainbow.lab", "ks-vcs7.rainbow.lab"])
        self.assertEqual((cfg.legacy_places, cfg.legacy_slots), ([1, 2, 3], 3))
        self.assertIn(("WARNING", "fleet: FLEET_LEGACY_VCENTERS place 2 not used: same vCenter as place 1"),
                      [(r.levelname, r.getMessage()) for r in logs.records])

    def test_review_r605_3_a_list_of_refused_items_alone_still_says_so(self):
        # With the fleet off nothing would say why no legacy vCenter shows.
        cfg = self.config(FLEET_LEGACY_VCENTERS="https://svc-url:pw-url-0008@ks-vcs8.rainbow.lab/")
        self.assertEqual((cfg.legacy, cfg.legacy_rejected, cfg.enabled, cfg.problems()), ([], [1], True, []))
        with self.assertLogs("brcm_mcp.fleet", level="INFO") as logs:
            doms, errors = asyncio.run(fleet.discover(cfg))
        self.assertEqual((doms, errors), ([], []))
        self.assertEqual([r.levelname for r in logs.records], ["WARNING"])
        self.assertIn("place 1 is not a host name", logs.output[0])
        for word in ("pw-url-0008", "svc-url", "ks-vcs8"):
            self.assertNotIn(word, "\n".join(logs.output) + repr(cfg))

    def test_review_r605_11_an_sddc_manager_item_with_a_login_is_refused_by_its_number(self):
        # #659 G-19 (review R605-11): FLEET_SDDC_MANAGERS was kept as written but for the scheme, so a
        # pasted "https://user:password@sddc/" was the SDDC Manager's name in the start log and the domains.
        cfg = self.config(FLEET_SDDC_MANAGERS="https://admin@local:pw-sddc-0009@sddc-a.rainbow.lab/, ,"
                                              "https://sddc-b.rainbow.lab:443/ui,auto",
                          FLEET_SDDC_USER="admin@local", FLEET_SDDC_PASSWORD="pw-sddc-0010")
        self.assertEqual((cfg.managers, cfg.managers_rejected, cfg.auto), (["sddc-b.rainbow.lab"], [1], True))
        self.assertEqual(fleet.manager_notes(cfg), [(logging.WARNING,
            "FLEET_SDDC_MANAGERS place 1 is not a host name -- skipped (write the host alone: no user@, "
            "no spaces, no ';'; its value is not logged)")])
        for word in ("pw-sddc-0009", "sddc-a"):
            self.assertNotIn(word, repr(cfg))
        # A list of refused items alone still starts the fleet, so the warning is said.
        alone = self.config(FLEET_SDDC_MANAGERS="https://admin:pw-sddc-0009@sddc-a.rainbow.lab", FLEET_LEGACY_VCENTERS="")
        self.assertEqual((alone.managers, alone.managers_rejected, alone.enabled, alone.problems()), ([], [1], True, []))
        with self.assertLogs("brcm_mcp.fleet", level="INFO") as logs:
            doms, errors = asyncio.run(fleet.discover(alone))
        self.assertEqual((doms, errors), ([], []))
        self.assertIn("FLEET_SDDC_MANAGERS place 1 is not a host name", "\n".join(logs.output))
        for word in ("pw-sddc-0009", "sddc-a"):
            self.assertNotIn(word, "\n".join(logs.output))

    def test_review_r662_ipv6_repeats_and_https_auto(self):
        # R662-1: "[fd00::10]:443" lost its brackets and the client could not be made (the probe stopped).
        cfg = self.config(FLEET_SDDC_MANAGERS="[fd00::10]:443, sddc-a.rainbow.lab, sddc-a.rainbow.lab:443,"
                                              "SDDC-A.rainbow.lab, https://auto",
                          FLEET_SDDC_USER="admin@local", FLEET_SDDC_PASSWORD="pw-sddc-0010", FLEET_LEGACY_VCENTERS="")
        self.assertEqual((cfg.managers, cfg.auto), (["fd00::10", "sddc-a.rainbow.lab"], True))
        # R662-2: the same SDDC Manager twice is used once, the later places said.
        self.assertEqual(cfg.managers_repeats, [(3, 2), (4, 2)])
        self.assertIn((logging.WARNING, "FLEET_SDDC_MANAGERS place 3 not used: same SDDC Manager as place 2"),
                      fleet.manager_notes(cfg))
        sddc = fleet.SddcManager("fd00::10", cfg)
        self.assertEqual(str(sddc._http.base_url), "https://[fd00::10]")
        asyncio.run(sddc.aclose())

    def test_review_r605_11_scrub_finds_an_encoded_password_and_an_error_object(self):
        acc = fleet.Account("h", "svc@vsphere.local", "p@ss!word-01")
        # R662-3: httpx writes the userinfo with "!" kept.
        self.assertEqual(fleet.scrubbed({"error": "https://svc%40vsphere.local:p%40ss!word-01@vc/"}, acc),
                         {"error": "https://svc%40vsphere.local:****@vc/"})
        said = {"error": "GET https://svc%40vsphere.local:p%40ss%21word-01@vc/sdk failed",
                "detail": "form user=svc&password=p%40ss%21word-01"}
        out = fleet.scrubbed(said, acc)
        self.assertNotIn("p%40ss%21word-01", json.dumps(out))
        # An error given as an object marks the answer failed: its other texts are cleaned too.
        obj = {"error": {"code": 401, "text": "bad p@ss!word-01"}, "reply": "login p@ss!word-01 refused"}
        self.assertEqual(fleet.scrubbed(obj, acc), {"error": {"code": 401, "text": "bad ****"},
                                                    "reply": "login **** refused"})
        # A short password is still left alone (re-QA 605-62: "1234" broke host names and build numbers).
        short = fleet.Account("h", "vcenter", "1234")
        self.assertEqual(fleet.scrubbed({"error": {"text": "esx1234"}}, short), {"error": {"text": "esx1234"}})

    def test_review_r605_4_a_bare_user_name_is_left_in_what_a_product_said(self):
        # Head c0de92a: only a full sign-in name (user@domain) is taken out. The case that held it had the
        # user "admin", which the eight-character floor alone keeps -- a longer bare name was not pinned.
        said = {"error": "not_found", "message": "Ask the NSX administrator; segment admin-seg-01",
                "detail": "user administrator, role (administrator) on svc-backup"}
        for user in ("admin", "administrator", "svc-backup"):
            acc = fleet.Account("h", user, "pw-eight-0001")
            self.assertEqual(fleet.scrubbed(dict(said), acc), said, user)
        # The password beside it is still taken out.
        self.assertEqual(fleet.scrubbed({"error": "administrator / pw-eight-0001"}, fleet.Account("h", "administrator", "pw-eight-0001")),
                         {"error": "administrator / ****"})

    def test_a_value_of_spaces_alone_is_not_set_and_a_real_one_keeps_its_spaces(self):
        # Re-QA 605-60: "FLEET_LEGACY_1_PASSWORD=   " hid the shared password and signed in with blanks.
        cfg = self.config(FLEET_LEGACY_USER="shared", FLEET_LEGACY_PASSWORD="pw-shared-0003",
                          FLEET_LEGACY_1_USER="  ", FLEET_LEGACY_1_PASSWORD=" \t ",
                          FLEET_LEGACY_2_USER="seven", FLEET_LEGACY_2_PASSWORD=" pw-seven-0002 ",
                          FLEET_LEGACY_9_PASSWORD="   ")
        self.assertEqual(self.accounts(cfg), [("ks-vcs8", "shared", "pw-shared-0003"), ("ks-vcs7", "seven", " pw-seven-0002 ")])
        self.assertEqual([a.source for a in cfg.legacy_accounts], ["FLEET_LEGACY_*", "FLEET_LEGACY_2_*"])
        self.assertEqual(cfg.legacy_stray, [])               # a blank numbered entry is no entry
        # Blank at every step: no account, not a blank one.
        mods, backend, built = self.product()
        cfg = self.config(FLEET_LEGACY_PASSWORD="  ", VC_PASSWORD=" ", FLEET_LEGACY_2_PASSWORD="pw-seven-0002",
                          FLEET_LEGACY_2_USER="seven")
        _, targets, logs = self.discovered(cfg, mods, backend)
        self.assertEqual(cfg.legacy_missing(0), ["FLEET_LEGACY_1_PASSWORD"])
        self.assertEqual([b[0] for b in built], ["ks-vcs7.rainbow.lab"])
        self.assertIn("fleet: legacy ks-vcs8: FLEET_LEGACY_1_PASSWORD is not set -- this vCenter is skipped",
                      [r.getMessage() for r in logs.records if r.levelname == "WARNING"])

    def test_halves_from_two_steps_are_a_warning_and_one_step_is_not(self):
        cfg = self.config(FLEET_LEGACY_1_USER="eight", FLEET_LEGACY_PASSWORD="pw-shared-0003", FLEET_LEGACY_USER="shared")
        with self.assertLogs("brcm_mcp.fleet", level="INFO") as logs:
            asyncio.run(fleet.discover(cfg))
        self.assertEqual([(r.levelname, r.getMessage()) for r in logs.records if "credentials" in r.getMessage()], [
            ("WARNING", "fleet: legacy ks-vcs8: credentials from user from FLEET_LEGACY_1_USER, password from "
                        "FLEET_LEGACY_PASSWORD -- the two halves come from different steps"),
            ("INFO", "fleet: legacy ks-vcs7: credentials from FLEET_LEGACY_*")])
        text = "\n".join(logs.output)
        self.assertNotIn("eight", text)
        self.assert_no_secret(text)
        # A config built by hand has one account and no step to differ in.
        self.config()
        hand = fleet.FleetConfig(legacy=["ks-vcs7.rainbow.lab"], legacy_user="u", legacy_password="pw-shared-0003")
        with self.assertLogs("brcm_mcp.fleet", level="INFO") as logs:
            asyncio.run(fleet.discover(hand))
        self.assertEqual([r.levelname for r in logs.records], ["INFO"])

    def test_one_vcenter_with_a_wrong_account_is_its_own_row_and_the_others_answer(self):
        # Rule 3 across the legacy vCenters: the copies are real build_targets copies of a stand-in product
        # that signs in only with the account its vCenter expects.
        mods, backend, _ = self.product()
        # The second vCenter's password is the first's: a copy-paste slip in the env file.
        cfg = self.config(VC_HOST="ks-vcs9-mgmt.rainbow.lab", OPS_HOST="ks-ops.rainbow.lab", API_HOST="",
                          BRCM_PRIMARY_PLATFORM="vcf", BRCM_INFRA_CHARS="2800",
                          FLEET_LEGACY_1_USER="eight", FLEET_LEGACY_1_PASSWORD="pw-eight-0001",
                          FLEET_LEGACY_2_USER="seven", FLEET_LEGACY_2_PASSWORD="pw-eight-0001")
        with mock.patch.dict(sys.modules, mods), self.assertLogs("brcm_mcp", level="DEBUG") as logs:
            doms, errors = asyncio.run(fleet.discover(cfg))
            targets = fleet.build_targets(doms, [backend], ("vcenter",))
            self.assertEqual(os.environ["VC_PASSWORD"], "pw-vc-0004")            # the overlay is taken back
            self.assertEqual([sorted(t.servers) for t in targets], [["vcenter"], ["vcenter"]])
            out = Gateway(targets).ask("ops_query", VMWARE)
        self.assertEqual(errors, [])
        rows = {r[1]: r for r in table(out["reply"])}
        self.assertEqual(rows["ks-vcs8.rainbow.lab"][3:], ["8.0.3.00400", "연결됨"])
        self.assertEqual(rows["ks-vcs7.rainbow.lab"][2:], ["ks-vcs7", "읽지 못함", infra.NOT_CONNECTED])
        self.assertEqual(rows["ks-ops.rainbow.lab (Operations)"][3:], ["9.0.1.0", "연결됨"])     # the mounted vCenter
        said = json.dumps(out, ensure_ascii=False) + "\n".join(logs.output)
        for secret in self.SECRETS:
            self.assertNotIn(secret, said)


def slow_target(host, delay, version="7.0.3.01800"):
    """A legacy vCenter whose copy answers every call rightly, `delay` seconds late."""
    from fastmcp import FastMCP
    m = FastMCP("slow")

    @m.tool(name="vcenter_query")
    async def vcenter_query(request: str, name: str = ""):
        await asyncio.sleep(delay)
        return {"reply": "late"}

    @m.tool(name="vcenter_server_info")
    async def vcenter_server_info():
        await asyncio.sleep(delay)
        return {"vcenter": {"host": host, "authenticated": True, "appliance": {"version": version, "build": "1"}}}
    dom = fleet.Domain(instance=fleet.LEGACY_INSTANCE, name=host.split(".")[0], kind=fleet.LEGACY_KIND,
                       vcenter=fleet.Account(host, "u", "p"))
    return fleet.Target(dom, servers={"vcenter": m})


class TestReview605(unittest.TestCase):
    """The independent review of #605: branches no case held (R605-5), a product's line break in a table
    row (R605-8), an infrastructure whose short name is a kind word (R605-6)."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, LAB_ENV)
        self.env.start()

    def tearDown(self):
        infra.configure([])
        self.env.stop()

    def test_r605_5_a_slow_vcenter_is_a_row_that_says_so_and_the_others_answer(self):
        from brcm_mcp.incident import SLOW
        # A wide gap between the timeout and the slow copy: at 0.05 s the healthy ks-vcs8 was also "읽지 못함" on a
        # loaded CI runner (#659 G-29, runs on #660 and #662).
        slow = slow_target("ks-vcs7.rainbow.lab", 6.0)
        gw = Gateway([slow, legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400")])
        with mock.patch.object(infra, "CALL_TIMEOUT", 1.0):
            one = gw.ask("ops_query", "ks-vcs7 인프라 현황 보여줘")
            listed = gw.ask("ops_query", VMWARE)
        self.assertEqual(one["used"]["calls"], "0 read, 3 failed")
        self.assertEqual(one["used"]["read"], {"ks-vcs7.rainbow.lab": "timeout"})
        self.assertIn("vSphere (버전 읽지 못함)", one["reply"])
        self.assertEqual([r[2:] for r in table(one["reply"])],
                         [["-", f"{infra.NOT_READ}: {SLOW}"]] + [[f"{infra.NOT_READ}: {SLOW}", "-", "-"]] * 3
                         + [[f"{infra.NOT_READ}: {SLOW}", "-", "-"]])
        rows = {r[1]: r for r in table(listed["reply"])}
        self.assertEqual(rows["ks-vcs7.rainbow.lab"][3:], [infra.NOT_READ, infra.NOT_READ])
        self.assertEqual(rows["ks-vcs8.rainbow.lab"][3:], ["8.0.3.00400", "연결됨"])
        self.assertEqual(rows["ks-ops.rainbow.lab (Operations)"][3:], ["9.0.1.0", "연결됨"])
        self.assertEqual(listed["used"]["read"], {"ks-vcs7.rainbow.lab": "timeout"})

    def test_r605_5_a_merge_that_raises_leaves_the_tools_own_answer(self):
        gw = Gateway([legacy_target()])
        self.assertTrue(is_infra(gw.ask("ops_query", VMWARE)))

        async def broken(*args, **kwargs):
            raise RuntimeError("the merge itself broke")
        with mock.patch.object(infra, "answer", broken), self.assertLogs("brcm_mcp", level="ERROR") as logs:
            out = gw.ask("ops_query", VMWARE)
        self.assertEqual(out, {"ok": True, "reply": "Operations VCF fleet picture", "next": STARTERS["ops"]})
        self.assertEqual(gw.ops_calls, [VMWARE])
        self.assertIn("infra overview for 'VMware 인프라 현황 보여줘' failed", logs.output[0])

    def test_r605_5_the_list_asks_no_more_vcenters_than_one_infrastructures_answer_makes_calls(self):
        called = []

        def site(i, account=True):
            host = f"vc{i:02d}.lab"

            async def call(tool, arguments):
                called.append(host)
                return {"vcenter": {"authenticated": True, "appliance": {"version": "8.0.3", "build": "1"}}}
            return infra.Site(f"vc{i:02d}", infra.LEGACY, call=call if account else None, host=host)
        limit = infra.MAX_SITES * 3
        # Two with no account among them: they are asked nothing and use up none of the calls.
        pool = [infra.Infra(f"vc{i:02d}.lab", infra.LEGACY, [site(i, account=i not in (3, 7))]) for i in range(limit + 5)]
        rows, asked = asyncio.run(infra.read_rows(pool))
        self.assertEqual(len(called), limit)
        self.assertEqual(sorted(called), sorted(f"vc{i:02d}.lab" for i in range(limit + 2) if i not in (3, 7)))
        skipped = [f"vc{i:02d}.lab:info" for i in range(limit + 2, limit + 5)]
        self.assertEqual({k: v for k, v in asked.items() if v != "ok"}, dict.fromkeys(skipped, "skipped"))
        # A vCenter not asked is a row that says so -- never a version or a state made up, nor "not read" as if it had
        # failed (#659 G-22, R605-13).
        self.assertEqual([(r.kind, r.versions, r.state) for r in rows[-3:]],
                         [(f"vSphere {infra.UNREAD_KIND}", infra.NOT_ASKED, infra.NOT_ASKED)] * 3)
        self.assertEqual([(r.versions, r.state) for r in rows[:3]], [("8.0.3", "연결됨")] * 3)
        self.assertEqual((rows[3].versions, rows[3].state), ("-", infra.NO_ACCOUNT))

    def test_r605_19_a_long_run_of_spaces_in_a_reason_costs_no_time(self):
        import time
        t = time.monotonic()
        self.assertEqual(infra._cell("x" + " " * 200000 + "y \r\n  z"), "x" + " " * 200000 + "y  z")
        self.assertLess(time.monotonic() - t, 1.0)

    def test_r605_8_a_line_break_in_a_products_reason_does_not_break_the_row(self):
        site = infra.Site("ks-vcs7", infra.LEGACY, call=lambda *a: None, host="ks-vcs7.rainbow.lab")
        info = infra.read_info({"vcenter": {"authenticated": False, "error": "SSL: bad\r\n  handshake|eof"}})
        broken = {"error": "line one\nline two\r\n\r\nline three"}
        reply = infra.compose(infra.Infra("ks-vcs7.rainbow.lab", infra.LEGACY, [site]), [(site, broken, broken, info)], [])
        self.assertNotIn("\r", reply)
        self.assertIn(f"{infra.NOT_CONNECTED}: SSL: bad handshake/eof |", reply)
        self.assertIn(f"{infra.NOT_READ}: line one line two line three |", reply)
        # Every line of a table is a whole row: the header's number of cells, nothing left standing under it.
        blocks = reply.split("\n\n")[1:]
        self.assertEqual(len(blocks), 5)
        for block in blocks:
            title, head, rule, *body = block.split("\n")
            self.assertEqual(len(body), 1, block)
            self.assertEqual(body[0].count("|"), head.count("|"), block)
        self.assertEqual(infra._row(["a\nb", "c\r\nd", "e|f"]), "| a b | c d | e/f |")

    def test_r605_6_a_short_name_that_is_a_kind_word_names_no_infrastructure(self):
        def one(name, platform):
            return infra.Infra(name, platform, [infra.Site(name.split(".")[0], platform, host=name)])
        estate = [one("vcf.rainbow.lab", infra.VCF), one("vmware.corp", infra.LEGACY), one("vsphere.corp", infra.LEGACY),
                  one("legacy.corp", infra.LEGACY), one("infra.corp", infra.LEGACY), one("ks-vcs7.rainbow.lab", infra.LEGACY)]
        # The sentences keep the answers they have at any other site.
        self.assertEqual(infra.ask("VCF 인프라 현황 보여줘", estate), (infra.FLEET, []))   # under Operations' fleet picture
        with mock.patch.dict(os.environ, FLEET_OFF):
            self.assertEqual(infra.ask("VCF 인프라 현황 보여줘", estate), ("", []))        # Operations' own, as on main
        self.assertEqual(infra.ask(VMWARE, estate), ("all", []))
        self.assertEqual(infra.ask("vSphere 인프라 현황 보여줘", estate), ("kind", []))
        self.assertEqual(infra.ask("legacy 환경 현황 보여줘", estate), ("kind", []))
        self.assertEqual(infra.ask("VMware infra 현황 보여줘", estate), ("all", []))
        self.assertEqual(infra.ask(ITEMS, estate), ("vcf", []))
        # The whole name still names it, and so does its chip; a short name that is no kind word is one.
        for i in estate:
            self.assertEqual(infra.ask(infra.chip_for(i), estate), ("one", [i]), i.name)
            self.assertEqual(infra.resolve("인프라 현황 보여줘", i.name, estate), ("one", [i]), i.name)
        self.assertEqual(infra.ask("ks-vcs7 인프라 현황 보여줘", estate), ("one", [estate[-1]]))
        self.assertEqual([infra._labels(i) for i in estate[:2]], [["vcf.rainbow.lab"], ["vmware.corp"]])
        # The name argument alone does not make the kind word a name either.
        self.assertEqual(infra.resolve("인프라 현황 보여줘", "vcf", estate), ("", []))


# A lone mounted vCenter: no fleet, no Operations, and BRCM_PRIMARY_PLATFORM not written by anyone.
BARE_ENV = {"VC_HOST": "ks-vcs8.rainbow.lab", "OPS_HOST": "", "API_HOST": "", "BRCM_INFRA_CHARS": "2800"}
UNSURE_8 = "vCenter 8.0 (VCF 여부 미확인)"
LEFT_OUT = "VCF 여부를 확인하지 못한 인프라 1개는 뺌: ks-vcs8.rainbow.lab"


class TestFollowUp605(unittest.TestCase):
    """The two decisions after #605 (the admin, 2026-11-14). R605-2: a mounted vCenter that neither an
    SDDC Manager, an Operations nor the operator says is VCF is not called VCF, and a question for the
    VCF or the vSphere ones is "not confirmed", never "none". R605-7: "연동된"/"연결된 인프라 목록" and
    "VMware 인프라 상태 보여줘" are the list -- and no other answer's sentence came with them."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, BARE_ENV)
        self.env.start()
        os.environ.pop("BRCM_PRIMARY_PLATFORM", None)

    def tearDown(self):
        infra.configure([])
        self.env.stop()

    # ---- R605-2
    def test_r605_2_a_lone_vcenter_nothing_vouches_for_is_not_called_vcf(self):
        gw = Gateway([], version="8.0.3.00400")
        out = gw.ask("vcenter_query", "8버전 환경 보여줘")
        self.assertTrue(out["reply"].startswith(f"**ks-vcs8.rainbow.lab 인프라 현황** — {UNSURE_8}, vCenter 1개, 항목별."))
        self.assertIn("| 미확인 | ks-vcs8 | 8.0.3.00400 (24957454) | 연결됨 |", out["reply"])
        self.assertNotIn("VCF 5.x", out["reply"])
        self.assertNotIn("| VCF |", out["reply"])
        # Operations' fleet picture is a VCF answer: no chip to it from what may not be VCF -- only vCenter's starting questions.
        self.assertEqual(out["next"], STARTERS["vcenter"])
        nine = Gateway([], version="9.0.1.0").ask("vcenter_query", "9버전 환경 보여줘")
        self.assertIn("— vCenter 9.0 (VCF 여부 미확인), vCenter 1개", nine["reply"])

    def test_r605_2_a_family_asked_of_it_is_not_confirmed_never_none(self):
        gw = Gateway([], version="8.0.3.00400")
        doubt = "VCF 여부를 확인하지 못한 인프라 1개: ks-vcs8.rainbow.lab"
        for q, label in (("vSphere 환경 현황 보여줘", "vSphere"), ("레거시 환경 현황 보여줘", "vSphere"),
                         ("VCF 환경만 보여줘", "VCF"), (ITEMS, "VCF"), ("vSphere 8.0 인프라 현황", "vSphere 8.0"),
                         ("VCF 5 환경 보여줘", "VCF 5.x")):
            out = gw.ask("vcenter_query", q)
            first = out["reply"].split("\n")[0]
            self.assertEqual(first, f"연동된 {label} 환경을 확인하지 못했습니다 — {doubt}. {infra.CONNECTED}", q)
            self.assertNotIn("없습니다", out["reply"], q)
            self.assertEqual(out["used"]["none"], f"{label}: not confirmed, 1 of unknown family", q)
            self.assertIn(f"— {UNSURE_8}, vCenter 1개", out["reply"], q)

    def test_r605_2_a_version_it_does_not_run_is_still_a_plain_none(self):
        # Whichever family it is, it is no 7 and no 9: nothing to doubt. Nor a generation VCF never had.
        gw = Gateway([], version="8.0.3.00400")
        for q, first in (("vSphere 7 환경 보여줘", "연동된 vSphere 7.x 환경이 없습니다."),
                         ("VCF 9 환경 보여줘", "연동된 VCF 9.x 환경이 없습니다."),
                         ("VCF 8 환경 보여줘", f"연동된 VCF 8 세대 환경이 없습니다{NO_VCF_8}.")):
            out = gw.ask("vcenter_query", q)
            self.assertTrue(out["reply"].startswith(f"{first} {infra.CONNECTED}"), out["reply"][:120])
            self.assertNotIn("not confirmed", out["used"]["none"], q)

    def test_r605_2_what_the_operator_wrote_is_believed(self):
        with mock.patch.dict(os.environ, {"BRCM_PRIMARY_PLATFORM": "vcf"}):
            gw = Gateway([], version="8.0.3.00400")
            out = gw.ask("vcenter_query", "vSphere 환경 현황 보여줘")
            self.assertTrue(without_topology(out["reply"]).startswith(f"연동된 vSphere 환경이 없습니다. {infra.CONNECTED}\n"
                                                                      "**ks-vcs8.rainbow.lab 인프라 현황** — VCF 5.x (vCenter 8.0),"))
            self.assertEqual(out["used"]["none"], "vSphere")
            self.assertIn("| VCF | ks-vcs8 |", gw.ask("vcenter_query", "VCF 환경만 보여줘")["reply"])
        with mock.patch.dict(os.environ, {"BRCM_PRIMARY_PLATFORM": "legacy"}):
            out = Gateway([], version="8.0.3.00400").ask("vcenter_query", "vSphere 환경 현황 보여줘")
            self.assertTrue(without_topology(out["reply"]).startswith("**ks-vcs8.rainbow.lab 인프라 현황** — vSphere 8.0,"))
        # An Operations beside it: the VCF it is named by, as before.
        with mock.patch.dict(os.environ, {"OPS_HOST": "ks-ops.rainbow.lab"}):
            out = Gateway([], version="8.0.3.00400").ask("vcenter_query", "VCF 환경만 보여줘")
            self.assertTrue(without_topology(out["reply"]).startswith("**ks-ops.rainbow.lab 인프라 현황** — VCF 5.x (vCenter 8.0),"))

    def test_r605_2_both_doubts_are_said_in_the_one_sentence(self):
        gw = Gateway([legacy_target(down=True)], version="8.0.3.00400")
        out = gw.ask("vcenter_query", "vSphere 8.0 환경 보여줘")
        self.assertEqual(out["reply"].split("\n")[0],
                         "연동된 vSphere 8.0 환경을 확인하지 못했습니다 — 버전을 읽지 못한 인프라 1개: ks-vcs7.rainbow.lab, "
                         f"VCF 여부를 확인하지 못한 인프라 1개: ks-vcs8.rainbow.lab. {infra.CONNECTED}")
        self.assertEqual(out["used"]["none"], "vSphere 8.0: not confirmed, 1 unread, 1 of unknown family")

    def test_r605_2_beside_a_legacy_vcenter_it_is_listed_as_itself_and_left_out_in_so_many_words(self):
        gw = Gateway([legacy_target()], version="8.0.3.00400")
        rows = table(gw.ask("ops_query", VMWARE)["reply"])
        self.assertEqual([r[:2] for r in rows], [[UNSURE_8, "ks-vcs8.rainbow.lab (vCenter)"],
                                                 ["vSphere 7.0", "ks-vcs7.rainbow.lab"]])
        out = gw.ask("ops_query", "vSphere 환경 현황 보여줘")
        self.assertEqual(without_topology(out["reply"]).split("\n")[:2],
                         ["**ks-vcs7.rainbow.lab 인프라 현황** — vSphere 7.0, vCenter 1개, 항목별.",
                          "VCF 여부를 확인하지 못한 인프라 1개는 뺌: ks-vcs8.rainbow.lab"])
        # Its own version still chooses it: that much was read.
        self.assertIn(f"— {UNSURE_8},", gw.ask("ops_query", "vCenter 8 환경 보여줘")["reply"])

    def test_r605_2_the_lab_is_answered_as_before_with_the_variable_unset(self):
        # 159: the mounted vCenter is a domain of the SDDC Manager, the other two are written as legacy.
        os.environ.update(VC_HOST="ks-vcs9-mgmt.rainbow.lab", OPS_HOST="ks-ops.rainbow.lab")
        gw = Gateway([primary_target("ks-vcs9-mgmt.rainbow.lab", instance=SDDC),
                      legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400"), legacy_target()])
        out = gw.ask("ops_query", VMWARE)
        self.assertEqual([r[:2] for r in table(out["reply"])],
                         [["VCF 9.x", SDDC], ["vSphere 8.0", "ks-vcs8.rainbow.lab"], ["vSphere 7.0", "ks-vcs7.rainbow.lab"]])
        out = gw.ask("ops_query", "6버전 환경 보여줘")
        self.assertTrue(out["reply"].startswith(f"연동된 6.x 환경이 없습니다. {infra.CONNECTED}"))
        self.assertNotIn("미확인", json.dumps(out, ensure_ascii=False))

    # ---- the independent QA of #620
    def test_qa_620_1_a_value_that_is_neither_word_is_read_as_not_set_and_logged_once(self):
        for value in ("legcy", "unknown", "미확인", "0", "x" * 60):
            infra._WARNED.clear()
            with mock.patch.dict(os.environ, {"BRCM_PRIMARY_PLATFORM": value}):
                with self.assertLogs("brcm_mcp.infra", "WARNING") as logged:
                    gw = Gateway([], version="8.0.3.00400")
                    out = gw.ask("vcenter_query", "8버전 환경 보여줘")
                    gw.ask("vcenter_query", "VCF 환경만 보여줘")
            self.assertIn(f"— {UNSURE_8},", out["reply"], value)
            self.assertEqual(len(logged.records), 1, value)                        # once, not once a question
            self.assertIn(repr(value[:40]), logged.output[0])
            self.assertNotIn("x" * 41, logged.output[0])
        # The words it always took, whatever their case and the blanks around them.
        for value, kind in ((" VCF ", "VCF 5.x (vCenter 8.0)"), ("Legacy", "vSphere 8.0"), ("vSphere", "vSphere 8.0"),
                            ("레거시", "vSphere 8.0")):
            with mock.patch.dict(os.environ, {"BRCM_PRIMARY_PLATFORM": value}):
                out = Gateway([], version="8.0.3.00400").ask("vcenter_query", "8버전 환경 보여줘")
            self.assertIn(f"— {kind},", out["reply"], value)

    def test_g24_an_unset_platform_beside_an_operations_is_said_once_in_the_log(self):
        # #659 G-24 (admin decision 11-19): registration defines VCF or vSphere; a hand-written env that leaves the kind
        # out is read as VCF because OPS_HOST is set -- said once, with what to do, not once a question.
        infra._WARNED.clear()
        env = {"VC_HOST": "ks-vcs9-mgmt.rainbow.lab", "OPS_HOST": "ks-ops.rainbow.lab"}
        with mock.patch.dict(os.environ, env):
            os.environ.pop("BRCM_PRIMARY_PLATFORM", None)
            with self.assertLogs("brcm_mcp.infra", "WARNING") as logged:
                gw = Gateway([], version="8.0.3.00400")
                gw.ask("vcenter_query", "8버전 환경 보여줘")
                gw.ask("vcenter_query", "VCF 환경만 보여줘")
        said = [r for r in logged.output if "is not set" in r]
        self.assertEqual(len(said), 1, logged.output)
        self.assertIn("brcm-setup infra", said[0])
        self.assertIn("BRCM_PRIMARY_PLATFORM=legacy", said[0])
        # Written, nothing is said.
        infra._WARNED.clear()
        with mock.patch.dict(os.environ, dict(env, BRCM_PRIMARY_PLATFORM="vcf")):
            with self.assertNoLogs("brcm_mcp.infra", "WARNING"):
                Gateway([], version="8.0.3.00400").ask("vcenter_query", "8버전 환경 보여줘")
        # A typo is its own warning (QA 620-1), not also "is not set": the operator did write a value (review R748-5,
        # R748b-3 -- reverting that fix left every test green).
        infra._WARNED.clear()
        with mock.patch.dict(os.environ, dict(env, BRCM_PRIMARY_PLATFORM="legcy")):
            with self.assertLogs("brcm_mcp.infra", "WARNING") as logged:
                Gateway([], version="8.0.3.00400").ask("vcenter_query", "8버전 환경 보여줘")
        self.assertTrue(any("neither vcf nor legacy" in r for r in logged.output), logged.output)
        self.assertFalse(any("is not set" in r for r in logged.output), logged.output)

    def test_qa_620_3_a_version_of_a_family_leaves_it_out_in_so_many_words(self):
        gw = Gateway([legacy_target("ks-old8.rainbow.lab", version="8.0.3.00400")], version="8.0.3.00400")
        out = gw.ask("ops_query", "vSphere 8 환경 보여줘")
        self.assertEqual(without_topology(out["reply"]).split("\n")[:2],
                         ["**ks-old8.rainbow.lab 인프라 현황** — vSphere 8.0, vCenter 1개, 항목별.", LEFT_OUT])
        # A version it does not run leaves nothing out.
        self.assertNotIn("뺌", Gateway([legacy_target()], version="8.0.3.00400").ask("ops_query", "vSphere 7 환경 보여줘")["reply"])

    @main_vcf_answer
    def test_qa_620_3_the_vcf_ones_alone_leave_it_out_in_the_tables_and_in_the_list(self):
        one = Gateway([vcf_target()], version="8.0.3.00400")
        for q in (ITEMS, "VCF 환경만 보여줘"):
            self.assertEqual(one.ask("ops_query", q)["reply"].split("\n")[:2],
                             ["**sddc-a.lab 인프라 현황** — VCF 9.x, vCenter 1개, 항목별.", LEFT_OUT], q)
        two = Gateway([vcf_target(), vcf_target("ks-b-vc.rainbow.lab", "ks-b", "sddc-b.lab")], version="8.0.3.00400")
        for q in (ITEMS, "VCF 환경만 보여줘"):
            lines = two.ask("ops_query", q)["reply"].split("\n")
            self.assertIn("VCF", lines[0], q)
            self.assertEqual(lines[1], LEFT_OUT, q)
            self.assertEqual(len(table("\n".join(lines))), 2, q)
        # The whole list leaves nothing out: it is a row of it.
        whole = two.ask("ops_query", VMWARE)["reply"]
        self.assertNotIn("뺌", whole)
        self.assertEqual(len(table(whole)), 3)

    def test_qa_620_3_4_one_whose_version_was_not_read_either_is_a_doubt_and_says_so(self):
        gw = Gateway([], down=True)
        out = gw.ask("vcenter_query", "vSphere 7 환경 보여줘")
        lines = out["reply"].split("\n")
        self.assertEqual(lines[0], "연동된 vSphere 7.x 환경을 확인하지 못했습니다 — VCF 여부를 확인하지 못한 인프라 1개: "
                                   f"ks-vcs8.rainbow.lab(버전도 읽지 못함). {infra.CONNECTED}")
        self.assertEqual(out["used"]["none"], "vSphere 7.x: not confirmed, 1 of unknown family")
        # QA 620-7: the kind of an unread one keeps the mark.
        self.assertIn("— vCenter (버전 읽지 못함) (VCF 여부 미확인), vCenter 1개", lines[1])
        # No family asked: the version alone is the doubt, as for any other infrastructure.
        out = gw.ask("vcenter_query", "7버전 환경 보여줘")
        self.assertEqual(out["reply"].split("\n")[0], "연동된 7.x 환경을 확인하지 못했습니다 — 버전을 읽지 못한 인프라 1개: "
                                                      f"ks-vcs8.rainbow.lab. {infra.CONNECTED}")

    def test_qa_620_3_it_sorts_between_the_vcf_and_the_vsphere_of_its_version(self):
        gw = Gateway([legacy_target("ks-old8.rainbow.lab", version="8.0.3.00400"), vcf_target(version="8.0.3.00400")],
                     version="8.0.3.00400")
        self.assertEqual([r[0] for r in table(gw.ask("ops_query", VMWARE)["reply"])],
                         ["VCF 5.x (vCenter 8.0)", UNSURE_8, "vSphere 8.0"])

    # ---- R605-7
    def lab(self):
        infra.configure([legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400"), legacy_target()])

    def taken(self, q, scope):
        self.assertEqual(infra.asks_for_infra(q), scope, q)
        for tool in ("ops_query", "vcenter_query"):
            self.assertEqual(route(tool, q), infra.ROUTE, q)

    def refused(self, q):
        self.assertEqual(infra.asks_for_infra(q), "", q)
        for tool in ("ops_query", "vcenter_query"):
            self.assertNotEqual(route(tool, q), infra.ROUTE, q)

    def test_r605_7_connected_and_state_ask_for_the_list(self):
        self.lab()
        for q in ("연동된 인프라 목록 보여줘", "연결된 인프라 목록 보여줘", "VMware 인프라 상태 보여줘",
                  "연동된 VMware 인프라 현황 보여줘", "VMware 인프라 상태 알려줘", "VMware 환경 상태 보여줘"):
            self.taken(q, "all")
        self.taken("ks-vcs7 인프라 상태 보여줘", "one")
        self.taken("vSphere 환경 상태 보여줘", "kind")
        gw = Gateway([legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400"), legacy_target()])
        self.assertEqual(gw.ask("vcenter_query", "연동된 인프라 목록 보여줘")["reply"],
                         gw.ask("vcenter_query", "등록된 인프라 목록 보여줘")["reply"])
        self.assertEqual(gw.ask("ops_query", "VMware 인프라 상태 보여줘")["reply"], gw.ask("ops_query", VMWARE)["reply"])

    def test_r605_7_state_beside_another_asking_word_is_someone_elses(self):
        self.lab()
        # As a plain asking word "상태" took these two from the answers they had.
        self.assertEqual(route("vcenter_query", "VMware 인프라 상태 요약"), "ops_query")      # Operations' fleet picture
        self.assertEqual(route("ops_query", "VMware 인프라 상태 요약"), "")
        for tool in ("ops_query", "vcenter_query"):
            self.assertEqual(route(tool, "VMware 환경 상태 어때요"), "issues")
        for q in ("VMware 인프라 상태 요약", "VMware 인프라 상태 요약해줘", "VMware 인프라 상태 개요", "VMware 환경 상태 어때요",
                  "VMware 인프라 상태 어때", "ks-vcs7 인프라 상태 요약해줘", "vSphere 환경 상태 어때",
                  "VMware 인프라 상태 점검해줘"):
            self.refused(q)

    def test_r605_7_a_subjects_state_and_what_is_connected_to_it_stay_the_subjects(self):
        self.lab()
        # "연동된 인프라 상태 보여줘" is the list since #659 G-25 (QA 620-9): TestReview659Fleet.
        # "연동된 인프라 보여줘" is the list since #768 G-54 (the admin 11-21): TestReview659Fleet.
        for q in ("VCF 인프라 현황 보여줘", "VCF 인프라 상태 보여줘", "인프라 상태 요약", "인프라 상태 보여줘",
                  "호스트 상태 보여줘", "클러스터 상태 보여줘",
                  "VM 상태 보여줘", "esx08 상태", "NSX 상태", "NSX 환경 상태 보여줘", "vCenter 연결 상태",
                  "모든 vCenter 연결 상태 보여줘", "모든 vCenter 상태 보여줘", "VMware 인프라 연결 상태 보여줘",
                  "VMware 인프라 호스트 상태 보여줘", "연결된 호스트", "연결된 호스트 목록 보여줘",
                  "연동된 vCenter 목록 보여줘", "연결된 데이터스토어 목록 보여줘", "ks-vcs7 상태 보여줘",
                  "ks-vcs7 연결 상태", "ks-vcs7 에 연결된 호스트", "전체 인프라 현황 보여줘",
                  "VMware 인프라 현황 좀 볼 수 있어?"):
            self.refused(q)

    def test_r605_7_one_infrastructure_is_still_no_list(self):
        infra.configure([])
        with mock.patch.dict(os.environ, LAB_ENV):
            for q in ("연동된 인프라 목록 보여줘", "연결된 인프라 목록 보여줘", "VMware 인프라 상태 보여줘"):
                self.refused(q)


def shaped_vcenter(datacenters, clusters, standalone=(), cap=2800, alarms=None):
    """vcenter_mcp's real ToolService over another inventory: `datacenters` (names), `clusters` {name: [host]} and
    `standalone` hosts (each its own ComputeResource, named after it -- as vSphere names a host added to a
    datacenter). Only the datacenter list, the cluster sweep and the host sweep are another inventory's; the rest is
    the demo's (the overview counts do not need to agree with it for these tests) -- and the triggered alarms when
    `alarms` is given: [(alarm, entity, entity_type, red|yellow)], or an exception for a read that fails."""
    svc = VC_DEMO.build(cap)
    hosts = [(h, c) for c, hs in clusters.items() for h in hs] + [(h, h) for h in standalone]

    class Rest(VC_DEMO.Rest):
        async def send(self, prepared):
            if prepared.url.split("?")[0].rstrip("/").endswith("api/vcenter/datacenter"):
                return 200, [{"datacenter": f"datacenter-{i + 2}", "name": n} for i, n in enumerate(datacenters)], {}
            return await super().send(prepared)

    class Vim(VC_DEMO.Vim):
        async def collect(self, kind, properties):
            if kind == "ClusterComputeResource":
                return [{"name": c, "_moid": f"domain-c{i + 8}", "summary.numHosts": len(hs), "host": [],
                         "summary.overallStatus": "green"} for i, (c, hs) in enumerate(clusters.items())]
            return await super().collect(kind, properties)

        async def collect_map(self, kind, properties):
            if kind == "HostSystem":
                return {f"host-{i}": {"name": h, "_cluster": c, **({"vm": []} if "vm" in properties else {})}
                        for i, (h, c) in enumerate(hosts)}
            return await super().collect_map(kind, properties)

        async def collect_triggered_alarms(self):
            if alarms is None:
                return await super().collect_triggered_alarms()
            if isinstance(alarms, Exception):
                raise alarms
            return [{"alarm": a, "entity": e, "entity_type": t, "status": c, "time": f"2026-11-17 09:{i % 60:02d} KST",
                     "acknowledged": False, "acknowledged_by": "", "description": ""}
                    for i, (a, e, t, c) in enumerate(alarms)]
    svc.client, svc.vim = Rest(), Vim()
    return svc


def class_lines(reply):
    """{class: [node id]} and {class: its definition} of the reply's mermaid block."""
    import re
    body = reply.split("```mermaid\n", 1)[1].split("\n```", 1)[0]
    return ({m.group(2): m.group(1).split(",") for m in re.finditer(r"^class ([n\d,]+) (\w+)$", body, re.M)},
            dict(re.findall(r"^classDef (\w+) (.+)$", body, re.M)))


HOST_DOWN = "Host connection and power state"
CONSOLIDATION = "Virtual machine Consolidation Needed status"


class TestLegacyTopologyAlarmColours(unittest.TestCase):
    """The admin, 11-17 16:42: "토폴로지가 오브젝트 색깔은 우리 VCF 인프라 현황처럼 만들어야해. 기본 색깔은 통일하고 해당 객체에
    대한 알람이 있으면 알람에 따라 색깔을 다르게." Every node of a legacy vCenter's topology has the one default look, and
    only an object vCenter's own triggered alarms name is coloured, in the two classes of Operations' fleet picture.
    The alarms are the answer table ⑤ is read from; when they were not all read there is no colour and the line under
    the picture says why."""

    NAME = "ks-vcs7.rainbow.lab"
    ASK = f"{NAME} 인프라 현황 보여줘"
    CHIP = f"{NAME} 인프라 토폴로지 보여줘"
    TWO = {"cl-a": ["esx01.lab", "esx02.lab"], "cl-b": ["esx03.lab"]}
    READING = ("※ 읽는 법: 왼쪽에서 오른쪽으로 vCenter, 데이터센터, 클러스터, 호스트 순이고 색 있는 칸은 이 vCenter 의 트리거된 알람이 걸린 "
               "객체(red 분홍, yellow 노랑)입니다 — Operations 건강 색이 아닙니다.")
    NOT_PAINTED = "칠하지 않음 — 인프라 현황의 ⑤ 트리거된 알람 수에는 포함."

    def setUp(self):
        self.env = mock.patch.dict(os.environ, LAB_ENV)
        self.env.start()

    def tearDown(self):
        infra.configure([])
        self.env.stop()

    def ask(self, alarms=None, q=None, datacenters=("dc-1",), clusters=None, standalone=(), ko=False, tool="ops_query"):
        svc = shaped_vcenter(list(datacenters), clusters or self.TWO, standalone, alarms=alarms)
        svc.config.table_labels = ko
        self.vcs7 = legacy_target(self.NAME, svc=svc)
        gw = Gateway([self.vcs7, primary_target("ks-vcs9-mgmt.rainbow.lab", instance=SDDC)], version="9.1.1.0")
        self.copy = self.vcs7.servers["vcenter"]
        return gw.ask(tool, q or self.ASK)

    def painted(self, out):
        """{node label: class} of the answer's picture; every class line names nodes the picture has and a class it
        defines, and no class is defined that paints nothing (valid mermaid after any fold)."""
        nodes, _ = mermaid_nodes(out["reply"])
        members, defined = class_lines(out["reply"])
        self.assertEqual(sorted(members), sorted(defined))
        got = {}
        for cls, ids in members.items():
            for i in ids:
                self.assertIn(i, nodes)
                self.assertNotIn(nodes[i], got)
                got[nodes[i]] = cls
        return got

    def line(self, out):
        return next(ln for ln in out["reply"].split("\n") if ln.startswith("※ "))

    # ---- the look
    def test_the_two_classes_are_operations_to_the_value(self):
        from product_mcp import topology as ops
        from product_mcp.trend import CAPTION_MARK
        for cls, value in infra.infratopo._CLASS_DEF.items():
            self.assertEqual(ops._CLASS_DEF[cls], value)
        self.assertEqual({infra.infratopo._COLOUR[c] for c in ("red", "yellow")},
                         {ops._HEALTH_CLASS["RED"], ops._HEALTH_CLASS["YELLOW"]})
        self.assertEqual(infra.infratopo._COLOUR["red"], ops._HEALTH_CLASS["RED"])
        self.assertEqual(infra.infratopo.CAPTION_MARK, CAPTION_MARK)
        self.assertIn("색 있는 칸은", ops.FLEET_READING)
        self.assertIn("RED·ORANGE 분홍, YELLOW 노랑", ops.FLEET_READING)

    def test_no_alarm_is_one_default_look_and_says_so(self):
        out = self.ask(alarms=[])
        self.assertEqual(self.painted(out), {})
        block = out["reply"].split("```mermaid\n", 1)[1].split("\n```", 1)[0]
        for word in ("classDef", "class ", "style ", "fill:"):
            self.assertNotIn(word, block)
        self.assertEqual(self.line(out), self.READING + " 그림의 객체 중 트리거된 알람이 걸린 객체 없음.")
        # The shapes say the kind, as before.
        self.assertIn("n1{{vCenter: ks-vcs7}}\nn2([데이터센터: dc-1])\nn3(클러스터: cl-a)\nn4[호스트: esx01.lab]", block)

    def test_the_demo_vcenter_paints_the_host_with_the_red_alarm_only(self):
        """159's ks-vcs7: a red host alarm and a yellow VM consolidation alarm -- the VM is not drawn, and not painted
        onto its host or cluster."""
        svc = VC_DEMO.build(2800)
        self.vcs7 = legacy_target(self.NAME, svc=svc)
        gw = Gateway([self.vcs7, primary_target("ks-vcs9-mgmt.rainbow.lab", instance=SDDC)], version="9.1.1.0")
        out = gw.ask("ops_query", self.ASK)
        self.assertEqual(self.painted(out), {"호스트: esx11.rainbow.lab": "bad"})
        self.assertIn("\nclassDef bad fill:#fde2e1,stroke:#c0392b,color:#7f1d1d\nclass n8 bad\n```\n", out["reply"])
        self.assertEqual(self.line(out), self.READING + " 알람이 걸린 객체 1개(red 1, yellow 0) — 확인(ack)된 알람도 칠함. 그림에 없는 대상(VM 등)의 "
                                                        "알람 1개는 " + self.NOT_PAINTED)
        # Table ⑤'s own read: no call more than before.
        self.assertEqual(sorted(self.vcs7.servers["vcenter"].calls), LEGACY_ASKS)
        self.assertIn("| 레거시 | ks-vcs7 | 1 | 1 | Host connection and power state (esx11.rainbow.lab) |", out["reply"])
        alone = gw.ask("vcenter_query", self.CHIP)
        self.assertEqual(self.painted(alone), {"호스트: esx11.rainbow.lab": "bad"})
        self.assertEqual(self.line(alone), self.line(out))

    def test_red_wins_on_one_object_and_each_kind_is_matched_by_its_type_and_name(self):
        out = self.ask(alarms=[("Host memory usage", "esx01.lab", "HostSystem", "yellow"),
                               (HOST_DOWN, "esx01.lab", "HostSystem", "red"),
                               ("Host memory usage", "esx01.lab", "HostSystem", "yellow"),
                               ("vSAN health", "cl-b", "ClusterComputeResource", "yellow"),
                               ("Datacenter alarm", "dc-1", "Datacenter", "yellow"),
                               ("Memory Exhaustion on ks-vcs7", "Datacenters", "Folder", "red")])
        self.assertEqual(self.painted(out), {"호스트: esx01.lab": "bad", "클러스터: cl-b": "warn", "데이터센터: dc-1": "warn",
                                             "vCenter: ks-vcs7": "bad"})
        # Operations' order: each class's definition, then its nodes, as they first appear in the picture.
        tail = out["reply"].split("```mermaid\n", 1)[1].split("\n```", 1)[0].split("\n")[-4:]
        self.assertEqual([ln.split(" ")[0] + " " + ln.split(" ")[-1] if ln.startswith("class ") else ln.split(" ")[1]
                          for ln in tail], ["bad", "class bad", "warn", "class warn"])
        self.assertTrue(self.line(out).endswith(" 알람이 걸린 객체 4개(red 2, yellow 2) — 확인(ack)된 알람도 칠함."), self.line(out))

    def test_an_alarm_on_what_is_not_drawn_paints_nothing_and_is_counted(self):
        """A VM named as a host, a datastore, a folder that is not the root, a standalone host's ComputeResource, a
        host of another name: nothing is painted by a name alone or onto a parent (the table ⑤ still counts them)."""
        out = self.ask(alarms=[(CONSOLIDATION, "vm-1", "VirtualMachine", "yellow"),
                               (CONSOLIDATION, "esx01.lab", "VirtualMachine", "red"),
                               ("Datastore usage on disk", "cl-a", "Datastore", "red"),
                               ("Folder alarm", "dc-1", "Folder", "red"),
                               ("x", "esx90.lab", "ComputeResource", "red"),
                               (HOST_DOWN, "esx01", "HostSystem", "red"),
                               (HOST_DOWN, "ESX02.lab", "HostSystem", "red"),
                               # The root folder is a Folder of that name: a VM named so is not the vCenter (R719-1).
                               (CONSOLIDATION, "Datacenters", "VirtualMachine", "yellow")], standalone=["esx90.lab"])
        self.assertEqual(self.painted(out), {})
        self.assertEqual(self.line(out), self.READING + " 그림의 객체 중 트리거된 알람이 걸린 객체 없음. 그림에 없는 대상(VM 등)의 "
                                                        "알람 8개는 " + self.NOT_PAINTED)
        self.assertIn("| 레거시 | ks-vcs7 | 6 | 2 |", out["reply"])

    def test_a_standalone_host_and_a_datacenter_among_several_are_painted(self):
        out = self.ask(alarms=[("x", "dc-b", "Datacenter", "yellow"), (HOST_DOWN, "esx09.lab", "HostSystem", "red")],
                       datacenters=("dc-a", "dc-b"), clusters={"cl-1": ["esx01.lab"]}, standalone=["esx09.lab"])
        self.assertEqual(self.painted(out), {"데이터센터: dc-b": "warn", "호스트: esx09.lab · 단독": "bad"})
        self.assertIn("데이터센터 확인 못 함", out["reply"])

    def test_159_korean_labels_are_read(self):
        out = self.ask(alarms=[(HOST_DOWN, "esx02.lab", "HostSystem", "red"), (CONSOLIDATION, "vm-1", "VirtualMachine", "yellow"),
                               ("c", "cl-b", "ClusterComputeResource", "yellow")], ko=True)
        self.assertEqual(self.painted(out), {"호스트: esx02.lab": "bad", "클러스터: cl-b": "warn"})
        self.assertIn(" 알람이 걸린 객체 2개(red 1, yellow 1) — 확인(ack)된 알람도 칠함. 그림에 없는 대상(VM 등)의 알람 1개는 ", self.line(out))
        # The product's Korean alarm table, as 159 prints it: the status column is 상태.
        marks = infra.infratopo.read_marks({
            "headline": "vCenter 에 트리거된 알람 2개 — red 1, yellow 1, 미확인 2.", "used": {"source": "vsphere-sdk"},
            "data": {"table": "| 알람 | entity | entity_type | 상태 | 시각 | 확인 |\n|---|---|---|---|---|---|\n"
                              "| a | esx1 | HostSystem | red | t | 아니오 |\n| b | cl | ClusterComputeResource | yellow | t | 아니오 |"}})
        self.assertEqual((marks.by, marks.outside, marks.error),
                         ({("host", "esx1"): "bad", ("cluster", "cl"): "warn"}, 0, ""))

    # ---- honesty: no colour is never "no alarm"
    def test_alarms_that_were_not_all_read_paint_nothing_and_the_line_says_why(self):
        cases = (
            (RuntimeError("alarm read failed"), "vCenter 가 알람 표를 돌려주지 않음"),
            # Past the product's cap the table is cut (rows, columns or cells): which, the answer does not say.
            ([(HOST_DOWN, "esx01.lab", "HostSystem", "red")] + [(CONSOLIDATION, f"vm-{i:03d}", "VirtualMachine", "yellow")
                                                               for i in range(40)], "알람 41개의 표가 답 상한에 맞춰 잘림"),
        )
        for alarms, why in cases:
            for q in (self.ASK, self.CHIP):
                out = self.ask(alarms=alarms, q=q, tool="vcenter_query")
                self.assertEqual(self.painted(out), {}, why)
                self.assertEqual(self.line(out), f"{self.READING} 알람을 읽지 못해 색을 칠하지 않음 — {why}.", q)
                self.assertNotIn("객체 없음", self.line(out))

    def test_what_table_5_could_not_read_the_picture_does_not_paint(self):
        """One read for both: when table ⑤ says 읽지 못함, the line under the picture gives the same reason."""
        with mock.patch.object(infra, "read_alarms", lambda payload: {"error": "알람 수를 읽지 못함"}):
            out = self.ask(alarms=[(HOST_DOWN, "esx02.lab", "HostSystem", "red")])
        self.assertEqual(self.painted(out), {})
        self.assertEqual(self.line(out), f"{self.READING} 알람을 읽지 못해 색을 칠하지 않음 — 알람 수를 읽지 못함.")
        self.assertIn("| 레거시 | ks-vcs7 | 읽지 못함", out["reply"].split("**⑤ 트리거된 알람**")[1])

    def test_what_the_reader_cannot_trust_is_an_error_never_no_alarm(self):
        read = infra.infratopo.read_marks
        head = "vCenter 에 트리거된 알람 2개 — red 1, yellow 1, 미확인 2."
        row = {"alarm": "a", "entity": "esx1", "entity_type": "HostSystem", "status": "red"}
        ok = {"headline": head, "used": {"source": "vsphere-sdk"}, "data": [row, dict(row, entity="vm", entity_type="VirtualMachine")]}
        self.assertEqual((read(ok).by, read(ok).outside, read(ok).error), ({("host", "esx1"): "bad"}, 1, ""))
        self.assertEqual(read(None).error, infra.FAILED)
        self.assertEqual(read(ok, "시간 초과").error, "시간 초과")
        self.assertEqual(read({"error": "no_match"}).error, "vCenter 가 알람 표를 돌려주지 않음")
        self.assertEqual(read(dict(ok, error="x")).error, "vCenter 가 알람 표를 돌려주지 않음")
        self.assertEqual(read(dict(ok, truncated=True)).error, "알람 2개의 표가 답 상한에 맞춰 잘림")
        # A row the table reader lost (a "|" in a name): fewer rows than the headline counts.
        self.assertEqual(read(dict(ok, data=[row])).error, "알람 2개 중 1개만 읽힘")
        self.assertEqual(read(dict(ok, headline="vCenter 에 트리거된 알람.")).error, "알람 수를 읽지 못함")
        # No type column: a VM named as a host would paint the host.
        bare = [{k: v for k, v in r.items() if k != "entity_type"} for r in ok["data"]]
        self.assertEqual(read(dict(ok, data=bare)).error, "알람 표에 대상 종류(entity_type) 열이 없음")
        none = read({"headline": "vCenter 에 트리거된 알람이 없습니다 (vCenter 의 triggeredAlarmState 를 읽음).", "data": []})
        self.assertEqual((none.by, none.outside, none.total, none.error), ({}, 0, 0, ""))
        # A status that is no colour of ours, and a row with no object, are counted, not painted.
        odd = read(dict(ok, data=[dict(row, status="gray"), dict(row, entity="")]))
        self.assertEqual((odd.by, odd.outside), ({}, 2))

    def test_a_slow_alarm_read_is_said_in_the_line_of_the_picture_alone(self):
        import asyncio as aio

        async def call(tool, arguments):
            await aio.sleep(5)
        marks = asyncio.run(infra.infratopo.ask_marks(call, infra.ALARM_REQUEST, 0.05, 1))
        self.assertEqual(marks.error, "시간 초과")
        topo = infra.infratopo.Topology("vc", ["dc"], [infra.infratopo.Group("cl", ["h1"], 1)])
        self.assertTrue(infra.infratopo.reading(topo).endswith(" 알람을 읽지 않아 색을 칠하지 않음."))     # nobody read them
        topo.alarms = marks
        self.assertTrue(infra.infratopo.reading(topo).endswith(" 알람을 읽지 못해 색을 칠하지 않음 — 시간 초과."))
        for text, _ in infra.infratopo.drawings(topo):
            self.assertNotIn("class", text)
            self.assertIn("칠하지 않음 — 시간 초과.", text)

    # ---- folds
    BIG = {f"cl-{c}": [f"esx{c}{n:02d}.dc.example.lab" for n in range(12)] for c in "abc"}
    BIG_ALARMS = [(HOST_DOWN, "esxa11.dc.example.lab", "HostSystem", "red"),
                  (HOST_DOWN, "esxa10.dc.example.lab", "HostSystem", "yellow"),
                  (HOST_DOWN, "esxb00.dc.example.lab", "HostSystem", "yellow"),
                  ("c", "cl-c", "ClusterComputeResource", "yellow")]

    def test_a_folded_host_keeps_its_alarm_on_the_fold(self):
        out = self.ask(alarms=self.BIG_ALARMS, clusters=self.BIG)
        self.assertEqual(out["used"]["topology"], "folded to 5 hosts a cluster")
        self.assertEqual(self.painted(out), {"호스트 ×7 · 알람 2": "bad", "호스트: esxb00.dc.example.lab": "warn", "클러스터: cl-c": "warn"})
        nodes, edges = mermaid_nodes(out["reply"])
        self.assertEqual(children(nodes, edges, "클러스터: cl-a")[-1], "호스트 ×7 · 알람 2")
        self.assertEqual(children(nodes, edges, "클러스터: cl-b")[-1], "호스트 ×7")
        # The line counts objects, folded or not.
        self.assertTrue(self.line(out).endswith(" 알람이 걸린 객체 4개(red 1, yellow 3) — 확인(ack)된 알람도 칠함."), self.line(out))
        self.assertLessEqual(infra.wire_len(out), 2800)

    def test_every_step_of_the_ladder_keeps_every_alarm_and_is_valid(self):
        """At every fold and every cap: each alarmed object is a painted node or inside a painted fold that counts
        it; the class lines name only nodes the picture still has."""
        many = {f"cl-{i:02d}": [f"esx{i:02d}{n}.lab" for n in range(3)] for i in range(12)}
        alarms = [(HOST_DOWN, "esx110.lab", "HostSystem", "red"), ("c", "cl-09", "ClusterComputeResource", "yellow"),
                  (HOST_DOWN, "esx000.lab", "HostSystem", "yellow"), ("d", "dc-1", "Datacenter", "yellow")]
        import re
        seen = set()
        for clusters, rows in ((self.BIG, self.BIG_ALARMS), (many, alarms)):
            for limit in ("2800", "2000", "1500", "1200", "1000", "800"):
                with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": limit}):
                    out = self.ask(alarms=rows, clusters=clusters, q=self.CHIP, tool="vcenter_query")
                self.assertLessEqual(infra.wire_len(out), int(limit))
                seen.add(out["used"]["topology"])
                if "```mermaid" not in out["reply"]:
                    continue
                self.assertIn(f" 알람이 걸린 객체 {len(rows)}개(", self.line(out), limit)
                if "색 있는 칸은" in self.line(out):
                    got = self.painted(out)
                    counted = sum(int(m.group(1)) if (m := re.search(r"알람 (\d+)$", label)) else 1 for label in got)
                else:       # no class lines: the labels carry it
                    self.assertEqual(class_lines(out["reply"]), ({}, {}))
                    labels = mermaid_nodes(out["reply"])[0].values()
                    counted = sum(int(m.group(1)) if (m := re.search(r"알람 (\d+) (?:red|yellow)$", label)) else 1
                                  for label in labels if re.search(r"알람(?: \d+)? (?:red|yellow)$", label))
                self.assertEqual(counted, len(rows), (limit, out["reply"]))
        self.assertTrue({"folded to 0 hosts a cluster", "folded to 8 clusters"} <= seen or len(seen) >= 4, seen)

    def test_folded_clusters_and_datacenters_keep_their_alarms(self):
        topo = infra.infratopo.Topology("vc", [f"dc-{i}" for i in range(8)],
                                        [infra.infratopo.Group(f"cl-{i}", [f"h{i}"], 1) for i in range(3)])
        topo.alarms = infra.infratopo.Alarms(by={("dc", "dc-7"): "warn", ("cluster", "cl-2"): "warn", ("host", "h1"): "bad",
                                                 ("host", "gone"): "bad"}, outside=1, total=5)
        root, _ = infra.infratopo.tree(topo, 0, 1)
        marks = {n.label: n.mark for n, _ in infra.infratopo._walk(root) if n.mark}
        self.assertEqual(marks, {"데이터센터 ×2 · 알람 1": "warn", "클러스터 ×2 · 호스트 2 · 알람 2": "bad"})
        # A host alarm on a name the picture does not have is counted with what is not drawn.
        self.assertTrue(infra.infratopo.reading(topo).endswith(
            " 알람이 걸린 객체 3개(red 1, yellow 2) — 확인(ack)된 알람도 칠함. 그림에 없는 대상(VM 등)의 알람 2개는 " + self.NOT_PAINTED))
        # Unstyled: the label says the worst colour the class line would have painted.
        chart = infra.infratopo.mermaid(root, styled=False)
        self.assertIn("[[클러스터 ×2 · 호스트 2 · 알람 2 red]]", chart)
        self.assertNotIn("class", chart)

    def test_parents_that_may_be_clusters_keep_their_alarms_drawn_or_folded(self):
        G = infra.infratopo.Group
        topo = infra.infratopo.Topology("vc", ["dc"], [G("cl-0", ["h0"], 1)], unknown=[G("p1", ["h1"], 1), G("p2", ["h2"], 1)],
                                        total_clusters=3)
        topo.alarms = infra.infratopo.Alarms(by={("cluster", "p1"): "warn", ("host", "h2"): "bad"}, total=2)
        marks = lambda root: {n.label: n.mark for n, _ in infra.infratopo._walk(root) if n.mark}       # noqa: E731
        self.assertEqual(marks(infra.infratopo.tree(topo, None)[0]), {"p1": "warn", "호스트: h2": "bad"})
        self.assertEqual(marks(infra.infratopo.tree(topo, 0, 8)[0]), {"부모 ×2 · 호스트 2 · 알람 2": "bad"})
        self.assertIn(" 알람이 걸린 객체 2개(red 1, yellow 1) — 확인(ack)된 알람도 칠함.", infra.infratopo.reading(topo))

    def test_the_line_gives_way_before_a_host_name_does(self):
        """The demo vCenter's picture alone at a 1,000 cap: every host is still named, and the line under it has
        dropped the way the picture runs -- never what a colour is or what the alarms said."""
        with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "1000"}):
            self.vcs7 = legacy_target(self.NAME)
            gw = Gateway([self.vcs7, primary_target("ks-vcs9-mgmt.rainbow.lab", instance=SDDC)], version="9.1.1.0")
            out = gw.ask("vcenter_query", self.CHIP)
        self.assertEqual(out["used"]["topology"], "drawn")
        # At this cap the class lines went too: the label says what the colour would have.
        self.assertEqual(self.painted(out), {})
        self.assertIn("\nn8[호스트: esx11.rainbow.lab · 알람 red]\n", out["reply"])
        self.assertEqual(self.line(out), "※ '알람 red'·'알람 yellow' 가 붙은 칸은 이 vCenter 의 트리거된 알람이 걸린 객체(접힌 칸은 그 안의 수)"
                                         "입니다 — Operations 건강 색이 아닙니다. 알람이 걸린 객체 1개(red 1, yellow 0) — 확인(ack)된 알람도 칠함. 그림에 없는 "
                                         "대상(VM 등)의 알람 1개는 " + self.NOT_PAINTED)
        self.assertLessEqual(infra.wire_len(out), 1000)

    def test_an_alarm_read_that_raises_never_fails_the_picture(self):
        async def boom(*a, **k):
            raise RuntimeError("alarms")
        with mock.patch.object(infra.infratopo, "ask_marks", boom):
            out = self.ask(alarms=[(HOST_DOWN, "esx02.lab", "HostSystem", "red")], q=self.CHIP, tool="vcenter_query")
        self.assertEqual(self.painted(out), {})
        self.assertEqual(self.line(out), f"{self.READING} 알람을 읽지 못해 색을 칠하지 않음 — {infra.FAILED}.")

    def test_the_text_tree_says_the_alarm_in_the_label(self):
        with mock.patch.dict(os.environ, {"VC_TOPOLOGY_CHART": "text"}):
            out = self.ask(alarms=[(HOST_DOWN, "esx02.lab", "HostSystem", "red"), ("c", "cl-b", "ClusterComputeResource", "yellow")])
        self.assertIn("│  └─ 호스트: esx02.lab · 알람 red\n", out["reply"])
        self.assertIn("└─ 클러스터: cl-b · 알람 yellow\n", out["reply"])
        self.assertNotIn("classDef", out["reply"])
        self.assertEqual(self.line(out), "※ 읽는 법: 위에서 아래로 vCenter, 데이터센터, 클러스터, 호스트 순이고 '알람 red'·'알람 yellow' 가 붙은 "
                                         "칸은 이 vCenter 의 트리거된 알람이 걸린 객체(접힌 칸은 그 안의 수)입니다 — Operations 건강 색이 "
                                         "아닙니다. 알람이 걸린 객체 2개(red 1, yellow 1) — 확인(ack)된 알람도 칠함.")

    def test_switched_off_asks_and_says_nothing_of_colours(self):
        with mock.patch.dict(os.environ, {"BRCM_INFRA_TOPOLOGY": "off"}):
            out = self.ask(alarms=[(HOST_DOWN, "esx02.lab", "HostSystem", "red")])
        self.assertEqual(sorted(self.copy.calls), TABLE_ASKS)
        for word in ("mermaid", "※", "classDef", "칠하지"):
            self.assertNotIn(word, out["reply"])


TOPOLOGY_MARK = " 인프라 토폴로지** —"


def section(reply):
    """(the topology of a reply, "" when it has none; the reply without it -- what the reply was before). The admin,
    11-17 11:29: the topology is always the top of a legacy infrastructure's answer, under nothing but a sentence
    that says the answer is not what was asked (topology_at)."""
    lines = reply.split("\n")
    at = next((i for i, ln in enumerate(lines[:3]) if ln.startswith("**") and TOPOLOGY_MARK in ln), None)
    if at is None:
        return "", reply
    start = len("\n".join(lines[:at])) + (1 if at else 0)
    end = reply.find("\n\n", start)
    return reply[start:end], reply[:start] + reply[end + 2:]


def topology_at(reply):
    """The line the topology starts on (0: the first), None when the reply has none."""
    return next((i for i, ln in enumerate(reply.split("\n")) if ln.startswith("**") and TOPOLOGY_MARK in ln), None)


def without_topology(reply):
    return section(reply)[1]


def mermaid_nodes(reply):
    """{node id: label} and [(from, arrow, to)] of the reply's mermaid block."""
    import re
    body = reply.split("```mermaid\n", 1)[1].split("\n```", 1)[0]
    nodes, edges = {}, []
    for ln in body.split("\n"):
        m = re.fullmatch(r"(n\d+)(\{\{|\(\[|\[\[|\(|\[)(.*?)(\}\}|\]\)|\]\]|\)|\])", ln)
        if m:
            nodes[m.group(1)] = m.group(3)
            continue
        m = re.fullmatch(r"(n\d+)(==>|-->|-\.->)(n\d+)", ln)
        if m:
            edges.append((m.group(1), m.group(2), m.group(3)))
    return nodes, edges


def children(nodes, edges, label):
    """The labels under the node labelled `label`, in drawing order."""
    me = next(k for k, v in nodes.items() if v == label)
    return [nodes[b] for a, _, b in edges if a == me]


class TestLegacyTopology(unittest.TestCase):
    """The admin, 11-17: "인프라현황 볼때 레거시 환경은 토폴로지가 안보이는데, 레거시 환경은 VC - dc -클러스터 - 호스트 이렇게
    토폴로지 만들어줘" and "기존 표출되는 정보도 유지해야해." A legacy infrastructure's answer keeps every table as it was and
    gets its topology above them -- always the first thing of the answer (the admin, 11-17 11:29: "토폴로지가 항상 젤
    위에 있어야해") -- read (infratopo) from that vCenter's own answers with the calls the tables are read
    with. A VCF infrastructure and the list are as they were."""

    NAME = "ks-vcs7.rainbow.lab"
    ASK = f"{NAME} 인프라 현황 보여줘"
    CHIP = f"{NAME} 인프라 토폴로지 보여줘"

    def setUp(self):
        self.env = mock.patch.dict(os.environ, LAB_ENV)
        self.env.start()

    def tearDown(self):
        infra.configure([])
        self.env.stop()

    def lab(self, svc=None, down=False):
        self.vcs7 = legacy_target(self.NAME, svc=svc, down=down)
        self.gw = Gateway([self.vcs7, primary_target("ks-vcs9-mgmt.rainbow.lab", instance=SDDC)], version="9.1.1.0")
        self.copy = self.vcs7.servers.get("vcenter")
        return self.gw

    def without(self, q, svc=None, **env):
        """The answer with the topology switched off: what the answer was before (no topology call at all)."""
        with mock.patch.dict(os.environ, dict(env, BRCM_INFRA_TOPOLOGY="off")):
            self.lab(svc)
            out = self.gw.ask("ops_query", q)
        self.assertEqual(sorted(self.copy.calls), TABLE_ASKS)
        return out

    def test_the_tables_are_byte_identical_and_the_topology_is_under_them(self):
        before = self.without(self.ASK)
        self.lab()
        out = self.gw.ask("ops_query", self.ASK)
        topo, below = section(out["reply"])
        self.assertEqual(below, before["reply"])
        self.assertTrue(topo.startswith(f"**{self.NAME} 인프라 토폴로지** — vSphere 7.0, vCenter → 데이터센터 → 클러스터 → 호스트"
                                        "(VM 은 그리지 않음). 항목별 현황은 그림 아래.\n```mermaid\n"), topo)
        # The first line of the answer is the topology's; the tables' own headline is the first line under it.
        self.assertEqual(out["reply"].split("\n")[0], topo.split("\n")[0])
        self.assertEqual(below.split("\n")[0], before["reply"].split("\n")[0])
        # Above the headline and every table (the admin, 11-17 11:29: "토폴로지가 항상 젤 위에 있어야해").
        reply = out["reply"]
        self.assertLess(reply.index("```"), reply.index(f"**{self.NAME} 인프라 현황**"))
        self.assertLess(reply.index(f"**{self.NAME} 인프라 현황**"), reply.index("**① vCenter**"))
        self.assertEqual(reply, f"{topo}\n\n{before['reply']}")
        self.assertEqual(out["next"], before["next"])
        self.assertEqual({k: v for k, v in out["used"].items() if k != "topology"}, before["used"])
        self.assertEqual(out["used"]["topology"], "drawn")
        self.assertIn("```mermaid", out["note"])
        self.assertEqual(sorted(self.copy.calls), LEGACY_ASKS)
        self.assertEqual(self.gw.vc.calls, [])
        self.assertLessEqual(infra.wire_len(out), 2800)

    def test_the_demo_vcenter_is_its_datacenter_its_clusters_and_their_hosts(self):
        self.lab()
        reply = self.gw.ask("ops_query", self.ASK)["reply"]
        nodes, edges = mermaid_nodes(reply)
        self.assertEqual(children(nodes, edges, "vCenter: ks-vcs7"), ["데이터센터: rainbow-dc"])
        self.assertEqual(children(nodes, edges, "데이터센터: rainbow-dc"), ["클러스터: mgmt-cluster", "클러스터: rainbow-cluster"])
        # The host sweep's parents: every demo host is in rainbow-cluster, mgmt-cluster has none.
        self.assertEqual(children(nodes, edges, "클러스터: rainbow-cluster"),
                         [f"호스트: esx{n}.rainbow.lab" for n in ("08", "09", "10", "11")])
        self.assertEqual(children(nodes, edges, "클러스터: mgmt-cluster"), [])
        self.assertIn('title: "『 ks-vcs7 토폴로지 -- 데이터센터 1, 클러스터 2, 호스트 4 』"', reply)
        self.assertNotIn("VM", section(reply)[0].split("```mermaid")[1].split("\n```")[0])

    def test_hosts_outside_a_cluster_hang_under_their_datacenter(self):
        self.lab(shaped_vcenter(["dc-seoul"], {"cl-a": ["esx01.lab", "esx02.lab"], "cl-empty": []},
                                standalone=["esx90.lab", "10.0.0.91"]))
        reply = self.gw.ask("ops_query", self.ASK)["reply"]
        nodes, edges = mermaid_nodes(reply)
        self.assertEqual(children(nodes, edges, "데이터센터: dc-seoul"),
                         ["클러스터: cl-a", "클러스터: cl-empty", "호스트: 10.0.0.91 · 단독", "호스트: esx90.lab · 단독"])
        self.assertEqual(children(nodes, edges, "클러스터: cl-a"), ["호스트: esx01.lab", "호스트: esx02.lab"])
        self.assertNotIn("클러스터: esx90.lab", nodes.values())
        self.assertNotIn("확인 못 함", reply)

    def test_two_datacenters_are_drawn_but_no_cluster_is_put_in_one(self):
        """No answer of the vCenter says which datacenter a cluster is in: never guessed (rule 4)."""
        self.lab(shaped_vcenter(["dc-a", "dc-b"], {"cl-1": ["esx01.lab"], "cl-2": ["esx02.lab"]}, ["esx09.lab"]))
        out = self.gw.ask("ops_query", self.ASK)
        nodes, edges = mermaid_nodes(out["reply"])
        self.assertEqual(children(nodes, edges, "vCenter: ks-vcs7"), ["데이터센터: dc-a", "데이터센터: dc-b", "데이터센터 확인 못 함"])
        self.assertEqual(children(nodes, edges, "데이터센터: dc-a"), [])
        self.assertEqual(children(nodes, edges, "데이터센터: dc-b"), [])
        self.assertEqual(children(nodes, edges, "데이터센터 확인 못 함"), ["클러스터: cl-1", "클러스터: cl-2", "호스트: esx09.lab · 단독"])
        self.assertIn("데이터센터 2개(dc-a, dc-b) — vCenter 답에 클러스터가 어느 데이터센터에 있는지가 없어 클러스터·호스트를 "
                      "'데이터센터 확인 못 함' 아래에 그림.", out["reply"])
        self.assertIn('title: "『 ks-vcs7 토폴로지 -- 데이터센터 2, 클러스터 2, 호스트 3 』"', out["reply"])

    def test_many_hosts_fold_per_cluster_then_the_chip_draws_it_alone(self):
        clusters = {f"cl-{c}": [f"esx{c}{n:02d}.dc.example.lab" for n in range(12)] for c in "abc"}
        svc = shaped_vcenter(["dc-1"], clusters)
        before = self.without(self.ASK, svc)
        self.lab(svc)
        out = self.gw.ask("ops_query", self.ASK)
        topo, below = section(out["reply"])
        self.assertEqual(below, before["reply"])
        self.assertLessEqual(infra.wire_len(out), 2800)
        self.assertTrue(out["used"]["topology"].startswith("folded to"), out["used"])
        nodes, edges = mermaid_nodes(out["reply"])
        under = children(nodes, edges, "클러스터: cl-a")
        self.assertTrue(under[-1].startswith("호스트 ×"), under)
        self.assertEqual(len(under) - 1 + int(under[-1].split("×")[1]), 12)
        self.assertIn("호스트는 클러스터마다", topo)
        # A cap the folded picture does not fit beside the tables: the chip, and every table as it was.
        for limit in ("1900", "1500"):
            with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": limit}):
                before = self.without(self.ASK, svc)
                self.lab(svc)
                out = self.gw.ask("ops_query", self.ASK)
            topo, below = section(out["reply"])
            self.assertEqual(below, before["reply"], limit)
            self.assertLessEqual(infra.wire_len(out), int(limit))
            if out["used"]["topology"] == "chip":
                self.assertEqual(topo, f"**{self.NAME} 인프라 토폴로지** — vSphere 7.0, 답 상한 때문에 그림을 뺌: "
                                       f"'{self.CHIP}' 로 따로 볼 수 있음. 항목별 현황은 아래.")
                self.assertEqual(out["next"][-1], self.CHIP)
                self.assertNotIn("mermaid", out["note"])
        self.assertEqual(out["used"]["topology"], "chip")
        # The chip: the picture alone, as folded as the cap needs, with the way back to the tables.
        for limit in ("2800", "1500", "1000"):
            with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": limit}):
                self.lab(svc)
                alone = self.gw.ask("vcenter_query", self.CHIP)
            self.assertEqual(alone["reply"].split("\n")[0],
                             f"**{self.NAME} 인프라 토폴로지** — vCenter → 데이터센터 → 클러스터 → 호스트(VM 은 그리지 않음).")
            self.assertIn("```mermaid", alone["reply"])
            self.assertNotIn("① vCenter", alone["reply"])
            self.assertLessEqual(infra.wire_len(alone), int(limit), limit)
            # The picture alone has no table ⑤ to share the alarm read with: a fourth call (the colours).
            self.assertEqual(sorted(self.copy.calls), CHIP_ASKS)
            # The way back to the tables, where there is room for it: at 1,000 these 36 hosts' picture with the line
            # under it (what a colour is, what the alarms said) is the cap to the char, and a picture is kept before
            # a chip here (run_topology) -- main had 19 chars to spare for it.
            if limit != "1000":
                self.assertEqual(alone["next"][0], self.ASK)
            elif alone.get("next"):
                self.assertEqual(alone["next"][0], self.ASK)
            else:
                # No chip only because not even this one fits beside the picture (R719 review).
                self.assertGreater(infra.wire_len(dict(alone, next=[self.ASK])), 1000)

    def test_a_failed_or_slow_read_is_one_line_and_the_tables_stay(self):
        import asyncio as aio
        from fastmcp import FastMCP
        from vcenter_mcp.tools import slim_result
        before = self.without(self.ASK)
        # A tool that raises comes back as an error payload (raise_on_error=False): not the cluster list.
        for why, line in (("fail", "vCenter 가 클러스터 목록을 돌려주지 않음(JSON 답 없음(도구 오류))"), ("slow", "시간 초과")):
            svc = VC_DEMO.build(2800)
            m = FastMCP("legacy")
            m.calls, m.info = [], []

            @m.tool(name="vcenter_query")
            async def vcenter_query(request: str, name: str = "", _why=why, _m=m, _svc=svc):
                _m.calls.append(request)
                if request in infra.infratopo.REQUESTS[1:]:
                    if _why == "fail":
                        raise RuntimeError("sweep failed")
                    await aio.sleep(8)      # well past the timeout below, whatever the load
                return slim_result(await _svc.query(request=request, name=name, limit=15))

            @m.tool(name="vcenter_server_info")
            async def vcenter_server_info(_m=m):
                _m.info.append(1)
                return {"vcenter": {"host": "legacy.lab", "authenticated": True,
                                    "appliance": {"version": "7.0.3.01800", "build": "24957454"}}}
            dom = fleet.Domain(instance=fleet.LEGACY_INSTANCE, name="ks-vcs7", kind=fleet.LEGACY_KIND,
                               vcenter=fleet.Account(self.NAME, "u", "p"))
            gw = Gateway([fleet.Target(dom, servers={"vcenter": m}),
                          primary_target("ks-vcs9-mgmt.rainbow.lab", instance=SDDC)], version="9.1.1.0")
            # 3 s, not 1: the calls that must answer (the overview, the alarms, the version) took over a second on a
            # loaded runner and the tables then read "읽지 못함" -- this test failed on main for that alone. 6 s since
            # 12-01: two CI runs of #874 (1,465 tests in one process) still timed the failing call out at 3 s; the slow
            # case sleeps 8 s, so it still times out.
            with mock.patch.object(infra, "CALL_TIMEOUT", 6.0):
                out = gw.ask("ops_query", self.ASK)
            topo, below = section(out["reply"])
            self.assertEqual(below, before["reply"], why)
            self.assertEqual(topo, f"**{self.NAME} 인프라 토폴로지** — vSphere 7.0, 토폴로지를 읽지 못함: {line}. 항목별 현황은 아래.", why)
            self.assertEqual(out["used"]["topology"], "failed")
            self.assertEqual(out["used"]["calls"], before["used"]["calls"], why)
            self.assertNotIn("mermaid", out["note"])
            with mock.patch.object(infra, "CALL_TIMEOUT", 6.0):
                alone = gw.ask("ops_query", self.CHIP)
            self.assertIn(f"토폴로지를 읽지 못함: {line}.", alone["reply"], why)

    def test_an_answer_that_is_not_the_datacenter_list_is_no_datacenter(self):
        """The datacenter list alone failing: the clusters and hosts are drawn, under a box that says so."""
        topo = infra.infratopo.assemble("vc", infra.infratopo.read_datacenters({"error": "not_found"}),
                                        ([("cl-1", 1)], 1),
                                        ([infra.infratopo.Group("cl-1", ["esx01"], 1)], 1))
        root, _ = infra.infratopo.tree(topo, None)
        self.assertEqual([c.label for c in root.children], ["데이터센터 확인 못 함"])
        self.assertEqual(infra.infratopo.notes(topo, None, False)[0],
                         "데이터센터 목록을 읽지 못해 클러스터·호스트를 '데이터센터 확인 못 함' 아래에 그림.")
        # A cluster table with no host names (the product drops them over its cap): counted, said so.
        topo = infra.infratopo.assemble("vc", ["dc"], ([("cl-1", 3)], 1), ([infra.infratopo.Group("cl-1", [], 3)], 3))
        root, folded = infra.infratopo.tree(topo, None)
        self.assertEqual([c.label for c in root.children[0].children[0].children], ["호스트 ×3"])
        self.assertIn("vCenter 답에 호스트 이름이 없는 곳은 수로만 그림.", infra.infratopo.notes(topo, None, folded))

        # A call that raises (a copy's client, the hand-over's call) is the failed line, never an exception.
        async def broken(tool, arguments):
            raise ConnectionError("reset")
        got = asyncio.run(infra.read_topology(infra.Site("vc", infra.LEGACY, call=broken)))
        self.assertEqual(got.error, infra.FAILED)

    def test_names_that_are_mermaid_syntax_are_drawn_safely(self):
        self.lab(shaped_vcenter(['dc"1'], {"cl[a](b)#;": ["esx<1>.lab", "esx{2}`.lab"]}))
        reply = self.gw.ask("ops_query", self.ASK)["reply"]
        nodes, edges = mermaid_nodes(reply)
        self.assertEqual(children(nodes, edges, "vCenter: ks-vcs7"), ["데이터센터: dc 1"])
        self.assertEqual(children(nodes, edges, "데이터센터: dc 1"), ["클러스터: cl a b"])
        self.assertEqual(children(nodes, edges, "클러스터: cl a b"), ["호스트: esx 1 .lab", "호스트: esx 2 .lab"])
        for label in nodes.values():
            self.assertNotRegex(label, r'[()"\'<>\[\]{}|@`#;\\]')
        # A "|" in a name splits the product's own table row, which the table reader cannot read: those hosts are
        # counted from the headline, never dropped unsaid (the cluster too: the headline's count).
        self.lab(shaped_vcenter(["dc-1"], {"cl|x": ["esx01.lab", "esx02.lab"], "cl-ok": ["esx03.lab"]}))
        reply = self.gw.ask("ops_query", self.ASK)["reply"]
        nodes, edges = mermaid_nodes(reply)
        self.assertEqual(children(nodes, edges, "데이터센터: dc-1"), ["클러스터: cl-ok", "클러스터 ×1", "읽지 못한 호스트 ×2"])
        self.assertIn("vCenter 의 호스트 표에서 읽지 못한 호스트 2대는", reply)
        self.assertIn("호스트 3 』", reply)

    def test_a_vcenter_with_no_cluster_is_its_hosts_under_the_datacenter(self):
        self.lab(shaped_vcenter(["dc-1"], {}, ["esx1.lab", "esx2.lab"]))
        nodes, edges = mermaid_nodes(self.gw.ask("ops_query", self.ASK)["reply"])
        self.assertEqual(children(nodes, edges, "데이터센터: dc-1"), ["호스트: esx1.lab · 단독", "호스트: esx2.lab · 단독"])

    def test_vc_topology_chart_text_is_a_tree_and_off_asks_nothing(self):
        self.lab(shaped_vcenter(["dc-1"], {"cl-1": ["esx01", "esx02"]}, ["esx09"]))
        with mock.patch.dict(os.environ, {"VC_TOPOLOGY_CHART": "text"}):
            out = self.gw.ask("ops_query", self.ASK)
        topo, _ = section(out["reply"])
        self.assertEqual(topo.split("\n", 1)[1].split("\n```")[0], "\n".join([
            "```text", "ks-vcs7 토폴로지 -- 데이터센터 1, 클러스터 1, 호스트 3", "vCenter: ks-vcs7", "└─ 데이터센터: dc-1",
            "   ├─ 클러스터: cl-1", "   │  ├─ 호스트: esx01", "   │  └─ 호스트: esx02", "   └─ 호스트: esx09 · 단독"]))
        self.assertIn("```text", out["note"])
        for env in ({"VC_TOPOLOGY_CHART": "off"}, {"BRCM_INFRA_TOPOLOGY": "off"}):
            with mock.patch.dict(os.environ, env):
                self.lab()
                out = self.gw.ask("ops_query", self.ASK)
            self.assertEqual(section(out["reply"])[0], "")
            self.assertNotIn("topology", out["used"])
            self.assertEqual(sorted(self.copy.calls), TABLE_ASKS)

    @main_vcf_answer
    def test_a_vcf_infrastructure_and_the_list_are_as_they_were(self):
        self.lab()
        for q in (f"{SDDC} 인프라 현황 보여줘", VMWARE, "VCF 환경만 보여줘", "VCF 인프라 항목별 현황 보여줘"):
            self.copy.calls.clear()
            self.gw.vc.calls.clear()
            out = self.gw.ask("ops_query", q)
            self.assertEqual(section(out["reply"])[0], "", q)
            self.assertNotIn("topology", out["used"], q)
            self.assertNotIn(TOPOLOGY_MARK, out["reply"], q)
            for vc in (self.copy, self.gw.vc):
                self.assertFalse(set(vc.calls) & set(infra.infratopo.REQUESTS), q)
        # A kind that is the one legacy infrastructure: its tables and its topology.
        for q in ("7버전 환경 보여줘", "레거시 환경 현황 보여줘"):
            out = self.gw.ask("ops_query", q)
            self.assertTrue(is_infra(out), q)
            self.assertIn(TOPOLOGY_MARK, out["reply"], q)

    def test_the_mounted_legacy_vcenter_draws_its_own(self):
        with mock.patch.dict(os.environ, {"BRCM_PRIMARY_PLATFORM": "legacy", "VC_HOST": self.NAME}):
            gw = Gateway([], version="7.0.3.01800")
            out = gw.ask("vcenter_query", "ks-vcs7 인프라 현황 보여줘")
            self.assertEqual(topology_at(out["reply"]), 0)
            self.assertTrue(section(out["reply"])[1].startswith(f"**{self.NAME} 인프라 현황** — vSphere 7.0, vCenter 1개, 항목별."))
            nodes, edges = mermaid_nodes(out["reply"])
            self.assertEqual(children(nodes, edges, "vCenter: ks-vcs7"), ["데이터센터: rainbow-dc"])
            self.assertEqual(sorted(gw.vc.calls), LEGACY_ASKS)
            self.assertEqual(out["next"], STARTERS["vcenter"])      # no chip to another infrastructure: the starting questions
            alone = gw.ask("vcenter_query", "ks-vcs7 인프라 토폴로지 보여줘")
            self.assertIn("```mermaid", alone["reply"])

    def test_which_sentences_draw_the_topology_alone(self):
        self.lab()
        estate = infra.infras(infra._no_call)
        legacy = [i for i in estate if i.name == self.NAME]
        for q, name in ((self.CHIP, ""), ("ks-vcs7 인프라 토폴로지 보여줘", ""), ("ks-vcs7 인프라 구성도", ""),
                        ("인프라 토폴로지 보여줘", "ks-vcs7")):
            self.assertEqual(infra.resolve(q, name, estate), ("one", legacy), q)
            out = self.gw.ask("ops_query", q, **({"name": name} if name else {}))
            self.assertEqual((out["used"]["view"], out["used"]["infra"]), ("topology", self.NAME), q)
        # Not this module's: a VCF infrastructure's picture is Operations'; no name; no estate word; other words.
        for q in (f"{SDDC} 인프라 토폴로지 보여줘", "VMware 인프라 구성도", "VMware 인프라 토폴로지 보여줘", "인프라 토폴로지 보여줘",
                  "ks-vcs7 토폴로지 보여줘", "ks-vcs7 구성도 그려줘", "ks-vcs7 인프라 현황 토폴로지", "VCF 인프라 구성도 보여줘",
                  "ks-vcs7 인프라 호스트 토폴로지", "vSphere 구성도 그려줘"):
            self.assertEqual(infra.resolve(q, "", estate)[0], "", q)
        # The name beside the sentence names a VCF infrastructure (its SDDC Manager): not this picture (mutant 16).
        self.assertEqual(infra.resolve("인프라 현황 보여줘", "ks-sddc9-mgr", estate)[0], "one")
        self.assertEqual(infra.resolve("인프라 토폴로지 보여줘", "ks-sddc9-mgr", estate), ("", []))
        self.assertEqual(infra.resolve("인프라 토폴로지 보여줘", "ks-vcs7", estate), ("one", legacy))
        # "그려줘" too (review F7) -- beside the topology word only.
        for q in ("ks-vcs7 인프라 토폴로지 그려줘", "ks-vcs7 인프라 구성도 그려 줘", "ks-vcs7 인프라 토폴로지 그려주세요"):
            self.assertEqual(infra.resolve(q, "", estate), ("one", legacy), q)
        for q in ("VMware 인프라 현황 그려줘", "ks-vcs7 인프라 현황 그려줘", "인프라 그려줘"):
            self.assertEqual(infra.resolve(q, "", estate)[0], "", q)

    # ---- review #710 (round 1)
    def capture(self, q, **env):
        """(infra, read, skipped, asked, estate, topo) build() got for `q`: the ladder can then be swept without the
        gateway (a few thousand calls)."""
        got = {}
        real = infra.build

        def spy(one, read, skipped=None, ask_read=None, limit=None, estate=None, frame=None, topo=None, fleet=None):
            got.update(args=(one, read, skipped, ask_read), estate=estate, topo=topo, fleet=fleet, frame=frame)
            return real(one, read, skipped, ask_read, limit, estate, frame, topo, fleet)
        with mock.patch.dict(os.environ, env), mock.patch.object(infra, "build", spy):
            self.gw.ask("ops_query", q)
        return got

    def test_f1_at_every_cap_the_tables_are_mains_whatever_the_topology(self):
        """The tables are never smaller than main's at the same cap because of the topology: under the picture (or
        with none) the reply is the BRCM_INFRA_TOPOLOGY=off reply, at every cap from 600 to 2800 -- for the answer as
        it is, under a notice line (the VM-not-found summary) and under the "none of that kind" sentence."""
        line = "'ks-vcs7' 이라는 VM 은 ks-vcs7·기본 vCenter 에서 찾지 못해 ks-vcs7.rainbow.lab 인프라 현황으로 답합니다."
        frames = (None, infra.Frame(lead=(line, "")), infra.none_lead("VCF"))
        for svc in (None, shaped_vcenter(["dc-1"], {f"cl-{c}": [f"esx{c}{n:02d}.dc.example.lab" for n in range(12)]
                                                    for c in "abc"})):
            self.lab(svc)
            got = self.capture(self.ASK)
            self.assertIsNotNone(got["topo"])
            seen = set()
            for frame in frames:
                for limit in range(600, 2801, 4):
                    with_it = infra.build(*got["args"], limit, got["estate"], frame, got["topo"])
                    main = infra.build(*got["args"], limit, got["estate"], frame, None)
                    topo, rest = section(with_it["reply"])
                    seen.add(with_it["used"].get("topology", "plain"))
                    self.assertEqual(rest, main["reply"], (limit, frame))
                    # Within the cap -- or, under main's smallest shape, no bigger than main's (it says what it left out).
                    self.assertLessEqual(infra.wire_len(with_it), max(limit, infra.wire_len(main)), (limit, frame))
                    if not topo:
                        # No picture: main's payload, to the byte, with at most the marker.
                        self.assertEqual({k: v for k, v in with_it.items() if k != "used"},
                                         {k: v for k, v in main.items() if k != "used"}, limit)
                        self.assertEqual({k: v for k, v in with_it["used"].items() if k != "topology"}, main["used"], limit)
                    elif frame is not None:
                        # The notice line stays first; the topology right under it (the admin accepted, 11-17).
                        self.assertEqual(topology_at(with_it["reply"]), 2 if frame.lead[-1] == "" else 1, limit)
                    else:
                        self.assertEqual(topology_at(with_it["reply"]), 0, limit)
            # Every step of the ladder was reached somewhere in the sweep.
            self.assertTrue({"chip", "plain"} <= seen and seen & {"drawn", "folded to 0 hosts a cluster"}, seen)
        # The reviewer's repro: the demo inventory at 976~1000 and 1084~1108 is main's five tables.
        self.lab()
        got = self.capture(self.ASK)
        for limit in list(range(976, 1001, 4)) + list(range(1084, 1109, 4)):
            self.assertEqual(section(infra.build(*got["args"], limit, got["estate"], None, got["topo"])["reply"])[1],
                             infra.build(*got["args"], limit, got["estate"], None, None)["reply"], limit)

    def test_f1_the_three_placements_through_the_gateway(self):
        """The same, through the gateway, every 52 chars: the fleet copy's answer and the mounted legacy vCenter's."""
        for limit in range(600, 2801, 52):
            env = {"BRCM_INFRA_CHARS": str(limit)}
            before = self.without(self.ASK, **env)
            with mock.patch.dict(os.environ, env):
                self.lab()
                out = self.gw.ask("ops_query", self.ASK)
            self.assertEqual(section(out["reply"])[1], before["reply"], limit)
            self.assertLessEqual(infra.wire_len(out), max(limit, infra.wire_len(before)), limit)
            with mock.patch.dict(os.environ, {"BRCM_PRIMARY_PLATFORM": "legacy", "VC_HOST": self.NAME, **env}):
                on = Gateway([], version="7.0.3.01800").ask("vcenter_query", "ks-vcs7 인프라 현황 보여줘")
                with mock.patch.dict(os.environ, {"BRCM_INFRA_TOPOLOGY": "off"}):
                    off = Gateway([], version="7.0.3.01800").ask("vcenter_query", "ks-vcs7 인프라 현황 보여줘")
            self.assertEqual(section(on["reply"])[1], off["reply"], limit)
            self.assertLessEqual(infra.wire_len(on), max(limit, infra.wire_len(off)), limit)

    def test_f2_the_chip_answer_is_always_within_the_cap(self):
        """Twenty clusters and five lone hosts: hosts fold, then clusters, then the counts in one line with the table as
        a chip -- within every cap from 600 to 2800 (review F2: 2,229 chars at any cap)."""
        clusters = {f"cluster-{c:02d}.site.example": [f"esx{c:02d}{n:02d}.site.example.lab" for n in range(6)]
                    for c in range(20)}
        svc = shaped_vcenter(["dc-1"], clusters, [f"lone{n}.site.example.lab" for n in range(5)])
        self.lab(svc)
        # Read once through the copy, then sweep the ladder.
        got = self.capture(self.ASK)
        one = got["args"][0]
        seen = set()
        with mock.patch.object(infra, "read_topology", mock.AsyncMock(return_value=got["topo"])):
            for limit in range(600, 2801, 4):
                out = asyncio.run(infra.run_topology(one, limit, got["estate"]))
                self.assertLessEqual(infra.wire_len(out), limit, limit)
                self.assertTrue(out["reply"].startswith(f"**{self.NAME} 인프라 토폴로지** —"), limit)
                seen.add(out["used"]["topology"])
                if out["used"]["topology"] == "counts only":
                    self.assertIn("데이터센터 1, 클러스터 20, 호스트 125 — 그림이 답 상한에 들어가지 않아 수만 적음.", out["reply"])
                    self.assertNotIn("```", out["reply"])
                else:
                    self.assertIn("The answer is the topology alone", out["note"])       # review F5
                    self.assertNotIn("above the tables", out["note"])
        # Every fold was the answer somewhere: clusters, the counts. (This product's table had no host names to fold.)
        self.assertTrue(any(u.startswith("folded to") and u.endswith("clusters") for u in seen), seen)
        self.assertIn("folded to 0 clusters", seen)                  # mutant N5: the last cluster fold is an answer
        self.assertIn("counts only", seen)
        # Under the counts line with its chip, the line alone (mutant N7): never over the cap while the line fits.
        with mock.patch.object(infra, "read_topology", mock.AsyncMock(return_value=got["topo"])):
            counted = asyncio.run(infra.run_topology(one, 600, got["estate"]))
            alone = infra.wire_len(dict(counted, next=[]))
            self.assertGreater(infra.wire_len(counted), alone)
            for limit in range(alone, infra.wire_len(counted)):
                out = asyncio.run(infra.run_topology(one, limit, got["estate"]))
                self.assertEqual((out["used"]["topology"], out["next"]), ("counts only", []), limit)
                self.assertLessEqual(infra.wire_len(out), limit)
        # With the host names in the table, the host folds are answers too, down to none a cluster (mutant 1).
        self.lab(shaped_vcenter(["dc-1"], {f"cl-{c}": [f"e{c}{n}" for n in range(9)] for c in "abcd"}))
        got = self.capture(self.ASK)
        steps = set()
        with mock.patch.object(infra, "read_topology", mock.AsyncMock(return_value=got["topo"])):
            for limit in range(600, 2801, 4):
                out = asyncio.run(infra.run_topology(got["args"][0], limit, got["estate"]))
                self.assertLessEqual(infra.wire_len(out), limit, limit)
                steps.add(out["used"]["topology"])
        for step in ("drawn", "folded to 5 hosts a cluster", "folded to 1 hosts a cluster", "folded to 0 hosts a cluster",
                     "counts only"):
            self.assertIn(step, steps)
        # The counts line's chip is the table the topology is read from, and it reaches the copy.
        with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "600"}):
            self.lab(svc)
            out = self.gw.ask("vcenter_query", self.CHIP)
        self.assertEqual(out["used"]["topology"], "counts only")
        self.assertEqual(out["next"], [f"{self.NAME} 클러스터별 호스트 목록 보여줘"])   # reaches the copy: test_legacy_targets
        # The mounted legacy vCenter answers that chip itself: the table.
        with mock.patch.dict(os.environ, {"BRCM_PRIMARY_PLATFORM": "legacy", "VC_HOST": self.NAME}):
            table = Gateway([], version="7.0.3.01800").ask("vcenter_query", out["next"][0])
        self.assertIn("| cluster | hosts |", json.dumps(table, ensure_ascii=False))

    def test_f2_clusters_fold_in_the_infrastructure_answer_before_the_chip(self):
        clusters = {f"cl-{c:02d}": [f"esx{c:02d}{n}.lab" for n in range(3)] for c in range(12)}
        self.lab(shaped_vcenter(["dc-1"], clusters))
        got = self.capture(self.ASK)
        used = {infra.build(*got["args"], limit, got["estate"], None, got["topo"])["used"]["topology"]
                for limit in range(1500, 2801, 20)}
        self.assertTrue(any(u.endswith("clusters") for u in used), used)
        out = infra.build(*got["args"], 2800, got["estate"], None, got["topo"])
        nodes, edges = mermaid_nodes(out["reply"])
        folds = [v for v in nodes.values() if v.startswith("클러스터 ×")]
        if folds:
            n = int(folds[0].split("×")[1].split(" ")[0])
            self.assertEqual(n + sum(v.startswith("클러스터: ") for v in nodes.values()), 12)
            self.assertIn("호스트 ", folds[0])

    def test_f3_a_cut_cluster_list_draws_no_cluster_twice_and_counts_its_headline(self):
        """The cluster list shows 15 of 18 (the product's limit here): those three are not drawn twice, the title says
        18, and a parent that may be a cluster or a lone host is drawn as not known."""
        clusters = {f"cl-{c:02d}": [f"esx{c:02d}.lab"] for c in range(18)}
        svc = shaped_vcenter(["dc-1"], clusters)
        # A lone host whose own ComputeResource is not named after it ("lone0" for esx-x.lab).
        inner = svc.vim.collect_map

        async def collect_map(kind, properties):
            got = await inner(kind, properties)
            if kind == "HostSystem":
                got["host-99"] = {"name": "esx-x.lab", "_cluster": "lone0", **({"vm": []} if "vm" in properties else {})}
            return got
        svc.vim.collect_map = collect_map
        self.lab(svc)
        reply = self.gw.ask("vcenter_query", self.CHIP)["reply"]
        nodes, edges = mermaid_nodes(reply)
        names = [v for v in nodes.values()]
        for c in range(18):
            self.assertLessEqual(sum(v in (f"클러스터: cl-{c:02d}", f"cl-{c:02d}") for v in names), 1, c)
        self.assertNotIn("클러스터: lone0", names)
        self.assertIn("lone0", names)
        self.assertEqual(children(nodes, edges, "lone0"), ["호스트: esx-x.lab"])
        self.assertIn("클러스터 여부 확인 못 함", names)
        self.assertIn("클러스터 18,", reply)
        self.assertIn("목록에 없는 부모 4개는 클러스터인지 단독 호스트인지 몰라", reply)
        self.assertNotIn("클러스터 ×", "\n".join(names))         # the three cut off are the unknown box's, not counted again

    def test_f4_off_is_main_for_the_topology_sentences_too(self):
        for env in ({"BRCM_INFRA_TOPOLOGY": "off"}, {"VC_TOPOLOGY_CHART": "off"}):
            with mock.patch.dict(os.environ, env):
                self.lab()
                estate = infra.infras(infra._no_call)
                for q in (self.CHIP, "ks-vcs7 인프라 구성도 보여줘", "ks-vcs7 인프라 토폴로지 그려줘"):
                    self.assertEqual(infra.resolve(q, "", estate), ("", []), (env, q))
                    self.assertNotEqual(route("vcenter_query", q), infra.ROUTE, (env, q))
                self.assertEqual(infra.resolve("인프라 토폴로지 보여줘", "ks-vcs7", estate), ("", []), env)
                out = self.gw.ask("vcenter_query", self.CHIP)
                self.assertNotEqual((out.get("used") or {}).get("view"), "topology", env)
                self.assertNotIn("그림이 꺼져 있음", json.dumps(out, ensure_ascii=False))

    def test_f6_f8_the_failure_and_the_empty_datacenter_list_read_as_korean(self):
        topo = infra.infratopo.assemble("vc", ["dc"], ([("cl", 1)], 1), None)
        self.assertEqual(topo.error, "vCenter 가 클러스터별 호스트 표를 돌려주지 않음")
        self.assertEqual(infra.infratopo.assemble("vc", ["dc"], None, None).error, "vCenter 가 클러스터 목록을 돌려주지 않음")
        topo = infra.infratopo.assemble("vc", [], ([("cl", 1)], 1), ([infra.infratopo.Group("cl", ["h"], 1)], 1))
        self.assertEqual(infra.infratopo.notes(topo, None, False)[0],
                         "vCenter 의 데이터센터 목록이 비어 있어 클러스터·호스트를 '데이터센터 확인 못 함' 아래에 그림.")

    def test_mutant_12_only_the_datacenter_list_is_read_as_datacenters(self):
        table = {"_format": "markdown", "table": "| name |\n|---|\n| rainbow-dc |"}
        read = infra.infratopo.read_datacenters
        self.assertEqual(read({"ok": True, "used": {"op_id": "get_api_vcenter_datacenter"}, "data": table}), ["rainbow-dc"])
        for used in ({"op_id": "get_api_vcenter_folder"}, {"source": "vsphere-sdk"}, {}):
            self.assertIsNone(read({"ok": True, "used": used, "data": table}), used)

    # ---- 159 run 44002812738: the real vCenters print Korean column labels (VC_TABLE_LABELS=ko)
    REAL_CLUSTERS = {   # "ks-vcs7 클러스터 목록 보여줘" on 159, as the copy answers it (without the router's [대상] prefix)
        "used": {"source": "vsphere-sdk"}, "status": 200, "ok": True,
        "headline": "클러스터 1개 — 호스트 2대, VM 1대. 상태 주의: dev-cl02.",
        "data": {"_format": "markdown", "columns": ["이름", "호스트 수", "VM 수", "CPU(GHz)", "메모리(GB)", "DRS", "HA", "상태"],
                 "table": "| 이름 | 호스트 수 | VM 수 | CPU(GHz) | 메모리(GB) | DRS | HA | 상태 |\n|---|---|---|---|---|---|---|---|\n"
                          "| dev-cl02 | 2 | 1 | 9.6 | 16 | off | on | red |",
                 "_note": "all 1 rows; paste `table` as-is."},
        "next": ["호스트 목록 보여줘", "VM 목록 보여줘"]}

    def test_159_the_real_cluster_list_is_read(self):
        self.assertEqual(infra.infratopo.read_clusters(self.REAL_CLUSTERS), ([("dev-cl02", 2)], 1))
        # And the same under the router's prefix (the headline's count is still found).
        prefixed = dict(self.REAL_CLUSTERS, headline="[대상(target): legacy/ks-vcs7] " + self.REAL_CLUSTERS["headline"])
        self.assertEqual(infra.infratopo.read_clusters(prefixed), ([("dev-cl02", 2)], 1))

    def test_159_korean_labels_draw_the_topology(self):
        """The real product with VC_TABLE_LABELS=ko, as on 159: all three answers are read, and the picture is drawn."""
        svc = shaped_vcenter(["dc-1"], {"dev-cl02": ["esx21.lab", "esx22.lab"]}, ["esx29.lab"])
        svc.config.table_labels = True
        self.lab(svc)
        out = self.gw.ask("ops_query", self.ASK)
        self.assertEqual(out["used"]["topology"], "drawn", out["reply"][:300])
        nodes, edges = mermaid_nodes(out["reply"])
        self.assertEqual(children(nodes, edges, "데이터센터: dc-1"), ["클러스터: dev-cl02", "호스트: esx29.lab · 단독"])
        self.assertEqual(children(nodes, edges, "클러스터: dev-cl02"), ["호스트: esx21.lab", "호스트: esx22.lab"])
        self.assertIn("| 레거시 | ks-vcs7 |", out["reply"])                     # the tables, as they were

    def test_159_the_label_map_is_the_products(self):
        from vcenter_mcp.tabledeco import LABELS
        for ko, en in infra.infratopo._EN.items():
            if ko != "host_names":
                self.assertEqual(LABELS[en.replace(" ", "_")][0], ko, ko)

    def test_159_a_failure_says_what_it_got(self):
        """The line names the error code, or the keys, or the columns it got instead -- never a value (run 44002812738
        said only "not returned", and the next run had nothing to go on)."""
        why = infra.infratopo.why_not
        self.assertEqual(why({"error": "no_match", "detail": "x"}, ("name", "hosts")), "error=no_match")
        self.assertEqual(why({"ok": True, "data": [], "headline": "해당하는 항목이 0개입니다."}, ("name",)),
                         "표 없음(키: data,headline,ok)")
        self.assertEqual(why({"ok": True, "data": {"table": "| 클러스터 이름 | 수 |\n|---|---|\n| a | 1 |"}}, ("name", "hosts")),
                         "열 name·hosts 없음(받은 열: 클러스터 이름·수)")
        self.assertEqual(why(None, ("name",)), "JSON 답 없음(도구 오류)")
        topo = asyncio.run(infra.infratopo.read(self.fake({"클러스터 목록 보여줘": {"error": "no_match"}}), "vc", 5, 10))
        self.assertEqual(topo.error, "vCenter 가 클러스터 목록을 돌려주지 않음(error=no_match)")
        topo = asyncio.run(infra.infratopo.read(self.fake({"데이터센터 목록 보여줘": {"ok": True, "data": []}}), "vc", 5, 10))
        self.assertEqual(topo.dc_why, "표 없음(키: data,ok)")
        self.assertIn("데이터센터 목록을 읽지 못해(표 없음(키: data,ok)) 클러스터·호스트를", "\n".join(infra.infratopo.notes(topo, None, False)))

    @staticmethod
    def fake(override):
        good = {"데이터센터 목록 보여줘": {"ok": True, "used": {"op_id": "get_api_vcenter_datacenter"},
                                     "data": {"table": "| 이름 |\n|---|\n| dc-1 |"}},
                "클러스터 목록 보여줘": TestLegacyTopology.REAL_CLUSTERS,
                "클러스터별 호스트 목록 보여줘": {"ok": True, "headline": "클러스터 1개, 호스트 2대.",
                                       "data": {"table": "| 클러스터 | 호스트 수 | host names |\n|---|---|---|\n"
                                                         "| dev-cl02 | 2 | esx21, esx22 |"}}}

        async def call(tool, arguments):
            return dict(good, **override)[arguments["request"]]
        return call

    def test_159_the_real_shapes_through_read(self):
        topo = asyncio.run(infra.infratopo.read(self.fake({}), "ks-vcs7", 5, 10))
        self.assertEqual((topo.error, topo.datacenters, [(g.name, g.hosts) for g in topo.clusters]),
                         ("", ["dc-1"], [("dev-cl02", ["esx21", "esx22"])]))

    def test_the_topology_calls_are_counted_as_side_calls_of_the_copy(self):
        """Each question the overview asks the copy replaces what it continues on "나머지 보여줘" (fleet.note_side_call):
        the three more are counted as the tables' are, so the router replays the user's own question."""
        self.lab()
        self.gw.ask("ops_query", self.ASK)
        self.assertEqual(self.vcs7.side_calls, len(LEGACY_ASKS))



# ------------------------------------------------------------------ a VCF infrastructure under Operations' fleet picture
OPS_TOPO = TI._load("ops_test_topology", os.path.join(TI.OPS_TESTS, "test_topology.py"))
VCS9 = "ks-vcs9-mgmt.rainbow.lab"
VSAN = "vSAN Cluster(ks-mgmt-cl01)"
NSX_NODE = "ks-nsx9-mgr-01.rainbow.lab"
FLEET_Q = "VCF 인프라 현황 보여줘"
PICK_Q = f"{SDDC} 인프라 현황 보여줘"
# (alert, level, the object's id in the Operations double): two on the vSAN object, one on the vCenter, one on the
# NSX management node -- the 159 shape of 11-11 (servers/vcf-ops-mcp/tests/test_health_chips_1111.py).
FLEET_ALERTS = [
    ("Ping test with small packet size between all VMKernel adapters with vMotion traffic enabled has issues.", "CRITICAL", "vs1"),
    ("Ping test with large packet size between all VMKernel adapters with vMotion traffic enabled has issues.", "CRITICAL", "vs1"),
    ("Notification event-VCF Roles definition updated", "WARNING", "vc1"),
    ("Notification event-NSX node", "WARNING", "mn1")]


class FleetOps(OPS_TOPO.TopoClient):
    """Operations' own test double of the 159 fleet (test_topology.TopoClient), with ACTIVE alerts to list."""

    def __init__(self, alerts=FLEET_ALERTS, fail_alerts=False):
        super().__init__()
        self.alerts, self.fail_alerts = list(alerts), fail_alerts

    async def send(self, prepared):
        if prepared.method == "POST" and str(prepared.url).split("?")[0].endswith("/alerts/query"):
            if self.fail_alerts:
                return 503, {"message": "service unavailable"}, {}
            return 200, {"alerts": [
                {"alertId": f"a{n}", "resourceId": rid, "alertDefinitionName": name, "alertLevel": level,
                 "status": status[0] if status else "ACTIVE", "alertImpact": "HEALTH", "startTimeUTC": TI.OPS_T._ms(15, 9)}
                for n, (name, level, rid, *status) in enumerate(self.alerts)]}, {}
        return await super().send(prepared)


def fleet_ops(cap=2800, **kw):
    """product_mcp's real ToolService over that double."""
    from product_mcp.config import Config
    from product_mcp.spec_index import ApiIndex
    from product_mcp.tools import ToolService
    index = ApiIndex()
    with open(OPS_TOPO.SPEC_PATH, encoding="utf-8") as fh:
        index.add_spec(json.load(fh), "vcf-ops")
    return ToolService(Config(api_host="product", api_user="u", api_password="p", max_response_chars=cap),
                       index, FleetOps(**kw))


class FleetGateway:
    """The mounted vCenter (vcenter_mcp's real code on the demo shapes) and Operations (product_mcp's real code on its
    159-shaped fleet double) behind the hand-over middleware. `ops`: "ok", "down", "hang" or None (not mounted)."""

    def __init__(self, targets=(), version="9.1.1.0", ops="ok", ops_cap=2800, vc_down=False, hang_on="", **ops_kw):
        from fastmcp import FastMCP
        forget_tool_caches()  # fastmcp's tool caches kept every gateway built (#1118, _caches.py)
        from product_mcp import paging
        self.parent = FastMCP("brcm")
        self.vc = vc_server("primary", version=version, down=vc_down)
        self.parent.mount(self.vc)
        tools = {"vcenter_query"}
        self.ops_calls = []
        self.ops_svc = fleet_ops(ops_cap, **ops_kw) if ops else None
        paging.clear()
        if ops:
            server, calls, svc = FastMCP("ops"), self.ops_calls, self.ops_svc

            @server.tool(name="ops_query")
            async def ops_query(request: str, name: str = ""):
                calls.append(request)
                if ops == "hang" or (hang_on and request == hang_on):
                    await asyncio.sleep(30)
                if ops == "down":
                    raise RuntimeError("Operations unreachable")
                return await svc.query(request=request, name=name or "", select="", limit=15, sort="", top=0)
            self.parent.mount(server)
            tools.add("ops_query")
        self.middleware = make_middleware(tools)
        self.parent.add_middleware(self.middleware)
        infra.configure(list(targets))

    def ask(self, tool, request, **more):
        from fastmcp import Client

        async def _call():
            async with Client(self.parent) as client:
                result = await client.call_tool(tool, dict(more, request=request), raise_on_error=False)
                return json.loads("".join(getattr(c, "text", "") for c in result.content))
        return asyncio.run(_call())


class FleetCase(unittest.TestCase):
    """The lab of the admin's chat (11-17): VCF 9 (ks-sddc9-mgr, vCenter ks-vcs9-mgmt) beside two legacy vCenters,
    Operations' double in the 159 shape (test_topology.TestFleetRoles20261104: vSAN RED, NSX node YELLOW)."""
    CAP = "2800"

    def setUp(self):
        self.env = mock.patch.dict(os.environ, dict(LAB_ENV, BRCM_INFRA_CHARS=self.CAP))
        self.env.start()
        self.shape = OPS_TOPO.TestFleetRoles20261104()
        self.shape.setUp()

    def tearDown(self):
        self.shape.tearDown()
        infra.configure([])
        self.env.stop()

    def lab(self, legacy=True, **kw):
        self.vcs7 = legacy_target("ks-vcs7.rainbow.lab", version="7.0.3.02400")
        self.vcs8 = legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00000")
        others = [self.vcs7, self.vcs8] if legacy else []
        self.gw = FleetGateway(others + [primary_target(VCS9, name="ks-mgmt", instance=SDDC)], **kw)
        return self.gw


def ops_direct(q, cap=2800, **kw):
    """Operations' own answer to `q`: the product asked alone, as main sent it out."""
    from product_mcp import paging
    paging.clear()
    return asyncio.run(fleet_ops(cap, **kw).query(request=q, name="", select="", limit=15, sort="", top=0))


def ops_lined(q, cap=2800, **kw):
    """Operations' own answer as the gateway lets it out: its status paragraph one object a line, nothing else touched."""
    from brcm_mcp import infraline
    direct = ops_direct(q, cap, **kw)
    return infrafleet.status_lines_in(direct, infraline.cap("ops")) or direct


def ops_picture(reply):
    """The fenced block and the reading line under it, as Operations wrote them."""
    start = reply.index("```mermaid")
    end = reply.index("\n```\n", start) + len("\n```\n")
    return reply[start:reply.index("\n", end)]


def ops_status(reply):
    """Operations' status paragraph as the answer says it: one object a line (infrafleet.readable_status)."""
    return infrafleet.readable_status(next(p for p in reply.split("\n\n") if p.startswith("상태 주의(not GREEN)")))


FLEET_HEAD = f"**{SDDC} 인프라 토폴로지** — VCF 9.x, VCF 플릿 구성도(Operations 가 그린 그림 그대로). 항목별 현황은 그림 아래."
ALERT_SRC = "Operations 진행 중 알림"
OTHERS_NONE = "그 밖의 대상은 진행 중 알림 없음 — Operations(ks-ops.rainbow.lab) 가 수집하는 대상 기준."
# In this order: the fleet answer last, so Operations is left with no list to continue (infrafleet.read).
FLEET_ASKS = [infra.infrafleet.ALERTS_REQUEST, infra.infrafleet.REQUEST]
class TestVcfInfrastructureUnderTheFleetPicture(FleetCase):
    """The admin, 11-17 14:10: the answer for the VCF infrastructure picked from the list has Operations' fleet
    picture on top, the five tables as they were, and ends with what "VCF 인프라 현황" ends with -- the status line
    and the follow-ups about it. 14:14: "VCF 인프라 현황" itself is that answer. 14:16: ⑤ also says what Operations
    holds against the picture's objects."""

    def before(self, q=PICK_Q, **kw):
        with mock.patch.dict(os.environ, FLEET_OFF):
            return self.lab(**kw).ask("ops_query", q)

    def test_the_picture_is_on_top_the_tables_are_as_they_were_and_the_status_line_is_last(self):
        ops = ops_direct(FLEET_Q)
        before = self.before()
        self.assertNotIn("topology", before["used"])
        out = self.lab().ask("ops_query", PICK_Q)
        reply = out["reply"]
        self.assertEqual(reply.split("\n")[0], FLEET_HEAD)
        # Operations' block to the byte, then the answer there was to the byte.
        self.assertTrue(reply.startswith(f"{FLEET_HEAD}\n{ops_picture(ops['reply'])}\n\n{before['reply']}\n\n"), reply)
        self.assertTrue(reply.endswith("\n\n" + ops_status(ops["reply"])), reply[-400:])
        # What was not asked for is not carried over: the scope bullets, the version table.
        self.assertNotIn("구성 범위(scope)", reply)
        self.assertNotIn("도메인(Domain)", reply)
        self.assertEqual(out["used"]["topology"], "fleet")
        self.assertNotIn("fleet", out["used"])
        self.assertIn("```mermaid", out["note"])
        self.assertLessEqual(infra.wire_len(out), 2800)
        # Two questions to Operations, the tables' two to the vCenter and no topology question beside the picture.
        self.assertEqual(self.gw.ops_calls, FLEET_ASKS)
        self.assertEqual(sorted(self.gw.vc.calls), TABLE_ASKS)
        self.assertEqual([len(t.servers["vcenter"].calls) for t in (self.vcs7, self.vcs8)], [0, 0])

    def test_the_chips_are_operations_follow_ups_in_its_order(self):
        ops = ops_direct(FLEET_Q)
        out = self.lab().ask("ops_query", PICK_Q)
        self.assertGreaterEqual(len(out["next"]), infra.infrafleet.CHIPS_KEPT)
        self.assertEqual(out["next"], ops["next"][:len(out["next"])])
        self.assertEqual(out["next"][0], f"'{VSAN}' 이 왜 RED 상태야?")
        # With room every one of them, then the way back to the list -- and not "VCF 인프라 현황", which is this answer.
        with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "3600"}):
            roomy = self.lab().ask("ops_query", PICK_Q)
        self.assertEqual(roomy["next"], ops["next"] + [infra.ALL_CHIP])

    def test_every_chip_leads_where_it_says(self):
        with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "3600"}):
            gw = self.lab()
            chips = gw.ask("ops_query", PICK_Q)["next"]
            mounted = {"vcenter_query", "ops_query", "logs_query"}
            seen = set()
            for chip in chips:
                for tool in ("ops_query", "vcenter_query"):
                    if chip.endswith("알림 원인 로그 분석"):
                        # Logs are not mounted in this lab: where the hand-over sends it is what is checked.
                        self.assertEqual(pre_route(tool, chip, {}, None, mounted)[0][0], "logs_incident", chip)
                        seen.add("logs")
                        continue
                    got = gw.ask(tool, chip)
                    text = got.get("reply") or ""
                    if chip == infra.ALL_CHIP:
                        self.assertTrue(text.startswith("등록된 인프라 3개"), text[:80])
                        seen.add("list")
                    elif "esx09" in chip:
                        # A host's colour is the three-product cause analysis, as it is from Operations' own answer.
                        self.assertTrue(text.startswith("esx09.rainbow.lab 원인 분석"), text[:80])
                        seen.add("host")
                    else:
                        name = chip.split(" 이 왜 ")[0].strip("'")
                        self.assertTrue(text.startswith(f"'{name}' 상태 색의 근거(basis)"), (chip, tool, text[:80]))
                        seen.add("colour")
            self.assertEqual(seen, {"logs", "list", "host", "colour"})

    def test_vcf_infra_overview_is_that_answer_from_either_tool(self):
        picked = self.lab().ask("ops_query", PICK_Q)
        for tool, q in (("ops_query", FLEET_Q), ("vcenter_query", FLEET_Q), ("ops_query", "VCF 인프라 현황요약해줘"),
                        ("vcenter_query", "VCF 인프라 현황 요약해줘"), ("ops_query", "VCF 환경 현황")):
            out = self.lab().ask(tool, q)
            self.assertEqual((out["reply"], out["next"], out["used"]), (picked["reply"], picked["next"], picked["used"]), q)
            self.assertEqual(self.gw.ops_calls, FLEET_ASKS, q)                 # not asked a third time

    def test_with_one_infrastructure_registered_it_is_still_that_answer(self):
        picked = self.lab().ask("ops_query", PICK_Q)
        out = self.lab(legacy=False).ask("ops_query", FLEET_Q)
        self.assertEqual(out["reply"], picked["reply"])
        self.assertEqual(out["used"]["topology"], "fleet")
        # No list to go back to, and the VMware sentence stays Operations' own with one infrastructure.
        self.assertNotIn(infra.ALL_CHIP, out["next"])
        self.assertEqual(infra.ask(VMWARE), ("", []))

    def test_which_sentences_are_the_fleet_answer_now(self):
        self.lab()
        ops = self.gw.ops_svc
        taken = ("VCF 인프라 현황 보여줘", "VCF 인프라 현황요약해줘", "VCF 인프라 현황 요약해줘", "VCF 인프라 현황", "VCF 환경 현황 알려줘",
                 "VCF 인프라 개요", "VCF 인프라 요약", "현재 VCF 인프라 현황 보여줘", "VCF 전체 인프라 현황", "vcf infra overview",
                 "Cloud Foundation 인프라 현황 보여줘", "VCF 인프라 현황 자세히 보여줘")
        for q in taken:
            self.assertEqual(infra.ask(q), (infra.FLEET, []), q)
            # Only sentences Operations answers with its fleet overview: any other never was that picture.
            self.assertTrue(ops._asks_vcf_overview(q), q)
            for tool in ("ops_query", "vcenter_query"):
                self.assertEqual(route(tool, q), infra.ROUTE, q)
        # Neighbours keep the answer they had.
        for q in ("VMware 인프라 상태 요약", "VMware 환경 상태 어때요", "VCF 플릿 구성도 그려줘", "VCF 인프라 구성도 보여줘",
                  "VCF 인프라 토폴로지", "VCF 인프라 상태 요약", "VCF 인프라 상태 보여줘", "VCF 인프라 인벤토리 보여줘",
                  "VCF 인프라 한눈에 보여줘", "VCF 버전 알려줘", "VCF 인프라 알림 현황", "VCF 인프라 호스트 현황",
                  "VCF 플릿 현황", "VCF 현황", "인프라 현황 보여줘", "VCF 인프라 주요 이슈 정리해줘"):
            self.assertEqual(infra.ask(q), ("", []), q)
        self.assertEqual(infra.ask(VMWARE), ("all", []))
        self.assertEqual(infra.ask(ITEMS), ("vcf", []))
        self.assertEqual(infra.ask("VCF 환경만 보여줘"), ("kind", []))
        self.assertEqual(infra.ask("VCF 9 인프라 현황"), ("kind", []))
        self.assertEqual(infra.ask(PICK_Q)[0], "one")
        # A named object beside the sentence is not the estate; a name that repeats its own word is no object.
        self.assertEqual(infra.resolve(FLEET_Q, "esx08")[0], "")
        self.assertEqual(infra.resolve(FLEET_Q, "VCF")[0], infra.FLEET)
        # From the other tools it is not taken (as every sentence of this overview).
        self.assertNotEqual(route("nsx_query", FLEET_Q), infra.ROUTE)

    def test_no_vcf_infrastructure_registered_leaves_it_to_operations(self):
        with mock.patch.dict(os.environ, {"BRCM_PRIMARY_PLATFORM": "legacy", "VC_HOST": "ks-vcs7.rainbow.lab"}):
            gw = FleetGateway([], version="7.0.3.02400")
            self.assertEqual(infra.ask(FLEET_Q), ("", []))
            self.assertEqual(gw.ask("ops_query", FLEET_Q), ops_lined(FLEET_Q))

    def test_the_switches_give_mains_answers(self):
        direct = ops_direct(FLEET_Q)
        for env in (FLEET_OFF, {"BRCM_INFRA_TOPOLOGY": "off"}, {"VC_TOPOLOGY_CHART": "off"}):
            with mock.patch.dict(os.environ, env):
                gw = self.lab()
                self.assertEqual(infra.ask(FLEET_Q), ("", []), env)
                # Operations' answer, whole -- under the vCenter chart mode with its status a line an object: that setting is about mermaid,
                # and these lines draw nothing (#733 review 1); the gateway's own switches give the answer to the byte.
                want = ops_lined(FLEET_Q) if "VC_TOPOLOGY_CHART" in env else direct
                self.assertEqual(gw.ask("ops_query", FLEET_Q), want, env)
                self.assertEqual(gw.ops_calls, [FLEET_Q], env)
                picked = gw.ask("vcenter_query", PICK_Q)
                self.assertTrue(picked["reply"].startswith(f"**{SDDC} 인프라 현황** — VCF 9.x, vCenter 1개, 항목별."), env)
                self.assertNotIn("topology", picked["used"], env)
                self.assertEqual(picked["next"], [infra.ALL_CHIP, infra.VCF_CHIP], env)
                self.assertEqual(gw.ops_calls, [FLEET_Q], env)                          # Operations not asked for it
                self.assertEqual(sorted(gw.vc.calls), TABLE_ASKS, env)
        with mock.patch.dict(os.environ, {"BRCM_INFRA": "off"}):
            self.assertEqual(self.lab().ask("ops_query", FLEET_Q), direct)

    def test_no_vcenter_answering_leaves_vcf_infra_overview_as_operations_gave_it(self):
        """Never worse than main: with the vCenter side dead the sentence is Operations' fleet answer, unchanged."""
        direct = ops_lined(FLEET_Q)
        out = self.lab(vc_down=True).ask("ops_query", FLEET_Q)
        self.assertEqual(out, direct)
        # The infrastructure asked for by name is still its tables (every cell says it was not read), under the picture.
        named = self.lab(vc_down=True).ask("ops_query", PICK_Q)
        self.assertEqual(named["used"]["calls"], "0 read, 3 failed")
        self.assertIn("읽지 못함", named["reply"])
        self.assertIn("```mermaid", named["reply"])

    def test_the_gateways_own_questions_are_not_a_turn_of_the_conversation(self):
        gw = self.lab()
        gw.ask("ops_query", PICK_Q)
        turn = gw.middleware._turns["global"]
        # As after the answer there was: no product to continue on, no Operations level promised, no KB pinned.
        self.assertEqual((turn.last_product, turn.ops_next, turn.last_kb), (None, None, None))

    def test_operations_is_left_with_no_list_of_the_gateways_to_continue(self):
        """Operations keeps the rest of a cut table for "나머지 보여줘". The gateway's alert question gets a cut table
        here (27 objects); the fleet answer asked after it clears that, so the user is never shown page two of a
        table whose page one they did not see."""
        from brcm_mcp.handover import OPS_NO_LIST
        many = [(f"Alert number {i} on an object with a long enough name to fill the row", "WARNING", rid)
                for i, rid in enumerate([f"v{n}" for n in range(1, 13)] + [f"ds{n}" for n in range(12)] + ["h8", "h10", "h11"])]
        gw = self.lab(alerts=many)
        gw.ask("ops_query", infra.infrafleet.ALERTS_REQUEST)
        self.assertFalse(gw.ask("ops_query", "나머지 보여줘")["reply"].startswith(OPS_NO_LIST))    # the user's own list continues
        gw.ask("ops_query", PICK_Q)
        self.assertEqual(gw.ops_calls[-2:], FLEET_ASKS)
        self.assertTrue(gw.ask("ops_query", "나머지 보여줘")["reply"].startswith(OPS_NO_LIST))


class TestOperationsAlertsUnderTableFive(FleetCase):
    """The admin, 11-17 14:16: ⑤ also carries the alerts of the objects in the fleet picture. Operations' ACTIVE
    alerts by object, from the answer the issues summary already reads -- a table of its own under the vCenter rows,
    named by its source, with no severity (that answer has none) and never added to the vCenter alarms."""
    CAP = "3600"

    def block(self, reply):
        at = reply.index(ALERT_SRC)
        return reply[at:reply.index("\n\n상태 주의", at)]

    def test_each_object_with_alerts_is_a_row_with_the_kind_operations_gives_it(self):
        with mock.patch.dict(os.environ, FLEET_OFF):
            before = self.lab().ask("ops_query", PICK_Q)["reply"]
        out = self.lab().ask("ops_query", PICK_Q)
        block = self.block(out["reply"])
        self.assertEqual(block.split("\n")[0], f"{ALERT_SRC} 4건(vCenter 알람과 별개 집계 — 합산하지 않음) — 대상별, 심각도는 이 집계에 없음.")
        # What is said of the other objects is said of what this Operations collects, by its name (R716-3).
        self.assertEqual(block.split("\n")[-1], OTHERS_NONE)
        self.assertEqual(table(block)[1:], [
            [VSAN, "vSAN 클러스터", "2", "Ping test with small packet size between all VMKernel adapt…"],
            [VCS9, "vCenter", "1", "Notification event-VCF Roles definition updated"],
            [NSX_NODE, "NSX 관리 노드", "1", "Notification event-NSX node"]])
        self.assertEqual(out["used"]["ops_alerts"], "ok")
        # The vCenter's own alarm row is the one there was, and its numbers are its own: 1 red, 1 yellow.
        self.assertIn(before, out["reply"])
        self.assertIn("| VCF | ks-vcs9-mgmt | 1 | 1 | Host connection and power state (esx11.rainbow.lab) |", out["reply"])
        self.assertLess(out["reply"].index("**⑤ 트리거된 알람**"), out["reply"].index(ALERT_SRC))

    def test_a_kind_is_only_what_the_fleet_answer_says_of_that_very_object(self):
        fleet = infra.infrafleet.parse(ops_direct(FLEET_Q), [SDDC])
        kind = infra.infrafleet.kind_of
        self.assertEqual(kind(fleet, VSAN), "vSAN 클러스터")                      # the status line
        self.assertEqual(kind(fleet, VCS9), "vCenter")                           # its box in the picture
        self.assertEqual(kind(fleet, SDDC), "SDDC Manager")
        self.assertEqual(kind(fleet, "ks-nsx9-mgr.rainbow.lab"), "NSX")
        # Not from a name that looks like one, nor from part of a name.
        self.assertEqual(kind(fleet, "esx10.rainbow.lab"), "")
        self.assertEqual(kind(fleet, "ks-mgmt"), "")
        self.assertEqual(kind(fleet, "ks-nsx9-mgr"), "")
        out = self.lab(alerts=FLEET_ALERTS + [("Host hardware sensor", "WARNING", "h10")]).ask("ops_query", PICK_Q)
        self.assertIn(["esx10.rainbow.lab", "-", "1", "Host hardware sensor"], table(self.block(out["reply"])))

    def test_no_alert_is_zero_only_because_operations_answered(self):
        out = self.lab(alerts=[]).ask("ops_query", PICK_Q)
        self.assertEqual(self.block(out["reply"]), f"{ALERT_SRC}(vCenter 알람과 별개 집계 — 합산하지 않음): 0건.")
        self.assertEqual(out["used"]["ops_alerts"], "0")

    def test_a_failed_or_slow_alert_read_says_not_confirmed_and_never_zero(self):
        out = self.lab(fail_alerts=True).ask("ops_query", PICK_Q)
        block = self.block(out["reply"])
        self.assertTrue(block.startswith(f"{ALERT_SRC}(vCenter 알람과 별개 집계 — 합산하지 않음): 확인 못 함 — "), block)
        self.assertNotIn("0건", block)
        self.assertNotIn("알림 없음", block)
        self.assertEqual(out["used"]["ops_alerts"], "unread")
        # The picture and the status line are the fleet answer's and stay.
        self.assertEqual(out["used"]["topology"], "fleet")
        with mock.patch.object(infra, "CALL_TIMEOUT", 3.0):
            slow = self.lab(hang_on=infra.infrafleet.ALERTS_REQUEST).ask("ops_query", PICK_Q)
        self.assertEqual(self.block(slow["reply"]), f"{ALERT_SRC}(vCenter 알람과 별개 집계 — 합산하지 않음): 확인 못 함 — 시간 초과.")
        self.assertEqual(slow["used"]["topology"], "fleet")

    def test_a_table_operations_cut_short_says_the_rest_was_not_confirmed(self):
        many = [(f"Alert number {i} on an object with a long enough name to fill the row", "WARNING", rid)
                for i, rid in enumerate([f"v{n}" for n in range(1, 13)] + [f"ds{n}" for n in range(12)] + ["h8", "h10", "h11"])]
        direct = ops_direct(infra.infrafleet.ALERTS_REQUEST, alerts=many)
        self.assertRegex(direct["reply"].split("\n")[0], r"27개 중 \d+개 표시")          # Operations cut it at its cap
        out = self.lab(alerts=many).ask("ops_query", PICK_Q)
        block = self.block(out["reply"])
        self.assertRegex(block, r"받지 못한 대상은 확인 못 함\(Operations 가 대상 27개 중 \d+개만 돌려줌\)")
        self.assertNotIn("알림 없음", block)
        self.assertEqual(out["used"]["ops_alerts"], "cut")

    def test_the_rows_fold_before_the_picture_and_the_tables_never_do(self):
        """Per cap: the alert table, then fewer rows, then one line naming each object, then the count alone -- all
        while the picture is in; the five tables are the BRCM_INFRA_FLEET=off answer's at every cap."""
        got = {}
        real = infra.build

        def spy(one, read, skipped=None, ask_read=None, limit=None, estate=None, frame=None, topo=None, fleet=None):
            got.update(args=(one, read, skipped, ask_read), estate=estate, fleet=fleet)
            return real(one, read, skipped, ask_read, limit, estate, frame, topo, fleet)
        with mock.patch.object(infra, "build", spy):
            self.lab().ask("ops_query", PICK_Q)
        chart = got["fleet"].chart
        seen, order = [], ["ok", "cut", "listed", "counted", "left out", None]
        for limit in range(3600, 600, -4):
            out = infra.build(*got["args"], limit, got["estate"], None, None, got["fleet"])
            # The same shapes with nothing of Operations': main's ladder (main's own answer has one chip more, "VCF
            # 인프라 현황", which is this answer now -- TestVcfFleetCaps holds the three caps to main's bytes).
            off = infra.build(*got["args"], limit, got["estate"])
            if infra.wire_len(off) <= limit:
                self.assertLessEqual(infra.wire_len(out), limit, limit)
                self.assertIn(off["reply"], out["reply"], limit)
            used = out["used"]
            if used.get("topology") == "fleet":
                self.assertIn(chart, out["reply"], limit)
                self.assertTrue(out["reply"].endswith(infrafleet.readable_status(got["fleet"].status)), limit)
                self.assertTrue(out["reply"].startswith(FLEET_HEAD), limit)
            else:
                self.assertNotIn("```mermaid", out["reply"], limit)
                # Without the picture nothing of the alerts is given up for it.
            state = (used.get("topology"), used.get("ops_alerts"))
            if not seen or seen[-1][1] != state:
                seen.append((limit, state))
        states = [s for _, s in seen]
        # The picture stays while the alerts fold through every step, in that order.
        with_picture = [alerts for topo, alerts in states if topo == "fleet"]
        self.assertEqual(with_picture, [s for s in order if s in with_picture])
        self.assertEqual(with_picture[:3], ["ok", "listed", "counted"])
        # Then the line with the chip that draws it, and at the end main's answer.
        self.assertIn("fleet chip", [t for t, _ in states])
        self.assertIn(states[-1][0], ("dropped", None))


class TestVcfFleetFallbacks(FleetCase):
    """No picture from Operations: the vCenter's own topology on top (so there still is one), no status line and no
    Operations chip -- nothing is said to be fine because it was not read."""

    def check(self, out, why, state, drawn="drawn"):
        gw = self.gw
        with mock.patch.dict(os.environ, FLEET_OFF):
            before = self.lab().ask("ops_query", PICK_Q)
        self.gw = gw
        reply = out["reply"]
        self.assertEqual(reply.split("\n")[0], f"**{SDDC} 인프라 토폴로지** — VCF 9.x, vCenter → 데이터센터 → 클러스터 → 호스트"
                                                f"(VM 은 그리지 않음) — 플릿 구성도 대신 vCenter 의 토폴로지: {why}. 항목별 현황은 그림 아래.")
        self.assertEqual((out["used"]["topology"], out["used"]["fleet"]), (drawn, state))
        nodes, edges = mermaid_nodes(reply)
        self.assertEqual(children(nodes, edges, "vCenter: ks-vcs9-mgmt"), ["데이터센터: rainbow-dc"])
        self.assertTrue(reply.endswith(before["reply"]), reply[-300:])
        for word in ("상태 주의", ALERT_SRC, "GREEN", "알림 없음", "문제 없"):
            self.assertNotIn(word, reply, word)
        self.assertEqual(out["next"], [infra.ALL_CHIP])
        self.assertLessEqual(infra.wire_len(out), 2800)

    def test_operations_not_mounted(self):
        out = self.lab(ops=None).ask("vcenter_query", PICK_Q)
        self.check(out, "Operations 가 연결돼 있지 않음", "not mounted")
        self.assertEqual(sorted(self.gw.vc.calls), LEGACY_ASKS)

    def test_operations_down_or_slow(self):
        self.check(self.lab(ops="down").ask("ops_query", PICK_Q), "Operations 조회 실패", "failed")
        with mock.patch.object(infra, "CALL_TIMEOUT", 3.0):
            out = self.lab(ops="hang").ask("vcenter_query", PICK_Q)
        self.check(out, "Operations 가 제때 답하지 않음", "timeout")

    def test_operations_fleet_is_not_this_infrastructure(self):
        """Another fleet's picture is never put over this infrastructure's tables: the SDDC Manager or a vCenter, as
        configured, must stand in Operations' answer."""
        with mock.patch.dict(os.environ, {"VC_HOST": "vc01.other.lab"}):
            self.gw = FleetGateway([primary_target("vc01.other.lab", name="m01", instance="sddc.other.lab")])
            out = self.gw.ask("ops_query", "sddc.other.lab 인프라 현황 보여줘")
        self.assertEqual(out["used"]["fleet"], "not covered")
        self.assertIn("Operations 의 플릿 구성도에 이 인프라의 SDDC Manager·vCenter 가 보이지 않음", out["reply"].split("\n")[0])
        self.assertNotIn("ks-fleet", out["reply"])
        self.assertNotIn("상태 주의", out["reply"])
        covers = infra.infrafleet.covers
        text = ops_direct(FLEET_Q)["reply"]
        self.assertTrue(covers(text, [SDDC]))
        self.assertTrue(covers(text, ["sddc.other.lab", VCS9]))                 # any one of them
        self.assertTrue(covers(text, ["ks-vcs9-mgmt"]))                          # a short name as configured
        self.assertFalse(covers(text, ["ks-vcs9-mgmt.other.lab"]))               # two full names must be the same
        self.assertFalse(covers(text, ["ks-vcs9"]))                              # not a part of a name
        self.assertFalse(covers(text, ["10.0.0.1", ""]))

    def test_an_operations_answer_with_no_picture(self):
        gw = Gateway([legacy_target(), primary_target(VCS9, name="ks-mgmt", instance=SDDC)], version="9.1.1.0")
        out = gw.ask("ops_query", PICK_Q)
        self.assertEqual((out["used"]["topology"], out["used"]["fleet"]), ("drawn", "no chart"))
        self.assertIn("플릿 구성도 대신 vCenter 의 토폴로지: Operations 답에 플릿 구성도가 없음.", out["reply"].split("\n")[0])

    def test_neither_picture_is_one_line_and_the_tables(self):
        with mock.patch.dict(os.environ, FLEET_OFF):
            before = self.lab().ask("ops_query", PICK_Q)

        async def unread(site, budget=None):
            return infra.infratopo.Topology(site.name, error="시간 초과")
        with mock.patch.object(infra, "read_topology", unread):
            out = self.lab(ops="down").ask("ops_query", PICK_Q)
        self.assertEqual(out["reply"], f"**{SDDC} 인프라 토폴로지** — VCF 9.x, 토폴로지를 읽지 못함: 플릿 구성도는 Operations 조회 실패, "
                                       f"vCenter 토폴로지는 시간 초과. 항목별 현황은 아래.\n\n{before['reply']}")
        self.assertEqual(out["used"]["topology"], "failed")

    def test_an_instance_of_two_vcenters_with_no_picture_is_one_line(self):
        wld = vcf_target("ks-wld01-vc01.rainbow.lab", name="ks-wld01", instance=SDDC)
        gw = FleetGateway([wld, primary_target(VCS9, name="ks-mgmt", instance=SDDC)], ops=None)
        out = gw.ask("vcenter_query", PICK_Q)
        self.assertEqual(out["reply"].split("\n")[0], f"**{SDDC} 인프라 토폴로지** — VCF 9.x, 플릿 구성도를 읽지 못함: "
                                                       "Operations 가 연결돼 있지 않음. 항목별 현황은 아래.")
        self.assertEqual(sorted(gw.vc.calls), TABLE_ASKS)                        # no vCenter stands in for several


class TestVcfFleetCaps(FleetCase):
    def at(self, cap, ops_cap=2800, q=PICK_Q, **kw):
        with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": str(cap)}):
            out = self.lab(ops_cap=ops_cap, **kw).ask("ops_query", q)
            with mock.patch.dict(os.environ, FLEET_OFF):
                off = self.lab(ops_cap=ops_cap, **kw).ask("ops_query", PICK_Q)
        self.assertLessEqual(infra.wire_len(out), cap)
        self.assertIn(off["reply"], out["reply"])                               # the tables are main's at that cap
        return out

    def test_2800_has_the_picture_the_tables_the_alert_table_the_status_line_and_operations_chips(self):
        """The admin's ⑤ at the default cap: the alerts are a table under the vCenter rows (object, count, most
        frequent alert), not a line -- the narrow one, and Operations' three worst chips stay (CHIPS_KEPT)."""
        out = self.at(2800)
        self.assertEqual((out["used"]["topology"], out["used"]["ops_alerts"]), ("fleet", "ok"))
        reply = out["reply"]
        block = reply[reply.index(ALERT_SRC):reply.index("\n\n상태 주의")]
        self.assertEqual(block.split("\n")[0], f"{ALERT_SRC} 4건(ks-ops.rainbow.lab 수집 대상, vCenter 알람과 합산하지 않음):")
        self.assertEqual(table(block), [["대상", "건수", "대표 알림"],
                                        [VSAN, "2", "Ping test with small packet…"],
                                        [VCS9, "1", "Notification event-VCF Role…"],
                                        [NSX_NODE, "1", "Notification event-NSX node"]])
        # The source stands in the first line; the last is about the other objects of that Operations.
        self.assertEqual(block.split("\n")[-1], "그 밖의 대상은 진행 중 알림 없음.")
        self.assertNotIn("표에 없는", reply)
        # Right under ⑤'s vCenter table: nothing but that table between the heading and Operations' rows.
        self.assertEqual(reply[reply.index("**⑤ 트리거된 알람**"):reply.index(ALERT_SRC)].count("\n\n"), 1)
        self.assertEqual(out["next"], ops_direct(FLEET_Q)["next"][:3])

    def test_the_159_shape_at_2800_is_a_table_of_the_worst_three_and_one_line_for_the_rest(self):
        """159, 11-17 (lab716): 32 ACTIVE alerts over 24 objects, and the answer said "… · 그 밖 대상 21개 23건. 표에 없는
        대상은 진행 중 알림 없음" in one line: the cap is the wire size (reply, note, used and chips as indented JSON),
        and that answer stood at it. The narrow table is what fits; what it leaves out is one line, and "no alert" is
        said only of the objects past all 24."""
        ids = (["vs1"] * 4 + ["mn1"] * 3 + ["vc1"] * 2 + ["v1", "v1", "v2", "v2"] + [f"v{n}" for n in range(3, 13)]
               + [f"ds{n}" for n in range(6)] + ["h8", "h10", "h11"])
        alerts = [(f"Alert number {i} on an object with a long enough name to fill the row", "WARNING", rid)
                  for i, rid in enumerate(ids)]
        self.assertEqual((len(alerts), len(set(ids))), (32, 24))
        out = self.at(2800, alerts=alerts)
        self.assertEqual((out["used"]["topology"], out["used"]["ops_alerts"]), ("fleet", "cut"))
        reply = out["reply"]
        block = reply[reply.index(ALERT_SRC):reply.index("\n\n상태 주의")]
        self.assertEqual(block.split("\n")[0], f"{ALERT_SRC} 32건(ks-ops.rainbow.lab 수집 대상, vCenter 알람과 합산하지 않음):")
        self.assertEqual([r[:2] for r in table(block)[1:]], [[VSAN, "4"], [NSX_NODE, "3"], [VCS9, "2"]])
        self.assertEqual(block.split("\n")[-1], "그 밖 대상 21개 23건. 이 24개 밖의 대상은 알림 없음.")
        self.assertNotIn("표에 없는", reply)
        self.assertEqual(out["next"], ops_direct(FLEET_Q)["next"][:3])
        self.assertTrue(reply.endswith(ops_status(ops_direct(FLEET_Q)["reply"])))
        # With more room the names are longer, then more objects have a row; with less, the line, then the count.
        seen = []
        for cap in (3600, 3000, 2800, 2740, 2700, 2600):
            with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": str(cap)}):
                got = self.lab(alerts=alerts).ask("ops_query", PICK_Q)
            self.assertLessEqual(infra.wire_len(got), cap)
            self.assertEqual(got["used"]["topology"], "fleet", cap)
            block = got["reply"][got["reply"].index(ALERT_SRC):got["reply"].index("\n\n상태 주의")]
            seen.append((got["used"]["ops_alerts"], len(table(block))))
            self.assertNotIn("표에 없는", block)
            if got["used"]["ops_alerts"] == "listed":
                self.assertIn("이 24개 밖의 대상은 알림 없음 — Operations(ks-ops.rainbow.lab) 가 수집하는 대상 기준.", block)
        self.assertEqual([state for state, _ in seen], sorted([state for state, _ in seen],
                                                               key=["cut", "listed", "counted"].index))
        self.assertGreater(seen[0][1], seen[2][1])                               # more rows with more room
        self.assertEqual(seen[-1][0], "counted")

    CHIP_LINE = (f"**{SDDC} 인프라 토폴로지** — VCF 9.x, 답 상한 때문에 플릿 구성도를 뺌: 'VCF 플릿 구성도 그려줘' 로 따로 볼 수 있음. "
                 "항목별 현황은 아래.")

    def test_1500_keeps_the_tables_and_the_status_line_and_leaves_the_chip_that_draws_the_picture(self):
        for ops_cap in (2800, 1500):
            out = self.at(1500, ops_cap)
            self.assertEqual((out["used"]["topology"], out["used"]["ops_alerts"]), ("fleet chip", "left out"))
            self.assertEqual(out["reply"].split("\n")[0], self.CHIP_LINE)
            self.assertNotIn("```mermaid", out["reply"])
            self.assertNotIn(ALERT_SRC, out["reply"])                           # nothing said of the alerts: not "none"
            self.assertTrue(out["reply"].endswith(ops_status(ops_direct(FLEET_Q, ops_cap)["reply"])))
            self.assertEqual(out["next"], [infra.infrafleet.DRAW_CHIP])
            self.assertEqual(infra.ask(infra.infrafleet.DRAW_CHIP), ("", []))   # Operations' own picture, at its cap
            for tool in ("ops_query", "vcenter_query"):
                self.assertIn("```mermaid", self.gw.ask(tool, infra.infrafleet.DRAW_CHIP)["reply"])

    def test_1000_is_one_table_the_line_that_names_the_picture_sentence_and_the_status_line(self):
        out = self.at(1000)
        self.assertEqual(out["used"]["topology"], "fleet chip")
        self.assertEqual(out["reply"].split("\n")[0], self.CHIP_LINE)
        self.assertIn("한 표로 줄임", out["reply"])
        self.assertTrue(out["reply"].endswith(ops_status(ops_direct(FLEET_Q)["reply"])))
        self.assertNotIn("next", out)

    def test_an_operations_at_1000_folds_its_picture_past_the_names_and_the_vcenters_own_stands_in(self):
        """Operations' own cap decides what it draws: at 1000 its picture is one box a domain and names neither the
        SDDC Manager nor the vCenter -- not shown to be this infrastructure's, so not used."""
        out = self.at(2800, 1000)
        self.assertEqual((out["used"]["topology"], out["used"]["fleet"]), ("drawn", "not covered"))
        self.assertNotIn("상태 주의", out["reply"])

    def test_two_vcenters_at_2800_keep_the_picture_and_the_alerts_are_their_count(self):
        wld = vcf_target("ks-wld01-vc01.rainbow.lab", name="ks-wld01", instance=SDDC)
        gw = FleetGateway([wld, primary_target(VCS9, name="ks-mgmt", instance=SDDC)])
        out = gw.ask("ops_query", PICK_Q)
        self.assertLessEqual(infra.wire_len(out), 2800)
        # Ten rows of tables leave the alerts their count alone (and one of Operations' chips).
        self.assertEqual((out["used"]["topology"], out["used"]["ops_alerts"]), ("fleet", "counted"))
        self.assertEqual(out["reply"].split("\n")[0], FLEET_HEAD)
        self.assertIn(f"{ALERT_SRC}(vCenter 알람과 별개 집계 — 합산하지 않음): 4건, 대상 3개 — 가장 많은 대상 {VSAN} 2건.", out["reply"])
        self.assertEqual(len(table(out["reply"])), 10)                           # both vCenters in all five tables
        self.assertTrue(out["reply"].endswith(ops_status(ops_direct(FLEET_Q)["reply"])))
        self.assertEqual(out["next"], [f"'{VSAN}' 이 왜 RED 상태야?"])


class TestSeveralVcfInfrastructures(FleetCase):
    def lab2(self, **kw):
        other = vcf_target("ks-wld01-vc01.rainbow.lab", name="ks-wld01", instance="sddc-b.rainbow.lab")
        self.gw = FleetGateway([other, primary_target(VCS9, name="ks-mgmt", instance=SDDC)], **kw)
        return self.gw

    def test_vcf_infra_overview_is_their_list_under_the_picture(self):
        ops = ops_direct(FLEET_Q)
        with mock.patch.dict(os.environ, FLEET_OFF):
            listed = self.lab2().ask("ops_query", ITEMS)                         # what "항목별" gives for several
        out = self.lab2().ask("ops_query", FLEET_Q)
        reply = out["reply"]
        self.assertEqual(reply.split("\n")[0], "**VCF 인프라 토폴로지** — VCF 9.x 환경 2개, VCF 플릿 구성도(Operations 가 그린 그림 그대로). "
                                                "인프라 목록은 그림 아래.")
        # One Operations' picture over two instances: whose it is, and which listed one is not in it (R716-3 -- the
        # head says "환경 2개", and without this line the alerts and the status under the list read as both's).
        outside = ("※ 이 구성도와 아래 Operations 알림·상태 주의는 Operations(ks-ops.rainbow.lab) 가 수집하는 인프라의 것입니다 — "
                   "그림에 없는 인프라: sddc-b.rainbow.lab.")
        self.assertIn(f"{ops_picture(ops['reply'])}\n{outside}\n\n{listed['reply']}\n\n{ALERT_SRC}", reply)
        self.assertIn(OTHERS_NONE, reply)
        self.assertTrue(reply.endswith(ops_status(ops["reply"])))
        self.assertEqual(out["next"][:len(ops["next"])], ops["next"])
        self.assertIn(f"{SDDC} 인프라 현황 보여줘", out["next"])
        self.assertLessEqual(infra.wire_len(out), 2800)
        # The other instance is not in Operations' fleet: picked by name it gets its vCenter's own topology.
        other = self.gw.ask("ops_query", "sddc-b.rainbow.lab 인프라 현황 보여줘")
        self.assertEqual(other["used"]["fleet"], "not covered")
        # And "VCF 인프라 현황" is offered there: it is the list, not that answer again.
        self.assertIn(infra.VCF_CHIP, other["next"])

    def test_no_vcenter_answering_leaves_it_to_operations(self):
        other = vcf_target("ks-wld01-vc01.rainbow.lab", name="ks-wld01", instance="sddc-b.rainbow.lab", down=True)
        gw = FleetGateway([other, primary_target(VCS9, name="ks-mgmt", instance=SDDC)], vc_down=True)
        self.assertEqual(gw.ask("ops_query", FLEET_Q), ops_lined(FLEET_Q))


OPS_HEAD = "**ks-ops.rainbow.lab 인프라 토폴로지** — VCF 9.x, VCF 플릿 구성도(Operations 가 그린 그림 그대로). 항목별 현황은 그림 아래."


class TestVcfWithoutAnSddcManager(FleetCase):
    """R716-1/-2: VC_HOST and OPS_HOST and no SDDC Manager -- the commonest one-infrastructure site. The infrastructure
    is named by the Operations host, so the mounted Operations is its own by definition: it is asked, the picture on
    top is the one it drew, and nothing is looked for in it (VC_HOST may be an address or another name)."""

    def held(self, out, gw, q):
        ops = ops_direct(FLEET_Q)
        reply = out["reply"]
        self.assertEqual(gw.ops_calls, FLEET_ASKS, q)                            # Operations was asked, twice
        self.assertEqual(out["used"]["topology"], "fleet", q)
        self.assertNotIn("fleet", out["used"], q)                                # no reason for a picture not had
        self.assertIn(f"{OPS_HEAD}\n{ops_picture(ops['reply'])}\n\n", reply, q)   # Operations' own, to the byte
        self.assertTrue(reply.endswith(ops_status(ops["reply"])), q)
        self.assertIn(ALERT_SRC, reply, q)
        self.assertEqual(out["next"], ops["next"][:len(out["next"])], q)
        self.assertGreaterEqual(len(out["next"]), 3, q)
        for wrong in ("조회 실패", "플릿 구성도 대신", "보이지 않음"):
            self.assertNotIn(wrong, reply, q)
        self.assertFalse(set(gw.vc.calls) & set(infra.infratopo.REQUESTS), q)    # the vCenter's own picture not asked
        self.assertLessEqual(infra.wire_len(out), 2800, q)

    def test_operations_is_asked_and_the_picture_on_top_is_its_own(self):
        for q in (FLEET_Q, "VCF 인프라 현황요약해줘", ITEMS, "VCF 환경만 보여줘", "9.x 환경 보여줘", "ks-ops 인프라 현황 보여줘"):
            for tool in ("ops_query", "vcenter_query"):
                gw = FleetGateway([])
                out = gw.ask(tool, q)
                self.assertEqual(out["reply"].split("\n")[0], OPS_HEAD, q)
                self.held(out, gw, q)
        # A kind the one infrastructure is not: the sentence that says so, then that same answer.
        gw = FleetGateway([])
        out = gw.ask("ops_query", "7버전 환경 보여줘")
        self.assertEqual(out["reply"].split("\n")[:2], ["연동된 7.x 환경이 없습니다. 연동된 VMware 인프라는 다음과 같습니다.", OPS_HEAD])
        self.held(out, gw, "7버전")

    def test_the_call_is_the_infrastructures_and_never_its_host_name(self):
        async def call(tool, arguments):
            return None
        one, = infra.infras(call, [], ops=call)
        self.assertEqual((one.name, one.via, one.platform), ("ks-ops.rainbow.lab", infra.OPS_VIA, infra.VCF))
        self.assertIs(one.ops, call)
        self.assertIsNone(infra.infras(call, [])[0].ops)                          # ops_query not mounted

    def test_vc_host_as_an_address_or_an_alias_is_the_same_answer(self):
        named = FleetGateway([]).ask("ops_query", FLEET_Q)
        for host in ("192.168.201.50", "vcsa.corp.example"):
            with mock.patch.dict(os.environ, {"VC_HOST": host}):
                for tool, q in (("ops_query", FLEET_Q), ("vcenter_query", FLEET_Q), ("ops_query", "VCF 환경만 보여줘")):
                    gw = FleetGateway([])
                    out = gw.ask(tool, q)
                    self.held(out, gw, (host, q))
                    self.assertEqual(out["next"][:3], named["next"][:3], (host, q))

    def test_a_vcenter_named_as_the_vcf_with_no_operations_beside_it_looks_for_its_name(self):
        """BRCM_PRIMARY_PLATFORM=vcf and no OPS_HOST: the infrastructure is named by the vCenter, and a mounted
        Operations is not its own by that name -- the picture must show it (covers), as with an SDDC Manager."""
        with mock.patch.dict(os.environ, {"OPS_HOST": "", "VC_HOST": "vcsa.corp.example"}):
            os.environ.pop("OPS_HOST")
            gw = FleetGateway([])
            out = gw.ask("vcenter_query", "vcsa.corp.example 인프라 현황 보여줘")
        self.assertEqual((out["used"]["topology"], out["used"]["fleet"]), ("drawn", "not covered"))
        self.assertNotIn("상태 주의", out["reply"])


class TestOperationsOwnAnswerIsNeverLost(FleetCase):
    """R716-2: "VCF 인프라 현황" was Operations' answer on main. Where Operations answered and its answer cannot be laid
    over this infrastructure's tables, the sentence still gets that answer -- whole, as Operations sent it."""

    def alias(self, **kw):
        # The SDDC Manager and the vCenter under names Operations does not show.
        self.gw = FleetGateway([primary_target("vcsa.corp.example", name="ks-mgmt", instance="sddc.corp.example")], **kw)
        return self.gw

    def test_a_picture_of_no_configured_name_is_operations_answer_for_the_fleet_sentence(self):
        gw = self.alias()
        out = gw.ask("ops_query", FLEET_Q)
        self.assertEqual(out, ops_lined(FLEET_Q))                              # main's answer, its status paragraph one object a line
        self.assertIn("구성 범위(scope)", out["reply"])                            # Operations' whole answer, not the merge
        self.assertNotIn("보이지 않음", out["reply"])
        self.assertEqual(gw.ops_calls, FLEET_ASKS + [FLEET_Q])
        # From vcenter_query the sentence goes where it went on main (here: the vCenter's own refusal), never to a
        # merge that names a picture it could not use.
        with mock.patch.dict(os.environ, FLEET_OFF):
            main = self.alias().ask("vcenter_query", FLEET_Q)
        self.assertEqual(self.alias().ask("vcenter_query", FLEET_Q), main)

    def test_picked_by_name_it_keeps_the_vcenters_topology_and_says_why(self):
        out = self.alias().ask("ops_query", "sddc.corp.example 인프라 현황 보여줘")
        self.assertEqual((out["used"]["topology"], out["used"]["fleet"]), ("drawn", "not covered"))
        self.assertIn("플릿 구성도 대신 vCenter 의 토폴로지: Operations 의 플릿 구성도에 이 인프라의 SDDC Manager·vCenter 가 보이지 않음.",
                      out["reply"].split("\n")[0])
        for word in ("상태 주의", ALERT_SRC, "ks-fleet"):                         # nothing of another fleet's
            self.assertNotIn(word, out["reply"])
        self.assertEqual(self.gw.ops_calls, FLEET_ASKS)

    def test_an_operations_whose_cap_folds_the_names_away_answers_the_fleet_sentence_itself(self):
        gw = self.lab(ops_cap=1000)
        self.assertEqual(gw.ask("ops_query", FLEET_Q), dict(ops_lined(FLEET_Q, 1000), next=STARTERS["ops"]))

    def test_an_answer_with_no_picture_is_operations_answer_too(self):
        gw = Gateway([primary_target(VCS9, name="ks-mgmt", instance=SDDC)], version="9.1.1.0")
        self.assertEqual(gw.ask("ops_query", FLEET_Q)["reply"], "Operations VCF fleet picture")
        self.assertEqual(gw.ops_calls, FLEET_ASKS + [FLEET_Q])
        # Picked by name it is the infrastructure's answer, with the vCenter's topology and the reason.
        out = gw.ask("ops_query", PICK_Q)
        self.assertEqual((out["used"]["topology"], out["used"]["fleet"]), ("drawn", "no chart"))

    def test_a_list_of_instances_operations_shows_none_of_is_operations_answer_too(self):
        # Two instances, both under names Operations does not show: their list has no picture to stand under, so
        # the sentence keeps main's answer. run_list's half of OPERATIONS_OWN -- taking it out broke no test
        # (review round 2 of #716).
        self.gw = FleetGateway([primary_target("vcsa.corp.example", name="ks-mgmt", instance="sddc.corp.example"),
                                vcf_target(host="ks-b-vc01.other.lab", name="ks-b", instance="sddc-b.other.lab")])
        self.assertEqual(self.gw.ask("ops_query", FLEET_Q), ops_lined(FLEET_Q))
        self.assertEqual(self.gw.ops_calls, FLEET_ASKS + [FLEET_Q])

    def test_a_failure_is_not_an_answer_and_keeps_the_merge(self):
        # Operations down: main would have sent its error. The tables and the vCenter's topology say more, and why.
        out = self.lab(ops="down").ask("ops_query", FLEET_Q)
        self.assertEqual(out["used"]["topology"], "drawn")
        self.assertIn(out["used"]["fleet"], ("failed", "error"))
        self.assertIn("⑤ 트리거된 알람", out["reply"])
        self.assertNotIn("상태 주의", out["reply"])


class TestWhatOperationsAlertsSay(FleetCase):
    """The truth of the alert rows (R716 mutants c, d, n, o): ACTIVE alerts only, objects with none not listed, the
    name match that says a picture is this infrastructure's, and a legacy vCenter never under Operations' part."""
    CAP = "3600"

    def test_only_active_alerts_are_counted_and_an_object_with_none_is_not_a_row(self):
        alerts = FLEET_ALERTS + [("An old one, cancelled", "WARNING", "vs1", "CANCELED"),
                                 ("Host hardware sensor, cancelled", "WARNING", "h10", "CANCELED")]
        direct = ops_direct(infra.infrafleet.ALERTS_REQUEST, alerts=alerts)["reply"]
        self.assertIn("알람 6건(진행 중 4건, 해소 2건)", direct)                     # what Operations itself says
        self.assertIn("| esx10.rainbow.lab | 1 | 0 |", direct)
        self.assertIn(f"| {VSAN} | 3 | 2 |", direct)
        out = self.lab(alerts=alerts).ask("ops_query", PICK_Q)
        reply = out["reply"]
        block = reply[reply.index(ALERT_SRC):reply.index("\n\n상태 주의")]
        self.assertTrue(block.startswith(f"{ALERT_SRC} 4건("), block)             # ACTIVE, not all six
        rows = table(block)[1:]
        self.assertEqual([(r[0], r[2]) for r in rows], [(VSAN, "2"), (VCS9, "1"), (NSX_NODE, "1")])
        self.assertNotIn("esx10.rainbow.lab", block)                             # 0 ACTIVE: not an object with alerts
        self.assertNotIn("6건", block)
        got = infra.infrafleet.read_alerts(ops_direct(infra.infrafleet.ALERTS_REQUEST, alerts=alerts))
        self.assertEqual((got.active, [n for _, n, _ in got.rows]), (4, [2, 1, 1]))

    def test_a_name_stands_in_the_picture_whole_or_as_the_short_name_it_was_configured_by(self):
        covers = infra.infrafleet.covers
        reply = ops_direct(FLEET_Q)["reply"]
        for hosts in ([SDDC], [VCS9], ["ks-vcs9-mgmt"], ["KS-SDDC9-MGR.rainbow.lab."], ["other.lab", VCS9]):
            self.assertTrue(covers(reply, hosts), hosts)
        for hosts in ([], [""], ["sddc-b.other.lab"], ["ks-vcs9"], ["192.168.201.50"], ["rainbow.lab"], ["kr"], ["sddc.other.lab"]):
            self.assertFalse(covers(reply, hosts), hosts)
        # A short name of one or two letters is no name: "kr" is not kr.other.lab, "a" not a.b.c.
        self.assertFalse(covers("vCenter: kr.other.lab, a.b.c", ["kr"]))
        self.assertFalse(covers("vCenter: kr.other.lab, a.b.c", ["a"]))
        self.assertTrue(covers("vCenter: krx.other.lab", ["krx"]))
        # An address is itself only.
        self.assertTrue(covers("vCenter: 10.0.0.5", ["10.0.0.5"]))
        self.assertFalse(covers("vCenter: 10.0.0.5", ["10"]))

    def test_a_legacy_vcenter_is_never_under_operations_part(self):
        async def call(tool, arguments):
            return None
        targets = [legacy_target("ks-vcs7.rainbow.lab"), primary_target(VCS9, name="ks-mgmt", instance=SDDC)]
        estate = infra.infras(call, targets, ops=call)
        self.assertEqual([(i.platform, i.ops is call) for i in estate], [(infra.VCF, True), (infra.LEGACY, False)])
        self.assertFalse(infra.has_fleet(estate[1]))
        gw = self.lab()
        for q in ("ks-vcs7.rainbow.lab 인프라 현황 보여줘", "7버전 환경 보여줘", "레거시 환경 현황", VMWARE):
            out = gw.ask("ops_query", q)
            self.assertEqual(gw.ops_calls, [], q)                                # Operations not asked at all
            for word in (ALERT_SRC, "상태 주의", "ks-fleet"):
                self.assertNotIn(word, out["reply"], q)
        # With BRCM_PRIMARY_PLATFORM=legacy the mounted vCenter is legacy too: "VCF 인프라 현황" stays Operations' own.
        with mock.patch.dict(os.environ, {"BRCM_PRIMARY_PLATFORM": "legacy"}):
            solo = FleetGateway([])
            self.assertEqual(solo.ask("ops_query", FLEET_Q), ops_lined(FLEET_Q))
            self.assertEqual(solo.ops_calls, [FLEET_Q])


class TestTheBottomOfTheFleetAnswerIsLinesNotSentences(unittest.TestCase):
    """The admin-facing QA ask, 159 11-18: the two paragraphs under table ⑤ ("Operations 진행 중 알림 36건 … 대상별:
    a 4건 · b 3건 …" and "상태 주의(not GREEN): a -- RED; b -- ORANGE; …") were runs of one sentence. Same words, same
    words, one object a line -- nothing is added, dropped or recounted, and a paragraph of another shape is as it came."""

    STATUS = ("상태 주의(not GREEN): vSAN 클러스터 vSAN Cluster (ks-mgmt-cl01) -- RED; 호스트 esx11.rainbow.lab -- RED; "
              "vCenter ks-vcs9-mgmt.rainbow.lab -- ORANGE. 읽은 객체 중 GREEN 25개. "
              "수집 안 됨(GREY, 판단 불가) 1개: esx11-datastore1.")

    def test_the_status_line_is_one_object_a_line_colour_first(self):
        self.assertEqual(infrafleet.readable_status(self.STATUS), "\n".join([
            "상태 주의(not GREEN)",
            "- RED: vSAN 클러스터 vSAN Cluster (ks-mgmt-cl01)",
            "- RED: 호스트 esx11.rainbow.lab",
            "- ORANGE: vCenter ks-vcs9-mgmt.rainbow.lab",
            "",                                       # R726b-1: the sentence under a list is that item's next line unless a blank line parts them
            "읽은 객체 중 GREEN 25개. 수집 안 됨(GREY, 판단 불가) 1개: esx11-datastore1."]))

    def test_the_objects_operations_folded_stay_a_count(self):
        got = infrafleet.readable_status(self.STATUS.replace("ORANGE.", "ORANGE 외 4개."))
        self.assertIn("\n- 외 4개\n", got)
        self.assertTrue(got.startswith("상태 주의(not GREEN)\n- RED:"), got)

    def test_every_object_and_colour_of_the_line_is_still_there(self):
        got = infrafleet.readable_status(self.STATUS)
        for word in ("vSAN Cluster (ks-mgmt-cl01)", "esx11.rainbow.lab", "ks-vcs9-mgmt.rainbow.lab", "RED", "ORANGE",
                     "GREEN 25개", "esx11-datastore1"):
            self.assertIn(word, got)

    def test_the_alert_line_names_one_object_a_line(self):
        rows = [("vSAN Cluster (ks-mgmt-cl01)", 4, "a"), ("ks-nsx9-mgr-01.rainbow.lab", 3, "b"),
                ("ks-vcs9-mgmt.rainbow.lab", 2, "c"), ("esx11.rainbow.lab", 1, "d")]
        fleet = infrafleet.Fleet(chart="```mermaid\nx\n```", alerts=infrafleet.Alerts(rows=rows, active=10))
        block = next(b for b, said in infrafleet.alert_blocks(fleet) if said == infrafleet.LISTED)
        lines = block.split("\n")
        self.assertTrue(lines[0].endswith("대상별:"), lines[0])
        self.assertEqual(lines[1:5], ["- vSAN Cluster (ks-mgmt-cl01) 4건", "- ks-nsx9-mgr-01.rainbow.lab 3건",
                                      "- ks-vcs9-mgmt.rainbow.lab 2건", "- esx11.rainbow.lab 1건"])
        self.assertEqual(lines[5], "")                                # R726b-1: the closing sentence is not the last item's next line
        self.assertTrue(lines[6].startswith("그 밖의 대상은"), lines[6])

    def test_a_closing_sentence_never_follows_a_list_item_without_a_blank_line(self):
        """R726b-1 (independent review): in CommonMark a line right under a list item is that item's next line -- "- 외 2개" and
        "수집 안 됨(GREY) 1개: …" read as one item. Every list this module writes ends with a blank line before the sentence."""
        rows = [(f"obj{i}", 4 - i % 3, "a") for i in range(8)]
        fleet = infrafleet.Fleet(chart="```mermaid\nx\n```", alerts=infrafleet.Alerts(rows=rows, active=30))
        for block, said in infrafleet.alert_blocks(fleet):
            if said == infrafleet.LISTED and "\n- " in block:
                last_item = max(i for i, ln in enumerate(block.split("\n")) if ln.startswith("- "))
                self.assertEqual(block.split("\n")[last_item + 1], "", block)
        got = infrafleet.readable_status(self.STATUS.replace("ORANGE.", "ORANGE 외 2개."))
        self.assertIn("- 외 2개\n\n읽은 객체 중 GREEN", got)

    def test_the_lines_cost_what_they_say_in_the_indented_json_and_the_sentence_is_always_the_next_step(self):
        """R726-1 / R726b-2 / R726b-3. In the indented JSON the cap measures ("\\n" is two characters) the status lines are the paragraph's
        length plus the blank line's two; an alert line is shorter than the sentence main sends up to four objects and one
        character longer for each beyond -- so every line is followed by that sentence, byte for byte, and the ladder gives an object
        up only after both missed (main named all eight objects at a cap the eight lines miss by a few characters)."""
        wire = lambda text: infra.wire_len({"reply": text})
        old_status = ("상태 주의(not GREEN): vSAN 클러스터 vSAN Cluster(ks-mgmt-cl01) -- RED; 호스트 esx11.rainbow.lab -- RED; "
                      "vCenter ks-vcs9-mgmt.rainbow.lab -- ORANGE; NSX 관리 노드 ks-nsx9-mgr-01.rainbow.lab -- YELLOW. "
                      "읽은 객체 중 GREEN 26개. 수집 안 됨(GREY, 판단 불가) 1개: esx11-datastore1.")
        self.assertEqual(wire(infrafleet.readable_status(old_status)), wire(old_status) + 2)
        for n in (3, 5, 6, 8):
            rows = [(f"obj{i}.rainbow.lab", 5 - i % 3, "d") for i in range(n)]
            fleet = infrafleet.Fleet(chart="```mermaid\nx\n```", alerts=infrafleet.Alerts(rows=rows, active=34), source="ks-ops.rainbow.lab")
            listed = [b for b, said in infrafleet.alert_blocks(fleet) if said == infrafleet.LISTED]
            lines, sentence = listed[0], listed[1]            # every object, as lines and as main's sentence
            old = ("Operations 진행 중 알림 34건(vCenter 알람과 별개 집계 — 합산하지 않음), 대상별: "
                   + " · ".join(f"{name} {c}건" for name, c, _ in sorted(rows, key=lambda r: -r[1])) + ". ")
            self.assertEqual(sentence, old + sentence[len(old):], n)
            self.assertEqual(wire(lines) - wire(sentence), n - 4, n)

    def test_at_a_cap_the_lines_miss_by_a_few_characters_the_objects_are_still_all_named(self):
        """R726b-2: eight objects, a cap between the sentence's length and the lines' (four characters apart) -- main named all eight."""
        wire = lambda text: infra.wire_len({"reply": text})
        rows = [(f"obj{i}.rainbow.lab", 9 - i, "d") for i in range(8)]
        fleet = infrafleet.Fleet(chart="```mermaid\nx\n```", alerts=infrafleet.Alerts(rows=rows, active=44))
        listed = [b for b, said in infrafleet.alert_blocks(fleet) if said == infrafleet.LISTED]
        lines, sentence = listed[0], listed[1]
        for cap in range(wire(sentence), wire(lines)):
            fits = next(b for b in listed if wire(b) <= cap)
            self.assertEqual(fits, sentence, cap)
            self.assertTrue(all(name in fits for name, _, _ in rows), cap)

    def test_a_sentence_under_a_table_is_not_a_row_of_it(self):
        """#726 review (out of scope then): under the wide and the narrow table the closing sentence stood on the line right below the last
        row, and in GFM (Open WebUI) a line under a table is one more row of it. A blank line parts them."""
        rows = [(f"obj{i}.rainbow.lab", 9 - i, "alert") for i in range(8)]
        fleet = infrafleet.Fleet(chart="```mermaid\nx\n```", alerts=infrafleet.Alerts(rows=rows, active=44), source="ks-ops.rainbow.lab")
        tables = [b for b, said in infrafleet.alert_blocks(fleet) if "|---|" in b]
        self.assertGreaterEqual(len(tables), 5)                    # the wide table's rungs and the narrow table's
        for block in tables:
            lines = block.split("\n")
            last = max(i for i, line in enumerate(lines) if line.startswith("|"))
            self.assertEqual(lines[last + 1], "", block)
            self.assertTrue(lines[last + 2] and not lines[last + 2].startswith("|"), block)
            self.assertEqual(len(lines), last + 3, block)           # and nothing else under it

    def test_every_rung_of_the_listed_line_has_its_sentence_form_too(self):
        """#726 review (low): the sentence form was tested for the first rung only. Each LISTED_KEEPS rung (all, 5, 3 objects) has the lines
        and, right after them, main's sentence with the same objects."""
        rows = [(f"obj{i}.rainbow.lab", 20 - i, "alert") for i in range(9)]
        fleet = infrafleet.Fleet(chart="```mermaid\nx\n```", alerts=infrafleet.Alerts(rows=rows, active=90))
        listed = [b for b, said in infrafleet.alert_blocks(fleet) if said == infrafleet.LISTED]
        self.assertEqual(len(listed), 2 * len(infrafleet.LISTED_KEEPS))
        for keep, (lines, sentence) in zip(infrafleet.LISTED_KEEPS, zip(listed[0::2], listed[1::2])):
            shown = rows if keep is None else rows[:keep]
            self.assertIn("\n- ", lines)
            self.assertNotIn("\n- ", sentence)
            self.assertIn(" · ", sentence) if len(shown) > 1 else None
            for name, n, _ in shown:
                self.assertIn(f"{name} {n}건", lines)
                self.assertIn(f"{name} {n}건", sentence)
            left = len(rows) - len(shown)
            self.assertEqual(f"그 밖 대상 {left}개" in lines, left > 0, keep)
            self.assertEqual(f"그 밖 대상 {left}개" in sentence, left > 0, keep)

    def test_another_shape_is_returned_as_it_came(self):
        for text in ("상태 주의(not GREEN): 없음(none) -- 그림의 객체가 모두 GREEN.",
                     "수집 안 됨(GREY, 판단 불가) 1개: esx11-datastore1.",
                     "상태 주의(not GREEN): 읽은 객체 중 없음(none among those read).",
                     "상태 주의(not GREEN): 호스트 esx11 -- GREY.", "", "x"):
            self.assertEqual(infrafleet.readable_status(text), text)


class TestOperationsOwnStatusParagraphIsLinesToo(FleetCase):
    """159 (11-18): "VMware 인프라 상태 요약" is Operations' own answer, so its "상태 주의(not GREEN)" stayed one paragraph of objects joined
    by "; " while the overview ("VCF 인프라 현황") had them a line each (#726). The answers that never pass through infra.py get the lines."""
    ASKS = ("VMware 인프라 상태 요약", "VCF 인프라 상태 요약", "VCF 플릿 구성도 그려줘")

    def paragraph(self, reply):
        return next(p for p in reply.split("\n\n") if p.startswith("상태 주의(not GREEN)"))

    def test_operations_own_answer_has_the_status_one_object_a_line_and_nothing_else_changed(self):
        for q in self.ASKS:
            for tool in ("ops_query", "vcenter_query"):
                direct = ops_direct(q)["reply"]
                if not direct.count("상태 주의(not GREEN): "):
                    continue
                out = self.lab().ask(tool, q)
                sentence = self.paragraph(direct)
                lines = infrafleet.readable_status(sentence)
                self.assertNotEqual(lines, sentence, q)
                self.assertEqual(out["reply"], direct.replace(sentence, lines), (tool, q))
                self.assertIn("\n- RED: ", out["reply"], q)
                self.assertNotIn("; ", self.paragraph(out["reply"]), q)

    def test_what_the_sentence_said_the_lines_say(self):
        direct = ops_direct("VMware 인프라 상태 요약")["reply"]
        sentence = self.paragraph(direct)
        said = sentence[len("상태 주의(not GREEN): "):].split(". ")[0].split("; ")
        reply = self.lab().ask("ops_query", "VMware 인프라 상태 요약")["reply"]
        lines = self.paragraph(reply)
        for item in said:
            name, colour = item.rsplit(" -- ", 1)
            self.assertIn(f"- {colour}: {name}", lines)
        closing = sentence.split(". ", 1)[1]                  # the GREEN count and the GREY ones, as Operations said them
        self.assertIn("\n\n" + closing, reply)
        self.assertTrue(reply.index("\n\n" + closing) > reply.index(lines.splitlines()[-1]))

    def test_the_overview_is_not_laid_out_twice(self):
        out = self.lab().ask("ops_query", FLEET_Q)["reply"]
        self.assertEqual(out.count("상태 주의(not GREEN)"), 1)
        self.assertTrue(out.endswith(ops_status(ops_direct(FLEET_Q)["reply"])), out[-400:])

    def test_the_switch_gives_operations_answer_to_the_byte(self):
        for env in (FLEET_OFF, {"BRCM_INFRA_TOPOLOGY": "off"}, {"BRCM_INFRA": "off"}):
            with mock.patch.dict(os.environ, env):
                self.assertEqual(self.lab().ask("ops_query", "VMware 인프라 상태 요약"), ops_direct("VMware 인프라 상태 요약"), env)

    def test_never_past_the_cap_the_sentence_stayed_under(self):
        direct = ops_direct("VMware 인프라 상태 요약")
        laid = infrafleet.status_lines_in(direct, 10 ** 6)
        self.assertGreater(infra.wire_len(laid), infra.wire_len(direct))
        self.assertIsNone(infrafleet.status_lines_in(direct, infra.wire_len(direct)))          # the lines would not fit
        self.assertIsNone(infrafleet.status_lines_in(direct, infra.wire_len(laid) - 1))
        self.assertEqual(infrafleet.status_lines_in(direct, infra.wire_len(laid)), laid)       # the cap is the lines' own length
        with mock.patch("brcm_mcp.infraline.cap", lambda product: infra.wire_len(direct)):
            self.assertEqual(self.lab().ask("ops_query", "VMware 인프라 상태 요약"), direct)

    def test_a_reply_that_is_not_that_shape_is_left_alone(self):
        for reply in ("상태 주의(not GREEN): 없음(none) -- 그림의 객체가 모두 GREEN.", "x 상태 주의(not GREEN): 호스트 esx11 -- RED.",
                      "구성 범위(scope) -- a\n\n상태 주의(not GREEN)\n- RED: 호스트 esx11\n\n읽은 객체 중 GREEN 25개.", "no status", ""):
            self.assertIsNone(infrafleet.status_lines_in({"reply": reply}, 10 ** 6), reply)
        self.assertIsNone(infrafleet.status_lines_in({"headline": "상태 주의(not GREEN): 호스트 esx11 -- RED."}, 10 ** 6))
        self.assertIsNone(infrafleet.status_lines_in("상태 주의(not GREEN): 호스트 esx11 -- RED.", 10 ** 6))


    def test_the_vcenter_chart_mode_does_not_switch_the_lines_off(self):
        """#733 review 1: the gate read infra.fleet_on(), which also reads the vCenter product's VC_TOPOLOGY_CHART -- a site that wants no
        mermaid from vCenter lost these lines, which draw nothing. Only BRCM_INFRA, BRCM_INFRA_TOPOLOGY and BRCM_INFRA_FLEET switch them off."""
        for mode in ("off", "table", "text"):
            with mock.patch.dict(os.environ, {"VC_TOPOLOGY_CHART": mode}):
                reply = self.lab().ask("ops_query", "VMware 인프라 상태 요약")["reply"]
                self.assertIn("상태 주의(not GREEN)\n- ", reply, mode)


class TestTheRelationAnswersStatusIsASubList(FleetCase):
    """#733 review 3: the relation answer ("ks-mgmt-cl01 관계 보여줘") says the status as an item of its list -- "- 상태 주의(not GREEN): 호스트 …
    -- RED; 클러스터 … -- YELLOW. 읽은 객체 중 GREEN 18개." -- so the paragraph rule never saw it and several objects stayed joined by "; "."""
    ASK = "ks-mgmt-cl01 관계 보여줘"

    def item(self, reply):
        return next(line for line in reply.split("\n") if line.startswith("- 상태 주의(not GREEN)"))

    def test_the_item_is_a_sub_list_with_the_same_words(self):
        direct = ops_direct(self.ASK)["reply"]
        item = self.item(direct)
        out = self.lab().ask("ops_query", self.ASK)["reply"]
        said = item[len("- 상태 주의(not GREEN): "):].split(". ")[0].split("; ")
        self.assertGreater(len(said), 1)
        lines = ["- 상태 주의(not GREEN)"] + [f"  - {c}: {n}" for n, c in (x.rsplit(" -- ", 1) for x in said)]
        closing = "- " + item.split(". ", 1)[1]
        self.assertEqual(out, direct.replace(item, "\n".join(lines + [closing])))

    def test_one_object_is_a_sub_list_too_and_other_answers_are_untouched(self):
        out = self.lab().ask("ops_query", "esx11 관계 보여줘")["reply"]
        self.assertIn("- 상태 주의(not GREEN)\n  - YELLOW: 클러스터 ks-mgmt-cl01\n- 읽은 객체 중 GREEN 2개.", out)
        for reply in ("- 상태 주의(not GREEN): 없음(none) -- 그림의 객체가 모두 GREEN.", "- 부모(parents) 1단계: 클러스터 ks-mgmt-cl01",
                      "* 상태 주의(not GREEN): 호스트 esx11 -- RED."):
            self.assertIsNone(infrafleet.status_lines_in({"reply": "머리\n\n" + reply}, 10 ** 6), reply)

    def test_the_switches_leave_it_to_the_byte(self):
        for env in (FLEET_OFF, {"BRCM_INFRA_TOPOLOGY": "off"}, {"BRCM_INFRA": "off"}):
            with mock.patch.dict(os.environ, env):
                self.assertEqual(self.lab().ask("ops_query", self.ASK), ops_direct(self.ASK), env)


class TestReview659Fleet(unittest.TestCase):
    """#659's fleet and infrastructure rows the admin's agent took (11-20): G-21 (R605-10), G-22 (R605-13), G-23
    (R605-20~22), G-25 (QA 620-5·9) and G-34 (R662-7·8). G-20 is test_vks_presence's TestTheDomainTheSentenceNames."""

    SECRETS = ("pw-shared-0003", "pw-sddc-0010")
    CLEAN = {f"FLEET_LEGACY_{n}_{half}": "" for n in range(1, 10) for half in ("USER", "PASSWORD")}

    def env(self, **env):
        base = {"FLEET_LEGACY_VCENTERS": "ks-vcs8.rainbow.lab,ks-vcs7.rainbow.lab", "VC_USER": "", "VC_PASSWORD": "",
                "FLEET_LEGACY_USER": "shared", "FLEET_LEGACY_PASSWORD": "pw-shared-0003", "FLEET_SDDC_MANAGERS": "",
                "FLEET_SDDC_USER": "", "FLEET_SDDC_PASSWORD": "", "VC_HOST": "", "OPS_HOST": "", "API_HOST": ""}
        patch = mock.patch.dict(os.environ, dict(self.CLEAN, **dict(base, **env)))
        patch.start()
        self.addCleanup(patch.stop)

    # ------------------------------------------------------------ G-21
    def test_g21_legacy_vcenters_load_without_an_sddc_manager_account(self):
        # R605-10: FLEET_SDDC_USER/PASSWORD unset kept the whole fleet off -- legacy vCenters with a good account too.
        from brcm_mcp import server
        self.env(FLEET_SDDC_MANAGERS="sddc-a.rainbow.lab")
        with self.assertLogs("brcm_mcp", level="INFO") as logs:
            targets = server.build_fleet([])
        self.assertEqual([t.domain.key for t in targets], ["legacy/ks-vcs8", "legacy/ks-vcs7"])
        errors = [r.getMessage() for r in logs.records if r.levelname == "ERROR"]
        self.assertEqual(errors, ["fleet: FLEET_SDDC_USER is not set -- SDDC Managers not read; the legacy vCenters still load",
                                  "fleet: FLEET_SDDC_PASSWORD is not set -- SDDC Managers not read; the legacy vCenters still load"])
        text = "\n".join(logs.output)
        self.assertNotIn("sddc-a.rainbow.lab: ", text)                 # no sign-in tried, so no failure of it
        for secret in self.SECRETS:
            self.assertNotIn(secret, text)
        # With no legacy vCenter listed nothing is left, as before.
        self.env(FLEET_SDDC_MANAGERS="sddc-a.rainbow.lab", FLEET_LEGACY_VCENTERS="")
        with self.assertLogs("brcm_mcp", level="ERROR") as logs:
            self.assertEqual(server.build_fleet([]), [])
        self.assertIn("fleet: FLEET_SDDC_USER is not set -- fleet not loaded", logs.output[0])

    def test_g21_the_probe_says_the_same_and_lists_the_legacy_vcenters(self):
        import contextlib
        import io
        self.env(FLEET_SDDC_MANAGERS="auto")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = fleet.main([])
        out = buf.getvalue()
        self.assertEqual(code, 2)
        self.assertIn("FLEET_SDDC_USER is not set", out)
        self.assertIn("SDDC Managers not read; the legacy vCenters still load:", out)
        self.assertIn("legacy/ks-vcs7 (LEGACY): vCenter ks-vcs7.rainbow.lab as shared", out)
        for secret in self.SECRETS:
            self.assertNotIn(secret, out)

    # ------------------------------------------------------------ G-22
    def rows_past_the_calls(self):
        def site(i):
            host = f"vc{i:02d}.lab"

            async def call(tool, arguments):
                return {"vcenter": {"authenticated": True, "appliance": {"version": "8.0.3", "build": "1"}}}
            return infra.Site(f"vc{i:02d}", infra.LEGACY, call=call, host=host)
        pool = [infra.Infra(f"vc{i:02d}.lab", infra.LEGACY, [site(i)]) for i in range(infra.LIST_CALLS + 3)]
        rows, asked = asyncio.run(infra.read_rows(pool))
        return pool, rows, asked

    def test_g22_a_vcenter_past_the_calls_is_not_asked_not_failed(self):
        # R605-13: the 37th vCenter on was "failed" in used and said nothing in the answer.
        pool, rows, asked = self.rows_past_the_calls()
        self.assertEqual([(r.versions, r.state) for r in rows[-3:]], [(infra.NOT_ASKED, infra.NOT_ASKED)] * 3)
        self.assertEqual(infra.read_summary(asked), ("36 read, 0 failed, 3 not asked", {}))
        for cap in (2800, 1500, 1000):
            with self.subTest(cap=cap):
                out = infra.build_list("all", rows, pool, asked, cap)
                self.assertLessEqual(infra.wire_len(out), cap)
                self.assertIn("묻지 않은 vCenter 3대 — 한 번에 vCenter 36대까지 물음.", out["reply"])
                self.assertEqual((out["used"]["calls"], out["used"]["read"]), ("36 read, 0 failed, 3 not asked", {}))

    def test_g22_a_failed_one_is_still_failed(self):
        self.assertEqual(infra.read_summary({"a.lab:info": "ok", "b.lab:info": "timeout", "c.lab:info": "skipped"}),
                         ("1 read, 1 failed, 1 not asked", {"b.lab": "timeout"}))
        self.assertEqual(infra.read_summary({"a.lab:info": "ok"}), ("1 read, 0 failed", {}))

    # ------------------------------------------------------------ G-23
    def test_g23_the_host_check_refuses_what_no_client_can_be_made_for(self):
        # R605-20: "::::" and a 100,000-character item were vCenters; so were "1:2" and "999.1.1.1".
        for item in ("::::", "a" * 100000, "1:2", "fd00::10::1", "999.1.1.1", "1.2.3", "a" * 64 + ".lab",
                     "x." * 127 + "lab", "[::::]:443"):
            with self.subTest(item=item[:20]):
                self.assertIsNone(fleet._legacy_host(item))
        for item, host in (("ks-vcs7.rainbow.lab", "ks-vcs7.rainbow.lab"), ("https://ks-vcs7.rainbow.lab:443/ui", "ks-vcs7.rainbow.lab"),
                           ("10.0.0.5", "10.0.0.5"), ("fd00::10", "fd00::10"), ("[fd00::10]:443", "fd00::10"),
                           ("a" * 63 + ".lab", "a" * 63 + ".lab"), ("ks-vcs7.", "ks-vcs7."), ("vc7", "vc7")):
            with self.subTest(item=item[:20]):
                self.assertEqual(fleet._legacy_host(item), host)
        import time
        began = time.perf_counter()
        fleet._legacy_places(",".join(["a" * 100000] * 10))
        self.assertLess(time.perf_counter() - began, 1.0)

    def test_g23_a_list_of_refused_items_says_none_in_its_places_line(self):
        # R605-22: "legacy places:  (places 1, 2 are not host names)" -- an empty list before the brackets.
        self.env(FLEET_LEGACY_VCENTERS="https://svc:pw-shared-0003@ks-vcs8.rainbow.lab,a;b.lab",
                 FLEET_LEGACY_1_USER="eight", FLEET_LEGACY_1_PASSWORD="pw-shared-0003")
        cfg = fleet.FleetConfig.from_env()
        self.assertEqual(fleet._places_line(cfg), "none (places 1, 2 are not host names)")
        lines = [line for _, line in fleet.legacy_notes(cfg, [])[1]]
        self.assertIn("legacy places: none (places 1, 2 are not host names)", lines)
        self.assertNotIn("legacy places:  ", "\n".join(lines))
        for secret in self.SECRETS + ("ks-vcs8",):
            self.assertNotIn(secret, "\n".join(lines))

    def test_g23_an_infrastructure_named_by_a_kind_word_has_a_quoted_chip_that_opens_it(self):
        # R605-21: "vsphere" is the vSphere kind's word, so it named nothing -- no chip, no sentence that opened it.
        with mock.patch.dict(os.environ, {"VC_HOST": "", "OPS_HOST": "", "API_HOST": ""}):
            gw = Gateway([legacy_target("vsphere"), legacy_target()])
            out = gw.ask("ops_query", VMWARE)
            self.assertEqual(sorted(out["next"]), ["'vsphere' 인프라 현황 보여줘", "ks-vcs7.rainbow.lab 인프라 현황 보여줘"])
            opened = gw.ask("ops_query", "'vsphere' 인프라 현황 보여줘")
            self.assertEqual(opened["used"]["infra"], "vsphere")
            # Unquoted it is still the kind: both legacy vCenters.
            kind = gw.ask("ops_query", "vsphere 인프라 현황 보여줘")
            self.assertEqual((kind["used"]["view"], kind["used"]["kind"]), ("list", "vSphere"))
        estate = [infra.Infra("vsphere", infra.LEGACY, []), infra.Infra("vcf.rainbow.lab", infra.VCF, []),
                  infra.Infra("vcenter", infra.UNSURE, [])]
        # The FQDN names it already, and the placeholder of no VC_HOST names nothing, quoted or not.
        self.assertEqual([infra.chip_for(i) for i in estate], ["'vsphere' 인프라 현황 보여줘",
                                                              "vcf.rainbow.lab 인프라 현황 보여줘", "vcenter 인프라 현황 보여줘"])
        self.assertEqual(infra.ask("'vcenter' 인프라 현황 보여줘", estate), ("", []))
        self.assertEqual(infra.ask("'vsphere' 인프라 토폴로지 보여줘", estate), ("one", estate[:1]))

    # ------------------------------------------------------------ G-25
    UNSURE_ENV = {"VC_HOST": "ks-vcs9-mgmt-unsure-long-name.rainbow.lab", "OPS_HOST": "", "API_HOST": "",
                  "BRCM_PRIMARY_PLATFORM": "", "BRCM_INFRA_LINE": "off"}

    def test_g25_the_left_out_names_give_way_before_a_row_or_a_table(self):
        # QA 620-5: "VCF 여부를 확인하지 못한 인프라 1개는 뺌: <name>" kept its name while the list lost a row and one
        # infrastructure's five tables became one.
        names = "VCF 여부를 확인하지 못한 인프라 1개는 뺌: ks-vcs9-mgmt-unsure-long-name.rainbow.lab"
        counted = "VCF 여부를 확인하지 못한 인프라 1개는 뺌."
        with mock.patch.dict(os.environ, self.UNSURE_ENV):
            two = Gateway([legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400"), legacy_target()])
            for cap, line, rows in ((740, counted, 2), (2800, names, 2)):
                with self.subTest(cap=cap), mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": str(cap)}):
                    out = two.ask("ops_query", "vSphere 환경 보여줘")
                    self.assertLessEqual(infra.wire_len(out), cap)
                    self.assertIn(line, out["reply"])
                    self.assertEqual(len(table(out["reply"])), rows)
            one = Gateway([legacy_target()])
            for cap, line in ((1050, counted), (2800, names)):
                with self.subTest(cap=cap), mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": str(cap)}):
                    out = one.ask("ops_query", "vSphere 환경 보여줘")
                    self.assertLessEqual(infra.wire_len(out), cap)
                    self.assertIn(line, out["reply"])
                    self.assertIn("**⑤ 트리거된 알람**", out["reply"])          # the five tables, not the one
            # R761-4: at 1040 the names' room made five tables fit with the topology line and both chips gone; main's
            # answer there (the topology's chip line, one table, two chips) is kept -- the names are what main kept too.
            with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "1040"}):
                out = one.ask("ops_query", "vSphere 환경 보여줘")
            self.assertEqual(out["used"]["topology"], "chip")
            self.assertEqual(out["next"], ["VMware 인프라 현황 보여줘", "ks-vcs7.rainbow.lab 인프라 토폴로지 보여줘"])
            self.assertIn(names, out["reply"])

    def test_g25_the_registered_estates_state_is_the_list_and_its_health_the_summary(self):
        # QA 620-9: both were no_match. "연동된 인프라 상태 보여줘" asks what "VMware 인프라 상태 보여줘" asks (R605-7);
        # "VMware 인프라 상태 괜찮아?" is "상태 어때" -- the main-issues summary, which asks which infrastructure first.
        infra.configure([legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400"), legacy_target()])
        self.addCleanup(infra.configure, [])
        for q in ("연동된 인프라 상태 보여줘", "등록된 인프라 현황 보여줘", "연결된 인프라 상태 알려줘", "연동된 환경 상태 보여줘"):
            with self.subTest(q=q):
                self.assertEqual(infra.asks_for_infra(q), "all")
                for tool in ("ops_query", "vcenter_query"):
                    self.assertEqual(route(tool, q), infra.ROUTE)
        for q in ("VMware 인프라 상태 괜찮아?", "VMware 환경 상태 괜찮아?", "인프라 상태 괜찮아?"):
            with self.subTest(q=q):
                for tool in ("ops_query", "vcenter_query"):
                    self.assertEqual(route(tool, q), "issues")
        # Still someone else's: a subject, a name, no asking word, another asking word beside "상태".
        for q in ("인프라 상태 보여줘", "연동된 인프라 상태 요약", "연동된 vCenter 상태 보여줘",
                  "연결된 인프라 연결 상태 보여줘", "연동된 VCF 인프라 상태 보여줘"):
            with self.subTest(q=q):
                self.assertEqual(infra.asks_for_infra(q), "")
        for q in ("호스트 상태 괜찮아?", "esx08 상태 괜찮아?", "ks-vcs7 상태 괜찮아?", "유지보수 넣으면 상태 괜찮아?",
                  "vSAN 상태 괜찮아?", "NSX 상태 괜찮아?"):
            with self.subTest(q=q):
                self.assertNotEqual(route("ops_query", q), "issues")
        # One infrastructure is no list.
        infra.configure([])
        with mock.patch.dict(os.environ, LAB_ENV):
            self.assertEqual(infra.asks_for_infra("연동된 인프라 상태 보여줘"), "")

    def test_r761_1_a_subjects_state_being_fine_is_its_own_question(self):
        # R761-1: "상태 괜찮" as a weak summary word was filtered by the subject list alone, and every subject that list
        # lacks became the summary's question back. Only the fleet words, the state word and asking words are taken.
        infra.configure([legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400"), legacy_target()])
        self.addCleanup(infra.configure, [])
        # R761r2-1: the two-part words spaced as well ("알려 줘", "데이터 센터"), as their "어때" twins are.
        for q in ("인프라 상태가 괜찮나요?", "시스템 상태는 괜찮아?", "VCF 환경 상태 괜찮은지 알려줘", "상태 괜찮아?",
                  "데이터센터 상태 괜찮아?", "VMware 인프라 상태 괜찮니", "인프라 상태 괜찮은지 알려 줘",
                  "인프라 상태 괜찮은지 확인해 줘", "데이터 센터 상태 괜찮아?",
                  # R763-1: the "봐 줘" and "…주세요" spellings, so neither branch of _FINE_WORDS goes unguarded.
                  "인프라 상태 괜찮은지 봐 줘", "인프라 상태 괜찮은지 알려 주세요"):
            with self.subTest(q=q):
                self.assertEqual(route("ops_query", q), "issues")
        for q in ("스냅샷 상태 괜찮아?", "하드웨어 상태 괜찮아?", "SDDC Manager 상태 괜찮아?", "vSphere HA 상태 괜찮아?",
                  "상태 괜찮지 않은 호스트 알려줘", "이 상태로 업그레이드해도 괜찮아?",
                  "상태가 괜찮은지 확인하는 방법", "ks-vcs7 vCenter 상태 괜찮아?",
                  # R761r2-2: no state word, no summary -- a bare "괜찮아?" in a conversation is not the question back.
                  "괜찮아?", "다 괜찮아?", "인프라 괜찮아?"):
            with self.subTest(q=q):
                for tool in ("ops_query", "vcenter_query"):
                    self.assertNotEqual(route(tool, q), "issues")
        # "상태 어때" with a subject the list lacks was the summary too -- the follow-up row, #768 G-53:
        # TestReview768Words.
    def test_r761_2_a_quoted_kind_word_with_a_kind_sentence_is_still_the_kind(self):
        estate = [infra.Infra("vsphere", infra.LEGACY, []), infra.Infra("ks-vcs7.rainbow.lab", infra.LEGACY, [])]
        self.assertEqual(infra.ask("'vsphere' 7 환경 보여줘", estate), ("kind", []))
        self.assertEqual(infra.pick_of("'vsphere' 7 환경 보여줘", estate).label, "vSphere 7.x")
        self.assertEqual(infra.ask("'vSphere' 환경만 보여줘", estate), ("kind", []))
        self.assertEqual(infra.pick_of("'vSphere' 환경만 보여줘", estate).label, "vSphere")
        # Taken as the name where that reading takes the sentence.
        self.assertEqual(infra.ask("'vsphere' 인프라 현황 보여줘", estate), ("one", estate[:1]))

    def test_r761_3_a_vcenter_not_asked_is_counted_once_where_it_is(self):
        # Of a kind's list the not-asked ones are left out with the unread: said in that line, not a second time over
        # a table that has no '묻지 않음' cell.
        with mock.patch.dict(os.environ, {"VC_HOST": "", "OPS_HOST": "", "API_HOST": "", "BRCM_INFRA_LINE": "off"}):
            gw = Gateway([legacy_target(f"ks-vc{i:02d}.lab", version="8.0.3.00400") for i in range(38)])
            out = gw.ask("vcenter_query", "vSphere 8 환경 보여줘")
            self.assertNotIn("묻지 않은 vCenter", out["reply"])
            self.assertIn("버전을 읽지 못해 종류를 모르는 인프라 3개는 뺌(그중 vCenter 3대는 묻지 않음 — 한 번에 36대까지 물음)",
                          out["reply"])
            self.assertEqual(out["used"]["calls"], "36 read, 0 failed, 3 not asked")
            listed = gw.ask("vcenter_query", VMWARE)
            self.assertIn("묻지 않은 vCenter 3대 — 한 번에 vCenter 36대까지 물음.", listed["reply"])
            self.assertNotIn("표의 '묻지 않음'", listed["reply"])

    def test_r761_5_the_list_gives_up_names_before_rows_at_every_row_count(self):
        def site(i):
            async def call(tool, arguments):
                return {"vcenter": {"authenticated": True, "appliance": {"version": "7.0.3", "build": "1"}}}
            return infra.Site(f"ks-vcs{i:02d}", infra.LEGACY, call=call, host=f"ks-vcs{i:02d}.rainbow.lab")
        pool = [infra.Infra(f"ks-vcs{i:02d}.rainbow.lab", infra.LEGACY, [site(i)]) for i in range(8)]
        rows, asked = asyncio.run(infra.read_rows(pool))
        frame = infra._left_out([f"vc-unsure-long-name-{i}.example.lab" for i in range(3)])
        for cap in (900, 1020):
            with self.subTest(cap=cap):
                out = infra.build_list("kind", rows, pool, asked, cap, pick=infra.Pick(infra.LEGACY), frame=frame)
                main = infra.build_list("kind", rows, pool, asked, cap, pick=infra.Pick(infra.LEGACY),
                                        frame=infra.Frame(notes=frame.notes))
                self.assertLessEqual(infra.wire_len(out), cap)
                self.assertIn("VCF 여부를 확인하지 못한 인프라 3개는 뺌.", out["reply"])
                # Rows go, but fewer than when the names stand: two or more rows kept for them.
                self.assertLess(len(table(out["reply"])), len(rows))
                self.assertGreaterEqual(len(table(out["reply"])), len(table(main["reply"])) + 2)

    def test_r761_5_round_quotes_name_it_too(self):
        estate = [infra.Infra("vsphere", infra.LEGACY, []), infra.Infra("ks-vcs7.rainbow.lab", infra.LEGACY, [])]
        for q in ("‘vsphere’ 인프라 현황 보여줘", "“vSphere” 인프라 현황 보여줘", '"vsphere" 인프라 현황'):
            with self.subTest(q=q):
                self.assertEqual(infra.ask(q, estate), ("one", estate[:1]))

    def test_r761_6_a_list_of_refused_legacy_items_says_nothing_else_loads(self):
        from brcm_mcp import server
        self.env(FLEET_SDDC_MANAGERS="sddc-a.rainbow.lab", FLEET_LEGACY_VCENTERS="https://adm:pw-shared-0003@ks-vcs7.lab,a;b")
        with self.assertLogs("brcm_mcp", level="INFO") as logs:
            self.assertEqual(server.build_fleet([]), [])
        errors = [r.getMessage() for r in logs.records if r.levelname == "ERROR"]
        self.assertEqual(errors[0], "fleet: FLEET_SDDC_USER is not set -- SDDC Managers not read; no legacy vCenter to "
                                    "load either (every FLEET_LEGACY_VCENTERS item was refused)")
        self.assertNotIn("still load", "\n".join(logs.output))
        self.assertNotIn("pw-shared-0003", "\n".join(logs.output))

    def test_r761_7_the_summarys_question_back_has_the_quoted_chip(self):
        from brcm_mcp import issues
        estate = [infra.Infra("vsphere", infra.LEGACY, []), infra.Infra("ks-vcs7.rainbow.lab", infra.LEGACY, [])]
        self.assertEqual([issues.chip_for(i) for i in estate],
                         ["'vsphere' 주요 이슈 정리해줘", "ks-vcs7.rainbow.lab 주요 이슈 정리해줘"])
        found = issues.named_pick("'vsphere' 주요 이슈 정리해줘", "", estate)
        self.assertIs(found[0], estate[0])

    # ------------------------------------------------------------ G-34
    def test_g34_two_sites_of_one_short_name_get_two_keys(self):
        # R662-8: sddc-a.site1 and sddc-a.site2 both keyed "sddc-a/ks-m01"; a third instance keeps its short key.
        self.env(FLEET_SDDC_MANAGERS="sddc-a.site1.lab,sddc-a.site2.lab,sddc-b.lab", FLEET_SDDC_USER="admin@local",
                 FLEET_SDDC_PASSWORD="pw-sddc-0010", FLEET_LEGACY_VCENTERS="")
        cfg = fleet.FleetConfig.from_env()

        async def found(host, config, transport=None):
            return [fleet.Domain(instance=host, name="ks-m01", kind="MANAGEMENT",
                                 vcenter=fleet.Account(f"vc.{host}", "u", "pw-sddc-0010"))]
        with mock.patch.object(fleet, "_discover_one", found):
            doms, errors = asyncio.run(fleet.discover(cfg))
        self.assertEqual(errors, [])
        self.assertEqual([d.key for d in doms], ["sddc-a.site1.lab/ks-m01", "sddc-a.site2.lab/ks-m01", "sddc-b/ks-m01"])
        targets = [fleet.Target(d) for d in doms]
        self.assertEqual(fleet.named_targets(targets, "sddc-a.site2.lab/ks-m01 VM 목록"), targets[1:2])
        # R761-5: the short names are compared in any case -- "SDDC-A.site1" and "sddc-a.site2" are the same short name.
        two = [fleet.Domain(instance=h, name="ks-m01") for h in ("SDDC-A.site1.lab", "sddc-a.site2.lab")]
        fleet.tell_sites_apart(two)
        self.assertEqual([d.key for d in two], ["sddc-a.site1.lab/ks-m01", "sddc-a.site2.lab/ks-m01"])
        self.assertEqual(fleet.named_targets(targets, "sddc-b/ks-m01 VM 목록"), targets[2:])

    def test_g34_two_legacy_vcenters_of_one_short_name_get_two_keys(self):
        self.env(FLEET_LEGACY_VCENTERS="ks-vc01.site-a.lab,ks-vc01.site-b.lab,ks-vcs7.rainbow.lab")
        cfg = fleet.FleetConfig.from_env()
        self.assertEqual([d.key for d in fleet.legacy_domains(cfg)],
                         ["legacy/ks-vc01.site-a.lab", "legacy/ks-vc01.site-b.lab", "legacy/ks-vcs7"])
        # A short name and its FQDN are one vCenter (the later dropped, as before): no second key to tell apart.
        self.env(FLEET_LEGACY_VCENTERS="ks-vc01,ks-vc01.site-a.lab")
        self.assertEqual([d.key for d in fleet.legacy_domains(fleet.FleetConfig.from_env())], ["legacy/ks-vc01"])


class TestReview768Words(unittest.TestCase):
    """#768 G-53 and G-54 (the admin, 11-21): how the estate is, asked by "어때" as by "괜찮아"; the registered
    infrastructures asked for by whose they are; and the list's 연결 column says a connection, not a verdict."""

    def setUp(self):
        infra.configure([legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400"), legacy_target()])
        self.addCleanup(infra.configure, [])

    def test_g53_how_the_estate_is_is_the_summary_and_a_subjects_state_its_own(self):
        # The estate, or nothing named: the summary, as on main.
        for q in ("상태 어때?", "지금 상태 어때?", "상태가 어때?", "상태 어떤지 알려줘", "상태 어떤지 알려 줘", "상태 어떻게 돼?",
                  "상태 어떻습니까?", "전체 상태 어때?", "전반적인 상태 어때?", "전체적으로 상태 어때?", "인프라 상태 어때요?",
                  "인프라 상태가 어떤지 확인해줘", "VMware 인프라 상태 어때?", "VMware 환경 상태 어때요", "VCF 환경 상태 어때?",
                  "시스템 상태 어때?", "데이터 센터 상태 어때?", "우리 회사 인프라 상태 어때?", "연동된 인프라 상태 어때?",
                  "인프라 전반적인 상태 어때?", "지금 인프라 상태 어떻습니까?",
                  # The neighbours no rung took (R761-1, R761r2-1).
                  "연동된 인프라 상태 괜찮아?", "전반적인 상태 괜찮아?", "인프라 상태 좋아?", "인프라 상태 정상이야?",
                  "인프라 상태 정상인가요?", "VMware 인프라 상태 정상이야?", "상태 정상이야?"):
            with self.subTest(q=q):
                for tool in ("ops_query", "vcenter_query"):
                    self.assertEqual(route(tool, q), "issues")
        # A subject of its own -- on main the subject list's (_ISSUES_SUBJECT) gaps were the summary's question back.
        for q in ("스냅샷 상태 어때?", "하드웨어 상태 어때?", "SDDC Manager 상태 어때?", "vSphere HA 상태 어때?", "DRS 상태 어때?",
                  "Tier-0 상태 어때?", "NTP 상태 어때?", "DNS 상태 어때?", "전원 상태 어때?", "연결 상태 어때?", "복제 상태 어때?",
                  "로드밸런서 상태 어때?", "Operations 상태 어때?", "스냅샷 상태 어떤지 알려줘",
                  "호스트 상태 정상이야?", "vSAN 상태 좋아?", "스냅샷 상태 좋아?", "esx11 상태 정상이야?",
                  # As on main: a subject the list had, a name, another asking word, a how-to.
                  "vSAN 상태 어때?", "esx11 상태 어때?", "ks-vcs7 상태 어때", "호스트 상태 어때?", "상태 어떻게 확인해?",
                  "상태 어때 그리고 알람도 보여줘", "어제 상태 어땠어?", "이 상태로 업그레이드해도 어때?"):
            with self.subTest(q=q):
                for tool in ("ops_query", "vcenter_query"):
                    self.assertNotEqual(route(tool, q), "issues")
        # Where the rung no longer takes it, the next route is main's for a sentence of that subject.
        self.assertEqual(pre_route("ops_query", "로드밸런서 상태 어때?", {}, None, MOUNTED | {"nsx_query"})[0][0], "nsx_query")

    def test_g54_the_registered_infrastructures_shown_are_the_list(self):
        for q in ("연동된 인프라 보여줘", "등록된 인프라 보여줘", "연결된 인프라 보여줘", "연동된 인프라 알려줘", "연동된 환경 보여줘"):
            with self.subTest(q=q):
                self.assertEqual(infra.asks_for_infra(q), "all")
                for tool in ("ops_query", "vcenter_query"):
                    self.assertEqual(route(tool, q), infra.ROUTE)
        for q in ("인프라 보여줘", "연동된 VCF 인프라 보여줘", "연동된 vCenter 보여줘", "연동된 인프라 VM 보여줘",
                  "연결된 인프라 연결 상태 보여줘", "연동된 인프라"):
            with self.subTest(q=q):
                self.assertEqual(infra.asks_for_infra(q), "")
        gw = Gateway([legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400"), legacy_target()])
        self.assertEqual(gw.ask("vcenter_query", "연동된 인프라 보여줘")["reply"],
                         gw.ask("vcenter_query", "연동된 인프라 목록 보여줘")["reply"])
        infra.configure([])
        with mock.patch.dict(os.environ, LAB_ENV):
            self.assertEqual(infra.asks_for_infra("연동된 인프라 보여줘"), "")       # one infrastructure is no list

    def test_g54_the_connection_column_says_connected(self):
        gw = Gateway([legacy_target("ks-vcs8.rainbow.lab", version="8.0.3.00400"), legacy_target(),
                      legacy_target("ks-vcs6.rainbow.lab", down=True)])
        reply = gw.ask("ops_query", "연동된 인프라 보여줘")["reply"]
        states = {r[1]: r[4] for r in table(reply)}
        self.assertEqual(states["ks-vcs8.rainbow.lab"], "연결됨")
        self.assertEqual(states["ks-vcs7.rainbow.lab"], "연결됨")
        self.assertNotEqual(states["ks-vcs6.rainbow.lab"], "연결됨")
        self.assertNotIn("정상", reply)
        self.assertEqual(infra.CONNECTED_OK, "연결됨")


# -- BACKLOG #111 (2026-11-28): pinned before run_kind and run_versions share one picking helper --------------------
OLD8 = "**vSphere 8.x 환경 버전** — ks-old8.rainbow.lab(vSphere 8.0): vCenter 1대, ESXi 4대(버전 2종)."
UNREAD7 = "버전을 읽지 못해 종류를 모르는 인프라 1개는 뺌: ks-vcs7.rainbow.lab"


class TestVersionsSayTheSameDoubts(unittest.TestCase):
    """A version question picks its infrastructures as a kind question does, and says the same doubts: run_versions'
    picking was pinned by nothing before the two were folded into one (BACKLOG #111 -- every mutant of it lived)."""
    setUp, tearDown = TestFollowUp605.setUp, TestFollowUp605.tearDown

    def old8(self, **kw):
        return legacy_target("ks-old8.rainbow.lab", version="8.0.3.00400", **kw)

    def test_g1_a_version_of_a_family_leaves_the_unsure_one_out_in_so_many_words(self):
        out = Gateway([self.old8()], version="8.0.3.00400").ask("vcenter_query", "vSphere 8 환경 버전 알려줘")
        self.assertEqual(out["reply"].split("\n")[:3], [OLD8, LEFT_OUT, ""])
        self.assertEqual(out["used"]["infra"], ["ks-old8.rainbow.lab"])
        # A version it does not run leaves nothing out.
        out = Gateway([legacy_target()], version="8.0.3.00400").ask("vcenter_query", "vSphere 7 환경 버전 알려줘")
        self.assertNotIn("뺌", out["reply"])

    def test_g2_what_was_not_told_apart_then_the_unread_then_the_unsure(self):
        gw = Gateway([self.old8(), legacy_target(down=True)], version="8.0.3.00400")
        out = gw.ask("vcenter_query", "vSphere 8.0.1 환경 버전 알려줘")
        self.assertEqual(out["reply"].split("\n")[:5],
                         ["**vSphere 8.0 환경 버전** — ks-old8.rainbow.lab(vSphere 8.0): vCenter 1대, ESXi 4대(버전 2종).",
                          "패치 자리(8.0.1)는 가리지 않고 8.0 환경 전체를 보여줌.", UNREAD7, LEFT_OUT, ""])

    def test_g2b_one_unsure_and_unread_is_counted_under_one_reason(self):
        gw = Gateway([self.old8()], down=True)
        out = gw.ask("vcenter_query", "vSphere 8 환경 버전 알려줘")
        self.assertEqual(out["reply"].split("\n")[1:3],
                         ["VCF 여부를 확인하지 못한 인프라 1개는 뺌: ks-vcs8.rainbow.lab(버전도 읽지 못함)", ""])

    def test_g3_a_generation_never_had_is_none_whatever_was_not_read(self):
        plain = f"연동된 VCF 8 세대 환경이 없습니다{NO_VCF_8}. {infra.CONNECTED}"
        for q in ("VCF 8 환경 보여줘", "VCF 8 환경 버전 알려줘"):
            for lab in (lambda: Gateway([], version="8.0.3.00400"), lambda: Gateway([], down=True),
                        lambda: Gateway([vcf_target(down=True)], version="8.0.3.00400")):
                out = lab().ask("vcenter_query", q)
                self.assertEqual(out["reply"].split("\n")[0], plain, q)
                self.assertEqual(out["used"]["none"], "VCF 8 세대", q)

    def test_g4_both_doubts_are_said_in_the_one_sentence(self):
        out = Gateway([legacy_target(down=True)], version="8.0.3.00400").ask("vcenter_query", "vSphere 8.0 환경 버전 알려줘")
        self.assertEqual(out["reply"].split("\n")[0],
                         "연동된 vSphere 8.0 환경을 확인하지 못했습니다 — 버전을 읽지 못한 인프라 1개: ks-vcs7.rainbow.lab, "
                         f"VCF 여부를 확인하지 못한 인프라 1개: ks-vcs8.rainbow.lab. {infra.CONNECTED}")
        self.assertEqual(out["used"]["none"], "vSphere 8.0: not confirmed, 1 unread, 1 of unknown family")

    def test_g5_a_family_alone_leaves_it_out_or_is_not_confirmed(self):
        out = Gateway([legacy_target()], version="8.0.3.00400").ask("vcenter_query", "vSphere 환경 버전 알려줘")
        self.assertEqual(out["reply"].split("\n")[:3],
                         ["**vSphere 환경 버전** — ks-vcs7.rainbow.lab(vSphere 7.0): vCenter 1대, ESXi 4대(버전 2종).", LEFT_OUT, ""])
        out = Gateway([], version="8.0.3.00400").ask("vcenter_query", "vSphere 환경 버전 알려줘")
        self.assertEqual(out["reply"].split("\n")[0], "연동된 vSphere 환경을 확인하지 못했습니다 — VCF 여부를 확인하지 못한 "
                                                      f"인프라 1개: ks-vcs8.rainbow.lab. {infra.CONNECTED}")
        self.assertEqual(out["used"]["none"], "vSphere: not confirmed, 1 of unknown family")

    def test_g6_every_infrastructure_of_the_version_is_in_the_table(self):
        gw = Gateway([self.old8(), legacy_target("ks-old8b.rainbow.lab", version="8.0.3.00400")], version="8.0.3.00400")
        out = gw.ask("vcenter_query", "vSphere 8 환경 버전 알려줘")
        self.assertEqual(out["used"]["infra"], ["ks-old8.rainbow.lab", "ks-old8b.rainbow.lab"])
        self.assertEqual(out["reply"].split("\n")[1], LEFT_OUT)


class TestVersionsAreAskedOnce(unittest.TestCase):
    """What "none of that kind" hands on, and the last shape of the versions table: both lived their mutants (#111, R773-2)."""
    setUp, tearDown, lab, asked, forget = (TestOurLab.setUp, TestOurLab.tearDown, TestOurLab.lab, TestOurLab.asked,
                                           TestOurLab.forget)

    def test_g7_a_kind_none_is_of_does_not_ask_the_versions_a_second_time(self):
        gw = self.lab()
        for q in ("6버전 환경 보여줘", "vSphere 9 환경 버전 알려줘"):
            self.forget()
            out = gw.ask("vcenter_query", q)
            self.assertIn("환경이 없습니다", out["reply"].split("\n")[0], q)
            self.assertEqual({name: n for name, (_, n) in self.asked().items()},
                             {self.vcf: 1, "ks-vcs8.rainbow.lab": 1, "ks-vcs7.rainbow.lab": 1}, q)

    def test_g8_past_every_shape_the_smallest_one_still_answers(self):
        gw = self.lab()
        with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": "300"}):
            out = gw.ask("vcenter_query", "vSphere 환경 버전 알려줘")
        lines = out["reply"].split("\n")
        self.assertEqual(lines[:2], ["**vSphere 환경 버전** — ks-vcs7: vCenter 1대, ESXi 4대(버전 2종).",
                                     "표에 없는 인프라 1개(읽지 않음 또는 상한): ks-vcs8"])
        self.assertEqual([r[:2] for r in table(out["reply"]) if r[0] != "인프라"], [["ks-vcs7", "vCenter"]])
        self.assertNotIn("next", out)
        # No shape is this small: the last one goes out over the cap rather than nothing (vmtopo.fitting_or_last).
        self.assertGreater(infra.wire_len(out), 300)


if __name__ == "__main__":
    unittest.main()
