"""The VMs on one datastore, asked by the datastore's name alone.

159 (2026-10-26): "esx09-datastore-bay8 에서 작동중인 VM 리스트 보여줘" answered
"'esx09-datastore-bay8' 이라는 이름의 호스트가 없습니다" -- the name starts with
esx, so the VM sweep took it as a host filter. A datastore not shaped like a
host ("sc-nfs01-ds 에 있는 VM 목록") got the REST VM list of every VM, which has
no datastore-name filter. Only "<name> 데이터스토어에서 ..." reached the
datastore sweep, which is why the vSAN datastore seemed the only one that
worked. The demo inventory has none of 159's datastore names, so these tests
add the twelve and one empty datastore.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_datastore_vms
"""
from __future__ import annotations

import asyncio
import copy
import os
import re
import sys
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

import demo_dryrun as D                                     # noqa: E402
from vcenter_mcp.tools import wire_len                     # noqa: E402

# The datastores on 159 (VMFS, NFS and one vSAN), 2026-10-26.
LAB = ("esx08-datastore-bay9", "esx08-datastore-bay8", "esx09-datastore-bay9", "esx09-datastore-bay8",
       "esx08-datastore1", "esx09-datastore1", "esx10-datastore1", "esx11-datastore1",
       "ks-mgmt-cl01-ds-vsan01", "esx10-datastore-bay8", "esx10-datastore-bay9", "sc-nfs01-ds")
EMPTY = "esx12-datastore1"
WORDINGS = ("{} 에 있는 VM 목록", "{} 에서 작동중인 VM 리스트 보여줘", "{} 에 상주하는 VM",
            "{} 데이터스토어에서 작동중인 VM 리스트 보여줘", "{} VM 목록")


def inventory():
    """The demo inventory plus the twelve, every second VM moved onto one of them."""
    stores = copy.deepcopy(D.STORES)
    base = len(stores)
    for j, n in enumerate(LAB + (EMPTY,)):
        stores.append({"moid": f"datastore-{base + j}", "name": n,
                       "type": "VSAN" if "vsan" in n else "NFS" if "nfs" in n else "VMFS",
                       "capacity": 1000 * D.GIB, "free": 400 * D.GIB})
    vms = copy.deepcopy(D.VMS)
    for k, v in enumerate(vms):
        if k % 2 == 1:
            v["ds"] = f"datastore-{base + (k // 2) % len(LAB)}"
    return stores, vms


def table_names(out):
    table = (out.get("data") or {}).get("table") or "" if isinstance(out.get("data"), dict) else ""
    return [line.split("|")[1].strip() for line in table.splitlines()[2:]]


