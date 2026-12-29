"""One named VM's whole page the first time (159 lab, 2026-10-21).

"ks-translate의 상세 사양을 알려줘" came back as one wide row; the person then
asked for the Tools version, the disk type and the VMX version one by one and
said "from now on, show it all". The REST profile has no thin/thick flag, so
the "Thin" in that conversation came from no tool. The page is now read from
the vSphere SDK in one call (vm_detail.py) and carries those fields.
"""
import asyncio
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                              # noqa: E402
from demo_dryrun import (ClusterComputeResource, ParaVirtualSCSIController,  # noqa: E402
                         VirtualDisk, VirtualE1000e, VirtualVmxnet3)
from vcenter_mcp import vm_detail                               # noqa: E402
from vcenter_mcp.tools import slim_result, wire_len             # noqa: E402

NS = types.SimpleNamespace


def ask(svc, q, **kw):
    return slim_result(asyncio.run(svc.query(request=q, limit=15, **kw)))


def disk(key, gib, thin=None, eager=None, store="vsanDatastore", mode="persistent", label=None):
    backing = NS(fileName=f"[{store}] vm/vm_{key}.vmdk", datastore=NS(name=store), diskMode=mode)
    if thin is not None:
        backing.thinProvisioned = thin
    if eager is not None:
        backing.eagerlyScrub = eager
    return VirtualDisk(key=key, controllerKey=1000, capacityInBytes=gib * 1024 ** 3,
                       deviceInfo=NS(label=label or f"Hard disk {key - 1999}"), backing=backing)


def props(devices, **extra):
    """ks-translate as the lab has it, with the devices given."""
    base = {
        "name": "ks-translate", "runtime.powerState": "poweredOn",
        "runtime.host": NS(name="esx08.rainbow.lab", parent=ClusterComputeResource(name="ks-mgmt-cl01")),
        "runtime.consolidationNeeded": False,
        "resourcePool": NS(name="Resources"), "parent": NS(name="ai-apps"),
        "network": [NS(name="ks-mgmt-vds01-pg-app", key="dvportgroup-21"), NS(name="VM Network")],
        "config.version": "vmx-21", "config.guestFullName": "Ubuntu Linux (64-bit)",
        "config.firmware": "efi",
        "config.hardware": NS(numCPU=8, numCoresPerSocket=4, memoryMB=32768,
                              device=[ParaVirtualSCSIController(key=1000)] + devices),
        "config.cpuAllocation": NS(reservation=0, limit=-1),
        "config.memoryAllocation": NS(reservation=0, limit=-1),
        "guest.toolsRunningStatus": "guestToolsRunning",
        "guest.toolsVersionStatus2": "guestToolsCurrent", "guest.toolsVersion": "12416",
    }
    base.update(extra)
    return base


def page(d, cap=2800):
    def wrap(head, table, folded):
        out = {"status": 200, "ok": True, "data": {"_format": "markdown", "table": table},
               "headline": head + "."}
        if folded:
            out["folded"] = "크기 제한으로 생략: " + ", ".join(folded)
        return out
    return vm_detail.render(d, cap, wire_len, wrap)


class TestThePageCarriesWhatWasAskedFor(unittest.TestCase):
    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_a_detail_question_answers_with_every_field_from_the_sdk(self):
        out = ask(self.svc, "bvx-testvm01의 상세 사양을 알려줘")
        self.assertEqual(out["used"]["source"], "vsphere-sdk", out)
        self.assertTrue(out["headline"].startswith("bvx-testvm01: 켜짐, esx09.rainbow.lab · rainbow-cluster"),
                        out["headline"])
        table = out["data"]["table"]
        for field in ("| 호스트 |", "| 게스트 OS |", "| 하드웨어 버전 | vmx-21 · 펌웨어 EFI |", "| vCPU | 4",
                      "| 메모리 | 8 GiB |", "| 생성일 |", "| 스냅샷 | 0개 |",
                      "| VMware Tools | 실행 중 · 최신 · 12352 (12.2.0) |",
                      "| 프로비저닝 |", "| thin |", "| PVSCSI |", "| vmxnet3 |", "| 00:50:56:98:1a:2b |"):
            self.assertIn(field, table)
        self.assertLessEqual(wire_len(out), 2800)

    def test_every_way_of_asking_reaches_the_page(self):
        for q in ("bvx-testvm01 사양", "bvx-testvm01 스펙", "bvx-testvm01 정보", "bvx-testvm01 정보 전부 알려줘",
                  "bvx-testvm01 상세 정보 보여줘", "bvx-testvm01 details", "bvx-testvm01 specs",
                  "bvx-testvm01 VMX 버전은?", "bvx-testvm01 디스크 프로비저닝 타입"):
            out = ask(self.svc, q)
            self.assertEqual((out.get("used") or {}).get("source"), "vsphere-sdk", (q, out))
            self.assertEqual(out.get("resolved_name"), "bvx-testvm01", q)

    def test_the_159_conversation_is_answered_whole_from_the_first_turn(self):
        # Turn 1 already has what turns 2-4 asked for; turns 2 and 3 (no name)
        # stay on the same VM and the same page.
        first = ask(self.svc, "bvx-testvm01의 상세 사양을 알려줘")
        for field in ("12352 (12.2.0)", "| thin |", "vmx-21"):
            self.assertIn(field, first["data"]["table"])
        for q in ("더 자세한 사양 보여줘 VM tools 버전까지 포함해서",
                  "가상 머신 디스크 파일의 type 도 포함해서"):
            out = ask(self.svc, q)
            self.assertEqual(out.get("resolved_name"), "bvx-testvm01", (q, out))
            self.assertIn("직전에 다룬 bvx-testvm01", out.get("assumed", ""))
        out = ask(self.svc, "VMX 버전은?", name="bvx-testvm01")         # no_match before
        self.assertIn("vmx-21", out["headline"])

    def test_a_pointer_reaches_the_page_of_the_remembered_vm(self):
        ask(self.svc, "bvx-testvm01 tools 버전")             # the REST profile remembers it
        out = ask(self.svc, "이 VM 사양 알려줘")
        self.assertEqual(out.get("resolved_name"), "bvx-testvm01", out)
        self.assertEqual(out["used"]["source"], "vsphere-sdk")

    def test_a_pointer_reaches_the_vm_when_the_ledger_row_is_read(self):
        # W-779 step 4, group object: what the gateway keeps of the first answer (the box's out, as a ledger row) is read by a
        # product that started again, and "이 VM 사양" reaches the same page as with the product's own memory.
        import time
        from vcenter_mcp.turn_memory import CONTEXT_BOX, ContextBox
        alone = ask(self.svc, "bvx-testvm01 tools 버전")
        expected = ask(self.svc, "이 VM 사양 알려줘")
        box = ContextBox({}, read=("doc", "rest", "fleet", "object"))
        token = CONTEXT_BOX.set(box)
        try:
            ask(demo_dryrun.build(cap=2800), "bvx-testvm01 tools 버전")
        finally:
            CONTEXT_BOX.reset(token)
        self.assertTrue(box.out, "the first answer wrote nothing to the box")
        seed = {target: {"ts": time.time(), "slot": slot} for target, slot in box.out.items()}
        token = CONTEXT_BOX.set(ContextBox(seed, read=("doc", "rest", "fleet", "object")))
        try:
            out = ask(demo_dryrun.build(cap=2800), "이 VM 사양 알려줘")      # a new service: nothing of its own
        finally:
            CONTEXT_BOX.reset(token)
        self.assertEqual(out.get("resolved_name"), "bvx-testvm01", out)
        self.assertEqual(out.get("resolved_name"), expected.get("resolved_name"))
        self.assertEqual((out.get("used") or {}).get("source"), (expected.get("used") or {}).get("source"))

    def test_the_remembered_vm_is_the_page_vm_for_the_next_question(self):
        ask(self.svc, "bvx-testvm01 상세 사양")
        out = ask(self.svc, "디스크 목록 보여줘")
        self.assertEqual(out.get("resolved_name"), "bvx-testvm01", out)


