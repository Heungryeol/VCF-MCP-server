"""Admin decision 2026-12-22: "지난주" is last Monday 00:00 to this Monday 00:00, "이번 주" this Monday 00:00 to now (KST).

The lab here answers for whatever window it is asked: a value of 10 before last week, 20 in last week and 40 in this week,
so an average names the week it was read over, and one alert starts in each of the three.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp.tools import ToolService, wire_len                   # noqa: E402
from product_mcp import paging, slowdown, trend, weekspan              # noqa: E402
from test_slowdown import lab_service                          # noqa: E402

KST = dt.timezone(dt.timedelta(hours=9))
HOUR, DAY = 3_600_000, 86_400_000


def at(text: str) -> int:
    return int(dt.datetime.fromisoformat(text).replace(tzinfo=KST).timestamp() * 1000)


TUESDAY = at("2026-12-22T14:00")
MONDAY = at("2026-12-21T00:00")
LAST_MONDAY = at("2026-12-14T00:00")


class WeekLab:
    OBJ = {"c1": ("ks-mgmt-cl01", "ClusterComputeResource"), "h8": ("esx08.rainbow.lab", "HostSystem"),
           "h9": ("esx09.rainbow.lab", "HostSystem"), "v1": ("db-01", "VirtualMachine"), "v2": ("web-01", "VirtualMachine")}

    def __init__(self, now: int):
        self.now, self.windows, self.alert_ranges = now, [], []
        days = (now + 9 * HOUR) // DAY
        self.monday = (days - (days + 3) % 7) * DAY - 9 * HOUR          # epoch day 0 was a Thursday

    def value(self, t: int, rid: str) -> float:
        base = 40.0 if t >= self.monday else 20.0 if t >= self.monday - 7 * DAY else 10.0
        return base + (1.0 if rid in ("h9", "v2") else 0.0)

    def stats(self, rid, keys, begin, end, unit, n):
        self.windows.append((begin, end))
        step = {"MINUTES": 60_000, "HOURS": HOUR, "DAYS": DAY, "WEEKS": 7 * DAY}.get(unit, 300_000) * n
        ts = [t for t in range(begin - begin % step + step, min(end, self.now) + 1, step) if t - step >= begin]
        return {"resourceId": rid, "stat-list": {"stat": [
            {"statKey": {"key": k}, "timestamps": ts, "data": [self.value(t - step, rid) for t in ts]}
            for k in keys if "cpu" in k or "mem" in k]}}

    async def send(self, prepared):
        url, q = str(prepared.url), prepared.query or {}

        def one(key, default=None):
            v = q.get(key, default)
            return v[0] if isinstance(v, list) and v else v
        if prepared.method == "GET":
            m = re.search(r"/resources/([^/?]+)/stats", url)
            if m:
                return 200, {"values": [self.stats(m.group(1), q["statKey"], int(one("begin")), int(one("end")),
                                                   one("intervalType"), int(one("intervalQuantifier", 1)))]}, {}
            name, kind = str(one("name") or "").lower(), one("resourceKind")
            if "/resources" not in url or "/relationships" in url or not (name or kind):
                return 200, {"resourceList": []}, {}
            return 200, {"resourceList": [
                {"identifier": rid, "resourceKey": {"name": n, "resourceKindKey": k, "adapterKindKey": "VMWARE"}}
                for rid, (n, k) in self.OBJ.items() if name in n and kind in (None, k)]}, {}
        body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else (prepared.body or {})
        if "/alerts" in url:
            r = body.get("startTimeRange") or {"startTime": 0, "endTime": self.now}
            self.alert_ranges.append((r["startTime"], r["endTime"]))
            rows = [{"alertId": f"a{i}", "alertDefinitionName": n, "alertLevel": "WARNING", "status": "CANCELED",
                     "resourceId": "h8", "startTimeUTC": t, "cancelTimeUTC": t + 60_000}
                    for i, (n, t) in enumerate((("older alert", self.monday - 8 * DAY), ("last week alert", self.monday - 6 * DAY),
                                                ("this week alert", self.monday + HOUR)))
                    if r["startTime"] <= t <= r["endTime"] and t <= self.now]
            return 200, {"alerts": rows}, {}
        if "statKey" in body:
            return 200, {"values": [self.stats(rid, body["statKey"], body["begin"], body["end"], body.get("intervalType"),
                                               body.get("intervalQuantifier") or 1) for rid in body["resourceId"]]}, {}
        return 200, {}, {}

    async def health(self):
        return {"reachable": True}


def ask(question: str, now: int = TUESDAY, name: str = ""):
    client = WeekLab(now)
    svc = lab_service(client)
    with mock.patch("time.time", return_value=now / 1000.0):
        out = asyncio.run(svc.query(question, name=name))
    return (out.get("reply") or out.get("suggested_reply") or json.dumps(out, ensure_ascii=False, default=str)), client


def read(question: str, now: str = "2026-12-22T14:00"):
    return lab_service(WeekLab(TUESDAY))._parse_time_range(question, now_ms=at(now))


class TestTheWindow(unittest.TestCase):
    def test_every_way_of_saying_last_week_and_this_week(self):
        for q in ("지난주 알림", "지난 주 알림", "저번주 알림", "저번 주 알림", "지난주에 알림", "지난 주간 알림", "지난주기준 CPU",
                  "last week alerts", "Last Week alerts", "esx08 지난주 CPU"):
            self.assertEqual(read(q), (LAST_MONDAY, MONDAY), q)
        for q in ("이번주 알림", "이번 주 알림", "금주 알림", "금주의 알림", "이번 주부터 알림", "this week alerts", "This Week alerts"):
            self.assertEqual(read(q), (MONDAY, TUESDAY), q)

    def test_lengths_days_and_weekends_stay(self):
        week = (TUESDAY - 7 * DAY, TUESDAY)
        for q in ("지난 7일 알림", "최근 일주일 알림", "일주일 알림", "지난 1주 알림", "지난 한 주 알림", "past week alerts", "last 7 days alerts",
                  "지지난주 알림", "지난 주요 알림", "이번 주요 알림", "last weekend alerts", "this weekend alerts",
                  "alerts in the last week", "alerts over the last week", "alerts during the last week", "for the last week alerts", "within the last week alerts"):
            self.assertEqual(read(q), week, q)
        for q in ("alerts in last week's report", "alerts in the last week's report", "alerts in last week"):
            self.assertEqual(read(q), (LAST_MONDAY, MONDAY), q)
        self.assertEqual(read("지난주 수요일 알림"), (at("2026-12-16T00:00"), at("2026-12-17T00:00")))
        self.assertEqual(read("이번 주 월요일 알림"), (MONDAY, MONDAY + DAY))
        self.assertEqual(read("지난 주말 알림"), (at("2026-12-19T00:00"), MONDAY))

    def test_open_ended_and_two_weeks_reach_now(self):
        for q in ("지난주부터 알림", "지난주 이후 알림", "since last week alerts", "지난주와 이번 주 알림", "지난주 아니면 이번 주 알림", "지난주부터 이번 주까지 알림"):
            self.assertEqual(read(q), (LAST_MONDAY, TUESDAY), q)
        self.assertEqual(read("지난주부터 어제까지 알림"), (LAST_MONDAY, TUESDAY - 14 * HOUR))

    def test_two_days_and_how_often(self):
        # #1170 Q-8, Q-9. Not the other day at once, or a clock, a range or a third day beside them: as it was.
        yesterday, today = at("2026-12-21T00:00"), at("2026-12-22T00:00")
        for q in ("어제 말고 오늘 알림", "어제가 아니라 오늘 알림", "esx08 어제 말고 오늘 CPU 사용률"):
            self.assertEqual(read(q), (today, TUESDAY), q)
        for q in ("오늘 말고 어제 알림", "오늘이 아니라 어제 알림", "오늘은 빼고 어제 알림"):
            self.assertEqual(read(q), (yesterday, today), q)
        for q in ("어제 아니면 오늘 알림", "오늘 아니면 어제 알림", "어제부터 오늘까지 알림", "어제 오늘 알림", "어제 대비 오늘 알림", "어제와 오늘 비교 알림",
                  "어제 말고도 오늘 알림", "어제 말고 오늘부터 알림", "어제 말고 오늘과 비교 알림"):
            self.assertEqual(read(q), (yesterday, TUESDAY), q)
        for q in ("그제 말고 어제 알림", "그저께가 아니라 어제 알림"):
            self.assertEqual(read(q), (yesterday, today), q)
        self.assertEqual(read("그제 말고 오늘 알림"), (today, TUESDAY))
        self.assertEqual(read("어제 말고 그제 알림"), (yesterday - DAY, yesterday))
        for q in ("엊그제 말고 어제 알림", "그제 말고 어제 오후 알림"):
            self.assertEqual(read(q), (yesterday - DAY, today), q)
        self.assertEqual(read("그제, 어제 말고 오늘 알림"), (yesterday - DAY, today))
        self.assertEqual(read("어제 말고 오늘 9시부터 알림"), (yesterday, today + 9 * HOUR))
        # An hour is of the day that is kept (sentence QA of 725d5b1f, 12-25): it was yesterday up to that hour.
        self.assertEqual(read("어제 말고 오늘 9시 알림"), (today + 9 * HOUR, TUESDAY))
        self.assertEqual(read("오늘 말고 어제 오후 알림"), read("오늘 말고 어제 12시부터 어제 24시까지 알림"))
        for q in ("이틀에 한 번 알림", "이틀에 한번씩 알림", "사흘마다 알림", "한 달에 두세 번 알림", "이틀 간격으로 알림"):
            self.assertIsNone(read(q), q)
        for q in ("지난 이틀 동안 한 번이라도 알림", "최근 이틀에 5번 알림", "이틀 동안 알림", "이틀에 걸쳐 알림"):
            self.assertEqual(read(q), (TUESDAY - 2 * DAY, TUESDAY), q)

    def test_since_a_day_is_up_to_now(self):
        yesterday, today = at("2026-12-21T00:00"), at("2026-12-22T00:00")
        for q in ("어제부터 알림", "어제부터 지금까지 알림", "어제부터 현재까지 알림", "어제 이후 발생한 알림", "어제 이후로 알림", "esx08 어제부터 CPU 사용률",
                  "alerts since yesterday", "since yesterday alerts", "alerts since yesterday until now",
                  "alerts from yesterday until now", "alerts from yesterday to today", "오늘과 어제 알림", "오늘 어제 알림"):
            self.assertEqual(read(q), (yesterday, TUESDAY), q)
        self.assertEqual(read("그제부터 알림"), (yesterday - DAY, TUESDAY))
        self.assertEqual(read("그제부터 어제까지 알림"), (yesterday - DAY, today))
        for q in ("어제와 그제 알림", "그제 어제 알림", "어제~그제 알림"):
            self.assertEqual(read(q), (yesterday - DAY, today), q)
        for q in ("오늘과 어제 비교 알림", "오늘과 어제 차이 알림"):                  # set against each other: as it was
            self.assertEqual(read(q), (today, TUESDAY), q)
        for q, n in (("3일 전부터 알림", 3), ("10일 전부터 지금까지 알림", 10), ("5일 전 이후 알림", 5)):
            self.assertEqual(read(q), (TUESDAY - n * DAY, TUESDAY), q)
        for q in ("3일 전 알림", "3일 전부터 10월까지 상태"):
            self.assertNotEqual(read(q), (TUESDAY - 3 * DAY, TUESDAY), q)
        self.assertEqual(read("3일 전부터 2일 동안 알림"), (TUESDAY - 2 * DAY, TUESDAY))
        self.assertIsNone(read("99999999999일 전부터 알림"))
        # Another end or a length, or a clock: as it was.
        for q in ("어제까지 알림", "어제부터 이틀 동안 알림", "어제부터 하루 동안 알림", "어제부터 내일까지 알림", "어제 오후부터 알림", "yesterday alerts", "alerts from yesterday",
                  "alerts since yesterday morning", "alerts since yesterday until noon"):
            self.assertEqual(read(q), (yesterday, today), q)
        self.assertEqual(read("어제 18시부터 오늘 8시까지 알림"), (yesterday + 18 * HOUR, today + 8 * HOUR))
        self.assertEqual(read("지난 열흘 동안 알림"), (TUESDAY - 10 * DAY, TUESDAY))

    def test_days_ago_in_a_heatmap_is_still_asked_back(self):
        self.assertIn("'3일 전' 부분을", ask("esx08 3일 전부터 CPU 히트맵")[0])

    def test_days_ago_until_a_day(self):
        for q, a, b in (("3일 전부터 어제까지 알림", "2026-12-19", "2026-12-22"), ("사흘 전부터 어제까지 알림", "2026-12-19", "2026-12-22"),
                        ("5일 전부터 그제까지 알림", "2026-12-17", "2026-12-21"), ("2일 전부터 그제까지 알림", "2026-12-20", "2026-12-21")):
            self.assertEqual(read(q), (at(a + "T00:00"), at(b + "T00:00")), q)

    def test_an_hour_that_has_not_come(self):
        for q in ("오늘 15시 알림", "오늘 오후 3시부터 알림", "오늘 14시부터 16시까지 알림", "esx08 오늘 15시 CPU 사용률", "오후 3시부터 알림"):
            self.assertIsNone(read(q), q)
            out, client = ask(q)
            self.assertIn("아직 오지 않은 때입니다", out, q)
            self.assertEqual((client.windows, client.alert_ranges), ([], []), q)
        # 14:00 is now. Hours of each day are filtered in the seven days, no window of today; with no day said they are yesterday's (12-25).
        self.assertEqual(read("지난 7일 매일 14시~16시 CPU"), (TUESDAY - 7 * DAY, TUESDAY))
        self.assertEqual(read("14시부터 16시까지 CPU"), (at("2026-12-21T14:00"), at("2026-12-21T16:00")))
        self.assertEqual(read("오늘 알림", "2026-12-22T00:00"), (at("2026-12-22T00:00"),) * 2)
        self.assertEqual(read("오늘 13시 알림"), (at("2026-12-22T13:00"), TUESDAY))
        self.assertNotIn("아직 오지 않은", ask("오늘 13시부터 알림")[0])
        self.assertNotIn("아직 오지 않은", ask("어제 15시부터 알림")[0])

    def test_an_hour_to_come_stops_only_an_answer_over_it(self):
        # The hour of the meeting is no period of a list: it was refused for it.
        for q in ("오늘 18시 점검 대상 호스트 목록", "오후 5시 회의에 쓸 클러스터 목록"):
            self.assertIn("표시", ask(q)[0], q)
            self.assertNotIn("아직 오지 않은", ask(q)[0], q)
        self.assertNotIn("아직 오지 않은", ask("오늘 오후 4시 회의인데 인증서 만료일 알려줘")[0])
        for q in ("오후 6시 이후 알림", "오늘 15시 CPU 사용률 상위 5개 VM", "전체 리소스 사용량 추이 오늘 15시부터"):
            out, client = ask(q)
            self.assertIn("아직 오지 않은 때입니다", out, q)
            self.assertEqual((client.windows, client.alert_ranges), ([], []), q)

    def test_an_end_not_read_stops_only_an_answer_over_it(self):
        for q in ("월요일부터 금요일까지 점검 대상 호스트 목록", "다음 주 월요일부터 금요일까지 점검 대상 호스트 목록", "지난주부터 수요일까지 점검한 호스트 목록"):
            self.assertIn("표시", ask(q)[0], q)
            self.assertNotIn("부분을", ask(q)[0], q)
        for q in ("월요일부터 금요일까지 연결 끊긴 호스트", "월요일부터 금요일까지 vMotion 횟수", "esx08 월요일부터 금요일까지 CPU 사용률", "월요일부터 금요일까지 CPU 사용률 상위 5개 VM",
                  "월요일부터 금요일까지 알림", "esx08 월요일부터 금요일까지 네트워크 드롭", "db-01 월요일부터 금요일까지 느려졌어", "월요일부터 금요일까지 db-01 2시간 전부터 느려졌어"):
            out, client = ask(q)
            self.assertIn("'월요일부터 금요일까지' 부분을", out, q)
            self.assertEqual((client.windows, client.alert_ranges), ([], []), q)
        self.assertIn("'월요일부터 목요일 18시까지' 부분을", ask("월요일부터 목요일 18시까지 알림")[0])

    def test_a_list_is_given_and_says_the_period_was_not_used(self):
        """Told apart by its words, "월요일부터 금요일까지 재부팅할 호스트 목록" was asked back where main lists the hosts (QA, fourth round):
        no word decides now. Every list is given, conditions and all, with the period it left out on its first line."""
        for said in ("월요일부터 금요일까지", "지난주부터 수요일까지", "월요일부터 목요일 18시까지"):
            for rest in ("점검해야 하는 호스트 목록", "재부팅할 호스트 목록", "이전할 VM 목록", "당직인데 호스트 목록", "PoC 대상 VM 목록", "운영하는 클러스터 목록", "점검 대상 호스트 목록",
                         "만든 VM 목록", "꺼져 있는 VM", "꺼져 있는 VM 목록", "상태 나쁜 호스트", "작업 대상 호스트는 몇 대야"):
                with self.subTest(said=said, rest=rest):
                    first = ask(f"{said} {rest}")[0].split("\n")[0]
                    self.assertIn("표시(showing", first)
                    self.assertTrue(first.endswith(f" 요청한 기간('{said}')은 이 답에 쓰지 않았습니다(period not used)."), first)
                    # What the list is without the period, and nothing else.
                    self.assertEqual(first.split(" 요청한 기간(")[0], ask(rest)[0].split("\n")[0])
        for q in ("다음 주 월요일부터 금요일까지 교체할 호스트 리스트", "오늘부터 이번 주 금요일까지 점검 대상 호스트 목록"):
            self.assertIn("은 이 답에 쓰지 않았습니다", ask(q)[0], q)
        self.assertIn("은 이 답에 쓰지 않았습니다", ask("월요일부터 금요일까지 휴가인데 인증서 만료일 알려줘")[0])
        for q in ("호스트 목록", "이번 주 금요일까지 보고할 호스트 목록"):             # nothing left unread
            self.assertNotIn("쓰지 않았습니다", ask(q)[0], q)
            self.assertIn("표시(showing", ask(q)[0], q)
        self.assertIn("요청한 기간('지난주')은 이 답에 쓰지 않았습니다", ask("지난주 호스트 목록")[0])        # all the hosts of now (12-25)
        # Read to its end and not used: said too (the coordinator, 12-23). / 끝까지 읽었어도 쓰지 않았으면 적는다.
        self.assertIn("요청한 기간('3일 전부터 오늘까지')은 이 답에 쓰지 않았습니다", ask("3일 전부터 오늘까지 점검한 호스트 목록")[0])
        self.assertIn("'이번 주 화요일까지' 부분을", ask("사흘 전부터 이번 주 화요일까지 알림")[0])

    def test_the_line_is_said_whatever_the_answer_looks_like(self):
        async def routed(svc, request, out=None, **kw):
            svc._unread_at_the_door(request, True, "")
            return json.loads(json.dumps(self.out))
        line = "요청한 기간('월요일부터 금요일까지')은 이 답에 쓰지 않았습니다(period not used)."
        with mock.patch.object(ToolService, "_query_routed", routed):
            for self.out, want in (({"status": "ok", "reply": "가상 머신 33개의 Power State입니다.\n\n| 이름 |", "used": {"attributes": ["summary|runtime|powerState"]}},
                                    f"가상 머신 33개의 Power State입니다. {line}\n\n| 이름 |"),
                                   ({"status": "ok", "reply": "| 이름 |\n|---|"}, f"{line}\n\n| 이름 |\n|---|")):
                self.assertEqual(ask("월요일부터 금요일까지 전원 꺼진 VM")[0], want)
            self.out = {"status": "ok", "ok": True, "data": [{"name": "esx08"}], "note": "이름만."}
            self.assertIn(f"이름만. {line}", ask("월요일부터 금요일까지 전원 꺼진 VM")[0])

    def test_the_line_fits_the_response_cap(self):
        from test_generic_list_1134 import ask as ask_many                     # 33 VMs: a list that fills the cap
        for cap in range(700, 2900, 100):
            with self.subTest(cap=cap), mock.patch("time.time", return_value=TUESDAY / 1000.0):
                out = ask_many("월요일부터 금요일까지 이전할 VM 목록", cap=cap)
                self.assertIn("은 이 답에 쓰지 않았습니다", out["reply"])
                self.assertLessEqual(wire_len(out), cap)

    def test_days_ago_until_today_is_up_to_now(self):
        for q, n in (("3일 전부터 오늘까지 알림", 3), ("3일 전부터 금일까지 알림", 3), ("사흘 전부터 오늘까지 알림", 3), ("일주일 전부터 오늘까지 알림", 7), ("3일 전부터 오늘 저녁까지 알림", 3), ("하루 전부터 오늘까지 알림", 1)):
            self.assertEqual(read(q), (TUESDAY - n * DAY, TUESDAY), q)
        for q, a, b in (("이틀 전부터 어제 저녁까지 알림", 20, 22), ("닷새 전부터 그저께까지 알림", 17, 21), ("3일 전부터 어제 밤까지 알림", 19, 22)):
            self.assertEqual(read(q), (at(f"2026-12-{a}T00:00"), at(f"2026-12-{b}T00:00")), q)
        self.assertEqual(ask("3일 전부터 오늘까지 난 알림")[1].alert_ranges, [(TUESDAY - 3 * DAY, TUESDAY)])

    def test_what_is_not_about_the_period_is_not_hidden_by_it(self):
        self.assertIn("이름을 말해 주세요", ask("월요일부터 금요일까지 패킷 드롭 있는 호스트")[0])
        self.assertNotIn("쓰지 않았습니다", ask("월요일부터 금요일까지 패킷 드롭 있는 호스트")[0])           # no list there to say it of
        self.assertNotIn("부분을", ask("월요일부터 금요일까지 휴가인데 인증서 만료일 알려줘")[0])
        failed = {"error": "request_failed", "detail": "ConnectError: refused"}
        for out, shown in ((failed, True), ({"error": "read_failed", "detail": "HTTP 500"}, True), ({"ok": False, "status": 500, "data": {}}, True),
                           (ToolService._cannot_answer("no target", "어느 VM 인지 이름을 말해 주세요.", prefix=False), True),
                           (ToolService._cannot_answer("no attribute", "항목을 찾지 못했습니다."), False), ({"error": "no_data"}, False)):
            async def routed(svc, request, out=out, **kw):
                svc._unread_at_the_door(request, True, "")
                await svc.invoke_api("get_suite_api_api_resources_stats")                # current values: a period dropped, if they had come
                return dict(out)
            with self.subTest(out=out), mock.patch.object(ToolService, "_query_routed", routed):
                self.assertEqual("부분을" not in ask("esx08 월요일부터 금요일까지 CPU 사용률")[0], shown)

    def test_none_of_the_kind_is_an_answer(self):
        """"객체 0개" was replaced by "say another period": no other period makes one (QA, P3)."""
        for q in ("VKS 클러스터 목록", "Supervisor 목록", "네임스페이스 목록"):
            self.assertIn("객체 0개", ask(q)[0], q)
            self.assertEqual(ask(f"월요일부터 금요일까지 휴가인데 {q}")[0], ask(q)[0], q)

    def test_the_line_after_a_line_without_a_full_stop(self):
        async def routed(svc, request, **kw):
            svc._unread_at_the_door(request, True, "")
            return {"status": "ok", "reply": self.first + "\n\n| 이름 |"}
        with mock.patch.object(ToolService, "_query_routed", routed):
            for self.first, joined in (("표 내역(Table) 0개 / 전체 0개", ". "), ("이름 순.", " "), ("몇 개일까요?", " "), ("전체 0개(all)", ". ")):
                self.assertEqual(ask("월요일부터 금요일까지 전원 꺼진 VM")[0],
                                 f"{self.first}{joined}요청한 기간('월요일부터 금요일까지')은 이 답에 쓰지 않았습니다(period not used).\n\n| 이름 |")

    def test_a_time_of_day_not_read_is_said(self):
        said = "'저녁' 은(는) 몇 시인지 읽지 못했습니다(time of day not read)."
        for q in ("3일 전부터 어제 저녁까지 난 알림", "3일 전 저녁부터 오늘까지 난 알림", "3일 전부터 어제 저녁까지 CPU 사용률 상위 5개 VM", "전체 리소스 사용량 추이 3일 전 저녁부터 어제까지"):
            self.assertTrue(ask(q)[0].split("\n")[0].endswith(said), ask(q)[0][:300])
        self.assertIn("'저녁·새벽' 은(는)", ask("3일 전 저녁부터 어제 새벽까지 난 알림")[0])
        for q in ("3일 전부터 어제 저녁 9시까지 난 알림", "3일 전 오전부터 어제까지 난 알림", "3일 전부터 어제 저녁까지 호스트 목록"):          # read, or no period used at all
            self.assertNotIn("time of day not read", ask(q)[0], q)

    def test_so_long_ago_in_the_answers_that_read_it_themselves(self):
        # Not read before, "닷새 전부터" was the alerts of now and the ranking of now, with no word of it.
        self.assertEqual(ask("닷새 전부터 난 알림")[1].alert_ranges, [(TUESDAY - 5 * DAY, TUESDAY)])
        self.assertEqual(ask("2주 전부터 오늘까지 난 알림")[1].alert_ranges, [(TUESDAY - 14 * DAY, TUESDAY)])
        self.assertEqual(ask("3일 전 9시부터 어제 18시까지 난 알림")[1].alert_ranges, [(at("2026-12-19T09:00"), at("2026-12-21T18:00"))])
        self.assertIn("지난 5일", ask("닷새 전부터 CPU 사용률 상위 5개 VM")[0])
        for q, said in (("2주 전부터 꺼져 있는 VM", "2주 전"), ("3일 전 9시부터 꺼져 있는 VM", "3일 전"), ("esx08 닷새 전부터 CPU 히트맵", "닷새 전"), ("esx08 3일 전부터 어제까지 CPU 히트맵", "3일 전")):
            self.assertIn(f"'{said}' 부분을", ask(q)[0], q)
        self.assertIn("지난 1주", ask("esx08 일주일 전부터 CPU 히트맵")[0])
        self.assertIn("전후 비교", ask("db-01 3일 전 9시부터 느려졌어")[0])
        self.assertIn("표시(showing", ask("이틀 전부터 점검 대상 호스트 목록")[0])                                 # a list on main

    def test_an_onset_weeks_ago(self):
        # Open, a week count stays a question asked back here (review R809-4 pins the metric tool); with an end it is read from its start.
        for said, back in (("2주 전", "'2주 전' 부분을"), ("3주 전", "'3주 전' 부분을"), ("보름 전", "언제부터 느려졌나요")):
            self.assertIn(back, ask(f"db-01 {said}부터 느려졌어")[0], said)
        for q, start in (("db-01 2주 전부터 오늘까지 느려졌어", "12-08 14:00"), ("db-01 2주 전부터 어제까지 느려졌어", "12-08 00:00"),
                         ("db-01 2주 전 9시부터 느려졌어", "12-08 09:00"), ("db-01 보름 전부터 오늘까지 느려졌어", "12-07 14:00")):
            self.assertIn(f"{start} KST 전후 비교", ask(q)[0], q)

    def test_an_onset_whose_hour_is_not_read_is_asked_for(self):
        # Compared from that day's midnight "저녁부터" had its verdict turned round, and nothing said so (QA of 58bd61a).
        for days in ("하루 전", "이틀 전", "3일 전", "닷새 전", "일주일 전", "2주 전"):
            for part in ("새벽", "아침", "점심", "저녁", "밤", "25시"):
                for rest in ("부터 느려졌어", "부터 오늘까지 느려졌어", "부터 어제 18시까지 느려", " 이후로 달라진 지표", "부터 문제가 있는 것 같아", "부터 네트워크 문제로 느려진 것 같아"):
                    q = f"db-01 {days} {part}{rest}"
                    self.assertIn("언제부터 느려졌나요", ask(q)[0], q)

    def test_a_weekday_or_a_date_whose_hour_is_not_read(self):
        for when in ("월요일 저녁", "12월 20일 저녁", "지난달 25일 밤"):
            self.assertIn("언제부터 느려졌나요", ask(f"db-01 {when}부터 느려졌어")[0], when)
        self.assertIn("12-21 09:00 KST 전후 비교", ask("db-01 월요일 9시부터 느려졌어")[0])

    def test_a_list_says_that_its_period_was_not_used(self):
        """Read to its end, the period kept nobody asking back, and the list of now went out with no word of it (QA of 1071ab4a)."""
        for said in ("5일 전부터 3일 전까지", "5일 전부터 어제까지", "2주 전부터 일주일 전까지", "3일 전부터 오늘까지", "이틀 전부터", "월요일부터 어제까지", "12월 1일부터 어제까지", "지난주 월요일부터 금요일까지"):
            for what in ("CPU 80% 넘는 호스트", "꺼져 있는 VM", "점검한 호스트 목록"):
                line = ask(f"{said} {what}")[0].splitlines()[0]
                self.assertTrue(line.endswith(f"요청한 기간('{said}')은 이 답에 쓰지 않았습니다(period not used)."), line)
        for q in ("꺼져 있는 VM", "금요일까지 점검할 호스트 목록", "5일 전부터 3일 전까지 난 알림", "5일 전부터 3일 전까지 CPU 사용률 상위 5개 VM", "5일 전부터 3일 전까지 esx08 CPU 히트맵",
                  "esx08 이틀 전부터 어제까지 느려졌어", "전체 기간 알림"):
            self.assertNotIn("쓰지 않았습니다", ask(q)[0], q)

    def test_the_line_has_its_room_and_costs_only_the_list(self):
        lab = WeekLab(TUESDAY)
        lab.OBJ = {f"{kind[0]}{i}": (f"a-rather-long-object-name-{i:03d}.rainbow.lab", kind) for kind in ("VirtualMachine", "HostSystem") for i in range(80)}
        for cap in (2_000, 1_500, 1_200, 900):
            for q in ("5일 전부터 3일 전까지 꺼져 있는 VM", "월요일부터 어제까지 호스트 목록"):
                svc = lab_service(lab)
                svc.config.max_response_chars = cap
                with mock.patch("time.time", return_value=TUESDAY / 1000.0):
                    out = asyncio.run(svc.query(q))
                self.assertLessEqual(wire_len(out), cap, q)
                self.assertIn("쓰지 않았습니다", out["reply"].splitlines()[0], (cap, q))

    def test_a_chip_of_the_ask_back_is_answered(self):
        for chip in slowdown._ask_back(2_800, "db-01", "db-01 느려")["next"]:
            self.assertNotIn("언제부터 느려졌나요", ask(chip)[0], chip)

    def test_a_part_of_a_named_day(self):
        """Every day x every part: an hour settled is compared from, any other is asked for; none is put at midnight in silence."""
        settled = {"오전": 0, "자정": 0, "정오": 12, "오후": 12}
        for day, date in (("오늘", "12-22"), ("어제", "12-21"), ("그제", "12-20"), ("그저께", "12-20"), ("지난주 수요일", "12-16"), ("이번 주 월요일", "12-21"), ("월요일", "12-21"), ("12월 20일", "12-20")):
            for part in ("새벽", "아침", "오전", "정오", "점심", "낮", "오후", "저녁", "밤", "자정"):
                hour = settled.get(part)
                if part == "새벽" and day in ("오늘", "어제", "그제", "그저께"):
                    hour = 0
                if part in ("저녁", "밤") and day == "어제":
                    hour = 18
                for rest in ("부터 느려졌어", " 이후로 달라진 지표", "부터 네트워크 문제로 느려진 것 같아"):
                    q, line = f"db-01 {day} {part}{rest}", ask(f"db-01 {day} {part}{rest}")[0]
                    if hour is None:
                        self.assertIn("언제부터 느려졌나요", line, q)
                        self.assertIn(f"'{part}' 이 몇 시인지", line, q)
                    else:
                        self.assertIn(f"{date} {hour:02d}:00", line, q)

    def test_a_start_with_no_week_and_a_due_time(self):
        """Review of #1185, P2-2 and P2-3, as Operations answers them."""
        yesterday, today = at("2026-12-21T00:00"), at("2026-12-22T00:00")
        for q, span in (("월요일부터 알림", (yesterday, TUESDAY)), ("금요일부터 어제까지 알림", (at("2026-12-18T00:00"), today)), ("12월 1일부터 어제까지 알림", (at("2026-12-01T00:00"), today)),
                        ("지난달부터 어제까지 알림", (at("2026-11-01T00:00"), today)), ("5일 전부터 3일 전까지 알림", (at("2026-12-17T00:00"), at("2026-12-20T00:00"))),
                        ("금요일까지 보고할 어제 알림", (yesterday, today)), ("오늘 18시까지 보고할 어제 알림", (yesterday, today)), ("오늘 오후 5시 보고용 지난 7일 알림", (TUESDAY - 7 * DAY, TUESDAY))):
            self.assertEqual(ask(q)[1].alert_ranges[0], span, q)
        for q in ("오후 5시 회의인데 지금 알림 몇 개야", "금요일까지 보고할 현재 알림"):
            self.assertIn("진행 중(ACTIVE)", ask(q)[0], q)
        self.assertIn("'저녁' 은(는) 몇 시인지 읽지 못했습니다", ask("금요일 저녁부터 어제까지 난 알림")[0])
        self.assertIn("'3일 전부터 5일 전까지' 부분을", ask("3일 전부터 5일 전까지 알림")[0])

    def test_an_onset_whose_hour_is_read(self):
        for when, start in (("3일 전 9시", "12-19 09:00"), ("3일 전 오후 3시", "12-19 15:00"), ("3일 전 저녁 7시", "12-19 19:00"), ("3일 전 밤 11시", "12-19 23:00"),
                            ("3일 전 오후", "12-19 12:00"), ("3일 전 정오", "12-19 12:00"), ("3일 전 자정", "12-19 00:00"), ("3일 전", "12-19 14:00"), ("어제 저녁", "12-21 18:00"),
                            ("하루 전", "12-21 14:00"), ("닷새 전", "12-17 14:00"), ("엿새 전", "12-16 14:00")):
            for rest in ("부터 느려졌어", "부터 문제가 있는 것 같아"):
                self.assertIn(f"{start} KST 전후 비교", ask(f"db-01 {when}{rest}")[0], when + rest)
        # The hour not read is the end's: when it began is told all the same.
        self.assertIn("12-20 00:00 KST 전후 비교", ask("db-01 이틀 전부터 어제 저녁까지 느려졌어")[0])

    def test_a_heatmap_of_a_length_ago(self):
        for said, weeks in (("일주일", 1), ("1주일", 1), ("1주", 1), ("2주", 2), ("보름", 2), ("한 달", 4), ("1개월", 4), ("1달", 4)):
            for rest in ("부터", "부터 오늘까지", "부터 지금까지"):
                self.assertIn(f"지난 {weeks}주(", ask(f"esx08 {said} 전{rest} CPU 히트맵")[0], said + rest)
            for rest in ("부터 어제까지", "부터 그저께까지", " 9시부터", " 저녁부터"):         # drawn up to now, with no word of the end or the hour
                self.assertIn(f"'{said} 전{rest}' 부분을", ask(f"esx08 {said} 전{rest} CPU 히트맵")[0], said + rest)

    def test_a_week_that_is_a_due_date(self):
        yesterday, today = at("2026-12-21T00:00"), at("2026-12-22T00:00")
        for q, span in (("이번 주 금요일까지 보고할 오늘 알림", (today, TUESDAY)), ("이번 주 금요일까지 보고할 지난 24시간 알림", (TUESDAY - DAY, TUESDAY)),
                        ("이번 주 금요일까지 조치할 어제 알림", (yesterday, today)), ("이번 주 금요일까지 보고할 지난주 알림", (LAST_MONDAY, MONDAY)),
                        ("월요일부터 금요일까지 보고할 오늘 알림", (today, TUESDAY)), ("이번 주 금요일까지 알림", (MONDAY, TUESDAY)),
                        ("지난주 수요일까지 알림", (LAST_MONDAY, LAST_MONDAY + 3 * DAY)), ("지난주 월요일부터 어제까지 알림", (LAST_MONDAY, today))):
            self.assertEqual(read(q), span, q)

    def test_a_refusal_put_off_forgets_the_metric_too(self):
        # Asked back at the door it did; put off, "db-01 지난 24시간 추이" after it was answered with the memory of the ranking before.
        for asked_back in ("3일 전부터 꺼져 있는 VM", "월요일부터 금요일까지 디스크 사용량 많은 VM"):
            svc = lab_service(WeekLab(TUESDAY))
            with mock.patch("time.time", return_value=TUESDAY / 1000.0):
                self.assertIn("메모리 사용률", asyncio.run(svc.query("어제 메모리 많이 쓰는 VM top 5"))["reply"])
                asyncio.run(svc.query(asked_back))
                self.assertNotIn("메모리", str(asyncio.run(svc.query("db-01 지난 24시간 추이"))), asked_back)

    def test_days_ago_no_query_began_at_is_asked_back(self):
        # Read as a period, the phrase was dropped by the answers that use none: every host, for those over 80 % for a week.
        for said, q in (("7일 전", "7일 전부터 CPU 80% 넘는 호스트"), ("3일 전", "3일 전부터 꺼져 있는 VM"), ("3일 전", "3일 전부터 호스트 목록")):
            self.assertIn(f"'{said}' 부분을 지난 7일", ask(q)[0], q)
        routed = ToolService._query_routed

        async def a_cut_list(svc, **kw):
            out = await routed(svc, **kw)
            paging.remember("VM 목록", [{"이름": n} for n in "abc"], 1)
            return out
        with mock.patch.object(ToolService, "_query_routed", a_cut_list):                      # "나머지" does not go on with a list not shown
            ask("3일 전부터 꺼져 있는 VM")
        self.assertEqual(paging._LAST, {})
        for q in ("esx08 3일 전부터 CPU 사용률", "5일 전부터 메모리 많이 쓰는 VM top 5", "3일 전부터 vMotion 횟수"):
            out, client = ask(q)
            self.assertNotIn("부분을", out, q)
            self.assertTrue(client.windows, q)
        self.assertEqual(ask("3일 전부터 난 알림")[1].alert_ranges, [(TUESDAY - 3 * DAY, TUESDAY)])

    def test_how_often_is_no_unread_period_of_the_vmotion_count(self):
        out, _client = ask("이틀에 한 번 vMotion 횟수")
        self.assertEqual(out, ask("vMotion 횟수")[0])

    def test_a_week_with_its_end_said(self):
        # Tuesday 12-22 14:00. The weekday reader took the first weekday alone: Monday, of Monday to Friday.
        for q, a, b in (("지난주부터 어제까지 알림", 14, 22), ("지난주부터 그제까지 알림", 14, 21), ("지난주 월요일부터 금요일까지 알림", 14, 19),
                        ("지난주 월요일부터 금요일까지 발생한 알림", 14, 19), ("지난주 월요일~금요일 알림", 14, 19), ("지난 주 수요일부터 일요일까지 알림", 16, 21),
                        ("지난주 금요일부터 월요일까지 알림", 18, 22), ("지난주 금요일부터 이번 주 월요일까지 알림", 18, 22), ("지난주부터 이번 주 월요일까지 알림", 14, 22),
                        ("지난주 수요일부터 지난주까지 알림", 16, 21), ("이번 주 월요일까지 알림", 21, 22), ("이번 주 어제까지 알림", 21, 22), ("이번 주부터 월요일까지 알림", 21, 22),
                        ("이번 주 월요일부터 어제까지 알림", 21, 22), ("지난주 수요일까지 알림", 14, 17), ("이번 주 말고 지난주 월요일부터 금요일까지 알림", 14, 19)):
            self.assertEqual(read(q), (at(f"2026-12-{a}T00:00"), at(f"2026-12-{b}T00:00")), q)
        for q in ("이번 주 금요일까지 알림", "이번 주 월요일부터 오늘까지 알림", "이번 주 월요일부터 금요일까지 알림"):                # an end still to come is now
            self.assertEqual(read(q), (MONDAY, TUESDAY), q)
        self.assertEqual(read("지난주 월요일부터 지금까지 알림"), (LAST_MONDAY, TUESDAY))

    def test_an_end_of_a_week_not_read_is_said(self):
        for said in ("지난주부터 수요일까지", "지난주 월요일부터 월요일까지", "지난주 월요일부터 금요일 아침까지", "지난주 월요일 저녁부터 금요일까지", "지난주부터 12월 20일까지",
                     "이번 주 금요일부터 어제까지", "지난주 월요일부터 16일 금요일까지"):
            self.assertIsNone(read(f"{said} 알림"), said)
            for q in (f"{said} 알림", f"esx08 {said} CPU 사용률 추이", f"전체 리소스 사용량 추이 {said}", f"{said} vMotion 횟수", f"{said} esx08 끊긴 원인",
                      f"{said} 호스트 끊긴 원인"):
                out, client = ask(q)
                self.assertIn(f"'{said}' 부분을", out, q)
                self.assertIn("같은 형식으로 바꿔 다시 물어봐 주세요", out, q)
                self.assertEqual((client.windows, client.alert_ranges), ([], []), q)

    def test_the_end_said_is_the_end_queried(self):
        ends = (LAST_MONDAY, LAST_MONDAY + 5 * DAY)
        for q in ("esx08 지난주 월요일부터 금요일까지 CPU 사용률 추이", "전체 리소스 사용량 추이 지난주 월요일부터 금요일까지", "지난주 월요일부터 금요일까지 CPU 사용률 상위 5개 VM"):
            out, client = ask(q)
            self.assertEqual(set(client.windows), {ends}, (q, out[:200]))
        self.assertEqual(set(ask("지난주 월요일부터 금요일까지 알림")[1].alert_ranges), {ends})
        # The disconnect answer turned an unread end into its 30-day default: another time's disconnect, for the one asked.
        self.assertIn(ends, ask("지난주 월요일부터 금요일까지 esx08 끊긴 원인")[1].alert_ranges)
        self.assertIn((TUESDAY - 30 * DAY, TUESDAY), ask("esx08 끊긴 원인")[1].alert_ranges)

    def test_other_weeks_and_ends_stay(self):
        for q in ("지난주 알림", "지난주까지 알림", "지난주 디스크 90%까지 찬 VM"):
            self.assertEqual(read(q), (LAST_MONDAY, MONDAY), q)
        for q in ("지난주부터 90%까지 올라간 VM", "지난주부터 이번 주까지 알림"):
            self.assertEqual(read(q), (LAST_MONDAY, TUESDAY), q)
        self.assertEqual(read("지난주 월요일부터 금요일까지 대비 이번 주 알림"), (LAST_MONDAY, LAST_MONDAY + DAY))      # set against another: as it was
        self.assertEqual(read("이번 주 말고 지난주부터 어제까지 알림"), (LAST_MONDAY, TUESDAY - 14 * HOUR))
        self.assertEqual(read("지난주 수요일 알림"), (at("2026-12-16T00:00"), at("2026-12-17T00:00")))

    def test_a_day_over_for_minutes_is_headed_by_its_dates(self):
        # At 00:20 yesterday ended within the hour and was headed "지난 24시간", the words of another window.
        for now, day, month in (("2026-12-23T00:20", "2026-12-22", "2026-11-01 ~ 2026-11-30"), ("2026-12-21T00:10", "2026-12-20", "2026-11-01 ~ 2026-11-30"),
                                ("2027-01-01T00:10", "2026-12-31", "2026-12-01 ~ 2026-12-31")):
            for q, head in (("어제 CPU 사용률 상위 5개 VM", f"{day} ~ {day} 평균"), ("어제 오후 CPU 사용률 상위 5개 VM", f"{day} 12:00 ~ "),
                            ("지난달 CPU 사용률 상위 5개 VM", f"{month} 평균"), ("전체 리소스 사용량 추이 어제", f"{day} 00:00 ~ "),
                            ("지난 24시간 CPU 사용률 상위 5개 VM", "지난 24시간(last 24 hours) 평균"), ("전체 리소스 사용량 추이 지난 24시간", "지난 24시간(last 24 hours)")):
                with self.subTest(now=now, q=q):
                    self.assertIn(head, ask(q, at(now))[0].splitlines()[0])

    def test_weekdays_without_a_week(self):
        self.assertEqual(read("월요일부터 화요일까지 알림"), (MONDAY, TUESDAY))
        self.assertEqual(read("금요일부터 월요일까지 알림"), (at("2026-12-18T00:00"), at("2026-12-22T00:00")))
        self.assertIn("'월요일부터 금요일까지' 부분을", ask("월요일부터 금요일까지 알림")[0])        # this week's is not over, the last is not said
        for q in ("지난주 월요일부터 알림", "지난주 월요일 이후 알림"):
            self.assertEqual(read(q), (LAST_MONDAY, TUESDAY), q)
        # A length beside it, or another period the weekdays are days of: as it was.
        self.assertEqual(read("지난주 월요일부터 2일 동안 알림"), (LAST_MONDAY, LAST_MONDAY + DAY))
        for q in ("지난 30일 월요일부터 화요일까지 CPU", "매주 월요일부터 화요일까지 CPU"):
            self.assertEqual(read(q), (MONDAY, MONDAY + DAY), q)
        for q in ("월요일 알림", "월요일까지 알림"):
            self.assertEqual(read(q), (MONDAY, MONDAY + DAY), q)

    def test_a_week_turned_down_is_not_the_answer(self):
        for q in ("지난주 말고 이번 주 알림", "지난주는 빼고 이번 주 알림", "지난주가 아니라 이번주 알림", "지난주가 아닌 이번 주 알림", "alerts this week, not last week"):
            self.assertEqual(read(q), (MONDAY, TUESDAY), q)
        self.assertEqual(read("이번 주 말고 지난주 알림"), (LAST_MONDAY, MONDAY))
        self.assertEqual(read("이번 주가 아니라 지난주 알림"), (LAST_MONDAY, MONDAY))
        for q in ("esx08 CPU 사용률 지난주 말고 오늘", "지난주 제외하고 알림"):
            self.assertEqual(read(q), (TUESDAY - 7 * DAY, TUESDAY), q)

    def test_the_base_of_a_comparison_reaches_now(self):
        for q in ("지난주 대비 늘어난 VM", "지난주보다 늘어난 VM", "지난주에 비해 늘어난 VM", "VMs grown compared to last week"):
            self.assertEqual(read(q), (TUESDAY - 7 * DAY, TUESDAY), q)
        self.assertEqual(read("esx08 vs esx09 지난주 CPU"), (LAST_MONDAY, MONDAY))      # objects compared, not weeks

    def test_the_edges_of_a_week_and_of_the_year(self):
        for now, last, this in (("2026-12-21T00:00", "2026-12-14", "2026-12-21"), ("2026-12-21T00:00:01", "2026-12-14", "2026-12-21"),
                                ("2026-12-20T23:59:59", "2026-12-07", "2026-12-14"), ("2026-12-28T09:00", "2026-12-21", "2026-12-28"),
                                ("2026-12-31T23:59", "2026-12-21", "2026-12-28"), ("2027-01-01T10:00", "2026-12-21", "2026-12-28"),
                                ("2027-01-03T23:59", "2026-12-21", "2026-12-28"), ("2027-01-04T00:05", "2026-12-28", "2027-01-04")):
            self.assertEqual(read("지난주 알림", now), (at(last + "T00:00"), at(this + "T00:00")), now)
            self.assertEqual(read("이번 주 알림", now), (at(this + "T00:00"), at(now)), now)

    def test_the_week_is_the_zone_s_own(self):
        # Sunday 16:00 UTC is Monday 01:00 in Seoul.
        now = at("2026-12-21T01:00")
        self.assertEqual(weekspan.span("이번 주", now, KST), (MONDAY, now))
        self.assertEqual(weekspan.span("이번 주", now, dt.timezone.utc)[0], at("2026-12-14T09:00"))


