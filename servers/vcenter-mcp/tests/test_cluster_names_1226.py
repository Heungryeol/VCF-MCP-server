"""The hosts of a cluster whose name has no "cluster" in it: "ks-mgmt-cl01 호스트 목록" was every host of the vCenter, with no word of the name (R8-1)."""
import asyncio
import dataclasses
import unittest

import demo_dryrun as D
from test_period_scope_1195 import head, rows
from vcenter_mcp.pointing import cluster_hosts_asked, only_an_order
from vcenter_mcp.tools import cluster_hosts_headline


def build(a="ks-m01-cl01", b="ks-mgmt-cl01", unread=(), vm="", folder=""):
    """The lab with esx08-10 in `a` and esx11 in `b`. `reads`: the kinds that were read."""
    svc = D.build(60000)
    vim, names = svc.vim, {"rainbow-cluster": a, "mgmt-cluster": b}
    collect, collect_map, builds, info = vim.collect, vim.collect_map, vim.collect_host_builds, vim.collect_host_info
    svc.reads = []

    def of(r):
        return {"esx08": a, "esx09": a, "esx10": a, "esx11": b}.get(str(r.get("name") or "").split(".")[0], "")

    def read(kind):
        svc.reads.append(kind)
        if kind in unread:
            raise RuntimeError("no permission")

    async def rows_of(kind, props):
        read(kind)
        found = await collect(kind, props)
        if kind == "VirtualMachine" and vm:
            return [dict(r, name=vm) if r.get("name") == "bvx-testvm01" else r for r in found]
        if kind == "Folder" and folder:
            return [dict(r, name=folder) if r.get("name") == "web-servers" else r for r in found]
        return [dict(r, name=names.get(r["name"], r["name"])) for r in found] if kind == "ClusterComputeResource" else found

    async def map_of(kind, props):
        read(kind)
        found = await collect_map(kind, props)
        return {m: dict(r, _cluster=of(r)) for m, r in found.items()} if kind == "HostSystem" else found

    async def info_of():
        got = await info()
        return dict(got, clusters={m: names.get(n, n) for m, n in got["clusters"].items()}, hosts=[dict(h, parent=D.Ref("domain-c9" if of(h) == b else "domain-c8")) for h in got["hosts"]])

    async def builds_of():
        return [dict(r, cluster=of(r) or r.get("cluster")) for r in await builds()]
    vim.collect, vim.collect_map, vim.collect_host_builds, vim.collect_host_info = rows_of, map_of, builds_of, info_of
    return svc


def ask(*turns, name="", svc=None, **lab):
    async def run():
        service, out = svc or build(**lab), None
        for q in turns:
            out = await service.query(request=q, name=name if q is turns[-1] else "", limit=15)
        return out
    return asyncio.run(run())


def hosts(out):
    return {str(r.get("name")).split(".")[0] for r in rows(out)}


