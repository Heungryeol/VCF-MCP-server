"""A cut list can be continued with "나머지 보여줘".

On a 4K model window a fleet list is nearly always cut. Without paging the
only way to the rest was to re-ask the question in narrower forms, which the
person cannot know how to do. The next page starts where the last one
stopped, in the same order, with the same refine applied.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_fleet_paging
"""
from __future__ import annotations

import asyncio
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import tools as tools_module              # noqa: E402
from vcenter_mcp import vim_client                         # noqa: E402
from vcenter_mcp.config import Config                      # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                # noqa: E402
from vcenter_mcp.tools import ToolService                  # noqa: E402
from vcenter_mcp.turn_memory import asks_for_rest          # noqa: E402

SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
    "/api/vcenter/vm": {"get": {"operationId": "list_vm", "summary": "list vm",
                                "parameters": [],
                                "responses": {"200": {"description": "ok"}}}},
}}


class FakeVim:
    def __init__(self, rows):
        self.rows = rows

    async def collect(self, kind, properties):
        return self.rows

    async def collect_map(self, kind, properties):
        return {}


def tools_rows(count):
    # Every VM powered on with Tools stopped, so the refine keeps them all
    # and the page boundary is the only thing that limits a page.
    return [{"name": f"vm-{i:02d}", "runtime.powerState": "poweredOn",
             "guest.toolsStatus": "toolsNotRunning",
             "guest.toolsVersionStatus2": "guestToolsCurrent",
             "guest.toolsRunningStatus": "guestToolsNotRunning",
             "config.guestFullName": "Ubuntu"} for i in range(40)]


def service(cap=700):
    index = ApiIndex()
    index.add_spec(SPEC, "vcenter")
    config = Config(vc_host="vc", vc_user="u", vc_password="p",
                    max_response_chars=cap, enable_vim=True,
                    turn_memory="global")
    svc = ToolService(config, index, None)
    svc.vim = FakeVim(tools_rows(40))
    return svc


def names_in(result):
    data = result["data"]
    if isinstance(data, dict) and data.get("_format") == "markdown":
        return [line.split("|")[1].strip()
                for line in data["table"].split("\n")[2:]]
    if isinstance(data, dict) and data.get("_format") == "columns+rows":
        return [row[0] for row in data["rows"]]
    return [row["name"] for row in data]


class TestPaging(unittest.TestCase):
    def setUp(self):
        # Run the SDK path where pyVmomi is not installed.
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine",
                                               HostSystem="HostSystem")

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    def test_the_paging_words(self):
        self.assertTrue(asks_for_rest("나머지 보여줘"))
        self.assertTrue(asks_for_rest("다음 15개"))
        self.assertTrue(asks_for_rest("show me the rest"))
        self.assertFalse(asks_for_rest("VM 목록 보여줘"))

    def test_the_next_page_starts_where_the_last_one_stopped(self):
        svc = service()
        first = asyncio.run(svc.query(request="켜져 있는데 Tools 가 안 도는 VM 있어?"))
        self.assertTrue(first["ok"], first)
        page1 = names_in(first)
        self.assertLess(len(page1), 40)                 # it was cut
        self.assertIn("more", first)
        second = asyncio.run(svc.query(request="나머지 보여줘"))
        self.assertTrue(second["ok"], second)
        page2 = names_in(second)
        self.assertTrue(page2, second)
        self.assertEqual(page2[0], f"vm-{len(page1):02d}")   # continues
        self.assertFalse(set(page1) & set(page2))            # no repeats

    def test_the_next_page_is_the_same_when_the_ledger_row_is_read(self):
        # W-779 step 4, group fleet: what the gateway keeps of the first answer (the box's out, as a ledger row) is read by a
        # product that started again, and "나머지 보여줘" gives the page the product alone gives.
        import time
        from vcenter_mcp.turn_memory import CONTEXT_BOX, ContextBox
        alone = service()
        asyncio.run(alone.query(request="켜져 있는데 Tools 가 안 도는 VM 있어?"))
        expected = names_in(asyncio.run(alone.query(request="나머지 보여줘")))
        box = ContextBox({}, read=("doc", "rest", "fleet"))
        token = CONTEXT_BOX.set(box)
        try:
            first = asyncio.run(service().query(request="켜져 있는데 Tools 가 안 도는 VM 있어?"))
        finally:
            CONTEXT_BOX.reset(token)
        self.assertTrue(box.out, "the first answer wrote nothing to the box")
        seed = {target: {"ts": time.time(), "slot": slot} for target, slot in box.out.items()}
        token = CONTEXT_BOX.set(ContextBox(seed, read=("doc", "rest", "fleet")))
        try:
            second = asyncio.run(service().query(request="나머지 보여줘"))      # a new service: nothing of its own
        finally:
            CONTEXT_BOX.reset(token)
        self.assertEqual(names_in(second), expected)
        self.assertEqual(names_in(second)[0], f"vm-{len(names_in(first)):02d}")

    def test_the_rest_word_alone_does_nothing_without_a_list(self):
        svc = service()
        out = asyncio.run(svc.query(request="나머지 보여줘"))
        self.assertNotEqual(out.get("used", {}).get("query"), "vm_tools")