class TestTheAnswers(unittest.TestCase):
    def test_alerts_of_each_week_and_the_first_line_says_which(self):
        for q, first, name in (("지난주 알림 요약", "지난주(last week, 월~일) 12-14(월) 00:00 ~ 12-21(월) 00:00 KST 알람 1건", "last week alert"),
                               ("이번 주 알림 요약", "이번 주(this week, 월요일 0시부터) 12-21(월) 00:00 ~ 12-22(화) 14:00 KST 알람 1건",
                                "this week alert")):
            reply, _ = ask(q)
            self.assertTrue(reply.startswith(first), reply[:200])
            self.assertIn(f"| {name} |", reply)

    def test_ranking_metric_and_overall_trend_read_the_week(self):
        for q, value, window in (("지난주 CPU 가장 많이 쓴 VM 5개", "| web-01 | 21.0 |", "2026-12-14 ~ 2026-12-20"),
                                 ("이번 주 CPU 가장 많이 쓴 VM 5개", "| web-01 | 41.0 |", "2026-12-21 00:00 ~ 2026-12-22 14:00"),
                                 ("esx08 지난주 CPU 사용률", "| 20.0 |", "2026-12-14 00:00 ~ 2026-12-21 00:00"),
                                 ("esx08 이번 주 CPU 사용률", "| 40.0 |", "2026-12-21 00:00 ~ 2026-12-22 14:00"),
                                 ("지난주 전체 CPU 사용률 추이", "| 20.0 |", "2026-12-14 00:00 ~ 2026-12-21 00:00"),
                                 ("이번 주 전체 CPU 사용률 추이", "| 40.0 |", "2026-12-21 00:00 ~ 2026-12-22 14:00")):
            reply, _ = ask(q)
            self.assertIn(value, reply, q)
            self.assertIn(window, reply.replace("~", " ~ ").replace("  ", " "), q)

    def test_within_the_hour_after_monday_last_week_is_still_dates(self):
        for q in ("지난주 CPU 가장 많이 쓴 VM 5개", "지난주 전체 CPU 사용률 추이"):
            reply, _ = ask(q, MONDAY + 300_000)
            self.assertIn("2026-12-14", reply.splitlines()[0])
            self.assertNotIn("지난 7일", reply.splitlines()[0])

    def test_the_two_weeks_of_one_metric_do_not_share_a_bucket(self):
        for now, points in ((TUESDAY, 38), (MONDAY + 8 * HOUR, 8)):
            reply, _ = ask("esx08 지난주 대비 이번 주 CPU 사용률 변화는?", now)
            self.assertIn("평균 20.00% → 40.00% (+20.00%p)", reply)
            self.assertIn(f"| 40.0 | 40.0 | 40.0 | {points} |", reply)
        reply, _ = ask("esx08 지난주 대비 이번 주 CPU 사용률 변화는?", MONDAY + 300_000)
        self.assertIn("한쪽 기간의 측정값 0개(no data)", reply)

    def test_a_comparison_without_weeks_keeps_its_buckets(self):
        reply, _ = ask("esx08 과거 7일 대비 지난 7일 CPU 사용률 변화는?")
        self.assertIn(" 28 |", reply)                                      # 6-hour buckets, as before

    def test_the_two_period_table_keeps_seven_days_against_seven(self):
        for q in ("지난주 대비 이번 주 용량, 성능, 장애 비교해줘", "지난주와 이번 주 비교", "지난주 용량 성능 비교해줘"):
            reply, _ = ask(q)
            self.assertTrue(reply.startswith("12-08 ~ 12-15 대비 12-15 ~ 12-22 비교 결과입니다."), reply[:80])
        self.assertEqual(weekspan.as_seven_days("지난주 수요일 대비 어제"), "지난주 수요일 대비 어제")

    def test_growth_against_last_week_reaches_now(self):
        reply, _ = ask("지난주 대비 메모리 가장 많이 늘어난 VM")
        self.assertIn("| web-01 | 20.0 |", reply)

    def test_one_sample_of_this_week_is_not_a_change(self):
        reply, _ = ask("이번 주 메모리 가장 많이 늘어난 VM", MONDAY + 300_000)
        self.assertIn("변화량은 2개부터 계산합니다", reply)
        self.assertNotIn("40.0", reply)

    def test_a_runway_says_this_week_is_too_short_for_a_trend(self):
        reply, _ = ask("이번 주 추세로 보면 클러스터 용량 언제 부족해?")
        self.assertIn("이번 주(월요일 0시부터)는 7일이 안 돼 추세를 계산하지 않음", reply)

    def test_an_onset_said_as_a_week(self):
        svc = lab_service(WeekLab(TUESDAY))
        self.assertEqual(slowdown.onset_ms(svc, "db-01 지난주부터 느려졌어", TUESDAY), LAST_MONDAY)
        self.assertEqual(slowdown.onset_ms(svc, "db-01 이번 주부터 느려졌어", TUESDAY), MONDAY)
        # The hour is not read beside a week: Monday 00:00 must not pass for "12시".
        self.assertIsNone(slowdown.onset_ms(svc, "db-01 이번 주 12시쯤 느려졌어", TUESDAY))

    def test_two_weeks_set_against_each_other_are_the_two_calendar_weeks(self):
        svc = lab_service(WeekLab(TUESDAY))
        parse = (lambda t: svc._parse_time_range(t, now_ms=TUESDAY))
        for q, a, b in (("지난주 대비 이번 주 CPU", (LAST_MONDAY, MONDAY), (MONDAY, TUESDAY)),
                        ("이번 주 대비 지난주 CPU", (MONDAY, TUESDAY), (LAST_MONDAY, MONDAY))):
            _, pa, _, pb = trend.split_periods(q, parse)
            self.assertEqual((pa, pb), (a, b), q)


if __name__ == "__main__":
    unittest.main()