class DatastoreVms(unittest.TestCase):

    def setUp(self):
        self.stores, self.vms = inventory()
        for target, value in (("STORES", self.stores), ("VMS", self.vms)):
            p = mock.patch.object(D, target, value)
            p.start()
            self.addCleanup(p.stop)

    def on_store(self, name, sentence=""):
        moid = next(s["moid"] for s in self.stores if s["name"] == name)
        names = {v["name"] for v in self.vms if v["ds"] == moid}
        if "작동중인" in sentence:
            # "작동중인" is a power word since PR #80 (A, 157 2026-10-26): only the powered-on VMs.
            names &= {v["name"] for v in self.vms if v["power"] == "POWERED_ON"}
        return names

    def ask(self, sentence, cap=2800):
        svc = D.build(cap)
        return D.slim_result(asyncio.run(svc.query(request=sentence)))

    def assert_lists(self, sentence, store, cap=2800):
        out = self.ask(sentence, cap)
        self.assertFalse(out.get("error"), (sentence, out))
        want = self.on_store(store, sentence)
        names = table_names(out)
        self.assertEqual(bool(names), bool(want), sentence)
        self.assertLessEqual(set(names), want, sentence)
        self.assertEqual(out.get("matched"), f"{len(want)} of {len(self.vms)}", sentence)
        return out

    def test_every_lab_datastore_answers_with_its_own_vms_in_every_wording(self):
        for store in LAB:
            for wording in WORDINGS:
                with self.subTest(sentence=wording.format(store)):
                    self.assert_lists(wording.format(store), store)

    def test_a_host_shaped_name_is_no_longer_no_such_host(self):
        out = self.assert_lists("esx09-datastore-bay8 에서 작동중인 VM 리스트 보여줘", "esx09-datastore-bay8")
        self.assertEqual(out.get("resolved_name"), "esx09-datastore-bay8")

    def test_the_vm_taking_most_space_on_it_comes_first(self):
        # The space question goes to the space-users answer
        # (test_datastore_space_users); the demo's fake sweep has no
        # per-datastore usage, so the VM's whole committed space ranks them
        # and the headline says so.
        for store in ("esx09-datastore-bay8", "sc-nfs01-ds", "ks-mgmt-cl01-ds-vsan01"):
            out = self.ask(f"{store} 에서 가장 공간을 많이 차지하고 있는 개체 또는 VM 은?")
            self.assertFalse(out.get("error"), out)
            mine = [v for v in self.vms if v["name"] in self.on_store(store)]
            biggest = max(mine, key=lambda v: v["committed"])
            self.assertEqual(table_names(out)[0], biggest["name"], store)
            self.assertIn("VM 전체 디스크 기준", out["headline"])
            self.assertEqual(out["data"]["columns"][:2], ["vm", "used_GB"])

    def test_the_4k_space_answer_is_sorted_and_fits(self):
        for sentence in ("esx09-datastore-bay8 에서 가장 공간을 많이 차지하고 있는 개체 또는 VM 은?",
                         "esx09-datastore-bay8 에서 용량을 가장 많이 쓰는 VM 5개",
                         "sc-nfs01-ds 에서 가장 공간을 많이 차지하는 VM"):
            out = self.ask(sentence, cap=1000)
            sizes = [float(line.split("|")[2]) for line in out["data"]["table"].splitlines()[2:]]
            self.assertTrue(sizes, sentence)
            self.assertEqual(sizes, sorted(sizes, reverse=True), sentence)
            self.assertLessEqual(wire_len(out), 1000, sentence)

    def test_a_power_word_still_narrows_the_datastore_list(self):
        out = self.ask("esx08-datastore-bay9 에서 꺼진 VM")
        self.assertFalse(out.get("error"), out)
        off = {v["name"] for v in self.vms if v["power"] == "POWERED_OFF"}
        self.assertTrue(set(table_names(out)) <= (self.on_store("esx08-datastore-bay9") & off))

    def test_an_empty_datastore_says_so_rather_than_listing_every_vm(self):
        # The sweep's refine keeps every row when no row names the
        # datastore; without the placement check this was the whole fleet.
        for sentence in (f"{EMPTY} 에서 실행 중인 VM", f"{EMPTY} 에 있는 VM 목록"):
            out = self.ask(sentence)
            self.assertFalse(out.get("error"), out)
            self.assertEqual(out.get("data"), [], sentence)
            self.assertIn("VM 이 없습니다", out["headline"])

    def test_a_real_host_name_still_narrows_to_that_host(self):
        out = self.ask("esx09 VM 목록")
        self.assertTrue(out["headline"].startswith("esx09.rainbow.lab 의 VM"), out["headline"])

    def test_a_name_that_is_nothing_keeps_the_no_such_host_answer(self):
        out = self.ask("esx99-datastore-x 에서 작동중인 VM 리스트 보여줘")
        self.assertEqual(out.get("error"), "not_found")
        self.assertTrue(re.search(r"이라는 이름의 호스트가 없습니다", out["headline"]))

    def test_a_port_group_name_still_answers_with_the_vms_on_that_port_group(self):
        out = self.ask("VDS-ESX09-PG 에 붙은 VM")
        self.assertFalse(out.get("error"), out)
        self.assertIn("37대", out["headline"])


if __name__ == "__main__":
    unittest.main()


