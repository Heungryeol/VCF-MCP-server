"""Physical layer: host hardware, uplink neighbours, short host names.

2026-10-16, Playground: "GPU 가 꽂힌 호스트와 모델" came back as the per-VM
vGPU table, "esx08.rainbow.lab 하드웨어 정보 알려줘" as not found, and
"esx09" (no domain) as "no host named esx09". Two SDK sweeps answer the
first two now -- vendor/model/serial/BIOS/CPU/memory/GPU per host, and the
LLDP/CDP neighbour of every vmnic -- and a short host name resolves to the
FQDN it is registered under, on both the SDK and the REST paths.
"""
import asyncio
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import demo_dryrun                                              # noqa: E402
from vcenter_mcp import vim_client                              # noqa: E402
from vcenter_mcp.tools import same_object_name                  # noqa: E402
from vcenter_mcp.turn_memory import name_in_sentence            # noqa: E402
from vcenter_mcp.vim_client import match_fleet_queries          # noqa: E402


def ask(svc, q, **kw):
    # Raw, not slimmed: `used.query` names the sweep, and slim_result cuts it.
    return asyncio.run(svc.query(request=q, limit=15, **kw))


def keys(r):
    return [f.key for f in match_fleet_queries(r)]


class TestShapes(unittest.TestCase):
    def test_hardware_rows_count_display_class_nvidia_devices_only(self):
        nv = lambda cls, name: types.SimpleNamespace(                   # noqa: E731
            vendorId=0x10de, vendorName="NVIDIA Corporation", classId=cls, deviceName=name)
        raw = [{"name": "esx08.rainbow.lab",
                "hardware.systemInfo": types.SimpleNamespace(
                    vendor="Lenovo", model="ThinkSystem SR650 V4", serialNumber="J30AB100"),
                "hardware.biosInfo": types.SimpleNamespace(biosVersion="KAE110M-1.20"),
                "hardware.cpuPkg": [types.SimpleNamespace(description="Intel(R)  Xeon(R) 6530")],
                "hardware.cpuInfo": types.SimpleNamespace(numCpuPackages=2, numCpuCores=64),
                "hardware.memorySize": 512 * 1024 ** 3,
                "hardware.pciDevice": [nv(0x0300, "NVIDIA L40S"), nv(0x0300, "NVIDIA L40S"),
                                       nv(0x0403, "NVIDIA audio")],
                "runtime.connectionState": "connected"}]
        row = vim_client._hardware_rows(raw)[0]
        self.assertEqual(row["gpus"], "NVIDIA L40S ×2")

    def test_graphics_info_counts_physical_gpus_not_sriov_functions(self):
        # esx08 with SR-IOV on: 33 PCI display functions for one L40S
        # (2026-10-19). config.graphicsInfo has the one card.
        nv = lambda cls, name: types.SimpleNamespace(                   # noqa: E731
            vendorId=0x10de, vendorName="NVIDIA Corporation", classId=cls, deviceName=name)
        raw = [{"name": "esx08.rainbow.lab",
                "hardware.systemInfo": types.SimpleNamespace(
                    vendor="Lenovo", model="ThinkSystem SR650 V4", serialNumber="J30AB100"),
                "hardware.biosInfo": types.SimpleNamespace(biosVersion="KAE110M-1.20"),
                "hardware.cpuPkg": [types.SimpleNamespace(description="Intel(R) Xeon(R) 6530")],
                "hardware.cpuInfo": types.SimpleNamespace(numCpuPackages=2, numCpuCores=64),
                "hardware.memorySize": 512 * 1024 ** 3,
                "hardware.pciDevice": [nv(0x0300, "NVIDIA L40S")] * 33,
                "config.graphicsInfo": [types.SimpleNamespace(
                    vendorName="NVIDIA Corporation", deviceName="NVIDIA L40S",
                    graphicsType="sharedDirect")],
                "runtime.connectionState": "connected"}]
        row = vim_client._hardware_rows(raw)[0]
        self.assertEqual(row["gpus"], "NVIDIA L40S")
        self.assertEqual(row["model"], "ThinkSystem SR650 V4")
        self.assertEqual(row["cpu"], "Intel(R) Xeon(R) 6530")
        self.assertEqual(row["memory_gb"], 512)
        self.assertEqual(row["serial"], "J30AB100")

    def test_uplink_rows_read_arista_platform_and_eos_from_lldp(self):
        lldp = types.SimpleNamespace(chassisId="00:1c:73:aa:bb:01", portId="Ethernet9/1",
                                     parameter=[
                                         types.SimpleNamespace(key="System Name", value="ks-tor-01"),
                                         types.SimpleNamespace(key="Port Description", value="Ethernet9/1"),
                                         types.SimpleNamespace(key="System Description",
                                                               value="Arista Networks EOS version 4.32.1F "
                                                                     "running on an Arista Networks DCS-7050SX3-48YC8")])
        pnic = types.SimpleNamespace(device="vmnic0", linkSpeed=types.SimpleNamespace(speedMb=25000))
        rows = vim_client._uplink_rows([
            {"host": "esx09.rainbow.lab", "pnic": pnic,
             "hint": types.SimpleNamespace(device="vmnic0", lldpInfo=lldp, connectedSwitchPort=None)},
            {"host": "esx09.rainbow.lab",
             "pnic": types.SimpleNamespace(device="vmnic1", linkSpeed=None), "hint": None}])
        self.assertEqual(rows[0]["switch"], "ks-tor-01")
        self.assertEqual(rows[0]["switch_port"], "Ethernet9/1")
        self.assertEqual(rows[0]["switch_model"], "Arista Networks DCS-7050SX3-48YC8")
        self.assertEqual(rows[0]["switch_os"], "EOS 4.32.1F")
        self.assertEqual(rows[0]["link"], "25 Gb")
        self.assertEqual(rows[1]["link"], "down")
        self.assertEqual(rows[1]["switch"], "")

    def test_cdp_fills_in_when_lldp_is_absent(self):
        cdp = types.SimpleNamespace(devId="sw-core", portId="Gi1/0/9",
                                    hardwarePlatform="cisco WS-C3850", softwareVersion="16.12.4")
        pnic = types.SimpleNamespace(device="vmnic0", linkSpeed=types.SimpleNamespace(speedMb=10000))
        rows = vim_client._uplink_rows([
            {"host": "h", "pnic": pnic,
             "hint": types.SimpleNamespace(device="vmnic0", lldpInfo=None, connectedSwitchPort=cdp)}])
        self.assertEqual(rows[0]["protocol"], "CDP")
        self.assertEqual(rows[0]["switch_model"], "cisco WS-C3850")


