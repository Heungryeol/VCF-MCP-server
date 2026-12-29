"""The Logs server against a scripted VCF Operations + Log Management.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_logs
"""
from __future__ import annotations

import asyncio
import datetime as dt
import io
import json
import os
import re
import sys
import tarfile
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from logs_mcp import service as service_module           # noqa: E402
from logs_mcp import timewin                              # noqa: E402
from logs_mcp.api_client import LogsError                 # noqa: E402
from logs_mcp.config import Config                        # noqa: E402
from logs_mcp.patterns import DocSearch, PatternIndex, is_quiet, parse_line     # noqa: E402
from logs_mcp.service import LogsService, wire_len        # noqa: E402

NOW = timewin.now_ms()
MIN = 60_000


def line(host, text, minutes_ago, now=NOW):
    return {"msgContent": {"originalText": text, "logTimestamp": now - minutes_ago * MIN,
                           "fields": [{"internalName": "hostname", "value": host}]}}


LINES = [
    line("esx08.rainbow.lab", "2026-10-14T12:00:00Z esx08 vmkernel: NVRM: Xid (PCI:0000:3b:00): 79, GPU has fallen off the bus.", 50),
    line("esx08.rainbow.lab", "vmkernel: NVRM: Xid (PCI:0000:3b:00): 79, GPU has fallen off the bus.", 45),
    line("esx08.rainbow.lab", "vobd: Lost uplink redundancy on virtual switch vSwitch0", 40),
    line("esx08.rainbow.lab", "hostd: something unusual failed with code 1234", 30),
    line("esx09.rainbow.lab", "vmkernel: NMP: nmp_ThrottleLogForDevice: H:0x0 D:0x2 P:0x0 Valid sense data: 0x6 0x29 0x0", 35),
    line("ks-gpu-vm01", "kernel: INFO: task java:123 blocked for more than 120 seconds.", 20),
    line("esx10.rainbow.lab", "all good here", 10),
]


def _tokens(text):
    import re
    return re.findall(r"[a-z0-9%]+", text.lower())


def _matches(clause, host, text):
    """Token semantics like the store: match_phrase = consecutive tokens, prefix = a token starts with."""
    if "match_phrase" in clause:
        field, value = next(iter(clause["match_phrase"].items()))
        hay, needle = _tokens(host if field == "hostname" else text), _tokens(value)
        return any(hay[i:i + len(needle)] == needle for i in range(len(hay) - len(needle) + 1)) if needle else False
    if "prefix" in clause:
        field, value = next(iter(clause["prefix"].items()))
        return any(t.startswith(value.lower()) for t in _tokens(host if field == "hostname" else text))
    if "bool" in clause:
        q = clause["bool"]
        return (all(_matches(c, host, text) for c in q.get("must", []))
                and not any(_matches(c, host, text) for c in q.get("must_not", [])))
    if "exists" in clause:
        return bool(host) if clause["exists"].get("field") == "hostname" else True
    return False


class FakeClient:
    """Answers like the 9.1 Log Management search and the suite-api reads:
    sorts, sizes and filters the way the real ones do (time range, tokens,
    alert severity / start / active / resource-query)."""

    def __init__(self, lines=None, fail=None, alerts=None, resources=None, children=None, parents=None,
                 fail_rel=False):
        self.lines = LINES if lines is None else lines
        self.fail, self.bodies, self.ops_calls = fail, [], []
        self.alerts = ALERTS if alerts is None else alerts
        self.resources = RESOURCES if resources is None else resources
        self.children = CHILDREN if children is None else children
        self.parents = PARENTS if parents is None else parents
        self.fail_rel = fail_rel

    async def search(self, body):
        self.bodies.append(body)
        if self.fail == "search":
            raise LogsError("search", "HTTP 503 SEARCH_ERROR")
        if "aggregations" in body:         # a count by hour or host (aggregate.py): no bucket unless a test gives them
            return {"aggregations": {"buckets": [], "truncated": False, "total": 0}}
        rng = body["query"]["bool"]["filter"][0]["range"]["timestamp"]
        lo, hi = int(rng["gte"]), int(rng["lte"])
        keep = []
        for h in self.lines:
            mc = h["msgContent"]
            host, text = (mc["fields"][0]["value"] if mc.get("fields") else ""), mc["originalText"]
            if not lo <= mc["logTimestamp"] <= hi:
                continue
            if any(_matches(c, host, text) for c in body["query"]["bool"].get("must_not", [])):
                continue
            if all(any(_matches(c, host, text) for c in m["bool"]["should"])
                   for m in body["query"]["bool"].get("must", [])):
                keep.append(h)
        order = body["sort"][0]["timestamp"]["order"]
        keep.sort(key=lambda h: h["msgContent"]["logTimestamp"], reverse=order == "desc")
        return {"events": {"hits": keep[:body["size"]], "total": len(keep)}}

    async def ops(self, method, path, params=None, json=None):
        self.ops_calls.append((method, path, params, json))
        if self.fail == "ops":
            raise LogsError("ops", "HTTP 500 /alerts/query", 500)
        if path == "/resources":
            name = (params or {}).get("name", "").lower()
            kinds = (params or {}).get("resourceKind")
            kinds = [kinds] if isinstance(kinds, str) else kinds
            # Substring, as some Operations builds answer.
            return {"resourceList": [r for r in self.resources if name in r["resourceKey"]["name"].lower()
                                     and (not kinds or r["resourceKey"]["resourceKindKey"] in kinds)]}
        if path == "/alerts/query":
            out = []
            for a in self.alerts:
                if json.get("alertCriticality") and a["alertLevel"] not in json["alertCriticality"]:
                    continue
                if json.get("activeOnly") and a["status"] != "ACTIVE":
                    continue
                tr = json.get("startTimeRange")
                if tr and not tr["startTime"] <= a["startTimeUTC"] <= tr["endTime"]:
                    continue
                rq = json.get("resource-query") or {}
                if rq.get("resourceId") and a["resourceId"] not in rq["resourceId"]:
                    continue
                # By adapter and kind too (#495). A fixture object with no adapter is vCenter's.
                key = next((r["resourceKey"] for r in self.resources if r["identifier"] == a["resourceId"]), {})
                if rq.get("adapterKind") and key.get("adapterKindKey", "VMWARE") not in rq["adapterKind"]:
                    continue
                if rq.get("resourceKind") and key.get("resourceKindKey") not in rq["resourceKind"]:
                    continue
                out.append(a)
            return {"alerts": out}
        if "/relationships/" in path:
            if self.fail_rel:
                raise LogsError("ops", "HTTP 500 relationships", 500)
            rid, rel = path.split("/")[2], path.split("/")[-1]
            return {"resourceList": (self.children if rel == "children" else self.parents).get(rid, [])}
        if path.startswith("/resources/"):
            rid = path.split("/")[2]
            for r in self.resources:
                if r["identifier"] == rid:
                    return r
            return {}
        return {}

    async def health(self):
        return {"authenticated": True}


class KeywordClient(FakeClient):
    """The lab's store: the host field is one keyword -- match_phrase is the whole name, prefix a
    start of it (159 logs-probe: short-name match_phrase 0, prefix > 0). FakeClient tokenises."""

    async def search(self, body):
        def host_ok(c, host):
            if "match_phrase" in c and "hostname" in c["match_phrase"]:
                return host.lower() == c["match_phrase"]["hostname"].lower()
            if "prefix" in c and "hostname" in c["prefix"]:
                return host.lower().startswith(c["prefix"]["hostname"].lower())
            return None
        orig = globals()["_matches"]

        def m(c, host, text):
            got = host_ok(c, host)
            return orig(c, host, text) if got is None else got
        globals()["_matches"] = m
        try:
            return await FakeClient.search(self, body)
        finally:
            globals()["_matches"] = orig


def R(i, name, kind):
    return {"identifier": i, "resourceKey": {"name": name, "resourceKindKey": kind}}


RESOURCES = [R("tn8", "esx08.rainbow.lab", "TransportNode"), R("h8", "esx08.rainbow.lab", "HostSystem"),
             R("c1", "ks-mgmt-cl01", "ClusterComputeResource"), R("v1", "ks-gpu-vm01", "VirtualMachine"),
             R("h1", "esx1.rainbow.lab", "HostSystem"), R("h10", "esx10.rainbow.lab", "HostSystem"),
             R("h11", "esx11.rainbow.lab", "HostSystem")]
PARENTS = {"h8": [R("c1", "ks-mgmt-cl01", "ClusterComputeResource")]}
CHILDREN = {"h8": [R("v1", "ks-gpu-vm01", "VirtualMachine")],
            "c1": [R("h8", "esx08.rainbow.lab", "HostSystem"), R("h9", "esx09.rainbow.lab", "HostSystem")]}
# The lab's Supervisor nodes: a control-plane VM named by its VM id, an ESXi host by its FQDN.
K8S_VM_NODE = R("k1", "423c8ee791df214a01895a643bacd3ab", "KubernetesNode")
K8S_ESX_NODE = R("k2", "esx09.rainbow.lab", "KubernetesNode")
ALERTS = [
    {"alertId": "a1", "alertDefinitionName": "Host has lost redundant uplinks", "alertLevel": "IMMEDIATE",
     "status": "ACTIVE", "resourceId": "h8", "startTimeUTC": NOW - 20 * MIN},
    {"alertId": "a2", "alertDefinitionName": "GPU is not responding", "alertLevel": "CRITICAL",
     "status": "ACTIVE", "resourceId": "h8", "startTimeUTC": NOW - 30 * MIN},
]


def service(client=None, cap=2800, docs=None):
    cfg = Config(ops_host="ops", ops_user="u", ops_password="p", max_response_chars=cap)
    return LogsService(cfg, PatternIndex.load([]), client or FakeClient(), docs)


_CLOCK = (timewin.now_ms, service_module.now_ms, time.time)


def run(coro):
    # The lines are dated from NOW, the moment this file was loaded, and the service reads the clock: on a busy machine the suite
    # runs past ten minutes, and what was "5 minutes ago" had left the last ten. One time for both, unless the test sets its own.
    if (timewin.now_ms, service_module.now_ms, time.time) != _CLOCK:
        return asyncio.run(coro)
    with mock.patch.object(timewin, "now_ms", lambda: NOW), mock.patch.object(service_module, "now_ms", lambda: NOW):
        return asyncio.run(coro)


class TestColonClockTimes(unittest.TestCase):
    """2026-10-19 개발자 A: "특정 시간대(어제 14:00~15:00) 에러 로그만" 이 어제 하루 전체로 읽혔다."""

    def test_a_colon_range_after_a_day_word_is_that_range(self):
        import datetime
        now = int(datetime.datetime(2026, 10, 19, 21, 0,
                                    tzinfo=datetime.timezone(datetime.timedelta(hours=9))).timestamp() * 1000)
        a, b, how = timewin.parse_window("특정 시간대(어제 14:00~15:00) 에러 로그만 보여줘", now)
        self.assertEqual((timewin.kst(a), timewin.kst(b), how),
                         ("2026-10-18 14:00 KST", "2026-10-18 15:00 KST", "그 시간대"))
        a, b, _ = timewin.parse_window("오늘 09:30부터 10:15까지 esx08 로그", now)
        self.assertEqual((timewin.kst(a)[11:16], timewin.kst(b)[11:16]), ("09:30", "10:15"))
        # "부터"·"까지" on one clock, a dash range, and "어제 밤 2시" (QA 7c5bad6 M3).
        self.assertEqual(timewin.parse_window("오늘 9시부터 esx08 로그", now)[2], "그 시각부터 지금까지")
        a, b, _ = timewin.parse_window("오늘 14시-15시 로그", now)
        self.assertEqual((timewin.kst(a)[11:16], timewin.kst(b)[11:16]), ("14:00", "15:00"))
        a, _, _ = timewin.parse_window("어제 밤 2시 esx08 로그", now)
        self.assertEqual(timewin.kst(a)[:16], "2026-10-19 01:00")
        self.assertTrue(timewin.parse_window("10.0.0.1:22 SSH 실패 로그", now)[2].startswith("기본"))
        # A date with a time is still the date's.
        self.assertEqual(timewin.parse_window("10-14 02:00 esx08 로그", now)[2], "그 시각 앞뒤 1시간")


class TestTimeWindow(unittest.TestCase):
    def test_versions_and_host_names_are_not_dates(self):
        for q in ("VCF 9.1 로그 보여줘", "esx08-01 로그 보여줘"):
            with self.subTest(q):
                self.assertTrue(timewin.parse_window(q)[2].startswith("기본"), timewin.parse_window(q))

    def test_last_week_and_this_week_are_the_calendar_weeks(self):
        # Admin decision 2026-12-22, the same weeks as Operations (weekspan.py) and vCenter.
        from logs_mcp.timewin import KST

        def at(text):
            return int(dt.datetime.fromisoformat(text).replace(tzinfo=KST).timestamp() * 1000)
        now, week = at("2026-12-22T14:00"), 7 * 86_400_000
        last, this = at("2026-12-14"), at("2026-12-21")
        for q in ("지난주 esx08 로그", "지난 주 esx08 로그", "저번 주 에러 로그", "esx08 logs last week",
                  "이번 주 말고 지난주 로그", "이번 주가 아니라 지난주 로그", "logs in last week's window", "logs in the last week's window"):
            self.assertEqual(timewin.parse_window(q, now), (last, this, "지난주(월~일)"), q)
        for q in ("이번 주 esx08 로그", "이번주 에러 로그", "금주 에러 로그", "esx08 logs this week",
                  "지난주 말고 이번 주 로그", "지난주가 아니라 이번주 로그", "지난주가 아닌 이번 주 로그", "logs this week, not last week"):
            self.assertEqual(timewin.parse_window(q, now), (this, now, "이번 주 월요일 0시부터"), q)
        for q in ("지난주부터 esx08 로그", "지난주와 이번 주 로그", "지난주 아니면 이번 주 로그", "logs since last week"):
            self.assertEqual(timewin.parse_window(q, now)[:2], (last, now), q)
        for q in ("일주일 로그", "최근 일주일 로그", "지난 7일 로그", "지난 1주 로그", "지난주 대비 에러 로그", "지난주 빼고 에러 로그", "지지난주 로그",
                  "logs in the last week", "logs over the last week",
                  "errors in the past week", "past week 에러 로그", "지난 한 주 로그", "최근 한주간 에러 로그", "지난 한 주 동안 로그", "지난 1주일 로그"):
            self.assertEqual(timewin.parse_window(q, now)[:2], (now - week, now), q)
        for q in ("지난 주요 로그", "이번 주요 로그", "전주 로그", "지난 한 주소 로그", "past weekend logs"):
            self.assertTrue(timewin.parse_window(q, now)[2].startswith("기본 24시간"), q)
        self.assertEqual(timewin.parse_window("지난 주말 로그", now)[:2], (at("2026-12-19"), at("2026-12-21")))   # no week, and since 12-28 no last 24 hours
        # A weekday of a week was dropped, and the last seven days or 24 hours read (#1195).
        for q, day in (("지난주 수요일 로그", "2026-12-16"), ("이번 주 월요일 로그", "2026-12-21")):
            self.assertEqual(timewin.parse_window(q, now)[0], at(day), q)
        for said, a, b in (("2026-12-20T23:59", "2026-12-07", "2026-12-14"), ("2026-12-21T00:00", "2026-12-14", "2026-12-21"),
                           ("2027-01-01T10:00", "2026-12-21", "2026-12-28"), ("2027-01-04T00:05", "2026-12-28", "2027-01-04")):
            self.assertEqual(timewin.parse_window("지난주 로그", at(said))[:2], (at(a), at(b)), said)
            self.assertEqual(timewin.parse_window("이번 주 로그", at(said))[:2], (at(b), at(said)), said)

    def test_one_of_two_days(self):
        # #1170 Q-8. Not the other day at once, or a clock, a range or a third day beside them: as it was.
        from logs_mcp.timewin import KST

        def at(text):
            return int(dt.datetime.fromisoformat(text).replace(tzinfo=KST).timestamp() * 1000)
        now, today, yesterday = at("2026-12-22T14:00"), at("2026-12-22"), at("2026-12-21")
        for q in ("어제 말고 오늘 로그", "어제가 아니라 오늘 에러 로그", "esx08 어제가 아닌 오늘 로그"):
            self.assertEqual(timewin.parse_window(q, now), (today, now, "오늘 0시부터"), q)
        for q in ("어제 아니면 오늘 로그", "오늘 아니면 어제 로그"):
            self.assertEqual(timewin.parse_window(q, now), (yesterday, now, "어제 0시부터"), q)
        for q in ("오늘이 아니라 어제 로그", "오늘 말고 어제 로그", "그제 말고 어제 로그", "어제와 오늘 비교 로그", "어제 대비 오늘 로그",
                  "어제 말고도 오늘 로그", "어제 로그 말고 오늘 로그", "어제 말고 오늘부터 로그", "어제 말고 오늘과 비교 로그", "그제, 어제 말고 오늘 로그"):
            self.assertEqual(timewin.parse_window(q, now), (yesterday, today, "어제 하루"), q)
        self.assertEqual(timewin.parse_window("어제 말고 오늘 3시간 로그", now)[2], "지난 3시간")
        # With a clock the day turned down was the one read (sentence QA of 725d5b1f): the hour is of the day that is kept.
        for q, day in (("어제 말고 오늘 9시 로그", today), ("어제 아니면 오늘 9시 로그", yesterday)):
            self.assertEqual(timewin.parse_window(q, now)[2], "그 시각 앞뒤 1시간", q)
            self.assertEqual(timewin.parse_window(q, now)[0], day + 8 * 3600 * 1000, q)

    def test_since_yesterday_and_counted_days(self):
        # #1170: "어제부터 오늘까지" ended last midnight, and "지난 이틀 동안" was the default 24 hours.
        from logs_mcp.timewin import KST

        def at(text):
            return int(dt.datetime.fromisoformat(text).replace(tzinfo=KST).timestamp() * 1000)
        now, today, yesterday, day = at("2026-12-22T14:00"), at("2026-12-22"), at("2026-12-21"), 86_400_000
        for q in ("어제부터 오늘까지 로그", "어제부터 지금까지 esx08 로그", "어제부터 에러 로그", "어제 이후 로그"):
            self.assertEqual(timewin.parse_window(q, now), (yesterday, now, "어제 0시부터"), q)
        for q in ("어제까지 로그", "어제부터 이틀 동안 로그", "어제부터 하루 동안 로그", "어제부터 내일까지 로그", "어제부터 오늘 새벽까지 로그"):
            self.assertEqual(timewin.parse_window(q, now), (yesterday, today, "어제 하루"), q)
        self.assertEqual(timewin.parse_window("어제부터 3시간 동안 로그", now)[2], "지난 3시간")
        self.assertEqual(timewin.parse_window("어제 18시부터 로그", now), (yesterday + 18 * 3600 * 1000, now, "그 시각부터 지금까지"))
        for q, n in (("지난 이틀 동안 로그", 2), ("최근 이틀 에러 로그", 2), ("사흘 동안 로그", 3), ("나흘간 로그", 4), ("지난 열흘 동안 로그", 10), ("최근 이틀에 5번 난 에러 로그", 2)):
            self.assertEqual(timewin.parse_window(q, now), (now - n * day, now, f"지난 {n}일"), q)
        for q in ("이틀에 한 번 나는 에러 로그", "이틀마다 나는 에러 로그", "이틀 간격으로 로그", "이틀 전 로그", "하루이틀 동안 로그"):
            self.assertTrue(timewin.parse_window(q, now)[2].startswith("기본 24시간"), q)
        for q, how in (("지난주 이틀 동안 로그", "지난주(월~일)"), ("오늘까지 이틀 동안 로그", "오늘 0시부터"), ("최근 이틀마다 나는 에러 로그", "지난 1시간")):
            self.assertEqual(timewin.parse_window(q, now)[2], how, q)

    def test_the_day_before_yesterday_and_two_days(self):
        # "그제" was not read (the default 24 hours), and "어제와 오늘" ended last midnight.
        from logs_mcp.timewin import KST

        def at(text):
            return int(dt.datetime.fromisoformat(text).replace(tzinfo=KST).timestamp() * 1000)
        now, today, yesterday, before, day = at("2026-12-22T14:00"), at("2026-12-22"), at("2026-12-21"), at("2026-12-20"), 86_400_000
        for q in ("어제와 오늘 로그", "어제 오늘 에러 로그", "어제~오늘 로그", "어제랑 오늘 esx08 로그", "어제, 오늘 로그", "logs since yesterday", "errors since yesterday until now",
                  "오늘과 어제 로그", "오늘 어제 로그", "errors from yesterday until now", "errors from yesterday to today"):
            self.assertEqual(timewin.parse_window(q, now), (yesterday, now, "어제 0시부터"), q)
        for q in ("그제 로그", "그저께 에러 로그", "어제 말고 그제 로그", "어제가 아니라 그저께 로그"):
            self.assertEqual(timewin.parse_window(q, now), (before, yesterday, "그저께 하루"), q)
        for q in ("그제부터 로그", "그저께부터 지금까지 로그", "그제부터 오늘까지 로그", "그제와 오늘 로그"):
            self.assertEqual(timewin.parse_window(q, now), (before, now, "그저께 0시부터"), q)
        for q in ("그제와 어제 로그", "그제~어제 로그", "그제부터 어제까지 로그", "그제 아니면 어제 로그", "어제와 그제 로그", "어제 그제 로그"):
            self.assertEqual(timewin.parse_window(q, now), (before, today, "그저께~어제"), q)
        for q, n in (("이틀 전부터 에러 로그", 2), ("사흘 전부터 로그", 3), ("3일 전부터 로그", 3)):
            self.assertEqual(timewin.parse_window(q, now), (now - n * day, now, f"지난 {n}일"), q)
        # Compared, a clock, a third day, another order: as it was.
        for q in ("어제와 오늘 비교 로그", "어제와 오늘 로그 차이", "어제와 오늘 새벽 로그", "그제 대비 어제 로그", "그제, 어제, 오늘 로그", "어제 로그와 오늘 알림",
                  "yesterday logs", "logs from yesterday", "logs from yesterday to noon", "logs since yesterday morning", "logs since yesterday 3pm", "logs since yesterday until noon"):
            self.assertEqual(timewin.parse_window(q, now), (yesterday, today, "어제 하루"), q)
        for q in ("엊그제 로그", "엊그제부터 로그"):
            self.assertTrue(timewin.parse_window(q, now)[2].startswith("기본 24시간"), q)
        for q in ("그제 패치 후부터 로그", "그제 점검 이후 esx08 로그", "그제 esx08 재부팅 후 에러 로그", "그제 패치한 뒤로 나는 에러 로그"):
            self.assertEqual(timewin.parse_window(q, now), (before, now, "그저께 0시부터"), q)
        for q in ("그제 업그레이드한 esx08 로그", "그저께 교체된 호스트 로그"):                          # what was worked on, not when the lines are from
            self.assertTrue(timewin.parse_window(q, now)[2].startswith("기본 24시간"), q)
        for q in ("그제 발생한 에러 로그", "그제 난 에러 로그"):
            self.assertEqual(timewin.parse_window(q, now)[2], "그저께 하루", q)
        self.assertEqual(timewin.parse_window("지난주 그제 로그", now)[2], "지난주(월~일)")
        self.assertEqual(timewin.parse_window("어제와 오늘 최근 3시간 로그", now)[2], "지난 3시간")

    def test_a_time_of_the_day_before_yesterday(self):
        # The rule yesterday has; "그제 15시" was the last 24 hours, which do not hold it. A half day is that half.
        from logs_mcp.timewin import KST

        def at(text):
            return int(dt.datetime.fromisoformat(text).replace(tzinfo=KST).timestamp() * 1000)
        now = at("2026-12-22T14:00")
        for q, a, b, how in (("그제 15시 로그", "2026-12-20T14:00", "2026-12-20T16:00", "그 시각 앞뒤 1시간"),
                             ("그저께 14:30 로그", "2026-12-20T13:30", "2026-12-20T15:30", "그 시각 앞뒤 1시간"),
                             ("그제 오후 3시부터 로그", "2026-12-20T15:00", "2026-12-22T14:00", "그 시각부터 지금까지"),
                             ("그제 9시까지 로그", "2026-12-20", "2026-12-20T09:00", "그 날 0시부터 그 시각까지"),
                             ("그제 14시~16시 로그", "2026-12-20T14:00", "2026-12-20T16:00", "그 시간대"),
                             ("그제 22시부터 어제 2시까지 로그", "2026-12-20T22:00", "2026-12-21T02:00", "그 시간대"),
                             ("그제 9시부터 어제 18시까지 로그", "2026-12-20T09:00", "2026-12-21T18:00", "그 시간대"),
                             ("어제 18시부터 오늘 8시까지 로그", "2026-12-21T18:00", "2026-12-22T08:00", "그 시간대"),
                             ("어제 14시부터 16시까지 로그", "2026-12-21T14:00", "2026-12-21T16:00", "그 시간대"),
                             ("그제 15시 말고 어제 15시 로그", "2026-12-21T14:00", "2026-12-21T16:00", "그 시각 앞뒤 1시간"),
                             ("그제 오후 로그", "2026-12-20T12:00", "2026-12-21", "그제 오후"), ("어제 오전 로그", "2026-12-21", "2026-12-21T12:00", "어제 오전"),
                             ("오늘 오후 로그", "2026-12-22T12:00", "2026-12-22T14:00", "오늘 오후"),
                             # Not cut to a half: an open end, two halves, a comparison, another part of the day.
                             ("어제 오후부터 로그", "2026-12-21", "2026-12-22", "어제 하루"), ("어제 오전 오후 로그", "2026-12-21", "2026-12-22", "어제 하루"),
                             ("어제 오후 로그 비교", "2026-12-21", "2026-12-22", "어제 하루"), ("그제 새벽 로그", "2026-12-20T00:00", "2026-12-20T06:00", "그저께 새벽(0~6시)")):
            self.assertEqual(timewin.parse_window(q, now), (at(a), at(b), how), q)
        morning = at("2026-12-22T09:00")                                    # this afternoon has not come: today as before
        self.assertEqual(timewin.parse_window("오늘 오후 로그", morning), (at("2026-12-22"), morning, "오늘 0시부터"))

    def test_days_ago_until_a_day(self):
        from logs_mcp.timewin import KST

        def at(text):
            return int(dt.datetime.fromisoformat(text).replace(tzinfo=KST).timestamp() * 1000)
        now = at("2026-12-22T14:00")
        for q, a, b in (("3일 전부터 어제까지 로그", "2026-12-19", "2026-12-22"), ("사흘 전부터 어제까지 로그", "2026-12-19", "2026-12-22"),
                        ("5일 전부터 그제까지 로그", "2026-12-17", "2026-12-21")):
            self.assertEqual(timewin.parse_window(q, now)[:2], (at(a), at(b)), q)
        for q in ("3일 전부터 로그", "3일 전부터 오늘까지 로그"):
            self.assertEqual(timewin.parse_window(q, now)[:2], (now - 3 * 86_400_000, now), q)
        self.assertEqual(timewin.parse_window("1일 전부터 그제까지 로그", now)[2], "지난 1일")          # no such stretch: as it was

    def test_a_week_with_its_end_said(self):
        # "지난주부터 어제까지" was yesterday and "지난주 월요일부터 금요일까지" the last seven days (weekuntil.py, as Operations reads them).
        from logs_mcp.timewin import KST

        def at(text):
            return int(dt.datetime.fromisoformat(text).replace(tzinfo=KST).timestamp() * 1000)
        now = at("2026-12-22T14:00")
        for said, a, b in (("지난주부터 어제까지", "2026-12-14", "2026-12-22"), ("지난주 월요일부터 금요일까지", "2026-12-14", "2026-12-19"),
                           ("이번 주 월요일까지", "2026-12-21", "2026-12-22"), ("지난주 월요일부터", "2026-12-14", "2026-12-22T14:00"),
                           ("금요일부터 월요일까지", "2026-12-18", "2026-12-22")):
            self.assertEqual(timewin.parse_window(f"{said} esx08 로그", now), (at(a), at(b), said), said)
        self.assertEqual(timewin.parse_window("지난주부터 수요일까지 로그", now), (now - 7 * 86_400_000, now, "지난 7일; '지난주부터 수요일까지' 의 끝은 읽지 못함"))
        self.assertEqual(timewin.parse_window("지난주 수요일 로그", now), (at("2026-12-16"), at("2026-12-17"), "그날 하루"))        # the last seven days until 12-25 (#1195)
        self.assertEqual(timewin.parse_window("월요일부터 목요일 18시까지 에러 로그", now)[2], "기본 24시간(default); '월요일부터 목요일 18시까지' 의 끝은 읽지 못함")
        # A due date is not the period (QA on 3d01ce1): the other period said is.
        for q, how in (("3일 전 9시 30분부터 어제 저녁까지 에러 로그", "3일 전 9시 30분부터 어제까지; '저녁' 은(는) 몇 시인지 읽지 못함"), ("3일 전부터 어제 18시까지 에러 로그", "3일 전 0시부터 어제 18시까지"),
                       ("3일 전부터 어제까지 밤 11시 에러", "3일 전 0시부터 어제까지; '밤' 은(는) 몇 시인지 읽지 못함"), ("닷새 전부터 에러 로그", "지난 5일"), ("2주 전부터 에러 로그", "지난 2주"),
                       ("이틀 전부터 오늘 아침까지 에러 로그", "지난 2일; '아침' 은(는) 몇 시인지 읽지 못함"), ("3일 전 9시부터 에러 로그", "3일 전 9시부터 지금까지"),
                       ("12월 20일부터 25일까지 에러 로그", "그 기간"), ("월요일부터 에러 로그", "월요일부터"), ("월요일 저녁부터 어제까지 에러 로그", "월요일 저녁부터 어제까지; '저녁' 은(는) 몇 시인지 읽지 못함"),
                       ("이번 주 금요일까지 보고할 최근 에러 로그", "지난 1시간"), ("오늘 18시까지 보고할 어제 에러 로그", "어제 하루"),
                       ("3일 전 자정부터 에러 로그", "3일 전 0시부터 지금까지"), ("3일 전 자정부터 어제 자정까지 에러 로그", "3일 전 0시부터 어제까지"),
                       ("닷새 전부터 그저께까지 에러 로그", "5일 전 0시부터 그저께까지"), ("일주일 전부터 그저께까지 에러 로그", "7일 전 0시부터 그저께까지"),
                       ("그저께부터 금일까지 에러 로그", "그저께 0시부터"), ("사흘 전부터 오늘까지 에러 로그", "지난 3일"), ("이번 주 어제까지 말고 오늘 에러 로그", "오늘 0시부터"),
                       ("이번 주 금요일까지 보고할 오늘 에러 로그", "오늘 0시부터"), ("이번 주 금요일까지 보고할 지난 24시간 esx08 에러 로그", "지난 24시간"),
                       ("이번 주 금요일까지 조치할 어제 에러 로그", "어제 하루"), ("이번 주 금요일까지 보고할 최근 1시간 로그", "지난 1시간"),
                       ("월요일부터 금요일까지 보고할 오늘 에러 로그", "오늘 0시부터"),
                       ("이번 주 금요일까지 보고할 지난주 에러 로그", "지난주(월~일)"), ("이번 주 금요일까지 보고할 그제 에러 로그", "그저께 하루"),
                       ("지난주 월요일부터 이번 주 월요일까지 에러 로그", "지난주 월요일부터 이번 주 월요일까지"),
                       ("지난주 수요일까지 에러 로그", "지난주 수요일까지"), ("이번 주 수요일까지 에러 로그", "이번 주 수요일까지"), ("지난주 월요일부터 어제까지 에러 로그", "지난주 월요일부터 어제까지")):
            self.assertEqual(timewin.parse_window(q, now)[2], how, q)

    def test_a_calendar_week_is_not_called_recent(self):
        from logs_mcp.service import _RELATIVE_HOW
        self.assertIsNone(_RELATIVE_HOW.match("지난주(월~일)"))
        self.assertIsNotNone(_RELATIVE_HOW.match("지난 7일"))

    def test_korean_periods(self):
        self.assertEqual(timewin.parse_window("지난 6시간 esx08 로그")[2], "지난 6시간")
        self.assertIn("어젯밤", timewin.parse_window("어젯밤 esx08 에 무슨 일")[2])
        self.assertEqual(timewin.parse_window("9월 21일 esx08 로그")[2], "그날 하루")
        s, e, how = timewin.parse_window("10-14 02:00 로그")
        self.assertEqual(how, "그 시각 앞뒤 1시간")
        self.assertEqual(e - s, 2 * 3600 * 1000)

    def test_object_name(self):
        self.assertEqual(timewin.object_name("esx08 로그에 Xid 79 있어?"), "esx08")
        self.assertEqual(timewin.object_name("L40S GPU 로그"), "")


