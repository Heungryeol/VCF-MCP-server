"""The VMs of a place the sentence names (vm_scope), and VCF's end of support (vcf_eos). 2026-12-24.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vm_scope_1224
"""
import asyncio
import os
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import demo_dryrun as D                                          # noqa: E402
from test_vc_negate_1213 import KB_DIR, ask, ask_with_kb, source           # noqa: E402
from vcenter_mcp import vcf_eos as E, vm_scope as S              # noqa: E402
from vcenter_mcp.tools import slim_result, wants_kb, wire_len    # noqa: E402

JOINTS = ("에서", "의", "에 있는", "안의")
OFF, ON = [v for v in D.VMS if v["power"] == "POWERED_OFF"], [v for v in D.VMS if v["power"] == "POWERED_ON"]
CONDITIONS = {"꺼진": lambda v: v in OFF, "켜진": lambda v: v in ON, "안 켜진": lambda v: v in OFF, "일시 중지된": lambda v: False, "윈도우": lambda v: False, "우분투": lambda v: True,
              "메모리 16GB 이상인": lambda v: v["mem_mib"] >= 16384, "": lambda v: True}
SNAPSHOTS = {"스냅샷 있는": lambda v: v["snap"], "스냅샷 없는": lambda v: not v["snap"]}
PLACES = {"rainbow-cluster": ("클러스터", lambda v: True), "dev": ("리소스 풀", lambda v: v["pool"] == "resgroup-1"), "batch-01": ("폴더", lambda v: v["host"] == "host-1"),
          "web-servers": ("폴더", lambda v: v["host"] in ("host-0", "host-1")), "rainbow-dc": ("데이터센터", lambda v: True)}




