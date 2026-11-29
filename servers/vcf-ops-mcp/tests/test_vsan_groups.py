"""vSAN 그룹 질문(vsan_groups.py)을 ops_query 한 번으로 답하는지.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vsan_groups

따로 있던 vsan-mcp 의 vsan_query 테스트를 옮겼다(2026-10-15). 스펙은 저장소의
specs/vcf-ops.json(실제 Operations 스펙), REST 는 URL 로 답하는 대역이다.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import vsan_groups                       # noqa: E402
from product_mcp.config import Config                     # noqa: E402
from product_mcp.spec_index import ApiIndex               # noqa: E402
from product_mcp.tools import ToolService, wire_len       # noqa: E402

GB = 1024 ** 3
SPEC_PATH = os.path.join(os.path.dirname(__file__), "..", "specs", "vcf-ops.json")
_INDEX = None


def index():
    global _INDEX
    if _INDEX is None:
        _INDEX = ApiIndex()
        with open(SPEC_PATH, encoding="utf-8") as fh:
            _INDEX.add_spec(json.load(fh), "vcf-ops")
    return _INDEX


# 랩 probe(9.1.1, 2026-10-15)에서 본 이름들.
KEYS = ["vsan|diskSpace|diskSpaceUsed", "vsan|resync|bytesLeftToResync", "vsan|performance|iopsRead",
        "badge|health", "OnlineCapacityAnalytics|timeRemaining", "vsan|dedupCompressOverview|ratio",
        "vsan|WhatIf:ks-snapshot-policy|effectiveFreeSpace", "vsan|slackSpace|reservedCapacity",
        "vsan|componentLimit|usedComponents", "vsan|kpi|esaDiskLatency_max"]
VALUES = {"vsan|diskSpace|diskSpaceUsed": 41.234, "vsan|resync|bytesLeftToResync": 2 * GB,
          "vsan|performance|iopsRead": 1200.0, "OnlineCapacityAnalytics|timeRemaining": 120.0,
          "vsan|dedupCompressOverview|ratio": 1.4, "vsan|WhatIf:ks-snapshot-policy|effectiveFreeSpace": 900.0,
          "vsan|slackSpace|reservedCapacity": 512.0, "vsan|componentLimit|usedComponents": 3100.0,
          "vsan|kpi|esaDiskLatency_max": 3.2}


class OpsRest:
    """URL 로 답하는 Operations 대역. fail 이면 그 경로가 HTTP 500."""

    def __init__(self, clusters=None, fail=""):
        self.clusters = [("c1", "vSAN Cluster(ks-mgmt-cl01)")] if clusters is None else clusters
        self.fail, self.sent = fail, []

    async def send(self, prepared):
        self.sent.append(prepared)
        url = prepared.url
        if self.fail and self.fail in url:
            return 500, {"message": "internal"}, {}
        if url.endswith("/api/resources") and prepared.method == "GET":
            return 200, {"resourceList": [{"identifier": i, "resourceKey": {"name": n}}
                                          for i, n in self.clusters]}, {}
        if url.endswith("/statkeys"):
            return 200, {"stat-key": [{"key": k} for k in KEYS]}, {}
        if url.endswith("/properties"):
            return 200, {"property": [{"name": "vsan|health|overallHealth", "value": "green"},
                                      {"name": "vsan|config|adminPassword", "value": "x"}]}, {}
        if url.endswith("/stats/latest/query"):
            rid = prepared.body["resourceId"][0]
            return 200, {"values": [{"resourceId": rid, "stat-list": {"stat": [
                {"statKey": {"key": k}, "data": [VALUES[k]]} for k in prepared.body["statKey"] if k in VALUES]}}]}, {}
        return 404, {}, {}

    async def health(self):
        return {"reachable": True}


def service(rest=None, cap=2800):
    config = Config(api_host="ops.lab", api_user="u", api_password="p", max_response_chars=cap)
    return ToolService(config, index(), rest or OpsRest())


def ask(svc, sentence, name=""):
    return asyncio.run(svc.query(request=sentence, name=name))


class TestWhichSentences(unittest.TestCase):
    def test_group_questions_are_asked_here(self):
        for q in ("vSAN slack 용량 얼마나 남았어?", "vSAN 공간 효율(중복 제거·압축) 보여줘",
                  "vSAN 스냅샷 사용량", "vSAN 용량 예측", "vSAN What If 분석 결과",
                  "vSAN 컴포넌트 한도 얼마나 썼어?", "vSAN 기본 스토리지 정책 FTT",
                  "vSAN 성능 지표 보여줘"):
            with self.subTest(q=q):
                self.assertTrue(vsan_groups.asks(q))

    def test_usage_resync_and_other_subjects_are_not(self):
        for q in ("vSAN 용량 사용률", "vSAN 재동기화 상태", "vSAN 상태", "VM 스냅샷 목록",
                  "ks-mgmt-cl01-ds-vsan01 의 성능", "vSAN 성능 지난 일주일 추이",
                  "esx08 유지보수 모드 데이터 이동량",
                  # QA V2: alerts, top N, VM lists, causes, how-to and periods keep their own routes.
                  "vSAN 스냅샷 알림 있어?", "vSAN 성능 저하 알림", "VCF Operations 에서 vSAN 정책 알림 보여줘",
                  "vSAN slack space 부족 알림", "vSAN 성능 가장 나쁜 VM 상위 5개", "vSAN 클러스터 성능 top 5 VM",
                  "vSAN 성능 상위 VM", "vSAN 정책 위반 VM 목록", "vSAN 정책 준수하지 않는 VM 있어?",
                  "vSAN 성능 문제 원인", "vSAN 혼잡 congestion 원인", "vSAN 스토리지 정책 변경 방법",
                  "vSAN 압축 효율 지난주 추이"):
            with self.subTest(q=q):
                self.assertFalse(vsan_groups.asks(q))


class TestAnswers(unittest.TestCase):
    def test_the_group_comes_from_the_words_in_one_call(self):
        out = ask(service(), "vSAN slack 이랑 공간 효율 보여줘")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["used"]["groups"], ["Reserved Capacity (Slack Space)", "Space Efficiency"])
        self.assertIn("reservedCapacity", out["reply"])
        self.assertIn("ratio", out["reply"])
        self.assertNotIn("iopsRead", out["reply"])
        self.assertLessEqual(wire_len(out), 2800)

    def test_a_what_if_policy_name_does_not_pick_the_group(self):
        # "ks-snapshot-policy" 의 "snapshot" 이 스냅샷 그룹에 행을 넣었다(QA 2026-10-15).
        reply = ask(service(), "vSAN 스냅샷 사용량")["reply"]
        self.assertNotIn("effectiveFreeSpace", reply)
        self.assertIn("값 없는 그룹(no data): Snapshot Usage", reply)
        reply = ask(service(), "vSAN what if 분석")["reply"]
        self.assertIn("ks-snapshot-policy: effectiveFreeSpace", reply)

    def test_operations_own_group_is_found(self):
        reply = ask(service(), "vSAN 용량 예측")["reply"]
        self.assertIn("timeRemaining", reply)

    def test_a_failure_is_a_failure(self):
        out = ask(service(OpsRest(fail="/statkeys")), "vSAN slack 용량")
        self.assertEqual(out["error"], "query_failed")
        self.assertIn("HTTP 500", out["suggested_reply"])

    def test_no_vsan_cluster_object_says_so(self):
        out = ask(service(OpsRest(clusters=[])), "vSAN slack 용량")
        self.assertIn("0개", out["suggested_reply"])

    def test_a_named_cluster_narrows_and_an_unknown_one_says_so(self):
        two = [("c1", "vSAN Cluster(ks-mgmt-cl01)"), ("c2", "vSAN Cluster(ks-wld-cl02)")]
        reply = ask(service(OpsRest(two)), "ks-wld-cl02 vSAN slack 용량")["reply"]
        self.assertIn("ks-wld-cl02", reply)
        self.assertNotIn("ks-mgmt-cl01", reply)
        reply = ask(service(OpsRest(two)), "vSAN slack 용량", name="ks-wld-cl02")["reply"]
        self.assertNotIn("ks-mgmt-cl01", reply)
        reply = ask(service(OpsRest(two)), "nope-cl9 vSAN slack 용량")["reply"]
        self.assertIn("'nope-cl9' 이름의 vSAN 클러스터 없음(no match)", reply)

    def test_a_name_that_is_not_a_vsan_cluster_goes_to_the_name_routes(self):
        out = asyncio.run(vsan_groups.answer(service(), "esx08 vSAN 성능 보여줘", "esx08"))
        self.assertIsNone(out)
        for q in ("vSAN 성능 알림 있어?", "vSAN IOPS 가장 높은 VM top 5", "vSAN 처리량 상위 10개 호스트",
                  "vSAN 스냅샷 많은 VM top 10", "vSAN 공간 효율 지난 30일 추이", "vSAN 혼잡 알람 원인"):
            with self.subTest(q=q):
                self.assertFalse(vsan_groups.asks(q))

    def test_more_than_three_clusters_says_how_many_are_shown(self):
        many = [(f"c{i}", f"vSAN Cluster(cl{i})") for i in range(5)]
        self.assertIn("클러스터 표시(shown) 3/5", ask(service(OpsRest(many)), "vSAN slack 용량")["reply"])

    def test_a_password_like_property_is_not_shown(self):
        reply = ask(service(), "vSAN 성능이랑 상태")["reply"]
        self.assertIn("overallHealth", reply)
        self.assertNotIn("adminPassword", reply)

    def test_the_reply_fits_a_small_cap(self):
        many = [(f"c{i}", f"vSAN Cluster(cl{i})") for i in range(3)]
        out = ask(service(OpsRest(many), cap=1000), "vSAN 성능 효율 slack 보여줘")
        self.assertLessEqual(wire_len(out), 1000)
        self.assertIn("표시(shown)", out["reply"])

    def test_only_the_four_read_calls_can_be_sent(self):
        svc = service()
        with self.assertRaises(vsan_groups._Fail):
            asyncio.run(vsan_groups._send(svc, "deleteResource", path_params={"id": "c1"}))
        ask(svc, "vSAN slack 용량")
        self.assertTrue(all(p.method in ("GET", "POST") for p in svc.client.sent))
        self.assertEqual({p.method for p in svc.client.sent if p.method == "POST"} and
                         {p.url.rsplit("/api", 1)[-1] for p in svc.client.sent if p.method == "POST"},
                         {"/resources/stats/latest/query"})

    def test_the_stat_keys_are_not_redacted(self):
        # invoke_api 의 redact 가 statKey.key 를 지워 어느 값이 어느 지표인지 몰랐다 -- 직접 보낸다.
        out = ask(service(), "vSAN 컴포넌트 한도")
        self.assertIn("| 3100.0 |", out["reply"].replace("3100 |", "3100.0 |"))


if __name__ == "__main__":
    unittest.main()


class TestRebuildHeadroom(unittest.TestCase):
    """sweep 11-02: "vSAN 사용률 70% 초과 -- 리빌드 용량 부족·리밸런싱 제한 리스크 점검"."""

    def test_the_rebuild_question_reads_slack_what_if_and_disk_space_in_one_answer(self):
        from product_mcp import vsan_groups as G
        q = "vSAN 사용률 70% 초과인데 리빌드 용량 여유 점검해줘"
        self.assertTrue(G.asks(q))                      # "70% 초과" is a threshold, not a period
        titles = [t for t, _ in G._picked(q)]
        self.assertEqual(titles[:3], ["Reserved Capacity (Slack Space)", "What If Analysis", "Disk Space"])
        out = ask(service(), q)
        self.assertIn("리빌드 점검(rebuild check)", out["reply"])
        self.assertIn("reservedCapacity", out["reply"])
        self.assertFalse(G.asks("vSAN 지난 7일 사용률 70% 초과 횟수"))      # a period stays a trend question
        # QA F6: rebuild in progress is the resync question, not the reserve table.
        self.assertFalse(G.asks("vsan 재구축 진행중이야?"))
        self.assertFalse(G.asks("vSAN 리빌드 진행 상태"))
