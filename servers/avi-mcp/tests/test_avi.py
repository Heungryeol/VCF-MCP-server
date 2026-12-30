"""Avi server: which kind a sentence asks about, how inventory answers are shaped, sign-in and failures.

The controller is faked with an httpx MockTransport serving inventory answers in the shapes of the Avi
API guide (VsInventory, PoolInventory, ServiceEngineInventory, Alert)."""
import asyncio
import json
import os
import unittest

import httpx

from avi_mcp import service as S
from avi_mcp.api_client import AviClient, version_of
from avi_mcp.config import Config

VS = {"count": 3, "results": [
    {"uuid": "virtualservice-1", "config": {"name": "web-vs", "enabled": True,
                                            "vip": [{"ip_address": {"addr": "10.0.0.10", "type": "V4"}}],
                                            "services": [{"port": 443, "enable_ssl": True}, {"port": 80}],
                                            "pool_ref": "https://ctl/api/pool/pool-1#web-pool"},
     "runtime": {"oper_status": {"state": "OPER_UP"}}, "health_score": {"health_score": 95.0}},
    {"uuid": "virtualservice-2", "config": {"name": "app-vs", "enabled": True, "vip": [],
                                            "services": [{"port": 8443}]},
     "runtime": {"oper_status": {"state": "OPER_DOWN", "reason": ["Pool app-pool down"]},
                 "vip_summary": [{"ip_address": {"addr": "10.0.0.11"}}]},
     "health_score": {"health_score": 0.0}, "pools": [{"ref": "https://ctl/api/pool/pool-2#app-pool"}]},
    {"uuid": "virtualservice-3", "config": {"name": "db-vs", "enabled": False},
     "runtime": {"oper_status": {"state": "OPER_DISABLED"}}, "health_score": {"health_score": 61.5}},
]}
POOL = {"count": 2, "results": [
    {"config": {"name": "web-pool", "servers": [{}, {}]}, "runtime": {"oper_status": {"state": "OPER_UP"},
                                                                      "num_servers": 2, "num_servers_up": 2},
     "health_score": {"health_score": 90}, "virtualservices": ["https://ctl/api/virtualservice/vs-1#web-vs"]},
    {"config": {"name": "app-pool"}, "runtime": {"oper_status": {"state": "OPER_DOWN"}, "num_servers": 3,
                                                 "num_servers_up": 0},
     "health_score": {"health_score": 0}},
]}
SE = {"count": 1, "results": [
    {"config": {"name": "ks-avi-se1", "se_group_ref": "https://ctl/api/serviceenginegroup/g#Default-Group"},
     "runtime": {"oper_status": {"state": "OPER_UP"}, "se_connected": True, "version": "31.1.1(9122) 2024-08-12"},
     "health_score": {"health_score": 100}}]}
ALERT = {"count": 2, "results": [
    {"timestamp": 1764560000.0, "level": "ALERT_HIGH", "obj_name": "app-vs", "summary": "Virtual Service is down"},
    {"timestamp": 1764550000.0, "level": "ALERT_LOW", "obj_name": "ks-avi-se1", "summary": "SE heartbeat delayed"}]}
ANSWERS = {"/api/virtualservice-inventory": VS, "/api/pool-inventory": POOL,
           "/api/serviceengine-inventory": SE, "/api/alert": ALERT}


def controller(log, login_status=200, expire_once=False, answers=None):
    state = {"expired": expire_once}

    def handle(req: httpx.Request) -> httpx.Response:
        log.append((req.method, req.url.path, dict(req.headers), str(req.url.query, "ascii")))
        if req.url.path == "/login":
            if login_status != 200:
                return httpx.Response(login_status, json={"error": "Invalid credentials"})
            return httpx.Response(200, json={"version": {"Version": "31.1.1"}},
                                  headers={"set-cookie": "sessionid=abc; Path=/"})
        if state["expired"]:
            state["expired"] = False
            return httpx.Response(401, json={"detail": "expired"})
        if req.method != "GET":
            return httpx.Response(405)
        got = (answers or ANSWERS).get(req.url.path, {"count": 0, "results": []})
        return httpx.Response(200, json=got(req) if callable(got) else got)
    return httpx.MockTransport(handle)


def paged(total, down_at=()):
    """A controller with `total` VSs, 200 a page, the ones at `down_at` (0-based) DOWN."""
    def page(req):
        n = int(req.url.params.get("page", "1"))
        size = int(req.url.params.get("page_size", "200"))
        start = (n - 1) * size
        rows = [{"config": {"name": f"vs-{i}"}, "health_score": {"health_score": 90},
                 "runtime": {"oper_status": {"state": "OPER_DOWN" if i in down_at else "OPER_UP"}}}
                for i in range(start, min(total, start + size))]
        return {"count": total, "results": rows, "next": "x" if start + size < total else None}
    return page


def service(log=None, **kw):
    cfg = Config(host="ctl.example", user="ro", password="pw")
    client = AviClient(cfg, transport=controller(log if log is not None else [], **kw))
    return S.AviService(cfg, client)


def run(coro):
    return asyncio.run(coro)


# The answer carries the table only (no JSON copy of the rows, #881 P1-3); the assertions below read the rows the
# service keeps. TestWire checks the real answer has no "rows".
_real_query = S.AviService.query


async def _query_with_rows(self, *a, **k):
    out = await _real_query(self, *a, **k)
    return dict(out, rows=self.last_rows) if "reply" in out and "error" not in out and out.get("kind") != "out_of_scope" else out


S.AviService.query = _query_with_rows


class TestWire(unittest.TestCase):
    def test_no_json_copy_of_the_table_and_the_notes_survive_the_cap(self):
        svc = service(answers={"/api/virtualservice-inventory": paged(1300, down_at=(5,))})
        out = run(_real_query(svc, "VS 목록"))
        self.assertNotIn("rows", out)
        self.assertLessEqual(len(out["reply"]), svc.config.max_response_chars)
        self.assertIn("전체 1300개 중 1000개만 읽었습니다", out["reply"])
        self.assertIn("줄였습니다", out["reply"])
        import json as _json
        self.assertLessEqual(len(_json.dumps(out, ensure_ascii=False, indent=2)), svc.config.max_response_chars)

    def test_alerts_head_matches_the_table_and_the_tenant_line_survives(self):
        many = {"count": 100, "results": [{"timestamp": 1764560000.0 - i, "level": "ALERT_MEDIUM", "obj_name": f"vs-{i}",
                                           "summary": "a fairly long alert summary line that takes room " * 3} for i in range(100)]}
        svc = service(answers={"/api/alert": many})
        svc.config.tenant = "t1"
        out = run(_real_query(svc, "Avi 알림"))
        import json as _json
        self.assertLessEqual(len(_json.dumps(out, ensure_ascii=False, indent=2)), svc.config.max_response_chars)
        self.assertIn(f"Avi 알림 최근 {out['shown']}건", out["reply"])
        self.assertIn(f"…외 {100 - out['shown']}건은 줄였습니다", out["reply"])
        self.assertIn("(테넌트 t1 기준)", out["reply"])

    def test_a_huge_name_cannot_hold_the_answer_over_the_cap(self):
        huge = {"count": 1, "results": [{"config": {"name": "x" * 3000}, "runtime": {"oper_status": {"state": "OPER_UP"}}}]}
        out = run(_real_query(service(answers={"/api/virtualservice-inventory": huge}), "VS 목록"))
        self.assertLessEqual(len(out["reply"]), 2800)
        out = run(_real_query(service(), "VS 목록", name="y" * 3000))
        self.assertLessEqual(len(out["reply"]), 2800)


class TestKind(unittest.TestCase):
    def test_each_kind_in_korean_and_english(self):
        cases = {
            "alert": ["Avi 알림 보여줘", "avi 알람 있어?", "show Avi alerts", "web-vs 관련 경보", "any Avi alarms"],
            "serviceengine": ["서비스 엔진 상태", "서비스엔진 목록", "SE 상태 알려줘", "show service engines",
                              "Avi SE 다운된 거 있어?", "SE 그룹별 엔진"],
            "pool": ["풀 상태 보여줘", "app-pool 멤버 상태", "pool members down?", "show the pools", "백엔드 서버 상태",
                     "풀 서버 몇 대 살아있어?", "풀별 헬스", "app-pool 풀이 다운이야", "풀목록"],
            "virtualservice": ["가상 서비스 목록", "VS 상태 알려줘", "VIP 보여줘", "show the virtual services",
                               "Avi 헬스 점수 낮은 거", "web-vs 상태", "avi 상태 어때?"],
        }
        for kind, sentences in cases.items():
            for q in sentences:
                with self.subTest(q=q):
                    self.assertEqual(S.kind_of(q), kind)

    def test_the_verb_pul_is_not_a_pool(self):
        # 풀다 ("풀어줘", "풀려", "풀었") is no pool: these stay virtual-service questions.
        for q in ("VS 다운 원인 풀어줘", "장애가 풀렸어?", "web-vs 문제 풀었어?", "다운 풀리면 알려줘", "문제 풀이 방법"):
            with self.subTest(q=q):
                self.assertNotEqual(S.kind_of(q), "pool")

    def test_se_inside_a_word_is_no_service_engine(self):
        for q in ("show the vs list", "reserved VIPs", "close-vs 상태", "base-vs 헬스", "web-se-vs 상태", "vs se1 상태",
                  "다른 엔진 있어?"):
            with self.subTest(q=q):
                self.assertNotEqual(S.kind_of(q), "serviceengine")


