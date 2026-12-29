"""Operations for Networks server: which kind a sentence asks about, the search body it sends, how fetched entities
are shaped, sign-in and failures. The appliance is faked with an httpx MockTransport serving the documented shapes
(PagedListResponseWithTime for /search, {"results": [{"entity": ...}]} for /entities/fetch)."""
import asyncio
import json
import os
import time
import unittest
from unittest import mock

import httpx

from ni_mcp import service as S
from ni_mcp.api_client import NiClient, NiError
from ni_mcp.config import Config

ENT = {
    "pe-1": {"name": "Host Connectivity Lost", "severity": "CRITICAL", "status": "OPEN", "event_time_epoch_ms": 1764560000000,
             "anchor_entities": [{"entity_id": "h1", "entity_type": "Host", "entity_name": "esx08"}]},
    "pe-2": {"name": "VM vNIC dropped packets", "severity": "WARNING", "status": "OPEN", "event_time_epoch_ms": 1764550000000,
             "anchor_entities": [{"entity_id": "v1", "entity_type": "VirtualMachine", "entity_name": "web-01"}]},
    "fl-1": {"name": "10.0.0.11(web-01) -> 10.0.0.21(db-01) [port:3306]", "port": {"display": "3306", "start": 3306},
             "protocol": "TCP", "firewall_action": "ALLOW", "traffic_type": "EAST_WEST_TRAFFIC"},
    "vm-1": {"name": "web-01", "ip_addresses": [{"ip_address": "10.0.0.11"}], "security_groups": [{}, {}], "os": "Ubuntu"},
}


def default_search(body):
    et, flt = body.get("entity_type"), body.get("filter") or ""
    ids = {"ProblemEvent": ["pe-1", "pe-2"], "Flow": ["fl-1"], "VirtualMachine": ["vm-1"]}.get(et, [])
    if et == "ProblemEvent" and "CRITICAL" in flt:
        ids = ["pe-1"]
    if et == "VirtualMachine" and "web-01" not in flt:
        ids = []
    return ids, len(ids)


def appliance(log, login_status=200, expire_once=False, search=default_search, ents=ENT, fetch_shape="nested"):
    state = {"expired": expire_once}

    def handle(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content or b"{}") if req.content else {}
        log.append((req.method, req.url.path, dict(req.headers), body))
        if req.url.path == "/api/ni/auth/token":
            if login_status != 200:
                return httpx.Response(login_status, json={"message": "bad credentials"})
            return httpx.Response(200, json={"token": "tok-1", "expiry": 1764600000000})
        if state["expired"]:
            state["expired"] = False
            return httpx.Response(401, json={})
        if req.url.path == "/api/ni/search":
            ids, total = search(body)
            return httpx.Response(200, json={"results": [{"entity_id": i, "entity_type": body.get("entity_type"), "time": 0}
                                                         for i in ids[: body.get("size", 100)]], "total_count": total})
        if req.url.path == "/api/ni/entities/fetch":
            if fetch_shape == "other":
                return httpx.Response(200, json={"data": []})
            if fetch_shape == "bare":
                # 159 (12-01): the ids came back with no bodies.
                return httpx.Response(200, json={"results": [{"entity_id": x["entity_id"], "entity_type": x.get("entity_type")}
                                                             for x in body["entity_ids"]]})
            return httpx.Response(200, json={"results": [{"entity_id": x["entity_id"], "entity_type": x["entity_type"],
                                                          "entity": ents[x["entity_id"]]} for x in body["entity_ids"]]})
        if req.method == "GET" and req.url.path.startswith("/api/ni/entities/problems/"):
            eid = req.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json=dict(ents[eid], entity_id=eid, entity_type="ProblemEvent")) if eid in ents else httpx.Response(404)
        return httpx.Response(404)
    return httpx.MockTransport(handle)


def service(log=None, **kw):
    cfg = Config(host="ni.example", user="auditor@local", password="pw")
    return S.NiService(cfg, NiClient(cfg, transport=appliance(log if log is not None else [], **kw)))


def run(coro):
    return asyncio.run(coro)


def searches(log):
    return [b for m, p, h, b in log if p == "/api/ni/search"]


class TestKind(unittest.TestCase):
    def test_kinds(self):
        for q, name, peer, kind in (
                ("네트워크 문제 있어?", "", "", "problem"), ("NI 이벤트 보여줘", "", "", "problem"),
                ("show network problems", "", "", "problem"), ("문제 없어?", "", "", "problem"),
                ("web-01 에 문제 있어?", "web-01", "", "problem"),
                ("web-01 과 db-01 통신 확인", "web-01", "db-01", "flow"), ("web-01 트래픽 보여줘", "web-01", "", "flow"),
                ("show flows of web-01", "web-01", "", "flow"), ("web-01 하고 db-01 연결 돼?", "web-01", "db-01", "flow"),
                ("web-01 통신 상태 어떻게 돼?", "web-01", "", "flow"),
                ("web-01 IP 알려줘", "web-01", "", "vm"), ("web-01 정보", "web-01", "", "vm"),
                ("web-01 에서 db-01 방화벽 경로 분석", "web-01", "db-01", "out_of_scope"),
                ("마이크로 세그먼트 추천", "", "", "out_of_scope"), ("NI 설정 방법", "", "", "out_of_scope")):
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q, name, peer), kind)

    def test_what_this_server_does_not_read_is_never_a_problem_table(self):
        # Review #881 P1-1: these all came back as the open-problem table.
        for q in ("NI 수집기 상태 보여줘", "NI 라이선스 만료일", "BGP 이웃 상태", "Avi 가상 서비스 상태", "NSX 알람 보여줘",
                  "Operations 알림 심각한 것", "vCenter 알람 보여줘", "알림 있어?"):
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q), "out_of_scope")
                out = run(service().query(q))
                self.assertIn("지어내지 않습니다", out["reply"])
                self.assertNotIn("|", out["reply"])


