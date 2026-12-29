"""One cause question, three products: vCenter's state and alarms, Operations' alerts, the logs,
merged in the gateway (incident.py; 159 chat 2026-10-26).

"esx11 응답없음 에러 관련 원인 분석해봐" reached logs_incident alone: the Operations alert
"Host has lost connection to vCenter Server" and six remote-syslog failures, while vpxa had
lost vCenter. The admin's rule: read the logs, the alerts and vCenter's state, and answer from
all of them in one reply. The real products answer here -- vcenter_mcp's ToolService on the
demo SDK shapes (servers/vcenter-mcp/tests/demo_dryrun.py, esx11 set to notResponding),
product_mcp's on the fix-1026 Operations fake (servers/vcf-ops-mcp/tests/test_fix1026.py) and
logs_mcp's on the logs tests' store -- mounted as plain tools behind the gateway's middleware,
so the sentences the gateway sends each product are the ones their routing really answers.
Tests may import product code; gateway src does not.
"""
from __future__ import annotations

import asyncio
import dataclasses
import importlib.util
import json
import os
import re
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first (#659 G-33, R677-2)
from _caches import forget_tool_caches  # noqa: E402 - fastmcp's tool caches kept every lab built (#1118)
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
VC_TESTS = os.path.join(ROOT, "servers", "vcenter-mcp", "tests")
OPS_TESTS = os.path.join(ROOT, "servers", "vcf-ops-mcp", "tests")
LOGS_TESTS = os.path.join(ROOT, "servers", "vcf-logs-mcp", "tests")
for p in (os.path.join(ROOT, "gateway", "src"), os.path.join(ROOT, "servers", "vcenter-mcp", "src"),
          os.path.join(ROOT, "servers", "vcf-ops-mcp", "src"), os.path.join(ROOT, "servers", "vcf-logs-mcp", "src")):
    if p not in sys.path:
        sys.path.insert(0, p)
# vCenter's test helpers (demo_dryrun) are found by name, so their directory goes LAST: at the front, a gateway test
# module read after this one by the same name was vCenter's (test_vm_topology, BACKLOG #104).
if VC_TESTS not in sys.path:
    sys.path.append(VC_TESTS)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


import demo_dryrun as VC_DEMO                                                      # noqa: E402
OPS_T = _load("ops_test_fix1026", os.path.join(OPS_TESTS, "test_fix1026.py"))
TL = _load("logs_test_logs", os.path.join(LOGS_TESTS, "test_logs.py"))

from brcm_mcp import incident                                                      # noqa: E402
from brcm_mcp.handover import incident_target, make_middleware, pre_route         # noqa: E402

MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query"}
ESX11 = "esx11.rainbow.lab"


class NotRespondingVim(VC_DEMO.Vim):
    """The demo vCenter with esx11 not responding (its host table says 응답 없음)."""

    async def collect_host_info(self):
        raw = await super().collect_host_info()
        for r in raw["hosts"]:
            if r["name"] == ESX11:
                r["runtime.connectionState"] = "notResponding"
                r["summary.quickStats"] = None           # a host that is not responding reports no usage
        return raw


OPS_OBJECTS = dict(OPS_T.OBJECTS, h11=(ESX11, "HostSystem"))
# esx11's lost connection, with a lesser alert under it and esx08's own alerts beside.
OPS_ALERTS = [("Host has lost connection to vCenter Server", "CRITICAL", "h11", "ACTIVE", OPS_T._ms(15, 9)),
              ("Host has lost redundant uplinks", "IMMEDIATE", "h11", "ACTIVE", OPS_T._ms(15, 9)),
              ("Host NTP is not synchronised", "WARNING", "h11", "ACTIVE", OPS_T._ms(14, 9))] + OPS_T.ALERTS


class OpsFake(OPS_T.Fake):
    def __init__(self, alerts=None, **kw):
        super().__init__(objects=OPS_OBJECTS, **kw)
        self.alerts = OPS_ALERTS if alerts is None else alerts

    async def send(self, prepared):
        # The module's alert list is what Fake.send reads; swap it for this lab's.
        with mock.patch.object(OPS_T, "ALERTS", self.alerts):
            return await super().send(prepared)


def logs_client():
    """The logs store with esx11's vpxa line among six remote-syslog failures, and the Operations
    alert the incident finds."""
    line, MIN = TL.line, TL.MIN
    lines = list(TL.LINES)
    lines += [line(ESX11, "vobd: [esx.problem.vmsyslogd.remote.failure] Remote logging host SSL://ks-logs:1514 "
                          "has become unreachable", 30 - k * 3) for k in range(6)]
    lines += [line(ESX11, "vpxa[2100]: [Originator@6876 sub=vpxaHalCnxHostagent] Lost connection to vCenter "
                          "server, retrying heartbeat", 28),
              line(ESX11, "vobd: Lost uplink redundancy on virtual switch vSwitch0", 29)]
    alerts = list(TL.ALERTS) + [
        {"alertId": "a11", "alertDefinitionName": "Host has lost connection to vCenter Server",
         "alertLevel": "CRITICAL", "status": "ACTIVE", "resourceId": "h11", "startTimeUTC": TL.NOW - 25 * MIN}]
    return TL.FakeClient(lines=lines, alerts=alerts)


class Lab:
    """vcenter_query / ops_query / logs_* behind the handover middleware, each product's real code."""

    def __init__(self, cap=2800, vc="ok", ops="ok", logs="ok", mounted=("vcenter", "ops", "logs")):
        from fastmcp import FastMCP
        forget_tool_caches()  # fastmcp's tool caches kept every lab built (#1118, _caches.py)
        from vcenter_mcp.tools import slim_result as vc_slim
        from product_mcp import paging
        self.calls = []
        calls = self.calls
        vc_svc = VC_DEMO.build(cap)
        vc_svc.vim = NotRespondingVim()
        self.vc_svc = vc_svc                      # tests that flip a vCenter switch (table labels) reach it here
        ops_svc = OPS_T.service(OpsFake(), cap=cap)
        logs_svc = TL.service(client=logs_client(), cap=cap)
        paging.clear()
        vc_m, ops_m, logs_m = FastMCP("vc"), FastMCP("ops"), FastMCP("logs")

        @vc_m.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter_query", request, name))
            if vc == "hang":
                await asyncio.sleep(30)
            if vc == "down":
                raise RuntimeError("vCenter unreachable")
            return vc_slim(await vc_svc.query(request=request, name=name, limit=15))

        @ops_m.tool(name="ops_query")
        async def ops_query(request: str, name: str = ""):
            calls.append(("ops_query", request, name))
            if ops == "hang":
                await asyncio.sleep(30)
            if ops == "down":
                raise RuntimeError("Operations unreachable")
            return await ops_svc.query(request=request, name=name or "", select="", limit=15, sort="", top=0)

        @logs_m.tool(name="logs_query")
        async def logs_query(request: str, name: str = ""):
            calls.append(("logs_query", request, name))
            if logs == "down":
                raise RuntimeError("Logs unreachable")
            return await logs_svc.query(request, name=name)

        @logs_m.tool(name="logs_incident")
        async def logs_incident(request: str, name: str = "", alert: str = ""):
            calls.append(("logs_incident", request, name))
            if logs == "hang":
                await asyncio.sleep(30)
            if logs == "down":
                raise RuntimeError("Logs unreachable")
            return await logs_svc.incident(request, name=name, alert=alert)

        self.parent = FastMCP("brcm")
        names = set()
        for key, server, tool in (("vcenter", vc_m, "vcenter_query"), ("ops", ops_m, "ops_query"),
                                  ("logs", logs_m, "logs_query")):
            if key in mounted:
                self.parent.mount(server)
                names.add(tool)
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


THE_SENTENCE = "esx11 응답없음 에러 관련 원인 분석해봐"


class TestTheAdminsCase(unittest.TestCase):
    """The 159 sentence, from whichever tool the model picks."""

    def setUp(self):
        self._env = {k: os.environ.get(k) for k in ("LOGS_MAX_RESPONSE_CHARS", "BRCM_INCIDENT_CHARS")}
        os.environ["LOGS_MAX_RESPONSE_CHARS"] = "2800"
        os.environ.pop("BRCM_INCIDENT_CHARS", None)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_the_three_products_are_read_and_the_reply_says_what_each_found(self):
        lab = Lab()
        out = lab.ask("logs_incident", THE_SENTENCE)
        reply = out["reply"]
        self.assertEqual(out["used"]["source"], "gateway-incident")
        self.assertEqual(out["used"]["read"], {"vcenter_state": "ok", "vcenter_alarms": "ok", "ops_alerts": "ok",
                                               "logs_incident": "ok", "logs_topic": "ok"})
        # vCenter: the host table's state and its own red alarm.
        self.assertIn("- 연결 상태: 응답 없음", reply)
        self.assertIn("Host connection and power state (red", reply)
        # Operations: the object's ACTIVE alerts, the worst level shown, the rest as counts.
        self.assertIn("진행 중(ACTIVE) 알림 3건 -- CRITICAL 1, IMMEDIATE 1, WARNING 1", reply)
        self.assertIn("CRITICAL: Host has lost connection to vCenter Server", reply)
        # Logs: the incident's alert and the vpxa line first, the syslog failures after it.
        self.assertIn("알림(Alert) Host has lost connection to vCenter Server", reply)
        self.assertIn("패턴 vCenter 와 연결 끊김(Not Responding) ERROR 1건", reply)
        self.assertIn("패턴 원격 syslog 전송 끊김", reply)
        self.assertLess(reply.index("vCenter 와 연결 끊김"), reply.index("원격 syslog 전송 끊김"))
        self.assertIn("Lost connection to vCenter server", reply)
        self.assertIn("- hostd/vpxa 로그:", reply)
        # The verdict: evidence first, then the cause and the order to check, nothing invented.
        self.assertIn("확인한 것: vCenter 연결 상태 '응답 없음'; vCenter 알람 'Host connection and power state' (red); "
                      "Operations 알림 'Host has lost connection to vCenter Server' (CRITICAL); "
                      "로그 패턴 'vCenter 와 연결 끊김(Not Responding)' 1건", reply)
        self.assertIn("연결(vpxa → vCenter 하트비트, UDP 902)이 끊긴 것으로 보임 (근거 4가지)", reply)
        self.assertIn("같은 네트워크 단절의 결과일 수 있음(원인이 아니라 증상)", reply)
        self.assertIn("확인 순서: 호스트 전원·콘솔(DCUI) → 관리 네트워크", reply)
        self.assertNotIn("확인하지 못한 것", reply)
        self.assertEqual(out["next"], ["ESXi 호스트가 응답 없음(Not Responding) 상태야, 해결 방법 알려줘",
                                       "ESXi 호스트 목록이랑 연결 상태 보여줘", "esx11 알림 보여줘"])
        self.assertLessEqual(incident.wire_len(out), 2800)

    def test_an_alert_outside_the_period_asked_is_said_to_be_one(self):
        """159, 2026-12-25: the night asked for was dropped without a word, an alert of weeks ago and the last hour answered."""
        for tool in ("ops_query", "logs_incident"):
            self.assertRegex(Lab().ask(tool, "esx11 그제 18시부터 9시까지 장애 원인 분석해줘")["reply"], r"^물은 기간 \S+ 18:00 ~ \S+ 09:00 KST 에 시작한 알림이 아님")
        # In the merged answer the words not applied stand before the three products, whole at any size.
        for cap in (2800, 1400):
            with mock.patch.dict(os.environ, {"LOGS_MAX_RESPONSE_CHARS": str(cap)}):
                reply = Lab(cap=cap).ask("ops_query", "야간 esx11 장애 원인 분석해줘")["reply"]
            self.assertIn("\nLogs 가 고른 알림: 말한 때 중 '야간' 은(는) 거르지 않음(not applied).\n", reply.split("현재 상태(vCenter)", 1)[0], cap)
        self.assertNotIn("Logs 가 고른 알림", Lab().ask("ops_query", THE_SENTENCE)["reply"])
        # A period asked back: the agents' lines of the last day were put under "로그를 조회하지 않았음" as "이 기간 로그".
        reply = Lab().ask("ops_query", "월요일과 수요일 9시부터 18시까지 esx11 장애 원인")["reply"]
        self.assertIn("로그를 조회하지 않았음", reply)
        self.assertNotIn("이 기간 로그", reply)
        read = incident.read_logs({"reply": "물은 기간 12-23 18:00 ~ 12-24 09:00 KST 에 시작한 알림이 아님(started outside the period asked) -- 지금 진행 중이라 고른 것이고, 로그도 이 알림 앞뒤의 것임. "
                                            "알림(Alert) A · 상태(Status) ACTIVE.\n\n로그(Logs) esx11 a ~ b KST (x): 전체 1줄 중 오류 후보 0줄"})
        self.assertTrue(read["alert"].startswith("알림(Alert) A"), read["alert"])
        self.assertTrue(read["asked"].endswith("앞뒤의 것임."), read["asked"])
        # The alerts it did not pick: a line of their own under the logs, not "Logs 가 고른 알림".
        beside = "그 밖에 지금 진행 중인 알림 1건(심각도 CRITICAL/IMMEDIATE, 최근 Guide (rev. 2) violated, 시작 12-01 15:31)."
        read = incident.read_logs({"reply": f"알림(Alert) A · 상태(Status) CANCELED (조건에 맞는 알림 2건, 심각도 CRITICAL). {beside} 로그는 x.\n\n로그(Logs) esx11 a ~ b KST (x): 전체 1줄 중 오류 후보 0줄"})
        self.assertEqual((read["asked"], read["beside"]), ("", beside))
        self.assertNotIn("그 밖에", read["alert"])
        said = incident.compose("esx11", "q", {"logs": True}, False, {}, {}, {}, read, None)
        self.assertIn(f"\n- {beside}\n", said)
        self.assertNotIn("Logs 가 고른 알림", said)

    def test_the_sentences_each_product_got_are_its_own_routes(self):
        lab = Lab()
        lab.ask("ops_query", THE_SENTENCE)
        self.assertEqual(lab.calls, [
            ("vcenter_query", "esx11 호스트 정보", "esx11"),
            ("vcenter_query", "vCenter 트리거된 알람 보여줘", "esx11"),
            ("ops_query", "esx11 이 왜 RED 상태야?", "esx11"),
            ("logs_incident", THE_SENTENCE, "esx11"),
            ("logs_query", "esx11 hostd vpxa 로그", "esx11")])

    def test_the_same_answer_from_vcenter_and_with_the_models_name(self):
        a = Lab().ask("vcenter_query", THE_SENTENCE)
        b = Lab().ask("logs_incident", THE_SENTENCE, name=ESX11)
        self.assertEqual(a["used"]["source"], "gateway-incident")
        self.assertEqual(b["used"]["source"], "gateway-incident")
        self.assertIn("esx11.rainbow.lab 원인 분석", b["reply"])
        self.assertIn("- 연결 상태: 응답 없음", b["reply"])

    def test_what_the_model_sees_is_the_reply_text(self):
        from brcm_mcp.plain import plain_text
        out = Lab().ask("logs_incident", THE_SENTENCE)
        text = plain_text(out)
        self.assertTrue(text.startswith("esx11 원인 분석"))
        self.assertIn("이어서 물어볼 만한 것:", text)

    def test_a_fault_that_is_not_the_vcenter_link_gets_no_link_verdict_and_no_vpxa_read(self):
        lab = Lab()
        out = lab.ask("vcenter_query", "esx08 장애 원인")
        reply = out["reply"]
        self.assertNotIn("logs_topic", out["used"]["read"])
        self.assertIn("IMMEDIATE: Host has lost redundant uplinks", reply)
        self.assertIn("알림(Alert) GPU is not responding", reply)       # logs' own Operations view
        self.assertNotIn("끊긴 것으로 보임", reply)          # "GPU is not responding" is no lost host link
        self.assertIn("Operations 의 가장 심한 알림 'Host has lost redundant uplinks' 과 로그의 'GPU 가 PCIe 버스에서 떨어짐(Xid 79)'", reply)
        self.assertEqual(out["next"][0], "esx08 로그에 오류 있어?")

    def test_an_object_vcenter_does_not_know_says_so_per_section(self):
        out = Lab().ask("ops_query", "ks-mgmt-cl01 장애 원인")
        reply = out["reply"]
        self.assertIn("ESXi 호스트 이름이 아니어서 읽지 않음", reply)
        self.assertIn("트리거된 알람: vCenter 에 그 이름의 객체가 없거나 알람을 읽지 못함", reply)   # the demo has no such cluster
        self.assertIn("CRITICAL: vSAN cluster health is red", reply)

    def test_nothing_anywhere_is_said_not_guessed(self):
        out = Lab().ask("logs_incident", "esx10 왜 장애가 났어?")
        reply = out["reply"]
        self.assertIn("- 연결 상태: 연결됨", reply)
        self.assertIn("진행 중(ACTIVE) 알림 0건", reply)
        self.assertIn("세 제품 어디에도 그 이름의 이상 기록이 없음", reply)


class TestOneProductFails(unittest.TestCase):
    """CLAUDE.md rule 3: a product that is down, slow or not mounted is a line in its section."""

    def setUp(self):
        self._timeout = incident.CALL_TIMEOUT
        # The slow fakes sleep 30 s; 0.3 s was the margin of a loaded CI runner too (#659 G-35, like #665's).
        incident.CALL_TIMEOUT = 2.0

    def tearDown(self):
        incident.CALL_TIMEOUT = self._timeout

    def test_vcenter_down(self):
        out = Lab(vc="down").ask("logs_incident", THE_SENTENCE)
        self.assertEqual(out["used"]["read"]["vcenter_state"], "failed")
        self.assertIn("- 연결 상태: vCenter 가 조회가 실패해 읽지 못함", out["reply"])
        self.assertIn("CRITICAL: Host has lost connection to vCenter Server", out["reply"])
        self.assertIn("확인하지 못한 것: vCenter 호스트 상태", out["reply"])
        self.assertIn("끊긴 것으로 보임 (근거 2가지)", out["reply"])

    def test_operations_hangs(self):
        out = Lab(ops="hang").ask("vcenter_query", THE_SENTENCE)
        self.assertEqual(out["used"]["read"]["ops_alerts"], "timeout")
        self.assertIn("- Operations 가 제때 답하지 않아 읽지 못함", out["reply"])
        self.assertIn("- 연결 상태: 응답 없음", out["reply"])
        self.assertIn("확인하지 못한 것: Operations 알림", out["reply"])

    def test_logs_down(self):
        out = Lab(logs="down").ask("ops_query", THE_SENTENCE)
        self.assertEqual(out["used"]["read"]["logs_incident"], "failed")
        self.assertIn("- Logs 가 조회가 실패해 읽지 못함", out["reply"])
        self.assertIn("hostd/vpxa 로그: Logs 가 조회가 실패해 읽지 못함", out["reply"])
        self.assertIn("확인하지 못한 것: 로그(", out["reply"])

    def test_logs_not_mounted(self):
        out = Lab(mounted=("vcenter", "ops")).ask("ops_query", THE_SENTENCE)
        self.assertIn("- Logs 가 이 MCP 에 연결되어 있지 않아 읽지 못함", out["reply"])
        self.assertNotIn("logs_incident", out["used"]["read"])
        self.assertIn("끊긴 것으로 보임 (근거 3가지)", out["reply"])

    def test_one_product_alone_keeps_its_own_answer(self):
        # Only logs mounted: the merged answer would be the logs answer with two "not mounted" lines.
        out = Lab(mounted=("logs",)).ask("logs_incident", THE_SENTENCE)
        self.assertNotEqual((out.get("used") or {}).get("source"), "gateway-incident")
        self.assertTrue(str(out.get("reply", "")).startswith("알림(Alert) Host has lost connection"))

    def test_a_merge_crash_leaves_the_chosen_tool_to_answer(self):
        lab = Lab()
        with mock.patch.object(incident, "run", side_effect=RuntimeError("boom")):
            out = lab.ask("logs_incident", THE_SENTENCE)
        self.assertTrue(str(out.get("reply", "")).startswith("알림(Alert) Host has lost connection"))


class TestKoreanTableLabels(unittest.TestCase):
    def test_the_vcenter_alarm_keeps_its_name_under_korean_labels(self):
        # Refactor review (a): issues' reader learnt the ko labels (#117) but this module's copy had not --
        # the verdict said "vCenter 알람 '' (red)" on 159, which runs VC_TABLE_LABELS=ko.
        lab = Lab()
        lab.vc_svc.config.table_labels = True
        reply = lab.ask("vcenter_query", THE_SENTENCE)["reply"]
        self.assertIn("Host connection and power state (red, 2026-10-27 10:12 KST, 확인됨)", reply)
        self.assertIn("vCenter 알람 'Host connection and power state' (red)", reply)


class TestTheCap(unittest.TestCase):

    def test_a_small_cap_keeps_every_section_and_the_verdict(self):
        with mock.patch.dict(os.environ, {"LOGS_MAX_RESPONSE_CHARS": "1000"}):
            out = Lab(cap=1000).ask("logs_incident", THE_SENTENCE)
        self.assertLessEqual(incident.wire_len(out), 1000)
        for head in ("현재 상태(vCenter)", "진행 중 알림(Operations)", "로그 근거(Logs)", "종합 판단"):
            self.assertIn(head, out["reply"])
        self.assertIn("응답 없음", out["reply"])
        self.assertIn("끊긴 것으로 보임", out["reply"])

    def test_the_follow_ups_go_before_the_verdict_does(self):
        with mock.patch.dict(os.environ, {"BRCM_INCIDENT_CHARS": "950"}):
            out = Lab(cap=1000).ask("logs_incident", THE_SENTENCE)
        self.assertLessEqual(incident.wire_len(out), 950)
        self.assertNotIn("next", out)
        self.assertIn("종합 판단", out["reply"])

    def test_at_every_cap_the_detail_shrinks_first_and_the_chips_go_once(self):
        full = cap_ladder(self, incident, Lab(), "logs_incident", THE_SENTENCE)
        self.assertEqual(full["next"], incident.followups("esx11", True))


def cap_ladder(case, module, lab, tool, sentence):
    """Pin how a merged answer (incident, issues) gives way to its cap, from the build() a real question reached:
    the detail shrinks WITH the chips on, the chips go once -- only when no shape that keeps them fits -- and
    past every size the smallest answer is sent whole. Written before the two builds shared one ladder
    (docs/refactor/2026-11-14-gateway-merge-ladder.md); charts off, so the payload is the ladder's alone."""
    seen = []
    real = module.build

    def spy(*args, **kw):
        seen.append(args)
        return real(*args, **kw)
    with mock.patch.dict(os.environ, {"BRCM_CHARTS": "off"}):
        with mock.patch.object(module, "build", spy):
            lab.ask(tool, sentence)
        args = seen[0][:-1]                  # run() passes its limit last; the sweep gives its own
        full = real(*args, limit=100_000)
        case.assertIn("next", full)
        outs = [(limit, real(*args, limit=limit)) for limit in range(module.wire_len(full), 40, -5)]
    smallest = outs[-1][1]
    case.assertNotIn("next", smallest)                              # past every size: no chips ...
    case.assertGreater(module.wire_len(smallest), outs[-1][0])      # ... and the smallest reply, though over the cap
    fitting = [(limit, out) for limit, out in outs if module.wire_len(out) <= limit]
    case.assertEqual([limit for limit, _ in fitting], [limit for limit, _ in outs[:len(fitting)]])   # fits until nothing does
    for _limit, out in outs[len(fitting):]:
        case.assertEqual(out, smallest)
    # "Smallest" is measured, not taken on trust: every assertion above also held when the ladder sent its
    # LONGEST reply past every size -- that answer has no chips, is over the cap and is the same at each
    # limit that fits nothing (independent QA of PR #615, 615-1).
    case.assertEqual(len(smallest["reply"]), min(len(out["reply"]) for _limit, out in outs))
    with_chips = [(limit, out) for limit, out in fitting if "next" in out]
    without = fitting[len(with_chips):]
    case.assertTrue(with_chips and without)
    case.assertTrue(all("next" not in out for _limit, out in without))            # once gone, the chips stay gone
    for phase in (with_chips, without):
        sizes = [len(out["reply"]) for _limit, out in phase]
        case.assertEqual(sizes, sorted(sizes, reverse=True))                      # a smaller cap never gets a longer reply
    case.assertGreater(len({len(out["reply"]) for _limit, out in with_chips}), 1)  # the detail shrank before the chips went
    for _limit, out in with_chips:
        case.assertEqual(out["next"], full["next"])                               # the chips are all or none, never trimmed
    # The chips went only when the last shape that had them no longer fit ...
    case.assertGreater(module.wire_len(with_chips[-1][1]), without[0][0])
    # ... and giving them up never costs the reply anything: it is at least what it was with them.
    case.assertGreaterEqual(len(without[0][1]["reply"]), len(with_chips[-1][1]["reply"]))
    return full


class TestTheRoute(unittest.TestCase):
    """Which sentences the merged analysis takes, and which stay exactly where they were."""

    def route(self, tool, q, name=""):
        return pre_route(tool, q, {"name": name} if name else {}, None, MOUNTED)

    def test_the_sentences_that_move(self):
        for tool, q, name in (("logs_incident", THE_SENTENCE, ""), ("vcenter_query", THE_SENTENCE, ""),
                              ("ops_query", THE_SENTENCE, ""), ("logs_incident", THE_SENTENCE, ESX11),
                              ("vcenter_query", "esx11 왜 응답이 없어?", ""), ("logs_incident", "esx11.rainbow.lab 장애 원인", ""),
                              ("ops_query", "esx11 무슨 일이야", ""), ("logs_incident", "esx11 Not Responding 원인 분석", ""),
                              ("ops_query", "why did esx11 go Not Responding", ESX11),
                              ("vcenter_query", "esx08 장애 원인", ""), ("logs_query", "esx11 문제 원인", ""),
                              ("ops_query", "ks-mgmt-cl01 장애 원인", ""),
                              # The fleet summary's chip (159, 10-26 22:00): an ESXi host's health colour.
                              ("logs_incident", "esx11.rainbow.lab 이 왜 RED 상태야?", ESX11),
                              ("ops_query", "esx11 이 왜 RED 상태야?", ""), ("ops_query", "esx11 왜 빨간색이야", "")):
            with self.subTest(q=q, tool=tool):
                self.assertEqual(self.route(tool, q, name), [(incident.ROUTE, "incident analysis")])

    def test_the_sentences_that_stay(self):
        stays = (
            ("logs_query", "sc-nfs01 최근 10분 로그에 오류 있어?", ""),            # F1 Q2: a log view
            ("vcenter_query", "ESXi 호스트가 응답 없음(Not Responding) 상태야, 해결 방법 알려줘", ""),   # F2 Q2: the KB
            ("logs_query", "esx08 vMotion 네트워크 설정 바뀐 기록 보여줘", "esx08.rainbow.lab"),   # F4 Q4
            ("logs_incident", "esx08 vmk MTU 변경 후 vMotion 실패 원인", ""),      # logs' also_changes
            ("logs_incident", "esx08 알림 원인 로그 분석", "esx08.rainbow.lab"),   # the fleet chip: logs_incident
            ("ops_query", "esx08 알림 원인 로그 분석", ""),
            ("logs_query", "esx11 로그 보여줘", ""),
            ("logs_incident", "오늘 무슨 일 있었어", ""),                           # no name
            ("ops_query", "ks-vcs9-mgmt 가 왜 YELLOW 야", ""),                      # Operations' A3: not a host
            ("ops_query", "ks-vcs9-mgmt.rainbow.lab 이 왜 ORANGE 상태야?", "ks-vcs9-mgmt.rainbow.lab"),
            ("ops_query", "esx11 RED 알림 보여줘", ""),                                # an alert list, not a cause
            ("ops_query", "sc-nfs01-ds 왜 가득 찼어", ""),
            ("ops_query", "9월 21일 esx08 호스트가 Not Responding 상태가 된 원인이 뭐야?", ""),   # a date: history
            ("logs_incident", "어제 esx08 장애 원인", "esx08"),
            ("vcenter_query", "esx08 vMotion 실패 원인", ""),
            ("logs_incident", "vMotion 실패 원인 분석", "esx08.rainbow.lab"),
            ("logs_incident", "esx10 데이터스토어 공간 부족 알림 원인", "esx10.rainbow.lab"),
            ("vcenter_query", "esx08 vMotion 실패 원인 알려주고 해결 방법도", ""),
            ("nsx_query", "esx10 TEP 터널 down 원인 로그", ""),
            ("nsx_query", "t0-gw01 장애 원인", ""),
            ("vcenter_query", "vMotion 실패 원인 확인하고 해결 방법 알려줘", ""),
            ("ops_query", "esx08 GPU 장애 원인", ""),
            ("logs_incident", "심각 알람 원인 분석", ""),
            ("vcenter_query", "원인이 뭐야?", ""),
            ("logs_incident", "Supervisor 심각 문제 원인", ""),
            ("vcenter_query", "esx08 이랑 esx09 장애 원인", ""),                     # two names
        )
        for tool, q, name in stays:
            with self.subTest(q=q, tool=tool):
                self.assertNotIn(incident.ROUTE, [t for t, _ in self.route(tool, q, name)])
                self.assertEqual("", incident_target(tool, q, {"name": name} if name else {}, MOUNTED))

    def test_without_two_products_nothing_moves(self):
        self.assertEqual("", incident_target("logs_incident", THE_SENTENCE, {}, {"logs_query"}))
        self.assertEqual("", incident_target("vcenter_query", THE_SENTENCE, {}, {"vcenter_query", "nsx_query"}))
        self.assertEqual("esx11", incident_target("vcenter_query", THE_SENTENCE, {}, {"vcenter_query", "logs_query"}))

    def test_the_models_name_wins_when_it_is_a_name(self):
        self.assertEqual(ESX11, incident_target("logs_incident", THE_SENTENCE, {"name": ESX11}, MOUNTED))
        self.assertEqual("esx11", incident_target("logs_incident", THE_SENTENCE, {"name": "vCenter"}, MOUNTED))


class TestTheColourOfAnObjectThatIsNotAHost(unittest.TestCase):
    """159, 2026-11-11: "vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?" went to logs_incident, which read the compute
    cluster of the same name ("no severe alert") and then host logs; the vSAN object's two CRITICAL alerts -- the
    colour's basis -- were never read. A colour is Operations' own: the ACTIVE alerts on that object."""

    def route(self, tool, q, name="", last=None):
        return pre_route(tool, q, {"name": name} if name else {}, last, MOUNTED | {"logs_incident"})

    def test_the_sentences_that_go_to_operations(self):
        for tool, q, last in (("logs_incident", "vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?", None),
                              ("logs_query", "vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?", None),
                              ("vcenter_query", "vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?", None),
                              # The fleet summary's chips, pressed after the model picked another tool.
                              ("logs_incident", "'vSAN Cluster(ks-mgmt-cl01)' 이 왜 RED 상태야?", None),
                              ("vcenter_query", "'vSAN Cluster(ks-mgmt-cl01)' 이 왜 RED 상태야?", None),
                              ("logs_incident", "ks-vcs9-mgmt.rainbow.lab 이 왜 YELLOW 상태야?", None),
                              ("vcenter_query", "ks-vcs9-mgmt.rainbow.lab 이 왜 YELLOW 상태야?", "ops"),
                              ("logs_query", "ks-nsx9-mgr 왜 노란색이야", None)):
            with self.subTest(q=q, tool=tool):
                self.assertEqual(self.route(tool, q, last=last), [("ops_query", "health colour")])

    def test_the_sentences_that_stay(self):
        for tool, q, name, last in (
                ("ops_query", "'vSAN Cluster(ks-mgmt-cl01)' 이 왜 RED 상태야?", "", None),     # already there
                ("nsx_query", "ks-nsx9-mgr 왜 노란색이야", "", None),                         # NSX's own alarms
                # vCenter's own alarm colours, asked in vCenter's terms with nothing from Operations before it.
                ("vcenter_query", "ks-vcs9-mgmt.rainbow.lab 이 왜 YELLOW 상태야?", "", None),
                ("vcenter_query", "sc-fill01 VM 이 왜 빨간색이야?", "", None),
                ("logs_incident", "ks-mgmt-cl01 알림 원인 로그 분석", "", None),                # the log chip
                ("logs_incident", "vSAN 클러스터 왜 빨간색인지 해결 방법", "", None),           # a procedure
                ("logs_incident", "ks-mgmt-cl01 이 어제부터 빨간색인데 뭐가 바뀌었어?", "", None),  # a change
                ("logs_incident", "red hat 왜 안 돼", "", None),                               # no object
                ("logs_incident", "왜 RED 야?", "", None)):
            with self.subTest(q=q, tool=tool):
                self.assertNotIn(("ops_query", "health colour"), self.route(tool, q, name, last))

    def test_operations_shapes_are_operations_own_rule(self):
        # #659 G-03 (#557 2-1): a vSAN or a quote anywhere in the sentence moved vCenter's own colours. Now the
        # rule Operations itself uses for the target (#524 B review P2-1/P2-2).
        for q in ("ks-mgmt-cl01 왜 RED야? vSAN 은 정상인데",           # the user says vSAN is fine
                  "ks-mgmt-cl01 vSAN 때문에 왜 RED야?",                # vSAN is the cause, not the object
                  "web01 VM 이 'CPU usage' 알람 때문에 왜 빨간색이야?"):  # the quote is the alert's name
            with self.subTest(q=q):
                self.assertNotIn(("ops_query", "health colour"), self.route("vcenter_query", q))
                # Operations answered last: the colour is still Operations' (the vcenter rule is the only one moved).
                self.assertEqual(self.route("vcenter_query", q, last="ops"), [("ops_query", "health colour")])
        for q in ("ks-mgmt-cl01 의 vSAN 이 왜 RED야?", "ks-mgmt-cl01(vSAN) 왜 빨간색이야?",
                  "vSAN cluster ks-mgmt-cl01 왜 RED 상태야?", "'ks-nsx-mgr.rainbow.lab' 이 왜 YELLOW 상태야?",
                  "ks-mgmt-cl01 vSAN 클러스터가 왜 RED야?",
                  # #683 review 2 R683r2-1: vSAN as the subject of 이슈·장애 is the object asked about, not a cause.
                  "ks-mgmt-cl01 vSAN 이슈 왜 RED야?", "ks-mgmt-cl01 vSAN 장애 왜 빨간색이야?"):
            with self.subTest(q=q):
                self.assertEqual(self.route("vcenter_query", q), [("ops_query", "health colour")])
        # #683 review R683-2: with no name Operations has no target -- moved there it answered a raw resource list.
        self.assertNotIn(("ops_query", "health colour"), self.route("vcenter_query", "vSAN 클러스터 왜 빨간색이야?"))

    def test_the_vsan_rule_is_the_same_in_both_copies(self):
        # #683 review R683-3: the gateway keeps a copy of Operations' rule; run both on the same sentences.
        try:
            from product_mcp.tools import ToolService
        except Exception as e:                                  # pragma: no cover - the Ops tree is in this checkout
            self.skipTest(f"product_mcp not importable: {e}")
        from brcm_mcp.handover import _VSAN_NOT_IT, _VSAN_SAID_FINE, _names_the_vsan_object
        # The words themselves (R683r2-2): a sentence list misses a word dropped from one copy only.
        self.assertEqual(_VSAN_NOT_IT, ToolService._VSAN_NOT_IT)
        self.assertEqual(_VSAN_SAID_FINE, ToolService._VSAN_SAID_FINE)
        sentences = ("vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?", "vSAN ks-mgmt-cl01 왜 RED", "ks-mgmt-cl01(vSAN) 왜",
                     "ks-mgmt-cl01 의 vSAN 이 왜 RED야?", "ks-mgmt-cl01 vSAN 클러스터가 왜 RED야?",
                     "ks-mgmt-cl01 왜 RED야? vSAN 은 정상인데", "ks-mgmt-cl01 vSAN 때문에 왜 RED야?",
                     "ks-mgmt-cl01 vSAN 클러스터는 정상인데 왜 RED야?", "ks-mgmt-cl01 vSAN cluster is fine",
                     "ks-mgmt-cl01 vSAN 이슈로 왜 RED", "ks-mgmt-cl01 vSAN 쪽 문제로", "esx08 vSAN 장애 때문에 왜 RED야?",
                     "'vSAN Cluster(ks-mgmt-cl01)' 이 왜 RED 상태야?", "ks-mgmt-cl01 클러스터의 vSAN 이 왜 RED야?",
                     "ks-mgmt-cl01 vSAN 이슈 왜 RED야?", "ks-mgmt-cl01 vSAN 장애 왜 빨간색이야?",
                     "vSAN 클러스터 (ks-mgmt-cl01) 는 정상인데 왜 RED야?", "ks-mgmt-cl01(vSAN) 은 정상인데",
                     "vSAN cluster (ks-mgmt-cl01) looks fine but why red", "vSAN 클러스터 'ks-mgmt-cl01' is fine, why red")
        for q in sentences:
            for who in ("ks-mgmt-cl01", "esx08"):
                with self.subTest(q=q, who=who):
                    self.assertEqual(_names_the_vsan_object(q, who), ToolService._names_the_vsan_object(ToolService, q, who))

    def test_the_english_ways_to_say_vsan_is_fine_go_where_the_plain_one_goes(self):
        # #830 G-43: "vSAN looks/is fine" now goes wherever "ks-mgmt-cl01 왜 RED야? vSAN 은 정상인데" goes, from every tool.
        plain = "ks-mgmt-cl01 왜 RED야? vSAN 은 정상인데"
        for tool in ("vcenter_query", "ops_query", "logs_query"):
            for q in ("ks-mgmt-cl01 vSAN looks fine, why red?", "ks-mgmt-cl01 vSAN cluster is fine but why RED"):
                with self.subTest(tool=tool, q=q):
                    self.assertEqual(self.route(tool, q), self.route(tool, plain))

    def test_the_other_korean_ways_to_say_vsan_is_fine_are_a_known_limit(self):
        # #832 review Q832-1: widened, the Korean forms also took "정상 아님"·"정상이었는데"·"정상인지" (21 questions about the
        # vSAN object), as #683 did three times. Same as main.
        for q in ("ks-mgmt-cl01 vSAN 클러스터는 정상인데 왜 RED야?", "ks-mgmt-cl01 vSAN health 는 정상인데 왜 RED야?"):
            with self.subTest(q=q):
                self.assertEqual(self.route("vcenter_query", q), [("ops_query", "health colour")])
        for q in ("ks-mgmt-cl01 vSAN 상태 정상 아니야 왜 RED", "vSAN 클러스터 (ks-mgmt-cl01) 정상 아님 왜 빨간색"):
            with self.subTest(q=q):
                self.assertEqual(self.route("vcenter_query", q), [("ops_query", "health colour")])

    def test_an_alert_word_still_goes_to_the_alerts_behind_the_colour(self):
        # #659 G-05: the comment said alert sentences keep their routes; the behaviour, rightly, sends them here.
        self.assertEqual(self.route("logs_query", "ks-mgmt-cl01 알림 때문에 왜 RED야?"), [("ops_query", "health colour")])

    def test_a_host_colour_is_still_the_merged_analysis(self):
        for tool in ("logs_incident", "vcenter_query", "ops_query"):
            with self.subTest(tool=tool):
                self.assertEqual(self.route(tool, "esx11 이 왜 RED 상태야?"), [(incident.ROUTE, "incident analysis")])

    def test_without_operations_nothing_moves(self):
        q = "vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?"
        self.assertNotIn(("ops_query", "health colour"),
                         pre_route("logs_incident", q, {}, None, {"logs_incident", "logs_query", "vcenter_query"}))


class TestReaders(unittest.TestCase):
    """The product answers are read as data; a shape that is not the expected answer is "읽지 못함"."""

    def test_vc_alarms_from_a_forwarded_operations_answer_is_not_vcenters(self):
        got = incident.read_vc_alarms({"status": "ok", "ok": True, "reply": "지금 진행 중 ... 알람 0건입니다.",
                                       "used": {"op_id": "post_suite_api_api_alerts_query"}})
        self.assertIn("error", got)

    def test_ops_zero_and_counts(self):
        zero = incident.read_ops({"status": "ok", "ok": True,
                                  "reply": "'x' 상태 색의 근거(basis): ... 지금 진행 중(ACTIVE now) 대상(object) 'x' 알람 0건입니다."})
        self.assertEqual(zero, {"total": 0, "levels": "", "rows": [], "shown": ""})
        missing = incident.read_ops({"error": "no_match", "suggested_reply": "'x' 이름의 Operations 객체 0개(0 match)"})
        self.assertEqual(missing["error"], "Operations 에 그 이름의 객체가 없음")

    def test_state_from_the_host_table(self):
        got = incident.read_state({"ok": True, "resolved_name": ESX11,
                                   "reply": "x\n\n| 항목 | 값 |\n|---|---|\n| 클러스터 | c1 |\n| 상태 | 응답 없음 |"})
        self.assertEqual(got, {"state": "응답 없음", "cluster": "c1", "host": ESX11})


def partial_lab(lab=None, lines=None, fetch_limit=None, audit_slips_through=False, **kw):
    """A lab whose Logs -- its real code -- reads only part of its window, so the words about that are Logs' own
    (service.py _coverage), not a test's copy of them (#635: three of its shapes got past a hand-written one).

    lines: the store's lines instead of the lab's. fetch_limit: Logs' fetch cap. audit_slips_through: the store
    does not honour the audit exclusion (the first lab's build), so audit records fill the fetch."""
    made = lab or Lab
    real = TL.service

    def service(*a, **k):
        if lines is not None:
            k["client"] = TL.FakeClient(lines=lines, alerts=k["client"].alerts)
        svc = real(*a, **k)
        if fetch_limit:
            svc.config = dataclasses.replace(svc.config, fetch_limit=fetch_limit)
        if audit_slips_through:
            svc.config.audit_exclude = [{"match_phrase": {"text": "never-there"}}]
        return svc
    with mock.patch.object(TL, "service", service):
        return made(**kw)


def reads_of(module, name):
    """Patch `module.name` (a reader of a Logs answer) to keep what it read: ([results], the patcher)."""
    seen, real = [], getattr(module, name)

    def reader(payload):
        got = real(payload)
        seen.append(got)
        return got
    return seen, mock.patch.object(module, name, reader)


class TestComposeAlone(unittest.TestCase):
    """compose() called on its own (no verdict handed in) is the text build() puts together from
    the verdict it computed once -- at every level of detail."""

    def test_the_text_is_the_same_with_and_without_the_verdict_handed_in(self):
        mounted = {"vcenter": True, "ops": True, "logs": True}
        state = {"state": "응답 없음", "cluster": "c1", "host": ESX11}
        alarms = {"rows": [{"alarm": "Host connection and power state", "status": "red", "time": "", "acknowledged": "아니오"}]}
        ops = {"total": 1, "levels": "critical 1", "shown": "critical",
               "rows": [{"severity": "critical", "alert": "Host has lost connection to vCenter", "last": "10:00"}]}
        logs = {"patterns": [{"pattern": "vpxa", "severity": "error", "count": 3, "when": "10:01"}],
                "samples": ["vpxa lost connection"], "unclassified": [], "alert": "", "coverage": "최근 1시간 로그 9줄"}
        for connection in (True, False):
            for topic in (None, {"patterns": [], "samples": [], "unclassified": [], "coverage": ""}):
                judged = incident.verdict(ESX11, connection, state, alarms, ops, logs, topic)
                for detail in (3, 2, 1, 0):
                    with self.subTest(connection=connection, topic=topic is not None, detail=detail):
                        alone = incident.compose(ESX11, THE_SENTENCE, mounted, connection, state, alarms, ops, logs,
                                                 topic, detail)
                        handed = incident.compose(ESX11, THE_SENTENCE, mounted, connection, state, alarms, ops, logs,
                                                  topic, detail, judged=judged)
                        self.assertEqual(alone, handed)
                        self.assertIn("종합 판단", alone)


class TestASampledLogRead(unittest.TestCase):
    """Issue #628: Logs says a capped read in a parenthesis after the candidate count -- "오류 후보 M줄(앞 1000줄과 뒤
    1000줄, L줄만 분석), 알려진 패턴 K종" -- and a small model copies "알려진 패턴 K종" without it; _no_parens here
    takes it out on purpose at the smaller shapes. The sample is moved to be the noun K hangs on, and each line
    that gives a count from that read says it is a count within the lines analysed."""

    COVERAGE = ("로그(Logs) esx11 11-14 18:06 ~ 11-14 19:31 KST (알림 1시간 전부터): 전체 734747290줄 중 오류 후보 42195937줄"
                "(앞 1000줄과 뒤 1000줄, 1846줄만 분석), 알려진 패턴 3종. 이 구간 8건, 직전 85분 0건.")

    def test_the_sample_becomes_the_noun_of_the_count(self):
        got = incident.scoped_coverage(self.COVERAGE)
        self.assertIn("전체 734747290줄 중 오류 후보 42195937줄, 그 가운데 분석한 1846줄(앞 1000줄 + 뒤 1000줄 표본)에서 알려진 패턴 3종.", got)
        self.assertNotIn("만 분석", got)
        # Without the parentheses (the smaller shapes) the scope is still beside the count.
        self.assertIn("그 가운데 분석한 1846줄에서 알려진 패턴 3종", incident._no_parens(incident._after_window(got)))
        # Cut anywhere, the count is never left without its scope.
        for n in range(20, len(got) + 1):
            cut = incident._trim(got, n)
            if "알려진 패턴 3종" in cut:
                self.assertIn("분석한 1846줄", cut, n)

    def test_logs_other_wordings(self):
        no_count = "전체 9줄 중 오류 후보 9줄(앞 1000줄과 뒤 1000줄만 분석), 알려진 패턴 2종."
        self.assertEqual(incident.scoped_coverage(no_count),
                         "전체 9줄 중 오류 후보 9줄, 그 가운데 분석한 표본(앞 1000줄 + 뒤 1000줄)에서 알려진 패턴 2종.")   # no size made up
        change = ("이 기간 로그 90줄 중 그 말이 든 줄 40줄, 그중 변경 3건(로그 12줄)(앞 1000줄과 뒤 1000줄만 분석 -- 창 가운데는 분석하지 않아 "
                  "그 사이 변경이 빠졌을 수 있음, 기간을 좁혀 다시 물어보세요), 알려진 패턴 1종.")
        self.assertEqual(incident.scoped_coverage(change),
                         "이 기간 로그 90줄 중 그 말이 든 줄 40줄, 그중 변경 3건(로그 12줄), 그 가운데 분석한 표본(앞 1000줄 + 뒤 1000줄)에서 "
                         "알려진 패턴 1종(창 가운데는 분석하지 않아 그 사이 변경이 빠졌을 수 있음, 기간을 좁혀 다시 물어보세요).")
        # A read of everything, and a line of another shape, come back to the letter.
        for whole in ("전체 8줄 중 오류 후보 8줄, 알려진 패턴 3종. 이 구간 8건, 직전 85분 0건.",
                      "전체 0줄 중 오류 후보 0줄 (받은 로그 0줄 = 판단할 로그 없음, no logs received), 알려진 패턴 0종.", "", "로그 수집 확인"):
            self.assertEqual(incident.scoped_coverage(whole), whole)

    def test_logs_real_sentence_end_to_end(self):
        # Logs' real code with its fetch cap at 3: esx11's 8 lines are read as the first 3 and the last 3.
        import dataclasses
        real = TL.service

        def capped(*a, **k):
            svc = real(*a, **k)
            svc.config = dataclasses.replace(svc.config, fetch_limit=3)
            return svc
        count, scope = re.compile(r"(?:패턴|미분류)[^\n;]*\d+건|알려진 패턴 \d+종"), re.compile(r"분석한")
        for cap in (2800, 1500, 1000):
            with mock.patch.object(TL, "service", capped), mock.patch.dict(os.environ, {"LOGS_MAX_RESPONSE_CHARS": str(cap)}):
                out = Lab(cap=cap).ask("ops_query", THE_SENTENCE)
            reply = out["reply"]
            with self.subTest(cap=cap):
                self.assertEqual(out["used"]["source"], "gateway-incident")
                self.assertIn("전체 8줄 중 오류 후보 8줄, 그 가운데 분석한 6줄(앞 3줄 + 뒤 3줄 표본)에서 알려진 패턴 3종", reply)
                self.assertNotIn("만 분석", reply)
                logs_part = reply[reply.index("로그 근거(Logs)"):reply.index("- hostd/vpxa 로그")]
                for piece in re.split(r"\n|(?<=[.;])\s+", logs_part + "\n" + reply[reply.index("종합 판단"):]):
                    if count.search(piece):
                        self.assertRegex(piece, scope, piece)
                self.assertLessEqual(incident.wire_len(out), cap)

    # ---- #635: Logs' other partial reads, each made by Logs' real code
    # A number a reader takes as a finding of the logs, and the words that say what it is a number of.
    COUNT = re.compile(r"\d\s*(?:종|건|줄)")
    SCOPE = re.compile(r"분석한|표본")
    # Counts that are true of the whole window, so they need no sample beside them: the Operations alert Logs
    # found ("조건에 맞는 알림 1건"), and the store's own counts of the window against the one before
    # ("이 구간 8건, 직전 85분 0건", "최근 24시간 1건, …", "평소 수준(직전 …)") -- counted by the store, not from the lines fetched.
    WHOLE = re.compile(r"^- 알림\(Alert\)|^(?:이 구간|최근 \S+) [\d,]+건,|^평소 수준\(직전")

    def unscoped(self, reply, topic_sampled):
        """The pieces of the log evidence and the verdict a model may copy alone that give a count of the logs
        without its scope. The hostd/vpxa read is left out when it was a read of everything (`topic_sampled`
        False): its counts are the window's."""
        logs_part = reply[reply.index("로그 근거(Logs)"):reply.index("\n종합 판단")]
        if not topic_sampled and "- hostd/vpxa 로그" in logs_part:
            logs_part = logs_part[:logs_part.index("- hostd/vpxa 로그")]
        verdict = [ln for ln in reply[reply.index("\n종합 판단"):].split("\n") if "로그" in ln]
        out = []
        for ln in logs_part.split("\n") + verdict:
            if ln.strip().startswith("- 대표:"):
                continue                                         # a log line quoted as it is
            for piece in re.split(r"(?<=[.;])\s+", ln.strip()):
                if "로그 " not in piece and "패턴" not in piece and "미분류" not in piece and ln in verdict:
                    continue                                     # the verdict's pieces about vCenter and Operations
                if self.COUNT.search(piece) and not self.SCOPE.search(piece) and not self.WHOLE.search(piece):
                    out.append(piece)
        return out

    def ask(self, cap=2800, **how):
        seen, patch = reads_of(incident, "read_logs")
        with patch, mock.patch.dict(os.environ, {"LOGS_MAX_RESPONSE_CHARS": str(cap)}):
            out = partial_lab(cap=cap, **how).ask("ops_query", THE_SENTENCE)
        self.assertEqual(out["used"]["source"], "gateway-incident")
        if cap >= 1500:              # 1,000 is under the smallest shape of the two longer labs, as it is on a read of everything
            self.assertLessEqual(incident.wire_len(out), cap)
        return out["reply"], seen[0], (seen[1] if len(seen) > 1 else {})

    def test_a_capped_read_with_no_line_count(self):
        for cap in (2800, 1500, 1000):
            with self.subTest(cap=cap):
                reply, logs, topic = self.ask(cap, fetch_limit=5)
                self.assertIn("(앞 5줄과 뒤 5줄만 분석), 알려진 패턴 3종", logs["reply"])      # Logs' words, as it writes them today
                self.assertTrue(logs["sampled"])
                self.assertEqual(incident.read_sample(logs["reply"].split("\n\n")[1]), {"head": 5, "tail": 5, "read": -1})
                self.assertIn("전체 8줄 중 오류 후보 8줄, 그 가운데 분석한 표본(앞 5줄 + 뒤 5줄)에서 알려진 패턴 3종", reply)
                self.assertNotRegex(reply, r"분석한 \d")                              # no size made up
                self.assertEqual(self.unscoped(reply, topic.get("sampled")), [], reply)

    def test_a_fetch_filled_with_audit_records(self):
        # #635 (633-2): this read was not taken for a sample here (issues.py did take it for one): "패턴 … ERROR 1건",
        # "로그 패턴 '…' 1건" in the verdict, and the cut of the long reason took "알려진 패턴 3종" off the line.
        lines = logs_client().lines + [TL.line(ESX11, TL.AUDIT_ERR, 5 + i * 0.001) for i in range(1200)]
        for cap in (2800, 1000):
            with self.subTest(cap=cap):
                reply, logs, topic = self.ask(cap, lines=lines, audit_slips_through=True)
                self.assertIn("쿠버네티스 감사 로그(audit)라 제외", logs["reply"])
                self.assertTrue(logs["sampled"])
                self.assertFalse(topic.get("sampled"))                              # the hostd/vpxa read was whole
                self.assertIn("전체 1208줄 중 오류 후보 1208줄, 그 가운데 일부만 분석한 표본에서 알려진 패턴 3종(가져온 줄 대부분인", reply)
                self.assertRegex(reply, r"  - 패턴 [^\n]* (?:ERROR|WARNING) 분석한 줄 중 \d+건")
                if cap == 2800:
                    self.assertIn("패턴 vCenter 와 연결 끊김(Not Responding) ERROR 분석한 줄 중 1건", reply)
                    self.assertIn("로그 패턴 'vCenter 와 연결 끊김(Not Responding)' 분석한 줄 중 1건", reply)
                self.assertEqual(self.unscoped(reply, False), [], reply)
                # The parenthesis alone says it, without the sentence Logs puts after the line.
                self.assertEqual(incident.read_sample("전체 1208줄 중 오류 후보 1208줄(가져온 줄 대부분인 1992줄이 쿠버네티스 "
                                                      "감사 로그(audit)라 제외 -- 실제 오류가 가려졌을 수 있음), 알려진 패턴 3종."),
                                 {"partial": True, "read": -1})

    def test_two_parentheses_the_search_redone_and_the_read_capped(self):
        unknown = [TL.line(ESX11, f"hostd: something unusual failed with code {i}", 5 + i * 0.05) for i in range(300)]
        lines = logs_client().lines + [TL.line(ESX11, TL.AUDIT, 5 + i * 0.001) for i in range(1200)] + unknown
        for cap in (2800, 1000):
            with self.subTest(cap=cap):
                reply, logs, topic = self.ask(cap, lines=lines, audit_slips_through=True, fetch_limit=100)
                self.assertRegex(logs["reply"], r"\(감사 로그\(audit\)가 많아 timeout 단어를 빼고 다시 검색\)\(앞 100줄과 뒤 100줄, 200줄만 분석\), 알려진 패턴 \d+종")
                self.assertTrue(logs["sampled"])
                # The redone search is said after the pattern count (review 641-1): at the smallest shape the cut
                # line kept the scope but lost "알려진 패턴 K종", once in the middle of a number.
                self.assertRegex(reply, r"오류 후보 \d+줄, 그 가운데 분석한 200줄\(앞 100줄 \+ 뒤 100줄 표본\)에서 알려진 패턴 \d+종")
                if cap == 2800:
                    self.assertRegex(reply, r"알려진 패턴 \d+종\(감사 로그\(audit\)가 많아 timeout 단어를 빼고 다시 검색\)")
                self.assertNotIn("만 분석", reply)
                self.assertEqual(self.unscoped(reply, topic.get("sampled")), [], reply)

    def test_a_sample_in_words_not_known_is_still_a_sample(self):
        # The wording moved (#635): no size is made up, and the count still has a scope before it.
        for why in ("first 1000 and last 1000 lines, 1775 analysed", "1775줄만 읽음", "표본 1775줄"):
            line = f"전체 9줄 중 오류 후보 9줄({why}), 알려진 패턴 2종. 이 구간 8건, 직전 85분 0건."
            self.assertEqual(incident.read_sample(line), {"partial": True, "read": -1})
            self.assertEqual(incident.scoped_coverage(line),
                             f"전체 9줄 중 오류 후보 9줄, 그 가운데 일부만 분석한 표본에서 알려진 패턴 2종({why}). 이 구간 8건, 직전 85분 0건.")
        only_after = "전체 9줄 중 오류 후보 9줄, 알려진 패턴 2종. 아래 건수는 분석한 줄 안의 수(counts within the lines read)."
        self.assertEqual(incident.scoped_coverage(only_after), "전체 9줄 중 오류 후보 9줄, 그 가운데 일부만 분석한 표본에서 알려진 패턴 2종. "
                                                               "아래 건수는 분석한 줄 안의 수(counts within the lines read).")
        # Reads of everything that hold "분석" or a count of lines: not samples.
        for whole in ("전체 13줄 중 오류 후보 13줄, 알려진 패턴 0종. 분석한 13줄에서 오류 수준 줄을 못 찾음(패턴·미분류 0, no error-level line found).",
                      "전체 9줄 중 오류 후보 9줄(감사 로그(audit)가 많아 timeout 단어를 빼고 다시 검색), 알려진 패턴 2종.",
                      "Critical 알림 0건. 그래서 Immediate(긴급) 알림을 분석함. 전체 9줄 중 오류 후보 9줄, 알려진 패턴 2종.",
                      # "only" alone says no sample: these read every line of the objects they name (#659 G-17, review 641-4 --
                      # a bare "only" added to the signals survived every test before this line).
                      "전체 9줄 중 오류 후보 9줄(Supervisor objects only), 알려진 패턴 2종.",
                      "전체 9줄 중 오류 후보 9줄(error level only), 알려진 패턴 2종. 이 구간 8건, 직전 85분 0건."):
            self.assertIsNone(incident.read_sample(whole), whole)
            self.assertEqual(incident.scoped_coverage(whole), whole)

    def test_a_read_of_everything_is_worded_as_before(self):
        out = Lab().ask("ops_query", THE_SENTENCE)
        self.assertNotIn("분석한", out["reply"])
        self.assertIn("로그 패턴 'vCenter 와 연결 끊김(Not Responding)' 1건", out["reply"])


class TestALabBuiltLetsTheLastOneGo(unittest.TestCase):
    """CI's "Gateway tests" step runs every gateway module in one process. fastmcp's two tool caches (5,000 entries each)
    held each lab's tool closures and with them the products' services, ~6 MB a lab, so self-hosted runners running
    several jobs killed the step for memory (exit 137, #1118). This lab is the base of most others (test_issues,
    test_state_fine, test_avi_lab, test_issues_password, test_colour_kind); building one must let the one before go."""

    def test_the_lab_before_is_freed(self):
        import gc
        import weakref
        first = Lab()
        gone = weakref.ref(first.vc_svc)
        first.ask("vcenter_query", "esx11 상태")
        del first
        Lab()
        gc.collect()
        self.assertIsNone(gone(), "fastmcp's tool caches still hold the first lab (gateway/tests/_caches.py)")

    def test_a_fastmcp_without_the_caches_is_not_an_error(self):
        # A fastmcp that renames or drops either cache has nothing to free; the tests must still run.
        from unittest import mock
        from fastmcp.server import dependencies
        from fastmcp.utilities import types
        with mock.patch.object(dependencies, "without_injected_parameters", None), \
                mock.patch.object(types, "get_cached_typeadapter", None):
            forget_tool_caches()


class TestTheGatewayTestModulesStayTheGatewayOnes(unittest.TestCase):
    def test_every_gateway_test_module_name_finds_the_gateway_file(self):
        # This module puts servers/vcenter-mcp/tests on sys.path for vCenter's demo_dryrun. At the front, a gateway
        # test module read by name after this one was vCenter's file of the same name: test_vm_topology became
        # vCenter's 29 tests instead of the gateway's 40, with no error (BACKLOG #104 -- CI's module order only
        # happened to read test_vm_topology first; `unittest discover` failed with "module incorrectly imported").
        import glob
        for path in sorted(glob.glob(os.path.join(HERE, "test_*.py"))):
            name = os.path.splitext(os.path.basename(path))[0]
            with self.subTest(name=name):
                spec = importlib.util.find_spec(name)
                self.assertIsNotNone(spec)
                self.assertEqual(os.path.realpath(spec.origin), os.path.realpath(path))


class Unread:
    """A vCenter every read of which fails."""

    def __init__(self, exc):
        self._exc = exc

    def __getattr__(self, name):
        async def fail(*_args, **_kw):
            raise self._exc
        return fail


class OneInMaintenance(NotRespondingVim):
    async def collect(self, kind, properties):
        return [dict(r, **{"runtime.inMaintenanceMode": True}) if str(r.get("name")).startswith("esx09") else r
                for r in await super().collect(kind, properties)]


class TestVcentersAnswerFromAnOperationsTool(unittest.TestCase):
    """158, 12-28: the model asked Operations for what only vCenter has. The answer, its chips and its next page are the ones
    vcenter_query gives, whatever the model put in `name`, `kind` and `metric`."""

    def lab(self, **kw):
        lab = Lab(**kw)

        @lab.parent.tool(name="ops_top_n")
        async def ops_top_n(kind: str = "", metric: str = "", request: str = "", sort: str = "", top: int = 0):
            lab.calls.append(("ops_top_n", request, metric))
            return {"reply": "Operations 의 순위"}
        return lab

    def test_the_answer_is_the_one_vcenter_query_gives(self):
        for q, name in (("유지보수 모드인 호스트 있어?", "호스트"), ("연결 끊긴 호스트 있어?", "호스트"), ("여유 공간이 20% 미만인 데이터스토어 있어?", "데이터스토어"),
                        ("메모리를 가장 많이 할당받은 VM 5개는?", "VM"), ("STS 인증서 만료일", "STS"), ("실패한 vMotion 있어?", "vMotion"),
                        ("평가판으로 도는 호스트 있어?", "호스트")):
            want = self.lab().ask("vcenter_query", q)
            for tool, more in (("ops_query", {}), ("ops_query", {"name": name}),
                               ("ops_top_n", {"kind": "HostSystem", "metric": "mem|usage_average", "top": 5})):
                with self.subTest(q=q, tool=tool, more=more):
                    lab = self.lab()
                    self.assertEqual(lab.ask(tool, q, **more), want)
                    self.assertEqual(lab.calls, [("vcenter_query", q, "")])

    def test_the_other_words_for_maintenance_pick_the_hosts_too(self):
        for tool in ("ops_query", "nsx_query"):
            for q, same in (("메인터넌스 모드인 호스트 있어?", "유지보수 모드인 호스트 있어?"), ("유지관리 모드 호스트 몇 대야?", "유지보수 모드 호스트 몇 대야?"),
                            ("유지 관리 모드 아닌 호스트 보여줘", "유지보수 모드 아닌 호스트 보여줘")):
                with self.subTest(q=q, tool=tool):
                    lab = self.lab()

                    @lab.parent.tool(name="nsx_query")
                    async def nsx_query(request: str, name: str = ""):
                        return {"reply": "NSX"}
                    lab.vc_svc.vim = OneInMaintenance()
                    got = lab.ask(tool, q)
                    self.assertEqual(got["headline"], f"전체 4대 중 {3 if '아닌' in q else 1}대가 해당합니다.")
                    other = self.lab()
                    other.vc_svc.vim = OneInMaintenance()
                    self.assertEqual(got, other.ask("vcenter_query", same))

    def test_a_disk_ranking_is_sorted_and_goes_on(self):
        lab = self.lab()
        out = lab.ask("ops_top_n", "디스크를 가장 많이 할당받은 VM 5개", metric="disk usage")
        sizes = [float(r.split("|")[4]) for r in out["data"]["table"].splitlines()[2:]]
        self.assertEqual((len(sizes), sizes), (5, sorted(sizes, reverse=True)))
        self.assertNotIn("적용하지 않았습니다", out["headline"])
        self.assertIn("6~10번째", json.dumps(lab.ask("ops_query", "나머지 보여줘"), ensure_ascii=False))

    def test_without_vcenter_the_chosen_tool_answers(self):
        lab = self.lab(vc="down")
        self.assertEqual(lab.ask("ops_top_n", "메모리를 가장 많이 할당받은 VM 5개는?")["reply"], "Operations 의 순위")

    def down(self, exc=ConnectionError("vc down"), **kw):
        lab = self.lab(**kw)
        lab.vc_svc.vim = lab.vc_svc.client = Unread(exc)
        return lab

    def test_operations_answers_what_it_knows_when_vcenter_answers_with_a_failure(self):
        # QA, 12-28: vCenter up for the gateway and its own reads failing came back as an error payload, not an exception.
        for down in (ConnectionError("vc down"), RuntimeError("Cannot complete login due to an incorrect user name or password.")):
            for q in ("연결 끊긴 호스트 있어?", "which hosts are disconnected?"):
                with self.subTest(q=q, down=down):
                    lab = self.down(down)
                    said = lab.ask("ops_query", q)
                    self.assertIn("esx11", said["reply"])
                    self.assertIn("아직 복구 안 됨", json.dumps(said, ensure_ascii=False))
                    self.assertEqual([c[0] for c in lab.calls], ["vcenter_query", "ops_query"])

    def test_vcenters_failure_stands_where_operations_does_not_know(self):
        # (asked, whether Operations is asked at all). Its answers there: "0건", every host by name, a usage ranking.
        for q, asked in (("유지보수 모드인 호스트 있어?", False), ("메인터넌스 모드 호스트 있어?", False), ("평가판으로 도는 호스트 있어?", False),
                         ("메모리를 가장 많이 할당받은 VM 5개는?", False), ("디스크를 가장 많이 할당받은 VM 5개", False),
                         ("응답 없는 호스트 있어?", True), ("호스트 연결 상태 보여줘", True), ("꺼진 호스트 있어?", True), ("호스트 전원 상태 보여줘", True),
                         ("여유 공간이 20% 미만인 데이터스토어 있어?", True), ("실패한 vMotion 있어?", True)):
            for tool in ("ops_query", "ops_top_n"):
                with self.subTest(q=q, tool=tool):
                    lab = self.down()
                    said = lab.ask(tool, q)
                    self.assertRegex(said["error"], "request_failed|license_read_failed")
                    self.assertEqual([c[0] for c in lab.calls], ["vcenter_query"] + [tool] * asked)
        # Operations down as well: vCenter's failure, not the exception.
        self.assertEqual(self.down(ops="down").ask("ops_query", "연결 끊긴 호스트 있어?")["error"], "request_failed")

    def test_which_answers_of_vcenter_are_failures(self):
        from brcm_mcp.handover import vcenter_unread
        ask, free = "연결 끊긴 호스트 있어?", "여유 공간이 20% 미만인 데이터스토어 있어?"
        for payload in ({"error": "query_failed"}, {"error": "vim_unavailable"}, {"ok": False, "status": 401}, {"ok": False, "status": 403}, {"ok": False, "status": 503}):
            with self.subTest(payload):
                self.assertTrue(vcenter_unread("host list", "ops_query", ask, payload))
                self.assertTrue(vcenter_unread("datastore usage now", "ops_query", free, payload))
                self.assertTrue(vcenter_unread("failed vmotion", "ops_query", "실패한 vMotion 있어?", payload))
                for why, source, q in (("host list", "ops_query", "유지보수 모드인 호스트 있어?"), ("sts certificate", "ops_query", "STS 인증서 만료일"),
                                       ("evaluation licence", "ops_query", "평가판으로 도는 호스트 있어?"), ("vm allocation ranking", "ops_top_n", "메모리를 가장 많이 할당받은 VM 5개"),
                                       ("network count", "nsx_query", "네트워크 몇 개야?"),
                                       # As before 12-28.
                                       ("host list", "nsx_query", ask), ("datastore usage now", "ops_query", "데이터스토어 사용률 80% 이상"), ("cluster list", "ops_query", "클러스터 목록")):
                    self.assertFalse(vcenter_unread(why, source, q, payload), q)
        for payload in (None, {"ok": True, "status": 200, "data": []}, {"error": "no_match"}, {"error": "not_found", "status": 404}):
            self.assertFalse(vcenter_unread("host list", "ops_query", ask, payload), payload)

    def test_which_answers_of_operations_state_the_fact(self):
        from brcm_mcp.handover import operations_knows
        for why, reply, want in (("host list", "esx11 vCenter disconnect 1회입니다.", True), ("host list", "Operations 의 호스트 목록입니다", False),
                                 ("host list", "호스트 4대 vCenter disconnect 알람 0건입니다(최근 30일).", False),
                                 ("datastore usage now", "여유 공간 20.0% 미만 1개", True), ("datastore usage now", "여유 공간 20.0GB 미만 1개", False),
                                 ("failed vmotion", "vMotion 실패 2건", True), ("failed vmotion", "vMotion 횟수 12", False)):
            with self.subTest(reply):
                self.assertIs(operations_knows(why, {"reply": reply}), want)
                self.assertFalse(operations_knows(why, {"error": "no_match", "reply": reply}))
        self.assertFalse(operations_knows("host list", None))


if __name__ == "__main__":
    unittest.main()