class TestNarrowerQuestionsStayWhereTheyWere(unittest.TestCase):
    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_tools_version_of_one_vm_is_still_the_rest_profile(self):
        out = ask(self.svc, "bvx-testvm01 tools 버전")
        self.assertEqual(out["used"].get("op_id"), "get_api_vcenter_vm", out)

    def test_fleet_and_list_questions_are_not_one_vm(self):
        self.assertEqual(ask(self.svc, "VM 하드웨어 버전 목록")["used"]["source"], "vsphere-sdk")
        self.assertIn("188대", ask(self.svc, "VM 하드웨어 버전 목록")["headline"])
        self.assertEqual(ask(self.svc, "전원 꺼진 VM")["used"].get("op_id"), "get_api_vcenter_vm")
        # The disk list stays a list (not the page); its rows come from the
        # SDK read now, with provisioning (QA2/QA3 on #42).
        out = ask(self.svc, "bvx-testvm01 디스크 목록 보여줘")
        self.assertEqual(out["used"], {"source": "vsphere-sdk"})
        self.assertIsInstance(out["data"], list)

    def test_the_ranking_with_specs_is_still_operations_first(self):
        # An Ops ranking plus vCenter detail; nothing here may take it.
        out = ask(self.svc, "가장 사용률이 높은 VM들의 상세 사양")
        self.assertEqual(out.get("other_tool"), "ops_query", out)
        self.assertFalse(vm_detail.asks_vm_detail("가장 사용률이 높은 VM들의 상세 사양"))

    def test_routing_words(self):
        yes = ["ks-translate의 상세 사양을 알려줘", "ks-translate 사양", "ks-translate 스펙",
               "ks-translate 정보", "ks-translate 정보 전부 알려줘", "ks-translate details",
               "ks-translate specs", "ks-translate 디스크 type", "ks-translate VMX 버전은?"]
        no = ["ks-translate 구성도", "ks-translate 토폴로지 보여줘", "ks-translate 관계",
              "ks-translate CPU 사용률", "ks-translate 로그", "ks-translate tools 버전",
              "ks-translate 상태", "ks-translate 네트워크 정보", "ks-translate 메모리 늘려줘",
              "VM 목록 상세", "ks-translate 스냅샷 있어?"]
        for q in yes:
            self.assertTrue(vm_detail.asks_vm_detail(q, "ks-translate"), q)
        for q in no:
            self.assertFalse(vm_detail.asks_vm_detail(q, "ks-translate"), q)
        self.assertFalse(vm_detail.continues_detail("VM 디스크 type 보여줘"))
        self.assertTrue(vm_detail.continues_detail("가상 머신 디스크 파일의 type 도 포함해서"))


class TestNotFound(unittest.TestCase):
    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_the_missing_vm_message_of_the_rest_route_is_unchanged(self):
        out = ask(self.svc, "no-such-vm01 정보 전부 알려줘")
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertNotIn("data", out)
        self.assertIn("'no-such-vm01'", out["detail"])

    def test_a_missing_vm_spec_question_is_not_found_rather_than_not_covered(self):
        out = ask(self.svc, "no-such-vm01 상세 사양")       # no_match ("not covered") before
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertIn("VM 이 없습니다", out["headline"])

    def test_a_failed_sdk_read_falls_back_to_the_rest_profile(self):
        async def broken(name):
            raise RuntimeError("session lost")
        self.svc.vim.collect_vm_detail = broken
        out = ask(self.svc, "bvx-testvm01 정보 전부 알려줘")
        self.assertEqual(out["used"].get("op_id"), "get_api_vcenter_vm", out)
        self.assertTrue(out["headline"].startswith("bvx-testvm01:"))