class TestWhat159Answered(unittest.TestCase):
    """159 (12-01, ks-vropsni): "status" is no ProblemEvent property (HTTP 400), "archived = false" is; /entities/fetch
    answered with ids only."""

    def test_open_problems_use_archived_and_bare_fetch_reads_each_problem(self):
        log = []
        out = run(service(log, fetch_shape="bare").query("네트워크 문제 있어?"))
        self.assertEqual(searches(log)[0]["filter"], "archived = false")
        self.assertIn("Host Connectivity Lost", out["reply"])
        gets = [p for m, p, h, b in log if m == "GET"]
        self.assertEqual(sorted(gets), ["/api/ni/entities/problems/pe-1", "/api/ni/entities/problems/pe-2"])

    def test_a_refused_search_says_nis_own_reason(self):
        def refuse(body):
            raise AssertionError
        def handler(req):
            if req.url.path == "/api/ni/auth/token":
                return httpx.Response(200, json={"token": "t"})
            return httpx.Response(400, json={"code": 400, "message": "Search request validation failed.", "details": [
                {"code": 604, "message": "Unknown property 'status' for entity type 'ProblemEvent' in filter clause."}]})
        cfg = Config(host="ni.example", user="a", password="pw")
        svc = S.NiService(cfg, NiClient(cfg, transport=httpx.MockTransport(handler)))
        out = run(svc.query("네트워크 문제 있어?"))
        self.assertIn("Unknown property 'status'", out["reply"])
        self.assertNotIn("pw", out["reply"])

    def bare_appliance(self, n=50, crit=range(35, 40), missing=(), bare_get=()):
        """n open problems, the ids `crit` CRITICAL; fetch gives ids only; GET of `missing` answers 404."""
        ents = {f"p{i}": {"name": f"problem {i}", "severity": "CRITICAL" if i in crit else "WARNING", "archived": False,
                          "event_time_epoch_ms": 1764560000000 - i * 1000} for i in range(n)}

        def search(body):
            ids = list(ents)
            if "CRITICAL" in (body.get("filter") or ""):
                ids = [i for i in ids if ents[i]["severity"] == "CRITICAL"]
            return ids, len(ids)
        log = []
        transport = appliance(log, search=search, ents=ents, fetch_shape="bare")
        inner = transport.handler

        def handler(req):
            if req.method == "GET" and req.url.path.rsplit("/", 1)[-1] in missing:
                log.append((req.method, req.url.path, {}, {}))
                return httpx.Response(404, json={"message": "gone"})
            if req.method == "GET" and req.url.path.rsplit("/", 1)[-1] in bare_get:
                return httpx.Response(200, json={"entity_id": req.url.path.rsplit("/", 1)[-1], "entity_type": "ProblemEvent"})
            return inner(req)
        cfg = Config(host="ni.example", user="a", password="pw")
        return S.NiService(cfg, NiClient(cfg, transport=httpx.MockTransport(handler))), log

    def test_bare_reads_search_the_critical_ones_first_and_the_tail_counts_what_was_read(self):
        # #891 review P1-1: five critical ones in places 35-39 behind 30 warnings. All are read now while the time lasts (12-24); when it is
        # up after 30, the critical ones are still first and the tail says how many.
        stopped = mock.patch.multiple(S, READ_SECONDS=0, READ_AT_ONCE=30)
        svc, log = self.bare_appliance()
        with stopped:
            out = run(svc.query("네트워크 문제 있어?"))
        self.assertTrue(any("CRITICAL" in (b.get("filter") or "") for b in searches(log)))
        lines = [l for l in out["reply"].splitlines() if l.startswith("| ")][1:]
        self.assertIn("심각", lines[1])                     # the first row after the header separator is critical
        self.assertIn("심각한 것은 따로 모두 읽어", out["reply"])
        svc, _ = self.bare_appliance(n=150, crit=range(0, 150, 3))       # 50 critical, 30 read
        with stopped:
            self.assertIn("심각한 것 50건 중 30건", run(svc.query("네트워크 문제 있어?"))["reply"])
        svc, _ = self.bare_appliance()
        self.assertNotIn("만 읽었습니다", run(svc.query("네트워크 문제 있어?"))["reply"])

    def test_one_problem_that_cannot_be_read_is_skipped_and_said_all_failing_is_a_failure(self):
        # #891 review P1-2.
        svc, _ = self.bare_appliance(n=5, crit=(), missing={"p3"})
        out = run(svc.query("네트워크 문제 있어?"))
        self.assertIn("problem 4", out["reply"])
        self.assertIn("1건은 내용을 읽지 못했습니다", out["reply"])
        self.assertIn("1건 오류(마지막:", out["reply"])            # the appliance's reason is said (159, 12-02 round 2)
        # #894 review: both causes when both happened -- one error does not explain the bare ones.
        svc, _ = self.bare_appliance(n=6, crit=(), missing={"p1"}, bare_get={"p2", "p3"})
        out = run(svc.query("네트워크 문제 있어?"))
        self.assertIn("3건은 내용을 읽지 못했습니다", out["reply"])
        self.assertIn("1건 오류(마지막:", out["reply"])
        self.assertIn("2건은 내용 없이 id 만 돌아옴", out["reply"])
        svc, _ = self.bare_appliance(n=2, crit=(), missing={"p0", "p1"})
        out = run(svc.query("네트워크 문제 있어?"))
        self.assertTrue(out.get("error"))
        self.assertIn("HTTP 404", out["reply"])

    def test_operator_run_bulk_problem_fetch_names_period_and_chips(self):
        # 12-02 operator run on 159: anchors came as ids ("12475:801:…"), "최근 24시간" listed problems raised on 10-30, and
        # no answer carried follow-up questions.
        now = 1_800_000_000
        ents = {"p1": {"name": "Port down", "severity": "CRITICAL", "archived": False, "event_time_epoch_ms": (now - 3600) * 1000,
                       "anchor_entities": [{"entity_id": "12475:801:1", "entity_type": "LogicalPort"}]},
                "p2": {"name": "Old one", "severity": "WARNING", "archived": False, "event_time_epoch_ms": (now - 30 * 86400) * 1000,
                       "anchor_entities": [{"entity_id": "12475:801:2", "entity_type": "LogicalPort"}]}}
        log = []

        def handler(req):
            body = json.loads(req.content or b"{}") if req.content else {}
            log.append((req.method, req.url.path, body))
            if req.url.path == "/api/ni/auth/token":
                return httpx.Response(200, json={"token": "t"})
            if req.url.path == "/api/ni/search":
                return httpx.Response(200, json={"results": [{"entity_id": i, "entity_type": "ProblemEvent", "time": now}
                                                             for i in ents], "total_count": len(ents)})
            if req.url.path == "/api/ni/entities/fetch":
                return httpx.Response(200, json={"results": [{"entity_id": x["entity_id"], "entity_type": "ProblemEvent"}
                                                             for x in body["entity_ids"]]})
            if req.url.path == "/api/ni/entities/problems/fetch":
                return httpx.Response(200, json={"results": [{"entity_id": x["entity_id"], "entity": ents[x["entity_id"]]}
                                                             for x in body["entity_ids"]]})
            if req.url.path == "/api/ni/entities/names":
                return httpx.Response(200, json={"entities": [{"entity_id": "12475:801:1", "name": "web-01-port"},
                                                              {"entity_id": "12475:801:2", "name": "db-01-port"}]})
            return httpx.Response(404)
        cfg = Config(host="ni.example", user="a", password="pw")
        svc = S.NiService(cfg, NiClient(cfg, transport=httpx.MockTransport(handler)))
        with mock.patch.object(S.time, "time", return_value=now):
            out = run(svc.query("NI 열린 문제 보여줘"))
            self.assertIn("web-01-port", out["reply"])
            self.assertNotIn("12475:801:1", out["reply"])
            self.assertFalse([p for m, p, b in log if m == "GET"])           # the bulk read, not one by one
            self.assertTrue(out["next"])
            day = run(svc.query("NI 최근 24시간 문제"))
        self.assertIn("Port down", day["reply"])
        self.assertNotIn("Old one", day["reply"])
        self.assertIn("최근 24시간 안에 생긴 것만", day["reply"])
        # #892 review: what was cut is said on its own line (not as "N 중 M" critical), the chip is not the question again.
        self.assertIn("기간 전에 생겨 아직 열려 있는 1건", day["reply"])
        self.assertNotIn("NI 최근 24시간에 생긴 문제 보여줘", day["next"])
        for chip in out["next"] + day["next"]:
            self.assertEqual(S.kind_of(chip), "problem")

    def test_a_problem_with_no_time_is_kept_and_counted(self):
        now = 1_800_000_000
        ents = {"a": {"name": "recent", "severity": "WARNING", "archived": False, "event_time_epoch_ms": (now - 60) * 1000},
                "b": {"name": "no time", "severity": "CRITICAL", "archived": False}}
        svc = service(ents=ents, search=lambda body: (list(ents), len(ents)))
        with mock.patch.object(S.time, "time", return_value=now):
            out = run(svc.query("NI 최근 24시간 문제"))
        self.assertIn("no time", out["reply"])
        self.assertIn("생긴 시각을 모르는 1건 포함", out["reply"])

    def test_the_status_column_reads_archived_when_there_is_no_status(self):
        row = S.problem_row({"name": "x", "severity": "WARNING", "archived": False})
        self.assertEqual(row["status"], "OPEN")
        self.assertEqual(S.problem_row({"name": "x", "archived": True})["status"], "CLOSED")


