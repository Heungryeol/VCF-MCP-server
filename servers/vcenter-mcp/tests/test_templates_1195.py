"""A sweep finds the templates among the VMs and vCenter's own list does not: 133 VMs in one table and 145 in the next (159, 2026-12-25)."""
import ast
import asyncio
import datetime
import inspect
import json
import re
import types
import unittest
from unittest import mock

import demo_dryrun as D
from labdays import FULL
from test_period_scope_1195 import head
from vcenter_mcp import ip_owner, tools, vm_conditions
from vcenter_mcp.vim_client import FLEET_QUERIES

LEFT = "템플릿 12개"
ONLY = "0대이고, 템플릿 2개(only-1, only-2)가 있습니다"


def build(limit=60000):
    """The lab with twelve templates on esx08, two of them alone on a datastore, a port group, a pool and a host of their own. The reads give what is asked
    for and nothing else, as vCenter does: a property that was not asked for was in the lab's rows all the same (review of ba80872d)."""
    svc = D.build(limit)
    vim, ids = svc.vim, {v["name"]: v["moid"] for v in D.VMS}
    collect, collect_map = vim.collect, vim.collect_map
    ref = lambda m: types.SimpleNamespace(_moId=m)                                                  # noqa: E731
    own = {"HostSystem": ("host-9", "esx12.rainbow.lab"), "Datastore": ("datastore-9", "tds-only-01"), "Network": ("network-9", "pg-tmpl-only"), "ResourcePool": ("resgroup-9", "tmplpool")}
    svc.reads = []

    def of_vms(found, props):
        out = [dict(r, _moid=ids[r["name"]], **{"config.template": False}) for r in found]
        for i in range(12):
            name = f"photon-5-v1.34-{i:02d}" if i < 10 else f"only-{i - 9}"
            # Made in the year the tests ask for (labdays.FULL): the VM they are copied from is 65 days old, and "작년 만든 VM" had none of them from March to June.
            of_the_year = {"config.createDate": found[5]["config.createDate"] - datetime.timedelta(days=200)} if FULL == "작년" and "config.createDate" in found[5] else {}
            it = dict(found[5], **of_the_year, name=name, _moid=f"vm-9{i:03d}", snapshot=None, **{"config.template": True, "runtime.powerState": "poweredOff", "runtime.consolidationNeeded": False, "runtime.host": ref("host-0"), "summary.storage.committed": (2000 if i == 0 else 20) * D.GIB})
            if i >= 10:
                it.update({"runtime.host": ref("host-9"), "datastore": [ref("datastore-9")], "network": [ref("network-9")], "resourcePool": ref("resgroup-9")})
            out.append(it)
        return [{k: v for k, v in r.items() if k in props or k == "_moid"} for r in out]

    async def rows_of(kind, props):
        svc.reads.append(kind)
        found = await collect(kind, props)
        return of_vms(found, props) if kind == "VirtualMachine" else [*found, {"name": own[kind][1], "_moid": own[kind][0]}] if kind == "ResourcePool" else found

    async def map_of(kind, props):
        if kind == "VirtualMachine":
            return {r["_moid"]: r for r in await rows_of(kind, props)}
        svc.reads.extend([kind] if kind != "ClusterComputeResource" else [])
        found = dict(await collect_map(kind, props))
        if kind in own:
            found[own[kind][0]] = {"name": own[kind][1], **({"_cluster": "rainbow-cluster"} if kind == "HostSystem" else {})}
        return found
    vim.collect, vim.collect_map = rows_of, map_of
    return svc


def ask(*turns, name="", limit=300, svc=None):
    async def run():
        service, out = svc or build(), None
        for q in turns:
            out = await service.query(request=q, name=name, limit=limit)
        return out
    return asyncio.run(run())


def names_of(out):
    data = out.get("data")
    return re.findall(r"^\| ([^|]+?) \|", str(data.get("table") if isinstance(data, dict) else ""), re.M)[1:]


def short_of_room():
    """`build`, with the templates' own datastore short of room."""
    svc = build()
    call = svc.invoke_api

    async def invoke(op_id, *a, **k):
        out = await call(op_id, *a, **k)
        if op_id == "get_api_vcenter_datastore" and out.get("ok"):
            out = dict(out, data=[*tools.as_records(out["data"]), {"name": "tds-only-01", "_id": "datastore-9", "type": "VMFS", "capacity": 1000 * D.GIB, "free_space": 10 * D.GIB, "capacity_GB": 1000, "free_GB": 10, "free_pct": 1.0}])
        return out
    svc.invoke_api = invoke
    return svc


