"""Core tests -- no MCP runtime and no live vCenter required.

Run with:  PYTHONPATH=src python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.config import Config                                   # noqa: E402
from vcenter_mcp.invoker import (Policy, PolicyError, ValidationError,  # noqa: E402
                                 build_request)
from vcenter_mcp.schema_utils import (body_schema_of, example_from_schema,  # noqa: E402
                                      summarize_schema)
from vcenter_mcp.spec_index import ApiIndex, tokenize                   # noqa: E402
from vcenter_mcp.tools import ToolService                               # noqa: E402
from vcenter_mcp.vc_client import redact, truncate_json                 # noqa: E402

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "mini-vcenter.yaml")


def load_index() -> ApiIndex:
    index = ApiIndex()
    index.load_path(FIXTURE)
    return index


def make_config(**overrides) -> Config:
    base = dict(vc_host="vcsa.lab.local", vc_user="svc@vsphere.local",
                vc_password="secret", read_only=True, require_confirm=True)
    base.update(overrides)
    return Config(**base)


class TestTokenizer(unittest.TestCase):
    def test_splits_camel_and_punctuation(self):
        self.assertEqual(tokenize("listVmSnapshot"), ["list", "vm", "snapshot"])
        self.assertEqual(tokenize("/api/vcenter/vm/{vm}/power/stop"),
                         ["api", "vcenter", "vm", "vm", "power", "stop"])

    def test_empty(self):
        self.assertEqual(tokenize(""), [])


class TestIndex(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = load_index()

    def test_all_operations_indexed(self):
        stats = self.index.stats()
        self.assertEqual(stats["operations"], 11)
        self.assertEqual(stats["by_method"], {"DELETE": 1, "GET": 7, "POST": 3})

    def test_lookup_by_canonical_id(self):
        op = self.index.get("get_api_vcenter_vm")
        self.assertIsNotNone(op)
        self.assertEqual(op.path, "/api/vcenter/vm")
        self.assertEqual(op.method, "get")

    def test_lookup_by_method_and_path(self):
        op = self.index.get("GET /api/vcenter/vm/{vm}")
        self.assertIsNotNone(op)
        self.assertEqual(op.method, "get")

    def test_unknown_lookup_returns_none(self):
        self.assertIsNone(self.index.get("no_such_operation_at_all"))

    def test_category_derivation(self):
        op = self.index.get("post_api_vcenter_vm_vm_power_stop")
        self.assertEqual(op.category, "vcenter.vm.power")  # {vm} placeholder is skipped
        self.assertTrue(op.is_mutating)

    def test_categories_listing(self):
        cats = self.index.categories(depth=2)
        names = {c["category"] for c in cats}
        self.assertIn("vcenter.vm", names)
        self.assertIn("appliance.system", names)

    def test_search_ranks_power_off_to_stop(self):
        hits = self.index.search("power off a virtual machine", limit=3)
        self.assertEqual(hits[0][0].path, "/api/vcenter/vm/{vm}/power/stop")

    def test_search_synonym_esxi_to_host(self):
        hits = self.index.search("list all esxi hosts", limit=3)
        self.assertEqual(hits[0][0].path, "/api/vcenter/host")

    def test_search_filters(self):
        hits = self.index.search("virtual machine", limit=20, include_mutating=False)
        self.assertTrue(all(not op.is_mutating for op, _ in hits))

        hits = self.index.search("virtual machine", limit=20, method="delete")
        self.assertTrue(all(op.method == "delete" for op, _ in hits))

        hits = self.index.search("vm", limit=20, category="appliance")
        self.assertTrue(all(op.category.startswith("appliance") for op, _ in hits))

    def test_prefix_fallback(self):
        # "datast" is not a token in the index; prefix matching should still hit
        hits = self.index.search("datast", limit=3)
        self.assertTrue(any("datastore" in op.path for op, _ in hits))


class TestSchemaUtils(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = load_index()
        cls.doc = cls.index.specs["mini-vcenter"]

    def test_ref_resolution_and_enum(self):
        schema = summarize_schema(
            {"$ref": "#/components/schemas/VmPowerState"}, self.doc)
        self.assertEqual(schema["enum"], ["POWERED_OFF", "POWERED_ON", "SUSPENDED"])
        self.assertEqual(schema["title"], "VmPowerState")

    def test_recursive_schema_is_guarded(self):
        # VmInfo.parent points back at VmInfo -- must not recurse forever
        schema = summarize_schema(
            {"$ref": "#/components/schemas/VmInfo"}, self.doc, max_depth=6)
        self.assertIn("properties", schema)
        parent = schema["properties"]["parent"]
        self.assertTrue("recursive" in str(parent) or "elided" in str(parent))

    def test_depth_budget_elides(self):
        schema = summarize_schema(
            {"$ref": "#/components/schemas/VmCreateSpec"}, self.doc, max_depth=1)
        placement = schema["properties"]["placement"]
        self.assertEqual(placement.get("type"), "object")
        self.assertIn("elided", placement.get("note", ""))

    def test_body_schema_and_example(self):
        op = self.index.get("post_api_vcenter_vm")
        raw = body_schema_of(op.request_body, self.doc)
        summary = summarize_schema(raw, self.doc, max_depth=4)
        self.assertEqual(sorted(summary["required"]),
                         ["guest_OS", "name", "placement"])
        example = example_from_schema(summary)
        self.assertEqual(set(example), {"name", "guest_OS", "placement"})
        self.assertEqual(example["guest_OS"], "RHEL_9_64")
        self.assertEqual(set(example["placement"]), {"folder", "resource_pool"})


class TestRequestBuilding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = load_index()

    def test_path_param_substitution_and_encoding(self):
        op = self.index.get("get_api_vcenter_vm_vm")
        prepared = build_request(op, "https://vcsa.lab.local",
                                 path_params={"vm": "vm-12/34"})
        self.assertEqual(prepared.url,
                         "https://vcsa.lab.local/api/vcenter/vm/vm-12%2F34")
        self.assertEqual(prepared.method, "GET")

    def test_missing_path_param_rejected(self):
        op = self.index.get("get_api_vcenter_vm_vm")
        with self.assertRaises(ValidationError) as ctx:
            build_request(op, "https://vcsa.lab.local")
        self.assertIn("vm", str(ctx.exception))

    def test_unknown_query_param_rejected(self):
        op = self.index.get("get_api_vcenter_vm")
        with self.assertRaises(ValidationError) as ctx:
            build_request(op, "https://vcsa.lab.local", query={"nope": 1})
        self.assertIn("nope", str(ctx.exception))

    def test_known_query_param_accepted(self):
        op = self.index.get("get_api_vcenter_vm")
        prepared = build_request(op, "https://vcsa.lab.local",
                                 query={"names": ["web01"]})
        self.assertEqual(prepared.query, {"names": ["web01"]})

    def test_strict_false_allows_anything(self):
        op = self.index.get("get_api_vcenter_vm")
        prepared = build_request(op, "https://vcsa.lab.local",
                                 query={"anything": 1}, strict=False)
        self.assertEqual(prepared.query, {"anything": 1})


class TestPolicy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = load_index()
        cls.get_op = cls.index.get("get_api_vcenter_vm")
        cls.del_op = cls.index.get("delete_api_vcenter_vm_vm")

    def test_read_only_blocks_mutation(self):
        policy = Policy(read_only=True)
        policy.check(self.get_op, confirmed=False)          # allowed
        with self.assertRaises(PolicyError):
            policy.check(self.del_op, confirmed=True)

    def test_confirmation_required(self):
        policy = Policy(read_only=False, require_confirm=True)
        with self.assertRaises(PolicyError):
            policy.check(self.del_op, confirmed=False)
        policy.check(self.del_op, confirmed=True)           # allowed

    def test_deny_pattern(self):
        policy = Policy(read_only=False, require_confirm=False,
                        deny_patterns=["/api/vcenter/vm/*"])
        with self.assertRaises(PolicyError):
            policy.check(self.del_op, confirmed=True)
        policy.check(self.get_op, confirmed=True)           # not matched

    def test_allow_list_is_exclusive(self):
        policy = Policy(read_only=False, require_confirm=False,
                        allow_patterns=["/api/appliance/*"])
        with self.assertRaises(PolicyError):
            policy.check(self.get_op, confirmed=True)


class FakeClient:
    """Records requests and returns a canned response."""

    def __init__(self, status=200, payload=None):
        self.status = status
        self.payload = payload if payload is not None else [{"vm": "vm-101"}]
        self.sent = []

    async def send(self, prepared):
        self.sent.append(prepared)
        return self.status, self.payload, {}

    async def health(self):
        return {"host": "vcsa.lab.local", "authenticated": True}


class TestToolService(unittest.TestCase):
    def setUp(self):
        self.index = load_index()

    def service(self, **cfg):
        client = FakeClient(**cfg.pop("client", {})) if "client" in cfg else FakeClient()
        return ToolService(make_config(**cfg), self.index, client), client

    def test_search_tool_shape(self):
        service, _ = self.service()
        out = service.search_api("power off vm", limit=3)
        self.assertEqual(len(out["results"]), 3)
        self.assertIn("op_id", out["results"][0])
        self.assertIn("next_step", out)

    def test_describe_unknown_suggests(self):
        service, _ = self.service()
        out = service.describe_api("powr_off_vm")
        self.assertIn("error", out)
        self.assertTrue(out["did_you_mean"])

    def test_describe_includes_body_and_example(self):
        service, _ = self.service()
        out = service.describe_api("post_api_vcenter_vm")
        self.assertEqual(out["method"], "POST")
        self.assertTrue(out["mutating"])
        self.assertIn("name", out["request_body"]["properties"])
        self.assertIn("name", out["example_call"]["body"])

    def test_invoke_get_succeeds(self):
        service, client = self.service()
        out = asyncio.run(service.invoke_api("get_api_vcenter_vm"))
        self.assertTrue(out["ok"])
        self.assertEqual(out["data"], [{"vm": "vm-101"}])
        self.assertEqual(client.sent[0].url,
                         "https://vcsa.lab.local/api/vcenter/vm")

    def test_invoke_mutation_blocked_in_read_only(self):
        service, client = self.service()
        out = asyncio.run(service.invoke_api(
            "post_api_vcenter_vm_vm_power_stop",
            path_params={"vm": "vm-101"}, confirm=True))
        self.assertEqual(out["error"], "blocked_by_policy")
        self.assertEqual(client.sent, [])

    def test_invoke_mutation_needs_confirmation(self):
        service, client = self.service(read_only=False)
        out = asyncio.run(service.invoke_api(
            "post_api_vcenter_vm_vm_power_stop", path_params={"vm": "vm-101"}))
        self.assertEqual(out["error"], "blocked_by_policy")
        self.assertIn("confirm=true", out["detail"])

        out = asyncio.run(service.invoke_api(
            "post_api_vcenter_vm_vm_power_stop",
            path_params={"vm": "vm-101"}, confirm=True))
        self.assertTrue(out["ok"])
        self.assertEqual(client.sent[0].url,
                         "https://vcsa.lab.local/api/vcenter/vm/vm-101/power/stop")

    def test_invoke_missing_param_gives_hint(self):
        service, _ = self.service()
        out = asyncio.run(service.invoke_api("get_api_vcenter_vm_vm"))
        self.assertEqual(out["error"], "invalid_arguments")
        self.assertIn("vcenter_describe_api", out["hint"])

    def test_error_status_gets_hint(self):
        service = ToolService(make_config(), self.index,
                              FakeClient(status=403, payload={"msg": "denied"}))
        out = asyncio.run(service.invoke_api("get_api_vcenter_vm"))
        self.assertFalse(out["ok"])
        self.assertIn("privilege", out["hint"])

    def test_raw_request_respects_policy(self):
        service, _ = self.service()
        out = asyncio.run(service.raw_request("DELETE", "/api/vcenter/vm/vm-1",
                                              confirm=True))
        self.assertEqual(out["error"], "blocked_by_policy")

    def test_server_info(self):
        service, _ = self.service()
        out = asyncio.run(service.server_info())
        self.assertEqual(out["spec_index"]["operations"], 11)
        self.assertTrue(out["policy"]["read_only"])
        self.assertTrue(out["vcenter"]["authenticated"])


class TestResponseHygiene(unittest.TestCase):
    def test_redaction_is_recursive(self):
        cleaned = redact({"password": "p", "nested": {"session_id": "s", "ok": 1}})
        self.assertEqual(cleaned["password"], "***REDACTED***")
        self.assertEqual(cleaned["nested"]["session_id"], "***REDACTED***")
        self.assertEqual(cleaned["nested"]["ok"], 1)

    def test_list_truncation_keeps_prefix(self):
        payload = [{"vm": f"vm-{i}", "name": "x" * 50} for i in range(500)]
        out, truncated = truncate_json(payload, 2000)
        self.assertTrue(truncated)
        self.assertTrue(out["_truncated"])
        self.assertLess(len(out["items"]), 500)
        self.assertEqual(out["items"][0]["vm"], "vm-0")

    def test_small_payload_untouched(self):
        out, truncated = truncate_json({"a": 1}, 2000)
        self.assertFalse(truncated)
        self.assertEqual(out, {"a": 1})


class TestConfig(unittest.TestCase):
    def test_validation_reports_missing(self):
        problems = Config().validate()
        self.assertTrue(any("VC_HOST" in p for p in problems))

    def test_base_url(self):
        self.assertEqual(make_config().base_url, "https://vcsa.lab.local")

    def test_from_env_strips_scheme(self):
        os.environ["VC_HOST"] = "https://vcsa.lab.local/"
        try:
            self.assertEqual(Config.from_env().vc_host, "vcsa.lab.local")
        finally:
            del os.environ["VC_HOST"]


if __name__ == "__main__":
    unittest.main(verbosity=2)