class TestNiAlerts(unittest.TestCase):
    """Stage 2 (admin 12-01): "NI 알림" is NI's alerts, which NI raises as problem events. Without NI named, 알림 stays
    another product's (#881 P1-1); change alerts and alert definitions are not problem events."""

    def test_alerts_with_ni_named_are_the_problem_events(self):
        for q in ("NI 알림 보여줘", "Operations for Networks 알림 있어?", "네트워크 인사이트 알람 확인", "vRNI alerts",
                  "show Network Insight alerts", "NI 심각한 알림만", "NI 경보 목록", "NI알림 보여줘", "NI의 알림 있어?",
                  "NI 알람 정의 말고 지금 뜬 거", "NI 알림 보여줘 설정 말고"):
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q), "problem")
        log = []
        out = run(service(log).query("NI 심각한 알림만"))
        self.assertEqual(searches(log)[0]["filter"], "archived = false and severity = 'CRITICAL'")
        self.assertIn("알림을 걸지 않은 문제도 포함", out["reply"])
        self.assertIn("Host Connectivity Lost", out["reply"])

    def test_alerts_of_others_and_alert_settings_are_not(self):
        for q in ("알림 있어?", "알람 보여줘", "NSX 알람 보여줘", "Avi 알림", "Operations 알림 심각한 것",
                  "NI 변경 알림 보여줘", "NI change alerts", "NI 알림 설정 보여줘", "NI alert definitions",
                  "NI 알림 규칙 만들어줘", "NI 경보 설정 보여줘", "NI alarm definitions", "NI alarm settings",
                  "NI 변경 경보", "NI change alarms", "NI 알림 이메일 설정 보여줘",
                  "web-ni-01 알림 보여줘", "esx-ni-01 알람 있어?", "ni-gw-01 알림"):
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q), "out_of_scope")

    def test_cleared_alerts_lift_the_open_filter(self):
        log = []
        run(service(log).query("NI 알림 해제된 것도 보여줘"))
        self.assertNotIn("filter", searches(log)[0])

    def test_a_plain_problem_answer_says_nothing_about_alerts(self):
        self.assertNotIn("알림", run(service().query("네트워크 문제 있어?"))["reply"])


