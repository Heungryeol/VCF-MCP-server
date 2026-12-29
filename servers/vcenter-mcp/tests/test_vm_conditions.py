"""Conditions a VM list was asked with and answered every VM without saying so (#1135: the 159 run of 12-23).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vm_conditions
"""
import asyncio
import itertools
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import demo_dryrun as D                                          # noqa: E402
from test_vm_short_ask import STATE, VM, talk                    # noqa: E402
from vcenter_mcp import tools, vm_conditions as C, vm_counts as K        # noqa: E402
from vcenter_mcp.tools import slim_result, wire_len              # noqa: E402

STORE, OTHER = "rainbow-sr01-ds-01", "bvx-testvm02"
# sentence -> the versions of 10..22 it takes
VERSIONS = {"하드웨어 버전 11인 VM": [11], "vmx-15 VM 목록": [15], "vmx-15 이하 VM": range(10, 16), "하드웨어 버전이 15 이하인 VM 5개": range(10, 16),
            "하드웨어 버전 15보다 낮은 VM": range(10, 15), "하드웨어 버전 17 미만인 VM 있어?": range(10, 17), "하드웨어 버전 19 이상 VM": range(19, 23),
            "하드웨어 버전 19 초과": range(20, 23), "하드웨어 버전 21이 아닌 VM": [v for v in range(10, 23) if v != 21], "vmx-21 빼고 VM 목록": [v for v in range(10, 23) if v != 21],
            "하드웨어 버전 15~19 VM": range(15, 20), "하드웨어 버전 15부터 19까지 VM": range(15, 20), "하드웨어 버전 15, 17 VM": [15, 17], "vmx-15와 vmx-17 VM": [15, 17],
            "VMs with hardware version 11": [11], "VMs with hardware version older than 15": range(10, 15), "vms below vmx-15": range(10, 15),
            "VMs on hardware version 15 or older": range(10, 16), "하드웨어 버전 21 VM 몇 대야?": [21]}
NO_VERSION = ("하드웨어 버전별 VM 수", "하드웨어 버전이 오래된 VM 5대", "esx08 하드웨어 정보", "하드웨어 정보 10개", "하드웨어 버전 VM 5대", "", "하드웨어 버전 21 이 지원하는 최대 CPU",
              "VM 하드웨어 버전 15 가 뭐야", "하드웨어 버전 21로 업그레이드하는 방법")
UNREAD = ("하드웨어 버전 15보다 낮지 않은 VM", "하드웨어 버전 21로 업그레이드할 VM")


def ask(q, name="", cap=2800, change=None):
    svc = D.build(cap)
    if change:
        change(svc)
    return slim_result(asyncio.run(svc.query(request=q, name=name, limit=15)))


def whole(q, **more):
    return slim_result(asyncio.run(D.build(cap=200000).query(request=q, limit=500, **more)))


def every_vm(out):
    return str(out.get("showing") or "").endswith("of 188")