class TestValuesComeFromTheSdkAsReported(unittest.TestCase):
    def test_thin_thick_eager_and_lazy(self):
        d = vm_detail.extract(props([disk(2000, 100, thin=True), disk(2001, 200, thin=False, eager=True),
                                     disk(2002, 300, thin=False), disk(2003, 50)]))
        self.assertEqual([x["provisioning"] for x in d["disks"]],
                         ["thin", "thick eager zeroed", "thick lazy zeroed", "알 수 없음"])
        rdm = VirtualDisk(key=2004, controllerKey=1000, capacityInBytes=1024 ** 3,
                          deviceInfo=NS(label="Hard disk 5"),
                          backing=type("VirtualDiskRawDiskMappingVer1BackingInfo", (NS,), {})(
                              compatibilityMode="physicalMode", diskMode="independent_persistent",
                              fileName="[ds1] vm/rdm.vmdk"))
        d = vm_detail.extract(props([rdm]))
        self.assertEqual(d["disks"][0]["provisioning"], "RDM (physicalMode)")
        self.assertEqual(d["disks"][0]["mode"], "independent persistent")
        self.assertEqual(d["disks"][0]["datastore"], "ds1")       # from the file path

    def test_two_nics_with_their_networks_and_guest_ips(self):
        nics = [VirtualVmxnet3(key=4000, macAddress="00:50:56:aa:00:01",
                               deviceInfo=NS(label="Network adapter 1"), connectable=NS(connected=True),
                               backing=NS(port=NS(portgroupKey="dvportgroup-21"))),
                VirtualE1000e(key=4001, macAddress="00:50:56:aa:00:02",
                              deviceInfo=NS(label="Network adapter 2"), connectable=NS(connected=False),
                              backing=NS(network=NS(name="VM Network"), deviceName="VM Network"))]
        d = vm_detail.extract(props(nics, **{
            "guest.net": [NS(macAddress="00:50:56:AA:00:01", ipAddress=["fe80::1", "10.1.2.3"])],
            "guest.ipAddress": "10.1.2.3"}))
        self.assertEqual([(n["type"], n["network"], n["connected"]) for n in d["nics"]],
                         [("vmxnet3", "ks-mgmt-vds01-pg-app", True), ("e1000e", "VM Network", False)])
        self.assertEqual(d["nics"][0]["ips"], ["10.1.2.3"])        # link-local dropped
        self.assertEqual(d["nics"][1]["ips"], [])
        table = page(d)["data"]["table"]
        self.assertIn("| Network adapter 2 | e1000e | VM Network | 아니오 |", table)

    def test_the_rest_of_the_scalars(self):
        d = vm_detail.extract(props([disk(2000, 40, thin=True)], **{
            "guest.guestFullName": "Ubuntu 22.04.4 LTS",
            "config.cpuAllocation": NS(reservation=2000, limit=-1),
            "config.memoryAllocation": NS(reservation=0, limit=16384),
            "snapshot": NS(rootSnapshotList=[NS(childSnapshotList=[NS(childSnapshotList=[])])]),
            "runtime.consolidationNeeded": True}))
        out = page(d)
        self.assertEqual(out["headline"],
                         "ks-translate: 켜짐, esx08.rainbow.lab · ks-mgmt-cl01, Ubuntu 22.04.4 LTS, 하드웨어 vmx-21.")
        table = out["data"]["table"]
        self.assertIn("| vCPU | 8 (2소켓 × 4코어) |", table)
        self.assertIn("| 메모리 | 32 GiB |", table)
        self.assertIn("설정 Ubuntu Linux (64-bit) / 실행 중 Ubuntu 22.04.4 LTS", table)
        self.assertIn("| CPU 예약/제한 | 예약 2000 MHz |", table)
        self.assertIn("| 메모리 예약/제한 | 제한 16384 MB |", table)
        self.assertIn("| 스냅샷 | 2개 · 디스크 통합 필요 |", table)
        self.assertIn("| 폴더 | ai-apps |", table)
        self.assertNotIn("Resources", table)                      # the hidden root pool
        self.assertIn("12416 (12.4.0)", table)

    def test_unset_reservations_and_limits_are_not_rows(self):
        table = page(vm_detail.extract(props([disk(2000, 40, thin=True)])))["data"]["table"]
        self.assertNotIn("예약/제한", table)

    def test_tools_version_numbers(self):
        self.assertEqual(vm_detail.tools_version_text("12352"), "12352 (12.2.0)")
        self.assertEqual(vm_detail.tools_version_text("11365"), "11365 (11.3.5)")
        # The unmanaged marker is not a version; 0 is "not installed", which
        # the status already says (QA on #42: "미설치 · 0").
        self.assertEqual(vm_detail.tools_version_text("2147483647"), "게스트 OS 관리(guest managed)")
        self.assertEqual(vm_detail.tools_version_text(""), "")
        self.assertEqual(vm_detail.tools_version_text("0"), "")
        d = vm_detail.extract(props([disk(2000, 40, thin=True)], **{
            "guest.toolsRunningStatus": "guestToolsNotRunning",
            "guest.toolsVersionStatus2": "guestToolsNotInstalled", "guest.toolsVersion": "0"}))
        self.assertIn("| VMware Tools | 실행 안 함 · 미설치 |", page(d)["data"]["table"])


KB_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "..", "kb", "vcenter")


