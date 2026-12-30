"""What stands beside a resource pool or a hardware version (T-06, T-24, T-27, T-29, T-30 of the 12-28 run): "dev 리소스 풀을 제외한 VM 목록" was the VMs of dev, and the host and
the memory beside "vmx-21" went without a word. Each list is held against the lab's own VMs."""
import asyncio
import re
import time
import unittest
from unittest import mock

import demo_dryrun as D
from labdays import FULL
from test_applied_1195 import NOT, page
from test_older_rules_1226 import names
from test_period_scope_1195 import ask, head
from test_templates_1195 import ask as with_templates
from vcenter_mcp import vim_client, vm_conditions, vm_scope

HOST = {h["moid"]: h["name"].split(".")[0] for h in D.HOSTS}
POOL = {f"resgroup-{i}": p["name"] for i, p in enumerate(D.POOLS)}


def of(**want):
    """The names of the lab's VMs that are so."""
    fits = {"host": lambda v, x: HOST[v["host"]] == x, "hw": lambda v, x: v["hw"] == x, "memory": lambda v, x: v["mem_mib"] >= x * 1024, "cpu": lambda v, x: v["cpu"] >= x,
            "off": lambda v, x: (v["power"] == "POWERED_OFF") is x, "pools": lambda v, x: POOL[v["pool"]] in x, "days": lambda v, x: (D.NOW - v["created"]).days < x}
    return {v["name"] for v in D.VMS if all(fits[k](v, x) for k, x in want.items())}


OTHERS = {n for n in POOL.values() if n != "dev"}


class TestAPoolLeftOut(unittest.TestCase):
    def test_the_vms_of_the_others(self):
        for q in ("dev 리소스 풀을 제외한 VM 목록", "dev 리소스 풀 빼고 VM 목록 보여줘", "dev 풀 말고 다른 VM 보여줘", "dev 리소스풀에 없는 VM", "dev 리소스 풀에 있지 않은 VM", "dev 리소스 풀에 속하지 않은 VM", "dev 리소스 풀 외의 VM",
                  "dev 리소스 풀 안 쓰는 VM", "dev 리소스 풀이 아닌 VM", "리소스 풀이 dev 가 아닌 VM", "VM 중 dev 리소스 풀에 있는 것 빼고 보여줘", "VM 중 dev 리소스 풀에 없는 것", "DEV 리소스 풀은 빼고 VM 목록",
                  "VMs not in the dev resource pool", "all VMs except the dev resource pool"):
            out = ask(q)
            self.assertEqual(set(names(out)), of(pools=OTHERS), (q, head(out)))
            self.assertIn("dev 리소스 풀의 VM 은 뺐습니다", head(out), q)

    def test_more_than_one_and_another_in_its_place(self):
        self.assertEqual(set(names(ask("dev 와 prod 풀을 제외한 VM"))), of(pools=OTHERS - {"prod"}))
        self.assertEqual(set(names(ask("dev 풀 말고 prod 풀의 VM"))), of(pools={"prod"}))
        self.assertEqual(set(names(ask("dev 리소스 풀을 제외한 vmx-15 VM"))), of(pools=OTHERS, hw="vmx-15"))

    def test_what_comes_next_is_of_them(self):
        first = "dev 리소스 풀을 제외한 VM 목록"
        self.assertEqual(set(names(ask(first, "꺼진 것만"))), of(pools=OTHERS, off=True))
        for then in ("메모리 큰 순으로", "5개만", "이름순으로"):
            for one in (first, "VM 중 dev 리소스 풀에 없는 것"):
                got = set(names(ask(one, then)))
                self.assertTrue(got and got <= of(pools=OTHERS), (one, then))
        self.assertIn("해당 125대의 16~30번째", page(first, "나머지"))
        self.assertIn("dev 리소스 풀의 VM 은 뺐습니다", page(first, "나머지"))

    def test_a_size_beside_it_is_said(self):
        self.assertIn(f"'메모리 16GB 이상' 은(는) 조건으로 {NOT}", head(ask("dev 리소스 풀 빼고 메모리 16GB 이상 VM")))

    def test_its_own_vms_are_as_they_were(self):
        for q in ("dev 리소스 풀의 VM", "dev 리소스 풀의 모든 VM 보여줘", "dev 리소스 풀에 있는 VM 뭐 있어?", "dev 리소스 풀에 있는 VM 말고도 있어?"):
            out = ask(q)
            self.assertEqual((set(names(out)), "뺐습니다" in head(out)), (of(pools={"dev"}), False), q)
        for q in ("dev 풀 말고도 VM", "dev 풀을 제외한 이유", "dev-2 풀을 제외한 VM", "x-dev 풀을 제외한 VM", "dev 풀에 스냅샷 없는 VM", "dev 리소스 풀에서 안 켜진 VM", "dev 폴더를 제외한 VM", "dev 풀의 VM 이 아닌지 확인하는 방법"):
            self.assertEqual(vm_conditions.pools_aside(["dev", "prod"], q)[0], (), q)

    def test_one_whose_pool_was_not_read(self):
        rows = [{"name": "a", "resource_pool": "dev"}, {"name": "b", "resource_pool": "prod"}, {"name": "c", "resource_pool": ""}]
        self.assertIn("리소스 풀을 읽지 못한 VM 1대는 넣지 않았습니다", vm_conditions.pools_left_out(rows, "dev 풀을 제외한 VM"))

        kept = vim_client._resource_pool_refine(rows, "dev 풀을 제외한 VM")
        self.assertEqual([r["name"] for r in kept], ["b"])          # it may be in dev

    def test_not_applied_is_not_said_of_rows_that_are(self):
        # Beside a period the line says that it was not applied: over every pool's then, and it stood over prod's alone.
        for q in (f"{FULL} 만든 VM 중 dev 리소스 풀에 없는 것", f"dev 리소스 풀에 없는 {FULL} 만든 VM", f"dev 리소스 풀을 제외한 {FULL} 만든 VM"):
            out = ask(q)
            noted = re.search(rf"'[^']*풀[^']*' 은\(는\)[^.]*{NOT}", head(out)) is not None
            self.assertEqual(bool(set(names(out)) & of(pools={"dev"})), noted, (q, head(out)))

    def test_no_time_is_lost_on_a_long_one(self):
        start = time.perf_counter()
        for part in ("dev 와 ", "dev 풀 ", "dev, ", "dev 풀의 VM 의 "):
            vm_conditions.pools_aside(["dev", "prod"], (part * 60)[:198])
            vm_conditions.without_gpu((part * 60)[:118])
        self.assertLess(time.perf_counter() - start, 1.0)


