"""Two names in one sentence: a side-by-side table from one list read."""
import asyncio
import unittest

from vcenter_mcp.config import Config
from vcenter_mcp.spec_index import ApiIndex
from vcenter_mcp.tools import ToolService, slim_result, wire_len
from vcenter_mcp.turn_memory import names_to_compare

SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
        "paths": {"/vcenter/vm": {"get": {
            "operationId": "listVm", "summary": "List VMs",
            "parameters": [{"name": "names", "in": "query",
                            "schema": {"type": "array",
                                       "items": {"type": "string"}}}]}}}}

VMS = [{"vm": "vm-1", "name": "bvx-testvm01", "power_state": "POWERED_ON",
        "cpu_count": 4, "memory_size_MiB": 8192},
       {"vm": "vm-2", "name": "ks-llmtest3win", "power_state": "POWERED_OFF",
        "cpu_count": 8, "memory_size_MiB": 32768},
       {"vm": "vm-3", "name": "other", "power_state": "POWERED_ON",
        "cpu_count": 2, "memory_size_MiB": 4096}]


class Client:
    def __init__(self):
        self.queries = []

    async def send(self, prepared):
        query = dict(getattr(prepared, "query", None) or {})
        self.queries.append(query)
        wanted = query.get("names")
        if isinstance(wanted, str):
            wanted = [wanted]
        rows = [r for r in VMS if not wanted or r["name"] in wanted]
        return 200, rows, {}


def service(cap=1000):
    index = ApiIndex()
    index.add_spec(SPEC, "vcenter")
    return ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                              max_response_chars=cap, lean_tools=True),
                       index, Client())


class TestNames(unittest.TestCase):
    def test_two_names_and_a_compare_word(self):
        self.assertEqual(names_to_compare("bvx-testvm01과 ks-llmtest3win을 나란히 비교해줘"),
                         ["bvx-testvm01", "ks-llmtest3win"])

    def test_one_name_is_not_a_comparison(self):
        self.assertEqual(names_to_compare("bvx-testvm01 비교해줘"), [])

    def test_two_names_without_the_word_is_not_either(self):
        self.assertEqual(names_to_compare("bvx-testvm01 ks-llmtest3win"), [])


class TestCompare(unittest.TestCase):
    def test_one_read_one_table(self):
        svc = service()
        out = slim_result(asyncio.run(svc.query(
            request="bvx-testvm01과 ks-llmtest3win을 나란히 비교해줘", limit=15)))
        self.assertTrue(out["ok"], out)
        table = out["data"]["table"]
        self.assertTrue(table.startswith("| name | power_state | cpu_count | memory_GiB |"))
        self.assertIn("| bvx-testvm01 | POWERED_ON | 4 | 8.0 |", table)
        self.assertIn("| ks-llmtest3win | POWERED_OFF | 8 | 32.0 |", table)
        self.assertEqual(table.count("\n"), 3)
        self.assertIn("ks-llmtest3win 쪽이 더 크게", out["headline"])
        self.assertLess(wire_len(out), 600)

    def test_a_missing_name_is_said_not_invented(self):
        svc = service()
        out = slim_result(asyncio.run(svc.query(
            request="bvx-testvm01 vs ghost-99 비교", limit=15)))
        self.assertTrue(out["ok"], out)
        self.assertIn("ghost-99", out["note"])
        self.assertIn("| bvx-testvm01 |", out["data"]["table"])


if __name__ == "__main__":
    unittest.main()