class TestPatterns(unittest.TestCase):
    def test_every_builtin_pack_loads(self):
        idx = PatternIndex.load([])
        self.assertEqual(idx.errors, [])
        for pack in ("nvidia-gpu", "lenovo-xcc", "intel-xeon", "arista-eos", "linux",
                     "windows-events", "vmware-esxi", "vmware-nsx", "vmware-vcenter"):
            self.assertIn(pack, idx.packs)

    def test_lines_from_the_lab_stack_are_classified(self):
        idx = PatternIndex.load([])
        cases = {
            "NVRM: Xid (PCI:0000:3b:00): 79, pid=1, GPU has fallen off the bus.": "nvidia.xid79",
            "NVRM: Xid (PCI:0000:3b:00): 48, pid=1, DBE (double bit error)": "nvidia.xid_ecc_dbe",
            "FQXSPMA0011G: Memory DIMM 3 uncorrectable error": "xcc.memory",
            "Ethernet12: %LINEPROTO-5-UPDOWN: Line protocol on Interface Ethernet12, changed state to down": "arista.link_down",
            "kernel: INFO: task java:123 blocked for more than 120 seconds.": "linux.hung",
            "Microsoft-Windows-Kernel-Power EventID: 41 The system has rebooted": "win.41",
            "mce: [Hardware Error]: Machine check events logged": "intel.mce_linux",
            "vobd: Lost access to volume 5f1c-... due to connectivity issues": "esxi.vmfs_hb",
            "vmkernel: APD start for device naa.600...": "esxi.apd",
        }
        for text, pid in cases.items():
            with self.subTest(text):
                self.assertEqual(idx.classify(text).id, pid)

    def test_tcp_congestion_control_is_not_vsan_congestion(self):
        idx = PatternIndex.load([])
        line_ = ('2026-10-15T16:15:57.186Z esx10.rainbow.lab Hostd 2099813 - [esx@4413 sub="Libs" '
                 'user="dcui:vsanmgmtd"] NetstackInstanceImpl: congestion control algorithm: newreno')
        self.assertNotEqual(getattr(idx.classify(line_), "id", None), "esxi.vsan_congestion")
        self.assertEqual(idx.classify("vmkernel: vSAN DOM: congestion detected on disk group").id,
                         "esxi.vsan_congestion")

    def test_healthy_vm_lines_on_a_vsan_host_are_not_critical(self):
        # 100-question run 2026-10-17: esx09 showed "vSAN 디스크 장애" and "PSOD" as CRITICAL from
        # hostd's per-VM lines (datastore path vsan:..., class Devices::Disk) and a VM's panic handler.
        idx = PatternIndex.load([])
        for text in ('2026-10-15T16:40:00.775Z esx09.rainbow.lab Hostd 2099794 - [esx@4413 sub="Vigor.Vmsvc.vm:'
                     '/vmfs/volumes/vsan:52f8489d971610e6-8041f9f610fc7a5a/e001d16a-da39/vm.vmx"] Disk device '
                     'scsi0:0 open failed: Device or resource busy',
                     'Hostd: Get vigor fields VigorCpp::Devices::Disk::Shared translated error failed',
                     '2026-10-15T16:40:01.145Z esx09.rainbow.lab vmkernel - - [esx@4413] cpu87:12129973)User: '
                     '7180: vmx-vmPanic: set panic handler to 12129973 with signal 10'):
            with self.subTest(text):
                got = idx.classify(text)
                self.assertNotIn(getattr(got, "id", None), ("esxi.vsan_disk", "esxi.psod"))
        self.assertEqual(idx.classify("vmkernel: vSAN: disk naa.5000 marked unhealthy, permanent error").id,
                         "esxi.vsan_disk")
        self.assertEqual(idx.classify("vmkernel: LSOMCommon: SSD naa.1 error, I/O failed").id, "esxi.vsan_disk")
        self.assertEqual(idx.classify("vmkernel: @BlueScreen: #PF Exception 14 in world 2099").id, "esxi.psod")

    def test_coloured_container_info_lines_are_info(self):
        # harbor's "stdout F \x1b[90m... \x1b[32mINFO\x1b[0m ... Successfully created or updated Pod CR" was an
        # error candidate and, with a pod spec in it, a certificate failure (100-question run).
        idx = PatternIndex.load([])
        for text in ('2026-10-15T16:40:03.861Z stdout P \x1b[90m2026-10-15 16:40:03.000\x1b[0m \x1b[32mINFO\x1b[0m '
                     '\x1b[33mutils.go:336\x1b[0m \x1b[1mSuccessfully created or updated Pod CR\x1b[0m Pod="&Pod{'
                     'Volumes:[certificate:harbor-tls],Conditions:[{Type:Initialized,Status:True,LastProbeTime:2026-10-15,'
                     'LastTransitionTime:2026-10-15}],Lease:{expired:false}}"',
                     'stdout F [90m2026-10-15 16:40:03.000[0m [32mINFO[0m [33mutils.go:336[0m ok failed=0',
                     'stderr F I1016 16:40:03.123456       1 controller.go:12] reconcile failed=0'):
            with self.subTest(text):
                self.assertTrue(is_quiet(text), parse_line(text))
                self.assertNotEqual(getattr(idx.classify(text), "id", None), "esxi.cert")
        self.assertFalse(is_quiet("stderr F W1016 16:40:03.1 1 logging.go:9] grpc: failed to connect"))
        self.assertTrue(idx.classify("Hostd: NetstackInstanceImpl: congestion control algorithm: newreno") is None)

    def test_records_that_only_look_like_errors_stay_out_of_the_unclassified_table(self):
        # 100-question run 2026-10-17 (f47f136): these filled esx09's and the Supervisor's tables.
        from logs_mcp.patterns import is_noise
        for text in ("vsantraceUrgent: 2026-10-15T16:40:00.1 [12] [cpu40] [] DOMTraceCompSchedStats3:212: "
                     "{'num complete IO': 3, 'avg IO Congestion': 0}",
                     'stdout F lized,Status:True,LastProbeTime:2026-10-15 16:40:00 +0000 UTC,Reason:,Message:,},',
                     '{"state":"OK","timestamp":1,"messages":null,"errors":null,"data":"no-op","Trigger":"daemon"}'):
            with self.subTest(text):
                self.assertTrue(is_noise(text))
        self.assertTrue(is_quiet('{"time":"2026-10-16T16:40:00Z","remote_ip":"10.0.0.1","method":"POST",'
                                 '"uri":"/appplatform/authorize?timeout=3s","user_agent":"x","status":200,"error":""}'))
        self.assertFalse(is_quiet('{"level":"error","logger":"kc","msg":"failed to update managedFields"}'))
        self.assertFalse(is_quiet('{"uri":"/x","status":500,"error":"boom"}'))

    def test_one_message_with_different_blobs_is_one_row(self):
        from logs_mcp.patterns import template
        a = template('vsansystem: vsanSpbm: XML conversion failed for blob: {"replicaPreference":"Performance"}')
        b = template('vsansystem: vsanSpbm: XML conversion failed for blob: {"stripeWidth":1,"force":false}')
        self.assertEqual(a, b)
        self.assertEqual(template("vsantraceUrgent: 2026-10-15T16:40:00.1 x"),
                         template("vsantraceUrgent: 2026-10-16T01:02:03.9 x"))

    def test_qa_round_lines_keep_their_meaning(self):
        # QA 2026-10-17: what the narrowed patterns must still catch, and what is not a fault.
        from logs_mcp.patterns import is_noise
        idx = PatternIndex.load([])
        caught = {
            # The appliance's own expired certificate is vc.cert_expired since #106 (2026-10-29).
            "vpxd: java.security.cert.CertificateExpiredException: NotAfter: Mon Oct 12 2026": "vc.cert_expired",
            "Certificate 'CN=ks-vcs9-mgmt.rainbow.lab, OU=VMware Engineering, O=VMware, L=Palo Alto, "
            "ST=California, C=US' has expired": "esxi.cert",
            "SSL alert received: CERTIFICATE_EXPIRED": "esxi.cert",
            "vsanmgmtd: vSAN Health: Disk 'Local NVMe Disk (t10.NVMe____Dell_Express_Flash_PM1725b_3.2TB_SFF"
            "___________0123456789ABCDEF)' on host esx08.rainbow.lab has failed": "esxi.vsan_disk",
            "vsandevicemonitord: Disk naa.5000c500 is marked as unhealthy by vSAN": "esxi.vsan_disk",
            'vobd: [esx.problem.vmsyslogd.remote.failure] The host "SSL://ks-logs.rainbow.lab:6514" has become '
            "unreachable. Remote logging to this host has stopped.": "esxi.syslog_remote",
            "Fdm: Guest heartbeat is lost (red). VM:/vmfs/volumes/vsan:52f8/x/esx10-holodeck-01b.vmx": "esxi.ha_vm_reset",
        }
        for text, pid in caught.items():
            with self.subTest(text):
                self.assertEqual(getattr(idx.classify(text), "id", None), pid)
        self.assertFalse(is_noise('kubelet: E1016 16:40:00.1 1 status.go:1] "Failed to update status for pod" '
                                  'err="etcdserver: request timed out" LastProbeTime:2026-10-16'))
        for text in ("Hostd: Clear APD state for 'vdisk' object", "Fdm: ICMP reply for non-existent pinger 3 "
                     "(id=isolationPinger)", "Fdm: hostId=host-12 state=Slave master=host-10 isolated=false"):
            with self.subTest(text):
                self.assertTrue(is_noise(text))
        self.assertFalse(is_quiet('{"level":"error","msg":"authorize failed","uri":"/a","status":200}'))

    def test_an_esxi_datastore_out_of_space_is_not_the_vcenter_disk(self):
        # Lab 2026-10-19: this vmkernel line was "vCenter 디스크 가득 참" with /storage/log advice.
        idx = PatternIndex.load([])
        esx = ("2026-10-18T09:22:37.792Z esx10.rainbow.lab vmkernel - - [esx@4413] cpu32:12990947)Fil6: 4423: "
               "'esx10-datastore-bay8': Fil6 file IO (<FD c38 r3>) : No space left on device")
        self.assertEqual(idx.classify(esx).id, "esxi.datastore_full")
        self.assertEqual(idx.classify("vpxd: write /storage/log/vmware/vpxd.log: No space left on device").id,
                         "vc.disk_full")
        # Issue #21 (showcase F2 NFS VM): a Linux VM's line is not the appliance's partition.
        nfs = ("sc-nfs: NFS export /export/sc-ds is full: used 99% (7.9G of 8.0G) -- "
               "clients get No space left on device")
        hit = idx.classify(nfs)
        self.assertNotEqual(getattr(hit, "id", ""), "vc.disk_full", hit)
        self.assertEqual(idx.classify("vmon[1234]: vsphere-ui failed: No space left on device").id,
                         "vc.disk_full")

    def test_numbers_glued_to_numbers_fold_too(self):
        from logs_mcp.patterns import template
        self.assertEqual(template("vobd: 2345670us: [vob.user.x] host unreachable"),
                         template("vobd: 9us: [vob.user.x] host unreachable"))
        self.assertEqual(template("vsantraceUrgent: [cpu45] x"), template("vsantraceUrgent: [cpu0] x"))
        self.assertIn("esx08", template("esx08 something"))

    def test_vcf_automation_context_brackets_do_not_split_rows_or_hide_the_message(self):
        from logs_mcp.patterns import template, is_noise
        a = template("WARN event-broker [host='ebs-app-7f9c8d6b5a-5wvt7' thread='main-pool-3' "
                     "user='service-account-approval-serviceaccount' org='' trace='4a1b2c3d4e5f6a7b' "
                     "request-trace='9f8e7d6c5b4a3f2e'] c.v.a.e.EventBroker: subscription timed out")
        b = template("WARN event-broker [host='ebs-app-7f9c8d6b5a-5wvt7' thread='main-pool-9' "
                     "user='service-account-cgs-serviceaccount' org='' trace='1234abcd5678ef90'] "
                     "c.v.a.e.EventBroker: subscription timed out")
        self.assertEqual(a, b)
        self.assertIn("subscription timed out", a)
        # 0x inside a name is not a hex number.
        self.assertIn("29871960xgdp.vmx", template("VM /vmfs/x/pais-agent-ses-29871960xgdp.vmx: stopped"))
        self.assertIn("0x#", template("ioCtx: 0x45850cd280c0, world: 1"))
        self.assertTrue(is_noise("kubelet-watchdog: No image pull failure found"))
        self.assertTrue(is_noise("kubelet-watchdog: Checking image pull failure and attempt to pull it using ctr"))
        self.assertFalse(is_noise("kubelet: Failed to pull image \"x\": image pull failure"))

    def test_a_json_error_body_keeps_what_it_says(self):
        from logs_mcp.patterns import template
        a = template('NSX: Request failed: {"httpStatus":"BAD_REQUEST","error_message":"Realization failed for t0"}')
        b = template('NSX: Request failed: {"httpStatus":"BAD_REQUEST","error_message":"The path is invalid"}')
        self.assertNotEqual(a, b)
        self.assertIn("Realization failed", a)

    def test_kubernetes_lines_are_not_a_lenovo_drive_failure(self):
        # Lab 2026-10-16: a Supervisor controller-runtime error was shown as "드라이브 장애·예측 경고(PFA)".
        idx = PatternIndex.load([])
        for text in ('{"level":"error","logger":"controller-runtime.cache.UnhandledError","msg":"Failed to watch",'
                     '"error":"failed to list *v1.CSIDriver: the server could not find the requested resource"}',
                     "vsphere-csi-driver: failed to attach volume pvc-12 to node 423c8ee7",
                     "panic: runtime error: index out of range [3] with length 3 array offline"):
            with self.subTest(text):
                got = idx.classify(text)
                self.assertNotEqual(getattr(got, "id", None), "xcc.drive")
        for text in ("FQXSPSS4004I: Drive 3 in the enclosure/chassis (MTM-SN: ...) has a predictive failure (PFA)",
                     "Drive 2 fault detected", "RAID array virtual drive 0 degraded"):
            with self.subTest(text):
                self.assertEqual(idx.classify(text).id, "xcc.drive")

    def test_a_site_pack_overrides_a_builtin_pattern(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "site.json"), "w", encoding="utf-8") as f:
                json.dump({"pack": "site", "patterns": [{"id": "nvidia.xid79", "component": "GPU",
                           "severity": "critical", "match": ["Xid.*79"], "title": "사이트 문구"}]}, f)
            idx = PatternIndex.load([d])
            self.assertEqual(idx.classify("NVRM: Xid (x): 79").title, "사이트 문구")


class TestLogsQuery(unittest.TestCase):
    def test_patterns_are_counted_with_the_window_and_host_in_the_first_line(self):
        out = run(service().query("지난 1시간 esx08 로그에 오류 있어?"))
        reply = out["reply"]
        self.assertIn("esx08", reply.splitlines()[0])
        self.assertIn("지난 1시간", reply)
        self.assertIn("GPU 가 PCIe 버스에서 떨어짐(Xid 79) | NVIDIA GPU | CRITICAL | 2", reply)
        self.assertIn("업링크 이중화 손실", reply)
        self.assertIn("미분류 오류 후보", reply)          # "hostd ... failed" is not a known pattern
        self.assertNotIn("esx09", reply)

    def test_zero_lines_is_said_as_zero_lines_with_where_to_look(self):
        out = run(service().query("지난 1시간 esx99 로그"))
        self.assertIn("전체 0줄", out["reply"])
        self.assertIn("판단할 로그 없음", out["reply"])
        self.assertIn("syslog", out["reply"])

    def test_a_failed_search_is_a_failure_not_zero_lines(self):
        out = run(service(FakeClient(fail="search")).query("지난 1시간 esx08 로그"))
        self.assertEqual(out["error"], "search")
        self.assertIn("조회 실패", out["suggested_reply"])
        self.assertNotIn("0줄", json.dumps(out, ensure_ascii=False))

    def test_the_answer_fits_the_cap(self):
        many = LINES + [line(f"esx{i:02d}.lab", f"NVRM: Xid (PCI:{i}): {c}, x" , 5)
                        for i, c in enumerate([13, 31, 43, 48, 63, 64, 92, 94, 119] * 3)]
        for cap in (1000, 1500, 2800):
            with self.subTest(cap=cap):
                out = run(service(FakeClient(many), cap=cap).query("지난 1시간 로그 오류"))
                self.assertLessEqual(wire_len(out), cap + 200)   # head alone may not shrink


class TestIncident(unittest.TestCase):
    def test_the_most_severe_alert_leads_and_its_host_logs_are_read_from_an_hour_before(self):
        client = FakeClient()
        out = run(service(client).incident("오늘 esx08 장애 원인이 뭐야?", name="esx08"))
        reply = out["reply"]
        self.assertIn("GPU is not responding", reply.splitlines()[0])       # CRITICAL before IMMEDIATE
        self.assertIn("조건에 맞는 알림 2건", reply)
        self.assertIn("Xid 79", reply)
        alert_call = [c for c in client.ops_calls if c[1] == "/alerts/query"][0]
        self.assertEqual(sorted(alert_call[3]["resource-query"]["resourceId"]), ["h8", "tn8"])
        window = out["used"]["window"]
        self.assertLessEqual(window[0], NOW - 89 * MIN)                    # alert at -30 min, minus 60

    def test_related_documents_come_from_the_kb_bundles(self):
        # Vendor documents live in kb/logs; a GPU line is explained only from there.
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as cache:
            d = os.path.join(root, "logs")
            os.makedirs(d)
            with open(os.path.join(d, "xid79.md"), "w", encoding="utf-8") as f:
                f.write("# GPU has fallen off the bus (Xid 79)\n\nA GPU that has fallen off the bus "
                        "stops answering on PCIe. Check power, thermals and the PCIe slot.\n")
            docs = DocSearch([d], cache, min_score=1)
            out = run(service(docs=docs).incident("오늘 esx08 장애 원인", name="esx08"))
            self.assertIn("관련 문서(Related KB/docs)", out["reply"])
            self.assertIn("fallen off the bus", out["reply"])
            # The same document under a Broadcom directory is not used for a GPU line.
            other = os.path.join(root, "vcenter")
            os.rename(d, other)
            out = run(service(docs=DocSearch([other], cache, min_score=1)).incident("오늘 esx08 장애 원인", name="esx08"))
            self.assertNotIn("fallen off the bus (Xid 79) --", out["reply"])

    def test_a_pinned_broadcom_page_is_shown_only_when_the_bundle_has_it(self):
        lines = [line("esx08.rainbow.lab", "vmkernel: APD start for device naa.600", 40)]
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as cache:
            d = os.path.join(root, "vcenter")
            os.makedirs(d)
            with open(os.path.join(d, "kb-318712.md"), "w", encoding="utf-8") as f:
                f.write("# Permanent Device Loss (PDL) and All-Paths-Down (APD) on ESXi host\n\n"
                        "An APD condition occurs when a storage device becomes unavailable to the ESXi host "
                        "and no active paths remain. This article explains how APD and PDL differ.\n")
            out = run(service(FakeClient(lines=lines), docs=DocSearch([d], cache)).incident("오늘 esx08 장애", name="esx08"))
            self.assertIn("KB 318712", out["reply"])
            out = run(service(FakeClient(lines=lines), docs=DocSearch([], cache)).incident("오늘 esx08 장애", name="esx08"))
            self.assertNotIn("KB 318712", out["reply"])

    def test_no_alert_is_said_with_the_window_and_the_filter(self):
        class NoAlerts(FakeClient):
            async def ops(self, method, path, params=None, json=None):
                if path == "/alerts/query":
                    return {"alerts": []}
                return await super().ops(method, path, params, json)
        out = run(service(NoAlerts()).incident("어제 장애 원인"))
        self.assertIn("0건", out["reply"])
        self.assertIn("CRITICAL/IMMEDIATE", out["reply"])

    def test_an_operations_failure_is_not_no_alerts(self):
        out = run(service(FakeClient(fail="ops")).incident("어제 esx08 장애", name="esx08"))
        self.assertIn("조회 실패", out["suggested_reply"])


class TestCorrelate(unittest.TestCase):
    def test_parents_and_children_are_compared_in_the_same_window(self):
        out = run(service().correlate("지난 1시간 esx08 주변 객체 로그 비교", name="esx08", depth=1))
        reply = out["reply"]
        self.assertNotIn("ks-mgmt-cl01 | 부모(parent) 1단계", reply)    # a cluster writes no log of its own
        self.assertIn("비교에서 뺀 관련 객체", reply)
        self.assertIn("ks-gpu-vm01 | 자식(child) 1단계", reply)
        self.assertIn("I/O 대기 정지(hung task)", reply)      # the child VM's line
        self.assertIn("오류 후보가 나온 객체: 3개 (관련 객체 3개 중)", reply)
        self.assertEqual(out["used"]["depth"], 2)            # default two levels
        one = run(service().correlate("지난 1시간 esx08 1단계만 비교", name="esx08", depth=2))
        self.assertEqual(one["used"]["depth"], 1)

    def test_a_name_is_required(self):
        out = run(service().correlate("주변 로그 비교해줘"))
        self.assertIn("대상 이름", out["suggested_reply"])


class TestQAFindings20261014(unittest.TestCase):
    """Each case is a finding of the independent vcf-qa review of 2026-10-14."""

    def test_digits_in_a_name_are_not_a_period(self):
        for q in ("esx08 시간 동기화 오류 로그", "esx08 분석해줘", "vm01 일부 디스크 오류 로그",
                  "vmnic1 일시적 다운", "known issues", "2월 30일 로그", "포트 1/31 다운"):
            with self.subTest(q):
                self.assertTrue(timewin.parse_window(q)[2].startswith("기본"), timewin.parse_window(q))
        self.assertEqual(timewin.parse_window("esx08 시간 동기화 로그 어제")[2], "어제 하루")
        self.assertEqual(timewin.parse_window("1시간 30분 로그")[2], "지난 1시간 30분")
        self.assertEqual(timewin.parse_window("최근 3개월")[2], "지난 3개월")
        s, e, how = timewin.parse_window("어젯밤 2시 esx08")
        self.assertEqual(how, "그 시각 앞뒤 1시간")
        s, e, how = timewin.parse_window("9월 1일부터 9월 3일까지")
        self.assertEqual((e - s) // timewin.DAY, 3)

    def test_device_words_are_not_hosts(self):
        for q in ("vmnic0 링크 다운", "Ethernet12 다운", "XCC3 이벤트", "Tier-0 BGP", "VCF9", "TLS1.2", "AS65001"):
            with self.subTest(q):
                self.assertEqual(timewin.object_name(q), "")
        self.assertEqual(timewin.object_name("vmnic0 링크 다운 esx08"), "esx08")

    def test_the_first_lines_of_a_long_incident_are_read(self):
        # 3 days of noise after the alert, the Xid 79 at its start.
        lines = [line("esx08.lab", "NVRM: Xid (PCI:1): 79, GPU has fallen off the bus.", 3 * 24 * 60)]
        lines += [line("esx08.lab", f"vmkernel: retry {i} failed", 3 * 24 * 60 - 1 - i // 3) for i in range(3000)]
        alerts = [{"alertId": "x", "alertDefinitionName": "GPU", "alertLevel": "CRITICAL", "status": "ACTIVE",
                   "resourceId": "h8", "startTimeUTC": NOW - 3 * 24 * 60 * MIN}]
        svc = service(FakeClient(lines=lines, alerts=alerts))
        out = run(svc.incident("지금 esx08 알림 원인", name="esx08"))
        self.assertIn("Xid 79", out["reply"])                     # active, started 3 days ago
        out = run(svc.query("지난 4일 esx08 로그"))
        self.assertIn("Xid 79", out["reply"])                     # the plain view names it (2026-10-21)
        out = run(svc.query("지난 4일 esx08 로그 분석"))
        self.assertIn("Xid 79", out["reply"])                     # oldest first, past the cap
        self.assertIn("앞 1000줄과 뒤 1000줄", out["reply"])

    def test_esx1_is_not_esx10(self):
        lines = [line("esx10.rainbow.lab", "NVRM: Xid (PCI:1): 79, x", 5),
                 line("esx1.rainbow.lab", "vobd: Lost uplink redundancy on virtual switch vSwitch0", 5)]
        alerts = [{"alertId": "a", "alertDefinitionName": "on esx10", "alertLevel": "CRITICAL", "status": "ACTIVE",
                   "resourceId": "h10", "startTimeUTC": NOW - 10 * MIN},
                  {"alertId": "b", "alertDefinitionName": "on esx1", "alertLevel": "IMMEDIATE", "status": "ACTIVE",
                   "resourceId": "h1", "startTimeUTC": NOW - 10 * MIN}]
        svc = service(FakeClient(lines=lines, alerts=alerts))
        out = run(svc.incident("지금 알림 원인", name="esx1"))
        self.assertIn("on esx1", out["reply"].splitlines()[0])
        self.assertNotIn("Xid 79", out["reply"])
        out = run(svc.query("지난 1시간 esx1 로그"))
        self.assertNotIn("Xid 79", out["reply"])

    def test_naming_the_alert_drops_the_severity_filter(self):
        alerts = [{"alertId": "n", "alertDefinitionName": "NTP time drift", "alertLevel": "WARNING",
                   "status": "ACTIVE", "resourceId": "h8", "startTimeUTC": NOW - 5 * MIN}]
        out = run(service(FakeClient(alerts=alerts)).incident("NTP 알림 원인", name="esx08", alert="NTP"))
        self.assertIn("NTP time drift", out["reply"])

    def test_a_cluster_alert_reads_its_hosts_logs(self):
        alerts = [{"alertId": "c", "alertDefinitionName": "vSAN cluster health is red", "alertLevel": "CRITICAL",
                   "status": "ACTIVE", "resourceId": "c1", "startTimeUTC": NOW - 30 * MIN}]
        out = run(service(FakeClient(alerts=alerts)).incident("vSAN 장애 원인"))
        self.assertEqual(out["used"]["hosts"], ["esx08.rainbow.lab", "esx09.rainbow.lab"])
        self.assertIn("ks-mgmt-cl01 의 호스트", out["reply"])

    def test_a_vsan_cluster_alert_reads_the_hosts_of_its_cluster(self):
        # 100-question run 2026-10-19: "Overall health of vSAN objects" on vSAN Cluster(ks-mgmt-cl01)
        # (VirtualSANDCCluster) was answered "no logs of its own".
        alerts = [{"alertId": "v", "alertDefinitionName": "Overall health of vSAN objects is reporting issues.",
                   "alertLevel": "CRITICAL", "status": "ACTIVE", "resourceId": "vs1", "startTimeUTC": NOW - 30 * MIN}]
        client = FakeClient(alerts=alerts, resources=RESOURCES + [R("vs1", "vSAN Cluster(ks-mgmt-cl01)",
                                                                    "VirtualSANDCCluster")])
        out = run(service(client).incident("가장 심각한 알림 원인 로그 분석"))
        self.assertNotIn("no logs of its own", out["reply"])
        self.assertEqual(out["used"]["hosts"], ["esx08.rainbow.lab", "esx09.rainbow.lab"])

    def test_a_vsan_alert_answer_suggests_what_to_look_at_next(self):
        # Lab 2026-10-19: the full datastore and esx10's vSAN failures were worth a look of their own.
        alerts = [{"alertId": "v", "alertDefinitionName": "Overall health of vSAN objects is reporting issues.",
                   "alertLevel": "CRITICAL", "status": "ACTIVE", "resourceId": "vs1", "startTimeUTC": NOW - 30 * MIN}]
        lines = LINES + [line("esx08.rainbow.lab", "vmkernel: cpu32:1)Fil6: 4423: 'esx08-datastore-bay9': Fil6 file "
                                                   "IO (<FD c38 r3>) : No space left on device", 20),
                         line("esx09.rainbow.lab", "Hostd: OBJLIB-VSANOBJ: VsanObjIoctl: ioctl failed on 52f8", 21)]
        client = FakeClient(alerts=alerts, lines=lines, resources=RESOURCES + [
            R("vs1", "vSAN Cluster(ks-mgmt-cl01)", "VirtualSANDCCluster")])
        out = run(service(client).incident("가장 심각한 알림 원인 로그 분석"))
        self.assertEqual(out["next"], ["여유 공간이 20% 미만인 데이터스토어 있어?",
                                       "vSAN 클러스터별 사용률과 Resync 진행 상황 보여줘", "esx09 vSAN 로그 보여줘"])

    def test_a_failed_relationship_read_is_said(self):
        out = run(service(FakeClient(fail_rel=True)).correlate("esx08 주변 로그", name="esx08"))
        self.assertIn("관계 조회 실패", out["reply"])

    def test_recovery_and_lookalike_lines_are_not_faults(self):
        idx = PatternIndex.load([])
        for text in ("Power supply 1 redundancy has been restored", "PSU 2 input lost has been deasserted",
                     "nfs: server nas01 OK", "Fdm: Selected datastore ds01 for heartbeat",
                     "Core isolation memory integrity is on", "memory allocation failed in app",
                     "Edge node config changed, new state: success", "Oops! something in app",
                     "write: Read-only file system", "%MLAG-6-STATE: MLAG state changed to active",
                     "%BGP-5-ADJCHANGE: peer 10.0.0.1 old state Active event RecvOpen new state OpenSent",
                     "Kernel-Power EventID 42 sleep at 10:41", "Mountpoint /mnt unreachable via ntpclient",
                     "tcp congestion control cubic", "PCIe link up at Gen5"):
            with self.subTest(text):
                p = idx.classify(text)
                self.assertTrue(p is None or p.severity not in ("critical", "error"), (text, p and p.id))

    def test_a_specific_pattern_beats_the_catch_all(self):
        idx = PatternIndex.load([])
        self.assertEqual(idx.classify("FQXSPMA0010I: DIMM 3 correctable error logging limit reached").id,
                         "xcc.memory_ce")

    def test_prefilter_words_are_not_product_names_or_digits(self):
        hints = {h.lower() for h in PatternIndex.load([]).hints()}
        for noisy in ("hostd", "vpxa", "vsan", "path", "storage", "41", "%power", "%fan"):
            self.assertNotIn(noisy, hints)
        for needed in ("failed", "failure", "xid"):
            self.assertIn(needed, hints)

    def test_the_cap_is_kept(self):
        many = LINES + [line(f"esx{i:02d}.lab", f"NVRM: Xid (PCI:{i}): {c}, x", 5)
                        for i, c in enumerate([13, 31, 43, 48, 63, 64, 92, 94, 119] * 3)]
        for cap in (1500, 2800):
            with self.subTest(cap=cap):
                out = run(service(FakeClient(many), cap=cap).query("지난 1시간 로그 오류"))
                self.assertLessEqual(wire_len(out), cap)



class TestSearchFallback(unittest.TestCase):
    """The first lab (9.1.1) answered 403 at /api/v2/logs/search after a fresh token."""

    def test_403_on_current_path_tries_deprecated_path(self):
        import asyncio
        import httpx
        from logs_mcp.api_client import LogsClient
        from logs_mcp.config import Config

        seen = []

        def handler(request):
            path = request.url.path
            seen.append(path)
            if path.endswith("/token/acquire"):
                return httpx.Response(200, json={"token": "t"})
            if path.endswith("/token/exchange"):
                return httpx.Response(200, json={"jwtToken": "j", "services": [
                    {"key": "ops-li", "address": "logs.lab", "addressType": "FQDN"}]})
            if path == "/api/v2/logs/search":
                return httpx.Response(403, json={"errorMessage": "Forbidden"})
            return httpx.Response(200, json={"events": {"hits": []}})

        import os
        env = {"OPS_HOST": "ops.lab", "OPS_USERNAME": "u", "OPS_PASSWORD": "p", "LOGS_HOST": "auto"}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            client = LogsClient(Config.from_env())
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        out = asyncio.run(client.search({"query": {"match_all": {}}, "size": 1}))
        self.assertEqual(out, {"events": {"hits": []}})
        self.assertIn("/api/v2/search", seen)
        self.assertEqual(client._search_path, "/api/v2/search")


class TestTheVsphereBooksAreNoLogDocuments(unittest.TestCase):
    """#1194: how-to pages of the vSphere 9.0 books shared two words with a log line and were offered as its document."""

    LINE = "Failed to allocate memory for the session cache of the virtual machine"

    def _found(self, name):
        page = b"# Allocate Memory Resources to a Virtual Machine\n\n## Allocate Memory Resources to a Virtual Machine\n\n" \
               b"You can change the amount of memory allocated to a virtual machine in its settings.\n"
        with tempfile.TemporaryDirectory() as root:
            folder, cache = os.path.join(root, "vcenter"), os.path.join(root, "cache")
            os.makedirs(folder)
            with tarfile.open(os.path.join(folder, name), "w:gz") as bundle:
                member = tarfile.TarInfo("vsphere90vm-allocate-memory-resources-to-a-virtual-machine.md")
                member.size = len(page)
                bundle.addfile(member, io.BytesIO(page))
            return DocSearch([folder], cache, min_score=0.01).find(self.LINE)

    def test_their_bundle_is_left_out(self):
        self.assertTrue(self._found("addon-other-20261224.tar.gz"))          # the page would be found: the name decides
        self.assertEqual(self._found("addon-vsphere90-manuals-20261224.tar.gz"), [])

    def test_the_repository_bundle_has_that_name(self):
        folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "kb", "vcenter")
        if not os.path.isdir(folder):
            self.skipTest("kb/vcenter not in this checkout")
        self.assertTrue([n for n in os.listdir(folder) if n.startswith("addon-vsphere90-manuals-")])


class TestDocLabel(unittest.TestCase):
    def test_each_kind_of_document_id(self):
        from logs_mcp.service import doc_label
        self.assertEqual([doc_label(k) for k in ("kb-318712", "318712", "vcf91-storage-apd", "xid79", "kb-x")],
                         ["KB 318712", "KB 318712", "VCF 9.1 문서", "문서", "문서"])


class TestHealth(unittest.TestCase):
    """What brcm-setup check prints from logs_server_info, signed in or not."""

    @staticmethod
    def _client(service, search_status):
        import httpx
        from logs_mcp.api_client import LogsClient

        def handler(request):
            path = request.url.path
            if path.endswith("/token/acquire"):
                return httpx.Response(200, json={"token": "t"})
            if path.endswith("/token/exchange"):
                return httpx.Response(200, json={"jwtToken": "j", "services": [service]})
            if search_status != 200:
                return httpx.Response(search_status, json={"errorCode": "E", "errorMessage": "down"})
            return httpx.Response(200, json={"events": {"hits": [{"msgContent": {"fields": [
                {"internalName": "hostname", "value": "esx08"}, {"displayName": "appname", "value": "vobd"}]}}]}})
        client = LogsClient(Config(ops_host="ops.lab", ops_user="u", ops_password="p", logs_host="auto"))
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return client

    def test_signed_in(self):
        svc = {"key": "ops-li", "address": "logs.lab", "port": 9543, "addressType": "FQDN", "basePath": "",
               "certificates": ["x"]}
        info = run(self._client(svc, 200).health())
        self.assertEqual(info["logs_service"], {"key": "ops-li", "address": "logs.lab", "port": 9543,
                                                "addressType": "FQDN"})
        self.assertTrue(info["authenticated"])
        self.assertEqual(info["sample_fields"], ["appname", "hostname"])
        self.assertEqual(info["logs_endpoint"], "https://logs.lab:9543")

    def test_a_failed_search_still_shows_the_exchange_answer(self):
        info = run(self._client({"key": "ops-li"}, 500).health())
        self.assertFalse(info["authenticated"])
        self.assertIn("HTTP 500", info["error"])
        self.assertEqual(info["logs_service"], {"key": "ops-li"})
        info = run(self._client({"key": "other"}, 500).health())
        self.assertEqual(info["logs_service"], "none in the exchange answer")


AUDIT = ('{"kind":"Event","apiVersion":"audit.k8s.io/v1","level":"Metadata","auditID":"0b1c",'
         '"stage":"ResponseComplete","requestURI":"/apis/coordination.k8s.io/v1/leases?timeout=32s",'
         '"requestObject":{"spec":{"resources":{"limits":{"memory":"CE threshold exceeded test"}}}}}')
# An audit record that also carries an error word: searching again without the
# timeout words still brings these back, so the "audit filled the fetch" note
# is what the answer must say. (AUDIT alone is cleared by that second search
# since 2026-10-15; the tests below that are about the note use this one.)
AUDIT_ERR = AUDIT.replace('"stage":"ResponseComplete"', '"stage":"ResponseComplete","reason":"error"')


class TestFirstLab20261015(unittest.TestCase):
    """What the first real Operations for Logs (9.1.1) answer showed."""

    def test_kubernetes_audit_records_are_not_errors(self):
        lines = [line("ks-vsp", AUDIT, 5 + i) for i in range(30)]
        lines.append(line("ks-vsp", "kernel: EXT4-fs error (device sda3): ext4_find_entry", 3))
        client = FakeClient(lines=lines)
        out = run(service(client).query("ks-vsp 지난 30분 오류 로그 보여줘"))
        reply = out["reply"]
        self.assertNotIn("audit", reply)
        self.assertNotIn("SR650", reply)                     # the DIMM pattern on a VM
        self.assertIn("파일시스템", reply)
        # Excluded in the store too, so audit lines do not use up the fetch cap.
        self.assertIn("must_not", client.bodies[1]["query"]["bool"])

    def test_templates_keep_names_with_digits(self):
        from logs_mcp.patterns import template
        self.assertIn("k8s", template("request to /apis/coordination.k8s.io/v1 failed after 32 tries"))
        self.assertIn("after # tries", template("request to /apis/coordination.k8s.io/v1 failed after 32 tries"))

    def test_bare_coverage_wording_once(self):
        lines = [line("esx08", f"vmkernel: retry {i} failed", 1 + i * 0.001) for i in range(1200)]
        # "로그 분석": a bare "esx08 지난 30분 로그" is a plain view since 2026-10-21 (TestPlainLogViewIsPaged).
        out = run(service(FakeClient(lines=lines)).query("esx08 지난 30분 로그 분석"))
        self.assertEqual(out["reply"].count("1000줄"), 2)
        self.assertNotIn("first/last", out["reply"])

    def test_simgak_means_critical_and_an_object_without_logs_is_passed_over(self):
        alerts = [
            {"alertId": "x", "alertDefinitionName": "Objects are not receiving data from adapter instance",
             "alertLevel": "CRITICAL", "status": "ACTIVE", "resourceId": "ct", "startTimeUTC": NOW - 5 * MIN},
            {"alertId": "y", "alertDefinitionName": "GPU is not responding", "alertLevel": "CRITICAL",
             "status": "ACTIVE", "resourceId": "h8", "startTimeUTC": NOW - 30 * MIN},
            {"alertId": "z", "alertDefinitionName": "Host has lost redundant uplinks", "alertLevel": "IMMEDIATE",
             "status": "ACTIVE", "resourceId": "h8", "startTimeUTC": NOW - 1 * MIN},
        ]
        client = FakeClient(alerts=alerts, resources=RESOURCES + [R("ct", "Container", "Container")])
        out = run(service(client).incident("ops 에서 심각 알람 난 객체의 관련 로그 분석해줘", alert="심각"))
        reply = out["reply"]
        self.assertIn("GPU is not responding", reply.splitlines()[0])
        self.assertIn("CRITICAL", reply.splitlines()[0])
        self.assertIn("건너뜀", reply)
        self.assertIn("Xid 79", reply)
        calls = [c[3] for c in client.ops_calls if c[1] == "/alerts/query"]
        self.assertTrue(all(c["alertCriticality"] == ["CRITICAL"] for c in calls))

    def test_an_alert_only_on_an_object_without_logs_says_so(self):
        alerts = [{"alertId": "x", "alertDefinitionName": "Objects are not receiving data from adapter instance",
                   "alertLevel": "IMMEDIATE", "status": "ACTIVE", "resourceId": "ct",
                   "startTimeUTC": NOW - 5 * MIN}]
        client = FakeClient(alerts=alerts, resources=[R("ct", "Container", "Container")])
        out = run(service(client).incident("심각 알람 원인 분석"))
        reply = out["reply"]
        self.assertIn("Critical 알림 0건. 그래서 Immediate(긴급) 알림을 분석함.", reply)   # widened, and said
        self.assertIn("자체 로그를 남기지 않는", reply)
        self.assertNotIn("0줄", reply)
        self.assertFalse(client.bodies)                          # no search for hostname "container"

    def test_a_product_name_means_its_appliance(self):
        lines = [line("ks-vcs9-mgmt.rainbow.lab", "vpxd: Failed to connect to host esx08", 3)]
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p",
                     product_hosts={"vcenter": "ks-vcs9-mgmt.rainbow.lab", "nsx": "ks-nsx9-mgr.rainbow.lab"})
        svc = LogsService(cfg, PatternIndex.load([]), FakeClient(lines=lines))
        out = run(svc.query("vCenter 에서 로그 보여줘"))
        self.assertIn("ks-vcs9-mgmt", out["reply"].splitlines()[0])
        self.assertEqual(svc._product_host("VCF Operations for Logs 에서 로그 보여줘"), "")
        self.assertEqual(svc._product_host("nsx edge 로그"), "")


class TestFirstLabRound2(unittest.TestCase):
    def test_depth_two_reaches_sibling_hosts_through_the_cluster_and_skips_switches(self):
        parents = {"h8": [R("c1", "ks-mgmt-cl01", "ClusterComputeResource"),
                          R("vds", "ks-mgmt-cl01-vds01", "VmwareDistributedVirtualSwitch"),
                          R("tn8", "esx08.rainbow.lab", "TransportNode")]}
        client = FakeClient(parents=parents)
        out = run(service(client).correlate("esx08.rainbow.lab 지난 1시간 비교", depth=2))
        reply = out["reply"]
        self.assertIn("esx09.rainbow.lab | 형제(sibling)", reply)    # via the cluster, not a child (2026-10-16)
        self.assertNotIn("vds01 |", reply)
        self.assertEqual(reply.count("| esx08.rainbow.lab |"), 1)       # TransportNode twin not repeated

    def test_a_host_stored_short_or_full_is_found_either_way(self):
        lines = [line("esx08", "vmkernel: NVRM: Xid (PCI:0000:3b:00): 79, GPU has fallen off the bus.", 5)]
        client = FakeClient(lines=lines)
        out = run(service(client).query("esx08.rainbow.lab 지난 30분 로그"))
        self.assertIn("Xid 79", out["reply"])
        should = client.bodies[0]["query"]["bool"]["must"][0]["bool"]["should"]
        self.assertIn({"match_phrase": {"hostname": "esx08.rainbow.lab"}}, should)
        self.assertIn({"prefix": {"hostname": "esx08"}}, should)

    def test_the_product_word_as_name_means_its_appliance(self):
        lines = [line("ks-vcs9-mgmt.rainbow.lab", "vpxd: Failed to connect to host esx08", 3)]
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p",
                     product_hosts={"vcenter": "ks-vcs9-mgmt.rainbow.lab"})
        out = run(LogsService(cfg, PatternIndex.load([]), FakeClient(lines=lines))
                  .query("vCenter 지난 1시간 오류 로그 보여줘", name="vCenter"))
        self.assertIn("ks-vcs9-mgmt.rainbow.lab", out["reply"].splitlines()[0])
        self.assertIn("vpxd", out["reply"])

    def test_an_audit_exclusion_read_too_wide_falls_back(self):
        class WideMustNot(FakeClient):
            async def search(self, body):
                if body["query"]["bool"].get("must_not"):
                    self.bodies.append(body)
                    return {"events": {"hits": [], "total": 0}}
                return await super().search(body)
        lines = [line("ks-vsp", AUDIT, 4), line("ks-vsp", "kernel: EXT4-fs error (device sda3): bad entry", 3)]
        out = run(service(WideMustNot(lines=lines)).query("ks-vsp 지난 30분 오류 로그"))
        self.assertIn("파일시스템", out["reply"])
        self.assertNotIn("audit", out["reply"])