class TestTheHostsOfACluster(unittest.TestCase):
    ASKS = ("{} 호스트 목록", "{}의 호스트 목록", "{} 에 있는 호스트 버전", "{} 에서 실행 중인 호스트 버전", "{} 실행 중인 호스트 빌드", "{} ESXi 호스트 버전 알려줘", "{}호스트목록", "{} 에 속한 호스트 목록",
            "{}에 포함된 호스트 버전이랑 빌드", "{} 호스트 몇 대야?", "{} 클러스터 호스트 목록")

    def test_are_its_own(self):
        for a, b in (("ks-m01-cl01", "ks-mgmt-cl01"), ("PROD", "Lab2"), ("01-prod-cl05", "dc1.ks-prod-cl07")):
            for asks in self.ASKS:
                for cluster, own in ((a, {"esx08", "esx09", "esx10"}), (b, {"esx11"}), (b.lower(), {"esx11"})):
                    q = asks.format(cluster)
                    if "클러스터" in q and "-cl" in cluster:
                        continue                           # the older rules' own ("ks-mgmt-cl01 클러스터 호스트 목록")
                    with self.subTest(q=q):
                        out = ask(q, a=a, b=b)
                        self.assertEqual(hosts(out), own)
                        self.assertIn(b if own == {"esx11"} else a, head(out))
                        self.assertNotIn("찾지 못", head(out))

    def test_what_is_known_of_them(self):
        # The versions were the answer, and the CPU, the memory and the VMs were gone.
        for q in ("PROD 호스트 정보", "PROD 의 호스트 상세 정보 보여줘", "PROD 에 있는 호스트 상세"):
            out = ask(q, a="PROD", b="Lab2")
            self.assertRegex(head(out), r"^PROD 클러스터의 호스트 3대 — CPU 평균 \d+%, 메모리 평균 \d+%, VM \d+대", q)
            self.assertTrue(out["reply"].startswith(head(out)), q)
            self.assertNotIn("esx11", str(out), q)

    def test_the_table_that_has_what_is_asked(self):
        for q, table in (("PROD 호스트 버전 정보", "builds"), ("PROD 호스트 상세 목록", "builds"), ("PROD 호스트 빌드 번호 알려줘", "builds"), ("PROD 호스트 정보 좀 보여줘", "info"), ("PROD 호스트 있어?", "builds")):
            self.assertEqual(cluster_hosts_asked(q), ("PROD", table), q)

    def test_with_the_name_the_model_gives(self):
        for q in ("호스트 목록", "ks-mgmt-cl01 호스트 목록", "실행 중인 호스트 버전", "ESXi 호스트 버전"):
            self.assertEqual(hosts(ask(q, name="ks-mgmt-cl01")), {"esx11"}, q)
        for q, name in (("ks-mgmt-cl01 호스트 목록", "ks-m01-cl01"), ("ks-mgmt-cl01 호스트 버전", "esx08")):
            self.assertNotEqual((ask(q, name=name).get("used") or {}).get("query"), "cluster_hosts", (q, name))

    def test_what_comes_next_is_of_them(self):
        self.assertIn("esx11", str(ask("ks-mgmt-cl01 호스트 목록", "그 호스트 버전")["data"]))
        self.assertIn("ThinkSystem", head(ask("Lab2 호스트 정보", "그 호스트 정보", b="Lab2")))
        for first in ("ks-mgmt-cl01 호스트 목록", "ks-mgmt-cl01 호스트 정보"):
            self.assertIn("ks-mgmt-cl01 클러스터의 VM", head(ask(first, "이 클러스터 VM 목록")), first)

    def test_the_order_and_the_rest_are_of_them(self):
        async def run(*turns):
            service, out = build(a="PROD", b="Lab2"), None
            for q in turns:
                out = await service.query(request=q, limit=2)
            return out
        self.assertEqual(hosts(asyncio.run(run("PROD 호스트 목록", "나머지 보여줘"))), {"esx10"})
        self.assertEqual(hosts(asyncio.run(run("VM 목록", "PROD 호스트 버전", "이름순으로"))), {"esx08", "esx09"})
        self.assertEqual(hosts(asyncio.run(run("PROD 호스트 목록", "이름순으로", "나머지 보여줘"))), {"esx10"})
        self.assertIn("ESXi 호스트 3대", head(asyncio.run(run("PROD 호스트 목록", "이름순으로"))))
        # Its table has no next page, and "나머지" went on with the list of VMs before it.
        for before in ("VM 목록", "VM Tools 버전 목록"):
            self.assertEqual(asyncio.run(run(before, "PROD 호스트 정보", "나머지 보여줘"))["used"]["source"], "paging", before)

    def test_a_new_question_is_not_of_them(self):
        # "전체 호스트 이름순으로" was the three of the cluster asked for before it (#1240 G2).
        for first, then, want in (
                ("ks-mgmt-cl01 호스트 버전", "전체 호스트 이름순으로", {"esx08", "esx09", "esx10", "esx11"}), ("ks-mgmt-cl01 호스트 버전", "호스트 목록 이름순으로", {"esx08", "esx09", "esx10", "esx11"}),
                ("ks-mgmt-cl01 호스트 버전", "ks-m01-cl01 이름순으로", {"esx08", "esx09", "esx10"}), ("ks-mgmt-cl01 호스트 목록", "ks-m01-cl01 이름순으로", set()),
                ("ks-mgmt-cl01 호스트 목록", "메모리 많은 순으로", set())):
            self.assertEqual(hosts(ask(first, then)), want, (first, then))

    def test_the_order_is_of_the_answer_right_before_it(self):
        for between in ("Lab2 호스트 정보", "Lab2 호스트 상세 정보 보여줘", "esx11 상세"):
            self.assertEqual(ask("PROD 호스트 목록", between, "이름순으로", a="PROD", b="Lab2").get("error"), "no_match", between)
        self.assertEqual(ask("ESXi 호스트 버전", "Lab2 호스트 정보", "이름순으로", a="PROD", b="Lab2").get("error"), "no_match")
        svc = build(a="PROD", b="Lab2")
        self.assertEqual(hosts(ask("PROD 호스트 목록", "이름순으로", svc=svc)), {"esx08", "esx09", "esx10"})
        svc.handoff.other_answered_later = lambda: "ops_query"
        self.assertEqual(ask("이름순으로", svc=svc).get("error"), "no_match")
        svc = build(a="PROD", b="EMPTY1")
        svc.vim.collect_host_builds = none_of(svc.vim.collect_host_builds)
        self.assertEqual(ask("PROD 호스트 목록", "EMPTY1 호스트 목록", "이름순으로", svc=svc).get("error"), "no_match")

    def test_what_is_only_an_order(self):
        for q in ("이름순으로", "이름 순서대로 보여줘", "이름순으로 정렬해줘", "버전 낮은 순으로", "버전이 높은 순 3개", "5개만", "5개만 보여줘", "이름순으로 10대만 보여주세요"):
            self.assertTrue(only_an_order(q), q)
        for q in ("", "보여줘", "전체 이름순으로", "호스트 이름순으로", "PROD 이름순으로", "이름 역순으로", "버전순으로", "메모리 많은 순으로", "상위 3개", "3개 클러스터 이름순으로", "이름순으로 꺼진 것만"):
            self.assertFalse(only_an_order(q), q)

    def test_this_cluster_is_asked_the_same(self):
        for first in ("PROD 호스트 목록", "PROD 호스트 정보"):
            for then, want in (("이 클러스터 호스트 목록", "PROD 클러스터의 ESXi 호스트 3대"), ("이 클러스터 호스트 정보", "PROD 클러스터의 호스트 3대 — CPU"), ("이 클러스터 호스트 몇 대야?", "PROD 클러스터의 ESXi 호스트 3대")):
                out = ask(first, then, a="PROD", b="Lab2")
                self.assertIn(want, head(out), (first, then))
                self.assertIn("직전에 다룬 PROD", out["assumed"], (first, then))
        self.assertEqual(hosts(ask("ks-m01-cl01 호스트 목록", "이 클러스터 호스트 버전")), {"esx08", "esx09", "esx10"})
        self.assertIn("알람", head(ask("PROD 호스트 목록", "이 클러스터 알람 있어?", a="PROD", b="Lab2")))

    def test_a_list_cut_short_with_the_name_the_model_gives(self):
        async def run():
            service = build(a="PROD", b="Lab2")
            await service.query(request="호스트 목록", name="PROD", limit=2)
            return await service.query(request="이 클러스터 VM 목록", limit=2)
        self.assertIn("PROD 클러스터의 VM", head(asyncio.run(run())))

    def test_what_was_shown_before_them_is_not_the_last(self):
        # "NIC 상태는?" is of the VM whose page came right before it.
        self.assertIn("bvx-testvm01", head(ask("bvx-testvm01 상세 정보", "NIC 상태는?")))
        self.assertNotIn("bvx-testvm01", head(ask("bvx-testvm01 상세 정보", "PROD 호스트 목록", "NIC 상태는?", a="PROD", b="Lab2")))

    def test_only_a_clusters_very_name(self):
        for q in ("Lab3 호스트 목록", "ks-mgmt-cl0 호스트 목록", "mgmt 호스트 목록"):
            self.assertNotEqual((ask(q).get("used") or {}).get("query"), "cluster_hosts", q)

    def test_the_line_says_whose_they_are(self):
        self.assertIn("PROD 클러스터의 ESXi 호스트 3대", head(ask("PROD 호스트 목록", a="PROD", b="Lab2")))

    def test_how_many_where_it_is_one(self):
        for q in ("Lab2 호스트 몇 대야?", "Lab2 호스트 몇 대 있어?", "Lab2 호스트 수 알려줘", "Lab2 호스트 개수"):
            self.assertEqual(head(ask(q, a="PROD", b="Lab2")), "Lab2 클러스터의 ESXi 호스트 1대.", q)
        self.assertEqual(cluster_hosts_headline([{"name": "esx11", "product": "VMware ESXi 9.1.0", "version": "9.1.0", "build": "1", "cluster": "c"}], "esx11 이 속한 클러스터 호스트 몇 대야?"),
                         "esx11: VMware ESXi 9.1.0 (버전 9.1.0, 빌드 1, 클러스터 c).")

    def test_a_cluster_with_no_host(self):
        for q in ("EMPTY1 호스트 목록", "EMPTY1 호스트 정보"):
            svc = build(a="PROD", b="EMPTY1")
            svc.vim.collect_host_builds, svc.vim.collect_host_info = none_of(svc.vim.collect_host_builds), none_of(svc.vim.collect_host_info)
            self.assertEqual(head(ask(q, svc=svc)), "EMPTY1 클러스터에서 호스트를 찾지 못했습니다.", q)
            self.assertIn("EMPTY1 클러스터", head(ask("이 클러스터 VM 목록", svc=svc)), q)


