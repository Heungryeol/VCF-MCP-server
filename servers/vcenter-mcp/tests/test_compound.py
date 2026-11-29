"""Two unrelated questions in one sentence, answered as two tables."""
import asyncio
import types
import unittest
from datetime import datetime, timezone

from vcenter_mcp import tools as tools_module
from vcenter_mcp import vim_client
from vcenter_mcp.config import Config
from vcenter_mcp.spec_index import ApiIndex
from vcenter_mcp.tools import ToolService, slim_result, split_compound, wire_len

_TIB = 1024 ** 4
SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
        "paths": {"/vcenter/datastore": {"get": {"operationId": "listDatastore",
                                                 "summary": "List datastores"}}}}


class Client:
    async def send(self, prepared):
        rows = [{"datastore": f"datastore-{i}", "name": f"ds-{i:02d}",
                 "type": "VMFS", "capacity": 2 * _TIB,
                 "free_space": int(2 * _TIB * (5 + i * 9) / 100)} for i in range(10)]
        return 200, rows, {}


class Node:
    def __init__(self, name):
        self.name = name
        self.createTime = datetime(2026, 8, 1, tzinfo=timezone.utc)
        self.description = ""
        self.childSnapshotList = []


class FakeVim:
    async def collect(self, kind, properties):
        return [{"name": "web01", "snapshot": types.SimpleNamespace(
                     rootSnapshotList=[Node("before-patch")])},
                {"name": "db01", "snapshot": types.SimpleNamespace(
                     rootSnapshotList=[Node("pre-upgrade")])},
                {"name": "app01", "snapshot": None}]

    async def collect_map(self, kind, properties):
        return {}


class TestSplit(unittest.TestCase):
    def test_two_subjects_split(self):
        self.assertEqual(split_compound("여유가 가장 부족한 데이터스토어 3개와, 스냅샷 가진 VM 목록"),
                         ["여유가 가장 부족한 데이터스토어 3개", "스냅샷 가진 VM 목록"])

    def test_one_subject_does_not(self):
        self.assertEqual(split_compound("bvx-testvm01의 CPU, 메모리, 디스크 총량"), [])
        self.assertEqual(split_compound("클러스터 목록이랑 각 클러스터에 호스트가 몇 대인지"), [])


class TestBothAnswered(unittest.TestCase):
    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE, vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine", HostSystem="HostSystem")  # the Tools sweep joins the hosts (sweep C)

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE, vim_client.vim) = self._was

    def test_two_tables_in_one_result(self):
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")
        svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                                 max_response_chars=1000, enable_vim=True,
                                 lean_tools=True), index, Client())
        svc.vim = FakeVim()
        out = slim_result(asyncio.run(svc.query(
            request="여유가 가장 부족한 데이터스토어 3개와, 스냅샷 가진 VM 목록", limit=15)))
        self.assertTrue(out["ok"], out)
        table = out["data"]["table"]
        self.assertIn("**여유가 가장 부족한 데이터스토어 3개**", table)
        self.assertIn("**스냅샷 가진 VM 목록**", table)
        self.assertIn("ds-00", table)            # least free first
        self.assertIn("before-patch", table)
        self.assertNotIn("app01", table)          # no snapshot, not listed
        self.assertLessEqual(wire_len(out), 1000)


if __name__ == "__main__":
    unittest.main()


class TestPowerAndTools(unittest.TestCase):
    """25: "켜진 VM과 꺼진 VM 대수, 그리고 Tools 미설치 대수까지"."""

    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE, vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine", HostSystem="HostSystem")  # the Tools sweep joins the hosts (sweep C)

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE, vim_client.vim) = self._was

    def test_both_counts_in_one_answer(self):
        spec = {"openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
                "paths": {"/vcenter/vm": {"get": {"operationId": "listVm",
                                                  "summary": "List VMs"}}}}

        class VmClient:
            async def send(self, prepared):
                return 200, [{"vm": f"vm-{i}", "name": f"vm-{i:02d}",
                              "power_state": "POWERED_ON" if i % 3 else "POWERED_OFF",
                              "cpu_count": 2, "memory_size_MiB": 2048}
                             for i in range(12)], {}

        class ToolsVim:
            async def collect(self, kind, properties):
                return [{"name": f"vm-{i:02d}", "runtime.powerState": "poweredOn",
                         "guest.toolsStatus": "toolsNotInstalled" if i < 3 else "toolsOk",
                         "guest.toolsRunningStatus": "guestToolsRunning",
                         "guest.toolsVersionStatus2": "guestToolsCurrent",
                         "config.guestFullName": "Ubuntu"} for i in range(12)]

            async def collect_map(self, kind, properties):
                return {}

        index = ApiIndex()
        index.add_spec(spec, "vcenter")
        svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                                 max_response_chars=1000, enable_vim=True,
                                 lean_tools=True), index, VmClient())
        svc.vim = ToolsVim()
        out = slim_result(asyncio.run(svc.query(
            request="켜진 VM과 꺼진 VM 대수, 그리고 Tools 미설치 대수까지", limit=15)))
        table = out["data"]["table"]
        self.assertIn("VM 12대: 켜짐 8, 꺼짐 4.", table)
        self.assertIn("| POWERED_ON | 8 |", table)
        self.assertIn("전체 12대 중 3대가 해당합니다.", table)
        self.assertIn("| toolsNotInstalled | 3 |", table)
        self.assertLessEqual(wire_len(out), 1000)
