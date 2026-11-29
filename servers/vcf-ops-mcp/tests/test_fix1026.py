"""159 Open WebUI 2026-10-26 (admin fix for developer B's server, B notified): A3 and A5.

A3: "vCenter `ks-vcs9-mgmt.rainbow.lab`이 YELLOW 상태인 이유" came back as
    {"status":200,"ok":true,"data":{}} from /deployment/node/status and the model wrote a story on top of it.
    Another run picked a single September Notification event as the reason, while the answer just before in
    the same chat (that object's 8 ACTIVE alerts) was the right one. An object's health colour asked "why"
    is now that object's ACTIVE alerts, most severe first; an object Operations does not have is "확인하지 못함".
A5: "어떤 데이터스토어에서 용량이 부족하지?" asked of ops_query came back with a "Capacity Provisioned (GB)"
    table on 159 (no free space, no used %) and no_match offline. A current shortage is the datastore list's
    free space, which vcenter_query answers; ops_query now hands it there the way the gateway reads
    (not_available_yet + owned_by + redirect/other_tool). Rankings, trends, forecasts and alerts stay here.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_fix1026
"""
from __future__ import annotations

import asyncio
import datetime
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import ds_space, paging                  # noqa: E402
from product_mcp.config import Config                     # noqa: E402
from product_mcp.spec_index import ApiIndex               # noqa: E402
from product_mcp.tools import ToolService                 # noqa: E402

SPEC_PATH = os.path.join(os.path.dirname(__file__), "..", "specs", "vcf-ops.json")


def _ms(dd, h):
    return int(datetime.datetime(2026, 10, dd, h, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=9)))
               .timestamp() * 1000)


# id -> (name, kind). Names as 159 shows them; esx09 has a distributed switch named after it.
OBJECTS = {"vc1": ("ks-vcs9-mgmt.rainbow.lab", "VMwareAdapter Instance"),
           "h8": ("esx08.rainbow.lab", "HostSystem"), "h9": ("esx09.rainbow.lab", "HostSystem"),
           "h10": ("esx10.rainbow.lab", "HostSystem"), "v9": ("VDS-ESX09", "VmwareDistributedVirtualSwitch"),
           "c1": ("ks-mgmt-cl01", "ClusterComputeResource"), "d1": ("ks-mgmt-cl01-ds-vsan01", "Datastore")}
# (alert, level, resource, status, start). The vCenter has a cancelled alert that must not show, and its
# active ones arrive newest first so a severity order is not the API order.
ALERTS = [("vCenter Server certificate is about to expire", "WARNING", "vc1", "ACTIVE", _ms(20, 9)),
          ("vSphere HA failover resources are insufficient", "IMMEDIATE", "vc1", "ACTIVE", _ms(19, 9)),
          ("vCenter Server service health is degraded", "CRITICAL", "vc1", "ACTIVE", _ms(18, 9)),
          ("Notification event: user logged in", "INFO", "vc1", "CANCELED", _ms(16, 9) - 40 * 86400000),
          ("Host has lost redundant uplinks", "IMMEDIATE", "h8", "ACTIVE", _ms(15, 9)),
          ("Host is experiencing high CPU contention", "WARNING", "h9", "ACTIVE", _ms(15, 10)),
          ("The Distributed Switch configuration is incorrect", "WARNING", "v9", "ACTIVE", _ms(3, 23)),
          ("vSAN cluster health is red", "CRITICAL", "c1", "ACTIVE", _ms(15, 8))]


class Fake:
    """Operations with the filters the real API applies: name (partial, as /api/resources?name= does),
    resourceId, resourceKind, and activeOnly on the alert query."""

    def __init__(self, objects=None, fail_alerts=False):
        self.objects = dict(OBJECTS if objects is None else objects)
        self.fail_alerts = fail_alerts
        self.calls = []

    def _rows(self, ids):
        return [{"identifier": i, "resourceKey": {"name": self.objects[i][0], "resourceKindKey": self.objects[i][1],
                                                  "adapterKindKey": "VMWARE"}} for i in ids]

    async def send(self, prepared):
        url = str(prepared.url)
        path = url.split("?")[0]
        self.calls.append((prepared.method, path))
        if prepared.method == "POST" and path.endswith("/alerts/query"):
            if self.fail_alerts:
                return 503, {"message": "service unavailable"}, {}
            body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else (prepared.body or {})
            rows = [{"alertId": f"a{n}", "resourceId": r, "alertDefinitionName": a, "alertLevel": lv, "status": st,
                     "alertImpact": "HEALTH", "startTimeUTC": t}
                    for n, (a, lv, r, st, t) in enumerate(ALERTS)
                    if not (body.get("activeOnly") and st != "ACTIVE")]
            crit = body.get("alertCriticality")
            if crit:
                rows = [x for x in rows if x["alertLevel"] in crit]
            return 200, {"alerts": rows}, {}
        if prepared.method == "GET" and path.endswith("/resources"):
            q = prepared.query or {}

            def many(k):
                v = q.get(k)
                return [] if v is None else (v if isinstance(v, list) else [v])
            ids = list(self.objects)
            if many("resourceId"):
                ids = [i for i in ids if i in many("resourceId")]
            if many("resourceKind"):
                ids = [i for i in ids if self.objects[i][1] in many("resourceKind")]
            if many("name"):
                ids = [i for i in ids if any(n.lower() in self.objects[i][0].lower() for n in many("name"))]
            return 200, {"resourceList": self._rows(ids)}, {}
        return 200, {}, {}

    async def health(self):
        return {"reachable": True}


def service(client=None, cap=2_800):
    index = ApiIndex()
    with open(SPEC_PATH, encoding="utf-8") as fh:
        index.add_spec(json.load(fh), "vcf-ops")
    config = Config(api_host="product", api_user="u", api_password="p", max_response_chars=cap)
    return ToolService(config, index, client or Fake())


