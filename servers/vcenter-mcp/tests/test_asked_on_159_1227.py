"""Four answers of the 159 run of 12-27: the VMs with a GPU in an order they have no column for, a word with "gpu" in it, the vCenter's own VM in front of a list, and
the hosts of a cluster, which are offered of no other vCenter."""
import asyncio
import copy
import datetime
import time
import types
import unittest
from unittest import mock

import demo_dryrun as D
import test_cluster_names_1226 as cluster_lab
from labdays import FULL
from test_period_scope_1195 import head, many, rows
from vcenter_mcp import tools as vcenter_tools, vm_conditions, vm_scope
from vcenter_mcp.pointing import names_another
from vcenter_mcp.spec_index import ApiIndex
from vcenter_mcp.turn_memory import ContextBox

GPU, ALL = 4, 188
ITS = {v["name"]: v for v in D.VMS}


def ask(*turns, vm="", cap=60000):
    async def run():
        svc, out = D.build(cap), None
        if vm:
            collect = svc.vim.collect

            async def renamed(kind, props):
                return [dict(r, name=vm) if kind == "VirtualMachine" and r.get("name") == "bvx-testvm02" else r for r in await collect(kind, props)]
            svc.vim.collect = renamed
        for q in turns:
            out = await svc.query(request=q)
        return out
    return asyncio.run(run())


def names(out):
    return [r["name"] for r in rows(out)]


class TestTheVmsWithAGpu(unittest.TestCase):
    def test_an_order_they_have_no_column_for(self):
        # "CPU 많은 순으로" was every VM of the vCenter, under "'GPU' 은(는) 이름을 찾지 못해".
        first = names(ask("GPU VM 목록"))
        self.assertEqual(len(first), GPU)
        for of in ("GPU VM 목록", "vGPU VM"):
            for order in ("CPU 많은 순으로", "메모리 큰 순으로", "디스크 큰 순으로", "CPU 많은 순으로 2개만", "메모리 큰 순으로 5개만"):
                out = ask(of, order)
                self.assertEqual(sorted(names(out)), sorted(first), (of, order))          # and not any two of them for "2개만"
                self.assertIn("물은 순서로는 정렬하지 못했습니다", head(out), (of, order))
                self.assertNotIn("이름을 찾지 못해", head(out), (of, order))

    def test_what_their_table_does_have(self):
        out = ask("GPU VM 목록", "이름순으로")
        self.assertEqual((len(rows(out)), "정렬하지 못" in head(out)), (GPU, False))
        self.assertEqual({r["power_state"] for r in rows(ask("GPU VM 목록", "꺼진 것만"))}, {"poweredOff"})

    def test_an_order_in_one_sentence_or_after_another(self):
        for turns in (("GPU VM 목록 메모리 큰 순으로",), ("GPU VM 메모리 큰 순 5개",), ("GPU VM", "이름순으로", "메모리 큰 순으로 5개만"), ("GPU VM 목록", "메모리 큰 순으로", "꺼진 것만"),
                      ("GPU VM 목록", "CPU 많은 순으로")):
            out = ask(*turns)
            self.assertEqual((out["used"]["query"], head(out).count("물은 순서로는 정렬하지 못했습니다")), ("vm_vgpu", 1), turns)
        for turns in (("GPU VM 목록",), ("GPU VM 목록 이름순으로",), ("GPU VM 목록", "일시 중지된 것만"), ("GPU VM 목록 메모리 큰 순으로", "이름순으로")):
            self.assertNotIn("정렬하지 못", head(ask(*turns)), turns)
        self.assertNotIn("정렬하지 못", head(ask("GPU VM 목록", "일시 중지된 것만 메모리 큰 순으로")))                          # no row to be in an order

    def test_what_their_table_is_not_cut_by(self):
        # All four came, with no word on what was asked for (QA of 28f97009).
        for more in ("메모리 1TB 이상만", "CPU 8개 이상만", "스냅샷 있는 것만", "스냅샷 없는 것만", "꺼진 것 중 메모리 8GB 이상만", "윈도우만", "안 꺼진 것만"):
            out = ask("GPU VM 목록", more)
            self.assertNotEqual((out.get("used") or {}).get("query"), "vm_vgpu", more)
            self.assertIn("'GPU' 은(는) 이름을 찾지 못해", head(out), more)
        for turns, many in ((("GPU 의 VM 몇 대야?",), GPU), (("GPU 의 켜진 VM 수",), 2), (("gpu VM 몇 대야?", "CPU 많은 순으로"), GPU)):                # how many there are, it says
            out = ask(*turns)
            self.assertEqual((out["used"]["query"], len(rows(out))), ("vm_vgpu", many), turns)
        power = vm_scope.asked("GPU 의 꺼진 VM 목록")
        self.assertEqual([vm_scope.by_power_alone(s) for s in (power, power._replace(beside="web"), power._replace(made=object()))], [True, False, False])

    def test_the_first_few_of_them(self):
        for turns in (("GPU VM 상위 3개",), ("GPU VM 목록", "상위 3개"), ("GPU VM", "이름순으로", "상위 3개")):
            self.assertIn("4대 중 3대를 표시합니다", head(ask(*turns)), turns)
        self.assertIn(vm_scope.UNSORTED, head(ask("GPU VM 메모리 상위 3개")))

    def test_a_read_that_failed_is_said(self):
        async def run(q):
            svc = D.build(60000)
            await svc.query(request="GPU VM 목록")
            collect = svc.vim.collect

            async def fails(kind, props):
                if "config.hardware.device" in props:
                    raise RuntimeError("no permission")
                return await collect(kind, props)
            svc.vim.collect = fails
            return await svc.query(request=q)
        self.assertEqual(asyncio.run(run("꺼진 것만")).get("error"), asyncio.run(run("GPU VM 목록")).get("error"))
        self.assertEqual(asyncio.run(run("꺼진 것만")).get("error"), "vim_request_failed")

    def test_another_list_came_after_them(self):
        for listed in ("호스트 목록 보여줘", "데이터스토어 목록"):
            for order in ("메모리 큰 순으로", "이름순으로"):
                self.assertEqual(ask("GPU VM 목록", listed, order).get("error"), ask(listed, order).get("error"), (listed, order))
        self.assertEqual(len(rows(ask("GPU VM 목록", "bvx-testvm01 이 있는 호스트", "이름순으로"))), GPU)                                 # one object is no other list
        self.assertEqual(len(rows(ask("GPU 호스트별 vGPU 프로파일 할당 현황", "이름순으로"))), GPU)                                  # hosts are in its own words

    def test_a_word_with_gpu_in_it_is_a_name(self):
        # "이 vCenter 전체입니다" stood over the four with a GPU, and over the snapshots.
        for of in ("gpu-node VM", "snapshot-srv VM"):
            out = ask(of, "메모리 큰 순으로 5개만")
            self.assertIn(f"'{of.split()[0]}' 은(는) 이름을 찾지 못해", head(out))
            self.assertEqual(names(out), names(ask("VM 메모리 큰 순 5개")), of)
        for order in ("메모리 큰 순대로 보여줘", "이름순으로 보여줘"):
            self.assertNotEqual((ask("gpu-node VM", order).get("used") or {}).get("query"), "vm_vgpu", order)