class TestAPoolWithNoVm(unittest.TestCase):
    def test_every_way_its_vms_are_asked(self):
        for q in ("dev 리소스 풀의 모든 VM 보여줘", "dev 리소스 풀에 있는 VM 뭐 있어?", "dev 리소스 풀에 있는 VM 뭐가 있어", "dev 풀의 전체 VM 목록", "dev 리소스 풀의 VM 전부 보여줘", "dev 풀에 VM 은 어떤 게 있나요?"):
            self.assertEqual(vm_conditions.said_pools(["Resources", "dev"], q), ["dev"], q)
        for q in ("dev 리소스 풀에 없는 모든 VM", "dev 리소스 풀의 VM 이 뭐야?", "모든 리소스 풀의 VM", "dev 리소스 풀의 모든 VM 삭제해줘", "dev 리소스 풀의 모든 VM 말고 뭐 있어?"):
            self.assertEqual(vm_conditions.said_pools(["Resources", "dev"], q), [], q)


class TestBesideAVersion(unittest.TestCase):
    def test_the_place_and_the_sizes(self):
        for q, want in (("esx08 의 vmx-21 인 VM", dict(host="esx08", hw="vmx-21")), ("esx08 vmx-15 VM 목록", dict(host="esx08", hw="vmx-15")), ("esx09 호스트에 있는 하드웨어 버전 15 VM", dict(host="esx09", hw="vmx-15")),
                        ("vmx-15 인 esx08 VM", dict(host="esx08", hw="vmx-15")), ("하드웨어 버전 21 인 메모리 16GB 이상 VM", dict(hw="vmx-21", memory=16)), ("메모리 16GB 이상 vmx-15 인 VM", dict(hw="vmx-15", memory=16)),
                        ("하드웨어 버전 15 이고 메모리 16GB 이상인 VM", dict(hw="vmx-15", memory=16)), ("vmx-21 인 VM 중 CPU 8개 이상인 것", dict(hw="vmx-21", cpu=8)),
                        ("esx08 의 vmx-21 인 메모리 16GB 이상 VM", dict(host="esx08", hw="vmx-21", memory=16)), ("esx08 의 vmx-21 인 꺼진 VM", dict(host="esx08", hw="vmx-21", off=True)), ("rainbow-cluster 의 vmx-15 인 VM", dict(hw="vmx-15"))):
            out = ask(q)
            self.assertEqual(set(names(out)), of(**want), (q, head(out)))
            self.assertRegex(head(out), r"조건도 함께 적용했습니다", q)
            self.assertNotIn(NOT, head(out), q)

    def test_what_comes_next_is_of_them(self):
        first = "esx08 의 vmx-21 인 VM"
        self.assertEqual(set(names(ask(first, "꺼진 것만"))), of(host="esx08", hw="vmx-21", off=True))
        for then in ("5개만", "메모리 큰 순으로", "이름순으로"):
            got = set(names(ask(first, then)))
            self.assertTrue(got and got <= of(host="esx08", hw="vmx-21"), then)
        self.assertIn(f"해당 {len(of(host='esx08', hw='vmx-21'))}대의 16~30번째", page(first, "나머지"))

    def test_none_of_them(self):
        self.assertRegex(head(ask("esx08 의 vmx-11 인 VM")), r"^하드웨어 버전 11인 VM 이 그 조건에는 없습니다\(전체 188대 확인\)\. esx08\.rainbow\.lab 호스트")

    def test_what_is_not_read_is_said(self):
        for q, said in (("esx08 의 하드웨어 버전 19 이하인 VM 보여줘", "하드웨어 버전 19 이하인"), ("esx08 의 백업 안 된 vmx-21 VM", "esx08.rainbow.lab"), ("esx99 의 vmx-21 인 VM", "esx99"), ("vmx-21 메모리 16GB 이상 백업 안 된 VM", "메모리 16GB 이상"), ("dev 리소스 풀의 vmx-21 인 메모리 16GB 이상 VM", "메모리 16GB 이상")):
            self.assertRegex(head(ask(q)), rf"'{re.escape(said)}' 은\(는\)[^.]*{NOT}", q)

    def test_a_version_that_was_not_read_is_not_none(self):
        def blank(which):
            svc = D.build(60000)
            read = svc.vim.collect

            async def collect(kind, props):
                return [dict(r, **{"config.version": None}) if kind == "VirtualMachine" and "config.version" in r and which(r) else r for r in await read(kind, props)]
            svc.vim.collect = collect
            return svc
        on_esx08 = lambda r: getattr(r.get("runtime.host"), "_moId", "") == "host-0"                      # noqa: E731
        for q in ("esx08 의 vmx-15 VM", "esx08 호스트의 vmx-15 VM"):
            line = head(asyncio.run(blank(on_esx08).query(request=q)))
            self.assertIn("버전을 읽지 못한 VM 47대는 넣지 않았습니다", line, q)
            self.assertNotIn("없습니다", line, q)
        self.assertIn("버전을 읽지 못한 VM", head(asyncio.run(blank(lambda r: True).query(request="하드웨어 버전 15 인 메모리 16GB 이상 VM"))))

    def test_what_the_joined_table_took_them_by_is_not_said_to_be_left_out(self):
        net = {n["moid"]: n["name"] for n in D.NETS}
        for q in ("pg-vlan-100 네트워크에 붙은 vmx-15 VM", "pg-vlan-100 네트워크에 연결된 꺼진 vmx-15 VM"):
            out = ask(q)
            self.assertLessEqual(set(names(out)), {v["name"] for v in D.VMS if net[v["net"]] == "pg-vlan-100"} & of(hw="vmx-15"), q)
            self.assertTrue(names(out), q)
            self.assertNotIn(NOT, head(out), q)

    def test_a_host_with_templates_alone(self):
        for q in ("esx12 의 vmx-21 인 VM", "esx12 호스트의 vmx-21 VM"):
            self.assertRegex(head(with_templates(q)), r"^esx12\.rainbow\.lab 호스트에 조건에 맞는 VM 은 0대이고, 템플릿 2개\(only-1, only-2\)가 있습니다\.$", q)
        for q in ("esx08 의 vmx-11 인 VM", "esx12 의 vmx-15 VM"):             # and the templates are of another version
            line = head(with_templates(q))
            self.assertRegex(line, r"없습니다\(전체 188대 확인\)\. esx(?:08|12)\.rainbow\.lab 호스트", q)
            self.assertNotIn("47대", line)
        line = head(with_templates("esx12 호스트의 vmx-15 VM"))
        self.assertRegex(line, r"0대가 해당합니다\. esx12")
        self.assertNotIn("템플릿", line)

    def test_a_pool_by_its_name_alone(self):
        with mock.patch.dict(D.POOLS[1], name="dev-01"):                     # no word of a pool in the sentence, and its table does not read it
            out = ask("dev-01 의 vmx-15 인 VM")
        self.assertEqual(set(names(out)), of(hw="vmx-15"))
        self.assertIn(f"'dev-01' 은(는) 조건으로 {NOT}", head(out))

    def test_the_version_alone_reads_nothing_more(self):
        for q in ("vmx-21 인 VM", "VM 하드웨어 버전 보여줘", "vmx-21 인 꺼진 VM", "vmx-21 로 업그레이드할 esx08 의 VM", "esx08 에서 vmx-21 이 지원하는 최대 CPU", "dev 리소스 풀의 vmx-21 인 VM"):
            self.assertIsNone(vm_scope.beside_a_version(q), q)
        self.assertEqual(head(ask("vmx-15 인 VM")), "전체 188대 중 21대가 해당합니다.")


