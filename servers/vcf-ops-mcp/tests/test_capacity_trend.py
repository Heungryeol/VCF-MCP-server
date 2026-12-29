"""2026-10-19 개발자 A(BVX-Agent) 21문 중 Ops 지표·용량 질문(관리자 요청, 소유자 리뷰 필요).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_capacity_trend
"""
from __future__ import annotations

import asyncio
import datetime
import json
import math
import os
import sys
import re
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import overall, trend                              # noqa: E402
from product_mcp.config import Config                     # noqa: E402
from product_mcp.spec_index import ApiIndex               # noqa: E402
from product_mcp.tools import ToolService, wire_len       # noqa: E402

import test_smoke as smoke                                # noqa: E402

SPEC_PATH = os.path.join(os.path.dirname(__file__), "..", "specs", "vcf-ops.json")
NOW = int(datetime.datetime.now().timestamp() * 1000)
HOUR = 3600 * 1000


def res(i, name, kind):
    return {"identifier": i, "resourceKey": {"name": name, "resourceKindKey": kind, "adapterKindKey": "VMWARE"}}


def _axis(chart):
    """The y-axis range text "lo --> hi" whatever the axis title says."""
    import re
    return re.search(r'y-axis "[^"]*" ([^\n]+)', chart).group(1)


class LabClient:
    """종류별 목록, 자식 관계, 키마다 최근값. 랩 모양(9.1.1)의 축소판."""

    KINDS = {"ClusterComputeResource": [res("c1", "ks-mgmt-cl01", "ClusterComputeResource")],
             "Datastore": [res("d1", "esx08-datastore-bay9", "Datastore"), res("d2", "ks-mgmt-cl01-ds-vsan01", "Datastore")],
             "HostSystem": [res("h1", "esx08", "HostSystem")]}
    CHILDREN = {"c1": [res("h1", "esx08", "HostSystem"), res("h2", "esx09", "HostSystem")],
                "h1": [res("v1", "vm-a", "VirtualMachine"), res("v2", "vm-b", "VirtualMachine")],
                "h2": [res("v3", "vm-c", "VirtualMachine")]}
    LATEST = {"OnlineCapacityAnalytics|cpu|demand|capacityRemaining": {"c1": 30_000.0},          # MHz
              "OnlineCapacityAnalytics|mem|demand|capacityRemaining": {"c1": 100 * 1024 * 1024.0},  # KB
              "OnlineCapacityAnalytics|cpu|demand|timeRemaining": {"c1": 95.0},
              "OnlineCapacityAnalytics|mem|demand|timeRemaining": {"c1": 13.0},
              "OnlineCapacityAnalytics|diskspace|total|timeRemaining": {"d1": 40.0, "d2": 221.0},
              "OnlineCapacityAnalytics|diskspace|total|capacityRemaining": {"d1": 3575.3, "d2": 55_000.0},
              "OnlineCapacityAnalytics|capacityRemainingPercentage": {"d1": 18.0, "d2": 60.0, "c1": 21.5},
              "cpu|demandmhz": {"v1": 1000.0, "v2": 2000.0, "v3": 3000.0},                     # 평균 2 GHz
              "mem|host_demand": {"v1": 8 * 1024 * 1024.0, "v2": 8 * 1024 * 1024.0, "v3": 8 * 1024 * 1024.0}}

    STALE: dict = {}

    def __init__(self):
        self.calls = []

    async def send(self, prepared):
        url = str(prepared.url)
        self.calls.append(url)
        if prepared.method == "GET":
            if "/relationships/" in url:
                rid = url.split("/resources/")[1].split("/")[0]
                return 200, {"resourceList": self.CHILDREN.get(rid, [])}, {}
            kind = (prepared.query or {}).get("resourceKind")
            kind = kind[0] if isinstance(kind, list) else kind
            return 200, {"resourceList": self.KINDS.get(kind, [])}, {}
        body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else prepared.body
        key = body["statKey"][0]
        vals = dict(self.LATEST.get(key, {}))
        if not body.get("currentOnly"):
            vals.update(self.STALE.get(key, {}))     # 지금 값이 없는 대상의 마지막 값(꺼진 VM)
        return 200, {"values": [{"resourceId": rid, "stat-list": {"stat": [
            {"statKey": {"key": key}, "data": [vals[rid]]}]}} for rid in body["resourceId"] if rid in vals]}, {}

    async def health(self):
        return {"reachable": True}


def lab_service():
    index = ApiIndex()
    with open(SPEC_PATH, encoding="utf-8") as fh:
        index.add_spec(json.load(fh), "vcf-ops")
    config = Config(api_host="product", api_user="u", api_password="p", max_response_chars=2_800)
    return ToolService(config, index, LabClient())


class TestDatastoreRunout(unittest.TestCase):
    """9번: "esx08-datastore-bay9 데이터스토어 여유 공간이 언제쯤 소진될 것으로 예측돼?" 가 여유 공간
    24시간 요약(3575.28 GB 평평)으로 나갔다. Operations 의 Time Remaining 으로 답한다."""

    def test_the_named_datastore_gets_days_date_and_remaining(self):
        out = asyncio.run(lab_service().query("esx08-datastore-bay9 데이터스토어 여유 공간이 언제쯤 소진될 것으로 예측돼?"))
        self.assertIn("esx08-datastore-bay9 는 40일 후", out["reply"])
        self.assertIn("3,575.3 GB", out["reply"])
        self.assertNotIn("ks-mgmt-cl01-ds-vsan01", out["reply"])

    def test_without_a_name_the_shortest_comes_first(self):
        out = asyncio.run(lab_service().query("데이터스토어 공간이 언제 꽉 차?"))
        self.assertLess(out["reply"].index("esx08-datastore-bay9"), out["reply"].index("ks-mgmt-cl01-ds-vsan01"))


class TestRunwayInMonths(unittest.TestCase):
    """10번: "지난 3개월 추세로 보면 CPU 용량은 몇 개월 남았어?" 가 답 없이 끝났다."""

    def test_months_question_takes_the_runway_route_and_shows_months(self):
        svc = lab_service()
        self.assertTrue(svc._asks_for_runway("지난 3개월 추세로 보면 CPU 용량은 몇 개월 남았어?"))
        out = asyncio.run(svc.query("지난 3개월 추세로 보면 CPU 용량은 몇 개월 남았어?"))
        self.assertIn("95일(약 3.2개월)", out["reply"])


class TestVmFit(unittest.TestCase):
    """8번: "이 클러스터에 지금 사양으로 VM 을 몇 대 더 올릴 수 있어?" -- CPU 사용률 한 줄이 나갔다."""

    def test_the_smaller_of_cpu_and_memory_fit(self):
        out = asyncio.run(lab_service().query("ks-mgmt-cl01 클러스터에 지금 사양으로 VM 을 몇 대 더 올릴 수 있어?"))
        reply = out["reply"]
        # CPU 30 GHz / 2 GHz = 15, 메모리 100 GB / 8 GB = 12 -> 12대.
        self.assertIn("약 12대", reply)
        self.assertIn("CPU 15대", reply)
        self.assertIn("어림", reply)

    def test_a_deleted_vm_is_not_averaged(self):
        # 159 (52618d8): 지운 VM 12개의 마지막 값이 평균에 들어가 CPU 36대, crosscheck 는 33대였다.
        gone = dict(res("v9", "vm-gone", "VirtualMachine"),
                    resourceStatusStates=[{"resourceState": "NOT_EXISTING"}])
        LabClient.CHILDREN["h2"].append(gone)
        LabClient.LATEST["cpu|demandmhz"]["v9"] = 50_000.0
        LabClient.LATEST["mem|host_demand"]["v9"] = 512 * 1024 * 1024.0
        try:
            reply = asyncio.run(lab_service().query("ks-mgmt-cl01 클러스터에 VM 몇 대 더 올릴 수 있어?"))["reply"]
            self.assertIn("약 12대", reply)
            self.assertIn("CPU 15대", reply)
        finally:
            LabClient.CHILDREN["h2"].remove(gone)
            del LabClient.LATEST["cpu|demandmhz"]["v9"], LabClient.LATEST["mem|host_demand"]["v9"]

    def test_a_long_powered_off_vm_is_not_averaged_with_its_last_value(self):
        # 159 (4ce259c): currentOnly 없이 읽어 꺼진 VM 의 옛 demand 가 평균을 낮췄다 -- CPU 35대, crosscheck 33대.
        LabClient.CHILDREN["h2"].append(res("v8", "vm-off", "VirtualMachine"))
        LabClient.STALE = {"cpu|demandmhz": {"v8": 10.0}, "mem|host_demand": {"v8": 1024.0}}
        try:
            reply = asyncio.run(lab_service().query("ks-mgmt-cl01 클러스터에 VM 몇 대 더 올릴 수 있어?"))["reply"]
            self.assertIn("CPU 15대", reply)
            self.assertIn("약 12대", reply)
        finally:
            LabClient.CHILDREN["h2"].pop()
            LabClient.STALE = {}


class TestTrendBuckets(unittest.TestCase):
    """1·4번: "ks-mgmt-cl01 의 지난 24시간 메모리 사용률 추이" 가 288개 점의 요약 한 줄이었다."""

    def test_a_day_is_cut_into_two_hour_rows_aligned_to_the_hour(self):
        span = (NOW - 24 * HOUR, NOW)
        pts = [(span[0] + i * 300_000, 50.0 + i % 7) for i in range(288)]
        step, rows = trend.buckets(pts, span)
        self.assertEqual(step, 2 * HOUR)
        self.assertLessEqual(len(rows), 13)
        kst = datetime.timezone(datetime.timedelta(hours=9))
        second = datetime.datetime.fromtimestamp(rows[1]["start"] / 1000, kst)
        self.assertEqual((second.minute, second.hour % 2), (0, 0))

    def test_the_reply_has_rows_a_sparkline_and_a_chart_under_the_cap(self):
        pts = smoke._hourly(2, lambda d: 50 + 20 * math.sin(d.hour / 24 * 6.28))
        shift = NOW - pts[-1][0]
        pts = [(t + shift, x) for t, x in pts]
        svc = smoke.TestTimeOfDayFilterOnOneObject()._svc(pts)
        out = asyncio.run(svc._metric_query("esx08 지난 24시간 CPU 사용률 추이", "esx08",
                                            svc._detect_stat_key("CPU 사용률"), None))
        self.assertIn("흐름(trend) ", out["reply"])
        self.assertIn("구간별(by interval):", out["reply"])
        self.assertIn("```mermaid\n%%{init", out["reply"])
        self.assertIn("plotColorPalette", out["reply"])
        self.assertIn("\nxychart-beta\n", out["reply"])
        self.assertNotIn("data", out)
        self.assertLessEqual(wire_len(out), 2_800)
        svc.config.trend_chart = "off"
        out = asyncio.run(svc._metric_query("esx08 지난 24시간 CPU 사용률 추이", "esx08",
                                            svc._detect_stat_key("CPU 사용률"), None))
        self.assertNotIn("mermaid", out["reply"])