class TestAnswers(unittest.TestCase):
    def test_open_problems_by_severity_with_no_default_window(self):
        log = []
        out = run(service(log).query("네트워크 문제 있어?"))
        reply = out["reply"]
        self.assertLess(reply.index("Host Connectivity Lost"), reply.index("VM vNIC dropped packets"))
        self.assertIn("| 심각 |", reply)
        body = searches(log)[0]
        self.assertEqual((body["entity_type"], body["filter"]), ("ProblemEvent", "archived = false"))
        self.assertNotIn("time_range", body)                # an old open problem is still open (P2)
        self.assertIn("열린 것만", reply)

    def test_period_and_quantity_words_keep_the_open_filter(self):
        for q in ("지난 1시간 열린 문제 보여줘", "전체 열린 문제 보여줘", "show all open problems", "지난 3일 문제"):
            with self.subTest(q=q):
                log = []
                run(service(log).query(q))
                self.assertEqual(searches(log)[0]["filter"], "archived = false")
        log = []
        run(service(log).query("지난 3일 문제"))
        tr = searches(log)[0]["time_range"]
        self.assertEqual(tr["end_time"] - tr["start_time"], 3 * 86400)
        log = []
        run(service(log).query("해결된 문제까지 보여줘"))
        self.assertNotIn("filter", searches(log)[0])

    def test_severity_order_is_not_critical_only(self):
        log = []
        run(service(log).query("문제 심각도별로 보여줘"))
        self.assertEqual(searches(log)[0]["filter"], "archived = false")
        log = []
        run(service(log).query("심각한 문제만"))
        self.assertEqual(searches(log)[0]["filter"], "archived = false and severity = 'CRITICAL'")

    def test_a_named_object_filters_the_problems(self):
        # Review #881 P1-2: the name was dropped and esx08's problem read as web-01's.
        out = run(service().query("web-01 에 문제 있어?", name="web-01"))
        self.assertIn("VM vNIC dropped packets", out["reply"])
        self.assertNotIn("Host Connectivity Lost", out["reply"])
        self.assertIn("대상 이름에 'web-01' 가 든 것만", out["reply"])
        self.assertEqual(out["count"], 1)

    def test_a_page_of_warnings_cannot_hide_the_critical_ones(self):
        # Review #881 P1-3: 200 open problems, the 10 critical ones past the first page.
        ents = dict(ENT)
        ids = [f"w-{i}" for i in range(190)] + [f"c-{i}" for i in range(10)]
        for i in ids:
            ents[i] = {"name": f"problem {i}", "severity": "CRITICAL" if i.startswith("c") else "WARNING", "status": "OPEN",
                       "event_time_epoch_ms": 1764500000000, "anchor_entities": [{"entity_name": "esx08"}]}

        def search(body):
            if "CRITICAL" in (body.get("filter") or ""):
                return [i for i in ids if i.startswith("c")], 10
            return ids, 200
        out = run(service(search=search, ents=ents).query("문제 있어?"))
        reply = out["reply"]
        self.assertIn("problem c-0", reply)
        self.assertIn("전체 200건 중", reply)
        self.assertIn("심각한 것은 따로 모두 읽어 먼저 보입니다", reply)
        self.assertLessEqual(len(reply), 2800)
        self.assertIn("표에 보였습니다", reply)               # a cut table says so, even under the cap
        wire = len(json.dumps(out, ensure_ascii=False))
        self.assertLessEqual(wire, 2800)                     # no second copy of the table as JSON rows

    def test_flows_between_two_vms_both_directions(self):
        log = []
        out = run(service(log).query("web-01 과 db-01 통신 확인", name="web-01", peer="db-01"))
        body = searches(log)[0]
        self.assertEqual(body["entity_type"], "Flow")
        self.assertEqual(body["filter"], "(source_vm.name = 'web-01' and destination_vm.name = 'db-01') or "
                                         "(source_vm.name = 'db-01' and destination_vm.name = 'web-01')")
        self.assertIn("| 3306 | TCP | ALLOW | east west traffic |", out["reply"])

    def test_a_flow_question_without_a_name_asks_for_it(self):
        out = run(service().query("통신 확인해줘"))
        self.assertEqual(out["error"], "name_needed")

    def test_a_quote_in_a_name_does_not_reach_the_filter(self):
        log = []
        run(service(log).query("트래픽", name="web-01' or name = 'x"))
        body = searches(log)[0]
        self.assertEqual(body["filter"].count("'"), 4)
        log = []
        run(service(log).query("Web Server 01 IP", name="Web Server 01"))
        self.assertEqual(searches(log)[0]["filter"], "name = 'Web Server 01'")     # spaces are part of a name (P3)

    def test_vm_lookup(self):
        out = run(service().query("web-01 IP 알려줘", name="web-01"))
        self.assertIn("| web-01 | 10.0.0.11 | 2 | Ubuntu |", out["reply"])
        out = run(service().query("nope IP", name="nope"))
        self.assertIn("찾지 못했습니다", out["reply"])

    def test_found_but_unread_is_a_failure_not_none(self):
        out = run(service(fetch_shape="other").query("문제 있어?"))
        self.assertEqual(out["error"], "ni_fetch")
        self.assertNotIn("조건에 맞는 것이 없습니다", out["reply"])

    def test_round_two_n1_a_name_ending_in_1_is_not_a_week(self):
        for q in ("web-01 과 db-01 주고받는 포트", "db-01 주고받는 거"):
            with self.subTest(q=q):
                self.assertFalse(S.window_of(q, 24)[3])
        self.assertTrue(S.window_of("지난주 통신", 24)[3])

    def test_round_two_n2_nsx_or_vcenter_names_do_not_block_ni_questions(self):
        for q, name, kind in (("NSX 세그먼트 사이 web-01 트래픽", "web-01", "flow"), ("NSX 방화벽에 막힌 web-01 통신", "web-01", "flow"),
                              ("vCenter VM web-01 IP", "web-01", "vm"), ("NSX의 web-01 통신", "web-01", "flow")):
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q, name), kind)
        for q in ("NSX 알람 보여줘", "NSX의 알람", "Avi 가상 서비스"):
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q), "out_of_scope")

    def test_round_two_n3_common_state_questions(self):
        for q, name, kind in (("네트워크 괜찮아?", "", "problem"), ("NI 괜찮아?", "", "problem"), ("네트워크 이상 없어?", "", "problem"),
                              ("Network Insight 에 뜬 거 있어?", "", "problem"), ("web-01 상태", "web-01", "vm"),
                              ("web-01 보여줘", "web-01", "vm"), ("web-01 은 어디 붙어 있어?", "web-01", "vm"),
                              ("지난주 통신량 차트", "", "out_of_scope")):
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q, name), kind)

    def test_round_two_n4_whole_names_only(self):
        self.assertTrue(S._names_match("esx19", "esx19"))
        self.assertTrue(S._names_match("esx19", "esx19.rainbow.example"))
        self.assertTrue(S._names_match("esx19.rainbow.example", "esx19"))
        for other in ("esx190", "esx199", "esx1", "web-01, esx10"):
            with self.subTest(other=other):
                self.assertFalse(S._names_match("esx19", other))

    def test_round_two_n5_the_whole_answer_fits_the_cap(self):
        ents = dict(ENT)
        ids = [f"w-{i}" for i in range(150)]
        for i in ids:
            ents[i] = {"name": f"a long problem name for {i} " * 3, "severity": "WARNING", "status": "OPEN",
                       "event_time_epoch_ms": 1764500000000, "anchor_entities": [{"entity_name": "esx08.rainbow.example"}]}
        out = run(service(search=lambda b: (ids, 150), ents=ents).query("문제 있어?"))
        self.assertLessEqual(len(json.dumps(out, ensure_ascii=False, indent=2)), 2800)

    def test_round_three_another_topic_with_a_name_is_not_the_vm_table(self):
        # R3-1: these came back as the VM's IP table.
        for q in ("web-01 로그 보여줘", "web-01 CPU 사용률 보여줘", "web-01 성능 상태", "web-01 스냅샷 보여줘", "web-01 디스크 상태",
                  "web-01 백업 상태", "web-01 메모리 상태 보여줘", "web-01 vMotion 이력 보여줘"):
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q, "web-01"), "out_of_scope")
        for q, kind in (("web-01 문제 보여줘", "problem"), ("web-01 트래픽 상태", "flow"), ("web-01 상태", "vm"), ("web-01 보여줘", "vm")):
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q, "web-01"), kind)

    def test_round_three_another_products_events_stay_out(self):
        # R3-2 / R3-3: a VM word no longer lifts another product's name; the block itself is pinned.
        for q in ("vCenter 이벤트 보여줘", "NSX 문제 보여줘", "Avi 이슈 상태", "VCF Operations 문제 show", "NSX 이벤트 status",
                  "vCenter 이벤트 있어?"):
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q), "out_of_scope")

    def test_round_three_quotes_in_names_do_not_push_the_wire_over(self):
        ents = dict(ENT)
        ids = [f"q-{i}" for i in range(120)]
        for i in ids:
            ents[i] = {"name": '"' * 120, "severity": "WARNING", "status": "OPEN", "event_time_epoch_ms": 1764500000000,
                       "anchor_entities": [{"entity_name": "esx08"}]}
        out = run(service(search=lambda b: (ids, 120), ents=ents).query("문제 있어?"))
        self.assertLessEqual(len(json.dumps(out, ensure_ascii=False, indent=2)), 2800)
        self.assertNotIn("(N6)", out["reply"])

    def test_epoch_milliseconds_and_seconds(self):
        self.assertEqual(S._epoch(1764560000000), 1764560000.0)
        self.assertEqual(S._epoch(1764560000), 1764560000.0)
        self.assertEqual(S._epoch(None), 0.0)

    def test_periods(self):
        for q, secs in (("최근 30분 통신", 1800), ("지난 7일 통신", 7 * 86400), ("최근 일주일 통신", 7 * 86400), ("지난 1주 통신", 7 * 86400), ("최근 1주일 통신", 7 * 86400), ("최근 2시간 통신", 7200)):
            with self.subTest(q=q):
                start, end, _label, named = S.window_of(q, 24)
                self.assertEqual((end - start, named), (secs, True))

    def test_out_of_scope_is_said(self):
        out = run(service().query("방화벽 경로 분석해줘", name="a", peer="b"))
        self.assertIn("지어내지 않습니다", out["reply"])


