"""A row count the user asked for is a promise; columns they did not name are not.

Seen in the Playground with a 2,000-character budget: "VM 목록 10개 보여줘"
came back as five rows and the sentence "전체 10대 중 5대" -- five because the
size fit dropped rows, "전체 10" because top= had thrown the real total (127)
away. Both were the server's doing, and the model reported them faithfully.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_row_promise
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.config import Config                    # noqa: E402
from vcenter_mcp.spec_index import ApiIndex              # noqa: E402
from vcenter_mcp.tools import ToolService, wire_len      # noqa: E402
from vcenter_mcp.vc_client import compact_rows, truncate_json   # noqa: E402

SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
    "/api/vcenter/vm": {"get": {"operationId": "list_vm", "summary": "list vm",
                                "parameters": [],
                                "responses": {"200": {"description": "ok"}}}},
}}


def vm_rows(count: int):
    return [{"vm": f"vm-{i}", "name": f"ks-nsx9-edge-{i:02d}",
             "power_state": "POWERED_ON", "cpu_count": 8,
             "memory_size_MiB": 32768} for i in range(count)]


class FakeClient:
    def __init__(self, rows):
        self.rows = rows

    async def send(self, prepared):
        return 200, self.rows, {}

    async def health(self):
        return {"reachable": True}


def service(rows, cap: int):
    index = ApiIndex()
    index.add_spec(SPEC, "vcenter")
    config = Config(vc_host="vc", vc_user="u", vc_password="p",
                    max_response_chars=cap)
    return ToolService(config, index, FakeClient(rows))


def table_of(result):
    data = result["data"]
    if isinstance(data, dict) and data.get("_format") == "columns+rows":
        return data["columns"], data["rows"]
    if isinstance(data, dict) and data.get("_format") == "markdown":
        return data["columns"], data["table"].split("\n")[2:]
    return [], data


class TestColumnsGoBeforeRows(unittest.TestCase):
    def test_a_table_that_is_too_wide_loses_shape_then_columns_not_rows(self):
        # The markdown shape costs forty percent of the indented array, so
        # it is tried before any column is given up: at 1,000 every column
        # and every row survive as a pasteable table.
        table = compact_rows(vm_rows(10))
        out, cut = truncate_json(table, 1_000, prefer_rows=True)
        self.assertTrue(cut)
        columns, rows = table_of({"data": out})
        self.assertEqual(len(rows), 10)
        self.assertIn("name", columns)

    def test_the_id_column_is_the_first_to_go(self):
        table = compact_rows(vm_rows(10))
        out, _ = truncate_json(table, 700, prefer_rows=True)
        columns, rows = table_of({"data": out})
        self.assertEqual(len(rows), 10)
        self.assertIn("name", columns)
        self.assertNotIn("vm", columns)
        self.assertLess(len(columns), 5)

    def test_the_name_and_state_are_the_last_columns_standing(self):
        table = compact_rows(vm_rows(10))
        out, _ = truncate_json(table, 600, prefer_rows=True)
        self.assertEqual(out["_format"], "markdown")
        body = out["table"].split("\n")
        self.assertEqual(body[0], "| name | power_state |")
        self.assertGreaterEqual(len(body) - 2, 8)
        self.assertTrue(body[2].startswith("| ks-nsx9-edge-00 | "))

    def test_rows_go_last_and_never_all_of_them(self):
        table = compact_rows(vm_rows(10))
        out, _ = truncate_json(table, 250, prefer_rows=True)
        self.assertEqual(out["_format"], "markdown")
        drawn = out["table"].count("\n") - 1
        self.assertGreaterEqual(drawn, 1)
        self.assertLess(drawn, 10)
        self.assertIn(" of 10 rows", out["_note"])

    def test_without_the_preference_the_old_behaviour_stands(self):
        table = compact_rows(vm_rows(10))
        out, _ = truncate_json(table, 500, prefer_rows=False)
        self.assertEqual(len(out["columns"]), 5)      # vm, name, state, cpu, mem
        self.assertLess(len(out["rows"]), 10)


class TestThroughTheQueryPath(unittest.TestCase):
    def test_ten_rows_asked_for_are_ten_rows_delivered(self):
        # 1,200 characters is the budget a 4K model window leaves for a tool
        # result once the schemas and instructions have taken their share.
        svc = service(vm_rows(127), cap=1_200)
        out = asyncio.run(svc.query(request="list virtual machines", top=10))
        self.assertTrue(out["ok"], out)
        columns, rows = table_of(out)
        self.assertEqual(len(rows), 10)
        self.assertLessEqual(wire_len(out), 1_200)

    def test_the_real_total_survives_a_top_cut(self):
        svc = service(vm_rows(127), cap=2_800)
        out = asyncio.run(svc.query(request="list virtual machines", top=10))
        self.assertEqual(out.get("showing"), "10 of 127")
        self.assertIn("127", out.get("display_hint", ""))

    def test_a_select_keeps_its_columns_while_five_rows_fit(self):
        svc = service(vm_rows(127), cap=800)
        out = asyncio.run(svc.query(request="list virtual machines", top=10,
                                    select="name,cpu_count,memory_size_MiB"))
        columns, rows = table_of(out)
        self.assertEqual(set(columns), {"name", "cpu_count", "memory_size_MiB"})
        self.assertGreaterEqual(len(rows), 5)

    def test_below_five_rows_the_selected_columns_go_too(self):
        # "2대 중 1대만 보여주는 건 너무 적다": one row, four columns wide, is
        # not a list. The selected columns are kept only while five rows fit.
        svc = service(vm_rows(127), cap=700)
        out = asyncio.run(svc.query(request="list virtual machines", top=10,
                                    select="name,cpu_count,memory_size_MiB"))
        columns, rows = table_of(out)
        self.assertEqual(columns, ["name", "cpu_count"])
        self.assertGreater(len(rows), 1)


if __name__ == "__main__":
    unittest.main()


class TestSlimResult(unittest.TestCase):
    """On a 4K window the guidance keys are the model's own answer space."""

    def test_guidance_goes_and_data_stays(self):
        from vcenter_mcp.tools import slim_result
        result = {"ok": True, "status": 200,
                  "used": {"op_id": "get_api_vcenter_vm", "method": "GET",
                           "path": "/api/vcenter/vm"},
                  "data": {"_format": "columns+rows", "columns": ["name"],
                           "rows": [["a"]],
                           "_note": "showing 1 of 5 rows. Narrow the result "
                                    "with query filters from vcenter_describe_api."},
                  "refine_hint": "call again with query=...",
                  "display_hint": "127 exist in total...",
                  "read": ["/api/vcenter/vm/{vm}"],
                  "note": "keep me", "showing": "1 of 5"}
        out = slim_result(result)
        self.assertNotIn("refine_hint", out)
        self.assertNotIn("display_hint", out)
        self.assertNotIn("read", out)
        self.assertEqual(out["used"], {"op_id": "get_api_vcenter_vm"})
        self.assertEqual(out["data"]["_note"], "showing 1 of 5 rows.")
        self.assertEqual(out["note"], "keep me")
        self.assertEqual(out["showing"], "1 of 5")
        self.assertEqual(out["data"]["rows"], [["a"]])