def with_kb(cap=2800):
    """The demo service with the repository's vCenter KB loaded, as on 159.
    demo_dryrun.build() has no KB, and the KB gate is what took "이 VM 사양"."""
    from vcenter_mcp.config import Config
    from vcenter_mcp.spec_index import ApiIndex
    from vcenter_mcp.tools import ToolService
    demo_dryrun.build(cap)
    index = ApiIndex()
    index.add_spec(demo_dryrun.SPEC, "vcenter")
    cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=cap,
                 enable_vim=True, lean_tools=True, turn_memory="global",
                 kb_source=KB_DIR, kb_response_chars=2400, kb_translate="all")
    svc = ToolService(cfg, index, demo_dryrun.Rest())
    svc.vim = demo_dryrun.Vim()
    return svc


@unittest.skipUnless(os.path.isdir(KB_DIR), "repository KB not present")
class TestQaOn42WithTheKbLoaded(unittest.TestCase):
    """QA on #42 (2026-10-21), every finding with the KB on as 159 runs."""

    def setUp(self):
        self.svc = with_kb()

    def page_of(self, q, **kw):
        out = ask(self.svc, q, **kw)
        table = str((out.get("data") or {}).get("table", "")) if isinstance(out.get("data"), dict) else ""
        return (out.get("resolved_name") if table.startswith("| 항목 | 값 |") else False), out

    def test_high1_a_pointer_after_the_page_is_the_page_not_a_document(self):
        for q in ("이 VM 사양", "이 VM 스펙", "그 VM 사양"):
            ask(self.svc, "bvx-testvm01 상세 사양")
            who, out = self.page_of(q)
            self.assertEqual(who, "bvx-testvm01", (q, out.get("headline")))
            self.assertIn("직전에 다룬 bvx-testvm01", out["assumed"])

    def test_med2_vmx_version_right_after_the_page_is_that_vm(self):
        ask(self.svc, "bvx-testvm01 상세 사양")
        who, out = self.page_of("VMX 버전은?")
        self.assertEqual(who, "bvx-testvm01", out.get("headline"))
        self.assertIn("vmx-21", out["headline"])
        self.assertIn("bvx-testvm01", out["assumed"])
        # Not after something else: then it is the fleet list, as before.
        ask(self.svc, "VM 목록 보여줘")
        out = ask(self.svc, "VMX 버전은?")
        self.assertIn("188대", out["headline"])

    def test_med3_sub_topics_keep_their_own_routes(self):
        for q in ("ks-llmtest4win vGPU 상세", "ks-llmtest4win GPU 사양", "bvx-testvm01 스냅샷 자세히 보여줘",
                  "bvx-testvm01 스냅샷 상세 정보", "bvx-testvm01 스냅샷 상세", "bvx-testvm01 게스트 OS 상세",
                  "bvx-testvm01 HA 설정 상세", "bvx-testvm01 권한 상세", "bvx-testvm01 부팅 옵션 상세",
                  "bvx-testvm01 vMotion 정보 전부", "bvx-testvm01 CPU 예약 상세"):
            who, out = self.page_of(q)
            self.assertFalse(who, (q, out.get("headline")))
        out = ask(self.svc, "ks-llmtest4win vGPU 상세", name="ks-llmtest4win")
        self.assertIn("grid_a100-40c", str(out.get("data")))
        out = ask(self.svc, "bvx-testvm01 스냅샷 상세", name="bvx-testvm01")
        self.assertIn("스냅샷", out["headline"])

    def test_med3_a_gpu_vm_page_shows_its_gpus(self):
        who, out = self.page_of("ks-llmtest4win 상세 사양")
        self.assertEqual(who, "ks-llmtest4win")
        self.assertIn("| GPU/PCI | vGPU grid_a100-40c, vGPU grid_a100-40c |", out["data"]["table"])
        self.assertIn("ks-llmtest4win 의 vGPU 프로파일은?", out.get("next") or [])

    def test_med4_requirements_state_questions_and_all_info(self):
        for q in ("bvx-testvm01 권장 사양", "bvx-testvm01 최소 사양", "bvx-testvm01 사양 요구사항"):
            self.assertFalse(self.page_of(q)[0], q)
        for q in ("bvx-testvm01 사양이 어떻게 돼?", "bvx-testvm01 사양이 어떻게 되나요", "bvx-testvm01 모든 정보 알려줘",
                  "bvx-testvm01 전체 정보 보여줘", "bvx-testvm01 에 대한 모든 정보"):
            self.assertEqual(self.page_of(q)[0], "bvx-testvm01", q)

    def test_med5_a_named_turn_in_between_ends_the_page_follow_up(self):
        ask(self.svc, "bvx-testvm01 상세 사양")
        ask(self.svc, "ks-llmtest4win 의 vGPU 프로파일은?")
        who, out = self.page_of("더 자세한 사양 보여줘")
        self.assertNotEqual(who, "bvx-testvm01", out.get("headline"))
        # "이 VM" is the VM named last, which the vGPU answer did not remember.
        ask(self.svc, "bvx-testvm01 상세 사양")
        ask(self.svc, "ks-llmtest4win 의 vGPU 프로파일은?")
        self.assertEqual(self.page_of("이 VM 사양")[0], "ks-llmtest4win")

    def test_med5_a_vsan_question_after_the_page_is_not_the_page(self):
        ask(self.svc, "bvx-testvm01 상세 사양")
        self.assertFalse(self.page_of("vSAN 디스크 type 까지 보여줘")[0])

    def test_low_continuing_with_chuga_ro(self):
        ask(self.svc, "bvx-testvm01 상세 사양")
        self.assertEqual(self.page_of("추가로 디스크 type 도 보여줘")[0], "bvx-testvm01")

    def test_low_english_without_the_name_argument(self):
        for q in ("show bvx-testvm01 specs", "bvx-testvm01 details", "bvx-testvm01 spec"):
            self.assertEqual(self.page_of(q)[0], "bvx-testvm01", q)

    def test_low_another_kinds_name_is_said_to_be_that_kind(self):
        out = ask(self.svc, "rainbow-sr01-ds-01 정보")
        self.assertIn("VM 이 아니라 데이터스토어", out["headline"])
        out = ask(self.svc, "pg-vlan-101 상세 정보")
        self.assertIn("VM 이 아니라 네트워크", out["headline"])
        # A name that is nothing at all is left to the KB gate, as on main.
        who, out = self.page_of("no-such-vm01 상세 사양")
        self.assertFalse(who)
        self.assertNotIn("VM 이 아니라", str(out.get("headline")))