class TestRealShapes(unittest.TestCase):
    # Shapes read from the 159 lab controller (32.1.3, 12-01), names generalised.
    def test_service_engine_management_ip_and_power(self):
        row = S.se_row({"config": {"name": "se-a", "mgmt_ip_address": {"addr": "10.0.0.18", "type": "V4"},
                                   "se_group_ref": "https://ctl/api/serviceenginegroup/g#Default-Group"},
                        "runtime": {"power_state": "SE_POWER_ON", "se_connected": True,
                                    "oper_status": {"state": "OPER_UP", "reason": ["Service Engine connected to controller"]},
                                    "version": "32.1.3(9105) 2026-08-05 11:00:09 UTC"},
                        "health_score": {"health_score": 100.0}})
        self.assertEqual((row["mgmt_ip"], row["power"], row["version"], row["group"]), ("10.0.0.18", "ON", "32.1.3", "Default-Group"))

    def test_alert_text_comes_from_its_event(self):
        row = S.alert_row({"level": "ALERT_MEDIUM", "timestamp": 1796109961.0, "obj_name": "Eval",
                           "summary": "System-Controller-Alert System Alert Triggered",
                           "events": [{"event_id": "LICENSE_EXPIRY", "event_description": "'License expiry notification.'"}]})
        self.assertEqual(row["summary"], "License expiry notification. (LICENSE_EXPIRY)")
        self.assertEqual(S.alert_row({"summary": "VS down"})["summary"], "VS down")

    def test_vs_with_pool_refs_as_paths_and_vip_summary_list(self):
        row = S.vs_row({"config": {"name": "kube-apiserver-lb-svc", "services": [{"port": 443}, {"port": 6443}],
                                   "vip": [{"ip_address": {"addr": "192.0.2.3", "type": "V4"}}]},
                        "runtime": {"oper_status": {"state": "OPER_UP"}, "vip_summary": [{"ip_address": {"addr": "192.0.2.3"}}]},
                        "pools": ["/api/pool/pool-1#kube-apiserver-TCP--443", "/api/pool/pool-2#kube-apiserver-TCP--6443"],
                        "health_score": {"health_score": 100.0}})
        self.assertEqual((row["vip"], row["ports"], row["pool"]), ("192.0.2.3", "443,6443", "kube-apiserver-TCP--443, kube-apiserver-TCP--6443"))


class TestScope(unittest.TestCase):
    def test_what_this_server_cannot_read_is_said_not_answered_with_a_table(self):
        # #878 review P2: these came back as a VS table.
        for q in ("헬스 모니터 목록 보여줘", "health monitor 설정 확인", "SSL 인증서 만료 VS", "GSLB 서비스 상태", "WAF 정책 보여줘",
                  "Avi Controller 클러스터 상태", "VS 트래픽 많은 순", "알림 설정 어떻게 해?", "alert config 확인",
                  "VS 만들어줘", "web-vs 삭제해", "알림 규칙 보여줘"):
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q), "out_of_scope")
                out = run(service().query(q))
                self.assertNotIn("rows", out)
                self.assertIn("지어내지 않습니다", out["reply"])

    def test_how_is_it_is_a_state_question(self):
        for q, kind in (("VS 상태 어떻게 돼?", "virtualservice"), ("풀 상태 어때?", "pool"), ("SE 어떻게 되어 있어?", "serviceengine"),
                        ("응답 없는 VS", "virtualservice"), ("설정된 VIP 보여줘", "virtualservice")):
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q), kind)
        self.assertEqual(S.kind_of("VS 어떻게 만들어?"), "out_of_scope")

    def test_a_login_failure_alert_is_still_an_alert(self):
        self.assertEqual(S.kind_of("Avi 로그인 실패 알림"), "alert")