class TestClient(unittest.TestCase):
    def test_sign_in_and_header(self):
        log = []
        run(service(log).query("문제"))
        self.assertEqual(log[0][1], "/api/ni/auth/token")
        self.assertEqual(log[0][3]["domain"], {"domain_type": "LOCAL"})
        self.assertEqual(log[1][2].get("authorization"), "NetworkInsight tok-1")

    def test_only_read_paths_and_methods(self):
        client = NiClient(Config(host="h", user="u", password="p"), transport=appliance([]))
        with self.assertRaises(NiError):
            run(client._call("POST", "/api/ni/settings/something", body={}))
        with self.assertRaises(NiError):
            run(client._call("DELETE", "/api/ni/search"))

    def test_expired_token_signs_in_once_more(self):
        log = []
        out = run(service(log, expire_once=True).query("문제"))
        self.assertEqual(out["count"], 2)
        self.assertEqual([p for m, p, h, b in log][:4], ["/api/ni/auth/token", "/api/ni/search", "/api/ni/auth/token", "/api/ni/search"])

    def test_wrong_password_is_said(self):
        out = run(service(login_status=401).query("문제"))
        self.assertEqual(out["error"], "ni_login")
        self.assertIn("로그인하지 못했습니다", out["reply"])

    def test_password_not_in_repr(self):
        self.assertNotIn("s3cret", repr(Config(host="h", user="u", password="s3cret")))


class TestConfig(unittest.TestCase):
    def test_from_env_and_validate(self):
        keys = ("NI_HOST", "NI_USER", "NI_PASSWORD", "NI_DOMAIN_TYPE")
        saved = {k: os.environ.get(k) for k in keys}
        try:
            for k in keys:
                os.environ.pop(k, None)
            self.assertEqual(len(Config.from_env().validate()), 2)
            os.environ.update({"NI_HOST": "h", "NI_USER": "u", "NI_PASSWORD": "p", "NI_DOMAIN_TYPE": "ldap"})
            cfg = Config.from_env()
            self.assertEqual((cfg.validate(), cfg.domain_type), ([], "LDAP"))
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