if __name__ == "__main__":
    unittest.main()


class TestTopNOnTheToolsSweep(unittest.TestCase):
    """"메모리 상위 5개 VM이 각각 Tools가 도는지도": the Tools sweep has to
    carry memory, or sort=memory desc resolves to nothing, top is dropped,
    and the answer is all 188 VMs cut to two."""

    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine", HostSystem="HostSystem")  # the Tools sweep joins the hosts (sweep C)

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    def test_five_largest_with_their_tools_state(self):
        rows = tools_rows(40)
        for i, r in enumerate(rows):
            r["config.hardware.memoryMB"] = (40 - i) * 1024
            r["config.hardware.numCPU"] = 2
        svc = service(cap=1000)
        svc.vim = FakeVim(rows)
        svc.config.lean_tools = True
        from vcenter_mcp.tools import slim_result
        out = slim_result(asyncio.run(svc.query(
            request="메모리 상위 5개 VM이 각각 Tools가 도는지도",
            sort="memory desc", top=5, limit=15)))
        self.assertTrue(out["ok"], out)
        self.assertNotIn("sort_not_applied", out)
        self.assertEqual(names_in(out), [f"vm-{i:02d}" for i in range(5)])
        self.assertIn("tools_status", out["data"]["columns"])
        self.assertIn("memory_GiB", out["data"]["columns"])
        self.assertEqual(out["headline"], "전체 40대 중 5대를 표시합니다.")

    def test_the_same_without_any_arguments_from_the_model(self):
        # "상위 5개" is read off the sentence when the model sends nothing.
        rows = tools_rows(40)
        for i, r in enumerate(rows):
            r["config.hardware.memoryMB"] = (40 - i) * 1024
        svc = service(cap=1000)
        svc.vim = FakeVim(rows)
        svc.config.lean_tools = True
        from vcenter_mcp.tools import slim_result
        out = slim_result(asyncio.run(svc.query(
            request="메모리 상위 5개 VM이 각각 Tools가 도는지도", limit=15)))
        self.assertEqual(names_in(out), [f"vm-{i:02d}" for i in range(5)])
        self.assertEqual(out["headline"], "전체 40대 중 5대를 표시합니다.")


class TestPowerWordFiltersAnySweep(unittest.TestCase):
    """"꺼진 VM 중 실사용 용량이 가장 큰 5개": the five largest, of the
    powered-off ones -- not five powered-on VMs with a footnote."""

    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine", HostSystem="HostSystem")  # the Tools sweep joins the hosts (sweep C)

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    def test_off_only_then_top_five(self):
        from vcenter_mcp.tools import slim_result
        rows = [{"name": f"vm-{i:02d}", "runtime.powerState":
                 "poweredOff" if i % 4 == 0 else "poweredOn",
                 "summary.storage.committed": (100 - i) * 1024 ** 3,
                 "summary.storage.uncommitted": 0} for i in range(40)]
        svc = service(cap=1000)
        svc.vim = FakeVim(rows)
        svc.config.lean_tools = True
        out = slim_result(asyncio.run(svc.query(
            request="꺼진 VM 중 실사용 용량이 가장 큰 5개", limit=15)))
        self.assertEqual(out["matched"], "10 of 40")
        self.assertEqual(names_in(out), ["vm-00", "vm-04", "vm-08", "vm-12", "vm-16"])
        self.assertNotIn("poweredOn", out["data"]["table"])