class TestAVmOfTheVcentersName(unittest.TestCase):
    def test_the_order_and_the_number(self):
        for q in ("ks-vcs9-mgmt 최근 만든 VM 메모리 큰 순 3개", "ks-vcs9-mgmt 의 최근 만든 VM 메모리 큰 순 3개"):
            out = ask(q, vm="ks-vcs9-mgmt")
            self.assertEqual(names(out), names(ask("최근 만든 VM 메모리 큰 순 3개", vm="ks-vcs9-mgmt")), q)
            self.assertIn("메모리가 큰 순입니다", head(out))
            self.assertIn("'ks-vcs9-mgmt' 은(는) 조건으로 적용하지 않았습니다 — 이 vCenter 전체입니다", head(out))         # the gateway takes it out of its own (fleet.without_own_name_note)
        self.assertEqual(len(names(out)), 3)

    def test_what_is_not_such_a_list_is_as_it_was(self):
        for q in ("ks-vcs9-mgmt 최근 만든 VM 최신순", "ks-vcs9-mgmt 최근 만든 VM 메모리 큰 순 몇 대야?"):
            self.assertIn("기간을 말하지 않아 최근 30일", head(ask(q, vm="ks-vcs9-mgmt")), q)
        self.assertIn("문장의 'ks-vcs9-mgmt' 은(는)", head(ask("ks-vcs9-mgmt 에서 최근 90일에 만든 VM 메모리 큰 순", vm="ks-vcs9-mgmt")))        # the period is read with the name in the sentence

    def test_the_vcenters_own_name(self):
        async def run():
            svc = D.build(60000)
            svc.config.vc_host = "ks-vcs9-mgmt.rainbow.lab"
            collect = svc.vim.collect

            async def renamed(kind, props):
                return [dict(r, name="ks-vcs9-mgmt") if kind == "VirtualMachine" and r.get("name") == "bvx-testvm02" else r for r in await collect(kind, props)]
            svc.vim.collect = renamed
            return await svc.query(request="ks-vcs9-mgmt 최근 만든 VM 메모리 큰 순 3개")
        out = asyncio.run(run())
        self.assertEqual((len(rows(out)), "적용하지 않" in head(out)), (3, False))

    def test_without_an_order_as_it_was(self):
        out = ask("ks-vcs9-mgmt 최근 만든 VM", vm="ks-vcs9-mgmt")
        self.assertIn("최근 30일", head(out))
        self.assertNotIn("조건으로 적용하지", head(out))
        self.assertEqual(many(out), many(ask("최근 만든 VM", vm="ks-vcs9-mgmt")))
        for q in ("ks-vcs9-mgmt 최근 만든 VM 3개", "ks-vcs9-mgmt 최근 만든 꺼진 VM"):
            self.assertIn("기간을 말하지 않아 최근 30일", head(ask(q, vm="ks-vcs9-mgmt")), q)


class TestANameThatIsNoPlace(unittest.TestCase):
    """"ks-vcs9 의 최근 만든 VM 메모리 큰 순 3개", a vCenter's name that only the gateway knows: 15 came, and no word on the order (#1241 r2)."""

    def test_the_order_and_the_number(self):
        for of in ("ks-vcs9 의", "ks-mgmt-cl01 의", "ks-vcs9.rainbow.lab 의", "ks-vcs9 에 있는", "ks-vcs9"):
            for made in ("최근 만든", f"{FULL} 만든"):
                for order, said in (("메모리 큰 순", "메모리가 큰 순입니다"), ("오래된 순", "생성일이 오래된 순입니다"), ("이름순", "이름순입니다")):
                    if of == "ks-vcs9" and order == "이름순":
                        continue
                    out = ask(f"{of} {made} VM {order} 3개")
                    self.assertEqual(names(out), names(ask(f"{made} VM {order} 3개")), (of, made, order))
                    self.assertEqual(len(names(out)), 3)
                    self.assertIn(said, head(out))
                    self.assertIn(f"'{of.split()[0]}' 은(는) ", head(out))
                    if of != "ks-vcs9":
                        self.assertIn("이름을 찾지 못해 조건으로 적용하지 않았습니다 — 이 vCenter 전체입니다", head(out))

    def test_the_vcenters_own(self):
        async def run(q):
            svc = D.build(60000)
            svc.config.vc_host = "ks-vcs9.rainbow.lab"
            return await svc.query(request=q)
        for of in ("ks-vcs9 의", "ks-vcs9.rainbow.lab 의"):
            out = asyncio.run(run(f"{of} 최근 만든 VM 메모리 큰 순 3개"))
            self.assertEqual(names(out), names(ask("최근 만든 VM 메모리 큰 순 3개")), of)
            self.assertNotIn("적용하지", head(out))

    def test_what_has_no_such_order_is_as_it_was(self):
        for q in ("ks-vcs9 의 최근 만든 VM 3개", "ks-vcs9 의 최근 만든 VM 최신순 3개"):
            self.assertEqual((ask(q).get("used") or {}).get("query"), "vm_created", q)
        counted = ask("ks-vcs9 의 최근 만든 VM 메모리 큰 순 몇 대야?")
        self.assertEqual((many(counted), counted["used"]["query"]), (many(ask("최근 만든 VM")), "vm_created"))
        self.assertEqual(ask("no-such 클러스터의 최근 만든 VM 메모리 큰 순 3개").get("error"), "not_found")