def ask(q, name="", svc=None):
    paging.clear()
    return asyncio.run((svc or service()).query(request=q, name=name))


def alert_rows(reply):
    return [ln for ln in reply.splitlines() if ln.startswith("| ") and "---" not in ln][1:]


def alert_cells(reply, column):
    """The cells of one column, by header name, so a column added later (대상(Object), 11-02) moves nothing."""
    lines = [ln for ln in reply.splitlines() if ln.startswith("| ") and "---" not in ln]
    header = [c.strip() for c in lines[0].strip("| ").split(" | ")]
    k = next(i for i, h in enumerate(header) if h.startswith(column))
    return [[c.strip() for c in ln.strip("| ").split(" | ")][k] for ln in lines[1:]]


class TestHealthColourReason(unittest.TestCase):
    """A3: an object's YELLOW/RED "why" is its ACTIVE alerts, most severe first."""

    def test_the_159_sentence_gets_the_vcenters_active_alerts_by_severity(self):
        out = ask("vCenter `ks-vcs9-mgmt.rainbow.lab`이 YELLOW 상태인 이유")
        self.assertTrue(out.get("ok"), out)
        self.assertNotIn("data", out)                         # never the empty node-status body again
        reply = out["reply"]
        self.assertIn("ks-vcs9-mgmt.rainbow.lab", reply.splitlines()[0])
        self.assertIn("진행 중(ACTIVE)", reply.splitlines()[0])
        # Tiered (admin 2026-10-26): the CRITICAL level as the table, the levels below as counts for paging.
        rows = alert_rows(reply)
        self.assertEqual(alert_cells(out["reply"], "심각도"), ["CRITICAL"], rows)
        self.assertIn("service health is degraded", rows[0])
        self.assertIn("CRITICAL 1, IMMEDIATE 1, WARNING 1", reply.splitlines()[0])
        self.assertIn("IMMEDIATE 1건, WARNING 1건은 '나머지 보여줘' 로", reply.splitlines()[0])
        # Only that object: not another host's alert, not the cancelled September event.
        self.assertNotIn("redundant uplinks", reply)
        self.assertNotIn("Notification event", reply)

    def test_other_wordings_name_the_same_object(self):
        for q, name in (("ks-vcs9-mgmt.rainbow.lab 상태가 주의(warning)인 이유", ""),
                        ("ks-vcs9-mgmt 상태가 orange 인 이유", ""),
                        ("YELLOW 상태인 이유", "ks-vcs9-mgmt.rainbow.lab"),
                        ("왜 ks-vcs9-mgmt.rainbow.lab 이 빨간색이야?", ""),
                        ("why is ks-vcs9-mgmt.rainbow.lab yellow?", "")):
            with self.subTest(q=q):
                out = ask(q, name)
                rows = alert_rows(out.get("reply", ""))
                self.assertEqual(len(rows), 1, out)
                self.assertIn("CRITICAL", rows[0])
                self.assertIn("IMMEDIATE 1건, WARNING 1건은", out["reply"])

    def test_vcenter_without_a_name_is_the_one_vcenter_operations_has(self):
        # 159: "vCenter 서버 상태가 yellow 인 이유는?" got one September Notification event as the reason.
        out = ask("vCenter 서버 상태가 yellow 인 이유는?")
        self.assertIn("ks-vcs9-mgmt.rainbow.lab", out["reply"].splitlines()[0])
        self.assertIn("CRITICAL 1, IMMEDIATE 1, WARNING 1", out["reply"])
        self.assertNotIn("Notification event", out["reply"])

    def test_a_listing_that_ignores_the_kind_filter_counts_only_vcenters(self):
        class Unfiltered(Fake):
            async def send(self, prepared):
                if prepared.method == "GET" and str(prepared.url).split("?")[0].endswith("/resources") \
                        and (prepared.query or {}).get("resourceKind"):
                    return 200, {"resourceList": self._rows(list(self.objects))}, {}
                return await super().send(prepared)
        out = ask("vCenter 서버 상태가 yellow 인 이유는?", svc=service(Unfiltered()))
        self.assertIn("CRITICAL 1, IMMEDIATE 1, WARNING 1", out["reply"], out)

    def test_two_vcenters_without_a_name_ask_which_one(self):
        objs = dict(OBJECTS, vc2=("ks-vcs9-wld.rainbow.lab", "VMwareAdapter Instance"))
        out = ask("vCenter 서버 상태가 yellow 인 이유는?", svc=service(Fake(objs)))
        self.assertEqual(out.get("error"), "no_match", out)
        self.assertIn("ks-vcs9-wld.rainbow.lab", out["suggested_reply"])
        self.assertIn("ks-vcs9-mgmt.rainbow.lab", out["suggested_reply"])

    def test_a_host_and_a_cluster(self):
        out = ask("esx09 상태가 빨간 이유")
        reply = out["reply"]
        self.assertIn("esx09", reply.splitlines()[0])
        self.assertIn("high CPU contention", reply)
        self.assertNotIn("redundant uplinks", reply)          # esx08's
        out = ask("ks-mgmt-cl01 클러스터가 노란색인 이유")
        self.assertIn("vSAN cluster health is red", out["reply"])
        self.assertNotIn("certificate", out["reply"])
        out = ask("esx08 호스트가 왜 빨간색이야?")
        self.assertIn("redundant uplinks", out["reply"])
        self.assertEqual(len(alert_rows(out["reply"])), 1)

    def test_an_object_with_no_active_alert_says_zero_for_that_object(self):
        out = ask("esx10 상태가 yellow 인 이유")
        self.assertTrue(out.get("ok"), out)
        self.assertIn("'esx10'", out["reply"])
        self.assertIn("0건", out["reply"])

    def test_an_object_operations_does_not_have_is_not_confirmed(self):
        out = ask("esx99 상태가 노란색인 이유")
        self.assertEqual(out.get("error"), "no_match", out)
        self.assertIn("esx99", out["suggested_reply"])
        self.assertIn("확인하지 못함", out["suggested_reply"])

    def test_a_failed_alert_read_is_a_failure_not_zero(self):
        out = ask("esx09 상태가 빨간 이유", svc=service(Fake(fail_alerts=True)))
        self.assertEqual(out.get("error"), "no_match", out)
        self.assertIn("알림 조회 실패", out["suggested_reply"])

    def test_no_object_and_no_answer_is_not_an_empty_ok(self):
        # Without an object name the search still lands on /deployment/node/status; its empty body must
        # not go out as ok (the model told a story over it).
        out = ask("vSAN 상태가 빨간 이유")
        self.assertFalse(out.get("ok"), out)
        self.assertEqual(out.get("error"), "no_match")
        self.assertIn("확인하지 못함", out["suggested_reply"])

    def test_neighbours_keep_their_routes(self):
        svc = service()
        for q in ("vCenter 상태 확인", "esx08 상태", "ks-mgmt-cl01 상태 알려줘", "상태가 빨간 호스트 있어?",
                  "노란색 상태인 VM 목록", "NSX Manager 상태 warning 이유", "esx08 상태가 빨간 원인 해결 방법",
                  "esx08 에서 warning 알림이 왜 떴어?", "esx08 CPU 사용률이 빨간 이유", "esx08 로그에 red 가 뜬 이유"):
            with self.subTest(q=q):
                self.assertIsNone(svc._health_reason_target(q, ""), q)