class TestTheHardwareVersion(unittest.TestCase):
    def test_the_forms(self):
        for q, versions in VERSIONS.items():
            asked = C.hardware_version_asked(q)
            self.assertIsNotNone(asked, q)
            self.assertEqual([v for v in range(10, 23) if asked.fits(v)], list(versions), q)
            self.assertFalse(C.hardware_version_unread(q), q)
        for q in NO_VERSION + UNREAD:
            self.assertIsNone(C.hardware_version_asked(q), q)
            self.assertEqual(C.hardware_version_unread(q), q in UNREAD, q)

    def test_a_version_turned_down(self):
        # The other way round: 167 of 21 were given for "21 VM 말고" (QA r1 of #1207).
        for q, n in (("하드웨어 버전 21 VM 말고", 21), ("하드웨어 버전 21인 VM 제외하고 보여줘", 21), ("하드웨어 버전 21 쓰는 VM 빼고", 21), ("하드웨어 버전 21인 것만 빼고", 21), ("하드웨어 버전 15 VM 은 빼고 보여줘", 167),
                     ("하드웨어 버전 21 이상 아닌 VM", 21), ("하드웨어 버전 21 빼고 보여줘", 21), ("하드웨어 버전 21 미만 VM", 21), ("하드웨어 버전 21인 VM 없어?", 167), ("하드웨어 버전 21인 VM 중 스냅샷 없는 것", 167),
                     ("Tools 안 깔린 하드웨어 버전 21 VM", 167), ("하드웨어 버전 21인 VM 중 꺼진 것 빼고", 167), ("하드웨어 버전 21인 VM, 꺼진 건 빼고", 167),
                     ("hardware version 21 excluded", 21), ("hardware version 21 VMs are excluded", 21), ("hardware version 21 VMs except powered off ones", 167)):
            rows = [{"hardware_version": f"vmx-{v}"} for v in [15] * 21 + [21] * 167]
            self.assertEqual(len(C.by_hardware_version(rows, q)), n, q)
        for q in ("하드웨어 버전 21 안 쓰는 VM", "VMs without hardware version 21", "VMs except hardware version 21", "VMs not on hardware version 21", "VMs not newer than hardware version 19", "하드웨어 버전 21은 필요 없고 VM 목록"):
            self.assertIsNone(C.hardware_version_asked(q), q)
            self.assertTrue(ask(q)["headline"].endswith(C.UNREAD_HARDWARE), q)

    def test_the_list_is_of_that_version(self):
        for q, n in (("하드웨어 버전 21인 VM", 167), ("vmx-15 VM 목록", 21), ("하드웨어 버전 15 이하 VM", 21), ("하드웨어 버전 21 아닌 VM", 21), ("하드웨어 버전 21 VM 몇 대야?", 167)):
            self.assertIn(f"전체 188대 중 {n}대가 해당합니다. 그중 15대", ask(q)["headline"], q)
        self.assertEqual(ask("하드웨어 버전 11인 VM")["headline"], "하드웨어 버전 11인 VM 은 없습니다(전체 188대). 있는 버전: vmx-15 21대, vmx-21 167대.")
        self.assertIn("21대가 해당합니다", ask("하드웨어 버전이 오래된 VM 찾아줘")["headline"])        # as before

    def test_a_form_not_read_is_said(self):
        self.assertIn(C.UNREAD_HARDWARE, ask("하드웨어 버전 15보다 낮지 않은 VM")["headline"])
        self.assertNotIn(C.UNREAD_HARDWARE, ask("하드웨어 버전 목록 보여줘")["headline"])

    def test_a_version_not_read_is_in_neither(self):
        rows = [{"hardware_version": "vmx-11"}, {"hardware_version": ""}, {"hardware_version": "vmx-21"}]
        self.assertEqual(len(C.by_hardware_version(rows, "하드웨어 버전 21 아닌 VM")), 1)
        self.assertIn("버전을 읽지 못한 VM 1대", C.no_such_hardware(rows, "하드웨어 버전 9인 VM"))


    def test_a_version_not_read_is_said(self):
        def unread(svc):
            real = svc.vim.collect

            async def collect(kind, props):
                return [{k: v for k, v in r.items() if k != "config.version"} if i % 10 == 0 else r for i, r in enumerate(await real(kind, props))]
            svc.vim.collect = collect
        for cap in (1000, 2800):
            for q in ("하드웨어 버전 21 아닌 VM", "하드웨어 버전 21 VM"):
                out = ask(q, cap=cap, change=unread)
                self.assertTrue(out["headline"].endswith(" 버전을 읽지 못한 VM 19대는 넣지 않았습니다."), out["headline"])
                self.assertLessEqual(wire_len(out), cap, q)
        self.assertNotIn("읽지 못한", ask("하드웨어 버전 21 VM")["headline"])


class TestAPastedSentence(unittest.TestCase):
    def test_white_space_is_not_split_in_every_way(self):
        # "esx08 데이터스토어", seventy spaces and "보여줘" took five seconds, and the server answered no one in them (review of #1207).
        gap = " " * 150
        said = [f"esx08 데이터스토어{gap}보여줘", f"esx08 호스트{gap}정보", f"일시 중지된 VM{gap}과{gap}꺼진 VM{gap}빼고", f"일시{gap}중지된{gap}VM{gap}보여줘", f"안{gap}켜진 VM{gap}은{gap}됐고",
                f"하드웨어{gap}버전{gap}21{gap}VM{gap}보여줘", f"하드웨어 버전 21{gap}쓰는{gap}VM{gap}만{gap}은{gap}xx", "일시 중지된 VM" + "\t" * 200 + "빼고", "일시 중지된 VM " * 20, "안 켜진 VM 과 " * 40]
        for q in said:
            for read in (C.left_out, C.power_asked, C.vms_asked, C.hardware_version_asked, C.hardware_version_unread, C.without_hardware_version, K.guest_of, K.only_bounds,
                         lambda q: K.refined("윈도우 VM 목록", q), lambda q: tools.power_filter([{"power_state": "POWERED_ON"}], q)):
                at = time.process_time()
                read(q)
                self.assertLess(time.process_time() - at, 1, (read, q[:30]))
        for q in ("esx08 빼고 VM 목록", "VM 목록에서 esx08 빼줘", "esx08 말고 esx09 VM 목록"):
            self.assertEqual(C.left_out(q.replace(" ", gap)), C.left_out(q), q)
        self.assertEqual(C.power_asked(f"일시 중지된{gap}VM{gap}말고 꺼진 VM"), {"poweredoff"})


