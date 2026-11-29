"""이름으로 부른 것을 식별자로 바꿔 필터에 넣는 경로.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_filter_names
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.config import Config                       # noqa: E402
from vcenter_mcp.overview import looks_like_identifier      # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                 # noqa: E402
from vcenter_mcp.tools import ToolService                   # noqa: E402

ARRAY = {"type": "array", "items": {"type": "string"}}
SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
    "/api/vcenter/vm": {"get": {
        "operationId": "list_vm", "summary": "list virtual machines",
        "parameters": [{"name": "names", "in": "query", "schema": ARRAY},
                       {"name": "datastores", "in": "query", "schema": ARRAY},
                       {"name": "power_states", "in": "query", "schema": ARRAY}],
        "responses": {"200": {"description": "ok"}}}},
    "/api/vcenter/datastore": {"get": {
        "operationId": "list_ds", "summary": "list datastores",
        "parameters": [{"name": "names", "in": "query", "schema": ARRAY}],
        "responses": {"200": {"description": "ok"}}}},
}}

ON_DS = [{"vm": "vm-1", "name": "web01", "power_state": "POWERED_ON"},
         {"vm": "vm-2", "name": "web02", "power_state": "POWERED_ON"}]
ALL_VMS = ON_DS + [{"vm": "vm-9", "name": "other", "power_state": "POWERED_OFF"}]


class Client:
    def __init__(self):
        self.sent = []

    async def send(self, prepared):
        self.sent.append(prepared.describe())
        path = prepared.url.split("://", 1)[-1].split("/", 1)[-1].split("?")[0]
        if path == "api/vcenter/datastore":
            wanted = prepared.query.get("names") or []
            rows = [{"datastore": "datastore-42", "name": "rainbow-sr04-ds-04",
                     "capacity": 1, "free_space": 1}]
            return 200, [r for r in rows if r["name"] in wanted] if wanted else rows, {}
        if path == "api/vcenter/vm":
            # 실제 vCenter 는 datastores 를 식별자로만 받는다. 이름을 넣으면
            # 걸러지지 않는다. 대역도 그렇게 굴어야 테스트가 의미를 가진다.
            wanted = prepared.query.get("datastores") or []
            if wanted == ["datastore-42"]:
                return 200, list(ON_DS), {}
            return 200, list(ALL_VMS), {}
        return 200, [], {}


def service():
    index = ApiIndex()
    index.add_spec(SPEC, "vcenter")
    client = Client()
    return ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                              max_response_chars=4000), index, client), client


def rows_of(out):
    data = out["data"]
    if isinstance(data, dict) and data.get("_format") == "markdown":
        return [line for line in data["table"].split("\n")[2:] if line]
    return data.get("rows", data) if isinstance(data, dict) else data


class TestMoidShape(unittest.TestCase):
    def test_what_an_identifier_looks_like(self):
        for value in ("vm-101", "datastore-12", "domain-c7", "group-v4",
                      "resgroup-8", "network-13"):
            self.assertTrue(looks_like_identifier(value), value)

    def test_what_a_name_looks_like(self):
        for value in ("rainbow-sr04-ds-04", "bvx-testvm01", "vsanDatastore",
                      "esx01.lab.local", ""):
            self.assertFalse(looks_like_identifier(value), value)


class TestFilterNameResolution(unittest.TestCase):
    def test_a_datastore_name_becomes_an_identifier(self):
        svc, client = service()
        out = asyncio.run(svc.query(
            request="rainbow-sr04-ds-04 에 있는 VM 목록",
            query={"datastores": ["rainbow-sr04-ds-04"]}))
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(rows_of(out)), 2)
        self.assertEqual(out["resolved_filter_names"],
                         {"rainbow-sr04-ds-04": "datastore-42"})
        self.assertTrue(any("datastores=datastore-42" in c for c in client.sent),
                        client.sent)

    def test_the_json_string_form_resolves_too(self):
        # 실환경에서 오는 모양. 문자열로 오면 이름을 식별자로 바꾸는 코드가
        # 건너뛰어지고 있었다.
        svc, client = service()
        out = asyncio.run(svc.query(
            request="rainbow-sr04-ds-04 에 있는 VM 목록",
            query='{"datastores": ["rainbow-sr04-ds-04"]}'))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["resolved_filter_names"],
                         {"rainbow-sr04-ds-04": "datastore-42"})

    def test_an_identifier_is_left_alone(self):
        svc, client = service()
        out = asyncio.run(svc.query(request="VM 목록",
                                    query={"datastores": ["datastore-42"]}))
        self.assertTrue(out["ok"], out)
        self.assertNotIn("resolved_filter_names", out)
        # 이름을 찾는 왕복이 없어야 한다.
        self.assertFalse(any("api/vcenter/datastore" in c for c in client.sent),
                         client.sent)

    def test_an_unknown_name_says_so_instead_of_filtering_on_nothing(self):
        svc, _ = service()
        out = asyncio.run(svc.query(request="VM 목록",
                                    query={"datastores": ["no-such-store"]}))
        self.assertEqual(out.get("error"), "not_found")
        self.assertIn("datastores", out["detail"])

    def test_other_filters_are_untouched(self):
        svc, client = service()
        out = asyncio.run(svc.query(request="VM 목록",
                                    query={"power_states": ["POWERED_ON"]}))
        self.assertTrue(out["ok"], out)
        self.assertNotIn("resolved_filter_names", out)


if __name__ == "__main__":
    unittest.main()