class TestTheHostsOfAClusterAreSomeOfThem(unittest.TestCase):
    def test_it_is_said_that_the_table_is_narrowed(self):
        # The gateway offers a whole list of the other vCenters as well: "ks-vcs8 ks-mgmt-cl01 호스트 목록", of a cluster that one has not.
        for turns, name, want in ((("PROD 호스트 목록",), "", "3 of 4"), (("PROD 호스트 몇 대야?",), "", "3 of 4"), (("PROD 호스트 버전", "이름순으로"), "", "3 of 4"), (("호스트 목록",), "PROD", "3 of 4"),
                                  (("Lab2 호스트 빌드",), "", "1 of 4")):
            self.assertEqual(cluster_lab.ask(*turns, name=name, a="PROD", b="Lab2").get("matched"), want, turns)
        self.assertEqual(cluster_lab.ask("PROD 호스트 목록", a="PROD", b="PROD").get("matched"), "4 of 4")           # every host of the vCenter is in it


class TestThisClusterAfterItsHosts(unittest.TestCase):
    def test_what_is_not_read_of_it_is_asked_back(self):
        # Every host of the vCenter came, as "ESXi 호스트 4대 — 클러스터 2개(Lab2, PROD)" has the name in it.
        for asked in ("호스트 메모리", "호스트 업타임", "호스트 상태", "호스트 말고 다른 호스트 목록"):
            self.assertEqual(cluster_lab.ask("PROD 호스트 목록", f"이 클러스터 {asked}", a="PROD", b="Lab2").get("error"), "no_previous_object", asked)
        for asked in ("호스트 말고 다른 호스트 목록", "호스트들 빼고 호스트 버전", "ESXi 호스트 이외의 호스트 목록", "의 호스트 아닌 호스트 버전"):
            self.assertEqual(cluster_lab.ask("ks-m01-cl01 호스트 목록", f"이 클러스터 {asked}").get("error"), "no_previous_object", asked)

    def test_what_is_read_of_it_is_answered(self):
        for asked, said in (("호스트 버전", "PROD 클러스터의 ESXi 호스트 3대"), ("VM 목록", "PROD 클러스터의 VM"), ("알람 있어?", "PROD")):
            self.assertIn(said, head(cluster_lab.ask("PROD 호스트 목록", f"이 클러스터 {asked}", a="PROD", b="Lab2")), asked)
        self.assertEqual(cluster_lab.hosts(cluster_lab.ask("ks-m01-cl01 호스트 목록", "이 클러스터 호스트 메모리")), {"esx08", "esx09", "esx10"})
        self.assertEqual(cluster_lab.hosts(cluster_lab.ask("rainbow-cluster 상태", "이 클러스터 호스트 버전", a="rainbow-cluster")), {"esx08", "esx09", "esx10"})

    def test_the_hosts_that_are_not_in_it(self):
        # The hosts of that cluster came, by its name in front of the sentence.
        for asked in ("호스트를 제외한 호스트 목록", "호스트들을 제외하고 호스트 목록", "호스트는 빼고 호스트 목록", "호스트가 아닌 호스트 버전", "호스트 외 호스트 목록", "호스트 외에 다른 호스트 목록", "에 속하지 않은 호스트 목록",
                      "에 없는 호스트 목록"):
            self.assertEqual(cluster_lab.ask("ks-m01-cl01 호스트 목록", f"이 클러스터 {asked}" if asked[0] != "에" else f"이 클러스터{asked}").get("error"), "no_previous_object", asked)
        for asked in ("에 속한 호스트 목록", " 호스트 외부 접속 상태"):
            self.assertEqual(cluster_lab.hosts(cluster_lab.ask("ks-m01-cl01 호스트 목록", f"이 클러스터{asked}")), {"esx08", "esx09", "esx10"}, asked)
        self.assertEqual([names_another(f"이 {word}에 속하지 않은 VM 목록", kind) for word, kind in (("클러스터", "cluster"), ("데이터스토어", "datastore"))], [True, False])

    def test_whose_hosts_they_are_is_not_read_off_the_page(self):
        # The first three of the vCenter's hosts are all of PROD, and the table of them was taken for the cluster's own.
        async def run(b, asked="메모리"):
            svc = cluster_lab.build(a="PROD", b=b)
            await svc.query(request="PROD 호스트 목록", limit=3)
            return await svc.query(request=f"이 클러스터 호스트 {asked}", limit=3)
        self.assertEqual(asyncio.run(run("Lab2")).get("error"), "no_previous_object")
        with mock.patch.object(vcenter_tools, "is_about", lambda *a: True):
            self.assertEqual(asyncio.run(run("Lab2")).get("error"), "no_previous_object")
            self.assertEqual(asyncio.run(run("PROD", "빌드 다른 거 있어?")).get("ok"), True)                    # every host is in it: the vCenter's own row is no host

    def test_the_order_is_of_it_still_after_another_answer(self):
        # Every host of the vCenter came, with no word on it: after an answer of Operations', and after the gateway's own refusal ("9번 호스트 상세").
        async def run(log, order):
            svc = cluster_lab.build(a="PROD", b="Lab2")
            token = ContextBox.BOUNDARY.set(ContextBox.Boundary())
            try:
                await svc.query(request="PROD 호스트 목록", limit=15)
                ContextBox.BOUNDARY.set(ContextBox.Boundary(log))
                return await svc.query(request=order, limit=15)
            finally:
                ContextBox.BOUNDARY.reset(token)
        mine = (("",), {})
        for log in ([mine], [mine, (("ops",), {"failed": True})], [mine, (("ops",), {})]):
            out = asyncio.run(run(log, "이름순으로"))
            self.assertEqual(cluster_lab.hosts(out), {"esx08", "esx09", "esx10"}, log)
            self.assertIn("PROD 클러스터의", head(out))

