"""Who is using a datastore's space (admin, 2026-10-26).

"왜 공간이 부족해?" right after the datastore list, "sc-nfs01-ds 에서 가장 공간을
많이 차지하는 VM은?", "뭐가 공간을 먹고 있어?": until then these were no_match,
or the whole REST VM list. Now the VMs using the most space ON THAT datastore
(VirtualMachine.storage.perDatastoreUsage), largest first, under a line with
the datastore's own capacity, used and free space.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_datastore_space_users
"""
from __future__ import annotations

import time
import asyncio
import copy
import os
import sys
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

import demo_dryrun as D                                     # noqa: E402
from vcenter_mcp.tools import asks_datastore_space_users, wire_len   # noqa: E402
from vcenter_mcp.turn_memory import name_in_sentence  # noqa: E402

GIB = D.GIB


def inventory():
    """Two more datastores: sc-nfs01-ds holding every 4th VM, and an empty one.
    Every VM also keeps a 2 GiB share on rainbow-sr00-ds-00 (its swap, say),
    so per-datastore figures differ from the VM's whole committed space."""
    stores = copy.deepcopy(D.STORES)
    stores.append({"moid": "datastore-90", "name": "sc-nfs01-ds", "type": "NFS",
                   "capacity": 20000 * GIB, "free": 3000 * GIB})
    stores.append({"moid": "datastore-91", "name": "esx12-datastore1", "type": "VMFS",
                   "capacity": 500 * GIB, "free": 100 * GIB})
    vms = copy.deepcopy(D.VMS)
    for k, v in enumerate(vms):
        if k % 4 == 1:
            v["ds"] = "datastore-90"
    return stores, vms


def with_per_datastore(vms):
    orig = D.Vim.collect

    async def collect(self, kind, properties):
        rows = await orig(self, kind, properties)
        if kind != "VirtualMachine" or "storage.perDatastoreUsage" not in properties:
            return rows
        by_name = {v["name"]: v for v in vms}
        for r in rows:
            v = by_name[r["name"]]
            use = [types.SimpleNamespace(datastore=D.Ref(v["ds"]), committed=v["committed"],
                                         uncommitted=v["uncommitted"])]
            if v["ds"] != "datastore-0":
                use.append(types.SimpleNamespace(datastore=D.Ref("datastore-0"),
                                                 committed=2 * GIB, uncommitted=0))
            r["storage.perDatastoreUsage"] = use
        return rows
    return collect


def names(out):
    table = (out.get("data") or {}).get("table") or "" if isinstance(out.get("data"), dict) else ""
    return [line.split("|")[1].strip() for line in table.splitlines()[2:]]