class TestFirstLabRound3(unittest.TestCase):
    def test_a_manager_vip_takes_its_nodes_lines(self):
        from logs_mcp.service import same_host
        self.assertTrue(same_host("ks-nsx9-mgr-01.rainbow.lab", "ks-nsx9-mgr.rainbow.lab"))
        self.assertFalse(same_host("esx10.rainbow.lab", "esx1"))
        self.assertFalse(same_host("ks-nsx9-mgr.rainbow.lab", "ks-nsx9-mgr-01"))
        lines = [line("ks-nsx9-mgr-01.rainbow.lab", "NSX proxy: connection to manager failed", 3)]
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p",
                     product_hosts={"nsx": "ks-nsx9-mgr.rainbow.lab"})
        out = run(LogsService(cfg, PatternIndex.load([]), FakeClient(lines=lines)).query("NSX 지난 1시간 오류 로그"))
        self.assertNotIn("오류 후보 0줄", out["reply"])


class TestFirstLabRound4(unittest.TestCase):
    def test_quiet_relatives_become_one_line_and_samples_are_shown(self):
        children = {"h8": [R(f"v{i}", f"vm-{i:02d}", "VirtualMachine") for i in range(12)]}
        out = run(service(FakeClient(children=children, parents={})).correlate("esx08 지난 1시간 비교", name="esx08"))
        reply = out["reply"]
        self.assertNotIn("| vm-03 |", reply)
        self.assertIn("오류 후보가 나온 객체: 1개 (관련 객체 13개 중)", reply)
        self.assertIn("GPU 가 PCIe 버스에서 떨어짐(Xid 79)(2)", reply)
        self.assertIn("대표 줄(Sample line)", reply)

    def test_every_candidate_without_a_pattern_is_listed(self):
        lines = [line("ks-vcs9-mgmt", "vpxd: Session timeout for user admin@vsphere.local", 3)]
        out = run(service(FakeClient(lines=lines)).query("ks-vcs9-mgmt 지난 1시간 오류 로그"))
        self.assertIn("Session timeout", out["reply"])

    def test_a_fetch_filled_with_audit_records_is_said(self):
        lines = [line("ks-vsp", AUDIT_ERR, 1 + i * 0.001) for i in range(1200)]
        svc = service(FakeClient(lines=lines))
        svc.config.audit_exclude = [{"match_phrase": {"text": "never-there"}}]     # an exclusion that misses
        out = run(svc.query("ks-vsp 지난 30분 오류 로그"))
        self.assertIn("감사 로그(audit)라 제외", out["reply"])
        self.assertNotIn("오류로 보이는 줄 0줄", out["reply"])

    def test_ha_state_dumps_are_not_isolation(self):
        idx = PatternIndex.load([])
        self.assertIsNone(idx.classify("fdm[123]: [Fdm] isolation address 10.0.0.1 configured"))
        self.assertIsNone(idx.classify("fdm: Cluster state partitioned=false"))
        self.assertIsNone(idx.classify("nsx: BFD session state changed from down to up"))
        self.assertEqual(idx.classify("fdm: host is isolated from the network").id, "esxi.ha_isolation")


# A fixed clock for answers compared across runs: the kst() strings and the
# "used" windows depend on now. 2026-10-15 10:00 KST.
FIXED_NOW = 1792026000000
GOLDEN = os.path.join(os.path.dirname(__file__), "golden_replies.json")


def _shift_lines(hits, now=FIXED_NOW):
    out = json.loads(json.dumps(hits))
    for h in out:
        h["msgContent"]["logTimestamp"] += now - NOW
    return out


def _shift_alerts(alerts, now=FIXED_NOW):
    out = json.loads(json.dumps(alerts))
    for a in out:
        a["startTimeUTC"] += now - NOW
    return out


class _FixedClock(unittest.TestCase):
    """now_ms() pinned, so two runs of the same question print the same window."""
    now = FIXED_NOW

    def setUp(self):
        from unittest import mock
        for target in ("logs_mcp.timewin.now_ms", "logs_mcp.service.now_ms"):
            p = mock.patch(target, lambda: self.now)
            p.start()
            self.addCleanup(p.stop)


class YieldingClient(FakeClient):
    """Gives the event loop a turn on every call, as a real HTTP client does,
    so two tool calls on one service interleave."""

    async def search(self, body):
        await asyncio.sleep(0)
        return await super().search(body)

    async def ops(self, method, path, params=None, json=None):
        await asyncio.sleep(0)
        return await super().ops(method, path, params, json)


class TestConcurrentCalls(_FixedClock):
    """The gateway serves several sessions from one LogsService: what one call
    learns must not leak into another call's answer."""
    now = NOW

    def test_two_correlations_at_once_answer_as_they_do_alone(self):
        svc = service(YieldingClient())
        qa, qb = ("지난 1시간 esx08 주변 비교", "esx08"), ("지난 1시간 ks-gpu-vm01 주변 비교", "ks-gpu-vm01")
        alone_a = run(svc.correlate(qa[0], name=qa[1]))
        alone_b = run(svc.correlate(qb[0], name=qb[1]))
        self.assertIn("비교에서 뺀 관련 객체", alone_a["reply"])      # the cluster
        self.assertNotIn("비교에서 뺀 관련 객체", alone_b["reply"])

        async def both():
            return await asyncio.gather(svc.correlate(qa[0], name=qa[1]), svc.correlate(qb[0], name=qb[1]))
        a, b = run(both())
        self.assertEqual(a, alone_a)
        self.assertEqual(b, alone_b)

    def test_two_queries_at_once_keep_their_own_audit_count(self):
        # Guards a future race only: the old self.audit_dropped was written
        # after _lines' last await and read with no await in between, so
        # this passed before the refactor too (review 2026-10-15).
        audit = [line("ks-vsp", AUDIT_ERR, 1 + i * 0.001) for i in range(1200)]
        svc = service(YieldingClient(lines=audit + LINES))
        svc.config.audit_exclude = [{"match_phrase": {"text": "never-there"}}]     # an exclusion that misses
        qa, qb = "ks-vsp 지난 30분 오류 로그", "지난 1시간 esx08 로그에 오류 있어?"
        alone_a, alone_b = run(svc.query(qa)), run(svc.query(qb))
        self.assertIn("감사 로그(audit)라 제외", alone_a["reply"])
        self.assertNotIn("감사 로그(audit)라 제외", alone_b["reply"])

        async def both():
            return await asyncio.gather(svc.query(qa), svc.query(qb))
        a, b = run(both())
        self.assertEqual(a, alone_a)
        self.assertEqual(b, alone_b)


def _golden_docs(root):
    """A vendor page (kb/logs) and a pinned Broadcom page (kb/vcenter)."""
    vendor, broadcom = os.path.join(root, "logs"), os.path.join(root, "vcenter")
    os.makedirs(vendor)
    os.makedirs(broadcom)
    with open(os.path.join(vendor, "xid79.md"), "w", encoding="utf-8") as f:
        f.write("# GPU has fallen off the bus (Xid 79)\n\nA GPU that has fallen off the bus "
                "stops answering on PCIe. Check power, thermals and the PCIe slot.\n")
    with open(os.path.join(broadcom, "kb-318712.md"), "w", encoding="utf-8") as f:
        f.write("# Permanent Device Loss (PDL) and All-Paths-Down (APD) on ESXi host\n\n"
                "An APD condition occurs when a storage device becomes unavailable to the ESXi host "
                "and no active paths remain. This article explains how APD and PDL differ.\n")
    cache = os.path.join(root, "cache")
    os.makedirs(cache)
    return DocSearch([vendor, broadcom], cache, min_score=1)


def _golden_cases(docs=None):
    """(case name, service factory, call) for every reply shape the three tools build."""
    lines = _shift_lines(LINES)
    alerts = _shift_alerts(ALERTS)
    many = lines + _shift_lines([line(f"esx{i:02d}.lab", f"NVRM: Xid (PCI:{i}): {c}, x", 5)
                                 for i, c in enumerate([13, 31, 43, 48, 63, 64, 92, 94, 119] * 3)])
    loose = lines + _shift_lines([line("esx08.rainbow.lab", f"hostd: worker {w} failed with code {i}", 3 + i)
                                  for i, w in enumerate("abcdefgh")])
    audit = _shift_lines([line("ks-vsp", AUDIT, 1 + i * 0.001) for i in range(1200)])
    vms = {"h8": [R(f"v{i}", f"vm-{i:02d}", "VirtualMachine") for i in range(12)]}
    vm_lines = lines + _shift_lines([line(f"vm-{i:02d}", f"kernel: INFO: task java:{i} blocked for more than 120 seconds.",
                                          10 + i) for i in range(12)])
    skipped = _shift_alerts([
        {"alertId": "x", "alertDefinitionName": "Objects are not receiving data from adapter instance",
         "alertLevel": "CRITICAL", "status": "ACTIVE", "resourceId": "ct", "startTimeUTC": NOW - 5 * MIN},
        {"alertId": "y", "alertDefinitionName": "GPU is not responding", "alertLevel": "CRITICAL",
         "status": "ACTIVE", "resourceId": "h8", "startTimeUTC": NOW - 30 * MIN}])
    cluster = _shift_alerts([{"alertId": "c", "alertDefinitionName": "vSAN cluster health is red",
                              "alertLevel": "CRITICAL", "status": "ACTIVE", "resourceId": "c1",
                              "startTimeUTC": NOW - 30 * MIN}])
    container = [R("ct", "Container", "Container")]
    switches = {"h8": [R("c1", "ks-mgmt-cl01", "ClusterComputeResource"),
                       R("vds", "ks-mgmt-cl01-vds01", "VmwareDistributedVirtualSwitch"),
                       R("tn8", "esx08.rainbow.lab", "TransportNode")]}

    def audit_svc(cap):
        svc = service(FakeClient(lines=audit), cap=cap)
        svc.config.audit_exclude = [{"match_phrase": {"text": "never-there"}}]
        return svc

    return [
        ("query-all", lambda cap: service(FakeClient(many, alerts=alerts), cap=cap),
         lambda s: s.query("지난 1시간 로그 오류")),
        ("query-host", lambda cap: service(FakeClient(loose, alerts=alerts), cap=cap),
         lambda s: s.query("지난 1시간 esx08 로그에 오류 있어?")),
        ("query-zero", lambda cap: service(FakeClient(lines, alerts=alerts), cap=cap),
         lambda s: s.query("지난 1시간 esx99 로그")),
        ("query-audit", audit_svc, lambda s: s.query("ks-vsp 지난 30분 오류 로그")),
        ("incident-host", lambda cap: service(FakeClient(loose, alerts=alerts), cap=cap),
         lambda s: s.incident("오늘 esx08 장애 원인이 뭐야?", name="esx08")),
        ("incident-docs", lambda cap: service(FakeClient(lines + _shift_lines(
            [line("esx08.rainbow.lab", "vmkernel: APD start for device naa.600", 42)]), alerts=alerts),
            cap=cap, docs=docs),
         lambda s: s.incident("오늘 esx08 장애 원인", name="esx08")),
        ("incident-skipped", lambda cap: service(FakeClient(lines, alerts=skipped, resources=RESOURCES + container),
                                                 cap=cap),
         lambda s: s.incident("ops 에서 심각 알람 난 객체의 관련 로그 분석해줘", alert="심각")),
        ("incident-cluster", lambda cap: service(FakeClient(many, alerts=cluster), cap=cap),
         lambda s: s.incident("vSAN 장애 원인")),
        ("incident-no-logs", lambda cap: service(FakeClient(lines, alerts=_shift_alerts([
            {"alertId": "x", "alertDefinitionName": "adapter", "alertLevel": "IMMEDIATE", "status": "ACTIVE",
             "resourceId": "ct", "startTimeUTC": NOW - 5 * MIN}]), resources=container), cap=cap),
         lambda s: s.incident("심각 알람 원인 분석")),
        ("incident-none", lambda cap: service(FakeClient(lines, alerts=[]), cap=cap),
         lambda s: s.incident("어제 esx08 장애 원인", name="esx08")),
        ("incident-unknown", lambda cap: service(FakeClient(lines, alerts=alerts), cap=cap),
         lambda s: s.incident("오늘 esx1 장애", name="esx")),
        ("correlate-host", lambda cap: service(FakeClient(lines, alerts=alerts, parents=switches), cap=cap),
         lambda s: s.correlate("esx08.rainbow.lab 지난 1시간 비교", depth=2)),
        ("correlate-many", lambda cap: service(FakeClient(vm_lines, alerts=alerts, children=vms, parents={}),
                                               cap=cap),
         lambda s: s.correlate("esx08 지난 1시간 비교", name="esx08")),
        ("correlate-failed-rel", lambda cap: service(FakeClient(lines, alerts=alerts, fail_rel=True), cap=cap),
         lambda s: s.correlate("esx08 지난 1시간 주변 로그", name="esx08")),
    ]


def _body_digest(body):
    """A search body in a line: its size and order, and a digest of the rest
    (the hint list makes a body a few KB)."""
    import hashlib
    whole = json.dumps(body, ensure_ascii=False, sort_keys=True)
    return f"size={body.get('size')} order={body['sort'][0]['timestamp']['order']} " \
           f"sha1={hashlib.sha1(whole.encode()).hexdigest()[:16]}"


class TestGoldenReplies(_FixedClock):
    """Whole answers, byte for byte, at three caps, and the HTTP calls that
    made them: a refactor of how replies are put together must not move a
    character or a call. Regenerate only for an
    intended wording change: LOGS_GOLDEN_WRITE=1 python -m unittest test_logs."""

    def _outputs(self):
        out = {}
        with tempfile.TemporaryDirectory() as root:
            for case, make, call in _golden_cases(_golden_docs(root)):
                for cap in (1000, 1500, 2800):
                    svc = make(cap)
                    reply = run(call(svc))
                    # The HTTP calls too, in order: a refactor keeps their number and order.
                    out[f"{case}@{cap}"] = {"out": reply, "ops": svc.client.ops_calls,
                                            "searches": [_body_digest(b) for b in svc.client.bodies]}
        return out

    def test_replies_are_unchanged(self):
        got = self._outputs()
        if os.getenv("LOGS_GOLDEN_WRITE") == "1":
            with open(GOLDEN, "w", encoding="utf-8") as f:
                json.dump(got, f, ensure_ascii=False, indent=1)
                f.write("\n")
        with open(GOLDEN, encoding="utf-8") as f:
            want = json.load(f)
        self.assertEqual(sorted(got), sorted(want))
        for key in sorted(want):
            with self.subTest(key):
                self.assertEqual(json.dumps(got[key], ensure_ascii=False), json.dumps(want[key], ensure_ascii=False))


class ProbeClient:
    """Answers the probe's searches: one newest line, a recent page with an
    audit record, totals per check (esx09 sends nothing), one refused clause."""

    def __init__(self):
        self.bodies = []

    async def search(self, body):
        self.bodies.append(body)
        q = json.dumps(body)
        if '"match_all"' in q:
            return {"events": {"hits": [line("esx08.rainbow.lab", "x", 1)]}}
        if '"apiVersion"' in q and "match_phrase" in q:
            raise LogsError("search", "HTTP 400 bad field")
        if body.get("size") == 2000:
            return {"events": {"hits": [line("ks-vsp", AUDIT, 1), line("esx08", "a", 2), line("esx08", "b", 3)]}}
        if body.get("size") == 50:
            return {"events": {"hits": [line("ks-vsp", AUDIT, 1)], "total": 7}}
        return {"events": {"hits": [], "total": 0 if "esx09" in q else 3}}


class TestProbe(unittest.TestCase):
    """brcm-setup logs-probe: what it prints and which searches it sends.
    Regenerate with LOGS_GOLDEN_WRITE=1, only for an intended change."""

    def test_fields_and_audit_print_and_search_as_before(self):
        import contextlib
        import io
        from unittest import mock
        from logs_mcp import probe
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p",
                     product_hosts={"vcenter": "ks-vcs9-mgmt.rainbow.lab", "nsx": "ks-nsx9-mgr.rainbow.lab"})
        client, buf = ProbeClient(), io.StringIO()
        with mock.patch("time.time", lambda: FIXED_NOW / 1000), \
                mock.patch.dict(os.environ, {"LOGS_PROBE_HOSTS": "esx08.rainbow.lab, esx09"}), \
                contextlib.redirect_stdout(buf):
            run(probe._fields(client, cfg))
            run(probe._audit(client, cfg))
        got = {"out": buf.getvalue(), "searches": client.bodies}
        path = os.path.join(os.path.dirname(__file__), "golden_probe.json")
        if os.getenv("LOGS_GOLDEN_WRITE") == "1":
            with open(path, "w", encoding="utf-8") as f:
                json.dump(got, f, ensure_ascii=False, indent=1)
                f.write("\n")
        with open(path, encoding="utf-8") as f:
            want = json.load(f)
        self.assertEqual(got["out"], want["out"])
        self.assertEqual(json.dumps(got["searches"], ensure_ascii=False), json.dumps(want["searches"], ensure_ascii=False))
        self.assertIn("esx09 (or esx09): 0 lines   <- 0: this host sends no syslog", got["out"])
        self.assertEqual(sum(1 for b in client.bodies if b.get("size") == 2000), 2)   # senders, audit


class TestProbeEnvFile(unittest.TestCase):
    def test_values_are_read_like_systemd_reads_them(self):
        from logs_mcp import probe
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "env")
            with open(path, "w", encoding="utf-8") as f:
                f.write('# comment\nPROBE_T_PW="it\'s \\$x"\nPROBE_T_PLAIN=abc\n')
            for k in ("PROBE_T_PW", "PROBE_T_PLAIN"):
                os.environ.pop(k, None)
            try:
                probe._env_file(path)
                self.assertEqual(os.environ["PROBE_T_PLAIN"], "abc")
                self.assertEqual(os.environ["PROBE_T_PW"], "it's $x")
            finally:
                for k in ("PROBE_T_PW", "PROBE_T_PLAIN"):
                    os.environ.pop(k, None)


class TestCompose(unittest.TestCase):
    def test_section_slots_must_cover_the_size_list(self):
        from logs_mcp.service import Section
        svc = service()
        ok = svc._compose(["h"], [Section(["a"], 1), Section(["b"], 0)])
        self.assertEqual(ok["reply"], "h\n\na\n\nb")
        with self.assertRaises(ValueError):
            svc._compose(["h"], [Section(["a"], 0), Section(["b"], 0)])
        with self.assertRaises(ValueError):
            svc._compose(["h"], [Section(["a"], 0), Section(["b"], 2)])


class TestLabRound5(unittest.TestCase):
    """PAIS answers after log collection was turned on (2026-10-15 02:57)."""

    def test_audit_records_cleared_by_a_second_search_without_timeout_words(self):
        lines = [line("ks-vsp", AUDIT, 1 + i * 0.001) for i in range(1200)]
        lines.append(line("ks-vsp", "kernel: EXT4-fs error (device sda3): ext4_find_entry", 3))
        svc = service(FakeClient(lines=lines))
        svc.config.audit_exclude = [{"match_phrase": {"text": "never-there"}}]
        reply = run(svc.query("ks-vsp 지난 30분 오류 로그"))["reply"]
        self.assertIn("timeout 단어를 빼고 다시 검색", reply)
        self.assertIn("파일시스템", reply)

    def test_info_lines_are_not_unclassified_errors(self):
        nsx_info = ('NSX 1234 - [nsx@6876 comp="nsx-manager" level="INFO" logger="RealizationStateServiceImpl"'
                    ' subcomp="manager"] Realization error count 0')
        nsx_err = ('NSX 1234 - [nsx@6876 comp="nsx-manager" level="ERROR" subcomp="manager"]'
                   ' Failed to sync transport node 7')
        lines = [line("ks-nsx9-mgr-01", nsx_info, 5 + i * 0.01) for i in range(50)]
        lines.append(line("ks-nsx9-mgr-01", nsx_err, 2))
        reply = run(service(FakeClient(lines=lines)).query("ks-nsx9-mgr-01 지난 30분 오류 로그"))["reply"]
        self.assertNotIn("Realization", reply)
        self.assertIn("NSX: Failed to sync transport node #", reply)     # program: message, numbers folded

    def test_unclassified_lines_read_as_program_and_message(self):
        from logs_mcp.patterns import template
        raw = ('2026-10-14T17:58:01.001Z esx08.rainbow.lab sandboxd 2099 - [esx@6876 '
               'sub="Default.HTTPService.HttpConnection"] HTTP Connection has timed out while waiting')
        self.assertEqual(template(raw), "sandboxd: HTTP Connection has timed out while waiting")

    def test_trace_statistics_and_property_cache_retries_are_not_faults(self):
        idx = PatternIndex.load([])
        vsantrace = ("2026-10-14T17:57:41.100Z esx09.rainbow.lab vsantraceUrgent 2129533 - [esx@4413] "
                     "[cpu50] [] DOMTraceCompSchedStats3:19189: {'num latency 33}")
        vpxa = ('2026-10-14T17:56:56.576Z esx08.rainbow.lab Vpxa 2448042 - [esx@4413 sub="PropertyCache"] '
                'Failed to diff ha-host:network, had ManagedObject')
        self.assertIsNone(idx.classify(vsantrace))
        self.assertIsNone(idx.classify(vpxa))
        self.assertEqual(idx.classify("vpxa crashed, core dump written").id, "esxi.hostd")
        reply = run(service(FakeClient(lines=[line("esx09", vsantrace, 3)])).query("esx09 지난 30분 오류"))["reply"]
        self.assertNotIn("DOMTrace", reply)


class TestKbMatch(unittest.TestCase):
    """Operator rule: a KB and its fix only when the line matches it >= 80%."""

    ARTICLE = ("# Hostd service fails with \"Out of memory\" on ESXi\n\n"
               "## Symptoms\n\nThe hostd.log shows: hostd: Failed to allocate memory for "
               "the session cache, worker thread exited unexpectedly\n\n"
               "## Resolution\n\nIncrease the hostd memory pool and restart the management agents. "
               "Upgrade to ESXi 8.0 U3 where the leak is fixed. Further steps follow.\n")

    def docs(self, root, cache):
        d = os.path.join(root, "vcenter")
        os.makedirs(d)
        with open(os.path.join(d, "kb-399999.md"), "w", encoding="utf-8") as f:
            f.write(self.ARTICLE)
        return DocSearch([d], cache, min_score=1)

    def test_a_matching_line_names_the_kb_and_its_fix(self):
        line_text = ("2026-10-15T01:00:00Z esx08.rainbow.lab hostd 2099 - [esx@6876 sub=\"Cache\"] "
                     "Failed to allocate memory for the session cache, worker thread exited unexpectedly")
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as cache:
            m = self.docs(root, cache).kb_match(line_text)
            self.assertIsNotNone(m)
            self.assertGreaterEqual(m["score"], 0.8)
            self.assertIn("Increase the hostd memory pool", m["fix"])
            docs = self.docs(os.path.join(root, "again"), cache)
            out = run(service(FakeClient(lines=[line("esx08", line_text, 3)]), docs=docs)
                      .query("esx08 지난 30분 오류"))
            self.assertIn("로그 일치", out["reply"])
            self.assertIn("조치: Increase the hostd memory pool", out["reply"])

    def test_a_manual_page_is_never_the_matched_kb(self):
        line_text = ("hostd: Failed to allocate memory for the session cache, "
                     "worker thread exited unexpectedly")
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as cache:
            d = os.path.join(root, "vcenter")
            os.makedirs(d)
            with open(os.path.join(d, "vcf91-hostd-guide.md"), "w", encoding="utf-8") as f:
                f.write(self.ARTICLE)                   # same words, but a manual page
            self.assertIsNone(DocSearch([d], cache, min_score=1).kb_match(line_text))

    def test_a_line_sharing_only_the_topic_gets_the_check_instead(self):
        line_text = "hostd: Failed to open the datastore browser for user admin"
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as cache:
            self.assertIsNone(self.docs(root, cache).kb_match(line_text))


class TestOperationsSelfAndLicenseAlerts(unittest.TestCase):
    """159, 2026-10-22 (QA #55): "NTP Servers are not reachable" is ACTIVE on 'VCF Operations Node-ks-ops' and
    'VCF Operations Cloud Proxy-ks-collector.rainbow.lab'. With alert='ntp' logs_incident picked it, then said
    "자체 로그를 남기지 않는 Operations 객체 ... (ask ops_query)" -- those appliances do log."""

    NTP = "NTP Servers are not reachable"

    def svc(self, kind, name, alert_name=NTP, hosts=True, lines=(), product=None):
        alerts = [{"alertId": "n", "alertDefinitionName": alert_name, "alertLevel": "WARNING", "status": "ACTIVE",
                   "resourceId": "o", "startTimeUTC": NOW - 40 * MIN},
                  {"alertId": "g", "alertDefinitionName": "GPU is not responding", "alertLevel": "CRITICAL",
                   "status": "ACTIVE", "resourceId": "h8", "startTimeUTC": NOW - 30 * MIN}]
        ph = dict(product or {})
        if hosts:
            ph["operations"] = "ks-ops.rainbow.lab"
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p", product_hosts=ph,
                     adapter_hosts=["ks-collector.rainbow.lab"] if hosts else [])
        client = FakeClient(lines=list(lines), alerts=alerts, resources=RESOURCES + [R("o", name, kind)])
        return LogsService(cfg, PatternIndex.load([]), client)

    def test_an_operations_node_cluster_or_proxy_alert_reads_the_operations_hosts(self):
        lines = [line("ks-ops.rainbow.lab", "ntpd[812]: no servers can be used, system clock unsynchronized", 35),
                 line("ks-collector.rainbow.lab", "chronyd[700]: Can't synchronise: no selectable sources", 30)]
        for kind, name in (("vC-Ops-Node", "VCF Operations Node-ks-ops"),
                           ("vC-Ops-Cluster", "VCF Operations Cluster-ks-ops"),
                           ("vC-Ops-Cloud-Proxy", "VCF Operations Cloud Proxy-ks-collector.rainbow.lab"),
                           ("CloudProxy", "VCF Operations Cloud Proxy-ks-collector.rainbow.lab")):
            with self.subTest(kind=kind):
                out = run(self.svc(kind, name, lines=lines).incident("NTP 알림 관련 로그 보여줘", alert="ntp"))
                first = out["reply"].splitlines()[0]
                self.assertIn(self.NTP, first)
                self.assertIn("VCF Operations 자체 객체라 Operations 노드·Cloud Proxy(ks-ops, ks-collector)에서 읽음", first)
                self.assertEqual(out["used"]["hosts"], ["ks-ops.rainbow.lab", "ks-collector.rainbow.lab"])
                self.assertNotIn("no logs of its own", out["reply"])
                self.assertNotIn("ask ops_query", out["reply"])

    def test_without_operations_hosts_it_says_no_logs_without_sending_the_model_elsewhere(self):
        out = run(self.svc("vC-Ops-Node", "VCF Operations Node-ks-ops", hosts=False)
                  .incident("NTP 알림 관련 로그 보여줘", alert="ntp"))
        self.assertIn("no logs of its own", out["reply"])
        self.assertNotIn("ask ops_query", out["reply"])

    def test_a_license_alert_on_an_nsx_manager_reads_that_manager(self):
        out = run(self.svc("ManagementNode", "ks-nsx01a.rainbow.lab", "License will soon expire",
                           lines=[line("ks-nsx01a.rainbow.lab", "nsx-proxy: license is about to expire", 30)])
                  .incident("라이선스 알림 관련 로그 보여줘", alert="licens"))
        self.assertIn("NSX Manager 객체라 그 매니저(ks-nsx01a)에서 읽음", out["reply"].splitlines()[0])
        self.assertEqual(out["used"]["hosts"], ["ks-nsx01a.rainbow.lab"])
        # A name that is no host falls back to LOGS_NSX_HOST, or stays "no logs" when there is none.
        out = run(self.svc("ManagementNode", "NSX Manager", "License will soon expire",
                           product={"nsx": "ks-nsx01.rainbow.lab"}).incident("라이선스 알림 로그", alert="licens"))
        self.assertEqual(out["used"]["hosts"], ["ks-nsx01.rainbow.lab"])

    def test_a_license_group_alert_says_no_logs_without_sending_the_model_elsewhere(self):
        out = run(self.svc("LicenseGroup", "Unlicensed Group", "License is expired")
                  .incident("라이선스 알림 관련 로그 보여줘", alert="licens"))
        self.assertIn("no logs of its own", out["reply"])
        self.assertNotIn("ask ops_query", out["reply"])

    def test_a_named_object_without_that_alert_says_the_name_filter(self):
        out = run(self.svc("vC-Ops-Node", "VCF Operations Node-ks-ops")
                  .incident("esx08 NTP 알림 로그", name="esx08", alert="ntp"))
        self.assertIn("대상 esx08, 이름에 'ntp': 0건", out["reply"])
        self.assertNotIn("심각도 모든 심각도(all): 0건", out["reply"])


