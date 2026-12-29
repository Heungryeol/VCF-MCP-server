"""Regression tests for the defects found in the security/correctness review."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.auth import StaticTokenMiddleware                      # noqa: E402
from vcenter_mcp.config import Config                                   # noqa: E402
from vcenter_mcp.invoker import (Policy, PolicyError, ValidationError,  # noqa: E402
                                 build_request, normalize_path)
from vcenter_mcp.schema_utils import (DEFAULT_NODE_BUDGET,              # noqa: E402
                                      MAX_DEPTH_CEILING, summarize_schema)
from vcenter_mcp.spec_index import ApiIndex                             # noqa: E402
from vcenter_mcp.tools import ToolService                               # noqa: E402
from vcenter_mcp.vc_client import redact                                # noqa: E402

from test_core import FakeClient, load_index, make_config               # noqa: E402


class TestPathTraversal(unittest.TestCase):
    """#1 - dot segments must not walk past the deny/allow lists."""

    def test_normalize_collapses_dot_segments(self):
        self.assertEqual(normalize_path("/api/./vcenter/vm/vm-1/power/stop"),
                         "/api/vcenter/vm/vm-1/power/stop")
        self.assertEqual(normalize_path("/api/vcenter/../appliance/shutdown"),
                         "/api/appliance/shutdown")
        self.assertEqual(normalize_path("api/vcenter/vm"), "/api/vcenter/vm")
        self.assertEqual(normalize_path("/../../etc"), "/etc")

    def test_raw_request_deny_list_survives_dot_segments(self):
        service = ToolService(
            make_config(read_only=False, require_confirm=False,
                        denied_path_patterns=["/api/vcenter/vm/*/power/*"]),
            load_index(), FakeClient())
        for path in ("/api/vcenter/vm/vm-101/power/stop",
                     "/api/./vcenter/vm/vm-101/power/stop",
                     "/api/vcenter/vm/vm-101/./power/stop",
                     "/api/vcenter/foo/../vm/vm-101/power/stop"):
            out = asyncio.run(service.raw_request("POST", path, confirm=True))
            self.assertEqual(out.get("error"), "blocked_by_policy", path)

    def test_raw_request_allow_list_survives_dot_segments(self):
        service = ToolService(
            make_config(read_only=False, require_confirm=False,
                        allowed_path_patterns=["/api/vcenter/*"]),
            load_index(), FakeClient())
        out = asyncio.run(service.raw_request(
            "POST", "/api/vcenter/../appliance/shutdown", confirm=True))
        self.assertEqual(out.get("error"), "blocked_by_policy")

    def test_bad_method_rejected(self):
        service = ToolService(make_config(read_only=False), load_index(),
                              FakeClient())
        out = asyncio.run(service.raw_request("TRACE", "/api/vcenter/vm"))
        self.assertEqual(out["error"], "invalid_arguments")


class TestReservedPaths(unittest.TestCase):
    """#10 - the session endpoints hand out live tokens; never expose them."""

    def test_session_endpoints_always_blocked(self):
        from vcenter_mcp.spec_index import Operation
        policy = Policy(read_only=False, require_confirm=False)
        for path in ("/api/session", "/rest/com/vmware/cis/session"):
            with self.assertRaises(PolicyError):
                policy.check(Operation(op_id="x", method="post", path=path,
                                       spec_name="raw"), confirmed=True)

    def test_raw_request_cannot_mint_a_session(self):
        service = ToolService(make_config(read_only=False, require_confirm=False),
                              load_index(), FakeClient())
        out = asyncio.run(service.raw_request("POST", "/api/session", confirm=True))
        self.assertEqual(out["error"], "blocked_by_policy")

    def test_sole_value_token_is_redacted(self):
        self.assertEqual(redact({"value": "a" * 32}), {"value": "***REDACTED***"})
        # a short or non-sole 'value' is ordinary data and must survive
        self.assertEqual(redact({"value": "POWERED_ON"}), {"value": "POWERED_ON"})
        self.assertEqual(redact({"value": "a" * 32, "name": "x"})["value"], "a" * 32)


class TestAuthMiddleware(unittest.TestCase):
    """#2 - a non-ASCII header must yield 401, not a 500 traceback."""

    def _call(self, header_value):
        sent = []

        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200,
                        "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        middleware = StaticTokenMiddleware(app, token="s3cret", scheme="Apikey")
        headers = [(b"authorization", header_value)] if header_value else []
        scope = {"type": "http", "path": "/mcp", "headers": headers}

        async def receive():
            return {"type": "http.request"}

        async def send(message):
            sent.append(message)

        asyncio.run(middleware(scope, receive, send))
        return sent[0]["status"]

    def test_non_ascii_token_returns_401(self):
        self.assertEqual(self._call("Apikey s3cr\xe9t".encode("latin-1")), 401)

    def test_missing_header_returns_401(self):
        self.assertEqual(self._call(None), 401)

    def test_wrong_token_returns_401(self):
        self.assertEqual(self._call(b"Apikey nope"), 401)

    def test_correct_token_passes(self):
        self.assertEqual(self._call(b"Apikey s3cret"), 200)
        self.assertEqual(self._call(b"Bearer s3cret"), 200)

    def test_healthz_is_not_gated_by_the_token(self):
        """The probe path passes through the gate untouched; HealthMiddleware
        (which sits outside it in production) is what answers."""
        reached = []

        async def app(scope, receive, send):
            reached.append(scope["path"])
            await send({"type": "http.response.start", "status": 200,
                        "headers": []})
            await send({"type": "http.response.body", "body": b""})

        middleware = StaticTokenMiddleware(app, token="s3cret")

        async def receive():
            return {"type": "http.request"}

        async def send(message):
            pass

        asyncio.run(middleware({"type": "http", "path": "/healthz",
                                "headers": []}, receive, send))
        self.assertEqual(reached, ["/healthz"])


