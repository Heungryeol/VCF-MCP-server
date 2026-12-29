"""What the older rules answer goes on by them where the newer ones do not read the sentence for certain (QA of 09e02bb0): each time an answer was lost in #1226, a rule had been
taken out, or a newer one had come before it."""
import asyncio
import itertools
import unittest

import demo_dryrun as D
from labdays import FULL, made
from test_applied_1195 import page
from test_period_scope_1195 import NOW, ask, head, many, rows
from vcenter_mcp import vm_period, vm_scope


def names(out):
    return {r["name"] for r in rows(out)}


def named(q, name):
    return asyncio.run(D.build(60000).query(request=q, name=name, limit=300))


class TestTheHostOfAVm(unittest.TestCase):
    def test_every_way_it_is_asked(self):
        # "VM 1대가 해당합니다", with no word of the host, for the first two of these.
        asks = (("메모리 얼마나 남았어?", "메모리 30%"), ("업타임 얼마나 돼?", "업타임"), ("메모리은?", "메모리 30%"), ("업타임", "업타임"), ("버전 알려줘", "VMware ESXi 9"), ("정보", "Lenovo"))
        for verb, (asked, said) in itertools.product(("이 있는", "이 떠 있는", "이 도는", "이 돌고 있는", "이 실행 중인", " VM 이 올라가 있는"), asks):
            out = ask(f"bvx-testvm01{verb} 호스트 {asked}")
            with self.subTest(verb=verb, asked=asked):
                self.assertIn("esx09.rainbow.lab", head(out))
                self.assertIn(said, head(out))

    def test_that_host_is_the_one_it_is_on(self):
        # "그 호스트" asked back, and with the host shown last as the name every VM came (review of 149ab454).
        for q in ("bvx-testvm01 돌고 있는 그 호스트", "bvx-testvm01 돌고 있는 그 호스트 뭐야?", "bvx-testvm01 이 떠 있는 이 호스트", "bvx-testvm01 이 있는 그 호스트", "bvx-testvm01 이 있는 저 호스트 알려줘"):
            for out in (ask(q), named(q, "esx08"), ask("esx08 버전", q)):
                self.assertRegex(head(out), r"bvx-testvm01 은\(는\) 호스트 esx09\.rainbow\.lab 에 있습니다\. esx09\.rainbow\.lab: Lenovo", q)
        for out in (named("bvx-testvm01 이 있는 그 호스트 버전 얼마나 돼?", "esx08"), ask("bvx-testvm01 이 있는 그 호스트 버전")):
            self.assertRegex(head(out), r"esx09\.rainbow\.lab 에 있습니다\. esx09\.rainbow\.lab: VMware ESXi 9")
        for q in ("bvx-testvm01 이 떠 있는 호스트 뭐야?", "bvx-testvm01 이 있는 호스트"):
            self.assertRegex(head(ask(q)), r"^bvx-testvm01 은\(는\) esx09\.rainbow\.lab 에 있습니다\.", q)

    def test_what_the_newer_one_reads_is_its_own(self):
        for asked, said in (("NIC 상태", "물리 NIC"), ("CPU 모델 뭐야?", "ThinkSystem"), ("관리 IP", "관리 IP")):
            self.assertIn(said, head(ask(f"bvx-testvm01 이 돌고 있는 호스트 {asked}")), asked)
        self.assertIn("'Ubuntu-22.04' 이라는 이름의 VM 이나 클러스터가 없습니다", head(ask("Ubuntu-22.04 돌고 있는 호스트 버전")))

    def test_a_cluster_in_the_vms_place(self):
        # "'rainbow-cluster' 이라는 이름의 VM 이나 클러스터가 없습니다", for the hosts of that cluster (R7-1).
        for q in ("rainbow-cluster 실행 중인 호스트 버전", "rainbow-cluster 배치된 호스트 버전 알려줘", "rainbow-cluster 돌고 있는 ESXi 호스트 버전", "RAINBOW-CLUSTER 가 구동 중인 호스트 메모리"):
            self.assertIn("클러스터의 ESXi 호스트 4대", head(ask(q)), q)
            self.assertEqual(4, len(rows(ask(q))), q)
        out = ask("esx10 상세", "rainbow-cluster 실행 중인 그 호스트 버전")
        self.assertIn("esx10.rainbow.lab: VMware ESXi 9", head(out))
        self.assertEqual(1, len(rows(out)))

    def test_another_place_beside_that_host(self):
        for place in ("rainbow-sr01-ds-01", "web-servers", "rainbow-dc"):
            for q in (f"{place} 구동 중인 그 호스트 버전", f"{place} 배치된 이 호스트 버전", f"{place} 구동 중인 그 호스트 하드웨어"):
                self.assertRegex(head(ask("esx10 상세", q)), r"^esx10\.rainbow\.lab: ", q)
            self.assertFalse(ask("esx10 상세", f"{place} 구동 중인 그 호스트 뭐야?").get("error"), place)      # a sentence host_of_asked does not read
            self.assertIn(f"'{place}' 이라는 이름의 VM 이나 클러스터가 없습니다", head(ask(f"{place} 실행 중인 호스트 버전")))       # nothing of theirs, by the older rules either

    def test_a_name_that_is_nothing_here_is_still_a_missing_vm(self):
        for q in ("no-such-vm01 실행 중인 호스트 버전", "no-such-vm01 구동 중인 그 호스트 버전"):
            self.assertIn("'no-such-vm01' 이라는 이름의 VM 이나 클러스터가 없습니다", head(ask("esx10 상세", q)), q)
        self.assertNotIn("esx10", head(ask("esx10 상세", "bvx-testvm01 구동 중인 그 호스트 버전")))

    def test_clusters_that_were_not_read(self):
        # Whether the name is a cluster's is not known then: not said to be a VM that is missing.
        service = D.build(60000)
        read = service.vim.collect

        async def collect(kind, properties):
            if kind == "ClusterComputeResource":
                raise RuntimeError("no permission")
            return await read(kind, properties)
        service.vim.collect = collect
        self.assertNotIn("이름의 VM 이나 클러스터가 없습니다", head(asyncio.run(service.query(request="rainbow-cluster 실행 중인 호스트 버전", limit=15))))