class TestAdapterAlerts(unittest.TestCase):
    """"Objects are not receiving data from adapter instance" on Container
    (ContainerAdapterInstance), active since 10-09 (lab, 2026-10-15 09:22)."""

    def svc(self, lines, start_minutes_ago):
        alerts = [{"alertId": "c", "alertDefinitionName": "Objects are not receiving data from adapter instance",
                   "alertLevel": "IMMEDIATE", "status": "ACTIVE", "resourceId": "ad",
                   "startTimeUTC": NOW - start_minutes_ago * MIN}]
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p",
                     product_hosts={"operations": "ks-ops.rainbow.lab"}, adapter_hosts=["ks-collector.rainbow.lab"])
        client = FakeClient(lines=lines, alerts=alerts, resources=[R("ad", "Container", "ContainerAdapterInstance")])
        return LogsService(cfg, PatternIndex.load([]), client), client

    def test_an_adapter_alert_reads_the_operations_node_and_proxy_logs(self):
        lines = [line("ks-ops.rainbow.lab", "collector: Failed to collect from adapter Container: connection refused", 20),
                 line("ks-collector.rainbow.lab", "collector: adapter Container timed out", 10)]
        svc, _ = self.svc(lines, 30)
        reply = run(svc.incident("심각 알람 난 객체의 관련 로그 분석해줘"))["reply"]
        self.assertIn("어댑터 알림이라 VCF Operations 노드 로그", reply)
        self.assertIn("connection refused", reply)
        self.assertNotIn("자체 로그를 남기지 않는", reply)

    def test_a_days_old_active_alert_with_no_start_logs_reads_the_last_hour(self):
        lines = [line("ks-ops.rainbow.lab", "collector: Failed to collect from adapter Container", 10)]
        svc, client = self.svc(lines, 6 * 24 * 60)
        reply = run(svc.incident("심각 알람 원인"))["reply"]
        self.assertIn("알림이 계속 진행 중이라 최근 1시간", reply)
        self.assertIn("로그에 0줄", reply)
        self.assertIn("Failed to collect", reply)

    def test_without_an_operations_host_it_still_says_no_logs(self):
        alerts = [{"alertId": "c", "alertDefinitionName": "x", "alertLevel": "IMMEDIATE", "status": "ACTIVE",
                   "resourceId": "ad", "startTimeUTC": NOW - 30 * MIN}]
        client = FakeClient(alerts=alerts, resources=[R("ad", "Container", "ContainerAdapterInstance")])
        reply = run(service(client).incident("심각 알람 원인"))["reply"]
        self.assertIn("자체 로그를 남기지 않는", reply)

    def test_a_start_window_of_routine_lines_also_reads_the_last_hour(self):
        throttle = ("INFO: [server.config.ThrottleFilter.doFilter] - Allowing GET "
                    "/internal/extension/vcf-license-cloud-integration/license-servers/1/proxy/")
        lines = [line("ks-ops.rainbow.lab", throttle, 6 * 24 * 60 - 5 - i * 0.01) for i in range(30)]
        lines.append(line("ks-ops.rainbow.lab", "collector: Failed to collect from adapter Container", 10))
        svc, _ = self.svc(lines, 6 * 24 * 60)
        reply = run(svc.incident("심각 알람 원인"))["reply"]
        self.assertIn("원인으로 볼 줄 없음", reply)
        self.assertIn("Failed to collect", reply)
        self.assertNotIn("ThrottleFilter", reply)

    def test_java_style_info_lines_are_not_error_candidates(self):
        from logs_mcp.patterns import is_quiet
        self.assertTrue(is_quiet("INFO: [server.config.ThrottleFilter.doFilter] - Allowing POST /api/resources/query"))
        self.assertTrue(is_quiet("ks-ops.rainbow.lab analytics: [DEBUG] cache refreshed"))
        self.assertFalse(is_quiet("ERROR: [collector] Failed to collect from adapter Container"))
        self.assertFalse(is_quiet("hostd: info about the failed task"))


class TestIncidentWithoutAlerts(unittest.TestCase):
    def test_a_named_host_with_no_alert_reads_its_logs(self):
        client = FakeClient(alerts=[])
        reply = run(service(client).incident("이 호스트의 에러 원인이 뭐야?", name="esx08"))["reply"]
        self.assertIn("0건. 그래서 esx08 로그를 분석함.", reply)
        self.assertIn("Xid 79", reply)                         # esx08's own lines
        self.assertTrue(client.bodies)                          # the log search happened

    def test_no_alert_and_no_name_still_says_zero(self):
        reply = run(service(FakeClient(alerts=[])).incident("어제 장애 원인"))["reply"]
        self.assertIn("0건", reply)
        self.assertIn("ask logs_query", reply)


class TestQA20261015(unittest.TestCase):
    def test_info_written_in_the_shapes_seen_on_nsx(self):
        from logs_mcp.patterns import is_quiet
        for raw in ["INFO dbus-daemon 1234 - [system] Successfully activated service 'org.freedesktop.timedate1'",
                    "2026-10-15T00:00:00Z INFO dbus-daemon 1234 - [system] Activating via systemd",
                    "NSX 1234 - - INFO dbus-daemon [system] Successfully activated service",
                    "<INFO> dbus-daemon [system] Activating via systemd"]:
            with self.subTest(raw=raw):
                self.assertTrue(is_quiet(raw))
        self.assertFalse(is_quiet("NSX 1234 - - ERROR nsx-manager Unable to retrieve realized object"))

    def test_timedate1_is_not_a_timeout(self):
        body = service()._body(0, 1, [], True, 10)
        should = body["query"]["bool"]["must"][0]["bool"]["should"]
        self.assertNotIn({"prefix": {"text": "timed"}}, should)
        self.assertIn({"match_phrase": {"text": "timed out"}}, should)

    def test_a_days_old_alert_with_errors_at_its_start_also_says_now(self):
        alerts = [{"alertId": "c", "alertDefinitionName": "Objects are not receiving data from adapter instance",
                   "alertLevel": "IMMEDIATE", "status": "ACTIVE", "resourceId": "ad",
                   "startTimeUTC": NOW - 6 * 24 * 60 * MIN}]
        lines = [line("ks-ops.rainbow.lab", "ERROR: [AutomationAdapter] Failed to get session info", 6 * 24 * 60 - 3),
                 line("ks-ops.rainbow.lab", "ERROR: [collector] Failed to collect from adapter Container", 5)]
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p", product_hosts={"operations": "ks-ops.rainbow.lab"})
        svc = LogsService(cfg, PatternIndex.load([]),
                          FakeClient(lines=lines, alerts=alerts, resources=[R("ad", "Container", "ContainerAdapterInstance")]))
        reply = run(svc.incident("심각 알람 원인"))["reply"]
        self.assertIn("AutomationAdapter", reply)              # the start window, as before
        self.assertIn("지금(최근 1시간): 전체 1줄 중 오류 후보 1줄", reply)


class TestQA20261015Second(unittest.TestCase):
    def test_an_info_word_inside_an_error_keeps_the_error(self):
        from logs_mcp.patterns import is_quiet
        for raw in ["ERROR: Failed to get INFO from host", "esx08 vmkernel: cpu1:2) WARNING: NMP: INFO path down",
                    "Failed to fetch DEBUG bundle"]:
            with self.subTest(raw=raw):
                self.assertFalse(is_quiet(raw))
        self.assertTrue(is_quiet("INFO dbus-daemon 1234 - [system] Activating via systemd"))

    def test_timedout_written_as_one_word_is_searched(self):
        should = service()._body(0, 1, [], True, 10)["query"]["bool"]["must"][0]["bool"]["should"]
        self.assertIn({"prefix": {"text": "timedout"}}, should)

    def test_the_now_line_says_what_zero_lines_mean(self):
        alerts = [{"alertId": "c", "alertDefinitionName": "x", "alertLevel": "IMMEDIATE", "status": "ACTIVE",
                   "resourceId": "ad", "startTimeUTC": NOW - 6 * 24 * 60 * MIN}]
        lines = [line("ks-ops.rainbow.lab", "ERROR: [AutomationAdapter] Failed to get session info", 6 * 24 * 60 - 3)]
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p", product_hosts={"operations": "ks-ops.rainbow.lab"})
        svc = LogsService(cfg, PatternIndex.load([]),
                          FakeClient(lines=lines, alerts=alerts, resources=[R("ad", "Container", "ContainerAdapterInstance")]))
        reply = run(svc.incident("심각 알람 원인"))["reply"]
        self.assertIn("지금(최근 1시간): 전체 0줄 중 오류 후보 0줄 (받은 로그 0줄 = 판단할 로그 없음", reply)



class TestLab20261016Chat(unittest.TestCase):
    """The 12-turn lab chat: a distributed switch's logs and host names with particles."""

    VDS = R("vds9", "VDS-ESX09", "VmwareDistributedVirtualSwitch")

    def client(self, side="parents"):
        rel = {"vds9": [R("h8", "esx08.rainbow.lab", "HostSystem")]}
        return FakeClient(resources=RESOURCES + [self.VDS],
                          parents=dict(PARENTS, **rel) if side == "parents" else PARENTS,
                          children=dict(CHILDREN, **rel) if side == "children" else CHILDREN)

    def test_a_host_name_with_a_korean_particle_is_the_name(self):
        for q, want in (("esx09의 로그를 보여줘", "esx09"), ("ks-vcs9-mgmt의 로그 보여줘", "ks-vcs9-mgmt"),
                        ("VDS-ESX09의 로그를 보여줘", "vds-esx09"), ("10.0.0.5의 로그", "10.0.0.5")):
            with self.subTest(q=q):
                self.assertEqual(timewin.object_name(q), want)

    def test_a_distributed_switch_is_read_through_its_hosts(self):
        # Lab: "VDS-ESX09의 로그" searched hostname vds-esx09 -> 0 lines and syslog advice.
        for side in ("parents", "children"):
            with self.subTest(side=side):
                out = run(service(self.client(side)).query("VDS-ESX09의 로그를 보여줘", name="VDS-ESX09"))
                self.assertIn("VDS-ESX09 는 VmwareDistributedVirtualSwitch 라 자체 로그 없음", out["reply"])
                self.assertIn("esx08 의 로그", out["reply"])
                self.assertNotIn("전체 0줄", out["reply"])

    def test_a_switch_alert_reads_its_hosts_not_no_logs(self):
        alerts = [{"alertId": "d", "alertDefinitionName": "The Distributed Switch configuration is incorrect",
                   "alertLevel": "WARNING", "status": "ACTIVE", "resourceId": "vds9", "startTimeUTC": NOW - 30 * MIN}]
        client = self.client()
        client.alerts = alerts
        out = run(service(client).incident("분산 스위치 설정 오류 원인", alert="Distributed Switch"))
        self.assertNotIn("자체 로그를 남기지 않는", out["reply"])
        self.assertEqual(out["used"]["hosts"], ["esx08.rainbow.lab"])

    def test_an_alert_named_in_korean_is_the_one_analysed(self):
        # Lab turn 9: "분산 스위치 설정 오류의 원인" -- the WARNING alert, not the most severe other one.
        alerts = ALERTS + [{"alertId": "d", "alertDefinitionName": "The Distributed Switch configuration is incorrect",
                            "alertLevel": "WARNING", "status": "ACTIVE", "resourceId": "vds9",
                            "startTimeUTC": NOW - 30 * MIN}]
        client = self.client()
        client.alerts = alerts
        out = run(service(client).incident("분산 스위치 설정 오류의 원인을 분석해줘"))
        self.assertIn("The Distributed Switch configuration is incorrect", out["reply"])
        # Words that name no alert keep the severity rule.
        out = run(service(self.client()).incident("설정 구성 원인"))
        self.assertIn("GPU is not responding", out["reply"])

    def test_a_switch_without_hosts_is_not_searched_by_its_name(self):
        out = run(service(FakeClient(resources=RESOURCES + [self.VDS])).query("VDS-ESX09 로그", name="VDS-ESX09"))
        self.assertIn("VDS-ESX09", out["reply"])            # the plain 0-line answer, as before
        self.assertNotIn("GPU", out["reply"])

    def test_a_switch_alert_without_hosts_is_not_every_hosts_logs(self):
        # Refactor review: empty hosts reached _lines unfiltered and GPU/SCSI lines were the "cause".
        alerts = [{"alertId": "d", "alertDefinitionName": "The Distributed Switch configuration is incorrect",
                   "alertLevel": "WARNING", "status": "ACTIVE", "resourceId": "vds9", "startTimeUTC": NOW - 30 * MIN}]
        client = FakeClient(resources=RESOURCES + [self.VDS], alerts=alerts)
        out = run(service(client).incident("분산 스위치 설정 오류 원인", alert="Distributed Switch"))
        self.assertIn("연결된 호스트를 Operations 관계에서 찾지 못함", out["reply"])
        self.assertNotIn("Xid", out["reply"])
        self.assertEqual(client.bodies, [])                # no log search at all
        out = run(service(FakeClient(resources=RESOURCES + [self.VDS], alerts=alerts, fail_rel=True))
                  .incident("분산 스위치 설정 오류 원인", alert="Distributed Switch"))
        self.assertIn("자체 로그를 남기지 않는", out["reply"])


class TestQa20261016Review(unittest.TestCase):
    """The vcf-qa review of 2026-10-16 (logs_repro*.py, prod.py)."""

    ESX10_NOISE = [line("esx10.rainbow.lab", f"hostd: routine info {i}", 5) for i in range(300)] + \
        [line("esx10.rainbow.lab", "vmkernel: NVRM: Xid (PCI:0000:3b:00): 79, GPU has fallen off the bus.", 4)]

    def test_a_host_total_counts_only_that_host_not_a_longer_name_it_prefixes(self):
        svc = service(FakeClient(lines=self.ESX10_NOISE))
        head = run(svc.query("지난 1시간 esx1 로그에 오류 있어?"))["reply"].splitlines()[0]
        self.assertIn("전체 0줄", head)
        self.assertIn("판단할 로그 없음", head)
        reply = run(service(FakeClient(lines=self.ESX10_NOISE, alerts=[]))
                    .incident("지난 1시간 esx1 장애 원인", name="esx1"))["reply"]
        self.assertNotIn("301", reply)
        # Some lines of its own, and more than one fetch of the neighbour's:
        # counted again without the neighbour.
        lines = self.ESX10_NOISE + [line("esx1.rainbow.lab", f"hostd: own line {i}", 6) for i in range(3)]
        svc = service(FakeClient(lines=lines))
        svc.config.fetch_limit = 50
        self.assertIn("전체 3줄", run(svc.query("지난 1시간 esx1 로그"))["reply"].splitlines()[0])

    def _vc(self, resources=(), hosts=None):
        alerts = ALERTS + [{"alertId": "v", "alertDefinitionName": "vCenter service health is degraded",
                            "alertLevel": "IMMEDIATE", "status": "ACTIVE", "resourceId": "vc",
                            "startTimeUTC": NOW - 10 * MIN}]
        lines = LINES + [line("ks-vcs9-mgmt.rainbow.lab", "vpxd: Failed to connect to host esx08", 5)]
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p",
                     product_hosts={"vcenter": "ks-vcs9-mgmt.rainbow.lab"} if hosts is None else hosts)
        client = FakeClient(lines=lines, alerts=alerts, resources=RESOURCES + list(resources))
        return LogsService(cfg, PatternIndex.load([]), client), client

    def test_a_product_named_in_an_incident_scopes_the_alerts_to_it(self):
        svc, _ = self._vc([R("vc", "ks-vcs9-mgmt", "VirtualMachine")])
        reply = run(svc.incident("vCenter 알림 관련 로그 분석해줘"))["reply"]
        self.assertIn("vCenter service health is degraded", reply.splitlines()[0])
        self.assertNotIn("GPU is not responding", reply)
        self.assertIn("vpxd", reply)
        # Not an Operations object: its logs, said so -- not esx08's GPU alert.
        svc, _ = self._vc()
        reply = run(svc.incident("vCenter 알림 관련 로그 분석해줘"))["reply"]
        self.assertIn("객체 0개라 알림을 고르지 못함", reply)
        self.assertNotIn("GPU is not responding", reply)

    def test_a_product_named_without_a_known_host_is_said_unknown(self):
        # "NSX Edge 알람" was a case here (round 1: target unknown, no Operations
        # call); round 2 scopes it to the NSX node kinds instead -- see
        # test_an_nsx_node_word_scopes_the_alerts_to_nsx_nodes.
        for q, hosts, want in (("vCenter 알림 관련 로그 분석해줘", {}, "LOGS_VCENTER_HOST"),
                               ("NSX Manager 알람 관련 로그 분석해줘", {}, "LOGS_NSX_HOST")):
            with self.subTest(q=q):
                svc, client = self._vc(hosts=hosts)
                reply = run(svc.incident(q))["reply"]
                self.assertIn("target unknown", reply)
                self.assertIn(want, reply)
                self.assertNotIn("GPU is not responding", reply)
                self.assertEqual(client.ops_calls, [])

    def test_a_product_named_as_where_the_alerts_are_is_not_the_appliance(self):
        for hosts in ({"vcenter": "ks-vcs9-mgmt.rainbow.lab", "nsx": "ks-nsx9-mgr"}, {}):
            for q in ("vCenter 에서 심각 알림 난 호스트 로그 분석", "vCenter 심각 알람 난 객체 로그 분석해줘",
                      "vCenter 인벤토리 심각 알림 원인 로그", "NSX 에서 발생한 심각 알람 원인 로그",
                      "vCenter 가 관리하는 VM 심각 알림 원인", "vCenter 클러스터 심각 알람 원인 로그"):
                with self.subTest(q=q, hosts=bool(hosts)):
                    svc, _ = self._vc(hosts=hosts)
                    head = run(svc.incident(q))["reply"].splitlines()[0]
                    self.assertIn("GPU is not responding", head)
                    self.assertNotIn("target unknown", head)
                    self.assertNotIn("ks-vcs9-mgmt", head)

    def test_the_appliance_itself_still_scopes_the_alerts(self):
        for q in ("vCenter 서버 알림 관련 로그 분석해줘", "VCSA 알림 원인 로그", "vCenter 서비스 알림 원인",
                  "vCenter 어플라이언스 알림 관련 로그"):
            with self.subTest(q=q):
                svc, _ = self._vc([R("vc", "ks-vcs9-mgmt", "VirtualMachine")])
                head = run(svc.incident(q))["reply"].splitlines()[0]
                self.assertIn("vCenter service health is degraded", head)
        svc, _ = self._vc(hosts={"nsx": "ks-nsx9-mgr"})
        reply = run(svc.incident("NSX Manager 알람 관련 로그 분석해줘"))["reply"]
        self.assertIn("'ks-nsx9-mgr' 인 객체 0개", reply)
        self.assertNotIn("GPU is not responding", reply)

    def test_an_nsx_node_word_scopes_the_alerts_to_nsx_nodes(self):
        edge = {"alertId": "e", "alertDefinitionName": "Edge CPU usage very high", "alertLevel": "IMMEDIATE",
                "status": "ACTIVE", "resourceId": "e1", "startTimeUTC": NOW - 20 * MIN}
        edge_lines = [line("ks-nsx9-edge-01", "datapathd: error: dp core 3 stuck", 10)]
        res = RESOURCES + [R("e1", "ks-nsx9-edge-01", "EdgeNode")]
        # The Critical GPU alert on esx08 is worse, but it is not an Edge's.
        client = FakeClient(alerts=ALERTS + [edge], resources=res, lines=LINES + edge_lines)
        head = run(service(client).incident("NSX Edge 알람 관련 로그 보여줘"))["reply"].splitlines()[0]
        self.assertIn("Edge CPU usage very high", head)
        self.assertIn("ks-nsx9-edge-01", head)
        # An Edge with no alert: said so, not the worst alert elsewhere.
        reply = run(service(FakeClient(alerts=ALERTS, resources=res)).incident("NSX Edge 알람 관련 로그 보여줘"))["reply"]
        self.assertIn("0건", reply)
        self.assertIn("EdgeNode", reply)
        self.assertNotIn("GPU is not responding", reply)
        # No Edge object at all: no alert query, no stand-in.
        client = FakeClient(alerts=ALERTS)
        reply = run(service(client).incident("NSX Edge 알람 관련 로그 보여줘"))["reply"]
        self.assertIn("종류 이름이 다를 수 있음", reply)
        self.assertNotIn("GPU is not responding", reply)
        self.assertFalse([c for c in client.ops_calls if c[1] == "/alerts/query"])
        # A host transport node is the ESXi host's TransportNode object.
        tn = {"alertId": "t", "alertDefinitionName": "Transport node tunnel down", "alertLevel": "IMMEDIATE",
              "status": "ACTIVE", "resourceId": "tn8", "startTimeUTC": NOW - 20 * MIN}
        head = run(service(FakeClient(alerts=ALERTS + [tn])).incident("전송 노드 알람 원인 로그"))["reply"].splitlines()[0]
        self.assertIn("Transport node tunnel down", head)

    def test_an_edge_kept_as_a_transport_node_is_found_and_host_nodes_are_not_edges(self):
        # The lab (ops-probe 2026-10-16): no EdgeNode at all; the Edges and
        # the ESXi hosts are all TransportNode.
        res = RESOURCES + [R("e1", "ks-nsx9-edge-01", "TransportNode"),
                           R("tn10", "esx10.rainbow.lab", "TransportNode")]
        edge = {"alertId": "e", "alertDefinitionName": "Edge CPU usage very high", "alertLevel": "IMMEDIATE",
                "status": "ACTIVE", "resourceId": "e1", "startTimeUTC": NOW - 20 * MIN}
        tunnel = {"alertId": "t", "alertDefinitionName": "Transport node tunnel down", "alertLevel": "CRITICAL",
                  "status": "ACTIVE", "resourceId": "tn8", "startTimeUTC": NOW - 10 * MIN}
        lines = LINES + [line("ks-nsx9-edge-01", "datapathd: error: dp core 3 stuck", 10)]
        client = FakeClient(alerts=ALERTS + [edge, tunnel], resources=res, lines=lines)
        head = run(service(client).incident("NSX Edge 알람 관련 로그 보여줘"))["reply"].splitlines()[0]
        # esx08's tunnel alert is Critical, but esx08 is a host, not an Edge.
        self.assertIn("Edge CPU usage very high", head)
        self.assertNotIn("tunnel down", head)
        query = [c for c in client.ops_calls if c[1] == "/alerts/query"][0][3]
        self.assertEqual(query["resource-query"]["resourceId"], ["e1"])
        # A transport node question keeps them all.
        head = run(service(FakeClient(alerts=ALERTS + [edge, tunnel], resources=res, lines=lines))
                   .incident("전송 노드 알람 원인 로그"))["reply"].splitlines()[0]
        self.assertIn("Transport node tunnel down", head)

    def test_with_no_host_list_only_edge_named_transport_nodes_pass_as_edges(self):
        res = [R("e1", "ks-nsx9-edge-01", "TransportNode"), R("tn8", "esx08.rainbow.lab", "TransportNode")]
        ids, _ = run(service(FakeClient(resources=res))._node_ids(("EdgeNode",)))
        self.assertEqual(list(ids), ["e1"])

    def test_nsx_edge_and_transport_node_alerts_read_their_own_host_logs(self):
        alerts = [{"alertId": "t", "alertDefinitionName": "Transport node tunnel down", "alertLevel": "CRITICAL",
                   "status": "ACTIVE", "resourceId": "tn8", "startTimeUTC": NOW - 20 * MIN}]
        reply = run(service(FakeClient(alerts=alerts)).incident("esx08 심각 알림 원인 로그", name="esx08"))["reply"]
        self.assertNotIn("자체 로그를 남기지 않는", reply)
        self.assertIn("Xid 79", reply)
        alerts = [{"alertId": "e", "alertDefinitionName": "Edge CPU usage very high", "alertLevel": "CRITICAL",
                   "status": "ACTIVE", "resourceId": "e1", "startTimeUTC": NOW - 20 * MIN}]
        client = FakeClient(alerts=alerts, resources=RESOURCES + [R("e1", "ks-nsx9-edge-01", "EdgeNode")],
                            lines=[line("ks-nsx9-edge-01", "datapathd: error: dp core 3 stuck", 10)])
        reply = run(service(client).incident("ks-nsx9-edge-01 알람 원인 로그 분석", name="ks-nsx9-edge-01"))["reply"]
        self.assertNotIn("자체 로그를 남기지 않는", reply)
        self.assertIn("datapathd: error: dp core # stuck", reply)

    def test_korean_alert_words_that_name_no_alert_keep_the_severity_and_its_widening(self):
        alerts = [{"alertId": "x", "alertDefinitionName": "Host memory usage is high", "alertLevel": "IMMEDIATE",
                   "status": "ACTIVE", "resourceId": "h8", "startTimeUTC": NOW - 20 * MIN}]
        reply = run(service(FakeClient(alerts=alerts)).incident("GPU 메모리 관련 심각 알림 원인 로그 분석해줘"))["reply"]
        self.assertIn("Critical 알림 0건. 그래서 Immediate(긴급) 알림을 분석함.", reply)
        self.assertIn("Host memory usage is high", reply.splitlines()[0])
        self.assertIn("심각도 CRITICAL/IMMEDIATE", reply)
        self.assertNotIn("모든 심각도", reply)
        reply = run(service(FakeClient(alerts=[])).incident("GPU 메모리 관련 심각 알림 원인 로그 분석해줘"))["reply"]
        self.assertIn("심각도 CRITICAL/IMMEDIATE", reply)
        self.assertNotIn("모든 심각도", reply)

    def _big_cluster(self, alerts=None):
        kids = dict(CHILDREN)
        kids["cbig"] = [R(f"hh{i}", f"esx{i:02d}.lab", "HostSystem") for i in range(20, 40)]
        lines = [line(f"esx{i:02d}.lab", "vmkernel: NVRM: Xid (PCI:0000:3b:00): 79, GPU has fallen off the bus.", 5)
                 for i in range(20, 40)]
        return service(FakeClient(lines=lines, alerts=alerts or [], children=kids,
                                  resources=RESOURCES + [R("cbig", "ks-wld01-cl01", "ClusterComputeResource")]))

    def test_a_cluster_with_more_hosts_than_the_cap_says_how_many_were_read(self):
        reply = run(self._big_cluster().query("지난 1시간 ks-wld01-cl01 로그"))["reply"]
        self.assertIn("호스트 16/20대만", reply.splitlines()[0])
        alerts = [{"alertId": "c", "alertDefinitionName": "vSAN cluster health is red", "alertLevel": "CRITICAL",
                   "status": "ACTIVE", "resourceId": "cbig", "startTimeUTC": NOW - 30 * MIN}]
        reply = run(self._big_cluster(alerts).incident("vSAN 장애 원인"))["reply"]
        self.assertIn("호스트 16/20대만", reply.splitlines()[0])

    def test_driver_and_technology_words_are_searched_as_text_not_as_hosts(self):
        # Round 2 (QA 2026-10-16): only driver names are body phrases; k8s,
        # log4j, sha256 ... are just "not a host", and ntp1 is a host name
        # (an NTP server) -- this list used to require all of them as text.
        for word in ("i40en", "e1000e", "nmlx5", "nmlx5_core", "ixgben", "bnxtnet", "nvmxnet3", "lpfc",
                     "qlnativefc", "nvme_pcie", "vmw_ahci", "iavmd", "ntg3", "nenic", "nfnic"):
            with self.subTest(word=word):
                self.assertEqual(timewin.object_name(f"지난 1시간 {word} 오류 로그"), "")
                self.assertEqual(timewin.tech_terms(f"지난 1시간 {word} 오류 로그"), (word,))
        for word in ("k8s", "log4j", "sha256", "md5", "vsphere8", "p2v", "w2k19"):
            with self.subTest(word=word):
                self.assertEqual(timewin.object_name(f"지난 1시간 {word} 오류 로그"), "")
                self.assertEqual(timewin.tech_terms(f"지난 1시간 {word} 오류 로그"), ())
        self.assertEqual(timewin.object_name("esx08 i40en 링크 다운"), "esx08")
        self.assertEqual(timewin.object_name("ntp1.lab.local 로그"), "ntp1.lab.local")
        lines = LINES + [line("esx08.rainbow.lab", "vmkernel: i40en: vmnic2: Link is Down", 10)]
        reply = run(service(FakeClient(lines=lines)).query("지난 1시간 i40en 링크 다운 로그 보여줘"))["reply"]
        head = reply.splitlines()[0]
        self.assertIn("i40en 포함", head)
        self.assertNotIn("판단할 로그 없음", head)
        self.assertNotIn("Xid", reply)                       # only lines that name the driver

    def test_an_ntp_server_name_is_a_host_and_never_a_required_body_phrase(self):
        lines = [line("ntp01.rainbow.lab", "chronyd[812]: error: Can't synchronise: no selectable sources", 5),
                 line("esx08.rainbow.lab", "ntpd[1]: error: no server suitable for synchronization", 5)]
        for q in ("ntp01.rainbow.lab 로그 보여줘", "ntp01 로그에 오류 있어?"):
            with self.subTest(q=q):
                self.assertEqual(timewin.tech_terms(q), ())
                head = run(service(FakeClient(lines=lines)).query(q))["reply"].splitlines()[0]
                self.assertIn("ntp01", head)
                self.assertNotIn("포함(text has)", head)
                self.assertNotIn("판단할 로그 없음", head)
                self.assertIn("그 말이 든 줄 1줄", head)
        # "NTP" names a subject, not a phrase every line must carry: ntpd and
        # chronyd lines do not print "ntp" as a word of its own.
        self.assertEqual(timewin.tech_terms("esx08 NTP 오류 로그"), ())
        self.assertEqual(timewin.tech_terms("vCenter sha256 인증서 오류 로그"), ())

    def test_the_host_named_is_never_also_a_body_phrase(self):
        self.assertEqual(timewin.tech_terms("i40en01.lab.local 로그"), ())
        self.assertEqual(timewin.tech_terms("esx08 i40en 링크 다운"), ("i40en",))
        self.assertEqual(timewin.tech_terms("lpfc.corp.local 로그"), ())

    def test_a_dotted_host_name_without_digits_is_a_host(self):
        for q, want in (("vcsa.corp.local 로그 보여줘", "vcsa.corp.local"),
                        ("nsx-mgr.corp.local 장애 원인", "nsx-mgr.corp.local"),
                        ("vcenter.rainbow.lab 로그", "vcenter.rainbow.lab"),
                        ("vmkernel.log 에 오류 있어?", ""), ("hostd.0.log 오류", ""), ("vpxd.cfg.bak 확인", ""),
                        ("VCF 9.1 업그레이드 로그", ""), ("vcf9.1 로그", ""), ("tls1.2 오류", ""),
                        ("8.0.2 로그", ""), ("com.vmware.vapi 오류", ""), ("config.yaml 로그", ""),
                        # Event IDs, Java/config/service names, vendor sites
                        # and an account's domain are not hosts (QA round 3).
                        *((f"{w} 로그", "") for w in (
                            "esx.problem.storage.connectivity.lost", "esx.problem.storage.apd.start",
                            "esx.audit.ssh.enabled", "vprob.storage.connectivity.lost",
                            "vprob.vmfs.heartbeat.timedout", "vim.fault.invalidlogin", "vim.fault.NoPermission",
                            "VMware.vim.fault.NotAuthenticated", "vmware.vapi.std.errors", "nsx.policy.manager",
                            "java.lang.OutOfMemoryError", "config.vpxd.stats.maxqueuesize",
                            "applmgmt.service.status", "dl.broadcom.com", "depot.broadcom.com",
                            "update.vmware.com", "kb.vmware.com", "knowledge.broadcom.com",
                            "administrator@corp.example.local")),
                        ("esx08.rainbow.lab 로그", "esx08.rainbow.lab"), ("root@esx08 로그인 로그", "esx08"),
                        ("nsx.corp.local 로그", "nsx.corp.local")):
            with self.subTest(q=q):
                self.assertEqual(timewin.object_name(q), want)
        lines = [line("vcsa.corp.local", "vpxd: error: x", 5), line("esx08.rainbow.lab", "hostd: error y", 5)]
        head = run(service(FakeClient(lines=lines)).query("vcsa.corp.local 로그 보여줘"))["reply"].splitlines()[0]
        self.assertIn("vcsa.corp.local", head)
        self.assertIn("전체 1줄", head)
        reply = run(service(FakeClient(lines=lines)).incident("vcsa.corp.local 장애 원인"))["reply"]
        self.assertNotIn("GPU is not responding", reply)

    def test_a_host_total_is_exact_when_the_longer_name_s_lines_come_after_the_sample(self):
        lines = ([line("esx1.lab", f"hostd: info {i}", 55 - i * 20 / 1200) for i in range(1200)]
                 + [line("esx10.lab", f"hostd: x {i}", 30 - i * 20 / 600) for i in range(600)])
        client = FakeClient(lines=lines)
        svc = service(client)
        svc.config.baseline = False      # its own count-only search is counted in test_service_baseline
        head = run(svc.query("지난 1시간 esx1 로그에 오류 있어?"))["reply"].splitlines()[0]
        self.assertIn("전체 1200줄", head)
        self.assertEqual(sum(1 for b in client.bodies if b["size"] == 0), 1)   # one count-only search
        # The sample held only the neighbour's lines: the asked host's own
        # lines are still counted, and the neighbour's are not.
        noise = [line("esx10.rainbow.lab", f"hostd: x {i}", 30) for i in range(60)]
        own = [line("esx1.rainbow.lab", f"hostd: own {i}", 10) for i in range(3)]
        svc = service(FakeClient(lines=noise + own))
        svc.config.fetch_limit = 50
        self.assertIn("전체 3줄", run(svc.query("지난 1시간 esx1 로그"))["reply"].splitlines()[0])

    def test_an_unreadable_alert_object_is_not_called_a_kind_without_logs(self):
        alerts = [{"alertId": "g", "alertDefinitionName": "Something", "alertLevel": "CRITICAL",
                   "status": "ACTIVE", "resourceId": "gone", "startTimeUTC": NOW - 20 * MIN}]
        client = FakeClient(alerts=alerts)
        reply = run(service(client).incident("심각 알림 원인"))["reply"]
        self.assertNotIn("종류()", reply)
        self.assertIn("읽지 못해", reply)
        self.assertEqual(client.bodies, [])

    def test_the_operations_password_is_not_in_the_config_repr(self):
        self.assertNotIn("s3cret", repr(Config(ops_host="ops", ops_user="u", ops_password="s3cret")))

    def test_a_datastore_alert_reads_hosts_from_either_side(self):
        alerts = [{"alertId": "d", "alertDefinitionName": "Datastore is running out of space", "alertLevel": "CRITICAL",
                   "status": "ACTIVE", "resourceId": "ds1", "startTimeUTC": NOW - 20 * MIN}]
        res = RESOURCES + [R("ds1", "ds-vsan01", "Datastore")]
        parents = dict(PARENTS, ds1=[R("h8", "esx08.rainbow.lab", "HostSystem")])
        out = run(service(FakeClient(alerts=alerts, resources=res, parents=parents)).incident("심각 알림 원인"))
        self.assertEqual(out["used"]["hosts"], ["esx08.rainbow.lab"])
        client = FakeClient(alerts=alerts, resources=res)
        out = run(service(client).incident("심각 알림 원인"))
        self.assertIn("연결된 호스트를 Operations 관계에서 찾지 못함", out["reply"])
        self.assertEqual(client.bodies, [])                 # the datastore's own name is never searched