class TestAnswers(unittest.TestCase):
    def test_virtual_services_list_with_state_vip_and_the_ones_not_up_first(self):
        out = run(service().query("Avi 가상 서비스 목록"))
        self.assertEqual(out["kind"], "virtualservice")
        self.assertEqual(out["count"], 3)
        self.assertIn("UP 아님 2개", out["reply"])
        self.assertEqual([r["name"] for r in out["rows"]], ["app-vs", "db-vs", "web-vs"])
        web = out["rows"][2]
        self.assertEqual((web["vip"], web["ports"], web["pool"], web["health"]), ("10.0.0.10", "443/ssl,80", "web-pool", 95.0))
        # A shared VIP is read from the runtime summary.
        self.assertEqual(out["rows"][0]["vip"], "10.0.0.11")
        self.assertIn("app-vs: Pool app-pool down", out["reply"])

    def test_down_filter_and_health_sort(self):
        out = run(service().query("다운된 VS 있어?"))
        self.assertEqual([r["name"] for r in out["rows"]], ["app-vs", "db-vs"])
        self.assertIn("UP 이 아닌 것만", out["reply"])
        out = run(service().query("show Avi health scores"))
        self.assertEqual([r["health"] for r in out["rows"]], [0.0, 61.5, 95.0])

    def test_negated_problem_words_ask_for_the_healthy_ones(self):
        # #878 review P2: "문제 없는" listed only the ones NOT up.
        for q in ("문제 없는 VS 목록", "문제없는 가상서비스 있어?", "다운 아닌 VS 보여줘", "장애 없는 VS만", "VS with no problems"):
            with self.subTest(q=q):
                out = run(service().query(q))
                self.assertEqual([r["name"] for r in out["rows"]], ["web-vs"])
                self.assertIn("UP 인 것만", out["reply"])

    def test_a_question_whether_there_are_problems_shows_them(self):
        # Round 2 P1: "문제 없어?" hid the DOWN VSs and said "모두 UP".
        for q in ("VS 문제 없어?", "Avi VS 장애 없지?", "다운 없어?", "에러 없어?", "not healthy VS", "장애는 없는데 비활성 VS 있어?", "이상 없는지 확인", "문제 없나요?", "문제 없는지 봐줘", "에러 없는 거 맞아?",
                  "문제 없는 VS 중 다운된 거"):
            with self.subTest(q=q):
                out = run(service().query(q))
                self.assertEqual([r["name"] for r in out["rows"]], ["app-vs", "db-vs"])
                self.assertNotIn("모두 UP", out["reply"])

    def test_the_healthy_list_says_what_it_left_out(self):
        out = run(service().query("문제 없는 VS 목록"))
        self.assertIn("UP 1개 — UP 아님 2개는 뺐습니다", out["reply"])
        self.assertNotIn("모두 UP", out["reply"])

    def test_an_alert_cause_question_still_shows_the_alerts(self):
        out = run(service().query("알림 왜 떴어 어떻게 해결해?"))
        self.assertEqual(out["kind"], "alert")
        self.assertIn("해결 방법은 이 서버가 답하지 않음", out["reply"])
        self.assertEqual(S.kind_of("카탈로그 VS 상태"), "virtualservice")

    def test_not_up_words_and_their_look_alikes(self):
        for q in ("VS 안돼", "VS 안 된 거", "실패한 VS", "비활성 VS", "VS shutdown 됐어?"):
            with self.subTest(q=q):
                self.assertTrue(S._NOT_UP.search(q))
        # "이상" is also "or more": only "이상 있/없/여부" is a fault word.
        for q in ("VS failover 상태", "web-vs 다운로드 속도", "컨트롤러 다운그레이드", "헬스 80 이상 VS", "3개 이상 풀"):
            with self.subTest(q=q):
                self.assertFalse(S._NOT_UP.search(q))

    def test_a_health_threshold_filters_the_score(self):
        # P3 after #878: "헬스 80 이상" sorted every VS; the number is a filter. 95.0 / 0.0 / 61.5 in the fixture.
        for q, names in (("헬스 80 이상 VS", ["web-vs"]), ("헬스 점수 60 미만 가상 서비스", ["app-vs"]),
                         ("헬스가 70 안 되는 VS", ["app-vs", "db-vs"]), ("health below 70", ["app-vs", "db-vs"]),
                         ("VS health score at least 61.5", ["web-vs", "db-vs"]), ("점수 95 초과", []),
                         ("헬스 61.5 이하 VS", ["app-vs", "db-vs"]), ("헬스 50보다 높은 VS", ["web-vs", "db-vs"])):
            with self.subTest(q=q):
                out = run(service().query(q))
                self.assertEqual([r["name"] for r in out["rows"]], names)
                self.assertRegex(out["reply"], r"헬스 [\d.]+ (이상|이하|미만|초과)만")
                self.assertNotIn("UP 이 아닌 것만", out["reply"])
        # #888 review: negation, both ends, the number before the word, %, 점대.
        for q, names in (("헬스 80 이상 아닌 VS", ["app-vs", "db-vs"]), ("헬스 80 이상이 아닌 VS", ["app-vs", "db-vs"]),
                         ("헬스 70 넘지 않는 VS", ["app-vs", "db-vs"]), ("헬스 50 이상 80 미만 VS", ["db-vs"]),
                         ("헬스 50~80 VS", ["db-vs"]), ("80 이상 헬스 VS", ["web-vs"]), ("헬스 80% 이상 VS", ["web-vs"]),
                         ("헬스 60점대 VS", ["db-vs"]), ("80점 이상인 헬스 VS", ["web-vs"])):
            with self.subTest(q=q):
                self.assertEqual([r["name"] for r in run(service().query(q))["rows"]], names)
        self.assertIn("헬스 50 이상 · 80 미만만", run(service().query("헬스 50 이상 80 미만 VS"))["reply"])
        # Round 2: "이상 안 되는" / "이상 아님" turn the side; a rank or a change is no range; heartbeat is an alert.
        for q, names in (("헬스 80 이상 안 되는 VS", ["app-vs", "db-vs"]), ("헬스 80 이상 안 돼?", ["app-vs", "db-vs"]),
                         ("헬스 점수 90 이상 아님", ["app-vs", "db-vs"])):
            with self.subTest(q=q):
                out = run(service().query(q))
                self.assertEqual([r["name"] for r in out["rows"]], names)
                self.assertNotIn("UP 이 아닌 것만", out["reply"])
        for q in ("헬스 1-3위 VS", "헬스 점수 1~5위", "헬스 80에서 50으로 떨어진 VS"):
            with self.subTest(q=q):
                self.assertEqual(S.health_conditions(q), ([], []))
        self.assertEqual(S.kind_of("heartbeat 지연된 SE"), "alert")
        self.assertEqual(S.health_threshold("헬스 70 이상인지"), (">=", 70.0))      # a question about the same side
        self.assertIsNone(S.health_threshold("헬스 150 이상"))            # not a score
        self.assertIsNone(S.health_threshold("3개 이상 풀"))

    def test_weird_and_unresponsive_are_not_up(self):
        for q in ("이상한 VS 있어?", "VS 상태가 이상해", "응답 없는 VS", "응답이 없는 가상 서비스", "응답 안 하는 VS",
                  "VS not responding", "unresponsive virtual services"):
            with self.subTest(q=q):
                out = run(service().query(q))
                self.assertEqual([r["name"] for r in out["rows"]], ["app-vs", "db-vs"])
        self.assertIn("헬스 70 미만 VS", run(service().query("이상한 VS 있어?"))["reply"])
        self.assertEqual(S.kind_of("응답 시간 느린 VS"), "out_of_scope")        # latency stays out of reach
        for q in ("이상하게 느린 VS", "VS 이상하게 응답 느려", "slow virtual services"):    # #888 P3-1
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q), "out_of_scope")

    def test_what_the_159_operator_run_asked(self):
        # 12-02 operator run on 159: a VIP named was ignored, a heartbeat question listed licence alerts, no answer carried
        # follow-up questions, and "최근 24건 (최근 24건 중)" said the number twice.
        out = run(service().query("VIP 10.0.0.10 인 가상 서비스는?"))
        self.assertEqual([r["name"] for r in out["rows"]], ["web-vs"])
        self.assertIn("VIP 10.0.0.10 인 것만", out["reply"])
        self.assertEqual(run(service().query("VIP 10.0.0.99 인 VS")) ["rows"], [])
        for q in ("Avi 가상 서비스 목록 보여줘", "Avi 풀 목록", "Avi 서비스 엔진 목록", "Avi 알림 보여줘", "Avi 인증서 만료일"):
            with self.subTest(q=q):
                out = run(service().query(q))
                self.assertTrue(out["next"])
                for chip in out["next"]:
                    self.assertIn("Avi", chip)
                    self.assertNotEqual(S.kind_of(chip), "out_of_scope")
        self.assertNotIn("Avi 다운된 가상 서비스 있어?", run(service().query("다운된 VS 있어?"))["next"])
        alerts = run(service().query("Avi 알림 보여줘"))
        self.assertNotRegex(alerts["reply"].splitlines()[0], r"최근 \d+건 \(최근 \d+건 중\)") if len(alerts["rows"]) == alerts["read"] else None
        # #892 review: an address inside a name or after a version is no VIP; a VS whose VIP is unknown is counted.
        self.assertNotIn("VIP", run(service().query("vs-10.1.1.1 상태"))["reply"].splitlines()[0])
        self.assertNotIn("VIP 1.2.3.4", run(service().query("Avi 버전 1.2.3.4 VS"))["reply"])
        self.assertIn("VIP 를 읽지 못한 1개는 비교하지 못함", run(service().query("VIP 10.0.0.12 VS"))["reply"])
        self.assertEqual(S.kind_of("SE heartbeat 상태 보여줘"), "serviceengine")
        self.assertEqual(S.kind_of("하트비트 끊긴 SE 있어?"), "alert")
        for q in ("heartbeat 장애 난 SE", "heartbeat 오류 SE", "heartbeat 문제 있는 SE", "SE heartbeat timeout", "SE heartbeat 상태 이상해"):
            with self.subTest(q=q):                                     # #892 round 2 P2-A
                self.assertEqual(S.kind_of(q), "alert")
        self.assertEqual(S.kind_of("heartbeat status of SEs"), "serviceengine")
        self.assertEqual(S.kind_of("heartbeat status"), "serviceengine")
        self.assertEqual(S.kind_of("하트비트 상태"), "serviceengine")
        hb = run(service().query("SE heartbeat 알림 있어?"))
        self.assertIn("heartbeat 관련만", hb["reply"])
        self.assertTrue(all("heartbeat" in r["summary"].lower() for r in hb["rows"]))

    def test_highest_health_first_when_asked(self):
        out = run(service().query("헬스 점수 높은 순"))
        self.assertEqual([r["health"] for r in out["rows"]], [95.0, 61.5, 0.0])
        self.assertIn("헬스 높은 순", out["reply"])

    def test_severe_alerts_only(self):
        out = run(service().query("심각한 Avi 알림"))
        self.assertEqual([r["level"] for r in out["rows"]], ["높음"])
        self.assertIn("수준 높음만", out["reply"])

    def test_alert_time_carries_its_zone(self):
        out = run(service().query("Avi 알림"))
        self.assertRegex(out["rows"][0]["time"], r"^\d\d-\d\d \d\d:\d\d \S+")

    def test_object_refs_and_a_single_vip_summary(self):
        # #878 review P2: VsRefs / PoolRefs are objects with a uuid; vip_summary may be one object.
        row = S.pool_row({"config": {"name": "p"}, "runtime": {}, "virtualservices": [{"uuid": "virtualservice-9"},
                                                                                       {"uuid": "virtualservice-8", "name": "b-vs"}]})
        self.assertEqual(row["vs"], "virtualservice-9, b-vs")
        row = S.vs_row({"config": {"name": "v"}, "runtime": {"vip_summary": {"ip_address": {"addr": "10.1.1.1"}}},
                        "pools": [{"uuid": "pool-1"}]})
        self.assertEqual((row["vip"], row["pool"]), ("10.1.1.1", "pool-1"))

    def test_name_filter(self):
        log = []
        out = run(service(log).query("상태 알려줘", name="WEB"))
        self.assertEqual([r["name"] for r in out["rows"]], ["web-vs"])
        self.assertIn("모두 UP", out["reply"])
        # The controller filters the name, so a VS past the first page is found (#878 review P1).
        self.assertIn("name.icontains=WEB", log[1][3])
        out = run(service().query("상태 알려줘", name="nothing-like-this"))
        self.assertNotIn("모두 UP", out["reply"])
        self.assertIn("조건에 맞는 것이 없습니다", out["reply"])

    def test_pools_servers_up_over_total(self):
        out = run(service().query("풀 상태"))
        self.assertEqual({r["name"]: r["servers_up"] for r in out["rows"]}, {"app-pool": "0/3", "web-pool": "2/2"})
        self.assertEqual(out["rows"][1]["vs"], "web-vs")

    def test_service_engines(self):
        out = run(service().query("서비스 엔진 상태"))
        row = out["rows"][0]
        self.assertEqual((row["name"], row["connected"], row["group"], row["version"]),
                         ("ks-avi-se1", True, "Default-Group", "31.1.1"))
        self.assertIn("| 예 |", out["reply"])

    def test_alerts_newest_first_with_level_in_korean(self):
        out = run(service().query("Avi 알림"))
        self.assertEqual([r["level"] for r in out["rows"]], ["높음", "낮음"])
        self.assertIn("Virtual Service is down", out["reply"])

    def test_the_answer_respects_the_response_cap(self):
        svc = service()
        svc.config.max_response_chars = 200
        out = run(svc.query("가상 서비스 목록"))
        self.assertLessEqual(len(out["reply"]), 200 + 20)