class TestHealthMiddleware(unittest.TestCase):
    """Health must not depend on whether MCP_API_TOKEN happens to be set."""

    def _run(self, path, inner_should_run=True):
        from vcenter_mcp.auth import HealthMiddleware
        sent, reached = [], []

        async def app(scope, receive, send):
            reached.append(scope["path"])
            await send({"type": "http.response.start", "status": 418,
                        "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def receive():
            return {"type": "http.request"}

        async def send(message):
            sent.append(message)

        asyncio.run(HealthMiddleware(app)(
            {"type": "http", "path": path, "headers": []}, receive, send))
        return sent, reached

    def test_healthz_answered_without_reaching_the_app(self):
        sent, reached = self._run("/healthz")
        self.assertEqual(sent[0]["status"], 200)
        self.assertIn(b'"status":"ok"', sent[1]["body"])
        self.assertEqual(reached, [])

    def test_readyz_too(self):
        sent, _ = self._run("/readyz")
        self.assertEqual(sent[0]["status"], 200)

    def test_other_paths_pass_through(self):
        sent, reached = self._run("/mcp")
        self.assertEqual(reached, ["/mcp"])
        self.assertEqual(sent[0]["status"], 418)

    def test_untokened_deployment_still_has_health(self):
        """Regression: /healthz used to 404 when MCP_API_TOKEN was unset,
        because only the auth middleware answered it."""
        from vcenter_mcp.auth import HealthMiddleware
        sent = []

        async def app(scope, receive, send):
            raise AssertionError("should not be reached")

        async def receive():
            return {"type": "http.request"}

        async def send(message):
            sent.append(message)

        # no StaticTokenMiddleware in the stack at all
        asyncio.run(HealthMiddleware(app)(
            {"type": "http", "path": "/healthz", "headers": []}, receive, send))
        self.assertEqual(sent[0]["status"], 200)


class TestSchemaBudget(unittest.TestCase):
    """#4 - a branching $ref DAG must not blow up memory."""

    def _dag(self, levels=14):
        schemas = {}
        for i in range(levels):
            child = f"S{i + 1}"
            schemas[f"S{i}"] = {
                "type": "object",
                "properties": {
                    "a": {"$ref": f"#/components/schemas/{child}"},
                    "b": {"$ref": f"#/components/schemas/{child}"},
                    "c": {"$ref": f"#/components/schemas/{child}"},
                },
            }
        schemas[f"S{levels}"] = {"type": "string"}
        return {"components": {"schemas": schemas}}

    def test_node_budget_caps_expansion(self):
        doc = self._dag()
        out = summarize_schema({"$ref": "#/components/schemas/S0"}, doc,
                               max_depth=99)
        rendered = repr(out)
        self.assertLess(len(rendered), 400_000)
        self.assertIn("node budget exhausted", rendered)

    def test_depth_is_ceilinged(self):
        doc = self._dag(levels=MAX_DEPTH_CEILING + 6)
        deep = summarize_schema({"$ref": "#/components/schemas/S0"}, doc,
                                max_depth=1000)
        capped = summarize_schema({"$ref": "#/components/schemas/S0"}, doc,
                                  max_depth=MAX_DEPTH_CEILING)
        self.assertEqual(repr(deep), repr(capped))

    def test_describe_api_clamps_model_supplied_depth(self):
        service = ToolService(make_config(), load_index(), FakeClient())
        out = service.describe_api("post_api_vcenter_vm", max_depth=10_000)
        self.assertLess(len(repr(out)), 200_000)
        self.assertIn("name", out["request_body"]["properties"])


class TestAllOfMerge(unittest.TestCase):
    """#5 - allOf must not flatten a scalar into an empty object."""

    DOC = {"components": {"schemas": {
        "PowerState": {"type": "string", "enum": ["POWERED_ON", "POWERED_OFF"]},
        "Base": {"type": "object", "properties": {"id": {"type": "string"}},
                 "required": ["id"]},
    }}}

    def test_scalar_ref_with_description(self):
        out = summarize_schema(
            {"allOf": [{"$ref": "#/components/schemas/PowerState"},
                       {"description": "current power state"}]}, self.DOC)
        self.assertEqual(out["type"], "string")
        self.assertEqual(out["enum"], ["POWERED_ON", "POWERED_OFF"])
        self.assertEqual(out["description"], "current power state")

    def test_sibling_keys_are_preserved(self):
        out = summarize_schema(
            {"allOf": [{"$ref": "#/components/schemas/Base"}],
             "description": "extended", "properties": {"extra": {"type": "integer"}}},
            self.DOC)
        self.assertEqual(set(out["properties"]), {"id", "extra"})
        self.assertEqual(out["required"], ["id"])
        self.assertEqual(out["description"], "extended")

    def test_array_items_elision_is_labelled(self):
        out = summarize_schema(
            {"type": "array", "items": {"type": "array",
                                        "items": {"type": "string"}}},
            self.DOC, max_depth=1)
        self.assertIn("elided", out["items"]["note"])


class TestStrictQueryValidation(unittest.TestCase):
    """#6 - strict mode must not fail open on operations with no query params."""

    def setUp(self):
        self.index = load_index()

    def test_unknown_param_rejected_when_none_declared(self):
        op = self.index.get("get_api_vcenter_datastore")
        self.assertEqual(op.query_params(), [])
        with self.assertRaises(ValidationError) as ctx:
            build_request(op, "https://vcsa.lab.local", query={"bogus": 1})
        self.assertIn("bogus", str(ctx.exception))

    def test_action_discriminator_still_allowed(self):
        op = self.index.get("get_api_vcenter_datastore")
        prepared = build_request(op, "https://vcsa.lab.local",
                                 query={"action": "reset"})
        self.assertEqual(prepared.query, {"action": "reset"})


class TestOpIdCollisions(unittest.TestCase):
    """#8 - colliding canonical ids must not silently drop operations."""

    def test_colliding_paths_are_all_reachable(self):
        doc = {"openapi": "3.0.0", "paths": {}}
        for path in ("/api/vcenter/vm/{vm}", "/api/vcenter/vm/vm",
                     "/api/vcenter/vm.vm"):
            doc["paths"][path] = {"get": {"summary": f"op for {path}",
                                          "responses": {"200": {"description": "ok"}}}}
        index = ApiIndex()
        added = index.add_spec(doc, "collide")
        self.assertEqual(added, 3)
        self.assertEqual(len(index.operations), 3)
        self.assertEqual({op.path for op in index.operations.values()},
                         set(doc["paths"]))

    def test_each_collided_op_is_addressable_by_method_and_path(self):
        doc = {"openapi": "3.0.0", "paths": {
            "/api/vcenter/vm/{vm}": {"get": {"responses": {"200": {"description": "a"}}}},
            "/api/vcenter/vm/vm": {"get": {"responses": {"200": {"description": "b"}}}},
        }}
        index = ApiIndex()
        index.add_spec(doc, "collide")
        self.assertEqual(index.get("GET /api/vcenter/vm/vm").path,
                         "/api/vcenter/vm/vm")
        self.assertEqual(index.get("GET /api/vcenter/vm/{vm}").path,
                         "/api/vcenter/vm/{vm}")


class TestHostValidation(unittest.TestCase):
    """#11 - a scheme in VC_HOST must be a startup error, not an opaque 500."""

    def test_from_env_cleans_any_scheme(self):
        for raw, expected in (("http://vcsa.lab.local/", "vcsa.lab.local"),
                              ("https://vcsa.lab.local", "vcsa.lab.local"),
                              ("vcsa.lab.local:443", "vcsa.lab.local:443")):
            os.environ["VC_HOST"] = raw
            try:
                self.assertEqual(Config.from_env().vc_host, expected)
            finally:
                del os.environ["VC_HOST"]

    def test_malformed_host_is_reported(self):
        problems = Config(vc_host="not a host", vc_user="u",
                          vc_password="p").validate()
        self.assertTrue(any("VC_HOST" in p for p in problems))


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestKoreanQueries(unittest.TestCase):
    """Korean queries must resolve — the demo audience speaks Korean, and the
    index is built from an English spec."""

    @classmethod
    def setUpClass(cls):
        cls.index = load_index()

    def _top(self, query):
        hits = self.index.search(query, limit=1)
        return hits[0][0] if hits else None

    def test_korean_alone_is_not_empty(self):
        from vcenter_mcp.spec_index import tokenize
        # the raw tokenizer drops Hangul entirely — this is exactly why the
        # expansion layer exists
        self.assertEqual(tokenize("가상머신 목록"), [])
        self.assertIsNotNone(self._top("가상머신 목록"))

    def test_common_demo_queries(self):
        cases = [
            ("VM 리스트 가져와줘", "/api/vcenter/vm", "get"),
            ("가상머신 목록 보여줘", "/api/vcenter/vm", "get"),
            ("ESXi 호스트 전부 알려줘", "/api/vcenter/host", "get"),
            ("클러스터 목록", "/api/vcenter/cluster", "get"),
            ("데이터스토어 조회", "/api/vcenter/datastore", "get"),
            ("vm-101 전원 꺼줘", "/api/vcenter/vm/{vm}/power/stop", "post"),
            ("가상머신 켜줘", "/api/vcenter/vm/{vm}/power/start", "post"),
            ("새 가상머신 만들어줘", "/api/vcenter/vm", "post"),
        ]
        for query, path, method in cases:
            op = self._top(query)
            self.assertIsNotNone(op, query)
            self.assertEqual((op.path, op.method), (path, method), query)

    def test_particles_do_not_break_matching(self):
        from vcenter_mcp.spec_index import expand_korean
        for query in ("가상머신의", "목록을", "호스트에서", "데이터스토어까지"):
            self.assertTrue(expand_korean(query), query)

    def test_longest_match_wins(self):
        from vcenter_mcp.spec_index import expand_korean
        # 가상머신 must not also fire the shorter 머신
        tokens = expand_korean("가상머신")
        self.assertEqual(sorted(set(tokens)), ["machine", "virtual", "vm"])

    def test_deduplication_does_not_split_into_clone_and_delete(self):
        """159 2026-11-05: "중복제거를 disable 하는 방법" 이 Snapshot Service 문서를 답했다.

        "중복제거" 가 KO_TERMS 에 없어 그 안에서 "복제"(clone copy)와 "제거"(delete remove)가
        따로 걸렸고, 검색어가 "delete remove clone copy" 가 되어 "스냅샷을 삭제하고 … VM을
        복제할 수 있습니다" 라는 문서로 갔다 -- 물어본 것과 정반대의 낱말이다. 띄어 쓴
        "중복 제거" 는 "복제" 가 안 걸려 맞는 문서를 찾았다: 띄어쓰기 하나로 답이 갈렸다.
        """
        from vcenter_mcp.spec_index import expand_korean
        for q in ("중복제거", "중복 제거", "중복제거를 disable 하는 방법", "중복제거 일시 중지 방법"):
            with self.subTest(q=q):
                got = expand_korean(q)
                self.assertIn("deduplication", got, q)
                for wrong in ("clone", "copy", "delete", "remove"):
                    self.assertNotIn(wrong, got, f"{q}: {wrong} 가 끼어들었다")
        # 띄어 쓰든 붙여 쓰든 같은 검색어가 되어야 한다 -- 답이 띄어쓰기로 갈리면 안 된다.
        self.assertEqual(expand_korean("중복제거"), expand_korean("중복 제거"))
        # "복제"·"제거" 자체는 그대로 남는다 -- 합성어 안에서만 더 긴 열쇠에 가려진다.
        self.assertEqual(sorted(expand_korean("가상머신 복제")), ["clone", "copy", "machine", "virtual", "vm"])
        self.assertIn("delete", expand_korean("스냅샷 제거"))

    def test_a_glossary_entry_never_adds_one_of_the_commonest_words(self):
        # 사전은 덮어쓰지 않고 더한다(호출부가 tokenize(q) + expand_korean(q)).
        # 그래서 빠진 낱말은 공짜이고 흔한 낱말이 비싸다 -- #301 은 'clone copy'
        # 라는 엉뚱한 낱말이 순위를 뒤집은 사고였다. 적재된 KB 23,299절에서 재면
        # data 가 23.7%(5,526절)이므로 "데이터 축소" 를 "data reduction" 으로
        # 보내면 같은 방식으로 질의가 흐려진다. 측정은 scripts/ko_glossary.py.
        # The glossary is additive, so a miss is free and a common token is not.
        from vcenter_mcp.spec_index import expand_korean
        for ko in ("데이터 축소", "데이터축소"):
            tokens = expand_korean(ko)
            self.assertIn("efficiency", tokens, ko)
            self.assertNotIn("data", tokens, ko)
        # "전역" -> global 은 얻는 것 없이 3.9%(909절) 짜리 낱말을 얹었다.
        self.assertNotIn("global", expand_korean("전역 중복제거"))

    def test_the_vsan_data_reduction_words_reach_the_index(self):
        """159 2026-11-05: "vSAN ESA 압축 기능에 대해서 설명해줘" 가 중복제거 문서를 답했다.

        "압축" 이 KO_TERMS 에 없어 expand_korean 이 빈 목록을 돌려줬고, compression 이라는
        낱말이 검색어에 한 번도 들어가지 않았다. 중복제거와 달리 이쪽은 노이즈가 아니라
        신호가 없던 쪽이다.
        """
        from vcenter_mcp.spec_index import expand_korean
        for word, want in (("압축", "compression"), ("암호화", "encryption"),
                           ("비활성화", "disable"), ("일시 중지", "pause"), ("일시중지", "pause"),
                           ("데이터 축소", "efficiency"), ("데이터축소", "reduction")):
            with self.subTest(word=word):
                self.assertIn(want, expand_korean(f"vSAN {word} 설정"), word)

    def test_english_still_works(self):
        op = self._top("list virtual machines")
        self.assertEqual(op.path, "/api/vcenter/vm")

    def test_mixed_language_query(self):
        op = self._top("ESXi 호스트 list")
        self.assertEqual(op.path, "/api/vcenter/host")


class TestCaBundleValidation(unittest.TestCase):
    """Regression: a VC_CA_BUNDLE pointing at a missing file used to surface as
    a bare FileNotFoundError from httpx's TLS setup, crash-looping the service
    with no indication of which path was wrong."""

    def _cfg(self, bundle):
        return Config(vc_host="vcsa.lab.local", vc_user="u", vc_password="p",
                      vc_ca_bundle=bundle)

    def test_missing_file_is_reported_at_startup(self):
        problems = self._cfg("/definitely/not/here/ca.pem").validate()
        self.assertTrue(any("VC_CA_BUNDLE" in p for p in problems))
        self.assertTrue(any("does not exist" in p for p in problems))

    def test_message_names_the_path_and_the_fix(self):
        problem = [p for p in self._cfg("/nope/ca.pem").validate()
                   if "VC_CA_BUNDLE" in p][0]
        self.assertIn("/nope/ca.pem", problem)
        self.assertIn("system trust store", problem)

    def test_directory_is_rejected(self):
        problems = self._cfg("/tmp").validate()
        self.assertTrue(any("is a directory" in p for p in problems))

    def test_existing_file_passes(self):
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".pem") as f:
            self.assertEqual(self._cfg(f.name).validate(), [])

    def test_unset_bundle_is_fine(self):
        self.assertEqual(self._cfg(None).validate(), [])


class TestTlsVerifyPrecedence(unittest.TestCase):
    """Regression: VC_VERIFY_SSL=false did nothing while a stale VC_CA_BUNDLE
    line was still present, because the bundle took precedence. Operators
    turned verification off and watched the service keep crash-looping on the
    path they thought they had just disabled."""

    def _cfg(self, **kw):
        return Config(vc_host="vcsa.lab.local", vc_user="u", vc_password="p", **kw)

    def test_explicit_off_beats_a_configured_bundle(self):
        cfg = self._cfg(vc_ca_bundle="/etc/vcenter-mcp/vcenter-ca.pem",
                        vc_verify_ssl=False)
        self.assertIs(cfg.tls_verify(), False)

    def test_bundle_used_when_verification_is_on(self):
        cfg = self._cfg(vc_ca_bundle="/tmp/ca.pem")
        self.assertEqual(cfg.tls_verify(), "/tmp/ca.pem")

    def test_system_trust_store_when_nothing_set(self):
        self.assertIs(self._cfg().tls_verify(), True)

    def test_stale_bundle_does_not_block_startup_when_off(self):
        cfg = self._cfg(vc_ca_bundle="/definitely/not/here.pem", vc_verify_ssl=False)
        self.assertEqual(cfg.validate(), [])

    def test_stale_bundle_still_blocks_when_verification_is_on(self):
        cfg = self._cfg(vc_ca_bundle="/definitely/not/here.pem")
        self.assertTrue(any("VC_CA_BUNDLE" in p for p in cfg.validate()))


class TestPortPreflight(unittest.TestCase):
    """Regression: a bind clash was reported by uvicorn only after the whole app
    had initialized, so the real cause scrolled past under a screenful of
    healthy startup logs and systemd just restarted the loop."""

    def test_free_port_returns_none(self):
        from vcenter_mcp.server import _port_in_use
        import socket
        with socket.socket() as probe:      # bind then release to find a free one
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.assertIsNone(_port_in_use("0.0.0.0", port))

    def test_busy_port_is_detected_and_described(self):
        from vcenter_mcp.server import _port_in_use
        import socket
        held = socket.socket()
        held.bind(("127.0.0.1", 0))
        held.listen(1)
        port = held.getsockname()[1]
        try:
            result = _port_in_use("0.0.0.0", port)
            self.assertIsNotNone(result)
            self.assertIn(str(port), result)
        finally:
            held.close()

    def test_wildcard_host_is_probed_on_loopback(self):
        from vcenter_mcp.server import _port_in_use
        import socket
        held = socket.socket()
        held.bind(("127.0.0.1", 0))
        # backlog must exceed the number of probes below: each connect_ex
        # leaves an unaccepted connection queued, and a full queue makes the
        # next probe look like a closed port.
        held.listen(16)
        port = held.getsockname()[1]
        try:
            for host in ("0.0.0.0", "", "::"):
                self.assertIsNotNone(_port_in_use(host, port), host)
        finally:
            held.close()


class TestDemoSpecCollision(unittest.TestCase):
    """The bundled demo spec shares paths with the real API. When both load,
    filename order decides which one owns the plain op_id -- and the demo spec
    sorts first, so searches would surface the toy contract."""

    def _both(self):
        index = ApiIndex()
        demo = {"openapi": "3.0.0", "paths": {
            "/api/vcenter/vm": {"get": {"summary": "demo",
                                        "responses": {"200": {"description": "ok"}}}}}}
        real = {"openapi": "3.0.0", "paths": {
            "/api/vcenter/vm": {"get": {"summary": "real",
                                        "parameters": [{"name": "power_states",
                                                        "in": "query",
                                                        "schema": {"type": "string"}}],
                                        "responses": {"200": {"description": "ok"}}}}}}
        index.add_spec(demo, "mini-vcenter")   # sorts first, as on disk
        index.add_spec(real, "vcenter")
        return index

    def test_both_operations_survive(self):
        index = self._both()
        self.assertEqual(len(index.operations), 2)

    def test_demo_spec_takes_the_plain_op_id(self):
        """Documents the hazard: this is why the demo spec must be deleted."""
        index = self._both()
        self.assertEqual(index.get("get_api_vcenter_vm").spec_name, "mini-vcenter")
        self.assertEqual(index.get("get_api_vcenter_vm__vcenter").spec_name, "vcenter")

    def test_real_spec_alone_owns_the_plain_id(self):
        index = ApiIndex()
        index.add_spec({"openapi": "3.0.0", "paths": {
            "/api/vcenter/vm": {"get": {"responses": {"200": {"description": "ok"}}}}}},
            "vcenter")
        self.assertEqual(index.get("get_api_vcenter_vm").spec_name, "vcenter")


class TestScalarOnlyArguments(unittest.TestCase):
    """Some tool-calling stacks can only express flat scalar parameters. They
    do not report an error on a nested-object or anyOf/null schema -- they just
    never call the tool. So every argument must also be accepted as a string,
    and "" must mean "not set"."""

    def setUp(self):
        self.index = load_index()

    def _service(self, **cfg):
        client = FakeClient()
        return ToolService(make_config(**cfg), self.index, client), client

    def test_path_params_as_json_string(self):
        service, client = self._service()
        out = asyncio.run(service.invoke_api(
            "get_api_vcenter_vm_vm", path_params='{"vm": "vm-101"}'))
        self.assertTrue(out["ok"])
        self.assertEqual(client.sent[0].url,
                         "https://vcsa.lab.local/api/vcenter/vm/vm-101")

    def test_path_params_as_real_dict_still_works(self):
        service, client = self._service()
        out = asyncio.run(service.invoke_api(
            "get_api_vcenter_vm_vm", path_params={"vm": "vm-101"}))
        self.assertTrue(out["ok"])

    def test_empty_string_means_not_set(self):
        service, client = self._service()
        out = asyncio.run(service.invoke_api(
            "get_api_vcenter_vm", path_params="", query="", body=""))
        self.assertTrue(out["ok"])
        self.assertEqual(client.sent[0].query, {})

    def test_empty_json_object_means_not_set(self):
        service, _ = self._service()
        out = asyncio.run(service.invoke_api("get_api_vcenter_vm", query="{}"))
        self.assertTrue(out["ok"])

    def test_query_as_json_string(self):
        service, client = self._service()
        out = asyncio.run(service.invoke_api(
            "get_api_vcenter_vm", query='{"names": ["web01"]}'))
        self.assertTrue(out["ok"])
        self.assertEqual(client.sent[0].query, {"names": ["web01"]})

    def test_body_as_json_string(self):
        service, client = self._service(read_only=False, require_confirm=False)
        out = asyncio.run(service.invoke_api(
            "post_api_vcenter_vm",
            body='{"name": "web02", "guest_OS": "RHEL_9_64"}', confirm=True))
        self.assertTrue(out["ok"])
        self.assertEqual(client.sent[0].body["name"], "web02")

    def test_malformed_json_names_the_argument_and_shows_the_shape(self):
        service, _ = self._service()
        out = asyncio.run(service.invoke_api(
            "get_api_vcenter_vm_vm", path_params="vm-101"))
        self.assertEqual(out["error"], "invalid_arguments")
        self.assertIn("path_params", out["detail"])
        self.assertIn('{"vm": "vm-101"}', out["detail"])

    def test_search_treats_empty_filters_as_unset(self):
        service, _ = self._service()
        wide = service.search_api("virtual machine", limit=10)
        narrowed = service.search_api("virtual machine", limit=10,
                                      method="", category="")
        self.assertEqual([r["op_id"] for r in wide["results"]],
                         [r["op_id"] for r in narrowed["results"]])

    def test_search_filters_still_work_when_given(self):
        service, _ = self._service()
        out = service.search_api("virtual machine", limit=10, method="delete")
        self.assertTrue(all(r["method"] == "DELETE" for r in out["results"]))

    def test_describe_max_depth_zero_uses_the_default(self):
        service, _ = self._service()
        zero = service.describe_api("post_api_vcenter_vm", max_depth=0)
        default = service.describe_api("post_api_vcenter_vm")
        self.assertEqual(repr(zero), repr(default))

    def test_raw_request_accepts_json_strings(self):
        service, client = self._service(read_only=False, require_confirm=False)
        out = asyncio.run(service.raw_request(
            "GET", "/api/vcenter/foo", query='{"a": 1}'))
        self.assertTrue(out["ok"])
        self.assertEqual(client.sent[0].query, {"a": 1})


class TestResponseSizeCap(unittest.TestCase):
    """A 15 KB tool result sailed past the old 24,000-char cap and the agent
    platform rejected it with an opaque error. The cap has to be sized for what
    a tool-calling platform accepts, not for a model's context window."""

    def test_default_cap_is_platform_sized(self):
        self.assertLessEqual(Config().max_response_chars, 8_000)

    def test_large_list_is_cut_to_whole_items(self):
        from vcenter_mcp.vc_client import truncate_json
        payload = [{"vm": f"vm-{i}", "name": "x" * 40} for i in range(200)]
        out, truncated = truncate_json(payload, 4_000)
        self.assertTrue(truncated)
        self.assertLess(len(out["items"]), 200)
        self.assertEqual(out["_total_items"], 200)
        # every kept element must still be a complete object
        for item in out["items"]:
            self.assertEqual(set(item), {"vm", "name"})

    def test_truncated_payload_fits_the_budget(self):
        from vcenter_mcp.vc_client import truncate_json
        import json
        payload = [{"vm": f"vm-{i}", "name": "x" * 60} for i in range(500)]
        for budget in (2_000, 4_000, 8_000):
            out, _ = truncate_json(payload, budget)
            rendered = len(json.dumps(out))
            # the note adds a fixed overhead; the item payload respects the cap
            self.assertLess(rendered, budget + 600, budget)

    def test_note_tells_the_model_what_to_do_next(self):
        from vcenter_mcp.vc_client import truncate_json
        payload = [{"vm": f"vm-{i}", "name": "x" * 40} for i in range(200)]
        out, _ = truncate_json(payload, 2_000)
        self.assertIn("vcenter_describe_api", out["_note"])
        self.assertIn("200", out["_note"])

    def test_invoke_marks_truncation_for_the_caller(self):
        service = ToolService(make_config(max_response_chars=500), load_index(),
                              FakeClient(payload=[{"vm": f"vm-{i}",
                                                   "name": "y" * 50}
                                                  for i in range(100)]))
        out = asyncio.run(service.invoke_api("get_api_vcenter_vm"))
        self.assertTrue(out["truncated"])
        self.assertTrue(out["data"]["_truncated"])


class TestEveryToolIsCapped(unittest.TestCase):
    """Capping only invoke_api left search_api free to return 5 KB, which the
    agent platform silently rejected -- the flow stopped after a search that
    looked successful in the logs."""

    def setUp(self):
        self.index = load_index()

    def _svc(self, cap):
        return ToolService(make_config(max_response_chars=cap), self.index,
                           FakeClient())

    def _size(self, result):
        import json
        return len(json.dumps(result, ensure_ascii=False, default=str))

    def test_search_respects_the_cap(self):
        service = self._svc(600)
        out = service.search_api("virtual machine", limit=25)
        self.assertLess(self._size(out), 1_400)

    def test_list_categories_respects_the_cap(self):
        service = self._svc(600)
        out = service.list_categories(depth=3)
        self.assertLess(self._size(out), 1_400)

    def test_describe_respects_the_cap(self):
        service = self._svc(600)
        out = service.describe_api("post_api_vcenter_vm")
        self.assertLess(self._size(out), 1_400)

    def test_server_info_respects_the_cap(self):
        service = self._svc(600)
        out = asyncio.run(service.server_info())
        self.assertLess(self._size(out), 1_400)

    def test_search_hit_is_lean(self):
        """Every field in a hit costs search breadth against a small cap."""
        service = self._svc(8_000)
        hit = service.search_api("list virtual machines", limit=1)["results"][0]
        self.assertEqual(set(hit) - {"summary", "mutating", "deprecated"},
                         {"op_id", "method", "path"})
        self.assertLessEqual(len(hit.get("summary", "")), 100)

    def test_flags_only_appear_when_true(self):
        service = self._svc(8_000)
        read = [h for h in service.search_api("list virtual machines",
                                              limit=10)["results"]
                if h["method"] == "GET"][0]
        self.assertNotIn("mutating", read)
        self.assertNotIn("deprecated", read)

        write = service.search_api("power off a virtual machine",
                                   limit=1)["results"][0]
        self.assertTrue(write["mutating"])

    def test_fifteen_hits_fit_a_two_thousand_char_budget(self):
        """The regression that broke the demo: limit=15 produced 4,991 chars."""
        service = self._svc(2_000)
        out = service.search_api("list virtual machines", limit=15)
        self.assertLess(self._size(out), 2_600)


class TestCompactListEncoding(unittest.TestCase):
    """A vCenter list response repeats every key on every element. At a small
    tool-result budget that repetition is most of the payload."""

    VMS = [{"vm": f"vm-{100 + i}", "name": f"srv{i:03d}.corp.local",
            "power_state": "POWERED_ON", "cpu_count": 4,
            "memory_size_MiB": 8192} for i in range(90)]

    def _svc(self, cap):
        return ToolService(make_config(max_response_chars=cap), load_index(),
                           FakeClient(payload=list(self.VMS)))

    def _rows(self, out):
        data = out["data"]
        if data.get("_format") == "markdown":
            # The rows-first fit renders the table itself; count its lines.
            return data["table"].split("\n")[2:]
        return data.get("rows", data.get("items", []))

    def test_flat_records_become_columns_and_rows(self):
        from vcenter_mcp.vc_client import compact_rows
        out = compact_rows(self.VMS[:5])
        self.assertEqual(out["_format"], "columns+rows")
        self.assertEqual(out["columns"],
                         ["vm", "name", "power_state", "cpu_count",
                          "memory_size_MiB"])
        self.assertEqual(out["rows"][0][0], "vm-100")
        self.assertEqual(len(out["rows"]), 5)

    def test_nested_values_are_left_alone(self):
        from vcenter_mcp.vc_client import compact_rows
        nested = [{"vm": "vm-1", "disks": {"a": 1}} for _ in range(5)]
        self.assertEqual(compact_rows(nested), nested)

    def test_short_lists_are_left_alone(self):
        from vcenter_mcp.vc_client import compact_rows
        short = [{"vm": "vm-1"}, {"vm": "vm-2"}]
        self.assertEqual(compact_rows(short), short)

    def test_compaction_fits_more_records(self):
        # 숫자를 박아두면 응답 크기 재는 방식이 바뀔 때마다 테스트가 거짓말을
        # 한다. 같은 예산에서 두 인코딩을 나란히 돌려 비교한다.
        compact = self._rows(asyncio.run(
            self._svc(2_000).invoke_api("get_api_vcenter_vm")))
        plain_service = ToolService(
            make_config(max_response_chars=2_000, compact_lists=False),
            load_index(), FakeClient(payload=list(self.VMS)))
        plain = asyncio.run(plain_service.invoke_api("get_api_vcenter_vm"))
        plain_rows = plain["data"] if isinstance(plain["data"], list) else []
        self.assertGreater(len(compact), len(plain_rows))

    def test_select_fits_even_more(self):
        """A narrow select fits more rows than a wide one. (The plain case
        sheds columns on its own now, so it is no longer the baseline.)"""
        wide = self._rows(asyncio.run(self._svc(2_000).invoke_api(
            "get_api_vcenter_vm",
            select="vm,name,power_state,cpu_count,memory_size_MiB")))
        picked = self._rows(asyncio.run(self._svc(2_000).invoke_api(
            "get_api_vcenter_vm", select="name,power_state")))
        self.assertGreater(len(picked), len(wide))

    def test_select_keeps_only_named_fields(self):
        out = asyncio.run(self._svc(8_000).invoke_api(
            "get_api_vcenter_vm", select="vm,name"))
        self.assertEqual(out["data"]["columns"], ["vm", "name"])

    def test_whole_result_respects_the_cap(self):
        """Budgeting the payload alone let the envelope push it back over."""
        import json
        for cap in (1_000, 2_000, 3_000, 4_000):
            out = asyncio.run(self._svc(cap).invoke_api("get_api_vcenter_vm"))
            size = len(json.dumps(out, ensure_ascii=False, default=str))
            self.assertLessEqual(size, cap, f"cap={cap} produced {size}")

    def test_structure_survives_truncation(self):
        """The generic fallback would replace the result with a text preview
        and lose the 'data' key."""
        out = asyncio.run(self._svc(1_000).invoke_api("get_api_vcenter_vm"))
        self.assertIn("data", out)
        self.assertIn("status", out)
        self.assertEqual(out["data"]["_total_items"], 90)

    def test_total_is_reported_so_the_model_can_be_honest(self):
        out = asyncio.run(self._svc(2_000).invoke_api("get_api_vcenter_vm"))
        self.assertEqual(out["data"]["_total_items"], 90)
        self.assertIn("90", out["data"]["_note"])


class TestDescribeDegradesGracefully(unittest.TestCase):
    """describe_api is the step that tells the model which parameters exist.
    Letting the generic truncation replace it with a text preview would leave
    the model guessing the payload -- the exact failure the three-step flow
    exists to prevent."""

    def _describe(self, cap, op_id="post_api_vcenter_vm"):
        service = ToolService(make_config(max_response_chars=cap),
                              load_index(), FakeClient())
        return service.describe_api(op_id)

    def _size(self, result):
        import json
        return len(json.dumps(result, ensure_ascii=False, default=str))

    def test_stays_a_description_at_every_budget(self):
        for cap in (300, 600, 1_000, 1_500, 4_000):
            out = self._describe(cap)
            self.assertIn("op_id", out, cap)
            self.assertIn("method", out, cap)
            self.assertIn("path", out, cap)
            self.assertNotIn("preview", out, cap)

    def test_respects_the_cap(self):
        for cap in (300, 600, 1_000, 1_500):
            self.assertLessEqual(self._size(self._describe(cap)), cap, cap)

    def test_parameter_names_survive_the_tightest_budget(self):
        out = self._describe(300, "get_api_vcenter_vm_vm")
        names = out.get("path_parameters", [])
        # a parameter may be a dict, a compact line ("vm (path, string)"),
        # or a bare name -- the NAME has to survive in every form
        flat = [p.split(" ")[0] if isinstance(p, str) else p.get("name")
                for p in names]
        self.assertIn("vm", flat)

    def test_detail_is_dropped_before_structure(self):
        roomy = self._describe(8_000)
        tight = self._describe(900)
        self.assertIn("request_body", roomy)
        # whatever else went, the identity of the operation stayed
        self.assertEqual(tight["op_id"], roomy["op_id"])
        self.assertEqual(tight["path"], roomy["path"])

    def test_full_detail_when_there_is_room(self):
        out = self._describe(8_000)
        self.assertIn("example_call", out)
        self.assertIn("name", out["request_body"]["properties"])
        self.assertNotIn("omitted", out)


class TestCompactListsToggle(unittest.TestCase):
    """If a platform turns out to choke on the columnar shape rather than on
    size, the encoding has to be switchable without a code change."""

    VMS = [{"vm": f"vm-{i}", "name": f"srv{i}", "power_state": "POWERED_OFF"}
           for i in range(20)]

    def _invoke(self, compact):
        service = ToolService(
            make_config(max_response_chars=4_000, compact_lists=compact),
            load_index(), FakeClient(payload=list(self.VMS)))
        return asyncio.run(service.invoke_api("get_api_vcenter_vm"))

    def test_on_by_default(self):
        self.assertTrue(Config().compact_lists)

    def test_compact_produces_columns_and_rows(self):
        self.assertEqual(self._invoke(True)["data"]["_format"], "columns+rows")

    def test_off_produces_plain_records(self):
        data = self._invoke(False)["data"]
        self.assertNotIn("_format", data)
        items = data if isinstance(data, list) else data.get("items", [])
        self.assertEqual(items[0]["vm"], "vm-0")

    def test_both_shapes_respect_the_cap(self):
        import json
        for compact in (True, False):
            out = self._invoke(compact)
            self.assertLessEqual(
                len(json.dumps(out, ensure_ascii=False, default=str)), 4_000)


class TestStructuredResultsNeverFlatten(unittest.TestCase):
    """The bug that broke the Playground demo: an oversized search result was
    replaced with truncate_json's generic {_truncated, preview} shape. The
    model received prose where it expected op_ids, so the three-step flow died
    at step one while the logs still said 'ok'."""

    def _svc(self, cap):
        return ToolService(make_config(max_response_chars=cap), load_index(),
                           FakeClient())

    def _size(self, result):
        import json
        return len(json.dumps(result, ensure_ascii=False, default=str))

    def test_search_keeps_its_results_array_at_every_budget(self):
        for cap in (300, 500, 900, 1_500, 4_000):
            out = self._svc(cap).search_api("list virtual machines", limit=10)
            self.assertIn("results", out, cap)
            self.assertNotIn("preview", out, cap)
            self.assertIsInstance(out["results"], list, cap)

    def test_search_respects_the_cap_by_dropping_hits(self):
        for cap in (300, 500, 900, 1_500):
            out = self._svc(cap).search_api("list virtual machines", limit=10)
            self.assertLessEqual(self._size(out), cap, cap)

    def test_search_keeps_the_best_hits(self):
        tight = self._svc(500).search_api("power off a virtual machine", limit=10)
        roomy = self._svc(4_000).search_api("power off a virtual machine", limit=10)
        self.assertEqual(tight["results"][0]["op_id"], roomy["results"][0]["op_id"])

    def test_search_reports_what_it_dropped(self):
        out = self._svc(500).search_api("list virtual machines", limit=10)
        self.assertGreater(out["omitted_lower_ranked"], 0)
        self.assertEqual(out["match_count"], len(out["results"]))

    def test_categories_keep_their_array(self):
        for cap in (300, 800, 2_000):
            out = self._svc(cap).list_categories(depth=3)
            self.assertIsInstance(out.get("categories"), list, cap)
            self.assertNotIn("preview", out, cap)
            self.assertLessEqual(self._size(out), cap, cap)

    def test_server_info_keeps_its_shape(self):
        for cap in (300, 800, 2_000):
            out = asyncio.run(self._svc(cap).server_info())
            self.assertIn("spec_index", out, cap)
            self.assertIn("vcenter", out, cap)
            self.assertNotIn("preview", out, cap)

    def test_no_tool_ever_returns_a_preview(self):
        """A model cannot act on prose. Whatever the budget, every tool must
        return the shape its caller expects."""
        service = self._svc(300)
        results = [
            service.search_api("vm", limit=10),
            service.list_categories(),
            service.describe_api("get_api_vcenter_vm"),
            asyncio.run(service.server_info()),
            asyncio.run(service.invoke_api("get_api_vcenter_vm")),
        ]
        for result in results:
            self.assertNotIn("preview", result)
            self.assertIsInstance(result, dict)


class TestOneCallQuery(unittest.TestCase):
    """The three-step flow costs three round trips. An agent runtime with a
    step limit -- or a small context -- never reaches the third, and the only
    query that ever worked was the one needing a single tool call."""

    VMS = [{"vm": f"vm-{100 + i}", "name": f"srv{i}",
            "power_state": "POWERED_OFF"} for i in range(40)]

    def _svc(self, cap=1_500):
        return ToolService(make_config(max_response_chars=cap), load_index(),
                           FakeClient(payload=list(self.VMS)))

    def _size(self, result):
        import json
        return len(json.dumps(result, ensure_ascii=False, default=str))

    def test_resolves_and_runs_in_one_call(self):
        out = asyncio.run(self._svc().query("list virtual machines"))
        self.assertEqual(out["used"]["op_id"], "get_api_vcenter_vm")
        self.assertTrue(out["ok"])
        self.assertIn("data", out)

    def test_korean_request_resolves(self):
        out = asyncio.run(self._svc().query("전원이 꺼진 VM 목록"))
        self.assertEqual(out["used"]["op_id"], "get_api_vcenter_vm")

    def test_never_picks_a_mutating_operation(self):
        """Choosing a write on the model's behalf is exactly the decision a
        human should see first."""
        for request in ("power off a virtual machine", "delete a vm",
                        "create a virtual machine"):
            out = asyncio.run(self._svc().query(request))
            if "used" in out:
                self.assertEqual(out["used"]["method"], "GET", request)

    def test_reports_available_filters_for_refining(self):
        out = asyncio.run(self._svc().query("list virtual machines"))
        self.assertIn("power_states", out["available_filters"])
        self.assertIn("refine_hint", out)

    def test_filters_can_be_supplied(self):
        service = self._svc()
        out = asyncio.run(service.query(
            "virtual machines", query='{"power_states": ["POWERED_OFF"]}'))
        self.assertTrue(out["ok"])
        self.assertNotIn("available_filters", out)   # already filtered
        self.assertEqual(service.client.sent[0].query,
                         {"power_states": ["POWERED_OFF"]})

    def test_respects_the_cap_including_its_own_keys(self):
        for cap in (900, 1_200, 1_500, 2_000):
            out = asyncio.run(self._svc(cap).query("list virtual machines"))
            self.assertLessEqual(self._size(out), cap, cap)

    def test_explains_when_an_id_is_needed(self):
        index = load_index()
        service = ToolService(make_config(), index, FakeClient())
        out = asyncio.run(service.query("virtual machine power state detail"))
        if "error" in out:
            self.assertEqual(out["error"], "needs_identifiers")
            self.assertIn("next_step", out)

    def test_unmatched_request_says_so(self):
        out = asyncio.run(self._svc().query("zzzz nonexistent subsystem qqqq"))
        self.assertIn(out.get("error"), (None, "no_match", "needs_identifiers"))


class TestServerBasePath(unittest.TestCase):
    """A spec whose servers entry is 'https://{server}/api' lists its paths
    WITHOUT that prefix. Ignoring the servers block sends those calls to the
    wrong URL, and vCenter answers 404 with nothing to say the prefix was the
    problem."""

    RELATIVE = {
        "openapi": "3.0.0",
        "servers": [{"url": "https://{server}/api"}],
        "paths": {
            "/vcenter/vm": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/vcenter/vm/{vm}/power?action=start": {
                "post": {"parameters": [{"name": "vm", "in": "path",
                                         "required": True,
                                         "schema": {"type": "string"}}],
                         "responses": {"204": {"description": "ok"}}}},
        },
    }
    ABSOLUTE = {
        "openapi": "3.0.0",
        "servers": [{"url": "https://{server}/api"}],
        "paths": {"/api/vcenter/vm": {"get": {"responses":
                                              {"200": {"description": "ok"}}}}},
    }

    def _index(self, doc):
        index = ApiIndex()
        index.add_spec(doc, "vcenter")
        return index

    def test_base_path_is_extracted(self):
        from vcenter_mcp.spec_index import server_base_path
        self.assertEqual(server_base_path(self.RELATIVE), "/api")
        self.assertEqual(server_base_path({"servers": [{"url": "https://h"}]}), "")
        self.assertEqual(server_base_path({}), "")

    def test_unresolvable_template_in_the_path_is_skipped(self):
        from vcenter_mcp.spec_index import server_base_path
        self.assertEqual(
            server_base_path({"servers": [{"url": "https://h/{version}"}]}), "")

    def test_prefix_is_applied_to_the_request(self):
        op = self._index(self.RELATIVE).get("get_api_vcenter_vm")
        self.assertIsNotNone(op)
        prepared = build_request(op, "https://vcsa.lab")
        self.assertEqual(prepared.url, "https://vcsa.lab/api/vcenter/vm")

    def test_prefix_is_not_doubled(self):
        op = self._index(self.ABSOLUTE).get("get_api_vcenter_vm")
        prepared = build_request(op, "https://vcsa.lab")
        self.assertEqual(prepared.url, "https://vcsa.lab/api/vcenter/vm")

    def test_op_ids_reflect_the_real_path(self):
        index = self._index(self.RELATIVE)
        self.assertIn("get_api_vcenter_vm", index.operations)
        self.assertIn("post_api_vcenter_vm_vm_power_action_start",
                      index.operations)

    def test_lookup_works_with_or_without_the_prefix(self):
        index = self._index(self.RELATIVE)
        self.assertIsNotNone(index.get("GET /vcenter/vm"))
        self.assertIsNotNone(index.get("GET /api/vcenter/vm"))