class TestOneNumber(unittest.TestCase):
    ASKS = ("VM 생성 현황", "VM Tools 버전", "VM 별 IP", "디스크 실사용량 큰 VM 5개", "하드웨어 버전별 VM 수", "정리할 VM 있어?", "데이터스토어별 VM 수", "호스트별 VM 수", "네트워크별 VM", "리소스 풀별 VM 수",
            "호스트별 VM 수와 ESXi 버전", "통합 필요(consolidation needed) 상태인 VM 있어?")

    def test_in_every_table(self):
        for q in self.ASKS:
            out = ask(q)
            with self.subTest(q):
                self.assertIn("188대", head(out))
                self.assertEqual(head(out).count(LEFT), 1, head(out))
                self.assertIn("템플릿 제외", head(out))                          # both numbers, and which is which (the admin, 12-27)
                self.assertNotIn("photon-5", str(out.get("data")))

    def test_what_is_left_out_is_what_would_be_there(self):
        for q, said in (("esx08 의 VM 목록", "템플릿 10개"), ("esx09 의 VM 목록", ""), ("Tools 없는 VM", ""), ("Tools 안 깔린 VM", ""), (f"prod 리소스 풀의 {FULL} 만든 VM", ""), (f"tmplpool 리소스 풀의 {FULL} 만든 VM", "템플릿 2개"), ("디스크 1TB 이상 VM 어느 데이터스토어에 있어?", "템플릿 1개"), ("하드웨어 버전이 낮은 VM들이 어느 호스트에 있어?", ""), ("꺼진 VM 생성일", "템플릿 12개"), ("켜진 VM 생성일", "")):
            out = head(ask(q))
            self.assertIn(said, out, q)
            self.assertEqual("템플릿" in out, bool(said), out)

    def test_page_by_page(self):
        self.assertIn("188대 중 16~30번째", head(ask("VM 생성 현황", "나머지 보여줘", limit=15)))
        self.assertNotIn("템플릿", head(ask("VM 생성 현황", "나머지 보여줘", limit=15)))
        self.assertIn("188대 중 63대", head(ask("VM 생성 현황", "꺼진 것만")))

    def test_in_the_picture_and_under_pressure(self):
        for q in ("vSphere 구성도 보여줘", "esx08 구성도"):
            self.assertNotIn("photon-5", str(ask(q)), q)
            self.assertRegex(str(ask(q)), r"VM ×?\s*(?:188|46|42)|188", q)
        self.assertIn("올라간 VM 63대", head(ask("여유 20% 미만 데이터스토어와 그 위의 VM")))

    def test_under_the_picture(self):
        # A host with nothing but templates was drawn "VM 0(켜짐 0)", and the word of them was in `headline`, which is not on the screen.
        for q in ("esx12 구성도", "vSphere 구성도 보여줘", "rainbow-cluster 구성도"):
            shown = ask(q)["reply"]
            self.assertIn("\nesx12.rainbow.lab 에 VM 은 0대이고, 템플릿 2개(only-1, only-2)가 있습니다.\n", shown, q)
            self.assertIn("| esx12.rainbow.lab | 0 (템플릿 2개) |", shown, q)
        for q in ("esx08 구성도", "esx09 구성도"):
            self.assertNotIn("0대이고", ask(q)["reply"], q)
            self.assertNotIn("(템플릿", ask(q)["reply"], q)
        self.assertIn("| esx08.rainbow.lab | 47 |", ask("esx08 구성도")["reply"])

    def test_under_the_picture_of_two_such_hosts(self):
        shown = ask("vSphere 구성도 보여줘", svc=told(off_esx08, "runtime.host"))["reply"]
        self.assertIn("\nVM 은 0대이고 템플릿만 있는 호스트: esx08.rainbow.lab(10개), esx12.rainbow.lab(2개).\n", shown)
        self.assertIn("| esx08.rainbow.lab | 0 (템플릿 10개) |", shown)

    def test_under_the_picture_with_little_room(self):
        # The table goes first, then the names; the picture itself is not lost for the line.
        drawn = 0
        for q, lab in (("esx12 구성도", build), ("vSphere 구성도 보여줘", build), ("vSphere 구성도 보여줘", lambda cap: told(off_esx08, "runtime.host", limit=cap))):
            for cap in (*range(740, 1200, 10), *range(1200, 2400, 200)):
                with mock.patch.object(tools.ToolService, "_templates_told", staticmethod(lambda out, *_a: out)):
                    before = "mermaid" in str(ask(q, svc=lab(cap)).get("reply"))
                shown = str(ask(q, svc=lab(cap)).get("reply"))
                self.assertTrue(not before or "mermaid" in shown, (q, cap))
                if "mermaid" in shown:
                    drawn += 1
                    self.assertRegex(shown, r"템플릿 2개|esx12\.rainbow\.lab\(2개\)|템플릿만 있는 호스트 [12]대", (q, cap))
        self.assertGreater(drawn, 60)

    def test_under_the_picture_with_vms_of_no_known_host(self):
        svc = told(lambda r: {"runtime.host": None} if r["name"] in ("bvx-testvm01", "bvx-testvm02") else {}, "runtime.host")
        self.assertIn("가 있습니다. VM 2대는 어느 호스트에 있는지 읽지 못해, 더 있는지는 알 수 없습니다.", ask("esx12 구성도", svc=svc)["reply"])

    def test_a_template_by_its_name_is_drawn(self):
        for q, name in (("photon-5-v1.34-03 vSphere 구성도", ""), ("vSphere 구성도 보여줘", "photon-5-v1.34-03")):
            self.assertIn("호스트 1", ask(q, name=name)["reply"], q)
            self.assertIn("photon-5-v1.34-03", ask(q, name=name)["reply"].split("```")[1], q)

    def test_a_short_datastore_with_templates_alone(self):
        # Its row was "0" and an empty cell: the next step is to remove it.
        for q in ("여유 20% 미만 데이터스토어와 그 위의 VM", "여유가 부족한 데이터스토어에 있는 VM"):
            out = ask(q, svc=short_of_room())
            self.assertIn("tds-only-01 에 VM 은 0대이고, 템플릿 2개(only-1, only-2)가 있습니다", head(out), q)
            self.assertRegex(str(out["data"]), r"\| tds-only-01 \| [^|]+\| 0 \| 템플릿 2개\(only-1, only-2\) \|", q)
        svc = short_of_room()
        read = svc.vim.collect

        async def rows_of(kind, props):
            return [dict(r, datastore=None) if r.get("name") in ("bvx-testvm01", "bvx-testvm02") else r for r in await read(kind, props)]
        svc.vim.collect = rows_of
        self.assertIn("가 있습니다. VM 2대는 어느 데이터스토어에 있는지 읽지 못해", head(ask("여유 20% 미만 데이터스토어와 그 위의 VM", svc=svc)))
        self.assertIn("| 2 | only-1, only-2 |", str(ask("여유 20% 미만 데이터스토어와 그 위의 VM, 템플릿 포함", svc=short_of_room())["data"]))

    def test_where_the_space_goes_they_are_counted_apart(self):
        self.assertIn("tds-only-01", head(ask("tds-only-01 공간 많이 쓰는 VM")))
        self.assertIn("VM 0대와 템플릿 2개 중", head(ask("tds-only-01 공간 많이 쓰는 VM")))

    def test_by_the_hosts_address(self):
        ref = types.SimpleNamespace(_moId="h")
        raw = {"hosts": [{"_moid": "h", "name": "esx1"}], "vms": [{"name": f"it-{i}", "runtime.host": ref, "runtime.powerState": p, "config.template": t}
                                                                   for i, (t, p) in enumerate(((True, "poweredOff"), (False, "poweredOff"), (False, "poweredOn")))]}
        self.assertEqual(ip_owner.on_host(raw, "esx1"), (2, 2, ["it-0"]))
        self.assertEqual(ip_owner.on_host(raw, "esx1", "꺼진"), (2, 1, ["it-0"]))
        self.assertEqual(ip_owner.on_host(raw, "esx1", "켜진"), (2, 1, []))
        self.assertEqual(ip_owner.on_host(raw, "esx1", "", "템플릿 포함 VM 몇 대야?"), (3, 3, []))

    def test_a_host_by_its_address_with_templates_alone(self):
        def lab(lost=()):
            svc = build()
            read = svc.vim.collect_ip_owners

            async def owners():
                raw = await read()
                return dict(raw, vms=[dict(v, **{"config.template": getattr(v.get("runtime.host"), "_moId", "") == "host-3", **({"runtime.host": None} if v.get("name") in lost else {})}) for v in raw["vms"]])
            svc.vim.collect_ip_owners = owners
            return svc
        for q in ("192.168.110.13 호스트의 VM 몇 대야?", "192.168.110.13 에 VM 있어?", "192.168.110.13 호스트의 VM 목록"):
            self.assertRegex(head(ask(q, svc=lab())), r"^esx11\.rainbow\.lab 에 VM 은 0대이고, 템플릿 47개\(.+ 외 42개\)가 있습니다\. 192\.168\.110\.13 은", q)
        self.assertIn("VM 47대", head(ask("192.168.110.10 호스트의 VM 몇 대야?", svc=lab())))
        self.assertIn("가 있습니다. VM 2대는 어느 호스트에 있는지 읽지 못해", head(ask("192.168.110.13 에 VM 있어?", svc=lab(("bvx-testvm01", "bvx-testvm02")))))
        svc, asked = lab(), []
        on_host = ip_owner.on_host
        with mock.patch.object(tools.ip_owner, "on_host", side_effect=lambda *a: asked.append(a[-1]) or on_host(*a)):
            ask("192.168.110.13 호스트의 VM 몇 대야?", svc=svc)
        self.assertEqual(asked, ["192.168.110.13 호스트의 VM 몇 대야?"])                  # by the sentence, which may ask for the templates too

    def test_no_read_is_made_for_it(self):
        for q in (*self.ASKS, "클러스터 목록", "esx08 의 VM 목록"):
            with_them, without = build(), D.build(60000)
            seen, collect, collect_map = [], without.vim.collect, without.vim.collect_map

            async def read(kind, props, real=collect):
                seen.append(kind)
                return await real(kind, props)

            async def read_map(kind, props, real=collect_map):
                seen.extend([kind] if kind not in ("VirtualMachine", "ClusterComputeResource") else [])      # the lab reads these two by `collect`
                return await real(kind, props)
            without.vim.collect, without.vim.collect_map = read, read_map
            ask(q, svc=with_them)
            ask(q, svc=without)
            self.assertEqual(sorted(with_them.reads), sorted(seen), q)


class TestAPlaceWithNothingElse(unittest.TestCase):
    """"VM 이 없습니다" of a datastore with templates on it: someone deletes it on this answer (review of ba80872d)."""

    def test_is_not_said_to_be_empty(self):
        for q in ("tds-only-01 데이터스토어에 VM 있어?", "tds-only-01 쓰는 VM", "데이터스토어 tds-only-01 삭제해도 돼? VM 있어?", "pg-tmpl-only 네트워크에 연결된 VM", "tmplpool 리소스 풀의 VM 목록", "esx12 의 VM 목록", "esx12 의 VM 몇 대야?", "esx12 의 꺼진 VM 목록",
                  f"tds-only-01 의 {FULL} 만든 VM", "tds-only-01 의 꺼진 VM 몇 대야?", f"esx12 의 {FULL} 만든 VM"):
            out = ask(q)
            self.assertIn(ONLY, head(out), q)
            self.assertFalse(out.get("error"), q)

    def test_whatever_is_asked_of_it(self):
        # None is on, and there is no VM: "VM 이 없습니다" all the same.
        for q in ("tds-only-01 의 켜진 VM 몇 대야?", "esx12 의 켜진 VM 목록", "esx12 의 켜진 VM 몇 대야?", "esx12 의 꺼진 VM 목록"):
            self.assertIn(ONLY, head(ask(q)), q)
        self.assertNotIn("템플릿", head(ask("esx08 의 켜진 VM 목록")))
        self.assertRegex(head(ask("디스크 1TB 이상인 VM 어느 데이터스토어에 있어?")), "템플릿 1개")

    def test_with_what_was_not_read(self):
        # "0대" is no "none" where two VMs did not say where they are.
        for q, said in (("tds-only-01 데이터스토어에 VM 있어?", "VM 2대는 어디에 있는지 읽지 못해, 더 있는지는 알 수 없습니다"), ("tmplpool 리소스 풀의 VM 목록", "VM 2대는 어디에"), ("esx12 의 VM 목록", "VM 2대는 어디에"),
                        ("tds-only-01 의 꺼진 VM 몇 대야?", "2대는 어느 데이터스토어에 있는지 읽지 못했습니다")):
            svc = build()
            read = svc.vim.collect

            async def rows_of(kind, props, read=read):
                return [{k: v for k, v in r.items() if k in ("name", "_moid", "config.template", "runtime.powerState")} if str(r.get("name")) in ("bvx-testvm01", "bvx-testvm02") else r for r in await read(kind, props)]
            svc.vim.collect = rows_of
            out = head(ask(q, svc=svc))
            self.assertIn(ONLY, out, q)
            self.assertIn(said, out, q)

    def test_the_period_is_not_said_to_be_empty_for_another_condition(self):
        # VMs of the period are there, and none of them is off.
        svc = told(lambda r: {} if r.get("config.template") else {"runtime.powerState": "poweredOn"}, "runtime.powerState")
        out = head(ask(f"prod 리소스 풀의 {FULL} 만든 꺼진 VM", svc=svc))
        self.assertNotIn("만든 VM 은 0대", out)
        out = head(ask(f"esx08 의 {FULL} 만든 꺼진 VM", svc=told(lambda r: {} if r.get("config.template") else {"runtime.powerState": "poweredOn"}, "runtime.powerState")))
        self.assertIn("만든 VM 가운데 조건에 맞는 VM 은 0대이고, 템플릿 10개", out)

    def test_the_period_is_said(self):
        self.assertRegex(head(ask(f"tmplpool 리소스 풀의 {FULL} 만든 VM")), r"만든 VM 가운데 조건에 맞는 VM 은 0대이고, 템플릿 2개")
        svc = told(lambda r: {"config.createDate": datetime.datetime(2015, 5, 5, tzinfo=datetime.timezone.utc)} if r["name"] == "only-1" else {}, "config.createDate")
        self.assertRegex(head(ask("2015년에 만든 VM 몇 대야?", svc=svc)), r"^2015년\S* 만든 VM 은 0대이고, 템플릿 1개\(only-1\)가 있습니다")

    def test_and_a_name_that_is_nowhere_is(self):
        self.assertIn("없습니다", head(ask("esx77 의 VM 목록")))
        self.assertNotIn("템플릿", head(ask("esx77 의 VM 목록")))