class TestTheVmsOfAPlace(unittest.TestCase):
    def check(self, place, label, inside, words, fits):
        there = [v for v in D.VMS if inside(v)]
        n = sum(1 for v in there if fits(v))
        for joint in JOINTS:
            q = " ".join(f"{place} {joint} {words} VM 목록".split())
            out = ask(q)
            self.assertTrue(out["headline"].startswith(f"{place} {label}의 VM {len(there)}대 — {len(there)}대 중 "), (q, out["headline"]))
            self.assertIn(f"{n}대가 해당합니다" if n != len(there) else "대를 표시합니다", out["headline"], q)
            self.assertEqual(out["resolved_name"], place, q)
            rows = str(out["data"])
            for v in D.VMS:
                if f"| {v['name']} |" in rows:
                    self.assertTrue(inside(v) and fits(v), (q, v["name"]))

    def test_every_place_and_condition(self):
        for place, (label, inside) in PLACES.items():
            for words, fits in {**CONDITIONS, **(SNAPSHOTS if label != "클러스터" else {})}.items():
                self.check(place, label, inside, words, fits)

    def test_a_host_and_a_datastore_keep_the_other_condition(self):
        store, on_it = "rainbow-sr01-ds-01", lambda v: v["ds"] == "datastore-1"
        for words in ("윈도우", "메모리 16GB 이상인"):
            self.check(store, "데이터스토어", on_it, words, CONDITIONS[words])
            head = ask(f"esx08 의 {words} VM 목록")["headline"]
            on_host = [v for v in D.VMS if v["host"] == "host-0"]
            self.assertTrue(head.startswith(f"esx08.rainbow.lab 호스트의 VM 47대 — 47대 중 {sum(map(CONDITIONS[words], on_host))}대가 해당합니다"), head)
        self.check(store, "데이터스토어", on_it, "스냅샷 있는", SNAPSHOTS["스냅샷 있는"])
        # These were read already, or say that they are not narrowed: as they were.
        self.assertTrue(ask("esx08 의 꺼진 VM 목록")["headline"].startswith("esx08.rainbow.lab 의 VM 47대 — 47대 중 16대"))
        self.assertEqual(ask(f"{store} 에 있는 켜진 VM 목록")["headline"], "전체 188대 중 32대가 해당합니다. 그중 15대를 표시합니다.")
        self.assertIn("rainbow-cluster 로 좁히지 않고", ask("rainbow-cluster 의 스냅샷 없는 VM")["headline"])

    def test_counts_and_more_conditions(self):
        off = len(OFF)
        self.assertEqual(ask("rainbow-cluster 의 꺼진 VM 몇 대야?")["headline"], f"rainbow-cluster 클러스터의 VM 188대 중 {off}대입니다.")
        both = sum(1 for v in OFF if v["mem_mib"] >= 16384)
        self.assertIn(f"188대 중 {both}대가 해당합니다", ask("rainbow-cluster 클러스터에서 메모리 16GB 이상인 꺼진 VM 목록")["headline"])
        self.assertEqual(ask("mgmt-cluster 에서 꺼진 VM 목록")["headline"], "mgmt-cluster 클러스터에 VM 이 없습니다(VM 188대 확인).")

    def test_a_name_nothing_has_is_the_whole_list_and_says_so(self):
        # It may be the default domain's own name, which only the gateway knows: "없습니다" was the answer to "ks-m01 의 VM 목록" (review of 708f7a0e).
        for words, n in (("꺼진", len(OFF)), ("안 켜진", len(OFF)), ("켜진", len(ON)), ("메모리 16GB 이상인", sum(v["mem_mib"] >= 16384 for v in D.VMS)), ("", 0)):
            for place in ("ks-none-01", "ks-m01", "ks-mgmt"):
                out = ask(" ".join(f"{place} 의 {words} VM 목록".split()))
                self.assertIn(f"188대 중 {n}대가 해당합니다" if n else "전체 188대 중 15대를 표시합니다.", out["headline"], (place, words))
                self.assertTrue(out["headline"].endswith(f"'{place}' 은(는) 이름을 찾지 못해 조건으로 적용하지 않았습니다 — 이 vCenter 전체입니다."), out["headline"])
        for q in ("ks-m01 도메인의 꺼진 VM", "ks-m01 의 꺼진 VM 몇 대야?", "ks-m01 의 윈도우 VM 목록", "ks-m01 에서 스냅샷 있는 VM 목록"):
            self.assertIn("'ks-m01' 은(는) ", ask(q)["headline"], q)
        # Of a kind it is said to be, or of a host's shape, there is none.
        self.assertIn("이름의 클러스터가 없습니다", ask("ks-none-01 클러스터의 꺼진 VM")["headline"])
        self.assertIn("이름의 호스트가 없습니다", ask("esx99 에서 꺼진 VM 목록")["headline"])
        self.assertIn("이름의 호스트가 없습니다", ask("esx99 에서 스냅샷 있는 VM 목록")["headline"])

    def test_this_vcenters_own_name(self):
        for host, name in (("ks-vcs9-mgmt.rainbow.lab", "ks-vcs9-mgmt"), ("ks-vcs9-mgmt.rainbow.lab", "ks-vcs9-mgmt.rainbow.lab"), ("ks-vcs9-mgmt", "ks-vcs9-mgmt.lab")):
            out = ask(f"{name} 에서 꺼진 VM 목록", change=lambda svc: setattr(svc.config, "vc_host", host))
            self.assertEqual(out["headline"], ask("꺼진 VM 목록")["headline"], (host, name))
        # Reached by its address, its name is not known here.
        out = ask("ks-vcs9-mgmt 에서 꺼진 VM 목록", change=lambda svc: setattr(svc.config, "vc_host", "10.0.0.10"))
        self.assertIn(f"188대 중 {len(OFF)}대가 해당합니다", out["headline"])

    def test_the_place_lifted_into_the_name_argument(self):
        def named(q, name, host="10.0.0.10"):
            svc = D.build(2800)
            svc.config.vc_host = host
            return slim_result(asyncio.run(svc.query(request=q, name=name, limit=15)))
        # What `name` holds is looked for as an object, and there is none: said, as before. Not the whole vCenter's list.
        for q in ("ks-none-01 에서 꺼진 VM 목록", "ks-none-01 의 VM 목록 보여줘"):
            self.assertEqual(named(q, "ks-none-01")["headline"], "'ks-none-01' 이라는 이름의 객체가 없습니다. 이름을 확인해 주세요.", q)
        # This vCenter's own name is no missing object.
        self.assertEqual(named("ks-vcs9-mgmt 의 꺼진 VM 목록", "ks-vcs9-mgmt", "ks-vcs9-mgmt.rainbow.lab")["headline"], ask("꺼진 VM 목록")["headline"])
        self.assertTrue(named("rainbow-cluster 에서 꺼진 VM 목록", "rainbow-cluster")["headline"].startswith("rainbow-cluster 클러스터의 VM "))

    @staticmethod
    def lost(kind, change):
        """An inventory whose rows of `kind` are what `change` makes of them, by both reads."""
        def patch(svc):
            rows, table = svc.vim.collect, svc.vim.collect_map

            async def collect(k, props):
                got = await rows(k, props)
                return change([dict(r) for r in got]) if k == kind else got

            async def collect_map(k, props):
                got = await table(k, props)
                if k != kind:
                    return got
                return {r.pop("_moid"): r for r in change([dict(r, _moid=m) for m, r in got.items()])}
            svc.vim.collect, svc.vim.collect_map = collect, collect_map
        return patch

    def test_not_read_is_not_none(self):
        def gone(_rows):
            raise RuntimeError("no permission")
        self.assertIn("폴더 이름을 다 읽지 못했고 나머지에서는 찾지 못해 조건으로 적용하지 않았습니다", ask("ks-none-01 의 VM 목록", change=self.lost("Folder", gone))["headline"])
        self.assertIn("없다고 할 수 없습니다", ask("ks-none-01 폴더의 VM 목록", change=self.lost("Folder", gone))["headline"])
        self.assertIn("폴더 이름은 다 읽지 못해, 같은 이름이 더 있는지는", ask("dev 의 꺼진 VM 목록", change=self.lost("Folder", gone))["headline"])
        some = self.lost("VirtualMachine", lambda rows: [dict(r, parent=None) if i < 3 else r for i, r in enumerate(rows)])
        self.assertIn("3대는 어느 폴더에 있는지 읽지 못했습니다", ask("web-servers 폴더의 VM 목록", change=some)["headline"])
        no_config = self.lost("VirtualMachine", lambda rows: [{k: v for k, v in r.items() if k not in ("snapshot", "config.version")} if i in (1, 4) else r for i, r in enumerate(rows)])
        for words in ("있는", "없는"):
            self.assertIn("2대는 물은 조건을 읽지 못해 뺐습니다", ask(f"dev 의 스냅샷 {words} VM 목록", change=no_config)["headline"])

    def test_a_step_up_that_was_not_read_is_not_an_empty_place(self):
        # Someone deletes a cluster on "VM 이 없습니다" (review of 708f7a0e, P2-3).
        cases = {"mgmt-cluster 의 VM 목록": (("HostSystem", lambda rows: [dict(r, _cluster="") for r in rows]), ("HostSystem", lambda rows: [])),
                 "esx08 의 메모리 16GB 이상인 VM 목록": (("HostSystem", lambda rows: []),),
                 "empty-01 폴더의 VM 목록": (("Folder", lambda rows: [dict(r, parent=D.Ref(r["_moid"])) if r["name"] != "empty-01" else r for r in rows]),
                                        ("Folder", lambda rows: [dict(r, parent=None) if r["name"] != "empty-01" else r for r in rows]),
                                        ("Folder", lambda rows: [r for r in rows if r["name"] != "vm"]))}
        real = D.Vim.collect

        async def with_an_empty_folder(vim, kind, props, *more):
            rows = await real(vim, kind, props, *more)
            return rows + [{"name": "empty-01", "_moid": "group-v50", "parent": D.Ref("group-v3")}] if kind == "Folder" else rows
        D.Vim.collect = with_an_empty_folder
        try:
            self.assertEqual(ask("empty-01 폴더의 VM 목록")["headline"], "empty-01 폴더에 VM 이 없습니다(VM 188대 확인).")
            for q, ways in cases.items():
                for kind, change in ways:
                    head = ask(q, change=self.lost(kind, change))["headline"]
                    self.assertNotRegex(head, r"VM 이 없습니다|호스트가 없습니다", (q, kind))
                    self.assertRegex(head, r"확인하지 못했습니다|없다고 할 수 없습니다", (q, kind))
        finally:
            D.Vim.collect = real

    def test_a_folder_that_holds_datacenters(self):
        def in_a_folder(svc):
            rows = svc.vim.collect

            async def collect(kind, props):
                got = await rows(kind, props)
                if kind == "Folder":
                    return got + [{"name": "seoul", "_moid": "group-d5", "parent": D.Ref("group-d1")}, {"name": "ds-pod01", "_moid": "group-p7", "parent": D.Ref("group-s4")}]
                return [dict(r, parent=D.Ref("group-d5")) for r in got] if kind == "Datacenter" else got
            svc.vim.collect = collect
        self.assertTrue(ask("seoul 폴더의 꺼진 VM 목록", change=in_a_folder)["headline"].startswith(f"seoul 폴더의 VM 188대 — 188대 중 {len(OFF)}대"))
        # A datastore cluster comes with the folders and holds no VM.
        self.assertIn("조건으로 적용하지 않았습니다", ask("ds-pod01 의 VM 목록", change=in_a_folder)["headline"])

    def test_two_of_one_name_are_counted_together_and_said(self):
        pools = self.lost("ResourcePool", lambda rows: [dict(r, name="dev") if r["name"] == "lab" else r for r in rows])
        head = ask("dev 의 꺼진 VM 목록", change=pools)["headline"]
        self.assertTrue(head.startswith(f"dev 리소스 풀의 VM {sum(v['pool'] != 'resgroup-0' for v in D.VMS)}대"), head)
        self.assertIn("이름이 dev 인 리소스 풀가 2개라 합쳐서 셌습니다".replace("풀가", "풀이"), head)
        clusters = self.lost("ClusterComputeResource", lambda rows: [dict(r, name="rainbow-cluster") for r in rows])
        self.assertIn("이름이 rainbow-cluster 인 클러스터가 2개라 합쳐서", ask("rainbow-cluster 의 꺼진 VM 목록", change=clusters)["headline"])
        hosts = self.lost("HostSystem", lambda rows: [dict(r, name="esx08.other.lab") if str(r.get("name")).startswith("esx09") else r for r in rows])
        self.assertIn("이름이 esx08 인 호스트가 2개라 합쳐서", ask("esx08 의 메모리 16GB 이상인 VM 목록", change=hosts)["headline"])

    def test_a_vm_of_that_name_is_the_vms_own_question(self):
        self.assertNotIn("조건으로 적용하지", str(ask("bvx-testvm00 의 꺼진 VM").get("headline")))

    def test_the_hosts_are_read_once(self):
        reads = []

        def counted(svc):
            rows, table = svc.vim.collect, svc.vim.collect_map

            async def collect(kind, props):
                reads.append(kind)
                return await rows(kind, props)

            async def collect_map(kind, props):
                reads.append(kind)
                return await table(kind, props)
            svc.vim.collect, svc.vim.collect_map = collect, collect_map
        ask("rainbow-cluster 의 꺼진 VM 목록", change=counted)
        for kind in ("HostSystem", "Folder", "ResourcePool", "Datacenter", "Datastore", "Network"):
            self.assertEqual(reads.count(kind), 1, (kind, reads))

    def test_the_same_name_twice(self):
        def twins(svc):
            read = svc.vim.collect

            async def collect(kind, props):
                rows = await read(kind, props)
                return rows + [{"name": "dev", "_moid": "group-v99", "parent": None}] if kind == "Folder" else rows
            svc.vim.collect = collect
        out = ask("dev 의 꺼진 VM 목록", change=twins)
        self.assertIn("리소스 풀·폴더에 모두 있습니다", out["headline"])
        self.assertTrue(ask("dev 리소스 풀의 메모리 16GB 이상인 VM 목록", change=twins)["headline"].startswith("dev 리소스 풀의 VM 63대"))

    def test_what_is_not_applied_is_said(self):
        for q in ("rainbow-cluster 의 Tools 꺼진 VM", "rainbow-cluster 의 꺼진 VM 삭제해줘"):
            self.assertIn("'rainbow-cluster' 은(는) 조건으로 적용하지 않았습니다 — 이 vCenter 전체입니다.", ask(q)["headline"], q)
        for q in ("VM 목록 보여줘", "꺼진 VM 목록", "esx08 의 Tools 꺼진 VM", "bvx-testvm01 의 스냅샷 있는 VM"):
            self.assertNotIn("조건으로 적용하지 않았습니다", str(ask(q).get("headline")), q)

    def test_left_as_it_was(self):
        for q in ("클러스터의 VM 목록", "우리 의 VM 목록", "vSphere-8 의 VM 목록", "rainbow-cluster 빼고 VM 목록", "VM 목록", "꺼진 VM 목록", "rainbow-cluster 정보", "rainbow-cluster 의 호스트 목록",
                  "rainbow-cluster 의 꺼진 VM 켜는 방법", "rainbow-cluster 의 안 켜지는 VM", "rainbow-cluster 에서 CPU 사용률 높은 VM", "윈도우 의 VM 목록", ""):
            scope = S.asked(q)
            self.assertTrue(scope is None or not scope.sure, q)
        self.assertIsNone(S.asked("rainbow-cluster 의 꺼진 VM 켜는 방법"))
        out = ask("ks-vcs9-mgmt 의 VM 목록", change=lambda svc: setattr(svc.config, "vc_host", "ks-vcs9-mgmt.rainbow.lab"))
        self.assertEqual(out["headline"], ask("VM 목록")["headline"])                 # the vCenter's own name

    def test_the_turns_after_it(self):
        svc = D.build(2800)

        def say(q):
            return slim_result(asyncio.run(svc.query(request=q, limit=15)))
        say("web-servers 폴더의 VM 목록")
        self.assertIn("web-servers 폴더의 VM 94대 — 94대 중 16~30번째", say("나머지 보여줘")["headline"])
        off = sum(1 for v in OFF if v["host"] in ("host-0", "host-1"))
        self.assertIn(f"94대 중 {off}대가 해당합니다", say("꺼진 것만 보여줘")["headline"])
        out = say("메모리 큰 순으로")
        self.assertTrue(out["headline"].startswith("web-servers 폴더의 VM 94대"))
        sizes = [float(r.split("|")[4]) for r in out["data"]["table"].splitlines()[2:] if r.startswith("|")]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertEqual(say("VM 목록 보여줘")["headline"], "전체 188대 중 15대를 표시합니다.")

    def test_only_right_after_it(self):
        def last(*chat):
            svc = D.build(2800)
            for q in chat:
                out = slim_result(asyncio.run(svc.query(request=q, limit=15)))
            return out
        place, alone = "web-servers 폴더의 VM 목록", ask("꺼진 VM 만 보여줘")["headline"]
        for between in ("VM 목록 보여줘", "호스트 목록 보여줘", "데이터스토어 목록 보여줘", "esx08 정보", "rainbow-sr01-ds-01 여유 공간은?", "vSphere 구성도 그려줘"):
            for q in ("꺼진 것만", "이름순으로", "용량 큰 순으로", "꺼진 VM 만 보여줘"):
                self.assertNotIn("web-servers", str(last(place, between, q).get("headline")), (between, q))
        for q in ("vCenter 전체에서 꺼진 VM 만 보여줘", "전체 VM 중 꺼진 VM 만 보여줘", "모든 꺼진 VM 만 보여줘"):
            self.assertEqual(last(place, q)["headline"], alone, q)
        there = [v for v in D.VMS if v["host"] in ("host-0", "host-1")]
        for q, fits in (("꺼진 것만", lambda v: v in OFF), ("그 중 꺼진 것만 보여줘", lambda v: v in OFF), ("이 중 꺼진 VM", lambda v: v in OFF), ("메모리 16GB 이상인 것만", lambda v: v["mem_mib"] >= 16384),
                        ("스냅샷 있는 것만", lambda v: v["snap"]), ("윈도우만", lambda v: False)):
            self.assertIn(f"web-servers 폴더의 VM 94대 — 94대 중 {sum(map(fits, there))}대가 해당합니다", last(place, q)["headline"], q)
        self.assertIn("94대 중 10대를 표시합니다", last(place, "10개만")["headline"])
        self.assertIn("web-servers 폴더의 VM 94대", last(place, "나머지 보여줘", "꺼진 것만")["headline"])

    def test_what_this_host_is_after_it(self):
        def last(*chat):
            svc = D.build(2800)
            for q in chat:
                out = slim_result(asyncio.run(svc.query(request=q, limit=15)))
            return out
        self.assertEqual(last("esx08 의 메모리 16GB 이상인 VM 목록", "이 호스트 상태").get("resolved_name"), "esx08.rainbow.lab")
        # The cluster is no VM, and "이 클러스터" is not the one shown before it.
        self.assertEqual(last("esx08 호스트 정보", "mgmt-cluster 의 꺼진 VM 목록", "이 클러스터 HA 상태").get("error"), "no_previous_object")
        self.assertNotEqual(last("rainbow-cluster 의 꺼진 VM 목록", "이 VM 상태").get("resolved_name"), "rainbow-cluster")

    def test_under_a_small_cap(self):
        for cap in (800, 1000, 1500):
            for q in ("rainbow-cluster 의 꺼진 VM 목록", "rainbow-cluster 의 Tools 꺼진 VM", "ks-none-01 의 VM 목록"):
                self.assertLessEqual(wire_len(ask(q, cap=cap)), cap, (cap, q))

    @unittest.skipUnless(os.path.isdir(KB_DIR), "no KB bundles")
    def test_with_the_documents_loaded(self):
        for q in ("rainbow-cluster 에서 안 켜진 VM 목록", "batch-01 의 안 켜진 VM"):
            self.assertNotEqual(source(ask_with_kb(q)), "kb", q)
        for q in ("안 켜진 VM 있으면 알려줘", "안 켜진 VM 있으면 보여줘"):
            self.assertFalse(wants_kb(q), q)
            self.assertIn("전체 188대 중 63대가 해당합니다", ask_with_kb(q)["headline"], q)

    def test_no_reader_runs_away(self):
        for q in ("a-1" * 50 + " 의 " + "VM " * 40, "esx08 의 " + "꺼진 " * 60 + "VM", "x-" * 75 + " 에서 VM", "가" * 150):
            start = time.perf_counter()
            S.asked(q), S.place_beside_vms(q), E.releases(q)
            self.assertLess(time.perf_counter() - start, 1.0, q[:30])


