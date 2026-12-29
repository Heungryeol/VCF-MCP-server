"""#941 (B, 158): 하루 이하 기간의 순위가 잘린 응답을 "데이터 없음" 으로 세어 112대 중 9대로만 순위를 냈다.
A day or less is 5-minute raw data: the batch answer went over the inner cap, was cut whole and its VMs counted as "no data"."""
import asyncio
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import test_scope_trend as T        # noqa: E402

STEP = 300_000


def lab(n=40):
    one = T.Lab(clusters=("c1",))
    vms = [T.res(f"w{i:02d}", f"vm-{i:02d}", "VirtualMachine") for i in range(n)]
    one.vms["h1"] = vms
    one.vms["h2"] = []
    one.children["h1"], one.children["h2"] = vms, []
    one.kinds["VirtualMachine"] = vms
    one.power = {v["identifier"]: "Powered On" for v in vms}
    for i, v in enumerate(vms):
        # 288 five-minute points over the last day; vm-00 is the busiest. Long floats, as Operations sends them.
        one.series[(v["identifier"], "cpu|usage_average")] = [
            (T.NOW - (287 - k) * STEP, 90.123456789012 - i + (k % 7) * 0.0123456789) for k in range(288)]
    return one


class TestRankingOverADay(unittest.TestCase):
    QS = ("지난 24시간 CPU 많이 쓰는 VM 상위 5개", "어제 CPU 가장 많이 쓴 VM")

    def ask(self, svc, q):
        return asyncio.run(svc.query(q))

    def test_every_vm_is_read_and_ranked(self):
        out = self.ask(T.service(lab()), self.QS[0])
        text = json.dumps(out, ensure_ascii=False)
        self.assertNotIn("데이터 없는", text)
        self.assertNotIn("읽지 못한", text)
        self.assertIn("VM 40개", text)
        self.assertIn("| vm-00 | 90.16 | % |", out["reply"])

    def test_a_cut_batch_is_halved_and_read_again(self):
        svc = T.service(lab())
        real, sizes = svc.invoke_api, []

        async def cut_over_three(op_id, **kw):
            out = await real(op_id, **kw)
            ids = (kw.get("body") or {}).get("resourceId")
            if isinstance(ids, list) and (kw.get("body") or {}).get("begin"):
                sizes.append(len(ids))
                if len(ids) > 3:
                    return dict(out, truncated=True, data={"_truncated": True, "values": [{"resourceId": "w00"}]})
            return out
        svc.invoke_api = cut_over_three
        text = json.dumps(self.ask(svc, self.QS[0]), ensure_ascii=False)
        self.assertIn("VM 40개", text)
        self.assertNotIn("데이터 없는", text)
        self.assertNotIn("읽지 못한", text)
        self.assertTrue(any(n <= 3 for n in sizes))

    def test_the_batches_of_a_day_hold_ten_objects(self):
        # #947 r1 P3-1: the batch size itself, not only the halving that rescues a batch too large.
        one = lab()
        svc = T.service(one)
        real, sizes = svc.invoke_api, []

        async def seen(op_id, **kw):
            body = kw.get("body") or {}
            if body.get("begin"):
                sizes.append(len(body["resourceId"]))
            return await real(op_id, **kw)
        svc.invoke_api = seen
        self.ask(svc, self.QS[0])
        self.assertEqual(sizes, [10, 10, 10, 10])

    def refused(self, out):
        text = json.dumps(out, ensure_ascii=False)
        self.assertEqual(out.get("error"), "read_failed", text[:300])
        self.assertIn("답을 내지 않았습니다", out["suggested_reply"])
        self.assertIn("값이 없다는 뜻이 아닙니다", out["suggested_reply"])
        self.assertNotIn("상위 5개입니다", text)
        return out

    def test_an_object_never_read_means_no_ranking(self):
        # #947 r1 P2-2: with the top VM unread the table's first row was the real second -- and read as the ranking.
        svc = T.service(lab())
        real = svc.invoke_api

        async def one_never_fits(op_id, **kw):
            ids = (kw.get("body") or {}).get("resourceId")
            out = await real(op_id, **kw)
            if isinstance(ids, list) and (kw.get("body") or {}).get("begin") and "w00" in ids:
                return dict(out, truncated=True, data={"_truncated": True})
            return out
        svc.invoke_api = one_never_fits
        out = self.refused(self.ask(svc, self.QS[0]))
        self.assertIn("VM 40개 중 1개", out["suggested_reply"])
        self.assertEqual((out["used"]["read"], out["used"]["unread"], out["used"]["skipped"]), (39, 1, 0))

    def test_a_failed_batch_is_unread_not_no_data(self):
        # #947 r1 P2-3: an HTTP 500 or a timeout on one batch was "데이터 없는 10개".
        for how in ("http", "raise"):
            svc = T.service(lab())
            real, n = svc.invoke_api, []

            async def second_fails(op_id, **kw):
                if (kw.get("body") or {}).get("begin"):
                    n.append(1)
                    if len(n) == 2:
                        if how == "raise":
                            raise TimeoutError("timed out")
                        return {"ok": False, "status": 500, "error": "http_error", "detail": "HTTP 500 internal error"}
                return await real(op_id, **kw)
            svc.invoke_api = second_fails
            out = self.refused(self.ask(svc, self.QS[0]))
            self.assertIn("VM 40개 중 10개", out["suggested_reply"], how)
            self.assertNotIn("데이터 없는", json.dumps(out, ensure_ascii=False))

    def test_an_http_500_from_operations_is_a_refusal_that_stops_at_the_first_wave(self):
        # #947 r2 N-2: the failure as invoke_api really returns it (ok False, status 500, no "error" key) -- the fake
        # above carried an "error" key and the status and ok clauses were not pinned. N-1: with Operations down every
        # batch of 250 VMs was read before the same refusal went out; N-3: four at a time.
        one = lab(250)
        one.fail_keys = {"cpu|usage_average", "cpu|capacity_usagepct_average", "cpu|usagemhz_average", "cpu|demandPct"}
        svc = T.service(one)
        before = len(one.calls)
        out = self.refused(self.ask(svc, self.QS[0]))
        self.assertEqual(len([u for u in one.calls[before:] if "stats/query" in u]), 4)
        # #956 O-55: the 40 tried and failed and the 210 never tried are said apart -- both were "250개 실패".
        self.assertIn("VM 250개 중 40개", out["suggested_reply"])
        self.assertIn("500", out["suggested_reply"])
        self.assertIn("그 뒤 210개는 읽지 않고 멈춤", out["suggested_reply"])
        self.assertEqual((out["used"]["read"], out["used"]["unread"], out["used"]["skipped"]), (0, 40, 210))
        self.assertIn("failed for 40 of 250", out["detail"])
        self.assertIn("210 not attempted", out["detail"])

    def test_four_batches_are_read_at_a_time(self):
        # #947 r2 N-3: WAVE itself -- one at a time is the wait it was added for, all at once is 200 requests at Operations.
        svc = T.service(lab(100))
        real, now, most = svc.invoke_api, [0], [0]

        async def counted(op_id, **kw):
            if not (kw.get("body") or {}).get("begin"):
                return await real(op_id, **kw)
            now[0] += 1
            most[0] = max(most[0], now[0])
            await asyncio.sleep(0)
            try:
                return await real(op_id, **kw)
            finally:
                now[0] -= 1
        svc.invoke_api = counted
        self.ask(svc, self.QS[0])
        self.assertEqual(most[0], 4)

    def test_nothing_read_is_a_read_failure_not_no_data(self):
        svc = T.service(lab(3))
        real = svc.invoke_api

        async def all_cut(op_id, **kw):
            out = await real(op_id, **kw)
            if (kw.get("body") or {}).get("begin"):
                return dict(out, truncated=True, data={"_truncated": True})
            return out
        svc.invoke_api = all_cut
        self.refused(self.ask(svc, self.QS[0]))

    def test_a_ranking_with_no_period_reads_a_hundred_at_a_time(self):
        # The latest-value ranking is one point an object: its batches stay as they were.
        one = lab(40)
        one.latest["cpu|usage_average"] = {f"w{i:02d}": 90.0 - i for i in range(40)}
        svc = T.service(one)
        real, sizes = svc.invoke_api, []

        async def seen(op_id, **kw):
            body = kw.get("body") or {}
            if body.get("currentOnly"):
                sizes.append(len(body["resourceId"]))
            return await real(op_id, **kw)
        svc.invoke_api = seen
        out = self.ask(svc, "CPU 많이 쓰는 VM 상위 5개")
        self.assertEqual(sizes, [40])
        self.assertIn("vm-00", out["reply"])

if __name__ == "__main__":
    unittest.main()