class TestTieredAlerts(unittest.TestCase):
    """Admin 2026-10-26: an ACTIVE alert list shows the worst level first, the lower levels as counts, and
    "나머지 보여줘" opens the next level. On 159 "현재 인프라 주요 이슈" mixed CRITICAL, WARNING and IMMEDIATE in
    start-time order (8 of 18)."""

    def levels(self, reply):
        return alert_cells(reply, "심각도")

    def test_the_159_sentence_shows_the_critical_level_and_counts_the_rest(self):
        for q in ("현재 인프라 주요 이슈", "남아 있는 주요 이슈", "인프라 주요 이슈 정리", "알림 보여줘", "알람 목록"):
            with self.subTest(q=q):
                out = ask(q)
                head = out["reply"].splitlines()[0]
                self.assertTrue(head.startswith("알림(Alerts) 진행 중(ACTIVE) 7건 -- CRITICAL 2, IMMEDIATE 2, WARNING 3."), head)
                self.assertIn("CRITICAL 2건 중 2건 표시", head)
                self.assertIn("IMMEDIATE 2건, WARNING 3건은 '나머지 보여줘' 로", head)
                self.assertEqual(self.levels(out["reply"]), ["CRITICAL", "CRITICAL"])
                self.assertNotIn("CANCELED", out["reply"])

    def test_the_paging_sentences_carry_no_english_parenthesis(self):
        """159 11-04 (#249 검증, #236): 4 runs out of 4 the model replaced "(next page: lower levels)" -- an English gloss with no Korean
        words to line up with -- and 3 of the 4 wrote the instructions' own English fragment in its place. "(showing 3 of 3)" stays, it
        follows "3건 중 3건 표시" word for word. The three glosses that did not are gone: the line says what the instructions tell the model to write ("나머지 N개는 '나머지 보여줘' 로"),
        and Korean costs more on the wire than the English did, so a Korean replacement would have cost the charts their room (2,800 cap)."""
        from product_mcp import alert_tiers, paging
        tiers = [("CRITICAL", 2), ("IMMEDIATE", 2), ("WARNING", 3)]
        lines = [alert_tiers.below_line(tiers, 1), alert_tiers.above_line(tiers, 2), paging.rest_note(2, 9), paging.rest_note(2, 9, "개")]
        self.assertEqual(lines[0], "IMMEDIATE 2건, WARNING 3건은 '나머지 보여줘' 로.")
        self.assertEqual(lines[1], "상위 단계 CRITICAL 2건, IMMEDIATE 2건.")
        self.assertEqual(lines[2], "나머지 7건은 '나머지 보여줘' 로.")
        self.assertEqual(lines[3], "나머지 7개는 '나머지 보여줘' 로.")
        for line in lines:
            self.assertNotRegex(line, r"\([A-Za-z][^)]*\)", line)
        for q in ("알림 보여줘", "warning 알림 보여줘"):
            for line in ask(q)["reply"].splitlines()[:1]:
                self.assertNotRegex(line, r"\(next page|\(higher levels", q)

    def test_within_a_level_the_newest_comes_first(self):
        rows = alert_rows(ask("알림 보여줘")["reply"])
        self.assertIn("service health is degraded", rows[0])        # 10-18
        self.assertIn("vSAN cluster health is red", rows[1])        # 10-15

    def test_the_rest_opens_the_next_level_then_the_one_below(self):
        svc = service()
        ask("알림 보여줘", svc=svc)
        second = asyncio.run(svc.query(request="나머지 보여줘"))["reply"]
        self.assertTrue(second.startswith("알림(Alerts) 이어서(continued): IMMEDIATE 2건 중 1 ~ 2번째(전체 7건)."), second)
        self.assertIn("WARNING 3건은 '나머지 보여줘' 로", second)
        self.assertEqual(self.levels(second), ["IMMEDIATE", "IMMEDIATE"])
        self.assertLess(second.index("HA failover"), second.index("redundant uplinks"))   # 10-19 before 10-15
        third = asyncio.run(svc.query(request="나머지 보여줘"))["reply"]
        self.assertTrue(third.startswith("알림(Alerts) 이어서(continued): WARNING 3건 중 1 ~ 3번째(전체 7건)."), third)
        self.assertEqual(self.levels(third), ["WARNING"] * 3)
        self.assertNotIn("나머지 보여줘", third)
        fourth = asyncio.run(svc.query(request="나머지 보여줘"))["reply"]
        self.assertIn("이어서 보여줄 Operations 목록이 없습니다", fourth)

    def test_a_cut_level_pages_its_own_rest_before_the_next_level(self):
        svc = service(cap=600)
        first = ask("warning 알림 보여줘", svc=svc)["reply"]
        self.assertIn("WARNING 3건 중 1건 표시", first)
        self.assertIn("나머지 2건은 '나머지 보여줘' 로", first)
        second = asyncio.run(svc.query(request="나머지 보여줘"))["reply"]
        self.assertTrue(second.startswith("알림(Alerts) 이어서(continued): WARNING 3건 중 2 ~ 3번째"), second)
        self.assertEqual(self.levels(second), ["WARNING", "WARNING"])
        # The same with the top level cut: its rest first, then the next level.
        svc = service(cap=560)
        first = ask("알림 보여줘", svc=svc)["reply"]
        self.assertIn("CRITICAL 2건 중 1건 표시", first)
        self.assertIn("나머지 1건은 '나머지 보여줘' 로", first)
        self.assertNotIn("IMMEDIATE 2건, WARNING 3건은", first)
        second = asyncio.run(svc.query(request="나머지 보여줘"))["reply"]
        self.assertTrue(second.startswith("알림(Alerts) 이어서(continued): CRITICAL 2건 중 2 ~ 2번째(전체 7건)."), second)
        self.assertIn("IMMEDIATE 2건, WARNING 3건은 '나머지 보여줘' 로", second)
        third = asyncio.run(svc.query(request="나머지 보여줘"))["reply"]
        self.assertTrue(third.startswith("알림(Alerts) 이어서(continued): IMMEDIATE 2건 중 1 ~"), third)

    def test_a_named_level_shows_that_whole_level(self):
        out = ask("warning 알림 보여줘")
        head = out["reply"].splitlines()[0]
        self.assertIn("WARNING 3건 중 3건 표시", head)
        self.assertIn("상위 단계 CRITICAL 2건, IMMEDIATE 2건.", head)
        self.assertEqual(self.levels(out["reply"]), ["WARNING"] * 3)
        self.assertNotIn("나머지 보여줘", head)
        out = ask("immediate 알림만")
        self.assertEqual(self.levels(out["reply"]), ["IMMEDIATE"] * 2)
        out = ask("critical 알림만")
        self.assertEqual(self.levels(out["reply"]), ["CRITICAL"] * 2)
        self.assertIn("심각도 CRITICAL 만", out["reply"])

    def test_the_severe_filter_keeps_critical_first_and_pages_immediate(self):
        out = ask("심각한 알림 보여줘")
        head = out["reply"].splitlines()[0]
        self.assertTrue(head.startswith("알림(Alerts) 진행 중(ACTIVE) 4건 -- CRITICAL 2, IMMEDIATE 2."), head)
        self.assertIn("IMMEDIATE 2건은 '나머지 보여줘' 로", head)
        self.assertEqual(self.levels(out["reply"]), ["CRITICAL", "CRITICAL"])

    def test_a_period_question_is_not_tiered(self):
        # Resolved alerts included on purpose; the list stays as it was (API order, the cancelled one too).
        out = ask("지난 24시간 알림")
        self.assertTrue(out["reply"].startswith("알림(Alerts) 8건 중 8건 표시(showing 8 of 8)."), out["reply"])
        self.assertIn("CANCELED", out["reply"])
        self.assertNotIn("단계", out["reply"])

    def test_the_kinds_summary_is_tiered_too(self):
        svc = service()
        out = ask("알림 요약", svc=svc)
        head = out["reply"].splitlines()[0]
        self.assertIn("알람 7건(진행 중 7건, 해소 0건)이 있습니다 -- CRITICAL 2, IMMEDIATE 2, WARNING 3.", head)
        self.assertIn("CRITICAL 단계 2건을 표시합니다", head)
        self.assertIn("IMMEDIATE 2건, WARNING 3건은 '나머지 보여줘' 로", head)
        self.assertEqual(alert_cells(out["reply"], "심각도"), ["CRITICAL", "CRITICAL"])
        second = asyncio.run(svc.query(request="나머지 보여줘"))["reply"]
        self.assertTrue(second.startswith("알람 종류(Alert kinds) 이어서(continued): IMMEDIATE 2개 중 1 ~ 2번째(전체 7개)."), second)
        self.assertIn("WARNING 3건은 '나머지 보여줘' 로", second)
        out = ask("호스트 알림 현황")
        self.assertIn("호스트(HostSystem) 객체의 알람 2건", out["reply"])
        self.assertIn("IMMEDIATE 1, WARNING 1.", out["reply"])
        self.assertEqual(alert_cells(out["reply"], "심각도"), ["IMMEDIATE"])

    def test_the_period_summary_and_the_grouped_summaries_are_as_before(self):
        out = ask("지난 24시간 알림 요약")
        self.assertNotIn("단계", out["reply"])
        self.assertEqual(len(alert_rows(out["reply"])), 8)
        out = ask("알림을 심각도별로 집계해줘")
        self.assertIn("심각도별(by severity)", out["reply"])
        self.assertNotIn("단계", out["reply"])
        out = ask("해소된 알림")
        self.assertNotIn("단계", out["reply"])