class TestAPeriodAndAVersion(unittest.TestCase):
    def test_the_version_beside_a_size(self):
        for q, want in ((f"{FULL} 만든 VM 메모리 16GB 이상 vmx-15", dict(hw="vmx-15", memory=16)), (f"{FULL} 만든 VM 중 vmx-15 이고 메모리 16GB 이상인 것", dict(hw="vmx-15", memory=16)), (f"esx08 의 {FULL} 만든 vmx-15 VM 중 메모리 16GB 이상인 것", dict(hw="vmx-15", host="esx08", memory=16))):
            for then in ((), ("꺼진 것만",), ("메모리 큰 순으로",)):
                out = ask(q, *then)
                self.assertLessEqual(set(names(out)), of(**want, **({"off": True} if then == ("꺼진 것만",) else {})), (q, then))
                self.assertTrue(names(out), (q, then))
                self.assertIn("하드웨어 버전 15 조건도 적용했습니다", head(out))
                self.assertNotIn(NOT, head(out))
        self.assertEqual(set(names(ask("최근 7일 만든 VM 메모리 4GB 이상 vmx-15"))), of(hw="vmx-15", days=7))

    def test_a_word_beside_the_version_is_still_said(self):
        for q in (f"esx08 에서 {FULL} 만든 web vmx-15 VM", f"esx08 에서 {FULL} 만든 vmx-15 VM"):          # and the version with no size beside it, as it was
            self.assertIn(NOT, head(ask(q)), q)

    def test_a_template_of_another_version(self):
        out = with_templates(f"{FULL} 만든 VM 메모리 4GB 이상 vmx-11")
        self.assertNotIn("templates", out, head(out))