class TestThePowerState(unittest.TestCase):
    ROWS = [{"name": "a", "power_state": "POWERED_ON"}, {"name": "b", "power_state": "POWERED_OFF"}, {"name": "c", "power_state": "SUSPENDED"}]

    def test_not_in_a_state(self):
        # "안 켜진 VM 목록" gave the 125 that are on (QA r2 of #1186).
        for q, names in (("안 켜진 VM 목록", "bc"), ("켜져 있지 않은 VM", "bc"), ("켜지지 않은 VM", "bc"), ("전원이 안 켜진 VM 보여줘", "bc"), ("실행 중이 아닌 VM", "bc"),
                         ("스냅샷 있는 안 켜진 VM", "bc"), ("지금 안 켜져 있는 VM", "bc"), ("안 꺼진 VM", "ac"), ("꺼져 있지 않은 VM", "ac"), ("꺼지지 않은 VM", "ac"),
                         ("안 켜진 VM 빼고 보여줘", "a"), ("안 꺼진 것 제외하고", "b"),
                         # not these forms: as before
                         ("켜진 VM", "a"), ("꺼진 VM", "b"), ("꺼진 VM 빼고", "ac"), ("Tools 안 켜진 VM", "a"), ("안 켜진 게 아닌 VM", "a"), ("안 켜지는 VM 원인", "abc")):
            self.assertEqual("".join(r["name"] for r in tools.power_filter(self.ROWS, q)), names, q)
        for q in ("안 켜진 VM 목록", "켜지지 않은 VM", "실행 중이 아닌 VM"):
            self.assertTrue(ask(q)["headline"].startswith("전체 188대 중 63대가 해당합니다."), q)
        self.assertIn("63대가 해당합니다", talk("VM 목록 보여줘", "실행 중이 아닌 것만 보여줘")["headline"])

    def test_suspended_and_stopped(self):
        for q, names in (("일시 중지된 VM 있어?", "c"), ("일시정지된 VM 목록", "c"), ("일시 중단된 VM", "c"), ("suspended VM", "c"), ("list virtual machines with power state suspended", "c"),
                         ("일시 중지된 VM 빼고 VM 목록", "ab"), ("정지된 VM", "b"), ("중지된 VM 목록", "b"), ("꺼진 VM", "b"), ("켜진 VM", "a"), ("VM 목록", "abc"),
                         ("서비스가 중지된 VM", "abc"), ("중지된 VM 서비스", "abc"), ("VM 을 일시 중지하는 방법", "abc"),
                         ("일시 중지된 작업이 있는 VM", "abc"), ("suspended 상태가 뭐야", "abc"), ("일시 중지된 것만 보여줘", "c"), ("일시 중지 상태인 VM", "c"), ("vms that are suspended", "c")):
            self.assertEqual("".join(r["name"] for r in tools.power_filter(self.ROWS, q)), names, q)

    def test_two_states_in_one_sentence(self):
        # Read one at a time, the first one found decided (QA r1 of #1207).
        for q, names in (("일시 중지된 VM 말고 꺼진 VM", "b"), ("일시 중지된 VM 제외하고 꺼진 VM 목록", "b"), ("일시 중지된 것 말고 켜진 VM 보여줘", "a"), ("일시 중지된 VM 은 상관없고 꺼진 VM", "b"),
                         ("꺼진 VM 또는 일시 중지된 VM 목록", "bc"), ("일시 중지된 VM 과 켜진 VM", "ac"), ("안 켜진 VM 은 됐고 켜진 VM", "a"), ("꺼진 VM 말고 일시 중지된 VM", "c"), ("정지된 VM 말고 켜진 VM", "a"),
                         ("안 켜진 VM 중 일시 중지된 VM", "c"), ("안 켜진 VM 중, 일시 중지된 VM", "c"), ("켜진 VM 이나 안 켜진 VM", "abc"), ("일시 중지된 것과 안 켜진 VM 목록", "bc"), ("일시 중지된 VM 은 필요 없고 전체 VM", "ab"), ("일시 중지된 VM 없어?", "c"), ("일시 중지된 VM 중 스냅샷 없는 것", "c"),
                         ("VMs not suspended", "ab"), ("일시 중지되지 않은 VM", "ab"), ("everything except suspended VMs", "ab"),
                         ("일시 중지된 VM 은 안 봐도 되고 VM 목록", "abc")):
            self.assertEqual("".join(r["name"] for r in tools.power_filter(self.ROWS, q)), names, q)
        self.assertEqual(C.power_asked("일시 중지된 VM 은 안 봐도 되고 VM 목록"), C.STATE_UNREAD)
        self.assertTrue(ask("일시 중지된 VM 은 안 봐도 되고 VM 목록")["headline"].endswith(C.UNREAD_STATE))

    def test_two_states_turned_down_together(self):
        # "일시 중지된 VM 과 꺼진 VM 빼고" gave the suspended ones, the word was taken with the nearer state alone (QA r2 of #1207).
        states = {"켜진": "a", "꺼진": "b", "일시 중지된": "c", "안 켜진": "bc", "안 꺼진": "ac"}
        for (one, mine), (other, its) in itertools.permutations(states.items(), 2):
            if not any(w in one + other for w in ("일시", "안")):
                continue                                   # power_filter's own
            for link in (" VM 과 ", " VM이랑 ", " VM, ", " VM 및 ", " VM 하고 ", " VM 이나 ", " VM 또는 ", " VM 그리고 ", " VM 도 ", " 것과 ", " 것, "):
                noun = "것" if "것" in link else "VM"
                for out in ("은 빼고 보여줘", " 말고 VM 목록", " 제외하고 보여줘", " 아닌 VM", "은 됐고 전체 VM", "도 빼고 보여줘", " 없이 보여줘"):
                    q, left = f"{one}{link}{other} {noun}{out}", "".join(sorted(set("abc") - set(mine + its)))
                    self.assertEqual("".join(r["name"] for r in tools.power_filter(self.ROWS, q)), left or "abc", q)
                    self.assertEqual(C.power_asked(q) == C.STATE_UNREAD, not left, q)
                q = f"{one}{link}{other} {noun} 보여줘"
                self.assertEqual("".join(r["name"] for r in tools.power_filter(self.ROWS, q)), "".join(sorted(set(mine + its))), q)

    def test_what_is_turned_down_alone(self):
        for q, names in (("일시 중지된 VM 과 꺼진 VM 은 빼고 켜진 VM 만 보여줘", "a"), ("일시 중지된 VM 이나 꺼진 VM 말고 켜진 VM", "a"), ("꺼지거나 일시 중지된 VM", "bc"), ("일시 중지되거나 꺼진 VM", "bc"),
                         ("일시 중지되거나 꺼진 VM 빼고", "a"), ("안 켜진 VM 과 일시 중지된 것 빼고", "a"), ("일시 중지된 VM 없이 꺼진 VM", "b"), ("꺼진 VM 대신 일시 중지된 VM", "c"), ("꺼진 VM 빼고 일시 중지된 VM 도 빼고", "a"),
                         # the one before is the list the other is taken from
                         ("안 켜진 VM, 일시 중지된 건 빼고", "b"), ("안 켜진 VM 중 일시 중지된 건 빼고", "b"), ("안 켜진 VM 목록, 일시 중지된 VM 빼고", "b"), ("안 켜진 것만 일시 중지된 건 빼고", "b"),
                         ("꺼진 VM 과 켜진 VM 중 일시 중지된 것 빼고", "ab"), ("켜진 VM 목록 보여줘, 일시 중지된 건 빼고", "a"),
                         ("VMs except powered off and suspended", "a"), ("everything except suspended VMs and powered off VMs", "a"), ("suspended or powered off VMs", "bc"), ("suspended VMs excluded", "ab"),
                         ("powered off VMs except suspended VMs", "b"), ("일시 중지되거나 오류 난 VM", "abc"), ("꺼지거나 느려진 VM", "abc"), ("꺼진 VM 은 물론 일시 중지된 VM 도 빼고", "abc")):
            self.assertEqual("".join(r["name"] for r in tools.power_filter(self.ROWS, q)), names, q)
        self.assertEqual(C.power_asked("꺼진 VM 은 물론 일시 중지된 VM 도 빼고"), C.STATE_UNREAD)

    def test_another_things_state(self):
        for q in ("일시 중지된 작업 있어?", "suspended 상태가 뭐야", "일시중지", "suspended"):
            self.assertFalse(tools._asks_a_power_filter(q), q)
        self.assertEqual(ask("일시 정지된 호스트 있어?")["headline"], "호스트 4대를 표시합니다.")

    def test_none_is_not_everything(self):
        for q in ("일시 중지된 VM 있어?", "suspended VM", "일시 중지된 VM 몇 대야?"):
            self.assertEqual(ask(q)["headline"], "전체 188대 중 0대가 해당합니다.", q)