class TestFleetHealthFollowups(unittest.TestCase):
    """Admin 2026-10-26: under "상태 주의(not GREEN): esx11 RED, vCenter ORANGE" the fleet summary offered
    backups, certificates and alerts (159 screen). Now one "why is it that colour?" per not-GREEN object,
    worst first, then an alert-cause log analysis for the worst one, then the usual follow-ups."""

    def setUp(self):
        import test_topology
        self.topo = test_topology
        self.saved = dict(test_topology.R)

    def tearDown(self):
        self.topo.R.clear()
        self.topo.R.update(self.saved)

    def overview(self, q, cap=2800):
        paging.clear()
        return asyncio.run(self.topo.svc(cap).query(request=q))

    def test_the_summary_offers_the_colour_questions_worst_first(self):
        R = self.topo.R
        R["vc1"] = ("ks-vcs9-mgmt.rainbow.lab", "VMwareAdapter Instance", "VMWARE", "ORANGE")
        R["h11"] = ("esx11.rainbow.lab", "HostSystem", "VMWARE", "RED")
        R["h9"] = ("esx09.rainbow.lab", "HostSystem", "VMWARE", "GREEN")
        R["cl1"] = ("ks-mgmt-cl01", "ClusterComputeResource", "VMWARE", "GREEN")
        for q in ("VCF 인프라 상태 요약", "현재 인프라 현황 정보 요약해", "VCF 인프라 전체 현황 알려줘", "인프라 상태 요약",
                  "VCF 구성도", "VCF 플릿 구성도 그려줘"):
            with self.subTest(q=q):
                out = self.overview(q)
                self.assertIn("esx11.rainbow.lab -- RED", out["reply"])
                self.assertEqual(out["next"], ["esx11.rainbow.lab 이 왜 RED 상태야?",
                                               "ks-vcs9-mgmt.rainbow.lab 이 왜 ORANGE 상태야?",
                                               "esx11.rainbow.lab 알림 원인 로그 분석"], out["next"])

    def test_the_offered_colour_question_is_answered_by_the_health_reason_path(self):
        out = self.overview("VCF 인프라 상태 요약")
        svc = self.topo.svc()
        for q in out["next"][:-1]:
            with self.subTest(q=q):
                name = q.split(" ")[0]
                self.assertEqual(svc._health_reason_target(q, ""), ("name", name))
                self.assertTrue(svc._asks_health_reason(q))
        # The same sentence against the alert fake answers that object's alerts (not the empty search body).
        out = ask("esx09.rainbow.lab 이 왜 RED 상태야?")
        self.assertTrue(out.get("ok"), out)
        self.assertIn("'esx09.rainbow.lab' 상태 색의 근거", out["reply"])
        self.assertIn("high CPU contention", out["reply"])

    def test_a_name_the_health_path_would_not_take_is_not_offered(self):
        R = self.topo.R
        R["d1"] = ("ks-mgmt", "VCFDomain", "VcfAdapter", "ORANGE")       # no digit: not a name to the path
        out = self.overview("VCF 인프라 상태 요약")
        self.assertIn("도메인 ks-mgmt -- ORANGE", out["reply"])
        self.assertEqual(out["next"][0], "esx09.rainbow.lab 이 왜 RED 상태야?")
        self.assertFalse(any(q.startswith("ks-mgmt ") for q in out["next"]), out["next"])

    def test_all_green_keeps_the_usual_followups(self):
        R = self.topo.R
        R["h9"] = ("esx09.rainbow.lab", "HostSystem", "VMWARE", "GREEN")
        R["cl1"] = ("ks-mgmt-cl01", "ClusterComputeResource", "VMWARE", "GREEN")
        out = self.overview("VCF 인프라 상태 요약")
        self.assertIn("모두 GREEN", out["reply"])
        self.assertTrue(out["next"][0].startswith("관리 컴포넌트 마지막 백업 시각은?"), out["next"])
        self.assertFalse(any("상태야" in q for q in out["next"]))

    def test_the_followups_fit_the_cap(self):
        from product_mcp.tools import wire_len
        for cap in (1000, 1500, 2800):
            out = self.overview("VCF 인프라 상태 요약", cap)
            self.assertLessEqual(wire_len(out), cap)
            self.assertEqual(out["next"][0], "esx09.rainbow.lab 이 왜 RED 상태야?")