class TestMatching(unittest.TestCase):
    def test_hardware_words_select_the_host_sweep_not_the_vgpu_one(self):
        for q in ("GPU 가 꽂힌 호스트와 모델", "서버 모델이랑 시리얼 번호 알려줘",
                  "호스트별 BIOS 버전", "esx08.rainbow.lab 하드웨어 정보 알려줘 host",
                  "물리 서버 제조사와 모델 알려줘"):
            self.assertEqual(keys(q)[:1], ["host_hardware"], q)

    def test_vm_questions_stay_away_from_the_host_sweep(self):
        self.assertNotIn("host_hardware", keys("하드웨어 버전이 낮은 VM들이 어느 호스트에 있어?"))
        self.assertEqual(keys("GPU 호스트별 VGPU 프로파일 할당 현황을 보여줘.")[:1], ["vm_vgpu"])
        self.assertEqual(keys("어느 VM 에 어떤 vGPU 프로파일이 붙었는지")[:1], ["vm_vgpu"])

    def test_uplink_words_select_the_neighbour_sweep_as_whole_words(self):
        for q in ("호스트들이 어느 상단 스위치에 연결되어 있어?", "esx09 업링크가 어느 스위치 포트에 꽂혀 있어",
                  "ToR 스위치 모델이랑 EOS 버전 알려줘", "vmnic0 이 꽂힌 스위치 포트"):
            self.assertEqual(keys(q)[:1], ["host_uplinks"], q)
        # "tor" inside "datastores", "vmnic" across "vm nics": not the switch.
        self.assertNotIn("host_uplinks", keys("datastores top3"))
        self.assertNotIn("host_uplinks", keys("23 vm nics"))
        self.assertNotIn("host_uplinks", keys("health storage"))


