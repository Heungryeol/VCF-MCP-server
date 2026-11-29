"""이름으로 부른 객체를 프로필 한 장으로 정리하는 경로.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_profile
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.config import Config                   # noqa: E402
from vcenter_mcp.profile import (datastore_of, entries,  # noqa: E402
                                 gb, gib_from_mib, vm_profile)
from vcenter_mcp.spec_index import ApiIndex             # noqa: E402
from vcenter_mcp.tools import ToolService, wire_len     # noqa: E402
from vcenter_mcp.vc_client import readable_rows         # noqa: E402


def op(oid, params=None):
    return {"get": {"operationId": oid, "summary": oid.replace("_", " "),
                    "parameters": params or [],
                    "responses": {"200": {"description": "ok"}}}}


def path_param(name):
    return [{"name": name, "in": "path", "required": True,
             "schema": {"type": "string"}}]


NAMES = [{"name": "names", "in": "query",
          "schema": {"type": "array", "items": {"type": "string"}}}]

SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
    "/api/vcenter/vm": op("list_vm", NAMES),
    "/api/vcenter/vm/{vm}": op("get_vm", path_param("vm")),
    "/api/vcenter/vm/{vm}/tools": op("get_tools", path_param("vm")),
    "/api/vcenter/vm/{vm}/guest/identity": op("get_identity", path_param("vm")),
    "/api/vcenter/vm/{vm}/hardware/disk": op("list_disk", path_param("vm")),
}}

# 실제 vCenter 가 돌려주는 모양. 디스크와 랜카드가 {key, value} 목록이고
# 용량은 바이트, 메모리는 MiB 다.
DETAIL = {
    "name": "bvx-testvm01", "power_state": "POWERED_OFF",
    "guest_OS": "OTHER_LINUX_64",
    "cpu": {"count": 2, "cores_per_socket": 1, "hot_add_enabled": False},
    "memory": {"size_MiB": 4096, "hot_add_enabled": False},
    "disks": [
        {"key": "2000", "value": {"label": "Hard disk 1", "type": "SCSI",
                                  "capacity": 21474836480,
                                  "backing": {"type": "VMDK_FILE",
                                              "vmdk_file": "[vsanDatastore] a/b.vmdk"}}},
        {"key": "2001", "value": {"label": "Hard disk 2", "type": "SCSI",
                                  "capacity": 107374182400,
                                  "backing": {"type": "VMDK_FILE",
                                              "vmdk_file": "[vsanDatastore] a/c.vmdk"}}},
    ],
    "nics": [{"key": "4000", "value": {
        "label": "Network adapter 1", "type": "VMXNET3",
        "mac_address": "00:50:56:98:1a:2b", "state": "NOT_CONNECTED",
        "backing": {"type": "STANDARD_PORTGROUP", "network_name": "VM Network",
                    "network": "network-13"}}}],
    "cdroms": [{"key": "16000", "value": {"label": "CD/DVD drive 1"}}],
    "scsi_adapters": [{"key": "1000", "value": {"label": "SCSI controller 0"}}],
    "sata_adapters": [], "nvme_adapters": [], "serial_ports": [],
    "parallel_ports": [], "floppies": [],
    "boot": {"type": "BIOS", "delay": 0, "retry": False},
    "hardware": {"version": "VMX_21", "upgrade_policy": "NEVER"},
}
TOOLS = {"run_state": "NOT_RUNNING", "version_status": "UNMANAGED",
         "upgrade_policy": "MANUAL", "version_number": 0,
         "install_attempt_count": 0}


class Client:
    def __init__(self, identity_ok=False):
        self.sent = []
        self.identity_ok = identity_ok

    async def send(self, prepared):
        self.sent.append(prepared.describe())
        path = prepared.url.split("://", 1)[-1].split("/", 1)[-1].split("?")[0]
        if path == "api/vcenter/vm":
            return 200, [{"vm": "vm-25051", "name": "bvx-testvm01"}], {}
        if path.endswith("/tools"):
            return 200, TOOLS, {}
        if path.endswith("/guest/identity"):
            if self.identity_ok:
                return 200, {"host_name": "testvm01.lab.local",
                             "ip_address": "10.10.20.61",
                             "full_name": {"default_message": "Ubuntu 22.04"},
                             "family": "LINUX"}, {}
            return 503, {"error_type": "SERVICE_UNAVAILABLE"}, {}
        if path.endswith("/hardware/disk"):
            return 200, [{"disk": "2000"}], {}
        return 200, DETAIL, {}


def service(cap=2800, identity_ok=False, **overrides):
    index = ApiIndex()
    index.add_spec(SPEC, "vcenter")
    client = Client(identity_ok=identity_ok)
    config = Config(vc_host="vc", vc_user="u", vc_password="p",
                    max_response_chars=cap, **overrides)
    return ToolService(config, index, client), client


class TestShaping(unittest.TestCase):
    def test_units(self):
        self.assertEqual(gb(21474836480), 20.0)
        self.assertEqual(gib_from_mib(4096), 4.0)
        self.assertIsNone(gb("21474836480"))
        self.assertIsNone(gb(True))

    def test_datastore_name_only(self):
        self.assertEqual(datastore_of("[vsanDatastore] a/b.vmdk"), "vsanDatastore")
        self.assertIsNone(datastore_of("a/b.vmdk"))

    def test_entries_handles_every_shape(self):
        self.assertEqual(entries([{"key": "1", "value": {"a": 2}}]),
                         [{"_key": "1", "a": 2}])
        self.assertEqual(entries([{"a": 2}]), [{"a": 2}])
        self.assertEqual(entries({"1": {"a": 2}}), [{"_key": "1", "a": 2}])
        self.assertEqual(entries(None), [])

    def test_profile_keeps_what_people_ask_for(self):
        out = vm_profile(DETAIL)
        self.assertEqual(out["cpu_count"], 2)
        self.assertEqual(out["memory_GiB"], 4.0)
        self.assertEqual(out["disk_total_GB"], 120)
        self.assertEqual([d["capacity_GB"] for d in out["disks"]], [20.0, 100])
        self.assertEqual(out["disks"][0]["datastore"], "vsanDatastore")
        self.assertEqual(out["networks"][0]["network"], "VM Network")
        self.assertIs(out["networks"][0]["connected"], False)
        self.assertEqual(out["hardware_version"], "VMX_21")

    def test_profile_is_smaller_than_the_raw_detail(self):
        # 이것이 이 모듈의 존재 이유다. 더 많은 사실을 더 작은 응답에 담는다.
        self.assertLess(wire_len(vm_profile(DETAIL)), wire_len(DETAIL))

    def test_empty_slots_are_dropped(self):
        out = vm_profile(DETAIL)
        self.assertNotIn("sata_adapters", out)
        self.assertNotIn("floppies", out)


class TestReadableUnits(unittest.TestCase):
    def test_bytes_get_a_gb_neighbour(self):
        rows = readable_rows([{"name": "ds1", "capacity": 536870912000,
                               "free_space": 53687091200}])
        self.assertEqual(rows[0]["capacity_GB"], 500)
        self.assertEqual(rows[0]["free_GB"], 50.0)
        # 원본은 남는다. sort 와 select 가 그 이름으로 걸려 있다.
        self.assertIn("capacity", rows[0])

    def test_small_numbers_are_left_alone(self):
        rows = readable_rows([{"name": "x", "capacity": 12}])
        self.assertNotIn("capacity_GB", rows[0])

    def test_free_space_under_one_gib_is_still_shown(self):
        # 159 rehearsal F2 (10-22): sc-nfs01-ds 19.5 GB, 271 MB free, 1.4%
        # -- FREE_GB was blank because the value was under 1 GiB.
        rows = readable_rows([
            {"name": "sc-nfs01-ds", "capacity": int(19.5 * 1024 ** 3),
             "free_space": 271 * 1024 ** 2},
            {"name": "full", "capacity": 100 * 1024 ** 3, "free_space": 0},
            {"name": "mid", "capacity": 100 * 1024 ** 3,
             "free_space": int(5.4321 * 1024 ** 3)},
        ])
        self.assertEqual(rows[0]["free_GB"], 0.26)
        self.assertEqual(rows[0]["capacity_GB"], 19.5)
        self.assertEqual(rows[1]["free_GB"], 0)
        self.assertEqual(str(rows[1]["free_GB"]), "0")
        self.assertEqual(rows[2]["free_GB"], 5.43)

    def test_under_ten_megabytes_free_is_not_zero(self):
        # QA L5 (10-22): 4 MB left rounded to 0.0 at two decimals and read as plainly full.
        from vcenter_mcp.vc_client import sort_rows
        rows = readable_rows([
            {"name": "almost", "capacity": 20 * 1024 ** 3, "free_space": 4 * 1024 ** 2},
            {"name": "full", "capacity": 20 * 1024 ** 3, "free_space": 0},
            {"name": "some", "capacity": 20 * 1024 ** 3, "free_space": 30 * 1024 ** 2},
        ])
        self.assertEqual([r["free_GB"] for r in rows], ["<0.01", 0, 0.03])
        # Sorting by the column still orders them (a string sorts as the smallest figure above 0).
        self.assertEqual([r["name"] for r in sort_rows(rows, "free_GB asc")], ["full", "almost", "some"])
        self.assertEqual([r["name"] for r in sort_rows(rows, "free_GB desc")], ["some", "almost", "full"])

    def test_a_small_number_without_a_capacity_is_still_left_alone(self):
        rows = readable_rows([{"name": "x", "free_space": 12}])
        self.assertNotIn("free_GB", rows[0])

    def test_mib_memory(self):
        rows = readable_rows([{"name": "vm", "memory_size_MiB": 8192}])
        self.assertEqual(rows[0]["memory_GiB"], 8.0)


class TestProfileEndToEnd(unittest.TestCase):
    def test_one_question_reads_detail_and_tools(self):
        svc, client = service()
        out = asyncio.run(svc.query(request="virtual machines",
                                    name="bvx-testvm01"))
        self.assertTrue(out["ok"])
        data = out["data"]
        self.assertEqual(data["cpu_count"], 2)
        self.assertEqual(data["memory_GiB"], 4.0)
        self.assertEqual(data["vmware_tools"]["run_state"], "NOT_RUNNING")
        self.assertIn("/api/vcenter/vm/{vm}/tools", out["read"])

    def test_powered_off_guest_becomes_a_note_not_an_error(self):
        svc, _ = service()
        out = asyncio.run(svc.query(request="virtual machines",
                                    name="bvx-testvm01"))
        self.assertTrue(out["ok"])
        self.assertIn("VMware Tools", out.get("note", ""))
        self.assertNotIn("guest", out["data"])

    def test_running_guest_is_merged_in(self):
        svc, _ = service(identity_ok=True)
        out = asyncio.run(svc.query(request="virtual machines",
                                    name="bvx-testvm01"))
        self.assertEqual(out["data"]["guest"]["ip_address"], "10.10.20.61")
        self.assertEqual(out["data"]["guest"]["os"], "Ubuntu 22.04")

    def test_a_tight_cap_folds_lists_instead_of_losing_the_basics(self):
        # 예전에는 여기서 CPU 와 메모리가 먼저 잘려 나갔고, 모델은 vCenter 가
        # 할당량을 주지 않는다고 답했다.
        svc, _ = service(cap=1200)
        out = asyncio.run(svc.query(request="virtual machines",
                                    name="bvx-testvm01"))
        data = out["data"]
        self.assertEqual(data["cpu_count"], 2)
        self.assertEqual(data["memory_GiB"], 4.0)
        self.assertEqual(data["disk_total_GB"], 120)

    def test_a_subresource_question_still_goes_straight_there(self):
        svc, client = service()
        out = asyncio.run(svc.query(request="bvx-testvm01 디스크 목록",
                                    name="bvx-testvm01"))
        # Since 2026-10-19 the disk list is read off the VM detail (the
        # /hardware/disk list carries only ids), but still no side reads.
        self.assertIn("/api/vcenter/vm/{vm}", out["used_detail"]["path"])
        self.assertTrue(isinstance(out["data"], list) and out["data"], out)
        self.assertIn("label", out["data"][0])
        self.assertNotIn("/tools", " ".join(client.sent))

    def test_select_opts_out_of_the_profile(self):
        svc, _ = service()
        out = asyncio.run(svc.query(request="virtual machines",
                                    name="bvx-testvm01", select="name,power_state"))
        self.assertNotIn("read", out)

    def test_guest_query_on_a_toolsless_vm_answers_from_the_config(self):
        # 실환경 사고: "Tools 미설치 VM 의 게스트 OS 정보 확인" 에 빈손으로
        # 답했더니 모델이 같은 호출을 되풀이했고 플랫폼이 오류를 냈다.
        svc, client = service()
        out = asyncio.run(svc.query(request="게스트 OS 알려줘",
                                    name="bvx-testvm01"))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["data"]["guest_OS"], "OTHER_LINUX_64")
        self.assertEqual(out["source"], "configured")
        self.assertIn("설정된", out["note"])
        # 설정된 값과 게스트가 보고한 값을 섞지 않는다.
        self.assertNotIn("ip_address", out["data"])

    def test_a_running_guest_still_wins(self):
        svc, _ = service(identity_ok=True)
        out = asyncio.run(svc.query(request="게스트 OS 알려줘",
                                    name="bvx-testvm01"))
        self.assertEqual(out["data"]["ip_address"], "10.10.20.61")
        self.assertNotIn("source", out)

    def test_profile_can_be_turned_off(self):
        svc, client = service(object_profile=False)
        asyncio.run(svc.query(request="virtual machines", name="bvx-testvm01"))
        self.assertNotIn("/tools", " ".join(client.sent))


if __name__ == "__main__":
    unittest.main()