class TestWhereAllOfThemFit(unittest.TestCase):
    """What goes on from a list was judged by its first line, which says "188대 중 15대를 표시합니다" both of a table cut by nothing and of one whose VMs all are what was asked for
    (#1241 r3). The demo lab always has some of each."""

    @staticmethod
    def ask(*turns, fit=True, templates=False, limit=15):
        import test_templates_1195 as beside

        async def run():
            svc = (beside.build if templates else D.build)(60000)
            read, when = svc.vim.collect, D.NOW - datetime.timedelta(days=3 if fit else 800)
            its = {"config.version": "vmx-21" if fit else "vmx-15", "config.createDate": when, "runtime.powerState": "poweredOn" if fit else "poweredOff", "resourcePool": types.SimpleNamespace(_moId="resgroup-0" if fit else "resgroup-1")}

            async def rows_of(kind, props):
                rows = await read(kind, props)
                return [dict(r, **{k: v for k, v in its.items() if k in props and not (k == "runtime.powerState" and str(r.get("_moid")).startswith("vm-9"))}) for r in rows] if kind == "VirtualMachine" else rows
            svc.vim.collect = rows_of
            for q in turns:
                out = await svc.query(request=q, limit=limit)
            return out
        return asyncio.run(run())

    def test_what_goes_on_from_them(self):
        for templates in (False, True):
            for of in ("vmx-21 인 VM", "하드웨어 버전 21 인 최근 만든 VM", "prod 리소스 풀의 최근 만든 VM", "prod 리소스 풀의 VM", "prod 리소스 풀의 vmx-21 인 VM"):
                for then in ("상위 3개", "3개만", "이름순으로 3개만"):
                    out = self.ask(of, then, templates=templates)
                    self.assertEqual((len(names(out)), out["used"]["query"]), (3, self.ask(of, templates=templates)["used"]["query"]), (of, then, templates))
                    self.assertNotIn(vm_scope.UNSORTED, head(out), (of, then))
        out = self.ask("메모리 16GB 이상 vmx-21 인 최근 만든 VM", "5개만")
        self.assertEqual(len(names(out)), 5)
        self.assertIn("문장의 '메모리 16GB 이상' 은(는) 조건으로 적용하지 않았습니다", head(out))
        self.assertIn(vm_scope.UNSORTED, head(self.ask("하드웨어 버전 21 인 최근 만든 VM", "메모리 큰 순으로")))
        for fit in (True, False):                                              # the period alone, beside a version that is a column
            for of in ("최근 만든 VM 하드웨어 버전", "만든 지 1년 넘은 VM 하드웨어 버전"):
                whole = self.ask(of, fit=fit)
                if names(whole):
                    out = self.ask(of, "3개만", fit=fit)
                    self.assertEqual((len(names(out)), out["used"]["query"]), (3, "vm_created+vm_hardware_version"), of)
        for of in ("리소스 풀별 VM 수", "하드웨어 버전별 VM"):                 # says of which in no way
            self.assertIn("188대 중 5대를 표시합니다", head(self.ask(of, "5개만")), of)
        self.assertTrue(self.ask("vmx-21 인 VM", "10개씩 보여줘", "3개만 보여줘", "상위 3개").get("ok"))

    def test_none_of_them(self):
        of = "하드웨어 버전 21 인 최근 만든 VM"
        out = self.ask(of, "메모리 큰 순으로", "꺼진 것만")
        self.assertIn("0대가 해당합니다", head(out))
        self.assertNotIn(vm_scope.UNSORTED, head(out))                         # none of them is in no order
        # Those that are off are templates alone: the same as asked in one sentence, and no refusal.
        line = head(self.ask(of, "꺼진 것만", templates=True))
        self.assertIn("0대이고, 템플릿 12개", line)
        self.assertIn("0대이고, 템플릿 12개", head(self.ask(of, "꺼진 것만", "꺼진 것만", templates=True)))
        for more in (("3개만",), ("이름순으로",), ("상위 3개", "메모리 큰 순으로")):           # of none still, and not three that are on
            for first in (of, "vmx-21 인 VM", "prod 리소스 풀의 VM"):
                out = self.ask(first, "꺼진 것만", *more, templates=True)
                self.assertEqual((names(out), "0대이고, 템플릿 " in head(out)), ([], True), (first, more))
        self.assertEqual(len(names(self.ask(of, "꺼진 것만", "켜진 것만", templates=True))), 15)
        for then in ("상위 3개", "꺼진 것만"):
            self.assertFalse(names(self.ask("vmx-21 인 VM", then, fit=False)), then)

    def test_a_pool_with_no_vm_in_it(self):
        """All of the VMs are in prod, and "dev 리소스 풀의 VM 목록" was all of them."""
        said = "'dev' 리소스 풀에 있는 VM 을 찾지 못했습니다(하위 풀의 VM 은 넣지 않음). VM 이 있는 리소스 풀: prod."
        for templates in (False, True):
            for q in ("dev 리소스 풀의 VM 목록", "dev 리소스 풀의 VM 몇 대야?", "dev 풀의 VM", "리소스 풀 dev 의 VM", "dev 리소스 풀의 꺼진 VM", "dev 리소스 풀에 있는 최근 만든 VM", "dev 리소스 풀의 vmx-21 인 VM"):
                out = self.ask(q, templates=templates)
                self.assertEqual((head(out), names(out)), (said, []), (q, templates))
        for q in ("리소스 풀별 VM", "리소스 풀 있는 VM", "모든 리소스 풀의 VM 목록", "dev 풀 말고 다른 풀의 VM", "dev 풀에 없는 VM", "dev 풀과 prod 풀의 VM", "devel 풀의 VM", "prod 리소스 풀의 VM 목록"):
            self.assertIn("188대 중 15대를 표시합니다", head(self.ask(q)), q)
        # To leave a pool out is said in more ways than a list has: only a sentence that is read whole asks for its VMs (#1241 r4).
        for q in ("dev 리소스 풀을 제외한 VM 목록", "dev 리소스 풀은 빼고 VM 목록", "dev 리소스 풀에 있지 않은 VM", "dev 리소스 풀 외 VM 목록", "dev 리소스 풀 안 쓰는 VM", "dev 리소스 풀에 할당되지 않은 VM", "VMs not in the dev resource pool", "dev 풀 말고 VM 목록",
                  "dev 리소스 풀의 VM 말고 다른 VM 목록", "dev 리소스 풀에 있는 VM 빼고 보여줘", "dev 리소스 풀의 것을 제외한 VM", "VM 중 dev 리소스 풀에 있는 것 빼고", "리소스 풀이 dev 가 아닌 VM", "리소스 풀 dev2 의 VM", "x-dev 리소스 풀의 VM"):
            self.assertEqual(vm_conditions.said_pools(["Resources", "dev"], q), [], q)
            self.assertNotIn("찾지 못했습니다(하위", head(self.ask(q)), q)
        for q in ("dev 리소스풀에 있는 VM", "dev 리소스 풀에 VM 몇 대 있어?", "dev 리소스 풀 VM 목록 보여줘", "dev 풀의 메모리 16GB 이상 VM", "dev 풀의 VM 메모리 큰 순 5개", "VM 중 dev 리소스 풀에 있는 것만 보여줘", "VM 목록 (dev 리소스 풀)", "VMs in the dev resource pool", "vmx-21 인 dev 풀의 VM",
                  "dev 리소스 풀에 속한 VM", "리소스 풀 dev의 VM", "'dev' 리소스 풀의 VM"):
            self.assertEqual(head(self.ask(q)), said, q)
        self.assertEqual(vm_conditions.said_pools(["Resources"], "Resources 리소스 풀의 VM"), [])
        start = time.perf_counter()
        for part in ("꺼진 ", "최근 3일에 새로 만든 ", "메모리 16GB 이상 ", "vmx-21 인 "):
            vm_conditions.said_pools(["dev"], part * 9 + "dev 풀의 " + part * 3 + "V")
        self.assertLess(time.perf_counter() - start, 1.0)

    def test_a_pool_that_was_not_read(self):
        table = {"a": {"name": "dev"}, "b": {"name": "prod"}, "c": {"name": "tmpl"}}
        of = lambda q, *pools: vcenter_tools.ToolService._no_vm_in_the_pool(q, table, [{"resource_pool": p} for p in pools], [{"resource_pool": "tmpl"}])                         # noqa: E731
        self.assertIn("VM 2대는 리소스 풀을 읽지 못해, 없다고 할 수 없습니다. VM 이 있는 리소스 풀: prod.", of("dev 풀의 VM", "prod", "", ""))
        self.assertEqual([of("tmpl 풀의 VM", "prod"), of("dev 풀의 VM", "dev"), of("no-such 풀의 VM", "prod"), of("dev VM", "prod")], ["", "", "", ""])