class TestServer(unittest.TestCase):
    def test_tools_and_prefix(self):
        from ni_mcp import server
        cfg = Config(host="h", user="u", password="p")
        mcp = server.build_server(cfg, server.load_index(cfg), NiClient(cfg, transport=appliance([])))
        names = sorted(t.name for t in asyncio.run(mcp.get_tools()).values()) if hasattr(mcp, "get_tools") else []
        self.assertTrue(all(n.startswith("ni_") for n in names))
        self.assertIn("ni_query", names)


if __name__ == "__main__":
    unittest.main()


class TestOperatorRound2(unittest.TestCase):
    """159 operator run 2 (12-02): 63 open problems, 31 critical and all older than a day; anchor objects as ids."""

    def appliance(self, n=63, crit=range(31), recent=(40, 41), port_down=(0, 45)):
        now_ms = int(time.time() * 1000)
        ents = {}
        for i in range(n):
            ents[f"p{i}"] = {"name": "NSXTLogicalPortOperationalStatusDownEvent" if i in port_down else f"Problem{i}Event",
                             "severity": "CRITICAL" if i in crit else "WARNING", "archived": False,
                             "event_time_epoch_ms": now_ms - (3600_000 if i in recent else 30 * 86400_000 + i),
                             "anchor_entities": [{"entity_id": f"12475:801:{8000000000000005858 + i}", "entity_type": "LogicalPort"}]}
        seen = []

        def search(body):
            seen.append(body)
            f = body.get("filter") or ""
            ids = [i for i in ents if ("CRITICAL" not in f or ents[i]["severity"] == "CRITICAL")
                   and ("WARNING" not in f or ents[i]["severity"] == "WARNING")]
            return ids, len(ids)
        log = []
        transport = appliance(log, search=search, ents=ents, fetch_shape="bare")
        cfg = Config(host="ni.example", user="a", password="pw")
        return S.NiService(cfg, NiClient(cfg, transport=transport)), seen

    def test_a_period_reads_every_hit_so_a_recent_warning_behind_30_criticals_is_found(self):
        svc, _ = self.appliance()
        out = run(svc.query("NI 최근 24시간 문제"))
        self.assertIn("문제 이벤트 2건 — 최근 24시간", out["reply"])
        self.assertIn("Problem40Event", out["reply"])
        self.assertNotIn("30건만 읽었습니다", out["reply"])

    def test_today_and_yesterday_are_periods(self):
        svc, _ = self.appliance()
        self.assertIn("— 오늘", run(svc.query("NI 오늘 생긴 문제"))["reply"])
        out = run(svc.query("NI 어제 생긴 문제 있어?"))
        self.assertIn("— 어제", out["reply"])
        self.assertIn("기간 밖에 생겨", out["reply"])
        start, end, label, named = S.window_of("어제 문제", 24)
        self.assertEqual((end - start, named), (86400, True))
        self.assertTrue(label.startswith("어제("))

    def test_warning_level_only_asks_nis_warning_filter(self):
        svc, seen = self.appliance()
        out = run(svc.query("NI 경고 수준 문제만"))
        self.assertIn("severity = 'WARNING'", seen[0]["filter"])
        self.assertIn("경고만", out["reply"])
        self.assertNotIn("| 심각 |", out["reply"])
        # A bare "경고" is an alert word, not the level.
        self.assertIsNone(S._WARNING_ONLY.search("NI 경고 떴어?"))

    def test_a_problem_topic_is_matched_on_the_problem_name_among_all_read(self):
        svc, _ = self.appliance()
        out = run(svc.query("NI 포트 다운 문제 대상 이름 보여줘"))
        self.assertIn("문제 이벤트 2건", out["reply"])
        self.assertIn("문제 이름이 포트 다운 인 것만", out["reply"])
        out = run(svc.query("NI BGP 관련 문제 있어?"))
        self.assertIn("문제 이벤트 0건", out["reply"])
        self.assertIn("조건에 맞는 것이 없습니다", out["reply"])

    def test_a_name_with_only_ids_for_objects_says_it_cannot_filter(self):
        svc, _ = self.appliance()
        out = run(svc.query("NI 문제 중에 이 대상 관련된 거", name="ks-nsx9-edge-01"))
        self.assertIn("대상 이름을 주지 않아(id 만)", out["reply"])
        self.assertIn("없다는 뜻이 아닙니다", out["reply"])

    def test_oldest_first_sorts_by_time(self):
        svc, _ = self.appliance(n=5, crit=(4,), recent=())
        out = run(svc.query("NI 문제 오래된 순으로"))
        rows = [l for l in out["reply"].splitlines() if l.startswith("| ") and "Event" in l]
        self.assertIn("Problem4Event", rows[0])
        self.assertIn("오래된 순", out["reply"])

    def test_a_port_in_a_flow_question_keeps_that_port_only(self):
        flows = {"f1": {"name": "vm-a -> 1.1.1.1 [port:123]", "port": {"display": "123"}, "protocol": "UDP"},
                 "f2": {"name": "vm-a -> 2.2.2.2 [port:443]", "port": {"display": "443"}, "protocol": "TCP"}}
        log = []
        transport = appliance(log, search=lambda body: (list(flows), 2), ents=flows)
        cfg = Config(host="ni.example", user="a", password="pw")
        svc = S.NiService(cfg, NiClient(cfg, transport=transport))
        out = run(svc.query("이 VM 통신 중에 443 포트만", name="vm-a"))
        self.assertIn("포트 443 만", out["reply"])
        self.assertIn("[port:443]", out["reply"])
        self.assertNotIn("[port:123]", out["reply"])       # the 159 answer showed the NTP flow on 123
        self.assertIn("[port:443]", run(svc.query("이 VM 통신 중에 443 포트 말고", name="vm-a"))["reply"])   # not cut

    def test_port_of_skips_digits_glued_to_names_and_negations(self):
        # #893 review P1-1.
        for q, names, want in (("web-01 포트 번호 80 통신 보여줘", ("web-01",), "80"), ("ks-dsm-01 포트 443 통신만", (), "443"),
                               ("NI vcf-mcp01 포트 443 통신", (), "443"), ("esx2 포트 443", (), "443"),
                               ("이 VM 통신 중에 443 포트만", (), "443"), ("port 8443 traffic", (), "8443"),
                               ("443번 포트 통신", (), "443"), ("최근 24시간 통신", (), ""), ("443 포트 말고 통신", (), "")):
            with self.subTest(q=q):
                self.assertEqual(S.port_of(q, *names), want)

    def test_a_negated_topic_cuts_nothing(self):
        # #893 review P2-1: "A 말고 / 빼고 / except A" is the one not wanted.
        svc, _ = self.appliance()
        for q in ("NI 포트 다운 말고 다른 문제", "NI 문제 중 포트 다운 빼고", "NI problems except port down"):
            with self.subTest(q=q):
                self.assertNotIn("포트 다운 인 것만", run(svc.query(q))["reply"])

    def test_warning_or_above_is_not_warnings_only(self):
        # #893 review P2-4.
        for q in ("NI 경고 수준 이상 문제", "NI 경고 등급 이상인 문제만", "NI 경고 레벨 이상 문제 보여줘"):
            with self.subTest(q=q):
                self.assertIsNone(S._WARNING_ONLY.search(q))
        self.assertTrue(S._WARNING_ONLY.search("NI 경고 수준 문제만"))

    def test_warnings_only_does_not_claim_the_critical_ones_were_read(self):
        # #893 review P2-5a: 40 warnings, read 30.
        svc, seen = self.appliance(n=40, crit=(), recent=())
        out = run(svc.query("NI 경고 수준 문제만"))
        self.assertFalse(any("CRITICAL" in (b.get("filter") or "") for b in seen))
        self.assertNotIn("심각한 것", out["reply"])

    def test_since_yesterday_runs_to_now_and_yesterday_ends_at_midnight(self):
        # #893 review P2-3 and the end bound (mutant m3).
        svc, _ = self.appliance()
        out = run(svc.query("NI 어제부터 생긴 문제"))
        self.assertIn("Problem40Event", out["reply"])
        self.assertIn("어제부터", out["reply"])
        if time.time() - 3600 >= S.window_of("오늘", 24)[0]:   # between 00:00 and 01:00 an hour ago is yesterday
            out = run(svc.query("NI 어제 생긴 문제 있어?"))
            self.assertNotIn("Problem40Event", out["reply"])     # an hour ago is today, not yesterday

    def test_calendar_days_are_the_users_zone(self):
        # #893 review P2-2: 159 runs on UTC.
        old = os.environ.get("NI_TZ")
        try:
            os.environ["NI_TZ"] = "Asia/Seoul"
            start, end, label, _ = S.window_of("NI 오늘 생긴 문제", 24)
            self.assertIn("KST", label)
            self.assertEqual(_dt_midnight_seoul(end), start)
        finally:
            if old is None:
                os.environ.pop("NI_TZ", None)
            else:
                os.environ["NI_TZ"] = old

    def test_port_down_is_not_transport_node_down(self):
        # #893 review P3-2.
        rx = S._TOPICS[0][1]
        self.assertTrue(rx.search("NSXTLogicalPortOperationalStatusDownEvent"))
        self.assertIsNone(rx.search("NSXTTransportNodeConnectionDownEvent"))
        self.assertIsNone(S._TOPICS[0][0].search("포트 다운그레이드"))

    def test_the_id_only_head_says_it_cannot_filter_before_anything_else(self):
        # #893 review P2-6a.
        svc, _ = self.appliance()
        out = run(svc.query("NI 문제 중에 이 대상 관련된 거", name="ks-nsx9-edge-01"))
        first = out["reply"].splitlines()[0]
        self.assertIn("거를 수 없음", first)
        self.assertNotIn("0건", first)
        self.assertNotIn("조건에 맞는 것이 없습니다", out["reply"])

    def test_oldest_first_reads_past_the_critical_ones(self):
        # #893 review P3-1: the oldest is a warning behind 31 critical ones.
        svc, _ = self.appliance()
        rows = [l for l in run(svc.query("NI 문제 오래된 순으로"))["reply"].splitlines() if l.startswith("| ") and "Event" in l]
        self.assertIn("Problem62Event", rows[0])