class TestTwoPeriods(unittest.TestCase):
    """6번: "지난주 대비 이번 주 메모리 사용률 변화" 가 지난주 평균 한 줄이었다."""

    def test_each_period_is_a_row_and_the_change_is_the_third(self):
        smoke.pin_clock_kst(self, weekday=2)            # this week has data from its first hour on; a Monday 00:10 has none
        pts = smoke._hourly(10, lambda d: 60.0 if d.weekday() == 0 and d.date() == datetime.date.today() else 50.0)
        shift = int(time.time() * 1000) - pts[-1][0]
        pts = [(t + shift, x) for t, x in pts]
        svc = smoke.TestTimeOfDayFilterOnOneObject()._svc(pts)
        out = asyncio.run(svc._metric_query("esx08 지난주 대비 이번 주 CPU 사용률 변화는?", "esx08",
                                            svc._detect_stat_key("CPU 사용률"), None))
        self.assertIn("기간 비교(comparison)", out["reply"])
        self.assertIn("차이(change, 뒤 - 앞)", out["reply"])
        self.assertEqual(out["reply"].count("\n| 20"), 2)          # 기간 두 줄

    def test_a_single_period_is_not_split(self):
        svc = smoke.service([])
        self.assertIsNone(trend.split_periods("지난주 메모리 사용률", svc._parse_time_range))


class TestNetworkAndSingleAnswers(unittest.TestCase):
    """3번 "네트워크 사용량이 가장 많은 VM 5대" 가 CPU 순위로, 5번 "가장 많이 오른 VM 은?" 이 평균 5개로 나갔다."""

    def test_network_has_its_own_key_and_unit(self):
        svc = smoke.service([])
        self.assertEqual(svc._detect_stat_key("네트워크 사용량이 가장 많은 VM 5대는?"), "net|usage_average")
        from product_mcp.api_client import unit_of
        self.assertEqual(unit_of("net|usage_average"), "KBps")
        # 표에 없는 지표는 CPU 로 바꾸지 않는다.
        self.assertIsNone(svc._detect_stat_key("VM 패킷 드롭 많은 순"))

    def test_one_is_asked_one_is_given_and_growth_is_read(self):
        svc = smoke.service([])
        q = "지난 30일 동안 CPU 사용률이 가장 많이 오른 VM 은?"
        self.assertEqual(svc._detect_top_n(q), (1, True))
        self.assertTrue(svc._detect_growth_mode(q))
        self.assertEqual(svc._detect_top_n("지난 일주일간 메모리 가장 많이 줄어든 호스트"), (5, True))



# ---- 알림·목록 (A 11~18번) ---------------------------------------------------------------------
def _alert(i, name, level, status="ACTIVE", rid=None):
    return {"alertId": f"a{i}", "resourceId": rid or f"r{i}", "alertDefinitionName": name, "alertLevel": level,
            "status": status, "controlState": "OPEN", "startTimeUTC": NOW - i * HOUR}


class AlertClient:
    ALERTS = ([_alert(0, "Objects are not receiving data from adapter instance", "IMMEDIATE", rid="cont")]
              + [_alert(i, "NTP Servers are not reachable", "WARNING", "CANCELED", rid="h1") for i in range(1, 9)]
              + [_alert(9, "Resource Pool has memory contention", "CRITICAL", "CANCELED", rid="rp")]
              + [_alert(10, "Datastore is running out of disk space", "WARNING", rid="d1")])
    KIND = {"cont": "Container", "h1": "HostSystem", "rp": "ResourcePool", "d1": "Datastore"}
    DEFS = [{"id": "x1", "name": "Host CPU usage is high", "resourceKindKey": "HostSystem"},
            {"id": "x2", "name": "Host memory usage is high", "resourceKindKey": "HostSystem"},
            {"id": "x3", "name": "VM CPU demand is high", "resourceKindKey": "VirtualMachine"}]

    async def send(self, prepared):
        url = str(prepared.url)
        if prepared.method == "GET" and "alertdefinitions" in url:
            return 200, {"pageInfo": {"totalCount": len(self.DEFS)}, "alertDefinitions": self.DEFS}, {}
        if prepared.method == "GET":
            ids = (prepared.query or {}).get("resourceId") or []
            return 200, {"resourceList": [res(i, i, self.KIND.get(i, "Other")) for i in ids]}, {}
        body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else (prepared.body or {})
        crit = body.get("alertCriticality")
        rows = [a for a in self.ALERTS if (not crit or a["alertLevel"] in crit)
                and (not body.get("activeOnly") or a["status"] == "ACTIVE")]
        return 200, {"alerts": rows}, {}

    async def health(self):
        return {"reachable": True}


def alert_service():
    index = ApiIndex()
    with open(SPEC_PATH, encoding="utf-8") as fh:
        index.add_spec(json.load(fh), "vcf-ops")
    config = Config(api_host="product", api_user="u", api_password="p", max_response_chars=2_800)
    return ToolService(config, index, AlertClient())


class TestAlertQuestions(unittest.TestCase):
    def ask(self, q, **kw):
        return asyncio.run(alert_service().query(q, **kw))

    def test_critical_means_critical_only(self):
        # 13번: "지금 활성화된 Critical 경보" 에 IMMEDIATE 가 나갔다. 진행 중 CRITICAL 은 0건.
        svc = alert_service()
        self.assertEqual(svc._detect_alert_query("지금 활성화된 Critical 경보 보여줘")["alertCriticality"], ["CRITICAL"])
        self.assertEqual(svc._detect_alert_query("심각한 경보")["alertCriticality"], ["CRITICAL", "IMMEDIATE"])
        self.assertNotIn("alertCriticality", svc._detect_alert_query("경보를 심각도별로 집계해줘"))
        out = self.ask("지금 활성화된 Critical 경보 보여줘")
        self.assertIn("0건", out["reply"])
        self.assertNotIn("Objects are not receiving data from adapter instance | IMMEDIATE", out["reply"])

    def test_by_severity_counts_each_level(self):
        # 14번: 목록이 나갔다. 지난 7일 기간으로 해소된 것까지 센다.
        out = self.ask("지난 7일 경보를 심각도별로 집계해줘")
        self.assertIn("심각도별(by severity) CRITICAL 1건, IMMEDIATE 1건, WARNING 9건", out["reply"])

    def test_most_frequent_kind_comes_first(self):
        # 18번: 이름별 많은 순.
        out = self.ask("지난 7일 가장 자주 발생한 경보 종류는?")
        self.assertIn("가장 자주 발생한 것은 'NTP Servers are not reachable' 8건", out["reply"])

    def test_alerts_on_one_kind_of_object(self):
        # 17번: "데이터스토어 용량 경보가 걸린 대상 있어?" -- 데이터스토어 객체의 용량 알림만.
        out = self.ask("데이터스토어 용량 경보가 걸린 대상 있어?")
        self.assertIn("Datastore is running out of disk space", out["reply"])
        self.assertNotIn("NTP", out["reply"])

    def test_definitions_are_filtered_by_the_quoted_words(self):
        # 16번: '경보 정의 중 "host cpu"' 가 진행 중 알림 목록으로 나갔다.
        out = self.ask('경보 정의 중 "host cpu" 와 관련된 것 보여줘')
        self.assertIn("Host CPU usage is high", out["reply"])
        self.assertNotIn("Host memory usage is high", out["reply"])
        out = self.ask("경보 정의 중 관련된 것 보여줘", name="host cpu")
        self.assertIn("Host CPU usage is high", out["reply"])


class TestPaging(unittest.TestCase):
    """11·15번: "35개 중 11개", "29건 중 12건" 뒤 "나머지 보여줘" 가 이어지지 않았다."""

    def test_the_rest_of_an_alert_list_comes_next(self):
        svc = alert_service()
        svc.config.max_response_chars = 700
        first = asyncio.run(svc.query("지난 7일 알림 목록"))
        self.assertIn("'나머지 보여줘' 로", first["reply"])
        rest = asyncio.run(svc.query("나머지 보여줘"))
        self.assertIn("이어서(continued): 전체 11건 중", rest["reply"])
        # 다른 질문을 하면 앞 목록은 잊는다(다른 tool 로 물어도 -- QA M5).
        asyncio.run(svc.query("지금 활성화된 Critical 경보 보여줘"))
        self.assertIn("이어서 보여줄 Operations 목록이 없습니다", asyncio.run(svc.query("나머지 보여줘"))["reply"])

    def test_idle_with_parentheses_goes_to_reclaim(self):
        # 12번: "유휴(idle) VM 이나 전원만 켜져 있는 VM" 이 전원 상태 목록으로 나갔다.
        svc = alert_service()
        self.assertEqual(svc._detect_optimization("유휴(idle) VM 이나 전원만 켜져 있는 VM 알려줘"), ("reclaim", "IDLE"))


class TestSuggestions(unittest.TestCase):
    """2번: "이어서 물어볼 만한 것" 을 겹치지 않게 3개."""

    def test_three_distinct_and_not_the_question_itself(self):
        from product_mcp import suggest
        out = {"status": "ok", "ok": True, "reply": "x"}
        suggest.offer(out, [suggest.NEXT_TEXT["runway"], suggest.NEXT_TEXT["runway"]], 2_800, wire_len,
                      asked="클러스터별 용량 남은 기간은?")
        self.assertEqual(len(out["next"]), 3)
        self.assertEqual(len(set(out["next"])), 3)
        self.assertFalse(any("남은 기간" in q for q in out["next"]))