class TestAStateAndNotWhose(unittest.TestCase):
    """"하드웨어 버전 21 인 올해 만든 VM", then "꺼진 것만" (159, 12-27): the answer was an empty one of /api/appliance/shutdown."""

    @staticmethod
    def ask(*turns, log=None, limit=200):
        async def run():
            svc = D.build(60000)
            spec = copy.deepcopy(D.SPEC)
            spec["paths"]["/api/appliance/shutdown"] = {"get": dict(D.op("get_appliance_shutdown", [])["get"], summary="Get details about the pending shutdown action.",
                                                                    description="Whether the appliance is to be powered off or on, rebooted, power off, reboot, stop.")}
            spec["paths"]["/api/appliance/power"] = {"get": dict(D.op("get_appliance_power", [])["get"], summary="Power state, powered on or powered off.")}
            svc.index = ApiIndex()
            svc.index.add_spec(spec, "vcenter")
            send, svc.asked = svc.client.send, []

            async def sent(prepared):
                svc.asked.append(prepared.url)
                return (200, {}, {}) if "/appliance/" in prepared.url else await send(prepared)
            svc.client.send = sent
            token = ContextBox.BOUNDARY.set(ContextBox.Boundary())
            try:
                for q in turns:
                    if log is not None and q is turns[-1]:
                        ContextBox.BOUNDARY.set(ContextBox.Boundary(log))
                    out = await svc.query(request=q, limit=limit)
            finally:
                ContextBox.BOUNDARY.reset(token)
            return out, svc
        return asyncio.run(run())

    def of(self, *turns, **kw):
        """(how many, their hardware versions, their states)"""
        out = self.ask(*turns, **kw)[0]
        got = [ITS[n] for n in names(out)]
        return len(got), {v["hw"] for v in got}, {v["power"] for v in got}

    def test_of_the_table_before_it(self):
        this_year = set(names(ask(f"{FULL} 만든 VM 200개")))
        for of, hw in ((f"하드웨어 버전 21 인 {FULL} 만든 VM", "vmx-21"), (f"vmx-15 인 {FULL} 만든 VM", "vmx-15"), (f"{FULL} 만든 vmx-15 인 VM", "vmx-15"), ("하드웨어 버전 21 인 VM", "vmx-21")):
            for state, power in (("꺼진 것만", "POWERED_OFF"), ("꺼져 있는 것만 보여줘", "POWERED_OFF"), ("전원 꺼진 거", "POWERED_OFF"), ("켜진 것만", "POWERED_ON")):
                those = [v for v in ITS.values() if v["hw"] == hw and v["power"] == power and (FULL not in of or v["name"] in this_year)]
                got = self.of(of, state)
                self.assertEqual(got, (len(those), {hw} if those else set(), {power} if those else set()), (of, state))
        whole, off = self.ask(f"prod 리소스 풀의 {FULL} 만든 VM")[0], self.ask(f"prod 리소스 풀의 {FULL} 만든 VM", "꺼진 것만")[0]
        self.assertEqual(sorted(names(off)), sorted(n for n in names(whole) if ITS[n]["power"] == "POWERED_OFF"))
        self.assertIn("만든 VM만 골랐습니다", head(off))

    def test_one_state_after_another(self):
        of = f"하드웨어 버전 21 인 {FULL} 만든 VM"
        self.assertEqual(self.of(of, "꺼진 것만", "켜진 것만"), self.of(of, "켜진 것만"))
        self.assertEqual(self.of(of, "꺼진 것만", "켜진 것만", "꺼진 것만"), self.of(of, "꺼진 것만"))
        self.assertIn("번째", head(self.ask(of, "꺼진 것만", "나머지 보여줘", limit=5)[0]))

    def test_so_many_of_that_table_or_in_an_order(self):
        """The first of the two tables alone was asked again: "5개만" was of every VM made that year, whatever its version."""
        of = f"하드웨어 버전 21 인 {FULL} 만든 VM"
        whole = self.of(of)[0]
        self.assertGreater(whole, 5)
        every = many(self.ask(f"{FULL} 만든 VM 하드웨어 버전")[0])
        self.assertIn(f"{every}대가 해당합니다. 그중 5대를 표시합니다. {FULL}", head(self.ask(f"{FULL} 만든 VM 하드웨어 버전", "5개만")[0]))
        for then in (("5개만",), ("상위 5개",), ("메모리 큰 순으로", "5개만")):
            out = self.ask(of, *then)[0]
            self.assertEqual((len(names(out)), {ITS[n]["hw"] for n in names(out)}), (5, {"vmx-21"}), then)
            self.assertIn(f"{whole}대가 해당합니다. 그중 5대를 표시합니다", head(out), then)
        for then in (("메모리 큰 순으로",), ("메모리 큰 순으로 5개만",), ("5개만", "메모리 큰 순으로")):
            out = self.ask(of, *then)[0]
            self.assertEqual((many(out), {ITS[n]["hw"] for n in names(out)}), (whole, {"vmx-21"}), then)
            self.assertEqual(head(out).count(vm_scope.UNSORTED), 1, then)
        self.assertEqual(self.of(of, "5개만", "꺼진 것만"), self.of(of, "꺼진 것만"))
        off = self.ask(of, "꺼진 것만", "3개만")[0]
        self.assertEqual({(ITS[n]["hw"], ITS[n]["power"]) for n in names(off)}, {("vmx-21", "POWERED_OFF")})
        self.assertEqual({ITS[n]["hw"] for n in names(self.ask(of, "5개만", "나머지 보여줘")[0])}, {"vmx-21"})
        # An order that the table does have, and only so many of it (#1241 r2): it was said not to be sorted.
        hw21 = [v for v in ITS.values() if v["name"] in names(self.ask(of)[0])]
        for then, first in (("최신순으로 3개만", sorted(hw21, key=lambda v: v["created"], reverse=True)), ("오래된 순으로 3개만", sorted(hw21, key=lambda v: v["created"])), ("이름순으로 3개만", sorted(hw21, key=lambda v: v["name"].lower()))):
            out = self.ask(of, then)[0]
            self.assertEqual(sorted(ITS[n]["created"] for n in names(out)) if "이름" not in then else sorted(names(out)),
                             sorted(v["created"] for v in first[:3]) if "이름" not in then else sorted(v["name"] for v in first[:3]), then)
            self.assertNotIn(vm_scope.UNSORTED, head(out), then)
        self.assertEqual(self.of(of, "이름순으로"), self.of(of))
        self.assertIn(vm_scope.UNSORTED, head(self.ask(of, "메모리 큰 순으로", "5개만")[0]))
        self.assertNotIn(vm_scope.UNSORTED, head(self.ask(of, "메모리 큰 순으로", "이름순으로 3개만")[0]))
        self.assertEqual(self.of(f"{of} 5개", "이름순으로"), self.of(of))
        self.assertIsNone(self.ask(of, "호스트 목록", "5개만")[0].get("error"))
        self.assertNotIn("해당합니다", head(self.ask(of, "호스트 목록", "5개만")[0]))

    def test_the_first_few_of_one_table(self):
        """"vmx-21 인 VM", then "상위 3개": three of the whole vCenter, of any version."""
        for of, key, value in (("vmx-15 인 VM", "hw", "vmx-15"), ("prod 리소스 풀의 VM", "power", "POWERED_OFF")):
            whole, out = self.ask(of)[0], self.ask(of, "상위 3개")[0]
            self.assertIn(f"{many(whole)}대가 해당합니다. 그중 3대를 표시합니다", head(out), of)
            self.assertLessEqual(set(names(out)), set(names(whole)), of)
            self.assertEqual({ITS[n][key] for n in names(out)}, {value}, of)
        self.assertIn("167대가 해당합니다. 그중 3대를 표시합니다", head(self.ask("vmx-21 인 VM 상위 3개")[0]))
        self.assertEqual(self.of("vmx-21 인 VM 상위 3개", "이름순으로"), self.of("vmx-21 인 VM"))
        self.assertEqual(head(self.ask("dev 풀의 VM", "메모리 큰 순으로")[0]).count(vm_scope.UNSORTED), 1)
        # None of them is in no order, and the table with VMware Tools does have the memory.
        self.assertNotIn(vm_scope.UNSORTED, head(self.ask("lab 풀의 vmx-21 인 VM", "꺼진 것만", "메모리 큰 순으로")[0]))
        self.assertNotIn(vm_scope.UNSORTED, head(self.ask("prod 리소스 풀의 VM 중 Tools 안 깔린 것", "메모리 큰 순으로")[0]))
        # Cut by nothing, or by a sentence that does not say of which: as it was.
        self.assertIn("188대 중 5대를 표시합니다", head(self.ask("리소스 풀별 VM 수", "5개만")[0]))
        self.assertNotIn("나뉘어", head(self.ask("리소스 풀별 VM 수", "이름순으로")[0]))
        async def run(line, then):
            svc = D.build(60000)
            for q in ("vmx-21 인 VM", "10개씩 보여줘", "3개만 보여줘"):
                await svc.query(request=q)
            svc._version_line = (svc.turns.session_key(), svc.turns.recall_fleet_request(), line, True)
            return svc._said_of_the_table() if not then else await svc.query(request=then)
        self.assertTrue(asyncio.run(run("전체 188대 중 167대가 해당합니다.", "상위 3개")).get("ok"))            # its own sentence once more, without end
        self.assertEqual(asyncio.run(run("전체 188대 중 3대를 표시합니다. 앞에서 보던 '꺼진' 은(는) 조건으로 적용하지 않았습니다. 빼지 못한 이름: a.lab, b.", "")), ["빼지 못한 이름: a.lab, b."])
        for turns in (("vmx-21 인 VM", "10개씩 보여줘", "3개만 보여줘", "상위 3개"), ("lab 풀의 vmx-21 인 VM", "top 3", "나머지 보여줘", "메모리 큰 순으로", "이름순으로")):
            self.assertTrue(self.ask(*turns)[0].get("ok"), turns)
        last = head(self.ask("꺼진 VM 목록", "하드웨어 버전 순으로", "최신순으로 3개만")[0])
        self.assertLessEqual(last.count("앞에서 보던"), 1)
        out = self.ask("하드웨어 버전 오래된 VM", "3개만 보여줘")[0]           # the version by a word, and not by its number
        self.assertIn("21대가 해당합니다. 그중 3대를 표시합니다", head(out))
        self.assertEqual({ITS[n]["hw"] for n in names(out)}, {"vmx-15"})
        # Not right before it: which VMs is not known, and three of them all are no answer.
        self.assertNotIn("3대를 표시", head(self.ask("vmx-15 인 VM", "데이터스토어 목록", "상위 3개")[0]))

    def test_what_it_was_not_cut_by_goes_with_it(self):
        """"메모리 16GB 이상 vmx-21 인 최근 만든 VM", then "꺼진 것만": four, of 8 and 12 GB too, without a word (#1241 r2)."""
        memory, cpu = "문장의 '메모리 16GB 이상' 은(는) 조건으로 적용하지 않았습니다.", "문장의 'CPU 8개인' 은(는) 조건으로 적용하지 않았습니다."
        for of, note in (("메모리 16GB 이상 vmx-21 인 최근 만든 VM", memory), (f"esx08 빼고 vmx-21 인 {FULL} 만든 VM", "빼지 못한 이름: esx08."), (f"prod 리소스 풀의 {FULL} 만든 VM 중 CPU 8개인 것", cpu),
                         (f"하드웨어 버전 21 인 {FULL} 만든 VM 중 우분투인 것", "게스트 OS 로 고른 목록이 아닙니다."), (f"prod/web 리소스 풀에 있는 {FULL} 만든 VM", "문장의 'prod/web 리소스 풀' 은(는) 조건으로 적용하지 않았습니다.")):
            self.assertEqual(head(self.ask(of)[0]).count(note), 1, of)
            for then in (("꺼진 것만",), ("3개만",), ("이름순으로",), ("메모리 큰 순으로",), ("3개만", "꺼진 것만"), ("꺼진 것만", "켜진 것만"), ("나머지 보여줘", "꺼진 것만"), ("꺼진 것만", "3개만")):
                self.assertEqual(head(self.ask(of, *then, limit=5 if "나머지 보여줘" in then else 200)[0]).count(note), 1, (of, then))
        out = self.ask(f"prod 리소스 풀의 {FULL} 만든 VM 중 CPU 8개인 것", "3개만")[0]
        self.assertEqual(len(names(out)), 3)               # not the eight of "CPU 8개"
        # Of another conversation, or not known: not gone on from.
        async def run(change):
            svc = D.build(60000)
            await svc.query(request="메모리 16GB 이상 vmx-21 인 최근 만든 VM")
            change(svc)
            return await svc.query(request="꺼진 것만")
        self.assertIsNone(asyncio.run(run(lambda svc: None)).get("error"))
        for change in (lambda svc: setattr(svc, "_version_line", ("another", *svc._version_line[1:])), lambda svc: setattr(svc, "_version_line", ("", "", "", False)),
                       lambda svc: setattr(svc, "_version_line", (svc._version_line[0], "VM", *svc._version_line[2:]))):
            self.assertEqual(asyncio.run(run(change)).get("error"), "needs_identifiers")

    def test_what_the_table_was_not_cut_by_is_said_again(self):
        note = "문장의 'prod/web 리소스 풀' 은(는) 조건으로 적용하지 않았습니다."
        for turns in ((f"prod/web 리소스 풀에 있는 {FULL} 만든 VM",), (f"prod/web 리소스 풀에 있는 {FULL} 만든 VM", "꺼진 것만"), (f"prod/web 리소스 풀에 있는 {FULL} 만든 VM", "꺼진 것만", "켜진 것만")):
            self.assertEqual(head(self.ask(*turns)[0]).count(note), 1, turns)
        self.assertNotIn("적용하지", head(self.ask(f"prod/web 리소스 풀에 있는 {FULL} 만든 VM", f"vmx-15 인 {FULL} 만든 VM", "꺼진 것만")[0]))

    def test_where_there_is_no_such_table_it_is_said(self):
        of = f"하드웨어 버전 21 인 {FULL} 만든 VM"
        for turns in (("꺼진 것만",), ("켜진 것만",), ("VM 업타임", "꺼진 것만"), ("호스트 목록", "꺼진 것만"), (of, "호스트 목록", "꺼진 것만"), (of, "꺼진 것만", "호스트 목록", "켜진 것만"),
                      (of, "esx08 상태", "꺼진 것만"), (of, "안 꺼진 것만"), (f"vmx-15 인 {FULL} 만든 VM 중 백업 안 된 것", "꺼진 것만"), ("rainbow-sr01-ds-01 에 있는 최근 만든 VM 중 esx08 에 있는 것", "꺼진 것만"), (f"하드웨어 버전 21 인 {FULL} 만든 꺼진 VM", "켜진 것만")):
            out, svc = self.ask(*turns)
            self.assertEqual(out.get("error"), "needs_identifiers", turns)
            self.assertIn("어느 목록에서 고를지 알 수 없습니다", out["suggested_reply"], turns)
            self.assertFalse([u for u in svc.asked if "/appliance/" in u], turns)
        self.assertEqual(self.ask(of, "꺼진 것만", log=[(("",), {}), (("ops",), {})])[0].get("error"), "needs_identifiers")         # Operations answered in between
        self.assertEqual(self.ask(of, "꺼진 것만", log=[(("",), {}), (("ops",), {"failed": True})])[0].get("ok"), True)

    def test_the_sentence_that_asks_for_those(self):
        for before, said in (("vmx-21 인 VM", "vmx-21 인 꺼진 VM"), (f"{FULL} 만든 VM 중 vmx-21 인 VM", f"{FULL} 만든 꺼진 VM 중 vmx-21 인 VM"), ("메모리 큰 순으로", ""), ("vmx-21 인 켜진 VM", ""), ("vmx-21 인 일시 중지된 VM", ""), ("", "")):
            self.assertEqual(vm_conditions.in_that_state(before, "꺼진 것만"), said, before)

        self.assertEqual([vm_conditions.nothing_but_a_state(q) for q in ("꺼진 것만", "전원 켜진 것만 알려줘", "꺼진 VM", "꺼진 호스트", "SSH 켜져 있어?")], [True, True, False, False, False])

    def test_in_another_conversation(self):
        async def run(whose):
            svc = D.build(60000)
            for q in (f"하드웨어 버전 21 인 {FULL} 만든 VM", "꺼진 것만"):
                await svc.query(request=q)
            svc._joined_now = (whose or svc._joined_now[0], svc._joined_now[1])
            return await svc.query(request="켜진 것만")
        self.assertEqual([asyncio.run(run(whose)).get("error") for whose in ("", "another")], [None, "needs_identifiers"])

    def test_a_table_that_is_not_that_one_is_not_shown(self):
        of = f"하드웨어 버전 21 인 {FULL} 만든 VM"
        with mock.patch.object(vm_conditions, "in_that_state", lambda *a: "스냅샷 있는 VM"):
            self.assertEqual(self.ask(of, "꺼진 것만")[0].get("error"), "needs_identifiers")
            self.assertNotIn("번째", head(self.ask(of, "꺼진 것만", "나머지 보여줘", limit=5)[0]))
        with mock.patch.object(type(D.build(60000).handoff), "other_answered_later", lambda *_a: True):
            self.assertEqual(self.ask(of, "꺼진 것만")[0].get("error"), "needs_identifiers")

    def test_the_appliance_is_asked_by_its_name(self):
        for q in ("꺼진 거는?", "꺼진 것 5개만", "전원 꺼진 것 중에 큰 것"):
            self.assertFalse([u for u in self.ask(q)[1].asked if u.endswith("/shutdown")], q)
        for q in ("어플라이언스 shutdown 상태", "VCSA 재부팅 예약", "재부팅 예약 있어?", "pending reboot", "vcsa pending action"):
            self.assertTrue([u for u in self.ask(q)[1].asked if u.endswith("/shutdown")], q)

    def test_what_has_a_list_of_its_own_is_as_it_was(self):
        self.assertEqual(self.of("VM 목록", "꺼진 것만"), (63, {"vmx-15", "vmx-21"}, {"POWERED_OFF"}))
        for turns in (("클러스터 목록", "꺼진 것만 보여줘"), ("꺼져 있는 것만 보여줘",), ("Tools 미설치 VM", "꺼진 것만 보여줘")):
            self.assertEqual(many(ask(*turns)), 63, turns)
        # What the first list was of is gone with the order, and so 125 of the whole vCenter were no answer to it.
        # A pool and a folder stay with the order, and those that are on are of them.
        self.assertEqual(sorted(names(self.ask("dev 풀의 VM", "메모리 큰 순으로", "켜진 것만")[0])), sorted(n for n in names(self.ask("dev 풀의 VM")[0]) if ITS[n]["power"] == "POWERED_ON"))
        in_folder = "batch-01 폴더 최근 만든 VM"
        self.assertEqual(sorted(names(self.ask(in_folder, "메모리 큰 순으로", "켜진 것만")[0])), sorted(n for n in names(self.ask(in_folder)[0]) if ITS[n]["power"] == "POWERED_ON"))
        self.assertEqual(self.of("꺼진 VM 목록"), (63, {"vmx-15", "vmx-21"}, {"POWERED_OFF"}))
        self.assertEqual(self.of("vmx-15 인 VM", "꺼진 것만")[1:], ({"vmx-15"}, {"POWERED_OFF"}))


if __name__ == "__main__":
    unittest.main()