class TestPaging(unittest.TestCase):
    # #878 review P1: past 200 objects the count, "모두 UP" and "없습니다" were wrong.
    def test_every_page_is_read_up_to_the_cap(self):
        svc = service(answers={"/api/virtualservice-inventory": paged(350, down_at=(300,))})
        out = run(svc.query("다운된 VS"))
        self.assertEqual([r["name"] for r in out["rows"]], ["vs-300"])
        out = run(svc.query("VS 목록"))
        self.assertEqual((out["count"], out["read"]), (350, 350))
        self.assertIn("가상 서비스 350개 — UP 아님 1개", out["reply"])
        self.assertNotIn("partial", out)

    def test_past_the_cap_the_answer_says_it_read_only_part(self):
        svc = service(answers={"/api/virtualservice-inventory": paged(1300, down_at=(1200,))})
        out = run(svc.query("VS 목록"))
        self.assertTrue(out["partial"])
        self.assertEqual((out["count"], out["read"]), (1300, 1000))
        self.assertNotIn("모두 UP", out["reply"])
        self.assertIn("전체 1300개 중 1000개만 읽었습니다", out["reply"])
        out = run(svc.query("다운된 VS"))
        self.assertIn("읽은 범위에서 조건에 맞는 것이 없습니다", out["reply"])


class TestClient(unittest.TestCase):
    def test_sign_in_reads_the_version_and_sends_it_with_the_tenant(self):
        log = []
        run(service(log).query("VS 목록"))
        self.assertEqual(log[0][:2], ("POST", "/login"))
        method, path, headers, _q = log[1]
        self.assertEqual((method, path), ("GET", "/api/virtualservice-inventory"))
        self.assertEqual(headers.get("x-avi-version"), "31.1.1")
        self.assertEqual(headers.get("x-avi-tenant"), "admin")
        # Read-only: the sign-in is the only call that is not a GET.
        self.assertEqual({m for m, _p, _h, _q in log[1:]}, {"GET"})

    def test_a_set_version_wins_over_the_controllers(self):
        cfg = Config(host="ctl", user="u", password="p", api_version="22.1.3")
        log = []
        svc = S.AviService(cfg, AviClient(cfg, transport=controller(log)))
        run(svc.query("VS"))
        self.assertEqual(log[1][2].get("x-avi-version"), "22.1.3")

    def test_an_expired_session_signs_in_once_more(self):
        log = []
        out = run(service(log, expire_once=True).query("VS 목록"))
        self.assertEqual(out["count"], 3)
        self.assertEqual([p for _m, p, _h, _q in log], ["/login", "/api/virtualservice-inventory", "/login",
                                                    "/api/virtualservice-inventory"])

    def test_a_wrong_password_is_said_and_nothing_is_made_up(self):
        out = run(service(login_status=401).query("VS 목록"))
        self.assertEqual(out["error"], "avi_login")
        self.assertIn("로그인하지 못했습니다", out["reply"])
        self.assertNotIn("rows", out)

    def test_version_of(self):
        self.assertEqual(version_of({"version": {"Version": "32.1.3", "build": 1}}), "32.1.3")
        self.assertEqual(version_of({}), "")

    def test_the_password_is_not_in_the_config_repr(self):
        self.assertNotIn("s3cret", repr(Config(host="h", user="u", password="s3cret")))


class TestConfig(unittest.TestCase):
    def test_from_env_and_validate(self):
        keys = ("AVI_HOST", "AVI_USER", "AVI_PASSWORD", "AVI_TENANT", "AVI_MAX_ROWS")
        saved = {k: os.environ.get(k) for k in keys}
        try:
            for k in keys:
                os.environ.pop(k, None)
            self.assertEqual(len(Config.from_env().validate()), 2)
            os.environ.update({"AVI_HOST": "ctl", "AVI_USER": "u", "AVI_PASSWORD": "p", "AVI_MAX_ROWS": "1"})
            cfg = Config.from_env()
            self.assertEqual((cfg.validate(), cfg.tenant, cfg.max_rows), ([], "admin", 5))
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


class TestServer(unittest.TestCase):
    def test_tools_and_prefix(self):
        from avi_mcp import server
        cfg = Config(host="ctl", user="u", password="p")
        mcp = server.build_server(cfg, server.load_index(cfg), AviClient(cfg, transport=controller([])))
        names = sorted(t.name for t in asyncio.run(mcp.get_tools()).values()) if hasattr(mcp, "get_tools") else []
        self.assertTrue(all(n.startswith("avi_") for n in names))
        self.assertIn("avi_query", names)
        self.assertEqual(server.load_index(cfg).stats(), {"index": "none"})


class TestOneObjectAskedByItsNameAlone(unittest.TestCase):
    """12-28, fourth batch: with no `name` from the model, "web-vs 점검해줘" and "web-vs 다운됐어?" listed every service."""

    @staticmethod
    def two(log=None):
        second = dict(VS["results"][0], uuid="virtualservice-9", config=dict(VS["results"][0]["config"], name="web-vs-2"),
                      runtime={"oper_status": {"state": "OPER_DOWN"}})

        def by_name(answer):
            def give(req):
                word = req.url.params.get("name.icontains", "").lower()
                rows = [r for r in answer["results"] if word in r["config"]["name"].lower()]
                return {"count": len(rows), "results": rows}
            return give
        answers = dict(ANSWERS, **{"/api/virtualservice-inventory": by_name({"results": VS["results"] + [second]}),
                                   "/api/pool-inventory": by_name(POOL), "/api/serviceengine-inventory": by_name(SE)})
        return service(log, answers=answers)

    def test_the_check(self):
        for q in ("web-vs 점검해줘", "Avi web-vs 점검해줘", "web-vs 상태 점검"):
            out = run(self.two().query(q))
            self.assertEqual(out["kind"], "check", q)
            self.assertNotIn("web-vs-2", out["reply"], q)

    def test_its_state(self):
        for q in ("web-vs 괜찮아?", "web-vs 다운됐어?", "web-vs 정상이야?", "web-vs 문제 없어?"):
            out = run(self.two().query(q))
            self.assertEqual([r["name"] for r in out["rows"]], ["web-vs"], q)
            self.assertIn("모두 UP", out["reply"], q)
        self.assertEqual([(r["name"], r["state"]) for r in run(self.two().query("app-vs 다운됐어?"))["rows"]], [("app-vs", "DOWN")])
        for q, kind in (("web-pool 괜찮아?", "pool"), ("ks-avi-se1 점검해줘", "serviceengine")):
            out = run(self.two().query(q))
            self.assertEqual((out["kind"], len(out["rows"])), (kind, 1), q)

    def test_its_state_and_the_check_in_other_words(self):
        # "web-vs 이상 없어?" was answered with app-vs, the one that is down (12-29).
        for q in ("web-vs 이상 없어?", "web-vs 이상 있어?", "web-vs 이상한 거 없어?", "web-vs 장애 있어?", "web-vs 잘 되고 있어?", "web-vs 잘 돌아가?", "web-vs 정상 동작 중이야?", "web-vs 좀 봐줘",
                  "Avi web-vs 괜찮은지 봐줘", "지금 web-vs 괜찮아?", "WEB-VS 이상 없어?", "web-vs ok?"):
            self.assertEqual([r["name"] for r in run(self.two().query(q))["rows"]], ["web-vs"], q)
        # Two names that differ in case only: the one written as asked, both where neither is.
        rows = [dict(VS["results"][0], uuid=f"virtualservice-{k}", config=dict(VS["results"][0]["config"], name=n)) for k, n in enumerate(("Web-VS", "web-vs"))]
        for name, want in (("web-vs", ["web-vs"]), ("Web-VS", ["Web-VS"]), ("WEB-VS", ["Web-VS", "web-vs"])):
            out = run(service(answers=dict(ANSWERS, **{"/api/virtualservice-inventory": {"count": 2, "results": rows}})).query(f"{name} 이상 없어?"))
            self.assertEqual(sorted(r["name"] for r in out["rows"]), want, name)
        for q in ("web-vs 한번 점검해줘", "web-vs 점검 부탁드려요", "web-vs 점검해 주실래요?"):
            self.assertEqual(run(self.two().query(q))["kind"], "check", q)
        for q, n in (("이상 없는 VS", 1), ("이상 있는 VS 있어?", 3), ("web-vs 말고 이상 없어?", 3), ("web-vs 이상 있으면 어떻게 돼?", 3)):
            self.assertEqual(len(run(self.two().query(q))["rows"]), n, q)

    def test_a_name_no_object_has_is_said(self):
        for q in ("zz-vs 점검해줘", "zz-vs 다운됐어?"):
            out = run(self.two().query(q))
            self.assertIn("'zz-vs' 이름이 든 가상 서비스·풀·서비스 엔진은", out["reply"], q)
            self.assertEqual(len(out["rows"]), 4, q)

    def test_other_sentences_are_as_they_were(self):
        for q, n in (("VS 괜찮아?", 4), ("다운된 VS 있어?", 3), ("web-v 다운됐어?", 3), ("web-vs 점검 말고 목록", 4), ("web-vs 이랑 app-vs 괜찮아?", 4),
                     ("web-vs 왜 다운됐어?", 3), ("문제 없는 VS", 1)):
            self.assertEqual(len(run(self.two().query(q))["rows"]), n, q)

    def test_the_severe_alerts_left_out(self):
        for q in ("심각한 알림 뺀 알림", "심각한 알림 없이 알림 보여줘", "심각한 거 뺀 알림"):
            out = run(service().query(q))
            self.assertEqual([r["level"] for r in out["rows"]], ["낮음"], q)
            self.assertIn("수준 높음 빼고", out["reply"], q)
        for q in ("심각한 알림", "심각한 알림 없어?", "심각한 알림 빼지 말고 알림"):
            self.assertEqual([r["level"] for r in run(service().query(q))["rows"]], ["높음"], q)
        self.assertEqual([r["level"] for r in run(service().query("heartbeat 뺀 알림"))["rows"]], ["높음"])
        self.assertEqual(len(run(service().query("라이선스 알림 뺀 알림"))["rows"]), 2)