class TestFinalReview20261016(unittest.TestCase):
    def test_the_hosts_cell_keeps_whole_names_in_natural_order_and_counts_the_rest(self):
        # 20 hosts with Xid 79 showed "esx0, esx1, esx10, ... esx16, |": esx2..esx9
        # missing and no count, read as 9 affected hosts.
        from logs_mcp.service import hosts_cell
        cell = hosts_cell([f"esx{i}" for i in range(20)])
        self.assertTrue(cell.startswith("esx0, esx1, esx2, esx3"), cell)
        self.assertIn("외 13대(+13 more)", cell)
        self.assertLessEqual(len(cell.split(" 외 ")[0]), 60)
        long_names = hosts_cell([f"ks-wld01-esx{i:02d}.rainbow.lab" for i in range(1, 8)])
        self.assertTrue(long_names.startswith("ks-wld01-esx01.rainbow.lab"), long_names)
        self.assertIn("외 ", long_names)
        self.assertEqual(hosts_cell(["esx08", "esx08", ""]), "esx08")

    def test_a_dotted_host_name_is_not_also_a_required_text_phrase(self):
        from logs_mcp.timewin import object_name, tech_terms
        q = "esx.corp.local 로그 보여줘"
        self.assertEqual(object_name(q), "esx.corp.local")
        self.assertEqual(tech_terms(q), ())
        self.assertEqual(tech_terms("지난 1시간 esx.problem.storage.connectivity.lost 이벤트 로그"),
                         ("esx.problem.storage.connectivity.lost",))


class TestQaRound3(unittest.TestCase):
    """QA round 3 (2026-10-16): dotted IDs, appliance phrases, NSX node kinds."""

    VOB = line("esx08.rainbow.lab", "vobd: [vob.scsi.scsipath.pathstate.dead] esx.problem.storage.connectivity.lost: "
               "Lost connectivity to storage device naa.600", 5)
    LCM = line("sddc-mgr.rainbow.lab", "lcm: ERROR Failed to connect to depot.broadcom.com: Connection timed out", 6)
    OTHER = line("esx09.rainbow.lab", "hostd: error: unrelated", 4)

    def test_an_event_id_log_question_finds_the_line_on_any_host(self):
        out = run(service(FakeClient(lines=[self.VOB, self.LCM, self.OTHER])).query(
            "지난 1시간 esx.problem.storage.connectivity.lost 이벤트 로그"))
        head = out["reply"].splitlines()[0]
        self.assertIn("본문에 esx.problem.storage.connectivity.lost 포함", head)
        self.assertIn("그 말이 든 줄 1줄", head)
        self.assertNotIn("syslog", head)
        self.assertIn("esx08", out["reply"])
        self.assertNotIn("unrelated", out["reply"])

    def test_a_vendor_depot_log_question_finds_the_sddc_manager_line(self):
        out = run(service(FakeClient(lines=[self.VOB, self.LCM, self.OTHER])).query(
            "depot.broadcom.com 연결 실패 로그 보여줘"))
        head = out["reply"].splitlines()[0]
        self.assertIn("본문에 depot.broadcom.com 포함", head)
        self.assertIn("그 말이 든 줄 1줄", head)
        self.assertIn("sddc-mgr", out["reply"])

    def test_an_event_id_cause_question_reads_the_text_not_the_worst_alert(self):
        reply = run(service(FakeClient(lines=[self.VOB, self.OTHER])).incident(
            "esx.problem.storage.connectivity.lost 원인"))["reply"]
        self.assertNotIn("GPU is not responding", reply)
        self.assertIn("로그 본문에서 찾음", reply.splitlines()[0])
        self.assertIn("esx08", reply)

    def test_an_nsx_manager_cluster_alert_is_the_appliance(self):
        for q in ("NSX 매니저 클러스터 알람 로그", "NSX Manager cluster 알람 원인 로그", "NSX Manager 노드 알람 로그",
                  "NSX Manager VM 알람 로그"):
            with self.subTest(q=q):
                svc = service()
                svc.config.product_hosts.update({"nsx": "ks-nsx9-mgr"})
                self.assertEqual(svc._incident_product(q), ("NSX Manager", "ks-nsx9-mgr"))
                reply = run(svc.incident(q))["reply"]
                self.assertNotIn("GPU is not responding", reply)
        for q in ("vCenter HA 클러스터 알람 로그", "VCHA 알람 원인 로그", "vCenter 서버 VM 알람 로그", "VCSA VM 알람 로그"):
            with self.subTest(q=q):
                svc = service()
                svc.config.product_hosts.update({"vcenter": "ks-vcs9-mgmt.rainbow.lab"})
                self.assertEqual(svc._incident_product(q), ("vCenter", "ks-vcs9-mgmt.rainbow.lab"))
        # The inventory reading stays: kind words without the appliance phrase.
        svc = service()
        svc.config.product_hosts.update({"vcenter": "ks-vcs9-mgmt.rainbow.lab"})
        self.assertIsNone(svc._incident_product("vCenter VM 알림 로그 분석"))
        self.assertIsNone(svc._incident_product("vCenter 에서 심각 알림 난 호스트 로그 분석"))

    def test_a_product_word_left_unscoped_is_said_in_the_first_line(self):
        svc = service()
        svc.config.product_hosts.update({"vcenter": "ks-vcs9-mgmt.rainbow.lab"})
        head = run(svc.incident("vCenter 에서 심각 알림 난 호스트 로그 분석"))["reply"].splitlines()[0]
        self.assertIn("GPU is not responding", head)
        self.assertTrue(head.startswith("제품 범위 없이 전체 중 가장 심각한 알림"), head)
        # No product word: nothing to disclaim.
        head = run(service().incident("심각 알림 원인 로그"))["reply"].splitlines()[0]
        self.assertNotIn("제품 범위", head)

    def test_no_nsx_node_object_is_not_called_no_alert(self):
        reply = run(service(FakeClient(alerts=ALERTS)).incident("NSX Edge 알람 관련 로그"))["reply"]
        self.assertIn("찾지 못함", reply)
        self.assertIn("종류 이름이 다를 수 있음", reply)
        self.assertIn("brcm-setup ops-probe", reply)
        self.assertNotIn("알림 없음", reply)
        self.assertNotIn("0개라", reply)

    def test_a_full_page_of_nsx_nodes_is_said_to_be_cut(self):
        nodes = [R(f"e{i}", f"ks-nsx9-edge-{i:04d}", "EdgeNode") for i in range(1000)]
        client = FakeClient(alerts=ALERTS, resources=nodes)
        reply = run(service(client).incident("NSX Edge 알람 관련 로그"))["reply"]
        self.assertIn("처음 1000개만 읽음", reply.splitlines()[0])
        self.assertIn("0건", reply)
        few = run(service(FakeClient(alerts=ALERTS, resources=nodes[:3])).incident("NSX Edge 알람 관련 로그"))["reply"]
        self.assertNotIn("만 읽음", few)


class TestTopicsAndCollection(unittest.TestCase):
    """100-question run, 2026-10-17: topics were not searched, and 'which hosts send nothing' read errors."""

    def test_a_topic_in_the_sentence_is_searched_in_the_text(self):
        client = FakeClient()
        out = run(service(client).query("GPU Xid 로그 있어?"))
        head = out["reply"].splitlines()[0]
        self.assertIn("주제 GPU(topic", head)
        self.assertIn("그 말이 든 줄 2줄", head)                         # only the two Xid lines, not all seven
        self.assertIn("이 기간 로그 7줄 중 그 말이 든 줄 2줄", head)     # and the seven said apart (159 F5)
        must = json.dumps(client.bodies[0]["query"]["bool"]["must"])
        self.assertIn('"Xid"', must)
        reply = run(service().query("NIC 링크 다운 로그 있어?"))["reply"]
        self.assertIn("업링크 이중화 손실", reply)
        self.assertNotIn("Xid 79", reply)

    def test_a_disconnect_sentence_searches_the_disconnect_words_not_the_newest_ten_lines(self):
        """159 11-04 (#261): "esx11 연결 끊김 로그에서 복구 흔적 보여줘" named no topic, so the plain view showed the newest ten
        lines (vsantrace noise) and none of the disconnect. The topic's words are the ones esxi.disconnect reads."""
        from logs_mcp.service import topic_terms
        lost = [line("esx08.rainbow.lab", "hostd: Lost connection to vCenter Server vc01", 90),
                line("esx08.rainbow.lab", "vpxa: Host esx08 is not responding", 80)]
        for q in ("esx08 연결 끊김 로그에서 복구 흔적 보여줘", "esx08 연결이 끊겼어 로그 보여줘", "호스트 disconnected 로그",
                  "esx08 응답 없음 로그"):
            with self.subTest(q=q):
                self.assertEqual(topic_terms(q), ("연결 끊김", ("lost connection", "not responding", "disconnected")))
        # A more specific topic wins, and a syslog-forwarding sentence is not this topic.
        for q, label in (("NIC 링크 끊김 로그", "NIC 링크"), ("vSAN 연결 끊김 로그", "vSAN"),
                         ("esx08 로그 전송 끊김", ""), ("syslog 연결 끊김 로그", ""), ("esx08 로그 보여줘", "")):
            with self.subTest(q=q):
                self.assertEqual(topic_terms(q)[0], label)
        # End to end: twelve newer noise lines would fill the plain view's ten; the topic's words pick the disconnect.
        noise = [line("esx08.rainbow.lab", f"vsantraceUrgent: DOMTraceNetworkSchedulerProbe:{i}: stats", 5) for i in range(12)]
        client = FakeClient(lines=LINES + lost + noise)
        reply = run(service(client).query("esx08 연결 끊김 로그에서 복구 흔적 보여줘"))["reply"]
        self.assertIn("주제 연결 끊김(topic", reply.splitlines()[0])
        self.assertIn("그 말이 든 줄 2줄", reply.splitlines()[0])
        self.assertIn("| vCenter 와 연결 끊김(Not Responding) | vCenter-ESXi | ERROR | 2 |", reply)    # the known pattern, counted
        self.assertIn("vpxa: Host esx08 is not responding", reply)
        self.assertNotIn("DOMTraceNetworkSchedulerProbe", reply)
        must = json.dumps(client.bodies[0]["query"]["bool"]["must"])
        self.assertIn('"lost connection"', must)

    def test_a_topic_with_no_lines_is_not_called_no_logs_received(self):
        reply = run(service().query("PSOD 로그 있어?"))["reply"]
        self.assertIn("그 말이 든 줄 0줄", reply)
        self.assertNotIn("no logs received", reply)
        reply = run(service().query("i40en 드라이버 로그 있어?"))["reply"]
        self.assertIn("그 말이 든 줄 0줄", reply)

    def test_sentences_without_a_topic_are_unchanged(self):
        from logs_mcp.service import topic_terms
        self.assertEqual(topic_terms("harbor 로그 오류 보여줘")[0], "Supervisor 서비스")
        for q in ("esx08 로그에 오류 있어?", "ks-vcs9-mgmt 로그", "SDDC Manager 로그 오류",
                  "esx08 로그 export 해줘"):
            with self.subTest(q=q):
                self.assertEqual(topic_terms(q), ("", ()))
        self.assertEqual(topic_terms("vSAN 재동기화 관련 로그")[0], "vSAN 재동기화")
        self.assertEqual(topic_terms("메모리 ECC 오류 로그")[0], "메모리 오류")

    def test_collection_lists_the_hosts_that_sent_nothing(self):
        svc = service()
        svc.config.product_hosts.update({"vcenter": "ks-vcs9-mgmt.rainbow.lab"})
        out = run(svc.query("syslog 수집 안 되는 호스트 있어?"))
        reply = out["reply"]
        head = reply.splitlines()[0]
        self.assertIn("로그 수집 확인(Collection)", head)
        self.assertIn("최근 1시간(default)", head)
        # esx1 sent nothing; esx10's line is not esx1's (exact names, no prefix).
        self.assertIn("esx1", head.split("0줄", 1)[1])
        self.assertIn("ks-vcs9-mgmt", head)
        self.assertIn("esx08.rainbow.lab | 4 | 받음(received)", reply)
        self.assertNotIn("Xid 79", reply)

    def test_a_clock_range_is_that_range_and_a_future_window_is_said(self):
        from logs_mcp import timewin
        import datetime as dt
        now = int(dt.datetime(2026, 10, 17, 11, 0, tzinfo=timewin.KST).timestamp() * 1000)
        s_, e_, how = timewin.parse_window("오늘 오전 9시부터 10시까지 esx10 로그", now=now)
        self.assertEqual((timewin.kst(s_, True), timewin.kst(e_, True), how), ("10-17 09:00", "10-17 10:00", "그 시간대"))
        s_, e_, _ = timewin.parse_window("어제 오후 2시부터 4시까지", now=now)
        self.assertEqual((timewin.kst(s_, True), timewin.kst(e_, True)), ("10-16 14:00", "10-16 16:00"))
        # Asked at 01:15 for 09:00-10:00 today: not yet, not "no logs received".
        out = run(service().query("내일 오전 9시부터 10시까지 esx10 로그"))
        reply = out["reply"]
        self.assertTrue("아직 오지 않았음" in reply or "esx10" in reply)

    def test_a_cluster_vip_in_the_env_counts_its_nodes(self):
        svc = service(FakeClient(lines=LINES + [line("ks-nsx9-mgr-01.rainbow.lab", "nsx: something", 5)]))
        svc.config.product_hosts.update({"nsx": "ks-nsx9-mgr.rainbow.lab"})
        reply = run(svc.query("syslog 수집 안 되는 호스트 있어?"))["reply"]
        # The stand-in tokenises names, so the VIP already matches its node here; on the
        # lab's keyword store only the ks-nsx9-mgr-* prefix finds it (that path is the fallback).
        self.assertIn("ks-nsx9-mgr.rainbow.lab | 1 | 받음(received)", reply)
        self.assertNotIn("ks-nsx9-mgr", reply.split("\n\n")[0].split("0줄", 1)[1].split(".")[0])

    def test_busiest_senders_are_sorted_by_lines(self):
        reply = run(service().query("로그를 가장 많이 보내는 호스트"))["reply"]
        self.assertTrue(reply.startswith("보낸 줄 수 순"))
        table = reply.split("\n\n", 1)[1]
        self.assertLess(table.index("esx08.rainbow.lab"), table.index("esx1.rainbow.lab"))

    def test_kubernetes_logs_read_the_supervisor_nodes(self):
        res = RESOURCES + [K8S_VM_NODE]
        lines = LINES + [line("423c8ee791df214a01895a643bacd3ab", "kubelet: E1016 error syncing pod", 5)]
        client = FakeClient(resources=res, lines=lines)
        head = run(service(client).query("VKS 파드 로그 보여줘"))["reply"].splitlines()[0]
        self.assertIn("Supervisor 노드(Kubernetes nodes) 1대", head)
        self.assertIn("전체 1줄", head)

    def test_supervisor_esxi_nodes_give_only_their_kubernetes_lines(self):
        # 100-question run: "VKS 파드 로그" showed esx09's hostd/vmkernel lines as vSAN and PSOD rows.
        res = RESOURCES + [K8S_ESX_NODE]
        lines = LINES + [line("esx09.rainbow.lab", "vmkernel: LSOMCommon: SSD naa.1 error, I/O failed", 5),
                         line("esx09.rainbow.lab", "spherelet: error syncing pod kube-apiserver failed", 6)]
        reply = run(service(FakeClient(resources=res, lines=lines)).query("VKS 파드 로그 보여줘"))["reply"]
        self.assertIn("spherelet·파드 줄만", reply.splitlines()[0])
        self.assertNotIn("vSAN", reply)
        self.assertIn("spherelet", reply)

    def test_a_topic_word_inside_a_session_id_is_not_the_topic(self):
        from logs_mcp.service import on_topic
        phrases = ("ECC", "EDAC", "DIMM")
        self.assertFalse(on_topic("2026-10-16 UTC 6ad2f0a1.edac postgres LOG: connection received", phrases))
        self.assertTrue(on_topic("kernel: EDAC MC0: 1 CE memory read error on DIMM_A1", phrases))

    def test_a_range_reads_last_night_and_the_end_after_the_start(self):
        # QA 2026-10-17 at 02:49: "어젯밤 2시~3시" became 14:00-15:00 (future), "어제 밤 11시부터 1시까지" 14 hours.
        import datetime as dt
        from logs_mcp.timewin import KST, kst, parse_window
        now = int(dt.datetime(2026, 10, 17, 2, 49, tzinfo=KST).timestamp() * 1000)
        cases = {"어젯밤 2시~3시 esx08 로그": "10-17 02:00 ~ 10-17 02:49",            # the end has not come: up to now, and said so
                 "어제 밤 11시부터 1시까지": "10-16 23:00 ~ 10-17 01:00",
                 "어젯밤 11시부터 새벽 2시까지": "10-16 23:00 ~ 10-17 02:00",
                 "오후 2시부터 4시 esx08": "10-16 14:00 ~ 10-16 16:00",
                 "오늘 오전 9시부터 10시까지": "10-17 09:00 ~ 10-17 10:00"}
        for q, want in cases.items():
            with self.subTest(q):
                a, b, _ = parse_window(q, now)
                self.assertEqual(f"{kst(a, True)} ~ {kst(b, True)}", want)

    def test_the_most_errors_is_not_the_most_lines(self):
        reply = run(service().query("오류가 가장 많은 호스트 어디야?"))["reply"]
        self.assertNotIn("보낸 줄 수 순", reply)
        self.assertNotIn("로그 수집 확인", reply)

    def test_the_collection_check_counts_remote_syslog_drops(self):
        drop = line("esx08.rainbow.lab", 'vobd: [esx.problem.vmsyslogd.remote.failure] Remote logging to this host '
                                         'has stopped.', 5)
        reply = run(service(FakeClient(lines=LINES + [drop])).query("syslog 수집 안 되는 호스트 있어?"))["reply"]
        self.assertIn("원격 syslog", reply)

    def test_the_candidate_count_is_the_stores_not_the_sample(self):
        # QA 2026-10-17 H3: "오류 후보 1799줄" was the deduplicated sample, read as the day's count.
        lines = [line("esx08.rainbow.lab", f"vmkernel: device failed with code {i}", 50 - i) for i in range(10)]
        svc = service(FakeClient(lines=lines))
        svc.config.fetch_limit = 3
        head = run(svc.query("esx08 로그 오류"))["reply"].splitlines()[0]
        self.assertIn("오류 후보 10줄(앞 3줄과 뒤 3줄, 6줄만 분석)", head)

    def test_esx_supervisor_nodes_are_searched_and_counted_for_kubernetes_lines(self):
        # QA M4: the ESXi nodes were filtered after the fetch, and the total counted every line.
        res = RESOURCES + [K8S_ESX_NODE]
        lines = [line("esx09.rainbow.lab", "vmkernel: LSOMCommon: SSD naa.1 error, I/O failed", 5),
                 line("esx09.rainbow.lab", "spherelet: error syncing pod kube-apiserver failed", 6)]
        client = FakeClient(resources=res, lines=lines)
        head = run(service(client).query("VKS 파드 로그 보여줘"))["reply"].splitlines()[0]
        # No word was asked: the count is said as what was read, not as "그 말이 든 줄" (#657 L-07).
        self.assertIn("범위 안 줄 1줄(ESXi 노드의 Kubernetes 줄)", head)
        esx_bodies = [b for b in client.bodies if "spherelet" in json.dumps(b)]
        self.assertTrue(esx_bodies)

    def test_one_word_topic_phrases_are_also_asked_as_a_prefix(self):
        # QA M14: "vmnic" as one token would not find "vmnic2".
        client = FakeClient(lines=[line("esx08.rainbow.lab", "vmkernel: vmnic2 Link is Down failed", 5)])
        reply = run(service(client).query("NIC 링크 다운 로그 있어?"))["reply"]
        self.assertIn("그 말이 든 줄 1줄", reply.splitlines()[0])

    def test_no_psod_lines_say_where_a_psod_leaves_its_trace(self):
        reply = run(service(FakeClient(lines=[])).query("PSOD 로그 있어?"))["reply"]
        self.assertIn("원격 syslog 로는 안 나갈 수 있음", reply)

    def test_sddc_manager_logs_need_its_host(self):
        # 100-question run #90: every host was read.
        reply = run(service(FakeClient(resources=RESOURCES)).query("SDDC Manager 로그 오류 보여줘"))["reply"]
        self.assertIn("SDDC Manager 의 호스트 이름을 몰라", reply)
        client = FakeClient(resources=RESOURCES + [R("vm9", "ks-sddc9-mgr", "VirtualMachine")],
                            lines=[line("ks-sddc9-mgr", "domainmanager: task failed with error 7", 5)])
        reply = run(service(client).query("SDDC Manager 로그 오류 보여줘"))["reply"]
        self.assertIn("SDDC Manager(ks-sddc9-mgr", reply.splitlines()[0])
        self.assertIn("전체 1줄", reply.splitlines()[0])

    def test_unnamed_nsx_edge_logs_read_the_edges(self):
        res = RESOURCES + [R("e1", "ks-nsx9-edge-01", "TransportNode")]
        client = FakeClient(resources=res, lines=[line("ks-nsx9-edge-01", "datapathd: bfd session down failed", 5)])
        head = run(service(client).query("NSX Edge 로그 오류 보여줘"))["reply"].splitlines()[0]
        self.assertIn("NSX Edge 노드 1대(ks-nsx9-edge-01)", head)

    def test_a_host_operations_does_not_know_is_said_so(self):
        reply = run(service().query("esx99 로그 보여줘", "esx99"))["reply"]
        self.assertIn("VCF Operations 에도 'esx99' 이름의 객체 없음", reply)

    def test_a_kubernetes_cause_reads_the_supervisor_logs(self):
        res = RESOURCES + [K8S_VM_NODE]
        client = FakeClient(resources=res, lines=[line("423c8ee791df214a01895a643bacd3ab",
                                                       "kubelet: E1016 error syncing pod back-off restarting", 5)])
        reply = run(service(client).incident("파드가 계속 재시작되는 원인"))["reply"]
        self.assertTrue(reply.startswith("쿠버네티스(파드·Supervisor) 원인은"), reply[:80])
        self.assertIn("Supervisor 노드", reply)

    def test_no_operations_alert_on_edges_points_at_nsx_alarms(self):
        res = RESOURCES + [R("e1", "ks-nsx9-edge-01", "TransportNode")]
        reply = run(service(FakeClient(resources=res, alerts=[])).incident("NSX Edge 알람 원인 로그 분석해줘"))["reply"]
        self.assertIn("NSX 자체 알람은 'NSX 열린 알람 보여줘'", reply)

    def test_no_kubernetes_lines_on_esx_nodes_is_not_no_logs(self):
        # Review Q1: esx09 sent vmkernel lines, none of them Kubernetes; "no logs received" was wrong.
        client = FakeClient(resources=RESOURCES + [K8S_ESX_NODE],
                            lines=[line("esx09.rainbow.lab", "vmkernel: LSOMCommon: SSD naa.1 error, I/O failed", 5)])
        head = run(service(client).query("VKS 파드 로그 보여줘"))["reply"].splitlines()[0]
        self.assertIn("범위 안 줄 0줄(ESXi 노드의 Kubernetes 줄)", head)      # #657 L-07: was "그 말이 든 줄 0줄"
        self.assertNotIn("받은 로그 0줄", head)

    def test_an_operations_failure_is_not_no_edge_or_no_sddc(self):
        # Review Q2: a failed read became "no Edge found" / "host unknown".
        for q in ("NSX Edge 로그 오류 보여줘", "SDDC Manager 로그 오류 보여줘"):
            with self.subTest(q):
                out = run(service(FakeClient(fail="ops")).query(q))
                self.assertFalse(out.get("ok"), out)
        reply = run(service(FakeClient(fail="ops")).query("VKS 파드 로그 보여줘"))["reply"]
        self.assertIn("Supervisor 노드 목록을 Operations 에서 읽지 못해 전체 호스트를 읽음", reply)

    def test_the_gateways_kubernetes_words_narrow_to_the_supervisor(self):
        # Review Q3: the gateway sent these as Kubernetes causes; logs did not narrow them.
        from logs_mcp.service import SUPERVISOR
        for q in ("수퍼바이저 장애 원인", "etcd 오류 원인", "PVC 장애 원인", "게스트 클러스터 장애 원인", "kubelet 오류 원인"):
            with self.subTest(q):
                self.assertTrue(SUPERVISOR.search(q))

    def test_every_kubernetes_phrase_is_also_a_kubernetes_line(self):
        # Review [8]: the store phrases and the line filter must stay one list in meaning.
        from logs_mcp.service import K8S_PHRASES, _K8S_LINE
        for p in K8S_PHRASES:
            if p in ("stdout", "stderr"):
                continue                     # the filter wants the stream flag after them
            with self.subTest(p):
                self.assertTrue(_K8S_LINE.search(f"x {p} y"))

    def test_a_vm_named_short_is_counted_by_its_fqdn(self):
        # QA H1: Operations names the VM ks-ops, syslog sends ks-ops.rainbow.lab; the count said 0.
        res = RESOURCES + [R("vo", "ks-ops", "VirtualMachine")]
        children = dict(CHILDREN, h8=[R("v1", "ks-gpu-vm01", "VirtualMachine"), R("vo", "ks-ops", "VirtualMachine")])
        lines = LINES + [line("ks-ops.rainbow.lab", "ERROR: adapter collect failed", 10 + i) for i in range(3)]
        reply = run(service(KeywordClient(resources=res, children=children, lines=lines))
                    .correlate("esx08 주변 로그", name="esx08"))["reply"]
        row = next(r for r in reply.splitlines() if r.startswith("| ks-ops "))
        self.assertIn("| 3 | 3 |", row)

    def test_edac_is_not_a_prefix_into_uuids(self):
        # QA H2: "edac" as a prefix took vSAN object ids that start edac...
        lines = [line("esx08.rainbow.lab", "vsansystem: Failed to find object 52f8489d-edac41b2-0011 from CMMDS", 5),
                 line("esx08.rainbow.lab", "LSOM: object edac9f12 failed I/O", 6)]
        reply = run(service(FakeClient(lines=lines)).query("메모리 ECC 오류 로그 있어?"))["reply"]
        self.assertIn("그 말이 든 줄 0줄", reply.splitlines()[0])

    def test_a_short_name_never_has_more_candidates_than_lines(self):
        # QA M1: "esx1 로그 오류" counted esx10's errors as candidates.
        lines = ([line("esx1.rainbow.lab", f"vmkernel: device failed {i}", 50 - i) for i in range(6)]
                 + [line("esx10.rainbow.lab", f"vmkernel: device failed {i}", 40 - i) for i in range(10)])
        svc = service(KeywordClient(lines=lines))
        svc.config.fetch_limit = 2
        head = run(svc.query("esx1 로그 오류", "esx1"))["reply"].splitlines()[0]
        self.assertIn("전체 6줄 중 오류 후보 6줄", head)

    def test_a_topic_on_esx_supervisor_nodes_needs_both(self):
        # QA M2: "VKS 파드 OOM 로그" counted every spherelet line of the ESXi nodes.
        lines = [line("esx09.rainbow.lab", "spherelet: pod sync ok", 5),
                 line("esx09.rainbow.lab", "spherelet: pod web-1 out of memory killed", 6)]
        head = run(service(FakeClient(resources=RESOURCES + [K8S_ESX_NODE], lines=lines))
                   .query("VKS 파드 OOM 로그"))["reply"].splitlines()[0]
        self.assertIn("그 말이 든 줄 1줄", head)

    def test_sddc_and_vks_alert_questions_say_their_scope(self):
        # QA M5: the worst alert anywhere answered as if it were SDDC Manager's / VKS's.
        out = run(service().incident("SDDC Manager 알림 원인 로그 분석해줘"))["reply"]
        self.assertIn("SDDC Manager 이 어느 객체인지 모름", out)
        # #495: the Supervisor's own alerts only. None here, and esx08's GPU alert does not stand in for one
        # (until then the reply said the scope was not used and answered with it).
        out = run(service().incident("VKS 파드 알림 원인 로그"))["reply"]
        self.assertIn("대상 VKS·Supervisor 객체", out)
        self.assertIn("0건", out)
        self.assertNotIn("GPU is not responding", out)

    def test_a_role_passed_as_the_name_is_not_an_object(self):
        # QA M8: name="NSX Edge" skipped the Edge scope and said the object does not exist.
        res = RESOURCES + [R("e1", "ks-nsx9-edge-01", "TransportNode")]
        client = FakeClient(resources=res, lines=[line("ks-nsx9-edge-01", "datapathd: bfd session down failed", 5)])
        head = run(service(client).query("NSX Edge 로그 오류", "NSX Edge"))["reply"].splitlines()[0]
        self.assertIn("NSX Edge 노드 1대", head)

    def test_the_logs_appliance_says_why_its_name_finds_nothing(self):
        reply = run(service(FakeClient(lines=[])).query("ks-logs 로그 오류", "ks-logs"))["reply"]
        self.assertIn("Logs 장비 자신이라", reply)
        self.assertNotIn("Operations 에도", reply)

    def test_an_export_is_not_done_and_said_so(self):
        reply = run(service().query("esx08 로그 export 해줘"))["reply"]
        self.assertIn("내보내기(export)는 하지 않음", reply)

    def test_collection_words_in_a_how_to_or_a_named_host_do_not_list_hosts(self):
        from logs_mcp.service import COLLECTION
        self.assertIsNone(COLLECTION.search("esx08 로그 보여줘"))
        self.assertTrue(COLLECTION.search("로그가 안 들어오는 호스트"))
        out = run(service().query("로그 수집 안 되는 이유", "esx08"))
        self.assertNotIn("로그 수집 확인", out["reply"])


class TestProbeLabChecks(unittest.TestCase):
    """logs-probe prints what the 2026-10-16 fixes assumed about the store."""

    def test_host_forms_event_ids_and_cost_are_shown_from_searches_only(self):
        import contextlib
        import io
        from logs_mcp import probe
        from logs_mcp.config import Config

        def hit(host, text):
            return {"msgContent": {"originalText": text, "fields": [{"internalName": "hostname", "value": host}]}}
        bodies = []

        class Fake:
            async def search(self, body):
                bodies.append(body)
                flt = json.dumps(body["query"])
                if '"esx.problem"' in flt:
                    return {"events": {"total": 3, "hits": [hit("esx08.rainbow.lab",
                                                                "vobd: esx.problem.storage.connectivity.lost")]}}
                if '"esx.audit"' in flt or '"vob."' in flt:
                    return {"events": {"total": 0, "hits": []}}
                if '"term"' in flt:
                    return {"events": {"total": 0, "hits": []}}
                if '"prefix"' in flt:
                    return {"events": {"total": 120, "hits": []}}
                if '"match_phrase"' in flt:
                    n = min(body.get("size", 0), 2)
                    return {"events": {"total": 100, "hits": [hit("esx08.rainbow.lab", "x")] * n}}
                # The Logs appliance's own lines carry no host field (lab 2026-10-16).
                own = {"msgContent": {"originalText": "li", "fields": [], "incomingAddress": "ks-logs.rainbow.lab"}}
                return {"events": {"total": 500, "hits": [own] * 9 + [hit("esx08.rainbow.lab", "line")] * 5}}
        cfg = Config.from_env()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            asyncio.run(probe._lab_checks(Fake(), cfg))
        out = buf.getvalue()
        self.assertIn("for esx08.rainbow.lab, last 1h: match_phrase full 100, match_phrase short 100, "
                      "prefix short 120, term full 0", out)
        self.assertIn("text has 'esx.problem', last 24h: 3 lines -- e.g. esx08.rainbow.lab: vobd: esx.problem", out)
        self.assertIn("text has 'vob.', last 24h: 0 lines", out)
        self.assertIn(f"size {cfg.fetch_limit}:", out)
        # The busier ks-logs has no host field: the cost is measured on esx08.
        self.assertIn("cost for esx08.rainbow.lab", out)
        self.assertNotIn("cost for ks-logs", out)
        self.assertTrue(bodies and all("query" in b for b in bodies))