class TestShortHostName(unittest.TestCase):
    def test_same_object_name_accepts_the_first_label_only_for_dotted_names(self):
        self.assertTrue(same_object_name("esx09.rainbow.lab", "esx09"))
        self.assertTrue(same_object_name("esx09.rainbow.lab", "ESX09.rainbow.lab"))
        self.assertFalse(same_object_name("esx09.rainbow.lab", "esx0"))
        self.assertFalse(same_object_name("bvx-dev2", "bvx-dev"))
        self.assertFalse(same_object_name("esx09.rainbow.lab", "rainbow"))

    def test_short_host_token_is_a_name(self):
        self.assertEqual(name_in_sentence("esx09 업링크가 어느 스위치 포트에 꽂혀 있어"), "esx09")
        self.assertEqual(name_in_sentence("esx09 하드웨어 정보"), "esx09")
        self.assertEqual(name_in_sentence("ESXi 호스트 버전 정보 보여줘"), "")
        self.assertEqual(name_in_sentence("GPU 가 꽂힌 호스트와 모델"), "")


class TestAnswers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.svc = demo_dryrun.build(cap=2800)

    def test_gpu_hosts_and_model(self):
        r = ask(self.svc, "GPU 가 꽂힌 호스트와 모델")
        self.assertEqual(r["used"]["query"], "host_hardware")
        table = r["data"]["table"]
        self.assertIn("esx08.rainbow.lab", table)
        self.assertIn("esx10.rainbow.lab", table)
        self.assertNotIn("esx09.rainbow.lab", table)
        self.assertIn("ThinkSystem SR650 V4", table)
        self.assertIn("NVIDIA L40S", table)
        self.assertIn("GPU 장착 2대 (esx08, esx10)", r["headline"])

    def test_named_host_hardware_by_fqdn_and_by_short_name(self):
        for q in ("esx08.rainbow.lab 하드웨어 정보 알려줘", "esx08 하드웨어 정보"):
            r = ask(self.svc, q)
            self.assertEqual(r["used"]["query"], "host_hardware", q)
            self.assertEqual(r.get("resolved_name"), "esx08.rainbow.lab", q)
            self.assertEqual(r["data"]["table"].count("rainbow.lab"), 1, q)
            self.assertTrue(r["headline"].startswith("esx08.rainbow.lab: Lenovo ThinkSystem SR650 V4"), q)
        # "상세 사양" is the host-info answer since 2026-10-21 (admin: "<host>
        # 정보/상세 정보/사양"): the model still leads, usage and VMs follow.
        r = ask(self.svc, "esx08.rainbow.lab 호스트의 상세 사양을 알려줘")
        self.assertEqual(r["used"]["query"], "host_info")
        self.assertEqual(r.get("resolved_name"), "esx08.rainbow.lab")
        self.assertTrue(r["headline"].startswith("esx08.rainbow.lab: Lenovo ThinkSystem SR650 V4"), r["headline"])
        r = ask(self.svc, "esx09 하드웨어 정보")
        self.assertIn("GPU 없음", r["headline"])

    def test_unknown_short_name_is_not_found_as_a_host(self):
        r = ask(self.svc, "esx12 하드웨어 정보")
        self.assertEqual(r.get("error"), "not_found")
        self.assertIn("no host named 'esx12'", r["detail"])

    def test_uplinks_of_one_host_and_of_all(self):
        r = ask(self.svc, "esx09 업링크가 어느 스위치 포트에 꽂혀 있어")
        self.assertEqual(r["used"]["query"], "host_uplinks")
        self.assertEqual(r.get("resolved_name"), "esx09.rainbow.lab")
        self.assertEqual(r["data"]["table"].count("esx09.rainbow.lab"), 2)
        self.assertIn("ks-tor-01", r["headline"])
        self.assertIn("DCS-7050SX3-48YC8", r["headline"])
        r = ask(self.svc, "호스트들이 어느 상단 스위치에 연결되어 있어?")
        self.assertEqual(r["used"]["query"], "host_uplinks")
        self.assertTrue(r["headline"].startswith("호스트 4대 업링크 8개"), r["headline"])
        self.assertIn("이웃 정보 없는 포트 1개", r["headline"])
        self.assertIn("EOS 4.32.1F", r["data"]["table"])

    def test_short_host_name_on_the_rest_path(self):
        # With the SDK path on, "esx09 정보" is the host-info answer; the REST
        # path answers it when the SDK is off (test_host_info covers both).
        svc = demo_dryrun.build(cap=2800)
        svc.vim = None
        r = ask(svc, "esx09 정보 알려줘")
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(r["data"].get("name"), "esx09.rainbow.lab")
        r = ask(self.svc, "esx09 호스트 상태 알려줘")
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(r["used"]["op_id"], "get_api_vcenter_host")

    def test_the_vgpu_sweep_still_answers_profile_questions(self):
        r = ask(self.svc, "GPU 호스트별 VGPU 프로파일 할당 현황을 보여줘.")
        self.assertEqual(r["used"]["query"], "vm_vgpu")

    def test_placement_question_with_a_short_host_name_keeps_its_route(self):
        r = ask(self.svc, "esx09 에 올라간 VM 몇 대야?")
        self.assertEqual(r["used"]["query"], "vm_placement")


