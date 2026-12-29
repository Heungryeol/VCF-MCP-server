""""esx08 과 esx09 의 VM"·"esx08 의 dev 리소스 풀 VM" 이 장소를 말없이 버리던 것 (wave 4 of 12-28)."""
import asyncio
import unittest

import demo_dryrun as D
from test_applied_1195 import NOT, page
from test_beside_pool_and_version_1228 import POOL, of
from test_older_rules_1226 import names, named
from test_period_scope_1195 import ask, head
from vcenter_mcp import vm_scope

TWO = of(host="esx08") | of(host="esx09")


class TestTwoPlaces(unittest.TestCase):
    def test_either_of_them(self):
        for q in ("esx08 과 esx09 의 VM", "esx08, esx09 의 VM 목록", "esx08 과 esx09 VM", "esx08 이랑 esx09 에 있는 VM 보여줘", "VMs on esx08 and esx09", "esx08 의 VM 과 esx09 의 VM", "esx08 과 esx09 의 VM 이름"):
            out = ask(q)
            self.assertEqual(set(names(out)), TWO, (q, head(out)))
            self.assertIn("esx08.rainbow.lab 호스트, esx09.rainbow.lab 호스트의 VM 94대", head(out), q)
            self.assertNotIn("resolved_name", out)
        self.assertEqual(set(names(ask("esx08 과 esx09 의 꺼진 VM"))), of(host="esx08", off=True) | of(host="esx09", off=True))
        self.assertIn("VM 은 94대입니다", head(ask("esx08 과 esx09 의 VM 몇 대야?")))

    def test_both_at_once(self):
        want = of(host="esx08", pools={"dev"})
        for q in ("esx08 의 dev 리소스 풀 VM", "esx08 의 dev 리소스 풀의 VM", "dev 리소스 풀의 esx08 VM", "esx08 의 VM 중 dev 리소스 풀에 있는 것", "dev 리소스 풀 VM 중 esx08 에 있는 것", "esx08 dev 풀 VM"):
            self.assertEqual(set(names(ask(q))), want, q)
        self.assertEqual(set(names(named("esx08 의 dev 리소스 풀 VM", "esx08"))), want)

    def test_the_next_ones_are_of_them(self):
        for first, want in (("esx08 과 esx09 의 VM", TWO), ("esx08 의 dev 리소스 풀 VM", of(host="esx08", pools={"dev"})), ("esx08 의 VM 중 dev 리소스 풀에 있는 것", of(host="esx08", pools={"dev"}))):
            self.assertEqual(set(names(ask(first, "꺼진 것만"))), want & of(off=True), first)
            self.assertEqual(set(names(ask(first, "메모리 큰 순으로"))), want, first)
            few = set(names(ask(first, "5개만")))
            self.assertTrue(len(few) == 5 and few <= want, first)
        self.assertIn("94대 중 16~30번째", page("esx08 과 esx09 의 VM", "나머지"))

    def test_what_is_not_applied_is_said(self):
        for q, said in (("esx08 과 esx99 의 VM", "esx99"), ("esx98 과 esx99 의 VM", "esx98, esx99"), ("esx08 의 nope 리소스 풀 VM", "nope 리소스 풀"), ("esx08 의 dev 리소스 풀 VM 삭제해줘", "dev 리소스 풀")):
            self.assertEqual(head(ask(q)).count(f"'{said}' 은(는) 조건으로 {NOT}"), 1, q)
        self.assertEqual(head(ask("esx08 과 esx09 의 백업 안 된 VM")).count(NOT), 1)

    def test_other_sentences(self):
        for q in ("esx08 의 VM", "dev 리소스 풀의 VM", "dev 와 prod 리소스 풀의 VM", "esx08 말고 esx09 의 VM", "esx08 과 esx09 비교", "esx08 과 esx09 의 업링크", "esx08 에서 esx09 로 옮긴 VM", "esx08 의 리소스 풀별 VM", "bvx-testvm01, bvx-testvm02 VM",
                  "esx08 과 esx09 의 VM 비교", "esx08 과 esx09 의 올해 만든 VM", "esx08 의 dev 리소스 풀 설정"):
            self.assertIsNone(vm_scope.joint(q), q)
        self.assertEqual(set(POOL.values()) & {"dev"}, {"dev"})
    def test_a_pool_that_was_not_read(self):
        def blank(prop, every=False):
            svc = D.build(60000)
            read, held = svc.vim.collect, []

            async def collect(kind, props):
                rows = await read(kind, props)
                on = [r for r in rows if getattr(r.get("runtime.host"), "_moId", "") == "host-0"] if kind == "VirtualMachine" and prop in props else []
                held[:] = on if every else on[:3]
                return [dict(r, **{prop: None}) if any(r is h for h in held) else r for r in rows]
            svc.vim.collect = collect
            return head(asyncio.run(svc.query(request="esx08 의 dev 리소스 풀 VM")))
        for line in (blank("resourcePool"), blank("resourcePool", every=True)):
            self.assertIn("어느 호스트나 리소스 풀에 있는지 읽지 못했습니다", line)


if __name__ == "__main__":
    unittest.main()