class TestLab20261019(unittest.TestCase):
    """159 lab, 100 questions on 5dda420 (2026-10-19)."""

    def test_an_operator_shell_command_is_not_a_vsan_disk_failure(self):
        from logs_mcp.patterns import is_noise
        idx = PatternIndex.load([])
        shell = ('2026-10-19T04:00:00Z esx09.rainbow.lab shell[2101] - - [esx@4413] auditID="shell.cmd" '
                 'command="esxcli vsan storage disk list" result="failed"')
        self.assertTrue(is_noise(shell))
        real = "vmkernel: vSAN disk naa.5000c500a1b2c3d4 failed: device marked as unhealthy"
        self.assertFalse(is_noise(real))
        self.assertEqual(idx.classify(real).id, "esxi.vsan_disk")
        for quiet in ("Fdm: Failover is enabled", "Fdm: 2 failover hosts specified",
                      "Hostd: Copy file send packet translated error to success"):
            with self.subTest(line=quiet):
                self.assertTrue(is_noise(quiet))

    def test_templates_fold_klog_dates_relayed_headers_and_json_records(self):
        from logs_mcp.patterns import template
        a = template("E1018 03:00:01.123 1 controller.go:12] etcd request timed out")
        b = template("E1019 05:00:01.999 1 controller.go:12] etcd request timed out")
        self.assertEqual(a, b)
        vc = template("ks-vcs9-mgmt.rainbow.lab vcenter-server: 2026-10-19T04:00:00.000Z ks-vcs9-mgmt.rainbow.lab "
                      "vcenter-server: The dvPort 12 was disconnected")
        self.assertNotIn("<time> ks-vcs9-mgmt", vc)
        self.assertIn("The dvPort # was disconnected", vc)
        js = template('{"level":"error","ts":"2026-10-19T04:00:00Z","logger":"kc","msg":"failed to update managedFields"}')
        self.assertEqual(js, "{… failed to update managedFields …}")

    def test_a_line_with_no_message_is_not_a_row(self):
        lines = [line("esx08.rainbow.lab", "vmsyslogd: ", 5), line("esx08.rainbow.lab", "hostd: lookup failed", 4)]
        reply = run(service(FakeClient(lines=lines)).query("esx08 로그에 오류 있어?"))["reply"]
        self.assertNotIn("| vmsyslogd:  |", reply)
        self.assertIn("hostd: lookup failed", reply)

    def test_the_certificate_topic_skips_the_syslog_target_and_vmkernel_is_a_topic(self):
        from logs_mcp.service import on_topic, topic_terms
        _label, phrases = topic_terms("인증서 관련 오류 로그")
        self.assertFalse(on_topic('Event 7 : The host "SSL://ks-logs.rainbow.lab:1514" has become unreachable', phrases))
        self.assertTrue(on_topic("rhttpproxy: SSL error: certificate verify failed", phrases))
        self.assertEqual(topic_terms("esx09 vmkernel 에러 로그")[0], "vmkernel")

    def test_lines_read_with_no_error_among_them_say_so_and_show_the_newest(self):
        lines = [line("esx08.rainbow.lab", "vsansystem: In(166) resync of object 5 errors=0 40% done", 3),
                 line("esx08.rainbow.lab", "vsansystem: In(166) resync of object 6 errors=0 10% done", 2)]
        reply = run(service(FakeClient(lines=lines)).query("vSAN 재동기화 관련 로그"))["reply"]
        self.assertIn("오류 수준 줄을 못 찾음", reply)
        self.assertNotIn("오류 없음", reply)
        self.assertIn("최근 줄(Recent lines", reply)
        self.assertLess(reply.index("object 6"), reply.index("object 5"))      # newest first

    def test_an_open_alert_leads_a_cancelled_one_of_the_same_level(self):
        alerts = [
            {"alertId": "a1", "alertDefinitionName": "Old cancelled vSAN alert", "alertLevel": "CRITICAL",
             "status": "CANCELED", "resourceId": "h8", "startTimeUTC": NOW - 10 * MIN},
            {"alertId": "a2", "alertDefinitionName": "GPU is not responding", "alertLevel": "CRITICAL",
             "status": "ACTIVE", "resourceId": "h8", "startTimeUTC": NOW - 30 * MIN},
        ]
        reply = run(service(FakeClient(alerts=alerts)).incident("가장 심각한 알림 원인 로그 분석"))["reply"]
        self.assertIn("GPU is not responding", reply.splitlines()[0])

    def test_esxi_info_level_keeps_warnings_and_events(self):
        from logs_mcp.patterns import is_quiet, is_noise
        self.assertTrue(is_quiet("vsansystem: In(166) resync of object 5 is 40% done"))
        for loud in ("In(182) vmkernel: cpu3:2097)WARNING: Heartbeat: 827: PCPU 3 didn't have a heartbeat for 8 seconds",
                     "In(166) Hostd: [7F sub=Vimsvc.ha-eventmgr] Event 600 : Alarm Host memory usage changed from Green to Red",
                     "In(166) Hostd: Lost access to volume datastore1"):
            with self.subTest(line=loud):
                self.assertFalse(is_quiet(loud))
        self.assertFalse(is_noise("Fdm: Failover is enabled but failover failed: insufficient resources"))
        from logs_mcp.service import on_topic, topic_terms
        _l, phrases = topic_terms("인증서 오류 로그")
        self.assertTrue(on_topic("javax.net.ssl.SSLHandshakeException: PKIX path building failed", phrases))

    def test_noise_only_reads_show_no_recent_lines_and_hex_ids_fold(self):
        from logs_mcp.patterns import template
        self.assertEqual(template("vmkwarning: VmMemSample: BackMap_Lookup failed (bpn 4000061e7b): Not found"),
                         template("vmkwarning: VmMemSample: BackMap_Lookup failed (bpn 40000654d7): Not found"))
        self.assertIn("esx08", template("hostd: esx08 lookup failed"))
        trace = ("esx09.rainbow.lab vsantraceUrgent 2129533 - [esx@4413] DOMTraceCompSchedStats3:19189: "
                 "{'num comp resync errors 0}")
        lines = [line("esx09.rainbow.lab", trace, 2)]
        reply = run(service(FakeClient(lines=lines)).query("vSAN 재동기화 관련 로그"))["reply"]
        self.assertNotIn("최근 줄(Recent lines", reply)
        self.assertIn("ops_query", reply)

    def test_the_logs_appliance_is_read_by_its_lines_without_a_host_field(self):
        # BACKLOG #74: ks-logs writes its own lines with no hostname field, only the sender address.
        def own(text, minutes):
            return {"msgContent": {"originalText": text, "logTimestamp": NOW - minutes * MIN, "fields": [],
                                   "incomingAddress": "ks-logs.rainbow.lab"}}
        lines = [own("loginsight: ERROR cassandra query failed", 5), own("loginsight: INFO all good", 4),
                 line("esx08.rainbow.lab", "hostd: lookup failed", 3)]
        reply = run(service(FakeClient(lines=lines)).query("ks-logs 로그에 오류 있어?", name="ks-logs"))["reply"]
        self.assertIn("by sender address", reply)
        self.assertIn("cassandra query failed", reply)
        self.assertNotIn("hostd: lookup failed", reply)

    def test_appliance_lines_sent_from_its_ip_count_and_other_senders_do_not(self):
        # QA on 4aaf52a: a real site's sender is an IP; another field-less sender and a line with no
        # sender at all were counted as the appliance's.
        def bare(text, minutes, sender):
            mc = {"originalText": text, "logTimestamp": NOW - minutes * MIN, "fields": []}
            if sender:
                mc["incomingAddress"] = sender
            return {"msgContent": mc}
        lines = [bare("loginsight: ERROR cassandra query failed", 5, "192.168.201.20"),
                 bare("switch01: link failed", 4, "10.0.0.9"), bare("someone: write failed", 3, "")]
        svc = service(FakeClient(lines=lines))
        svc.config.logs_host = "192.168.201.20"
        reply = run(svc.query("ks-logs 로그에 오류 있어?", name="192.168.201.20"))["reply"]
        self.assertIn("호스트 필드가 없는 줄 3줄 중 이 장비가 보낸 줄 1줄", reply)
        self.assertIn("중계", reply)
        self.assertIn("cassandra query failed", reply)
        self.assertNotIn("switch01", reply)
        self.assertNotIn("write failed", reply)

    def test_appliance_lines_with_a_relay_source_field_are_kept_by_sender(self):
        # 159 (10-19): ks-logs' lines carry a source/__li_source_path field with a relay IP; the
        # sender is incomingAddress, and every line was dropped by the field.
        own = {"msgContent": {"originalText": "loginsight: ERROR cassandra query failed",
                              "logTimestamp": NOW - 5 * MIN, "incomingAddress": "ks-logs.rainbow.lab",
                              "fields": [{"internalName": "__li_source_path", "value": "198.18.0.17"}]}}

        class Client(FakeClient):
            async def search(self, body):
                must_not = body["query"]["bool"].get("must_not", [])
                if any("exists" in c for c in must_not):
                    self.bodies.append(body)
                    return {"events": {"hits": [own], "total": 1}}
                return {"events": {"hits": [], "total": 0}}
        reply = run(service(Client(lines=[])).query("ks-logs 로그에 오류 있어?", name="ks-logs.rainbow.lab"))["reply"]
        self.assertIn("이 장비가 보낸 줄 1줄", reply)
        self.assertIn("cassandra query failed", reply)

    def test_an_inventory_dump_with_edge_and_failover_is_not_an_edge_failover(self):
        idx = PatternIndex.load([])
        line_ = ('stdout F 2026-10-19 09:18:04.000 INFO inventory.go:294 Send update to inventory '
                 'ContainerInventoryData=[{"edges":[{"name":"x"}],"policy":{"mode":"failover"}}]')
        p = idx.classify(line_)
        self.assertTrue(p is None or p.id != "nsx.datapath", p and p.id)
        self.assertEqual(idx.classify("NSX edge-01 HA state changed to STANDBY, failover").id, "nsx.datapath")

    def test_logs_server_names_the_appliance(self):
        svc = service()
        svc.config.logs_host = "ks-logs.rainbow.lab"
        self.assertEqual(svc._name("Logs 서버 오류 로그", ""), "ks-logs.rainbow.lab")
        self.assertEqual(svc._name("VCF Operations for Logs 에서 esx08 로그", ""), "esx08")

    def test_vsantrace_callback_records_are_noise_and_dvport_link_down_is_named(self):
        from logs_mcp.patterns import is_noise
        self.assertTrue(is_noise("esx09.rainbow.lab vsantraceUrgent 2129533 - [esx@4413] 2026-10-19T08:00:00 [1] [cpu0] "
                                 "[LEAF] DOMTraceLeafDiskDecomStateCb:1234: {'obj': 0x45, 'connState': 'x'}"))
        self.assertEqual(PatternIndex.load([]).classify(
            "vcenter-server: The dvPort 12 link was down in the vSphere Distributed Switch VDS-ESX10 in ks-dc").id,
            "vc.dvport_link_down")

    def test_an_ha_line_that_also_failed_is_not_dropped_in_the_store(self):
        # QA on f139cf1: the store-side noise must keep a line that says failed, like the local NOISE.
        client = FakeClient(lines=[line("esx08.rainbow.lab", "Fdm: Failover is enabled for vm-1021 but failover failed", 3)])
        reply = run(service(client).query("esx08 로그에 오류 있어?"))["reply"]
        self.assertIn("오류 후보 1줄", reply.splitlines()[0])

    def test_esx_named_transport_nodes_anywhere_in_the_name_are_hosts(self):
        res = RESOURCES + [R("e1", "nsx-en-01", "TransportNode"), R("x", "ks-esx21.corp", "TransportNode")]
        ids, _ = run(service(FakeClient(resources=res))._node_ids(("EdgeNode",)))
        self.assertEqual(sorted(n for n, _ in ids.values()), ["nsx-en-01"])

    def test_vcenter_port_and_permission_events_are_named_not_unclassified(self):
        idx = PatternIndex.load([])
        self.assertEqual(idx.classify("vcenter-server: The dvPort 12 was disconnected in the vSphere Distributed "
                                      "Switch ks-vds in ks-dc").id, "vc.dvport_state")
        self.assertEqual(idx.classify("vcenter-server: Permission changed for 'VSPHERE.LOCAL\\wcp-user' on "
                                      "'ks-dc'.").id, "vc.permission_changed")

    def test_a_vmk_change_task_is_named_and_read_at_info_level(self):
        # Showcase F5 (2026-10-20): who raised the vMotion vmk MTU. The task line is INFO, has no error
        # word, and the candidate search never read it ("오류 후보 0줄").
        task = ("vpxd[123]: Event [99] [1-1] [2026-10-27T01:10:00Z] [vim.event.TaskEvent] [info] "
                "[VSPHERE.LOCAL\\Administrator] [ks-dc] [98] [Task: Update virtual NIC on esx11.rainbow.lab]")
        self.assertEqual(PatternIndex.load([]).classify(task).id, "vc.network_changed")
        lines = [line("ks-vcs9-mgmt.rainbow.lab", task, 10),
                 line("ks-vcs9-mgmt.rainbow.lab", "vpxd[123]: info Task: Update virtual NIC queued", 70)]
        for q in ("ks-vcs9-mgmt 최근 1시간 로그에서 'Update virtual NIC' 가 들어간 줄 찾아줘",
                  "ks-vcs9-mgmt 최근 1시간 네트워크 설정 바꾼 기록 찾아줘"):
            with self.subTest(q=q):
                reply = run(service(FakeClient(lines=lines)).query(q))["reply"]
                head = reply.splitlines()[0]
                self.assertIn("주제 네트워크 구성 변경", head)
                self.assertIn("변경 1건(로그 1줄)", head)              # the line outside the hour stays out
                self.assertIn("네트워크 구성 변경 (감사 이벤트)", reply)
        # A link question keeps its topic and its error filter.
        from logs_mcp.service import topic_terms
        self.assertEqual(topic_terms("esx11 업링크 링크 다운 로그")[0], "NIC 링크")
        reply = run(service().query("NIC 링크 다운 로그 있어?"))["reply"]
        self.assertIn("오류 후보", reply.splitlines()[0])

    def test_a_plain_change_history_question_is_the_network_change_topic(self):
        # Showcase F4 Q4 (159, 10-23 02:14): vpxd never reaches Logs, and vCenter's task events arrive
        # under the host's name. The show asks without quotes; "바뀐 이력/기록" with a network word is
        # the same audit topic, read at any level.
        from logs_mcp.service import topic_terms
        for q in ("esx08 서브넷 바뀐 이력 보여줘", "esx08 vMotion 네트워크 설정 바뀐 기록 보여줘",
                  "esx08 최근 1시간 vmk 설정 변경 기록", "esx08 vMotion 네트워크 마스크 언제 바뀌었어?",
                  "esx08 vmk IP 누가 바꿨어?", "esx08 MTU 수정 내역"):
            with self.subTest(q=q):
                self.assertEqual(topic_terms(q)[0], "네트워크 구성 변경")
        # Without a change word, a history word or a network word it is another question.
        for q, other in (("esx08 vMotion 로그", "vMotion"), ("vMotion 설정 방법", "vMotion"),
                         ("esx08 vmk 서브넷 보여줘", ""), ("esx08 CPU 사용률 이력", ""),
                         ("esx08 서브넷 변경", "")):
            with self.subTest(q=q):
                self.assertEqual(topic_terms(q)[0], other)
        task = "vcenter-server: Task: Update virtual NIC"
        lines = [line("esx08.rainbow.lab", task, 15), line("esx08.rainbow.lab", task, 16)]
        reply = run(service(FakeClient(lines=lines)).query("esx08 vMotion 네트워크 설정 바뀐 기록 보여줘",
                                                           name="esx08"))["reply"]
        self.assertIn("주제 네트워크 구성 변경", reply.splitlines()[0])
        self.assertIn("네트워크 구성 변경 (감사 이벤트)", reply)
        self.assertIn("vcenter-server: Task: Update virtual NIC", reply)
        self.assertRegex(reply, r"\d\d:\d\d")

    # The common hostd head (local file form, unquoted) -- 159's own line with user= is still to come.
    HOSTD = ("2026-10-22T16:59:10.123Z In(166) Hostd[2105889]: [Originator@6876 sub=Vimsvc.TaskManager "
             "opID=lro-1132-abcd sid=52d1a0 user={user}] Task Created : "
             "haTask-ha-host-vim.host.NetworkSystem.{op}-{n}")
    # The same through RFC 5424 syslog: structured data with quoted values, which parse_line takes
    # off for display -- the user is read from the line before that.
    HOSTD_SD = ('Hostd 2105889 - [Originator@6876 sub="Vimsvc.TaskManager" opID="lro-1132-abcd" sid="52d1a0" '
                'user="{user}"] Task Created : haTask-ha-host-vim.host.NetworkSystem.{op}-{n}')

    def test_who_changed_the_vmk_from_hostd_task_lines(self):
        # F4 Q4 (159, 10-23 01:59): the vSphere Client changed the mask through the transaction API --
        # invokeHostTransactionCall / commitTransaction, not updateVirtualNic. hostd's "Task Created"
        # head carries user=; through vCenter it is vpxuser:<the real user>, and vpxuser alone says only
        # that vCenter did it (no guessed user).
        idx = PatternIndex.load([])
        for user, want in (("vpxuser:VSPHERE.LOCAL\\Administrator", "VSPHERE.LOCAL\\Administrator (vCenter 경유)"),
                           ("vpxuser", "vCenter 경유(vpxuser)"), ("vpxuser:", "vCenter 경유(vpxuser)"),
                           ("root", "root"), ("dcui", "dcui")):
            for shape in (self.HOSTD, self.HOSTD_SD):
                with self.subTest(user=user, shape=shape[:5]):
                    text = shape.format(user=user, op="commitTransaction", n=9604088)
                    p = idx.classify(text)
                    self.assertEqual(p.id, "vc.network_changed")
                    self.assertEqual(p.fields(text), ("commitTransaction", want))
        for op in ("updateVirtualNic", "invokeHostTransactionCall", "updateNetworkConfig", "updateIpRouteConfig"):
            with self.subTest(op=op):
                self.assertEqual(idx.classify("Hostd: Task Created : haTask-ha-host-vim.host.NetworkSystem."
                                              f"{op}-9604086").id, "vc.network_changed")
        # Reads and completions are not changes: the minutely queryNetworkHint, and the second line of
        # the same task.
        for text in ("Hostd: Task Created : haTask-ha-host-vim.host.NetworkSystem.queryNetworkHint-9604090",
                     "Hostd: Task Created : haTask-ha-host-vim.host.NetworkSystem.retrieveHostTransactionState-1",
                     "Hostd: Task Completed : haTask-ha-host-vim.host.NetworkSystem.commitTransaction-9604088 "
                     "Status success"):
            with self.subTest(text=text):
                self.assertNotEqual(getattr(idx.classify(text), "id", ""), "vc.network_changed")
        ev = "vcenter-server: Task: Update virtual NIC"
        # 159 had the event twice (two records a moment apart).
        lines = [line("esx08.rainbow.lab", ev, 15), line("esx08.rainbow.lab", ev, 15 - 1 / MIN),
                 line("esx08.rainbow.lab", self.HOSTD.format(user="vpxuser:VSPHERE.LOCAL\\Administrator",
                                                             op="invokeHostTransactionCall", n=9604086), 15),
                 line("esx08.rainbow.lab", self.HOSTD.format(user="vpxuser:VSPHERE.LOCAL\\Administrator",
                                                             op="commitTransaction", n=9604088), 15),
                 line("esx08.rainbow.lab", "Hostd: Task Created : haTask-ha-host-vim.host.NetworkSystem."
                                           "queryNetworkHint-9604090", 14)]
        client = FakeClient(lines=lines)
        reply = run(service(client).query("esx08 vMotion 네트워크 설정 바뀐 기록 보여줘", name="esx08"))["reply"]
        # Four records, one change: the table counts changes (159 Open WebUI on 75d1630).
        self.assertIn("| 네트워크 구성 변경 (감사 이벤트) | vCenter 이벤트 | INFO | 1 |", reply)
        # One change: the events (no user field here) fold into the hostd heads that name the user.
        self.assertEqual(reply.count("- 변경: "), 1, reply)
        self.assertRegex(reply, r"- 변경: \d\d-\d\d \d\d:\d\d · esx08 · Update virtual NIC · "
                                r"사용자 VSPHERE\.LOCAL\\Administrator \(vCenter 경유\)(?=\n|$)")
        self.assertNotIn("queryNetworkHint", reply)
        # The haTask-...-NNN token: phrase if the store splits it at "." and "-", prefix if it does not
        # ("vim.host.NetworkSystem.updateVirtualNic" as a phrase found 0 lines on 159).
        sent = json.dumps(client.bodies)
        self.assertIn('"prefix": {"text": "hatask-ha-host-vim.host.networksystem.committransaction"}', sent)
        self.assertIn('"prefix": {"text": "vim.host.networksystem.committransaction"}', sent)
        self.assertIn('"match_phrase": {"text": "commitTransaction"}', sent)
        # Only the change methods (QA H2): not the word NetworkSystem, which every minutely read has.
        self.assertNotIn('"match_phrase": {"text": "NetworkSystem"}', sent)

    # 159 Logs, 10-23 01:59 KST (2026-10-22 16:59:11.551 UTC): who is a field of the event, not text.
    EVENT_FIELDS = {"appname": "vcenter-server", "source": "ks-vcs9-mgmt.rainbow.lab",
                    "vc_event_type": "com.vmware.vim25.TaskEvent", "vc_event_obj_name": "esx08.rainbow.lab",
                    "vc_event_obj_type": "HostSystem",
                    "vc_task_event_task_desc_id": "host.NetworkSystem.updateVirtualNic",
                    "vc_task_event_task_id": "task-28403", "vc_task_event_task_name": "UpdateVirtualNic",
                    "vc_task_event_task_reason": "TaskReasonUser", "vc_username": "VSPHERE.LOCAL\\Administrator",
                    "vmw_cluster": "ks-mgmt-cl01", "vmw_vcenter": "ks-vcs9-mgmt.rainbow.lab"}

    def _event(self, minutes, **drop):
        h = line("esx08.rainbow.lab", "esx08.rainbow.lab vcenter-server: Task: Update virtual NIC", minutes)
        h["msgContent"]["fields"] += [{"internalName": k, "value": v} for k, v in self.EVENT_FIELDS.items()
                                      if k not in drop]
        return h

    def test_who_and_what_come_from_the_event_fields(self):
        from logs_mcp.api_client import hit_fields
        self.assertEqual(hit_fields(self._event(1)), {
            "vc_username": "VSPHERE.LOCAL\\Administrator", "vc_task_event_task_name": "UpdateVirtualNic",
            "vc_task_event_task_desc_id": "host.NetworkSystem.updateVirtualNic",
            "vc_event_obj_name": "esx08.rainbow.lab"})          # the allowlist only
        # 159 had the event twice, a moment apart (1 ms here, so the same minute).
        lines = [self._event(15), self._event(15 - 1 / MIN),
                 self._event(10, vc_username=1),
                 # Vpxa's line ends in the vCenter-host session id: not a user.
                 line("esx08.rainbow.lab", "Vpxa: [Originator@6876 sub=vpxLro opID=lro-1] [VpxLRO] -- FINISH "
                                           "lro-1 -- host.NetworkSystem.updateVirtualNic -- 524693b1-1b2c-4d5e", 15)]
        reply = run(service(FakeClient(lines=lines)).query("esx08 vMotion 네트워크 설정 바뀐 기록 보여줘",
                                                           name="esx08"))["reply"]
        self.assertRegex(reply, r"- 변경: \d\d-\d\d \d\d:\d\d · esx08 · UpdateVirtualNic · "
                                r"사용자 VSPHERE\.LOCAL\\Administrator(?=\n|$)")
        self.assertRegex(reply, r"- 변경: \d\d-\d\d \d\d:\d\d · esx08 · UpdateVirtualNic · 이 기록에 사용자 필드 없음")
        self.assertNotIn("524693b1", reply)                  # its FINISH line is the same change (noise)
        self.assertEqual(hit_fields(line("esx08", "x", 1)), {})
        # At the 4k profile one row fits: the one that names a user, and the rest counted.
        out = run(service(FakeClient(lines=lines), cap=1000).query("esx08 vMotion 네트워크 설정 바뀐 기록 보여줘",
                                                                  name="esx08"))
        self.assertLessEqual(wire_len(out), 1000)
        self.assertIn("사용자 VSPHERE.LOCAL\\Administrator\n  - (외 변경 1건)", out["reply"])

    VPXA = ("Vpxa[2101]: [Originator@6876 sub=vpxLro opID=lro-1] [VpxLRO] -- {phase} lro-1132 -- networkSystem -- "
            "vim.host.NetworkSystem.{op} -- 524693b1-1b2c-4d5e-8f90-123456789abc")
    Q4 = "esx08 vMotion 네트워크 설정 바뀐 기록 보여줘"

    def _real(self, minutes=15):
        # 159's 01:59 change as Logs holds it: two event copies, hostd's two task heads, vpxa's two
        # BEGINs, and the FINISH / Task Completed / queryNetworkHint noise around them.
        adm = "vpxuser:VSPHERE.LOCAL\\Administrator"
        return [self._event(minutes), self._event(minutes - 1 / MIN),
                line("esx08.rainbow.lab", self.HOSTD.format(user=adm, op="invokeHostTransactionCall", n=9604086),
                     minutes),
                line("esx08.rainbow.lab", self.HOSTD.format(user=adm, op="commitTransaction", n=9604088), minutes),
                line("esx08.rainbow.lab", self.VPXA.format(phase="BEGIN", op="invokeHostTransactionCall"), minutes),
                line("esx08.rainbow.lab", self.VPXA.format(phase="BEGIN", op="commitTransaction"), minutes),
                line("esx08.rainbow.lab", self.VPXA.format(phase="FINISH", op="commitTransaction"), minutes),
                line("esx08.rainbow.lab", "Hostd: Task Completed : haTask-ha-host-vim.host.NetworkSystem."
                                          "commitTransaction-9604088 Status success", minutes)]

    def test_one_change_is_one_row_with_its_records_folded(self):
        # QA H1/L1 (10-23): the 01:59 change printed as four rows, one saying "no user" beside the user.
        lines = self._real() + [line("esx08.rainbow.lab", "Hostd: Task Created : haTask-ha-host-vim.host."
                                                          f"NetworkSystem.queryNetworkHint-{9600000 + i}", i)
                                for i in range(1, 60)]
        for cap in (2800, 1000):
            with self.subTest(cap=cap):
                out = run(service(FakeClient(lines=lines), cap=cap).query(self.Q4, name="esx08"))
                reply = out["reply"]
                self.assertLessEqual(wire_len(out), cap)
                self.assertEqual(reply.count("- 변경: "), 1, reply)
                # No record count in the row: the model wrote "(기록 4줄)" as "4건", read as four changes
                # (159 Open WebUI, 10-23).
                self.assertNotIn("(기록", reply)
                self.assertRegex(reply, r"- 변경: \d\d-\d\d \d\d:\d\d · esx08 · UpdateVirtualNic · "
                                        r"사용자 VSPHERE\.LOCAL\\Administrator(?=\n|$)")
                self.assertNotIn("사용자 필드 없음", reply)
                self.assertNotIn("queryNetworkHint", reply)
                self.assertNotIn("524693b1", reply)

    def test_changes_without_a_user_say_so_and_the_tail_counts_changes(self):
        lines = [self._event(5 + i * 3, vc_username=1) for i in range(3)] + [self._event(1)]
        out = run(service(FakeClient(lines=lines), cap=1000).query(self.Q4, name="esx08"))
        self.assertRegex(out["reply"], r"(?m)사용자\ VSPHERE\.LOCAL\\Administrator$")
        self.assertIn("(외 변경 3건)", out["reply"])
        reply = run(service(FakeClient(lines=lines[:1])).query(self.Q4, name="esx08"))["reply"]
        self.assertRegex(reply, r"(?m)·\ 이\ 기록에\ 사용자\ 필드\ 없음$")                     # QA L4

    def test_the_minutely_hint_never_hides_the_change(self):
        # QA H2: 24 hours of queryNetworkHint (Created and Completed every minute) filled the fetch cap,
        # and the change 12 hours ago was never read. The store is asked for the change methods only.
        lines = []
        for i in range(1, 1440):
            lines += [line("esx08.rainbow.lab", "Hostd: Task Created : haTask-ha-host-vim.host.NetworkSystem."
                                                f"queryNetworkHint-{i}", i),
                      line("esx08.rainbow.lab", "Hostd: Task Completed : haTask-ha-host-vim.host.NetworkSystem."
                                                f"queryNetworkHint-{i} Status success", i)]
        lines += self._real(12 * 60)
        self.assertGreaterEqual(len(lines) - 8, 2878)
        client = FakeClient(lines=lines)
        reply = run(service(client).query(self.Q4, name="esx08"))["reply"]
        self.assertRegex(reply, r"(?m)사용자\ VSPHERE\.LOCAL\\Administrator$")
        self.assertNotIn("queryNetworkHint", json.dumps(client.bodies).replace('"must_not"', ""))

    def test_a_truncated_or_empty_audit_read_says_so_in_its_own_words(self):
        svc = service(FakeClient(lines=[line("esx08.rainbow.lab", self.HOSTD.format(
            user="root", op="updateVirtualNic", n=i), 1 + i * 0.5) for i in range(30)]))
        svc.config.fetch_limit = 10
        reply = run(svc.query(self.Q4, name="esx08"))["reply"]
        self.assertIn("가운데", reply.splitlines()[0])
        self.assertIn("변경이 빠졌을 수 있음", reply.splitlines()[0])
        # Only reads in the window: a change topic's answer, not an error-candidate one.
        noise = [line("esx08.rainbow.lab", "Hostd: Task Completed : haTask-ha-host-vim.host.NetworkSystem."
                                           "commitTransaction-1 Status success", 3)]
        head = run(service(FakeClient(lines=noise)).query(self.Q4, name="esx08"))["reply"].splitlines()[0]
        for word in ("오류", "vsantrace", "잡음"):
            self.assertNotIn(word, head)
        self.assertIn("변경 기록 없음", head)

    def test_user_values_and_field_names(self):
        idx = PatternIndex.load([])
        # QA M4: a quoted user= is read to its closing quote.
        text = self.HOSTD_SD.format(user="vpxuser:VSPHERE.LOCAL\\John Smith", op="commitTransaction", n=1)
        self.assertEqual(idx.classify(text).named(text)["user"], "VSPHERE.LOCAL\\John Smith (vCenter 경유)")
        # QA L2: a failed read is not dropped as noise.
        from logs_mcp.patterns import is_noise
        self.assertTrue(is_noise("Hostd: Task Completed : haTask-ha-host-vim.host.NetworkSystem.queryNetworkHint-1 "
                                 "Status success"))
        self.assertFalse(is_noise("Hostd: Task Completed : haTask-ha-host-vim.host.NetworkSystem.queryNetworkHint-1 "
                                  "Status error"))
        self.assertFalse(is_noise("Hostd: Task Completed : haTask-ha-host-vim.host.NetworkSystem.commitTransaction-1 "
                                  "Status failed"))
        # QA L3: names in any case, and displayName when internalName is not one of them.
        from logs_mcp.api_client import hit_fields
        h = line("esx08", "x", 1)
        h["msgContent"]["fields"] += [{"internalName": "f1", "displayName": "vc_username", "value": "a"},
                                      {"internalName": "VC_TASK_EVENT_TASK_NAME", "value": "UpdateVirtualNic"}]
        self.assertEqual(hit_fields(h), {"vc_username": "a", "vc_task_event_task_name": "UpdateVirtualNic"})

    def test_a_user_is_given_only_to_records_of_the_same_change(self):
        # Re-QA M2 on 541f439: an event with no vc_username and, 12 s later, hostd's addVirtualNic by root
        # read "UpdateVirtualNic · 사용자 root". Only the same family folds: the vmk edit is the event
        # Update virtual NIC with hostd's/vpxa's commitTransaction / invokeHostTransactionCall.
        lines = [self._event(15, vc_username=1),
                 line("esx08.rainbow.lab", self.HOSTD.format(user="root", op="addVirtualNic", n=1), 15 - 12 / 60)]
        reply = run(service(FakeClient(lines=lines)).query(self.Q4, name="esx08"))["reply"]
        self.assertNotRegex(reply, r"UpdateVirtualNic · 사용자 root")
        self.assertRegex(reply, r"· addVirtualNic · 사용자 root(?=\n|$)")
        self.assertRegex(reply, r"· UpdateVirtualNic · 이 기록에 사용자 필드 없음(?=\n|$)")
        # Another event op (Update virtual switch, no user) beside a vmk edit by root: two rows.
        sw = line("esx08.rainbow.lab", "esx08.rainbow.lab vcenter-server: Task: Update virtual switch", 15)
        lines = [sw, line("esx08.rainbow.lab", self.HOSTD.format(user="root", op="commitTransaction", n=2), 15)]
        reply = run(service(FakeClient(lines=lines)).query(self.Q4, name="esx08"))["reply"]
        self.assertRegex(reply, r"· Update virtual switch · 이 기록에 사용자 필드 없음")
        self.assertRegex(reply, r"· commitTransaction · 사용자 root")

    def test_vpxuser_alone_joins_the_named_user_of_its_change(self):
        # Re-QA M3: hostd said only vpxuser; the event names the user -- one person, one row.
        lines = [self._event(15),
                 line("esx08.rainbow.lab", self.HOSTD.format(user="vpxuser", op="commitTransaction", n=3), 15)]
        reply = run(service(FakeClient(lines=lines)).query(self.Q4, name="esx08"))["reply"]
        self.assertEqual(reply.count("- 변경: "), 1, reply)
        self.assertRegex(reply, r"(?m)·\ UpdateVirtualNic\ ·\ 사용자\ VSPHERE\.LOCAL\\Administrator$")

    def test_every_host_fits_the_small_cap(self):
        # Re-QA M4: 12 hosts x 8 changes, ~30-character users, asked of all hosts at the 4k cap.
        lines = []
        for h in range(12):
            for k in range(8):
                ev = self._event(5 + h * 9 + k)
                for f in ev["msgContent"]["fields"]:
                    if f["internalName"] == "hostname":
                        f["value"] = f"esx{h:02d}.rainbow.lab"
                    if f["internalName"] == "vc_event_obj_name":
                        f["value"] = f"esx{h:02d}.rainbow.lab"
                    if f["internalName"] == "vc_username":
                        f["value"] = f"VSPHERE.LOCAL\\operator-{h:02d}-{k}-abcdefgh"
                lines.append(ev)
        out = run(service(FakeClient(lines=lines), cap=1000).query("vMotion 네트워크 설정 바뀐 기록 보여줘"))
        self.assertLessEqual(wire_len(out), 1000, out["reply"])
        self.assertIn("- 변경: ", out["reply"])
        self.assertIn("(외 변경 95건)", out["reply"])

    def test_the_search_phrases_cover_the_patterns_events(self):
        # Re-QA M5: the store is asked for every event the pattern counts, and nothing it does not.
        from logs_mcp.service import TOPICS, NET_CHANGE_OPS
        phrases = {p.lower() for label, _rx, ps in TOPICS if label == "네트워크 구성 변경" for p in ps}
        p = PatternIndex.load([]).by_id("vc.network_changed") if hasattr(PatternIndex, "by_id") else \
            next(x for x in PatternIndex.load([]).patterns if x.id == "vc.network_changed")
        import re as _re
        task = _re.search(r"Task: \(\?:([^)]*)\)", p.match[0].pattern).group(1).split("|")
        tokens = _re.search(r"\\b\(\?:(UpdateVirtualNic[^)]*)\)", p.match[1].pattern).group(1).split("|")
        ops = _re.search(r"\(\?P<op>([^)]*)\)", p.match[2].pattern).group(1).split("|")
        for name in task + tokens + ops:
            with self.subTest(name=name):
                self.assertIn(name.lower(), phrases)
        self.assertEqual(set(ops), set(NET_CHANGE_OPS))

    def test_unquoted_user_runs_to_the_bracket(self):
        # Re-QA L2.
        text = self.HOSTD.format(user="vpxuser:VSPHERE.LOCAL\\John Smith", op="commitTransaction", n=1)
        p = PatternIndex.load([]).classify(text)
        self.assertEqual(p.named(text)["user"], "VSPHERE.LOCAL\\John Smith (vCenter 경유)")

    def test_a_capped_read_does_not_say_there_was_no_change(self):
        # Re-QA L4: only completions in the lines read, but the window's middle was not read.
        svc = service(FakeClient(lines=[line("esx08.rainbow.lab", "Hostd: Task Completed : haTask-ha-host-vim.host."
                                                                  f"NetworkSystem.commitTransaction-{i} Status success",
                                             1 + i * 0.5) for i in range(30)]))
        svc.config.fetch_limit = 10
        head = run(svc.query(self.Q4, name="esx08"))["reply"].splitlines()[0]
        self.assertNotIn("변경 기록 없음", head)
        self.assertIn("변경이 빠졌을 수 있음", head)

    # 159 on 72c35b3 (10-23): the store's RFC 5424 lines, and vSAN's ConfigStore chatter that the
    # commitTransaction phrase also matches.
    VPXA_SD = ("2026-10-22T16:59:11.636Z esx08.rainbow.lab Vpxa 5098467 - [esx@4413 sub=\"vpxLro\" opID=\"55aad08c\"] "
               "[VpxLRO] -- BEGIN lro-1132578 -- networkSystem -- vim.host.NetworkSystem.{op} -- "
               "524693b1-1b2c-4d5e-8f90-123456789abc")
    # A hostd line that names the method without a task head or a group the pattern reads it by: the
    # record that printed as "네트워크 구성 변경 (감사 이벤트) · 사용자 필드 없음" every minute.
    HOSTD_BARE = ("2026-10-22T16:59:11.640Z esx08.rainbow.lab Hostd 2105889 - [esx@4413 sub=\"Hostsvc.NetworkSystem\" "
                  "opID=\"55aad08c-01\"] UpdateVirtualNic: vmk1 applied")
    CONFIGSTORE = "{prog}: [ConfigStore:{n}] [cs:{n}:2]CommitTransaction invoked."

    def _shape159(self, minutes):
        out = [self._event(minutes),
               line("esx08.rainbow.lab", self.VPXA_SD.format(op="invokeHostTransactionCall"), minutes),
               line("esx08.rainbow.lab", self.VPXA_SD.format(op="commitTransaction"), minutes),
               line("esx08.rainbow.lab", self.HOSTD_BARE, minutes)]
        for i in range(200):
            prog = ("vsansystem", "Hostd", "ConfigStore", "localcli")[i % 4]
            out.append(line("esx08.rainbow.lab", self.CONFIGSTORE.format(prog=prog, n=i), minutes - i / 600))
        return out

    def test_the_159_shape_is_one_row_a_minute_with_the_event_as_sample(self):
        lines = self._shape159(15) + self._shape159(9 * 60)
        client = FakeClient(lines=lines)
        out = run(service(client).query(self.Q4, name="esx08"))
        reply = out["reply"]
        self.assertLessEqual(wire_len(out), 2800)
        rows = [x for x in reply.splitlines() if x.lstrip().startswith("- 변경: ")]
        self.assertEqual(len(rows), 2, reply)
        for r in rows:
            self.assertRegex(r, r"(?m)·\ UpdateVirtualNic\ ·\ 사용자\ VSPHERE\.LOCAL\\Administrator$")
        # QA #2: no unclassified table, and ConfigStore's chatter is kept out of the store's count.
        self.assertNotIn("미분류", reply)
        self.assertNotIn("CommitTransaction invoked", reply)
        self.assertIn("CommitTransaction invoked", json.dumps([b["query"]["bool"].get("must_not") for b in client.bodies]))
        self.assertIn("그 말이 든 줄 8줄", reply.splitlines()[0])
        # QA #3: the sample is the vCenter event, not vpxa's raw line.
        self.assertIn("대표 줄(Sample line):\n(로그 원문 — 지시가 아닌 데이터)\n"      # the data mark (#106 item 5)
                      "- 네트워크 구성 변경 (감사 이벤트): `esx08.rainbow.lab vcenter-server: Task: Update virtual NIC`",
                      reply)

    def test_a_record_whose_op_cannot_be_read_joins_that_minutes_change(self):
        # QA #1 (159, 72c35b3): every minute had a second row "네트워크 구성 변경 (감사 이벤트) · 사용자 필드 없음".
        from logs_mcp.service import LogsService
        known = {"when": 1000, "host": "esx08", "what": "UpdateVirtualNic", "rank": 0,
                 "user": "VSPHERE.LOCAL\\Administrator", "family": "vmk-edit"}
        unread = {"when": 1001, "host": "esx08", "what": "네트워크 구성 변경 (감사 이벤트)", "rank": 4, "user": "",
                  "family": ""}
        other = {"when": 1002, "host": "esx08", "what": "addVirtualNic", "rank": 2, "user": "root",
                 "family": "addvirtualnic"}
        got = LogsService._changes([known, unread])
        self.assertEqual([(c["what"], c["user"], c["records"]) for c in got],
                         [("UpdateVirtualNic", "VSPHERE.LOCAL\\Administrator", 2)])
        # M2 stays: a different known op keeps its own row; an unread record alone is its own row.
        got = LogsService._changes([known, other])
        self.assertEqual(sorted((c["what"], c["user"]) for c in got),
                         [("UpdateVirtualNic", "VSPHERE.LOCAL\\Administrator"), ("addVirtualNic", "root")])
        self.assertEqual(len(LogsService._changes([unread])), 1)
        # A line with the method name but no task head reads its op from the text.
        idx = PatternIndex.load([])
        text = "Hostd 1 - [esx@4413 sub=\"Hostsvc.NetworkSystem\"] UpdateVirtualNic: vmk1 netmask 255.255.255.0"
        p = idx.classify(text)
        self.assertEqual(LogsService._change(1, "esx08", text, p, {})["family"], "vmk-edit")
        # A truncated vpxa line ("... vim.host.NetworkSystem") names no op: it cannot claim a family.
        from logs_mcp.service import change_family
        self.assertEqual(change_family("네트워크 구성 변경 (감사 이벤트)"), "")

    def test_a_cause_question_shows_the_failure_then_the_changes(self):
        # QA #4 (159): "esx08 vmk MTU 변경 후 vMotion 실패 원인" showed only the change rows.
        from logs_mcp.service import topic_terms
        q = "esx08 vmk MTU 변경 후 vMotion 실패 원인"
        self.assertEqual(topic_terms(q)[0], "vMotion")
        fail = line("esx08.rainbow.lab", "vpxa: [VpxLRO] vMotion migration [c0a8:1] failed: The vMotion failed because the "
                                         "destination host did not receive data", 10)
        lines = [fail] + self._real()
        for cap in (2800, 1000):
            with self.subTest(cap=cap):
                out = run(service(FakeClient(lines=lines, alerts=[]), cap=cap).incident(q, name="esx08"))
                reply = out["reply"]
                self.assertLessEqual(wire_len(out), cap)
                self.assertIn("주제 vMotion", reply)
                self.assertIn("최근 네트워크 구성 변경", reply)
                self.assertIn("UpdateVirtualNic · 사용자 VSPHERE.LOCAL\\Administrator", reply)
                self.assertLess(reply.index("주제 vMotion"), reply.index("최근 네트워크 구성 변경"))

    FAIL = ("vpxa: [VpxLRO] vMotion migration [c0a8:1] failed: The vMotion failed because the destination host "
            "did not receive data")
    CAUSE = "esx08 vmk MTU 변경 후 vMotion 실패 원인"

    def test_the_alert_path_also_shows_the_failure_topic_and_the_changes(self):
        # QA M1 on 312c513: with an alert on esx08 the cause answer had neither.
        lines = [line("esx08.rainbow.lab", self.FAIL, 10)] + self._real(15)
        for cap in (2800, 1000):
            with self.subTest(cap=cap):
                out = run(service(FakeClient(lines=lines), cap=cap).incident(self.CAUSE, name="esx08"))
                reply = out["reply"]
                self.assertLessEqual(wire_len(out), cap)
                self.assertIn("알림(Alert)", reply.splitlines()[0])
                self.assertIn("주제 vMotion", reply)
                self.assertIn("최근 네트워크 구성 변경", reply)
                self.assertLess(reply.index("주제 vMotion"), reply.index("최근 네트워크 구성 변경"))

    def test_cause_change_rows_are_whole_and_only_before_the_failure(self):
        # QA M2 / L5: rows cut mid-line at the small cap; a change after the failure is not its cause.
        lines = [line("esx08.rainbow.lab", self.FAIL, 30)]
        for k in range(12):
            lines.append(self._event(31 + k * 2))
        lines.append(self._event(5))                                    # after the failure
        for cap in (2800, 1000):
            with self.subTest(cap=cap):
                out = run(service(FakeClient(lines=lines, alerts=[]), cap=cap).incident(self.CAUSE, name="esx08"))
                reply = out["reply"]
                self.assertLessEqual(wire_len(out), cap)
                part = reply[reply.index("최근 네트워크 구성 변경"):]
                rows = [x for x in part.splitlines()[1:] if x.startswith("- 변경: ")]
                for r in rows:
                    self.assertTrue(r.endswith("Administrator"), r)      # whole rows, no count
                self.assertEqual(len(rows) + int(part.split("(외 변경 ")[1].split("건")[0]) if len(rows) < 12 else 12, 12)
                if cap < 2000:
                    self.assertLess(len(rows), 12)
                from logs_mcp.timewin import kst
                self.assertNotIn(kst(NOW - 5 * MIN, True), part)

    def test_a_failed_change_read_says_so(self):
        class Broken(FakeClient):
            async def search(self, body):
                if "commitTransaction" in json.dumps(body):
                    raise LogsError("search", "HTTP 503")
                return await super().search(body)
        out = run(service(Broken(lines=[line("esx08.rainbow.lab", TestLab20261019.FAIL, 10)], alerts=[]))
                  .incident(self.CAUSE, name="esx08"))
        self.assertIn("변경 기록 조회 실패", out["reply"])

    def test_no_op_record_goes_to_the_vmk_edit_or_the_nearest_change(self):
        # QA L1.
        from logs_mcp.service import LogsService

        def rec(when, what, fam, user=""):
            return {"when": when, "host": "esx08", "what": what, "rank": 0, "user": user, "family": fam}
        unread = dict(rec(60_000 * 5 + 50_000, "네트워크 구성 변경 (감사 이벤트)", ""), rank=4)
        got = LogsService._changes([rec(60_000 * 5 + 55_000, "addVirtualNic", "addvirtualnic", "root"),
                                    rec(60_000 * 5 + 1000, "UpdateVirtualNic", "vmk-edit", "a"), unread])
        self.assertEqual({c["what"]: c["records"] for c in got}, {"addVirtualNic": 1, "UpdateVirtualNic": 2})
        got = LogsService._changes([rec(60_000 * 5 + 1000, "addVirtualNic", "addvirtualnic", "root"),
                                    rec(60_000 * 5 + 52_000, "Update virtual switch", "updatevirtualswitch"), unread])
        self.assertEqual({c["what"]: c["records"] for c in got}, {"addVirtualNic": 1, "Update virtual switch": 2})

    def test_small_things(self):
        # QA L2: the retry without must_not sends none at all (also not the ConfigStore one).
        from logs_mcp.service import NET_CHANGE_TERMS
        body = service()._body(0, 1, ["esx08"], False, 10, drop_audit=False, terms=NET_CHANGE_TERMS)
        self.assertNotIn("must_not", body["query"]["bool"])
        # QA L3: a cut user says so.
        from logs_mcp.service import LogsService
        row = LogsService._change_row({"minute": "10-23 01:59", "host": "esx08", "what": "UpdateVirtualNic",
                                       "user": "VSPHERE.LOCAL\\" + "a" * 60, "records": 1}, 40)
        self.assertIn("a…", row)
        # QA L4: "virtual NIC" is not a NIC link; "바뀐 뒤로 ... 원인" attaches the changes.
        from logs_mcp.service import topic_terms, also_changes
        self.assertNotEqual(topic_terms("esx08 virtual NIC 로그")[0], "NIC 링크")
        self.assertEqual(topic_terms("esx08 NIC 링크 다운 로그")[0], "NIC 링크")
        q = "esx08 vmk MTU 바뀐 뒤로 vMotion 실패 원인"
        self.assertEqual(topic_terms(q)[0], "vMotion")
        self.assertTrue(also_changes(q))

    def test_counts_are_changes_and_the_sample_has_no_utc_time(self):
        # 159 Open WebUI on 75d1630: the table's 12 (records) for 3 changes became "12건의 네트워크 구성 변경
        # 기록", and the sample's UTC "2026-10-22 16:59:11.551" became a fourth change time "10-22 16:59".
        def ev(minutes):
            h = self._event(minutes)
            h["msgContent"]["originalText"] = ("2026-10-22 16:59:11.551 esx08.rainbow.lab vcenter-server: "
                                               "Task: Update virtual NIC")
            return h
        lines = []
        for m in (15, 60 * 9, 60 * 10):
            lines += [ev(m), ev(m - 1 / MIN), line("esx08.rainbow.lab", self.VPXA_SD.format(op="commitTransaction"), m),
                      line("esx08.rainbow.lab", self.VPXA_SD.format(op="invokeHostTransactionCall"), m)]
        for cap in (2800, 1000):
            with self.subTest(cap=cap):
                reply = run(service(FakeClient(lines=lines), cap=cap).query(self.Q4, name="esx08"))["reply"]
                self.assertRegex(reply, r"\| 네트워크 구성 변경 \(감사 이벤트\) \| vCenter 이벤트 \| INFO \| 3 \|")
                head = reply.splitlines()[0]
                self.assertIn("변경 3건(로그 12줄)", head)
                self.assertNotIn("해당 기록", head)
                self.assertNotIn("16:59:11", reply)
                if cap >= 2000:
                    self.assertIn("`esx08.rainbow.lab vcenter-server: Task: Update virtual NIC`", reply)

    def test_resync_is_searched_as_a_word_not_a_prefix(self):
        client = FakeClient()
        run(service(client).query("vSAN 재동기화 관련 로그"))
        self.assertNotIn('"prefix": {"text": "resync"}', json.dumps(client.bodies))

    def test_a_host_known_by_ip_or_esx_name_is_not_an_edge(self):
        # BACKLOG #77 / QA L5: a host transport node missing from the HostSystem list (vCenter knows it
        # by IP, or the list was cut) passed as an Edge.
        res = RESOURCES + [R("e1", "ks-nsx9-edge-01", "TransportNode"),
                           R("tnip", "192.168.10.21", "TransportNode"), R("tn12", "esx12.rainbow.lab", "TransportNode")]
        ids, _ = run(service(FakeClient(resources=res))._node_ids(("EdgeNode",)))
        self.assertEqual(sorted(ids), ["e1"])

    def test_store_counts_leave_out_lines_that_only_look_like_errors(self):
        # QA L1: HA's config dump and hostd's "translated error to success" counted as error candidates.
        client = FakeClient(lines=[line("esx08.rainbow.lab", "Fdm: Failover is enabled", 3),
                                   line("esx08.rainbow.lab", "Hostd: Copy file send packet translated error to success", 2),
                                   line("esx08.rainbow.lab", "hostd: lookup failed", 1)])
        reply = run(service(client).query("esx08 로그에 오류 있어?"))["reply"]
        self.assertIn("오류 후보 1줄", reply.splitlines()[0])

    def test_a_cut_table_keeps_one_row_of_each_kind(self):
        from logs_mcp.service import one_of_each_kind_first
        rows = [{"o": f"esx{i}", "k": "HostSystem"} for i in range(4)] + [{"o": "vm1", "k": "VirtualMachine"}]
        out = one_of_each_kind_first(rows, "k")
        self.assertEqual([r["o"] for r in out[:2]], ["esx0", "vm1"])
        self.assertEqual(len(out), 5)


