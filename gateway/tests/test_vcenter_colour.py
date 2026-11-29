""""왜 vc가 레드야" (demo 2026-11-19): the vCenter's colour asked by the word, two products side by side (vccolour.py).

Operations alone answered no_match ("vc" and "레드" are not its words) and the model wrote the colour's reason itself.
The real products answer here, on test_incident's lab: vCenter's demo SDK with esx11 not responding and its triggered
alarm, Operations' fix-1026 fake.
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first
import test_incident as TI  # noqa: E402

from brcm_mcp import vccolour  # noqa: E402
from brcm_mcp.handover import pre_route  # noqa: E402
from brcm_mcp.vmtopo import wire_len  # noqa: E402

VC = "ks-vcs9-mgmt.rainbow.lab"
MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"}
ASKED = ("왜 vc가 레드야", "vc 왜 레드야?", "vCenter 왜 RED야?", "vcenter 가 왜 주황색이야?", "왜 vc 가 오렌지야",
         "브이센터 왜 빨간색이야", "vCenter 가 왜 YELLOW 야", "why is vc red",
         # R743-5: the near neighbours of the demo's sentence.
         "vc가 왜 빨갛게 나와?", "vCenter 왜 빨갛지?", "vCenter 가 왜 노랗게 떠?", "브이 센터 왜 빨간색이야")
NOT_THIS = ("ks-vcs9-mgmt 왜 RED야", "esx11 왜 레드야", "vc 로그 보니 왜 레드야", "vCenter 상태 색 확인 방법 알려줘",
            "vc 상태 어때", "vc 왜 느려", "ks-vcs9 가 왜 레드야", "vCenter 빨간색 해결 방법", "vc 가 레드야",
            # R743-3: another object by its kind, two names, a past time, another subject; R743-8: every vCenter.
            "vCenter 에서 호스트가 왜 빨간색이야", "vCenter 에 있는 클러스터가 왜 빨간색이야", "vCenter 에서 VM 이 왜 빨간색으로 보여?",
            "vCenter 에서 esx11, esx12 왜 빨간색이야", "vCenter 에서 VKS 클러스터가 왜 레드야", "vc 왜 빨간색이었어? 어젯밤 2시",
            "vCenter 인증서 만료 알람 왜 빨간색이야", "vc 패킷드롭 왜 빨간색이야", "vCenter vSAN health 왜 레드야",
            "모든 vCenter 왜 빨간색이야", "vCenter별로 왜 레드인지")


class Env(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in ("VC_HOST", "BRCM_VC_COLOUR", "OPS_MAX_RESPONSE_CHARS",
                                                     "BRCM_VC_COLOUR_CHARS", "LOGS_MAX_RESPONSE_CHARS")}
        os.environ["VC_HOST"] = VC
        os.environ.pop("BRCM_VC_COLOUR", None)
        os.environ.pop("BRCM_VC_COLOUR_CHARS", None)
        os.environ["OPS_MAX_RESPONSE_CHARS"] = "2800"
        os.environ["LOGS_MAX_RESPONSE_CHARS"] = "2800"

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class TestWhichSentences(Env):
    def test_the_vcenter_by_the_word_with_a_colour_and_why_is_this_answer_from_every_query_tool(self):
        for q in ASKED:
            for tool in ("ops_query", "vcenter_query", "logs_query"):
                self.assertEqual(pre_route(tool, q, {}, None, MOUNTED)[:1], [(vccolour.ROUTE, "vcenter colour")], (tool, q))

    def test_an_object_named_a_procedure_or_no_colour_keeps_its_route(self):
        for q in NOT_THIS:
            for tool in ("ops_query", "vcenter_query"):
                first = pre_route(tool, q, {}, None, MOUNTED)[:1]
                self.assertNotEqual(first, [(vccolour.ROUTE, "vcenter colour")], (tool, q))

    def test_a_name_beside_the_sentence_is_that_objects_colour(self):
        self.assertNotEqual(pre_route("ops_query", "왜 vc가 레드야", {"name": "esx11"}, None, MOUNTED)[:1],
                            [(vccolour.ROUTE, "vcenter colour")])

    def test_the_vcenter_itself_as_name_is_no_other_object(self):
        for name in ("vc", "vCenter", VC):
            self.assertEqual(pre_route("logs_query", "왜 vc가 레드야", {"name": name}, None, MOUNTED)[:1],
                             [(vccolour.ROUTE, "vcenter colour")], name)

    def test_nsx_and_a_gateway_without_operations_or_vcenter_do_not_take_it(self):
        self.assertEqual(pre_route("nsx_query", "왜 vc가 레드야", {}, None, MOUNTED)[:1] == [(vccolour.ROUTE, "vcenter colour")], False)
        for mounted in (MOUNTED - {"ops_query"}, MOUNTED - {"vcenter_query"}):
            self.assertNotEqual(pre_route("ops_query", "왜 vc가 레드야", {}, None, mounted)[:1],
                                [(vccolour.ROUTE, "vcenter colour")])

    def test_off_is_main(self):
        with mock.patch.dict(os.environ, {"BRCM_VC_COLOUR": "off"}):
            self.assertNotEqual(pre_route("ops_query", "왜 vc가 레드야", {}, None, MOUNTED)[:1],
                                [(vccolour.ROUTE, "vcenter colour")])

    def test_no_vc_host_no_answer(self):
        with mock.patch.dict(os.environ, {"VC_HOST": ""}):
            self.assertFalse(vccolour.asks("왜 vc가 레드야", "", ""))


class TestTheAnswer(Env):
    def test_operations_basis_and_vcenters_alarms_side_by_side_with_the_hosts_chip(self):
        lab = TI.Lab()
        out = lab.ask("ops_query", "왜 vc가 레드야")
        self.assertEqual(out["used"]["source"], "gateway-vcenter-colour")
        self.assertTrue(out["reply"].startswith(f"**vCenter({VC}) 상태 색의 근거** — 물으신 색(RED)"), out["reply"][:80])
        self.assertIn("### ① Operations", out["reply"])
        self.assertIn("vCenter Server service health is degraded", out["reply"])
        self.assertIn("### ② vCenter", out["reply"])
        self.assertIn("| Host connection and power state | esx11.rainbow.lab | red |", out["reply"])
        self.assertIn("연결 문제 알람이 걸린 호스트: esx11.rainbow.lab", out["reply"])
        self.assertEqual(out["next"][0], "esx11.rainbow.lab 응답없음 원인 분석")
        # Operations' own vCenter answer first, no name (R743-1).
        self.assertEqual([c for c in lab.calls if c[0] == "ops_query"], [("ops_query", "vCenter 이 왜 RED 상태야?", "")])
        self.assertIn(("vcenter_query", "vCenter 트리거된 알람 보여줘", ""), lab.calls)

    def test_the_hosts_chip_is_the_three_product_analysis(self):
        lab = TI.Lab()
        lab.ask("ops_query", "왜 vc가 레드야")
        out = lab.ask("ops_query", "esx11.rainbow.lab 응답없음 원인 분석")
        self.assertEqual(out["used"]["source"], "gateway-incident")

    def test_the_colour_asked_is_the_one_said(self):
        out = TI.Lab().ask("vcenter_query", "vcenter 가 왜 주황색이야?")
        self.assertTrue(out["reply"].startswith(f"**vCenter({VC}) 상태 색의 근거** — 물으신 색(ORANGE)"))

    def test_a_product_that_fails_is_a_line_and_the_other_still_answers(self):
        out = TI.Lab(ops="down").ask("vcenter_query", "왜 vc가 레드야")
        self.assertIn("### ① Operations — '" + VC + "' 의 진행 중(ACTIVE) 알림 (상태 색의 근거)\n읽지 못함", out["reply"])
        self.assertIn("| Host connection and power state | esx11.rainbow.lab | red |", out["reply"])
        out = TI.Lab(vc="down").ask("ops_query", "왜 vc가 레드야")
        self.assertIn("트리거된 알람\n읽지 못함", out["reply"])
        self.assertIn("vCenter Server service health is degraded", out["reply"])

    def test_two_vcenters_in_operations_is_operations_question_not_a_pick(self):
        # R743-1: a VCF management and workload domain in one Operations; VC_HOST was picked and the clean one shown.
        objects = dict(TI.OPS_OBJECTS, vc2=("ks-vcs9-wld.rainbow.lab", "VMwareAdapter Instance"))
        with mock.patch.object(TI, "OPS_OBJECTS", objects):
            lab = TI.Lab()
            out = lab.ask("ops_query", "왜 vc가 레드야")
        text = str(out.get("reply") or out.get("suggested_reply") or "")
        self.assertIn("어느 vCenter", text)
        self.assertNotIn("트리거된 알람", text)
        # vCenter is read beside Operations (R743b-2) and its alarms left out of a question's answer.
        self.assertNotIn("Host connection", text)

    def test_the_alarm_counts_are_the_whole_lists_not_the_rows_that_fit(self):
        # R743-2: vCenter's headline counts the whole list; its table carries what fit.
        many = {"status": "ok", "ok": True, "used": {"source": "vsphere-sdk"},
                "headline": "vCenter 에 트리거된 알람 34개 — red 4, yellow 30. 표에는 그중 22개.",
                "data": [{"alarm": "Host connection and power state", "entity": f"esx1{i}.rainbow.lab", "status": "red",
                          "time": "t", "acknowledged": "False"} for i in range(4)]
                + [{"alarm": "VM snapshot", "entity": f"vm{i}", "status": "yellow", "time": "t", "acknowledged": "False"}
                   for i in range(18)]}

        async def call(tool, args):
            return many if tool == "vcenter_query" else {"ok": False, "error": "no_match"}
        import asyncio
        out = asyncio.run(vccolour.run("왜 vc가 레드야", {"ops": True, "vcenter": True}, call))
        self.assertIn("트리거된 알람 34건 (red 4 · yellow 30) — vCenter 가 표에 준 것은 22건", out["reply"])
        self.assertIn("(표에 없는 알람 28건 더", out["reply"])

    def test_a_vcenter_operations_could_not_find_gets_no_chip_asking_it(self):
        async def call(tool, args):
            if tool == "ops_query":
                return {"ok": False, "error": "no_match", "reply": "Operations 객체 0개"}
            return {"ok": True, "status": "ok", "used": {"source": "vsphere-sdk"}, "headline": "트리거된 알람 없습니다",
                    "data": []}
        import asyncio
        out = asyncio.run(vccolour.run("왜 vc가 레드야", {"ops": True, "vcenter": True}, call))
        self.assertIn("읽지 못함", out["reply"])
        self.assertNotIn(f"{VC} 알림 보여줘", out.get("next", []))

    def test_whether_operations_vcenter_is_the_mounted_one_is_said_only_when_the_names_tell(self):
        # R743b-1: an IP or an operator's display name cannot tell; two different FQDNs can.
        same = vccolour.same_vcenter
        self.assertIs(same(VC, VC), True)
        self.assertIs(same(VC, "ks-vcs9-mgmt"), True)
        self.assertIs(same(VC.upper(), VC), True)
        self.assertIs(same(VC, "10.0.0.5"), None)
        self.assertIs(same(VC, "fd00::5"), None)
        self.assertIs(same("vCenter-mgmt", VC), None)
        self.assertIs(same("ks-vcs9-mgmt.other.lab", VC), False)

    def test_an_ip_vc_host_still_shows_the_alarms_with_the_doubt_said(self):
        with mock.patch.dict(os.environ, {"VC_HOST": "10.0.0.5"}):
            out = TI.Lab().ask("ops_query", "왜 vc가 레드야")
        self.assertIn("같은 장비인지 이름으로 확인하지 못함", out["reply"])
        self.assertIn("| Host connection and power state | esx11.rainbow.lab | red |", out["reply"])
        self.assertEqual(out["next"][0], "esx11.rainbow.lab 응답없음 원인 분석")

    def test_two_vcenters_offer_a_chip_per_vcenter(self):
        objects = dict(TI.OPS_OBJECTS, vc2=("ks-vcs9-wld.rainbow.lab", "VMwareAdapter Instance"))
        with mock.patch.object(TI, "OPS_OBJECTS", objects):
            out = TI.Lab().ask("ops_query", "왜 vc가 레드야")
        self.assertIn("ks-vcs9-wld.rainbow.lab 이 왜 RED 상태야?", out.get("next") or [])

    def test_a_failed_operations_call_is_not_asked_again(self):
        calls = []

        async def call(tool, args):
            calls.append(tool)
            if tool == "ops_query":
                raise RuntimeError("down")
            return {"ok": True, "status": "ok", "used": {"source": "vsphere-sdk"}, "headline": "트리거된 알람 없습니다",
                    "data": []}
        import asyncio
        asyncio.run(vccolour.run("왜 vc가 레드야", {"ops": True, "vcenter": True}, call))
        self.assertEqual(calls.count("ops_query"), 1)
        self.assertEqual(calls.count("vcenter_query"), 1)

    def test_an_ipv6_vc_host_loses_its_brackets_and_port(self):
        with mock.patch.dict(os.environ, {"VC_HOST": "https://[fd00::5]:443/sdk"}):
            self.assertEqual(vccolour.vcenter_name(), "fd00::5")

    def test_it_fits_every_cap(self):
        for cap in (2800, 1500, 1000, 600):
            with mock.patch.dict(os.environ, {"BRCM_VC_COLOUR_CHARS": str(cap)}):
                out = TI.Lab(cap=cap).ask("ops_query", "왜 vc가 레드야")
            self.assertLessEqual(wire_len(out), cap, cap)
            self.assertIn("상태 색의 근거", out["reply"], cap)


if __name__ == "__main__":
    unittest.main()