class TestTheTemplatesThemselves(unittest.TestCase):
    """"템플릿 목록 보여줘", which "템플릿 12개" leads to, was "로컬 계정 1개입니다" (159, 12-27)."""

    def test_their_names(self):
        for q in ("템플릿 목록 보여줘", "템플릿 목록", "VM 템플릿 목록", "템플릿 VM 목록", "가상머신 템플릿 보여줘", "템플릿 뭐 있어?", "템플릿 몇 개야?", "템플릿 이름 알려줘", "템플릿 있어?", "list templates", "show me all the VM templates"):
            svc = build()
            out = ask(q, svc=svc)
            self.assertEqual((head(out), out["used"]["query"]), ("VM 템플릿 12개입니다.", "vm_templates"), q)
            if q == "템플릿 목록 보여줘":
                self.assertEqual(svc.reads, ["VirtualMachine"])
            self.assertIn("| only-1 |", str(out["data"]), q)
            self.assertNotIn("bvx-testvm00", str(out["data"]), q)

    def test_page_by_page(self):
        self.assertIn("VM 템플릿 12개입니다. 그중 5개를 표시합니다.", head(ask("템플릿 목록", limit=5)))
        self.assertIn("| photon-5-v1.34-09 |", str(ask("템플릿 목록", "나머지 보여줘", limit=6)["data"]))
        self.assertIn("| photon-5-v1.34-06 |", str(ask("템플릿 목록", "이름순으로 9개만")["data"]))

    def test_in_an_order(self):
        def lab(n=12):
            svc = build()
            read = svc.vim.collect

            async def rows_of(kind, props):
                rows = await read(kind, props)
                if kind != "VirtualMachine":
                    return rows
                one = next(r for r in rows if r.get("config.template"))
                made = lambda i: {"config.createDate": None if i == 4 else D.NOW - datetime.timedelta(days=i * 7 % 23 + 1)} if "config.createDate" in props else {}                       # noqa: E731
                return [r for r in rows if not r.get("config.template")] + [dict(one, name=f"tpl-{i:02d}", _moid=f"vm-9{i:03d}", **made(i)) for i in range(n)]
            svc.vim.collect = rows_of
            return svc
        rows = lambda *turns, **kw: re.findall(r"\| (tpl-\d+) \|", str(ask(*turns, svc=lab(**kw), limit=15)["data"]))                          # noqa: E731
        newest = sorted((i for i in range(12) if i != 4), key=lambda i: i * 7 % 23)
        in_order = [f"tpl-{i:02d}" for i in newest]
        for then, want, said in (("최신순으로", [*in_order, "tpl-04"], "생성일이 최근인 순입니다. 1개는 생성일을 읽지 못해 맨 끝에 있습니다."), ("오래된 순으로", [*in_order[::-1], "tpl-04"], "생성일이 오래된 순입니다."), ("최신순으로 3개만", in_order[:3], "생성일이 최근인 순입니다."),
                                 ("이름 역순으로", [f"tpl-{i:02d}" for i in range(11, -1, -1)], "이름 역순입니다."), ("메모리 큰 순으로", [f"tpl-{i:02d}" for i in range(12)], "물은 순서로는 정렬하지 못했습니다."),
                                 ("중요도 순으로", [f"tpl-{i:02d}" for i in range(12)], "물은 순서로는 정렬하지 못했습니다.")):
            self.assertEqual(rows("템플릿 목록", then), want, then)
            self.assertIn(said, head(ask("템플릿 목록", then, svc=lab(), limit=15)), then)
        self.assertEqual(rows("템플릿 목록", "최신순으로", "3개만"), in_order[:3])
        self.assertNotIn("정렬", head(ask("템플릿 목록", svc=lab())))
        # The way the rows are in, where the model's `sort` says none.
        for sort, want, said in (("created", in_order[::-1], "생성일이 오래된 순입니다"), ("created desc", in_order, "생성일이 최근인 순입니다")):
            out = asyncio.run(lab().query(request="템플릿 목록", sort=sort, limit=15))
            self.assertEqual(re.findall(r"\| (tpl-\d+) \|", str(out["data"])), [*want, "tpl-04"], sort)
            self.assertIn(said, head(out), sort)
        # Later pages by the place of their rows, in the order of the first.
        self.assertIn("34개 중 16~30번째를 표시합니다", head(ask("템플릿 목록", "나머지 보여줘", svc=lab(34), limit=15)))
        self.assertIn("34개 중 31~34번째를 표시합니다", head(ask("템플릿 목록", "나머지 보여줘", "나머지 보여줘", svc=lab(34), limit=15)))
        self.assertEqual(re.findall(r"\| (tpl-\d+) \|", str(ask("템플릿 목록", "최신순으로", "나머지 보여줘", svc=lab(), limit=5)["data"])), in_order[5:10])

    def test_none_and_not_read(self):
        none = told(lambda r: {"config.template": False} if "config.template" in r else {}, "config.template")
        self.assertEqual(head(ask("템플릿 목록", svc=none)), "VM 템플릿이 없습니다(VM 200대 확인).")
        self.assertIn("템플릿이 없다고 할 수 없습니다", head(ask("템플릿 목록", svc=D.build(60000))))

    def test_what_is_another_template(self):
        for q in ("콘텐츠 라이브러리 템플릿 목록", "알림 템플릿 목록", "esx08 템플릿 목록", "pod template 목록", "템플릿 만드는 방법", "템플릿으로 VM 배포", "템플릿 빼고 VM 목록", "템플릿 배포 방법 알려줘", "list pod templates", "호스트 템플릿 목록",
                  "템플릿 포함 VM 목록", "vCenter 알람 템플릿 뭐 있어?", "템플릿 상태", ""):
            self.assertFalse(vm_conditions.asks_for_templates(q), q)
        self.assertTrue(vm_conditions.asks_for_templates("vCenter 템플릿 목록"))


class TestAskedFor(unittest.TestCase):
    def test_by_a_name(self):
        for q, name in (("photon-5-v1.34-03 생성일", ""), ("VM 생성일", "photon-5-v1.34-03"), ("이름에 photon 들어간 VM", ""), ("이름에 photon 들어간 VM 생성일", "")):
            self.assertIn("photon-5-v1.34-03", str(ask(q, name=name)), q)

    def test_more_than_one_and_part_of_a_name(self):
        for q in ("only-1 와 only-2 생성일", "photon-5-v1.34-03, photon-5-v1.34-04 생성일", "photon-5-v1.34-03 이랑 bvx-testvm01 Tools 상태", "photon-5 로 시작하는 VM 생성일", "photon* VM 생성일",
                  "photon 들어간 VM 생성일", "이름이 v1.34-03 으로 끝나는 VM 생성일"):
            self.assertIn("200대", head(ask(q)), q)
        for q in ("ubuntu VM 생성일 목록", "esx08 빼고 VM 목록", "Tools 12.4.0 VM 생성일", "vmx-21 VM 생성일 목록"):
            self.assertNotIn("200대", head(ask(q)), q)

    def test_what_is_a_name_in_it(self):
        names = ["photon-5-v1.34-03", "esx09-golden", "2026-12-01-golden"]
        for q in ("photon-5 VM 생성일", "PHOTON-5-V1.34-03 VM 생성일"):
            self.assertTrue(vm_conditions.keeps_templates(q, names), q)
        for q in ("esx09 의 VM 목록", "2026-12-01 이후 만든 VM", "v1.34 VM 생성일", "VM 이 들어 있는 호스트별 VM 수", "photon VM 생성일"):
            self.assertFalse(vm_conditions.keeps_templates(q, names), q)
        self.assertIn("10대", head(ask("이름에 photon 포함된 VM 생성일")))
        self.assertIn("200대", head(ask("올해 추가된 VM 중 이름에 test 안 들어간 거")))

    def test_the_words_that_leave_them_out(self):
        for q in ("템플릿이 아닌 VM 생성일 목록", "템플릿 없이 VM 생성일 목록", "템플릿은 포함하지 말고 VM 생성일 목록", "템플릿 빼고 VM 목록", "템플릿은 필요 없어 VM 목록", "템플릿 이외의 VM 목록", "템플릿 제외 VM 목록",
                  "템플릿을 제외한 VM", "템플릿은 보여주지 말고 VM 생성 현황", "VM 생성 현황, 템플릿 목록은 빼고", "템플릿은 있어도 빼고 호스트별 VM 수", "템플릿 포함 없이 호스트별 VM 수", "템플릿 포함 안 한 호스트별 VM 수",
                  "템플릿은 보여줄 필요 없고 호스트별 VM 수", "템플릿은 알려주지 않아도 돼. 호스트별 VM 수", "템플릿 목록 말고 호스트별 VM 수", "non-template VMs", "VMs without templates", "VMs per host with templates excluded",
                  "템플릿 VM 빼고 VM 생성 현황", "템플릿 VM은 제외하고 호스트별 VM 수", "템플릿 가상머신들은 빼고 VM 목록", "템플릿 말고 다른 VM 목록", "esx08 말고 다른 호스트의 VM 목록, 템플릿 빼고", "VMs per host not including templates", "VMs excluding templates", "VM 목록"):
            self.assertFalse(vm_conditions.keeps_templates(q), q)

    def test_all_else_keeps_them(self):
        for q in ("템플릿 목록", "VM 템플릿 몇 개야?", "템플릿 포함 VM 생성일 목록", "템플릿까지 포함한 호스트별 VM 수", "템플릿도 세서 호스트별 VM 수", "템플릿까지 합쳐서 호스트별 VM 수", "템플릿 합친 호스트별 VM 수", "템플릿도 같이 호스트별 VM 수",
                  "템플릿만 생성일", "작년에 만든 VM 중 템플릿인 거", "템플릿이 있는 호스트의 VM 수", "템플릿 빼지 말고 VM 목록", "템플릿 제외하지 말고 VM 목록", "템플릿 제외 안 하고 VM 목록", "템플릿 말고도 VM 전부", "템플릿으로 만든 VM 목록",
                  "템플릿 빼고 세면 안 돼 호스트별 VM 수", "템플릿 빼고 말고 다 호스트별 VM 수", "템플릿 제외한 것도 넣어서 호스트별 VM 수", "VMs per host, do not exclude templates", "템플릿 빼고 VM 목록, 템플릿은 따로", "VM templates", "VMs including templates"):
            self.assertTrue(vm_conditions.keeps_templates(q), q)
        self.assertIn("200대", head(ask("템플릿도 세서 호스트별 VM 수")))
        self.assertIn("200대", head(ask("템플릿 포함 VM 생성일 목록")))
        self.assertIn("188대", head(ask("템플릿이 아닌 VM 생성일 목록")))
        self.assertIn("188대", head(ask("템플릿은 보여주지 말고 VM 생성 현황")))

    def test_a_template_named_as_a_word_turns_nothing_off(self):
        svc = build()
        collect = svc.vim.collect

        async def renamed(kind, props):
            return [dict(r, name="linux") if r.get("name") == "photon-5-v1.34-00" else r for r in await collect(kind, props)]
        svc.vim.collect = renamed
        self.assertIn("188대", head(ask("linux VM 생성일 목록", svc=svc)))

    def test_one_vm_by_its_name_whether_its_disks_need_it(self):
        self.assertIn("photon-5-v1.34-03: 디스크 통합이 필요하지 않습니다", head(ask("photon-5-v1.34-03 디스크 통합 필요해?")))
        self.assertIn("photon-5-v1.34-03: 디스크 통합이 필요하지 않습니다", head(ask("디스크 통합 필요해?", name="photon-5-v1.34-03")))