def none_of(read):
    async def without():
        got = await read()
        return dict(got, hosts=[h for h in got["hosts"] if not h["name"].startswith("esx11")]) if isinstance(got, dict) else [r for r in got if not str(r["name"]).startswith("esx11")]
    return without


class TestAllElseIsAsItWas(unittest.TestCase):
    """The answer is the one that comes where the clusters are not read: the sentence itself is never changed."""
    BESIDE = (
        "{0} 호스트 말고 다른 호스트 목록", "{0} 호스트 빼고 호스트 목록", "{0} 호스트 제외하고 호스트 버전", "{0} 호스트 이외의 호스트 목록", "{0} 호스트 아닌 호스트 버전", "{0} 빼고 호스트 목록",
        "{0} 아닌 호스트 버전", "{0} 에 없는 호스트 목록", "{0} 호스트 버전이랑 {1} 호스트 버전", "{0} 호스트 및 {1} 호스트 목록", "{0} 호스트 VM 몇 대야?", "{0} 호스트 네트워크 구성", "{0} 호스트 CPU 구성",
        "{0} 호스트 NIC 개수", "{0} 호스트 코어 개수", "{0} 호스트 전원 상태", "{0} 호스트 메모리", "{0} 실행 중인 호스트 메모리", "{0} 호스트 업타임", "{0} 호스트 NTP 오류", "{0} 호스트 디스크 오류",
        "{0} 호스트 네트워크 오류", "{0} 호스트 추가 순서", "{0} 호스트 추가 방법", "{0} 호스트 연결 끊김 원인", "{0} 호스트 업그레이드 실패", "{0} 호스트 버전 확인 방법", "{0} 호스트 버전 esx08", "{0} 그 호스트 버전")

    def test_every_sentence_beside_it(self):
        for a, b in (("ks-m01-cl01", "ks-mgmt-cl01"), ("PROD", "Lab2")):
            for asks in self.BESIDE:
                q = asks.format(b, a)
                with self.subTest(q=q):
                    self.assertEqual(cluster_hosts_asked(q), ("", ""))
                    now, before = ask(q, a=a, b=b), ask(q, a=a, b=b, unread=("ClusterComputeResource",))
                    self.assertEqual((head(now), now.get("data"), now.get("used")), (head(before), before.get("data"), before.get("used")))

    def test_a_long_one(self):
        self.assertEqual(cluster_hosts_asked("PROD 호스트 목록" + " 좀" * 20), ("PROD", "builds"))
        self.assertEqual(cluster_hosts_asked("PROD 호스트 목록" + " 좀" * 60), ("", ""))

    def test_no_name_of_a_cluster(self):
        for q in ("ESXi 호스트 버전", "esx08 호스트 버전", "esx08.rainbow.lab 호스트 정보", "myhost 목록", "호스트 목록"):
            self.assertEqual(cluster_hosts_asked(q), ("", ""), q)

    def test_a_host_that_stands_alone(self):
        # Its parent has the host's own name, and is no cluster.
        svc = build()
        read, info = svc.vim.collect_map, svc.vim.collect_host_info

        async def named(kind, props):
            got = await read(kind, props)
            return {m: dict(r, name="srv-node-07.rainbow.lab", _cluster="srv-node-07.rainbow.lab") if str(r.get("name")).startswith("esx11") else r for m, r in got.items()}

        async def known():
            got = await info()
            return dict(got, hosts=[dict(h, name="srv-node-07.rainbow.lab") if h["name"].startswith("esx11") else h for h in got["hosts"]])
        svc.vim.collect_map, svc.vim.collect_host_info = named, known
        self.assertRegex(head(ask("srv-node-07.rainbow.lab 호스트 정보", svc=svc)), r"^srv-node-07\.rainbow\.lab: .*ThinkSystem.*CPU \d+%")

    def test_a_vm_of_that_name(self):
        for q in ("ks-mgmt-cl01 호스트 목록", "ks-mgmt-cl01 호스트 정보"):
            self.assertNotEqual(hosts(ask(q, vm="ks-mgmt-cl01")), {"esx11"}, q)
            self.assertNotIn("클러스터의", head(ask(q, vm="KS-MGMT-CL01")), q)
        # The verb says that the name is on the host: a VM's, where one has it.
        svc = build(vm="ks-mgmt-cl01")
        ask("ks-mgmt-cl01 실행 중인 호스트 버전", svc=svc)
        self.assertNotIn("ClusterComputeResource", svc.reads)
        self.assertRegex(head(ask("ks-mgmt-cl01 실행 중인 호스트 버전", vm="ks-mgmt-cl01")), r"^ks-mgmt-cl01 은\(는\) esx09\.rainbow\.lab 에 있습니다")

    def test_the_vcenters_own_name(self):
        svc = build(a="PROD", b="Lab2")
        svc.config = dataclasses.replace(svc.config, vc_host="prod.rainbow.lab")
        self.assertNotIn("PROD 클러스터", head(ask("PROD 호스트 목록", svc=svc)))

    def test_lists_that_were_not_read(self):
        for kinds in (("ClusterComputeResource",), ("VirtualMachine",)):
            out = ask("ks-mgmt-cl01 호스트 목록", unread=kinds)
            self.assertTrue(out.get("ok"), kinds)
            self.assertEqual(hosts(out), {"esx08", "esx09", "esx10", "esx11"}, kinds)
            self.assertNotIn("ks-mgmt-cl01", head(out), kinds)

        async def down():
            raise RuntimeError("Connection timed out")
        for q in ("ks-mgmt-cl01 호스트 목록", "ks-mgmt-cl01 호스트 정보"):
            svc = build()
            svc.vim.collect_host_builds = svc.vim.collect_host_info = down
            out = ask(q, svc=svc)
            self.assertEqual((out.get("ok"), out["used"].get("op_id")), (True, "get_api_vcenter_host"), q)

    def test_not_beside_another_host(self):
        self.assertNotEqual(hosts(ask("esx08 상세", "ks-mgmt-cl01 실행 중인 그 호스트 버전")), {"esx11"})

    def test_no_read_where_the_sentence_is_no_such_one(self):
        for q in ("esx08 호스트 버전", "rainbow-cluster 호스트 버전", "ks-mgmt-cl01 호스트 추가 방법"):
            svc = build()
            ask(q, svc=svc)
            self.assertNotIn("ClusterComputeResource", svc.reads, q)