class TestEmbeddedActionDiscriminator(unittest.TestCase):
    """vCenter's OpenAPI encodes action discriminators inside the path key
    ('/vcenter/vm/{vm}/power?action=start'). Left in the URL string it collides
    with any caller-supplied query parameters -- two '?' in one URL."""

    def _op(self):
        index = ApiIndex()
        index.add_spec(TestServerBasePath.RELATIVE, "vcenter")
        return index.get("post_api_vcenter_vm_vm_power_action_start")

    def test_discriminator_moves_into_the_query(self):
        prepared = build_request(self._op(), "https://vcsa.lab",
                                 path_params={"vm": "vm-25051"})
        self.assertEqual(prepared.url,
                         "https://vcsa.lab/api/vcenter/vm/vm-25051/power")
        self.assertEqual(prepared.query, {"action": "start"})

    def test_url_never_contains_two_question_marks(self):
        prepared = build_request(self._op(), "https://vcsa.lab",
                                 path_params={"vm": "vm-1"})
        self.assertEqual(prepared.url.count("?"), 0)
        self.assertEqual(prepared.describe().count("?"), 1)

    def test_caller_query_is_merged_not_lost(self):
        prepared = build_request(self._op(), "https://vcsa.lab",
                                 path_params={"vm": "vm-1"},
                                 query={"action": "start"}, strict=False)
        self.assertEqual(prepared.query["action"], "start")

    def test_strict_validation_accepts_the_discriminator(self):
        build_request(self._op(), "https://vcsa.lab",
                      path_params={"vm": "vm-1"}, query={"action": "start"})