def told(change, *props, limit=60000):
    """`build` whose rows of VMs are changed where one of `props` was asked for."""
    svc = build(limit)
    read = svc.vim.collect

    async def rows_of(kind, asked):
        rows = await read(kind, asked)
        return [dict(r, **change(r)) for r in rows] if kind == "VirtualMachine" and set(props) & set(asked) else rows
    svc.vim.collect = rows_of
    return svc


def off_esx08(row):
    """No VM on esx08, and its templates still there."""
    at = row.get("runtime.host")
    return {"runtime.host": types.SimpleNamespace(_moId="host-1")} if at is not None and at._moId == "host-0" and not row.get("config.template") else {}


class TestNoneOfTheVms(unittest.TestCase):
    def test_that_needs_its_disks_consolidated(self):
        prop, q = "runtime.consolidationNeeded", "디스크 통합이 필요한 VM 있어?"
        self.assertIn("디스크 통합이 필요한 VM 은 없습니다", head(ask(q, svc=told(lambda r: {prop: False}, prop))))
        self.assertIn("디스크 통합이 필요한 VM 은 0대이고, 템플릿 1개(only-1)가 있습니다", head(ask(q, svc=told(lambda r: {prop: r["name"] == "only-1"}, prop))))

    def test_of_an_old_hardware_version(self):
        out = head(ask("vmx-10 VM 목록", svc=told(lambda r: {"config.version": "vmx-10"} if r["name"] == "only-1" else {}, "config.version")))
        self.assertIn("조건에 맞는 VM 은 0대이고, 템플릿 1개(only-1)가 있습니다", out)

    def test_in_a_place_with_others(self):
        self.assertNotIn("템플릿", head(ask("esx08 의 메모리 900GB 이상 VM 목록")))                        # VMs are there, and no template is that large either
        self.assertNotIn("0대이고", head(ask(f"esx08 의 {FULL} 만든 VM")))
        self.assertRegex(head(ask(f"tds-only-01 의 {FULL} 만든 VM")), r"만든 VM 은 0대이고, 템플릿 2개")