class TestDatastoreShortage(unittest.TestCase):
    """A5: a current datastore shortage goes to vcenter_query; Operations' own questions stay."""

    def test_the_159_sentence_is_handed_to_vcenter(self):
        out = ask("어떤 데이터스토어에서 용량이 부족하지?")
        self.assertEqual(out.get("error"), "not_available_yet", out)
        self.assertEqual(out.get("redirect"), "other_tool")
        self.assertEqual(out.get("other_tool"), "vcenter_query")
        self.assertTrue(str(out.get("owned_by")).startswith("vCenter"))
        self.assertIn("vCenter", out["suggested_reply"])
        self.assertNotIn("Provisioned", json.dumps(out, ensure_ascii=False))

    def test_other_wordings_of_a_shortage_go_too(self):
        for q in ("용량이 부족한 데이터스토어 알려줘", "가득 찬 데이터스토어 있어?", "꽉 찬 데이터스토어 보여줘",
                  "데이터스토어 여유 공간 부족한 곳", "공간이 부족한 데이터스토어는?", "데이터스토어 용량 부족해?",
                  "데이터 스토어 공간 모자란 거 있어?"):
            with self.subTest(q=q):
                self.assertTrue(ds_space.asks_shortage(q), q)
                self.assertEqual(ask(q).get("other_tool"), "vcenter_query", q)

    def test_operations_questions_stay(self):
        # #78 owns the usage-% ranking and trend; forecasts, alerts, periods, causes, names and an explicit
        # "Operations 에서" stay with Operations, as does the space list ds_space answers (#62).
        for q in ("사용률이 높은 데이터스토어 top 5", "지난 1달 데이터스토어 사용률 추이", "데이터스토어 용량 추이",
                  "데이터스토어 용량 언제 부족해져?", "데이터스토어 용량 부족 알림", "지난 7일 용량이 부족했던 데이터스토어",
                  "데이터스토어 용량 부족 원인", "용량 부족한 클러스터", "데이터스토어 남은 용량",
                  "Operations 에서 용량이 부족한 데이터스토어", "rainbow-sr01-ds-01 데이터스토어 용량 부족해?",
                  "데이터스토어 목록이랑 용량 보여줘", "데이터스토어 여유 공간 보여줘", "여유 공간이 가장 적은 데이터스토어",
                  "데이터스토어 용량이 부족해질까?", "vSAN 데이터스토어 용량 부족", "용량 부족한 VM",
                  "데이터스토어가 꽉 차면 어떻게 해?", "데이터스토어 용량 부족하면 조치 방법",
                  "what to do when a datastore is full", "which datastore is running out of space?"):
            with self.subTest(q=q):
                self.assertFalse(ds_space.asks_shortage(q), q)