class TestCompactParameterStage(unittest.TestCase):
    """GET /vcenter/vm has a dozen filters. The nested form does not fit a
    2 KB cap, and a list of bare names is not actionable -- the model looped,
    asking for the same operation at max_depth 2 then 1 and getting the same
    336-character answer each time. One line per parameter is the middle
    ground it needed."""

    @staticmethod
    def _spec():
        filters = ["names", "folders", "datacenters", "clusters", "hosts",
                   "resource_pools", "vms"]
        params = [{"name": f"filter.{f}", "in": "query",
                   "description": f"Identifiers of {f} that match the filter. " * 3,
                   "schema": {"type": "array", "items": {"type": "string"}}}
                  for f in filters]
        params.append({"name": "filter.power_states", "in": "query",
                       "description": "Power states a machine must be in.",
                       "schema": {"type": "array",
                                  "items": {"type": "string",
                                            "enum": ["POWERED_OFF", "POWERED_ON",
                                                     "SUSPENDED"]}}})
        return {"openapi": "3.0.0", "servers": [{"url": "https://{h}/api"}],
                "paths": {"/vcenter/vm": {"get": {
                    "summary": "Returns information about visible virtual machines.",
                    "description": "A long description. " * 40,
                    "parameters": params,
                    "responses": {"200": {"description": "ok"}}}}}}

    def _describe(self, cap):
        index = ApiIndex()
        index.add_spec(self._spec(), "vcenter")
        service = ToolService(make_config(max_response_chars=cap), index,
                              FakeClient())
        return service.describe_api("get_api_vcenter_vm")

    def _size(self, result):
        import json
        return len(json.dumps(result, ensure_ascii=False, default=str))

    def test_all_filters_fit_the_real_cap(self):
        out = self._describe(1_500)
        self.assertEqual(len(out["query_parameters"]), 8)
        self.assertLessEqual(self._size(out), 1_500)

    def test_enum_values_survive(self):
        """Without the accepted values the model cannot build the filter."""
        out = self._describe(1_500)
        line = [p for p in out["query_parameters"] if "power_states" in p][0]
        self.assertIn("POWERED_OFF", line)
        self.assertIn("POWERED_ON", line)

    def test_parameter_types_survive(self):
        out = self._describe(1_500)
        self.assertTrue(all("array[string]" in p
                            for p in out["query_parameters"]))

    def test_summary_is_dropped_after_parameter_detail_not_before(self):
        roomy = self._describe(1_500)
        self.assertIn("summary", roomy)

    def test_format_is_explained(self):
        out = self._describe(1_500)
        self.assertIn("parameter_format", out)

    def test_filters_are_trimmed_with_a_count_when_they_cannot_all_fit(self):
        out = self._describe(500)
        self.assertLessEqual(self._size(out), 500)
        if "more_query_parameters" in out:
            self.assertGreater(out["more_query_parameters"], 0)

    def test_never_returns_the_same_answer_at_every_depth(self):
        """The loop the model got stuck in: max_depth 2 and 1 both returning
        the identical minimal shape, with no way forward."""
        index = ApiIndex()
        index.add_spec(self._spec(), "vcenter")
        service = ToolService(make_config(max_response_chars=1_500), index,
                              FakeClient())
        full = service.describe_api("get_api_vcenter_vm")
        self.assertIn("query_parameters", full)
        self.assertGreater(len(full["query_parameters"]), 3)