class TestAfterTheListOfAnotherTable(unittest.TestCase):
    CUTS = ("메모리 큰 순으로", "메모리 큰 순으로 5개만")

    def test_what_comes_next_is_of_that_list(self):
        # "GPU VM", then "상위 3개": three of all 188.
        for first, then in ((f, t) for f, ts in (("GPU VM", (*self.CUTS, "상위 3개")), ("vGPU VM 목록", (*self.CUTS, "상위 3개")), ("vmx-15 VM", (*self.CUTS, "이름순으로", "꺼진 것만", "5개만")),
                                                 ("prod 리소스 풀의 VM", (*self.CUTS, "이름순으로", "꺼진 것만", "5개만"))) for t in ts):
            of, out = names(ask(first)), ask(first, then)
            with self.subTest(first=first, then=then):
                self.assertTrue(names(out))
                self.assertLessEqual(names(out), of, head(out))

    def test_the_order_of_use_and_the_last_ones(self):
        self.assertLessEqual(names(ask("GPU VM", "메모리 많이 쓰는 순으로")), names(ask("GPU VM")))
        self.assertFalse(ask("GPU VM", "메모리 많이 쓰는 순으로").get("error"))
        for place in ("rainbow-sr01-ds-01", "pg-vlan-101", "esx08"):          # not cut by it, and said so
            self.assertIn(f"앞에서 보던 '{place}' 은(는) 조건으로 적용하지 않았습니다", page(f"{place} 의 VM", "하위 5개만"))

    def test_a_number_is_not_the_whole_vcenters(self):
        for first in ("GPU VM", "NIC 2개 VM", "Tools 없는 VM", "prod 리소스 풀의 꺼진 VM", "dev 리소스 풀의 켜진 VM", f"prod 리소스 풀의 {FULL} 만든 VM"):
            self.assertNotRegex(head(ask(first, "몇 대야?")), r"188|\d+대", first)

    def test_a_pool_of_a_period_page_by_page(self):
        for pool in ("prod", "dev"):
            first = f"{pool} 리소스 풀의 {FULL} 만든 VM"
            n = many(ask(first))
            self.assertLess(n, made(FULL))
            self.assertIn(f"해당 {n}대의 16~30번째", page(first, "나머지"))

    def test_what_the_newer_readers_do_not_hold_of_a_pool(self):
        # Each was of every VM of the vCenter, with no word of the pool; none of dev's or prod's is meant by it.
        in_prod = names(ask("prod 리소스 풀의 VM"))
        for q in (f"prod 리소스 풀의 {FULL} 추가된 켜진 VM 중 메모리 16GB 이상인 것", f"prod 리소스 풀에서 {FULL} 추가된 켜진 VM CPU 적은 순으로"):
            self.assertLessEqual(names(ask(q)), in_prod, q)
        self.assertLessEqual(names(ask(f"prod 리소스 풀에 있는 {FULL} 만든 꺼진 VM 중 rainbow-cluster 에 있는 것")), in_prod)
        for first in (f"prod 리소스 풀의 {FULL} 만든 VM", f"prod 리소스 풀에 있는 {FULL} 만든 VM 중 스냅샷 없는 것 이름순"):
            self.assertTrue(ask(first, "올해는?").get("error"), first)
            self.assertTrue(ask(first, "이름순으로", "올해는?").get("error"), first)

    def test_and_leave_it_to_the_table_of_the_pools(self):
        for q in ("prod 리소스 풀의 지난달 신규 꺼진 VM", f"prod 리소스 풀의 {FULL} 만든 VM 중 CPU 8개인 것", "prod 리소스 풀에서 이번 달 VM 생성 현황 중 꺼진 것만"):
            self.assertIsNone(vm_period.asked(q, NOW), q)
        two = vm_period.parse(f"prod 리소스 풀의 {FULL} 만든 VM 중 esx08 에 있는 것", NOW)
        self.assertEqual(two.place if two else "", "")                               # not of the second place, with no word of the first
        self.assertIsNotNone(vm_period.asked(f"esx08 의 {FULL} 만든 VM 중 CPU 8개인 것", NOW))

    def test_which_lists_are_cut_by_a_value(self):
        for used, last, by_value in (({"query": "vm_in_place"}, "esx08 의 올해 만든 VM", True), ({"query": "vm_created"}, "작년에 만든 VM", True), ({"op_id": "get_api_vcenter_vm"}, "꺼진 VM", True), ({"op_id": "get_api_vcenter_vm"}, "CPU 적은 순 VM", True),
                                     ({"op_id": "get_api_vcenter_vm"}, "GPU VM", False), ({"query": "vm_hardware_version"}, "vmx-15 VM", False), ({"query": "vm_created+vm_tools"}, "올해 만든 VM 중 Tools 없는 거", False),
                                     *(({"query": "vm_in_place"}, f"x-1 {kind}의 VM 목록", False) for kind in ("리소스 풀", "폴더", "vApp", "데이터센터", "데이터스토어 클러스터")), ({}, "호스트 목록", False)):
            self.assertIs(vm_scope.of_a_value(used, last), by_value, (used, last))

    def test_a_pool_sent_as_the_name(self):
        for q in ("꺼진 VM 몇 대야?", "VM 몇 대야?", "켜진 VM"):
            self.assertNotIn("188", head(named(q, "dev")), q)

    def test_a_place_the_value_reads_is_still_of_it(self):
        for first, host in ((f"esx08 호스트의 {FULL} 만든 VM", "esx08"), (f"esx08 의 {FULL} 만든 VM 목록", "esx08")):
            self.assertEqual(many(ask(first, "꺼진 것만")), made(FULL, off=True, host=host), first)
        self.assertEqual(vm_period.of_a_place("prod 리소스 풀의 올해 만든 VM", NOW)[0], "prod 리소스 풀")


if __name__ == "__main__":
    unittest.main()
