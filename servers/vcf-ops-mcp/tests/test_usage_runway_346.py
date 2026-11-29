"""#346·#347 (158 버그 스윕 11-06, 모델 없이 도구를 직접 부른 371문장).

#346 "메모리 용량이 가장 먼저 부족해지는 호스트는?" -> `Memory|Total Capacity` KB 원값 표. 남은 기간을 물었다.
#347 "ks-mgmt-cl01 클러스터의 CPU·메모리 사용률 알려줘" -> KB·MHz 원값. 사용률(%)을 물었다.
둘 다 카탈로그(`_catalog_query`)가 문장의 낱말에 맞는 열을 골라 규칙 1(조용히 틀린 답)을 어겼다.
카탈로그는 서버가 Operations 에서 받아 오므로 이 파일의 CatClient 가 그 목록을 흉내 낸다(이름·단위는 이슈의 답 그대로).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_usage_runway_346
"""
from __future__ import annotations

import asyncio
import json
import unittest

import test_capacity_trend as T


class CatClient(T.LabClient):
    ATTRS = {
        "HostSystem": [("mem|total_capacity", "Memory|Total Capacity", "KB"),
                       ("mem|usage_average", "Memory|Usage", "%"),
                       ("cpu|capacity_usagepct_average", "CPU|Capacity Usage", "%")],
        "ClusterComputeResource": [("mem|utilization", "Memory|Utilization", "KB"),
                                   ("cpu|usage", "CPU|Usage", "MHz"),
                                   ("mem|usage_average", "Memory|Usage", "%")],
    }
    VAL = {"mem|total_capacity": {"h1": 1073548540.0, "h2": 805113228.0},
           "mem|utilization": {"c1": 2024414981.47}, "cpu|usage": {"c1": 216972.53},
           "mem|usage_average": {"c1": 61.0, "h1": 70.0, "h2": 50.0},
           "cpu|capacity_usagepct_average": {"c1": 47.2, "h1": 30.0, "h2": 20.0}}
    HOST_DAYS: dict = {}
    FAIL_HOST_LIST = False          # #359 QA F10: the host list read fails (503), not "0 hosts"

    async def send(self, prepared):
        url = str(prepared.url)
        if (self.FAIL_HOST_LIST and prepared.method == "GET" and url.endswith("/resources")
                and "HostSystem" in str((prepared.query or {}).get("resourceKind"))):
            return 503, {"message": "service unavailable"}, {}
        if prepared.method == "GET" and "/resourcekinds/" in url and url.endswith(("/statkeys", "/properties")):
            kind = url.split("/resourcekinds/")[1].split("/")[0]
            if url.endswith("/properties"):
                return 200, {"resourceTypeAttributes": []}, {}
            return 200, {"resourceTypeAttributes": [{"key": k, "name": n, "unit": u}
                                                    for k, n, u in self.ATTRS.get(kind, [])]}, {}
        if prepared.method == "POST":
            body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else prepared.body
            key = body["statKey"][0]
            table = self.VAL.get(key) or self.HOST_DAYS.get(key)
            if table:
                return 200, {"values": [{"resourceId": r, "stat-list": {"stat": [
                    {"statKey": {"key": key}, "data": [table[r]]}]}} for r in body["resourceId"] if r in table]}, {}
        return await super().send(prepared)


def svc():
    s = T.lab_service()
    s.client = CatClient()
    return s


def ask(q, name=""):
    return asyncio.run(svc().query(q, name=name))