class TestADatastoreOrANetworkNamed(unittest.TestCase):
    @staticmethod
    def _empty(svc):
        """The inventory with a datastore and a network no VM is on."""
        real = svc.vim.collect_map

        async def collect_map(kind, properties):
            table = dict(await real(kind, properties))
            if any(v.get("name") == STORE for v in table.values()):
                table["datastore-99"] = {"name": "esx09-datastore-bay8"}
            if any(v.get("name") == "pg-vlan-101" for v in table.values()):
                table["network-99"] = {"name": "VM Network"}
            return table
        svc.vim.collect_map = collect_map

    @staticmethod
    def _gone(name, every=False):
        def change(svc):
            real = svc.vim.collect_map

            async def collect_map(kind, properties):
                table = dict(await real(kind, properties))
                its = any(v.get("name") == name for v in table.values())
                return {k: v for k, v in table.items() if not its or not every and v.get("name") != name}
            svc.vim.collect_map = collect_map
        return change

    def test_no_vm_on_it(self):
        for q in ("esx09-datastore-bay8 데이터스토어를 쓰는 VM 목록 보여줘", "데이터스토어 esx09-datastore-bay8 를 쓰는 VM"):
            self.assertTrue(ask(q, change=self._empty)["headline"].startswith("데이터스토어 esx09-datastore-bay8 에 올라간 VM 이 없습니다"), q)
        self.assertEqual(ask("VM Network 에 연결된 VM", change=self._empty)["headline"], "네트워크 VM Network 에 연결된 VM 이 없습니다(VM 188대 확인).")

    def test_not_read_is_not_none(self):
        def silent(svc):                                   # every second VM does not say where it is
            self._empty(svc)
            real = svc.vim.collect

            async def collect(kind, props):
                return [{k: v for k, v in r.items() if k not in ("datastore", "network")} if i % 2 else r for i, r in enumerate(await real(kind, props))]
            svc.vim.collect = collect

        def nameless(svc):
            real = svc.vim.collect_map

            async def collect_map(kind, props):
                table = dict(await real(kind, props))
                return {k: {} if i % 2 else v for i, (k, v) in enumerate(table.items())} if any(v.get("name") == STORE for v in table.values()) else table
            svc.vim.collect_map = collect_map
        for q, change, said in (("esx09-datastore-bay8 데이터스토어를 쓰는 VM", silent, "VM 188대 중 94대는 데이터스토어를 읽지 못해, 쓰는 VM 이 없다고 할 수 없습니다."),
                                ("VM Network 에 연결된 VM", silent, "VM 188대 중 94대는 네트워크를 읽지 못해, 쓰는 VM 이 없다고 할 수 없습니다."),
                                ("rainbow-sr99-ds-99 데이터스토어를 쓰는 VM", nameless, "데이터스토어 6개 중 3개는 이름, VM 188대 중 94대는 데이터스토어를 읽지 못해, 없다고 할 수 없습니다."),
                                # not in the table at all, as one this account may not see (QA r2 of #1207)
                                (f"{STORE} 데이터스토어를 쓰는 VM", self._gone(STORE), f"'{STORE}' 이라는 이름의 데이터스토어를 찾지 못했습니다. VM 188대 중 32대는 데이터스토어를 읽지 못해, 없다고 할 수 없습니다."),
                                (f"{STORE} 데이터스토어를 쓰는 VM", self._gone(STORE, True), "VM 188대 중 188대는 데이터스토어를 읽지 못해, 없다고 할 수 없습니다."),
                                ("pg-vlan-101 네트워크에 붙은 VM 목록", self._gone("pg-vlan-101"), "VM 188대 중 38대는 네트워크를 읽지 못해, 없다고 할 수 없습니다.")):
            self.assertTrue(ask(q, change=change)["headline"].endswith(said), q)

        class Ref:
            _moId = "ds-1"
        table = {"ds-1": {"name": "a"}, "ds-2": {}}
        for prop, rows, n in (("datastore", [{"datastore": [Ref()]}, {"datastore": []}, {}], 2), ("network", [{"network": []}, {"network": None}], 1)):
            self.assertEqual(C.places_unread(rows, prop, table), n, prop)
        self.assertEqual(C.places_unread([{"datastore": [Ref()]}], "datastore", {"ds-1": {}}), 1)

    def test_no_such_datastore(self):
        out = ask("rainbow-sr99-ds-99 데이터스토어를 쓰는 VM")
        self.assertEqual(out["error"], "not_found")
        self.assertIn("'rainbow-sr99-ds-99' 이라는 이름의 데이터스토어가 없습니다. 있는 데이터스토어:", out["suggested_reply"])
        self.assertIn("VM 이 붙어 있는 네트워크 5개 중에는 없습니다", ask("pg-vlan-999 네트워크에 붙은 VM 목록")["headline"])

    def test_a_vm_that_is_not_there(self):
        for q, noun in (("bvx-testvm99 는 어느 데이터스토어에 있어?", "데이터스토어"), ("bvx-testvm99 VM 데이터스토어 알려줘", "데이터스토어"), ("bvx-testvm99 는 어느 네트워크에 붙어 있어?", "네트워크")):
            self.assertEqual(ask(q)["suggested_reply"], f"'bvx-testvm99' 이라는 이름의 VM 이나 {noun}가 없습니다. 이름을 확인해 주세요.", q)
        # The name beside the noun may be the datastore's: #1207 had stopped saying which there are.
        stores, nets = (", ".join(sorted(o["name"] for o in kind)[:6]) for kind in (D.STORES, D.NETS))
        for q, noun, there in (("ds-99 데이터스토어 알려줘", "데이터스토어", stores), ("ds-99 데이터스토어", "데이터스토어", stores), ("DS-99 datastore 보여줘", "데이터스토어", stores),
                               ("ds-99 데이터스토어는 어디 있어?", "데이터스토어", stores), ("bvx-testvm99 데이터스토어 알려줘", "데이터스토어", stores), ("pg-vlan-999 네트워크 알려줘", "네트워크", nets),
                               ("pg-vlan-999 포트그룹 보여줘", "네트워크", nets)):
            out = ask(q)
            self.assertEqual((out["error"], out["suggested_reply"]), ("not_found", f"'{q.split()[0]}' 이라는 이름의 VM 이나 {noun}가 없습니다. 있는 {noun}: {there}."), q)
        self.assertIn("'bvx-testvm99' 이라는 이름의 VM 이나 데이터스토어를 찾지 못했습니다. VM 188대 중 32대는", ask("bvx-testvm99 데이터스토어 알려줘", change=self._gone(STORE))["headline"])

    def test_the_others_as_before(self):
        self.assertIn("188대 중 32대가 해당합니다", ask(f"{STORE} 데이터스토어를 쓰는 VM", change=self._empty)["headline"])
        self.assertIn("188대 중 38대가 해당합니다", ask("pg-vlan-101 네트워크에 붙은 VM 목록", change=self._empty)["headline"])
        for q in ("데이터스토어별 VM 목록", "VM 들이 쓰는 데이터스토어", "VM 별 네트워크"):
            self.assertIsNone(ask(q, change=self._empty).get("error"), q)

    def test_a_name_is_read_whole(self):
        self.assertEqual(C.said_names(["ds-1", "ds-10", "VM Network", "VM Network 2"], "ds-10 과 VM Network 2 를 쓰는 VM"), ["VM Network 2", "ds-10"])
        self.assertEqual(C.said_names(["ds-1"], "ds-1을 쓰는 VM"), ["ds-1"])

    def test_a_datastore_with_no_figures(self):
        with mock.patch.object(D, "STORES", [dict(D.STORES[0], free=None), *D.STORES[1:]]):
            out = ask("여유 공간이 1% 미만인 데이터스토어에 할당된 VM 목록")
        self.assertTrue(out["headline"].endswith("6개 중 1개는 용량을 읽지 못해, 해당하는 VM 이 없다고 할 수 없습니다."), out["headline"])

    def test_none_below_the_line(self):
        out = ask("여유 공간이 1% 미만인 데이터스토어에 할당된 VM 목록")
        self.assertEqual(out["headline"], "여유 공간이 1% 미만인 데이터스토어가 없어 해당하는 VM 도 없습니다(데이터스토어 6개 확인).")


