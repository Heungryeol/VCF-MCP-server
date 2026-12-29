"""slowdown.py -- "db-01 어제 15시부터 느려졌어" (이슈 #98 1단계, 2026-10-27).

랩 모양의 대역: 이름으로 VM 하나, stats/query 는 키마다 1시간 롤업 시계열. 디스크 읽기 지연만 T 부터 14배.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import slowchart, slowdown                 # noqa: E402
from product_mcp.config import Config                       # noqa: E402
from product_mcp.spec_index import ApiIndex                 # noqa: E402
from product_mcp.tools import ToolService, wire_len         # noqa: E402

KST = dt.timezone(dt.timedelta(hours=9))
HOUR = 3600000
SPEC_PATH = os.path.join(os.path.dirname(__file__), "..", "specs", "vcf-ops.json")
NOW = int(dt.datetime(2026, 10, 27, 13, 0, tzinfo=KST).timestamp() * 1000)
ONSET = int(dt.datetime(2026, 10, 26, 15, 0, tzinfo=KST).timestamp() * 1000)


def workday_peak(d):
    return 60.0 + (d.hour % 3) if (d.weekday() < 5 and 9 <= d.hour < 18) else 10.0 + (d.hour % 2)


READ_LATENCY = "virtualDisk|totalReadLatency_average"
DROP_RX = "net|droppedRx_summation"
EIGHT_DAYS_AGO = NOW - 8 * 86400000 + 2 * HOUR              # "8일 전 15시쯤": the onset-search scenarios


class LabClient:
    """VM db-01 하나. 키마다 1시간 평균; 디스크 읽기 지연은 `onset` 부터 14배, IOPS 는 없음(읽지 못함).
    `extra` 는 이 인스턴스에만 더하는 키(예: 3일 전부터 네트워크 드롭) -- 클래스 KEYS 는 그대로(HeatClient 가 상속)."""
    KEYS = {"cpu|readyPct": lambda d, t: 1.0 + (d.hour % 2) * 0.1,
            "cpu|usage_average": lambda d, t: workday_peak(d),
            "mem|usage_average": lambda d, t: 40.0,
            READ_LATENCY: None,                                  # set per instance from `onset` in __init__
            "virtualDisk|totalWriteLatency_average": lambda d, t: 4.0,
            "net|received_average": lambda d, t: workday_peak(d) * 10,
            "net|transmitted_average": lambda d, t: workday_peak(d) * 4}

    STAMP = 0                                                    # added to a bucket's start in its timestamp

    def __init__(self, onset=ONSET, extra=None):
        self.calls = []
        self.bodies = []
        self.onset = onset
        self.keys = dict(self.KEYS, **(extra or {}))
        if READ_LATENCY in self.keys:
            self.keys[READ_LATENCY] = lambda d, t: (3.0 + (d.hour % 2)) * (14 if t >= self.onset else 1)

    async def send(self, prepared):
        url = str(prepared.url)
        self.calls.append((prepared.method, url))
        if prepared.method == "GET":
            names = (prepared.query or {}).get("name") or []
            if "db-01" in names:
                return 200, {"resourceList": [{"identifier": "v1", "resourceKey": {
                    "name": "db-01", "resourceKindKey": "VirtualMachine", "adapterKindKey": "VMWARE"}}]}, {}
            return 200, {"resourceList": []}, {}
        body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else prepared.body
        begin, end, q = body["begin"], body["end"], body.get("intervalQuantifier", 1)
        step = q * 60000 if body.get("intervalType") == "MINUTES" else q * HOUR
        self.bodies.append(body)
        stats = []
        for key in body["statKey"]:
            fn = self.keys.get(key)
            if fn is None:
                continue
            ts, xs = [], []
            t = begin - begin % step
            while t < end:
                d = dt.datetime.fromtimestamp(t / 1000, KST)
                ts.append(t + self.STAMP)
                xs.append(fn(d, t))
                t += step
            stats.append({"statKey": {"key": key}, "timestamps": ts, "data": xs})
        return 200, {"values": [{"resourceId": "v1", "stat-list": {"stat": stats}}]}, {}

    async def health(self):
        return {"reachable": True}


def lab_service(client=None):
    index = ApiIndex()
    with open(SPEC_PATH, encoding="utf-8") as fh:
        index.add_spec(json.load(fh), "vcf-ops")
    config = Config(api_host="product", api_user="u", api_password="p", max_response_chars=2_800)
    return ToolService(config, index, client or LabClient())


def drop_from(t_ms):
    """3일 전부터 네트워크 수신 드롭 같은 "둘째 변화점" 키. / A second change point: rx drops from t_ms on."""
    return {DROP_RX: lambda d, t: 0.0 if t < t_ms else 50.0}


def lab(onset=ONSET, extra=None, cap=None):
    """한 줄 픽스처: 랩 대역의 ToolService. / The lab service in one line (onset, extra keys, cap)."""
    svc = lab_service(LabClient(onset, extra))
    if cap:
        svc.config.max_response_chars = cap
    return svc


def pending() -> bool:
    with mock.patch("product_mcp.slowchart.time.time", return_value=NOW / 1000.0):
        return slowchart.asks_next("다음 변화점 보여줘")


def run(coro):
    with mock.patch("product_mcp.slowdown.time.time", return_value=NOW / 1000.0), \
            mock.patch("product_mcp.slowchart.time.time", return_value=NOW / 1000.0):
        return asyncio.run(coro)


class TestRouting(unittest.TestCase):
    def test_slow_sentences_with_a_target_are_taken_rankings_are_not(self):
        self.assertTrue(slowdown.asks("db-01 어제 15시부터 느려졌어"))
        self.assertTrue(slowdown.asks("어제 15시부터 느려", name="db-01"))
        self.assertTrue(slowdown.asks("db-01 언제부터 느려졌는지 모르겠어"))
        self.assertTrue(slowdown.asks("db-01 어제 15시 이후로 달라진 지표"))
        self.assertFalse(slowdown.asks("느린 VM top 5"))
        self.assertFalse(slowdown.asks("가장 느린 데이터스토어"))
        self.assertFalse(slowdown.asks("데이터스토어 지연 10ms 초과"))
        self.assertFalse(slowdown.asks("달라진 지표"))            # 대상 없음

    def test_without_an_onset_it_asks_back_and_calls_nothing(self):
        svc = lab_service()
        out = run(svc.query("db-01 느려졌어"))
        self.assertEqual(out["error"], "onset_unknown")
        self.assertIn("언제부터", out["suggested_reply"])
        self.assertIn("db-01 언제부터 느려졌는지 모르겠어", out["next"])
        self.assertEqual(svc.client.calls, [])

    def test_n_hours_ago_is_an_onset(self):
        svc = lab_service()
        self.assertEqual(slowdown.onset_ms(svc, "db-01 2시간 전부터 느려", NOW), NOW - 2 * HOUR)
        self.assertEqual(slowdown.onset_ms(svc, "db-01 어제 15시부터 느려", NOW), ONSET)
        self.assertIsNone(slowdown.onset_ms(svc, "db-01 느려", NOW))


class TestCompareAroundT(unittest.TestCase):
    def test_the_changed_metric_leads_with_baseline_after_and_ratio(self):
        svc = lab_service()
        out = run(svc.query("db-01 어제 15시부터 느려졌어"))
        self.assertTrue(out["ok"], out)
        reply = out["reply"]
        self.assertIn("10-26 15:00 KST 전후 비교", reply)
        self.assertIn("달라진 지표(changed): 디스크 읽기 지연", reply)
        self.assertIn("14배", reply)
        self.assertIn("휴일 처리: 토·일", reply)
        # 주간 주기가 있는 CPU 는 같은 시간대와 비교해 평소 범위다
        self.assertIn("| CPU 사용률 |", reply)
        self.assertRegex(reply, r"CPU 사용률 \|[^\n]*평소 범위")
        # 표에서 달라진 지표가 첫 행
        rows = [ln for ln in reply.split("\n") if ln.startswith("| ") and "지표(Metric)" not in ln]
        self.assertIn("디스크 읽기 지연", rows[0])
        self.assertEqual(out["data"]["changed"], ["디스크 읽기 지연"])
        # 없는 키는 읽지 못함
        self.assertIn("읽지 못함(not read): ", reply)
        self.assertIn("디스크 읽기 IOPS", reply)
        self.assertIn("db-01 느려진 원인 분석", out["next"])
        # 호출: getResources + stats/query(1시간 롤업) + T ±2시간 15분 롤업(그래프, slowchart.py)
        self.assertEqual([m for m, _ in svc.client.calls], ["GET", "POST", "POST"])
        body_call = svc.client.calls[1][1]
        self.assertIn("stats/query", body_call)
        self.assertEqual(svc.client.bodies[1]["intervalType"], "MINUTES")

    def test_nothing_changed_says_so_and_points_at_the_guest(self):
        svc = lab(onset=NOW + 10 * HOUR)                     # 아직 안 느려짐
        out = run(svc.query("db-01 어제 15시부터 느려졌어"))
        self.assertIn("평소 범위를 벗어난 것 없음", out["reply"])
        self.assertEqual(out["data"]["changed"], [])

    def test_an_unknown_name_is_not_found(self):
        svc = lab_service()
        out = run(svc.query("db-99 어제 15시부터 느려졌어"))
        self.assertEqual(out["error"], "not_found")


class TestTheChartSaysWhereItsTCameFrom(unittest.TestCase):
    """데모 리허설 2026-11-03(#226): "ks-ops 어제 15시부터 느려졌어" 가 "T 이후 평소 범위를 벗어난 것
    없음"(T=11-02 15:00)으로 끝난 뒤, 맨 "변화 시점 그래프 보여줘" 가 10-13 09:59 그래프를 그렸다.
    3주 전인데 바뀌었다는 말이 없어, 바로 앞 답의 시점으로 읽힌다.

    문장이 시점을 말했는지는 주장하지 않는다. `onset_ms` 는 "부터·이후·이래·부로" 가 붙은 시점만 읽어서
    "어제 15시 변화 시점 그래프" 를 못 읽는데, 그것을 "문장에 시점이 없어" 라고 말하면 분명히 15시를
    말한 운영자에게 거짓이 된다(QA, 2026-11-03)."""

    WINDOW = "지난 30일"

    def test_a_found_t_says_it_was_searched_for(self):
        from product_mcp.slowdown import searched_note
        said = searched_note(self.WINDOW, found=True)
        self.assertIn(self.WINDOW, said)
        self.assertIn("문장이 가리킨 시점이 아닐 수 있습니다", said)

    def test_it_never_claims_the_sentence_gave_no_time(self):
        """"어제 15시" 를 적은 운영자에게 "문장에 시점이 없어" 라고 말하면 거짓이다."""
        from product_mcp.slowdown import searched_note
        for said in (searched_note(self.WINDOW, found=True), searched_note(self.WINDOW, found=False)):
            self.assertNotIn("시점이 없어", said)

    def test_nothing_found_does_not_say_it_found_a_t(self):
        """없는데 "찾은 변화 시점입니다" 라고 하면 한 줄 안에서 모순이 된다(QA O4)."""
        from product_mcp.slowdown import searched_note
        said = searched_note(self.WINDOW, found=False)
        self.assertIn("평소 범위를 벗어난 지표가 없었습니다", said)
        self.assertNotIn("찾은 것", said)

    def test_the_bare_chart_chip_says_so_end_to_end(self):
        svc = lab(EIGHT_DAYS_AGO)
        out = run(svc.query("db-01 변화 시점 그래프 보여줘"))
        self.assertIn("문장이 가리킨 시점이 아닐 수 있습니다", out["reply"])

    def test_with_nothing_to_draw_the_two_halves_agree_end_to_end(self):
        """찾았다고 말한 뒤 없다고 말하면 한 줄 안에서 모순이다(QA O4)."""
        reply = run(lab_service().query("db-01 변화 시점 그래프 보여줘"))["reply"]
        self.assertIn("평소 범위를 벗어난 지표가 없었습니다", reply)
        self.assertIn("그릴 변화점이 없습니다", reply)
        self.assertNotIn("찾은 것", reply)

    def test_a_time_without_a_particle_is_not_called_absent_end_to_end(self):
        """"어제 15시 변화 시점 그래프 보여줘" -- 조사가 없어 시점이 읽히지 않지만, 운영자는 말했다."""
        svc = lab(onset=NOW + 10 * HOUR)
        reply = run(svc.query("db-01 어제 15시 변화 시점 그래프 보여줘"))["reply"]
        self.assertNotIn("시점이 없어", reply)

    def test_a_sentence_with_a_time_still_compares_around_it(self):
        """시점을 준 문장은 전후 비교 경로 그대로 -- 이 변경이 그 길을 건드리지 않는다."""
        svc = lab_service()
        out = run(svc.query("db-01 어제 15시부터 변화 시점 그래프 보여줘"))
        self.assertIn("전후 비교", out["reply"])
        self.assertNotIn("문장이 가리킨 시점이 아닐 수 있습니다", out["reply"])


class TestACompanionLineNeverHidesTheLead(unittest.TestCase):
    """데모 리허설 2026-11-03(#225): "CPU ready 0.06 % → 0.14 % (2.3배)" 라고 적어 놓은 그래프의 축이
    0 ~ 47.7 로 잡혀 주인공 선이 바닥에 깔려 보이지 않았다. CPU ready 와 CPU 사용률은 둘 다 "%" 라
    같은 그림에 들어갔지만 자릿수가 다르다 -- 같은 단위가 같은 눈금은 아니다."""

    def test_a_companion_an_order_of_magnitude_larger_is_dropped(self):
        from product_mcp.slowchart import _to_scale
        lines = [("CPU ready", [(1, 0.06), (2, 0.07), (3, 0.14)]),
                 ("CPU co-stop", [(1, 0.0), (2, 0.0), (3, 0.0)]),
                 ("CPU 사용률", [(1, 40.67), (2, 41.0), (3, 43.3)])]
        kept, dropped = _to_scale(lines, "CPU ready")
        self.assertEqual([lb for lb, _ in kept], ["CPU ready", "CPU co-stop"])
        self.assertEqual(dropped, ["CPU 사용률"])

    def test_the_lead_is_found_by_name_not_by_position(self):
        """호스트 묶음에서는 주인공이 첫 선이 아니다. 첫 선을 주인공으로 가정했더니 호스트 질문에서
        아무 선도 빠지지 않아 #225 가 그대로 남아 있었다(QA, 2026-11-03)."""
        from product_mcp.slowchart import _to_scale
        lines = [("CPU 사용률", [(1, 40.67), (2, 43.3)]),          # 주인공이 아닌 선이 먼저 와도
                 ("CPU ready", [(1, 0.06), (2, 0.14)])]
        kept, dropped = _to_scale(lines, "CPU ready")
        self.assertEqual([lb for lb, _ in kept], ["CPU ready"])    # 주인공은 남고
        self.assertEqual(dropped, ["CPU 사용률"])                   # 가리던 선이 빠진다

    def test_the_host_group_puts_its_lead_first(self):
        """`groups_for` 가 주인공을 맨 앞에 놓고 그 라벨을 들고 있어야 `_to_scale` 이 찾을 수 있다.
        HOST_KEYS 는 cpu|usage_average 가 cpu|readyPct 보다 앞이라 이 정렬이 없으면 틀린다."""
        from product_mcp.slowchart import groups_for
        from product_mcp.slowdown import HOST_KEYS, VM_KEYS
        for keys in (HOST_KEYS, VM_KEYS):
            group = groups_for("cpu|readyPct", keys)[0]
            self.assertEqual(group[0][0], "cpu|readyPct")
            self.assertEqual(group.lead, "CPU ready")

    def test_a_chart_with_no_lead_in_it_drops_nothing(self):
        """네트워크 드롭이 끌고 온 처리량 그림(rx/tx)에는 주인공이 없다. 거기서 큰 선을 빼면
        "트래픽이 늘었나" 를 보려고 넣은 그림에서 바로 그 답을 지운다."""
        from product_mcp.slowchart import _to_scale
        kept, dropped = _to_scale([("rx", [(1, 2.0), (2, 2.1)]), ("tx", [(1, 300.0), (2, 310.0)])])
        self.assertEqual([lb for lb, _ in kept], ["rx", "tx"])
        self.assertEqual(dropped, [])

    def test_lines_of_a_like_size_stay_together(self):
        """rx 12 KBps 와 tx 19 KBps 는 같은 그림에 있어야 한다 -- 그게 이 그림의 쓸모다."""
        from product_mcp.slowchart import _to_scale
        kept, dropped = _to_scale([("rx", [(1, 12.1), (2, 12.8)]), ("tx", [(1, 19.1), (2, 19.4)])], "rx")
        self.assertEqual([lb for lb, _ in kept], ["rx", "tx"])
        self.assertEqual(dropped, [])

    def test_a_small_companion_under_a_large_lead_is_kept(self):
        """주인공이 큰 쪽이면 작은 선은 주인공을 가리지 않는다 -- 뺄 이유가 없다."""
        from product_mcp.slowchart import _to_scale
        kept, dropped = _to_scale([("CPU 사용률", [(1, 40.0), (2, 43.0)]),
                                   ("CPU ready", [(1, 0.06), (2, 0.14)])], "CPU 사용률")
        self.assertEqual(len(kept), 2)
        self.assertEqual(dropped, [])

    def test_a_lead_at_zero_drops_nothing(self):
        """견줄 기준이 0 이면 비율로 판단할 수 없다."""
        from product_mcp.slowchart import _to_scale
        kept, dropped = _to_scale([("co-stop", [(1, 0.0), (2, 0.0)]),
                                   ("사용률", [(1, 40.0), (2, 43.0)])], "co-stop")
        self.assertEqual(len(kept), 2)
        self.assertEqual(dropped, [])

    def test_the_left_out_line_carries_where_it_was(self):
        """이름만 알리면 "그 지표는 안 변했나?" 로 읽혀 한 번 더 묻게 된다(QA O5)."""
        import asyncio

        from product_mcp import slowchart, slowdown
        group = slowchart.groups_for("cpu|readyPct", slowdown.HOST_KEYS)[0]
        # The host table's CPU key is Capacity Usage since #992.
        series = {"cpu|readyPct": [(1, 0.06), (2, 0.07), (3, 0.14)],
                  "cpu|capacity_usagepct_average": [(1, 40.67), (2, 41.0), (3, 43.3)]}

        async def fake(_svc, _id, _group, _begin, _end, _hours, minutes=0):
            return series

        kept = slowdown._series
        slowdown._series = fake
        try:
            _lines, dropped = asyncio.run(
                slowchart._span_lines(None, {"id": "x", "name": "esx09"}, group, 0, 9))
        finally:
            slowdown._series = kept
        self.assertEqual(len(dropped), 1)
        self.assertIn("CPU 사용률", dropped[0])
        # 소수 한 자리. 159 에서 "40.406~43.3191 %" 가 나갔다(2026-11-03).
        self.assertIn("40.7~43.3 %", dropped[0])

    def test_the_glossary_shrinks_before_it_disappears(self):
        """배포 기본값(1500)에서는 용어 블록 전체가 안 들어간다. 한 번에 버리면 운영자가 달라고 한
        지표 뜻까지 사라진다 -- "읽는 법" 한 줄을 먼저 뗀다(QA 2026-11-03, F12)."""
        from product_mcp.slowchart import READING_MARK, _reading_steps
        whole = READING_MARK + "가로는 시간(KST), …입니다.\n· CPU ready = …\n· CPU co-stop = …"
        steps = _reading_steps(whole.partition(READING_MARK)[2])
        self.assertEqual(len(steps), 3)
        self.assertIn("읽는 법", steps[0])
        self.assertNotIn("읽는 법", steps[1])
        self.assertIn("· CPU ready", steps[1])
        self.assertEqual(steps[2], "")

    def test_at_the_deployed_cap_the_chart_still_carries_the_terms(self):
        """1500 에서 그래프는 칩으로 넘어가 붙고, 그 답에 지표 뜻이 남아야 한다."""
        from product_mcp.tools import wire_len
        out = run(lab(cap=1_500).query("db-01 어제 15시부터 느려졌어"))
        chip = next(c for c in out["next"] if "그래프" in c)
        chart = run(lab(cap=1_500).query(chip))
        self.assertIn("```mermaid", chart["reply"])
        self.assertTrue([ln for ln in chart["reply"].split("\n") if ln.startswith("· ")])
        self.assertLessEqual(wire_len(chart), 1_500)

    def test_the_chart_says_which_line_it_left_out(self):
        """말없이 빼면 "그 지표는 안 변했나?" 로 읽힌다."""
        from product_mcp.slowchart import _render
        text = _render({"name": "ks-ops"}, [("cpu|ready", "CPU ready", "%", True)],
                       [("CPU ready", [(1, 0.06), (2, 0.07), (3, 0.14)])],
                       tail="변화 시점 11-02 15:00 전후 2시간", label_fmt="%H:%M", dropped=["CPU 사용률"])
        self.assertIn("함께 그리지 않음", text)
        self.assertIn("CPU 사용률", text)
        self.assertNotIn("함께 그리지 않음",
                         _render({"name": "ks-ops"}, [("cpu|ready", "CPU ready", "%", True)],
                                 [("CPU ready", [(1, 0.06), (2, 0.07), (3, 0.14)])],
                                 tail="t", label_fmt="%H:%M", dropped=[]))


class TestWindowCharts(unittest.TestCase):
    """T ±2시간 그래프(slowchart.py, 2026-10-30): 달라진 지표 계열의 15분 선 그래프, 여럿이면 "다음 변화점 보여줘"."""

    def test_the_changed_metric_gets_a_two_hour_chart_under_the_table(self):
        svc = lab_service()
        out = run(svc.query("db-01 어제 15시부터 느려졌어"))
        reply = out["reply"]
        self.assertIn("```mermaid", reply)
        self.assertIn("xychart-beta", reply)
        # 159 (10-30 15:46): the model dropped a chart placed after the table; it now follows the first line.
        self.assertTrue(reply.startswith("```mermaid"), reply[:60])              # 10-30 16:11: opening block survives
        self.assertTrue(out["note"].startswith("`reply` holds a ```mermaid block"))
        self.assertIn("디스크 읽기 지연(파랑)", reply)
        self.assertIn("변화 시점 10-26 15:00 전후 2시간", reply)
        self.assertIn('"13:00"', reply)
        self.assertIn('"16:30"', reply)                       # 대역은 end 를 뺀다; 맨 끝 칸(16:45)은 숨긴다(thin_labels)
        # 같은 계열·같은 단위(쓰기 지연 ms)가 두 번째 선
        self.assertIn("디스크 쓰기 지연(빨강)", reply)
        self.assertEqual(reply.count("  line ["), 2)
        body = svc.client.bodies[1]
        self.assertEqual((body["intervalType"], body["intervalQuantifier"]), ("MINUTES", 15))
        self.assertEqual(body["end"] - body["begin"], 4 * HOUR)
        self.assertNotIn("다음 변화점 보여줘", out["next"])      # 변화점 하나

    def test_a_network_drop_lead_draws_rx_tx_first(self):
        keys = slowdown.VM_KEYS
        groups = slowchart.groups_for("net|droppedRx_summation", keys)
        self.assertEqual([k for k, *_ in groups[0]], ["net|received_average", "net|transmitted_average"])
        self.assertEqual([k for k, *_ in groups[1]], ["net|droppedRx_summation", "net|droppedTx_summation"])
        # 주인공이 맨 앞이다(#225 QA, 2026-11-03). 전에는 keys 정의 순서였고, 그래서 호스트 묶음에서
        # `_to_scale` 이 주인공을 못 찾아 아무 선도 빼지 않았다.
        self.assertEqual([k for k, *_ in slowchart.groups_for("cpu|usage_average", keys)[0]],
                         ["cpu|usage_average", "cpu|readyPct", "cpu|costopPct"])

    def test_several_change_points_draw_the_earliest_and_page_the_rest(self):
        # 네트워크 드롭도 3일 전부터: 변화점 둘, 그래프는 이른 것(디스크)부터
        svc = lab(EIGHT_DAYS_AGO, drop_from(NOW - 3 * 86400000))
        out = run(svc.query("db-01 언제부터 느려졌는지 모르겠어"))
        self.assertIn("디스크 읽기 지연(파랑)", out["reply"])
        self.assertIn("변화 시점 그래프 2개 더 있음", out["reply"])
        self.assertIn("다음 변화점 보여줘", out["next"])
        self.assertTrue(pending())
        nxt = run(svc.query("다음 변화점 보여줘"))
        self.assertIn("변화 시점 2/3", nxt["reply"])
        # The server's before → after for that change point sits in the head (159 10-30/31: the model read two
        # chart points as "85.19% -> 85.10%" when the head had no numbers).
        self.assertRegex(nxt["reply"], r"변화\(change\): 네트워크 수신 드롭\S* [0-9.]+ ?개 → [0-9.]+ ?개 \(전 0, 배수 없음\)")
        self.assertIn("네트워크 수신(rx)(파랑)·네트워크 송신(tx)(빨강)", nxt["reply"])      # 드롭 변화점은 rx/tx 그림이 먼저
        self.assertEqual(nxt["reply"].count("  line ["), 2)
        self.assertIn("같은 시점의 다른 지표 그래프 1개 더 있음", nxt["reply"])        # 드롭 그림은 같은 T (QA F5)
        self.assertIn("다음 그래프 보여줘", nxt["next"])
        last = run(svc.query("다음 그래프 보여줘", name="db-01"))                        # 모델이 name 을 채워도 (QA F3)
        self.assertIn("변화 시점 3/3", last["reply"])
        self.assertIn("네트워크 수신 드롭(파랑)", last["reply"])
        self.assertNotIn("더 있음", last["reply"])
        self.assertTrue(pending())                              # 다 보였어도 15분은 "더 없음" 으로 답한다
        done = run(svc.query("다음 변화점 보여줘"))
        self.assertIn("3개뿐이고 모두 보여 드렸습니다", done["reply"])

    def test_a_flat_two_hour_window_is_redrawn_as_a_day_around_t(self):
        # 159 10-31 02:15: "CPU 5.67 -> 40.54 % (7.2배)" over a 37~38 % flat line -- the jump lay outside T ±2h.
        # The operator says 15:00; the latency really stepped at 05:00 that day, so ±2h is flat and ±24h shows it.
        class FlatAfter(LabClient):                       # a level step; the write-latency sibling wobbles a little
            def __init__(self):
                super().__init__(onset=ONSET - 10 * HOUR)
                self.keys[READ_LATENCY] = lambda d, t: 49.0 if t >= self.onset else 3.5
                # 0.4-0.6 on a 49 ms axis is invisible, and must not keep the ±2h window (QA F4 on #159).
                self.keys["virtualDisk|totalWriteLatency_average"] = lambda d, t: 0.4 + (d.hour % 2) * 0.2
        svc = lab_service(FlatAfter())
        out = run(svc.query("db-01 어제 15시부터 느려졌어"))
        self.assertIn("변화 시점 10-26 15:00 전후 24시간", out["reply"])
        self.assertNotIn("전후 2시간", out["reply"])
        self.assertIn('"25일15시"', out["reply"])                   # day-hour labels over the day before
        # The usual case stays ±2h at 15 minutes.
        self.assertIn("전후 2시간", run(lab().query("db-01 어제 15시부터 느려졌어"))["reply"])

    def test_over_the_cap_the_chart_becomes_a_chip_that_answers_chart_only(self):
        svc = lab(cap=1_500)
        out = run(svc.query("db-01 어제 15시부터 느려졌어"))
        self.assertNotIn("```mermaid", out["reply"])
        chip = "db-01 10월 26일 15시부터 변화 시점 그래프 보여줘"
        self.assertIn(chip, out["next"])
        self.assertTrue(slowdown.asks(chip))
        chart = run(svc.query(chip))
        self.assertIn("변화 시점 10-26 15:00 전후 2시간", chart["reply"])
        self.assertIn("```mermaid", chart["reply"])
        self.assertNotIn("| 지표(Metric) |", chart["reply"])
        self.assertLessEqual(wire_len(chart), 1_500)

    def test_whatever_the_cap_the_whole_answer_stays_under_it_by_wire_len(self):
        # QA F4: `len(reply)` undercounted the indented JSON (notes, chips, escaped quotes).
        svc = lab(EIGHT_DAYS_AGO, drop_from(NOW - 3 * 86400000))
        for cap in range(1500, 2900, 100):          # 1,500 is the 159 lab; below it the table itself overflows (pre-existing)
            svc.config.max_response_chars = cap
            with self.subTest(cap=cap):
                for q in ("db-01 어제 15시부터 느려졌어", "db-01 언제부터 느려졌는지 모르겠어",
                          "db-01 10월 26일 15시부터 변화 시점 그래프 보여줘", "다음 변화점 보여줘"):
                    out = run(svc.query(q))
                    self.assertLessEqual(wire_len(out), cap, (q, out["reply"][:80]))

    def test_other_sentences_are_not_stolen_while_a_chart_is_pending(self):
        # QA F1/F2: a bare "T" matched the end of "alert"; "더 보여줘" matched inside any sentence.
        self.assertFalse(slowchart.asks_chart_only("db-01 alert 그래프 보여줘"))
        self.assertFalse(slowchart.asks_chart_only("db-01 CPU usage percent 그래프"))
        self.assertTrue(slowchart.asks_chart_only("db-01 T 전후 차트"))
        svc = lab(EIGHT_DAYS_AGO, drop_from(NOW - 3 * 86400000))
        run(svc.query("db-01 언제부터 느려졌는지 모르겠어"))
        with mock.patch("product_mcp.slowchart.time.time", return_value=NOW / 1000.0):
            self.assertFalse(slowchart.asks_next("esx08 알림 더 보여줘"))
            self.assertFalse(slowchart.asks_next("db-01 로그 더 보여줘"))
            self.assertTrue(slowchart.asks_next("변화 시점 더 보여줘"))
            self.assertTrue(slowchart.asks_next("다음 것 보여줘"))
            # 159 (10-30 15:14): the model prepends the pending target and ops_get_metric appends its metric word.
            self.assertTrue(slowchart.asks_next("db-01 다음 변화점 보여줘"))
            self.assertTrue(slowchart.asks_next("db-01의 다음 그래프 보여줘"))
            self.assertTrue(slowchart.asks_next("db-01 CPU 사용률 다음 변화점 보여줘"))   # the model's rewrite (16:11)
            self.assertFalse(slowchart.asks_next("db-02 CPU 사용률 추이"))

    def test_another_question_sets_the_points_aside_and_the_explicit_phrase_brings_them_back(self):
        # 159 (10-30 21:17): the model turned one "다음 변화점 보여줘" into "ks-ops의 다음 성능 변화 시점을 찾아줘"
        # (a metric question, no_match), which wiped the memory; the next "(다음 변화점 보여줘)" got an empty
        # stats table. The bare "더 보여줘" after another question is that question's list, not the chart.
        svc = lab(EIGHT_DAYS_AGO, drop_from(NOW - 3 * 86400000))
        run(svc.query("db-01 언제부터 느려졌는지 모르겠어"))
        run(svc.query("알림 보여줘"))                                # 다른 질문
        with mock.patch("product_mcp.slowchart.time.time", return_value=NOW / 1000.0):
            self.assertFalse(slowchart.asks_next("더 보여줘"))
            self.assertFalse(slowchart.asks_next("나머지 보여줘"))
        self.assertTrue(pending())                                  # the explicit phrase restores it
        nxt = run(svc.query("db-01의 다음 성능 변화 시점을 찾아줘"))     # the model's paraphrase, name=db-01
        self.assertIn("변화 시점 2/3", nxt["reply"])
        run(svc.query("알림 보여줘"))
        nxt = run(svc.query("db-01 지난 3개월 성능 변화점(다음 변화점 보여줘)", name="db-01"))
        self.assertIn("변화 시점 3/3", nxt["reply"])
        # A new slowdown answer replaces both the memory and what was set aside.
        run(svc.query("db-01 언제부터 느려졌는지 모르겠어"))
        self.assertIn("변화 시점 2/3", run(svc.query("다음 변화점 보여줘"))["reply"])
        # QA A-2: only the change-point words bring it back, and not with another object's name in the sentence.
        run(svc.query("알림 보여줘"))
        with mock.patch("product_mcp.slowchart.time.time", return_value=NOW / 1000.0):
            self.assertFalse(slowchart.asks_next("다음 그래프 설명해줘"))
            self.assertFalse(slowchart.asks_next("esx08 CPU 다음 그래프 말고 메모리 추이"))
            self.assertFalse(slowchart.asks_next("db-02 다음 변화점 보여줘"))
            self.assertTrue(slowchart.asks_next("db-01 다음 변화점 보여줘"))
        # QA A-1: another target's analysis, even one that finds nothing, drops the set-aside points.
        run(svc.query("알림 보여줘"))
        flat = lab(extra=None)
        run(flat.query("db-02 언제부터 느려졌는지 모르겠어"))
        with mock.patch("product_mcp.slowchart.time.time", return_value=NOW / 1000.0):
            self.assertFalse(slowchart.asks_next("더 보여줘"))
        # QA A-4: with no memory at all the explicit phrase still answers "nothing to draw", not a stats table.
        self.assertIn("이어서 그릴 변화 시점이 없습니다", run(svc.query("다음 변화점 보여줘"))["reply"])
        # Past the TTL nothing comes back either.
        run(svc.query("db-01 언제부터 느려졌는지 모르겠어"))
        with mock.patch("product_mcp.slowchart.time.time", return_value=NOW / 1000.0 + slowchart.TTL + 1):
            slowchart.clear()
            self.assertTrue(slowchart.asks_next("다음 변화점 보여줘"))
            self.assertIn("이어서 그릴 변화 시점이 없습니다",
                          asyncio.run(slowchart.next_point(svc, "다음 변화점 보여줘", None))["reply"])


class TestSuspectedLayer(unittest.TestCase):
    """suspect.py (2026-10-30): a hunch names a layer; that layer's findings first, a 7-day chart when it has none."""

    def test_the_routing_words(self):
        from product_mcp import suspect
        for q in ("db-01 에 문제가 있는 것 같아", "db-01 이상한 것 같은데", "db-01 네트워크 문제로 인해 느려진 거 같아"):
            self.assertTrue(slowdown.asks(q), q)
        self.assertEqual(suspect.layer_of("db-01 네트워크 문제로 인해 느려진 거 같아"), "net")
        self.assertEqual(suspect.layer_of("데이터스토어 레이턴시가 느려져서 db-01 에 영향 간 거 같아"), "disk")
        self.assertEqual(suspect.layer_of("db-01 CPU 때문에 느린 것 같아"), "cpu")
        self.assertIsNone(suspect.layer_of("db-01 언제부터 느려졌는지 모르겠어"))
        self.assertFalse(slowdown.asks("느린 VM top 5"))

    def test_the_hunch_does_not_move_the_estimated_onset(self):
        # QA F2: with the network changing later than the disk, "네트워크 때문" must not make T the network's.
        svc = lab(EIGHT_DAYS_AGO, {"net|received_average": lambda d, t: workday_peak(d) * (60 if t >= NOW - 4 * 86400000 else 10)})
        out = run(svc.query("db-01 네트워크 문제로 인해 느려진 거 같아"))
        self.assertLessEqual(abs(out["data"]["t"] - EIGHT_DAYS_AGO), HOUR)        # the earliest change, the disk's
        self.assertIn("10-19 15:00 KST 무렵부터 달라진 것으로 보입니다. 디스크 읽기 지연", out["reply"])
        # 2026-11-03 (159): "T 추정", "평소+2σ" 를 운영자가 읽지 못했다 -- 기호 없이 말한다.
        # Operators could not read "T" or "+2σ": the reply says it in words.
        self.assertNotIn("T 추정", out["reply"])
        self.assertNotIn("2σ", out["reply"])
        self.assertIn("평균+표준편차×2", out["reply"])
        self.assertIn("의심한 네트워크 층(suspected layer): 변화 있음 — 네트워크 수신(rx)", out["reply"])
        self.assertIn("네트워크 수신(rx)(파랑)", out["reply"])                     # but the layer's chart comes first

    def test_names_and_other_sources_are_not_read_as_layers_or_hunches(self):
        from product_mcp import suspect
        for q in ("tx-01 이 느려진 것 같아", "nic-test-01 느려", "swap-01 느린 것 같아", "db-01 already 느려진 것 같아"):
            self.assertIsNone(suspect.layer_of(q), q)                                # QA F6
        for q in ("db-01 알림 때문에 그런 것 같아", "db-01 로그에 문제가 있는 것 같아", "db-01 이상 알림 보여줘",
                  "esx11 에 문제가 있어?", "db-01 인증서 문제 있는 것 같아"):
            self.assertFalse(suspect.asks_trouble(q), q)                             # QA F1

    def test_a_hunch_without_an_onset_searches_instead_of_asking_back(self):
        svc = lab(EIGHT_DAYS_AGO)                                # disk read latency jumps 8 days ago
        out = run(svc.query("db-01 에 문제가 있는 것 같아"))
        self.assertIn("변화 시점 탐색", out["reply"])
        self.assertNotIn("언제부터 느려졌나요", out["reply"])
        self.assertEqual(svc.client.calls[0][0], "GET")                  # it did call the API

    def test_the_suspected_layer_with_a_change_comes_first(self):
        svc = lab(EIGHT_DAYS_AGO)                                # disk read latency jumps 8 days ago
        out = run(svc.query("데이터스토어 레이턴시가 느려져서 db-01 에 영향 간 거 같아"))
        reply = out["reply"]
        self.assertIn("의심한 디스크·데이터스토어 층(suspected layer): 변화 있음 — 디스크 읽기 지연", reply)
        self.assertTrue(reply.startswith("```mermaid"))
        self.assertIn("디스크 읽기 지연(파랑)", reply)
        self.assertIn("변화 시점 10-19 15:00 전후 2시간", reply)

    def test_a_suspected_layer_without_a_change_gets_the_week_chart_and_the_others_after(self):
        svc = lab(EIGHT_DAYS_AGO)                                # disk read latency jumps 8 days ago
        out = run(svc.query("db-01 네트워크 문제로 인해 느려진 거 같아"))
        reply = out["reply"]
        self.assertTrue(reply.startswith("```mermaid"))
        self.assertIn("네트워크 수신(rx)(파랑)·네트워크 송신(tx)(빨강) -- 최근 7일", reply)
        self.assertEqual(reply.count("  line ["), 2)
        # 이 랩 대역에는 드롭 키가 없어 "읽은 지표는" 으로 한정된다(#391 M9). / No drop keys here: scoped (#391 M9).
        self.assertIn("의심한 네트워크 층(suspected layer): 지난 30일(마지막 24시간 제외) 읽은 네트워크 지표만 변화 없음",
                      reply)
        self.assertIn("이 층 2개는 읽지 못해 판정 밖(not read, 아래)", reply)
        self.assertTrue(reply.split("```")[2].strip().startswith("의심한 네트워크 층"))   # the verdict right after the chart (QA F8)
        self.assertIn("db-01 변화 시점 그래프 보여줘", out["next"])               # the disk change stays reachable (QA F3)
        self.assertIn("그 밖의 변화(other layers): 디스크 읽기 지연.", reply)
        self.assertIn("| 디스크 읽기 지연 | 10-19 15:00 |", reply)
        self.assertLessEqual(wire_len(out), 2_800)
        body = svc.client.bodies[-1]
        self.assertEqual((body["intervalType"], body["intervalQuantifier"]), ("HOURS", 12))
        self.assertEqual(body["end"] - body["begin"], 7 * 86400000)

    def test_with_an_onset_the_layer_rows_lead_and_a_quiet_layer_gets_a_chip_when_the_chart_does_not_fit(self):
        svc = lab(cap=1_500)
        out = run(svc.query("db-01 어제 15시부터 네트워크 때문에 느려진 것 같아"))
        reply = out["reply"]
        self.assertIn("의심한 네트워크 층(suspected layer): 그 시각 이후 읽은 네트워크 지표만 변화 없음", reply)
        self.assertIn("chart did not fit", reply)                                   # QA F7
        rows = [ln for ln in reply.split("\n") if ln.startswith("| ") and "지표(Metric)" not in ln]
        self.assertIn("디스크 읽기 지연", rows[0])                      # the changed metric still leads the table
        self.assertIn("네트워크 수신(rx)", rows[1])                     # then the suspected layer, before the rest
        self.assertIn("그 밖의 변화(other layers): 디스크 읽기 지연.", reply)
        self.assertIn("db-01 지난 7일 네트워크 수신 추이", out["next"])            # a word the metric dictionary knows (QA F4)
        self.assertIn("db-01 10월 26일 15시부터 변화 시점 그래프 보여줘", out["next"])


class TestOnsetSearch(unittest.TestCase):
    def test_does_not_know_when_finds_the_day_the_latency_rose(self):
        svc = lab(EIGHT_DAYS_AGO)                                # 8일 전 15시쯤
        out = run(svc.query("db-01 언제부터 느려졌는지 모르겠어"))
        self.assertTrue(out["ok"], out)
        self.assertIn("변화 시점 탐색", out["reply"])
        self.assertIn("디스크 읽기 지연", out["reply"])
        est = out["data"]["t"]
        # 159 (10-30): a day-step T put the whole T±2h chart after the step; the refine pass lands on the hour.
        self.assertLessEqual(abs(est - EIGHT_DAYS_AGO), 1 * HOUR)
        import re
        vals = [float(x) for x in re.search(r"line \[(.*?)\]", out["reply"]).group(1).split(",")]
        self.assertLess(vals[0], 10.0)
        self.assertGreater(vals[-1], 30.0)
        self.assertRegex(out["reply"], r"디스크 읽기 지연 \| \d{2}-\d{2} \d{2}:\d{2} \| 3\.\d\d ms \| 4\d\.\d\d ms \| 1[34]배")
        self.assertTrue(any("부터 느려졌어" in n for n in out["next"]))

    def test_a_flat_month_offers_three_months(self):
        svc = lab(onset=NOW + 10 * HOUR)
        out = run(svc.query("db-01 언제부터 느려졌는지 모르겠어"))
        self.assertIn("지난 30일에 변화점 없음", out["reply"])
        self.assertIn("db-01 지난 3개월에서 느려진 시점 찾아줘", out["next"])
        out3 = run(svc.query("db-01 지난 3개월에서 느려진 시점 찾아줘"))
        self.assertIn("지난 90일에도 변화점 없음", out3["reply"])


class _CutClient(LabClient):
    """Every series stops at `cut` (a collector that stopped)."""

    def __init__(self, onset, cut):
        super().__init__(onset)
        self.cut = cut

    async def send(self, prepared):
        status, body, headers = await super().send(prepared)
        for value in (body or {}).get("values", []):
            for stat in value["stat-list"]["stat"]:
                keep = [i for i, ts in enumerate(stat["timestamps"]) if ts <= self.cut]
                stat["timestamps"] = [stat["timestamps"][i] for i in keep]
                stat["data"] = [stat["data"][i] for i in keep]
        return status, body, headers


class TestOnsetMinutesAndTooRecent391(unittest.TestCase):
    """#851 O-391a·b·c and the #924 review: the onset keeps the minutes said, in the usual neighbours; an onset too
    recent for any hourly point is held -- but a collector that stopped before it is still a collection check."""

    def test_the_minutes_said_are_kept(self):
        svc = lab_service()
        cases = (("db-01 오늘 11시 30분부터 느려", "10-27 11:30"), ("db-01 오늘 오전 11시 30분부터 느려졌어", "10-27 11:30"),
                 ("db-01 어제 15:30부터 느려졌어", "10-26 15:30"), ("db-01 어제 오후 3시 반부터 느려졌어", "10-26 15:30"),
                 # R924 P2-3: the neighbours an operator writes
                 ("db-01 오늘 11:30분부터 느려", "10-27 11:30"), ("db-01 오늘 11시 30분경부터 느려", "10-27 11:30"),
                 ("db-01 오늘 11시 반경부터 느려", "10-27 11:30"), ("db-01 오늘 11시 30분 무렵부터 느려", "10-27 11:30"),
                 ("db-01 오늘 11시 30분부로 느려", "10-27 11:30"), ("db-01 오늘 11시 30분 넘어서부터 느려", "10-27 11:30"),
                 # main's: on the hour, a date, and a clock that is not the onset (R924 P3-1) or a misread 낮 12시 (P3-3)
                 ("db-01 어제 15시부터 느려졌어", "10-26 15:00"), ("db-01 10월 26일 15시부터 느려", "10-26 15:00"),
                 ("db-01 어제 15시부터 느려졌고 15시 30분에 알림 왔어", "10-26 15:00"),
                 ("db-01 어제부터 느려졌어 12시 30분에 알림", "10-26 00:00"),
                 # R924r2: "N시간" is not a clock; the hour check keeps a misread hour from taking minutes; 낮·정오 12시
                 ("db-01 지난 24시간 중 어제 15시 30분부터 느려졌어", "10-26 15:30"),
                 ("db-01 오늘 낮 12시 30분부터 느려", "10-27 00:00"), ("db-01 오늘 정오 12시 30분부터 느려", "10-27 00:00"))
        for q, want in cases:
            with self.subTest(q=q):
                self.assertEqual(slowdown.kst(slowdown.onset_ms(svc, q, NOW)), want)

    def test_compound_ago_night_clocks_and_a_clock_with_approx_are_read_956(self):
        # #956 O-391d: "3시간 30분 전부터" 는 30분 전, "어젯밤 11시 40분부터" 는 18:00, "11시 반쯤 느려졌어" 는 되묻기였다.
        # #956 O-391d: those read 30 minutes ago, 18:00, and asked back.
        svc = lab_service()
        cases = (("db-01 3시간 30분 전부터 느려졌어", "10-27 09:30"), ("db-01 1시간 반 전부터 느려졌어", "10-27 11:30"),
                 ("db-01 1일 2시간 전부터 느려졌어", "10-26 11:00"),
                 ("db-01 어젯밤 11시 40분부터 느려졌어", "10-26 23:40"), ("db-01 어젯밤 2시부터 느려졌어", "10-27 02:00"),
                 ("db-01 어제 밤 9시 반부터 느려졌어", "10-26 21:30"), ("db-01 간밤 12시쯤 느려졌어", "10-27 00:00"),
                 ("db-01 오늘 새벽 3시부터 느려졌어", "10-27 03:00"), ("db-01 어제 새벽 4시부터 느려졌어", "10-26 04:00"),
                 ("db-01 11시 반쯤 느려졌어", "10-27 11:30"), ("db-01 어제 11시 반쯤 느려졌어", "10-26 11:30"),
                 ("db-01 오후 1시 반쯤 느려졌어", "10-27 13:30"), ("db-01 어제 15시경 느려졌어", "10-26 15:00"),
                 # unchanged (one unit, main's readings)
                 ("db-01 2시간 전부터 느려졌어", "10-27 11:00"), ("db-01 30분 전부터 느려졌어", "10-27 12:30"),
                 ("db-01 어젯밤부터 느려졌어", "10-26 18:00"), ("db-01 어제 23시 40분부터 느려졌어", "10-26 23:40"))
        for q, want in cases:
            with self.subTest(q=q):
                self.assertEqual(slowdown.kst(slowdown.onset_ms(svc, q, NOW)), want)
        # Still asked back: nothing said, a clock with no slow word after it, a bare clock with an onset ending (main's).
        for q in ("db-01 느려졌어", "db-01 11시 반쯤 알림 왔어", "esx08 2시부터 느려졌어"):
            with self.subTest(q=q):
                self.assertIsNone(slowdown.onset_ms(svc, q, NOW))

    def test_r995_other_days_routines_and_the_clock_candidates(self):
        svc = lab_service()
        # P1: another day said with 새벽/어젯밤 is that day's (main's reading), not this early morning.
        for q, want in (("db-01 그제 새벽 3시부터 느려졌어", "10-25 03:00"), ("db-01 10월 25일 새벽 3시부터 느려졌어", "10-25 03:00"),
                        ("db-01 그저께 새벽 1시부터 느려졌어", "10-25 01:00")):
            with self.subTest(q=q):
                self.assertEqual(slowdown.kst(slowdown.onset_ms(svc, q, NOW)), want)
        # P2: a routine, a future, a negation -- no onset from the clock (main asked back).
        for q in ("db-01 매일 11시쯤 느려져", "db-01 11시쯤 느려진 건 아니야", "db-01 11시 반쯤 느려질까?", "db-01 평일 3시쯤 느려져",
                  "db-01 보통 2시쯤 느려지는데 이유가 뭐야", "db-01 2시쯤 느려지는 경향 있어?", "db-01 매일 밤 11시쯤 느려져"):
            with self.subTest(q=q):
                self.assertIsNone(slowdown.onset_ms(svc, q, NOW))
        # "오늘" holds 늘 but is no routine word.
        self.assertEqual(slowdown.kst(slowdown.onset_ms(svc, "db-01 오늘 아침 9시쯤 느려졌어", NOW)), "10-27 09:00")
        # P3-2: the two 12-hour candidates and yesterday, the nearest before now.
        h = 3600000
        self.assertEqual(slowdown.kst(slowdown.onset_ms(svc, "db-01 3시쯤 느려졌어", NOW + 3 * h)), "10-27 15:00")  # at 16:00
        self.assertEqual(slowdown.kst(slowdown.onset_ms(svc, "db-01 3시쯤 느려졌어", NOW)), "10-27 03:00")          # at 13:00
        self.assertEqual(slowdown.kst(slowdown.onset_ms(svc, "db-01 11시쯤 느려졌어", NOW - 12 * h)), "10-26 23:00")  # at 01:00
        self.assertEqual(slowdown.kst(slowdown.onset_ms(svc, "db-01 어젯밤 7시부터 느려졌어", NOW)), "10-26 19:00")
        self.assertEqual(slowdown.kst(slowdown.onset_ms(svc, "db-01 어젯밤 6시부터 느려졌어", NOW)), "10-27 06:00")
        # 새벽 7시 is not this route's (main's reading stays); a night clock not yet come is not taken here.
        self.assertIsNone(slowdown._clock_onset("db-01 오늘 새벽 7시부터 느려졌어", NOW))
        self.assertIsNone(slowdown._clock_onset("db-01 오늘 새벽 3시부터 느려졌어", NOW - 12 * h))           # 03:00 is after 01:00

    def test_r995b_week_words_hour_check_wider_forms_and_local_negation(self):
        svc = lab_service()
        # P1·P2-1: a week word with a clock -- no onset (the period reader drops the hour); a date or 그제 stays read.
        for q in ("db-01 지난주 11시쯤 느려졌어", "db-01 이번주 새벽 3시쯤 느려졌어"):
            with self.subTest(q=q):
                self.assertIsNone(slowdown.onset_ms(svc, q, NOW))
        # The hour beside a weekday of a named week is read since 2026-12-24 (weekuntil._one_end); it was the hour the reader dropped.
        for q, want in (("db-01 지난주 화요일 11시쯤 느려졌어", "10-20 11:00"), ("db-01 10월 25일 새벽 3시쯤 느려졌어", "10-25 03:00"), ("db-01 그저께 오후 3시쯤 느려졌어", "10-25 15:00"),
                        ("db-01 어제 저녁 8시쯤 느려졌어", "10-26 20:00"),
                        # P2-2: the common forms of "it slowed down"
                        ("db-01 11시 반쯤 느려진 것 같아", "10-27 11:30"), ("db-01 어젯밤 11시쯤 느려짐", "10-26 23:00"),
                        ("db-01 어제 11시 반쯤 느려진 것 같아", "10-26 11:30"), ("db-01 11시쯤 느려지더라", "10-27 11:00"),
                        # P3-1·2: a later clause neither negates nor makes a routine
                        ("db-01 11시 반쯤 느려졌는데 CPU 문제 아니야?", "10-27 11:30"),
                        ("db-01 11시쯤 느려졌어, 보통 때보다 심해", "10-27 11:00")):
            with self.subTest(q=q):
                self.assertEqual(slowdown.kst(slowdown.onset_ms(svc, q, NOW)), want)
        for q in ("db-01 11시쯤 느려진 건 아니야", "db-01 11시쯤 안 느려졌어", "db-01 11시쯤 느려진 게 아니라 1시부터야"):
            with self.subTest(q=q):
                self.assertNotEqual(slowdown.kst(slowdown.onset_ms(svc, q, NOW) or 0)[-5:], "11:00")

    def test_r995c_other_negations_hearsay_present_and_routines_give_no_onset(self):
        svc = lab_service()
        # P2-a: 아냐·아님·아닌 deny the clock as much as 아니; P2-b: present, hearsay, asking to check, a trailing routine.
        for q in ("db-01 11시쯤 느려진 거 아냐", "db-01 11시쯤 느려진 건 아님", "db-01 11시쯤 느려진 건 아닌 것 같아",
                  "db-01 11시쯤 느려진 게 아냐", "db-01 11시쯤 느려진다", "db-01 11시쯤 느려진대",
                  "db-01 11시쯤 느려진다고 하던데", "db-01 11시쯤 느려지고 있는지 확인해줘",
                  "db-01 11시쯤 느려졌다고 하던데 아니래", "db-01 11시쯤 느려지더라, 매일",
                  # P3-1: a routine word before the clock with a past verb (the routine check itself, not _HAPPENED)
                  "db-01 매일 11시쯤 느려졌어", "db-01 늘 11시쯤 느려졌어", "db-01 평일 새벽 2시쯤 느려졌어"):
            with self.subTest(q=q):
                self.assertIsNone(slowdown._clock_onset(q, NOW))
        # Still read: 아까 is no negation, a later "매일 쓰는 앱" is no routine of that clock, "느려지고 있어" is happening.
        for q, want in (("db-01 11시쯤 느려진 건 아까부터", "10-27 11:00"), ("db-01 11시쯤 느려졌어 매일 쓰는 앱이", "10-27 11:00"),
                        ("db-01 11시쯤 느려지고 있어", "10-27 11:00"), ("db-01 11시쯤 느려진 듯", "10-27 11:00")):
            with self.subTest(q=q):
                self.assertEqual(slowdown.kst(slowdown._clock_onset(q, NOW)), want)

    def test_r995d_a_reported_past_is_an_onset_and_wider_negations_and_routines_are_not(self):
        # P2-c: a reported past ("느려졌다는 알림이 왔어") happened -- the commonest alert-driven sentence asked back.
        for q, want in (("db-01 11시쯤 느려졌다는 알림이 왔어", "10-27 11:00"), ("db-01 11시쯤 느려졌다는데 원인 봐줘", "10-27 11:00"),
                        ("db-01 11시쯤 느려졌대서 확인 중이야", "10-27 11:00"),
                        ("db-01 어젯밤 11시쯤 느려졌다는 알림이 왔어", "10-26 23:00"),
                        ("db-01 11시쯤 느려졌다고 사용자가 그러는데 원인 봐줘", "10-27 11:00"),
                        ("db-01 11시쯤 늦어졌다는 알림", "10-27 11:00"),
                        ("db-01 11시쯤 느려진대로 그대로야", "10-27 11:00"), ("db-01 11시쯤 느려지고 있나 봐", "10-27 11:00")):
            with self.subTest(q=q):
                self.assertEqual(slowdown.kst(slowdown._clock_onset(q, NOW)), want)
        # P3-2·P3-3: a denied report, more negation and routine shapes, and each word of the lists.
        for q in ("db-01 11시쯤 느려졌다고 하던데 아니래", "db-01 11시쯤 느려진 거는 아냐", "db-01 11시쯤 느려진 것은 아니야",
                  "db-01 11시쯤 느려진 거 아녀", "db-01 11시쯤 늦어진다", "db-01 11시쯤 늦어진대",
                  "db-01 11시쯤 느려졌어 거의 매일", "db-01 11시쯤 느려졌어 매일같이", "db-01 11시쯤 느려졌어 매일 그러네",
                  "db-01 11시쯤 느려진 것 같아 늘", "db-01 11시쯤 느려졌어요 요즘 자주", "db-01 11시쯤 느려졌어 맨날"):
            with self.subTest(q=q):
                self.assertIsNone(slowdown._clock_onset(q, NOW))

    def test_r995e_a_cause_ruled_out_keeps_the_onset_and_routine_tails_stay_in_their_clause(self):
        svc = lab_service()
        # P2: a cause ruled out after the report is no denial; P3-b: another clause's adverb; P3-c: "하늘"; a manner adverb.
        for q, want in (("db-01 11시쯤 느려졌다는 알림이 왔는데 네트워크 문제는 아니라고 하네", "10-27 11:00"),
                        ("db-01 11시쯤 느려졌다고 하는데 디스크는 아니라던데 원인 봐줘", "10-27 11:00"),
                        ("db-01 11시쯤 느려졌다는데 CPU 때문은 아니래", "10-27 11:00"),
                        ("db-01 11시쯤 갑자기 느려졌어 평소엔 빨라 항상", "10-27 11:00"),
                        ("db-01 11시쯤 처음 느려졌어 전엔 괜찮았어 항상", "10-27 11:00"),
                        ("db-01 11시쯤 느려졌어 하늘", "10-27 11:00"), ("db-01 어제 11시쯤 갑자기 느려졌어", "10-26 11:00"),
                        ("db-01 새벽 3시쯤 갑자기 느려졌어", "10-27 03:00"), ("db-01 11시쯤 늦어진대로 그대로야", "10-27 11:00")):
            with self.subTest(q=q):
                self.assertEqual(slowdown.kst(slowdown.onset_ms(svc, q, NOW)), want)
        # A report denied right away (each ending), the wider routine endings, and the list words the mutants showed.
        for q in ("db-01 11시쯤 느려졌대 아니라던데", "db-01 11시쯤 느려졌다는데 아니라고", "db-01 11시쯤 느려졌다던데 아니래요",
                  "db-01 11시쯤 느려졌어 매일 이래", "db-01 11시쯤 느려졌어 매번 이러네", "db-01 11시쯤 느려졌어 매일 반복돼",
                  "db-01 11시쯤 느려졌어 항상 그런다", "db-01 11시쯤 느려졌어 매일 아침마다", "db-01 11시쯤 느려졌어 매주 월요일",
                  "db-01 11시쯤 느려졌어 매일 그러더라", "db-01 11시쯤 느려졌어 날마다", "db-01 11시쯤 느려졌어 평일마다",
                  "db-01 11시쯤 느려진 것도 아니야", "db-01 11시쯤 느려진 거도 아님", "db-01 11시쯤 느려졌어요 요즘 들어 자주",
                  "db-01 11시쯤 갑자기 느려졌어 매일", "db-01 11시쯤 좀 느려진 건 아니야"):
            with self.subTest(q=q):
                self.assertIsNone(slowdown.onset_ms(svc, q, NOW))

    def test_an_onset_with_no_hourly_point_yet_is_held(self):
        for q in ("db-01 30분 전부터 느려졌어", "db-01 오늘 12시 30분부터 느려"):
            with self.subTest(q=q):
                reply = run(lab(onset=NOW - 30 * 60000).query(q))["reply"]
                self.assertIn("판정 보류(held)", reply)
                self.assertIn("1시간 평균 점이 아직 없음", reply)
                self.assertNotIn("수집 상태부터", reply)
                self.assertIn("예문의 시각으로 다시 물을 것", reply)

    def test_a_collector_that_stopped_is_still_a_collection_check(self):
        # R924 P2-1: series cut hours before a recent onset, and a cut before an older onset, are main's answer.
        for q, cut in (("db-01 2시간 전부터 느려졌어", NOW - 5 * HOUR), ("db-01 30분 전부터 느려졌어", NOW - 5 * HOUR - 30 * 60000),
                       ("db-01 4시간 전부터 느려졌어", NOW - 5 * HOUR)):
            with self.subTest(q=q):
                svc = lab_service(_CutClient(NOW, cut))
                reply = run(svc.query(q))["reply"]
                self.assertIn("수집 상태부터", reply)
                self.assertNotIn("1시간 평균 점이 아직 없음", reply)

    def test_a_misread_hour_does_not_take_the_minutes(self):
        # R924r2 n10: "어젯밤 11시 40분" was read 18:00 by the period reader and the minutes were kept off that hour.
        # Since #956 O-391d the night clock is read itself: 23:40 yesterday.
        svc = lab_service()
        self.assertEqual(slowdown.kst(slowdown.onset_ms(svc, "db-01 어젯밤 11시 40분부터 느려졌어", NOW)), "10-26 23:40")

    def test_an_onset_within_the_clock_skew_is_held_not_refused(self):
        # R924r2 P3-d: 3 minutes ahead is clock skew -- held, not a collection check.
        reply = run(lab(onset=NOW).query("db-01 오늘 13시 3분부터 느려"))["reply"]
        self.assertIn("1시간 평균 점이 아직 없음", reply)

    def test_an_onset_still_to_come_is_refused(self):
        # R924 P3-2: 15:00 at 13:00 is another day or a typo, not "too recent".
        out = run(lab().query("db-01 오늘 15시부터 느려"))
        text = out.get("suggested_reply") or out.get("reply") or ""
        self.assertTrue(text.startswith("10-27 15:00 KST 는 아직 오지 않은 시각"), text)   # R924r2 P3-e: no prefix
        self.assertNotIn("판정 보류", text)

    def test_the_chart_chip_keeps_the_minutes(self):
        # R924 P2-2: the chip of an 09:30 onset asked again at 09:00 and found no change point.
        self.assertEqual(slowchart.onset_ko(int(dt.datetime(2026, 10, 27, 9, 30, tzinfo=KST).timestamp() * 1000)),
                         "10월 27일 9시 30분")
        self.assertEqual(slowchart.onset_ko(int(dt.datetime(2026, 10, 27, 9, 0, tzinfo=KST).timestamp() * 1000)),
                         "10월 27일 9시")
        svc = lab_service()
        self.assertEqual(slowdown.kst(slowdown.onset_ms(svc, "db-01 10월 27일 9시 30분부터 변화 시점 그래프 보여줘", NOW)),
                         "10-27 09:30")




class TestPerfResourceKindHint(unittest.TestCase):
    """"esx09 네트워크 문제로 느려진 것 같아" picked a portgroup named after esx09 over the host (159 rehearsal,
    2026-11-02): the sentence's "네트워크" is a suspected layer, not the kind of object to analyse."""

    CANDIDATES = [{"id": "1", "kind": "VirtualMachine", "name": "261018-esx09-vcf911-esx-01a", "adapter": "VMWARE"},
                  {"id": "2", "kind": "DistributedVirtualPortgroup", "name": "esx09-pg-mgmt", "adapter": "VMWARE"},
                  {"id": "3", "kind": "Vsan2Disk", "name": "esx09.rainbow.lab_EUI.3", "adapter": "SAN"},
                  {"id": "4", "kind": "HostSystem", "name": "esx09.rainbow.lab", "adapter": "VMWARE"}]

    def pick(self, request):
        svc = ToolService.__new__(ToolService)

        async def invoke_api(op_id, **kw):
            return {"data": list(self.CANDIDATES)}
        svc.invoke_api = invoke_api
        return asyncio.run(svc._perf_resource("esx09", request))

    def test_a_network_word_does_not_promote_a_portgroup_over_the_host(self):
        self.assertEqual(self.pick("esx09 네트워크 문제로 느려진 것 같아")["name"], "esx09.rainbow.lab")
        self.assertEqual(self.pick("esx09 성능이 언제부터 느려졌는지 확인해줘")["name"], "esx09.rainbow.lab")

    def test_a_portgroup_named_exactly_is_still_the_portgroup(self):
        # QA F2: "포트그룹 prod-web 네트워크 사용량 추이" must not answer with VM prod-web-01's numbers.
        self.CANDIDATES = [{"id": "p", "kind": "DistributedVirtualPortgroup", "name": "prod-web", "adapter": "VMWARE"},
                           {"id": "v", "kind": "VirtualMachine", "name": "prod-web-01", "adapter": "VMWARE"}]
        svc = ToolService.__new__(ToolService)

        async def invoke_api(op_id, **kw):
            return {"data": list(self.CANDIDATES)}
        svc.invoke_api = invoke_api
        self.assertEqual(asyncio.run(svc._perf_resource("prod-web", "포트그룹 prod-web 네트워크 사용량 추이"))["kind"],
                         "DistributedVirtualPortgroup")

    def test_a_perf_kind_hint_still_wins(self):
        self.assertEqual(self.pick("esx09 VM 어제부터 느려졌어")["kind"], "VirtualMachine")


class TestChartFitsTheWebUI(unittest.TestCase):
    """159 Open WebUI(2026-11-03): 그림이 너무 크고 가로축 이름이 겹치거나 잘렸다 -- 캔버스·글자·눈금 수를 줄인다.
    The chart was too large and its x labels overlapped or were cut off: smaller canvas, text and label count."""

    def test_at_most_nine_x_labels_show_and_every_slot_stays_distinct(self):
        for n in (5, 9, 10, 17, 30):
            labels = slowchart.thin_labels([f"L{i}" for i in range(n)])
            self.assertEqual(len(labels), n)                              # the slots (and so the points) stay
            self.assertEqual(len(set(labels)), n)                         # a repeated string would merge slots
            shown = [x for x in labels if x.strip("​‌‍⁠⁡⁢⁣⁤")]
            self.assertLessEqual(len(shown), 9)
            # The last label is hidden at every length: it sits on the right edge and is cut off there.
            self.assertFalse(labels[-1].strip("​‌‍⁠⁡⁢⁣⁤"))
            if n <= 9:
                self.assertEqual(shown, [f"L{i}" for i in range(n - 1)])

    def test_the_init_line_is_small_and_keeps_the_palette(self):
        line = slowchart.chart_init("#2563eb, #dc2626")
        cfg = json.loads(line[len("%%{init: "):-len("}%%\n")])
        self.assertEqual(cfg["xyChart"]["width"], 800)
        self.assertEqual(cfg["xyChart"]["height"], 380)
        self.assertEqual(cfg["themeVariables"]["xyChart"]["plotColorPalette"], "#2563eb, #dc2626")
        self.assertLessEqual(len(line), 290)                  # it counts against the response cap

    def test_two_lines_put_only_the_unit_on_the_y_axis(self):
        """159 화면(2026-11-13, #578): "디스크 읽기 지연·디스크 쓰기 지연 (ms)" 가 눈금을 덮어 1.8·1.6 이 ".8, .6" 으로 보였다."""
        two = [("디스크 읽기 지연", [(0, 1.0)]), ("디스크 쓰기 지연", [(0, 2.0)])]
        self.assertEqual(slowchart._y_title((), two, "ms"), "(ms)")
        # 선 1개도 단위만: "메모리 swapped (KB)" 가 소수 눈금 0.3·0.25·0.2 를 덮었다(159 화면 2026-11-13, df04c28).
        # one line too: "메모리 swapped (KB)" was drawn over the decimal ticks 0.3, 0.25 and 0.2 on the 159 screen
        self.assertEqual(slowchart._y_title((), two[:1], "ms"), "(ms)")
        self.assertEqual(slowchart._y_title((), two, ""), "디스크 읽기 지연·디스크 쓰기 지연")  # no unit: nothing shorter to say
        out = run(lab(onset=NOW + 10 ** 12).query("db-01 데이터스토어 레이턴시 때문에 느려진 것 같아. 어제 15시부터."))
        self.assertIn('y-axis "(ms)"', out["reply"])
        self.assertIn("디스크 읽기 지연(파랑)·디스크 쓰기 지연(빨강)", out["reply"])            # the names stay in the title
        # 그린 그림에서도: 선 1개의 세로축은 단위, 이름은 제목 / in the drawn chart too: the unit on the axis, the name in the title
        pts = [(NOW - (13 - i) * 43_200_000, 0.0) for i in range(14)]
        one = slowchart._render({"name": "db-01"}, [("mem|swapped_average", "메모리 swapped", "KB")],
                                [("메모리 swapped", pts)], "최근 7일(last 7 days)", "%d일%H시")
        self.assertIn('y-axis "(KB)" ', one)
        self.assertIn('title "db-01 메모리 swapped(파랑) -- 최근 7일(last 7 days)"', one)
        self.assertIn('x-axis "날짜 (KST, 12시간 평균)"', out["reply"])                       # the full chart keeps #229's x title

    def test_the_lean_chart_keeps_the_roll_up_in_a_shorter_x_title(self):
        # B 리뷰 #596: 롤업을 빼면 "읽는 법" 줄이 안 들어간 답에는 한 점이 12시간 평균이라는 말이 어디에도 없었다.
        # B's review of #596: without the roll-up an answer that lost its reading line said nowhere that a point is a mean.
        body = ("```mermaid\n" + slowchart.chart_init("#2563eb, #dc2626", uniform=False)
                + 'xychart-beta\n  title "t (KST, 12시간 평균)"\n  x-axis "날짜 (KST, 12시간 평균)" ["a"]\n```')
        lean = slowchart.lean_init(body)
        self.assertIn('x-axis "날짜(KST) 12시간 평균" ["a"]', lean)                           # the zone and the roll-up both stay
        self.assertIn('title "t (KST, 12시간 평균)"', lean)                                   # only the x-axis line
        change = slowchart.lean_init(body.replace('title "t (KST', 'title "db-01 변화 시점 10-26 15:00 전후 24시간 (KST'))
        self.assertIn('x-axis "날짜·12시간 평균" ["a"]', change)      # a change chart's head line already says KST
        trend = "```mermaid\n" + slowchart.chart_init("#2563eb") + 'xychart-beta\n  x-axis "날짜 (KST, 1일 평균)" ["a"]\n```'
        self.assertIn('x-axis "날짜 (KST, 1일 평균)"', slowchart.lean_init(trend))             # the trend chart is not touched

    def test_a_one_line_lean_chart_keeps_the_whole_init_line_too(self):
        # 줄인 init 꼴은 둘 다 159 화면에서 깨졌다(#596) -- 선 1개도 예외가 아니다(B 가 한때 선 1개만 짧은 줄로 두려 했다).
        # Both trimmed init shapes broke on the 159 screen (#596); a one-line chart is no exception.
        one = ("```mermaid\n" + slowchart.chart_init("#2563eb", uniform=False)
               + 'xychart-beta\n  x-axis "날짜 (KST, 12시간 평균)" ["a"]\n  line [1.0]\n```')
        self.assertIn('"xAxis":{"labelFontSize":12,"titlePadding":10}', slowchart.lean_init(one))

    def test_a_chip_goes_before_the_chart_does(self):
        """A 의 #578 의견: 그래프가 안 들어가면 그래프를 버리기 전에 칩을 뒤에서부터 뺀다. 첫 칩은 남기고, data 가 칩보다 먼저 빠진다."""
        from product_mcp.tools import wire_len as wl
        chart = "```mermaid\nxychart-beta\n  line [1, 2]\n```"
        base = {"status": "ok", "ok": True, "reply": "표", "note": "n", "next": ["첫째 칩", "둘째 칩", "마지막 칩 " + "가" * 40]}
        full = dict(base)
        self.assertTrue(slowchart.open_with_chart(full, chart, 10_000)[0])
        self.assertEqual(len(full["next"]), 3)                                               # roomy: every chip stays
        spared = dict(base)
        self.assertFalse(slowchart.open_with_chart(spared, chart, wl(full) - 10)[0])         # by default no chip is touched
        tight = dict(base)
        self.assertTrue(slowchart.fit_without_chips(tight, chart, wl(full) - 10)[0])
        self.assertEqual(tight["next"], ["첫째 칩", "둘째 칩"])
        self.assertLessEqual(wl(tight), wl(full) - 10)
        tighter = dict(base)                                                                 # one chip gone is not enough
        self.assertTrue(slowchart.fit_without_chips(tighter, chart, wl(tight) - 5)[0])
        self.assertEqual(tighter["next"], ["첫째 칩"])
        one = dict(base, next=["하나뿐인 칩"])
        self.assertFalse(slowchart.fit_without_chips(one, chart, 40)[0])
        self.assertEqual(one["next"], ["하나뿐인 칩"])
        with_data = dict(base, data={"rows": ["가" * 200]})                                   # data goes with the chips
        self.assertTrue(slowchart.fit_without_chips(with_data, chart, wl(full) - 10)[0])
        self.assertNotIn("data", with_data)

    def test_a_tight_cap_trims_the_init_line_before_it_drops_the_terms(self):
        """1500 에서 전체 init 줄(233자)이 용어 설명이 들어갈 자리를 먹었다 -- 용어가 더 중요해서 줄을 줄인다."""
        full = "```mermaid\n" + slowchart.chart_init("#2563eb, #dc2626") + "xychart-beta\n```"
        lean = slowchart.lean_init(full)
        self.assertLess(len(lean), len(full) - 50)            # the trend chart (uniform) still trims its line
        self.assertIn('"plotColorPalette":"#2563eb, #dc2626"', lean)
        self.assertIn('"width":800,"height":380', lean)
        self.assertEqual(slowchart.lean_init("```mermaid\nxychart-beta\n```"), "```mermaid\nxychart-beta\n```")
        out = run(lab(cap=1_500).query("db-01 어제 15시부터 느려졌어"))
        chip = next(c for c in out["next"] if "그래프" in c)
        chart = run(lab(cap=1_500).query(chip))["reply"]
        # the terms are kept. The onset chart's init line is no longer trimmed: both trimmed shapes drew the axis
        # titles over the ticks or clipped on the 159 screen (#578, 2026-11-13) -- lean is the shorter x title alone.
        self.assertIn('"xAxis":{"labelFontSize":12,"titlePadding":10},"yAxis":{"labelFontSize":12,"titleFontSize":13,"titlePadding":22}}', chart)
        self.assertIn('y-axis "(ms)"', chart)                # two lines: the unit alone, the names are in the title
        if 'x-axis "시간 (KST, 15분 평균)"' not in chart:     # lean: the roll-up stays; KST is on this answer's head line
            self.assertIn('x-axis "시간·15분 평균"', chart)
            self.assertIn("KST 전후 비교", chart)
        self.assertTrue([ln for ln in chart.split("\n") if ln.startswith("· ")])
        # the roomy cap keeps the full line
        roomy = run(lab(cap=100_000).query(chip))["reply"]
        self.assertIn('"titlePadding":10', roomy)

    def test_the_reply_words_need_no_symbols(self):
        svc = lab_service()
        for q in ("db-01 어제 15시부터 느려졌어", "db-01 언제부터 느려졌는지 모르겠어"):
            reply = run(svc.query(q))["reply"]
            for jargon in ("2σ", "T 이후", "T 추정", "T=", "around T"):
                self.assertNotIn(jargon, reply, q)
        self.assertIn("표준편차×2", run(svc.query("db-01 어제 15시부터 느려졌어"))["reply"])


class TestUnreadableMetricsAreSaidSo20261106(unittest.TestCase):
    """#336 (소유자 리뷰, 2026-11-06): 키 23개 중 열 개가 랩(9.1.1)에 없는데, 못 읽은 층을 "평소 범위" 라고
    말했다 — 머리는 "벗어난 것 없음", 꼬리는 "읽지 못함 14개" 로 자기모순(규칙 1). 읽은 지표가 없으면
    판정 불가라고, 의심 층을 못 읽었으면 "평소 범위라는 뜻이 아님" 이라고 말한다. 곁들여 #339 1-6:
    30일 탐색의 처음 7일은 기준선 몫이라 그 안의 변화는 못 찾는다고 적는다.
    #336 (owner review): a layer nobody could read was called "baseline" (rule 1). Unreadable now says
    so at every mouth; the onset search names its seven-day blind spot (#339 1-6)."""

    class Blind(LabClient):
        KEYS = {}

    class NoDisk(LabClient):
        KEYS = {k: v for k, v in LabClient.KEYS.items()
                if not k.startswith(("datastore|", "virtualDisk|"))}

    class Flat(LabClient):
        KEYS = {k: (lambda d, t: 10.0) for k in LabClient.KEYS}

    def test_nothing_readable_is_no_verdict_not_baseline(self):
        out = run(lab_service(self.Blind()).query("db-01 어제 15시부터 느려졌어"))
        self.assertIn("평소 범위 판정을 할 수 없음", out["reply"])
        self.assertNotIn("벗어난 것 없음", out["reply"])

    def test_a_blind_suspected_layer_is_not_called_baseline(self):
        out = run(lab_service(self.NoDisk()).query(
            "db-01 데이터스토어 레이턴시 때문에 느려진 것 같아. 어제 15시부터."))
        self.assertIn("그 층 지표를 읽지 못함", out["reply"])
        self.assertIn("평소 범위라는 뜻이 아님", out["reply"])
        self.assertNotIn("디스크·데이터스토어 지표는 평소 범위", out["reply"])
        # 읽은 층의 판정은 "읽은 지표 기준" 으로 한정된다. / The verdict is scoped to what was read.
        self.assertIn("읽은 지표 중", out["reply"])

    def test_a_blind_suspected_layer_asks_nothing_more_and_offers_no_unreadable_chip(self):
        # #391 M8: 의심 층을 하나도 못 읽었는데 7일 그래프를 그리려고 같은 지표를 한 번 더 물었고(POST 하나 더),
        # "지난 7일 디스크 지연 추이" 칩이 못 읽는 지표를 또 묻게 했다.
        # #391 M8: a layer nothing was read for got a second stats query for its 7-day chart and a trend chip
        # that would only ask the unreadable metric again.
        client = self.NoDisk()
        out = run(lab_service(client).query("db-01 데이터스토어 레이턴시 때문에 느려진 것 같아. 어제 15시부터."))
        self.assertIn("그 층 지표를 읽지 못함", out["reply"])
        chips = " ".join(out.get("next") or [])
        self.assertNotIn("지난 7일 디스크 지연 추이", chips)
        self.assertNotIn("지난 7일 디스크 지연 추이", out["reply"])
        week_reads = [u for m, u in client.calls if m == "POST" and "stats/query" in u]
        base = self.NoDisk()
        run(lab_service(base).query("db-01 어제 15시부터 느려졌어"))
        same = [u for m, u in base.calls if m == "POST" and "stats/query" in u]
        # 의심 층이 없을 때와 같은 수의 stats/query 만 / no more stats queries than without a suspected layer
        self.assertLessEqual(len(week_reads), len(same))

    def test_a_datastore_row_read_from_the_physical_disk_name_says_so(self):
        # #391 M10: 호스트의 "disk:" 값(물리 디스크 LUN 지연)이 "데이터스토어 읽기 지연" 라벨로 나갔다.
        # #391 M10: a host's physical-disk ("disk:") value went out under the "datastore read latency" label.
        from product_mcp import slowdown as S

        class Svc:
            def __init__(self, key):
                self.key = key

            async def invoke_api(self, op_id, **kw):
                return {"data": {"values": [{"stat-list": {"stat": [
                    {"statKey": {"key": self.key}, "timestamps": [1, 2], "data": [3.0, 4.0]}]}}]}}

        key = "datastore|totalReadLatency_average"
        keys = [(key, "데이터스토어 읽기 지연", "ms", True)]
        async def label_after(answering):
            # 같은 작업(task) 안에서 읽고 라벨을 붙인다 -- 실제 비교도 그렇다 / read and label in one task, as the compare does
            got = await S._series(Svc(answering), "h", keys, 0, 9, 1)
            self.assertIn(key, got)
            return S.row_label(key, "데이터스토어 읽기 지연")

        self.assertEqual(asyncio.run(label_after("disk:Aggregate of all instances|totalReadLatency_average")),
                         "데이터스토어 읽기 지연 (물리 디스크 기준)")
        self.assertEqual(asyncio.run(label_after("datastore:Aggregate of all instances|totalReadLatency_average")),
                         "데이터스토어 읽기 지연")
        self.assertEqual(asyncio.run(label_after(key)), "데이터스토어 읽기 지연")

    class PhysicalDiskHost(LabClient):
        # 데이터스토어 지연을 "disk:" 대체 이름으로만 주는 호스트 esx09 / a host answering datastore latency only
        # under the physical-disk alternate names (QA repro on #872)
        KEYS = {"cpu|usage_average": lambda d, t: workday_peak(d), "mem|usage_average": lambda d, t: 40.0,
                "disk:Aggregate of all instances|totalReadLatency_average": None,
                "disk:Aggregate of all instances|totalWriteLatency_average": lambda d, t: 4.0}

        def __init__(self, onset=ONSET):
            super().__init__(onset=onset)
            self.keys["disk:Aggregate of all instances|totalReadLatency_average"] = (
                lambda d, t: (3.0 + (d.hour % 2)) * (14 if t >= self.onset else 1))

        async def send(self, prepared):
            if prepared.method == "GET" and any("esx09" in n for n in (prepared.query or {}).get("name") or []):
                return 200, {"resourceList": [{"identifier": "h1", "resourceKey": {
                    "name": "esx09.rainbow.lab", "resourceKindKey": "HostSystem", "adapterKindKey": "VMWARE"}}]}, {}
            return await super().send(prepared)

    def test_the_answer_names_a_physical_disk_row_and_its_chart_alike(self):
        # #391 M10 (QA on #872): 표 행만 "(물리 디스크 기준)" 이고 같은 답의 7일 그래프 제목·용어 풀이는
        # "데이터스토어 읽기 지연 = 데이터스토어에서 읽기 한 번에 걸린 시간" 이었다 -- 같은 값을 두 이름으로.
        # Only the table row said so; the same answer's chart title and glossary named it the datastore's time.
        reply = run(lab_service(self.PhysicalDiskHost()).query(
            "esx09 데이터스토어 지연 때문에 느려진 것 같아. 어제 15시부터."))["reply"]
        self.assertIn("| 데이터스토어 읽기 지연 (물리 디스크 기준) |", reply)        # the table row
        self.assertIn("달라진 지표(changed): 데이터스토어 읽기 지연 (물리 디스크 기준)", reply)
        title = next(ln for ln in reply.splitlines() if ln.strip().startswith("title "))
        self.assertIn("데이터스토어 읽기 지연 (물리 디스크 기준)(", title)
        self.assertNotIn("데이터스토어에서 읽기 한 번에 걸린 시간", reply)

    def test_a_physical_disk_lead_line_is_still_the_lead_of_its_chart(self):
        # QA on #872 round 2: the chart names the lead line anew, so the scale check must look for the new name --
        # with the old one it finds no lead and keeps a companion ten times larger that flattens the lead.
        from product_mcp import slowchart as SC

        class Svc:
            async def invoke_api(self, op_id, **kw):
                stamps = [1000 * i for i in range(1, 6)]
                return {"data": {"values": [{"stat-list": {"stat": [
                    {"statKey": {"key": "disk:Aggregate of all instances|totalReadLatency_average"},
                     "timestamps": stamps, "data": [3.0, 4.0, 3.5, 30.0, 31.0]},
                    {"statKey": {"key": "datastore|totalWriteLatency_average"},
                     "timestamps": stamps, "data": [900.0, 950.0, 990.0, 980.0, 970.0]}]}}]}}

        group = SC.Group([("datastore|totalReadLatency_average", "데이터스토어 읽기 지연", "ms", True),
                          ("datastore|totalWriteLatency_average", "데이터스토어 쓰기 지연", "ms", True)])
        group.lead = "데이터스토어 읽기 지연"
        lines, dropped = asyncio.run(SC._span_lines(Svc(), {"id": "h", "name": "esx09"}, group, 0, 10000))
        self.assertEqual([label for label, _pts in lines], ["데이터스토어 읽기 지연 (물리 디스크 기준)"])
        self.assertTrue(dropped and dropped[0].startswith("데이터스토어 쓰기 지연("), dropped)

    def test_the_onset_answer_names_a_physical_disk_row_too(self):
        # 변화점 찾기(_find_onset)의 행도 같은 라벨 / the onset search's rows carry the same label
        # 변화가 마지막 24시간 밖이어야 30일 탐색이 찾는다 / the search skips the last 24 hours
        reply = run(lab_service(self.PhysicalDiskHost(onset=ONSET - 3 * 24 * HOUR)).query(
            "esx09 언제부터 느려졌는지 모르겠어"))["reply"]
        self.assertIn("데이터스토어 읽기 지연 (물리 디스크 기준)", reply)
        self.assertNotRegex(reply, r"데이터스토어 읽기 지연(?! \(물리 디스크 기준\))")

    def test_a_blind_suspected_layer_in_the_onset_search_asks_nothing_more(self):
        # #391 M8 의 변화점 찾기 쪽 / the onset-search side of #391 M8
        client = self.NoDisk()
        out = run(lab_service(client).query("db-01 디스크 문제로 느려진 것 같아. 언제부터인지 모르겠어"))
        self.assertNotIn("지난 7일 디스크 지연 추이", " ".join(out.get("next") or []))
        base = self.NoDisk()
        run(lab_service(base).query("db-01 언제부터 느려졌는지 모르겠어"))
        posts = lambda c: [u for m, u in c.calls if m == "POST" and "stats/query" in u]
        self.assertLessEqual(len(posts(client)), len(posts(base)))

    class IopsOnly(LabClient):
        # 디스크 층에서 IOPS 만 읽힌다 / only the disk layer's IOPS are readable
        KEYS = dict({k: v for k, v in LabClient.KEYS.items()
                     if not (k.startswith("datastore|") or "Latency" in k)},
                    **{"virtualDisk|numberReadAveraged_average": lambda d, t: 50.0,
                       "virtualDisk|numberWriteAveraged_average": lambda d, t: 30.0})

    def test_a_partly_read_suspected_layer_names_what_it_could_not_read(self):
        # #391 M9: IOPS 만 읽혔는데 "디스크·데이터스토어 지표는 평소 범위" -- 물은 레이턴시는 못 읽었다.
        # #391 M9: with only IOPS read the layer was called "baseline" while the latency asked about was never read.
        for q in ("db-01 데이터스토어 레이턴시 때문에 느려진 것 같아. 어제 15시부터.",
                  "db-01 디스크 문제로 느려진 것 같아. 언제부터인지 모르겠어"):
            with self.subTest(q=q):
                line = next(ln for ln in run(lab_service(self.IopsOnly()).query(q))["reply"].splitlines()
                            if ln.startswith("의심한"))
                self.assertNotIn("디스크·데이터스토어 지표는 평소 범위", line)
                self.assertIn("읽은 디스크·데이터스토어 지표만 변화 없음", line)
                self.assertIn("이 층 2개는 읽지 못해 판정 밖(not read, 아래)", line)

    class AllNet(LabClient):
        KEYS = dict(LabClient.KEYS, **{"net|droppedRx_summation": lambda d, t: 0.0,
                                       "net|droppedTx_summation": lambda d, t: 0.0})

    def test_a_fully_read_quiet_layer_still_says_baseline(self):
        out = run(lab_service(self.AllNet()).query("db-01 네트워크 문제로 느려진 것 같아. 어제 15시부터."))
        line = next(ln for ln in out["reply"].splitlines() if ln.startswith("의심한"))
        self.assertNotIn("읽지 못한 지표", line, line)
        self.assertIn("네트워크 지표는 평소 범위", line)

    def test_a_layer_change_with_an_unread_metric_keeps_its_change_chart(self):
        # M9 QA M-1: 판정 줄에 못 읽은 이름을 다시 적었더니 길어져 변화 그래프가 칩으로 밀려났다.
        # M9 QA M-1: repeating the unread names on the line pushed the change chart out to a chip.
        out = run(lab_service(LabClient()).query("db-01 디스크 문제로 느려진 것 같아. 어제 15시부터."))
        self.assertEqual(out["reply"].count("```mermaid"), 1, out.get("next"))
        self.assertLessEqual(wire_len(out), 2_800)

    class ShortDisk(LabClient):
        # 디스크 지연 계열이 최근 3일뿐인 VM(새로 만든 VM) / a VM whose disk latency series is three days long
        async def send(self, prepared):
            status, body, hdr = await super().send(prepared)
            if prepared.method == "POST":
                for v in body.get("values", []):
                    for st in v["stat-list"]["stat"]:
                        if st["statKey"]["key"].startswith("virtualDisk|"):
                            keep = [i for i, t in enumerate(st["timestamps"]) if t >= NOW - 3 * 86400000]
                            st["timestamps"] = [st["timestamps"][i] for i in keep]
                            st["data"] = [st["data"][i] for i in keep]
            return status, body, hdr

    def test_a_series_too_short_to_search_is_not_read_as_baseline(self):
        # M9 QA M-2: 8일보다 짧은 계열은 변화점을 찾지 않는데 "읽음" 으로 세어 "평소 범위" 라고 했다.
        # M9 QA M-2: a series too short to search counted as read and the layer was called "baseline".
        out = run(lab_service(self.ShortDisk()).query("db-01 디스크 문제로 느려진 것 같아. 언제부터인지 모르겠어"))
        line = next(ln for ln in out["reply"].splitlines() if ln.startswith("의심한"))
        self.assertNotIn("지표는 평소 범위", line)
        self.assertIn("기준선 표본 부족", out["reply"])

    class StoppedDisk(LabClient):
        # 디스크 층 수집이 3일 전에 멈춘 VM / a VM whose disk-layer collection stopped three days ago
        async def send(self, prepared):
            status, body, hdr = await super().send(prepared)
            if prepared.method == "POST":
                for v in body.get("values", []):
                    for st in v["stat-list"]["stat"]:
                        if st["statKey"]["key"].startswith("virtualDisk|"):
                            keep = [i for i, t in enumerate(st["timestamps"]) if t < NOW - 3 * 86400000]
                            st["timestamps"] = [st["timestamps"][i] for i in keep]
                            st["data"] = [st["data"][i] for i in keep]
            return status, body, hdr

    def test_a_series_that_stopped_is_not_read_as_baseline(self):
        # M9 QA 2회차: 끝이 끊긴 계열을 "읽음" 으로 세어 수집이 멈춘 바로 그때 "평소 범위" 라고 했다.
        # M9 QA round 2: a stopped series counted as read and the layer was "baseline" right when collection stopped.
        out = run(lab_service(self.StoppedDisk()).query("db-01 디스크 문제로 느려진 것 같아. 언제부터인지 모르겠어"))
        line = next(ln for ln in out["reply"].splitlines() if ln.startswith("의심한"))
        self.assertNotIn("지표는 평소 범위", line)
        self.assertIn("일 점 없음)", out["reply"])

    def test_a_quiet_layer_with_a_change_elsewhere_stays_under_the_cap_at_every_cap(self):
        # M9 QA 3회차 H-1: 7일 그래프 시험본이 다른 층의 칩 없이 길이를 쟀고, 그 뒤 칩이 붙어 2818 이 나갔다.
        # M9 QA round 3 H-1: the week-chart trial was measured without the other layer's chip, then 2818 went out.
        # 1500 은 뺀다 -- 그래프 없는 표 답 자체가 main 에서도 1516 으로 넘는다(기존, 후속 이슈).
        # 1500 is left out: the chartless table answer is over it on main too (1516; existing, follow-up).
        for cap in (2_000, 2_200, 2_400, 2_600, 2_800):
            for q in ("db-01 CPU 문제로 느려진 것 같아. 어제 15시부터.", "db-01 메모리 문제로 느려진 것 같아. 어제 15시부터.",
                      "db-01 네트워크 문제로 느려진 것 같아. 어제 15시부터."):
                with self.subTest(cap=cap, q=q):
                    svc = lab(cap=cap)
                    self.assertLessEqual(wire_len(run(svc.query(q))), cap)

    class StoppedAfterT(LabClient):
        # T 한 시간 뒤 디스크 층 수집이 멈춤 / disk-layer collection stops an hour after T
        async def send(self, prepared):
            status, body, hdr = await super().send(prepared)
            if prepared.method == "POST":
                for v in body.get("values", []):
                    for st in v["stat-list"]["stat"]:
                        if st["statKey"]["key"].startswith("virtualDisk|"):
                            keep = [i for i, t in enumerate(st["timestamps"]) if t < ONSET + 2 * HOUR]
                            st["timestamps"] = [st["timestamps"][i] for i in keep]
                            st["data"] = [st["data"][i] for i in keep]
            return status, body, hdr

    def test_a_series_that_stopped_after_t_is_not_read_as_baseline(self):
        # M9 QA 3회차 M-1: T 비교 경로는 끊긴 계열을 "평소 범위" 로 판정했다(탐색 경로와 같은 규칙으로).
        # M9 QA round 3 M-1: the T comparison judged a stopped series "baseline" (now the search path's rule).
        out = run(lab_service(self.StoppedAfterT()).query("db-01 디스크 문제로 느려진 것 같아. 어제 15시부터."))
        line = next(ln for ln in out["reply"].splitlines() if ln.startswith("의심한"))
        self.assertNotIn("지표는 평소 범위", line)
        self.assertIn("시간 점 없음)", out["reply"])

    def test_the_onset_search_verdict_names_the_last_day_it_does_not_search(self):
        # M9 QA M-3: 마지막 24시간의 급증은 그래프에 보이는데 판정 줄은 "변화 없음" 이었다 -- 범위를 적는다.
        # M9 QA M-3: the chart showed a jump in the last 24 hours the line called "no change"; the range is named.
        out = run(lab_service(LabClient()).query("db-01 디스크 문제로 느려진 것 같아. 언제부터인지 모르겠어"))
        line = next(ln for ln in out["reply"].splitlines() if ln.startswith("의심한"))
        self.assertIn("지난 30일(마지막 24시간 제외)", line)

    def test_a_blind_onset_search_is_no_verdict_not_no_change(self):
        out = run(lab_service(self.Blind()).query("db-01 언제부터 느려졌는지 모르겠어"))
        self.assertIn("변화점을 찾을 수 없음", out["reply"])
        self.assertNotIn("변화점 없음(no change point", out["reply"])

    def test_a_quiet_month_names_the_seven_day_blind_spot(self):
        out = run(lab_service(self.Flat()).query("db-01 언제부터 느려졌는지 모르겠어"))
        self.assertIn("변화점 없음", out["reply"])
        self.assertIn("창의 처음 7일", out["reply"])            # #339 1-6

    def test_a_readable_change_still_reads_as_before(self):
        out = run(lab_service(LabClient()).query("db-01 어제 15시부터 느려졌어"))
        self.assertIn("달라진 지표(changed)", out["reply"])


class TestAlternateStatKeyNames336(unittest.TestCase):
    """#336 (B, 158 statkeys; 관리자 159 교차 확인): 느려짐 분석 키 23개 중 10개가 9.1.1 랩에 없고 다른 이름으로 있다.
    두 이름을 한 호출에 넣고, 돌아온 대체 이름은 표의 이름으로 접는다 -- 호출 수는 그대로다."""

    def test_the_lab_name_is_asked_too_and_folds_onto_the_table_name(self):
        # 랩처럼 virtualDisk|totalReadLatency_average 는 없고 Aggregate 이름만 있다.
        client = LabClient()
        fn = client.keys.pop(READ_LATENCY)
        client.keys["virtualDisk:Aggregate of all instances|totalReadLatency_average"] = fn
        svc = lab_service(client)
        out = run(svc.query("db-01 어제 15시부터 느려졌어"))
        body = client.bodies[0]
        self.assertIn(READ_LATENCY, body["statKey"])
        self.assertIn("virtualDisk:Aggregate of all instances|totalReadLatency_average", body["statKey"])
        # 호출 수는 전과 같다: 비교 한 번(+ 그래프용 호출). 대체 이름을 따로 묻지 않는다.
        posts = [c for c in client.calls if c[0] == "POST"]
        self.assertLessEqual(len(posts), 3, posts)
        reply = out["reply"]
        self.assertIn("| 디스크 읽기 지연 |", reply)                          # 표의 이름으로
        self.assertNotIn("Aggregate", reply)
        self.assertNotIn("디스크 읽기 지연, ", reply.split("읽지 못함(not read):")[-1] if "읽지 못함" in reply else "")

    def test_the_primary_name_wins_when_both_come_back(self):
        client = LabClient()
        client.keys["virtualDisk:Aggregate of all instances|totalReadLatency_average"] = lambda d, t: 999.0
        svc = lab_service(client)
        out = run(svc.query("db-01 어제 15시부터 느려졌어"))
        self.assertNotIn("999", out["reply"])


class TestFlatBaselineIsNotAChange389(unittest.TestCase):
    """#389 (소유자 리뷰 11-09): σ=0 인 지표(소수 둘째 자리까지 상수인 메모리 사용률)는 0.05 차이도 "달라짐" 이 되어
    머리줄이 "메모리 사용률 40.00 % → 40.05 % (같음)" 으로 자기모순이었고, 점 1개로 "80% 이상" 을 말했으며,
    30일 탐색은 0.002 의 계단을 변화점으로 잡았다.
    A flat metric flagged a 0.05 difference ("40.00 → 40.05 (same)"), one point claimed "80% or more", and the
    onset search caught a 0.002 step (#389)."""

    def test_a_hair_above_a_flat_baseline_stays_in_range(self):
        svc = lab(extra={"mem|usage_average": lambda d, t: 40.05 if t >= ONSET else 40.0})
        out = run(svc.query("db-01 어제 15시부터 느려졌어"))
        self.assertNotIn("메모리 사용률 40.00 % → 40.05 %", out["reply"])
        self.assertRegex(out["reply"], r"\| 메모리 사용률 \| 40\.00 % \| 40\.05 % \| 같음 \| 평소 범위")
        self.assertIn("디스크 읽기 지연", out["data"]["changed"])          # 진짜 변화는 그대로 / the real change stays

    def test_one_point_after_t_says_so(self):
        out = run(lab().query("db-01 1시간 전부터 느려졌어"))
        self.assertRegex(out["reply"], r"판정 보류\(점 [12]개, 3개 이상 필요\)")

    def test_one_or_two_points_after_t_hold_the_verdict(self):
        # #391 M11: "(점 1개 기준)" 을 붙여도 점 1개로 "달라짐, 항상(80% 이상)" 판정이 나갔다 -- 판정하지 않는다.
        # 값은 읽었으니 "읽지 못함"·"수집 상태부터 볼 것" 이 아니다(QA on #873) -- 행·그래프·다시 묻는 칩이 남는다.
        # #391 M11: one point still went out as "changed, always". The value was read, so it is not "not read" nor
        # "check collection first" (QA on #873): the row, the chart and a chip to ask again stay.
        for hours, q in ((1, "db-01 1시간 전부터 느려졌어"), (2, "db-01 2시간 전부터 느려졌어"),
                         (1, "db-01 디스크가 1시간 전부터 느려")):
            with self.subTest(q=q):
                out = run(lab(onset=NOW - hours * HOUR).query(q))
                reply = out["reply"]
                self.assertRegex(reply, r"\| 디스크 읽기 지연 \|[^\n]*\| 판정 보류\(점 [12]개")
                self.assertNotIn("달라진 지표(changed)", reply)
                self.assertNotIn("수집 상태부터", reply)
                self.assertNotIn("그 층 지표를 읽지 못함", reply)
                self.assertNotIn("디스크 읽기 지연(", reply.split("읽지 못함(not read)")[-1] if "읽지 못함(not read)" in reply else "")
                self.assertIn("판정 보류(held)", reply)
                self.assertIn("```mermaid", reply)                     # the T±2h chart stays
                self.assertIn("이후 예문의 시각으로 다시 물을 것", reply)
                self.assertRegex(reply, r'예: "db-01 10월 27일 1[12]시부터 느려"')   # QA round 4: an absolute sentence
                self.assertNotIn("6시간 전부터", " ".join(out.get("next") or []) + reply)   # QA round 3: not earlier
                self.assertIn("디스크 지연", " ".join(out["next"]))
        # 점이 셋이면 판정한다 / three points are judged
        reply = run(lab(onset=NOW - 4 * HOUR).query("db-01 4시간 전부터 느려졌어"))["reply"]
        self.assertIn("달라진 지표(changed): 디스크 읽기 지연", reply)

    class OneGap(LabClient):
        # T+1시간 점이 빠진 키들 -- 같은 onset 에서 일부 지표만 점 2개(판정 보류) / some keys miss T+1h: held beside judged
        def __init__(self, drop, **kw):
            super().__init__(**kw)
            self.drop = drop

        async def send(self, prepared):
            status, body, head = await super().send(prepared)
            for value in (body.get("values") or []) if isinstance(body, dict) else []:
                for stat in value["stat-list"]["stat"]:
                    stamps = stat["timestamps"]
                    if stat["statKey"]["key"] in self.drop and len(stamps) > 1 and stamps[1] - stamps[0] == HOUR:
                        pairs = [(t, x) for t, x in zip(stamps, stat["data"]) if t != self.onset + HOUR]
                        stat["timestamps"], stat["data"] = [t for t, _ in pairs], [x for _, x in pairs]
            return status, body, head

    READ = ("virtualDisk:Aggregate of all instances|totalReadLatency_average", READ_LATENCY)

    def test_a_partly_held_suspected_layer_does_not_say_no_change(self):
        # QA 2회차 on #873: 디스크 읽기 지연만 보류인데 층 줄이 "변화 없음" 이라 하고 7일 그래프 쪽으로 갔다.
        # Round 2: with only the read latency held the layer line said "no change" and took the 7-day path.
        reply = run(lab_service(self.OneGap(self.READ, onset=NOW - 3 * HOUR)).query(
            "db-01 디스크가 3시간 전부터 느려"))["reply"]
        line = next(ln for ln in reply.splitlines() if ln.startswith("의심한"))
        self.assertIn("판정 보류(held) -- 디스크 읽기 지연", line)
        self.assertNotIn("읽은 디스크·데이터스토어 지표만 변화 없음", line)
        self.assertNotIn("최근 7일", line)

    def test_held_rows_beside_a_change_stay_under_the_smallest_cap(self):
        # QA 2회차: 의심 층 보류 행 둘을 지켰더니 상한 1,000 에서 1,002 / keeping the layer's two held rows gave 1,002
        from product_mcp.tools import wire_len
        svc = lab_service(self.OneGap(("cpu|readyPct", "cpu|usage_average"), onset=NOW - 3 * HOUR))
        svc.config.max_response_chars = 1000
        out = run(svc.query("db-01 CPU 가 3시간 전부터 느려"))
        self.assertLessEqual(wire_len(out), 1000)
        self.assertIn("판정 보류(held) -- CPU ready, CPU 사용률", out["reply"])

    def test_a_held_metric_outside_the_suspected_layer_is_named(self):
        # QA 3회차 P3: CPU 를 의심했는데 디스크 지연이 보류면 그 이름이 판정 줄·요약 어디에도 없었다.
        # Round 3 P3: with CPU suspected and disk latency held, the held name was nowhere in the verdict lines.
        drop = self.READ + ("virtualDisk|totalWriteLatency_average",
                            "virtualDisk:Aggregate of all instances|totalWriteLatency_average")
        reply = run(lab_service(self.OneGap(drop, onset=NOW - 3 * HOUR)).query("db-01 CPU 가 3시간 전부터 느려"))["reply"]
        self.assertIn("판정 보류(점 부족): 디스크 읽기 지연", reply)

    def test_a_held_answer_stays_under_the_smallest_cap(self):
        # QA 4회차: 다시 묻는 예문이 붙은 요약이 상한 1,000 을 넘었다(1,018) / the summary with its example broke 1,000
        from product_mcp.tools import wire_len
        for hours, q in ((1, "db-01 디스크가 1시간 전부터 느려"), (2, "db-01 CPU 가 2시간 전부터 느려"),
                         (1, "db-01 1시간 전부터 느려졌어")):
            for cap in (1000, 1500):
                with self.subTest(q=q, cap=cap):
                    out = run(lab(onset=NOW - hours * HOUR, cap=cap).query(q))
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertIn("예문의 시각으로 다시 물을 것", out["reply"])

    def test_the_held_example_asked_later_is_judged_even_off_the_hour(self):
        # QA 5회차: 11:30 시작에 예문이 "11시부터" 라 3시간 뒤 그대로 물으면 10배가 "평소 범위" 였다 -- 다음 정시로 올린다.
        # Round 5: an 11:30 onset got "11시부터", which three hours later read a 10x change as baseline: round up.
        import re
        for onset in (NOW - HOUR, NOW - 90 * 60000):
            with self.subTest(onset=onset):
                reply = run(lab(onset=onset).query("db-01 90분 전부터 느려졌어" if onset % HOUR else
                                                    "db-01 1시간 전부터 느려졌어"))["reply"]
                example = re.search(r'예: "(db-01 [^"]+)"', reply).group(1)
                later = NOW + 3 * HOUR                   # after the "ready" time the answer names
                with mock.patch("product_mcp.slowdown.time.time", return_value=later / 1000.0), \
                        mock.patch("product_mcp.slowchart.time.time", return_value=later / 1000.0):
                    again = asyncio.run(lab(onset=onset).query(example))["reply"]
                self.assertIn("달라진 지표(changed): 디스크 읽기 지연", again, example)

    def test_a_held_suspected_layer_is_neither_quiet_nor_unread(self):
        reply = run(lab(onset=NOW - HOUR).query("db-01 디스크가 1시간 전부터 느려"))["reply"]
        first = next(ln for ln in reply.splitlines() if ln.startswith("의심한"))
        self.assertIn("판정 보류", first)
        self.assertNotIn("변화 없음", first)

    def test_no_alternate_name_the_lab_never_answered_is_asked(self):
        # #391 M10: 근거 없던 둘째 대체 이름 -- 159(11-07)에서 대체 이름을 다 물어도 읽히지 않았다.
        # #391 M10: guessed second alternates that 159 never answered (11-07).
        from product_mcp import slowdown as S
        asked = {name for names in S.ALT_KEYS.values() for name in names}
        self.assertNotIn("mem|balloon_average", asked)
        self.assertNotIn("net|droppedRx", asked)

    def test_the_onset_ask_back_offers_no_sentence_it_cannot_judge(self):
        # 되묻기 칩이 "1시간 전부터"(점 1개)를 권했다(#391 M11) / the ask-back chip offered a one-point sentence
        out = run(lab().query("db-01 느려졌어"))
        said = " ".join(out.get("next") or []) + out.get("suggested_reply", "")
        self.assertNotIn("1시간 전부터", said)
        self.assertNotIn("2시간 전부터", said)

    def test_a_hair_step_in_a_flat_month_is_no_change_point(self):
        class Hair(LabClient):
            KEYS = {k: (lambda d, t: 10.002 if t >= EIGHT_DAYS_AGO else 10.0) for k in LabClient.KEYS}
        out = run(lab_service(Hair()).query("db-01 언제부터 느려졌는지 모르겠어"))
        self.assertIn("변화점 없음", out["reply"])
        self.assertNotIn("달라진 것으로 보입니다", out["reply"])


class TestTheLastRungs956(unittest.TestCase):
    """#956 O-35: with many changed metrics the answer broke the cap after every rung. The text rungs come after the
    chips; changed rows are never folded away (#975 review P1: a folded changed row lost its verdict)."""

    @staticmethod
    def answer(n=12):
        reply = ("head\n\nverdict\n\n지표(Metrics):\n\n| 지표(Metric) | a | b |\n|---|---|---|\n"
                 + "\n".join(f"| metric-{i} 사용률 | 1 | {'x' * 40} |" for i in range(n))
                 + "\n\n" + slowdown.DEFINITION + " " + slowdown.FLOOR_REMARK)
        return {"status": "ok", "reply": reply, "note": "long " * 40, "data": {"a": 1},
                "next": ["esx08 느려진 원인 분석 아주 긴 칩 문장입니다 정말로", "esx08 알림 보여줘"]}

    def test_after_the_chips_the_definition_goes_short_then_the_remark_goes(self):
        from product_mcp.tools import wire_len
        whole = self.answer()
        no_chips = dict(whole, data=None, note=slowdown.SHORT_NOTE)
        no_chips.pop("data")
        no_chips.pop("next")
        short = dict(no_chips, reply=no_chips["reply"].replace(slowdown.DEFINITION, slowdown.SHORT_DEFINITION))
        out = slowdown.tighten(json.loads(json.dumps(whole)), wire_len(short))
        self.assertNotIn("next", out)
        self.assertIn(slowdown.SHORT_DEFINITION, out["reply"])
        self.assertIn(slowdown.FLOOR_REMARK, out["reply"])               # stopped as soon as it fit
        out = slowdown.tighten(json.loads(json.dumps(whole)), wire_len(short) - 10)
        self.assertNotIn(slowdown.FLOOR_REMARK, out["reply"])

    def test_no_row_is_ever_taken_out_of_the_table(self):
        out = slowdown.tighten(self.answer(), 300)
        for i in range(12):
            self.assertIn(f"| metric-{i} 사용률 |", out["reply"])
        self.assertNotIn("표에 싣지 못한", out["reply"])


class TestTheLadderTakesOnlyWhatItMust956(unittest.TestCase):
    """#956 O-37: nothing held the slowdown ladder to minimality -- an answer that fits keeps its data, note and chips."""

    def test_an_answer_that_fits_is_not_touched(self):
        out = TestTheLastRungs956.answer(3)
        before = json.loads(json.dumps(out))
        self.assertEqual(slowdown.tighten(out, 10_000), before)

    def test_each_rung_stops_as_soon_as_the_answer_fits(self):
        from product_mcp.tools import wire_len
        whole = TestTheLastRungs956.answer(3)
        no_data = dict(whole)
        no_data.pop("data")
        out = slowdown.tighten(json.loads(json.dumps(whole)), wire_len(no_data))
        self.assertNotIn("data", out)
        self.assertEqual(out["note"], whole["note"])                  # the note rung did not run
        self.assertEqual(out["next"], whole["next"])                  # nor the chip rung
        self.assertIn(slowdown.DEFINITION, out["reply"])               # nor the text rung


class TestTheHostCpuRowReadsCapacityUsage992(unittest.TestCase):
    """#992 (admin decision 12-09, O-33): the slowdown table read host CPU as (DEP) Usage while trend, heatmap and
    capacity read Capacity Usage -- esx09 on 158 was 33% here and 66% there."""

    def _read(self, answered):
        import asyncio

        from product_mcp import slowdown
        asked = []

        class Svc:
            async def invoke_api(self, _op, body=None, budget=0):
                asked.extend(body["statKey"])
                return {"data": {"values": [{"stat-list": {"stat": [
                    {"statKey": {"key": k}, "timestamps": [1, 2], "data": v} for k, v in answered.items()]}}]}}
        got = asyncio.run(slowdown._series(Svc(), "h", slowdown.HOST_KEYS, 0, 9, 1))
        return asked, got

    def test_the_host_row_is_capacity_usage_with_dep_as_the_alternate(self):
        from product_mcp import slowdown
        self.assertEqual(slowdown.HOST_KEYS[0][:2], ("cpu|capacity_usagepct_average", "CPU 사용률"))
        self.assertEqual(slowdown.VM_KEYS[2][0], "cpu|usage_average")          # VMs keep (DEP) Usage
        asked, got = self._read({"cpu|capacity_usagepct_average": [66.0, 67.0], "cpu|usage_average": [33.0, 34.0]})
        self.assertIn("cpu|usage_average", asked)
        self.assertEqual([v for _t, v in got["cpu|capacity_usagepct_average"]], [66.0, 67.0])
        self.assertNotIn("cpu|usage_average", got)

    def test_a_host_without_capacity_usage_reads_dep_in_its_place(self):
        _asked, got = self._read({"cpu|usage_average": [33.0, 34.0]})
        self.assertEqual([v for _t, v in got["cpu|capacity_usagepct_average"]], [33.0, 34.0])

    def test_an_alternate_asked_as_a_primary_is_not_folded(self):
        # The heatmap asks both CPU keys itself and picks one by kind.
        import asyncio

        from product_mcp import slowdown

        class Svc:
            async def invoke_api(self, _op, body=None, budget=0):
                return {"data": {"values": [{"stat-list": {"stat": [
                    {"statKey": {"key": "cpu|usage_average"}, "timestamps": [1], "data": [33.0]}]}}]}}
        keys = [("cpu|usage_average", "CPU 사용률", "%", True), ("cpu|capacity_usagepct_average", "CPU 사용률", "%", True)]
        got = asyncio.run(slowdown._series(Svc(), "v", keys, 0, 9, 1))
        self.assertIn("cpu|usage_average", got)
        self.assertNotIn("cpu|capacity_usagepct_average", got)


if __name__ == "__main__":
    unittest.main()