class TestHostRunway346(unittest.TestCase):
    Q = "메모리 용량이 가장 먼저 부족해지는 호스트는?"

    def test_unreadable_host_forecast_is_said_and_the_cluster_one_is_shown(self):
        out = ask(self.Q)
        reply = out["reply"]
        self.assertNotIn("Total Capacity", reply)
        self.assertNotIn("1073548540", reply)
        self.assertIn("호스트별 메모리(Memory) 남은 기간은 읽지 못했습니다(not read)", reply)
        self.assertIn("ks-mgmt-cl01 메모리(Memory)는 13일 후", reply)            # 클러스터 단위로 대신
        self.assertEqual(out["used"]["host_runway"], "not read -> cluster runway")

    def test_readable_host_forecast_puts_the_shortest_host_first(self):
        T.LabClient.KINDS["HostSystem"].append(T.res("h2", "esx09", "HostSystem"))
        CatClient.HOST_DAYS = {"OnlineCapacityAnalytics|mem|demand|timeRemaining": {"h1": 40.0, "h2": 9.0}}
        try:
            reply = ask(self.Q)["reply"]
        finally:
            T.LabClient.KINDS["HostSystem"].pop()
            CatClient.HOST_DAYS = {}
        self.assertIn("esx09 메모리(Memory)는 9일 후", reply)
        self.assertIn("호스트 2개 중 가장 짧습니다", reply)
        self.assertLess(reply.index("| esx09 "), reply.index("| esx08 "))
        self.assertNotIn("Total Capacity", reply)

    def test_a_named_host_gets_its_own_forecast(self):
        CatClient.HOST_DAYS = {"OnlineCapacityAnalytics|mem|demand|timeRemaining": {"h1": 40.0}}
        try:
            reply = ask("esx08 호스트 메모리 언제 부족해져?", name="esx08")["reply"]
        finally:
            CatClient.HOST_DAYS = {}
        self.assertIn("esx08 메모리(Memory)는 40일 후", reply)

    def test_the_cluster_runway_and_the_catalog_are_untouched(self):
        # 클러스터 질문은 그대로 클러스터 경로, 용량(KB)을 직접 묻는 호스트 질문은 그대로 카탈로그.
        self.assertIn("ks-mgmt-cl01 메모리(Memory)는 13일 후", ask("ks-mgmt-cl01 클러스터 메모리는 언제 부족해져?")["reply"])
        # 없는 클러스터("Prod")는 다른 클러스터의 값이 아니라 0 match 다(#353, 11-07). / An unknown cluster is 0 match (#353).
        self.assertEqual(ask("Prod 클러스터 메모리는 언제 부족해져?").get("error"), "not_found")
        self.assertIn("Total Capacity (KB)", ask("호스트 메모리 총 용량 알려줘")["reply"])


class TestUsagePercent347(unittest.TestCase):
    def test_cluster_cpu_and_memory_are_percent_not_raw_kb_and_mhz(self):
        reply = ask("ks-mgmt-cl01 클러스터의 CPU·메모리 사용률 알려줘")["reply"]
        self.assertIn("47.2", reply)
        self.assertIn("61.0", reply)
        self.assertIn("| % |", reply)
        for raw in ("2024414981", "216972", "(KB)", "(MHz)"):
            self.assertNotIn(raw, reply)
        self.assertLess(reply.index("CPU 사용률"), reply.index("메모리 사용률"))   # 말한 순서

    def test_the_same_sentence_with_the_cluster_as_name_gives_both_tables(self):
        # name="ks-mgmt-cl01" 이면 이름 경로의 _metric_query 가 메모리 24시간 추이 하나만 답했다(#387, 158 11-09).
        # With the cluster as `name` the named path answered one metric's 24h trend only (#387).
        out = ask("ks-mgmt-cl01 클러스터의 CPU·메모리 사용률 알려줘", name="ks-mgmt-cl01")
        reply = out["reply"]
        self.assertIn("47.2", reply, out)
        self.assertIn("61.0", reply, out)
        self.assertNotIn("기간(period)", reply, out)
        self.assertLess(reply.index("CPU 사용률"), reply.index("메모리 사용률"))

    def test_one_metric_and_the_other_sentence_shape(self):
        for q in ("ks-mgmt-cl01 클러스터 CPU 메모리 사용률", "ks-mgmt-cl01 클러스터 메모리 사용률"):
            reply = ask(q)["reply"]
            self.assertIn("61.0", reply, q)
            self.assertNotIn("(KB)", reply, q)

    def test_hosts_get_the_same_percent_table(self):
        reply = ask("호스트 메모리 사용률 알려줘")["reply"]
        self.assertIn("70.0", reply)
        self.assertNotIn("(KB)", reply)

    def test_other_metrics_and_amounts_keep_their_old_route(self):
        # "사용량" 은 양, GPU·디스크·네트워크는 다른 지표 -- 이 문턱이 가져가지 않는다.
        s = svc()
        for q in ("ks-mgmt-cl01 클러스터 메모리 사용량 알려줘", "esx08 GPU 사용률", "클러스터 디스크 사용률",
                  "호스트 네트워크 사용률"):
            self.assertFalse(s._asks_usage_pct(q), q)

    def test_the_answer_fits_the_cap(self):
        out = ask("ks-mgmt-cl01 클러스터의 CPU·메모리 사용률 알려줘")
        self.assertLessEqual(T.wire_len(out), 2_800)