class TestSweep1229(unittest.TestCase):
    """159, 12-29 (#1195): the state of now read as yesterday's, and the controller's own questions answered with the service list."""

    def ask(self, q, name="", **kw):
        return run(_real_query(service(**kw), q, name))

    def test_a_past_period_is_said_before_the_state_of_now(self):
        up = {"/api/virtualservice-inventory": {"count": 1, "results": [VS["results"][0]]}}
        for q, said in (("어제 VS 다운된 적 있어?", "어제의 상태는"), ("지난주에 VS 장애 있었어?", "지난주의 상태는"), ("VS 다운 이력 보여줘", "지난 상태의 이력은"),
                        ("최근 24시간 다운된 VS 있어?", "최근 24시간의 상태는"), ("다운된 적 있는 가상 서비스", "지난 상태의 이력은")):
            out = self.ask(q, answers=up)
            self.assertTrue(out["reply"].startswith("지금 상태만 읽습니다 — " + said), out["reply"][:80])
            self.assertIn("지금은 조건에 맞는 것이 없습니다", out["reply"], q)
            self.assertTrue(out["next"][0].endswith("Avi 알림 보여줘"), q)
        self.assertIn("지금 상태만", self.ask("어제 다운된 풀 있어?")["reply"])
        for q in ("VS 목록", "다운된 VS 있어?", "지금 VS 상태", "어제 Avi 알림", "최근 Avi 알림", "history-vs 상태", "적은 VS 있어?",
                  "어제 추가한 web-vs 지금 상태", "지난주에 만든 VS 현재 상태", "지난번에 본 VS 다시", "어제 만든 VS 목록"):
            self.assertNotIn("지금 상태만", self.ask(q)["reply"], q)

    def test_the_controller_is_no_service_list(self):
        for q in ("Avi 버전 뭐야?", "Avi 컨트롤러 버전이랑 클러스터 상태", "Avi controller version"):
            self.assertIn("Avi Controller 버전은 31.1.1 입니다", self.ask(q)["reply"], q)
        self.assertIn("노드·클러스터 상태는 이 서버가 읽지 않습니다", self.ask("Avi 컨트롤러 버전이랑 클러스터 상태")["reply"])
        for q, said in (("Avi 컨트롤러 상태", "노드·클러스터 상태는"), ("Avi 마지막 백업 언제야?", "백업 시각과 설정은"), ("어제 Avi 이벤트", "이벤트 로그는")):
            out = self.ask(q)
            self.assertIn(said, out["reply"], q)
            self.assertEqual(out["kind"], "out_of_scope", q)
        self.assertEqual(self.ask("Avi 버전 뭐야?", login_status=401)["error"], "avi_login")
        for q in ("web-vs 버전", "HTTP 버전", "HTTP 버전 뭐야?", "TLS 버전 확인", "Avi 버전 31.1.1.0 접속"):
            self.assertNotIn("Avi Controller 버전", self.ask(q)["reply"], q)
        out = self.ask("web-vs 이벤트 보여줘")                     # its row stays, with what is not read
        self.assertIn("이벤트 로그는 이 서버가 읽지 않습니다", out["reply"])
        self.assertIn("| web-vs |", out["reply"])
        for q, kind in (("SE 버전 알려줘", "serviceengine"), ("backup-vs 상태", "virtualservice"), ("Avi 컨트롤러 상태 요약", "summary"), ("Avi 백업 풀 상태", "pool"),
                        ("Avi 컨트롤러의 VS 목록", "virtualservice"), ("Avi 이벤트 알림", "alert"), ("event-vs 상태", "virtualservice"), ("billing-controller 상태 요약", "virtualservice")):
            self.assertEqual(self.ask(q)["kind"], kind, q)

    def test_the_version_of_the_settings_is_not_the_controllers(self):
        cfg = Config(host="ctl.example", user="ro", password="pw", api_version="22.1.1")
        svc = S.AviService(cfg, AviClient(cfg, transport=controller([])))
        self.assertIn("31.1.1", run(_real_query(svc, "Avi 버전 뭐야?"))["reply"])

    def test_the_hosts_of_the_engines(self):
        out = self.ask("서비스 엔진이 어느 호스트에 떠 있어?")
        self.assertIn("| 버전 | 호스트 |", out["reply"])
        self.assertIn(S.NO_HOST, out["reply"])
        self.assertEqual(out["engines"], [{"se": "ks-avi-se1", "state": "UP", "host": "-"}])
        for q in ("서비스 엔진 몇 대야?", "SE 상태"):
            out = self.ask(q)
            self.assertNotIn("호스트", out["reply"], q)
            self.assertNotIn("engines", out, q)
        self.assertIn("SE 그룹별 가상 서비스 수는 세지 않았습니다", self.ask("SE 그룹별 VS 수")["reply"])
        many = {"/api/serviceengine-inventory": {"count": 60, "results": [
            {"config": {"name": f"vcf_Avi-se-{i:03d}-with-a-long-name"}, "runtime": {"oper_status": {"state": "OPER_UP"}}} for i in range(60)]}}
        out = self.ask("서비스 엔진 호스트", answers=many)
        self.assertLessEqual(len(json.dumps(out, ensure_ascii=False, indent=2)), service().config.max_response_chars)
        self.assertEqual(len(out["engines"]), out["shown"])


if __name__ == "__main__":
    unittest.main()