class TestTheQuestionsColumnSurvives(unittest.TestCase):
    """When a table sheds columns, the one the question is about stays."""

    def test_tools_status_outlives_power_state_on_a_tools_question(self):
        from vcenter_mcp.tools import columns_asked_for
        cols = ["name", "tools_status", "version_status", "running",
                "power_state", "guest_OS"]
        rows = [{"name": f"vm-{i}", "tools_status": "toolsNotRunning",
                 "version_status": "guestToolsCurrent",
                 "running": "guestToolsNotRunning", "power_state": "poweredOn",
                 "guest_OS": "Ubuntu"} for i in range(20)]
        preferred = columns_asked_for("켜져 있는데 VMware Tools가 안 도는 VM 있어?", cols)
        self.assertEqual(preferred[0], "tools_status")
        out, _ = truncate_json(compact_rows(rows), 1_200, prefer_rows=True,
                               preferred=preferred)
        self.assertEqual(out["columns"][:2], ["name", "tools_status"])
        self.assertEqual(len(out.get("rows") or out["table"].split("\n")[2:]), 20)
        # Squeezed harder, the question's column is the one left standing.
        out, _ = truncate_json(compact_rows(rows), 1_000, prefer_rows=True,
                               preferred=preferred)
        self.assertEqual(out["columns"], ["name", "tools_status"])
        self.assertEqual(len(out.get("rows") or out["table"].split("\n")[2:]), 20)