COLUMNS = {"메모리 큰 순": ("memory_GiB", lambda v: -v["mem_mib"]), "메모리 작은 순으로": ("memory_GiB", lambda v: v["mem_mib"]), "CPU 많은 순으로": ("cpu_count", lambda v: -v["cpu"]), "용량 큰 순으로 보여줘": ("used_GB", lambda v: -v["committed"]),
           "이름순": ("name", lambda v: v["name"].lower()), "메모리 큰 순서대로": ("memory_GiB", lambda v: -v["mem_mib"]), "메모리 많은 순으로 정렬해줘": ("memory_GiB", lambda v: -v["mem_mib"]),
           "오래된 순으로": ("created", lambda v: v["created"].date())}


def table(out):
    lines = [[c.strip() for c in r.strip("|").split("|")] for r in out["data"]["table"].splitlines() if r.startswith("|")]
    return [dict(zip(lines[0], r)) for r in lines[2:]]


class TestTheOrder(unittest.TestCase):
    """"꺼진 VM 메모리 큰 순": the power state was kept and the order went without a word (12-24)."""
    BY_NAME = {v["name"]: v for v in D.VMS}

    def check(self, q, fits, by, column):
        shown = table(ask(q))
        want = sorted((by(v) for v in D.VMS if fits(v)))[:len(shown)]
        self.assertTrue(shown and all(fits(self.BY_NAME[r["name"]]) for r in shown), q)
        self.assertEqual([by(self.BY_NAME[r["name"]]) for r in shown], want, q)
        self.assertIn(column, shown[0], q)

    def test_with_a_power_state(self):
        for words, (column, by) in COLUMNS.items():
            for state, fits in (("꺼진", lambda v: v in OFF), ("켜진", lambda v: v in ON), ("안 켜진", lambda v: v in OFF), ("실행 중이 아닌", lambda v: v in OFF)):
                self.check(f"{state} VM {words}", fits, by, column)
        self.check("메모리 큰 순으로 꺼진 VM 보여줘", lambda v: v in OFF, COLUMNS["메모리 큰 순"][1], "memory_GiB")
        self.check("powered off VMs by memory", lambda v: v in OFF, COLUMNS["메모리 큰 순"][1], "memory_GiB")
        self.assertIn("188대 중 0대가 해당합니다", ask("일시 중지된 VM 메모리 큰 순")["headline"])
        self.assertTrue(ask("꺼진 VM 메모리 큰 순")["headline"].endswith("메모리가 큰 순입니다."))

    def test_of_a_place_and_of_all(self):
        for words in ("메모리 큰 순", "CPU 많은 순으로", "용량 큰 순으로 보여줘", "오래된 순으로"):
            column, by = COLUMNS[words]
            self.check(f"esx08 의 꺼진 VM {words}", lambda v: v in OFF and v["host"] == "host-0", by, column)
            self.check(f"rainbow-cluster 의 꺼진 VM {words}", lambda v: v in OFF, by, column)
            self.check(f"rainbow-sr01-ds-01 의 켜진 VM {words}", lambda v: v in ON and v["ds"] == "datastore-1", by, column)
        for words in ("CPU 많은 순으로", "용량 큰 순으로 보여줘", "이름순"):
            self.check(f"VM {words}", lambda v: True, COLUMNS[words][1], COLUMNS[words][0])

    def test_what_was_not_read_is_last_and_said(self):
        # Reversed with the rest, the VMs nothing was read of led "메모리가 큰 순입니다" (QA of 0b88dc3e).
        blank = {"메모리 큰 순": ("config.hardware.memoryMB", "memory_GiB", "메모리를"), "CPU 많은 순": ("config.hardware.numCPU", "cpu_count", "CPU 수를"),
                 "용량 큰 순": ("summary.storage.committed", "used_GB", "디스크 사용량을"), "최신순": ("config.createDate", "created", "생성일을"), "메모리 작은 순": ("config.hardware.memoryMB", "memory_GiB", "메모리를")}
        gone = {v["name"] for v in D.VMS[::7]}
        for words, (field, column, said) in blank.items():
            def lose(svc, field=field):
                read = svc.vim.collect

                async def collect(kind, *rest):
                    rows = await read(kind, *rest)
                    return [dict(r, **{field: None}) if r.get("name") in gone and field in r else r for r in rows or []]
                svc.vim.collect = collect
            for place, fits in (("", lambda v: v in OFF), ("esx08 의 ", lambda v: v in OFF and v["host"] == "host-0")):
                out = ask(f"{place}꺼진 VM {words}", change=lose)
                last = sum(1 for v in D.VMS if fits(v) and v["name"] in gone)
                self.assertTrue(last)
                self.assertIn(f"{last}대는 {said} 읽지 못해 맨 끝에 있습니다", out["headline"], words)
                shown = [r[column] for r in table(out)]
                self.assertEqual(shown, sorted(shown, key=lambda x: (not x, 0)), (place, words))
                self.assertTrue(shown[0], (place, words))
        self.assertNotIn("맨 끝", ask("꺼진 VM 메모리 큰 순")["headline"])

    def test_the_day_a_vm_was_made_is_the_users(self):
        # 20:00 UTC is the next morning in Seoul; every other answer says so (review of 0b88dc3e).
        # Counted from today as the lab's own are: written as 12-24, they were no longer the newest from 12-27 on.
        seoul = timezone(timedelta(hours=9))
        yesterday = datetime.now(seoul).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
        late = {name: (yesterday + timedelta(minutes=m)).astimezone(timezone.utc) for name, m in (("ks-llmtest3win", 300), ("ks-llmtest4win", 360), ("bvx-testvm00", -1))}
        day, before = f"{yesterday:%Y-%m-%d}", f"{yesterday - timedelta(days=1):%Y-%m-%d}"

        def made(svc):
            read = svc.vim.collect

            async def collect(kind, *rest):
                return [dict(r, **{"config.createDate": late[r["name"]]}) if r.get("name") in late and "config.createDate" in r else r for r in await read(kind, *rest) or []]
            svc.vim.collect = collect
        for q, first in (("VM 최신순", [("ks-llmtest4win", day), ("ks-llmtest3win", day), ("bvx-testvm00", before)]),):
            self.assertEqual([(r["name"], r["created"]) for r in table(ask(q, change=made))[:3]], first, q)
        for q in ("꺼진 VM 생성일 오래된 순", "꺼진 VM 생성일 오름차순"):
            days = [r["created"] for r in table(ask(q))]
            self.assertEqual(days, sorted(days), q)

    def test_a_word_said_over_and_over_is_answered_at_once(self):
        # 36 times "VM" held the event loop, and with it the whole gateway, for seconds.
        for q in ("VM " * 36, "꺼진 " + "VM " * 30 + "목록"):
            began = time.perf_counter()
            S.asked(q), S.ordered(q), S.plain_list(q)
            self.assertLess(time.perf_counter() - began, 0.5)

    def test_a_pool_whose_parent_was_not_read_is_not_elsewhere(self):
        row = {"resourcePool": SimpleNamespace(_moId="resgroup-9")}
        above = {"resgroup-9": ("pool", "resgroup-8")}
        self.assertIsNone(S.placed("dev", "pool", frozenset({"resgroup-1"}), above).holds(row))                                 # resgroup-8 was not read
        self.assertFalse(S.placed("dev", "pool", frozenset({"resgroup-1"}), {"resgroup-9": ("pool", "domain-c8")}).holds(row))      # a cluster's root pool

    def test_the_first_few_of_an_order(self):
        big = COLUMNS["메모리 큰 순"][1]
        for q in ("꺼진 VM 메모리 큰 순 상위 3개", "메모리 큰 꺼진 VM 3개", "꺼진 VM 중 메모리 가장 큰 것 3개", "꺼진 VM 메모리 상위 3개", "꺼진 VM 메모리 할당량 큰 순 3개"):
            self.check(q, lambda v: v in OFF, big, "memory_GiB")
            self.assertEqual(len(table(ask(q))), 3, q)
        for q in ("메모리 큰 VM 5개", "제일 메모리 큰 VM 3개", "메모리가 가장 큰 VM 3개"):
            self.check(q, lambda v: True, big, "memory_GiB")
        self.check("rainbow-cluster 에서 메모리 큰 꺼진 VM 3개", lambda v: v in OFF, big, "memory_GiB")
        self.check("CPU 많은 꺼진 VM 5개", lambda v: v in OFF, COLUMNS["CPU 많은 순으로"][1], "cpu_count")

    def test_the_oldest_first_and_since_when_they_are_off(self):
        rows = [r["created"] for r in table(ask("꺼진 VM 생성일 오래된 순"))]
        self.assertEqual(rows, sorted(rows))
        out = ask("꺼진 VM 꺼진 지 오래된 순")
        self.assertIn(S.UNSORTED, out["headline"])
        self.assertNotIn("생성일", out["headline"])

    def test_what_they_use_is_operations(self):
        for q in ("켜진 VM 메모리 사용량 높은 순", "켜진 VM CPU 많이 쓰는 순", "VM CPU 사용량 높은 순으로"):
            self.assertEqual(ask(q).get("error"), ask("켜진 VM CPU 사용률 높은 순").get("error"), q)
            self.assertEqual(ask(q).get("error"), "not_available_yet", q)
        self.assertNotIn("error", ask("VM 디스크 사용량 높은 순"))
        # How to see it is a question for the documents, which Operations does not have (QA of 894f3e42).
        for q in ("VM CPU 사용량 높은 순으로 보는 방법 알려줘", "VM 메모리 사용량 높은 순으로 정렬하는 방법", "VM CPU 사용량 높은 순으로 보려면 어떻게 해?"):
            self.assertNotEqual(ask(q).get("error"), "not_available_yet", q)

    def test_an_order_right_under_a_list_of_all(self):
        def talk(*turns):
            svc = D.build(2800)
            for q in turns:
                out = slim_result(asyncio.run(svc.query(request=q, limit=15)))
            return out
        self.assertEqual(talk("꺼진 VM 목록", "메모리 큰 순으로")["data"], ask("꺼진 VM 메모리 큰 순")["data"])
        self.assertEqual(talk("꺼진 VM 목록", "호스트 목록", "메모리 큰 순으로").get("error"), "no_match")

    def test_under_a_name_nothing_has(self):
        head = ask("ks-m01 의 꺼진 VM 메모리 큰 순")["headline"]
        self.assertIn("메모리가 큰 순입니다. 'ks-m01' 은(는) 이름을 찾지 못해", head)

    def test_an_order_no_column_has_is_said(self):
        for q in ("꺼진 VM 중요도 순으로", "VM 우선순위 순으로", "꺼진 우분투 VM 메모리 큰 순"):
            self.assertIn(S.UNSORTED, ask(q)["headline"], q)
        for q in ("꺼진 VM 목록", "VM 목록 보여줘", "꺼진 VM 메모리 큰 순", "VM 메모리 큰 순"):
            self.assertNotIn(S.UNSORTED, ask(q)["headline"], q)

    def test_the_sentences_left_as_they_were(self):
        for q in ("VM 메모리 큰 순", "꺼진 VM 생성일 순으로", "꺼진 VM CPU 사용률 높은 순", "VM 메모리 사용률 높은 순", "스냅샷 있는 VM 메모리 큰 순", "윈도우 VM 메모리 큰 순", "꺼진 VM 순차적으로 켜는 방법", "꺼진 VM 목록", "VM by name", ""):
            self.assertIsNone(S.ordered(q), q)

    def test_the_turns_after_it(self):
        svc = D.build(2800)

        def say(q):
            return slim_result(asyncio.run(svc.query(request=q, limit=15)))
        say("VM 목록 보여줘")
        first, second = say("꺼진 VM 메모리 큰 순"), say("나머지 보여줘")
        sizes = [float(r["memory_GiB"]) for r in table(first) + table(second)]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        out = say("켜진 것만")
        self.assertIn("125대가 해당합니다", out["headline"])
        self.assertIn("메모리가 큰 순입니다", out["headline"])
        # A list asked for in between is the one refined, not the place's before it.
        say("rainbow-cluster 의 켜진 VM 목록")
        say("VM 목록 보여줘")
        self.assertNotIn("rainbow-cluster", say("꺼진 것만 보여줘")["headline"])