class TestQaRound7c5bad6(unittest.TestCase):
    """vcf-qa 가 7c5bad6 에서 찾은 것(H1~H5, M1~M3, M6~M8)."""

    def test_capacity_words_leave_neighbour_questions_alone(self):
        from product_mcp import capacity
        svc = smoke.service([])
        for q in ("Critical 알림 몇 개 더 있어?", "GPU 몇 개 더 할당할 수 있어?", "경보 몇 개 더 있어?"):
            self.assertFalse(capacity.asks_vm_fit(q), q)
        self.assertTrue(capacity.asks_vm_fit("이 클러스터에 VM 몇 대 더 올릴 수 있어?"))
        for q in ("GPU 남은 용량 알려줘", "vSAN 남은 용량은?", "esx08 메모리 남은 용량"):
            self.assertFalse(svc._asks_for_headroom(q), q)
        for q in ("vCenter 인증서 몇 달 남았어?", "라이선스 몇 달 남았어?", "인증서 만료까지 몇 주 남았어?"):
            self.assertFalse(svc._asks_for_runway(q), q)

    def test_a_datastore_name_holding_the_word_datastore_is_read_whole(self):
        LabClient.KINDS["Datastore"].append(res("d3", "esx08-datastore-bay3", "Datastore"))
        LabClient.LATEST["OnlineCapacityAnalytics|diskspace|total|timeRemaining"]["d3"] = 5.0
        try:
            out = asyncio.run(lab_service().query("esx08-datastore-bay9 언제 꽉 차?"))
            self.assertIn("esx08-datastore-bay9 는 40일 후", out["reply"])
            self.assertNotIn("bay3", out["reply"])
        finally:
            LabClient.KINDS["Datastore"].pop()
            del LabClient.LATEST["OnlineCapacityAnalytics|diskspace|total|timeRemaining"]["d3"]

    def test_new_routes_fit_the_deployed_cap(self):
        svc = lab_service()
        svc.config.max_response_chars = 1500
        for q in ("데이터스토어 공간이 언제 꽉 차?", "ks-mgmt-cl01 클러스터에 VM 몇 대 더 올릴 수 있어?",
                  "ks-mgmt-cl01 클러스터의 남은 용량(CPU·메모리·스토리지)은?"):
            self.assertLessEqual(wire_len(asyncio.run(svc.query(q))), 1500, q)
        pts = smoke._hourly(2, lambda d: 50 + 20 * math.sin(d.hour / 24 * 6.28))
        shift = NOW - pts[-1][0]
        msvc = smoke.TestTimeOfDayFilterOnOneObject()._svc([(t + shift, x) for t, x in pts])
        for cap in (1500, 1000):
            msvc.config.max_response_chars = cap
            out = asyncio.run(msvc._metric_query("esx08 지난 24시간 CPU 사용률 추이", "esx08",
                                                 msvc._detect_stat_key("CPU 사용률"), None))
            self.assertLessEqual(wire_len(out), cap)

    def test_a_long_forecast_is_not_a_date(self):
        from product_mcp import capacity
        self.assertEqual(capacity.days_text(400), "1년 이상(1 year+)")

    def test_vm_fit_skips_powered_off_and_never_goes_negative(self):
        saved = dict(LabClient.LATEST["cpu|demandmhz"])
        LabClient.LATEST["cpu|demandmhz"].update({"v2": 0.0, "v3": 0.0})
        try:
            out = asyncio.run(lab_service().query("ks-mgmt-cl01 클러스터에 VM 몇 대 더 올릴 수 있어?"))
            self.assertIn("CPU 30대", out["reply"])            # 30 GHz / 1 GHz, 0 은 뺌
            self.assertIn("실사용량(demand)", out["reply"])
        finally:
            LabClient.LATEST["cpu|demandmhz"] = saved

    def test_an_address_with_a_port_is_not_a_clock(self):
        svc = smoke.service([])
        self.assertIsNone(svc._parse_time_range("10.0.0.1:22 SSH 실패"))

    def test_a_three_day_trend_has_no_backwards_row_and_dated_labels(self):
        span = (NOW - 72 * HOUR, NOW)
        pts = [(span[0] + i * 6 * HOUR, 40.0 + i) for i in range(13)]
        step, rows = trend.buckets(pts, span, 6 * HOUR)
        self.assertTrue(all(r["end"] > r["start"] for r in rows))
        chart = trend.mermaid("x", step, rows, "%", span[1] - span[0], "메모리 사용률")
        self.assertIn('y-axis "메모리 사용률 (%)" ', chart)
        self.assertIn('x-axis "시간 (KST, 6시간 평균)" [', chart)
        labels = chart.split('" [')[1].split("]")[0].split(", ")      # x-axis "<title>" [labels]
        self.assertEqual(len(labels), len(set(labels)))

    def test_a_percent_over_100_keeps_the_axis_upright(self):
        """중첩 ESXi VM 메모리 사용률 150.9%(over-commit): 축 위쪽을 100 으로 자르니 "150.4 --> 100.0" 으로
        뒤집혀 선이 바닥에 깔렸다(159 화면, 2026-10-29). 100 을 넘는 값은 값 위까지 축을 둔다."""
        span = (NOW - 24 * HOUR, NOW)
        pts = [(span[0] + i * HOUR, 150.9) for i in range(25)]
        step, rows = trend.buckets(pts, span, HOUR)
        chart = trend.mermaid("x", step, rows, "%", span[1] - span[0])
        axis = _axis(chart)
        y0, y1 = (float(v) for v in axis.split(" --> "))
        self.assertLess(y0, 150.9)
        self.assertGreater(y1, 150.9)
        # 0 에서 150 까지 오르는 값: 아래는 0, 위는 150 위.
        pts = [(span[0] + i * HOUR, i * 6.0) for i in range(26)]
        step, rows = trend.buckets(pts, span, HOUR)
        chart = trend.mermaid("x", step, rows, "%", span[1] - span[0])
        axis = _axis(chart)
        y0, y1 = (float(v) for v in axis.split(" --> "))
        self.assertEqual(y0, 0.0)
        self.assertGreater(y1, 150.0)
        # 100 아래 값(과 꼭 100.0)은 지금처럼 100 에서 멈춘다(QA 10-29: 경계 확인).
        for flat in (99.8, 100.0):
            pts = [(span[0] + i * HOUR, flat) for i in range(25)]
            step, rows = trend.buckets(pts, span, HOUR)
            chart = trend.mermaid("x", step, rows, "%", span[1] - span[0])
            self.assertIn(" --> 100.0", chart, flat)

    def test_plural_and_hour_profile_wording(self):
        svc = smoke.service([])
        self.assertEqual(svc._detect_top_n("CPU 사용률이 가장 높은 VM 들은?")[0], 5)
        self.assertFalse(svc._detect_growth_mode("오른쪽 패널의 CPU"))
        for q in ("bvx-mcp CPU 어느 시간대가 가장 높아?", "CPU 피크 타임", "CPU peak time", "CPU 사용률이 높은 시간대 보여줘"):
            self.assertTrue(svc._asks_hour_profile(q), q)

    def test_alert_kind_filter_is_off_for_nsx_and_vsan_and_says_what_it_left_out(self):
        svc = alert_service()
        self.assertIsNone(svc._alert_kind("NSX 호스트 전송 노드 알림"))
        self.assertIsNone(svc._alert_kind("vSAN 클러스터 경보"))
        out = asyncio.run(svc.query("클러스터 알림 보여줘"))
        self.assertIn("다른 종류 객체의 알림", out["reply"])


class TestAlertsByObjectAndNamedKind(unittest.TestCase):
    """QA 7c5bad6 L4·L11."""

    def test_most_alerts_by_object(self):
        out = asyncio.run(alert_service().query("지난 7일 알림 중 가장 많이 발생한 호스트는?"))
        self.assertIn("알림이 가장 많은 대상은 'h1' 8건", out["reply"])

    def test_a_named_host_with_a_kind_narrows_both(self):
        AlertClient.ALERTS.append(_alert(11, "Datastore is running out of disk space", "WARNING", rid="esx09-ds"))
        AlertClient.KIND["esx09-ds"] = "Datastore"
        try:
            out = asyncio.run(alert_service().query("d1 데이터스토어 알림"))
            self.assertIn("'d1'", out["reply"])
            self.assertNotIn("esx09-ds", out["reply"])
        finally:
            AlertClient.ALERTS.pop()


class TestLoginFailRouting(unittest.TestCase):
    def test_settings_and_kb_questions_stay(self):
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "gateway", "src"))
        from brcm_mcp.handover import asks_for_log_lines
        self.assertTrue(asks_for_log_lines("지난 24시간 로그인 실패 이벤트 있어?"))
        for q in ("ESXi 로그인 실패 잠금 횟수 설정 알려줘", "인증 실패 KB 알려줘", "비밀번호 실패 정책"):
            self.assertFalse(asks_for_log_lines(q), q)


if __name__ == "__main__":
    unittest.main()


class TestUsageAbove100KeepsTheAxisUpright(unittest.TestCase):
    """메모리 사용률 150.91% 의 24시간 추이가 축이 뒤집힌 빈 그래프로 나왔다(159, 2026-10-27 09:58, 이슈 #94 4번)."""

    def test_trend_chart_does_not_cap_the_top_below_the_bottom(self):
        from product_mcp import trend
        span = (NOW - 24 * HOUR, NOW)
        pts = [(span[0] + i * HOUR, 150.9 + (i % 3) * 0.02) for i in range(25)]
        step, rows = trend.buckets(pts, span, HOUR)
        chart = trend.mermaid("x", step, rows, "%", span[1] - span[0])
        lo, hi = (float(v) for v in _axis(chart).split(" --> "))
        self.assertLess(lo, hi)
        self.assertGreater(hi, 150.0)
        # 100 안의 값은 전처럼 100 에서 끊는다.
        pts = [(span[0] + i * HOUR, 99.0 + (i % 2)) for i in range(25)]
        step, rows = trend.buckets(pts, span, HOUR)
        chart = trend.mermaid("x", step, rows, "%", span[1] - span[0])
        self.assertTrue(_axis(chart).endswith("100.0"))

    def test_overall_two_line_chart_does_the_same(self):
        from product_mcp import overall, trend
        span = (NOW - 24 * HOUR, NOW)
        cpu = [(span[0] + i * HOUR, 40.0) for i in range(25)]
        mem = [(span[0] + i * HOUR, 150.9) for i in range(25)]
        step, cpu_rows = trend.buckets(cpu, span, HOUR)
        _, mem_rows = trend.buckets(mem, span, HOUR)
        chart = overall._chart(step, cpu_rows, mem_rows, span[1] - span[0])
        lo, hi = (float(v) for v in _axis(chart).split(" --> "))
        self.assertLess(lo, hi)
        self.assertGreater(hi, 150.0)


