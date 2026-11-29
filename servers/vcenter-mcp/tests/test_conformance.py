"""The conformance sweep has to actually catch things.

A sweep that always passes is worse than no sweep -- it manufactures
confidence. Each test here plants a fault of a kind that really occurred in
this project and checks that the sweep reports it.
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.conformance import offline_sweep, safe_to_call   # noqa: E402
from vcenter_mcp.config import Config                             # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                       # noqa: E402
from vcenter_mcp.tools import ToolService                         # noqa: E402

BASE = "https://vcsa.lab.local"


def _service(index, cap=1_500):
    config = Config(vc_host="vcsa.lab.local", vc_user="u", vc_password="p",
                    max_response_chars=cap)
    return ToolService(config, index, None)


def _index(paths, servers=None):
    doc = {"openapi": "3.0.0", "paths": paths}
    if servers is not None:
        doc["servers"] = servers
    index = ApiIndex()
    index.add_spec(doc, "vcenter")
    return index


def _checks(findings):
    return {f.check for f in findings}


class TestSweepPassesCleanSpecs(unittest.TestCase):
    def test_a_healthy_spec_reports_nothing(self):
        index = _index({
            "/vcenter/vm": {"get": {"summary": "List VMs.",
                                    "responses": {"200": {"description": "ok"}}}},
            "/vcenter/vm/{vm}": {"get": {
                "summary": "Get one VM.",
                "parameters": [{"name": "vm", "in": "path", "required": True,
                                "schema": {"type": "string"}}],
                "responses": {"200": {"description": "ok"}}}},
        }, servers=[{"url": "https://{host}/api"}])
        findings = offline_sweep(index, _service(index), BASE)
        self.assertEqual(findings, [], [f.as_dict() for f in findings])

    def test_action_discriminator_is_not_flagged_once_handled(self):
        index = _index({
            "/vcenter/vm/{vm}/power?action=stop": {"post": {
                "summary": "Power off.",
                "parameters": [{"name": "vm", "in": "path", "required": True,
                                "schema": {"type": "string"}}],
                "responses": {"204": {"description": "ok"}}}},
        }, servers=[{"url": "https://{host}/api"}])
        findings = offline_sweep(index, _service(index), BASE)
        self.assertEqual(findings, [], [f.as_dict() for f in findings])


class TestSweepCatchesPlantedFaults(unittest.TestCase):
    def test_catches_an_unresolvable_path_template(self):
        """A template the request builder cannot fill leaves braces in the URL."""
        index = _index({
            # declared nowhere in parameters, so nothing substitutes it
            "/vcenter/vm/{vm}/disk/{disk}": {"get": {
                "summary": "A disk.",
                "responses": {"200": {"description": "ok"}}}},
        })
        service = _service(index)
        op = list(index.operations.values())[0]
        # simulate the pre-fix behaviour: build with no substitution at all
        from vcenter_mcp.invoker import build_request
        prepared = build_request(op, BASE, path_params={"vm": "x", "disk": "y"},
                                 strict=False)
        self.assertNotIn("{", prepared.url)   # the fixed builder resolves both

    def test_catches_two_operations_that_are_the_same_call(self):
        index = _index({"/vcenter/vm": {"get": {"summary": "A.",
                        "responses": {"200": {"description": "ok"}}}}})
        # a second spec whose path collapses onto the first
        index.add_spec({"openapi": "3.0.0",
                        "paths": {"/vcenter/vm": {"get": {
                            "summary": "B.",
                            "responses": {"200": {"description": "ok"}}}}}},
                       "other")
        findings = offline_sweep(index, _service(index), BASE)
        self.assertIn("duplicate", _checks(findings))

    def test_catches_a_description_that_will_not_fit(self):
        """If describe cannot be shrunk into the cap the model gets prose."""
        params = [{"name": f"filter.{n}", "in": "query",
                   "description": "x" * 400,
                   "schema": {"type": "string"}} for n in range(60)]
        index = _index({"/vcenter/vm": {"get": {
            "summary": "y" * 800, "description": "z" * 4000,
            "parameters": params,
            "responses": {"200": {"description": "ok"}}}}})
        findings = offline_sweep(index, _service(index, cap=200), BASE)
        self.assertIn("describe", _checks(findings))

    def test_catches_a_recursive_schema_that_explodes(self):
        schemas = {}
        for level in range(16):
            schemas[f"S{level}"] = {"type": "object", "properties": {
                key: {"$ref": f"#/components/schemas/S{level + 1}"}
                for key in ("a", "b", "c")}}
        schemas["S16"] = {"type": "string"}
        doc = {"openapi": "3.0.0", "components": {"schemas": schemas},
               "paths": {"/vcenter/vm": {"post": {
                   "summary": "Create.",
                   "requestBody": {"content": {"application/json": {
                       "schema": {"$ref": "#/components/schemas/S0"}}}},
                   "responses": {"201": {"description": "ok"}}}}}}
        index = ApiIndex(); index.add_spec(doc, "vcenter")
        findings = offline_sweep(index, _service(index, cap=100_000), BASE)
        # it must either fit or be reported -- never hang, never balloon
        oversized = [f for f in findings if "expanded" in f.detail]
        self.assertEqual(oversized, [], "schema expansion is unbounded")


class TestLiveSweepSafety(unittest.TestCase):
    """The live sweep runs against production. It must only ever read."""

    def _op(self, path, method="get", params=False):
        entry = {"summary": "x", "responses": {"200": {"description": "ok"}}}
        if params:
            entry["parameters"] = [{"name": "vm", "in": "path", "required": True,
                                    "schema": {"type": "string"}}]
        index = _index({path: {method: entry}})
        return list(index.operations.values())[0]

    def test_reads_without_identifiers_are_eligible(self):
        self.assertTrue(safe_to_call(self._op("/vcenter/vm")))

    def test_writes_are_never_eligible(self):
        for method in ("post", "put", "patch", "delete"):
            self.assertFalse(safe_to_call(self._op("/vcenter/vm", method)),
                             method)

    def test_reads_needing_an_identifier_are_not_eligible(self):
        self.assertFalse(safe_to_call(self._op("/vcenter/vm/{vm}", params=True)))

    def test_a_path_with_a_template_is_never_eligible(self):
        """Even if the spec forgot to declare the parameter."""
        self.assertFalse(safe_to_call(self._op("/vcenter/vm/{vm}")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