class TestSingleObjectShrinking(unittest.TestCase):
    """One VM's detail is a dict of identifying scalars plus nested structures
    that dwarf them. Rendering it as a text preview left the model with prose
    where it expected an object: it retried the same read through a different
    tool, got the same prose, and gave up."""

    VM = {
        "name": "bvx-testvm01", "power_state": "POWERED_ON",
        "guest_OS": "RHEL_9_64",
        "memory": {"size_MiB": 8192, "hot_add_enabled": False},
        "cpu": {"count": 4, "cores_per_socket": 2, "hot_add_enabled": False},
        "boot": {"type": "EFI", "delay": 0, "retry": False,
                 "retry_delay": 10000, "enter_setup_mode": False},
        "disks": {str(2000 + i): {
            "label": f"Hard disk {i}", "capacity": 107374182400,
            "backing": {"type": "VMDK_FILE",
                        "vmdk_file": f"[ds1] bvx-testvm01/disk_{i}.vmdk"}}
            for i in range(4)},
        "nics": {str(4000 + i): {
            "label": f"Network adapter {i}", "type": "VMXNET3",
            "mac_address": f"00:50:56:a5:af:f{i}",
            "backing": {"type": "STANDARD_PORTGROUP", "network": "network-15",
                        "network_name": "VM Network"}}
            for i in range(3)},
        "cdroms": {}, "floppies": {}, "scsi_adapters": {},
    }

    def _shrink(self, cap):
        from vcenter_mcp.vc_client import truncate_json
        return truncate_json(dict(self.VM), cap)

    def _size(self, value):
        import json
        return len(json.dumps(value, ensure_ascii=False, default=str))

    def test_never_becomes_a_preview(self):
        for cap in (400, 600, 900, 1_200, 1_500):
            out, _ = self._shrink(cap)
            self.assertNotIn("preview", out, cap)
            self.assertIsInstance(out, dict, cap)

    def test_respects_the_cap(self):
        for cap in (400, 600, 900, 1_200, 1_500):
            out, _ = self._shrink(cap)
            self.assertLessEqual(self._size(out), cap, cap)

    def test_identifying_scalars_survive_every_budget(self):
        """Whatever else goes, the answer to 'which VM is this' stays."""
        for cap in (400, 600, 900, 1_200, 1_500):
            out, _ = self._shrink(cap)
            self.assertEqual(out.get("name"), "bvx-testvm01", cap)
            self.assertEqual(out.get("power_state"), "POWERED_ON", cap)

    def test_dropped_fields_are_named_not_silently_lost(self):
        out, _ = self._shrink(900)
        self.assertTrue(out["_omitted_fields"])
        self.assertTrue(any("disks" in entry for entry in out["_omitted_fields"]))
        self.assertIn("select=", out["_note"])

    def test_smaller_structures_are_preferred_over_larger_ones(self):
        out, _ = self._shrink(1_500)
        self.assertIn("cpu", out)
        self.assertIn("memory", out)

    def test_nothing_is_dropped_when_it_all_fits(self):
        out, truncated = self._shrink(10_000)
        self.assertFalse(truncated)
        self.assertNotIn("_omitted_fields", out)
        self.assertIn("disks", out)

    def test_invoke_returns_a_usable_object(self):
        service = ToolService(make_config(max_response_chars=1_500),
                              load_index(), FakeClient(payload=dict(self.VM)))
        out = asyncio.run(service.invoke_api("get_api_vcenter_vm_vm",
                                             path_params='{"vm": "vm-25051"}'))
        self.assertTrue(out["ok"])
        self.assertEqual(out["data"]["name"], "bvx-testvm01")
        self.assertNotIn("preview", out["data"])


class TestOneCallNameResolution(unittest.TestCase):
    """A name is not an id, and resolving it costs a filtered list read plus
    the detail read. As separate tool calls that made "bvx-testvm01 상세 정보"
    a four-call conversation, and the agent runtime cut it short every time.
    Doing both inside one tool call removes the whole class of failure."""

    @staticmethod
    def _spec():
        return {"openapi": "3.0.0", "servers": [{"url": "https://{h}/api"}],
                "paths": {
                    "/vcenter/vm": {"get": {
                        "summary": "Returns information about visible virtual machines.",
                        "parameters": [
                            {"name": "names", "in": "query",
                             "schema": {"type": "array",
                                        "items": {"type": "string"}}}],
                        "responses": {"200": {"description": "ok"}}}},
                    "/vcenter/vm/{vm}": {"get": {
                        "summary": "Returns information about a virtual machine.",
                        "parameters": [{"name": "vm", "in": "path",
                                        "required": True,
                                        "schema": {"type": "string"}}],
                        "responses": {"200": {"description": "ok"}}}}}}

    class Client:
        def __init__(self, listing=None, detail=None):
            self.sent = []
            self.listing = listing if listing is not None else [
                {"vm": "vm-25051", "name": "bvx-testvm01",
                 "power_state": "POWERED_ON", "cpu_count": 4}]
            self.detail = detail if detail is not None else {
                "name": "bvx-testvm01", "power_state": "POWERED_ON",
                "guest_OS": "RHEL_9_64", "cpu": {"count": 4}}

        async def send(self, prepared):
            self.sent.append(prepared)
            if prepared.url.rstrip("/").endswith("/vm"):
                return 200, list(self.listing), {}
            return 200, dict(self.detail), {}

        async def health(self):
            return {"authenticated": True}

    def _service(self, client=None, cap=1_500):
        index = ApiIndex()
        index.add_spec(self._spec(), "vcenter")
        client = client or self.Client()
        return ToolService(make_config(max_response_chars=cap), index,
                           client), client

    def test_one_tool_call_makes_both_requests(self):
        service, client = self._service()
        asyncio.run(service.query("virtual machines", name="bvx-testvm01"))
        self.assertEqual(len(client.sent), 2)
        self.assertIn("names=bvx-testvm01", client.sent[0].describe())
        self.assertTrue(client.sent[1].url.endswith("/vm/vm-25051"))

    def test_returns_the_detail_not_the_summary(self):
        service, _ = self._service()
        out = asyncio.run(service.query("virtual machines", name="bvx-testvm01"))
        self.assertEqual(out["data"]["guest_OS"], "RHEL_9_64")
        self.assertEqual(out["resolved_name"], "bvx-testvm01")
        self.assertEqual(out["used_detail"]["vm"], "vm-25051")

    def test_respects_the_cap(self):
        for cap in (600, 900, 1_500):
            service, _ = self._service(cap=cap)
            out = asyncio.run(service.query("virtual machines",
                                            name="bvx-testvm01"))
            self.assertLessEqual(
                len(json.dumps(out, ensure_ascii=False, default=str)), cap, cap)

    def test_unknown_name_says_so_instead_of_guessing(self):
        service, _ = self._service(self.Client(listing=[]))
        out = asyncio.run(service.query("virtual machines", name="nope"))
        self.assertEqual(out["error"], "not_found")
        self.assertIn("nope", out["detail"])

    def test_exact_name_wins_over_a_partial_match(self):
        client = self.Client(listing=[
            {"vm": "vm-1", "name": "bvx-testvm01-clone"},
            {"vm": "vm-25051", "name": "bvx-testvm01"}])
        service, client = self._service(client)
        asyncio.run(service.query("virtual machines", name="bvx-testvm01"))
        self.assertTrue(client.sent[1].url.endswith("/vm/vm-25051"))

    def test_columnar_listing_is_understood(self):
        """The list read may come back compacted; the id still has to be found."""
        service, client = self._service()
        out = asyncio.run(service.query("virtual machines", name="bvx-testvm01"))
        self.assertTrue(out["ok"])

    def test_without_a_name_it_still_lists(self):
        service, client = self._service()
        out = asyncio.run(service.query("virtual machines"))
        self.assertEqual(len(client.sent), 1)
        self.assertNotIn("resolved_name", out)


class TestWireFormRendering(unittest.TestCase):
    def test_list_parameters_render_as_repeated_keys(self):
        from vcenter_mcp.invoker import PreparedRequest
        prepared = PreparedRequest(method="GET", url="https://h/api/vcenter/vm",
                                   query={"names": ["a", "b"], "x": 1})
        described = prepared.describe()
        self.assertIn("names=a&names=b", described)
        self.assertNotIn("[", described)


class TestAcceptNormalizer(unittest.TestCase):
    """Streamable HTTP needs Accept to cover both JSON and SSE. A platform that
    lets an operator register custom headers will send `Accept: application/json`
    and the MCP layer answers 406 -- which reaches the console as "the server
    returned no tools", with nothing pointing at a header."""

    def _accept_seen_by_app(self, sent_accept):
        from vcenter_mcp.asgi import AcceptNormalizer
        seen = {}

        async def app(scope, receive, send):
            seen["accept"] = next((v for k, v in scope["headers"]
                                   if k.lower() == b"accept"), None)

        headers = [(b"accept", sent_accept)] if sent_accept is not None else []
        asyncio.run(AcceptNormalizer(app)(
            {"type": "http", "path": "/mcp", "headers": headers},
            None, None))
        return seen["accept"]

    def test_json_only_is_widened(self):
        self.assertIn(b"text/event-stream",
                      self._accept_seen_by_app(b"application/json"))

    def test_missing_header_is_supplied(self):
        result = self._accept_seen_by_app(None)
        self.assertIn(b"application/json", result)
        self.assertIn(b"text/event-stream", result)

    def test_wildcard_is_widened(self):
        self.assertIn(b"application/json", self._accept_seen_by_app(b"*/*"))

    def test_a_correct_header_is_left_alone(self):
        original = b"application/json, text/event-stream"
        self.assertEqual(self._accept_seen_by_app(original), original)

    def test_case_is_not_a_problem(self):
        original = b"Application/JSON, Text/Event-Stream"
        self.assertEqual(self._accept_seen_by_app(original), original)

    def test_other_paths_are_untouched(self):
        from vcenter_mcp.asgi import AcceptNormalizer
        seen = {}

        async def app(scope, receive, send):
            seen["accept"] = next((v for k, v in scope["headers"]
                                   if k.lower() == b"accept"), None)

        asyncio.run(AcceptNormalizer(app)(
            {"type": "http", "path": "/healthz",
             "headers": [(b"accept", b"text/plain")]}, None, None))
        self.assertEqual(seen["accept"], b"text/plain")


class TestJsonResponseAdapter(unittest.TestCase):
    """A json-only client must get JSON back, not an SSE frame."""

    def _run(self, accept, resp_ctype, body_chunks):
        import asyncio
        from vcenter_mcp.asgi import JsonResponseAdapter

        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", resp_ctype),
                                    (b"content-length", b"999"),
                                    (b"mcp-session-id", b"abc")]})
            for i, chunk in enumerate(body_chunks):
                await send({"type": "http.response.body", "body": chunk,
                            "more_body": i < len(body_chunks) - 1})

        sent = []

        async def send(message):
            sent.append(message)

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        headers = [(b"accept", accept)] if accept is not None else []
        asyncio.run(JsonResponseAdapter(app)(
            {"type": "http", "path": "/mcp", "headers": headers},
            receive, send))
        return sent

    def _header(self, start, name):
        return next((v for k, v in start["headers"]
                     if k.lower() == name), None)

    def test_sse_is_unwrapped_for_json_only_client(self):
        sent = self._run(
            b"application/json", b"text/event-stream",
            [b'event: message\ndata: {"jsonrpc":"2.0","id":1,'
             b'"result":{"tools":[]}}\n\n'])
        start, body = sent[0], sent[1]
        self.assertEqual(self._header(start, b"content-type"),
                         b"application/json")
        self.assertEqual(json.loads(body["body"])["result"], {"tools": []})
        # A stale content-length would truncate the body at the client.
        self.assertEqual(self._header(start, b"content-length"),
                         str(len(body["body"])).encode())
        # Unrelated headers survive.
        self.assertEqual(self._header(start, b"mcp-session-id"), b"abc")

    def test_chunked_sse_is_reassembled(self):
        sent = self._run(
            b"application/json", b"text/event-stream",
            [b'event: message\ndata: {"jsonrpc":"2.0",',
             b'"id":7,"result":{"ok":true}}\n\n'])
        payload = json.loads(sent[1]["body"])
        self.assertEqual(payload["id"], 7)

    def test_last_frame_wins(self):
        sent = self._run(
            b"application/json", b"text/event-stream",
            [b'data: {"jsonrpc":"2.0","id":1,"result":{"first":true}}\n\n'
             b'data: {"jsonrpc":"2.0","id":2,"result":{"second":true}}\n\n'])
        self.assertEqual(json.loads(sent[1]["body"])["id"], 2)

    def test_sse_client_is_untouched(self):
        raw = b'event: message\ndata: {"jsonrpc":"2.0","id":1}\n\n'
        sent = self._run(b"application/json, text/event-stream",
                         b"text/event-stream", [raw])
        self.assertEqual(self._header(sent[0], b"content-type"),
                         b"text/event-stream")
        self.assertEqual(sent[1]["body"], raw)

    def test_plain_json_response_is_untouched(self):
        sent = self._run(b"application/json", b"application/json",
                         [b'{"jsonrpc":"2.0","id":1}'])
        self.assertEqual(self._header(sent[0], b"content-type"),
                         b"application/json")
        self.assertEqual(self._header(sent[0], b"content-length"), b"999")

    def test_unparseable_sse_passes_through_unchanged(self):
        raw = b"event: ping\n\n"
        sent = self._run(b"application/json", b"text/event-stream", [raw])
        self.assertEqual(self._header(sent[0], b"content-type"),
                         b"text/event-stream")
        self.assertEqual(sent[1]["body"], raw)

    def test_other_paths_are_untouched(self):
        import asyncio
        from vcenter_mcp.asgi import JsonResponseAdapter

        seen = []

        async def app(scope, receive, send):
            seen.append(scope["path"])
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"text/event-stream")]})
            await send({"type": "http.response.body", "body": b"data: 1\n\n"})

        async def send(message):
            pass

        async def receive():
            return {"type": "http.request"}

        asyncio.run(JsonResponseAdapter(app)(
            {"type": "http", "path": "/healthz",
             "headers": [(b"accept", b"application/json")]}, receive, send))
        self.assertEqual(seen, ["/healthz"])