class TestOps200Words(unittest.TestCase):
    """The 200-question operator run (2026-10-29): "며칠 버텨", "용량 예측", "리클레임"."""

    def test_the_words_reach_their_routes(self):
        from product_mcp import capacity
        svc = lab_service()
        self.assertTrue(capacity.asks_for_runway(svc, "클러스터 남은 메모리 용량으로 며칠 버텨?"))
        # A's L1 on #152: "더" between 얼마나 and 버틸 (the gateway hands this over by these very words).
        self.assertTrue(capacity.asks_for_runway(svc, "ks-mgmt-cl01 얼마나 더 버틸 수 있어?"))
        self.assertTrue(capacity.asks_for_runway(svc, "ks-mgmt-cl01 메모리 얼마나 더 버틸 수 있어?"))
        self.assertTrue(capacity.asks_datastore_runout(svc, "데이터스토어 용량 예측 보여줘"))
        self.assertEqual(svc._detect_optimization("리클레임 가능한 리소스 얼마나 돼?")[0], "reclaim")


class TestTrendChartsFitTheWebUI(unittest.TestCase):
    """159 Open WebUI(2026-11-03): CPU·메모리·디스크 추이 그래프의 가로축 이름이 잘리고 세로축 이름이 눈금 숫자와
    겹쳤다. 변화 시점 그래프와 같은 크기·눈금 수·여백(chartfit)을 쓴다.
    Trend and overall charts use the onset chart's canvas, label thinning and title padding."""

    ZERO_WIDTH = "​‌‍⁠⁡⁢⁣⁤"

    def _rows(self, n, step=2 * HOUR):
        pts = [(NOW - n * step + i * step, 40.0 + i % 3) for i in range(n + 1)]
        return trend.buckets(pts, (NOW - n * step, NOW), step)

    def _labels(self, chart):
        # x-axis "<제목>" [라벨] -- 축 제목이 붙은 뒤로는 제목 끝의 따옴표에서 쪼갠다(#229).
        # The axis title now precedes the labels, so split on the title's closing quote.
        return chart.split('" [')[1].split("]")[0].split(", ")

    def _shown(self, labels):
        return [x for x in labels if x.strip('"').strip(self.ZERO_WIDTH)]

    def test_a_trend_chart_has_the_small_canvas_and_at_most_nine_labels(self):
        for n in (8, 13, 25):
            step, rows = self._rows(n)
            chart = trend.mermaid("ks-avi-node1 CPU 사용률", step, rows, "%", n * 2 * HOUR)
            cfg = json.loads(chart.split("%%{init: ")[1].split("}%%")[0])
            self.assertEqual((cfg["xyChart"]["width"], cfg["xyChart"]["height"]), (800, 380), n)
            labels = self._labels(chart)
            self.assertEqual(len(labels), len(rows), n)               # the points stay
            self.assertEqual(len(set(labels)), len(rows), n)          # no two slots merge
            self.assertLessEqual(len(self._shown(labels)), 9, n)
            self.assertFalse(labels[-1].strip('"').strip(self.ZERO_WIDTH), n)   # the last is not cut at the edge

    def test_the_two_line_chart_does_the_same_and_keeps_both_colours(self):
        from product_mcp import overall
        step, rows = self._rows(13)
        chart = overall._chart(step, rows, rows, 13 * 2 * HOUR)
        cfg = json.loads(chart.split("%%{init: ")[1].split("}%%")[0])
        self.assertEqual(cfg["xyChart"]["width"], 800)
        self.assertEqual(cfg["themeVariables"]["xyChart"]["plotColorPalette"], "#2563eb, #dc2626")
        labels = self._labels(chart)
        self.assertLessEqual(len(self._shown(labels)), 9)
        self.assertFalse(labels[-1].strip('"').strip(self.ZERO_WIDTH))

    def test_the_lean_chart_is_shorter_and_keeps_canvas_and_colour(self):
        step, rows = self._rows(13)
        full = trend.mermaid("x", step, rows, "%", 26 * HOUR)
        lean = trend.mermaid("x", step, rows, "%", 26 * HOUR, lean=True)
        self.assertLess(len(lean), len(full))
        cfg = json.loads(lean.split("%%{init: ")[1].split("}%%")[0])
        self.assertEqual(cfg["xyChart"]["width"], 800)
        self.assertEqual(cfg["themeVariables"]["xyChart"]["plotColorPalette"], "#2563eb")

    def test_at_the_deployed_cap_the_answer_still_carries_a_chart(self):
        pts = smoke._hourly(2, lambda d: 50 + 20 * math.sin(d.hour / 24 * 6.28))
        shift = NOW - pts[-1][0]
        msvc = smoke.TestTimeOfDayFilterOnOneObject()._svc([(t + shift, x) for t, x in pts])
        msvc.config.max_response_chars = 1500
        out = asyncio.run(msvc._metric_query("esx08 지난 24시간 CPU 사용률 추이", "esx08",
                                             msvc._detect_stat_key("CPU 사용률"), None))
        self.assertLessEqual(wire_len(out), 1500)
        self.assertIn("xychart-beta", out["reply"])
        self.assertIn('"width":800', out["reply"])


class TestTheChartTitlesSurvivedTheMerge(unittest.TestCase):
    """#229(제목·축 이름)와 #232·#235(잘림 수정)가 같은 파일을 고쳤다. 병합에서 한쪽이 지워지면
    그림만 떼어 봤을 때 무엇을 언제 잰 것인지 알 수 없어진다 -- 제목이 세로 여백도 잡는다.
    #229 (titles) and #232/#235 (clipping) touched the same files; the merge must keep both."""

    def test_the_x_axis_names_the_time_and_its_rollup(self):
        self.assertEqual("시간 (KST, 2시간 평균)", trend.x_title(2 * trend.HOUR))
        self.assertEqual("날짜 (KST, 1일 평균)", trend.x_title(trend.DAY))
        self.assertEqual("시간 (KST, 15분 평균)", trend.x_title(15 * 60000))

    def test_the_y_axis_names_the_metric_and_its_unit(self):
        self.assertEqual("메모리 사용률 (%)", trend.y_title("메모리 사용률", "%"))
        self.assertEqual("%", trend.y_title("", "%"))
        self.assertEqual("value", trend.y_title("", ""))

    def test_a_trend_chart_carries_both_axis_titles(self):
        step = 6 * trend.HOUR
        pts = [(NOW - 12 * step + i * step, 40.0 + i % 3) for i in range(13)]
        _, rows = trend.buckets(pts, (NOW - 12 * step, NOW), step)
        chart = trend.mermaid("x", step, rows, "%", 12 * step, "메모리 사용률")
        self.assertIn('x-axis "시간 (KST, 6시간 평균)" [', chart)
        self.assertIn('y-axis "메모리 사용률 (%)" ', chart)

    def test_the_lean_retry_keeps_the_titles(self):
        step = 6 * trend.HOUR
        pts = [(NOW - 12 * step + i * step, 40.0 + i % 3) for i in range(13)]
        _, rows = trend.buckets(pts, (NOW - 12 * step, NOW), step)
        chart = trend.mermaid("x", step, rows, "%", 12 * step, "메모리 사용률", lean=True)
        self.assertIn('x-axis "시간 (KST, 6시간 평균)" [', chart)
        self.assertIn('y-axis "메모리 사용률 (%)" ', chart)

    def test_the_two_line_overall_chart_names_its_subject_and_period(self):
        step = trend.HOUR
        pts = [(NOW - 8 * step + i * step, 40.0 + i % 3) for i in range(9)]
        _, rows = trend.buckets(pts, (NOW - 8 * step, NOW), step)
        chart = overall._chart(step, rows, rows, 8 * step, "ks-mgmt-cl01", "10-27 ~ 11-03 KST")
        self.assertIn("ks-mgmt-cl01", chart)
        self.assertIn("10-27 ~ 11-03 KST", chart)
        self.assertIn('x-axis "시간 (KST, 1시간 평균)" [', chart)
        self.assertIn('y-axis "사용률 (%)" ', chart)


class TestAStaleTargetNameDoesNotSteerTheWholeEnvironmentQuestion(unittest.TestCase):
    """159 데모 리허설(2026-11-03): "esx09 CPU 사용률 추이 보여줘" 다음 턴의
    "전체 리소스 사용량 추이 보여줘" 가 **앞 턴과 글자까지 같은 esx09 답**을 다시 냈다.
    모델이 직전 대상을 `name` 에 끼워 넣고, 이 관문이 그 이름을 보고 밖으로 내보낸 것이다.
    문장에 없는 이름은 이 질문의 대상이 아니다.
    A stale `name` from the previous turn must not route a whole-environment question away.
    """

    class _Svc:
        def _detect_resource_kind(self, request):
            return None

        def _detect_stat_key(self, request):
            return None

    def test_a_name_the_sentence_never_said_is_ignored(self):
        svc = self._Svc()
        for stale in ("esx09", "ks-mgmt-cl01", "db-01"):
            self.assertTrue(overall.asks(svc, "전체 리소스 사용량 추이 보여줘", stale), stale)

    def test_a_name_the_sentence_did_say_still_routes_away(self):
        svc = self._Svc()
        self.assertFalse(overall.asks(svc, "esx09 CPU 사용률 추이 보여줘", "esx09"))
        self.assertFalse(overall.asks(svc, "ks-mgmt-cl01 전체 리소스 사용량 추이 보여줘", "ks-mgmt-cl01"))

    def test_no_name_at_all_is_unchanged(self):
        svc = self._Svc()
        self.assertTrue(overall.asks(svc, "전체 리소스 사용량 추이 보여줘", ""))
        self.assertFalse(overall.asks(svc, "NSX 전체 사용량 추이 보여줘", ""))