@unittest.skipUnless(os.path.isdir(KB_DIR), "repository KB not present")
class TestQa2On42WithTheKbLoaded(unittest.TestCase):
    """Re-QA on #42 (87240ef): sequences in one conversation, KB on."""

    def setUp(self):
        self.svc = with_kb()

    def page_of(self, q, **kw):
        out = ask(self.svc, q, **kw)
        data = out.get("data")
        table = str(data.get("table", "")) if isinstance(data, dict) else ""
        return (out.get("resolved_name") if table.startswith("| 항목 | 값 |") else False), out

    def test_high_bare_specs_of_something_else_after_the_page_are_documents(self):
        for q in ("NSX Edge 사양", "NSX Edge 노드 사양 알려줘", "NSX Manager 사양", "vCenter 사양",
                  "H100 사양", "SR650 사양 알려줘", "7050SX2-72Q 사양", "Supervisor 사양",
                  "VCF 9.1 관리 도메인 사양", "NSX Edge 사양까지 포함해서", "더 자세한 사양 보여줘"):
            ask(self.svc, "bvx-testvm01 상세 사양")
            who, out = self.page_of(q)
            self.assertFalse(who, (q, out.get("headline")))

    def test_narrow_attributes_still_continue_the_page(self):
        for q in ("VMX 버전은?", "더 자세한 사양 보여줘 VM tools 버전까지 포함해서",
                  "가상 머신 디스크 파일의 type 도 포함해서", "메모리는?", "NIC 까지 포함해서"):
            ask(self.svc, "bvx-testvm01 상세 사양")
            self.assertEqual(self.page_of(q)[0], "bvx-testvm01", q)

    def test_a_fleet_list_after_the_page_is_the_fleet_list(self):
        ask(self.svc, "bvx-testvm01 상세 사양")
        out = ask(self.svc, "하드웨어 버전 목록 보여줘")
        self.assertIn("188대", out["headline"])
        self.assertNotIn("assumed", out)
        # ...while the VM's own disk list still follows it.
        ask(self.svc, "bvx-testvm01 상세 사양")
        out = ask(self.svc, "디스크 목록 보여줘")
        self.assertEqual(out.get("resolved_name"), "bvx-testvm01")

    def test_disk_type_of_the_remembered_vm_always_has_the_provisioning(self):
        # After a cluster list the remembered VM's page; after a VM list the
        # page is not continued (QA3), and the disk list main's carry-forward
        # gives now carries provisioning from the SDK. Either way: thin.
        for between, q in (("클러스터 목록", "디스크 type 도 포함해서"),
                           ("클러스터 목록", "추가로 디스크 type 도 보여줘"),
                           ("VM 목록", "디스크 type 도 포함해서")):
            ask(self.svc, "bvx-testvm01 상세 사양")
            ask(self.svc, between)
            out = ask(self.svc, q)
            self.assertEqual(out.get("resolved_name"), "bvx-testvm01", (between, q, out.get("headline")))
            self.assertIn("thin", str(out.get("data")), (between, q))

    def test_the_disk_list_carries_provisioning(self):
        out = ask(self.svc, "bvx-testvm01 디스크 목록 보여줘")
        self.assertEqual(out["data"][0]["provisioning"], "thin")


@unittest.skipUnless(os.path.isdir(KB_DIR), "repository KB not present")
class TestQa3On42WithTheKbLoaded(unittest.TestCase):
    """QA3 on #42 (7b6ae50), sequences with the KB on."""

    def setUp(self):
        self.svc = with_kb()

    def after_page(self, q):
        ask(self.svc, "bvx-testvm01 상세 사양")
        return ask(self.svc, q)

    def test_faults_after_the_page_go_where_they_went(self):
        out = self.after_page("메모리 알림")
        self.assertEqual(out.get("other_tool"), "ops_query", out)
        out = self.after_page("IP 충돌 원인")
        self.assertNotIn("resolved_name", out)
        self.assertIn("KB", out.get("headline", ""))

    def test_which_vms_questions_are_fleet_questions(self):
        for q in ("thin 프로비저닝 VM", "thin 디스크 쓰는 VM 있어?"):
            out = self.after_page(q)
            self.assertNotEqual(out.get("resolved_name"), "bvx-testvm01", (q, out.get("headline")))
        ask(self.svc, "bvx-testvm01 상세 사양")
        ask(self.svc, "VM 목록")
        out = ask(self.svc, "VM 디스크 type 보여줘")
        self.assertNotEqual(out.get("resolved_name"), "bvx-testvm01", out.get("headline"))

    def test_narrow_questions_and_more_info_continue(self):
        for q in ("메모리 몇 GB야?", "tools 버전은?", "상세 정보 알려줘"):
            out = self.after_page(q)
            self.assertEqual(out.get("resolved_name"), "bvx-testvm01", q)
            self.assertTrue(str(out["data"]["table"]).startswith("| 항목 | 값 |"), q)