class TestToolsRefine(unittest.TestCase):
    """The words a person uses for 'not running', with and without spaces."""

    def test_an_doneun_selects_the_stopped_ones_among_the_powered_on(self):
        from vcenter_mcp.vim_client import _tools_refine
        rows = [
            {"name": "ok", "tools_status": "toolsOk", "version_status": "x",
             "running": "guestToolsRunning", "power_state": "poweredOn"},
            {"name": "stopped-on", "tools_status": "toolsNotRunning",
             "version_status": "x", "running": "guestToolsNotRunning",
             "power_state": "poweredOn"},
            {"name": "stopped-off", "tools_status": "toolsNotRunning",
             "version_status": "x", "running": "guestToolsNotRunning",
             "power_state": "poweredOff"},
        ]
        names = [r["name"] for r in
                 _tools_refine(rows, "켜져 있는데 VMware Tools가 안 도는 VM 있어?")]
        self.assertEqual(names, ["stopped-on"])
        names = [r["name"] for r in _tools_refine(rows, "Tools 미실행 VM 목록")]
        self.assertEqual(names, ["stopped-on", "stopped-off"])

    def test_latest_version_means_what_vsphere_calls_current(self):
        # "최신 버전이 설치된 VM" 이 전체 78대를 그대로 내보냈다(2026-10-02).
        # guestToolsUnmanaged(게스트가 관리하는 open-vm-tools)는 vSphere 가
        # 최신 여부를 판단하지 않으므로 최신으로 치지 않는다.
        from vcenter_mcp.vim_client import _tools_refine
        rows = [
            {"name": "current", "tools_status": "toolsOk",
             "version_status": "guestToolsCurrent", "running": "guestToolsRunning",
             "power_state": "poweredOn"},
            {"name": "unmanaged", "tools_status": "toolsOk",
             "version_status": "guestToolsUnmanaged", "running": "guestToolsRunning",
             "power_state": "poweredOn"},
            {"name": "old", "tools_status": "toolsOld",
             "version_status": "guestToolsNeedUpgrade", "running": "guestToolsRunning",
             "power_state": "poweredOn"},
        ]
        names = [r["name"] for r in
                 _tools_refine(rows, "Tools 최신 버전이 설치된 VM 목록 보여줘")]
        self.assertEqual(names, ["current"])
        names = [r["name"] for r in _tools_refine(rows, "list VMs with up-to-date Tools")]
        self.assertEqual(names, ["current"])


class TestInventedSelectNames(unittest.TestCase):
    """guestOS, hostName, ipAddress mean guest_os, hostname, ip."""

    def test_the_select_snaps_onto_the_real_columns(self):
        from vcenter_mcp.vc_client import snap_select
        rows = [{"name": "a", "guest_os": "x", "hostname": "h", "ip": "1",
                 "power_state": "on"}]
        self.assertEqual(snap_select(rows, "guestOS, hostName, ipAddress"),
                         "name,guest_os,hostname,ip")

    def test_three_asked_columns_all_survive_the_fit(self):
        rows = [{"name": f"vm-{i:02d}", "guest_os": "Ubuntu Linux (64-bit)",
                 "hostname": f"vm{i}.lab.local", "ip": f"10.10.20.{i}",
                 "power_state": "poweredOn"} for i in range(15)]
        asked = ["guest_os", "hostname", "ip"]
        out, _ = truncate_json(compact_rows(rows), 1_000, prefer_rows=True,
                               preferred=asked)
        self.assertEqual(out["columns"], ["name", "guest_os", "hostname", "ip"])
        self.assertLess(len(out["table"].split("\n")) - 2, 15)   # rows went