class TestAlertFiltersRound2(unittest.TestCase):
    """159 operator run 2 (12-02): licence/certificate/object/period alert questions listed all 24 alerts."""

    # A fixed clock (23:40 KST): with time.time() the fixtures fell across midnight in a one-second window and the
    # period tests failed (#902, #901 review P3-1). The service reads the same clock (S._time).
    NOW = 1764600000.0

    def setUp(self):
        from unittest import mock
        now = self.NOW
        self.clock = mock.patch.object(S._time, "time", return_value=now)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.saved = ANSWERS["/api/alert"]
        ANSWERS["/api/alert"] = {"count": 4, "results": [
            {"timestamp": now - 600, "level": "ALERT_MEDIUM", "obj_name": "Eval",
             "events": [{"event_description": "License expiry notification."}]},
            {"timestamp": now - 7200, "level": "ALERT_LOW", "obj_name": "svc-harbor-nginx", "summary": "Pool member down"},
            {"timestamp": now - 30 * 3600, "level": "ALERT_HIGH", "obj_name": "kube-dns", "summary": "SSL certificate expiring"},
            {"timestamp": now - 5 * 86400, "level": "ALERT_LOW", "obj_name": "se1", "summary": "SE heartbeat delayed"}]}

    def tearDown(self):
        ANSWERS["/api/alert"] = self.saved

    def body(self, q):
        out = run(service().query(q))["reply"]
        return out, [l for l in out.splitlines() if l.startswith("| ") and not l.startswith("| 시각")]

    def test_licence_and_certificate_topics(self):
        out, rows = self.body("Avi 라이선스 만료 알림 있어?")
        self.assertEqual(len(rows), 1)
        self.assertIn("License expiry", rows[0])
        self.assertIn("라이선스 관련만", out)
        out, rows = self.body("Avi 인증서 관련 알림")
        self.assertEqual(len(rows), 1)
        self.assertIn("certificate", rows[0])
        self.assertNotIn("해결 방법은", out)                    # an alert question, not a how-to
        self.assertIn("해결 방법은", run(service().query("Avi 알림 해결 방법"))["reply"])

    def test_an_object_before_gwanryeon_is_matched(self):
        out, rows = self.body("harbor 관련 Avi 알림 있어?")
        self.assertEqual(len(rows), 1)
        self.assertIn("svc-harbor-nginx", rows[0])
        self.assertIn("'harbor' 가 대상·내용에 든 것만", out)
        self.assertIsNone(next((m for m in S._ALERT_ABOUT.finditer("Avi 관련 알림") if not S._ALERT_ABOUT_NOT.match(m.group(1))), None))

    def test_a_named_period_keeps_the_alerts_in_it(self):
        out, rows = self.body("최근 1시간 Avi 알림")
        self.assertEqual(len(rows), 1)
        self.assertIn("최근 1시간 안의 것만", out)
        self.assertEqual(len(self.body("최근 3일 Avi 알림")[1]), 3)
        start, end, label = S.alert_window("어제 Avi 알림", now=1764600000.0)
        self.assertEqual((end - start, label), (86400, "어제(KST)"))
        start, end, label = S.alert_window("어제부터 Avi 알림", now=1764600000.0)
        self.assertEqual((end, label), (1764600000.0, "어제부터(KST)"))           # #893 review P2-3
        # The end bound (mutant m9): an alert 30 hours old is yesterday's only when yesterday holds it.
        self.assertEqual(len(self.body("오늘 Avi 알림")[1]) + len(self.body("어제 Avi 알림")[1])
                         , len(self.body("어제부터 Avi 알림")[1]))
        self.assertEqual(S.alert_window("Avi 알림 보여줘"), (0.0, 0.0, ""))

    def test_an_alert_at_midnight_is_todays_only(self):
        # #902: [midnight-86400, midnight+1) and [midnight, now+1) shared 00:00:00.
        midnight = S.alert_window("오늘 Avi 알림", now=self.NOW)[0]
        ANSWERS["/api/alert"] = {"count": 1, "results": [
            {"timestamp": midnight, "level": "ALERT_HIGH", "obj_name": "edge", "summary": "Midnight alert"}]}
        today, yesterday, since = (len(self.body(q)[1]) for q in ("오늘 Avi 알림", "어제 Avi 알림", "어제부터 Avi 알림"))
        self.assertEqual((today, yesterday, since), (1, 0, 1))
        # The other end: a window that ends now keeps the alert of this second (R913 P2-1: "어제부터" lost it).
        for epoch in (self.NOW, self.NOW + 0.5):
            ANSWERS["/api/alert"]["results"][0]["timestamp"] = epoch
            for q in ("오늘 Avi 알림", "어제부터 Avi 알림", "어제 이후 Avi 알림", "Avi alerts since yesterday",
                      "최근 1시간 Avi 알림"):
                with self.subTest(q=q, epoch=epoch):
                    self.assertEqual(len(self.body(q)[1]), 1)
            self.assertEqual(len(self.body("어제 Avi 알림")[1]), 0)
        ANSWERS["/api/alert"]["results"][0]["timestamp"] = midnight - 1          # 23:59:59 yesterday
        today, yesterday, since = (len(self.body(q)[1]) for q in ("오늘 Avi 알림", "어제 Avi 알림", "어제부터 Avi 알림"))
        self.assertEqual((today, yesterday, since), (0, 1, 1))

    def test_about_takes_the_word_after_it_in_english(self):
        # #893 review P1-2.
        out, rows = self.body("Any Avi alerts about harbor?")
        self.assertIn("'harbor'", out)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("'alerts'", self.body("Avi alerts about license")[0])
        self.assertNotIn("'What'", self.body("What about Avi alerts?")[0])
        for q in ("NSX-T 관련 Avi 알림", "Avi Controller 관련 알림"):
            with self.subTest(q=q):
                self.assertNotIn("가 대상·내용에 든 것만", self.body(q)[0])

    def test_a_negated_topic_cuts_nothing(self):
        # #893 review P2-1.
        for q in ("Avi 라이선스 알림 말고 다른 알림 있어?", "Avi 알림 중 라이선스 빼고", "Avi alerts other than license"):
            with self.subTest(q=q):
                out, rows = self.body(q)
                self.assertNotIn("라이선스 관련만", out)
                self.assertEqual(len(rows), 4)

    def test_a_name_given_is_not_matched_again_by_gwanryeon(self):
        # Mutant m8: the name wins; "harbor 관련" with name=kube-dns does not cut twice.
        out = run(service().query("harbor 관련 Avi 알림", name="kube-dns"))["reply"]
        self.assertNotIn("'harbor' 가 대상·내용에 든 것만", out)

    def test_a_period_the_read_page_does_not_reach_is_not_none(self):
        # #893 review P1-3: 300 alerts, the newest 100 all within the last hour.
        # The clock is fixed at 12:00 KST: run between 00:00 and 01:00 KST the last hour reaches back into "어제" and the
        # rows were yesterday's after all (CI 12-02 15:10 UTC, #900).
        import types
        from unittest import mock
        now = 1764730800.0                       # 2025-12-03 12:00 KST
        ANSWERS["/api/alert"] = {"count": 300, "results": [
            {"timestamp": now - 30 * i, "level": "ALERT_LOW", "obj_name": f"o{i}", "summary": "Pool member down"} for i in range(100)]}
        with mock.patch.object(S, "_time", types.SimpleNamespace(time=lambda: now)):
            out = run(service().query("어제 Avi 알림"))["reply"]
        self.assertIn("읽은 범위에서 조건에 맞는 것이 없습니다", out)
        self.assertIn("판단하지 못했습니다", out)
        self.assertIn("300건", out)
        out = run(service().query("Avi 라이선스 알림"))["reply"]
        self.assertIn("300건 중 최근 100건 안에서만", out)

    def test_the_negation_a_few_words_on_cuts_nothing(self):
        # #893 review round 2 P2-A.
        for q in ("Avi 라이선스 만료 알림 말고 다른 알림 있어?", "Avi 라이선스 관련 알림 말고 다른 거", "Avi 라이선스 알림은 빼고 보여줘",
                  "Avi 인증서 만료 알림 제외하고"):
            with self.subTest(q=q):
                out, rows = self.body(q)
                self.assertNotIn("관련만", out)
                self.assertEqual(len(rows), 4)

    def test_no_tzdata_keeps_kst(self):
        # #893 review round 2 P2-C.
        from unittest import mock
        with mock.patch.object(S, "ZoneInfo", side_effect=KeyError("no tzdata")):
            self.assertIn("KST", S.alert_window("오늘 Avi 알림")[2])