class TestQa3DiskListFits(unittest.TestCase):
    """A 60-disk VM's "<vm> 디스크 목록 보여줘" went out at 10,420 characters
    on a 1,000 cap; the folded page offers that question (QA3 on #42)."""

    def sixty(self, svc):
        real = svc.vim.collect_vm_detail

        async def many(name):
            d = await real(name)
            d["disks"] = [dict(d["disks"][0], label=f"Hard disk {i + 1}") for i in range(60)]
            return d
        svc.vim.collect_vm_detail = many

    def test_the_sdk_list_is_cut_and_says_so(self):
        for cap in (1000, 2800):
            svc = demo_dryrun.build(cap=cap)
            self.sixty(svc)
            out = ask(svc, "bvx-testvm01 디스크 목록 보여줘")
            self.assertLessEqual(wire_len(out), cap, cap)
            self.assertRegex(out["headline"], r"디스크 60개 중 \d+개를 표시합니다")
            self.assertEqual(out["used"], {"source": "vsphere-sdk"})
            self.assertEqual(out["data"][0]["provisioning"], "thin")

    def test_the_rest_list_is_cut_the_same_way(self):
        svc = demo_dryrun.build(cap=1000)
        svc.vim.collect_vm_detail = None                 # no SDK disk read: REST
        detail = demo_dryrun.vm_detail

        def sixty_disks(v):
            body = detail(v)
            body["disks"] = [{"key": str(2000 + i), "value": dict(body["disks"][0]["value"],
                                                                 label=f"Hard disk {i + 1}")}
                             for i in range(60)]
            return body
        demo_dryrun.vm_detail = sixty_disks
        try:
            out = ask(svc, "bvx-testvm01 디스크 목록 보여줘")
        finally:
            demo_dryrun.vm_detail = detail
        self.assertLessEqual(wire_len(out), 1000)
        self.assertRegex(out["headline"], r"디스크 60개 중 \d+개를 표시합니다")


@unittest.skipUnless(os.path.isdir(KB_DIR), "repository KB not present")
class TestReviewByAOn42(unittest.TestCase):
    """A's review of #42 @ b1a1193, with the KB on."""

    def setUp(self):
        self.svc = with_kb()

    def is_page(self, out):
        data = out.get("data")
        return isinstance(data, dict) and str(data.get("table", "")).startswith("| 항목 | 값 |")

    def test_metric_and_upgrade_questions_are_not_the_page(self):
        for q in ("bvx-testvm01 CPU ready 상세", "bvx-testvm01 IOPS 상세", "bvx-testvm01 디스크 지연 상세",
                  "bvx-testvm01 latency details", "bvx-testvm01 스왑 상세", "bvx-testvm01 메모리 balloon 상세",
                  "bvx-testvm01 하드웨어 버전 업그레이드 해야 해?", "bvx-testvm01 디스크 thin 으로 바꿀 수 있어?",
                  "bvx-testvm01 사양 업그레이드 가능해?", "bvx-testvm01 처리량 상세"):
            for kw in ({}, {"name": "bvx-testvm01"}):
                out = ask(self.svc, q, **kw)
                self.assertFalse(self.is_page(out), (q, kw, out.get("headline")))

    def test_this_vm_after_a_non_vm_name_is_the_remembered_vm(self):
        ask(self.svc, "bvx-testvm01 상세 사양")
        ask(self.svc, "데이터스토어 rainbow-sr01-ds-01 용량 보여줘")
        out = ask(self.svc, "이 VM 사양")
        self.assertTrue(self.is_page(out), out.get("headline"))
        self.assertEqual(out["resolved_name"], "bvx-testvm01")


class TestReviewByALows(unittest.TestCase):
    def test_the_same_name_list_is_two_and_a_count(self):
        svc = demo_dryrun.build(cap=1000)
        real = svc.vim.collect_vm_detail

        async def ten(name):
            d = await real(name)
            d.update(found=10, same_name=[f"vm-{i} (폴더 f{i}, 호스트 esx0{i % 4 + 8})" for i in range(10)])
            return d
        svc.vim.collect_vm_detail = ten
        out = ask(svc, "bvx-testvm01 상세 사양")
        self.assertIn("vm-0 (폴더 f0, 호스트 esx08); vm-1 (폴더 f1, 호스트 esx09) 외 8대", out["headline"])
        self.assertNotIn("vm-2 (", out["headline"])
        self.assertLessEqual(wire_len(out), 1000)
        self.assertIn("| 디스크 |", out["data"]["table"])

    def test_the_disk_list_does_not_mix_two_vms_of_one_name(self):
        svc = demo_dryrun.build(cap=2800)
        real = svc.vim.collect_vm_detail

        async def other(name):
            d = await real(name)
            d.update(_moid="vm-9999")                          # the SDK found the other one
            return d
        svc.vim.collect_vm_detail = other
        out = ask(svc, "bvx-testvm01 디스크 목록 보여줘")
        self.assertEqual(out["used"], {"op_id": "get_api_vcenter_vm"}, out)   # REST's own VM
        self.assertNotIn("provisioning", out["data"][0])

    def test_an_exact_case_match_is_read_first(self):
        from vcenter_mcp import vim_client
        saved = vim_client.vim
        spec = lambda **kw: NS(**kw)                            # noqa: E731
        vim_client.vim = NS(VirtualMachine="VirtualMachine", view=NS(ContainerView="ContainerView"),
                            PropertyCollector=NS(TraversalSpec=spec, ObjectSpec=spec, PropertySpec=spec,
                                                 FilterSpec=spec, RetrieveOptions=spec))
        try:
            vms = [NS(_moId="vm-1", parent=NS(name="a"), runtime=NS(host=NS(name="esx08"))),
                   NS(_moId="vm-2", parent=NS(name="b"), runtime=NS(host=NS(name="esx09")))]

            def retrieve(specSet, options):
                if specSet[0].propSet[0].pathSet == ["name"]:
                    return NS(token=None, objects=[NS(obj=vms[0], propSet=[NS(name="name", val="KS-Translate")]),
                                                   NS(obj=vms[1], propSet=[NS(name="name", val="ks-translate")])])
                return NS(objects=[NS(obj=specSet[0].objectSet[0].obj, propSet=[
                    NS(name=k, val=v) for k, v in props([disk(2000, 40, thin=True)]).items()])])
            content = NS(rootFolder="root", viewManager=NS(CreateContainerView=lambda *a: NS(Destroy=lambda: None)),
                         propertyCollector=NS(RetrievePropertiesEx=retrieve))
            d = vim_client.VimClient(NS())._vm_detail_blocking(NS(RetrieveContent=lambda: content), "ks-translate")
        finally:
            vim_client.vim = saved
        self.assertEqual((d["_moid"], d["found"]), ("vm-2", 2))
        self.assertEqual(d["same_name"][0], "vm-2 (폴더 b, 호스트 esx09)")


