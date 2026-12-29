"""One VM's power state has a first line (158, 2026-12-28, sweep question 39): it went out as {"state": "POWERED_ON"} alone."""
from __future__ import annotations

import asyncio
import unittest

import demo_dryrun
from vcenter_mcp.tools import _power_line, slim_result


def ask(q, **more):
    return slim_result(asyncio.run(demo_dryrun.build(cap=2000).query(request=q, limit=15, **more)))


class TestPowerLine(unittest.TestCase):

    def test_the_state_is_said(self):
        for q, more in (("bvx-testvm01 전원 상태만 알려줘", {}), ("bvx-testvm01 전원 상태", {}), ("bvx-testvm01 어제 전원 상태", {}), ("전원 상태만 알려줘", {"name": "bvx-testvm01"})):
            with self.subTest(q):
                out = ask(q, **more)
                self.assertEqual(out["headline"], "bvx-testvm01 의 지금 전원 상태: 켜짐(POWERED_ON).")
                self.assertEqual(out["data"], {"state": "POWERED_ON"})
        self.assertEqual(ask("bvx-testvm00 전원 상태 확인")["headline"], "bvx-testvm00 의 지금 전원 상태: 꺼짐(POWERED_OFF).")

    def test_only_a_state_that_is_known_of_a_vm_that_is_named(self):
        good = {"ok": True, "resolved_name": "a", "data": {"state": "SUSPENDED"}, "used": {"op_id": "get_api_vcenter_vm"}}
        self.assertEqual(_power_line(good), "a 의 지금 전원 상태: 일시 중지(SUSPENDED).")
        for other in ({"data": {"state": "UNKNOWN"}}, {"data": {"state": None}}, {"data": {"state": "POWERED_ON", "x": 1}}, {"data": []},
                      {"resolved_name": ""}, {"ok": False}, {"used": {"op_id": "get_api_vcenter_host"}}, {"used": None}):
            with self.subTest(other):
                self.assertEqual(_power_line({**good, **other}), "")

    def test_an_order_keeps_its_own_line(self):
        self.assertTrue(ask("power off bvx-testvm01 vm")["headline"].startswith("이 서버는 읽기 전용이라"))


if __name__ == "__main__":
    unittest.main()
