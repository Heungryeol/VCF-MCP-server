"""Every demo question answers cleanly against the synthetic vCenter."""
import asyncio
import unittest

import demo_dryrun
from vcenter_mcp.tools import slim_result, wire_len


class TestDemoQuestions(unittest.TestCase):
    def test_every_question_is_ok_and_within_the_cap(self):
        svc = demo_dryrun.build()
        cap = svc.config.max_response_chars
        failures = []
        for number, sentence, name in demo_dryrun.QUESTIONS:
            out = slim_result(asyncio.run(svc.query(request=sentence, name=name,
                                                    limit=15)))
            if out.get("error"):
                failures.append(f"[{number}] error {out.get('error')}")
            elif wire_len(out) > cap:
                failures.append(f"[{number}] {wire_len(out)} > {cap}")
            elif not (out.get("headline") or out.get("table")
                      or (isinstance(out.get("data"), dict)
                          and (out["data"].get("table") or out["data"].get("name")))):
                failures.append(f"[{number}] no table or headline")
        self.assertEqual(failures, [])

    def test_the_conditions_are_applied(self):
        svc = demo_dryrun.build()
        ask = lambda q: slim_result(asyncio.run(svc.query(request=q, limit=15)))
        out = ask("CPU 4개 이상이면서 꺼져 있는 VM 알려줘")
        self.assertIn("cpu_count >= 4", out["filter"])
        self.assertIn("power: 63 of 188", out["filter"])
        out = ask("꺼진 VM 중 실사용 용량이 가장 큰 5개")
        self.assertEqual(out["matched"], "63 of 188")
        self.assertNotIn("poweredOn", out["data"]["table"])
        out = ask("CPU 8개 이상인 VM 중 메모리가 가장 큰 3개")
        self.assertEqual(out["data"]["table"].count("\n") - 1, 3)
        out = ask("꺼진 VM 중에 스냅샷 있는 것")
        self.assertEqual(out["matched"], "6 of 18")
        # The fixture dates VMs from today, so the count moves with the
        # calendar; ask the fixture, do not hard-code it.
        month = f"{demo_dryrun.this_month()}월"
        expected = f"{demo_dryrun.created_this_month()} of 188"
        out = ask(f"{month}에 만들어진 VM들이 Tools는 깔려 있어?")
        self.assertEqual(out["matched"], expected)
        self.assertIn("tools_status", out["data"]["table"])


if __name__ == "__main__":
    unittest.main()


class TestJoinedSweepPaging(unittest.TestCase):
    """"9월에 만든 VM들이 Tools는" then "나머지 보여줘": page two stays inside
    the 5 matched VMs, not all 188."""

    def test_second_page_keeps_the_join(self):
        if demo_dryrun.created_this_month() <= 15:
            # 픽스처는 VM 생성일을 오늘 기준으로 흩뿌린다. 달 초(10월 2일에
            # 1대)에는 이달 생성분이 한 쪽에 다 들어가 이어볼 쪽이 없다.
            self.skipTest("fixture has too few VMs this month to page")
        svc = demo_dryrun.build(cap=520)
        expected = f"{demo_dryrun.created_this_month()} of 188"
        first = slim_result(asyncio.run(svc.query(
            request=f"{demo_dryrun.this_month()}월에 만든 VM들이 Tools는 깔려 있어?",
            limit=15)))
        self.assertEqual(first["matched"], expected)
        self.assertIn("more", first)
        second = slim_result(asyncio.run(svc.query(request="나머지 보여줘", limit=15)))
        self.assertEqual(second.get("matched"), expected, second)
        self.assertTrue(second["headline"].startswith(
            f"전체 188대 중 해당 {demo_dryrun.created_this_month()}대의"),
            second["headline"])
        self.assertNotIn(first["data"]["table"].split("\n")[2],
                         second["data"]["table"])