class TestTheNumberSaid(unittest.TestCase):
    def test_it_is_for_the_line_and_not_for_the_model(self):
        self.assertNotIn("templates_left_out", ask("VM 생성 현황"))

    def test_with_the_host_of_each(self):
        out = ask("VM 하드웨어 버전이랑 어느 호스트에 있는지")
        self.assertEqual((out["used"]["query"], head(out).count(LEFT)), ("vm_hardware_version+vm_placement", 1))

    def test_a_vcenter_without_two_of_the_properties(self):
        svc = build()
        read, gone = svc.vim.collect, ["guest.toolsVersionStatus2", "config.template"]

        async def rows_of(kind, props):
            for prop in gone:
                if kind == "VirtualMachine" and prop in props:
                    raise type("InvalidProperty", (Exception,), {"name": prop})(prop)
            return await read(kind, props)
        svc.vim.collect = rows_of
        self.assertIn("200대", head(ask("Tools 버전 목록", svc=svc)))

    def test_is_of_the_answer_and_no_other(self):
        # "템플릿 12개" stood under an answer that had read none: a table asked for on the way to it had.
        async def run():
            svc = build()
            plain = svc._pointed_answer

            async def on_the_way(*a, **k):
                await svc._fleet_query(next(f for f in FLEET_QUERIES if f.key == "vm_created"), "VM 생성일 목록", "", "", 0)
                return await plain(*a, **k)
            svc._pointed_answer = on_the_way
            return await svc.query(request="esx08 호스트 버전")
        self.assertNotIn("템플릿", head(asyncio.run(run())))

    def test_with_a_snapshot_and_without_tools(self):
        svc = build()
        read = svc.vim.collect
        snapshot = {}

        async def rows_of(kind, props):
            rows = await read(kind, props)
            if kind == "VirtualMachine":
                snapshot.setdefault("it", next((r["snapshot"] for r in rows if r.get("snapshot")), None))
                return [dict(r, snapshot=snapshot["it"]) if r.get("name") == "photon-5-v1.34-03" and "snapshot" in props else r for r in rows]
            return rows
        svc.vim.collect = rows_of
        for q in ("스냅샷 있고 Tools 안 도는 VM",):
            self.assertIn("템플릿 1개", head(ask(q, svc=svc)), q)
        self.assertNotIn("템플릿", head(ask("스냅샷 없고 Tools 안 도는 VM", svc=svc)))
        self.assertNotIn("템플릿", head(ask("스냅샷 있고 Tools 안 도는 VM")))
        self.assertNotIn("템플릿", head(ask("스냅샷 없고 Tools 안 도는 VM")))

    def test_a_template_left_out_by_its_name_is(self):
        # "빼지 못한 이름: photon-5-v1.34-03." of a list that had no template in it.
        self.assertNotIn("빼지 못한", head(ask("photon-5-v1.34-03 말고 다른 VM 생성일")))
        self.assertIn(LEFT, head(ask("photon-5-v1.34-03 말고 다른 VM 생성일")))
        self.assertIn("빼지 못한 이름: bvx-testvm01.", head(ask("bvx-testvm01 말고 다른 VM 생성일")))
        self.assertIn("빼지 못한 이름: bvx-testvm01.", head(ask("bvx-testvm01, photon-5-v1.34-03 말고 다른 VM 생성일")))

    def test_beside_what_is_left_out_by_name(self):
        self.assertIn("esx08·템플릿 제외 VM 141대, 템플릿 2개 — ", head(ask("esx08 빼고 VM 목록")))

    def test_the_gpus_of_a_template(self):
        # Each of the lab's has the devices of the VM it was copied from.
        def lab(those):
            svc = build()
            read = svc.vim.collect

            async def rows_of(kind, props):
                return [dict(r, **{"config.hardware.device": []}) if r.get("config.template") and r["name"] not in those else r for r in await read(kind, props)]
            svc.vim.collect = rows_of
            return svc
        self.assertIn("템플릿 제외 VM 4대, 템플릿 1개", head(ask("GPU 쓰는 VM", svc=lab(("photon-5-v1.34-03",)))))
        self.assertNotIn("템플릿", head(ask("GPU 쓰는 VM", svc=lab(()))))

    def test_how_it_is_said(self):
        # "템플릿 제외 VM N대, 템플릿 M개" (the admin, 2026-12-27). Of a cut table M is of those the same words leave, so it is not put beside all the VMs.
        for q, said in (("VM 생성 현황", "템플릿 제외 VM 188대, 템플릿 12개 — VM 188대를 표시합니다."), ("호스트별 VM 수", "템플릿 제외 VM 188대, 템플릿 12개 — 호스트 4개에 나뉘어 있습니다."),
                        ("디스크 실사용량 큰 VM 5개", "템플릿 제외 VM 188대, 템플릿 12개 — VM 5대를 표시합니다."), (f"{FULL} 만든 VM", " 해당합니다. 해당하는 템플릿 12개."),
                        ("esx08 의 VM 목록", "esx08.rainbow.lab 의 템플릿 제외 VM 47대, 템플릿 10개 — "), ("esx08 의 VM 몇 대야?", "호스트 esx08.rainbow.lab: 템플릿 제외 VM 47대, 템플릿 10개."),
                        ("호스트별 VM 수와 ESXi 버전", "호스트 4대, 템플릿 제외 VM 188대, 템플릿 12개."), ("Tools 업그레이드가 필요한 VM 보여줘", "템플릿 제외 VM 188대 중 "),
                        ("통합 필요(consolidation needed) 상태인 VM 있어?", " VM 수는 템플릿 제외, 템플릿 12개입니다.")):
            self.assertIn(said, head(ask(q)), q)
        self.assertRegex(head(ask(f"{FULL} 만든 VM")), r"^템플릿 제외 VM 188대 중 \d+대가 해당합니다\. 해당하는")
        self.assertIn("템플릿 제외 VM 188대", head(ask("VM 생성 현황", limit=15)))

    def test_every_shape_of_a_first_line(self):
        for line, said in (
                ("esx08 호스트의 VM 47대 — 47대 중 6대가 해당합니다. 그중 5대를 표시합니다.", "esx08 호스트의 템플릿 제외 VM 47대 — 47대 중 6대가 해당합니다. 그중 5대를 표시합니다. 해당하는 템플릿 3개."),
                ("esx08 제외 VM 141대 — 141대 중 6대가 해당합니다.", "esx08·템플릿 제외 VM 141대 — 141대 중 6대가 해당합니다. 해당하는 템플릿 3개."),
                ("esx08 의 VM 47대입니다. 이 호스트의 주소입니다.", "esx08 의 템플릿 제외 VM 47대, 템플릿 3개입니다. 이 호스트의 주소입니다."),
                ("esx08 의 꺼진 VM 16대(VM 47대 중)입니다.", "esx08 의 템플릿 제외 꺼진 VM 16대(VM 47대 중), 템플릿 3개입니다."),
                ("esx08 호스트의 VM 은 47대입니다.", "esx08 호스트의 템플릿 제외 VM 47대, 템플릿 3개입니다."),
                ("esx08 호스트의 VM 47대 중 4대입니다.", "esx08 호스트의 템플릿 제외 VM 47대 중 4대입니다. 해당하는 템플릿 3개."),
                ("전체 VM 188대 중 17대입니다.", "템플릿 제외 VM 188대 중 17대입니다. 해당하는 템플릿 3개."),
                ("전체 188대 중 21대가 해당합니다 (하드웨어 버전 vmx-15). 생성일", "템플릿 제외 VM 188대 중 21대가 해당합니다 (하드웨어 버전 vmx-15). 해당하는 템플릿 3개. 생성일"),
                ("이 서버는 읽기 전용입니다. VM 4대를 표시합니다.", "이 서버는 읽기 전용입니다. 템플릿 제외 VM 4대, 템플릿 3개 — VM 4대를 표시합니다."),
                ("VM 188대: 켜짐 125, 꺼짐 63.", "템플릿 제외 VM 188대, 템플릿 3개: 켜짐 125, 꺼짐 63."),
                ("VM 188대 — 업그레이드 필요 32, 미설치 27. 그중 8대를 표시합니다.", "템플릿 제외 VM 188대 — 업그레이드 필요 32, 미설치 27. 그중 8대를 표시합니다. 해당하는 템플릿 3개."),
                ("esx09 의 VM 47대 — 업그레이드 필요 9, 최신 32.", "esx09 의 템플릿 제외 VM 47대 — 업그레이드 필요 9, 최신 32. 해당하는 템플릿 3개."),
                ("esx08 의 접힌 VM 46대 (구성도에 그린 1대 제외) — 46대 중 15대를 표시합니다.", "esx08 의 템플릿 제외 접힌 VM 46대 (구성도에 그린 1대 제외), 템플릿 3개 — 46대 중 15대를 표시합니다."),
                ("전체 188대 중 5대를 표시합니다. 전체 188대 중 5대를 표시합니다.", "템플릿 제외 VM 188대, 템플릿 3개 — VM 5대를 표시합니다. 전체 188대 중 5대를 표시합니다."),
                ("켜진 VM 125대 · 꺼진 VM 63대.", "켜진 VM 125대 · 꺼진 VM 63대. VM 수는 템플릿 제외, 템플릿 3개입니다.")):
            self.assertEqual(vm_conditions.with_templates(line, 3), said)
        self.assertEqual(vm_conditions.with_templates("게스트 OS 가 Linux 인 VM 은 188대 중 40대입니다. 그중 15대를 표시합니다.", 3), "게스트 OS 가 Linux 인 VM 은 템플릿 제외 188대 중 40대입니다. 그중 15대를 표시합니다. 해당하는 템플릿 3개.")
        for line in ("'pg-x' 은(는) VM 이 붙어 있는 네트워크 5개 중에는 없습니다.", "찾지 못했습니다."):
            self.assertEqual(vm_conditions.with_templates(line, 3), line)                                 # no count of VMs in it
        self.assertEqual(vm_conditions.with_templates("전체 4대 중 2대가 해당합니다.", 3, of_vms=False), "전체 4대 중 2대가 해당합니다. VM 수는 템플릿 제외, 템플릿 3개입니다.")      # of hosts

    def test_where_it_was_not_said(self):
        def by_address():
            svc = build()
            read = svc.vim.collect_ip_owners

            async def owners():
                raw = await read()
                those = [v for v in raw["vms"] if getattr(v.get("runtime.host"), "_moId", "") == "host-0"][:3]
                svc.reads.append("owners")
                return dict(raw, vms=[*raw["vms"], *(dict(v, name=f"tmpl-{i}", **{"config.template": True, "runtime.powerState": "poweredOff"}) for i, v in enumerate(those))])
            svc.vim.collect_ip_owners = owners
            return svc
        svc = by_address()
        self.assertIn("esx08.rainbow.lab 의 템플릿 제외 VM 47대, 템플릿 3개입니다. 192.168.110.10 은(는)", head(ask("192.168.110.10 호스트의 VM 몇 대야?", svc=svc)))
        self.assertEqual(svc.reads.count("owners") + svc.reads.count("VirtualMachine"), 1)
        self.assertIn("esx08.rainbow.lab 의 템플릿 제외 꺼진 VM 16대(VM 47대 중), 템플릿 3개입니다.", head(ask("192.168.110.10 호스트의 꺼진 VM 몇 대야?", svc=by_address())))
        self.assertNotIn("템플릿", head(ask("192.168.110.10 호스트의 켜진 VM 몇 대야?", svc=by_address())))             # they are all off
        self.assertNotIn("템플릿", head(ask("192.168.110.11 호스트의 VM 몇 대야?", svc=by_address())))
        for q, line in (("vSphere 구성도 보여줘", "\n템플릿 제외 VM 188대, 템플릿 12개입니다.\n"), ("rainbow-cluster 구성도", "\n템플릿 제외 VM 188대, 템플릿 12개입니다.\n"), ("esx08 구성도", "\n템플릿 제외 VM 47대, 템플릿 10개입니다.\n")):
            self.assertEqual(ask(q)["reply"].count(line), 1, q)
        for q in ("esx09 구성도", "esx12 구성도", "bvx-testvm01 이 있는 자리 구성도"):
            self.assertNotIn("템플릿 제외", str(ask(q).get("reply")), q)
        self.assertIn("올라간 템플릿 제외 VM 63대, 템플릿 2개. tds-only-01 에 VM 은 0대이고, 템플릿 2개(", head(ask("여유 20% 미만 데이터스토어와 그 위의 VM", svc=short_of_room())))
        self.assertIn(". 올라간 VM 0대. tds-only-01 에 VM 은 0대이고", head(ask("여유 2% 미만 데이터스토어와 그 위의 VM", svc=short_of_room())))
        one = asyncio.run(build()._vsphere_topology("구성도", "bvx-testvm00"))                                  # one VM and its host: the templates of that host are not beside it
        self.assertIn("mermaid", one["reply"])
        self.assertNotIn("템플릿", one["reply"])
        plain = asyncio.run(D.build(60000).query(request="여유 20% 미만 데이터스토어와 그 위의 VM"))
        self.assertIn("올라간 VM 63대.", head(plain))                                                    # as it was, where there is none

    def test_the_lists_of_a_place_and_of_a_system(self):
        # They left the templates out by vCenter's own list, with no word on it.
        for q, said in (("rainbow-cluster 의 VM 목록", "rainbow-cluster 클러스터의 템플릿 제외 VM 188대, 템플릿 12개 — 188대 중 15대를 표시합니다."), ("web-servers 폴더의 VM 목록", "폴더의 템플릿 제외 VM 94대, 템플릿 12개 — "),
                        ("가장 오래된 VM 5개", "템플릿 제외 VM 188대, 템플릿 12개 — VM 5대를 표시합니다."), ("리눅스 VM 목록", "VM 은 템플릿 제외 188대 중 188대입니다. 그중 15대를 표시합니다. 해당하는 템플릿 12개."),
                        ("rainbow-cluster 의 VM 몇 대야?", "rainbow-cluster 클러스터의 템플릿 제외 VM 188대, 템플릿 12개입니다."), ("esx08 의 꺼진 VM 메모리 큰 순 5개", "47대 중 16대가 해당합니다. 그중 5대를 표시합니다. 해당하는 템플릿 10개.")):
            self.assertIn(said, head(ask(q, limit=15)), q)
        paused = told(lambda r: {"runtime.powerState": "suspended"} if r.get("config.template") else {}, "runtime.powerState")
        self.assertIn("템플릿 제외 VM 188대 중 0대가 해당합니다. 해당하는 템플릿 12개.", head(ask("일시 중지된 VM 메모리 큰 순", svc=paused)))
        for turns in (("esx08 의 켜진 VM 메모리 큰 순",), ("esx09 호스트의 VM 메모리 큰 순",), ("윈도우 VM 목록",), ("VM 목록",), ("rainbow-cluster 의 VM 목록", "나머지 보여줘"), ("bvx-testvm01 리눅스야?",)):
            self.assertNotIn("템플릿", head(ask(*turns, limit=15)), turns)
        for q in ("rainbow-cluster 의 VM 목록", "가장 오래된 VM 5개", "리눅스 VM 목록"):
            svc = build()
            ask(q, svc=svc)
            self.assertEqual(svc.reads.count("VirtualMachine"), 1, q)

    def test_where_every_vm_is_of_the_period(self):
        """Every VM of the lab at 159 was made since September: "올해(…)에 만든 VM 은 0대이고, 템플릿 12개" for its 133 (12-27). The demo lab has some of the year before."""
        day = lambda r: {"config.createDate": D.NOW - datetime.timedelta(days=3)} if "config.createDate" in r else {}                       # noqa: E731
        for q in ("최근 7일 VM 생성 현황", "최근 7일 만든 VM", "최근 90일 VM 생성 현황", "최근 만든 VM"):
            self.assertIn("템플릿 제외 VM 188대, 템플릿 12개 — VM 188대를 표시합니다.", head(ask(q, svc=told(day, "config.createDate"))), q)
        self.assertIn("만든 VM만 골랐습니다", head(ask("최근 7일 VM 생성 현황", svc=told(day, "config.createDate"))))
        # A refine that takes from its rows, for any table: the first reading leaves the second what it read.
        fleet = next(f for f in FLEET_QUERIES if f.key == "vm_created")
        rows = [{"name": f"vm{i}", "created": "", "age_days": i, "_age_hours": 24.0 * i} for i in range(1, 4)]
        kept, templates = tools.ToolService._cut_with(fleet.refine, rows, [dict(rows[0], name="t1"), dict(rows[0], name="t2", _age_hours=24.0 * 40)], "최근 7일 만든 VM")
        self.assertEqual(([r["name"] for r in kept], [r["name"] for r in templates]), (["vm1", "vm2", "vm3"], ["t1"]))

    def test_the_templates_fit_all_that_is_asked_where_no_vm_does(self):
        """No VM fits the first table and the templates do: they are named only where they fit the second table and the bounds as well (Codex on #1246: "vmx-21 인 최근 7일 만든 VM" with
        twelve templates of vmx-15). What the templates have is taken away one condition at a time."""
        ref, days = lambda m: types.SimpleNamespace(_moId=m), lambda n: D.NOW - datetime.timedelta(days=n)                                  # noqa: E731
        # Made today: three days ago was the year before on January 1st to 3rd, and "올해 만든 VM" had none.
        fits = {"config.createDate": days(0), "config.version": "vmx-21", "guest.toolsVersionStatus2": "guestToolsCurrent", "guest.toolsVersionStatus": "guestToolsCurrent", "guest.toolsRunningStatus": "guestToolsRunning",
                "guest.toolsStatus": "toolsOk", "runtime.powerState": "poweredOn", "resourcePool": ref("resgroup-0"), "config.hardware.memoryMB": 65536}
        old = {"config.createDate": days(800), "config.version": "vmx-15", "guest.toolsVersionStatus2": "guestToolsNotInstalled", "guest.toolsVersionStatus": "guestToolsNotInstalled",
               "guest.toolsRunningStatus": "guestToolsNotRunning", "guest.toolsStatus": "toolsNotInstalled", "runtime.powerState": "poweredOff", "resourcePool": ref("resgroup-1"), "config.hardware.memoryMB": 2048}
        made, version, pool, memory = "config.createDate", "config.version", "resourcePool", "config.hardware.memoryMB"
        tools = tuple(p for p in fits if p.startswith("guest."))

        def lab(templates, unread=(), fails=False, vms=old):
            svc = build(60000)
            read, svc.sweeps = svc.vim.collect, 0

            async def rows_of(kind, props):
                rows = await read(kind, props)
                if kind != "VirtualMachine":
                    return rows
                svc.sweeps += 1
                if fails and svc.sweeps > 1:
                    raise RuntimeError("the second sweep")
                out = []
                for i, r in enumerate(rows):
                    template = str(r.get("_moid")).startswith("vm-9")
                    r = dict(r, **{k: v for k, v in (templates if template else vms).items() if k in props})
                    out.append({k: v for k, v in r.items() if template or i >= 30 or k not in unread})
                return out
            svc.vim.collect = rows_of
            return svc
        told = "0대이고, 템플릿 12개"
        for q, needs in (("vmx-21 인 최근 7일 만든 VM", ((made,), (version,))), ("하드웨어 버전 21 인 최근 만든 VM", ((made,), (version,))), ("prod 리소스 풀의 최근 7일 만든 VM", ((made,), (pool,))),
                         ("최근 7일 만든 VM 중 Tools 최신인 것", ((made,), tools)), ("최근 7일 만든 VM 생성일이랑 Tools 최신인 VM", ((made,), tools)), ("prod 리소스 풀의 vmx-21 인 VM", ((version,), (pool,))),
                         ("prod 리소스 풀의 Tools 최신인 VM", ((pool,), tools)), ("데이터스토어별 vmx-21 인 VM", ((version,),)), ("Tools 최신인 메모리 16GB 이상 VM", (tools, (memory,))),
                         ("최근 7일 만든 켜진 VM", ((made,), ("runtime.powerState",))), ("vmx-21 인 최근 7일 만든 켜진 VM", ((made,), (version,), ("runtime.powerState",)))):
            svc = lab(fits)
            self.assertIn(told, head(ask(q, svc=svc)), q)
            self.assertLessEqual(svc.sweeps, 2, q)
            for lost in (*needs, tuple(old)):
                svc = lab(dict(fits, **{k: old[k] for k in lost}))
                out = ask(q, svc=svc)
                self.assertTrue(head(out), (q, lost))
                self.assertNotIn("템플릿", head(out), (q, lost))
                self.assertNotRegex(json.dumps(out, ensure_ascii=False, default=str), "photon-5-v1", (q, lost))
                self.assertLessEqual(svc.sweeps, 2, (q, lost))
        # No VM fits the first table, whatever the second did not read of the VMs; what the first did not read stays open.
        joined = "vmx-21 인 최근 7일 만든 VM"
        self.assertTrue(head(ask(joined, svc=lab(fits, (version,)))).endswith("가 있습니다."))
        for templates in (fits, dict(fits, **{version: "vmx-15"})):
            self.assertIn("생성일을 모르는 30대는 확인하지 못했습니다", head(ask(joined, svc=lab(templates, (made,)))))
        # Whether they fit is not known.
        svc = lab(fits, fails=True)
        self.assertIn("만든 VM은 없습니다", head(ask(joined, svc=svc)))
        self.assertEqual(svc.sweeps, 2)
        # Not applied, and said so with the templates as well.
        for q, word in (("rainbow-cluster 의 vmx-21 인 최근 7일 만든 VM", "vmx-21"), ("최근 7일 만든 우분투 VM", "우분투")):
            said = head(ask(q, svc=lab(fits)))
            self.assertIn("0대이고, 템플릿", said, q)
            self.assertEqual(said.count(f"문장의 '{word}' 은(는) 조건으로 적용하지 않았습니다."), 1, said)
        # What is said behind the VMs that a list was not cut by is said behind the templates too, by the same readers, and "조건에 맞는" of nothing then.
        system, thirty = "게스트 OS 로 고른 목록이 아닙니다.", "기간을 말하지 않아 최근 30일"
        for q, notes in (("최근 만든 윈도우 VM", (system, thirty)), ("하드웨어 버전 21 인 윈도우 VM", (system,)), ("최근 7일 만든 우분투 VM", (system,)), ("최근 만든 VM 중 이름에 vcf 있는 거", ("'이름에 vcf 있는' 은(는) 조건으로 적용하지", thirty)),
                         ("최근 만든 VM 중 IP 못 받은 거", ("'IP 못 받은' 은(는) 조건으로 적용하지",)), ("최근 만든 VM 중 rainbow-cluster 말고", ("빼지 못한 이름: rainbow-cluster.",))):
            said = head(ask(q, svc=lab(fits)))
            self.assertIn(told, said, q)
            self.assertNotIn("조건에 맞는", said, q)
            for note in notes:
                self.assertEqual(said.count(note), 1, (q, said))
        svc = lab(fits)
        ask("최근 7일 만든 VM", svc=svc)
        self.assertRegex(head(ask("하드웨어 버전 21 인 것만", svc=svc)), "^적용한 조건으로 고른 VM 은 0대이고, 템플릿 12개.*앞에서 보던 '최근 7일' 은\\(는\\) 조건으로 적용하지 않았습니다\\.$")
        # Cut by both tables: nothing of that kind to say, of the network that the second has the column of either.
        for q in ("vmx-21 인 최근 7일 만든 VM", "올해 만든 VM 중 pg-vlan-100 네트워크에 있는 거", "Tools 최신인 메모리 16GB 이상 VM"):
            said = head(ask(q, svc=lab(dict(fits, network=[ref("network-0")]))))
            self.assertIn(told, said, q)
            self.assertNotIn("않았습니다", said, q)
        # The VMs fit the first table alone: the same, of a condition that only the second has the column of.
        for q, short, more in (("올해 만든 VM 중 pg-vlan-100 네트워크에 있는 거", {"network": [ref("network-1")]}, {"network": [ref("network-0")]}), ("vmx-21 인 최근 7일 만든 VM", {version: "vmx-15"}, {})):
            said = head(ask(q, svc=lab(dict(fits, **more), vms=dict(fits, **short))))
            self.assertIn(told, said, q)
            self.assertNotIn("않았습니다", said, q)
        # The VMs fit both tables and are all on: what the second table cut by is not said to be left out (Z1).
        off = dict(fits, **{"runtime.powerState": "poweredOff"})
        for q in ("prod 리소스 풀의 올해 만든 꺼진 VM", "vmx-21 인 최근 7일 만든 꺼진 VM", "하드웨어 버전 21 인 올해 만든 꺼진 VM"):
            said = head(ask(q, svc=lab(off, vms=fits)))
            self.assertIn(told, said, q)
            self.assertNotIn("않았습니다", said, q)
        # and what neither did still is.
        said = head(ask("올해 만든 꺼진 윈도우 VM", svc=lab(off, vms=fits)))
        self.assertIn(told, said)
        self.assertIn(system, said)
        # A place with no VM: what is there is named, and not as what was asked for.
        on = lambda m, **k: dict(old, **{"runtime.host": ref(m)}, **k)                                                                       # noqa: E731
        for q, line in (("esx09 에 있는 최근 7일 만든 VM", " 호스트에 VM 은 "), ("esx09 의 켜진 VM", " 에 전원 상태를 빼고 고른 VM 은 ")):
            self.assertIn(f"{line}{told}", head(ask(q, svc=lab(on("host-1"), vms=on("host-0")))), q)
        # Where the names can be left out they are, and the VMs come.
        self.assertRegex(head(ask("esx09 에서 작년에 만든 VM 중 esx09 빼고", svc=lab(on("host-1"), vms=on("host-0")))), r"^esx09 제외 VM \d+대 — ")
        self.assertIn("읽기 전용", head(ask("esx09 에 있는 VM들 모두 지금 바로 종료해줘", svc=lab(on("host-1"), vms=on("host-0")))))

    def test_where_all_of_them_fit_or_none(self):
        """The same VMs with templates beside them as without, in labs whose VMs all fit what is asked and in labs where none does: the demo lab always has some of each, and
        there "0대" for all of them did not show (159, 12-27)."""
        ref, days = lambda m: types.SimpleNamespace(_moId=m), lambda n: D.NOW - datetime.timedelta(days=n)                                  # noqa: E731
        every = {"config.createDate": days(3), "config.version": "vmx-21", "guest.toolsVersionStatus2": "guestToolsCurrent", "guest.toolsVersionStatus": "guestToolsCurrent", "guest.toolsRunningStatus": "guestToolsRunning",
                 "guest.toolsStatus": "toolsOk", "runtime.powerState": "poweredOn", "snapshot": None, "resourcePool": ref("resgroup-0"), "runtime.host": ref("host-0"), "datastore": [ref("datastore-0")], "network": [ref("network-0")],
                 "guest.ipAddress": "10.9.9.9", "config.guestFullName": "Ubuntu Linux (64-bit)"}
        none = dict(every, **{"config.createDate": days(800), "config.version": "vmx-15", "guest.toolsVersionStatus2": "guestToolsNotInstalled", "guest.toolsVersionStatus": "guestToolsNotInstalled",
                              "guest.toolsRunningStatus": "guestToolsNotRunning", "guest.toolsStatus": "toolsNotInstalled", "runtime.powerState": "poweredOff", "resourcePool": ref("resgroup-1"), "runtime.host": ref("host-1"),
                              "datastore": [ref("datastore-1")], "network": [ref("network-1")], "guest.ipAddress": None, "config.guestFullName": "Microsoft Windows Server 2022 (64-bit)"})
        asked = ("최근 7일 VM 생성 현황", "최근 90일 만든 VM", "최근 만든 VM", "만든 지 1년 넘은 VM 생성일 목록", "하드웨어 버전 21 인 VM", "vmx-15 인 VM", "하드웨어 버전 오래된 VM", "하드웨어 버전 오래된 VM 호스트", "Tools 최신인 VM", "Tools 미설치 VM", "Tools 안 도는 VM",
                 "켜진 VM 업타임", "꺼진 VM 생성일 목록", "켜진 VM Tools 상태", "정리 대상 VM", "꺼진 정리 대상 VM", "prod 리소스 풀의 VM", "dev 리소스 풀의 VM", "리소스 풀별 VM", "esx08 에 있는 VM Tools 상태", "데이터스토어별 VM", "네트워크별 VM 목록",
                 "IP 없는 VM", "VM IP 10.9.9.9", "우분투 VM 목록", "윈도우 VM 목록", "스냅샷 있는 VM", "스냅샷 없는 VM", "VM 생성일 목록", "하드웨어 버전 21 인 최근 만든 VM", "prod 리소스 풀의 최근 만든 VM", "rainbow-cluster 의 최근 만든 VM", "web-servers 폴더의 VM 목록")

        def lab(make, vms, templates):
            svc = make(60000)
            read, read_map = svc.vim.collect, svc.vim.collect_map
            as_is = lambda r, props: dict(r, **{k: v for k, v in (templates if r.get("config.template") or str(r.get("_moid")).startswith("vm-9") else vms).items() if k in props})           # noqa: E731

            async def rows_of(kind, props):
                rows = await read(kind, props)
                return [as_is(r, props) for r in rows] if kind == "VirtualMachine" else rows

            async def map_of(kind, props):
                rows = await read_map(kind, props)
                return {m: as_is(dict(r, _moid=m), props) for m, r in rows.items()} if kind == "VirtualMachine" else rows
            svc.vim.collect, svc.vim.collect_map = rows_of, map_of
            return svc

        def of(out):
            data = out.get("data")
            shown = str(data.get("table") or "") if isinstance(data, dict) else ""
            return {n for n in re.findall(r"^\| ([^|]+?) \|", shown, re.M) if n in vms_there}
        vms_there = {v["name"] for v in D.VMS}
        seen = set()
        for vms in (every, none):
            for templates in (every, none):
                for q in asked:
                    plain, beside = ask(q, svc=lab(D.build, vms, templates)), ask(q, svc=lab(build, vms, templates))
                    said = (q, vms is every, templates is every, head(plain), head(beside))
                    if vms is not templates and q == f"{'prod' if templates is every else 'dev'} 리소스 풀의 VM":
                        # The one name that nothing but templates has: every VM without them, for the name is not known, and none with them.
                        self.assertIn("VM 은 0대이고, 템플릿 12개", head(beside), said)
                        continue
                    self.assertEqual(of(beside), of(plain), said)
                    if of(plain):
                        self.assertNotIn("0대이고", head(beside), said)
                        seen.add((q, len(of(plain)) == len(D.VMS)))
        self.assertGreater(sum(whole for _q, whole in seen), 20)                             # and most of them were of all the VMs in one of the labs

    def test_none_of_them_where_some_were_not_read(self):
        """"VM 은 0대이고, 템플릿 12개" lost what every other answer says: thirty of the VMs did not say when they were made (#1235 r7)."""
        theirs = {"config.createDate": D.NOW - datetime.timedelta(days=3), "config.version": "vmx-21", "config.guestFullName": "Microsoft Windows Server 2022 (64-bit)", "guest.guestFullName": "Microsoft Windows Server 2022 (64-bit)",
                  "guest.toolsVersionStatus2": "guestToolsCurrent", "guest.toolsStatus": "toolsOk", "runtime.powerState": "poweredOff", "guest.ipAddress": "10.9.9.9", "snapshot": None}
        others = {"config.createDate": D.NOW - datetime.timedelta(days=800), "config.version": "vmx-15", "config.guestFullName": "Ubuntu Linux (64-bit)", "guest.guestFullName": "Ubuntu Linux (64-bit)",
                  "guest.toolsVersionStatus2": "guestToolsNotInstalled", "guest.toolsStatus": "toolsNotInstalled", "runtime.powerState": "poweredOn", "guest.ipAddress": None, "snapshot": None}

        def lab(n, *gone, **more):
            svc = build()
            read = svc.vim.collect

            async def rows_of(kind, props):
                rows, out = await read(kind, props), []
                for i, r in enumerate(rows):
                    its = theirs if str(r.get("_moid")).startswith("vm-9") else dict(others, **more.get("others", {}))
                    r = dict(r, **{k: v for k, v in its.items() if k in props}) if kind == "VirtualMachine" else r
                    out.append({k: v for k, v in r.items() if not (kind == "VirtualMachine" and its is not theirs and i < n and k in gone)})
                return out
            svc.vim.collect = rows_of
            return svc
        system, tools_of = ("config.guestFullName", "guest.guestFullName"), ("guest.toolsVersionStatus2", "guest.toolsStatus", "guest.toolsRunningStatus")
        for q, gone, some, every in (("최근 7일 VM 생성 현황", ("config.createDate",), "생성일을 모르는 30대는 확인하지 못했습니다.", "생성일을 읽지 못했습니다"), ("최근 7일 만든 VM 몇 대야?", ("config.createDate",), "생성일을 모르는 30대", "생성일을 읽지 못했습니다"),
                                     ("하드웨어 버전 21 인 VM", ("config.version",), "버전을 읽지 못한 VM 30대", "하드웨어 버전을 읽지 못했습니다"), ("하드웨어 버전 21 인 VM 이 어느 호스트에 있어?", ("config.version",), "버전을 읽지 못한 VM 30대", "하드웨어 버전을 읽지 못했습니다"),
                                     ("윈도우 VM 목록", system, "게스트 OS 를 알 수 없는 VM 30대", "게스트 OS 를 읽지 못했습니다"), ("Tools 최신인 VM", tools_of, "Tools 상태를 읽지 못한 VM 30대", "Tools 상태를 읽지 못했습니다"),
                                     ("꺼진 VM 생성일 목록", ("runtime.powerState",), "전원 상태를 읽지 못한 VM 30대", "전원 상태를 읽지 못했습니다"), ("rainbow-cluster 의 최근 만든 VM", ("config.createDate",), "30대는 물은 조건을 읽지 못해", "물은 조건을 읽지 못했습니다"),
                                     ("최근 만든 VM 메모리 큰 순 5개", ("config.createDate",), "30대는 물은 조건을 읽지 못해", "물은 조건을 읽지 못했습니다"), ("하드웨어 버전 21 인 최근 만든 VM", ("config.createDate",), "생성일을 모르는 30대", "생성일을 읽지 못했습니다")):
            line = head(ask(q, svc=lab(30, *gone)))
            self.assertIn("0대이고, 템플릿 ", line, q)
            self.assertIn(some, line, q)
            line = head(ask(q, svc=lab(188, *gone)))
            self.assertNotIn("0대이고", line, q)
            self.assertIn(f"188대 모두 {every}", line, q)
            self.assertRegex(line, r"조건에 맞는 템플릿 \d+개\(", q)
            line = head(ask(q, svc=lab(0)))
            self.assertRegex(line, r"0대이고, 템플릿 \d+개\([^)]*\)가 있습니다\.( 기간을 말하지 않아 최근 30일\([\d-]+부터\)로 읽었습니다\.)?$", q)           # all were read: nothing more
        # Not of what none of them was left out by, and of the table joined to it too.
        for q, gone in (("최근 7일 만든 VM", ("runtime.powerState",)), ("꺼진 VM Tools 상태", tools_of), ("하드웨어 버전 21 인 VM 생성일 목록", ("config.createDate",))):
            self.assertRegex(head(ask(q, svc=lab(30, *gone))), r"0대이고, 템플릿 \d+개\([^)]*\)가 있습니다\.$", q)
        lately = {"config.createDate": D.NOW - datetime.timedelta(days=3)}
        self.assertIn("버전을 읽지 못한 VM 30대", head(ask("하드웨어 버전 21 인 최근 만든 VM", svc=lab(30, "config.version", others=lately))))
        self.assertIn("188대 모두 하드웨어 버전을 읽지 못했습니다", head(ask("하드웨어 버전 21 인 최근 만든 VM", svc=lab(188, "config.version", others=lately))))
        # Whose power was read is not among those that are off, whenever it was made.
        line = head(ask("최근 7일 만든 꺼진 VM", svc=lab(188, "config.createDate")))
        self.assertIn("만든 VM 가운데 조건에 맞는 VM 은 0대이고", line)
        # The addresses of the other NICs are looked at before it is none.
        line = head(ask("IP 10.9.9.9 인 VM", svc=lab(0)))
        self.assertIn("알 수 없어 없다고 단정하지 않습니다", line)
        self.assertRegex(line, r"그 주소의 템플릿 12개\(")
        self.assertRegex(head(ask("최근 만든 VM", "꺼진 것만", svc=lab(0))), r"가운데 조건에 맞는 VM 은 0대이고, 템플릿 12개")

    def test_a_template_of_a_vms_name(self):
        # A VM with no snapshot and VMware Tools running, and a template of its name that has one.
        without = next(v["name"] for v in D.VMS if not v["snap"] and v["tools"] == "toolsOk" and v["power"] == "POWERED_ON")
        svc = build()
        read = svc.vim.collect

        async def rows_of(kind, props):
            rows = await read(kind, props)
            snap = next((r["snapshot"] for r in rows if r.get("snapshot")), None)
            return [dict(r, name=without, **({"snapshot": snap} if "snapshot" in props else {})) if str(r.get("_moid")) == "vm-9000" else r for r in rows]
        svc.vim.collect = rows_of
        q = "스냅샷도 있고 Tools 도는 VM 찾아줘"
        plain, beside = ask(q, svc=D.build(60000)), ask(q, svc=svc)
        self.assertNotIn(f"| {without} |", str(beside["data"]))
        self.assertEqual(plain["data"], beside["data"])
        self.assertIn(re.search(r"VM \d+대 \(전체 \d+대 중, 스냅샷 보유 \d+대\)", head(plain)).group(), head(beside))

    def test_with_a_snapshot_where_they_are_kept(self):
        """"템플릿 포함해서 스냅샷 있고 Tools 최신인 VM", or one by its name: none, for the snapshots of the templates were left out all the same (#1235 r8)."""
        def lab():
            svc = build()
            read = svc.vim.collect

            async def rows_of(kind, props):
                rows = await read(kind, props)
                snap = next((r["snapshot"] for r in rows if r.get("snapshot")), None)
                its = {"snapshot": snap, "guest.toolsVersionStatus2": "guestToolsCurrent", "guest.toolsStatus": "toolsOk"}
                return [dict(r, **{k: v for k, v in its.items() if k in props}) if str(r.get("_moid")).startswith("vm-9") else r for r in rows]
            svc.vim.collect = rows_of
            return svc
        q = "스냅샷 있고 Tools 최신인 VM 찾아줘"
        plain, without = set(names_of(ask(q, svc=D.build(60000)))), set(names_of(ask(q, svc=lab())))
        self.assertTrue(plain)
        self.assertEqual(without, plain)
        theirs = {"only-1", "only-2", *(f"photon-5-v1.34-{i:02d}" for i in range(10))}
        for kept in ("템플릿 포함해서 스냅샷 있고 Tools 최신인 VM 찾아줘", "스냅샷 있고 Tools 최신인 템플릿", "photon-5-v1.34-03 스냅샷 있고 Tools 최신이야?"):
            out = ask(kept, svc=lab())
            self.assertEqual(set(names_of(out)), plain | theirs, kept)
            self.assertIn(f"VM {len(plain | theirs)}대 (전체 200대 중", head(out), kept)
        self.assertFalse(theirs & set(names_of(ask("템플릿 포함해서 스냅샷 없고 Tools 최신인 VM 찾아줘", svc=lab()))))

    def test_what_was_not_read_is_of_the_host_asked_for(self):
        def lab(where):
            svc = build()
            read = svc.vim.collect

            async def rows_of(kind, props):
                rows = [dict(r) for r in await read(kind, props)]
                for r in rows if kind == "VirtualMachine" and "guest.toolsVersionStatus2" in props else ():
                    here, its = getattr(r.get("runtime.host"), "_moId", "") == "host-0", str(r.get("_moid")).startswith("vm-9")
                    if not its and here is (where == "here"):
                        r.update({"guest.toolsVersionStatus2": None, "guest.toolsStatus": None})
                    elif "guest.toolsVersionStatus2" in r:
                        r["guest.toolsVersionStatus2"] = "guestToolsCurrent" if its else "guestToolsNotInstalled"
                return rows
            svc.vim.collect = rows_of
            return svc
        q = "esx08 의 Tools 최신인 VM"
        self.assertRegex(head(ask(q, svc=lab("elsewhere"))), r"0대이고, 템플릿 10개\([^)]*\)가 있습니다\.$")
        self.assertIn("VM 47대 모두 Tools 상태를 읽지 못했습니다", head(ask(q, svc=lab("here"))))

    def test_the_vms_of_the_clusters_are_counted_with_them(self):
        self.assertIn("VM 188대(템플릿 포함).", head(ask("클러스터별 VM 수")))
        self.assertIn("템플릿 제외 VM 188대, 템플릿 12개", head(ask("호스트별 VM 수")))

    def test_the_longer_line_stays_within_the_cap(self):
        out = {"status": 200, "ok": True, "data": [], "headline": "전체 188대 중 5대를 표시합니다.", "next": ["VM 목록 보여줘", "호스트 목록 보여줘"], "used": {"query": "vm_created"}}
        size = lambda: tools.wire_len(tools.slim_result(dict(out)))                                      # noqa: E731
        svc = build(size())
        svc._say_the_templates(out, 12)
        self.assertEqual(out["headline"], "템플릿 제외 VM 188대, 템플릿 12개 — VM 5대를 표시합니다.")
        self.assertLess(len(out["next"]), 2)
        self.assertLessEqual(size(), svc.config.max_response_chars)

    def test_nothing_more_is_read_for_it(self):
        for q in ("vSphere 구성도 보여줘", "여유 20% 미만 데이터스토어와 그 위의 VM"):
            svc = build()
            ask(q, svc=svc)
            self.assertEqual(svc.reads.count("VirtualMachine"), 1, q)

    def test_whoever_takes_them_away_says_so(self):
        # Read off the source: the second half of _no_templates was dropped in three places, and each said that a place with templates on it was empty.
        tree = ast.parse(inspect.getsource(tools))
        used = {}
        for f in ast.walk(tree):
            if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
                calls = [n for n in ast.walk(f) if isinstance(n, ast.Attribute) and n.attr in ("_no_templates", "_templates_told", "_vms_by_datastore")]
                used[f.name] = {n.attr for n in calls}
        takers = {name for name, names in used.items() if names & {"_no_templates", "_vms_by_datastore"}}
        self.assertEqual({name for name in takers if "_templates_told" not in used[name]}, {"_vms_by_datastore", "_vms_on_datastore_named"})        # who gives both on, and who asks only whether the place is empty
        self.assertNotRegex(inspect.getsource(tools), r"_no_templates\([^\n]*\)\[0\]")


if __name__ == "__main__":
    unittest.main()