def _dt_midnight_seoul(ts):
    import datetime
    from zoneinfo import ZoneInfo
    return int(datetime.datetime.fromtimestamp(ts, ZoneInfo("Asia/Seoul")).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


class TestOperatorRound2Review2(unittest.TestCase):
    """#893 review round 2."""

    appliance = TestOperatorRound2.appliance

    def test_the_negation_a_few_words_on_cuts_nothing(self):
        # P2-A: the neighbours of the tested sentence.
        svc, _ = self.appliance()
        for q in ("NI BGP 관련 문제 말고 다른 거", "NI 포트 다운 문제는 빼고", "NI 포트 다운이 아닌 문제", "NI 포트 다운된 거 말고",
                  "NI BGP 외 문제"):
            with self.subTest(q=q):
                self.assertNotIn("인 것만", run(svc.query(q))["reply"])
        self.assertIn("포트 다운 인 것만", run(svc.query("NI 포트 다운 문제 아닌지 봐줘"))["reply"])   # asks, not negates
        self.assertEqual(S.port_of("포트 443 이 아닌 통신"), "")

    def test_uplink_down_is_a_link_down(self):
        # P2-B.
        rx = next(name_rx for _asked, name_rx, label in S._TOPICS if label == "링크 다운")
        self.assertTrue(rx.search("NSXTEdgeUplinkDownEvent"))
        self.assertTrue(rx.search("PhysicalLinkDownEvent"))

    def test_no_tzdata_keeps_kst_by_a_fixed_offset_and_ni_tz_is_read(self):
        # P2-C and mutant n11.
        from unittest import mock
        with mock.patch.object(S, "ZoneInfo", side_effect=KeyError("no tzdata")):
            self.assertEqual(S._zone().utcoffset(None).total_seconds(), 9 * 3600)
        old = os.environ.get("NI_TZ")
        try:
            os.environ["NI_TZ"] = "UTC"
            self.assertIn("UTC", S.window_of("NI 오늘 생긴 문제", 24)[2])
        finally:
            if old is None:
                os.environ.pop("NI_TZ", None)
            else:
                os.environ["NI_TZ"] = old

    def test_counts_and_ranks_are_no_ports_and_since_yesterday_afternoon(self):
        # P3.
        self.assertEqual(S.port_of("통신 포트 2개 이상인 VM"), "")
        self.assertEqual(S.port_of("상위 10 포트 통신"), "")
        self.assertIsNone(S._WARNING_ONLY.search("NI 경고 수준 넘는 문제"))
        self.assertTrue(S._SINCE_YESTERDAY.search("NI 어제 오후부터 생긴 문제"))

    def test_some_objects_with_ids_are_said_and_a_topic_has_no_critical_note(self):
        # Mutants n9 and n10.
        svc, _ = self.appliance(n=150, crit=range(40), recent=())
        out = run(svc.query("NI 포트 다운 문제"))
        self.assertNotIn("심각한 것", out["reply"])
        ents = {"p0": {"name": "A", "severity": "WARNING", "archived": False, "event_time_epoch_ms": 1764560000000,
                       "anchor_entities": [{"entity_id": "1:2:3"}]},
                "p1": {"name": "B", "severity": "WARNING", "archived": False, "event_time_epoch_ms": 1764560000000,
                       "anchor_entities": [{"entity_id": "x", "entity_name": "web-01"}]}}
        log = []
        transport = appliance(log, search=lambda body: (list(ents), 2), ents=ents)
        cfg = Config(host="ni.example", user="a", password="pw")
        out = run(S.NiService(cfg, NiClient(cfg, transport=transport)).query("NI 문제 중에 이 대상", name="db-01"))
        self.assertIn("일부 대상은 이름 없이 id 로만 와서", out["reply"])


class TestReadOneAtItsTime(unittest.TestCase):
    """159 (12-02 round 3): GET /entities/problems/{id} answered 404 for 17 of 30 warnings; the read takes `time`."""

    def test_the_hits_time_is_sent_and_a_404_at_that_time_is_tried_without_it(self):
        calls = []

        class Client:
            async def get(self, path, params=None):
                calls.append((path, params))
                if params is None and path.endswith("old"):
                    raise S.NiError("get", f"{path}: HTTP 404 -- Not Found", 404)
                if params and path.endswith("gone"):
                    raise S.NiError("get", f"{path}: HTTP 404 -- Not Found", 404)
                return {"name": "x"}

        svc = S.NiService(Config(host="ni.example", user="a", password="pw"), Client())
        run(svc._read_one("ProblemEvent", {"entity_id": "old", "time": 1764560000}))
        self.assertEqual(calls[-1], ("/api/ni/entities/problems/old", {"time": 1764560000}))
        calls.clear()
        run(svc._read_one("ProblemEvent", {"entity_id": "gone", "time": 1764560000}))
        self.assertEqual([c[1] for c in calls], [{"time": 1764560000}, None])     # retried once without time
        calls.clear()
        run(svc._read_one("ProblemEvent", {"entity_id": "x", "time": 0}))
        self.assertEqual(calls, [("/api/ni/entities/problems/x", None)])         # no time, no parameter
        with self.assertRaises(S.NiError):
            run(svc._read_one("ProblemEvent", {"entity_id": "old", "time": 0}))

    def test_the_question_path_sends_the_time_and_only_404_is_retried(self):
        # #895 review P2: through query(), with the hit's time in milliseconds; the GET 404s without `time`.
        ents = {f"w{i}": {"name": f"Warn{i}Event", "severity": "WARNING", "archived": False,
                          "event_time_epoch_ms": 1764560000000 - i} for i in range(3)}
        gets = []

        def handler(req):
            body = json.loads(req.content or b"{}") if req.content else {}
            if req.url.path == "/api/ni/auth/token":
                return httpx.Response(200, json={"token": "t", "expiry": 1764600000000})
            if req.url.path == "/api/ni/search":
                return httpx.Response(200, json={"results": [{"entity_id": k, "entity_type": "ProblemEvent", "time": 1764560000000}
                                                             for k in ents], "total_count": len(ents)})
            if req.url.path in ("/api/ni/entities/fetch", "/api/ni/entities/problems/fetch"):
                return httpx.Response(200, json={"results": [{"entity_id": x["entity_id"]} for x in body.get("entity_ids", [])]})
            if req.method == "GET" and "/entities/problems/" in req.url.path:
                eid = req.url.path.rsplit("/", 1)[-1]
                gets.append((eid, req.url.params.get("time")))
                if eid == "w2":
                    return httpx.Response(500, json={"message": "boom"})
                if req.url.params.get("time") != "1764560000":
                    return httpx.Response(404, json={"message": "Not Found"})
                return httpx.Response(200, json=ents[eid])
            return httpx.Response(404, json={})
        cfg = Config(host="ni.example", user="a", password="pw")
        out = run(S.NiService(cfg, NiClient(cfg, transport=httpx.MockTransport(handler))).query("NI 경고 수준 문제만"))
        self.assertIn("Warn0Event", out["reply"])
        self.assertIn(("w0", "1764560000"), gets)                       # seconds, from a millisecond hit time
        self.assertEqual([g for g in gets if g[0] == "w2"], [("w2", "1764560000")])   # a 500 is not retried
        self.assertIn("1건 오류(마지막:", out["reply"])
        self.assertIn("HTTP 500", out["reply"])

    def test_flows_and_vms_are_read_without_time(self):
        calls = []

        class Client:
            async def get(self, path, params=None):
                calls.append(params)
                return {"name": "x"}
        svc = S.NiService(Config(host="ni.example", user="a", password="pw"), Client())
        run(svc._read_one("Flow", {"entity_id": "f", "time": 1764560000}))
        run(svc._read_one("VirtualMachine", {"entity_id": "v", "time": 1764560000}))
        self.assertEqual(calls, [None, None])            # a flow and a VM: no `time` (#895 review round 2 P3)