class TestHostRunwayQA359(unittest.TestCase):
    """#359 관리자 QA(2026-11-07)가 찾은 host runway 의 규칙 1 결함들 — 고치기 전의 실패를 재현한다.
    The rule-1 defects #359's admin QA found in the host runway; each test reproduces the failure before the fix."""

    Q = "메모리 용량이 가장 먼저 부족해지는 호스트는?"

    def setUp(self):
        T.LabClient.KINDS["HostSystem"] += [T.res("h2", "esx09", "HostSystem"), T.res("h3", "esx11", "HostSystem")]

    def tearDown(self):
        del T.LabClient.KINDS["HostSystem"][1:]
        CatClient.HOST_DAYS = {}
        CatClient.FAIL_HOST_LIST = False

    def test_an_unknown_host_name_is_zero_match_not_another_hosts_forecast(self):
        # F1: "esx99" 에 esx09 의 9일이 나갔다. 짧은 오타(esx8)도 같았다.
        CatClient.HOST_DAYS = {"OnlineCapacityAnalytics|mem|demand|timeRemaining": {"h1": 40.0, "h2": 9.0}}
        for name in ("esx99", "esx8"):
            out = ask(f"{name} 호스트 메모리 언제 부족해져?", name=name)
            self.assertEqual(out.get("error"), "not_found", name)
            self.assertIn(f"'{name}' 호스트 0개(0 match)", out["detail"], name)
            self.assertNotIn("esx09", json.dumps(out, ensure_ascii=False), name)

    def test_with_no_resource_named_the_soonest_resource_of_any_host_leads(self):
        # F3: 메모리로만 줄 세워 CPU 3일 호스트(esx11)가 표에서 빠지고 빠졌다는 말도 없었다.
        CatClient.HOST_DAYS = {"OnlineCapacityAnalytics|mem|demand|timeRemaining": {"h1": 40.0, "h2": 9.0},
                               "OnlineCapacityAnalytics|cpu|demand|timeRemaining": {"h1": 5.0, "h3": 3.0}}
        reply = ask("가장 먼저 부족해지는 호스트는?")["reply"]
        self.assertIn("esx11 CPU는 3일 후", reply)
        self.assertIn("호스트 3개 중 가장 짧습니다", reply)
        for host in ("| esx11 ", "| esx08 ", "| esx09 "):
            self.assertIn(host, reply)

    def test_a_named_resource_ranks_by_it_and_says_which_hosts_had_no_value(self):
        CatClient.HOST_DAYS = {"OnlineCapacityAnalytics|mem|demand|timeRemaining": {"h1": 40.0, "h2": 9.0},
                               "OnlineCapacityAnalytics|cpu|demand|timeRemaining": {"h3": 3.0}}
        reply = ask(self.Q)["reply"]
        self.assertIn("esx09 메모리(Memory)는 9일 후", reply)
        self.assertIn("1개 호스트의 메모리(Memory) 예측 값 0개", reply)      # F3: the note is kept, not dropped

    def test_a_year_or_more_reads_as_such_in_the_head(self):
        # F9: 표는 "1년 이상" 인데 첫 줄은 "400일 후 (~2027-…)" 였다.
        CatClient.HOST_DAYS = {"OnlineCapacityAnalytics|mem|demand|timeRemaining": {"h1": 400.0}}
        head = ask(self.Q)["reply"].split("\n", 1)[0]
        self.assertIn("1년 이상", head)
        self.assertNotIn("400일 후", head)

    def test_a_failed_host_list_is_a_failure_not_zero_hosts(self):
        # F10: 목록 읽기 503 을 "호스트 0개에서 예측 값 0개" 로 말했다.
        CatClient.FAIL_HOST_LIST = True
        out = ask(self.Q)
        self.assertEqual(out.get("error"), "read_failed")
        self.assertIn("0개라는 뜻이 아닙니다", out["detail"])

    def test_the_not_read_note_never_pushes_the_answer_past_the_cap(self):
        # F6: 안내를 붙인 뒤 다시 재지 않아 상한을 넘겼다. 같이 안 들어가면 안내만 내고 클러스터 값은 칩으로.
        out = asyncio.run(svc().query(self.Q, budget=600))
        self.assertLessEqual(T.wire_len(out), 600)
        self.assertIn("읽지 못했습니다(not read)", out["reply"])
        self.assertEqual(out.get("next"), ["클러스터별 남은 기간 보여줘"])
        self.assertIn("ks-mgmt-cl01 메모리(Memory)는 13일 후", ask("클러스터별 남은 기간 보여줘")["reply"])

    def test_alert_cause_and_setup_questions_are_not_forecasts(self):
        # F7: "호스트 메모리 부족해지면 알림 와?" 가 알림 목록 대신 용량 예측으로 갔다.
        from product_mcp import capacity
        s = svc()
        for q in ("호스트 메모리 부족해지면 알림 와?", "호스트 메모리 부족해지는 원인은?",
                  "호스트 메모리 부족 알람 설정 방법"):
            self.assertFalse(capacity.asks_host_runway(s, q), q)
        self.assertTrue(capacity.asks_host_runway(s, "호스트 메모리 언제 부족해져?"))