class TestVsQuestionsRound3(unittest.TestCase):
    """159 operator run 2 (12-02): VS questions that listed every VS, or the opposite of what was asked."""

    def vs(self, q, **kw):
        out = run(service().query(q, **kw))["reply"]
        return out, [l for l in out.splitlines() if l.startswith("| ") and not l.startswith("| 이름")]

    def test_not_down_is_the_up_ones(self):
        for q in ("다운 안 된 VS", "장애 안 난 가상 서비스", "다운되지 않은 VS"):
            with self.subTest(q=q):
                out, _ = self.vs(q)
                self.assertIn("UP 인 것만", out)
                self.assertNotIn("UP 이 아닌 것만", out)
        self.assertIn("UP 이 아닌 것만", self.vs("다운된 VS 있어?")[0])

    def test_resource_metrics_are_out_of_scope(self):
        for q in ("SE CPU 사용률", "서비스 엔진 메모리", "Avi SE CPU usage"):
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q), "out_of_scope")
        self.assertEqual(S.kind_of("SE 상태 어때?"), "serviceengine")

    def test_a_port_keeps_the_vs_on_it(self):
        out, rows = self.vs("포트 443 쓰는 VS")
        self.assertIn("포트 443 인 것만", out)
        self.assertTrue(rows and all("443" in r for r in rows))
        self.assertIsNone(S._VS_PORT.search("web-01 VS 상태"))
        self.assertIsNone(S._VS_PORT.search("VIP 10.0.0.12 VS"))

    def test_a_word_in_the_name_is_the_name_filter(self):
        log = []
        run(S.AviService(Config(host="ctl.example", user="ro", password="pw"),
                         AviClient(Config(host="ctl.example", user="ro", password="pw"), transport=controller(log))).query("이름에 dns 들어간 VS"))
        self.assertTrue(any("name.icontains=dns" in str(entry) for entry in log))
        for q, want in (("이름에 web 포함된 풀", "web"), ("app 이 이름에 들어간 VS", "app"), ("VS name contains harbor", "harbor")):
            with self.subTest(q=q):
                m = S._NAME_IN.search(q)
                self.assertEqual(next(g for g in m.groups() if g), want)

    def test_a_score_that_is_not_n(self):
        out, _ = self.vs("헬스 100 아닌 VS")
        self.assertIn("헬스 100 아닌 것만", out)
        self.assertIn("헬스 80 미만만", self.vs("헬스 80 이상 아닌 VS")[0])      # the comparison form keeps its meaning

    # --- #894 review round 1 ---
    def names(self, q, **kw):
        _, rows = self.vs(q, **kw)
        return sorted(r.split("|")[1].strip() for r in rows)

    def test_not_reaching_a_score_is_below_it(self):
        # P1-1: "80이 안 되는" is below 80, never "not 80".
        for q in ("헬스 80이 안 되는 VS", "헬스 점수가 80이 안되는 VS"):
            with self.subTest(q=q):
                out, _ = self.vs(q)
                self.assertIn("헬스 80 미만만", out)
                self.assertNotIn("web-vs", out)

    def test_a_negated_port_is_the_other_vs(self):
        # P1-2; a VS whose ports are unknown is counted, not listed (mutant M3).
        for q in ("포트 443 아닌 VS", "443 포트 안 쓰는 VS", "포트 443 말고 다른 VS"):
            with self.subTest(q=q):
                out, _ = self.vs(q)
                self.assertIn("포트 443 이 아닌 것만", out)
                self.assertEqual(self.names(q), ["app-vs"])
                self.assertIn("포트를 읽지 못한 1개는 비교하지 못함", out)
        self.assertEqual(self.names("포트가 443인 VS"), ["web-vs"])                   # P2-4
        self.assertIsNone(S._VS_PORT.search("support 1234 VS 상태"))                 # P3-3

    def test_left_out_counts_within_the_filtered_set(self):
        # P1-3: of the 443 ones, none is not UP.
        out, _ = self.vs("443 포트 VS 중 문제 없는 거")
        self.assertIn("UP 1개", out)
        self.assertNotIn("UP 아님", out.splitlines()[0])

    def test_not_n_keeps_the_rows_that_are_not_n(self):
        # Mutant M1: the rows, not only the note.
        self.assertEqual(self.names("헬스 95 아닌 VS"), ["app-vs", "db-vs"])
        self.assertNotIn("아닌 것만", self.vs("web-vs 헬스 95 아니야?")[0])          # P2-3: a check, not a filter
        self.assertIsNone(S._HEALTH_NOT.search("헬스 100 아니면 알려줘"))
        self.assertNotIn("아닌 것만", self.vs("헬스 300 아닌 VS")[0])               # mutant M7: no score above 100

    def test_name_in_the_sentence_yields_to_a_name_passed_and_skips_alerts(self):
        # Mutants M6 and M5; P2-2.
        log = []
        cfg = Config(host="ctl.example", user="ro", password="pw")
        run(S.AviService(cfg, AviClient(cfg, transport=controller(log))).query("이름에 dns 들어간 VS", name="web"))
        self.assertTrue(any("name.icontains=web" in str(e) for e in log))
        self.assertFalse(any("name.icontains=dns" in str(e) for e in log))
        self.assertNotIn("이름에 든 것만", run(service().query("이름에 dns 들어간 Avi 알림"))["reply"])
        self.assertIsNone(S._NAME_IN.search("VS name with status"))

    def test_resource_words_keep_names_and_fault_reasons(self):
        # P2-1.
        self.assertEqual(S.kind_of("app-memory-vs 상태"), "virtualservice")
        self.assertEqual(S.kind_of("SE 메모리 부족으로 다운된 거 있어?"), "serviceengine")
        self.assertEqual(S.kind_of("VS 사용률 높은 거"), "out_of_scope")

    def test_a_confirming_question_is_not_a_filter(self):
        # P3-1 (#878's "없는 거 맞" exception).
        self.assertNotIn("UP 인 것만", self.vs("다운 안 된 거 맞지?")[0])

    def test_the_port_span_is_blanked_so_the_health_span_stays_put(self):
        # Port first, health after, in one sentence (the blanking itself is pinned by the "안 열린" test below).
        out, _ = self.vs("포트 443 쓰는 VS 중 헬스 90 이상")
        self.assertIn("포트 443 인 것만", out)
        self.assertIn("헬스 90 이상만", out)
        self.assertEqual(self.names("포트 443 쓰는 VS 중 헬스 90 이상"), ["web-vs"])

    # --- #894 review round 2 ---
    def test_formal_and_other_than_port_negations(self):
        for q in ("443 포트 사용하지 않는 VS", "443 포트 사용 안 하는 VS", "포트 443 이외의 VS", "포트 443 외에 다른 VS", "포트 443 안 열린 VS"):
            with self.subTest(q=q):
                self.assertEqual(self.names(q), ["app-vs"])

    def test_metric_words_with_a_particle_are_out_of_scope(self):
        for q in ("SE CPU가 높은 거 있어?", "SE memory가 부족한 거", "SE 메모리 부족 있어?"):
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q), "out_of_scope")
        self.assertEqual(S.kind_of("cpu-heavy-vs 상태"), "virtualservice")

    def test_left_out_after_a_health_threshold(self):
        # all_rows after the health filter too (mutant A12b): of the VS at 50 or more, one is not UP.
        out, _ = self.vs("헬스 50 이상 VS 중 다운 아닌 거")
        self.assertIn("UP 아님 1개", out.splitlines()[0])

    def test_the_negated_port_span_is_blanked_before_the_state_words(self):
        # A negated port turns on no up/down filter (no state word overlaps these negations today; this pins the outcome).
        out, _ = self.vs("포트 443 안 열린 VS")
        self.assertNotIn("UP 이 아닌 것만", out)


class TestRound5(unittest.TestCase):
    """Follow-ups left by the #894 review (P3)."""

    def vs(self, q, **kw):
        out = run(service().query(q, **kw))["reply"]
        return out, sorted(l.split("|")[1].strip() for l in out.splitlines() if l.startswith("| ") and not l.startswith("| 이름"))

    def test_an_underscore_name_is_no_metric_word(self):
        self.assertEqual(S.kind_of("cpu_heavy_vs 상태"), "virtualservice")
        self.assertEqual(S.kind_of("SE CPU 사용률"), "out_of_scope")
        for q in ("memory_usage 높은 SE", "cpu_usage 알려줘", "cpu_utilization 어때?"):     # #897 review P2-1
            with self.subTest(q=q):
                self.assertEqual(S.kind_of(q), "out_of_scope")

    def test_more_negated_down_forms_are_the_up_ones(self):
        for q in ("다운은 안 된 VS", "down 안 된 VS", "죽지 않은 VS", "not down VS"):
            with self.subTest(q=q):
                out, _ = self.vs(q)
                self.assertIn("UP 인 것만", out)
        out, names = self.vs("web-vs not down?")
        self.assertNotIn("UP 인 것만", out)                                    # a check of one VS is no filter
        self.assertNotIn("UP 이 아닌 것만", out)
        self.assertIn("UP 인 것만", self.vs("which VS are not down?")[0])      # #897 review P2-3
        for q in ("에러는 안 난 VS", "실패는 안 한 VS", "down 아닌 VS", "안 죽는 VS", "죽어 있지 않은 VS"):
            with self.subTest(q=q):
                self.assertIn("UP 인 것만", self.vs(q)[0])
        self.assertIn("UP 이 아닌 것만", self.vs("다운된 VS 있어?")[0])

    def test_besides_443_also_80_is_inclusive(self):
        # #897 review P2-2: both ports, and the inclusive forms are no negation.
        out, names = self.vs("포트 443 외에 80도 쓰는 VS")
        self.assertIn("포트 443·80 둘 다 쓰는 것만", out)
        self.assertEqual(names, ["web-vs"])
        self.assertEqual(self.vs("포트 443 외에도 80 쓰는 VS")[1], ["web-vs"])
        self.assertEqual(self.vs("포트 8443 외에 80도 쓰는 VS")[1], [])           # app-vs has 8443 only
        self.assertEqual(self.vs("포트 8443 외에 다른 포트도 쓰는 VS")[1], [])
        self.assertEqual(self.vs("포트 443 외에 다른 포트도 쓰는 VS")[1], ["web-vs"])
        self.assertEqual(self.vs("포트 443 외에 다른 VS")[1], ["app-vs"])         # still a negation

    def test_memory_and_cpu_alert_topics(self):
        import time
        now = time.time()
        saved = ANSWERS["/api/alert"]
        ANSWERS["/api/alert"] = {"count": 2, "results": [
            {"timestamp": now - 60, "level": "ALERT_HIGH", "obj_name": "se1", "summary": "SE memory usage high"},
            {"timestamp": now - 120, "level": "ALERT_LOW", "obj_name": "web-vs", "summary": "Pool member down"}]}
        try:
            out = run(service().query("메모리 부족 알림 있어?"))["reply"]
            self.assertIn("메모리 관련만", out)
            self.assertIn("SE memory usage high", out)
            self.assertNotIn("Pool member down", out)
            out = run(service().query("Avi CPU 알림"))["reply"]
            self.assertIn("CPU 관련만", out)
            self.assertNotIn("SE memory usage high", out)
            # #897 review P1-1: two topics are either one.
            ANSWERS["/api/alert"]["results"].append(
                {"timestamp": now - 30, "level": "ALERT_HIGH", "obj_name": "se2", "summary": "SE CPU usage high"})
            ANSWERS["/api/alert"]["count"] = 3
            out = run(service().query("CPU, 메모리 알림 있어?"))["reply"]
            self.assertIn("SE memory usage high", out)
            self.assertIn("SE CPU usage high", out)
            # #897 review P1-2: a name with memory/cpu in it is that object, not a topic.
            ANSWERS["/api/alert"]["results"].append(
                {"timestamp": now - 20, "level": "ALERT_HIGH", "obj_name": "app-memory-vs", "summary": "Virtual Service is down"})
            ANSWERS["/api/alert"]["count"] = 4
            out = run(service().query("app-memory-vs 관련 알림"))["reply"]
            self.assertNotIn("메모리 관련만", out)
            self.assertIn("Virtual Service is down", out)
        finally:
            ANSWERS["/api/alert"] = saved