class TestTheGivenNameBranchStandsOnItsOwn(unittest.TestCase):
    """`overall.asks` 의 "문장이 그 이름을 말했는가" 가지(`given in request`)를 **그 가지만으로** 친다.

    위 시험의 이름 예(esx09 · ks-mgmt-cl01)는 숫자나 하이픈이 있어 `_NAMED` 정규식이 따로 잡는다 --
    가지를 지워도 그 시험은 그대로 통과한다(11-04 확인: 가지를 `if False` 로 바꿔도 3개 모두 OK).
    여기 이름들(prod · 운영)은 `_NAMED` 에 걸리지 않아서, 가지가 없으면 대상을 말한 문장이 환경 전체
    질문으로 넘어간다. #241 닫음 코멘트(11-04)가 남긴 "Ops `given in request` 가지 시험".
    The named-target examples above carry a digit or hyphen, so `_NAMED` rejects them anyway and the branch could
    be deleted without a failure. These names have neither, so only the branch routes them away.
    """

    class _Svc:
        def _detect_resource_kind(self, request):
            return None

        def _detect_stat_key(self, request):
            return None

    def test_a_plain_word_the_sentence_did_say_routes_away(self):
        svc = self._Svc()
        for request, name in (("prod 전체 리소스 사용량 추이 보여줘", "prod"),
                              ("PROD 전체 리소스 사용량 추이 보여줘", "prod"),     # case-insensitive
                              ("prod 전체 리소스 사용량 추이 보여줘", " prod "),   # padded by the model
                              ("운영 전체 리소스 사용량 추이 보여줘", "운영")):
            with self.subTest(request=request, name=name):
                self.assertFalse(overall.asks(svc, request, name))

    def test_the_same_plain_word_the_sentence_never_said_is_ignored(self):
        svc = self._Svc()
        for name in ("prod", "운영"):
            with self.subTest(name=name):
                self.assertTrue(overall.asks(svc, "전체 리소스 사용량 추이 보여줘", name))

    def test_a_name_that_means_the_whole_environment_is_not_a_target(self):
        # 모델이 이름 칸에 "전체" 를 채워 보내는 경우 -- 문장에 같은 말이 있어도 대상이 아니다.
        # A generic name, even one the sentence repeats, is not a target and never reaches the branch.
        svc = self._Svc()
        for request, name in (("전체 리소스 사용량 추이 보여줘", "전체"),
                              ("전체 리소스 사용량 추이 보여줘", " 전체 "),
                              ("전체 환경 리소스 사용량 추이 보여줘", "전체 환경"),
                              ("all 리소스 사용량 추이 보여줘", "ALL"),
                              ("인프라 전체 리소스 사용량 추이 보여줘", "인프라 전체")):
            with self.subTest(request=request, name=name):
                self.assertTrue(overall.asks(svc, request, name))


class TestTheChartCaption(unittest.TestCase):
    """그래프 바로 아래 한 줄(읽는 법): 가로·세로가 무엇이고 점 하나가 무엇인지. 숫자는 싣지 않는다 --
    그림에서 값을 읽어 적으면 모델이 틀린 숫자를 쓴다(#153).
    One line under each Ops line chart saying how to read it; never a number read off the picture."""

    def _reply(self, cap):
        pts = smoke._hourly(2, lambda d: 50 + 20 * math.sin(d.hour / 24 * 6.28))
        shift = NOW - pts[-1][0]
        svc = smoke.TestTimeOfDayFilterOnOneObject()._svc([(t + shift, x) for t, x in pts])
        svc.config.max_response_chars = cap
        out = asyncio.run(svc._metric_query("esx08 지난 24시간 CPU 사용률 추이", "esx08",
                                            svc._detect_stat_key("CPU 사용률"), None))
        return out, out["reply"]

    def test_the_caption_says_the_axes_and_what_a_point_is(self):
        text = trend.caption(2 * trend.HOUR, "CPU 사용률", "%")
        self.assertIn("가로는 시간(KST)", text)
        self.assertIn("한 점은 2시간 평균", text)
        self.assertIn("세로는 CPU 사용률 (%)", text)
        self.assertIn("날짜(KST)", trend.caption(trend.DAY, "메모리 사용률", "%"))
        self.assertIn("값(%)", trend.caption(trend.DAY, "", "%"))        # no metric name: not a bare "%"

    def test_the_caption_carries_no_number_but_the_step(self):
        import re
        text = trend.caption(2 * trend.HOUR, "CPU 사용률", "%")
        self.assertEqual(["2"], re.findall(r"\d+", text))

    def test_the_chart_is_followed_by_its_caption(self):
        out, reply = self._reply(2800)
        self.assertRegex(reply, r"```\n※ 읽는 법: 가로는 시간\(KST\), 한 점은 ")
        self.assertLess(reply.index("읽는 법: "), len(reply))

    def test_at_the_deployed_cap_the_caption_is_kept_with_the_chart(self):
        out, reply = self._reply(1500)
        self.assertLessEqual(wire_len(out), 1500)
        self.assertIn("xychart-beta", reply)
        self.assertIn("읽는 법: ", reply)

    def test_the_by_interval_table_comes_below_the_chart_and_its_caption(self):
        """구간별 표는 그래프(와 읽는 법) 밑 -- 한 대상 추이도 환경 전체 추이(overall._one)와 같은 순서."""
        out, reply = self._reply(2800)
        self.assertIn("구간별(by interval):", reply)
        self.assertLess(reply.index("흐름(trend)"), reply.index("```mermaid"))
        self.assertLess(reply.index("읽는 법: "), reply.index("구간별(by interval):"))
        self.assertLess(reply.index("```mermaid"), reply.index("구간별(by interval):"))
        self.assertLessEqual(wire_len(out), 2800)
        # 1,500 상한: 표가 못 들어가면 표만 빠진다 -- 그래프와 읽는 법은 남는다(순서는 그대로)
        out, reply = self._reply(1500)
        self.assertLessEqual(wire_len(out), 1500)
        self.assertIn("읽는 법: ", reply)
        if "구간별(by interval" in reply:
            self.assertLess(reply.index("읽는 법: "), reply.index("구간별(by interval"))

    def test_two_lines_say_it_once_and_leave_the_colours_to_the_title(self):
        step, rows = trend.buckets([(NOW - i * HOUR, 40.0 + i % 3) for i in range(9)], (NOW - 8 * HOUR, NOW), HOUR)
        text = overall._caption(step, rows, rows)
        self.assertEqual(text, "※ 읽는 법: 가로는 시간(KST), 한 점은 1시간 평균, 세로는 사용률 (%)입니다.")
        self.assertNotIn("빨강", text)           # 색은 제목의 CPU(파랑) · 메모리(빨강) 이 말한다


class TestTheChartHasABlankLineAboveAndBelow(unittest.TestCase):
    """그래프 위·아래에 보이는 빈 줄 한 줄씩 -- 위 아래 답변과 구분되게(dev-A, 2026-11-04).
    마크다운은 빈 줄을 여럿 두어도 하나로 접으니, 줄은 `&nbsp;` 만 있는 문단이다. 읽는 법 줄은 그대로다.
    11-04 (dev-A): 159 의 화면이 그 글자를 그대로 찍어 SPACER 는 비어 있다 -- 이 시험은 SPACER 가 있든 없든 맞는다(없으면 평범한 빈 줄)."""

    S = trend.SPACER
    GAP = (trend.SPACER + "\n\n") if trend.SPACER else ""          # the spacer paragraph and its blank line, or nothing

    def _reply(self, cap):
        return TestTheChartCaption()._reply(cap)

    def test_one_object_trend_has_a_spacer_above_and_below_when_a_table_follows(self):
        out, reply = self._reply(2800)
        self.assertIn("구간별(by interval):", reply)
        self.assertRegex(reply, r"\n\n" + self.GAP + r"```mermaid\n")
        self.assertRegex(reply, r"입니다\.\n\n" + self.GAP + r"구간별\(by interval")
        self.assertLessEqual(wire_len(out), 2800)

    def test_the_caption_stays_right_under_the_chart_and_unchanged(self):
        out, reply = self._reply(2800)
        self.assertRegex(reply, r"```\n※ 읽는 법: 가로는 시간\(KST\), 한 점은 ")
        self.assertNotIn("**※", reply)

    def test_no_spacer_is_left_dangling_at_the_end(self):
        for cap in (1500, 2800):
            out, reply = self._reply(cap)
            self.assertFalse(bool(self.S) and reply.rstrip().endswith(self.S), cap)
            self.assertLessEqual(wire_len(out), cap)
            self.assertIn("xychart-beta", reply)
            self.assertIn("읽는 법: ", reply)


class TestTheChartTextSizes(unittest.TestCase):
    """가로·세로 눈금과 축 이름은 모두 13, 제목은 16, 제목은 겹낫표로 감싼다(dev-A, 2026-11-03).
    Every axis label and title is 13, the title 16 and wrapped in corner brackets; the onset chart keeps its old sizes."""

    def test_every_axis_text_is_one_size_and_the_title_smaller(self):
        from product_mcp import chartfit
        import json
        line = chartfit.chart_init("#2563eb")
        cfg = json.loads(line[len("%%{init: "):-len("}%%\n")])["xyChart"]
        self.assertEqual(16, cfg["titleFontSize"])
        for axis in ("xAxis", "yAxis"):
            self.assertEqual(13, cfg[axis]["labelFontSize"])
            self.assertEqual(13, cfg[axis]["titleFontSize"])

    def test_the_trimmed_line_keeps_the_axis_title_and_title_sizes(self):
        from product_mcp import chartfit
        lean = chartfit.lean_init("```mermaid\n" + chartfit.chart_init("#2563eb") + "xychart-beta\n```")
        self.assertIn('"titleFontSize":16', lean)
        self.assertIn('"xAxis":{"titleFontSize":13}', lean)

    def test_an_init_line_without_xychart_comes_back_unchanged(self):
        """lean_init 은 상한을 넘었을 때만 불린다 -- 이상한 init 줄에 예외 대신 body 를 그대로 돌려준다(#238 리뷰)."""
        from product_mcp import chartfit
        body = ('```mermaid\n%%{init: {"themeVariables":{"xyChart":{"plotColorPalette":"#2563eb"}}}}%%\nxychart-beta\n```')
        self.assertEqual(chartfit.lean_init(body), body)

    def test_the_onset_chart_keeps_its_old_sizes(self):
        from product_mcp import chartfit
        self.assertNotIn("titleFontSize\":16", chartfit.chart_init("#2563eb", uniform=False))

    def test_the_line_chart_titles_are_wrapped_in_corner_brackets(self):
        chart = trend.mermaid("esx09 CPU 사용률", 2 * trend.HOUR,
                              [{"start": NOW - i * 2 * trend.HOUR, "avg": 40.0 + i, "min": 39.0, "max": 45.0}
                               for i in range(8, -1, -1)], "%", 18 * trend.HOUR)
        self.assertIn('title "『 esx09 CPU 사용률', chart)
        self.assertRegex(chart, r' 』"\n')

    def test_the_caption_is_plain_text_the_webui_prints_html_tags_as_they_are(self):
        # 159 (2026-11-03): <p align="center"><small>…</small></p> showed up as literal text under the chart.
        text = trend.caption(2 * trend.HOUR, "CPU 사용률", "%")
        self.assertNotIn("<", text)
        self.assertTrue(text.startswith("※ 읽는 법: "))

    def test_the_caption_is_one_plain_line_led_by_the_mark(self):
        # 159 (2026-11-04): HTML printed as text, invisible padding was dropped by the model and a one-cell table came out
        # as a bold left-aligned header -- so one plain line, led by ※.
        text = trend.caption(2 * trend.HOUR, "CPU 사용률", "%")
        self.assertTrue(text.startswith("※ 읽는 법: "))
        self.assertNotIn("\n", text)
        self.assertNotIn("|", text)
        self.assertNotIn("\u200b", text)
        self.assertNotIn("\u2003", text)