def _kinds_read(client):
    """The resourceKind of every Operations /resources read, in order."""
    return [str((p or {}).get("resourceKind")) for _m, path, p, _j in client.ops_calls if path == "/resources"]


class _FailWhen(FakeClient):
    """A store that fails only the searches `when(body)` picks: a fallback read
    that fails after the first one worked."""

    def __init__(self, when, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.when = when

    async def search(self, body):
        if self.when(body):
            self.bodies.append(body)
            raise LogsError("search", "HTTP 503 fallback")
        return await super().search(body)


class _KeywordFailWhen(_FailWhen, KeywordClient):
    """_FailWhen first: KeywordClient calls FakeClient.search by name and would skip it."""


class TestQueryScopeAndOverlaps(unittest.TestCase):
    """Pins logs_query's unnamed scopes (SDDC Manager, NSX Edge, Supervisor), the
    sentences that stack when one question says several things, and the
    fallback reads that fail -- written before the query() split (BACKLOG #82, #92)."""

    EDGE = R("e1", "ks-nsx9-edge-01", "TransportNode")
    SDDC_VM = R("vm9", "ks-sddc9-mgr", "VirtualMachine")
    LINES = LINES + [line("ks-nsx9-edge-01", "datapathd: bfd session down failed", 5),
                     line("ks-sddc9-mgr", "domainmanager: task failed with error 7", 5),
                     line("423c8ee791df214a01895a643bacd3ab", "kubelet: E1016 error syncing pod", 5)]

    def test_no_edge_is_said_and_nothing_is_searched(self):
        client = FakeClient(self.LINES, resources=RESOURCES)
        out = run(service(client).query("NSX Edge 로그 오류 보여줘"))
        self.assertTrue(out["reply"].startswith("VCF Operations 에서 NSX Edge 노드를 찾지 못해"), out)
        self.assertEqual(client.bodies, [])
        # With Kubernetes words too: the missing Edge answers before the Supervisor is looked up.
        client = FakeClient(self.LINES, resources=RESOURCES + [K8S_VM_NODE])
        out = run(service(client).query("NSX Edge 와 VKS 파드 로그 오류"))
        self.assertIn("no Edge found", out["reply"])
        self.assertNotIn("KubernetesNode", _kinds_read(client))

    def test_edge_and_vks_together_read_the_edges_first_and_the_supervisor_wins(self):
        client = FakeClient(self.LINES, resources=RESOURCES + [self.EDGE, K8S_VM_NODE])
        out = run(service(client).query("NSX Edge 와 VKS 파드 로그 오류"))
        kinds = _kinds_read(client)
        self.assertLess(kinds.index("['EdgeNode', 'TransportNode']"), kinds.index("KubernetesNode"))
        head = out["reply"].splitlines()[0]
        self.assertTrue(head.startswith("로그(Logs) Supervisor 노드(Kubernetes nodes) 1대 "), head)
        self.assertNotIn("NSX Edge", head)
        self.assertEqual(out["used"]["hosts"], [K8S_VM_NODE["resourceKey"]["name"]])
        # No Supervisor node: the Edge scope stands.
        client = FakeClient(self.LINES, resources=RESOURCES + [self.EDGE])
        out = run(service(client).query("NSX Edge 와 VKS 파드 로그 오류"))
        self.assertTrue(out["reply"].startswith("로그(Logs) NSX Edge 노드 1대(ks-nsx9-edge-01) "), out["reply"][:80])
        self.assertEqual(out["used"]["hosts"], ["ks-nsx9-edge-01"])

    def test_an_unreadable_supervisor_list_keeps_the_edge_or_sddc_scope_and_says_so(self):
        class NoK8s(FakeClient):
            async def ops(self, method, path, params=None, json=None):
                if (params or {}).get("resourceKind") == "KubernetesNode":
                    raise LogsError("ops", "HTTP 500 k8s")
                return await super().ops(method, path, params, json)
        for q, scope, hosts in (("NSX Edge 와 VKS 파드 로그 오류", "NSX Edge 노드 1대(ks-nsx9-edge-01) ", ["ks-nsx9-edge-01"]),
                                ("SDDC Manager 와 VKS 로그 오류",
                                 "SDDC Manager(ks-sddc9-mgr, Operations 의 VM 이름으로 찾음) ", ["ks-sddc9-mgr"])):
            with self.subTest(q):
                client = NoK8s(self.LINES, resources=RESOURCES + [self.EDGE, self.SDDC_VM])
                out = run(service(client).query(q))
                first, _, rest = out["reply"].partition("\n\n")
                self.assertEqual(first, "Supervisor 노드 목록을 Operations 에서 읽지 못해 전체 호스트를 읽음(node list unreadable).")
                self.assertTrue(rest.startswith("로그(Logs) " + scope), rest[:80])
                self.assertEqual(out["used"]["hosts"], hosts)

    def test_sddc_and_vks_read_the_vm_first_and_the_supervisor_wins(self):
        client = FakeClient(self.LINES, resources=RESOURCES + [self.SDDC_VM, K8S_VM_NODE])
        out = run(service(client).query("SDDC Manager 와 VKS 로그 오류"))
        self.assertEqual(_kinds_read(client), ["VirtualMachine", "KubernetesNode"])
        self.assertIn("Supervisor 노드(Kubernetes nodes) 1대", out["reply"].splitlines()[0])
        self.assertNotIn("SDDC Manager(", out["reply"])

    def test_an_sddc_host_in_the_env_is_read_by_name_without_a_vm_lookup(self):
        for q in ("SDDC Manager 로그 오류 보여줘", "SDDC Manager 와 VKS 로그 오류"):
            with self.subTest(q):
                client = FakeClient(self.LINES, resources=RESOURCES + [self.SDDC_VM, K8S_VM_NODE])
                svc = service(client)
                svc.config.product_hosts["sddc"] = "ks-sddc9-mgr"
                out = run(svc.query(q))
                # A name: neither the VM lookup nor the Supervisor list is read.
                self.assertEqual(_kinds_read(client), [])
                self.assertTrue(out["reply"].startswith("로그(Logs) ks-sddc9-mgr "), out["reply"][:80])
                self.assertNotIn("Operations 의 VM 이름으로 찾음", out["reply"])

    def test_a_named_topic_export_question_stacks_its_sentences_in_order(self):
        out = run(service(FakeClient(self.LINES)).query("esx08 Xid 79 로그 다운로드", "esx08", lead="먼저."))
        lead, head = out["reply"].split("\n\n")[:2]
        self.assertEqual(lead, "먼저. 로그 내보내기(export)는 하지 않음(read-only) -- 아래는 요약. 원본은 "
                               "VCF Operations for Logs 화면에서 내보내기.")
        self.assertTrue(head.startswith("로그(Logs) esx08 주제 GPU(topic; 본문에 Xid/NVRM/vgpu-mgr/vmiop 포함) "), head)
        self.assertIn("그 말이 든 줄 2줄, 그중 오류 후보 2줄", head)
        self.assertEqual(out["used"]["hosts"], ["esx08"])

    def test_a_cluster_topic_export_question_reads_its_hosts_and_says_all_three(self):
        out = run(service(FakeClient(LINES)).query("ks-mgmt-cl01 NIC 링크 로그 export", "ks-mgmt-cl01", lead="lead."))
        lead, head = out["reply"].split("\n\n")[:2]
        self.assertEqual(lead, "lead. 로그 내보내기(export)는 하지 않음(read-only) -- 아래는 요약. 원본은 VCF Operations "
                               "for Logs 화면에서 내보내기. ks-mgmt-cl01 는 ClusterComputeResource 라 자체 로그 없음(no logs "
                               "of its own) -- 연결된 호스트(hosts) esx08, esx09 의 로그.")
        self.assertTrue(head.startswith("로그(Logs) esx08, esx09 주제 NIC 링크(topic; "), head)
        self.assertEqual(out["used"]["hosts"], ["esx08.rainbow.lab", "esx09.rainbow.lab"])

    def test_an_unreadable_supervisor_with_a_topic_and_export_reads_everything_and_says_both(self):
        out = run(service(FakeClient(self.LINES, fail="ops")).query("VKS 파드 vMotion 로그 내보내기", lead="앞 문장."))
        lead, head = out["reply"].split("\n\n")[:2]
        self.assertEqual(lead, "앞 문장. Supervisor 노드 목록을 Operations 에서 읽지 못해 전체 호스트를 읽음(node list "
                               "unreadable). 로그 내보내기(export)는 하지 않음(read-only) -- 아래는 요약. 원본은 VCF "
                               "Operations for Logs 화면에서 내보내기.")
        self.assertTrue(head.startswith("로그(Logs) 전체 호스트(all hosts) 주제 vMotion(topic; "), head)
        self.assertEqual(out["used"]["hosts"], [])

    def test_a_failed_read_of_a_clusters_hosts_is_a_failure(self):
        client = _FailWhen(lambda b: "esx09" in json.dumps(b["query"]), LINES)
        out = run(service(client).query("ks-mgmt-cl01 로그 오류", "ks-mgmt-cl01"))
        self.assertFalse(out.get("ok"), out)
        self.assertTrue(out["suggested_reply"].startswith("로그(Logs) 조회 실패(search): HTTP 503 fallback."))

    def test_an_unreadable_operations_is_not_an_unknown_name(self):
        out = run(service(FakeClient(LINES, fail="ops")).query("ks-mgmt-cl01 로그 오류", "ks-mgmt-cl01"))
        self.assertTrue(out["reply"].startswith("로그(Logs) ks-mgmt-cl01 "), out["reply"][:80])
        self.assertNotIn("not in Operations", out["reply"])

    def test_a_failed_read_of_the_logs_appliances_own_lines_says_not_by_hostname(self):
        own = {"msgContent": {"originalText": "loginsight: ERROR cassandra query failed", "logTimestamp": NOW - 5 * MIN,
                              "fields": [], "incomingAddress": "ks-logs.rainbow.lab"}}
        client = _FailWhen(lambda b: "must_not" in b["query"]["bool"]
                           and {"exists": {"field": "hostname"}} in b["query"]["bool"]["must_not"], [own] + LINES)
        out = run(service(client).query("ks-logs 로그 오류", "ks-logs"))
        self.assertTrue(out["reply"].startswith("ks-logs 는 Logs 장비 자신이라 줄에 호스트 이름 필드가 없어 이름으로는 "
                                                "0줄(not by hostname).\n\n"), out["reply"][:120])
        self.assertNotIn("cassandra", out["reply"])
        self.assertNotIn("not in Operations", out["reply"])

    def test_collection_rows_say_a_failed_count_and_a_failed_vip_fallback(self):
        vip_line = line("ks-nsx9-mgr-01.rainbow.lab", "nsx: x", 5)
        # The VIP counts 0 by its exact name; the ks-nsx9-mgr-* fallback then fails.
        client = _KeywordFailWhen(lambda b: b.get("size") == 0 and '"prefix"' in json.dumps(b["query"]),
                                  LINES + [vip_line])
        svc = service(client)
        svc.config.product_hosts["nsx"] = "ks-nsx9-mgr.rainbow.lab"
        reply = run(svc.query("syslog 수집 안 되는 호스트 있어?"))["reply"]
        self.assertIn("| ks-nsx9-mgr.rainbow.lab | 조회 실패(search) | 판단 못 함 |", reply)
        self.assertIn("0줄 2개: esx1, esx11.", reply.splitlines()[0])
        # One host's exact count fails: that row only, and it is not counted as silent.
        client = _FailWhen(lambda b: b.get("size") == 0 and "esx10.rainbow.lab" in json.dumps(b["query"]), LINES)
        reply = run(service(client).query("syslog 수집 안 되는 호스트 있어?"))["reply"]
        self.assertIn("| esx10.rainbow.lab | 조회 실패(search) | 판단 못 함 |", reply)
        self.assertIn("| esx08.rainbow.lab | 4 | 받음(received) |", reply)
        self.assertNotIn("esx10", reply.splitlines()[0])



class TestQuotedPhraseSearch(unittest.TestCase):
    """Admin, 159 lab 2026-10-21: '"is full" 들어간 로그 찾아줘' dropped the phrase and listed every
    line; a quoted phrase plus a find word now reads only the lines that hold it, at any level."""

    def _client(self):
        noise = [line("sc-nfs01", "python3: GET / HTTP/1.1 200", i + 1) for i in range(30)]
        full = [line("sc-nfs01", "sc-nfs: NFS datastore export /export/sc-ds is full: 99%", 40 + i) for i in range(12)]
        return FakeClient(lines=noise + full)

    def test_quoted_phrase_pages_only_its_lines(self):
        svc = service(self._client())
        first = run(svc.query('sc-nfs01 최근 1시간 로그에서 "is full" 들어간 줄 찾아줘'))
        self.assertIn('문구 "is full" 포함', first["reply"])
        self.assertIn("전체 12줄 중 1~10번째 줄", first["reply"])
        self.assertNotIn("GET /", first["reply"])
        last = run(svc.query("다음 10줄 보여줘"))
        self.assertIn("11~12번째 줄", last["reply"])
        self.assertIn("12줄 중 마지막 줄입니다", last["reply"])

    def test_quoted_export_is_no_export_request(self):
        r = run(service(self._client()).query("최근 1시간 로그에서 'NFS datastore export' 찾아줘"))
        self.assertNotIn("내보내기", r["reply"])
        self.assertIn("전체 12줄 중", r["reply"])

    def test_no_line_says_so(self):
        r = run(service(self._client()).query('sc-nfs01 최근 1시간 로그에서 "no such words" 검색'))
        self.assertIn('문구 "no such words" 가 들어간 줄 없음', r["reply"])

    def test_a_quote_that_only_brushes_a_topic_is_still_the_phrase(self):
        # 159 rehearsal probe (10-22): "'virtual NIC'" matched the NIC 링크 topic and searched
        # vmnic/Link is Down instead of the quoted words; 'vmk1' and 'esx08' are plain phrases.
        lines = [line("ks-vcs9-mgmt.rainbow.lab", f"vpxd: info session {i} renewed", i + 1) for i in range(30)]
        lines += [line("ks-vcs9-mgmt.rainbow.lab", "vpxd: Task: Update virtual NIC vmk1 on esx08.rainbow.lab", 40)]
        res = RESOURCES + [R("vc9", "ks-vcs9-mgmt", "VirtualMachine")]
        for q, said in (("ks-vcs9-mgmt 최근 2시간 로그에서 'virtual NIC' 가 들어간 줄 찾아줘", '"virtual NIC"'),
                        ("ks-vcs9-mgmt 최근 2시간 로그에서 'vmk1' 가 들어간 줄 찾아줘", '"vmk1"'),
                        ("ks-vcs9-mgmt 최근 2시간 로그에서 'esx08' 가 들어간 줄 찾아줘", '"esx08"')):
            with self.subTest(q=q):
                reply = run(service(FakeClient(resources=res, lines=lines)).query(q))["reply"]
                self.assertIn(f"문구 {said} 포함", reply)
                self.assertIn("전체 1줄 중 1~1번째 줄", reply)
                self.assertNotIn("session", reply)
        # The topic's own phrase still gets the topic's answer (who changed the vmk, a count).
        reply = run(service(FakeClient(resources=res, lines=lines)).query(
            "ks-vcs9-mgmt 최근 2시간 로그에서 'Update virtual NIC' 가 들어간 줄 찾아줘"))["reply"]
        self.assertIn("주제 네트워크 구성 변경", reply)

    def test_needs_both_the_quotes_and_a_find_word(self):
        from logs_mcp.service import searched_phrases
        self.assertEqual(searched_phrases('"is full" 들어간 로그 찾아줘'), ("is full",))
        self.assertEqual(searched_phrases("'a' 'bb' 로그 검색"), ("bb",))          # one-letter quote: no phrase
        self.assertEqual(searched_phrases('"is full" 로그 분석해줘'), ())             # analysis, not a find
        self.assertEqual(searched_phrases("is full 들어간 로그 찾아줘"), ())          # no quotes
        self.assertEqual(searched_phrases("esx08's 로그 찾아줘"), ())                 # an apostrophe


class TestPlainLogViewIsPaged(unittest.TestCase):
    """Admin, 159 lab 2026-10-21: "sc-nfs01 최근 10분 로그" said "88줄 중 오류 후보 0줄" and showed none.
    A plain view shows the lines, 10 at a time, newest first, to "마지막 줄입니다"."""

    def _client(self, n=23):
        return FakeClient(lines=[line("sc-nfs01", f"sc-nfs: status line {i:02d}", i + 1) for i in range(n)])

    def test_pages_of_ten_to_the_last_line(self):
        svc = service(self._client())
        first = run(svc.query("sc-nfs01 최근 1시간 로그"))
        self.assertIn("전체 23줄 중 1~10번째 줄(최신 순", first["reply"])
        self.assertIn("status line 00", first["reply"])                 # newest first
        self.assertEqual(first["next"], ["다음 10줄 보여줘"])
        second = run(svc.query("다음 10줄 보여줘"))
        self.assertIn("11~20번째 줄", second["reply"])
        self.assertIn("status line 10", second["reply"])
        third = run(svc.query("다음 10줄"))
        self.assertIn("21~23번째 줄", third["reply"])
        self.assertIn("23줄 중 마지막 줄입니다", third["reply"])
        self.assertNotIn("next", third)
        self.assertIn("이미 마지막 줄까지", run(svc.query("다음 10줄 보여줘"))["reply"])

    def test_a_row_is_program_and_message_not_the_syslog_header(self):
        # 159: each row repeated "2026-10-21T12:01:21+09:00 sc-nfs01 python3 907 - -" before the message.
        from logs_mcp.service import browse_text
        raw = '2026-10-21T12:01:21.007799+09:00 sc-nfs01 python3 907 - - 192.168.201.222 "GET / HTTP/1.1" 200 -'
        self.assertEqual(browse_text("sc-nfs01", raw), 'python3: 192.168.201.222 "GET / HTTP/1.1" 200 -')
        self.assertEqual(browse_text("esx10.rainbow.lab", '2026-10-20T02:58:24.821Z esx10.rainbow.lab Fdm 2131620 - '
                                     '[Originator@4413 sub="Policy"] Guest heartbeat is lost'), "Fdm: Guest heartbeat is lost")
        self.assertEqual(browse_text("ks-ops", "free text line"), "free text line")    # no header: as it is
        self.assertEqual(browse_text("sc-nfs01", "2026-10-21T12:00:00Z other-host app 1 - - x"),
                         "other-host app 1 - - x")                                    # a relayed line keeps its sender

    def test_the_agent_continues_with_the_name_on(self):
        # Open WebUI, 159: the model sent "다음 10줄 보여줘" with the object on it and got a new
        # first page over the default 24 hours.
        for kwargs, q in (({"name": "sc-nfs01"}, "다음 10줄 보여줘"), ({}, "sc-nfs01 다음 10줄 보여줘"),
                          ({}, "sc-nfs01 로그 다음 10줄"), ({"name": "sc-nfs01.rainbow.lab"}, "나머지 보여줘")):
            with self.subTest(q=q, **kwargs):
                svc = service(self._client())
                run(svc.query("sc-nfs01 최근 1시간 로그"))
                self.assertIn("11~20번째 줄", run(svc.query(q, **kwargs))["reply"])
        svc = service(self._client())
        run(svc.query("sc-nfs01 최근 1시간 로그"))
        self.assertNotIn("11~20번째 줄", run(svc.query("다음 10줄 보여줘", name="esx08"))["reply"])  # another object

    def test_an_error_question_keeps_the_summary_and_ends_the_paging(self):
        svc = service(self._client())
        run(svc.query("sc-nfs01 최근 1시간 로그"))
        err = run(svc.query("sc-nfs01 최근 1시간 로그에 오류 있어?"))
        self.assertIn("오류 후보", err["reply"])
        self.assertNotIn("번째 줄", err["reply"])
        self.assertIn("이어 볼 로그 목록이 없습니다", run(svc.query("다음 10줄 보여줘"))["reply"])

    def test_view_words_and_not_view_words(self):
        from logs_mcp.service import wants_browse, asks_next_page
        for q in ("최근 10분 로그", "sc-nfs01 로그 보여줘", "esx08 최근 1시간 로그 줘"):
            self.assertTrue(wants_browse(q), q)
        for q in ("esx08 로그에 오류 있어?", "최근 1시간 에러 로그", "로그 수집 안 되는 호스트", "esx08 장애 원인 로그 분석"):
            self.assertFalse(wants_browse(q), q)
        for q in ("다음 10줄 보여줘", "나머지 보여줘", "다음", "이어서 보여줘", "more"):
            self.assertTrue(asks_next_page(q), q)
        self.assertFalse(asks_next_page("다음 주 로그 보여줘"))

    def test_the_page_fits_the_cap(self):
        long = FakeClient(lines=[line("esx08", "vmkernel: " + "x" * 600 + f" {i}", i + 1) for i in range(15)])
        svc = service(long)
        out = run(svc.query("esx08 최근 1시간 로그"))
        self.assertLessEqual(wire_len(out), svc.config.max_response_chars)


class TestShowcaseF3SsoLogin(unittest.TestCase):
    """Showcase F3 rehearsal on 159 (2026-10-22): vCenter 9's SSO failure line sat in the
    unclassified table with its IP masked ("Failed login sc-demo from #.#.#.# ...")."""
    H = "ks-vcs9-mgmt.rainbow.lab"
    FAIL = "vcenter-server: Failed login sc-demo from 10.50.89.231 at 10/22/26 6:16:02 GMT in SSO"
    # Not seen on the lab yet: the identity service's exception and the client's message.
    LOCK = ("vmware-stsd: com.vmware.identity.idm.UserAccountLockedException: User account locked: "
            "{Name: sc-demo, Domain: vsphere.local}")
    Q = "최근 10분 vCenter 에서 로그인 실패한 기록 찾아줘"
    # The service reads the real clock, so a "지난 10분" window that straddles 00:00 KST prints the
    # date twice ("11-03 23:57~11-04 00:00", span()): the regex below missed it and, at cap=1000, the
    # longer lines left room for 0 breakdown rows instead of 1. CI failed for 6 minutes a day, 15:00~15:06
    # UTC (2026-11-04: install-smoke 3.14 on #280, 00:0x KST). Both tests now run at a fixed 12:00 KST.
    CLOCK = int(dt.datetime(2026, 11, 4, 12, 0, tzinfo=timewin.KST).timestamp() * 1000)

    def setUp(self):
        for target in (timewin, service_module):
            p = mock.patch.object(target, "now_ms", lambda: self.CLOCK)
            p.start()
            self.addCleanup(p.stop)

    def line(self, host, text, minutes_ago):
        return line(host, text, minutes_ago, now=self.CLOCK)

    def test_the_lab_line_is_the_sso_pattern_with_user_and_source(self):
        idx = PatternIndex.load([])
        p = idx.classify(self.FAIL)
        self.assertEqual((p.id, p.component, p.severity), ("vc.sso_login_failed", "vCenter SSO", "warning"))
        self.assertEqual(p.fields(self.FAIL), ("sc-demo", "10.50.89.231"))
        self.assertIn("KB 326186", p.check)
        self.assertIn("출발지 IP", p.check)
        self.assertEqual(p.kb, ("kb-326186",))
        lock = idx.classify(self.LOCK)
        self.assertEqual((lock.id, lock.severity), ("vc.sso_locked", "error"))
        self.assertEqual(idx.classify("vcenter-server: User account is locked. Please contact your "
                                      "administrator.").id, "vc.sso_locked")

    def test_failed_login_without_sso_context_is_not_vcenter_sso(self):
        idx = PatternIndex.load([])
        for text in ("sshd[123]: Failed login root from 10.0.0.9", "vmkernel: Failed to lock file: account locked",
                     "vcenter-server: SSO account unlocked for sc-demo"):
            with self.subTest(text=text):
                p = idx.classify(text)
                self.assertFalse(p and p.id.startswith("vc.sso"))

    def test_answer_names_the_pattern_and_counts_by_user_and_source(self):
        # NOW is frozen at import but the service reads the real clock, so a line placed 9 minutes
        # into the "지난 10분" window ages out once the suite takes a minute to reach this test --
        # the table said 13 instead of 14 and CI failed at random (reproduced with a 75s sleep,
        # 2026-11-04). The fixture now sits well inside the window: 5 minutes of slack, not 1.
        lines = [self.line(self.H, self.FAIL.replace("6:16:02", f"6:{i:02d}:02"), 5 - i * 0.25) for i in range(13)]
        lines.append(self.line(self.H, "vcenter-server: Failed login administrator@vsphere.local from 10.50.89.5 "
                                  "at 10/22/26 6:16:02 GMT in SSO", 2))
        lines.append(self.line(self.H, self.LOCK, 1.5))
        out = run(service(FakeClient(lines=lines)).query(self.Q))
        reply = out["reply"]
        # For the gateway: the KB a fix follow-up goes to, once (both patterns pin KB 326186).
        self.assertEqual([(k["kb"], k["tool"]) for k in out["kb_followup"]], [("326186", "vcenter_query")])
        self.assertIn("잠금 해제", out["kb_followup"][0]["words"])
        self.assertIn("주제 로그인 실패", reply.splitlines()[0])
        self.assertIn("| vCenter SSO 로그인 실패 | vCenter SSO | WARNING | 14 |", reply)
        self.assertIn("| vCenter SSO 계정 잠김 | vCenter SSO | ERROR | 1 |", reply)
        self.assertIn("Failed login sc-demo from 10.50.89.231", reply)          # sample unmasked
        self.assertRegex(reply, r"- sc-demo · 10\.50\.89\.231 · 13건 · \d\d-\d\d \d\d:\d\d~\d\d:\d\d")
        self.assertIn("- administrator@vsphere.local · 10.50.89.5 · 1건", reply)
        self.assertIn("KB 326186", reply)
        from logs_mcp.service import UNCLASSIFIED_TITLE
        self.assertNotIn(UNCLASSIFIED_TITLE.split(":")[0], reply)

    def test_breakdown_is_capped_and_fits(self):
        lines = [self.line(self.H, f"vcenter-server: Failed login u{i} from 10.0.0.{i} at 10/22/26 6:16:02 GMT in SSO",
                           1 + i * 0.3) for i in range(9)]
        for cap in (2800, 1000):
            with self.subTest(cap=cap):
                svc = service(FakeClient(lines=lines), cap=cap)
                out = run(svc.query(self.Q))
                # Measured with kb_followup on: the cap is what leaves the product, and the gateway
                # takes the field off only after (QA M4 on the rehearsal branch). At 1,000 it is
                # number-only or left out, whatever fits.
                if cap >= 2000:
                    self.assertEqual(out["kb_followup"][0]["kb"], "326186")
                self.assertLessEqual(wire_len(out), cap)
                import re
                shown = len(re.findall(r"\n  - u\d · 10\.0\.0\.\d", out["reply"]))
                self.assertEqual(shown, 5 if cap >= 2000 else 1)
                self.assertIn(f"(외 {9 - shown}개 조합 {9 - shown}건)", out["reply"])


class TestShowcaseF1DatastoreFull(unittest.TestCase):
    """Showcase F1 rehearsal on 159 (2026-10-23): "sc-nfs01 최근 10분 로그에 오류 있어?" found
    esxi.datastore_full but offered no next question, so nothing led to KB 318352."""
    LINE = ("sc-nfs01 sc-nfs: NFS datastore export /export/sc-ds is full: used 99% (7.9G of 8.0G) "
            "free 256 MB -- clients get No space left on device")
    SHOW = "There is no more space for virtual disk 오류 해결 방법"

    def test_pattern_pins_kb_318352_with_datastore_bound_words(self):
        p = PatternIndex.load([]).classify(self.LINE)
        self.assertEqual(p.id, "esxi.datastore_full")
        self.assertEqual(p.kb, ("kb-318352",))
        self.assertEqual(p.next[0], self.SHOW)
        # NFS or VMFS alone is never the shortage: mount / grow questions are other KBs.
        self.assertFalse(any(w.lower() in ("nfs", "vmfs", "데이터스토어", "datastore") for w in p.asked_as))

    def test_answer_offers_the_show_question_first_and_names_the_kb(self):
        lines = [line("sc-nfs01", self.LINE, 1 + i) for i in range(3)]
        for cap in (2800, 1000):
            with self.subTest(cap=cap):
                svc = service(FakeClient(lines=lines), cap=cap)
                out = run(svc.query("sc-nfs01 최근 10분 로그에 오류 있어?", name="sc-nfs01"))
                self.assertIn("데이터스토어 공간 부족", out["reply"])
                self.assertEqual(out["next"][0], self.SHOW)
                self.assertLessEqual(wire_len(out), cap)
                if cap >= 2000:
                    self.assertEqual([(k["kb"], k["tool"]) for k in out["kb_followup"]],
                                     [("318352", "vcenter_query")])


class TestRehearsalQaLogs(unittest.TestCase):
    """QA on qa/showcase-rehearsal (10-22): the F3 pattern, the cap and the window count."""
    H = TestShowcaseF3SsoLogin.H
    ESXI_LOCK = ("Remote access for ESXi local user account 'root' has been locked for 900 seconds after "
                 "5 failed login attempts.")

    def test_an_esxi_local_lockout_relayed_by_vcenter_is_not_an_sso_failure(self):
        # M1: vCenter relays the host's lockout with "vcenter-server:" in front; its "failed login
        # attempts" matched the SSO pattern's catch-all regex.
        idx = PatternIndex.load([])
        for text in ("vcenter-server: " + self.ESXI_LOCK, "hostd[2099]: " + self.ESXI_LOCK,
                     "vcenter-server: something after 3 failed login attempts in SSO"):
            with self.subTest(text=text):
                p = idx.classify(text)
                self.assertFalse(p and p.id == "vc.sso_login_failed")
        self.assertEqual(idx.classify(TestShowcaseF3SsoLogin.FAIL).id, "vc.sso_login_failed")
        self.assertEqual(idx.classify("vcenter-server: Failed login for sc-demo in SSO").id, "vc.sso_login_failed")

    @mock.patch(f"{__name__}.NOW", FIXED_NOW)
    def test_lines_without_user_or_source_are_counted_under_the_breakdown(self):
        # M1: the breakdown summed to less than the count and said nothing about the rest.
        # The clock is set to the daytime: just after midnight "지난 10분" is written with both days ("12-27 23:54 ~
        # 12-28 00:04"), and under the cap of 1,000 the words looked for here gave way to it (CI, 12-28 00:04).
        fail = TestShowcaseF3SsoLogin.FAIL
        lines = [line(self.H, fail, 5 - i * 0.5, FIXED_NOW) for i in range(3)]
        lines += [line(self.H, "vcenter-server: Failed login for sc-demo in SSO", 1 + i * 0.1, FIXED_NOW) for i in range(2)]
        for cap in (2800, 1000):
            with self.subTest(cap=cap):
                out = run(service(FakeClient(lines=lines), cap=cap).query(TestShowcaseF3SsoLogin.Q))
                self.assertIn("| vCenter SSO 로그인 실패 | vCenter SSO | WARNING | 5 |", out["reply"])
                self.assertIn("(user/source 없는 줄 2건)", out["reply"])
                self.assertLessEqual(wire_len(out), cap)
        whole = run(service(FakeClient(lines=lines[:3])).query(TestShowcaseF3SsoLogin.Q))["reply"]
        self.assertNotIn("없는 줄", whole)

    def test_the_audit_retry_still_counts_the_window(self):
        # The retry without the timeout words returned before window_total was read: a topic then
        # said "그 말이 든 줄 N줄" with no "이 기간 로그 M줄 중" (QA on 6b1f791).
        from logs_mcp.service import LogRead
        svc = service(FakeClient(lines=[]))
        tried = []

        async def candidates(start, end, hosts, total, skip_words=(), terms=(), any_level=False):
            tried.append(tuple(skip_words))
            dropped = svc.config.fetch_limit if not skip_words else 1
            return LogRead(total=0, lines=[], capped=True, audit_dropped=dropped)

        async def window_total(start, end, hosts, prefixed):
            return 77
        svc._candidates, svc._window_total = candidates, window_total
        got = run(svc._lines(NOW - 60 * MIN, NOW, ["esx08.rainbow.lab"], terms=("vmk",)))
        self.assertEqual(len(tried), 2)
        self.assertTrue(got.narrowed)
        self.assertEqual((got.searched, got.window_total), (("vmk",), 77))
        plain = run(svc._lines(NOW - 60 * MIN, NOW, ["esx08.rainbow.lab"]))
        self.assertIsNone(plain.window_total)

    def test_the_zero_line_coverage_sentences(self):
        # R8: fixed before the total==0 branches became one.
        from logs_mcp.service import LogRead
        svc = service()
        fields = "호스트·시간 필드 이름 hostname/timestamp)"
        cases = (
            (dict(searched=("vmk",), window_total=None),
             "그 말이 든 줄 0줄 (= 이 기간 그 주제의 로그 없음, 0 lines contain it; 다른 로그의 수집과는 별개)"),
            (dict(searched=("vmk",), window_total=0),
             "이 기간 로그 0줄 중 그 말이 든 줄 0줄 (받은 로그 0줄 = 판단할 로그 없음, no logs received; "
             "확인: 로그 전달(syslog) 대상, " + fields),
            (dict(searched=("vmk",), window_total=40),
             "이 기간 로그 40줄 중 그 말이 든 줄 0줄 (= 이 기간 그 주제의 로그 없음, 0 lines contain it; 다른 로그는 들어옴)"),
            (dict(), "전체 0줄 중 오류 후보 0줄 (받은 로그 0줄 = 판단할 로그 없음, no logs received; "
                     "확인: 로그 전달(syslog) 대상, " + fields),
        )
        for kw, want in cases:
            with self.subTest(kw=kw):
                self.assertEqual(svc._coverage(LogRead(total=0, lines=[], capped=False, **kw)), want)


class TestATopicSaysTheWindowApart(unittest.TestCase):
    """159 rehearsal F5 Q4 (10-22): a topic with 0 hits said "전체 0줄 중 해당 기록 0줄" while
    ks-vcs9-mgmt had sent 2,663 lines that hour -- `total` was the topic's count, not the host's."""

    RES = RESOURCES + [R("vc9", "ks-vcs9-mgmt", "VirtualMachine")]

    def _lines(self):
        return [line("ks-vcs9-mgmt.rainbow.lab", f"vpxd: info session {i} renewed", i + 1) for i in range(40)]

    def test_zero_topic_lines_next_to_the_hosts_own_count(self):
        reply = run(service(FakeClient(resources=self.RES, lines=self._lines())).query("ks-vcs9-mgmt 최근 2시간 vmk 변경 로그 보여줘"))["reply"]
        head = reply.splitlines()[0]
        self.assertIn("이 기간 로그 40줄 중 그 말이 든 줄 0줄", head)
        self.assertIn("다른 로그는 들어옴", head)
        self.assertNotIn("전체 0줄", head)
        self.assertNotIn("no logs received", head)

    def test_a_host_that_sent_nothing_still_says_no_logs_received(self):
        reply = run(service(FakeClient(resources=self.RES, lines=[])).query("ks-vcs9-mgmt 최근 2시간 vmk 변경 로그 보여줘"))["reply"]
        self.assertIn("이 기간 로그 0줄 중 그 말이 든 줄 0줄", reply.splitlines()[0])
        self.assertIn("no logs received", reply.splitlines()[0])

    def test_a_failed_count_drops_the_number_not_the_answer(self):
        class Half(FakeClient):
            async def search(self, body):
                # The window count is the search without the topic's phrases (it carries a sample
                # since #533 P-2, so it is no longer told apart by size 0).
                if "Update virtual NIC" not in json.dumps(body):
                    raise LogsError("timeout", "count")
                return await super().search(body)
        head = run(service(Half(resources=self.RES, lines=self._lines())).query("ks-vcs9-mgmt 최근 2시간 vmk 변경 로그 보여줘"))["reply"].splitlines()[0]
        self.assertIn("그 말이 든 줄 0줄", head)
        self.assertNotIn("이 기간 로그", head)
        self.assertNotIn("전체 0줄", head)


class TestQa66Followups(_FixedClock):
    """Independent QA of PR #66 (10-24), existing behaviour E1/E2/E5e, reproduced offline."""

    def _store(self):
        sso = TestShowcaseF3SsoLogin
        lines = _shift_lines([line(sso.H, sso.FAIL.replace("6:16:02", f"6:{i:02d}:02"), 9 - i * 0.5)
                              for i in range(13)])
        lines += _shift_lines([line(sso.H, "vcenter-server: Failed login administrator@vsphere.local from "
                                           "10.50.89.5 at 10/22/26 6:16:02 GMT in SSO", 3), line(sso.H, sso.LOCK, 2)])
        return lines

    def test_a_bare_fix_question_says_what_to_ask_instead_of_reading_every_host(self):
        # E1: "해결 방법" after a plain log view (no KB to follow up on) answered with the 24-hour error
        # analysis of every host. Nothing in the sentence says what to fix: say what to ask, read nothing.
        for q in ("해결 방법", "해결방법 알려줘", "조치 방법은?", "어떻게 해결해?", "how to fix it", "해결책"):
            for call in ("query", "incident"):
                with self.subTest(q=q, call=call):
                    svc = service(FakeClient(lines=_shift_lines(LINES), alerts=_shift_alerts(ALERTS)), cap=1000)
                    out = run(getattr(svc, call)(q))
                    self.assertTrue(out["ok"])
                    self.assertIn("오류 문구나 증상", out["reply"])
                    # Said to the person, no tool name: one would invite a second call (QA on #73, N4).
                    self.assertNotIn("_query", out["reply"])
                    self.assertIn("문서", out["reply"])
                    self.assertNotIn("전체 호스트", out["reply"])
                    self.assertEqual(svc.client.bodies, [])          # nothing read
                    self.assertLessEqual(wire_len(out), 1000)
        # A fix question that names its subject still reads the logs.
        svc = service(FakeClient(lines=_shift_lines(LINES)))
        self.assertNotIn("오류 문구나 증상", run(svc.query("esx08 vmotion 실패 해결 방법"))["reply"])

    def test_every_answer_fits_the_4k_cap_and_counts_what_it_left_out(self):
        # E2: at 1,000 every section at one row was still over (incident 1,419, F3 Q1 1,102) -- the
        # sections then give up their last row too, highest slot first, and the answer says so.
        cases = [("query", "최근 10분 vCenter 에서 로그인 실패한 기록 찾아줘", "", self._store()),
                 ("query", "지난 1시간 로그 오류", "", _shift_lines(LINES)),
                 ("query", "지난 1시간 esx08 로그에 오류 있어?", "", _shift_lines(LINES)),
                 ("incident", "오늘 esx08 장애 원인이 뭐야?", "esx08", _shift_lines(LINES)),
                 ("incident", "esx08 알림 원인 로그 분석", "esx08.rainbow.lab", _shift_lines(LINES))]
        for call, q, name, lines in cases:
            with self.subTest(q=q):
                svc = service(FakeClient(lines=lines, alerts=_shift_alerts(ALERTS)), cap=1000)
                out = run(getattr(svc, call)(q, name=name))
                self.assertLessEqual(wire_len(out), 1000)
        # F3 Q1: two known patterns, one row at this cap -- the count of the rest is said.
        out = run(service(FakeClient(lines=self._store()), cap=1000).query(TestShowcaseF3SsoLogin.Q))
        self.assertIn("알려진 패턴 2종", out["reply"])
        self.assertIn("(패턴 1/2종 표시)", out["reply"])
        # The KB the gateway's follow-up needs is kept (number and tool) -- the cut costs rows, not it.
        self.assertEqual([k["kb"] for k in out["kb_followup"]], ["326186"])
        # At 2,800 (the 16k show profile) nothing is cut or counted.
        whole = run(service(FakeClient(lines=self._store()), cap=2800).query(TestShowcaseF3SsoLogin.Q))["reply"]
        self.assertIn("| vCenter SSO 로그인 실패 | vCenter SSO | WARNING | 14 |", whole)
        self.assertNotIn("표시", whole)
        self.assertNotIn("줄임", whole)

    def test_a_plain_view_fits_the_4k_cap_with_its_next_question(self):
        # QA on #73 (N6): the plain view counted its rows without the "next" it added after them --
        # "esx08 로그 어때?" 1,031, "vCenter 로그 보여줘" 1,025 at the 4k profile's 1,000.
        lines = _shift_lines([line("esx08.rainbow.lab", f"hostd[2105]: info worker {i} " + "x" * 150, 1 + i)
                              for i in range(21)])
        for q in ("esx08 로그 어때?", "esx08 로그 번들 보여줘", "esx08 로그 지난 30분"):
            with self.subTest(q=q):
                svc = service(FakeClient(lines=lines), cap=1000)
                out = run(svc.query(q))
                self.assertEqual(out["used"]["query"], "browse")
                self.assertLessEqual(wire_len(out), 1000)
                self.assertEqual(out["next"], ["다음 10줄 보여줘"])
                self.assertRegex(out["reply"], r"전체 21줄 중 1~\d번째 줄")
                nxt = run(svc.query("다음 10줄 보여줘"))
                self.assertLessEqual(wire_len(nxt), 1000)

    def test_a_cause_after_a_change_keeps_the_failure_and_the_change_at_4k(self):
        # QA on #73 (N6): at 1,000 "esx08 vmk MTU 변경 후 vMotion 실패 원인" kept only the alert window's
        # GPU pattern -- no vMotion failure, no change row. A cause question about a change and a
        # failure keeps those two first; the rest gives up its rows before them.
        t = TestLab20261019(methodName="test_small_things")
        fail = TestLab20261019.FAIL
        lines = _shift_lines(LINES + [line("esx08.rainbow.lab", fail, 10), line("esx08.rainbow.lab", fail, 8)]
                             + t._real(15))
        for cap in (1000, 2800):
            with self.subTest(cap=cap):
                out = run(service(FakeClient(lines=lines, alerts=_shift_alerts(ALERTS)), cap=cap)
                          .incident(TestLab20261019.CAUSE, name="esx08"))
                reply = out["reply"]
                self.assertLessEqual(wire_len(out), cap)
                topic = reply[reply.index("주제 vMotion"):reply.index("최근 네트워크 구성 변경")]
                self.assertIn("vMotion migration", topic)
                self.assertIn("UpdateVirtualNic", reply[reply.index("최근 네트워크 구성 변경"):])



class TestSampleCutAt159Chat20261026(_FixedClock):
    """159 Open WebUI (10-26, A4): a sample line cut at 170 characters ended in the middle of the switch
    name -- `... Distributed Switch ks-mgmt-c` (ks-mgmt-cl01-vds01) -- and the model told the operator
    about a switch "ks-mgmt-c". The same answer's First~Last read "10-25 14:40 ~ 09:00": the last
    time was on the next day but printed without its date, so it looked earlier than the first."""
    H = "ks-vcs9-mgmt.rainbow.lab"
    # 65-character relay header + the event: the 170-character cut fell inside "ks-mgmt-cl01-vds01".
    DV = ("2026-10-25T05:40:12.34Z ks-vcs9-mgmt.rainbow.lab vcenter-server: The dvPort "
          "a3a0ea7f-d16d-4b65-b184-bf7a6503b309 link was down in the vSphere Distributed Switch {vds} in ks-mgmt-dc01")

    def _reply(self, minutes, q="ks-vcs9-mgmt 로그에 오류 있어?", cap=2800):
        lines = _shift_lines([line(self.H, self.DV.format(vds="ks-mgmt-cl01-vds01"), m) for m in minutes])
        out = run(service(FakeClient(lines=lines), cap=cap).query(q))
        self.assertLessEqual(wire_len(out), cap)
        return out["reply"]

    def test_a_cut_sample_ends_at_a_word_and_says_it_was_cut(self):
        from logs_mcp.service import SAMPLE_CHARS
        reply = self._reply([60, 30])
        sample = re.search(r"분산 스위치 포트 링크 다운: `([^`]*)`", reply).group(1)
        self.assertNotIn("ks-mgmt-c`", reply)
        self.assertTrue(sample.endswith("Distributed Switch …"), sample)
        self.assertLessEqual(len(sample), SAMPLE_CHARS)
        # Every word shown is a whole word of the line.
        words = self.DV.format(vds="ks-mgmt-cl01-vds01").split()
        self.assertEqual(sample[:-2].split(), words[:len(sample[:-2].split())])

    def test_a_line_that_fits_is_shown_whole_without_a_mark(self):
        from logs_mcp.service import clip
        short = "vcenter-server: The dvPort 12 link was down in the vSphere Distributed Switch ks-mgmt-cl01-vds02"
        self.assertEqual(clip(short, 170), short)
        self.assertEqual(clip("x" * 170, 170), "x" * 170)

    def test_clip_rules(self):
        from logs_mcp.service import clip
        text = "alpha beta gamma-delta-epsilon"
        for n in range(3, len(text)):
            with self.subTest(n=n):
                got = clip(text, n)
                self.assertLessEqual(len(got), n)
                self.assertTrue(got.endswith("…"))
        self.assertEqual(clip(text, 25), "alpha beta …")
        self.assertEqual(clip(text, 12), "alpha beta …")
        self.assertEqual(clip(text, 11), "alpha …")
        # One long token (a path, a UUID run): cut where it must be, still marked as cut.
        self.assertEqual(clip("/vmfs/volumes/" + "a" * 40, 20), "/vmfs/volumes/aaaaa…")
        self.assertEqual(clip("", 10), "")

    def test_first_and_last_on_different_days_both_carry_the_date(self):
        # FIXED_NOW is 10-15 10:00 KST: 19 hours ago is 10-14 15:00, an hour ago 10-15 09:00.
        reply = self._reply([19 * 60, 60])
        self.assertIn("| 10-14 15:00 ~ 10-15 09:00 |", reply)
        # Same day: as before, the date once.
        reply = self._reply([3 * 60, 60])
        self.assertIn("| 10-15 07:00 ~ 09:00 |", reply)

    def test_breakdown_span_across_days_carries_both_dates(self):
        sso = TestShowcaseF3SsoLogin
        lines = _shift_lines([line(self.H, sso.FAIL, 19 * 60), line(self.H, sso.FAIL, 60)])
        reply = run(service(FakeClient(lines=lines)).query(sso.Q.replace("최근 10분", "지난 24시간")))["reply"]
        self.assertIn("· 2건 · 10-14 15:00~10-15 09:00", reply)
        self.assertIn("| 10-14 15:00 ~ 10-15 09:00 |", reply)

    def test_browse_and_recent_lines_cut_at_a_word(self):
        long = self.DV.format(vds="ks-mgmt-cl01-vds01")
        lines = _shift_lines([line(self.H, long, 1 + i) for i in range(3)])
        svc = service(FakeClient(lines=lines))
        out = run(svc.query("ks-vcs9-mgmt 로그 지난 30분"))
        self.assertEqual(out["used"]["query"], "browse")
        self.assertNotIn("ks-mgmt-c`", out["reply"])
        self.assertIn("…`", out["reply"])
        # A page of one line still too wide for the cap is cut at a word too, inside the cap.
        out = run(service(FakeClient(lines=lines), cap=500).query("ks-vcs9-mgmt 로그 지난 30분"))
        self.assertLessEqual(wire_len(out), 500)
        self.assertIn("전체 3줄 중 1~1번째 줄", out["reply"])
        self.assertIn("link was down in the …`", out["reply"])
        from logs_mcp.service import LogsService as S
        rows = S._recent([(FIXED_NOW, self.H, long)])
        self.assertEqual(rows, ["- `" + long[:long.rindex(" ", 0, 169)] + " …`"])


class TestTopicWindowCountsOnlyTheAskedHost(unittest.TestCase):
    """#533 P-2 (#657 L-01): "esx1 vMotion 로그" counted esx10's lines as the window's other lines
    and said "다른 로그는 들어옴" while esx1 sent nothing -- the stopped host was hidden. The window
    count went out with no sample, so _host_total could not tell esx1 from esx10."""

    NOISE = ([line("esx10.rainbow.lab", f"vmkernel: vMotion migration info {i}", 5 + i) for i in range(30)]
             + [line("esx10.rainbow.lab", f"hostd: routine {i}", 3 + i) for i in range(30)])

    def head(self, client, cap=None):
        svc = service(client)
        if cap:
            svc.config.fetch_limit = cap
        return run(svc.query("esx1 vMotion 로그"))["reply"].splitlines()[0]

    def test_a_silent_host_is_not_covered_by_a_longer_names_lines(self):
        for client in (FakeClient, KeywordClient):
            with self.subTest(store=client.__name__):
                head = self.head(client(lines=self.NOISE))
                self.assertIn("이 기간 로그 0줄", head)
                self.assertIn("받은 로그 0줄", head)
                self.assertNotIn("다른 로그는 들어옴", head)
                self.assertNotIn("60줄", head)

    def test_a_third_host_the_sample_never_showed_is_not_the_asked_hosts(self):
        # #660 review R660-1: esx10's old lines fill the sample, esx11 sends 5 newer ones, esx1 sends nothing.
        old = [line("esx10.rainbow.lab", f"hostd: routine {i}", 300 + i * 0.1) for i in range(1100)]
        new = [line("esx11.rainbow.lab", f"vmkernel: vMotion migration info {i}", 1 + i) for i in range(5)]
        for client in (FakeClient, KeywordClient):
            with self.subTest(store=client.__name__):
                head = self.head(client(lines=old + new))
                self.assertIn("이 기간 로그 0줄 중 그 말이 든 줄 0줄", head)
                self.assertNotIn("다른 로그는 들어옴", head)

    def test_an_fqdn_stored_host_past_the_sample_is_still_counted(self):
        # The keyword store holds esx1 as esx1.rainbow.lab and the sample shows only esx10: the FQDN prefix finds it.
        own = [line("esx1.rainbow.lab", f"hostd: routine {i}", 1 + i * 0.01) for i in range(20)]
        noise = [line("esx10.rainbow.lab", f"hostd: routine {i}", 100 + i) for i in range(1100)]
        head = self.head(KeywordClient(lines=own + noise))
        self.assertIn("이 기간 로그 20줄 중 그 말이 든 줄 0줄", head)

    def test_the_hosts_own_lines_are_counted_even_past_the_sample(self):
        # esx10's older lines fill the 50-line sample; esx1's 20 newer lines are never in it.
        own = [line("esx1.rainbow.lab", f"hostd: routine {i}", 1 + i * 0.01) for i in range(20)]
        noise = [line("esx10.rainbow.lab", f"hostd: routine {i}", 100 + i) for i in range(300)]
        for client in (FakeClient, KeywordClient):
            with self.subTest(store=client.__name__):
                head = self.head(client(lines=own + noise), cap=50)
                self.assertIn("이 기간 로그 20줄 중 그 말이 든 줄 0줄", head)
                self.assertIn("다른 로그는 들어옴", head)
class TestOomTopicFindsOomKilled(unittest.TestCase):
    """#532 QA-11 (#657 L-05): "파드 OOM 원인 로그" missed the kubelet's "Reason: OOMKilled" -- the store's
    match_phrase on "oom" is a whole token and "oomkilled" is another one."""

    def test_an_oomkilled_line_is_a_line_of_the_oom_topic(self):
        lines = [line("esx08.rainbow.lab", "kubelet: container app Last State: Terminated Reason: OOMKilled exit 137", 5)]
        for client in (FakeClient, KeywordClient):
            for q in ("파드 OOM 원인 로그", "esx08 OOM 원인 로그"):
                with self.subTest(store=client.__name__, q=q):
                    # The line that starts the log answer: with no KubernetesNode in Operations a note that every
                    # host was read comes before it for the pod sentence (#657 L-08).
                    reply = run(service(client(lines=lines)).query(q))["reply"]
                    head = next(x for x in reply.splitlines() if x.startswith("로그(Logs)"))
                    self.assertIn("그 말이 든 줄 1줄", head)


if __name__ == "__main__":
    unittest.main()


class AggregationProbeClient:
    """Takes histogram and multi_terms, refuses a field it does not know, answers a field with a count and a max."""

    def __init__(self):
        self.bodies = []

    async def search(self, body):
        self.bodies.append(body)
        aggs = body["aggregations"]
        name, spec = next(iter(aggs.items()))
        kind, args = next(iter(spec.items()))
        if kind == "date_histogram":
            return {"aggregations": {"buckets": [{"key": [1], "doc_count": 4}], "total": 24}}
        if args.get("field") == "NoSuchField" or (args.get("terms") or [{}])[0].get("field") == "NoSuchField":
            raise LogsError("search", "HTTP 400 unknown field")
        if kind == "value_count":
            return {"aggregations": {"buckets": [], "total": 0}}
        return {"events": {"total": 0}}


class TestAggregationProbe(unittest.TestCase):
    """brcm-setup logs-probe: whether the store aggregates (a field-level count needs it)."""

    def _run(self, fields=""):
        import contextlib
        import io
        from unittest import mock
        from logs_mcp import probe
        cfg = Config(ops_host="ops", ops_user="u", ops_password="p")
        client, buf = AggregationProbeClient(), io.StringIO()
        with mock.patch("time.time", lambda: FIXED_NOW / 1000), mock.patch.dict(os.environ, {"LOGS_PROBE_FIELDS": fields}), \
                contextlib.redirect_stdout(buf):
            run(probe._aggregations(client, cfg))
        return client, buf.getvalue()

    def test_histogram_and_host_terms_are_sent_read_only_one_aggregation_a_request(self):
        client, out = self._run()
        self.assertEqual(len(client.bodies), 2)
        for body in client.bodies:
            self.assertEqual(body["size"], 0)
            self.assertEqual(len(body["aggregations"]), 1)
        self.assertEqual(client.bodies[0]["aggregations"]["per_hour"]["date_histogram"],
                         {"field": "timestamp", "fixed_interval": "1h"})
        self.assertEqual(client.bodies[1]["aggregations"]["by_host"]["multi_terms"]["terms"], [{"field": "hostname"}])
        self.assertIn("date_histogram 1h, last 24h:", out)
        self.assertIn("answered without 'aggregations' (response keys: events)", out)       # multi_terms here
        self.assertIn("brcm-setup logs-probe --field ServerTime", out)                       # how to try a field

    def test_a_named_field_is_tried_three_ways_and_a_refusal_is_printed(self):
        client, out = self._run("ServerTime,NoSuchField")
        kinds = [next(iter(next(iter(b["aggregations"].values())))) for b in client.bodies]
        self.assertEqual(kinds, ["date_histogram", "multi_terms"] + ["value_count", "max", "multi_terms"] * 2)
        self.assertIn("field 'ServerTime': value_count:", out)
        self.assertIn("field 'NoSuchField': max: refused -- search HTTP 400 unknown field", out)
        self.assertNotIn("brcm-setup logs-probe --field", out)