class TestTheToolsCounts(unittest.TestCase):
    def test_none_says_the_counts(self):
        rows = [{"version_status": "최신", "tools_status": "toolsOk"}] * 3 + [{"version_status": "알 수 없음", "tools_status": ""}]
        for q in ("Tools 업그레이드가 필요한 VM 보여줘", "툴즈 미설치 VM 조회"):
            self.assertEqual(tools.physical_headline("vm_tools", [], request=q, universe=rows),
                             "VM 4대 중 0대 해당 — 업그레이드 필요 0, 미설치 0, 최신 3, 게스트 관리(open-vm-tools) 0, 상태를 읽지 못함 1.", q)

    def test_the_whole_answer(self):
        def all_current(svc):
            real = svc.vim.collect

            async def collect(kind, properties):
                rows = await real(kind, properties)
                return [{**r, **{k: v for k, v in (("guest.toolsVersionStatus2", "guestToolsCurrent"), ("guest.toolsStatus", "toolsOk")) if k in r}} for r in rows]
            svc.vim.collect = collect
        self.assertEqual(ask("툴즈 미설치 VM 조회", change=all_current)["headline"],
                         "VM 188대 중 0대 해당 — 업그레이드 필요 0, 미설치 0, 최신 188, 게스트 관리(open-vm-tools) 0.")