class TestFutureHorizonRunway905(unittest.TestCase):
    """#905: "다음 달 용량 예측" 은 no_match, "다음 분기까지 얼마나 버틸 수 있어?" 는 "'분기' 부분을 … 바꿔" 거절이었다.
    #905: the forecast sentences were no_match / refused as an unread period; they get the runway with the horizon compared."""

    def ask(self, q):
        return asyncio.run(lab_service().query(q))

    def test_the_two_reported_sentences_get_the_runway_and_the_horizon_verdict(self):
        for q, word in (("다음 달 용량 예측", "'다음 달'"), ("다음 분기까지 얼마나 버틸 수 있어?", "'다음 분기'")):
            out = self.ask(q)
            first = out["reply"].splitlines()[0]
            self.assertIn("13일 후", first, q)
            self.assertIn(f"물은 {word}", first, q)
            self.assertIn("그 전에 부족", first, q)

    def test_neighbour_forms_take_the_same_route(self):
        for q in ("용량 예측", "3개월 뒤 용량 예측", "앞으로 60일 안에 메모리 모자라?", "내년에 메모리 모자라?",
                  "next quarter capacity forecast", "다음주에 꽉 차?"):
            self.assertIn("13일 후", self.ask(q).get("reply", ""), q)

    def test_a_horizon_longer_than_nothing_but_shorter_than_the_runway_says_it_holds(self):
        out = self.ask("앞으로 3일 안에 용량 예측")
        self.assertIn("그때까지 버팀", out["reply"].splitlines()[0])

    def test_no_resource_asked_judges_the_shortest_resource(self):
        # B's P2 on #926 (158 + fixture): CPU 3 days, memory 30 -- "다음 주까지 버틸 수 있어?" said "메모리 그때까지 버팀".
        # B 의 #926 P2: 자원을 말하지 않으면 가장 짧은 자원으로 판정한다.
        keep = dict(LabClient.LATEST["OnlineCapacityAnalytics|cpu|demand|timeRemaining"]), \
            dict(LabClient.LATEST["OnlineCapacityAnalytics|mem|demand|timeRemaining"])
        LabClient.LATEST["OnlineCapacityAnalytics|cpu|demand|timeRemaining"]["c1"] = 3.0
        LabClient.LATEST["OnlineCapacityAnalytics|mem|demand|timeRemaining"]["c1"] = 30.0
        try:
            for q in ("다음 주까지 버틸 수 있어?", "다음주에 꽉 차?"):
                first = self.ask(q)["reply"].splitlines()[0]
                self.assertIn("가장 짧은 자원 그 전에 부족", first, q)
            first = self.ask("다음 주까지 메모리 버틸 수 있어?")["reply"].splitlines()[0]
            self.assertIn("그때까지 버팀", first)                     # the resource asked is the one judged
        finally:
            LabClient.LATEST["OnlineCapacityAnalytics|cpu|demand|timeRemaining"] = keep[0]
            LabClient.LATEST["OnlineCapacityAnalytics|mem|demand|timeRemaining"] = keep[1]

    def with_days(self, **days):
        """c1's remaining days per resource for one test; None removes the value."""
        keys = {"cpu": "OnlineCapacityAnalytics|cpu|demand|timeRemaining", "mem": "OnlineCapacityAnalytics|mem|demand|timeRemaining",
                "disk": "OnlineCapacityAnalytics|diskspace|demand|timeRemaining"}
        keep = {k: dict(LabClient.LATEST.get(k, {})) for k in keys.values()}
        for name, d in days.items():
            LabClient.LATEST.setdefault(keys[name], {})
            if d is None:
                LabClient.LATEST[keys[name]].pop("c1", None)
            else:
                LabClient.LATEST[keys[name]]["c1"] = d

        def restore():
            for k, v in keep.items():
                LabClient.LATEST[k] = v
        self.addCleanup(restore)

    def first(self, q):
        return self.ask(q)["reply"].splitlines()[0]

    def test_the_first_sentence_names_the_shortest_resource_and_its_days(self):
        # R926r6 P2-1: "메모리 30일 후 부족 … 가장 짧은 자원 그 전에 부족" had neither CPU nor 3 days on the line.
        self.with_days(cpu=3.0, mem=30.0)
        first = self.first("다음 주까지 버틸 수 있어?")
        self.assertIn("ks-mgmt-cl01 CPU는 3일 후", first)
        self.assertNotIn("메모리", first.split("기준(Basis)")[0])
        self.assertIn("가장 짧은 자원 그 전에 부족 ks-mgmt-cl01", first)
        # No time asked: the first sentence is main's.
        self.assertIn("메모리(Memory)는 30일 후", self.first("클러스터 언제 꽉 차?"))

    def test_two_resources_named_are_judged_by_the_shorter(self):
        # R926r6 P2-2: "CPU랑 메모리" judged memory only, whichever came first in the sentence.
        self.with_days(cpu=3.0, mem=30.0)
        for q in ("다음 주까지 CPU랑 메모리 버틸 수 있어?", "다음 주까지 메모리랑 CPU 버틸 수 있어?"):
            first = self.first(q)
            self.assertIn("CPU는 3일 후", first, q)
            self.assertIn("메모리·CPU 중 가장 짧은 자원 그 전에 부족", first, q)
        # One resource named: that one, by its own name (mutant M8).
        self.assertIn("메모리(Memory) 그때까지 버팀", self.first("다음 주까지 메모리 버틸 수 있어?"))
        self.assertIn("CPU 그 전에 부족", self.first("다음 주까지 CPU 버틸 수 있어?"))

    def test_the_disk_and_an_unread_first_resource_count(self):
        # Mutant M6: the disk is one of the resources; R926r6 P3-1: no memory value left the verdict out.
        self.with_days(cpu=95.0, mem=30.0, disk=2.0)
        self.assertIn("디스크(Disk)는 2일 후", self.first("다음 주까지 버틸 수 있어?"))
        self.with_days(cpu=3.0, mem=None, disk=None)
        first = self.first("다음 주까지 버틸 수 있어?")
        self.assertIn("CPU는 3일 후", first)
        self.assertIn("그 전에 부족 ks-mgmt-cl01", first)
        self.with_days(cpu=None, mem=None, disk=None)
        self.assertIn("용량 예측값 0개", self.first("다음 주까지 버틸 수 있어?"))     # nothing read: never "버팀" (M7)

    def clusters(self, **days_by_name):
        """Clusters named so with (mem, cpu, disk) days for one test (None = no value); restores the fixture."""
        keys = ("OnlineCapacityAnalytics|mem|demand|timeRemaining", "OnlineCapacityAnalytics|cpu|demand|timeRemaining",
                "OnlineCapacityAnalytics|diskspace|demand|timeRemaining")
        keep_kinds = LabClient.KINDS["ClusterComputeResource"]
        keep = {k: dict(LabClient.LATEST.get(k, {})) for k in keys}
        LabClient.KINDS["ClusterComputeResource"] = [res(f"x{i}", n.replace("_", "-"), "ClusterComputeResource")
                                                     for i, n in enumerate(days_by_name)]
        for i, days in enumerate(days_by_name.values()):
            for k, d in zip(keys, days):
                LabClient.LATEST.setdefault(k, {})
                if d is not None:
                    LabClient.LATEST[k][f"x{i}"] = d

        def restore():
            LabClient.KINDS["ClusterComputeResource"] = keep_kinds
            for k, v in keep.items():
                LabClient.LATEST[k] = v
        self.addCleanup(restore)

    def test_a_word_in_the_clusters_name_is_no_resource_asked(self):
        # #940 r1 P2-1: "storage" in the name asked of the disk too -- 2 days of disk answered a CPU question "부족".
        self.clusters(ks_storage_cl01=(30.0, 30.0, 2.0))
        first = self.first("ks-storage-cl01 다음 주까지 CPU 버틸 수 있어?")
        self.assertIn("ks-storage-cl01 CPU는 30일 후", first)
        self.assertIn("CPU 그때까지 버팀", first)
        self.assertNotIn("디스크", first.split("기준(Basis)")[0])
        # No resource asked: the shortest still is the disk.
        self.assertIn("디스크(Disk)는 2일 후", self.first("ks-storage-cl01 다음 주까지 버틸 수 있어?"))

    def test_a_part_of_the_name_said_is_no_resource_either(self):
        # #940 r2 P2-1: "storage 클러스터", "ks-storage" pick the cluster by a part of its name; the part stayed in the sentence.
        self.clusters(ks_storage_cl01=(30.0, 30.0, 2.0))
        for q in ("storage 클러스터 다음 주까지 CPU 버틸 수 있어?", "storage-cl01 다음 주까지 CPU 버틸 수 있어?",
                  "ks-storage 다음 주까지 CPU 버틸 수 있어?", "KS-STORAGE-CL01 클러스터 다음 주까지 CPU 버틸 수 있어?"):
            first = self.first(q)
            self.assertIn("CPU 그때까지 버팀", first, q)
        # The resource word itself, beside the name, still is asked.
        self.assertIn("디스크(Disk)는 2일 후", self.first("ks-storage-cl01 storage 다음 주까지 버틸 수 있어?"))

    def test_a_full_stop_after_the_name_ends_it(self):
        # #940 r3 P2-1.
        self.clusters(ks_storage_cl01=(30.0, 30.0, 2.0))
        for q in ("CPU 다음 주까지 버틸 수 있는지 알려줘 ks-storage-cl01.", "다음 주까지 CPU 버틸 수 있어? 대상은 ks-storage-cl01.",
                  "ks-storage-cl01. 다음 주까지 CPU 버틸 수 있어?"):
            self.assertIn("CPU 그때까지 버팀", self.first(q), q)

    def test_a_part_of_the_name_with_a_full_stop_or_an_fqdn_cluster_is_no_resource(self):
        # #956 O-57 (#945 리뷰): 줄인 이름 바로 뒤 마침표("ks-storage.")와 FQDN 꼴 클러스터 이름에서는 pick_clusters 의 asked 가
        # 비어 이름 토막("storage")이 남아 디스크까지 물은 것으로 읽혔다. / A shortened name with a full stop, and a cluster
        # named like an FQDN, left `asked` empty and the name's "storage" asked of the disk.
        self.clusters(ks_storage_cl01=(30.0, 30.0, 2.0))
        for q in ("ks-storage. 다음 주까지 CPU 버틸 수 있어?", "다음 주까지 CPU 버틸 수 있어? ks-storage.",
                  "ks-storage, 다음 주까지 CPU 버틸 수 있어?", "ks-storage- 다음 주까지 CPU 버틸 수 있어?"):
            self.assertIn("CPU 그때까지 버팀", self.first(q), q)
        self.clusters(**{"ks-storage-cl01.corp.local": (30.0, 30.0, 2.0)})
        for q in ("ks-storage-cl01.corp.local 다음 주까지 CPU 버틸 수 있어?", "ks-storage-cl01 다음 주까지 CPU 버틸 수 있어?",
                  "ks-storage 다음 주까지 CPU 버틸 수 있어?"):
            self.assertIn("CPU 그때까지 버팀", self.first(q), q)
        # The resource word said apart from the name still is asked.
        self.assertIn("디스크(Disk)는 2일 후", self.first("ks-storage-cl01 storage 다음 주까지 버틸 수 있어?"))

    def test_a_bare_resource_word_is_kept_even_when_a_cluster_name_starts_with_it(self):
        # R994 P1: a cluster named with a resource word at its head erased that word from every sentence -- named, beside
        # the name, or no name at all (picked is every cluster then). (mem, cpu, disk) days: 40, 30, 2.
        self.clusters(cpu_pool_01=(40.0, 30.0, 2.0))
        self.assertIn("CPU 그때까지 버팀", self.first("다음 주까지 CPU 버틸 수 있어?"))
        self.assertIn("CPU 그때까지 버팀", self.first("cpu-pool-01 cpu 다음 주까지 버틸 수 있어?"))
        self.clusters(ram_cl01=(40.0, 30.0, 2.0))
        self.assertIn("메모리(Memory) 그때까지 버팀", self.first("ram-cl01 ram 다음 주까지 버틸 수 있어?"))
        self.clusters(storage_cl01=(40.0, 2.0, 30.0))
        self.assertIn("디스크(Disk) 그때까지 버팀", self.first("storage-cl01 storage 다음 주까지 버틸 수 있어?"))

    def test_the_resource_word_beside_the_name_is_asked(self):
        # #940 r3 P3-d: memory is the shortest here, so only a disk that was asked can lead the line.
        self.clusters(ks_storage_cl01=(3.0, 30.0, 40.0))
        first = self.first("ks-storage-cl01 storage 다음 주까지 버틸 수 있어?")
        self.assertIn("디스크(Disk)는 40일 후", first)
        self.assertIn("디스크(Disk) 그때까지 버팀", first)

    def test_a_short_name_does_not_eat_a_resource_word(self):
        # #940 r2 P3-1: names are taken out at word boundaries -- "c" broke "cpu", "ORA" broke "storage".
        self.clusters(c=(100.0, 100.0, None), ORA=(100.0, 100.0, None), ks_mgmt_cl01=(3.0, 30.0, 2.0))
        first = self.first("ks-mgmt-cl01 CPU 다음 주까지 버틸 수 있어?")
        self.assertIn("ks-mgmt-cl01 CPU는 30일 후", first)
        self.assertIn("디스크(Disk)는 2일 후", self.first("ks-mgmt-cl01 storage 다음 주까지 버틸 수 있어?"))

    def test_ram_in_a_name_is_not_the_memory(self):
        self.clusters(ks_program_cl01=(30.0, 3.0, None))
        first = self.first("ks-program-cl01 다음 주까지 CPU 버틸 수 있어?")
        self.assertIn("CPU는 3일 후", first)
        self.assertIn("CPU 그 전에 부족 ks-program-cl01", first)

    def test_a_cluster_with_no_value_among_others_is_not_judged(self):
        # Mutant M7 (#940 r1 P3-1): a cluster with no value read as 0 days was "이미 부족".
        self.clusters(ks_a_cl01=(30.0, 3.0, None), ks_b_cl02=(None, None, None), ks_c_cl03=(200.0, 100.0, None))
        first = self.first("다음 주까지 버틸 수 있어?")
        self.assertIn("그 전에 부족 ks-a-cl01", first)
        self.assertIn("(값 없는 클러스터 1개는 판정 안 함)", first)
        self.assertNotIn("이미 부족", first)

    def test_a_tie_names_the_first_resource_in_the_tables_order(self):
        # #940 r1 P3-2: the same day for two resources -- the table's first (memory), as on main.
        self.clusters(ks_a_cl01=(3.0, 3.0, None))
        self.assertIn("ks-a-cl01 메모리(Memory)는 3일 후", self.first("다음 주까지 버틸 수 있어?"))

    def test_a_future_period_outside_a_forecast_is_still_refused(self):
        # 기록·지표 문장의 아직 오지 않은 때는 그대로 거절(기본 기간으로 바꾸지 않음, 규칙 1).
        # A future period in a record or metric sentence is still refused, not swapped for a default window (rule 1).
        for q in ("다음 분기 알림 보여줘", "다음 분기 CPU 사용률"):
            self.assertEqual(self.ask(q).get("error"), "no_match", q)

    def test_glued_words_and_past_lengths_are_not_horizons(self):
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 5)
        for q in ("다음 주요 클러스터 언제 꽉 차?", "다음 해결 방법", "지난 30일 이내 부족", "최근 7일 안에 소진",
                  "2일 전부터 부족해", "다음 달력"):
            self.assertIsNone(capacity.horizon(q, today), q)
        self.assertEqual(capacity.horizon("다음 분기까지", today)[1], dt.date(2027, 3, 31))
        self.assertEqual(capacity.horizon("다음 주에", today)[1], dt.date(2026, 12, 13))
        self.assertEqual(capacity.horizon("다음 달", dt.date(2026, 1, 31))[1], dt.date(2026, 2, 28))

    def test_bare_forecast_words_outside_capacity_stay_where_they_were(self):
        svc = lab_service()
        for q in ("장애 예측", "GPU 가용 용량 예측해줘", "데이터스토어 용량 예측", "vSAN 용량 예측"):
            self.assertFalse(svc._asks_for_runway(q), q)


