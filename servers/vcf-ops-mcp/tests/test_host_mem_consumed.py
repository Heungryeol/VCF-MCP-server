"""159 Open WebUI 2026-11-04 00:59: "esx10.rainbow.lab 호스트에서 메모리를 가장 많이 점유하고 있는 vm top3 알려줘"
(ops_top_n kind=VirtualMachine, metric=memory) came back ranked by mem|usage_average -- each VM's usage of its OWN
configured memory -- so a small VM at 77% (2 GB consumed) stood above a 32 GB VM at 73% (31 GB consumed). The user
meant "which VM takes the most of the host's memory": host memory consumed, in GB.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_host_mem_consumed
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import paging                             # noqa: E402

import test_scope_trend as st                              # noqa: E402

GB = 1024 * 1024.0      # mem|consumed_average is in KB


def lab():
    l = st.Lab()
    # esx08(h1): ks-ops(v1) 77% of a small VM = 2 GB, bvx-mcp(v2) 73% of a big VM = 31 GB; esx09(h2): ks-vsp 72% = 8 GB.
    l.latest["mem|usage_average"] = {"v1": 77.34, "v2": 73.58, "v3": 72.05, "v7": 50.0}
    l.latest["mem|consumed_average"] = {"v1": 2055008.0, "v2": 32400860.0, "v3": 8 * GB, "v7": 64 * GB}
    # A threshold question reads a 7-day series (stats/query), not the latest value: flat % lines.
    for rid, pct in l.latest["mem|usage_average"].items():
        l.series[(rid, "mem|usage_average")] = [(st.NOW - (167 - i) * 3_600_000, pct) for i in range(168)]
    return l


def top(q, key="mem|usage_average", kind="VirtualMachine", n=3):
    svc = st.service(lab())
    return asyncio.run(svc._topn_query(q, key, kind, n, True, None, as_reply=True))


class TestHostMemoryConsumed(unittest.TestCase):
    def setUp(self):
        paging.clear()

    def test_the_vm_taking_the_most_memory_on_a_host_is_ranked_by_host_memory_consumed_in_gb(self):
        for q in ("esx08.rainbow.lab 호스트에서 메모리를 가장 많이 점유하고 있는 vm top3 알려줘",
                  "esx08.rainbow.lab 호스트의 전체 메모리 용량 중 점유율이 가장 높은 VM 상위 3개 알려줘",
                  "esx08 호스트 메모리를 어떤 vm 이 많이 나눠서 쓰고 있는지 top 3",
                  "esx08 에서 메모리 사용량이 가장 많은 VM 3대",
                  "ks-mgmt-cl01 클러스터에서 메모리를 가장 많이 차지하는 VM 3개"):
            out = top(q)
            reply = out["reply"]
            self.assertEqual(out["used"]["statKey"], "mem|consumed_average", q)
            self.assertIn("메모리 사용량(호스트 점유)", reply.splitlines()[0], q)
            self.assertIn("| GB |", reply, q)
            self.assertIn("30.9", reply, q)                                   # 32,400,860 KB -> 30.9 GB
            self.assertNotIn("77.34", reply, q)                               # not the VM's own %
            self.assertLess(reply.index("bvx-mcp"), reply.index("ks-ops"), q)   # 31 GB before 2 GB
            # The follow-up chip names a metric the trend path knows (% usage), not "호스트 점유" (158 11-04: that
            # chip drew a % trend under a GB title).
            chips = " ".join(out.get("next") or [])
            self.assertIn("bvx-mcp의 지난 24시간 메모리 사용률 추이는?", chips, q)
            self.assertNotIn("호스트 점유", chips, q)

    def test_usage_percent_stays_percent_and_unscoped_stays_as_before(self):
        # "사용률" is the VM's own %, as before; without a host or cluster the ranking is unchanged.
        for q in ("esx08 호스트의 VM 중 메모리 사용률 top 3",
                  "esx08.rainbow.lab 에서 메모리 사용률이 가장 높은 VM 3대"):
            out = top(q)
            self.assertEqual(out["used"]["statKey"], "mem|usage_average", q)
            self.assertIn("77.34", out["reply"], q)
            self.assertLess(out["reply"].index("ks-ops"), out["reply"].index("bvx-mcp"), q)
        out = top("메모리를 가장 많이 점유하고 있는 vm top3 알려줘")
        self.assertEqual(out["used"]["statKey"], "mem|usage_average")
        self.assertIn("77.34", out["reply"])

    def test_a_percent_threshold_inside_a_host_stays_percent(self):
        # QA 11-04 (high): "esx08 호스트 메모리를 90% 이상 쓰는 VM" matched _ASKS_HOST_SHARE and became a GB key, so
        # 90 was compared with 90 GB and the answer was "0개". A threshold sentence keeps the % key.
        for q, hits in (("esx08 호스트 메모리를 70% 이상 쓰는 VM", 2),
                        ("esx08 호스트의 리소스 중 메모리 사용률 70% 이상인 VM", 2),
                        ("esx08 호스트 메모리의 90% 이상을 쓰는 VM", 0)):
            out = top(q)
            self.assertEqual(out["used"]["statKey"], "mem|usage_average", q)
            self.assertNotIn("GB", out["reply"], q)
            self.assertIn(f"% 이상 {hits}개", out["reply"], q)

    def test_usage_rate_inside_a_host_phrase_stays_percent(self):
        # QA 2차 11-04 (medium): "호스트의 리소스 중 메모리 사용률이 가장 높은 VM" said 사용률, so it is the VM's own %.
        for q in ("esx08 호스트의 리소스 중 메모리 사용률이 가장 높은 VM top3",
                  "esx08 호스트의 전체 메모리 용량 중 사용률이 높은 VM 3개"):
            out = top(q)
            self.assertEqual(out["used"]["statKey"], "mem|usage_average", q)
            self.assertIn("77.34", out["reply"], q)

    def test_a_week_over_week_comparison_also_converts_kb_to_gb(self):
        # QA 2차 11-04 (high): the compare path averaged raw KB and labelled it GB: "23854477.98 GB -> 29569217.18 GB".
        l = lab()
        for rid, (before, after) in {"v1": (1.5, 2.0), "v2": (22.75, 28.2)}.items():
            l.series[(rid, "mem|consumed_average")] = (
                [(st.NOW - (335 - i) * 3_600_000, before * GB) for i in range(168)]
                + [(st.NOW - (167 - i) * 3_600_000, after * GB) for i in range(168)])
        svc = st.service(l)
        out = asyncio.run(svc._topn_query("지난주 대비 이번 주 esx08 호스트 메모리를 가장 많이 점유하게 된 VM",
                                          "mem|usage_average", "VirtualMachine", 3, True, None, as_reply=True))
        reply = out["reply"]
        self.assertIn("mem|consumed_average", json.dumps(out), reply)
        self.assertIn("28.2", reply)
        self.assertIn("+5.4", reply)        # week-boundary averaging makes it 5.42, not exactly 5.45
        self.assertNotIn("29569217", reply)

    def test_the_gb_value_is_the_kb_value_divided_twice_by_1024(self):
        out = top("esx09.rainbow.lab 호스트에서 메모리를 가장 많이 점유하는 VM 1대")
        self.assertIn("| ks-vsp-d229f | 8.0 | GB |", out["reply"].replace("| 8 |", "| 8.0 |"))


class TestTheKbSeriesIsNotLabelledGb(unittest.TestCase):
    """GB 로 바꾸는 곳은 순위 경로(_topn_query·_topn_compare) 뿐이다. 단위 표(_UNITS)에 GB 를 두면 KB 그대로인 요약·추이가
    "32389360.0 GB" 로 나갔다(리뷰 11-04). 단위는 바꾼 곳에서만 말한다."""

    def test_a_raw_kb_summary_carries_no_unit(self):
        from product_mcp.api_client import summarize_timeseries, unit_of
        pl = {"values": [{"resourceId": "x", "stat-list": {"stat": [
            {"statKey": {"key": "mem|consumed_average"}, "timestamps": [1, 2], "data": [32400860.0, 32000000.0]}]}}]}
        self.assertEqual("", unit_of("mem|consumed_average"))
        self.assertNotIn("unit", summarize_timeseries(pl)[0])


if __name__ == "__main__":
    unittest.main()
