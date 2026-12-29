"""다른 조건이 붙은 "GPU 없는 VM" 이 GPU 있는 VM 을 답하던 것 (wave 4 of 12-28)."""
import asyncio
import unittest

import demo_dryrun as D
from test_applied_1195 import NOT, page
from test_beside_pool_and_version_1228 import of
from test_older_rules_1226 import names, named
from test_period_scope_1195 import ask, head
from vcenter_mcp import vm_conditions

GPU = {"ks-llmtest3win", "ks-llmtest4win", "ks-llmtest5win"}
ALL = {v["name"] for v in D.VMS}
TWO = of(host="esx08") | of(host="esx09")


class TestWithoutAGpuAndMore(unittest.TestCase):
    def test_the_condition_is_applied(self):
        for turns, want in ((("dev 리소스 풀의 GPU 없는 VM",), of(pools={"dev"})), (("esx08 과 esx09 의 GPU 없는 VM",), TWO), (("VMs without GPU on esx08 and esx09",), TWO),
                            (("esx08 VM", "GPU 없는 것만"), of(host="esx08")), (("dev 리소스 풀 VM", "GPU 없는 것만 보여줘"), of(pools={"dev"})), (("꺼진 VM", "GPU 없는 것만"), of(off=True)),
                            (("powered off VMs without GPU",), of(off=True)), (("VMs without a GPU that are powered off",), of(off=True)), (("GPU 없는 메모리 16GB 이상 VM",), of(memory=16)),
                            (("메모리 16GB 이상이고 GPU 없는 VM",), of(memory=16)), (("GPU 없는 VM 중 메모리 16GB 이상인 것",), of(memory=16)), (("GPU 없는 VM 중 esx08 에 있는 것",), of(host="esx08")),
                            (("esx08 의 GPU 없는 dev 리소스 풀 VM",), of(host="esx08", pools={"dev"})), (("esx08 말고 GPU 없는 메모리 16GB 이상 VM",), of(memory=16) - of(host="esx08"))):
            out = ask(*turns)
            self.assertEqual(set(names(out)), want - GPU, (turns, head(out)))
            self.assertIn("GPU 가 붙지 않은 VM", head(out), turns)
            self.assertNotIn(NOT, head(out), turns)

    def test_the_guest_system(self):
        for q in ("GPU 없는 Windows VM", "Windows VM 중 GPU 없는 것", "Windows VMs without GPU", "GPU 없는 Linux VM", "GPU 빼고 우분투 VM 목록"):
            out = ask(q)
            self.assertFalse(set(names(out)) & GPU, q)
            self.assertIn("조건도 함께 적용했습니다", head(out), q)
            self.assertNotIn("고른 목록이 아닙니다", head(out), q)

    def test_what_is_not_read_is_said(self):
        for q, said in (("GPU 없는 VM 중 백업 안 된 것", "백업 안 된"), ("태그 없는 GPU 없는 VM", "태그 없는"), ("nope 리소스 풀의 GPU 없는 VM", "nope"), ("GPU 있는 호스트의 GPU 없는 VM", "GPU 있는 호스트")):
            out = ask(q)
            self.assertEqual(set(names(out)), ALL - GPU, q)
            self.assertIn(f"'{said}' 은(는) 조건으로 {NOT}", head(out), q)
        self.assertIn(f"'백업 안 된' 은(는) 조건으로 {NOT}", page("GPU 없는 VM 중 백업 안 된 것", "나머지"))

    def test_the_next_ones_are_of_them(self):
        for then in ("5개만", "메모리 큰 순으로"):
            got = set(names(ask("dev 리소스 풀의 GPU 없는 VM", then)))
            self.assertTrue(got and got <= of(pools={"dev"}) - GPU, then)
        self.assertIn("dev 리소스 풀 조건도 함께 적용했습니다", page("dev 리소스 풀의 GPU 없는 VM", "나머지"))

    def test_the_name_sent_beside_it(self):
        self.assertEqual(set(names(named("dev 리소스 풀의 GPU 없는 VM", "dev"))), of(pools={"dev"}) - GPU)
        for out in (ask("esx99 의 GPU 없는 VM"), named("web-01 의 GPU 없는 VM", "web-01")):
            self.assertFalse(names(out))

    def test_devices_that_were_not_read(self):
        svc = D.build(60000)
        read = svc.vim.collect

        async def collect(kind, props):
            return [dict(r, **{"config.hardware.device": None}) if "config.hardware.device" in r else r for r in await read(kind, props)]
        svc.vim.collect = collect
        self.assertIn("장치를 읽지 못한 VM", head(asyncio.run(svc.query(request="dev 리소스 풀의 GPU 없는 VM"))))

    def test_other_sentences(self):
        for q in ("GPU VM 목록", "GPU 있는 Windows VM", "GPU 없는 VM 과 있는 VM", "GPU 없는 VM 말고 GPU VM", "GPU 드라이버 없는 VM", "VMs without GPU drivers", "GPU 없는 호스트", "GPU 없는 호스트의 VM", "GPU 말고 CPU 많은 VM",
                  "ks-llmtest4win GPU 없는 VM 이야?", "GPU 가 붙어 있지 않은 VM 에 GPU 추가하는 방법", "GPU 없는 Windows VM 만드는 방법"):
            self.assertEqual(vm_conditions.gpu_aside(q), "", q)
        self.assertLessEqual(set(names(ask("dev 리소스 풀의 GPU VM"))), GPU | {"(할당 없음)"})
    def test_under_the_vms_of_a_guest_system(self):
        async def go(*turns):
            svc = D.build(60000)
            for q in turns:
                out = await svc.query(request=q, limit=15)
            return out
        first = asyncio.run(go("Linux VM 목록", "GPU 없는 것만"))
        self.assertEqual(len(names(first)), 15)
        self.assertIn("16~30번째", head(asyncio.run(go("Linux VM 목록", "GPU 없는 것만", "나머지"))))


if __name__ == "__main__":
    unittest.main()
