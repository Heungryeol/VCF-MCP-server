"""A named object asked about in several areas gets the profile, whatever else
the call carries.

Three Playground failures on a 4K model window, all the same shape: the model
passed a `select` next to `name`, the server honoured the select, read one
sub-resource, and answered a third of the question. The model then went back
for the rest and the platform killed the turn.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_profile_wins
"""
from __future__ import annotations

import asyncio
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import test_profile as tp                                # noqa: E402
from vcenter_mcp.config import Config                    # noqa: E402
from vcenter_mcp.spec_index import ApiIndex              # noqa: E402
from vcenter_mcp.tools import ToolService                # noqa: E402

# The real spec has far more sub-resources than the profile test's; the ones
# that steered the failing calls are added here.
SPEC = copy.deepcopy(tp.SPEC)
SPEC["paths"]["/api/vcenter/vm/{vm}/hardware/cpu"] = tp.op("get_cpu", tp.path_param("vm"))
SPEC["paths"]["/api/vcenter/vm/{vm}/hardware/memory"] = tp.op("get_memory", tp.path_param("vm"))
SPEC["paths"]["/api/vcenter/vm/{vm}/power"] = tp.op("get_power", tp.path_param("vm"))
SPEC["paths"]["/api/vcenter/datastore"] = tp.op("list_datastore", tp.NAMES)
SPEC["paths"]["/api/vcenter/network"] = tp.op("list_network", tp.NAMES)


class Client(tp.Client):
    async def send(self, prepared):
        path = prepared.url.split("://", 1)[-1].split("/", 1)[-1].split("?")[0]
        if path in ("api/vcenter/datastore", "api/vcenter/network"):
            self.sent.append(prepared.describe())
            return 200, [], {}
        if path.endswith("/hardware/cpu"):
            self.sent.append(prepared.describe())
            return 200, {"count": 2}, {}
        return await super().send(prepared)


def service():
    index = ApiIndex()
    index.add_spec(SPEC, "vcenter")
    client = Client(identity_ok=True)
    config = Config(vc_host="vc", vc_user="u", vc_password="p",
                    max_response_chars=2_000)
    return ToolService(config, index, client), client


class TestTheProfileWins(unittest.TestCase):
    def test_cpu_memory_disk_tools_in_one_go_despite_a_select(self):
        svc, client = service()
        out = asyncio.run(svc.query(
            request="bvx-testvm01의 CPU, 메모리, 디스크 총량, VMware Tools 상태를 한 번에 정리해줘",
            name="bvx-testvm01",
            select="cpu_count,memory_size_MiB,disk_size_MiB", limit=20))
        data = out["data"]
        for key in ("cpu_count", "memory_GiB", "disk_total_GB", "vmware_tools"):
            self.assertIn(key, data, key)
        self.assertNotIn("/hardware/cpu", " ".join(client.sent))

    def test_power_guest_os_and_ip_in_one_go_despite_a_select(self):
        svc, client = service()
        out = asyncio.run(svc.query(
            request="bvx-testvm01 전원 상태랑 게스트 OS, IP까지 알려줘",
            name="bvx-testvm01", select="name,power_state"))
        data = out["data"]
        self.assertEqual(data["power_state"], "POWERED_OFF")
        self.assertEqual(data["guest"]["ip_address"], "10.10.20.61")

    def test_datastore_and_network_of_a_vm_come_from_the_vm(self):
        svc, client = service()
        out = asyncio.run(svc.query(
            request="bvx-testvm01은 어느 데이터스토어를 쓰고 네트워크는 어디에 붙어 있어?",
            name="bvx-testvm01"))
        data = out["data"]
        self.assertTrue(out["ok"], out)
        self.assertIn("disks", data)
        self.assertIn("networks", data)
        self.assertEqual(data["disks"][0]["datastore"], "vsanDatastore")

    def test_a_single_area_still_reads_just_that_area(self):
        svc, client = service()
        out = asyncio.run(svc.query(request="bvx-testvm01의 VMware Tools 상태",
                                    name="bvx-testvm01"))
        self.assertTrue(any(c.endswith("/tools") for c in client.sent))
        self.assertEqual(out["data"]["run_state"], "NOT_RUNNING")

    def test_facets_are_counted_from_the_sentence(self):
        count = ToolService._facet_count
        self.assertEqual(count("bvx-testvm01의 VMware Tools 상태"), 1)
        self.assertEqual(count("전원 상태랑 게스트 OS, IP까지"), 2)
        self.assertGreaterEqual(count("CPU, 메모리, 디스크 총량, Tools 상태"), 4)
        self.assertEqual(count("bvx-testvm01 상세 정보"), 0)


if __name__ == "__main__":
    unittest.main()