class TestQaOn42Values(unittest.TestCase):
    def test_at_1000_the_first_disk_row_outlasts_optional_rows(self):
        nic = VirtualVmxnet3(key=4000, macAddress="00:50:56:aa:00:01", deviceInfo=NS(label="Network adapter 1"),
                             connectable=NS(connected=True), backing=NS(port=NS(portgroupKey="dvportgroup-21")))
        cd = type("VirtualCdrom", (NS,), {})(key=3000, connectable=NS(connected=True))
        d = vm_detail.extract(props(
            [disk(2000, 100, thin=True, label="Hard disk 1 (system volume for the translation service)"),
             disk(2001, 200, thin=False, eager=True, store="ks-vsan-ds01-very-long-datastore-name"), nic, cd],
            **{"config.template": True, "config.cpuHotAddEnabled": True, "config.memoryHotAddEnabled": True,
               "guest.guestFullName": "Ubuntu 22.04.4 LTS (Jammy Jellyfish) 64-bit",
               "config.cpuAllocation": NS(reservation=4000, limit=8000),
               "config.memoryAllocation": NS(reservation=16384, limit=32768)}))
        for cap in (890, 700):
            out = page(d, cap)
            self.assertLessEqual(wire_len(out), cap)
            self.assertIn("| Hard disk 1 (system volume for the translation service) | 100 | thin", out["data"]["table"])

    def test_vsan_provisioning_says_the_policy_decides(self):
        vsan = disk(2000, 40, thin=False, eager=True, store="ks-vsan-ds01")
        vsan.backing.datastore.summary = NS(type="vsan")
        table = page(vm_detail.extract(props([vsan])))["data"]["table"]
        self.assertIn("thick eager zeroed", table)
        self.assertIn("※ vSAN: 프로비저닝은 디스크 플래그이고, 실제 공간 예약은 스토리지 정책(OSR) 기준", table)
        vmfs = disk(2000, 40, thin=True, store="ds-vmfs01")
        vmfs.backing.datastore.summary = NS(type="VMFS")
        self.assertNotIn("※ vSAN", page(vm_detail.extract(props([vmfs])))["data"]["table"])

    def test_snapshot_deltas_and_linked_clones_read_the_base_disk(self):
        """A's review of #42: with a snapshot the current backing is the delta;
        reading it called a thick lazy disk "thick lazy zeroed · linked clone"."""
        SeSparse = type("VirtualDiskSeSparseBackingInfo", (NS,), {})

        def on_delta(base_disk, levels=1):
            backing = base_disk.backing
            for i in range(levels):
                backing = SeSparse(fileName=f"[ds1] vm/vm-00000{i + 1}.vmdk", diskMode="persistent",
                                   parent=backing)
            base_disk.backing = backing
            return base_disk
        tree = NS(rootSnapshotList=[NS(childSnapshotList=[NS(childSnapshotList=[])])])
        d = vm_detail.extract(props([on_delta(disk(2000, 40, thin=False)),               # thick lazy
                                     on_delta(disk(2001, 40, thin=False, eager=True), 2),
                                     on_delta(disk(2002, 40, thin=True)),
                                     disk(2003, 40, thin=True)],                          # added later
                                    snapshot=tree))
        self.assertEqual([x["provisioning"] for x in d["disks"]],
                         ["thick lazy zeroed · 스냅샷 델타 위", "thick eager zeroed · 스냅샷 델타 위",
                          "thin · 스냅샷 델타 위", "thin"])
        # No snapshot and a parent: only then a linked clone.
        clone = disk(2001, 40, thin=True)
        clone.backing = SeSparse(fileName="[ds1] vm/vm.vmdk", diskMode="persistent", parent=clone.backing)
        d = vm_detail.extract(props([clone]))
        self.assertEqual(d["disks"][0]["provisioning"], "thin · linked clone")
        # A base that is SE sparse itself.
        se = VirtualDisk(key=2000, controllerKey=1000, capacityInBytes=1024 ** 3,
                         deviceInfo=NS(label="Hard disk 1"),
                         backing=SeSparse(fileName="[ds1] vm/vm.vmdk", diskMode="persistent"))
        self.assertEqual(vm_detail.extract(props([se]))["disks"][0]["provisioning"], "thin (SE sparse)")

    def test_the_demo_vm_with_a_snapshot_shows_its_base_disk(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "bvx-testvm00 상세 사양")                 # i=0 has a snapshot
        self.assertIn("| thin · 스냅샷 델타 위 |", out["data"]["table"])
        self.assertIn("| 스냅샷 | 1개 |", out["data"]["table"])

    def test_template_hot_add_and_cdrom_rows(self):
        cd = type("VirtualCdrom", (NS,), {})(key=3000, connectable=NS(connected=False))
        d = vm_detail.extract(props([disk(2000, 40, thin=True), cd], **{
            "config.template": True, "config.cpuHotAddEnabled": True, "config.memoryHotAddEnabled": False}))
        table = page(d)["data"]["table"]
        self.assertIn("| 템플릿 | 예", table)
        self.assertIn("| 핫 애드 | CPU |", table)
        self.assertIn("| CD/DVD | 1개 (연결 0) |", table)
        plain = page(vm_detail.extract(props([disk(2000, 40, thin=True)])))["data"]["table"]
        self.assertNotIn("템플릿", plain)
        self.assertNotIn("핫 애드", plain)

    def test_same_name_vms_are_each_located(self):
        svc = demo_dryrun.build(cap=2800)
        real = svc.vim.collect_vm_detail

        async def twice(name):
            d = await real(name)
            d.update(found=2, same_name=["vm-1001 (폴더 a, 호스트 esx09.rainbow.lab)",
                                         "vm-9 (폴더 b, 호스트 esx10.rainbow.lab)"])
            return d
        svc.vim.collect_vm_detail = twice
        out = ask(svc, "bvx-testvm01 상세 사양")
        self.assertIn("같은 이름의 VM 이 2대입니다 (vm-1001 (폴더 a, 호스트 esx09.rainbow.lab); vm-9", out["headline"])
        self.assertIn("그중 vm-1001 을 보여 줍니다", out["headline"])

    def test_a_folded_disk_table_offers_the_disk_list(self):
        svc = demo_dryrun.build(cap=1000)
        real = svc.vim.collect_vm_detail

        async def many(name):
            d = await real(name)
            d["disks"] = d["disks"] * 12
            return d
        svc.vim.collect_vm_detail = many
        out = ask(svc, "bvx-testvm01 상세 사양")
        self.assertLessEqual(wire_len(out), 1000)
        self.assertIn("bvx-testvm01 디스크 목록 보여줘", out.get("next") or [], out.get("folded"))