class TestNoClusterOfThatName(unittest.TestCase):
    NOTE = "'ks-mgmt-cl99' 은(는) 이름을 찾지 못해 조건으로 적용하지 않았습니다 — 이 vCenter 전체입니다."

    def test_it_is_said_over_the_same_rows(self):
        for q in ("ks-mgmt-cl99 호스트 목록", "ks-mgmt-cl99 호스트 버전", "ks-mgmt-cl99 에 있는 호스트 정보 알려줘"):
            out, before = ask(q), ask(q, unread=("ClusterComputeResource",))
            self.assertTrue(head(out).endswith(self.NOTE), (q, head(out)))
            self.assertEqual(out.get("data"), before.get("data"), q)
            self.assertNotIn("ks-mgmt-cl99", head(before), q)

    def test_where_it_cannot_be_said(self):
        for q, lab in (("ks-mgmt-cl99 호스트 목록", {"vm": "ks-mgmt-cl99"}), ("ks-mgmt-cl99 호스트 목록", {"unread": ("VirtualMachine",)}), ("DRS 호스트 버전", {}), ("9.1.0 호스트 버전", {}),
                       ("ks-mgmt-cl99 호스트 메모리", {})):
            self.assertNotIn("적용하지 않았습니다", head(ask(q, **lab)), (q, lab))

    def test_nothing_more_is_read_where_no_list_came(self):
        svc = build()
        self.assertFalse(ask("호스트 목록", name="ks-mgmt-cl99", svc=svc).get("ok"))
        self.assertNotIn("Folder", svc.reads)

    def test_clusters_that_did_not_all_come(self):
        for some in ([], [{"_moid": "domain-c8"}, {"_moid": "domain-c9", "name": "Lab2"}]):
            svc = build()
            read = svc.vim.collect

            async def rows_of(kind, props, some=some, read=read):
                return some if kind == "ClusterComputeResource" else await read(kind, props)
            svc.vim.collect = rows_of
            self.assertNotIn("ks-mgmt-cl99", head(ask("ks-mgmt-cl99 호스트 목록", svc=svc)), some)

    def test_a_host_with_such_a_name(self):
        # "ks-prod-cl11-esx01.rainbow.lab: …" was right, and "… 적용하지 않았습니다 — 이 vCenter 전체입니다" stood behind it (#1240 G1).
        name = "ks-prod-cl11-esx01"

        def lab():
            svc = build()
            read, read_map = svc.vim.collect_host_builds, svc.vim.collect_map

            def called(r):
                return dict(r, name=f"{name}.rainbow.lab") if str(r.get("name")).startswith("esx11") else r

            async def builds():
                return [called(r) for r in await read()]

            async def map_of(kind, props):
                return {m: called(r) for m, r in (await read_map(kind, props)).items()}
            svc.vim.collect_host_builds, svc.vim.collect_map = builds, map_of
            return svc
        for q, given in ((f"{name} 호스트 버전", ""), (f"{name} 호스트 빌드 번호", ""), ("호스트 버전", name)):
            svc = lab()
            out = ask(q, name=given, svc=svc)
            self.assertTrue(head(out).startswith(f"{name}.rainbow.lab: "), q)
            self.assertNotIn("적용하지", head(out), q)
            self.assertNotIn("Folder", svc.reads, q)
        # Where every host came all the same, it is only said that the name was not used.
        svc = lab()
        svc.vim.collect_host_builds = build().vim.collect_host_builds
        out = ask(f"{name} 호스트 몇 대야?", svc=svc)
        self.assertEqual(len(rows(out)), 4)
        self.assertIn(f"'{name}' 은(는) 조건으로 적용하지 않았습니다", head(out))

    def test_only_over_every_host(self):
        for of in ({"showing": "3 of 3"}, {"matched": "4 of 9"}, {"resolved_name": "esx08"}, {"data": [{"name": "esx08"}]}, {"ok": False}):
            svc = build()
            answer = {"ok": True, "status": 200, "headline": "호스트 4대를 표시합니다.", "data": [{"name": f"esx{n}"} for n in range(4)], "used": {"query": "host_builds"}, **of}

            async def said(*_a, answer=answer, **_k):
                return dict(answer)
            svc._answer_one = said
            self.assertEqual(head(ask("ks-mgmt-cl99 호스트 버전", svc=svc)), "호스트 4대를 표시합니다.", of)

    def test_a_kind_that_was_not_read(self):
        self.assertIn("'ks-mgmt-cl99' 은(는) 폴더 이름을 다 읽지 못했고 나머지에서는 찾지 못해", head(ask("ks-mgmt-cl99 호스트 버전", unread=("Folder",))))
        self.assertNotIn("ks-mgmt-cl99", head(ask("ks-mgmt-cl99 호스트 버전", unread=("HostSystem",))))

    def test_a_name_something_else_has(self):
        self.assertIn("'web-cl01' 은(는) 조건으로 적용하지 않았습니다", head(ask("web-cl01 호스트 목록", folder="web-cl01")))