class TestOneVmsOwn(unittest.TestCase):
    def test_its_datastore_and_its_network(self):
        for q, line in ((f"{VM} 데이터스토어 알려줘", f"{VM} 데이터스토어: {STORE}."), (f"{VM}이 쓰는 데이터스토어는?", f"{VM} 데이터스토어: {STORE}."),
                        (f"{VM} 네트워크 어디 붙어 있어?", f"{VM} 네트워크: pg-vlan-101."), (f"{VM} VM 은 어느 네트워크에 연결돼 있어?", f"{VM} 네트워크: pg-vlan-101.")):
            for name in ("", VM):
                if name and "어느" in q:
                    continue
                out = ask(q, name)
                self.assertTrue(str(out["headline"]).startswith(line), (q, name, out.get("headline")))
                self.assertEqual(out["resolved_name"], VM)

    def test_what_is_not_that_question(self):
        for q in (f"{VM} 과 같은 데이터스토어를 쓰는 VM", f"{VM} 데이터스토어 용량", f"{VM} 네트워크 어댑터 보여줘", f"{VM} 데이터스토어랑 네트워크", f"{STORE} 데이터스토어를 쓰는 VM",
                  "데이터스토어 알려줘", "VM 네트워크 알려줘"):
            self.assertEqual(C.vm_attribute_asked(q), ("", ""), q)

    def test_an_order_in_english(self):
        for q, who in (("power off bvx-mcp vm", "bvx-mcp"), ("power off bvx-mcp", "bvx-mcp"), ("turn off vm bvx-testvm01", "bvx-testvm01"), ("please shut down web-front now", "web-front"),
                       ("restart web-front vm", "web-front")):
            self.assertEqual(tools._name_in_english(q), who, q)
        for q in ("restart vsphere-ui", "power off powered-on vm", "power on-demand", "restart vcenter services", "power off vm list", "shut down non-prod vm", "reboot all vms"):
            self.assertEqual(tools._name_in_english(q), "", q)
        self.assertTrue(ask(f"turn off vm {VM}")["headline"].startswith("이 서버는 읽기 전용이라 VM 전원을 켜거나 끄지 않습니다."))

    def test_there_is_said_to_be_there(self):
        out = ask(f"{STORE} 버전 알려줘")
        self.assertEqual((out["error"], out["suggested_reply"]), ("no_match", f"'{STORE}' 은(는) 이 vCenter 의 데이터스토어입니다. 이 문장에 맞는 조회는 찾지 못했습니다."))
        self.assertEqual(ask(f"{STORE} DRS 꺼줘")["headline"], "이 서버는 읽기 전용이라 아무것도 바꾸지 않습니다.")
        self.assertEqual(ask("ds-none-99 용량 알려줘")["error"], "not_found")


