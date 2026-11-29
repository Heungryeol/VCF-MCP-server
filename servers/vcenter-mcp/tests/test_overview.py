"""규모를 묻는 질문 하나를 한 번의 도구 호출로 답하는 경로.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_overview
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.config import Config                  # noqa: E402
from vcenter_mcp.overview import wants_overview        # noqa: E402
from vcenter_mcp.spec_index import ApiIndex            # noqa: E402
from vcenter_mcp.tools import ToolService              # noqa: E402


def op(oid, summary):
    return {"get": {"operationId": oid, "summary": summary, "parameters": [],
                    "responses": {"200": {"description": "ok"}}}}


SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
    "/api/vcenter/vm": op("list_vm", "list virtual machines"),
    "/api/vcenter/host": op("list_host", "list hosts"),
    "/api/vcenter/cluster": op("list_cluster", "list clusters"),
    "/api/vcenter/datastore": op("list_ds", "list datastores"),
    "/api/vcenter/datacenter": op("list_dc", "list datacenters"),
    "/api/vcenter/network": op("list_net", "list networks"),
}}

VMS = ([{"vm": f"vm-{i}", "name": f"a{i}", "power_state": "POWERED_ON"}
        for i in range(30)]
       + [{"vm": f"vm-{i}", "name": f"b{i}", "power_state": "POWERED_OFF"}
          for i in range(30, 42)])
DS = [{"datastore": "ds-1", "name": "vsan", "capacity": 10995116277760,
       "free_space": 2199023255552},
      {"datastore": "ds-2", "name": "local", "capacity": 536870912000,
       "free_space": 53687091200}]


class Client:
    def __init__(self):
        self.sent = []

    async def send(self, prepared):
        self.sent.append(prepared.describe())
        path = prepared.url.split("://", 1)[-1].split("/", 1)[-1].split("?")[0]
        table = {
            "api/vcenter/vm": VMS,
            "api/vcenter/host": [{"host": f"h{i}"} for i in range(3)],
            "api/vcenter/cluster": [{"cluster": "c1"}],
            "api/vcenter/datacenter": [{"datacenter": "dc1"}],
            "api/vcenter/network": [{"network": f"n{i}"} for i in range(5)],
            "api/vcenter/datastore": DS,
        }
        return 200, table.get(path, []), {}


def service(cap=3000):
    index = ApiIndex()
    index.add_spec(SPEC, "vcenter")
    client = Client()
    return ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                              max_response_chars=cap), index, client), client


class TestTrigger(unittest.TestCase):
    def test_scale_questions_match(self):
        for text in ("이 vCenter 규모를 한눈에 알려줘",
                     "전체 인벤토리 현황 알려줘",
                     "give me an overview of this vCenter inventory"):
            self.assertTrue(wants_overview(text), text)

    def test_ordinary_questions_do_not(self):
        # 이 줄이 무너지면 평범한 목록 질의가 전부 개요로 새어 나간다.
        for text in ("VM 목록 보여줘", "VMware Tools 요약", "데이터스토어 용량 보여줘",
                     "list virtual machines", "메모리 상위 5개 VM",
                     "ESXi 호스트 목록이랑 연결 상태 보여줘"):
            self.assertFalse(wants_overview(text), text)


class TestOverview(unittest.TestCase):
    def test_one_tool_call_covers_every_collection(self):
        svc, client = service()
        out = asyncio.run(svc.query(request="이 vCenter 규모를 한눈에 알려줘"))
        self.assertTrue(out["ok"], out)
        data = out["counts"]
        self.assertEqual(data["vms"]["total"], 42)
        self.assertIn("VM 42대", out["headline"])
        self.assertIn("| 호스트 | 3대 |", out["data"]["table"])
        self.assertEqual(data["vms"]["by_power_state"]["POWERED_ON"], 30)
        self.assertEqual(data["hosts"], 3)
        self.assertEqual(data["clusters"], 1)
        self.assertEqual(data["datacenters"], 1)
        self.assertEqual(data["datastores"]["count"], 2)
        self.assertEqual(data["datastores"]["free_pct"], 19.5)

    def test_it_fits_the_cap(self):
        from vcenter_mcp.tools import wire_len
        svc, _ = service(cap=2800)
        out = asyncio.run(svc.query(request="이 vCenter 규모를 한눈에 알려줘"))
        self.assertLessEqual(wire_len(out), 2800)

    def test_a_missing_collection_is_skipped_not_fatal(self):
        index = ApiIndex()
        index.add_spec({"openapi": "3.0.0", "servers": [{"url": "https://vc"}],
                        "paths": {"/api/vcenter/vm": op("list_vm", "list vms")}},
                       "vcenter")
        svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p"),
                          index, Client())
        out = asyncio.run(svc.query(request="전체 인벤토리 현황"))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["counts"]["vms"]["total"], 42)
        self.assertNotIn("hosts", out["counts"])
        self.assertNotIn("호스트", out["data"]["table"])

    def test_a_normal_list_question_is_untouched(self):
        svc, client = service()
        out = asyncio.run(svc.query(request="list virtual machines"))
        self.assertNotEqual(out.get("used", {}).get("source"),
                            "inventory-overview")


if __name__ == "__main__":
    unittest.main()