class TestUsagePercentQA359(unittest.TestCase):
    """#359 관리자 QA F4: CPU·메모리 둘 중 하나가 실패하면 카탈로그(KB·MHz 원값)로 떨어졌다 — 이 PR 이 막으려던 답.
    #359 admin QA F4: one failed metric of two dropped to the catalog's KB/MHz columns, the answer this PR stops."""

    def test_a_misspelt_cluster_is_zero_match_not_another_clusters_raw_values(self):
        out = ask("ks-mgmt-cl1 클러스터의 CPU·메모리 사용률 알려줘")
        text = json.dumps(out, ensure_ascii=False)
        for raw in ("2024414981", "216972", "(KB)", "(MHz)"):
            self.assertNotIn(raw, text)
        self.assertIn("0 match", text)

    def test_a_metric_with_no_value_is_said_and_the_other_is_kept(self):
        saved = CatClient.VAL["cpu|capacity_usagepct_average"]
        CatClient.VAL["cpu|capacity_usagepct_average"] = {"h1": 30.0, "h2": 20.0}       # the cluster has none
        try:
            reply = ask("ks-mgmt-cl01 클러스터의 CPU·메모리 사용률 알려줘")["reply"]
        finally:
            CatClient.VAL["cpu|capacity_usagepct_average"] = saved
        self.assertIn("61.0", reply)
        self.assertIn("CPU 사용률(%)은 읽지 못했습니다(not read)", reply)
        for raw in ("2024414981", "216972", "(KB)", "(MHz)"):
            self.assertNotIn(raw, reply)