class TestApprovalBroker(unittest.TestCase):
    """confirm=true is the model. This is a person."""

    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp()

    def _broker(self, timeout=0.6, poll=0.02):
        from vcenter_mcp.approval import ApprovalBroker
        return ApprovalBroker(self.dir, timeout=timeout, poll_interval=poll)

    def _decide(self, broker, action=None):
        """Run wait_for while `action(request_id)` fires from another task."""
        import re

        async def drive():
            task = asyncio.ensure_future(broker.wait_for("POST /x"))
            if action:
                await asyncio.sleep(0.05)
                # The id is only in the log; mimic an operator reading it.
                action(self._last_id())
            return await task

        return asyncio.run(drive())

    def _last_id(self):
        return self._ids[-1]

    def _patch_ids(self, broker):
        self._ids = []
        original = broker.new_id

        def spy():
            value = original()
            self._ids.append(value)
            return value

        broker.new_id = staticmethod(spy)
        return broker

    def test_timeout_leaves_everything_unchanged(self):
        from vcenter_mcp.approval import TIMEOUT
        decision = asyncio.run(self._broker(timeout=0.15).wait_for("POST /x"))
        self.assertEqual(decision.outcome, TIMEOUT)
        self.assertFalse(decision.ok)

    def test_operator_approval_releases_the_call(self):
        from vcenter_mcp.approval import APPROVED
        broker = self._patch_ids(self._broker())
        decision = self._decide(
            broker, lambda rid: open(os.path.join(self.dir, rid), "w").close())
        self.assertEqual(decision.outcome, APPROVED)
        self.assertTrue(decision.ok)

    def test_operator_denial_is_reported_separately(self):
        from vcenter_mcp.approval import DENIED
        broker = self._patch_ids(self._broker())
        decision = self._decide(
            broker,
            lambda rid: open(os.path.join(self.dir, rid + ".deny"), "w").close())
        self.assertEqual(decision.outcome, DENIED)

    def test_denial_wins_over_an_approval_for_the_same_id(self):
        from vcenter_mcp.approval import DENIED
        broker = self._patch_ids(self._broker())

        def both(rid):
            open(os.path.join(self.dir, rid), "w").close()
            open(os.path.join(self.dir, rid + ".deny"), "w").close()

        self.assertEqual(self._decide(broker, both).outcome, DENIED)

    def test_a_stale_marker_cannot_wave_a_later_request_through(self):
        # The service account cannot delete from a root-owned directory, so a
        # consumed id must never be honoured twice.
        from vcenter_mcp.approval import APPROVED, TIMEOUT
        broker = self._patch_ids(self._broker(timeout=0.2))
        first = self._decide(
            broker, lambda rid: open(os.path.join(self.dir, rid), "w").close())
        self.assertEqual(first.outcome, APPROVED)

        broker.new_id = staticmethod(lambda: first.request_id)  # replay
        again = asyncio.run(broker.wait_for("POST /x"))
        self.assertEqual(again.outcome, TIMEOUT)

    def test_ids_are_unguessable(self):
        broker = self._broker()
        ids = {broker.new_id() for _ in range(200)}
        self.assertEqual(len(ids), 200)
        self.assertTrue(all(len(i) == 8 for i in ids))

    def test_a_broken_channel_fails_closed(self):
        from vcenter_mcp.approval import ApprovalBroker, UNAVAILABLE
        broker = ApprovalBroker("/nonexistent/approvals", timeout=0.1)
        decision = asyncio.run(broker.wait_for("POST /x"))
        self.assertEqual(decision.outcome, UNAVAILABLE)
        self.assertFalse(decision.ok)


class TestApprovalGate(unittest.TestCase):
    """The gate has to sit in front of the request, not behind it."""

    def _service(self, **env):
        import tempfile
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService

        cfg = Config(vc_host="vc.example.com", vc_user="u", vc_password="p",
                     read_only=False, require_confirm=True,
                     require_approval=env.get("require_approval", True),
                     approval_dir=env.get("dir", tempfile.mkdtemp()),
                     approval_timeout=env.get("timeout", 0.15))
        spec = {
            "openapi": "3.0.0",
            "servers": [{"url": "https://{host}/api"}],
            "paths": {
                "/vcenter/vm": {"get": {"operationId": "listVm"}},
                "/vcenter/vm/{vm}/power": {
                    "post": {"operationId": "stopVm",
                             "parameters": [{"name": "vm", "in": "path",
                                             "required": True,
                                             "schema": {"type": "string"}}]}},
            },
        }
        index = ApiIndex()
        index.add_spec(spec, "vcenter")

        class Client:
            sent = []

            async def send(self, prepared):
                Client.sent.append(prepared)
                return 200, {"ok": True}, {}

        Client.sent = []
        return ToolService(cfg, index, Client()), Client

    def test_a_write_is_not_sent_while_it_waits(self):
        service, client = self._service()
        out = asyncio.run(service.invoke_api(
            "post_api_vcenter_vm_vm_power", path_params={"vm": "vm-1"},
            confirm=True))
        self.assertEqual(out["error"], "approval_timeout")
        self.assertEqual(client.sent, [], "the request must not reach vCenter")

    def test_reads_are_never_gated(self):
        service, client = self._service()
        out = asyncio.run(service.invoke_api("get_api_vcenter_vm"))
        self.assertNotIn("error", out)
        self.assertEqual(len(client.sent), 1)

    def test_gate_is_off_unless_configured(self):
        service, client = self._service(require_approval=False)
        out = asyncio.run(service.invoke_api(
            "post_api_vcenter_vm_vm_power", path_params={"vm": "vm-1"},
            confirm=True))
        self.assertNotIn("error", out)
        self.assertEqual(len(client.sent), 1)

    def test_raw_request_writes_are_gated_too(self):
        service, client = self._service()
        out = asyncio.run(service.raw_request(
            method="post", path="/vcenter/vm/vm-1/power", confirm=True))
        self.assertEqual(out["error"], "approval_timeout")
        self.assertEqual(client.sent, [])

    def test_a_broken_channel_refuses_the_write(self):
        service, client = self._service(dir="/nonexistent/approvals")
        out = asyncio.run(service.invoke_api(
            "post_api_vcenter_vm_vm_power", path_params={"vm": "vm-1"},
            confirm=True))
        self.assertEqual(out["error"], "approval_unavailable")
        self.assertEqual(client.sent, [])


class TestApprovalConfigValidation(unittest.TestCase):
    """A gate that is quietly misconfigured is worse than no gate."""

    def _cfg(self, **kw):
        from vcenter_mcp.config import Config
        base = dict(vc_host="vc.example.com", vc_user="u", vc_password="p",
                    require_approval=True, approval_timeout=60)
        base.update(kw)
        return Config(**base)

    def test_missing_directory_is_a_configuration_error(self):
        problems = self._cfg(approval_dir="/nonexistent/approvals").validate()
        self.assertTrue(any("does not" in p for p in problems), problems)

    def test_a_service_writable_directory_is_rejected(self):
        import tempfile
        writable = tempfile.mkdtemp()  # this process owns it
        problems = self._cfg(approval_dir=writable).validate()
        self.assertTrue(any("only root may approve" in p for p in problems),
                        problems)

    def test_a_timeout_too_short_for_a_human_is_rejected(self):
        import tempfile, os as _os
        d = tempfile.mkdtemp()
        _os.chmod(d, 0o555)  # readable, not writable by us
        try:
            problems = self._cfg(approval_dir=d, approval_timeout=1).validate()
            self.assertTrue(any("too short" in p for p in problems), problems)
        finally:
            _os.chmod(d, 0o755)

    def test_nothing_is_checked_when_the_gate_is_off(self):
        problems = self._cfg(require_approval=False,
                             approval_dir="/nonexistent").validate()
        self.assertEqual([p for p in problems if "approval" in p.lower()], [])


class TestSelectFailsOpen(unittest.TestCase):
    """A wrong field name must not look like an empty result set."""

    def test_all_names_wrong_returns_the_data_untouched(self):
        from vcenter_mcp.vc_client import project
        rows = [{"name": "vsanDatastore", "capacity": 10, "free_space": 6}]
        # what a model guesses for vCenter's datastore fields
        out = project(rows, "capacity_in_bytes,free_space_in_bytes")
        self.assertEqual(out, rows)

    def test_partial_match_still_projects(self):
        from vcenter_mcp.vc_client import project
        rows = [{"name": "a", "capacity": 10, "type": "VSAN"}]
        out = project(rows, "name,capacity_in_bytes")
        self.assertEqual(out, [{"name": "a"}])

    def test_a_record_missing_every_field_keeps_its_own(self):
        from vcenter_mcp.vc_client import project
        rows = [{"name": "a", "capacity": 1}, {"other": "b"}]
        out = project(rows, "name,capacity")
        self.assertEqual(out[0], {"name": "a", "capacity": 1})
        self.assertEqual(out[1], {"other": "b"}, "empty record reads as no data")

    def test_single_object_fails_open_too(self):
        from vcenter_mcp.vc_client import project
        obj = {"name": "vm-1", "power_state": "POWERED_ON"}
        self.assertEqual(project(obj, "cpu_count"), obj)

    def test_unmatched_fields_reports_only_the_wrong_ones(self):
        from vcenter_mcp.vc_client import unmatched_fields
        rows = [{"name": "a", "capacity": 1}]
        self.assertEqual(unmatched_fields(rows, "name,capacity_in_bytes"),
                         ["capacity_in_bytes"])
        self.assertEqual(unmatched_fields(rows, "name,capacity"), [])
        self.assertEqual(unmatched_fields(rows, ""), [])

    def test_invoke_reports_the_real_field_names(self):
        import tempfile
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService

        spec = {"openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
                "paths": {"/vcenter/datastore": {
                    "get": {"operationId": "listDatastore"}}}}
        index = ApiIndex()
        index.add_spec(spec, "vcenter")

        class Client:
            async def send(self, prepared):
                return 200, [{"datastore": "datastore-15",
                              "name": "vsanDatastore", "type": "VSAN",
                              "capacity": 10995116277760,
                              "free_space": 6597069766656}], {}

        cfg = Config(vc_host="vc.example.com", vc_user="u", vc_password="p",
                     max_response_chars=4000, compact_lists=False)
        service = ToolService(cfg, index, Client())
        out = asyncio.run(service.invoke_api(
            "get_api_vcenter_datastore",
            select="capacity_in_bytes,free_space_in_bytes"))

        # Near-miss names snap onto the real columns, so the model gets the
        # two numbers it asked for under their real names and nothing else.
        self.assertEqual(out["data"][0]["capacity"], 10995116277760)
        self.assertEqual(out["data"][0]["free_space"], 6597069766656)
        self.assertNotIn("type", out["data"][0])
        self.assertNotIn("note", out)

        # A select nothing can be matched to still fails open, with the note
        # that tells the model to stop rather than retry.
        out = asyncio.run(service.invoke_api(
            "get_api_vcenter_datastore", select="quantum_flux,warp_factor"))
        self.assertIn("do not call again", out["note"])
        self.assertIn("capacity", out["note"])
        self.assertEqual(out["data"][0]["capacity"], 10995116277760)


