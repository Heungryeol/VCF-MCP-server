"""The gateway serves every product's tools on one endpoint, and nothing else changes.

Runs offline: each product indexes its synthetic or bundled spec, and the
product hosts are fake names that are never contacted -- the calls used here
(list categories, search, server info without a probe) stay inside the index.
"""
import asyncio
import json
import re
import os
import pathlib
import socket
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
SERVERS = os.path.join(ROOT, "servers")
import _checkout  # noqa: E402,F401 - this checkout's sources first (#659 G-33)
from _caches import forget_tool_caches  # noqa: E402 - fastmcp's tool caches kept every lab built (#1118)
from _checkout import child_env  # noqa: E402
from _clock import still  # noqa: E402 - the clock out of two answers compared

BASE_ENV = {
    "VC_HOST": "vc.lab.test", "VC_USER": "u", "VC_PASSWORD": "p",
    "VC_SPEC_SOURCE": os.path.join(SERVERS, "vcenter-mcp", "specs", "mini-vcenter.yaml"),
    "NSX_HOST": "nsx.lab.test", "NSX_USER": "u", "NSX_PASSWORD": "p",
    "NSX_SPEC_SOURCE": os.path.join(SERVERS, "nsx-mcp", "specs", "mini-nsx.yaml"),
    "OPS_HOST": "ops.lab.test", "OPS_USER": "u", "OPS_PASSWORD": "p",
    "OPS_SPEC_SOURCE": os.path.join(SERVERS, "vcf-ops-mcp", "specs", "vcf-ops.json"),
    "MCP_API_TOKEN": "test-token",
    "BRCM_FLOW_LOG": "",
}
GATEWAY_KEYS = list(BASE_ENV) + ["API_HOST", "API_USER", "API_PASSWORD",
                                 "API_SPEC_SOURCE", "BRCM_BACKENDS", "LOGS_HOST",
                                 "MCP_LEAN_TOOLS", "MCP_INSTRUCTIONS", "FLEET_SDDC_MANAGERS",
                                 "FLEET_SDDC_USER", "FLEET_SDDC_PASSWORD"]


def _logs_installed():
    try:
        import logs_mcp  # noqa: F401
        return True
    except ImportError:
        return False


def _ni_installed():
    # A public snapshot may carry no ni-mcp, and an appliance built from it runs this file before it serves.
    try:
        import ni_mcp  # noqa: F401
        return True
    except ImportError:
        return False


def _vdefend_installed():
    # Not in the public snapshot either (1.1 ships avi and ni).
    try:
        import vdefend_mcp  # noqa: F401
        return True
    except ImportError:
        return False


class EnvCase(unittest.TestCase):
    """Give each test a clean environment holding only what it sets."""

    def setUp(self):
        forget_tool_caches()  # these tests build_all()/compose() a whole gateway each (#1118, _caches.py)
        self._saved = {k: os.environ.get(k) for k in GATEWAY_KEYS}
        for key in GATEWAY_KEYS:
            os.environ.pop(key, None)
        os.environ.update(BASE_ENV)

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def tool_names(mcp):
    from fastmcp import Client
    # Most tests here build their own small gateway inline and then ask it through these two helpers; emptying the
    # caches here lets every gateway built before this one go (#1118, _caches.py). `mcp` keeps its own adapters.
    forget_tool_caches()

    async def _list():
        async with Client(mcp) as client:
            return [t.name for t in await client.list_tools()]
    return asyncio.run(_list())


def call_tool(mcp, name, args):
    from fastmcp import Client
    from brcm_mcp import language
    # One call, no turn before it: the answer-language memory (language.py) must not carry over from another test.
    language._last.update(lang="ko", at=0.0)
    forget_tool_caches()  # as in tool_names: the gateways built before this one go (#1118)

    async def _call():
        async with Client(mcp) as client:
            result = await client.call_tool(name, args, raise_on_error=False)
            return "".join(getattr(c, "text", "") for c in result.content)
    return asyncio.run(_call())


def mock_env(**env):
    """os.environ with these values for the length of a `with`."""
    from unittest import mock
    return mock.patch.dict(os.environ, env)


class TestComposition(EnvCase):

    def build(self):
        from brcm_mcp.server import build_all, compose
        backends = build_all()
        return backends, compose(backends)

    def test_one_server_lists_the_tools_of_all_three_products(self):
        backends, mcp = self.build()
        self.assertEqual([b.spec.name for b in backends], ["vcenter", "nsx", "ops"])
        names = tool_names(mcp)
        for prefix in ("vcenter_", "nsx_", "ops_"):
            self.assertTrue(any(n.startswith(prefix) for n in names), prefix)
        for must in ("vcenter_query", "nsx_query", "ops_query",
                     "ops_get_metric", "ops_top_n"):
            self.assertIn(must, names)

    def test_no_tool_name_is_registered_twice(self):
        _, mcp = self.build()
        names = tool_names(mcp)
        self.assertEqual(len(names), len(set(names)))

    def test_every_tool_belongs_to_exactly_one_product(self):
        _, mcp = self.build()
        for name in tool_names(mcp):
            owners = [p for p in ("vcenter_", "nsx_", "ops_") if name.startswith(p)]
            self.assertEqual(len(owners), 1, name)

    def test_the_gateway_lists_the_same_tools_each_product_lists_alone(self):
        backends, mcp = self.build()
        combined = set(tool_names(mcp))
        alone = set()
        for backend in backends:
            alone |= set(tool_names(backend.mcp))
        self.assertEqual(combined, alone)

    def test_ops_host_alone_is_enough_to_load_operations(self):
        # Regression: the alias used to be applied after the "is it
        # configured?" check, so OPS_HOST without API_HOST skipped the product.
        os.environ.pop("API_HOST", None)
        backends, _ = self.build()
        self.assertIn("ops", [b.spec.name for b in backends])

    def test_a_product_without_its_host_is_left_out_not_fatal(self):
        os.environ.pop("NSX_HOST", None)
        backends, mcp = self.build()
        self.assertEqual([b.spec.name for b in backends], ["vcenter", "ops"])
        self.assertFalse(any(n.startswith("nsx_") for n in tool_names(mcp)))

    def test_brcm_backends_picks_products_explicitly(self):
        os.environ["BRCM_BACKENDS"] = "ops"
        backends, mcp = self.build()
        self.assertEqual([b.spec.name for b in backends], ["ops"])
        self.assertTrue(all(n.startswith("ops_") for n in tool_names(mcp)))

    def test_lean_mode_still_reaches_every_product(self):
        os.environ["MCP_LEAN_TOOLS"] = "true"
        _, mcp = self.build()
        names = set(tool_names(mcp))
        for must in ("vcenter_query", "nsx_query", "ops_query"):
            self.assertIn(must, names)
        self.assertNotIn("nsx_invoke_api", names)

    def test_a_call_reaches_the_product_that_owns_the_tool(self):
        _, mcp = self.build()
        nsx = call_tool(mcp, "nsx_list_categories", {})
        vc = call_tool(mcp, "vcenter_list_categories", {})
        self.assertNotEqual(nsx, vc)
        self.assertTrue(nsx and vc)

    def test_short_instructions_name_every_product(self):
        os.environ["MCP_INSTRUCTIONS"] = "short"
        backends, _ = self.build()
        from brcm_mcp.server import build_instructions
        text = build_instructions(backends)
        for word in ("vCenter", "NSX", "Operations", "vcenter_", "nsx_", "ops_"):
            self.assertIn(word, text)

    def test_instructions_none_sends_nothing(self):
        os.environ["MCP_INSTRUCTIONS"] = "none"
        backends, _ = self.build()
        from brcm_mcp.server import build_instructions
        self.assertIsNone(build_instructions(backends))

    def test_a_product_that_fails_to_build_does_not_stop_the_others(self):
        # Refactor review 2026-10-16: build_all's "skip the broken one" had no test.
        from unittest import mock
        for target in ("nsx_mcp.config.Config.from_env", "nsx_mcp.server.load_index",
                       "nsx_mcp.server.build_server"):
            with self.subTest(failing=target), mock.patch(target, side_effect=RuntimeError("broken")):
                with self.assertLogs("brcm_mcp", "ERROR"):
                    backends, mcp = self.build()
                self.assertEqual([b.spec.name for b in backends], ["vcenter", "ops"])
                names = tool_names(mcp)
                self.assertFalse(any(n.startswith("nsx_") for n in names))
                self.assertIn("vcenter_query", names)
                self.assertIn("ops_query", names)

    def test_the_gateway_starts_when_vcenter_server_does_not_import(self):
        # QA 2026-10-16: main() imported its port/route helpers from
        # vcenter_mcp.server, so a vCenter that fails to import stopped the
        # whole gateway (CLAUDE.md rule 3).
        from unittest import mock
        from brcm_mcp import server
        with mock.patch.dict(sys.modules, {"vcenter_mcp.server": None}):
            with self.assertLogs("brcm_mcp", "ERROR"):
                backends, mcp = self.build()
            self.assertEqual([b.spec.name for b in backends], ["nsx", "ops"])
            self.assertIn("nsx_query", tool_names(mcp))
            with mock.patch("uvicorn.run") as run, self.assertLogs("brcm_mcp", "INFO"):
                code = server.main(["--host", "127.0.0.1", "--port", str(free_port())])
        self.assertEqual(code, 0)
        run.assert_called_once()
        self.assertIsNone(server._port_in_use("127.0.0.1", free_port()))
        self.assertTrue(server._mounted_paths(object()))

    def test_an_empty_api_host_does_not_hide_ops_host(self):
        # QA 2026-10-16: "API_HOST=" left from a template counted as set, so
        # OPS_HOST was not copied and Operations was skipped -- while the fleet,
        # which treats empty as unset, signed in to OPS_HOST.
        os.environ["API_HOST"] = ""
        backends, _ = self.build()
        self.assertIn("ops", [b.spec.name for b in backends])
        self.assertEqual(os.environ["API_HOST"], "ops.lab.test")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class TestOneHttpEndpoint(EnvCase):
    """The deployed shape: one process, one port, one token."""

    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        env = dict(os.environ)
        env.update(BASE_ENV)
        env["MCP_PORT"] = str(cls.port)
        env["MCP_HOST"] = "127.0.0.1"
        cls.proc = subprocess.Popen(
            [sys.executable, "-m", "brcm_mcp.server", "--log-level", "WARNING"],
            env=child_env(env), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/healthz", timeout=1)
                return
            except Exception:
                if cls.proc.poll() is not None:
                    raise RuntimeError(cls.proc.stderr.read().decode()[-2000:])
                time.sleep(0.3)
        raise RuntimeError("gateway did not come up")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=10)

    def rpc(self, method, params=None, token="test-token"):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                           "params": params or {}}).encode()
        headers = {"Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        if token:
            headers["Authorization"] = f"Apikey {token}"
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/mcp",
                                     data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode()
        for line in raw.splitlines():          # SSE framing, if any
            if line.startswith("data:"):
                return json.loads(line[5:])
        return json.loads(raw)

    def test_health_answers_without_a_token(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/healthz") as resp:
            self.assertEqual(resp.status, 200)

    def test_the_endpoint_refuses_a_request_without_the_token(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.rpc("tools/list", token=None)
        self.assertEqual(caught.exception.code, 401)

    def test_tools_list_over_http_carries_all_three_products(self):
        names = [t["name"] for t in self.rpc("tools/list")["result"]["tools"]]
        for prefix in ("vcenter_", "nsx_", "ops_"):
            self.assertTrue(any(n.startswith(prefix) for n in names), prefix)

    def test_a_tool_call_over_http_returns_that_products_answer(self):
        result = self.rpc("tools/call", {"name": "ops_list_categories",
                                         "arguments": {}})["result"]
        self.assertFalse(result.get("isError"), result)
        self.assertTrue(result["content"][0]["text"])



class TestAlertTopicNamesTheIncidentAlert(unittest.TestCase):
    """159 Open WebUI, 2026-10-22: "NTP 알림 관련 로그 보여줘" asks for logs, so it stays with logs_incident --
    which ignored NTP and analysed the most severe alert ("Objects are not receiving data from adapter
    instance", ks-ops logs 10-09); the agent then said no NTP alert existed while "NTP Servers are not
    reachable" was ACTIVE on two Operations nodes. The gateway gives logs_incident the topic as `alert`."""

    MOUNTED = {"ops_query", "logs_query"}

    def build(self, incident):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        ops, logs = FastMCP("ops"), FastMCP("logs")
        self.calls = calls = []

        @ops.tool(name="ops_query")
        async def ops_query(request: str, name: str = ""):
            calls.append(("ops_query", ""))
            return {"status": "ok", "ok": True, "reply": "알림 1건"}

        @logs.tool(name="logs_incident")
        async def logs_incident(request: str, name: str = "", alert: str = ""):
            calls.append(("logs_incident", alert))
            return await incident(request, name, alert)

        parent = FastMCP("brcm")
        for m in (ops, logs):
            parent.mount(m)
        parent.add_middleware(make_middleware(self.MOUNTED))
        return parent

    def test_the_topic_word_becomes_the_alert(self):
        from brcm_mcp.handover import topic_alert
        for q, want in (("NTP 알림 관련 로그 보여줘", "ntp"), ("NTP 알림 원인 로그 분석해줘", "ntp"),
                        ("esx08 NTP 알림 관련 로그 보여줘", "ntp"), ("라이선스 알림 관련 로그 보여줘", "licens"),
                        ("License 알림 원인 로그 분석", "licens"),
                        # The fragment's stem (QA #55): licensing / licenses are the license topic too.
                        ("logs for licensing alerts", "licens"), ("licenses alert 로그", "licens"),
                        ("NTP 경고 로그 보여줘", "ntp"),
                        # Unchanged: no topic, no alert word, a daemon not the alert, two topics.
                        ("가장 심각한 알림 원인 로그 분석", ""), ("esx08 알림 원인 로그 분석", ""),
                        ("어젯밤 무슨 일 있었어?", ""), ("ks-ops 로그에 오류 있어?", ""),
                        ("NTP 로그 보여줘", ""), ("ntpd 서비스 알림 로그", ""), ("NTP 랑 라이선스 알림 로그", "")):
            with self.subTest(q=q):
                self.assertEqual(topic_alert(q), want)

    def test_the_middleware_passes_it_and_keeps_an_explicit_alert(self):
        async def echo(request, name, alert):
            return {"status": "ok", "ok": True, "reply": f"alert={alert!r}"}
        parent = self.build(echo)
        self.assertIn("alert='ntp'", call_tool(parent, "logs_incident", {"request": "NTP 알림 관련 로그 보여줘"}))
        self.assertIn("alert='Clock'", call_tool(parent, "logs_incident",
                                                 {"request": "NTP 알림 관련 로그 보여줘", "alert": "Clock"}))
        for q in ("가장 심각한 알림 원인 로그 분석", "esx08 알림 원인 로그 분석", "어젯밤 무슨 일 있었어?"):
            with self.subTest(q=q):
                self.assertIn("alert=''", call_tool(parent, "logs_incident", {"request": q}))
        # Asked of ops_query, the alert+logs hand-over carries it too.
        self.calls.clear()
        call_tool(parent, "ops_query", {"request": "NTP 알림 관련 로그 분석해줘"})
        self.assertEqual(self.calls, [("logs_incident", "ntp")])
        # 경고 next to a topic is an alert from either tool (QA #55: asked of ops_query it went to logs_query);
        # without a topic it stays a log level ("vCenter 경고 로그" = warning lines).
        from brcm_mcp.handover import pre_route
        mounted = {"ops_query", "logs_query", "vcenter_query"}
        self.assertEqual(pre_route("ops_query", "NTP 경고 로그 보여줘", {}, None, mounted)[0],
                         ("logs_incident", "alert+logs"))
        self.assertEqual(pre_route("vcenter_query", "vCenter 경고 로그 보여줘", {}, None, mounted),
                         [("logs_query", "log lines")])

    @unittest.skipUnless(_logs_installed(), "logs_mcp not installed")
    def test_logs_incident_analyses_the_ntp_alert_or_says_there_is_none(self):
        """End to end with the real logs service over its test fixtures (servers/vcf-logs-mcp/tests)."""
        import importlib
        logs_tests = os.path.join(os.path.dirname(__file__), "..", "..", "servers", "vcf-logs-mcp", "tests")
        saved = list(sys.path)
        sys.path[:0] = [os.path.abspath(logs_tests)]
        try:
            tl = importlib.import_module("test_logs")
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"logs tests not importable: {exc}")
        finally:
            sys.path[:] = saved
        from logs_mcp.config import Config
        from logs_mcp.patterns import PatternIndex
        from logs_mcp.service import LogsService
        worst = {"alertId": "w", "alertDefinitionName": "Objects are not receiving data from adapter instance",
                 "alertLevel": "CRITICAL", "status": "ACTIVE", "resourceId": "h8", "startTimeUTC": tl.NOW - 30 * tl.MIN}
        ntp = {"alertId": "n", "alertDefinitionName": "NTP Servers are not reachable", "alertLevel": "WARNING",
               "status": "ACTIVE", "resourceId": "node", "startTimeUTC": tl.NOW - 10 * tl.MIN}
        # The lab's NTP alert sits on Operations' own node (QA #55), not on a host.
        resources = tl.RESOURCES + [tl.R("node", "VCF Operations Node-ks-ops", "vC-Ops-Node")]
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p",
                     product_hosts={"operations": "ks-ops.rainbow.lab"}, adapter_hosts=["ks-collector.rainbow.lab"])
        for alerts, want, gone in (([worst, ntp], "Operations 노드·Cloud Proxy(ks-ops, ks-collector)에서 읽음",
                                    "Objects are not receiving"),
                                   ([worst], "'ntp': 0건", "Objects are not receiving")):
            svc = LogsService(cfg, PatternIndex.load([]), tl.FakeClient(alerts=alerts, resources=resources))

            async def incident(request, name, alert):
                return await svc.incident(request, name=name, alert=alert)
            text = call_tool(self.build(incident), "logs_incident", {"request": "NTP 알림 관련 로그 보여줘"})
            with self.subTest(alerts=len(alerts)):
                self.assertIn(want, text)
                self.assertNotIn(gone, text)


class TestAlertLogsGoToIncident(unittest.TestCase):
    """First lab, 2026-10-15: "심각 알람 난 객체의 관련 로그 분석해줘" went to
    ops_query, which listed the alert and dropped the logs half."""

    def setUp(self):
        from typing import Any, Dict
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        self.calls = calls = []
        ops, logs = FastMCP("ops"), FastMCP("logs")

        @ops.tool(name="ops_query")
        async def ops_query(request: str, name: str = "") -> Dict[str, Any]:
            calls.append("ops_query")
            return {"status": "ok", "ok": True, "reply": "알림 1건"}

        @logs.tool(name="logs_query")
        async def logs_query(request: str, name: str = ""):
            calls.append("logs_query")
            return {"status": "ok", "ok": True, "reply": "로그"}

        @logs.tool(name="logs_incident")
        async def logs_incident(request: str, name: str = "", alert: str = ""):
            calls.append("logs_incident")
            return {"status": "ok", "ok": True, "reply": "알림과 로그"}

        self.parent = FastMCP("brcm")
        for m in (ops, logs):
            self.parent.mount(m)
        self.parent.add_middleware(make_middleware({"ops_query", "logs_query"}))

    def test_alert_and_logs_in_one_sentence_reads_logs_incident(self):
        text = call_tool(self.parent, "ops_query", {"request": "심각 알람 난 객체의 관련 로그 분석해줘"})
        self.assertIn("알림과 로그", text)
        self.assertEqual(self.calls, ["logs_incident"])
        self.assertNotIn("Output validation error", text)

    def test_an_alert_topic_question_asked_of_logs_goes_to_ops_alert_detail(self):
        """159 Open WebUI, 2026-10-22: the agent sent "지난 24시간 NTP 알림 왜 떠?" to logs_incident, which picked
        the most severe alert ("Objects are not receiving data …") and ignored NTP; "지난 30일 라이선스 알림 왜
        떴어?" came back as "라이선스 알림 기록을 찾지 못했습니다" though one was active. Operations' alert detail
        answers an alert topic it knows; the sentence goes there unchanged."""
        from brcm_mcp.handover import pre_route
        mounted = {"ops_query", "logs_query", "logs_incident", "logs_correlate", "vcenter_query", "nsx_query"}
        for q in ("지난 24시간 NTP 알림 왜 떠?", "어젯밤 NTP 알림 왜 떴어?", "지난달 NTP 알림 원인",
                  "지난 30일 라이선스 알림 왜 떴어?", "데이터스토어 디스크 경고 왜 떠?",
                  "Why does the NTP Servers are not reachable alert keep firing?"):
            for src in ("logs_incident", "logs_query"):
                with self.subTest(q=q, src=src):
                    self.assertEqual(pre_route(src, q, {}, None, mounted), [("ops_query", "alert detail")])
            with self.subTest(q=q, src="ops_query"):
                self.assertEqual(pre_route("ops_query", q, {}, None, mounted), [])
        # Logs asked for, no known topic, or no alert: stays with logs.
        for q in ("가장 심각한 알림 원인 로그 분석", "esx08 알림 원인 로그 분석", "NTP 알림 관련 로그 보여줘",
                  "어젯밤 무슨 일 있었어?", "esx08 메모리 알림 왜 떠?", "NTP 알림 설정 방법"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("logs_incident", q, {}, None, mounted), [])
        text = call_tool(self.parent, "logs_incident", {"request": "지난 24시간 NTP 알림 왜 떠?"})
        self.assertIn("알림 1건", text)
        self.assertEqual(self.calls, ["ops_query"])

    def test_an_alert_list_asked_of_logs_query_goes_to_operations(self):
        """#234 (159 11-03 16:30): "활성 알림 보여줘" sent to logs_query was answered as the last 24 hours' log summary.
        A's four boundaries (11-04): vCenter's alarm words keep their route, a log word keeps the search, logs_incident
        (alert + logs) is untouched, a how-to or cause is not a list."""
        from brcm_mcp.handover import pre_route
        mounted = {"ops_query", "logs_query", "logs_incident", "logs_correlate", "vcenter_query", "nsx_query"}
        for q in ("활성 알림 보여줘", "지금 떠 있는 알람 보여줘", "esx08 알림 현황", "심각 알림 목록 보여줘", "현재 알람 보여줘",
                  "List all CRITICAL alerts", "경보를 심각도별로 집계해줘"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("logs_query", q, {}, None, mounted), [("ops_query", "alert list")])
        for q in ("vCenter 알람 보여줘", "트리거된 알람 목록 보여줘", "esx08 알림 관련 로그 보여줘", "지난 24시간 오류 로그 보여줘",
                  "NSX 알람 보여줘", "알림 조치 방법", "esx08 알림 왜 떴어?"):
            with self.subTest(q=q):
                self.assertNotIn(("ops_query", "alert list"), pre_route("logs_query", q, {}, None, mounted), q)
        for q in ("활성 알림 보여줘", "esx08 알림 현황"):
            with self.subTest(q=q, src="logs_incident"):
                self.assertNotIn(("ops_query", "alert list"), pre_route("logs_incident", q, {}, None, mounted), q)

    def test_how_to_set_alerts_up_asked_of_logs_query_goes_to_the_documents(self):
        """#659 G-07 (#372 4): "알림 설정 방법" asked of logs_query was answered with the 24-hour log summary. Operations says
        the documents answer it; vCenter with the KB opens "Setup Syslog Configuration" for the syslog sentence (the bare
        one opens a mail-server page of VCF Operations for networks -- the documents' ranking, #659 follow-up)."""
        from brcm_mcp.handover import ALERT_SETUP as KB_HOWTO, pre_route
        mounted = {"ops_query", "logs_query", "logs_incident", "logs_correlate", "vcenter_query", "nsx_query"}
        for q in ("알림 설정 방법", "syslog 알림 설정 방법", "알람 설정 방법 알려줘", "경보 설정하는 법", "알림 규칙 만드는 방법",
                  "알림 메일 설정 방법", "how to configure alert definitions", "알림 설정 어떻게 해?"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("logs_query", q, {}, None, mounted), [("vcenter_query", KB_HOWTO)])
        self.assertEqual(pre_route("logs_query", "NSX 알람 설정 방법", {}, None, mounted), [("nsx_query", KB_HOWTO)])
        # main's answers: an alert's fix, a cause, lines asked for, no how-to, Operations' own subject, logs_incident.
        for q, route in (("알림 조치 방법", []), ("알림 해결 방법", []), ("알림 설정이 왜 안 돼", []), ("NTP 알림 설정 방법", []),
                         ("알림 설정 오류 원인 해결 방법", []), ("syslog 알림 설정", [("ops_query", "alert list")]),
                         ("알림 설정 변경 이력", [("ops_query", "alert list")])):
            with self.subTest(q=q):
                self.assertEqual(pre_route("logs_query", q, {}, None, mounted), route)
        self.assertEqual(pre_route("logs_incident", "알림 설정 방법", {}, None, mounted), [])
        # The documents are searched by the sentence: a `name` the model lifted does not travel (it turns vCenter into that object's state).
        import test_issues as TIS
        lab = TIS.Lab()
        lab.ask("logs_query", "알림 설정 방법", name="esx08")
        self.assertEqual(lab.calls[0], ("vcenter_query", "알림 설정 방법", ""))
        # Refused by the documents' tool (vCenter's roadmap: "call ops_query", and ops_query sends it back -- R760-4), logs_query
        # answers as on main: no loop. The lab's vCenter has no KB, so it refuses all three.
        import test_issues as TIS
        for q, calls in (("Log Insight 알림 설정 방법", ["vcenter_query", "logs_query"]), ("알림 설정 방법", ["vcenter_query", "logs_query"]),
                         # Something after the settings but asking words: not this route at all (R760-4).
                         ("알림 설정 방법 말고 진행 중 알림 보여줘", ["logs_query"]), ("알림 설정 변경 로그 확인 방법", ["logs_query"])):
            with self.subTest(q=q):
                lab = TIS.Lab()
                out = lab.ask("logs_query", q)
                self.assertEqual([c[0] for c in lab.calls], calls)
                self.assertNotEqual(out.get("error"), "not_available_yet")
                self.assertTrue(str(out.get("reply") or "").startswith("로그(Logs)"), out)

    def test_g57_the_polite_and_spaced_endings_of_the_setup_how_to_go_to_the_documents(self):
        """#768 G-57: "알림 설정 방법 알려 주세요", "… 알려줄래?", "… 뭐예요", "… 궁금해" had a tail word _SETUP_TAIL did not know,
        and logs_query answered its 24-hour summary -- the symptom of G-07. The neighbours keep main's routes."""
        from brcm_mcp.handover import ALERT_SETUP as KB_HOWTO, pre_route
        mounted = {"ops_query", "logs_query", "logs_incident", "logs_correlate", "vcenter_query", "nsx_query"}
        for q in ("알림 설정 방법 알려 주세요", "알림 설정 방법 알려줘요", "알림 설정 방법 알려줄래?", "알림 설정 방법이 뭐예요",
                  "알림 설정 방법 궁금해", "알림 설정 방법이 궁금해요", "알림 설정 어떻게 하는지 알려 주세요",
                  "알림 규칙 만드는 방법 알려 주세요", "syslog 알림 설정 방법 알려 주세요", "알람 설정 방법 가르쳐주세요"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("logs_query", q, {}, None, mounted), [("vcenter_query", KB_HOWTO)])
        self.assertEqual(pre_route("logs_query", "NSX 알람 설정 방법 알려 주세요", {}, None, mounted), [("nsx_query", KB_HOWTO)])
        # main's answers: an alert list, a cause, something else asked about the settings.
        for q, route in (("알림 목록 알려 주세요", [("ops_query", "alert list")]), ("진행 중 알림 알려줘요", [("ops_query", "alert list")]),
                         ("최근 알림 알려줄래?", [("ops_query", "alert list")]), ("알림 설정 알려 주세요", [("ops_query", "alert list")]),
                         ("알림 원인 알려 주세요", []), ("알림 원인이 뭐예요", []), ("알림 왜 떠요 궁금해", []),
                         ("알림 설정 변경 로그 확인 방법 알려 주세요", []), ("알림 설정 변경 이력 어떻게 봐?", [])):
            with self.subTest(q=q):
                self.assertEqual(pre_route("logs_query", q, {}, None, mounted), route)

    def test_a_continuation_said_with_its_list_noun_is_a_continuation(self):
        """#659 G-07 (#372 4): "알림 나머지 보여줘" after an alert list answered the first page again -- no product pages on
        it. Asked as the bare continuation only when the noun names the list the last question asked for, of the product that
        answered it (review R760-2: matched on the product alone, "알람 나머지" after a VM list went on with the VMs)."""
        from brcm_mcp.handover import bare_continuation
        for q, product, listed, bare in (
                ("알림 나머지 보여줘", "ops", "진행 중 알림 보여줘", "나머지 보여줘"),
                ("알림 목록 나머지 보여줘", "ops", "esx08 알림 현황", "나머지 보여줘"),
                ("알림은 나머지 보여줘", "ops", "진행 중 알림 보여줘", "나머지 보여줘"),      # a particle on the noun
                ("알림의 나머지 보여줘", "ops", "진행 중 알림 보여줘", "나머지 보여줘"),
                ("알람 나머지 보여줘", "vcenter", "트리거된 알람 보여줘", "나머지 보여줘"),
                ("VM 목록 나머지 보여줘", "vcenter", "VM 목록 보여줘", "나머지 보여줘"),
                ("로그 다음 10줄 보여줘", "logs", "esx11 로그 보여줘", "다음 10줄 보여줘"),
                ("결과 더 보여줘", "ops", "진행 중 알림 보여줘", "나머지 보여줘"),
                # The tail goes as the words every product pages on; only a tail with a number says how much (R760r3-1).
                ("VM next", "vcenter", "VM 목록 보여줘", "나머지 보여줘"), ("알림 continue", "ops", "진행 중 알림 보여줘", "나머지 보여줘"),
                ("VM 나머지 15개 보여줘", "vcenter", "VM 목록 보여줘", "나머지 15개 보여줘")):
            with self.subTest(q=q):
                self.assertEqual(bare_continuation(q, product, listed), bare)
        # Operations' alert answer that promised more stands for the alert noun even when the question did not say it.
        self.assertEqual(bare_continuation("알림 나머지 보여줘", "ops", "WARNING 보여줘", ops_alerts=True), "나머지 보여줘")
        # Another kind of list, another product's, no question before, no list noun, a filter, a new question, or bare.
        for q, product, listed in (("알람 나머지 보여줘", "vcenter", "VM 목록 보여줘"), ("호스트 나머지 보여줘", "ops", "진행 중 알림 보여줘"),
                                   ("VM 목록 나머지 보여줘", "ops", "진행 중 알림 보여줘"), ("알림 나머지 보여줘", "ops", "클러스터 용량 남은 기간 보여줘"),
                                   ("VM 계속 보여줘", "vcenter", "트리거된 알람 보여줘"), ("알림 나머지 보여줘", "ops", None),
                                   ("결과 나머지 보여줘", "ops", None), ("알림 나머지 보여줘", "logs", "esx08 알림 로그"),
                                   ("알림은 나머지 보여줘", "ops", "VM 목록 보여줘"), ("esx08 나머지 보여줘", "ops", "esx08 알림 현황"),
                                   ("심각 알림 나머지 보여줘", "ops", "진행 중 알림 보여줘"), ("알림 나머지는 무시해도 돼?", "ops", "진행 중 알림 보여줘"),
                                   ("다음 알림 보여줘", "ops", "진행 중 알림 보여줘"), ("나머지 보여줘", "ops", "진행 중 알림 보여줘")):
            with self.subTest(q=q, product=product, listed=listed):
                self.assertEqual(bare_continuation(q, product, listed), "")
        import test_issues as TIS
        plain = TIS.Lab()
        plain.ask("ops_query", "진행 중 알림 보여줘")
        want = [still(plain.ask("ops_query", "나머지 보여줘")["reply"]) for _ in range(2)]
        for tool in ("ops_query", "logs_query"):        # logs_query: moved to the product that answered last, as "나머지" is
            with self.subTest(tool=tool):
                said = TIS.Lab()
                said.ask("ops_query", "진행 중 알림 보여줘")
                self.assertEqual([still(said.ask(tool, "알림 나머지 보여줘")["reply"]) for _ in range(2)], want)
                self.assertEqual([c[1] for c in said.calls[-2:]], ["나머지 보여줘", "나머지 보여줘"])
        # A list shown whole has nothing to continue (R760r2-2): four hosts, a one-page alarm table -- as said, as on main.
        from brcm_mcp.handover import offers_more
        self.assertTrue(offers_more({"ok": True, "next": ["나머지 보여줘"]}))
        self.assertTrue(offers_more({"ok": True, "reply": "IMMEDIATE 3건, WARNING 4건은 '나머지 보여줘' 로."}))
        self.assertTrue(offers_more({"ok": True, "reply": "다음 3줄을 보려면 '다음 10줄 보여줘'."}))
        self.assertTrue(offers_more({"ok": True, "page": "16-30 of 188"}))
        self.assertFalse(offers_more({"ok": True, "page": "181-188 of 188"}))
        self.assertFalse(offers_more({"ok": True, "next": ["esx09 상세 정보"]}))
        self.assertFalse(offers_more({"error": "no_match", "next": ["나머지 보여줘"]}))
        for steps in ((("vcenter_query", "호스트 목록 보여줘"), ("vcenter_query", "호스트 목록 나머지 보여줘")),
                      (("ops_query", "진행 중 알림 보여줘"), ("vcenter_query", "트리거된 알람 보여줘"), ("ops_query", "알림 나머지 보여줘"))):
            with self.subTest(steps=steps):
                lab = TIS.Lab()
                for tool, q in steps:
                    lab.ask(tool, q)
                self.assertEqual(lab.calls[-1][:2], steps[-1])
        # What the list is lives as long as the list (review R760r2-4): a bare continuation keeps it, so the third page is
        # still the alerts'; the question label is read off; a question that failed leaves no list behind.
        lab = TIS.Lab()
        for q in ("Q2 진행 중 알림 보여줘", "나머지 보여줘", "Q4 알림 나머지 보여줘"):
            lab.ask("ops_query", q)
        self.assertEqual([c[1] for c in lab.calls], ["진행 중 알림 보여줘", "나머지 보여줘", "나머지 보여줘"])
        lab = TIS.Lab()                                  # no Operations alert promise to lean on: the list itself
        for q in ("VM 목록 보여줘", "나머지 보여줘", "VM 나머지 보여줘"):
            lab.ask("vcenter_query", q)
        self.assertEqual([c[1] for c in lab.calls], ["VM 목록 보여줘", "나머지 보여줘", "나머지 보여줘"])
        # A list paged to its end has nothing left: the third page offered no more, so "알림 나머지" is main's again (R760r3-2).
        lab = TIS.Lab()
        for q in ("진행 중 알림 보여줘", "나머지 보여줘", "나머지 보여줘", "알림 나머지 보여줘"):
            lab.ask("ops_query", q)
        self.assertEqual(lab.calls[-1][1], "알림 나머지 보여줘")
        # Through the products, "VM next" and "알림 continue" are the next page, not no_match (R760r3-1).
        # The two answers are compared whole, and Operations' alert pages carry a gantt whose title and red line read
        # the chart clock (HH:MM): a minute that turned between them failed this in CI (01:12 vs 01:13). The clock
        # is pinned to one reading per pair rather than masked, so a page that differs in its alert times still fails.
        from unittest import mock as _mock
        from brcm_mcp import charts as _charts
        for tool, first, q in (("vcenter_query", "VM 목록 보여줘", "VM next"), ("vcenter_query", "VM 목록 보여줘", "VM 더"),
                               ("ops_query", "진행 중 알림 보여줘", "알림 continue")):
            with self.subTest(q=q), _mock.patch.object(_charts, "now", return_value=_charts.now()):
                answers = []
                for said in (q, "나머지 보여줘"):          # one after the other: Operations' page memory is one per process
                    lab = TIS.Lab()
                    lab.ask(tool, first)
                    answers.append(lab.ask(tool, said))
                self.assertEqual(answers[0], answers[1])
        failed = TIS.Lab()
        failed.ask("ops_query", "진행 중 알림 보여줘")
        failed.text("ops_query", "zzqx qqzz")                       # no_match: answered nothing
        failed.ask("ops_query", "알림 나머지 보여줘")
        self.assertEqual(failed.calls[-1][1], "알림 나머지 보여줘")
        # The review's six (R760-2), through the products: the sentence goes on as it was said, as on main.
        for steps in ((("vcenter_query", "VM 목록 보여줘"), ("ops_query", "알람 나머지 보여줘")),
                      (("ops_query", "진행 중 알림 보여줘"), ("vcenter_query", "호스트 나머지 보여줘")),
                      (("ops_query", "진행 중 알림 보여줘"), ("ops_query", "VM 목록 나머지 보여줘")),
                      (("ops_query", "클러스터 용량 남은 기간 보여줘"), ("ops_query", "알림 나머지 보여줘")),
                      (("vcenter_query", "트리거된 알람 보여줘"), ("vcenter_query", "VM 계속 보여줘")),
                      (("ops_query", "알림 나머지 보여줘"),)):
            with self.subTest(steps=steps):
                lab = TIS.Lab()
                for tool, q in steps:
                    lab.ask(tool, q)
                self.assertEqual(lab.calls[-1][:2], steps[-1])

    def test_an_alert_named_after_vcenter_is_still_an_operations_alert_list(self):
        """#659 G-06 (#372 2): "Host has lost connection to vCenter Server 알림 어떤 호스트에서 났어?" stayed with logs_query --
        the vCenter-alarm boundary read the "vCenter" inside the alert's own name. A run of four or more English words
        with no alarm/list word is the name and is read without; "vCenter 알람", "show me vCenter alarms" keep the word."""
        from brcm_mcp.handover import pre_route
        mounted = {"ops_query", "logs_query", "logs_incident", "logs_correlate", "vcenter_query", "nsx_query"}
        for q in ("Host has lost connection to vCenter Server 알림 어떤 호스트에서 났어?", "vCenter Server is down 알림 대상",
                  "VM is not protected by vSphere HA 알림", "Host connection and power state 알림 어떤 호스트야?", "esx08 알림 현황"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("logs_query", q, {}, None, mounted), [("ops_query", "alert list")])
        # Review R750r2-2: the product's name leading the run, or not its object, says whose alarms -- vCenter's.
        for q in ("vCenter 알람 보여줘", "vCenter 알림 현황", "vCenter Server 알림 현황", "show me vCenter alarms",
                  "show vCenter triggered alarms please", "트리거된 vCenter Server certificate status 알림",
                  "vCenter Host connection and power state 알람 떴어?", "vCenter의 Host connection and power state 알람",
                  "VMware vCenter Server Appliance 알람 보여줘", "ks-vcs9 vCenter Server Appliance 에 뜬 알람",
                  "vCenter Server Appliance health 알람 보여줘", "in vCenter Server Appliance 알람 있어?",
                  "vSphere HA host status 알림 현황"):
            with self.subTest(q=q):
                self.assertNotIn(("ops_query", "alert list"), pre_route("logs_query", q, {}, None, mounted), q)

    def test_an_alert_list_asked_in_capitals_goes_to_operations_too(self):
        """B1 (refactor 2026-11-09): _ALERT_WORD had no re.I and the alert-list rung ran it on the sentence as typed,
        so "alert 현황 보여줘" went to Operations while "Alert 현황 보여줘", "ALERT 목록", "활성 Alarm 보여줘" stayed
        with logs_query and came back as the 24-hour log summary -- #234's symptom, by spelling."""
        from brcm_mcp.handover import pre_route
        mounted = {"ops_query", "logs_query", "logs_incident", "logs_correlate", "vcenter_query", "nsx_query"}
        for q in ("alert 현황 보여줘", "Alert 현황 보여줘", "ALERT 목록", "활성 Alarm 보여줘", "List all Alerts"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("logs_query", q, {}, None, mounted), [("ops_query", "alert list")])

    def test_log_lines_asked_of_a_product_tool_read_logs_query(self):
        text = call_tool(self.parent, "ops_query", {"request": "NSX 지난 1시간 오류 로그 보여줘"})
        self.assertIn("로그", text)
        self.assertEqual(self.calls, ["logs_query"])
        call_tool(self.parent, "ops_query", {"request": "로그 번들 수집 방법"})
        self.assertEqual(self.calls, ["logs_query", "ops_query"])

    def test_a_failing_logs_incident_falls_back_to_logs_query(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        calls = []
        ops, logs = FastMCP("ops"), FastMCP("logs")

        @ops.tool(name="ops_query")
        async def ops_query(request: str, name: str = ""):
            calls.append("ops_query")
            return {"status": "ok", "ok": True, "reply": "알림 1건"}

        @logs.tool(name="logs_query")
        async def logs_query(request: str, name: str = ""):
            calls.append("logs_query")
            return {"status": "ok", "ok": True, "reply": "로그 줄"}

        @logs.tool(name="logs_incident")
        async def logs_incident(request: str, name: str = "", alert: str = ""):
            calls.append("logs_incident")
            raise RuntimeError("bug")

        parent = FastMCP("brcm")
        for m in (ops, logs):
            parent.mount(m)
        parent.add_middleware(make_middleware({"ops_query", "logs_query"}))
        text = call_tool(parent, "ops_query", {"request": "심각 알람 난 객체의 관련 로그 분석해줘"})
        self.assertIn("로그 줄", text)
        self.assertEqual(calls, ["logs_incident", "logs_query"])

    def test_an_alert_question_without_logs_stays_with_operations(self):
        call_tool(self.parent, "ops_query", {"request": "심각 알람 보여줘"})
        call_tool(self.parent, "ops_query", {"request": "알람 syslog 설정 보여줘"})
        self.assertEqual(self.calls, ["ops_query", "ops_query"])


class TestVsan(EnvCase):
    """vSAN (2026-10-15): the maintenance-mode pre-check is vcenter_query's, vSAN
    state is ops_query's. The separate vsan_* module was retired the same day."""

    def test_no_vsan_tools_are_listed(self):
        from brcm_mcp.server import build_all, compose
        backends = build_all()
        self.assertNotIn("vsan", [b.spec.name for b in backends])
        self.assertFalse(any(n.startswith("vsan_") for n in tool_names(compose(backends))))

    def test_a_relationship_or_fleet_diagram_goes_to_operations(self):
        # ops topology.py draws them from Operations' relationships (2026-10-20); vCenter/NSX cannot.
        from brcm_mcp.handover import pre_route
        mounted = {"vcenter_query", "nsx_query", "ops_query", "logs_correlate"}
        # A named object asked of vcenter_query is first checked as a VM there (its own topology,
        # 2026-10-21): a name-only lookup, so even appliance-like names are checked (QA2 on #43). The
        # fleet diagram names no object.
        probe = [("vcenter_query", "vm topology")]
        for src, q, args, first in (("vcenter_query", "ks-mgmt-cl01 관계 보여줘", {}, probe),
                                    ("vcenter_query", "관계 보여줘", {"name": "esx08.rainbow.lab"}, probe),
                                    ("vcenter_query", "seg-web01 부모와 자식 객체", {}, probe),
                                    ("vcenter_query", "VCF 인프라 상태 요약", {}, []),
                                    ("vcenter_query", "VCF 플릿 구성도 그려줘", {}, []),
                                    ("vcenter_query", "bvx-testvm01 topology", {}, probe)):
            with self.subTest(q=q):
                self.assertEqual(pre_route(src, q, args, None, mounted), first + [("ops_query", "topology")])
        for src, q in (("vcenter_query", "VM 과 데이터스토어 관계"),            # no object: vCenter's
                       ("vcenter_query", "esx08 주변 로그 관계 비교"),           # logs
                       ("vcenter_query", "vCenter 관계 설정 방법"),             # how-to
                       ("vcenter_query", "VCF 현황 알려줘"),                     # instructions decide
                       ("ops_query", "ks-mgmt-cl01 관계 보여줘"),               # already there
                       # QA 95299d7 H2/M3: NSX neighbours and HA pairs, documents, periods, one product.
                       ("nsx_query", "T0-gw01 BGP 이웃 관계"), ("nsx_query", "T0-gw01 OSPF 인접 관계"),
                       ("nsx_query", "edge-01 HA 관계 상태"), ("vcenter_query", "VCF 9.1 아키텍처 다이어그램 문서"),
                       ("vcenter_query", "VCF 관리 도메인 구성도 KB"), ("vcenter_query", "오늘 인프라 상태 요약"),
                       ("vcenter_query", "vCenter 인프라 상태 요약"), ("vcenter_query", "esx08.rainbow.lab 장애 인과관계"),
                       ("vcenter_query", "esx08.rainbow.lab 부모 자식 오류 비교")):
            with self.subTest(q=q):
                self.assertNotIn(("ops_query", "topology"), pre_route(src, q, {}, None, mounted))

    def test_a_relationship_asked_of_logs_correlate_without_logs_goes_to_operations(self):
        # 159 (2026-10-20): the agent sent "ks-mgmt-cl01 관계 보여줘" to logs_correlate.
        from brcm_mcp.handover import pre_route
        mounted = {"vcenter_query", "ops_query", "logs_correlate"}
        # A cluster or host name is no VM: no "is it a VM?" call first (QA on #43); a name that may be one is.
        self.assertEqual(pre_route("logs_correlate", "ks-mgmt-cl01 관계 보여줘", {"name": "ks-mgmt-cl01"}, None, mounted),
                         [("ops_query", "topology")])
        self.assertEqual(pre_route("logs_correlate", "esx08.rainbow.lab 의 부모와 자식 객체", {}, None, mounted),
                         [("ops_query", "topology")])
        self.assertEqual(pre_route("logs_correlate", "bvx-testvm01 관계 보여줘", {}, None, mounted),
                         [("vcenter_query", "vm topology"), ("ops_query", "topology")])
        for q in ("esx08.rainbow.lab 주변 객체 로그 비교", "ks-mgmt-cl01 관련 객체 오류 비교"):
            with self.subTest(q=q):
                self.assertNotIn(("ops_query", "topology"), pre_route("logs_correlate", q, {}, None, mounted))

    def test_logs_correlate_keeps_a_log_comparison_and_nsx_its_own_relations(self):
        # QA round 2 H1/M1: only a bare relationship sentence leaves logs_correlate; NSX keeps
        # T1 -> T0, segment, rule/group relations.
        from brcm_mcp.handover import pre_route
        mounted = {"vcenter_query", "nsx_query", "ops_query", "logs_correlate"}
        for q in ("ks-mgmt-cl01 하위 객체 어제 2시 이벤트", "esx08.rainbow.lab 부모와 자식 객체 지난 30분 동안 무슨 일 있었어",
                  "esx08.rainbow.lab 부모 자식 같은 시간대", "ks-mgmt-cl01 하위 객체 문제 있어?",
                  "esx08.rainbow.lab 부모 자식 2단계", "ks-mgmt-cl01 하위 객체 10:00~10:30"):
            with self.subTest(q=q):
                self.assertNotIn(("ops_query", "topology"), pre_route("logs_correlate", q, {}, None, mounted))
        for q in ("T1-gw01 와 T0 관계", "seg-web01 토폴로지", "DFW 규칙 rule-1001 과 그룹 관계", "T1-gw01 상위 객체"):
            with self.subTest(q=q):
                self.assertNotIn(("ops_query", "topology"), pre_route("nsx_query", q, {}, None, mounted))
        for q in ("vm-01 스냅샷 부모 자식 관계", "ks-mgmt-cl01 DRS 규칙 VM 관계", "esx08.rainbow.lab 하위 객체 VM 목록"):
            with self.subTest(q=q):
                self.assertNotIn(("ops_query", "topology"), pre_route("vcenter_query", q, {}, None, mounted))
        self.assertEqual(pre_route("nsx_query", "VCF 플릿 구성도 그려줘", {}, None, mounted), [("ops_query", "topology")])
        self.assertEqual(pre_route("vcenter_query", "ks-mgmt-cl01 구성도 그려줘", {}, None, mounted),
                         [("vcenter_query", "vm topology"), ("ops_query", "topology")])

    def test_a_maintenance_data_question_goes_to_the_pre_check(self):
        from brcm_mcp.handover import pre_route
        mounted = {"vcenter_query", "ops_query"}
        for q in ("호스트 1대를 유지보수 모드로 넣으면 데이터 이동량과 소요 시간은 어느 정도야?",
                  "esx08 maintenance mode data to move", "esx08 유지보수 모드 사전 점검"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ops_query", q, {}, None, mounted),
                                 [("vcenter_query", "vsan pre-check")])
        # No pre-check: the hosts in that mode now, vCenter's list. "[]" here until 12-28 said only that (b36a3bf8, 10-15) -- and
        # Operations' answer to it was a miss the model read out as "none" (158).
        for q in ("유지보수 모드인 호스트 목록", "maintenance mode hosts list"):
            self.assertEqual(pre_route("ops_query", q, {}, None, mounted), [("vcenter_query", "host list")])
        for q in ("esx08 유지보수 모드 소요 시간", "esx08 유지보수 모드로 넣으면 데이터 얼마나 옮겨?",
                  "esx08 유지보수 모드 vSAN 영향", "show esx08 maintenance mode data to move",
                  "esx08 vCenter 유지보수 사전 점검", "vCenter Data Migration Pre-check esx08 유지보수",
                  "how much data moves if esx08 goes into maintenance", "esx08 maintenance mode how long",
                  "esx08 maintenance mode impact on vsan", "esx08 유지보수 사전점검 결과 나오면 알려줘",
                  "ks-esx01 유지보수 데이터 이동량 목록으로 보여줘", "esx08 유지보수 넣을 예정인 호스트 데이터 이동량",
                  "esx08 유지보수로 빠져도 용량 충분해?", "esx08 유지보수 들어가면 접근 불가 객체 있어?",
                  "esx08 유지보수 모드 시 정책 위반 객체", "esx08 유지보수 모드 resync 얼마나",
                  "esx08 유지보수 넣어도 vSAN 괜찮아?"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ops_query", q, {}, None, mounted),
                                 [("vcenter_query", "vsan pre-check")])
        # Other products, procedures, leaving maintenance, vMotion: not the vSAN pre-check (QA 2026-10-15).
        for q in ("NSX Edge 유지보수 모드 영향", "vCenter 업그레이드 유지보수 영향", "유지보수 모드 영향도 KB",
                  "유지보수 모드 소요 시간 단축 방법", "유지보수 모드 시 VM vMotion 소요 시간",
                  "esx08 유지보수 모드 해제 후 재동기화 소요 시간", "NSX Manager maintenance mode impact",
                  "how to enter maintenance mode on esx08", "vCenter 패치 유지보수 영향",
                  "유지보수 모드에서 나오는 데 얼마나 걸려",
                  "esx08 유지보수 모드 resync 끝났어?", "유지보수 모드 vSAN 재동기화 진행 상황",
                  "유지보수 후 resync 남은 데이터", "유지보수 모드 호스트 재동기화 상태",
                  "esx08 유지보수 모드 끝나고 나오면 resync 얼마나 걸려?", "유지보수 모드 호스트 괜찮아?",
                  "esx08 유지보수 모드 VM 괜찮아?"):
            with self.subTest(q=q):
                # A procedure ("단축 방법", "how to enter") goes to vCenter's documents since the
                # showcase rehearsal (2026-10-22) -- never to the pre-check.
                self.assertIn(pre_route("ops_query", q, {}, None, mounted), ([], [("vcenter_query", "kb how-to")]))
        # Without vCenter there is nothing to run it; asked of vcenter_query, vCenter decides.
        self.assertEqual(pre_route("ops_query", "esx08 유지보수 모드 데이터 이동량", {}, None,
                                   {"nsx_query", "ops_query"}), [])
        self.assertEqual(pre_route("nsx_query", "esx08 유지보수 모드 데이터 이동량", {}, None, mounted),
                         [("vcenter_query", "vsan pre-check")])
        self.assertEqual(pre_route("vcenter_query", "esx08 유지보수 모드 데이터 이동량", {}, None, mounted), [])

    def test_vcenter_decides_the_pre_check_like_the_gateway(self):
        # Two copies (products cannot import the gateway): every pattern must match.
        from brcm_mcp import handover
        from vcenter_mcp.vsan import maintenance
        import inspect
        prefix = ("_MAINT",)
        names = sorted(n for n in dir(maintenance) if n.startswith(prefix))
        self.assertGreater(len(names), 8)
        self.assertEqual(names, sorted(n for n in dir(handover) if n.startswith(prefix)))
        for n in names:
            with self.subTest(pattern=n):
                self.assertEqual(getattr(maintenance, n).pattern, getattr(handover, n).pattern)
        for f in ("asks_for_maintenance_precheck",):
            with self.subTest(function=f):
                self.assertEqual(inspect.getsource(getattr(maintenance, f)), inspect.getsource(getattr(handover, f)))

    def test_what_the_gateway_hands_over_vcenter_runs(self):
        # QA W1: a sentence handed to vcenter_query that vCenter's own rule refused
        # ended as a REST table (the receiver does not hand it on again).
        import inspect
        from brcm_mcp import handover
        from vcenter_mcp.vsan.maintenance import asks_for_precheck_on_vcenter
        sentences = set(re.findall(r'"([^"]*(?:유지\s*보수|maintenance|\bMM\b)[^"]*)"', inspect.getsource(TestVsan)))
        sentences |= {"esx08 유지보수 모드 넣으면 데이터스토어 영향", "esx08 유지보수 넣으면 NFS 데이터스토어 괜찮아?",
                      "esx08 유지보수 모드 데이터 이동량 지난주"}
        self.assertGreater(len(sentences), 80)
        for q in sorted(sentences):
            if handover.asks_for_maintenance_precheck(q):
                with self.subTest(q=q):
                    self.assertTrue(asks_for_precheck_on_vcenter(q))
        for q in ("esx08 유지보수 모드 넣으면 데이터스토어 영향", "esx08 유지보수 모드 데이터 이동량 지난주"):
            self.assertFalse(handover.asks_for_maintenance_precheck(q))

    def test_logs_causes_and_compute_are_not_a_pre_check(self):
        from brcm_mcp.handover import pre_route
        mounted = {"vcenter_query", "ops_query", "logs_query"}
        # Full review 2026-10-15: log/cause questions with 데이터 이동 went to the pre-check.
        for q in ("esx08 유지보수 모드 들어갈 때 데이터 이동 오류 로그",
                  "어젯밤 esx08 유지보수 모드 사전 점검 실패 원인이 뭐야?",
                  "유지보수 모드 관련 알림 로그 분석해줘 데이터 이동"):
            with self.subTest(q=q):
                targets = [t for t, _ in pre_route("ops_query", q, {}, None, mounted)]
                self.assertNotIn("vcenter_query", targets)
                self.assertTrue(targets and targets[0].startswith("logs_"), targets)
        for q in ("esx08 유지보수 모드 넣으면 HA 영향 있어?", "esx08 유지보수 모드 시 DRS 영향",
                  "esx08 유지보수 넣으면 클러스터 CPU 용량 충분해?", "esx08 유지보수 모드 들어가면 DRS 가 VM 옮겨?",
                  "esx08 유지보수 모드 작업 얼마나 걸렸어?", "vLCM 사전 점검 유지보수 모드 실패",
                  "esx08 remediation pre-check 유지보수 모드", "vSAN 유지보수 모드 데이터 이동 옵션 차이 설명해줘",
                  "esx08 유지보수 모드 VM 이동 얼마나 걸려?", "esx08 유지보수 모드 전원 꺼진 VM 영향",
                  "esx08 유지보수 모드 vCenter HA 영향"):
            with self.subTest(q=q):
                self.assertNotIn(("vcenter_query", "vsan pre-check"),
                                 pre_route("ops_query", q, {}, None, mounted))
        self.assertEqual(pre_route("ops_query", "esx08 MM 데이터 이동량", {}, None, mounted),
                         [("vcenter_query", "vsan pre-check")])

    def test_a_pre_check_asked_in_other_words_still_reaches_it(self):
        # QA re-check 2026-10-15 (N1).
        from brcm_mcp.handover import pre_route
        mounted = {"vcenter_query", "ops_query", "logs_query"}
        # The same sentences asked of ops_query still reach the pre-check.
        for q in ("esx08 유지보수 모드 넣으면 데이터 이동량이 뭐야?", "esx08 유지보수 모드 넣으면 VM 데이터 얼마나 옮겨?"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ops_query", q, {}, None, mounted),
                                 [("vcenter_query", "vsan pre-check")])

    def test_compute_words_with_korean_particles_and_vsan_state_words(self):
        from brcm_mcp.handover import pre_route
        mounted = {"vcenter_query", "ops_query", "logs_query"}
        for q in ("esx08 유지보수 모드 넣으면 VM이 어떻게 돼? 영향", "esx08 유지보수 모드 넣으면 HA가 영향 받아?",
                  "esx08 유지보수 모드 넣으면 CPU가 충분해? 용량 충분해?", "esx08 유지보수 모드 VM들 영향",
                  "esx08 유지보수 모드 작업 소요 시간 이력", "esx08 유지보수 모드 진입 task 소요 시간"):
            with self.subTest(q=q):
                self.assertNotIn(("vcenter_query", "vsan pre-check"),
                                 pre_route("ops_query", q, {}, None, mounted))
        # vSAN state stays with Operations.
        for q in ("vSAN 정책 위반 VM 있어?", "vSAN 클러스터를 구성하는 호스트 디스크 상태",
                  "vSAN slack space 초과한 클러스터 있어?", "vSAN 구성요소 한도 초과 여부", "vSAN 재동기화 하는 동안 성능 어때?",
                  "vSAN 용량 소진 예상 기간", "vSAN 용량 언제 꽉 차? 남은 기간"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ops_query", q, {}, None, mounted), [])

    def test_what_happened_is_not_what_would_happen(self):
        # QA round 3 (P1/P3): past or running faults with data words ran a new check.
        from brcm_mcp.handover import pre_route
        mounted = {"vcenter_query", "ops_query", "logs_query"}
        for q in ("esx08 유지보수 모드 진입 실패했어 데이터 이동 때문에",
                  "esx08 유지보수 모드 데이터 이동 실패했는데 이유가 뭐야?",
                  "어제 esx08 유지보수 모드 데이터 이동 오래 걸린 이유",
                  "어제 esx08 유지보수 모드 들어갈 때 데이터 이동량 얼마였어?",
                  "esx08 유지보수 모드 진입이 데이터 이동 단계에서 멈췄어",
                  "esx08 유지보수 모드 데이터 이동 중 에러", "esx08 유지보수 모드가 65% 에서 안 넘어가 데이터 이동",
                  "유지보수 모드 데이터 이동 옵션 뭐가 있어?", "유지보수 모드 데이터 이동 옵션 의미",
                  "esx08 유지보수 모드 사전 점검 에러 무슨 뜻이야",
                  # QA round 4: a conditional word must not rescue a report
                  "어제 esx08 유지보수 모드 진입 시 데이터 이동 실패했어", "esx08 유지보수 모드 넣을 때 데이터 이동 에러 났어",
                  "어제 진입 전에 esx08 데이터 이동량 얼마였어? 유지보수 모드",
                  "esx08 유지보수 모드 데이터 이동 가능해? 어제 실패했는데", "esx08 유지보수 모드 진입 시 데이터 이동이 stuck 이야",
                  "esx08 유지보수 모드 들어가면 계속 65% 에서 멈춰 데이터 이동",
                  "esx08 유지보수 모드 넣으면 실패하던데 데이터 이동 때문이야?"):
            with self.subTest(q=q):
                self.assertNotIn(("vcenter_query", "vsan pre-check"),
                                 pre_route("ops_query", q, {}, None, mounted))
        for q in ("esx08 유지보수 모드로 넣어도 실패할까? 데이터 이동량", "어제 교체한 esx08 유지보수 모드 넣으면 데이터 이동량은?",
                  "esx08 유지보수 모드 넣으면 데이터 이동량과 소요 시간은?",
                  "esx08 유지보수 모드 옵션을 전체 데이터 이동으로 하면 데이터 이동량",
                  "esx08 유지보수 모드 evacuate 옵션 데이터 이동량",
                  "어제 디스크 바꾼 esx08 유지보수 넣어도 남는 용량 충분해?"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ops_query", q, {}, None, mounted),
                                 [("vcenter_query", "vsan pre-check")])

    def test_operations_failures_with_a_reason_stay_with_operations(self):
        from brcm_mcp.handover import pre_route
        mounted = {"vcenter_query", "ops_query", "logs_query"}
        for q in ("vCenter 백업 실패 이유", "서비스 계정 비밀번호 rotation 실패 이유", "인증서 갱신 실패 이유"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ops_query", q, {}, None, mounted), [])

    def test_every_product_is_installed_tested_and_checked(self):
        # A product missing from one list installed nowhere and failed its own
        # tests on the VM (2026-10-15, the retired vsan-mcp). Every servers/<x>/tests folder
        # must be named in each place that installs, imports or tests it.
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        # A product is a folder with its pyproject.toml. A removed product leaves
        # its ignored __pycache__/egg-info behind on a VM checkout (vsan-mcp,
        # 2026-10-15 lab update), and "has a tests folder" counted it.
        products = sorted(d for d in os.listdir(os.path.join(root, "servers"))
                          if os.path.isfile(os.path.join(root, "servers", d, "pyproject.toml")))
        self.assertIn("vcenter-mcp", products)
        self.assertNotIn("vsan-mcp", products)
        texts = {}
        for rel in ("deploy/photon/lib.sh", "scripts/merge-check.sh", ".github/workflows/ci.yml", "CLAUDE.md"):
            # The public snapshot (scripts/release_public.py: a VERSION file at the root, no .github) ships lib.sh
            # but none of the three development files, and this test runs inside the OVA build there: what is not
            # shipped cannot be out of step. In the development tree a missing file still fails (review R800-10).
            snapshot = os.path.isfile(os.path.join(root, "VERSION")) and not os.path.isdir(os.path.join(root, ".github"))
            if snapshot and rel != "deploy/photon/lib.sh" and not os.path.isfile(os.path.join(root, rel)):
                continue
            with open(os.path.join(root, rel), encoding="utf-8") as handle:
                texts[rel] = handle.read()
        for product in products:
            for rel, text in texts.items():
                with self.subTest(product=product, file=rel):
                    self.assertIn(product, text)
        # Refactor review 2026-10-16: "named anywhere in lib.sh" passed with the
        # folder in a comment. Each of the three functions must carry it.
        lib = texts["deploy/photon/lib.sh"]

        def body(func):
            m = re.search(rf"^{func}\(\) \{{\n(.*?)^\}}", lib, re.M | re.S)
            self.assertIsNotNone(m, func)
            # Comments do not install, test or import anything.
            return "\n".join(re.sub(r"(^|\s)#.*$", "", line) for line in m.group(1).splitlines())
        install, tests, check = body("pip_install"), body("run_tests"), body("check_venv")
        # check_venv builds its import list ("mods") from the core packages and the optional products the tree
        # holds (the public release ships a subset, #916): every package name written in its body counts.
        self.assertRegex(check, r'-c "import \$mods"', "check_venv imports the packages")
        imported = set(re.findall(r"\b([a-z]+_mcp(?:\.[a-z]+)?)\b", check))
        for product in products:
            src = os.path.join(root, "servers", product, "src")
            modules = [d for d in os.listdir(src) if os.path.isfile(os.path.join(src, d, "__init__.py"))]
            with self.subTest(product=product):
                self.assertIn(f"$APP_DIR/servers/{product}", install)
                self.assertRegex(tests, rf"(?<![\w-]){re.escape(product)}(?![\w-])")
                self.assertTrue(modules, src)
                for module in modules:
                    self.assertIn(module, imported)

    def test_the_vsan_probe_env_parser_is_the_gateways(self):
        from brcm_mcp.server import parse_env_value
        from vcenter_mcp.vsan.envfile import parse_env_value as copy
        for raw in ('"it\'s \\$x"', "plain", "'single quoted'", '"a b" c'):
            with self.subTest(raw=raw):
                self.assertEqual(copy(raw), parse_env_value(raw))


class TestFlowLog(unittest.TestCase):
    """2026-10-16 lab chat: nobody could tell which tool ran per turn, what it
    returned and what the model added. One JSON line per call says it."""

    def test_a_call_is_recorded_with_its_route_and_answer(self):
        import tempfile
        from unittest import mock
        from fastmcp import FastMCP
        from brcm_mcp.flow import make_flow_middleware
        from brcm_mcp.handover import make_middleware
        from brcm_mcp.plain import make_plain_middleware
        m = FastMCP("t")

        @m.tool(name="ops_query")
        async def ops_query(request: str, name: str = "") -> dict:
            return {"ok": True, "reply": "백업 표", "used": {"op_id": "getBackups", "rows": 3}}

        @m.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = "") -> dict:
            return {"ok": True, "reply": "사전 점검 3545.6 GB"}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "flow.jsonl")
            m.add_middleware(make_plain_middleware())
            m.add_middleware(make_flow_middleware(path))
            m.add_middleware(make_middleware({"ops_query", "vcenter_query"}))
            # (This test is about the log: the starting questions under a bare answer have their own tests, TestStarterChips.)
            with mock.patch.dict(os.environ, {"BRCM_STARTER_CHIPS": "off"}):
                self.assertEqual(call_tool(m, "ops_query", {"request": "vcenter 백업 상태"}), "백업 표")
            call_tool(m, "ops_query", {"request": "esx08 유지보수 모드로 넣으면 데이터 이동량은?", "name": "esx08"})
            with open(path, encoding="utf-8") as fh:
                rows = [json.loads(line) for line in fh]
        self.assertEqual([r["tool"] for r in rows], ["ops_query", "ops_query"])
        self.assertEqual(rows[0]["args"], {"request": "vcenter 백업 상태"})
        self.assertEqual(rows[0]["result"]["reply"], "백업 표")
        self.assertEqual(rows[0]["result"]["used"], {"op_id": "getBackups", "rows": 3})
        self.assertEqual(rows[0]["routes"], [])
        self.assertEqual(rows[1]["routes"], ["handover ops_query -> vcenter_query (vsan pre-check)"])
        self.assertEqual(rows[1]["result"]["reply"], "사전 점검 3545.6 GB")
        self.assertTrue(rows[1]["ms"] >= 0 and rows[1]["time"].endswith("Z"))

    def test_a_hand_over_that_failed_is_recorded_as_failed(self):
        # QA 2026-10-16: the route said "handover -> logs_query" while the answer
        # came from ops_query, because the forward raised and fell back.
        import tempfile
        from fastmcp import FastMCP
        from brcm_mcp.flow import make_flow_middleware
        from brcm_mcp.handover import make_middleware
        m = FastMCP("t")

        @m.tool(name="ops_query")
        async def ops_query(request: str, name: str = "") -> dict:
            return {"ok": True, "reply": "ops 답"}

        @m.tool(name="logs_query")
        async def logs_query(request: str, name: str = "") -> dict:
            raise RuntimeError("logs down")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "flow.jsonl")
            m.add_middleware(make_flow_middleware(path))
            m.add_middleware(make_middleware({"ops_query", "logs_query"}))
            self.assertIn("ops 답", call_tool(m, "ops_query", {"request": "NSX 지난 1시간 오류 로그 보여줘"}))
            with open(path, encoding="utf-8") as fh:
                rows = [json.loads(line) for line in fh]
        self.assertEqual(rows[0]["routes"][0], "handover ops_query -> logs_query (log lines)")
        self.assertEqual(len(rows[0]["routes"]), 2)
        self.assertRegex(rows[0]["routes"][1], r"^handover ops_query -> logs_query \(failed: \w+\)$")

    def test_credentials_in_arguments_are_masked(self):
        from brcm_mcp.flow import _masked
        got = _masked({"request": "q", "query": {"password": "pw", "nested": {"api_key": "k", "x": 1}}, "token": "t"})
        self.assertEqual(got, {"request": "q", "query": {"password": "****", "nested": {"api_key": "****", "x": 1}},
                               "token": "****"})

    def test_empty_turns_it_off_and_a_bad_path_does_not_fail_the_call(self):
        from brcm_mcp.flow import FlowWriter, make_flow_middleware
        self.assertIsNone(make_flow_middleware(""))
        w = FlowWriter("/nonexistent-dir/x/flow.jsonl", 1)
        with self.assertLogs("brcm_mcp.flow", "WARNING"):
            w.write({"a": 1})
        w.write({"a": 2})                       # warned once, no exception


class TestPlainReply(unittest.TestCase):
    """2026-10-16 lab: gemma copied the JSON escapes of a finished reply
    ("VCF \\ud50c\\ub9bf(Fleet)", "\\n" in tables). The reply goes as plain text."""

    def server(self):
        from fastmcp import FastMCP
        from brcm_mcp.plain import make_plain_middleware
        m = FastMCP("t")

        @m.tool(name="ops_query")
        async def ops_query(request: str) -> dict:
            if request == "표":
                return {"ok": True, "headline": "VM 3개", "rows": [{"이름": "a"}]}
            if request == "실패":
                return {"error": "no_match", "suggested_reply": "모르는 질문입니다(no route)."}
            if request == "넘김":
                return {"ok": True, "redirect": "other_tool", "suggested_reply": "x", "note": "call vcenter_query"}
            if request == "kb":
                return dict(self.KB)
            return {"ok": True, "reply": "VCF 플릿(Fleet) 버전입니다.\n\n| 도메인 |\n|---|",
                    "note": "Print `reply` verbatim.", "next": ["용량 예측은?"]}
        m.add_middleware(make_plain_middleware())
        return m

    def test_a_reply_is_sent_as_its_text(self):
        text = call_tool(self.server(), "ops_query", {"request": "q"})
        self.assertEqual(text, "VCF 플릿(Fleet) 버전입니다.\n\n| 도메인 |\n|---|\n\n이어서 물어볼 만한 것:\n- 용량 예측은?")
        self.assertEqual(call_tool(self.server(), "ops_query", {"request": "실패"}), "모르는 질문입니다(no route).")

    def test_tables_and_hand_over_notes_stay_json_and_no_tool_needs_structured_output(self):
        from fastmcp import Client
        self.assertIn('"headline"', call_tool(self.server(), "ops_query", {"request": "표"}))
        self.assertIn('"redirect"', call_tool(self.server(), "ops_query", {"request": "넘김"}))

        async def schemas():
            async with Client(self.server()) as c:
                return [t.outputSchema for t in await c.list_tools()]
        self.assertEqual(asyncio.run(schemas()), [None])

    # A KB answer as vcenter_query sends it: no `reply`, Korean already in the result.
    KB = {"status": 200, "ok": True, "source": "kb", "headline": "KB 318352 · Resolution (핵심)",
          "data": [{"excerpt": "**근거 일치도: ★★★ 높음**\n\n- 데이터스토어 공간을 확보하는 방법입니다.\n- 가상 머신 스냅샷을 통합하거나 삭제합니다."}],
          "note": "Docs, not this environment. Korean passages: paste character for character.",
          "next": ["나머지 보여줘", "KB 318352 Symptoms"]}

    def raw_result(self, request, raw=False):
        from unittest import mock
        from fastmcp import Client
        from brcm_mcp import plain, language
        language._last.update(lang="ko", at=0.0)       # no turn before this call (review round 3 on #874)

        async def _call():
            async with Client(self.server()) as c:
                return await c.call_tool("ops_query", {"request": request}, raise_on_error=False)
        with mock.patch.object(plain, "wants_raw", lambda: raw):
            return asyncio.run(_call())

    def test_a_json_answer_reaches_the_model_as_text_with_its_hangul(self):
        # 159 (10-23, aa9260c): the Korean already in a KB answer came out garbled every run
        # ("스냅샷"->"스토립", "형이거 일치도") while the English the model translated was clean. The
        # client re-serialises structuredContent with json.dumps defaults: every Hangul syllable a
        # \uXXXX escape. The answer goes as its JSON text only, Hangul as is.
        result = self.raw_result("kb")
        text = "".join(getattr(c, "text", "") for c in result.content)
        self.assertIsNone(result.structured_content)
        self.assertNotIn("\\u", text)
        self.assertIn("근거 일치도: ★★★ 높음", text)
        self.assertIn("가상 머신 스냅샷을 통합", text)
        self.assertEqual(json.loads(text), self.KB)
        # Hand-over notes stay JSON the model reads as instructions, now without structuredContent too.
        note = self.raw_result("넘김")
        self.assertIsNone(note.structured_content)
        self.assertEqual(json.loads(note.content[0].text)["redirect"], "other_tool")
        # Test clients (X-BRCM-Raw) still get the structured result.
        raw = self.raw_result("kb", raw=True)
        self.assertEqual(raw.structured_content, self.KB)

    def test_a_test_client_asks_for_the_json_and_failures_are_logged(self):
        from unittest import mock
        from brcm_mcp import plain
        with mock.patch.object(plain, "wants_raw", lambda: True):
            self.assertIn('"reply"', call_tool(self.server(), "ops_query", {"request": "q"}))
        with self.assertLogs("brcm_mcp.plain", "WARNING") as logs:
            call_tool(self.server(), "ops_query", {"request": "실패"})
        self.assertIn("CALL ops_query -> error: no_match", logs.output[0])

    def test_the_gateway_uses_it(self):
        # Order matters: plain text outermost, the flow log next (it must see the
        # model's tool name and the hand-over/fleet routes), then the hand-over.
        import tempfile
        from unittest import mock
        from brcm_mcp.server import compose
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"BRCM_FLOW_LOG": os.path.join(d, "f")}):
            mcp = compose([])
        self.assertEqual([type(m).__name__ for m in mcp.middleware][:3], ["PlainReply", "FlowLog", "OwnerHandover"])


def fake_sddc(requests=None):
    """An SDDC Manager answering the calls fleet discovery makes."""
    import httpx

    domains = [{"id": "d1", "name": "ks-m01", "type": "MANAGEMENT"},
               {"id": "d2", "name": "ks-wld01", "type": "VI"}]
    vcenters = [{"id": "v1", "fqdn": "vc.lab.test", "domain": {"id": "d1"}},
                {"id": "v2", "fqdn": "wld01-vc.lab.test", "domain": {"id": "d2"}}]
    clusters = [{"id": "n1", "vipFqdn": "nsx.lab.test", "domains": [{"id": "d1"}]},
                {"id": "n2", "vipFqdn": "wld01-nsx.lab.test", "domains": [{"id": "d2"}]}]

    def cred(kind, name, domain, ctype, user, pw):
        return {"resource": {"resourceType": kind, "resourceName": name, "domainName": domain},
                "credentialType": ctype, "accountType": "USER", "username": user, "password": pw}
    creds = [cred("VCENTER", "wld01-vc.lab.test", "ks-wld01", "SSH", "root", "rootpw"),
             # SDDC Manager keeps the vCenter SSO admin as a PSC record (QA 2026-10-15).
             cred("PSC", "wld01-vc.lab.test", "ks-wld01", "SSO", "administrator@vsphere.local", "ssopw"),
             cred("NSXT_MANAGER", "wld01-nsx.lab.test", "ks-wld01", "API", "admin", "nsxpw"),
             cred("PSC", "vc.lab.test", "ks-m01", "SSO", "administrator@vsphere.local", "m01pw")]

    def handler(request):
        if requests is not None:
            requests.append((request.method, request.url.path, dict(request.url.params)))
        path = request.url.path
        if path == "/v1/tokens":
            body = json.loads(request.content)
            ok = body == {"username": "admin@local", "password": "sddc-pw"}
            return httpx.Response(200 if ok else 401, json={"accessToken": "tok"} if ok else {})
        if request.headers.get("Authorization") != "Bearer tok":
            return httpx.Response(401)
        if path == "/v1/credentials":
            kind = request.url.params.get("resourceType")
            return httpx.Response(200, json={"elements": [c for c in creds
                                                          if c["resource"]["resourceType"] == kind]})
        table = {"/v1/domains": domains, "/v1/vcenters": vcenters, "/v1/nsxt-clusters": clusters}
        return httpx.Response(200, json={"elements": table[path], "pageMetadata": {"totalPages": 1}})
    return httpx.MockTransport(handler)


def fake_ops_and_sddc(sddc_child="sddc-a", identifier=None, fleet_kind="VCFWorld"):
    """Operations (fleet -> instance -> domains) in front of fake_sddc's SDDC Manager."""
    import httpx
    sddc = fake_sddc()
    ident = [{"identifierType": {"name": n}, "value": v} for n, v in (identifier or {}).items()]

    def res(rid, name, kind):
        return {"identifier": rid, "resourceKey": {"name": name, "resourceKindKey": kind}}

    def handler(request):
        if request.url.host != "ops.lab.test":
            return sddc.handle_request(request)
        path = request.url.path
        if path == "/suite-api/api/auth/token/acquire":
            ok = json.loads(request.content).get("password") == "p"
            return httpx.Response(200 if ok else 401, json={"token": "opstok"} if ok else {})
        if request.headers.get("Authorization") != "vRealizeOpsToken opstok":
            return httpx.Response(401)
        if path == "/suite-api/api/resources":
            r = res("i1", "ks-vcf", "VcfAdapterInstance")
            r["resourceKey"]["resourceIdentifiers"] = ident
            return httpx.Response(200, json={"resourceList": [r]})
        if path.endswith("/properties"):
            return httpx.Response(200, json={"property": [{"name": "VCF|hostCount", "value": "4"}]})
        if path.endswith("/relationships/parents"):
            return httpx.Response(200, json={"resourceList": [res("f1", "ks-fleet", fleet_kind)]})
        if path.endswith("/relationships/children"):
            return httpx.Response(200, json={"resourceList": [
                res("d1", "ks-m01", "VCFDomain"), res("d2", "ks-wld01", "VCFDomain"),
                res("x", sddc_child, "VCF_DEPLOYMENT")]})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


class TestFleet(EnvCase):
    """VCF fleet skeleton (2026-10-15): discover domains from SDDC Manager, route by name."""

    def fleet_config(self):
        from brcm_mcp.fleet import FleetConfig
        os.environ.update({"FLEET_SDDC_MANAGERS": "https://sddc-a.lab.test/", "FLEET_SDDC_USER": "admin@local",
                           "FLEET_SDDC_PASSWORD": "sddc-pw"})
        return FleetConfig.from_env()

    def auto_config(self):
        from brcm_mcp.fleet import FleetConfig
        os.environ.update({"FLEET_SDDC_MANAGERS": "auto", "FLEET_SDDC_USER": "admin@local",
                           "FLEET_SDDC_PASSWORD": "sddc-pw"})
        return FleetConfig.from_env()

    def test_auto_finds_the_sddc_managers_from_operations(self):
        # Operations relates fleet -> VCF instance -> domains (admin, 2026-10-16): only
        # OPS_* and the SDDC account are needed, no list of SDDC Managers.
        from brcm_mcp.fleet import discover
        cfg = self.auto_config()
        self.assertTrue(cfg.enabled and cfg.auto and not cfg.managers)
        self.assertEqual(cfg.problems(), [])
        # The lab's instance carries the FQDN in the identifier SDDCManager_Hostname (2026-10-16 probe).
        os.environ["OPS_HOST"] = "ops.lab.test"
        domains, errors = asyncio.run(discover(self.auto_config(), transport=fake_ops_and_sddc(
            sddc_child="ks-deploy", identifier={"SDDCManager_Hostname": "sddc-a.lab.test"})))
        self.assertEqual(errors, [])
        self.assertEqual([(d.instance, d.name, d.fleet) for d in domains],
                         [("sddc-a.lab.test", "ks-m01", "ks-fleet"), ("sddc-a.lab.test", "ks-wld01", "ks-fleet")])
        self.assertEqual(domains[1].vcenter.password, "ssopw")

    def test_an_address_named_sddc_beats_the_child_and_a_missing_one_is_said(self):
        from brcm_mcp.fleet import discover, ops_sddc_managers
        os.environ["OPS_HOST"] = "ops.lab.test"
        found, _ = asyncio.run(ops_sddc_managers(self.auto_config(), transport=fake_ops_and_sddc(
            sddc_child="other", identifier={"SDDC_MANAGER_FQDN": "https://sddc-a.lab.test/"})))
        self.assertEqual((found[0].sddc, found[0].why), ("sddc-a.lab.test", "identifier SDDC_MANAGER_FQDN"))
        transport = fake_ops_and_sddc(sddc_child="")
        found, errors = asyncio.run(ops_sddc_managers(self.auto_config(), transport=transport))
        self.assertEqual(found[0].sddc, "")
        self.assertIn("ks-vcf has no SDDC Manager address", errors[0])
        domains, errors = asyncio.run(discover(self.auto_config(), transport=transport))
        self.assertEqual(domains, [])
        self.assertTrue(errors)

    def test_auto_never_signs_in_to_a_guess_or_another_product(self):
        # QA B1: a collector, vCenter or NSX address (or a short child name completed with
        # the Ops domain) got the SDDC admin password. They are candidates only.
        from brcm_mcp.fleet import discover, ops_sddc_managers
        os.environ.update({"OPS_HOST": "ops.lab.test", "VC_HOST": "vc.lab.test"})
        for ident, child in (({}, "sddc-a"), ({"VCENTER_HOST": "vc.lab.test"}, "x"),
                             ({"collectorHost": "ks-cloudproxy01.lab.test"}, "x"),
                             ({"SDDCManager_Hostname": "vc.lab.test"}, "x"),
                             ({"nsxManagerUrl": "https://ks-nsx9-mgr.lab.test/"}, "x"),
                             ({"vcenterHost": "ks-sddc-vc01.lab.test"}, "x"),
                             ({"sddcVcenterHost": "ks-sddc-vc01.lab.test"}, "x"),
                             ({}, "ks-sddc9-mgr.lab.test")):
            with self.subTest(ident=ident, child=child):
                requests = []
                transport = fake_ops_and_sddc(sddc_child=child, identifier=ident)
                found, errors = asyncio.run(ops_sddc_managers(self.auto_config(), transport=transport))
                self.assertEqual(found[0].sddc, "")
                self.assertIn("write it in FLEET_SDDC_MANAGERS", errors[0])
                import httpx
                inner = transport.handler

                def spy(request, inner=inner):
                    requests.append(str(request.url))
                    return inner(request)
                domains, _ = asyncio.run(discover(self.auto_config(), transport=httpx.MockTransport(spy)))
                self.assertEqual(domains, [])
                self.assertFalse([u for u in requests if "/v1/tokens" in u], requests)

    def test_a_silent_operations_does_not_starve_the_listed_sddc_managers(self):
        # Refactor review 2026-10-16 [1]: Ops took the whole deadline, the list got 0.5 s.
        import httpx
        from brcm_mcp.fleet import FleetConfig, discover
        os.environ.update({"FLEET_SDDC_MANAGERS": "auto,sddc-a.lab.test", "FLEET_SDDC_USER": "admin@local",
                           "FLEET_SDDC_PASSWORD": "sddc-pw", "OPS_HOST": "ops.lab.test",
                           "FLEET_DISCOVERY_TIMEOUT": "2"})
        sddc = fake_sddc()

        async def handler(request):
            if request.url.host == "ops.lab.test":
                await asyncio.sleep(30)                     # Operations never answers in time
            return sddc.handle_request(request)
        try:
            domains, errors = asyncio.run(discover(FleetConfig.from_env(), transport=httpx.MockTransport(handler)))
        finally:
            os.environ.pop("FLEET_DISCOVERY_TIMEOUT", None)
        self.assertEqual([d.name for d in domains], ["ks-m01", "ks-wld01"])
        self.assertTrue(any(e.startswith("Operations ops.lab.test: no answer in time") for e in errors), errors)

    def test_verify_false_beats_a_ca_bundle_and_api_names_come_first(self):
        from brcm_mcp.fleet import FleetConfig, _tls_verify
        self.assertIs(_tls_verify(False, "/etc/ca.pem"), False)
        self.assertEqual(_tls_verify(True, "/etc/ca.pem"), "/etc/ca.pem")
        self.assertIs(_tls_verify(True, ""), True)
        os.environ.update({"API_HOST": "api-ops.lab", "OPS_HOST": "https://other-ops.lab/suite-api"})
        self.assertEqual(FleetConfig.from_env().ops_host, "api-ops.lab")
        os.environ.pop("API_HOST")
        self.assertEqual(FleetConfig.from_env().ops_host, "other-ops.lab")

    def test_a_listed_fqdn_does_not_hide_another_site_with_the_same_short_name(self):
        from brcm_mcp.fleet import _same_host
        self.assertFalse(_same_host("sddc-manager.site-a.lab", "sddc-manager.site-b.lab"))
        self.assertTrue(_same_host("sddc-manager", "sddc-manager.site-b.lab"))

    def test_auto_needs_operations_and_operations_down_is_not_fatal(self):
        from brcm_mcp.fleet import discover
        os.environ.pop("OPS_HOST", None)
        os.environ.pop("API_HOST", None)
        self.assertIn("OPS_HOST is not set", self.auto_config().problems())
        os.environ.update({"OPS_HOST": "ops.lab.test", "OPS_PASSWORD": "wrong-ops-pw"})
        domains, errors = asyncio.run(discover(self.auto_config(), transport=fake_ops_and_sddc()))
        self.assertEqual(domains, [])
        self.assertTrue(errors[0].startswith("Operations ops.lab.test:"), errors)
        self.assertNotIn("wrong-ops-pw", " ".join(errors))

    def test_the_vcenter_account_is_the_default(self):
        from brcm_mcp.fleet import FleetConfig
        os.environ.update({"FLEET_SDDC_MANAGERS": "ks-sddc9-mgr.rainbow.lab", "VC_VERIFY_SSL": "false"})
        try:
            cfg = FleetConfig.from_env()
        finally:
            os.environ.pop("VC_VERIFY_SSL", None)
        self.assertEqual((cfg.user, cfg.password, cfg.verify_ssl, cfg.problems()), ("u", "p", False, []))

    def test_off_without_managers(self):
        from brcm_mcp.fleet import FleetConfig
        from brcm_mcp.server import build_fleet
        self.assertFalse(FleetConfig.from_env().enabled)
        self.assertEqual(build_fleet([]), [])

    def test_discovery_reads_domains_and_the_accounts_sdddc_manager_keeps(self):
        from brcm_mcp.fleet import discover
        cfg = self.fleet_config()
        self.assertEqual(cfg.managers, ["sddc-a.lab.test"])
        self.assertNotIn("sddc-pw", repr(cfg))
        domains, errors = asyncio.run(discover(cfg, transport=fake_sddc()))
        self.assertEqual(errors, [])
        wld = {d.name: d for d in domains}["ks-wld01"]
        self.assertEqual((wld.vcenter.host, wld.vcenter.user, wld.vcenter.password),
                         ("wld01-vc.lab.test", "administrator@vsphere.local", "ssopw"))   # SSO, not root SSH
        self.assertEqual((wld.nsx.host, wld.nsx.user), ("wld01-nsx.lab.test", "admin"))
        self.assertEqual(wld.key, "sddc-a/ks-wld01")
        self.assertNotIn("ssopw", repr(wld))

    def test_a_down_sddc_manager_is_an_error_line_without_the_password(self):
        from brcm_mcp.fleet import discover
        cfg = self.fleet_config()
        cfg.password = "wrong-pw"
        domains, errors = asyncio.run(discover(cfg, transport=fake_sddc()))
        self.assertEqual(domains, [])
        self.assertEqual(len(errors), 1)
        self.assertNotIn("wrong-pw", errors[0])

    def test_each_other_domain_gets_its_own_unmounted_copy(self):
        from brcm_mcp.fleet import build_targets, discover
        from brcm_mcp.server import build_all
        backends = build_all()
        domains, _ = asyncio.run(discover(self.fleet_config(), transport=fake_sddc()))
        before = {k: os.environ.get(k) for k in ("VC_HOST", "VC_PASSWORD", "NSX_HOST")}
        targets = build_targets(domains, backends, ("vcenter", "nsx"))
        self.assertEqual(before, {k: os.environ.get(k) for k in before})        # env restored
        self.assertEqual([(t.domain.name, t.primary) for t in targets], [("ks-m01", True), ("ks-wld01", False)])
        wld = targets[1]
        self.assertEqual(targets[0].servers, {})                                  # the configured one: mounted
        self.assertEqual(sorted(wld.servers), ["nsx", "vcenter"])
        hosts = sorted(c.config.vc_host if hasattr(c.config, "vc_host") else c.config.nsx_host
                       for c in wld.clients)
        self.assertEqual(hosts, ["wld01-nsx.lab.test", "wld01-vc.lab.test"])
        self.assertIn("vcenter_list_categories", tool_names(wld.servers["vcenter"]))

    def test_a_question_naming_the_domain_is_answered_there(self):
        from fastmcp import FastMCP
        from brcm_mcp.fleet import Account, Domain, Target, make_fleet_middleware, pick_target
        from brcm_mcp.handover import make_middleware

        def server(label):
            m = FastMCP(label)

            @m.tool(name="vcenter_query")
            async def vcenter_query(request: str, name: str = "") -> dict:
                return {"status": "ok", "ok": True, "reply": f"{label} 답"}
            return m
        wld = Target(Domain("sddc-a.lab.test", "ks-wld01", vcenter=Account("wld01-vc.lab.test", "u", "p")),
                     servers={"vcenter": server("wld01")})
        parent = FastMCP("brcm")
        parent.mount(server("primary"))
        parent.add_middleware(make_middleware({"vcenter_query"}))
        parent.add_middleware(make_fleet_middleware([wld]))
        self.assertIn("[대상(target): sddc-a/ks-wld01] wld01 답",
                      call_tool(parent, "vcenter_query", {"request": "ks-wld01 의 VM 목록"}))
        self.assertIn("wld01 답", call_tool(parent, "vcenter_query", {"request": "wld01-vc 의 호스트"}))
        self.assertIn("primary 답", call_tool(parent, "vcenter_query", {"request": "VM 목록"}))
        # Whole names only: ks-wld010 is not ks-wld01.
        self.assertIsNone(pick_target([wld], "ks-wld010 의 VM"))

    def router_parent(self, targets):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        from brcm_mcp.fleet import make_fleet_middleware
        parent = FastMCP("brcm")
        parent.mount(self.stub("primary"))
        parent.add_middleware(make_middleware({"vcenter_query", "nsx_query", "ops_query"}))
        parent.add_middleware(make_fleet_middleware(targets))
        return parent

    @staticmethod
    def stub(label):
        from fastmcp import FastMCP
        m = FastMCP(label)
        pages = {"n": 0}

        @m.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = "") -> dict:
            pages["n"] += 1
            return {"status": "ok", "ok": True, "reply": f"{label} 답 {pages['n']}"}

        @m.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = "") -> dict:
            return {"status": "ok", "ok": True, "reply": f"{label} nsx"}

        @m.tool(name="ops_query")
        async def ops_query(request: str, name: str = "") -> dict:
            return {"status": "ok", "ok": True, "reply": f"{label} ops"}
        return m

    def targets(self):
        from brcm_mcp.fleet import Account, Domain, Target
        m01 = Target(Domain("sddc-a.lab.test", "ks-m01", vcenter=Account("vc.lab.test", "u", "p")), primary=True)
        wld = Target(Domain("sddc-a.lab.test", "ks-wld01", vcenter=Account("wld01-vc.lab.test", "u", "p")),
                     servers={"vcenter": self.stub("wld01")})
        return m01, wld

    def test_a_discarded_vm_probe_of_the_default_domain_keeps_the_list_being_continued(self):
        # Review of #582 (R582-1): the gateway's "is this a VM?" call names no domain, went to the default vCenter
        # and cleared the router's memory there, so "나머지 보여줘" after a ks-wld01 list read the default vCenter's
        # first page with no tag. Only the copies kept it through a discarded probe (QA2 on #43).
        from fastmcp import FastMCP
        from brcm_mcp.fleet import Account, Domain, Target
        from brcm_mcp.handover import VM_DRAW_MARK, VM_PROBE_MARK, make_middleware
        from brcm_mcp.fleet import make_fleet_middleware
        seen = []

        def stub(label, vms=()):
            m = FastMCP(label)
            pages = {"n": 0}

            @m.tool(name="vcenter_query")
            async def vcenter_query(request: str, name: str = "") -> dict:
                seen.append((label, request))
                if VM_PROBE_MARK in request:
                    return {"ok": True, "status": 200, "vm_check": "vm"} if name in vms else \
                        {"ok": True, "status": 200, "data": [], "error": "not_a_vm"}
                if VM_DRAW_MARK in request:
                    return {"status": "ok", "ok": True, "reply": f"{label} 그림", "vm_topology": {"vm": name}}
                pages["n"] += 1
                return {"status": "ok", "ok": True, "reply": f"{label} 답 {pages['n']}"}

            @m.tool(name="ops_query")
            async def ops_query(request: str, name: str = "") -> dict:
                return {"error": "not_found", "suggested_reply": "Operations 에 그 객체 없음",
                        "note": "Reply with `suggested_reply` only."}
            return m

        def parent():
            del seen[:]
            m01 = Target(Domain("sddc-a.lab.test", "ks-m01", vcenter=Account("vc.lab.test", "u", "p")), primary=True)
            wld = Target(Domain("sddc-a.lab.test", "ks-wld01", vcenter=Account("wld01-vc.lab.test", "u", "p")),
                         servers={"vcenter": stub("wld01")})
            p = FastMCP("brcm")
            p.mount(stub("primary", vms=("bvx-testvm01",)))
            p.add_middleware(make_middleware({"vcenter_query", "ops_query"}))
            p.add_middleware(make_fleet_middleware([m01, wld]))
            return p
        for tool in ("ops_query", "vcenter_query"):
            with self.subTest(asked_of=tool):
                p = parent()
                self.assertIn("wld01 답 1", call_tool(p, "vcenter_query", {"request": "ks-wld01의 VM 목록"}))
                self.assertIn("그 객체 없음", call_tool(p, tool, {"request": "bvx-testvm09 관계 보여줘"}))
                self.assertEqual(seen[1], ("primary", f"bvx-testvm09 관계 보여줘 {VM_PROBE_MARK}"))
                self.assertIn("[대상(target): sddc-a/ks-wld01] wld01 답 2",
                              call_tool(p, "vcenter_query", {"request": "나머지 보여줘"}))
        # A picture the default vCenter did draw is its answer: the turn is its own, as any other.
        p = parent()
        call_tool(p, "vcenter_query", {"request": "ks-wld01의 VM 목록"})
        self.assertIn("primary 그림", call_tool(p, "vcenter_query", {"request": "bvx-testvm01 관계 보여줘"}))
        call_tool(p, "vcenter_query", {"request": "나머지 보여줘"})
        self.assertEqual(seen[-1][0], "primary")

    def test_qa_fleet_review(self):
        # QA 2026-10-15 on b8b32fc: F1 particles, F2 paging, F3 no copy, F6 shared names, F7 one per fleet.
        from brcm_mcp.fleet import Account, Domain, Target
        m01, wld = self.targets()
        parent = self.router_parent([m01, wld])
        self.assertIn("[대상(target): sddc-a/ks-wld01] wld01", call_tool(parent, "vcenter_query",
                                                                         {"request": "ks-wld01의 VM 목록"}))
        self.assertIn("[대상(target): sddc-a/ks-wld01] wld01", call_tool(parent, "vcenter_query",
                                                                         {"request": "나머지 보여줘"}))
        self.assertIn("primary 답", call_tool(parent, "vcenter_query", {"request": "ks-m01 VM 목록"}))
        self.assertIn("primary 답", call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"}))
        self.assertIn("연결되지 않음", call_tool(parent, "nsx_query", {"request": "ks-wld01에서 세그먼트 목록"}))
        # Operations is one per fleet; a pre-check asked of it is that domain's vCenter's.
        self.assertIn("primary ops", call_tool(parent, "ops_query", {"request": "ks-wld01 vSAN 용량"}))
        self.assertIn("[대상(target): sddc-a/ks-wld01] wld01",
                      call_tool(parent, "ops_query", {"request": "ks-wld01 esx08 유지보수 모드로 넣으면 데이터 이동량"}))
        twin = Target(Domain("sddc-b.lab.test", "ks-wld01", vcenter=Account("b-vc.lab.test", "u", "p")),
                      servers={"vcenter": self.stub("b")})
        self.assertIn("여러 도메인", call_tool(self.router_parent([m01, wld, twin]), "vcenter_query",
                                           {"request": "ks-wld01 VM 목록"}))
        generic = Domain("sddc.site.lab", "test", vcenter=Account("vcenter.site.lab", "u", "p"),
                         nsx=Account("nsx.site.lab", "u", "p"))
        # F5: no "test/vcenter/nsx/sddc" alone; the instance/domain key is specific enough.
        self.assertEqual(generic.labels(), ["sddc/test", "vcenter.site.lab", "nsx.site.lab"])

    def test_discovery_is_concurrent_with_a_limit_and_pages_by_page_number(self):
        import httpx
        from brcm_mcp.fleet import discover
        cfg = self.fleet_config()
        cfg.managers = ["sddc-a.lab.test", "slow.lab.test"]
        cfg.discovery_timeout = 1.0
        seen = []
        inner = fake_sddc(seen)

        async def handler(request):
            if request.url.host == "slow.lab.test":
                await asyncio.sleep(5)
            return inner.handle_request(request)
        started = time.monotonic()
        domains, errors = asyncio.run(discover(cfg, transport=httpx.MockTransport(handler)))
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual(len(domains), 2)
        self.assertEqual(len(errors), 1)
        self.assertIn("no answer in time", errors[0])
        self.assertFalse(any("page" in p and "pageNumber" not in p for _, _, p in seen))

    def test_paging_keeps_every_element_whether_pages_count_from_0_or_1(self):
        # QA round 2 (G1): page one at the server's default size, then size 100, lost elements.
        import httpx
        from brcm_mcp.fleet import FleetConfig, SddcManager

        def server(base):
            items = [{"id": f"e{i}"} for i in range(25)]

            def handler(request):
                size = int(request.url.params.get("pageSize", 10))
                number = int(request.url.params.get("pageNumber", base))
                chunk = items[(number - base) * size:(number - base + 1) * size]
                return httpx.Response(200, json={"elements": chunk, "pageMetadata": {
                    "pageNumber": number, "pageSize": size, "totalElements": 25, "totalPages": -(-25 // size)}})
            return httpx.MockTransport(handler)
        for base in (0, 1):
            with self.subTest(base=base):
                sddc = SddcManager("s.lab.test", FleetConfig(managers=["s"]), transport=server(base))
                sddc._token = "t"
                self.assertEqual(len(asyncio.run(sddc.elements("/v1/domains"))), 25)

        def small_pages(request):
            number = int(request.url.params.get("pageNumber", 0))
            items = [{"id": f"e{i}"} for i in range(25)][number * 10:(number + 1) * 10]
            return httpx.Response(200, json={"elements": items, "pageMetadata": {
                "pageNumber": number, "pageSize": 10, "totalElements": 25, "totalPages": 3}})
        sddc = SddcManager("s.lab.test", FleetConfig(managers=["s"]), transport=httpx.MockTransport(small_pages))
        sddc._token = "t"
        self.assertEqual(len(asyncio.run(sddc.elements("/v1/credentials"))), 25)   # server ignores pageSize

    def test_a_shared_domain_name_is_picked_by_instance(self):
        from brcm_mcp.fleet import Account, Domain, Target, named_targets
        a = Target(Domain("sddc-a.lab.test", "ks-m01", vcenter=Account("a-vc.lab.test", "u", "p")), primary=True)
        b = Target(Domain("sddc-b.lab.test", "ks-m01", vcenter=Account("b-vc.lab.test", "u", "p")))
        for q in ("sddc-b/ks-m01 VM 목록", "sddc-b 의 ks-m01 VM", "sddc-b.lab.test ks-m01", "b-vc 호스트"):
            with self.subTest(q=q):
                self.assertEqual(named_targets([a, b], q), [b])
        self.assertEqual(len(named_targets([a, b], "ks-m01 VM 목록")), 2)

    def test_an_ip_is_not_compared_by_its_first_part(self):
        from brcm_mcp.fleet import Account, Domain, build_targets
        os.environ.update({"VC_HOST": "10.0.0.5", "NSX_HOST": "10.0.0.6"})
        other = Domain("sddc-a.lab.test", "ks-wld01", vcenter=Account("10.0.9.9", "u", "p"))
        targets = build_targets([other], [], ("vcenter",))
        self.assertEqual([t.primary for t in targets], [False])

    def test_the_configured_domain_is_matched_by_the_whole_fqdn(self):
        # QA round 3 (K1): vcenter.site-a.lab took vcenter.site-b.lab by short name.
        from brcm_mcp.fleet import Account, Domain, build_targets
        a = Domain("sddc-a.lab", "sfo-m01", vcenter=Account("vcenter.site-a.lab", "u", "p"))
        b = Domain("sddc-b.lab", "lax-m01", vcenter=Account("vcenter.site-b.lab", "u", "p"))
        os.environ.update({"VC_HOST": "vcenter.site-a.lab", "NSX_HOST": "nsx.site-a.lab"})
        self.assertEqual([t.primary for t in build_targets([a, b], [], ("vcenter",))], [True, False])
        os.environ.update({"VC_HOST": "vcenter", "NSX_HOST": "nsx"})        # ambiguous: neither
        self.assertEqual([t.primary for t in build_targets([a, b], [], ("vcenter",))], [False, False])

    def test_the_shared_sso_fallback_takes_a_user_account_only(self):
        from brcm_mcp.fleet import _pick_credential

        def psc(user, kind):
            return {"resource": {"resourceType": "PSC", "resourceName": "m-vc.lab", "domainName": "m01"},
                    "credentialType": "SSO", "accountType": kind, "username": user, "password": "x"}
        self.assertEqual(_pick_credential([psc("administrator", "USER"), psc("svc-sddc", "SERVICE")],
                                          "VCENTER", ["w-vc.lab"], "wld01")["username"], "administrator")
        self.assertIsNone(_pick_credential([psc("svc-sddc", "SERVICE")], "VCENTER", ["w-vc.lab"], "wld01"))
        # The lab (VCF 9.1): the SSO admin is a SYSTEM account.
        self.assertEqual(_pick_credential([psc("administrator@vsphere.local", "SYSTEM")],
                                          "VCENTER", ["w-vc.lab"], "wld01")["username"], "administrator@vsphere.local")

    def test_the_lab_records_pick_the_sso_and_api_admins(self):
        # fleet-probe on ks-sddc9-mgr (VCF 9.1, 2026-10-15), passwords replaced.
        from brcm_mcp.fleet import _pick_credential

        def c(rtype, ctype, atype, user, pw="x"):
            return {"resource": {"resourceType": rtype, "resourceName": "ks-vcs9-mgmt.rainbow.lab"
                                 if rtype != "NSXT_MANAGER" else "ks-nsx9-mgr.rainbow.lab", "domainName": "ks-mgmt"},
                    "credentialType": ctype, "accountType": atype, "username": user, "password": pw}
        creds = [c("PSC", "SSO", "SYSTEM", "administrator@vsphere.local"),
                 c("VCENTER", "SSH", "USER", "root"),
                 c("VCENTER", "SSO", "SERVICE", "svc-ks-sddc9-mgr-ks-vcs9-mgmt-0083@vsphere.local", None),
                 c("NSXT_MANAGER", "API", "SYSTEM", "admin"), c("NSXT_MANAGER", "SSH", "SYSTEM", "root"),
                 c("NSXT_MANAGER", "AUDIT", "SYSTEM", "audit"),
                 c("NSXT_MANAGER", "API", "SERVICE", "svc-ks-sddc9-mgr-ks-nsx9-mg-0478", None)]
        self.assertEqual(_pick_credential(creds, "VCENTER", ["ks-vcs9-mgmt.rainbow.lab"], "ks-mgmt")["username"],
                         "administrator@vsphere.local")
        self.assertEqual(_pick_credential(creds, "NSXT_MANAGER", ["ks-nsx9-mgr.rainbow.lab"], "ks-mgmt")["username"],
                         "admin")

    def shared_nsx(self, primary_shares=False):
        from brcm_mcp.fleet import Account, Domain, Target
        nsx = Account("ks-wld-nsx01.lab.test", "admin", "p")
        m01 = Target(Domain("sddc-a.lab.test", "ks-m01", vcenter=Account("vc.lab.test", "u", "p"),
                            nsx=nsx if primary_shares else Account("m-nsx.lab.test", "u", "p")), primary=True)
        w1 = Target(Domain("sddc-a.lab.test", "ks-wld01", vcenter=Account("wld01-vc.lab.test", "u", "p"), nsx=nsx),
                    servers={"nsx": self.stub("w1"), "vcenter": self.stub("w1")})
        w2 = Target(Domain("sddc-a.lab.test", "ks-wld02", vcenter=Account("wld02-vc.lab.test", "u", "p"), nsx=nsx),
                    servers={"nsx": self.stub("w2"), "vcenter": self.stub("w2")})
        return m01, w1, w2

    def test_domains_sharing_one_nsx_manager_answer_nsx_from_it(self):
        # QA 2026-10-16: two workload domains on one NSX Manager (supported and
        # common) made "ks-wld-nsx01 세그먼트 목록" ambiguous.
        parent = self.router_parent(list(self.shared_nsx()))
        text = call_tool(parent, "nsx_query", {"request": "ks-wld-nsx01 세그먼트 목록"})
        self.assertNotIn("여러 도메인", text)
        self.assertIn("w1 nsx", text)
        # The shared NSX says nothing about which vCenter is meant.
        self.assertIn("여러 도메인", call_tool(parent, "vcenter_query", {"request": "ks-wld-nsx01 VM 목록"}))
        # Shared with the configured domain: the mounted product answers.
        parent = self.router_parent(list(self.shared_nsx(primary_shares=True)))
        self.assertIn("primary nsx", call_tool(parent, "nsx_query", {"request": "ks-wld-nsx01 세그먼트 목록"}))

    def test_a_shared_nsx_manager_does_not_hide_the_configured_domain(self):
        # QA 2026-10-16: NSX_HOST matched both domains on the shared NSX, so
        # neither was taken as the configured one; the vCenter decides first.
        from brcm_mcp.fleet import build_targets
        domains = [t.domain for t in self.shared_nsx()]
        os.environ.update({"VC_HOST": "wld01-vc.lab.test", "NSX_HOST": "ks-wld-nsx01.lab.test"})
        self.assertEqual([t.primary for t in build_targets(domains, [], ("vcenter", "nsx"))], [False, True, False])

    def test_an_ip_vcenter_gets_no_short_label(self):
        # QA 2026-10-16: 192.168.10.21 gave the label "192", and "VLAN 192
        # 포트그룹" went to that domain.
        from brcm_mcp.fleet import Account, Domain, Target
        m01, _ = self.targets()
        w3 = Target(Domain("sddc-a.lab.test", "ks-wld03", vcenter=Account("192.168.10.21", "u", "p"),
                           nsx=Account("192.168.10.22", "u", "p")), servers={"vcenter": self.stub("w3")})
        self.assertEqual(w3.domain.labels(), ["sddc-a/ks-wld03", "ks-wld03", "192.168.10.21", "192.168.10.22"])
        parent = self.router_parent([m01, w3])
        self.assertIn("primary 답", call_tool(parent, "vcenter_query", {"request": "VLAN 192 포트그룹 보여줘"}))
        self.assertIn("w3 답", call_tool(parent, "vcenter_query", {"request": "192.168.10.21 의 VM"}))

    def test_the_probe_signs_in_once_per_appliance(self):
        # QA 2026-10-16: the probe signed in to each SDDC Manager (and Operations)
        # and then discover() did again: two failed logins per run with a wrong
        # password, an SSO lockout risk.
        import contextlib
        import io
        import httpx
        from brcm_mcp.fleet import FleetConfig, _probe

        def run(cfg, inner):
            seen = []

            def spy(request):
                seen.append(request.url.path)
                return inner.handle_request(request)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = asyncio.run(_probe(cfg, transport=httpx.MockTransport(spy)))
            return code, seen, out.getvalue()
        cfg = self.fleet_config()
        cfg.password = "wrong-pw"
        code, seen, out = run(cfg, fake_sddc())
        self.assertEqual((code, seen.count("/v1/tokens")), (1, 1))
        self.assertNotIn("wrong-pw", out)
        code, seen, out = run(self.fleet_config(), fake_sddc())
        self.assertEqual((code, seen.count("/v1/tokens")), (0, 1))
        self.assertIn("sddc-a/ks-wld01 (VI)", out)
        os.environ.update({"FLEET_SDDC_MANAGERS": "auto", "OPS_HOST": "ops.lab.test", "OPS_PASSWORD": "wrong-ops"})
        code, seen, out = run(FleetConfig.from_env(), fake_ops_and_sddc())
        self.assertEqual((code, seen.count("/suite-api/api/auth/token/acquire")), (1, 1))
        # Operations found the instance: one SDDC login, and the fleet name is kept.
        os.environ["OPS_PASSWORD"] = "p"
        code, seen, out = run(FleetConfig.from_env(), fake_ops_and_sddc(
            identifier={"SDDCManager_Hostname": "sddc-a.lab.test"}))
        self.assertEqual((seen.count("/suite-api/api/auth/token/acquire"), seen.count("/v1/tokens")), (1, 1))
        self.assertIn("sddc-a/ks-wld01 (VI) fleet ks-fleet", out)

    def test_discover_and_the_probe_attach_an_sddc_manager_through_one_helper(self):
        # Review round 2: _probe carried its own copy of discover()'s fleet
        # bookkeeping, so the probe could print a mapping the gateway does not use.
        import contextlib
        import io
        from unittest import mock
        from brcm_mcp import fleet
        fleet_of, managers = {}, ["SDDC-A", "sddc-b.site-b"]
        fleet._attach_sddc("sddc-a.lab.test", "ks-fleet", managers, fleet_of)
        fleet._attach_sddc("sddc-b.site-c", "other", managers, fleet_of)
        self.assertEqual(managers, ["SDDC-A", "sddc-b.site-b", "sddc-b.site-c"])
        self.assertEqual(fleet_of, {"sddc-a.lab.test": "ks-fleet", "sddc-a": "ks-fleet", "sddc-b.site-c": "other"})
        os.environ.update({"FLEET_SDDC_MANAGERS": "auto", "FLEET_SDDC_USER": "admin@local",
                           "FLEET_SDDC_PASSWORD": "sddc-pw", "OPS_HOST": "ops.lab.test", "OPS_PASSWORD": "p"})
        ident = {"SDDCManager_Hostname": "sddc-a.lab.test"}
        with mock.patch.object(fleet, "_attach_sddc", wraps=fleet._attach_sddc) as spy:
            domains, _ = asyncio.run(fleet.discover(fleet.FleetConfig.from_env(),
                                                    transport=fake_ops_and_sddc(identifier=ident)))
            self.assertEqual(spy.call_count, 1)
            with contextlib.redirect_stdout(io.StringIO()):
                asyncio.run(fleet._probe(fleet.FleetConfig.from_env(), transport=fake_ops_and_sddc(identifier=ident)))
            self.assertEqual(spy.call_count, 2)
        self.assertTrue(domains and all(d.fleet == "ks-fleet" for d in domains))

    def test_instructions_name_the_other_domains(self):
        from brcm_mcp.fleet import Domain, Target
        from brcm_mcp.server import build_instructions
        text = build_instructions([], [Target(Domain("sddc-a.lab.test", "ks-wld01"))])
        self.assertIn("sddc-a/ks-wld01", text)


class TestRoutingFunctions(unittest.TestCase):
    """pre_route / post_route without a server: the decisions alone."""

    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query"}

    def test_pre_route(self):
        from brcm_mcp.handover import pre_route
        cases = [
            ("ops_query", "심각 알람 난 객체의 관련 로그 분석해줘", None,
             [("logs_incident", "alert+logs"), ("logs_query", "log lines")]),
            ("nsx_query", "NSX 지난 1시간 오류 로그 보여줘", None, [("logs_query", "log lines")]),
            ("nsx_query", "로그 번들 수집 방법", None, []),
            ("vcenter_query", "나머지 보여줘", "ops", [("ops_query", "paging")]),
            ("vcenter_query", "나머지 보여줘", "logs", [("logs_query", "paging")]),
            ("vcenter_query", "다음 10줄 보여줘", "logs", [("logs_query", "paging")]),
            ("ops_query", "지난 24시간 로그인 실패 이벤트 있어?", None, [("logs_query", "log lines")]),
            ("vcenter_query", "나머지 보여줘", "nsx", [("nsx_query", "paging")]),
            ("vcenter_query", "나머지 보여줘", "vcenter", []),
            ("logs_query", "esx08 로그", None, []),
            # A cause about one object reads vCenter, Operations and the logs together (incident.py, 10-26).
            ("ops_query", "esx08.rainbow.lab 장애 원인이 뭐야?", None, [("incident", "incident analysis")]),
            ("vcenter_query", "어제 esx09 에 무슨 일이 있었어? 오류", None, [("logs_incident", "cause")]),
            ("ops_query", "가장 심각한 NSX 알람 원인이 뭐야?", None, []),
            # Operations' slowdown question sent elsewhere (159, 10-30): logs_incident, then a rewrite.
            ("logs_incident", "261018-esx09-vcf911-esx-04a 언제부터 느려졌는지 모르겠어", None, [("ops_query", "slowdown")]),
            ("vcenter_query", "db-01 어제 15시부터 느려졌어", None, [("ops_query", "slowdown")]),
            ("ops_get_metric", "다음 변화점 보여줘", None, [("ops_query", "slowdown")]),
            ("logs_query", "다음 그래프 보여줘", None, [("ops_query", "slowdown")]),
            ("ops_get_metric", "esx09.rainbow.lab CPU 사용률 다음 변화점 보여줘", None, [("ops_query", "slowdown")]),
            # The model's paraphrases of the chip (159, 10-30 21:17): a word between 다음 and 변화, 찾아 for 보여.
            ("ops_get_metric", "ks-ops의 다음 성능 변화 시점을 찾아줘", None, [("ops_query", "slowdown")]),
            ("ops_get_metric", "ks-ops 지난 3개월 성능 변화점(다음 변화점 보여줘)", None, [("ops_query", "slowdown")]),
            ("logs_incident", "db-01 느려진 원인 분석", None, []),                # a cause stays where it was
            # A hunch (10-30): a layer or "something is wrong" with a target, from any tool.
            ("logs_incident", "db-01 에 네트워크 문제로 인해 느려진 거 같아", None, [("ops_query", "slowdown")]),
            ("vcenter_query", "db-01 에 문제가 있는 것 같아", None, [("ops_query", "slowdown")]),
            ("logs_query", "데이터스토어 레이턴시가 느려져서 db-01 에 영향 간 거 같아", None, [("ops_query", "slowdown")]),
            ("vcenter_query", "esx11 문제 있어?", None, []),                        # not a hunch: a state question
            ("vcenter_query", "esx11 에 문제가 있어?", None, []),                    # QA F1
            ("vcenter_query", "db-01 로그에 문제가 있는 것 같아", None, [("logs_query", "log lines")]),
            ("ops_get_metric", "db-01 알림 때문에 그런 것 같아", None, []),
            ("nsx_query", "edge-ha-01 BGP 문제 있는 것 같아", None, []),             # QA F5
            ("vcenter_query", "느린 VM top 5", None, []),
            ("vcenter_query", "db-01 느려졌을 때 조치 방법", None, []),
            # A named datastore's "why so full" needs no earlier vCenter answer (rehearsal 10-30).
            ("ops_query", "esx10-datastore-bay9 데이터스토어 사용률이 높은 이유가 뭐야?", None, [("vcenter_query", "datastore space users")]),
            # #416 (159 11-10): the reason said without "왜", from the log tools, went to the host's logs.
            ("logs_query", "esx09-datastore-bay8 데이터스토어 용량이 부족한 이유는?", None, [("vcenter_query", "datastore space users")]),
            ("logs_incident", "esx09-datastore-bay8 데이터스토어 용량이 부족한 이유는?", None, [("vcenter_query", "datastore space users")]),
            ("ops_query", "esx09-datastore-bay8 데이터스토어 용량이 부족한 이유는?", None, [("vcenter_query", "datastore space users")]),
            # ... but an alert's cause and a nameless shortage stay where they were (the Operations and incident tests above/below).
            ("logs_incident", "esx10 데이터스토어 공간 부족 알림 원인", None, []),
            # A's L2 on #150: "-ds" followed by a space is a datastore name too.
            ("ops_query", "sc-nfs01-ds 사용률이 높은 이유", None, [("vcenter_query", "datastore space users")]),
            # A's M2 on #150: Operations' capacity questions sent to vcenter_query came back as lists.
            ("vcenter_query", "클러스터별 남은 용량 얼마나 돼?", None, [("ops_query", "capacity")]),
            ("vcenter_query", "ks-mgmt-cl01 에 VM 몇 대 더 올릴 수 있어?", None, [("ops_query", "capacity")]),
            ("logs_query", "ks-mgmt-cl01 runway 알려줘", None, [("ops_query", "capacity")]),
            ("vcenter_query", "클러스터 CPU 언제 부족해져?", None, [("ops_query", "capacity")]),
            ("vcenter_query", "지금 사양으로 VM 몇 대 추가 가능해?", None, [("ops_query", "capacity")]),
            ("vcenter_query", "데이터스토어 남은 용량 보여줘", None, []),                  # the datastore list is vCenter's
            ("vcenter_query", "esx08 남은 용량 늘리는 방법", None, []),                   # a how-to stays with the documents
            # QA on #152: what Operations' capacity path refuses, and NSX's objects, are not handed over.
            ("nsx_query", "edge 남은 용량", None, []),
            ("vcenter_query", "esx08 인증서 남은 기간 알려줘", None, []),
            ("vcenter_query", "ESXi 호스트 라이선스 몇 대 더 쓸 수 있어?", None, []),
            ("vcenter_query", "ks-mgmt-cl01 메모리 얼마나 더 버틸 수 있어?", None, [("ops_query", "capacity")]),   # Operations' words since A's L1 on #152
            ("vcenter_query", "esx08 여유 용량 알려줘", None, []),
            ("vcenter_query", "스냅샷 얼마나 남았어", None, []),
            ("logs_query", "esx08 로그 얼마나 남았어?", None, []),
            ("vcenter_query", "호스트 몇 대 더 추가할 수 있어?", None, []),
            ("vcenter_query", "Critical 알림 몇 개 더 있어?", None, []),
            ("vcenter_query", "vSAN 남은 용량", None, []),
            ("ops_query", "esx10-datastore-bay9 사용률 추이", None, []),
            ("ops_query", "esx08 사용률이 높은 이유", None, []),
            # The hosts' certificates asked of Operations (159, 10-30): the SDDC component list, no ESXi.
            ("ops_query", "교체 필요한 호스트 인증서 있어?", None, [("vcenter_query", "host certs")]),
            ("ops_query", "ESXi 호스트 인증서 만료일", None, [("vcenter_query", "host certs")]),
            ("ops_query", "vCenter 인증서 만료일", None, []),
            ("ops_query", "호스트 인증서 교체 방법", None, []),
            # The sweep fleet queries and NSX routes (docs/fleet-sweeps-20261102.md, 11-02), asked of the wrong product.
            ("ops_query", "VMware Tools 버전 현황", None, [("vcenter_query", "sweep vm_tools")]),
            ("ops_query", "ESXi 호스트 빌드 번호 보여줘", None, [("vcenter_query", "sweep host_builds")]),
            ("ops_query", "vSAN 폴트 도메인 구성 보여줘", None, [("vcenter_query", "sweep vsan_fault_domains")]),
            # VM uptime / last power-on (2026-11-19): vCenter's runtime.bootTime; a host's uptime and an event history stay.
            ("ops_query", "VM 업타임 보여줘", None, [("vcenter_query", "sweep vm_uptime")]),
            ("logs_query", "VM power on 된 시점", None, [("vcenter_query", "sweep vm_uptime")]),
            ("ops_query", "esx08 업타임", None, []),
            ("logs_query", "VM 파워온 이벤트 이력", None, []),
            # Review R1-M1: Logs' and Operations' restarts and causes stay.
            ("logs_query", "vpxd 재시작된 시점", None, []),
            ("logs_query", "sc-fill01 재부팅된 원인", None, []),
            ("ops_query", "sc-fill01 며칠째 느려", None, []),
            ("ops_query", "전원 켜진 VM 하드웨어 버전", None, []),
            ("logs_query", "ks-mgmt-cl01 재부팅된 시점", None, []),
            ("logs_query", "어젯밤 재부팅된 거 있어?", None, []),
            # A on #741: an uptime without a VM is Operations' (its sys|uptime_latest) or a host's.
            ("ops_query", "서버 업타임 알려줘", None, []),
            ("ops_query", "DB 서버 업타임", None, []),
            ("ops_query", "가동시간 알려줘", None, []),
            ("ops_query", "vcf-ops 가동시간", None, []),
            ("ops_query", "ops 업타임 지표", None, []),
            ("ops_query", "Operations 에서 VM uptime 지표", None, []),
            ("ops_query", "VM 기동 시간", None, [("vcenter_query", "sweep vm_uptime")]),
            ("ops_query", "sc-fill01 언제 켜졌어?", None, [("vcenter_query", "sweep vm_uptime")]),
            # vSAN CMMDS roles (2026-11-19): each host's own status, vCenter's SDK; a log or alert word stays.
            ("ops_query", "vSAN CMMDS 마스터 누구야", None, [("vcenter_query", "sweep vsan_cmmds")]),
            ("logs_query", "ks-mgmt-cl01 vSAN 백업 노드", None, [("vcenter_query", "sweep vsan_cmmds")]),
            ("vcenter_query", "vSAN CMMDS 마스터 누구야", None, []),
            ("logs_query", "CMMDS 오류 로그 보여줘", None, []),
            # Review R1: when/why stays with Logs, a metric with Operations (they answered these before).
            ("logs_query", "vSAN 마스터 노드 바뀐 시간", None, []),
            ("logs_incident", "vSAN 마스터 노드 failover 원인", None, []),
            ("ops_query", "vSAN 마스터 노드 CPU 사용률", None, []),
            ("ops_query", "vSAN 상태 보여줘", None, []),
            # Login failures asked of Operations keep the earlier rule (the log lines; Logs answers them
            # too); vCenter's event sweep answers when the model asks vcenter_query itself.
            ("ops_query", "bxadm@sample.local 로그인 실패 이력", None, [("logs_query", "log lines")]),
            ("logs_query", "bxadm@sample.local 로그인 실패 이력", None, []),
            ("vcenter_query", "NSX on DVPG 활성화 돼 있어?", None, [("nsx_query", "sweep host_switch_mode")]),
            ("vcenter_query", "LB 구성 보여줘", None, [("nsx_query", "sweep lb_config")]),
            ("ops_query", "admin 계정 비밀번호 정책", None, [("nsx_query", "sweep node_password_policy")]),
            ("ops_query", "NSX 매니저 커널 버전", None, [("nsx_query", "sweep node_os")]),
            ("ops_query", "VMware Tools 업그레이드 방법", None, []),
            # QA F2: Operations' VCF-account passwords, vCenter's portgroup table and alert questions stay.
            ("ops_query", "비밀번호 만료 임박 계정은?", None, []),
            ("ops_query", "SDDC Manager 비밀번호 정책", None, []),
            ("vcenter_query", "비밀번호 정책", None, []),
            ("vcenter_query", "DVPG 목록", None, []),
            ("vcenter_query", "esx09 DVPG", None, []),
            ("ops_query", "VMware Tools 오래된 VM 알림", None, []),
            ("ops_query", "NSX admin 비밀번호 복잡성 정책", None, [("nsx_query", "sweep node_password_policy")]),
            # A's H1 on #165: a login-event sentence the model sent to vcenter_query stays there (it went to Logs,
            # so no path reached the event sweep); asked of Operations or NSX it is still Logs' (the rows above).
            ("vcenter_query", "bxadm@sample.local 로그인 실패 이력", None, []),
            ("vcenter_query", "지난 3일 로그인 실패 이벤트", None, []),
            ("vcenter_query", "administrator 계정 잠김 이벤트", None, []),
            ("vcenter_query", "로그인 실패 로그 보여줘", None, [("logs_query", "log lines")]),
            ("vcenter_query", "로그인 실패 기록 찾아줘", None, [("logs_query", "log lines")]),
            ("vcenter_query", "esx09 로그인 실패", None, [("logs_query", "log lines")]),
            ("vcenter_query", "계정 잠김 해제 방법", None, []),
            # A's M2 on #165: the rebuild reserve is Operations'; the maintenance-mode pre-check stays vCenter's.
            ("vcenter_query", "vSAN 데이터스토어 사용률 70% 초과 리빌드 용량 부족 리스크 점검", None, [("ops_query", "vsan rebuild")]),
            ("vcenter_query", "vSAN 리빌드 여유 공간", None, [("ops_query", "vsan rebuild")]),
            ("vcenter_query", "esx08 유지보수 모드로 넣으면 vSAN 리빌드 데이터 이동량은?", None, []),
            ("vcenter_query", "vSAN 리빌드 방법", None, []),
            # The fleet-wide network picture is NSX's (issue #94 item 3); the physical one stays vCenter's.
            ("ops_query", "VCF 인프라 전체 네트워크 토폴로지 보여줘", None, [("nsx_query", "network topology")]),
            ("vcenter_query", "인프라 네트워크 구성도", None, [("nsx_query", "network topology")]),
            ("ops_query", "물리 네트워크 구성도", None, [("vcenter_query", "physical topology")]),
            ("vcenter_query", "vMotion 네트워크 구성도", None, []),                 # vCenter's VMkernel table (A's M1 on #141)
            ("vcenter_query", "분산 스위치 네트워크 구성도", None, []),
            ("ops_query", "ks-translate 네트워크 토폴로지", None, [("vcenter_query", "vm topology")]),
            # Demo rehearsal (10-30): the cluster list is vCenter's sweep; an NSX fault question is its alarms;
            # fleet-wide datastore usage is vCenter's list.
            ("ops_query", "클러스터 목록 보여줘", None, [("vcenter_query", "cluster list")]),
            ("ops_query", "클러스터 현황 알려줘", None, [("vcenter_query", "cluster list")]),
            ("ops_query", "클러스터별 용량 남은 기간은?", None, []),
            # #953 C-06: the hosts' list and state asked of NSX are vCenter's. Operations keeps its list, not a state: it has none (158, 12-28).
            ("nsx_query", "ESXi 호스트 목록이랑 연결 상태 보여줘", None, [("vcenter_query", "host list")]),
            ("ops_query", "ESXi 호스트 목록이랑 연결 상태 보여줘", None, [("vcenter_query", "host list")]),
            ("ops_query", "호스트 목록 보여줘", None, []),
            ("vcenter_query", "ESXi 호스트 목록이랑 연결 상태 보여줘", None, []),
            ("nsx_query", "NSX 호스트 목록 보여줘", None, []),
            # 159 (11-05): "seg-test 와 연결된 VM 보여줘" -- the VMs on a segment are vCenter's (its port group of that
            # name), whichever of NSX's or Operations' tools the model picked; not the other things VMs hang on.
            ("nsx_query", "seg-test 와 연결된 VM 보여줘", None, [("vcenter_query", "segment vms")]),
            ("nsx_query", "seg-test 에 연결된 VM 보여줘", "seg-test", [("vcenter_query", "segment vms")]),
            ("ops_query", "seg-avi-data 세그먼트에 붙어 있는 VM 목록", None, [("vcenter_query", "segment vms")]),
            ("vcenter_query", "seg-test 와 연결된 VM 보여줘", None, []),                      # vCenter answers it itself
            ("nsx_query", "보안 그룹에 연결된 VM 보여줘", None, []),                          # NSX group membership stays NSX's
            ("nsx_query", "sc-nfs01-ds 에 연결된 VM 보여줘", None, []),                      # a datastore's VMs: its own route
            ("nsx_query", "esx08 에 연결된 VM 보여줘", None, []),
            ("nsx_query", "t1-vks-data 에 연결된 VM 보여줘", None, []),                       # a gateway is not a port group
            ("nsx_query", "seg-test 와 연결된 VM 설정 방법", None, []),
            ("vcenter_query", "NSX 에 오류 난 거 있어?", None, [("nsx_query", "nsx subject")]),
            ("vcenter_query", "NSX 오류 해결 방법", None, []),
            # #652 admin QA R652-1: the cause question NSX answers from its alarm table goes to NSX from the other tools too;
            # asked of vcenter_query it ended in Operations' alert table. An alarm named, a document asked, or no NSX: stays.
            ("vcenter_query", "NSX 알람 원인 알려줘", None, [("nsx_query", "nsx subject")]),
            ("vcenter_query", "NSX 알람 왜 발생했어", None, [("nsx_query", "nsx subject")]),
            ("vcenter_query", "NSX 알람 원인이 뭐야?", None, [("nsx_query", "nsx subject")]),
            ("ops_query", "NSX 알람 원인 알려줘", None, [("nsx_query", "nsx subject")]),
            ("ops_query", "NSX 알람 발생 원인 알려줘", None, [("nsx_query", "nsx subject")]),
            ("vcenter_query", "NSX 알람 보여줘", None, [("nsx_query", "nsx subject")]),
            ("vcenter_query", "nsx alarm cause", None, [("nsx_query", "nsx subject")]),
            ("vcenter_query", "NSX 알람 원인 문서 보여줘", None, []),
            ("vcenter_query", "vCenter 알람 원인 알려줘", None, []),
            ("vcenter_query", "Password Expiration Approaching NSX 알람 원인", None, []),
            ("nsx_query", "NSX 알람 원인 알려줘", None, []),
            # #449 (159, 11-10): NSX Manager's backup schedule and setting are NSX's own, not "look in the console".
            ("ops_query", "NSX Manager 백업 주기", None, [("nsx_query", "nsx backup")]),
            ("ops_query", "NSX Manager 백업 주기나 설정 여부 알려줘", None, [("nsx_query", "nsx backup")]),
            ("vcenter_query", "nsx 백업 스케줄 보여줘", None, [("nsx_query", "nsx backup")]),
            ("ops_query", "NSX 백업 서버 어디로 설정돼 있어?", None, [("nsx_query", "nsx backup")]),
            ("ops_query", "NSX 백업 설정 방법", None, []),                              # a how-to: the documents
            ("ops_query", "NSX 백업 복원 설정", None, []),
            ("ops_query", "NSX 백업이 실패했어 설정 확인", None, []),
            ("ops_query", "vCenter 백업 주기", None, []),                               # another product's backup
            ("ops_query", "NSX Manager 마지막 백업 시각", None, []),                    # Operations' backup records
            ("nsx_query", "NSX Manager 백업 주기", None, []),                           # already at NSX
            ("ops_query", "백업 주기 알려줘", None, []),                                # no NSX named
            # #453 QA: the gateway asks the route (nsx_asks_backup_setting) instead of a copy of its words.
            ("ops_query", "ks-nsx9-mgr NSX 백업 주기 알려줘", None, [("nsx_query", "nsx backup")]),
            ("ops_query", "vSAN 과 NSX 백업 일정", None, []),                            # the route's own exclusions: not NSX's
            ("ops_query", "VCF Operations 에서 NSX 백업 설정 확인", None, []),
            ("ops_query", "NSX 백업 상태", None, []),                                   # state words alone: Operations' records
            # "NSX 현황" / "NSX edge 클러스터 현황" asked of Operations or vCenter is NSX's overview (#174), not
            # vCenter's cluster list; the datastore's VMs with "-ds에" glued (#166's sentence) move too (A's review of #111).
            ("ops_query", "NSX 현황", None, [("nsx_query", "nsx subject")]),
            ("vcenter_query", "NSX 전체 현황 알려줘", None, [("nsx_query", "nsx subject")]),
            ("ops_query", "NSX edge 클러스터 현황", None, [("nsx_query", "nsx subject")]),
            ("ops_query", "sc-nfs01-ds에 연결된 VM들의 디스크 사용량과 스냅샷 현황", None, [("vcenter_query", "datastore space users")]),
            ("ops_query", "NSX 현황 보는 방법", None, []),
            ("ops_top_n", "전체 데이터스토어 사용량 확인해줘", None, [("vcenter_query", "datastore space")]),
            ("ops_query", "데이터스토어 사용량 상위 5개", None, []),
            # NSX-only subjects asked of another product (ops200 #127, 10-30): "no route" at Operations.
            ("ops_query", "서비스 정의 목록", None, [("nsx_query", "nsx subject")]),
            ("vcenter_query", "전송 노드 상태 이상 있어?", None, [("nsx_query", "nsx subject")]),
            ("ops_query", "전송 영역 설정 방법", None, [("nsx_query", "nsx subject")]),   # NSX's own KB (A's L1)
            ("ops_query", "Supervisor 서비스 목록", None, []),
            ("ops_query", "esx08 CPU 사용률이 왜 높아?", None, []),
            ("ops_query", "esx08 이 Not Responding 인 원인", None, [("incident", "incident analysis")]),   # the admin's 10-26 case
            ("vcenter_query", "vMotion 실패 원인과 해결 방법", None, []),
            ("ops_query", "이 호스트의 에러 원인이 뭐야?", None, []),
            ("ops_query", "esx08 호스트 이슈", None, []),
            # QA second pass: these stay with their product.
            ("nsx_query", "edge01 알람 원인이 뭐야?", None, []),
            ("nsx_query", "BGP neighbor down 알람 원인", None, []),
            ("ops_query", "어젯밤 esx08 호스트 다운 원인 장애", None, []),
            ("ops_query", "esx08 연결이 끊긴 원인 장애", None, [("incident", "incident analysis")]),
            ("ops_query", "web01 latency 가 왜 높아? 오류", None, []),
            ("ops_query", "datastore 공간 부족 원인 오류", None, []),
            ("vcenter_query", "vMotion 실패 원인과 해결책", None, []),
            ("vcenter_query", "vMotion 실패 원인 KB 알려줘", None, []),
            ("ops_query", "이 알림 원인과 권장 조치", None, []),
            ("ops_query", "이번 주 이슈와 원인 요약", None, []),
            ("ops_query", "인증서 만료 알림 왜 떴어", None, []),
            ("ops_query", "why did esx08 fail?", None, [("incident", "incident analysis")]),
        ]
        for source, request, last, want in cases:
            with self.subTest(request=request, last=last):
                self.assertEqual(pre_route(source, request, {"request": request}, last, self.MOUNTED), want)
        # With the object named, "이 호스트" is that object.
        self.assertEqual(pre_route("ops_query", "이 호스트의 에러 원인이 뭐야?",
                                   {"request": "x", "name": "esx08"}, None, self.MOUNTED),
                         [("incident", "incident analysis")])
        self.assertEqual(pre_route("ops_query", "심각 알람 로그 분석", {}, None, {"ops_query"}), [])

    def test_an_uptime_sentence_moves_on_its_words_not_on_the_name_argument(self):
        # A's re-review 3 on #741: a host, a cluster or a vCenter put in `name` went to the VM table, while the same name
        # in the sentence stayed with Operations' uptime metric. Only a VM word or a VM's power-on phrase moves it.
        from brcm_mcp.handover import pre_route
        for source, q, name in (("ops_query", "가동시간 알려줘", "esx08"), ("ops_query", "업타임 알려줘", "esx08"),
                                ("ops_query", "업타임", "vcenter-mgmt"), ("ops_query", "업타임 알려줘", "ks-mgmt-cl01"),
                                ("logs_query", "업타임 알려줘", "esx08.rainbow.lab")):
            with self.subTest(q=q, name=name):
                self.assertEqual(pre_route(source, q, {"request": q, "name": name}, None, self.MOUNTED), [])
        self.assertEqual(pre_route("ops_query", "VM 업타임 알려줘", {"request": "VM 업타임 알려줘", "name": "db01"}, None,
                                   self.MOUNTED), [("vcenter_query", "sweep vm_uptime")])

    def test_a_paging_sentence_routes_alone(self):
        # Pinned before the 2026-11-09 refactor ([1]): a continuation ("나머지 보여줘", "다음 10줄", "more")
        # is at most one route, and that route is the paging one -- no later rung adds to it, whatever
        # the tool, the product that answered last, or the name the model sent.
        from itertools import product
        from brcm_mcp.handover import PAGING_UNNAMED, pre_route
        sentences = ("나머지 보여줘", "나머지", "계속", "다음 10줄 보여줘", "그다음 것도 보여줘", "이어서 알려줘", "더 보여줘",
                     "more", "next page", "continue", "show the rest", "나머지 것들은?")
        sources = ("vcenter_query", "nsx_query", "ops_query", "ops_get_metric", "ops_top_n",
                   "logs_query", "logs_incident", "logs_correlate")
        mounts = (self.MOUNTED, {"vcenter_query", "ops_query"}, {"ops_query", "logs_query"}, {"vcenter_query"},
                  {"nsx_query", "ops_query"}, {"vcenter_query", "nsx_query"})
        lasts = (None, "vcenter", "nsx", "ops", "logs")
        argsets = ({}, {"name": "esx08"}, {"object_name": "esx08"}, {"name": "db-01"})
        seen = 0
        for q, source, mounted, last, args in product(sentences, sources, mounts, lasts, argsets):
            got = pre_route(source, q, dict(args, request=q), last, mounted)
            seen += 1
            self.assertLessEqual(len(got), 1, (q, source, sorted(mounted), last, args, got))
            if got:
                target, why = got[0]
                self.assertIn(why, ("paging", PAGING_UNNAMED), (q, source, last, args, got))
                self.assertTrue(target.endswith("_query"), got)
        self.assertEqual(seen, len(sentences) * len(sources) * len(mounts) * len(lasts) * len(argsets))

    def test_a_blank_name_still_counts_as_named_in_pre_route(self):
        # Pinned before the 2026-11-09 refactor ([3], question B2 for A): pre_route reads the model's name
        # unstripped, so name=" " switches the unnamed-only rungs off exactly as a real name does. Whether
        # that is wanted is A's call; this keeps the meaning while the helper is shared.
        from brcm_mcp.handover import pre_route
        q = "클러스터 목록 보여줘"
        self.assertEqual(pre_route("ops_query", q, {"request": q}, None, self.MOUNTED), [("vcenter_query", "cluster list")])
        self.assertEqual(pre_route("ops_query", q, {"request": q, "name": ""}, None, self.MOUNTED), [("vcenter_query", "cluster list")])
        self.assertEqual(pre_route("ops_query", q, {"request": q, "name": " "}, None, self.MOUNTED), [])
        self.assertEqual(pre_route("ops_query", q, {"request": q, "object_name": " "}, None, self.MOUNTED), [])
        # A blank datastore-kind name is stripped before the kind check ("fullmatch" on the stripped text).
        ds = "데이터스토어 여유 공간 보여줘"
        self.assertEqual(pre_route("ops_query", ds, {"request": ds, "name": " 데이터스토어 "}, None, self.MOUNTED),
                         [("vcenter_query", "datastore space")])

    def test_a_cause_question_without_a_target_stays_with_its_product(self):
        # QA 2026-10-16: with no object, logs_incident analysed the worst alert
        # anywhere (an unrelated GPU alert) instead of the vMotion/BGP failure.
        from brcm_mcp.handover import pre_route
        for source, q in (("vcenter_query", "vMotion 실패 원인 알려줘"), ("vcenter_query", "VM 생성 실패 원인이 뭐야?"),
                          ("vcenter_query", "스냅샷 삭제 실패 원인"), ("nsx_query", "BGP 세션 실패 원인"),
                          ("nsx_query", "Edge 배포 실패 이유"), ("vcenter_query", "ESXi 8.0U2 업그레이드 실패 원인"),
                          ("vcenter_query", "VCF9 업그레이드 실패 원인"), ("nsx_query", "Tier-0 장애 원인")):
            with self.subTest(q=q):
                self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [])
        # A target -- in the sentence or as an argument -- still reads the logs: an object's own
        # fault through the merged analysis (incident.py, 10-26), the rest through logs_incident.
        for source, q, args in (("ops_query", "esx08 장애 원인이 뭐야?", {}),
                                ("ops_query", "ks-wld01-cl01 장애 원인이 뭐야?", {})):
            with self.subTest(q=q, args=args):
                self.assertEqual(pre_route(source, q, dict(args, request=q), None, self.MOUNTED), [("incident", "incident analysis")])
        for source, q, args in (("ops_query", "10.0.0.15 오류 원인", {}),
                                ("vcenter_query", "vMotion 실패 원인 알려줘", {"name": "web01"}),
                                ("vcenter_query", "vMotion 실패 원인 알려줘", {"object_name": "web01"})):
            with self.subTest(q=q, args=args):
                self.assertEqual(pre_route(source, q, dict(args, request=q), None, self.MOUNTED),
                                 [("logs_incident", "cause")])

    def test_object_name_reaches_logs_incident_as_its_name(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        got = []
        m = FastMCP("t")

        @m.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = "", object_name: str = "") -> dict:
            return {"ok": True, "reply": "vc"}

        @m.tool(name="logs_incident")
        async def logs_incident(request: str, name: str = "", alert: str = "") -> dict:
            got.append(name)
            return {"ok": True, "reply": "logs"}
        m.add_middleware(make_middleware({"vcenter_query", "logs_query"}))
        call_tool(m, "vcenter_query", {"request": "vMotion 실패 원인 알려줘", "object_name": "web01"})
        self.assertEqual(got, ["web01"])

    # Cause sentences whose target logs_incident decides: driver and technology
    # words, FQDNs (with and without digits), IPs, hosts, clusters, devices.
    # logs_mcp's rule is still changing (FQDNs without digits, ntp<N> as a
    # host), so these assert agreement, not logs' current word lists.
    TARGET_SENTENCES = (
        "e1000e 드라이버 장애 원인", "i40en 링크 장애 원인", "k8s 장애 원인 알려줘", "log4j 오류 원인",
        "vsphere8 업그레이드 실패 원인", "nmlx5 드라이버 오류 원인", "qla2xxx 오류 원인", "esx08 i40en 장애 원인",
        "ntp1 장애 원인", "ntp01.rainbow.lab 장애 원인", "vcsa.corp.local 장애 원인", "esx08.rainbow.lab 장애 원인",
        "vc01.lab.local 에러 원인", "10.0.0.15 오류 원인", "esx08 장애 원인", "esx09의 크래시 원인",
        "ks-wld01-cl01 HA 장애 원인", "ks-nsx9-edge-01 BGP 실패 원인", "vmnic0 장애 원인", "VCF9 업그레이드 실패 원인",
        "TLS1.2 오류 원인", "Tier-0 장애 원인", "AS65001 BGP 실패 원인", "vMotion 실패 원인", "ESXi 8.0U2 실패 원인",
        "GPU0 xid 79 오류 원인", "a1 오류 원인")

    @unittest.skipUnless(_logs_installed(), "logs_mcp not installed")
    def test_the_gateway_decides_a_cause_target_exactly_as_logs_mcp_does(self):
        # QA round 2: a copy of object_name in the gateway drifted from logs'
        # (logs learnt driver words), and "e1000e 드라이버 장애 원인" went to
        # logs_incident, which then analysed the worst alert anywhere.
        from brcm_mcp.handover import incident_target, object_name, pre_route
        from logs_mcp.timewin import object_name as logs_object_name
        for q in self.TARGET_SENTENCES:
            with self.subTest(q=q):
                self.assertEqual(object_name(q), logs_object_name(q))
                want = [("logs_incident", "cause")] if logs_object_name(q) else []
                if want and incident_target("vcenter_query", q, {}, self.MOUNTED):
                    # An object's own fault (no topic word): the merged three-product analysis (10-26).
                    want = [("incident", "incident analysis")]
                if not want and "k8s" in q:
                    # A Kubernetes cause with no object is the Supervisor's logs (QA M13, 10-19).
                    want = [("logs_query", "kubernetes cause")]
                self.assertEqual(pre_route("vcenter_query", q, {"request": q}, None, self.MOUNTED), want)

    @unittest.skipUnless(_logs_installed(), "logs_mcp not installed")
    def test_a_pod_state_cause_goes_to_the_supervisors_logs(self):
        # "CrashLoopBackOff 원인" asked of ops_query ended in "no data", of vcenter_query in no_match: the pod
        # states were in Logs' SUPERVISOR words only (admin QA on #503, QA-6). One list, guarded from Logs.
        from brcm_mcp.handover import pre_route
        for source in ("ops_query", "vcenter_query"):
            for q in ("CrashLoopBackOff 원인", "crashloopbackoff 왜 나?", "OOMKilled 원인", "ErrImagePull 왜 떠?",
                      "FailedScheduling 원인 알려줘"):
                with self.subTest(source=source, q=q):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED),
                                     [("logs_query", "kubernetes cause")])
            q = "CrashLoopBackOff 심각 원인"
            self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED),
                             [("logs_incident", "kubernetes alert cause")])
            # A count, a state or a how-to stays put / not a cause analysis
            for q in ("CrashLoopBackOff 인 파드 몇 개", "CrashLoopBackOff 해결 방법", "esx08 OOM 원인"):
                with self.subTest(source=source, q=q):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [])
            # The 상태 of a named pod state is that state, not Operations' (admin re-QA on #503, 503-2); a count or a
            # colour beside it still is Operations'.
            for q in ("CrashLoopBackOff 상태 원인", "파드가 CrashLoopBackOff 상태야 원인 찾아줘", "OOMKilled 상태 원인",
                      "파드 상태가 CrashLoopBackOff 인데 원인이 뭐야"):
                with self.subTest(source=source, q=q):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED),
                                     [("logs_query", "kubernetes cause")])
            for q in ("CrashLoopBackOff 상태 파드 개수 원인", "파드 상태 빨간색 원인", "Supervisor 상태 원인"):
                with self.subTest(source=source, q=q):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [])

    @unittest.skipUnless(_logs_installed(), "logs_mcp not installed")
    def test_a_supervisor_alert_cause_of_any_severity_goes_to_logs_incident(self):
        # "VKS 알림 원인", "Supervisor 긴급 알림 원인": only 심각 reached logs_incident; the rest stayed with ops_query, whose
        # VKS answer says "not supported here" and names logs_incident -- a second call (#532 QA-7, #657 L-04).
        from brcm_mcp.handover import pre_route
        for source in ("ops_query", "vcenter_query", "nsx_query"):
            for q in ("VKS 알림 원인", "Supervisor 긴급 알림 원인", "Supervisor 경고 알림 원인", "VKS 경고 원인",
                      "파드 알림 원인", "Supervisor 알림 이유", "Supervisor 알림 왜 떠?", "VKS alert 원인",
                      "VKS 클러스터 알림 원인 분석해줘", "Supervisor 긴급 문제 원인", "vCenter Supervisor 알림 원인",
                      "Supervisor 심각 알림 원인", "vCenter Supervisor 심각 알림 원인"):
                with self.subTest(source=source, q=q):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED),
                                     [("logs_incident", "kubernetes alert cause")])
            # No cause, a how-to, a document, no Kubernetes word, a named object: as before.
            for q in ("Supervisor 알림", "VKS 알림 있어?", "Supervisor 알림 개수", "VKS 알림 원인 해결 방법",
                      "VKS 알림 원인 찾는 법", "vCenter 알림 원인", "vCenter 심각 알림 원인", "vSAN 알림 원인",
                      "esx08 알림 원인", "NSX Edge 알림 원인"):
                with self.subTest(source=source, q=q):
                    self.assertNotIn(("logs_incident", "kubernetes alert cause"),
                                     pre_route(source, q, {"request": q}, None, self.MOUNTED))
            q = "VKS 알림 원인"
            self.assertEqual(pre_route(source, q, {"request": q, "name": "ks-sup01"}, None, self.MOUNTED), [])
        # A document question about such an alert is not a cause analysis (the 심각 rung never checked; left as it was).
        for q in ("VKS 알림 원인 KB", "VKS 알림 원인 docs", "VKS 알림 원인 관련 자료", "VKS 알림 원인 기술 문서"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ops_query", q, {"request": q}, None, self.MOUNTED), [])

    @unittest.skipUnless(_logs_installed(), "logs_mcp not installed")
    def test_a_question_about_the_alerts_themselves_is_not_an_alert_cause(self):
        # R678-1: "VKS 알림이 왜 안 와?" went to logs_incident and was answered "조건에 맞는 알림 1건" -- the opposite of what
        # was asked. An alert that does not arrive, is missing, is mailed or set up, or comes too often is Operations' alert
        # definitions and notifications, not a fault to analyse. The 심각 rung follows the same rule since #850 L-04b.
        # R678-2: a count, documents and a Kubernetes Warning event stay where they were too.
        from brcm_mcp.handover import pre_route
        for source in ("ops_query", "vcenter_query", "nsx_query"):
            for q in ("VKS 알림이 왜 안 와?", "Supervisor 알림 메일이 왜 안 와", "VKS 알림 없는 이유", "Supervisor 알림 안 뜨는 이유",
                      "VKS 알림 설정이 왜 안 돼", "Supervisor 알림 정의 이유", "Supervisor 알림이 왜 이렇게 많아?",
                      "VKS 알림 notification 이 안 오는 이유", "VKS 알림 원인 몇 개야",
                      "Supervisor 알림 원인 개수", "how many VKS alerts and why", "파드 경고 이벤트 원인",
                      "Supervisor 경고 이벤트 원인"):
                with self.subTest(source=source, q=q):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [])
            # The causes themselves still go (L-04), also with an absence or a setting said of the fault, not the alert.
            for q in ("VKS 알림 원인", "Supervisor 긴급 알림 원인", "Supervisor 심각 문제 원인",
                      "Supervisor 응답 없음 심각 알림 원인", "설정 변경 후 Supervisor 심각 알림 원인"):
                with self.subTest(source=source, q=q):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED),
                                     [("logs_incident", "kubernetes alert cause")])

    @unittest.skipUnless(_logs_installed(), "logs_mcp not installed")
    def test_a_critical_alert_cause_that_main_sent_to_logs_incident_still_goes(self):
        # R678r2-2: a fault cause said with 심각 still goes to logs_incident ("응답 없음", a fault not going away, a count as the
        # alert's condition). #850 L-04b (admin decision 11-21) moved the questions about the alerts themselves out of the 심각
        # rung -- see test_a_question_about_the_critical_alerts_themselves_is_operations.
        from brcm_mcp.handover import pre_route
        for source in ("ops_query", "vcenter_query", "nsx_query"):
            for q in ("Supervisor 심각 알림 응답 없음 원인", "Supervisor 심각 알림 해결이 안 돼 원인",
                      "설정 변경 후 Supervisor 심각 알림 원인",
                      # 없 as an alert name that says the fault, at any severity ("응답 없음", "노드 없음").
                      "Supervisor 알림 응답 없음 원인", "VKS 노드 없음 알림 원인",
                      # R678r2-5: a count said as the alert's condition.
                      "VKS 노드 개수 부족 알림 원인", "VKS node count insufficient alert why"):
                with self.subTest(source=source, q=q):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED),
                                     [("logs_incident", "kubernetes alert cause")])
            # R678r3-1: an alert that arrived and a fault after it still go to logs_incident.
            for q in ("Supervisor 심각 알림 메일 받았는데 원인이 뭐야", "Supervisor 심각 알림 webhook 으로 들어왔는데 원인",
                      "Supervisor 심각 알림 후 파드가 안 뜨는 원인", "Supervisor 심각 alert 후 pods not coming up 원인",
                      "Supervisor 심각 알림 왔는데 파드가 계속 안 떠 원인", "VKS 알림 뜬 뒤 노드가 안 올라오는 원인",
                      "Supervisor 심각 알림 메일 왔어 원인 찾아줘", "VKS 심각 알림 디스크 많이 찬 원인",
                      # R906-1: a subject or a fault after the alert word is the fault's, whatever judgement word follows.
                      "VKS 심각 알림 메모리 많이 쓰는 원인", "VKS 심각 알림 etcd 리더 자주 바뀌는 원인",
                      "VKS 심각 알림 네트워크 설정 오류 원인", "Supervisor 심각 알림 방화벽 규칙 차단 원인",
                      "VKS 심각 알림 control plane 안 뜨는 원인", "Supervisor 심각 알림 harbor 안 떠 원인",
                      "Supervisor 심각 알림 설정은 안 바꿨는데 왜 떠", "VKS 심각 알림 임계값 넘은 디스크 원인",
                      "Supervisor 심각 알림 임계값 초과 원인", "Supervisor 심각 알림 사라진 뒤 다시 뜬 원인",
                      # R906-2: an alert that does not clear is the fault going on.
                      "VKS 심각 알림이 사라지지 않는 원인", "Supervisor 심각 알림이 계속 떠 있는 원인",
                      "Supervisor critical alert, control plane not coming up why",
                      # R906r2: a Kubernetes word after the alert word is the judgement's subject; a bare 반복.
                      "VKS 심각 알림 tkg 안 떠 원인", "Supervisor 심각 알림 쿠버네티스 안 뜨는 원인", "Supervisor 심각 알림 계속 떠 원인",
                      "Supervisor 심각 알림 패치 후 반복 원인", "Supervisor 심각 알림 받았는데 안 와 원인 뭐야"):
                with self.subTest(source=source, q=q):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED),
                                     [("logs_incident", "kubernetes alert cause")])
            self.assertEqual(pre_route(source, "VKS 알림 개수가 부족 원인", {"request": "VKS 알림 개수가 부족 원인"}, None,
                                       self.MOUNTED), [])

    @unittest.skipUnless(_logs_installed(), "logs_mcp not installed")
    def test_a_question_about_the_critical_alerts_themselves_is_operations(self):
        # #850 L-04b, admin decision 11-21: a question about the alerts themselves -- a flood, an absence or a delivery
        # failure, their settings -- is Operations' at every severity; the 심각 rung sent these to logs_incident on main while
        # the same sentence without 심각 stayed. The 10-character window also lost an absence said further on.
        from brcm_mcp.handover import pre_route
        for source in ("ops_query", "vcenter_query", "nsx_query"):
            for q in ("Supervisor 심각 알림이 많이 오는 원인", "Supervisor 심각 알림 개수 많은 원인", "Supervisor 심각 알림 사라진 이유",
                      "알림 설정 변경 후 Supervisor 심각 알림 원인", "Supervisor 심각 알림 왜 안 와",
                      "Supervisor 심각 알림 메일이 왜 안 와", "Supervisor 심각 알림 메일 발송 실패 원인",
                      "Supervisor 심각 알림 임계값 원인", "Supervisor critical alerts too many why",
                      "Supervisor 알림이 지난주부터 갑자기 계속 안 오는 이유", "VKS 심각 알림이 어제부터 하나도 안 들어오는 이유",
                      "Supervisor 알림이 너무 자주 오는 원인", "Supervisor 알림 폭주 원인", "VKS 알림이 계속 울리는 이유",
                      # R906 P3: other endings and words of the same questions.
                      "Supervisor 심각 알림을 받지 못한 이유", "Supervisor 심각 알림 못 받은 이유", "Supervisor 심각 알림 누락 원인",
                      "Supervisor 심각 알림 중복으로 와 원인", "VKS 심각 알림 급증 원인", "Supervisor 심각 알림 메일 안 감 원인",
                      "VKS 심각 alerts not being sent why", "Supervisor critical alerts stopped why",
                      "Supervisor 심각 알림이 패치 뒤로 안 와 원인",
                      # R906r2-2: polite endings (form 3).
                      "Supervisor 심각 알림이 안 와요 이유 알려주세요", "Supervisor 심각 알림이 너무 많이 와요 원인이 뭘까요",
                      "Supervisor 심각 알림 왜 안 오나요", "VKS 심각 알림이 안 들어와요 왜", "VKS 심각 알림이 계속 울려요 원인",
                      "Supervisor 심각 알림이 안 뜨네 왜", "Supervisor 심각 알림 안 오는 이유는", "Supervisor 심각 알림 켜놨는데 왜 안 와"):
                with self.subTest(source=source, q=q):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [])

    @unittest.skipUnless(_logs_installed(), "logs_mcp not installed")
    def test_main_keeps_its_answer_for_the_other_severities(self):
        # R906-P1b: the first try's block list sent these alert-delivery questions to logs_incident; main keeps them.
        from brcm_mcp.handover import pre_route
        for q in ("VKS 알림 켜놨는데 왜 안 와", "Supervisor 알림 등록했는데 안 오는 이유", "VKS 알림이 업그레이드 후 안 와 원인",
                  "Supervisor 알림 메일이 업그레이드 뒤 안 와 원인", "Supervisor 알림이 노드 다운인데 안 와 이유",
                  "VKS alert for pods not firing why", "Supervisor 알림 뜬금없이 계속 와 원인"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ops_query", q, {"request": q}, None, self.MOUNTED), [])

    @unittest.skipUnless(_logs_installed(), "logs_mcp not installed")
    def test_an_alert_not_arriving_said_with_경고_or_in_english_is_not_an_alert_cause(self):
        # R678r2-3: R678-1's shape went to logs_incident when the alert word was 경고 or the sentence English ("why no VKS
        # alerts" says the absence before the word). main left them where the model sent them.
        from brcm_mcp.handover import pre_route
        for source in ("ops_query", "vcenter_query", "nsx_query"):
            for q in ("Supervisor 경고 왜 안 떠", "Supervisor 경고 알림이 안 와요 왜", "why no VKS alerts",
                      "VKS alert not firing why", "Supervisor critical alert not firing why", "VKS alerts not received why",
                      "Supervisor alarms not firing why"):
                with self.subTest(source=source, q=q):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [])
            # "no" before a fault word is the fault: still a cause.
            q = "Supervisor no response alert why"
            self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED),
                             [("logs_incident", "kubernetes alert cause")])

    @unittest.skipUnless(_logs_installed(), "logs_mcp not installed")
    def test_driver_and_technology_words_are_not_a_cause_target(self):
        # The QA round-2 sentences, end to end.
        from brcm_mcp.handover import pre_route
        for q in ("e1000e 드라이버 장애 원인", "i40en 링크 장애 원인", "log4j 오류 원인",
                  "vsphere8 업그레이드 실패 원인"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("vcenter_query", q, {"request": q}, None, self.MOUNTED), [])
        # 심각 is a severity: the worst alert and its logs (QA L9; ops' VKS answers no cause, 159 10-19).
        self.assertEqual(pre_route("ops_query", "Supervisor 심각 문제 원인", {"request": "Supervisor 심각 문제 원인"},
                                   None, self.MOUNTED), [("logs_incident", "kubernetes alert cause")])
        # 심각한/심각하게 say how bad a fault is: still the Supervisor's logs (QA on f139cf1).
        for q in ("k8s 파드 심각한 오류 원인", "쿠버네티스 노드 심각하게 재시작되는 이유", "VKS 클러스터 심각한 장애 원인"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ops_query", q, {"request": q}, None, self.MOUNTED),
                                 [("logs_query", "kubernetes cause")])
        # Not the worst alert anywhere either: the Supervisor's logs (QA M13, 10-19).
        self.assertEqual(pre_route("vcenter_query", "k8s 장애 원인 알려줘", {"request": "k8s 장애 원인 알려줘"},
                                   None, self.MOUNTED), [("logs_query", "kubernetes cause")])
        for q in ("esx08 i40en 장애 원인", "10.0.0.15 오류 원인"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ops_query", q, {"request": q}, None, self.MOUNTED),
                                 [("logs_incident", "cause")])
        # An object's own fault: the merged analysis (incident.py, 10-26).
        self.assertEqual(pre_route("ops_query", "esx08 장애 원인이 뭐야?", {"request": "esx08 장애 원인이 뭐야?"},
                                   None, self.MOUNTED), [("incident", "incident analysis")])

    def test_a_cause_question_stays_with_its_product_when_logs_mcp_cannot_load(self):
        # The cause route is only there with the logs tools mounted; a logs
        # package that cannot import (or a helper that raises) means "no
        # target", never a crash of the gateway (CLAUDE.md rule 3).
        from unittest import mock
        from brcm_mcp.handover import object_name, pre_route
        q = "esx08 장애 원인이 뭐야?"
        with mock.patch.dict(sys.modules, {"logs_mcp.timewin": None}):
            self.assertEqual(object_name(q), "")
            self.assertEqual(pre_route("ops_query", q, {"request": q}, None, self.MOUNTED), [])
        if _logs_installed():
            with mock.patch("logs_mcp.timewin.object_name", side_effect=RuntimeError("broken")):
                self.assertEqual(pre_route("ops_query", q, {"request": q}, None, self.MOUNTED), [])

    def test_log_paths_and_how_to_view_logs_stay_with_the_documents(self):
        # QA round 2: narrowing "경로" and "어떻게" to a few verbs sent these
        # document questions to logs_query (the alarm one to logs_incident).
        from brcm_mcp.handover import is_how_to, pre_route
        for q in ("vCenter 로그 경로 알려줘", "ESXi 로그 파일 경로", "vpxd 로그 경로가 어디야", "esx08 로그 경로 어디야?",
                  "vmkernel.log 경로", "vCenter 로그 어떻게 봐?", "ESXi 로그 어떻게 보나요", "ESXi 로그는 어떻게 보면 돼?",
                  "esx08 로그 어떻게 다운로드해", "syslog 어떻게 보내?", "vCenter 로그 어떻게 남겨?",
                  "vCenter 알람 로그 어떻게 봐?", "syslog 서버 지정하는 법", "vm-support 로그 받는 법"):
            with self.subTest(q=q):
                self.assertTrue(is_how_to(q))
                self.assertEqual(pre_route("vcenter_query", q, {"request": q}, None, self.MOUNTED), [])
        for q in ("어떻게 보나요", "어떻게 보면 돼?", "어떻게 다운로드해", "어떻게 남겨?", "esx08 상태 어떻게 되는지 확인"):
            with self.subTest(q=q):
                self.assertTrue(is_how_to(q))
        for q in ("esx08 장애 원인은 어떻게 돼?", "esx08 스토리지 경로 장애 로그 보여줘", "esx08 multipath 경로 끊김 로그",
                  "'NFS datastore export' 들어간 로그 찾아줘", '"vmkernel.log 경로" 가 찍힌 로그 검색'):  # quoted = line text
            with self.subTest(q=q):
                self.assertFalse(is_how_to(q))

    def test_log_questions_about_integration_power_and_access_events_go_to_logs(self):
        # QA round 2: the settings filter caught every sentence with 연동, 꺼진,
        # 비활성, 보존 or "integration", though these ask what happened.
        from brcm_mcp.handover import pre_route
        for source, q in (("nsx_query", "NSX 연동 실패 로그"), ("vcenter_query", "vCenter 연동 오류 로그 보여줘"),
                          ("ops_query", "Ops 와 vCenter 연동 실패 로그"), ("nsx_query", "integration 오류 로그"),
                          ("vcenter_query", "VM 꺼진 시점 로그 보여줘"), ("vcenter_query", "esx08 전원 꺼진 이유 로그"),
                          ("vcenter_query", "SSH 비활성화 로그 보여줘"), ("vcenter_query", "lockdown 비활성화한 사람 로그"),
                          ("vcenter_query", "esx08 HA 활성화한 이후 로그"), ("vcenter_query", "esx08 로그 보존된거 보여줘"),
                          ("vcenter_query", "esx08 연동 실패 로그"), ("ops_query", "Log Insight 연동 상태 오류 로그")):
            with self.subTest(q=q):
                self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [("logs_query", "log lines")])

    def test_a_storage_path_or_a_state_question_is_not_a_how_to(self):
        # QA 2026-10-16: "경로" (a storage path) and "어떻게 돼?" (a state) kept
        # these away from logs.
        from brcm_mcp.handover import pre_route
        cases = [("vcenter_query", "esx08 스토리지 경로 장애 로그 보여줘", [("logs_query", "log lines")]),
                 ("vcenter_query", "esx08 APD 경로 다운 로그", [("logs_query", "log lines")]),
                 ("vcenter_query", "esx08 HBA 경로 실패 원인", [("logs_incident", "cause")]),
                 ("ops_query", "esx08 장애 원인은 어떻게 돼?", [("incident", "incident analysis")]),   # a state, merged (10-26)
                 # How-to forms stay with the documents.
                 ("vcenter_query", "esx08 로그 어떻게 확인해?", []),
                 ("vcenter_query", "esx08 로그 어떻게 하면 봐?", []),
                 ("vcenter_query", "esx08 syslog 경로 설정", []),
                 ("vcenter_query", "esx08 로그 경로 변경", []),
                 ("vcenter_query", "esx08 로그 위치", [])]
        for source, q, want in cases:
            with self.subTest(q=q):
                self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), want)

    def test_what_happened_to_an_object_is_a_log_question_even_with_a_procedure_verb(self):
        # QA round 3: "확인해줘"/"봐줘" made "어떻게 된건지" a how-to and the
        # sentence stayed with the product.
        from brcm_mcp.handover import is_how_to, pre_route
        for source, q in (("ops_query", "esx08 어떻게 된건지 로그 확인해줘"),
                          ("nsx_query", "어젯밤 Edge 어떻게 됐는지 로그 봐줘"),
                          ("ops_query", "esx08 장애 원인 어떻게 돼? 로그 확인해줘"),
                          ("nsx_query", "Edge 어떻게 된거야 로그 봐줘")):
            with self.subTest(q=q):
                self.assertFalse(is_how_to(q))
                self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED),
                                 [("logs_query", "log lines")])
        for q in ("esx08 상태 어떻게 되는지 확인", "ESXi 로그 어떻게 되어 있는지 확인 방법"):
            with self.subTest(q=q):
                self.assertTrue(is_how_to(q))

    def test_where_to_view_export_and_forward_logs_stay_with_the_documents(self):
        # QA round 3: these went to logs_query and came back as log lines.
        from brcm_mcp.handover import is_how_to, pre_route
        for source, q in (("nsx_query", "NSX 로그 어디서 봐?"), ("vcenter_query", "esx08 로그 어디서 확인해?"),
                          ("vcenter_query", "ESXi 로그 어디서 보나요"), ("nsx_query", "NSX Edge 로그 내보내기"),
                          ("nsx_query", "NSX 로그 export"), ("ops_query", "ESXi 로그를 Logs 로 보내려면?"),
                          ("vcenter_query", "esx08 로그 보려면?")):
            with self.subTest(q=q):
                self.assertTrue(is_how_to(q))
                self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [])

    def test_a_purpose_clause_with_a_log_request_is_not_a_how_to(self):
        # Final review 2026-10-16: "~려면" made these document questions.
        from brcm_mcp.handover import is_how_to, pre_route
        for q in ("esx08 장애 원인 파악하려면 로그 보여줘", "esx08 오류 원인 알려면 로그 봐줘",
                  "esx08 에러 확인하려면 로그 보여줘"):
            with self.subTest(q=q):
                self.assertFalse(is_how_to(q))
                self.assertEqual([t for t, _ in pre_route("nsx_query", q, {"request": q}, None, self.MOUNTED)],
                                 ["logs_query"])
        for q in ("ESXi 로그를 Logs 로 보내려면?", "syslog 서버로 보내려면 어떻게 해?", "esx08 로그 보려면"):
            with self.subTest(q=q):
                self.assertTrue(is_how_to(q))

    def test_a_path_that_went_down_on_a_named_host_is_a_fault_without_a_storage_word(self):
        # QA round 3: without 스토리지/HBA/APD the "경로" kept these away from logs.
        from brcm_mcp.handover import is_how_to, pre_route
        for q in ("esx08 경로 다운 로그", "esx08 경로 장애 로그", "esx08 경로 끊김 로그"):
            with self.subTest(q=q):
                self.assertFalse(is_how_to(q))
                self.assertEqual(pre_route("ops_query", q, {"request": q}, None, self.MOUNTED),
                                 [("logs_query", "log lines")])
        # Where the logs are, a download path, and an unnamed outage procedure stay how-tos.
        for q in ("esx08 로그 경로 어디야?", "로그 파일 경로", "esx08 로그 다운로드 경로", "경로 다운 시 조치",
                  "HBA 경로 장애 해결 방법"):
            with self.subTest(q=q):
                self.assertTrue(is_how_to(q))
                # Not logs; a fix/procedure goes to vCenter's documents (rehearsal 2026-10-22).
                self.assertIn(pre_route("ops_query", q, {"request": q}, None, self.MOUNTED),
                              ([], [("vcenter_query", "kb how-to")]))

    def test_log_collection_that_is_not_working_is_a_log_question(self):
        # QA round 3: "수집" read as "how to collect" and these stayed with the product.
        from brcm_mcp.handover import is_how_to, pre_route
        for q in ("esx08 로그 수집 안 되는 이유", "esx08 로그 수집되고 있어?", "esx08 로그가 수집 안 돼",
                  "esx08 로그 수집 실패"):
            with self.subTest(q=q):
                self.assertFalse(is_how_to(q))
                self.assertEqual(pre_route("ops_query", q, {"request": q}, None, self.MOUNTED),
                                 [("logs_query", "log lines")])
        for q in ("로그 수집 방법", "esx08 로그 수집 방법", "로그 수집 안 될 때 해결 방법", "NSX 로그 번들 수집 방법"):
            with self.subTest(q=q):
                self.assertTrue(is_how_to(q))
                self.assertEqual(pre_route("ops_query", q, {"request": q}, None, self.MOUNTED), [])

    def test_a_broken_logs_helper_warns_once_then_stays_at_debug(self):
        # QA round 2: the failure was logged only at debug, so cause routing
        # turned off with nothing in the default log.
        import logging
        from unittest import mock
        from brcm_mcp import backends
        with mock.patch.object(backends, "_logs_helper_warned", False), \
                mock.patch.dict(sys.modules, {"logs_mcp.timewin": None}), \
                self.assertLogs("brcm_mcp.backends", level="DEBUG") as logs:
            for _ in range(3):
                self.assertEqual(backends.logs_object_name("esx08 장애 원인"), "")
        levels = [r.levelno for r in logs.records]
        self.assertEqual(levels, [logging.WARNING, logging.DEBUG, logging.DEBUG])

    @staticmethod
    def guarded_fallback_cases():
        # (the package to block, a call of the helper(s), what comes back without the package) for every
        # helper backends reads through a protected import. A method of its own, not a local of the test
        # that runs the cases: test_every_guarded_product_helper_has_a_fallback_case reads the same list
        # and compares it with the helpers it finds in the source, so a helper cannot come in with no
        # case (BACKLOG #105 -- ten had). The helper a case covers is the backends attribute its lambda
        # names; keep the call a plain `backends.<helper>(...)`.
        from brcm_mcp import backends
        return [
            ("logs_mcp", lambda: backends.logs_object_name("esx08 장애 원인"), ""),
            ("logs_mcp", lambda: backends.logs_kb_patterns(), ()),
            ("logs_mcp", lambda: backends.logs_searched_phrases('"NFS datastore" 들어간 로그'), ()),
            ("logs_mcp", lambda: backends.logs_topic_label("GPU 로그"), ""),
            # admin re-QA on #503 (503-3): the fourteenth symbol had no case here.
            ("logs_mcp", lambda: backends.logs_pod_states("CrashLoopBackOff 원인 로그"), ()),
            ("logs_mcp", lambda: backends.logs_asks_export("Logs 에서 로그 export 하는 법"), False),
            # True: with no way to read a period every sentence is a value question -- the document route is off (R782r3-1).
            ("logs_mcp", lambda: backends.logs_reads_period("새벽 3시 로그 수집 방법"), True),
            ("logs_mcp", lambda: backends.logs_period_how("어제 9시부터 2시간 오류 로그 보여줘"), ""),
            ("product_mcp", lambda: (backends.ops_alert_topics(), backends.ops_detail_topics()), (((), ()), ())),
            ("product_mcp", lambda: backends.ops_capacity_words(), ((), (), None)),
            ("product_mcp", lambda: backends.ops_points_at_a_vm("이 VM CPU 사용률은?"), False),
            ("product_mcp", lambda: backends.ops_asks_packet_drop("sc-fill01 VM 에서 패킷드롭이 있는지 확인해 봐."), False),
            ("vcenter_mcp", lambda: backends.vcenter_pnic_drop_window("esx10 NIC 패킷 드롭"), ""),
            ("vcenter_mcp", lambda: backends.vcenter_pnic_drop_minutes("최근 7일 esx10 물리 NIC 드롭"), 0),
            ("product_mcp", lambda: backends.ops_drop_period_minutes("최근 7일 esx10 물리 NIC 드롭"), 0),
            ("product_mcp", lambda: backends.ops_topic("어젯밤 esx08 끊긴 원인"), ""),
            ("product_mcp", lambda: backends.ops_words_out("어젯밤 esx08 끊긴 원인", "disconnect"), ("어젯밤 esx08 끊긴 원인", 0)),
            ("product_mcp", lambda: backends.ops_period("어젯밤 esx08 끊긴 원인", 1766383200000), None),
            ("product_mcp", lambda: backends.ops_uptime_named("esx08 업타임"), ""),
            ("product_mcp", lambda: backends.ops_reads_the_words("어젯밤 esx08 끊긴 원인", ["어젯밤"], 1766383200000), False),
            ("vcenter_mcp", lambda: backends.vcenter_asks_space_users("왜 공간이 부족해?"), False),
            ("vcenter_mcp", lambda: backends.vcenter_order_refused("유휴 VM 다 지워줘"), ""),
            ("vcenter_mcp", lambda: backends.vcenter_sweep_key("VMware Tools 버전 현황"), ""),
            ("vcenter_mcp", lambda: backends.host_connection_hint("esx11 연결 끊김 해결 방법", "esx11"), ""),
            ("vcenter_mcp", lambda: backends.vcenter_alert_symptom("TRUSTED_ROOTS 인증서 만료 alarm 이 떠"), False),
            ("vcenter_mcp", lambda: backends.vcenter_asks_vks_certs("VKS 인증서 만료일 조회해줘"), False),
            ("vcenter_mcp", lambda: backends.vcenter_ip_owner("192.168.201.8 업타임"), ""),
            ("nsx_mcp", lambda: backends.nsx_sweep_key("LB 구성 보여줘"), ""),
            # Without nsx_mcp NSX's slot of the ledger's follow column is never written (#1025, the NSX part).
            ("nsx_mcp", lambda: backends.nsx_turn_context(), (None, "", {})),
            # BACKLOG #105 (2026-12-19): ten guarded helpers had come in with no case here -- a green suite said
            # nothing about what they return, or whether the operator is told, when their product is missing.
            # The defaults are the ones backends.py passes to _guarded today, read from the source.
            ("vcenter_mcp", lambda: backends.vcenter_support_bundle("vCenter 지원 번들 어디서 받아?"), False),
            ("nsx_mcp", lambda: backends.nsx_asks_vm_pair("sc-fill01 VM 과 sc-mig01 VM 통신에 문제가 있는지 확인해봐"), False),
            ("avi_mcp", lambda: backends.avi_asks_check("VIP 10.0.0.10 접속이 안 돼"), False),
            ("vcenter_mcp", lambda: backends.asks_for_solution("해결 방법 알려줘"), False),
            ("vcenter_mcp", lambda: backends.vcenter_reads_rest("VM 나머지 보여줘"), False),
            # (None, None): the box is then given to neither product, and vCenter answers from its own memory.
            ("vcenter_mcp", lambda: backends.turn_context(), (None, None)),
            ("product_mcp", lambda: backends.ops_kind_words(), ()),
            ("nsx_mcp", lambda: backends.nsx_asks_backup_setting("NSX 백업 설정 보여줘"), False),
            ("nsx_mcp", lambda: backends.nsx_asks_alarm_cause("NSX 알람 원인 알려줘"), False),
            ("vcenter_mcp", lambda: backends.vcenter_lists_failed_vmotion("실패한 vMotion 있어?"), False),
            ("vcenter_mcp", lambda: backends.vcenter_reads_certificates("STS 인증서 만료일"), False),
            ("vcenter_mcp", lambda: backends.vcenter_reads_licenses("평가판으로 도는 호스트 있어?"), False),
            ("vcenter_mcp", lambda: backends.vcenter_asks_vsphere_eos("vSphere 7 지원 종료일 알려줘"), False),
            ("vcenter_mcp", lambda: backends.vcenter_lists_all_of("ks-m01 VM 목록", "ks-m01"), False),
            ("vcenter_mcp", lambda: backends.vcenter_dates_the_end("VCF 9 지원 종료일"), False),
            ("vcenter_mcp", lambda: backends.vcenter_picks_hosts_by_connection("연결 안 된 호스트 있어?"), False),
            ("vcenter_mcp", lambda: backends.vcenter_eos_part("vSphere 8 NFS 지원 종료일 알려줘"), ""),
        ]

    def test_every_guarded_product_helper_falls_back_and_warns_once(self):
        # Pinned before the 2026-11-09 refactor ([5]): each helper the gateway reads through a protected
        # import (CLAUDE.md rule 1) returns its default when the product package cannot be imported, and
        # says so exactly once per process at WARNING with the traceback -- the operator's only sign that a
        # route went quiet (rule 3: the gateway itself keeps running). ops_alert_topics and ops_detail_topics
        # read the same class data, so the two together are one warning.
        # Each case starts from fresh state by patching BACKENDS_STATE, not by importlib.reload: a reload
        # rebinds every class and function in backends while server and handover keep the ones they
        # imported (server.Backend was no longer backends.Backend after this test, BACKLOG #68).
        import builtins
        import logging
        from unittest import mock
        from brcm_mcp import backends
        bound = (backends.Backend, backends.BACKENDS, backends._guarded, backends.logs_object_name)
        cases = self.guarded_fallback_cases()
        real = builtins.__import__
        for package, call, default in cases:
            with self.subTest(call=call.__code__.co_consts):

                def blocked(name, *a, _pkg=package, **k):
                    if name == _pkg or name.startswith(_pkg + "."):
                        raise ImportError(f"{_pkg} blocked for the test")
                    return real(name, *a, **k)
                # A fresh "not yet warned" state for this helper; the state before the test is back after it.
                with mock.patch.multiple(backends, **{n: fresh() for n, fresh in self.BACKENDS_STATE.items()}), \
                        mock.patch.object(builtins, "__import__", blocked), \
                        self.assertLogs("brcm_mcp.backends", level="DEBUG") as logs:
                    for _ in range(3):
                        self.assertEqual(call(), default)
                warnings = [r for r in logs.records if r.levelno == logging.WARNING]
                self.assertEqual(len(warnings), 1, [r.getMessage() for r in logs.records])
                self.assertIsNotNone(warnings[0].exc_info)
                self.assertTrue(all(r.levelno <= logging.WARNING for r in logs.records))
        for before, now in zip(bound, (backends.Backend, backends.BACKENDS, backends._guarded,
                                       backends.logs_object_name)):
            self.assertIs(now, before)

    def test_the_guarded_import_list_matches_the_source(self):
        # CLAUDE.md rule 1 keeps the list of protected product imports by hand, and a hand-written list
        # falls behind the code (it read 5 while the code had 10). backends.GUARDED is that list in code:
        # every `from <product package> import <symbol>` in backends.py must be in it, and nothing else.
        import ast
        import inspect
        from brcm_mcp import backends
        found = set()
        for node in ast.walk(ast.parse(inspect.getsource(backends))):
            if (isinstance(node, ast.ImportFrom) and node.module
                    and node.module.split(".")[0] in self.GUARDED_PACKAGES):
                found.update(f"{node.module}.{alias.name}" for alias in node.names)
        self.assertEqual(found, set(backends.GUARDED))
        self.assertEqual(len(backends.GUARDED), len(set(backends.GUARDED)))

    # The product packages whose imports the two source checks here look for. One tuple for both: with
    # two, the list check and the case check would disagree about what a guarded import is.
    GUARDED_PACKAGES = ("logs_mcp", "product_mcp", "vcenter_mcp", "nsx_mcp", "avi_mcp")

    def test_every_guarded_product_helper_has_a_fallback_case(self):
        # BACKLOG #105: "a protected import that fails leaves the tests green -- the feature is just off"
        # (CLAUDE.md rule 1), and the only test of what "off" returns is the list of cases above. Nothing
        # compared that list with the code, and ten of thirty-one helpers had no case (2026-12-19).
        # GUARDED cannot be the other side: a symbol is not a helper (match_route feeds three helpers,
        # ops_drop_period_minutes reads two symbols). So the helpers are found in the source -- every
        # public module-level function of backends that imports from a product package, itself or
        # through a module-level function it calls (_alert_topic_data) -- and each must be named by a case.
        import ast
        import inspect
        from brcm_mcp import backends
        functions = {node.name: node for node in ast.parse(inspect.getsource(backends)).body
                     if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}

        def product_symbols(node):
            return {f"{n.module}.{alias.name}" for n in ast.walk(node)
                    if isinstance(n, ast.ImportFrom) and n.module
                    and n.module.split(".")[0] in self.GUARDED_PACKAGES
                    for alias in n.names}

        def reached(name, seen):
            # `name` and the module-level functions it calls, however deep.
            if name not in seen:
                seen.add(name)
                for n in ast.walk(functions[name]):
                    if isinstance(n, ast.Name) and n.id in functions:
                        reached(n.id, seen)
            return seen

        reads = {name: set().union(*(product_symbols(functions[f]) for f in reached(name, set())))
                 for name in functions}
        helpers = {name for name, symbols in reads.items() if symbols and not name.startswith("_")}
        covered = {name for _package, call, _default in self.guarded_fallback_cases()
                   for name in call.__code__.co_names} & helpers
        self.assertEqual(sorted(helpers - covered), [],
                         "guarded helpers of backends.py with no case in guarded_fallback_cases")
        # And the other way round, against the hand-kept list: every GUARDED symbol is imported inside a
        # helper some case runs. A product import at module level, in a class or in a function no public
        # helper calls is in GUARDED by the check above and yet behind no case -- this is where it fails.
        self.assertEqual(set().union(*(reads[name] for name in covered)), set(backends.GUARDED))

    def test_no_guarded_product_helper_warns_while_its_product_is_there(self):
        # The fallback cases say what "off" returns; this is the other half -- that nothing is off here.
        # A product that renames or reshapes what a helper reads (a function, ToolService's class data,
        # period_of's arguments) turns that route off and every other test stays green, since the
        # fallback is a legal answer (CLAUDE.md rule 1: "it is only in the log"). So the log is read:
        # with the products importable, as in CI, no case's call may warn. Fresh state per case -- a key
        # an earlier test left in _warned would keep a broken helper quiet.
        from unittest import mock
        from brcm_mcp import backends
        for _package, call, _default in self.guarded_fallback_cases():
            with self.subTest(call=call.__code__.co_consts):
                with mock.patch.multiple(backends, **{n: fresh() for n, fresh in self.BACKENDS_STATE.items()}), \
                        self.assertNoLogs("brcm_mcp.backends", level="WARNING"):
                    call()

    # The per-process state backends keeps: the helpers that have warned, logs_object_name's own flag, and
    # the one cached read. The guarded-helper check above resets exactly these per case, so a new flag or
    # cache must join this list or that check would see the state an earlier case left (BACKLOG #68).
    BACKENDS_STATE = {"_warned": set, "_logs_helper_warned": lambda: False, "_logs_kb_cache": lambda: None}

    def test_backends_keeps_no_process_state_but_the_listed_flags_and_cache(self):
        # Found in the source, as the guarded import list is. Counted as state that outlives one call:
        #   - a module-level name a function or lambda rebinds (`global x`) or changes in place
        #     (`x.add(...)`, `x[k] = ...`, `del x[k]`, `x.attr = ...`, `x.attr += 1`);
        #   - a function that keeps its answers (@lru_cache, @cache, @cached_property);
        #   - a mutable default argument (`def f(k, _memo={})`).
        # Module-level names include tuple targets and names bound inside module-level if/try blocks; a
        # function's own local of the same name is not the module's. Not caught (none in backends, and
        # unusual here): setattr on the module, attributes set on a function, state in a closure (nonlocal).
        import ast
        import inspect
        from brcm_mcp import backends
        tree = ast.parse(inspect.getsource(backends))

        def top_level(body):
            for node in body:
                yield node
                if isinstance(node, (ast.If, ast.Try)):
                    for part in (node.body, node.orelse, getattr(node, "finalbody", []),
                                 *[h.body for h in getattr(node, "handlers", [])]):
                        yield from top_level(part)

        def names(target):
            if isinstance(target, ast.Name):
                yield target.id
            elif isinstance(target, (ast.Tuple, ast.List)):
                for t in target.elts:
                    yield from names(t)
            elif isinstance(target, ast.Starred):
                yield from names(target.value)

        def root(node):
            # The name at the bottom of x, x[k], x.attr, x[k].attr ...
            while isinstance(node, (ast.Subscript, ast.Attribute)):
                node = node.value
            return node.id if isinstance(node, ast.Name) else None

        module_names = set()
        for node in top_level(tree.body):
            for t in (node.targets if isinstance(node, ast.Assign)
                      else [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else []):
                module_names.update(names(t))
        mutating = {"add", "append", "extend", "update", "setdefault", "pop", "clear", "discard", "remove",
                    "insert", "popitem", "sort", "reverse", "difference_update", "intersection_update",
                    "symmetric_difference_update"}
        memoising = {"lru_cache", "cache", "cached_property"}
        mutable = (ast.Dict, ast.List, ast.Set, ast.DictComp, ast.ListComp, ast.SetComp)
        found, memo = set(), set()
        for fn in (n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))):
            args = fn.args
            if any(isinstance(d, mutable) or (isinstance(d, ast.Call) and isinstance(d.func, ast.Name)
                                              and d.func.id in ("dict", "list", "set", "defaultdict"))
                   for d in [*args.defaults, *[k for k in args.kw_defaults if k is not None]]):
                memo.add(getattr(fn, "name", "<lambda>"))
            for dec in getattr(fn, "decorator_list", []):
                dec = dec.func if isinstance(dec, ast.Call) else dec
                if (dec.id if isinstance(dec, ast.Name) else getattr(dec, "attr", None)) in memoising:
                    memo.add(fn.name)
            body = list(ast.walk(fn))
            declared = {n for node in body if isinstance(node, ast.Global) for n in node.names}
            local = {a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg) if a}
            local |= {n for node in body if isinstance(node, (ast.Assign, ast.AnnAssign, ast.For, ast.With))
                      for t in (node.targets if isinstance(node, ast.Assign)
                                else [node.target] if isinstance(node, (ast.AnnAssign, ast.For))
                                else [i.optional_vars for i in node.items if i.optional_vars])
                      for n in names(t)}
            local -= declared
            found |= declared
            for node in body:
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr in mutating):
                    hit = root(node.func.value)
                elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
                    targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
                    hits = {root(t) for t in targets if isinstance(t, (ast.Subscript, ast.Attribute))}
                    found |= {h for h in hits if h and h not in local}
                    continue
                else:
                    continue
                if hit and hit not in local:
                    found.add(hit)
        self.assertEqual((found & module_names) | memo, set(self.BACKENDS_STATE))

    def test_a_how_to_about_alert_logs_stays_with_the_documents(self):
        from brcm_mcp.handover import asks_for_alert_logs, pre_route
        q = "vCenter 알람 로그 수집 방법"
        self.assertFalse(asks_for_alert_logs(q))
        self.assertEqual(pre_route("vcenter_query", q, {"request": q}, None, self.MOUNTED), [])
        self.assertTrue(asks_for_alert_logs("심각 알람 난 객체의 관련 로그 분석해줘"))

    def test_logging_settings_are_not_log_lines(self):
        # QA 2026-10-16: a DFW rule list, an integration state and a retention
        # policy went to logs_query.
        from brcm_mcp.handover import asks_for_log_lines, pre_route
        for source, q in (("nsx_query", "NSX 방화벽 로그 활성화된 규칙 목록"), ("ops_query", "Log Insight 연동 상태"),
                          ("vcenter_query", "vCenter 이벤트 로그 보존 정책"), ("nsx_query", "로그 켜진 DFW 규칙"),
                          ("vcenter_query", "esx08 log retention"), ("nsx_query", "NSX 로그 보관 기간"),
                          ("vcenter_query", "SSH 활성화 여부 로그"), ("ops_query", "Ops integration status 로그")):
            with self.subTest(q=q):
                self.assertFalse(asks_for_log_lines(q))
                self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [])
        self.assertTrue(asks_for_log_lines("esx08 vMotion 활성화 실패 로그"))

    def test_post_route(self):
        from brcm_mcp.handover import post_route
        refused = {"error": "not_available_yet", "owned_by": "VCF Operations"}
        self.assertEqual(post_route(refused, "vcenter_query", "VM CPU 추이", self.MOUNTED), ("ops_query", "owner"))
        self.assertIsNone(post_route(refused, "ops_query", "VM CPU 추이", self.MOUNTED))         # same product
        self.assertIsNone(post_route(refused, "vcenter_query", "VM CPU 추이", {"vcenter_query"}))  # not mounted
        self.assertIsNone(post_route({"ok": True}, "vcenter_query", "VM 목록", self.MOUNTED))
        redirect = {"redirect": "other_tool", "note": "call nsx_query instead"}
        self.assertEqual(post_route(redirect, "vcenter_query", "세그먼트", self.MOUNTED), ("nsx_query", "redirect"))

    def test_an_nsx_alarm_sentence_vcenter_refuses_reaches_nsx(self):
        """#659 G-44: the sentences the product's alarm-cause judgement does not take went from vCenter's alerts refusal
        to Operations' alert table. The refusal is the real vCenter one (roadmap), not a hand-written payload."""
        from brcm_mcp.handover import post_route
        from vcenter_mcp import roadmap
        for q in ("NSX 알람 원인 보여줘", "NSX 알람이 뜬 이유", "NSX 알람 안 사라지는 이유", "NSX alarm root cause",
                  "Why does NSX have alarms?"):
            with self.subTest(q=q):
                refused = roadmap.as_result(roadmap.unsupported_topic(q))
                self.assertEqual(post_route(refused, "vcenter_query", q, self.MOUNTED), ("nsx_query", "nsx alarm"))
                # Without NSX mounted it goes where it went: Operations.
                self.assertEqual(post_route(refused, "vcenter_query", q, self.MOUNTED - {"nsx_query"}), ("ops_query", "owner"))
        # Neighbours stay with Operations: no NSX word, a how-to, another product's word; NSX set aside, NSX as a time
        # or a cause, another object's alarm, an alerts-topic word that is no alarm (review R748-2).
        for q in ("알람 원인 보여줘", "NSX 알람 설정 방법", "VM 알람이 뜬 이유", "nsxt-like 알람이 뜬 이유",
                  "NSX 빼고 알람이 뜬 이유", "NSX 말고 다른 알람 원인", "NSX 연동 후 vCenter 알람이 뜬 이유",
                  "Why did the alarms appear after the NSX upgrade?", "NSX 제외하고 심각도 높은 알람 이유",
                  "NSX 패치 이후 호스트 알람이 왜 떴어?", "NSX 용 vmk 가 있는 호스트의 warning", "NSX 관련 risk 점수",
                  "NSX Edge VM efficiency 보여줘", "NSX 알람 말고 Operations 알림이 뜬 이유"):
            with self.subTest(q=q):
                topic = roadmap.unsupported_topic(q)
                if topic is None:
                    continue
                self.assertEqual(post_route(roadmap.as_result(topic), "vcenter_query", q, self.MOUNTED), ("ops_query", "owner"))

    def test_only_a_sentence_of_nsx_alarms_and_asking_words_is_nsxs(self):
        """R748b-2: a list of set-aside words let "이외의", "말곤", "외에", "없이" through to NSX's alarm table. The judgement
        is an allow-list: cut the NSX-alarm subject, cut the asking words, and only an empty rest is NSX's. Asked of the
        judgement itself so that each form is held, not only the ones the subject regex already stops (R748b-3)."""
        from brcm_mcp.handover import nsx_alarm_only
        for q in ("NSX 알람 원인 보여줘", "NSX 알람이 뜬 이유", "NSX 알람 안 사라지는 이유", "NSX alarm root cause",
                  "Why does NSX have alarms?", "Why does NSX have so many alarms?", "NSX의 알람 원인", "NSX 쪽 알람 원인 알려줘",
                  "NSX 에서 알람이 왜 떴어", "alarms in NSX why", "alerts of NSX-T", "NSX-T 알람이 뜬 이유",
                  "NSX Manager 알람 원인", "NSX 매니저 알람이 뜬 이유", "NSX Edge 알람이 왜 떠", "NSX에 뜬 알람 이유",
                  "nsx 알람이 왜 떠있지", "NSX 경보 알려줘"):
            with self.subTest(q=q):
                self.assertTrue(nsx_alarm_only(q))
        for q in ("NSX 알람 이외의 알람 원인", "NSX 알람 말곤 왜 떴어", "NSX 알람 외에 다른 알람 원인", "NSX 알람 없이 다른 경보 원인",
                  "NSX 알람 제외한 나머지 이유", "NSX 알람 빼고는 뭐가 원인이야", "NSX 알람 말고 뭐가 원인이야",
                  "NSX 알람 아니고 Operations 알림 원인", "NSX 알람은 됐고 vCenter 알람이 뜬 이유", "NSX 알람 및 vCenter 알람 원인",
                  "NSX alarms aside, why other alarms", "NSX alarms except the certificate one", "NSX 알람 원인이 호스트 쪽이야?",
                  "NSX 알람이 인증서 때문 아닌가요?", "NSX Manager VM 알람", "NSX Edge 노드 알람", "nsx-edge-01 알람 원인",
                  "NSX 와 관련 없는 알람 이유", "NSX 빼고 알람이 뜬 이유", "알람 원인 보여줘", "vsan 알람 보여줘",
                  "nsxt-like 알람이 뜬 이유", "NSX 알람 vsan 원인"):
            with self.subTest(q=q):
                self.assertFalse(nsx_alarm_only(q))

    def test_only_a_sentence_of_the_other_releases_and_asking_words_follows_the_cut_table(self):
        """#768 G-50: the follow-up after a one-release lifecycle answer is read by an allow-list (as nsx_alarm_only)."""
        from brcm_mcp.handover import asks_other_releases
        for q in ("다른 버전은?", "다른 버전은요?", "다른 버전도 보여줘", "나머지 버전도 알려줘", "그럼 다른 버전은?", "모든 버전 지원 종료일",
                  "전체 버전 보여줘", "다른 버전 지원 종료일은?", "다른 버전들 일정은?", "그 밖의 버전은?", "그 외 버전은 언제야?",
                  "다른 vSphere 버전은?", "다른 릴리스는?", "other versions?", "what about the other versions?",
                  "the other releases", "show me all the versions", "and the remaining releases?"):
            with self.subTest(q=q):
                self.assertTrue(asks_other_releases(q))
        for q in ("다른 버전으로 업그레이드 방법", "다른 버전 호환성 알려줘", "다른 버전 8 은?", "vSphere 8 은?", "버전은?",
                  "다른 버전 ESXi 설치 파일 받기", "모든 버전 VM 목록", "다른 호스트는?", "나머지 보여줘", "다른 버전 KB 요약해줘",
                  "other versions of vCenter compatibility", "upgrade to the other release", "esx08 다른 버전은?", ""):
            with self.subTest(q=q):
                self.assertFalse(asks_other_releases(q))

    def test_a_product_license_question_ops_hands_back_reaches_that_product(self):
        """Admin decision 2026-10-22 (#52): ops_query hands "vCenter 라이선스" / "NSX 라이선스" to the product with
        its not_available_yet + redirect shape, built from the real ops code; post_route must take it there."""
        import asyncio
        from brcm_mcp.handover import post_route
        from product_mcp.tools import ToolService
        svc = ToolService.__new__(ToolService)
        for q, tool in (("vCenter 라이선스", "vcenter_query"), ("esx08 라이선스", "vcenter_query"),
                        ("NSX 라이선스", "nsx_query")):
            with self.subTest(q=q):
                payload = asyncio.run(ToolService._license_query(svc, q, None))
                self.assertEqual(post_route(payload, "ops_query", q, self.MOUNTED)[0], tool)

    def test_the_vmkernel_mtu_chip_of_an_operations_alert_answer_reaches_vcenter(self):
        """#384: Operations' ping-test alert answers offer "<cluster> vMotion VMkernel MTU 보여줘". The model tends to
        send a chip back to the tool that offered it; nothing pre-routes this sentence (host_vmk is not an sweep key), so
        it gets to vCenter only through the hand-over Operations returns -- built here from the real ops code, and
        asked of vCenter's own matcher so the chip cannot outlive the route that answers it."""
        from brcm_mcp.handover import post_route, pre_route
        from product_mcp import alert_checks
        from vcenter_mcp.vim_client import match_fleet_query
        small = "Ping test with small packet size between all VMKernel adapters with vMotion traffic enabled has issues."
        for alert in (small, small.replace("vMotion", "vSAN")):
            chip = alert_checks.chip(alert, "vSAN Cluster(ks-mgmt-cl01)")
            with self.subTest(chip=chip):
                self.assertTrue(chip.startswith("ks-mgmt-cl01 "), chip)
                for source in ("ops_query", "ops_top_n", "ops_get_metric"):
                    for args in ({"request": chip}, {"request": chip, "name": "ks-mgmt-cl01"}):
                        self.assertEqual(pre_route(source, chip, args, None, self.MOUNTED), [])
                    self.assertEqual(post_route(alert_checks.handover(chip), source, chip, self.MOUNTED),
                                     ("vcenter_query", "owner"))
                self.assertEqual(pre_route("vcenter_query", chip, {"request": chip}, None, self.MOUNTED), [])
                self.assertEqual(match_fleet_query(chip).key, "host_vmk")


class TestTheVmkernelMtuHandOverBehindTheRealMiddleware(unittest.TestCase):
    """Review of PR #621 (621-1, 621-2): the hand-over was tested as a function, never through the middleware with both
    products' real code. There it took sentences from other routes: "esx08 어제 15시부터 느려졌어 VMkernel MTU 문제인 것
    같아" asked of vcenter_query is moved to Operations (the slowdown analysis), Operations handed it back to vCenter,
    and post_route does not move an answer to the tool the call came from -- the user got "This is NOT the answer …
    call vcenter_query". Here: the real Operations tools (server.build_server on the 159-shaped alert lab and on the
    host lab) and vCenter's real service (demo SDK shapes) behind make_middleware."""

    CHIP = "ks-mgmt-cl01 vMotion VMkernel MTU 보여줘"
    SLOW = "esx08 어제 15시부터 느려졌어 VMkernel MTU 문제인 것 같아"

    @classmethod
    def setUpClass(cls):
        import importlib
        import test_incident as TI                       # vCenter's demo_dryrun, loaded the way the incident lab does
        ops_tests = os.path.join(SERVERS, "vcf-ops-mcp", "tests")
        saved, before = list(sys.path), set(sys.modules)
        sys.path[:0] = [ops_tests, os.path.join(SERVERS, "vcf-ops-mcp", "src")]
        try:
            cls.C = importlib.import_module("test_alert_chips_413")
            cls.H = importlib.import_module("test_health_chips_1111")
            cls.S = importlib.import_module("test_alert_scope_447")
        except Exception as exc:  # noqa: BLE001
            raise unittest.SkipTest(f"ops tests not importable: {exc}")
        finally:
            sys.path[:] = saved
            # The ops test modules must not answer for a gateway (or another product's) test module of the same name.
            for name in set(sys.modules) - before:
                if name.startswith("test_"):
                    del sys.modules[name]
        cls.VC_DEMO = TI.VC_DEMO

    def gateway(self, hosts=False):
        """hosts: the Operations lab that knows esx08 (the slowdown sentences need the host)."""
        from typing import Any, Dict
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        from product_mcp import paging, server as ops_server
        from product_mcp.config import Config
        from vcenter_mcp.tools import slim_result
        calls = self.calls = []
        vc_svc = self.VC_DEMO.build(2800)
        vc = FastMCP("vc")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = "") -> Dict[str, Any]:
            calls.append(("vcenter_query", request, name))
            return slim_result(await vc_svc.query(request=request, limit=20, **({"name": name} if name else {})))

        base = self.S.LabClient if hosts else self.H.LabClient

        class Counting(base):
            async def send(self, prepared):
                calls.append(("ops-http", ""))
                return await super().send(prepared)
        cfg = Config(api_host="product", api_user="u", api_password="p", max_response_chars=2800, lean_tools=True)
        ops = ops_server.build_server(cfg, self.C.lab().index, Counting())
        parent = FastMCP("brcm")
        parent.mount(ops)
        parent.mount(vc)
        parent.add_middleware(make_middleware({"ops_query", "ops_top_n", "ops_get_metric", "vcenter_query"}))
        paging.clear()
        return parent

    def ask(self, tool, args, hosts=False):
        text = call_tool(self.gateway(hosts), tool, args)
        try:
            return json.loads(text)
        except ValueError:
            return {"raw": text}

    def vcenter_calls(self):
        return [c for c in self.calls if c[0] == "vcenter_query"]

    def test_the_chip_reaches_the_vmkernel_table_from_every_tool(self):
        for tool, args in (("ops_query", {}), ("ops_query", {"name": "ks-mgmt-cl01"}), ("ops_top_n", {}),
                           ("ops_get_metric", {}),                    # 621-2: no name -> " 지난 24시간 추이" was appended
                           ("ops_get_metric", {"name": "ks-mgmt-cl01"}), ("vcenter_query", {})):
            with self.subTest(tool=tool, **args):
                out = self.ask(tool, dict(args, request=self.CHIP))
                self.assertTrue(out.get("ok"), out)
                self.assertIn("VMkernel 어댑터", out["headline"])
                self.assertIn("1500", out["headline"])                 # the odd one out is in the first line
                self.assertEqual(len(self.vcenter_calls()), 1)
                self.assertEqual(self.vcenter_calls()[0][1], self.CHIP)     # the sentence unchanged

    def test_an_operations_label_in_name_is_handed_over_as_the_bare_name(self):
        """#768 G-59 (#624 621-9): the model lifts the object as Operations shows it, "vSAN Cluster(ks-mgmt-cl01)", into
        `name` with the chip. Handed over as it was, vCenter read the kind's "vSAN" as a second VMkernel service: 8 adapters
        (vMotion and vSAN) for a vMotion chip whose answer is 4."""
        for tool in ("ops_query", "ops_get_metric"):
            for label in ("vSAN Cluster(ks-mgmt-cl01)", " vsan cluster(ks-mgmt-cl01) "):
                with self.subTest(tool=tool, label=label):
                    out = self.ask(tool, {"request": self.CHIP, "name": label})
                    self.assertTrue(out.get("ok"), out)
                    self.assertIn("VMkernel 어댑터 4개", out["headline"])
                    self.assertEqual(self.vcenter_calls(), [("vcenter_query", self.CHIP, "ks-mgmt-cl01")])

    def test_only_the_vmkernel_hand_over_takes_the_label_apart(self):
        from brcm_mcp.handover import vmk_mtu_args
        hand = {"error": "not_available_yet", "topic": "vmkernel_mtu", "redirect": "other_tool"}
        args = {"request": self.CHIP, "name": "vSAN Cluster(ks-mgmt-cl01)"}
        self.assertEqual(vmk_mtu_args(hand, args)["name"], "ks-mgmt-cl01")
        self.assertEqual(vmk_mtu_args(hand, {"request": "x", "object_name": "vSAN Cluster(ks-wld-cl01)"})["object_name"],
                         "ks-wld-cl01")
        self.assertEqual(args["name"], "vSAN Cluster(ks-mgmt-cl01)")            # the caller's arguments are not changed
        # Another hand-over, a plain name, and every other bracketed name are passed on as they came: vSphere allows
        # brackets in a name, and "Prod(old)" became "old", "DR(esx08)" host esx08's adapters (review R770-1).
        for payload, name in (({"error": "not_available_yet", "topic": "license"}, "vSAN Cluster(ks-mgmt-cl01)"),
                              (hand, "ks-mgmt-cl01"), (hand, "esx08"), (hand, "web-01(old)"), (hand, "vSAN Cluster()"),
                              (hand, "vSAN Cluster(a b)"), (None, "vSAN Cluster(ks-mgmt-cl01)"), (hand, "Prod(old)"),
                              (hand, "DR(esx08)"), (hand, "kr(mgmt)"), (hand, "Cluster(DR)"), (hand, "Host System(esx08)"),
                              (hand, "vSAN Cluster(Prod(old))"), (hand, "ks-mgmt-cl01(vSAN Cluster)")):
            with self.subTest(payload=payload, name=name):
                self.assertEqual(vmk_mtu_args(payload, {"request": "x", "name": name})["name"], name)

    def test_the_vsan_cluster_shape_is_the_products(self):
        # The gateway's copy reads the object Operations' chip reads (alert_checks._VSAN_OBJECT): the same names, the same way.
        from brcm_mcp.handover import VSAN_OBJECT
        from product_mcp import alert_checks
        for name in ("vSAN Cluster(ks-mgmt-cl01)", "vsan cluster(ks-mgmt-cl01)", " vSAN Cluster(a.b-c_1) ", "vSAN Cluster()",
                     "vSAN Cluster(a b)", "vSAN  Cluster(x)", "vSAN Cluster (x)", "Prod(old)", "DR(esx08)", "Host System(esx08)",
                     "vSAN Cluster(Prod(old))", "ks-mgmt-cl01", "vSAN 클러스터(ks-mgmt-cl01)", "vSAN Cluster(-x)"):
            with self.subTest(name=name):
                ours, theirs = VSAN_OBJECT.match(name), alert_checks._VSAN_OBJECT.match(name)
                self.assertEqual(ours and ours.group(1), theirs and theirs.group(1))

    def test_a_slowdown_sentence_asked_of_vcenter_is_not_a_dead_end(self):
        for q in (self.SLOW, "esx08 VMkernel MTU 문제로 어제 15시부터 느려졌어",
                  "esx08 네트워크 문제로 느려진 것 같아 vmk1 MTU 가 1500 이던데",
                  "esx08 vmk MTU 가 1500 이라서 느린 것 같아", "esx08 vmk1 MTU 문제로 느려"):
            for tool in ("vcenter_query", "ops_query"):
                with self.subTest(q=q, tool=tool):
                    out = self.ask(tool, {"request": q}, hosts=True)
                    text = json.dumps(out, ensure_ascii=False)
                    self.assertNotIn("NOT the answer", text)
                    self.assertNotIn("읽지 않는 값", text)
                    self.assertNotEqual(out.get("topic"), "vmkernel_mtu", out)
                    self.assertEqual(self.vcenter_calls(), [])         # Operations answered: the slowdown path
                    self.assertTrue(out.get("ok"), out)
        out = self.ask("vcenter_query", {"request": self.SLOW}, hosts=True)
        self.assertIn("전후 비교", out["reply"])

    def test_a_relations_sentence_is_still_the_relations_drawing(self):
        for tool in ("vcenter_query", "ops_query"):
            with self.subTest(tool=tool):
                out = self.ask(tool, {"request": "esx08 VMkernel MTU 관계 보여줘"}, hosts=True)
                self.assertIn("의 관계입니다", out.get("reply", ""), out)
                # vcenter_query is probed for a VM drawing first (the gateway's own rung); what must not come back is
                # the VMkernel table.
                self.assertNotIn("VMkernel 어댑터", json.dumps(out, ensure_ascii=False))

    def test_no_answer_of_this_lab_tells_the_model_to_call_the_tool_it_called(self):
        # The dead end's signature, whatever the sentence: a hand-over to vcenter_query left standing in the answer.
        for q in (self.CHIP, self.SLOW, "VMkernel MTU 이슈 정리해줘", "VMkernel MTU 어떻게 확인해?",
                  "esx08 vmk1 MTU 를 9000 으로 올려줘", "vmk-test-01 VM MTU 보여줘", "esx08 VMkernel MTU 가 어제 15시부터 이상해"):
            for tool in ("vcenter_query", "ops_query", "ops_top_n", "ops_get_metric"):
                for hosts in (False, True):
                    with self.subTest(q=q, tool=tool, hosts=hosts):
                        out = self.ask(tool, {"request": q}, hosts=hosts)
                        self.assertNotEqual(out.get("topic"), "vmkernel_mtu", out)


class TestEnvFileMatchesSystemd(unittest.TestCase):
    """A check run by hand must log in with the password the service uses."""

    def test_values_written_by_quote_env_read_back_unchanged(self):
        # quote_env is what first boot uses for vApp passwords; bash reads
        # quoted values with the same rules as systemd's EnvironmentFile.
        from brcm_mcp.server import parse_env_value
        lib = os.path.join(ROOT, "deploy", "photon", "lib.sh")
        for password in ["plain", "a b#c\\d$HOME`x`&<", "it's \\\\ $x", 'say "hi"', "trail\\"]:
            with self.subTest(password=password):
                written = subprocess.run(
                    ["bash", "-c", f'source "{lib}"; quote_env "$1"', "_", password],
                    capture_output=True, text=True, check=True).stdout
                self.assertEqual(parse_env_value(written), password)


def _plain_reply_on():
    from brcm_mcp.server import compose
    return any(type(m).__module__ == "brcm_mcp.plain" for m in compose([]).middleware)


class TestTheFeatureSwitches(EnvCase):
    """Every switch read through envswitch.on reads its value the same way, whatever an operator typed in the env file.

    Not every on-by-default switch is in the table: seven still read the environment with a line of their own
    (BRCM_ISSUES, BRCM_ISSUES_PASSWORD, BRCM_ISSUES_ASK, BRCM_ISSUES_FIRST, BRCM_FUTURE_ASK, BRCM_ROW_PICK,
    BRCM_NIC_DROP_WINDOW -- their files were under open PRs on 2026-12-26). Add each here when it moves.

    The odd ones are fixed as they are, not as they might be wished: "none" and "disabled" leave a feature on, and so
    does a line left empty (`BRCM_CHARTS=`).
    """

    OFF = ("off", "0", "false", "no", "OFF", "False", " off ", "no\n")
    ON = (None, "", " ", "on", "1", "true", "yes", "none", "auto", "disabled", "n", "off #")    # None: not set

    @staticmethod
    def switches():
        from brcm_mcp import (avisehost, charts, colourkind, halfanswer, helpask, infra, infrafleet, infraline, infratopo, infratypo,
                              logdiskother, logsdocs, notgreen, readonlyask, starter, statefine, targets, vccolour, vkspresence, vmlb,
                              vmotionsum)
        return {
            "BRCM_AVI_SE_HOST": avisehost.enabled,
            "BRCM_CHARTS": charts.enabled,
            "BRCM_COLOUR_KIND": colourkind.enabled,
            "BRCM_HALF_ANSWER": halfanswer.enabled,
            "BRCM_HELP": helpask.enabled,
            "BRCM_INFRA": infra.enabled,
            "BRCM_INFRA_FLEET": infrafleet.enabled,
            "BRCM_INFRA_LINE": infraline.enabled,
            "BRCM_INFRA_TOPOLOGY": infratopo.switched_on,
            "BRCM_INFRA_TYPO": infratypo.enabled,
            "BRCM_INFRA_VERSIONS": infra.versions_on,
            "BRCM_ISSUES_FINE": statefine.fine_enabled,
            "BRCM_LEGACY_UPGRADE": targets.upgrade_enabled,
            "BRCM_LOGS_DOCS": logsdocs.enabled,
            "BRCM_LOG_DISK_OTHER": logdiskother.enabled,
            "BRCM_NOT_GREEN": notgreen.enabled,
            "BRCM_PLAIN_REPLY": _plain_reply_on,
            "BRCM_READ_ONLY_LINE": readonlyask.enabled,
            "BRCM_STARTER_CHIPS": starter.enabled,
            "BRCM_STATE_ASK": statefine.ask_enabled,
            "BRCM_TARGETS": targets.enabled,
            "BRCM_VC_COLOUR": vccolour.enabled,
            "BRCM_VKS_PRESENCE": vkspresence.enabled,
            "BRCM_VMOTION_SUMMARY": vmotionsum.enabled,
            "BRCM_VM_LB": vmlb.enabled,
            "BRCM_VM_LB_MEMBERS": vmlb.members_enabled,
        }

    def read(self, switch, **env):
        from unittest import mock
        # Only the switches under test are set: BRCM_VM_LB decides BRCM_VM_LB_MEMBERS too, and a developer's shell may
        # hold either.
        with mock.patch.dict(os.environ):
            for name in self.switches():
                os.environ.pop(name, None)
            os.environ.update(env)
            return switch()

    def test_each_switch_reads_the_same_words_as_off(self):
        for name, switch in self.switches().items():
            for expected, values in ((False, self.OFF), (True, self.ON)):
                for value in values:
                    with self.subTest(env=name, value=value):
                        env = {} if value is None else {name: value}
                        self.assertIs(self.read(switch, **env), expected)

    def test_the_load_balancer_switch_turns_its_members_column_off_too(self):
        members = self.switches()["BRCM_VM_LB_MEMBERS"]
        self.assertIs(self.read(members, BRCM_VM_LB="off", BRCM_VM_LB_MEMBERS="on"), False)

    def test_the_table_holds_every_switch_the_sources_read_through_envswitch(self):
        # The table is written by hand, so it falls behind: a switch moved to envswitch.on later, or a new one, would
        # be read by nothing here and the test would stay green (#1232 QA). A name that is not a literal fails too --
        # it could not be listed.
        import brcm_mcp
        calls, named = 0, set()
        for path in sorted(pathlib.Path(brcm_mcp.__file__).parent.glob("*.py")):
            text = path.read_text(encoding="utf-8")
            calls += len(re.findall(r"\benvswitch\.on\(", text))
            named.update(re.findall(r"\benvswitch\.on\(\s*\"([A-Z0-9_]+)\"\s*\)", text))
        self.assertEqual(sorted(named), sorted(self.switches()))
        self.assertEqual(calls, len(named), "an envswitch.on call whose name is not a literal, or one name read twice")


class TestProductCheck(EnvCase):
    """python -m brcm_mcp.check reports, per product, whether login worked."""

    def test_an_unreachable_product_is_reported_and_fails_the_check(self):
        # Port 9 on localhost refuses at once: no DNS, no timeout.
        os.environ["BRCM_BACKENDS"] = "ops"
        os.environ["OPS_HOST"] = "127.0.0.1:9"
        os.environ["API_HOST"] = "127.0.0.1:9"
        result = subprocess.run(
            [sys.executable, "-m", "brcm_mcp.check", "--env-file", ""],
            capture_output=True, text=True, timeout=120, env=child_env(os.environ))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("LOGIN FAILED", result.stdout)
        self.assertIn("VCF Operations", result.stdout)

    def test_no_product_configured_is_its_own_exit_code(self):
        for key in ("VC_HOST", "NSX_HOST", "OPS_HOST", "API_HOST"):
            os.environ.pop(key, None)
        result = subprocess.run(
            [sys.executable, "-m", "brcm_mcp.check", "--env-file", ""],
            capture_output=True, text=True, timeout=120, env=child_env(os.environ))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)


    @unittest.skipUnless(_ni_installed(), "ni_mcp not installed")
    def test_avi_and_ni_are_signed_in_not_asked_for_a_health_they_do_not_have(self):
        # 159 (admin, 12-21): "LOGIN FAILED -- AttributeError: 'AviClient' object has no attribute 'health'" with "?"
        # for the host, and the same for NiClient. Port 9 refuses at once, so this is the refused-sign-in line.
        env = child_env(dict(os.environ, BRCM_BACKENDS="avi,ni", AVI_HOST="127.0.0.1:9", AVI_USER="u", AVI_PASSWORD="p",
                             NI_HOST="127.0.0.1:9", NI_USER="u", NI_PASSWORD="p"))
        result = subprocess.run([sys.executable, "-m", "brcm_mcp.check", "--env-file", ""],
                                capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("AttributeError", result.stdout)
        lines = [l for l in result.stdout.splitlines() if "LOGIN FAILED" in l]
        self.assertEqual(len(lines), 2, result.stdout)
        self.assertIn("Avi Load Balancer", lines[0])
        self.assertIn("LOGIN FAILED -- AviError: login: ConnectError", lines[0])
        self.assertIn("LOGIN FAILED -- NiError: login: ConnectError", lines[1])
        for line in lines:
            self.assertIn("127.0.0.1:9", line)


    def test_a_cap_too_small_for_a_table_is_said_and_fails_nothing(self):
        # #953 C-17: vCenter's cap under 1000 works, with some answers over it: a line under vCenter's, and the check still passes.
        from types import SimpleNamespace
        from vcenter_mcp.config import Config

        def client(cap):
            async def health():
                return {"authenticated": True, "host": "vc.lab.test", "verify_ssl": True}
            return SimpleNamespace(config=Config(vc_host="vc.lab.test", max_response_chars=cap), health=health)
        results, out = _check_run([_check_backend("vcenter", "vCenter", client(700)), _check_backend("ops", "VCF Operations", client(2000))])
        self.assertEqual(results, [True, True])
        lines = out.splitlines()
        self.assertEqual(len(lines), 3, out)
        self.assertIn("ok, logged in", lines[0])
        self.assertTrue(lines[1].startswith("      WARNING: VC_MAX_RESPONSE_CHARS is 700, under 1000: "), out)
        self.assertNotIn("WARNING", lines[2])


def _check_backend(name, title, client):
    from types import SimpleNamespace
    return SimpleNamespace(spec=SimpleNamespace(name=name, title=title), client=client)


def _check_run(backends):
    import contextlib
    import io
    from brcm_mcp import check
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        results = asyncio.run(check._probe(backends))
    return results, out.getvalue()


def _avi_client(login_status=200, read_status=200, seen=None):
    import httpx
    from avi_mcp.api_client import AviClient
    from avi_mcp.config import Config

    def handler(request):
        if seen is not None:
            seen.append((request.method, request.url.path, dict(request.url.params)))
        if request.url.path == "/login":
            return httpx.Response(login_status, json={"version": {"Version": "31.1.1"}})
        return httpx.Response(read_status, json={"count": 1, "results": []})
    return AviClient(Config(host="avi.lab.test", user="u", password="p", verify_ssl=False),
                     transport=httpx.MockTransport(handler))


def _ni_client(login_status=200, seen=None):
    import httpx
    from ni_mcp.api_client import NiClient
    from ni_mcp.config import Config

    def handler(request):
        if seen is not None:
            seen.append((request.method, request.url.path))
        if request.url.path == "/api/ni/auth/token":
            return httpx.Response(login_status, json={"token": "t", "expiry": 0})
        return httpx.Response(200, json={"total_count": 3, "results": []})
    return NiClient(Config(host="ni.lab.test", user="u", password="p", verify_ssl=True),
                    transport=httpx.MockTransport(handler))


class TestProductCheckWithoutHealth(unittest.TestCase):
    """The check for a client that has login() and no health() (Avi, NI): sign in, then one read the server makes.

    The real clients run against an httpx.MockTransport, so a client that grows (or loses) a method shows up here."""

    @unittest.skipUnless(_ni_installed(), "ni_mcp not installed")
    def test_the_clients_still_have_no_health_so_the_fallback_is_what_runs(self):
        from avi_mcp.api_client import AviClient
        from ni_mcp.api_client import NiClient
        self.assertFalse(hasattr(AviClient, "health"))
        self.assertFalse(hasattr(NiClient, "health"))

    def test_avi_signs_in_reads_one_row_and_names_its_host(self):
        seen = []
        results, out = _check_run([_check_backend("avi", "Avi Load Balancer", _avi_client(seen=seen))])
        self.assertEqual(results, [True])
        self.assertNotIn("LOGIN FAILED", out)
        self.assertIn("avi.lab.test", out)
        self.assertIn("ok, logged in", out)
        self.assertIn("API read /api/serviceengine-inventory HTTP 200", out)
        self.assertIn("version 31.1.1", out)
        self.assertIn("TLS NOT verified", out)
        self.assertEqual([p for _, p, _ in seen], ["/login", "/api/serviceengine-inventory"])
        self.assertEqual(seen[1][2].get("page_size"), "1")

    @unittest.skipUnless(_ni_installed(), "ni_mcp not installed")
    def test_ni_signs_in_and_runs_the_count_search(self):
        seen = []
        results, out = _check_run([_check_backend("ni", "VCF Operations for Networks", _ni_client(seen=seen))])
        self.assertEqual(results, [True])
        self.assertIn("ni.lab.test", out)
        self.assertIn("API read /api/ni/search HTTP 200", out)
        self.assertIn("TLS verified", out)
        self.assertEqual(seen, [("POST", "/api/ni/auth/token"), ("POST", "/api/ni/search")])

    @unittest.skipUnless(_ni_installed(), "ni_mcp not installed")
    def test_a_refused_sign_in_is_a_login_failure_with_the_products_own_reason(self):
        results, out = _check_run([_check_backend("avi", "Avi Load Balancer", _avi_client(login_status=401)),
                                   _check_backend("ni", "VCF Operations for Networks", _ni_client(login_status=403))])
        self.assertEqual(results, [False, False])
        self.assertIn("LOGIN FAILED -- AviError: login: HTTP 401", out)
        self.assertIn("LOGIN FAILED -- NiError: login: HTTP 403", out)
        self.assertNotIn("AttributeError", out)
        self.assertNotIn(" ? ", out)           # the host is the config's even when sign-in fails
        self.assertIn("avi.lab.test", out)
        self.assertIn("ni.lab.test", out)

    def test_signed_in_but_the_read_refused_is_still_a_login_and_says_the_read_failed(self):
        results, out = _check_run([_check_backend("avi", "Avi Load Balancer", _avi_client(read_status=403))])
        self.assertEqual(results, [True])
        self.assertIn("API read /api/serviceengine-inventory HTTP 403", out)
        self.assertIn("API read error: AviError: get: /api/serviceengine-inventory: HTTP 403", out)

    def test_a_client_with_health_is_asked_through_it_not_login(self):
        from types import SimpleNamespace

        class WithHealth:
            config = SimpleNamespace(host="cfg.lab.test")
            logged_in = False

            async def health(self):
                return {"authenticated": True, "host": "nsx.lab.test", "verify_ssl": True}

            async def login(self):
                WithHealth.logged_in = True

        results, out = _check_run([_check_backend("nsx", "NSX", WithHealth())])
        self.assertEqual(results, [True])
        self.assertIn("nsx.lab.test", out)
        self.assertFalse(WithHealth.logged_in)

    def test_a_health_that_raises_still_names_the_configured_host(self):
        from types import SimpleNamespace

        class Raises:
            config = SimpleNamespace(host="ops.lab.test")

            async def health(self):
                raise RuntimeError("boom")

        results, out = _check_run([_check_backend("ops", "VCF Operations", Raises())])
        self.assertEqual(results, [False])
        self.assertIn("ops.lab.test", out)
        self.assertIn("LOGIN FAILED -- RuntimeError: boom", out)

    def test_an_empty_timeout_says_what_timed_out(self):
        # QA #1132: httpx raises ConnectTimeout("") and the line ended "AviError: login: ConnectTimeout: ".
        import httpx

        def timeout(request):
            raise httpx.ConnectTimeout("")
        from avi_mcp.api_client import AviClient
        from avi_mcp.config import Config
        client = AviClient(Config(host="avi.lab.test", user="u", password="p", verify_ssl=False),
                           transport=httpx.MockTransport(timeout))
        results, out = _check_run([_check_backend("avi", "Avi Load Balancer", client)])
        self.assertEqual(results, [False])
        self.assertIn("LOGIN FAILED -- AviError: login: ConnectTimeout (connect timed out)", out)
        self.assertNotIn("ConnectTimeout: ", out)


def _vdefend_client(status=200, seen=None, raise_exc=None):
    import httpx
    from vdefend_mcp.api_client import VdefendClient
    from vdefend_mcp.config import Config

    def handler(request):
        if seen is not None:
            seen.append((request.method, request.url.path, request.headers.get("authorization", "")[:6]))
        if raise_exc is not None:
            raise raise_exc
        return httpx.Response(status, json={"resource_type": "IdsSettings"})
    return VdefendClient(Config(host="vdefend.lab.test", user="u", password="p", verify_ssl=True),
                         transport=httpx.MockTransport(handler))


@unittest.skipUnless(_vdefend_installed(), "vdefend_mcp not installed")
class TestProductCheckVdefend(unittest.TestCase):
    """vDefend's client has neither health() nor login(): basic auth on every call, so one GET is the sign-in.

    QA #1132 F-4: the check still printed "LOGIN FAILED -- AttributeError: 'VdefendClient' object has no attribute
    'health'"."""

    def test_the_client_still_has_neither_so_the_read_is_what_runs(self):
        from vdefend_mcp.api_client import IDS, VdefendClient
        from brcm_mcp import check
        self.assertFalse(hasattr(VdefendClient, "health"))
        self.assertFalse(hasattr(VdefendClient, "login"))
        self.assertEqual(check._READS["vdefend"][0], IDS)      # the GET the server itself makes first

    def test_a_good_account_reads_the_ids_settings_once(self):
        seen = []
        results, out = _check_run([_check_backend("vdefend", "vDefend", _vdefend_client(seen=seen))])
        self.assertEqual(results, [True])
        self.assertNotIn("AttributeError", out)
        self.assertIn("vdefend.lab.test", out)
        self.assertIn("ok, logged in (API read /policy/api/v1/infra/settings/firewall/security/intrusion-services "
                      "HTTP 200), TLS verified", out)
        self.assertEqual(seen, [("GET", "/policy/api/v1/infra/settings/firewall/security/intrusion-services", "Basic ")])

    def test_a_refused_account_is_a_login_failure(self):
        results, out = _check_run([_check_backend("vdefend", "vDefend", _vdefend_client(status=401))])
        self.assertEqual(results, [False])
        self.assertIn("LOGIN FAILED -- VdefendError: get: /policy/api/v1/infra/settings/firewall/security/"
                      "intrusion-services: HTTP 401 (sign-in or role)", out)
        self.assertIn("vdefend.lab.test", out)
        self.assertNotIn("AttributeError", out)

    def test_a_refused_role_is_a_login_failure_too(self):
        results, out = _check_run([_check_backend("vdefend", "vDefend", _vdefend_client(status=403))])
        self.assertEqual(results, [False])
        self.assertIn("LOGIN FAILED -- VdefendError: get: ", out)
        self.assertIn("HTTP 403 (sign-in or role)", out)

    def test_an_answer_past_the_credentials_is_a_failed_read_not_a_failed_login(self):
        # QA #1132 N-4: 404 (IDS not licensed), 5xx and a body that is not JSON all came back past basic auth --
        # printed the way Avi's and NI's failed read after a good sign-in is.
        path = "/policy/api/v1/infra/settings/firewall/security/intrusion-services"
        for status, shown in ((404, f"API read {path} HTTP 404, API read error: VdefendError: get: {path}: HTTP 404"),
                              (500, f"API read {path} HTTP 500, API read error: VdefendError: get: {path}: HTTP 500"),
                              (503, f"API read {path} HTTP 503, API read error: VdefendError: get: {path}: HTTP 503")):
            with self.subTest(status=status):
                results, out = _check_run([_check_backend("vdefend", "vDefend", _vdefend_client(status=status))])
                self.assertEqual(results, [True])
                self.assertNotIn("LOGIN FAILED", out)
                self.assertIn(f"ok, logged in ({shown}), TLS verified", out)
        import httpx
        from vdefend_mcp.api_client import VdefendClient
        from vdefend_mcp.config import Config
        html = VdefendClient(Config(host="vdefend.lab.test", user="u", password="p", verify_ssl=True),
                             transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>login</html>")))
        results, out = _check_run([_check_backend("vdefend", "vDefend", html)])
        self.assertEqual(results, [True])
        self.assertIn(f"ok, logged in (API read error: VdefendError: get: {path}: not JSON), TLS verified", out)

    def test_an_unreachable_manager_is_a_login_failure_that_says_why(self):
        import httpx
        results, out = _check_run([_check_backend("vdefend", "vDefend",
                                                  _vdefend_client(raise_exc=httpx.ConnectTimeout("")))])
        self.assertEqual(results, [False])
        self.assertIn("ConnectTimeout (connect timed out)", out)

    def test_a_client_with_no_probe_at_all_is_not_checked_not_an_attribute_error(self):
        from types import SimpleNamespace

        class Bare:
            config = SimpleNamespace(host="new.lab.test", verify_ssl=True)

        results, out = _check_run([_check_backend("newprod", "New Product", Bare())])
        self.assertEqual(results, [False])                   # nothing was checked: not "ok"
        self.assertIn("NOT CHECKED -- check does not support Bare yet", out)
        self.assertIn("new.lab.test", out)
        self.assertNotIn("AttributeError", out)


class TestOwnerHandover(EnvCase):
    """A question one product refuses as another's is answered by that product."""

    def build(self):
        from brcm_mcp.server import build_all, compose
        return compose(build_all())

    def test_an_alarm_question_sent_to_vcenter_is_answered_by_operations(self):
        # Alone, vcenter-mcp answers "Operations support comes in the next
        # version" and tells the model not to call another tool -- false
        # when Operations is on the same endpoint.
        text = call_tool(self.build(), "vcenter_query", {"request": "활성 알람 보여줘"})
        self.assertNotIn("not_available_yet", text)
        self.assertNotIn("다음 버전", text)

    def test_a_vm_inventory_question_sent_to_nsx_is_answered_by_vcenter(self):
        text = call_tool(self.build(), "nsx_query", {"request": "가상머신 목록 보여줘"})
        self.assertNotIn("not_available_yet", text)
        self.assertIn("/api/vcenter/vm", text)

    def test_a_product_that_is_not_mounted_keeps_the_refusal(self):
        # Logs is not part of this gateway yet: "not available" is the truth.
        text = call_tool(self.build(), "vcenter_query", {"request": "로그 보여줘"})
        self.assertIn("VCF Operations for Logs", text)

    def test_without_operations_the_refusal_stands(self):
        os.environ["BRCM_BACKENDS"] = "vcenter,nsx"
        text = call_tool(self.build(), "vcenter_query", {"request": "활성 알람 보여줘"})
        self.assertIn("not_available_yet", text)

    def test_owner_names_map_only_to_mounted_product_tools(self):
        from brcm_mcp.handover import owner_tool
        self.assertEqual(owner_tool("VCF Operations"), "ops_query")
        self.assertEqual(owner_tool("vCenter (vcenter-mcp)"), "vcenter_query")
        self.assertEqual(owner_tool("NSX"), "nsx_query")
        # "VCF Operations for Logs" maps to logs_query; the middleware only
        # forwards when logs_* is mounted (see TestLogsBackend).
        for other in ("VCF Operations for Networks", "Avi (NSX Advanced Load Balancer)", ""):
            self.assertIsNone(owner_tool(other), other)
        # VKS metrics are in Operations (2026-10-16), and ops_query reads VKS documents from the same KB.
        self.assertEqual(owner_tool("VKS", "VKS 클러스터 상태 알려줘"), "ops_query")
        self.assertEqual(owner_tool("VKS", "Troubleshooting vSphere Supervisor 문서 보여줘"), "ops_query")
        # vCenter's VKS triggers are wider than Kubernetes (QA 2026-10-16).
        self.assertIsNone(owner_tool("VKS", "컨테이너 이미지 목록"))
        # A change request goes to ops_query too, which says it is read-only (not "다음 버전").
        for q in ("네임스페이스 생성해줘", "vSphere 네임스페이스 만들기"):
            self.assertEqual(owner_tool("VKS", q), "ops_query", q)
        # The 워크로드 trigger also refused VCF domains (lab 2026-10-16); Operations has them.
        for q in ("워크로드 도메인 목록 보여줘", "VI 워크로드 도메인 호스트 수"):
            self.assertEqual(owner_tool("VKS", q), "ops_query", q)
        self.assertIsNone(owner_tool("VKS", "워크로드 도메인 생성해줘"))
        self.assertEqual(owner_tool("VKS", "Supervisor 파드 상태"), "ops_query")

    def test_a_redirect_with_other_tool_and_fallback_reply_goes_to_ops(self):
        # A's snapshot 3 (2026-10-19): Operations topics are a redirect with other_tool and
        # fallback_reply, no suggested_reply.
        from brcm_mcp.handover import post_route
        from brcm_mcp.plain import plain_text
        tools = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"}
        payload = {"error": "not_available_yet", "topic": "kubernetes", "owned_by": "VCF Operations (VKS)",
                   "redirect": "other_tool", "other_tool": "ops_query",
                   "fallback_reply": "이 정보는 VCF Operations 가 가지고 있습니다.",
                   "note": "This is NOT the answer. call it with the user's sentence unchanged."}
        self.assertEqual(post_route(payload, "vcenter_query", "VKS 네임스페이스 목록", tools)[0], "ops_query")
        self.assertIsNone(plain_text(payload))
        self.assertEqual(plain_text({"error": "x", "fallback_reply": "답할 수 없습니다."}), "답할 수 없습니다.")

    def test_a_kubernetes_cause_goes_to_the_supervisor_logs(self):
        # QA M13: "파드가 계속 재시작되는 원인" on ops_query ended in "not supported here".
        from brcm_mcp.handover import pre_route
        tools = {"vcenter_query", "ops_query", "logs_query", "logs_incident"}
        self.assertEqual(pre_route("ops_query", "파드가 계속 재시작되는 원인", {}, None, tools),
                         [("logs_query", "kubernetes cause")])
        # An alert cause is not the logs alone: since #495 logs_incident reads the Supervisor's alerts and then its nodes'
        # logs, so it goes there (#657 L-04) -- before, it stayed with ops_query, which pointed at logs_incident.
        self.assertEqual(pre_route("ops_query", "VKS 알림 원인", {}, None, tools),
                         [("logs_incident", "kubernetes alert cause")])
        self.assertEqual(pre_route("ops_query", "VKS 클러스터 업그레이드 방법", {}, None, tools), [])
        # QA H3: documents, metrics, capacity, certificates and states stay where they were.
        for q in ("VKS 클러스터 업그레이드 실패 원인 KB", "Supervisor CPU 사용률 높은 이유", "PVC 용량 부족 원인",
                  "VKS 클러스터 노드 수가 0 으로 나오는 이유", "Supervisor 인증서 만료 원인", "Supervisor 상태가 노란색인 이유",
                  "파드 재시작 원인과 해결"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ops_query", q, {}, None, tools), [])
        self.assertEqual(pre_route("vcenter_query", "vSphere Pod 이미지 풀 실패 원인 문서", {}, None,
                                   tools | {"ops_query"}), [("ops_query", "vks docs")])

    def test_a_vks_document_question_asked_of_vcenter_goes_to_ops(self):
        from brcm_mcp.handover import pre_route
        tools = {"vcenter_query", "ops_query", "logs_query", "logs_incident"}
        self.assertEqual(pre_route("vcenter_query", "VKS 클러스터 업그레이드 방법", {}, None, tools),
                         [("ops_query", "vks docs")])
        self.assertEqual(pre_route("vcenter_query", "Troubleshooting vSphere Supervisor 문서 보여줘", {}, None, tools),
                         [("ops_query", "vks docs")])
        self.assertEqual(pre_route("vcenter_query", "스냅샷 정리 방법", {}, None, tools), [])
        self.assertEqual(pre_route("vcenter_query", "Supervisor 상태", {}, None, tools), [])

    def test_where_a_log_file_is_stays_a_document_question(self):
        from brcm_mcp.handover import asks_for_log_search, is_how_to
        # BACKLOG #70: the 경로 of a log file is not a path that failed.
        self.assertTrue(is_how_to("vMotion 실패 로그 경로 어디야?"))
        self.assertFalse(asks_for_log_search("vMotion 실패 로그 경로 어디야?"))
        # A path that went down is still a fault.
        self.assertFalse(is_how_to("esx08 경로 다운 로그"))


class TestHandoverWithScriptedProducts(unittest.TestCase):
    """The middleware against three tiny products whose answers are scripted.

    The real products need a live appliance to give an `ok` answer, so the
    cross-product paths (who answered last, Operations' output schema) are
    exercised here with stand-ins that keep the same tool names and shapes.
    """

    def setUp(self):
        from typing import Any, Dict
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        self.calls = []
        calls = self.calls
        vc, nsx, ops = FastMCP("vc"), FastMCP("nsx"), FastMCP("ops")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter", request))
            if "알람" in request:
                return {"error": "not_available_yet", "owned_by": "VCF Operations",
                        "suggested_reply": "다음 버전에서 VCF Operations 연동으로 제공할 예정입니다."}
            if "Logs" in request:
                return {"error": "not_available_yet", "owned_by": "VCF Operations",
                        "suggested_reply": "VCF Operations for Logs 담당"}
            if "나머지" in request:
                return {"ok": True, "headline": "VM 16~30"}
            return {"ok": True, "headline": "VM 188대 중 15대"}

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            calls.append(("nsx", request))
            if "VM" in request:
                return {"error": "not_available_yet", "owner": "vCenter (vcenter-mcp)"}
            return {"ok": True, "headline": "세그먼트 12개"}

        # Dict return type -> FastMCP declares an output schema, as on ops_query.
        @ops.tool(name="ops_query")
        async def ops_query(request: str, name: str = "") -> Dict[str, Any]:
            calls.append(("ops", request))
            if "세그먼트" in request:
                return {"error": "not_available_yet", "owner": "NSX / VCF Automation"}
            if "절차" in request:
                return {"error": "not_available_yet", "owner": "vCenter MCP (문서 검색)"}
            return {"status": "ok", "ok": True, "reply": "알림 3건"}

        self.parent = FastMCP("brcm")
        for m in (vc, nsx, ops):
            self.parent.mount(m)
        self.parent.add_middleware(make_middleware({"vcenter_query", "nsx_query", "ops_query"}))

    def ask(self, tool, request):
        return call_tool(self.parent, tool, {"request": request})

    def test_operations_can_pass_a_question_to_nsx_without_an_mcp_error(self):
        text = self.ask("ops_query", "세그먼트 목록 보여줘")
        self.assertIn("세그먼트 12개", text)
        self.assertNotIn("Output validation error", text)

    def test_an_nsx_procedure_operations_passes_on_goes_to_nsx_not_vcenter(self):
        self.ask("ops_query", "NSX edge 업그레이드 절차")
        self.assertEqual(self.calls[-1][0], "nsx")

    def test_continuing_after_an_operations_answer_does_not_page_an_old_vm_list(self):
        self.ask("vcenter_query", "VM 목록 보여줘")
        self.assertIn("알림 3건", self.ask("vcenter_query", "활성 알람 보여줘"))
        text = self.ask("vcenter_query", "나머지 보여줘")
        self.assertNotIn("VM 16~30", text)
        # Operations pages its own lists now: the call goes to ops_query, not to vCenter's old VM list.
        self.assertEqual(self.calls[-1][0], "ops")

    def test_continuing_after_a_forwarded_vcenter_answer_is_one_call_to_vcenter(self):
        self.ask("nsx_query", "VM 목록 보여줘")            # nsx -> vcenter
        del self.calls[:]
        self.assertIn("VM 16~30", self.ask("nsx_query", "나머지 보여줘"))
        self.assertEqual([c[0] for c in self.calls], ["vcenter"])

    def test_a_question_naming_operations_for_logs_keeps_its_refusal(self):
        text = self.ask("vcenter_query", "VCF Operations for Logs 에서 로그 보여줘")
        self.assertIn("for Logs", text)
        self.assertNotIn("ops", [c[0] for c in self.calls])

    def test_a_sentence_that_only_starts_with_a_paging_word_is_a_new_question(self):
        self.ask("ops_query", "활성 알림")
        self.assertIn("알림 3건", self.ask("ops_query", "계속 발생하는 알람 보여줘"))


class TestAWeakDocumentAsksTheOtherDocuments(unittest.TestCase):
    """#659 G-01 (review on #526 P3): nsx_query's ★☆☆ page (or its miss) for a vCenter question was passed on as the
    answer while vCenter held the KB. The other document product is asked once and wins only with a surer page."""

    @staticmethod
    def doc(head, stars=""):
        line = f"**근거 일치도: {stars}**\n\n" if stars else ""
        return {"status": 200, "ok": True, "source": "kb", "headline": head, "data": [{"excerpt": line + "본문"}]}

    MISS = {"status": 200, "ok": True, "source": "kb", "data": [], "headline": "문서에서 해당 내용을 찾지 못했습니다."}

    def setUp(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        self.calls = []
        calls, doc, miss = self.calls, self.doc, self.MISS
        vc, nsx = FastMCP("vc"), FastMCP("nsx")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter", request))
            if request == "해결 방법":
                return doc("KB 376425 · Resolution (해결)")
            if "vCLS" in request:
                return doc("KB 376425 · Resolution")
            if "애매" in request:
                return doc("p.10 · 애매한 쪽", "★☆☆ 낮음")
            if "보통" in request:
                return doc("p.11 · 보통 쪽", "★★☆ 보통")
            if "설명서" in request:
                return doc("p.12 · 같은 설명서의 다른 쪽")
            if "KB 글" in request:
                return doc("KB 500001 · Resolution")
            return miss

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            calls.append(("nsx", request))
            if "없어졌어" in request:
                return doc("p.2057 · Multi-Rack L2", "★☆☆ 낮음")
            if "사라졌는데" in request:
                return miss
            if "애매" in request or "보통" in request:
                return doc("p.20 · NSX 쪽", "★☆☆ 낮음")
            if "설명서" in request or "KB 글" in request:
                return doc("p.21 · NSX 보통 쪽", "★★☆ 보통")
            if "세그먼트" in request:
                return doc("KB 369037 · Resolution")
            return {"ok": True, "headline": "세그먼트 12개"}

        self.parent = FastMCP("brcm")
        for m in (vc, nsx):
            self.parent.mount(m)
        self.parent.add_middleware(make_middleware({"vcenter_query", "nsx_query"}))

    def ask(self, tool, request):
        return call_tool(self.parent, tool, {"request": request})

    def test_a_weak_page_gives_way_to_the_other_products_sure_one(self):
        text = self.ask("nsx_query", "vCLS VM 이 없어졌어 왜 그래?")
        self.assertIn("KB 376425", text)
        self.assertNotIn("Multi-Rack", text)
        self.assertEqual([c[0] for c in self.calls], ["nsx", "vcenter"])

    def test_a_miss_gives_way_too(self):
        self.assertIn("KB 376425", self.ask("nsx_query", "vCLS VM 이 사라졌는데 복구 방법 알려줘"))

    def test_the_other_side_no_surer_keeps_the_chosen_answer(self):
        # vCenter's ★☆☆ is not above NSX's ★☆☆: NSX's page stands.
        self.assertIn("p.20", self.ask("nsx_query", "애매한 문서 질문"))
        # ★★☆ above ★☆☆ is taken.
        self.assertIn("p.11", self.ask("nsx_query", "보통 문서 질문"))

    def test_over_a_middling_page_only_a_kb_article_wins(self):
        # Both bundles carry the same VCF manual: its other page, ranked surer by the other product, is no better.
        self.assertIn("p.21", self.ask("nsx_query", "설명서 질문"))
        self.assertIn("KB 500001", self.ask("nsx_query", "스냅샷 KB 글 질문"))

    def test_a_sure_page_a_table_or_a_named_product_asks_nobody_else(self):
        for q in ("세그먼트 삭제 실패 조치", "세그먼트 목록 보여줘", "NSX 에서 vCLS VM 이 없어졌어 왜 그래?", "나머지 보여줘"):
            with self.subTest(q=q):
                del self.calls[:]
                self.ask("nsx_query", q)
                self.assertEqual([c[0] for c in self.calls], ["nsx"])

    def test_a_solution_follow_up_goes_to_the_product_that_answered(self):
        # The products' hand-off records are off inside the gateway (#669 R669-1): "해결 방법" after a vCenter answer,
        # sent by the model to nsx_query, is the gateway's to route -- to vCenter, as "나머지 보여줘" is.
        self.ask("vcenter_query", "vCLS VM 이 없어졌어")
        del self.calls[:]
        self.assertIn("KB 376425 · Resolution (해결)", self.ask("nsx_query", "해결 방법"))
        self.assertEqual([c[0] for c in self.calls], ["vcenter"])
        # A sentence with a subject of its own is a new question for the tool asked.
        del self.calls[:]
        self.ask("nsx_query", "세그먼트 목록 보여줘")
        self.assertEqual([c[0] for c in self.calls], ["nsx"])

    def test_a_host_question_on_vcenter_is_not_asked_of_nsx(self):
        # #659 G-36: vCenter's ★☆☆ KB 344682 lost to NSX's ★★☆ transport-node article for "호스트가 다운되어 있을 때 방법".
        from brcm_mcp.handover import asks_the_other_documents
        weak = self.doc("x", "★☆☆ 낮음")
        for q in ("호스트가 다운되어 있을 때 방법", "VM 이 안 켜질 때 방법", "데이터스토어 용량 부족 해결"):
            with self.subTest(q):
                self.assertIsNone(asks_the_other_documents("vcenter_query", q, weak))
        for q in ("세그먼트 삭제 실패 조치", "Edge 노드 재배포 방법", "This feature is not supported with the current applied license"):
            with self.subTest(q):
                self.assertEqual(asks_the_other_documents("vcenter_query", q, weak), "nsx_query")
        # #659 G-37 (R680-1): an English product name is not an error text; a pasted message with a failure word is.
        # R686-2: "vSphere Lifecycle Manager image 만드는 법" was None on main too (vSphere names the product); these were not.
        for q in ("vSAN ESA cluster 구성 방법", "ESXi hostd service 재시작 방법", "Distributed Switch port group 만드는 법",
                  "Fault Tolerance failover 테스트 방법", "vSAN cluster failover 동작 방식",
                  "Primary level of failures to tolerate 설정 방법", "Host failures cluster tolerates 값 의미"):  # R687-3
            with self.subTest(q):
                self.assertIsNone(asks_the_other_documents("vcenter_query", q, weak))
        for q in ("OVF validation failed", "Host has lost connectivity 해결", "Unable to connect to the remote server"):
            with self.subTest(q):
                self.assertEqual(asks_the_other_documents("vcenter_query", q, weak), "nsx_query")
        # #659 G-42 (R687r2-3): a short message with a feature name beside its failure word is still a message; and the
        # vSphere Client's setting names that hold "failure" are not (R687r2-4) -- unless a failure word stands beside them.
        for q in ("Failures to tolerate not supported", "Failures to tolerate mismatch",
                  "Cannot satisfy host failures cluster tolerates", "Host failure response failed"):
            with self.subTest(q):
                self.assertEqual(asks_the_other_documents("vcenter_query", q, weak), "nsx_query")
        for q in ("HA admission control host failures 설정 방법", "Host failure response 설정 방법",
                  "Network failure detection beacon probing 의미", "Proactive HA failure conditions 설정",
                  "VM Component Protection failure response 설정", "vSphere HA Failures and responses 설정 방법",
                  # Asked of NSX on main (no product name in front): holds the "failures and responses" name (review R760 gap).
                  "HA Failures and responses 설정 방법", "Cluster Failures and responses 의미"):
            with self.subTest(q):
                self.assertIsNone(asks_the_other_documents("vcenter_query", q, weak))
        # R686-3, a known limit held here: an error text with no failure word is not asked of NSX (measured: no answer changed).
        for q in ("Another task is already in progress", "Task was aborted by the user"):
            with self.subTest(q):
                self.assertIsNone(asks_the_other_documents("vcenter_query", q, weak))
        # The other way is unchanged: vCLS sent to NSX still asks vCenter.
        self.assertEqual(asks_the_other_documents("nsx_query", "vCLS VM 이 없어졌어", weak), "vcenter_query")

    def test_a_follow_up_is_not_asked_of_the_other_documents(self):
        # "해결 방법" is about the answer before it; the other product reads it as its own last question's (review 2, P3-1).
        from brcm_mcp.handover import asks_the_other_documents
        weak = self.doc("x", "★☆☆ 낮음")
        self.assertEqual(asks_the_other_documents("nsx_query", "vCLS VM 이 없어졌어", weak), "vcenter_query")
        for q in ("해결 방법", "조치 방법은?"):
            with self.subTest(q):
                self.assertIsNone(asks_the_other_documents("nsx_query", q, weak))

    def test_the_rank_reads_the_match_line(self):
        from brcm_mcp.handover import document_rank
        self.assertEqual([document_rank(self.doc("x", s)) for s in ("★☆☆ 낮음", "★★☆ 보통", "")], [0, 1, 2])
        # In `summary` too, where kb.py puts it under a summary or a titled first passage (#669 R669-2).
        in_summary = dict(self.doc("x"), summary="**근거 일치도: ★☆☆ 낮음**")
        self.assertEqual(document_rank(in_summary), 0)
        self.assertEqual(document_rank(dict(self.doc("x"), used={"match": {"level": "medium"}})), 1)
        self.assertIsNone(document_rank({"ok": True, "source": "kb", "data": {"rows": 1}}))
        self.assertEqual(document_rank(self.MISS), -1)
        self.assertIsNone(document_rank({"ok": True, "headline": "세그먼트 12개"}))
        self.assertIsNone(document_rank({"error": "no_match"}))


class TestTheProductsHandOffIsOffInsideTheGateway(EnvCase):
    """#669 R669-1: a product call the gateway makes and throws away still wrote "I answered last" in MCP_HANDOFF_DIR,
    and the next "나머지 보여줘" continued a page the user never saw. Inside the gateway the products read their config
    with MCP_HANDOFF_DIR empty; the gateway's own Turn.last_product is the one record. BRCM_PRODUCT_HANDOFF=on keeps
    the products' records (the old behaviour)."""

    def seen(self, extra):
        import tempfile
        from unittest import mock
        import vcenter_mcp.config as vc_config
        from brcm_mcp.server import build_all
        shared = tempfile.mkdtemp()
        saved = {k: os.environ.get(k) for k in ("MCP_HANDOFF_DIR", "BRCM_PRODUCT_HANDOFF")}
        os.environ["MCP_HANDOFF_DIR"] = shared
        os.environ.update(extra)
        read, real = [], vc_config.Config.from_env.__func__

        def spy(cls):
            read.append(os.environ.get("MCP_HANDOFF_DIR"))
            return real(cls)
        try:
            with mock.patch.object(vc_config.Config, "from_env", classmethod(spy)):
                build_all()
            after = os.environ.get("MCP_HANDOFF_DIR")
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        return read, after, shared

    def test_off_while_the_product_reads_its_config_and_restored_after(self):
        read, after, shared = self.seen({})
        self.assertEqual(read, [""])
        self.assertEqual(after, shared)

    def test_on_by_name(self):
        read, _, shared = self.seen({"BRCM_PRODUCT_HANDOFF": "on"})
        self.assertEqual(read, [shared])


class TestShowcaseFixQuestionsReachTheKb(unittest.TestCase):
    """Showcase rehearsal on 159 (2026-10-22, F1): after a host list in which esx11 was NOT_RESPONDING,
    "Q2 ESXi 호스트가 응답 없음(Not Responding) 상태야, 해결 방법 알려줘" came back as esx11's state
    and its log lines, and "ESXi Management Agents 재시작 방법" as a fix the model wrote from memory --
    the model had passed esx11.rainbow.lab as name (vcenter_query then answers the host, its KB path
    runs only without a name) and/or called logs_incident. The same sentences in a new chat opened
    KB 344682 / KB 320280. Whatever tool and name the model picks, a fix question reaches the KB."""

    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query"}
    SHOWCASE = ("ESXi 호스트가 응답 없음(Not Responding) 상태야, 해결 방법 알려줘",           # F1 Q2
                "Q2 ESXi 호스트가 응답 없음(Not Responding) 상태야, 해결 방법 알려줘",        # as pasted on 159
                "ESXi Management Agents 재시작 방법",                                         # F1 Q3
                "There is no more space for virtual disk 오류 해결 방법",                     # F2 Q3
                "vCenter SSO 계정이 잠겼어 해결 방법",                                        # F3 Q2
                "스냅샷 삭제가 The parent virtual disk has been modified since the child was created "
                "오류로 실패해 해결 방법",                                                     # F4 Q2
                "vMotion 이 실패해, Destination host did not receive data from the source host on the "
                "vMotion network 해결 방법")                                                   # F5 Q1
    NAMES = ({}, {"name": "esx11.rainbow.lab"}, {"name": "esx11"})

    def test_every_tool_and_name_the_model_may_pick_goes_to_the_vcenter_documents(self):
        from brcm_mcp.handover import pre_route
        # F3 Q2 names the logs pattern vc.sso_login_failed/vc.sso_locked: its pinned KB 326186 directly,
        # from every tool (TestShowcaseF3KbFollowup); vcenter_query itself opened the same KB.
        # The full-datastore sentence names esxi.datastore_full (asked_as): its pinned KB 318352 the
        # same way (F1 rehearsal 10-23); vcenter_query's own search opened that KB too.
        pinned = {"vCenter SSO 계정이 잠겼어 해결 방법": "326186",
                  "There is no more space for virtual disk 오류 해결 방법": "318352"}
        for q, kb in pinned.items():
            for src in ("logs_incident", "logs_query", "logs_correlate", "ops_query", "vcenter_query"):
                for args in self.NAMES:
                    with self.subTest(q=q, src=src, args=args):
                        self.assertEqual(pre_route(src, q, dict(args), None, self.MOUNTED),
                                         [("vcenter_query", f"kb follow-up:{kb}")])
        for q in (q for q in self.SHOWCASE if q not in pinned):
            for src in ("logs_incident", "logs_query", "logs_correlate", "ops_query"):
                for args in self.NAMES:
                    with self.subTest(q=q, src=src, args=args):
                        self.assertEqual(pre_route(src, q, dict(args), None, self.MOUNTED),
                                         [("vcenter_query", "kb how-to")])
            for args in self.NAMES[1:]:
                with self.subTest(q=q, src="vcenter_query", args=args):
                    self.assertEqual(pre_route("vcenter_query", q, dict(args), None, self.MOUNTED),
                                     [("vcenter_query", "kb how-to")])
            # Without a name vcenter_query answers it itself, as the showcase appendix checked.
            self.assertEqual(pre_route("vcenter_query", q, {}, None, self.MOUNTED), [])

    def test_the_questions_around_it_keep_their_routes(self):
        from brcm_mcp.handover import pre_route
        name = {"name": "esx11.rainbow.lab"}
        # "why did esx11 go Not Responding" is the admin's 10-26 case: the merged analysis (incident.py).
        keep = {"esx11 상태 보여줘": [], "why did esx11 go Not Responding": [("incident", "incident analysis")]}
        for q, want in keep.items():
            for src in ("vcenter_query", "ops_query", "logs_incident", "logs_query"):
                for args in ({}, name):
                    with self.subTest(q=q, src=src, args=args):
                        self.assertEqual(pre_route(src, q, dict(args), None, self.MOUNTED), want)
        for src in ("logs_incident", "logs_query"):
            with self.subTest(src=src):
                self.assertEqual(pre_route(src, "esx11 로그에 오류 있어?", dict(name), None, self.MOUNTED), [])
                self.assertEqual(pre_route(src, "esx11 알림 원인 로그 분석", dict(name), None, self.MOUNTED), [])
        self.assertEqual(pre_route("vcenter_query", "esx11 로그에 오류 있어?", dict(name), None, self.MOUNTED),
                         [("logs_query", "log lines")])
        self.assertEqual(pre_route("ops_query", "esx11 알림 원인 로그 분석", {}, None, self.MOUNTED),
                         [("logs_incident", "alert+logs"), ("logs_query", "log lines")])
        # A bare follow-up belongs to the tool that answered before it (instructions).
        for q in ("조치 방법은?", "구체적인 해결 방법 KB 문서를 확인"):
            for src in ("logs_incident", "ops_query", "vcenter_query"):
                with self.subTest(q=q, src=src):
                    self.assertEqual(pre_route(src, q, dict(name), None, self.MOUNTED), [])
        # Operations' own how-tos: an alert's recommendation, certificates, licences.
        for q in ("NTP Servers are not reachable 의 조치 방법은?", "인증서 교체 방법", "vSAN 알림 해결 방법"):
            for src in ("ops_query", "logs_incident"):
                with self.subTest(q=q, src=src):
                    self.assertEqual(pre_route(src, q, {}, None, self.MOUNTED), [])
        # Not a fix: a disk path or a VM's location with a name stays an inventory question.
        for q in ("bvx-testvm01 디스크 경로", "bvx-testvm01 위치"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("vcenter_query", q, {"name": "bvx-testvm01"}, None, self.MOUNTED), [])
        # An NSX procedure goes to NSX's documents.
        self.assertEqual(pre_route("logs_query", "NSX Edge 노드 교체 방법", {}, None, self.MOUNTED),
                         [("nsx_query", "kb how-to")])

    def test_a_named_continuation_pages_the_last_answer_without_the_name(self):
        from brcm_mcp.handover import pre_route
        for src in ("vcenter_query", "logs_incident", "ops_query"):
            with self.subTest(src=src):
                self.assertEqual(pre_route(src, "나머지 보여줘", {"name": "esx11.rainbow.lab"}, "vcenter",
                                           self.MOUNTED), [("vcenter_query", "paging, name dropped")])

    def test_a_question_number_typed_in_front_is_dropped(self):
        # 159 same chat (2026-10-22): the user pasted the sheet's numbers, "Q4 나머지 보여줘".
        from brcm_mcp.handover import asks_for_rest, strip_question_label
        for typed, bare in (("Q4 나머지 보여줘", "나머지 보여줘"), ("q2. ESXi 호스트 목록", "ESXi 호스트 목록"),
                            ("Q3) ESXi Management Agents 재시작 방법", "ESXi Management Agents 재시작 방법"),
                            ("Q12: vMotion 실패", "vMotion 실패")):
            with self.subTest(typed=typed):
                self.assertEqual(strip_question_label(typed), bare)
        self.assertFalse(asks_for_rest("Q4 나머지 보여줘"))
        self.assertTrue(asks_for_rest(strip_question_label("Q4 나머지 보여줘")))
        # A quarter and a year, a name, and a bare label stay as typed.
        for keep in ("Q1 2026 용량 추이", "QA 결과", "Q4", "esx11 Q2 로그"):
            with self.subTest(keep=keep):
                self.assertEqual(strip_question_label(keep), keep)

    def test_every_document_answer_says_the_next_question_is_a_new_call(self):
        # 159 (2026-10-22): after KB 344682 the model answered "재시작 방법" and "나머지 보여줘" with
        # no tool call (journal: ListTools only) under KB 344682's headline.
        from fastmcp import FastMCP
        from brcm_mcp.handover import NEXT_TURN, make_middleware
        seen = []
        vc = FastMCP("vc")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            seen.append(request)
            if "목록" in request:
                return {"ok": True, "headline": "호스트 4대"}
            return {"ok": True, "source": "kb", "headline": "KB 344682 · Resolution", "note": "Docs."}

        parent = FastMCP("brcm")
        parent.mount(vc)
        parent.add_middleware(make_middleware({"vcenter_query"}))
        text = call_tool(parent, "vcenter_query", {"request": "Q2 ESXi 호스트가 응답 없음(Not Responding) 상태야, "
                                                               "해결 방법 알려줘"})
        self.assertIn(json.dumps(NEXT_TURN, ensure_ascii=False)[1:-1], text)
        self.assertEqual(seen[-1], "ESXi 호스트가 응답 없음(Not Responding) 상태야, 해결 방법 알려줘")
        self.assertNotIn("NEW tool call", call_tool(parent, "vcenter_query", {"request": "Q1 ESXi 호스트 목록"}))
        self.assertEqual(seen[-1], "ESXi 호스트 목록")

    def test_a_product_word_in_name_is_not_forwarded_on_an_sweep_route(self):
        # 159 11-19: the model sent "vSAN CMMDS 마스터 누구야" to ops_query with name="vSAN"; forwarded to vCenter the name made
        # it look for a cluster called vSAN ("'vSAN' 이라는 이름의 객체가 없습니다"). A real name still travels.
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        seen = []
        vc, ops = FastMCP("vc"), FastMCP("ops")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            seen.append(name)
            return {"ok": True, "headline": "ks-mgmt-cl01: 마스터 esx09"}

        @ops.tool(name="ops_query")
        async def ops_query(request: str, name: str = ""):
            return {"error": "no_match"}

        parent = FastMCP("brcm")
        parent.mount(vc)
        parent.mount(ops)
        parent.add_middleware(make_middleware({"vcenter_query", "ops_query"}))
        # Review R750-5: only product words -- Prod, Management, Lab, workload are cluster names at many sites; a name with
        # blanks round it is the same word.
        for name, sent in (("vSAN", ""), ("CMMDS", ""), ("vcenter", ""), (" vSAN ", ""), ("ESXi", ""),
                           ("ks-mgmt-cl01", "ks-mgmt-cl01"), ("Prod", "Prod"), ("Management", "Management"), ("Lab", "Lab"),
                           ("workload", "workload"), ("vsan-cl01", "vsan-cl01")):
            with self.subTest(name=name):
                call_tool(parent, "ops_query", {"request": "vSAN CMMDS 마스터 누구야", "name": name})
                self.assertEqual(seen[-1], sent)

    def test_the_forwarded_call_carries_no_name(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        calls = []
        vc, logs, ops = FastMCP("vc"), FastMCP("logs"), FastMCP("ops")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter", name))
            # The product's own split: a name answers that host, no name searches the KB.
            if name:
                return {"ok": True, "data": {"name": name, "connection_state": "NOT_RESPONDING"}}
            if "나머지" in request:
                return {"ok": True, "headline": "KB 320280 · SSH (이어서)"}
            return {"ok": True, "headline": "KB 344682 · Resolution"}

        @logs.tool(name="logs_incident")
        async def logs_incident(request: str, name: str = ""):
            calls.append(("logs", name))
            return {"ok": True, "reply": "esx11 미분류 줄 434"}

        @ops.tool(name="ops_query")
        async def ops_query(request: str, name: str = ""):
            calls.append(("ops", name))
            return {"error": "not_available_yet", "owner": "vCenter MCP (문서 검색)"}

        parent = FastMCP("brcm")
        for m in (vc, logs, ops):
            parent.mount(m)
        parent.add_middleware(make_middleware({"vcenter_query", "ops_query", "logs_query"}))
        q = self.SHOWCASE[1]
        for tool in ("vcenter_query", "logs_incident", "ops_query"):
            for args in self.NAMES:
                with self.subTest(tool=tool, args=args):
                    del calls[:]
                    text = call_tool(parent, tool, {"request": q, **args})
                    self.assertIn("KB 344682", text)
                    self.assertEqual(calls, [("vcenter", "")])
        del calls[:]
        self.assertIn("KB 320280 · SSH", call_tool(parent, "vcenter_query",
                                                    {"request": "나머지 보여줘", "name": "esx11.rainbow.lab"}))
        self.assertEqual(calls, [("vcenter", "")])

    def test_a_hosts_connection_fix_keeps_its_host_in_the_kb_search(self):
        """B, 2026-11-02: "esx11 연결 문제 해결방법" with the host in `name` -- the name is dropped for the KB
        search and "연결 문제 해결 방법" alone ranks the KMS connectivity article first. The forwarded sentence
        says what a host's connection problem is; a KMS, storage or VM connection sentence is left alone."""
        from brcm_mcp.handover import KB_HOST_HINT, kb_host_hint, pre_route
        for q, name in (("esx11 연결 문제 해결방법", "esx11"), ("연결 문제 해결 방법 알려줘", "esx11.rainbow.lab"),
                        ("호스트 연결 끊김 해결 방법", ""), ("esx11 이 vCenter 에 접속이 안 돼 조치 방법", "esx11")):
            with self.subTest(q=q, name=name):
                self.assertEqual(kb_host_hint(q, name), KB_HOST_HINT)
        for q, name in (("KMS 연결 문제 해결 방법", "esx11"), ("스토리지 연결 끊김 해결 방법", "esx11"),
                        ("VM 네트워크 연결 문제 해결 방법", ""), ("연결 문제 해결 방법", ""),
                        ("esx11 NTP 동기화 실패 해결 방법", "esx11")):
            with self.subTest(q=q, name=name):
                self.assertEqual(kb_host_hint(q, name), "")
        # Through the middleware: the search gets the subject, the name still does not travel.
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        calls = []
        vc, logs = FastMCP("vc"), FastMCP("logs")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append((request, name))
            return {"ok": True, "headline": "KB 344682 · Resolution"}

        @logs.tool(name="logs_incident")
        async def logs_incident(request: str, name: str = ""):
            return {"ok": True, "reply": "esx11 미분류 줄 434"}

        parent = FastMCP("brcm")
        for m in (vc, logs):
            parent.mount(m)
        parent.add_middleware(make_middleware({"vcenter_query", "ops_query", "logs_query"}))
        q = "esx11 연결 문제 해결방법 알려줘"
        self.assertEqual(pre_route("logs_incident", q, {"name": "esx11"}, None, self.MOUNTED),
                         [("vcenter_query", "kb how-to")])
        text = call_tool(parent, "logs_incident", {"request": q, "name": "esx11"})
        self.assertIn("KB 344682", text)
        self.assertEqual(calls, [(f"{q} ({KB_HOST_HINT})", "")])


class TestAHostsConnectionFixIsVcentersFromEveryTool(unittest.TestCase):
    """QA 2026-11-03: the five paraphrases #190 converged on KB 344682 went back to being wrong when the
    model asked nsx_query. pre_route's fix-question handover only fired from logs_* and ops_query, so NSX
    answered from its own documents: "rolling reboot of NSX manager cluster" (KB 449608) for "ESXi 호스트
    연결 끊김 해결 방법", "Backup and Restore Hooks" for "esx11 이 응답 없음인데 복구 방법", and "Restore a
    Backup" for "ESXi 연결 끊김 복구 절차" -- a backup restore recommended to an operator whose host had
    merely dropped out of vCenter (rule 1: a quietly wrong answer is worse than an error)."""

    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"}
    FIVE = ("ESXi 호스트 연결 끊김 해결 방법", "ESXi 호스트가 Not Responding 인데 어떻게 하지",
            "esx11 이 응답 없음인데 복구 방법", "ESXi 연결 끊김 복구 절차",
            "호스트가 vCenter 에서 연결 해제됐어 해결 방법")

    def test_every_other_tool_hands_a_hosts_connection_fix_to_vcenter(self):
        from brcm_mcp.handover import pre_route
        for source in ("nsx_query", "ops_query", "logs_query", "logs_incident"):
            for q in self.FIVE:
                with self.subTest(source=source, q=q):
                    self.assertEqual(pre_route(source, q, {}, None, self.MOUNTED),
                                     [("vcenter_query", "kb how-to")], q)

    def test_nsxs_own_connection_problems_stay_with_nsx(self):
        """The subject is the product's own definition: a sentence naming NSX never comes here."""
        from brcm_mcp.handover import pre_route
        for q in ("NSX 매니저 연결 끊김 해결 방법", "NSX Edge 터널 끊김 어떻게 하지",
                  "트랜스포트 노드 연결 끊김 조치 방법"):
            with self.subTest(q=q):
                self.assertNotIn(("vcenter_query", "kb how-to"),
                                 pre_route("nsx_query", q, {}, None, self.MOUNTED), q)
                self.assertNotIn(("vcenter_query", "kb how-to"),
                                 pre_route("logs_query", q, {}, None, self.MOUNTED), q)

    def test_the_what_do_i_do_shape_is_only_for_this_subject(self):
        """"...인데 어떻게 하지" is counted only next to a host's connection problem -- on its own it
        would take half the fix questions in the product away from the tool that was asked."""
        from brcm_mcp.handover import pre_route
        for q in ("VM 어떻게 하지", "이거 어떻게 해?", "유지보수 모드 진입 전 점검 어떻게 하지",
                  "세그먼트 어떻게 하지"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("nsx_query", q, {}, None, self.MOUNTED), [], q)

    def test_a_log_question_about_the_same_host_is_still_logs(self):
        from brcm_mcp.handover import pre_route
        got = pre_route("nsx_query", "esx08 연결 끊김 로그 보여줘", {}, None, self.MOUNTED)
        self.assertEqual(got, [("logs_query", "log lines")], got)

    def test_a_state_a_history_or_log_lines_about_the_same_host_stay_where_they_were(self):
        """Review of #209: the connection-fix shape counted a bare 복구/대응/조치 as a request for a
        procedure, so a status ("복구됐어?"), an alert history and a log question about a host that had
        dropped out of vCenter went to vCenter's documents. asks_kb_resolution refuses log lines and
        alerts; this shape does the same and takes only a procedure or "어떻게 하지"."""
        from brcm_mcp.handover import pre_route
        for q in ("esx11 연결 끊김 복구됐어?", "연결 끊긴 호스트 복구 현황 알려줘",
                  "esx11 연결 끊김 알림 조치 이력 보여줘", "호스트 연결 끊김 알림 복구 시간 알려줘",
                  "esx11 응답 없음 대응 이력", "esx11 연결 끊김 로그에서 복구 흔적 보여줘"):
            for source in ("nsx_query", "ops_query", "logs_query"):
                with self.subTest(source=source, q=q):
                    self.assertNotIn(("vcenter_query", "kb how-to"),
                                     pre_route(source, q, {}, None, self.MOUNTED), q)
        self.assertEqual(pre_route("nsx_query", "esx11 연결 끊김 로그에서 복구 흔적 보여줘", {}, None,
                                   self.MOUNTED), [("logs_query", "log lines")])

    def test_vcenter_itself_is_not_handed_its_own_question(self):
        """vcenter_query unnamed answers it directly (#190); a self-handover would be a wasted call."""
        from brcm_mcp.handover import pre_route
        for q in self.FIVE:
            with self.subTest(q=q):
                self.assertEqual(pre_route("vcenter_query", q, {}, None, self.MOUNTED), [], q)

    def test_vcenter_with_the_host_in_name_drops_it_so_the_kb_path_runs(self):
        """Same as the 해결 방법 shape already did: with a name, vcenter_query answers that host's
        state and its KB path never runs, so the question comes here to have the name dropped."""
        from brcm_mcp.handover import pre_route
        for q in self.FIVE:
            with self.subTest(q=q):
                self.assertEqual(pre_route("vcenter_query", q, {"name": "esx11"}, None, self.MOUNTED),
                                 [("vcenter_query", "kb how-to")], q)
        # And that second call, now unnamed, is not handed on again.
        self.assertEqual(pre_route("vcenter_query", self.FIVE[1], {}, None, self.MOUNTED), [])


class TestShowcaseF3KbFollowup(unittest.TestCase):
    """Showcase F3 rehearsal on 159 (2026-10-22, same chat): after the logs answer on the SSO login
    failures, "해결 방법" reached logs_incident as "vCenter SSO 로그인 실패 해결 방법" with name
    ks-vcs9-mgmt.rainbow.lab and came back as the worst Operations alert; no handover fired (the
    sentence counted as a log question). The logs answer names KB 326186 (kb_followup); a fix question
    after it goes there from any tool."""

    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query"}
    LAST_KB = [{"kb": "326186", "tool": "vcenter_query", "pattern": "vCenter SSO 로그인 실패",
                "words": ["sso", "로그인 실패", "로그인실패", "failed login", "잠금", "잠김", "잠겼", "잠긴",
                          "unlock", "locked", "lockout"]}]
    FOLLOW = ("해결 방법", "조치 방법", "어떻게 해결해?", "해결책", "how to fix", "Q2 해결 방법",
              "vCenter SSO 로그인 실패 해결 방법", "잠금 해제 방법", "SSO 계정 잠금 해제 방법", "계정 unlock 방법")
    SOURCES = (("logs_incident", {"name": "ks-vcs9-mgmt.rainbow.lab"}), ("logs_incident", {}),
               ("logs_query", {"name": "vCenter"}), ("ops_query", {}), ("vcenter_query", {}),
               ("vcenter_query", {"name": "ks-vcs9-mgmt.rainbow.lab"}))

    def test_fix_questions_after_the_logs_answer_go_to_its_kb(self):
        from brcm_mcp.handover import pre_route, strip_question_label
        for q in self.FOLLOW:
            for src, args in self.SOURCES:
                with self.subTest(q=q, src=src, args=args):
                    self.assertEqual(pre_route(src, strip_question_label(q), dict(args), "logs", self.MOUNTED,
                                               self.LAST_KB), [("vcenter_query", "kb follow-up:326186")])

    def test_other_questions_after_it_keep_their_routes(self):
        from brcm_mcp.handover import pre_route
        cases = {
            "ESXi Management Agents 재시작 방법": [("vcenter_query", "kb how-to")],      # another subject
            "ks-vcs9-mgmt 로그인 실패 기록 다시 찾아줘": [],                            # lines, not a fix
            "vSAN 알림 해결 방법": [],                                                   # Operations' own
            "나머지 보여줘": [],                                                         # paging: logs pages itself
        }
        for q, want in cases.items():
            with self.subTest(q=q):
                self.assertEqual(pre_route("logs_query", q, {}, "logs", self.MOUNTED, self.LAST_KB), want)
        # NSX KBs are nsx_query's.
        nsx = [{"kb": "322408", "tool": "nsx_query", "pattern": "BGP", "words": []}]
        self.assertEqual(pre_route("logs_incident", "해결 방법", {}, "logs", self.MOUNTED, nsx),
                         [("nsx_query", "kb follow-up:322408")])

    # Named after the logs pattern, they need no memory: on 159 another chat's answer in between
    # cleared it, and "최근 10분 vCenter 로그인 실패 해결방법" got vCenter's generic search (KB 344773).
    # Without memory the sentence must also say it is vCenter's SSO (QA H2 on the rehearsal branch):
    # "AD 계정 잠금 해제 방법", "VCF Automation 로그인 실패 해결 방법" reached KB 326186 too. The ones
    # that say only the pattern ("로그인 실패 조치 방법", "잠금 해제 방법") need the memory now
    # (TestRehearsalQaRoutes.test_unscoped_pattern_words_need_the_memory).
    NAMED = ("최근 10분 vCenter 로그인 실패 해결방법", "vCenter 로그인 실패 해결방법", "vCenter SSO 로그인 실패 해결 방법",
             "SSO 로그인 실패 해결 방법", "SSO 계정 잠금 해제 방법", "vCenter SSO 계정이 잠겼어 해결 방법",
             "vCenter 로그인실패 해결방법 알려줘", "vCenter SSO 계정 잠금 해결방법")
    # The memory is still needed for a bare one.
    BARE = ("해결방법", "해결 방법", "해결법", "해결책", "조치방법", "조치 방법", "어떻게 해결해?", "어떻게 해결하나?",
            "어떻게 해결하지", "어떻게 풀어?", "고치는 방법", "how to fix", "how do I resolve it", "해결방법 알려줘",
            "해결 방법은?", "해결방법은?", "해결법 알려주세요", "Q2 해결방법", "Q2. 해결 방법 알려줘")

    def test_a_sentence_naming_the_pattern_goes_to_its_kb_without_memory(self):
        from brcm_mcp.handover import pre_route
        for q in self.NAMED:
            for src, args in self.SOURCES:
                with self.subTest(q=q, src=src, args=args):
                    self.assertEqual(pre_route(src, q, dict(args), None, self.MOUNTED),
                                     [("vcenter_query", "kb follow-up:326186")])
        # Another product's login or lock, a locked file, an SSO certificate: not this KB.
        for q in ("ESXi 로그인 실패 해결 방법", "SSH 계정 unlock 방법", "NSX Manager 계정 잠금 해제 방법",
                  "VM 파일이 잠겼어 해결 방법", "SSO 인증서 교체 방법", "ESXi 로그인 실패 잠금 횟수 설정"):
            for src in ("logs_incident", "vcenter_query", "ops_query"):
                with self.subTest(q=q, src=src):
                    self.assertNotIn("kb follow-up", str(pre_route(src, q, {}, None, self.MOUNTED)))

    def test_bare_fix_questions_in_any_spelling_use_the_memory(self):
        from brcm_mcp.handover import pre_route, strip_question_label
        for q in self.BARE:
            for src, args in self.SOURCES:
                with self.subTest(q=q, src=src, args=args):
                    bare = strip_question_label(q)
                    self.assertEqual(pre_route(src, bare, dict(args), "logs", self.MOUNTED, self.LAST_KB),
                                     [("vcenter_query", "kb follow-up:326186")])
                    # Without a KB before it, a bare one stays with the tool the model chose (instructions).
                    self.assertEqual(pre_route(src, bare, dict(args), "logs", self.MOUNTED, None), [])

    def test_without_a_kb_before_it_other_fix_questions_keep_their_routes(self):
        from brcm_mcp.handover import pre_route
        # The bare follow-up keeps its tool when the last answer named no KB (instructions).
        self.assertEqual(pre_route("logs_incident", "해결 방법", {}, "logs", self.MOUNTED, None), [])
        # Asking for the lines stays a log question.
        self.assertEqual(pre_route("vcenter_query", "최근 10분 vCenter 에서 로그인 실패한 기록 찾아줘", {}, None,
                                   self.MOUNTED), [("logs_query", "log lines")])

    def test_the_same_chat_in_sequence(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        calls = []
        vc, logs, ops = FastMCP("vc"), FastMCP("logs"), FastMCP("ops")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter", request, name))
            m = re.match(r"KB (\d+)", request)
            if m:
                return {"ok": True, "source": "kb", "headline": f"KB {m.group(1)} · Resolution", "note": "Docs."}
            return {"ok": True, "headline": "호스트 4대"}

        @logs.tool(name="logs_query")
        async def logs_query(request: str, name: str = ""):
            calls.append(("logs", request, name))
            if "로그인" not in request:                 # another chat's F5 rehearsal: no pinned KB
                return {"status": "ok", "ok": True, "reply": "네트워크 구성 변경 (감사 이벤트) | INFO | 1"}
            return {"status": "ok", "ok": True, "reply": "vCenter SSO 로그인 실패 | WARNING | 21",
                    "kb_followup": self.LAST_KB}

        @logs.tool(name="logs_incident")
        async def logs_incident(request: str, name: str = ""):
            calls.append(("incident", request, name))
            return {"status": "ok", "ok": True, "reply": "VMwareAdapter 데이터 수집 알림"}

        @ops.tool(name="ops_query")
        async def ops_query(request: str, name: str = ""):
            calls.append(("ops", request, name))
            return {"ok": True, "headline": "ops"}

        parent = FastMCP("brcm")
        for m in (vc, logs, ops):
            parent.mount(m)
        parent.add_middleware(make_middleware({"vcenter_query", "ops_query", "logs_query"}))
        q1 = call_tool(parent, "logs_query", {"request": "최근 40분 vCenter 에서 로그인 실패한 기록 찾아줘",
                                               "name": "vCenter"})
        self.assertIn("WARNING | 21", q1)
        self.assertNotIn("kb_followup", q1)                     # the gateway's field, not the model's
        steps = (("logs_incident", {"request": "vCenter SSO 로그인 실패 해결 방법", "name": "ks-vcs9-mgmt.rainbow.lab"}),
                 ("logs_incident", {"request": "해결 방법"}),
                 ("vcenter_query", {"request": "잠금 해제 방법"}),
                 ("ops_query", {"request": "SSO 계정 잠금 해제 방법"}),
                 ("logs_query", {"request": "계정 unlock 방법"}))
        for tool, args in steps:
            with self.subTest(tool=tool, args=args):
                del calls[:]
                self.assertIn("KB 326186 · Resolution", call_tool(parent, tool, args))
                self.assertEqual(calls, [("vcenter", "KB 326186 해결 방법", "")])
        # Another answer in between (on 159: another chat, the memory is one slot): a bare follow-up
        # is that tool's again, a sentence that names the pattern still reaches the KB.
        call_tool(parent, "vcenter_query", {"request": "ESXi 호스트 목록"})
        del calls[:]
        call_tool(parent, "vcenter_query", {"request": "해결 방법"})
        self.assertEqual(calls, [("vcenter", "해결 방법", "")])
        call_tool(parent, "logs_query", {"request": "ks-vcs9-mgmt 최근 1시간 로그에서 'Update virtual NIC' 가 들어간 줄 찾아줘"})
        del calls[:]
        self.assertIn("KB 326186 · Resolution",
                      call_tool(parent, "logs_incident", {"request": "최근 10분 vCenter 로그인 실패 해결방법"}))
        self.assertEqual(calls, [("vcenter", "KB 326186 해결 방법", "")])

    def test_the_memory_is_behind_one_key(self):
        # One slot today; accounts are to be split later by changing memory_key only.
        from brcm_mcp.handover import memory_key
        self.assertEqual(memory_key(object()), "global")


class TestRehearsalQaRoutes(unittest.TestCase):
    """QA on qa/showcase-rehearsal (10-22, before the 10-27 showcase): what the F1/F3 fix routes took
    from other questions, and the refactors' fixed shapes."""

    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query"}

    def route(self, src, q, args=None, last=None, kb=None, mounted=None):
        from brcm_mcp.handover import pre_route
        return pre_route(src, q, dict(args or {}, request=q), last, mounted or self.MOUNTED, kb)

    def test_operations_alert_fixes_stay_with_operations(self):
        # H1: Operations answers these with its alert recommendation or its own capacity/collector
        # paths (main: []). The F1 rows asked of ops_query keep the documents (Showcase tests).
        for q in ("Datastore is running out of disk space 조치 방법은?", "Host CPU usage is high 조치 방법은?",
                  "Objects are not receiving data from adapter instance 조치 방법",
                  "GPU temperature is high 조치 방법은?",
                  "The Distributed Switch configuration is out of sync with the host 해결 방법",
                  "Operations 컬렉터 데이터 수집 안 될 때 해결 방법", "데이터스토어 용량 부족 해결 방법",
                  "vSAN 용량 부족 해결방법"):
            for args in ({}, {"name": "esx11.rainbow.lab"}):
                with self.subTest(q=q, args=args):
                    self.assertEqual(self.route("ops_query", q, args), [])

    def test_other_logins_and_locks_are_not_the_sso_kb(self):
        # H2: no memory, no vCenter/SSO word -- or a locked file -- is not KB 326186.
        for q in ("vmdk 파일 unlock 방법", "VM 파일 잠금 해제 방법", "locked vmdk unlock 하는 법",
                  "vcsa 인증서 만료로 로그인 실패 조치 방법", "AD 계정 잠금 해제 방법",
                  "VCF Automation 로그인 실패 해결 방법", "Identity Broker 로그인 실패 해결",
                  "PAIS Agent Builder 로그인 실패 해결 방법", "vCenter 인증서 만료로 로그인 실패 조치 방법",
                  "vCenter vmdk unlock 방법"):
            for src in ("logs_incident", "logs_query", "vcenter_query", "ops_query"):
                with self.subTest(q=q, src=src):
                    self.assertNotIn("kb follow-up", str(self.route(src, q)))

    def test_unscoped_pattern_words_need_the_memory(self):
        # H2: with the real pack's words in memory (the F3 logs answer) they still reach the KB.
        from brcm_mcp.backends import logs_kb_patterns
        last_kb = [e for e in logs_kb_patterns() if e["kb"] == "326186"][:1]
        self.assertTrue(last_kb)
        for q in ("로그인 실패 조치 방법", "계정 잠금 해제 방법", "잠금 해제 방법", "잠금 해제 방법은?",
                  "계정 unlock 방법", "해결 방법", "SSO 계정 잠금 해제 방법"):
            for src in ("logs_incident", "vcenter_query"):
                with self.subTest(q=q, src=src):
                    self.assertEqual(self.route(src, q, {}, "logs", last_kb),
                                     [("vcenter_query", "kb follow-up:326186")])
                    if "SSO" not in q:
                        self.assertNotIn("kb follow-up", str(self.route(src, q)))
        # A locked file is another subject even right after the SSO answer.
        for q in ("vmdk 파일 unlock 방법", "VM 파일 잠금 해제 방법"):
            with self.subTest(q=q):
                self.assertNotIn("kb follow-up", str(self.route("logs_incident", q, {}, "logs", last_kb)))

    def test_full_datastore_fix_reaches_kb_318352(self):
        # Showcase F1 (159, 10-23): after the logs answer on sc-nfs01 (esxi.datastore_full) a bare fix
        # question, and without the memory one that names the datastore and the shortage, open KB
        # 318352 -- the KB the pattern pins -- from any tool.
        from brcm_mcp.backends import logs_kb_patterns
        last_kb = [e for e in logs_kb_patterns() if e["kb"] == "318352"][:1]
        self.assertTrue(last_kb)
        want = [("vcenter_query", "kb follow-up:318352")]
        for q in ("해결 방법", "조치 방법은?", "There is no more space for virtual disk 오류 해결 방법"):
            for src in ("logs_query", "logs_incident", "vcenter_query"):
                with self.subTest(q=q, src=src):
                    self.assertEqual(self.route(src, q, {}, "logs", last_kb), want)
        for q in ("데이터스토어 공간 부족 해결 방법", "NFS 데이터스토어 가득 참 해결 방법",
                  "There is no more space for virtual disk 오류 해결 방법"):
            for src in ("logs_query", "logs_incident", "vcenter_query"):
                with self.subTest(q=q, src=src):
                    self.assertEqual(self.route(src, q), want)
        # A datastore question that is not the shortage is another KB, memory or not.
        for q in ("NFS 데이터스토어 마운트 방법", "VMFS 데이터스토어 확장 방법", "데이터스토어 용량 부족 해결 방법"):
            for src in ("logs_query", "vcenter_query"):
                for kb in (None, last_kb):
                    with self.subTest(q=q, src=src, kb=bool(kb)):
                        self.assertNotIn("318352", str(self.route(src, q, {}, "logs", kb)))

    def test_other_space_shortages_are_not_the_datastore_kb(self):
        # 3rd QA H1/M2: a full appliance partition, ramdisk or vSAN datastore is not KB 318352 (NFS/VMFS),
        # with the F1 answer in memory or not.
        from brcm_mcp.backends import logs_kb_patterns
        last_kb = [e for e in logs_kb_patterns() if e["kb"] == "318352"][:1]
        self.assertTrue(last_kb)
        self.assertNotIn("no space left on device", last_kb[0]["words"])
        for q in ("vCenter /storage/core no space left on device 해결 방법",
                  "VCSA /storage/core no space left on device 해결 방법",
                  "ESXi ramdisk no space left on device 해결 방법", "no space left on device 해결 방법",
                  "vCenter 디스크 가득 찼어 해결 방법", "로그 파티션 꽉 참 해결 방법", "ESXi /tmp 가득 참 해결 방법",
                  "ESXi 스크래치 파티션 가득 참 해결 방법", "NSX Manager 디스크 가득 참 해결 방법",
                  "SDDC Manager 디스크 꽉 참 해결 방법", "VCSA 디스크 공간 부족 해결 방법", "vSAN 데이터스토어 가득 참 해결 방법",
                  "vSAN datastore full 해결 방법"):
            for src in ("logs_query", "logs_incident", "ops_query", "vcenter_query"):
                for kb in (None, last_kb):
                    with self.subTest(q=q, src=src, memory=bool(kb)):
                        self.assertNotIn("318352", str(self.route(src, q, {}, "logs", kb)))

    def test_kb_scope_words_are_the_kbs_own(self):
        # 3rd QA M1: a datastore word is KB 318352's scope, not the SSO KB's.
        for q in ("iSCSI 데이터스토어 CHAP 로그인 실패 해결 방법", "NFS 데이터스토어 마운트 시 로그인 실패 해결",
                  "datastore failed login fix 방법"):
            for src in ("logs_query", "logs_incident", "vcenter_query"):
                with self.subTest(q=q, src=src):
                    self.assertNotIn("326186", str(self.route(src, q)))
        # The show rows stay.
        for q, kb in (("데이터스토어 공간 부족 해결 방법", "318352"), ("NFS 데이터스토어 가득 참 해결 방법", "318352"),
                      ("There is no more space for virtual disk 오류 해결 방법", "318352"),
                      ("vCenter 로그인 실패 해결방법", "326186"), ("vCenter SSO 계정이 잠겼어 해결 방법", "326186")):
            with self.subTest(q=q):
                self.assertEqual(self.route("logs_query", q), [("vcenter_query", f"kb follow-up:{kb}")])

    def test_a_quoted_how_to_is_still_a_how_to(self):
        # H3: the quotes are dropped only when the sentence asks to find them in the logs.
        for q in ("\"vCenter 로그 번들 수집 방법\" 문서 보여줘", "'로그 번들 수집 방법' 알려줘"):
            with self.subTest(q=q):
                self.assertEqual(self.route("vcenter_query", q), [])
        self.assertEqual(self.route("vcenter_query", "'NFS datastore export' 들어간 로그 찾아줘"),
                         [("logs_query", "log lines")])

    def test_a_cause_and_fix_question_keeps_the_cause_analysis(self):
        # M2: with a cause word logs_incident reads the host's alerts and logs.
        self.assertEqual(self.route("logs_incident", "esx08 장애 원인과 해결 방법", {"name": "esx08"}), [])
        # A plain fix for a named fault is still the KB (see the report: the F1 rule).
        self.assertEqual(self.route("logs_incident", "esx08 PSOD 해결 방법", {"name": "esx08"}),
                         [("vcenter_query", "kb how-to")])

    def test_a_named_continuation_with_no_answer_before_goes_to_the_tool_asked(self):
        # L1: "다음 10줄" pages Logs' plain view; with nothing answered yet it is that tool's.
        from brcm_mcp.handover import PAGING_UNNAMED
        for src, want in (("logs_incident", "logs_query"), ("logs_query", "logs_query"),
                          ("ops_query", "ops_query"), ("vcenter_query", "vcenter_query")):
            with self.subTest(src=src):
                self.assertEqual(self.route(src, "다음 10줄", {"name": "esx08"}), [(want, PAGING_UNNAMED)])

    def test_the_paging_shapes(self):
        # R9: fixed before the two "나머지" blocks became one.
        from brcm_mcp.handover import PAGING_UNNAMED
        for q in ("다음 10줄", "나머지 보여줘"):
            with self.subTest(q=q):
                self.assertEqual(self.route("vcenter_query", q, {"object_name": "esx08"}, "nsx"),
                                 [("nsx_query", PAGING_UNNAMED)])
                self.assertEqual(self.route("vcenter_query", q, {"name": "esx08"}, None),
                                 [("vcenter_query", PAGING_UNNAMED)])
                self.assertEqual(self.route("vcenter_query", q, {"name": "esx08"}, "logs"),
                                 [("logs_query", PAGING_UNNAMED)])
                self.assertEqual(self.route("vcenter_query", q, {"name": "esx08"}, "nsx",
                                            mounted={"vcenter_query"}), [])
                self.assertEqual(self.route("vcenter_query", q, {}, "nsx"), [("nsx_query", "paging")])
                self.assertEqual(self.route("vcenter_query", q, {}, "nsx", mounted={"vcenter_query"}), [])
                self.assertEqual(self.route("nsx_query", q, {}, "nsx"), [])
                self.assertEqual(self.route("vcenter_query", q, {}, None), [])

    def test_a_kb_that_is_not_a_number_is_no_route(self):
        # R4: both KB routes open "KB <n> 해결 방법"; a pinned page id that is not a number cannot.
        from unittest import mock
        from brcm_mcp import handover
        odd = {"kb": "vcf91-nsx-edge-status-down", "tool": "nsx_query", "pattern": "BFD", "words": ["bfd 다운"]}
        self.assertEqual(self.route("logs_incident", "해결 방법", {}, "logs", [odd]), [])
        with mock.patch.object(handover, "logs_kb_patterns", return_value=(dict(odd, words=["vcenter bfd"]),)):
            self.assertNotIn("kb follow-up", str(self.route("logs_incident", "vCenter bfd 해결 방법")))

    def test_the_pattern_kbs_are_off_when_logs_cannot_be_imported(self):
        # R2: rule 3 -- a broken logs package turns the route off, the gateway keeps going.
        import builtins
        from unittest import mock
        from brcm_mcp import backends, handover
        real = builtins.__import__

        def blocked(name, *a, **k):
            if name.startswith("logs_mcp.patterns"):
                raise ImportError("blocked for the test")
            return real(name, *a, **k)
        saved = backends._logs_kb_cache
        try:
            backends._logs_kb_cache = None
            with mock.patch.object(builtins, "__import__", blocked), self.assertLogs("brcm_mcp.backends", "WARNING"):
                self.assertEqual(backends.logs_kb_patterns(), ())
            self.assertIsNone(handover.kb_by_pattern("vCenter SSO 로그인 실패 해결 방법"))
        finally:
            backends._logs_kb_cache = saved

    def test_a_number_only_kb_followup_gets_its_words_from_the_packs(self):
        # M4: at a small cap the logs answer sends only kb and tool, so the follow-up words come from
        # the same packs the gateway already reads.
        from brcm_mcp.handover import Turn, make_middleware
        mw, turn = make_middleware(self.MOUNTED), Turn()
        payload = {"ok": True, "reply": "x", "kb_followup": [{"kb": "326186", "tool": "vcenter_query"}]}
        self.assertTrue(mw._remember(turn, payload))
        self.assertNotIn("kb_followup", payload)
        self.assertEqual(turn.last_kb[0]["kb"], "326186")
        self.assertIn("계정 잠", turn.last_kb[0]["words"])
        self.assertEqual(self.route("logs_incident", "잠금 해제 방법은?", {}, "logs", turn.last_kb),
                         [("vcenter_query", "kb follow-up:326186")])

    def test_the_two_quote_rules_find_the_same_spans(self):
        # R3: is_how_to drops what logs_query searches for; the two copies must agree.
        from brcm_mcp.handover import _QUOTED as gw
        from logs_mcp.service import _QUOTED as lg
        for s in ("'NFS datastore export' 들어간 로그", "\"is full\" 찾아줘", "“vmk1” 변경", "「로그 번들」 문서",
                  "esx08's log", "it's 'a' b", "`hostd` 오류", "'로그 번들 수집 방법' 알려줘", "\"a\"",
                  "‘Update virtual NIC’ 검색", "『x y』 『z』", "'one' and 'two' 찾아", "no quotes here"):
            with self.subTest(s=s):
                self.assertEqual([m.span() for m in gw.finditer(s)], [m.span() for m in lg.finditer(s)])


class TestShowcaseF2DatastoreSpace(unittest.TestCase):
    """159 rehearsal F2 (issue #57 section 2, 2026-10-22): "데이터스토어 목록이랑 용량 보여줘" went to
    ops_query (12 rows of Capacity Provisioned only) and to ops_top_n (top 5 by capacity, sc-nfs01-ds
    missing) in two runs of three. Operations collects every ~5 minutes, so the datastore that had just
    filled up still showed 96.9% free; vCenter showed 1.4% within 30 seconds.

    Independent QA on 9c6d42b: the rule was too wide -- "사용량" holds "용량" (ops <-> vcenter
    ping-pong), and vCenter answered "VMFS 데이터스토어 용량" with 188 VMs, "데이터스토어 용량
    클러스터별로" with clusters and "데이터 스토어 용량 확인" with no_match. Only the sentences vCenter
    answers with its datastore list move (checked against demo_dryrun's vCenter)."""

    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query"}
    OPS_TOOLS = ("ops_query", "ops_top_n", "ops_get_metric")
    LIVE = [("vcenter_query", "datastore space")]

    MOVE = ("데이터스토어 목록이랑 용량 보여줘", "데이터스토어 목록과 용량 알려줘", "데이터스토어 용량 보여줘",
            "데이터스토어 용량 알려줘", "데이터스토어 여유 공간 있어?", "데이터스토어 여유 공간",
            "데이터스토어 남은 공간 알려줘", "데이터스토어 빈 공간 얼마나 돼?", "데이터스토어별 용량과 여유",
            "datastore 용량 보여줘", "Datastore 목록 & capacity", "datastore list with capacity",
            "datastore free space", "list datastores and free space", "vCenter 데이터스토어 용량 보여줘",
            "vCenter 에서 데이터스토어 목록이랑 용량 보여줘", "데이터스토어 용량 얼마나 남았어?",
            "데이터스토어 공간 얼마나 남았어", "데이터스토어 디스크 공간 보여줘", "데이터스토어 총 용량",
            "데이터스토어 용량 꽉 찬 거 있어?", "꽉 찬 데이터스토어 있어?", "가득 찬 데이터스토어 있어?",
            "데이터스토어 용량 문제 있어?", "데이터스토어 용량 지금 기준으로 보여줘", "데이터스토어 용량 다시 보여줘",
            "데이터스토어 여유 공간 적은 것", "데이터스토어 가용 용량", "데이터스토어 free 용량",
            "데이터스토어 용량 확인", "데이터스토어 용량 확인해줘", "각 데이터스토어 공간", "데이터스토어들 용량 어때?",
            "vSphere 데이터스토어 용량", "Q1 데이터스토어 목록이랑 용량 보여줘",
            # QA M3: vCenter's own `next` offers these two; no period or trend in them.
            "여유 공간이 가장 적은 데이터스토어 3개 보여줘", "전체 용량이 가장 큰 데이터스토어 3개 보여줘")
    STAY = (
        # Operations' own: ranking/period/trend/forecast/alert/analytics/thresholds/usage (H1).
        "상위 5개 데이터스토어 사용률", "데이터스토어 용량 추이 지난 7일", "데이터스토어 용량 부족 알림",
        "언제 가득 차?", "데이터스토어 용량 언제 가득 차?", "데이터스토어 용량 예측", "top 5 datastores by capacity",
        "지난 주 데이터스토어 용량 변화", "데이터스토어 용량 권장 조치", "데이터스토어 용량 계획",
        "데이터스토어 남은 일수", "Operations 에서 데이터스토어 용량 보여줘", "데이터스토어 남은 용량",
        "데이터스토어 잔여 용량", "datastore capacity remaining", "데이터스토어 용량 시간대별",
        "데이터스토어 여유 20% 미만", "데이터스토어 여유 공간 10GB 이하인 것", "데이터스토어 여유 공간 부족한 것",
        "데이터스토어 프로비저닝 용량", "데이터스토어 thin provisioning 용량", "데이터스토어 overcommit",
        "데이터스토어 지연", "데이터스토어 목록", "데이터스토어 상태", "데이터스토어 용량 상태 확인",
        "데이터스토어 용량 Operations 기준", "VCF Operations 데이터스토어 용량", "데이터스토어 용량 분석",
        "데이터스토어 사용량 보여줘", "데이터스토어 사용률 보여줘", "데이터스토어 용량이랑 사용량",
        "데이터스토어 사용량이랑 여유 공간", "데이터스토어 사용량 그래프로 보여줘", "데이터스토어 사용량 그려줘",
        "데이터스토어 용량 사용 현황", "데이터스토어 사용 공간 보여줘", "데이터스토어 용량 그래프",
        "데이터스토어 용량 차트로", "데이터스토어 용량 대시보드", "전체 데이터스토어 용량 합계",
        # H2: what vCenter answered wrongly when it was handed these.
        "VMFS 데이터스토어 용량", "NFS 데이터스토어 용량 보여줘", "NFS 데이터스토어 목록이랑 용량",
        "vSAN 데이터스토어 용량", "vVol 데이터스토어 용량", "ks-mgmt-cl01 데이터스토어 용량",
        "esx11 데이터스토어 용량", "esx11 의 데이터스토어 여유 공간", "데이터스토어 sc-nfs01-ds 여유 공간",
        "sc-nfs01-ds 용량", "데이터스토어 용량 클러스터별로", "데이터스토어 클러스터 여유 공간",
        "데이터스토어 namespace 용량", "datastore namespace free space", "데이터스토어 namespace 목록",
        "데이터스토어 workspace", "데이터 스토어 용량 확인", "데이터 스토어 용량 보여줘",
        "데이터 스토어 목록이랑 용량 보여줘", "show datastore capacity",
        # Documents and fixes.
        "데이터스토어 용량 문서", "데이터스토어 용량 KB", "datastore space reclamation", "데이터스토어 공간 확보",
        "데이터스토어 용량 늘리는 방법", "데이터스토어 공간 부족 원인")

    def route(self, src, q, args=None, mounted=None):
        from brcm_mcp.handover import pre_route
        return pre_route(src, q, dict(args or {}, request=q), None, mounted or self.MOUNTED)

    def test_a_datastore_space_list_asked_of_operations_goes_to_vcenter(self):
        for q in self.MOVE:
            for src in self.OPS_TOOLS:
                with self.subTest(q=q, src=src):
                    self.assertEqual(self.route(src, q), self.LIVE)
        # ops_top_n as the model called it at 14:30: kind/metric do not change the sentence's question.
        self.assertEqual(self.route("ops_top_n", "데이터스토어 목록이랑 용량 보여줘",
                                    {"kind": "Datastore", "metric": "capacity"}), self.LIVE)

    def test_operations_own_and_unclear_datastore_questions_stay_with_operations(self):
        for q in self.STAY:
            for src in self.OPS_TOOLS:
                with self.subTest(q=q, src=src):
                    self.assertNotIn(self.LIVE[0], self.route(src, q))

    def test_only_operations_tools_are_moved_and_only_when_vcenter_is_mounted(self):
        q = "데이터스토어 목록이랑 용량 보여줘"
        for src in ("vcenter_query", "nsx_query", "logs_query", "logs_incident"):
            with self.subTest(src=src):
                self.assertNotIn(self.LIVE[0], self.route(src, q))
        self.assertEqual(self.route("ops_query", q, mounted={"ops_query", "logs_query"}), [])

    def test_a_named_datastore_stays_with_operations_but_a_kind_word_is_no_name(self):
        # vCenter answers the datastore LIST; one named datastore has no vCenter detail path that answers
        # its space (routing baseline "ds detail => no_match"), while ops_get_metric reads it by name.
        for q, args in (("sc-nfs01-ds 용량", {"name": "sc-nfs01-ds"}),
                        ("sc-nfs01-ds 데이터스토어 용량", {"name": "sc-nfs01-ds"}),
                        ("데이터스토어 여유 공간", {"object_name": "sc-nfs01-ds"})):
            for src in self.OPS_TOOLS:
                with self.subTest(q=q, src=src, args=args):
                    self.assertEqual(self.route(src, q, args), [])
        # QA M1: ops_get_metric needs a name, and the model filled it with the kind.
        for name in ("데이터스토어", "datastore", "Datastores", "all", "전체", "ALL"):
            for src in self.OPS_TOOLS:
                with self.subTest(name=name, src=src):
                    self.assertEqual(self.route(src, "데이터스토어 목록이랑 용량 보여줘", {"name": name}), self.LIVE)

    def test_the_showcase_rows_around_it_keep_their_routes(self):
        rows = {
            # F1
            ("vcenter_query", "ESXi 호스트 목록이랑 연결 상태 보여줘"): [],
            ("vcenter_query", "ESXi Management Agents 재시작 방법"): [],
            ("ops_query", "ESXi 호스트가 응답 없음(Not Responding) 상태야, 해결 방법 알려줘"):
                [("vcenter_query", "kb how-to")],
            # F2
            ("logs_query", "sc-nfs01 최근 10분 로그에 오류 있어?"): [],
            # The pattern's pinned KB (esxi.datastore_full, 10-23): the same KB vcenter_query's search opened.
            ("vcenter_query", "There is no more space for virtual disk 오류 해결 방법"):
                [("vcenter_query", "kb follow-up:318352")],
            ("vcenter_query", "데이터스토어 목록이랑 용량 보여줘"): [],
            # F3
            ("logs_query", "최근 10분 vCenter 에서 로그인 실패한 기록 찾아줘"): [],
            ("vcenter_query", "최근 10분 vCenter 에서 로그인 실패한 기록 찾아줘"): [("logs_query", "log lines")],
            # general
            ("ops_query", "안녕"): [], ("vcenter_query", "ESXi 호스트 목록"): [], ("ops_query", "심각 알림 보여줘"): [],
        }
        for (src, q), want in rows.items():
            with self.subTest(src=src, q=q):
                self.assertEqual(self.route(src, q), want)

    def _gateway(self, vc_answer):
        from fastmcp import FastMCP
        from typing import Any, Dict
        from brcm_mcp import flow
        from brcm_mcp.handover import make_middleware
        calls, notes = [], []
        vc, ops = FastMCP("vc"), FastMCP("ops")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter", request, name))
            return vc_answer

        @ops.tool(name="ops_query")
        async def ops_query(request: str, name: str = "") -> Dict[str, Any]:
            calls.append(("ops_query", request, name))
            return {"status": "ok", "ok": True, "reply": "OPS ANSWER"}

        @ops.tool(name="ops_top_n")
        async def ops_top_n(kind: str = "", metric: str = "", request: str = "") -> Dict[str, Any]:
            calls.append(("ops_top_n", request, kind))
            return {"status": "ok", "ok": True, "reply": "상위 5개"}

        parent = FastMCP("brcm")
        for m in (vc, ops):
            parent.mount(m)
        saved = flow.note_route
        flow.note_route = notes.append
        try:
            parent.add_middleware(make_middleware({"vcenter_query", "ops_query"}))
        finally:
            flow.note_route = saved
        return parent, calls, notes

    def test_the_middleware_answers_ops_top_n_from_vcenter(self):
        parent, calls, _ = self._gateway({"ok": True, "headline": "데이터스토어 12개", "table": "| sc-nfs01-ds | 1.4 |"})
        text = call_tool(parent, "ops_top_n", {"kind": "Datastore", "metric": "capacity",
                                               "request": "데이터스토어 목록이랑 용량 보여줘"})
        self.assertIn("sc-nfs01-ds", text)
        self.assertEqual(calls, [("vcenter", "데이터스토어 목록이랑 용량 보여줘", "")])
        del calls[:]
        self.assertIn("상위 5개", call_tool(parent, "ops_top_n", {"kind": "Datastore", "metric": "capacity",
                                                                 "request": "상위 5개 데이터스토어 사용률"}))
        self.assertEqual([c[0] for c in calls], ["ops_top_n"])
        # QA M2: ops_top_n with no sentence is left alone until the journal shows such calls.
        del calls[:]
        self.assertIn("상위 5개", call_tool(parent, "ops_top_n", {"kind": "Datastore", "metric": "capacity"}))
        self.assertEqual([c[0] for c in calls], ["ops_top_n"])

    def test_a_vcenter_refusal_falls_back_to_the_operations_tool_asked(self):
        # QA H2: a sentence moved here that vCenter declines must not end as a refusal (or bounce
        # back and forth): the Operations tool the model chose answers, with its own arguments.
        refusals = (
            {"error": "not_available_yet", "redirect": "other_tool", "other_tool": "ops_query",
             "note": "call ops_query with the user's sentence unchanged"},
            {"error": "no_match", "detail": "nothing matched"},
            {"error": "unverified_name", "detail": "no name field"},
            {"redirect": "other_tool", "other_tool": "ops_query"},
        )
        for answer in refusals:
            with self.subTest(answer=answer):
                parent, calls, notes = self._gateway(answer)
                text = call_tool(parent, "ops_top_n", {"kind": "Datastore", "metric": "capacity",
                                                       "request": "데이터스토어 목록이랑 용량 보여줘"})
                self.assertIn("상위 5개", text)
                self.assertEqual(calls, [("vcenter", "데이터스토어 목록이랑 용량 보여줘", ""),
                                         ("ops_top_n", "데이터스토어 목록이랑 용량 보여줘", "Datastore")])
                self.assertTrue(any("returned" in n and "ops_top_n" in n for n in notes), notes)
                del calls[:]
                self.assertIn("OPS ANSWER", call_tool(parent, "ops_query", {"request": "데이터스토어 여유 공간"}))
                self.assertEqual([c[0] for c in calls], ["vcenter", "ops_query"])

    def test_other_hand_offs_keep_a_refusal_they_get(self):
        # The fall-back is for six routes only; other hand-offs answer with what their target said.
        # "kb symptom" joined on 2026-11-09 (#393): an alarm name no document knows goes back to the alert answer.
        # "alert setup how-to" on 2026-11-20 (#659 G-07, R760-4): a refused "알림 설정 방법" is logs_query's answer as on main.
        # "eos other releases" on 2026-11-21 (#768 G-50): a refusal of the chip the gateway asked is no answer to the user's
        # sentence, so the tool the model chose answers that sentence as before.
        # "chip of a document answer" on 2026-11-23 (#766 L-14, R782r3-4): a document chip asked of logs_query that its
        # product declines is logs_query's answer as on main.
        # "avi service check" on 2026-12-06 (#931 review R931-1): Avi's "no such service" or "not mine" for a VIP sentence
        # sent from another tool is no answer to it, so the tool the model chose answers (only where avi_query is mounted).
        from brcm_mcp import handover
        self.assertEqual(handover.FALL_BACK_ON_REFUSAL, ("datastore space", "capacity", "kb symptom", "alert setup how-to",
                                                         "eos other releases", "chip of a document answer", "avi service check"))

class TestShowcaseF4ChangeHistory(unittest.TestCase):
    """Showcase F4 Q4 (159, 10-23 02:14): "esx08 vMotion 네트워크 설정 바뀐 기록 보여줘" is a question for
    the audit lines Logs holds (vCenter's tasks arrive under the host's name); vcenter_query sent
    "이력" to Operations, and Operations has no configuration history."""
    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "ops_top_n", "ops_get_metric", "logs_query",
               "logs_incident", "logs_correlate"}

    def route(self, src, q, name="esx08"):
        from brcm_mcp.handover import pre_route
        return pre_route(src, q, {"request": q, "name": name}, None, self.MOUNTED)

    def test_a_network_change_history_goes_to_logs_with_the_name(self):
        for q in ("esx08 서브넷 바뀐 이력 보여줘", "esx08 vMotion 네트워크 설정 바뀐 기록 보여줘",
                  "esx08 최근 1시간 vmk 설정 변경 기록", "esx08 vmk IP 누가 바꿨어?"):
            for src in ("vcenter_query", "ops_query", "ops_top_n", "ops_get_metric"):
                with self.subTest(q=q, src=src):
                    self.assertEqual(self.route(src, q), [("logs_query", "config change")])
            with self.subTest(q=q, src="logs_query"):
                self.assertEqual(self.route("logs_query", q), [])
        from brcm_mcp.handover import _DROP_NAME
        self.assertNotIn("config change", _DROP_NAME)

    def test_metric_history_state_and_how_to_stay(self):
        self.assertEqual(self.route("ops_query", "esx08 CPU 사용률 이력"), [])
        self.assertEqual(self.route("ops_query", "데이터스토어 용량 추이", ""), [])
        self.assertEqual(self.route("vcenter_query", "esx08 vmk 서브넷 보여줘"), [])      # F4 Q3
        for src in ("vcenter_query", "ops_query"):
            for q in ("vMotion 설정 방법", "esx08 vmk 서브넷 변경 방법", "esx08 vMotion IP 변경해줘"):
                with self.subTest(q=q, src=src):
                    self.assertNotIn("config change", str(self.route(src, q)))


class TestChangeHistoryRule(unittest.TestCase):
    """QA on 18127e1 (H3/M1-M3): the gateway's hand-off and the logs topic read a change-history
    question by one rule, kept as two copies (no new cross-package import before the show)."""
    MOUNTED = TestShowcaseF4ChangeHistory.MOUNTED
    YES = ("esx08 서브넷 바뀐 이력 보여줘", "esx08 vMotion 네트워크 설정 바뀐 기록 보여줘",
           "esx08 최근 1시간 vmk 설정 변경 기록", "esx08 vmk IP 누가 바꿨어?", "esx08 vmk IP 수정 기록",
           "esx08 서브넷 바뀌었어?", "네트워크 설정 바뀐 거 있어?", "esx08 MTU 변경 내역", "esx08 업링크 언제 바뀌었어?",
           "esx08 포트그룹 변경 이력", "who changed vmk1", "who changed vmk1 on esx08", "esx08 vmk1 change history",
           "show vmk ip change history for esx08", "when was the vMotion network changed on esx08",
           # Re-QA M1 / L3 on 541f439.
           "esx08 vMotion 설정 바뀐 기록", "esx08 네트워크 변경 이력", "esx08 서브넷 바뀌었어",
           "esx08 네트워크 설정 변경된 거 있어", "esx08 vmk 변경한 사용자", "esx08 vmk 바꾼 사람",
           "esx08 vmk 변경 작업자", "esx08 vmk 바뀐 기록 확인할 수 있어?", "esx08 vmk 어떻게 바뀌었는지 기록 보여줘",
           "esx08 vmk 기본 게이트웨이 변경 이력", "esx08 VM Network 포트 그룹 변경 이력")
    NO = ("esx08 vmk MTU 9000으로 변경", "esx08 vmk IP 변경 가능해?", "변경 시 주의사항", "vMotion 네트워크 변경 시 영향",
          "네트워크 사용량 변경 추이", "최근 변경된 VM 의 IP 목록", "esx08 vmk 서브넷 보여줘", "esx08 CPU 사용률 이력",
          # QA #66 E5e: the logs topic must not read these as changes either (test below).
          "vmk MTU 변경 시 주의사항", "esx08 vmk 네트워크 변경 영향", "vMotion 네트워크 MTU 변경 영향 알려줘",
          "vMotion 설정 방법", "esx08 vmk 서브넷 변경 방법", "esx08 vMotion IP 변경해줘", "esx08 서브넷 변경",
          "T1 게이트웨이 IP 변경 이력", "NSX 세그먼트 서브넷 변경 이력", "sc-mig01 VM IP 바뀐 기록",
          "esx08 vmk MTU 변경 후 vMotion 실패 원인", "데이터스토어 용량 추이",
          # Re-QA L1 / L3: appliances, an alarm, an ability question.
          "vCenter 네트워크 설정 변경 이력", "SDDC Manager IP 변경 이력", "NSX Manager 네트워크 변경 기록",
          "VCSA 어플라이언스 IP 바뀐 기록", "esx08 vmk 변경 알람 기록", "esx08 vmk IP 변경할 수 있어?",
          "esx08 vmk MTU 바꿔줘", "esx08 네트워크 사용량 바뀐 기록")

    def route(self, src, q):
        from brcm_mcp.handover import pre_route
        return pre_route(src, q, {"request": q, "name": "esx08" if "esx08" in q else ""}, None, self.MOUNTED)

    def test_the_gateway_and_the_logs_topic_agree(self):
        from brcm_mcp.handover import asks_config_change_log
        from logs_mcp.service import asks_change_history, topic_terms
        for q in self.YES + self.NO:
            with self.subTest(q=q):
                self.assertEqual(asks_config_change_log(q), asks_change_history(q))
                self.assertEqual(asks_config_change_log(q), q in self.YES)
        for q in self.YES:
            with self.subTest(q=q):
                self.assertEqual(topic_terms(q)[0], "네트워크 구성 변경")

    def test_the_two_copies_are_the_same_regexes(self):
        # Re-QA L5: the copies are kept by hand; this is what keeps them equal.
        from brcm_mcp import handover
        from logs_mcp import service
        for name in ("_CH_TARGET", "_CH_CHANGE", "_CH_HISTORY", "_CH_ASKED", "_CH_NOT"):
            with self.subTest(name=name):
                self.assertEqual(getattr(handover, name).pattern, getattr(service, name).pattern)
                self.assertEqual(getattr(handover, name).flags, getattr(service, name).flags)

    def test_hand_off_from_vcenter_and_operations_only(self):
        for q in self.YES:
            for src in ("vcenter_query", "ops_query", "ops_top_n"):
                with self.subTest(q=q, src=src):
                    self.assertEqual(self.route(src, q), [("logs_query", "config change")])
            with self.subTest(q=q, src="nsx_query"):
                self.assertNotIn("config change", str(self.route("nsx_query", q)))        # M3
        for q in self.NO:
            for src in ("vcenter_query", "ops_query", "nsx_query"):
                with self.subTest(q=q, src=src):
                    self.assertNotIn("config change", str(self.route(src, q)))
        # M1: a cause question keeps logs_incident's cause analysis.
        self.assertEqual(self.route("vcenter_query", "esx08 vmk MTU 변경 후 vMotion 실패 원인"),
                         [("logs_incident", "cause")])


class TestAFailedAnswerEndsTheKbFollowup(unittest.TestCase):
    """QA L1 / #66 E5a: a failed answer (vim_request_failed) between the logs answer and a bare
    "해결 방법" left the gateway's last_kb in place, and the fix question opened the KB of two answers
    earlier. A failed answer is the last answer too: nothing to follow up on."""

    def test_the_memory_is_cleared_by_a_failed_answer(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        calls = []
        vc, logs = FastMCP("vc"), FastMCP("logs")
        last_kb = TestShowcaseF3KbFollowup.LAST_KB

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter", request))
            if request.startswith("KB "):
                return {"ok": True, "source": "kb", "headline": "KB 326186 · Resolution", "note": "Docs."}
            return {"error": "vim_request_failed", "detail": "timeout",
                    "suggested_reply": "vCenter 조회 실패(vim_request_failed)."}

        @logs.tool(name="logs_query")
        async def logs_query(request: str, name: str = ""):
            calls.append(("logs", request))
            return {"status": "ok", "ok": True, "reply": "vCenter SSO 로그인 실패 | WARNING | 14",
                    "kb_followup": last_kb}

        @logs.tool(name="logs_incident")
        async def logs_incident(request: str, name: str = ""):
            calls.append(("incident", request))
            return {"status": "ok", "ok": True, "reply": "incident"}

        parent = FastMCP("brcm")
        for m in (vc, logs):
            parent.mount(m)
        parent.add_middleware(make_middleware({"vcenter_query", "logs_query"}))
        call_tool(parent, "logs_query", {"request": "최근 10분 vCenter 에서 로그인 실패한 기록 찾아줘"})
        # Without anything between, the bare follow-up opens the KB (unchanged).
        del calls[:]
        self.assertIn("KB 326186", call_tool(parent, "logs_incident", {"request": "해결 방법"}))
        call_tool(parent, "logs_query", {"request": "최근 10분 vCenter 에서 로그인 실패한 기록 찾아줘"})
        self.assertIn("vim_request_failed", call_tool(parent, "vcenter_query", {"request": "esx08 상태 보여줘"}))
        del calls[:]
        call_tool(parent, "logs_incident", {"request": "해결 방법"})
        self.assertEqual(calls, [("incident", "해결 방법")])


class TestLogsNameFromTheQuestion(unittest.TestCase):
    """159 F2 rehearsal (10-23 00:20 KST): after a datastore table, "sc-nfs01 최근 10분 로그에 오류
    있어?" was called as logs_query(name="sc-nfs01-ds") -- the model took the datastore name from the
    table above -- and Logs answered esx11's lines (the host the datastore is mounted on) instead of
    the NFS server VM sc-nfs01's syslog."""

    Q2 = "sc-nfs01 최근 10분 로그에 오류 있어?"

    def test_a_name_that_extends_a_name_in_the_question_is_the_questions(self):
        from brcm_mcp.handover import name_from_question
        self.assertEqual(name_from_question(self.Q2, "sc-nfs01-ds"), "sc-nfs01")
        self.assertEqual(name_from_question("SC-NFS01 로그", "sc-nfs01-ds"), "SC-NFS01")
        # 3rd QA M3: a Korean particle glued to the name is not part of it.
        self.assertEqual(name_from_question("sc-nfs01에서 최근 10분 로그에 오류 있어?", "sc-nfs01-ds"), "sc-nfs01")
        self.assertEqual(name_from_question("sc-nfs01의 오류 로그", "sc-nfs01-ds"), "sc-nfs01")
        self.assertEqual(name_from_question("sc-nfs01으로 들어온 로그", "sc-nfs01-datastore"), "sc-nfs01")

    def test_a_name_that_is_a_piece_inside_a_longer_name_in_the_question_is_that_name(self):
        # 159 40-question run (2026-10-29): the model sent name="esx09" for the VM 261018-esx09-vcf911-esx-04a
        # and Operations drew the host's heatmap; vCenter's picture needs the VM's whole name too.
        from brcm_mcp.handover import name_from_question, _sentence_name
        vm = "261018-esx09-vcf911-esx-04a"
        self.assertEqual(name_from_question(f"{vm} CPU 히트맵 html 로", "esx09"), vm)
        self.assertEqual(name_from_question(f"{vm} 네트워크 연결 구성 그려줘", "esx09"), vm)
        self.assertEqual(name_from_question(f"{vm}의 토폴로지", "esx-04a"), vm)
        self.assertEqual(_sentence_name(f"{vm} VM의 토폴로지 보여줘"), vm)            # digit-leading names are names
        self.assertEqual(_sentence_name("2026-10-29 버전 9.1.1.0 보여줘"), "")       # a date or a version is not
        # QA round 2 F2: a decimal with a unit is not a name -- "1.5TB" took the datastore list off vCenter.
        from brcm_mcp.handover import pre_route, sentence_names
        self.assertEqual(sentence_names("데이터스토어 중 여유가 1.5TB 넘는 것"), [])
        self.assertEqual(sentence_names("메모리 2.5GB 넘는 VM 중 bvx-testvm01 원인 분석"), ["bvx-testvm01"])
        self.assertEqual(pre_route("ops_query", "데이터스토어 중 여유가 1.5TB 넘는 것", {}, None,
                                   {"vcenter_query", "ops_query", "logs_query"}), [("vcenter_query", "datastore space")])
        # An FQDN whose first label is the name keeps the short name; a whole-token match is left alone.
        self.assertIsNone(name_from_question("esx09.rainbow.lab 알람 보여줘", "esx09"))
        self.assertIsNone(name_from_question("esx09 네트워크 구성", "esx09"))
        self.assertIsNone(name_from_question("esx09-datastore-bay8 와 esx09-datastore-bay9 비교", "esx09"))   # two candidates

    def test_other_names_are_left_alone(self):
        from brcm_mcp.handover import name_from_question
        for q, name in (("sc-nfs01-ds 로그", "sc-nfs01-ds"),          # the name is in the question
                        ("그 호스트 로그 보여줘", "esx11.rainbow.lab"),  # no name in the question
                        ("최근 10분 오류 로그", "sc-nfs01-ds"),
                        # FQDN for a short host name: the same host, and Logs matches either.
                        ("esx11 로그", "esx11.rainbow.lab"),
                        ("esx1 로그", "esx11"),                         # a prefix without a separator
                        ("sc-nfs01 로그", "sc-nfs02-ds"),               # not a prefix
                        ("sc-nfs01 로그", ""),
                        (self.Q2, None),
                        # 3rd QA M3: only a kind suffix (-ds, -pg ...) is the model's table name; a longer
                        # name is another object (ks-vcs9-mgmt is the vCenter itself, web_01_db a VM)...
                        ("ks-vcs9 로그", "ks-vcs9-mgmt"), ("web_01 오류 로그", "web_01_db"),
                        # ... and a sentence that names the kind asks for that object.
                        ("ks-mgmt 클러스터 로그 비교", "ks-mgmt-cl01"),
                        ("sc-nfs01 데이터스토어 로그 보여줘", "sc-nfs01-ds"),
                        ("sc-nfs01 datastore 로그", "sc-nfs01-ds"), ("web01 포트그룹 로그", "web01-pg")):
            with self.subTest(q=q, name=name):
                self.assertIsNone(name_from_question(q, name))

    def test_a_name_cut_short_by_the_model_in_a_second_call_is_put_back_from_the_first(self):
        """159 11-04 17:57 (#234): logs_incident("esx08-xcc 인증서 만료 로그 보여줘", name="esx08") and 0.4 s later
        logs_query("esx08 인증서 만료 로그 보여줘", name="esx08"): the second sentence had lost "-xcc"."""
        from brcm_mcp.handover import name_from_recent, RECENT_WINDOW_S
        first, second = "esx08-xcc 인증서 만료 로그 보여줘", "esx08 인증서 만료 로그 보여줘"
        self.assertEqual(name_from_recent(second, "esx08", [(100.0, first)], 100.4), "esx08-xcc")
        self.assertEqual(name_from_recent("esx08에서 인증서 만료 로그 보여줘", "esx08", [(100.0, first)], 100.4), None)  # sentence differs
        for why, args in (
                ("too late", (second, "esx08", [(100.0, first)], 100.0 + RECENT_WINDOW_S + 1)),
                ("another question", ("esx08 CPU 보여줘", "esx08", [(100.0, first)], 100.4)),
                ("the sentence has the longer name already", (first, "esx08", [(100.0, first)], 100.4)),
                ("the name is not in the sentence", ("인증서 만료 로그 보여줘", "esx08", [(100.0, first)], 100.4)),
                ("an FQDN of the same host", (second, "esx08", [(100.0, "esx08.rainbow.lab 인증서 만료 로그 보여줘")], 100.4)),
                ("a longer name that does not start with it", (second, "esx08", [(100.0, "ks-esx08-xcc 인증서 만료 로그 보여줘")], 100.4)),
                ("nothing before", (second, "esx08", [], 100.4)),
                ("no name", (second, "", [(100.0, first)], 100.4))):
            with self.subTest(why):
                self.assertIsNone(name_from_recent(*args))

    def test_the_middleware_gives_the_second_call_the_name_the_first_call_had(self):
        from fastmcp import FastMCP
        from typing import Any, Dict
        from unittest import mock
        from brcm_mcp import handover
        calls = []
        logs = FastMCP("logs")

        @logs.tool(name="logs_query")
        async def logs_query(request: str, name: str = "") -> Dict[str, Any]:
            calls.append(("logs_query", request, name))
            return {"status": "ok", "ok": True, "reply": f"logs of {name}"}

        @logs.tool(name="logs_incident")
        async def logs_incident(request: str, name: str = "", alert: str = "") -> Dict[str, Any]:
            calls.append(("logs_incident", request, name))
            return {"status": "ok", "ok": True, "reply": f"incident of {name}"}

        parent = FastMCP("brcm")
        parent.mount(logs)
        parent.add_middleware(handover.make_middleware({"logs_query"}))
        clock = [1000.0]
        with mock.patch.object(handover.time, "monotonic", lambda: clock[0]):
            call_tool(parent, "logs_incident", {"name": "esx08", "request": "esx08-xcc 인증서 만료 로그 보여줘"})
            clock[0] += 0.4
            self.assertIn("logs of esx08-xcc", call_tool(parent, "logs_query", {"name": "esx08", "request": "esx08 인증서 만료 로그 보여줘"}))
            # Another question a minute later is its own: the name stays.
            clock[0] += 60
            self.assertIn("logs of esx08", call_tool(parent, "logs_query", {"name": "esx08", "request": "esx08 인증서 만료 로그 보여줘"}))
        self.assertEqual([c[2] for c in calls if c[0] == "logs_query"], ["esx08-xcc", "esx08"])

    def test_the_middleware_passes_the_questions_name_to_every_tool(self):
        from fastmcp import FastMCP
        from typing import Any, Dict
        from brcm_mcp import flow
        from brcm_mcp.handover import make_middleware
        calls, notes = [], []
        logs, vc = FastMCP("logs"), FastMCP("vc")

        @logs.tool(name="logs_query")
        async def logs_query(request: str, name: str = "") -> Dict[str, Any]:
            calls.append(("logs_query", request, name))
            return {"status": "ok", "ok": True, "reply": f"logs of {name}"}

        @logs.tool(name="logs_incident")
        async def logs_incident(request: str, name: str = "", alert: str = "") -> Dict[str, Any]:
            calls.append(("logs_incident", request, name))
            return {"status": "ok", "ok": True, "reply": f"incident of {name}"}

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter_query", request, name))
            return {"ok": True, "headline": name}

        parent = FastMCP("brcm")
        for m in (logs, vc):
            parent.mount(m)
        saved = flow.note_route
        flow.note_route = notes.append
        try:
            parent.add_middleware(make_middleware({"logs_query", "vcenter_query"}))
        finally:
            flow.note_route = saved
        self.assertIn("logs of sc-nfs01", call_tool(parent, "logs_query",
                                                    {"name": "sc-nfs01-ds", "request": "Q2 " + self.Q2}))
        self.assertEqual(calls, [("logs_query", self.Q2, "sc-nfs01")])
        self.assertTrue(any("name from the question" in n and "sc-nfs01-ds" in n for n in notes), notes)
        del calls[:], notes[:]
        call_tool(parent, "logs_incident", {"name": "sc-nfs01-ds", "request": "sc-nfs01 오류 원인"})
        self.assertEqual(calls[-1][2], "sc-nfs01")
        # Unchanged: the name is in the question, an FQDN for its short name.
        del calls[:], notes[:]
        call_tool(parent, "logs_query", {"name": "sc-nfs01-ds", "request": "sc-nfs01-ds 로그"})
        call_tool(parent, "logs_query", {"name": "esx11.rainbow.lab", "request": "esx11 로그"})
        self.assertEqual([c[2] for c in calls], ["sc-nfs01-ds", "esx11.rainbow.lab"])
        self.assertFalse(any("name from the question" in n for n in notes), notes)
        # Since 10-29 every tool, not Logs alone: vCenter got name="esx09" for the VM 261018-esx09-vcf911-esx-04a.
        del calls[:], notes[:]
        call_tool(parent, "vcenter_query", {"name": "sc-nfs01-ds", "request": "sc-nfs01 상태"})
        call_tool(parent, "vcenter_query", {"name": "esx09", "request": "261018-esx09-vcf911-esx-04a 네트워크 연결 구성 그려줘"})
        self.assertEqual([c[2] for c in calls], ["sc-nfs01", "261018-esx09-vcf911-esx-04a"])


# The first update onto a VM runs the update.sh it had before, which does not
# install vcf-logs-mcp yet; failing here rolled the VM back every time and
# the new update.sh that installs it never ran (2026-10-15). The next update
# installs the package and these run.
@unittest.skipUnless(_logs_installed(), "vcf-logs-mcp not installed yet (first update after it was added)")
class TestLogsBackend(EnvCase):
    """VCF Operations for Logs joins with LOGS_HOST=auto and the Operations account."""

    def test_logs_tools_join_the_endpoint_with_unique_names(self):
        os.environ["LOGS_HOST"] = "auto"
        os.environ["MCP_LEAN_TOOLS"] = "true"
        from brcm_mcp.server import build_all, compose
        backends = build_all()
        self.assertIn("logs", [b.spec.name for b in backends])
        names = tool_names(compose(backends))
        for t in ("logs_query", "logs_incident", "logs_correlate"):
            self.assertIn(t, names)
        self.assertEqual(len(names), len(set(names)))

    def test_without_operations_logs_is_left_out_not_fatal(self):
        os.environ["LOGS_HOST"] = "auto"
        for k in ("OPS_HOST", "API_HOST"):
            os.environ.pop(k, None)
        os.environ["BRCM_BACKENDS"] = "vcenter,logs"
        from brcm_mcp.server import build_all
        self.assertEqual([b.spec.name for b in build_all()], ["vcenter"])

    def test_a_vcenter_log_question_is_handed_to_logs(self):
        from brcm_mcp.handover import owner_tool
        self.assertEqual(owner_tool("VCF Operations for Logs"), "logs_query")
        self.assertIsNone(owner_tool("SDDC Manager(Precheck 결과)와 Operations for Logs(로그)"))


class TestEnvParserCopies(unittest.TestCase):
    """logs_mcp.envfile carries a copy of parse_env_value (servers/ must not
    import the gateway); the two must read every value alike."""

    @unittest.skipUnless(_logs_installed(), "logs_mcp not installed")
    def test_the_copies_agree(self):
        from brcm_mcp.server import parse_env_value
        from logs_mcp.envfile import parse_env_value as logs_copy
        for raw in ['abc', ' spaced ', "'single $x'", '"it\'s \\$x"', 'a=b=c', '"a\\"b"',
                    'DOM\\user', '"#hash"', "''", 'C:\\path', '"mixed\'"\'q\'']:
            with self.subTest(raw=raw):
                self.assertEqual(logs_copy(raw), parse_env_value(raw))



class TestSharedCopies(unittest.TestCase):
    """Copies kept in two products on purpose, each loaded under its own package."""

    def test_the_vcenter_and_nsx_knowledge_bases_stay_one_file(self):
        # Same 5,300-line module in both servers; a fix made in one (the F601
        # duplicate keys, the shared index) was easy to miss in the other
        # (structure review 2026-10-16). Only the env prefix, logger and tool
        # name differ.
        def normalized(product, package, prefix, tool):
            path = os.path.join(ROOT, "servers", product, "src", package, "kb.py")
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            return (text.replace(f"{prefix}_KB_", "X_KB_")
                    .replace(f'"{package}.kb"', '"x.kb"')
                    .replace(f"{tool}_server_info", "x_server_info"))
        self.assertEqual(normalized("vcenter-mcp", "vcenter_mcp", "VC", "vcenter"),
                         normalized("nsx-mcp", "nsx_mcp", "NSX", "nsx"))

    def test_the_vcenter_and_nsx_disk_stores_stay_one_file(self):
        # The knowledge base's disk store (#48 R2) sits next to kb.py in both servers, as kb.py does; only the
        # package name differs (admin on #48, 11-13: a twin goes into this test from its first PR).
        def normalized(product, package):
            path = os.path.join(ROOT, "servers", product, "src", package, "kb_store.py")
            with open(path, encoding="utf-8") as handle:
                return handle.read().replace(package, "x")
        self.assertEqual(normalized("vcenter-mcp", "vcenter_mcp"), normalized("nsx-mcp", "nsx_mcp"))

    def test_the_main_block_is_last_so_every_test_class_runs_as_a_script(self):
        # Review round 2: TestSharedCopies sat below unittest.main(), so
        # `python test_gateway.py` exited before defining it and never ran it.
        import ast
        with open(os.path.abspath(__file__), encoding="utf-8") as handle:
            body = ast.parse(handle.read()).body
        last = body[-1]
        self.assertIsInstance(last, ast.If)
        self.assertIn("__main__", ast.unparse(last.test))
        self.assertFalse(any(isinstance(n, ast.If) and "__main__" in ast.unparse(n.test) for n in body[:-1]))


class TestCrossCheck(unittest.TestCase):
    """brcm-setup crosscheck: the tools' numbers against the APIs, read the plain way (2026-10-17)."""

    def run_vks(self, replies, pods_ready="1.0"):
        from brcm_mcp import crosscheck as cc

        def obj(i, name, kind, adapter="SupervisorAdapter", gone=False):
            return {"identifier": i, "resourceKey": {"name": name, "resourceKindKey": kind, "adapterKindKey": adapter},
                    "resourceStatusStates": [{"resourceState": "NOT_EXISTING" if gone else "STARTED"}]}
        objs = {"KubernetesPod": [obj("p1", "a", "KubernetesPod"), obj("p2", "b", "KubernetesPod"),
                                  obj("p3", "old", "KubernetesPod", gone=True)],
                "SupervisorCluster": [obj("s", "ks-sup01", "SupervisorCluster")],
                "KubernetesNode": [obj("n1", "esx10", "KubernetesNode")],
                "GuestCluster": [obj("g1", "pais-c0965260", "GuestCluster")],
                "TKGSupervisorService": [obj("t", "tkg.vsphere.vmware.com", "TKGSupervisorService")],
                "GenericSupervisorService": [obj("h", "harbor.tanzu.vmware.com", "GenericSupervisorService")]}
        props = {"Summary|Status": {"p1": "Running", "p2": "Running", "t": "ReconcileSucceeded", "h": "ReconcileFailed"},
                 "Summary|Ready": {"p1": "1.0", "p2": pods_ready}, "Status|Status": {"n1": "true"}}

        class FakeOps(cc.Ops):
            def __init__(self):
                pass

            async def get(self, path, **params):
                if path == "/api/resources":
                    return {"resourceList": objs.get(params.get("resourceKind"), [])}
                return {}

            async def post(self, path, body):
                if path.endswith("/properties/latest/query"):
                    key = body["propertyKeys"][0]
                    vals = props.get(key, {})
                    return {"values": [{"resourceId": i, "property-contents": {"property-content": [
                        {"statKey": key, "values": [vals[i]]}]}} for i in body["resourceIds"] if i in vals]}
                if path.endswith("/stats/latest/query"):
                    return {"values": [{"resourceId": "s", "stat-list": {"stat": [{"data": [139.0]}]}}]}
                return {"alerts": []}

        class FakeMcp:
            def ask(self, tool, request, name=""):
                return {"reply": replies.get(request, "")}
        lines = []
        rep = cc.Report(out=lines.append)
        asyncio.run(cc.vks_checks(FakeOps(), FakeMcp(), rep))
        return rep, "\n".join(lines)

    REPLIES = {"실행 안 되는 파드 있어?": "Supervisor 파드(pods) 2개(...), 실행 중이 아니거나 Ready 아님(not Running or not Ready) 0개.",
               "Supervisor 노드 상태": "Supervisor 노드(nodes) 1개, Ready 아님 0개.",
               "VKS 클러스터 상태 알려줘": "... VKS 클러스터(VKS clusters) 1개.\n\n| pais-c0965260 |",
               "Supervisor 서비스 상태": "Supervisor 서비스(services) 2개(...). 준비 안 됨으로 보이는 것(not reconciled): "
                                         "harbor.tanzu.vmware.com(ReconcileFailed)\n\n| x |",
               "Supervisor 네임스페이스 목록": "Supervisor 안의 Kubernetes 네임스페이스(namespaces, vmware-system-*·svc-* 포함) 0개",
               "vSphere 네임스페이스 목록": "vSphere 네임스페이스(VMWARE NamespaceV2) 0개.",
               "VKS PVC 사용률": "Kubernetes PVC 0개, Bound 아님 0개",
               "Deployment 상태 보여줘": "Supervisor 워크로드(Deployment) 0개",
               "VKS 알림 있어?": "VKS·Supervisor 활성 알림(active alerts; SupervisorAdapter 객체와 vCenter 의 Pod·네임스페이스·Supervisor) 0건."}

    def test_numbers_that_match_the_api_pass(self):
        rep, out = self.run_vks(self.REPLIES)
        self.assertEqual(rep.fails, 0, out)
        self.assertIn("PASS  pods existing (KubernetesPod not NOT_EXISTING): API=2  tool=2", out)
        self.assertIn("INFO  pods Supervisor Summary|PodCount: 139", out)

    def test_a_number_the_api_does_not_back_fails_with_both_values(self):
        rep, out = self.run_vks(self.REPLIES, pods_ready="0.0")      # API: one pod not Ready, tool said 0
        self.assertEqual(rep.fails, 1, out)
        self.assertIn("FAIL  pods not Running or not Ready: API=1  tool=0", out)

    def test_every_regex_reads_a_number_from_the_real_vks_reply(self):
        # BACKLOG #81: the replies above are hand-written; run the real vks.answer (ops tests' lab-shaped
        # fixtures) through the same regexes, so a wording change in vks.py fails here, not on the lab.
        import importlib
        import os
        ops_tests = os.path.join(os.path.dirname(__file__), "..", "..", "servers", "vcf-ops-mcp", "tests")
        ops_src = os.path.join(ops_tests, "..", "src")
        saved = list(sys.path)
        sys.path[:0] = [os.path.abspath(ops_tests), os.path.abspath(ops_src)]
        try:
            tv = importlib.import_module("test_vks")
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"ops tests not importable: {exc}")
        finally:
            sys.path[:] = saved
        from brcm_mcp import crosscheck as cc
        for key, (question, rx) in cc.REPLY_NUMBERS.items():
            with self.subTest(key=key):
                reply = tv.ask(tv.service(), question)["reply"]
                self.assertIsNotNone(cc.number(rx, reply), f"{key}: {rx!r} not in {reply[:300]!r}")

    def test_a_reply_without_the_number_fails(self):
        replies = dict(self.REPLIES, **{"Supervisor 노드 상태": "조회 실패"})
        rep, out = self.run_vks(replies)
        self.assertIn("FAIL  Supervisor nodes: API=1  tool=None", out)


class TestOpsProbe(unittest.TestCase):
    """brcm-setup ops-probe: what Operations holds for VKS, read only (2026-10-16)."""

    def fake_ops(self, calls):
        import httpx

        def handler(request):
            calls.append((request.method, request.url.path, str(request.url.query, "utf-8")))
            path = request.url.path.replace("/suite-api", "")
            if request.method == "POST" and path == "/api/auth/token/acquire":
                return httpx.Response(200, json={"token": "t0k"})
            if request.method != "GET":
                return httpx.Response(405)
            if path == "/api/adapterkinds":
                return httpx.Response(200, json={"adapter-kind": [
                    {"key": "VMWARE", "name": "vCenter"}, {"key": "KubernetesAdapter", "name": "Kubernetes"},
                    {"key": "Container", "name": "Container"}]})
            if path == "/api/adapterkinds/Container/resourcekinds":
                return httpx.Response(200, json={"resource-kind": [
                    {"key": "ContainerAdapterInstance", "name": "Container Adapter Instance"}]})
            if path == "/api/alerts":
                return httpx.Response(200, json={"alerts": [
                    {"alertDefinitionName": "Pod Restart Count high", "alertLevel": "WARNING"}]})
            if path == "/api/adapterkinds/VMWARE/resourcekinds":
                return httpx.Response(200, json={"resource-kind": [
                    {"key": "HostSystem", "name": "Host System"}, {"key": "KubernetesNode", "name": "Supervisor node"}]})
            if path == "/api/adapterkinds/KubernetesAdapter/resourcekinds":
                return httpx.Response(500)           # one failed read must not end the probe
            if path.endswith("/statkeys"):
                return httpx.Response(200, json={"resourceTypeAttributes": [{"key": "cpu|usage_average"}]})
            if path.endswith("/resourcekinds/KubernetesNode/properties"):
                return httpx.Response(200, json={"resourceTypeAttributes": [{"key": "summary|version"}]})
            if path == "/api/resources":
                kinds = request.url.params.get_list("resourceKind")
                rows = [{"identifier": "n1", "resourceKey": {"name": "ks-sup-node1", "adapterKindKey": "VMWARE",
                                                              "resourceKindKey": kinds[0] if kinds else "?"}}]
                return httpx.Response(200, json={"resourceList": rows, "pageInfo": {"totalCount": 2 * len(kinds)}})
            if path.endswith("/properties"):
                return httpx.Response(200, json={"property": [{"name": "summary|version", "value": "1.30"},
                                                              {"name": "config|adminPassword", "value": "hunter2"}]})
            if path.endswith("/stats/latest"):
                return httpx.Response(200, json={"values": [{"stat-list": {"stat": [
                    {"statKey": {"key": "cpu|usage_average"}, "data": [12.5]}]}}]})
            if "/relationships/" in path:
                return httpx.Response(200, json={"resourceList": [
                    {"resourceKey": {"name": "esx08", "adapterKindKey": "VMWARE", "resourceKindKey": "HostSystem"}}]})
            if path == "/api/alertdefinitions":
                return httpx.Response(200, json={"alertDefinitions": [
                    {"name": "Supervisor node is down", "resourceKindKey": "KubernetesNode",
                     "states": [{"severity": "CRITICAL"}]}]})
            return httpx.Response(404)
        return httpx.MockTransport(handler)

    def run_probe(self, **kw):
        from brcm_mcp.fleet import FleetConfig, OpsTree
        from brcm_mcp.opsprobe import Probe
        calls, lines = [], []
        cfg = FleetConfig(ops_host="ops.lab", ops_user="admin", ops_password="pw")
        tree = OpsTree(cfg, transport=self.fake_ops(calls))

        async def go():
            try:
                return await Probe(tree, out=lines.append, **kw).run()
            finally:
                await tree.aclose()
        rc = asyncio.run(go())
        return rc, "\n".join(lines), calls

    def test_the_probe_only_reads_after_signing_in(self):
        rc, _, calls = self.run_probe()
        self.assertEqual(rc, 0)
        posts = [c for c in calls if c[0] != "GET"]
        self.assertEqual([c[1] for c in posts], ["/suite-api/api/auth/token/acquire"])

    def test_kubernetes_kinds_are_listed_with_counts_metrics_and_relations(self):
        _, out, _ = self.run_probe()
        self.assertIn("VMWARE / KubernetesNode (Supervisor node): 2 objects, 1 metrics, 1 properties", out)
        self.assertNotIn("VMWARE / HostSystem", out)            # not Kubernetes-looking
        self.assertIn("parents: VMWARE/HostSystem x1 (esx08)", out)
        self.assertIn("active alerts: Pod Restart Count high [WARNING]", out)
        self.assertIn("latest: cpu|usage_average=12.5", out)
        self.assertIn("Supervisor node is down [KubernetesNode] CRITICAL", out)
        self.assertIn("HTTP 500", out)                           # the failed adapter is said, the rest goes on

    def test_operations_own_container_groups_are_not_taken_for_kubernetes(self):
        # The lab's first run sampled 12 "Container" custom groups and no Supervisor kind.
        _, out, _ = self.run_probe()
        self.assertNotIn("ContainerAdapterInstance", out)
        _, out, _ = self.run_probe(adapter="Container")
        self.assertIn("Container / ContainerAdapterInstance", out)

    def test_a_second_run_can_look_at_one_kind_only(self):
        _, out, _ = self.run_probe(kinds=("HostSystem",))
        self.assertIn("VMWARE / HostSystem", out)
        self.assertNotIn("KubernetesNode (Supervisor node)", out)

    def test_secret_looking_property_values_are_masked(self):
        _, out, _ = self.run_probe()
        self.assertIn("config|adminPassword=****", out)
        self.assertNotIn("hunter2", out)

    def test_the_logs_assumptions_are_checked_with_a_repeated_resource_kind(self):
        _, out, calls = self.run_probe()
        self.assertIn("resourceKind=EdgeNode: 2 objects", out)
        self.assertIn("resourceKind=EdgeNode&resourceKind=TransportNode: 4 objects", out)
        self.assertTrue(any("resourceKind=EdgeNode&resourceKind=TransportNode" in c[2] for c in calls))
        self.assertIn("Datastore 'ks-sup-node1' parents: 1 HostSystem", out)


class TestPhysicalTopology(unittest.TestCase):
    """159, 2026-10-21: "물리 스위치 토폴로지 상태 보여줘" was refused and "물리 토폴로지"
    drew another picture. The vmnic -> switch port answer is vcenter_query's."""

    PHYSICAL = ("물리 토폴로지 보여줘", "물리 스위치 토폴로지 상태 보여줘", "물리 네트워크 구성도",
                "physical topology", "esx08 물리 연결", "esx08 어느 스위치 포트에 연결돼?", "LLDP 이웃 보여줘",
                "CDP 이웃", "esx08.rainbow.lab 물리 토폴로지")
    NOT_PHYSICAL = ("NSX 토폴로지 보여줘", "NSX 물리 토폴로지", "T0-gw01 BGP 이웃 관계", "물리 서버 제조사와 모델",
                    "물리 NIC 트래픽 추이", "LLDP 설정 방법", "VCF 플릿 구성도 그려줘", "esx08 하드웨어 정보",
                    # QA on #50 (H2, M1): documents, alerts, rates, NSX objects stay with the chosen tool.
                    "show lldp neighbors 명령", "물리 스위치 MTU 요구사항", "TEP MTU 물리 스위치 요구사항",
                    "물리 네트워크 요구사항", "물리 네트워크 MTU 몇으로 해야 해", "LLDP 이웃 안 보이면 어떻게 해?",
                    "물리 네트워크 설계 권장", "논리 스위치 토폴로지", "세그먼트 스위치 연결도", "물리 스위치 경고 알림", "물리 네트워크 알림 있어?",
                    "물리 네트워크 대역폭", "physical network throughput", "물리 네트워크 지연", "물리 스위치 포트 지연시간",
                    "esx08 물리 연결 최근 1시간 이벤트", "T0 업링크 물리 연결", "TEP 물리 연결")

    def test_the_gateway_copy_matches_vcenter(self):
        import inspect
        from brcm_mcp import handover
        from vcenter_mcp import physical
        for n in ("_PHYS", "_DRAWISH", "_LDP", "_LDP_SHAPE", "_PORT_LINK", "_NOT_PHYS"):
            with self.subTest(pattern=n):
                self.assertEqual(getattr(physical, n).pattern, getattr(handover, n).pattern)
        self.assertEqual(inspect.getsource(physical.asks_physical_topology),
                         inspect.getsource(handover.asks_physical_topology))

    def test_physical_sentences_asked_of_nsx_or_ops_go_to_vcenter(self):
        from brcm_mcp.handover import pre_route
        mounted = {"vcenter_query", "nsx_query", "ops_query", "logs_correlate"}
        for q in self.PHYSICAL:
            for source in ("nsx_query", "ops_query"):
                with self.subTest(q=q, source=source):
                    self.assertEqual(pre_route(source, q, {}, None, mounted),
                                     [("vcenter_query", "physical topology")])
            with self.subTest(q=q, source="vcenter_query"):
                # Never moved off vCenter to the Operations relationship chart.
                self.assertEqual(pre_route("vcenter_query", q, {}, None, mounted), [])
        for q in self.NOT_PHYSICAL:
            with self.subTest(q=q):
                self.assertNotIn(("vcenter_query", "physical topology"),
                                 pre_route("nsx_query", q, {}, None, mounted))
        # Without vCenter mounted there is nowhere to send it.
        self.assertEqual(pre_route("nsx_query", "물리 토폴로지 보여줘", {}, None, {"nsx_query", "ops_query"}), [])

    # A's re-review of #50 (ad02eb2, item 1): vCenter cannot read a switch's alarms, CPU or state, so the
    # picture would pose as their answer; "X 관계" is Operations' and the fleet/standard/VM-network
    # switch sentences have answers of their own. Each keeps main's route (e993e18).
    MAIN_ROUTES = {"physical switch alarms": [], "show physical network alarms": [], "물리 스위치 CPU": [],
                   "물리 스위치 health": [], "물리 스위치 상태 확인": [], "물리 스위치 장애 확인": [],
                   "물리 네트워크 관계 보여줘": [], "표준 스위치 토폴로지": [], "VM 네트워크 스위치 연결도": [],
                   "물리 인프라 구성도": [("ops_query", "topology")]}

    def test_alarm_state_relation_and_infra_sentences_keep_main_routes(self):
        from brcm_mcp.handover import asks_physical_topology, pre_route
        mounted = {"vcenter_query", "nsx_query", "ops_query", "logs_correlate"}
        for q, want in self.MAIN_ROUTES.items():
            with self.subTest(q=q):
                self.assertFalse(asks_physical_topology(q))
                for source in ("nsx_query", "ops_query", "vcenter_query"):
                    # ops_query never had the fleet diagram moved to itself.
                    expect = [] if source == "ops_query" else want
                    self.assertEqual(pre_route(source, q, {}, None, mounted), expect, source)
        # A connection problem is still the live picture's.
        for q in ("esx08 물리 연결 문제 있어?", "esx08 물리 연결 장애"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ops_query", q, {}, None, mounted),
                                 [("vcenter_query", "physical topology")])


class TestDatastoreQuestionsAskedOfOperations(unittest.TestCase):
    """159 (2026-10-26 18:00): after vCenter's datastore list the model asked ops_query "왜 공간이
    부족해?" (the cluster capacity forecast came back) and "데이터스토어 사용률 80% 이상" (Operations'
    metric path read 80 as GB). Both are vCenter's list now, with the usage line or the VMs on the
    fullest datastore."""

    MOUNTED = {"vcenter_query", "ops_query", "logs_incident", "logs_query", "logs_correlate", "nsx_query"}

    def route(self, src, q, last=None, name=""):
        from brcm_mcp.handover import pre_route
        return pre_route(src, q, {"name": name} if name else {}, last, self.MOUNTED)

    def test_usage_now_moves_to_vcenter_from_operations(self):
        for q in ("데이터스토어 사용률 80% 이상 알려줘", "데이터스토어 사용률 높은 순으로", "데이터스토어 사용률 보여줘",
                  "사용률 90% 넘는 데이터스토어"):
            self.assertEqual(self.route("ops_query", q), [("vcenter_query", "datastore usage now")], q)

    def test_a_trend_a_period_a_ranking_or_a_name_stays_with_operations(self):
        for q in ("데이터스토어 사용률 추이", "최근 7일 데이터스토어 사용률", "데이터스토어 사용률 top 5",
                  "esx09-datastore-bay8 사용률", "데이터스토어 사용률 알림", "VM 사용률 80% 이상"):
            self.assertEqual(self.route("ops_query", q), [], q)

    def test_why_short_of_space_goes_back_to_vcenter_only_after_vcenter(self):
        for src in ("ops_query", "logs_incident"):
            for q in ("왜 공간이 부족해?", "공간 누가 쓰고 있어", "뭐가 공간을 먹고 있어?"):
                self.assertEqual(self.route(src, q, last="vcenter"), [("vcenter_query", "datastore space users")], (src, q))
                self.assertEqual(self.route(src, q, last="ops"), [], (src, q))
                self.assertEqual(self.route(src, q), [], (src, q))
        # Memory, a cluster or a host short of something is not the datastore question.
        for q in ("메모리가 왜 부족해?", "클러스터 용량이 왜 부족해", "용량 제일 많이 쓰는 호스트가 어디야"):
            self.assertEqual(self.route("ops_query", q, last="vcenter"), [], q)



class TestAlertListCarriesTheSentenceName(unittest.TestCase):
    def test_the_host_in_the_sentence_travels_as_the_object(self):
        # QA 11-07 F-2: "esx08 알림 현황" 의 호스트가 전달에서 빠져 Operations 전체 목록이 됐다 -- 문장의 이름이 name 으로.
        import test_incident as TI
        lab = TI.Lab()
        out = lab.ask("logs_query", "esx08 알림 현황")
        self.assertEqual([c for c in lab.calls if c[0] == "ops_query"], [("ops_query", "esx08 알림 현황", "esx08")], lab.calls)
        self.assertTrue(out["reply"].startswith("대상(object) 'esx08' 알람"), out["reply"][:80])

    def test_an_excluded_name_is_not_forwarded_as_the_object(self):
        # A 리뷰(#371): "esx08 말고 알림 현황" 이 esx08 의 알람 1건으로 -- 정반대.
        import test_incident as TI
        for q in ("esx08 말고 알림 현황", "esx08 제외하고 알림 현황", "esx08 빼고 알림 보여줘"):
            with self.subTest(q=q):
                lab = TI.Lab()
                lab.ask("logs_query", q)
                fwd = [c for c in lab.calls if c[0] == "ops_query"]
                self.assertEqual(fwd[0][2], "", fwd)


class TestAnAlarmNameToldAsASymptomGoesToTheDocuments(unittest.TestCase):
    """#393 (159 journal, 2026-11-09). The model sent "TRUSTED_ROOTS 인증서 만료 alarm 이 떠" to ops_query -- the
    instructions say alerts are Operations' -- and the Fleet certificate table came back ("30일 이내 만료 인증서
    없음") for a sentence that asked what the alarm is (KB 326288). "Operations 에 NSX password expired 경고가 계속
    떠" the same way, where KB 448813 says the alert is a false positive and Operations' answer said to fix the
    password. The product's ladder judges the sentence (vcenter_mcp.kb.alert_symptom, A's rung 5', through the guarded
    import backends.vcenter_alert_symptom), so the gateway and vcenter never disagree about it."""

    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"}

    def test_the_two_sentences_from_the_screen(self):
        from brcm_mcp.handover import pre_route
        for src in ("ops_query", "logs_incident", "logs_query"):
            with self.subTest(src=src):
                self.assertEqual(pre_route(src, "TRUSTED_ROOTS 인증서 만료 alarm 이 떠", {}, None, self.MOUNTED),
                                 [("vcenter_query", "kb symptom")])
                # NSX's KB holds 448813; the name the model lifted (the NSX manager) is dropped with the route.
                self.assertEqual(pre_route(src, "Operations 에 NSX password expired 경고가 계속 떠",
                                           {"name": "ks-nsx9-mgr-01.rainbow.lab"}, None, self.MOUNTED),
                                 [("nsx_query", "kb symptom")])

    def test_what_an_alert_means_asked_of_operations_goes_to_the_documents(self):
        """#434 (159 journal, 2026-11-10): "vmware vAPI Endpoint service 상태 경보는 무슨뜻이야?" came back as Operations'
        CRITICAL alert table. The meaning of an alert is the documents'; a list, a count or this environment's own
        object stays Operations' (the same definition as the product's: alert_symptom)."""
        from brcm_mcp.handover import pre_route
        for src in ("ops_query", "logs_query", "logs_incident"):
            with self.subTest(src=src):
                got = pre_route(src, "vmware vAPI Endpoint service 상태 경보는 무슨뜻이야?", {}, None, self.MOUNTED)
                self.assertEqual([r[0] for r in got], ["vcenter_query"], got)      # the label differs by the tool asked
        for q in ("vSAN 상태 알림 목록 보여줘", "상태 경보 몇 건이야", "esx08 상태 경보는 무슨 뜻이야"):
            with self.subTest(q=q):
                got = pre_route("ops_query", q, {}, None, self.MOUNTED)
                self.assertFalse([r for r in got if r[1] in ("kb symptom", "kb how-to")], (q, got))

    def test_an_alert_name_asked_what_it_means_stays_with_operations(self):
        """Admin QA of #436 (admin): the alert's own name is not a vCenter service. Operations holds the live alert
        definition ("NTP Servers are not reachable"), and only it knows what a name means in this environment; the
        meaning ask goes to the documents when the sentence names a vCenter service (vAPI Endpoint, vpxd, ...)."""
        from brcm_mcp.handover import pre_route
        for q in ("NTP Servers are not reachable 알림은 무슨 뜻이야", "분산 스위치 설정 오류 알림 무슨 의미야",
                  "클러스터 용량 경고 무슨 의미야", "Ops 에 뜬 경고 무슨 뜻이야", "이 알림 무슨 뜻이야?",
                  "HA 상태 경고 무슨 뜻이야", "알람 무슨 뜻이야", "Immediate 알림이 무슨 뜻이야",
                  "Host IPMI system event log status 알림이 무슨 뜻이야",
                  # The word "service" alone is not a vCenter service (admin re-QA of #436): Operations' own alerts.
                  "Ops 서비스 상태 알림 무슨 의미야", "Cloud Proxy 서비스 알림이 무슨 뜻이야",
                  "VCF Operations 수집기 서비스 중지 알림 무슨 뜻이야", "One or more services are not running 알림 무슨 뜻이야",
                  "Service is down 알림 무슨 뜻이야", "서비스 계정 잠김 알림 무슨 뜻이야",
                  "vSphere Kubernetes Service 알림 무슨 뜻이야", "NSX 서비스 상태 경보 무슨 뜻이야",
                  "Load Balancer 서비스 상태 알람 뜻이 뭐야"):
            with self.subTest(q=q):
                got = pre_route("ops_query", q, {}, None, self.MOUNTED)
                self.assertFalse([r for r in got if r[1] in ("kb symptom", "kb how-to")], (q, got))
        for q in ("vAPI Endpoint 상태 알람 의미가 뭐야", "vAPI Endpoint 서비스 상태 알람 무슨 의미야",
                  "vpxd 서비스 알람이 무슨 뜻이야"):
            with self.subTest(q=q):
                got = pre_route("ops_query", q, {}, None, self.MOUNTED)
                self.assertEqual([r[0] for r in got], ["vcenter_query"], got)

    def test_the_same_definition_as_the_product(self):
        from brcm_mcp import backends
        from vcenter_mcp.kb import alert_symptom
        for q in ("TRUSTED_ROOTS 인증서 만료 alarm 이 떠", "TRUSTED_ROOTS 알람 지금 떠 있어?", "esx08 알림 있어?"):
            with self.subTest(q=q):
                self.assertEqual(backends.vcenter_alert_symptom(q), alert_symptom(q), q)

    def test_alert_lists_counts_states_and_causes_stay_with_operations(self):
        from brcm_mcp.handover import pre_route
        for q in ("TRUSTED_ROOTS 알람 지금 떠 있어?",                 # a state (지금)
                  "Certificate Status 알람 몇 건이야",                # a count
                  "esx08 알림 있어?",                                 # an object of this environment
                  "진행 중 알림 보여줘",                               # a list
                  "vCenter Server certificate is about to expire 알림 왜 떠?",   # a cause: alert detail / incident
                  "Host is experiencing high CPU contention 알림이 어느 호스트에서 발생했어?"):   # where
            with self.subTest(q=q):
                got = pre_route("ops_query", q, {}, None, self.MOUNTED)
                self.assertFalse([r for r in got if r[1] in ("kb symptom", "kb how-to")], (q, got))
        # Without an alert word the ladder's symptom stays where the model sent it: "ESXi NTP 시간이 안 맞아"
        # asked of ops_query is as likely the NTP alert's state (the rung is for an alarm NAME).
        self.assertEqual(pre_route("ops_query", "ESXi NTP 시간이 안 맞아", {}, None, self.MOUNTED), [])

    def test_vcenter_query_answers_it_itself(self):
        from brcm_mcp.handover import pre_route
        self.assertEqual(pre_route("vcenter_query", "TRUSTED_ROOTS 인증서 만료 alarm 이 떠", {}, None, self.MOUNTED), [])

    def test_without_a_document_the_alert_answer_the_model_asked_for_stands(self):
        """The Lab has no KB: vcenter's KB path falls through to the roadmap refusal, and the route falls back to
        ops_query's answer (FALL_BACK_ON_REFUSAL) instead of handing the model that refusal."""
        import test_incident as TI
        from brcm_mcp.handover import FALL_BACK_ON_REFUSAL, KB_SYMPTOM, _DROP_NAME
        self.assertIn(KB_SYMPTOM, FALL_BACK_ON_REFUSAL)
        self.assertIn(KB_SYMPTOM, _DROP_NAME)
        lab = TI.Lab()
        out = lab.ask("ops_query", "TRUSTED_ROOTS 인증서 만료 alarm 이 떠")
        self.assertEqual([c[0] for c in lab.calls], ["vcenter_query", "ops_query"], lab.calls)
        self.assertTrue(out.get("ok"), out)
        self.assertNotIn("not_available_yet", json.dumps(out, ensure_ascii=False))


class TestHowToFindACauseIsAProcedure(unittest.TestCase):
    """#396 (159 journal, 2026-11-09): "ESXi 호스트가 예고 없이 재부팅됐어 원인 찾는 법" asked of logs_incident was
    handed to ops_query four times in a row, no_match each time ("HostSystem listing cannot show '원인'"), and
    vcenter_query -- whose KB 369525 answers it -- was never called: the cause word closed the KB route that the
    "는 법" opened. How to FIND a cause is a procedure; a cause analysis of one object still needs its name."""

    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"}

    def test_unnamed_it_goes_to_the_documents(self):
        from brcm_mcp.handover import pre_route
        for src in ("logs_incident", "ops_query", "logs_query"):
            with self.subTest(src=src):
                self.assertEqual(pre_route(src, "ESXi 호스트가 예고 없이 재부팅됐어 원인 찾는 법", {}, None, self.MOUNTED),
                                 [("vcenter_query", "kb how-to")])
        self.assertEqual(pre_route("vcenter_query", "ESXi 호스트가 예고 없이 재부팅됐어 원인 찾는 법", {}, None, self.MOUNTED), [])

    def test_named_it_is_still_the_incident_or_the_logs(self):
        from brcm_mcp.handover import pre_route
        name = {"name": "esx08"}
        self.assertNotIn(("vcenter_query", "kb how-to"),
                         pre_route("logs_incident", "esx08 장애 원인과 해결 방법", dict(name), None, self.MOUNTED))
        self.assertNotIn(("vcenter_query", "kb how-to"),
                         pre_route("logs_incident", "esx08 재부팅 원인 찾는 법", dict(name), None, self.MOUNTED))
        self.assertEqual(pre_route("logs_incident", "esx11 응답없음 원인 분석", {"name": "esx11"}, None, self.MOUNTED),
                         [("incident", "incident analysis")])


class TestAVmsPacketDropsGoToOperations(unittest.TestCase):
    """#418 (159, 2026-11-10 20:16): "sc-fill01 VM 에서 패킷드롭이 있는지 확인해 봐." went to nsx_query twice and came
    back as "확인할 수 없습니다"; Operations' netdrop reads the VM's rx/tx drop counters in one call."""

    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"}
    Q = "sc-fill01 VM 에서 패킷드롭이 있는지 확인해 봐."

    def test_from_every_other_tool(self):
        from brcm_mcp.handover import pre_route, PACKET_DROP
        for src in ("nsx_query", "vcenter_query", "logs_incident", "logs_query"):
            for q in (self.Q, "sc-fill01 packet drop 있어?", "esx08 패킷 드롭 지난 7일"):
                with self.subTest(src=src, q=q):
                    self.assertEqual(pre_route(src, q, {"name": "sc-fill01"}, None, self.MOUNTED)[:1],
                                     [("ops_query", PACKET_DROP)])
        self.assertEqual([r for r in pre_route("ops_query", self.Q, {}, None, self.MOUNTED) if r[1] == PACKET_DROP], [])

    def test_what_is_not_a_drop_count_stays(self):
        from brcm_mcp.handover import pre_route, PACKET_DROP
        for src, q in (("nsx_query", "sc-fill01 방화벽 drop 규칙 있어?"),       # NSX's rules
                       ("logs_query", "sc-fill01 패킷 드롭 로그 보여줘"),        # the log lines
                       ("vcenter_query", "패킷 드롭 해결 방법 알려줘"),          # a how-to: the documents
                       ("vcenter_query", "물리 NIC rx dropped 카운터 의미"),      # #397: the documents
                       ("vcenter_query", "esx08 vmnic0 드롭 보여줘"),             # a physical NIC
                       ("nsx_query", "sc-fill01 드롭 알림 있어?"),               # an alert question
                       ("vcenter_query", "드롭다운 메뉴에서 VM 선택이 안 돼"),
                       # QA of #457: an NSX object's drops, a "why" with no name, a pair of VMs
                       ("nsx_query", "엣지 노드 패킷 드롭 있어?"),
                       ("nsx_query", "패킷 드롭이 왜 생겨?"),
                       ("nsx_query", "sc-fill01 VM 과 sc-mig01 VM 사이 drop 있어?")):
            with self.subTest(q=q):
                self.assertNotIn(("ops_query", PACKET_DROP), pre_route(src, q, {}, None, self.MOUNTED))

    def test_the_merged_answers_come_first(self):
        # QA of #457: the rung stood before _incident and _issues, so a cause analysis that mentions drops went to the
        # counters, and the main-issues summary asked for a name.
        from brcm_mcp.handover import pre_route, PACKET_DROP
        for src, q, args in (("vcenter_query", "esx11 응답없음 원인 분석해줘 패킷 드롭 포함", {"name": "esx11"}),
                             ("vcenter_query", "주요 이슈 정리해봐. 패킷 드롭 포함", {})):
            with self.subTest(q=q):
                got = pre_route(src, q, args, None, self.MOUNTED)
                self.assertNotIn(("ops_query", PACKET_DROP), got, got)

    def test_a_kind_in_the_name_slot_is_no_name(self):
        # A's review of #457: the model can put the kind in `name` (#474's shape); netdrop then looked for an object
        # called "VM" and answered "'VM' 이름의 VM·호스트 0개". With no name in the sentence either, it stays.
        from brcm_mcp.handover import pre_route, PACKET_DROP
        for kind in ("VM", "vm", "가상머신", "가상 머신", "호스트", "Host", "ESXi", "보안 그룹", "그룹"):
            with self.subTest(kind=kind):
                self.assertNotIn(("ops_query", PACKET_DROP), pre_route("nsx_query", "패킷 드롭 있어?", {"name": kind}, None,
                                                                       self.MOUNTED))
        # a real name in the slot still counts, and so does one in the sentence beside a kind in the slot
        self.assertEqual(pre_route("nsx_query", "패킷 드롭 있어?", {"name": "esx08"}, None, self.MOUNTED)[:1],
                         [("ops_query", PACKET_DROP)])
        self.assertEqual(pre_route("nsx_query", "sc-fill01 패킷 드롭 있어?", {"name": "VM"}, None, self.MOUNTED)[:1],
                         [("ops_query", PACKET_DROP)])

    def test_a_count_word_is_still_a_count(self):
        from brcm_mcp.handover import pre_route, PACKET_DROP, FALL_BACK_ON_REFUSAL
        self.assertEqual(pre_route("nsx_query", "sc-fill01 드롭 카운터 보여줘", {}, None, self.MOUNTED)[:1],
                         [("ops_query", PACKET_DROP)])
        # netdrop's "no_data" is an honest answer with an error key: no fall-back to a tool that cannot count drops.
        self.assertNotIn(PACKET_DROP, FALL_BACK_ON_REFUSAL)

    def test_the_same_definition_as_operations(self):
        from brcm_mcp import backends
        from product_mcp.netdrop import asks
        for q in (self.Q, "sc-fill01 드롭 알림 있어?", "VM 목록", "드롭 많은 VM 상위 5개"):
            with self.subTest(q=q):
                self.assertEqual(backends.ops_asks_packet_drop(q), asks(q), q)


class TestAHostNicsDropsByThePeriod(unittest.TestCase):
    """#768 G-62 (admin decision 2026-11-21 20:30, #775 QA Q775-3): one host NIC drop question split on its words --
    "esx10 NIC 패킷 드롭"·"업링크 드롭"·"랜카드 드롭" to Operations' 24 hours, "esx10 vmnic 드롭"·"물리 NIC 드롭" to
    vCenter's last hour. No time or the last hour is vCenter's physical NIC table, a longer period Operations reads the
    same Operations' counters; a VM word keeps #418's route. After review R786 (admin decision 11-22) only a sentence both
    products are sure of moves, and after R786r2 (decision (가)) only one whose times are on pnic_health's short lists:
    anything else -- a trend, a part of the day, a time off the lists -- keeps main's route."""

    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"}
    TOOLS = ("ops_query", "vcenter_query", "nsx_query", "logs_query")

    def route(self, src, q, args=None):
        from brcm_mcp.handover import pre_route
        return pre_route(src, q, dict(args or {}), None, self.MOUNTED)

    def main_route(self, src, q, args=None):
        from unittest import mock
        with mock.patch.dict(os.environ, {"BRCM_NIC_DROP_WINDOW": "off"}):
            return self.route(src, q, args)

    def test_the_last_hour_is_vcenters_table_from_every_tool(self):
        from brcm_mcp.handover import PNIC_NOW
        for q in ("esx10 NIC 패킷 드롭", "esx10 업링크 드롭", "esx10 랜카드 드롭", "esx10 네트워크 어댑터 rx 드롭 있어?",
                  "최근 30분 esx10 NIC 패킷 드롭 있어?", "지난 1시간 esx10 NIC drop 있어?", "최근 60분 esx10 uplink 드롭 있어?",
                  "esx10 NIC dropped packets in the last 30 minutes", "esx10 NIC 드롭 지난 한 시간"):
            for src in self.TOOLS:
                with self.subTest(src=src, q=q):
                    self.assertEqual(self.route(src, q)[:1], [("vcenter_query", PNIC_NOW)])

    def test_main_comes_after_the_table(self):
        # The route taken when the name is not a host or vCenter does not answer: what main did.
        from brcm_mcp.handover import PACKET_DROP, PNIC_NOW
        self.assertEqual(self.route("nsx_query", "esx10 NIC 패킷 드롭"), [("vcenter_query", PNIC_NOW), ("ops_query", PACKET_DROP)])
        self.assertEqual(self.route("ops_query", "esx10 NIC 패킷 드롭"), [("vcenter_query", PNIC_NOW)])

    def test_what_vcenter_already_answered_stays(self):
        for q in ("esx10 vmnic 드롭", "물리 NIC 드롭", "호스트 NIC 드롭 있어?", "esx10 vmnic2 rx 드롭 있어?"):
            with self.subTest(q=q):
                self.assertEqual(self.route("vcenter_query", q), [])

    def test_no_name_from_operations_is_the_table_not_a_question_back(self):
        from brcm_mcp.handover import PNIC_NOW
        for q in ("호스트 NIC 드롭 있어?", "물리 NIC 드롭", "최근 60분 호스트 업링크 패킷 드롭 있어?", "호스트 랜카드 dropped 있어?"):
            with self.subTest(q=q):
                self.assertEqual(self.route("ops_query", q)[:1], [("vcenter_query", PNIC_NOW)])

    def test_a_longer_period_operations_reads_the_same_is_operations(self):
        from brcm_mcp.handover import PNIC_LONGER
        for q in ("최근 7일 esx10 vmnic dropped 있어?", "지난 24시간 esx10 vmnic drop 있어?", "어제 esx10 물리 NIC 드롭 있어?",
                  "어제 esx10 pNIC rx 드롭 있어?", "esx10 물리 NIC 드롭 최근 2시간", "esx10 업링크 드롭 지난주",
                  "esx10 물리 NIC 드롭 최근 일주일", "esx10 physical nic drops last 3 days", "esx10 physical nic drops yesterday",
                  "esx10 physical nic drops last week", "esx10 physical nic drops past 24 hours"):
            for src in ("vcenter_query", "nsx_query", "logs_query"):
                with self.subTest(src=src, q=q):
                    # main's route after it ("업링크" is #418's to Operations as well): see TestAHostNicsDropsOperationsAnswer
                    self.assertEqual(self.route(src, q)[:1], [("ops_query", PNIC_LONGER)])
            with self.subTest(src="ops_query", q=q):
                self.assertEqual(self.route("ops_query", q), [])

    def test_a_period_operations_does_not_read_the_same_keeps_mains_route(self):
        # R786-1: Operations' time-of-day refusal ("새벽", "last night"); R786-2: its default 24 hours under the 48 hours,
        # the half day or the "2h" asked; "11월 20일" is 20 days to vCenter's reader and one day to Operations'.
        for q in ("esx10 물리 NIC 드롭 새벽", "esx10 vmnic 드롭 새벽에 있었어?", "esx10 pnic drops last night",
                  "esx10 물리 NIC 드롭 48시간", "esx10 업링크 드롭 반나절", "esx10 physical nic drops 2h", "esx10 물리 NIC 드롭 61분",
                  "esx10 물리 NIC 드롭 하루", "esx10 물리 NIC 드롭 며칠", "esx10 물리 NIC 드롭 지난 밤",
                  "esx10 physical nic drops this morning", "esx10 물리 NIC 드롭 11월 20일",
                  # R786r2-1: a part of the day or a point beside a day or a week -- Operations read the whole day, the
                  # week round the clock, 15 hours for "2시~3시" or yesterday alone for "since", and called it "요청한 기간"
                  "esx10 물리 NIC 드롭 오늘 오전", "esx10 물리 NIC 드롭 오늘 오후", "esx10 물리 NIC 드롭 오늘 아침",
                  "esx10 물리 NIC 드롭 어제 야간", "esx10 physical nic drops yesterday afternoon",
                  "esx10 물리 NIC 드롭 지난주 업무 시간", "esx10 물리 NIC 드롭 어젯밤 2시~3시",
                  "esx10 physical nic drops since yesterday", "esx10 pNIC 드롭 오늘 새벽", "esx10 physical nic drops past week",
                  "esx10 물리 NIC 드롭 3시간 전부터", "esx10 물리 NIC 드롭 최근 61분",
                  # R786r2-6: a comparison is not one period's total
                  "esx10 physical nic drops yesterday vs today", "esx10 물리 NIC 드롭 어제 대비", "esx10 물리 NIC 드롭 어제랑 오늘 비교"):
            for src in self.TOOLS:
                with self.subTest(src=src, q=q):
                    self.assertEqual(self.route(src, q), self.main_route(src, q))

    def test_operations_reading_another_length_keeps_mains_route(self):
        # Every "longer" period has its minutes in vCenter's reading too; Operations reading the same words as another
        # length is not the period asked (R786r2-1: "어제 야간" was a whole day, "지난주 업무 시간" the week round the clock).
        from unittest import mock
        from brcm_mcp import backends
        q = "최근 7일 esx10 물리 NIC 드롭 있어?"
        with mock.patch.object(backends, "ops_drop_period_minutes", return_value=1440):
            for src in ("vcenter_query", "nsx_query", "logs_query"):
                with self.subTest(src=src):
                    self.assertEqual(self.route(src, q), self.main_route(src, q))

    def test_a_time_off_the_lists_is_never_the_last_hour(self):
        # R786r2-2: a time the old lists of times missed was answered with the last hour, no word that it was not.
        for q in ("esx10 물리 NIC 드롭 1시간 넘게", "esx10 물리 NIC 드롭 한 시간 넘게", "esx10 물리 NIC 드롭 1시간 이상",
                  "esx10 물리 NIC 드롭 60분 넘게", "esx10 physical nic drops two hours", "esx10 physical nic drops for two days",
                  "esx10 physical nic drops for a week", "esx10 physical nic drops a day",
                  "esx10 physical nic drops for an hour and a half", "esx10 pnic drops couple hours",
                  "esx10 pnic drops for a few hours", "esx10 물리 NIC 드롭 지난 분기", "esx10 물리 NIC 드롭 올해",
                  "esx10 물리 NIC 드롭 요즘", "esx10 물리 NIC 드롭 최근에 있었어?", "esx10 물리 NIC 드롭 패치 이후",
                  "esx10 물리 NIC 드롭 업그레이드 후", "esx10 물리 NIC 드롭 출근 이후", "퇴근 후 esx10 물리 NIC 드롭 있었어?",
                  "esx10 vmnic 드롭 장애 시간대", "esx10 물리 NIC 드롭 지난번 장애 때"):
            for src in self.TOOLS:
                with self.subTest(src=src, q=q):
                    self.assertEqual(self.route(src, q), self.main_route(src, q))
        self.assertEqual(self.route("nsx_query", "업링크 드롭 an hour and a half", {"name": "esx10"}),
                         self.main_route("nsx_query", "업링크 드롭 an hour and a half", {"name": "esx10"}))

    def test_a_time_vcenter_cannot_measure_or_a_trend_keeps_mains_route(self):
        # R786-5: read as "now" they were the last hour with no word that it was not what was asked; R786-8: Operations'
        # answer to a trend is one period's total (159: "추이" came back "드롭 없음(0)" where the week had 38).
        for q in ("esx10 물리 NIC 드롭 두 시간 동안", "esx10 물리 NIC 드롭 1시간 반", "esx10 물리 NIC 드롭 1.5시간",
                  "esx10 물리 NIC 드롭 오전 9시부터 10시까지", "esx10 물리 NIC 드롭 2026-11-20", "esx10 물리 NIC 드롭 야간",
                  "esx10 물리 NIC 드롭 업무 시간", "esx10 업링크 패킷 드롭 추이 보여줘", "esx10 NIC 드롭 늘고 있어?",
                  "esx10 물리 NIC rx 드롭 추세", "esx10 NIC drops increasing?"):
            for src in self.TOOLS:
                with self.subTest(src=src, q=q):
                    self.assertEqual(self.route(src, q), self.main_route(src, q))

    def test_a_slowdown_a_cause_or_the_main_issues_keep_their_rung(self):
        # R786-3: from ops_query and nsx_query the table took these where main gave Operations' slowdown analysis.
        for q in ("esx10 NIC 드롭 때문에 느려?", "esx10 NIC 드롭으로 느려졌어", "esx10 느린데 NIC 드롭 있어?",
                  "esx10 언제부터 느려졌는지 NIC 드롭 확인", "esx10 응답없음 NIC 드롭 원인 분석", "NIC 드롭 주요 이슈 정리해줘",
                  "esx10 NIC 드롭 장애 분석", "esx10 NIC 드롭 문제 정리해줘", "esx10 RED 상태인데 NIC 드롭 있어?"):
            for src in self.TOOLS:
                with self.subTest(src=src, q=q):
                    self.assertEqual(self.route(src, q), self.main_route(src, q))

    def test_what_operations_cannot_answer_keeps_mains_route(self):
        # No name (Operations would ask which host) and one vmnic named (Operations reads the host's sum): main's route.
        from brcm_mcp.handover import PNIC_LONGER, PNIC_NOW
        for q in ("최근 7일 호스트 nic 드롭 있어?", "어제 호스트 vmnic 패킷 드롭 있어?", "호스트 vmnic rx 드롭 늘고 있어?",
                  "esx10 vmnic2 rx dropped 지난 7일"):
            with self.subTest(q=q):
                self.assertEqual(self.route("vcenter_query", q), [])
                self.assertNotIn(("vcenter_query", PNIC_NOW), self.route("ops_query", q))
                self.assertNotIn(("ops_query", PNIC_LONGER), self.route("nsx_query", q))

    def test_a_name_given_apart_is_the_sentences_own(self):
        # R786-11: a small model sends the host in `name`; the same question is the same answer.
        from brcm_mcp.handover import PNIC_LONGER, PNIC_NOW
        for src in self.TOOLS:
            with self.subTest(src=src):
                self.assertEqual(self.route(src, "NIC 드롭 있어?", {"name": "esx10"})[:1], [("vcenter_query", PNIC_NOW)])
        self.assertEqual(self.route("nsx_query", "물리 NIC 드롭 최근 7일", {"name": "esx10"}), [("ops_query", PNIC_LONGER)])
        # a VM in `name` has no host side: main's route
        self.assertEqual(self.route("nsx_query", "NIC 드롭 있어?", {"name": "sc-fill01"}),
                         self.main_route("nsx_query", "NIC 드롭 있어?", {"name": "sc-fill01"}))

    def test_switched_off_it_is_main(self):
        # R786-12: BRCM_NIC_DROP_WINDOW=off is the route main gives (main has no PNIC_NOW and no PNIC_LONGER).
        from brcm_mcp.handover import PACKET_DROP, PNIC_LONGER, PNIC_NOW
        for q in ("esx10 NIC 패킷 드롭", "최근 7일 esx10 vmnic dropped 있어?", "호스트 NIC 드롭 있어?"):
            for src in self.TOOLS:
                with self.subTest(src=src, q=q):
                    got = self.main_route(src, q)
                    self.assertFalse({PNIC_NOW, PNIC_LONGER} & {w for _, w in got}, got)
        self.assertEqual(self.main_route("nsx_query", "esx10 NIC 패킷 드롭"), [("ops_query", PACKET_DROP)])
        self.assertEqual(self.main_route("vcenter_query", "최근 7일 esx10 vmnic dropped 있어?"), [])

    def test_vm_nsx_and_unsure_sentences_are_as_on_main(self):
        from brcm_mcp.handover import PACKET_DROP, PNIC_NOW
        for q in ("sc-fill01 VM 에서 패킷드롭이 있는지 확인해 봐.", "sc-mig01 VM 업링크 드롭", "sc-fill01 VM NIC 드롭 있어?",
                  "sc-fill01 NIC 드롭 있어?", "sc-fill01 드롭 있어?", "esx10 드롭 있어?"):
            for src in ("vcenter_query", "nsx_query", "logs_query"):
                with self.subTest(src=src, q=q):
                    self.assertEqual(self.route(src, q)[:1], [("ops_query", PACKET_DROP)])
        for q in ("엣지 노드 패킷 드롭 있어?", "T0 업링크 드롭 있어?", "세그먼트 드롭 있어?", "패킷 드롭 있어?", "NIC 드롭 있어?",
                  "esx10 NIC 드롭 해결 방법", "esx10 NIC 드롭이 왜 생겨?", "esx10 과 esx11 NIC 드롭 사이"):
            for src in self.TOOLS:
                with self.subTest(src=src, q=q):
                    self.assertNotIn(("vcenter_query", PNIC_NOW), self.route(src, q))

    def test_two_names_keep_mains_route(self):
        from brcm_mcp.handover import PNIC_NOW
        self.assertNotIn(("vcenter_query", PNIC_NOW), self.route("ops_query", "esx10 esx11 NIC 드롭 있어?"))
        # a vmnic by its number is not a second name
        self.assertEqual(self.route("ops_query", "esx10 vmnic2 rx 드롭 있어?")[:1], [("vcenter_query", PNIC_NOW)])

    def test_the_same_definition_as_the_products(self):
        import time as _time
        from brcm_mcp import backends
        from vcenter_mcp.pnic_health import asked_minutes, drop_window
        from product_mcp import netdrop
        from product_mcp.tools import ToolService
        for q in ("esx10 NIC 패킷 드롭", "최근 7일 esx10 vmnic dropped 있어?", "sc-fill01 VM 패킷 드롭 있어?", "VM 목록"):
            with self.subTest(q=q):
                self.assertEqual(backends.vcenter_pnic_drop_window(q), drop_window(q))
                self.assertEqual(backends.vcenter_pnic_drop_minutes(q), asked_minutes(q))
        svc = ToolService.__new__(ToolService)
        for q, minutes in (("최근 7일 esx10 물리 NIC 드롭", 10080), ("esx10 물리 NIC 드롭 3시간 전부터", 180),
                           ("어제 esx10 물리 NIC 드롭", 1440), ("esx10 업링크 드롭 지난주", 10080),
                           ("esx10 물리 NIC 드롭 48시간", 0), ("esx10 물리 NIC 드롭 새벽", 0),
                           # R786r2-1: a part of the day beside a day or a week is not applied by netdrop -- the whole
                           # day, the week round the clock: not the period asked, though as long as "어제", "지난주"
                           ("esx10 물리 NIC 드롭 어제 야간", 0), ("esx10 물리 NIC 드롭 지난주 업무 시간", 0)):
            with self.subTest(q=q):
                self.assertEqual(backends.ops_drop_period_minutes(q), minutes)
                if minutes:
                    begin, end, _ = netdrop.period_of(svc, q, int(_time.time() * 1000))
                    self.assertEqual((end - begin) // 60000, minutes)

    def test_a_date_the_nics_one_by_one_and_hrs_keep_mains_route(self):
        # Review R786r3 (admin decision 2026-11-22): "지난 20일에" is the 20th just past (Operations summed twenty days
        # under "요청한 기간"), "vmnic 별" is a question Operations' host sum does not answer, and "hrs" is a length
        # Operations does not read. Each keeps main's route from every tool; the bare period still moves.
        from brcm_mcp.handover import PNIC_LONGER
        for q in ("esx10 물리 NIC 드롭 지난 20일에 있었어?", "esx10 물리 NIC 드롭 지난 3일에 있었어?", "esx10 물리 NIC 드롭 지난 1일에 있었어?",
                  "esx10 물리 NIC 드롭 지난 20일에는", "esx10 물리 NIC 드롭 지난 20일의", "esx10 물리 NIC 드롭 지난 31일에",
                  "esx10 물리 NIC 드롭 지난 3시간에", "esx10 물리 NIC 드롭 지난 2주에도",
                  "esx10 물리 NIC 드롭 최근 7일 vmnic 별", "esx10 물리 NIC 드롭 최근 7일 vmnic마다", "esx10 물리 NIC 드롭 최근 7일 NIC 별로",
                  "esx10 physical nic drops last 3 hrs", "esx10 physical nic drops last 2 hr", "esx10 physical nic drops past 24 hrs"):
            for src in self.TOOLS:
                with self.subTest(src=src, q=q):
                    self.assertEqual(self.route(src, q), self.main_route(src, q))
        for q in ("esx10 물리 NIC 드롭 지난 20일", "esx10 물리 NIC 드롭 지난 7일 동안", "esx10 물리 NIC 드롭 최근 20일",
                  "esx10 물리 NIC 드롭 최근 7일 수신 송신 별", "esx10 물리 NIC 드롭이 최근 7일 있었어?", "esx10 호스트의 물리 NIC 드롭 어제"):
            with self.subTest(q=q):
                self.assertEqual(self.route("nsx_query", q)[:1], [("ops_query", PNIC_LONGER)])

    def test_every_period_a_chip_asks_is_one_operations_reads_the_same(self):
        # R786r3-3: vCenter's table offers "<host> 패킷 드롭 <the period as said>" for a longer period; Operations answered
        # "esx10 패킷 드롭 last 3 hrs" with its default 24 hours. Every phrase drop_window takes as longer, in each shape
        # it is said, is read by Operations' own drop reader as the same minutes -- the chip and the route agree.
        from brcm_mcp import backends
        from vcenter_mcp import pnic_health
        said = []
        for when in ("최근", "지난"):
            for n in (1, 2, 3, 7, 24, 30, 40):
                for unit in ("분", "시간", "일", "주"):
                    for gap in ("", " "):
                        for tail in ("", " 동안", "간", " 이내"):
                            said.append(f"{when}{gap}{n}{unit}{tail}")
        for lead in ("", "in the "):
            for when in ("last", "past"):
                for n in (1, 2, 3, 24, 48):
                    for unit in ("minutes", "mins", "hour", "hours", "hr", "hrs", "day", "days", "week", "weeks"):
                        said.append(f"{lead}{when} {n} {unit}")
        said += ["어제", "지난주", "지난 주", "최근 일주일", "최근 일주일 동안", "yesterday", "last week", "last hour", "past hour"]
        chips = 0
        for phrase in said:
            q = f"esx10 물리 NIC 드롭 {phrase}"
            if pnic_health.drop_window(q) != "longer" or pnic_health.asked_minutes(q) > pnic_health._CHIP_MAX_MINUTES:
                continue
            chip = f"esx10 패킷 드롭 {pnic_health.longer_period(q)}"
            with self.subTest(q=q, chip=chip):
                chips += 1
                self.assertEqual(backends.ops_drop_period_minutes(chip), pnic_health.asked_minutes(q))
        self.assertGreater(chips, 100)

    def test_only_vcenters_nic_table_is_taken(self):
        # R786-4: with the KB loaded vCenter answered "호스트별 NIC 드롭 많은 순서" with KB 317923 (removing a host from a
        # vDS), and that page became the ops·nsx·logs answer. A document, a refusal or a question is not the table.
        from brcm_mcp.handover import pnic_table
        table = {"ok": True, "data": {"columns": ["host", "vmnic", "rx_drops"], "table": "| host | vmnic | rx_drops |"}}
        self.assertTrue(pnic_table(table))
        self.assertTrue(pnic_table({"ok": True, "data": [{"host": "esx10", "vmnic": "vmnic1"}]}))
        for payload in ({"source": "kb", "ok": True, "headline": "KB 317923 · Detailed Steps …",
                         "data": [{"excerpt": "근거 일치도: ★★☆ …"}]},
                        {"error": "not_found", "data": {"columns": ["host", "vmnic"]}},
                        {"ok": True, "data": {"columns": ["name", "power_state"]}}, None):
            with self.subTest(payload=payload):
                self.assertFalse(pnic_table(payload))

    def test_a_total_of_part_of_the_period_is_not_taken(self):
        # "작년" came back as 1000 of 8760 hourly sums (Operations' client cuts a list at 1000) and a total of those; main
        # said vCenter has no value for that period. A host not collected every hour is still Operations' answer.
        from brcm_mcp.handover import ops_whole_period
        hour = 3600000

        def answer(hours, samples, roll="HOURS SUM (server)"):
            return {"ok": True, "data": {"period": [0, hours * hour], "drops": {"rx": {"samples": samples}, "tx": {"samples": samples}}},
                    "used": {"rollUp": roll}}
        self.assertFalse(ops_whole_period(answer(8760, 1000)))
        self.assertTrue(ops_whole_period(answer(168, 169)))
        self.assertTrue(ops_whole_period(answer(744, 700)))                      # gaps, under the cut
        self.assertTrue(ops_whole_period(answer(48, 577, roll="5min raw, summed here")))
        self.assertFalse(ops_whole_period({"error": "no_match", "reply": "시간대 조건(새벽 …)은 …"}))

    def test_operations_answer_says_it_is_the_hosts_sum(self):
        # R786-7: the physical NICs were asked; Operations' counters are the host's one sum.
        from brcm_mcp.handover import PNIC_SUM_SHORT, pnic_sum_line
        payload = {"ok": True, "reply": "esx10.rainbow.lab 판정(Verdict): 드롭 있음 …", "data": {"target": "esx10.rainbow.lab"},
                   "used": {"resolved_kind": "HostSystem"}, "next": ["esx10.rainbow.lab 지난 7일 네트워크 드롭"]}
        out = pnic_sum_line(payload, 2800)
        self.assertTrue(out["reply"].startswith(payload["reply"]))
        self.assertIn("호스트 esx10.rainbow.lab 드롭 합계(net|droppedRx·Tx_summation)이며 vmnic 별 값이 아닙니다", out["reply"])
        # R786r2-5: no chip -- whether vCenter knows the host is not known here; Operations' chips as they were
        self.assertEqual(out["next"], payload["next"])
        self.assertIsNone(pnic_sum_line(payload, 100))                   # no room: Operations' answer as it was
        self.assertIsNone(pnic_sum_line({"error": "no_match", "reply": "…"}, 2800))
        # a VM with an esx-like name ("esx-mgmt-vm01 최근 7일 NIC 드롭"): the VM's counters, no host sum to speak of
        self.assertIsNone(pnic_sum_line(dict(payload, used={"resolved_kind": "VirtualMachine"}), 2800))
        # `data` taken off under Operations' cap: the name in `used` is the object's
        bare = {"ok": True, "reply": payload["reply"], "used": {"resource": "esx10.rainbow.lab", "resolved_kind": "HostSystem"}}
        self.assertIn("호스트 esx10.rainbow.lab 드롭 합계", pnic_sum_line(bare, 2800)["reply"])
        # with only a little room, the short form at the end of the first line, and of `verdict`
        tight = dict(bare, reply=payload["reply"] + "\n네트워크 패킷 드롭 -- 요청한 기간 …", verdict=payload["reply"])
        from brcm_mcp.vmtopo import wire_len
        out = pnic_sum_line(tight, wire_len(tight) + 2 * len(PNIC_SUM_SHORT) + 4)
        self.assertEqual(out["reply"].split("\n")[0], f"{payload['reply']} {PNIC_SUM_SHORT}")
        self.assertEqual(out["verdict"], f"{payload['reply']} {PNIC_SUM_SHORT}")
        out = pnic_sum_line(tight, wire_len(tight) + len(PNIC_SUM_SHORT) + 2)
        self.assertEqual(out["reply"].split("\n")[0], f"{payload['reply']} {PNIC_SUM_SHORT}")
        self.assertEqual(out["verdict"], payload["reply"])
        self.assertIsNone(pnic_sum_line(tight, wire_len(tight)))


class TestAHostNicsDropsOperationsAnswer(unittest.TestCase):
    """#768 G-62 with Operations' real drop answer (netdrop) behind the hand-over: the "호스트 합계" line under the
    deployed cap (R786r2-4) and one statistics query where main's route asks the same (R786r2-7)."""

    @classmethod
    def setUpClass(cls):
        import test_incident as TI
        cls.TI = TI
        cls.S = TI._load("ops_test_slowdown_g62", os.path.join(TI.OPS_TESTS, "test_slowdown.py"))

    def ops_service(self, cap):
        from product_mcp import netdrop
        hosts = {"esx10": "h10", "ks-host-07": "h7"}

        class Client(self.S.LabClient):
            def __init__(self):
                super().__init__(extra={netdrop.RX: lambda d, t: 2.0 if d.hour == 3 else 0.0,
                                        netdrop.TX: lambda d, t: 0.0, netdrop.PCT: lambda d, t: 0.0})

            async def send(self, prepared):
                if prepared.method == "GET":
                    names = [str(n).lower() for n in ((prepared.query or {}).get("name") or [])]
                    found = [{"identifier": i, "resourceKey": {"name": f"{h}.rainbow.lab", "resourceKindKey": "HostSystem",
                                                               "adapterKindKey": "VMWARE"}}
                             for n in names for h, i in hosts.items() if n in (h, f"{h}.rainbow.lab")]
                    if found:
                        return 200, {"resourceList": found}, {}
                return await super().send(prepared)
        import dataclasses
        svc = self.S.lab_service(Client())
        svc.config = dataclasses.replace(svc.config, max_response_chars=cap)
        return svc

    def gateway(self, cap=2800):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        from vcenter_mcp.tools import slim_result
        calls = self.calls = []
        vc_svc, ops_svc = self.TI.VC_DEMO.build(2800), self.ops_service(cap)
        vc, ops = FastMCP("vc"), FastMCP("ops")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter_query", request))
            return slim_result(await vc_svc.query(request=request, name=name, limit=15))

        @ops.tool(name="ops_query")
        async def ops_query(request: str, name: str = ""):
            calls.append(("ops_query", request))
            return await ops_svc.query(request=request, name=name or "", select="", limit=15, sort="", top=0)
        parent = FastMCP("brcm")
        parent.mount(vc)
        parent.mount(ops)
        parent.add_middleware(make_middleware({"vcenter_query", "ops_query"}))
        return parent

    def ask(self, cap, tool, request):
        from unittest import mock
        with mock.patch.dict(os.environ, {"OPS_MAX_RESPONSE_CHARS": str(cap)}):
            return json.loads(call_tool(self.gateway(cap), tool, {"request": request}))

    def test_the_line_fits_under_the_deployed_cap(self):
        # R786r2-4: the template's OPS_MAX_RESPONSE_CHARS=1500 left no room for a line added under the answer.
        from brcm_mcp.handover import PNIC_SUM_SHORT
        from brcm_mcp.vmtopo import wire_len
        for cap in (2800, 1500, 1200, 1000):
            for q in ("최근 7일 esx10 물리 NIC 드롭 있어?", "esx10 업링크 드롭 지난 24시간", "어제 ks-host-07 물리 NIC 드롭 있어?"):
                with self.subTest(cap=cap, q=q):
                    out = self.ask(cap, "vcenter_query", q)
                    self.assertIn("판정(Verdict)", out.get("reply", ""), out)
                    said = out["reply"]
                    self.assertTrue("vmnic 별 값이 아닙니다" in said or said.split("\n")[0].endswith(PNIC_SUM_SHORT), said)
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertNotIn("게스트 vNIC 드라이버", said)          # a VM's advice, not a host question's

    def test_the_line_takes_the_place_of_the_vm_advice(self):
        # The advice the gateway replaces is Operations' own sentence: if B rewrites it, this says so.
        import asyncio as _asyncio
        from brcm_mcp.handover import _OPS_VM_ADVICE
        out = _asyncio.run(self.ops_service(2800).query(request="최근 7일 esx10 물리 NIC 드롭 있어?", name="", select="",
                                                       limit=15, sort="", top=0))
        self.assertTrue(_OPS_VM_ADVICE.search(out["reply"]), out["reply"])

    def test_main_asking_operations_the_same_is_not_asked_twice(self):
        # R786r2-7: Operations' answer set aside (part of the period, or no such object) and main's route asking the
        # same question with the same arguments: the answer set aside is main's, one statistics query.
        for q in ("esx10 업링크 드롭 지난 60일", "ks-mgmt-cl01 호스트 NIC 드롭 최근 7일"):
            with self.subTest(q=q):
                out = self.ask(2800, "vcenter_query", q)
                asked = [c for c in self.calls if c[0] == "ops_query" and not c[1].startswith("[")]
                self.assertEqual(asked, [("ops_query", q)], self.calls)
                from unittest import mock
                with mock.patch.dict(os.environ, {"BRCM_NIC_DROP_WINDOW": "off"}):
                    main = json.loads(call_tool(self.gateway(), "vcenter_query", {"request": q}))
                def strip(o):
                    text = re.sub(r"\d{2}-\d{2} \d{2}[: ]\d{2}", "T", json.dumps(o, ensure_ascii=False, sort_keys=True))
                    return re.sub(r"\b1[78]\d{11}\b", "MS", text)
                self.assertEqual(strip(out), strip(main))


class TestVcfEndOfSupportGoesToVCenter(unittest.TestCase):
    """2026-12-24: "VCF 9 지원 종료일" asked of ops_query was "no route" and of logs_query the last day's log summary; the dates
    and their sources are vCenter's (vcenter_mcp.vcf_eos)."""

    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"}

    def test_from_every_other_tool(self):
        from brcm_mcp.handover import pre_route, VCF_EOS
        for src in ("ops_query", "nsx_query", "logs_query", "logs_incident"):
            for q in ("VCF 9 지원 종료일", "VCF 9.0 지원 종료일 알려줘", "VCF 5.2 EOS", "VCF 9 end of support", "NSX 4.2 지원 종료일", "Aria Operations 8.18 지원 종료일"):
                with self.subTest(src=src, q=q):
                    self.assertEqual(pre_route(src, q, {}, None, self.MOUNTED), [("vcenter_query", VCF_EOS)])
        self.assertEqual(pre_route("vcenter_query", "VCF 9 지원 종료일", {}, None, self.MOUNTED), [])

    def test_a_sentence_that_asks_more_stays_or_goes_where_it_went(self):
        from brcm_mcp.handover import pre_route, VCF_EOS
        for src in ("ops_query", "nsx_query", "logs_query"):
            for q in ("VCF 9 라이선스 만료일", "VCF 9 업그레이드 방법", "VCF 9 지원 종료 알림", "VCF 9 지원 종료 로그", "VCF 9 상태", "NSX 9 지원 종료일", "NSX 4.2 상태", "VCF Operations 9 지원 종료일",
                      "이 환경 VCF 지원 종료일", "나머지 보여줘"):
                with self.subTest(src=src, q=q):
                    self.assertNotIn(("vcenter_query", VCF_EOS), pre_route(src, q, {}, None, self.MOUNTED))

    def test_without_vcenter_mounted_it_stays(self):
        from brcm_mcp.handover import pre_route, VCF_EOS
        self.assertNotIn(("vcenter_query", VCF_EOS), pre_route("ops_query", "VCF 9 지원 종료일", {}, None, self.MOUNTED - {"vcenter_query"}))

    def test_the_release_lifted_into_the_name_is_not_sent(self):
        # "VCF 9" in `name` is no object of the inventory.
        from brcm_mcp.handover import _DROP_NAME, VCF_EOS
        self.assertIn(VCF_EOS, _DROP_NAME)


class TestVksCertificatesGoToVCenter(unittest.TestCase):
    """2026-11-12 (admin request): "VKS 인증서 만료일 조회해줘" asked of ops_query came back as the VCF Fleet certificate
    list -- other certificates. vCenter reads the Supervisor's and each VKS control plane's (vks_certs.py)."""

    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"}

    def test_from_every_other_tool_with_the_name(self):
        from brcm_mcp.handover import pre_route, VKS_CERTS
        for src in ("ops_query", "nsx_query", "logs_query", "logs_incident"):
            for q in ("VKS 인증서 만료일 조회해줘", "Supervisor 인증서 만료 확인", "워크로드 클러스터 인증서 남은 기간",
                      "VKS 업그레이드 전에 인증서 만료 점검해줘", "VKS 인증서 문제 있는지 확인해줘"):
                with self.subTest(src=src, q=q):
                    self.assertEqual(pre_route(src, q, {}, None, self.MOUNTED)[:1], [("vcenter_query", VKS_CERTS)])
        # vCenter itself answers it: no move
        self.assertEqual(pre_route("vcenter_query", "VKS 인증서 만료일 조회해줘", {}, None, self.MOUNTED), [])

    def test_what_is_not_the_expiry_table_stays_or_goes_where_it_went(self):
        from brcm_mcp.handover import pre_route, VKS_CERTS
        for src, q in (("ops_query", "VKS 인증서 교체 방법"),            # a how-to: the documents
                       ("ops_query", "VKS 인증서 만료 알림"),             # Operations' alerts
                       ("logs_query", "VKS 인증서 오류 로그"),            # the log lines
                       ("ops_query", "Fleet 인증서 만료"),                # VCF's own certificates
                       ("ops_query", "ESXi 호스트 인증서 만료일"),
                       ("ops_query", "VKS 클러스터 상태"),
                       ("ops_query", "Supervisor 인증서 만료 경고 떴어"),      # a warning is an alert (QA F6)
                       ("ops_query", "VKS 인증서 만료 전에 미리 확인하는 법")):  # a how-to (QA P3)
            with self.subTest(q=q):
                self.assertNotIn(("vcenter_query", VKS_CERTS), pre_route(src, q, {}, None, self.MOUNTED))

    def test_without_vcenter_mounted_it_stays(self):
        from brcm_mcp.handover import pre_route, VKS_CERTS
        self.assertNotIn(("vcenter_query", VKS_CERTS),
                         pre_route("ops_query", "VKS 인증서 만료일", {}, None, self.MOUNTED - {"vcenter_query"}))

    def test_a_failed_read_is_not_handed_back_to_the_fleet_list(self):
        from brcm_mcp.handover import FALL_BACK_ON_REFUSAL, VKS_CERTS
        self.assertNotIn(VKS_CERTS, FALL_BACK_ON_REFUSAL)

    def test_the_name_travels_with_it(self):
        from brcm_mcp.handover import _DROP_NAME, VKS_CERTS
        self.assertNotIn(VKS_CERTS, _DROP_NAME)

    def test_the_same_definition_as_vcenter(self):
        from brcm_mcp import backends
        from vcenter_mcp.vks_certs import asks_vks_certificates
        for q in ("VKS 인증서 만료일 조회해줘", "VKS 인증서 교체 방법", "VM 목록", "Supervisor 인증서 언제 만료돼?"):
            with self.subTest(q=q):
                self.assertEqual(backends.vcenter_asks_vks_certs(q), asks_vks_certificates(q), q)


class TestACompatibilityQuestionIsNotTheIssuesSummary(unittest.TestCase):
    """159, 2026-11-10 20:14: "vcf 호환성 문제 있어?" asked of ops_query came back as the fleet's main issues
    (issues.py) -- "문제 있어" is a summary word -- instead of Operations' version table checked against the BOM (#439)."""

    def test_it_stays_with_operations(self):
        from brcm_mcp.handover import asks_for_issues
        mounted = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"}
        for q in ("vcf 호환성 문제 있어?", "VCF 버전 호환성 안맞는거 있어?", "vcf interop 문제 있나", "BOM 이랑 안 맞는 거 있어?"):
            with self.subTest(q=q):
                self.assertFalse(asks_for_issues("ops_query", q, {}, mounted), q)
        self.assertTrue(asks_for_issues("ops_query", "현재 VCF 인프라 주요 이슈 정리해봐.", {}, mounted))
        self.assertTrue(asks_for_issues("ops_query", "vcf 인프라에 문제 있어?", {}, mounted))


class TestTwoVmsThatCannotTalkGoToNsx(unittest.TestCase):
    """#417 (159, 2026-11-10): "sc-fill01 VM 과 sc-mig01 VM 통신에 문제가 있는지 확인해봐" was answered with one
    VM's alarms (vcenter_query) and a menu of policy names. NSX's dfw_between route answers it -- the rules
    that cover both VMs -- so the sentence goes there from any other tool, without the lifted name."""

    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"}
    Q = "sc-fill01 VM 과 sc-mig01 VM 통신에 문제가 있는지 확인해봐"

    def test_from_every_other_tool(self):
        from brcm_mcp.handover import pre_route, VM_PAIR, _DROP_NAME
        for src in ("vcenter_query", "ops_query", "logs_incident", "logs_query"):
            with self.subTest(src=src):
                self.assertEqual(pre_route(src, self.Q, {"name": "sc-fill01"}, None, self.MOUNTED),
                                 [("nsx_query", VM_PAIR)])
        self.assertEqual(pre_route("nsx_query", self.Q, {}, None, self.MOUNTED), [])
        self.assertIn(VM_PAIR, _DROP_NAME)

    def test_the_same_definition_as_nsx(self):
        from brcm_mcp import backends
        from nsx_mcp.routes import match_route
        for q in (self.Q, "VM 목록", "esx08 장애 원인 분석", "sc-fill01 알림 있어?", "분산 방화벽 정책 목록 보여줘"):
            with self.subTest(q=q):
                self.assertEqual(backends.nsx_asks_vm_pair(q), getattr(match_route(q), "key", "") == "dfw_between", q)

    def test_one_object_keeps_its_route(self):
        from brcm_mcp.handover import pre_route, VM_PAIR
        for src, q, args in (("logs_incident", "esx11 응답없음 원인 분석", {"name": "esx11"}),
                             ("ops_query", "ks-ops 1시간 전부터 느려졌어", {"name": "ks-ops"}),
                             ("vcenter_query", "sc-fill01 VM 사양 알려줘", {"name": "sc-fill01"})):
            with self.subTest(q=q):
                self.assertNotIn(("nsx_query", VM_PAIR), pre_route(src, q, args, None, self.MOUNTED))

    def test_traffic_asked_of_operations_for_networks_by_name_stays_there(self):
        # AGENT-INSTRUCTIONS (admin 12-01): NI named -> ni_query; about the rules -> nsx_query. Not named -> ni_query for a plain record (admin 12-24).
        from brcm_mcp.handover import pre_route, VM_PAIR
        mounted = self.MOUNTED | {"ni_query"}
        for q in ("NI web-01 통신 db-01 빼고", "NI 에서 web-01 과 db-01 통신 지난 7일", "Operations for Networks web-01 과 db-01 트래픽 보여줘",
                  "NI web-01 과 db-01 통신 확인해줘", "NI web-01 과 db-01 마지막 통신 언제야",
                  "web-01 과 db-01 통신 지난 7일", "web-01 통신 db-01 빼고", "지난주 web-01 과 db-01 통신 보여줘", "web-01 과 db-01 최근 24시간 통신", "web-01 과 db-01 최근 30분 통신", "web-01 과 db-01 지난 24시간 동안 주고받은 통신", "어제부터 web-01 과 db-01 통신 기록", "web-01 과 db-01 트래픽 보여줘", "web-01 과 db-01 통신량 얼마나",
                  "web-01 과 db-01 가장 많이 통신한 포트", "web-01 과 db-01 어느 포트로 통신했어", "web-01 VM and db-01 VM traffic last 7 days"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ni_query", q, {"request": q}, None, mounted), [])
        for q in ("web-01 과 db-01 통신", "web-01 과 db-01 통신 확인해줘", "web-01 과 db-01 통신 돼?", "web-01 과 db-01 통신 가능해?", "web-01 과 db-01 통신 막혔어?", "web-01 과 db-01 통신 허용돼?",
                  "어제부터 web-01 과 db-01 통신 안 돼", "지난주 web-01 과 db-01 통신 차단 기록", "web-01 과 db-01 통신 규칙 이력", "web-01 과 db-01 통신 ACL 기록", "오늘 web-01 과 db-01 통신 열어줘", "web-01 과 db-01 통신 보안 그룹 기록",
                  "web-01 과 db-01 통신 정책 빼고", "NI web-01 과 db-01 통신 왜 안 돼?", "NI web-01 과 db-01 통신 차단됐어?",
                  "NI web-01 과 db-01 통신에 문제가 있는지 확인해봐", "NI web-01 과 db-01 통신 막혔어?", "NI web-01 과 db-01 통신 막혀 있어?", "NI web-01 과 db-01 통신 막는 거 있어?",
                  "NI web-01 과 db-01 통신 DFW 확인", "NI web-01 과 db-01 통신 룰 확인", "NI web-01 과 db-01 통신 ACL", "NI web-01 과 db-01 통신 거부된 거",
                  "NI web-01 과 db-01 통신 거절됐어?", "NI web-01 과 db-01 통신 드롭 확인", "NI web-01 VM 과 db-01 VM 통신 blocked", "NI web-01 과 db-01 통신 denied",
                  "NI web-01 과 db-01 통신 돼?", "NI web-01 과 db-01 통신 되는지 확인", "NI web-01 과 db-01 통신 오류", "NI web-01 과 db-01 통신 장애"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ni_query", q, {"request": q}, None, mounted), [("nsx_query", VM_PAIR)])
        q = "NI web-01 과 db-01 통신 지난 7일"
        self.assertEqual(pre_route("vcenter_query", q, {"request": q}, None, mounted), [("nsx_query", VM_PAIR)])     # only a call to ni_query

    def test_whether_two_names_are_blocked_is_the_rules(self):
        # #1196 (159, 12-24): ni_query(name=brcm-mcp01, peer=ks-ops) "사이 막혔어?" was told that there is no record of the two talking.
        from brcm_mcp.handover import pre_route, VM_PAIR
        mounted = self.MOUNTED | {"ni_query"}
        for q in ("brcm-mcp01 과 ks-ops 사이 막혔어?", "brcm-mcp01 과 ks-ops 사이 막혀 있어?", "brcm-mcp01 과 ks-ops 사이 막힌 거야?", "brcm-mcp01 과 ks-ops 차단됐어?",
                  "brcm-mcp01 과 ks-ops 방화벽에 걸려?"):
            for src in ("ni_query", "vcenter_query"):
                with self.subTest(q=q, src=src):
                    self.assertEqual(pre_route(src, q, {"request": q, "name": "brcm-mcp01", "peer": "ks-ops"}, None, mounted), [("nsx_query", VM_PAIR)])
        for q in ("어제 brcm-mcp01 과 ks-ops 사이 막혔어?", "brcm-mcp01 과 ks-ops 사이 막힌 기록", "brcm-mcp01 과 ks-ops 사이 가장 많이 막힌 포트", "brcm-mcp01 통신 ks-ops 빼고",
                  "NI 에서 brcm-mcp01 과 ks-ops 사이 막혔어?", "brcm-mcp01 과 ks-ops 통신 지난 7일"):
            with self.subTest(q=q):
                self.assertEqual(pre_route("ni_query", q, {"request": q}, None, mounted), [])

    def test_without_nsx_mounted_it_stays(self):
        from brcm_mcp.handover import pre_route, VM_PAIR
        self.assertNotIn(("nsx_query", VM_PAIR),
                         pre_route("vcenter_query", self.Q, {}, None, {"vcenter_query", "ops_query"}))

    def test_a_gateway_that_works_is_a_clue_not_a_reason_to_stay(self):
        # #383 (159, 2026-11-11): the proposer's sentence. "게이트웨이" kept it out of the two-VM check, so no tool
        # handed it over and nsx_query answered it with the gateway list. nsx_asks_vm_pair is nsx's own route decision.
        from brcm_mcp.handover import pre_route, VM_PAIR
        q = ("sc-fill01 VM 이 통신이 안돼. 게이트웨이(G/W)로는 통신이 되는데 sc-fill01 과 sc-mig01 VM 끼리 서로 통신이 안되고 있어. "
             "점검해줘")
        for src in ("vcenter_query", "ops_query", "logs_query"):
            with self.subTest(src=src):
                self.assertEqual(pre_route(src, q, {"request": q}, None, self.MOUNTED), [("nsx_query", VM_PAIR)])
        self.assertEqual(pre_route("nsx_query", q, {}, None, self.MOUNTED), [])
        # a gateway that fails, or the gateway's own questions, stay where they were sent
        for q in ("sc-fill01 VM 과 sc-mig01 VM 이 게이트웨이로 통신이 안 돼", "게이트웨이 목록 보여줘"):
            with self.subTest(q=q):
                self.assertNotIn(("nsx_query", VM_PAIR),
                                 pre_route("vcenter_query", q, {"request": q}, None, self.MOUNTED))


class TestAFullLogPartitionIsADocumentQuestion(unittest.TestCase):
    """#513 (159, 11-11): "/storage/log 가 꽉 찼어" went to logs_query on the word 로그 -- before vCenter was even asked --
    and came back as "전체 106217372줄 중 1~10번째 줄" of every host, which the model read as the cause. vCenter's own
    answer to the bare symptom was its "로그·이벤트" refusal. The fix is in the documents (KB 313077 "vCenter log disk
    exhaustion or /storage/log full"), and vCenter opens it when the same words are asked as a fix question."""

    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"}

    def test_the_symptom_goes_to_the_documents_from_every_tool(self):
        from brcm_mcp.handover import LOG_DISK, pre_route
        for q in ("/storage/log 가 꽉 찼어", "vCenter /storage/log 용량 부족", "로그 파티션 공간 부족", "로그 디스크가 가득 찼어",
                  "vcsa /storage/log 100%", "esx08 scratch 파티션 꽉 찼어", "storage log full"):
            for source in ("vcenter_query", "logs_query", "logs_incident", "ops_query", "nsx_query"):
                with self.subTest(q=q, source=source):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [("vcenter_query", LOG_DISK)])
        q = "NSX Manager /var/log 가 꽉 찼어"           # NSX's own partition: NSX's documents
        self.assertEqual(pre_route("logs_query", q, {"request": q}, None, self.MOUNTED), [("nsx_query", LOG_DISK)])

    ALL = ("vcenter_query", "logs_query", "logs_incident", "ops_query", "nsx_query")

    def test_the_attributive_and_the_figure_that_is_full_are_the_symptom_too(self):
        # R528-3: "꽉 찬 원인" stayed a log search (찬 was not among 찼·참·차), and a figure word hid "100%".
        from brcm_mcp.handover import LOG_DISK, asks_log_disk, pre_route
        for q in ("/storage/log 가 꽉 찬 원인", "/storage/log 꽉 찬 것 같아", "로그 디스크가 가득 찬 상태야", "/storage/log 사용률 100%",
                  "로그 디스크 사용량이 꽉 찼어", "/storage/log 남은 공간이 부족해"):
            for source in self.ALL:
                with self.subTest(q=q, source=source):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [("vcenter_query", LOG_DISK)])
        for q in ("/storage/log 사용률 보여줘", "/storage/log 얼마나 남았어", "/storage/log 사용량 보여줘", "로그 디스크 사용량 추이",
                  "/storage/log 사용률 1100%"):
            with self.subTest(q=q):
                self.assertFalse(asks_log_disk(q))

    def test_each_word_group_that_makes_the_symptom_is_needed(self):
        # One sentence per branch, so dropping a branch fails here (R528-9: the bare-로그 branch and the 용량·공간 words
        # could be deleted with every test green).
        from brcm_mcp.handover import asks_log_disk, asks_for_log_lines
        for q in ("로그가 꽉 찼어", "로그가 가득 찼어", "로그 꽉 참", "로그 용량이 부족해", "로그 공간 부족", "로그 용량 모자라",      # 로그 itself
                  "/storage/log 남은 공간이 없어", "로그 파티션 공간이 없어", "로그 디스크 용량 없음",                               # 용량·공간 + 없
                  "vCenter log partition is full",
                  "/var/log 가 꽉 찼어", "/var/log/ 가 꽉 찼어", "/scratch 가 꽉 찼어", "scratch 파티션 부족", "storage log full",
                  "log disk exhausted", "the log volume is full", "로그 볼륨 확장", "로그 저장소 증설", "로그 저장 공간이 부족해",
                  # #659 G-9: "다 찼어" without 꽉·가득.
                  "/storage/log 다 찼어", "로그 파티션이 다 찼어", "로그 저장소가 다 찼어"):
            with self.subTest(q=q):
                self.assertTrue(asks_log_disk(q))
                self.assertFalse(asks_for_log_lines(q))

    def test_da_with_another_verb_is_not_full(self):
        # #659 G-9: "다" takes the filled forms only -- "다 차단", "다 찾아", and (review R750-1) "다 참조/참고", "다 찬찬히"
        # are other verbs; from logs_query these are log analyses, not the partition's documents.
        from brcm_mcp.handover import LOG_DISK, asks_log_disk, pre_route
        others = ("로그가 다 차단됐어", "esx08 로그 다 찾아봐", "esx08 로그 다 참조해서 원인 알려줘", "관련 로그 다 참고해서 장애 원인 분석해줘",
                  "vcenter 로그 다 참조해서 원인 분석", "로그 다 참고해서 정리해줘", "esx08 로그 다 찬찬히 봐줘", "로그 다 참석자 기록",
                  "로그 다 찬성 의견")
        for q in others:
            with self.subTest(q=q):
                self.assertFalse(asks_log_disk(q))
                self.assertNotIn(("vcenter_query", LOG_DISK), pre_route("logs_query", q, {}, None, self.MOUNTED))
        # The filled forms the first cut missed (R750-6) are the symptom.
        for q in ("/storage/log 가 다 차서 vCenter 서비스가 안 올라와", "로그 파티션 다 차 있어", "로그 디스크가 다 차버렸어",
                  "로그 파티션이 다 찹니다", "/storage/log 다 찼어", "로그 파티션이 다 찬 상태야"):
            with self.subTest(q=q):
                self.assertTrue(asks_log_disk(q))

    def test_a_search_for_lines_that_say_full_stays_a_log_search(self):
        # R528-1: 로그 and a full word anywhere, or any /var/log/<file> path, took these from logs_query itself.
        from brcm_mcp.handover import LOG_DISK, asks_for_log_lines, asks_log_disk, log_store_space, pre_route
        stolen = ("어제 disk full 로그 있어?", "esx08 디스크 full 로그", "데이터스토어가 꽉 찼어 로그 확인해줘", "데이터스토어 full 로그",
                  "vsanDatastore 용량 부족 로그 있어?", "디스크가 꽉 찼다는 로그 있어?", "어젯밤 esx08 꽉 찼다는 로그",
                  "vpxd 로그 full scan 메시지", "esx08 heap full 로그 원인", "감사 로그가 가득 찼어",
                  "/var/log/hostd.log 에 full 이라는 말 있어?", "esx08 /var/log/vmkernel.log 에 datastore full 메시지 있어?",
                  "/var/log 삭제 로그 있어?", "/var/log/vmware/vpxd 로그 용량", "로그 꽉 찼다는 알림 원인")
        more = ("/storage/log 가 꽉 찼다는 로그 나왔어?", "/storage/log full 이라는 로그 찍혔어?", "로그 디스크 full 로그 찾아줘",
                "/storage/log 꽉 찼다는 메시지 있어?", "esx08 logs full of errors",
                # one sentence per way of asking for lines, each the only reason here
                "/storage/log 가 꽉 찼다는 로그", "/storage/log 꽉 찼다는 메시지", "/storage/log full 이라는 문구",
                "/storage/log full 메시지 있어?", "audit 로그가 꽉 찼어", "이벤트 로그가 가득 찼어",
                "/var/log/vmware/vpxd/vpxd.log 용량 부족", "/var/log/vmware 에서 오류 로그 보여줘", "esx08 로그 보여줘",
                "syslog 서버 디스크 full 오류 로그", "/storage/log 가 꽉 찼는데 로그 보여줘")
        for q in stolen + more:
            with self.subTest(q=q):
                self.assertFalse(log_store_space(q))
                self.assertFalse(asks_log_disk(q))
                self.assertTrue(asks_for_log_lines(q))
                for source in self.ALL:
                    self.assertNotIn(LOG_DISK, [w for _, w in pre_route(source, q, {"request": q}, None, self.MOUNTED)])
                # What main answered: the lines (an alert named with them: the alert and its logs first), and the
                # logs tool the model chose keeps the call.
                first = ("logs_incident", "alert+logs") if "알림" in q else ("logs_query", "log lines")
                self.assertEqual(pre_route("vcenter_query", q, {"request": q}, None, self.MOUNTED)[0], first)
                self.assertEqual(pre_route("logs_query", q, {"request": q}, None, self.MOUNTED), [])

    def test_a_figure_stays_put_and_a_fix_question_takes_the_same_road(self):
        from brcm_mcp.handover import LOG_DISK, asks_for_log_lines, log_disk_question, pre_route
        # A figure about the partition: neither the fix documents nor a search of the lines.
        q = "/storage/log 사용량 보여줘"
        self.assertFalse(asks_for_log_lines(q))
        for source in self.ALL:
            self.assertNotIn(LOG_DISK, [w for _, w in pre_route(source, q, {"request": q}, None, self.MOUNTED)])
        # A fix question is the same road from every tool, vcenter_query included (R528-2): left to the plain how-to
        # route, or to vcenter_query itself, "/storage/log 정리 방법" ended in vCenter's "call ops_query" refusal.
        for q in ("/storage/log 정리 방법", "/storage/log 늘리는 방법", "/storage/log 비우는 방법", "/storage/log 용량 부족 해결 방법",
                  "로그 볼륨 확장 방법", "log disk exhausted 해결"):
            for source in self.ALL:
                with self.subTest(q=q, source=source):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [("vcenter_query", LOG_DISK)])
        # How it is asked: the symptom as a fix question, a /storage/log fix question with its product, the rest as said.
        self.assertEqual(log_disk_question("/storage/log 가 꽉 찼어", "vcenter_query"), "/storage/log 가 꽉 찼어 해결 방법")
        self.assertEqual(log_disk_question("/storage/log 정리 방법", "vcenter_query"), "vCenter /storage/log 정리 방법")
        self.assertEqual(log_disk_question("VCSA /storage/log 정리 방법", "vcenter_query"), "VCSA /storage/log 정리 방법")
        # With a symptom word the search already finds a /storage/log article (KB 323922); "vCenter" moved it to another partition's.
        self.assertEqual(log_disk_question("/storage/log 용량 부족 해결 방법", "vcenter_query"), "/storage/log 용량 부족 해결 방법")
        self.assertEqual(log_disk_question("esx08 scratch 파티션 늘리는 방법", "vcenter_query"), "esx08 scratch 파티션 늘리는 방법")
        self.assertEqual(log_disk_question("NSX Manager /var/log 정리 방법", "nsx_query"), "NSX Manager /var/log 정리 방법")
        # Without the documents' tool nothing moves to it.
        q = "/storage/log 가 꽉 찼어"
        self.assertNotIn(LOG_DISK, [w for _, w in pre_route("logs_query", q, {"request": q}, None, {"logs_query", "ops_query"})])

    def test_only_the_tools_a_question_is_asked_of(self):
        # R528-6: `request` is an argument of logs_correlate, ops_get_metric and ops_top_n too.
        from brcm_mcp.handover import LOG_DISK, pre_route
        mounted = self.MOUNTED | {"logs_correlate", "ops_get_metric", "ops_top_n"}
        for q in ("/storage/log 가 꽉 찼어", "/storage/log 정리 방법"):
            for source in ("logs_correlate", "ops_get_metric", "ops_top_n", "logs_patterns", "vcenter_server_info"):
                with self.subTest(q=q, source=source):
                    self.assertNotIn(LOG_DISK, [w for _, w in pre_route(source, q, {"request": q}, None, mounted)])

    def test_the_new_patterns_stay_linear(self):
        # R528-4: "로그" + 32,000 spaces took 23 seconds in `로그\s*(?:를|들)?\s*(...)`. Every pattern added here, on 100,000
        # characters of what each one backtracks over.
        import time
        from brcm_mcp.handover import asks_for_log_lines, asks_log_disk, log_disk_question, log_store_space
        n = 100_000
        cases = {"로그+spaces": "로그" + " " * n + "x", "로그 repeated": "로그 " * (n // 3), "로그가 repeated": "로그가 " * (n // 4),
                 "slashes": "/" * n, "/var/log/ repeated": "/var/log/" * (n // 9), "storage spaces": "storage" + " " * n + "x",
                 "storage repeated": "storage " * (n // 8) + "log", "꽉+spaces": "/storage/log 꽉" + " " * n + "x",
                 "용량+spaces": "로그 용량" + " " * n + "x", "용량 repeated": "로그 " + "용량 " * (n // 3), "scratch+spaces": "scratch" + " " * n,
                 "저장+spaces": "로그 저장" + " " * n + "x", "100+spaces": "/var/log 100" + " " * n + "x", "메시지+spaces": "메시지" + " " * n + "x",
                 "log+spaces": "log" + " " * n + "x", "log repeated": "log " * (n // 4), "몇+spaces": "/storage/log 몇" + " " * n,
                 "감사 repeated": "감사 " * (n // 3) + "로그가 꽉 찼어", "다는+spaces": "로그 꽉 찼" + " " * n + "다는",
                 # second round (R528-10..13)
                 "show repeated": "show " * (n // 5), "show+long": "show " + "a" * n + " logs", "any logs repeated": "any logs " * (n // 9),
                 "로그+spaces+?": "로그" + " " * n + "?", "로그 ? repeated": "로그 ?" * (n // 4), "알림+spaces": "/storage/log 알림" + " " * n + "x", "파드 repeated": "파드 " * (n // 3) + "로그가 꽉 찼어",
                 "알림 어떻게 repeated": "/storage/log 알림 어떻게 " * (n // 22),
                 "알림 repeated": "/storage/log 알림 " * (n // 16), "공간+spaces": "/storage/log 공간" + " " * n + "x",
                 "store repeated": "/storage/log " * (n // 13) + "꽉 찼어", "로그 디스크 repeated": "로그 디스크 " * (n // 7),
                 "log lines spaces": "log" + " " * n + "lines", "logs+spaces": "logs" + " " * n + "x", "있+repeated": "알림 있어 " * (n // 6)}
        for name, text in cases.items():
            with self.subTest(case=name):
                began = time.process_time()
                log_store_space(text), asks_log_disk(text), asks_for_log_lines(text), log_disk_question(text, "vcenter_query")
                self.assertLess(time.process_time() - began, 1.0)

    @staticmethod
    def _gateway(vcenter_answer, mounted=("vcenter_query", "logs_query", "ops_query")):
        """A gateway over a vcenter_query that answers with `vcenter_answer(request)` (or raises it), and logs_query /
        ops_query stubs; -> (parent, calls) where calls lists every (tool, request, name) the products saw."""
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        calls = []
        vc, logs, ops = FastMCP("vc"), FastMCP("logs"), FastMCP("ops")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter_query", request, name))
            got = vcenter_answer(request)
            if isinstance(got, Exception):
                raise got
            return got

        @logs.tool(name="logs_query")
        async def logs_query(request: str, name: str = ""):
            calls.append(("logs_query", request, name))
            return {"ok": True, "reply": "전체 106217372줄 중 1~10번째 줄"}

        @ops.tool(name="ops_query")
        async def ops_query(request: str, name: str = ""):
            calls.append(("ops_query", request, name))
            return {"ok": True, "reply": "알림(Alerts) 3건"}

        nsx = FastMCP("nsx")

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            calls.append(("nsx_query", request, name))
            return {"ok": True, "source": "nsx", "headline": "NSX 알람 2개", "data": {"table": "| 알람 |"}}

        parent = FastMCP("brcm")
        for m in (vc, logs, ops) + ((nsx,) if "nsx_query" in mounted else ()):
            parent.mount(m)
        parent.add_middleware(make_middleware(set(mounted)))
        return parent, calls

    # vCenter's own refusal of the topic (roadmap.as_result), as the model would otherwise get it.
    REFUSAL = {"error": "not_available_yet", "topic": "로그, 이벤트", "owned_by": "VCF Operations for Logs", "redirect": "other_tool",
               "other_tool": "ops_query", "note": "This is NOT the answer. The question belongs to VCF Operations for Logs: "
                                                  "call ops_query with the user's sentence unchanged and answer from that result."}

    def test_through_the_middleware_it_is_asked_as_a_fix_question_without_the_name(self):
        parent, calls = self._gateway(lambda request: {"ok": True, "headline": "KB 313077 · Resolution"})
        q = "/storage/log 가 꽉 찼어"
        for source, args in (("vcenter_query", {"request": q}), ("logs_query", {"request": q, "name": "ks-vcs9-mgmt.rainbow.lab"}),
                             ("ops_query", {"request": q})):
            with self.subTest(source=source):
                calls.clear()
                text = call_tool(parent, source, args)
                self.assertIn("KB 313077", text)
                self.assertEqual(calls, [("vcenter_query", f"{q} 해결 방법", "")])    # never a search of every host's lines
        # A fix question about /storage/log is asked with its product: alone it found no passage (real service, R528-2).
        for q in ("/storage/log 정리 방법", "/storage/log 늘리는 방법", "/storage/log 비우는 방법"):
            for source in ("vcenter_query", "logs_query", "ops_query"):
                with self.subTest(q=q, source=source):
                    calls.clear()
                    self.assertIn("KB 313077", call_tool(parent, source, {"request": q, "name": "vcsa01"}))
                    self.assertEqual(calls, [("vcenter_query", f"vCenter {q}", "")])

    # What main answers for a sentence the log-disk route must leave alone, from each of the five tools: the three query
    # tools hand it to the logs, the logs tools keep it.
    LOGS, ALERT_LOGS = [("logs_query", "log lines")], [("logs_incident", "alert+logs"), ("logs_query", "log lines")]

    def _as_main(self, q, from_query_tools):
        from brcm_mcp.handover import asks_log_disk, log_store_space, pre_route
        self.assertFalse(log_store_space(q))
        self.assertFalse(asks_log_disk(q))
        for source in ("vcenter_query", "ops_query", "nsx_query"):
            self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), from_query_tools, source)
        for source in ("logs_query", "logs_incident"):
            self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [], source)

    def test_a_sentence_with_an_alert_word_goes_where_main_sends_it(self):
        # R528-10: with a storage word these went to the documents from four tools and to Operations' alert list from
        # logs_query. main (3dd9c04 and after): the alert and its logs from the query tools, the logs tools keep the call.
        # R528-15: the second cut kept "…알림이 떴어" as the symptom by its wording, and "알림 떴나?", "발생 여부", "뜬 장비 알려줘"
        # went with it -- so every alert sentence that does not ask what to do is main's again.
        from brcm_mcp.handover import pre_route
        for q in ("로그 디스크가 꽉 찼다는 알림 있어?", "로그 디스크 꽉 찼다는 알림 있어?", "로그 디스크 full 알림의 관련 로그",
                  "로그 디스크 공간 부족 알림 관련 로그 알려줘", "로그 디스크 공간 부족 알림 관련 로그 봐줘", "로그 디스크 공간 부족 알림 목록",
                  "로그 디스크 공간 부족 알림 몇 건이야", "로그 디스크 공간 부족 알림 언제 떴어", "vCenter log disk exhaustion 알림 상세",
                  "심각 알림 중에 로그 디스크 꽉 찼다는 거 있어?", "진행 중인 알림 보여줘 로그 파티션 부족 포함", "로그 디스크 사용률 100% 알림",
                  "로그 파티션 공간 부족 알림", "로그 디스크가 꽉 찼다는 알림", "/storage/log 가 꽉 찼다는 알람", "log disk full alert",
                  "로그 디스크 꽉 찼다는 알림이 떴는데 목록 보여줘", "로그 꽉 찼다는 알림 원인",
                  # told, not asked: main's too (R528-15)
                  "로그 디스크가 꽉 찼다는 알림이 떴어", "/storage/log 공간 부족 알람이 떠", "로그 파티션 부족 알림이 발생했어",
                  "로그 디스크 꽉 찼다고 알림이 울려", "로그 디스크 공간 부족 알림이 떴다가 사라졌어", "로그 디스크 공간 부족 알림이 뜨는데 무시해도 돼?",
                  # the reviewer's fourteen
                  "로그 디스크 공간 부족 알림 떴어?", "로그 디스크 공간 부족 알림 떴나?", "로그 디스크 공간 부족 알림 떴는지 봐줘",
                  "로그 디스크 공간 부족 알림 떴는지 확인해줘", "로그 디스크 공간 부족 알림 발생했어?", "로그 디스크 공간 부족 알림 발생 여부",
                  "로그 디스크 공간 부족 알림 발생 건수", "로그 디스크 공간 부족 알림 발생 시각", "로그 디스크 공간 부족 알림 발생한 vCenter 어디야",
                  "로그 디스크 공간 부족 알림 뜬 장비 알려줘", "로그 디스크 공간 부족 알림 뜬 호스트", "로그 디스크 공간 부족 알림 떴던 날짜",
                  "어제 로그 디스크 공간 부족 알림 떴었어?", "/storage/log 꽉 찼다는 알람 떴어?"):
            with self.subTest(q=q):
                self._as_main(q, self.ALERT_LOGS)
        # R528-17: nor when it has a word for what to do -- 조치·해결·어떻게 are also how an alert's own state is asked
        # ("해결됐어?", "조치 이력", "어떻게 됐어"), so the route leaves every alert sentence alone. The destinations are main's
        # (f408b1b), read from its pre_route; they differ by sentence, and are the same here.
        for q in ("로그 디스크 공간 부족 알림 해결됐어?", "로그 디스크 공간 부족 알림 해결됐는지 확인", "로그 디스크 공간 부족 알림 해결된 것 보여줘",
                  "로그 디스크 공간 부족 알림 해결 여부", "로그 디스크 공간 부족 알림 미해결 건수", "로그 디스크 공간 부족 알림 중 해결 안 된 것",
                  "해결 안 된 로그 디스크 공간 부족 알림 목록", "로그 디스크 공간 부족 알림 해결한 사람", "로그 디스크 공간 부족 알림 해결 시각",
                  "/storage/log 꽉 찼다는 알람 아직 해결 안 됐어?", "로그 디스크 공간 부족 알림 조치 이력", "로그 디스크 공간 부족 알림 조치 현황",
                  "로그 디스크 공간 부족 알림 조치했어?", "로그 디스크 공간 부족 알림 조치 완료됐어?", "로그 디스크 공간 부족 알림 대처 현황",
                  "로그 디스크 공간 부족 알림 대처 방안", "/storage/log full 알람 조치됐는지 봐줘", "로그 디스크 사용률 100% 알림 조치",
                  "로그 디스크 공간 부족 알림 어떻게 됐어", "로그 디스크 공간 부족 알림 어떻게 됐는지 알려줘",
                  "로그 디스크 공간 부족 알림이 떴어요 대처법 알려줘", "로그 디스크 공간 부족 알림 떴는데 해결해줘"):
            with self.subTest(q=q):
                self._as_main(q, self.ALERT_LOGS)
        # A fix asked about the alert: on main every tool keeps the call, and so here.
        for q in ("로그 디스크 공간 부족 알림 조치 방법", "로그 디스크 공간 부족 알림 해결 방법", "로그 디스크 꽉 찼다는 알림 떴어 어떻게 해",
                  "로그 디스크 공간 부족 알림이 떴어 어떻게 해", "로그 디스크 공간 부족 알림이 떴는데 조치 방법",
                  "/storage/log 꽉 찼다는 알람 떴는데 어떻게 해결해", "로그 디스크 공간 부족 알림 뜨면 하는 법"):
            with self.subTest(q=q):
                self._as_main(q, [])
        # main's own rungs decide the rest: an object's alert list from logs_query, NSX's subject from vcenter_query and ops_query.
        from brcm_mcp.handover import asks_log_disk
        for q, by_tool in (("esx08 scratch 파티션 부족 알림 해결됐어?", {"logs_query": [("ops_query", "alert list")]}),
                           ("NSX Manager 로그 파티션 부족 알람 해결됐어?",
                            {"vcenter_query": [("nsx_query", "nsx subject")], "ops_query": [("nsx_query", "nsx subject")],
                             "nsx_query": self.ALERT_LOGS})):
            self.assertFalse(asks_log_disk(q))
            for source in self.ALL:
                with self.subTest(q=q, source=source):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), by_tool.get(source, []))

    def test_a_kubernetes_sentence_without_a_storage_word_is_about_that_workloads_logs(self):
        # R528-16: "파드 로그가 꽉 찼어 원인" went to vCenter's documents on 로그 + 꽉 찼어.
        from brcm_mcp.handover import LOG_DISK, pre_route
        for q in ("파드 로그가 꽉 찼어", "파드 로그가 꽉 찼어 원인", "CrashLoopBackOff 원인 로그가 가득 찼어", "Supervisor 로그가 꽉 찼어 원인"):
            with self.subTest(q=q):
                self._as_main(q, self.LOGS)
        # With the storage named it is the partition, Kubernetes word or not; and without the Kubernetes word nothing changed.
        for q in ("Supervisor 로그 파티션 꽉 찼어", "로그가 꽉 찼어"):
            for source in self.ALL:
                with self.subTest(q=q, source=source):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [("vcenter_query", LOG_DISK)])

    def test_an_alarm_said_as_a_warning_and_the_english_plural(self):
        # #659 G-10 (#630): 경보 is an alert word like 알림 (main's answer for an alert sentence), "logs" as the last word asks for
        # the lines, and the plural "logs partition is full" is the partition.
        from brcm_mcp.handover import LOG_DISK, pre_route
        for q in ("로그 파티션 부족 경보가 울려", "로그 파티션 부족 경보가 떴어", "/storage/log 꽉 찼다는 경보"):
            with self.subTest(q=q):
                self._as_main(q, self.ALERT_LOGS)
        self._as_main("log partition full logs", self.LOGS)
        # Not 경고 -- a log level the alert routes do not count, so left out here it fell to a search of the lines (A's review
        # R760b-1) -- and not logs that are what filled the partition (R760b-2): the documents, as on main.
        for q in ("로그 파티션 부족 경고가 떴어", "vCenter 에 로그 디스크 꽉 찼다는 경고가 떠요", "로그 파티션이 꽉 찼다고 경고가 나와",
                  "/storage/log 가 꽉 찼다는 경고가 떴는데 해결 방법 알려줘", "/storage/log is full of logs",
                  "why is the log partition full of audit logs", "/var/log full because of hostd logs",
                  "/storage/log is full of core dumps and logs",
                  "logs partition is full", "the logs volume is full"):
            for source in self.ALL:
                with self.subTest(q=q, source=source):
                    self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [("vcenter_query", LOG_DISK)])

    def test_a_storage_word_does_not_turn_a_search_for_lines_into_the_symptom(self):
        # R528-12
        for q in ("지난 1시간 로그 파티션 부족 로그", "esx08 로그 디스크 full 로그 봐줘", "/storage/log 가 꽉 찼는데 vpxd 로그 알려줘",
                  "/storage/log 가 꽉 찼는데 로그 좀 줘", "/storage/log 꽉 찼어 관련 로그?", "search logs for log disk full",
                  "find log lines about /storage/log full", "any logs about log partition being full?", "show logs about log partition full",
                  "get me the logs, log disk is full", "log disk full log lines", "logs saying /storage/log full"):
            with self.subTest(q=q):
                self._as_main(q, self.LOGS)
        # Only the plural: after show/find a single "log" is the storage's own name.
        from brcm_mcp.handover import LOG_DISK, asks_for_log_lines, log_store_space, pre_route
        q = "find the log volume, it is full"
        for source in self.ALL:
            self.assertEqual(pre_route(source, q, {"request": q}, None, self.MOUNTED), [("vcenter_query", LOG_DISK)])
        q = "show log disk usage"                       # a figure: not the documents, not the lines
        self.assertTrue(log_store_space(q))
        self.assertFalse(asks_for_log_lines(q))

    def test_space_in_the_storage_word_is_not_the_symptom(self):
        # R528-13: 공간·용량 inside "로그 저장 공간" or alone after the path said nothing had happened.
        from brcm_mcp.handover import asks_for_log_lines
        # "로그 저장 공간 없어": the 공간 is the storage's name there, so nothing is left to say it is gone -- main's answer, on the
        # careful side (only "… 공간이 부족해", or a 공간 outside the name as in "/storage/log 남은 공간이 없어", is the symptom).
        for q in ("/storage/log 공간", "/storage/log 용량", "로그 파티션 용량 확인", "/scratch/log 용량", "로그 저장 공간 없어", "로그 저장 공간이 없어",
                  "show the log partition"):
            with self.subTest(q=q):
                self._as_main(q, self.LOGS)
        q = "로그 저장 공간 설정"                         # a setting: no log search on main either
        self.assertFalse(asks_for_log_lines(q))
        self._as_main(q, [])

    def test_the_answer_without_a_document_names_the_product_the_sentence_is_about(self):
        # R528-14
        from brcm_mcp.handover import log_disk_no_document, log_disk_unread
        for q, target, product in (("/storage/log 가 꽉 찼어", "vcenter_query", "vCenter"), ("로그 파티션 공간 부족", "vcenter_query", "vCenter"),
                                   ("esx08 scratch 파티션 꽉 찼어", "vcenter_query", "ESXi"), ("/scratch 가 꽉 찼어", "vcenter_query", "ESXi"),
                                   ("/var/log 가 꽉 찼어", "vcenter_query", "ESXi"), ("esx08 로그 디스크 꽉 찼어", "vcenter_query", "ESXi"),
                                   ("vCenter /var/log 가 꽉 찼어", "vcenter_query", "vCenter"),
                                   ("NSX Manager /var/log 가 꽉 찼어", "nsx_query", "NSX"), ("NSX Edge 로그 파티션 꽉 참", "nsx_query", "NSX")):
            for said in (log_disk_no_document(q, target, "no_match")["reply"], log_disk_unread(q, target, "ToolError")["suggested_reply"]):
                with self.subTest(q=q):
                    self.assertIn(f'"{product} log disk full"', said)
                    self.assertEqual(said.count("log disk full"), 1)
                    self.assertEqual("KB 313077" in said, "/storage/log" in q)
        self.assertIn("NSX 연결(brcm-setup check)", log_disk_unread("NSX Manager /var/log 가 꽉 찼어", "nsx_query", "x")["suggested_reply"])

    def test_a_refusal_from_the_documents_tool_is_not_the_answer_and_nothing_goes_round(self):
        # R528-2: where no KB is loaded (or no passage is found) vCenter refuses with "call ops_query", and ops_query
        # with the same words came back to vcenter_query. One honest sentence instead, and no log search either.
        from brcm_mcp.handover import LOG_DISK
        for answer, reason in ((dict(self.REFUSAL), "not_available_yet"), ({"error": "no_match", "note": "call logs_query"}, "no_match"),
                               ({"redirect": "other_tool", "other_tool": "ops_query", "note": "call ops_query"}, "other_tool")):
            parent, calls = self._gateway(lambda request, answer=answer: answer)
            for q in ("/storage/log 가 꽉 찼어", "로그 파티션 공간 부족", "/storage/log 정리 방법", "/storage/log 늘리는 방법",
                      "/storage/log 비우는 방법"):
                for source in ("vcenter_query", "ops_query", "logs_query"):
                    with self.subTest(q=q, source=source, reason=reason):
                        calls.clear()
                        payload = json.loads(call_tool(parent, source, {"request": q}))
                        self.assertEqual([c[0] for c in calls], ["vcenter_query"])       # one call, no logs_query, no ops_query
                        self.assertNotIn("error", payload)
                        self.assertNotIn("redirect", payload)
                        self.assertNotIn("other_tool", payload)
                        text = json.dumps(payload, ensure_ascii=False)
                        for tool in ("ops_query", "logs_query", "vcenter_query` ", "NOT the answer"):
                            self.assertNotIn(tool, text.replace('"asked": "vcenter_query"', ""))
                        self.assertIn("이 서버에는 맞는 문서가 없습니다", payload["reply"])
                        self.assertIn("확인할 곳(Where to check)", payload["reply"])
                        self.assertEqual("KB 313077" in payload["reply"], "/storage/log" in q)
                        self.assertEqual(payload["used"], {"route": LOG_DISK, "asked": "vcenter_query", "returned": reason})
        # A "not found" the documents say themselves is an answer and stands as it is.
        parent, calls = self._gateway(lambda request: {"ok": True, "source": "kb", "headline": "문서에서 해당 내용을 찾지 못했습니다."})
        self.assertIn("문서에서 해당 내용을 찾지 못했습니다.", call_tool(parent, "logs_query", {"request": "/storage/log 가 꽉 찼어"}))

    def test_a_failed_call_is_said_as_a_failure_not_as_no_document(self):
        # R528-11: the KB was loaded and vCenter's session had expired -- "이 서버에는 맞는 문서가 없습니다" with status ok was false.
        from brcm_mcp.handover import LOG_DISK
        secret = "401 for administrator@vsphere.local at vc01.rainbow.lab"
        for answer, kind in ((RuntimeError(secret), "ToolError"),
                             ({"error": "vim_request_failed", "detail": secret, "redirect": "other_tool", "other_tool": "ops_query"},
                              "vim_request_failed")):
            parent, calls = self._gateway(lambda request, answer=answer: answer)
            for q in ("/storage/log 가 꽉 찼어", "/storage/log 정리 방법", "esx08 scratch 파티션 꽉 찼어"):
                for source in ("ops_query", "logs_query") + (() if isinstance(answer, Exception) else ("vcenter_query",)):
                    with self.subTest(q=q, source=source, kind=kind):
                        calls.clear()
                        text = call_tool(parent, source, {"request": q})
                        payload = json.loads(text)
                        self.assertEqual([c[0] for c in calls], ["vcenter_query"])       # no log search instead, no second try
                        self.assertEqual(payload["error"], "query_failed")
                        self.assertNotIn("ok", payload)
                        self.assertNotIn("status", payload)
                        self.assertNotIn("reply", payload)
                        self.assertNotIn("redirect", payload)
                        self.assertNotIn("other_tool", payload)
                        said = payload["suggested_reply"]
                        self.assertTrue(said.startswith(f"문서 도구(vcenter_query) 호출이 실패해 문서를 확인하지 못했습니다(실패: {kind}). "
                                                        "로그 줄 검색으로는 답하지 않았습니다. 확인할 곳(Where to check): vCenter 연결(brcm-setup check), "))
                        self.assertNotIn("문서가 없습니다", text)
                        # #659 G-11: called directly, the tool's own detail stays in `detail` (main returned it as is);
                        # handed over from another tool it does not, and the sentence never carries it.
                        direct = source == "vcenter_query"
                        for leaked in ("401", "administrator", "vc01", "ops_query", "logs_query"):
                            self.assertNotIn(leaked, said)
                            if not direct:
                                self.assertNotIn(leaked, text)
                        self.assertEqual(payload["detail"], f"vcenter_query: {kind}" + (f": {secret}" if direct else ""))
                        self.assertNotIn("other_tool", text.replace(secret, ""))
                        self.assertEqual(payload["used"], {"route": LOG_DISK, "asked": "vcenter_query", "returned": f"failed: {kind}"})
        # Called directly, vcenter_query's own error is the answer, as on main: the gateway did not hand this call over.
        parent, calls = self._gateway(lambda request: RuntimeError(secret))
        for q in ("/storage/log 가 꽉 찼어", "/storage/log 정리 방법"):
            with self.subTest(q=q):
                calls.clear()
                text = call_tool(parent, "vcenter_query", {"request": q})
                self.assertEqual(text, f"Error calling tool 'vcenter_query': {secret}")
                self.assertEqual([c[0] for c in calls], ["vcenter_query"])
        # An error key of odd shape is cut down to a word.
        from brcm_mcp.handover import log_disk_unread
        self.assertEqual(log_disk_unread("/storage/log 가 꽉 찼어", "vcenter_query", "boom: u@vc / " + "x" * 80)["detail"],
                         "vcenter_query: boom_u_vc_" + "x" * 30)
        # #659 G-11, review R750r2-4: a directly called tool's own detail is kept up to DETAIL_KEPT characters.
        from brcm_mcp.handover import DETAIL_KEPT
        long_detail = "d" * (DETAIL_KEPT + 200)
        parent, calls = self._gateway(lambda request: {"error": "vim_request_failed", "detail": long_detail})
        payload = json.loads(call_tool(parent, "vcenter_query", {"request": "/storage/log 가 꽉 찼어"}))
        self.assertEqual(payload["detail"], "vcenter_query: vim_request_failed: " + "d" * DETAIL_KEPT)


class TestAnotherProductsLogPartitionKeepsTheAnswer(unittest.TestCase):
    """#768 G-51 (the admin, 2026-11-21 08:44 -- plans A and C): "VCF Operations 로그 파티션 꽉 찼어" is answered by vCenter's
    documents as before, with one line and two chips added. #760 changed the answer on a judgement of whose partition it
    was and broke vCenter's own sentences twice (R760-1, R760r2-1): here a wrong judgement costs a line and two chips."""

    _gateway = staticmethod(TestAFullLogPartitionIsADocumentQuestion._gateway)
    # vCenter's /storage/log article (KB 313077) and a page that is the product's own.
    VC_PAGE = {"ok": True, "source": "kb", "headline": "KB 313077 · Resolution",
               "data": [{"excerpt": "- To investigate the issue of vCenter Server /storage/space showing as full ..."}],
               "note": "Docs, not this environment. Paste `headline`; translate `excerpt` line by line; add nothing.",
               "next": ["나머지 보여줘", "KB 313077 요약해줘"]}
    OPS_PAGE = {"ok": True, "source": "kb", "headline": "KB 999001 · Resolution",
                "data": [{"excerpt": "- When the VCF Operations log partition is full, clean up /storage/log on each node."}],
                "note": "Docs, not this environment.", "next": ["나머지 보여줘"]}
    CHIP_VC = "vCenter 로그 디스크 정리 방법"

    def setUp(self):
        self._env = {k: os.environ.get(k) for k in ("BRCM_LOG_DISK_OTHER", "VC_MAX_RESPONSE_CHARS", "BRCM_LEDGER_FOLLOW",
                                                    "BRCM_LEDGER_FOLLOW_GROUPS")}
        for k in self._env:
            os.environ.pop(k, None)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _ask(self, answer, q, source="vcenter_query", **args):
        parent, calls = self._gateway(lambda request: answer(request) if callable(answer) else json.loads(json.dumps(answer)))
        return json.loads(call_tool(parent, source, {"request": q, **args})), calls

    def test_which_names_count(self):
        from brcm_mcp.logdiskother import named
        for q, name in (("VCF Operations 로그 파티션 꽉 찼어", "VCF Operations"), ("vROps 로그 디스크 부족", "VCF Operations"),
                        ("Aria Operations for Logs /var/log full", "VCF Operations for Logs"), ("Log Insight 로그 파티션", "VCF Operations for Logs"),
                        ("vRLI 로그 볼륨 공간이 없어", "VCF Operations for Logs"), ("SDDC Manager /var/log 가 꽉 찼어", "SDDC Manager"),
                        ("VCF Automation 로그 디스크", "VCF Automation"), ("슈퍼바이저 /var/log", "Supervisor"), ("VKS의 로그 디스크", "VKS"),
                        ("TKG 클러스터 로그 디스크", "VKS"), ("kubelet 로그 파티션 부족 해결 방법", "kubelet"), ("컨테이너 로그 파티션", "컨테이너"),
                        ("containerd /var/log full", "컨테이너"),
                        # The first name said, when there are two.
                        ("vCenter /storage/log 정리 방법 (Log Insight 로 전송 중, vrops 수집)", "VCF Operations for Logs")):
            with self.subTest(q=q):
                self.assertEqual(named(q)[0], name)
        # A host name's piece is not the product (R760r2-1 ②), nor are vCenter's, ESXi's or NSX's own words.
        for q in ("vks-vc01 /storage/log 정리 방법", "vks-esx01 /scratch 정리 방법", "supervisor-vc /storage/log 가 꽉 찼어",
                  "ks-vks-vcsa 로그 파티션 꽉 찼어", "esx01.vks.local /scratch 꽉 찼어", "vrops-vc01 /storage/log 꽉 찼어",
                  "sddc-manager-vc /storage/log 정리 방법", "container01 /scratch 가 꽉 찼어", "vpxd 로그가 꽉 찼어",
                  "vCenter Server /storage/log 가 꽉 찼어", "NSX Manager /var/log 가 꽉 찼어", "Operations 가 알림을 띄움"):
            with self.subTest(q=q):
                self.assertIsNone(named(q))

    def test_the_answer_is_as_it_was_and_one_line_and_two_chips_are_added(self):
        q = "kubelet 로그 파티션 부족 해결 방법"
        os.environ["BRCM_LOG_DISK_OTHER"] = "off"
        main = {s: self._ask(self.VC_PAGE, q, s) for s in ("vcenter_query", "logs_query", "ops_query")}
        os.environ.pop("BRCM_LOG_DISK_OTHER")
        for source in ("vcenter_query", "logs_query", "ops_query"):
            with self.subTest(source=source):
                got, calls = self._ask(self.VC_PAGE, q, source)
                self.assertEqual(calls, main[source][1])                    # the same question, to the same tool, once
                before = main[source][0]
                self.assertEqual(got["next"], before["next"] + [self.CHIP_VC, "kubelet 로그 파티션 정리 문서 찾아줘"])
                line = "이 문서는 vCenter 어플라이언스의 로그 파티션 기준입니다. kubelet 의 파티션이면 그 제품 문서를 확인하세요."
                self.assertTrue(got["note"].startswith(before["note"]))
                self.assertTrue(got["note"].endswith("write this line exactly as written: " + line))
                self.assertEqual({k: v for k, v in got.items() if k not in ("next", "note")},
                                 {k: v for k, v in before.items() if k not in ("next", "note")})

    def test_a_page_that_is_not_vcenters_is_not_called_vcenters(self):
        got, _ = self._ask(self.OPS_PAGE, "VCF Operations 로그 파티션 꽉 찼어")
        self.assertTrue(got["note"].endswith("written: VCF Operations 의 파티션이면 그 제품 문서를 확인하세요."))

    def test_the_line_goes_before_the_finished_chips(self):
        # vCenter's lean server writes its chips out in `note` (#236): the line before the list, the chips in it.
        page = dict(self.VC_PAGE, note="End the answer with a blank line, then these lines exactly as written (no other offers, "
                                       "nothing reworded):\n이어서 물어볼 만한 것:\n- 나머지 보여줘\n- KB 313077 요약해줘\n\nDocs, not this environment.")
        got, _ = self._ask(page, "SDDC Manager /var/log 가 꽉 찼어")
        self.assertIn("SDDC Manager 의 파티션이면 그 제품 문서를 확인하세요.\n\n이어서 물어볼 만한 것:\n- 나머지 보여줘\n- KB 313077 요약해줘\n"
                      f"- {self.CHIP_VC}\n- SDDC Manager 로그 파티션 정리 문서 찾아줘\n\nDocs, not this environment.", got["note"])

    def test_without_a_document_the_reply_ends_with_the_line(self):
        refusal = TestAFullLogPartitionIsADocumentQuestion.REFUSAL
        got, calls = self._ask(refusal, "VCF Operations 로그 파티션 꽉 찼어", "logs_query")
        self.assertEqual([c[0] for c in calls], ["vcenter_query"])
        self.assertIn("이 서버에는 맞는 문서가 없습니다", got["reply"])
        self.assertTrue(got["reply"].endswith("\n\nVCF Operations 의 파티션이면 그 제품 문서를 확인하세요."))
        self.assertEqual(got["next"], [self.CHIP_VC, "VCF Operations 로그 파티션 정리 문서 찾아줘"])

    def test_a_wrong_judgement_costs_a_line_and_two_chips_and_a_host_name_nothing(self):
        for q, added in (("vCenter /storage/log 정리 방법 (vrops 수집 끊김)", True), ("VCSA /storage/log 정리 방법 (vrops 수집 끊김)", True),
                         ("vks-vc01 /storage/log 정리 방법", False), ("supervisor-vc /storage/log 가 꽉 찼어", False),
                         ("/storage/log 가 꽉 찼어", False)):
            with self.subTest(q=q):
                os.environ["BRCM_LOG_DISK_OTHER"] = "off"
                before, main_calls = self._ask(self.VC_PAGE, q)
                os.environ.pop("BRCM_LOG_DISK_OTHER")
                got, calls = self._ask(self.VC_PAGE, q)
                self.assertEqual(calls, main_calls)
                self.assertEqual(got["headline"], before["headline"])
                self.assertEqual(got["data"], before["data"])
                self.assertEqual(got != before, added)

    def test_over_the_cap_the_chips_go_then_the_line(self):
        q = "VCF Operations 로그 파티션 꽉 찼어"
        from brcm_mcp.vmtopo import wire_len
        os.environ["BRCM_LOG_DISK_OTHER"] = "off"
        before, _ = self._ask(self.VC_PAGE, q)
        os.environ.pop("BRCM_LOG_DISK_OTHER")
        full, _ = self._ask(self.VC_PAGE, q)
        # The first chip goes first, then the second (the one the line points at), then the line.
        one_chip = {**full, "next": before["next"] + ["VCF Operations 로그 파티션 정리 문서 찾아줘"]}
        no_chips = {**full, "next": before["next"]}
        for limit, want in ((wire_len(full), full), (wire_len(full) - 1, one_chip), (wire_len(one_chip) - 1, no_chips),
                            (wire_len(no_chips) - 1, before)):
            with self.subTest(limit=limit):
                os.environ["VC_MAX_RESPONSE_CHARS"] = str(limit)
                self.assertEqual(self._ask(self.VC_PAGE, q)[0], want)

    def test_switched_off_it_is_main(self):
        from brcm_mcp.handover import LOG_DISK, pre_route
        os.environ["BRCM_LOG_DISK_OTHER"] = "off"
        got, _ = self._ask(self.VC_PAGE, "VCF Operations 로그 파티션 꽉 찼어")
        self.assertEqual(got["next"], self.VC_PAGE["next"])
        self.assertNotIn("write this line", got["note"])
        q = "VCF Operations 로그 파티션 정리 문서 찾아줘"
        self.assertEqual(pre_route("ops_query", q, {"request": q}, None, {"vcenter_query"}), [("vcenter_query", LOG_DISK)])

    def test_the_second_chip_searches_by_the_products_name_and_never_shows_vcenters_article_as_its(self):
        from brcm_mcp.handover import OTHER_LOG_DOCS, pre_route
        q = "VCF Operations 로그 파티션 정리 문서 찾아줘"
        mounted = {"vcenter_query", "ops_query", "logs_query", "logs_incident", "nsx_query"}
        for source in ("vcenter_query", "ops_query", "logs_query", "logs_incident", "nsx_query"):
            with self.subTest(source=source):
                self.assertEqual(pre_route(source, q, {"request": q}, None, mounted), [("vcenter_query", OTHER_LOG_DOCS)])
        # Only the chip's own shape and one of the names: an ESXi host's sentence stays the log partition's documents.
        for other in ("esx08 로그 파티션 정리 문서 찾아줘", "VCF Operations 로그 파티션 정리 방법", "vks-vc01 로그 파티션 정리 문서 찾아줘"):
            with self.subTest(q=other):
                self.assertNotIn(OTHER_LOG_DOCS, [w for _, w in pre_route("vcenter_query", other, {"request": other}, None, mounted)])
        for source in ("vcenter_query", "ops_query", "logs_query"):
            with self.subTest(source=source, page="vcenter's"):
                got, calls = self._ask(self.VC_PAGE, q, source, name="vrops01")
                self.assertEqual(calls, [("vcenter_query", "VCF Operations log disk full 해결 방법", "")])
                self.assertIn("적재된 문서에서 VCF Operations 의 로그 파티션 정리 문서를 찾지 못했습니다.", got["reply"])
                self.assertIn("KB 313077 · Resolution", got["reply"])          # said as the page that was not shown
                self.assertNotIn("data", got)
                # The answer has no question of its own to offer (the page is not this product's): the starting ones.
                from brcm_mcp.starter import STARTERS
                self.assertEqual(got["next"], STARTERS[source.split("_")[0]])
                self.assertEqual(got["used"]["source"], "gateway-log-disk-other")
            with self.subTest(source=source, page="the product's"):
                got, _ = self._ask(self.OPS_PAGE, q, source)
                self.assertEqual(got["headline"], "KB 999001 · Resolution")
                self.assertEqual(got["data"], self.OPS_PAGE["data"])
        # The page found must name the product and the partition: a page about logins with a log FILE in it is not it.
        login = {"ok": True, "source": "kb", "headline": "VCF 9.1 문서 p.7076 · Troubleshooting Supervisor Login Issues",
                 "data": [{"excerpt": "Supervisor ... the full SSO domain ... /var/log/vmware/wcp/wcpsvc.log"}]}
        got, _ = self._ask(login, "Supervisor 로그 파티션 정리 문서 찾아줘")
        self.assertIn("찾지 못했습니다", got["reply"])
        for answer in ({"error": "no_match"}, TestAFullLogPartitionIsADocumentQuestion.REFUSAL):
            with self.subTest(answer=answer):
                got, calls = self._ask(answer, q, "ops_query")
                self.assertEqual([c[0] for c in calls], ["vcenter_query"])
                self.assertIn("찾지 못했습니다", got["reply"])
                self.assertNotIn("redirect", got)
        got, _ = self._ask(lambda request: RuntimeError("session expired"), q, "ops_query")
        self.assertEqual(got["error"], "query_failed")
        self.assertIn("문서가 없다는 뜻은 아닙니다", got["suggested_reply"])
        got, _ = self._ask({"error": "query_failed", "detail": "401"}, q, "ops_query")
        self.assertEqual(got["error"], "query_failed")

    # The page the second chip's search finds in kb/vcenter (KB 440685, the License Server) and vCenter's memory of it, as the
    # product keeps it: the rest of the last document on any sentence it reads as "the rest", the last answer's remedy on
    # "해결 방법". `ask_with_memory` -> (parent, calls).
    UNSEEN = {"ok": True, "source": "kb", "headline": "KB 440685 · Resolution",
              "data": [{"excerpt": "- Broadcom Engineering is aware of this issue ... VCF Operations release."}], "next": ["나머지 보여줘"]}
    _REST = re.compile(r"나머지|다음\s*페이지|계속")

    def _with_memory(self, chip_answer=None, same_page_for="라이선스 서버", mounted=("vcenter_query", "logs_query", "ops_query")):
        memory = {"last": None}

        def vcenter(request):
            if request.endswith("log disk full 해결 방법"):
                page = json.loads(json.dumps(chip_answer if chip_answer is not None else self.UNSEEN))
            elif same_page_for in request:
                # A question of the user's own that vCenter answers with that same page: it is theirs now.
                page = json.loads(json.dumps(self.UNSEEN))
                memory["last"] = page["headline"]
                return page
            elif request.startswith("esx01 상세 정보"):
                return {"error": "not_found", "detail": "esx01"}
            elif request == "Cause 보여줘" and memory["last"]:
                # The same document's other section: not its rest.
                return {"ok": True, "source": "kb", "headline": memory["last"].split(" · ")[0] + " · Cause", "data": [{"excerpt": "- c"}]}
            elif request == "사본 알람 보여줘":
                # A fleet copy's answer (the router set `target`): another vCenter's memory.
                return {"ok": True, "headline": "알람 2개", "data": {"table": "| 알람 |"}, "target": "legacy/ks-vcs7"}
            elif self._REST.search(request) and memory["last"]:
                page = {"ok": True, "source": "kb", "headline": memory["last"].split(" · ")[0] + " · Resolution (이어서)",
                        "data": [{"excerpt": "- the rest"}]}
                return page
            elif re.search(r"해결\s*방법|조치\s*방법", request) and memory["last"]:
                return {"ok": True, "source": "kb", "headline": f"관련 문서 (앞서 본 {memory['last'].split(' · ')[0]} 외)"}
            elif "VM 목록" in request:
                page = {"ok": True, "headline": "VM 188대", "data": {"table": "| VM |"}, "next": ["나머지 보여줘"]}
            else:
                page = json.loads(json.dumps(self.VC_PAGE))
            if isinstance(page, dict) and page.get("headline"):
                memory["last"] = page["headline"]
            return page
        return self._gateway(vcenter, mounted)

    def test_a_remedy_that_is_not_vcenters_to_answer_passes_the_door(self):
        # Review R772r3-1: the door stood before the route was known -- chip, "NSX 알람 보여줘", "해결 방법 알려줘" answered
        # "이어 볼 해결 방법이 없습니다" with NSX never asked (main: NSX's document for its own last question), from either tool;
        # and a remedy Logs answers itself was held the same way. vCenter's memory of the unseen page is not what they read.
        chip, everything = "VCF Operations 로그 파티션 정리 문서 찾아줘", ("vcenter_query", "logs_query", "ops_query", "nsx_query")
        for between, source, q, answers in (("nsx_query", "nsx_query", "해결 방법 알려줘", "nsx_query"),
                                            ("nsx_query", "vcenter_query", "해결 방법 알려줘", "nsx_query"),
                                            ("nsx_query", "ops_query", "조치 방법은?", "nsx_query"),
                                            ("logs_query", "logs_query", "해결 방법 알려줘", "logs_query")):
            with self.subTest(between=between, source=source, q=q):
                parent, calls = self._with_memory(mounted=everything)
                self.assertIn("찾지 못했습니다", json.loads(call_tool(parent, "ops_query", {"request": chip}))["reply"])
                call_tool(parent, between, {"request": "NSX 알람 보여줘" if between == "nsx_query" else "esx08 오류 로그 보여줘"})
                calls.clear()
                got = call_tool(parent, source, {"request": q})
                self.assertEqual([c[0] for c in calls], [answers])
                self.assertNotIn("이어 볼 해결 방법이 없습니다", got)
                self.assertNotIn("440685", got)
        # With NSX mounted too, the remedy vCenter would answer is still held right after the chip.
        for source in ("vcenter_query", "ops_query"):
            with self.subTest(source=source):
                parent, calls = self._with_memory(mounted=everything)
                call_tool(parent, "ops_query", {"request": chip})
                calls.clear()
                got = json.loads(call_tool(parent, source, {"request": "해결 방법 알려줘"}))
                self.assertEqual(calls, [])
                self.assertIn("이어 볼 해결 방법이 없습니다", got["reply"])

    def test_the_rest_of_a_page_that_was_not_shown_is_not_shown_either(self):
        # vCenter keeps the page the gateway set aside as the document to continue, and reads more sentences as "the rest"
        # than asks_for_rest: "VM 나머지 보여줘" showed KB 440685's rest, a page the user never saw (review R772-2).
        parent, calls = self._with_memory()
        call_tool(parent, "vcenter_query", {"request": "VCF Operations 로그 파티션 꽉 찼어"})
        got = json.loads(call_tool(parent, "ops_query", {"request": "VCF Operations 로그 파티션 정리 문서 찾아줘"}))
        self.assertIn("찾지 못했습니다", got["reply"])
        calls.clear()
        # Told by vCenter's own rule for a rest, before it is asked; and asked twice -- the user who got no answer says it again.
        for q in ("나머지 보여줘", "VM 나머지 보여줘", "나머지 더 보여줘", "다음 페이지", "다음 페이지", "계속 보여줘", "나머지 보여줘"):
            with self.subTest(q=q):
                got = json.loads(call_tool(parent, "vcenter_query", {"request": q}))
                self.assertIn("이어서 보여줄 내용이 없습니다", got.get("reply", ""), got)
                self.assertNotIn("(이어서)", json.dumps(got, ensure_ascii=False))
                self.assertIn("KB 440685", got["reply"])
        self.assertEqual(calls, [])                                            # no product was asked
        # The record stays through the gateway's own answers: the remedy is still held.
        self.assertIn("이어 볼 해결 방법이 없습니다", json.loads(call_tool(parent, "vcenter_query", {"request": "해결 방법 알려줘"}))["reply"])
        # vCenter answering the user anything else ends it: its rest is the rest of what the user saw.
        call_tool(parent, "vcenter_query", {"request": "VM 목록 보여줘"})
        got = json.loads(call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"}))
        self.assertEqual(got["headline"], "VM 188대 · Resolution (이어서)")
        calls.clear()
        call_tool(parent, "vcenter_query", {"request": "해결 방법 알려줘"})          # the remedy is vCenter's again too
        self.assertEqual([c[0] for c in calls], ["vcenter_query"])
        # A page that was shown is continued as it always was.
        parent, calls = self._with_memory(chip_answer=self.OPS_PAGE)
        call_tool(parent, "ops_query", {"request": "VCF Operations 로그 파티션 정리 문서 찾아줘"})
        got = json.loads(call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"}))
        self.assertEqual(got["headline"], "KB 999001 · Resolution (이어서)")

    def test_the_rest_right_after_not_found_is_held_whichever_tool_it_comes_to(self):
        # Admin decision of 12-11 (QA of #1026, P2-2): right after the chip's "찾지 못했습니다" a bare "나머지" continues nothing,
        # of whichever tool it is asked -- "NSX 세그먼트 목록" -> chip -> nsx_query "나머지" went on with rows 16~19, and
        # ops_query and logs_query sent it to their own products. No product is asked; said again, it is held again.
        chip, everything = "VCF Operations 로그 파티션 정리 문서 찾아줘", ("vcenter_query", "logs_query", "ops_query", "nsx_query")
        for source in everything:
            with self.subTest(source=source):
                parent, calls = self._with_memory(mounted=everything)
                call_tool(parent, "nsx_query", {"request": "NSX 알람 보여줘"})
                call_tool(parent, "ops_query", {"request": chip})
                calls.clear()
                got = json.loads(call_tool(parent, source, {"request": "나머지 보여줘"}))
                self.assertIn("이어서 보여줄 내용이 없습니다 — 직전 답은", got["reply"])
                self.assertEqual(got["next"], ["KB 440685 보여줘"])
                again = json.loads(call_tool(parent, source, {"request": "나머지 보여줘"}))
                self.assertIn("이어서 보여줄 내용이 없습니다 — 앞서", again["reply"])
                self.assertEqual(calls, [])
        # Where the search found no page there is no page to name, and the bare rest is held the same.
        for source in everything:
            with self.subTest(source=source, found="nothing"):
                parent, calls = self._with_memory(chip_answer={"error": "no_match"}, mounted=everything)
                call_tool(parent, "vcenter_query", {"request": "VM 목록 보여줘"})
                call_tool(parent, "ops_query", {"request": chip})
                calls.clear()
                got = json.loads(call_tool(parent, source, {"request": "나머지 보여줘"}))
                self.assertEqual(got["reply"], "이어서 보여줄 내용이 없습니다 — 직전 답은 VCF Operations 의 로그 파티션 정리 문서를 "
                                               "찾지 못했다는 답이었습니다.")
                self.assertNotIn("440685", json.dumps(got, ensure_ascii=False))
                self.assertNotIn("나머지 보여줘", got.get("next") or [])
                self.assertEqual(calls, [])
        # Away from the chip each product's own paging is as it was: a question answered in between, and its rest is that
        # product's; and a sentence that names what it wants is not the bare one.
        parent, calls = self._with_memory(mounted=everything)
        call_tool(parent, "ops_query", {"request": chip})
        call_tool(parent, "nsx_query", {"request": "NSX 알람 보여줘"})
        calls.clear()
        call_tool(parent, "nsx_query", {"request": "나머지 보여줘"})
        self.assertEqual([c[0] for c in calls], ["nsx_query"])
        parent, calls = self._with_memory(mounted=everything)
        call_tool(parent, "ops_query", {"request": chip})
        calls.clear()
        call_tool(parent, "nsx_query", {"request": "세그먼트 목록 보여줘"})
        self.assertEqual([c[0] for c in calls], ["nsx_query"])
        # What vCenter reads as a rest by its own rule ("1번 나머지 보여줘": a question number before it) is held where it
        # would reach vCenter only: asked of NSX right after the chip it is NSX's sentence.
        for source, held in (("nsx_query", False), ("vcenter_query", True)):
            with self.subTest(source=source, q="1번 나머지 보여줘"):
                parent, calls = self._with_memory(mounted=everything)
                call_tool(parent, "ops_query", {"request": chip})
                calls.clear()
                got = call_tool(parent, source, {"request": "1번 나머지 보여줘"})
                self.assertEqual("찾지 못했다는 답" in got, held, got)
                self.assertEqual([c[0] for c in calls], [] if held else ["nsx_query"])

    def test_what_the_user_read_of_the_page_before_the_chip_decides_its_rest(self):
        # QA of #1026, P1: "seen" compared the document's number alone, so the section the search found (Resolution) passed
        # for the one the user had read (Cause) -- the answer that held the rest offered "KB 440685 나머지 보여줘", and that
        # sentence went on with the second part of the section the gateway had just said it did not show.
        chip = "VCF Operations 로그 파티션 정리 문서 찾아줘"
        # The very section the search found: the user's own page. Held right after the chip, offered by its number, theirs.
        parent, calls = self._with_memory()
        call_tool(parent, "vcenter_query", {"request": "VCF Operations log disk full 해결 방법"})     # KB 440685 · Resolution
        call_tool(parent, "ops_query", {"request": chip})
        got = json.loads(call_tool(parent, "vcenter_query", {"request": "VM 나머지 보여줘"}))
        self.assertIn("이어서 보여줄 내용이 없습니다 — 직전 답은", got["reply"])
        self.assertEqual(got["next"], ["KB 440685 나머지 보여줘"])
        self.assertEqual(json.loads(call_tool(parent, "vcenter_query", {"request": "KB 440685 나머지 보여줘"}))["headline"],
                         "KB 440685 · Resolution (이어서)")
        # Another section of the document read (Cause), the search finding Resolution: what vCenter holds is the section not
        # shown. Its rest is held -- asked bare or with a noun -- and the chip is the section read. Asked by the document's
        # number it is vCenter's where vCenter reads its document from the ledger (that is the section read); where it does
        # not -- the follow off, or the group "doc" not read -- it is held too, and said by its heading the section the
        # search found is what the chip opens (NotFound.chosen_in; QA of #1026, P1 and P3: it went on with the section not
        # shown, and offered Cause). The vCenter here is a script and reads nothing: read, only that it is asked is told.
        from unittest import mock
        from brcm_mcp import logdiskother

        def after_cause(q):
            parent, calls = self._with_memory()
            call_tool(parent, "vcenter_query", {"request": "VCF Operations log disk full 해결 방법"})
            call_tool(parent, "vcenter_query", {"request": "Cause 보여줘"})                          # KB 440685 · Cause
            call_tool(parent, "ops_query", {"request": chip})
            calls.clear()
            return json.loads(call_tool(parent, "vcenter_query", {"request": q})), calls

        by_number = ("KB 440685 나머지 보여줘", "440685 나머지")
        by_heading = ("KB 440685 Resolution 나머지 보여줘", "440685 resolution 나머지")
        for env, doc_from_ledger in (({}, True), ({"BRCM_LEDGER_FOLLOW": "off"}, False), ({"BRCM_LEDGER_FOLLOW_GROUPS": "rest"}, False)):
            with mock.patch.dict(os.environ, env):
                for q in ("나머지 보여줘", "VM 나머지 보여줘") + by_number + by_heading:
                    with self.subTest(q=q, env=env):
                        got, calls = after_cause(q)
                        if doc_from_ledger and q in by_number + by_heading:
                            self.assertEqual([c[0] for c in calls], ["vcenter_query"])
                            continue
                        self.assertIn("이어서 보여줄 내용이 없습니다 — 직전 답은", got.get("reply", ""), got)
                        self.assertEqual(got["next"], ["KB 440685 Resolution 보여줘" if q in by_heading else "KB 440685 Cause 보여줘"])
                        self.assertNotIn("(이어서)", json.dumps(got, ensure_ascii=False))
                        self.assertEqual(calls, [])
                # The section they read, said by its heading, is vCenter's in each: it opens that section.
                self.assertEqual([c[0] for c in after_cause("KB 440685 Cause 나머지 보여줘")[1]], ["vcenter_query"])
        self.assertEqual(logdiskother.names_section("KB 440685 Resolution 나머지", "KB 440685 · Resolution (이어서)"), "Resolution")
        self.assertEqual(logdiskother.names_section("KB 440685 issue 나머지", "KB 440685 · Issue/Introduction"), "Issue/Introduction")
        self.assertEqual(logdiskother.names_section("KB 440685 나머지 보여줘", "KB 440685 · Resolution"), "")
        self.assertEqual(logdiskother.names_section("Resolutions 나머지", "KB 440685 · Resolution"), "")
        self.assertEqual(logdiskother.names_section("나머지 보여줘", "VCF 9.1 문서 p.529"), "")
        # The headlines of the wider profiles carry the article's link (tools.fold_source_url) -- 159's do. The link is no part
        # of the section: the chip under the held rest read "KB 440685 Cause https://… 보여줘" there (run 48722173226).
        link = " · https://knowledge.broadcom.com/external/article/440685"
        found, cause = "KB 440685 · Resolution" + link, "KB 440685 · Cause" + link
        self.assertEqual(logdiskother.page_head("KB 440685 · Cause (이어서)" + link), "KB 440685 · Cause")
        self.assertEqual(logdiskother.read_of(found, cause), (False, "KB 440685 · Cause"))
        self.assertEqual(logdiskother.read_of(found, "KB 440685 · Resolution (이어서)" + link), (True, ""))
        self.assertEqual(logdiskother.read_of(found, "VCF 9.1 문서 p.529 · VCF Operations"), (False, ""))
        page = logdiskother.NotFound("VCF Operations", found, *logdiskother.read_of(found, cause))
        self.assertTrue(page.chosen_in("KB 440685 나머지 보여줘", True) and page.chosen_in("KB 440685 Cause 나머지 보여줘", False))
        self.assertFalse(page.chosen_in("KB 440685 나머지 보여줘", False) or page.chosen_in("KB 440685 Resolution 나머지", False)
                         or page.chosen_in("나머지 보여줘", True))
        self.assertEqual(logdiskother.nothing_to_continue(page)["next"], ["KB 440685 Cause 보여줘"])
        self.assertEqual(logdiskother.nothing_to_continue(page, "KB 440685 Resolution 나머지 보여줘")["next"],
                         ["KB 440685 Resolution 보여줘"])
        self.assertEqual(logdiskother.names_section("KB 440685 Resolution 나머지", found), "Resolution")
        page = logdiskother.NotFound("VCF Operations", found, *logdiskother.read_of(found, found))
        self.assertEqual(logdiskother.nothing_to_continue(page)["next"], ["KB 440685 나머지 보여줘"])
        self.assertTrue(page.chosen_in("KB 440685 나머지 보여줘", False))                         # the very section read: theirs
        self.assertTrue(logdiskother.NotFound("VCF Operations", found).chosen_in("440685 나머지", False))   # never shown, chosen
        # The same through the gateway, vCenter's headlines carrying the link: the very section read is still told from
        # another one, and the chip has no link in it.
        linked = dict(self.UNSEEN, headline=found)
        parent, calls = self._with_memory(chip_answer=linked)
        call_tool(parent, "vcenter_query", {"request": "VCF Operations log disk full 해결 방법"})     # … · Resolution · https://…
        call_tool(parent, "ops_query", {"request": chip})
        got = json.loads(call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"}))
        self.assertEqual(got["next"], ["KB 440685 나머지 보여줘"])
        parent, calls = self._with_memory(chip_answer=linked)
        call_tool(parent, "vcenter_query", {"request": "VCF Operations log disk full 해결 방법"})
        call_tool(parent, "vcenter_query", {"request": "Cause 보여줘"})
        call_tool(parent, "ops_query", {"request": chip})
        got = json.loads(call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"}))
        self.assertEqual(got["next"], ["KB 440685 Cause 보여줘"])
        # Another document read before the chip (admin decision of 12-11): the way back to it is offered first, each time the
        # rest is held, and the sentence that names it is not held.
        parent, calls = self._with_memory()
        call_tool(parent, "vcenter_query", {"request": "vCenter 로그 디스크 정리 방법"})                # KB 313077 · Resolution
        call_tool(parent, "ops_query", {"request": chip})
        for lead in ("직전 답은", "앞서"):
            got = json.loads(call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"}))
            self.assertIn("이어서 보여줄 내용이 없습니다 — " + lead, got["reply"])
            self.assertEqual(got["next"], ["KB 313077 나머지 보여줘", "KB 440685 보여줘"])
        calls.clear()
        call_tool(parent, "vcenter_query", {"request": "KB 313077 나머지 보여줘"})
        self.assertEqual([c[0] for c in calls], ["vcenter_query"])
        self.assertEqual(logdiskother.before_of("KB 440685 · Resolution" + link, "VCF 9.1 문서 p.529 · VCF Operations (이어서)"),
                         "VCF 9.1 문서 p.529 · VCF Operations")
        self.assertEqual(logdiskother.before_of(found, cause), "")                              # the same document: `read`
        self.assertEqual(logdiskother.before_of(found, ""), "")
        aside = logdiskother.NotFound("VCF Operations", found, before="VCF 9.1 문서 p.529 · VCF Operations")
        self.assertTrue(aside.names_before("VCF 9.1 문서 p.529 나머지 보여줘") and aside.names_before("p.529 나머지"))
        self.assertFalse(aside.names_before("나머지 보여줘") or aside.names_before("p.5290 나머지") or aside.names_before("KB 440685 나머지"))
        self.assertFalse(logdiskother.NotFound("VCF Operations", found).names_before("p.529 나머지"))
        # ... and a number the sentence sets aside does not name it (#1044 QA P3-3): "529 말고 나머지" is a bare rest.
        for words in ("529 말고 나머지 보여줘", "p.529 말고 나머지", "529번은 빼고 나머지 보여줘", "p.529 제외하곤 나머지 보여줘",
                      "VCF 9.1 문서 p.529 except 나머지"):
            self.assertFalse(aside.names_before(words), words)
        # A document read to its end (QA of #1032, P3): its rest is "문서의 끝입니다", so the way back opens it again -- and
        # the very section the search found, read to its end, is offered without "나머지" as well.
        ended = logdiskother.NotFound("VCF Operations", found, before="KB 322793 · Resolution", ended=True)
        self.assertEqual(logdiskother.nothing_to_continue(ended)["next"], ["KB 322793 보여줘", "KB 440685 보여줘"])
        going = logdiskother.NotFound("VCF Operations", found, before="KB 322793 · Resolution")
        self.assertEqual(logdiskother.nothing_to_continue(going)["next"], ["KB 322793 나머지 보여줘", "KB 440685 보여줘"])
        same = logdiskother.NotFound("VCF Operations", found, *logdiskother.read_of(found, found), ended=True)
        self.assertEqual(logdiskother.nothing_to_continue(same)["next"], ["KB 440685 보여줘"])
        # A list shown after the document: the document is not the one being read when the chip is pressed (the third flow
        # of P1 -- the chip went on with the VM list), and the page is one never shown.
        parent, calls = self._with_memory()
        call_tool(parent, "vcenter_query", {"request": "VCF Operations log disk full 해결 방법"})
        call_tool(parent, "vcenter_query", {"request": "VM 목록 보여줘"})
        call_tool(parent, "ops_query", {"request": chip})
        got = json.loads(call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"}))
        self.assertIn("이어서 보여줄 내용이 없습니다 — 직전 답은", got["reply"])
        self.assertEqual(got["next"], ["KB 440685 보여줘"])

    def test_the_words_that_set_a_number_aside_are_the_same_on_both_sides(self):
        # The list is written twice by hand -- the lookahead of vCenter's _BARE_ARTICLE (tools.py) and logdiskother._SET_ASIDE
        # (#1044 QA P3-1). A word only one of them knows makes the two read one sentence differently: vCenter a bare
        # "나머지", the gateway a document named, and the list from before the chip goes out again (#1044 QA P2-1). Each
        # word of either list is asked of both.
        from brcm_mcp import logdiskother
        from brcm_mcp.handover import asks_for_rest
        from vcenter_mcp.tools import ToolService

        def words(pattern):
            start = pattern.index("(?:말고")
            depth = 0
            for end in range(start, len(pattern)):
                depth += (pattern[end] == "(") - (pattern[end] == ")")
                if depth == 0:
                    break
            body = re.sub(r"\(\?:[^()]*\)\?", "", pattern[start + 3:end])          # "제외(?:하고|…)?" -> "제외"
            return {re.sub(r"\\s\+", " ", word).replace("\\b", "") for word in body.split("|")}
        ours, theirs = words(logdiskother._SET_ASIDE), words(ToolService._BARE_ARTICLE.pattern)
        self.assertEqual(ours, theirs)
        self.assertGreater(len(ours), 10)
        found = logdiskother.NotFound("VCF Operations", "KB 440685 · Resolution")
        for word in sorted(ours | theirs):
            for said in (f"440685 {word} 나머지 보여줘", f"440685번은 {word} 나머지 보여줘"):
                with self.subTest(said=said):
                    self.assertIsNone(ToolService._BARE_ARTICLE.search(said))                   # vCenter: no document asked for
                    self.assertFalse(found.named_in(said))                                      # the gateway: none named
                    self.assertTrue(asks_for_rest(logdiskother.without_set_aside(said)), logdiskother.without_set_aside(said))

    def test_a_remedy_of_the_answer_that_found_nothing_is_not_the_unseen_pages(self):
        # vCenter's follow-up memory is the page set aside: "해결 방법 알려줘" answered "(앞서 본 KB 440685 외)" (review R772-3).
        for source, q in (("vcenter_query", "해결 방법 알려줘"), ("vcenter_query", "조치 방법은?"), ("ops_query", "해결 방법 알려줘")):
            with self.subTest(source=source, q=q):
                parent, calls = self._with_memory()
                call_tool(parent, "ops_query", {"request": "SDDC Manager 로그 파티션 정리 문서 찾아줘"})
                calls.clear()
                got = json.loads(call_tool(parent, source, {"request": q}))
                self.assertEqual(calls, [])
                self.assertIn("이어 볼 해결 방법이 없습니다", got["reply"])
                self.assertEqual(got["next"], [self.CHIP_VC])
                self.assertNotIn("440685", got["reply"])
        # Where nothing was set aside (the search found nothing), the answer before is still the gateway's own: a remedy asked of
        # Operations is not sent to vCenter as a follow-up of vCenter's answer two questions back.
        parent, calls = self._with_memory(chip_answer={"error": "no_match"})
        call_tool(parent, "vcenter_query", {"request": "/storage/log 가 꽉 찼어"})
        call_tool(parent, "ops_query", {"request": "SDDC Manager 로그 파티션 정리 문서 찾아줘"})
        calls.clear()
        call_tool(parent, "ops_query", {"request": "해결 방법 알려줘"})
        self.assertEqual([c[0] for c in calls], ["ops_query"])

    def test_the_record_ends_with_the_next_answer_that_is_not_the_gateways_own(self):
        # W-779 step 5: of the device that followed vCenter's memory of the page (review R772r2-1·2·4) one record is left --
        # the last answer was the chip's "찾지 못했습니다". The gateway's own answers about it leave it; any other answer ends
        # it, and from there what vCenter continues or follows up is what the user was last shown, read from the ledger's
        # follow (test_cover_discarded: both products' real code -- the vCenter here is a script and reads nothing).
        from unittest import mock
        chip = "VCF Operations 로그 파티션 정리 문서 찾아줘"

        def asked_of_vcenter(parent, calls, q, source="vcenter_query"):
            calls.clear()
            reply = str(json.loads(call_tool(parent, source, {"request": q})).get("reply"))
            return "vcenter_query" in [c[0] for c in calls] and "이어서 보여줄 내용이 없습니다" not in reply \
                and "이어 볼 해결 방법이 없습니다" not in reply

        # The gateway's own answers keep it, worded "앞서" after the first: the rest, the remedy, the rest of another tool.
        parent, calls = self._with_memory()
        call_tool(parent, "ops_query", {"request": chip})
        calls.clear()
        self.assertIn("— 직전 답은", json.loads(call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"}))["reply"])
        got = json.loads(call_tool(parent, "vcenter_query", {"request": "해결 방법 알려줘"}))
        self.assertTrue(got["reply"].startswith("앞서 VCF Operations 의 로그 파티션 정리 문서를 찾지 못했다는 답에는"))
        self.assertIn("— 앞서", json.loads(call_tool(parent, "ops_query", {"request": "나머지 보여줘"}))["reply"])
        self.assertEqual(calls, [])
        # Another product's answer, vCenter's own -- one that fails too --, a fleet copy's, vCenter asked by the gateway for
        # another tool's question: each ends it, for the rest and for the remedy.
        for source, between in (("ops_query", "진행 중 알림 보여줘"), ("vcenter_query", "VM 목록 보여줘"), ("vcenter_query", "esx01 상세 정보"),
                                ("vcenter_query", "사본 알람 보여줘"), ("ops_query", "vMotion 설정 방법")):
            for q in ("VM 나머지 보여줘", "해결 방법 알려줘"):
                with self.subTest(between=between, q=q):
                    parent, calls = self._with_memory()
                    call_tool(parent, "ops_query", {"request": chip})
                    call_tool(parent, source, {"request": between})
                    self.assertTrue(asked_of_vcenter(parent, calls, q))
        # A `name` is an object's remedy, not the answer before's (N4).
        parent, calls = self._with_memory()
        call_tool(parent, "ops_query", {"request": chip})
        calls.clear()
        got = json.loads(call_tool(parent, "vcenter_query", {"request": "해결 방법 알려줘", "name": "esx11"}))
        self.assertNotIn("이어 볼 해결 방법이 없습니다", str(got.get("reply")))
        # The same page's other section is not its rest (N1); the page asked by its number is the user's (R772r2-2) --
        # whether the document is read from the ledger or not, where they read no other section of it.
        for env in ({}, {"BRCM_LEDGER_FOLLOW": "off"}):
            for q, head in (("Cause 보여줘", "KB 440685 · Cause"), ("KB 440685 나머지 보여줘", "KB 440685 · Resolution (이어서)"),
                            ("440685 나머지", "KB 440685 · Resolution (이어서)")):
                with self.subTest(q=q, env=env), mock.patch.dict(os.environ, env):
                    parent, calls = self._with_memory()
                    call_tool(parent, "ops_query", {"request": chip})
                    self.assertEqual(json.loads(call_tool(parent, "vcenter_query", {"request": q}))["headline"], head)
        # A page the user already saw from vCenter (G-61 (나)): a bare rest right after the "찾지 못했습니다" answer is not
        # continued and offers the page by its number; that sentence continues it.
        parent, calls = self._with_memory(chip_answer=self.UNSEEN)
        call_tool(parent, "vcenter_query", {"request": "VCF Operations log disk full 해결 방법"})   # the user's own: KB 440685
        call_tool(parent, "ops_query", {"request": chip})
        got = json.loads(call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"}))
        self.assertIn("이어서 보여줄 내용이 없습니다", got["reply"])
        self.assertIn("KB 440685 나머지 보여줘", json.dumps(got, ensure_ascii=False))
        self.assertEqual(json.loads(call_tool(parent, "vcenter_query", {"request": "KB 440685 나머지 보여줘"}))["headline"],
                         "KB 440685 · Resolution (이어서)")
        # The same page found by the user's own question after the chip is theirs, and its rest is shown.
        for source, q in (("vcenter_query", "라이선스 서버 상태 문서"), ("ops_query", "vMotion 설정 방법")):
            with self.subTest(source=source, q=q):
                parent, calls = self._with_memory(same_page_for=q.split()[0])
                call_tool(parent, "ops_query", {"request": chip})
                calls.clear()
                call_tool(parent, source, {"request": q})
                self.assertIn("vcenter_query", [c[0] for c in calls])
                self.assertEqual(json.loads(call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"}))["headline"],
                                 "KB 440685 · Resolution (이어서)")

    def test_a_page_that_names_vcenter_is_not_vcenters_log_partition_page(self):
        # KB 326216 (a greyed-out virtual disk editor) says "a fresh backup of the vCenter Server": not vCenter's log partition
        # page, and no line may say it is (review R772-1).
        greyed = {"ok": True, "source": "kb", "headline": "KB 326216 · Resolution",
                  "data": [{"excerpt": "- Take a fresh backup of the vCenter Server before editing the virtual disk."}]}
        got, _ = self._ask(greyed, "vRA 로그 디스크 꽉 참")
        self.assertTrue(got["note"].endswith("written: VCF Automation 의 파티션이면 그 제품 문서를 확인하세요."))
        from brcm_mcp.logdiskother import vcenters_partition_page
        self.assertFalse(vcenters_partition_page(greyed))
        self.assertTrue(vcenters_partition_page(self.VC_PAGE))
        self.assertTrue(vcenters_partition_page({"source": "kb", "headline": "KB 323922",
                                                 "data": [{"excerpt": "VCSA log partition is full"}]}))
        # KB 323922's Resolution names the path and not vCenter.
        self.assertTrue(vcenters_partition_page({"source": "kb", "headline": "KB 323922 · Resolution",
                                                 "data": [{"excerpt": "- Remove old files under /storage/log/vmware/"}]}))
        # A log storage word alone, without vCenter or its /storage paths, is any product's page (N5).
        self.assertFalse(vcenters_partition_page({"source": "kb", "headline": "KB 1",
                                                  "data": [{"excerpt": "When the log partition is full, rotate the logs."}]}))
        # The page set aside is named with its title when it has one (N14).
        from brcm_mcp.logdiskother import page_name
        self.assertEqual(page_name({"headline": "VCF 9.1 문서 p.7076", "data": [{"title": "Troubleshooting Supervisor Login Issues"}]}),
                         "VCF 9.1 문서 p.7076 — Troubleshooting Supervisor Login Issues")
        # NSX's documents are never vCenter's page.
        from brcm_mcp.logdiskother import line_for
        self.assertFalse(line_for(self.VC_PAGE, "VCF Operations", "nsx_query").startswith("이 문서는 vCenter"))

    def test_a_fleet_copys_answer_gets_the_line_and_no_chip(self):
        # A chip without the copy's name is the default vCenter's question (R705-14, review R772-4).
        got, _ = self._ask(dict(self.VC_PAGE, target="legacy/ks-vcs7"), "ks-vcs7 의 VCF Operations 로그 파티션 꽉 찼어")
        self.assertEqual(got["next"], self.VC_PAGE["next"])
        self.assertIn("VCF Operations 의 파티션이면", got["note"])

    def test_the_chips_stay_under_the_cap_and_none_repeats_the_sentence(self):
        five = dict(self.VC_PAGE, next=["나머지 보여줘", "a", "b", "c", "d"])
        got, _ = self._ask(five, "VCF Operations 로그 파티션 꽉 찼어")
        self.assertEqual(got["next"], five["next"] + ["VCF Operations 로그 파티션 정리 문서 찾아줘"])   # the line's chip first
        six = dict(self.VC_PAGE, next=["나머지 보여줘", "a", "b", "c", "d", "e"])
        got, _ = self._ask(six, "VCF Operations 로그 파티션 꽉 찼어")
        self.assertEqual(got["next"], six["next"])
        self.assertIn("VCF Operations 의 파티션이면", got["note"])
        # The first chip is the sentence itself (review R772-6): left out.
        got, _ = self._ask(self.VC_PAGE, "vCenter 로그 디스크 정리 방법 (vrops 수집 끊김)")
        self.assertEqual(got["next"], self.VC_PAGE["next"] + ["VCF Operations 로그 파티션 정리 문서 찾아줘"])

    def test_the_edges_of_the_names_and_of_the_page_test(self):
        # Mutations that survived the first review (R772-7): a hyphen on the left is a host name's too; a page that names the
        # product and its log partition but not what happened to it is not the cleanup page.
        from brcm_mcp.logdiskother import is_the_products, named
        for q in ("ks-vks /storage/log 꽉 찼어", "lab-kubelet /var/log 꽉 찼어", "a.vrops /storage/log 꽉 찼어", "x_sddc manager 로그 디스크"):
            with self.subTest(q=q):
                self.assertIsNone(named(q))
        sizing = {"ok": True, "source": "kb", "headline": "KB 999002 · Overview",
                  "data": [{"excerpt": "- The VCF Operations log partition is sized at deployment."}]}
        self.assertFalse(is_the_products(sizing, "VCF Operations"))
        self.assertTrue(is_the_products(self.OPS_PAGE, "VCF Operations"))

    def test_the_first_chip_is_vcenters_own_question(self):
        got, calls = self._ask(self.VC_PAGE, self.CHIP_VC, "ops_query")
        self.assertEqual(calls, [("vcenter_query", self.CHIP_VC, "")])
        self.assertEqual(got["next"], self.VC_PAGE["next"])                      # names no other product: nothing added


class TestLongBlankRun627(unittest.TestCase):
    """#627: "알림" + 20,000 blanks took pre_route 4.2 s (100,000: 106 s) and the event loop with it. The middleware
    now cuts a blank run longer than BLANK_RUN at the door, before pre_route and before the product sees it."""

    LIMIT = 1.0   # seconds

    def test_fold(self):
        from brcm_mcp.handover import BLANK_RUN, fold_blank_runs
        self.assertEqual(BLANK_RUN, 32)
        for keep in ("", "esx08 알림 보여줘", "a" + " " * 32 + "b", "줄1\n\n줄2"):
            self.assertEqual(fold_blank_runs(keep), keep)
        self.assertEqual(fold_blank_runs("알림" + " " * 100000 + "x"), "알림" + " " * 32 + "x")
        # Spaces alone let "\s" become " " and the first 32 become the last 32 unseen (631-4): a run that mixes
        # blanks, or starts with a newline, tells them apart. The products' copies are held to the same cases.
        self.assertEqual(fold_blank_runs("a\n" + " " * 50 + "b"), "a\n" + " " * 31 + "b")
        self.assertEqual(fold_blank_runs("a" + " " * 20 + "\n" * 20 + "b"), "a" + " " * 20 + "\n" * 12 + "b")
        for blank in ("\n", "\t", "\u3000", "\xa0"):
            with self.subTest(blank=repr(blank)):
                self.assertEqual(fold_blank_runs("알림" + blank * 40 + "x"), "알림" + blank * 32 + "x")

    # Measured 2026-11-14 on a 2-CPU container: with neither the fold nor the six patterns of #627 (main's code),
    # "알림" + 50,000 blanks takes pre_route 37 s for logs_query and 28 s for ops_query, so 5 s fails it well inside a
    # minute (100,000 blanks took minutes, 631-5); folded, it takes under 0.01 s. A one-second limit on the repeated
    # sentences below failed once on a loaded runner (1.06 s, 631-2), hence this margin.
    ROUTE_LIMIT = 5.0   # seconds

    def test_pre_route_after_the_fold(self):
        from brcm_mcp.handover import fold_blank_runs, pre_route
        mounted = {"vcenter_query", "ops_query", "logs_query", "nsx_query"}
        # Only the first sentence tells main from this tree. With the six patterns fixed, an uncut run is linear too
        # (100,000 blanks: 0.3 s), so this is not what keeps the fold -- test_fold and the middleware test below are.
        # The repeated sentences are short runs many times over: linear before and after, kept small (x500, 0.03-0.25 s)
        # so that they check a long sentence stays linear without riding on the runner's load.
        for source in sorted(mounted):
            for request in ("알림" + " " * 50000 + "x", ("알림" + " " * 40) * 500, ("오류" + "\n" * 40) * 500):
                with self.subTest(source, request=request[:6]):
                    start = time.perf_counter()
                    pre_route(source, fold_blank_runs(request), {}, None, mounted)
                    self.assertLess(time.perf_counter() - start, self.ROUTE_LIMIT)

    def test_the_product_sees_the_cut_sentence(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        m = FastMCP("t")
        seen = []

        @m.tool(name="ops_query")
        async def ops_query(request: str, name: str = "") -> dict:
            seen.append(request)
            return {"ok": True, "data": []}
        m.add_middleware(make_middleware({"ops_query"}))
        start = time.perf_counter()
        call_tool(m, "ops_query", {"request": "알림" + " " * 20000 + "x"})
        self.assertLess(time.perf_counter() - start, 5 * self.LIMIT)
        self.assertEqual(seen, ["알림" + " " * 32 + "x"])

    def test_every_string_argument_is_cut_and_the_label_after(self):
        # #640: `name` and a tool's other strings were passed on uncut (nsx_query name + 8,000 blanks: 29 s in the
        # product), ops_top_n has no `request` at all, and "Q1" + a long run cost the label pattern 5 s before the cut.
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        m = FastMCP("t")
        seen = []

        @m.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = "") -> dict:
            seen.append((request, name))
            return {"ok": True, "data": []}

        @m.tool(name="ops_top_n")
        async def ops_top_n(metric: str = "", top: int = 5) -> dict:
            seen.append(("", metric))
            return {"ok": True, "data": []}
        m.add_middleware(make_middleware({"nsx_query", "ops_top_n"}))
        start = time.perf_counter()
        call_tool(m, "nsx_query", {"request": "정보 알려줘", "name": "esx08" + " " * 8000 + "x"})
        call_tool(m, "ops_top_n", {"metric": "cpu" + " " * 8000 + "x", "top": 3})
        # 40,000: the label pattern alone takes about 33 s on it uncut, 20,000 only 5-8 s -- too near the limit to
        # tell the order apart on a fast runner (#694 review P3-3).
        call_tool(m, "nsx_query", {"request": "Q1" + " " * 40000 + "1"})
        self.assertLess(time.perf_counter() - start, 5 * self.LIMIT)
        self.assertEqual(seen[:2], [("정보 알려줘", "esx08" + " " * 32 + "x"), ("", "cpu" + " " * 32 + "x")])
        self.assertEqual(len(seen[2][0]), len("Q1") + 32 + 1)
        # A short name and a number are passed on as they came.
        seen.clear()
        call_tool(m, "nsx_query", {"request": "esx08 정보", "name": "esx08"})
        self.assertEqual(seen, [("esx08 정보", "esx08")])

    def test_an_api_payload_is_passed_on_as_it_came(self):
        # #694 review P3-1: `body`/`query`/`path_params` are data for the product's API, not a sentence to judge.
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        m = FastMCP("t")
        seen = []

        @m.tool(name="nsx_raw_request")
        async def nsx_raw_request(method: str = "GET", path: str = "", body: str = "", query: str = "") -> dict:
            seen.append((body, query))
            return {"ok": True, "data": []}
        m.add_middleware(make_middleware({"nsx_raw_request"}))
        body = '{"description": "a' + " " * 40 + 'b"}'
        query = '{"names": ["a' + " " * 40 + 'b"]}'
        call_tool(m, "nsx_raw_request", {"method": "PATCH", "path": "/policy/api/v1/x", "body": body, "query": query})
        self.assertEqual(seen, [(body, query)])



class TestTheLengthLimitAtTheDoor(unittest.TestCase):
    """#767 O-42 (#696 Q696-4, #640 1·3): the length limit was Operations' alone (product_mcp/door.py), so one long input was
    refused or judged by whichever tool the model chose. The gateway's door now refuses it before any routing, with
    Operations' value and answer; the copies (and the five copies of BLANK_RUN) are held to the products' here."""

    def test_the_copies_are_the_products(self):
        import brcm_mcp.handover as H
        from product_mcp import door
        self.assertEqual((H.MAX_CHARS, H.SENTENCE_ARGS, H.SQUEEZED_ARGS, H.TOO_LONG),
                         (door.MAX_CHARS, door.SENTENCE_ARGS, door.SQUEEZED_ARGS, door.TOO_LONG))

    def test_every_blank_run_copy_is_the_same(self):
        # Five copies of the fold (R696A-2): the gateway's, vCenter's and NSX's kb.py, Logs' service.py, Operations' door.py.
        import brcm_mcp.handover as H
        from vcenter_mcp import kb as vc_kb
        from nsx_mcp import kb as nsx_kb
        from logs_mcp import service as logs_service
        from product_mcp import door
        copies = {"gateway": H, "vcenter": vc_kb, "nsx": nsx_kb, "logs": logs_service, "ops": door}
        self.assertEqual({k: m.BLANK_RUN for k, m in copies.items()}, {k: 32 for k in copies})
        cases = ("", "esx08 알림 보여줘", "a" + " " * 32 + "b", "a" + " " * 33 + "b", "알림" + " " * 20000 + "x",
                 "a\n" + " " * 50 + "b", "a" + " " * 20 + "\n" * 20 + "b", "x" + "\t" * 40, "\u3000" * 40 + "y",
                 "\xa0" * 40, ("오류" + "\n" * 40) * 50, " " * 100)
        for text in cases:
            with self.subTest(text=text[:12]):
                self.assertEqual(len({m.fold_blank_runs(text) for m in copies.values()}), 1)

    def door_answer(self, args):
        """Operations' own door on the same arguments: its fold and squeeze, then its count."""
        from product_mcp import door
        kwargs = {k: (door.squeeze(v) if k in door.SQUEEZED_ARGS else door.fold_blank_runs(v)) for k, v in args.items()}
        if isinstance(kwargs.get("name"), str):
            kwargs["name"] = kwargs["name"].strip()
        return door.too_long(**kwargs)

    def test_the_answer_is_operations_answer(self):
        from brcm_mcp.handover import too_long
        cases = ({"request": "1" * 4000}, {"request": "1" * 4001}, {"request": "알림 " * 1000}, {"request": "알림 " * 1001},
                 {"request": "a  " * 1500}, {"request": "x" + " " * 20000 + "y"}, {"request": "줄\n" * 2100},
                 {"request": "\u200b" * 5000 + "알림"}, {"request": "알림", "name": " " * 50 + "e" * 3999 + " " * 50},
                 {"request": "CPU", "metric": "m" * 3998}, {"request": "CPU", "metric": "m" * 3996, "name": "esx08"},
                 {"metric": "cpu" * 1400, "top": 3}, {"request": "a", "kind": "k" * 2000, "sort": "s" * 2000},
                 {"request": "a" * 3000, "query": "q" * 9000, "select": "s" * 9000, "body": "b" * 9000},
                 {"request": "a", "name": ""}, {"request": "   "})
        for args in cases:
            with self.subTest(args={k: (v[:10] + f"…{len(v)}" if isinstance(v, str) else v) for k, v in args.items()}):
                self.assertEqual(too_long(args), self.door_answer(args))
        self.assertIsNotNone(too_long({"request": "1" * 4001}))
        self.assertIsNone(too_long({"request": "1" * 4000}))

    def test_no_tool_reads_a_long_input(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware, MAX_CHARS
        from vcenter_mcp.tools import wire_len
        m = FastMCP("t")
        seen = []

        def tool(name):
            async def query(request: str, name: str = "") -> dict:
                seen.append((tool_name, request))
                return {"ok": True, "data": []}
            tool_name = name
            m.tool(name=name)(query)

        for name in ("vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"):
            tool(name)

        @m.tool(name="ops_top_n")
        async def ops_top_n(metric: str = "", top: int = 5) -> dict:
            seen.append(("ops_top_n", metric))
            return {"ok": True, "data": []}
        tools = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident", "ops_top_n"}
        m.add_middleware(make_middleware(tools))
        for long in ("1" * (MAX_CHARS + 1), "a-" * 10000, "a.b" * 7000):
            for name in sorted(tools):
                with self.subTest(tool=name, long=long[:4]):
                    seen.clear()
                    args = {"metric": long, "top": 3} if name == "ops_top_n" else {"request": long}
                    start = time.process_time()
                    out = json.loads(call_tool(m, name, args))
                    self.assertLess(time.process_time() - start, 1.0)
                    self.assertEqual(seen, [])
                    self.assertEqual(out["error"], "request_too_long")
                    self.assertNotIn(long[:100], json.dumps(out, ensure_ascii=False))
                    self.assertLessEqual(wire_len(out), 2800)
        # At the limit, and prose with its blanks counted as one, the tool answers.
        for request in ("1" * MAX_CHARS, "알림  " * 1300, "esx08 CPU 사용률" + " " * 20000 + "보여줘"):
            with self.subTest(request=request[:6], n=len(request)):
                seen.clear()
                call_tool(m, "ops_query", {"request": request})
                self.assertEqual(len(seen), 1)


class TestThisCheckoutIsWhatRuns(unittest.TestCase):
    """#677 review R677-1: the servers these tests start ran an installed copy's code and their tests passed."""

    def test_a_started_process_imports_this_checkouts_gateway(self):
        out = subprocess.run([sys.executable, "-c", "import brcm_mcp, vcenter_mcp; print(brcm_mcp.__file__); "
                              "print(vcenter_mcp.__file__)"], capture_output=True, text=True, timeout=60,
                             env=child_env(os.environ))
        for line in out.stdout.split():
            self.assertTrue(os.path.realpath(line).startswith(os.path.realpath(ROOT)), line)

    def test_this_process_imports_this_checkouts_gateway(self):
        import brcm_mcp
        self.assertTrue(os.path.realpath(brcm_mcp.__file__).startswith(os.path.realpath(ROOT)), brcm_mcp.__file__)


class TestTheOtherReleasesWithAFakeProduct(unittest.TestCase):
    """#768 G-50 review R770-3: what the real products of the class below never do -- a full (not lean) answer whose `used`
    says which rows it showed, and a product that refuses the chip."""

    ROW = "| vSphere 7.0 | 2020-04-02 | 2025-10-02 | 2027-04-02 | 415405 |"

    def gateway(self, first, chip_answer):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware, LIFECYCLE_TABLE, EOS_ALL
        m = FastMCP("t")
        calls = self.calls = []

        @m.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = "") -> dict:
            calls.append(request)
            if request == "vSphere 7 지원 종료일":
                return {"ok": True, "status": 200, "data": [], "reply": f"vSphere 7.0 …\n\n{LIFECYCLE_TABLE}\n|---|\n{first[1]}",
                        "used": first[0]}
            if request == EOS_ALL:
                return chip_answer
            return {"ok": True, "status": 200, "data": [], "reply": "OWN ANSWER"}
        m.add_middleware(make_middleware({"vcenter_query"}))
        return m

    def converse(self, m, *questions):
        async def go():
            from fastmcp import Client
            out = []
            async with Client(m) as c:
                for q in questions:
                    r = await c.call_tool("vcenter_query", {"request": q}, raise_on_error=False)
                    out.append("".join(getattr(x, "text", "") for x in r.content))
            return out
        return asyncio.run(go())

    def test_a_full_answer_is_read_by_its_used_rows(self):
        from brcm_mcp.handover import EOS_ALL, EOS_LIST_NO_MORE
        every = {"ok": True, "status": 200, "data": [], "reply": "SEVEN ROWS"}
        for used, row, asked in (({"matched_by": "vsphere-eos", "rows": "asked"}, self.ROW, True),
                                 # every row shown, whatever the reply looks like: nothing is left to ask for, and the
                                 # gateway says so without asking the product (#768 G-60)
                                 ({"matched_by": "vsphere-eos", "rows": "every"}, self.ROW, False),
                                 ({"source": "knowledge-base"}, self.ROW, True),                 # lean: the reply's rows
                                 ({"source": "knowledge-base"}, self.ROW + "\n" + self.ROW.replace("7.0", "8.0"), False)):
            with self.subTest(used=used, rows=row.count("\n") + 1):
                m = self.gateway((used, row), every)
                out = self.converse(m, "vSphere 7 지원 종료일", "다른 버전은?")
                self.assertEqual(self.calls[1:], [EOS_ALL] if asked else [])
                self.assertIn("SEVEN ROWS" if asked else EOS_LIST_NO_MORE, out[1])

    def test_a_refused_chip_leaves_the_sentence_to_the_tool_chosen(self):
        from brcm_mcp.handover import EOS_ALL
        m = self.gateway(({"matched_by": "vsphere-eos", "rows": "asked"}, self.ROW), {"error": "no_match", "detail": "x"})
        out = self.converse(m, "vSphere 7 지원 종료일", "다른 버전은?")
        self.assertEqual(self.calls[1:], [EOS_ALL, "다른 버전은?"])
        self.assertIn("OWN ANSWER", out[1])


class TestTheLifecycleTableIsADocumentAnswer(unittest.TestCase):
    """#692 R692-1: vCenter's vSphere lifecycle answer is a finished `reply` with no passages. The handover read it as
    "not a document answer" and kept NSX's miss or ★☆☆ page for an end-of-support sentence the model sent to nsx_query --
    after asking vCenter. Both products' real code and bundles; the fake answers of the class above could not show it."""

    def setUp(self):
        # These compare the gateway constant sentences and chips as they are: TestStarterChips has answers of the same kind with the
        # starting questions under them.
        from unittest import mock
        patch = mock.patch.dict(os.environ, {"BRCM_STARTER_CHIPS": "off"})
        patch.start()
        self.addCleanup(patch.stop)

    @classmethod
    def setUpClass(cls):
        import importlib.util
        vc_kb, nsx_kb = os.path.join(ROOT, "kb", "vcenter"), os.path.join(ROOT, "kb", "nsx")
        if not (os.path.isfile(os.path.join(vc_kb, "addon-vsphere-eogs-20261116.tar.gz")) and os.path.isdir(nsx_kb)):
            raise unittest.SkipTest("kb/vcenter end-of-support add-on or kb/nsx not in this checkout")

        def load(name, path):
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module

        cls.vc_demo = load("eos_vc_demo_dryrun", os.path.join(SERVERS, "vcenter-mcp", "tests", "demo_dryrun.py"))
        cls.nsx_demo = load("eos_nsx_demo_dryrun", os.path.join(SERVERS, "nsx-mcp", "tests", "demo_dryrun.py"))
        cls.vc_kb, cls.nsx_kb = vc_kb, nsx_kb

    def ask(self, question, tool="nsx_query"):
        texts, calls = self.ask_in_turn([(tool, question)])
        return texts[0], calls

    def ask_in_turn(self, questions):
        """The answers to [(tool, question), ...] asked one after another through one gateway (one conversation)."""
        from fastmcp import FastMCP, Client
        from brcm_mcp.handover import make_middleware
        from brcm_mcp.plain import make_plain_middleware
        from vcenter_mcp.config import Config as VcConfig
        from vcenter_mcp.spec_index import ApiIndex as VcIndex
        from vcenter_mcp.tools import ToolService as VcService, slim_result as vc_slim, next_into_note
        from nsx_mcp.config import Config as NsxConfig
        from nsx_mcp.spec_index import ApiIndex as NsxIndex
        from nsx_mcp.tools import ToolService as NsxService, slim_result as nsx_slim
        self.vc_demo.build(2800)
        index = VcIndex()
        index.add_spec(self.vc_demo.SPEC, "vcenter")
        vc_svc = VcService(VcConfig(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True,
                                    lean_tools=True, turn_memory="none", kb_source=self.vc_kb, kb_response_chars=2400),
                           index, self.vc_demo.Rest())
        vc_svc.vim = self.vc_demo.Vim()
        nsx_svc = NsxService(NsxConfig(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                                       lean_tools=True, read_only=True, spec_source="/nonexistent", kb_source=self.nsx_kb),
                             NsxIndex(), self.nsx_demo.FakeNsx())
        calls = []
        vc, nsx = FastMCP("vc"), FastMCP("nsx")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append("vcenter")
            return next_into_note(vc_slim(await vc_svc.query(request=request, limit=15)), 2400)

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            calls.append("nsx")
            return nsx_slim(await nsx_svc.query(request=request, limit=15))

        parent = FastMCP("brcm")
        for m in (vc, nsx):
            parent.mount(m)
        # The server's order (server.py): plain text outermost, so the hand-over still reads the products' JSON.
        parent.add_middleware(make_plain_middleware())
        parent.add_middleware(make_middleware({"vcenter_query", "nsx_query"}))

        async def go():
            out = []
            async with Client(parent) as c:
                for tool, question, *more in questions:             # a third item: more arguments ({"name": ...})
                    r = await c.call_tool(tool, {"request": question, **(more[0] if more else {})}, raise_on_error=False)
                    out.append("".join(getattr(x, "text", "") for x in r.content))
            return out
        return asyncio.run(go()), calls

    def test_an_end_of_support_sentence_sent_to_nsx_gets_vcenters_table(self):
        for q in ("vCenter 8 end of support date", "ESXi 7.0U3 지원 종료일", "vSphere 8 EOGS", "ESXi 6.7 EOL 언제?"):
            with self.subTest(q):
                text, calls = self.ask(q)
                self.assertEqual(calls, ["nsx", "vcenter"])
                self.assertIn("| 버전 | GA¹ | EoGS² | EoTG³ | 공지 KB |", text)

    def test_the_every_release_chip_sent_to_nsx_gets_every_row(self):
        # #702 R702-2: the chip under one release's row, sent to nsx_query, kept NSX's ★★☆ page (p.504 Product Support Notes,
        # p.3190) over vCenter's table -- only a "KB " headline could replace a ★★☆ page.
        from brcm_mcp.handover import LIFECYCLE_TABLE
        for q in ("vSphere 모든 버전 지원 종료일", "show the end of support of every vSphere release", "vSphere 버전별 지원 종료일"):
            with self.subTest(q):
                text, calls = self.ask(q)
                self.assertEqual(calls, ["nsx", "vcenter"])
                self.assertIn(LIFECYCLE_TABLE, text)
                self.assertIn("| vSphere 6.0 |", text)

    def test_a_page_or_a_miss_of_nsxs_is_no_reason_to_keep_it(self):
        # #768 G-49 (R697-5): vCenter was asked only after a weak NSX page, so NSX's ★★★ p.3190 ("Feature Support in a vSphere
        # Distributed Switch"), its no_match and its refusal stayed the answer to these.
        for q in ("vSphere 7 지원 종료일", "vSphere 7 지원 종료 어떻게 돼?", "vSphere 7 지원 종료 후 어떻게 돼?", "ESXi 6.7 EOS",
                  "ESXi 6.7 지원 만료일", "vSphere 7 지원 종료일 알려주세요", "vSphere 7 지원종료일 언제예요"):
            with self.subTest(q):
                text, calls = self.ask(q)
                self.assertEqual(calls, ["nsx", "vcenter"])
                self.assertIn("| 버전 | GA¹ | EoGS² | EoTG³ | 공지 KB |", text)

    def test_a_sentence_vcenter_answers_with_no_table_keeps_nsxs_answer(self):
        # The judgement also takes sentences vCenter answers with its hosts or no_match ("현재 …", lifecycle manager): their
        # other words keep vCenter from being asked at all (review R771-4: a dropped answer changes its conversation).
        for q in ("현재 ESXi 버전 지원 종료일", "vSphere 수명 주기 관리자 기준선"):
            with self.subTest(q):
                text, calls = self.ask(q)
                self.assertEqual(calls, ["nsx"])
                self.assertNotIn("EoGS²", text)
                self.assertIn("NSX 서버가 답하는 항목에 없습니다", text)

    def test_nsxs_own_subject_or_value_keeps_nsxs_answer_and_vcenter_is_not_asked(self):
        # Review R771-3·4: an NSX page or value for a sentence about NSX's own objects ("Compute Manager", "Transport Node")
        # was replaced with the table, and the dropped NSX answer stayed in NSX's conversation.
        for q in ("vCenter 7 지원 종료와 Compute Manager 등록", "vSphere 7 지원 종료 후 Transport Node 상태"):
            with self.subTest(q):
                text, calls = self.ask(q)
                self.assertEqual(calls, ["nsx"])
                self.assertNotIn("EoGS²", text)

    def test_nsx_says_nothing_of_notices_it_does_not_hold(self):
        # Review round 1 corpus: NSX's copy of the feature reason said "적재된 지원 종료 공지는 vSphere 릴리스의 일정" --
        # NSX's bundle has no notice.
        # Asked of NSX's product itself: through the gateway vCenter's reason now answers it (R771r3-3).
        from nsx_mcp.config import Config as NsxConfig
        from nsx_mcp.spec_index import ApiIndex as NsxIndex
        from nsx_mcp.tools import ToolService as NsxService
        nsx_svc = NsxService(NsxConfig(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                                       lean_tools=True, read_only=True, spec_source="/nonexistent", kb_source=self.nsx_kb),
                             NsxIndex(), self.nsx_demo.FakeNsx())
        out = asyncio.run(nsx_svc.query(request="vSphere 8 NFS 3 지원 종료", limit=15))
        self.assertNotIn("적재된 지원 종료 공지", json.dumps(out, ensure_ascii=False))

    def test_a_parts_sentence_gets_vcenters_reason_over_an_unrelated_nsx_page(self):
        # Review R771-2 (nsx_query): main gave vCenter's release table; with the table gone NSX's ★★☆ "vSAN Support for
        # Oracle RAC" stayed. vCenter's miss with the reason is the answer, as through vcenter_query.
        text, calls = self.ask("vSAN 지원 종료된 디스크 컨트롤러")
        self.assertEqual(calls, ["nsx", "vcenter"])
        self.assertIn("기능·장치의 지원 종료 문서가 없습니다", text)
        self.assertNotIn("Oracle RAC", text)

    def test_vcenters_reason_is_not_covered_by_an_nsx_page_that_does_not_name_the_part(self):
        # Review R771r2-2 (vcenter_query, an NSX word in the sentence): read as a miss, the reason lost to KB 430825 (a VCF
        # upgrade failure) and to "vSAN Support for Oracle RAC" -- part_page_missed the other way round.
        from brcm_mcp.handover import EOS_REASON
        from vcenter_mcp.kb import EOS_REASON_NOTE
        self.assertIn(EOS_REASON, EOS_REASON_NOTE)
        text, calls = self.ask("VCF 5.2 지원 종료되면 Edge 어떻게 돼?", "vcenter_query")
        self.assertEqual(calls, ["vcenter"])
        self.assertIn("VCF 의 지원 종료 공지가 없습니다", text)
        self.assertNotIn("430825", text)
        text, calls = self.ask("vSAN 지원 종료된 디스크 컨트롤러 Edge", "vcenter_query")
        self.assertIn("기능·장치의 지원 종료 문서가 없습니다", text)
        self.assertNotIn("Oracle RAC", text)

    def test_nsxs_bare_miss_gives_way_to_vcenters_reason(self):
        # Review R771r3-3: nsx_query said "찾지 못했습니다" where vcenter_query said why.
        for q in ("vSphere 8 NFS 3 지원 종료", "vSphere 7 NFS 3 지원 종료"):
            with self.subTest(q):
                text, calls = self.ask(q)
                self.assertEqual(calls, ["nsx", "vcenter"])
                self.assertIn("기능·장치의 지원 종료 문서가 없습니다", text)

    def test_the_rest_of_a_dropped_answer_is_not_shown(self):
        # Review R771r3-2 (M2 of R771r4-3): nsx_query's page was replaced with vCenter's table; the next "나머지 보여줘" went on
        # with NSX's p.3190 the user never saw.
        texts, _ = self.ask_in_turn([("nsx_query", "vSphere 7 지원 종료일"), ("vcenter_query", "나머지 보여줘")])
        self.assertIn("| 버전 | GA¹ | EoGS² | EoTG³ | 공지 KB |", texts[0])
        self.assertIn("이어서 보여줄 내용이 없습니다", texts[1])
        self.assertNotIn("p.3190", texts[1])
        # Kept the other way (M3): vCenter's page stood, NSX's was asked and dropped -- its rest is not shown either.
        texts, _ = self.ask_in_turn([("vcenter_query", "Segment 포트 연결 안 됨"), ("vcenter_query", "나머지 보여줘")])
        self.assertIn("KB 324542", texts[0])
        self.assertIn("이어서 보여줄 내용이 없습니다", texts[1])
        # ... but the same page from NSX's copy (p.3098 under p.3098) goes on, as on main.
        texts, _ = self.ask_in_turn([("vcenter_query", "Tier-0 BGP neighbor down 해결 방법"), ("vcenter_query", "나머지 보여줘")])
        self.assertIn("p.3098", texts[1])
        # A page the user did see is still continued.
        texts, _ = self.ask_in_turn([("nsx_query", "NSX Edge 배포 방법"), ("nsx_query", "나머지 보여줘")])
        self.assertNotIn("이어서 볼 쪽이 없는 답", texts[1])

    def test_only_the_next_rest_of_that_product_is_stopped(self):
        # R771r4-3 (M5, M10): any other question, or a rest handed to another product, goes on as before.
        from brcm_mcp.handover import dropped_rest
        self.assertTrue(dropped_rest("나머지 보여줘", "nsx_query", "nsx"))
        self.assertFalse(dropped_rest("VM 목록 보여줘", "nsx_query", "nsx"))
        self.assertFalse(dropped_rest("DFW 규칙 목록 보여줘", "nsx_query", "nsx"))
        self.assertFalse(dropped_rest("나머지 보여줘", "vcenter_query", "nsx"))
        self.assertFalse(dropped_rest("나머지 보여줘", "nsx_query", None))
        # The question after clears it (M4): only the very next "나머지" is stopped -- R771r4-1's limit, the same as G-01's.
        texts, _ = self.ask_in_turn([("nsx_query", "vSphere 7 지원 종료일"), ("vcenter_query", "VM 목록 보여줘"),
                                     ("vcenter_query", "나머지 보여줘")])
        self.assertNotIn("이어서 볼 쪽이 없는 답", texts[2])

    def test_vcenters_reason_asks_nsx_nothing(self):
        # Review R771r4-1: the reason asked NSX, dropped its "vSAN Support for Oracle RAC", and that page came back a question
        # later as "(이어서)" -- main had nothing to continue.
        for between in ("VM 목록 보여줘", "DFW 규칙 목록 보여줘"):
            with self.subTest(between):
                texts, calls = self.ask_in_turn([("vcenter_query", "vSAN 지원 종료된 디스크 컨트롤러 Edge"),
                                                 ("vcenter_query", between), ("vcenter_query", "나머지 보여줘")])
                self.assertIn("기능·장치의 지원 종료 문서가 없습니다", texts[0])
                self.assertEqual(calls[0], "vcenter")
                self.assertNotIn("Oracle RAC", texts[2])

    def test_a_reason_is_not_put_to_nsx(self):
        # R771r4-1: eos_reason_stands is the reason itself, with no NSX page to weigh.
        from brcm_mcp.handover import asks_the_other_documents
        reason = {"status": 200, "ok": True, "source": "kb", "data": [],
                  "headline": "문서에서 해당 내용을 찾지 못했습니다 -- 이유", "note": "맞는 KB 없음 (end-of-support reason: …)"}
        for q in ("vSAN 지원 종료된 디스크 컨트롤러 Edge", "VCF 5.2 지원 종료 공지 Tier-0"):
            with self.subTest(q):
                self.assertIsNone(asks_the_other_documents("vcenter_query", q, reason))
        miss = dict(reason, note="맞는 KB 없음")
        self.assertEqual(asks_the_other_documents("vcenter_query", "Edge 노드 CPU 높음 원인", miss), "nsx_query")

    def test_only_a_bare_miss_gives_way_to_the_reason(self):
        # R771r4-3 (M7): NSX's ★☆☆·★★☆ page is weighed as before, not given up to the reason.
        from brcm_mcp.handover import reason_over_miss
        reason = {"status": 200, "ok": True, "source": "kb", "data": [], "headline": "문서에서 해당 내용을 찾지 못했습니다 -- 이유",
                  "note": "(end-of-support reason: …)"}
        miss = {"status": 200, "ok": True, "source": "kb", "data": [], "headline": "문서에서 해당 내용을 찾지 못했습니다."}
        page = {"status": 200, "ok": True, "source": "kb", "headline": "VCF 9.1 문서 p.504 · Product Support Notes",
                "data": [{"excerpt": "**근거 일치도: ★★☆ 보통**\n\n-"}]}
        self.assertTrue(reason_over_miss("nsx_query", miss, reason))
        self.assertFalse(reason_over_miss("nsx_query", page, reason))
        self.assertFalse(reason_over_miss("vcenter_query", miss, reason))

    def test_a_page_that_names_the_part_keeps_its_place(self):
        # Review R771r2-3: `return bool(part)` in part_page_missed passed every test.
        from brcm_mcp.handover import part_page_missed
        miss = {"status": 200, "ok": True, "source": "kb", "data": [], "headline": "문서에서 해당 내용을 찾지 못했습니다 -- 이유"}
        page = lambda title: {"status": 200, "ok": True, "source": "kb", "headline": title,
                              "data": [{"excerpt": "**근거 일치도: ★★☆ 보통**\n\n-"}]}
        q = "vSAN 지원 종료된 디스크 컨트롤러"
        self.assertTrue(part_page_missed("nsx_query", q, page("VCF 9.1 문서 p.2974 · vSAN Support for Oracle RAC"), miss))
        self.assertFalse(part_page_missed("nsx_query", q, page("VCF 9.1 문서 p.1 · Storage Controller support"), miss))
        self.assertFalse(part_page_missed("vcenter_query", q, page("VCF 9.1 문서 p.2974 · vSAN Support for Oracle RAC"), miss))

    def test_an_end_of_support_sentence_says_nothing_else(self):
        from brcm_mcp.handover import eos_words_only
        for q in ("vSphere 7 지원 종료일", "ESXi 6.7 EOS", "vSphere 8 과 7 지원 종료일 비교", "vCenter 8 end of support date",
                  "show the end of support of every vSphere release", "ESXi 7.0U3 지원 종료일", "vSphere 8.0 U3 지원 종료",
                  "vSphere 7 EoTG 언제야", "vSphere 9.1 언제까지 지원해요?", "vSphere 8 지원 종료일 9월 기준으로 알려줘",
                  "vSphere 7 지원 종료 후 어떻게 돼?", "vSphere 8 or later end of support",
                  # Review R771r2-1: the polite and common endings.
                  "vSphere 7 지원 종료일 알려주세요", "vSphere 7 지원 종료일 보여 주세요", "vSphere 7 지원종료일 언제예요",
                  "vSphere 7 지원 종료일 좀 알려줄래?", "vSphere 7 지원 종료 일자", "vSphere 7 지원 종료까지 얼마나 남았어?",
                  "vSphere 7 지원 종료 일정 보여주세요", "vSphere 8 support ends when?",
                  # Review R771r3-1·4: one rule for the endings, and the words the round-2 list did not pin.
                  "vSphere 7 지원 종료되면 어떻게 돼?", "vSphere 7 지원 종료일 알려줄 수 있어?", "vSphere 7 지원 종료일 뭐야",
                  "vSphere 7 지원 종료일 알고 싶어", "vSphere 7 지원 종료 언제임?", "vSphere 7 지원 종료 일정 정리해줘",
                  "vSphere 7 지원 종료일 알려주시겠어요?", "vSphere 8 지원 종료 시점", "vSphere 7 지원 끝나면 기술 지원은?",
                  "vSphere 7 end of support please", "vSphere 7 하고 8 지원 종료일", "could you tell me vSphere 7 end of support"):
            with self.subTest(q):
                self.assertTrue(eos_words_only(q))
        for q in ("vCenter 7 지원 종료와 Compute Manager 등록", "vSphere 7 지원 종료와 Segment 포트", "현재 ESXi 버전 지원 종료일",
                  "vSphere 8 라이선스 지원 만료", "ESXi 7 지원 종료되면 Edge 노드 어떻게 돼?", "vSphere 7 지원 종료 후 DFW 동작",
                  "vSphere 7 지원 종료되면 DFW 규칙은?", "vSphere 7 지원 종료하고 NSX 업그레이드 순서", "우리 ESXi 지원 종료 언제예요",
                  "vSphere 7 지원 종료 연장하고 싶어요", "vSphere 7 지원 종료 시점의 호스트 수", "vSphere 7 Edge 지원 종료 please",
                  "vSphere 수명 주기 관리자 알려주세요", "vSphere 7 라이선스 만료일 알려주세요"):
            with self.subTest(q):
                self.assertFalse(eos_words_only(q))

    def test_only_an_end_of_support_sentence_sent_to_nsx_asks_vcenter_whatever_nsx_answered(self):
        from brcm_mcp.handover import asks_vcenters_lifecycle
        self.assertTrue(asks_vcenters_lifecycle("nsx_query", "vSphere 7 지원 종료일"))
        # Review R771-3: only over NSX's document or no_match -- a value of this environment ("전체 6대입니다.") stands.
        self.assertTrue(asks_vcenters_lifecycle("nsx_query", "vSphere 7 지원 종료일", {"error": "no_match"}))
        self.assertFalse(asks_vcenters_lifecycle("nsx_query", "vSphere 7 지원 종료일",
                                                 {"status": 200, "ok": True, "headline": "전체 6대입니다.", "data": [{"n": 6}]}))
        for source, q in (("vcenter_query", "vSphere 7 지원 종료일"), ("ops_query", "vSphere 7 지원 종료일"),
                          ("nsx_query", "NSX 4.1 지원 종료일"), ("nsx_query", "나머지 보여줘"),
                          ("nsx_query", "vSphere 8 NFS 3 지원 종료")):
            with self.subTest(source=source, q=q):
                self.assertFalse(asks_vcenters_lifecycle(source, q))

    def converse(self, turns):
        """[(tool, request)] asked of ONE gateway, in order: [(text, the products' (tool, request) calls of that turn)]."""
        from fastmcp import FastMCP, Client
        from brcm_mcp.handover import make_middleware
        from brcm_mcp.plain import make_plain_middleware
        from vcenter_mcp.config import Config as VcConfig
        from vcenter_mcp.spec_index import ApiIndex as VcIndex
        from vcenter_mcp.tools import ToolService as VcService, slim_result as vc_slim, next_into_note
        from nsx_mcp.config import Config as NsxConfig
        from nsx_mcp.spec_index import ApiIndex as NsxIndex
        from nsx_mcp.tools import ToolService as NsxService, slim_result as nsx_slim
        self.vc_demo.build(2800)
        index = VcIndex()
        index.add_spec(self.vc_demo.SPEC, "vcenter")
        vc_svc = VcService(VcConfig(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True,
                                    lean_tools=True, turn_memory="none", kb_source=self.vc_kb, kb_response_chars=2400),
                           index, self.vc_demo.Rest())
        vc_svc.vim = self.vc_demo.Vim()
        nsx_svc = NsxService(NsxConfig(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                                       lean_tools=True, read_only=True, spec_source="/nonexistent", kb_source=self.nsx_kb),
                             NsxIndex(), self.nsx_demo.FakeNsx())
        calls = []
        names = self.names = []
        vc, nsx = FastMCP("vc"), FastMCP("nsx")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter_query", request))
            names.append(name)
            return next_into_note(vc_slim(await vc_svc.query(request=request, limit=15, **({"name": name} if name else {}))),
                                  2400)

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            calls.append(("nsx_query", request))
            return nsx_slim(await nsx_svc.query(request=request, limit=15))

        parent = FastMCP("brcm")
        for m in (vc, nsx):
            parent.mount(m)
        parent.add_middleware(make_plain_middleware())
        parent.add_middleware(make_middleware({"vcenter_query", "nsx_query"}))
        out = []

        async def go():
            async with Client(parent) as c:
                for tool, q, *name in turns:
                    del calls[:], names[:]
                    r = await c.call_tool(tool, {"request": q, **({"name": name[0]} if name else {})}, raise_on_error=False)
                    out.append(("".join(getattr(x, "text", "") for x in r.content), list(calls)))
        asyncio.run(go())
        return out

    def test_the_other_releases_right_after_one_releases_row_are_every_row(self):
        # #768 G-50 (#702 R702-3): "다른 버전은?" after the table cut to the release asked was no_match on vcenter_query and NSX's menu
        # on nsx_query. The product that answered is asked the chip under its table, in the sentence's language.
        from brcm_mcp.handover import EOS_ALL, EOS_ALL_EN
        for first, follow, chip in (("vSphere 7 지원 종료일", "다른 버전은?", EOS_ALL),
                                    ("vSphere 8 EOS 언제야?", "그럼 나머지 버전도 보여줘", EOS_ALL),
                                    ("vSphere 7 end of support date", "what about the other versions?", EOS_ALL_EN)):
            for tool in ("vcenter_query", "nsx_query"):
                with self.subTest(first=first, follow=follow, tool=tool):
                    one, other = self.converse([("vcenter_query", first), (tool, follow)])
                    self.assertEqual(sum(line.startswith("| vSphere ") for line in one[0].splitlines()), 1, one[0])
                    self.assertEqual(other[1], [("vcenter_query", chip)])
                    self.assertIn("| vSphere 6.0 |", other[0])
                    self.assertIn("| vSphere 9.1 |", other[0])

    def test_a_name_the_model_added_is_not_sent_with_the_chip(self):
        # R770-3: a `name` with the follow-up ("vSphere 7", a release the model lifted) would make vCenter answer that object.
        one, other = self.converse([("vcenter_query", "vSphere 7 지원 종료일"), ("vcenter_query", "다른 버전은?", "esx08")])
        self.assertEqual(other[1], [("vcenter_query", "vSphere 모든 버전 지원 종료일")])
        self.assertEqual(self.names, [""])
        self.assertIn("| vSphere 6.0 |", other[0])

    def test_with_the_starting_questions_on_the_path_is_the_same_and_the_chips_are_added(self):
        # Review Q792-5: 159 runs with the starting questions on. After the table of every row "다른 버전은?" is still
        # answered by the gateway with no product asked, and the sentence stands as it was, the chips under it.
        from unittest import mock
        from brcm_mcp.handover import EOS_LIST_NO_MORE
        turns = [("vcenter_query", "vSphere 5.5 와 7 지원 종료일"), ("nsx_query", "다른 버전은?")]
        with mock.patch.dict(os.environ, {"BRCM_STARTER_CHIPS": "off"}):
            off = self.converse(turns)
        with mock.patch.dict(os.environ, {"BRCM_STARTER_CHIPS": "on"}):
            on = self.converse(turns)
        self.assertEqual(on[1][1], [])
        self.assertEqual(off[1][0].strip(), EOS_LIST_NO_MORE)
        self.assertTrue(on[1][0].startswith(EOS_LIST_NO_MORE), on[1][0])
        self.assertIn("이어서 물어볼 만한 것:\n- ", on[1][0])
        self.assertTrue(on[0][0].startswith(off[0][0]))             # the table stands as it was, the chips after it

    def test_the_other_releases_only_follow_the_cut_table(self):
        from unittest import mock
        import brcm_mcp.handover as H
        cases = ((("vcenter_query", "esx08 정보 보여줘"), "다른 버전은?"),                 # another answer
                 (("vcenter_query", "vSphere 7 지원 종료일"), "다른 버전으로 업그레이드 방법"),  # another question about releases
                 (("vcenter_query", "vSphere 7 지원 종료일"), "다른 버전 호환성 알려줘"),
                 (("vcenter_query", "vSphere 7 지원 종료일"), "vSphere 8 은?"))
        for first, follow in cases:
            with self.subTest(first=first, follow=follow):
                out = self.converse([first, ("vcenter_query", follow)])
                self.assertEqual(out[1][1][:1], [("vcenter_query", follow)])
        # A question in between ends it, and so does the time.
        out = self.converse([("vcenter_query", "vSphere 7 지원 종료일"), ("vcenter_query", "esx08 정보 보여줘"),
                             ("vcenter_query", "다른 버전은?")])
        self.assertEqual(out[2][1][:1], [("vcenter_query", "다른 버전은?")])
        with mock.patch.object(H, "EOS_OTHERS_TTL", -1):
            out = self.converse([("vcenter_query", "vSphere 7 지원 종료일"), ("vcenter_query", "다른 버전은?")])
        self.assertEqual(out[1][1][:1], [("vcenter_query", "다른 버전은?")])

    def test_the_other_releases_after_every_row_are_said_to_be_shown(self):
        # #768 G-60 (review R771r5-1): "vSphere 5.5 와 7 지원 종료일" is every row ("5.5 의 일정은 아래 표에 없습니다"), and the
        # "다른 버전은?" after it -- or after any table of more than one row -- went to the products as a question of its own:
        # vCenter's no_match ("Say that this question is not covered"), NSX's menu. Nothing is left to show, and that is said
        # as vCenter says it to "나머지 보여줘"; no product is asked the same table again.
        from brcm_mcp.handover import EOS_LIST_NO_MORE
        for first in ("vSphere 5.5 와 7 지원 종료일", "vSphere 7 과 8 지원 종료일", "vSphere 모든 버전 지원 종료일"):
            for tool, follow in (("vcenter_query", "다른 버전은?"), ("nsx_query", "다른 버전은?"),
                                 ("nsx_query", "그럼 나머지 버전도 보여줘"), ("vcenter_query", "what about the other versions?")):
                with self.subTest(first=first, tool=tool, follow=follow):
                    one, other = self.converse([("vcenter_query", first), (tool, follow)])
                    self.assertIn("| vSphere 6.0 |", one[0].replace("**", ""))
                    self.assertEqual(other[1], [])
                    said = other[0].strip()
                    if follow.isascii():
                        # An English follow-up is answered in English (#654): the same sentence under the gateway's line.
                        from brcm_mcp.language import ENGLISH_LINE
                        self.assertTrue(said.startswith(ENGLISH_LINE + "\n\n"), said)
                        said = said[len(ENGLISH_LINE):].strip()
                    self.assertEqual(said, EOS_LIST_NO_MORE)
        # Asked again, and after the table "다른 버전은?" gave: still that table's follow-up.
        out = self.converse([("nsx_query", "vSphere 5.5 와 7 지원 종료일"), ("vcenter_query", "다른 버전은?"),
                             ("vcenter_query", "다른 버전은?")])
        self.assertEqual([t.strip() for t, _ in out[1:]], [EOS_LIST_NO_MORE] * 2)
        out = self.converse([("vcenter_query", "vSphere 7 지원 종료일"), ("vcenter_query", "다른 버전은?"),
                             ("vcenter_query", "다른 버전은?")])
        self.assertIn("| vSphere 9.1 |", out[1][0])
        self.assertEqual((out[2][0].strip(), out[2][1]), (EOS_LIST_NO_MORE, []))

    def test_a_sentence_of_its_own_after_every_row_is_answered_as_on_main(self):
        # Review A781-1: "전체/모든/all" name every release and lean on no answer before, so after every row they are
        # questions of their own, answered as main answers them alone -- the table again (and, with no product word, main's
        # asking back, R781-2). With the ledger off the turn is every chat's: "직전 답은 … 표 전부였습니다" would go to a
        # chat that never saw that table.
        tabled = ("모든 vSphere 버전 지원 종료일", "all vsphere versions end of support")
        for tool, q in (("vcenter_query", tabled[0]), ("vcenter_query", tabled[1]), ("nsx_query", tabled[1]),
                        ("vcenter_query", "전체 버전 지원 종료일 알려줘")):
            with self.subTest(tool=tool, q=q):
                alone = self.converse([(tool, q)])[0]
                after = self.converse([("vcenter_query", "vSphere 5.5 와 7 지원 종료일"), (tool, q)])[1]
                self.assertEqual(after, alone)
                self.assertTrue(after[1])
                if q in tabled:
                    self.assertIn("| vSphere 6.0 |", after[0].replace("**", ""))
                    self.assertIn("| vSphere 9.1 |", after[0].replace("**", ""))
        # The leaning words after that table again are still "nothing left".
        from brcm_mcp.handover import EOS_LIST_NO_MORE
        out = self.converse([("vcenter_query", "vSphere 5.5 와 7 지원 종료일"), ("vcenter_query", tabled[1]),
                             ("vcenter_query", "다른 버전은?"), ("nsx_query", "나머지 버전도 보여줘")])
        self.assertIn("| vSphere 9.1 |", out[1][0].replace("**", ""))
        self.assertEqual([(t.strip(), c) for t, c in out[2:]], [(EOS_LIST_NO_MORE, [])] * 2)

    def test_every_release_after_one_releases_row_is_still_the_chip(self):
        # A781-1 changes only the follow-up of every row: after one release's row "모든 버전 지원 종료일 알려줘" is the chip,
        # every row, as on main (#768 G-50).
        from brcm_mcp.handover import EOS_ALL, EOS_ALL_EN
        for tool, q, chip in (("vcenter_query", "모든 버전 지원 종료일 알려줘", EOS_ALL),
                              ("nsx_query", "모든 버전 지원 종료일 알려줘", EOS_ALL),
                              ("vcenter_query", "all vsphere versions end of support", EOS_ALL_EN)):
            with self.subTest(tool=tool, q=q):
                one, other = self.converse([("vcenter_query", "vSphere 7 지원 종료일"), (tool, q)])
                self.assertEqual(sum(line.startswith("| vSphere ") for line in one[0].splitlines()), 1, one[0])
                self.assertEqual(other[1], [("vcenter_query", chip)])
                self.assertIn("| vSphere 6.0 |", other[0].replace("**", ""))
                self.assertIn("| vSphere 9.1 |", other[0].replace("**", ""))

    def test_nothing_left_is_a_copy_of_the_constant(self):
        # Review A781-2: a shallow copy shared `used` with the module's constant -- a later step adding to it would change
        # the constant, and the "asked again" check would compare the constant with itself.
        import copy as copy_mod
        from unittest import mock
        import brcm_mcp.handover as H
        before, given = copy_mod.deepcopy(H.EOS_EVERY_SHOWN), []
        real = H.as_result

        def spy(payload, *a, **k):
            given.append(payload)
            return real(payload, *a, **k)
        with mock.patch.object(H, "as_result", spy):
            self.converse([("vcenter_query", "vSphere 5.5 와 7 지원 종료일"), ("vcenter_query", "다른 버전은?")])
        shown = [p for p in given if isinstance(p, dict) and p.get("reply") == H.EOS_LIST_NO_MORE]
        self.assertEqual(len(shown), 1)
        self.assertIsNot(shown[0], H.EOS_EVERY_SHOWN)
        self.assertIsNot(shown[0]["used"], H.EOS_EVERY_SHOWN["used"])
        self.assertEqual(H.EOS_EVERY_SHOWN, before)

    def test_only_a_subject_that_leans_on_the_table_leans(self):
        from brcm_mcp.handover import asks_other_releases, leans_on_the_table
        for q in ("다른 버전은?", "그럼 나머지 버전도 보여줘", "그 밖의 버전은?", "그 외 버전 지원 종료일은?",
                  "what about the other versions?", "remaining versions end of support", "show me the rest of the versions"):
            with self.subTest(q):
                self.assertTrue(asks_other_releases(q) and leans_on_the_table(q))
        for q in ("모든 vSphere 버전 지원 종료일", "전체 버전 지원 종료일 알려줘", "전체 릴리스 지원 종료일",
                  "all vsphere versions end of support", "all versions end of support"):
            with self.subTest(q):
                self.assertTrue(asks_other_releases(q))
                self.assertFalse(leans_on_the_table(q))

    def test_a_table_of_more_than_one_row_is_every_row(self):
        # eos_rows_shown reads the lean reply's rows: the product shows the release asked alone or every row.
        from brcm_mcp.handover import eos_rows_shown
        from vcenter_mcp.kb import VSPHERE_LIFECYCLE
        for q in ("vSphere 5.5 와 7 지원 종료일", "vSphere 7 과 8 지원 종료일", "vSphere 8 이상 지원 종료일", "vSphere 4 와 7 지원 종료일"):
            with self.subTest(q):
                text = self.converse([("vcenter_query", q)])[0][0]
                rows = [line for line in text.splitlines() if line.replace("**", "").startswith("| vSphere ")]
                self.assertEqual(len(rows), len(VSPHERE_LIFECYCLE))
                self.assertEqual(eos_rows_shown({"reply": text}), "every")
        self.assertEqual(eos_rows_shown({"reply": self.converse([("vcenter_query", "vSphere 7 지원 종료일")])[0][0]}), "asked")
        self.assertIsNone(eos_rows_shown({"reply": "| 버전 | 상태 |"}))

    def test_nothing_left_is_vcenters_sentence(self):
        from brcm_mcp.handover import EOS_LIST_NO_MORE
        from vcenter_mcp import tools as vc_tools
        self.assertEqual(EOS_LIST_NO_MORE, vc_tools.EOS_LIST_NO_MORE)

    def test_the_same_page_is_the_same_document_page_and_section(self):
        # #768 G-60 (review R771r5-3, A's note 1): the page number alone took another document's page, or another section
        # under that number in NSX's copy of the manual, for the page the user saw.
        from brcm_mcp.handover import same_page
        head = lambda h: {"headline": h}
        edge = "VCF 9.1 문서 p.2773 · Deploy an NSX Edge Cluster in the Additional VCF Instance"
        self.assertTrue(same_page(head(edge), head(edge)))
        self.assertTrue(same_page(head(edge), head(edge + " (이어서)")))
        self.assertTrue(same_page(head("KB 324542 · Process to troubleshooting virtual machine network connection issues:"),
                                  head("KB324542 · Process to troubleshooting virtual machine network connection issues:")))
        self.assertFalse(same_page(head(edge), head("VCF 9.1 문서 p.2773 · Set the Standby NSX Global Manager")))
        self.assertFalse(same_page(head("VCF 9.1 문서 p.115 · Installing"), head("NVIDIA vGPU 19 문서 p.115 · Installing")))
        self.assertFalse(same_page(head("KB 374141 · Resolution"), head("KB 374141 · Cause")))
        self.assertFalse(same_page(head("KB 374141 · Resolution"), head("KB 324542 · Resolution")))
        self.assertFalse(same_page(head("문서에서 해당 내용을 찾지 못했습니다."), head("문서에서 해당 내용을 찾지 못했습니다.")))
        self.assertFalse(same_page(None, head(edge)))
        # Both products' real headlines for the same page are still the same page (why same_page is there).
        texts, _ = self.ask_in_turn([("vcenter_query", "NSX Edge 배포 방법"), ("vcenter_query", "나머지 보여줘")])
        self.assertIn("p.2773", texts[1])
        self.assertNotIn("이어서 볼 쪽이 없는 답", texts[1])

    def test_the_chip_is_the_products(self):
        from brcm_mcp.handover import EOS_ALL, EOS_ALL_EN
        from vcenter_mcp import kb as vc_kb
        from nsx_mcp import kb as nsx_kb
        for kb in (vc_kb, nsx_kb):
            self.assertEqual((EOS_ALL, EOS_ALL_EN), (kb.VSPHERE_EOS_ALL, kb.VSPHERE_EOS_ALL_EN))

    def test_the_neighbours_keep_their_answers(self):
        # NSX's own product named: the other documents are not asked.
        text, calls = self.ask("NSX 9 지원 종료일")
        self.assertEqual(calls, ["nsx"])
        self.assertNotIn("EoGS²", text)
        # But NSX 4.x's date is a sourced one of vCenter's (vcf_eos, 2026-12-24), not a page of NSX's manual, and not vSphere's table.
        text, calls = self.ask("NSX 4.1 지원 종료일")
        self.assertEqual(calls, ["vcenter"])
        self.assertIn("VMware NSX 4.x 의 지원 종료(End of Service)는 2027-10-11 입니다. 출처: Broadcom KB 456708", text)
        self.assertNotIn("EoGS²", text)
        # A vCenter question NSX has no page for still goes to vCenter's article, as before.
        text, calls = self.ask("vCLS VM 이 없어졌어 왜 그래?")
        self.assertIn("376425", text)


class TestStarterChips(unittest.TestCase):
    """2026-11-23 (159): the chat showed no follow-up chips under an answer that had no `next` -- an error, a name that does
    not exist, a document not found, the gateway's own "nothing left to show". The user asked for chips under every answer:
    starter.py adds the product's own starting questions to a finished answer that offers none, and to nothing else."""

    def scripted(self, answers):
        """A gateway over one scripted ops_query and one vcenter_query: the plain-text layer on top, as on 159."""
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        from brcm_mcp.plain import make_plain_middleware
        m = FastMCP("t")

        @m.tool(name="ops_query")
        async def ops_query(request: str, name: str = "") -> dict:
            return dict(answers[request])

        @m.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = "") -> dict:
            return dict(answers[request])
        m.add_middleware(make_plain_middleware())
        m.add_middleware(make_middleware({"ops_query", "vcenter_query"}))
        return m

    CHIPS = "\n\n이어서 물어볼 만한 것:\n- "

    def test_an_error_the_product_phrased_ends_with_the_starting_questions(self):
        m = self.scripted({"x": {"error": "not_found", "suggested_reply": "'bvx-mcp' 이라는 이름의 객체가 없습니다."}})
        self.assertEqual(call_tool(m, "vcenter_query", {"request": "x"}),
                         "'bvx-mcp' 이라는 이름의 객체가 없습니다." + self.CHIPS
                         + "VM 목록 보여줘\n- 데이터스토어 목록 보여줘\n- 호스트 목록 보여줘")
        m = self.scripted({"x": {"ok": True, "reply": "알림이 없습니다."}})
        self.assertEqual(call_tool(m, "ops_query", {"request": "x"}),
                         "알림이 없습니다." + self.CHIPS + "알림 보여줘\n- 인프라 상태 괜찮아?\n- VM 목록 보여줘")

    def test_the_question_just_asked_is_not_offered_back(self):
        m = self.scripted({"알림 보여줘": {"ok": True, "reply": "알림이 없습니다."}})
        text = call_tool(m, "ops_query", {"request": "알림 보여줘"})
        self.assertEqual(text, "알림이 없습니다." + self.CHIPS + "인프라 상태 괜찮아?\n- VM 목록 보여줘")

    def test_an_answer_with_a_question_of_its_own_is_left_as_it_is(self):
        own = {"ok": True, "reply": "VM 3대", "next": ["나머지 보여줘"]}
        m = self.scripted({"x": own})
        self.assertEqual(call_tool(m, "vcenter_query", {"request": "x"}), "VM 3대" + self.CHIPS + "나머지 보여줘")
        # Written out as the finished list in the text or the note: it has them, wherever the model reads them.
        for where in ("reply", "note"):
            with self.subTest(where=where):
                done = {"ok": True, "reply": "VM 3대", "note": "x"}
                done[where] = done[where] + "\n\n이어서 물어볼 만한 것:\n- 호스트 목록 보여줘"
                from brcm_mcp import starter
                self.assertFalse(starter.ensure(done, "vcenter"))
                self.assertNotIn("next", done)

    def test_what_is_not_a_finished_answer_gets_none(self):
        from brcm_mcp import starter
        for what, payload in (("a table", {"ok": True, "headline": "VM 3개", "data": {"rows": []}}),
                              ("a hand-over", {"ok": True, "redirect": "other_tool", "suggested_reply": "x", "note": "call it"}),
                              ("a hand-over with a reply", {"redirect": "ops_query", "reply": ""}),
                              ("a sentence too long", {"error": "request_too_long", "reply": "입력이 너무 깁니다."}),
                              ("an empty reply", {"ok": True, "reply": "  "})):
            with self.subTest(what):
                self.assertFalse(starter.ensure(payload, "ops"), payload)
                self.assertNotIn("next", payload)
        for product in (None, "kb", "avi"):
            with self.subTest(product=product):
                self.assertFalse(starter.ensure({"ok": True, "reply": "x"}, product))
        m = self.scripted({"t": {"ok": True, "headline": "VM 3개", "rows": [{"이름": "a"}]},
                           "r": {"ok": True, "redirect": "other_tool", "suggested_reply": "x", "note": "call vcenter_query"}})
        self.assertNotIn("이어서 물어볼 만한 것", call_tool(m, "ops_query", {"request": "t"}))
        self.assertNotIn("이어서 물어볼 만한 것", call_tool(m, "ops_query", {"request": "r"}))

    def test_a_fleet_copys_answer_and_the_routers_question_back_get_none(self):
        # Review Q792-1 (R705-14): a chip with no target in it is asked of the default vCenter -- another environment's answer.
        from brcm_mcp import starter
        copy = {"ok": True, "reply": "무엇의 목록인지 알려 주세요.", "target": "legacy/ks-vcs7"}
        self.assertFalse(starter.ensure(copy, "vcenter"))
        self.assertNotIn("next", copy)
        ambiguous = {"error": "query_failed", "detail": "ambiguous domain: legacy/ks-vcs7, legacy/ks-vcs8",
                     "suggested_reply": "같은 이름이 여러 도메인에 있음. 다시 물어보기."}
        self.assertFalse(starter.ensure(ambiguous, "vcenter"))
        self.assertTrue(starter.ensure({"error": "query_failed", "detail": "x", "suggested_reply": "실패"}, "vcenter"))

    def test_an_answer_that_promises_the_rest_offers_it_first(self):
        # Review Q792-2 (demo 20): Operations says "WARNING 4건은 '나머지 보여줘' 로." and has no chip -- the chip is that.
        from brcm_mcp import starter
        said = {"ok": True, "reply": "알림 이어서: IMMEDIATE 3건 중 1 ~ 3번째(전체 10건). WARNING 4건은 '나머지 보여줘' 로."}
        m = self.scripted({"x": dict(said)})
        text = call_tool(m, "ops_query", {"request": "x"})
        self.assertTrue(text.endswith(self.CHIPS + "나머지 보여줘\n- 알림 보여줘\n- 인프라 상태 괜찮아?"), text)
        # The last page promises nothing: the starting questions only.
        last = {"ok": True, "reply": "알림 이어서: WARNING 4건 중 1 ~ 4번째(전체 10건)."}
        self.assertEqual(call_tool(self.scripted({"x": last}), "ops_query", {"request": "x"}),
                         last["reply"] + self.CHIPS + "알림 보여줘\n- 인프라 상태 괜찮아?\n- VM 목록 보여줘")
        self.assertEqual(starter.MORE, "나머지 보여줘")
        # A table's note may quote "나머지 보여줘" to tell the model it is a new call: what the user reads says nothing of
        # more, so the starting questions come without it (review Q792r2-3: reading the note too changed nothing visible
        # to the tests).
        noted = {"ok": True, "reply": "VM 5대입니다.", "note": "The rest is a new call: '나머지 보여줘'."}
        text = call_tool(self.scripted({"x": dict(noted)}), "vcenter_query", {"request": "x"})
        self.assertTrue(text.endswith(self.CHIPS + "VM 목록 보여줘\n- 데이터스토어 목록 보여줘\n- 호스트 목록 보여줘"), text)
        self.assertNotIn("나머지 보여줘", text)

    def test_the_gateways_questions_back_are_left_as_they_are(self):
        from brcm_mcp import starter
        self.assertEqual(starter.QUIET, {"gateway-issues-ask", "gateway-state-ask", "gateway-infra-name-ask", "gateway-targets",
                                         "gateway-logs-docs"})
        for source in starter.QUIET:
            with self.subTest(source=source):
                self.assertFalse(starter.ensure({"ok": True, "reply": "어느 쪽입니까?", "used": {"source": source}}, "ops", own=True))

    def test_an_error_taken_from_another_products_tool_gets_that_products_questions(self):
        # Review Q792-3: nsx_query "CPU 사용률" is answered by Operations; its no-data error is not NSX's.
        from brcm_mcp import starter
        error = {"error": "no_data", "suggested_reply": "Operations 에서 찾지 못했습니다."}
        from brcm_mcp.handover import as_result, result_payload
        token = starter.FROM.set("ops")
        try:
            got = result_payload(starter.ensured(as_result(dict(error)), "nsx_query", None, "CPU 사용률 보여줘"))
        finally:
            starter.FROM.reset(token)
        self.assertEqual(got["next"], starter.STARTERS["ops"])
        got = result_payload(starter.ensured(as_result(dict(error)), "nsx_query", None, "CPU 사용률 보여줘"))
        self.assertEqual(got["next"], starter.STARTERS["nsx"])            # no hand-over: the tool asked answered

    def test_the_hand_over_names_the_product_it_took_the_error_from(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        from brcm_mcp.plain import make_plain_middleware
        m = FastMCP("t")

        @m.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = "") -> dict:
            return {"ok": True, "redirect": "other_tool", "other_tool": "ops_query", "note": "call ops_query",
                    "suggested_reply": "x"}

        @m.tool(name="ops_query")
        async def ops_query(request: str, name: str = "") -> dict:
            return {"error": "no_data", "suggested_reply": "Operations 에서 찾지 못했습니다."}
        m.add_middleware(make_plain_middleware())
        m.add_middleware(make_middleware({"nsx_query", "ops_query"}))
        text = call_tool(m, "nsx_query", {"request": "CPU 사용률 보여줘"})
        self.assertIn("Operations 에서 찾지 못했습니다.", text)
        self.assertTrue(text.endswith(self.CHIPS + "알림 보여줘\n- 인프라 상태 괜찮아?\n- VM 목록 보여줘"), text)   # Operations', not NSX's

    def test_each_product_offers_its_own_and_only_what_is_answered_everywhere(self):
        from brcm_mcp import starter
        self.assertEqual(sorted(starter.STARTERS), ["logs", "nsx", "ops", "vcenter"])
        for product, chips in starter.STARTERS.items():
            with self.subTest(product=product):
                self.assertEqual(len(chips), starter.SHOWN)
                self.assertEqual(len(set(chips)), len(chips))
                for chip in chips:
                    # Nothing that names an object of one lab: it must be a question every lab answers.
                    self.assertNotRegex(chip, r"esx\d|ks-|bvx|sddc|sc-")
        self.assertEqual(starter.chips_for("nsx", "열린 알람 보여줘"), ["세그먼트 목록 보여줘", "트랜스포트 노드 상태 보여줘"])

    def test_the_answers_of_the_gateway_itself_are_asked_about_the_tool_the_model_called(self):
        # used.source "gateway-…": no product answered; the user asked ops_query, and gets Operations' questions.
        m = self.scripted({"x": {"ok": True, "reply": "이어서 보여줄 내용이 없습니다.", "used": {"source": "gateway-no-rest"}}})
        self.assertTrue(call_tool(m, "ops_query", {"request": "x"}).endswith(self.CHIPS + "알림 보여줘\n- 인프라 상태 괜찮아?\n- VM 목록 보여줘"))

    def test_the_answer_is_never_pushed_past_its_cap_and_the_switch_is_main(self):
        from unittest import mock
        from brcm_mcp import starter
        reply = "가" * 500
        wire = lambda p: len(json.dumps(p, ensure_ascii=False, indent=2))      # noqa: E731
        bare = {"ok": True, "reply": reply}
        size = [wire(dict(bare, next=starter.STARTERS["ops"][:k])) if k else wire(bare) for k in range(4)]
        self.assertTrue(size[0] < size[1] < size[2] < size[3])
        with mock.patch.dict(os.environ, {"OPS_MAX_RESPONSE_CHARS": str(size[1] - 1)}):
            tight = dict(bare)
            self.assertFalse(starter.ensure(tight, "ops"))                   # not even one fits: the answer is as it was
            self.assertNotIn("next", tight)
        with mock.patch.dict(os.environ, {"OPS_MAX_RESPONSE_CHARS": str(size[2] - 1)}):
            some = dict(bare)
            self.assertTrue(starter.ensure(some, "ops"))                     # fewer, never past the cap
            self.assertEqual(some["next"], ["알림 보여줘"])
            self.assertLessEqual(wire(some), size[2] - 1)
        with mock.patch.dict(os.environ, {"OPS_MAX_RESPONSE_CHARS": str(size[3])}):
            roomy = dict(bare)
            self.assertTrue(starter.ensure(roomy, "ops"))
            self.assertEqual(len(roomy["next"]), 3)
        # An answer the gateway made is fitted to whichever cap a site set smallest, not to one product's.
        with mock.patch.dict(os.environ, {"LOGS_MAX_RESPONSE_CHARS": "300"}):
            own = {"ok": True, "reply": "가" * 400}
            self.assertFalse(starter.ensure(own, "ops", own=True))
            self.assertTrue(starter.ensure({"ok": True, "reply": "가" * 400}, "ops"))   # a product's own: its own cap
        with mock.patch.dict(os.environ, {"BRCM_STARTER_CHIPS": "off"}):
            off = {"ok": True, "reply": "x"}
            self.assertFalse(starter.ensure(off, "ops"))
            m = self.scripted({"x": {"ok": True, "reply": "x"}})
            self.assertEqual(call_tool(m, "ops_query", {"request": "x"}), "x")

    def test_a_source_named_quiet_is_left_as_it_is(self):
        from unittest import mock
        from brcm_mcp import starter
        with mock.patch.object(starter, "QUIET", {"gateway-eos-every"}):
            quiet = {"ok": True, "reply": "x", "used": {"source": "gateway-eos-every"}}
            self.assertFalse(starter.ensure(quiet, "vcenter"))
        self.assertTrue(starter.ensure({"ok": True, "reply": "x", "used": {"source": "gateway-eos-every"}}, "vcenter"))

    def test_the_documents_chip_pressed_with_nothing_searched_is_left_as_it_is(self):
        # Review Q792r2-1 (b): "문서 검색이 이 문장을 받지 않았습니다 … 다시 물어 주세요" gets no starting questions -- on main it has
        # the chip back to the lines or none, and Logs' starting questions under it would be a second way out of an answer
        # that says to ask again.
        from brcm_mcp import starter
        self.assertIn("gateway-logs-docs", starter.QUIET)
        said = {"ok": True, "reply": "문서 검색이 이 문장을 받지 않았습니다.", "used": {"source": "gateway-logs-docs"}}
        self.assertFalse(starter.ensure(dict(said), "logs"))

    def test_the_product_of_a_dropped_answer_names_no_starting_questions(self):
        # Review Q792r2-2: the hand-over names the product it took an answer from (FROM). When that answer is dropped and the
        # tool the model called answers instead, the product named is not the one the user is reading.
        from unittest import mock
        from fastmcp import FastMCP
        from brcm_mcp import starter
        from brcm_mcp.handover import make_middleware
        from brcm_mcp.plain import make_plain_middleware
        m = FastMCP("t")

        @m.tool(name="logs_query")
        async def logs_query(request: str, name: str = "") -> dict:
            return {"ok": True, "reply": "지난 24시간 로그 요약입니다."}

        @m.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = "") -> dict:
            return {"error": "not_available_yet", "suggested_reply": "지금은 답하지 않습니다."}
        m.add_middleware(make_plain_middleware())
        m.add_middleware(make_middleware({"logs_query", "vcenter_query"}))
        seen = []
        real = starter.ensured

        def spy(*a, **k):
            seen.append(starter.FROM.get())
            return real(*a, **k)
        with mock.patch.object(starter, "ensured", spy):
            text = call_tool(m, "logs_query", {"request": "로그 번들 수집 방법 알려줘"})
        self.assertIn("지난 24시간 로그 요약입니다.", text)      # the documents declined: Logs answered, as on main
        self.assertEqual(seen, [None])

    def test_the_ledger_keeps_the_questions_the_user_saw(self):
        # A chip pressed in the next turn is read from the ledger's row: the starting questions are in it.
        from brcm_mcp import starter
        from brcm_mcp.handover import as_result, result_payload
        got = result_payload(starter.ensured(as_result({"ok": True, "reply": "x"}), "ops_query", None, "x"))
        self.assertEqual(got["next"], ["알림 보여줘", "인프라 상태 괜찮아?", "VM 목록 보여줘"])


class TestDocumentQuestionsAskedOfLogs(unittest.TestCase):
    """#766 L-14 (the #769 baseline), as the admin's plan on PR #782 has it: a document question asked of logs_query --
    "로그 번들 수집 방법", "hostd 로그 위치" -- was answered with the last 24 hours' log summary. Two reviews (R782, R782r2)
    showed that the shape of a sentence cannot choose between "documents" and "lines" without losing one side, so only the
    clear procedures move (logsdocs.DOCUMENTS); any other how-to keeps Logs' answer and gets a line and the documents chip
    (logsdocs.AMBIGUOUS); everything else is main. vCenter, Operations and Logs are the products' real code, vCenter with
    kb/vcenter loaded."""
    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident", "logs_correlate"}

    @classmethod
    def setUpClass(cls):
        kb = os.path.join(ROOT, "kb", "vcenter")
        if not os.path.isfile(os.path.join(kb, "kb-vcf91-vcenter-20261006.tar")):
            raise unittest.SkipTest("kb/vcenter not in this checkout")
        from vcenter_mcp.kb import KnowledgeBase
        cls.KB = KnowledgeBase(source=kb).load()

    def lab(self, **how):
        import test_incident as TI
        lab = TI.Lab(**how)
        lab.vc_svc.kb = self.KB
        return lab

    def shape(self, q):
        from brcm_mcp.handover import logs_document_shape
        return logs_document_shape(q)

    def routes(self, q, tool="logs_query", last=None, mounted=None):
        from brcm_mcp.handover import pre_route
        return pre_route(tool, q, {}, last, mounted or self.MOUNTED)

    def same(self, a, b):
        return still(json.dumps(a, ensure_ascii=False, sort_keys=True)) == still(json.dumps(b, ensure_ascii=False, sort_keys=True))

    def main_answer(self, q, tool="logs_query", starter=True):
        """main's answer: BRCM_LOGS_DOCS=off turns every part of this off (no route, no line, no chip).
        `starter=False` also turns the starting questions off (starter.py, #792): an answer that already has a chip of its
        own gets none of them, so what the line and the chip are added to is Logs' answer without them."""
        from unittest import mock
        with mock.patch.dict(os.environ, self.main_env(starter)):
            return self.lab().ask(tool, q)

    @staticmethod
    def main_env(starter=True):
        env = {"BRCM_LOGS_DOCS": "off"}
        if not starter:
            env["BRCM_STARTER_CHIPS"] = "off"
        return env

    @staticmethod
    def asked(lab, since=0):
        """The product calls made for the user: the tools, without the gateway's marked check of the log place."""
        from brcm_mcp import logsdocs
        return [c[0] for c in lab.calls[since:] if logsdocs.LOG_PLACE_MARK not in c[1]]

    def is_mains(self, out, main, chip):
        """`out` is what main answers: Logs' answer (`main`, read with the switch off, which also takes main's own line
        and chip away) with the line after it and the documents chip last -- or, with no chip, that answer itself."""
        from brcm_mcp import logsdocs
        if not chip:
            self.assertTrue(self.same(out, main), str(out)[:300])
            return
        self.assertTrue(self.same(out["reply"], main["reply"].rstrip() + "\n\n" + logsdocs.LINE), out["reply"][-200:])
        self.assertEqual(out.get("next"), (main.get("next") or []) + [chip])
        self.assertTrue(self.same({k: v for k, v in out.items() if k not in ("reply", "next")},
                                  {k: v for k, v in main.items() if k not in ("reply", "next")}))

    # ---------------------------------------------------------------- which shape
    CLEAR = ("로그 번들 수집 방법 알려줘", "ESXi 로그 번들 어떻게 받아?",
             "syslog 설정 가이드 문서", "ESXi 로그를 VCF Operations for Logs 로 보내려면?", "vm-support 어떻게 실행해?",
             "How do I collect ESXi log bundles?", '"vCenter 로그 번들 수집 방법" 문서 보여줘',
             "syslog 포워딩 설정하려면", "vCenter syslog 전달 설정 어떻게 해?", "로그 보존 기간 설정 어떻게 해?", "ESXi 로그 레벨 변경 방법",
             "ESXi syslog 원격 서버 지정하는 법", "VCF Operations for Logs 에 ESXi 등록하는 방법", "how to change ESXi log level",
             "vCenter 로그 레벨 바꾸는 법", "로그 보존 기간 늘리는 방법", "Log Insight 에이전트 설치하는 법",
             # A bundle's own procedure verbs, heading the ask (R782r3-1): 받다, 실행하다, 만들다.
             "로그 번들 받는 방법", "vm-support 실행 방법", "support bundle 만드는 법", "vm-support 사용법 알려줘",
             "how to run vm-support", "vm-support 실행은 어떻게 해?")
    # The place of a named log (handover.WHERE_SHAPE, the admin's decision 11-23 on R782r3-2): Logs' answer and the documents
    # chip. The pages are loaded, but the search does not tie a component word to its product -- about 11 of 33 opened the
    # right page ("vmkernel 로그 위치" got the note 'NSX 로그 위치') -- until the component dictionary (#764 K-61).
    WHERE = ("vCenter 로그 파일 경로 어디야?", "hostd 로그 위치 알려줘", "vpxd.log 경로", "Where are the vCenter logs stored?",
             "vmkernel.log 위치 어디야", "vCenter 로그 어디 있어?", "hostd 로그 어디", "fdm 로그 어디야", "vSAN 로그 위치",
             "ESXi 호스트 로그 위치 알려줘", "vpxa 로그 경로", "where do I find the hostd log file")
    # Review R782r3-1: 번들 or vm-support with a how-to ending whose head is 확인·보는·찾는 -- who ran it and when is in
    # shell.log and hostd, which only Logs reads. The fourteen the reviewer found, and their neighbours.
    BUNDLE_SEEN = ("누가 로그 번들 수집했는지 확인하는 법", "support bundle 수집 이력 어떻게 봐", "vm-support 실행 기록 어떻게 봐?",
                   "로그 번들 받은 기록 확인 방법", "번들 생성 로그 보는 법", "로그 번들 생성 이력 찾는 방법",
                   "vm-support 로그 어떻게 확인해?", "log bundle 받은 사람 찾는 법", "how do I find when the log bundle was collected",
                   "로그 번들 수집 결과 보는 방법", "번들 로그 어떻게 봐", "로그 번들 내용 확인하는 방법",
                   "로그 번들 수집이 됐는지 확인하는 법", "support bundle 생성 기록 어떻게 확인해",
                   "누가 vm-support 돌렸는지 확인하는 방법", "vm-support 언제 돌렸는지 보는 법", "vm-support 돌린 호스트 찾는 법",
                   "how to see who ran vm-support", "how to check the support bundle history", "로그 번들 KB")
    # Review R782r3-1: a period as Logs itself reads it (logs_mcp.timewin.parse_window), which the gateway's copy did not.
    PERIOD = ("새벽 3시 로그 수집 방법", "어젯밤 2시~3시 로그 수집 방법", "2시부터 3시까지 로그 번들 수집 방법",
              "2026-11-20 로그 수집 방법", "어젯밤 로그 번들 수집 방법", "현재 로그 수집 방법", "현재 syslog 설정 방법",
              "지난밤 로그 번들 받는 방법", "11월 20일 로그 수집 방법", "last night log bundle 수집 방법")
    # How-tos whose shape does not tell a procedure from a request for this environment's lines (review R782r2-1's 128 and
    # the how-tos the plan gives up: "로그 확인 방법", "로그 보는 법", "PSOD 분석 가이드").
    UNCLEAR = ("로그인 실패 어떻게 확인해?", "로그 수집 상태 확인 방법", "how do I check the logs", "vpxd 오류 어떻게 확인해?",
               "SSH 로그인 기록 확인 방법", "hostd 에러 어떻게 봐?", "로그 확인 방법", "로그 보는 법 알려줘", "PSOD 분석 가이드",
               "PSOD 트러블슈팅 KB 알려줘", "KB article for PSOD", "로그 안 들어오는 호스트 확인 방법", "오류 로그 어떻게 확인해?",
               "esx08 로그 확인 방법", "esx08 로그 번들 수집 방법", "esx08 syslog 설정 방법", "vCenter 로그 번들 다운로드 절차",
               "Logs 에서 로그 export 하는 법", "PSOD 로그 수집 방법", "vMotion 실패 로그 수집 방법", "esx08 로그 어떻게 봐", "로그 보려면",
               "hostd 로그 KB 있어?", "로그 수집 안 되는 호스트 찾는 법", "how to find failed logins")
    # Value questions (reviews R782 and R782r2): not a how-to at all, or one that says it asks for lines.
    VALUE = ("esx08 오류 로그 보여줘", "지난 24시간 hostd 오류", '로그 번들 받았는데 "lost access to volume" 줄 있어?',
             'vpxd 로그에서 "Failed to connect" 찾아줘', "지난 1시간 vMotion 실패 로그 경로 어디야?", "esx08 로그에 나온 KB 보여줘",
             "로그에 나온 오류 해결 방법 찾아줘", "esx08 재부팅 원인 찾는 법", "오늘 esx08 장애 원인과 해결 방법",
             "esx08 어떻게 된건지 로그 확인해줘", "esx08 APD 로그 어디서 났어?", "로그 다운로드 경로 알려줘", "해결 방법 알려줘",
             "관련 문서", "이어서 보려면", "8.50 KB", "esx08 syslog 설정 보여줘", "로그 오류 어디야", "vpxd 로그 오류 위치",
             "where are the errors", "esx08 로그 어떻게 수집되고 있어", "로그 수집 어떻게 하고 있어", "syslog 어떻게 설정되어 있어",
             "방금 로그 KB 있어?", "그 오류 문서 있어?", "위에 나온 로그 KB", "that error KB", "esx08 로그 어디야", "로그 어디 있어?",
             "Edge 로그 어디서 봐", "vmkernel.log 어디서 봐?", "지난 1시간 로그 확인 방법", "어제 로그 수집 방법", "로그 어떻게 보고 있어",
             "how to fix 말고 esx08 로그 보여줘", "esx08 로그에서 PSOD 찾는 방법 말고 그냥 보여줘", "최근 오류 보는 법",
             "어제 로그 어떻게 봐?", "how do I see errors from last night", "로그 보존 기간 얼마야?",
             "What is the default log retention in VCF Operations for Logs?", "vCenter 경로 어디야", "ESXi 호스트 위치 알려줘")

    def test_the_clear_procedures_go_to_the_documents(self):
        from brcm_mcp import logsdocs
        from brcm_mcp.handover import LOGS_DOCS
        from brcm_mcp.handover import KB_HOWTO
        for q in self.CLEAR:
            with self.subTest(q=q):
                self.assertEqual(self.shape(q), logsdocs.DOCUMENTS)
                # main's _kb_howto already sends some ("ESXi 로그 레벨 변경 방법"); it comes first and is left as it was.
                self.assertIn(self.routes(q), ([("vcenter_query", LOGS_DOCS)], [("vcenter_query", KB_HOWTO)]))
        self.assertEqual(self.routes("로그 번들 수집 방법 알려줘"), [("vcenter_query", LOGS_DOCS)])
        self.assertEqual(self.routes("NSX 로그 번들 수집 방법"), [("nsx_query", LOGS_DOCS)])
        # Only from logs_query; other tools keep their own routes.
        self.assertNotIn(("vcenter_query", LOGS_DOCS), self.routes("로그 번들 수집 방법 알려줘", tool="ops_query"))

    def test_an_unclear_how_to_and_a_value_question_stay_with_logs(self):
        from brcm_mcp import logsdocs
        from brcm_mcp.handover import LOGS_DOCS
        for q in self.UNCLEAR:
            with self.subTest(q=q):
                self.assertEqual(self.shape(q), logsdocs.AMBIGUOUS)
                self.assertNotIn(LOGS_DOCS, [w for _, w in self.routes(q)])
        for q in self.VALUE + self.PERIOD:
            with self.subTest(q=q):
                self.assertIsNone(self.shape(q))
                self.assertNotIn(LOGS_DOCS, [w for _, w in self.routes(q)])

    def test_a_bundle_how_to_goes_to_the_documents_only_when_its_verb_heads_the_ask(self):
        # R782r3-1 (mutation M15): 번들 with any how-to ending was a clear procedure.
        from brcm_mcp import logsdocs
        from brcm_mcp.handover import LOGS_DOCS
        for q in self.BUNDLE_SEEN:
            with self.subTest(q=q):
                self.assertEqual(self.shape(q), logsdocs.AMBIGUOUS)
                self.assertNotIn(LOGS_DOCS, [w for _, w in self.routes(q)])
        # Logs answers, body as on main, with the line and the chip -- the documents are not called.
        for q in self.BUNDLE_SEEN[:3]:
            with self.subTest(asked=q):
                lab = self.lab()
                out = lab.ask("logs_query", q)
                main = self.main_answer(q)
                self.assertEqual([c[0] for c in lab.calls], ["logs_query"])
                self.assertTrue(self.same(out["reply"], main["reply"].rstrip() + "\n\n" + logsdocs.LINE), out["reply"][-200:])

    def test_the_period_is_the_one_logs_reads(self):
        # R782r3-1: the period words were a copy of Logs' parse_window, and fell behind it. Now Logs is asked -- and with
        # logs_mcp unreadable every sentence is a value question: the route is off (main), not guessed.
        import logging
        from unittest import mock
        from brcm_mcp import backends, handover, logsdocs
        from logs_mcp.timewin import parse_window
        for q in self.PERIOD + ("지난 1시간 로그 확인 방법", "어제 로그 수집 방법"):
            with self.subTest(q=q):
                self.assertFalse(parse_window(q)[2].endswith("(default)"))
                self.assertTrue(backends.logs_reads_period(q))
        for q in ("로그 번들 수집 방법 알려줘", "syslog 포워딩 설정하려면", "로그 확인 방법"):
            with self.subTest(q=q):
                self.assertFalse(backends.logs_reads_period(q))
        # A month beside a how-to: Logs reads the month since 12-29, and the question is the documents' still.
        for q in ("작년 vCenter 로그 번들 수집 방법", "12월 패치 후 로그 번들 수집 방법", "11월 로그 번들 수집 방법", "다음 달부터 syslog 전송 설정 방법", "크리스마스 패치 후 로그 번들 수집 방법", "크리스마스 이후 로그 번들 수집 방법", "작년 크리스마스 로그 번들 수집 방법",
                  "11월 한 달 로그 번들 수집 방법", "추석 연휴 로그 번들 수집 방법"):
            with self.subTest(q):
                self.assertFalse(backends.logs_reads_period(q))
                self.assertEqual([t for t, _ in handover.pre_route("logs_query", q, {}, None, {"vcenter_query", "logs_query"})], ["vcenter_query"])
        with mock.patch.object(backends, "_warned", set()), mock.patch.dict(sys.modules, {"logs_mcp.timewin": None}):
            logging.disable(logging.CRITICAL)
            try:
                for q in self.CLEAR[:4] + self.UNCLEAR[:4] + ("로그 확인 방법 문서에서 찾아줘",):
                    with self.subTest(unreadable=q):
                        self.assertIsNone(self.shape(q))
            finally:
                logging.disable(logging.NOTSET)
        self.assertEqual(self.shape("로그 번들 수집 방법 알려줘"), logsdocs.DOCUMENTS)

    def test_a_period_sentence_is_mains_answer_byte_for_byte(self):
        # The five of R782r3-1 that lost main's window answer ("02:00 ~ 04:00 …: 받은 로그 0줄") to a document page.
        for q in self.PERIOD[:6]:
            with self.subTest(q=q):
                lab = self.lab()
                out = lab.ask("logs_query", q)
                self.assertEqual([c[0] for c in lab.calls], ["logs_query"])
                self.assertTrue(self.same(out, self.main_answer(q)), str(out)[:300])

    def test_a_procedure_word_heads_the_ask_or_the_shape_is_unclear(self):
        # The procedure word must head the ask (R782r2-1): "수집 상태 확인 방법" asks to SEE the collection, which Logs answers.
        from brcm_mcp import handover, logsdocs
        for q, want in (("로그 수집 방법", logsdocs.DOCUMENTS), ("로그 수집 상태 확인 방법", logsdocs.AMBIGUOUS),
                        ("syslog 설정하는 법", logsdocs.DOCUMENTS), ("syslog 설정 보는 법", logsdocs.AMBIGUOUS),
                        ("ESXi 로그 전달 설정 방법", logsdocs.DOCUMENTS), ("로그 전달 확인 방법", logsdocs.AMBIGUOUS),
                        # A Logs topic or a fault makes even a procedure's words unclear (plan 2): Logs answers, the chip is there.
                        ("vSAN 로그 수집 방법", logsdocs.AMBIGUOUS), ("로그 수집 실패 확인 방법", logsdocs.AMBIGUOUS),
                        # The fault word alone, with a procedure head and no Logs topic (mutation M13 of R782r3-5) -- "안 될 때" too.
                        ("로그 전달 실패 시 설정 방법", logsdocs.AMBIGUOUS), ("로그 전달 안 될 때 설정 방법", logsdocs.AMBIGUOUS),
                        ("로그 수집 안 되면 어떻게 설정해", logsdocs.AMBIGUOUS), ("how to configure log forwarding after a failure", logsdocs.AMBIGUOUS),
                        ("로그 전달 설정 방법", logsdocs.DOCUMENTS),
                        # The place of a named log is its own shape, read by WHERE_SHAPE whether or not it names a Logs topic.
                        ("hostd 로그 위치", handover.WHERE_SHAPE), ("vmkernel.log 위치 어디야", handover.WHERE_SHAPE),
                        ("vCenter 로그 파일 경로 어디야?", handover.WHERE_SHAPE)):
            with self.subTest(q=q):
                self.assertEqual(self.shape(q), want)

    # The component sentences of WHERE (the operations note's tables name them) and the rest (a product named alone, a
    # component the note does not hold): only the product that loaded the note can tell which is which.
    COMPONENT = ("hostd 로그 위치 알려줘", "vpxd.log 경로", "vmkernel.log 위치 어디야", "hostd 로그 어디", "fdm 로그 어디야",
                 "vpxa 로그 경로", "where do I find the hostd log file")
    NOT_A_COMPONENT = ("vCenter 로그 파일 경로 어디야?", "Where are the vCenter logs stored?", "vCenter 로그 어디 있어?",
                       "vSAN 로그 위치", "ESXi 호스트 로그 위치 알려줘")
    # Review R807b-1: components of the note that vCenter, asked the sentence itself, answers with something else -- its
    # VMkernel adapter table, a not_found for the name "vmkernel.log". A yes-or-no check said yes to them, and the
    # sentence asked next was answered with those, dropped here and remembered there.
    TAKEN_BY_A_VCENTER_RUNG = ("vmkernel 로그 어디 있어?", "vmkernel.log 어디 있어", "vmkernel.log 어디 있어?", "vmkernel.log 경로 알려줘")

    def test_the_place_of_a_named_log_is_the_notes_rows_or_else_logs_answer_with_the_chip(self):
        # Until #801 the where shape was Logs' answer with the documents chip (R782r3-2, the admin's decision 11-23: sent to
        # the documents, the page was another product's or a miss two times in three). vCenter now answers a named
        # component from the operations note's own rows (#764 K-61). The sentence is asked of it once, under a mark: the
        # rows are the answer, or vCenter says "not a component" (having remembered nothing) and the sentence is Logs',
        # with the line and the chip. No answer is asked for and dropped (reviews R807-2, R807b-1).
        from brcm_mcp import handover, logsdocs
        from brcm_mcp.handover import LOGS_DOCS, LOGS_DOCS_CHIP, LOGS_WHERE, logs_document_chip, pre_route
        self.assertEqual(handover.WHERE_SHAPE, logsdocs.COMPONENT)
        self.assertEqual(set(self.COMPONENT) | set(self.NOT_A_COMPONENT), set(self.WHERE))
        for q in self.WHERE:
            with self.subTest(q=q):
                self.assertEqual(self.shape(q), logsdocs.COMPONENT)
                # pre_route alone has asked nobody: it names no route that holds only when vCenter answers with the rows
                # (the routing baseline reads it bare). Asked by the middleware for its marked call, the route.
                self.assertEqual(self.routes(q), [])
                self.assertEqual(pre_route("logs_query", q, {}, None, self.MOUNTED, log_component=True),
                                 [("vcenter_query", LOGS_WHERE)])
                self.assertNotIn(LOGS_DOCS, [w for _, w in self.routes(q)])
                chip = logs_document_chip(q)
                self.assertEqual(self.shape(chip), logsdocs.CHIP)
                self.assertEqual(self.routes(chip, last="logs"), [("vcenter_query", LOGS_DOCS_CHIP)])
        # No vCenter mounted, or an NSX word (kb/nsx has no operations note): no route even on a yes -- nobody is asked.
        self.assertEqual(pre_route("logs_query", "hostd 로그 위치", {}, None, {"logs_query", "ops_query"}, log_component=True), [])
        for q in ("NSX Manager 로그 어디", "NSX 로그 위치", "NSX Edge 로그 경로"):
            with self.subTest(nsx=q):
                self.assertEqual(self.shape(q), logsdocs.COMPONENT)
                self.assertEqual(pre_route("logs_query", q, {}, None, self.MOUNTED, log_component=True), [])
                lab = self.lab()
                out = lab.ask("logs_query", q)
                self.assertEqual(lab.calls, [("logs_query", q, "")])
                self.is_mains(out, self.main_answer(q, starter=False), logs_document_chip(q))
        for q in self.COMPONENT + self.TAKEN_BY_A_VCENTER_RUNG:
            with self.subTest(component=q):
                self.assertEqual(self.shape(q), logsdocs.COMPONENT)
                lab = self.lab()
                out = lab.ask("logs_query", q)
                # ONE product call, the marked one, and its answer is the user's: nothing asked beside it, nothing dropped.
                self.assertEqual(lab.calls, [("vcenter_query", logsdocs.where_request(q), "")])
                self.assertEqual(out.get("source"), "kb", str(out)[:300])
                self.assertIn("출처: 운영 메모(opsnote", out["reply"])
                self.assertNotIn("log_component", out)
                self.assertRegex(str(out.get("headline")), r"로그 위치|logs are")
                self.assertIn("/var/log/", out["reply"])
                # The way back to this environment's lines in one press, as under every document answer of this route.
                self.assertEqual(out["next"][-1], handover.logs_lines_chip(q))
                self.assertNotIn(logsdocs.LINE, out["reply"])
                self.assertNotIn(logsdocs.LOG_PLACE_MARK, json.dumps(out, ensure_ascii=False))
        for q in self.NOT_A_COMPONENT + ("vCenter 로그 위치", "Operations 로그 위치", "envoy 로그 경로"):
            with self.subTest(not_a_component=q):
                lab = self.lab()
                out = lab.ask("logs_query", q)
                # The marked call and Logs: vCenter said "not a component" and was asked nothing else.
                self.assertEqual(lab.calls, [("vcenter_query", logsdocs.where_request(q), ""), ("logs_query", q, "")])
                self.assertNotEqual(out.get("source"), "kb")
                self.is_mains(out, self.main_answer(q, starter=False), logs_document_chip(q))
                self.assertIsNone(self.turn(lab).dropped)
                n = len(lab.calls)
                lab.ask("logs_query", "나머지 보여줘")                      # Logs answered, Logs continues
                self.assertEqual([c[0] for c in lab.calls[n:]], ["logs_query"])
        # Pressed, from either tool: the documents, asked by the chip's core. main's own sentence again: the first version
        # of this change pinned "vCenter 로그 어디 문서에서 찾아줘" -> KB 312194, which held only because the dropped answer
        # to the question before was KB 312194 in vCenter's memory (R807-2 at work; asked fresh, main opens KB 326327).
        for tool in ("logs_query", "vcenter_query"):
            with self.subTest(tool=tool):
                lab = self.lab()
                lab.ask("logs_query", "vCenter 로그 파일 경로 어디야?")
                n = len(lab.calls)
                out = lab.ask(tool, "vCenter 로그 파일 경로 어디 문서에서 찾아줘")
                self.assertEqual(lab.calls[n:], [("vcenter_query", "vCenter 로그 파일 경로 어디", "")])
                self.assertEqual(out.get("source"), "kb", str(out)[:300])
                self.assertIn("312194", str(out.get("headline")))        # Location and Contents of vCenter Server log files

    @staticmethod
    def turn(lab):
        """The gateway's memory of the lab's one conversation."""
        from brcm_mcp.handover import Turn
        found = [t for m in lab.parent.middleware for t in getattr(m, "_turns", {}).values() if isinstance(t, Turn)]
        assert len(found) == 1, found
        return found[0]

    def test_the_log_place_mark_is_the_products(self):
        # A copy (rule 1's marked calls): the gateway's against vCenter's own. NSX has none -- its bundle has no note.
        from brcm_mcp import logsdocs
        import vcenter_mcp.tools as vc_tools
        import nsx_mcp.query as nsx_query
        import nsx_mcp.tools as nsx_tools
        self.assertEqual(logsdocs.LOG_PLACE_MARK, vc_tools.LOG_PLACE_MARK)
        self.assertIn(vc_tools.LOG_PLACE_MARK, logsdocs.where_request("hostd 로그 위치"))
        self.assertTrue(logsdocs.where_request("hostd 로그 위치").endswith("hostd 로그 위치"))
        self.assertFalse(hasattr(nsx_tools, "LOG_PLACE_MARK") or hasattr(nsx_query, "LOG_PLACE_MARK"))
        # Only vCenter's own yes counts: a failure, a refusal, an older vCenter that answers the sentence itself.
        self.assertTrue(logsdocs.names_component({"ok": True, "log_component": True}))
        for other in (None, {}, {"ok": True, "log_component": False}, {"ok": True, "log_component": "yes"},
                      {"ok": True, "log_component": True, "error": "query_failed"}, {"ok": True, "source": "kb", "reply": "…"}):
            with self.subTest(other=other):
                self.assertFalse(logsdocs.names_component(other))
        self.assertTrue(logsdocs.where_request("hostd 로그 위치").startswith(vc_tools.LOG_PLACE_MARK))
        # Review R807b-3: 0 is not "the shortest limit" (it was read as 1 s) and not "off" (BRCM_LOGS_DOCS=off is): the
        # default, as a negative number, nan and a word are. A positive number is kept within 1 to 30.
        for value, seconds in (("x", 5.0), ("", 5.0), ("0", 5.0), ("0.0", 5.0), ("-3", 5.0), ("nan", 5.0), ("-inf", 5.0),
                               ("0.2", 1.0), ("1", 1.0), ("12", 12.0), ("99", 30.0), ("inf", 30.0)):
            with self.subTest(value=value), mock_env(BRCM_LOGS_WHERE_TIMEOUT=value):
                self.assertEqual(logsdocs.where_timeout(), seconds)
        with mock_env():
            os.environ.pop("BRCM_LOGS_WHERE_TIMEOUT", None)
            self.assertEqual(logsdocs.where_timeout(), 5.0)
        # The switch of the whole feature: nothing is asked of vCenter, and the answer is main's.
        with mock_env(BRCM_LOGS_DOCS="off"):
            lab = self.lab()
            lab.ask("logs_query", "hostd 로그 위치")
            self.assertEqual(lab.calls, [("logs_query", "hostd 로그 위치", "")])

    def test_a_no_is_not_a_turn_and_the_rows_are_one(self):
        from brcm_mcp import logsdocs
        # "Not a component": the gateway's own question. Turn.last_product, the count of answers and vCenter's "was
        # asked" note are the user's calls' alone (vCenter's own memory: the product's test holds that side).
        lab = self.lab()
        lab.ask("ops_query", "진행 중 알림 보여줘")
        turn = self.turn(lab)
        before = turn.answers
        out = lab.ask("logs_query", "vCenter 로그 위치")
        self.assertEqual(self.asked(lab)[-1:], ["logs_query"])
        self.assertEqual((turn.last_product, turn.answers), ("logs", before + 1))       # Logs' answer, once
        self.assertEqual((turn.where_chips, turn.dropped), ((), None))
        self.assertNotIn(logsdocs.LOG_PLACE_MARK, json.dumps(out, ensure_ascii=False))
        # The rows: the user's answer, from vCenter -- booked as any vCenter answer is, once.
        lab = self.lab()
        lab.ask("ops_query", "진행 중 알림 보여줘")
        turn = self.turn(lab)
        before = turn.answers
        out = lab.ask("logs_query", "vmkernel 로그 어디 있어?")
        self.assertEqual((turn.last_product, turn.answers), ("vcenter", before + 1))
        self.assertIsNone(turn.dropped)
        self.assertEqual(turn.where_chips, tuple(out["next"][:-1]))
        from brcm_mcp.handover import NEXT_TURN
        self.assertIn(NEXT_TURN, str(out.get("note")))                                  # steered as a document answer is
        # And what follows it is what follows the same rows asked of vcenter_query: one conversation, not two.
        for tool, follow in (("vcenter_query", "나머지 보여줘"), ("logs_query", "나머지 보여줘"), ("vcenter_query", "관련 문서 보여줘"),
                             ("vcenter_query", "해결 방법"), ("ops_query", "해결 방법"), ("vcenter_query", "VM 목록 보여줘")):
            with self.subTest(tool=tool, follow=follow):
                via_logs, direct = self.lab(), self.lab()
                via_logs.ask("logs_query", "hostd 로그 위치")
                direct.ask("vcenter_query", "hostd 로그 위치")
                n, m = len(via_logs.calls), len(direct.calls)
                self.assertTrue(self.same(via_logs.ask(tool, follow), direct.ask(tool, follow)))
                self.assertEqual(via_logs.calls[n:], direct.calls[m:])

    def test_the_marks_text_in_a_users_sentence_is_not_the_mark(self):
        # Review R807b-2: only a request that starts with the mark is the gateway's. A sentence that has the text in it
        # is asked as on main -- and is never wrapped in the mark by the gateway.
        from brcm_mcp import logsdocs
        from brcm_mcp.handover import logs_document_chip, logs_document_shape
        mark = logsdocs.LOG_PLACE_MARK
        for tool in ("logs_query", "vcenter_query"):
            for q in (f"hostd 로그 위치 {mark}", f"hostd {mark} 로그 위치", f"esx08 오류 로그 {mark} 보여줘"):
                with self.subTest(tool=tool, q=q):
                    lab = self.lab()
                    out = lab.ask(tool, q)
                    self.assertFalse([c for c in lab.calls if c[1].startswith(mark)])
                    chip = logs_document_chip(q) if tool == "logs_query" and logs_document_shape(q) else ""
                    self.is_mains(out, self.main_answer(q, tool=tool, starter=not chip), chip)

    def test_a_dropped_page_is_not_what_vcenter_follows_up(self):
        # Review R807-2: logs_query "vCenter 로그 위치" asked vCenter the sentence and dropped KB 312194; vcenter_query
        # "관련 문서 보여줘" then answered "… (앞서 본 KB 312194 외)", a page the user never saw (15 of 24 follow-ups changed;
        # R807b-1: 32 of 84 where the second of two calls was dropped). A where sentence that is not a component leaves
        # every follow-up what it is on main, where vCenter was never asked: 6 sentences x 5 follow-ups x 3 contexts.
        for before in ((), (("vcenter_query", "ESXi 호스트 연결 끊김 해결 방법"),), (("vcenter_query", "VM 목록 보여줘"),)):
            for where in ("vCenter 로그 위치", "vSAN 로그 위치", "envoy 로그 경로", "Operations 로그 위치", "ESXi 호스트 로그 위치 알려줘",
                          "Where are the vCenter logs stored?"):
                for tool, follow in (("vcenter_query", "관련 문서 보여줘"), ("vcenter_query", "해결 방법"), ("ops_query", "해결 방법"),
                                     ("vcenter_query", "나머지 보여줘"), ("vcenter_query", "다음 내용 보여줘")):
                    with self.subTest(before=before, where=where, tool=tool, follow=follow):
                        lab = self.lab()
                        for t, q in before:
                            lab.ask(t, q)
                        lab.ask("logs_query", where)
                        self.assertEqual(self.asked(lab)[-1:], ["logs_query"])
                        n = len(lab.calls)
                        out = lab.ask(tool, follow)
                        with mock_env(**self.main_env()):
                            main_lab = self.lab()
                            for t, q in before:
                                main_lab.ask(t, q)
                            main_lab.ask("logs_query", where)
                            m = len(main_lab.calls)
                            main = main_lab.ask(tool, follow)
                        self.assertEqual(lab.calls[n:], main_lab.calls[m:])
                        self.assertTrue(self.same(out, main), f"{str(out)[:300]}\n!=\n{str(main)[:300]}")
                        if not before:
                            self.assertNotIn("312194", json.dumps(out, ensure_ascii=False))

    def test_a_vcenter_that_hangs_or_fails_leaves_the_sentence_to_logs(self):
        # Review R807-3: the documents call had no time limit, and a hung vCenter held Logs' answer for as long (30 s in
        # the lab). The one marked call is bounded (BRCM_LOGS_WHERE_TIMEOUT), and past it -- or on a failure -- Logs
        # answers as on main; nothing of vCenter's is booked.
        from brcm_mcp import logsdocs
        from brcm_mcp.handover import logs_document_chip
        for vc in ("hang", "down"):
            for q in ("hostd 로그 위치", "vCenter 로그 위치"):
                with self.subTest(vc=vc, q=q), mock_env(BRCM_LOGS_WHERE_TIMEOUT="1"):
                    lab = self.lab(vc=vc)
                    started = time.monotonic()
                    out = lab.ask("logs_query", q)
                    took = time.monotonic() - started
                    self.assertLess(took, 10, f"{took:.1f} s")
                    self.assertEqual(lab.calls, [("vcenter_query", logsdocs.where_request(q), ""), ("logs_query", q, "")])
                    self.is_mains(out, self.main_answer(q, starter=False), logs_document_chip(q))
                    self.assertEqual((self.turn(lab).dropped, self.turn(lab).last_product), (None, "logs"))

    def test_the_component_answers_chips_open_what_they_say(self):
        # The component answer's own chip has 로그 in its title ("ESXi 호스트 로그 위치 (p.1) 보여줘"): asked of logs_query --
        # the tool the model just used -- the 로그 guard of _logs_doc_ref sent it to Logs' 24-hour summary (measured 11-26).
        # The chips that answer handed out are remembered as written (Turn.where_chips), and only such a sentence moves.
        from brcm_mcp import handover
        for tool in ("logs_query", "vcenter_query"):
            with self.subTest(tool=tool):
                lab = self.lab()
                first = lab.ask("logs_query", "hostd 로그 위치")
                page = first["next"][0]
                self.assertRegex(page, r"\(p\.\d+\) 보여줘$")
                self.assertEqual(self.turn(lab).where_chips, (page,))    # not the chip back to the lines: that one is Logs'
                n = len(lab.calls)
                out = lab.ask(tool, page)
                self.assertEqual(lab.calls[n:], [("vcenter_query", page, "")])
                self.assertEqual(out.get("source"), "kb")
                self.assertIn("ESXi 호스트 로그 위치", str(out.get("headline")))
                self.assertNotIn("출처: 운영 메모(opsnote", str(out.get("reply")))    # the note's page, opened: not the rows again
                self.assertEqual(self.turn(lab).where_chips, ())
                n = len(lab.calls)
                lab.ask("logs_query", "나머지 보여줘")                      # and the page is what is continued
                self.assertEqual([c[0] for c in lab.calls[n:]], ["vcenter_query"])
        # Every chip of an answer with two tables.
        lab = self.lab()
        first = lab.ask("logs_query", "vmkernel 로그 위치")
        self.assertEqual(self.turn(lab).where_chips, ("ESXi 호스트 로그 위치 (p.1) 보여줘", "NSX 로그 위치 (p.1) 보여줘"))
        n = len(lab.calls)
        out = lab.ask("logs_query", "NSX 로그 위치 (p.1) 보여줘")
        self.assertEqual(lab.calls[n:], [("vcenter_query", "NSX 로그 위치 (p.1) 보여줘", "")])
        self.assertIn("NSX 로그 위치", str(out.get("headline")))
        # The other chip: this environment's lines, in one press.
        lab = self.lab()
        first = lab.ask("logs_query", "vpxa 로그 경로")
        n = len(lab.calls)
        out = lab.ask("logs_query", first["next"][-1])
        self.assertEqual([c[0] for c in lab.calls[n:]], ["logs_query"])
        self.assertIn("로그(Logs)", str(out.get("headline") or out.get("reply")))
        self.assertEqual(self.turn(lab).where_chips, ())
        # A Turn starts with none, and the ledger restores only the product that answered last (Turn.where_chips).
        self.assertEqual(handover.Turn().where_chips, ())
        self.assertFalse(hasattr(handover, "_PAGE_CHIP"))

    # Review R807-1: after a vCenter answer every logs_query sentence ending "(p.N) 보여줘" went to vCenter, which opened a
    # page by the number alone -- "esx08 로그 위치 (p.1) 보여줘" got an Arista manual's page where main gave esx08's lines.
    PAGE_SHAPED = ("esx08 로그 위치 (p.1) 보여줘", "지난 1시간 hostd 로그 (p.1) 보여줘", "ESXi 호스트 로그 위치 (p.99) 보여줘",
                   "다음 로그 (p.2)", "NSX 로그 위치 (p.3) 보여줘", "hostd 오류 로그 (p.1) 요약해줘", "ESXi 호스트 로그 위치 (p.1)",
                   "ESXi 호스트 로그 위치 (p.1) 보여줘요", "esx08 ESXi 호스트 로그 위치 (p.1) 보여줘")

    def test_a_sentence_that_only_looks_like_a_page_chip_is_mains(self):
        from brcm_mcp.handover import logs_document_chip, logs_document_shape
        # After a vCenter answer the user got from vcenter_query (the same on main, so the conversation is the same one):
        # the whole payload is main's, the exact chip of that answer included -- it was not this route that handed it out.
        for q in self.PAGE_SHAPED + ("ESXi 호스트 로그 위치 (p.1) 보여줘",):
            with self.subTest(after="vcenter_query", q=q):
                lab = self.lab()
                lab.ask("vcenter_query", "hostd 로그 위치")
                n = len(lab.calls)
                out = lab.ask("logs_query", q)
                self.assertEqual(self.asked(lab, n), ["logs_query"])
                # A how-to shape gets main's line and chip (and so none of the starting questions); a value question is
                # main's answer whole.
                chip = logs_document_chip(q) if logs_document_shape(q) else ""
                with mock_env(**self.main_env(starter=not chip)):
                    main_lab = self.lab()
                    main_lab.ask("vcenter_query", "hostd 로그 위치")
                    main = main_lab.ask("logs_query", q)
                self.is_mains(out, main, chip)
        # After the component answer of this route, whose chips are remembered: still only the chip itself moves.
        for q in self.PAGE_SHAPED:
            with self.subTest(after="logs_query", q=q):
                lab = self.lab()
                lab.ask("logs_query", "hostd 로그 위치")
                n = len(lab.calls)
                out = lab.ask("logs_query", q)
                self.assertEqual(self.asked(lab, n), ["logs_query"])
                self.assertNotEqual(out.get("source"), "kb")
        # One more answer of any kind, and the chips are no longer under the last answer: the chip is Logs' sentence again.
        for tool, between in (("vcenter_query", "VM 목록 보여줘"), ("ops_query", "진행 중 알림 보여줘"), ("logs_query", "esx08 오류 로그 보여줘"),
                              ("vcenter_query", "없는질문xyz")):
            with self.subTest(between=between):
                lab = self.lab()
                page = lab.ask("logs_query", "hostd 로그 위치")["next"][0]
                lab.ask(tool, between)
                self.assertEqual(self.turn(lab).where_chips, ())
                n = len(lab.calls)
                lab.ask("logs_query", page)
                self.assertEqual(self.asked(lab, n), ["logs_query"])

    def test_in_a_fleet_the_marked_call_is_the_default_vcenters_and_a_turn_only_when_it_answers(self):
        # The fleet router knows the mark: the default vCenter whatever the sentence's words are (a domain may be called
        # "hostd"). "Not a component" is no turn -- `last` and the pages as they were, so another domain's list is still
        # continued there. The rows are the default vCenter's answer to the user and are recorded as one, so the
        # "나머지" after them is the default vCenter's.
        from fastmcp import FastMCP
        from brcm_mcp import logsdocs
        from brcm_mcp.fleet import DEFAULT_PAGES, Account, Domain, Target, make_fleet_middleware, named_targets
        from brcm_mcp.handover import make_middleware
        mark = logsdocs.LOG_PLACE_MARK

        def build():
            seen = []

            def stub(label):
                m = FastMCP(label)
                pages = {"n": 0}

                @m.tool(name="vcenter_query")
                async def vcenter_query(request: str, name: str = "") -> dict:
                    seen.append((label, request))
                    if request.startswith(mark) and "vCenter" in request:
                        return {"ok": True, "status": 200, "data": [], "log_component": False}
                    if request.startswith(mark):
                        return {"ok": True, "status": 200, "data": [], "source": "kb", "log_component": True,
                                "headline": "'hostd' 로그 위치입니다.", "reply": f"{label} 의 운영 메모 행",
                                "next": ["ESXi 호스트 로그 위치 (p.1) 보여줘"]}
                    pages["n"] += 1
                    return {"status": "ok", "ok": True, "reply": f"{label} 답 {pages['n']}"}

                @m.tool(name="logs_query")
                async def logs_query(request: str, name: str = "") -> dict:
                    seen.append(("logs", request))
                    return {"status": "ok", "ok": True, "reply": "로그(Logs) 7줄"}
                return m
            targets = [Target(Domain("sddc-a.lab.test", "ks-m01", vcenter=Account("vc.lab.test", "u", "p")), primary=True)]
            for name in ("ks-wld01", "hostd"):
                targets.append(Target(Domain("sddc-a.lab.test", name, vcenter=Account(f"{name}-vc.lab.test", "u", "p")),
                                      servers={"vcenter": stub(name)}))
            parent = FastMCP("brcm")
            parent.mount(stub("primary"))
            parent.add_middleware(make_middleware({"vcenter_query", "logs_query"}))
            router = make_fleet_middleware(targets)
            parent.add_middleware(router)
            return parent, router, targets, seen
        parent, router, targets, seen = build()
        self.assertTrue(named_targets(targets[2:], logsdocs.where_request("hostd 로그 위치")))    # the words do name a domain
        # "Not a component".
        self.assertIn("ks-wld01 답 1", call_tool(parent, "vcenter_query", {"request": "ks-wld01의 VM 목록"}))
        held = (router.last.get("vcenter"), dict(router.pages))
        self.assertIs(held[0], targets[1])
        self.assertIn("로그(Logs) 7줄", call_tool(parent, "logs_query", {"request": "vCenter 로그 위치"}))
        self.assertEqual(seen[1:], [("primary", logsdocs.where_request("vCenter 로그 위치")), ("logs", "vCenter 로그 위치")])
        self.assertEqual((router.last.get("vcenter"), dict(router.pages)), held)
        # The rows: from the default vCenter, though the words name the domain "hostd" -- and a turn of it.
        parent, router, targets, seen = build()
        call_tool(parent, "vcenter_query", {"request": "ks-wld01의 VM 목록"})
        text = call_tool(parent, "logs_query", {"request": "hostd 로그 위치"})
        self.assertIn("primary 의 운영 메모 행", text)
        self.assertNotIn("log_component", text)
        self.assertEqual(seen[1:], [("primary", logsdocs.where_request("hostd 로그 위치"))])
        self.assertIsNone(router.last.get("vcenter"))
        self.assertIsNone(router.latest)
        self.assertEqual(router.pages[DEFAULT_PAGES + "vcenter"]["rests"], 0)
        # "나머지" after the rows goes to the default vCenter, not back to ks-wld01's list.
        self.assertIn("primary 답 1", call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"}))
        self.assertEqual(seen[-1], ("primary", "나머지 보여줘"))

    # ---------------------------------------------------------------- what the user gets
    def test_a_value_question_is_mains_answer_byte_for_byte(self):
        # The structure: nothing here touches a sentence the shape returns None for -- same calls, same payload.
        from brcm_mcp import logsdocs
        for q in self.VALUE[:24] + ("로그 어디가 문제야", "syslog 수집 어떻게 되고 있어", "esx08 PSOD 로그 보여줘"):
            with self.subTest(q=q):
                lab = self.lab()
                out = lab.ask("logs_query", q)
                self.assertTrue(self.same(out, self.main_answer(q)), str(out)[:300])
                self.assertNotIn(logsdocs.TO_DOCS, json.dumps(out, ensure_ascii=False))

    def test_an_unclear_how_to_keeps_logs_answer_with_a_line_and_the_documents_chip(self):
        from brcm_mcp import logsdocs
        for q, chip in (("로그인 실패 어떻게 확인해?", "로그인 실패 어떻게 확인해 문서에서 찾아줘"),
                        ("esx08 로그 확인 방법", "로그 확인 방법 문서에서 찾아줘"),       # the name off: the documents do not know esx08
                        ("hostd 로그 KB 있어?", "hostd 로그 관련 문서에서 찾아줘"),       # the document word once (R782r3-6)
                        ("로그 수집 상태 확인 방법", "로그 수집 상태 확인 방법 문서에서 찾아줘")):
            with self.subTest(q=q):
                lab = self.lab()
                out = lab.ask("logs_query", q)
                main = self.main_answer(q, starter=False)
                self.assertEqual([c[0] for c in lab.calls], ["logs_query"])
                # Logs' answer as it was, the line after it in `reply` (159's plain layer sends `reply` and the chips only).
                self.assertTrue(self.same(out["reply"], main["reply"].rstrip() + "\n\n" + logsdocs.LINE), out["reply"][-200:])
                self.assertEqual(out.get("next"), (main.get("next") or []) + [chip])
                self.assertTrue(self.same({k: v for k, v in out.items() if k not in ("reply", "next")},
                                          {k: v for k, v in main.items() if k not in ("reply", "next")}))

    def test_the_documents_chip_goes_to_the_documents_from_either_tool(self):
        from brcm_mcp import logsdocs
        from brcm_mcp.handover import LOGS_DOCS_CHIP
        chip = "로그 확인 방법 문서에서 찾아줘"
        self.assertEqual(self.shape(chip), logsdocs.CHIP)
        self.assertEqual(self.routes(chip, last="logs"), [("vcenter_query", LOGS_DOCS_CHIP)])
        self.assertEqual(self.routes(chip, tool="vcenter_query", last="logs"), [("vcenter_query", LOGS_DOCS_CHIP)])
        for tool in ("logs_query", "vcenter_query"):
            with self.subTest(tool=tool):
                lab = self.lab()
                lab.ask("logs_query", "esx08 로그 확인 방법")
                n = len(lab.calls)
                out = lab.ask(tool, chip, name="esx08")
                # Asked by its core, without the name: vCenter read the chip's words as a bare follow-up ("어떤 문제의 해결
                # 방법인지") and redirected "… 로그 어떻게 봐" to Logs.
                self.assertEqual(lab.calls[n:], [("vcenter_query", "로그 확인 방법", "")])
                self.assertEqual(out.get("source"), "kb", str(out)[:300])
        # NSX's subject with nsx_query not mounted: the documents that are, not Logs' summary again.
        self.assertEqual(self.routes("DFW 로그 보는 방법 문서에서 찾아줘", mounted=self.MOUNTED - {"nsx_query"}),
                         [("vcenter_query", LOGS_DOCS_CHIP)])
        self.assertEqual(self.routes("DFW 로그 보는 방법 문서에서 찾아줘"), [("nsx_query", LOGS_DOCS_CHIP)])
        # Its own rung, before _kb_howto: that rung reads "how to find …" as a how-to and passed vCenter's not_available_yet.
        self.assertEqual(self.routes("how to find failed logins 문서에서 찾아줘", last="logs"), [("vcenter_query", LOGS_DOCS_CHIP)])
        # Not a chip: a pointer, or what is asked about is no how-to.
        self.assertIsNone(self.shape("그 오류 문서에서 찾아줘"))
        self.assertIsNone(self.shape("vSAN 정책 문서에서 찾아줘"))
        # Not a chip either: its core asks for lines -- a period, a pointer, a searched phrase (mutation M11 of R782r3-5).
        for q in ("어제 로그 확인 방법 문서에서 찾아줘", "방금 본 로그 확인 방법 문서에서 찾아줘", "새벽 3시 로그 수집 방법 문서에서 찾아줘",
                  "로그에서 오류 찾는 방법 문서에서 찾아줘"):
            with self.subTest(q=q):
                self.assertIsNone(self.shape(q))
                self.assertEqual(self.routes(q, last="logs"), [])

    def test_a_chip_says_the_document_word_once(self):
        # R782r3-6: "로그 수집 문서 문서에서 찾아줘", "syslog 설정 KB 문서에서 찾아줘" were the chips.
        from brcm_mcp import logsdocs
        from brcm_mcp.handover import LOGS_DOCS_CHIP, logs_chip_core, logs_document_chip
        for q, chip, asked in (("로그 수집 문서", "로그 수집 관련 문서에서 찾아줘", "로그 수집 관련 문서"),
                               ("로그 수집 관련 문서", "로그 수집 관련 문서에서 찾아줘", "로그 수집 관련 문서"),
                               ("syslog 설정 KB 있어?", "syslog 설정 관련 문서에서 찾아줘", "syslog 설정 관련 문서"),
                               ("esx08 로그 KB", "로그 관련 문서에서 찾아줘", "로그 관련 문서"),
                               ("PSOD 분석 가이드", "PSOD 분석 가이드 문서에서 찾아줘", "PSOD 분석 가이드")):
            with self.subTest(q=q):
                self.assertEqual(self.shape(q), logsdocs.AMBIGUOUS)
                self.assertEqual(logs_document_chip(q), chip)
                self.assertEqual(self.shape(chip), logsdocs.CHIP)
                self.assertEqual(logs_chip_core(chip), asked)
                self.assertEqual(self.routes(chip, last="logs"), [("vcenter_query", LOGS_DOCS_CHIP)])
        for q in self.UNCLEAR + self.BUNDLE_SEEN:
            with self.subTest(offered=q):
                self.assertNotRegex(logs_document_chip(q), r"(?i)(?:문서|kb)\s*문서에서")
        lab = self.lab()
        lab.ask("logs_query", "로그 수집 문서")
        n = len(lab.calls)
        lab.ask("logs_query", "로그 수집 관련 문서에서 찾아줘")
        self.assertEqual(lab.calls[n:], [("vcenter_query", "로그 수집 관련 문서", "")])

    def test_the_documents_chip_pressed_says_a_miss_as_a_miss(self):
        # The documents' own miss passes as it is; a refusal or a question back is said as not found -- never Logs' summary.
        lab = self.lab()
        out = lab.ask("logs_query", "에러 가이드 문서에서 찾아줘")
        self.assertEqual([c[0] for c in lab.calls], ["vcenter_query"])
        self.assertIn("찾지 못했습니다", str(out.get("headline")))
        # The documents' tool did not search (vCenter's not_available_yet for a log word): said as that, with the reason --
        # "찾지 못했습니다" claimed a search nobody made (R782r3-3; the same KB has a page for "hostd 로그 위치").
        for q in ("장애 났는데 로그 어떻게 봐", "hostd 로그 수집 방법", "hostd 로그 어떻게 확인해"):
            with self.subTest(q=q):
                lab = self.lab()
                out = lab.ask("logs_query", f"{q} 문서에서 찾아줘")
                self.assertEqual([c[0] for c in lab.calls], ["vcenter_query"])
                self.assertEqual(out["used"]["source"], "gateway-logs-docs")
                self.assertEqual((out["used"]["returned"], out["used"]["searched"]), ("not_available_yet", False))
                self.assertTrue(out["reply"].startswith(f'문서 검색이 이 문장을 받지 않았습니다 — "{q}": '), out["reply"])
                self.assertIn("거절했습니다: not_available_yet", out["reply"])
                self.assertIn("문서가 없다는 뜻은 아닙니다", out["reply"])
                self.assertNotIn("찾지 못했습니다", json.dumps(out, ensure_ascii=False))
                self.assertEqual(out["next"], [f"{q} 로그에서 찾아줘"])
                self.assertIn(f'"{q} 로그에서 찾아줘"', out["reply"])
                # That chip, from the documents' tool too: Logs, in one call -- vCenter was asked first and refused (R782r3-3).
                n = len(lab.calls)
                lab.ask("vcenter_query", out["next"][0])
                self.assertEqual([c[0] for c in lab.calls[n:]], ["logs_query"])
        # ... or answered with a value of the environment, which is no search of the documents either.
        lab = self.lab()
        out = lab.ask("logs_query", "로그인 실패 KB 문서에서 찾아줘")
        self.assertEqual([c[0] for c in lab.calls], ["vcenter_query"])
        self.assertEqual((out["used"]["returned"], out["used"]["searched"]), ("a value answer", False))
        self.assertIn("이 환경의 값으로 답했습니다", out["reply"])
        self.assertNotIn("찾지 못했습니다", json.dumps(out, ensure_ascii=False))
        self.assertNotIn("next", out)             # no log word in it: no chip the documents' tool would answer itself
        import test_incident as TI
        lab = TI.Lab(vc="down")
        out = lab.ask("logs_query", "로그 확인 방법 문서에서 찾아줘")
        self.assertEqual(out.get("error"), "query_failed")
        self.assertEqual([c[0] for c in lab.calls], ["vcenter_query"])

    def test_a_document_answer_gets_the_chip_back_to_the_lines(self):
        from brcm_mcp.handover import LOGS_LINES_CHIP
        lab = self.lab()
        out = lab.ask("logs_query", "syslog 포워딩은 어떻게 설정해요?", name="esx08")
        self.assertEqual(out.get("source"), "kb", str(out)[:300])
        self.assertIn("p.4989", str(out.get("headline")))        # Setup Syslog Configuration
        # The documents are searched by the sentence; a `name` the model lifted does not travel.
        self.assertEqual(lab.calls, [("vcenter_query", "syslog 포워딩은 어떻게 설정해요?", "")])
        chip = "syslog 포워딩은 어떻게 설정해요 로그에서 찾아줘"       # the question's own words kept, the request off (R782r3-6)
        self.assertEqual(out["next"][-1], chip)
        main = self.main_answer("syslog 포워딩은 어떻게 설정해요?", tool="vcenter_query")
        self.assertEqual(out["next"][:-1], main.get("next") or [])
        # Pressed: Logs' answer, from either tool.
        self.assertIsNone(self.shape(chip))
        self.assertEqual(self.routes(chip, last="vcenter"), [])
        self.assertEqual(self.routes(chip, tool="vcenter_query", last="vcenter"), [("logs_query", LOGS_LINES_CHIP)])
        for tool in ("logs_query", "vcenter_query"):
            with self.subTest(tool=tool):
                n = len(lab.calls)
                back = lab.ask(tool, chip)
                self.assertEqual([c[0] for c in lab.calls[n:]], ["logs_query"])
                self.assertTrue(str(back.get("reply") or "").startswith("로그(Logs)"), str(back)[:300])
        # From NSX's tool too: NSX answered its own page again (R782r3-4).
        self.assertEqual(self.routes("NSX 로그 번들 수집 방법 로그에서 찾아줘", tool="nsx_query", last="nsx"),
                         [("logs_query", LOGS_LINES_CHIP)])
        # Only a how-to about logs: a procedure with no log in it is the documents' as on main (R782r3-6), and no such chip
        # is offered -- one that goes elsewhere by the tool it is pressed with.
        from brcm_mcp.handover import logs_lines_chip
        for q in ("VM 생성 방법", "스냅샷 생성 방법", "DRS 설정 방법"):
            with self.subTest(q=q):
                for tool in ("vcenter_query", "nsx_query"):
                    self.assertNotIn(LOGS_LINES_CHIP, [w for _, w in self.routes(f"{q} 로그에서 찾아줘", tool=tool, last="vcenter")])
                self.assertEqual(logs_lines_chip(q), "")
        lab = self.lab()
        out = lab.ask("vcenter_query", "VM 생성 방법 로그에서 찾아줘")
        self.assertNotIn("logs_query", [c[0] for c in lab.calls])
        self.assertTrue(self.same(out, self.main_answer("VM 생성 방법 로그에서 찾아줘", tool="vcenter_query")), str(out)[:300])

    def test_a_chip_of_the_document_answer_asked_of_logs_query_goes_to_its_product(self):
        # R782r3-4: with this route a vCenter or NSX page is the answer of a logs_query call, and its chips pressed with
        # the same tool got Logs' 24-hour summary.
        from brcm_mcp.handover import LOGS_DOC_REF
        for q in ("VCF 9.1 문서 p.5682 요약해줘", "Use Log Assist to Accelerate Your Support Cases (p.5346) 보여줘",
                  "KB 312194 Issue/Introduction 보여줘", "KB 326327 요약해줘", "summarize KB 326327", "KB 312194 · Cause",
                  "관련 문서"):
            with self.subTest(q=q):
                self.assertEqual(self.routes(q, last="vcenter"), [("vcenter_query", LOGS_DOC_REF)])
                self.assertEqual(self.routes(q, last="nsx"), [("nsx_query", LOGS_DOC_REF)])
                # Only after a document product's answer, only from logs_query, and not with the switch off.
                for last in ("logs", "ops", None):
                    self.assertNotIn(LOGS_DOC_REF, [w for _, w in self.routes(q, last=last)])
                self.assertNotIn(LOGS_DOC_REF, [w for _, w in self.routes(q, tool="ops_query", last="vcenter")])
                self.assertNotIn(LOGS_DOC_REF, [w for _, w in self.routes(q, last="nsx", mounted=self.MOUNTED - {"nsx_query"})])
        # "관련 문서 보여줘" was the product's already (main's follow-up rung, above this one).
        self.assertEqual(self.routes("관련 문서 보여줘", last="vcenter"), [("vcenter_query", "follow-up")])
        # This environment's lines said with it stay Logs'.
        for q in ("esx08 로그에 나온 KB 318050 보여줘", "로그에서 KB 318050 찾아줘", "esx08 KB 318050 요약해줘", "관련 문서 말고 로그 보여줘",
                  # A page-shaped sentence with 로그 in it stays Logs' in general (review R807-1): only the exact chip the
                  # component answer handed out moves, and that is the middleware's memory, not a shape (Turn.where_chips).
                  "KB 318050 관련 로그 보여줘", "NSX 로그 위치 (p.3) 보여줘", "ESXi 호스트 로그 위치 (p.1) 보여줘",
                  "esx08 로그 위치 (p.1) 보여줘", "p.3 에 나온 NSX 로그 보여줘",
                  "hostd 오류 로그 보여줘", "8.50 KB"):
            with self.subTest(stays=q):
                self.assertNotIn(LOGS_DOC_REF, [w for _, w in self.routes(q, last="vcenter")])
        from unittest import mock
        with mock.patch.dict(os.environ, {"BRCM_LOGS_DOCS": "off"}):
            self.assertNotIn(LOGS_DOC_REF, [w for _, w in self.routes("KB 326327 요약해줘", last="vcenter")])
        lab = self.lab()
        first = lab.ask("logs_query", "로그 번들 수집 방법 알려줘")
        self.assertEqual(first.get("source"), "kb", str(first)[:300])
        chips = [c for c in first["next"] if re.search(r"p\.\d+|KB \d+", c)]
        self.assertTrue(chips, first["next"])
        for chip in chips[:2] + ["관련 문서"]:
            with self.subTest(pressed=chip):
                n = len(lab.calls)
                out = lab.ask("logs_query", chip)
                self.assertEqual([c[0] for c in lab.calls[n:]][:1], ["vcenter_query"])
                self.assertFalse(str(out.get("reply") or "").startswith("로그(Logs)"), str(out)[:300])
        # The product declines: Logs answers as on main (FALL_BACK_ON_REFUSAL), not the refusal.
        with mock.patch.object(lab.vc_svc, "query", mock.AsyncMock(return_value={"error": "no_match", "suggested_reply": "x"})):
            n = len(lab.calls)
            out = lab.ask("logs_query", "KB 312194 요약해줘")
        self.assertEqual([c[0] for c in lab.calls[n:]], ["vcenter_query", "logs_query"])
        self.assertTrue(str(out.get("reply") or "").startswith("로그(Logs)"), str(out)[:300])

    def test_a_refusal_leaves_the_sentence_to_logs_as_on_main(self):
        # vCenter's roadmap refusal (not_available_yet) and its follow-up question are no document: Logs answers as on main --
        # with no line or chip: the documents were asked and had nothing.
        lab = self.lab()
        out = lab.ask("logs_query", "auth 로그 수집 방법")
        self.assertEqual([c[0] for c in lab.calls], ["vcenter_query", "logs_query"])
        self.assertTrue(self.same(out, self.main_answer("auth 로그 수집 방법")), str(out)[:300])
        # The vCenter answer was asked and dropped: the turn is put back and booked as Logs', so the bare "나머지" is Logs'
        # (M6 of R782-6). No record of the dropped answer is kept for it since W-779 step 5 -- what vCenter would continue
        # it reads from the ledger's follow, where an answer the user did not get is not written (test_cover_dropped_paths).
        turns = [t for m in lab.parent.middleware for t in getattr(m, "_turns", {}).values()]
        self.assertEqual([t.dropped for t in turns], [None])
        self.assertEqual([t.last_product for t in turns], ["logs"])
        import test_incident as TI
        lab = TI.Lab(vc="down")
        out = lab.ask("logs_query", "로그 번들 수집 방법 알려줘")
        self.assertEqual([c[0] for c in lab.calls], ["vcenter_query", "logs_query"])
        self.assertTrue(str(out.get("reply") or "").startswith("로그(Logs)"), str(out)[:300])
        self.assertNotIn("문서에서 찾아줘", json.dumps(out, ensure_ascii=False))

    def test_a_sentence_sent_to_the_documents_is_not_one_that_gets_the_chip(self):
        # QA of #1052, P3-2. When the documents had nothing and Logs answers (the refusal test above), no chip is added.
        # Two things say so: the route's own flag (handover's fell_back) and the shape -- only a clear procedure is sent to
        # the documents (LOGS_DOCS), only an unclear how-to or a component's place gets the chip (_logs_document_chip).
        # The shape alone decides today, which is why switching the flag off changes no answer and no assertion on an
        # answer can tell. If a shape ever comes to be both, this fails and the flag needs a test of its own.
        from brcm_mcp import handover as H, logsdocs
        said = sorted({q for v in vars(type(self)).values() if isinstance(v, tuple) and v and all(isinstance(q, str) for q in v)
                       for q in v})
        mounted = {"vcenter_query", "nsx_query", "ops_query", "logs_query"}
        sent = [q for q in said if H.LOGS_DOCS in [why for _tool, why in H.pre_route("logs_query", q, {"request": q}, None, mounted, None)]]
        chipped = [q for q in said if H.logs_document_shape(q) in (logsdocs.AMBIGUOUS, logsdocs.COMPONENT)]
        self.assertGreater(len(sent), 10)
        self.assertGreater(len(chipped), 30)
        self.assertEqual(sorted(set(sent) & set(chipped)), [])

    def test_switched_off_is_main(self):
        from unittest import mock
        from brcm_mcp.handover import LOGS_DOCS
        with mock.patch.dict(os.environ, {"BRCM_LOGS_DOCS": "off"}):
            for q in self.CLEAR[:3] + self.UNCLEAR[:3] + ("로그 확인 방법 문서에서 찾아줘",):
                with self.subTest(q=q):
                    self.assertIsNone(self.shape(q))
                    self.assertNotIn(LOGS_DOCS, [w for _, w in self.routes(q)])
            lab = self.lab()
            out = lab.ask("logs_query", "로그인 실패 어떻게 확인해?")
        self.assertNotIn("문서에서 찾아줘", json.dumps(out, ensure_ascii=False))

    def test_over_the_cap_the_chip_goes_first_then_the_line(self):
        from brcm_mcp import logsdocs
        from brcm_mcp.vmtopo import wire_len
        base = {"status": "ok", "reply": "로그(Logs) " + "가" * 400, "next": ["esx08 로그 보여줘"]}
        full = logsdocs.with_document_chip(base, "로그 확인 방법 문서에서 찾아줘", 10_000)
        self.assertTrue(full["reply"].endswith(logsdocs.LINE))
        self.assertEqual(full["next"], ["esx08 로그 보여줘", "로그 확인 방법 문서에서 찾아줘"])
        alone = logsdocs.with_document_chip(base, "로그 확인 방법 문서에서 찾아줘", wire_len(full) - 1)
        self.assertTrue(alone["reply"].endswith(logsdocs.LINE_ALONE))
        self.assertEqual(alone["next"], base["next"])
        self.assertIsNone(logsdocs.with_document_chip(base, "로그 확인 방법 문서에서 찾아줘", wire_len(base) + 5))
        # The product's own chips are never pushed out: at MAX_CHIPS only the line, which names the chip's ending.
        many = dict(base, next=[f"칩 {i}" for i in range(logsdocs.MAX_CHIPS)])
        self.assertEqual(logsdocs.with_document_chip(many, "로그 확인 방법 문서에서 찾아줘", 10_000)["next"], many["next"])
        # vCenter lean's finished chip block: the chip goes in its lines, as infraline does.
        from brcm_mcp.plain import NEXT_TITLE
        lean = {"status": "ok", "source": "kb", "next": ["a"],
                "note": "Write these lines exactly as written:\n" + NEXT_TITLE + "\n- a"}
        out = logsdocs.with_logs_chip(lean, "로그 번들 수집 방법 로그에서 찾아줘", 10_000)
        self.assertTrue(out["note"].endswith("- a\n- 로그 번들 수집 방법 로그에서 찾아줘"), out["note"])

    def test_every_chip_offered_is_read_as_that_chip(self):
        # A chip that, pressed, does not reach where it says is a promise the gateway does not keep.
        from brcm_mcp import logsdocs
        from brcm_mcp.handover import logs_document_chip, logs_lines_chip
        for q in self.UNCLEAR + self.BUNDLE_SEEN:
            with self.subTest(q=q):
                self.assertEqual(self.shape(logs_document_chip(q)), logsdocs.CHIP)
        from brcm_mcp.handover import LOGS_DOCS, LOGS_LINES_CHIP
        for q in self.CLEAR:
            if self.routes(q) != [("vcenter_query", LOGS_DOCS)]:
                continue                    # main's own route: no chip is added there
            with self.subTest(q=q):
                chip = logs_lines_chip(q)
                self.assertTrue(chip.endswith(logsdocs.TO_LOGS), q)
                self.assertIsNone(self.shape(chip))
                self.assertEqual(self.routes(chip, last="vcenter"), [])
                # ... and from the documents' tool it is Logs' in one call.
                self.assertEqual(self.routes(chip, tool="vcenter_query", last="vcenter"), [("logs_query", LOGS_LINES_CHIP)])


class TestTheRungsOfPreRoute(unittest.TestCase):
    """The shape every rung of handover._RUNGS keeps (BACKLOG #67): pre_route asks them in a loop and two rungs ask
    the ones after themselves, so one rung of another shape breaks only on the sentence that reaches it."""

    def test_each_rung_is_listed_once_and_says_why_it_exists(self):
        from brcm_mcp import handover
        names = [rung.__name__ for rung in handover._RUNGS]
        # Listed twice, a rung answers at its first place and _rungs_after(rung) starts there too.
        self.assertEqual(len(names), len(set(names)))
        for rung in handover._RUNGS:
            with self.subTest(rung=rung.__name__):
                self.assertIs(getattr(handover, rung.__name__), rung)
                # The docstring is the comment the inline code carried, with its QA date: the reason the rung is there.
                self.assertTrue((rung.__doc__ or "").strip())

    def test_the_host_list_is_the_whole_sentence(self):
        # #953 C-06: an allow-list. What NSX answers by itself, a name, a cause, a how-to and a thing to do stay.
        from brcm_mcp import handover
        from nsx_mcp.routes import match_route
        for q in ("ESXi 호스트 목록이랑 연결 상태 보여줘", "호스트 목록 보여줘", "호스트 리스트", "호스트 몇 대야?", "호스트 상태 알려줘",
                  "연결 끊긴 호스트 보여줘", "호스트 연결이 끊긴 게 있어?", "호스트 전원 상태 확인해줘", "유지보수 모드인 호스트 있어?",
                  "vCenter 호스트 목록 조회해줘", "모든 호스트들의 연결 상태를 보여주세요", "Show me the ESXi hosts",
                  "list hosts and connection state", "how many hosts are there?",
                  # QA of #1158: the condition vCenter picks its hosts by, and a state left out.
                  "연결 안 된 호스트 있어?", "응답 없는 호스트 있어?", "연결되지 않은 호스트 목록", "연결되어 있지 않은 호스트", "hosts not connected", "연결 끊긴 호스트 빼고 보여줘", "접속 안 되는 호스트 알려줘",
                  "not responding hosts", "which hosts are disconnected?", "유지보수 모드 아닌 호스트 보여줘", "유지보수 모드인 호스트 제외하고 목록",
                  "유지보수 모드 호스트 빼고 보여줘"):
            with self.subTest(q):
                self.assertTrue(handover.asks_host_list(q))
                self.assertIsNone(match_route(q))              # nothing NSX would have answered
        for q in ("NSX 호스트 목록 보여줘", "호스트 트랜스포트 노드 상태 보여줘", "호스트 스위치 모드 보여줘", "TEP 있는 호스트 목록",
                  "esx08 호스트 상태 보여줘", "ks-mgmt-cl01 호스트 목록 보여줘", "호스트 연결 끊김 원인 알려줘", "호스트 목록 확인 방법",
                  "호스트 연결해줘", "호스트 전원 꺼줘", "호스트 유지보수 모드 해제해줘", "호스트 인증서 상태 보여줘", "호스트별 VM 목록 보여줘",
                  "세그먼트에 연결 안 된 호스트", "NSX 에 연결 안 된 호스트 있어?", "TEP 응답 없는 호스트", "TZ 에 연결되지 않은 호스트 목록", "연결된 호스트 보여줘", "연결된 호스트 말고 보여줘",
                  "컨트롤러 연결 안 된 호스트 있어?", "연결 안 된 트랜스포트 노드 있어?", "연결 안 된 호스트 조치 방법", "응답 없는 호스트 원인",
                  "어제 연결 끊긴 호스트 있어?", "호스트 말고 목록 보여줘", "유지보수 모드 호스트 말고도 있어?", "이 호스트 연결 안 된 거야?",
                  "이 호스트들 목록", "지원 종료된 ESXi 호스트 있어?", "호스트", "목록 보여줘", ""):
            with self.subTest(q):
                self.assertFalse(handover.asks_host_list(q))

    def test_the_host_list_moves_from_nsx_query_alone(self):
        from brcm_mcp import handover
        everything = {"vcenter_query", "nsx_query", "ops_query", "logs_query"}

        def route(source="nsx_query", mounted=everything, named=False):
            return handover._host_list(handover._Call(source, "호스트 목록 보여줘", {}, None, mounted, None, "", named))
        self.assertEqual(route(), [("vcenter_query", "host list")])
        self.assertIsNone(route(source="ops_query"))
        self.assertIsNone(route(mounted=everything - {"vcenter_query"}))
        self.assertIsNone(route(named=True))

    # What an Operations tool hands to vCenter since 158 of 12-28, and the neighbours it keeps. (request, name)
    def _from_ops(self, why, moved, kept):
        from brcm_mcp.handover import pre_route
        everything = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"}
        for tool in ("ops_query", "ops_top_n"):
            for q, name in moved:
                with self.subTest(tool=tool, q=q, name=name):
                    self.assertEqual(pre_route(tool, q, {"name": name}, None, everything), [("vcenter_query", why)])
                    self.assertEqual(pre_route(tool, q, {"name": name}, None, everything - {"vcenter_query"}), [])
            for q, name in kept:
                with self.subTest(tool=tool, kept=q, name=name):
                    self.assertNotIn(("vcenter_query", why), pre_route(tool, q, {"name": name}, None, everything))

    def test_a_hosts_state_asked_of_operations_is_vcenters(self):
        self._from_ops("host list", [(q, "") for q in (
            "유지보수 모드인 호스트 있어?", "연결 끊긴 호스트 있어?", "응답 없는 호스트 있어?", "꺼진 호스트 있어?", "호스트 연결 상태 보여줘",
            "which hosts are disconnected?", "hosts in maintenance mode")]
            + [("연결 끊긴 호스트 있어?", "호스트"), ("유지보수 모드인 호스트 있어?", "HostSystem")], [(q, "") for q in (
                # A period, a history, a cause: Operations' (#1164). Its own list, and what it measures.
                "지난주 끊긴 호스트 있어?", "연결 끊긴 원인", "호스트 연결 끊긴 원인", "호스트 언제 끊겼어?", "연결이 끊겼던 호스트", "연결 끊긴 적 있는 호스트",
                "호스트 연결 끊김 이력", "호스트 연결 끊김 목록", "최근 30일 연결 끊긴 호스트", "어제 유지보수 모드였던 호스트 있어?", "호스트 유지보수 모드 알림",
                "호스트 목록 보여줘", "호스트 상태 보여줘", "호스트 현황", "호스트 전원", "호스트 전원 사용량", "유지보수 모드 호스트 CPU 사용률", "이 호스트 연결 상태")]
            + [("연결 끊긴 호스트 있어?", "esx08.rainbow.lab")])

    def test_a_free_percent_of_the_datastores_is_vcenters(self):
        self._from_ops("datastore usage now", [(q, "") for q in (
            "여유 공간이 20% 미만인 데이터스토어 있어?", "남은 공간이 10% 미만인 데이터스토어", "여유 공간 20퍼센트 이하 데이터스토어 목록", "데이터스토어 여유율 20% 미만",
            "데이터스토어 중 여유 공간이 20% 미만인 것", "여유가 15% 미만인 데이터스토어 몇 개야?")]
            + [("여유 공간이 20% 미만인 데이터스토어 있어?", "데이터스토어")], [(q, "") for q in (
                "여유 공간이 20GB 미만인 데이터스토어 있어?", "지난주 여유 공간이 20% 미만인 데이터스토어", "여유 공간이 20% 미만이 아닌 데이터스토어",
                "여유 공간이 20% 미만인 데이터스토어 말고", "여유 공간이 20% 미만인 데이터스토어에 할당된 VM 목록", "여유 공간이 20% 미만인 데이터스토어 알림",
                "여유 용량이 20% 미만인 클러스터", "이 데이터스토어 여유 공간 20% 미만이야?", "sc-nfs01-ds 데이터스토어 여유 공간 20% 미만이야?",
                "여유 공간이 20% 미만인 것 있어?", "여유 공간 20% 미만", "데이터스토어 여유 공간이 20% 미만인 데이터스토어",
                "여유 공간이 20% 미만이었던 데이터스토어 있었어?", "데이터스토어 여유 공간 추이")])

    def test_the_vms_by_what_they_were_given_are_vcenters(self):
        from brcm_mcp.handover import vm_allocation_question
        self._from_ops("vm allocation ranking", [(q, "") for q in (
            "메모리를 가장 많이 할당받은 VM 5개는?", "CPU를 가장 많이 할당받은 VM 5개 보여줘", "vCPU 가장 많이 할당된 VM 5개", "메모리 할당량이 가장 큰 VM 3개",
            "메모리 할당량 상위 5개 VM", "가장 많은 메모리를 할당받은 VM 5개", "디스크를 가장 많이 할당받은 VM 5개", "디스크를 가장 많이 할당받은 VM 5개와 그 VM들이 쓰는 데이터스토어")]
            + [("메모리를 가장 많이 할당받은 VM 5개는?", "VM")], [(q, "") for q in (
                "메모리 많이 쓰는 VM", "메모리를 가장 많이 쓰는 VM 5개 보여줘", "메모리 사용률 높은 VM 5개", "할당량 대비 메모리 사용률 높은 VM", "메모리를 과하게 할당받은 VM",
                "메모리를 가장 많이 할당받은 호스트", "ks-mgmt-cl01 에서 메모리를 가장 많이 할당받은 VM 5개", "메모리를 가장 많이 할당받은 VM 5개의 사용률",
                "메모리를 가장 많이 할당받은 VM 5개 추이", "메모리를 가장 많이 할당받은 VM 5개와 그 VM들이 쓰는 데이터스토어", "CPU를 가장 많이 할당받은 VM 3개의 데이터스토어", "CPU 를 가장 많이 할당받은 VM 말고", "vGPU를 가장 많이 할당받은 VM")])
        # 159, 12-29: these were rankings by CPU usage.
        self._from_ops("vm allocation ranking", [(q, "") for q in (
            "VM 디스크 할당 용량 상위 5개", "디스크 큰 VM 5개", "디스크 할당 용량 큰 VM 상위 5개", "프로비저닝 용량 큰 VM 5개")], [(q, "") for q in (
                "VM 디스크 사용량 상위 5개", "디스크 사용량 큰 VM 5개", "디스크 큰 데이터스토어 5개", "디스크 높은 VM", "VM 디스크 상위 5개", "디스크 상위 5개 VM", "디스크 큰 VM 5개 추이", "디스크 큰 VM 5개 이상", "디스크 여유 큰 VM 5개", "디스크 용량 상위 5개")])
        self.assertEqual(vm_allocation_question("VM 디스크 할당 용량 상위 3개"), "디스크를 가장 많이 할당받은 VM 3개와 그 VM들이 쓰는 데이터스토어")
        # vCenter sorts by the given disk only in the table with the datastores: a disk ranking asks for that one.
        asked = "디스크를 가장 많이 할당받은 VM {}개와 그 VM들이 쓰는 데이터스토어"
        self.assertEqual(vm_allocation_question("디스크를 가장 많이 할당받은 VM 7개는?"), asked.format(7))
        self.assertEqual(vm_allocation_question("디스크 할당량이 가장 큰 VM"), asked.format(5))
        for q in (asked.format(5) + " 보여줘", "메모리를 가장 많이 할당받은 VM 5개는?"):
            self.assertEqual(vm_allocation_question(q), q)

    def test_sts_failed_vmotion_and_evaluation_are_vcenters(self):
        self._from_ops("sts certificate", [("STS 인증서 만료일", ""), ("STS 서명 인증서 상태", ""), ("STS 인증서 만료일", "STS")], [(q, "") for q in (
            "30일 안에 만료되는 인증서", "인증서 만료일", "VCF 인증서 만료일", "SDDC Manager STS 인증서 만료일", "VCF STS 인증서 만료일", "NSX STS 인증서 만료일", "플릿 STS 인증서 만료일", "STS 인증서 교체 방법", "STS 인증서 알림", "vCenter 인증서 만료일")])
        self._from_ops("failed vmotion", [("실패한 vMotion 있어?", ""), ("최근 vMotion 실패 이력 보여줘", ""), ("실패한 vMotion 있어?", "vMotion"),
                                          ("bvx-dev vMotion 실패 이력", "bvx-dev")], [(q, "") for q in (
            "vMotion 횟수", "지난 24시간 DRS vMotion 횟수", "vMotion 실패 알림", "vMotion 실패 원인", "vMotion 현황", "vMotion 문제 있어?", "vMotion 실패 해결 방법")]
            + [("실패한 vMotion 있어?", "esx08")])
        self._from_ops("evaluation licence", [("평가판으로 도는 호스트 있어?", ""), ("esx08 평가판이야?", ""), ("평가판으로 도는 호스트 있어?", "호스트")]
            + [(q, "") for q in ("평가판 라이선스 쓰는 호스트", "어떤 호스트가 평가판이야?", "평가판 호스트 몇 대야?", "평가판으로 돌고 있는 호스트 알려줘", "평가판 vCenter 있어?",
                                 "vSphere 평가판 남은 기간", "esx08.rainbow.lab 평가 모드야?", "hosts running on evaluation license", "is any host on evaluation mode?")], [(q, "") for q in (
            # Anything else asked of those hosts (QA, 12-28): a metric, a period, an outcome, another product's licence.
            "평가판 호스트 CPU 사용률", "평가판 호스트 CPU 사용률 상위 5개", "평가판 호스트 메모리 사용률 추이", "지난달 평가판이던 호스트", "평가판 만료되면 호스트 어떻게 돼?",
            "평가판 아닌 호스트 있어?", "평가판 호스트에 있는 VM", "평가판 호스트 가동 시간", "평가판 호스트 전원 상태", "평가판 호스트가 뭐야?", "평가판 호스트 알림",
            "VCF 평가판 호스트 있어?", "Aria 평가판 호스트", "SDDC Manager 평가판 vCenter 있어?", "NSX 평가판으로 도는 호스트 있어?", "플릿 평가판 호스트", "평가판 라이선스 있어?",
            "라이선스 만료일", "VCF 라이선스 평가판이야?", "NSX 평가판이야?", "평가판 만료 알림", "평가판이 뭐야?", "Operations 평가판 언제 끝나?")])

    def test_the_number_of_networks_asked_of_operations_is_vcenters(self):
        self._from_ops("network count", [("네트워크 몇 개야?", ""), ("네트워크 개수 알려줘", ""), ("네트워크가 총 몇 개 있어?", ""), ("네트워크 몇 개야?", "네트워크")], [(q, "") for q in (
            "세그먼트 몇 개야?", "네트워크 알림 몇 개야?", "네트워크 드롭 몇 개야?", "네트워크 사용량", "네트워크 목록 보여줘", "VM 네트워크 몇 개야?", "지난주 네트워크 몇 개였어?", "네트워크 문제 몇 개야?")]
            + [("네트워크 몇 개야?", "esx08")])

    def test_the_number_of_networks_asked_of_nsx_is_vcenters(self):
        from brcm_mcp.handover import pre_route
        everything = {"vcenter_query", "nsx_query", "ops_query", "logs_query"}
        for q in ("네트워크 몇 개야?", "네트워크 개수 알려줘", "네트워크가 총 몇 개 있어?"):
            with self.subTest(q):
                self.assertEqual(pre_route("nsx_query", q, {}, None, everything), [("vcenter_query", "network count")])
        for q in ("세그먼트 몇 개야?", "NSX 네트워크 몇 개야?", "네트워크 어댑터 몇 개야?", "네트워크 목록 보여줘", "네트워크 드롭 몇 개야?", "네트워크 상태"):
            with self.subTest(q):
                self.assertEqual(pre_route("nsx_query", q, {}, None, everything), [])

    def test_a_continuation_is_asked_first(self):
        # "나머지 보여줘" has none of the words the other rungs look for and must not be read by them.
        from brcm_mcp import handover
        self.assertIs(handover._RUNGS[0], handover._paging)

    def test_no_rung_left_means_the_chosen_tool_answers(self):
        from brcm_mcp import handover
        last = handover._RUNGS[-1]
        self.assertEqual(self.after(handover, last, "vcenter_query", "호스트 목록 보여줘"), [])

    @staticmethod
    def after(handover, rung, source, request):
        call = handover._Call(source, request, {}, None, {"vcenter_query", "nsx_query", "ops_query", "logs_query"}, None, "", False)
        return handover._rungs_after(rung, call)

    def test_the_rungs_after_one_start_right_after_it(self):
        # _packet_drop and _infra ask "what would the rest have said": starting AT the rung asks it again (it calls
        # _rungs_after -- no end), starting one later skips the rung whose turn it was. Review R923 (P2-3): the shape
        # tests passed with index(rung) in place of index(rung) + 1.
        from unittest import mock
        from brcm_mcp import handover
        asked = []

        def rung(name, answer):
            def ask(c):
                asked.append(name)
                return answer
            return ask
        first, second, third, fourth = rung("first", [("a", "1")]), rung("second", None), rung("third", [("c", "3")]), rung("fourth", [("d", "4")])
        with mock.patch.object(handover, "_RUNGS", (first, second, third, fourth)):
            self.assertEqual(self.after(handover, first, "vcenter_query", "x"), [("c", "3")])
            self.assertEqual(asked, ["second", "third"])
            self.assertEqual(self.after(handover, third, "vcenter_query", "x"), [("d", "4")])
            # [] is an answer ("stay"), not "nothing to say": the rungs behind it are not asked.
            del asked[:]
            with mock.patch.object(handover, "_RUNGS", (first, rung("stay", []), third)):
                self.assertEqual(self.after(handover, first, "vcenter_query", "x"), [])
            self.assertEqual(asked, ["stay"])

    def test_each_rung_takes_the_call_as_one_argument(self):
        # Eight positional arguments were followed through the rungs (46 at the merge) by hand; a rung of the old shape would raise only
        # for the sentence that gets as far as it.
        import inspect
        from brcm_mcp import handover
        for rung in handover._RUNGS:
            with self.subTest(rung=rung.__name__):
                self.assertEqual(list(inspect.signature(rung).parameters), ["c"])



class TestGatewayCapsFollowTheModelLength990(unittest.TestCase):
    """#990 (decision A): the gateway's own caps (_chars, vmtopo.vcenter_cap) scale like the products' Config caps."""

    def _env(self, **env):
        import os
        from unittest import mock
        clean = {k: v for k, v in os.environ.items() if not k.startswith("BRCM_") and not k.endswith("_CHARS")}
        clean.update(env)
        return mock.patch.dict(os.environ, clean, clear=True)

    def test_unset_is_the_value_as_written_and_a_longer_model_doubles_it(self):
        from brcm_mcp import incident, vmtopo
        with self._env():
            self.assertEqual(incident.cap(), 2800)
            self.assertEqual(vmtopo.vcenter_cap(), 2800)
        with self._env(LOGS_MAX_RESPONSE_CHARS="1500", VC_MAX_RESPONSE_CHARS="1000"):
            self.assertEqual(incident.cap(), 1500)
            self.assertEqual(vmtopo.vcenter_cap(), 1000)
        with self._env(BRCM_MAX_MODEL_LEN="32768", LOGS_MAX_RESPONSE_CHARS="1500", VC_MAX_RESPONSE_CHARS="1000"):
            self.assertEqual(incident.cap(), 3000)
            self.assertEqual(vmtopo.vcenter_cap(), 2000)
            self.assertEqual(incident._chars("BRCM_NOT_SET_CHARS"), 5600)

    def test_every_gateway_cap_function_doubles_at_twice_the_length(self):
        # R999 P2-2·P3-a: one row per cap the gateway computes, the code defaults included (starter._limit's 2800 was not).
        from brcm_mcp import (charts, incident, infra, infraline, issues, logdiskother, logsdocs, starter, targets,
                              vccolour, vmtopo)
        rows = (("incident.cap", incident.cap), ("issues.cap", issues.cap), ("infra.cap", infra.cap),
                ("targets.cap", targets.cap), ("vccolour.cap", vccolour.cap), ("vmtopo.vcenter_cap", vmtopo.vcenter_cap),
                ("charts.cap", lambda: charts.cap("ops_query")), ("infraline.cap", lambda: infraline.cap("ops")),
                ("logdiskother.cap", lambda: logdiskother.cap("nsx_query")), ("logsdocs.cap", lambda: logsdocs.cap("logs_query")),
                ("starter._limit", lambda: starter._limit("ops", own=True)))
        for label, fn in rows:
            with self.subTest(cap=label):
                with self._env():
                    off = fn()
                with self._env(BRCM_MAX_MODEL_LEN="32768"):
                    on = fn()
                self.assertEqual(on, off * 2, (off, on))

    def test_an_unreadable_length_is_factor_one_and_logged_once_and_a_junk_vc_cap_still_scales(self):
        from brcm_mcp import incident, vmtopo
        incident._SCALE_WARNED = False
        with self._env(BRCM_MAX_MODEL_LEN="32k"), self.assertLogs("brcm_mcp", level="WARNING") as logs:
            self.assertEqual(incident.model_scale(), 1.0)
            self.assertEqual(incident.model_scale(), 1.0)
        self.assertEqual(len(logs.records), 1)
        with self._env(BRCM_MAX_MODEL_LEN="32768", VC_MAX_RESPONSE_CHARS="junk"):
            self.assertEqual(vmtopo.vcenter_cap(), 5600)

    def test_the_gateway_and_a_product_read_the_same_cap(self):
        from brcm_mcp import incident
        import vcenter_mcp.config as vc_config
        for top in ("4096", "32768"):
            with self._env(BRCM_MAX_MODEL_LEN=top, VC_MAX_RESPONSE_CHARS="1000"):
                self.assertEqual(incident._chars("VC_MAX_RESPONSE_CHARS"), vc_config.Config.from_env().max_response_chars)
        for top in ("0", "16384", "8192", "65536", "1048576", "junk"):
            with self._env(BRCM_MAX_MODEL_LEN=top):
                self.assertEqual(incident.scaled(1234), vc_config._scaled(1234), top)


class TestTheNextTurnSentenceStaysUnderTheCap(unittest.TestCase):
    """#1038 QA P3: the gateway put its "next question is a new call" sentence on top of a document answer the product had
    fitted to its cap -- 103 characters past it (a page of 2,372 left as 2,475 with *_KB_RESPONSE_CHARS=2400), on the day
    a 2,631-character answer came back from the agent as no text at all. The sentence is measured now: whole where it
    fits, short where only that does, left out where neither does."""

    setUpClass = classmethod(lambda cls: TestTheLifecycleTableIsADocumentAnswer.setUpClass.__func__(cls))
    CAPS = {"VC_MAX_RESPONSE_CHARS": "2000", "VC_KB_RESPONSE_CHARS": "2400"}      # profile 16k since #1038

    def test_the_whole_sentence_the_short_one_or_none(self):
        from brcm_mcp.handover import NEXT_TURN, NEXT_TURN_SHORT, steer_next_turn
        from brcm_mcp.vmtopo import wire_len

        def page(chars):
            payload = {"ok": True, "source": "kb", "headline": "KB 1 · Resolution", "data": [{"excerpt": ""}], "note": "Docs."}
            payload["data"][0]["excerpt"] = "x" * (chars - wire_len(payload))
            self.assertEqual(wire_len(payload), chars)
            return payload
        whole = wire_len(dict(page(500), note="Docs. " + NEXT_TURN)) - 500            # 103: the quotes travel escaped
        short = wire_len(dict(page(500), note="Docs. " + NEXT_TURN_SHORT)) - 500
        self.assertLess(short, whole)
        for chars, said in ((2400 - whole, NEXT_TURN), (2400 - whole + 1, NEXT_TURN_SHORT), (2400 - short, NEXT_TURN_SHORT),
                            (2400 - short + 1, None), (2400, None)):
            with self.subTest(chars=chars):
                payload = page(chars)
                self.assertEqual(steer_next_turn(payload, 2400), said is not None)
                self.assertLessEqual(wire_len(payload), 2400)
                self.assertEqual(payload["note"], "Docs." + (f" {said}" if said else ""))
                self.assertFalse(steer_next_turn(payload, 2400) and said)              # not twice
        # No note of the product's: the sentence is the note. Not a document answer: untouched. No cap given: as before.
        bare = {"ok": True, "source": "kb", "headline": "KB 1"}
        self.assertTrue(steer_next_turn(bare, 2400))
        self.assertEqual(bare["note"], NEXT_TURN)
        table = {"ok": True, "headline": "VM 3대", "note": "x"}
        self.assertFalse(steer_next_turn(table, 2400))
        self.assertEqual(table["note"], "x")
        full = page(2400)
        self.assertTrue(steer_next_turn(full))
        self.assertIn(NEXT_TURN, full["note"])

    def test_the_cap_is_the_one_the_product_fitted_its_document_answer_to(self):
        from unittest import mock
        from brcm_mcp.handover import document_cap
        keys = ("VC_KB_RESPONSE_CHARS", "VC_MAX_RESPONSE_CHARS", "NSX_KB_RESPONSE_CHARS", "NSX_MAX_RESPONSE_CHARS",
                "LOGS_MAX_RESPONSE_CHARS", "BRCM_MAX_MODEL_LEN", "BRCM_BASE_MODEL_LEN")
        with mock.patch.dict(os.environ):
            for key in keys:
                os.environ.pop(key, None)
            self.assertEqual((document_cap("vcenter_query"), document_cap("nsx_query")), (2800, 2800))   # the products' default
            os.environ.update({"VC_MAX_RESPONSE_CHARS": "2000", "NSX_MAX_RESPONSE_CHARS": "1900", "LOGS_MAX_RESPONSE_CHARS": "1800"})
            self.assertEqual((document_cap("vcenter_query"), document_cap("nsx_query"), document_cap("logs_query")), (2000, 1900, 1800))
            os.environ.update({"VC_KB_RESPONSE_CHARS": "2400", "NSX_KB_RESPONSE_CHARS": "2300"})
            self.assertEqual((document_cap("vcenter_query"), document_cap("nsx_query")), (2400, 2300))
            # ... read as the product reads it: both scale with the model length (#990).
            import vcenter_mcp.config as vc_config
            os.environ["BRCM_MAX_MODEL_LEN"] = "32768"
            self.assertEqual(document_cap("vcenter_query"), vc_config.Config.from_env().kb_response_chars)
            self.assertEqual(document_cap("vcenter_query"), 4800)

    def _pages(self, question, rests=3, chips="off"):
        """[(the product's answer's wire length, the gateway's answer)] of a document question and its "나머지" pages:
        vCenter's real code with kb/vcenter, behind the hand-over, with the caps and the document layout of profile 16k
        in the product and in the gateway's environment."""
        from unittest import mock
        from fastmcp import Client, FastMCP
        from brcm_mcp.handover import make_middleware
        from brcm_mcp.vmtopo import wire_len
        from vcenter_mcp import suggest
        from vcenter_mcp.config import Config as VcConfig
        from vcenter_mcp.spec_index import ApiIndex as VcIndex
        from vcenter_mcp.tools import DOC_NEXT_TURN_ROOM, ToolService as VcService, next_into_note, slim_result
        sent = []

        async def go():
            self.vc_demo.build(2000)
            index = VcIndex()
            index.add_spec(self.vc_demo.SPEC, "vcenter")
            svc = VcService(VcConfig(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2000, enable_vim=True,
                                     lean_tools=True, turn_memory="global", kb_source=self.vc_kb, kb_response_chars=2400,
                                     kb_translate="all"), index, self.vc_demo.Rest())
            svc.vim = self.vc_demo.Vim()
            vc = FastMCP("vc")

            @vc.tool(name="vcenter_query")
            async def vcenter_query(request: str, name: str = ""):
                # As the lean server ends a result (vcenter_mcp.server).
                out = slim_result(await svc.query(request=request, limit=15))
                cap = (svc.config.kb_response_chars - DOC_NEXT_TURN_ROOM if out.get("source") == "kb"
                       else svc.config.max_response_chars)
                suggest.starter(out, request, cap, wire_len, svc.config.starter_chips)
                out = next_into_note(out, cap, svc.config.next_in_note)
                sent.append(wire_len(out))
                return out
            parent = FastMCP("brcm")
            parent.mount(vc)
            parent.add_middleware(make_middleware({"vcenter_query"}))
            pages = []
            async with Client(parent) as c:
                for q in [question] + ["나머지 보여줘"] * rests:
                    r = await c.call_tool("vcenter_query", {"request": q}, raise_on_error=False)
                    out = json.loads("".join(getattr(x, "text", "") for x in r.content))
                    if out.get("source") != "kb" or not out.get("data"):
                        break
                    pages.append((sent[-1], out))
            return pages
        # The document layout is read when the knowledge base is built: the environment first.
        with mock.patch.dict(os.environ, dict(self.CAPS, VC_KB_TRANSLATE_CHARS="2000", VC_KB_SHAPE="prose", BRCM_STARTER_CHIPS=chips)):
            return asyncio.run(go())

    def test_no_page_of_a_document_leaves_the_gateway_over_its_cap(self):
        from brcm_mcp.handover import NEXT_TURN, NEXT_TURN_SHORT
        from brcm_mcp.vmtopo import wire_len
        whole, short = (wire_len({"n": "x " + s}) - wire_len({"n": "x"}) for s in (NEXT_TURN, NEXT_TURN_SHORT))
        added = set()
        # Chips on is the deployed default (#1040 QA P3): the starter chips change the page sizes and so which sentence fits.
        for chips, question in [(c, q) for c in ("off", "on") for q in (
                "태그 만드는 방법", "vCenter 머신 어카운트 패스워드 리셋하려면?", "vSphere HA 가 동작하지 않을 때 방법",
                "스냅샷 통합 안 됨 조치 알려줘", "호스트 유지보수 모드 들어가는 방법")]:
            pages = self._pages(question, chips=chips)
            self.assertGreater(len(pages), 1, question)
            for number, (product, out) in enumerate(pages):
                with self.subTest(question, chips=chips, page=number, product=product):
                    self.assertLessEqual(product, 2400)                       # the product's own fit
                    self.assertLessEqual(wire_len(out), 2400, out.get("headline"))
                    # The gateway adds the sentence and nothing else here: whole where it fits, short where only that does.
                    wanted = whole if product + whole <= 2400 else short if product + short <= 2400 else 0
                    self.assertEqual(wire_len(out) - product, wanted)
                    said = NEXT_TURN if wanted == whole else NEXT_TURN_SHORT if wanted == short else None
                    self.assertEqual(str(out.get("note")).endswith(said) if said else NEXT_TURN_SHORT not in str(out.get("note")), True)
                    # vCenter keeps the short sentence's room free (admin 12-12 "41자 남겨"): no page goes without one --
                    # before, 11 of 77 middle pages did, the very pages a "나머지 보여줘" follows (#1040 QA P2).
                    self.assertNotEqual(wanted, 0, out.get("headline"))
                    added.add(wanted)
        # With today's kb/vcenter these questions meet both: a first page with room for the whole sentence and pages with
        # room for the short one only. A new bundle may move them -- the unit test above holds the cases apart.
        self.assertIn(whole, added)

    def test_the_room_vcenter_leaves_is_the_short_sentence(self):
        # The product's reserve is a number written there by hand; this keeps it the length the gateway adds.
        from brcm_mcp.handover import NEXT_TURN_SHORT
        from brcm_mcp.vmtopo import wire_len
        from vcenter_mcp.tools import DOC_NEXT_TURN_ROOM
        self.assertEqual(wire_len({"n": "x " + NEXT_TURN_SHORT}) - wire_len({"n": "x"}), DOC_NEXT_TURN_ROOM)


class TestMoreDetailRightAfterANotFoundAnswer(unittest.TestCase):
    """QA of #1015 P3-3 and of #1033 P3: "더 자세히 알려줘" right after the second log chip's "찾지 못했습니다" -- the bare
    sentence only (an allow-list), answered by the gateway as the held rest is."""

    def test_only_the_bare_sentence_is_read_so(self):
        from brcm_mcp import logdiskother
        for said in ("더 자세히 알려줘", "자세히 설명해줘", "좀 더 자세히", "상세히 알려줘", "조금 더 자세하게 설명해 주세요",
                     "네, 더 자세히", "구체적으로 알려줘", "자세한 내용 알려줘", "상세 내용 보여줘", "상세 정보 알려줘",
                     "전체 절차 알려줘", "전체 내용 보여줘", "더 자세한 설명 부탁해", "자세히", "자세히 알려주세요.",
                     "more detail please", "in more detail", "tell me more details", "Can you elaborate?", "explain it in detail"):
            with self.subTest(said):
                self.assertTrue(logdiskother.asks_only_for_detail(said))
        # QA of #1050, P3-2: the same bare sentence in other endings and polite forms, with a word that only points at the
        # answer before ("그거", "방금 거", "그 내용"), as "more" with a verb that explains, and in English.
        for said in ("더 자세히요", "더 자세하게 알려줄 수 있어?", "자세히 설명 부탁드립니다", "자세하게 알려줘요", "디테일하게 알려줘",
                     "좀 더 자세히 알려주시겠어요?", "상세히 설명해 주실 수 있나요?", "자세한 설명 부탁드립니다", "구체적으로 말해줄래요",
                     "그거 자세히 알려줘", "방금 거 자세히 설명해줘", "그 내용 좀 더 자세히", "이건 더 자세히 알려줘", "위 내용을 상세히 설명해줘",
                     "좀 더 설명해줘", "더 설명해 주세요", "더 얘기해줘", "그거 더 설명해줄래?", "더 설명 부탁드립니다",
                     "go into more detail", "Could you go into detail?", "tell me more", "Tell me more about that, please.",
                     "details please", "more details, please", "would you elaborate on that?"):
            with self.subTest(said):
                self.assertTrue(logdiskother.asks_only_for_detail(said))
        # A subject of its own, a negation, a second clause, another follow-up: not this sentence -- they go where they went.
        for said in ("VM 상세 정보 알려줘", "esx08 상세히 알려줘", "클러스터 상세 보여줘", "세그먼트 자세히", "로그 자세히 보여줘",
                     "KB 440685 자세히 알려줘", "그 문서 자세히 알려줘", "자세히 알려줘 esx08", "전체 VM 내용 보여줘", "전체 목록 보여줘",
                     "자세히 말고 요약만", "자세히는 말고 간단히 알려줘", "자세히 설명해줘 그리고 VM 목록도",
                     "더 자세한 해결 방법 알려줘", "더 알려줘", "나머지 보여줘", "details of esx08", "more details about vSAN",
                     "please", "tell me", "",
                     # ... and next to the forms above: a thing pointed at by its kind is a subject ("그 문서", "그 VM"), "more"
                     # with a verb that shows or tells is the rest's ("더 보여줘", "더 알려줘" above), a name after the verb.
                     "그 VM 자세히 알려줘", "방금 VM 자세히 알려줘", "그 호스트 내용 자세히 알려줘", "그거 말고 자세히 알려줘",
                     "그거 esx08 자세히 알려줘", "자세히 알려줄 수 있는 문서 있어?", "자세히 알려줘요 esx08", "더 보여줘",
                     "더 설명해줘 esx08", "KB 440685 더 설명해줘", "설명해줘", "더", "그거", "더 설명해줘 그리고 알람도",
                     "자세히 안 알려줘도 돼", "디테일하게 esx08 알려줘", "tell me more about vSAN", "go into detail on esx08",
                     "details please for esx08", "tell me more about the cluster", "details", "more", "go into it",
                     "tell me about it"):
            with self.subTest(said):
                self.assertFalse(logdiskother.asks_only_for_detail(said))

    def test_the_answer_is_the_held_rests_said_for_that_sentence(self):
        from brcm_mcp import logdiskother
        found = "KB 440685 · Resolution"
        page = logdiskother.NotFound("VCF Operations", found, before="KB 322793 · Cause")
        rest, more = logdiskother.nothing_to_continue(page), logdiskother.nothing_to_continue(page, detail=True)
        self.assertTrue(more["reply"].startswith("더 자세히 볼 내용이 없습니다 — 직전 답은 VCF Operations 의 로그 파티션 정리 문서를 찾지 못했다는 답이었고"))
        self.assertEqual(more["reply"].split(" — ", 1)[1], rest["reply"].split(" — ", 1)[1])
        self.assertEqual(more["next"], rest["next"])
        self.assertEqual((rest["used"]["returned"], more["used"]["returned"]), ("nothing to continue", "nothing to detail"))
        self.assertEqual(more["used"]["source"], "gateway-log-disk-other")
        page.again = True
        self.assertIn("그 더 자세한 내용도 보여 드리지 않습니다", logdiskother.nothing_to_continue(page, detail=True)["reply"])
        self.assertIn("그 나머지도 보여 드리지 않습니다", logdiskother.nothing_to_continue(page)["reply"])

if __name__ == "__main__":
    unittest.main()