if __name__ == "__main__":
    unittest.main()


class TestAlertObjectColumn(unittest.TestCase):
    """Admin 2026-11-02: the alert list never said which object raised each alert. The 대상(Object) column is the
    resource name from one more /api/resources?resourceId= read; a name the lookup did not return is "-"."""

    def test_the_list_names_the_object_next_to_the_alert(self):
        out = ask("알림 보여줘")
        self.assertEqual(alert_cells(out["reply"], "알림"), ["vCenter Server service health is degraded",
                                                             "vSAN cluster health is red"])
        self.assertEqual(alert_cells(out["reply"], "대상"), ["ks-vcs9-mgmt.rainbow.lab", "ks-mgmt-cl01"])
        self.assertEqual(alert_cells(out["reply"], "심각도"), ["CRITICAL", "CRITICAL"])
        self.assertNotIn("resourceId", out["reply"])

    def test_a_period_list_has_the_column_too(self):
        out = ask("지난 7일 알림 보여줘")
        self.assertEqual(len(alert_cells(out["reply"], "대상")), 8)
        self.assertIn("esx08.rainbow.lab", alert_cells(out["reply"], "대상"))

    def test_an_unknown_object_is_a_dash_not_an_id(self):
        objs = {k: v for k, v in OBJECTS.items() if k != "h8"}
        out = ask("지난 7일 알림 보여줘", svc=service(Fake(objects=objs)))
        cells = alert_cells(out["reply"], "대상")
        self.assertIn("-", cells)
        self.assertNotIn("h8", out["reply"])


class TestTheKoreanLevelWordsWork(unittest.TestCase):
    """QA 2026-11-03: "경고 알림 보여줘" answered with the CRITICAL table -- the filter the operator
    asked for was dropped, while "WARNING" and "워닝" both worked. English and the transliteration
    were in the table and the Korean standard words the Operations UI uses were not."""

    def _levels(self, q):
        paging.clear()
        out = ask(q)
        reply = out.get("reply") or ""
        if not [ln for ln in reply.splitlines() if ln.startswith("| ")]:
            return []
        return sorted(set(alert_cells(reply, "심각도")))

    def test_the_korean_words_filter_the_level(self):
        for q, want in (("경고 알림 보여줘", ["WARNING"]), ("주의 알림 보여줘", ["WARNING"]),
                        ("경고 단계 알림만 보여줘", ["WARNING"]),
                        ("WARNING 알림 보여줘", ["WARNING"]), ("워닝 알림 보여줘", ["WARNING"]),
                        ("크리티컬 알림 보여줘", ["CRITICAL"])):
            with self.subTest(q=q):
                self.assertEqual(self._levels(q), want, q)

    def test_the_words_that_are_not_a_level_keep_their_route(self):
        """심각 is the CRITICAL+IMMEDIATE filter, not a level; 정보 and 즉시 are far too common on
        their own; 주의사항 is a documentation word."""
        from product_mcp.alert_tiers import named
        for q in ("알림 정보 보여줘", "VM 정보 알려줘", "esx08 정보 알려줘", "수집 정보 알려줘",
                  "즉시 조치가 필요한 알림", "VMware Tools 업그레이드 시 주의사항 알려줘"):
            with self.subTest(q=q):
                self.assertEqual(named(q), [], q)
        self.assertEqual(named("심각한 알림 보여줘"), [])

    def test_a_level_named_by_word_order(self):
        """"정보 알림" is the level; "알림 정보" is the alert's details."""
        from product_mcp.alert_tiers import named
        self.assertEqual(named("정보 알림 보여줘"), ["INFORMATION"])
        self.assertEqual(named("정보성 알림만"), ["INFORMATION"])
        self.assertEqual(named("정보 수준 알림"), ["INFORMATION"])
        self.assertEqual(named("알림 정보 보여줘"), [])

    def test_a_named_level_with_no_rows_is_zero_not_another_level(self):
        """The fixture has no INFORMATION alert. pick() filters the named levels to the ones present
        and, with none left, falls back to the highest -- so the CRITICAL table came back under a
        question about INFORMATION, saying nothing about it (rule 1)."""
        paging.clear()
        out = ask("정보 알림 보여줘")
        self.assertTrue(out.get("ok"), out)
        self.assertIn("INFORMATION 0건", out["reply"])
        self.assertNotIn("| CRITICAL |", out["reply"])
        self.assertEqual([ln for ln in out["reply"].splitlines() if ln.startswith("| ")], [])