class TestWithoutAGpu(unittest.TestCase):
    GPU = {"ks-llmtest3win", "ks-llmtest4win", "ks-llmtest5win"}

    def test_those_that_have_none(self):
        rest = {v["name"] for v in D.VMS} - self.GPU
        for turns in (("GPU 없는 VM",), ("vGPU 없는 VM 목록 보여줘",), ("GPU 안 쓰는 VM",), ("GPU 없는 VM", "메모리 큰 순으로")):
            out = ask(*turns)
            self.assertEqual(set(names(out)), rest, turns)
            self.assertIn("GPU 가 붙지 않은 VM", head(out))
        out = ask("GPU 없는 VM", "메모리 큰 순으로 5개만")
        self.assertLessEqual(set(names(out)), of(memory=32))
        self.assertNotIn(vm_scope.UNSORTED, head(out))
        self.assertEqual(set(names(ask("GPU 없는 꺼진 VM"))), rest & of(off=True))

    def test_an_order_it_has_no_column_of_is_said(self):
        for order in ("디스크 큰 순으로", "이름 역순으로", "오래된 순으로"):
            self.assertIn(vm_scope.UNSORTED, head(ask(f"GPU 없는 VM {order}")), order)
        self.assertIn(vm_scope.UNSORTED, head(ask("GPU 없는 VM", "디스크 큰 순으로")))
        self.assertNotIn(vm_scope.UNSORTED, head(ask("GPU 없는 VM CPU 많은 순으로")))

    def test_the_next_page_is_named_by_them(self):
        self.assertTrue(page("GPU 없는 VM", "나머지").startswith("GPU 없는 VM 이어서"))

    def test_devices_that_were_not_read(self):
        svc = D.build(60000)
        read = svc.vim.collect

        async def collect(kind, props):
            return [dict(r, **{"config.hardware.device": None}) if r.get("name") in ("bvx-testvm00", "bvx-testvm01") else r for r in await read(kind, props)]
        svc.vim.collect = collect
        out = asyncio.run(svc.query(request="GPU 없는 VM", limit=300))
        self.assertIn("장치를 읽지 못한 VM 2대는 넣지 않았습니다", head(out))
        self.assertEqual(len(names(out)), 183)
        self.assertFalse({"bvx-testvm00", "bvx-testvm01"} & names(out))

    def test_those_that_have_one_are_as_they_were(self):
        for turns in (("GPU VM",), ("GPU VM", "메모리 큰 순으로"), ("GPU 쓰는 VM",)):
            self.assertLessEqual(self.GPU, set(names(ask(*turns))), turns)
        for q in ("GPU 없는 호스트", "GPU 없는 VM 원인", "GPU 없는 VM 에 GPU 붙이는 방법", "GPU VM 목록"):
            self.assertFalse(vm_conditions.without_gpu(q), q)


if __name__ == "__main__":
    unittest.main()