class SpaceUsers(unittest.TestCase):

    def setUp(self):
        self.stores, self.vms = inventory()
        for target, value in (("STORES", self.stores), ("VMS", self.vms)):
            p = mock.patch.object(D, target, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(D.Vim, "collect", with_per_datastore(self.vms))
        p.start()
        self.addCleanup(p.stop)

    def ask(self, sentence, cap=2800, svc=None):
        svc = svc or D.build(cap)
        return D.slim_result(asyncio.run(svc.query(request=sentence, limit=15)))

    def on(self, moid):
        return [v for v in self.vms if v["ds"] == moid]

    def test_the_wordings(self):
        for yes in ("왜 공간이 부족해?", "공간을 제일 많이 차지하고 있는 게 누군데?",
                    "sc-nfs01-ds 에서 가장 공간을 많이 차지하는 VM은?", "뭐가 공간을 먹고 있어?",
                    "sc-nfs01-ds 왜 가득 찼어", "공간 제일 많이 쓰는 VM top 5",
                    "데이터스토어 공간 누가 쓰고 있어",
                    # Rehearsal 2026-10-30: the same question as 왜 부족해, answered by a usage trend.
                    "esx10-datastore-bay9 데이터스토어 사용률이 높은 이유가 뭐야?", "sc-nfs01-ds 왜 이렇게 많이 썼어?",
                    # 159 11-02: the VMs on the datastore and their usage went to Operations' fleet-wide metric.
                    "sc-nfs01-ds에 연결된 VM들의 디스크 사용량과 스냅샷 현황을 알려줘.",
                    "sc-nfs01-ds 에 있는 VM 디스크 사용량", "sc-nfs01-ds 에 올라간 VM 별 사용 공간",
                    # 159 11-10 (#416): the reason said without "왜" went to the logs of the host.
                    "esx09-datastore-bay8 데이터스토어 용량이 부족한 이유는?", "esx09-datastore-bay8 데이터스토어 용량 부족 원인",
                    "sc-nfs01-ds 용량이 부족한 이유는?", "rainbow-sr00-ds-00 공간이 모자란 이유", "esx09-datastore-bay8 가득 찬 이유가 뭐야?",
                    "esx12-datastore1 꽉 찬 이유"):
            self.assertTrue(asks_datastore_space_users(yes), yes)
        for no in ("용량 부족 해결 방법", "데이터스토어 공간 부족 원인 로그",
                   "There is no more space for virtual disk 오류 해결 방법",
                   "실사용 용량이 가장 큰 VM 5개는?", "데이터스토어 목록이랑 용량 보여줘",
                   "esx08 유지보수 모드로 넣으면 데이터 이동량은?", "CPU 사용량이 가장 높은 호스트",
                   "VM 디스크 사용량 추이", "esx09 에 있는 VM 디스크 사용량",      # no datastore: not this answer
                   # the reason for a shortage, but of a VM, a host or a disk, or asked of the logs, alarms or a fix (#416)
                   "VM 용량이 부족한 이유는?", "esx09 호스트 메모리 용량이 부족한 이유는?", "클러스터 용량이 부족한 이유",
                   "디스크 용량이 부족한 이유", "esx09-datastore-bay8 용량 부족 알람 원인", "esx10 데이터스토어 공간 부족 알림 원인",
                   # no datastore name: the cause question Operations keeps (#416 leaves it alone)
                   "데이터스토어 용량 부족 원인", "데이터스토어 공간이 부족한 이유 알려줘", "datastore 꽉 찬 이유",
                   "esx09-datastore-bay8 데이터스토어 용량 부족 해결 방법", "esx09-datastore-bay8 용량 부족 로그 보여줘"):
            self.assertFalse(asks_datastore_space_users(no), no)

    def test_a_kind_word_names_the_only_datastore_of_that_kind(self):
        # 159 11-02 13:50: "vsan 데이터스토어에 연결된 VM들의 디스크 사용량" asked back which datastore
        # although the fleet has one NFS datastore -- here sc-nfs01-ds is the only NFS one.
        out = self.ask("nfs 데이터스토어에 연결된 VM들의 디스크 사용량과 스냅샷 현황을 알려줘")
        self.assertIn("sc-nfs01-ds: 전체 20000 GB", out["headline"])
        self.assertIn("nfs 데이터스토어가 sc-nfs01-ds 하나라 그 기준입니다", out["headline"])
        # The kind word beats the remembered datastore (159 11-02 14:23: vsan answered as sc-nfs01-ds).
        self.ask("sc-nfs01-ds 사용률이 높은 이유")
        out = self.ask("nfs 데이터스토어에 연결된 VM들의 디스크 사용량")
        self.assertIn("sc-nfs01-ds: 전체", out["headline"])
        self.ask("esx12-datastore1 사용률이 높은 이유")
        out = self.ask("nfs 데이터스토어에 연결된 VM들의 디스크 사용량")
        self.assertIn("sc-nfs01-ds: 전체", out["headline"])
        # Several of a kind: the names to choose from, no guess.
        out = self.ask("vmfs 데이터스토어에 있는 VM 디스크 사용량")
        self.assertIn("VMFS 데이터스토어가", out["headline"].replace("vmfs", "VMFS"))
        self.assertIn("esx12-datastore1", out["headline"])
        self.assertEqual(out["data"], [])

    def test_a_named_datastore_ranks_vms_by_their_space_on_it(self):
        out = self.ask("sc-nfs01-ds 에서 가장 공간을 많이 차지하는 VM은?")
        mine = sorted(self.on("datastore-90"), key=lambda v: -v["committed"])
        self.assertEqual(names(out), [v["name"] for v in mine[:10]])
        self.assertIn("sc-nfs01-ds: 전체 20000 GB 중 17000 GB 사용(85.0%), 남은 3000 GB.", out["headline"])
        self.assertIn("이 데이터스토어에서 쓰는 공간 기준", out["headline"])
        self.assertEqual(out["data"]["columns"], ["vm", "used_GB", "provisioned_GB", "power_state"])
        # The chips lead on: the biggest VM, then the datastore itself (rehearsal 10-30).
        self.assertEqual(out["next"][:2], [f"{mine[0]['name']} VM 상세 사양 보여줘", f"{mine[0]['name']} VM 토폴로지 보여줘"])
        self.assertIn("sc-nfs01-ds 에 있는 VM 목록 보여줘", out["next"])
        why = self.ask("sc-nfs01-ds 데이터스토어 사용률이 높은 이유가 뭐야?")
        self.assertEqual(names(why), names(out))

    def test_a_vm_the_chip_sentence_cannot_name_gets_no_vm_chips(self):
        # "[260905] esx09a-esx-06a VM 상세 사양 보여줘" is read as "esx09a-esx-06a" -- a host -- so that chip would fail;
        # the datastore chips stay.
        mine = sorted(self.on("datastore-90"), key=lambda v: -v["committed"])
        mine[0]["name"] = "[260905] esx09a-esx-06a"
        out = self.ask("sc-nfs01-ds 에서 가장 공간을 많이 차지하는 VM은?")
        self.assertEqual(out["next"], ["sc-nfs01-ds 에 있는 VM 목록 보여줘", "sc-nfs01-ds 사용률 추이 보여줘"])

    def test_the_reason_said_without_why_answers_like_why(self):
        # #416: "용량이 부족한 이유는?" has no 왜 and no "high" adjective; it answered with the host's logs.
        why = self.ask("sc-nfs01-ds 데이터스토어 용량이 부족한 이유는?")
        self.assertEqual(names(why), names(self.ask("sc-nfs01-ds 왜 가득 찼어")))
        self.assertIn("이 데이터스토어에서 쓰는 공간 기준", why["headline"])

    def test_the_figure_is_the_share_on_that_datastore_not_the_vm_total(self):
        # On rainbow-sr00-ds-00 every VM from elsewhere holds 2 GiB.
        out = self.ask("rainbow-sr00-ds-00 에서 공간을 누가 쓰고 있어?")
        table = out["data"]["table"].splitlines()[2:]
        self.assertTrue(table)
        used = [float(line.split("|")[2]) for line in table]
        self.assertEqual(used, sorted(used, reverse=True))
        self.assertNotIn(2.0, used[:1])

    def test_after_the_list_why_is_about_the_fullest(self):
        svc = D.build(2800)
        self.ask("데이터스토어 목록이랑 용량 보여줘", svc=svc)
        out = self.ask("왜 공간이 부족해?", svc=svc)
        fullest = min(self.stores, key=lambda s: s["free"] / s["capacity"])["name"]
        self.assertTrue(out["headline"].startswith(
            f"직전 목록에서 사용률이 가장 높은 {fullest} 기준입니다."), out["headline"])
        self.assertEqual(out.get("resolved_name"), fullest)

    def test_after_one_datastore_the_follow_up_stays_on_it(self):
        svc = D.build(2800)
        self.ask("rainbow-sr04-ds-04 에 있는 VM 목록", svc=svc)
        out = self.ask("뭐가 공간을 먹고 있어?", svc=svc)
        self.assertEqual(out.get("resolved_name"), "rainbow-sr04-ds-04")
        self.assertTrue(set(names(out)) <= {v["name"] for v in self.on("datastore-4")})

    def test_the_memory_survives_an_unrelated_question_but_not_the_ttl(self):
        # 159 flow: list -> KB "no more space" -> "왜 공간이 부족해?" must still
        # know the datastore; after turn_memory_ttl it asks which one.
        svc = D.build(2800)
        self.ask("데이터스토어 목록이랑 용량 보여줘", svc=svc)
        self.ask("bvx-testvm01 전원 상태 알려줘", svc=svc)
        out = self.ask("왜 공간이 부족해?", svc=svc)
        self.assertTrue(out["headline"].startswith("직전 목록에서 사용률이 가장 높은"), out["headline"])
        with mock.patch("vcenter_mcp.tools.time.time",
                        return_value=time.time() + float(svc.config.turn_memory_ttl) + 1):
            out = self.ask("왜 공간이 부족해?", svc=svc)
        self.assertIn("어느 데이터스토어인지", out["headline"])

    def test_a_host_question_is_not_asked_back_as_a_datastore(self):
        svc = D.build(2800)
        out = self.ask("용량 제일 많이 쓰는 호스트가 어디야", svc=svc)
        self.assertNotIn("어느 데이터스토어인지", out.get("headline") or "")

    def test_more_after_it_does_not_continue_the_list_before_it(self):
        extra = [{"moid": f"datastore-x{i}", "name": f"extra-ds-{i:02d}", "type": "VMFS",
                  "capacity": 100 * GIB, "free": (i + 1) * GIB} for i in range(30)]
        with mock.patch.object(D, "STORES", self.stores + extra):
            svc = D.build(1000)
            self.ask("데이터스토어 목록", svc=svc)
            self.ask("왜 공간이 부족해?", svc=svc)
            out = self.ask("나머지 보여줘", svc=svc)
        self.assertNotIn("번째", str(out.get("headline") or ""), out)

    def test_without_a_datastore_it_asks_which(self):
        for sentence in ("왜 공간이 부족해?", "데이터스토어 공간 누가 쓰고 있어"):
            out = self.ask(sentence)
            self.assertIn("어느 데이터스토어인지", out["headline"], sentence)
            self.assertEqual(out.get("data"), [])

    def test_a_name_that_is_no_datastore_keeps_its_own_answer(self):
        # "no host named ..." stays: the name is checked, not guessed at.
        out = self.ask("esx99-datastore-x 에서 가장 공간을 많이 차지하는 VM 은?")
        self.assertEqual(out.get("error"), "not_found")

    def test_a_vm_wide_wording_with_no_datastore_keeps_its_own_route(self):
        out = self.ask("공간 제일 많이 쓰는 VM top 5")
        self.assertNotEqual((out.get("used") or {}).get("query"), "datastore_space_users")

    def test_an_empty_datastore_says_what_uses_the_space(self):
        out = self.ask("esx12-datastore1 에서 공간을 누가 쓰고 있어?")
        self.assertEqual(out.get("data"), [])
        self.assertIn("디스크를 둔 VM 이 없습니다", out["headline"])
        self.assertIn("VM 에 속하지 않는 파일", out["headline"])

    def test_the_4k_answer_fits_and_its_headline_counts_the_rows_shown(self):
        out = self.ask("rainbow-sr00-ds-00 에서 공간을 누가 쓰고 있어?", cap=1000)
        self.assertLessEqual(wire_len(out), 1000)
        shown = len(names(out))
        self.assertIn(f"상위 {shown}대", out["headline"])


class PressTheVmChips(unittest.TestCase):
    """159, 11-11 (admin): the chip "261018-esx09-vcf911-esx-02a 상세 사양" was read as a host (the name holds esx09)
    and answered "no host by that name". The chips now say VM, and each one is pressed here. The plain demo
    inventory: its VM page reads the demo's own datastores, which the fixture above adds to."""

    HOLO = "261018-esx09-vcf911-esx-02a"

    def setUp(self):
        vms = copy.deepcopy(D.VMS)
        on_ds0 = sorted((v for v in vms if v["ds"] == "datastore-0"), key=lambda v: -v["committed"])
        on_ds0[0]["name"] = self.HOLO               # the biggest VM on rainbow-sr00-ds-00, Holodeck-named
        p = mock.patch.object(D, "VMS", vms)
        p.start()
        self.addCleanup(p.stop)
        self.svc = D.build(2800)

    def ask(self, sentence):
        return D.slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_each_vm_chip_answers_with_that_vm(self):
        out = self.ask("rainbow-sr00-ds-00 에서 가장 공간을 많이 차지하는 VM은?")
        detail, topology = out["next"][:2]
        self.assertEqual([detail, topology], [f"{self.HOLO} VM 상세 사양 보여줘", f"{self.HOLO} VM 토폴로지 보여줘"])
        page = self.ask(detail)
        self.assertEqual((page.get("used") or {}).get("source"), "vsphere-sdk", page)
        self.assertEqual(page.get("resolved_name"), self.HOLO, page)
        self.assertTrue(page["headline"].startswith(f"{self.HOLO}: "), page["headline"])
        chart = self.ask(topology)
        self.assertEqual(chart.get("resolved_name"), self.HOLO, chart)
        self.assertIn(f"{self.HOLO} 토폴로지", chart.get("headline", ""))

    def test_a_plain_vm_name_keeps_its_chips_and_they_answer(self):
        # #557 (A's review of #524, 3-1): a name with no separator ("web01", "Win2022") was no name token, so the chip
        # sentence could not name it and the two VM chips were dropped. In the chip's own sentence the word before "VM" is
        # the VM now; each chip is pressed with no `name`, the way a chip comes back.
        for plain in ("web01", "Win2022"):
            with self.subTest(vm=plain):
                vms = copy.deepcopy(D.VMS)
                on_ds0 = sorted((v for v in vms if v["ds"] == "datastore-0"), key=lambda v: -v["committed"])
                on_ds0[0]["name"] = plain
                with mock.patch.object(D, "VMS", vms):
                    svc = D.build(2800)
                    ask = lambda q: D.slim_result(asyncio.run(svc.query(request=q, limit=15)))  # noqa: E731
                    out = ask("rainbow-sr00-ds-00 에서 가장 공간을 많이 차지하는 VM은?")
                    detail, topology = out["next"][:2]
                    self.assertEqual([detail, topology], [f"{plain} VM 상세 사양 보여줘", f"{plain} VM 토폴로지 보여줘"])
                    page = ask(detail)
                    self.assertEqual(page.get("resolved_name"), plain, page)
                    self.assertTrue(page["headline"].startswith(f"{plain}: "), page["headline"])
                    self.assertIn(f"{plain} 토폴로지", ask(topology).get("headline", ""))

    def test_only_the_chip_sentence_names_a_plain_vm(self):
        # The rule is the chip's sentence alone: an OS word is no VM, and other sentences keep the old reading.
        for sentence, named in (("web01 VM 상세 사양 보여줘", "web01"), ("Win2022 VM 토폴로지 보여줘", "Win2022"),
                                ("Windows VM 상세 사양 보여줘", ""), ("web01 상세 사양", ""), ("web01 VM 상태 보여줘", ""),
                                ("jumpbox VM 상세 사양 보여줘", "")):
            with self.subTest(sentence=sentence):
                self.assertEqual(name_in_sentence(sentence), named)

    def test_without_the_vm_word_it_is_the_vm_too(self):
        # It was "호스트가 없습니다" until 12-28, the failure the chip's VM word was for: the inventory has the VM and no host of the name.
        self.assertTrue(self.ask(f"{self.HOLO} 상세 사양").get("headline", "").startswith(f"{self.HOLO}: "))


if __name__ == "__main__":
    unittest.main()