class TestReview926Round1(unittest.TestCase):
    """R926 round 1: a date is no length, the verdict is one short clause, the forecast words stay out of the gateway's
    list and away from other subjects, the part of a period is read, refusals stay main's."""

    def ask(self, q, svc=None):
        return asyncio.run((svc or lab_service()).query(q))

    def test_a_date_is_the_end_not_a_length(self):
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 5)
        self.assertEqual(capacity.horizon("3월 31일 안에 CPU 부족해?", today)[1], dt.date(2027, 3, 31))
        self.assertEqual(capacity.horizon("12월 31일 이내 버틸 수 있어?", today)[1], dt.date(2026, 12, 31))
        self.assertEqual(capacity.horizon("12월 말까지", today)[1], dt.date(2026, 12, 31))
        self.assertIsNone(capacity.horizon("12월 1일까지", today))
        # CPU 95 days: March 31 is past it, so short before then (main said nothing; round 1 said "버팀").
        # On the real clock this turned false on 2026-12-27, when March 31 came within the 95 days.
        smoke.set_clock_kst(self, "2026-12-05T14:00")
        first = self.ask("3월 31일 안에 CPU 버틸 수 있어?")["reply"].splitlines()[0]
        self.assertIn("그 전에 부족", first)

    def test_the_part_of_a_period_is_read(self):
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 5)
        for q, end in (("내년 상반기까지", dt.date(2027, 6, 30)), ("다음 달 초", dt.date(2027, 1, 10)),
                       ("다음 달 말까지", dt.date(2027, 1, 31)), ("다음 분기 중반", dt.date(2027, 2, 28)),
                       ("다음 주말", dt.date(2026, 12, 13))):
            self.assertEqual(capacity.horizon(q, today)[1], end, q)

    def test_past_a_year_only_holding_is_not_judged(self):
        # A shortage before a far time is still sure (R926r2 P2-a); only "holds" against a value of a year or more is not.
        first = self.ask("2년 뒤에도 메모리 버틸 수 있어?")["reply"].splitlines()[0]
        self.assertIn("그 전에 부족", first)
        first = self.ask("내년까지 메모리 버틸 수 있어?")["reply"].splitlines()[0]
        self.assertIn("그 전에 부족", first)
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 5)
        far = ("내년", dt.date(2027, 12, 31))
        line = capacity.horizon_verdict(far, today, [("a", 400), ("b", 30), ("c", 500)], "CPU")
        self.assertIn("그 전에 부족 b", line)
        self.assertIn("1년 이상 남아 판정 안 함 2개", line)
        self.assertNotIn("버팀", line)
        # Exactly a year: a value of 400 days does hold.
        line = capacity.horizon_verdict(("1년 뒤", today + dt.timedelta(days=365)), today, [("a", 400)], "CPU")
        self.assertIn("1년 이상 남아 판정 안 함", line)
        line = capacity.horizon_verdict(("다음 분기", dt.date(2027, 3, 31)), today, [("a", 400)], "CPU")
        self.assertIn("그때까지 버팀", line)

    def test_the_verdict_names_at_most_two_and_counts_the_rest(self):
        from product_mcp import capacity
        import datetime as dt
        today = dt.date(2026, 12, 5)
        items = [(f"ks-wld-prod-cluster-0{i}", d) for i, d in enumerate((5, 10, 20, 0, 400, None))]
        line = capacity.horizon_verdict(("다음 분기", dt.date(2027, 3, 31)), today, items, "메모리")
        self.assertIn("이미 부족 ks-wld-prod-cluster-03", line)
        self.assertIn("그 전에 부족 ks-wld-prod-cluster-00, ks-wld-prod-cluster-01 외 1개", line)
        self.assertIn("그때까지 버팀 1개", line)
        self.assertIn("값 없는 클러스터 1개", line)
        self.assertLess(len(line), 200)

    def test_forecast_words_are_not_the_gateways_and_not_other_subjects(self):
        from product_mcp import capacity
        self.assertNotIn("용량 예측", capacity.RUNWAY_WORDS)
        svc = lab_service()
        for q in ("VKS 용량 예측", "Supervisor 용량 예측", "네임스페이스 용량 예측", "vCenter 용량 예측", "NSX 용량 예측",
                  "용량 예측 알림 보여줘", "용량 예측 정확도 설명해줘", "용량 예측 기능 설정 어떻게 해?", "용량 예측 리포트"):
            self.assertFalse(svc._asks_for_runway(q), q)
        for q in ("다음 달 용량 예측", "클러스터 용량 예측", "ks-mgmt-cl01 용량 예측 보여줘", "show capacity forecast"):
            self.assertTrue(svc._asks_for_runway(q), q)

    def test_a_future_period_outside_a_forecast_keeps_mains_refusal(self):
        for q in ("다음 분기 알림 보여줘", "다음 분기 CPU 사용률"):
            out = self.ask(q)
            self.assertEqual(out.get("error"), "no_match", q)
            self.assertIn("was not understood", str(out.get("detail")), q)
            self.assertIn("'분기' 부분을", str(out.get("suggested_reply") or out.get("detail")), q)


