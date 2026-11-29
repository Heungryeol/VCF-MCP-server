"""31: hosts with their ESXi version AND their VM count, in one answer."""
import asyncio
import types
import unittest

from vcenter_mcp import tools as tools_module
from vcenter_mcp import vim_client
from vcenter_mcp.config import Config
from vcenter_mcp.spec_index import ApiIndex
from vcenter_mcp.tools import ToolService, slim_result, wire_len


class Ref:
    def __init__(self, moid):
        self._moId = moid


class TwoKindVim:
    """HostSystem and VirtualMachine sweeps from one fake."""

    async def collect(self, kind, properties):
        if kind == "HostSystem":
            return [{"name": f"esx{i:02d}.lab", "config.product.fullName": "ESXi",
                     "config.product.version": "9.1.0",
                     "config.product.build": "24000000",
                     "runtime.connectionState": "connected"} for i in range(3)]
        return [{"name": f"vm-{i:02d}", "runtime.host": Ref(f"host-{i % 3}"),
                 "runtime.powerState": "poweredOn"} for i in range(7)]

    async def collect_map(self, kind, properties):
        return {f"host-{i}": {"name": f"esx{i:02d}.lab", "_cluster": "C"}
                for i in range(3)}


class TestHostsWithCounts(unittest.TestCase):
    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE, vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine",
                                               HostSystem="HostSystem")

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE, vim_client.vim) = self._was

    def test_one_answer_has_both(self):
        svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                                 max_response_chars=1000, enable_vim=True,
                                 lean_tools=True), ApiIndex(), None)
        svc.vim = TwoKindVim()
        out = slim_result(asyncio.run(svc.query(
            request="호스트별로 VM이 몇 대 올라가 있고 그 호스트 버전은 뭐야?", limit=15)))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["headline"], "호스트 3대, VM 7대.")
        table = out["data"]["table"]
        self.assertIn("| esx00.lab | 9.1.0 | 24000000 | 3 |", table)
        self.assertIn("| esx01.lab | 9.1.0 | 24000000 | 2 |", table)
        self.assertIn("| esx02.lab | 9.1.0 | 24000000 | 2 |", table)
        self.assertLessEqual(wire_len(out), 1000)


if __name__ == "__main__":
    unittest.main()


class SnapToolsVim:
    """One fake for the snapshot sweep and the Tools sweep."""

    not_installed = (0, 2)

    async def collect(self, kind, properties):
        if "snapshot" in properties:
            node = types.SimpleNamespace(name="s1", createTime=None, description="",
                                         childSnapshotList=[])
            tree = types.SimpleNamespace(rootSnapshotList=[node])
            return [{"name": "vm-00", "snapshot": tree},
                    {"name": "vm-01", "snapshot": tree},
                    {"name": "vm-02", "snapshot": None}]
        return [{"name": f"vm-{i:02d}", "runtime.powerState": "poweredOn",
                 "guest.toolsStatus": "toolsNotInstalled" if i in self.not_installed else "toolsOk",
                 "guest.toolsRunningStatus": "guestToolsRunning",
                 "guest.toolsVersionStatus2": "guestToolsCurrent",
                 "config.guestFullName": "Ubuntu"} for i in range(3)]

    async def collect_map(self, kind, properties):
        return {}


class TestSnapshotAndTools(TestHostsWithCounts):
    def test_intersection(self):
        svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                                 max_response_chars=1000, enable_vim=True,
                                 lean_tools=True), ApiIndex(), None)
        svc.vim = SnapToolsVim()
        out = slim_result(asyncio.run(svc.query(
            request="스냅샷도 있고 Tools도 없는 VM 찾아줘", limit=15)))
        self.assertTrue(out["ok"], out)
        table = out["data"]["table"]
        # vm-00: snapshot + not installed -> yes. vm-01: snapshot but Tools
        # ok -> no. vm-02: not installed but no snapshot -> no.
        self.assertIn("| vm-00 | toolsNotInstalled | 1 |", table)
        self.assertNotIn("vm-01", table)
        self.assertNotIn("vm-02", table)
        self.assertEqual(out["matched"], "1 of 3")

    def test_no_match_lists_the_snapshot_holders_instead_of_an_empty_table(self):
        # Lab, 2026-10-12: 83 VMs, one with a snapshot, Tools installed on
        # it -> the screen showed a header-only table. Show the holders
        # with their Tools status so the reader sees why it is 0.
        svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                                 max_response_chars=1000, enable_vim=True,
                                 lean_tools=True), ApiIndex(), None)
        vim = SnapToolsVim()
        vim.not_installed = (2,)                 # the snapshot holders have Tools
        svc.vim = vim
        out = slim_result(asyncio.run(svc.query(
            request="스냅샷도 있고 Tools도 없는 VM 찾아줘", limit=15)))
        self.assertEqual(out["matched"], "0 of 3")
        self.assertIn("0대", out["headline"])
        self.assertIn("아래 표", out["headline"])
        table = out["data"]["table"]
        self.assertIn("| vm-00 | toolsOk | 1 |", table)
        self.assertIn("| vm-01 | toolsOk | 1 |", table)
        self.assertNotIn("vm-02", table)
