"""여유가 부족한 데이터스토어와 그 위의 VM 을 한 번에 답하는 경로.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_datastore_pressure
"""
from __future__ import annotations

import asyncio
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.config import Config                          # noqa: E402
from vcenter_mcp.overview import (free_pct_threshold,          # noqa: E402
                                  wants_datastore_pressure)
from vcenter_mcp.spec_index import ApiIndex                    # noqa: E402
from vcenter_mcp import tools as tools_module                  # noqa: E402
from vcenter_mcp import vim_client                            # noqa: E402
from vcenter_mcp.tools import ToolService, wire_len            # noqa: E402

ARRAY = {"type": "array", "items": {"type": "string"}}
def spec(with_datastore_filter: bool):
    params = [{"name": "names", "in": "query", "schema": ARRAY}]
    if with_datastore_filter:
        params.append({"name": "datastores", "in": "query", "schema": ARRAY})
    return {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
        "/api/vcenter/vm": {"get": {
            "operationId": "list_vm", "summary": "list virtual machines",
            "parameters": params,
            "responses": {"200": {"description": "ok"}}}},
        "/api/vcenter/datastore": {"get": {
            "operationId": "list_ds", "summary": "list datastores",
            "parameters": [{"name": "names", "in": "query", "schema": ARRAY}],
            "responses": {"200": {"description": "ok"}}}},
    }}


SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
    "/api/vcenter/vm": {"get": {
        "operationId": "list_vm", "summary": "list virtual machines",
        "parameters": [{"name": "names", "in": "query", "schema": ARRAY},
                       {"name": "datastores", "in": "query", "schema": ARRAY}],
        "responses": {"200": {"description": "ok"}}}},
    "/api/vcenter/datastore": {"get": {
        "operationId": "list_ds", "summary": "list datastores",
        "parameters": [{"name": "names", "in": "query", "schema": ARRAY}],
        "responses": {"200": {"description": "ok"}}}},
}}

GIB = 1024 ** 3
STORES = [
    {"datastore": "datastore-1", "name": "tight", "type": "VMFS",
     "capacity": 500 * GIB, "free_space": 50 * GIB},          # 10%
    {"datastore": "datastore-2", "name": "roomy", "type": "VSAN",
     "capacity": 1000 * GIB, "free_space": 600 * GIB},        # 60%
    {"datastore": "datastore-3", "name": "middling", "type": "NFS",
     "capacity": 200 * GIB, "free_space": 30 * GIB},          # 15%
]
ON = {"datastore-1": [{"vm": "vm-1", "name": "web01"},
                      {"vm": "vm-2", "name": "web02"}],
      "datastore-3": [{"vm": "vm-3", "name": "db01"}]}


class Client:
    def __init__(self):
        self.sent = []

    async def send(self, prepared):
        self.sent.append(prepared.describe())
        path = prepared.url.split("://", 1)[-1].split("/", 1)[-1].split("?")[0]
        if path == "api/vcenter/datastore":
            return 200, list(STORES), {}
        if path == "api/vcenter/vm":
            wanted = prepared.query.get("datastores") or []
            if wanted:
                return 200, list(ON.get(wanted[0], [])), {}
            return 200, [v for rows in ON.values() for v in rows], {}
        return 200, [], {}


def service(cap=2800):
    index = ApiIndex()
    index.add_spec(SPEC, "vcenter")
    client = Client()
    return ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                              max_response_chars=cap), index, client), client