class TestTheSdkReadIsTwoPropertyCalls(unittest.TestCase):
    """VimClient._vm_detail_blocking against a fake PropertyCollector: names
    of every VM first, then DETAIL_PROPS of the one that matched only."""

    def setUp(self):
        from vcenter_mcp import vim_client
        self.vim_client = vim_client
        self._vim = vim_client.vim
        spec = lambda **kw: NS(**kw)                            # noqa: E731
        vim_client.vim = NS(
            VirtualMachine="VirtualMachine", view=NS(ContainerView="ContainerView"),
            PropertyCollector=NS(TraversalSpec=spec, ObjectSpec=spec, PropertySpec=spec,
                                 FilterSpec=spec, RetrieveOptions=spec))

    def tearDown(self):
        self.vim_client.vim = self._vim

    def test_one_vm_is_read_by_exact_name(self):
        vms = [NS(_moId="vm-1"), NS(_moId="vm-2")]
        calls = []

        def retrieve(specSet, options):
            paths = specSet[0].propSet[0].pathSet
            calls.append(paths)
            if paths == ["name"]:
                return NS(token=None, objects=[
                    NS(obj=vms[0], propSet=[NS(name="name", val="ks-translate-old")]),
                    NS(obj=vms[1], propSet=[NS(name="name", val="KS-Translate")])])
            self.assertIs(specSet[0].objectSet[0].obj, vms[1])
            return NS(objects=[NS(obj=vms[1], propSet=[NS(name=k, val=v) for k, v in
                                                        props([disk(2000, 40, thin=True)]).items()])])
        view = NS(Destroy=lambda: None)
        content = NS(rootFolder="root", viewManager=NS(CreateContainerView=lambda *a: view),
                     propertyCollector=NS(RetrievePropertiesEx=retrieve))
        si = NS(RetrieveContent=lambda: content)
        client = self.vim_client.VimClient(NS())
        d = client._vm_detail_blocking(si, "ks-translate")
        self.assertEqual((d["found"], d["_moid"], d["disks"][0]["provisioning"]), (1, "vm-2", "thin"))
        self.assertEqual(calls, [["name"], vm_detail.DETAIL_PROPS])
        self.assertEqual(client._vm_detail_blocking(si, "nope"), {"found": 0})


class TestFitsTheCap(unittest.TestCase):
    def test_many_disks_fold_under_the_cap_and_say_so(self):
        disks = [disk(2000 + i, 10 * (i + 1), thin=bool(i % 2)) for i in range(12)]
        d = vm_detail.extract(props(disks))
        for cap in (2800, 1000):
            out = page(d, cap)
            self.assertLessEqual(wire_len(out), cap, cap)
            self.assertIn("| 디스크 | 12개, 합계 780 GiB |", out["data"]["table"])
            if cap == 1000:
                self.assertRegex(out["data"]["table"], r"\| 외 \d+개 \|")
                self.assertRegex(out["folded"], r"디스크 12개 중 \d+개만 표시")
                self.assertIn("| 프로비저닝 |", out["data"]["table"])   # the last column to go

    def test_the_service_answer_fits_a_1000_character_cap(self):
        svc = demo_dryrun.build(cap=1000)
        out = ask(svc, "bvx-testvm01 상세 사양")
        self.assertLessEqual(wire_len(out), 1000)
        self.assertIn("| thin |", out["data"]["table"])

    def test_nothing_folded_says_nothing(self):
        out = page(vm_detail.extract(props([disk(2000, 40, thin=True)])))
        self.assertNotIn("folded", out)


if __name__ == "__main__":
    unittest.main()