class TestAllBut(unittest.TestCase):
    """ "esx08 빼고 VM 목록" gave the VMs of esx08."""

    def rows(self, out):
        lines = [[c.strip() for c in line.strip("|").split("|")] for line in out["data"]["table"].split("\n")]
        return [dict(zip(lines[0], r)) for r in lines[2:]]

    def test_the_vms_of_the_others(self):
        for q in ("esx08 빼고 VM 목록", "esx08 제외하고 VM 목록 보여줘", "esx08 외의 VM 이름순으로", "esx08 에 없는 VM 목록", "esx08 말고 다른 호스트의 VM", "esx08 아닌 호스트에 있는 VM", "esx08 호스트 빼고 전체 VM",
                  "VM 목록에서 esx08 빼줘", "VMs not on esx08", "VM list except esx08", "all VMs excluding esx08", "esx08 VM 빼고", "esx08.rainbow.lab 빼고 VM 몇 대야?", "esx08 외 호스트의 VM"):
            out = whole(q)
            self.assertEqual({r["host"].split(".")[0] for r in self.rows(out)}, {"esx09", "esx10", "esx11"}, q)
            self.assertEqual(len(self.rows(out)), 141, q)
            self.assertRegex(out["headline"], r"^esx08(?:\.rainbow\.lab)? 제외 VM 141대 — ", q)
        off = whole("esx08 빼고 꺼진 VM")
        self.assertEqual({r["name"] for r in self.rows(off)}, {v["name"] for v in D.VMS if v["host"] != "host-0" and v["power"] == "POWERED_OFF"})
        self.assertEqual({r["host"].split(".")[0] for r in self.rows(whole("esx08, esx09 빼고 VM 목록"))}, {"esx10", "esx11"})
        self.assertEqual(len(self.rows(whole(f"{VM} 빼고 VM 목록"))), 187)
        self.assertEqual(len(self.rows(whole("esx08 빼고 VM 5개만"))), 5)
        self.assertEqual(whole("rainbow-cluster 빼고 VM 목록")["headline"], "rainbow-cluster 제외 VM 0대.")
        self.assertEqual(len(self.rows(whole("esx08 빼고 VM 목록", name="esx08"))), 141)                   # the model's name beside it

    def test_it_goes_on_without_it(self):
        svc = D.build(cap=2800)
        for q, page in (("esx08, esx09 빼고 VM 목록", None), ("나머지 보여줘", "16-30 of 94")):
            out = slim_result(asyncio.run(svc.query(request=q, limit=15)))
            self.assertEqual(out.get("page"), page)
            self.assertLessEqual({r["host"].split(".")[0] for r in self.rows(out)}, {"esx10", "esx11"}, q)

    def test_the_next_question_is_about_it(self):
        # "꺼진 것만" after it was of the Windows VMs asked for before it (QA r1 of #1207).
        for before in ((), ("VM 목록",)):
            for flow, n in ((("꺼진 것만 보여줘",), 47), (("총 몇 대야?",), 141), (("이름순으로",), 141), (("꺼진 것만 보여줘", "이름순으로"), 47), (("5개만",), 5)):
                svc = D.build(cap=200000)
                for q in (*before, "esx08 빼고 VM 목록", *flow):
                    out = slim_result(asyncio.run(svc.query(request=q, limit=500)))
                self.assertEqual(len(self.rows(out)), n, (before, flow))
                self.assertNotIn("esx08", {r["host"].split(".")[0] for r in self.rows(out)}, flow)
        self.assertTrue(talk("VM 목록", "esx08 빼고 VM 목록", "메모리 32GB 이상인 것만").get("error"))
        # The suspended ones came with esx08 in them (QA r2 of #1207).
        for flow, said in ((("일시 중지된 것만",), "141대 중 0대가"), (("안 켜진 것만", "이름순으로"), "141대 중 47대가"), (("안 켜진 것만", "켜진 것만"), "141대 중 94대가"), (("꺼지거나 일시 중지된 것만",), "141대 중 47대가"),
                           (("일시 중지된 것 빼고",), "141대 중 15대를")):
            self.assertIn(f"esx08 제외 VM 141대 — {said}", talk("VM 목록", "esx08 빼고 VM 목록", *flow)["headline"], flow)
        self.assertIn("141대 중 47대가", talk("esx08 빼고 VM 목록", "안 켜진 것만", "총 몇 대야?")["headline"])
        self.assertIn("141대 중 0대가", talk("esx08 빼고 VM 목록", "꺼진 것만", "일시 중지된 것만")["headline"])
        self.assertIn("141대 중 94대가", talk("esx08 빼고 VM 목록", "꺼진 것만", "일시 중지된 것과 꺼진 것 빼고")["headline"])
        for q, n in (("esx08 빼고 안 켜진 VM", 47), ("esx08 빼고 꺼진 VM 또는 일시 중지된 VM", 47), ("esx08 빼고 일시 중지된 VM", 0)):
            self.assertIn(f"esx08 제외 VM 141대 — 141대 중 {n}대가", whole(q)["headline"], q)
        for more in ({"sort": "name desc"}, {"top": 5}):
            self.assertEqual({r["host"].split(".")[0] for r in self.rows(whole("esx08 말고 esx09 VM 목록", **more))}, {"esx09"}, more)

    def test_places_with_nothing_on_them_or_not_read(self):
        def hosts(svc):
            real = svc.vim.collect_map

            async def collect_map(kind, properties):
                table = dict(await real(kind, properties))
                if any("_cluster" in v for v in table.values()):
                    table = {k: v for k, v in table.items() if not str(v.get("name")).startswith("esx09")}
                    table["host-99"] = {"name": "esx99.rainbow.lab", "_cluster": "empty-cl01"}
                return table
            svc.vim.collect_map = collect_map
        for cap in (1000, 2800):
            for who, n in (("esx08", 141), ("rainbow-cluster", None), ("empty-cl01", 188), ("esx99", 188)):
                out = ask(f"{who} 빼고 VM 목록", cap=cap, change=hosts)
                self.assertTrue(out["headline"].startswith(f"{who} 제외 VM {n or ''}"), out["headline"])
                self.assertTrue(out["headline"].endswith(" 호스트를 읽지 못한 VM 47대가 들어 있습니다."), out["headline"])
                self.assertLessEqual(wire_len(out), cap, who)
        self.assertNotIn("읽지 못한", ask(f"{VM} 빼고 VM 목록", change=hosts)["headline"])
        self.assertTrue(ask("esx98 빼고 VM 목록", change=hosts)["headline"].endswith("빼지 못한 이름: esx98."))

    def test_the_one_named_in_its_place(self):
        for q in ("esx08 말고 esx09 VM 목록", "esx08 VM 목록 말고 esx09 VM 목록"):
            out = whole(q)
            self.assertEqual({r["host"].split(".")[0] for r in self.rows(out)}, {"esx09"}, q)
            self.assertNotIn("빼지 못한", out["headline"])

    def test_what_cannot_be_left_out_is_said(self):
        for q, who in (("esx08 빼고 호스트 목록", "esx08"), ("esx08 말고 다른 호스트 목록", "esx08"), (f"{STORE} 빼고 데이터스토어 목록", STORE), (f"{STORE} 데이터스토어 빼고 VM 목록", STORE), (f"{STORE} 안 쓰는 VM", STORE),
                       ("esx99 빼고 VM 목록", "esx99"), ("esx08, esx99 빼고 VM 목록", "esx99"), ("esx08 빼고 메모리 32GB 이상인 VM 목록", "esx08"), ("esx08 빼고 스냅샷 있는 VM", "esx08")):
            out = whole(q)
            self.assertTrue(out["headline"].endswith(f" 빼지 못한 이름: {who}."), (q, out["headline"]))
            if out.get("reply"):
                self.assertTrue(out["reply"].startswith(out["headline"]), q)
        self.assertNotIn("제외 VM", whole("esx99 빼고 VM 목록")["headline"])
        self.assertIn("빼지 못한 이름: esx08.", whole("esx08 빼고 호스트 목록", name="esx08")["headline"])
        for cap in (1000, 1138, 1500, 2800):
            for q in (f"{STORE} 빼고 데이터스토어 목록", "esx08 빼고 메모리 32GB 이상인 VM 목록", "esx08 빼고 VM 목록", "esx08 빼고 호스트 목록"):
                self.assertLessEqual(wire_len(ask(q, cap=cap)), cap, (cap, q))

    def test_other_sentences_keep_their_way(self):
        for q in ("esx08 에 VM 없어?", "esx08 VM 중 꺼진 것 빼고", "esx08 VM 목록", "bvx-testvm01 말고도 esx09 에 VM 있어?", "꺼진 VM 빼고 VM 목록", "백업 제외 태그 붙은 VM", "esx08 빼고 재부팅하는 방법", "윈도우 빼고 VM 목록"):
            self.assertIsNone(C.left_out(q), q)
        self.assertEqual({r["host"].split(".")[0] for r in self.rows(whole("esx08 VM 중 꺼진 것 빼고"))}, {"esx08"})


class TestTheConversation(unittest.TestCase):
    def test_it_goes_on(self):
        self.assertEqual(talk(STATE, f"{OTHER} 데이터스토어 알려줘", "스냅샷은?").get("resolved_name"), OTHER)

    def test_the_cap_holds(self):
        for cap in (1000, 1200, 1500, 2000, 2800):
            for q in ("하드웨어 버전 11인 VM", "vmx-15 VM 목록", f"{VM} 데이터스토어 알려줘", f"{STORE} 데이터스토어 여유 공간은?", "rainbow-sr99-ds-99 데이터스토어를 쓰는 VM",
                      "하드웨어 버전 15보다 낮지 않은 VM"):
                self.assertLessEqual(wire_len(ask(q, cap=cap)), cap, (cap, q))


if __name__ == "__main__":
    unittest.main()