class TestTrigger(unittest.TestCase):
    def test_it_needs_all_three_ideas(self):
        self.assertTrue(wants_datastore_pressure(
            "여유 공간이 20% 미만인 데이터스토어에 할당된 VM 목록"))
        self.assertTrue(wants_datastore_pressure(
            "list VMs on datastores running low on free space"))

    def test_a_datastore_only_question_is_left_alone(self):
        # 이 줄이 무너지면 이미 잘 되던 30번 질문의 답이 바뀐다.
        for text in ("데이터스토어 중에 여유 공간이 20% 미만인 게 있어?",
                     "여유 공간이 가장 부족한 데이터스토어 3개 보여줘",
                     "데이터스토어 용량 보여줘", "VM 목록 보여줘"):
            self.assertFalse(wants_datastore_pressure(text), text)

    def test_the_threshold_comes_from_the_sentence(self):
        self.assertEqual(free_pct_threshold("여유 15% 미만 데이터스토어의 VM"), 15.0)
        self.assertEqual(free_pct_threshold("여유 부족한 데이터스토어의 VM"), 20.0)


class TestPressure(unittest.TestCase):
    def test_one_call_returns_the_stores_and_their_vms(self):
        svc, _ = service()
        out = asyncio.run(svc.query(
            request="여유 공간이 20% 미만인 데이터스토어에 할당된 VM 목록"))
        self.assertTrue(out["ok"], out)
        stores = out["stores"]["datastores"]
        self.assertEqual([s["name"] for s in stores], ["tight", "middling"])
        self.assertEqual(stores[0]["free_pct"], 10.0)
        self.assertEqual(sorted(stores[0]["vms"]), ["web01", "web02"])
        self.assertEqual(stores[1]["vms"], ["db01"])

    def test_the_roomy_datastore_is_not_listed(self):
        svc, _ = service()
        out = asyncio.run(svc.query(
            request="여유 공간이 20% 미만인 데이터스토어에 할당된 VM 목록"))
        self.assertNotIn("roomy",
                         [s["name"] for s in out["stores"]["datastores"]])

    def test_nothing_below_the_threshold_says_so(self):
        svc, _ = service()
        out = asyncio.run(svc.query(
            request="여유 공간이 5% 미만인 데이터스토어에 할당된 VM 목록"))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["data"]["datastores"], [])
        self.assertIn("여유 공간이 5% 미만인 데이터스토어가 없어", out["headline"])

    def test_it_fits_the_cap(self):
        svc, _ = service(cap=2800)
        out = asyncio.run(svc.query(
            request="여유 공간이 20% 미만인 데이터스토어에 할당된 VM 목록"))
        self.assertLessEqual(wire_len(out), 2800)


class Ref:
    def __init__(self, moid):
        self._moId = moid


class FakeVim:
    """REST 에 필터가 없을 때 쓰는 SDK 경로의 최소 대역."""

    async def collect(self, kind, properties):
        if kind == "VirtualMachine":
            return [{"name": "web01", "datastore": [Ref("datastore-1")]},
                    {"name": "web02", "datastore": [Ref("datastore-1")]},
                    {"name": "db01", "datastore": [Ref("datastore-3")]}]
        return []

    async def collect_map(self, kind, properties):
        return {"datastore-1": {"name": "tight"},
                "datastore-3": {"name": "middling"}}


class TestWithoutTheRestFilter(unittest.TestCase):
    """vCenter 9.1 의 REST VM 목록에는 datastores 필터가 없다. 실환경 확인."""

    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine",
                                               Datastore="Datastore")

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    def _svc(self, with_vim=True):
        index = ApiIndex()
        index.add_spec(spec(with_datastore_filter=False), "vcenter")
        svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                                 max_response_chars=3000), index, Client())
        svc.vim = FakeVim() if with_vim else None
        return svc

    def test_the_sdk_supplies_the_vms(self):
        svc = self._svc()
        out = asyncio.run(svc.query(
            request="여유 공간이 20% 미만인 데이터스토어에 할당된 VM 목록"))
        self.assertTrue(out["ok"], out)
        stores = {s["name"]: s for s in out["stores"]["datastores"]}
        self.assertEqual(sorted(stores["tight"]["vms"]), ["web01", "web02"])
        self.assertEqual(stores["middling"]["vms"], ["db01"])

    def test_without_the_sdk_it_says_what_is_missing(self):
        svc = self._svc(with_vim=False)
        out = asyncio.run(svc.query(
            request="여유 공간이 20% 미만인 데이터스토어에 할당된 VM 목록"))
        self.assertTrue(out["ok"], out)
        self.assertIn("VC_ENABLE_VIM", out["note"])
        self.assertNotIn("vms", out["stores"]["datastores"][0])