class TestATermQuestionGoesToTheDocuments(unittest.TestCase):
    """QA 2026-11-03: "IMMEDIATE 와 CRITICAL 차이 알려줘" picked getAdapterKinds and came back
    {"status":200,"ok":true,"data":{}} with no headline, note or suggested_reply -- the A3 shape this
    file's header warns about, where the model writes its own story over an empty body.

    Operations' own vocabulary (statKey, resourceKind, the criticality names) has no row in the API;
    what it MEANS is documentation. Both halves are needed: the term AND a question about its
    meaning, so "심각도 높은 알림" stays a list and "지난주 대비 차이" stays the two-period
    comparison."""

    def test_a_term_question_names_the_documents(self):
        for q in ("IMMEDIATE 와 CRITICAL 차이 알려줘", "알림 심각도 종류 알려줘", "criticality 가 무슨 뜻이야"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(out.get("error"), "not_available_yet", out)
                self.assertIn("vCenter", str(out.get("owner")), out)
        # API 자체의 낱말은 어느 제품의 문서도 아니다 -- 넘길 곳 없이 확인할 곳만(#344, 11-07; test_sweep_1106).
        for q in ("resourceKind 의미 알려줘", "statKey 목록 알려줘"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(out.get("error"), "not_available_yet", out)
                self.assertEqual(out.get("topic"), "api_reference", out)

    def test_a_filter_by_the_same_term_is_not_a_term_question(self):
        for q in ("심각도 높은 알림 보여줘", "진행 중인 알림 보여줘", "경고 알림 보여줘",
                  "지난주 대비 이번 주 가장 바빠진 호스트", "VM 목록 보여줘", "알림 목록 보여줘"):
            with self.subTest(q=q):
                paging.clear()
                self.assertNotEqual(ask(q).get("error"), "not_available_yet", q)


class TestASeverityFilterOnAlertsIsNotATermQuestion20261106(unittest.TestCase):
    """#335 (소유자 리뷰, 2026-11-06): "critical 알림 목록 보여줘" 와 네 형제 문장이 문서 게이트로
    빠졌다 — 목록/뭐야 가 _ASKS_MEANING 에, critical/심각도 가 _TERMS 에 있어 알림 인스턴스
    필터를 용어 질문으로 읽었다. 어순이 가른다: 심각도 낱말이 알림 명사 바로 앞("critical 알림"),
    종류별/단계별 집계, "warning 뜬" 은 인스턴스이고, "알림 심각도 종류 알려줘"(알림 뒤의 심각도)는
    위 클래스가 고정하는 대로 용어 질문으로 남는다.
    #335 (owner review, 2026-11-06): the five reported sentences fell into the documentation gate;
    word order separates an instance filter from a vocabulary question, and the class above pins
    the vocabulary side."""

    def test_the_five_reported_sentences_escape_the_documentation_gate(self):
        for q in ("critical 알림 목록 보여줘", "지금 critical 알림 뭐야",
                  "warning 알림 어떤 게 있어?", "심각도 종류별 알림 몇 개야",
                  "esx08 warning 뜬 이유가 뭐야"):
            with self.subTest(q=q):
                paging.clear()
                self.assertNotEqual(ask(q).get("error"), "not_available_yet", q)

    def test_the_vocabulary_side_still_gates(self):
        from product_mcp.topics import asks_about_a_term
        for q in ("알림 심각도 종류 알려줘", "IMMEDIATE 와 CRITICAL 차이 알려줘",
                  "criticality 가 무슨 뜻이야",
                  # PR #356 A 리뷰 P2: 알림 명사가 붙어도 뜻·의미·차이를 물으면 용어 질문이다.
                  # PR #356 review P2: a meaning word wins over the alert-instance exemption.
                  "심각도 critical 알림 의미가 뭐야", "Immediate 알림이 무슨 뜻이야",
                  "warning 알림과 information 알림 차이", "알림 심각도 단계 설명해줘"):
            with self.subTest(q=q):
                self.assertTrue(asks_about_a_term(q), q)


class TestASummaryOfANamedEmptyTierSaysZero20261106(unittest.TestCase):
    """#341 (소유자 리뷰, 2026-11-06): "정보 알림 현황 요약해줘" 가 "CRITICAL 단계 2건을 표시합니다"
    로 답했다 — 요약 경로의 단계 고르기에 목록 경로(:8197)의 absent_named 대응이 없어, 부른 단계가
    0건이면 말없이 다른 단계를 요약했다(규칙 1). 이제 목록 경로와 같은 "0건입니다" 로 답한다.
    #341 (owner review): the summary path picked another level when the named one had no rows;
    it now answers 0 the same way the list path does (rule 1)."""

    def test_an_empty_named_tier_is_zero_not_another_levels_summary(self):
        paging.clear()
        out = ask("정보 알림 현황 요약해줘")
        reply = str(out.get("reply") or "")
        self.assertIn("INFORMATION", reply, out)
        self.assertIn("0건", reply, out)
        self.assertNotIn("CRITICAL 단계", reply, out)
        # Korean since #658 O-24: the whole instruction, and no English one beside it
        self.assertEqual(out.get("note"), "INFORMATION 단계의 진행 중(ACTIVE) 알림은 0건입니다. `reply` 를 그대로 옮기고, 다른 단계의 요약을 답으로 내지 않습니다.", out)
        # 목록 길의 같은 안내도 한 벌이다. / The list path's twin.
        paging.clear()
        listed = ask("정보 알림 보여줘")
        self.assertEqual(listed.get("note"), "INFORMATION 단계의 진행 중(ACTIVE) 알림은 0건입니다. `reply` 를 그대로 옮기고, 다른 단계의 알림을 답으로 내지 않습니다.", listed)

    def test_a_named_tier_with_rows_and_the_unnamed_summary_are_unchanged(self):
        for q, said in (("critical 알림 현황 요약해줘", "CRITICAL 2"),
                        ("알림 현황 요약해줘", "CRITICAL 단계 2건")):
            with self.subTest(q=q):
                paging.clear()
                self.assertIn(said, str(ask(q).get("reply")), q)


class TestAnEmptyBodyNeverGoesOutBare(unittest.TestCase):
    """The general form of the A3 hazard: ok=true, status=200, data={} and no headline, reply,
    suggested_reply or note at all. The health-colour question had its own guard (#44); every other
    question reaching the generic operation path did not, so "statKey 목록 알려줘" went out as
    {"status":200,"ok":true,"data":{}} and the model wrote its own story over it (QA 2026-11-03)."""

    class EmptyBodies(Fake):
        """Answers every GET with an empty body, the status unchanged."""

        async def send(self, prepared):
            status, body, headers = await super().send(prepared)
            return (status, {}, headers) if prepared.method == "GET" else (status, body, headers)

    # These reach the generic operation path. With the fixture's bodies emptied they are the exact
    # shape the guard is for; "리소스 종류 보여줘" and "클러스터 목록 보여줘" take the same path and
    # DO have rows, so they are the control below.
    QUESTIONS = ("어댑터 종류 보여줘", "수집 상태 알려줘", "리소스 종류 보여줘",
                 "클러스터 목록 보여줘", "버전 알려줘")
    WITH_ROWS = ("리소스 종류 보여줘", "클러스터 목록 보여줘", "진행 중인 알림 보여줘")

    def test_an_empty_body_says_no_data_and_not_zero(self):
        svc = service(self.EmptyBodies())
        for q in self.QUESTIONS:
            with self.subTest(q=q):
                paging.clear()
                out = ask(q, svc=svc)
                said = str(out.get("reply") or out.get("headline") or out.get("suggested_reply") or "")
                self.assertTrue(said, f"{q}: an empty body went out with nothing said: {out}")
                self.assertIn("찾지 못했습니다", said, q)
                self.assertIn("값이 0 이라는 뜻이 아닙니다", said, q)

    def test_a_question_that_has_rows_is_untouched(self):
        """So the test above is about the guard, not about a blanket replacement of every answer."""
        for q in self.WITH_ROWS:
            with self.subTest(q=q):
                paging.clear()
                out = ask(q)
                said = str(out.get("reply") or out.get("headline") or out.get("suggested_reply") or "")
                self.assertNotIn("값이 0 이라는 뜻이 아닙니다", said, q)


class TestAFailedObjectLookupSaysSo(unittest.TestCase):
    """Admin QA, 2026-11-02: when getResources fails every 대상(Object) cell shows '-' and nothing said
    why, so "this alert has no object" and "the names could not be read" looked identical. Failure and
    zero are not the same thing."""

    class NoResources(Fake):
        """The alerts answer; the resource lookup behind the names does not."""

        async def send(self, prepared):
            if prepared.method == "GET" and str(prepared.url).split("?")[0].endswith("/resources"):
                return 503, {"message": "service unavailable"}, {}
            return await super().send(prepared)

    def test_the_head_says_the_names_were_not_read(self):
        out = ask("알림 보여줘", svc=service(self.NoResources()))
        self.assertTrue(out.get("ok"), out)
        head = out["reply"].splitlines()[0]
        self.assertIn("대상 이름 조회 실패", head)
        self.assertEqual(alert_cells(out["reply"], "대상"), ["-", "-"])

    def test_a_period_list_says_it_too(self):
        out = ask("지난 7일 알림 보여줘", svc=service(self.NoResources()))
        self.assertIn("대상 이름 조회 실패", out["reply"].splitlines()[0])

    def test_a_good_lookup_says_nothing_about_it(self):
        out = ask("알림 보여줘")
        self.assertNotIn("대상 이름 조회 실패", out["reply"])
        self.assertEqual(alert_cells(out["reply"], "대상"), ["ks-vcs9-mgmt.rainbow.lab", "ks-mgmt-cl01"])

    def _pages(self, client, first):
        """first, then "나머지 보여줘" until the list runs out -- no paging.clear() between them."""
        paging.clear()
        svc = service(client)
        out = [asyncio.run(svc.query(request=first))]
        while "나머지" in out[-1].get("reply", "") or "next page" in out[-1].get("reply", ""):
            out.append(asyncio.run(svc.query(request="나머지 보여줘")))
            if len(out) > 6:
                break
        return out

    def test_every_continuation_page_says_it_too(self):
        """QA 2026-11-03: said once on page 1 and never again. Pages 2 and 3 showed the same bare '-'
        cells with nothing said -- exactly the confusion #200 set out to remove. What is true of the
        rows is true of every page of them."""
        pages = self._pages(self.NoResources(), "진행 중인 알림 보여줘")
        self.assertGreater(len(pages), 2, [p.get("reply", "")[:80] for p in pages])
        for i, out in enumerate(pages):
            with self.subTest(page=i + 1):
                self.assertIn("대상 이름 조회 실패", out["reply"].splitlines()[0])
                self.assertEqual(set(alert_cells(out["reply"], "대상")), {"-"})

    def test_a_period_lists_continuation_says_it_too(self):
        """The other remember() call site: a period list has no levels, so its head is built elsewhere."""
        pages = self._pages(self.NoResources(), "지난 7일 알림 보여줘")
        for i, out in enumerate(pages):
            with self.subTest(page=i + 1):
                self.assertIn("대상 이름 조회 실패", out["reply"].splitlines()[0])

    def test_a_good_lookup_stays_silent_on_every_page(self):
        for i, out in enumerate(self._pages(Fake(), "진행 중인 알림 보여줘")):
            with self.subTest(page=i + 1):
                self.assertNotIn("대상 이름 조회 실패", out["reply"])
