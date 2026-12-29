"""뼈대가 실제로 도는지 확인하는 최소 테스트.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_smoke

제품 로직을 붙이기 전에 이것이 초록인지 먼저 볼 것. 여기가 빨간 상태로
기능을 얹으면 무엇이 깨진 것인지 알 수 없다.
"""
from __future__ import annotations

import datetime
import asyncio
import json
import os
import sys
import re
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp.config import Config                     # noqa: E402
from product_mcp.spec_index import ApiIndex               # noqa: E402
from product_mcp.api_client import redact                 # noqa: E402
from product_mcp.tools import ToolService, wire_len       # noqa: E402
from product_mcp.topics import topic_result, unsupported_topic  # noqa: E402
from product_mcp import trend                             # noqa: E402

SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://product"}], "paths": {
    "/api/thing": {"get": {
        "operationId": "list_thing", "summary": "list things",
        "parameters": [{"name": "names", "in": "query",
                        "schema": {"type": "array",
                                   "items": {"type": "string"}}}],
        "responses": {"200": {"description": "ok"}}}},
    "/api/thing/{thing}": {"get": {
        "operationId": "get_thing", "summary": "thing details",
        "parameters": [{"name": "thing", "in": "path", "required": True,
                        "schema": {"type": "string"}}],
        "responses": {"200": {"description": "ok"}}}},
}}


class FakeClient:
    """REST 대신 앉는 최소 대역."""

    def __init__(self, rows):
        self.rows = rows
        self.sent = []

    async def send(self, prepared):
        self.sent.append(prepared)
        return 200, self.rows, {}

    async def health(self):
        return {"reachable": True}


def service(rows):
    index = ApiIndex()
    index.add_spec(SPEC, "product")
    config = Config(api_host="product", api_user="u", api_password="p",
                    max_response_chars=2_800)
    return ToolService(config, index, FakeClient(rows))


class TestTheSkeletonRuns(unittest.TestCase):
    def test_the_spec_becomes_a_searchable_index(self):
        svc = service([])
        out = svc.search_api("list things")
        self.assertTrue(out["results"])

    def test_a_plain_question_reaches_the_collection(self):
        svc = service([{"thing": "t-1", "name": "alpha"}])
        out = asyncio.run(svc.query(request="list things"))
        self.assertTrue(out["ok"])
        self.assertEqual(out["used"]["op_id"], "get_api_thing")

    def test_a_blocked_topic_answers_without_calling_anything(self):
        # Operations 는 관측 도구다. 성능·CPU 는 본업이라 막지 않고, 인프라를
        # 바꾸는 요청(VM 생성 등)만 다른 제품으로 보낸다. topics.TOPICS 참고.
        svc = service([])
        out = asyncio.run(svc.query(request="새 가상머신 생성해줘"))
        self.assertEqual(out["error"], "not_available_yet")
        self.assertEqual(svc.client.sent, [])

    def test_a_query_string_is_parsed_not_carried_around(self):
        svc = service([{"thing": "t-1", "name": "alpha"}])
        out = asyncio.run(svc.query(request="list things",
                                    query='{"names": ["alpha"]}'))
        self.assertTrue(out["ok"])

    def test_a_cut_off_call_is_told_not_to_repeat_itself(self):
        svc = service([])
        out = asyncio.run(svc.query(request="list things", query='{"names":'))
        self.assertEqual(out["error"], "invalid_arguments")
        self.assertIn("cut off", out["detail"])

    def test_every_response_fits_the_platform_cap(self):
        rows = [{"thing": f"t-{i}", "name": f"name-{i}", "note": "x" * 200}
                for i in range(200)]
        svc = service(rows)
        out = asyncio.run(svc.query(request="list things"))
        self.assertLessEqual(wire_len(out), 2_800)

    def test_the_topic_gate_lets_ordinary_questions_through(self):
        self.assertIsNone(unsupported_topic("list things"))


class TestNameResolution(unittest.TestCase):
    """이름은 식별자가 아니다. 그 변환을 서버가 한다."""

    def test_a_name_becomes_an_id_within_one_call(self):
        svc = service([{"thing": "t-7", "name": "alpha"}])
        out = asyncio.run(svc.query(request="things", name="alpha"))
        self.assertTrue(out["ok"], out)
        # 목록 한 번(이름으로 걸러 id 를 얻고) + 상세 한 번. 모델은 한 번 불렀다.
        self.assertEqual(len(svc.client.sent), 2)

    def test_a_name_that_is_nowhere_says_so(self):
        svc = service([])
        out = asyncio.run(svc.query(request="things", name="ghost"))
        self.assertEqual(out.get("error"), "not_found")



class TestNamedObjectZeroAlerts(unittest.TestCase):
    """랩 QA 2026-10-15: 대상(name)으로 좁혀 0건이면 "알람 이름에 '@esx08' 포함" 이라고 적었다.
    대상은 알림 이름 필터가 아니라 객체 필터다."""

    def test_the_object_is_said_as_the_object(self):
        # esx10 에는 알림이 없다. 이전 판은 이름 조회 실패(대역 스펙에 resourceId 없음)로 0건이 됐다.
        # esx10 은 있는 객체여야 한다 -- `name` 인자도 객체인지 확인하므로(관리자 2차 QA #447 2번), 없는 이름이면 "객체 0개" 다.
        # esx10 must exist: the `name` argument is checked as an object too (admin 2nd QA on #447 item 2).
        class WithEsx10(TargetAlertsClient):
            async def send(self, prepared):
                if prepared.method != "POST" and not self.names_fail:
                    return 200, {"resourceList": [{"identifier": "h8", "resourceKey": {"name": "esx08.rainbow.lab"}},
                                                  {"identifier": "h9", "resourceKey": {"name": "esx09.rainbow.lab"}},
                                                  {"identifier": "h10", "resourceKey": {"name": "esx10.rainbow.lab"}}]}, {}
                return await super().send(prepared)
        out = asyncio.run(self._svc(WithEsx10()).query(
            request="지난 24시간 알람 요약", name="esx10.rainbow.lab"))
        text = json.dumps(out, ensure_ascii=False)
        self.assertIn("대상(object) 'esx10.rainbow.lab'", text)
        self.assertNotIn("'@esx10", text)
        self.assertIn("전체 알람(all severities)", text)        # what 0 means stays visible
        self.assertIn("대상(object) 'esx10.rainbow.lab'", out["reply"].splitlines()[0])

    def _svc(self, client):
        index = ApiIndex()
        index.add_spec(TARGET_SPEC, "product")
        config = Config(api_host="product", api_user="u", api_password="p", max_response_chars=2800)
        return ToolService(config, index, client)

    def test_the_first_line_names_the_object_when_it_has_alerts(self):
        out = asyncio.run(self._svc(TargetAlertsClient()).query(
            request="지난 24시간 알람 요약", name="esx08"))
        first = out["reply"].splitlines()[0]
        self.assertIn("대상(object) 'esx08'", first)
        self.assertIn("알람 2건", first)

    def test_a_name_in_the_sentence_scopes_the_alerts_without_a_name_argument(self):
        # #391 M12 (158 11-09): "esx08 알림 있어?" 가 전체 ACTIVE 27건(esx11 의 알림)으로 나갔다 -- 문장의 이름을 안 봤다.
        for q in ("esx08 알림 있어?", "esx08 에 알림 떠 있어?", "esx08 호스트 알림 현황"):
            with self.subTest(q=q):
                out = asyncio.run(self._svc(TargetAlertsClient()).query(request=q))
                first = out["reply"].splitlines()[0]
                self.assertIn("대상(object) 'esx08'", first)
                self.assertIn("알람 2건", first)                       # esx09 의 1건은 빠진다
        # 이름 둘(#371 A 리뷰 ①): 둘 다. / Two names: both objects' alerts.
        out = asyncio.run(self._svc(TargetAlertsClient()).query(request="esx08과 esx09 알림 현황"))
        first = out["reply"].splitlines()[0]
        self.assertIn("대상(object) 'esx08·esx09'", first)
        self.assertIn("알람 3건", first)

    def test_a_product_word_that_is_not_an_object_leaves_the_alert_path_alone(self):
        # #371 A 리뷰 ②: "L2-VPN 알림 현황", "k8s 알림 현황" 이 대상 이름으로 나가 "대상 … 0건" 이 됐다. 객체 조회에 없는
        # 낱말은 이름이 아니다 -- 전처럼 알림 이름 필터(없으면 전체)가 맡는다.
        for q in ("L2-VPN 알림 현황", "VCF9 알림 요약", "vSphere8 알림 있어?"):
            with self.subTest(q=q):
                out = asyncio.run(self._svc(TargetAlertsClient()).query(request=q))
                text = json.dumps(out, ensure_ascii=False)
                self.assertNotIn("대상(object)", text)
                self.assertIn("3건", out.get("reply", "").splitlines()[0])   # 전체 그대로(이름으로 거르지 않음)

    def test_a_short_name_does_not_take_a_longer_hosts_alerts(self):
        # 관리자 QA #447 1번: lab 에 esx10·esx11 만 있는데 "esx1 알림 있어?" 가 esx11 의 CRITICAL 1건을 esx1 의 것으로 답했다 --
        # 이름 확인과 알림 거르기가 부분 일치였다. 이제 같거나 FQDN 의 호스트 부분이 같을 때만(name_fits).
        class TenElevenClient(TargetAlertsClient):
            async def send(self, prepared):
                if prepared.method == "POST":
                    return 200, {"alerts": [{"alertDefinitionName": "Host has lost redundant uplinks", "alertLevel": "CRITICAL",
                                             "status": "ACTIVE", "resourceId": "h11", "startTimeUTC": _kst_ms(10, 14, 21, 0)}]}, {}
                return 200, {"resourceList": [{"identifier": "h10", "resourceKey": {"name": "esx10.rainbow.lab"}},
                                              {"identifier": "h11", "resourceKey": {"name": "esx11.rainbow.lab"}}]}, {}
        out = asyncio.run(self._svc(TenElevenClient()).query(request="esx1 알림 있어?"))
        first = out["reply"].splitlines()[0]
        self.assertNotIn("대상(object) 'esx1'", first)
        self.assertIn("'esx1' 이름의 객체 0개(no such object in Operations)", first)   # QA 3번: 없는 이름이라고 말한다
        self.assertIn("1건", first)                                                 # 전체는 그대로 보인다
        # 같은 lab 에서 esx11 은 그 호스트의 알림만 / esx11 itself still scopes to its own alert
        out = asyncio.run(self._svc(TenElevenClient()).query(request="esx11 알림 있어?"))
        self.assertIn("대상(object) 'esx11' 알람 1건", out["reply"].splitlines()[0])
        # name 인자로 온 짧은 이름도 부분 일치로 붙이지 않고, 없는 객체라고 말한다(관리자 2차 QA #447 2번 -- 159 에이전트는
        # 이름 문장마다 `name` 을 넣었고 "대상 'esx1' 알람 0건" 이 esx1 이 있는 것처럼 읽혔다).
        # A short `name` argument is not a substring match either, and is said to be no object (admin 2nd QA on #447).
        out = asyncio.run(self._svc(TenElevenClient()).query(request="지난 24시간 알람 요약", name="esx1"))
        first = out["reply"].splitlines()[0]
        self.assertIn("'esx1' 이름의 객체 0개(no such object in Operations)", first)
        self.assertNotIn("대상(object) 'esx1'", first)

    def test_an_unknown_name_says_so_instead_of_the_whole_list_in_silence(self):
        # QA #447 3번: "esx99 알림 있어?" 가 말없이 전체 목록이었다.
        out = asyncio.run(self._svc(TargetAlertsClient()).query(request="esx99 알림 있어?"))
        first = out["reply"].splitlines()[0]
        self.assertTrue(first.startswith("'esx99' 이름의 객체 0개"), first)
        self.assertIn("전체 알림(all objects)", first)
        self.assertIn("3건", first)

    def test_a_failed_sentence_name_lookup_is_said_not_hidden(self):
        # QA #447 2번: 이름 조회가 503 이면 그 이름을 버리고(continue) 전체 알림을 조용히 냈다.
        out = asyncio.run(self._svc(TargetAlertsClient(names_fail=True)).query(request="esx08 알림 있어?"))
        first = out["reply"].splitlines()[0]
        self.assertTrue(first.startswith("'esx08' 이름 확인 실패(object lookup failed)"), first)
        self.assertIn("전체 알림", first)
        self.assertNotIn("대상(object)", first)
        # 이름 조회도 같은 호출이라 함께 실패한다 -- id 안내는 그 머리말 안에, 머리말은 하나(R977 P3).
        # The name lookup is the same call and fails with it: the id remark goes inside that lead, one lead (R977 P3).
        self.assertIn("대상은 id 앞 8자", first)
        self.assertEqual(first.count("조회 실패") + first.count("확인 실패"), 1, first)

    def test_a_failed_name_lookup_is_a_failure_not_zero_alerts(self):
        out = asyncio.run(self._svc(TargetAlertsClient(names_fail=True)).query(
            request="지난 24시간 알람 요약", name="esx08"))
        # #797 뒤로 인자의 조회 실패는 문장 속 이름과 같이 첫 줄에 적고 전체 알림이다 -- 건수 줄의 "해소 0건" 은 이 시험이
        # 막는 "대상 'esx08' 알람 0건" 이 아니다. / Since #797 the argument's failed lookup is said on the first line and
        # all alerts follow; "해소 0건" in the counts is not the "target 'esx08' 0 alerts" this test guards against.
        first = out.get("reply", "").splitlines()[0] if out.get("reply") else ""
        self.assertNotIn("알람 0건", out.get("reply", ""))
        self.assertNotIn("대상(object) 'esx08'", first)
        self.assertIn("실패", json.dumps(out, ensure_ascii=False))

    def test_the_lookup_failure_reply_carries_no_internal_hint(self):
        index = ApiIndex()
        index.add_spec(DISCONNECT_SPEC, "product")        # no resourceId parameter
        svc = ToolService(Config(api_host="product", api_user="u", api_password="p",
                                 max_response_chars=2800), index, TargetAlertsClient())
        out = asyncio.run(svc.query(request="지난 24시간 알람 요약", name="esx08"))
        self.assertIn("객체 이름 조회 실패", out["suggested_reply"])
        self.assertNotIn("strict=", out["suggested_reply"])
        self.assertNotIn("..", out["suggested_reply"])


TARGET_SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://product"}], "paths": {
    "/api/resources": {"get": {
        "operationId": "getResources", "summary": "list resources",
        "parameters": [{"name": "resourceId", "in": "query",
                        "schema": {"type": "array", "items": {"type": "string"}}},
                       {"name": "name", "in": "query",
                        "schema": {"type": "array", "items": {"type": "string"}}}],
        "responses": {"200": {"description": "ok"}}}},
    "/suite-api/api/alerts/query": {"post": {
        "operationId": "post_suite_api_api_alerts_query", "summary": "query alerts",
        "parameters": [{"name": "pageSize", "in": "query", "schema": {"type": "integer"}}],
        "responses": {"200": {"description": "ok"}}}},
}}


class TargetAlertsClient:
    """알림 3건: esx08 에 2건, esx09 에 1건. names_fail 이면 이름 조회가 HTTP 500."""

    def __init__(self, names_fail=False):
        self.names_fail = names_fail

    async def send(self, prepared):
        if prepared.method == "POST":
            return 200, {"alerts": [
                {"alertDefinitionName": "NTP Servers are not reachable", "alertLevel": "WARNING",
                 "status": "ACTIVE", "resourceId": rid, "startTimeUTC": _kst_ms(10, 14, 21, 0)}
                for rid in ("h8", "h8", "h9")]}, {}
        if self.names_fail:
            return 500, {"message": "internal"}, {}
        return 200, {"resourceList": [{"identifier": "h8", "resourceKey": {"name": "esx08.rainbow.lab"}},
                                      {"identifier": "h9", "resourceKey": {"name": "esx09.rainbow.lab"}}]}, {}

if __name__ == "__main__":
    unittest.main()


class TestLeanToolSet(unittest.TestCase):
    """4K 배포용 축약 집합.

    tool 9개의 스키마는 대략 1,800~2,000 토큰으로, vCenter 서버와 한 에이전트에
    붙이면 질문이 들어가기 전에 4K 창의 절반이 사라진다.
    """

    def test_the_lean_set_is_the_three_read_tools(self):
        from product_mcp.server import LEAN_TOOLS
        self.assertEqual(LEAN_TOOLS,
                         ("ops_query", "ops_get_metric", "ops_top_n"))

    def test_the_lean_descriptions_stay_small(self):
        from product_mcp import server
        for text in (server.LEAN_QUERY_DESCRIPTION,
                     server.LEAN_METRIC_DESCRIPTION,
                     server.LEAN_TOPN_DESCRIPTION):
            # 2026-10-13: "Print `reply` verbatim, all tables." 를 붙였다(화면 = 서버 답 피드백). 320 -> 360.
            self.assertLessEqual(len(text), 360, text)

    def test_the_flag_is_read_from_the_environment(self):
        import os
        from product_mcp.config import Config
        os.environ["MCP_LEAN_TOOLS"] = "true"
        try:
            self.assertTrue(Config.from_env().lean_tools)
        finally:
            del os.environ["MCP_LEAN_TOOLS"]


class TestMetricUnits(unittest.TestCase):
    """statKey 에는 단위가 없어 모델이 "(GB)" 를 지어냈다(HANDOFF 3절)."""

    def test_known_keys_carry_their_unit(self):
        from product_mcp.api_client import unit_of
        self.assertEqual(unit_of("cpu|usage_average"), "%")
        self.assertEqual(unit_of("cpu|readyPct"), "%")
        self.assertEqual(
            unit_of("datastore:Aggregate of all instances|totalLatency_average"),
            "ms")
        self.assertEqual(unit_of("diskspace|used|capacity|freespace"), "GB")

    def test_time_remaining_is_days_not_gigabytes(self):
        from product_mcp.api_client import unit_of
        self.assertEqual(
            unit_of("OnlineCapacityAnalytics|diskspace|total|timeRemaining"),
            "days")

    def test_an_unknown_key_says_nothing(self):
        from product_mcp.api_client import unit_of
        self.assertEqual(unit_of("something|else"), "")

    def test_the_summary_row_carries_the_unit(self):
        from product_mcp.api_client import summarize_timeseries
        rows = summarize_timeseries({"values": [{
            "resourceId": "r1",
            "stat-list": {"stat": [{"statKey": {"key": "cpu|usage_average"},
                                    "data": [1.0, 2.0, 3.0]}]}}]})
        self.assertEqual(rows[0]["unit"], "%")
        self.assertEqual(rows[0]["avg"], 2.0)


class FakeMCP:
    """fastmcp 없이 build_server 를 돌리기 위한 최소 대역.

    실제 FastMCP 가 이 환경에 설치되지 않으므로, tool 등록과 제거만 기록하는
    대역으로 축약 집합이 실제로 무엇을 내보내는지 확인한다.
    """

    def __init__(self, name="", instructions=None):
        self.name = name
        self.instructions = instructions
        self.tools = {}

    def tool(self, name=None, description=None, **_):
        def wrap(fn):
            self.tools[name or fn.__name__] = description or ""
            return fn
        return wrap

    def remove_tool(self, name):
        if name not in self.tools:
            raise KeyError(name)
        del self.tools[name]

    def custom_route(self, *_args, **_kwargs):            # 헬스 엔드포인트용
        def wrap(fn):
            return fn
        return wrap


class TestLeanServerBuildsThreeTools(unittest.TestCase):
    def _build(self, lean):
        import sys
        import types
        from product_mcp.config import Config
        from product_mcp.spec_index import ApiIndex
        module = types.ModuleType("fastmcp")
        module.FastMCP = FakeMCP
        # The real module goes back: popped, a later test's build_server imported a second fastmcp beside the Client already
        # loaded, and every call failed with "Invalid request parameters" (test_v11_ops_1224 in the whole run, 159 12-24).
        real = sys.modules.get("fastmcp")
        sys.modules["fastmcp"] = module
        try:
            from product_mcp import server
            config = Config(api_host="ops", api_user="u", api_password="p",
                            lean_tools=lean)
            return server.build_server(config, ApiIndex(), None)
        finally:
            sys.modules.pop("fastmcp", None)
            if real is not None:
                sys.modules["fastmcp"] = real

    def test_lean_serves_only_the_read_tools(self):
        mcp = self._build(True)
        self.assertEqual(sorted(mcp.tools), sorted(
            ["ops_query", "ops_get_metric", "ops_top_n"]))

    def test_the_full_set_is_untouched_by_default(self):
        mcp = self._build(False)
        for name in ("ops_query", "ops_search_api", "ops_describe_api",
                     "ops_server_info"):
            self.assertIn(name, mcp.tools)

    def test_lean_descriptions_are_the_short_ones(self):
        from product_mcp import server
        mcp = self._build(True)
        self.assertEqual(mcp.tools["ops_query"], server.LEAN_QUERY_DESCRIPTION)
        self.assertEqual(mcp.tools["ops_top_n"], server.LEAN_TOPN_DESCRIPTION)

    def test_the_model_may_send_top_and_sort_to_ops_top_n_as_the_instructions_say(self):
        """지시문("Add sort/top for a top-N")대로 모델이 top="5", sort="usage desc" 를 보내자 ops_top_n 에 그 칸이 없어
        pydantic 이 호출을 통째로 거부했다(158·159 로그 10-19~10-28, 9건). 받아서 N 과 방향으로 쓴다."""
        import asyncio
        import types
        from unittest import mock
        from product_mcp.tools import ToolService
        captured = {}

        async def fake_topn(self, request, stat_key, kind, n, descending, budget, as_reply=False, own_series=False):
            captured.update(n=n, descending=descending, kind=kind)
            return {"ok": True, "reply": "x"}

        sys_fastmcp = types.ModuleType("fastmcp")
        fns = {}

        class KeepFns(FakeMCP):
            def tool(self, name=None, description=None, **_):
                def wrap(fn):
                    self.tools[name or fn.__name__] = description or ""
                    fns[name or fn.__name__] = fn
                    return fn
                return wrap
        sys_fastmcp.FastMCP = KeepFns
        import sys as _sys
        # The real module goes back: popped, a later test's build_server imported a second fastmcp beside the Client already
        # loaded, and every call failed with "Invalid request parameters" (test_v11_ops_1224 in the whole run, 159 12-24).
        real = _sys.modules.get("fastmcp")
        _sys.modules["fastmcp"] = sys_fastmcp
        try:
            from product_mcp import server
            from product_mcp.config import Config
            from product_mcp.spec_index import ApiIndex
            server.build_server(Config(api_host="ops", api_user="u", api_password="p", lean_tools=True),
                                ApiIndex(), None)
        finally:
            _sys.modules.pop("fastmcp", None)
            if real is not None:
                _sys.modules["fastmcp"] = real
        def call(**kw):
            with mock.patch.object(ToolService, "_topn_query", fake_topn):
                asyncio.run(fns["ops_top_n"](kind="VirtualMachine", metric="CPU usage", **kw))
            return captured["n"], captured["descending"]
        # 문장에 순위 표현이 있으면 문장이 이긴다(QA 10-29: "가장 낮은 호스트 3대" + sort="usage desc" 가 반대로 나갔다).
        self.assertEqual(call(request="VM 중 CPU 사용률이 가장 높은 10대는?", top="3", sort="usage asc"), (10, True))
        self.assertEqual(call(request="메모리 사용률이 가장 낮은 호스트 3대", top="3", sort="usage desc"), (3, False))
        self.assertEqual(call(request="VM 중 CPU 사용률이 가장 높은 10대는?"), (10, True))
        # 문장에 없을 때만 top/sort 로 보완한다.
        self.assertEqual(call(request="CPU 사용률 VM", top="3", sort="usage asc"), (3, False))
        self.assertEqual(call(request="CPU 사용률 VM", top=5, sort="descending"), (5, True))

    def test_the_lean_surface_is_a_third_of_the_full_one(self):
        lean = sum(len(d) for d in self._build(True).tools.values())
        full = sum(len(d) for d in self._build(False).tools.values())
        self.assertLess(lean * 3, full, f"lean {lean} vs full {full}")


def pin_clock_kst(test: unittest.TestCase, hour: int = 14, weekday: int = None, at: str = "") -> None:
    """Pin the wall clock (time.time and datetime.now/today) to today's KST `hour`:00 for one test.

    Several tests here read "어제", "지난 3일", "지난 30분" against now, with fixtures dated
    relative to now. Between 00:00 and ~01:00 KST the "어제" window ends within an hour of now and
    the code reads ongoing alerts too: update.sh on 159 refused a deploy at 00:34 KST (2026-10-23)
    on two of them. A fixed afternoon keeps every window inside one calendar day.

    `weekday` (0 = Monday) goes back to the latest such day: "이번 주" begins on Monday 00:00, so a test that needs data in
    this week has none in the first hours of a Monday. `at` ("2026-12-21T00:10") is that KST minute itself.
    """
    import time as _time
    from unittest import mock
    real_time, real_dt, real_date = _time.time, datetime.datetime, datetime.date
    kst = datetime.timezone(datetime.timedelta(hours=9))
    day = real_dt.now(kst).replace(hour=hour, minute=0, second=0, microsecond=0)
    if weekday is not None:
        day -= datetime.timedelta(days=(day.weekday() - weekday) % 7)
    if at:
        day = real_dt.fromisoformat(at).replace(tzinfo=kst)
    target = day.timestamp()
    offset = target - real_time()

    def fake_time():
        return real_time() + offset

    class PinnedDatetime(real_dt):
        @classmethod
        def now(cls, tz=None):
            r = real_dt.fromtimestamp(fake_time(), tz)
            return cls(r.year, r.month, r.day, r.hour, r.minute, r.second, r.microsecond, r.tzinfo)

        @classmethod
        def today(cls):
            return cls.now()

        @classmethod
        def utcnow(cls):
            return cls.now(datetime.timezone.utc).replace(tzinfo=None)

    class PinnedDate(real_date):
        @classmethod
        def today(cls):
            r = PinnedDatetime.now()
            return cls(r.year, r.month, r.day)

    for target_obj, attr, value in ((_time, "time", fake_time), (datetime, "datetime", PinnedDatetime),
                                    (datetime, "date", PinnedDate)):
        patcher = mock.patch.object(target_obj, attr, value)
        patcher.start()
        test.addCleanup(patcher.stop)


class TestVagueMetricFallsBackToTheKind(unittest.TestCase):
    """"데이터스토어 사용량" 처럼 지표를 말하지 않는 질문."""

    def setUp(self):
        # Alert windows here ("어제", "지난 3일") are read against now: pin it (see pin_clock_kst).
        pin_clock_kst(self)
        self.svc = service([])

    def test_a_named_metric_still_wins(self):
        self.assertEqual(self.svc._detect_stat_key("CPU ready 가장 높은 VM 5개"),
                         "cpu|readyPct")
        self.assertEqual(self.svc._detect_stat_key("메모리 사용률 추이"),
                         "mem|usage_average")

    def test_a_datastore_asked_vaguely_means_used_space(self):
        for question in ("데이터스토어 사용량 추이 보여줘",
                         "스토리지 용량 변화",
                         "datastore usage trend"):
            with self.subTest(question):
                self.assertEqual(self.svc._detect_stat_key(question),
                                 "diskspace|used")

    def test_a_host_or_vm_asked_vaguely_means_cpu(self):
        for question, key in (("호스트 사용률 추이", "cpu|capacity_usagepct_average"),
                              ("클러스터 사용량", "cpu|capacity_usagepct_average"),
                              ("vm usage trend", "cpu|usage_average")):
            with self.subTest(question):
                self.assertEqual(self.svc._detect_stat_key(question), key)

    def test_a_question_with_no_metric_at_all_stays_unknown(self):
        for question in ("VM 목록", "무슨 소리야", "알림 보여줘"):
            with self.subTest(question):
                self.assertIsNone(self.svc._detect_stat_key(question))

    def test_a_kind_without_a_metric_word_is_not_guessed(self):
        # "데이터스토어 목록" 은 추이 질문이 아니다. 기본 지표를 붙이면 안 된다.
        self.assertIsNone(self.svc._detect_stat_key("데이터스토어 목록"))

    def test_snapshot_space_in_other_words_is_still_snapshot_space(self):
        # 데모 질문 43 "스냅샷이 차지하는 용량이 얼마야?" 가 처리 못함이었다.
        for question in ("스냅샷이 차지하는 용량이 얼마야?", "스냅샷 크기 합계", "snapshot size"):
            with self.subTest(question):
                self.assertEqual(self.svc._detect_stat_key(question), "diskspace|snapshot")

    def test_gpu_usage_is_never_answered_with_cpu_or_ram(self):
        # "esx08 GPU 사용률" 에 호스트 CPU 사용률이, "GPU 메모리 사용률" 에 RAM 이 나갔다.
        for question, key in (("esx08 GPU 사용률", "gpu|utilization_average"),
                              ("GPU 사용률이 가장 높은 호스트는?", "gpu|utilization_average"),
                              ("esx08 GPU usage trend", "gpu|utilization_average"),
                              ("esx08 GPU 메모리 사용률", "gpu|mem.usage_average")):
            with self.subTest(question):
                self.assertEqual(self.svc._detect_stat_key(question), key)
        # GPU 지표 낱말이 안 맞으면 모른다고(None) -- CPU 기본값으로 바꿔 답하지 않는다.
        self.assertIsNone(self.svc._detect_stat_key("esx08 GPU 용량"))

    def test_alert_definitions_are_counted_across_every_page(self):
        # pageSize 를 크게 줘도 1000개까지만 와서 "알림 정의 1000개"(실제 1201)로 답했다.
        pages = {0: [{"name": f"d{i}", "resourceKindKey": "HostSystem"} for i in range(1000)],
                 1: [{"name": "GPU temperature is high", "resourceKindKey": "HostSystem"}]}

        async def fake_invoke(op_id, query=None, **kw):
            return {"data": {"pageInfo": {"totalCount": 1001},
                             "alertDefinitions": pages.get(query["page"], [])}}
        self.svc.invoke_api = fake_invoke
        out = asyncio.run(self.svc._alert_definitions_query("알림 정의 목록", None))
        self.assertIn("알림 정의 1001개", out["reply"])
        out = asyncio.run(self.svc._alert_definitions_query("GPU 알림 정의", None))
        self.assertIn("GPU temperature is high", out["reply"])

    def test_an_alert_name_with_fix_words_returns_operations_recommendations(self):
        # "조치 방법" 이 문서 게이트(vCenter)로 갔을 질문. 알림 정의 이름이 있을 때만 이 경로.
        defs = [{"name": "Objects are not receiving data from adapter instance",
                 "resourceKindKey": "All", "description": "One or more Objects ...",
                 "states": [{"severity": "AUTO", "recommendationPriorityMap": {"r2": 2, "r1": 1}}]}]

        async def fake_invoke(op_id, query=None, path_params=None, **kw):
            if op_id == "getAlertDefinitions":
                return {"data": {"pageInfo": {"totalCount": 1}, "alertDefinitions": defs}}
            return {"data": {"id": path_params["id"], "description": f"<p>do {path_params['id']}</p>"}}
        self.svc.invoke_api = fake_invoke
        self.svc.config.max_response_chars = 1000
        self.svc._kb_links = lambda: {}       # 대응표(kb_links.json)가 없을 때
        out = asyncio.run(self.svc._alert_fix_query(
            "Objects are not receiving data from adapter instance 알림 조치 방법은?", None))
        self.assertIn("알림 권고(Recommendation) 2개", out["reply"])
        self.assertLess(out["reply"].index("do r1"), out["reply"].index("do r2"))   # 우선순위 순
        self.assertNotIn("<p>", out["reply"])
        self.assertIn("KB 번호(KB) Operations 권고 안에 0건", out["reply"])
        self.assertNotIn("아님", out["reply"])     # gemma 가 부정을 뒤집어 옮긴다
        # 권고 글 안에 KB 링크가 있으면 그 번호를 보인다.
        defs[0]["description"] = "See https://knowledge.broadcom.com/external/article/318825 and KB 2147284."
        self.svc.__dict__.pop("_alertdef_cache", None)
        out = asyncio.run(self.svc._alert_fix_query(
            "Objects are not receiving data from adapter instance 알림 조치 방법은?", None))
        self.assertIn("KB 318825, KB 2147284", out["reply"])
        # 알림 이름이 kb_links.json 에 있으면 제목 일치 KB 를 붙인다(3개까지).
        defs[0]["description"] = "One or more Objects ..."
        self.svc.__dict__.pop("_alertdef_cache", None)
        del self.svc._kb_links
        out = asyncio.run(self.svc._alert_fix_query(
            "Objects are not receiving data from adapter instance 알림 조치 방법은?", None))
        self.assertIn("KB 399614, KB 336310, KB 373087 +2 (Broadcom KB, title match)", out["reply"])
        self.assertIsNone(asyncio.run(self.svc._alert_fix_query("NSX 인증서 교체 방법", None)))

    def test_an_alert_named_in_korean_gets_its_recommendations(self):
        # 2026-10-16 랩 대화 8턴: "분산 스위치 설정 오류에 대해서 구체적으로 설명해봐" 가 알림 목록이었다.
        defs = [{"name": "The Distributed Switch configuration is incorrect", "resourceKindKey": "VmwareDistributedVirtualSwitch",
                 "description": "VDS config", "states": [{"severity": "WARNING", "recommendationPriorityMap": {"r1": 1}}]},
                {"name": "The Distributed Switch configuration is out of sync with the host", "resourceKindKey": "HostSystem",
                 "description": "sync", "states": []},
                {"name": "NTP Servers are not reachable", "resourceKindKey": "All", "states": []}]

        active = ["The Distributed Switch configuration is incorrect"]

        async def fake_invoke(op_id, query=None, path_params=None, **kw):
            if op_id == "getAlertDefinitions":
                return {"data": {"pageInfo": {"totalCount": 3}, "alertDefinitions": defs}}
            if op_id == "post_suite_api_api_alerts_query":
                return {"data": [{"alertDefinitionName": n} for n in active]}
            return {"data": {"id": path_params["id"], "description": "check the VDS MTU"}}
        self.svc.index.get = lambda op_id, _g=self.svc.index.get: (
            type("Op", (), {"op_id": op_id})() if op_id == "post_suite_api_api_alerts_query" else _g(op_id))
        self.svc.invoke_api = fake_invoke
        self.svc._kb_links = lambda: {}
        out = asyncio.run(self.svc._alert_fix_query("분산 스위치 설정 오류에 대해서 구체적으로 설명해봐", None))
        self.assertIn("The Distributed Switch configuration is incorrect", out["reply"])
        self.assertIn("check the VDS MTU", out["reply"])
        # 한 낱말(설정)만으로는 어느 알림인지 모른다.
        self.svc.__dict__.pop("_alertdef_cache", None)
        self.assertIsNone(asyncio.run(self.svc._alert_fix_query("설정 방법 설명해줘", None)))
        # 둘 다 진행 중이 아니면 하나를 고르지 않고 후보를 보인다(QA M1).
        active.clear()
        self.svc.__dict__.pop("_alertdef_cache", None)
        out = asyncio.run(self.svc._alert_fix_query("분산 스위치 설정 오류 설명해줘", None))
        self.assertIn("알림 정의 2개", out["reply"])
        self.assertIn("out of sync with the host", out["reply"])

    def _detail_service(self, active_ntp=False, host_ntp=False, many=False):
        """2026-10-21 랩에서 읽은 모양: NTP 알림(VCF Operations 클러스터, 두 장비가 같은 NTP 서버에 못 닿음,
        50분 떴다 해소 반복)과 라이선스 알림 둘(Operations 라이선스 키, NSX 평가판)."""
        import time as _t
        now = int(_t.time() * 1000)
        H = 3_600_000
        defs = [{"name": "NTP Servers are not reachable", "resourceKindKey": "vC-Ops-Cluster",
                 "description": "Some or all of the NTP servers are not reachable",
                 "states": [{"severity": "AUTO", "recommendationPriorityMap": {"r-ntp": 1},
                             "base-symptom-set": {"type": "SYMPTOM_SET_COMPOSITE", "symptom-sets": [
                                 {"symptomDefinitionIds": ["sd-ntp-node"]}, {"symptomDefinitionIds": ["sd-ntp-proxy"]}]}}]},
                {"name": "License will soon expire", "resourceKindKey": "Licensing", "description": "License will soon expire",
                 "states": [{"severity": "AUTO", "recommendationPriorityMap": {"r-lic": 1},
                             "base-symptom-set": {"symptomDefinitionIds": ["sd-lic"]}}]},
                {"name": "License Is About To Expire", "resourceKindKey": "ManagementNode", "description": "License Is About To Expire",
                 "states": [{"severity": "WARNING", "recommendationPriorityMap": {},
                             "base-symptom-set": {"symptomDefinitionIds": ["sd-nsx-lic"]}}]}]
        ntp_alerts = [{"alertDefinitionName": "NTP Servers are not reachable", "alertLevel": "WARNING",
                       "status": "ACTIVE" if (active_ntp and i == 0) else "CANCELED", "resourceId": "cl",
                       "startTimeUTC": now - (i * 70 + 60) * 60_000,
                       "cancelTimeUTC": 0 if (active_ntp and i == 0) else now - (i * 70 + 10) * 60_000} for i in range(12)]
        lic_alerts = [{"alertDefinitionName": "License will soon expire", "alertLevel": "WARNING", "status": "ACTIVE",
                       "resourceId": "lic", "startTimeUTC": now - 120 * H},
                      {"alertDefinitionName": "License Is About To Expire", "alertLevel": "WARNING", "status": "ACTIVE",
                       "resourceId": "nsx", "startTimeUTC": now - 122 * H}]
        syms = {"sd-ntp-node": [{"resourceId": "node", "statKey": "ntp:192.168.201.250|unreachable",
                                 "message": "HT above 1 &gt; 0", "startTimeUTC": now - (i * 70 + 60) * 60_000,
                                 "cancelTimeUTC": now - (i * 70 + 10) * 60_000} for i in range(12)],
                "sd-ntp-proxy": [{"resourceId": "proxy", "statKey": "ntp:192.168.201.250|unreachable",
                                  "message": "HT above 1 &gt; 0", "startTimeUTC": now - (i * 70 + 62) * 60_000,
                                  "cancelTimeUTC": now - (i * 70 + 12) * 60_000} for i in range(12)],
                "sd-lic": [{"resourceId": "lic", "startTimeUTC": now - 120 * H, "cancelTimeUTC": 0,
                            "message": "License will expire soon. The license about to expire is AB1CD-EF2GH-IJ3KL-MN4OP-QR5ST. "
                                       "The expiration date is Dec 15, 2026 11:16:54 AM"}],
                "sd-nsx-lic": [{"resourceId": "nsx", "startTimeUTC": now - 122 * H, "cancelTimeUTC": 0,
                                "message": "NSX alarm license_is_about_to_expire: The Evaluation Mode license is about to expire on Dec 15, 2026."}]}
        names = {"cl": "VCF Operations Cluster-ks-ops", "node": "VCF Operations Node-ks-ops",
                 "proxy": "VCF Operations Cloud Proxy-ks-collector", "lic": "Unlicensed Group", "nsx": "ks-nsx9-mgr-01"}
        # 이름으로 찾는 객체와 관계(QA #44 M1): 클러스터 ks-mgmt-cl01 아래 호스트 esx08·esx09.
        inventory = [{"id": "c1", "name": "ks-mgmt-cl01", "kind": "ClusterComputeResource"},
                     {"id": "h8", "name": "esx08.rainbow.lab", "kind": "HostSystem"},
                     {"id": "h9", "name": "esx09.rainbow.lab", "kind": "HostSystem"}]
        names.update({r["id"]: r["name"] for r in inventory})
        children = {"c1": inventory[1:]}
        if host_ntp:
            # esx09 한 대가 Operations 노드·프록시와 같은 NTP 서버를 못 본다(QA #44 M3). 권고 셋(L3).
            defs.append({"name": "ESXi host NTP time is out of sync", "resourceKindKey": "HostSystem",
                         "description": "ESXi host NTP time is out of sync",
                         "states": [{"severity": "WARNING", "recommendationPriorityMap": {"r-ntp": 1, "r-h2": 2, "r-h3": 3},
                                     "base-symptom-set": {"symptomDefinitionIds": ["sd-hntp"]}}]})
            lic_alerts.append({"alertDefinitionName": "ESXi host NTP time is out of sync", "alertLevel": "WARNING",
                               "status": "ACTIVE", "resourceId": "h9", "startTimeUTC": now - 2 * H})
            syms["sd-hntp"] = [{"resourceId": "h9", "statKey": "ntp:192.168.201.250|unreachable",
                                "startTimeUTC": now - 2 * H, "cancelTimeUTC": 0}]
        if many:
            # QA #44 M2: 긴 FQDN NTP 서버 5개 x 객체 30개 -- 머리만으로 상한을 넘었다.
            def far(t):
                return f"ntp-server-{t}.very-long-subdomain.time.rainbow-lab-example.co.kr"
            names.update({f"o{i}": f"VCF Operations Node-very-long-node-name-ks-ops-{i:02d}.rainbow.lab" for i in range(30)})
            syms["sd-ntp-node"] = [{"resourceId": f"o{i}", "statKey": f"ntp:{far(t)}|unreachable",
                                    "startTimeUTC": now - (j * 70 + 60) * 60_000,
                                    "cancelTimeUTC": 0 if j == 0 else now - (j * 70 + 10) * 60_000}
                                   for i in range(30) for t in range(5) for j in range(3)]
            syms["sd-ntp-proxy"] = []
            syms["sd-hntp"] = [{"resourceId": "h9", "statKey": f"ntp:{far(t)}|unreachable",
                                "startTimeUTC": now - 2 * H, "cancelTimeUTC": 0} for t in range(5)]
        calls = []

        async def fake_invoke(op_id, query=None, path_params=None, body=None, **kw):
            calls.append(op_id)
            if op_id == "getAlertDefinitions":
                return {"data": {"pageInfo": {"totalCount": len(defs)}, "alertDefinitions": defs}}
            if op_id == "post_suite_api_api_alerts_query":
                every = ntp_alerts + lic_alerts
                return {"data": [a for a in every if a["status"] == "ACTIVE"] if body.get("activeOnly") else every}
            if op_id == "querySymptoms":
                return {"data": {"symptom": [s for i in body["symptomDefinitionId"] for s in syms.get(i, [])]}}
            if op_id == "getResources" and query.get("name"):
                want = query["name"][0].lower()
                return {"data": [dict(r) for r in inventory if want in r["name"].lower()]}
            if op_id == "getResources":
                return {"data": [{"id": r, "name": names[r]} for r in query["resourceId"] if r in names]}
            if op_id == "getRelationship":
                return {"data": [dict(r) for r in children.get(path_params["id"], [])]}
            return {"data": {"id": path_params["id"], "description": {
                "r-ntp": "Examine connectivity to the defined NTP server from the affected machine",
                "r-h2": "Check the NTP service on the host", "r-h3": "Check the firewall rule for NTP on the host",
                "r-lic": "Contact VMware or solution vendor to renew the license"}.get(path_params["id"], "")}}
        svc = topn_service([], {"values": []})
        svc.index.get = lambda op_id, _g=svc.index.get: (
            type("Op", (), {"op_id": op_id})() if op_id in ("post_suite_api_api_alerts_query", "querySymptoms",
                                                            "getAlertDefinitions") else _g(op_id))
        svc.invoke_api = fake_invoke
        svc.config.max_response_chars = 1000
        svc._kb_links = lambda: {}
        return svc, calls

    def test_a_bare_alert_name_gets_the_alert_detail_not_no_match(self):
        """159 Open WebUI 2026-10-23 14:24: the model dropped "자세히 알려줘" and sent only the alert name to ops_query,
        which ended in no_match; the next chat's same question reached logs_incident and got an answer."""
        for q in ("NTP Servers are not reachable", "ntp servers are not reachable?"):
            with self.subTest(q):
                svc, calls = self._detail_service()
                out = asyncio.run(svc.query(request=q))
                self.assertNotIn("error", out, out)
                self.assertIn("NTP Servers are not reachable(WARNING)", out["reply"].splitlines()[0])

    def test_a_bare_alert_name_keeps_the_named_object(self):
        # QA M3: name="esx09" was dropped and the whole-Operations detail went out as if it were esx09's.
        svc, calls = self._detail_service(host_ntp=True)
        out = asyncio.run(svc._bare_alert_name("NTP Servers are not reachable", None, "esx09"))
        self.assertIn("esx09", out["reply"].splitlines()[0])

    def test_a_settings_sentence_with_an_alert_name_is_not_the_alert_detail(self):
        # QA L4.
        svc, calls = self._detail_service()
        for q in ("how do I configure ntp servers are not reachable threshold", "NTP Servers are not reachable 알림 설정 방법"):
            with self.subTest(q):
                self.assertIsNone(asyncio.run(svc._bare_alert_name(q, None)))

    def test_english_words_that_are_no_alert_name_still_end_in_no_match(self):
        # The fallback takes a whole definition name only -- three English words that are none stay unanswered.
        svc, calls = self._detail_service()
        out = asyncio.run(svc.query(request="random words about servers here"))
        self.assertIn(out.get("error"), ("no_match", "not_available_yet"), out)

    def test_ntp_alert_detail_names_the_server_and_both_machines_not_the_alert_list(self):
        """2026-10-21 bvx-merged: "NTP 알림의 상세 정보 보여줘" 에 NTP 와 상관없는 진행 중 알림 14건 목록이 나갔다
        (NTP 알림은 마침 해소돼 목록에도 없었다)."""
        for q in ("NTP 알림의 상세 정보 보여줘", "NTP Servers are not reachable 알림 상세 정보", "NTP 알림 왜 떴어?"):
            with self.subTest(q):
                svc, calls = self._detail_service()
                svc._kb_links = lambda: {"ntpserversarenotreachable": ["373140"]}
                out = asyncio.run(svc._alert_detail_query(q, None))
                first = out["reply"].splitlines()[0]
                self.assertIn("· KB 373140 (Broadcom KB, title match)", first)
                self.assertNotIn("KB KB", first)                         # 158 화면에서 "KB KB 373140"
                self.assertIn("NTP Servers are not reachable(WARNING)", first)
                self.assertIn("지금은 해소(cleared)", first)
                self.assertIn("지난 7일 알림 12번 발생", first)
                self.assertIn("발생·해소 반복(flapping)", first)
                self.assertIn("장비 2대가 모두 같은 대상 192.168.201.250", first)
                self.assertIn("not confirmed", first)
                self.assertIn("Examine connectivity to the defined NTP server", first)
                self.assertIn("VCF Operations Node-ks-ops", out["reply"])
                self.assertIn("VCF Operations Cloud Proxy-ks-collector", out["reply"])
                self.assertNotIn("License", out["reply"])               # 다른 알림 목록이 아니다
                self.assertLessEqual(wire_len(out), 1000)
                self.assertNotIn("getAlerts", calls)

    def test_which_license_is_expiring_is_read_from_the_alert_event_message(self):
        """2026-10-21: "License will soon expire 이 알림에서 어떤 라이선스가 expire되는거야?" 에 답이 없었다.
        Operations 는 이벤트 메시지에 만료일을 남긴다. 라이선스 키는 가린다."""
        svc, _ = self._detail_service()
        out = asyncio.run(svc._alert_detail_query("License will soon expire 이 알림에서 어떤 라이선스가 expire되는거야?", None))
        self.assertIn("License will soon expire(WARNING): 진행 중(active) 1건", out["reply"])
        self.assertIn("Dec 15, 2026", out["reply"])
        # 키는 뒤쪽만 가린다(마지막 묶음, 2026-10-21 사용자 결정) -- 어느 키인지 맞춰 볼 수 있게.
        self.assertIn("AB1CD-EF2GH-IJ3KL-MN4OP-*****", out["reply"])
        self.assertIn("product not in the alert message", out["reply"])
        self.assertNotIn("QR5ST", out["reply"])
        self.assertNotIn("Evaluation Mode", out["reply"])                # 물은 알림 하나만
        # 알림 이름 없이 "라이선스 상세" 면 지금 걸린 라이선스 알림 둘을 함께.
        svc, _ = self._detail_service()
        out = asyncio.run(svc._alert_detail_query("라이선스 만료 알림 상세 정보 보여줘", None))
        self.assertIn("'라이선스' 관련 알림(지난 7일) 2개의 상세입니다.", out["reply"])
        self.assertIn("Evaluation Mode", out["reply"])
        self.assertIn("ks-nsx9-mgr-01", out["reply"])
        self.assertIn("Dec 15, 2026", out["reply"])
        self.assertLessEqual(wire_len(out), 1000)

    def test_detail_words_without_an_alert_are_left_to_other_routes(self):
        # QA 2026-10-21: 알림·만료 낱말 없이 라이선스·NTP 만 말한 설정·인벤토리 질문이 알림 답으로 끌려왔다.
        for q in ("어떤 VM 이 CPU 를 많이 써?", "esx08 CPU 왜 높아?", "인증서 상세 정보 보여줘",
                  "어떤 라이선스 쓰고 있어?", "어떤 라이선스 키가 할당돼 있어?", "라이선스 사용량 자세히 보여줘",
                  "NTP 서버 어떤거 쓰고 있어?", "ntp 동기화 왜 안돼?", "NTP 설정 방법 자세히 알려줘", "esx01 ntp 상태 자세히",
                  # QA 3차: "떠/뜨" 를 통째로 신호로 보았더니 서비스·화면·인벤토리 질문이 끌려왔다.
                  "esx01 ntpd 왜 안 떠?", "ntpd 서비스 왜 안 떠있어?", "NTP 서버 어느 게 떠있어?",
                  "NTP 설정 화면 어떤 메뉴에서 떠?", "라이선스 화면이 왜 안 떠?", "라이선스 입력창 왜 안 뜨지?",
                  "license 페이지 왜 안 떠?", "어떤 라이선스 화면 뜨게 하는 법", "어떤 라이선스가 떠 있어?"):
            with self.subTest(q):
                svc, _ = self._detail_service()
                self.assertIsNone(asyncio.run(svc._alert_detail_query(q, None)))

    def test_a_failed_symptom_read_is_said_not_turned_into_zero(self):
        """QA 2026-10-21: querySymptoms 가 HTTP 500 이면 "증상 기록 0건 -- 남아 있지 않음" 으로 답했다."""
        svc, _ = self._detail_service()
        inner = svc.invoke_api

        async def broken(op_id, **kw):
            if op_id == "querySymptoms":
                return {"ok": False, "status": 500, "error": "http_error", "detail": "HTTP 500 internal"}
            return await inner(op_id, **kw)
        svc.invoke_api = broken
        out = asyncio.run(svc._alert_detail_query("NTP 알림의 상세 정보 보여줘", None))
        text = json.dumps(out, ensure_ascii=False)
        self.assertIn("증상 조회 실패(symptom query failed)", text)
        self.assertNotIn("0건", text)

    def test_no_symptoms_gives_no_ghost_row(self):
        """QA 2026-10-21: {"symptom": []} 가 응답 dict 를 레코드 1건으로 만들어 "| - |  | 진행 중 | 0 |" 이 나갔다."""
        svc, _ = self._detail_service()
        inner = svc.invoke_api

        async def empty(op_id, **kw):
            if op_id == "querySymptoms":
                return {"data": {"symptom": [], "pageInfo": {"totalCount": 0}}}
            return await inner(op_id, **kw)
        svc.invoke_api = empty
        out = asyncio.run(svc._alert_detail_query("NTP 알림의 상세 정보 보여줘", None))
        self.assertIn("증상 기록(symptoms) 0건", out["reply"])
        self.assertNotIn("| - |", out["reply"])

    def test_a_judgment_is_made_only_for_a_shared_remote_target(self):
        """QA 2026-10-21: 두 호스트의 같은 GPU PCI 주소·vmnic 이름을 "같은 대상" 으로 단정했다 -- 장비마다 따로 있는 장치다."""
        for key in ("gpu:0000:33:00.0|temperature_average", "net:vmnic0|linkState"):
            with self.subTest(key):
                svc, _ = self._detail_service()
                inner = svc.invoke_api

                async def gpu(op_id, body=None, **kw):
                    if op_id == "querySymptoms":
                        return {"data": {"symptom": [{"resourceId": r, "statKey": key, "startTimeUTC": 1, "cancelTimeUTC": 0}
                                                     for r in ("node", "proxy")]}}
                    return await inner(op_id, body=body, **kw)
                svc.invoke_api = gpu
                out = asyncio.run(svc._alert_detail_query("NTP Servers are not reachable 알림 상세", None))
                self.assertNotIn("판단(server rule)", out["reply"])

    def _license_service(self, key="Evaluation", info_status=200, expires=1797333414000, licensed=True, syms=None,
                         name=None, info=None, edition_status=200, no_alert_op=False):
        svc, calls = self._detail_service()
        inner = svc.invoke_api

        async def lic(op_id, **kw):
            if op_id == "getLicenseInfo":
                if info_status != 200:
                    return {"ok": False, "status": info_status, "error": "http_error", "detail": f"HTTP {info_status}"}
                if info is not None:
                    return {"data": info}
                # 랩 값: Evaluation, 만료 2026-12-15 11:16:54 UTC(= 알림 메시지의 시각)
                body = {"licenseKey": key, "licensed": licensed, "expirationDate": expires}
                if name is not None:
                    body["licenseName"] = name
                return {"data": redact(body)}                 # 실제 경로처럼 invoke_api 의 redact 를 거친다
            if op_id == "querySymptoms" and syms is not None:
                return {"data": {"symptom": syms}}
            if op_id == "getProductEdition":
                if edition_status != 200:
                    return {"ok": False, "status": edition_status, "error": "http_error", "detail": "HTTP 500"}
                return {"data": {"productLicensingEdition": "ENTERPRISE"}}
            return await inner(op_id, **kw)
        svc.invoke_api = lic
        get = svc.index.get
        svc.index.get = lambda op_id, _g=get: (
            None if no_alert_op and op_id == "post_suite_api_api_alerts_query" else
            type("Op", (), {"op_id": op_id})() if op_id in ("getLicenseInfo", "getProductEdition") else _g(op_id))
        return svc

    def test_a_vcf_license_name_is_shown_and_only_a_key_shaped_value_is_hidden(self):
        """QA #49 M1: VCF 9 는 licenseKey(deprecated)·licenseName 에 라이선스 이름을 넣는다. 짧은 낱말이 아니면 다
        가렸더니 "VMware Cloud Foundation 9 Enterprise" 가 표에서 "[license key hidden]", 원문 경로에서 REDACTED 였다."""
        vcf = "VMware Cloud Foundation 9 Enterprise"
        for key, name in ((vcf, vcf), ("AB0CD-1234E-56F7G-8H9J0-K1L2M", vcf), (vcf, None)):
            with self.subTest(key=key, name=name):
                svc = self._license_service(key=key, name=name)
                out = asyncio.run(svc._license_query("라이선스 정보", None))
                self.assertIn(f"| VCF Operations (이 인스턴스, this instance) | {vcf} · 에디션(edition) ENTERPRISE", out["reply"])
                self.assertNotIn("*****", out["reply"])
                self.assertNotIn("K1L2M", out["reply"])
        # 이름 없이 진짜 키만 오면 뒤쪽만 가린다(LMODE=realkey, 2026-10-21 사용자 결정 -- 마지막 묶음).
        svc = self._license_service(key="AB0CD-1234E-56F7G-8H9J0-K1L2M")
        out = asyncio.run(svc._license_query("라이선스 정보", None))
        self.assertIn("| AB0CD-1234E-56F7G-8H9J0-***** · 에디션(edition) ENTERPRISE", out["reply"])
        self.assertNotIn("K1L2M", out["reply"])
        # 원문 경로(redact)도 같은 판단: 이름은 두고 키 모양만 가린다.
        from product_mcp.api_client import redact as _redact
        raw = _redact({"licenseKey": vcf, "licenseName": vcf})
        self.assertEqual(raw, {"licenseKey": vcf, "licenseName": vcf})
        for k, want in (("AB0CD-1234E-56F7G-8H9J0-K1L2M", "AB0CD-1234E-56F7G-8H9J0-*****"),
                        ("ab0cd-1234e-56f7g-8h9j0-k1l2m", "ab0cd-1234e-56f7g-8h9j0-*****"),
                        # 띄어쓰기가 든 값은 키가 아니다(2026-10-21 사용자 결정).
                        ("AB0CD 1234E 56F7G 8H9J0 K1L2M", "AB0CD 1234E 56F7G 8H9J0 K1L2M"),
                        ("AB0CD1234E56F7G8H9J0K1L2M", "AB0CD1234E56F7G8H********"),
                        ("0123456789abcdef0123456789abcdef", "0123456789abcdef01234567********")):
            with self.subTest(k):
                self.assertEqual(_redact({"licenseKey": k})["licenseKey"], want)
                self.assertEqual(_redact({"licenseName": k})["licenseName"], want)

    def test_an_already_redacted_license_name_is_shown_as_hidden_not_as_the_redaction_marker(self):
        """QA #49 확인 N3: licenseName 이 키 모양이라 redact 가 "***REDACTED***" 로 바꾸면 표에 그 문자열이 나갔다.
        이제 키도 뒤쪽만 가린다(2026-10-21 사용자 결정) -- 표식 문자열은 어디에도 나가지 않는다."""
        for key, name, want in (("AB0CD-1234E-56F7G-8H9J0-K1L2M", "AB0CD-1234E-56F7G-8H9J0-K1L2M", "AB0CD-1234E-56F7G-8H9J0-*****"),
                                ("AB0CD1234E56F7G8H9J0K1L2M", "AB0CD1234E56F7G8H9J0K1L2M", "AB0CD1234E56F7G8H********"),
                                ("***REDACTED***", "***REDACTED***", "가린 값(masked)")):
            with self.subTest(name):
                svc = self._license_service(key=key, name=name)
                out = asyncio.run(svc._license_query("라이선스 정보", None))
                self.assertIn(f"| {want} · 에디션(edition) ENTERPRISE", out["reply"])
                self.assertNotIn("REDACTED", out["reply"])
                self.assertNotIn("[license key hidden]", out["reply"])
                self.assertNotRegex(out["reply"], r"K1L2M|9J0K1L2M")
        # '-' 가 섞인 모호한 이름도 같은 규칙(마지막 '-' 뒤만 '*', LMODE=dashname). 원문 경로(redact)도 같은 모양.
        for name, want in (("VCF-Enterprise-Plus", "VCF-Enterprise-****"), ("VCF-ENTERPRISE-PLUS", "VCF-ENTERPRISE-****")):
            with self.subTest(name):
                svc = self._license_service(key="AB0CD-1234E-56F7G-8H9J0-K1L2M", name=name)
                out = asyncio.run(svc._license_query("라이선스 정보", None))
                self.assertIn(f"| {want} · 에디션(edition) ENTERPRISE", out["reply"])
                self.assertNotIn("AB0CD", out["reply"])
                self.assertEqual(redact({"licenseName": name, "licenseKey": "AB0CD-1234E-56F7G-8H9J0-K1L2M"}),
                                 {"licenseName": want, "licenseKey": "AB0CD-1234E-56F7G-8H9J0-*****"})

    def test_the_license_type_and_iso_dates_in_alert_messages_are_kept(self):
        """QA #49 L1: "The license of type NSX Data Center Enterprise Plus …" 의 유형이 "-", "expires on 2026-12-20" 의
        만료일이 "-" 로 버려졌다. 키는 여전히 가린다."""
        syms = [{"resourceId": "nsx", "message": "NSX alarm license_is_about_to_expire: The license of type NSX Data Center "
                                                 "Enterprise Plus is about to expire on Dec 15, 2026."},
                {"resourceId": "node", "message": "License key 1A2B3-4C5D6-7E8F9-0G1H2-3J4K5 for vCenter ks-vc01 "
                                                  "(10.10.20.5) expires on 2026-12-20"},
                {"resourceId": "proxy", "message": "License for host esx09 expires on December 3, 2026"},
                # 가린 키 뒤의 5자 낱말("about")을 여섯째 묶음으로 읽어 라이선스 칸에 붙였다.
                {"resourceId": "cl", "message": "License AB1CD-EF2GH-IJ3KL-MN4OP-QR5ST about to expire on Jan 5, 2027"}]
        svc = self._license_service(syms=syms)
        out = asyncio.run(svc._license_query("현재 라이선스 내역 알려줘", None))
        self.assertIn("| ks-nsx9-mgr-01 | NSX Data Center Enterprise Plus | 2026-12-15", out["reply"])
        # 메시지가 말한 제품(여기서는 vCenter 와 그 이름)을 가린 키와 함께 쓴다(독립 QA #49 M2).
        self.assertIn("| VCF Operations Node-ks-ops | vCenter ks-vc01 (10.10.20.5) · 1A2B3-4C5D6-7E8F9-0G1H2-***** | 2026-12-20",
                      out["reply"])
        self.assertNotIn("3J4K5", out["reply"])
        self.assertIn("| VCF Operations Cloud Proxy-ks-collector | - | 2026-12-03", out["reply"])
        wide = asyncio.run(self._license_service(syms=syms)._license_query("현재 라이선스 내역 알려줘", 2800))
        self.assertIn("| VCF Operations Cluster-ks-ops | AB1CD-EF2GH-IJ3KL-MN4OP-***** | 2027-01-05", wide["reply"])
        self.assertNotIn("1A2B3-4C5D6-7E8F9-0G1H2-3J4K5", out["reply"])
        day = ToolService._license_msg_day
        import datetime as _d
        self.assertEqual(day("expires 2027/01/05 for esx01"), _d.date(2027, 1, 5))
        self.assertEqual(day("expires on 5 Jan 2027"), _d.date(2027, 1, 5))
        self.assertIsNone(day("expires on 03/04/2027"))              # 일·월 순서를 모르면 짓지 않는다
        self.assertIsNone(day("host 10.10.20.5 port 27000"))

    def test_an_edition_failure_an_empty_info_and_an_unread_alert_side_are_said(self):
        """QA #49 L2: 에디션 조회 실패가 말없이 빠졌고, 200 빈 본문은 "라이선스 1건 | - | -", 알림 op 가 없는 스펙에서도
        "라이선스 만료 알림 0건" 이라고 썼다(읽지 않았다)."""
        svc = self._license_service(edition_status=500)
        out = asyncio.run(svc._license_query("라이선스 정보", None))
        self.assertIn("Evaluation · 에디션 조회 실패(edition query failed)", out["reply"])
        svc = self._license_service(info={})
        out = asyncio.run(svc._license_query("라이선스 정보", None))
        first = out["reply"].splitlines()[0]
        self.assertIn("Operations 자신의 라이선스 정보 없음(licensing/info 가 빈 응답)", first)
        self.assertIn("라이선스 정보 없음(빈 응답, empty licensing/info)", out["reply"])
        self.assertIn("진행 중인 라이선스 만료 알림 2건의 대상에서 본 라이선스 2건", first)   # Operations 줄은 세지 않는다
        self.assertNotIn("Operations 자신 +", first)
        self.assertNotIn("| - | - |", out["reply"])
        svc = self._license_service(no_alert_op=True)
        out = asyncio.run(svc._license_query("라이선스 정보", None))
        first = out["reply"].splitlines()[0]
        self.assertIn("라이선스 알림은 읽지 않음(alert query API not in this spec)", first)
        self.assertNotIn("0건", first)
        self.assertNotIn("alerts/query", out["used"]["op_id"])

    def test_a_cut_license_table_says_how_many_of_how_many(self):
        """QA #49 L3: "표는 4줄만(showing 4)" 은 몇 건 중인지 말하지 않았다."""
        syms = [{"resourceId": f"h{i}", "message": f"License about to expire on Jan {i + 1}, 2027 for host esx{i:02d}"}
                for i in range(8)]
        svc = self._license_service(syms=syms)
        out = asyncio.run(svc._license_query("현재 라이선스 내역 알려줘", 1000))
        self.assertLessEqual(wire_len(out), 1000)
        m = re.search(r"라이선스 (\d+)건 중 (\d+)건 표시\(showing \2 of \1\)", out["reply"])
        self.assertIsNotNone(m, out["reply"][:300])
        self.assertEqual(m.group(1), "9")
        self.assertNotIn("표는", out["reply"])

    def test_license_list_gives_what_operations_knows_and_says_what_it_does_not(self):
        """2026-10-21 bvx-merged: "현재 라이선스 내역 알려줘" 가 no route 였고 모델이 "vCenter 라이선스 알려줘 라고
        요청하라" 를 지어냈다. Operations 자신의 라이선스와 라이선스 만료 알림의 대상을 한 표로."""
        svc = self._license_service()
        out = asyncio.run(svc._license_query("현재 라이선스 내역 알려줘", None))
        first = out["reply"].splitlines()[0]
        self.assertIn("Operations 가 아는 라이선스 2건", first)        # 같은 만료 시각의 알림은 같은 라이선스
        # 도구 이름은 사용자에게 보이는 줄에 없다(B 리뷰 L1).
        self.assertIn("vCenter·ESXi 라이선스는 vCenter 에서, NSX 라이선스는 NSX 에서 조회", first)
        self.assertNotIn("vcenter_query", first)
        self.assertIn("| VCF Operations (이 인스턴스, this instance) | Evaluation · 에디션(edition) ENTERPRISE | 2026-12-15", out["reply"])
        self.assertIn("만료 알림 진행 중(expiry alert active, 대상 Unlicensed Group)", out["reply"])
        # 159(2026-10-22): 머리의 "알림 2건" 과 표의 알림 줄 수가 맞지 않았다 -- 합친 것을 머리에 적는다.
        self.assertIn("그중 1건(Unlicensed Group)은 Operations 자신의 라이선스 알림이라 첫 줄에 합침", first)
        self.assertIn("| ks-nsx9-mgr-01 | Evaluation Mode | 2026-12-15", out["reply"])
        self.assertNotIn("| Unlicensed Group |", out["reply"])            # 따로 한 줄이 아니라 첫 줄에 합침
        self.assertLessEqual(wire_len(out), 1000)

    def test_different_products_on_one_object_are_not_merged(self):
        """독립 QA #49 M2: "License for VMware vSphere 8 Enterprise Plus will expire" 와 "… vSAN Enterprise …" 가 같은
        대상·같은 날이라 "-" 한 줄로 합쳐졌다. 제품을 쓰고, 키·유형·제품이 다 없으면 묶지 않는다."""
        syms = [{"resourceId": "node", "message": "License for VMware vSphere 8 Enterprise Plus will expire on Dec 20, 2026"},
                {"resourceId": "node", "message": "License for VMware vSAN Enterprise will expire on Dec 20, 2026"},
                {"resourceId": "proxy", "message": "License key AB0CD-1234E-56F7G-8H9J0-K1L2M for VMware vSphere 8 "
                                                   "Enterprise Plus expires on Dec 20, 2026"},
                {"resourceId": "cl", "message": "License key AB1CD-EF2GH-IJ3KL-MN4OP-QR5ST for VMware vSphere 8 "
                                                "Enterprise Plus expires on Dec 20, 2026"},
                {"resourceId": "lic", "message": "License will expire on Dec 20, 2026"},
                {"resourceId": "nsx", "message": "License will expire on Dec 20, 2026"}]
        svc = self._license_service(syms=syms)
        out = asyncio.run(svc._license_query("현재 라이선스 내역 알려줘", 2800))
        self.assertIn("Operations 가 아는 라이선스 7건", out["reply"])     # Ops + 제품 2 + 키 2 + 알 수 없는 2
        self.assertIn("| VMware vSAN Enterprise |", out["reply"])
        self.assertIn("| VMware vSphere 8 Enterprise Plus |", out["reply"])
        self.assertIn("VMware vSphere 8 Enterprise Plus · AB0CD-1234E-56F7G-8H9J0-*****", out["reply"])
        self.assertNotRegex(out["reply"], r"K1L2M|QR5ST")

    def test_an_empty_past_window_says_its_window_and_nothing_about_ongoing(self):
        """독립 QA #49 H1: 빈 결과 답이 "지난 7일 0건 … 진행 중인 것도 0건" 으로 굳어 있었다 -- "어제", "지난 분기" 에도,
        진행 중인 알림을 읽지 않은 과거 기간에도."""
        for q in ("어제 라이선스 알림 있어?", "지난 분기 라이선스 알림 상세", "지난달 NTP 알림 원인", "지난 30일 라이선스 알림 왜 떴어?"):
            with self.subTest(q):
                svc, _ = self._detail_service()
                inner = svc.invoke_api

                async def none(op_id, _inner=inner, **kw):
                    if op_id == "post_suite_api_api_alerts_query":
                        return {"data": []}
                    return await _inner(op_id, **kw)
                svc.invoke_api = none
                out = asyncio.run(svc._shared_routes(q, budget=2800))
                self.assertIsNotNone(out)
                reply = out.get("reply") or ""
                self.assertNotIn("지난 7일 0건", reply)
                if "30일" in q:
                    self.assertIn("지난 30일 0건", reply)
                    self.assertIn("진행 중인 것도 0건", reply)
                else:
                    self.assertNotIn("진행 중인 것도 0건", reply)

    def test_a_license_question_naming_another_product_goes_to_that_product(self):
        """관리자 결정 2026-10-22(#52): 제품을 말한 라이선스 질문은 그 제품의 도구로. Operations 표로 답하면 그 제품의
        라이선스가 없는 표가 답처럼 읽혔다. 게이트웨이 post_route 가 넘기는 모양(not_available_yet + redirect)."""
        for q, name, tool in (("vCenter 라이선스", "", "vcenter_query"), ("ESXi 라이선스 만료", "", "vcenter_query"),
                              ("vSAN 라이선스", "", "vcenter_query"), ("vSphere license info", "", "vcenter_query"),
                              ("esx08 라이선스", "", "vcenter_query"), ("라이선스 보여줘", "esx08.rainbow.lab", "vcenter_query"),
                              ("호스트 라이선스 현황", "", "vcenter_query"), ("NSX 라이선스", "", "nsx_query"),
                              ("nsx license expiration", "", "nsx_query")):
            with self.subTest(q):
                svc = self._license_service()
                out = asyncio.run(svc._shared_routes(q, name=name))
                self.assertEqual(out.get("redirect"), "other_tool")
                self.assertEqual(out.get("other_tool"), tool)
                self.assertEqual(out.get("error"), "not_available_yet")
                # 게이트웨이 owner_tool 은 "vCenter…" -> vcenter_query, "NSX…" -> nsx_query 로 읽는다.
                self.assertTrue(out["owner"].lower().startswith(tool.split("_")[0]))
                # 사용자에게 보이는 문장에 도구 이름이 없다(B 리뷰 L1); note 에는 있다.
                self.assertNotIn("_query", out["fallback_reply"])
                self.assertIn(tool, out["note"])
        # B 리뷰 M1: Operations·NSX 자신의 FQDN, localhost, DLS 호스트는 vCenter 로 가지 않는다.
        for q, name, stays in (("vcf-ops.rainbow.lab 라이선스", "", True), ("ops01.rainbow.lab 라이선스 만료일", "", True),
                               ("localhost 라이선스", "", True), ("nvidia-dls-host 라이선스 서버 상태", "", True),
                               ("nsxmgr01.rainbow.lab 라이선스", "", False)):
            with self.subTest(q):
                svc = self._license_service()
                out = asyncio.run(svc._shared_routes(q, name=name))
                if stays:
                    self.assertNotEqual(out.get("other_tool"), "vcenter_query", out)
                    self.assertIn("Operations 가 아는 라이선스", out.get("reply", ""), out)
                else:
                    self.assertEqual(out.get("other_tool"), "nsx_query", out)
        # B 리뷰 M2: 두 제품을 말하면 둘 다 부르라고 한다.
        svc = self._license_service()
        out = asyncio.run(svc._shared_routes("vCenter 와 NSX 라이선스 만료일"))
        self.assertEqual(out.get("other_tool"), "vcenter_query")
        self.assertIn("vcenter_query and then nsx_query", out["note"])
        self.assertIn("vCenter·NSX", out["fallback_reply"])
        for q in ("Operations 라이선스 에디션", "라이선스 목록", "현재 라이선스 내역 알려줘", "VCF 라이선스 정보",
                  "라이선스 만료일 언제야?"):
            with self.subTest(q):
                svc = self._license_service()
                out = asyncio.run(svc._shared_routes(q))
                self.assertIn("Operations 가 아는 라이선스", out["reply"])
                self.assertIn("| 대상(Object) | 라이선스(License) | 만료(Expires) | 출처(Source) |", out["reply"])

    def test_a_real_license_key_from_licensing_info_is_hidden(self):
        svc = self._license_service(key="AB1CD-EF2GH-IJ3KL-MN4OP-QR5ST")
        out = asyncio.run(svc._license_query("라이선스 정보", None))
        self.assertNotIn("QR5ST", out["reply"])
        self.assertIn("AB1CD-EF2GH-IJ3KL-MN4OP-*****", out["reply"])

    def test_a_failed_license_read_is_said(self):
        svc = self._license_service(info_status=500)
        out = asyncio.run(svc._license_query("라이선스 정보", None))
        self.assertIn("라이선스 조회 실패(license query failed)", json.dumps(out, ensure_ascii=False))

    def test_an_expired_or_unlicensed_operations_license_is_said_as_such(self):
        """QA 2026-10-21: 만료된 라이선스가 "0일 남음" 으로, licensed=false 가 아무 표시 없이 나갔다."""
        import time as _t
        svc = self._license_service(expires=int(_t.time() * 1000) - 3 * 86_400_000, licensed=False)
        out = asyncio.run(svc._license_query("라이선스 정보", None))
        self.assertIn("만료됨, expired 3일 지남", out["reply"])
        self.assertIn("licensed=false(라이선스 꺼짐, not licensed)", out["reply"])
        # "50일 남음" also contains "0일 남음"; only a bare zero is the bug this guards. On the Operations line only: the
        # fixture's two alerts expire on a fixed day (Dec 15, 2026), and on that day their own lines truthfully say
        # "0일 남음" -- the whole-reply check failed every deploy and CI run of 2026-12-15 (159 run 49320437402).
        ops_line = next((line for line in out["reply"].splitlines() if line.startswith("| VCF Operations")), None)
        self.assertIsNotNone(ops_line, out["reply"])
        self.assertNotRegex(ops_line, r"(?<!\d)0일 남음")

    def test_the_alert_day_is_the_kst_day_of_the_utc_time_in_the_message(self):
        """#1074 QA P3-1: "Dec 15, 2026 11:00:00 PM" (UTC) 은 KST 로 12-16 08:00 인데 12-15 로 읽었다."""
        import datetime as _d
        day = ToolService._license_msg_day
        self.assertEqual(day("The expiration date is Dec 15, 2026 11:00:00 PM"), _d.date(2026, 12, 16))
        self.assertEqual(day("The expiration date is Dec 14, 2026 10:30:00 PM"), _d.date(2026, 12, 15))
        self.assertEqual(day("The expiration date is Dec 15, 2026 11:16:54 AM"), _d.date(2026, 12, 15))   # the lab's
        self.assertEqual(day("The expiration date is Dec 15, 2026 2:59:59 PM"), _d.date(2026, 12, 15))
        self.assertEqual(day("The expiration date is Dec 15, 2026 3:00:00 PM"), _d.date(2026, 12, 16))
        # A's review of #1079: the day is moved by the first date's time whatever the words around it say.
        for text in ("License valid until Dec 15, 2026 11:00:00 PM", "License will expire soon. End date: Dec 15, 2026 11:00:00 PM",
                     "On Dec 15, 2026 11:00:00 PM the license expires", "라이선스가 Dec 15, 2026 11:00:00 PM 에 만료됩니다"):
            self.assertEqual(day(text), _d.date(2026, 12, 16), text)
        # no time: the written date stands; a later time in the sentence does not move an earlier bare date
        self.assertEqual(day("about to expire on Dec 15, 2026."), _d.date(2026, 12, 15))
        self.assertEqual(day("expires on Dec 15, 2026. Raised Dec 1, 2026 11:00:00 PM"), _d.date(2026, 12, 15))

    def test_a_license_that_expires_today_is_said_as_today(self):
        import datetime as _d
        kst = _d.timezone(_d.timedelta(hours=9))
        now = _d.datetime.now(kst)
        # The day itself is two answers by the time (A's review of #1074, P3): still to come, or already past -- the
        # day's two ends, either side of the 14:00 KST the clock is pinned at (setUp).
        for days, hour, want in ((0, 23, "오늘 만료, expires today"), (0, 0, "오늘 만료됨, expired today"),
                                 (1, 12, "1일 남음, days left"), (-1, 12, "만료됨, expired 1일 지남")):
            end = (now + _d.timedelta(days=days)).replace(hour=hour, minute=59 if hour == 23 else 0,
                                                          second=59 if hour == 23 else 0, microsecond=0)
            svc = self._license_service(expires=int(end.timestamp() * 1000))
            out = asyncio.run(svc._license_query("라이선스 정보", None))
            line = next((x for x in out["reply"].splitlines() if x.startswith("| VCF Operations")), None)
            self.assertIsNotNone(line, out["reply"])
            self.assertIn(f"{end:%Y-%m-%d} ({want})", line, days)
            self.assertNotRegex(line, r"(?<!\d)0일 남음")

    def test_an_alert_row_whose_time_today_has_passed_is_said_as_expired(self):
        """A's review of #1074, P3: the alert message carries the time (UTC) too. A bare date says the day only.
        The clock is pinned at 14:00 KST today (setUp), so "past" and "to come" are an hour either side of it."""
        import datetime as _d
        kst = _d.timezone(_d.timedelta(hours=9))
        now = _d.datetime.now(kst)
        key = "AB1CD-EF2GH-IJ3KL-MN4OP-QR5ST"

        def msg(when, who, lead="The expiration date is "):
            when = when.astimezone(_d.timezone.utc)
            stamp = f"{when:%b} {when.day}, {when.year} {when.hour % 12 or 12}:{when:%M:%S} {'AM' if when.hour < 12 else 'PM'}"
            return {"resourceId": who, "message": f"License will expire soon. The license about to expire is {key}. {lead}{stamp}"}

        def line(syms):
            far = int((now + _d.timedelta(days=90)).timestamp() * 1000)
            out = asyncio.run(self._license_service(expires=far, syms=syms)._license_query("현재 라이선스 내역 알려줘", None))
            found = [x for x in out["reply"].splitlines() if "알림(alert) 메시지" in x]
            self.assertEqual(len(found), 1, out["reply"])
            return found[0]
        past, soon = now - _d.timedelta(hours=1), now + _d.timedelta(hours=1)
        self.assertIn("(오늘 만료됨, expired today)", line([msg(past, "a")]))
        self.assertIn("(오늘 만료, expires today)", line([msg(soon, "a")]))
        # One line for two nodes: expired only when the latest has passed, whichever came first (#1079 QA P3-1).
        for pair in ([msg(past, "a"), msg(soon, "b")], [msg(soon, "a"), msg(past, "b")]):
            self.assertIn("(오늘 만료, expires today)", line(pair))
        self.assertIn("(오늘 만료됨, expired today)", line([msg(past, "a"), msg(past - _d.timedelta(hours=1), "b")]))
        # One with no time in the line and the time is not known (P3-2); a time that is not the expiry's is none (P3-3).
        bare = {"resourceId": "b", "message": f"License will expire soon. The license about to expire is {key}. "
                                              f"The expiration date is {now:%b} {now.day}, {now.year}"}
        for pair in ([msg(past, "a"), bare], [bare, msg(past, "a")]):
            self.assertIn("(오늘 만료, expires today)", line(pair))
        # Until #1153 this row read "(오늘 만료, expires today)": the raise day was written as the expiry. A raise time is no
        # expiry, so the cell is "-" -- still never "expired" (P3-3).
        raised = line([msg(past, "a", lead="Raised at ")])
        self.assertIn("| - | Operations 알림(alert) 메시지 |", raised)
        self.assertNotRegex(raised, "만료됨|오늘 만료")

    def test_an_alert_is_folded_into_the_operations_line_only_when_surely_the_same(self):
        """QA 2차: 대상 이름("group")과 날짜만으로 합쳤더니 다른 제품·다른 키의 라이선스까지 합쳐 적게 셌다.
        시각이 맞거나 키가 같을 때만 합치고, 아니면 따로 둔다. 같은 키·같은 날의 여러 노드는 한 줄로 묶는다."""
        nsx = "NSX alarm license_is_about_to_expire: The Evaluation Mode license is about to expire on Dec 15, 2026."
        syms = [{"resourceId": "lic", "message": "License will expire soon. The license about to expire is "
                                                 "AB1CD-EF2GH-IJ3KL-MN4OP-QR5ST. The expiration date is Dec 15, 2026"},
                {"resourceId": "cl", "message": "License will expire soon. The license about to expire is "
                                                "ZZ9ZZ-YY8YY-XX7XX-WW6WW-VV5VV. The expiration date is Dec 15, 2026"},
                {"resourceId": "nsx", "message": nsx}, {"resourceId": "node", "message": nsx}]
        svc = self._license_service(syms=syms)
        out = asyncio.run(svc._license_query("현재 라이선스 내역 알려줘", None))
        self.assertIn("Operations 가 아는 라이선스 4건", out["reply"])     # Ops + 키 다른 둘 + NSX(노드 둘 묶음)
        self.assertIn("Unlicensed Group", out["reply"])
        self.assertIn("외 1(+1)", out["reply"])
        self.assertNotRegex(out["reply"], r"QR5ST|VV5VV")
        # 키 비교로는 합치지 않는다 -- 실제 경로에서는 licenseKey 가 redact 로 가려져 늘 달랐다(QA 3차).
        svc = self._license_service(key="AB1CD-EF2GH-IJ3KL-MN4OP-QR5ST", syms=syms[:1])
        out = asyncio.run(svc._license_query("현재 라이선스 내역 알려줘", None))
        self.assertIn("Operations 가 아는 라이선스 2건", out["reply"])

    def test_no_license_alert_is_said_not_turned_into_other_alerts(self):
        """QA 3차: 라이선스 알림이 0건이면 일반 알림 경로가 받아 GPU·NIC 알림 4건을 "알람 4건" 으로 냈다."""
        svc, _ = self._detail_service()
        inner = svc.invoke_api

        async def no_lic(op_id, **kw):
            out = await inner(op_id, **kw)
            if op_id == "post_suite_api_api_alerts_query":
                out = {"data": [a for a in out["data"] if "License" not in a["alertDefinitionName"]]}
            return out
        svc.invoke_api = no_lic
        out = asyncio.run(svc._alert_detail_query("라이선스 만료 알림 몇 건?", None))
        self.assertIn("'라이선스' 관련 알림 지난 7일 0건", out["reply"])
        self.assertNotIn("NTP", out["reply"])
        # QA 4차: 알림을 묻지 않고 만료만 물으면 알림 0건이 아니라 라이선스 표(만료일)로 넘긴다.
        for q in ("어떤 라이선스가 곧 만료돼?", "which license expires?", "라이선스 만료 자세히"):
            with self.subTest(q):
                self.assertIsNone(asyncio.run(svc._alert_detail_query(q, None)))

    def test_a_license_server_vm_name_is_not_a_license_question(self):
        """QA 3차: "license-server01 VM 알람 있어?" 에 그 VM 알림 대신 라이선스 알림을 냈다."""
        svc, _ = self._detail_service()
        for q in ("license-server01 VM 알람 있어?", "nvidia-license-01 알림 보여줘", "dls-license-vm 경고 몇 건?"):
            with self.subTest(q):
                self.assertFalse(svc._asks_license_alert(q))
                self.assertFalse(svc._asks_license(q))
        self.assertIsNone(asyncio.run(svc._alert_detail_query("nvidia-license-01 알림 왜 떠?", None)))
        # QA 4차: 경계를 \w 로 보아 한글 조사 붙은 license·복수형 licenses 까지 빠졌다.
        for q in ("license가 언제 만료돼?", "license는 뭐 쓰고 있어?", "VCF license를 확인해줘", "licenses 보여줘",
                  "show licenses"):
            with self.subTest(q):
                self.assertTrue(svc._asks_license(q))
        self.assertTrue(svc._asks_license_alert("licenses alert"))

    def test_license_alert_questions_list_only_license_alerts(self):
        """QA 2차: "라이선스 만료 알림 몇 건?" 을 일반 알림 경로로 넘겼더니 GPU·NIC 까지 "알람 6건" 이 나갔다."""
        svc, _ = self._detail_service()
        for q in ("라이선스 만료 알림 몇 건?", "license alarm", "라이선스 경고 없어?"):
            with self.subTest(q):
                self.assertTrue(svc._asks_license_alert(q))
                out = asyncio.run(svc._alert_detail_query(q, None))
                self.assertIn("'라이선스' 관련 알림(지난 7일) 2개" if "라이선스" in q else "License", out["reply"])
                self.assertNotIn("NTP", out["reply"])

    def test_licensing_info_key_is_redacted_on_any_route(self):
        """QA 2차: licenseKey 는 "key" 와 이름이 달라 원래 경로("라이선스 할당 현황")에서 원문이 나갔다."""
        from product_mcp.api_client import redact
        self.assertEqual(redact({"licenseKey": "AB1CD-EF2GH-IJ3KL-MN4OP-QR5ST"})["licenseKey"], "AB1CD-EF2GH-IJ3KL-MN4OP-*****")
        self.assertEqual(redact({"licenseKey": "Evaluation"})["licenseKey"], "Evaluation")
        self.assertEqual(redact({"licenseKey": "Evaluation Mode"})["licenseKey"], "Evaluation Mode")   # QA 3차
        # 띄어쓰기가 든 값은 키가 아니다(2026-10-21 사용자 결정).
        self.assertEqual(redact({"licenseKey": "ABCDE FGHIJ KLMNO PQRST UVWXY"})["licenseKey"], "ABCDE FGHIJ KLMNO PQRST UVWXY")

    def test_alert_and_password_questions_are_left_to_their_routes(self):
        """QA 2026-10-21: "라이선스 만료 알림 몇 건?" 을 라이선스 표가 "2건" 으로, "비밀번호랑 라이선스 만료" 는
        비밀번호 쪽이 사라진 채 답했다."""
        svc, _ = self._detail_service()
        for q in ("라이선스 만료 알림 몇 건?", "License will soon expire 알림 언제부터야?", "라이선스 관련 알림 있어?",
                  "비밀번호랑 라이선스 만료 알려줘"):
            with self.subTest(q):
                self.assertFalse(svc._asks_license(q))
        for q in ("라이선스 만료일 어떻게 돼?", "라이선스 등록 현황", "라이선스 적용 상태 확인해줘",
                  # QA 2차: 현황 질문이 원래 경로(노드 상태, licensing/info 원문)로 갔다.
                  "라이선스 등록 여부", "라이선스 등록 상태", "라이선스 할당 현황", "라이선스 적용됐어?", "라이선스 계정 정보",
                  # QA 3차
                  "등록된 라이선스 목록", "할당된 라이선스 보여줘", "라이선스 등록되었는지 확인", "license assigned?"):
            with self.subTest(q):
                self.assertTrue(svc._asks_license(q))

    def test_a_letters_only_license_key_is_hidden(self):
        """QA 2026-10-21: 글자와 공백만으로 된 키가 그대로 나갔다 -- 그대로 두는 것은 짧은 낱말 하나뿐."""
        # 띄어 쓴 꼴은 키로 보지 않는다(2026-10-21 사용자 결정) -- 구분자 없는 글자만 키는 앞 5자만 남긴다.
        for key in ("ABCDEFGHIJKLMNOPQRSTUVWXY",):
            with self.subTest(key):
                svc = self._license_service(key=key)
                out = asyncio.run(svc._license_query("라이선스 정보", None))
                self.assertNotIn("UVWXY", out["reply"])
                self.assertIn("*****", out["reply"])

    def test_license_usage_questions_are_told_usage_is_not_in_the_api(self):
        svc = self._license_service()
        out = asyncio.run(svc._license_query("라이선스 사용량 코어 수", None))
        self.assertIn("사용량·코어 수는 이 API 에 없음", out["reply"])

    def test_license_how_to_and_why_questions_stay_with_the_docs(self):
        svc, _ = self._detail_service()
        for q in ("라이선스가 vCenter 에 할당이 안 되는데 왜 그래?", "라이선스 입력 방법", "license assign how to"):
            with self.subTest(q):
                self.assertFalse(svc._asks_license(q))
        for q in ("현재 라이선스 내역 알려줘", "라이선스 만료일 언제야?", "어떤 라이선스 쓰고 있어?", "license info"):
            with self.subTest(q):
                self.assertTrue(svc._asks_license(q))

    def test_an_unnamed_object_does_not_flip_the_judgment_to_one_machine(self):
        """QA 2차: 두 장비 중 하나가 이름을 못 찾는(없어진) 객체면 "Node 한 대만 -> 그 장비 쪽" 으로 뒤집혔다."""
        svc, _ = self._detail_service()
        inner = svc.invoke_api

        async def gone(op_id, query=None, **kw):
            if op_id == "getResources":
                return {"data": [{"id": r, "name": n} for r, n in (("cl", "VCF Operations Cluster-ks-ops"),
                                                                   ("node", "VCF Operations Node-ks-ops"))
                                 if r in query["resourceId"]]}
            return await inner(op_id, query=query, **kw)
        svc.invoke_api = gone
        out = asyncio.run(svc._alert_detail_query("NTP Servers are not reachable 알림 상세", None))
        self.assertNotIn("한 대만", out["reply"])
        self.assertIn("판단 보류(not judged)", out["reply"])

    def test_the_alert_said_as_popping_up_still_reaches_the_detail(self):
        """QA 2차: "NTP 왜 자꾸 떠?", "NTP unreachable 원인" 이 no_match 였다."""
        for q in ("NTP 왜 자꾸 떠?", "NTP 왜 계속 떠?", "NTP unreachable 원인", "NTP 뜨는 이유"):
            with self.subTest(q):
                svc, _ = self._detail_service()
                out = asyncio.run(svc._alert_detail_query(q, None))
                self.assertIn("NTP Servers are not reachable", out["reply"])

    def test_a_truncation_note_is_said_once(self):
        """QA 2차: 두 번 읽는 증상 조회가 같은 "N건 중 M건만 읽음" 을 두 번 붙였다."""
        svc, _ = self._detail_service()
        inner = svc.invoke_api

        async def many(op_id, **kw):
            out = await inner(op_id, **kw)
            if op_id == "querySymptoms":
                out["data"]["pageInfo"] = {"totalCount": 4321}
            return out
        svc.invoke_api = many
        out = asyncio.run(svc._alert_detail_query("NTP 알림의 상세 정보 보여줘", None))
        self.assertEqual(out["reply"].count("건만 읽음(truncated)"), 1)

    def test_license_keys_are_hidden_in_any_shape_but_the_date_stays(self):
        """QA 2026-10-21: 소문자·공백 구분·끝 묶음만 가린 꼴·6묶음 키가 그대로 나갔다."""
        hide = ToolService._hide_license_key
        for msg in ("The license about to expire is ab1cd-ef2gh-ij3kl-mn4op-qr5st. The expiration date is Dec 15, 2026",
                    "The license about to expire is AB1CD-EF2GH-IJ3KL-MN4OP-*****. The expiration date is Dec 15, 2026",
                    "The license about to expire is AB1CD-EF2GH-IJ3KL-MN4OP-QR5ST-UV6WX. The expiration date is Dec 15, 2026",
                    "The license about to expire is AB1CDEF2GHIJ3KLMN4OP. The expiration date is Dec 15, 2026"):
            with self.subTest(msg):
                out = hide(msg)
                # 뒤쪽만 가린다: 구분자가 있으면 마지막 묶음, 없으면 앞 5자만 남긴다(2026-10-21 사용자 결정).
                self.assertRegex(out, r"(?i)ab1cd[-* a-z0-9]*\*{5}")
                tail = "UV6WX" if "UV6WX" in msg else "EF2GHIJ3KLMN4OP" if "AB1CDEF2GH" in msg else "QR5ST"
                self.assertNotIn(tail.lower(), out.lower())
                self.assertIn("Dec 15, 2026", out)
        # 평가판 문장의 만료일과 보통 문장은 건드리지 않는다.
        nsx = "NSX alarm license_is_about_to_expire: The Evaluation Mode license is about to expire on Dec 15, 2026."
        self.assertEqual(hide(nsx), nsx)
        self.assertEqual(hide("check about which hosts there today"), "check about which hosts there today")
        # QA 3차: "license" 낱말이 없는 키 메시지, 숫자만인 키가 샜다.
        for msg in ("Product key AB1CD-EF2GH-IJ3KL-MN4OP-QR5ST expires soon",
                    "NSX license 12345-67890-12345-67890-12345 expires"):
            with self.subTest(msg):
                self.assertIn("-*****", hide(msg))
                self.assertNotRegex(hide(msg), r"QR5ST|67890-12345 ")
        # 라이선스와 상관없는 이벤트 메시지는 건드리지 않는다(QA 2차: 호스트 이름·포트 번호까지 가렸다,
        # QA 4차: "key" 낱말이 든 메시지에서 호스트 이름·빌드·포트가 사라졌다).
        for msg in ("esx01 esx02 esx03 esx04 are in maintenance", "port 10001 10002 10003 10004 is open",
                    "build 24305 24306 24307 24308 installed",
                    "SSH host key changed for esx01 esx02 esx03 esx04 at 10:00:00",
                    "API key rotated. build 24305 24306 24307 24308 installed",
                    "Key provider kms01 kms02 kms03 kms04 unreachable"):
            with self.subTest(msg):
                self.assertEqual(hide(msg), msg)

    def test_a_named_object_scopes_the_alert_detail_and_says_so_first(self):
        """QA #44 M1: "esx08 NTP 알림 왜 떠?", name="esx08", ops_get_metric(name="esx08.rainbow.lab") 이 Ops 전체 NTP
        알림으로 답했고 판단은 "esx09 한 대만" 을 탓했다."""
        for q, nm in (("esx08 NTP 알림 왜 떠?", ""), ("NTP 알림 상세", "esx08"), ("NTP 알림 왜 떠?", "esx08.rainbow.lab")):
            with self.subTest(q=q, name=nm):
                svc, _ = self._detail_service(host_ntp=True)
                out = asyncio.run(svc._alert_detail_query(q, None, nm))
                first = out["reply"].splitlines()[0]
                self.assertTrue(first.startswith("대상(Scope): esx08.rainbow.lab(호스트)"), first)
                self.assertIn("알림·증상 0건", first)
                self.assertNotIn("esx09", out["reply"])
                self.assertNotIn("판단", out["reply"])
        # 같은 이름 인자를 ops_get_metric 처럼 _shared_routes 로 넘겨도.
        svc, _ = self._detail_service(host_ntp=True)
        out = asyncio.run(svc._shared_routes("NTP 알림 왜 떠?", "esx08.rainbow.lab", None))
        self.assertTrue(out["reply"].startswith("대상(Scope): esx08.rainbow.lab"), out["reply"][:120])
        # 클러스터를 대면 그 아래 호스트의 알림까지(알림이 하위 객체에 걸린다), Ops 노드의 알림은 범위 밖으로 센다.
        svc, _ = self._detail_service(host_ntp=True)
        out = asyncio.run(svc._alert_detail_query("NTP Servers are not reachable 알림 상세", None, "ks-mgmt-cl01"))
        first = out["reply"].splitlines()[0]
        self.assertTrue(first.startswith("대상(Scope): ks-mgmt-cl01(클러스터) 와 하위 객체 2개 기준."), first)
        self.assertIn("'NTP Servers are not reachable' 알림·증상 0건", first)
        self.assertIn("Ops 전체로는 다른 객체에서 NTP Servers are not reachable 12번 발생", first)
        self.assertNotIn("VCF Operations Node-ks-ops", out["reply"])
        svc, _ = self._detail_service(host_ntp=True)
        out = asyncio.run(svc._alert_detail_query("ks-mgmt-cl01 NTP 알림 상세", None))
        self.assertIn("ESXi host NTP time is out of sync(WARNING)", out["reply"])
        self.assertIn("| esx09.rainbow.lab |", out["reply"])
        self.assertNotIn("| VCF Operations Node-ks-ops |", out["reply"])
        # 찾지 못한 이름은 말없이 버리지 않는다.
        svc, _ = self._detail_service(host_ntp=True)
        out = asyncio.run(svc._alert_detail_query("esx99 NTP 알림 상세", None))
        self.assertTrue(out["reply"].startswith("대상 'esx99' 을 찾지 못해 Ops 전체 기준"), out["reply"][:120])
        self.assertEqual(out["used"].get("scope"), None)

    def test_one_judgement_counts_devices_across_all_shown_alerts(self):
        """QA #44 M3: 두 알림의 증상이 같은 NTP 서버를 볼 때 "esx09 한 대만 -> 그 장비 쪽" 과 "장비 2대가 같은 대상 ->
        대상 쪽" 이 함께 나갔다(실제로는 3대)."""
        for q in ("NTP 알림 상세 정보", "esx09 NTP 알림 상세"):
            with self.subTest(q):
                svc, _ = self._detail_service(host_ntp=True)
                out = asyncio.run(svc._alert_detail_query(q, None))
                self.assertEqual(out["reply"].count("판단("), 1, out["reply"])
                self.assertIn("장비 3대가 모두 같은 대상 192.168.201.250", out["reply"])
                self.assertNotIn("한 대만", out["reply"])
        # 대상 범위로 답해도 판단은 Ops 전체 증상으로 세었다고 적는다.
        self.assertIn("판단(server rule, Ops 전체 증상 기준)", out["reply"])
        # 한 대만 본 대상은 다른 줄처럼 한국어로도 확정 못 한다고 적는다(QA #44 L3).
        svc, _ = self._detail_service(host_ntp=True)
        out = asyncio.run(svc._alert_detail_query("ESXi host NTP time is out of sync 알림 상세", None))
        self.assertIn("esx09.rainbow.lab 한 대만 192.168.201.250", out["reply"])
        self.assertIn("(Operations 만으로 확정 못 함, not confirmed)", out["reply"])

    def test_the_header_shrinks_until_the_answer_fits_the_cap(self):
        """QA #44 M2: NTP 알림 2개, 긴 FQDN 서버 5개, 객체 30개면 증상 표를 1줄로 줄여도 머리(알림 상태·판단 줄·권고)가
        그대로라 상한 1500·1000 에 1611자가 나갔다. 무엇을 뺐는지 적는다."""
        for cap in (1500, 1000):
            for q in ("NTP 알림 상세 정보", "NTP Servers are not reachable 알림 상세", "esx09 NTP 알림 상세"):
                with self.subTest(cap=cap, q=q):
                    svc, _ = self._detail_service(host_ntp=True, many=True)
                    out = asyncio.run(svc._alert_detail_query(q, cap))
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertEqual(out["reply"].count("판단("), 1)
                    self.assertIn("표시(showing", out["reply"])
        svc, _ = self._detail_service(host_ntp=True, many=True)
        out = asyncio.run(svc._alert_detail_query("NTP Servers are not reachable 알림 상세", 800))
        self.assertLessEqual(wire_len(out), 800)
        self.assertIn("상한 때문에 줄임, cut for size: 권고·KB -- 'NTP Servers are not reachable 알림 조치 방법' 으로 물으면 나옴",
                      out["reply"])

    def test_cause_and_fix_shows_every_recommendation_that_fits(self):
        """QA #44 L3: "원인과 조치 방법" 에 권고가 하나만 나갔다(조치 경로는 다섯까지)."""
        svc, _ = self._detail_service(host_ntp=True)
        out = asyncio.run(svc._alert_detail_query("ESXi host NTP time is out of sync 알림 원인과 조치 방법은?", None))
        self.assertIn("권고(Recommendation): 1) Examine connectivity", out["reply"])
        self.assertIn("2) Check the NTP service on the host", out["reply"])
        self.assertIn("3) Check the firewall rule for NTP on the host", out["reply"])
        self.assertLessEqual(wire_len(out), 1000)
        # 상세만 물으면 첫째 권고만.
        svc, _ = self._detail_service(host_ntp=True)
        out = asyncio.run(svc._alert_detail_query("ESXi host NTP time is out of sync 알림 상세", None))
        self.assertIn("권고(Recommendation): Examine connectivity", out["reply"])
        self.assertNotIn("Check the NTP service", out["reply"])

    def test_a_fuzzy_korean_match_with_no_recent_alert_goes_back_to_the_old_route(self):
        """QA #44 L2: "메모리 디스크 알림 어떤 거 있어?", "분산 스위치 설정 오류에 대해서 구체적으로 설명해봐" 가 한국어 낱말로
        맞춘 정의 하나의 "0건" 상세로 나갔다 -- 그 정의가 지난 7일에 안 떴으면 전의 길(목록·후보 고르기)로."""
        extra = [{"name": n, "resourceKindKey": k, "states": [{"severity": "WARNING", "base-symptom-set": {"symptomDefinitionIds": [s]}}]}
                 for n, k, s in (("Host memory disk swap is high", "HostSystem", "sd-swap"),
                                 ("Distributed switch configuration is out of sync", "VmwareDistributedVirtualSwitch", "sd-dvs"),
                                 ("Distributed switch MTU configuration mismatch", "VmwareDistributedVirtualSwitch", "sd-dvs2"))]
        for q in ("메모리 디스크 알림 어떤 거 있어?", "분산 스위치 설정 오류에 대해서 구체적으로 설명해봐"):
            with self.subTest(q):
                svc, _ = self._detail_service()
                inner = svc.invoke_api

                async def more(op_id, **kw):
                    out = await inner(op_id, **kw)
                    if op_id == "getAlertDefinitions":
                        out["data"]["alertDefinitions"] = out["data"]["alertDefinitions"] + extra
                    return out
                svc.invoke_api = more
                self.assertIsNone(asyncio.run(svc._alert_detail_query(q, None)))
        # 영어 이름을 그대로 말했으면 0건이어도 그 알림의 상세로 답한다.
        svc, _ = self._detail_service()
        inner2 = svc.invoke_api

        async def more2(op_id, **kw):
            out = await inner2(op_id, **kw)
            if op_id == "getAlertDefinitions":
                out["data"]["alertDefinitions"] = out["data"]["alertDefinitions"] + extra
            return out
        svc.invoke_api = more2
        out = asyncio.run(svc._alert_detail_query("Host memory disk swap is high 알림 상세", None))
        self.assertIn("지난 7일 알림 0건", out["reply"])

    def test_only_the_canonical_license_key_shape_is_hidden(self):
        """QA #44 L1: 띄어 쓴 호스트·포트·빌드·용량 숫자 줄을 가렸고, 글자만인 제품·시리얼 키는 샜다."""
        hide = ToolService._hide_license_key
        for msg in ("License usage on hosts esx01 esx02 esx03 esx04", "License server port 27000 27001 27002 27003",
                    "License build 24305 24306 24307 24308 24309", "license capacity 12345 12346 12347 12348 12349"):
            with self.subTest(msg):
                self.assertEqual(hide(msg), msg)
        for msg in ("Product key AAAAA-BBBBB-CCCCC-DDDDD-EEEEE", "serial key ABCDE-FGHIJ-KLMNO-PQRST-UVWXY",
                    "라이선스 키 AAAAA-BBBBB-CCCCC-DDDDD-EEEEE 만료", "License key 12345-67890-ABCDE-FGHIJ-KLMNO expires"):
            with self.subTest(msg):
                self.assertIn("-*****", hide(msg))
                self.assertNotRegex(hide(msg), r"EEEEE|UVWXY|-KLMNO ")

    def test_a_separator_less_license_key_in_a_message_is_hidden_but_names_and_addresses_stay(self):
        """QA #49 확인 N1: "license will expire 5 Jan 2027; key AB0CD1234E56F7G8H9J0K1L2M" 의 키가 알림 상세에 그대로
        나갔다(5x5 '-' 꼴만 보았다). 날짜·IP·호스트 이름·FQDN·NTP 대상은 그대로 둔다."""
        hide = ToolService._hide_license_key
        for msg in ("license will expire 5 Jan 2027; key AB0CD1234E56F7G8H9J0K1L2M",
                    "License AB0CD1234E56F7G8H9J0K1L2M. expires Dec 15, 2026",
                    "license key ab0cd1234e56f7g8h9j0k1l2m for esx08.rainbow.lab"):
            with self.subTest(msg):
                out = hide(msg)
                self.assertRegex(out, r"(?i)AB0CD1234E56F7G8H\*{8}")       # 구분자가 없으면 끝 8자만
                self.assertNotRegex(out, r"(?i)9J0K1L2M")
        keep = ("License for ks-vc01.rainbow.lab (10.10.20.5) expires on 2026-12-20",
                "license server ntp:192.168.201.250 unreachable since Dec 15, 2026 11:16:54 AM",
                "License on esx08-gpu-node-0001.rainbow.lab and ks-nsx9-mgr-01 expires 5 Jan 2027",
                "License usage on hosts esx01 esx02 esx03 esx04", "license internationalization notice",
                "license resource 8f3e2a10-1b2c-4d5e-8f90-a1b2c3d4e5f6 expires")
        for msg in keep:
            with self.subTest(msg):
                self.assertEqual(hide(msg), msg)
        # 필드 값 판단과 같은 정규식이다(사본이 어긋나지 않게).
        from product_mcp.api_client import LICENSE_KEY_TOKEN_RE, looks_like_license_key
        self.assertIs(ToolService._LICENSE_KEY_RE, LICENSE_KEY_TOKEN_RE)
        self.assertTrue(looks_like_license_key("AB0CD1234E56F7G8H9J0K1L2M"))
        self.assertFalse(looks_like_license_key("VMware Cloud Foundation 9 Enterprise"))
        # 알림 상세 경로 끝까지: 증상 메시지의 키가 답에 나가지 않는다.
        svc, _ = self._detail_service()
        inner = svc.invoke_api

        async def nosep(op_id, **kw):
            out = await inner(op_id, **kw)
            if op_id == "querySymptoms":
                for sym in out["data"]["symptom"]:
                    if "license" in str(sym.get("message", "")).lower():
                        sym["message"] = "license will expire 5 Jan 2027; key AB0CD1234E56F7G8H9J0K1L2M"
            return out
        svc.invoke_api = nosep
        for q in ("라이선스 만료 알림 몇 건?", "라이선스 만료 알림 상세 정보 보여줘"):
            with self.subTest(q):
                out = asyncio.run(svc._alert_detail_query(q, None))
                self.assertNotIn("9J0K1L2M", json.dumps(out, ensure_ascii=False))
                self.assertIn("AB0CD1234E56F7G8H********", out["reply"])
                self.assertIn("5 Jan 2027", out["reply"])

    def _many_datastore_defs_service(self):
        svc, calls = self._detail_service()
        inner = svc.invoke_api
        extra = [{"name": f"Datastore disk {w} is high", "resourceKindKey": "Datastore", "states": []}
                 for w in ("usage", "latency", "read latency", "write latency", "IOPS", "queue depth", "space",
                           "provisioned space", "snapshot space", "growth", "outstanding IO", "contention")]

        async def more(op_id, **kw):
            out = await inner(op_id, **kw)
            if op_id == "getAlertDefinitions":
                out = {"data": {"pageInfo": {"totalCount": len(out["data"]["alertDefinitions"]) + len(extra)},
                                "alertDefinitions": out["data"]["alertDefinitions"] + extra}}
            return out
        svc.invoke_api = more
        return svc, calls

    def test_a_candidate_question_does_not_ship_the_whole_candidate_list(self):
        """A 리뷰 #44 높음 1: 후보 묻기 답에 내부용 candidates 12개가 그대로 실려 "데이터스토어 디스크 경고
        설명해줘" 가 상한 1000 에서 1,810자(main 886자)였다."""
        for cap in (1000, 1500, 2800):
            with self.subTest(cap=cap):
                svc, _ = self._many_datastore_defs_service()
                svc.config.max_response_chars = cap
                out = asyncio.run(svc._alert_fix_query("데이터스토어 디스크 경고 설명해줘", cap))
                self.assertNotIn("candidates", out)
                self.assertIn("알림 정의 12개입니다", out["reply"])
                self.assertIn("showing 8 of 12", out["reply"])
                self.assertLessEqual(wire_len(out), min(cap, 1000))
                out = asyncio.run(svc._shared_routes("데이터스토어 디스크 경고 설명해줘", budget=cap))
                if out is not None:
                    self.assertNotIn("candidates", out)
                    self.assertLessEqual(wire_len(out), cap)

    def test_four_or_more_candidates_leave_list_questions_to_their_original_route(self):
        """A 리뷰 #44 중간 2: 후보가 넷 이상이면 "지난 7일 발생" 가드를 건너뛰어 "데이터스토어 디스크 경고 어떤
        거 있어?" 가 알림 목록 대신 "알림 정의 12개입니다" 가 됐다."""
        for q in ("데이터스토어 디스크 경고 어떤 거 있어?", "데이터스토어 디스크 경고 왜 생겨?",
                  "데이터스토어 디스크 알림 상세"):
            with self.subTest(q):
                svc, _ = self._many_datastore_defs_service()
                self.assertIsNone(asyncio.run(svc._alert_detail_query(q, None)))

    def test_a_license_expiry_question_without_an_alert_word_is_not_an_alert_detail(self):
        """A 리뷰 #44 중간 3: 라이선스 알림이 진행 중이면 "어떤 라이선스가 곧 만료돼?" 가 라이선스 정보 대신 가린
        키의 알림 상세로 갔다. 라이선스는 알림 낱말(또는 "떴다")이 있을 때만. NTP 는 그대로."""
        for q in ("어떤 라이선스가 곧 만료돼?", "라이선스 만료일 자세히 알려줘", "Which license expires soonest?"):
            with self.subTest(q):
                svc, _ = self._detail_service()
                self.assertIsNone(asyncio.run(svc._alert_detail_query(q, None)))
        for q in ("라이선스 만료 알림 상세 정보 보여줘", "license alert detail", "라이선스 알림 왜 자꾸 떠?"):
            with self.subTest(q):
                svc, _ = self._detail_service()
                self.assertIn("라이선스" if "라이선스" in q else "License", asyncio.run(svc._alert_detail_query(q, None))["reply"])

    def _recording(self, svc):
        inner = svc.invoke_api
        bodies = []

        async def rec(op_id, **kw):
            bodies.append((op_id, kw.get("body")))
            return await inner(op_id, **kw)
        svc.invoke_api = rec
        return bodies

    def test_the_period_in_the_question_is_the_window_and_the_answer_says_it(self):
        """A 리뷰 #44 중간 4: 질문 속 기간을 무시하고 늘 7일이었다("지난 30일 라이선스 알림 왜 떴어?", "오늘 발생한 NTP
        알림 상세"). 기간이 있으면 그 기간으로 읽고 답에 적는다. 없으면 지난 7일."""
        import time as _t
        for q, label, hours in (("지난 3시간 NTP 알림 상세", "지난 3시간", 3), ("지난 3일 NTP 알림 상세", "지난 3일", 72),
                                ("지난 2주 NTP 알림 왜 떴어?", "지난 14일", 336), ("NTP 알림 상세", "지난 7일", 168)):
            with self.subTest(q):
                svc, _ = self._detail_service()
                bodies = self._recording(svc)
                out = asyncio.run(svc._shared_routes(q, budget=2800))
                self.assertIn(f"{label} 알림", out["reply"])
                ranges = [b["startTimeRange"] for op, b in bodies
                          if op == "post_suite_api_api_alerts_query" and b and "startTimeRange" in b]
                self.assertTrue(ranges)
                got = (ranges[0]["endTime"] - ranges[0]["startTime"]) / 3_600_000
                # 기간에 걸친 것을 보려고 앞쪽을 더 읽는다(기간 길이만큼, 24시간~7일) -- 기간 자체는 답의 말로 본다.
                self.assertGreaterEqual(got, hours - 0.05)
                self.assertLessEqual(got, hours + max(24, min(hours, 168)) + 0.05 if q != "NTP 알림 상세" else hours + 0.05)
        # 3시간 안에 시작한 NTP 알림은 2번(70분 간격) -- 7일로 셌으면 12번.
        svc, _ = self._detail_service()
        out = asyncio.run(svc._alert_detail_query("지난 3시간 NTP 알림 상세", 2800))
        self.assertIn("지난 3시간 알림 2번 발생", out["reply"])
        self.assertIn("증상 횟수(symptom count, 지난 3시간)", out["reply"])
        # 지금에서 끝나지 않는 기간("어제")에는 지금 진행 중인 알림을 따로 읽지 않는다.
        svc, _ = self._detail_service()
        bodies = self._recording(svc)
        out = asyncio.run(svc._alert_detail_query("어제 NTP 알림 왜 떴어?", 2800))
        self.assertFalse([b for op, b in bodies if b and b.get("activeOnly") is True])
        if out is not None:
            self.assertRegex(out["reply"], r"\d\d-\d\d \d\d:\d\d ?~ ?\d\d-\d\d \d\d:\d\d KST")
        self.assertLess(_t.time(), _t.time() + 1)

    def test_flapping_is_said_only_when_one_object_keeps_coming_back(self):
        """A 리뷰 #44 낮음: 객체 구분 없이 5번을 세어 호스트 6대에 1번씩 뜬 알림을 "발생·해소 반복" 이라고 했다."""
        import time as _t
        now = int(_t.time() * 1000)
        svc, _ = self._detail_service()
        inner = svc.invoke_api

        async def spread(op_id, **kw):
            if op_id == "post_suite_api_api_alerts_query":
                return {"data": [{"alertDefinitionName": "NTP Servers are not reachable", "alertLevel": "WARNING",
                                  "status": "CANCELED", "resourceId": f"h{i}", "startTimeUTC": now - (i + 2) * 3_600_000,
                                  "cancelTimeUTC": now - (i + 1) * 3_600_000} for i in range(6)]}
            return await inner(op_id, **kw)
        svc.invoke_api = spread
        out = asyncio.run(svc._alert_detail_query("NTP 알림 상세", 2800))
        self.assertIn("지난 7일 알림 6번 발생", out["reply"])
        self.assertNotIn("flapping", out["reply"])
        # 같은 객체에서 12번이면 반복(기존 랩 모양).
        svc, _ = self._detail_service()
        self.assertIn("flapping", asyncio.run(svc._alert_detail_query("NTP 알림 상세", 2800))["reply"])

    def test_an_alert_name_given_as_the_target_is_not_a_missing_object(self):
        """A 리뷰 #44 낮음: 모델이 name 에 알림 이름을 넣으면 첫 줄이 "대상 … 을 찾지 못해 Ops 전체 기준" 이었다."""
        svc, _ = self._detail_service()
        out = asyncio.run(svc._alert_detail_query("NTP Servers are not reachable 알림 상세", 2800,
                                                  name="NTP Servers are not reachable"))
        self.assertNotIn("찾지 못해", out["reply"])
        self.assertIn("NTP Servers are not reachable", out["reply"])

    def test_questions_without_an_alert_signal_do_not_read_alert_definitions(self):
        """A 리뷰 #44 낮음: "어떤/왜/which" 가 든 질문마다 알림 정의부터 읽어 "어떤 VM 이 CPU 를 많이 써?" 가
        1회 -> 2회가 됐다."""
        for q in ("어떤 VM 이 CPU 를 많이 써?", "왜 esx08 CPU 가 높아?", "어느 호스트가 제일 바빠?"):
            with self.subTest(q):
                svc, calls = self._detail_service()
                self.assertIsNone(asyncio.run(svc._alert_detail_query(q, None)))
                self.assertNotIn("getAlertDefinitions", calls)
        # 알림 정의 이름을 그대로 쓴 질문은 알림 낱말이 없어도 읽는다.
        svc, calls = self._detail_service()
        self.assertIsNotNone(asyncio.run(svc._alert_detail_query("NTP Servers are not reachable 원인", 2800)))

    def test_a_big_cluster_target_does_not_fan_out_dozens_of_calls(self):
        """A 리뷰 #44 낮음: 하위 2단계를 40개까지 읽어 호스트 40대 클러스터 대상으로 48번 불렀다."""
        svc, calls = self._detail_service()
        inner = svc.invoke_api
        hosts = [{"id": f"x{i}", "name": f"esx{i:02d}.big.lab", "kind": "HostSystem"} for i in range(40)]

        async def big(op_id, query=None, path_params=None, **kw):
            if op_id == "getResources" and query and query.get("name"):
                return {"data": [{"id": "big", "name": "big-cl01", "kind": "ClusterComputeResource"}]}
            if op_id == "getRelationship":
                return {"data": [dict(h) for h in hosts] if path_params["id"] == "big" else []}
            return await inner(op_id, query=query, path_params=path_params, **kw)
        svc.invoke_api = big
        out = asyncio.run(svc._alert_detail_query("big-cl01 NTP 알림 왜 떠?", 2800, name="big-cl01"))
        self.assertIn("2단계는 읽지 않음", out["reply"])
        self.assertLessEqual(calls.count("getRelationship"), 1 + svc._ALERT_SCOPE_FANOUT)
        self.assertLessEqual(svc._ALERT_SCOPE_FANOUT, 8)

    def test_a_failed_name_lookup_is_said_not_turned_into_object_not_found(self):
        """A 리뷰 #44 낮음: getResources 가 실패하면 "이름을 찾지 못함(object not found)" 으로 보였다."""
        svc, _ = self._detail_service()
        inner = svc.invoke_api

        async def nonames(op_id, query=None, **kw):
            if op_id == "getResources" and query and query.get("resourceId"):
                return {"ok": False, "status": 500, "error": "http_error", "detail": "HTTP 500"}
            return await inner(op_id, query=query, **kw)
        svc.invoke_api = nonames
        out = asyncio.run(svc._alert_detail_query("NTP 알림의 상세 정보 보여줘", 2800))
        self.assertIn("name lookup failed", out["reply"])
        self.assertNotIn("object not found", out["reply"])

    def test_a_letters_only_dashed_key_in_a_license_message_is_masked(self):
        """A 리뷰 #44 낮음: "license key" 라는 말이 없으면 숫자 없는 '-' 5x5 키가 그대로 나갔다. 긴 낱말은 그대로."""
        hide = ToolService._hide_license_key
        self.assertEqual(hide("License AAAAA-BBBBB-CCCCC-DDDDD-EEEEE expires on Dec 15, 2026"),
                         "License AAAAA-BBBBB-CCCCC-DDDDD-***** expires on Dec 15, 2026")
        self.assertEqual(hide("license_key=ZY9XW8V7U654T3S2R1Q09PN8M expires"), "license_key=ZY9XW8V7U654T3S2R******** expires")
        self.assertEqual(hide("license internationalization notice"), "license internationalization notice")

    def test_keys_glued_to_korean_or_punctuation_are_masked_but_hosts_stay(self):
        """독립 QA #44 M1: 경계를 \\w 로 보아 한글·'_' 가 붙은 키, '.Expires' 가 붙은 키가 그대로 나갔다. L3: license
        낱말이 없어도 '-' 5x5 는 키다."""
        hide = ToolService._hide_license_key
        for msg, tail in (("라이선스 키AB0CD-1234E-56F7G-8H9J0-K1L2M 만료 예정 (Dec 15, 2026)", "K1L2M"),
                          ("라이선스 키 AB1CD-EF2GH-IJ3KL-MN4OP-QR5ST가 곧 만료됩니다. 만료일: 2026-12-15", "QR5ST"),
                          ("License AB0CD-1234E-56F7G-8H9J0-K1L2M의 만료일은 Dec 15, 2026", "K1L2M"),
                          ("License key 1A2B3-4C5D6-7E8F9-0G1H2-3J4K5.Expires Dec 15, 2026", "3J4K5"),
                          ("license key ZZ9ZZ-EF2GH-IJ3KL-MN4OP-9Q8W7- expires 2026-12-15", "9Q8W7"),
                          ("license_key_AB0CD-1234E-56F7G-8H9J0-K1L2M expires", "K1L2M"),
                          ('license {"licenseKey":"ZY9XW-8V7U6-54T3S-2R1Q0-9PN8M"} expires Dec 15, 2026', "9PN8M"),
                          ("key AB0CD-1234E-56F7G-8H9J0-K1L2M expires soon", "K1L2M"),
                          ("Serial number AB0CD-1234E-56F7G-8H9J0-K1L2M", "K1L2M")):
            with self.subTest(msg):
                out = hide(msg)
                self.assertNotIn(tail, out)
                self.assertIn("*****", out)
        for msg in ("License for VMware vSphere 8 Enterprise Plus on esx08.rainbow.lab (10.10.20.11) expires on Dec 15, "
                    "2026, host uuid 4c4c4544-0000-1111-2222-333344445555",
                    "license server ntp:192.168.201.250 on ks-nsx9-mgr-01 unreachable since 2026-12-15",
                    "esx01 esx02 esx03 esx04 are in maintenance"):
            with self.subTest(msg):
                self.assertEqual(hide(msg), msg)

    def test_the_product_note_follows_what_was_masked_and_named(self):
        """독립 QA #44 M3: "어느 제품의 키인지는 이 알림 메시지에 없음" 을 글 속 '*****' 로 정했다 -- 제품을 말한 메시지
        에도, 원래 별표가 든 메시지에도 붙었다. 가린 키가 있고 제품을 말하지 않았을 때만."""
        for msg, note in (("License key AB0CD-1234E-56F7G-8H9J0-K1L2M for VMware vSphere 8 Enterprise Plus expires on Dec 20, 2026", False),
                          ("License will expire soon. The license about to expire is AB1CD-EF2GH-IJ3KL-MN4OP-QR5ST. "
                           "The expiration date is Dec 15, 2026", True),
                          ("License check ***** passed; expires on Dec 15, 2026", False)):
            with self.subTest(msg):
                svc, _ = self._detail_service()
                inner = svc.invoke_api

                async def one(op_id, _m=msg, _inner=inner, **kw):
                    out = await _inner(op_id, **kw)
                    if op_id == "querySymptoms":
                        for sym in out["data"]["symptom"]:
                            if sym.get("resourceId") == "lic":
                                sym["message"] = _m
                    return out
                svc.invoke_api = one
                out = asyncio.run(svc._alert_detail_query("License will soon expire 알림 상세", 2800))
                self.assertEqual("product not in the alert message" in out["reply"], note)

    def test_a_short_window_keeps_what_started_before_and_overlaps_it(self):
        """독립 QA #44 M4: startTimeRange 는 시작 시각으로만 거른다 -- "지난 30분 NTP 알림 상세" 에서 그 전에 시작해
        이어진 증상(Operations 노드·프록시)이 빠져 판단이 "esx09 한 대만" 으로 뒤집혔다. 기간과 겹치는 것을 읽는다."""
        def by_start(svc):
            inner = svc.invoke_api

            async def real(op_id, body=None, **kw):
                out = await inner(op_id, body=body, **kw)
                tr = (body or {}).get("startTimeRange")
                if tr and op_id in ("post_suite_api_api_alerts_query", "querySymptoms"):
                    def keep(x):
                        return tr["startTime"] <= (x.get("startTimeUTC") or 0) <= tr["endTime"]
                    if op_id == "querySymptoms":
                        out = {"data": {"symptom": [x for x in out["data"]["symptom"] if keep(x)]}}
                    else:
                        out = {"data": [x for x in out["data"] if keep(x)]}
                return out
            svc.invoke_api = real
            return svc
        svc, _ = self._detail_service(host_ntp=True)
        week = asyncio.run(by_start(svc)._alert_detail_query("NTP 알림 상세", 2800))
        svc, _ = self._detail_service(host_ntp=True)
        short = asyncio.run(by_start(svc)._alert_detail_query("지난 30분 NTP 알림 상세", 2800))
        self.assertIn("장비 3대가 모두 같은 대상 192.168.201.250", week["reply"])
        self.assertIn("장비 3대가 모두 같은 대상 192.168.201.250", short["reply"])
        self.assertNotIn("한 대만", short["reply"])
        self.assertIn("지난 30분 알림", short["reply"])
        self.assertIn("started earlier, overlapping", short["reply"])

    def test_a_named_period_is_named_in_the_window_label(self):
        """독립 QA #44 L6: "어젯밤" 이 "10-20 18:00~지금" 으로만 나가 질문과 맞는지 알기 어려웠다."""
        import time as _t
        now = int(_t.time() * 1000)
        span = (now - 5 * 3_600_000 - 123_000, now)
        self.assertTrue(ToolService._window_label(span, now, "어젯밤 NTP 알림 왜 떴어?").startswith("어젯밤("))
        self.assertEqual(ToolService._window_label((now - 1_800_000, now), now, "지난 30분 NTP 알림 상세"), "지난 30분")
        self.assertEqual(ToolService._window_label(None, now, "NTP 알림 상세"), "지난 7일")

    def test_an_ambiguous_dashed_license_value_is_masked_after_its_last_dash(self):
        """2026-10-21 사용자 요청: 키인지 이름인지 모르는 '-' 덩어리는 통째로 가리지 않고 마지막 '-' 뒤만 '*' 로."""
        from product_mcp.api_client import license_field_mask
        self.assertEqual(license_field_mask("VCF-ENTERPRISE-PLUS"), "VCF-ENTERPRISE-****")
        self.assertEqual(license_field_mask("VCF-Enterprise-Plus"), "VCF-Enterprise-****")
        self.assertEqual(license_field_mask("VCF-ENTERPRISE-****"), "VCF-ENTERPRISE-****")   # 두 번 가려도 같다
        self.assertIsNone(license_field_mask("VMware Cloud Foundation 9 Enterprise"))
        self.assertIsNone(license_field_mask("Evaluation"))

    def test_a_license_key_shows_only_its_head_with_the_tail_masked(self):
        """2026-10-21 사용자 결정: 키도 통째로 가리지 않고 뒤쪽만 -- 5x5 는 마지막 묶음, 구분자 없는 것은 앞 5자만 남긴다.
        메시지·표·원문 경로가 같은 규칙(api_client.mask_license_key)."""
        from product_mcp.api_client import license_field_mask, mask_license_key
        for key, want in (("AB0CD-AAAAA-BBBBB-CCCCC-DDDDD", "AB0CD-AAAAA-BBBBB-CCCCC-*****"),
                          ("AB0CD-1234E-56F7G-8H9J0-K1L2M", "AB0CD-1234E-56F7G-8H9J0-*****"),
                          # 구분자가 없으면 끝 8자만 가린다(2026-10-21 사용자 결정).
                          ("AB0CD1234E56F7G8H9J0K1L2M", "AB0CD1234E56F7G8H********"),
                          ("0123456789abcdef0123456789abcdef", "0123456789abcdef01234567********"),
                          ("VCF-ENTERPRISE-PLUS", "VCF-ENTERPRISE-****")):
            with self.subTest(key):
                self.assertEqual(license_field_mask(key), want)
                self.assertEqual(license_field_mask(want), want)                # 두 번 가려도 같다
        self.assertEqual(mask_license_key("AB0CD-AAAAA-BBBBB-CCCCC-*****"), "AB0CD-AAAAA-BBBBB-CCCCC-*****")
        # 띄어쓰기가 든 값은 키가 아니다(2026-10-21 사용자 결정) -- 띄어 쓴 5자 묶음도 그대로.
        for v in ("AB1CD EF2GH IJ3KL MN4OP QR5ST", "AB1CD EF2GH IJ3KL MN4OP QR5ST about"):
            with self.subTest(v):
                self.assertIsNone(license_field_mask(v))

    def test_a_phrase_with_spaces_after_license_is_is_not_a_key(self):
        """A 리뷰 #44 낮음·2026-10-21 사용자 결정: "license is <토큰>" 은 토큰이 키 모양일 때만 가린다. 10자 이상
        낱말이면 다 가렸더니 "The license is Evaluation Mode" 가 "is [license key hidden] Mode" 가 됐다. 띄어쓰기가 든
        값은 키가 아니다."""
        hide = ToolService._hide_license_key
        for msg in ("The license is Evaluation Mode", "license is VMware vSphere 8 Enterprise Plus",
                    "The license about to expire is AB1CD EF2GH IJ3KL MN4OP QR5ST. Expires Dec 15, 2026",
                    "license is Evaluation"):
            with self.subTest(msg):
                self.assertEqual(hide(msg), msg)
        self.assertEqual(hide("license is ABCDE-FGHIJ-KLMNO-PQRST-UVWXY"), "license is ABCDE-FGHIJ-KLMNO-PQRST-*****")
        self.assertEqual(hide("license is VMware-vSphere-8-Enterprise-Plus"), "license is VMware-vSphere-8-Enterprise-****")

    def test_a_license_key_across_the_400_char_cut_never_shows_its_unmasked_tail(self):
        """QA #49 확인: 메시지를 400자에서 자른 뒤 가렸더니 경계에 걸친 키는 모양이 깨져 조각이 보일 수 있었다
        ("license key is AB1CD EF2GH" 까지만 남으면 5묶음이 아니다). 가린 뒤에 자른다 -- 가리지 않은 뒤쪽은 나가지 않는다."""
        svc, _ = self._detail_service()
        inner = svc.invoke_api
        keys = ("AB0CD1234E56F7G8H9J0K1L2M", "AB0CD-1234E-56F7G-8H9J0-K1L2M")
        for key in keys:
            with self.subTest(key):
                async def straddle(op_id, _k=key, **kw):
                    out = await inner(op_id, **kw)
                    if op_id == "querySymptoms":
                        for sym in out["data"]["symptom"]:
                            if "license" in str(sym.get("message", "")).lower():
                                pad = "License will expire soon on Dec 15, 2026. " + "x " * 200
                                pre = pad[:400 - 20 - len("The license key is ")]
                                sym["message"] = pre + "The license key is " + _k + " for this node."
                                self.assertLess(sym["message"].index(_k), 400)
                                self.assertGreater(sym["message"].index(_k) + len(_k), 400)
                    return out
                svc.invoke_api = straddle
                out = asyncio.run(svc._alert_detail_query("라이선스 만료 알림 상세 정보 보여줘", 2800))
                text = json.dumps(out, ensure_ascii=False)
                for frag in ("K1L2M", "9J0K1L2M"):
                    self.assertNotIn(frag, text)

    def test_vm_gpu_usage_reads_the_vgpu_metric(self):
        # VM 에는 호스트 GPU 키 값이 없어 "GPU 사용률이 가장 높은 가상머신" 이 no_data 였다.
        self.assertEqual(self.svc._latency_key_for_kind("gpu|utilization_average", "VirtualMachine"),
                         "vgpu|vgpu_total_compute_utilization")
        self.assertEqual(self.svc._latency_key_for_kind("gpu|mem.usage_average", "VirtualMachine"),
                         "vgpu|vgpu_total_memory_utilization")
        self.assertEqual(self.svc._latency_key_for_kind("gpu|utilization_average", "HostSystem"),
                         "gpu|utilization_average")

    def test_a_gpu_answer_suggests_the_other_gpu_metric_and_it_routes_back(self):
        from product_mcp import suggest
        one = suggest.for_metric(stat_key="gpu|utilization_average", name="esx08", spanned=True)
        top = suggest.for_metric(stat_key="gpu|utilization_average", kind="HostSystem",
                                 top_name="esx08.rainbow.lab")
        self.assertIn("esx08의 지난 24시간 GPU 메모리 사용률 추이는? "
                      "(GPU memory usage trend, last 24 hours)", one)
        self.assertTrue(any("esx08.rainbow.lab의 지난 24시간 GPU 메모리 사용률" in q for q in top))
        # "호스트 GPU … 상위 5개" 는 GPU 할당 표로 가므로 권하지 않는다.
        self.assertFalse(any("상위" in q for q in one + top))
        self.assertEqual(self.svc._detect_stat_key(one[0]), "gpu|mem.usage_average")

    def test_a_second_series_for_the_same_host_is_dropped(self):
        # GPU 지표는 한 키로 물어도 esx08 시계열이 두 개 와서 순위표에 두 번 나갔다.
        payload = {"values": [{"resourceId": "h1", "stat-list": {"stat": [
            {"statKey": {"key": "gpu:0000:33:00.0|utilization_average"}, "data": [5.0]},
            {"statKey": {"key": "gpu|utilization_average"}, "data": [6.67]}]}}]}
        self.svc._keep_asked_key(payload, "gpu|utilization_average")
        stats = payload["values"][0]["stat-list"]["stat"]
        self.assertEqual([s["data"] for s in stats], [[6.67]])
        # 같은 대상이 values 에 두 번 와도 한 번만.
        twice = {"values": [
            {"resourceId": "h1", "stat-list": {"stat": [
                {"statKey": {"key": "gpu|utilization_average"}, "data": [6.67]}]}},
            {"resourceId": "h1", "stat-list": {"stat": [
                {"statKey": {"key": "gpu|utilization_average"}, "data": [6.67]}]}},
            {"resourceId": "h2", "stat-list": {"stat": [
                {"statKey": {"key": "gpu|utilization_average"}, "data": [1.0]}]}}]}
        self.svc._keep_asked_key(twice, "gpu|utilization_average")
        self.assertEqual([v["resourceId"] for v in twice["values"]], ["h1", "h2"])
        # 키가 가려져 있고 값이 다르면 고르지 않는다(어느 쪽이 맞는지 모른다).
        hidden = {"values": [{"resourceId": "h1", "stat-list": {"stat": [
            {"statKey": {"key": "***REDACTED***"}, "data": [5.0]},
            {"statKey": {"key": "***REDACTED***"}, "data": [6.67]}]}}]}
        self.svc._keep_asked_key(hidden, "gpu|utilization_average")
        self.assertEqual(len(hidden["values"][0]["stat-list"]["stat"]), 2)


class TestATrendQuestionGetsAPeriod(unittest.TestCase):
    """"추이 / 변화" 는 기간을 묻는 말이다. 현재값으로 답하면 안 된다."""

    def setUp(self):
        self.svc = service([])

    def test_the_trend_words_are_recognised(self):
        for question in ("데이터스토어 사용량 추이 보여줘", "스토리지 용량 변화",
                         "가장 많이 늘어난 데이터스토어", "cpu usage trend",
                         "지난주 대비 증가한 VM"):
            with self.subTest(question):
                self.assertTrue(self.svc._asks_for_a_trend(question))

    def test_a_plain_ranking_is_not_a_trend(self):
        for question in ("사용량이 가장 큰 데이터스토어 5개", "VM 목록",
                         "지금 CPU 사용률 제일 높은 호스트"):
            with self.subTest(question):
                self.assertFalse(self.svc._asks_for_a_trend(question))

    def test_an_explicit_period_still_wins(self):
        span = self.svc._parse_time_range("지난 24시간 데이터스토어 사용량 추이")
        self.assertIsNotNone(span)
        hours = (span[1] - span[0]) / 3_600_000
        self.assertAlmostEqual(hours, 24, delta=1)

    def test_a_trend_without_a_period_is_not_parsed_as_one(self):
        # 기본 구간은 _topn_query 가 얹는다. 파서는 못 알아본 채로 둔다
        # (알림 조회가 기본 구간을 물려받으면 안 되기 때문이다).
        self.assertIsNone(self.svc._parse_time_range("데이터스토어 사용량 추이"))


class TestTopNCarriesItsUnit(unittest.TestCase):
    def test_disk_space_is_gigabytes(self):
        from product_mcp.api_client import unit_of
        self.assertEqual(unit_of("diskspace|used"), "GB")
        self.assertEqual(unit_of("cpu|usage_average"), "%")


TOPN_SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://product"}],
             "paths": {
    "/api/resources": {"get": {
        "operationId": "getResources", "summary": "list resources",
        "parameters": [{"name": "resourceKind", "in": "query",
                        "schema": {"type": "string"}}],
        "responses": {"200": {"description": "ok"}}}},
    "/suite-api/api/resources/stats/latest/query": {"post": {
        "operationId": "post_suite_api_api_resources_stats_latest_query",
        "summary": "latest stats", "responses": {"200": {"description": "ok"}}}},
    "/suite-api/api/resources/stats/query": {"post": {
        "operationId": "post_suite_api_api_resources_stats_query",
        "summary": "stats over a period",
        "responses": {"200": {"description": "ok"}}}},
    "/suite-api/api/resources/properties/latest/query": {"post": {
        "operationId": "queryLatestPropertiesOfResources",
        "summary": "latest properties",
        "responses": {"200": {"description": "ok"}}}},
    "/suite-api/api/optimization/datacenters/{id}/reclaim/resources": {"get": {
        "operationId": "getReclaimData", "summary": "reclaim data",
        "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}},
                       {"name": "reason", "in": "query", "schema": {"type": "string"}},
                       {"name": "page", "in": "query", "schema": {"type": "integer"}},
                       {"name": "pageSize", "in": "query", "schema": {"type": "integer"}}],
        "responses": {"200": {"description": "ok"}}}},
    "/suite-api/api/optimization/datacenters/{id}/rightsize/resources": {"get": {
        "operationId": "getRightsizeData", "summary": "rightsize data",
        "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}},
                       {"name": "reason", "in": "query", "schema": {"type": "string"}},
                       {"name": "page", "in": "query", "schema": {"type": "integer"}},
                       {"name": "pageSize", "in": "query", "schema": {"type": "integer"}}],
        "responses": {"200": {"description": "ok"}}}},
}}


class ScriptedClient:
    """경로에 따라 다른 응답을 주는 대역(리소스 목록 -> 값 일괄 조회)."""

    def __init__(self, resources, stats, properties=None, optimization=None):
        self.resources = resources
        self.stats = stats
        self.properties = properties or {"values": []}
        self.optimization = optimization or {}
        self.bodies = []
        self.urls = []

    async def send(self, prepared):
        self.urls.append(str(prepared.url))
        if prepared.method == "GET":
            if "optimization" in str(prepared.url):
                return 200, self.optimization, {}
            return 200, {"resourceList": self.resources}, {}
        self.bodies.append(prepared.body)
        if "properties" in str(prepared.url):
            return 200, self.properties, {}
        return 200, self.stats, {}

    async def health(self):
        return {"reachable": True}


def _stat_values(pairs, points=1):
    return {"values": [
        {"resourceId": rid,
         "stat-list": {"stat": [{"statKey": {"key": "diskspace|used"},
                                 "data": list(series)}]}}
        for rid, series in pairs]}


def topn_service(resources, stats, properties=None, optimization=None):
    index = ApiIndex()
    index.add_spec(TOPN_SPEC, "product")
    config = Config(api_host="product", api_user="u", api_password="p",
                    max_response_chars=2_800)
    return ToolService(config, index,
                       ScriptedClient(resources, stats, properties, optimization))


class TestBusierThanLastWeekIsAChangeRanking(unittest.TestCase):
    """2026-10-20 "지난주 대비 이번 주 가장 바빠진 호스트는?": 이번 주(지난 7일) 평균 순위로 답해 늘 77% 인
    esx10 이 "가장 바빠진" 으로 나갔다. 두 기간 평균의 차이(뒤 - 앞)로 줄을 세워야 한다."""

    def setUp(self):
        pin_clock_kst(self, weekday=2)

    def test_the_host_that_got_busier_beats_the_host_that_is_always_busy(self):
        key = "cpu|capacity_usagepct_average"
        rows = [{"id": "h1", "name": "always-busy"}, {"id": "h2", "name": "got-busier"},
                {"id": "h3", "name": "new-host"}]
        svc0 = topn_service(rows, {"values": []})
        q = "지난주 대비 이번 주 가장 바빠진 호스트는?"
        _, pa, _, pb = trend.split_periods(q, svc0._parse_time_range)
        span = (pa[0], pb[1])
        itype, iq = "HOURS", 1                                      # 비교 순위는 5주 이하면 1시간 묶음
        step = {"HOURS": 3_600_000, "DAYS": 86_400_000}.get(itype, 300_000) * (iq or 1)
        ends = list(range(span[0] + step, span[1] + 1, step))       # 묶음 시각은 구간 끝

        def series(before, after, only_after=False):
            pts = [(t, after if t - step >= pb[0] + step else before) for t in ends]
            # 서버는 몇 ms 뒤의 "지금" 으로 기간을 다시 읽는다 -- 경계의 한 점은 빼야 한다. 빼지 않았더니
            # 이 PC 에서는 통과하고 158 에서는 그 점이 뒤 기간에 들어가 49.82 가 나왔다(2026-10-20).
            return [(t, x) for t, x in pts
                    if not (pb[0] <= t - step < pb[0] + step or (only_after and t - step < pb[0]))]
        stats = {"values": [{"resourceId": rid, "stat-list": {"stat": [
            {"statKey": {"key": key}, "timestamps": [t for t, _ in s], "data": [x for _, x in s]}]}}
            for rid, s in (("h1", series(80.0, 80.0)), ("h2", series(20.0, 50.0)),
                           ("h3", series(0.0, 90.0, only_after=True)))]}
        svc = topn_service(rows, stats)
        out = asyncio.run(svc._topn_query(q, key, "HostSystem", 5, True, None, as_reply=True))
        lines = out["reply"].splitlines()
        self.assertIn("대비", lines[0])
        self.assertIn("늘어난 순(largest increase)", lines[0])
        self.assertIn("1개는 제외(excluded, no data)", lines[0])          # 지난주 값이 없는 new-host
        table = [l for l in lines if l.startswith("| ") and "---" not in l]
        self.assertTrue(table[1].startswith("| got-busier | 20.0 | 50.0 | +30.00%p |"), table)
        self.assertTrue(table[2].startswith("| always-busy | 80.0 | 80.0 | 0.00%p |"), table)
        self.assertNotIn("+30.00% ", out["reply"])
        self.assertNotIn("new-host", out["reply"])
        self.assertEqual(len(svc.client.bodies), 1)                     # 두 기간을 한 번에 받는다

    def test_a_percent_change_is_written_in_percent_points_with_the_winner_first(self):
        """2026-10-20 화면: 11.58% -> 29.51% 를 모델이 "17.93% 증가" 로 적었다. 퍼센트의 차이는 %p 다."""
        key = "cpu|capacity_usagepct_average"
        rows = [{"id": "h1", "name": "esx09"}]
        svc0 = topn_service(rows, {"values": []})
        q = "지난주 대비 이번 주 가장 바빠진 호스트는?"
        _, pa, _, pb = trend.split_periods(q, svc0._parse_time_range)
        step = 3_600_000
        ends = range(pa[0] + step, pb[1] + 1, step)
        s = [(t, 29.51 if t - step >= pb[0] + step else 11.58) for t in ends]
        s = [(t, x) for t, x in s if not (pb[0] <= t - step < pb[0] + step)]
        stats = {"values": [{"resourceId": "h1", "stat-list": {"stat": [
            {"statKey": {"key": key}, "timestamps": [t for t, _ in s], "data": [x for _, x in s]}]}}]}
        out = asyncio.run(topn_service(rows, stats)._topn_query(q, key, "HostSystem", 5, True, None,
                                                                 as_reply=True))
        first = out["reply"].splitlines()[0]
        self.assertIn("1위(top): esx09 11.58% → 29.51%, +17.93%p.", first)

    @staticmethod
    def _compare(q, values, n=5, budget=None, key="cpu|capacity_usagepct_average"):
        """values: {이름: (앞, 뒤)}. 경계 묶음 한 점은 뺀다(서버가 몇 ms 뒤의 "지금" 으로 다시 읽는다)."""
        rows = [{"id": f"h{i}", "name": name} for i, name in enumerate(values)]
        svc0 = topn_service(rows, {"values": []})
        _, pa, _, pb = trend.split_periods(q, svc0._parse_time_range)
        step = 3_600_000
        lo, hi = min(pa[0], pb[0]), max(pa[1], pb[1])
        late = pb if pb[0] > pa[0] else pa
        stats = {"values": []}
        for i, (a, b) in enumerate(values.values()):
            s = [(t, b if t - step >= late[0] + step else a) for t in range(lo + step, hi + 1, step)
                 if not (late[0] <= t - step < late[0] + step)]
            stats["values"].append({"resourceId": f"h{i}", "stat-list": {"stat": [
                {"statKey": {"key": key}, "timestamps": [t for t, _ in s], "data": [x for _, x in s]}]}})
        return asyncio.run(topn_service(rows, stats)._topn_query(q, key, "HostSystem", n, True, budget,
                                                                  as_reply=True))

    def test_when_rows_are_cut_to_fit_the_first_line_says_how_many_are_shown(self):
        """2026-10-20 QA H1: 크기 맞추기에서 행을 둘 이상 줄이면 첫 줄이 "10개입니다" 그대로였다."""
        values = {f"very-long-host-name-for-size-test-{i:02d}.rainbow.lab": (10.0, 20.0 + i) for i in range(10)}
        out = self._compare("지난주 대비 이번 주 가장 바빠진 호스트는?", values, n=10, budget=1000)
        first = out["reply"].splitlines()[0]
        shown = len([l for l in out["reply"].splitlines() if l.startswith("| very-long")])
        self.assertLess(shown, 9)                                       # 두 번 이상 줄였다
        self.assertIn(f"10개 중 변화 늘어난 순(largest increase) 10개, 크기 제한으로 {shown}개 표시(showing).", first)

    def test_this_week_versus_last_week_keeps_each_label_on_its_own_dates(self):
        """2026-10-20 QA M1: "이번 주 대비 지난주" 에서 지난 7일에 "지난주" 이름표가 붙었다."""
        svc = topn_service([], {"values": []})
        a, pa, b, pb = trend.split_periods("이번 주 대비 지난주 CPU 많이 쓴 호스트", svc._parse_time_range)
        self.assertIn("이번 주", a)
        self.assertIn("지난주", b)
        self.assertEqual(pb[1], pa[0])                                  # 지난주가 이번 주 바로 앞 7일
        self.assertAlmostEqual(pb[1] - pb[0], 7 * 86_400_000, delta=60_000)

    def test_common_ways_of_asking_for_the_drop_rank_the_drops_first(self):
        """2026-10-20 QA M2: "줄었던·내려간·하락한·덜 쓰는·여유 생긴·dropped" 가 늘어난 순으로 나갔다."""
        values = {"up": (10.0, 30.0), "down": (50.0, 20.0)}
        for q in ("지난주 대비 이번 주 CPU 사용률 줄었던 호스트", "지난주보다 이번주 CPU 사용률 내려간 호스트",
                  "지난주 대비 이번 주 CPU 사용률 하락한 호스트", "지난주 대비 이번 주 CPU 덜 쓰는 호스트",
                  "지난주 대비 이번 주 CPU 여유 생긴 호스트", "last week vs this week CPU usage dropped host"):
            with self.subTest(q):
                first = self._compare(q, values)["reply"].splitlines()[0]
                self.assertIn("줄어든 순(largest decrease)", first)
                self.assertIn("1위(top): down", first)

    def test_when_nothing_got_busier_it_says_so_instead_of_naming_a_winner(self):
        """2026-10-20 QA M3: 모두 줄었는데 "늘어난 순 1위: esx10 50% -> 45%, -5%p" 로 답했다."""
        values = {"esx10": (50.0, 45.0), "esx11": (50.0, 40.0)}
        first = self._compare("지난주 대비 이번 주 가장 바빠진 호스트는?", values)["reply"].splitlines()[0]
        self.assertIn("늘어난 대상 0개(none increased)", first)
        self.assertNotIn("1위(top)", first)
        self.assertNotIn("늘어난 순", first)                             # "늘어난 순 2개" 와 "0개" 가 어긋나 보였다

    def test_a_mixed_list_says_how_many_really_increased(self):
        """QA 재검토: 1개만 늘었는데 "늘어난 순 3개입니다" 만 적어 모델이 "바빠진 3개" 로 옮길 수 있었다."""
        values = {"up": (10.0, 20.0), "down1": (50.0, 40.0), "down2": (50.0, 30.0)}
        first = self._compare("지난주 대비 이번 주 가장 바빠진 호스트는?", values)["reply"].splitlines()[0]
        self.assertIn("1위(top): up", first)
        self.assertIn("늘어난 대상은 1개(increased).", first)

    def test_wording_that_means_busier_is_not_read_as_a_drop(self):
        """QA 재검토: 낱말을 넓혔더니 "여유가 줄어든·덜 한가해진·떨어지지 않은·slower" 가 줄어든 순으로 뒤집혔다."""
        for q in ("지난주 대비 이번 주 CPU 여유가 줄어든 호스트", "지난주 대비 이번 주 CPU 여유 없어진 호스트",
                  "지난주 대비 이번 주 덜 한가해진 호스트", "last week vs this week host less idle",
                  "지난주 대비 이번 주 CPU 사용률 떨어지지 않은 호스트", "지난주 대비 이번 주 적게 쓰다가 많이 쓰게 된 호스트",
                  "last week vs this week slower host", "지난주 대비 이번 주 가장 바빠진 호스트는?",
                  "지난주 대비 이번 주 여유 메모리 줄어든 호스트", "지난주 대비 이번 주 CPU 사용 안 줄어든 호스트",
                  "지난주 대비 이번 주 uptime 늘어난 호스트", "지난주 대비 이번 주 downtime 늘어난 호스트",
                  # QA 4차: "여유" 와 동사 사이 "가장 많이·크게", 다른 동사, "적 없는", "적어줘"
                  "지난주 대비 이번 주 여유 메모리 가장 많이 줄어든 호스트", "지난주 대비 이번 주 메모리 여유가 많이 줄어든 호스트",
                  "지난주 대비 이번 주 여유 메모리 크게 줄어든 호스트", "지난주 대비 이번 주 여유 메모리 감소한 호스트",
                  "지난주 대비 이번 주 여유 메모리 떨어진 호스트", "지난주 대비 이번 주 CPU 사용률 떨어진 적 없는 호스트",
                  "지난주 대비 이번 주 CPU 감소 없는 호스트", "지난주 대비 이번 주 CPU 사용률 변화 큰 호스트 표로 적어줘"):
            with self.subTest(q):
                self.assertFalse(ToolService._asks_decrease(q, "cpu|capacity_usagepct_average"))
        for q in ("지난주 대비 이번 주 CPU 가장 많이 줄어든 호스트", "지난주 대비 이번 주 CPU 덜쓰는 호스트",
                  "지난주 대비 이번 주 CPU 여유 생긴 호스트", "지난주 대비 이번 주 덜 바빠진 호스트",
                  "지난주 대비 이번 주 한가한 호스트", "last week vs this week CPU fell", "지난주 대비 이번 주 CPU 내린 호스트",
                  # QA 3차: 물음 끝 "없어?", 영어 뒤 조사, "less", "여유" 와 동사 사이에 낀 낱말
                  "지난주 대비 이번 주 CPU 사용률 줄어든 호스트 없어?", "지난주 대비 이번 주 감소한 호스트 없나?",
                  "지난주 대비 이번 주 CPU 사용률 drop된 호스트", "지난주 대비 이번 주 CPU usage less host",
                  "지난주 대비 이번 주 여유 메모리 늘어난 호스트", "지난주 대비 이번 주 CPU 사용률 reduced 호스트",
                  # QA 4차
                  "지난주 대비 이번 주 여유 메모리 증가한 호스트", "지난주 대비 이번 주 여유 메모리가 가장 많이 늘어난 호스트",
                  "지난주 대비 이번 주 클러스터 안 호스트 중 CPU 사용률 줄어든 호스트",
                  "지난주 대비 이번 주 CPU 사용률 줄어든 호스트 안 보여?",
                  # QA 5차: 붙여 쓴 "~호스트 없어?", 물음 끝 "많아?/생겼어?", "dropped more than"
                  "지난주 대비 이번 주 CPU 사용률 줄어든호스트 없어?", "지난주 대비 이번 주 CPU 사용률 감소한VM 없나?",
                  "지난주 대비 이번 주 CPU 사용률 줄어든 호스트 많아?", "지난주 대비 이번 주 CPU 줄어든 호스트 생겼어?",
                  "last week vs this week CPU usage dropped more than 10% host",
                  "지난주 대비 이번 주 여유 메모리 많아진 호스트", "last week vs this week more idle host"):
            with self.subTest(q):
                self.assertTrue(ToolService._asks_decrease(q, "cpu|capacity_usagepct_average"))
        # 지표가 여유 값 자체면 "여유 메모리 늘어난" 은 그 지표가 늘어난 것.
        self.assertFalse(ToolService._asks_decrease("지난주 대비 이번 주 여유 메모리 늘어난 호스트", "mem|free_average"))

    def test_this_week_versus_last_week_survives_a_slow_clock(self):
        """QA 재검토: parse(b) 가 1ms 늦게 끝나면 겹침 판단이 거짓이 되어 "이번 주" 를 다시 밀었다(약 3%)."""
        svc = topn_service([], {"values": []})
        calls = []

        def slow(text):
            calls.append(text)
            span = svc._parse_time_range(text)
            return None if span is None else (span[0] + 5 * len(calls), span[1] + 5 * len(calls))
        a, pa, b, pb = trend.split_periods("이번 주 대비 지난주 CPU 많이 쓴 호스트", slow)
        self.assertIn("지난주", b)
        self.assertLess(pb[0], pa[0])                                   # 지난주가 앞
        self.assertEqual(pb[1], pa[0])

    def test_the_change_is_the_difference_of_the_numbers_on_screen(self):
        """2026-10-20 화면: 29.52 - 11.58 인데 +17.93(반올림 전 값끼리 뺀 것)이 나갔다."""
        key = "cpu|capacity_usagepct_average"
        rows = [{"id": "h1", "name": "esx09"}]
        svc0 = topn_service(rows, {"values": []})
        q = "지난주 대비 이번 주 가장 바빠진 호스트는?"
        _, pa, _, pb = trend.split_periods(q, svc0._parse_time_range)
        step = 3_600_000
        ends = range(pa[0] + step, pb[1] + 1, step)
        # 29.516 - 11.584 = 17.932 -> 17.93 이지만 화면은 29.52 와 11.58 -> 17.94 여야 한다.
        s = [(t, 29.516 if t - step >= pb[0] + step else 11.584) for t in ends]
        s = [(t, x) for t, x in s if not (pb[0] <= t - step < pb[0] + step)]
        stats = {"values": [{"resourceId": "h1", "stat-list": {"stat": [
            {"statKey": {"key": key}, "timestamps": [t for t, _ in s], "data": [x for _, x in s]}]}}]}
        out = asyncio.run(topn_service(rows, stats)._topn_query(q, key, "HostSystem", 5, True, None,
                                                                 as_reply=True))
        self.assertIn("11.58% → 29.52%, +17.94%p.", out["reply"].splitlines()[0])
        self.assertIn("| esx09 | 11.58 | 29.52 | +17.94%p |", out["reply"])


class TestTopNRows(unittest.TestCase):
    RESOURCES = [{"id": "r1", "name": "ds-big"}, {"id": "r2", "name": "ds-small"}]
    STATS = _stat_values([("r1", [300.0, 900.0]), ("r2", [100.0, 150.0])])

    def _run(self, request):
        svc = topn_service(self.RESOURCES, self.STATS)
        out = asyncio.run(
            svc._topn_query(request, "diskspace|used", "Datastore", 5, True, None))
        return svc, out

    def test_every_row_carries_its_unit(self):
        _, out = self._run("사용량이 가장 큰 데이터스토어")
        self.assertTrue(out.get("ok"), out)
        for row in out["data"]:
            with self.subTest(row["이름"]):
                self.assertEqual(row["단위"], "GB")
        self.assertIn("단위(unit) GB", out["note"])

    def test_the_rows_are_ranked_by_value(self):
        _, out = self._run("사용량이 가장 큰 데이터스토어")
        self.assertEqual([r["이름"] for r in out["data"]], ["ds-big", "ds-small"])

    def test_a_plain_ranking_reads_the_current_value(self):
        svc, out = self._run("사용량이 가장 큰 데이터스토어")
        self.assertIn("현재(current)", out["note"])
        # 열 이름이 무엇을 센 값인지 말한다(현재값 / 평균 / 최대 / 변화량).
        self.assertEqual(list(out["data"][0]), ["이름", "현재값", "단위"])
        self.assertTrue(svc.client.bodies[0].get("currentOnly"))

    def test_a_trend_question_reads_a_period_instead(self):
        svc, out = self._run("데이터스토어 사용량 추이")
        # 2026-10-07: 추이는 대상별 평균·최대·마지막 값으로 답한다.
        self.assertIn("기본 7일(default 7 days) 추이", out["note"])
        self.assertEqual(out["data"][0]["평균"], 600.0)
        self.assertEqual(out["data"][0]["최근"], 900.0)
        body = svc.client.bodies[0]
        self.assertNotIn("currentOnly", body)
        self.assertEqual(body["rollUpType"], "AVG")
        days = (body["end"] - body["begin"]) / 86_400_000
        self.assertAlmostEqual(days, 7, delta=0.1)

    def test_a_growth_question_ranks_by_the_change(self):
        _, out = self._run("가장 많이 늘어난 데이터스토어")
        self.assertIn("변화량", out["note"])
        # ds-big 은 600 늘고 ds-small 은 50 늘었다. 열 이름은 change -- value
        # 였을 때 모델이 그 숫자를 "평균" 이라고 적었다(2026-10-06).
        self.assertEqual(out["data"][0]["이름"], "ds-big")
        self.assertEqual(out["data"][0]["변화량"], 600.0)
        self.assertEqual(list(out["data"][0]), ["이름", "변화량", "단위"])


class ManyAlertsClient:
    """알림 166건(최근 순). 심각도 필터가 오면 그 심각도만."""

    LEVELS = ["WARNING", "WARNING", "CRITICAL", "IMMEDIATE"]

    async def send(self, prepared):
        crit = (prepared.body or {}).get("alertCriticality")
        alerts = []
        for i in range(166):
            level = self.LEVELS[i % 4] if i < 4 else "WARNING"
            if crit and level not in crit:
                continue
            alerts.append({"alertId": f"a{i:036d}", "resourceId": f"r{i:036d}",
                           "alertDefinitionName": "NTP Servers are not reachable" if i else "Objects are not receiving data",
                           "alertLevel": level, "status": "CANCELED", "alertImpact": "HEALTH",
                           "startTimeUTC": _kst_ms(10, 14, 21, 0) - i * 3600000})
        return 200, {"alerts": alerts}, {}


class TestAlertListShowsWhatItSays(unittest.TestCase):
    """2026-10-14 bvx-merged: "일주일 내에 ops 에 발생한 알람" 이 "15 of 166" 이라 하고 6행만
    그렸고, "가장 심각한 알람 5개만" 은 실제 1건을 "5 of 166 ... 나머지 161개" 로 옮겼다.
    들여쓴 JSON 행이 커서 상한에서 행이 잘렸는데 showing 은 자르기 전 수였다."""

    def _svc(self, cap=1500):
        index = ApiIndex()
        index.add_spec(DISCONNECT_SPEC, "product")
        config = Config(api_host="product", api_user="u", api_password="p",
                        max_response_chars=cap)
        return ToolService(config, index, ManyAlertsClient())

    def _table_rows(self, reply):
        return [line for line in reply.splitlines()
                if line.startswith("| ") and not line.startswith("| 알림(Alert)")]

    def test_the_count_in_the_first_line_is_the_number_of_rows_in_the_table(self):
        for cap in (1000, 1500, 2800):
            with self.subTest(cap=cap):
                out = asyncio.run(self._svc(cap).query(request="일주일 내에 ops 에 발생한 알람 보여줘", limit=15))
                rows = self._table_rows(out["reply"])
                self.assertIn(f"166건 중 {len(rows)}건 표시(showing {len(rows)} of 166)", out["reply"])
                self.assertLessEqual(wire_len(out), cap)
        out = asyncio.run(self._svc(2800).query(request="일주일 내에 ops 에 발생한 알람 보여줘", limit=15))
        self.assertEqual(len(self._table_rows(out["reply"])), 15)

    def test_the_most_severe_alerts_come_first_and_the_count_is_the_real_one(self):
        out = asyncio.run(self._svc().query(request="가장 심각한 알람 5개만 보여줘", top=5))
        rows = self._table_rows(out["reply"])
        self.assertIn("2건 중 2건 표시(showing 2 of 2)", out["reply"])
        # Operations 심각도는 Critical(빨강)이 Immediate(주황)보다 높다.
        self.assertIn("CRITICAL", rows[0])
        self.assertIn("IMMEDIATE", rows[1])
        self.assertIn("심각도 CRITICAL/IMMEDIATE 만", out["reply"])
        self.assertNotIn("나머지", out["reply"])     # Operations 에는 이어보기가 없다


class FailingAlertsClient:
    def __init__(self, status=500, raise_=False):
        self.status, self.raise_ = status, raise_

    async def send(self, prepared):
        if self.raise_:
            raise ConnectionError("ops unreachable")
        return self.status, {"message": "internal", "httpStatusCode": self.status}, {}


class TestAlertFailureIsNotZeroAlerts(unittest.TestCase):
    """2026-10-14 QA: 연결 실패가 "진행 중 알람 0건", HTTP 500 이 "알림 1건" 으로 ok:true 였다."""

    def _svc(self, client):
        index = ApiIndex()
        index.add_spec(DISCONNECT_SPEC, "product")
        return ToolService(Config(api_host="product", api_user="u", api_password="p",
                                  max_response_chars=1500), index, client)

    def test_a_failed_alert_read_says_it_failed(self):
        for client in (FailingAlertsClient(500), FailingAlertsClient(401), FailingAlertsClient(raise_=True)):
            for q in ("일주일 내에 발생한 알람 보여줘", "활성 알람 보여줘", "지난 24시간 알람 요약"):
                with self.subTest(q=q, client=vars(client)):
                    out = asyncio.run(self._svc(client).query(request=q))
                    text = json.dumps(out, ensure_ascii=False)
                    self.assertIn("조회 실패(alert query failed)", text)
                    self.assertNotIn("0건입니다", text)
                    self.assertFalse(out.get("ok"))

    def test_the_number_in_the_sentence_is_the_number_shown(self):
        index = ApiIndex()
        index.add_spec(DISCONNECT_SPEC, "product")
        svc = ToolService(Config(api_host="product", api_user="u", api_password="p",
                                 max_response_chars=2800), index, ManyAlertsClient())
        out = asyncio.run(svc.query(request="일주일 내에 발생한 알람 10개 보여줘"))
        self.assertIn("166건 중 10건 표시", out["reply"])


class TestGpuUsageWithATarget(unittest.TestCase):
    def test_a_named_host_or_cluster_or_average_is_not_the_fleet_ranking(self):
        hosts = [{"id": f"h{i}", "name": f"esx0{i}"} for i in range(1, 7)]
        svc = topn_service(hosts, _stat_values([(f"h{i}", [i * 10.0]) for i in range(1, 7)]))
        for q, name in (("GPU 사용률 보여줘", "esx03"), ("rainbow 클러스터 GPU 사용률", ""),
                        ("전체 GPU 사용률 평균", "")):
            with self.subTest(q=q, name=name):
                out = asyncio.run(svc._shared_routes(q, name=name))
                self.assertNotIn("상위 5개", json.dumps(out, ensure_ascii=False) if out else "")


class TestPlainGpuUsage(unittest.TestCase):
    """기준값 없는 "현재 GPU 사용량 보여줘" 가 no_match 로 끝났다(2026-10-14 bvx-merged)."""

    def test_a_plain_gpu_usage_question_ranks_the_gpu_hosts(self):
        hosts = [{"id": f"h{i}", "name": f"esx0{i}"} for i in range(1, 7)]
        svc = topn_service(hosts, _stat_values([(f"h{i}", [i * 10.0]) for i in range(1, 7)]))
        for q in ("현재 GPU 사용량 보여줘", "GPU 사용률 보여줘", "지금 GPU 얼마나 쓰고 있어?"):
            with self.subTest(q):
                out = asyncio.run(svc._shared_routes(q))
                self.assertIsNotNone(out, q)
                self.assertIn("GPU 사용률", out["reply"])
                self.assertIn("| esx06 |", out["reply"])

    def test_named_vm_memory_and_ranking_sentences_keep_their_own_paths(self):
        svc = topn_service([], {"values": []})
        for q in ("esx08 GPU 사용률", "esx08 GPU usage trend",
                  "GPU 사용률이 가장 높은 가상머신", "GPU 사용률이 가장 높은 호스트는?"):
            with self.subTest(q):
                self.assertIsNone(svc._gpu_ops_mode(q))
        # GPU 메모리 "사용량" 은 사용 표(mem)로 -- 할당 표(_gpu_query)는 예약만 보여 줘서
        # "프로파일 별로 vram 사용률" 에 사용 값 없이 답했다(2026-10-15 랩, 관리자 요청).
        for q in ("GPU 메모리 사용량 보여줘", "프로파일 별로 vram 사용률 보여줘"):
            with self.subTest(q):
                self.assertEqual(svc._gpu_ops_mode(q), "mem")


class TestTrendWordsRankByTheChange(unittest.TestCase):
    """"줄어든" 은 가장 많이 줄어든 것부터 세운다. 예전에는 줄어든 것을 물어도
    늘어난 것이 맨 위였다."""

    RESOURCES = [{"id": "h1", "name": "esx-up"}, {"id": "h2", "name": "esx-down"},
                 {"id": "h3", "name": "esx-flat"}]
    # 변화량(끝-시작): up +30, down -40, flat 0
    STATS = _stat_values([("h1", [20.0, 50.0]), ("h2", [70.0, 30.0]),
                          ("h3", [40.0, 40.0])])

    def _run(self, request, stat_key):
        svc = topn_service(self.RESOURCES, self.STATS)
        n, descending = svc._detect_top_n(request) or (5, True)
        out = asyncio.run(svc._topn_query(request, stat_key, "HostSystem",
                                          n, descending, None))
        return svc, out

    def test_the_most_shrunk_comes_first(self):
        q = "지난 일주일간 메모리 가장 많이 줄어든 호스트"
        svc, out = self._run(q, "mem|usage_average")
        self.assertTrue(svc._detect_growth_mode(q))
        self.assertEqual([r["이름"] for r in out["data"]],
                         ["esx-down", "esx-flat", "esx-up"])
        self.assertEqual(out["data"][0]["변화량"], -40.0)
        self.assertIn("지난 7일(last 7 days) 변화량", out["note"])
        self.assertIn("감소 큰 순", out["note"])


# esx09 실측(2026-10-06, 5분 원본) 일부: 13:09:25 KST 에 64.83 피크.
_T0 = int(datetime.datetime(2026, 10, 6, 12, 59, 25,
                            tzinfo=datetime.timezone(datetime.timedelta(hours=9))).timestamp() * 1000)
_FIVE_MIN = 5 * 60 * 1000


def _stamped(rid, series):
    return {"resourceId": rid, "stat-list": {"stat": [{
        "statKey": {"key": "cpu|capacity_usagepct_average"},
        "timestamps": [_T0 + i * _FIVE_MIN for i in range(len(series))],
        "data": list(series)}]}}


class TestATrendShowsWhatTheChartShows(unittest.TestCase):
    """"지난 24시간 ESXi CPU 사용률 추이" 는 Operations 차트와 같은 숫자로.

    2026-10-06 Playground: 추이를 끝-시작 숫자 하나로 답했더니 평균 75% 인
    esx10 이 1.67 로 맨 아래였고, 모델은 그 숫자를 "평균" 이라고 적었다. 또
    1시간 평균으로 조회해 esx09 의 5분 피크 64.83% 가 21.09% 로 묻혔다."""

    RESOURCES = [{"id": "h9", "name": "esx09"}, {"id": "h10", "name": "esx10"}]
    STATS = {"values": [_stamped("h9", [10.45, 53.62, 64.83, 10.72]),
                        _stamped("h10", [75.0, 76.0, 77.0, 76.0])]}
    Q = "지난 24시간 동안 ESXi CPU 사용률 추이 보여줘"

    def _run(self):
        svc = topn_service(self.RESOURCES, self.STATS)
        n, descending = svc._detect_top_n(self.Q) or (5, True)
        out = asyncio.run(svc._topn_query(self.Q, "cpu|capacity_usagepct_average",
                                          "HostSystem", n, descending, None))
        return svc, out

    def test_a_trend_is_not_a_change_ranking(self):
        svc, out = self._run()
        self.assertFalse(svc._detect_growth_mode(self.Q))
        self.assertNotIn("변화량", out["data"][0])

    def test_each_row_has_average_peak_and_latest(self):
        # 열 이름은 한국어 -- 모델이 표 머리글로 그대로 옮긴다.
        _, out = self._run()
        self.assertEqual([r["이름"] for r in out["data"]], ["esx10", "esx09"])
        quiet = out["data"][1]
        self.assertEqual(list(quiet), ["이름", "평균", "최대", "최근", "단위"])
        self.assertEqual(quiet["최대"], 64.83)
        self.assertEqual(quiet["최근"], 10.72)
        self.assertAlmostEqual(quiet["평균"], 34.9, places=1)
        self.assertEqual(quiet["단위"], "%")

    def test_a_day_is_read_as_raw_five_minute_samples(self):
        svc, out = self._run()
        body = svc.client.bodies[0]
        self.assertEqual(body["end"] - body["begin"], 24 * 3600 * 1000)
        self.assertNotIn("rollUpType", body)
        self.assertNotIn("intervalType", body)
        self.assertIn("지난 24시간(last 24 hours) 추이", out["note"])
        self.assertIn("5분 단위", out["note"])

    def test_a_full_day_of_samples_is_read_to_the_end(self):
        # 2026-10-07 실서버: 하루 288개 중 앞 200개만 읽혀(redact 의 목록 상한)
        # 09:04 의 진짜 최대 86.77 과 마지막 값이 빠지고 85.16 이 최대로 나갔다.
        series = [76.0] * 288
        series[250] = 86.77            # 앞 200개 밖의 최대
        series[-1] = 76.5
        svc = topn_service([{"id": "h10", "name": "esx10"}],
                           {"values": [_stamped("h10", series)]})
        out = asyncio.run(svc._topn_query(self.Q, "cpu|capacity_usagepct_average",
                                          "HostSystem", 5, True, None))
        row = out["data"][0]
        self.assertEqual(row["최대"], 86.77)
        self.assertEqual(row["최근"], 76.5)

    def test_four_hosts_fit_under_the_platform_cap(self):
        # 2026-10-07 실서버: 행이 커서 4대 중 2대만 나갔다.
        hosts = [{"id": f"h{i}", "name": f"esx{i:02d}.rainbow.lab"} for i in range(8, 12)]
        stats = {"values": [_stamped(f"h{i}", [76.64, 85.16, 76.33]) for i in range(8, 12)]}
        svc = topn_service(hosts, stats)
        svc.config.max_response_chars = 1000
        out = asyncio.run(svc._topn_query(self.Q, "cpu|capacity_usagepct_average",
                                          "HostSystem", 5, True, None))
        self.assertEqual(len(out["data"]), 4, out["note"])
        self.assertLessEqual(wire_len(out), 1000)

    def test_longer_periods_are_still_bucketed(self):
        svc = topn_service([], {"values": []})
        day = 24 * 3600 * 1000
        self.assertEqual(svc._pick_interval((0, day)), (None, None))
        self.assertEqual(svc._pick_interval((0, day + 3600 * 1000)), ("HOURS", 1))
        self.assertEqual(svc._pick_interval((0, 7 * day)), ("HOURS", 6))
        # 6개월도 1일 묶음 -- 7일 묶음은 끝 시각이라 데이터 시작일이 최대 7일 늦게 나갔다.
        self.assertEqual(svc._pick_interval((0, 180 * day)), ("DAYS", 1))


class TestAKindListingKeepsRowsNotColumns(unittest.TestCase):
    """리소스 레코드는 열이 많다. 상한 안에서는 행이 열보다 중요하다."""

    FAT = [{"name": f"ds-{i}", "health": "GREEN", "state": "STARTED",
            "status": "DATA_RECEIVING", "identifier": f"uuid-{i}"*3,
            "adapterKindKey": "VMWARE", "resourceKindKey": "Datastore",
            "creationTime": 1757000000000 + i, "dtEnabled": True,
            "links": [{"href": f"/suite-api/api/resources/uuid-{i}"}]}
           for i in range(15)]

    def test_the_default_columns_are_the_four_people_read(self):
        svc = service([])
        self.assertEqual(svc.LIST_COLUMNS, "name,health,state,status")

    def test_projecting_leaves_far_more_room_for_rows(self):
        from product_mcp.api_client import compact_rows, project
        svc = service([])
        full = wire_len(self.FAT)                       # 5,442
        lean = wire_len(compact_rows(project(self.FAT, svc.LIST_COLUMNS)))
        self.assertLess(lean * 3, full, f"lean {lean} vs full {full}")
        # 15개가 다 들어가지는 "않는다"(1,422 > 1,000). 열을 줄이면 2개가
        # 10개쯤 되지만 끝까지 보려면 이어보기가 있어야 한다. 그건 다음 패치다.
        self.assertGreater(lean, 1000)
        per_row = lean / len(self.FAT)
        self.assertGreater(1000 / per_row, 8, "상한 안에 여덟 줄은 들어가야 한다")

    def test_a_projection_that_matches_nothing_keeps_the_data(self):
        # fail-open: 이름이 하나도 안 맞으면 원래 데이터를 그대로 준다.
        from product_mcp.api_client import project
        rows = [{"unexpected": 1}]
        self.assertEqual(project(rows, "name,health,state,status"), rows)


class TestDayWordsAreParsedInKst(unittest.TestCase):
    """"어제 오후 6시부터 오늘 오전 8시까지" 를 그 시각 그대로, KST 로.

    2026-09-14 Playground: 서버가 "어제" 만 보고 UTC 자정 기준 하루를 잡아
    범위 밖(오늘 08:57 KST) 알림을 돌려줬다. 표시는 KST, 필터는 UTC 인 채로
    에러 없이 그럴듯한 목록이 나오는 조용히 틀린 답."""

    # 2026-09-14 14:20 KST (= 05:20 UTC)
    NOW = int(datetime.datetime(2026, 9, 14, 5, 20,
                                tzinfo=datetime.timezone.utc).timestamp() * 1000)

    def setUp(self):
        self.svc = service([])

    def kst(self, ms):
        return (datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc)
                + datetime.timedelta(hours=9)).strftime("%m-%d %H:%M")

    def span(self, text):
        s = self.svc._parse_time_range(text, now_ms=self.NOW)
        return (self.kst(s[0]), self.kst(s[1])) if s else None

    def test_yesterday_evening_to_this_morning_is_taken_literally(self):
        self.assertEqual(self.span("어제 오후 6시부터 오늘 오전 8시까지 심각도 높은 경고"),
                         ("09-13 18:00", "09-14 08:00"))

    def test_yesterday_alone_is_a_kst_calendar_day(self):
        self.assertEqual(self.span("어제 심각한 알림"), ("09-13 00:00", "09-14 00:00"))

    def test_today_runs_up_to_now(self):
        self.assertEqual(self.span("오늘 알림"), ("09-14 00:00", "09-14 14:20"))

    def test_since_a_time_runs_up_to_now(self):
        self.assertEqual(self.span("어제 저녁 6시 이후 알림"), ("09-13 18:00", "09-14 14:20"))

    def test_until_a_time_starts_at_midnight(self):
        self.assertEqual(self.span("오늘 오전 8시까지 경고"), ("09-14 00:00", "09-14 08:00"))

    def test_a_count_after_a_day_word_is_not_a_clock_time(self):
        # "어제 5개" 의 5 는 시각이 아니다
        self.assertEqual(self.span("어제 5개 알림"), ("09-13 00:00", "09-14 00:00"))

    def test_relative_periods_still_work(self):
        s = self.svc._parse_time_range("지난 24시간 CPU", now_ms=self.NOW)
        self.assertEqual(s[1] - s[0], 24 * 3600 * 1000)


class TestThresholdQuestionsUsePeaksAndFilter(unittest.TestCase):
    """"N 초과가 몇 번 / N 이상인 것 전부" 는 평균이 아니라 구간 최대값으로.

    2026-09-14: "esx08 datastore latency 0.05ms 초과 몇 번" 이 일주일을 6시간
    평균 28개로 보고 있었다. 5분짜리 스파이크는 6시간 평균에 묻히므로 스파이크가
    있는 환경에서는 "0회" 가 조용히 틀린 답이 된다. 초과/이상·최고/최대 질문은
    rollUpType=MAX 로 조회하고, 여러 대상이면 조건에 맞는 것을 전부 돌려준다."""

    RESOURCES = [{"id": "r1", "name": "vm-hot"}, {"id": "r2", "name": "vm-warm"},
                 {"id": "r3", "name": "vm-cold"}]
    # 구간별 값 세 개씩. 최대값: hot 95, warm 60, cold 12 / 평균: 85, 50, 4.
    STATS = _stat_values([("r1", [80.0, 95.0, 80.0]),
                          ("r2", [40.0, 60.0, 50.0]),
                          ("r3", [3.0, 12.0, -3.0])])

    def _run(self, request):
        svc = topn_service(self.RESOURCES, self.STATS)
        out = asyncio.run(
            svc._topn_query(request, "cpu|usage_average", "VirtualMachine", 5, True, None))
        return svc, out

    def test_an_over_threshold_reads_interval_maxima(self):
        svc, out = self._run("한달 내 최고 사용률 기준으로 90% 이상 사용한 적 있는 VM")
        self.assertEqual(svc.client.bodies[0]["rollUpType"], "MAX")
        self.assertEqual([r["이름"] for r in out["data"]], ["vm-hot"])
        self.assertEqual(out["matched"], 1)
        self.assertIn("최대값", out["note"])

    def test_an_under_threshold_keeps_the_average_and_sorts_low_first(self):
        svc, out = self._run("지난 30일간 CPU 사용률 5% 미만인 유휴 VM 목록")
        self.assertEqual(svc.client.bodies[0]["rollUpType"], "AVG")
        self.assertEqual([r["이름"] for r in out["data"]], ["vm-cold"])

    def test_without_a_count_every_match_is_returned(self):
        _, out = self._run("CPU 사용률이 30% 이상인 VM 전부")
        self.assertEqual({r["이름"] for r in out["data"]}, {"vm-hot", "vm-warm"})
        self.assertEqual(out["showing"], 2)

    def test_an_explicit_count_still_caps_the_rows(self):
        # 실제 경로에서는 _detect_top_n 이 "상위 1개" 를 n=1 로 넘긴다.
        svc = topn_service(self.RESOURCES, self.STATS)
        out = asyncio.run(svc._topn_query(
            "CPU 사용률이 30% 이상인 VM 상위 1개", "cpu|usage_average",
            "VirtualMachine", 1, True, None))
        self.assertEqual([r["이름"] for r in out["data"]], ["vm-hot"])
        self.assertEqual(out["matched"], 2)

    def test_zero_matches_is_said_to_be_zero_not_missing(self):
        _, out = self._run("CPU 사용률이 99% 이상인 VM")
        self.assertTrue(out["ok"])
        self.assertEqual(out["data"], [])
        self.assertIn("0개", out["note"])

    def test_a_peak_ranking_without_a_threshold_also_uses_max(self):
        svc, out = self._run("지난 일주일 동안 CPU 사용률이 가장 높았던 VM 5개")
        self.assertEqual(svc.client.bodies[0]["rollUpType"], "MAX")
        self.assertEqual(out["data"][0]["최대값"], 95.0)

    def test_a_plain_average_ranking_is_unchanged(self):
        svc, out = self._run("지난 일주일 CPU 사용률 상위 3개 VM")
        self.assertEqual(svc.client.bodies[0]["rollUpType"], "AVG")
        self.assertEqual(out["data"][0]["평균"], 85.0)

    def test_rollup_choice_for_a_single_object(self):
        svc = topn_service(self.RESOURCES, self.STATS)
        self.assertEqual(svc._rollup_for("latency 10ms 초과 몇 번", (10.0, True)), "MAX")
        self.assertEqual(svc._rollup_for("CPU 5% 미만", (5.0, False)), "AVG")
        self.assertEqual(svc._rollup_for("지난 24시간 CPU 사용률 추이", None), "AVG")
        self.assertEqual(svc._rollup_for("지난 7일 메모리 최고치", None), "MAX")


class TestBareLatencyIsUnderstood(unittest.TestCase):
    """"esx08 의 Latency 가 10ms 초과" 처럼 낱말만 쓴 latency 도 지표로 읽는다.

    2026-09-14: "datastore latency" 두 낱말이 붙어 있지 않으면 no_metric 으로
    떨어져 모델이 "Latency 지표는 지원되지 않는다" 고 답했다(지원되는 지표다)."""

    def setUp(self):
        self.svc = service([])

    def test_a_bare_latency_word_maps_to_the_host_key(self):
        self.assertEqual(self.svc._detect_stat_key("esx08 의 Latency 가 10ms 초과"),
                         self.svc._HOST_LATENCY)

    def test_the_key_follows_the_resolved_kind(self):
        self.assertEqual(self.svc._latency_key_for_kind(self.svc._HOST_LATENCY, "VirtualMachine"),
                         self.svc._VM_LATENCY)
        self.assertEqual(self.svc._latency_key_for_kind(self.svc._VM_LATENCY, "HostSystem"),
                         self.svc._HOST_LATENCY)
        self.assertEqual(self.svc._latency_key_for_kind("mem|usage_average", "HostSystem"),
                         "mem|usage_average")


METRIC_SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://product"}], "paths": {
    "/api/resources": {"get": {
        "operationId": "getResources", "summary": "list resources",
        "parameters": [{"name": "name", "in": "query",
                        "schema": {"type": "array", "items": {"type": "string"}}}],
        "responses": {"200": {"description": "ok"}}}},
    "/suite-api/api/resources/{id}/stats": {"get": {
        "operationId": "get_suite_api_api_resources_id_stats", "summary": "stats",
        "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}},
                       {"name": "statKey", "in": "query",
                        "schema": {"type": "array", "items": {"type": "string"}}},
                       {"name": "begin", "in": "query", "schema": {"type": "integer"}},
                       {"name": "end", "in": "query", "schema": {"type": "integer"}},
                       {"name": "rollUpType", "in": "query", "schema": {"type": "string"}},
                       {"name": "intervalType", "in": "query", "schema": {"type": "string"}},
                       {"name": "intervalQuantifier", "in": "query", "schema": {"type": "integer"}}],
        "responses": {"200": {"description": "ok"}}}},
    "/suite-api/api/resources/{id}/relationships/{relationshipType}": {"get": {
        "operationId": "getRelationship", "summary": "related resources",
        "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}},
                       {"name": "relationshipType", "in": "path", "required": True,
                        "schema": {"type": "string", "enum": ["PARENT", "CHILD", "ALL"]}}],
        "responses": {"200": {"description": "ok"}}}},
}}


class RoutedClient:
    """이름 찾기 / 부모 찾기 / stats 를 URL 로 나눠 답하는 대역.
    stats 는 (resourceId, statKey) 가 맞을 때만 값을 준다."""

    def __init__(self, resources, parents, series):
        self.resources, self.parents, self.series = resources, parents, series
        self.urls = []

    async def send(self, prepared):
        url = str(prepared.url)
        self.urls.append(url)
        if "/relationships/" in url:
            return 200, {"resourceList": self.parents}, {}
        if "/stats" in url:
            asked = (prepared.query or {}).get("statKey") or []
            for (rid, key), data in self.series.items():
                if f"/resources/{rid}/stats" in url and key in asked:
                    return 200, {"values": [{"resourceId": rid, "stat-list": {"stat": [
                        {"statKey": {"key": key}, "data": data,
                         "timestamps": [_T0 + i * 6 * 3600 * 1000 for i in range(len(data))]}]}}]}, {}
            return 200, {"values": []}, {}
        return 200, {"resourceList": self.resources}, {}

    async def health(self):
        return {"reachable": True}


def metric_service(resources, parents, series):
    index = ApiIndex()
    index.add_spec(METRIC_SPEC, "product")
    config = Config(api_host="product", api_user="u", api_password="p",
                    max_response_chars=2_800)
    return ToolService(config, index, RoutedClient(resources, parents, series))


class TestTrendStartDateComesFromTheSeriesInTheTable(unittest.TestCase):
    """2026-10-16 Open WebUI "esx08 GPU 전력 추이": Operations 가 같은 키에 묶음 두 개를
    돌려준다(09-21 부터 실제 값, 09-16 부터 0W). 첫 줄은 "전체 데이터 2026-09-16 ~" 인데
    표와 주별 표는 09-21 부터였다 -- 날짜는 두 묶음에서, 값은 첫 묶음에서 읽었다."""

    def test_the_first_line_starts_on_the_same_day_as_the_table(self):
        day = 24 * 3600 * 1000
        t0 = _T0 - 20 * day                                              # 오늘 이전에 끝나게
        late = [(t0 + (5 + i) * day, 40.0 + i) for i in range(10)]       # 표에 쓰이는 묶음
        early = [(t0 + i * day, 0.0) for i in range(15)]                # 더 일찍 시작하는 다른 묶음
        resources = [{"id": "h8", "name": "esx08", "kind": "HostSystem", "adapter": "VMWARE"}]

        class TwoSeriesClient(RoutedClient):
            async def send(self, prepared):
                if "/stats" in str(prepared.url):
                    key = ((prepared.query or {}).get("statKey") or [""])[0]
                    return 200, {"values": [{"resourceId": "h8", "stat-list": {"stat": [
                        {"statKey": {"key": key}, "timestamps": [t for t, _ in s], "data": [x for _, x in s]}
                        for s in (late, early)]}}]}, {}
                return await super().send(prepared)

        index = ApiIndex()
        index.add_spec(METRIC_SPEC, "product")
        config = Config(api_host="product", api_user="u", api_password="p", max_response_chars=2_800)
        svc = ToolService(config, index, TwoSeriesClient(resources, [], {}))
        out = asyncio.run(svc._metric_query("esx08 GPU 전력 추이", "esx08",
                                            svc._detect_stat_key("GPU 전력"), None))
        # 1일 묶음 시각은 구간 끝이라 하루 앞이 그 날이다.
        first_day = svc._kst(late[0][0] - day)[:10]
        self.assertIn(f"전체 데이터(all data) {first_day} ~", out["reply"])
        self.assertNotIn(svc._kst(early[0][0] - day)[:10], out["reply"].splitlines()[0])

    def test_a_whole_history_trend_does_not_send_the_numbers_twice(self):
        # 2026-10-16: 같은 숫자가 reply 표와 data 에 두 번 실려 1,314자가 됐고, 지시문이 긴
        # bvx-merged 는 빈 답을 냈다. 상한(2,800) 안이어도 전체 추이는 reply 만 보낸다.
        day = 24 * 3600 * 1000
        t0 = _T0 - 20 * day
        resources = [{"id": "h8", "name": "esx08", "kind": "HostSystem", "adapter": "VMWARE"}]
        svc = metric_service(resources, [], {("h8", "gpu|power.used_latest"): [40.0 + i for i in range(10)]})
        out = asyncio.run(svc._metric_query("esx08 GPU 전력 추이", "esx08",
                                            svc._detect_stat_key("GPU 전력"), None))
        # "주별" 은 모델이 "주례" 로 옮겼다 -- 표 제목은 "7일 단위(weekly)".
        self.assertIn("7일 단위(weekly):", out["reply"])
        self.assertNotIn("주별", out["reply"])
        self.assertNotIn("data", out)
        # 기간을 말한 추이(전체 추이가 아님)는 그대로 data 를 둔다.
        out = asyncio.run(svc._metric_query("지난 24시간 esx08 GPU 전력 추이", "esx08",
                                            svc._detect_stat_key("GPU 전력"), None))
        self.assertIn("data", out)


def set_clock_kst(test: unittest.TestCase, at: str) -> int:
    """time.time and datetime.now at the KST minute `at` for one test; its epoch ms. Not pin_clock_kst: that keeps today's date."""
    from unittest import mock
    real = datetime.datetime
    now = real.fromisoformat(at).replace(tzinfo=datetime.timezone(datetime.timedelta(hours=9)))

    class Set(real):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)
    for p in (mock.patch("time.time", lambda: now.timestamp()), mock.patch.object(datetime, "datetime", Set)):
        p.start()
        test.addCleanup(p.stop)
    return int(now.timestamp() * 1000)


class TestTheTrendChartOverTheNewYear(unittest.TestCase):
    """A month of values that ended long ago lost its chart once the points were measured to now (84 days after the first value),
    and labels without a year do not say which side of New Year they are on. The clock is set: this was found by turning it."""

    CLOCKS = ("2026-12-31T23:50", "2027-01-01T00:10", "2027-02-10T14:00", "2028-02-29T14:00")
    DAY_MS = 86_400_000

    def ask(self, request, series, cap=2_800):
        class Dated(RoutedClient):
            async def send(self, prepared):
                q = prepared.query or {}
                if "/stats" not in str(prepared.url):
                    return await super().send(prepared)
                lo, hi = (int((q.get(k) or [0])[0] if isinstance(q.get(k), list) else q.get(k) or 0) for k in ("begin", "end"))
                pts = [(t, x) for t, x in series if (not lo or t >= lo) and (not hi or t <= hi)]
                key = q.get("statKey") or [""]
                return 200, {"values": [{"resourceId": "h8", "stat-list": {"stat": [{"statKey": {"key": key[0] if isinstance(key, list) else key},
                             "timestamps": [t for t, _ in pts], "data": [x for _, x in pts]}]}}]}, {}
        resources = [{"id": "h8", "name": "esx08", "kind": "HostSystem", "adapter": "VMWARE"}]
        svc = metric_service(resources, [], {})
        svc.config.max_response_chars = cap
        svc.client = svc._client = Dated(resources, [], {})
        return asyncio.run(svc._metric_query(request, "esx08", svc._detect_stat_key("GPU 전력"), None))["reply"]

    def chart(self, reply):
        self.assertIn("```mermaid", reply)
        title = re.search(r'title "『 esx08 GPU 전력 추이 \((.*?) KST\) 』"', reply).group(1)
        names = re.findall(r'"([^"]*)"', re.search(r'x-axis "[^"]*" \[(.*?)\]', reply).group(1))
        points = re.search(r"line \[(.*?)\]", reply).group(1).split(", ")
        self.assertEqual(len(names), len(points))
        self.assertEqual(len(set(names)), len(names), names)                  # mermaid merges equal names into one slot
        return title, [n for n in names if re.match(r"\d", n)], points

    def test_a_month_that_ended_long_ago_is_still_drawn(self):
        first = int(datetime.datetime(2026, 10, 6, tzinfo=datetime.timezone.utc).timestamp() * 1000)
        month = [(first + i * self.DAY_MS, 40.0 + i % 17) for i in range(30)]
        for at in self.CLOCKS[:3]:                                            # a year back is all that is read: none of it in 2028
            with self.subTest(at=at):
                set_clock_kst(self, at)
                title, names, points = self.chart(self.ask("esx08 GPU 전력 추이 그래프 그려줘", month))
                self.assertEqual(title, ("" if at < "2027" else "2026-") + "10-05 ~ 11-04 09:00")   # where the values are, not to today
                self.assertGreaterEqual(len(points), 5)
                self.assertEqual(names[0], "10-05")

    def test_a_history_over_the_new_year_says_which_year(self):
        for at, back, want in (("2026-12-31T23:50", 200, ""), ("2027-01-01T00:10", 60, "2026"), ("2027-02-10T14:00", 80, "2026"),
                               ("2027-02-10T14:00", 360, "2026"), ("2028-02-29T14:00", 80, "2027"), ("2028-02-29T14:00", 360, "2027")):
            with self.subTest(at=at, back=back):
                now = set_clock_kst(self, at)
                day0 = now // self.DAY_MS * self.DAY_MS
                title, names, _points = self.chart(self.ask("esx08 GPU 전력 추이 그래프 그려줘", [(day0 - i * self.DAY_MS, 40.0 + i % 17) for i in range(back, -1, -1)],
                                                              cap=1_500 if back > 200 else 2_800))      # a year: the table is folded for the chart there
                marked = [n for n in names if len(n) == 10]
                if want:
                    self.assertRegex(title, rf"^{want}-\d\d-\d\d ~ {at[:4]}-\d\d-\d\d \d\d:\d\d$")
                    self.assertLessEqual(len(marked), 1)                      # one label carries the year: more would overlap
                    self.assertTrue(all(n.startswith(at[:4] + "-0") for n in marked), names)
                    if any(n < "03" for n in names[1:]):
                        self.assertEqual(len(marked), 1, names)
                else:
                    self.assertRegex(title, r"^\d\d-\d\d ~ 12-31 23:50$")
                    self.assertEqual(marked, [])
                self.assertLessEqual(len(names), 9)

    def days(self, now, first, last):
        """One value a day, from `first` days ago to `last` days ago, stamped at 09:00 KST as Operations stamps a UTC day."""
        day0 = now // self.DAY_MS * self.DAY_MS
        return [(day0 - i * self.DAY_MS, 40.0 + i % 17) for i in range(first, last - 1, -1)]

    def test_a_point_is_never_shorter_than_the_average_read(self):
        """Four or five daily averages were drawn as "12시간 평균" (#1177 QA)."""
        for at in ("2026-12-28T14:00", "2027-01-01T00:10", "2027-02-10T14:00"):
            for n, word in ((4, "1일"), (5, "1일"), (6, "1일"), (11, "1일"), (14, "2일")):
                for ago in (0, 10):
                    with self.subTest(at=at, n=n, ago=ago):
                        now = set_clock_kst(self, at)
                        reply = self.ask("esx08 GPU 전력 추이 그래프 그려줘", self.days(now, ago + n - 1, ago))
                        self.assertIn(f'x-axis "날짜 (KST, {word} 평균)"', reply)
                        self.assertIn(f"한 점은 {word} 평균", reply)
                        if n < 14:
                            self.assertEqual(len(self.chart(reply)[2]), n)
        now = set_clock_kst(self, "2026-12-28T14:00")
        hours = [(now - i * 3_600_000, 40.0 + i % 17) for i in range(24 * 9, -1, -1)]
        for said, axis in (("지난 24시간", "시간 (KST, 2시간 평균)"), ("지난 3일", "시간 (KST, 6시간 평균)"), ("지난 7일", "날짜 (KST, 1일 평균)")):
            self.assertIn(f'x-axis "{axis}"', self.ask(f"esx08 {said} GPU 전력 추이 그래프 그려줘", hours), said)

    def test_the_first_line_says_where_the_values_stop(self):
        """The head ran to now and the chart to the last value, with nothing to say why (#1177 QA)."""
        for at, last in (("2026-12-28T14:00", "2026-12-18"), ("2027-01-01T00:10", "2026-12-21"), ("2027-02-10T14:00", "2027-01-31")):
            now = set_clock_kst(self, at)
            for q in ("esx08 GPU 전력 추이 그래프 그려줘", "esx08 GPU 전력 추이"):
                with self.subTest(at=at, q=q):
                    self.assertIn(f"{at.replace('T', ' ')} KST(마지막 값(last value) {last}), 31일(days)", self.ask(q, self.days(now, 40, 10)).split("\n")[0])
                    for ago in (0, 1):                                        # the values go on: the line it was
                        self.assertIn(f"{at.replace('T', ' ')} KST, 31일(days)", self.ask(q, self.days(now, ago + 30, ago)).split("\n")[0])

    def test_short_of_room_the_chart_and_the_table_outlast_that_day(self):
        now = set_clock_kst(self, "2026-12-28T14:00")
        for cap, q, kept in ((1_500, "esx08 GPU 전력 추이 그래프 그려줘", "```mermaid"), (1_000, "esx08 GPU 전력 추이", "7일 단위(weekly):")):
            with self.subTest(cap=cap):
                reply = self.ask(q, self.days(now, 40, 3), cap=cap)
                self.assertIn(kept, reply)
                self.assertNotIn("last value", reply)
                self.assertIn("last value", self.ask(q, self.days(now, 40, 3)))

    def test_the_chart_asked_for_is_there_whatever_the_table_takes(self):
        """140 days that ended ten days ago: the tables alone fitted without that day, and the chart was never tried (Codex, #1177)."""
        now = set_clock_kst(self, "2026-12-28T14:00")
        for cap in (1_500, 2_000, 2_800):
            for ago in (0, 10):                                               # values that go on lost it too, from 20 weeks at 2,000
                for n in range(20, 355, 12):
                    with self.subTest(cap=cap, days=n, ago=ago):
                        self.assertIn("```mermaid", self.ask("esx08 GPU 전력 추이 그래프 그려줘", self.days(now, n + ago - 1, ago), cap=cap))

    def test_values_of_another_year_alone_say_the_year(self):
        for at, first, last, want in (("2027-01-01T00:10", 40, 10, "2026-11-20 ~ 12-21 09:00"), ("2027-02-10T14:00", 120, 60, "2026-10-12 ~ 12-12 09:00"),
                                      ("2027-02-10T14:00", 30, 10, "01-10 ~ 01-31 09:00"), ("2026-12-28T14:00", 120, 60, "08-29 ~ 10-29 09:00")):
            with self.subTest(at=at, want=want):
                now = set_clock_kst(self, at)
                self.assertEqual(self.chart(self.ask("esx08 GPU 전력 추이 그래프 그려줘", self.days(now, first, last)))[0], want)
        now = set_clock_kst(self, "2027-02-10T14:00")
        hours = [(now - i * 3_600_000, 40.0 + i % 17) for i in range(24 * 100, -1, -1)]
        self.assertEqual(self.chart(self.ask("esx08 지난달 GPU 전력 추이 그래프 그려줘", hours))[0], "01-01 00:00 ~ 02-01 00:00")
        self.assertEqual(self.chart(self.ask("esx08 12월 10일부터 12월 20일까지 GPU 전력 추이 그래프 그려줘", hours))[0], "2026-12-10 00:00 ~ 12-21 00:00")

    def test_a_period_said_over_the_new_year(self):
        now = set_clock_kst(self, "2027-01-01T00:10")
        hours = [(now - i * 3_600_000, 40.0 + i % 17) for i in range(24 * 40, -1, -1)]
        title, names, _ = self.chart(self.ask("esx08 지난 24시간 GPU 전력 추이 그래프 그려줘", hours))
        self.assertEqual(title, "2026-12-31 00:10 ~ 2027-01-01 00:10")
        self.assertTrue(all(len(n) <= 11 for n in names), names)
        title, names, _ = self.chart(self.ask("esx08 지난 30일 GPU 전력 추이 그래프 그려줘", hours))
        self.assertEqual(title, "2026-12-02 00:10 ~ 2027-01-01 00:10")

    def test_only_the_first_label_shown_of_the_new_year_carries_it(self):
        kst = datetime.timezone(datetime.timedelta(hours=9))
        start = int(datetime.datetime(2026, 12, 20, tzinfo=kst).timestamp() * 1000)
        names = trend.axis_names([start + i * 2 * self.DAY_MS for i in range(12)], 2 * self.DAY_MS, 24 * self.DAY_MS)
        self.assertEqual([n for n in names if n[0].isdigit()], ["12-20", "12-24", "12-28", "2027-01-01", "01-05", "01-09"])
        names = trend.axis_names([start + i * self.DAY_MS for i in range(8)], self.DAY_MS, 8 * self.DAY_MS)
        self.assertEqual([n for n in names if n[0].isdigit()], [f"12-{d}" for d in range(20, 27)])


class TestAWholeHistoryTrendIsDrawnWhenAChartIsAsked(unittest.TestCase):
    """2026-11-05 159 "esx10 CPU 추이 그래프 그려줘": 기간이 없으면 전체 이력이라 표만 나갔고 모델이 그 표로 막대그래프를
    제멋대로 그렸다(제목 『 』 없음, 세로축 이름이 눈금과 겹침, 읽는 법 없음). 같은 문장에 "지난 7일" 을 붙이면 서버가 그린
    선그래프가 나왔다 -- 그리라는 말이 있으면 전체 이력도 그 선그래프로."""

    def _reply(self, request):
        resources = [{"id": "h8", "name": "esx08", "kind": "HostSystem", "adapter": "VMWARE"}]
        svc = metric_service(resources, [], {("h8", "gpu|power.used_latest"): [40.0 + (i % 17) for i in range(120)]})   # 6시간 간격 30일
        out = asyncio.run(svc._metric_query(request, "esx08", svc._detect_stat_key("GPU 전력"), None))
        return out["reply"]

    def test_a_drawing_word_gives_the_same_line_chart_as_a_ranged_trend(self):
        for request in ("esx08 GPU 전력 추이 그래프 그려줘", "esx08 GPU 전력 추이 차트", "esx08 GPU 전력 추이를 그려줘"):
            reply = self._reply(request)
            self.assertIn("```mermaid", reply, request)
            self.assertIn("xychart-beta", reply, request)
            self.assertIn("title \"『 esx08 GPU 전력 추이 (", reply, request)
            self.assertIn("※ 읽는 법: 가로는 날짜(KST)", reply, request)

    def test_the_order_is_summary_chart_caption_then_the_weekly_table(self):
        reply = self._reply("esx08 GPU 전력 추이 그래프 그려줘")
        at = [reply.index(x) for x in ("전체 데이터(all data)", "```mermaid", "※ 읽는 법", "7일 단위(weekly):")]
        self.assertEqual(at, sorted(at), at)
        # 그림 앞뒤 빈 줄 한 줄씩(#247), 아래는 7일 단위 표가 이어지므로. SPACER 를 세던 때는 그
        # 값이 "&nbsp;" 라서 셀 수 있었는데, #277 이 빈 문자열로 바꾸면서 count("") 가 글자 수가
        # 되어 1132 를 돌려줬다. 이 파일 밖의 같은 시험들(test_scope_trend, test_capacity_trend)이
        # 쓰는 방식으로 맞춘다 -- SPACER 는 켜고 끌 수 있는 값이라(charts.py: "문자열을 넣으면 그
        # 줄이 돌아온다") 어느 쪽이든 통과해야 한다. 빈 값으로 못 박으면 되돌릴 때 이 시험이 막는다.
        # SPACER was countable while it was "&nbsp;"; #277 made it "" and count("") became the reply's length.
        # Match the idiom the sibling trend tests use: SPACER is a switch, so the assertion must hold either way.
        gap = (trend.SPACER + "\n\n") if trend.SPACER else ""
        self.assertRegex(reply, r"\n\n" + re.escape(gap) + r"```mermaid\n")          # 그림 위 한 줄
        self.assertRegex(reply, r"※ 읽는 법[^\n]*\n\n" + re.escape(gap) + r"7일 단위\(weekly\):")   # 그림 아래 한 줄

    def test_without_a_drawing_word_the_whole_history_stays_a_table(self):
        reply = self._reply("esx08 GPU 전력 추이")
        self.assertNotIn("mermaid", reply)
        self.assertIn("7일 단위(weekly):", reply)

    def test_the_whole_history_chart_stays_inside_the_response_cap(self):
        resources = [{"id": "h8", "name": "esx08", "kind": "HostSystem", "adapter": "VMWARE"}]
        index = ApiIndex()
        index.add_spec(METRIC_SPEC, "product")
        config = Config(api_host="product", api_user="u", api_password="p", max_response_chars=1_500)
        svc = ToolService(config, index, RoutedClient(resources, [], {("h8", "gpu|power.used_latest"): [40.0 + (i % 17) for i in range(120)]}))   # 6시간 간격 30일
        out = asyncio.run(svc._metric_query("esx08 GPU 전력 추이 그래프 그려줘", "esx08",
                                            svc._detect_stat_key("GPU 전력"), None))
        self.assertLessEqual(wire_len(out), 1_500)
        self.assertIn("7일 단위(weekly):", out["reply"])        # 표는 어느 쪽이든 남는다


class TestHostTrendUsesTheHostSeriesNotOneCard(unittest.TestCase):
    """2026-10-16 "esx08 GPU 전력 추이": gpu|power.used_latest 를 물었더니 Operations 가
    카드별 gpu:0000:33:00.0|power.used_latest 까지 함께 주고, 이름 순서로 카드가 먼저 왔다.
    redact 가 statKey.key 를 가려 _keep_asked_key 가 물은 키를 못 골랐고, 카드 한 장 값이
    호스트 값으로 나갔다(esx08 은 카드가 한 장이라 숫자는 같았다 -- 두 장이면 절반)."""

    def test_redact_keeps_a_metric_name_but_still_hides_secrets(self):
        from product_mcp.api_client import redact
        out = redact({"values": [{"stat-list": {"stat": [{"statKey": {"key": "gpu|power.used_latest"}}]}}],
                      "key": "s3cr3t", "token": "t", "nested": {"key": "k", "password": "p"}})
        self.assertEqual(out["values"][0]["stat-list"]["stat"][0]["statKey"]["key"], "gpu|power.used_latest")
        self.assertEqual(out["key"], "***REDACTED***")
        self.assertEqual(out["token"], "***REDACTED***")
        self.assertEqual(out["nested"], {"key": "***REDACTED***", "password": "***REDACTED***"})

    def test_a_host_trend_reads_the_host_total_when_a_card_series_comes_first(self):
        day = 24 * 3600 * 1000
        t0 = _T0 - 20 * day
        card = [(t0 + (5 + i) * day, 100.0) for i in range(10)]               # 카드 한 장
        host = [(t0 + i * day, 0.0 if i < 5 else 300.0) for i in range(15)]   # 호스트 합계(카드 세 장)
        resources = [{"id": "h8", "name": "esx08", "kind": "HostSystem", "adapter": "VMWARE"}]

        class CardFirstClient(RoutedClient):
            async def send(self, prepared):
                if "/stats" in str(prepared.url):
                    return 200, {"values": [{"resourceId": "h8", "stat-list": {"stat": [
                        {"statKey": {"key": k}, "timestamps": [t for t, _ in s], "data": [x for _, x in s]}
                        for k, s in (("gpu:0000:33:00.0|power.used_latest", card),
                                     ("gpu|power.used_latest", host))]}}]}, {}
                return await super().send(prepared)

        index = ApiIndex()
        index.add_spec(METRIC_SPEC, "product")
        config = Config(api_host="product", api_user="u", api_password="p", max_response_chars=2_800)
        svc = ToolService(config, index, CardFirstClient(resources, [], {}))
        out = asyncio.run(svc._metric_query("esx08 GPU 전력 추이", "esx08",
                                            svc._detect_stat_key("GPU 전력"), None))
        # 호스트 합계: 15일, 마지막 300 W, 시작일은 호스트 시계열의 첫날.
        self.assertIn(f"전체 데이터(all data) {svc._kst(host[0][0] - day)[:10]} ~", out["reply"])
        self.assertIn("15일(days)", out["reply"])
        self.assertIn("| 300.0 | W |", out["reply"])
        self.assertNotIn("| 100.0 | W |", out["reply"])

    def test_the_whole_history_first_line_is_short_and_carries_english(self):
        # 2026-10-16: "esx08 gpu/power.used_latest, … 31개(points), 1일 묶음(1-day): 평균은 일평균,
        # peak 는 5분 값 최대." 를 gemma 가 첫 줄째로 새로 쓰거나 "每일/일범위/경과" 로 옮겼다.
        resources = [{"id": "h8", "name": "esx08", "kind": "HostSystem", "adapter": "VMWARE"}]
        svc = metric_service(resources, [], {("h8", "gpu|power.used_latest"): [40.0 + i for i in range(10)]})
        out = asyncio.run(svc._metric_query("esx08 GPU 전력 추이", "esx08",
                                            svc._detect_stat_key("GPU 전력"), None))
        first = out["reply"].splitlines()[0]
        self.assertTrue(first.startswith("esx08 GPU 전력, 전체 데이터(all data) "), first)
        self.assertIn("10일(days), 1일 평균(daily avg), peak = 5분 최대(5-min max).", first)
        for old in ("gpu/power", "묶음", "일평균", "points"):
            self.assertNotIn(old, first)


class TestDailyAnswersSayWhenADayStarts(unittest.TestCase):
    """2026-10-16 사용자 요청: 1일 묶음은 Operations 가 UTC 0시에 끊어 한국 시간으로
    09:00~다음 날 09:00 이다. 답 어디에도 없어 "10-15" 칸에 16일 새벽이 든 것을 알 수
    없었다. 하루로 계산한 답에는 표에 "하루(day, KST) 09:00~09:00" 을 넣는다(첫 줄·표 아래
    줄은 모델이 자주 뺀다)."""

    def _svc(self):
        resources = [{"id": "h8", "name": "esx08", "kind": "HostSystem", "adapter": "VMWARE"}]
        return metric_service(resources, [], {("h8", "gpu|power.used_latest"): [40.0 + i for i in range(10)]})

    def test_a_whole_history_trend_has_the_day_column(self):
        svc = self._svc()
        out = asyncio.run(svc._metric_query("esx08 GPU 전력 추이", "esx08",
                                            svc._detect_stat_key("GPU 전력"), None))
        self.assertIn("| 단위(unit) | 하루(day, KST) |", out["reply"])
        self.assertIn("| W | 09:00 ~ 09:00 |", out["reply"])

    def test_a_last_24_hours_answer_has_no_day_column(self):
        svc = self._svc()
        out = asyncio.run(svc._metric_query("지난 24시간 esx08 GPU 전력 추이", "esx08",
                                            svc._detect_stat_key("GPU 전력"), None))
        self.assertNotIn("하루(day, KST)", out["reply"])

    def test_a_threshold_count_over_a_month_has_the_day_row(self):
        svc = self._svc()
        out = asyncio.run(svc._metric_query("지난 30일 esx08 GPU 전력 45 초과 몇 번", "esx08",
                                            svc._detect_stat_key("GPU 전력"), None))
        self.assertIn("하루(day, KST) 09:00 ~ 09:00", out["reply"].splitlines()[0])

    def test_a_top_n_over_three_months_has_the_day_row(self):
        rows = [{"id": f"v{i}", "name": f"vm-{i:02d}"} for i in range(6)]
        svc = topn_service(rows, _stat_values([(f"v{i}", [1.0, 2.0]) for i in range(6)]))
        out = asyncio.run(svc._topn_query("지난 90일 CPU 사용률 상위 5개 VM", "cpu|usage_average",
                                          "VirtualMachine", 5, True, None, as_reply=True))
        self.assertIn("하루(day, KST) 09:00 ~ 09:00", out["reply"].splitlines()[0])   # 항목 표 대신 첫 줄
        out = asyncio.run(svc._topn_query("CPU 사용률 상위 5개 VM", "cpu|usage_average",
                                          "VirtualMachine", 5, True, None, as_reply=True))
        self.assertNotIn("하루(day, KST)", out["reply"])     # 현재값 순위는 하루 묶음이 아니다


class TestDatastoreLatencyIsMeasuredWhereItLives(unittest.TestCase):
    """2026-10-07: "ks-mgmt-cl01-ds-vsan01 의 Latency 10ms 초과 지난 일주일" 이
    "데이터 없음" 으로 나갔다. 서버가 데이터스토어에 호스트용 지연 키를 물었고,
    vSAN 데이터스토어는 지연을 자기 객체가 아니라 부모 "vSAN Cluster(...)" 에
    갖는다. 실제 답은 7일 최대 6.61ms, 10ms 초과 0회였다."""

    VSAN_DS = [{"id": "ds1", "name": "ks-mgmt-cl01-ds-vsan01", "kind": "Datastore",
                "adapter": "VMWARE"}]
    VSAN_PARENTS = [{"id": "vc1", "name": "vSAN Cluster(ks-mgmt-cl01)",
                     "kind": "VirtualSANDCCluster",
                     "adapter": "VirtualAndPhysicalSANAdapter"},
                    {"id": "cl1", "name": "ks-mgmt-cl01", "kind": "ClusterComputeResource"}]
    Q = "ks-mgmt-cl01-ds-vsan01 의 Latencty가 10ms 초과된 기준으로 지난 일주일간 몇개가 언제 발생했는지 정리해서 보여줘"

    def _run(self, resources, parents, series, q=None):
        # 실제 경로처럼 지표는 모델이 따로 넘긴 metric("Latency")에서 읽는다 --
        # 질문 원문에는 "Latencty" 오타가 있었다.
        q = q or self.Q
        svc = metric_service(resources, parents, series)
        out = asyncio.run(svc._metric_query(q, resources[0]["name"],
                                            svc._detect_stat_key("Latency"), None))
        return svc, out

    def test_a_named_cluster_beats_a_datastore_whose_name_starts_the_same(self):
        # 2026-10-14: "ks-mgmt-cl01 클러스터의 cpu 사용량 추이" 가 데이터스토어 ks-mgmt-cl01-ds-vsan01 를
        # 골라 빈 값을 ok 로 냈고, 기간을 말하지 않은 추이를 24시간으로 잘랐다.
        resources = [{"id": "ds1", "name": "ks-mgmt-cl01-ds-vsan01", "kind": "Datastore", "adapter": "VMWARE"},
                     {"id": "cl1", "name": "ks-mgmt-cl01", "kind": "ClusterComputeResource", "adapter": "VMWARE"}]
        svc = metric_service(resources, [], {("cl1", "cpu|capacity_usagepct_average"): [10.0, 20.0, 30.0]})
        q = "ks-mgmt-cl01 클러스터의 cpu 사용량 추이 보여줘"
        out = asyncio.run(svc._metric_query(q, "ks-mgmt-cl01", svc._detect_stat_key("cpu 사용량"), None))
        self.assertEqual(out["used"]["resolved_kind"], "ClusterComputeResource", out)
        self.assertIn("전체 데이터(all data)", out["reply"])
        # 값이 0개면 ok 가 아니라 no_data(무엇을 어디서 찾았는지).
        svc = metric_service(resources, [], {})
        out = asyncio.run(svc._metric_query(q, "ks-mgmt-cl01", svc._detect_stat_key("cpu 사용량"), None))
        self.assertEqual(out.get("error"), "no_data", out)

    def test_a_vsan_datastore_is_measured_on_its_vsan_cluster(self):
        svc, out = self._run(self.VSAN_DS, self.VSAN_PARENTS,
                             {("vc1", "vsan|performance|total_latency"): [3.0, 6.61, 2.0]})
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out["data"]["count"], 0)
        self.assertEqual(out["data"]["observed_max"], 6.61)
        # 2026-10-12: 모델이 옮기기만 하도록 완성된 답(한국어 + 괄호 영어).
        self.assertIn("초과(over): 0회(times)", out["reply"])
        # 0회여도 무엇을 어디서 쟀는지는 첫 줄에 남는다(항목/값 표는 2026-10-20 사용자 요청으로 없앰).
        self.assertIn("측정 대상(Measured on) vSAN Cluster(ks-mgmt-cl01)", out["reply"].splitlines()[0])
        self.assertIn("vSAN Cluster(ks-mgmt-cl01)", out["note"])
        self.assertEqual(out["used"]["measured_on"], "vSAN Cluster(ks-mgmt-cl01)")
        self.assertTrue(any("/resources/vc1/stats" in u for u in svc.client.urls))

    def test_an_over_threshold_vsan_sample_is_counted(self):
        _, out = self._run(self.VSAN_DS, self.VSAN_PARENTS,
                           {("vc1", "vsan|performance|total_latency"): [3.0, 12.5, 2.0]})
        self.assertEqual(out["data"]["count"], 1)

    def test_write_latency_asks_for_the_write_key(self):
        q = "ks-mgmt-cl01-ds-vsan01 쓰기 latency 10ms 초과 지난 일주일"
        _, out = self._run(self.VSAN_DS, self.VSAN_PARENTS,
                           {("vc1", "vsan|performance|latencyAvgWrite"): [7.25]}, q)
        self.assertEqual(out["used"]["statKey"], "vsan|performance|latencyAvgWrite")

    def test_a_plain_datastore_uses_its_own_latency(self):
        ds = [{"id": "ds9", "name": "esx09-datastore-bay9", "kind": "Datastore",
               "adapter": "VMWARE"}]
        svc, out = self._run(ds, [{"id": "dc1", "name": "ks-mgmt-dc01", "kind": "Datacenter"}],
                             {("ds9", "datastore|totalLatency_average"): [0.3, 0.47]},
                             "esx09-datastore-bay9 의 Latency 가 10ms 초과 지난 일주일")
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out["used"]["statKey"], "datastore|totalLatency_average")
        self.assertNotIn("measured_on", out["used"])

    def test_no_data_says_what_was_looked_for_where(self):
        _, out = self._run(self.VSAN_DS, [], {})
        self.assertEqual(out["error"], "no_data")
        self.assertIn("datastore|totalLatency_average", out["detail"])
        self.assertIn("Datastore", out["detail"])
        self.assertNotIn("다른 기간", out["next_step"])


class VsanClient:
    """vSAN Cluster 목록 / 지표별 최신값 / resync 상태 속성을 답하는 대역."""

    def __init__(self, clusters, latest, status):
        self.clusters, self.latest, self.status = clusters, latest, status
        self.bodies = []

    async def send(self, prepared):
        if prepared.method == "GET":
            return 200, {"resourceList": self.clusters}, {}
        body = prepared.body or {}
        self.bodies.append(body)
        if "propertyKeys" in body:
            return 200, {"values": [
                {"resourceId": rid, "property-contents": {"property-content": [
                    {"statKey": "vsan|resync|status", "values": [st]}]}}
                for rid, st in self.status.items()]}, {}
        key = body["statKey"][0]
        return 200, {"values": [
            {"resourceId": rid, "stat-list": {"stat": [
                {"statKey": {"key": key}, "data": [vals[key]]}]}}
            for rid, vals in self.latest.items() if key in vals]}, {}

    async def health(self):
        return {"reachable": True}


class TestVsanUsageAndResyncComeFromTheVsanCluster(unittest.TestCase):
    """2026-10-07 Playground: "vSAN 클러스터별 사용률과 Resync 진행 상황" 에
    클러스터 목록(health/state)만 나갔다. 값은 vSAN Cluster 객체에 있다:
    사용률 16.21%, 사용 20,868.6 GB, resync Not running / 0개 / 0 bytes."""

    Q = "vSAN 클러스터별 사용률과 Resync 진행 상황을 보여줘"
    CLUSTERS = [{"id": "vc1", "name": "vSAN Cluster(ks-mgmt-cl01)"}]
    LATEST = {"vc1": {"vsan|diskSpace|diskSpaceUsed": 16.209999,
                      "vsan|diskSpace|usedDiskSpace": 20868.5996,
                      "vsan|resync|resyncingObjects": 0.0,
                      "vsan|resync|bytesLeftToResync": 0.0}}

    def _svc(self, latest=None, status=None):
        index = ApiIndex()
        index.add_spec(TOPN_SPEC, "product")
        config = Config(api_host="product", api_user="u", api_password="p",
                        max_response_chars=1_000)
        return ToolService(config, index, VsanClient(
            self.CLUSTERS, self.LATEST if latest is None else latest,
            {"vc1": "Not running"} if status is None else status))

    def test_usage_and_resync_are_answered_per_vsan_cluster(self):
        out = asyncio.run(self._svc().query(request=self.Q))
        self.assertTrue(out.get("ok"), out)
        # reply 만 나간다(data 중복을 빼야 추천 자리가 났다, 2026-10-12 캡처 6번).
        self.assertIn("| vSAN Cluster(ks-mgmt-cl01) | 16.21 | 20868.6 | 0.0 | 0.0 | Not running |",
                      out["reply"])
        self.assertIn("사용률(Usage %)", out["reply"])
        self.assertLessEqual(wire_len(out), 1_000)

    def test_bytes_left_are_shown_in_gigabytes(self):
        latest = {"vc1": dict(self.LATEST["vc1"], **{
            "vsan|resync|bytesLeftToResync": 5 * 1024 ** 3})}
        out = asyncio.run(self._svc(latest=latest).query(request=self.Q))
        self.assertIn("| 5.0 | Not running |", out["reply"])

    def test_a_missing_value_is_named_not_invented(self):
        latest = {"vc1": {"vsan|diskSpace|diskSpaceUsed": 16.21}}
        out = asyncio.run(self._svc(latest=latest).query(request=self.Q))
        head, _, table = out["reply"].partition("\n\n")
        self.assertNotIn("Resync 개체", table)
        self.assertIn("값 없는 항목(no data): 사용량(GB), Resync 개체", head)

    def test_a_plain_cluster_listing_is_not_taken_over(self):
        svc = self._svc()
        self.assertIsNotNone(svc._detect_resource_kind("클러스터 목록"))
        low = "클러스터 목록".lower()
        self.assertFalse(any(w in low for w in svc._VSAN_WORDS))


def _kst_ms(mm, dd, h, m, s=0):
    tz = datetime.timezone(datetime.timedelta(hours=9))
    return int(datetime.datetime(2026, mm, dd, h, m, s, tzinfo=tz).timestamp() * 1000)


DISCONNECT_SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://product"}], "paths": dict(
    METRIC_SPEC["paths"], **{
        "/api/resources": {"get": {
            "operationId": "getResources", "summary": "list resources",
            "parameters": [{"name": "name", "in": "query",
                            "schema": {"type": "array", "items": {"type": "string"}}},
                           {"name": "resourceKind", "in": "query", "schema": {"type": "string"}}],
            "responses": {"200": {"description": "ok"}}}},
        "/suite-api/api/alerts/query": {"post": {
            "operationId": "post_suite_api_api_alerts_query", "summary": "query alerts",
            "parameters": [{"name": "pageSize", "in": "query", "schema": {"type": "integer"}}],
            "responses": {"200": {"description": "ok"}}}},
    })}


class DisconnectClient:
    """esx08 의 2026-09-21 실제 기록을 줄여 담은 대역."""

    HOSTS = [{"id": f"h{i}", "name": f"esx{i:02d}.rainbow.lab"} for i in range(8, 12)]
    S = _kst_ms(9, 21, 13, 30, 24)

    def __init__(self, lost=True, near=None):
        self.lost = lost
        self.near = near            # 앞뒤 1시간 알림을 이 목록으로 바꾼다(없으면 위 기록)
        self.alert_bodies = []

    def _alert(self, name, level, start, cancel, rid):
        return {"alertDefinitionName": name, "alertLevel": level, "status": "CANCELED",
                "startTimeUTC": start, "cancelTimeUTC": cancel, "resourceId": rid}

    async def send(self, prepared):
        url, q = str(prepared.url), (prepared.query or {})
        if prepared.method == "POST":
            body = prepared.body or {}
            self.alert_bodies.append(body)
            if "alertCriticality" in body:          # 끊김 찾기
                return 200, {"alerts": [self._alert(
                    "Host has lost connection to vCenter Server", "CRITICAL",
                    self.S, _kst_ms(9, 21, 13, 40, 31), "h8")] if self.lost else []}, {}
            if self.near is not None:
                return 200, {"alerts": self.near}, {}
            return 200, {"alerts": [                 # 앞뒤 1시간
                self._alert("Host has lost connection to vCenter Server", "CRITICAL",
                            self.S, _kst_ms(9, 21, 13, 40, 31), "h8"),
                self._alert("vSAN Host Maintenance Mode is not in sync with vSAN Node "
                            "Decommission State.", "WARNING", _kst_ms(9, 21, 13, 10, 29), None, "vc1"),
                self._alert("Overall health of vSAN objects is reporting issues.", "CRITICAL",
                            _kst_ms(9, 21, 13, 25, 29), _kst_ms(9, 21, 13, 55, 29), "vc1"),
                self._alert("Transport Node Controller/Manager Connectivity is not UP", "CRITICAL",
                            _kst_ms(9, 21, 13, 30, 41), _kst_ms(9, 21, 13, 35, 43), "tn8")]}, {}
        if "/relationships/" in url:
            return 200, {"resourceList": [{"id": "vc1", "name": "vSAN Cluster(ks-mgmt-cl01)"}]}, {}
        if "/stats" in url:
            key = (q.get("statKey") or [""])[0]
            minutes = [35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 85, 100, 105]   # 12:35~13:45, 13:25~13:40 공백
            vals = {"cpu|capacity_usagepct_average": [9.9, 9.7, 10.1, 9.8, 9.7, 11.0, 11.9, 5.6, 3.2, 2.2, 2.5, 1.8, 1.0],
                    "mem|usage_average": [21.4] * 7 + [9.6, 8.4, 8.4, 8.4, 8.3, 8.3],
                    "net|usage_average": [5008.3, 4526.7, 4760.9, 4750.0, 4540.9, 6592.0, 316147.9,
                                          1106801.5, 1118289.6, 579807.2, 230.6, 74.5, 48.6],
                    "sys|uptime_latest": [420490.0 + 300 * i for i in range(11)] + [512.3, 733.0]}[key]
            ts = [_kst_ms(9, 21, 12, 0, 29) + mn * 60000 for mn in minutes]
            return 200, {"values": [{"resourceId": "h8", "stat-list": {"stat": [
                {"statKey": {"key": key}, "timestamps": ts, "data": vals}]}}]}, {}
        if q.get("resourceKind") == "HostSystem":
            return 200, {"resourceList": self.HOSTS}, {}
        return 200, {"resourceList": [{"id": "h8", "name": "esx08.rainbow.lab"},
                                      {"id": "tn8", "name": "esx08.rainbow.lab"}]}, {}

    async def health(self):
        return {"reachable": True}


class TestHostDisconnectGivesCircumstancesNotACause(unittest.TestCase):
    """"어젯밤 ESX-03 이 Not Responding 된 원인" 류 질문(2026-10-07).

    Operations 에는 끊겼다는 알림과 앞뒤 지표·알림만 있고 원인(vCenter 이벤트,
    ESXi 로그)은 없다. 원인을 지어내지 않고 정황을 시간순으로 준다. 실제
    esx08 09-21: 13:05~13:20 네트워크 1.1 GB/s, 13:10 CPU·메모리 급감과 vSAN
    유지보수 모드 알림, 13:30 끊김, 13:40 가동시간 512초(재부팅)."""

    Q = "9월 21일 esx08 호스트가 Not Responding 상태가 된 원인이 뭐야?"

    def _svc(self, lost=True, near=None, cap=1_000):
        index = ApiIndex()
        index.add_spec(DISCONNECT_SPEC, "product")
        config = Config(api_host="product", api_user="u", api_password="p",
                        max_response_chars=cap)
        return ToolService(config, index, DisconnectClient(lost, near))

    def test_one_long_alert_message_does_not_fill_the_around_cell(self):
        """159 11-04 (#262): "주변 1시간 다른 알람" 한 칸이 1,700자 -- NSX 계정 잠김 메시지 600자가 시각만 달리 두 번 들어갔다."""
        locked = ("Notification event-NSX alarm node_user_account_http_status_locked: Node local user account with username "
                  "svc-ks-sddc9-mgr-ks-nsx9-mg-0478 is temporarily locked for VCF Networking web access, due to 5 failed "
                  "authentication attempts were made over this account in last 900 seconds. " * 3)
        self.assertGreater(len(locked), 500)
        d = DisconnectClient
        near = [d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL", d.S, None, "h8"),
                d._alert(None, locked, "WARNING", _kst_ms(9, 21, 12, 53, 0), None, "vc1"),
                d._alert(None, "vCenter Server has lost connection to a host", "CRITICAL", _kst_ms(9, 21, 13, 22, 0), None, "vc1"),
                d._alert(None, "ESXi Host GPU Temperature is high", "WARNING", _kst_ms(9, 21, 13, 32, 0), None, "h8"),
                d._alert(None, locked, "WARNING", _kst_ms(9, 21, 13, 38, 0), None, "vc1")]
        out = asyncio.run(self._svc(near=near, cap=4_000).query(request=self.Q))
        r = out["reply"]
        cell = next(line for line in r.splitlines() if line.startswith("| 주변 1시간 다른 알람"))
        self.assertLess(len(cell), 420 + 60, cell)
        self.assertEqual(r.count("node_user_account_http_status_locked"), 1)               # 같은 알림은 한 줄로
        self.assertIn("12:53 Notification event-NSX alarm node_user_account_http_status_locked (2건, 마지막 13:38)", cell)
        self.assertNotIn("svc-ks-sddc9", r)                                                  # 긴 설명은 싣지 않는다
        self.assertIn("13:22 vCenter Server has lost connection to a host", cell)
        self.assertIn("13:32 ESXi Host GPU Temperature is high", cell)
        self.assertIn("재부팅(Reboot)", r)                                                    # 표의 나머지는 그대로

    def test_many_different_alerts_are_cut_at_the_cell_limit_and_say_how_many_are_left(self):
        d = DisconnectClient
        near = [d._alert(None, f"Alert number {i:02d} " + "word " * 10, "WARNING", _kst_ms(9, 21, 12, 40 + i, 0), None, "vc1")
                for i in range(15)]
        out = asyncio.run(self._svc(near=near, cap=4_000).query(request=self.Q))
        cell = next(line for line in out["reply"].splitlines() if line.startswith("| 주변 1시간 다른 알람"))
        self.assertLess(len(cell), 420 + 60, cell)
        self.assertRegex(cell, r"외 \d+건 \|$")
        shown = cell.count("Alert number")
        self.assertEqual(int(re.search(r"외 (\d+)건", cell).group(1)), 15 - shown)         # 빠진 수가 맞다
        self.assertNotIn("more omitted", cell)

    def test_the_esx08_case_is_laid_out_in_time_order(self):
        out = asyncio.run(self._svc().query(request=self.Q))
        self.assertTrue(out.get("ok"), out)
        # 2026-10-12: 완성된 답(reply, 한국어 + 괄호 영어). 1,000자 상한에서는 재료(data)를 뺀다.
        r = out["reply"]
        self.assertIn("| 호스트(Host) | esx08.rainbow.lab |", r)
        self.assertIn("| Disconnected | 2026-09-21 13:30 ~ 13:40 (10분) |", r)
        self.assertIn("13:31", r)
        # 결론은 영어로 -- "있음" 을 gemma 가 "없음" 으로 뒤집었다(2026-10-12 캡처 8-1).
        self.assertIn("YES (rebooted) 13:31", r)
        self.assertNotIn("있음", r)
        self.assertIn("| 데이터 공백(Data gap) | 13:25 ~ 13:40 (no data) |", r)
        self.assertIn("9.9 -> 2.5", r)
        self.assertIn("1092 MB/s (13:15)", r)
        self.assertIn("13:10 vSAN Host Maintenance Mode is not in sync", r)
        self.assertNotIn("lost connection", r.lower().split("앞뒤 1시간")[-1])
        self.assertIn("| 원인(Cause) | Operations 기록 0건 (evidence below) |", r)
        self.assertIn("확인할 곳(Where to check)", r)
        self.assertLessEqual(wire_len(out), 1_000)

    def test_another_hosts_disconnect_is_not_the_answer_for_the_host_asked_about(self):
        # #944 (B, 158): Operations answers the resourceId filter with alerts of other objects too (93 for esx08, one of
        # them its own). esx11's disconnect became "esx11 ... 2회" for the esx08 question, with used.hosts saying esx08.
        d = DisconnectClient

        class Others(DisconnectClient):
            async def send(self, prepared):
                body = prepared.body or {}
                if prepared.method == "POST" and "alertCriticality" in body:
                    self.alert_bodies.append(body)
                    return 200, {"alerts": [
                        d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL",
                                 _kst_ms(9, 18, 10, 37, 0), _kst_ms(9, 21, 10, 18, 0), "h11"),
                        d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL",
                                 _kst_ms(9, 9, 8, 0, 0), _kst_ms(9, 9, 8, 5, 0), "h11"),
                        d._alert(None, "vCenter Server has lost connection to a host", "CRITICAL",
                                 _kst_ms(9, 18, 10, 37, 0), None, "vc1")]}, {}
                return await super().send(prepared)

        def svc():
            one = self._svc(cap=2_000)
            one.client = Others()
            return one
        out = asyncio.run(svc().query(request="esx08 호스트가 Not Responding 된 원인"))
        first = out["reply"].splitlines()[0]
        self.assertIn("esx08.rainbow.lab vCenter disconnect 알람 0건", first)
        self.assertNotIn("esx11", out["reply"])
        self.assertEqual(out["used"]["hosts"], ["esx08.rainbow.lab"])
        # No host named: every host is asked about, and esx11's is the answer -- with the day on a recovery days later.
        out = asyncio.run(svc().query(request="호스트 끊긴 적 있어?"))
        self.assertIn("esx11.rainbow.lab vCenter disconnect 2회", out["reply"].splitlines()[0])
        self.assertIn("2026-09-18 10:37 ~ 2026-09-21 10:18 (4301분)", out["reply"])
        # An alert of an object that is no host asked about (the vCenter's own) is not a host's disconnect either.
        out = asyncio.run(svc().query(request="esx11 연결 끊긴 원인"))
        self.assertIn("esx11.rainbow.lab vCenter disconnect 2회", out["reply"].splitlines()[0])

    def _leaky(self, lost, hosts=None, near=None, cap=2_000):
        """A service whose alerts query answers with `lost` whatever the filter (what Operations does, #944)."""
        d = DisconnectClient

        class Leaky(DisconnectClient):
            HOSTS = hosts or d.HOSTS

            async def send(self, prepared):
                body = prepared.body or {}
                if prepared.method == "POST" and "alertCriticality" in body:
                    return 200, {"alerts": lost}, {}
                if prepared.method == "POST" and near is not None:
                    return 200, {"alerts": near}, {}
                return await super().send(prepared)
        svc = self._svc(cap=cap)
        svc.client = Leaky()
        return svc

    def test_the_follow_ups_of_the_950_review(self):
        d = DisconnectClient
        name = "Host has lost connection to vCenter Server"

        def at(day, rid, alert=name):
            return d._alert(None, alert, "CRITICAL", _kst_ms(9, day, 10, 0, 0), _kst_ms(9, day, 10, 5, 0), rid)
        # P2-3: the count is the host's own -- esx09 once and esx11 twice was "esx09 ... 3회".
        out = asyncio.run(self._leaky([at(9, "h11"), at(12, "h11"), at(20, "h9")]).query(request="호스트 끊긴 적 있어?"))
        self.assertIn("esx09.rainbow.lab vCenter disconnect 1회", out["reply"].splitlines()[0])
        self.assertIn("esx11 2회", out["reply"])
        self.assertNotIn("같은 기간 다른 끊김", out["reply"])
        # P2-2: a name is a whole word -- "esx10" picked esx1 too, and esx1's disconnect was the answer.
        hosts = [{"id": "a1", "name": "esx1.corp.lab"}, {"id": "a10", "name": "esx10.corp.lab"}, {"id": "a2", "name": "esx2.corp.lab"}]
        out = asyncio.run(self._leaky([at(20, "a1")], hosts=hosts).query(request="esx10 호스트 연결 끊긴 원인"))
        self.assertIn("esx10.corp.lab vCenter disconnect 알람 0건", out["reply"])
        self.assertEqual(out["used"]["hosts"], ["esx10.corp.lab"])
        for q, host in (("esx1 호스트 연결 끊긴 원인", "esx1.corp.lab"), ("esx1.corp.lab 연결 끊긴 원인", "esx1.corp.lab"),
                        ("ESX1 Not Responding 원인", "esx1.corp.lab")):
            out = asyncio.run(self._leaky([at(20, "a1")], hosts=hosts).query(request=q))
            self.assertIn(f"{host} vCenter disconnect 1회", out["reply"].splitlines()[0], q)
        # #951 r1 P1: a name beside "-", "_" or letters is still that host -- a boundary by character shape lost it and
        # every host was asked about, so another host's disconnect was the answer.
        nodes = [{"id": f"n{i}", "name": f"node0{i}.corp.lab"} for i in (1, 2, 3)]
        for q in ("node01-vmk0 연결 끊긴 원인", "node01-mgmt 연결 끊긴 원인", "rack-node01 호스트 연결 끊긴 원인", "node01_bmc 끊긴 원인",
                  "dc1_node01 끊긴 원인", "node01a 끊긴 원인", "node01번 호스트 끊긴 원인"):
            out = asyncio.run(self._leaky([at(20, "n2")], hosts=nodes).query(request=q))
            self.assertIn("node01.corp.lab vCenter disconnect 알람 0건", out["reply"], q)
        out = asyncio.run(self._leaky([at(20, "n2")], hosts=nodes).query(request="node01-node03 연결 끊긴 적 있어?"))
        self.assertEqual(out["used"]["hosts"], ["node01.corp.lab", "node03.corp.lab"])
        out = asyncio.run(self._leaky([at(20, "a1")], hosts=hosts).query(request="esx1 esx10 끊긴 적 있어?"))
        self.assertEqual(out["used"]["hosts"], ["esx1.corp.lab", "esx10.corp.lab"])
        out = asyncio.run(self._leaky([at(20, "h11")]).query(request="esx11-vmk0 끊긴 원인"))
        self.assertIn("esx11.rainbow.lab vCenter disconnect 1회", out["reply"].splitlines()[0])
        # #956 O-56: a longer number that is not in the inventory is not the shorter host -- "esx110" answered with
        # esx11's disconnect. It is not_found naming what was asked; the existing longer host still wins.
        for q, asked in (("esx110 호스트 연결 끊긴 원인", "esx110"), ("esx110.rainbow.lab 끊긴 적 있어?", "esx110"),
                         ("esx1101 끊긴 원인", "esx1101")):
            out = asyncio.run(self._leaky([at(20, "h11")]).query(request=q))
            self.assertEqual(out.get("error"), "not_found", q)
            self.assertIn(f"'{asked}'", out["detail"], q)
            self.assertNotIn("disconnect 1회", str(out), q)
        for q, asked in (("esx110-vmk0 끊긴 원인", "esx110"), ("ks-esx110 끊긴 적 있어?", "ks-esx110")):
            out = asyncio.run(self._leaky([at(20, "h11")]).query(request=q))
            self.assertIn(f"'{asked}' 호스트", out.get("detail", ""), q)
        out = asyncio.run(self._leaky([at(20, "n2")], hosts=nodes).query(request="node011 끊긴 원인"))
        self.assertEqual((out.get("error"), "'node011'" in out.get("detail", "")), ("not_found", True))
        for q, picked in (("esx11 끊긴 원인", ["esx11.rainbow.lab"]), ("esx11 10일 동안 끊긴 적 있어?", ["esx11.rainbow.lab"]),
                          ("esx11에서 끊긴 원인", ["esx11.rainbow.lab"])):
            out = asyncio.run(self._leaky([at(20, "h11")]).query(request=q))
            self.assertEqual(out["used"]["hosts"], picked, q)
        # #1002 review P2: among several names, one the inventory lacks is named on the first line, not dropped in silence.
        for q, hosts_, absent in (("esx08, esx110 끊긴 적 있어?", ["esx08.rainbow.lab"], ["esx110"]),
                                  ("esx08 esx110 esx09 끊긴 적 있어?", ["esx08.rainbow.lab", "esx09.rainbow.lab"], ["esx110"]),
                                  ("esx08, esx12 끊긴 적 있어?", ["esx08.rainbow.lab"], ["esx12"])):
            out = asyncio.run(self._leaky([at(20, "h11")]).query(request=q))
            self.assertEqual(out["used"]["hosts"], hosts_, q)
            self.assertEqual(out["used"].get("not_found"), absent, q)
            self.assertIn(f"'{absent[0]}': Operations 에 없는 호스트 이름", out["reply"].splitlines()[0], q)
        out = asyncio.run(self._leaky([at(20, "h11")]).query(request="esx11, esx120 끊긴 적 있어?"))
        self.assertIn("vCenter disconnect 1회입니다. ('esx120': Operations 에 없는 호스트 이름", out["reply"])
        for q in ("esx08 esx11 끊긴 적 있어?", "esx11-vmk0 esx08 끊긴 원인", "esx08~esx11 끊긴 적 있어?", "esx08-11 끊긴 적 있어?"):
            out = asyncio.run(self._leaky([at(20, "h11")]).query(request=q))
            self.assertNotIn("not_found", out.get("used", {}), q)
        out = asyncio.run(self._leaky([at(20, "a1")], hosts=hosts).query(request="esx1 esx10 끊긴 적 있어?"))
        self.assertNotIn("not_found", out["used"])
        # #1003 review P2-1: a cut host list cannot say a name is absent, only that it is not among those read.
        many = [{"id": f"m{i}", "name": f"esx{i:03d}.corp.lab"} for i in range(600)]
        out = asyncio.run(self._leaky([], hosts=many).query(request="esx001, esx550 끊긴 적 있어?"))
        first = out["reply"].splitlines()[0]
        self.assertIn("'esx550': 읽은 호스트 목록", first)
        self.assertIn("나머지는 확인 못 함", first)
        self.assertNotIn("Operations 에 없는 호스트 이름", first)
        # P3-1·P3-2: a longer dashed name is not cut into a name never asked; a one-digit esx number may be a version.
        for q in ("esx08, esx-wld01-host12, esx-wld01-host13 끊긴 원인", "esxi8 업그레이드 후 esx08 끊긴 원인",
                  "esx08 esx09 연결 끊긴 적, vSphere esx8.0u3", "esx7 업그레이드 후 esx08 끊긴 원인"):
            out = asyncio.run(self._leaky([at(20, "h11")]).query(request=q))
            self.assertNotIn("not_found", out["used"], q)
        # P3-3: the note stays short however long the names are.
        longs = ", ".join(f"esx-very-long-host-name-for-the-cap-test-0000000{i:02d}" for i in range(15))
        for lost_ in ([], [at(20, "h8")]):
            out = asyncio.run(self._leaky(lost_, cap=1_000).query(request=f"esx08, {longs} 끊긴 원인"))
            first = out["reply"].splitlines()[0]
            self.assertLessEqual(wire_len(out), 1_000)
            self.assertTrue("외 12개" in first or "물은 호스트 이름 15개" in first, first)
        # Within a roomy cap the names are shown, the tail kept so names differing only in the number stay apart.
        out = asyncio.run(self._leaky([], cap=2_000).query(request=f"esx08, {longs} 끊긴 원인"))
        first = out["reply"].splitlines()[0]
        self.assertIn("외 12개", first)
        self.assertEqual(len(out["used"]["not_found"]), 4)
        self.assertIn("cap-test-000000000'", first)
        self.assertIn("cap-test-000000001'", first)
        out = asyncio.run(self._leaky([at(20, "h8")], cap=1_000).query(
            request="esx08, " + ", ".join(f"esx{i}" for i in range(20, 35)) + " 끊긴 원인"))
        self.assertLessEqual(wire_len(out), 1_000)
        # The last rung keeps the cut-list wording and turns used into a count.
        many_longs = ", ".join(f"esx-very-long-host-name-for-the-cap-test-0000000{i:02d}" for i in range(15))
        out = asyncio.run(self._leaky([at(20, "m1")], hosts=many, cap=1_000).query(request=f"esx001, {many_longs} 끊긴 원인"))
        self.assertLessEqual(wire_len(out), 1_000)
        if "물은 호스트 이름 15개" in out["reply"]:
            self.assertIn("읽은 목록에 없음 -- 나머지는 확인 못 함", out["reply"])
            self.assertEqual(out["used"]["not_found"], 15)
        out = asyncio.run(self._leaky([at(20, "h8")], cap=1_000).query(request=f"esx08, {longs} 끊긴 원인"))
        self.assertIn("물은 호스트 이름 15개는 Operations 에 없음", out["reply"])
        self.assertEqual(out["used"]["not_found"], 15)
        # One-digit names are names where the inventory uses them (same prefix), versions elsewhere.
        out = asyncio.run(self._leaky([at(20, "a1")], hosts=hosts).query(request="esx2, esx3 끊긴 적 있어?"))
        self.assertEqual(out["used"].get("not_found"), ["esx3"])
        out = asyncio.run(self._leaky([at(20, "a1")], hosts=hosts).query(request="esx1 esxi8 업그레이드 뒤 끊긴 원인"))
        self.assertNotIn("not_found", out["used"])
        # The "ks-" prefix and the dash guard on the multi-name path (surviving mutants in the review).
        out = asyncio.run(self._leaky([at(20, "h11")]).query(request="esx08, ks-esx110 끊긴 적 있어?"))
        self.assertEqual(out["used"].get("not_found"), ["ks-esx110"])
        out = asyncio.run(self._leaky([at(20, "h11")]).query(request="esx08, ks-esx12 끊긴 적 있어?"))
        self.assertNotIn("not_found", out["used"])
        # B's 158 check on #1003: the noun "끊김" right after a host name or "호스트" is a host disconnect; packet, network,
        # log-collection, vSAN and device drops are not.
        svc = self._leaky([at(20, "h11")])
        for q in ("esx11 끊김 원인", "ks-esx110 끊김 원인", "esx08 호스트 끊김 이력", "호스트 끊김 있었어?", "esx08 끊김",
                  "esx11.rainbow.lab 끊김 언제야?", "host 끊김 원인", "esx11 의 끊김 원인", "esx11이 끊김", "esx11가 끊김",
                  "esx08 끊김 횟수", "esx11 끊김 발생했어?", "esxi-01 끊김 여부", "esx08 끊김?", "esx08 끊김 이력 보여줘",
                  "esx08 끊김 알려줘", "esx08 끊김 확인", "esx08 끊김 됐어?", "esx08 끊김 났어?", "esx08 끊김 기록",
                  "esx08 끊김이 있었어?", "esx08 끊김은 언제였어?", "최근 7일 esx08 끊김 이력", "esx08 끊김 몇 번?",
                  "esx-01 끊김 원인", "esx08 끊김 있었어요?", "esx08 끊김 원인 알려줘요", "  esx08   끊김   원인  "):
            self.assertTrue(svc._asks_about_disconnect(q), q)
        for q in ("esx08 vmnic1 끊김 원인", "패킷 끊김 있어?", "esx08 네트워크 끊김", "로그 수집 끊김", "vSAN 끊김",
                  "esx08 vmk0 끊김", "uplink2 끊김", "esx08 경로 끊김 로그", "ks-mgmt-cl01 연결끊김 알림", "10.0.0.1 끊김",
                  "ghost 끊김",
                  # #1004 review P1: names that are not esx hosts are other things, not another host's disconnect table.
                  "web01 끊김", "vm-db01 끊김 원인", "edge01 끊김 원인", "ks-mgmt-cl01 끊김", "ds01 끊김", "vlan100 끊김",
                  "ks-nsx9-mgr-01 끊김 원인", "bgp1 끊김", "eth0 끊김",
                  # P2: a device tail, and negation, prevention, definition and trend tails.
                  "esx08-vmk0 끊김", "esx08-vmnic1 끊김", "esx08 끊김 없는 업그레이드", "esx08 끊김 방지 설정",
                  "esx08 끊김 없이 vMotion 하는 법", "esx08 끊김 알림 정의", "esx08 끊김 추이", "esx08 끊김 현상 해결",
                  "esx08 vmhba1 끊김", "esx08 nvme 끊김",
                  # r2 P2-A: an esx-led name with a tail is another object; P2-B: condition and how-to tails.
                  "esx11-holodeck-911 끊김", "esx11-xcc 끊김 원인", "esx08-vm01 끊김", "esx08-bmc 끊김", "esx08-vmotion 끊김",
                  "esx08-vmhba1 끊김", "esx08-uplink1 끊김", "vm-esx-test01 끊김", "esxtop1 끊김", "vesxi-nested01 끊김",
                  "esx08 끊김 있을 때 HA 동작", "esx08 끊김 횟수 줄이는 법", "esx08 끊김 된 VM 목록",
                  "esx08 끊김 발생하면 어떻게 해", "esx08 끊김 원인 해결", "esx08 끊김 됐을 때 vm 영향",
                  "esx08 끊김 기록 남기는 설정", "esx08 끊김 여부 확인 스크립트", "esx08 끊김 있으면 알림 설정",
                  "esx08 끊김 횟수 알림 설정", "esx08 끊김 문제",
                  # r3 P2-1: a one-part dotted tail is a device or a BMC; a version is not a host; a number is needed.
                  "esx08.vmnic1 끊김", "esx08.vmk0 끊김 원인", "esx08.vmhba1 끊김 이력", "esx08.bmc 끊김 원인", "esx8.0 끊김",
                  "esx 끊김 원인"):
            self.assertFalse(svc._asks_about_disconnect(q), q)
        # r3 P2-2: long whitespace runs do not make the check backtrack for seconds.
        import time as _t
        t0 = _t.monotonic()
        for q in ("호스트" + " " * 400 + "끊김" + " " * 400 + "상태", "esx1 끊김" + " " * 1600 + "x"):
            svc._asks_about_disconnect(q)
        self.assertLess(_t.monotonic() - t0, 1.0)
        out = asyncio.run(self._leaky([at(20, "h11")]).query(request="esx11 끊김 원인"))
        self.assertIn("esx11.rainbow.lab vCenter disconnect 1회", out["reply"].splitlines()[0])
        out = asyncio.run(self._leaky([at(20, "h11")]).query(request="ks-esx110 끊김 원인"))
        self.assertIn("'ks-esx110' 호스트", out.get("detail", ""))
        # #956 O-56: hosts sharing a short name keep their full names among the other hosts' disconnects.
        twins = [{"id": "ta", "name": "esx01.a.lab"}, {"id": "tb", "name": "esx01.b.lab"}, {"id": "tc", "name": "esx02.a.lab"}]
        out = asyncio.run(self._leaky([at(9, "ta"), at(12, "tb"), at(14, "tb"), at(20, "tc")], hosts=twins).query(
            request="호스트 끊긴 적 있어?"))
        self.assertIn("esx02.a.lab vCenter disconnect 1회", out["reply"].splitlines()[0])
        self.assertIn("esx01.b.lab 2회", out["reply"])
        self.assertIn("esx01.a.lab 1회", out["reply"])
        self.assertNotIn("esx01 2회", out["reply"])
        out = asyncio.run(self._leaky([at(9, "h9"), at(20, "h11")]).query(request="호스트 끊긴 적 있어?"))
        self.assertIn("esx09 1회", out["reply"])
        # An IP-named host keeps its full address; case-only differences are the same short name.
        ipn = [{"id": "i1", "name": "10.0.0.1"}, {"id": "i2", "name": "192.168.1.2"}]
        out = asyncio.run(self._leaky([at(9, "i1"), at(20, "i2")], hosts=ipn).query(request="호스트 끊긴 적 있어?"))
        self.assertIn("10.0.0.1 1회", out["reply"])
        cases = [{"id": "ca", "name": "ESX01.a"}, {"id": "cb", "name": "esx01.b"}, {"id": "cc", "name": "esx02.a"}]
        out = asyncio.run(self._leaky([at(9, "ca"), at(12, "cb"), at(20, "cc")], hosts=cases).query(request="호스트 끊긴 적 있어?"))
        self.assertIn("ESX01.a 1회", out["reply"])
        self.assertIn("esx01.b 1회", out["reply"])
        # #956 O-56: the reboot and data-gap cells carry their date when it is not the disconnect's day
        # (the fixture's metrics are on 09-21; a disconnect on 09-20 put a bare "13:31" beside "2026-09-20 10:00").
        out = asyncio.run(self._leaky([at(20, "h11")]).query(request="esx11 끊긴 원인"))
        self.assertIn("YES (rebooted) 2026-09-21 13:31", out["reply"])
        self.assertIn("2026-09-21 13:25 ~ 13:40 (no data)", out["reply"])
        # #1007 review P3: the alerts around it carry the date too, so one 13:30 does not read two ways.
        self.assertIn("2026-09-21 13:10 vSAN Host Maintenance Mode", out["reply"])
        # #1007 review P2: the added dates still fit the cap (they shorten to MM-DD, then context rows go).
        # The fixture's dated answer is 673 long, so at 670 the year is cut (MM-DD stays) -- the sweep walks into
        # the new rung; below that even the shortened answer outgrows the cap, as main's did.
        seen = set()
        for cap in range(670, 1010, 10):
            out = asyncio.run(self._leaky([at(20, "h11")], cap=cap).query(request="esx11 끊긴 원인"))
            self.assertLessEqual(wire_len(out), cap, cap)
            m = re.search(r"YES \(rebooted\) ((?:2026-)?09-21) 13:31", out["reply"])
            self.assertIsNotNone(m, cap)
            seen.add(m.group(1))
        self.assertEqual(seen, {"2026-09-21", "09-21"})
        # #956 O-56: the Korean spelling of a device not responding stays here (other routes answered worse), but the
        # first line says the device alert is not what was counted, so "0 disconnects" does not read as "device fine".
        for q in ("esx08 디스크 응답 없음 알림 원인", "esx08 디스크가 응답 없음 알람", "esx08 GPU 응답 없음 알림 원인",
                  "esx08 어댑터 응답없음 경보"):
            out = asyncio.run(self._leaky([]).query(request=q))
            self.assertIn("장치 알림은 세지 않음", out["reply"].splitlines()[0], q)
            self.assertIn("0건", out["reply"], q)
        out = asyncio.run(self._leaky([at(20, "h11")]).query(request="esx11 디스크 응답 없음 알림 원인"))
        self.assertIn("1회입니다. ('디스크 응답 없음' 장치 알림은 세지 않음", out["reply"])
        # Review P2-1, P3-1, P3-2: a device word ending a host name, a ruled-out device, and the user's case in the quote.
        for q in ("ks-gpu 응답 없음 알림 원인", "esx08-gpu 응답 없음 알림 원인", "db-disk 응답 없음 알림", "esx.nic 응답 없음 알림",
                  "esx08 디스크는 응답 없음 아님, 호스트 응답 없음 알림 원인", "esx08 디스크 응답 없음 아니고 호스트 응답 없음 알림",
                  "esx08 디스크 응답 없음? 아니 호스트가 응답 없음 알림", "디스크 교체 후 esx08 응답 없음 알림"):
            out = asyncio.run(self._leaky([]).query(request=q))
            self.assertNotIn("장치 알림", out.get("reply", ""), q)
        # O-56 leftovers: a particle before the negation, 아닌, and 말고·빼고·제외 also rule the device out.
        for q in ("esx08 디스크 응답 없음은 아니고 호스트 응답 없음 알림 원인", "esx08 디스크 응답 없음 말고 호스트 응답 없음 알림",
                  "esx08 디스크 응답 없음 빼고 호스트 응답 없음 알림", "esx08 디스크 응답 없음 제외하고 호스트 응답 없음 알림",
                  "esx08 디스크 응답 없음이 아닌 호스트 응답 없음 알림", "esx08 GPU 응답 없음도 아님, 호스트 응답 없음 알림",
                  # #1027 QA P2-1·P3-1: 을/만 before 제외·빼고, 아냐, 빼면.
                  "esx08 디스크 응답 없음을 제외하고 호스트 응답 없음 알림", "esx08 디스크 응답 없음을 빼고 호스트 응답 없음 알림",
                  "esx08 디스크 응답 없음만 빼고 호스트 응답 없음 알림 보여줘", "esx08 디스크 응답 없음 아냐, 호스트 응답 없음 알림",
                  "esx08 디스크 응답 없음 빼면 호스트 응답 없음 알림 있어?",
                  # #1027 QA r2 P2-1: conjugated 제외 (한·해·하고 spaced·시키), 뺀, 외에.
                  "esx08 디스크 응답 없음 제외한 호스트 응답 없음 알림", "esx08 디스크 응답 없음은 제외해줘 호스트 응답 없음 알림만",
                  "esx08 디스크 응답 없음 제외 하고 호스트 응답 없음 알림", "esx08 디스크 응답 없음을 제외시키고 호스트 응답 없음 알림",
                  "esx08 디스크 응답 없음은 뺀 호스트 응답 없음 알림", "esx08 디스크 응답 없음 외에 호스트 응답 없음 알림 알려줘",
                  # #1027 QA P3: the device phrase ends mid-verb.
                  "esx08 디스크가 응답하지 않는 게 아니라 호스트 응답 없음 알림", "esx08 디스크 응답이 없는 건 아니고 호스트 응답 없음 알림",
                  "esx08 디스크가 응답하지 않은 게 아니고 호스트 응답 없음 알림", "esx08 디스크 응답이 없는 것은 아니고 호스트 응답 없음 알림",
                  "esx08 디스크 응답이 없는 것 말고 호스트 응답 없음 알림"):
            out = asyncio.run(self._leaky([]).query(request=q))
            self.assertNotIn("장치 알림", out.get("reply", ""), q)
        # ...while a plain device alert with a following clause keeps the note.
        # #1027 QA P3-2: suspecting the device (아닌지·아닌가) or another sense of 제외 is not ruling it out.
        for q in ("esx08 디스크 응답 없음 알림 원인 말해줘", "esx08 디스크 응답 없음 알림이 계속 떠",
                  "esx08 디스크 응답 없음 아닌지 확인해줘 알림", "esx08 알림이 디스크 응답 없음 아닌가요?",
                  "esx08 디스크 응답 없음 제외 규칙이 있어? 알림 원인", "esx08 디스크 응답 없음 제외 대상이야? 알림",
                  # #1027 QA r2 P3-1: "아냐?" suspects the device.
                  "esx08 디스크 응답 없음 아냐? 알림 원인", "esx08 알림 원인이 GPU 응답 없음 아냐?", "esx08 디스크 응답 없음 아닌감 알림",
                  # #1027 QA r3 P3-1: 외에도·말고도·빼고도 include the device.
                  "esx08 디스크 응답 없음 외에도 호스트 응답 없음 알림 같이 보여줘", "esx08 디스크 응답 없음 말고도 호스트 응답 없음 알림 떠",
                  "esx08 디스크 응답 없음 빼고도 알림이 많아",
                  # ...while the verb forms that report the device alert keep it.
                  "esx08 디스크가 응답하지 않는 게 문제야 알림 원인", "esx08 디스크 응답이 없는 건 언제부터야 알림"):
            out = asyncio.run(self._leaky([]).query(request=q))
            self.assertIn("장치 알림은 세지 않음", out.get("reply", ""), q)
        for q in ("esx08_gpu 응답 없음 알림", "esx08/gpu 응답 없음 알림", "esx08 디스크 응답 없음 아닙니다 호스트 응답 없음 알림"):
            out = asyncio.run(self._leaky([]).query(request=q))
            self.assertNotIn("장치 알림", out.get("reply", ""), q)
        for q, quote in (("esx08 디스크 응답 없음? 알림 원인 알려줘", "디스크 응답 없음"), ("İ esx08 디스크 응답 없음 알림 원인", "디스크 응답 없음")):
            out = asyncio.run(self._leaky([]).query(request=q))
            self.assertIn(f"('{quote}' 장치 알림은 세지 않음", out.get("reply", ""), q)
        out = asyncio.run(self._leaky([]).query(request="esx08 GPU 응답하지 않음 알림 원인"))
        self.assertIn("('GPU 응답하지' 장치 알림은 세지 않음", out["reply"])
        # P2-2: the note never pushes an answer over a cap main fitted (short form first, then gone).
        forms = set()
        for cap in range(680, 1010, 10):
            base = asyncio.run(self._leaky([at(20, "h11")], cap=cap).query(request="esx11 응답 없음 알림 원인"))
            out = asyncio.run(self._leaky([at(20, "h11")], cap=cap).query(request="esx11 디스크 응답 없음 알림 원인"))
            if wire_len(base) <= cap:
                self.assertLessEqual(wire_len(out), cap, cap)
            first = out["reply"].splitlines()[0]
            forms.add("long" if "'디스크 응답 없음'" in first else "short" if "장치 알림은 세지 않음" in first else "none")
        self.assertTrue({"long", "short"} <= forms, forms)
        # The drop rung's narrow window: one-step caps around where main's answer just fits.
        # The zero answer too (it has no ladder): around where main's answer just fits, the note shortens, then goes;
        # whenever a note is kept the answer is within the cap.
        zforms = set()
        for cap in range(370, 460, 2):
            out = asyncio.run(self._leaky([], cap=cap).query(request="디스크 응답 없음 알림 원인"))
            form = "long" if "'디스크 응답 없음'" in out["reply"] else "short" if "장치 알림은" in out["reply"] else "none"
            if form != "none":
                self.assertLessEqual(wire_len(out), cap, cap)
            zforms.add(form)
        self.assertEqual(zforms, {"long", "short", "none"})
        for cap in range(780, 1010, 10):
            out = asyncio.run(self._leaky([at(20, "h11")], cap=cap).query(request="esx11 디스크 응답 없음 알림 원인"))
            self.assertLessEqual(wire_len(out), cap, cap)
            self.assertIn("장치 알림은 세지 않음", out["reply"].splitlines()[0], cap)
        for q in ("esx08 응답 없음 알림 원인", "esx08 호스트가 응답 없음", "esx08 디스크 응답 없음", "esx08 Not Responding 알림 원인"):
            out = asyncio.run(self._leaky([]).query(request=q))
            self.assertNotIn("장치 알림은 세지 않음", out.get("reply", ""), q)
        # An IP-named host's short name is a bare number: "최근 100일" is a period, not a longer host number.
        ips = [{"id": "p1", "name": "10.0.0.1"}, {"id": "p11", "name": "10.0.0.11"}, {"id": "p2", "name": "192.168.10.11"}]
        for q in ("최근 100일 호스트 끊긴 적 있어?", "1000번 끊긴 적 있어?"):
            out = asyncio.run(self._leaky([at(20, "p2")], hosts=ips).query(request=q))
            self.assertNotEqual(out.get("error"), "not_found", q)
        # P2-2·P2-4: the note's count is the host's, and other hosts past five are counted, not dropped.
        nine = [{"id": f"k{i}", "name": f"ks-esx-{i:02d}.corp.lab"} for i in range(9)]
        lostn = [at(20, "k0")] + [at(10 + i, f"k{i}") for i in range(1, 9)]
        out = asyncio.run(self._leaky(lostn, hosts=nine, cap=4_000).query(request="호스트 끊긴 적 있어?"))
        self.assertIn("ks-esx-00.corp.lab 연결 끊김 1회", out["note"])
        self.assertIn("외 3대(3회)", out["reply"])
        self.assertLessEqual(wire_len(asyncio.run(self._leaky(lostn, hosts=nine, cap=1_000).query(request="호스트 끊긴 적 있어?"))), 1_000)
        # P2-5: a device alert on the host is not its disconnect.
        out = asyncio.run(self._leaky([at(20, "h8", "GPU is not responding")]).query(request="esx08 호스트 끊긴 적 있어?"))
        self.assertIn("esx08.rainbow.lab vCenter disconnect 알람 0건", out["reply"])
        out = asyncio.run(self._leaky([at(20, "h8", "Host is not responding")]).query(request="esx08 호스트 끊긴 적 있어?"))
        self.assertIn("esx08.rainbow.lab vCenter disconnect 1회", out["reply"].splitlines()[0])
        # P2-4: the alerts around it are the host's, its other views' and its parents' -- not whatever came back.
        near = [d._alert(None, "Alert of an unrelated object", "WARNING", d.S - 60_000, None, "zz9"),
                d._alert(None, "vSAN objects health", "CRITICAL", d.S - 120_000, None, "vc1")]
        out = asyncio.run(self._leaky([d._alert(None, name, "CRITICAL", d.S, d.S + 600_000, "h8")], near=near)
                          .query(request="esx08 호스트 끊긴 원인"))
        self.assertIn("vSAN objects health", out["reply"])
        self.assertNotIn("unrelated object", out["reply"])
        # P2-1: a host list cut at 500 leaves the rest unread -- said beside "0건", not a plain zero.
        many = [{"id": f"m{i}", "name": f"node{i:04d}.corp.lab"} for i in range(600)]
        out = asyncio.run(self._leaky([at(20, "m550")], hosts=many).query(request="호스트 끊긴 적 있어?"))
        self.assertIn("0건", out["reply"])
        self.assertIn("확인 못 함", out["reply"])

    def test_a_device_alert_named_not_responding_is_not_a_host_disconnect(self):
        # #944: "GPU is not responding" is an alert name. With an alert word the sentence asks about that alert.
        svc = self._svc()
        for q in ("esx08 GPU is not responding 알림 원인", "esx08 vGPU not responding alert", "esx08 NIC is not responding 알람",
                  "GPU is not responding 알림 원인"):
            self.assertFalse(svc._asks_about_disconnect(q), q)
        # Left as they were: no alert word, the host's own words beside it, the Korean forms, a name that ends in a device word.
        for q in (self.Q, "esx08 host is not responding 알림", "esx08 GPU is not responding", "esx08 not responding 알림 원인",
                  "esx08 GPU is not responding 알림인데 호스트 연결 끊긴 거야?", "esx08 디스크 응답 없음 알림 원인",
                  "esx-gpu01 is not responding 원인", "호스트 끊긴 적 있어?", "esx08 disconnected 알림"):
            self.assertTrue(svc._asks_about_disconnect(q), q)
        out = asyncio.run(svc.query(request="esx08 GPU is not responding 알림 원인"))
        self.assertNotIn("vCenter disconnect", json.dumps(out, ensure_ascii=False))

    def _main_reading(self, svc):
        """The same service with main's routing: a device word glued to a name is a device (before #956 O-56)."""
        svc._asks_about_disconnect = lambda r, glued_as_name=True: ToolService._asks_about_disconnect(svc, r, False)
        return svc

    def test_a_host_whose_name_ends_in_a_device_word_is_that_hosts_disconnect(self):
        # #956 O-56 (#950 review P3): host ks-gpu's "ks-gpu is not responding 알림 원인" went to the alert route and said
        # "0 alerts named 'gpu'" while ks-gpu had dropped off vCenter.
        d = DisconnectClient
        lost = [d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL", d.S, d.S + 600_000, "g1")]
        for hosts in ([{"id": "g1", "name": "ks-gpu"}, {"id": "h8", "name": "esx08.rainbow.lab"}],
                      [{"id": "g1", "name": "ks-gpu.corp.lab"}, {"id": "h8", "name": "esx08.rainbow.lab"}],
                      [{"id": "g1", "name": "rack1_DISK"}, {"id": "h8", "name": "esx08.rainbow.lab"}]):
            asked = hosts[0]["name"].split(".")[0]
            for q in (f"{asked} is not responding 알림 원인", f"{asked} not responding alert", f"{asked} IS NOT RESPONDING 알람 언제야?",
                      f"{asked} is  not responding 알림", f"최근 7일 {asked} is not responding 경보 원인"):
                out = asyncio.run(self._leaky(lost, hosts=hosts).query(request=q))
                with self.subTest(hosts=hosts[0]["name"], q=q):
                    self.assertIn(f"{hosts[0]['name']} vCenter disconnect 1회", out.get("reply", "").splitlines()[0])
                    self.assertEqual(out["used"]["hosts"], [hosts[0]["name"]])
        # The same through the shared routes (ops_top_n and ops_get_metric come in there).
        svc = self._leaky(lost, hosts=[{"id": "g1", "name": "ks-gpu"}])
        out = asyncio.run(svc._shared_routes("ks-gpu is not responding 알림 원인", budget=2_000))
        self.assertIn("ks-gpu vCenter disconnect 1회", out["reply"])

    def test_a_device_word_glued_to_a_name_that_is_no_host_is_answered_as_main(self):
        # Only a host the inventory has turns the sentence into a disconnect: "esx08-gpu" (a GPU of esx08), "vm-gpu"
        # (a VM) and a failed host list stay on main's route, byte for byte.
        d = DisconnectClient
        lost = [d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL", d.S, d.S + 600_000, "h8")]
        hosts = [{"id": "g1", "name": "ks-gpu"}, {"id": "h8", "name": "esx08.rainbow.lab"}]
        for q in ("esx08-gpu is not responding 알림 원인", "vm-gpu is not responding 알림", "esx08_nic is not responding alert",
                  "ks-gpu01 is not responding 알림", "my.disk is not responding 알람", "ks-gpu, vm-gpu is not responding 알림",
                  "esx08-gpu is not responding 알림 and ks-gpu is not responding 알림"):
            with self.subTest(q=q):
                ours = asyncio.run(self._leaky(lost, hosts=hosts).query(request=q))
                main = asyncio.run(self._main_reading(self._leaky(lost, hosts=hosts)).query(request=q))
                self.assertEqual(ours, main)
                self.assertNotIn("vCenter disconnect", json.dumps(ours, ensure_ascii=False))

        class Down(DisconnectClient):
            async def send(self, prepared):
                if (prepared.query or {}).get("resourceKind") == "HostSystem":
                    return 500, {"message": "boom"}, {}
                return await super().send(prepared)
        svc, base = self._svc(), self._main_reading(self._svc())
        svc.client, base.client = Down(), Down()
        q = "ks-gpu is not responding 알림 원인"
        self.assertEqual(asyncio.run(svc.query(request=q)), asyncio.run(base.query(request=q)))
        # Sentences main already sent here are unchanged: another disconnect word, no alert word, a spaced device word,
        # a path or a Korean name before it.
        for q in ("esx08-gpu is not responding 알림, esx08 끊긴 적 있어?", "ks-gpu is not responding", "esx08 GPU is not responding 알림 원인",
                  "esx08/gpu is not responding 알림", "서버-gpu is not responding 알림", "esx08 연결 끊김 원인"):
            with self.subTest(q=q):
                ours = asyncio.run(self._leaky(lost, hosts=hosts).query(request=q))
                main = asyncio.run(self._main_reading(self._leaky(lost, hosts=hosts)).query(request=q))
                self.assertEqual(ours, main)

    def test_the_last_rungs_keep_long_names_and_frequent_drops_within_the_cap(self):
        # #956 O-56 (#951 review): at a cap of 800 a long FQDN went 45 characters over and a host with many drops 31 over,
        # after every rung had run. The host row (the first line names the host in full) goes, then the year of the other
        # disconnects, then their times -- said, not silently.
        d = DisconnectClient
        name = "Host has lost connection to vCenter Server"

        def at(day, rid):
            return d._alert(None, name, "CRITICAL", _kst_ms(9, day, 10, 0, 0), _kst_ms(9, day, 10, 5, 0), rid)
        longfq = [{"id": f"L{i}", "name": f"esx{i:02d}.very-long-workload-domain-name.region-a.datacenter.example.com"}
                  for i in range(8, 20)]
        cases = (([at(9 + i % 9, f"L{8 + i % 12}") for i in range(30)], longfq, "호스트 끊긴 적 있어?"),
                 ([at(i, "h11") for i in range(1, 28)], None, "esx11 끊긴 원인"),
                 ([at(9, "h11"), at(12, "h11"), at(20, "h9"), at(15, "h8")], None, "호스트 끊긴 적 있어?"),
                 ([at(20, "h11")], None, "esx11, esx120, esx130 끊긴 적 있어?"))
        for lost, hosts, q in cases:
            for cap in range(750, 1510, 10):
                out = asyncio.run(self._leaky(lost, hosts=hosts, cap=cap).query(request=q))
                with self.subTest(q=q, cap=cap):
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertIn("vCenter disconnect", out["reply"].splitlines()[0])
        out = asyncio.run(self._leaky(cases[0][0], hosts=longfq, cap=800).query(request=cases[0][2]))
        self.assertNotIn("| 호스트(Host) |", out["reply"])
        self.assertIn("esx10.very-long-workload-domain-name.region-a.datacenter.example.com vCenter disconnect 3회",
                      out["reply"].splitlines()[0])
        # A host that dropped often: the year goes first, then the times become a count that says they were left out.
        forms = {}
        for cap in range(700, 1000, 5):
            out = asyncio.run(self._leaky(cases[1][0], cap=cap).query(request=cases[1][2]))
            row = next((r for r in out["reply"].splitlines() if r.startswith("| 같은 기간 다른 끊김")), "")
            self.assertTrue(row, cap)
            forms.setdefault("count" if "시각 생략" in row else "year" if "2026-09-2" in row else "short", cap)
            if "시각 생략" in row:
                self.assertIn("| 26회 (시각 생략, times omitted) |", row)
        self.assertEqual(set(forms), {"count", "short", "year"}, forms)
        # Where the answer fits, nothing changes: the host row and the dated times stay.
        out = asyncio.run(self._leaky(cases[1][0], cap=2_800).query(request=cases[1][2]))
        self.assertIn("| 호스트(Host) | esx11.rainbow.lab |", out["reply"])
        self.assertIn("2026-09-22 10:00, 2026-09-23 10:00", out["reply"])

    def test_a_host_joined_to_a_device_word_by_a_dot_is_that_host(self):
        # #1119 QA F3 (M1): "." glues a name as "-" and "_" do -- a host named dgx-a100.nic is that host's disconnect.
        d = DisconnectClient
        lost = [d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL", d.S, d.S + 600_000, "x1")]
        hosts = [{"id": "x1", "name": "dgx-a100.nic"}, {"id": "h8", "name": "esx08.rainbow.lab"}]
        out = asyncio.run(self._leaky(lost, hosts=hosts).query(request="dgx-a100.nic is not responding 알림 원인"))
        self.assertIn("dgx-a100.nic vCenter disconnect 1회", out["reply"].splitlines()[0])

    def test_a_glued_full_name_is_not_answered_by_its_short_name_twin(self):
        # #1119 Codex review P2: with dgx-a100.nic and dgx-a100.disk both hosts, "dgx-a100.nic is not responding alert"
        # passed the inventory check but the picker went by the short name dgx-a100 and took both; the later disconnect
        # of .disk was the answer for .nic.
        d = DisconnectClient
        name = "Host has lost connection to vCenter Server"
        lost = [d._alert(None, name, "CRITICAL", d.S - 86_400_000, d.S - 86_000_000, "n1"),
                d._alert(None, name, "CRITICAL", d.S, d.S + 600_000, "k1")]
        hosts = [{"id": "n1", "name": "dgx-a100.nic"}, {"id": "k1", "name": "dgx-a100.disk"},
                 {"id": "h8", "name": "esx08.rainbow.lab"}]
        for q in ("dgx-a100.nic is not responding alert", "DGX-A100.NIC is not responding 알림 원인"):
            svc = self._leaky(lost, hosts=hosts)
            asked, orig = [], svc.client.send

            async def send(p, orig=orig, asked=asked):
                if p.method == "POST" and "alertCriticality" in (p.body or {}):
                    asked.append(p.body["resourceId"])
                return await orig(p)
            svc.client.send = send
            out = asyncio.run(svc.query(request=q))
            with self.subTest(q=q):
                self.assertIn("dgx-a100.nic vCenter disconnect 1회", out["reply"].splitlines()[0])
                self.assertEqual(out["used"]["hosts"], ["dgx-a100.nic"])
                self.assertNotIn("dgx-a100.disk", out["reply"])
                self.assertEqual(asked, [["n1"]])
        # #1119 Codex review P2 (2nd): both twins named in full stay targets -- they used to remove each other, leave
        # nothing picked and query every host, so esx08's newer disconnect could become the answer.
        svc = self._leaky(lost + [d._alert(None, name, "CRITICAL", d.S + 900_000, d.S + 999_000, "h8")], hosts=hosts)
        asked, orig = [], svc.client.send

        async def send2(p, orig=orig, asked=asked):
            if p.method == "POST" and "alertCriticality" in (p.body or {}):
                asked.append(p.body["resourceId"])
            return await orig(p)
        svc.client.send = send2
        out = asyncio.run(svc.query(
            request="dgx-a100.nic is not responding alert and dgx-a100.disk is not responding alert"))
        self.assertCountEqual(out["used"]["hosts"], ["dgx-a100.disk", "dgx-a100.nic"])
        self.assertTrue(asked and all("h8" not in a for a in asked), asked)
        self.assertNotIn("esx08", out["reply"])
        # #1119 Codex review P2 (3rd): "A and B are not responding" glues only B; A, said in full, stays a target.
        for q in ("dgx-a100.nic and dgx-a100.disk are not responding alert", "dgx-a100.nic, dgx-a100.disk is not responding 알림"):
            svc = self._leaky(lost, hosts=hosts)
            asked3, orig = [], svc.client.send

            async def send3(p, orig=orig, asked3=asked3):
                if p.method == "POST" and "alertCriticality" in (p.body or {}):
                    asked3.append(p.body["resourceId"])
                return await orig(p)
            svc.client.send = send3
            out = asyncio.run(svc.query(request=q))
            with self.subTest(q=q):
                self.assertCountEqual(out["used"]["hosts"], ["dgx-a100.disk", "dgx-a100.nic"])
                self.assertTrue(asked3 and all(sorted(a) == ["k1", "n1"] for a in asked3), asked3)
        # #1119 Codex review P2 (4th): the full name given as `name` is that host only, too.
        svc = self._leaky(lost, hosts=hosts)
        asked4, orig = [], svc.client.send

        async def send4(p, orig=orig, asked4=asked4):
            if p.method == "POST" and "alertCriticality" in (p.body or {}):
                asked4.append(p.body["resourceId"])
            return await orig(p)
        svc.client.send = send4
        out = asyncio.run(svc.query(request="dgx-a100.nic is not responding alert", name="dgx-a100.nic"))
        self.assertEqual(out["used"]["hosts"], ["dgx-a100.nic"])
        self.assertEqual(asked4, [["n1"]])
        # The short name alone is as before: both hosts, the later disconnect first.
        out = asyncio.run(self._leaky(lost, hosts=hosts).query(request="dgx-a100 is not responding"))
        self.assertCountEqual(out["used"]["hosts"], ["dgx-a100.disk", "dgx-a100.nic"])
        self.assertIn("dgx-a100.disk vCenter disconnect 1회", out["reply"].splitlines()[0])
        # A short glued name (ks-gpu for ks-gpu.corp.lab) still finds its host.
        out = asyncio.run(self._leaky(lost, hosts=hosts + [{"id": "g1", "name": "ks-gpu.corp.lab"}]).query(
            request="ks-gpu is not responding 알림 원인"))
        self.assertEqual(out["used"]["hosts"], ["ks-gpu.corp.lab"])

    def test_the_host_list_is_read_once_when_a_glued_name_is_no_host(self):
        # #1119 QA F4: query() read the host list, declined, and _shared_routes read it again (0 -> 2 reads; a stalled
        # Operations waited out the timeout twice). Within one request it is read once.
        d = DisconnectClient
        lost = [d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL", d.S, d.S + 600_000, "g1")]
        hosts = [{"id": "g1", "name": "ks-gpu"}, {"id": "h8", "name": "esx08.rainbow.lab"}]
        for q, reads in (("vm-gpu is not responding 알림 원인", 1), ("esx08-gpu is not responding 알림", 1),
                         ("ks-gpu is not responding 알림 원인", 1), ("esx08 GPU is not responding 알림 원인", 0)):
            svc = self._leaky(lost, hosts=hosts)
            n = {"host": 0}
            orig = svc.client.send

            async def send(p, orig=orig, n=n):
                if (p.query or {}).get("resourceKind") == "HostSystem":
                    n["host"] += 1
                return await orig(p)
            svc.client.send = send
            asyncio.run(svc.query(request=q))
            self.assertEqual(n["host"], reads, q)
        # Called on its own (ops_top_n, ops_get_metric) the shared routes still decide for themselves.
        svc = self._leaky(lost, hosts=hosts)
        out = asyncio.run(svc._shared_routes("ks-gpu is not responding 알림 원인", budget=2_000))
        self.assertIn("ks-gpu vCenter disconnect 1회", out["reply"])

    def test_a_full_page_keeps_its_lower_bound_down_to_the_last_rung(self):
        # #1119 QA F2·F3 (M11): a full alert page with a long FQDN went 29 over at 800; the other disconnects, once a
        # count, keep "이상" (the page may hold more), and the last rung drops that row since the first line has the count.
        d = DisconnectClient
        name = "Host has lost connection to vCenter Server"
        longfq = [{"id": f"L{i}", "name": f"esx{i:02d}.very-long-workload-domain-name.region-a.datacenter.example.com"}
                  for i in range(8, 20)]
        lost = [d._alert(None, name, "CRITICAL", _kst_ms(9, 1 + i % 27, i % 24, 0, 0), _kst_ms(9, 1 + i % 27, i % 24, 5, 0), "L10")
                for i in range(1000)]
        seen = set()
        for cap in range(800, 1205, 5):
            out = asyncio.run(self._leaky(lost, hosts=longfq, cap=cap).query(request="esx10 끊긴 적 있어?"))
            with self.subTest(cap=cap):
                self.assertLessEqual(wire_len(out), cap)
                self.assertIn("1000회 이상", out["reply"].splitlines()[0])
                row = next((r for r in out["reply"].splitlines() if r.startswith("| 같은 기간 다른 끊김")), "")
                if "시각 생략" in row:
                    self.assertIn("| 999회 이상 (시각 생략, times omitted) |", row)
                seen.add("count" if "시각 생략" in row else "gone" if not row else "times")
        self.assertTrue({"count", "gone", "times"} <= seen, seen)

    def test_other_disconnects_across_a_new_year_keep_the_year(self):
        # MM-DD across December and January would read as one year; then the times go straight to a count.
        d = DisconnectClient
        name = "Host has lost connection to vCenter Server"
        import datetime as _dt
        kst = _dt.timezone(_dt.timedelta(hours=9))

        def at(y, m, day):
            ms = int(_dt.datetime(y, m, day, 10, 0, tzinfo=kst).timestamp() * 1000)
            return d._alert(None, name, "CRITICAL", ms, ms + 300_000, "h11")
        lost = [at(2025, 12, day) for day in range(20, 32)] + [at(2026, 1, day) for day in range(1, 6)]
        for cap in range(700, 1000, 5):
            out = asyncio.run(self._leaky(lost, cap=cap).query(request="esx11 끊긴 원인"))
            row = next((r for r in out["reply"].splitlines() if r.startswith("| 같은 기간 다른 끊김")), "")
            with self.subTest(cap=cap):
                self.assertTrue("2025-12-31 10:00" in row or "2026-01-01" in row or "시각 생략" in row, row)
                self.assertNotRegex(row, r"\| (?:\d\d-\d\d \d\d:\d\d, )")

    def test_the_lost_connection_search_filters_by_criticality(self):
        svc = self._svc()
        asyncio.run(svc.query(request=self.Q))
        first = svc.client.alert_bodies[0]
        self.assertEqual(first["alertCriticality"], ["CRITICAL", "IMMEDIATE"])
        self.assertEqual(first["resourceId"], ["h8"])

    def test_a_host_that_does_not_exist_is_said_to_not_exist(self):
        out = asyncio.run(self._svc().query(
            request="어젯밤 ESX-03 호스트가 Not Responding 상태가 된 원인이 뭐야?"))
        self.assertEqual(out["error"], "not_found")
        self.assertIn("esx-03", out["detail"])
        self.assertIn("esx08.rainbow.lab", out["next_step"])

    def test_no_disconnect_in_the_period_is_said_plainly(self):
        out = asyncio.run(self._svc(lost=False).query(request=self.Q))
        self.assertTrue(out.get("ok"))
        # reply 만 -- "없음" 이 뒤집힐 수 있는 data·note 는 싣지 않는다.
        self.assertIn("vCenter disconnect 알람 0건입니다.", out["reply"])

    def _full_page(self, lost):
        """끊김 찾기가 1,000건 꽉 찬 쪽을 돌려주는 대역 -- 다른 객체의 CRITICAL 알림 999건(또는 1,000건) + 물은 호스트의 끊김.
        A double whose disconnect search returns a full 1,000-alert page: other objects' CRITICAL alerts plus the host's."""
        svc = self._svc(lost=lost, cap=2_800)
        client = svc.client
        send = client.send

        async def full(prepared):
            status, body, h = await send(prepared)
            if prepared.method == "POST" and "alertCriticality" in (prepared.body or {}):
                own = body["alerts"]
                body = {"alerts": own + [client._alert("vSAN object health", "CRITICAL", client.S - 60_000 * i, None, "vc1")
                                          for i in range(1000 - len(own))]}
            return status, body, h
        client.send = full
        return svc

    def test_a_full_alert_page_makes_zero_no_verdict(self):
        """#956 O-56: 1,000건 쪽이 꽉 찼는데 "0건입니다" 로 단정했다 -- 그 밖에 끊김이 있을 수 있다.
        A full page answered "0" as a verdict; disconnects past it may exist."""
        out = asyncio.run(self._full_page(lost=False).query(request=self.Q))
        self.assertIn("읽은 알림 1,000건 안에서 vCenter disconnect 알람 0건입니다 (알림 1,000건 상한 -- 더 있을 수 있어 전체는 확인 못 함", out["reply"])
        self.assertEqual(out["used"]["alerts_read"], "1000 (page full)")

    def test_a_full_alert_page_makes_the_count_a_lower_bound(self):
        out = asyncio.run(self._full_page(lost=True).query(request=self.Q))
        self.assertIn("vCenter disconnect 1회 이상입니다 (알림 1,000건 상한 -- 더 있을 수 있어 전체는 확인 못 함, alert page full).", out["reply"])
        self.assertIn("Disconnected", out["reply"])
        # note 도 하한과 "읽은 것 중" 을 말한다(#1017 리뷰 P3-4). / The note says the lower bound too.
        svc = self._full_page(lost=True)
        svc.config.max_response_chars = 20_000
        note = asyncio.run(svc.query(request=self.Q))["note"]
        self.assertIn("연결 끊김 1회 이상(읽은 알림 1,000건 기준), 읽은 것 중 가장 최근 것", note)

    def test_a_failed_disconnect_search_is_not_zero(self):
        """#1017 리뷰 P2-1: 403·500·시간 초과가 "disconnect 알람 0건입니다" 로 나갔다.
        A failed search went out as zero disconnects."""
        for status in (403, 500):
            svc = self._svc(lost=False)
            send = svc.client.send

            async def failing(prepared, send=send, status=status):
                if prepared.method == "POST" and "alertCriticality" in (prepared.body or {}):
                    return status, {"message": "nope"}, {}
                return await send(prepared)
            svc.client.send = failing
            out = asyncio.run(svc.query(request=self.Q))
            with self.subTest(status=status):
                self.assertNotIn("0건입니다", str(out))
                self.assertIn("알림 조회 실패", str(out))

    def test_other_counts_in_a_full_page_are_lower_bounds_too(self):
        """#1017 리뷰 P2-2: 첫 줄은 "N회 이상" 인데 다른 호스트 칸은 "esx10 3회" 로 정확한 수처럼 읽혔다.
        The other hosts' counts read as exact beside a lower-bound head line."""
        svc = self._full_page(lost=True)
        send = svc.client.send

        async def more(prepared):
            status, body, h = await send(prepared)
            if prepared.method == "POST" and "alertCriticality" in (prepared.body or {}):
                body = {"alerts": [svc.client._alert("Host has lost connection to vCenter Server", "CRITICAL",
                                                     svc.client.S - 3_600_000 * i, None, "h9") for i in (1, 2)]
                        + [svc.client._alert("Host has lost connection to vCenter Server", "CRITICAL",
                                             svc.client.S - 3_600_000 * 3, None, "h8")]
                        + body["alerts"][:997]}
            return status, body, h
        svc.client.send = more
        svc.config.max_response_chars = 20_000
        out = asyncio.run(svc.query(request="9월 21일 호스트 끊긴 적 있어?"))
        self.assertIn("esx09 2회 이상", out["reply"])
        self.assertRegex(out["reply"], r"같은 기간 다른 끊김\(other disconnects\) \| [^\n]*\(읽은 것 중\) \|")
        for cap in (900, 950, 1000):
            svc.config.max_response_chars = cap
            out = asyncio.run(svc.query(request="9월 21일 호스트 끊긴 적 있어?"))
            with self.subTest(cap=cap):
                self.assertNotRegex(out["reply"], r"\| \d+대 \d+회 \|")
                self.assertIn("읽은 것 중 1대 2회", out["reply"])

    def test_the_full_page_mark_stays_within_the_cap(self):
        # 표시는 줄어도 빠지지 않는다; 바닥(734)은 main(710)보다 조금 길다 -- 그 위의 상한에서 넘지 않는다.
        # The mark shortens but stays; above the floor the answer fits.
        for lost in (True, False):
            for cap in range(740, 1310, 10):
                svc = self._full_page(lost)
                svc.config.max_response_chars = cap
                out = asyncio.run(svc.query(request=self.Q))
                with self.subTest(lost=lost, cap=cap):
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertIn("1,000건 상한", out["reply"])
                    if lost:
                        self.assertIn("1회 이상입니다", out["reply"])

    def test_a_page_short_of_full_says_nothing_of_it(self):
        # 작은 상한에서도 안 찬 쪽은 main 의 행을 그대로 둔다(#1017 리뷰 P3-4: 주변 알림 행 빼기가 꽉 찬 쪽만인지).
        # A page short of full keeps main's rows at small caps too.
        for lost in (True, False):
            for cap in (720, 760, 1000):
                out = asyncio.run(self._svc(lost=lost, cap=cap).query(request=self.Q))
                with self.subTest(lost=lost, cap=cap):
                    self.assertNotIn("1,000건", out["reply"])
                    self.assertNotIn("alerts_read", out.get("used", {}))
                    if lost:
                        self.assertIn("주변 1시간 다른 알람", out["reply"])

    def test_a_not_responding_alert_with_a_how_to_setting_or_definition_tail_is_not_the_disconnect_table(self):
        # #1119 QA F1: "<host> not responding 알림" + a how-to, setting or definition tail was the host's disconnect table
        # (main too, with esx08). The disconnect phrase only names the alert there; such a sentence goes where main sends it
        # without the disconnect phrase, byte for byte. Only a tail that is wholly one closed form leaves (#1124 QA round 2).
        d = DisconnectClient
        lost = [d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL", d.S, d.S + 600_000, "g1"),
                d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL", d.S - 86_400_000, d.S - 86_000_000, "h8")]
        hosts = [{"id": "g1", "name": "ks-gpu"}, {"id": "h8", "name": "esx08.rainbow.lab"}, {"id": "h9", "name": "esx09.rainbow.lab"}]
        tails = ("알림 뜨면 어떻게 해?", "알림 설정 어디서 바꿔?", "alert threshold 바꾸려면", "알림 정의가 뭐야?",
                 "알림 심각도 뭐야", "알림 어디서 봐?", "alert definition", "alert severity", "alert threshold",
                 "alert settings", "알림 없애려면", "알림 어떻게 해결해?", "알림 어떻게 꺼?", "알림 어떻게 대응해?",
                 "알림 무시해도 돼?", "알림 how do I disable it", "알림이 뭐야?", "알림 조치 방법", "알림 임계값", "알림 방지하려면",
                 "알림 무슨 뜻이야?", "알림 의미가 뭐야?", "alert what does it mean", "알림 끄는 법", "알림 뜨면 어떻게 돼?",
                 "알림이 뜨면 어떻게 대처해야 하나요?", "알림 뜨면 뭐 해야 돼?", "알림 임계치 바꾸려면?", "알림 정의 알려줘",
                 "alert threshold setting", "알림 어떻게 설정해?", "알림정의", "알림  설정   어디서 바꿔 ？")
        for host in ("ks-gpu", "esx08", "ESX08"):
            for tail in tails:
                q = f"{host} is not responding {tail}"
                with self.subTest(q=q):
                    self.assertFalse(self._leaky(lost, hosts=hosts)._asks_about_disconnect(q))
                    ours = asyncio.run(self._leaky(lost, hosts=hosts).query(request=q))
                    self.assertNotIn("vCenter disconnect", json.dumps(ours, ensure_ascii=False))
                    plain = asyncio.run(self._leaky(lost, hosts=hosts).query(request=f"{host} {tail}"))
                    self.assertEqual(ours, plain)
        # The shared routes (ops_top_n, ops_get_metric) read the same way.
        out = asyncio.run(self._leaky(lost, hosts=hosts)._shared_routes("esx08 is not responding 알림 정의가 뭐야?", budget=2_000))
        self.assertNotIn("vCenter disconnect", json.dumps(out or {}, ensure_ascii=False))
        # Everything off that short list keeps the table, as on main: an accepted-tail list (round 1) dropped 64 of 86
        # ordinary disconnect-fact sentences (#1124 QA F1).
        for tail in ("알림 원인", "알림 원인 좀 알려줘", "알림 발생 원인", "알림이 왜 떴어?", "알림 왜 떴는지 알려줘",
                     "알림 언제 처음 떴어?", "알림 지난주에 몇 번 떴어?", "알림 이번 달 이력", "알림 계속 떠요 원인이 뭐야",
                     "알림 어떻게 된 거야?", "알림 점검해줘", "알림 분석해줘", "알림 봐줘", "알림 체크해줘", "알림 무슨 일이야?",
                     "알림 뭐가 문제야?", "알림 떴는데 뭐야?", "알림 목록", "알림 안 없어져요", "알림 아니고?", "alert what happened",
                     "alert investigate", "alert check", "alert why did it fire", "alert show history", "알림 원인？", "알림",
                     "알림 정리해줘", "알림 괜찮아?", "알림 상세히 보여줘"):
            q = f"esx08 is not responding {tail}"
            with self.subTest(q=q):
                out = asyncio.run(self._leaky(lost, hosts=hosts).query(request=q))
                self.assertIn("esx08.rainbow.lab vCenter disconnect 1회", out["reply"].splitlines()[0])
        out = asyncio.run(self._leaky(lost, hosts=hosts).query(request="esx08 응답 없음 경보 점검해줘"))
        self.assertIn("esx08.rainbow.lab vCenter disconnect 1회", out["reply"].splitlines()[0])
        # Left as they were: no alert word, or a disconnect phrase after the alert word asks about the disconnect itself;
        # a how-to with "방법" still goes to the documentation gate before any of this.
        for q in ("esx08 not responding 뜨면 어떻게 해?", "esx08 연결 끊기면 어떻게 해?", "esx08 not responding",
                  "esx08 GPU is not responding 알림인데 호스트 연결 끊긴 거야? 설정", "esx08 연결 끊김 알림 기록"):
            with self.subTest(q=q):
                self.assertTrue(self._leaky(lost, hosts=hosts)._asks_about_disconnect(q))
        out = asyncio.run(self._leaky(lost, hosts=hosts).query(request="ks-gpu is not responding 알림 해결 방법"))
        self.assertNotIn("vCenter disconnect", json.dumps(out, ensure_ascii=False))

    def test_a_fact_question_with_a_how_to_or_setting_word_in_it_keeps_the_disconnect_table(self):
        # #1124 QA round 2 N1: round 2 searched the tail for a blocked word anywhere, and 23 fact questions that merely
        # contain one ("설정", "임계치", "어떻게", "심각도", "…면", "threshold", "how do I") lost main's disconnect table.
        # The tail must now be wholly one closed form; any other word keeps the table, as on main.
        d = DisconnectClient
        lost = [d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL", d.S, d.S + 600_000, "g1"),
                d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL", d.S - 86_400_000, d.S - 86_000_000, "h8")]
        hosts = [{"id": "g1", "name": "ks-gpu"}, {"id": "h8", "name": "esx08.rainbow.lab"}, {"id": "h9", "name": "esx09.rainbow.lab"}]
        for tail in ("알림 뜬 거면 재부팅된 거야?", "알림 설정 말고 실제 발생 시각 알려줘", "알림 심각도 뭐였어? 언제 떴어?",
                     "알림 몇 번 떴는지 보면 돼?", "알림 전면 장애야?", "알림 하드웨어 측면 원인 있어?", "알림 화면 캡처 있어?",
                     "알림 뜰 때 CPU 임계치 넘었어?", "알림 뜨기 전에 메모리 임계치 넘었었나?", "알림 지금 어떻게 돼?",
                     "알림 어떻게 돼?", "알림 어떻게 처리됐어?", "알림 처리됐어?", "알림 어떻게 하다 뜬 거야?",
                     "alert how do I know when it started?", "alert severity was critical?", "alert impact on VMs?",
                     "알림 영향으로 vMotion 실패했어?", "알림 뜬 뒤 설정 바뀌었나?", "알림 상태 변경 이력 보여줘",
                     "알림 어디서 난 거야?", "알림 네트워크 문제가 아니라면 원인 뭐야?", "알림 다시 떴는지 보려면 어디 봐?",
                     "알림 뜨면서 재부팅됐어?", "알림 뜬 다음 어떻게 됐어?", "알림이 vSAN 에 영향 있어?",
                     "알림 원인 그리고 HA 영향", "알림이 뜨면 HA 동작해?", "알림 뜨면 vm 은 어떻게 돼?", "알림 확인해줘",
                     # "확인·봐" are a how-to only with 어떻게/어디서; a closed head after a fact word is not the whole tail.
                     "알림 확인해", "알림 봐", "알림 원인이랑 심각도",
                     "알림 원인 아니고 esx08 발생 이력 보여줘",
                     # Another alert's definition in a later clause is not this alert's tail (#1124 Codex P2).
                     "원인 알려줘 그리고 CPU 알림 정의가 뭐야?", "알림 원인 알려주고 메모리 알림은 어떻게 꺼?"):
            q = f"esx08 not responding {tail}"
            with self.subTest(q=q):
                svc = self._leaky(lost, hosts=hosts)
                self.assertTrue(svc._asks_about_disconnect(q))
                out = asyncio.run(svc.query(request=q))
                self.assertIn("esx08.rainbow.lab vCenter disconnect 1회", out["reply"].splitlines()[0])
        out = asyncio.run(self._leaky(lost, hosts=hosts).query(request="esx08 lost connection alert 떴는데 threshold 넘은 거야?"))
        self.assertIn("esx08.rainbow.lab vCenter disconnect 1회", out["reply"].splitlines()[0])
        # The closed form, piece by piece: "어떻게 돼" is a how-to only after a condition clause; a past ending is a fact.
        closed = ToolService._ALERT_NOT_FACT_TAIL
        for tail in ("뜨면 어떻게 돼?", "뜰 때 어떻게 해?", "발생하는 경우 어떻게 대응해야 돼?", "threshold", "임계치 바꾸려면",
                     "어떻게 처리해야 하나요?", "설정해도 돼?"):
            self.assertTrue(closed.fullmatch(tail), tail)
        for tail in ("지금 어떻게 돼?", "어떻게 돼?", "어떻게 처리됐어?", "어떻게 처리했어?", "threshold 넘었어?",
                     "임계치 바꿨어?", "설정 바뀌었나?", "심각도 뭐였어?", "뜬 거면 재부팅된 거야?", "확인해줘"):
            self.assertFalse(closed.fullmatch(tail), tail)

    def test_not_a_but_b_asks_about_b_only_when_b_names_a_host(self):
        # #1119 QA F1: "ks-gpu is not responding 알림 아니고 esx08 끊김 원인" answered with ks-gpu, the host set aside.
        # #1124 QA F2: split only when B names a host -- round 1 split every "아니고" for routing and fell back to the whole
        # sentence only for names, so "원인이 네트워크 아니고 전원이야?" left the route and "원인 아니고 이력 보여줘" got raw JSON.
        set_clock_kst(self, "2026-12-23T14:00")                       # "9월 21일" is the latest one: another year's from 2027-09-21 on
        d = DisconnectClient
        lost = [d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL", d.S, d.S + 600_000, "g1"),
                d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL", d.S - 86_400_000, d.S - 86_000_000, "h8")]
        hosts = [{"id": "g1", "name": "ks-gpu"}, {"id": "h8", "name": "esx08.rainbow.lab"}, {"id": "h9", "name": "esx09.rainbow.lab"}]
        e8, e9 = "esx08.rainbow.lab", "esx09.rainbow.lab"
        for q, want in (("ks-gpu is not responding 알림 아니고 esx08 끊김 원인", [e8]),
                        ("esx08 is not responding 알림 아니고 esx09 끊김 원인", [e9]),
                        ("esx08 is not responding 알림이 아니라 esx09 끊긴 원인", [e9]),
                        ("esx08 아니구 esx09 not responding 원인", [e9]),
                        ("ESX08 아니고 ESX09 NOT RESPONDING 원인", [e9]),
                        ("esx08 이 아니라 esx09.rainbow.lab not responding 원인", [e9]),
                        ("esx08 아니고 esx09 도 아니고 ks-gpu not responding 원인", ["ks-gpu"]),
                        # B names only an inventory host: the sentence is still the disconnect question, B the target.
                        ("esx08,esx09 not responding 아니고 ks-gpu 원인", ["ks-gpu"]),
                        ("esx08 not responding 아니고 esx09 랑 ks-gpu 끊긴 원인", ["ks-gpu", e9]),
                        # B names no host: A set aside a cause or a wording, so the whole sentence is the question.
                        ("esx08 not responding 이 아니라 disconnected 알림 원인", [e8]),
                        ("esx08 not responding 인데 재부팅이 아니라 네트워크 때문이야?", [e8]),
                        ("esx08 not responding 원인 아니고 이력 보여줘", [e8]),
                        ("esx08 not responding 원인이 네트워크 아니고 전원이야?", [e8]),
                        ("esx08 not responding 원인 스위치 아니고 NIC 이야?", [e8]),
                        ("esx08 not responding 알림 원인이 스토리지가 아니라 네트워크야?", [e8]),
                        ("esx08 not responding 하드웨어 문제 아니고 vCenter 쪽이야?", [e8]),
                        # "뿐(만) 아니라" is "both", not "not A".
                        ("esx08 뿐 아니라 esx09 도 not responding 알림 원인", [e8, e9]),
                        ("esx08 뿐만 아니라 esx09 not responding 원인", [e8, e9]),
                        # Particle-bearing additive forms (#1124 Codex P2, QA r3 P3-4).
                        ("esx08뿐만이 아니라 esx09도 not responding 원인 알려줘", [e8, e9]),
                        ("esx08 만이 아니라 esx09 도 not responding 원인", [e8, e9]),
                        ("esx08 만 아니라 esx09 도 not responding 원인", [e8, e9]),
                        ("esx08 뿐이 아니라 esx09 도 not responding 원인", [e8, e9]),
                        # B names only the host A already named: A set aside a wording, not the host (#1124 QA round 2 N1).
                        ("esx08 not responding 알림 원인 아니고 esx08 발생 이력 보여줘", [e8]),
                        # A cause set aside after A's host, B offering another cause that names a host: still A's host
                        # (#1124 Codex P2).
                        ("esx08 not responding 알림 원인이 네트워크가 아니라 esx09 유지보수 때문이야?", [e8]),
                        ("esx08 not responding 이유가 전원 아니고 esx09 vMotion 탓이야?", [e8]),
                        # B is nothing but a host: an ellipsis asking A's question of B (#1124 QA round 2 N2).
                        ("esx09 not responding 알림 몇 번 떴어? esx09 아니고 esx08", [e8]),
                        ("esx08 not responding 알림 아니고요 esx09 은요?", [e9]),
                        # The polite ending goes with the correction (#1124 Codex P2).
                        ("esx08 not responding 알림 아니고요 esx09 끊김 원인", [e9]),
                        ("esx08 not responding 알림이 아니라요, esx09 not responding 원인", [e9]),
                        # The domain is part of the name in an ellipsis (#1124 Codex P2).
                        ("esx08 not responding 알림 아니고 esx09.rainbow.lab", [e9]),
                        ("esx08 not responding 알림 아니고 ESX09.rainbow.lab 은요?", [e9])):
            with self.subTest(q=q):
                svc = self._leaky(lost, hosts=hosts)
                self.assertTrue(svc._asks_about_disconnect(q))
                out = asyncio.run(svc.query(request=q))
                self.assertEqual(sorted(out["used"]["hosts"]), sorted(want))
        # The period is still read from the whole sentence.
        out = asyncio.run(self._leaky(lost, hosts=hosts).query(request="9월 21일 esx08 is not responding 알림 아니고 esx09 끊김 원인"))
        self.assertEqual(out["used"]["period"], "2026-09-21 00:00 ~ 2026-09-22 00:00")
        # A B that names a host but asks no disconnect question leaves the route.
        self.assertFalse(self._leaky(lost, hosts=hosts)._asks_about_disconnect("esx08 not responding 아니고 esx09 vmnic 문제야?"))
        # Only a B with a host splits, so "아니라면 뭐야?", "아니고?" and a cause set aside never split.
        for q in ("esx08 끊긴 거 아니고?", "esx08 끊긴 거 아니고 ?", "esx08 not responding 알림 아니라면 뭐야?",
                  "esx08 not responding 원인 아니고 이력 보여줘", "esx08 아니고 ks-gpu 원인"):
            self.assertEqual(ToolService._disconnect_subject(q), q)
        self.assertEqual(ToolService._disconnect_subject("esx08 아니고 ks-gpu 원인", ["ks-gpu"]), "ks-gpu 원인")
        self.assertEqual(ToolService._disconnect_subject("esx08 아니고 ks-gpu01 원인", ["ks-gpu"]), "esx08 아니고 ks-gpu01 원인")
        self.assertEqual(ToolService._disconnect_subject("esx08 아니고 vm-esx09x 원인"), "esx08 아니고 vm-esx09x 원인")
        self.assertEqual(ToolService._disconnect_subject("esx08 원인 아니고 esx08 이력"), "esx08 원인 아니고 esx08 이력")
        self.assertEqual(ToolService._disconnect_subject("esx08 원인 아니고 esx08 랑 esx09 이력"), "esx08 랑 esx09 이력")
        # Only a bare host is an ellipsis; a B that asks something of its own is judged on its own.
        self.assertTrue(ToolService._names_only_hosts("esx08"))
        self.assertTrue(ToolService._names_only_hosts("요 esx09 은요?"))
        self.assertFalse(ToolService._names_only_hosts("esx09 vmnic 문제야?"))
        self.assertFalse(ToolService._names_only_hosts("esx09 이력"))

    def test_a_how_to_question_still_goes_to_the_documentation_gate(self):
        out = asyncio.run(self._svc().query(request="호스트가 Not Responding 일 때 해결 방법"))
        self.assertNotIn("연결 끊김", str(out.get("data", "")))
        self.assertIsNotNone(unsupported_topic("호스트가 Not Responding 일 때 해결 방법"))

    def test_calendar_dates_and_last_night_are_parsed(self):
        svc = self._svc()
        now = _kst_ms(10, 7, 14, 0)
        self.assertEqual(svc._parse_time_range("9월 21일 esx08", now_ms=now),
                         (_kst_ms(9, 21, 0, 0), _kst_ms(9, 22, 0, 0)))
        self.assertEqual(svc._parse_time_range("어젯밤 호스트", now_ms=now),
                         (_kst_ms(10, 6, 18, 0), _kst_ms(10, 7, 9, 0)))


class TestDisconnectNameForms(unittest.TestCase):
    """#956 O-56: 범위·목록·인벤토리 꼴의 이름. 앞 이름 하나만 대상이 되어 가운데 호스트와 없는 이름이 말없이 빠졌고, IP 호스트의
    짧은 이름 "10" 이 "최근 10일" 에 맞았다. / Range, list and inventory-shaped names: only the first name was a target and
    the hosts between and absent names went in silence; an IP host's short "10" matched "최근 10일"."""

    INV = {"esx": [f"esx{i:02d}.rainbow.lab" for i in range(8, 13)],
           "ip": ["esx08.rainbow.lab", "10.0.0.1", "10.0.0.2"],
           "kr": ["esx08.rainbow.lab", "ks-esx-01.lab", "ks-esx-02.lab"],
           "node": ["esx08.rainbow.lab", "node01.lab", "node02.lab"],
           "ip4": ["10.0.0.1", "10.0.0.2", "10.0.0.3"]}

    def ask(self, inv, q):
        index = ApiIndex()
        index.add_spec(DISCONNECT_SPEC, "product")
        client = DisconnectClient(True, None)
        client.HOSTS = [{"id": "h8" if n.startswith("esx08") else f"x{i}", "name": n} for i, n in enumerate(self.INV[inv])]
        out = asyncio.run(ToolService(Config(api_host="product", api_user="u", api_password="p", max_response_chars=2800),
                                      index, client).query(request=q))
        used = out.get("used") or {}
        return used.get("hosts"), used.get("not_found"), out

    def test_a_range_or_list_takes_the_hosts_between(self):
        four = [f"esx{i:02d}.rainbow.lab" for i in (8, 9, 10, 11)]
        for q in ("9월 21일 esx08~11 호스트 끊긴 적 있어?", "9월 21일 esx08-11 호스트 끊긴 적 있어?",
                  "9월 21일 esx08~esx11 끊긴 적 있어?", "9월 21일 esx08 부터 esx11 까지 끊긴 적 있어?"):
            with self.subTest(q):
                self.assertEqual(sorted(self.ask("esx", q)[0]), four)
        self.assertEqual(sorted(self.ask("esx", "9월 21일 esx08, 09, 10 끊긴 적 있어?")[0]), four[:3])
        self.assertEqual(sorted(self.ask("esx", "9월 21일 esx08/09 끊긴 적 있어?")[0]), four[:2])
        self.assertEqual(sorted(self.ask("node", "9월 21일 node01~02 끊긴 적 있어?")[0]), ["node01.lab", "node02.lab"])

    def test_numbers_of_a_range_or_list_not_in_the_inventory_are_named(self):
        hosts, absent, out = self.ask("esx", "9월 21일 esx08,09,15 끊긴 적 있어?")
        self.assertEqual(absent, ["esx15"])
        self.assertIn("'esx15': Operations 에 없는 호스트 이름", out["reply"])
        hosts, absent, out = self.ask("esx", "9월 21일 esx08~15 호스트 끊긴 적 있어?")
        self.assertEqual((hosts, absent), (5, ["esx13", "esx14", "esx15"]))

    def test_absent_names_shaped_like_the_inventory_are_named(self):
        for inv, q, name in (("kr", "9월 21일 esx08, ks-esx-05 끊긴 적 있어?", "ks-esx-05"),
                             ("node", "9월 21일 esx08, node07 끊긴 적 있어?", "node07"),
                             ("ip", "9월 21일 esx08, 10.0.0.9 끊긴 적 있어?", "10.0.0.9")):
            with self.subTest(q):
                hosts, absent, out = self.ask(inv, q)
                self.assertEqual((hosts, absent), (["esx08.rainbow.lab"], [name]))
        _, _, out = self.ask("node", "9월 21일 node07, node08 끊긴 적 있어?")
        self.assertEqual(out.get("error"), "not_found")

    def test_an_ip_host_is_found_by_its_whole_address_only(self):
        self.assertEqual(self.ask("ip", "esx08 최근 10일 끊긴 적 있어?")[0], ["esx08.rainbow.lab"])
        self.assertEqual(self.ask("ip", "9월 21일 10.0.0.1 끊긴 적 있어?")[0], ["10.0.0.1"])
        self.assertEqual(self.ask("ip", "VCF 9.0.1.0 업그레이드 후 esx08 끊긴 적 있어?")[:2], (["esx08.rainbow.lab"], None))

    def test_an_ip_range_or_list_takes_the_addresses_between(self):
        # #1019 review P2-1: the short "10" picked every IP host by luck before; by whole address the middle went silent.
        three = ["10.0.0.1", "10.0.0.2", "10.0.0.3"]
        for q in ("10.0.0.1~3 끊긴 적", "10.0.0.1-3 끊긴 적", "10.0.0.1, 2, 3 끊긴 적", "10.0.0.1~10.0.0.3 끊긴 적",
                  "10.0.0.1부터 10.0.0.3까지 끊긴 적"):
            with self.subTest(q):
                self.assertEqual(sorted(self.ask("ip4", q)[0]), three)

    def test_what_follows_a_range_end_is_an_allow_list(self):
        # #1019 review P1: a block-list of units read "esx08에서 100ms" as esx08..100 with dozens of made-up names.
        for q in ("esx08에서 100ms 넘는 지연 뒤 끊겼어?", "esx08에서 64 GB 메모리 부족 후 끊긴 적", "esx08에서 25G 업링크 끊긴 적 있어?",
                  "esx08 에서 40 vm 끊긴 적 있어?", "esx08에서 30 sec 동안 끊긴 적", "esx08에서 12 이상 끊긴 적",
                  "esx08 ~ 11 오전 끊긴 적", "esx08 ~ 11am 끊긴 적", "esx08 - 11 am 끊긴 적", "esx08 ~ 12 KST 사이 끊긴 적",
                  "esx08 ~ 12pm 끊긴 적", "esx08, 16 vCPU 끊긴 적", "esx08, 32 cores 끊긴 적", "esx08, 2026 끊긴 적",
                  "esx08~250 끊긴 적", "esx8~11 끊긴 적", "esx08에서 11까지 끊긴 적", "esx08 to 11 끊긴 적"):
            with self.subTest(q):
                hosts, absent, _ = self.ask("esx", q)
                self.assertNotEqual(hosts, 5)
                self.assertFalse(hosts and len(hosts) > 1, hosts)
                self.assertIsNone(absent)
        # "to" pairs a vMotion's source and destination: the two hosts, not the range (round 2 P3-a).
        for q in ("vMotion esx08 to esx11 끊긴 적", "esx08 에서 esx11 로 vMotion 하다 끊긴 적", "esx08에서 esx11로 마이그레이션 중 끊긴 적"):
            with self.subTest(q):
                self.assertEqual(sorted(self.ask("esx", q)[0]), ["esx08.rainbow.lab", "esx11.rainbow.lab"])

    def test_a_range_followed_by_a_time_or_target_word_is_spread(self):
        # #1019 round 2 P2-b: the allow-list blocked the commonest form, a period right after the names.
        four = [f"esx{i:02d}.rainbow.lab" for i in (8, 9, 10, 11)]
        for q in ("esx08 ~ esx11 어제 끊긴 적", "esx08 through esx11 어제 끊긴 적", "esx08~esx11 vmotion 후 끊긴 적",
                  "esx08~11 어제 끊긴 적", "esx08~11 최근 7일 끊긴 적", "esx08~11 서버 끊긴 적 있어?",
                  "esx08~11 모두 끊긴 적", "esx08~11 중에 끊긴 거 있어?", "esx08~11번 호스트 끊긴 적", "esx08, 09, 10, 11. 끊긴 적"):
            with self.subTest(q):
                self.assertEqual(sorted(self.ask("esx", q)[0]), four)

    def test_an_absent_ip_on_another_subnet_is_asked_back_or_named(self):
        # #1019 round 2 P2-a: filtering by /24 sent "172.16.0.21" back to an every-host answer.
        for q in ("172.16.0.21 호스트 끊긴 적 있어?", "10.0.1.5 끊긴 적", "호스트 주소 10.0.0.9 끊긴 적 있어?",
                  "IP주소 10.0.0.9 끊긴 적", "vc 10.0.0.9 끊긴 적"):
            with self.subTest(q):
                self.assertEqual(self.ask("ip4", q)[2].get("error"), "not_found")
        self.assertEqual(self.ask("ip4", "10.0.0.1, 10.0.1.5 끊긴 적")[:2], (["10.0.0.1"], ["10.0.1.5"]))
        self.assertEqual(self.ask("ip", "esx08 주소 10.0.0.9 끊긴 적")[:2], (["esx08.rainbow.lab"], ["10.0.0.9"]))
        self.assertEqual(self.ask("ip", "esx08, mgmt-vc 10.0.0.9 끊긴 적")[:2], (["esx08.rainbow.lab"], ["10.0.0.9"]))

    def test_a_sentence_that_leaves_hosts_out_is_not_spread(self):
        # #1019 review P2-2: the hosts left out became the targets.
        for q in ("esx08~11 제외하고 끊긴 적 있어?", "esx08~11 말고 esx12 끊긴 적", "esx08 ~ 11 끊긴 적, esx12 는 빼고"):
            with self.subTest(q):
                hosts = self.ask("esx", q)[0]
                self.assertNotIn("esx09.rainbow.lab", hosts if isinstance(hosts, list) else [])
                self.assertNotEqual(hosts, 5)

    def test_odd_input_does_not_break_the_tool(self):
        # #1019 review P3-1: int() of a 4,300-digit number raised ValueError.
        _, _, out = self.ask("esx", "esx08~" + "9" * 5000 + " 끊긴 적")
        self.assertIn("reply", out)
        # P3-4: a netmask or another subnet's address is no absent host.
        self.assertEqual(self.ask("ip", "esx08 255.255.255.0 서브넷 끊긴 적")[:2], (["esx08.rainbow.lab"], None))
        self.assertEqual(self.ask("ip", "esx08 vmk0 192.168.10.10 끊긴 적")[:2], (["esx08.rainbow.lab"], None))
        # A network address (x.x.x.0) is no absent host either (#1019 round 4 P3-1).
        self.assertEqual(self.ask("ip", "esx08 10.0.0.0/24 대역 끊긴 적")[:2], (["esx08.rainbow.lab"], None))

    def test_numbers_that_are_times_counts_or_dates_are_no_range(self):
        for q in ("esx08~11일 끊긴 적 있어?", "9월 21일 esx08 11일 끊긴 적 있어?", "esx08에서 11번 끊겼어?",
                  "esx08 - 11:30 이후 끊긴 적 있어?", "esx08 ~ 12/1 끊긴 적 있어?", "esx08, 9/21 끊긴 적 있어?",
                  "9월 21일 esx08, 3 호스트 끊긴 적 있어?", "9월 21일 esx08-1 끊긴 적 있어?", "esx08 부터 10시까지 끊긴 적 있어?"):
            with self.subTest(q):
                self.assertEqual(self.ask("esx", q)[:2], (["esx08.rainbow.lab"], None))


class HaClient:
    """ks-mgmt-cl01 의 2026-10-07 실제 HA 값을 담은 대역."""

    PROPS = {"configuration|dasConfig|enabled": "Enabled",
             "configuration|dasConfig|admissionControlEnabled": "true",
             "configuration|dasConfig|hostFailoverLevel": "1.0",
             "configuration|dasConfig|cpuFailoverPercent": "25.0",
             "configuration|dasConfig|memFailoverPercent": "31.0"}
    STATS = {"configuration|dasConfig|currentCpuFailoverResourcesPercent": 87.0,
             "configuration|dasConfig|currentMemoryFailoverResourcesPercent": 90.0,
             "summary|total_number_hosts": 4.0}
    MEM_KB = {"h8": 1.07355014e9, "h9": 8.05114828e8, "h10": 8.05114828e8, "h11": 8.0511476e8}
    # 호스트 가용 용량(실측): CPU 106,463 MHz, 메모리 909 GB / 658 GB (KB).
    CAPS = {"cpu|totalCapacity_average": {h: 106463.0 for h in MEM_KB},
            "mem|totalCapacity_average": {"h8": 953245440.0, "h9": 690647104.0,
                                          "h10": 681936320.0, "h11": 683401152.0}}

    # 실제 예약 VM(이름 그대로) + 예약 없는 VM 18대. 20대 중 19대 켜짐.
    QWEN = "pais-c0965260-qwen3-8-27b-gguf-cpu-compb-de3609d6-6dfd-4645r2vs"
    GEMMA = "pais-c0965260-gemma-4-26b-a4b-gptq-compx-a2e45f8f-e62e-43c8hvqd"
    VMS = {h: [(f"{h}v{j}", f"vm-{h}-{j}") for j in range(5)] for h in MEM_KB}
    VMS["h8"][0] = ("h8v0", QWEN)
    VMS["h9"][0] = ("h9v0", GEMMA)
    RES = {"h8v0": {"config|cpuAllocation|reservation": "28800.0",
                    "config|memoryAllocation|reservation": "6.7108864E7"},
           "h9v0": {"config|memoryAllocation|reservation": "6.7108864E7"}}
    OFF = {"h11v4"}

    async def send(self, prepared):
        url, body = str(prepared.url), (prepared.body or {})
        if prepared.method == "GET":
            if "/relationships/" in url:
                for h, vms in self.VMS.items():
                    if f"/resources/{h}/" in url:
                        return 200, {"resourceList": [
                            {"id": v, "name": n, "kind": "VirtualMachine"} for v, n in vms]}, {}
                return 200, {"resourceList": [
                    {"id": f"h{i}", "name": f"esx{i:02d}.rainbow.lab", "kind": "HostSystem"}
                    for i in range(8, 12)] + [{"id": "ds1", "name": "ds", "kind": "Datastore"}]}, {}
            return 200, {"resourceList": [{"id": "cl1", "name": "ks-mgmt-cl01"}]}, {}
        if "propertyKeys" in body:
            if "config|cpuAllocation|reservation" in body["propertyKeys"]:
                def props(v):
                    p = dict(self.RES.get(v, {}))
                    p["summary|runtime|powerState"] = "Powered Off" if v in self.OFF else "Powered On"
                    return p
                return 200, {"values": [
                    {"resourceId": v, "property-contents": {"property-content": [
                        {"statKey": k, "values": [x]} for k, x in props(v).items()]}}
                    for v in body["resourceIds"]]}, {}
            if body["propertyKeys"] == ["hardware|memorySize"]:
                return 200, {"values": [
                    {"resourceId": h, "property-contents": {"property-content": [
                        {"statKey": "hardware|memorySize", "values": [str(kb)]}]}}
                    for h, kb in self.MEM_KB.items()]}, {}
            return 200, {"values": [{"resourceId": "cl1", "property-contents": {"property-content": [
                {"statKey": k, "values": [v]} for k, v in self.PROPS.items()]}}]}, {}
        key = body["statKey"][0]
        if key in self.CAPS:
            return 200, {"values": [{"resourceId": h, "stat-list": {"stat": [
                {"statKey": {"key": key}, "data": [x]}]}} for h, x in self.CAPS[key].items()]}, {}
        return 200, {"values": [{"resourceId": "cl1", "stat-list": {"stat": [
            {"statKey": {"key": key}, "data": [self.STATS[key]]}]}}]}, {}

    async def health(self):
        return {"reachable": True}


class TestHaSettingsAreFactsAndTheJudgementGoesToVcenter(unittest.TestCase):
    """2026-10-07: "HA Admission Control 은 슬롯 방식과 퍼센트 방식 중 우리 환경에
    어느 쪽이 맞아?" 에 모델이 tool 을 안 불렀고, 판단을 맡기자 "vCenter 권장
    사항에 따르면" 을 지어냈다. 판단 근거(최대 예약 64 GB / 28.8 GHz, 슬롯 추정)와
    규칙에 따른 결론을 서버가 항목/값 세로 표로 준다."""

    Q = "HA Admission Control은 슬롯 방식과 퍼센트 방식 중 우리 환경에 어느 쪽이 맞아?"

    def _svc(self):
        index = ApiIndex()
        index.add_spec(DISCONNECT_SPEC, "product")
        index.add_spec({"openapi": "3.0.0", "servers": [{"url": "https://product"}],
                        "paths": {k: v for k, v in TOPN_SPEC["paths"].items()
                                  if "latest/query" in k}}, "product2")
        config = Config(api_host="product", api_user="u", api_password="p",
                        max_response_chars=1_000)
        return ToolService(config, index, HaClient())

    def test_the_answer_is_a_finished_reply_to_copy(self):
        # JSON 을 표로 다시 짜게 했더니 gemma4 가 값을 섞었다. 서버가 답을 다 쓴다.
        out = asyncio.run(self._svc().query(request=self.Q))
        self.assertTrue(out.get("ok"), out)
        self.assertNotIn("data", out)
        # 2026-10-12: 한국어만 줬더니 gemma 가 낱말을 바꾸고 결론(퍼센트)을 슬롯으로 뒤집었다.
        # 한국어 + 괄호 영어, 결론은 영어 낱말(PERCENTAGE)이 기준.
        self.assertEqual(out["reply"], "\n".join([
            "ks-mgmt-cl01 HA Admission Control 판단 근거(evidence)",
            "",
            "| 항목(Item) | 값(Value) |",
            "|---|---|",
            "| 현재 설정(Current policy) | PERCENTAGE (estimated), host failures tolerated: 1, CPU 25% / MEM 31% 예약(reserved) |",
            "| 장애 후 여유(Failover headroom) | CPU 87% / MEM 90% 여유(free) |",
            "| 호스트(Hosts) | 4대 (MEM 1024 GB 1대, 768 GB 3대) |",
            "| VM(VMs) | powered-on 19 / total 20, 예약 VM(reserved): MEM 2, CPU 1 |",
            f"| 최대 예약(Max reservation) | CPU 28.8 GHz, MEM 64 GB ({HaClient.QWEN}) |",
            "| 슬롯(Slot estimate) | 호스트당 3/3/3/3 슬롯, 장애 후 ~9 슬롯 = 최대 VM ~9대(max ~9 VMs) "
            "(overhead excluded, actual fewer) |",
            "| 권장(Recommendation) | 퍼센트 방식(PERCENTAGE). 슬롯 방식(SLOT)이면 VM ~9대 vs powered-on VM 19대. "
            "Host sizes differ. |"]))
        self.assertLessEqual(wire_len(out), 1_000)

    def test_the_verdict_survives_a_tight_budget(self):
        svc = self._svc()
        svc.config.max_response_chars = 700
        out = asyncio.run(svc.query(request=self.Q))
        self.assertIn("| 권장(Recommendation) | 퍼센트 방식(PERCENTAGE).", out["reply"])
        self.assertIn("| 슬롯(Slot estimate) |", out["reply"])
        self.assertNotIn("Failover headroom", out["reply"])
        self.assertNotIn("vCenter", out["reply"])

    def test_the_rules_for_other_environments(self):
        base = {"HA": "켜짐", "Admission Control": "켜짐", "vms": 10, "vms_on": 10,
                "hosts_gb": [768, 768]}

        def verdict(**kw):
            return {x["항목"]: x["값"] for x in ToolService._ha_row("c", dict(base, **kw))}["판단"]
        self.assertIn("예약 VM 0대(no reservation)",
                      verdict(cpu_res=(0, 0, None), mem_res=(0, 0, None)))
        many = verdict(cpu_res=(6, 4.0, "x"), mem_res=(6, 16.0, "x"))
        self.assertTrue(many.startswith("슬롯(SLOT) 또는 퍼센트(PERCENTAGE)"), many)
        self.assertNotIn("크기가 달라", many)
        tight = verdict(cpu_res=(6, 4.0, "x"), mem_res=(6, 16.0, "x"),
                        host_caps=[(20.0, 600.0), (20.0, 600.0)])     # 호스트당 5개 -> 장애 대비 후 5 < 10
        self.assertIn("VM ~5대 vs", tight)
        self.assertIn("N/A", ToolService._ha_row(
            "c", {"HA": "켜짐", "Admission Control": "꺼짐"})[-1]["값"])

    def test_ha_is_matched_as_a_word_only(self):
        svc = self._svc()
        self.assertTrue(svc._asks_about_ha("HA 설정 보여줘"))
        self.assertTrue(svc._asks_about_ha("클러스터 HA가 켜져 있어?"))
        self.assertFalse(svc._asks_about_ha("datastore usage chart"))
        self.assertFalse(svc._asks_about_ha("클러스터 목록"))


class VcfClient:
    """ks-vcf 의 2026-10-08 실제 값을 줄여 담은 대역 (인스턴스 1, 도메인 1, 호스트 4)."""

    KIDS = {"inst1": [("dom1", "ks-mgmt", "VCFDomain"), ("x", "ks-sddc9-mgr", "VCF_DEPLOYMENT")],
            "dom1": [("vc1", "ks-vcs9-mgmt.rainbow.lab", "VMwareAdapter Instance")],
            "vc1": [("dc1", "ks-mgmt-dc01", "Datacenter"), ("tn", "esx08", "TransportNode")],
            "dc1": [("cl1", "ks-mgmt-cl01", "ClusterComputeResource"), ("ds", "ds", "Datastore")],
            "cl1": [(f"h{i}", f"esx{i:02d}.rainbow.lab", "HostSystem") for i in range(8, 12)]}
    PARENTS: dict = {}
    PROPS = {"inst1": {"configuration|VCF_Version": "9.1.1.0.25713928"},
             "dom1": {"configuration|DomainType": "MANAGEMENT", "configuration|DomainState": "ACTIVE",
                      "configuration|VCVersion": "9.1.1.0.25712839",
                      "configuration|NSXVersion": "9.1.1.0.25691509"},
             "auto1": {"General|vcfaProductVersion": "9.1"},
             **{f"h{i}": {"summary|version": "9.1.1-25714478"} for i in range(8, 12)}}

    async def send(self, prepared):
        url, q, body = str(prepared.url), (prepared.query or {}), (prepared.body or {})
        if prepared.method == "GET":
            if "/relationships/" in url:
                rid = url.split("/resources/")[1].split("/")[0]
                table = self.PARENTS if url.endswith("/parents") else self.KIDS
                return 200, {"resourceList": [{"id": i, "name": n, "kind": k}
                                              for i, n, k in table.get(rid, [])]}, {}
            if q.get("resourceKind") == "VcfAdapterInstance":
                return 200, {"resourceList": [{"id": "inst1", "name": "ks-vcf"}]}, {}
            if q.get("resourceKind") == "AutomationAdapter Instance":
                return 200, {"resourceList": [{"id": "auto1", "name": "VCF Automation"}]}, {}
            return 200, {"resourceList": []}, {}
        return 200, {"values": [
            {"resourceId": rid, "property-contents": {"property-content": [
                {"statKey": k, "values": [v]} for k, v in self.PROPS.get(rid, {}).items()
                if k in body["propertyKeys"]]}}
            for rid in body["resourceIds"]]}, {}

    async def health(self):
        return {"reachable": True}


class TestVcfVersionsAreAFinishedReply(unittest.TestCase):
    """2026-10-08: "관리 중인 VCF 인스턴스와 도메인별 현재 버전을 정리해줘" 에
    이름에 vcf 가 든 VM 목록이 나갔다. VCF 어댑터에서 인스턴스·도메인 버전을,
    도메인 -> vCenter -> 데이터센터 -> 클러스터 -> 호스트로 ESXi 버전을 모은다."""

    Q = "관리 중인 VCF 인스턴스와 도메인별 현재 버전을 정리해줘"

    def _svc(self):
        index = ApiIndex()
        index.add_spec(DISCONNECT_SPEC, "product")
        index.add_spec({"openapi": "3.0.0", "servers": [{"url": "https://product"}],
                        "paths": {k: v for k, v in TOPN_SPEC["paths"].items()
                                  if "properties/latest" in k}}, "product2")
        config = Config(api_host="product", api_user="u", api_password="p",
                        max_response_chars=1_000)
        return ToolService(config, index, VcfClient())

    def test_the_reply_lists_versions_per_instance_and_domain(self):
        out = asyncio.run(self._svc().query(request=self.Q))
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out["reply"], "\n".join([
            "VCF 인스턴스 1개, 도메인 1개의 현재 버전입니다.",
            "",
            "**ks-vcf** -- VCF 9.1.1.0.25713928",
            "",
            "| 도메인(Domain) | 유형(Type) | 상태(State) | vCenter | NSX | ESXi |",
            "|---|---|---|---|---|---|",
            "| ks-mgmt | MANAGEMENT | ACTIVE | 9.1.1.0.25712839 | 9.1.1.0.25691509 | 9.1.1-25714478 (4대) |",
            "",
            "VCF Automation 버전: 9.1"]))
        self.assertLessEqual(wire_len(out), 1_000)

    def test_the_fleet_above_the_instance_is_named(self):
        # Operations 관계: 플릿 -> 인스턴스 -> 관리·워크로드 도메인(2026-10-16 사용자).
        class FleetClient(VcfClient):
            PARENTS = {"inst1": [("u", "Universe", "Universe"), ("f1", "ks-fleet", "VCFWorld")]}
        svc = self._svc()
        svc.client = FleetClient()
        reply = asyncio.run(svc.query(request=self.Q))["reply"]
        self.assertTrue(reply.startswith("VCF 플릿(Fleet) ks-fleet: VCF 인스턴스 1개, 도메인 1개"), reply)
        self.assertIn("**ks-vcf** -- VCF 9.1.1.0.25713928 (플릿(Fleet) ks-fleet)", reply)

    def test_a_compatibility_question_gets_the_bom_comparison_first(self):
        # 2026-11-10 159: "우리 vcf 버전 호환성 안맞는거 있어?" 에 버전 표만 나가자 모델이 "별도의 호환성 오류나 경고는
        # 나타나지 않습니다" 라고 지어 썼다. 서버가 BOM(bom.py)과 대조한 결과를 첫 줄에 적는다 -- 픽스처는 9.1.1 BOM 빌드 그대로.
        for q in ("우리 vcf 버전 호환성 안맞는거 있어?", "VCF 구성 요소 호환성 확인해줘", "vcf interop 문제 있나"):
            with self.subTest(q=q):
                out = asyncio.run(self._svc().query(request=q))
                self.assertTrue(out.get("ok"), out)
                first, rest = out["reply"].split("\n", 1)
                self.assertTrue(first.startswith("VCF 9.1.1 BOM(Bill of Materials) 대조"), first)
                self.assertIn("ks-vcf 의 VCF·vCenter·NSX·ESXi 4/4개 모두 BOM 빌드", first)
                self.assertIn("판정 안 함(not checked)", first)          # 펌웨어·서드파티·Interop Matrix 개별 제한
                self.assertTrue(rest.startswith("VCF 인스턴스 1개, 도메인 1개의 현재 버전입니다."), rest)
                self.assertIn("add no verdict", out["note"])
                self.assertEqual(out["used"].get("compatibility"), "bom")
                self.assertEqual(set(out["used"]["bom"].values()), {"match"})
                self.assertLessEqual(wire_len(out), 1_000)
        # 호환 낱말이 없으면 그 줄도, used 표시도 없다. / Without the word: no such line, no marker.
        out = asyncio.run(self._svc().query(request=self.Q))
        self.assertNotIn("BOM", out["reply"]); self.assertNotIn("compatibility", out["used"])

    def test_a_build_from_another_release_and_one_outside_the_bom_are_named(self):
        # vCenter 는 9.1.0 BOM 빌드, NSX 는 어느 BOM 에도 없는 빌드(9.1.1.x 패치일 수 있음) -- 둘 다 "틀렸다" 가 아니라 그렇다고 적는다.
        class Drift(VcfClient):
            PROPS = dict(VcfClient.PROPS, dom1={**VcfClient.PROPS["dom1"], "configuration|VCVersion": "9.1.0.0.25370922",
                                                "configuration|NSXVersion": "9.1.1.0.25800001"})
        svc = self._svc()
        svc.client = Drift()
        out = asyncio.run(svc.query(request="우리 vcf 버전 호환성 안맞는거 있어?"))
        first = out["reply"].split("\n", 1)[0]
        # 상한 1,000 에선 긴 줄+표가 안 들어가 짧은 꼴이 나온다 -- 짧은 꼴도 어느 구성 요소가 왜 다른지는 말한다.
        self.assertIn("2/4개 일치, 다른 것 2", first)
        self.assertIn("ks-mgmt vCenter 9.1.0 BOM", first)
        self.assertIn("ks-mgmt NSX 표 밖", first)
        self.assertNotIn("모두 BOM 빌드", first)
        svc.config.max_response_chars = 2_800                  # 넉넉하면 긴 꼴 / with room, the long form
        first = asyncio.run(svc.query(request="우리 vcf 버전 호환성 안맞는거 있어?"))["reply"].split("\n", 1)[0]
        self.assertIn("ks-mgmt: vCenter 9.1.0.0.25370922 는 9.1.0 BOM 빌드(같은 계열 다른 유지보수 릴리스)", first)
        self.assertIn("ks-mgmt: NSX 9.1.1.0.25800001 는 BOM 표에 없음(9.1.1.x 패치 빌드일 수 있음)", first)
        self.assertEqual(out["used"]["bom"]["ks-vcf/ks-mgmt/vcenter"], "other_release")
        self.assertEqual(out["used"]["bom"]["ks-vcf/ks-mgmt/nsx"], "unknown")

    def test_nothing_read_is_not_judged_and_unread_is_counted_apart(self):
        # 관리자 QA #439 1번: 도메인을 못 읽으면(표가 - | -) "1/1개 모두 BOM 빌드 -- 검증한 조합" 이 나갔다 -- 159 사고와 같은 꼴.
        class NoDomains(VcfClient):
            KIDS = dict(VcfClient.KIDS, inst1=[])
        svc = self._svc()
        svc.client = NoDomains()
        out = asyncio.run(svc.query(request="우리 vcf 버전 호환성 안맞는거 있어?"))
        first = out["reply"].split("\n", 1)[0]
        self.assertIn("판정 못 함(not judged) -- 도메인의 vCenter·NSX·ESXi 빌드를 하나도 읽지 못함", first)
        self.assertNotIn("모두 BOM 빌드", first)
        self.assertNotIn("검증한 조합", first)
        # QA 4번: 호스트 0대는 "다른 것" 이 아니라 "읽지 못함" 으로 따로 센다 -- 3/3 모두가 되면 안 된다.
        class NoHosts(VcfClient):
            KIDS = dict(VcfClient.KIDS, cl1=[])
        svc = self._svc()
        svc.client = NoHosts()
        out = asyncio.run(svc.query(request="우리 vcf 버전 호환성 안맞는거 있어?"))
        first = out["reply"].split("\n", 1)[0]
        self.assertIn("3/4개 일치, 읽지 못함 1개(판정 밖, not read) -- ks-mgmt: ESXi 빌드 못 읽음(호스트 0대)", first)
        self.assertNotIn("모두 BOM 빌드", first)
        self.assertNotIn("다른 것", first)
        self.assertEqual(out["used"]["bom"]["ks-vcf/ks-mgmt/esx"], "unread")

    def test_the_bom_line_shrinks_with_the_cap(self):
        # 관리자 QA #439 2번: 상한 500·700 에서 973자 -- BOM 머리줄이 줄이는 단계 밖이었다.
        for cap in (700, 500):
            with self.subTest(cap=cap):
                svc = self._svc()
                svc.config.max_response_chars = cap
                out = asyncio.run(svc.query(request="우리 vcf 버전 호환성 안맞는거 있어?"))
                self.assertLessEqual(wire_len(out), cap, out)
                self.assertTrue(out["reply"].startswith("VCF 9.1.1 BOM 대조: 4/4개 모두 BOM 빌드"), out["reply"])

    def test_hardware_and_tools_compatibility_are_not_a_bom_answer(self):
        # 관리자 QA #439 3번: "vcf 하드웨어 호환성 확인", "VMware Tools 호환성 vcf" 에 "함께 검증한 조합" -- HCL·Interop Matrix 의 질문.
        for q in ("vcf 하드웨어 호환성 확인", "VMware Tools 호환성 vcf", "vcf 서버 펌웨어 호환성 괜찮아?"):
            with self.subTest(q=q):
                out = asyncio.run(self._svc().query(request=q))
                first = out["reply"].split("\n", 1)[0]
                self.assertTrue(first.startswith("하드웨어·펌웨어·드라이버·VMware Tools·게스트 OS 호환성은 BOM 밖"), first)
                self.assertIn("Broadcom Compatibility Guide(HCL)", first)
                self.assertNotIn("BOM 대조", out["reply"])
                self.assertNotIn("검증한 조합", out["reply"])
                self.assertEqual(out["used"].get("compatibility"), "not checked")

    def test_a_release_without_a_bom_table_falls_back_to_not_checked(self):
        class Old(VcfClient):
            PROPS = dict(VcfClient.PROPS, inst1={"configuration|VCF_Version": "9.0.1.0.24900000"})
        svc = self._svc()
        svc.client = Old()
        out = asyncio.run(svc.query(request="우리 vcf 버전 호환성 안맞는거 있어?"))
        first = out["reply"].split("\n", 1)[0]
        self.assertTrue(first.startswith("호환성(interoperability) 판정은 이 서버가 하지 않습니다(not checked, 이 릴리스의 BOM 표 없음)"), first)
        self.assertIn("Broadcom Interoperability Matrix", first)
        self.assertEqual(out["used"].get("compatibility"), "not checked")

    def test_a_vcf_overview_question_gets_the_versions(self):
        # 2026-10-16 랩: "VCF 현황정보 알려줘" 가 no route 였다(vCenter 단독 에이전트는 버전 표로 답함).
        for q in ("VCF 현황정보 알려줘.", "VCF 인프라 현황 정보 알려줘", "vcf 환경 개요", "SDDC 구성 요약해줘",
                  "VCF 인프라 현황 정보 요약해", "VMware 인프라 현황 알려줘", "VMware Cloud Foundation 현황"):
            with self.subTest(q=q):
                out = asyncio.run(self._svc().query(request=q))
                self.assertTrue(out.get("reply", "").startswith("VCF 인스턴스 1개, 도메인 1개"), out)
        svc = self._svc()
        for q in ("VCF 알림 현황", "이번 주 인프라 전체 이슈와 조치 현황", "VCF 인증서 현황", "VCF 용량 현황",
                  "VCF 백업 상태", "VCF 비밀번호 상태", "인프라 성능 요약", "vSAN 클러스터 상태 정보",
                  "VCF 호스트 상태", "가장 시급한 개선 사항",
                  # QA A1/A2: 제품 이름은 VCF 전체가 아니고, 상태(건강) 질문은 버전 표가 아니다.
                  "VCF Operations 에서 클러스터 정보 요약", "VCF Operations 에서 객체 상태 요약",
                  "VCF Operations 에서 리소스 풀 구성 정보", "인프라 클러스터 구성 요약", "NSX 인프라 구성 정보",
                  "VCF 라이센스 정보", "VCF 패치 정보", "VCF 9 의 새 기능 개요", "VCF 전체 상태 어때?",
                  "인프라 상태 괜찮아?", "SDDC Manager 상태", "SDDC Manager 서비스 상태 확인",
                  "VCF Operations 상태", "VCF 인프라 이번 주 상태 요약"):
            with self.subTest(q=q):
                self.assertFalse(svc._asks_vcf_overview(q))

    def test_a_plain_domain_listing_is_not_taken_over(self):
        svc = self._svc()
        low = "도메인 목록 보여줘"
        self.assertFalse(any(w in low for w in svc._VERSION_WORDS))


class TestUpgradePrecheckIsSentToItsOwner(unittest.TestCase):
    """2026-10-08: "업그레이드 Precheck 가 실패했는데 로그를 보고 원인을 알려줘" 가
    "업그레이드" 낱말로 문서 주제에 걸려 "vCenter MCP(문서 검색)" 로 안내됐다.
    Precheck 결과는 SDDC Manager, 로그는 Operations for Logs 에 있다."""

    def test_a_precheck_failure_names_sddc_manager_and_logs(self):
        topic = unsupported_topic("업그레이드 Precheck가 실패했는데 로그를 보고 원인을 알려줘")
        self.assertEqual(topic.key, "upgrade_precheck")
        reply = topic_result(topic)["suggested_reply"]
        self.assertIn("SDDC Manager", reply)
        self.assertIn("Operations for Logs", reply)
        self.assertNotIn("문서 검색", reply)

    def test_upgrade_how_to_is_still_a_documentation_question(self):
        self.assertEqual(unsupported_topic("9.1 로 업그레이드하는 순서가 어떻게 돼?").key,
                         "documentation")


class TestUnsureAnswersSayTheyCannotAnswer(unittest.TestCase):
    """확신 없이 아무 목록이나 내보내지 않는다(2026-10-08).

    "VCF 인스턴스와 도메인별 버전" 이 VM 목록으로(종류 낱말 "인스턴스"),
    "vSAN 클러스터별 사용률과 Resync" 가 클러스터 목록으로 나갔고, 검색 1등을
    그대로 고른 "백업 상태" 는 node status 를, "NTP 설정" 은 IAM 설정을 답했다."""

    def test_a_kind_list_does_not_answer_an_attribute_it_cannot_show(self):
        svc = topn_service([{"id": "v1", "name": "vm-a"}], {"values": []})
        for q, word in (("VM 스냅샷 오래된 거 있어?", "스냅샷"),
                        ("클러스터 DRS 설정 보여줘", "설정"),
                        ("호스트 펌웨어 버전 알려줘", "버전"),
                        ("VM 전원 상태 보여줘", "전원")):
            with self.subTest(q):
                out = asyncio.run(svc.query(request=q))
                self.assertEqual(out["error"], "no_match", out)
                self.assertIn(f"'{word}'", out["suggested_reply"])
                self.assertIn("답하는 방법을 모르는 질문", out["suggested_reply"])
                # 부정문은 gemma 가 뒤집어 옮겼다("결과가 없는 것이 아닙니다" -> "결과가 없습니다").
                self.assertNotIn("아닙니다", out["suggested_reply"])
        self.assertEqual(svc.client.urls, [])          # 아무것도 부르지 않았다

    def test_a_plain_list_still_lists(self):
        svc = topn_service([{"id": "d1", "name": "ds-a"}], {"values": []})
        out = asyncio.run(svc.query(request="데이터스토어 목록"))
        self.assertTrue(out.get("ok"), out)
        self.assertTrue(out["used"]["path"].endswith("/api/resources"), out["used"])

    def test_short_english_words_match_as_words(self):
        svc = service([])
        self.assertEqual(svc._asked_attribute("VM IP 주소 알려줘"), "ip")
        self.assertIsNone(svc._asked_attribute("equipment 목록"))

    def test_a_weak_search_match_is_not_used(self):
        svc = service([{"thing": "t-1", "name": "alpha"}])
        svc.config.min_search_score = 10 ** 9
        out = asyncio.run(svc.query(request="list things"))
        self.assertEqual(out["error"], "no_match")
        self.assertIn("(confident match): 0건", out["suggested_reply"])
        self.assertEqual(svc.client.sent, [])

    def test_a_twice_cut_list_still_states_the_real_total(self):
        # limit 15 로 자르고 크기로 또 줄이면 안내가 "15 중 N" 이었다(실제 99대).
        rows = [{"thing": f"t-{i}", "name": f"name-{i}", "note": "x" * 120}
                for i in range(99)]
        svc = service(rows)
        svc.config.max_response_chars = 1_000
        out = asyncio.run(svc.query(request="list things", limit=15))
        self.assertIn("of 99", json.dumps(out["data"]))
        self.assertNotIn("of 15 rows", json.dumps(out["data"]))
        self.assertLessEqual(wire_len(out), 1_000)

    def test_a_maintenance_question_is_not_a_host_list(self):
        svc = topn_service([{"id": "h1", "name": "esx08"}], {"values": []})
        out = asyncio.run(svc.query(
            request="호스트 1대를 유지보수 모드로 넣으면 데이터 이동량과 소요 시간은 어느 정도야?"))
        self.assertEqual(out["error"], "no_match", out)

    def test_a_named_lookup_is_not_held_back_by_the_score(self):
        svc = service([{"thing": "t-1", "name": "alpha"}])
        svc.config.min_search_score = 10 ** 9
        out = asyncio.run(svc.query(request="thing details", name="alpha"))
        self.assertNotEqual(out.get("error"), "no_match", out)


class TestTheCatalogMatchesQuestionWordsToOperationsNames(unittest.TestCase):
    """카탈로그 매칭 규칙(catalog.py). 이름은 실제 9.1.1 HostSystem 화면 이름."""

    ATTRS = [{"key": k, "name": n, "unit": "", "type": "prop"} for k, n in (
        ("hardware|biosInfo|biosVersion", "Hardware|BIOS Version"),
        ("summary|version", "Summary|Version"),
        ("hardware|vendorModel", "Hardware|Model"),
        ("cpu|cpuModel", "CPU|CPU Model"),
        ("config|ntp|servers", "Configuration|NTP Information|NTP Servers"),
        ("ntp|servers", "NTP Summary|NTP Server(s)"),
        ("config|security|dvfilter", "Configuration|Security|Dvfilter bind ip address"),
        ("net|ip", "Network|IP Address"),
        ("cpu|entitlement", "CPU|Capacity Demand Entitlement"))]

    def _pick(self, q):
        from product_mcp import catalog
        attrs = [a for a in self.ATTRS if catalog.usable(a, False)]
        vocab = frozenset().union(*(catalog.tokens(a["name"]) for a in attrs))
        return catalog.match(attrs, catalog.query_groups(q, vocab, ["호스트"])), \
            catalog.ranked(attrs, catalog.query_groups(q, vocab, ["호스트"]))

    def test_firmware_version_is_the_bios_version(self):
        (picked, _), _ = self._pick("호스트 펌웨어 버전 알려줘")
        self.assertEqual(picked[0]["name"], "Hardware|BIOS Version")

    def test_plain_version_is_the_general_one(self):
        (picked, _), _ = self._pick("호스트 버전")
        self.assertEqual(picked[0]["name"], "Summary|Version")

    def test_model_prefers_the_shorter_last_part(self):
        (picked, _), _ = self._pick("호스트 모델")
        self.assertEqual(picked[0]["name"], "Hardware|Model")

    def test_ntp_matches_whole_words_only(self):
        _, ranked = self._pick("호스트 NTP 서버")
        names = [a["name"] for a in ranked]
        self.assertEqual(len(names), 2)                       # Entitlement 는 아니다
        self.assertTrue(all("NTP" in n for n in names))

    def test_security_hardening_items_are_left_out_unless_asked(self):
        (picked, _), _ = self._pick("호스트 IP 주소")
        self.assertEqual(picked[0]["name"], "Network|IP Address")

    def test_a_list_question_asks_for_no_value(self):
        (picked, missing), _ = self._pick("호스트 목록")
        self.assertEqual((picked, missing), ([], ""))

    def test_an_unknown_word_is_reported_not_guessed(self):
        (picked, missing), _ = self._pick("호스트 스냅샷")
        self.assertEqual((picked, missing), ([], "스냅샷"))


CATALOG_SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://product"}], "paths": dict(
    DISCONNECT_SPEC["paths"], **{
        "/suite-api/api/adapterkinds/{adapterKindKey}/resourcekinds/{resourceKindKey}/statkeys": {"get": {
            "operationId": "getResourceTypeAttributesForAdapterType", "summary": "statkeys",
            "parameters": [{"name": "adapterKindKey", "in": "path", "required": True, "schema": {"type": "string"}},
                           {"name": "resourceKindKey", "in": "path", "required": True, "schema": {"type": "string"}}],
            "responses": {"200": {"description": "ok"}}}},
        "/suite-api/api/adapterkinds/{adapterKindKey}/resourcekinds/{resourceKindKey}/properties": {"get": {
            "operationId": "getResourceTypePropertiesForAdapterType", "summary": "properties",
            "parameters": [{"name": "adapterKindKey", "in": "path", "required": True, "schema": {"type": "string"}},
                           {"name": "resourceKindKey", "in": "path", "required": True, "schema": {"type": "string"}}],
            "responses": {"200": {"description": "ok"}}}},
        "/suite-api/api/resources/properties/latest/query": {"post": {
            "operationId": "queryLatestPropertiesOfResources", "summary": "latest properties",
            "responses": {"200": {"description": "ok"}}}},
    })}


class CatalogClient:
    """호스트 4대와 그 카탈로그(실제 이름 일부). NTP 는 앞 후보가 비고 뒤 후보에 값."""

    HOSTS = [{"id": f"h{i}", "name": f"esx{i:02d}.rainbow.lab", "kind": "HostSystem"} for i in range(8, 12)]
    PROPS = TestTheCatalogMatchesQuestionWordsToOperationsNames.ATTRS
    VALUES = {"hardware|biosInfo|biosVersion": "IHE110U-1.20", "ntp|servers": "192.168.201.250",
              "config|ntp|servers": ""}

    async def send(self, prepared):
        url, body = str(prepared.url), (prepared.body or {})
        if prepared.method == "GET":
            if url.endswith("/properties"):
                return 200, {"resourceTypeAttributes": [{"key": a["key"], "name": a["name"]}
                                                        for a in self.PROPS]}, {}
            if url.endswith("/statkeys"):
                return 200, {"resourceTypeAttributes": []}, {}
            return 200, {"resourceList": self.HOSTS}, {}
        return 200, {"values": [
            {"resourceId": h["id"], "property-contents": {"property-content": [
                {"statKey": k, "values": [self.VALUES[k]]} for k in body["propertyKeys"]
                if k in self.VALUES]}} for h in self.HOSTS]}, {}

    async def health(self):
        return {"reachable": True}


class TestTheCatalogAnswersWhatOperationsCollects(unittest.TestCase):
    """2026-10-08: 질문마다 경로를 짜는 대신, Operations 의 지표·속성 목록에서
    질문 낱말에 맞는 항목을 찾아 읽는다."""

    def _svc(self):
        index = ApiIndex()
        index.add_spec(CATALOG_SPEC, "product")
        config = Config(api_host="product", api_user="u", api_password="p",
                        max_response_chars=1_000)
        return ToolService(config, index, CatalogClient())

    def test_a_host_firmware_question_reads_the_bios_version(self):
        out = asyncio.run(self._svc().query(request="호스트 펌웨어 버전 알려줘"))
        self.assertTrue(out.get("ok"), out)
        self.assertIn("| esx08.rainbow.lab | IHE110U-1.20 |", out["reply"])
        self.assertIn("Operations 화면 이름: Hardware|BIOS Version", out["reply"])

    def test_an_empty_first_candidate_falls_to_the_next(self):
        out = asyncio.run(self._svc().query(request="호스트 NTP 서버 알려줘"))
        self.assertIn("192.168.201.250", out["reply"])
        self.assertIn("NTP Summary|NTP Server(s)", out["reply"])

    def test_no_value_anywhere_is_said_plainly(self):
        out = asyncio.run(self._svc().query(request="호스트 IP 주소 알려줘"))
        self.assertEqual(out["error"], "no_match")
        self.assertIn("수집값(collected values): 0건(no data)", out["suggested_reply"])

    def test_a_named_host_reads_only_that_host(self):
        out = asyncio.run(self._svc().query(request="esx08 BIOS 버전 알려줘", name="esx08"))
        self.assertIn("호스트 1개", out["reply"])
        self.assertNotIn("esx09", out["reply"])

    def test_a_list_question_still_lists(self):
        # 목록 질문은 카탈로그가 아니라 목록이다. #351(11-07) 부터 원시 JSON 대신 첫 줄 + 표로 나간다.
        # A list question is still the list, not the catalog; since #351 it is a head line and a table, not raw JSON.
        out = asyncio.run(self._svc().query(request="ESXi 호스트 목록"))
        self.assertTrue(out["reply"].startswith("호스트 4개 중 4개 표시"), out)
        self.assertIn("| esx08.rainbow.lab |", out["reply"])
        self.assertNotIn("Total Capacity", out["reply"])


class PasswordClient:
    """Fleet 비밀번호 관리 응답(실제 구성 일부). 비밀번호 값 필드는 원래 없다."""

    DAY = 86_400_000

    def __init__(self, statuses=("ACTIVE", "ACTIVE", "EXPIRING", None)):
        import time as _t
        now = int(_t.time() * 1000)
        self.accts = [{"accountType": "USER", "displayApplianceType": d, "applianceFqdn": f,
                       "userName": u, "status": s, "expiryDate": now + days * self.DAY,
                       "passwordAccountKey": f"k{i}"}
                      for i, ((d, f, u, days), s) in enumerate(zip(
                          (("NSX Manager", "ks-nsx9-mgr.rainbow.lab", "admin", 68),
                           ("vCenter", "ks-vcs9-mgmt.rainbow.lab", "root", 120),
                           ("ESX", "esx08.rainbow.lab", "root", 5),
                           ("SDDC Manager", "ks-sddc9-mgr.rainbow.lab", "vcf", 200)), statuses))]
        self.bodies = []

    async def send(self, prepared):
        self.bodies.append((str(prepared.url), prepared.body))
        return 200, {"vcfPasswordAccounts": self.accts,
                     "pageInfo": {"totalCount": len(self.accts)}}, {}

    async def health(self):
        return {"reachable": True}


class TestPasswordExpiryComesFromFleetPasswordManagement(unittest.TestCase):
    """2026-10-08: "패스워드 만료가 임박한 서비스 계정이 있어?" 가 사용자 목록
    API(점수 43)로 가다 "처리 못함" 이 됐고, gemma 는 그 문장의 부정을 뒤집어
    "결과가 없습니다" 로 옮겼다. Operations Fleet 비밀번호 관리가 상태와 만료일을 준다."""

    SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://product"}], "paths": {
        "/suite-api/api/fleet-management/password-management/accounts/query": {"post": {
            "operationId": "getVcfPasswordAccounts", "summary": "password accounts",
            "parameters": [{"name": "pageSize", "in": "query", "schema": {"type": "integer"}}],
            "responses": {"200": {"description": "ok"}}}}}}

    def _svc(self, client):
        index = ApiIndex()
        index.add_spec(self.SPEC, "product")
        config = Config(api_host="product", api_user="u", api_password="p",
                        max_response_chars=1_000)
        return ToolService(config, index, client)

    def test_counts_and_the_soonest_accounts_are_answered(self):
        out = asyncio.run(self._svc(PasswordClient()).query(
            request="패스워드 만료가 임박한 서비스 계정이 있어?"))
        self.assertTrue(out.get("ok"), out)
        reply = out["reply"]
        # 2026-10-12: "VCF 비밀번호 계정 27개" 를 gemma 가 "만료 임박 계정 27개" 로 옮겼다 --
        # 결론(EXPIRING n개)을 첫머리에, 한국어 + 괄호 영어로.
        self.assertTrue(reply.startswith("만료 임박 계정 1개, 만료된 계정 0개입니다."), reply[:80])
        # 전체 계정 수는 싣지 않는다(2026-10-20 항목 표 없앰) -- 27개를 "만료 임박 27개" 로 읽은 일도 있었다.
        self.assertNotIn("전체 계정(Accounts)", reply)
        # 표가 "만료 임박 목록" 으로 읽히지 않게 하는 문장은 첫 줄에 남는다.
        self.assertIn("표 내역(Table) 만료일이 가장 가까운 계정 4개 (상태와 무관)", reply.splitlines()[0])
        first = [l for l in reply.splitlines() if l.startswith("| 20")][0]
        self.assertIn("esx08.rainbow.lab", first)          # 가장 빨리 만료되는 것이 맨 위
        self.assertLessEqual(wire_len(out), 1_000)

    def test_no_password_value_is_requested_or_shown(self):
        client = PasswordClient()
        out = asyncio.run(self._svc(client).query(request="비밀번호 만료 상태 알려줘"))
        self.assertTrue(all(u.endswith("/accounts/query") for u, _ in client.bodies))
        self.assertNotIn("passwordAccountKey", out["reply"])

    def test_some_hours_left_is_not_zero_days(self):
        # #1074 QA P3-3: the count floors, and "0일" read as nothing left.
        import time as _t
        client = PasswordClient()
        client.accts[2]["expiryDate"] = int(_t.time() * 1000) + 3 * 3_600_000
        out = asyncio.run(self._svc(client).query(request="비밀번호 만료 임박 계정"))
        row = next(line for line in out["reply"].splitlines() if "esx08.rainbow.lab" in line)
        self.assertIn("| 1일 미만 |", row)
        self.assertNotIn("| 0일 |", out["reply"])
        # Operations already says EXPIRED while hours are left on the clock (158, B's review): not "1일 미만".
        client = PasswordClient(("ACTIVE", "ACTIVE", "EXPIRED", None))
        client.accts[2]["expiryDate"] = int(_t.time() * 1000) + 3 * 3_600_000
        out = asyncio.run(self._svc(client).query(request="비밀번호 만료 임박 계정"))
        row = next(line for line in out["reply"].splitlines() if "esx08.rainbow.lab" in line)
        self.assertIn("| 오늘 만료됨 |", row)
        self.assertIn("EXPIRED", row)
        # Just expired is not "1일 미만": the floor makes it -1, as before (#1075 review P3-2, a `<= 0` mutant lived).
        client = PasswordClient()
        client.accts[2]["expiryDate"] = int(_t.time() * 1000) - 3_600_000
        out = asyncio.run(self._svc(client).query(request="비밀번호 만료 임박 계정"))
        row = next(line for line in out["reply"].splitlines() if "esx08.rainbow.lab" in line)
        self.assertIn("| -1일 |", row)

    def test_an_account_without_expiry_is_not_the_soonest(self):
        # 실서버: expiryDate 0 이 1970-01-01, -20735일 로 맨 위에 나왔다.
        client = PasswordClient()
        client.accts[0]["expiryDate"] = 0
        out = asyncio.run(self._svc(client).query(request="비밀번호 만료 임박 계정"))
        self.assertNotIn("1970", out["reply"])
        # 만료일 없는 계정은 "가장 가까운 만료" 표 맨 위에 오지 않는다(개수 행은 2026-10-20 항목 표와 함께 뺌).
        self.assertNotIn("| 1970", out["reply"])

    def test_a_status_with_the_window_in_it_is_expiring_too(self):
        # 159, 12-15: Operations marks the account EXPIRING_30, and the first line said "만료 임박 계정 0개" above a
        # row with 4 days left.
        out = asyncio.run(self._svc(PasswordClient(("EXPIRED", "ACTIVE", "EXPIRING_30", "expiring_7"))).query(
            request="비밀번호 만료 임박 계정은?"))
        self.assertTrue(out["reply"].startswith("만료 임박 계정 2개, 만료된 계정 1개입니다."), out["reply"][:80])

    def test_asked_for_the_expired_ones_they_come_first_and_the_count_reads_any_case(self):
        # QA on #1087: P3-1 the first number is read as the answer; P3-2 "expired" was not counted; P3-3 the
        # no-expiry count was dropped when it equalled a count in the head (159: 4 and 4); P3-4 "비번".
        client = PasswordClient(("expired", "EXPIRED", "EXPIRING_30", "ACTIVE"))
        client.accts[1]["expiryDate"] = 0
        client.accts[3]["expiryDate"] = 0
        for q in ("만료된 비밀번호 보여줘", "비밀번호 만료된 계정 있어?", "비번 만료됐어?"):
            out = asyncio.run(self._svc(client).query(request=q))
            self.assertTrue(out["reply"].startswith("만료된 계정 2개, 만료 임박 계정 1개입니다."), (q, out["reply"][:80]))
            self.assertIn("만료일 미설정(No expiry date) 총 2개", out["reply"].splitlines()[0], q)
        out = asyncio.run(self._svc(client).query(request="비밀번호 만료 임박 계정은?"))
        self.assertTrue(out["reply"].startswith("만료 임박 계정 1개, 만료된 계정 2개입니다."), out["reply"][:80])
        # A's review: "비번" inside another word is no password, and an EXPIRED_30 would be counted as expired.
        for q in ("esx01 장비번호 알려줘", "호스트 설비번호 목록", "준비번호 확인"):
            self.assertFalse(ToolService._asks_password(q), q)
        self.assertTrue(ToolService._asks_password("비번 만료됐어?"))
        out = asyncio.run(self._svc(PasswordClient(("EXPIRED_30", "EXPIRED", "EXPIRING_30", "ACTIVE"))).query(
            request="비밀번호 만료 임박 계정은?"))
        self.assertTrue(out["reply"].startswith("만료 임박 계정 1개, 만료된 계정 2개입니다."), out["reply"][:80])

    def test_the_reply_states_zero_as_a_number(self):
        out = asyncio.run(self._svc(PasswordClient(("ACTIVE",) * 4)).query(
            request="패스워드 만료 임박 계정"))
        self.assertIn("만료 임박 계정 0개, 만료된 계정 0개입니다.", out["reply"])
        self.assertNotIn("없습니다", out["reply"])


class TestIdleVmsOverMonths(unittest.TestCase):
    """2026-10-08 "3개월 이상 CPU 사용률이 5% 미만인 유휴 VM을 찾아줘":
    ops_top_n 은 "3개월 이상" 을 못 읽어 기본 7일 평균으로 셌고(45개 중 3개만 표시),
    ops_query 는 카탈로그가 조건을 버리고 CPU MHz 현재값 표를 냈다."""

    Q = "3개월 이상 CPU 사용률이 5% 미만인 유휴 VM을 찾아줘"
    NOW = _kst_ms(10, 8, 11, 0)

    def test_periods_without_last_are_read(self):
        svc = service([])
        day = 86_400_000
        for text, days in (("3개월 이상 CPU 5% 미만", 90), ("2주간 메모리", 14),
                           ("30일 동안 CPU", 30), ("6달 내내", 180)):
            with self.subTest(text):
                s = svc._parse_time_range(text, now_ms=self.NOW)
                self.assertEqual(s[1] - s[0], days * day)

    def test_numbers_that_are_not_periods_stay_unread(self):
        svc = service([])
        for text in ("CPU 5% 미만인 VM", "상위 5개 VM", "Top 5 VM"):
            with self.subTest(text):
                self.assertIsNone(svc._parse_time_range(text, now_ms=self.NOW))

    def _rows(self):
        return [{"id": f"v{i}", "name": f"idle-vm-{i:02d}"} for i in range(30)]

    def test_ops_top_n_uses_the_three_months(self):
        svc = topn_service(self._rows(), _stat_values([(f"v{i}", [1.0, 2.0]) for i in range(30)]))
        svc.config.max_response_chars = 1_000
        out = asyncio.run(svc._topn_query(self.Q, "cpu|usage_average", "VirtualMachine",
                                          5, True, None))
        self.assertIn("지난 90일(last 90 days) 평균(avg)", out["note"])
        body = svc.client.bodies[0]
        self.assertEqual((body["end"] - body["begin"]) // 86_400_000, 90)
        self.assertEqual(out["matched"], 30)
        self.assertGreaterEqual(out["showing"], 6)          # 예전에는 3개
        self.assertNotIn("아님", out["note"])

    def test_a_short_history_is_stated_with_dates(self):
        # 실서버: 90일을 물었지만 데이터는 2026-09-18 부터 20일치였다.
        import time as _t
        now = int(_t.time() * 1000)
        # 묶음 시각은 구간 끝 -- 첫 점은 시작 하루 뒤에 찍힌다(1일 묶음).
        start = now - 20 * 86_400_000
        first = start + 86_400_000
        stats = {"values": [{"resourceId": f"v{i}", "stat-list": {"stat": [
            {"statKey": {"key": "cpu|usage_average"}, "data": [1.0, 2.0, 1.5],
             "timestamps": [first, start + 7 * 86_400_000, start + 14 * 86_400_000]}]}}
            for i in range(30)]}
        svc = topn_service(self._rows(), stats)
        out = asyncio.run(svc._topn_query(self.Q, "cpu|usage_average", "VirtualMachine",
                                          5, True, None))
        # 실제 기간이 첫머리에, 기준도 실제 일수로(90일 평균이라고 쓰지 않는다).
        self.assertTrue(out["note"].startswith("요청 기간(requested) 90일 중 실제 데이터(data) 20일치"), out["note"])
        # 괄호 속에 두면 gemma 가 빼먹었다 -- 따로 한 문장(2026-10-12 캡처 13번).
        self.assertIn("90일 전체 데이터가 있는 VM(full period): 0개.", out["note"])
        self.assertIn("데이터가 있는 20일(20 days with data) 평균(avg) 기준", out["note"])
        self.assertNotIn("지난 90일 평균", out["note"])
        self.assertEqual(set(out["data"][0]), {"이름", "평균", "단위"})   # 대상별 기간 열 없음

    def test_a_full_history_adds_no_coverage_line(self):
        import time as _t
        now = int(_t.time() * 1000)
        start = now - 90 * 86_400_000
        stats = {"values": [{"resourceId": "v0", "stat-list": {"stat": [
            {"statKey": {"key": "cpu|usage_average"}, "data": [1.0, 2.0],
             "timestamps": [start, now]}]}}]}
        svc = topn_service(self._rows()[:1], stats)
        out = asyncio.run(svc._topn_query(self.Q, "cpu|usage_average", "VirtualMachine",
                                          5, True, None))
        self.assertNotIn("데이터 범위", out["note"])

    def test_ops_query_takes_the_same_path(self):
        svc = topn_service(self._rows(), _stat_values([(f"v{i}", [1.0, 2.0]) for i in range(30)]))
        out = asyncio.run(svc.query(request=self.Q))
        self.assertEqual(out.get("matched"), 30, out)
        self.assertIn("5.0% 미만", out["reply"])

    def test_the_tool_answer_carries_period_and_coverage_in_its_first_line(self):
        # 2026-10-08 Playground: gemma 가 표만 옮기고 note(기간·20일치)를 버렸다.
        import time as _t
        now = int(_t.time() * 1000)
        # 묶음 시각은 구간 끝 -- 첫 점은 시작 하루 뒤에 찍힌다(1일 묶음).
        start = now - 20 * 86_400_000
        first = start + 86_400_000
        stats = {"values": [{"resourceId": f"v{i}", "stat-list": {"stat": [
            {"statKey": {"key": "cpu|usage_average"}, "data": [1.0, 2.0],
             "timestamps": [first, now]}]}}
            for i in range(30)]}
        svc = topn_service(self._rows(), stats)
        svc.config.max_response_chars = 1000            # 배포 값
        out = asyncio.run(svc._topn_query(self.Q, "cpu|usage_average", "VirtualMachine",
                                          5, True, None, as_reply=True))
        # 2026-10-13 에는 기간·데이터 범위를 항목/값 표로 옮겼다. 2026-10-20 사용자 요청으로 항목 표는 없앴고,
        # 데이터가 요청보다 짧다는 것(잘못 읽지 않게 할 것)만 첫 줄 끝에 붙는다. 비교 대상 수는 싣지 않는다.
        head, table = out["reply"].split("\n\n")
        self.assertTrue(head.startswith("VM CPU 사용률 평균(avg) 5.0% 미만 30개 중 "), head)
        self.assertIn(" 중 20일치 (", head)
        self.assertIn("full period VM 0개", head)
        self.assertNotIn("항목(Item)", out["reply"])
        self.assertNotIn("대상: VM 30개", out["reply"])
        self.assertTrue(table.startswith("| 이름(Name) | 평균(avg) | 단위(unit) |"), table)
        self.assertNotIn("data", out)
        self.assertLessEqual(wire_len(out), 1000)
        self.assertGreaterEqual(out["showing"], 5)


class TestCpuUsageFollowsTheKindOn911(unittest.TestCase):
    """9.1.1 에서 cpu|usage_average 는 "(DEP) Usage" 이고 클러스터에는 없다.
    호스트·클러스터는 Capacity Usage(값이 같다), VM 은 Capacity Usage 가 없어
    (DEP) Usage 그대로(2026-10-07 statkeys 조회로 확인)."""

    def setUp(self):
        self.svc = service([])

    def test_cpu_usage_means_capacity_usage(self):
        self.assertEqual(self.svc._detect_stat_key("esx09 CPU 사용률 추이"),
                         "cpu|capacity_usagepct_average")

    def test_a_vm_falls_back_to_the_only_key_it_has(self):
        self.assertEqual(self.svc._latency_key_for_kind(
            "cpu|capacity_usagepct_average", "VirtualMachine"), "cpu|usage_average")

    def test_a_host_or_cluster_moves_off_the_deprecated_key(self):
        for kind in ("HostSystem", "ClusterComputeResource"):
            with self.subTest(kind):
                self.assertEqual(self.svc._latency_key_for_kind("cpu|usage_average", kind),
                                 "cpu|capacity_usagepct_average")

    def test_the_new_key_is_a_percentage(self):
        from product_mcp.api_client import unit_of
        self.assertEqual(unit_of("cpu|capacity_usagepct_average"), "%")

    def test_a_vm_ranking_queries_the_vm_key(self):
        svc = topn_service([{"id": "v1", "name": "vm-a"}],
                           _stat_values([("v1", [5.0])]))
        asyncio.run(svc._topn_query("CPU 사용률 높은 VM", "cpu|capacity_usagepct_average",
                                    "VirtualMachine", 5, True, None))
        self.assertEqual(svc.client.bodies[0]["statKey"], ["cpu|usage_average"])


class TestTheHostOfEachVmIsAttachedWhenAsked(unittest.TestCase):
    """"CPU Ready 상위 10개 VM 과 해당 호스트" -- 호스트는 property 다.

    2026-09-11: 모델이 호스트 목록을 따로 불러 4대를 나열했을 뿐 VM 과의 대응은
    없었다. 서버가 상위 N 개의 id 로 properties/latest/query 를 한 번 더 불러
    `host` 열을 붙인다. 못 받으면 열을 안 붙인다."""

    RESOURCES = [{"id": "r1", "name": "vm-a"}, {"id": "r2", "name": "vm-b"}]
    STATS = _stat_values([("r1", [9.0]), ("r2", [4.0])])
    PROPS = {"values": [
        {"resourceId": "r1", "property-contents": {"property-content": [
            {"statKey": "summary|parentHost", "values": ["esx09.rainbow.lab"]}]}},
        {"resourceId": "r2", "property-contents": {"property-content": [
            {"statKey": "summary|parentHost", "values": ["esx08.rainbow.lab"]}]}},
    ]}

    def _run(self, request, props=None):
        svc = topn_service(self.RESOURCES, self.STATS, props)
        out = asyncio.run(svc._topn_query(
            request, "cpu|readyPct", "VirtualMachine", 5, True, None))
        return svc, out

    def test_asking_for_the_host_adds_a_host_column(self):
        svc, out = self._run("CPU Ready 값이 높은 상위 10개 VM과 해당 호스트", self.PROPS)
        self.assertEqual([(r["이름"], r["호스트"]) for r in out["data"]],
                         [("vm-a", "esx09.rainbow.lab"), ("vm-b", "esx08.rainbow.lab")])
        self.assertEqual(svc.client.bodies[-1]["propertyKeys"], ["summary|parentHost"])

    def test_not_asking_for_the_host_makes_no_extra_call(self):
        svc, out = self._run("CPU Ready 값이 높은 상위 10개 VM", self.PROPS)
        self.assertNotIn("호스트", out["data"][0])
        self.assertEqual(len(svc.client.bodies), 1)

    def test_a_missing_property_leaves_the_row_without_a_host(self):
        _, out = self._run("CPU Ready 상위 VM 과 호스트", {"values": []})
        self.assertNotIn("호스트", out["data"][0])


class TestReclaimTotalsAreSummedByTheServer(unittest.TestCase):
    """"5% 미만 idle VM 과 회수 가능한 리소스 총량" -- 합산은 서버 몫.

    2026-09-14: 33대가 나왔지만 총량은 없었다. 모델에게 더하라고 하면 잘린 행
    때문에 틀리므로, 조건에 맞는 VM 전부의 vCPU·메모리 설정값을 property 로
    받아 서버가 더한다."""

    RESOURCES = [{"id": "r1", "name": "idle-a"}, {"id": "r2", "name": "idle-b"},
                 {"id": "r3", "name": "busy"}]
    STATS = _stat_values([("r1", [1.0, 2.0]), ("r2", [3.0, 4.0]), ("r3", [60.0, 70.0])])
    PROPS = {"values": [
        {"resourceId": "r1", "property-contents": {"property-content": [
            {"statKey": "config|hardware|numCpu", "values": ["4"]},
            {"statKey": "config|hardware|memoryKB", "values": [str(8 * 1024 * 1024)]}]}},
        {"resourceId": "r2", "property-contents": {"property-content": [
            {"statKey": "config|hardware|numCpu", "values": ["2"]},
            {"statKey": "config|hardware|memoryKB", "values": [str(16 * 1024 * 1024)]}]}},
    ]}

    def test_the_totals_cover_every_matching_vm(self):
        svc = topn_service(self.RESOURCES, self.STATS, self.PROPS)
        out = asyncio.run(svc._topn_query(
            "지난 30일간 CPU 사용률 5% 미만인 유휴 VM 목록과 회수 가능한 리소스 총량",
            "cpu|usage_average", "VirtualMachine", 5, True, None))
        self.assertEqual(out["matched"], 2)
        self.assertEqual(out["totals"], {"vms": 2, "vcpu": 6, "memGB": 24.0, "sized": 2})
        self.assertEqual(out["data"][0]["vCPU"], 4)
        self.assertEqual(out["data"][0]["메모리(GB)"], 8.0)
        self.assertIn("vCPU 6개, 메모리 24.0 GB", out["note"])

    def test_without_the_reclaim_word_no_sizing_call_is_made(self):
        svc = topn_service(self.RESOURCES, self.STATS, self.PROPS)
        out = asyncio.run(svc._topn_query(
            "CPU 사용률 5% 미만인 VM", "cpu|usage_average", "VirtualMachine", 5, True, None))
        self.assertNotIn("totals", out)
        self.assertNotIn("vcpu", out["data"][0])


class TestReclaimAndRightsizingComeFromOperations(unittest.TestCase):
    """"회수 가능한 VM" / "사이즈 축소 권장 VM" 은 Operations 의 Optimize 판정을 그대로.

    2026-09-14 실환경: reclaim/resources?reason=IDLE 2대, rightsize/resources
    ?reason=OVERSIZED 38대. 서버가 따로 계산하면 UI 와 어긋나므로 이 API 를 쓴다.
    사용자가 "5% 미만" 처럼 조건을 직접 주면 그건 사용자 기준이라 임계값 필터로."""

    DC = [{"id": "dc1", "name": "Mgmt01-dc01"}]
    RECLAIM = {"pageInfo": {"totalCount": 2, "page": 0, "pageSize": 100},
               "reclaimRightsizeResources": [
                   {"id": "a", "name": "Valuepack-MCP", "reclaimableCpu": 4,
                    "reclaimableMemory": 2.2963, "reclaimableDiskSpace": 1.57, "duration": 33},
                   {"id": "b", "name": "vcf-offline-depot-91", "reclaimableCpu": 2,
                    "reclaimableMemory": 1.8944, "reclaimableDiskSpace": 628.65, "duration": 52}]}
    RIGHTSIZE = {"pageInfo": {"totalCount": 1, "page": 0, "pageSize": 100},
                 "reclaimRightsizeResources": [
                     {"id": "c", "name": "0.PAIS-BASTION", "allocatedMemory": 16,
                      "allocatedCpu": 8, "reclaimableCpu": 4, "reclaimableMemory": 8.0}]}

    def test_reclaimable_vms_come_from_the_reclaim_api(self):
        svc = topn_service(self.DC, {"values": []}, optimization=self.RECLAIM)
        out = asyncio.run(svc.query("회수 가능한 VM 목록과 총량 알려줘"))
        self.assertTrue(out.get("ok"), out)
        self.assertTrue(any("reclaim/resources" in u for u in svc.client.urls))
        self.assertEqual(out["used"]["reason"], "IDLE")
        self.assertEqual(out["totals"], {"vms": 2, "vcpu": 6, "memGB": 4.19, "diskGB": 630.22})
        self.assertIn("회수 합계(Reclaimable total) vCPU 6개, 메모리 4.19 GB, 디스크 630.22 GB", out["reply"])
        self.assertIn("| Valuepack-MCP | 4 | 2.3 | 1.57 | 33 |", out["reply"])

    def test_downsizing_candidates_come_from_the_rightsize_api(self):
        svc = topn_service(self.DC, {"values": []}, optimization=self.RIGHTSIZE)
        out = asyncio.run(svc.query(
            "최근 한 달 동안 리소스 사용률이 20% 미만으로 사이즈 축소가 권장되는 가상시스템 리스트"))
        self.assertTrue(out.get("ok"), out)
        self.assertTrue(any("rightsize/resources" in u for u in svc.client.urls))
        self.assertEqual(out["used"]["reason"], "OVERSIZED")
        # 권장 크기 = 현재 - 회수 가능량. 모델에게 빼기를 시키지 않는다.
        # 2026-10-12: "현재→권장" 을 gemma 가 "현재→회수" 로 옮겼다 -- 괄호 영어 + 회수량 열.
        self.assertIn("| 0.PAIS-BASTION | 8->4 | 16->8 | 4 / 8 |", out["reply"])
        self.assertIn("Current->Recommended(현재->권장)", out["reply"])

    def test_right_sizing_with_a_hyphen_and_over_allocation_are_rightsizing(self):
        # 2026-10-08 질문 14: "회수 가능한 자원량" 만 보고 Reclaim(유휴 0개)으로 갔다.
        svc = topn_service(self.DC, {"values": []}, optimization=self.RIGHTSIZE)
        q = "과다 할당된 VM의 Right-sizing 권고안과 회수 가능한 자원량은?"
        self.assertEqual(svc._detect_optimization(q), ("rightsize", "OVERSIZED"))
        out = asyncio.run(svc.query(q))
        self.assertIn("회수 합계(Reclaimable total) vCPU 4개, 메모리 8 GB", out["reply"])

    def test_a_user_given_threshold_is_not_sent_to_reclaim(self):
        svc = topn_service(self.DC, {"values": []})
        self.assertIsNone(svc._detect_optimization(
            "지난 30일간 CPU 사용률 5% 미만인 유휴(idle) VM 목록과 회수 가능한 리소스 총량"))
        self.assertEqual(svc._detect_optimization("회수 가능한 VM"), ("reclaim", "IDLE"))
        self.assertEqual(svc._detect_optimization("전원 꺼진 VM 회수"), ("reclaim", "POWERED_OFF"))
        self.assertEqual(svc._detect_optimization("오버사이즈 VM"), ("rightsize", "OVERSIZED"))


class TestItOffersWhatToAskNext(unittest.TestCase):
    """제안은 지어내지 않고, 자리가 모자라면 제 쪽이 물러난다."""

    RESOURCES = [{"id": "r1", "name": "ds-big"}, {"id": "r2", "name": "ds-small"}]
    STATS = _stat_values([("r1", [900.0]), ("r2", [150.0])])

    def _run(self, request):
        svc = topn_service(self.RESOURCES, self.STATS)
        return asyncio.run(svc._topn_query(request, "diskspace|used",
                                           "Datastore", 5, True, 1000))

    def test_a_current_value_answer_offers_the_trend(self):
        out = self._run("사용량이 가장 큰 데이터스토어")
        self.assertEqual(out["next"][0], "ds-big의 지난 24시간 디스크 사용량 추이는? (disk usage trend, last 24 hours)")

    def test_a_trend_answer_does_not_offer_the_trend_again(self):
        out = self._run("데이터스토어 사용량 추이")
        self.assertNotIn("데이터스토어 디스크 사용량 지난 7일 추이", " ".join(out.get("next", [])))

    def test_an_english_question_gets_no_korean_suggestions(self):
        out = self._run("top datastores by used space")
        self.assertNotIn("next", out)

    def test_the_offer_never_pushes_the_answer_over_the_cap(self):
        out = self._run("사용량이 가장 큰 데이터스토어")
        self.assertLessEqual(wire_len(out), 1000)

    def test_suggestions_end_in_nouns(self):
        # 2026-10-12: gemma 가 "… 보여줘" 를 "보려지즘" 으로 적었다. reply 끝에 붙이면
        # 그 줄을 빼먹었다 -- next 로 따로, 명사로 끝나는 문구로.
        svc = topn_service(self.RESOURCES, self.STATS)
        out = asyncio.run(svc.query(request="사용량이 가장 큰 데이터스토어 5개"))
        self.assertNotIn("이어서", out["reply"])
        # 1위 대상 이름을 넣은 구체적인 질문, 끝은 "~는?"(2026-10-12 "허접해 보인다").
        self.assertEqual(out["next"][0], "ds-big의 지난 24시간 디스크 사용량 추이는? (disk usage trend, last 24 hours)")
        self.assertFalse(any("보여줘" in q for q in out["next"]))
        # 한국어 질문 + 괄호 영어(gemma 가 한국어를 깨뜨려도 영어로 같은 답).
        self.assertTrue(all(re.search(r"는\? \(.+\)$", q) for q in out["next"]), out["next"])

    def test_at_most_three_and_all_korean(self):
        out = self._run("사용량이 가장 큰 데이터스토어")
        self.assertLessEqual(len(out["next"]), 3)
        for q in out["next"]:
            self.assertRegex(q, r"[가-힣]")


class TestDocumentationGoesToTheOtherServer(unittest.TestCase):
    """문서 질문에 리소스 목록 표를 그려 내놓으면 그럴듯해서 더 나쁘다."""

    DOCS = ("vCenter 업그레이드가 VM 하드웨어 업그레이드 단계에서 실패해",
            "9.1 로 업그레이드하는 순서가 어떻게 돼?",
            "인증서가 만료됐을 때 어떻게 교체해?",
            "KB 318352 해결 방법 알려줘",
            "오프라인 디포 설정 방법")
    OURS = ("데이터스토어 사용량 추이 보여줘", "데이터스토어 목록",
            "CPU 사용률 가장 높은 호스트 5개", "알림 보여줘",
            "지난 24시간 ESXi CPU 사용률 추이", "심각한 알림만 보여줘",
            "esx09 CPU 사용률 추이", "관리 도메인 종료 순서")

    def test_a_document_question_is_declined(self):
        for question in self.DOCS:
            with self.subTest(question):
                self.assertIsNotNone(unsupported_topic(question))

    def test_our_own_questions_still_pass(self):
        for question in self.OURS:
            with self.subTest(question):
                self.assertIsNone(unsupported_topic(question))

    def test_the_decline_names_where_to_go(self):
        topic = unsupported_topic("KB 318352 해결 방법 알려줘")
        self.assertIn("vCenter", topic.owner)


class TestTheDocumentationGateLeavesOurQuestionsAlone(unittest.TestCase):
    """"요약해"·"왜 그래" 는 문서 낱말이 아니다 -- 알림 요약과 진단 질문이 막혔다."""

    OURS = ("어제 오후 6시부터 오늘 오전 8시까지 심각도 높은 경고 요약해서 보여줘",
            "vm01 CPU 가 왜 그래?",
            "지난 7일간 가장 많이 반복 발생한 알람 Top 5 요약")
    DOCS = ("vCenter 업그레이드가 VM 하드웨어 업그레이드 단계에서 실패해",
            "9.1 로 업그레이드하는 순서가 어떻게 돼?")

    def test_alert_summaries_and_why_questions_pass(self):
        for q in self.OURS:
            self.assertIsNone(unsupported_topic(q), q)

    def test_document_questions_are_still_gated(self):
        for q in self.DOCS:
            self.assertIsNotNone(unsupported_topic(q), q)


class TestCalendarPeriods(unittest.TestCase):
    """2026-10-08 시간 표현 점검: "지난주·지난달·작년·10/7·지난 30분" 을 못 읽어
    기본 기간(현재값·24시간·7일)으로 조용히 답했다. 기준: 10-08(목) 11:30 KST."""

    NOW = _kst_ms(10, 8, 11, 30)

    def span(self, text):
        return service([])._parse_time_range(text, now_ms=self.NOW)

    def test_last_week_is_the_calendar_week(self):
        # 관리자 결정 2026-12-22: 달력 주(월요일 0시부터). 2026-10-20 의 "둘 다 지난 7일" 을 대체한다.
        self.assertEqual(self.span("지난주 CPU 상위 5개 VM"), (_kst_ms(9, 28, 0, 0), _kst_ms(10, 5, 0, 0)))
        self.assertEqual(self.span("저번 주 알림"), (_kst_ms(9, 28, 0, 0), _kst_ms(10, 5, 0, 0)))
        self.assertEqual(self.span("이번 주 알림"), (_kst_ms(10, 5, 0, 0), self.NOW))
        # "지난 7일" 은 그대로 지금부터 7일 전
        self.assertEqual(self.span("지난 7일")[0], self.NOW - 7 * 86_400_000)

    def test_last_month_is_the_calendar_month(self):
        self.assertEqual(self.span("지난달 메모리 사용률"),
                         (_kst_ms(9, 1, 0, 0), _kst_ms(10, 1, 0, 0)))
        self.assertEqual(self.span("9월 메모리"), (_kst_ms(9, 1, 0, 0), _kst_ms(10, 1, 0, 0)))
        self.assertEqual(self.span("이번 달"), (_kst_ms(10, 1, 0, 0), self.NOW))
        # "지난 한 달" 은 30일
        self.assertEqual(self.span("지난 한 달")[0], self.NOW - 30 * 86_400_000)

    def test_years_and_weekdays(self):
        self.assertEqual(self.span("올해")[0], _kst_ms(1, 1, 0, 0))
        self.assertEqual(self.span("지난 금요일"), (_kst_ms(10, 2, 0, 0), _kst_ms(10, 3, 0, 0)))
        self.assertEqual(self.span("지난주 수요일"), (_kst_ms(9, 30, 0, 0), _kst_ms(10, 1, 0, 0)))

    def test_date_formats_and_hours_on_a_date(self):
        self.assertEqual(self.span("10/7 알림"), (_kst_ms(10, 7, 0, 0), _kst_ms(10, 8, 0, 0)))
        self.assertEqual(self.span("2026-10-01부터 2026-10-07까지"),
                         (_kst_ms(10, 1, 0, 0), _kst_ms(10, 8, 0, 0)))
        self.assertEqual(self.span("9월 21일 오후 1시부터 3시까지"),
                         (_kst_ms(9, 21, 13, 0), _kst_ms(9, 21, 15, 0)))
        self.assertEqual(self.span("오전 9시부터 오후 6시까지"),
                         (_kst_ms(10, 8, 9, 0), self.NOW))     # 아직 안 온 끝은 지금까지

    def test_minutes(self):
        self.assertEqual(self.span("지난 30분")[0], self.NOW - 30 * 60_000)
        self.assertEqual(self.span("15분 전")[0], self.NOW - 15 * 60_000)

    def test_an_unread_period_is_refused_not_defaulted(self):
        svc = service([])
        for q in ("새벽에 발생한 알림", "주말 CPU 상위 5개 VM", "3일 전 알림"):
            with self.subTest(q):
                out = asyncio.run(svc.query(request=q))
                self.assertEqual(out.get("error"), "no_match")
                self.assertNotIn("않", out["suggested_reply"])

    def test_vague_words_keep_their_default(self):
        svc = service([])
        for q in ("최근 알림", "요즘 CPU 높은 VM", "CPU 10.5% 이상 VM"):
            with self.subTest(q):
                self.assertIsNone(svc._unread_time(q))


class TestTheLargestVgpuAllocationIsBold(unittest.TestCase):
    """159 11-05 (관리자): vGPU VM 네 줄이 같은 모양이라 어느 것이 큰 할당인지 눈으로 세어야 했다.

    고객 장표도 그 줄만 굵다. 색은 쓰지 않는다 -- 굵기는 Open WebUI 와 PPT 양쪽에서 같게 보인다.
    """

    def rows(self, *sizes):
        return [{"호스트(Host)": "esx08.rainbow.lab", "VM": f"vm{i}",
                 "vGPU 프로파일(Profile)": f"nvidia_l40s-{s}c", "프로파일 메모리(Profile GB)": str(s)}
                for i, s in enumerate(sizes)]

    def test_the_biggest_row_is_bold_and_the_others_are_not(self):
        got = ToolService.bold_largest_vgpu(self.rows(6, 4, 24, 4))
        self.assertEqual([r["VM"] for r in got], ["vm0", "vm1", "**vm2**", "vm3"])
        self.assertEqual(got[2]["프로파일 메모리(Profile GB)"], "**24**")
        self.assertEqual(got[2]["vGPU 프로파일(Profile)"], "**nvidia_l40s-24c**")
        self.assertEqual(got[0]["프로파일 메모리(Profile GB)"], "6")      # 나머지는 그대로
        self.assertEqual(got[2]["호스트(Host)"], "esx08.rainbow.lab")     # 호스트 열은 굵히지 않는다

    def test_a_tie_bolds_every_row_at_the_maximum(self):
        """하나만 고르면 "최대" 가 거짓이 된다(규칙 1)."""
        got = ToolService.bold_largest_vgpu(self.rows(24, 4, 24))
        self.assertEqual([r["VM"] for r in got], ["**vm0**", "vm1", "**vm2**"])

    def test_rows_that_are_all_the_same_size_are_left_alone(self):
        """모든 줄이 굵으면 강조가 아니다."""
        got = ToolService.bold_largest_vgpu(self.rows(4, 4, 4))
        self.assertEqual([r["VM"] for r in got], ["vm0", "vm1", "vm2"])

    def test_a_size_that_cannot_be_read_does_not_compete_and_does_not_break_it(self):
        """프로파일 메모리를 못 읽으면 "-" 가 온다 -- 그것을 0 으로 치면 "최소" 가 되고, 최대로
        치면 거짓이 된다. 겨루지 않는다."""
        rows = self.rows(6, 24)
        rows.append({"호스트(Host)": "esx08.rainbow.lab", "VM": "vm2",
                     "vGPU 프로파일(Profile)": "-", "프로파일 메모리(Profile GB)": "-"})
        got = ToolService.bold_largest_vgpu(rows)
        self.assertEqual([r["VM"] for r in got], ["vm0", "**vm1**", "vm2"])
        self.assertEqual(ToolService.bold_largest_vgpu([]), [])
        only_unknown = [{"호스트(Host)": "h", "VM": "v", "vGPU 프로파일(Profile)": "-",
                         "프로파일 메모리(Profile GB)": "-"}]
        self.assertEqual(ToolService.bold_largest_vgpu(only_unknown)[0]["VM"], "v")


class TestGpuProfileQuestion(unittest.TestCase):
    """2026-10-08 질문 15 "GPU 호스트별 vGPU 프로파일 할당 현황": ops_query 는 카탈로그가
    "vGPU 를 쓰는 VM 수" 한 열만, ops_top_n 은 no_metric 을 냈다."""

    def test_gpu_allocation_questions_are_recognised(self):
        svc = service([])
        for q in ("GPU 호스트별 vGPU 프로파일 할당 현황을 보여줘", "vGPU profile allocation",
                  "GPU 할당 현황"):
            with self.subTest(q):
                self.assertTrue(svc._asks_about_gpu(q))
        for q in ("GPU 온도", "호스트 CPU 사용률 현황"):
            with self.subTest(q):
                self.assertFalse(svc._asks_about_gpu(q))

    def test_gpus_in_use_and_plain_gpu_lists_are_the_allocation_table(self):
        # 2026-10-15 랩: "현재 사용중인 gpu 보여줘" 가 no_match(confident match 0건).
        svc = service([])
        for q in ("현재 사용중인 gpu 보여줘", "GPU 목록", "어떤 GPU 쓰고 있어?", "GPU 정보 알려줘"):
            with self.subTest(q):
                self.assertIsNone(svc._gpu_ops_mode(q))
                self.assertTrue(svc._asks_about_gpu(q))
        # 지표·순위·알림 질문은 각자 경로로 남는다.
        for q in ("GPU 사용량(utilization)이 가장 높은 VM은 뭐야?", "GPU 알림 보여줘",
                  "GPU 관련 알람이나 이슈가 있어?", "GPU 온도 보여줘", "GPU 사용률 보여줘"):
            with self.subTest(q):
                self.assertFalse(svc._asks_about_gpu(q))
        self.assertEqual(svc._gpu_ops_mode("GPU 가용 용량(capacity) 예측해줘"), "capacity")
        self.assertEqual(svc._gpu_ops_mode("GPU 용량"), "capacity")
        # QA 2026-10-15: 장애·문제 질문, 대상을 쓴 질문은 장비 목록 표가 답이 아니다.
        for q in ("GPU 장애 있어?", "GPU 에러 목록", "GPU 문제 있어?", "GPU 상태 괜찮아?",
                  "esx08 GPU 목록", "rainbow 클러스터 GPU 목록"):
            with self.subTest(q):
                self.assertFalse(svc._asks_about_gpu(q))
        for q in ("L40S 몇 장", "H100 있어?", "GPU status", "GPU 달린 서버", "GPU 2장 이상 장착된 호스트"):
            with self.subTest(q):
                self.assertTrue(svc._asks_about_gpu(svc.gpu_alias(q)))
        for q in ("GPU 다운된 거 있어?", "GPU 인식 안 돼", "NVIDIA 드라이버 버전 정보"):
            with self.subTest(q):
                self.assertFalse(svc._asks_about_gpu(svc.gpu_alias(q)))
        # 모델 이름만 쓴 사용률 순위가 CPU 사용률 순위로 나갔다(QA 2026-10-15).
        self.assertEqual(svc.gpu_alias("h200 사용률 가장 높은 호스트"), "GPU 사용률 가장 높은 호스트")
        self.assertEqual(svc.gpu_alias("h200의 사용률 가장 높은 호스트"), "GPU 사용률 가장 높은 호스트")
        self.assertEqual(svc.gpu_alias("GPU의 사용률 보여줘"), "GPU 사용률 보여줘")
        for q in ("H100이 있어?", "A100은 몇 장이야?", "L40S가 몇 장", "8xH100 호스트", "H100s 있어?"):
            with self.subTest(q):
                self.assertTrue(svc.gpu_alias(q).startswith("GPU"))
        self.assertEqual(svc.gpu_alias("L40S-48Q 프로파일 쓰는 VM"), "L40S-48Q 프로파일 쓰는 VM")
        # 다른 뜻의 L4/T4, 이름에 붙은 토큰, 알림·장애 문장은 바꾸지 않는다.
        for q in ("NSX L4 LB 상태", "T4 인스턴스 목록", "esx-t4 CPU 사용률", "esx01.l4.lab",
                  "l40s.lab", "NVIDIA 알림", "H100 장애 있어?"):
            with self.subTest(q):
                self.assertEqual(svc.gpu_alias(q), q)

    def test_gpu_memory_is_not_answered_with_host_ram(self):
        # 2026-10-12: "GPU 메모리 사용률이 가장 높은 호스트는?" 가 호스트 RAM 순위로 나갔다.
        self.assertTrue(service([])._asks_about_gpu("GPU 메모리 사용률이 가장 높은 호스트는?"))

    def test_alert_topic_words_become_a_name_filter(self):
        # 2026-10-12: "GPU 관련 알림" 이 GPU 와 관계없는 NTP 알림 목록으로 나갔다.
        svc = service([])
        self.assertEqual(svc._alert_name_filter("지난 24시간 GPU 관련 알림"), (("gpu",),))
        self.assertEqual(svc._alert_name_filter("esx08 GPU 온도 알림 있어?"),
                         (("gpu",), ("temperature",)))
        self.assertEqual(svc._alert_name_filter("지난 24시간 심각도 높은 알림"), ())


class TestBackupQuestion(unittest.TestCase):
    """2026-10-08 질문 16 "관리 컴포넌트(vCenter, NSX Manager, VCF Operations)의 마지막 백업
    성공 시각": "nsx" 낱말 때문에 주제 게이트가 "NSX / VCF Automation 소관" 으로 막았다."""

    def test_read_only_nsx_questions_pass_the_gate(self):
        for q in ("관리 컴포넌트(vCenter, NSX Manager, VCF Operations)의 마지막 백업 성공 시각은?",
                  "NSX Manager 버전"):
            with self.subTest(q):
                self.assertIsNone(unsupported_topic(q))
        self.assertIsNotNone(unsupported_topic("NSX 세그먼트 만들어줘"))


class TestBackupNarrowedToTheComponentAsked(unittest.TestCase):
    """2026-10-16 랩 대화 4·5턴: "vcenter 백업 상태", "NSX Manager의 백업 상태도 확인해줘" 가 앞 턴과
    같은 세 구성요소 표를 받았다."""

    ROWS = [{"구성요소": c, "마지막 백업(KST)": "-"} for c in ("NSX Manager", "vCenter", "VCF Operations")]

    def pick(self, q):
        rows, narrowed = ToolService._backup_rows_asked(q, list(self.ROWS))
        return [r["구성요소"] for r in rows], narrowed

    def test_the_named_component_only(self):
        self.assertEqual(self.pick("vcenter 백업 상태"), (["vCenter"], True))
        self.assertEqual(self.pick("NSX Manager의 백업 상태도 확인해줘"), (["NSX Manager"], True))
        self.assertEqual(self.pick("VCF Operations 에서 NSX 백업 시각"), (["NSX Manager"], True))

    def test_all_or_none_named_keeps_the_table(self):
        self.assertEqual(self.pick("관리 컴포넌트 마지막 백업 시각은?")[1], False)
        self.assertEqual(self.pick("관리 컴포넌트(vCenter, NSX Manager, VCF Operations)의 마지막 백업 성공 시각은?")[1],
                         False)


class TestIssueSummaryQuestion(unittest.TestCase):
    """2026-10-08 질문 17 "이번 주 인프라 전체 이슈와 조치 현황을 요약해줘": '이슈' 를 알림으로
    못 읽어 처리 못함, '알림' 으로 물어도 86건 중 2행 목록이었다."""

    def test_issues_are_alerts(self):
        svc = service([])
        body = svc._detect_alert_query("이번 주 인프라 전체 이슈와 조치 현황을 요약해줘.")
        self.assertIsNotNone(body)
        self.assertFalse(body["activeOnly"])            # 기간이 있으면 해소된 것까지
        self.assertIn("startTimeRange", body)
        self.assertTrue(any(w in "이슈와 조치 현황을 요약해줘" for w in svc._SUMMARY_WORDS))


class TestPeriodComparisonQuestion(unittest.TestCase):
    """2026-10-08 질문 18 "지난달 대비 용량, 성능, 장애 추이를 비교해줘": "장애" 낱말로
    지난달 알림 목록(197건 중 2행)이 나갔고, ops_top_n 은 no_metric."""

    def test_comparison_questions_are_recognised(self):
        svc = service([])
        self.assertTrue(svc._asks_to_compare("지난달 대비 용량, 성능, 장애 추이를 비교해줘."))
        self.assertTrue(svc._asks_to_compare("지난주와 이번 주 비교"))
        # 종류를 말하면 기존 순위·추이 경로, 기간이 없으면 비교가 아니다.
        self.assertFalse(svc._asks_to_compare("지난달 대비 CPU 많이 늘어난 VM"))
        self.assertFalse(svc._asks_to_compare("두 클러스터 비교"))


class TestPriorityQuestion(unittest.TestCase):
    """2026-10-08 질문 19 "가장 시급한 개선 항목 3가지": 검색 점수 53 으로 처리 못함."""

    def test_priority_questions_are_recognised(self):
        svc = service([])
        for q in ("지금 우리 VCF 환경에서 가장 시급한 개선 항목 3가지는?",
                  "우선순위 높은 조치 항목", "먼저 해야 할 일 5개"):
            with self.subTest(q):
                self.assertTrue(any(w in q.lower() for w in svc._PRIORITY_WORDS))


class TestRunwayQuestion(unittest.TestCase):
    """2026-10-12 "현재 증가 추세라면 Prod 클러스터 메모리는 언제 부족해져?": "증가" 로 7일
    변화량 순위가 나갔고, ops_get_metric 은 "Prod" 를 라이선스 객체로 잡아 빈 값을 냈다."""

    def test_runway_questions_are_recognised(self):
        svc = service([])
        self.assertTrue(svc._asks_for_runway("현재 증가 추세라면 Prod 클러스터 메모리는 언제 부족해져?"))
        self.assertTrue(svc._asks_for_runway("CPU 용량 며칠 남았어?"))
        self.assertFalse(svc._asks_for_runway("데이터스토어 언제 꽉 차?"))   # 기존 지표 경로
        self.assertFalse(svc._asks_for_runway("메모리 가장 많이 증가한 호스트"))


class HeadroomClient:
    """클러스터 목록과, 물은 statKey 마다 다른 최근값. 랩처럼 옛 CPU·메모리 키에는 값이 없다."""

    VALUES = {"OnlineCapacityAnalytics|cpu|demand|capacityRemaining": 41_500.0,       # MHz
              "OnlineCapacityAnalytics|mem|demand|capacityRemaining": 268_435_456.0,  # KB = 256 GB
              "OnlineCapacityAnalytics|diskspace|total|capacityRemaining": 55_202.2,  # GB
              "OnlineCapacityAnalytics|cpu|demand|timeRemaining": 33.0,
              "OnlineCapacityAnalytics|mem|demand|timeRemaining": 13.0,
              "OnlineCapacityAnalytics|capacityRemainingPercentage": 21.5}

    def __init__(self):
        self.keys = []

    async def send(self, prepared):
        if prepared.method == "GET":
            return 200, {"resourceList": [
                {"identifier": "c1", "resourceKey": {"name": "ks-mgmt-cl01",
                                                      "resourceKindKey": "ClusterComputeResource"}},
                {"identifier": "c2", "resourceKey": {"name": "ks-wld-cl01",
                                                      "resourceKindKey": "ClusterComputeResource"}}]}, {}
        body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else prepared.body
        key = body["statKey"][0]
        self.keys.append(key)
        if key not in self.VALUES:
            return 200, {"values": []}, {}
        return 200, {"values": [{"resourceId": rid, "stat-list": {"stat": [
            {"statKey": {"key": key}, "data": [self.VALUES[key]]}]}} for rid in body["resourceId"]]}, {}

    async def health(self):
        return {"reachable": True}


class TestClusterHeadroom(unittest.TestCase):
    """2026-10-19 BVX-Agent "ks-mgmt-cl01 클러스터의 남은 용량(CPU·메모리·스토리지)은?": 스토리지만
    나오고 CPU·메모리는 "데이터 없음" -- 옛 키(…|cpu|capacityRemaining)로 물었다."""

    def _svc(self):
        index = ApiIndex()
        with open(os.path.join(os.path.dirname(__file__), "..", "specs", "vcf-ops.json"), encoding="utf-8") as fh:
            index.add_spec(json.load(fh), "vcf-ops")
        config = Config(api_host="product", api_user="u", api_password="p", max_response_chars=2_800)
        return ToolService(config, index, HeadroomClient())

    def test_one_call_answers_cpu_memory_and_storage_from_the_demand_keys(self):
        svc = self._svc()
        out = asyncio.run(svc.query("ks-mgmt-cl01 클러스터의 남은 용량(CPU·메모리·스토리지)은?"))
        reply = out["reply"]
        self.assertIn("ks-mgmt-cl01 남은 용량: CPU 41.5 GHz, 메모리(Memory) 256.0 GB, 스토리지(Storage) 55,202.2 GB",
                      reply)
        self.assertIn("13일", reply)
        self.assertIn("21.5%", reply)
        self.assertNotIn("ks-wld-cl01", reply)
        self.assertIn("OnlineCapacityAnalytics|cpu|demand|capacityRemaining", out["used"]["statKeys"])
        self.assertLessEqual(wire_len(out), 2_800)

    def test_a_resource_with_no_value_names_the_keys_asked(self):
        svc = self._svc()
        HeadroomClient.VALUES = dict(HeadroomClient.VALUES)
        saved = HeadroomClient.VALUES.pop("OnlineCapacityAnalytics|cpu|demand|capacityRemaining")
        try:
            out = asyncio.run(svc.query("ks-mgmt-cl01 클러스터 여유 용량"))
        finally:
            HeadroomClient.VALUES["OnlineCapacityAnalytics|cpu|demand|capacityRemaining"] = saved
        self.assertIn("값 없음(no value for)", out["reply"])
        self.assertIn("값 없음(no value for) CPU", out["reply"])

    def test_datastore_and_certificate_questions_keep_their_paths(self):
        svc = self._svc()
        self.assertFalse(svc._asks_for_headroom("데이터스토어 남은 용량"))
        self.assertFalse(svc._asks_for_headroom("인증서 얼마나 남았어"))
        self.assertTrue(svc._asks_for_headroom("클러스터 잔여 용량 알려줘"))
        # 클러스터가 아닌 이름은 지표 경로로 돌아간다.
        self.assertIsNone(asyncio.run(svc._headroom_query("남은 용량", "vsanDatastore", None)))


class TestTimeWordsAreRead(unittest.TestCase):
    """2026-10-19 사용자: 질문 속 조건("시간대", "지난 3개월 추세로 보면")을 더 읽어야 한다. 분기·반기,
    낱말로 쓴 수("석 달", "반년", "이틀"), "어제 밤", 끝 시각만 있는 "2시부터 4시" 가 기간 없음이었다."""

    NOW = int(datetime.datetime(2026, 10, 19, 19, 30,
                                tzinfo=datetime.timezone(datetime.timedelta(hours=9))).timestamp() * 1000)

    def span(self, q):
        svc = service([])
        r = svc._parse_time_range(q, self.NOW)
        kst = datetime.timezone(datetime.timedelta(hours=9))
        return r and tuple(datetime.datetime.fromtimestamp(x / 1000, kst).strftime("%Y-%m-%d %H:%M") for x in r)

    def test_quarters_and_halves(self):
        self.assertEqual(self.span("지난 분기 데이터스토어 사용량"), ("2026-07-01 00:00", "2026-10-01 00:00"))
        self.assertEqual(self.span("이번 분기 알림"), ("2026-10-01 00:00", "2026-10-19 19:30"))
        self.assertEqual(self.span("2025년 3분기"), ("2025-07-01 00:00", "2025-10-01 00:00"))
        self.assertEqual(self.span("상반기 알림 건수"), ("2026-01-01 00:00", "2026-07-01 00:00"))
        self.assertEqual(self.span("작년 하반기"), ("2025-07-01 00:00", "2026-01-01 00:00"))

    def test_numbers_written_as_words(self):
        self.assertEqual(self.span("석 달 동안 메모리 추이")[0], "2026-07-21 19:30")
        self.assertEqual(self.span("두 달간")[0], "2026-08-20 19:30")
        self.assertEqual(self.span("최근 반년")[0], "2026-04-22 19:30")
        self.assertEqual(self.span("이틀간")[0], "2026-10-17 19:30")
        self.assertEqual(self.span("1주일")[0], "2026-10-12 19:30")

    def test_evening_words_and_an_end_hour_without_a_date(self):
        self.assertEqual(self.span("어제 밤"), ("2026-10-18 18:00", "2026-10-19 09:00"))
        self.assertEqual(self.span("어제 저녁"), ("2026-10-18 18:00", "2026-10-19 00:00"))
        self.assertEqual(self.span("오후 2시부터 4시 사이 esx08 CPU"), ("2026-10-19 14:00", "2026-10-19 16:00"))
        self.assertEqual(self.span("14시~16시 esx08 CPU"), ("2026-10-19 14:00", "2026-10-19 16:00"))

    def test_time_of_day_words_are_a_filter_not_a_period(self):
        svc = service([])
        m = svc._time_mask("평일 업무 시간 esx08 CPU 사용률")
        self.assertEqual((sorted(m[1]), sorted(m[2])), (list(range(9, 18)), [0, 1, 2, 3, 4]))
        m = svc._time_mask("지난 7일 매일 14시~16시 esx08 CPU")
        self.assertEqual(sorted(m[1]), [14, 15])
        self.assertIsNotNone(svc._parse_time_range(m[3], self.NOW))
        self.assertIsNone(svc._time_mask("오후 2시부터 4시까지 esx08 CPU"))   # 오늘의 그 시각(기간)
        self.assertIsNone(svc._time_mask("오늘 새벽 2시부터 CPU"))
        # 시간대를 거르지 않는 경로(목록·순위·알림)는 못 읽은 것으로 답한다.
        out = svc._unread_time("야간 알림 목록")
        self.assertIn("대상 하나의 지표", out["suggested_reply"])
        # 기간으로 읽히는 말은 거절하지 않는다(QA 7c5bad6 H5): 지난 주말, 어제 새벽.
        self.assertIsNone(svc._unread_time("주말 동안 발생한 경보"))
        self.assertIsNone(svc._unread_time("어제 새벽 알림 보여줘"))
        kst = datetime.timezone(datetime.timedelta(hours=9))
        a, b = svc._parse_time_range("어제 새벽 알림", self.NOW)
        self.assertEqual((datetime.datetime.fromtimestamp(a / 1000, kst).strftime("%d %H"),
                          datetime.datetime.fromtimestamp(b / 1000, kst).strftime("%d %H")), ("18 00", "18 06"))
        a, b = svc._parse_time_range("주말 동안 발생한 경보", self.NOW)      # 10-19 은 월요일
        self.assertEqual((datetime.datetime.fromtimestamp(a / 1000, kst).strftime("%m-%d"),
                          datetime.datetime.fromtimestamp(b / 1000, kst).strftime("%m-%d")), ("10-17", "10-19"))
        self.assertIsNone(svc._unread_time("esx08 업무 시간 CPU 사용률", masked_ok=True))


def _hourly(days, value_of):
    """오늘 0시 KST 에서 days 일 전부터 1시간 묶음(시각은 구간 끝)."""
    kst = datetime.timezone(datetime.timedelta(hours=9))
    today0 = datetime.datetime.now(kst).replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    for i in range(days * 24):
        start = today0 - datetime.timedelta(days=days) + datetime.timedelta(hours=i)
        out.append((int((start + datetime.timedelta(hours=1)).timestamp() * 1000), value_of(start)))
    return out


class TestTimeOfDayFilterOnOneObject(unittest.TestCase):
    """"esx08 업무 시간 CPU 사용률" 은 거절되던 질문이다(_TIME_HINT 에 있는데 기간이 아니라서)."""

    def _svc(self, pts):
        resources = [{"id": "h8", "name": "esx08", "kind": "HostSystem", "adapter": "VMWARE"}]

        class HourlyClient(RoutedClient):
            def __init__(self, *a):
                super().__init__(*a)
                self.queries = []

            async def send(self, prepared):
                if "/stats" in str(prepared.url):
                    self.queries.append(prepared.query or {})
                    key = ((prepared.query or {}).get("statKey") or [""])[0]
                    return 200, {"values": [{"resourceId": "h8", "stat-list": {"stat": [
                        {"statKey": {"key": key}, "timestamps": [t for t, _ in pts],
                         "data": [x for _, x in pts]}]}}]}, {}
                return await super().send(prepared)

        index = ApiIndex()
        index.add_spec(METRIC_SPEC, "product")
        config = Config(api_host="product", api_user="u", api_password="p", max_response_chars=2_800)
        return ToolService(config, index, HourlyClient(resources, [], {}))

    @staticmethod
    def busy(start):
        # 평일 9~18시만 80, 나머지 10.
        return 80.0 if start.weekday() < 5 and 9 <= start.hour < 18 else 10.0

    def test_business_hours_keep_only_weekday_working_hours(self):
        svc = self._svc(_hourly(14, self.busy))
        out = asyncio.run(svc._metric_query("지난 14일 업무 시간 esx08 CPU 사용률", "esx08",
                                            svc._detect_stat_key("CPU 사용률"), None))
        self.assertIn("시간대 조건(time filter): 평일(weekdays) 업무 시간 09~18시", out["reply"])
        self.assertEqual(out["data"][0]["avg"], 80.0)
        q = svc.client.queries[0]
        self.assertEqual((q.get("intervalType"), q.get("intervalQuantifier")), ("HOURS", 1))

    def test_weekend_turned_down_is_the_weekdays(self):
        # #942 (B, 158): "주말 빼고"·"주말 제외" filtered the weekend only -- the opposite question got the "주말만" answer.
        # #942: "주말 빼고" 가 주말만 걸러 뜻이 반대인 답이 나갔다(점검표 꼴 1 부정).
        def avg(q):
            svc = self._svc(_hourly(14, lambda d: 70.0 if d.weekday() >= 5 else 30.0))
            out = asyncio.run(svc._metric_query(q, "esx08", svc._detect_stat_key("CPU 사용률"), None))
            return out["data"][0]["avg"], out["reply"].splitlines()[0]
        for q in ("esx08 CPU 사용률 지난 14일 주말 빼고", "esx08 CPU 사용률 지난 14일 주말 제외", "esx08 CPU 사용률 지난 14일 주말은 빼고",
                  "esx08 CPU 사용률 지난 14일 주말 말고", "esx08 CPU 사용률 지난 14일 주말 말고 평일만",
                  "esx08 CPU usage last 14 days excluding weekends", "esx08 CPU 사용률 지난 14일 평일만"):
            value, first = avg(q)
            self.assertEqual(value, 30.0, q)
            self.assertIn("평일(weekdays", first, q)
        for q in ("esx08 CPU 사용률 지난 14일 주말만", "esx08 CPU 사용률 지난 14일 평일 빼고", "esx08 CPU 사용률 지난 14일 평일 말고 주말",
                  "esx08 CPU usage last 14 days except weekdays"):
            value, first = avg(q)
            self.assertEqual(value, 70.0, q)
            self.assertIn("주말(weekend", first, q)
        # The label says what was left out.
        self.assertIn("주말 빼고 = 평일", avg("esx08 CPU 사용률 지난 14일 주말 빼고")[1])

    def test_every_word_that_turns_days_down(self):
        # #946 r1 P3-1/P3-2: one sentence a word, so a word dropped from the list fails; mask only (the series is above).
        from product_mcp import timeofday
        for tail in ("주말 빼면", "주말 빼서", "주말 뺀", "주말 빼줘", "주말 빼놓고", "주말 없이", "주말 아닌 날", "주말이 아닌 날", "주말 아니라 평일",
                     "주말 아니고", "주말 미포함", "주말 외", "주말 이외", "주말도 빼고", "주말는 제외", "주말을 제외", "주말만 제외",
                     "주말에는 빼고", "주말엔 빼고", "weekends excluded", "without weekends", "except for weekends", "exclude weekends",
                     "w/o weekends", "not on weekends", "not on the weekend", "excludes weekends", "주말빼고", "주말제외"):
            mask = timeofday.time_mask("esx08 cpu 사용률 지난 14일 " + tail)
            self.assertEqual(sorted(mask[2]), [0, 1, 2, 3, 4], tail)
        for tail in ("주중 빼고", "평일 제외", "excluding weekdays"):
            self.assertEqual(sorted(timeofday.time_mask("esx08 cpu 사용률 지난 14일 " + tail)[2]), [5, 6], tail)

    def test_turned_down_twice_or_not_only_is_left_as_main_reads_it(self):
        # #946 r1 P2-2, r2 P1-1/P1-2: not the days left out -- and a rule for what they are instead broke the neighbours
        # twice. Main's reading stays (the day word alone, labelled), never the flipped one and never no condition.
        from product_mcp import timeofday
        for tail in ("주말 제외하지 말고", "주말 제외 안 하고", "주말 제외 없이", "주말 제외 안 하도록 해줘", "주말 제외 안 하게 해줘",
                     "주말은 제외 안 하셔도 됩니다", "주말 제외 안 하더라도", "주말 제외 안 하면", "주말 제외 없이는 얼마야", "주말 제외는 없이", "주말 제외를 하지 말고", "주말만 말고 평일도", "주말만 아니라 평일도",
                     "주말 말고도 평일까지", "주말 빼지 말고", "주말 포함", "주말 포함하지 말고", "주말 이외에도",
                     "주말 포함해서 업무 시간", "주말 제외하지 말고 업무 시간",
                     # #946 r3 P2-1: the other endings of the same "do not leave it out" flipped to weekdays.
                     "주말 제외하지 마세요", "주말은 제외하지 마", "주말 제외하지마", "주말 제외하지는 말고",
                     "주말 제외하지는 않고", "주말 제외하지도 말고", "주말 제외하진 말고", "주말 제외는 하지 말고", "주말 제외는 없이",
                     "주말 제외하지 않고", "주말 제외시키지 마", "주말만 아니고 평일도",
                     "주말 외에도", "주말 제외를 하지 마세요", "주말 제외도 하지 말고",                      "주말 제외 않고", "주말 제외하지도 않고"):
            mask = timeofday.time_mask("esx08 cpu 사용률 지난 14일 " + tail)
            self.assertEqual((sorted(mask[2]), mask[0].startswith("주말(weekend)")), ([5, 6], True), tail)

    def test_weekdays_not_left_out_stay_weekdays(self):
        # #946 r3 P2-1, the other way: "평일은 제외하지 마" read the weekend.
        from product_mcp import timeofday
        for tail in ("평일은 제외하지 마", "평일 제외하지 마세요", "평일 제외하지는 말고"):
            self.assertEqual(sorted(timeofday.time_mask("esx08 cpu 사용률 지난 14일 " + tail)[2]), [0, 1, 2, 3, 4], tail)
        # Still turned down: the words after "제외" that are not a negation.
        # #948 r1 P1-2: "하지" and "안 해" are a negation only with the negating word after them -- "하지만" is "but",
        # "하지?" a check, "안 해줘?" a request, and all three went back to the weekend only.
        for tail in ("주말 제외하고", "주말 제외한 평균", "주말 제외해서", "주말 제외 평균", "주말 제외해줘", "주말은 제외", "주말 제외시켜",
                     "주말은 제외하지만 야간은 포함", "주말 제외하지만 금요일 저녁은 넣어줘", "주말은 제외하지?", "주말은 제외하지요",
                     "주말은 제외하지, 평일만", "주말 제외하지 못해?", "주말 제외는 하지만 공휴일은 포함", "주말 제외 안 해줘?",
                     "주말 제외 안 해줬네 다시", "주말 제외 안 돼?", "주말 제외 안내",
                     # #948 r2 P1: the same complaint without "주다", and the double negation the bare "않"·"할" let in.
                     "주말 제외 안 했네 다시", "주말 제외 안 해서 높게 나왔네 제외해줘", "주말 제외 안 했잖아", "왜 주말 제외 안 했어",
                     "주말 제외 안 했어?", "주말 제외 안 했는데요 다시", "주말 제외 안 한 거 아니야?", "주말 제외 안 한 거 같은데 다시",
                     "주말 제외 안 해서 틀렸어", "주말 제외 않으면 안 됨", "주말 제외 안 할 이유 없으니 제외", "주말 제외하진 못해",
                     # #948 r3: "안 한/했/해" is not told apart by its ending here -- as #946 reads it, the days left out.
                     "주말 제외 안 한 것 아닌가요?", "주말 제외 안 한 듯한데 다시", "주말 제외 안 함? 다시", "주말 제외 안 했으면 다시 제외해줘",
                     "주말 제외 안 한 평균", "주말 제외 안 했을 때",
                     # #948 r4 N4-1: a particle before "안 하" is not main's shape -- the complaint flipped.
                     "주말 제외를 안 하셨네요", "주말 제외는 안 하나요?", "왜 주말 제외를 안 하는 거야"):
            self.assertEqual(sorted(timeofday.time_mask("esx08 cpu 사용률 지난 14일 " + tail)[2]), [0, 1, 2, 3, 4], tail)

    def test_two_day_words_each_keep_their_own_reading(self):
        # #956 O-54 (#948 r3·r4): "평일은 제외하지 마" beside "주말 빼고" dropped the turning down of the weekend as well --
        # the weekend alone was the answer where main had the weekdays.
        from product_mcp import timeofday
        for tail in ("주말 빼고 평일은 제외하지 마", "주말 빼고 평일은 제외하지 마세요", "주말만 제외하고 평일은 제외하지 마",
                     "주말 제외, 평일은 제외하지 마세요", "주말 빼고 평일은 제외하진 말고", "주말 빼고 평일 제외 않고"):
            mask = timeofday.time_mask("esx08 cpu 사용률 지난 14일 " + tail)
            self.assertEqual(sorted(mask[2]), [0, 1, 2, 3, 4], tail)
        for tail in ("평일 빼고 주말은 제외하지 마", "평일 제외, 주말은 제외하지 마세요"):
            self.assertEqual(sorted(timeofday.time_mask("esx08 cpu 사용률 지난 14일 " + tail)[2]), [5, 6], tail)
        # #962 r1 F3: the order the other way round, two left-as-main readings, and the English word before one.
        for tail, days in (("평일은 제외하지 말고 주말 빼고", [0, 1, 2, 3, 4]), ("주말은 제외하지 말고 평일 빼고", [5, 6]),
                           ("주말 제외하지 말고 평일 제외하지 말고", [5, 6]), ("excluding weekends 는 제외하지 말고", [5, 6])):
            self.assertEqual(sorted(timeofday.time_mask("esx08 cpu 사용률 지난 14일 " + tail)[2]), days, tail)
        # #962 r1 F2: the same days turned down in one clause and kept in another -- judged by the characters only, the
        # answer was the very filter the sentence said not to apply. Left as main reads it.
        for tail in ("지난번엔 주말 빼고 봤는데 이번엔 주말 제외하지 말고", "주말 빼고가 아니라 주말 제외하지 말고",
                     "주말 빼고 본 것과 주말 제외 안 하고 본 것 비교", "주말 빼고 아니 주말만 말고 평일도"):
            mask = timeofday.time_mask("esx08 cpu 사용률 지난 14일 " + tail)
            self.assertEqual((sorted(mask[2]), mask[0].startswith("주말(weekend)")), ([5, 6], True), tail)
        mask = timeofday.time_mask("esx08 cpu 사용률 지난 14일 평일 제외했었는데 이번엔 평일 제외하지 말고")
        self.assertEqual((sorted(mask[2]), mask[0].startswith("평일(weekdays)")), ([0, 1, 2, 3, 4], True))
        # #962 r2 N1: the English and "주중" families -- a family read wrong gave the same answer for the sentences above.
        # "주말 빼고 평일 빼고" contradicts itself: since #956 O-54 no day filter, said on the label (it read the first one).
        self.assertEqual(sorted(timeofday.time_mask("esx08 cpu 사용률 지난 14일 주말 빼고 평일 빼고")[2]), list(range(7)))
        self.assertIn("둘 다 빼라고", timeofday.time_mask("esx08 cpu 사용률 지난 14일 주말 빼고 평일 빼고")[0])
        for tail, days in (("not on weekends, 평일은 제외하지 마", [0, 1, 2, 3, 4]), ("excluding weekdays, weekend 제외하지 마", [5, 6])):
            self.assertEqual(sorted(timeofday.time_mask("esx08 cpu 사용률 지난 14일 " + tail)[2]), days, tail)
        for tail in ("주중 제외했었는데 이번엔 평일 제외하지 말고", "weekdays excluded 였는데 이번엔 평일 제외하지 말고"):
            mask = timeofday.time_mask("esx08 cpu 사용률 지난 14일 " + tail)
            self.assertEqual((sorted(mask[2]), mask[0].startswith("평일(weekdays)")), ([0, 1, 2, 3, 4], True), tail)
        # One day word turned down twice is still left as main reads it.
        for tail in ("주말 제외하지 마세요", "주말은 제외하지 말고", "주말만 말고 평일도"):
            mask = timeofday.time_mask("esx08 cpu 사용률 지난 14일 " + tail)
            self.assertEqual((sorted(mask[2]), mask[0].startswith("주말(weekend)")), ([5, 6], True), tail)

    def test_particles_that_still_turn_down(self):
        # #946 r2 P1-1: "주말만 빼고" leaves out the weekend only, "빼고도" is "even with it left out"; P2-4: "외에".
        from product_mcp import timeofday
        for tail, days in (("주말만 빼고", [0, 1, 2, 3, 4]), ("주말 빼고도 80% 넘어?", [0, 1, 2, 3, 4]),
                           ("주말 제외하고도 높아?", [0, 1, 2, 3, 4]), ("주말을 빼고도", [0, 1, 2, 3, 4]),
                           ("주말 외에", [0, 1, 2, 3, 4]), ("주말 외에는", [0, 1, 2, 3, 4]), ("주말 외의 날", [0, 1, 2, 3, 4]),
                           ("평일만 빼고", [5, 6]), ("주중만 빼고 알려줘", [5, 6]), ("평일 외에", [5, 6]),
                           ("평일 빼고 주말 포함", [5, 6]), ("주말 빼지 말고 평일은 빼고", [5, 6]), ("평일 포함", [0, 1, 2, 3, 4]),
                           ("주말 외부 트래픽", [5, 6])):
            self.assertEqual(sorted(timeofday.time_mask("esx08 cpu 사용률 지난 14일 " + tail)[2]), days, tail)

    def test_english_words_that_do_not_turn_down(self):
        # #946 r1 P2-3: "weekdays except Friday" leaves out Friday, "no weekend spike" asks of the weekend.
        from product_mcp import timeofday
        for q, days in (("esx08 cpu usage last 14 days weekdays except friday", [0, 1, 2, 3, 4]),
                        ("esx08 cpu usage last 14 days weekends except sunday", [5, 6]),
                        ("esx08 cpu last 14 days is there no weekend spike?", [5, 6]), ("esx08 cpu 지난 14일 주말 외출", [5, 6]),
                        ("esx08 cpu last 14 days was it not weekend load?", [5, 6]),
                        ("esx08 cpu last 14 days whether or not weekends are higher", [5, 6])):
            self.assertEqual(sorted(timeofday.time_mask(q)[2]), days, q)

    def test_business_hours_with_the_weekend_left_out(self):
        svc = self._svc(_hourly(14, self.busy))
        out = asyncio.run(svc._metric_query("지난 14일 업무 시간 주말 제외 esx08 CPU 사용률", "esx08",
                                            svc._detect_stat_key("CPU 사용률"), None))
        self.assertEqual(out["data"][0]["avg"], 80.0)

    def test_no_sentence_is_offered_for_days_turned_down(self):
        # Dropping "주말" from "주말 빼고" would leave another question (as "업무 시간 외").
        from product_mcp import timeofday
        self.assertEqual(timeofday.without_time_of_day("지난 7일 주말 빼고 전체 CPU 추이"), "")
        self.assertEqual(timeofday.without_time_of_day("지난 7일 주말 전체 CPU 추이"), "지난 7일 전체 CPU 추이")

    def test_the_busiest_hour_of_the_day(self):
        svc = self._svc(_hourly(7, lambda d: 50.0 + (40.0 if d.hour == 14 else 0.0) - (30.0 if d.hour == 3 else 0.0)))
        out = asyncio.run(svc._metric_query("esx08 CPU 사용률이 하루 중 가장 높은 시간대는?", "esx08",
                                            svc._detect_stat_key("CPU 사용률"), None))
        first = out["reply"].splitlines()[0]
        self.assertIn("가장 높은 시각(peak) 14 ~ 15시 평균 90.00", first)
        self.assertIn("가장 낮은 시각(lowest) 03 ~ 04시 평균 20.00", first)
        self.assertLessEqual(wire_len(out), 2_800)


class TestRunwayWithAPeriodAddsATrend(unittest.TestCase):
    """"지난 3개월 추세로 보면 ks-mgmt-cl01 메모리 언제 부족해?" -- Operations 예측은 질문의 기간을
    받지 않는다. 기간을 말했으면 그 기간의 일별 사용률 직선 추세를 따로 붙인다."""

    def test_the_period_trend_is_shown_beside_the_operations_forecast(self):
        day = 86_400_000
        now = int(datetime.datetime.now().timestamp() * 1000)

        class C(HeadroomClient):
            async def send(self, prepared):
                body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else prepared.body
                if prepared.method == "POST" and body and "begin" in body:
                    key = body["statKey"][0]
                    base, step = (40.0, 0.1) if key == "mem|usage_average" else (20.0, 0.0)
                    pts = [(now - (89 - i) * day, base + step * i) for i in range(90)]
                    return 200, {"values": [{"resourceId": "c1", "stat-list": {"stat": [
                        {"statKey": {"key": key}, "timestamps": [t for t, _ in pts],
                         "data": [x for _, x in pts]}]}}]}, {}
                return await super().send(prepared)

        index = ApiIndex()
        with open(os.path.join(os.path.dirname(__file__), "..", "specs", "vcf-ops.json"), encoding="utf-8") as fh:
            index.add_spec(json.load(fh), "vcf-ops")
        config = Config(api_host="product", api_user="u", api_password="p", max_response_chars=2_800)
        svc = ToolService(config, index, C())
        out = asyncio.run(svc.query("지난 3개월 추세로 보면 ks-mgmt-cl01 클러스터 메모리 언제 부족해?"))
        reply = out["reply"]
        self.assertIn("기간 추세(Trend basis)", reply)
        self.assertIn("40.0→48.9% (하루 +0.10%p, 90일), 100% 약 511일", reply)
        self.assertIn("늘지 않음(not growing)", reply)          # CPU 는 평평


class TestCertificateQuestion(unittest.TestCase):
    """2026-10-12 "30일 이내 만료되는 인증서 목록을 보여줘": 답하지 못했다. Operations Fleet
    인증서 관리(certificates/query)에 VCF 구성요소 인증서와 남은 일수가 있다."""

    def test_certificate_words(self):
        svc = service([])
        for q in ("30일 이내 만료되는 인증서 목록을 보여줘", "vCenter 인증서 만료일", "SSL certificate expiry"):
            with self.subTest(q):
                self.assertTrue(any(w in q.lower() for w in svc._CERT_WORDS))


class TestDocumentQuestionsAreAnsweredFromTheCorpus(unittest.TestCase):
    """2026-10-14: the docs tooling 로 모은 문서(corpus.sqlite)를 붙였다. API_DOCS_DB 가 있으면
    문서 질문을 vCenter MCP 로 넘기지 않고 코퍼스 전문검색 발췌로 답한다."""

    def setUp(self):
        import sqlite3
        import tempfile
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "corpus.sqlite")
        db = sqlite3.connect(self.path)
        db.executescript(
            "CREATE TABLE doc(id TEXT PRIMARY KEY, source TEXT, url TEXT, title TEXT, status TEXT);"
            "CREATE TABLE section(id INTEGER PRIMARY KEY, doc_id TEXT, seq INTEGER, heading TEXT, text TEXT);"
            "CREATE VIRTUAL TABLE fts USING fts5(title, heading, text, tokenize='porter unicode61');")
        same = ("Component: ESX Title: The ESX host must enable Lockdown Mode. Enabling lockdown mode "
                "disables direct access to an ESX host (requiring the host be managed from vCenter). " * 2)
        docs = [("url:enc", "urls", "vSAN Encryption Services", "p.1 > p.20",
                 "When Data-in-Transit Encryption is enabled, all hosts that join a vSAN cluster are "
                 "authenticated with dynamically generated symmetric keys (rotated daily by default)."),
                ("url:toc", "urls", "vSAN Encryption Services", "p.1 > p.2",
                 "vSAN Encryption Services Operations ................................................ 18 "
                 "Key Management ..................................................................... 20"),
                ("gh:a", "github", "companion fedramp", "esx-9.lockdown", same),
                ("gh:b", "github", "companion nist", "esx-9.lockdown", same),
                ("kb:312060", "kb", "ESXi host is not responding", "Resolution",
                 "Restart the management agents on the ESXi host and verify the network connectivity "
                 "between vCenter and the host before reconnecting.")]
        for i, (did, src, title, head, text) in enumerate(docs, 1):
            db.execute("INSERT INTO doc VALUES (?,?,?,?,?)", (did, src, "", title, "ok"))
            db.execute("INSERT INTO section VALUES (?,?,?,?,?)", (i, did, 0, head, text))
            db.execute("INSERT INTO fts(rowid, title, heading, text) VALUES (?,?,?,?)", (i, title, head, text))
        db.commit()
        db.close()
        self.svc = service([])
        self.svc.config.max_response_chars = 1000
        self.svc.config.docs_db = self.path

    def tearDown(self):
        self.dir.cleanup()

    def test_a_korean_question_is_searched_with_english_terms_and_answered_with_an_excerpt(self):
        out = asyncio.run(self.svc.query("vSAN 암호화 베스트 프랙티스 알려줘"))
        self.assertEqual(out["used"]["op_id"], "docs_search")
        self.assertIn("검색어 all terms: vsan, encryption", out["reply"])
        self.assertIn("vSAN Encryption Services", out["reply"])
        self.assertIn("dynamically generated symmetric keys", out["reply"])
        self.assertNotIn("......", out["reply"])            # 목차 쪽은 답이 아니다
        self.assertLessEqual(wire_len(out), 1_000)

    def test_the_same_control_printed_in_two_guides_is_shown_once(self):
        out = asyncio.run(self.svc.query("ESX 잠금 모드 설정 방법"))
        self.assertIn("상위 1건", out["reply"])
        # 발췌 속 괄호는 뺀다 -- 표 머리의 "(Document)" 같은 짝 맞는 괄호만 남는다.
        table = out["reply"].split("\n", 1)[1]
        self.assertEqual(table.count("("), 3)
        self.assertEqual(table.count(")"), 3)

    def test_a_kb_row_carries_its_number(self):
        out = asyncio.run(self.svc.query("ESXi host not responding 해결 방법"))
        self.assertIn("KB 312060: ESXi host is not responding", out["reply"])

    def test_nothing_found_still_names_the_vcenter_mcp(self):
        out = asyncio.run(self.svc.query("Kubernetes 매뉴얼 보여줘"))
        self.assertEqual(out["error"], "not_available_yet")
        out = asyncio.run(self.svc.query("절차 문서 알려줘"))      # 영어 검색어가 하나도 없다
        self.assertEqual(out["error"], "not_available_yet")

    def test_without_the_switch_a_document_question_goes_to_the_gate_as_before(self):
        self.svc.config.docs_db = ""
        out = asyncio.run(self.svc.query("vSAN 암호화 가이드 문서 알려줘"))
        self.assertEqual(out["topic"], "documentation")

    def test_a_missing_corpus_file_does_not_break_the_answer(self):
        self.svc.config.docs_db = os.path.join(self.dir.name, "gone.sqlite")
        out = asyncio.run(self.svc.query("vSAN 암호화 가이드 문서 알려줘"))
        self.assertEqual(out["topic"], "documentation")

    def test_a_single_search_term_must_be_in_a_document_title(self):
        # 낱말 하나로 본문을 뒤지면 엉뚱한 조각이 1등이 된다 -- 제목에 있을 때만 답한다.
        out = asyncio.run(self.svc.query("암호화 가이드 알려줘"))
        self.assertIn("검색어 in title: encryption", out["reply"])
        out = asyncio.run(self.svc.query("symmetric 문서 알려줘"))   # 본문에만 있는 낱말
        self.assertEqual(out["error"], "not_available_yet")


class TestGpuOperationsQuestions(unittest.TestCase):
    """2026-10-14 질문 목록 "GPU 운영 모니터링 TOP 10": 10개 중 7개가 no route 였다.
    Operations 에 있는 GPU 온도·전력·사용률·메모리·vGPU 지표로 답하고, 없는 것
    (프로세스·작업·소유자·추론 지연)은 0건이라고 적는다."""

    QUESTIONS = {
        "현재 GPU 사용률이 90% 이상인 서버는 어디야?": "util",
        "GPU 메모리가 부족한 장비와 사용 중인 프로세스를 알려줘.": "mem",
        "온도가 위험 수준이거나 발열 때문에 성능이 떨어지는 GPU가 있어?": "temp",
        "전력 소비가 높은 GPU와 전력 제한에 걸린 장비를 찾아줘.": "power",
        "GPU 사용률은 낮은데 작업이 느린 이유가 뭐야?": "slow",
        "GPU를 가장 많이 사용하는 작업 TOP 10과 작업 소유자를 보여줘.": "top",
        "현재 사용 가능한 GPU가 몇 개이고, 8개 GPU를 할당할 수 있는 노드는 어디야?": "capacity",
        "어제보다 추론 지연 시간이 증가한 서비스와 관련 GPU를 찾아줘.": "inference",
        "지난 7일간 사용률이 낮았던 GPU와 유휴 자원이 많은 시간대를 분석해줘.": "idle",
    }

    def setUp(self):
        self.svc = service([])
        self.svc.config.max_response_chars = 1000
        self.dev = {"host_id": "h1", "host": "esx08.rainbow.lab", "dev": "gpu:0000:33:00.0",
                    "model": "NVIDIA L40S", "mode": "sharedDirect", "power_limit": 350.0,
                    "slowdown": 95.0, "shutdown": 98.0, "util": 3.0, "mem_pct": 58.6,
                    "mem_used": 27641216.0, "mem_total": 47173632.0, "temp": 67.0, "power": 152.0}

        async def devices():
            return [dict(self.dev)], 4
        self.svc._gpu_devices = devices

    def test_each_question_on_the_list_picks_its_table(self):
        for q, mode in self.QUESTIONS.items():
            with self.subTest(q):
                self.assertEqual(self.svc._gpu_ops_mode(q), mode)

    def test_vram_usage_by_profile_shows_used_reserved_and_the_profile(self):
        # 2026-10-15 랩 "프로파일 별로 vram 사용률 보여줘": 예약만 있는 할당 표가 나갔다.
        async def vms():
            return [{"id": "v1", "vm": "gemma-4-26b", "host": "esx08.rainbow.lab", "compute": 40.0,
                     "used": 20.0 * 1048576, "reserved": 24.0 * 1048576}]

        async def profiles(ids):
            return {"v1": "nvidia_l40s-24c"}
        self.svc._vgpu_vms = vms
        self.svc._vgpu_profiles = profiles
        self.svc.config.max_response_chars = 2800
        out = asyncio.run(self.svc._gpu_ops_query("프로파일 별로 vram 사용률 보여줘", "mem", None))
        self.assertIn("| gemma-4-26b | nvidia_l40s-24c | 20 / 24 | 83.3 |", out["reply"])

    def test_the_gpu_metric_group_comes_back_in_one_table(self):
        # 2026-10-15 관리자 화면(esx08 Metrics > GPU): 그룹의 지표를 한 표로, 이름이 있으면 그 호스트로.
        async def latest(ids, key):
            return {"h1": 2.0}
        self.svc._latest_stat = latest
        self.svc.config.max_response_chars = 2800
        for q in ("GPU 지표 보여줘", "esx08 GPU 정보"):
            with self.subTest(q):
                self.assertEqual(self.svc._gpu_ops_mode(q), "overview")
        out = asyncio.run(self.svc._gpu_ops_query("esx08 GPU 정보", "overview", None))
        self.assertIn("대상(object) 'esx08'", out["reply"])
        self.assertIn("| esx08.rainbow.lab | NVIDIA L40S | 3 | 58.6 | 26.4 / 45 | 67 | 152 / 350 | 2 |", out["reply"])
        real = self.svc.invoke_api

        async def invoke(op, **kw):
            if op == "getResources":
                return {"ok": True, "data": [
                    {"identifier": f"h{i}", "name": f"esx{i:02d}.rainbow.lab"} for i in (8, 9, 10, 11)]}
            return await real(op, **kw)
        self.svc.invoke_api = invoke
        out = asyncio.run(self.svc._gpu_ops_query("esx09 GPU 정보", "overview", None))
        # 뜻을 가르는 낱말 "호스트" 에 영어 짝이 붙어야 모델이 바꿔 옮기지 않는다.
        self.assertIn("호스트(host) 'esx09': GPU 0개", out["suggested_reply"])
        # 호스트가 아닌 말은 대상으로 쓰지 않는다(QA 2026-10-15).
        out = asyncio.run(self.svc._gpu_ops_query("wld01 클러스터 GPU 상태", "overview", None))
        self.assertIn("'wld01' 는 호스트 이름이 아니어서 거르지 않음", out["reply"])
        # 짧은 이름이 정확히 같은 호스트만.
        self.dev["host"] = "esx10.rainbow.lab"
        out = asyncio.run(self.svc._gpu_ops_query("esx1 GPU 상태", "overview", None))
        self.assertNotIn("대상(object) 'esx1'", out["reply"])     # esx10 is not esx1
        self.assertIn("'esx1' 는 호스트 이름이 아니어서", out["reply"])
        self.assertEqual(self.svc._gpu_ops_mode("GPU 할당 현황 요약"), None)
        # 추이·순위용 지표 낱말과 단위.
        from product_mcp.api_client import unit_of
        self.assertEqual(self.svc._detect_stat_key("esx08 GPU 전력 추이"), "gpu|power.used_latest")
        # 한 호스트의 GPU 추이는 시계열 경로로(name 인자든 문장 속 이름이든).
        seen = []

        async def metric(request, name, key, budget):
            seen.append((name, key))
            return {"ok": True, "reply": "trend"}
        self.svc._metric_query = metric
        asyncio.run(self.svc._shared_routes("esx08 GPU 전력 추이", "", None))
        asyncio.run(self.svc._shared_routes("지난 24시간 추이 GPU 전력", "esx08", None))
        self.assertEqual(seen, [("esx08", "gpu|power.used_latest"), ("esx08", "gpu|power.used_latest")])
        # 순위·임계값·비호스트 토큰은 한 대상의 시계열이 아니다(QA 2026-10-15).
        seen.clear()

        async def ops(request, mode, budget, name=""):
            return {"ok": True, "reply": mode}

        async def topn(*a, **k):
            return {"ok": True, "reply": "topn"}
        self.svc._gpu_ops_query = ops
        self.svc._topn_query = topn
        for q, name in (("GPU 사용률 top5 호스트 지난 24시간", ""), ("wld01 클러스터 GPU 사용률 추이", ""),
                        ("vSphere8 GPU 사용률 지난 24시간", ""), ("지난 24시간 GPU 사용률 90% 이상", "esx08"),
                        ("GPU 사용률 가장 높은 VM 지난 1주일", "esx08"), ("esx08 GPU 사용률 실시간", "")):
            with self.subTest(q=q, name=name):
                asyncio.run(self.svc._shared_routes(q, name, None))
                self.assertEqual(seen, [])
        # 실제 호스트 이름은 대상으로: esxi01, sm01, gpu01, gpu-host-01. "%" 와 "높은 시간대" 는 추이.
        for q, want in (("esxi01 GPU 사용률 추이", "esxi01"), ("gpu01 GPU 사용률 추이", "gpu01"),
                        ("gpu-host-01 GPU 전력 추이", "gpu-host-01"), ("sm01 GPU 사용률 추이", "sm01"),
                        ("esx08 GPU 사용률(%) 추이", "esx08"),
                        ("esx08 GPU 사용률 높은 시간대 지난 1주일", "esx08")):
            with self.subTest(q=q):
                seen.clear()
                asyncio.run(self.svc._shared_routes(q, "", None))
                self.assertEqual([n for n, _ in seen], [want])
        seen.clear()
        out = asyncio.run(self.svc._shared_routes("GPU 정보", "esx08", None))
        self.assertEqual(out["reply"], "overview")
        for q in ("esx08 GPU 현황", "GPU 지표 현황"):
            with self.subTest(q):
                self.assertEqual(self.svc._gpu_ops_mode(q), "overview")
        self.assertIsNone(self.svc._gpu_ops_mode("GPU 할당 현황 요약"))
        self.assertEqual(unit_of("gpu|power.used_latest"), "W")
        self.assertEqual(self.svc._detect_stat_key("GPU 개수"), "gpu|numberOfGPUs")

    def test_voltage_is_said_to_be_missing(self):
        out = asyncio.run(self.svc._gpu_ops_query("gpu 온도 전압 정보알려줘", "temp", None))
        self.assertIn("전압(voltage) 지표: 0건(not in Operations)", out["reply"])

    def test_earlier_gpu_questions_keep_their_own_routes(self):
        for q in ("GPU 호스트별 vGPU 프로파일 할당 현황을 보여줘", "GPU 사용률이 가장 높은 호스트는?",
                  "esx08 GPU 메모리 사용률", "호스트 CPU 사용률이 90% 이상인 서버",
                  "esx08 GPU 온도 알림 있어?"):
            with self.subTest(q):
                self.assertIsNone(self.svc._gpu_ops_mode(q))

    def test_a_gpu_at_its_slowdown_temperature_is_marked_throttling(self):
        out = asyncio.run(self.svc._gpu_ops_query("온도가 위험 수준인 GPU가 있어?", "temp", None))
        self.assertIn("THROTTLING(>= slowdown) GPU 0개 / 전체 1개", out["reply"])
        self.assertIn("| 67 | 95 | 98 | OK |", out["reply"])
        self.dev["temp"] = 95.0
        out = asyncio.run(self.svc._gpu_ops_query("온도가 위험 수준인 GPU가 있어?", "temp", None))
        self.assertIn("THROTTLING(>= slowdown) GPU 1개", out["reply"])
        self.assertIn("| THROTTLING |", out["reply"])

    def test_power_is_compared_with_the_device_power_limit(self):
        out = asyncio.run(self.svc._gpu_ops_query("전력 제한에 걸린 GPU", "power", None))
        self.assertIn("| 152 | 350 | 43.4 | OK |", out["reply"])
        self.dev["power"] = 350.0
        out = asyncio.run(self.svc._gpu_ops_query("전력 제한에 걸린 GPU", "power", None))
        self.assertIn("| AT LIMIT |", out["reply"])

    def test_a_utilization_threshold_goes_to_the_same_ranking_route_as_ops_top_n(self):
        # ops_query 는 현재값, ops_top_n 은 7일 최대값으로 답했다(2026-10-14) -- 한 경로로.
        seen = []

        async def topn(request, stat_key, kind, n, descending, budget, as_reply=False):
            seen.append((stat_key, kind, as_reply))
            return {"ok": True, "reply": "x"}
        self.svc._topn_query = topn
        asyncio.run(self.svc._gpu_ops_query("GPU 사용률이 90% 이상인 서버", "util", None))
        self.assertEqual(seen, [("gpu|utilization_average", "HostSystem", True)])

    def test_every_tool_reaches_the_shared_gpu_route(self):
        async def ops(request, mode, budget, name=""):
            return {"ok": True, "reply": mode, "next": []}
        self.svc._gpu_ops_query = ops
        out = asyncio.run(self.svc._shared_routes("GPU 온도 위험한 거 있어?", "", None))
        self.assertEqual(out["reply"], "temp")
        # 문서(방법) 질문은 GPU 표가 아니라 문서 쪽으로.
        self.assertIsNone(asyncio.run(self.svc._shared_routes("GPU 온도가 높을 때 조치 방법 문서", "", None)))
        self.assertEqual(self.svc._detect_stat_key("GPU 제일 많이 쓰는 VM 10개"), "gpu|utilization_average")
        self.assertEqual(self.svc._gpu_ops_mode("일주일 동안 GPU 놀고 있던 시간대 알려줘"), "idle")

    def test_eight_gpus_are_looked_for_per_host(self):
        out = asyncio.run(self.svc._gpu_ops_query(
            "현재 사용 가능한 GPU가 몇 개이고, 8개 GPU를 할당할 수 있는 노드는 어디야?", "capacity", None))
        self.assertIn("GPU 1개, GPU 호스트 1대", out["reply"])
        self.assertIn("hosts with >= 8 GPUs): 0대", out["reply"])
        self.assertIn("18.6 / 45", out["reply"])

    def test_inference_latency_is_said_to_be_outside_operations(self):
        out = asyncio.run(self.svc._gpu_ops_query("추론 지연 시간이 증가한 서비스", "inference", None))
        self.assertEqual(out["error"], "no_match")
        self.assertIn("0건(not in Operations)", out["suggested_reply"])
        self.assertIn("Private AI Services", out["suggested_reply"])

    def test_job_ranking_is_per_vm_and_says_so_and_a_cut_table_says_how_many(self):
        async def vms():
            return [{"vm": f"pais-model-endpoint-with-a-long-generated-name-{i:02d}", "host": "esx08.rainbow.lab",
                     "compute": float(i), "used": 1048576.0 * i, "reserved": 4194304.0} for i in range(12)]
        self.svc._vgpu_vms = vms
        out = asyncio.run(self.svc._gpu_ops_query("GPU를 가장 많이 사용하는 작업 TOP 10", "top", None))
        self.assertIn("작업·소유자(job, owner): 0건(not in Operations)", out["reply"])
        self.assertIn("name-11", out["reply"])                    # 연산 사용률 1등
        self.assertRegex(out["reply"], r"표시\(showing\) \d+/10\.")
        self.assertLessEqual(wire_len(out), 1_000)


class TestThresholdWordsAndCurrentValue(unittest.TestCase):
    """2026-10-14 Playground "GPU 사용률 90% 이상 서버는?" / "50% 이상 서버는?":
    ① "이상" 을 "초과" 로 세고 적었다 ② 기준(최근 7일 최대값)이 든 항목 표를 gemma 가
    빼서 7일 최대 80% 가 지금 값처럼 읽혔다 ③ "현재 …" 로 물어도 7일 최대값으로 답했다."""

    def setUp(self):
        self.svc = service([])

    def test_the_word_next_to_the_number_decides_whether_the_boundary_counts(self):
        self.assertTrue(self.svc._threshold_inclusive("GPU 사용률 90% 이상 서버는?"))
        self.assertTrue(self.svc._threshold_inclusive("CPU 사용률이 5% 이하인 VM"))
        self.assertFalse(self.svc._threshold_inclusive("Latency 가 10ms 초과"))
        # "이상" 이 기간에 붙은 말이면 기준값은 "미만" 그대로다.
        self.assertFalse(self.svc._threshold_inclusive("3개월 이상 CPU 사용률이 5% 미만인 유휴 VM을 찾아줘"))
        self.assertEqual(self.svc._threshold_words(True, True), ("이상", "이상(>=)"))
        self.assertEqual(self.svc._threshold_words(False, False), ("미만", "미만(under)"))

    def test_now_is_recognised_so_the_current_value_is_compared(self):
        self.assertTrue(self.svc._asks_now("현재 GPU 사용률이 90% 이상인 서버는 어디야?"))
        self.assertFalse(self.svc._asks_now("GPU 사용률 90% 이상 서버는?"))

    def test_a_bare_recently_in_an_alert_question_means_the_last_seven_days(self):
        body = self.svc._detect_alert_query("최근 GPU 오류가 발생한 서버와 오류 발생 시점을 알려줘.")
        span = body["startTimeRange"]
        self.assertAlmostEqual((span["endTime"] - span["startTime"]) / 86400000, 7, places=3)
        self.assertFalse(body["activeOnly"])       # 해소된 알림도 포함


class TestQaFixes20261016(unittest.TestCase):
    """2026-10-16 QA 에서 나온 VCF Operations 경로의 실패들. 각 테스트가 고치기 전의 실패를 재현한다."""

    # -- VCF 현황(버전 표) --------------------------------------------------------------------
    def _vsvc(self, client):
        svc = TestVcfVersionsAreAFinishedReply()._svc()
        svc.client = client
        return svc

    def test_a_vcf_overview_with_many_domains_fits_the_cap_and_says_how_many_are_shown(self):
        # 3 인스턴스 x 8 도메인이 wire_len 3,356 으로 상한 2,800 을 넘었다.
        kids, props = {}, {}
        for n in range(3):
            kids[f"inst{n}"] = [(f"d{n}{d}", f"ks-site{n}-wld{d:02d}", "VCFDomain") for d in range(8)]
            props[f"inst{n}"] = {"configuration|VCF_Version": "9.0.1.0.24962180"}
            for d in range(8):
                props[f"d{n}{d}"] = {"configuration|DomainType": "VI", "configuration|DomainState": "ACTIVE",
                                     "configuration|VCVersion": "9.0.1.0.24957454",
                                     "configuration|NSXVersion": "9.0.1.0.24952113"}
                kids[f"d{n}{d}"] = [(f"vc{n}{d}", "vc", "VMwareAdapter Instance")]
                kids[f"vc{n}{d}"] = [(f"dc{n}{d}", "dc", "Datacenter")]
                kids[f"dc{n}{d}"] = [(f"cl{n}{d}", "cl", "ClusterComputeResource")]
                kids[f"cl{n}{d}"] = [(f"h{n}{d}{i}", "h", "HostSystem") for i in range(4)]
                for i in range(4):
                    props[f"h{n}{d}{i}"] = {"summary|version": "9.0.1-24957456" if i else "9.0.0-24755229"}

        class Big(VcfClient):
            KIDS, PROPS = kids, props

            async def send(self, prepared):
                if prepared.method == "GET" and (prepared.query or {}).get("resourceKind") == "VcfAdapterInstance":
                    return 200, {"resourceList": [{"id": f"inst{n}", "name": f"ks-vcf{n}"} for n in range(3)]}, {}
                return await super().send(prepared)
        svc = self._vsvc(Big())
        svc.config.max_response_chars = 2800
        out = asyncio.run(svc.query(request="VCF 인프라 현황 알려줘"))
        self.assertTrue(out.get("ok"), out)
        self.assertLessEqual(wire_len(out), 2800)
        self.assertIn("VCF 인스턴스 3개, 도메인 24개", out["reply"].splitlines()[0])
        self.assertRegex(out["reply"], r"표시\(showing\) \d/8\.")

    def test_a_failed_instance_read_is_a_read_failure_not_zero_instances(self):
        class Fail(VcfClient):
            async def send(self, prepared):
                if prepared.method == "GET" and (prepared.query or {}).get("resourceKind") == "VcfAdapterInstance":
                    return 503, {"message": "Service Unavailable"}, {}
                return await super().send(prepared)
        out = asyncio.run(self._vsvc(Fail()).query(request="VCF 현황 알려줘"))
        text = json.dumps(out, ensure_ascii=False)
        self.assertNotIn("0개", text)
        self.assertIn("조회 실패(read failed)", out["suggested_reply"])

    def test_a_failed_domain_read_is_said_not_counted_as_zero_domains(self):
        class KidFail(VcfClient):
            async def send(self, prepared):
                if "/relationships/" in str(prepared.url):
                    return 500, {"message": "boom"}, {}
                return await super().send(prepared)
        reply = asyncio.run(self._vsvc(KidFail()).query(request="VCF 현황 알려줘"))["reply"]
        first = reply.splitlines()[0]
        self.assertNotIn(", 도메인 0개", first)
        self.assertIn("도메인 조회 실패(domain read failed): ks-vcf", first)
        self.assertIn("| 도메인 조회 실패(read failed) |", reply)

    def test_no_host_read_is_a_host_read_failure_not_a_partial_one(self):
        # QA 2026-10-16 2차: 도메인 -> vCenter 어댑터 관계부터 실패해 호스트를 하나도 못 읽었는데
        # "호스트 일부 조회 실패" 라고 적었다.
        class VcFail(VcfClient):
            async def send(self, prepared):
                if "/resources/dom1/relationships" in str(prepared.url):
                    return 500, {"message": "boom"}, {}
                return await super().send(prepared)
        reply = asyncio.run(self._vsvc(VcFail()).query(request="VCF 현황 알려줘"))["reply"]
        self.assertIn("| 호스트 조회 실패(read failed) |", reply)
        self.assertNotIn("일부", reply)

        # 일부만 실패하면(버전 하나라도 읽음) 그대로 "일부" 다.
        class OneCl(VcfClient):
            KIDS = {**VcfClient.KIDS,
                    "dc1": [("cl1", "ks-mgmt-cl01", "ClusterComputeResource"),
                            ("cl2", "ks-mgmt-cl02", "ClusterComputeResource")]}

            async def send(self, prepared):
                if "/resources/cl2/relationships" in str(prepared.url):
                    return 500, {"message": "boom"}, {}
                return await super().send(prepared)
        reply = asyncio.run(self._vsvc(OneCl()).query(request="VCF 현황 알려줘"))["reply"]
        self.assertIn("9.1.1-25714478 (4대), 호스트 일부 조회 실패(read failed)", reply)

    def test_object_names_containing_vcf_or_sddc_are_not_the_vcf_overview(self):
        svc = self._vsvc(VcfClient())
        for q in ("ks-sddc9-mgr 정보 알려줘", "vcf01-esx01 정보", "ks-vcf-ops01 구성 정보", "sddc-a 현황",
                  "vcf.lab 정보"):
            with self.subTest(q=q):
                self.assertFalse(svc._asks_vcf_overview(q))
        for q in ("VCF 현황 알려줘", "VCF 현황정보 알려줘.", "VCF9 현황", "SDDC 구성 정보"):
            with self.subTest(q=q):
                self.assertTrue(svc._asks_vcf_overview(q))

    # -- 알림 권고 --------------------------------------------------------------------------------
    def test_how_to_questions_without_an_alert_word_are_not_alert_recommendations(self):
        # "분산 스위치 설정 방법 알려줘" 가 두 낱말(분산 스위치·설정)이 맞아 알림 권고로 나갔다.
        defs = [{"name": "The Distributed Switch configuration is incorrect",
                 "resourceKindKey": "VmwareDistributedVirtualSwitch", "description": "VDS config",
                 "states": [{"severity": "WARNING", "recommendationPriorityMap": {"r1": 1}}]},
                {"name": "Host has a datastore configuration problem", "resourceKindKey": "HostSystem",
                 "states": []}]
        svc = service([])

        async def fake_invoke(op_id, query=None, path_params=None, **kw):
            if op_id == "getAlertDefinitions":
                return {"data": {"pageInfo": {"totalCount": len(defs)}, "alertDefinitions": defs}}
            return {"data": {"id": (path_params or {}).get("id"), "description": "check the VDS MTU"}}
        svc.invoke_api = fake_invoke
        svc._kb_links = lambda: {}
        for q in ("분산 스위치 설정 방법 알려줘", "분산 스위치 구성 설명해줘", "데이터스토어 설정 방법"):
            with self.subTest(q=q):
                svc.__dict__.pop("_alertdef_cache", None)
                self.assertIsNone(asyncio.run(svc._alert_fix_query(q, None)))
        for q in ("분산 스위치 설정 알림 조치 방법은?", "분산 스위치 구성 경보 해결 방법"):
            with self.subTest(q=q):
                svc.__dict__.pop("_alertdef_cache", None)
                out = asyncio.run(svc._alert_fix_query(q, None))
                self.assertIn("The Distributed Switch configuration is incorrect", out["reply"])

    # -- vSAN -------------------------------------------------------------------------------------
    def test_time_sync_on_vsan_is_not_the_resync_table(self):
        svc = service([])
        # 낱말 목록이 아니라 라우팅이 쓰는 판정을 본다 -- 2차에서 맨 "동기화" 를 되돌리고 시각 낱말로 거른다.
        ask = svc._asks_vsan_usage_or_resync
        for q in ("vSAN 호스트 시간 동기화 상태", "vsan 클러스터 NTP 동기화"):
            with self.subTest(q=q):
                self.assertFalse(ask(q))
        for q in ("vSAN 재동기화 현황", "vsan resync 상태", "vSAN 리싱크 진행 중인 객체"):
            with self.subTest(q=q):
                self.assertTrue(ask(q))

    # -- 알림 요약: 첫 줄 + 알림 표, 항목/값 표 없음 ----------------------------------------------
    def test_an_alert_summary_is_the_first_line_and_the_alert_table_only(self):
        # 2026-10-20 사용자: "첫 줄만 의미가 있고 아래 항목과 값은 빼줘. 기간을 어떻게 정했는지는 보여줘야지".
        # "이번 주" 가 화요일에 10-19 00:00 ~ 10-20 13:38 로 하루치라 틀린 기간처럼 보였다(월요일부터가 맞다).
        svc = service([])
        alerts = ([{"alertId": f"n{i}", "alert": "NTP Servers are not reachable", "criticality": "WARNING",
                    "status": "ACTIVE" if i == 0 else "CANCELED", "resourceId": "h1",
                    "startTimeUTC": _kst_ms(10, 20, 13, 0)} for i in range(3)]
                  + [{"alertId": "g1", "alert": "GPU temperature is high", "criticality": "INFORMATION",
                      "status": "CANCELED", "resourceId": "h1", "startTimeUTC": _kst_ms(10, 20, 12, 0)}])

        async def fake_invoke(op_id, query=None, body=None, **kw):
            return {"ok": True, "data": alerts}
        svc.invoke_api = fake_invoke
        op = type("Op", (), {"op_id": "post_suite_api_api_alerts_query"})()
        body = {"activeOnly": False,
                "startTimeRange": {"startTime": _kst_ms(10, 19, 0, 0), "endTime": _kst_ms(10, 20, 13, 38)}}
        out = asyncio.run(svc._alert_summary("이번 주 가장 자주 발생한 경보 종류는?", op, body, None))
        first = out["reply"].splitlines()[0]
        # 요일도 날짜에 -- gemma 가 앞 설명을 지워도 "월" 이 남는다.
        self.assertTrue(first.startswith("이번 주(this week, 월요일 0시부터) 10-19(월) 00:00 ~ 10-20(화) 13:38 KST "), first)
        self.assertIn("'NTP Servers are not reachable' 3건입니다(most frequent).", first)
        for gone in ("항목(Item)", "조치 상태", "해소(CANCELED)", "startTime 기준"):
            self.assertNotIn(gone, out["reply"])
        self.assertIn("| 알람(Alert) |", out["reply"])
        self.assertEqual(svc._period_basis("지난주 알림 요약"), "지난주(last week, 월~일)")
        self.assertEqual(svc._period_basis("지난주 수요일 알림"), "")      # 요일이면 날짜가 곧 설명

    def test_last_week_versus_this_week_does_not_overlap(self):
        pin_clock_kst(self, weekday=2)
        # 둘 다 지난 7일이던 때 "지난주 대비 이번 주" 의 앞 기간이 이번 주 월·화를 품었다(2026-10-20).
        svc = service([])
        pair = trend.split_periods("지난주 대비 이번 주 CPU 사용률", svc._parse_time_range)
        self.assertIsNotNone(pair)
        _, pa, _, pb = pair
        self.assertEqual(pa[1], pb[0])                       # 앞 기간은 이번 주 시작에서 끝난다
        self.assertEqual(pa[1] - pa[0], 7 * 86_400_000)      # 길이는 7일 그대로

    # -- 알림 0건 ---------------------------------------------------------------------------------
    def test_zero_alerts_in_the_period_still_shows_the_critical_alerts_active_now(self):
        # 진행 중 심각 알림을 읽어 놓고(active) 표에 넣지 않았다 -- "기간 내 0건" 만 보였다.
        svc = service([])
        calls = []

        async def fake_invoke(op_id, query=None, body=None, **kw):
            calls.append(body)
            if body.get("activeOnly") and body.get("alertCriticality"):
                return {"ok": True, "data": [{"alertId": "a1", "criticality": "CRITICAL"},
                                             {"alertId": "a2", "criticality": "IMMEDIATE"}]}
            return {"ok": True, "data": [{"alertId": "w1", "criticality": "WARNING"}]}
        svc.invoke_api = fake_invoke
        op = type("Op", (), {"op_id": "post_suite_api_api_alerts_query"})()
        body = {"activeOnly": False, "alertCriticality": ["CRITICAL", "IMMEDIATE"],
                "startTimeRange": {"startTime": _kst_ms(10, 15, 18, 0), "endTime": _kst_ms(10, 16, 8, 0)}}
        out = asyncio.run(svc._alert_summary_zero(op, body, "어제 18시 ~ 오늘 08시"))
        self.assertIn("| 지금 진행 중 CRITICAL·IMMEDIATE 알람(ACTIVE now) | 2 |", out["reply"])
        self.assertLessEqual(wire_len(out), 2800)

        # 진행 중 알림을 못 읽으면 그대로 실패로 답한다(0건으로 바꾸지 않는다).
        async def now_fails(op_id, query=None, body=None, **kw):
            if body.get("activeOnly") and body.get("alertCriticality"):
                return {"ok": False, "status": 503, "error": "HTTP 503"}
            return {"ok": True, "data": []}
        svc.invoke_api = now_fails
        out = asyncio.run(svc._alert_summary_zero(op, body, "어제 18시 ~ 오늘 08시"))
        self.assertNotIn("reply", out)
        self.assertIn("실패", out["suggested_reply"])

    # -- 백업 -------------------------------------------------------------------------------------
    def _backup(self, q):
        svc = service([])
        kinds = {"ManagementCluster": [{"id": "n1", "name": "cluster [ks-nsx9-mgr]"}],
                 "VMwareAdapter Instance": [{"id": "v1", "name": "ks-vcs9-mgmt"}]}

        async def fake_invoke(op_id, query=None, **kw):
            return {"ok": True, "data": kinds.get((query or {}).get("resourceKind"), [])}

        async def no_props(ids, keys):
            return {}
        svc.invoke_api = fake_invoke
        svc._latest_props = no_props
        return asyncio.run(svc._backup_query(q, None))["reply"]

    def test_a_backup_component_asked_without_records_is_said_in_the_first_line(self):
        # "SDDC Manager 백업 상태" 가 SDDC 행 없이 NSX·vCenter 표를 받았고,
        # "vCenter 와 SDDC Manager 백업" 은 SDDC 를 말없이 뺐다.
        reply = self._backup("SDDC Manager 백업 상태")
        self.assertTrue(reply.splitlines()[0].startswith("SDDC Manager 백업 기록 0건"), reply)
        self.assertNotIn("ks-nsx9-mgr", reply)
        self.assertNotIn("ks-vcs9-mgmt", reply)
        reply = self._backup("vCenter 와 SDDC Manager 백업")
        self.assertTrue(reply.splitlines()[0].startswith("SDDC Manager 백업 기록 0건"), reply)
        self.assertIn("ks-vcs9-mgmt", reply)
        self.assertNotIn("ks-nsx9-mgr", reply)
        # 아무 구성요소도 말하지 않으면 전과 같다.
        self.assertNotIn("백업 기록 0건(no backup", self._backup("관리 컴포넌트 마지막 백업 시각은?"))
        # 행 고르기 단계에서도: 물은 구성요소(SDDC Manager)의 행이 0개면 다른 구성요소 표로 되돌리지
        # 않는다. (test_all_or_none_named_keeps_the_table 에 있던 것을 여기로 옮겼다 -- 그 테스트 이름은
        # "모두/아무것도 말하지 않으면 표를 그대로" 이고, 이것은 좁히는 경우다.)
        rows = [{"구성요소": c, "마지막 백업(KST)": "-"} for c in ("NSX Manager", "vCenter", "VCF Operations")]
        self.assertEqual(ToolService._backup_rows_asked("SDDC Manager 백업", rows), ([], True))

    def test_operations_followed_by_a_place_particle_is_where_you_ask_not_what_you_ask_about(self):
        # QA 2026-10-16 2차: "ops 에서 백업 상태" 가 "VCF Operations 백업 기록 0건" 한 줄만 받고 vCenter·NSX
        # 행이 사라졌고, "Operations 에서 vCenter 백업 상태 보여줘" 에는 묻지 않은 Ops 0건 줄이 붙었다.
        reply = self._backup("ops 에서 백업 상태")
        self.assertNotIn("VCF Operations 백업 기록 0건", reply)
        self.assertIn("ks-nsx9-mgr", reply)
        self.assertIn("ks-vcs9-mgmt", reply)
        reply = self._backup("Operations 에서 vCenter 백업 상태 보여줘")
        self.assertNotIn("VCF Operations 백업 기록 0건", reply)
        self.assertTrue(reply.splitlines()[0].startswith("vCenter 백업:"), reply)
        self.assertNotIn("ks-nsx9-mgr", reply)
        reply = self._backup("NSX 백업은 VCF Ops에서의 기록으로 보여줘")
        self.assertNotIn("VCF Operations 백업 기록 0건", reply)
        self.assertNotIn("ks-vcs9-mgmt", reply)
        # 조사 없이 Ops 를 말하면 여전히 구성요소다.
        self.assertEqual(ToolService._backup_components_asked("VCF Operations 의 백업 상태"), {"VCF Operations"})

    def test_ops_backup_without_ops_records_says_so_and_still_shows_the_other_components(self):
        # QA 2026-10-16 2차: "VCF Ops 백업 상태", "Ops 백업 상태 알려줘" 가 "VCF Operations 백업 기록 0건"
        # 한 줄만 받았다. Ops 행이 없으면 0건을 첫 줄에 적고 다른 구성요소의 기록이라고 밝혀 표를 붙인다.
        for q in ("VCF Ops 백업 상태", "Ops 백업 상태 알려줘"):
            with self.subTest(q):
                reply = self._backup(q)
                first = reply.splitlines()[0]
                self.assertTrue(first.startswith("VCF Operations 백업 기록 0건"), reply)
                self.assertIn("다른 구성요소", first)
                self.assertIn("ks-nsx9-mgr", reply)
                self.assertIn("ks-vcs9-mgmt", reply)

    def test_ops_backup_with_ops_rows_is_narrowed_to_them(self):
        rows = [{"구성요소": c, "마지막 백업(KST)": "-"} for c in ("NSX Manager", "vCenter", "VCF Operations")]
        picked, narrowed = ToolService._backup_rows_asked("Ops 백업 상태 알려줘", rows)
        self.assertEqual(([r["구성요소"] for r in picked], narrowed), (["VCF Operations"], True))

    def test_the_backup_table_shown_for_ops_fits_the_cap_and_says_how_many_are_shown(self):
        svc = service([])
        many = [{"id": f"v{i}", "name": f"ks-vcenter-{i:03d}.rainbow.lab"} for i in range(60)]

        async def fake_invoke(op_id, query=None, **kw):
            return {"ok": True, "data": many if (query or {}).get("resourceKind") == "VMwareAdapter Instance" else []}

        async def no_props(ids, keys):
            return {}
        svc.invoke_api = fake_invoke
        svc._latest_props = no_props
        out = asyncio.run(svc._backup_query("Ops 백업 상태 알려줘", None))
        self.assertLessEqual(wire_len(out), 2800)
        self.assertIn("/60)", out["reply"].splitlines()[0])

    # -- vSAN resync (2차) --------------------------------------------------------------------------
    def test_vsan_sync_questions_are_resync_but_time_sync_is_not(self):
        # QA 2026-10-16 2차: 맨 "동기화" 를 빼자 resync 질문이 처리하지 못함으로 떨어졌다.
        def route(q):
            svc = service([])

            async def vsan(*a, **k):
                return {"route": "vsan"}
            svc._vsan_query = vsan
            return asyncio.run(svc.query(request=q)).get("route")
        for q in ("vSAN 동기화 진행 중인 객체 있어?", "vSAN 객체 동기화 상태", "vSAN 동기화 남은 데이터",
                  "vsan 동기화 현황", "vSAN 동기화 남은 시간", "vSAN 재동기화 시간"):
            with self.subTest(q):
                self.assertEqual(route(q), "vsan")
        for q in ("vSAN 호스트 시간 동기화 상태", "vsan 클러스터 NTP 동기화", "vSAN 호스트 time 동기화",
                  "vsan chrony 동기화"):
            with self.subTest(q):
                self.assertNotEqual(route(q), "vsan")

    # -- 3차 -------------------------------------------------------------------------------------
    def test_how_long_a_vsan_resync_takes_is_a_resync_question_not_a_clock_question(self):
        # QA 2026-10-16 3차: "남은 시간" 만 시각 낱말에서 빠져 있어 "완료 예상 시간", "소요 시간",
        # "얼마나 시간 걸려?" 가 처리하지 못함으로 떨어졌다.
        ask = service([])._asks_vsan_usage_or_resync
        for q in ("vSAN 동기화 완료 예상 시간", "vSAN 동기화 소요 시간", "vSAN 동기화 얼마나 시간 걸려?",
                  "vSAN 동기화 시간이 얼마나 걸리나", "vSAN 동기화 남은 시간"):
            with self.subTest(q):
                self.assertTrue(ask(q))
        for q in ("vSAN 호스트 시간 동기화 상태", "vsan 클러스터 NTP 동기화", "vSAN 호스트 time 동기화"):
            with self.subTest(q):
                self.assertFalse(ask(q))

    def test_sddc_manager_followed_by_a_place_particle_is_where_you_ask_not_what_you_ask_about(self):
        # QA 2026-10-16 3차: "SDDC Manager 에서 vCenter 백업 상태" 에 묻지 않은 "SDDC Manager 백업 기록 0건"
        # 이 첫 줄로 붙었다. Ops 에 쓰는 조사 규칙을 SDDC Manager 에도 쓴다.
        reply = self._backup("SDDC Manager 에서 vCenter 백업 상태")
        self.assertNotIn("SDDC Manager 백업 기록 0건", reply)
        self.assertTrue(reply.splitlines()[0].startswith("vCenter 백업:"), reply)
        asked = ToolService._backup_components_asked
        for q in ("SDDC 매니저에서 vCenter 백업", "sddc 에서 vcenter 백업", "SDDC Manager 에서의 vCenter 백업",
                  "SDDC Manager 에서는 vCenter 백업", "SDDC Manager 에 vCenter 백업", "SDDC Manager 로 vCenter 백업"):
            with self.subTest(q):
                self.assertEqual(asked(q), {"vCenter"})
        # 조사 없이 말하면 여전히 구성요소다.
        self.assertEqual(asked("SDDC Manager 백업 상태"), {"SDDC Manager"})
        self.assertEqual(asked("vCenter 와 SDDC Manager 백업"), {"vCenter", "SDDC Manager"})

    # -- 오류 문구 --------------------------------------------------------------------------------
    def test_operations_errors_do_not_mention_vcenter(self):
        from product_mcp import tools as T
        from product_mcp.invoker import Policy, PolicyError
        from product_mcp.spec_index import Operation
        for status in (400, 403, 404, 500, 502):
            with self.subTest(status=status):
                self.assertNotIn("vCenter", T._error_hint(status))
                self.assertNotIn("vpxd", T._error_hint(status))
        op = Operation(op_id="x", method="delete", path="/suite-api/api/resources/{id}", spec_name="s")
        for policy in (Policy(read_only=True), Policy(read_only=False)):
            with self.subTest(read_only=policy.read_only):
                with self.assertRaises(PolicyError) as ctx:
                    policy.check(op, False)
                self.assertNotIn("vCenter", str(ctx.exception))
                self.assertIn("VCF Operations", str(ctx.exception))


class TestAnswerShapeKeepsWhatTheNumbersNeed(unittest.TestCase):
    """관리자 QA (2026-10-20, #16 앞뒤로 259문): 항목/값 표를 없애며 분모·조건·합계·근거가 함께 사라졌다."""

    def _alerts(self, kinds, per=1):
        return [{"alertId": f"a{k}-{i}", "alert": f"Alert definition number {k:03d} with a fairly long name",
                 "criticality": "WARNING", "status": "ACTIVE" if i == 0 and k < 2 else "CANCELED",
                 "resourceId": "h1", "startTimeUTC": _kst_ms(10, 20, 12, 0)} for k in range(kinds) for i in range(per)]

    def _summary(self, alerts, request="이번 주 알림 요약", budget=None, fix=False):
        svc = service([])

        async def fake_invoke(op_id, query=None, body=None, **kw):
            return {"ok": True, "data": alerts}
        svc.invoke_api = fake_invoke
        op = type("Op", (), {"op_id": "post_suite_api_api_alerts_query"})()
        body = {"activeOnly": False,
                "startTimeRange": {"startTime": _kst_ms(10, 13, 18, 0), "endTime": _kst_ms(10, 20, 18, 0)}}
        return asyncio.run(svc._alert_summary(request, op, body, budget, fix=fix))

    def test_the_alert_totals_stay_on_the_first_line(self):
        first = self._summary(self._alerts(3, per=2))["reply"].splitlines()[0]
        self.assertIn("알람 6건(진행 중 2건, 해소 4건)", first)

    def test_a_cut_alert_table_counts_kinds_not_alerts(self):
        # "알람 80건이 있습니다. 나머지 44건은 '나머지 보여줘' 로" -- 44 는 알림 종류 수였다.
        out = self._summary(self._alerts(67, per=1) + self._alerts(13, per=1)[:13], budget=2800)
        first = out["reply"].splitlines()[0]
        self.assertRegex(first, r"알람 종류\(kinds\) 67개 중 \d+개 표시\. 나머지 \d+개는 '나머지 보여줘'")
        self.assertNotRegex(first, r"나머지 \d+건")

    def test_asking_for_the_fix_says_where_the_fix_is(self):
        first = self._summary(self._alerts(2), request="이번 주 발생한 알림과 해결 방법 알려줘",
                              fix=True)["reply"].splitlines()[0]
        self.assertIn("해결 방법: 알림별 Operations 권고는 아래 추천 질문", first)
        self.assertIn("'-' = 같은 제목 KB 없음", first)

    def test_the_denominator_condition_basis_and_backup_target_are_kept(self):
        svc = service([])
        head = "ESXi 호스트 CPU 사용률 지난 24시간(last 24 hours) 최대값(max) 80.0% 초과 0개입니다."
        line = svc._reply_with_info(head, [("지표(Metric)", "cpu / usage_average"),
                                           ("대상(Objects)", "ESXi 호스트 4개"),
                                           ("조건(Condition)", "최대값(max) 80.0% 초과(over)"),
                                           ("상태(Status)", "")], [])
        # 2026-10-21: 대상 줄은 "대상:" 으로 쓴다 -- "대상(Objects) VM 66개 (…)" 는 괄호가 겹쳐 읽기 어려웠다.
        self.assertIn(" — 대상: ESXi 호스트 4개", line)
        self.assertNotIn("대상(Objects)", line)
        self.assertNotIn("조건(Condition)", line)              # the head already says it, glosses aside
        self.assertIn("조건(Condition) 평균(avg) 5.0% 미만", svc._reply_with_info(
            "VM 16개입니다.", [("조건(Condition)", "평균(avg) 5.0% 미만(under)")], []))
        self.assertNotIn("cpu / usage_average", line)        # the Korean metric name is in the head
        self.assertNotIn("상태(Status)", line)               # empty values are not written
        # "30개 중 16개 표시" already has the count.
        self.assertNotIn("대상", svc._reply_with_info("VM 30개 중 16개 표시", [("대상(Objects)", "VM 30개")], []))
        self.assertIn("기준(Basis) Operations 용량 예측",
                      svc._reply_with_info("메모리 20일 후 부족 예상", [("기준(Basis)", "Operations 용량 예측(Capacity forecast)")], []))
        self.assertIn("VCF external SFTP backup ks-vcf9 true",
                      svc._reply_with_info("백업 기록 0건입니다.", [("VCF external SFTP backup", "ks-vcf9 true")], []))
        # The total account count stays out: gemma copied it as the expiring count (2026-10-12).
        self.assertNotIn("전체 계정", svc._reply_with_info("만료 임박 계정 1개입니다.", [("전체 계정(Accounts)", "27개")], []))

    def test_decrease_words_are_not_read_as_the_busiest(self):
        from product_mcp.tools import ToolService
        for q in ("지난주 대비 이번 주 CPU 사용률이 줄고 있는 호스트", "지난주 대비 이번 주 CPU 사용률이 급락한 호스트",
                  "지난주 대비 이번 주 CPU 다운된 호스트", "지난주 대비 이번 주 CPU 사용률 빠진 호스트",
                  "지난주 대비 이번 주 가장 조용해진 호스트", "least busy host this week vs last week"):
            with self.subTest(q=q):
                self.assertTrue(ToolService._asks_decrease(q, "cpu|usage_average"))
        for q in ("지난주 대비 이번 주 가장 바빠진 호스트", "지난주 대비 이번 주 호스트 다운타임 늘어난 곳",
                  "지난주 대비 이번 주 CPU 안 떨어진 호스트"):
            with self.subTest(q=q):
                self.assertFalse(ToolService._asks_decrease(q, "cpu|usage_average"))