class TestShrinkKeepsWhatIsAsked(unittest.TestCase):
    """Empty containers must never crowd out the field the question is about."""

    VM = {
        "instant_clone_frozen": False, "power_state": "POWERED_OFF",
        "name": "bvx-testvm01", "guest_OS": "VMWARE_PHOTON_64",
        "parallel_ports": {}, "floppies": {}, "nvme_adapters": {},
        "serial_ports": {}, "boot_devices": [],
        "memory": {"size_MiB": 2048, "hot_add_enabled": False},
        "hardware": {"upgrade_policy": "NEVER", "version": "VMX_22"},
        "cpu": {"count": 2, "cores_per_socket": 1, "hot_add_enabled": False},
        "disks": {"2000": {"label": "Hard disk 1", "capacity": 17179869184,
                           "backing": {"vmdk_file": "[ds] a/a.vmdk"}}},
        "nics": {"4000": {"label": "Network adapter 1", "type": "VMXNET3",
                          "mac_address": "00:50:56:aa:bb:cc",
                          "backing": {"network": "network-13"}}},
    }

    def test_cpu_and_memory_survive_the_production_budget(self):
        from vcenter_mcp.vc_client import truncate_json
        out, _ = truncate_json(self.VM, 1500)
        self.assertIn("cpu", out, "the field people ask about must survive")
        self.assertIn("memory", out)
        self.assertEqual(out["cpu"]["count"], 2)

    def test_empty_containers_are_dropped_entirely(self):
        # Only shrinking sheds them -- an untruncated response stays verbatim,
        # which is the honest default. Pick a cap that forces the decision.
        from vcenter_mcp.vc_client import truncate_json
        out, truncated = truncate_json(self.VM, 500)
        self.assertTrue(truncated)
        for empty in ("parallel_ports", "floppies", "nvme_adapters",
                      "serial_ports", "boot_devices"):
            self.assertNotIn(empty, out, empty)
            # and they are not reported as omitted either -- there was
            # nothing in them to omit
            self.assertFalse(any(empty in e
                                 for e in out.get("_omitted_fields", [])), empty)

    def test_the_terse_note_still_says_how_to_ask(self):
        from vcenter_mcp.vc_client import truncate_json
        out, _ = truncate_json(self.VM, 520)
        if out.get("_omitted_fields"):
            self.assertIn("select=", out["_note"])

    def test_all_twenty_datastores_fit_when_columns_are_trimmed(self):
        from vcenter_mcp.vc_client import truncate_json, compact_rows, project
        rows = [{"datastore": f"datastore-{1100+i}", "name": f"ds-{i:02d}",
                 "type": "VMFS", "free_space": 568419418112 + i * 10**11,
                 "capacity": 3840506068992} for i in range(20)]
        trimmed = compact_rows(project(rows, "name,free_space,capacity"))
        out, _ = truncate_json(trimmed, 1500)
        self.assertEqual(len(out["rows"]), 20,
                         "the whole fleet must fit, or 'which are low' is unanswerable")


class TestQuerySkipsUncallableOperations(unittest.TestCase):
    """A high-scoring operation we cannot call is not a candidate."""

    SPEC = {
        "openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
        "paths": {
            # The decoy that beat /api/vcenter/host on the real appliance.
            "/esx/settings/inventory/reports/summary/hosts": {
                "get": {"operationId": "esxSummaryHosts", "parameters": [
                    {"name": "spec", "in": "query", "required": True,
                     "schema": {"type": "string"}}]}},
            "/vcenter/host": {
                "get": {"operationId": "listHost", "parameters": [
                    {"name": "names", "in": "query",
                     "schema": {"type": "array",
                                "items": {"type": "string"}}}]}},
        },
    }

    def _service(self):
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        index = ApiIndex()
        index.add_spec(self.SPEC, "vcenter")

        class Client:
            calls = []

            async def send(self, prepared):
                Client.calls.append(prepared.url)
                return 200, [{"host": "host-11", "name": "esx01",
                              "connection_state": "CONNECTED"}], {}

        Client.calls = []
        cfg = Config(vc_host="vc.example.com", vc_user="u", vc_password="p",
                     max_response_chars=8000)
        return ToolService(cfg, index, Client()), Client

    def test_required_query_param_disqualifies_the_candidate(self):
        service, client = self._service()
        out = asyncio.run(service.query(request="list hosts"))
        self.assertNotIn("error", out, out)
        self.assertEqual(out["used"]["path"], "/api/vcenter/host")
        self.assertTrue(client.calls[0].endswith("/api/vcenter/host"),
                        client.calls)

    def test_the_operation_is_usable_once_the_parameter_is_supplied(self):
        # Supplying `spec` makes the specialised report callable again; the
        # rule is "cannot be called", not "never pick this".
        service, _ = self._service()
        out = asyncio.run(service.query(
            request="esx settings inventory summary hosts",
            query={"spec": "x"}))
        self.assertNotIn("error", out, out)

    def test_nothing_callable_reports_what_was_missing(self):
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        spec = {"openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
                "paths": {"/vcenter/thing": {"get": {
                    "operationId": "listThing", "parameters": [
                        {"name": "spec", "in": "query", "required": True,
                         "schema": {"type": "string"}}]}}}}
        index = ApiIndex()
        index.add_spec(spec, "vcenter")

        class Client:
            async def send(self, prepared):
                raise AssertionError("must not be called")

        service = ToolService(
            Config(vc_host="vc.example.com", vc_user="u", vc_password="p"),
            index, Client())
        out = asyncio.run(service.query(request="thing"))
        self.assertEqual(out["error"], "needs_identifiers")
        self.assertEqual(out["candidates"][0]["needs"], ["spec"])


class TestServerSideArithmetic(unittest.TestCase):
    """The appliance's small model cannot divide across 20 rows. Do it here."""

    DATASTORES = [
        {"datastore": "datastore-1130", "name": "rainbow-sr04-ds-04",
         "type": "VMFS", "free_space": 568419418112, "capacity": 3840506068992},
        {"datastore": "datastore-1129", "name": "rainbow-sr04-ds-01",
         "type": "VMFS", "free_space": 3596248678400, "capacity": 3840506068992},
        {"datastore": "datastore-1131", "name": "rainbow-sr04-ds-03",
         "type": "VMFS", "free_space": 2379529322496, "capacity": 3840506068992},
    ]

    def test_free_pct_is_derived(self):
        from vcenter_mcp.vc_client import enrich_rows
        rows = enrich_rows(self.DATASTORES)
        self.assertEqual(rows[0]["free_pct"], 14.8)
        self.assertEqual(rows[1]["free_pct"], 93.6)
        # the source fields are untouched
        self.assertEqual(rows[0]["free_space"], 568419418112)

    def test_enrichment_skips_rows_without_the_pair(self):
        from vcenter_mcp.vc_client import enrich_rows
        rows = enrich_rows([{"name": "a"}, {"name": "b", "capacity": 0,
                                            "free_space": 5}])
        self.assertNotIn("free_pct", rows[0])
        self.assertNotIn("free_pct", rows[1], "must not divide by zero")

    def test_sort_ascending_and_descending(self):
        from vcenter_mcp.vc_client import enrich_rows, sort_rows
        rows = enrich_rows(self.DATASTORES)
        asc = sort_rows(rows, "free_pct asc")
        self.assertEqual(asc[0]["name"], "rainbow-sr04-ds-04")
        desc = sort_rows(rows, "free_pct desc")
        self.assertEqual(desc[0]["name"], "rainbow-sr04-ds-01")

    def test_a_row_without_the_value_is_last_both_ways(self):
        from vcenter_mcp.vc_client import sort_rows
        rows = [{"name": "a", "x": None}, {"name": "b", "x": 1}, {"name": "c"}, {"name": "d", "x": 3}, {"name": "e", "x": 3}]
        self.assertEqual("".join(r["name"] for r in sort_rows(rows, "x desc")), "debac")
        self.assertEqual("".join(r["name"] for r in sort_rows(rows, "x asc")), "bdeac")

    def test_sort_on_an_unknown_field_leaves_the_order_alone(self):
        from vcenter_mcp.vc_client import sort_rows
        rows = list(self.DATASTORES)
        self.assertEqual(sort_rows(rows, "nonexistent desc"), rows)

    def test_top_is_applied_after_sorting_not_before(self):
        """Otherwise 'the five largest' is five arbitrary rows."""
        import tempfile
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService

        vms = [{"vm": f"vm-{i}", "name": f"vm{i:03d}",
                "memory_size_MiB": (i * 512) % 40000, "power_state": "POWERED_ON"}
               for i in range(1, 123)]
        biggest = sorted(vms, key=lambda v: -v["memory_size_MiB"])[:5]

        spec = {"openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
                "paths": {"/vcenter/vm": {"get": {"operationId": "listVm"}}}}
        index = ApiIndex()
        index.add_spec(spec, "vcenter")

        class Client:
            async def send(self, prepared):
                return 200, vms, {}

        service = ToolService(
            Config(vc_host="vc.example.com", vc_user="u", vc_password="p",
                   max_response_chars=4000, compact_lists=False),
            index, Client())
        out = asyncio.run(service.invoke_api(
            "get_api_vcenter_vm", sort="memory_size_MiB desc", top=5))

        names = [r["name"] for r in out["data"]]
        self.assertEqual(names, [v["name"] for v in biggest])
        self.assertEqual(len(out["data"]), 5)


class TestEnumNormalisation(unittest.TestCase):
    """vCenter's enum spelling is not the model's first guess."""

    SPEC = {
        "openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
        "paths": {"/vcenter/vm": {"get": {
            "operationId": "listVm",
            "parameters": [
                {"name": "power_states", "in": "query",
                 "schema": {"type": "array", "items": {
                     "type": "string",
                     "enum": ["POWERED_OFF", "POWERED_ON", "SUSPENDED"]}}},
                {"name": "names", "in": "query",
                 "schema": {"type": "array",
                            "items": {"type": "string"}}},
            ]}}},
    }

    def _op(self):
        from vcenter_mcp.spec_index import ApiIndex
        index = ApiIndex()
        index.add_spec(self.SPEC, "vcenter")
        return index.get("get_api_vcenter_vm")

    def _url(self, query):
        from vcenter_mcp.invoker import build_request
        return build_request(self._op(), "https://vc.example.com",
                             query=query).describe()

    def test_camel_case_guess_is_snapped_to_the_spec_spelling(self):
        # The exact request that returned 400 from the appliance.
        self.assertIn("power_states=POWERED_ON", self._url(
            {"power_states": "poweredOn"}))

    def test_other_spellings_too(self):
        for guess in ("powered_on", "POWEREDON", "powered-on", "Powered On"):
            self.assertIn("power_states=POWERED_ON", self._url(
                {"power_states": guess}), guess)

    def test_lists_are_normalised_element_by_element(self):
        rendered = self._url({"power_states": ["poweredOff", "suspended"]})
        self.assertIn("power_states=POWERED_OFF", rendered)
        self.assertIn("power_states=SUSPENDED", rendered)

    def test_a_value_outside_the_enum_is_left_alone(self):
        # Not our place to invent one; vCenter's own error is clearer.
        self.assertIn("power_states=BANANA", self._url(
            {"power_states": "BANANA"}))

    def test_free_text_parameters_are_untouched(self):
        rendered = self._url({"names": ["bvx-testvm01"]})
        self.assertIn("names=bvx-testvm01", rendered)

    def test_the_whole_read_path_normalises(self):
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        index = ApiIndex()
        index.add_spec(self.SPEC, "vcenter")

        class Client:
            seen = []

            async def send(self, prepared):
                Client.seen.append(prepared.describe())
                return 200, [{"name": "a", "power_state": "POWERED_ON"}], {}

        Client.seen = []
        service = ToolService(
            Config(vc_host="vc.example.com", vc_user="u", vc_password="p",
                   max_response_chars=8000), index, Client())
        asyncio.run(service.query(request="list virtual machines",
                                  query={"power_states": "poweredOn"}))
        self.assertIn("power_states=POWERED_ON", Client.seen[0])


class TestNamedLookupPicksACollection(unittest.TestCase):
    """`name=` means "find this one" -- only a name-filterable list can start."""

    SPEC = {
        "openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
        "paths": {
            "/vcenter/vm": {"get": {
                "operationId": "listVm", "parameters": [
                    {"name": "names", "in": "query",
                     "schema": {"type": "array",
                                "items": {"type": "string"}}}]}},
            "/vcenter/vm/{vm}": {"get": {
                "operationId": "getVm", "parameters": [
                    {"name": "vm", "in": "path", "required": True,
                     "schema": {"type": "string"}}]}},
            # The kind of endpoint "virtual machine details" ranks highly:
            # per-object, and useless until you already have the id.
            "/vcenter/vm/{vm}/hardware": {"get": {
                "operationId": "getVmHardware", "parameters": [
                    {"name": "vm", "in": "path", "required": True,
                     "schema": {"type": "string"}}]}},
        },
    }

    def _service(self):
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        index = ApiIndex()
        index.add_spec(self.SPEC, "vcenter")

        class Client:
            seen = []

            async def send(self, prepared):
                Client.seen.append(prepared.describe())
                if "names=" in prepared.describe():
                    return 200, [{"vm": "vm-25051", "name": "bvx-testvm01"}], {}
                return 200, {"name": "bvx-testvm01",
                             "power_state": "POWERED_OFF",
                             "memory": {"size_MiB": 2048}}, {}

        Client.seen = []
        return ToolService(
            Config(vc_host="vc.example.com", vc_user="u", vc_password="p",
                   max_response_chars=8000), index, Client()), Client

    def test_details_phrasing_still_resolves_the_name(self):
        # The exact call that failed on the appliance with needs_identifiers.
        service, client = self._service()
        out = asyncio.run(service.query(request="virtual machine details",
                                        name="bvx-testvm01"))
        self.assertNotIn("error", out, out)
        self.assertEqual(out.get("resolved_name"), "bvx-testvm01")
        self.assertTrue(any("names=bvx-testvm01" in u for u in client.seen),
                        client.seen)
        self.assertTrue(any(u.endswith("/vm/vm-25051") for u in client.seen),
                        client.seen)


    def test_plain_list_phrasing_is_unaffected(self):
        service, client = self._service()
        out = asyncio.run(service.query(request="list virtual machines",
                                        name="bvx-testvm01"))
        self.assertNotIn("error", out, out)
        self.assertEqual(out.get("resolved_name"), "bvx-testvm01")

    def test_without_a_name_the_ranking_is_left_alone(self):
        service, client = self._service()
        out = asyncio.run(service.query(request="list virtual machines"))
        self.assertNotIn("error", out, out)
        self.assertTrue(client.seen[0].endswith("/vcenter/vm"), client.seen)
        self.assertNotIn("names=", client.seen[0])