NINE, FIVE = "2031-06-17", "2027-10-11"


class TestTheEndOfVcf(unittest.TestCase):
    def test_nine_as_a_whole_is_an_estimate_and_the_minor_releases_end_before_it(self):
        for q in ("VCF 9 지원 종료일", "VCF 9.x 지원 종료일", "VCF 9 EOS", "VCF 9 EOL 언제야?", "VCF 9 언제까지 지원돼?", "VMware Cloud Foundation 9 지원 종료일", "VCF 9 일반 지원 종료일은 언제인가요?", "VCF 9 지원종료일", "VCF 9 언제까지 써도 돼?", "VCF 9 언제까지 쓸 수 있어?",
                  "vcf9 지원 종료일", "VCF 지원 종료일"):
            out = ask(q)
            # Both in the first line: "2031" read alone is "fine until then".
            self.assertEqual(out["headline"], f"VCF 9.x 전체의 지원 종료(End of Service)는 {NINE} 로 예상됩니다(확정일이 아닌 예상). 지금 쓰는 마이너 버전(9.0·9.1)의 지원은 그보다 먼저 끝납니다.", q)
            self.assertIn("ESXi 9.0 의 날짜 2027-11-12, ESXi 9.1 의 날짜 2028-08-12 — ESXi 의 날짜이고 VCF 9.0·9.1 자체의 날짜가 아닙니다", out["reply"], q)
            self.assertIn("출처: Broadcom VCF 블로그 2025-07-16", out["reply"], q)
            self.assertIn("https://blogs.vmware.com/cloud-foundation/2025/07/16/", out["reply"], q)
        english = ask("when does VCF 9 support end")["headline"]
        self.assertIn(f"estimated to reach End of Service on {NINE} (an estimate, not a set date). The minor releases in use, 9.0 and 9.1, end before that", english)

    def test_a_minor_release_is_never_given_the_estimate(self):
        for q, minor, day in (("VCF 9.0 지원 종료일", "9.0", "2027-11-12"), ("VCF 9.1 지원 종료일 알려줘", "9.1", "2028-08-12"), ("VCF 9.0.2 지원 종료일", "9.0", "2027-11-12"), ("VCF 9.0 EOS", "9.0", "2027-11-12")):
            reply = ask(q)["reply"]
            self.assertNotIn("2031", reply, q)
            self.assertIn(f"VCF {minor} 자체의 지원 종료일은 확인된 근거가 없어 답하지 않습니다. ESXi {minor} 의 날짜는 {day} 입니다.", reply, q)
        self.assertNotIn("2031", ask("VCF 9.0 과 5.2 지원 종료일 비교해줘")["reply"])
        self.assertNotRegex(ask("VCF 9.2 지원 종료일")["reply"], r"20\d\d-\d\d-\d\d")

    def test_only_what_has_a_source(self):
        self.assertIn(f"VCF 5.2.x 의 지원 종료(End of Service)는 {FIVE} 입니다. 출처: Broadcom KB 456708", ask("VCF 5.2 지원 종료일")["reply"])
        self.assertIn("5.0·5.1 의 날짜는 근거 문서를 찾지 못해", ask("VCF 5 지원 종료일")["reply"])
        for q in ("VCF 4.5 지원 종료일", "VCF 5.1 지원 종료일", "VCF 4.x 언제까지 지원돼?"):
            reply = ask(q)["reply"]
            self.assertIn("근거 문서가 없어 답하지 않습니다", reply, q)
            self.assertNotRegex(reply, r"20\d\d-\d\d-\d\d", q)
        both = ask("VCF 지원 종료일")["reply"]
        self.assertTrue(NINE in both and FIVE in both)

    def test_the_sentences_that_are_not_it(self):
        for q in ("VCF 9 와 ESXi 9 지원 종료일", "VCF Operations 9 지원 종료일", "VCF 9 NSX 지원 종료일", "VCF 9 라이선스 만료일", "VCF 9 업그레이드 방법", "vSphere 9 지원 종료일", "ESXi 9.1 지원 종료일", "지원 종료일 알려줘",
                  "VCF 9 지원 종료된 호스트 있어?", "이 환경 VCF 지원 종료일", "VCF 9 지원 종료되면 어떻게 돼?", "VCF 9 지원 하드웨어", "VCF 10 지원 종료일", ""):
            self.assertIsNone(E.answer(q), q)

    def test_nsx_4_and_aria_8_18_are_rows_of_the_same_kb(self):
        for q, said in (("NSX 4.2 지원 종료일", "VMware NSX 4.x"), ("NSX 4 EOS", "VMware NSX 4.x"), ("NSX 4.1 지원 종료 공지", "VMware NSX 4.x"), ("Aria Operations 8.18 지원 종료일", "VMware Aria Operations 8.18.x"),
                        ("vROps 8.18 지원 종료일", "VMware Aria Operations 8.18.x"), ("Aria Automation 8.18 지원 종료일", "VMware Aria Automation 8.18.x"), ("Aria Operations for Logs 8.18 지원 종료일", "VMware Aria Operations for Logs 8.18.x")):
            headline = ask(q)["headline"]
            self.assertTrue(headline.startswith(said), (q, headline))
            self.assertIn(FIVE, headline, q)
            self.assertNotIn("다른 릴리스", ask(q)["reply"], q)
        # No release, or only the major one: the row, and that the table has no other.
        for q in ("NSX 지원 종료일", "Aria Operations 8 지원 종료일"):
            self.assertIn("다른 릴리스의 날짜는 그 표에 없어 적지 않았습니다", ask(q)["reply"], q)

    def test_a_release_that_is_no_row_of_it_is_given_no_date(self):
        for q in ("NSX 9 지원 종료일", "NSX 3.2 지원 종료일", "NSX 3.2 와 4.2 지원 종료일", "NSX-T 3.2 지원 종료일", "NSX-T 지원 종료일", "Aria Operations 8.12 지원 종료일", "Aria Operations for Networks 6 지원 종료일",
                  "Aria Automation 8.18 과 8.12 지원 종료일", "NSX 4.2 Edge 지원 종료일", "NSX 4.2 라이선스 만료일", "NSX 4.2 업그레이드 방법", "NSX 4.2 와 vSphere 8 지원 종료일", "NSX ALB 지원 종료일", "VMware Tools 지원 종료일"):
            self.assertIsNone(E.answer(q), q)
            self.assertFalse(E.asks(q), q)


if __name__ == "__main__":
    unittest.main()