if __name__ == "__main__":
    unittest.main()


class TestNvidiaDriver(unittest.TestCase):
    def test_driver_version_and_branch_from_the_vib_list(self):
        pkgs = [{"name": "nvdgpumgmtdaemon", "version": "570.158.02-1OEM.700.1.0.15843807"},
                {"name": "NVD-AIE-800", "version": "570.158.02-1OEM.800.1.0.20613240"}]
        self.assertEqual(vim_client._nvidia_driver(pkgs), "570.158.02 (vGPU 18)")
        self.assertEqual(vim_client._nvidia_driver([{"name": "NVD-VGPU-702", "version": "535.129.03-1OEM"}]),
                         "535.129.03 (vGPU 16)")
        self.assertEqual(vim_client._nvidia_driver([]), "")

    def test_driver_questions_reach_the_hardware_sweep(self):
        svc = demo_dryrun.build(cap=2800)
        for q in ("GPU 드라이버 버전 알려줘", "vGPU 소프트웨어 릴리스가 뭐야?", "esx08 NVIDIA 드라이버 버전"):
            r = ask(svc, q)
            self.assertEqual(r["used"]["query"], "host_hardware", q)
            self.assertIn("570.158.02 (vGPU 18)", r["headline"], q)
        r = ask(svc, "GPU 호스트별 VGPU 프로파일 할당 현황을 보여줘.")
        self.assertEqual(r["used"]["query"], "vm_vgpu")

    def test_select_keeps_the_host_column_and_serial_question_skips_the_driver(self):
        svc = demo_dryrun.build(cap=2800)
        r = ask(svc, "호스트들의 서버 모델이랑 시리얼 번호 알려줘", select="model,serial")
        self.assertEqual(r["data"]["columns"], ["host", "model", "serial"])
        self.assertNotIn("드라이버", r["headline"])
        self.assertIn("GPU 장착 2대", r["headline"])


class TestAfterAVmQuestion(unittest.TestCase):
    """BACKLOG #90 (2026-10-19): on 159 the demo order asks about bvx-mcp
    for six turns, then "esx08 하드웨어 정보" -- which came back as
    not_found: no host named 'bvx-mcp'. The remembered VM must not follow
    a sentence that names a host, names any collection, or reports a
    symptom the manual answers."""

    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)
        ask(self.svc, "bvx-testvm01 정보 전부 알려줘")
        ask(self.svc, "bvx-testvm01 스냅샷 있어?")

    def test_a_short_host_name_is_a_name(self):
        r = ask(self.svc, "esx08 하드웨어 정보 알려줘")
        self.assertNotIn("error", r, r.get("message"))
        self.assertTrue(r["headline"].startswith("esx08.rainbow.lab"), r["headline"])

    def test_a_host_sweep_is_not_about_the_last_vm(self):
        r = ask(self.svc, "호스트별 BIOS 버전이랑 메모리 용량 보여줘")
        self.assertNotIn("error", r, r.get("message"))
        self.assertIn("호스트 4대", r["headline"])

    def test_a_symptom_goes_to_the_manual(self):
        r = ask(self.svc, "서버 전원이 안 켜져")
        # No KB in this fixture: it must not answer for the VM either.
        self.assertNotIn("bvx-testvm01", r.get("headline") or "")
