"""vMotion at a glance -- Operations' counts and vMotion alerts, vCenter's failed tasks and VMkernel table, in one answer
(vmotionsum.py, #957 G-68, admin decision 11-22 14:20).

"vMotion 현황" was no_match on vCenter and Operations alike, and "vMotion 문제 있어?" was the whole fleet's issues summary.
The products already hold every value; here they answer with their own code behind the gateway's middleware:
vcenter_mcp's ToolService on the demo SDK shapes (demo_dryrun: two failed migrations and a failed snapshot, four vMotion
adapters with esx11's at MTU 1500), product_mcp's on #767 O-48's lab client (test_vmotion_o48.Lab: two clusters, 4 vMotions
and 1 DRS vMotion a day each) with an alert list of this file's (the two vMotion ping/MTU tests on ks-mgmt-cl01 that 159
shows, admin 12-16). Tests may import product code; gateway src does not.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first
from _caches import forget_tool_caches  # noqa: E402 - fastmcp's tool caches kept every lab built (#1118)
from _hung import hang, waits  # noqa: E402
import test_incident as TI  # noqa: E402  (the products' paths, demo_dryrun)

from brcm_mcp import ledger, vmotionsum  # noqa: E402
from brcm_mcp.handover import make_middleware, pre_route  # noqa: E402
from brcm_mcp.vmtopo import wire_len  # noqa: E402

VC_DEMO = TI.VC_DEMO


def _ops_lab_module():
    # test_vmotion_o48 puts its own folder at the front of sys.path to import test_slowdown by name; put the path back so a
    # gateway test module read after this one is the gateway's (test_incident's BACKLOG #104 note).
    saved = list(sys.path)
    try:
        return TI._load("ops_test_vmotion_o48", os.path.join(TI.OPS_TESTS, "test_vmotion_o48.py"))
    finally:
        sys.path[:] = saved


O48 = _ops_lab_module()

# The Operations lab puts vMotions in the 00 and 12 KST hour slots and builds its slots from the request time rounded
# down to the hour, so with the wall clock "the last 24 hours" held those slots three times between 00-01 and 12-13 KST
# and the first sentence said 12 vMotions, not 8 (A's #1102 review P2: CI red at 11:54-12:12 KST). Pin the clock the
# way test_vmotion_o48 does.
_CLOCK = [mock.patch("product_mcp.vmotion.time.time", return_value=O48.NOW / 1000.0),
          mock.patch("product_mcp.slowdown.time.time", return_value=O48.NOW / 1000.0)]


def setUpModule():
    for patch in _CLOCK:
        patch.start()


def tearDownModule():
    for patch in _CLOCK:
        patch.stop()
HOUR = 3600 * 1000
PING = "Ping test with large packet size between all VMKernel adapters with vMotion traffic enabled"
MTU = "vMotion: MTU check (ping with large packet size)"
# (alert, level, resource, status, start). The two vMotion network tests on ks-mgmt-cl01 (c1), one resolved vMotion alert
# that must not show, and alerts that are not vMotion's.
ALERTS = [(PING, "CRITICAL", "c1", "ACTIVE", -5 * HOUR), (MTU, "CRITICAL", "c1", "ACTIVE", -6 * HOUR),
          ("vMotion: Basic (unicast) connectivity check", "WARNING", "c2", "CANCELED", -40 * HOUR),
          ("Host has lost redundant uplinks", "IMMEDIATE", "h8", "ACTIVE", -3 * HOUR),
          ("vSAN cluster health is red", "CRITICAL", "c1", "ACTIVE", -2 * HOUR)]
MOUNTED = {"vcenter_query", "ops_query", "logs_query", "logs_incident", "nsx_query"}
TOOLS = ("vcenter_query", "ops_query", "logs_query")
ROUTE = [(vmotionsum.ROUTE, "vmotion summary")]


class OpsClient(O48.Lab):
    """#767 O-48's lab client (the clusters' vMotion counts) that also answers the alert query and the resources by id the
    alert table names its objects with."""

    def __init__(self, alerts=None, fail=(), zero=False, **kw):
        super().__init__(**kw)
        self.alerts = ALERTS if alerts is None else alerts
        self.fail = set(fail)
        self.zero = zero                                          # no vMotion in the period (159's lab, run 49947783652)

    def value(self, key, t):
        got = super().value(key, t)
        return 0.0 if self.zero and got is not None else got

    async def send(self, prepared):
        path = str(prepared.url).split("?")[0]
        q = prepared.query or {}
        if prepared.method == "POST" and path.endswith("/alerts/query"):
            self.calls.append(("POST", path))
            if "alerts" in self.fail:
                return 503, {"message": "service unavailable"}, {}
            body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else (prepared.body or {})
            now = int(time.time() * 1000)
            rows = [{"alertId": f"a{n}", "resourceId": r, "alertDefinitionName": a, "alertLevel": lv, "status": st,
                     "alertImpact": "HEALTH", "startTimeUTC": now + t}
                    for n, (a, lv, r, st, t) in enumerate(self.alerts) if not (body.get("activeOnly") and st != "ACTIVE")]
            crit = body.get("alertCriticality")
            if crit:
                rows = [x for x in rows if x["alertLevel"] in crit]
            return 200, {"alerts": rows}, {}
        if prepared.method == "POST" and "stats" in self.fail:
            self.calls.append(("POST", path))
            return 503, {"message": "service unavailable"}, {}
        if prepared.method == "GET" and q.get("resourceId"):
            ids = q["resourceId"] if isinstance(q["resourceId"], list) else [q["resourceId"]]
            return 200, {"resourceList": [self._row(i) for i in ids if i in self.OBJ]}, {}
        return await super().send(prepared)


class Lab:
    """vcenter_query / ops_query / logs_query / nsx_query behind the hand-over middleware; vCenter and Operations are their
    real code, Logs and NSX stand-ins that record what they were asked."""

    def __init__(self, cap=2800, vc="ok", ops_fail=(), alerts=None, mounted=("vcenter", "ops", "logs", "nsx"), ops_zero=False, ops="ok"):
        from fastmcp import FastMCP
        forget_tool_caches()  # fastmcp's tool caches kept every lab built (#1118, _caches.py)
        from product_mcp import paging
        from vcenter_mcp.tools import slim_result as vc_slim
        self.calls = calls = []
        self.vc_svc = vc_svc = VC_DEMO.build(cap)
        self.ops_client = OpsClient(alerts=alerts, fail=ops_fail, zero=ops_zero)
        ops_svc = O48.S.lab_service(self.ops_client)
        ops_svc.config.max_response_chars = cap
        paging.clear()
        servers = {k: FastMCP(k) for k in ("vcenter", "ops", "logs", "nsx")}

        @servers["vcenter"].tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter_query", request, name))
            if vc == "hang":
                await hang()
            if vc == "down":
                raise RuntimeError("vCenter unreachable")
            return vc_slim(await vc_svc.query(request=request, name=name, limit=15))

        @servers["ops"].tool(name="ops_query")
        async def ops_query(request: str, name: str = ""):
            calls.append(("ops_query", request, name))
            if ops == "hang":
                await hang()
            return await ops_svc.query(request=request, name=name or "", select="", limit=15, sort="", top=0)

        @servers["logs"].tool(name="logs_query")
        async def logs_query(request: str, name: str = ""):
            calls.append(("logs_query", request, name))
            return {"status": "ok", "ok": True, "reply": "Logs: 0줄"}

        @servers["nsx"].tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            calls.append(("nsx_query", request, name))
            return {"status": "ok", "ok": True, "reply": "NSX 세그먼트 12개"}

        self.parent = FastMCP("brcm")
        names = set()
        for key in mounted:
            self.parent.mount(servers[key])
            names.add(f"{key}_query")
        self.parent.add_middleware(make_middleware(names))

    def text(self, tool, request, **args):
        from fastmcp import Client

        async def _call():
            async with Client(self.parent) as client:
                result = await client.call_tool(tool, {"request": request, **args}, raise_on_error=False)
                return "".join(getattr(c, "text", "") for c in result.content)
        return asyncio.run(_call())

    def ask(self, tool, request, **args):
        return json.loads(self.text(tool, request, **args))

    def asked(self, tool):
        return [c[1] for c in self.calls if c[0] == tool]


def env(**more):
    """The follow as a deployment that sets nothing has it (read, every group), unless said otherwise."""
    base = {"BRCM_LEDGER_FOLLOW": "", "BRCM_LEDGER_FOLLOW_GROUPS": "", "BRCM_VMOTION_SUMMARY": "",
            "BRCM_VMOTION_SUMMARY_CHARS": ""}
    base.update(more)
    return mock.patch.dict(os.environ, base)


def first_line(out):
    return str(out.get("reply") or "").split("\n", 1)[0]


# ------------------------------------------------------------------ which sentences (docs/KOREAN-PHRASING-CHECKLIST.md)
# By the checklist's rows. Each taken sentence goes to the summary from vcenter_query, ops_query and logs_query; each other
# one is routed exactly as with the switch off -- which is main's routing (the rung returns None and nothing else moved).
TAKEN = {
    2: ("vMotion현황", "v모션 현황", "브이 모션 현황", "v-motion 현황", "vMotion 현황을 알려줘",
        # Glued (QA round 2 of #1102, P3-A): round 1 took these, the space-token grammar dropped them.
        "vMotion문제있어?", "vMotion상태알려줘", "vMotion 현황알려줘", "vMotion 상태확인", "vMotion상태 어때?",
        "vMotion 현황좀 알려줘", "vMotion이상없어?", "vMotion상태확인부탁드립니다"),
    3: ("vMotion 현황 알려줘", "vMotion 현황 좀 보여주세요", "vMotion 쪽 문제 있나요?", "vMotion 은 괜찮은지 확인해줘",
        "vMotion에 문제가 있어?", "vMotion 이상 없습니까?", "vMotion 문제 있음?", "vMotion 현황 확인해 줘",
        # Polite requests (P3-B).
        "vMotion 현황 알려주세요", "vMotion 상태 확인 부탁", "vMotion 상태 확인 부탁드립니다", "vMotion 상태 체크 부탁해",
        "vMotion 현황 확인 바랍니다", "vMotion 현황 알려줄 수 있어?", "vMotion 현황 알려주실 수 있나요?", "vMotion 현황 공유해줘", "vMotion 현황 보고",
        # An asking ending or a request asks without a question mark (P3-C).
        "vMotion 문제 있나요", "vMotion 현황 알려줄 수 있어", "vMotion 이상 없음?"),
    4: ("vMotion 현황", "vMotion 상태 보여줘", "vMotion 요약해줘", "vMotion 점검해줘", "vMotion 정상이야?"),
    5: ("vMotion 문제 있어?", "vMotion 이슈 있어?", "vMotion 이상 없어?", "vMotion 괜찮아?", "vMotion 문제 없지?",
        "vMotion 상태 괜찮아?", "vMotion 상태 정상이야?"),
    6: ("vMotion 상태 어때?",),
    7: ("지난 24시간 vMotion 현황", "최근 24시간 vMotion 문제 있어?", "하루 동안 vMotion 이상 없어?"),
    9: ("VMware vMotion 현황", "vCenter vMotion 현황", "전체 vMotion 현황", "전체 클러스터 vMotion 상태 어때?",
        "모든 vMotion 문제 있어?"),
    10: ("vMotion status", "any vMotion issues?", "vMotion health", "show me the vMotion summary", "any issues with vMotion?"),
    11: ("VMOTION 현황", "vmotion 문제 있어？", "VMotion 상태 어때?"),
}
KEPT = {
    1: ("vMotion 문제 없게 하려면", "vMotion 말고 HA 현황", "vMotion 빼고 현황", "vMotion 문제 안 생겨?", "vMotion 현황 제외하고 알림",
        # 아니 was 아+니 to the old run of endings (QA round 1 of #1102, P3-1).
        "vMotion 문제 아니야?", "vMotion 정상 아니야?", "vMotion 문제 아니지?", "vMotion 이상 아니요",
        "vMotion 상태 괜찮지 않아?", "vMotion 상태 정상이 아니야"),
    # 해야·이지 were 해+야 and 이+지 (P3-1): an obligation, a copula left alone.
    3: ("vMotion 점검해야 돼?", "vMotion 정리해야 해", "vMotion 문제 이지"),
    2: ("svMotion 현황", "vmotion-test01 현황", "storage vMotion 현황", "vMotion vMotion 현황",
        # Glued, the optional gap adds no word (P3-A): each still has a piece no list holds.
        "vMotion문제아니야?", "vMotion문제있어도돼?", "vMotion상태가이상", "vMotion문제있으면알려줘", "vMotion 점검해야돼?",
        "vMotion 문제있을수있어", "vMotion 문제 있나봐"),
    4: ("vMotion 현황 확인 방법", "vMotion 이력 보여줘", "vMotion 몇 번 했어?", "실패한 vMotion 있어?", "vMotion 실패 원인",
        "vMotion 현황판", "vMotion 현황 공유 방법", "vMotion 현황 보고 싶어"),
    5: ("vMotion 횟수 현황", "vMotion 실패 현황", "vMotion 에러 있어?", "vMotion 오류 있어?", "vMotion 장애 있어?",
        "vMotion 알림 보여줘"),
    6: ("vMotion 설정 상태 어때?", "vMotion 네트워크 상태 보여줘", "vMotion 10회 이상", "vMotion 이후 상태 어때?",
        "vMotion 이후 문제 있어?",
        # 이 the demonstrative (not the particle), 이상 "more than" (not "anything wrong") -- P3-1.
        "이 vMotion 문제 있어?", "하루 이상 vMotion 문제 있어?",
        # Bare 이상 is no head (P3-E): a symptom or "more than", not "anything wrong".
        "vMotion 이상", "vMotion 이상 보여줘", "vMotion 이상 알려줘", "vMotion 문제 있을 수 있어?"),
    7: ("오늘 vMotion 현황", "지난주 vMotion 문제 있어?", "최근 vMotion 현황", "지난 7일 vMotion 현황", "vMotion 문제 있었어?",
        "어젯밤 vMotion 문제 있어?", "last week vMotion status"),
    8: ("ks-mgmt-cl01 vMotion 현황", "esx08 vMotion 문제 있어?", "192.168.10.11 vMotion 현황", "Production 클러스터 vMotion 현황"),
    # The families stay the issues summary's (with two infrastructures it asks which one, test_issues NOT_A_CHOICE).
    9: ("NSX vMotion 현황", "호스트 vMotion 현황", "vSphere vMotion 이슈 정리", "vSphere vMotion 현황", "VCF vMotion 문제 있어?",
        "레거시 vMotion 현황"),
    10: ("vMotion status on host", "how is vMotion configured", "why vMotion issues", "vMotion status yesterday",
         "vMotion status is it", "it is vMotion issue"),
    11: ("VMOTION MTU 현황",),
    12: ("vMotion 현황 그리고 HA 상태", "vMotion 현황 KB", "vMotion 현황 vs DRS", "vMotion 현황 말고 설정 방법"),
    13: ("vMotion 이상해", "vMotion 이 이상하게 느려", "vMotion 다운됐어", "vMotion 안 돼요", "vMotion 계속 문제야 왜",
         # Told, not asked (P3-1): a statement, a guess (있나 + 봐), 이상 as the predicate.
         "vMotion 문제야", "vMotion 문제가 있나 봐", "vMotion에 문제가 있어", "vMotion 상태가 이상",
         # One rule (P3-C): ending in 있어·없어·있음·없음 with no question mark tells, with or without 가/이.
         "vMotion 문제 있어", "vMotion 문제 없음", "vMotion 이상 없음", "vMotion문제없어", "vMotion 문제 없어요"),
    14: ("vMotion 하면 문제 있어?", "만약 vMotion 문제 있으면?", "MTU 1500 이면 vMotion 문제 있어?",
         # A permission or a condition (있어+도, 있어+야) -- P3-1.
         "vMotion 문제 있어도 돼?", "vMotion 문제 없어도 돼?", "vMotion 문제 있어야 정상이야?"),
}


class TestTheSentences(unittest.TestCase):
    def test_taken_from_the_query_tools_and_logs_query(self):
        for row, qs in TAKEN.items():
            for q in qs:
                for tool in TOOLS:
                    with self.subTest(row=row, q=q, tool=tool), env():
                        self.assertEqual(pre_route(tool, q, {}, None, MOUNTED), ROUTE)
                with self.subTest(row=row, q=q, tool="nsx_query"), env():
                    self.assertNotEqual(pre_route("nsx_query", q, {}, None, MOUNTED), ROUTE)

    def test_kept_as_main_routes_them(self):
        for row, qs in KEPT.items():
            for q in qs:
                for tool in TOOLS + ("nsx_query",):
                    with self.subTest(row=row, q=q, tool=tool):
                        with env():
                            on = pre_route(tool, q, {}, None, MOUNTED)
                        with env(BRCM_VMOTION_SUMMARY="off"):
                            off = pre_route(tool, q, {}, None, MOUNTED)
                        self.assertEqual(on, off)
                        self.assertNotIn(vmotionsum.ROUTE, [t for t, _ in on])

    def test_a_name_beside_the_sentence_is_an_objects_question(self):
        for name in ("ks-mgmt-cl01", "esx08", "vMotion"):
            with self.subTest(name=name), env():
                self.assertNotIn(vmotionsum.ROUTE, [t for t, _ in pre_route("ops_query", "vMotion 현황", {"name": name},
                                                                                None, MOUNTED)])

    def test_only_with_vcenter_and_operations_both_mounted(self):
        for mounted in ({"vcenter_query", "logs_query"}, {"ops_query", "logs_query"}):
            for tool in sorted(mounted):
                with self.subTest(mounted=sorted(mounted), tool=tool), env():
                    self.assertNotIn(vmotionsum.ROUTE, [t for t, _ in pre_route(tool, "vMotion 현황", {}, None, mounted)])

    def test_the_switch(self):
        for q in ("vMotion 현황", "vMotion 문제 있어?"):
            with self.subTest(q=q), env(BRCM_VMOTION_SUMMARY="off"):
                self.assertNotIn(vmotionsum.ROUTE, [t for t, _ in pre_route("vcenter_query", q, {}, None, MOUNTED)])
        # "vMotion 문제 있어?" was the whole fleet's issues summary on main; switched off it is that again.
        with env(BRCM_VMOTION_SUMMARY="off"):
            self.assertEqual(pre_route("ops_query", "vMotion 문제 있어?", {}, None, MOUNTED)[0][0], "issues")

    def test_widened_lists_would_take_what_must_stay(self):
        # The allow list, widened three ways, takes kept sentences -- so the kept rows above test the list, not luck.
        with env(), mock.patch.object(vmotionsum, "_KO_SENTENCE", re.compile(r".*")):
            self.assertTrue(vmotionsum.asks("vMotion 현황 확인 방법"))
        with env(), mock.patch.object(vmotionsum, "_PERIOD_OK", re.compile(r"지난|최근|오늘")):
            self.assertTrue(vmotionsum.asks("최근 vMotion 현황") or vmotionsum.asks("오늘 vMotion 현황"))
        with env(), mock.patch.object(vmotionsum, "_TOLD", re.compile(r"(?!)")):
            self.assertTrue(vmotionsum.asks("vMotion에 문제가 있어"))

    def test_the_old_run_of_endings_took_negations_and_conditions(self):
        # The grammar before QA round 1 of #1102 (a head stem, then any run of endings) takes P3-1's sentences: the kept rows
        # above fail on it, which is what they are for.
        endings = (r"은|는|이|가|을|를|의|에|에서|도|좀|요|야|이야|인가|인지|이지|아|나|니|지|해|있어|있나|없어|없지|돼|봐")
        old = re.compile(rf"(?:현황|상태|문제|이상|정상|점검|정리)?(?:{endings})*")
        for q in ("vMotion 문제 아니야?", "vMotion 문제 있어도 돼?", "vMotion 점검해야 돼?", "vMotion 문제가 있나 봐"):
            with self.subTest(q=q):
                tokens = [t for t in vmotionsum._tokens(q) if t != vmotionsum._V]
                self.assertTrue(all(old.fullmatch(t) for t in tokens), tokens)
                self.assertFalse(vmotionsum.asks(q))


# ------------------------------------------------------------------ the answer, through the middleware
FIRST = ("지난 24시간 vMotion 8회(DRS 2회) · 실패한 마이그레이션 작업 2건 — 횟수는 Operations, 실패 작업은 vCenter 작업 기록"
         "(서로 더하지 않음). "
         "네트워크: vMotion 알림 진행 중 2건(Operations), MTU 가 다른 vMotion 어댑터 있음(vCenter).")


CHIPS = ["vMotion 실패 해결 방법", "ks-mgmt-cl01 vMotion VMkernel MTU 보여줘", "ks-mgmt-cl01 vMotion 추이"]


class TestTheAnswer(unittest.TestCase):
    def test_the_admins_sentence_and_every_part(self):
        with env():
            lab = Lab()
            out = lab.ask("vcenter_query", "vMotion 현황")
        self.assertEqual(first_line(out), FIRST)
        reply = out["reply"]
        self.assertEqual(out["used"]["source"], "gateway-vmotion-summary")
        self.assertEqual(out["used"]["read"], {"ops_alerts": "ok", "ops_counts": "ok", "vcenter_failed": "ok", "vcenter_vmk": "ok"})
        # ① Operations' own line and its cluster table.
        self.assertIn("클러스터 2개 vMotion 합계 8회(그중 DRS 2회) -- 요청한 기간", reply)
        self.assertIn("| ks-mgmt-cl01 | 4회 | 1회 | 0회(이 기간에 vMotion 실패 없음) |", reply)
        # Operations' "0회(… 실패 없음)" and vCenter's 2 failed tasks a few lines apart: the line between them says why they
        # differ, under ① and before ② (QA round 1 of #1102, P2-1) -- and the first line never says "실패 2건" bare.
        one, two = reply.index("### ① "), reply.index("### ② ")
        self.assertIn(vmotionsum.TWO_COUNTS, reply[one:two])
        self.assertIn("KB 446712", vmotionsum.TWO_COUNTS)
        self.assertNotIn("· 실패 2건", reply)
        # ② vCenter's failed migrations: its line and its rows (the snapshot is no migration).
        self.assertIn("지난 24시간 실패한 vMotion·마이그레이션 작업 2건(VM 2대)", reply)
        self.assertIn("| bvx-testvm00 | 호스트 이동(VirtualMachine.migrate) |", reply)
        self.assertIn("| bvx-testvm01 | 재배치(VirtualMachine.relocate) |", reply)
        self.assertNotIn("ks-llmtest3win |", reply)
        # ③ the vMotion alerts that are active (not the resolved one, not the others) and the VMkernel head line.
        self.assertIn(f"| {PING} | CRITICAL | ks-mgmt-cl01 | 1 |", reply)
        self.assertIn(f"| {MTU} | CRITICAL | ks-mgmt-cl01 | 1 |", reply)
        self.assertNotIn("Basic (unicast)", reply)
        self.assertNotIn("redundant uplinks", reply)
        self.assertIn("같은 포트그룹의 다른 호스트와 다른 MTU: esx11 vmk1 1500", reply)
        self.assertNotIn("④", reply)                              # no legacy vCenter here
        # Each product asked its own route's sentence, Operations' count last; nothing else asked.
        self.assertEqual(lab.asked("ops_query"), [vmotionsum.OPS_ALERT_REQUEST, vmotionsum.OPS_COUNT_REQUEST])
        # (The model's own call is answered by the merge: vCenter never sees "vMotion 현황".)
        self.assertEqual(lab.asked("vcenter_query"), [vmotionsum.VC_FAILED_REQUEST, vmotionsum.VC_VMK_REQUEST])
        self.assertEqual(lab.asked("logs_query") + lab.asked("nsx_query"), [])
        # Chips: the newest failure's fix (vCenter's own chip for a vMotion-network error), the alert's VMkernel table, one
        # cluster's trend.
        self.assertEqual(out["next"], CHIPS)
        self.assertLessEqual(wire_len(out), 2800)

    def test_the_same_from_every_tool(self):
        with env():
            outs = [Lab().ask(tool, "vMotion 문제 있어?") for tool in TOOLS]
        for out in outs:
            out["reply"] = re.sub(r"요청한 기간 [^,]*,", "", out["reply"])
        self.assertEqual(outs[0], outs[1])
        self.assertEqual(outs[0], outs[2])
        self.assertEqual(first_line(outs[0]), FIRST)

    def test_the_chips_are_answered_by_the_products(self):
        # Each chip asked as the model would (from the tool of its product) is that product's own answer, not no_match. The
        # fix chip is a document question (no KB in this lab): it is vCenter's own chip under the same failed-task table.
        with env():
            out = Lab().ask("vcenter_query", "vMotion 현황")
            for chip in out["next"]:
                with self.subTest(chip=chip):
                    if "해결" in chip:
                        own = Lab().ask("vcenter_query", vmotionsum.VC_FAILED_REQUEST)
                        self.assertEqual(own["next"][0], chip)
                        continue
                    tool = "ops_query" if "추이" in chip else "vcenter_query"
                    got = Lab().ask(tool, chip)
                    self.assertNotEqual(got.get("error"), "no_match", str(got)[:200])
                    self.assertTrue(got.get("ok"), str(got)[:200])

    def test_nothing_failed_and_no_alert(self):
        with env():
            lab = Lab(alerts=[a for a in ALERTS if "vMotion" not in a[0]])

            async def none(hours):
                return []
            lab.vc_svc.vim.collect_failed_tasks = none
            out = lab.ask("ops_query", "vMotion 현황")
        self.assertTrue(first_line(out).startswith("지난 24시간 vMotion 8회(DRS 2회) · 실패한 마이그레이션 작업 0건 — "),
                        first_line(out))
        self.assertIn("vMotion 알림 진행 중 0건(Operations)", first_line(out))
        self.assertIn("이름에 vMotion 이 든 진행 중 알림 0건", out["reply"])
        self.assertNotIn("해결", " ".join(out["next"]))
        self.assertIn("ks-mgmt-cl01 vMotion 추이", out["next"])


    def test_no_vmotion_in_the_period_is_one_bracket(self):
        # 159 (run 49947783652, 8fee128): "vMotion 0회(이 기간에 vMotion 없음)(DRS 0회) · 실패 0건" -- Operations' own note and the
        # DRS bracket side by side. One bracket, Operations' words unchanged.
        with env():
            lab = Lab(ops_zero=True)

            async def none(hours):
                return []
            lab.vc_svc.vim.collect_failed_tasks = none
            out = lab.ask("ops_query", "vMotion 현황")
        self.assertTrue(first_line(out).startswith(
            "지난 24시간 vMotion 0회(DRS 0회, 이 기간에 vMotion 없음) · 실패한 마이그레이션 작업 0건 — 횟수는 Operations, "), first_line(out))
        self.assertNotIn(")(", first_line(out))

    def test_operations_notes_fold_into_one_bracket(self):
        cases = {("0회(이 기간에 vMotion 없음)", "0회"): "vMotion 0회(DRS 0회, 이 기간에 vMotion 없음)",
                 ("읽은 3칸에서 0회(없는 칸은 모름)", "0회"): "vMotion 읽은 3칸에서 0회(DRS 0회, 없는 칸은 모름)",
                 ("확인 못 함(not read)", "확인 못 함"): "vMotion 확인 못 함(DRS 확인 못 함, not read)",
                 ("8회", "2회"): "vMotion 8회(DRS 2회)",
                 ("8회 이상", "2회 이상, 일부 확인 못 함"): "vMotion 8회 이상(DRS 2회 이상, 일부 확인 못 함)"}
        for (total, drs), want in cases.items():
            with self.subTest(total=total):
                line = vmotionsum.first_sentence({"total": total, "drs": drs}, {"count": 0}, {"error": "x"}, {"error": "x"})
                self.assertTrue(line.startswith(f"지난 24시간 {want} · "), line)
                self.assertNotIn(")(", line)


class TestAProductThatIsNotRead(unittest.TestCase):
    def test_operations_down_is_not_zero(self):
        with env():
            out = Lab(ops_fail=("alerts", "stats")).ask("vcenter_query", "vMotion 현황")
        line = first_line(out)
        self.assertTrue(line.startswith("지난 24시간 vMotion 횟수 확인 못 함(Operations 읽지 못함) · 실패한 마이그레이션 작업 2건"),
                        line)
        self.assertNotIn(vmotionsum.TWO_COUNTS, out["reply"])     # one count only: nothing to read against
        self.assertNotIn("0회", line)
        self.assertIn("### ① 횟수 — Operations\n확인 못 함 — ", out["reply"])
        self.assertIn("0회라는 뜻이 아닙니다", out["reply"])
        self.assertIn("Operations 알림: 확인 못 함 — ", out["reply"])
        # Operations' refusal already ends in a stop and says "0회라는 뜻이 아닙니다": one stop, the sentence once (P3-D).
        one = out["reply"][out["reply"].index("### ① "):out["reply"].index("### ② ")]
        self.assertEqual(one.count("0회라는 뜻이 아닙니다"), 1, one)
        self.assertNotIn("..", out["reply"])

    def test_vcenter_down_is_not_none(self):
        with env():
            out = Lab(vc="down").ask("ops_query", "vMotion 현황")
        line = first_line(out)
        self.assertIn("실패 작업 확인 못 함(vCenter 읽지 못함)", line)
        self.assertNotIn("실패 0건", line)
        self.assertIn("실패가 없었다는 뜻이 아닙니다", out["reply"])
        self.assertNotIn(vmotionsum.TWO_COUNTS, out["reply"])
        self.assertIn("vCenter VMkernel: 확인 못 함", out["reply"])
        self.assertEqual(out["used"]["read"]["vcenter_failed"], "failed")
        self.assertIn(vmotionsum.VC_FAILED_REQUEST, out["next"])

    def test_vcenter_not_asked_has_no_two_counts_line(self):
        # Where vCenter is not asked (its memory not read from the ledger) there is one count only: the line that says why
        # the two differ would stand beside "확인 안 함" with nothing to differ from (QA round 2 of #1102, P3-E).
        ops = {"head": "클러스터 2개 vMotion 합계 8회(그중 DRS 2회) -- 요청한 기간", "total": "8회", "drs": "2회",
               "table": [], "next": []}
        for detail in (3, 2, 1, 0, -1):
            with self.subTest(detail=detail):
                reply = vmotionsum.compose(ops, {"not_asked": True}, {"active": 0, "rows": []}, {"not_asked": True},
                                           [], [], detail)
                self.assertIn("실패 작업 확인 안 함", reply)
                self.assertNotIn(vmotionsum.TWO_COUNTS, reply)
                self.assertNotIn("KB 446712", reply)

    def test_a_refusal_is_said_with_one_stop_and_its_meaning_once(self):
        # P3-D: Operations' own words end in a stop and may already carry the meaning line.
        said = "Operations 가 이 값을 돌려주지 않음(x): … 0회라는 뜻이 아닙니다. 잠시 뒤 다시 물어보거나 확인하세요."
        self.assertEqual(vmotionsum._not_read(said, "0회라는 뜻이 아닙니다."), f"확인 못 함 — {said}")
        self.assertEqual(vmotionsum._not_read("vCenter 가 응답하지 않음", "실패가 없었다는 뜻이 아닙니다."),
                         "확인 못 함 — vCenter 가 응답하지 않음. 실패가 없었다는 뜻이 아닙니다.")
        self.assertEqual(vmotionsum._not_read("끝에 점.. "), "확인 못 함 — 끝에 점.")

    # Two questions to each product, and less time in all than two calls may take. The bound is a second over it, for a runner that
    # stalls between the calls: with no budget, one hung product alone would be waited for two calls long, 6 s.
    CALL, BUDGET, BOUND = 3.0, 4.5, 5.5

    def held(self, **how):
        with env(), mock.patch.object(TI.incident, "CALL_TIMEOUT", self.CALL), mock.patch.object(TI.incident, "TOTAL_BUDGET", self.BUDGET), waits() as waited:
            out = Lab(**how).ask("ops_query", "vMotion 현황")
        self.assertLess(waited.span, self.BOUND)
        return out, waited

    def test_two_hung_products_cost_one_budget_not_two(self):
        out, waited = self.held(vc="hang", ops="hang")
        self.assertEqual(len(waited), 4)
        self.assertEqual({out["used"]["read"][key] for key in ("vcenter_failed", "vcenter_vmk", "ops_alerts", "ops_counts")}, {"timeout"})

    def test_a_hung_vcenter_is_held_to_the_time_and_operations_still_answers(self):
        out, _ = self.held(vc="hang")
        self.assertIn("제때 답하지 않아 읽지 못함", out["reply"])
        self.assertIn("vMotion 8회(DRS 2회)", first_line(out))
        self.assertEqual(out["used"]["read"]["vcenter_failed"], "timeout")


class TestReaders(unittest.TestCase):
    def test_vcenters_refusal_is_said_with_its_words(self):
        vim_off = {"error": "vim_unavailable", "headline": "작업 이력은 vSphere SDK 경로로만 읽을 수 있는데, 이 서버에서 꺼져 있습니다."}
        got = vmotionsum.read_vc_failed(vim_off)
        self.assertIn("vim_unavailable", got["error"])
        self.assertIn("꺼져 있습니다", got["error"])
        self.assertIn("error", vmotionsum.read_vc_failed({"ok": True, "reply": "VM 188대"}))
        self.assertIn("error", vmotionsum.read_vc_failed(None))

    def test_operations_words_are_kept(self):
        head = ("클러스터 3개 vMotion 합계 8회 이상 -- 1개 클러스터는 확인 못 함(not read)(그중 DRS 2회 이상, 일부 확인 못 함) -- "
                "요청한 기간 12-16 13:00 ~ 12-17 13:00 KST, 출처 …")
        got = vmotionsum.read_ops_counts({"ok": True, "reply": head})
        self.assertEqual(got["total"], "8회 이상")
        self.assertEqual(got["drs"], "2회 이상, 일부 확인 못 함")
        got = vmotionsum.read_ops_counts({"ok": True, "reply": "클러스터 2개 vMotion 합계 확인 못 함(not read)(그중 DRS 확인 못 함) -- 요청한 기간"})
        self.assertEqual((got["total"], got["drs"]), ("확인 못 함(not read)", "확인 못 함"))
        self.assertIn("error", vmotionsum.read_ops_counts({"error": "no_match", "suggested_reply": "모르는 질문"}))

    def test_operations_alerts_none_active(self):
        got = vmotionsum.read_ops_alerts({"ok": True, "reply": "지금 진행 중(ACTIVE now) 알람 이름에 'vmotion' 포함된 알람 0건입니다."})
        self.assertEqual(got, {"active": 0, "rows": []})


class TestTheCap(unittest.TestCase):
    def test_every_cap_keeps_the_first_sentence(self):
        for limit in (600, 1000, 1500, 2800):
            with self.subTest(limit=limit), env(BRCM_VMOTION_SUMMARY_CHARS=str(limit)):
                out = Lab().ask("vcenter_query", "vMotion 현황")
                self.assertLessEqual(wire_len(out), limit)
                self.assertEqual(first_line(out), FIRST)
                # The two counts' line stays with the first one, the 600 cap included (P2-1).
                self.assertIn(vmotionsum.TWO_COUNTS, out["reply"])
                # The answer's own chips at every cap -- not the generic starting questions an answer without any gets.
                self.assertEqual(out["next"], CHIPS)
        with env(BRCM_VMOTION_SUMMARY_CHARS="2800"):
            full = Lab().ask("vcenter_query", "vMotion 현황")
        with env(BRCM_VMOTION_SUMMARY_CHARS="1000"):
            small = Lab().ask("vcenter_query", "vMotion 현황")
        self.assertGreater(len(full["reply"]), len(small["reply"]))

    def test_a_long_failure_table_says_how_many_are_not_shown(self):
        rows = [{"time": f"2026-11-21 0{i % 10}:00 KST", "vm": f"vm-{i:02d}", "kind": "호스트 이동(VirtualMachine.migrate)",
                 "error": "The vMotion failed because the destination host did not receive data " * 2} for i in range(9)]
        failed = {"count": 40, "head": "지난 24시간 실패한 vMotion·마이그레이션 작업 40건(VM 40대) — …", "rows": rows, "next": []}
        text = vmotionsum.compose({"error": "x"}, failed, {"error": "x"}, {"error": "x"}, [], [], 2)
        self.assertIn(f"(표에 없는 실패 37건 — 전체는 \"{vmotionsum.VC_FAILED_REQUEST}\")", text)
        self.assertEqual(text.count("| vm-"), 3)


# ------------------------------------------------------------------ vCenter's memory (#1092, #1101)
FOLLOW_SETTINGS = (("", {}, True), ("read", {}, True), ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "all"}, True),
                   ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "nsx.doc,nsx.rest"}, True),
                   ("off", {}, False), ("shadow", {}, False), ("on", {}, False),
                   ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc"}, False),
                   ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "rest,fleet,object,notes,question"}, False),     # no doc
                   ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,fleet,object,notes,question"}, False),      # no rest
                   ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,object,notes,question"}, False),       # no fleet
                   ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,fleet,notes,question"}, False),        # no object
                   ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,fleet,object,question"}, False),       # no notes
                   ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,fleet,object,notes"}, False))          # no question


def full_seed():
    """Every field of vCenter's follow with a value that is not its default: a question that empties a field is seen as well
    as one that sets it (#1101 QA r1 P2-1)."""
    return {"name": "seed-vm", "collection": "/api/vcenter/vm", "identifier": "vm-1", "last_list": "list_vms",
            "said": ["seed-note"], "sent_chars": 1234, "turns": 3, "last_kb": "kb-1", "last_was_kb": True,
            "kb_page": {"kb": "kb-1", "section": 1, "offset": 10}, "last_fleet": "vms", "fleet_shown": 15,
            "fleet_request": "VM 목록 보여줘", "fleet_args": {"top": 15}, "rest_page": {"op_id": "list_vms", "shown": 15},
            "no_more_hint": "seed hint", "last_question": "seed question", "question_at": time.time(),
            "solution_reply": "seed fix", "why_reply": "seed why"}


def written_groups(svc, requests):
    """The groups of vCenter's memory each request changes from full_seed, asked in a box that reads every group."""
    import dataclasses
    from vcenter_mcp.turn_memory import CONTEXT_BOX, ContextBox, SHADOW_GROUPS
    written = set()
    for lean in (True, False):
        svc.config = dataclasses.replace(svc.config, lean_tools=lean, session_warn_chars=0 if lean else 100000)
        for request in requests:
            seed = full_seed()

            async def go():
                box = ContextBox(seed={"": {"ts": time.time(), "slot": dict(seed)}}, read=tuple(SHADOW_GROUPS))
                token = CONTEXT_BOX.set(box)
                try:
                    await svc.query(request=request, limit=15)
                finally:
                    CONTEXT_BOX.reset(token)
                return box.out.get("", {})
            out = asyncio.run(go())
            changed = {f for f, v in seed.items() if f in out and out[f] != v}
            written |= {g for g, fields in SHADOW_GROUPS.items() if changed & set(fields)}
    return written


class TestVcentersMemory(unittest.TestCase):
    def test_the_questions_write_vcenters_memory_so_the_gate_is_every_group(self):
        from vcenter_mcp.turn_memory import SHADOW_GROUPS
        written = written_groups(VC_DEMO.build(2800), [vmotionsum.VC_FAILED_REQUEST, vmotionsum.VC_VMK_REQUEST])
        self.assertTrue(written)                                  # they do write: asked bare, the user's memory would move
        self.assertLessEqual(written, set(ledger.READ_GROUPS_BUILT))
        self.assertEqual(set(ledger.READ_GROUPS_BUILT), set(SHADOW_GROUPS))

    def test_vcenter_is_asked_only_where_its_memory_is_read_from_the_ledger(self):
        for mode, more, asked in FOLLOW_SETTINGS:
            with self.subTest(mode=mode, **more), env(BRCM_LEDGER_FOLLOW=mode, **more):
                self.assertEqual(vmotionsum.vcenter_may_be_asked(), asked)
                lab = Lab()
                out = lab.ask("ops_query", "vMotion 현황")
                self.assertEqual(lab.asked("vcenter_query") != [], asked)
                if asked:
                    self.assertEqual(first_line(out), FIRST)
                else:
                    self.assertIn("실패 작업 확인 안 함(vCenter 에 묻지 않음)", first_line(out))
                    self.assertIn(vmotionsum.NOT_ASKED, out["reply"])
                    self.assertIn(vmotionsum.VC_FAILED_REQUEST, out["next"])
                    self.assertNotIn("MTU 가 다른", first_line(out))
                    self.assertEqual(out["used"]["read"]["vcenter_failed"], "skipped")

    def test_what_follows_is_what_followed_the_answer_before_it(self):
        # After the summary the user's vCenter memory is what it was before it: a "해결 방법" does not follow the failed-task
        # question, "나머지"·"다음 페이지" go on with the list the user saw before, never the hidden reads -- in every setting.
        V = lambda q: ("vcenter_query", q)  # noqa: E731
        ASK = ("ops_query", "vMotion 현황")
        flows = {"a fix right after": [V("해결 방법 알려줘")],
                 "why right after": [V("왜 실패했어?")],
                 "a list before, then the rest": [V("VM 목록 보여줘"), V("나머지 보여줘")],
                 "a list before, then the next page": [V("VM 목록 보여줘"), V("다음 페이지")],
                 "the rest right after": [V("나머지 보여줘")]}
        for name, flow in flows.items():
            for mode, more, _ in FOLLOW_SETTINGS:
                with self.subTest(name, mode=mode, **more), env(BRCM_LEDGER_FOLLOW=mode, **more):
                    with_it = Lab()
                    got = [with_it.ask(t, q) for t, q in flow[:-1]] + [with_it.ask(*ASK)] + [with_it.ask(*flow[-1])]
                    without = Lab()
                    want = [without.ask(t, q) for t, q in flow]
                    self.assertEqual(got[-1], want[-1])
                    for hidden in ("bvx-testvm00", "vmk1", "VMkernel", "VirtualMachine.migrate", "destination host"):
                        self.assertNotIn(hidden, json.dumps(got[-1], ensure_ascii=False))

    def test_operations_rest_after_the_summary_is_no_hidden_page(self):
        many = ALERTS + [(f"vMotion test alert {i}", "WARNING", "c2", "ACTIVE", -i * HOUR) for i in range(1, 30)]
        with env(BRCM_VMOTION_SUMMARY_CHARS="1000"):
            lab = Lab(alerts=many, cap=1000)
            lab.ask("ops_query", "vMotion 현황")
            rest = lab.ask("ops_query", "나머지 보여줘")
        self.assertNotIn("vMotion test alert", json.dumps(rest, ensure_ascii=False))

    def test_an_operations_list_before_the_summary_is_not_continued(self):
        # QA round 1 of #1102, P3-2 -- today's behaviour, pinned. The summary's Operations questions clear Operations' page
        # memory, the user's alert list with it, and Turn.last_product = None. W-779: the last answer the user saw is the
        # summary, which has nothing to continue; off and main went on with the list (vmotionsum's module note).
        many = ALERTS + [(f"Seed alert {i}", "WARNING", "c2", "ACTIVE", -i * HOUR) for i in range(1, 40)]
        for mode in ("", "off"):
            for src in ("vcenter_query", "ops_query"):
                with self.subTest(mode=mode, summary_from=src), env(BRCM_LEDGER_FOLLOW=mode, BRCM_VMOTION_SUMMARY_CHARS="1500"):
                    alone = Lab(alerts=many, cap=1500)
                    alone.ask(src, "vMotion 현황")
                    want = alone.ask("vcenter_query", "나머지 보여줘")
                    def listed_then_summary():
                        lab = Lab(alerts=many, cap=1500)
                        seen = lab.ask("ops_query", "알림 보여줘")
                        self.assertIn("'나머지 보여줘' 로", seen["reply"])      # the list promised more
                        lab.ask(src, "vMotion 현황")
                        return lab
                    # From another tool: what "나머지" says after the summary alone -- not the Operations list (with
                    # last_product left as "ops" it was the list's next page).
                    self.assertEqual(listed_then_summary().ask("vcenter_query", "나머지 보여줘"), want)
                    # From ops_query: Operations has no page left; the gateway's own record of the levels the list promised
                    # (Turn.ops_next, _resume_ops) asks the next one by name. Never a page of the summary's hidden questions.
                    lab = listed_then_summary()
                    got = lab.ask("ops_query", "나머지 보여줘")
                    self.assertEqual(lab.asked("ops_query")[-2:], ["나머지 보여줘", "IMMEDIATE 알림 보여줘"])
                    self.assertNotIn("이어서(continued)", got["reply"])
                    for hidden in ("vMotion 합계", PING, MTU):
                        self.assertNotIn(hidden, got["reply"])

    def test_legacy_copies_are_not_asked_where_vcenter_is_not(self):
        # The legacy copies write vCenter's memory as the mounted one does: asked under off/shadow/on they would leave the
        # failed-task question for "해결 방법" (QA round 1 of #1102, P3-3 -- the guard in run()'s legacy loop).
        class Target:
            def __init__(self, host):
                self.domain = mock.Mock(key=host, vcenter=mock.Mock(host=host))
                self.servers = {"vcenter": object()}
        asked = []

        async def call(tool, args):
            asked.append((tool, args))
            return {"error": "no_match"}

        def copy_call(server, vcenter, target):
            async def via(tool, args):
                asked.append(("legacy", vcenter.host, args))
                return {"ok": True, "reply": "지난 24시간 실패한 vMotion·마이그레이션 작업 없음"}
            return via
        for mode, more, may in FOLLOW_SETTINGS:
            with self.subTest(mode=mode, **more), env(BRCM_LEDGER_FOLLOW=mode, **more), \
                    mock.patch("brcm_mcp.infra._copy_call", copy_call):
                asked.clear()
                out = asyncio.run(vmotionsum.run({"vcenter": True, "ops": True}, call, legacy=[Target("ks-vcs7")]))
                legacy = [a for a in asked if a[0] == "legacy"]
                self.assertEqual(bool(legacy), may)
                if not may:
                    self.assertIn(f"- ks-vcs7: 확인 안 함 — {vmotionsum.NOT_ASKED}.", out["reply"])


# ------------------------------------------------------------------ legacy vCenters (targets.py)
class TestATurnMadeWhileTheLedgerRested(unittest.TestCase):
    # A conversation's Turn made in the minute the ledger's file rests (Turn.unread, #1093) reads no group from the ledger
    # (#1104, QA r1 F-3 of #1093): vCenter answers from its own slot, as with the follow off, and the summary's questions
    # to vCenter would stay there -- "VM 목록 → vMotion 현황 → 다음 페이지" went on with them (NSX's stand-in here), not with
    # the list the user saw. So vCenter is not asked in that minute, as where the follow is off; the gate of #1101's lookups.
    def ask_flow(self, rest, resting):
        def turns_of(lab):
            return next(m for m in lab.parent.middleware if hasattr(m, "_turns"))
        path = os.path.join(__import__("tempfile").mkdtemp(), "ledger.db")
        with env(BRCM_LEDGER="on", BRCM_LEDGER_PATH=path):
            ledger.reset()
            try:
                lab = Lab()
                outs = [lab.ask("vcenter_query", "VM 목록 보여줘")]
                if resting:
                    turns_of(lab)._turns.clear()
                    ledger.get().failed("write", RuntimeError("the lab's"))
                outs.append(lab.ask("vcenter_query", "vMotion 현황"))
                outs.append(lab.ask("vcenter_query", rest))
                return outs, lab.asked("vcenter_query")
            finally:
                ledger.reset()

    def test_vcenter_is_not_asked_in_that_minute_and_the_list_goes_on(self):
        for rest in ("다음 페이지", "나머지 보여줘", "나머지 VM 보여줘"):
            for resting in (False, True):
                with self.subTest(rest=rest, resting=resting):
                    outs, asked = self.ask_flow(rest, resting)
                    hidden = [q for q in asked if q in (vmotionsum.VC_FAILED_REQUEST, vmotionsum.VC_VMK_REQUEST)]
                    self.assertEqual(len(hidden), 0 if resting else 2)
                    self.assertEqual("확인 안 함" in first_line(outs[1]), resting)
                    self.assertIn("16~30번째", str(outs[2].get("headline")))


class TestLegacyVcenters(unittest.TestCase):
    def test_a_legacy_vcenters_failed_tasks_only(self):
        import test_legacy_targets as TL
        saved = {k: os.environ.get(k) for k in TL.ENV}
        TL.Base.setUp(self)
        try:
            with env():
                lab = TL.Lab()
                out = lab.ask("vcenter_query", "vMotion 현황")
        finally:
            TL.Base.tearDown(self)
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        reply = out["reply"]
        self.assertEqual(out["used"]["source"], "gateway-vmotion-summary", reply[:200])
        self.assertIn("### ④ 레거시 vCenter — 실패 작업만", reply)
        for host in ("ks-vcs7.rainbow.lab", "ks-vcs8.rainbow.lab"):
            self.assertIn(f"- {host}: 지난 24시간 실패한 vMotion·마이그레이션 작업 2건", reply)
        self.assertEqual([c[0] for c in lab.vc7.calls if "[vm-topology" not in c[0]], [vmotionsum.VC_FAILED_REQUEST])
        # Operations here is a stand-in that knows no vMotion: said as not read, not as 0.
        self.assertIn("vMotion 횟수 확인 못 함(Operations 읽지 못함)", first_line(out))

    def test_legacy_past_the_limit_is_named_not_asked(self):
        text = vmotionsum._legacy_part([], ["ks-vcs10.rainbow.lab"])
        self.assertIn(f"묻지 않음(한 답에 {vmotionsum.LEGACY_MAX}개까지): ks-vcs10.rainbow.lab", text)


if __name__ == "__main__":
    unittest.main()