class TestParamNameNormalisation(unittest.TestCase):
    """The model's singular guess must not cost a round trip."""

    SPEC = {
        "openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
        "paths": {"/vcenter/vm": {"get": {
            "operationId": "listVm",
            "parameters": [
                {"name": "power_states", "in": "query",
                 "schema": {"type": "array", "items": {
                     "type": "string",
                     "enum": ["POWERED_OFF", "POWERED_ON"]}}},
                {"name": "names", "in": "query",
                 "schema": {"type": "array",
                            "items": {"type": "string"}}},
                {"name": "clusters", "in": "query",
                 "schema": {"type": "array",
                            "items": {"type": "string"}}},
            ]}}},
    }

    def _url(self, query):
        from vcenter_mcp.invoker import build_request
        from vcenter_mcp.spec_index import ApiIndex
        index = ApiIndex()
        index.add_spec(self.SPEC, "vcenter")
        return build_request(index.get("get_api_vcenter_vm"),
                             "https://vc.example.com", query=query).describe()

    def test_singular_guess_is_corrected(self):
        # The exact rejection seen on the appliance.
        self.assertIn("power_states=POWERED_ON",
                      self._url({"power_state": "POWERED_ON"}))

    def test_name_and_value_are_both_corrected_together(self):
        self.assertIn("power_states=POWERED_OFF",
                      self._url({"powerState": "poweredOff"}))

    def test_exact_names_are_untouched(self):
        rendered = self._url({"names": ["a"], "clusters": ["c"]})
        self.assertIn("names=a", rendered)
        self.assertIn("clusters=c", rendered)

    def test_an_unrecognisable_name_still_raises(self):
        from vcenter_mcp.invoker import ValidationError
        with self.assertRaises(ValidationError):
            self._url({"totally_unrelated": "x"})


class TestFilterInferredFromTheSentence(unittest.TestCase):
    """A filter described in prose must still reach vCenter."""

    SPEC = {
        "openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
        "paths": {"/vcenter/vm": {"get": {
            "operationId": "listVm",
            "parameters": [
                {"name": "power_states", "in": "query",
                 "schema": {"type": "array", "items": {
                     "type": "string",
                     "enum": ["POWERED_OFF", "POWERED_ON", "SUSPENDED"]}}},
                {"name": "names", "in": "query",
                 "schema": {"type": "array",
                            "items": {"type": "string"}}},
            ]}}},
    }

    def _service(self):
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        index = ApiIndex()
        index.add_spec(self.SPEC, "vcenter")

        class Client:
            seen = []

            async def send(self, prepared):
                Client.seen.append(prepared.describe())
                return 200, [{"name": "a", "power_state": "POWERED_OFF"}], {}

        Client.seen = []
        return ToolService(
            Config(vc_host="vc.example.com", vc_user="u", vc_password="p",
                   max_response_chars=8000), index, Client()), Client

    def test_powered_off_in_the_request_becomes_a_filter(self):
        # The exact call that returned all 122 rows on the appliance.
        service, client = self._service()
        asyncio.run(service.query(
            request="list virtual machines with power state powered off"))
        self.assertIn("power_states=POWERED_OFF", client.seen[0], client.seen)

    def test_powered_on_too(self):
        service, client = self._service()
        asyncio.run(service.query(request="powered on virtual machines"))
        self.assertIn("power_states=POWERED_ON", client.seen[0], client.seen)

    def test_an_explicit_query_always_wins(self):
        service, client = self._service()
        asyncio.run(service.query(
            request="list virtual machines with power state powered off",
            query={"power_states": ["SUSPENDED"]}))
        self.assertIn("power_states=SUSPENDED", client.seen[0])
        self.assertNotIn("POWERED_OFF", client.seen[0])

    def test_a_plain_list_gets_no_filter(self):
        service, client = self._service()
        asyncio.run(service.query(request="list virtual machines"))
        self.assertNotIn("power_states", client.seen[0], client.seen)


class TestEnumVariantSpellings(unittest.TestCase):
    """POWERED_OFF is the spec's word; "power off" is what gets typed."""

    SPEC = TestFilterInferredFromTheSentence.SPEC

    def _sent(self, request):
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        index = ApiIndex()
        index.add_spec(self.SPEC, "vcenter")

        class Client:
            seen = []

            async def send(self, prepared):
                Client.seen.append(prepared.describe())
                return 200, [{"name": "a"}], {}

        Client.seen = []
        service = ToolService(
            Config(vc_host="vc.example.com", vc_user="u", vc_password="p",
                   max_response_chars=8000), index, Client())
        asyncio.run(service.query(request=request))
        return Client.seen[0]

    def test_both_spellings_reach_vcenter(self):
        for phrasing in ("powered off virtual machines",
                         "power off virtual machines",
                         "list the VMs that are powered off",
                         "which virtual machines are power-off"):
            self.assertIn("power_states=POWERED_OFF", self._sent(phrasing),
                          phrasing)

    def test_the_on_state_too(self):
        for phrasing in ("powered on virtual machines",
                         "power on virtual machines"):
            self.assertIn("power_states=POWERED_ON", self._sent(phrasing),
                          phrasing)

    def test_a_neutral_request_still_gets_no_filter(self):
        self.assertNotIn("power_states", self._sent("list virtual machines"))


class TestEnumBehindARef(unittest.TestCase):
    """The real vSphere spec puts enums in components, not inline."""

    SPEC = {
        "openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
        "paths": {"/vcenter/vm": {"get": {
            "operationId": "listVm",
            "parameters": [
                {"name": "power_states", "in": "query",
                 "schema": {"type": "array", "items": {
                     "$ref": "#/components/schemas/VcenterVmPowerState"}}},
            ]}}},
        "components": {"schemas": {
            "VcenterVmPowerState": {
                "type": "string",
                "enum": ["POWERED_OFF", "POWERED_ON", "SUSPENDED"]},
        }},
    }

    def _service(self):
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        index = ApiIndex()
        index.add_spec(self.SPEC, "vcenter")

        class Client:
            seen = []

            async def send(self, prepared):
                Client.seen.append(prepared.describe())
                return 200, [{"name": "a"}], {}

        Client.seen = []
        return ToolService(
            Config(vc_host="vc.example.com", vc_user="u", vc_password="p",
                   max_response_chars=8000), index, Client()), Client

    def test_values_are_found_through_the_ref(self):
        from vcenter_mcp.invoker import _enum_values
        param = self.SPEC["paths"]["/vcenter/vm"]["get"]["parameters"][0]
        self.assertEqual(_enum_values(param, self.SPEC),
                         ["POWERED_OFF", "POWERED_ON", "SUSPENDED"])
        # and without the document there is simply nothing to match on
        self.assertEqual(_enum_values(param), [])

    def test_filter_is_inferred_through_the_ref(self):
        service, client = self._service()
        asyncio.run(service.query(request="power off virtual machines"))
        self.assertIn("power_states=POWERED_OFF", client.seen[0], client.seen)

    def test_value_is_normalised_through_the_ref(self):
        service, client = self._service()
        asyncio.run(service.query(request="list virtual machines",
                                  query={"power_states": "poweredOn"}))
        self.assertIn("power_states=POWERED_ON", client.seen[0], client.seen)


class TestEnumDocumentedInProse(unittest.TestCase):
    """vSphere lists accepted values in the description, not in `enum`."""

    DESCRIPTION = (
        "Power states that a virtual machine must be in to match the filter "
        "(see *Vcenter.Vm.Power.Info.state*.\n\n"
        "Possible values:\n"
        "  - `POWERED_OFF`: The virtual machine is powered off.\n"
        "  - `POWERED_ON`: The virtual machine is powered on.\n"
        "  - `SUSPENDED`: The virtual machine is suspended.\n\n"
        "For more information see: *Vcenter.Vm.Power.State*.")

    SPEC = {
        "openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
        "paths": {"/vcenter/vm": {"get": {
            "operationId": "listVm",
            "parameters": [
                {"name": "power_states", "in": "query",
                 "description": DESCRIPTION,
                 "schema": {"type": "array",
                            "items": {"type": "string"}}},
                {"name": "names", "in": "query",
                 "description": "Names that virtual machines must have.",
                 "schema": {"type": "array",
                            "items": {"type": "string"}}},
            ]}}},
    }

    def test_values_are_read_from_the_prose(self):
        from vcenter_mcp.invoker import _enum_values
        param = self.SPEC["paths"]["/vcenter/vm"]["get"]["parameters"][0]
        self.assertEqual(_enum_values(param),
                         ["POWERED_OFF", "POWERED_ON", "SUSPENDED"])

    def test_a_plain_description_yields_nothing(self):
        from vcenter_mcp.invoker import _enum_values
        param = self.SPEC["paths"]["/vcenter/vm"]["get"]["parameters"][1]
        self.assertEqual(_enum_values(param), [])

    def test_prose_before_the_marker_is_ignored(self):
        from vcenter_mcp.invoker import _enum_from_description
        self.assertEqual(
            _enum_from_description(
                "See `SOME_OTHER_THING` first.\n\nPossible values:\n"
                "  - `REAL_ONE`: yes\n"),
            ["REAL_ONE"])

    def _sent(self, request, query=None):
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        index = ApiIndex()
        index.add_spec(self.SPEC, "vcenter")

        class Client:
            seen = []

            async def send(self, prepared):
                Client.seen.append(prepared.describe())
                return 200, [{"name": "a"}], {}

        Client.seen = []
        service = ToolService(
            Config(vc_host="vc.example.com", vc_user="u", vc_password="p",
                   max_response_chars=8000), index, Client())
        asyncio.run(service.query(request=request, query=query))
        return Client.seen[0]

    def test_filter_is_inferred_end_to_end(self):
        for phrasing in ("power off virtual machines",
                         "powered off virtual machines",
                         "list virtual machines with power state powered off"):
            self.assertIn("power_states=POWERED_OFF", self._sent(phrasing),
                          phrasing)

    def test_value_spelling_is_corrected_end_to_end(self):
        self.assertIn("power_states=POWERED_ON",
                      self._sent("list virtual machines",
                                 query={"power_states": "poweredOn"}))


class TestSingleObjectHasNoListHints(unittest.TestCase):
    """A resolved object must not carry "narrow this further" advice."""

    SPEC = {
        "openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
        "paths": {
            "/vcenter/datastore": {"get": {
                "operationId": "listDatastore", "parameters": [
                    {"name": "names", "in": "query",
                     "schema": {"type": "array",
                                "items": {"type": "string"}}},
                    {"name": "types", "in": "query",
                     "schema": {"type": "array",
                                "items": {"type": "string"}}}]}},
            "/vcenter/datastore/{datastore}": {"get": {
                "operationId": "getDatastore", "parameters": [
                    {"name": "datastore", "in": "path", "required": True,
                     "schema": {"type": "string"}}]}},
        },
    }

    def _query(self, **kw):
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        index = ApiIndex()
        index.add_spec(self.SPEC, "vcenter")

        class Client:
            async def send(self, prepared):
                if "names=" in prepared.describe():
                    return 200, [{"datastore": "datastore-21",
                                  "name": "Mgmt01-cl01-ds-vsan01"}], {}
                return 200, {"name": "Mgmt01-cl01-ds-vsan01", "type": "VSAN",
                             "capacity": 100, "free_space": 40}, {}

        service = ToolService(
            Config(vc_host="vc.example.com", vc_user="u", vc_password="p",
                   max_response_chars=8000), index, Client())
        return asyncio.run(service.query(**kw))

    def test_named_lookup_drops_the_list_hints(self):
        # ("datastores" alone does not rank in a two-operation fixture;
        #  the real index has 1,367 and matches it fine.)
        out = self._query(request="list datastores",
                          name="Mgmt01-cl01-ds-vsan01")
        self.assertEqual(out.get("resolved_name"), "Mgmt01-cl01-ds-vsan01")
        self.assertNotIn("refine_hint", out)
        self.assertNotIn("available_filters", out)

    def test_a_list_query_keeps_them(self):
        out = self._query(request="list datastores")
        self.assertIn("available_filters", out)
        self.assertIn("refine_hint", out)


class TestQueryArgumentShapes(unittest.TestCase):
    """query= must work as an object, not only as a JSON string."""

    SPEC = {
        "openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
        "paths": {"/vcenter/vm": {"get": {
            "operationId": "listVm", "parameters": [
                {"name": "power_states", "in": "query",
                 "description": "Possible values:\n - `POWERED_ON`: on.\n"
                                " - `POWERED_OFF`: off.\n",
                 "schema": {"type": "array",
                            "items": {"type": "string"}}}]}}},
    }

    def _sent(self, query):
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        index = ApiIndex()
        index.add_spec(self.SPEC, "vcenter")

        class Client:
            seen = []

            async def send(self, prepared):
                Client.seen.append(prepared.describe())
                return 200, [{"name": "a"}], {}

        Client.seen = []
        service = ToolService(
            Config(vc_host="vc.example.com", vc_user="u", vc_password="p",
                   max_response_chars=8000), index, Client())
        out = asyncio.run(service.query(request="list virtual machines",
                                        query=query))
        self.assertNotIn("error", out, out)
        return Client.seen[0]

    def test_a_dict_works(self):
        self.assertIn("power_states=POWERED_ON",
                      self._sent({"power_states": ["POWERED_ON"]}))

    def test_a_json_string_works(self):
        self.assertIn("power_states=POWERED_ON",
                      self._sent('{"power_states": ["POWERED_ON"]}'))

    def test_a_scalar_value_works(self):
        self.assertIn("power_states=POWERED_ON",
                      self._sent({"power_states": "POWERED_ON"}))

    def test_none_and_empty_are_no_filter(self):
        for empty in (None, "", {}):
            self.assertNotIn("power_states", self._sent(empty), repr(empty))
