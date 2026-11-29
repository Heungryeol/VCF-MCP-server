"""2026-10-22 159 lab follow-ups for ops_query (single cluster ks-mgmt-cl01; admin request, A review).

The agent in Open WebUI picked ops_top_n and got these right, but a direct ops_query caller -- or an agent that
picks ops_query -- did not:

1. "CPU 사용률이 높은 클러스터 보여줘" came back as the catalog's current-value table ("클러스터 1개의 CPU Usage
   (MHz)"), not the usage-% Top N that ops_top_n gives.
2. "ks-mgmt-cl01 에서 CPU 많이 쓰는 VM top 5" came back as every VM's CPU capacity in Hz: "top 5" and the cluster
   scope were dropped. ops_top_n answered it with the scoped Top N.
3. The overall trend with a time-of-day ("지난 7일 업무 시간 전체 CPU 사용률 추이") was refused with the
   "no route" prefix and only a one-object example, so the agent told the user an overall trend is unsupported.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_ops_159_followups
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import overall, timeofday                # noqa: E402
from test_scope_trend import Lab, ask, service            # noqa: E402


def one_cluster_lab():
    lab = Lab(clusters=("c1",))
    lab.latest["cpu|capacity_usagepct_average"] = {"c1": 31.0, "h1": 22.0, "h2": 47.0}
    lab.latest["mem|usage_average"] = {"c1": 58.0, "h1": 61.0, "h2": 40.0}
    return lab


def top_n(svc, q):
    """What ops_top_n(request=q) does once its shared routes pass: the reference answer."""
    key = svc._detect_stat_key(q)
    kind = svc._detect_resource_kind(q)
    n, desc = svc._detect_top_n(q) or (5, True)
    return asyncio.run(svc._topn_query(q, key, kind, n, desc, None, as_reply=True))


class TestUsageTopN(unittest.TestCase):
    """1, 2: a "높은 / 많이 쓰는 … (top N)" question to ops_query is the same Top N as ops_top_n."""

    def test_high_cpu_cluster_is_the_usage_percent_top_n(self):
        q = "CPU 사용률이 높은 클러스터 보여줘"
        svc = service(one_cluster_lab())
        out = ask(svc, q)
        reply = out.get("reply") or ""
        self.assertTrue(reply.startswith("클러스터 CPU 사용률 현재(current) 상위 1개입니다."), reply)
        self.assertIn("| ks-mgmt-cl01 | 31.0 | % |", reply)
        self.assertEqual(reply, top_n(svc, q)["reply"])

    def test_scoped_cpu_heavy_vm_top_5_keeps_the_cluster_and_the_count(self):
        q = "ks-mgmt-cl01 에서 CPU 많이 쓰는 VM top 5"
        svc = service()
        reply = ask(svc, q).get("reply") or ""
        self.assertTrue(reply.startswith("ks-mgmt-cl01 의 VM "), reply)
        self.assertIn("중 CPU 사용률 현재(current) 상위 ", reply.splitlines()[0])
        self.assertNotIn("prod-db", reply)                 # the other cluster's VM (95%)
        self.assertLess(reply.index("ks-ops"), reply.index("ks-vsp-d229f"))
        self.assertEqual(reply, top_n(svc, q)["reply"])

    def test_unscoped_cpu_heavy_vm_top_5_ranks_every_vm(self):
        q = "CPU 많이 쓰는 VM top 5"
        svc = service()
        reply = ask(svc, q).get("reply") or ""
        self.assertTrue(reply.startswith("VM CPU 사용률 현재(current) 상위 "), reply)
        self.assertLess(reply.index("prod-db"), reply.index("ks-ops"))
        self.assertEqual(reply, top_n(svc, q)["reply"])

    def test_ops_top_n_reads_cpu_heavy_as_cpu_usage(self):
        # ops_top_n said no_metric for "CPU 많이 쓰는" unless the agent filled metric="CPU 사용률".
        svc = service()
        for q in ("CPU 많이 쓰는 VM top 5", "CPU 를 가장 많이 쓰는 호스트", "CPU를 많이 사용하는 VM 3개"):
            self.assertEqual(svc._detect_stat_key(q), "cpu|capacity_usagepct_average", q)

    def test_memory_high_hosts_rank_too(self):
        q = "메모리 사용률이 높은 호스트 보여줘"
        svc = service(one_cluster_lab())
        reply = ask(svc, q).get("reply") or ""
        self.assertTrue(reply.startswith("ESXi 호스트 메모리 사용률 현재(current) 상위 2개입니다."), reply)

    def test_neighbours_without_a_ranking_word_stay_on_the_catalog(self):
        svc = service(one_cluster_lab())
        self.assertFalse(svc._asks_high_usage("클러스터 CPU 사용률 보여줘"))
        self.assertFalse(svc._asks_high_usage("클러스터 CPU 사용률이 높은지 알려줘"))
        self.assertFalse(svc._asks_high_usage("CPU 사용률이 높은 시간대"))
        self.assertTrue(svc._asks_high_usage("CPU 사용률이 높은 클러스터 보여줘"))
        self.assertTrue(svc._asks_high_usage("ks-mgmt-cl01 에서 CPU 많이 쓰는 VM top 5"))


class TestOverallTimeOfDayNotice(unittest.TestCase):
    """3: the time-of-day part stays a non-answer, but the notice offers the overall trend without it."""

    CASES = (
        ("지난 7일 업무 시간 전체 CPU 사용률 추이", "지난 7일 전체 CPU 사용률 추이"),
        ("전체 CPU 사용률 추이 (매일 9-18시, 지난 7일)", "전체 CPU 사용률 추이 (지난 7일)"),
        ("어제 야간 전체 메모리 사용률 추이", "어제 전체 메모리 사용률 추이"),
    )

    def test_the_notice_offers_the_overall_trend_without_the_time_of_day(self):
        svc = service(Lab(clusters=("c1",)))
        for q, plain in self.CASES:
            for name in ("", "전체"):                     # ops_query/ops_top_n and ops_get_metric(name="전체")
                out = asyncio.run(svc._shared_routes(q, name, None)) if name else ask(svc, q)
                said = out.get("suggested_reply") or ""
                self.assertNotIn("no route", said, (q, name))
                self.assertNotIn("모르는 질문", said, (q, name))
                self.assertIn("시간대 조건(", said, (q, name))
                self.assertIn(f"'{plain}'", said, (q, name))
                self.assertIn("'esx08 업무 시간 CPU 사용률 지난 7일'", said, (q, name))
                self.assertNotIn("xychart", json.dumps(out, ensure_ascii=False), (q, name))

    def test_the_offered_sentence_is_answered_as_the_overall_trend(self):
        svc = service(Lab(clusters=("c1",)))
        for q, plain in self.CASES:
            self.assertIsNone(svc._time_mask(plain), plain)
            self.assertTrue(overall.asks(svc, plain), plain)
            self.assertTrue(ask(svc, plain)["reply"].startswith("클러스터 전체 1개(ks-mgmt-cl01) 기준 "), plain)

    def test_strip_keeps_everything_but_the_time_of_day(self):
        self.assertEqual(timeofday.without_time_of_day("지난 7일 매일 14시~16시 전체 CPU 사용률 추이"),
                         "지난 7일 전체 CPU 사용률 추이")
        self.assertEqual(timeofday.without_time_of_day("지난 7일 9am-6pm 전체 CPU 사용률 추이"),
                         "지난 7일 전체 CPU 사용률 추이")
        self.assertEqual(timeofday.without_time_of_day("어제 업무 시간 동안 전체 CPU 사용률 추이"),
                         "어제 전체 CPU 사용률 추이")
        self.assertEqual(timeofday.without_time_of_day("overall CPU trend at night for the past 3 days"),
                         "overall CPU trend for the past 3 days")
        self.assertEqual(timeofday.without_time_of_day("지난 주말 업무 시간 전체 CPU 추이"), "지난 주말 전체 CPU 추이")
        self.assertEqual(timeofday.without_time_of_day("새벽 시간 전체 CPU 사용률 추이 지난 3일"),
                         "전체 CPU 사용률 추이 지난 3일")

    def test_a_complement_is_not_offered_as_the_plain_trend(self):
        # "업무시간 외" asks for the other hours; dropping it would change the question.
        svc = service(Lab(clusters=("c1",)))
        self.assertEqual(timeofday.without_time_of_day("업무시간 외 전체 CPU 사용률 추이 지난 7일"), "")
        said = ask(svc, "업무시간 외 전체 CPU 사용률 추이 지난 7일").get("suggested_reply") or ""
        self.assertIn("시간대 조건(", said)
        self.assertNotIn("no route", said)
        self.assertNotIn("바로 볼 수 있습니다", said)

    def test_a_ranking_with_a_time_of_day_keeps_the_one_object_notice_only(self):
        # Not an overall trend: no overall sentence to offer, and still no "no route" label.
        svc = service()
        said = asyncio.run(svc._topn_query("업무 시간 CPU 사용률 높은 VM top 5", "cpu|usage_average",
                                           "VirtualMachine", 5, True, None, as_reply=True))["suggested_reply"]
        self.assertIn("시간대 조건(", said)
        self.assertNotIn("no route", said)
        self.assertNotIn("전체 CPU 사용률 추이", said)


class TestIndependentQA54(unittest.TestCase):
    """Independent QA of PR #54 @39875e1 (2026-10-22). Sentences verbatim."""

    def test_m1_the_users_count_is_kept(self):
        svc = service()
        for q, n in (("CPU 사용률 높은 VM 3개", 3), ("CPU 사용률이 높은 VM 10개만", 10),
                     ("ks-mgmt-cl01 클러스터 안에서 CPU 사용률 높은 VM 3개", 3)):
            self.assertEqual(svc._ranking_count(q), (n, True), q)
            head = (ask(svc, q).get("reply") or "").splitlines()[0]
            self.assertNotIn("상위 5개", head, q)
            self.assertIn(f"상위 {min(n, 3) if 'ks-mgmt' in q else min(n, 4)}개", head, q)

    def test_m1_ops_top_n_keeps_the_count_too(self):
        svc = service()
        self.assertEqual(svc._ranking_count("CPU 사용률 높은 VM 3개"), (3, True))
        self.assertEqual(svc._ranking_count("CPU 사용률 높은 VM"), (5, True))
        self.assertEqual(svc._ranking_count("지난 6개월 CPU 사용률 높은 VM"), (5, True))

    def test_m2_another_subject_is_not_a_usage_ranking(self):
        svc = service()
        for q in ("메모리 사용률 높은 클러스터의 남은 시간", "전원 꺼진 VM 중 CPU 많이 쓰는 것",
                  "CPU 사용률 높은 VM 스냅샷", "CPU 사용률이 높은 VM 몇 개야?", "CPU 사용률이 높은 VM 수"):
            self.assertFalse(svc._asks_high_usage(q), q)
            reply = ask(svc, q).get("reply") or ""
            self.assertNotIn("상위 5개", reply, q)
        # "켜진" is a scope the ranking applies (scope.asks_powered_on), so it stays a ranking.
        self.assertTrue(svc._asks_high_usage("ks-mgmt-cl01 에서 켜진 VM 중 CPU 많이 쓰는 것"))

    def test_m2_ops_top_n_alert_sentence_is_not_a_vm_ranking(self):
        # main said no_metric; the new "CPU 많이 쓰" key must not turn an alert question into a ranking.
        svc = service()
        self.assertIsNone(svc._detect_stat_key("CPU 많이 쓰는 VM 알림"))
        self.assertEqual(svc._detect_stat_key("CPU 많이 쓰는 VM top 5"), "cpu|capacity_usagepct_average")

    def test_l1_the_particle_after_the_time_of_day_goes_too(self):
        self.assertEqual(timeofday.without_time_of_day("야간에 전체 CPU 사용률 추이"), "전체 CPU 사용률 추이")
        self.assertEqual(timeofday.without_time_of_day("지난 7일간 업무시간에 전체 CPU 사용률 추이"),
                         "지난 7일간 전체 CPU 사용률 추이")

    def test_l2_cpu_heavy_eater_is_cpu_usage(self):
        svc = service()
        for q in ("CPU 많이 먹는 VM", "CPU를 많이 잡아먹는 VM top 3"):
            self.assertEqual(svc._detect_stat_key(q), "cpu|capacity_usagepct_average", q)
        self.assertTrue((ask(svc, "CPU 많이 먹는 VM").get("reply") or "").startswith("VM CPU 사용률 현재(current) 상위 "))


if __name__ == "__main__":
    unittest.main()