class TestRound5Review2(unittest.TestCase):
    """#897 review round 2: Hangul after a topic word, counts and negations around "외에", a 443-only VS."""

    PORTS = {"count": 3, "results": [
        {"uuid": "vs-a", "config": {"name": "web-vs", "enabled": True, "services": [{"port": 443, "enable_ssl": True}, {"port": 80}]},
         "runtime": {"oper_status": {"state": "OPER_UP"}}, "health_score": {"health_score": 95.0}},
        {"uuid": "vs-b", "config": {"name": "tls-only-vs", "enabled": True, "services": [{"port": 443}]},
         "runtime": {"oper_status": {"state": "OPER_UP"}}, "health_score": {"health_score": 100.0}},
        {"uuid": "vs-c", "config": {"name": "app-vs", "enabled": True, "services": [{"port": 8443}]},
         "runtime": {"oper_status": {"state": "OPER_UP"}}, "health_score": {"health_score": 100.0}}]}

    def names(self, q):
        out = run(service(answers={"/api/virtualservice-inventory": self.PORTS}).query(q))["reply"]
        return out, sorted(l.split("|")[1].strip() for l in out.splitlines() if l.startswith("| ") and not l.startswith("| 이름"))

    def test_ports_around_besides(self):
        self.assertEqual(self.names("포트 443 외에 80도 쓰는 VS")[1], ["web-vs"])
        self.assertEqual(self.names("포트 443 외에도 80 쓰는 VS")[1], ["web-vs"])
        self.assertEqual(self.names("포트 443 외에 다른 포트도 쓰는 VS")[1], ["web-vs"])
        self.assertEqual(self.names("포트 443 외의 다른 포트도 쓰는 VS")[1], ["web-vs"])
        out, names = self.names("포트 443 외에 다른 포트는 안 쓰는 VS")
        self.assertIn("포트 443 만 쓰는 것만", out)
        self.assertEqual(names, ["tls-only-vs"])
        self.assertEqual(self.names("포트 443 외에 80은 안 쓰는 VS")[1], ["tls-only-vs"])
        out, names = self.names("포트 443 외에 2개 더 쓰는 VS")                  # a count is no port
        self.assertNotIn("443·2", out)
        self.assertEqual(names, ["tls-only-vs", "web-vs"])
        self.assertEqual(self.names("포트 443 외에 다른 VS")[1], ["app-vs"])       # still "not 443"
        self.assertEqual(self.names("포트 443 쓰는 VS")[1], ["tls-only-vs", "web-vs"])
        # #897 review round 3: a question or a later fault word does not negate "80도".
        for q in ("포트 443 외에 80도 쓰는 VS 없어?", "포트 443 외에 80도 쓰고 문제 없는 VS", "포트 443 외에 다른 포트도 쓰고 장애 없는 VS"):
            with self.subTest(q=q):
                self.assertEqual(self.names(q)[1], ["web-vs"])
        self.assertEqual(self.names("포트 443 외에 다른 포트 없는 VS")[1], ["tls-only-vs"])
        for q in ("포트 443 외에 다른 포트가 없는 VS", "포트 443 외에 다른 포트 없는지 확인", "포트 443 외에 다른 포트는 안 열린 VS"):
            with self.subTest(q=q):                                         # #897 review round 4
                self.assertEqual(self.names(q)[1], ["tls-only-vs"])
        self.assertEqual(self.names("포트 443 외에 80이 없는 VS")[1], ["tls-only-vs"])

    def test_topic_words_with_a_hangul_particle_and_event_ids(self):
        import time
        now = time.time()
        saved = ANSWERS["/api/alert"]
        ANSWERS["/api/alert"] = {"count": 4, "results": [
            {"timestamp": now - 60, "level": "ALERT_HIGH", "obj_name": "se1", "summary": "SE memory usage high"},
            {"timestamp": now - 50, "level": "ALERT_HIGH", "obj_name": "se2", "summary": "SE_HIGH_CPU"},
            {"timestamp": now - 40, "level": "ALERT_LOW", "obj_name": "se3", "summary": "SE vCPU count exceeds licensed limit"},
            {"timestamp": now - 30, "level": "ALERT_LOW", "obj_name": "cpu_heavy_vs", "summary": "Virtual Service is down"}]}
        try:
            for q in ("CPU랑 메모리 알림 보여줘", "CPU와 메모리 알림", "memory랑 cpu 알림"):
                with self.subTest(q=q):
                    out = run(service().query(q))["reply"]
                    self.assertIn("SE memory usage high", out)
                    self.assertIn("SE_HIGH_CPU", out)
                    self.assertNotIn("Virtual Service is down", out)      # cpu in the object's name is no CPU alert
            self.assertNotIn("'CPU' 가 대상", run(service().query("CPU 관련 알림 있어?"))["reply"])   # one condition, not two
            out = run(service().query("vCPU 알림"))["reply"]
            self.assertIn("vCPU count exceeds", out)
            self.assertIn("CPU 관련만", out)
            self.assertIn("Virtual Service is down", run(service().query("cpu_heavy_vs 관련 알림"))["reply"])
            # _topic_text: the object's own name inside the summary is no topic (round 3 P3, mutant T1).
            ANSWERS["/api/alert"]["results"].append({"timestamp": now - 10, "level": "ALERT_LOW", "obj_name": "app-memory-vs",
                                                     "summary": "Virtual Service app-memory-vs is down"})
            self.assertNotIn("app-memory-vs is down", run(service().query("메모리 알림"))["reply"])
        finally:
            ANSWERS["/api/alert"] = saved

    def test_a_vs_whose_vip_was_not_read_is_not_listed_as_not_that_address(self):
        # #1072 review r9 P3-1 (Codex): db-vs has no VIP; "10.0.0.10 이 아닌 것만" listed it while the note said it was
        # not compared. Left out and counted, as "443 포트 아닌 VS" leaves out a VS whose ports were not read.
        for q in ("VIP 10.0.0.10 말고 VS 목록", "10.0.0.10 는 VIP 아니야, VS 목록", "VIP 10.0.0.10 빼고 가상 서비스"):
            with self.subTest(q=q):
                svc = service()
                out = run(svc.query(q))
                self.assertEqual([r["name"] for r in svc.last_rows], ["app-vs"])
                self.assertIn("VIP 10.0.0.10 이 아닌 것만 — VIP 를 읽지 못한 1개는 비교하지 못함", out["reply"])
        svc = service()
        run(svc.query("443 포트 아닌 VS 목록"))
        self.assertEqual([r["name"] for r in svc.last_rows], ["app-vs"])
        svc = service()                                              # an address kept: the filter it was
        run(svc.query("VIP 10.0.0.10 말고도 10.0.0.11 인 VS 도"))
        self.assertEqual(sorted(r["name"] for r in svc.last_rows), ["app-vs", "web-vs"])
        svc = service()                                              # no address: every VS, db-vs too
        run(svc.query("VS 목록"))
        self.assertIn("db-vs", [r["name"] for r in svc.last_rows])

    def test_list_questions_with_not_down_are_lists(self):
        for q in ("are there VS not down?", "VS that are not down yet?"):
            with self.subTest(q=q):
                self.assertIn("UP 인 것만", run(service().query(q))["reply"])