class TestUnsupportedFilterReroute(unittest.TestCase):
    """스펙에 없는 필터인데 의도는 분명한 경우."""

    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine",
                                               Datastore="Datastore")

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    def _svc(self, with_vim=True):
        index = ApiIndex()
        index.add_spec(spec(with_datastore_filter=False), "vcenter")
        svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                                 max_response_chars=3000), index, Client())
        svc.vim = FakeVim() if with_vim else None
        return svc

    def test_a_datastores_filter_the_spec_lacks_goes_to_the_sdk(self):
        # 실환경 사고: invalid_arguments 로 돌려보냈더니 모델이 검색과 describe
        # 로 헤매다 출력이 잘린 도구 호출을 보냈고 턴이 죽었다. 모델은 이미
        # 무엇을 원하는지 말했다.
        svc = self._svc()
        out = asyncio.run(svc.query(request="rainbow-sr04-ds-04 에 할당된 VM 목록",
                                    query={"datastores": ["tight"]}))
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out["used"]["query"], "vm_datastore")
        from vcenter_mcp.tools import row_count
        self.assertEqual(row_count(out["data"]), 2)          # web01, web02

    def test_the_json_string_form_works_too(self):
        # 이것이 실환경에서 오는 모양이다. 플랫폼이 중첩 객체를 표현하지 못해
        # 모델은 query 를 문자열로 보낸다. 그것을 문자열인 채로 들고 다니느라
        # 필터를 보고 판단하는 코드가 전부 건너뛰어지고 있었다.
        svc = self._svc()
        out = asyncio.run(svc.query(
            request="rainbow-sr04-ds-04 에 할당된 VM 목록",
            query='{"datastores": ["tight"]}'))
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out["used"]["query"], "vm_datastore")

    def test_a_broken_json_string_says_so(self):
        svc = self._svc()
        out = asyncio.run(svc.query(request="VM 목록", query='{"names":'))
        self.assertEqual(out.get("error"), "invalid_arguments")

    def test_a_cut_off_call_is_told_not_to_repeat_itself(self):
        # 실환경 로그: 모델의 출력이 `{"names":` 에서 끊겼다. 값이 틀린 것이
        # 아니라 호출이 잘린 것이므로, 필터를 고치라고 하면 안 된다.
        svc = self._svc()
        out = asyncio.run(svc.query(request="VM 목록", query='{"names":'))
        self.assertIn("cut off", out["detail"])
        self.assertIn("`request` alone", out["next_step"])

    def test_a_merely_wrong_filter_gets_the_ordinary_hint(self):
        svc = self._svc()
        out = asyncio.run(svc.query(request="VM 목록", query="powered on"))
        self.assertEqual(out.get("error"), "invalid_arguments")
        self.assertNotIn("cut off", out["detail"])
        self.assertIn("JSON object", out["next_step"])

    def test_without_the_sdk_it_says_what_to_do(self):
        svc = self._svc(with_vim=False)
        out = asyncio.run(svc.query(request="VM 목록",
                                    query={"datastores": ["tight"]}))
        self.assertEqual(out.get("error"), "unsupported_filter")
        self.assertIn("VC_ENABLE_VIM", out["next_step"])

    def test_a_supported_filter_is_left_alone(self):
        index = ApiIndex()
        index.add_spec(spec(with_datastore_filter=True), "vcenter")
        svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                                 max_response_chars=3000), index, Client())
        svc.vim = FakeVim()
        out = asyncio.run(svc.query(request="VM 목록",
                                    query={"datastores": ["datastore-1"]}))
        self.assertNotEqual(out.get("used", {}).get("query"), "vm_datastore")


if __name__ == "__main__":
    unittest.main()