class TestReview926Round2(unittest.TestCase):
    """R926 round 2: past words with a bare length, numbered parts of next year, the urgent named first, host wording,
    the boundary day, a date gone by a few days."""

    def test_a_bare_length_without_a_forward_word_is_no_horizon(self):
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 5)
        for q in ("과거30일 이내 부족해?", "저번30일 이내 부족해?", "직전 30일 이내 언제 부족했어?", "요 30일 이내 부족해?",
                  "30일 이내 부족해?"):
            self.assertIsNone(capacity.horizon(q, today), q)
        self.assertEqual(capacity.horizon("앞으로 30일 이내 부족해?", today)[1], dt.date(2027, 1, 4))
        self.assertEqual(capacity.horizon("3개월 후에 부족해?", today)[1], dt.date(2027, 3, 5))

    def test_numbered_parts_of_next_year(self):
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 5)
        self.assertEqual(capacity.horizon("내년 1분기까지 버틸 수 있어?", today)[1], dt.date(2027, 3, 31))
        self.assertEqual(capacity.horizon("내년 3월까지 메모리 버틸 수 있어?", today)[1], dt.date(2027, 3, 31))
        self.assertEqual(capacity.horizon("내년 10월까지", today)[1], dt.date(2027, 10, 31))
        self.assertEqual(capacity.horizon("다음 주 초", today)[1], dt.date(2026, 12, 9))
        self.assertEqual(capacity.horizon("다음 주 중반", today)[1], dt.date(2026, 12, 10))

    def test_a_date_gone_by_a_few_days_is_not_guessed(self):
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 5)
        self.assertIsNone(capacity.horizon("11월 30일까지", today))
        self.assertIsNone(capacity.horizon("2026년 11월 30일까지", today))
        self.assertEqual(capacity.horizon("1월 15일까지", today)[1], dt.date(2027, 1, 15))

    def test_the_urgent_are_named_and_many_are_counted(self):
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 5)
        hz = ("다음 분기", dt.date(2027, 3, 31))
        line = capacity.horizon_verdict(hz, today, [("c-01", 90), ("c-02", 40), ("c-11", 10)], "메모리")
        self.assertIn("그 전에 부족 c-11, c-02 외 1개", line)
        many = [(f"c-{i:02d}", 10 + i) for i in range(12)]
        line = capacity.horizon_verdict(hz, today, many, "메모리")
        self.assertIn("그 전에 부족 12개", line)
        self.assertNotIn("c-00", line)

    def test_the_boundary_day_is_short_and_hosts_are_called_hosts(self):
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 5)
        hz = ("다음 주", dt.date(2026, 12, 13))
        self.assertIn("그 전에 부족", capacity.horizon_verdict(hz, today, [("a", 8)], "CPU"))
        self.assertIn("그때까지 버팀", capacity.horizon_verdict(hz, today, [("a", 9)], "CPU"))
        line = capacity.horizon_verdict(hz, today, [("esx01", 30), ("esx02", 40)], "가장 짧은 자원", noun="호스트")
        self.assertIn("호스트 2개 모두 그때까지 버팀", line)
        self.assertNotIn("클러스터", line)


class TestReview926Round3(unittest.TestCase):
    """R926 round 3: Operations' "1년 이상" value (366) is never short; "내년 12월 31일까지" is next year's."""

    def test_a_year_or_more_value_is_never_short(self):
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 5)
        far = ("내년", dt.date(2027, 12, 31))
        line = capacity.horizon_verdict(far, today, [("a", 366), ("b", 380)], "메모리")
        self.assertNotIn("부족", line)
        self.assertIn("1년 이상 남아 판정 안 함 2개", line)
        line = capacity.horizon_verdict(("다음 분기", dt.date(2027, 3, 31)), today, [("a", 366)], "메모리")
        self.assertIn("그때까지 버팀", line)

    def test_next_years_dates(self):
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 5)
        self.assertEqual(capacity.horizon("내년 12월 31일까지 CPU 버틸 수 있어?", today)[1], dt.date(2027, 12, 31))
        self.assertEqual(capacity.horizon("내년 12월 말까지", today)[1], dt.date(2027, 12, 31))
        self.assertEqual(capacity.horizon("내년 3월 31일까지", dt.date(2026, 3, 1))[1], dt.date(2027, 3, 31))
        self.assertIsNone(capacity.horizon("2026년 3월 31일까지", today))


class TestReview926Round4(unittest.TestCase):
    """R926 round 4: "내년도/내년에/2027년도/next year + date", the 365 boundary, every next-year prefix."""

    def test_next_year_said_before_the_date_in_any_shape(self):
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 5)
        for q in ("내년도 12월 31일까지 CPU 버틸 수 있어?", "2027년도 12월 말까지", "내년에 12월 말까지", "명년도 12월 31일까지",
                  "내년 기준 12월 말까지", "next year 12월 31일까지", "명년 12월 31일까지", "다음 해 12월 31일까지",
                  "오는 해 12월 말까지"):
            self.assertEqual(capacity.horizon(q, today)[1], dt.date(2027, 12, 31), q)
        june = dt.date(2026, 6, 15)
        self.assertEqual(capacity.horizon("내년도 9월 30일까지", june)[1], dt.date(2027, 9, 30))
        self.assertEqual(capacity.horizon("올해 12월 말까지", today)[1], dt.date(2026, 12, 31))

    def test_the_365_boundary(self):
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 5)
        far = ("내년", dt.date(2027, 12, 31))
        self.assertIn("1년 이상 남아 판정 안 함", capacity.horizon_verdict(far, today, [("a", 365)], "CPU"))
        self.assertIn("그 전에 부족", capacity.horizon_verdict(far, today, [("a", 364)], "CPU"))


class TestReview926Round5(unittest.TestCase):
    """R926 round 5: a year word must be bound to the date, two-digit years, a leap day, "다음 달 15일", the 1-year line."""

    def test_next_year_counts_only_bound_to_the_date(self):
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 6)
        for q in ("내년 증설 예정인데 12월 말까지 CPU 버틸 수 있어?", "내년 말고 올해 12월 31일까지 CPU 버틸 수 있어?",
                  "다음 해결 방안 나오기 전에 12월 말까지", "다음 해외 이전 전에 12월 말까지", "내년도 예산 반영 전, 12월 31일까지",
                  "ks-mgmt-cl01 내년 교체 대상인데 12월 31일까지", "12월 31일까지, 내년 증설 전"):
            self.assertEqual(capacity.horizon(q, today)[1], dt.date(2026, 12, 31), q)
        self.assertEqual(capacity.horizon("내년 증설 전에 9월 말까지", dt.date(2027, 6, 15))[1], dt.date(2027, 9, 30))
        self.assertEqual(capacity.horizon("내년 거 12월 말까지", today)[1], dt.date(2027, 12, 31))
        said, end = capacity.horizon("NEXT YEAR 12월 31일까지", today)
        self.assertEqual(end, dt.date(2027, 12, 31))
        self.assertEqual(capacity.horizon("내년 12월 31일까지 버텨?", today)[0], "내년 12월 31일까지")

    def test_two_digit_year_and_a_year_said_are_kept(self):
        import datetime as dt
        from product_mcp import capacity
        today = dt.date(2026, 12, 6)
        self.assertEqual(capacity.horizon("27년 12월 말까지 CPU 버틸 수 있어?", today)[1], dt.date(2027, 12, 31))
        self.assertEqual(capacity.horizon("'27년 12월 31일까지", today)[1], dt.date(2027, 12, 31))
        self.assertIsNone(capacity.horizon("올해 3월 31일까지 CPU 버틸 수 있었어?", today))
        self.assertIsNone(capacity.horizon("작년 12월 31일까지", today))

    def test_a_leap_day_into_a_common_year_is_none_not_an_error(self):
        import datetime as dt
        from product_mcp import capacity
        self.assertIsNone(capacity.horizon("2월 29일까지 버틸 수 있어?", dt.date(2028, 4, 10)))
        self.assertEqual(capacity.horizon("2월 29일까지", dt.date(2028, 2, 1))[1], dt.date(2028, 2, 29))

    def test_a_day_of_next_month(self):
        import datetime as dt
        from product_mcp import capacity
        self.assertEqual(capacity.horizon("다음 달 15일까지 버텨?", dt.date(2026, 12, 6)),
                         ("다음 달 15일", dt.date(2027, 1, 15)))

    def test_the_first_sentence_says_a_year_or_more_for_operations_far_value(self):
        key = "OnlineCapacityAnalytics|mem|demand|timeRemaining"
        old = LabClient.LATEST[key]["c1"]
        LabClient.LATEST[key]["c1"] = 366.0
        try:
            first = asyncio.run(lab_service().query("다음 분기까지 메모리 버틸 수 있어?"))["reply"].splitlines()[0]
        finally:
            LabClient.LATEST[key]["c1"] = old
        self.assertIn("1년 이상", first)
        self.assertNotIn("366일 후", first)

