"""Avi answers that read several inventories: the summary, one service's check, pool members (check.py).

The controller is faked as in test_avi.py; the extra shapes follow the Avi API guide: VsInventory.runtime.vip_summary
.service_engine[], ServiceEngine.config.host_ref, GET /api/pool/{uuid}, GET /api/pool/{uuid}/runtime/server."""
import asyncio
import unittest

import httpx

from avi_mcp import check as C
from avi_mcp import service as S
from avi_mcp.api_client import AviClient
from avi_mcp.config import Config

VS = {"count": 2, "results": [
    {"uuid": "virtualservice-1", "config": {"name": "web-vs", "enabled": True,
                                            "vip": [{"ip_address": {"addr": "10.0.0.10"}}], "services": [{"port": 443}],
                                            "pool_ref": "https://ctl/api/pool/pool-1#web-pool"},
     "runtime": {"oper_status": {"state": "OPER_UP"},
                 "vip_summary": [{"ip_address": {"addr": "10.0.0.10"},
                                  "service_engine": [{"uuid": "se-1", "primary": True, "connected": True},
                                                     {"url": "https://ctl/api/serviceengine/se-2#ks-avi-se2", "standby": True}]}]},
     "health_score": {"health_score": 72.0}},
    {"uuid": "virtualservice-2", "config": {"name": "app-vs", "enabled": True, "services": [{"port": 8443}],
                                            "pool_ref": "https://ctl/api/pool/pool-2#app-pool"},
     "runtime": {"oper_status": {"state": "OPER_DOWN", "reason": ["Pool app-pool down"]},
                 "vip_summary": [{"ip_address": {"addr": "10.0.0.11"}}]},
     "health_score": {"health_score": 0.0}},
]}
SE = {"count": 2, "results": [
    {"uuid": "se-1", "config": {"name": "ks-avi-se1", "host_ref": "https://ctl/api/vimgrhostruntime/host-9#esx09.lab"},
     "runtime": {"oper_status": {"state": "OPER_UP"}, "se_connected": True}},
    {"uuid": "se-2", "config": {"name": "ks-avi-se2", "host_ref": "https://ctl/api/vimgrhostruntime/host-10#esx10.lab"},
     "runtime": {"oper_status": {"state": "OPER_DOWN", "reason": ["SE heartbeat lost"]}, "se_connected": False}},
]}
POOL_INV = {"count": 2, "results": [
    {"uuid": "pool-1", "config": {"name": "web-pool"}, "runtime": {"oper_status": {"state": "OPER_UP"}, "num_servers": 2, "num_servers_up": 1}},
    {"uuid": "pool-2", "config": {"name": "app-pool"}, "runtime": {"oper_status": {"state": "OPER_DOWN"}, "num_servers": 1, "num_servers_up": 0}},
]}
POOLS = {"count": 2, "results": [
    {"uuid": "pool-1", "name": "web-pool", "servers": [{"ip": {"addr": "10.1.1.1"}, "port": 80}, {"ip": {"addr": "10.1.1.2"}, "port": 80}]},
    {"uuid": "pool-2", "name": "app-pool", "servers": [{"ip": {"addr": "10.1.2.1"}, "port": 8080, "hostname": "app01"}]},
]}
ALERT = {"count": 2, "results": [
    {"timestamp": 1764560000.0, "level": "ALERT_HIGH", "obj_name": "app-vs", "summary": "Virtual Service is down"},
    {"timestamp": 1764550000.0, "level": "ALERT_LOW", "obj_name": "ks-avi-se2", "summary": "SE heartbeat lost"}]}
ANSWERS = {
    "/api/virtualservice-inventory": VS, "/api/serviceengine-inventory": SE, "/api/pool-inventory": POOL_INV,
    "/api/pool": POOLS, "/api/alert": ALERT,
    "/api/pool/pool-1": POOLS["results"][0], "/api/pool/pool-2": POOLS["results"][1],
    "/api/pool/pool-1/runtime/server": [
        {"server_ip": {"addr": "10.1.1.1"}, "port": 80, "oper_status": {"state": "OPER_UP"}},
        {"server_ip": {"addr": "10.1.1.2"}, "port": 80, "oper_status": {"state": "OPER_DOWN", "reason": ["Health monitor failed"]}}],
}


def controller(log, answers=None, missing=(), honour_filter=False):
    def handle(req):
        log.append(req.url.path)
        if req.url.path == "/login":
            return httpx.Response(200, json={"version": {"Version": "32.1.3"}}, headers={"set-cookie": "sessionid=a; Path=/"})
        if req.method != "GET":
            return httpx.Response(405)
        if req.url.path in missing:
            return httpx.Response(404, json={"error": "not found"})
        got = (answers or ANSWERS).get(req.url.path)
        if callable(got):
            got = got(req)
        elif honour_filter and isinstance(got, dict) and "results" in got and req.url.params.get("name.icontains"):
            key = req.url.params["name.icontains"].lower()
            hit = [r for r in got["results"] if key in str(r.get("name") or (r.get("config") or {}).get("name") or "").lower()]
            got = {"count": len(hit), "results": hit}
        if got is None:
            return httpx.Response(404, json={"error": "no such path"})
        return httpx.Response(200, json=got)
    return httpx.MockTransport(handle)


def service(log=None, **kw):
    cfg = Config(host="ctl.example", user="ro", password="pw")
    return S.AviService(cfg, AviClient(cfg, transport=controller(log if log is not None else [], **kw)))


def ask(q, name="", **kw):
    return asyncio.run(service(**kw).query(q, name=name))


class TestWhichAnswer(unittest.TestCase):
    def test_summary_only_without_a_kind_noun(self):
        for q in ("Avi 상태 요약해줘", "Avi 전체 현황", "Avi 문제점 정리", "Avi overview"):
            self.assertTrue(C.asks_summary(q), q)
        for q in ("Avi VS 목록 정리해줘", "Avi 풀 상태 요약", "Avi 알림 요약", "Avi 상태 어때?"):
            self.assertFalse(C.asks_summary(q), q)

    def test_a_check_needs_a_target(self):
        self.assertTrue(C.asks_check("VIP 10.0.0.10 접속이 안 돼"))
        self.assertTrue(C.asks_check("web-vs 연결 안 됨 원인", name="web-vs"))
        self.assertFalse(C.asks_check("Avi 접속 안 돼"))
        self.assertFalse(C.asks_check("Avi 다운된 VS 있어?", name="web-vs"))

    def test_alert_and_out_of_scope_sentences_keep_their_answers(self):
        self.assertEqual(ask("web-vs 알림 원인", name="web-vs")["kind"], "alert")
        self.assertEqual(ask("Avi 인증서 요약")["kind"], "out_of_scope")
        self.assertEqual(ask("Avi VS 목록 정리해줘")["kind"], "virtualservice")


class TestPhrasingForms(unittest.TestCase):
    """docs/KOREAN-PHRASING-CHECKLIST.md forms for the three new answers (taken and not taken)."""

    def test_negation(self):
        self.assertFalse(C.asks_check("web-vs 점검 말고 목록만", name="web-vs"))
        self.assertFalse(C.asks_summary("요약 말고 그냥 보여줘"))
        self.assertFalse(C.asks_members("멤버 빼고 풀 상태"))
        self.assertTrue(C.asks_check("web-vs 말고 app-vs 점검", name="app-vs"))

    def test_spacing_particles_endings_and_english(self):
        for q in ("VIP 10.0.0.10 접속이 안돼요", "VIP10.0.0.10 접속안됨", "10.0.0.10 연결이 끊겨요", "can't connect to 10.0.0.10",
                  "10.0.0.10 unreachable", "10.0.0.10 왜 안 돼?"):
            self.assertTrue(C.asks_check(q), q)
        for q in ("web-pool 멤버", "web-pool의 멤버들 상태", "web-pool members", "web-pool 백엔드 서버 상태"):
            self.assertTrue(C.asks_members(q), q)
        for q in ("Avi 전체 상태 요약 부탁해요", "Avi 상태 summary", "Avi 종합 점검"):
            self.assertTrue(C.asks_summary(q), q)

    def test_versions_and_names_are_no_addresses(self):
        self.assertEqual(C.ips_in("Avi 버전 31.1.1.0 접속"), [])
        self.assertEqual(C.ips_in("vs-10.1.1.1 점검"), [])


class TestSummary(unittest.TestCase):
    def test_lists_each_problem_object_once(self):
        out = ask("Avi 상태 요약해줘")
        self.assertEqual(out["kind"], "summary")
        kinds = [(p["kind"], p["name"]) for p in out["problems"]]
        self.assertIn(("가상 서비스", "app-vs"), kinds)
        self.assertIn(("풀", "web-pool"), kinds)          # 1/2 servers up
        self.assertIn(("서비스 엔진", "ks-avi-se2"), kinds)
        self.assertNotIn(("가상 서비스", "web-vs"), kinds)
        self.assertTrue(out["complete"])
        self.assertIn("호스트 esx10.lab", out["reply"])

    def test_a_failed_read_is_said_and_not_complete(self):
        out = ask("Avi 상태 요약해줘", missing=("/api/serviceengine-inventory",))
        self.assertFalse(out["complete"])
        self.assertIn("서비스 엔진: 읽지 못함", out["reply"])
        self.assertIn("판단이 빠진 곳", out["reply"])


class TestServiceCheck(unittest.TestCase):
    def test_vip_check_reads_engines_hosts_members_and_alerts(self):
        out = ask("VIP 10.0.0.10 접속이 안 돼")
        self.assertEqual(out["kind"], "check")
        self.assertEqual(out["found"], 1)
        r = out["reply"]
        self.assertIn("ks-avi-se1", r)
        self.assertIn("esx09.lab", r)
        self.assertIn("⚠ 서비스 엔진 ks-avi-se2(대기): DOWN, 끊김", r)   # a standby down is redundancy lost (R930 P3-1)
        self.assertIn("⚠ 풀 web-pool: 서버 1/2대 UP 아님 (10.1.1.2:80)", r)
        self.assertIn("NSX", r)                            # what was not looked at is said

    def test_down_service_with_unreadable_member_state(self):
        out = ask("app-vs 점검해줘", name="app-vs")
        r = out["reply"]
        self.assertIn("✖ app-vs: 상태 DOWN", r)
        self.assertIn("서비스 엔진 배치를 읽지 못함", r)                  # no field is no fault (R930 P2-3)
        self.assertNotIn("배치된 서비스 엔진이 없음", r)
        self.assertIn("풀 서버 상태 읽지 못함", r)
        self.assertIn("10.1.2.1:8080", r)                  # the configured server, state ?
        self.assertIn("관련 최근 알림 1건", r)

    def test_unknown_vip_points_to_members_not_another_table(self):
        out = ask("VIP 10.9.9.9 접속 안 돼")
        self.assertEqual(out["found"], 0)
        self.assertIn("Avi 풀 멤버 10.9.9.9", out["reply"])


class TestMembers(unittest.TestCase):
    def test_named_pool(self):
        out = ask("web-pool 멤버 상태")
        self.assertEqual(out["kind"], "members")
        self.assertIn("UP 아님 1대", out["reply"])
        self.assertIn("Health monitor failed", out["reply"])
        self.assertIn("web-vs", out["reply"])              # the service in front

    def test_member_by_address(self):
        out = ask("Avi 풀 멤버 10.1.2.1")
        self.assertEqual([p["pool"] for p in out["pools"]], ["app-pool"])
        self.assertIn("app-vs", out["reply"])

    def test_no_pool_has_the_address(self):
        out = ask("Avi 풀 멤버 10.7.7.7")
        self.assertEqual(out["found"], 0)
        self.assertIn("서버로 가진 풀이 없습니다", out["reply"])

    def test_pool_table_without_member_words_is_unchanged(self):
        self.assertEqual(ask("Avi 풀 상태 보여줘")["kind"], "pool")


def wire(out):
    import json
    return len(json.dumps(out, ensure_ascii=False, indent=2))


def big(n_servers=40, down_from=35, n_vs_down=0):
    """A controller with one big pool behind web-vs, and n_vs_down more DOWN services."""
    servers = [{"ip": {"addr": f"10.2.0.{i}"}, "port": 8080} for i in range(n_servers)]
    runtime = [{"server_ip": {"addr": f"10.2.0.{i}"}, "port": 8080,
                "oper_status": {"state": "OPER_DOWN" if i >= down_from else "OPER_UP",
                                **({"reason": ["Health monitor failed"]} if i >= down_from else {})}} for i in range(n_servers)]
    pool = {"uuid": "pool-1", "name": "big-pool", "servers": servers}
    vs = dict(VS, results=VS["results"] + [
        {"uuid": f"vs-d{i}", "config": {"name": f"down-vs-{i:02d}", "enabled": True},
         "runtime": {"oper_status": {"state": "OPER_DOWN", "reason": ["Pool down because every server failed health"]}}}
        for i in range(n_vs_down)], count=2 + n_vs_down)
    return dict(ANSWERS, **{"/api/pool": {"count": 1, "results": [pool]}, "/api/pool/pool-1": pool,
                            "/api/pool/pool-1/runtime/server": runtime, "/api/virtualservice-inventory": vs})


class TestCapAndOrder(unittest.TestCase):
    """R930 P1-1 / P2-1: the rows that matter come first, a cut says so, and the whole payload fits on the wire."""

    def test_the_down_servers_survive_the_cut_and_the_cut_is_said(self):
        out = ask("big-pool 멤버 상태", answers=big())
        r = out["reply"]
        self.assertIn("UP 아님 5대", r)
        for i in range(35, 40):
            self.assertIn(f"10.2.0.{i}:8080", r)
        self.assertIn("…외", r)
        out.pop("rows", None)             # test_avi.py's copy of the rows, when its module is loaded: no part of the wire
        self.assertLessEqual(wire(out), 2800)
        self.assertEqual(out["member_count"], 40)

    def test_every_answer_fits_on_the_wire(self):
        for q, kw in (("big-pool 멤버 상태", {"answers": big()}), ("VIP 10.0.0.10 접속이 안 돼", {"answers": big()}),
                      ("Avi 상태 요약해줘", {"answers": big(n_vs_down=40)}), ("Avi 상태 요약해줘", {})):
            for cap in (1200, 2800):
                cfg = Config(host="ctl.example", user="ro", password="pw", max_response_chars=cap)
                out = asyncio.run(S.AviService(cfg, AviClient(cfg, transport=controller([], **kw))).query(q))
                # test_avi.py wraps AviService.query to add the rows it keeps ("rows"); that copy is no part of the wire.
                out.pop("rows", None)
                self.assertLessEqual(wire(out), cap, (q, cap))

    def test_summary_counts_all_problems_beyond_the_rows_shown(self):
        out = ask("Avi 상태 요약해줘", answers=big(n_vs_down=40))
        self.assertGreaterEqual(out["problem_count"], 41)
        self.assertLess(len(out["problems"]), out["problem_count"])
        self.assertIn("…외", out["reply"])


def token_part(token):
    import base64, json
    return json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))[0]


def member_cells(out):
    """The server cell of each row of a members answer, in the order shown."""
    return [line.split("|")[3].strip() for line in out["reply"].split("\n") if line.startswith("| big-pool")]


def pages(q, answers, cap=2800, later=None):
    """The members answer and every answer that goes on from it, each asked with the mark of the one before. `later`:
    the controller's answers from the second page on (a state that changed in between)."""
    def one(sentence, a):
        cfg = Config(host="ctl.example", user="ro", password="pw", max_response_chars=cap)
        out = asyncio.run(S.AviService(cfg, AviClient(cfg, transport=controller([], answers=a))).query(sentence))
        out.pop("rows", None)
        return out
    got = [one(q, answers)]
    while got[-1].get("more") and len(got) < 300:
        got.append(one(f"{q} [avi-members-after {got[-1]['more']['after']}]", later or answers))
    return got