if __name__ == "__main__":
    unittest.main()


class TestHostRunwayRouteAndGuards388(unittest.TestCase):
    """#388 (158, 11-09): "호스트" 낱말 없는 "esx08 메모리 언제 부족해져?" 가 클러스터 남은 기간(ks-mgmt-cl01 8일)으로
    답했고, Operations 가 못 계산한 예측(-1)은 "-1일 후 (~어제) 부족 예상" 으로 1위에 올랐으며 0 은 "0일 후" 였다.
    A host name without the kind word reached the cluster forecast; -1 ranked first as "-1 days (~yesterday)"; 0 read "in 0 days"."""

    MEM = "OnlineCapacityAnalytics|mem|demand|timeRemaining"

    def setUp(self):
        T.LabClient.KINDS["HostSystem"].append(T.res("h2", "esx09", "HostSystem"))

    def tearDown(self):
        T.LabClient.KINDS["HostSystem"].pop()
        CatClient.HOST_DAYS = {}
        T.LabClient.LATEST[self.MEM]["c1"] = 13.0

    def test_a_host_name_without_the_host_word_gets_the_host_forecast(self):
        CatClient.HOST_DAYS = {self.MEM: {"h1": 40.0, "h2": 9.0}}
        reply = ask("esx08 메모리 언제 부족해져?")["reply"]
        self.assertTrue(reply.startswith("esx08 메모리(Memory)는 40일 후"), reply)
        self.assertNotIn("ks-mgmt-cl01", reply.split("\n", 1)[0])

    def test_a_negative_forecast_is_no_value_and_zero_is_already_short(self):
        CatClient.HOST_DAYS = {self.MEM: {"h1": -1.0, "h2": 0.0}}
        reply = ask("메모리 용량이 가장 먼저 부족해지는 호스트는?")["reply"]
        self.assertTrue(reply.startswith("esx09 메모리(Memory)는 이미 부족합니다(already short"), reply)
        self.assertNotIn("-1일", reply)
        self.assertNotIn("0일 후", reply)
        self.assertIn("1개 호스트의 메모리(Memory) 예측 값 0개", reply)

    def test_the_cluster_forecast_follows_the_same_rules(self):
        T.LabClient.LATEST[self.MEM]["c1"] = 0.0
        reply = ask("ks-mgmt-cl01 클러스터 메모리는 언제 부족해져?")["reply"]
        self.assertIn("ks-mgmt-cl01 메모리(Memory)는 이미 부족합니다(already short", reply)
        self.assertNotIn("0일 후", reply)
        T.LabClient.LATEST[self.MEM]["c1"] = -1.0
        reply = ask("ks-mgmt-cl01 클러스터 메모리는 언제 부족해져?")["reply"]
        self.assertNotIn("-1일", reply)
        self.assertIn("| - |", reply)          # 값 없음 칸 / the no-value cell


class TestAlreadyShortHeadReadsCleanly399(unittest.TestCase):
    """A 리뷰(PR #399 P3): 0일 항목의 첫 줄이 "이미 부족합니다 -- 예상됩니다" 로 부딪혔다.
    The zero-day head read "already short -- expected" (A's review on #399 P3)."""
    MEM = "OnlineCapacityAnalytics|mem|demand|timeRemaining"

    def tearDown(self):
        T.LabClient.LATEST[self.MEM]["c1"] = 13.0

    def test_no_expected_after_already_short(self):
        T.LabClient.LATEST[self.MEM]["c1"] = 0.0
        head = ask("ks-mgmt-cl01 클러스터 메모리는 언제 부족해져?")["reply"].split("\n", 1)[0]
        self.assertIn("이미 부족합니다(already short, 남은 기간 0일).", head)
        self.assertNotIn("예상", head.split(" — ")[0])