class TestANameThatIsNothing(unittest.TestCase):
    def test_both_are_said(self):
        self.assertIn("'no-such-cl01' 이라는 이름의 VM 이나 클러스터가 없습니다", head(ask("no-such-cl01 실행 중인 호스트 버전")))

    def test_a_list_that_was_not_read_is_no_place(self):
        # Of the datastores only: the clusters were read, so it may still be said that there is no VM.
        self.assertIn("없습니다", head(ask("esx10 상세", "no-such-vm01 구동 중인 그 호스트 버전", unread=("Datastore",))))


class TestThatHostBesideAPlace(unittest.TestCase):
    def test_with_the_host_shown_as_the_name(self):
        for q in ("rainbow-dc 배치된 그 호스트 버전", "web-servers 구동 중인 그 호스트 버전"):
            self.assertRegex(head(ask("esx10 상세", q, name="esx10")), r"^esx10\.rainbow\.lab: ", q)

    def test_a_vm_named_as_a_place_is_the_vm(self):
        self.assertNotIn("esx10", head(ask("esx10 상세", "web-servers 구동 중인 그 호스트 메모리 얼마나 남았어?", vm="web-servers")))

    def test_nothing_is_read_where_the_particle_says_it(self):
        for q in ("esx08 의 그 호스트 버전", "rainbow-cluster 의 그 호스트 버전"):
            svc = build()
            ask(q, svc=svc)
            self.assertEqual(svc.reads, [], q)


if __name__ == "__main__":
    unittest.main()