class TestTheMembersTableGoesOn(unittest.TestCase):
    """#959 A-01: past the rows one answer carries, asked again with the place the answer stopped at (check.MEMBERS_AFTER).
    The server keeps nothing between the two answers."""
    Q = "big-pool 멤버 상태"

    def assert_left(self, got, not_up):
        # `left` is the next answer's order (QA r2 N1): what comes after is never fewer, and more only by servers not UP
        # shown once more in their place -- none when the answer stops in the order read (A).
        for n, out in enumerate(got[:-1]):
            later = sum(len(member_cells(o)) for o in got[n + 1:])
            left = out["more"]["left"]
            self.assertLessEqual(left, later, n)
            self.assertLessEqual(later, left + not_up, n)
            if token_part(out["more"]["after"]) == "A":
                self.assertEqual(left, later, n)

    def test_one_page_is_the_answer_it_was(self):
        out = ask(self.Q, answers=big(6, 5))
        self.assertNotIn("more", out)
        self.assertEqual(member_cells(out), ["10.2.0.5:8080"] + [f"10.2.0.{i}:8080" for i in range(5)])
        self.assertNotIn("이어서", out["reply"])

    def test_every_server_is_shown_and_the_ones_not_up_once_more_where_they_stand(self):
        up, down = [f"10.2.0.{i}:8080" for i in range(35)], [f"10.2.0.{i}:8080" for i in range(35, 40)]
        for cap in (2800, 1200):
            with self.subTest(cap=cap):
                got = pages(self.Q, big(), cap)
                self.assertGreater(len(got), 2)
                cells = [c for out in got for c in member_cells(out)]
                self.assertEqual(cells[:3], down[:3])                                # not UP first, as before
                self.assertEqual([c for c in cells if c in up], up)                  # each once, in the order read
                self.assertEqual([cells.count(c) for c in down], [2] * 5)            # first, and again in their place
                self.assertEqual(cells[-5:], down)
                for n, out in enumerate(got):
                    self.assertLessEqual(wire(out), cap)
                    self.assertEqual(out["member_count"], 40)
                    self.assertEqual([p["ip"] + ":8080" for p in out["pools"]], member_cells(out))   # the rows shown
                    self.assertIn("| 풀 | 가상 서비스 | 서버 | 이름 | 상태 | 사유 |", out["reply"])
                    self.assertEqual("이어서" in out["reply"].split("\n")[0], n > 0)
                self.assertNotIn("more", got[-1])
                self.assert_left(got, 5)
                self.assertIn("제 자리에서 한 번 더", got[-1]["reply"])
                self.assertNotIn("제 자리에서 한 번 더", got[0]["reply"])
        # With every server UP there is nothing to show again: no answer that goes on says it would.
        for out in pages(self.Q, big(40, 40))[1:]:
            self.assertNotIn("제 자리에서 한 번 더", out["reply"])
        # At the default cap the five not UP fit the first answer, and what follows is the order read from the top.
        got = pages(self.Q, big())
        first = member_cells(got[0])
        self.assertEqual(first[:5], down)
        self.assertEqual(first[5:] + [c for out in got[1:] for c in member_cells(out)], up + down)
        self.assertIn(f"이어서 {len(first) - 5 + 1}번째부터(풀·서버 순서)", got[1]["reply"].split("\n")[0])

    def test_a_server_that_went_down_in_between_is_not_skipped(self):
        # Counted ("from the 15th on") the second answer would start one row late: the server now down moves to the
        # front of the ranking and every row after it shifts.
        before = big(40, 40)
        after = big(40, 40)
        after["/api/pool/pool-1/runtime/server"][30]["oper_status"] = {"state": "OPER_DOWN", "reason": ["Health monitor failed"]}
        got = pages(self.Q, before, later=after)
        shown = [c for out in got for c in member_cells(out)]
        self.assertEqual(shown, [f"10.2.0.{i}:8080" for i in range(40)])             # each once, none skipped
        self.assertIn("| big-pool | web-vs | 10.2.0.30:8080 | - | DOWN |", "\n".join(out["reply"] for out in got[1:]))
        self.assertIn("UP 아님 1대", got[1]["reply"].split("\n")[0])                 # the head is the state now

    def test_more_servers_not_up_than_one_answer_holds(self):
        got = pages(self.Q, big(40, 10))                                             # 30 of 40 down
        cells = [member_cells(out) for out in got]
        every = [f"10.2.0.{i}:8080" for i in range(40)]
        down, n = every[10:], len(cells[0])
        self.assertEqual(cells[0], down[:n])
        self.assertIn("이어서(UP 아닌 서버부터)", got[1]["reply"].split("\n")[0])
        rest = [c for page in cells[1:] for c in page]
        self.assertEqual(rest[:30 - n], down[n:])                                    # the rest of the ones not UP first
        # ... then the order read from the top: the UP ones for the first time, no server left out.
        tail = rest[30 - n:]
        self.assertEqual(tail, every[:len(tail)])
        self.assertGreaterEqual(len(tail), 10 + n)
        self.assertEqual({c for page in cells for c in page}, set(every))

    def test_the_same_server_in_two_pools_is_two_rows(self):
        # The place is the pool AND the server: the second pool's rows are not taken for the first's.
        servers = [{"ip": {"addr": f"10.3.0.{i}"}, "port": 80} for i in range(1, 13)]
        runtime = [{"server_ip": {"addr": f"10.3.0.{i}"}, "port": 80, "oper_status": {"state": "OPER_UP"}} for i in range(1, 13)]
        pools = [{"uuid": f"pool-{k}", "name": f"{k}-pool", "servers": servers} for k in "ab"]
        answers = dict(ANSWERS, **{"/api/pool": {"count": 2, "results": pools}})
        for pool in pools:
            answers[f"/api/pool/{pool['uuid']}"] = pool
            answers[f"/api/pool/{pool['uuid']}/runtime/server"] = runtime
        got = pages("Avi 풀 멤버 상태", answers)
        self.assertGreater(len(got), 1)
        rows = [tuple(c.strip() for c in line.split("|")[1:4:2]) for out in got for line in out["reply"].split("\n")
                if line.startswith(("| a-pool", "| b-pool"))]
        self.assertEqual(rows, [(f"{k}-pool", f"10.3.0.{i}:80") for k in "ab" for i in range(1, 13)])

    def test_past_the_last_row(self):
        token = C.after_token("A", "big-pool", "10.2.0.39:8080", 39)
        out = ask(f"{self.Q} [avi-members-after {token}]", answers=big())
        self.assertIn("더 보여줄 서버가 없습니다", out["reply"])
        self.assertEqual((out["kind"], out["pools"], out["member_count"]), ("members", [], 40))
        self.assertNotIn("more", out)

    def test_a_place_that_is_gone_or_cannot_be_read_is_said(self):
        # #1094 QA F1: the server the answer stopped at was taken out of the pool. The rows after it moved up by one, so
        # the answer goes on AT its place: the server after it is the first row, none is skipped, and it is said.
        first = ask(self.Q, answers=big(40, 40))
        cells = member_cells(first)
        last = cells[-1]
        n = int(last.split(".")[3].split(":")[0])
        gone = big(40, 40)
        pool = gone["/api/pool/pool-1"]                                      # the same object as the inventory's
        pool["servers"] = [x for x in pool["servers"] if x["ip"]["addr"] != f"10.2.0.{n}"]
        gone["/api/pool/pool-1/runtime/server"] = [x for x in gone["/api/pool/pool-1/runtime/server"]
                                                   if x["server_ip"]["addr"] != f"10.2.0.{n}"]
        out = ask(f"{self.Q} [avi-members-after {first['more']['after']}]", answers=gone)
        self.assertEqual(member_cells(out)[0], f"10.2.0.{n + 1}:8080")
        self.assertNotIn(last, member_cells(out))
        self.assertIn(f"이어 볼 자리의 서버({last})가 지금 목록에 없어 그 자리({n + 1}번째)부터 보였습니다", out["reply"])
        # The server that was last of all, gone: nothing left, said with the place that could not be used (QA F3).
        token = C.after_token("A", "big-pool", "10.2.0.40:8080", 40)
        out = ask(f"{self.Q} [avi-members-after {token}]", answers=big(40, 40))
        self.assertIn("더 보여줄 서버가 없습니다", out["reply"])
        self.assertIn("지금 목록에 없어", out["reply"])
        # A place that stands for no row of its pool, a pool not in this answer (QA F3: "마지막 서버까지" was said over
        # servers never shown), a place with no index, a mark that is no place: from the top, said.
        whole = member_cells(ask(self.Q, answers=big(40, 40)))
        for mark, said in ((C.after_token("A", "big-pool", "10.9.9.9:8080"), "지금 목록에 없어 처음부터 보였습니다"),
                           (C.after_token("A", "big-pool", "10.9.9.9:8080", -3), "지금 목록에 없어 처음부터 보였습니다"),
                           (C.after_token("A", "big-pool", "10.9.9.9:8080", 41), "지금 목록에 없어 처음부터 보였습니다"),
                           (C.after_token("A", "big-pool", "10.9.9.9:8080", 10 ** 9), "지금 목록에 없어 처음부터 보였습니다"),
                           (C.after_token("A", "other-pool", "10.2.0.20:8080", 20), "이어 볼 자리의 풀(other-pool)이 지금 답에 없어 처음부터"),
                           (C.after_token("A", "other-pool", "10.2.0.3:8080", 3), "이어 볼 자리의 풀(other-pool)이 지금 답에 없어 처음부터"),
                           ("abc", "이어 볼 자리를 읽지 못해 처음부터 보였습니다"), ("", "이어 볼 자리를 읽지 못해 처음부터 보였습니다")):
            out = ask(f"{self.Q} [avi-members-after {mark}]", answers=big(40, 40))
            self.assertIn(said, out["reply"], mark)
            self.assertEqual(member_cells(out)[:5], whole[:5])
            self.assertNotIn("이어서", out["reply"].split("\n")[0])
            self.assertNotIn("더 보여줄 서버가 없습니다", out["reply"])

    def test_a_server_not_up_that_is_gone_where_the_answer_stopped(self):
        # QA F1 in the part of the servers not UP (more of them than one answer holds): the next one not UP is first.
        first = ask(self.Q, answers=big(40, 10))
        cells = member_cells(first)
        n = int(cells[-1].split(".")[3].split(":")[0])
        gone = big(40, 10)
        pool = gone["/api/pool/pool-1"]
        pool["servers"] = [x for x in pool["servers"] if x["ip"]["addr"] != f"10.2.0.{n}"]
        gone["/api/pool/pool-1/runtime/server"] = [x for x in gone["/api/pool/pool-1/runtime/server"]
                                                   if x["server_ip"]["addr"] != f"10.2.0.{n}"]
        out = ask(f"{self.Q} [avi-members-after {first['more']['after']}]", answers=gone)
        self.assertEqual(member_cells(out)[0], f"10.2.0.{n + 1}:8080")
        self.assertIn("이어서(UP 아닌 서버부터)", out["reply"].split("\n")[0])

    def test_every_server_not_up_now_is_at_the_head_of_an_answer_that_goes_on(self):
        # #1094 QA F4, the admin's decision of 12-16 18:10: every answer that goes on names at its head every server not
        # UP now -- one shown UP on the first answer that went down before the next among them -- and the table still
        # shows each in its place in the order read.
        got = pages(self.Q, big(40, 40))
        later = big(40, 40)
        later["/api/pool/pool-1/runtime/server"][2]["oper_status"] = {"state": "OPER_DOWN", "reason": ["Health monitor failed"]}
        out = ask(f"{self.Q} [avi-members-after {got[0]['more']['after']}]", answers=later)
        self.assertEqual(out["reply"].split("\n")[1], "지금 UP 아닌 서버 1대: big-pool 10.2.0.2:8080 DOWN")
        self.assertIn("UP 아님 1대", out["reply"].split("\n")[0])
        self.assertNotIn("지금 UP 아닌 서버", got[1]["reply"])                   # all UP: no line
        later["/api/pool/pool-1/runtime/server"][3]["oper_status"] = {}          # a state not read is not UP either
        out = ask(f"{self.Q} [avi-members-after {got[0]['more']['after']}]", answers=later)
        self.assertEqual(out["reply"].split("\n")[1],                          # said apart, as the first line counts (N3)
                         "지금 UP 아닌 서버 1대 · 상태 못 읽음 1대: big-pool 10.2.0.2:8080 DOWN, big-pool 10.2.0.3:8080 ?")
        self.assertIn("UP 아님 1대", out["reply"].split("\n")[0])
        later["/api/pool/pool-1/runtime/server"][2]["oper_status"] = {"state": "OPER_UP"}
        out = ask(f"{self.Q} [avi-members-after {got[0]['more']['after']}]", answers=later)
        self.assertEqual(out["reply"].split("\n")[1], "지금 상태를 읽지 못한 서버 1대: big-pool 10.2.0.3:8080 ?")
        # Five down at the end of the order: named on every answer that goes on, and shown once more in their place.
        got = pages(self.Q, big())
        for out in got[1:]:
            self.assertEqual(out["reply"].split("\n")[1], "지금 UP 아닌 서버 5대: " + ", ".join(
                f"big-pool 10.2.0.{i}:8080 DOWN" for i in range(35, 40)))
        self.assertNotIn("지금 UP 아닌 서버", got[0]["reply"])                   # the first answer shows them first
        self.assertEqual(member_cells(got[-1])[-5:], [f"10.2.0.{i}:8080" for i in range(35, 40)])
        # More than the head holds: as many names as fit, the rest by their number; no row is lost for it.
        for cap in (2800, 1000):
            got = pages(self.Q, big(40, 10), cap)
            line = got[1]["reply"].split("\n")[1]
            self.assertTrue(line.startswith("지금 UP 아닌 서버 30대"), line)
            self.assertRegex(line, r"^지금 UP 아닌 서버 30대: big-pool 10\.2\.0\.10:8080 DOWN.* 외 \d+대$|— 이름은 표의 제 자리에$")
            self.assertLessEqual(len(line), cap // 4)
            self.assert_left(got, 30)
            self.assertEqual({c for out in got for c in member_cells(out)}, {f"10.2.0.{i}:8080" for i in range(40)})
            for out in got:
                self.assertLessEqual(wire(out), cap)
            self.assertNotIn("more", got[-1])

    def test_the_head_leaves_the_table_its_rows(self):
        # QA r2 N2, N4: the head's lines take what the table leaves -- at least half the rows a page would hold without
        # them -- so a page that goes on always has a row and a mark, and long pool names do not make a page of one row
        # where the table held more.
        def long_named(a, length):
            a = dict(a)
            pool = dict(a["/api/pool/pool-1"], name="big-pool-" + "ako-namespace-ingress-" * 10)
            pool["name"] = pool["name"][:length]
            a["/api/pool/pool-1"] = pool
            a["/api/pool"] = {"count": 1, "results": [pool]}
            return a
        for cap, length, down_from in ((2800, 200, 20), (1500, 200, 0), (1000, 40, 0)):
            with self.subTest(cap=cap, length=length):
                a = long_named(big(40, down_from), length)
                got = pages(self.Q, a, cap)
                self.assertEqual({c for out in got for c in member_cells(out)}, {f"10.2.0.{i}:8080" for i in range(40)})
                for out in got[:-1]:
                    self.assertTrue(member_cells(out) and out.get("more"))
                    self.assertLessEqual(wire(out), cap)
                self.assertNotIn("more", got[-1])
                first = len(member_cells(got[0]))
                for out in got[1:-1]:
                    self.assertGreaterEqual(len(member_cells(out)), max(1, (first + 1) // 2) - 1, out["reply"][:300])
                self.assert_left(got, 40 - down_from)
        # The place's server gone, every server down, a small cap (QA r2 N2's case): a row and a mark still.
        got = pages(self.Q, big(40, 0), 1000)
        later = big(40, 0)
        del later["/api/pool/pool-1/runtime/server"][int(len(member_cells(got[0])) - 1)]
        cfg = Config(host="ctl.example", user="ro", password="pw", max_response_chars=1000)
        out = asyncio.run(S.AviService(cfg, AviClient(cfg, transport=controller([], answers=later))).query(
            f"{self.Q} [avi-members-after {got[0]['more']['after']}]"))
        out.pop("rows", None)                                                 # as pages() measures it
        self.assertIn("지금 목록에 없어", out["reply"])
        self.assertTrue(member_cells(out) and out.get("more"))
        self.assertLessEqual(wire(out), 1000)

    def test_the_place_cut_in_the_order_read_leaves_what_follows(self):
        # QA r2 N1: fifteen servers, the first three down. The first answer shows the three and some UP ones after them and
        # stops in the order read; the next goes on after that place, so the three do not come again (they stand before
        # it) -- `left` is what follows, not the three counted once more.
        for down in (3, 10):
            a = big(15, 15)
            for i in range(down):
                a["/api/pool/pool-1/runtime/server"][i]["oper_status"] = {"state": "OPER_DOWN"}
            for cap in (2800, 1500, 1000):
                with self.subTest(down=down, cap=cap):
                    self.assert_left(pages(self.Q, a, cap), down)
        got = pages(self.Q, self._front(3), 1500)
        self.assertEqual(token_part(got[0]["more"]["after"]), "A")
        self.assertEqual(got[0]["more"]["left"], sum(len(member_cells(o)) for o in got[1:]))

    def _front(self, down):
        a = big(15, 15)
        for i in range(down):
            a["/api/pool/pool-1/runtime/server"][i]["oper_status"] = {"state": "OPER_DOWN"}
        return a

    def test_an_answer_that_goes_on_from_the_ones_not_up_shows_each_row_once_and_each_one_again_in_its_place(self):
        # A state not read (?) comes after the DOWN ones among the servers shown first, so the one at the top of the order
        # is the last of them: the answer that goes on from it shows it, then the order from the top without it -- no
        # row twice in one answer, and every server not UP once more in its place.
        a = big(15, 15)
        rt = a["/api/pool/pool-1/runtime/server"]
        rt[0]["oper_status"] = {}
        for i in range(1, 7):
            rt[i]["oper_status"] = {"state": "OPER_DOWN"}
        for cap in (1500, 1000):
            with self.subTest(cap=cap):
                got = pages(self.Q, a, cap)
                cells = [c for out in got for c in member_cells(out)]
                for out in got:
                    self.assertEqual(len(member_cells(out)), len(set(member_cells(out))), out["reply"][:400])
                counts = [cells.count(f"10.2.0.{i}:8080") for i in range(15)]
                # The DOWN ones come again in their place; the one at the top, shown last among them where the order
                # from the top goes on without it, may not -- once at least, never twice in one answer.
                self.assertEqual(counts[1:], [2] * 6 + [1] * 8)
                self.assertIn(counts[0], (1, 2))
                self.assert_left(got, 7)

    def test_long_pool_names_and_notes_leave_a_row(self):
        # QA r2 N2: the pools a choice left out, named at the head, and the notes are what the table gives way to last --
        # by their number, then folded -- so a page has a row and the mark to go on.
        def pools(n, per, length, empty=(), down=()):
            a = dict(ANSWERS)
            names = [(f"ako-{k:02d}-" + "namespace-application-ingress-" * 10)[:length] for k in range(1, n + 1)]
            a["/api/pool"] = {"count": n, "results": [
                {"uuid": f"pool-{k}", "name": nm,
                 "servers": [] if k in empty else [{"ip": {"addr": f"10.{k}.0.{i}"}, "port": 80} for i in range(per)]}
                for k, nm in enumerate(names, 1)]}
            inv = []
            for k, nm in enumerate(names, 1):
                a[f"/api/pool/pool-{k}"] = a["/api/pool"]["results"][k - 1]
                a[f"/api/pool/pool-{k}/runtime/server"] = [] if k in empty else [
                    {"server_ip": {"addr": f"10.{k}.0.{i}"}, "port": 80,
                     "oper_status": {"state": "OPER_DOWN" if k in down else "OPER_UP"}} for i in range(per)]
                inv.append({"uuid": f"pool-{k}", "config": {"name": nm}, "runtime": {
                    "oper_status": {"state": "OPER_UP"}, "num_servers": per, "num_servers_up": 0 if k in down else per}})
            a["/api/pool-inventory"] = {"count": n, "results": inv}
            return a, names
        q = "Avi 풀 멤버 상태"

        def rows_of(out):
            return [line.split("|")[3].strip() for line in out["reply"].split("\n") if line.startswith("| ako-")]
        # Eight pools, six shown; the two left out go down before the next answer: named if the table keeps its rows,
        # else by their number.
        first, names = pools(8, 6, 220)
        later, _n = pools(8, 6, 220, down=(7, 8))
        got = pages(q, first, 1500, later=later)
        self.assertEqual(len({c for out in got for c in rows_of(out)}), 36)
        for out in got[1:]:
            self.assertIn("이 표에 없는 풀 중 지금 서버가 UP 아닌 풀 2개", out["reply"])
            self.assertLessEqual(wire(out), 1500)
        for out in got[:-1]:
            self.assertTrue(rows_of(out) and out.get("more"))
        self.assertTrue(any("이 표에 없는 풀 중 지금 서버가 UP 아닌 풀 2개 — 풀 이름으로" in out["reply"] for out in got[1:]))
        # Nine pools of thirteen, six shown, the three left out and two shown going down before the next answer: the
        # head's names take no more than leaves the table half the rows of the first answer (QA r2 N4).
        first, names = pools(9, 13, 100)
        later, _n = pools(9, 13, 100, down=(1, 2, 7, 8, 9))
        got = pages(q, first, 2000, later=later)
        self.assertEqual(len({c for out in got for c in rows_of(out)}), 78)
        floor = len(rows_of(got[0])) // 2                                    # half the first, rounded down
        for out in got[1:-1]:
            self.assertGreaterEqual(len(rows_of(out)), floor, out["reply"][:600])
            self.assertIn("지금 UP 아닌 서버 26대", out["reply"])
        # Five pools with no server, long names: the notes would leave no row; folded, the table goes on.
        a, names = pools(6, 10, 120, empty=(1, 2, 3, 4, 5))
        got = pages(q, a, 1200)
        self.assertEqual(len({c for out in got for c in rows_of(out)}), 10)
        for out in got[:-1]:
            self.assertTrue(rows_of(out) and out.get("more"))
            self.assertLessEqual(wire(out), 1200)
        self.assertIn("줄임)", got[0]["reply"])
        # The same with the servers down: the answers that go on fold the notes too, after the names went to a number.
        a, names = pools(6, 10, 120, empty=(1, 2, 3, 4, 5), down=(6,))
        got = pages(q, a, 1200)
        self.assertEqual(len({c for out in got for c in rows_of(out)}), 10)
        for out in got[:-1]:
            self.assertTrue(rows_of(out) and out.get("more"))
            self.assertLessEqual(wire(out), 1200)
        self.assertIn("지금 UP 아닌 서버 10대 — 이름은 표의 제 자리에", got[1]["reply"])

    def test_the_mark_never_takes_the_only_row_of_the_first_answer(self):
        # QA r3 Q2 of #1094: a long pool name in the mark at a low cap left the first answer no row and no mark. Then it
        # is main's answer -- one row, the cut said, no mark; where the mark fits beside a row, the mark.
        def named(length, down_from=37):
            a = big(40, down_from)
            pool = dict(a["/api/pool/pool-1"], name=("big-pool-" + "ako-namespace-application-ingress-" * 8)[:length])
            a["/api/pool/pool-1"], a["/api/pool"] = pool, {"count": 1, "results": [pool]}
            return a, pool["name"]

        def first(a, q, cap):
            cfg = Config(host="ctl.example", user="ro", password="pw", max_response_chars=cap)
            out = asyncio.run(S.AviService(cfg, AviClient(cfg, transport=controller([], answers=a))).query(q))
            out.pop("rows", None)
            return out
        for length, cap, rows, mark in ((158, 1000, 1, False), (158, 1200, 1, False), (158, 1500, 1, True),
                                        (220, 2800, 3, True), (30, 1000, 2, True)):
            a, name = named(length)
            for q in (f"{name} 멤버 상태", f"{name} 서버 목록 보여줘", f"show members of {name}"):
                with self.subTest(length=length, cap=cap, q=q[-8:]):
                    out = first(a, q, cap)
                    shown = [line for line in out["reply"].split("\n") if line.startswith("| big-pool")]
                    self.assertEqual(len(shown), rows)
                    self.assertEqual("more" in out, mark)
                    self.assertLessEqual(wire(out), cap)
                    if not mark:
                        self.assertIn("…외 39대는 줄였습니다(상한).", out["reply"])
        # The same on an answer that goes on, its head said: a row rather than none.
        a, name = named(158)
        token = C.after_token("A", name, "10.2.0.5:8080", 5, 2)
        out = first(a, f"{name} 멤버 상태 [avi-members-after {token}]", 1200)
        shown = [line for line in out["reply"].split("\n") if line.startswith("| big-pool")]
        self.assertEqual(len(shown), 1)
        self.assertNotIn("more", out)
        self.assertIn("지금 UP 아닌 서버 3대 — 이름은 표의 제 자리에", out["reply"])
        self.assertLessEqual(wire(out), 1200)
        # ... and with no mark it is the last page: it says so, not that a server comes once more on a later one (#1094
        # QA r4 P3-1) -- the whole line where it fits beside the row, short where only that does (#1106 QA r1 Q1). So
        # does one whose head leaves the table no row at all, whatever is said: the whole line.
        long_a, long_name = named(170)
        long_q = f"{long_name} 멤버 상태 [avi-members-after {C.after_token('A', long_name, '10.2.0.37:8080', 37, 2)}]"
        q = f"{name} 멤버 상태 [avi-members-after {token}]"
        for asked, q_, cap, rows, last in ((a, q, 1200, 1, C.NO_MORE_HERE), (a, q, 1000, 1, C.NO_MORE_SHORT),
                                           (long_a, long_q, 1000, 0, C.NO_MORE_HERE)):
            with self.subTest(cap=cap, rows=rows):
                out = first(asked, q_, cap)
                shown = [line for line in out["reply"].split("\n") if line.startswith("| big-pool")]
                self.assertEqual(len(shown), rows)
                self.assertNotIn("more", out)
                self.assertEqual(out["reply"].rstrip().split("\n")[-1], "- " + last)
                self.assertNotIn(C.AGAIN_IN_PLACE, out["reply"])
                self.assertLessEqual(wire(out), cap)
        # A page that goes on with its mark still says what the pages after it do.
        out = first(a, f"{name} 멤버 상태 [avi-members-after {token}]", 2800)
        self.assertIn("more", out)
        self.assertIn(C.AGAIN_IN_PLACE, out["reply"])
        self.assertNotIn(C.NO_MORE_HERE, out["reply"])

    def test_with_no_mark_a_row_comes_before_the_note_that_it_stops_here(self):
        # #1106 QA r1 Q1: one pool of 40, its first three not UP, asked on after a row near its end. Before #1106 the
        # unmarked answer kept one row; the line that it stops here (NO_MORE_HERE) took that row's room. The row comes
        # first: the line said short where that fits, not said where even that does -- then the cut line under the
        # table ("…외 N대는 줄였습니다(상한)") is the answer's last word, and still no mark.
        def asked(length, cap, idx=37):
            a = big(40, 99)
            runtime = a["/api/pool/pool-1/runtime/server"]
            for i in range(3):
                runtime[i] = dict(runtime[i], oper_status={"state": "OPER_DOWN", "reason": ["Health monitor failed"]})
            pool = dict(a["/api/pool/pool-1"], name=("big-pool-" + "ako-namespace-application-ingress-" * 8)[:length])
            a["/api/pool/pool-1"], a["/api/pool"] = pool, {"count": 1, "results": [pool]}
            token = C.after_token("A", pool["name"], f"10.2.0.{idx}:8080", idx, 2)
            cfg = Config(host="ctl.example", user="ro", password="pw", max_response_chars=cap)
            out = asyncio.run(S.AviService(cfg, AviClient(cfg, transport=controller([], answers=a))).query(
                f"{pool['name']} 멤버 상태 [avi-members-after {token}]"))
            out.pop("rows", None)
            return out
        for length, cap, last in ((120, 1000, "- " + C.NO_MORE_HERE), (158, 1200, "- " + C.NO_MORE_HERE),
                                  (160, 1000, "- " + C.NO_MORE_SHORT), (170, 1000, "…외 1대는 줄였습니다(상한)."),
                                  (200, 1050, "…외 1대는 줄였습니다(상한)."), (220, 1100, "…외 1대는 줄였습니다(상한)."),
                                  (230, 1100, "…외 1대는 줄였습니다(상한).")):
            with self.subTest(length=length, cap=cap):
                out = asked(length, cap)
                shown = [line for line in out["reply"].split("\n") if line.startswith("| big-pool")]
                self.assertEqual(len(shown), 1)
                self.assertIn("10.2.0.38", shown[0])
                self.assertNotIn("more", out)
                self.assertEqual(out["reply"].rstrip().split("\n")[-1], last)
                self.assertNotIn(C.AGAIN_IN_PLACE, out["reply"])
                self.assertLessEqual(wire(out), cap)

    def test_with_no_mark_the_notes_fold_to_keep_a_row(self):
        # #1094 QA r4 P3-2: last_resort tries the notes folded too. Pools with no server leave a note each; beside a long
        # pool name at 1,000 characters the unmarked page has a row only with them folded.
        a = big(40, 37)
        length = 120
        pool = dict(a["/api/pool/pool-1"], name=("big-pool-" + "ako-namespace-application-ingress-" * 8)[:length])
        empty = [{"uuid": f"pool-e{j}", "name": (f"empty-{j}-" + "ako-namespace-application-ingress-" * 8)[:length],
                  "servers": []} for j in range(3)]
        a["/api/pool/pool-1"] = pool
        for p in empty:
            a[f"/api/pool/{p['uuid']}"], a[f"/api/pool/{p['uuid']}/runtime/server"] = p, []
        a["/api/pool"] = {"count": 4, "results": [pool] + empty}
        cfg = Config(host="ctl.example", user="ro", password="pw", max_response_chars=1000)
        token = C.after_token("A", pool["name"], "10.2.0.5:8080", 5, 2)
        for q, last in (("Avi 풀 멤버 상태", "에 서버가 없음"),
                        (f"Avi 풀 멤버 상태 [avi-members-after {token}]", C.NO_MORE_HERE)):
            with self.subTest(q=q[-12:]):
                out = asyncio.run(S.AviService(cfg, AviClient(cfg, transport=controller([], answers=a))).query(q))
                out.pop("rows", None)
                shown = [line for line in out["reply"].split("\n") if line.startswith("| big-pool")]
                self.assertEqual(len(shown), 1)
                self.assertNotIn("more", out)
                self.assertRegex(out["reply"], r"\(노트 \d개 줄임\)")
                self.assertTrue(out["reply"].rstrip().endswith(last))
                self.assertLessEqual(wire(out), 1000)
        # A first answer that has no row even then stays main's: the notes as they are, not folded.
        length = 220
        pool = dict(pool, name=("big-pool-" + "ako-namespace-application-ingress-" * 8)[:length])
        for p in empty:
            p["name"] = (p["name"][:8] + "ako-namespace-application-ingress-" * 8)[:length]
        a["/api/pool/pool-1"], a["/api/pool"] = pool, {"count": 4, "results": [pool] + empty}
        out = asyncio.run(S.AviService(cfg, AviClient(cfg, transport=controller([], answers=a))).query("Avi 풀 멤버 상태"))
        out.pop("rows", None)
        self.assertFalse([line for line in out["reply"].split("\n") if line.startswith("| big-pool")])
        self.assertNotIn("more", out)
        self.assertIn("- 풀 empty-0-", out["reply"])          # folded, only the last note (empty-2) would be left
        self.assertLessEqual(wire(out), 1000)

    def test_asked_past_the_last_row_the_head_still_fits(self):
        a = big(40, 0)
        pool = dict(a["/api/pool/pool-1"], name="big-pool-" + "ako-namespace-ingress-" * 8)
        a["/api/pool/pool-1"], a["/api/pool"] = pool, {"count": 1, "results": [pool]}
        token = C.after_token("A", pool["name"], "10.2.0.39:8080", 39, 0)
        cfg = Config(host="ctl.example", user="ro", password="pw", max_response_chars=1000)
        out = asyncio.run(S.AviService(cfg, AviClient(cfg, transport=controller([], answers=a))).query(
            f"{self.Q} [avi-members-after {token}]"))
        out.pop("rows", None)
        self.assertIn("더 보여줄 서버가 없습니다", out["reply"])
        self.assertIn("지금 UP 아닌 서버 40대", out["reply"])
        self.assertLessEqual(wire(out), 1000)

    def test_more_pools_than_one_answer_reads_go_on_with_the_same_pools(self):
        # #1094 QA F2: eight pools, six read (MAX_POOLS), the ones with a server down first. A server of a pool the first
        # answer left out goes down before the next: the next reads the same six in the same order (the mark carries the
        # choice), so no row is skipped or shown twice, and the pool now hurt is named at its head.
        def answers(down=None):
            a = dict(ANSWERS)
            names = [f"app{k}-pool" for k in range(1, 9)]
            a["/api/pool"] = {"count": 8, "results": [
                {"uuid": f"pool-{k}", "name": nm, "servers": [{"ip": {"addr": f"10.{k}.0.{i}"}, "port": 80} for i in range(10)]}
                for k, nm in enumerate(names, 1)]}
            inv = []
            for k, nm in enumerate(names, 1):
                a[f"/api/pool/pool-{k}"] = a["/api/pool"]["results"][k - 1]
                a[f"/api/pool/pool-{k}/runtime/server"] = [
                    {"server_ip": {"addr": f"10.{k}.0.{i}"}, "port": 80,
                     "oper_status": {"state": "OPER_DOWN" if (k, i) == down else "OPER_UP"}} for i in range(10)]
                up = 10 - (1 if down and down[0] == k else 0)
                inv.append({"uuid": f"pool-{k}", "config": {"name": nm}, "runtime": {"oper_status": {"state": "OPER_UP"},
                                                                                       "num_servers": 10, "num_servers_up": up}})
            a["/api/pool-inventory"] = {"count": 8, "results": inv}
            return a
        q = "Avi 풀 멤버 상태"
        got = pages(q, answers(), later=answers(down=(7, 3)))
        rows = [line.split("|")[1].strip() + " " + line.split("|")[3].strip() for out in got for line in out["reply"].split("\n")
                if line.startswith("| app")]
        self.assertEqual(rows, [f"app{k}-pool 10.{k}.0.{i}:80" for k in range(1, 7) for i in range(10)])
        for out in got[1:]:
            self.assertIn("이 표에 없는 풀 중 지금 서버가 UP 아닌 풀 1개: app7-pool", out["reply"])
        self.assertNotIn("이 표에 없는 풀", got[0]["reply"])
        # Asked anew, the first answer puts the hurt pool first, as before.
        self.assertTrue(ask(q, answers=answers(down=(7, 3)))["reply"].split("\n")[4].startswith("| app7-pool"))
        # The pools are another list now (one more): from the top, said.
        nine = answers()
        nine["/api/pool"]["results"].append({"uuid": "pool-9", "name": "app9-pool", "servers": []})
        nine["/api/pool"]["count"] = 9
        out = ask(f"{q} [avi-members-after {got[0]['more']['after']}]", answers=nine)
        self.assertIn("풀 수가 바뀌어(8개 → 9개) 처음부터 보였습니다", out["reply"])
        self.assertNotIn("이어서", out["reply"].split("\n")[0])

    def test_a_pool_with_no_server_is_no_end_of_the_table(self):
        # QA F5: an answer that goes on from nothing is the first answer, whatever its rows -- a pool with no server says so.
        empty = dict(ANSWERS, **{"/api/pool": {"count": 1, "results": [{"uuid": "pool-1", "name": "empty-pool", "servers": []}]},
                                 "/api/pool/pool-1": {"uuid": "pool-1", "name": "empty-pool", "servers": []},
                                 "/api/pool/pool-1/runtime/server": []})
        out = ask("empty-pool 멤버 상태", answers=empty)
        self.assertNotIn("더 보여줄 서버가 없습니다", out["reply"])
        self.assertIn("풀 empty-pool 에 서버가 없음", out["reply"])

    def test_the_mark_is_no_part_of_the_question(self):
        token = C.after_token("A", "풀 10.1.1.1 vrf 알림", "10.1.1.1:80", 0)
        self.assertEqual(C.split_after(f"big-pool 멤버 상태 [avi-members-after {token}]"),
                         ("big-pool 멤버 상태", {"part": "A", "pool": "풀 10.1.1.1 vrf 알림", "member": "10.1.1.1:80", "index": 0,
                                               "rank": 0, "pools": None}))
        self.assertEqual(C.split_after("big-pool 멤버 상태"), ("big-pool 멤버 상태", None))
        self.assertEqual(C.split_after(f"[avi-members-after {C.after_token('N', 'p', '10.0.0.1', None, 1)}] p 멤버")[1],
                         {"part": "N", "pool": "p", "member": "10.0.0.1", "index": None, "rank": 1, "pools": None})
        chosen = {"n": 8, "idx": [0, 2, 5]}
        self.assertEqual(C.split_after(f"p 멤버 [avi-members-after {C.after_token('A', 'p', '10.0.0.1', 3, 2, chosen)}]")[1]["pools"],
                         chosen)
        for bad in ({"n": 8, "idx": [8]}, {"n": 8, "idx": []}, {"n": "8", "idx": [0]}, {"idx": [0]}, [0, 1], {"n": 8, "idx": [-1]}):
            self.assertEqual(C.split_after(f"p 멤버 [avi-members-after {C.after_token('A', 'p', '10.0.0.1', 3, 2, bad)}]"),
                             ("p 멤버", {}), bad)
        for bad in (C.after_token("X", "p", "10.0.0.1"), C.after_token("A", "p", ""), C.after_token("A", 3, "10.0.0.1")):
            self.assertEqual(C.split_after(f"p 멤버 [avi-members-after {bad}]"), ("p 멤버", {}))
        # An answer that is not the members table takes no place: the same answer with or without the mark.
        for q in ("Avi 풀 상태 보여줘", "Avi 상태 요약해줘", "Avi VS 목록"):
            self.assertEqual(ask(f"{q} [avi-members-after {token}]"), ask(q), q)


class TestReview930Round1(unittest.TestCase):
    def test_a_pool_name_with_a_particle(self):
        for q in ("web-pool의 멤버들 상태", "web-pool은 멤버 상태 어때", "web-pool에서 다운된 멤버"):
            out = ask(q)
            self.assertEqual(out.get("found"), 1, q)
            self.assertIn("UP 아님 1대", out["reply"], q)

    def test_members_of_a_service_by_its_name(self):
        out = ask("web-vs 의 풀 서버 상태", name="web-vs")
        self.assertIn("web-vs", out["reply"])
        self.assertIn("10.1.1.2:80", out["reply"])

    def test_partial_inventory_is_not_complete(self):
        many = dict(ANSWERS, **{"/api/virtualservice-inventory": dict(VS, count=1500, next="x")})
        out = ask("Avi 상태 요약해줘", answers=many)
        self.assertFalse(out["complete"])
        self.assertIn("일부만 읽어", out["reply"])

    def test_unused_pool_is_no_problem(self):
        inv = {"count": 1, "results": [{"uuid": "p9", "config": {"name": "spare-pool"},
                                        "runtime": {"oper_status": {"state": "OPER_UNUSED"}, "num_servers": 2, "num_servers_up": 0}}]}
        out = ask("Avi 상태 요약해줘", answers=dict(ANSWERS, **{"/api/pool-inventory": inv}))
        self.assertNotIn("spare-pool", [p["name"] for p in out["problems"]])

    def test_an_object_name_or_a_time_word(self):
        self.assertFalse(C.asks_summary("web-vs 상태 정리해줘"))
        self.assertTrue(C.asks_summary("어제 Avi 장애 요약"))
        self.assertIn("지금 상태입니다", ask("어제 Avi 장애 요약")["reply"])

    def test_english_and_not_needed(self):
        for q in ("I cannot connect to VIP 10.0.0.10", "VIP 10.0.0.10 does not connect", "Is 10.0.0.10 reachable?"):
            self.assertTrue(C.asks_check(q), q)
        self.assertFalse(C.asks_check("web-vs 점검 필요 없어 목록만", name="web-vs"))

    def test_an_empty_pool_is_said_as_empty(self):
        empty = dict(POOLS["results"][0], servers=[])
        answers = dict(ANSWERS, **{"/api/pool/pool-1": empty, "/api/pool/pool-1/runtime/server": []})
        out = ask("VIP 10.0.0.10 접속이 안 돼", answers=answers)
        self.assertIn("서버가 없음", out["reply"])
        self.assertNotIn("읽지 못함(", out["reply"].split("풀 web-pool")[0][-5:])

    def test_explicit_empty_engines_is_a_fault(self):
        vs = {"count": 1, "results": [dict(VS["results"][0], runtime={"oper_status": {"state": "OPER_UP"},
                                                                       "vip_summary": [{"service_engine": []}]})]}
        out = ask("VIP 10.0.0.10 접속이 안 돼", answers=dict(ANSWERS, **{"/api/virtualservice-inventory": vs}))
        self.assertIn("✖ web-vs: 배치된 서비스 엔진이 없음", out["reply"])

    def test_an_engine_name_gets_a_fitting_hint(self):
        out = ask("ks-avi-se1 점검", name="ks-avi-se1")
        self.assertNotIn("풀 멤버 ks-avi-se1", out["reply"])
        self.assertIn("서비스 엔진", out["reply"])


def paged_pools(total):
    """A controller with `total` pools, 200 a page, each with one server; honours name.icontains like a controller."""
    allp = [{"uuid": f"p{i}", "name": f"app{i:04d}-pool", "servers": [{"ip": {"addr": f"10.9.{i // 250}.{i % 250}"}, "port": 80}]}
            for i in range(total)]

    def page(req):
        key = (req.url.params.get("name.icontains") or "").lower()
        rows = [p for p in allp if key in p["name"]] if key else allp
        n, size = int(req.url.params.get("page", "1")), int(req.url.params.get("page_size", "200"))
        start = (n - 1) * size
        return {"count": len(rows), "results": rows[start:start + size], "next": "x" if start + size < len(rows) else None}
    return page


class TestReview930Round2(unittest.TestCase):
    def test_product_and_hyphenated_words_keep_the_summary(self):
        for q in ("NSX-ALB 상태 요약해줘", "nsx-alb overview", "AVI-LB 전체 현황 알려줘", "ks-avi-ctl 상태 요약",
                  "Avi Load-Balancer 전체 현황", "Avi 상태 요약해서 e-mail 로 보낼 거야", "Avi 문제 요약 one-page 로"):
            self.assertTrue(C.asks_summary(q), q)
        for q in ("web-vs 요약", "app_pool 요약", "ks-avi-se1 상태 정리"):
            self.assertFalse(C.asks_summary(q), q)

    def test_a_named_pool_past_the_first_thousand(self):
        out = ask("app1400-pool 멤버 상태", answers=dict(ANSWERS, **{"/api/pool": paged_pools(1500)}))
        self.assertEqual(out["found"], 1)
        self.assertTrue(out["complete"])

    def test_members_partial_read_is_said_and_not_complete(self):
        out = ask("Avi 풀 멤버 상태 보여줘", answers=dict(ANSWERS, **{"/api/pool": paged_pools(1500)}))
        self.assertFalse(out["complete"])
        self.assertIn("일부만 읽었습니다", out["reply"])

    def test_one_verdict_an_engine_shared_by_services(self):
        shop = [dict(VS["results"][0], uuid=f"vs-{n}", config=dict(VS["results"][0]["config"], name=n)) for n in ("shop-http-vs", "shop-https-vs")]
        out = ask("VIP 10.0.0.10 접속이 안 돼", answers=dict(ANSWERS, **{"/api/virtualservice-inventory": {"count": 2, "results": shop}}))
        self.assertEqual(out["reply"].count("서비스 엔진 ks-avi-se2(대기)"), 1)

    def test_english_do_not_check(self):
        self.assertFalse(C.asks_check("do not check 10.0.0.10, show VS list"))
        self.assertFalse(C.asks_check("don't check web-vs, just list VS", name="web-vs"))

    def test_the_cut_count_is_right(self):
        out = ask("big-pool 멤버 상태", answers=big())
        shown = len(out["pools"])
        self.assertIn(f"…외 {40 - shown}대", out["reply"])

    def test_many_unread_pools_still_fit(self):
        vs = []
        for k in range(3):
            v = dict(VS["results"][0], uuid=f"v{k}")
            v["config"] = dict(v["config"], name=f"very-long-service-name-number-{k:02d}-shop",
                               pool_ref=None)
            v["pools"] = [{"uuid": f"pool-x{k}{j}"} for j in range(2)]
            v["runtime"] = {"oper_status": {"state": "OPER_DOWN", "reason": ["x" * 100]},
                            "vip_summary": [{"ip_address": {"addr": "10.0.0.10"}, "service_engine": [{"uuid": "se-1", "primary": True}]}]}
            vs.append(v)
        answers = dict(ANSWERS, **{"/api/virtualservice-inventory": {"count": 3, "results": vs}})
        for k in range(3):
            for j in range(2):
                answers[f"/api/pool/pool-x{k}{j}"] = {"uuid": f"pool-x{k}{j}", "name": f"long-pool-name-for-service-{k}-{j}",
                                                     "servers": [{"ip": {"addr": "10.3.0.1"}, "port": 80}]}
        for cap in (1000, 1500, 2800):
            cfg = Config(host="ctl.example", user="ro", password="pw", max_response_chars=cap)
            out = asyncio.run(S.AviService(cfg, AviClient(cfg, transport=controller([], answers=answers))).query("VIP 10.0.0.10 접속이 안 돼"))
            self.assertLessEqual(wire(out), cap, cap)
            self.assertIn("점검 —", out["reply"].splitlines()[0])


class TestReview930Round3(unittest.TestCase):
    def test_summary_takes_only_its_own_hyphenated_words(self):
        for q in ("web-vs01 상태 요약", "shop-frontend 상태 요약", "web01-https 상태 정리해줘", "ks-web-lb 상태 요약"):
            self.assertFalse(C.asks_summary(q), q)
        for q in ("NSX-ALB 상태 요약해줘", "ks-avi-ctl 상태 요약", "Avi 상태 요약해서 e-mail 로 보낼 거야", "Avi 전체 현황 VCF-9"):
            self.assertTrue(C.asks_summary(q), q)

    def test_a_symptom_with_dont_is_still_a_check(self):
        for q in ("clients don't connect to VIP 10.0.0.10", "users do not connect to 10.0.0.10", "connections don't reach VIP 10.0.0.10",
                  "10.0.0.10 doesn't connect"):
            self.assertTrue(C.asks_check(q), q)
        self.assertFalse(C.asks_check("don't check web-vs, just list VS", name="web-vs"))

    def test_a_failed_pool_read_behind_a_service_is_never_none(self):
        answers = dict(ANSWERS, **{"/api/pool": {"count": 0, "results": []}})
        answers.pop("/api/pool/pool-1")
        out = ask("web-vs 의 풀 서버 상태", name="web-vs", answers=answers)
        self.assertFalse(out["complete"])
        self.assertNotIn("풀이 없습니다", out["reply"])
        self.assertIn("읽지 못함", out["reply"])

    def test_the_product_or_a_particle_in_name(self):
        self.assertEqual(ask("Avi 상태 요약해줘", name="NSX-ALB")["kind"], "summary")
        self.assertEqual(ask("멤버 상태", name="web-pool의")["found"], 1)

    def test_a_folded_table_says_which(self):
        t = C.Table([{"name": "a"}, {"name": "b"}], [("name", "가상 서비스")], "개", 0)
        self.assertIn("가상 서비스 2개", t.text())

    def test_summary_rows_take_turns_by_kind(self):
        out = ask("Avi 상태 요약해줘", answers=big(n_vs_down=40))
        kinds = [p["kind"] for p in out["problems"][:3]]
        self.assertIn("서비스 엔진", kinds)

    def test_front_services_beyond_two(self):
        vs = {"count": 4, "results": [dict(VS["results"][0], uuid=f"v{k}", config=dict(VS["results"][0]["config"], name=f"front-{k}-vs"))
                                       for k in range(4)]}
        out = ask("web-pool 멤버 상태", answers=dict(ANSWERS, **{"/api/virtualservice-inventory": vs}))
        self.assertIn("외 2개", out["reply"])

    def test_unread_engine_note_survives_a_small_cap(self):
        cfg = Config(host="ctl.example", user="ro", password="pw", max_response_chars=1500)
        out = asyncio.run(S.AviService(cfg, AviClient(cfg, transport=controller([], missing=("/api/serviceengine-inventory",))))
                          .query("VIP 10.0.0.10 접속이 안 돼"))
        self.assertIn("서비스 엔진 읽지 못함", out["reply"])
        self.assertFalse(out["complete"])


class TestReview932Round1(unittest.TestCase):
    def test_the_product_as_name_never_filters_a_table_to_zero(self):
        for q, name in (("Avi 접속 안 돼", "Avi"), ("Avi 왜 안 돼?", "Avi"), ("NSX-ALB 점검해줘", "NSX-ALB"),
                        ("Avi 연결 문제 원인", "NSX ALB"), ("Avi 다운된 VS", "Avi Controller")):
            out = ask(q, name=name)
            self.assertNotIn("0개", out["reply"].splitlines()[0], (q, name))
        self.assertEqual(ask("멤버 상태", name="web-pool 의")["found"], 1)

    def test_a_folded_table_says_its_own_name(self):
        import re as _re
        seen = set()
        for cap in (700, 900, 1100, 1300):
            cfg = Config(host="ctl.example", user="ro", password="pw", max_response_chars=cap)
            out = asyncio.run(S.AviService(cfg, AviClient(cfg, transport=controller([], answers=big()))).query("VIP 10.0.0.10 접속이 안 돼"))
            seen |= set(_re.findall(r"\(([^()]+?) \d+[개대건][은는] 상한으로 줄였습니다\.\)", out["reply"]))
        self.assertTrue(seen)
        self.assertLessEqual(seen, {"가상 서비스", "서비스 엔진 배치", "풀 서버", "관련 알림"})
        t = C.Table([{"a": 1}], [("a", "시각")], "건", 0, title="관련 알림")
        self.assertEqual(t.text(), "(관련 알림 1건은 상한으로 줄였습니다.)")

    def test_do_not_summarize_is_no_summary(self):
        for q in ("don't summarize Avi, just list everything", "Avi: do not summarize, show raw state"):
            self.assertFalse(C.asks_summary(q), q)

    def test_controller_host_names(self):
        for q in ("ks-avi-ctl-01 상태 요약", "avi-ctl01.corp.local 전체 현황", "Avi 상태 요약 vSphere-8 환경", "give me a high-level Avi overview"):
            self.assertTrue(C.asks_summary(q), q)
        for q in ("billing-controller 상태 요약", "web-ctrl 상태 요약"):
            self.assertFalse(C.asks_summary(q), q)

    def test_a_check_with_more_pools_than_read_is_not_complete(self):
        # Every pool reads fine: only the count past MAX_POOLS makes it incomplete (review r2 P3-4).
        vs = {"count": 1, "results": [dict(VS["results"][0], config=dict(VS["results"][0]["config"], pool_ref=None),
                                           pools=[{"uuid": f"pool-z{i}"} for i in range(8)])]}
        answers = dict(ANSWERS, **{"/api/virtualservice-inventory": vs})
        for i in range(8):
            answers[f"/api/pool/pool-z{i}"] = {"uuid": f"pool-z{i}", "name": f"z{i}-pool", "servers": [{"ip": {"addr": "10.4.0.1"}, "port": 80}]}
            answers[f"/api/pool/pool-z{i}/runtime/server"] = [{"server_ip": {"addr": "10.4.0.1"}, "port": 80, "oper_status": {"state": "OPER_UP"}}]
        out = ask("VIP 10.0.0.10 접속이 안 돼", answers=answers)
        self.assertFalse(out["complete"])
        self.assertIn("앞의 6개만", out["reply"])

    def test_a_failed_lookup_has_no_contradicting_note(self):
        # A service with two pools, one unreadable: the members answer goes on with one and says what it could not read.
        vs = {"count": 1, "results": [dict(VS["results"][0], config=dict(VS["results"][0]["config"], pool_ref=None),
                                           pools=[{"uuid": "pool-1"}, {"uuid": "pool-gone"}])]}
        answers = dict(ANSWERS, **{"/api/pool": {"count": 0, "results": []}, "/api/virtualservice-inventory": vs})
        out = ask("web-vs 의 풀 서버 상태", name="web-vs", answers=answers)
        self.assertIn("1개 읽지 못함", out["reply"])
        self.assertNotIn("풀 0개 중 일부", out["reply"])
        self.assertFalse(out["complete"])

    def test_unread_notes_come_before_the_others(self):
        four = {"count": 4, "results": [dict(VS["results"][0], uuid=f"v{k}", config=dict(VS["results"][0]["config"], name=f"shop{k}-vs"))
                                         for k in range(4)]}
        out = ask("VIP 10.0.0.10 접속이 안 돼", missing=("/api/serviceengine-inventory",),
                  answers=dict(ANSWERS, **{"/api/virtualservice-inventory": four}))
        r = out["reply"]
        self.assertLess(r.index("서비스 엔진 읽지 못함"), r.index("개 더 있어"))

    def test_a_server_without_a_state_is_unknown_not_down(self):
        answers = dict(ANSWERS, **{"/api/pool/pool-1/runtime/server": [{"server_ip": {"addr": "10.1.1.1"}, "port": 80},
                                                                        {"server_ip": {"addr": "10.1.1.2"}, "port": 80}]})
        out = ask("VIP 10.0.0.10 접속이 안 돼", answers=answers)
        self.assertNotIn("모두 UP 아님", out["reply"])


class TestReview932Round2(unittest.TestCase):
    def test_alerts_with_a_product_name(self):
        for name in ("Avi", "NSX-ALB", "NSX ALB", "Avi Controller"):
            out = ask("Avi 알림 보여줘", name=name)
            self.assertIn("최근 2건", out["reply"], name)
        self.assertIn("최근 1건", ask("Avi 알림 보여줘", name="app-vs 의")["reply"])

    def test_an_unknown_server_keeps_it_a_caution(self):
        answers = dict(ANSWERS, **{"/api/pool/pool-1/runtime/server": [
            {"server_ip": {"addr": "10.1.1.1"}, "port": 80}, {"server_ip": {"addr": "10.1.1.2"}, "port": 80, "oper_status": {"state": "OPER_DOWN"}}]})
        r = ask("VIP 10.0.0.10 접속이 안 돼", answers=answers)["reply"]
        self.assertIn("⚠ 풀 web-pool: 서버 1/2대 UP 아님, 1대 상태 모름", r)

    def test_controller_like_words_inside_other_words(self):
        for q in ("navigation-controller 상태 요약", "gravity-ctrl 상태 요약", "davinci-ctl 상태 요약", "ks-avi-ctl-vip-vs 상태 요약"):
            self.assertFalse(C.asks_summary(q), q)
        for q in ("Avi 요약 pre-check 용", "Avi 상태 요약 change-window 전에", "ks_avi_ctl 상태 요약"):
            self.assertTrue(C.asks_summary(q), q)

    def test_spaced_product_names(self):
        for n in ("NSX ALB의", "Avi Controller 의", "Avi LB", "VMware Avi", "Avi Networks", "NSX-ALB Controller"):
            self.assertEqual(C.clean_name(n), "", n)
        for n in ("avi-vs01", "nsx-alb-vs", "alb-web", "웹서비스", "결제서비스로", "쇼핑몰이"):
            self.assertEqual(C.clean_name(n), n, n)

    def test_an_address_as_the_name_is_a_vip(self):
        out = ask("VIP 10.0.0.10 접속 안 돼", name="10.0.0.10")
        self.assertEqual(out.get("found"), 1)
        self.assertNotIn("10.0.0.10, 10.0.0.10", out["reply"])            # not twice (review r3 P3-1)

    def test_an_address_as_the_name_of_an_engine_or_alert_stays_a_name_filter(self):
        # review r3 P1-1: only services, a check and members read the address; the others keep the filter they say.
        for q in ("서비스 엔진 10.20.0.5 왜 다운됐어?", "10.20.0.5 알림 있어?", "Avi 풀 상태"):
            out = ask(q, name="10.20.0.5")
            self.assertIn("'10.20.0.5' 가 이름에 든 것만", out["reply"], q)


class TestReview932Round4(unittest.TestCase):
    def test_a_vip_glued_to_its_address_keeps_the_filter(self):
        for q, name in (("VIP10.0.0.10 상태", "10.0.0.10"), ("vip10.0.0.10 VS 보여줘", "10.0.0.10"), ("VIP10.0.0.10 상태", "")):
            out = ask(q, name=name)
            self.assertIn("VIP 10.0.0.10 인 것만", out["reply"], (q, name))
            self.assertNotIn("app-vs", out["reply"], (q, name))

    def test_an_address_never_gets_the_whole_summary(self):
        for q, name in (("Avi 상태 요약해줘", "10.0.0.10"), ("10.0.0.10 상태 요약해줘", ""), ("전체 상태 요약해줘", "10.0.0.10")):
            self.assertNotEqual(ask(q, name=name)["kind"], "summary", (q, name))

    def test_a_product_version_is_no_address(self):
        # #933 review P2-1: four-part versions after a product word keep the summary, as on main.
        for q in ("VCF 9.0.1.0 환경 Avi 상태 요약해줘", "VCF 9.0.1.0 Avi 요약", "NSX 4.2.1.0 연동된 Avi 상태 요약해줘", "Avi 22.1.6.1 상태 요약"):
            self.assertEqual(ask(q)["kind"], "summary", q)
        self.assertEqual(C.ips_in("web-vip10.0.0.10 상태"), [])          # a name, not VIP + address (P3-1)
        self.assertEqual(C.ips_in("VIP10.0.0.10 상태"), ["10.0.0.10"])
        self.assertEqual(C.ips_in("Avi 10.0.0.10 접속 안 돼"), ["10.0.0.10"])   # Avi before a VIP is no version
        self.assertEqual(C.ips_in("ALB 192.168.130.3 점검"), ["192.168.130.3"])
        # A real address after a product word (review r2 P1): the check, the members and the VS filter keep it.
        self.assertEqual(ask("NSX 10.0.0.10 VIP 접속 안 돼")["kind"], "check")
        self.assertEqual(ask("VKS 10.0.0.10 VIP 접속 안 돼")["kind"], "check")
        self.assertEqual([p["pool"] for p in ask("ESXi 10.1.1.1 풀 멤버")["pools"]], ["web-pool"])
        self.assertIn("VIP 10.0.0.11 인 것만", ask("vSphere 10.0.0.11 가상 서비스 있어?")["reply"])
        self.assertNotEqual(ask("vcenter 10.0.0.10 상태 요약해줘")["kind"], "summary")

    def test_an_address_only_in_name(self):
        # The sentence has no address: the name's is the one asked (review r4 P3-a, M7).
        self.assertEqual(ask("접속이 안 돼", name="10.0.0.10").get("found"), 1)
        out = ask("풀 멤버 상태", name="10.1.1.2")
        self.assertEqual([p["pool"] for p in out["pools"]], ["web-pool"])



class TestReview933Round3(unittest.TestCase):
    """A full product name before its version (#933 review r3 P2) -- the summary, not an empty VIP filter."""

    def test_a_full_product_name_keeps_the_version(self):
        for q in ("vCenter Server 8.0.3.0 환경에서 Avi 상태 요약해줘", "NSX Manager 4.2.1.0 Avi 상태 요약해줘",
                  "VCF Operations 9.0.1.0 Avi 상태 요약해줘", "Aria Operations 8.18.2.0 Avi 상태 요약해줘",
                  "ESXi 호스트 8.0.3.0 환경 Avi 상태 요약해줘"):
            with self.subTest(q=q):
                self.assertEqual(C.ips_in(q), [])
                self.assertEqual(ask(q)["kind"], "summary")

    def test_every_allowed_word_keeps_the_version(self):
        # One sentence per allow-list word, so a refactor cannot drop one silently (#934 r1 P3).
        for q in ("vCenter Appliance 8.0.3.0 Avi 상태 요약해줘", "VCF Automation 9.0.1.0 Avi 상태 요약해줘",
                  "Aria Orchestrator 8.18.2.0 Avi 상태 요약해줘", "VCF 환경 9.0.1.0 Avi 상태 요약해줘",
                  "VCF Ops 9.0.1.0 Avi 상태 요약해줘", "VMware Cloud Foundation 9.0.1.0 Avi 상태 요약해줘",
                  "NSX 매니저 4.2.1.0 Avi 상태 요약해줘", "NSX매니저 4.2.1.0 Avi 상태 요약해줘",
                  "vCenter 서버 8.0.3.0 Avi 상태 요약해줘", "ESXi 서버 8.0.3.0 Avi 상태 요약해줘",
                  "Avi Controller 31.1.1.0 상태 요약해줘", "Avi 컨트롤러 30.2.1.0 상태 요약해줘",
                  "NSX Advanced Load Balancer 31.1.1.0 상태 요약해줘"):
            with self.subTest(q=q):
                self.assertEqual(C.ips_in(q), [])
                self.assertEqual(ask(q)["kind"], "summary")

    def test_two_or_three_product_words_keep_the_version(self):
        for q in ("NSX Edge 4.2.1.0 Avi 상태 요약해줘", "vCenter Server Appliance 8.0.3.0 Avi 상태 요약해줘",
                  "Aria Operations for Networks 6.14.0.0 Avi 상태 요약해줘", "NSX 엣지 4.2.1.0 Avi 상태 요약해줘",
                  "ESXi Host 8.0.3.0 Avi 상태 요약해줘", "NSX Edge Node 4.2.1.0 Avi 상태 요약해줘",
                  "vCenter 서버 어플라이언스 8.0.3.0 Avi 상태 요약해줘", "NSX 엣지 매니저 4.2.1.0 Avi 상태 요약해줘"):
            with self.subTest(q=q):
                self.assertEqual(C.ips_in(q), [])
                self.assertEqual(ask(q)["kind"], "summary")
        self.assertEqual(C.ips_in("NSX Edge 10.0.0.10 VIP 접속 안 돼"), ["10.0.0.10"])
        self.assertEqual(C.ips_in("NSX 엣지 노드 192.168.0.5 VIP 접속 안 돼"), ["192.168.0.5"])
        # "logs" is pinned on ips_in: the sentence itself goes out of scope on the word (#938 review r1 P3-3).
        self.assertEqual(C.ips_in("VCF Operations for Logs 9.0.1.0 Avi 상태 요약해줘"), [])

    def test_an_address_after_a_product_still_is_one(self):
        for q in ("NSX 매니저 10.0.0.10 VIP 접속 안 돼", "vCenter 서버 192.168.1.10 VS 점검", "Avi Controller 10.0.0.10 VIP 접속 안 돼"):
            with self.subTest(q=q):
                self.assertEqual(ask(q)["kind"], "check")
        self.assertEqual(ask("NSX Manager 10.0.0.10 VIP 접속 안 돼")["kind"], "check")
        self.assertEqual(C.ips_in("NSX 쪽 VIP 10.0.0.10 접속 안 돼"), ["10.0.0.10"])
        self.assertEqual(C.ips_in("vCenter Server 192.168.1.10 뒤 VS 점검"), ["192.168.1.10"])

def metrics(conns, bw, errs):
    def series(name, v):
        return {"header": {"name": name}, "data": [] if v is None else [{"timestamp": "2026-12-07T00:00:00", "value": v}]}
    return {"series": [series("l4_client.avg_complete_conns", conns), series("l4_client.avg_bandwidth", bw),
                       series("l4_client.avg_errored_connections", errs)]}


class TestTraffic(unittest.TestCase):
    """The service check reads each service's client traffic (admin 12-06 "트래픽 지표까지")."""

    def check(self, **answers):
        return ask("web-vs 접속 안 돼", name="web-vs", answers=dict(ANSWERS, **answers))

    def test_the_traffic_is_shown(self):
        out = self.check(**{"/api/analytics/metrics/virtualservice/virtualservice-1": metrics(12.34, 2_500_000, 0)})
        self.assertIn("12.3/s", out["reply"])
        self.assertIn("2.5 Mbps", out["reply"])
        self.assertEqual(out["traffic"], [{"name": "web-vs", "conns": "12.3/s", "bw": "2.5 Mbps", "errs": "0.0/s"}])
        self.assertFalse(any("오류로 끝난 연결" in v for v in out["verdict"]))

    def test_errored_connections_are_a_caution(self):
        out = self.check(**{"/api/analytics/metrics/virtualservice/virtualservice-1": metrics(10, 1000, 3.5)})
        self.assertIn("⚠ web-vs: 오류로 끝난 연결 3.5/s, 연결의 25.9% (최근 5분 평균, L4)", out["verdict"])
        # Last among the cautions: the pool server down stays above it (#936 review r1 P2-1).
        cautions = [v for v in out["verdict"] if v.startswith("⚠")]
        self.assertTrue(cautions[-1].startswith("⚠ web-vs: 오류로 끝난 연결"))

    def test_a_udp_service_is_not_judged_by_errored_connections(self):
        # 159 12-07: kube-dns-lb (53/UDP+TCP) read "오류로 끝난 연결 0.8/s, 연결의 100%" -- UDP flows never complete.
        hot = {"/api/analytics/metrics/virtualservice/virtualservice-1": metrics(0, 1700, 0.8)}
        for profile, override in (("https://ctl/api/networkprofile/np-1#System-UDP-Fast-Path", None),
                                  ("https://ctl/api/networkprofile/np-2#System-TCP-Proxy",
                                   "https://ctl/api/networkprofile/np-3#System-UDP-Per-Pkt")):
            with self.subTest(profile=profile, override=override):
                cfg = {"network_profile_ref": profile, "services": [{"port": 53}, {"port": 53, "override_network_profile_ref": override}]}
                out = self.check(**hot, **{"/api/virtualservice/virtualservice-1": cfg})
                self.assertFalse(any("오류로 끝난 연결" in v for v in out["verdict"]))
                self.assertIn("UDP 가 있는 서비스는 오류 연결로 판정하지 않음", out["reply"])
        # Unread profile, or a ref with no name: judged as before -- the caution stays (r1 P3-3).
        for cfg in (None, {"network_profile_ref": "https://ctl/api/networkprofile/np-1", "services": []}):
            with self.subTest(cfg=cfg):
                extra = {} if cfg is None else {"/api/virtualservice/virtualservice-1": cfg}
                out = self.check(**hot, **extra)
                self.assertTrue(any("오류로 끝난 연결" in v for v in out["verdict"]))
        tcp = {"network_profile_ref": "https://ctl/api/networkprofile/np-2#System-TCP-Proxy", "services": [{"port": 443}]}
        out = self.check(**hot, **{"/api/virtualservice/virtualservice-1": tcp})
        self.assertTrue(any("오류로 끝난 연결" in v for v in out["verdict"]))

    def test_the_protocol_is_read_only_for_a_caution_and_from_the_inventory_first(self):
        udp = {"network_profile_ref": "https://ctl/api/networkprofile/np-1#System-UDP-Fast-Path", "services": [{"port": 53}]}
        log = []
        asyncio.run(service(log, answers=dict(ANSWERS, **{
            "/api/analytics/metrics/virtualservice/virtualservice-1": metrics(5, 1000, 0),
            "/api/virtualservice/virtualservice-1": udp})).query("web-vs 접속 안 돼", name="web-vs"))
        self.assertNotIn("/api/virtualservice/virtualservice-1", log)          # no errors: no protocol read
        inv = dict(VS, results=[dict(VS["results"][0], config=dict(VS["results"][0]["config"], **udp))])
        log = []
        out = asyncio.run(service(log, answers=dict(ANSWERS, **{
            "/api/virtualservice-inventory": inv,
            "/api/analytics/metrics/virtualservice/virtualservice-1": metrics(0, 1700, 0.8)})).query("web-vs 접속 안 돼", name="web-vs"))
        self.assertNotIn("/api/virtualservice/virtualservice-1", log)          # the inventory had the profile
        self.assertIn("같은 서비스의 TCP 오류도 따로 볼 수 없음", out["reply"])
        seen = []

        def cfg(req):
            seen.append(dict(req.url.params))
            return udp
        ask("web-vs 접속 안 돼", name="web-vs", answers=dict(ANSWERS, **{
            "/api/analytics/metrics/virtualservice/virtualservice-1": metrics(0, 1700, 0.8),
            "/api/virtualservice/virtualservice-1": cfg}))
        self.assertEqual(seen[0].get("include_name"), "true")

    def test_a_busy_healthy_service_is_no_caution(self):
        # #936 review r1 P1-1: one errored connection in five minutes, or 0.3/s of 1,200/s, is no failure.
        for conns, errs in ((1200, 1 / 300), (1200, 0.3), (0.5, 0.02)):
            with self.subTest(conns=conns, errs=errs):
                out = self.check(**{"/api/analytics/metrics/virtualservice/virtualservice-1": metrics(conns, 8e8, errs)})
                self.assertFalse(any("오류로 끝난 연결" in v for v in out["verdict"]))
        self.assertEqual(C.rate(1 / 300), "0.01/s 미만")
        self.assertEqual(C.rate(0.03), "0.03/s")

    def test_unread_traffic_is_said_not_zero(self):
        out = self.check()                       # no metrics path: 404
        self.assertIn("트래픽 지표 읽지 못함(Avi 조회 실패", out["reply"])   # the reason the controller gave, not a guess
        self.assertIn("): web-vs", out["reply"])
        self.assertEqual(out["traffic"], [])
        empty = self.check(**{"/api/analytics/metrics/virtualservice/virtualservice-1": metrics(None, None, None)})
        self.assertIn("트래픽 지표에 최근 값 없음", empty["reply"])
        self.assertNotIn("0.0/s", empty["reply"])

    def test_a_refused_read_is_one_short_line(self):
        # #936 review r2 P3-a: a read-only role refuses every service -- one line a reason, no uuid path, no empty columns.
        # Two services refused for the same reason (a 404 from the fake controller; a 403 reads "권한 없음" through the same
        # grouping): one line, both named (#936 review r3 P3).
        two = dict(VS, results=[VS["results"][0], dict(VS["results"][0], uuid="virtualservice-9",
                                                      config=dict(VS["results"][0]["config"], name="web-vs2"))])
        out = asyncio.run(service(answers=dict(ANSWERS, **{"/api/virtualservice-inventory": two}))
                          .query("web-vs 접속 안 돼", name="web-vs"))
        notes = [ln for ln in out["reply"].splitlines() if "트래픽 지표 읽지 못함" in ln]
        self.assertEqual(len(notes), 1)
        self.assertNotIn("/api/", notes[0])
        self.assertIn("web-vs, web-vs2", notes[0])
        self.assertNotIn("연결/s", out["reply"])
        self.assertEqual(C.short_reason("이 계정으로는 /api/analytics/metrics/virtualservice/vs-1 를 읽을 권한이 없습니다 (HTTP 403)"),
                         "권한 없음 (HTTP 403)")
        self.assertEqual(C.group_reasons([("a", "x"), ("a", "y"), ("b", "z")]), {"a": ["x", "y"], "b": ["z"]})

    def test_the_read_asks_two_points_unpadded(self):
        # #936 review r1 P2-3, pinned (r2 P3-c).
        seen = []

        def answer(req):
            seen.append(dict(req.url.params))
            return metrics(1, 1, 0)
        ask("web-vs 접속 안 돼", name="web-vs", answers=dict(ANSWERS, **{"/api/analytics/metrics/virtualservice/virtualservice-1": answer}))
        self.assertEqual((seen[0]["limit"], seen[0]["pad_missing_data"], seen[0]["step"]), ("2", "false", "300"))

    def test_a_disabled_service_has_no_traffic_note(self):
        vs = dict(VS["results"][0], config=dict(VS["results"][0]["config"], enabled=False))
        out = self.check(**{"/api/virtualservice-inventory": {"count": 1, "results": [vs]}})
        self.assertNotIn("트래픽 지표", out["reply"])
        # Values that come for a service switched off are not shown or judged either (r2 P3-c).
        out = self.check(**{"/api/virtualservice-inventory": {"count": 1, "results": [vs]},
                            "/api/analytics/metrics/virtualservice/virtualservice-1": metrics(10, 1000, 5)})
        self.assertFalse(any("오류로 끝난 연결" in v for v in out["verdict"]))
        self.assertEqual(out["traffic"], [])

    def test_odd_series_do_not_break_the_check(self):
        self.assertEqual(C.traffic_values({"series": ["x", None]}), {"conns": None, "bw": None, "errs": None})
        nan = {"series": [{"header": {"name": "l4_client.avg_complete_conns"}, "data": [{"value": "NaN"}]}]}
        self.assertIsNone(C.traffic_values(nan)["conns"])
        padded = {"series": [{"header": {"name": "l4_client.avg_bandwidth"}, "data": [{"value": 2000}, {"timestamp": "t"}]}]}
        self.assertEqual(C.traffic_values(padded)["bw"], 2000.0)

    def test_the_values(self):
        self.assertEqual(C.traffic_values({"series": []}), {"conns": None, "bw": None, "errs": None})
        self.assertEqual(C.traffic_values([]), {"conns": None, "bw": None, "errs": None})
        self.assertEqual(C.bits(999), "999 bps")
        self.assertEqual(C.bits(1_200_000_000), "1.2 Gbps")
        self.assertEqual(C.rate(1234.4), "1,234/s")

class TestTheAviBatch1(unittest.TestCase):
    """#959 A-02·A-05 (12-09 batch)."""

    def test_an_address_after_the_controller_word_gets_the_controller_hint(self):
        # A-02 (#931 review): "Avi 컨트롤러 192.168.1.5 …" answered "no such VIP" and nothing more.
        for q in ("Avi Controller 192.168.1.5 접속 안 돼", "Avi 컨트롤러 192.168.1.5 상태 알려줘", "컨트롤러 192.168.1.5 VIP 접속 안 돼"):
            with self.subTest(q=q):
                self.assertIn("Avi 컨트롤러 자신의 주소라면", ask(q)["reply"])
        for q in ("Avi 192.168.1.5 접속 안 돼", "VIP 192.168.1.5 접속 안 돼", "billing-controller 192.168.1.5 VIP 접속 안 돼"):
            with self.subTest(q=q):
                self.assertNotIn("컨트롤러 자신의 주소", ask(q)["reply"])
        self.assertEqual(C.controller_ips("Avi Controller 31.1.1.0 상태 요약해줘"), [])     # a release, not an address

    def test_one_korean_node_word_keeps_the_version(self):
        # A-05 (#938 review): '노드' alone after the product had no sentence of its own.
        for q in ("NSX 노드 4.2.1.0 Avi 상태 요약해줘", "ESXi 노드 8.0.3.0 Avi 상태 요약해줘"):
            with self.subTest(q=q):
                self.assertEqual(C.ips_in(q), [])
                self.assertEqual(ask(q)["kind"], "summary")

    def test_the_one_digit_public_address_boundary_is_pinned(self):
        # A-05: a one-digit public address after a product word reads as a version -- the known boundary in the
        # _PRODUCT_WORD comment. Pinned so a change to it is a decision, not an accident.
        self.assertEqual(C.ips_in("NSX host 1.2.3.4 VIP 접속 안 돼"), [])
        self.assertEqual(C.ips_in("NSX host 10.2.3.4 VIP 접속 안 돼"), ["10.2.3.4"])


class TestTheControllerAddressHint(unittest.TestCase):
    """#959 A-06 (#976 review): the remaining shapes of an address said after the controller word."""

    def test_the_words_between_the_controller_word_and_its_address(self):
        for q in ("Avi 컨트롤러 IP 192.168.1.5 접속 안 돼", "컨트롤러(192.168.1.5) 접속 안 돼", "컨트롤러: 192.168.1.5 접속 안 돼",
                  "컨트롤러인 192.168.1.5 접속 안 돼", "컨트롤러 주소 192.168.1.5 접속 안 돼", "컨트롤러 주소는 192.168.1.5 접속 안 돼",
                  "Avi controller IP: 192.168.1.5 not reachable"):
            with self.subTest(q=q):
                self.assertEqual(C.controller_ips(q), ["192.168.1.5"])
                out = ask(q)
                self.assertIn("Avi 컨트롤러 자신의 주소라면", out["reply"])
                self.assertEqual(out["next"][0], "Avi 상태 요약해줘")

    def test_other_addresses_get_no_hint(self):
        # An allow-list: a word that turns away from the controller keeps the answer as it was.
        for q in ("컨트롤러 말고 192.168.1.5 VIP 접속 안 돼", "컨트롤러 뒤의 192.168.1.5 VIP 접속 안 돼",
                  "Avi 192.168.1.5 접속 안 돼", "billing-controller 192.168.1.5 VIP 접속 안 돼"):
            with self.subTest(q=q):
                self.assertEqual(C.controller_ips(q), [])
                out = ask(q)
                self.assertNotIn("컨트롤러 자신의 주소", out["reply"])
                self.assertNotIn("Avi 상태 요약해줘", out["next"])
        self.assertEqual(C.controller_ips("Avi Controller 31.1.1.0 상태 요약해줘"), [])     # a release, not an address

    def test_each_address_is_judged_where_it_stands(self):
        # t.find looked at the first place: "…1.50 말고 컨트롤러 …1.5" found "1.5" inside "1.50".
        self.assertEqual(C.controller_ips("192.168.1.50 말고 컨트롤러 192.168.1.5"), ["192.168.1.5"])
        self.assertEqual(C.controller_ips("VIP 192.168.1.5 말고 컨트롤러 192.168.1.5"), ["192.168.1.5"])
        self.assertEqual(C.controller_ips("컨트롤러 192.168.1.5 말고 VIP 192.168.1.50"), ["192.168.1.5"])

    def test_the_configured_controllers_own_address_is_said_plainly(self):
        self.assertIn("이 연결이 붙어 있는 Avi 컨트롤러의 주소", C.controller_hint(["10.0.0.5"], "https://10.0.0.5:443"))
        self.assertIn("이 연결이 붙어 있는 Avi 컨트롤러의 주소", C.controller_hint(["10.0.0.5"], "10.0.0.5"))
        # Otherwise the hint names the address it means (#1057 QA P3-1: "그 주소" beside a VIP read as either).
        self.assertTrue(C.controller_hint(["10.0.0.5"], "ctl.example").startswith("10.0.0.5 가 Avi 컨트롤러 자신의 주소라면"))
        self.assertTrue(C.controller_hint(["10.0.0.5"], "10.0.0.50").startswith("10.0.0.5 가 Avi 컨트롤러 자신의 주소라면"))
        self.assertTrue(C.controller_hint(["10.0.0.50"], "10.0.0.5").startswith("10.0.0.50 이 Avi 컨트롤러 자신의 주소라면"))


class TestTheControllerAddressHintQA1057(unittest.TestCase):
    """#1057 QA P3: spaced particles and wrapped addresses, the plain hint without the pool-member advice, and the
    list path and host comparison that no test reached."""

    @staticmethod
    def ask_on(host, q):
        cfg = Config(host=host, user="ro", password="pw")
        return asyncio.run(S.AviService(cfg, AviClient(cfg, transport=controller([]))).query(q))

    def test_a_spaced_particle_or_a_wrapped_address(self):
        for q in ("컨트롤러 IP 는 192.168.1.5 접속 안 돼", "컨트롤러 IP 가 192.168.1.5 접속 안 돼",
                  "컨트롤러 [192.168.1.5] 접속 안 돼", '컨트롤러 "192.168.1.5" 접속 안 돼'):
            with self.subTest(q=q):
                self.assertEqual(C.controller_ips(q), ["192.168.1.5"])

    def test_the_plain_hint_drops_the_pool_member_advice(self):
        out = self.ask_on("https://10.0.0.5:443", "컨트롤러 IP 10.0.0.5 접속 안 돼")
        self.assertIn("이 연결이 붙어 있는 Avi 컨트롤러의 주소", out["reply"])
        self.assertNotIn("풀 멤버", out["reply"])
        self.assertNotIn("Avi 풀 멤버 10.0.0.5", out["next"])
        self.assertEqual(out["next"][0], "Avi 상태 요약해줘")

    def test_a_longer_address_than_the_host_is_not_said_plainly(self):
        out = self.ask_on("10.0.0.5", "컨트롤러 IP 10.0.0.50 접속 안 돼")
        self.assertIn("10.0.0.50 이 Avi 컨트롤러 자신의 주소라면", out["reply"])
        self.assertIn("Avi 풀 멤버 10.0.0.50", out["next"])

    def test_the_vip_list_path_says_it_plainly_and_offers_the_chip(self):
        q = "컨트롤러 10.0.0.5 의 가상 서비스 목록 보여줘"
        plain = self.ask_on("10.0.0.5", q)
        self.assertIn("이 연결이 붙어 있는 Avi 컨트롤러의 주소", plain["reply"])
        self.assertEqual(plain["next"][0], "Avi 상태 요약해줘")
        other = self.ask_on("ctl.example", q)
        self.assertIn("10.0.0.5 가 Avi 컨트롤러 자신의 주소라면", other["reply"])
        self.assertEqual(other["next"][0], "Avi 상태 요약해줘")


class TestTheConfiguredAddressWithoutTheWord1057r2(unittest.TestCase):
    """#1057 QA round 2: the configured controller's address asked with no controller word, the particle, and the
    controller's address left out of the pool-member advice."""

    ask_on = staticmethod(TestTheControllerAddressHintQA1057.ask_on)

    def test_no_controller_word_still_says_it_plainly(self):
        for q in ("VIP 10.0.0.5 접속 안 돼", "10.0.0.5 접속 안 돼", "Avi 10.0.0.5 VS 상태 점검"):
            with self.subTest(q=q):
                out = self.ask_on("10.0.0.5", q)
                self.assertIn("10.0.0.5 는 이 연결이 붙어 있는 Avi 컨트롤러의 주소", out["reply"])
                self.assertEqual(out["next"][0], "Avi 상태 요약해줘")
                base = self.ask_on("ctl.example", q)
                self.assertIn("Avi 풀 멤버 10.0.0.5", base["reply"])      # unchanged where it is not the controller

    def test_the_particle_follows_the_last_digit(self):
        self.assertTrue(C.controller_hint(["10.1.1.1"], "").startswith("10.1.1.1 이 "))
        self.assertTrue(C.controller_hint(["10.0.0.6"], "").startswith("10.0.0.6 이 "))
        self.assertTrue(C.controller_hint(["10.0.0.5"], "").startswith("10.0.0.5 가 "))
        self.assertIn("10.0.0.6 은 이 연결이", C.controller_hint(["10.0.0.6"], "10.0.0.6"))

    def test_the_controller_is_left_out_of_the_pool_member_advice(self):
        out = self.ask_on("10.0.0.5", "컨트롤러 IP 10.0.0.5 와 VIP 192.168.1.5 접속 안 돼")
        self.assertIn("Avi 풀 멤버 192.168.1.5", out["reply"])
        self.assertNotIn("Avi 풀 멤버 10.0.0.5", out["reply"])
        self.assertIn("Avi 풀 멤버 192.168.1.5", out["next"])



class TestA06b(unittest.TestCase):
    """#959 A-06b: what the third QA of #1057 left."""

    def test_a_node_named_beside_the_configured_address_keeps_its_own_hint(self):
        hint = C.controller_hint(["10.0.0.5", "10.0.0.6"], "10.0.0.5")
        self.assertIn("10.0.0.5 는 이 연결이 붙어 있는 Avi 컨트롤러의 주소입니다", hint)
        self.assertIn("10.0.0.6 이 Avi 컨트롤러 자신의 주소라면", hint)
        self.assertNotIn("10.0.0.6", C.controller_hint(["10.0.0.5"], "10.0.0.5"))
        self.assertNotIn("10.0.0.5, 10.0.0.6", hint)                       # the configured one is not asked "if" again
        many = C.controller_hint([f"10.0.1.{i}" for i in range(80)], "")
        self.assertIn("10.0.1.0, 10.0.1.1, 10.0.1.2 등 80개가 Avi 컨트롤러 자신의 주소라면", many)
        self.assertLess(len(many), 300)

    def test_an_address_said_not_to_be_the_vip_is_left_out_not_looked_for(self):
        # #1072 review P3-4: "10.0.0.10 는 VIP 아니야" filtered to that very VIP.
        for q in ("10.0.0.10 는 VIP 아니야, VS 목록", "VIP 10.0.0.10 말고 VS 목록", "VIP 10.0.0.10 빼고 가상 서비스"):
            svc = service()
            out = asyncio.run(svc.query(q))
            self.assertEqual([r["name"] for r in svc.last_rows], ["app-vs"], q)
            self.assertIn("VIP 10.0.0.10 이 아닌 것만", out["reply"], q)
        svc = service()
        asyncio.run(svc.query("VIP 10.0.0.10 인 VS"))
        self.assertEqual([r["name"] for r in svc.last_rows], ["web-vs"])

    def test_a_question_whether_it_is_the_vip_is_no_exclusion(self):
        # r2 P3-b: "아닌가?" / "아니야?" ask whether it is one; "아닌지" too.
        for q in ("10.0.0.10 가 VIP 아닌가? 가상 서비스 목록", "VIP 10.0.0.10 아니야? VS 목록", "VIP 10.0.0.10 아닌지 VS 목록"):
            svc = service()
            out = asyncio.run(svc.query(q))
            self.assertNotIn("아닌 것만", out["reply"], q)
            self.assertEqual([r["name"] for r in svc.last_rows], ["web-vs"], q)

    def test_or_a_guess_too_and_do_not_leave_out_are_no_exclusion(self):
        # A's review of #1072 (P3 1~4): each of these read the address as the one to leave out.
        for q in ("10.0.0.10 아니면 10.0.0.11 VS 목록", "10.0.0.10 말고도 다른 VS 목록", "10.0.0.10 이외에도 VS 목록",
                  "10.0.0.10 제외하지 말고 VS 목록", "10.0.0.10 제외하지 않고 VS 목록", "10.0.0.10 가 VIP 아니었나 VS 목록",
                  "10.0.0.10 는 VIP 가 아니겠지만 VS 목록", "10.0.0.10 아닌 것 같은데 VS 목록"):
            ips = T_IPS.findall(q)
            self.assertEqual(S.negated_addresses(q, ips), [], q)
        for q in ("10.0.0.10 말고 VS 목록", "10.0.0.10 는 아니고 VS 목록", "10.0.0.10 가 아닌 VS 목록", "10.0.0.10 제외하고 VS 목록",
                  "10.0.0.10 빼고 VS 목록", "10.0.0.10 이외 VS 목록", "10.0.0.10 은 아니었고 VS 목록", "10.0.0.10 이외의 VS 목록",
                  "10.0.0.10 아닌 것만 VS 목록", "10.0.0.10 말고 다른 것도 VS 목록"):
            self.assertEqual([ip for ip, _a, _b in S.negated_addresses(q, ["10.0.0.10"])], ["10.0.0.10"], q)
        for q in ("10.0.0.10 빼고도 VS 목록", "10.0.0.10 제외 안 하고 VS 목록", "10.0.0.10 제외 말고 VS 목록", "10.0.0.10 이외도 VS 목록"):
            self.assertEqual(S.negated_addresses(q, ["10.0.0.10"]), [], q)

    def test_an_address_only_spoken_of_is_no_filter_either_way(self):
        # QA r4 P2-1: "말고도" stopped leaving the address out and then kept that one VS alone -- the opposite.
        for q in ("10.0.0.10 말고도 다른 VS 목록", "10.0.0.10 이외에도 VS 목록", "10.0.0.10 제외하지 말고 VS 목록",
                  "10.0.0.10 아닌 것 같은데 VS 목록", "10.0.0.10 가 VIP 아니었나 VS 목록", "10.0.0.10 빼고도 VS 목록",
                  "10.0.0.10 이외도 VS 목록", "10.0.0.10 제외 안 하고 VS 목록", "10.0.0.10 은 아니겠지만 VS 목록"):
            svc = service()
            out = asyncio.run(svc.query(q))
            self.assertNotIn("인 것만", out["reply"], q)
            self.assertNotIn("아닌 것만", out["reply"], q)
            self.assertGreater(len(svc.last_rows), 1, q)
            self.assertIn("web-vs", [r["name"] for r in svc.last_rows], q)
        # A's review at 2e34a10, P2: addresses joined before the word are spoken of with it.
        for q in ("VIP 10.0.0.10 이랑 10.0.0.11 말고도 다른 VS 목록", "VIP 10.0.0.10, 10.0.0.11 이외에도 VS 가 있어?",
                  "VIP 10.0.0.10 과 10.0.0.11 빼고도 VS 가 더 있어?", "VIP 10.0.0.10 하고 10.0.0.11 은 제외하지 말고 VS 목록",
                  "VIP 10.0.0.10, 10.0.0.11 은 아닌 것 같은데 VS 목록"):
            svc = service()
            out = asyncio.run(svc.query(q))
            self.assertNotIn("인 것만", out["reply"], q)
            self.assertGreater(len(svc.last_rows), 1, q)
        # P3-1: beside an address that is the filter, the one spoken of is wanted too.
        svc = service()
        out = asyncio.run(svc.query("VIP 10.0.0.10 말고도 10.0.0.11 인 VS 도 보여줘"))
        self.assertIn("VIP 10.0.0.10, 10.0.0.11 인 것만", out["reply"])
        self.assertIn("web-vs", [r["name"] for r in svc.last_rows])
        # QA r6: a doubted address is not brought into the filter; one left out is not brought back; only a joining
        # word joins ("인 VS 랑" between them does not), and a bare gap does.
        svc = service()
        out = asyncio.run(svc.query("10.0.0.10 아닌 것 같은데 10.0.0.11 VS 보여줘"))
        self.assertIn("VIP 10.0.0.11 인 것만", out["reply"])
        self.assertNotIn("10.0.0.10,", out["reply"])
        out = asyncio.run(service().query("10.0.0.12 말고 10.0.0.10 말고도 10.0.0.11 인 VS"))
        self.assertIn("VIP 10.0.0.10, 10.0.0.11 인 것만 · VIP 10.0.0.12 가 아닌 것만", out["reply"])
        self.assertEqual(S.spoken_of_addresses("10.0.0.10 인 VS 랑 10.0.0.11 말고도 다른 것", ["10.0.0.10", "10.0.0.11"]), ["10.0.0.11"])
        self.assertEqual(S.spoken_of_addresses("10.0.0.10 10.0.0.11 말고도 VS", ["10.0.0.10", "10.0.0.11"]), ["10.0.0.10", "10.0.0.11"])
        svc = service()
        asyncio.run(svc.query("10.0.0.10 은 아니었고 VS 목록 보여줘"))                     # a plain negation still leaves it out
        self.assertNotIn("web-vs", [r["name"] for r in svc.last_rows])
        svc = service()
        asyncio.run(svc.query("10.0.0.10 아니면 10.0.0.11 VS 목록"))                       # "or": both are the filter
        self.assertIn("web-vs", [r["name"] for r in svc.last_rows])

    def rows_of(self, q, name=""):
        svc = service()
        out = asyncio.run(svc.query(q, name=name))
        return out, sorted(r["name"] for r in svc.last_rows)

    def test_do_not_leave_it_out_keeps_it_in(self):
        # "제외하지마" was read as "제외": the list came without the address the sentence kept in.
        for q in ("10.0.0.10 제외하지마 VS 목록", "10.0.0.10 제외하지 마 VS 목록", "10.0.0.10은 제외하지 마세요 VS 목록",
                  "10.0.0.10 제외하진 말고 VS 목록", "10.0.0.10 빼지마 VS 목록", "10.0.0.10 빼지 말고 VS 목록",
                  "10.0.0.10이랑 10.0.0.11 제외하지마 VS 목록"):
            out, rows = self.rows_of(q)
            self.assertEqual(rows, ["app-vs", "web-vs"], q)
            self.assertNotIn("것만", out["reply"], q)
        out, rows = self.rows_of("10.0.0.10 제외하지마 10.0.0.11 VS 목록")
        self.assertIn("VIP 10.0.0.10, 10.0.0.11 인 것만", out["reply"])
        for q in ("10.0.0.10 제외 VS 목록", "10.0.0.10 제외하고 VS 목록", "10.0.0.10 제외한 VS 목록", "10.0.0.10 제외해줘 VS 목록",
                  "10.0.0.10 제외 마지막 VS 목록", "10.0.0.10 빼고 VS 목록"):
            self.assertEqual(self.rows_of(q)[1], ["app-vs"], q)

    def test_it_seems_not_to_be_it_is_a_doubt(self):
        for q in ("10.0.0.10 아닌 듯한데 VS 목록", "10.0.0.10 아닌듯 VS 목록", "10.0.0.10 가 VIP 아닌 듯 싶은데 VS 목록"):
            out, rows = self.rows_of(q)
            self.assertEqual(rows, ["app-vs", "web-vs"], q)
            self.assertNotIn("것만", out["reply"], q)
        for q in ("10.0.0.10 아닌 VS 목록", "10.0.0.10 아닌 것만 VS 목록"):
            self.assertEqual(self.rows_of(q)[1], ["app-vs"], q)
        # a check still does not take the doubted one as its target
        out, _rows = self.rows_of("10.0.0.10 아닌 듯한데 10.0.0.11 점검")
        self.assertEqual(out["kind"], "check")
        self.assertIn("'10.0.0.11' 점검", out["reply"])

    def test_a_check_of_the_others_too_is_the_list_and_says_so(self):
        # The check read the one address and said nothing of the others that were asked for.
        for q, name in (("10.0.0.10 말고도 다른 VS 점검", ""), ("10.0.0.10 말고도 다른 VS 점검", "10.0.0.10"),
                        ("10.0.0.10 말고도 다른 VS들도 점검해줘", ""), ("VIP 10.0.0.10 이외에도 나머지 가상 서비스 전부 점검해 주세요", "")):
            out, rows = self.rows_of(q, name)
            self.assertEqual((out["kind"], rows), ("virtualservice", ["app-vs", "web-vs"]), q)
            self.assertIn(S.CHECK_ONE, out["reply"], q)
        # not taken: an address or a name to check, a fault told, no "others", two addresses
        for q, name in (("10.0.0.10 말고도 10.0.0.11 점검", ""), ("10.0.0.10 말고도 다른 VS 점검", "web-vs"),
                        ("10.0.0.10 말고도 다른 VS 접속 안 돼", ""), ("10.0.0.10 말고도 점검", ""), ("10.0.0.10 점검", ""),
                        ("10.0.0.10이랑 10.0.0.11 말고도 다른 VS 점검", "")):
            self.assertEqual(self.rows_of(q, name)[0]["kind"], "check", q)
        self.assertNotIn(S.CHECK_ONE, self.rows_of("10.0.0.10 말고도 다른 VS 목록")[0]["reply"])

    def test_besides_an_address_and_must_not_leave_it_out(self):
        for q in ("10.0.0.10 외에 VS", "10.0.0.10 외에 다른 VS 목록", "10.0.0.10 외의 VS"):
            out, rows = self.rows_of(q)
            self.assertEqual(rows, ["app-vs"], q)
            self.assertIn("VIP 10.0.0.10 이 아닌 것만", out["reply"], q)
        for q in ("10.0.0.10 외에도 다른 VS", "10.0.0.10 제외하면 안 돼 VS 목록", "10.0.0.10 빼면 안 돼요 VS 목록"):
            out, rows = self.rows_of(q)
            self.assertEqual(rows, ["app-vs", "web-vs"], q)
            self.assertNotIn("것만", out["reply"], q)
        self.assertEqual(self.rows_of("10.0.0.10 제외하면 안 돼 다운된 VS")[1], ["app-vs"])      # its own fault word stays
        self.assertIn("VIP 10.0.0.10, 10.0.0.11 인 것만", self.rows_of("10.0.0.10 외에 10.0.0.11 VS도")[0]["reply"])
        for q in ("10.0.0.10 외부 접속 안 돼", "10.0.0.10 외에서 접속 안 돼", "10.0.0.10 외의 대역에서 접속 안 돼"):
            self.assertIn("'10.0.0.10' 점검", self.rows_of(q)[0]["reply"], q)
        # QA round 2: read only to the end of a plain ask for the VSs; each of these is what it was.
        for q in ("10.0.0.10 외에는 VS 필요 없어", "10.0.0.10 외에 다른 건 관심 없어 VS", "10.0.0.10 외에 다른 VS 는 됐어",
                  "10.0.0.10 외에 아무것도 안 나오게 VS", "10.0.0.10 외에 다른 VS 목록 상태는 이제 됐어"):
            self.assertIn("VIP 10.0.0.10 인 것만", self.rows_of(q)[0]["reply"], q)
        for q in ("10.0.0.10 외에 다른 데서 접속 안 돼", "10.0.0.10 외의 네트워크에서 접속 안 돼"):
            self.assertIn("'10.0.0.10' 점검", self.rows_of(q)[0]["reply"], q)
        for q in ("10.0.0.10 외에 나머지 가상 서비스 상태 알려줘", "10.0.0.10 외에 다른 VS 있어?", "10.0.0.10 외에 다른 VS 점검"):
            self.assertEqual(self.rows_of(q)[1], ["app-vs"], q)

    def test_addresses_joined_before_the_negation_are_all_left_out(self):
        self.assertEqual([ip for ip, _a, _b in S.negated_addresses("10.0.0.10 이랑 10.0.0.11 말고 VS", ["10.0.0.10", "10.0.0.11"])],
                         ["10.0.0.10", "10.0.0.11"])
        self.assertEqual([ip for ip, _a, _b in S.negated_addresses("10.0.0.10 말고 10.0.0.11 인 VS", ["10.0.0.10", "10.0.0.11"])],
                         ["10.0.0.10"])
        svc = service()
        out = asyncio.run(svc.query("10.0.0.10 이랑 10.0.0.11 말고 VS 목록"))
        self.assertIn("VIP 10.0.0.10, 10.0.0.11 이 아닌 것만", out["reply"])
        self.assertEqual(svc.last_rows, [])

    def test_the_check_leaves_the_negated_address_out_too(self):
        # r2 P3-c: the list left it out and the check took it as a target.
        log = []
        out = asyncio.run(service(log).query("VIP 10.0.0.11 말고 10.0.0.10 접속 안 돼"))
        self.assertEqual(out["kind"], "check")
        self.assertIn("web-vs", out["reply"])
        self.assertNotIn("app-vs", out["reply"])
        out = asyncio.run(service().query("VIP 10.0.0.10 말고 점검", name="app-vs"))     # a name: it is the target
        self.assertEqual(out["kind"], "check")
        self.assertIn("app-vs", out["reply"])
        svc = service()
        out = asyncio.run(svc.query("10.0.0.10 아닌 VS 점검"))            # no address left to check: the list answers
        self.assertEqual(out["kind"], "virtualservice")
        self.assertEqual([r["name"] for r in svc.last_rows], ["app-vs"])
        cfg = Config(host="10.0.0.5", user="ro", password="pw")
        svc = S.AviService(cfg, AviClient(cfg, transport=controller([])))
        out = asyncio.run(svc.query("컨트롤러 10.0.0.5 랑 컨트롤러 10.0.0.6 접속 안 돼"))
        self.assertIn("10.0.0.6 이 Avi 컨트롤러 자신의 주소라면", out["reply"])
        self.assertIn("\"Avi 풀 멤버 10.0.0.6\"", out["reply"])

    def test_addresses_joined_before_the_negation_leave_the_address_to_check(self):
        # r9 P2-1 (Codex): the joined spans share their end; cut one by one, the second cut took 10.0.0.10 with it,
        # nothing was left to check and the sentence became "VS 0개" -- read as "all is well".
        for q in ("VIP 10.0.0.12 이랑 10.0.0.11 말고 10.0.0.10 접속 안 돼", "10.0.0.12, 10.0.0.11 말고 10.0.0.10 점검",
                  "VIP 10.0.0.12 과 10.0.0.11 빼고 10.0.0.10 점검해줘", "10.0.0.12 하고 10.0.0.11 제외하고 10.0.0.10 상태 점검",
                  # one negated alone, as before
                  "VIP 10.0.0.11 말고 10.0.0.10 접속 안 돼", "VIP 10.0.0.12 말고 10.0.0.10 점검"):
            out = asyncio.run(service().query(q))
            self.assertEqual(out["kind"], "check", q)
            self.assertIn("'10.0.0.10' 점검", out["reply"], q)
            self.assertIn("web-vs", out["reply"], q)
            self.assertNotIn("app-vs", out["reply"], q)
        q = "VIP 10.0.0.12 이랑 10.0.0.11 말고 10.0.0.10 접속 안 돼"
        spans = [(a, b) for _ip, a, b in S.negated_addresses(q, T_IPS.findall(q))]
        self.assertEqual(len(spans), 2)
        self.assertEqual(T_IPS.findall(S.without_spans(q, spans)), ["10.0.0.10"])
        self.assertEqual(S.without_spans("ab 12 이랑 11 말고 10 cd", [(3, 14), (9, 14)]), "ab   10 cd")    # overlapping
        self.assertEqual(S.without_spans("a1 b c2 d", [(7, 8), (0, 3)]), " b c2 d")                       # apart, any order
        self.assertEqual(S.without_spans("abcdefghij", [(0, 8), (2, 5)]), " ij")                            # one inside another
        # the neighbours: joined negations with no address left are the list of the others; "말고도" adds one
        svc = service()
        out = asyncio.run(svc.query("VIP 10.0.0.12 이랑 10.0.0.11 말고 VS 목록"))
        self.assertEqual(out["kind"], "virtualservice")
        self.assertIn("VIP 10.0.0.12, 10.0.0.11 이 아닌 것만", out["reply"])
        self.assertEqual([r["name"] for r in svc.last_rows], ["web-vs"])
        svc = service()
        out = asyncio.run(svc.query("VIP 10.0.0.10 말고도 10.0.0.11 인 VS 도"))
        self.assertIn("VIP 10.0.0.10, 10.0.0.11 인 것만", out["reply"])
        self.assertEqual(sorted(r["name"] for r in svc.last_rows), ["app-vs", "web-vs"])

    def test_the_empty_list_knows_the_configured_address_without_a_word(self):
        cfg = Config(host="https://10.0.0.5:443", user="ro", password="pw")
        svc = S.AviService(cfg, AviClient(cfg, transport=controller([])))
        out = asyncio.run(svc.query("VIP 10.0.0.5 인 VS 목록"))
        self.assertEqual(out["kind"], "virtualservice")
        self.assertIn("10.0.0.5 는 이 연결이 붙어 있는 Avi 컨트롤러의 주소입니다", out["reply"])
        self.assertEqual(out["next"][0], C.CONTROLLER_NEXT)
        out = asyncio.run(svc.query("VIP 10.0.0.99 인 VS 목록"))                 # another address: nothing about the controller
        self.assertNotIn("컨트롤러", out["reply"])
        self.assertNotIn(C.CONTROLLER_NEXT, out["next"])

    def test_the_particle_for_every_last_digit(self):
        for d in "0123456789":
            closed = d in "013678"            # 영 일 삼 육 칠 팔 end in a consonant
            ip = "10.0.0." + d
            self.assertTrue(C.controller_hint([ip], "").startswith(f"{ip} {'이' if closed else '가'} "), ip)
            self.assertIn(f"{ip} {'은' if closed else '는'} 이 연결이", C.controller_hint([ip], ip), ip)

T_IPS = __import__('re').compile(r'\d+\.\d+\.\d+\.\d+')


KINDS_VS = S.KINDS["virtualservice"][0]


class TestWhatTheSentenceSaysWithoutAName(unittest.TestCase):
    """named.py (12-28): an exclusion answered the other way round, a name dropped in silence, a condition not applied."""

    def rows(self, q, name="", **kw):
        svc = service(honour_filter=True, **kw)
        out = asyncio.run(svc.query(q, name=name))
        return out, sorted(str(r.get("name") or r.get("object")) for r in svc.last_rows)

    def test_severe_and_heartbeat_left_out(self):
        for q in ("심각한 알림 말고 알림", "심각하지 않은 알림", "중요한 건 제외하고 알림", "수준 높음 말고 알림", "심각한 알림 외에 알림"):
            out, rows = self.rows(q)
            self.assertEqual(rows, ["ks-avi-se2"], q)
            self.assertIn("수준 높음 빼고", out["reply"], q)
        for q in ("heartbeat 말고 알림", "heartbeat 알림 빼고 알림"):
            out, rows = self.rows(q)
            self.assertEqual(rows, ["app-vs"], q)
            self.assertIn("heartbeat 관련 빼고", out["reply"], q)
        for q in ("심각한 알림 말고도 다른 알림", "심각한 알림 제외하지 마", "heartbeat 말고도 알림"):
            self.assertEqual(self.rows(q)[1], ["app-vs", "ks-avi-se2"], q)
        self.assertEqual(self.rows("심각한 알림 말고 heartbeat 알림")[1], ["ks-avi-se2"])
        # as before: the severe ones wanted, a doubt, a double negation, no alert asked
        for q in ("심각한 알림만", "중요하지 않은 알림 말고 심각한 것만", "중요하지 않은 알림 빼고", "심각하지 않은 거 맞아? 알림",
                  "심각하지 않아? 알림", "심각하지 않은데 알림 보여줘"):
            self.assertIn("수준 높음만", self.rows(q)[0]["reply"], q)
        for q in ("heartbeat 알림 있어?", "heartbeat 말고 SE 상태"):
            self.assertIn("heartbeat 관련만", self.rows(q)[0]["reply"], q)

    def test_a_level_not_read_is_counted_not_listed(self):
        alerts = {"count": 3, "results": ALERT["results"] + [{"timestamp": 1764540000.0, "obj_name": "x", "summary": "s"}]}
        out, rows = self.rows("심각한 알림 말고 알림", answers=dict(ANSWERS, **{"/api/alert": alerts}))
        self.assertEqual(rows, ["ks-avi-se2"])
        self.assertIn("수준을 읽지 못한 1건은 비교하지 못함", out["reply"])

    def test_the_exact_name_is_that_object(self):
        for q, kind, want in (("web-vs 상태 알려줘", "virtualservice", ["web-vs"]), ("web-vs의 상태", "virtualservice", ["web-vs"]),
                              ("web-vs랑 app-vs 상태", "virtualservice", ["app-vs", "web-vs"]),
                              ("web-pool 상태 알려줘", "pool", ["web-pool"]), ("ks-avi-se2 상태 알려줘", "serviceengine", ["ks-avi-se2"]),
                              ("app-vs 알림", "alert", ["app-vs"]), ("app-pool 알림 있어?", "alert", [])):
            out, rows = self.rows(q)
            self.assertEqual((out["kind"], rows), (kind, want), q)
        # not taken: another case, a part of a name, any other word in the sentence, another kind said
        for q in ("WEB-VS 상태", "web-v 상태", "web-vs 보다 헬스 낮은 VS", "web-vs 재시작 알려줘", "web-vs 풀 상태", "web-pool VS 상태",
                  "web-vs랑 web-pool 상태", "top-5 VS 보여줘", "nsx-alb 상태"):
            out, rows = self.rows(q)
            self.assertEqual(len(rows), 2, q)
            self.assertNotIn("없습니다", out["reply"], q)

    def test_an_alert_of_a_longer_name_is_not_that_objects(self):
        alerts = {"count": 1, "results": [{"timestamp": 1764560000.0, "level": "ALERT_HIGH", "obj_name": "app-vs-2", "summary": "down"}]}
        self.assertEqual(self.rows("app-vs 알림", answers=dict(ANSWERS, **{"/api/alert": alerts}))[1], [])

    def test_an_absent_name_is_said_only_when_every_inventory_was_read(self):
        for q in ("zz-vs 상태 알려줘", "zz-pool 있어?", "zz-vs 알림 있어?"):
            out, rows = self.rows(q)
            self.assertEqual(len(rows), 2, q)                    # the table is what it was
            self.assertIn("이름이 든 가상 서비스·풀·서비스 엔진은 테넌트 admin 에 없습니다", out["reply"], q)
        out, _rows = self.rows("zz-vs 상태 알려줘", missing=("/api/serviceengine-inventory",))
        self.assertNotIn("없습니다", out["reply"])
        self.assertIn("'zz-vs' 이름을 찾는 조회가 실패해 이름으로 좁히지 않았습니다", out["reply"])
        part = {"count": 9000, "results": SE["results"]}            # read in part: not known to be absent
        out, _rows = self.rows("zz-vs 상태 알려줘", answers=dict(ANSWERS, **{"/api/serviceengine-inventory": lambda _r: part}))
        self.assertNotIn("없습니다", out["reply"])

    def test_the_severe_ones_are_hidden_only_when_the_whole_sentence_says_so(self):
        # QA of 12-28, P2-1: these want the severe ones (or all), and got the others.
        for q in ("심각하지 않은 알림은 무시하고 보여줘", "중요하지 않은 알림은 숨기고 보여줘", "심각하지 않은 알림은 필요 없어",
                  "심각하지 않은 알림은 안 봐도 돼", "심각하지 않은 알림도 보여줘", "심각하지 않은 알림까지 전부", "심각하지 않은 것도 포함 알림",
                  "심각한 알림 빼고 다 숨겨줘", "심각한 알림 말고는 필요 없어", "심각한 알림 제외했어?"):
            out, rows = self.rows(q)
            self.assertIn("수준 높음만", out["reply"], q)
            self.assertEqual(rows, ["app-vs"], q)
        for q in ("심각하지 않은 알림만 보여줘", "중요하지 않은 알림 목록", "심각하지 않은 알림 있어?", "심각한 알림 빼고 나머지 보여줘"):
            self.assertEqual(self.rows(q)[1], ["ks-avi-se2"], q)
        for q in ("heartbeat 알림 제외됐어?", "heartbeat 말고 알림은 필요 없어"):
            self.assertIn("heartbeat 관련만", self.rows(q)[0]["reply"], q)

    def test_the_exclusion_over_a_page_cut_short_says_so(self):
        many = {"count": 300, "results": [dict(ALERT["results"][0], timestamp=1764560000.0 - i) for i in range(100)]}
        out, rows = self.rows("심각한 알림 말고 알림", answers=dict(ANSWERS, **{"/api/alert": many}))
        self.assertEqual(rows, [])
        self.assertIn("300건 중 최근 100건 안에서만", out["reply"])

    def test_a_kind_word_between_the_name_and_the_exclusion_is_what_is_left_out(self):
        # P2-2: the alerts, the engines or the pools are left out, not the object.
        for q, name in (("app-vs 알림 말고 VS 상태 보여줘", "app-vs"), ("ks-avi-se1 SE 말고 VS 목록", "ks-avi-se1"),
                        ("web-vs 풀 말고 VS 상태", "web-vs"), ("web-vs 관련 알림 말고 헬스 점수", "web-vs")):
            out, _rows = self.rows(q, name)
            self.assertIn(f"'{name}' 가 이름에 든 것만", out["reply"], q)
            self.assertNotIn("적용하지 않았습니다", out["reply"], q)

    def test_a_check_of_the_others_is_no_check_of_the_one_left_out(self):
        # P2-4: name=web-vs came with the sentence that leaves web-vs out.
        out, rows = self.rows("web-vs 말고 VS 점검", "web-vs")
        self.assertEqual((out["kind"], rows), ("virtualservice", ["app-vs", "web-vs"]))
        self.assertIn("'web-vs 말고' 조건은 적용하지 않았습니다", out["reply"])
        self.assertIn(S.CHECK_ONE, out["reply"])
        self.assertIn("'app-vs' 점검", self.rows("web-vs 말고 app-vs 점검", "app-vs")[0]["reply"])
        self.assertIn("'web-vs' 점검", self.rows("web-vs 점검", "web-vs")[0]["reply"])

    def test_nothing_but_that_name_is_no_exclusion(self):
        # QA round 2: the one named is the one wanted; name= stays the filter, or the one checked.
        for q in ("web-vs 말고는 필요 없어 VS", "web-vs 빼고 다 숨겨줘 VS", "web-vs 말고 다른 VS는 안 봐도 돼"):
            out, rows = self.rows(q, "web-vs")
            self.assertEqual(rows, ["web-vs"], q)
            self.assertNotIn("적용하지 않았습니다", out["reply"], q)
        self.assertIn("'web-vs' 점검", self.rows("web-vs 외에는 볼 필요 없으니 점검해줘", "web-vs")[0]["reply"])

    def test_a_controller_that_does_not_answer_is_asked_once(self):
        # P2-3: every inventory was tried in turn, each a timeout.
        def dead(tries, at):
            def handle(req):
                tries.append(req.url.path)
                if req.url.path == at:
                    raise httpx.ConnectTimeout("no answer")
                return httpx.Response(200, json={"version": {"Version": "32.1.3"}})
            return httpx.MockTransport(handle)
        for q in ("web-vs 상태", "ks-avi-se2 상태", "app-vs 알림"):
            tries = []
            cfg = Config(host="c", user="u", password="p")
            out = asyncio.run(S.AviService(cfg, AviClient(cfg, transport=dead(tries, "/login"))).query(q))
            self.assertEqual((out["error"], tries), ("avi_login", ["/login"]), q)
        tries = []
        cfg = Config(host="c", user="u", password="p")
        out = asyncio.run(S.AviService(cfg, AviClient(cfg, transport=dead(tries, KINDS_VS))).query("web-vs 상태"))
        self.assertEqual((out["error"], tries), ("avi_get", ["/login", KINDS_VS]))

    def test_common_words_are_no_names(self):
        for q in ("service-engine 상태", "virtual-service 상태", "health-score 보여줘", "server-down 알림", "control-plane 상태", "SE-group 상태"):
            out, rows = self.rows(q)
            self.assertEqual(len(rows), 2, q)
            self.assertNotIn("없습니다", out["reply"], q)

    def test_a_condition_not_applied_is_said(self):
        for q, name, said in (("web-vs 말고 VS 목록", "", "'web-vs 말고'"), ("web-vs 말고 VS 목록", "web-vs", "'web-vs 말고'"),
                              ("web-vs랑 app-vs 빼고 VS", "", "'web-vs, app-vs 빼고'"), ("web-pool 말고 풀 상태", "", "'web-pool 말고'"),
                              ("ks-avi-se1 말고 서비스 엔진", "", "'ks-avi-se1 말고'"), ("app-vs 말고 알림", "", "'app-vs 말고'"),
                              ("이름에 app 안 들어간 VS", "", "'이름에 app 없음'"), ("이름에 app 포함되지 않은 VS", "", "'이름에 app 없음'"),
                              ("UP 아닌 풀 몇 개?", "", "'UP 아님'"), ("서버가 없는 풀", "", "'멤버 없는 풀'")):
            out, rows = self.rows(q, name)
            self.assertEqual(len(rows), 2, q)
            self.assertIn(said + " 조건은 적용하지 않았습니다", out["reply"], q)
        out, _rows = self.rows("멤버 없는 풀 있어?")
        self.assertEqual(out["kind"], "members")
        self.assertIn("'멤버 없는 풀' 조건은 적용하지 않았습니다", out["reply"])
        for q, name in (("web-vs 말고도 VS 목록", ""), ("이름에 app 들어간 VS", ""), ("UP 아닌가? VS", ""), ("다운된 풀", ""),
                        ("web-vs 말고 app-vs 점검", "app-vs"), ("web-pool 멤버 상태", ""), ("Avi 풀 상태", "")):
            self.assertNotIn("적용하지 않았습니다", self.rows(q, name)[0]["reply"], q)
        self.assertEqual(self.rows("다운된 Avi 풀 목록")[1], ["app-pool"])     # what the line tells to ask

if __name__ == "__main__":
    unittest.main()