class DatastoreVmsWithTheNameArgument(DatastoreVms):
    """159 (2026-10-26 18:00): the model filled `name` in with the datastore, and the VM sweep
    filtered by that name found nothing ("no VM named 'esx09-datastore-bay8'"); with a plain
    name the datastore list came back instead of the VMs."""

    def ask_named(self, sentence, name, cap=2800):
        svc = D.build(cap)
        return D.slim_result(asyncio.run(svc.query(request=sentence, name=name)))

    def test_the_name_argument_still_lists_that_datastores_vms(self):
        for store in LAB:
            for wording in WORDINGS:
                sentence = wording.format(store)
                with self.subTest(sentence=sentence):
                    out = self.ask_named(sentence, store)
                    self.assertFalse(out.get("error"), (sentence, out))
                    names = table_names(out)
                    want = self.on_store(store, sentence)
                    self.assertEqual(bool(names), bool(want), sentence)
                    self.assertLessEqual(set(names), want, sentence)

    def test_a_name_that_is_no_datastore_keeps_its_answer(self):
        # main's answer for a name that is nothing (the datastore list), unchanged on purpose.
        out = self.ask_named("no-such-ds 에 있는 VM 목록", "no-such-ds")
        self.assertFalse(set(table_names(out)) & {v["name"] for v in self.vms})

    def test_a_fleet_sweep_that_misses_the_name_as_a_vm_answers_with_the_datastores_vms(self):
        # Without a list word the sentence passes the early check in query() and
        # reaches the VM sweep, which filters by the name and finds no VM of it:
        # that miss, and only that miss, becomes the datastore's VMs (the fourth
        # of the four _vms_on_datastore_named exits; pinned 2026-10-27).
        for store in ("sc-nfs01-ds", "esx09-datastore-bay8"):
            out = self.ask_named(f"{store} 의 VM 스냅샷", store)
            self.assertFalse(out.get("error"), (store, out))
            self.assertEqual(set(table_names(out)), self.on_store(store), store)
            self.assertEqual(out.get("resolved_name"), store)
        out = self.ask_named("no-such-ds 의 VM 스냅샷", "no-such-ds")
        self.assertEqual(out.get("error"), "not_found")
        self.assertTrue(str(out.get("detail") or "").startswith("no VM named"), out)


class DatastoreVmsAgainstTheRealSdkContract(DatastoreVms):
    """159 (2026-10-26 18:45): the offline fake answers collect_map("Datastore") by name, the real
    pyVmomi SDK raises on a string type, and the except turned every datastore name into the old
    "no host named" miss. This fake refuses strings the way the SDK does."""

    def setUp(self):
        super().setUp()
        from vcenter_mcp import vim_client

        class _T:
            def __init__(self, n):
                self.n = n

        kinds = ("VirtualMachine", "HostSystem", "Datastore", "Network", "ResourcePool",
                 "DistributedVirtualSwitch", "DistributedVirtualPortgroup", "ClusterComputeResource")
        self.types = {k: _T(k) for k in kinds}
        self.vim_client = vim_client

    def ask(self, sentence, cap=2800, name=""):
        svc = D.build(cap)                   # build() installs the string namespace; replace it after
        p = mock.patch.object(self.vim_client, "vim", types.SimpleNamespace(**self.types))
        p.start()
        self.addCleanup(p.stop)
        inner_map, inner_collect = svc.vim.collect_map, svc.vim.collect

        depth = [0]                      # the fake calls itself with strings; only the server's calls are checked

        def unwrap(kind):
            if isinstance(kind, str):
                if depth[0] == 0:
                    raise TypeError(f"the SDK takes a type, not {kind!r}")
                return kind
            return kind.n

        async def collect_map(kind, properties):
            kind = unwrap(kind)
            depth[0] += 1
            try:
                return await inner_map(kind, properties)
            finally:
                depth[0] -= 1

        async def collect(kind, properties):
            kind = unwrap(kind)
            depth[0] += 1
            try:
                return await inner_collect(kind, properties)
            finally:
                depth[0] -= 1

        svc.vim.collect_map, svc.vim.collect = collect_map, collect
        return D.slim_result(asyncio.run(svc.query(request=sentence, name=name)))

    def test_every_lab_datastore_answers_with_its_own_vms_in_every_wording(self):
        for store in LAB:
            with self.subTest(store=store):
                out = self.ask(WORDINGS[0].format(store))
                self.assertFalse(out.get("error"), (store, out))
                self.assertTrue(set(table_names(out)) <= self.on_store(store), store)
                out = self.ask(WORDINGS[0].format(store), name=store)
                self.assertFalse(out.get("error"), (store, out))
                self.assertTrue(set(table_names(out)) <= self.on_store(store), store)

    # The parent's other cases run on the string-accepting fake already.
    test_a_host_shaped_name_is_no_longer_no_such_host = None
    test_the_vm_taking_most_space_on_it_comes_first = None
    test_the_4k_space_answer_is_sorted_and_fits = None
    test_a_power_word_still_narrows_the_datastore_list = None
    test_an_empty_datastore_says_so_rather_than_listing_every_vm = None
    test_a_real_host_name_still_narrows_to_that_host = None
