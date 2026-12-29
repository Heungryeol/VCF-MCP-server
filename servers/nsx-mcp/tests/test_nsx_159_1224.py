"""What the 159 run of #1189 (2026-12-24) found: ids the URL could not hold, a count that stopped on one group's own fault, a
load balancer state refused for all enforcement points at once, and a manager cluster of one node counted as two."""
import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "src"))

import demo_dryrun  # noqa: E402
import httpx  # noqa: E402
from nsx_mcp.query import NsxQuery, _nsx_points, _turned_down, _unknown_names, _unread  # noqa: E402
from nsx_mcp.shape import path_id, wire_len  # noqa: E402
from test_nsx_counts_1135 import COUNTS, Lab  # noqa: E402

BRACKETS = "NLB.VIP.[kube-dns_53_UDP]"
EP = "/infra/sites/default/enforcement-points/default"
REFUSED = "The requested runtime information cannot be retrieved for all EnforcementPoints because there is no support"


class TestAnIdInAUrl(Lab):
    def test_the_brackets_are_encoded_and_the_rest_is_as_it_was(self):
        self.assertEqual(path_id(BRACKETS), "NLB.VIP.%5Bkube-dns_53_UDP%5D")
        for plain in ("g-web", "4206C988-8227-CEE9", "a_b.c~d", "default:ns-1", "x@y,z(1)", "None"):
            self.assertEqual(path_id(plain), plain)
        self.assertEqual(path_id("a b/c?d#e%f"), "a%20b%2Fc%3Fd%23e%25f")
        # The client sends what it is given: brackets as they are, and an escape once.
        self.assertIn(b"%5Bkube-dns_53_UDP%5D/", httpx.Request("GET", f"https://nsx/x/{path_id(BRACKETS)}/m").url.raw_path)

    def test_the_groups_of_kubernetes_are_counted(self):
        demo_dryrun.GROUPS = [{"id": BRACKETS, "display_name": BRACKETS}, {"id": "g-web", "display_name": "g-web"}]
        demo_dryrun.GROUP_VMS = {path_id(BRACKETS): [{"display_name": "a"}, {"display_name": "b"}], "g-web": [{"display_name": "c"}]}
        out = self.ask(COUNTS)
        self.assertTrue(out["headline"].startswith("보안 그룹 2개 · 멤버 VM 합계 3대"), out["headline"])
        self.assertNotIn("읽지", out["headline"])
        self.assertFalse([u for u in self.asked if "[" in u])
        self.assertIn("VM 2대", self.ask(f"{BRACKETS} 그룹 멤버 VM", name=BRACKETS)["headline"])


class TestOneGroupsOwnFault(Lab):
    def test_the_count_goes_on(self):
        # 24 in a row "The URI is invalid" stopped it at 288 of 464.
        self.groups(464)
        self.fails = {f"/groups/id-{i}/members/": (400, "The URI is invalid.") for i in range(100)}
        head = self.ask(COUNTS)["headline"]
        self.assertEqual(len(self.member_reads()), 464)
        self.assertTrue(head.startswith("보안 그룹 464개 · 멤버 VM 합계 364대(멤버를 읽은 364개 그룹) · 멤버를 읽지 못한 그룹: grp-000,"), head)
        self.assertNotIn("멈", head)

    def test_a_refusal_or_a_busy_manager_stops_it(self):
        self.groups(464)
        for status in (401, 403, 429, 500, 503):
            self.asked.clear()
            self.fails = {"/members/virtual-machines": (status, "no")}
            self.assertIn("이어진 24개를 모두 읽지 못해 멈췄고, 나머지 440개", self.ask(COUNTS)["headline"], status)
            self.assertEqual(len(self.member_reads()), 24, status)


    def test_a_missing_group_among_the_refusals(self):
        # One 404 in each 24 let all 464 go out, with a sign-in for each 401 (QA of #1200).
        self.groups(464)
        for status, own, reads in ((403, 1, 24), (401, 12, 24), (403, 13, 464)):
            self.asked.clear()
            self.fails = {f"/groups/id-{i}/members/": (404, "gone") for i in range(464) if i % 24 < own}
            self.fails["/members/virtual-machines"] = (status, "no")
            self.ask(COUNTS)
            self.assertEqual(len(self.member_reads()), reads, (status, own))
        self.asked.clear()                                               # one that is read: the account is let in
        self.fails = {f"/groups/id-{i}/members/": (403, "no") for i in range(464) if i % 24}
        self.ask(COUNTS)
        self.assertEqual(len(self.member_reads()), 464)


class TestASecretInNsxsWords(unittest.TestCase):
    def test_hidden_but_for_a_syntax_error(self):
        def said(text):
            return _unread({"x": {"error": "e", "status": 400, "detail": text}})
        for text in ("password: hunter", "password: Secret!", "api_key: abcdef", "secret: abc", "credential: root", "session_id: abc", "password=abc",
                     "token=abc", "token: ab12", "access_token: abcdefghijkl", '"token": "abc"'):
            value = text.split(":")[-1].split("=")[-1].strip(' "')
            self.assertNotIn(value, said(text), text)
            self.assertIn("****", said(text), text)
        self.assertIn("Unexpected token: foo", said("Unexpected token: foo"))


class TestTheEnforcementPoint(Lab):
    """The demo's one service "lb-prod" and more of them, refused for all enforcement points at once."""

    def setUp(self):
        super().setUp()
        for what in ("LB_VSERVERS", "LB_SERVICE_STATUS"):
            self.addCleanup(setattr, demo_dryrun, what, getattr(demo_dryrun, what))
        self.calls, self.point = [], EP
        self.real = demo_dryrun.FakeNsx.send

    def lab(self, services, answers_one=lambda svc: True, points=True, empty=(), words=REFUSED):
        """`services`: {id: size}. Each refuses the read of all points; `answers_one` says whether it answers for one."""
        demo_dryrun.LB_VSERVERS = [{"id": f"vs-{s}", "display_name": f"vs-{s}", "path": f"/infra/lb-virtual-servers/vs-{s}", "ip_address": "10.0.0.1", "ports": ["80"],
                                    "enabled": True, "pool_path": "/infra/lb-pools/pool-web", "lb_service_path": f"/infra/lb-services/{s}"} for s in services]
        real, lab = demo_dryrun.FakeNsx.send, self

        async def send(fake, prepared, *args, **kwargs):
            url, query = prepared.url, dict(prepared.query or {})
            if url.endswith("/infra/lb-services"):
                return 200, {"results": [{"id": s, "size": size} for s, size in services.items()]}, {}
            if url.endswith("/enforcement-points"):
                listed = [{"id": self.point.rsplit("/", 1)[-1], "path": self.point}]
                return (200, {"results": points if isinstance(points, list) else listed}, {}) if points else (403, {"error_message": "no"}, {})
            if "/lb-services/" in url:
                svc = url.split("/lb-services/")[1].split("/")[0]
                lab.calls.append((svc, query.get("enforcement_point_path", "")))
                if query.get("enforcement_point_path", "").endswith("/alb-endpoint"):
                    return 400, {"error_message": "no support for alb-endpoint"}, {}
                if not query.get("enforcement_point_path") or not answers_one(svc):
                    return 400, {"error_message": words if query.get("enforcement_point_path") else REFUSED}, {}
                if svc in empty or (svc, query["enforcement_point_path"].rsplit("/", 1)[-1]) in empty:
                    return 200, {"results": []}, {}
                return 200, {"results": [{"virtual_servers": [{"virtual_server_path": f"/infra/lb-virtual-servers/vs-{svc}", "status": "UP"}],
                                          "pools": [{"pool_path": "/infra/lb-pools/pool-web", "members": [{"ip_address": "10.1.0.11", "port": "443", "status": "UP"}]}]}]}, {}
            return await real(fake, prepared, *args, **kwargs)
        demo_dryrun.FakeNsx.send = send

    def test_asked_again_for_one(self):
        for points in (True, False):                                     # the list of them refused: NSX's own default
            self.calls.clear()
            self.lab({f"lb-{i}": "SMALL" for i in range(3)}, points=points)
            head = self.ask("로드밸런서 서비스 상태 알려줘")["headline"]
            self.assertIn("런타임 상태(detailed-status): UP 3 ·", head)
            self.assertNotIn("읽지 못", head)
            self.assertEqual(sorted(self.calls), sorted([(f"lb-{i}", p) for i in range(3) for p in ("", EP)]))
        self.assertIn("UP 1", self.ask("LB 풀 멤버 상태")["headline"])
        self.calls.clear()
        self.point = "/infra/sites/default/enforcement-points/nsxt-ep"                  # the one this manager has
        self.lab({"lb-0": "SMALL"})
        self.ask("로드밸런서 상태")
        self.assertEqual([p for _svc, p in self.calls], ["", self.point])

    def test_avis_point_is_not_the_one_asked(self):
        # NSX lists "alb-endpoint" before "default" (159, 12-24).
        alb = {"id": "alb-endpoint", "path": EP.replace("/default", "/alb-endpoint", 2).replace("sites/alb-endpoint", "sites/default")}
        nsx = {"id": "default", "path": EP}
        self.assertEqual(alb["path"], "/infra/sites/default/enforcement-points/alb-endpoint")
        kinds = {"connection_info": {"resource_type": "AviConnectionInfo"}}, {"connection_info": {"resource_type": "NSXTConnectionInfo"}}
        for listed in ([alb, nsx], [{**alb, **kinds[0]}, {**nsx, **kinds[1]}], [{**alb, "id": "lb-ep", "path": EP[:-7] + "lb-ep", **kinds[0]}, nsx], [alb]):
            self.calls.clear()
            self.lab({"a_dlb": "DLB", "b_dlb": "DLB"}, points=listed)
            head = self.ask("로드밸런서 서비스 상태 알려줘")["headline"]
            self.assertIn("런타임 상태(detailed-status): UP 2 ·", head, listed)
            self.assertEqual({p for _svc, p in self.calls}, {"", EP}, listed)
        other = EP[:-7] + "nsx-2"
        self.assertEqual(_nsx_points([{"path": other}, alb, nsx, {"path": EP[:-7] + "albatros"}, {"path": EP[:-7] + "x"}]), [EP, other, EP[:-7] + "albatros"])
        self.assertEqual(_nsx_points({"error": "x"}), [EP])
        self.assertEqual(_nsx_points([{"path": EP[:-7] + "avi-1", **kinds[1]}]), [EP[:-7] + "avi-1"])          # NSX's by its own word, whatever the name

    def test_two_points_of_nsx(self):
        self.lab({f"s{i}": "SMALL" for i in range(5)}, points=[{"path": EP}, {"path": EP[:-7] + "nsx-2"}], empty=[(f"s{i}", "default") for i in range(5)])
        self.assertIn("UP 5", self.ask("로드밸런서 서비스 상태 알려줘")["headline"])

    def test_the_first_three_hold_nothing(self):
        self.lab({f"s{i}": "SMALL" for i in range(5)}, empty=("s0", "s1", "s2"))
        head = self.ask("로드밸런서 서비스 상태 알려줘")["headline"]
        self.assertIn("UP 2", head)
        self.assertIn("읽지 못함 3", head)

    def test_the_points_own_words(self):
        self.lab({"a_dlb": "DLB"}, answers_one=lambda svc: False, words="Distributed LB has no detailed status")
        self.assertIn("NSX 의 응답: Distributed LB has no detailed status", self.ask("로드밸런서 서비스 상태 알려줘")["headline"])

    def test_the_first_ones_own_refusal(self):
        self.lab({f"s{i}": "SMALL" for i in range(6)}, answers_one=lambda svc: svc not in ("s0", "s1"))
        head = self.ask("로드밸런서 서비스 상태 알려줘")["headline"]
        self.assertIn("UP 4", head)
        self.assertIn("읽지 못함 2", head)

    def test_still_refused_is_not_asked_a_hundred_times(self):
        self.lab({f"clusterip_{i}_dlb": "DLB" for i in range(100)}, answers_one=lambda svc: False)
        head = self.ask("로드밸런서 서비스 상태 알려줘")["headline"]
        self.assertEqual(len([c for c in self.calls if c[1]]), 3)
        self.assertIn("읽지 못함 100 · 상태를 읽지 못한 LB 서비스: ", head)
        self.assertIn("외 96개(HTTP 400), 그중 100개는 분산 로드밸런서(DLB) — NSX 의 응답: " + REFUSED, head)

    def test_the_two_kinds_are_tried_apart(self):
        # A distributed one first in the list says nothing of the others.
        self.lab({"a_dlb": "DLB", "b_dlb": "DLB", "c": "SMALL", "d": "SMALL"}, answers_one=lambda svc: svc in "cd")
        head = self.ask("로드밸런서 서비스 상태 알려줘")["headline"]
        self.assertIn("읽지 못함 2", head)
        self.assertIn("UP 2", head)
        self.assertIn("a_dlb, b_dlb(HTTP 400), 그중 2개는 분산 로드밸런서(DLB)", head)

    def test_an_empty_answer_for_one_keeps_the_first_reason(self):
        self.lab({"a_dlb": "DLB", "b_dlb": "DLB"}, empty=("a_dlb",))
        head = self.ask("로드밸런서 서비스 상태 알려줘")["headline"]
        self.assertIn("UP 1", head)                                      # the others of its kind are asked all the same
        self.assertIn("읽지 못함 1", head)
        self.assertIn("a_dlb(HTTP 400), 분산 로드밸런서(DLB) — NSX 의 응답: " + REFUSED, head)
        self.assertNotIn("상태 없음", head)
        self.lab({"a_dlb": "DLB"}, empty=("a_dlb",))
        head = self.ask("LB 세션테이블 보여줘")["headline"]
        self.assertIn("읽지 못했습니다(HTTP 400)", head)
        self.assertNotIn("쌓이지 않음", head)

    def test_another_refusal_is_not_asked_again(self):
        self.fails = {"/detailed-status": (403, "Forbidden")}
        self.ask("로드밸런서 상태")
        self.assertEqual(len([u for u in self.asked if "/detailed-status" in u]), 1)
        self.assertFalse([u for u in self.asked if "enforcement-points" in u])

    def turned(self, services, by_point, listing=None):
        """The lab where a point fails its own way: {the point's id: a status, or an exception}. `listing`: the two lists fail so."""
        self.calls.clear()
        self.lab(services, points=[{"path": EP[:-7] + p} for p in ("default", "nsx-2", "nsx-3")])
        lab, send = self, demo_dryrun.FakeNsx.send

        async def failing(fake, prepared, *args, **kwargs):
            point = dict(prepared.query or {}).get("enforcement_point_path", "").rsplit("/", 1)[-1]
            how = by_point.get(point) if point else listing if prepared.url.endswith(("/infra/lb-services", "/enforcement-points")) else None
            if how is None:
                return await send(fake, prepared, *args, **kwargs)
            if point:
                lab.calls.append((prepared.url.split("/lb-services/")[1].split("/")[0], point))
            if isinstance(how, Exception):
                raise how
            return how, {"error_message": f"status {how}"}, {}
        demo_dryrun.FakeNsx.send = failing
        out = self.ask("로드밸런서 서비스 상태 알려줘")["headline"]
        return out, [(svc, p.rsplit("/", 1)[-1]) for svc, p in self.calls if p]

    def test_a_point_that_does_not_answer(self):
        # Eighteen waits of a minute, one after another (QA of #1209).
        many = {**{f"a{i}_dlb": "DLB" for i in range(5)}, **{f"b{i}": "SMALL" for i in range(5)}}
        late = httpx.ReadTimeout("")
        for how in (late, 503, 504):
            head, asked = self.turned(many, {"default": how})                  # the others are asked, it is not again
            self.assertEqual([a for a in asked if a[1] == "default"], [("a0_dlb", "default")], how)
            self.assertIn("UP 10", head, how)
            head, asked = self.turned(many, {"default": how, "nsx-2": how, "nsx-3": how})
            self.assertEqual(asked, [("a0_dlb", "default"), ("a0_dlb", "nsx-2")], how)
            self.assertIn("읽지 못함 1, 묻지 않음 9", head, how)       # of either kind: none of the nine was asked for a point (third QA of #1212)
            self.assertIn(")에서 멈춤, 나머지 9개는 묻지 않음", head, how)
            self.assertEqual(self.turned(many, {"default": 400, "nsx-2": how, "nsx-3": how})[1],
                             [("a0_dlb", "default"), ("a0_dlb", "nsx-2"), ("a0_dlb", "nsx-3")], how)
        self.assertEqual(self.turned(many, {}, listing=late)[1], [])           # both lists timed out: two waits
        # Ended by the lists and by no service: each keeps the refusal it had, and not "묻지 않음 10 · 읽지 못한 LB 서비스: " (QA of #1220).
        for how in (late, 503):
            head = self.turned(many, {}, listing=how)[0]
            self.assertIn("읽지 못함 10", head, how)
            self.assertIn("a0_dlb, a1_dlb, a2_dlb, a3_dlb 외 6개(HTTP 400) — NSX 의 응답: The requested runtime information", head, how)
            self.assertNotIn("묻지 않", head, how)
            table = self.ask("LB 세션테이블 보여줘")["headline"]
            self.assertIn("LB 서비스 a0_dlb, a1_dlb, a2_dlb, a3_dlb 외 6개 의 통계(statistics)를 읽지 못했습니다(HTTP 400).", table, how)
        self.assertEqual(_unread({"a": {"error": 1, "status": 403, "not_asked": True}}), "1개는 묻지 않음")       # never an empty reason
        self.assertIn("UP 10", self.turned(many, {}, listing=403)[0])

    def test_a_500_is_the_services_own(self):
        # 159 (12-24): UP for the status of the distributed service, HTTP 500 for its statistics.
        many = {**{f"a{i}_dlb": "DLB" for i in range(5)}, **{f"b{i}": "SMALL" for i in range(5)}}
        head, asked = self.turned(many, {p: 500 for p in ("default", "nsx-2", "nsx-3")})
        self.assertEqual(asked, [(s, p) for s in ("a0_dlb", "b0") for p in ("default", "default", "nsx-2", "nsx-2")])
        self.assertIn("읽지 못함 10", head)
        self.calls.clear()
        self.lab(many)
        send, seen, alive, first = demo_dryrun.FakeNsx.send, [], set(), 400

        async def own(fake, prepared, *args, **kwargs):
            query = dict(prepared.query or {})
            if "/lb-services/" in prepared.url:
                svc = prepared.url.split("/lb-services/")[1].split("/")[0]
                seen.append((svc, query.get("source", "")))
                if not query.get("enforcement_point_path"):
                    return first, {"error_message": REFUSED}, {}
                if svc.endswith("_dlb") and (svc, query.get("source")) not in alive:
                    return 500, {"error_message": "General error has occurred."}, {}
            return await send(fake, prepared, *args, **kwargs)
        demo_dryrun.FakeNsx.send = own
        for first in (400, 500):
            head = self.ask("로드밸런서 서비스 상태 알려줘")["headline"]       # the other kind is asked all the same
            self.assertIn("읽지 못함 5, UP 5", head)
            self.assertIn("NSX 의 응답: General error has occurred.", head)
        alive.update((f"a{i}_dlb", "realtime") for i in range(5))
        seen.clear()
        self.assertIn("UP 10", self.ask("로드밸런서 서비스 상태 알려줘")["headline"])
        self.assertEqual([c for c in seen if c[1]], [(f"a{i}_dlb", "realtime") for i in range(5)])
        self.assertEqual(len([c for c in seen if c[0].endswith("_dlb") and not c[1]]), 6)              # once each, and once for the point
        self.assertNotIn("읽지 못", self.ask("LB 세션테이블 보여줘")["headline"])

    def test_realtime_is_asked_once_it_answered(self):
        self.lab({f"a{i}_dlb": "DLB" for i in range(3)}, empty=("a0_dlb",))
        send, seen, words = demo_dryrun.FakeNsx.send, [], (400, "source is not supported")

        async def own(fake, prepared, *args, **kwargs):
            query = dict(prepared.query or {})
            if "/lb-services/" in prepared.url and query.get("enforcement_point_path"):
                seen.append((prepared.url.split("/lb-services/")[1].split("/")[0], query.get("source", "")))
                if query.get("source") != "realtime":
                    return 500, {"error_message": "General error has occurred."}, {}
                if words:
                    return words[0], {"error_message": words[1]}, {}
            return await send(fake, prepared, *args, **kwargs)
        demo_dryrun.FakeNsx.send = own
        self.assertIn("NSX 의 응답: General error has occurred.", self.ask("로드밸런서 서비스 상태 알려줘")["headline"])       # not what the second way said
        words = None
        seen.clear()
        self.assertIn("UP 2", self.ask("로드밸런서 서비스 상태 알려줘")["headline"])
        self.assertEqual(seen, [("a0_dlb", ""), ("a0_dlb", "realtime"), ("a1_dlb", "realtime"), ("a2_dlb", "realtime")])

    def test_why_there_is_no_session_table(self):
        words = {"error_message": "General error has occurred."}
        many = {f"a{i}_dlb": "DLB" for i in range(100)}
        self.turned(many, {})
        send = demo_dryrun.FakeNsx.send

        async def own(fake, prepared, *args, **kwargs):
            return (500, words, {}) if prepared.url.endswith("/statistics") else await send(fake, prepared, *args, **kwargs)
        demo_dryrun.FakeNsx.send = own
        self.assertEqual(self.ask("LB 세션테이블 보여줘")["headline"].split("결과입니다. ")[-1], "LB 서비스 a0_dlb, a10_dlb, a11_dlb, a12_dlb 외 96개 의 통계(statistics)를 읽지 못했습니다"
                         "(HTTP 500). — NSX 의 응답: General error has occurred.")

    def test_a_pool_with_no_word_of_its_members(self):
        # 159 (12-24): "상태 없음 165" with the state of every pool in the same answer.
        real = demo_dryrun.FakeNsx.send

        async def send(fake, prepared, *args, **kwargs):
            status, body, headers = await real(fake, prepared, *args, **kwargs)
            if prepared.url.endswith("/detailed-status"):
                body = {"results": [{**r, "pools": [{**{k: v for k, v in p.items() if k != "members" or whole}, "status": "UP"} for p in r.get("pools") or []]
                                     + [{"pool_path": "/infra/lb-pools/pool-api", "status": "DOWN"}] * whole} for r in body["results"]]}
            return status, body, headers
        demo_dryrun.FakeNsx.send, whole = send, 1
        self.assertTrue(self.ask("LB 풀 멤버 상태")["headline"].endswith("UP 1, DISABLED 1 · 멤버를 그룹으로 정한 풀 1개의 상태: DOWN 1"))
        whole = 0
        for q in ("LB 풀 멤버 상태", "로드밸런서 풀 멤버 상태 보여줘"):
            head = self.ask(q)["headline"]
            self.assertTrue(head.endswith("상태 없음 2 · NSX 가 멤버 상태를 주지 않은 풀 1개의 상태: UP 1"), head)
            for cap in (2000, 2800):
                self.assertLessEqual(wire_len(self.ask(q, cap=cap)), cap, q)
        demo_dryrun.FakeNsx.send = real
        self.assertNotIn("주지 않은", self.ask("LB 풀 멤버 상태")["headline"])

    def test_sessions_of_the_virtual_servers_alone(self):
        real = demo_dryrun.FakeNsx.send

        async def send(fake, prepared, *args, **kwargs):
            if prepared.url.endswith("/statistics"):
                return 200, {"results": [{"virtual_servers": [{"virtual_server_path": f"/infra/lb-virtual-servers/vs-{i}", "statistics": {"current_sessions": i}} for i in range(7)],
                                          "pools": [{"pool_path": "/infra/lb-pools/pool-web", "statistics": {"current_sessions": 3}}]}]}, {}
            return await real(fake, prepared, *args, **kwargs)
        demo_dryrun.FakeNsx.send = send
        head = self.ask("LB 세션테이블 보여줘")["headline"]
        self.assertTrue(head.endswith("서버(풀 멤버)별 세션은 NSX 의 응답에 없습니다. 가상 서버 7개의 현재 세션 합 21 — 많은 순: vs-6 6, vs-5 5, vs-4 4, vs-3 3, vs-2 2."), head)
        self.assertTrue(self.ask("ip가 10.1.0.11인 LB 서버 세션테이블 보여줘")["headline"].endswith(" '10.1.0.11' 으로 좁히지 못한 전체의 값입니다."))
        # A virtual server's own count is there (C-5); one whose service was not read is not the sum of the others.
        for q, name, said in (("vs-3 LB 세션테이블", "", "가상 서버 vs-3 의 현재 세션 3."), ("LB 세션테이블 보여줘", "vs-3", "가상 서버 vs-3 의 현재 세션 3."), ("VS-3 가상 서버의 LB 세션테이블", "", "가상 서버 vs-3 의 현재 세션 3."),
                              ("vs-6 과 vs-3 LB 세션테이블", "", "가상 서버 vs-6 의 현재 세션 6, 가상 서버 vs-3 의 현재 세션 3.")):
            self.assertTrue(self.ask(q, name=name)["headline"].endswith("NSX 의 응답에 없습니다. " + said), q)
        both = self.ask("vs-3 과 vs-web LB 세션테이블")["headline"]
        self.assertIn("가상 서버 7개의 현재 세션 합 21", both)
        self.assertTrue(both.endswith(" 'vs-3, vs-web' 으로 좁히지 못한 전체의 값입니다."), both)
        for q in ("vs-web LB 세션테이블", "LB 세션테이블 중에 vs-web 것만 보여줘"):
            self.assertTrue(self.ask(q)["headline"].endswith(" 'vs-web' 으로 좁히지 못한 전체의 값입니다."), q)
        # What else the sentence names is said (third QA of #1212).
        gone = self.ask("vs-3 과 vs-9 LB 세션테이블")["headline"]
        self.assertTrue(gone.endswith("가상 서버 vs-3 의 현재 세션 3. 'vs-9' 은(는) 응답의 가상 서버 중에 없습니다."), gone)
        # The manager's own name is where, and no virtual server that is missing (QA of #1250).
        self.assertTrue(self.ask("ks-mgr9-01 의 vs-3 LB 세션테이블")["headline"].endswith("'ks-mgr9-01' 은(는) 응답의 가상 서버 중에 없습니다."))
        with mock.patch.object(NsxQuery, "_own_names", lambda self: ["ks-mgr9-01"]):
            self.assertTrue(self.ask("ks-mgr9-01 의 vs-3 LB 세션테이블")["headline"].endswith("가상 서버 vs-3 의 현재 세션 3."))
        by_ip = self.ask("ip가 10.1.0.11인 서버와 vs-3 LB 세션테이블")["headline"]
        self.assertTrue(by_ip.endswith("가상 서버 vs-3 의 현재 세션 3. 서버별 값이 없어 '10.1.0.11' 으로는 좁히지 못했습니다."), by_ip)
        for q in ("vs-3 말고 LB 세션테이블", "vs-3 은 빼고 LB 세션테이블 보여줘", "LB 세션테이블 vs-3 제외", "LB session table except vs-3", "vs-3 아닌 LB 세션테이블",
                  "vs-3 외에 LB 세션테이블", "vs-3 없이 LB 세션테이블", "LB session table without vs-3", "LB session table, not vs-3", "LB session table excluding the vs-3"):
            self.assertTrue(self.ask(q)["headline"].endswith("vs-3 을(를) 뺀 가상 서버 6개의 현재 세션 합 18 — 많은 순: vs-6 6, vs-5 5, vs-4 4, vs-2 2, vs-1 1."), q)
        for q in ("vs-3, vs-5 말고 LB 세션테이블", "vs-3 과 vs-5 빼고 LB 세션테이블", "LB session table except vs-3 and vs-5"):
            self.assertTrue(self.ask(q)["headline"].endswith("vs-3, vs-5 을(를) 뺀 가상 서버 5개의 현재 세션 합 13 — 많은 순: vs-6 6, vs-4 4, vs-2 2, vs-1 1, vs-0 0."), q)
        # A name after the word is asked for: "vs-3 말고 vs-5" took vs-5 out as well (QA of #1220).
        for q, said in (("vs-3 말고 vs-5 LB 세션테이블", "가상 서버 vs-5 의 현재 세션 5."), ("vs-3 빼고 vs-5 와 vs-6 LB 세션테이블", "가상 서버 vs-6 의 현재 세션 6, 가상 서버 vs-5 의 현재 세션 5."),
                        ("vs-5 LB 세션테이블, vs-3 말고", "가상 서버 vs-5 의 현재 세션 5."), ("vs-3 외에 vs-5 도 LB 세션테이블", "가상 서버 vs-5 의 현재 세션 5."),
                        ("LB session table for vs-3 not vs-5", "가상 서버 vs-3 의 현재 세션 3.")):
            self.assertTrue(self.ask(q)["headline"].endswith("NSX 의 응답에 없습니다. " + said), q)
        # Taken back: all of them, and no "좁히지 못한".
        for q in ("vs-3만 말고 전체 LB 세션테이블", "vs-3 제외하지 말고 LB 세션테이블 보여줘", "vs-3 은 빼지 말고 LB 세션테이블"):
            self.assertTrue(self.ask(q)["headline"].endswith("가상 서버 7개의 현재 세션 합 21 — 많은 순: vs-6 6, vs-5 5, vs-4 4, vs-3 3, vs-2 2."), q)
        # A word that begins as no known name is not a virtual server that is missing.
        for q in ("top-5 vs-3 LB 세션테이블", "NSX-T vs-3 LB 세션테이블", "lb-prod 의 vs-3 LB 세션테이블"):
            self.assertTrue(self.ask(q)["headline"].endswith("가상 서버 vs-3 의 현재 세션 3."), q)
        self.assertNotIn("뺀", self.ask("vs-3 LB 세션테이블 말고 다른 건 없어?")["headline"])
        for q in ("vs-30 LB 세션테이블", "web-vs-3 LB 세션테이블"):
            self.assertIn("가상 서버 7개의 현재 세션 합 21", self.ask(q)["headline"], q)

    def test_a_long_sentence_is_not_read_for_names_turned_down(self):
        names = ["vs-3", "vs-5"]
        at = time.process_time()
        for text in ("vs-3 " + "과 vs-5 " * 1500, "vs-3" + ", vs-5" * 1500 + " 말고", "vs-3" + " " * 5000 + "말고", "except " + "vs-3 and " * 1500):
            self.assertEqual(_turned_down(text, names), ([], False))
        self.assertLess(time.process_time() - at, 0.2)
        self.assertEqual(_turned_down("vs-3, vs-5 말고", names), (names, False))

    def test_the_sessions_of_few_virtual_servers(self):
        real, only = demo_dryrun.FakeNsx.send, [("web vip-1", 4)]

        async def send(fake, prepared, *args, **kwargs):
            if prepared.url.endswith("/statistics"):
                if gone and gone in prepared.url:
                    return 404, {"error_message": "gone"}, {}
                return 200, {"results": [{"virtual_servers": [{"virtual_server_path": f"/infra/lb-virtual-servers/{k}", "statistics": {"current_sessions": n}} for k, n in only]}]}, {}
            return await real(fake, prepared, *args, **kwargs)
        demo_dryrun.FakeNsx.send, gone = send, ""
        self.assertTrue(self.ask("web vip-1 LB 세션테이블")["headline"].endswith("가상 서버 web vip-1 의 현재 세션 4."))       # no "'vip-1' 은(는) … 없습니다"
        self.assertTrue(self.ask("web vip-1 말고 LB 세션테이블")["headline"].endswith("web vip-1 을(를) 빼면 값이 있는 가상 서버가 남지 않습니다."))
        # A service that was not read is said beside a narrowed answer too.
        demo_dryrun.LB_VSERVERS = [{"id": f"vs-{i}", "display_name": f"vs-{i}", "path": f"/infra/lb-virtual-servers/vs-{i}", "ip_address": "10.0.0.1", "ports": ["80"],
                                    "enabled": True, "pool_path": "/infra/lb-pools/pool-web", "lb_service_path": f"/infra/lb-services/{svc}"} for i, svc in ((1, "a"), (2, "b"))]
        only, gone = [("vs-1", 1), ("vs-2", 2), ("vs-3", 3)], "/lb-services/a/"
        for q in ("vs-1 말고 LB 세션테이블", "vs-2 LB 세션테이블"):
            self.assertTrue(self.ask(q)["headline"].endswith(" 통계를 읽지 못한 LB 서비스: a(HTTP 404) — NSX 의 응답: gone"), q)

    def instead(self, services, respond):
        """The headline when `respond(service, point)` gives an answer of its own (a status with a body, or an exception), and what was asked."""
        demo_dryrun.FakeNsx.send = self.real
        self.turned(services, {})
        send, seen = demo_dryrun.FakeNsx.send, []

        async def own(fake, prepared, *args, **kwargs):
            if "/lb-services/" not in prepared.url:
                return await send(fake, prepared, *args, **kwargs)
            svc, point = prepared.url.split("/lb-services/")[1].split("/")[0], dict(prepared.query or {}).get("enforcement_point_path", "").rsplit("/", 1)[-1]
            seen.append((svc, point))
            how = respond(svc, point, len([1 for _s, p in seen if p]))
            if isinstance(how, Exception):
                raise how
            return (*how, {}) if how else await send(fake, prepared, *args, **kwargs)
        demo_dryrun.FakeNsx.send = own
        return self.ask(self.question)["headline"], seen

    question = "로드밸런서 서비스 상태 알려줘"

    def test_the_reads_side_by_side_stop_too(self):
        # A hundred sign-ins with an old password: the lab's admin account stayed locked (QA of #1212).
        many = {f"a{i:02}_dlb": "DLB" for i in range(100)}
        no = {"error_message": "no"}
        for how in ((401, no), (403, no), (429, no), httpx.ConnectError("refused"), RuntimeError("login")):
            head, seen = self.instead(many, lambda svc, point, nth: how)
            self.assertEqual(len(seen), 1, how)
            self.assertIn("읽지 못함 1, 묻지 않음 99", head, how)
            why = "HTTP " + str(how[0]) if isinstance(how, tuple) else "인증 실패" if isinstance(how, RuntimeError) else "연결 실패"
            self.assertIn(f"a00_dlb({why})에서 멈춤, 나머지 99개는 묻지 않음", head, how)
            head, seen = self.instead(many, lambda svc, point, nth: how if nth > 1 else None)       # once one of them has answered for its point
            self.assertEqual(len([1 for _s, p in seen if p]), 2, how)
            self.assertIn("UP 1, 읽지 못함 1, 묻지 않음 98", head, how)

    def test_nothing_is_asked_after_a_refusal(self):
        head, seen = self.instead({"s0": "SMALL", "s1": "SMALL"}, lambda svc, point, nth: (401, {"error_message": "locked"}) if svc == "s1" else None)
        self.assertEqual(seen, [("s0", ""), ("s1", "")])
        self.assertIn("s1(HTTP 401), s0(HTTP 400)", head)

    def test_time_outs_side_by_side(self):
        head, seen = self.instead({f"a{i:02}_dlb": "DLB" for i in range(100)}, lambda svc, point, nth: httpx.ReadTimeout(""))
        self.assertIn("읽지 못함 2, 묻지 않음 98", head)
        self.assertLessEqual(len(seen), 7)                 # the first, and those already on their way

    def test_a_service_that_was_not_asked_is_not_one_that_failed(self):
        # "읽지 못함 75: s025, s026 … 외 71개(HTTP 403)" for one HTTP 403 (second QA of #1212).
        many = {f"s{i:03}": "SMALL" for i in range(100)}

        def lab(broken, how):
            return self.instead(many, lambda svc, point, nth: how if svc in broken else
                                (200, {"results": [{"virtual_servers": [{"virtual_server_path": f"/infra/lb-virtual-servers/vs-{svc}", "status": "UP"}]}]}))
        no = (403, {"error_message": "no"})
        head, seen = lab(("s025",), no)
        self.assertIn("UP 25, 읽지 못함 1, 묻지 않음 74", head)
        self.assertIn("상태를 읽지 못한 LB 서비스: s025(HTTP 403)에서 멈춤, 나머지 74개는 묻지 않음 — NSX 의 응답: no", head)
        self.assertEqual(len(seen), 26)
        self.assertIn("읽지 못함 1, 묻지 않음 99", lab(("s000",), no)[0])
        # Two that are slow with answers between them are those two (C-3); the sixth in any order ends it, each being a wait.
        for how in ((503, {"error_message": "busy"}), httpx.ReadTimeout("")):
            head, seen = lab(("s010", "s030"), how)
            self.assertIn("UP 98, 읽지 못함 2", head, how)
            self.assertNotIn("묻지 않음", head, how)
            self.assertEqual(len(seen), 100, how)
            head, seen = lab([f"s{i:03}" for i in range(0, 100, 2)], how)
            self.assertIn("읽지 못함 6, UP 5, 묻지 않음 89", head, how)
            self.assertIn("s010, s000, s002, s004 외 2개(", head, how)          # the sixth, which ended them, first
            self.assertIn("에서 멈춤, 나머지 89개는 묻지 않음", head, how)
            self.assertIn("UP 9, 읽지 못함 2, 묻지 않음 89", lab(("s009", "s010"), how)[0], how)          # one after the other
        for q, said in (("LB 풀 멤버 상태", "읽지 못함 2"), ("LB 세션테이블 보여줘", "LB 서비스 s000 의 통계(statistics)를 읽지 못했습니다(HTTP 403). 거기서 멈춰 나머지 99개는 묻지 않았습니다. — NSX 의 응답: no")):
            self.question = q
            self.assertIn(said, lab(("s000",), no)[0], q)

    def test_the_members_of_a_service_that_was_not_asked(self):
        self.question = "LB 풀 멤버 상태"
        rows = [{"lb_service": svc, "_pool": "pool-web", "name": "vs"} for svc in ("a", "b")]
        for failed, said in (({"a": {"error": 1, "status": 403}, "b": {"error": 1, "status": 403, "not_asked": True}}, "읽지 못함 1"),
                             ({"b": {"error": 1, "status": 403, "not_asked": True}}, "묻지 않음 1"), ({}, "상태 없음 1")):
            async def status(services, labels=None, failed=failed):
                return {}, {}, failed
            q = NsxQuery.__new__(NsxQuery)
            q._lb_member_status, q.config = status, mock.Mock(max_response_chars=2800)
            pools = [{"id": "pool-web", "display_name": "pool-web", "members": [{"ip_address": "10.1.0.11", "port": "443"}]}]
            head = asyncio.run(q._lb_members(mock.Mock(note=""), self.question, "", rows, pools, False))[2]
            self.assertIn(f"런타임 상태(detailed-status): {said}", head)

    def test_the_first_read_goes_out_alone(self):
        # With an answer that takes a moment, six sign-ins went out before the first refusal was seen.
        send = demo_dryrun.FakeNsx.send
        self.turned({f"a{i:02}_dlb": "DLB" for i in range(20)}, {})
        inner, seen = demo_dryrun.FakeNsx.send, []

        async def late(fake, prepared, *args, **kwargs):
            if "/lb-services/" not in prepared.url:
                return await inner(fake, prepared, *args, **kwargs)
            seen.append(prepared.url)
            await asyncio.sleep(0.01)
            return 401, {"error_message": "locked"}, {}
        demo_dryrun.FakeNsx.send = late
        self.ask("로드밸런서 서비스 상태 알려줘")
        self.assertEqual(len(seen), 1)
        demo_dryrun.FakeNsx.send = send

    def test_what_could_not_be_read_in_words(self):
        no, left = {"error": 1, "status": 403}, {"error": 1, "status": 403, "not_asked": True}
        self.assertEqual(_unread({"a": no, "b": left, "c": left}), "a(HTTP 403)에서 멈춤, 나머지 2개는 묻지 않음")
        self.assertEqual(_unread({"a": no, "b": {"error": 1, "status": 400}, "c": left}), "a(HTTP 403)에서 멈춤, 나머지 1개는 묻지 않음, 그 밖에 b(HTTP 400)")
        self.assertEqual(_unread({"a": no, "b": {"error": 1, "status": 400}}), "a(HTTP 403), b(HTTP 400)")
        self.assertEqual(_unread({"a": dict(no, distributed=True), "b": left}), "a(HTTP 403)에서 멈춤, 나머지 1개는 묻지 않음")          # of the ones asked only

    def test_what_ended_it_is_said_first(self):
        head, _ = self.instead({f"s{i}": "SMALL" for i in range(4)},
                               lambda svc, point, nth: None if not point else (200, {"results": []}) if svc == "s0" else (401, {"error_message": "locked"}))
        self.assertIn("상태를 읽지 못한 LB 서비스: s1(HTTP 401)에서 멈춤, 나머지 2개는 묻지 않음, 그 밖에 s0(HTTP 400) — NSX 의 응답: locked", head)

    def test_the_one_that_ended_it_and_not_one_before_it(self):
        # "s010(HTTP 503)에서 멈춤 … 그 밖에 x000(HTTP 403)": s010 was slow once, long before (third QA of #1212).
        many = {**{f"s{i:03}": "SMALL" for i in range(50)}, **{f"x{i:03}": "SMALL" for i in range(50)}}
        up = lambda svc: (200, {"results": [{"virtual_servers": [{"virtual_server_path": f"/infra/lb-virtual-servers/vs-{svc}", "status": "UP"}]}]})      # noqa: E731
        for slow in ((503, {"error_message": "busy"}), httpx.ReadTimeout("")):
            head, _ = self.instead(many, lambda svc, point, nth: slow if svc == "s010" else (403, {"error_message": "no"}) if svc == "x000" else up(svc))
            why = "HTTP 503" if isinstance(slow, tuple) else "연결 실패"
            self.assertIn(f"상태를 읽지 못한 LB 서비스: x000(HTTP 403)에서 멈춤, 나머지 49개는 묻지 않음, 그 밖에 s010({why})", head, slow)
        # One point at a time as well: the refusal of the second kind, after a point of the first that did not answer.
        kinds = {**{f"a{i}_dlb": "DLB" for i in range(3)}, **{f"b{i}": "SMALL" for i in range(3)}}
        self.calls.clear()
        self.lab(kinds, points=[{"path": EP[:-7] + p} for p in ("default", "nsx-2")])
        send = demo_dryrun.FakeNsx.send

        async def own(fake, prepared, *args, **kwargs):
            point = dict(prepared.query or {}).get("enforcement_point_path", "").rsplit("/", 1)[-1]
            if "/lb-services/a0_dlb/" in prepared.url and point == "default":
                return 503, {"error_message": "busy"}, {}
            if "/lb-services/b0/" in prepared.url and point:
                return 403, {"error_message": "no"}, {}
            return await send(fake, prepared, *args, **kwargs)
        demo_dryrun.FakeNsx.send = own
        head = self.ask("로드밸런서 서비스 상태 알려줘")["headline"]
        self.assertIn("UP 3, 읽지 못함 1, 묻지 않음 2", head)
        self.assertIn("b0(HTTP 403)에서 멈춤, 나머지 2개는 묻지 않음", head)

    def test_a_pool_of_two_services(self):
        self.question = "LB 풀 멤버 상태"
        for states in (("UP", "DOWN"), ("DOWN", "UP"), ("UP", "UNKNOWN"), ("", "DOWN"), ("DOWN", ""), ("UP", "DISABLED"), ("DISABLED", "UP"), ("UP", "GRACEFUL_DISABLED"),
                       ("UNUSED", "UP"), ("DISABLED", "DOWN"), ("UP", "NEW_WORD"), ("NEW_WORD", "UP")):
            for whole in (True, False):
                def answer(svc, point, nth):
                    state = states[svc == "b"]
                    members = [{"ip_address": "10.1.0.11", "port": "443", "status": state}] if whole else []
                    return 200, {"results": [{"pools": [{"pool_path": "/infra/lb-pools/pool-web", "status": state, "members": members}]}]}
                head, _ = self.instead({"a": "SMALL", "b": "SMALL"}, answer)
                self.assertIn(f"{next(s for s in ('DOWN', 'UNKNOWN', 'DISABLED', 'GRACEFUL_DISABLED', 'UNUSED', 'NEW_WORD') if s in states)} 1", head, (states, whole))
                self.assertNotIn("UP 1", head, (states, whole))

        for states in (("UNUSED", "DISABLED"), ("DISABLED", "UNUSED")):                       # not by the names of the services
            head, _ = self.instead({"a": "SMALL", "b": "SMALL"}, lambda svc, point, nth: (200, {"results": [{"pools": [
                {"pool_path": "/infra/lb-pools/pool-web", "members": [{"ip_address": "10.1.0.11", "port": "443", "status": states[svc == "b"]}]}]}]}))
            self.assertIn("DISABLED 1", head, states)

    def test_a_refused_account_ends_it(self):
        many = {**{f"a{i}_dlb": "DLB" for i in range(5)}, **{f"b{i}": "SMALL" for i in range(5)}}
        for how in (401, 403, 429, httpx.ConnectError("refused"), RuntimeError("login")):
            head, asked = self.turned(many, {"default": how, "nsx-2": how, "nsx-3": how})
            self.assertEqual(asked, [("a0_dlb", "default")], how)
            self.assertIn("읽지 못함 1, 묻지 않음 9", head, how)
        self.assertIn("a0_dlb(HTTP 429)에서 멈춤, 나머지 9개는 묻지 않음", self.turned(many, {"default": 429})[0])
        # An empty answer before it: that point is not asked for the rest either.
        self.calls.clear()
        self.lab(many, points=[{"path": EP}, {"path": EP[:-7] + "nsx-2"}], empty=[(s, "default") for s in many])
        send = demo_dryrun.FakeNsx.send

        async def busy(fake, prepared, *args, **kwargs):
            return (429, {"error_message": "busy"}, {}) if str(dict(prepared.query or {}).get("enforcement_point_path", "")).endswith("nsx-2") \
                else await send(fake, prepared, *args, **kwargs)
        demo_dryrun.FakeNsx.send = busy
        head = self.ask("로드밸런서 서비스 상태 알려줘")["headline"]
        self.assertIn("읽지 못함 1, 묻지 않음 9", head)
        self.assertIn("a0_dlb(HTTP 429)에서 멈춤, 나머지 9개는 묻지 않음 — NSX 의 응답: busy", head)      # not the HTTP 400 of the read before the points
        self.assertEqual([c for c in self.calls if c[1]], [("a0_dlb", EP)])

    def test_the_cap_holds(self):
        self.lab({f"clusterip_{i}_dlb": "DLB" for i in range(100)}, answers_one=lambda svc: False)
        for cap in (2000, 2800):
            for q in ("로드밸런서 서비스 상태 알려줘", "LB 풀 멤버 상태"):
                self.assertLessEqual(wire_len(self.ask(q, cap=cap)), cap, (cap, q))


class TestTheSessionsOfTheOthers(Lab):
    """#1195 N-31, N-32: where the servers' own counts come (159), "vs-3 말고" gave vs-3, and names of nothing gave the whole table."""

    def setUp(self):
        super().setUp()
        for what in ("LB_VSERVERS", "LB_POOLS", "LB_SERVICE_STATS", "VIFS"):
            self.addCleanup(setattr, demo_dryrun, what, getattr(demo_dryrun, what))
        # web-01 is a VM of NSX's inventory and no name of the table: its address is srv-11's.
        demo_dryrun.VIFS = {"5000-1": [{"owner_vm_id": "5000-1", "ip_address_info": [{"source": "VM_TOOLS", "ip_addresses": ["10.1.1.1"]}]}]}
        three = (1, 2, 3)                                  # vs-i on pool-i with srv-i1 and srv-i2, 10*i + j sessions each
        demo_dryrun.LB_VSERVERS = [{"id": f"vs-{i}", "display_name": f"vs-{i}", "ip_address": f"10.10.0.{i}", "ports": ["443"], "enabled": True, "pool_path": f"/infra/lb-pools/pool-{i}",
                                    "lb_service_path": "/infra/lb-services/lb-a", "path": f"/infra/lb-virtual-servers/vs-{i}"} for i in three]
        demo_dryrun.LB_POOLS = [{"id": f"pool-{i}", "display_name": f"pool-{i}", "path": f"/infra/lb-pools/pool-{i}",
                                 "members": [{"display_name": f"srv-{i}{j}", "ip_address": f"10.1.{i}.{j}", "port": "443"} for j in (1, 2)]} for i in three]
        demo_dryrun.LB_SERVICE_STATS = {"lb-a": {"results": [{
            "virtual_servers": [{"virtual_server_path": f"/infra/lb-virtual-servers/vs-{i}", "statistics": {"current_sessions": 20 * i + 3}} for i in three],
            "pools": [{"pool_path": f"/infra/lb-pools/pool-{i}", "members": [{"ip_address": f"10.1.{i}.{j}", "port": "443", "statistics": {"current_sessions": 10 * i + j}}
                                                                              for j in (1, 2)]} for i in three]}]}}

    def head(self, q):
        return self.ask(q)["headline"]

    def test_the_lab(self):
        self.assertTrue(self.head("LB 세션테이블 보여줘").startswith("LB 세션테이블 전체: 서버(풀 멤버) 6개 · 현재 세션 합 129 · 가상 서버별 현재 세션: vs-1 23, vs-2 43, vs-3 63"))
        self.assertTrue(self.head("vs-3 LB 세션테이블").startswith("LB 세션테이블 'vs-3': 서버(풀 멤버) 2개(전체 6개 중) · 현재 세션 합 63"))

    def test_all_but_the_one_turned_down(self):
        for q in ("vs-3 말고 LB 세션테이블", "vs-3 은 빼고 LB 세션테이블 보여줘", "LB 세션테이블 vs-3 제외", "vs-3 가상 서버 말고 LB 세션테이블", "LB session table except vs-3"):
            self.assertTrue(self.head(q).startswith("LB 세션테이블 vs-3 제외: 서버(풀 멤버) 4개(전체 6개 중) · 현재 세션 합 66 · 접속 한 건씩"), q)
        for q, said in (("pool-2 풀은 빼고 LB 세션테이블", "pool-2 제외: 서버(풀 멤버) 4개(전체 6개 중) · 현재 세션 합 86"), ("ip가 10.1.1.1인 서버 말고 LB 세션테이블", "10.1.1.1 제외: 서버(풀 멤버) 5개(전체 6개 중) · 현재 세션 합 118"),
                        ("srv-32 말고 LB 세션테이블", "srv-32 제외: 서버(풀 멤버) 5개(전체 6개 중) · 현재 세션 합 97"), ("lb-a 말고 LB 세션테이블", "")):
            head = self.head(q)
            self.assertTrue(head.startswith("LB 세션테이블 " + said) if said else head == "lb-a 을(를) 빼면 남는 서버(풀 멤버)가 없습니다.", (q, head))

    def test_several_turned_down_together(self):
        for q in ("vs-1, vs-3 말고 LB 세션테이블", "vs-1 과 vs-3 빼고 LB 세션테이블", "vs-1/vs-3 말고 LB 세션테이블", "vs-1·vs-3 말고 LB 세션테이블", "vs-1 이나 vs-3 말고 LB 세션테이블",
                  "vs-1 vs-3 말고 LB 세션테이블", "vs-1 또는 vs-3 빼고 LB 세션테이블", "LB session table except vs-1 and vs-3", "LB session table without vs-1/vs-3"):
            self.assertTrue(self.head(q).startswith("LB 세션테이블 vs-1, vs-3 제외: 서버(풀 멤버) 2개(전체 6개 중) · 현재 세션 합 43"), q)
        self.assertEqual(self.head("vs-1, vs-2, vs-3 말고 LB 세션테이블"), "vs-1, vs-2, vs-3 을(를) 빼면 남는 서버(풀 멤버)가 없습니다.")

    def test_a_name_elsewhere_is_asked_for(self):
        for q, said in (("vs-3 말고 vs-1 LB 세션테이블", "'vs-1': 서버(풀 멤버) 2개(전체 6개 중) · 현재 세션 합 23"), ("vs-1 LB 세션테이블, vs-3 말고", "'vs-1': 서버(풀 멤버) 2개(전체 6개 중) · 현재 세션 합 23"),
                        ("vs-3 빼고 vs-1 과 vs-2 LB 세션테이블", "'vs-1', 'vs-2': 서버(풀 멤버) 4개(전체 6개 중) · 현재 세션 합 66"), ("vs-1 과 vs-2 LB 세션테이블", "'vs-1', 'vs-2': 서버(풀 멤버) 4개(전체 6개 중) · 현재 세션 합 66"),
                        ("vs-3 LB 세션테이블 말고 다른 건 없어?", "'vs-3': 서버(풀 멤버) 2개(전체 6개 중) · 현재 세션 합 63")):
            self.assertTrue(self.head(q).startswith("LB 세션테이블 " + said), (q, self.head(q)))

    def test_a_vm_that_only_the_inventory_names(self):
        head = self.head("web-01 LB 세션테이블")
        self.assertTrue(head.startswith("LB 세션테이블 VM web-01: 서버(풀 멤버) 1개(전체 6개 중) · 현재 세션 합 11"), head)
        self.assertNotIn("없음", head)                      # it is no name of the table, and it is not missing
        for q in ("web-01 말고 LB 세션테이블", "web-01 은 빼고 LB 세션테이블"):
            self.assertTrue(self.head(q).startswith("LB 세션테이블 VM web-01 제외: 서버(풀 멤버) 5개(전체 6개 중) · 현재 세션 합 118 · 접속"), q)
        demo_dryrun.VIFS = {"5000-1": [{"owner_vm_id": "5000-1", "ip_address_info": [{"ip_addresses": [f"10.1.{i}.{j}" for i in (1, 2, 3) for j in (1, 2)]}]}]}
        self.assertEqual(self.head("web-01 말고 LB 세션테이블"), "VM web-01 을(를) 빼면 남는 서버(풀 멤버)가 없습니다.")

    def test_taken_back(self):
        for q in ("vs-3 제외하지 말고 LB 세션테이블 보여줘", "vs-3만 말고 전체 LB 세션테이블", "vs-3 은 빼지 말고 LB 세션테이블"):
            self.assertTrue(self.head(q).startswith("LB 세션테이블 전체: 서버(풀 멤버) 6개 · 현재 세션 합 129"), q)

    def test_names_of_nothing(self):
        out = self.ask("ks-web-vip-01 과 ks-db-vip-01 LB 세션테이블")
        self.assertEqual((out["headline"], out["data"]), ("'ks-web-vip-01, ks-db-vip-01' 라는 LB 서비스·가상 서버·풀·멤버나 VM 을 찾지 못했습니다.", []))
        head = self.head("vs-1 과 ks-db-vip-01 LB 세션테이블")
        self.assertTrue(head.startswith("LB 세션테이블 'vs-1': 서버(풀 멤버) 2개(전체 6개 중) · 현재 세션 합 23"), head)
        self.assertTrue(head.endswith(" · 'ks-db-vip-01' 은(는) LB 서비스·가상 서버·풀·멤버 이름 중에 없음"), head)
        self.assertNotIn("없음", self.head("lb-a 의 vs-1 LB 세션테이블").split("정리함")[-1])
        known = ["vs-1", "vs-3", "pool-1", "web vip-1"]
        for text, unknown in (("vs-9 와 vs-1", ["vs-9"]), ("vs-db 와 vs-1", ["vs-db"]), ("web-db 와 vs-1", []), ("ks-db-vip-01 세션", ["ks-db-vip-01"]), ("top-5 vs-1", []), ("NSX-T 의 vs-1", []), ("lb-prod 의 vs-1", []), ("v4.2 에서 vs-1", []),
                              ("tier-1 의 vs-1", []), ("TLS-1.3 vs-1", []), ("KB-440685 vs-1", []), ("vs-1 과 VS-3", []), ("pool-9", ["pool-9"])):
            self.assertEqual(_unknown_names(text, known, []), unknown, text)
        self.assertEqual(_unknown_names("web vip-1 세션", known, ["web vip-1"]), [])

    def test_a_long_sentence(self):
        at = time.process_time()
        for text in ("vs-1 " + "vs-3 " * 60 + "말고", "ks-a-1 " * 2000, "vs-1" + " " * 4000 + "말고", "vs-1 " + "과 vs-3 " * 1500 + "말고"):
            self.head(text[:20000] + " LB 세션테이블")
        self.assertLess(time.process_time() - at, 1.5)


class TestTwoServicesAndOneUnread(Lab):
    """QA of #1250: a service and its pool named together gave the whole service, and a failed read was "none left" and "no such name"."""
    OF = (("a", (1, 2, 3)), ("b", (5, 6)))                # lb-a: vs-1..3, lb-b: vs-5, vs-6; vs-i on pool-i with srv-i1, srv-i2 (10*i + j sessions)
    UNREAD = " 통계를 읽지 못한 LB 서비스: lb-b(HTTP 500) — NSX 의 응답: General error has occurred."

    def setUp(self):
        super().setUp()
        for what in ("LB_VSERVERS", "LB_POOLS", "LB_SERVICE_STATS", "VIFS"):
            self.addCleanup(setattr, demo_dryrun, what, getattr(demo_dryrun, what))
        every = [(i, s) for s, ids in self.OF for i in ids]
        demo_dryrun.VIFS = {}
        demo_dryrun.LB_VSERVERS = [{"id": f"vs-{i}", "display_name": f"vs-{i}", "ip_address": f"10.10.0.{i}", "ports": ["443"], "enabled": True, "pool_path": f"/infra/lb-pools/pool-{i}",
                                    "lb_service_path": f"/infra/lb-services/lb-{s}", "path": f"/infra/lb-virtual-servers/vs-{i}"} for i, s in every]
        demo_dryrun.LB_POOLS = [{"id": f"pool-{i}", "display_name": f"pool-{i}", "path": f"/infra/lb-pools/pool-{i}",
                                 "members": [{"display_name": f"srv-{i}{j}", "ip_address": f"10.1.{i}.{j}", "port": "443"} for j in (1, 2)]} for i, _ in every]
        demo_dryrun.LB_SERVICE_STATS = {f"lb-{s}": {"results": [{
            "virtual_servers": [{"virtual_server_path": f"/infra/lb-virtual-servers/vs-{i}", "statistics": {"current_sessions": 20 * i + 3}} for i in ids],
            "pools": [{"pool_path": f"/infra/lb-pools/pool-{i}", "members": [{"ip_address": f"10.1.{i}.{j}", "port": "443", "statistics": {"current_sessions": 10 * i + j}}
                                                                              for j in (1, 2)]} for i in ids]}]} for s, ids in self.OF}

    def unread(self):
        self.fails = {"/lb-services/lb-b/statistics": (500, "General error has occurred.")}

    def head(self, q):
        return self.ask(q)["headline"]

    def table(self, q, said):
        head = self.head(q)
        self.assertTrue(head.startswith("LB 세션테이블 " + said), (q, head))
        return head

    def test_the_lab(self):
        self.table("LB 세션테이블 보여줘", "전체: 서버(풀 멤버) 10개 · 현재 세션 합 355")
        self.table("lb-b LB 세션테이블", "'lb-b': 서버(풀 멤버) 4개(전체 10개 중) · 현재 세션 합 226")

    def test_a_service_and_what_is_in_it(self):
        """Said together, whatever words stand between: the pool where it is of that service, and not all of the service
        (QA of #1250, third round: "lb-b 서비스의 pool-5" was all of lb-b where only "의" right behind the name tied them)."""
        for q in ("lb-b 의 pool-5 LB 세션테이블", "lb-b pool-5 LB 세션테이블", "lb-b 에 있는 pool-5 LB 세션테이블", "lb-b 서비스의 pool-5 LB 세션테이블",
                  "lb-b 로드밸런서의 pool-5 LB 세션테이블", "lb-b 서비스에서 pool-5 LB 세션테이블", "lb-b 의 풀 pool-5 LB 세션테이블", "pool-5 풀(lb-b) LB 세션테이블",
                  "lb-b 쪽 pool-5 LB 세션테이블", "pool-5 LB 세션테이블 lb-b", "LB 서비스 lb-b 안에 있는 풀 pool-5 의 LB 세션테이블"):
            head = self.table(q, "'lb-b', 'pool-5': 서버(풀 멤버) 2개(전체 10개 중) · 현재 세션 합 103")
            self.assertNotIn("각각", head, q)
        self.table("lb-a 의 vs-2 LB 세션테이블", "'lb-a', 'vs-2': 서버(풀 멤버) 2개(전체 10개 중) · 현재 세션 합 43")
        self.table("vs-1 pool-1 LB 세션테이블", "'pool-1', 'vs-1': 서버(풀 멤버) 2개(전체 10개 중) · 현재 세션 합 23")
        # A comma with more words behind it is no list of two: "그 안의" ties them.
        self.assertNotIn("각각", self.table("lb-b, 그 안의 pool-5 LB 세션테이블", "'lb-b', 'pool-5': 서버(풀 멤버) 2개(전체 10개 중) · 현재 세션 합 103"))
        # Two of one kind in it are either of them.
        self.assertNotIn("각각", self.table("lb-a 의 vs-1 vs-2 LB 세션테이블", "'lb-a', 'vs-1', 'vs-2': 서버(풀 멤버) 4개(전체 10개 중) · 현재 세션 합 66"))
        # Nothing is of both: each of them, and said to be. The whole of neither is given as if it were the other's.
        for q, both, rows in (("lb-a 의 pool-5 LB 세션테이블", "'lb-a', 'pool-5'", "8개(전체 10개 중) · 현재 세션 합 232"),
                              ("vs-1 pool-2 LB 세션테이블", "'vs-1', 'pool-2'", "4개(전체 10개 중) · 현재 세션 합 66")):
            head = self.table(q, f"{', '.join(sorted(both.split(', ')))}: 서버(풀 멤버) {rows}")
            self.assertIn(f" · {both} 에 함께 해당하는 서버는 없어 각각을 보임", head)

    def test_names_said_side_by_side_are_each_of_them(self):
        """QA of #1250, second round: "vs-1 과 pool-2" was no server at all where it was read as the servers of both at once."""
        for q, said in (("vs-1 과 pool-2 LB 세션테이블", "'pool-2', 'vs-1': 서버(풀 멤버) 4개(전체 10개 중) · 현재 세션 합 66"),
                        ("vs-1 가상 서버와 pool-2 풀 LB 세션테이블", "'pool-2', 'vs-1': 서버(풀 멤버) 4개(전체 10개 중) · 현재 세션 합 66"),
                        ("lb-a, vs-5 LB 세션테이블", "'lb-a', 'vs-5': 서버(풀 멤버) 8개(전체 10개 중) · 현재 세션 합 232"),
                        ("lb-a/vs-5 LB 세션테이블", "'lb-a', 'vs-5': 서버(풀 멤버) 8개(전체 10개 중) · 현재 세션 합 232"),
                        ("lb-a 와 pool-5 LB 세션테이블", "'lb-a', 'pool-5': 서버(풀 멤버) 8개(전체 10개 중) · 현재 세션 합 232"),
                        ("lb-a 와 vs-1 LB 세션테이블", "'lb-a', 'vs-1': 서버(풀 멤버) 6개(전체 10개 중) · 현재 세션 합 129"),
                        ("vs-1 과 pool-1 LB 세션테이블", "'pool-1', 'vs-1': 서버(풀 멤버) 2개(전체 10개 중) · 현재 세션 합 23"),
                        ("pool-5 와 pool-6 LB 세션테이블", "'pool-5', 'pool-6': 서버(풀 멤버) 4개(전체 10개 중) · 현재 세션 합 226"),
                        ("lb-a 와 lb-b LB 세션테이블", "'lb-a', 'lb-b': 서버(풀 멤버) 10개 · 현재 세션 합 355"),
                        # Together with the one before it, each with the one after "과".
                        ("lb-a 의 vs-1 과 vs-2 LB 세션테이블", "'lb-a', 'vs-1', 'vs-2': 서버(풀 멤버) 4개(전체 10개 중) · 현재 세션 합 66"),
                        ("lb-a 의 vs-1 과 vs-5 LB 세션테이블", "'lb-a', 'vs-1', 'vs-5': 서버(풀 멤버) 4개(전체 10개 중) · 현재 세션 합 126"),
                        ("lb-a 의 vs-1 과 pool-5 LB 세션테이블", "'lb-a', 'pool-5', 'vs-1': 서버(풀 멤버) 4개(전체 10개 중) · 현재 세션 합 126"),
                        ("lb-a 의 vs-1, lb-b 의 vs-5 LB 세션테이블", "'lb-a', 'lb-b', 'vs-1', 'vs-5': 서버(풀 멤버) 4개(전체 10개 중) · 현재 세션 합 126"),
                        ("vs-1 과 lb-b 서비스의 vs-5 LB 세션테이블", "'lb-b', 'vs-1', 'vs-5': 서버(풀 멤버) 4개(전체 10개 중) · 현재 세션 합 126")):
            head = self.table(q, said)
            self.assertNotRegex(head, "이 표에 없|받지 못|읽지 못|이름 중에 없|각각", q)
        head = self.table("vs-1 과 lb-a 의 pool-5 LB 세션테이블", "'lb-a', 'pool-5', 'vs-1': 서버(풀 멤버) 8개(전체 10개 중) · 현재 세션 합 232")
        self.assertIn(" · 'lb-a', 'pool-5' 에 함께 해당하는 서버는 없어 각각을 보임", head)

    def test_what_was_not_read_is_not_made_up_for(self):
        self.unread()                                      # what was read is still answered, and what was not is said
        head = self.table("vs-1 과 pool-5 LB 세션테이블", "'pool-5', 'vs-1': 서버(풀 멤버) 2개(전체 6개 중) · 현재 세션 합 23")
        self.assertIn(" · pool-5 은(는) 세션 값을 받지 못함 · 통계를 읽지 못한 LB 서비스: lb-b(HTTP 500)", head)
        head = self.table("lb-a, vs-5 LB 세션테이블", "'lb-a', 'vs-5': 서버(풀 멤버) 6개 · 현재 세션 합 129")
        self.assertIn(" · vs-5 은(는) 세션 값을 받지 못함 · 통계를 읽지 못한", head)
        head = self.table("vs-1 과 lb-b 의 vs-5 LB 세션테이블", "'lb-b', 'vs-1', 'vs-5': 서버(풀 멤버) 2개(전체 6개 중) · 현재 세션 합 23")
        self.assertIn(" · lb-b, vs-5 은(는) 세션 값을 받지 못함 · 통계를 읽지 못한", head)
        # Together with a name that was not read: not the rest of them in its place ("lb-a 의 pool-5" is not all of lb-a).
        head = self.table("vs-1 과 lb-a 의 pool-5 LB 세션테이블", "'lb-a', 'pool-5', 'vs-1': 서버(풀 멤버) 2개(전체 6개 중) · 현재 세션 합 23")
        self.assertIn(" · pool-5 은(는) 세션 값을 받지 못함", head)
        self.assertNotIn("각각", head)
        out = self.ask("lb-a 의 pool-5 LB 세션테이블")
        self.assertEqual((out["headline"], out["data"]), ("'pool-5' 의 서버(풀 멤버) 세션 값을 받지 못했습니다." + self.UNREAD, []))

    def test_the_vms_that_were_not_read(self):
        """QA of #1250, second round: with the VM list at HTTP 500, names that may be VMs' were "no such VM" and nothing said why."""
        whole = "전체: 서버(풀 멤버) 10개 · 현재 세션 합 355"
        self.fails = {"/fabric/virtual-machines": (500, "General error has occurred.")}
        for q, names in (("web-01 과 app-02 LB 세션테이블", "web-01, app-02"), ("ks-db-vip-01 LB 세션테이블", "ks-db-vip-01"), ("db-07 서버 LB 세션테이블", "db-07")):
            head = self.table(q, whole)
            self.assertTrue(head.endswith(f" · NSX 의 VM 목록을 읽지 못해(HTTP 500) '{names}' (으)로는 좁히지 못함"), head)
        for q in ("LB 세션테이블 보여줘", "vs-1 LB 세션테이블", "srv-11 LB 세션테이블", "10.1.1.1 서버 LB 세션테이블", "vs-3 말고 LB 세션테이블"):
            self.assertNotIn("VM 목록", self.head(q), q)       # no VM is looked for
        self.fails = {}
        self.assertEqual(self.head("ks-db-vip-01 LB 세션테이블"), "'ks-db-vip-01' 라는 풀 멤버나 VM 을 찾지 못했습니다.")

    def test_all_of_a_service_but_one(self):
        for q in ("lb-a 의 vs-3 말고 LB 세션테이블", "lb-a vs-3 말고 LB 세션테이블", "lb-a 에서 vs-3 은 빼고 LB 세션테이블", "lb-a 의 pool-3 말고 LB 세션테이블"):
            head = self.table(q, f"'lb-a' 에서 {'pool-3' if 'pool' in q else 'vs-3'} 제외: 서버(풀 멤버) 4개(전체 10개 중) · 현재 세션 합 66 · 접속")
            self.assertNotIn("없", head.split("접속")[0])
        self.assertEqual(self.head("lb-b 의 vs-5, vs-6 말고 LB 세션테이블"), "'lb-b' 에서 vs-5, vs-6 을(를) 빼면 남는 서버(풀 멤버)가 없습니다.")
        # Not of that service: its own table, as "vs-1 LB 세션테이블, vs-3 말고" is vs-1's.
        self.table("lb-a 의 vs-5 말고 LB 세션테이블", "'lb-a': 서버(풀 멤버) 6개(전체 10개 중) · 현재 세션 합 129")
        # Joined by a word or a comma, both are turned down; so are two of one kind with a blank between (#1195 N-31).
        self.table("lb-a, vs-5 말고 LB 세션테이블", "lb-a, vs-5 제외: 서버(풀 멤버) 2개(전체 10개 중) · 현재 세션 합 123")
        self.table("lb-a 와 vs-5 말고 LB 세션테이블", "lb-a, vs-5 제외: 서버(풀 멤버) 2개(전체 10개 중) · 현재 세션 합 123")
        self.table("vs-3 vs-5 말고 LB 세션테이블", "vs-3, vs-5 제외: 서버(풀 멤버) 6개(전체 10개 중) · 현재 세션 합 189")
        self.table("lb-a 말고 LB 세션테이블", "lb-a 제외: 서버(풀 멤버) 4개(전체 10개 중) · 현재 세션 합 226")
        # After the word it is what is asked for.
        self.table("vs-3 말고 lb-a LB 세션테이블", "'lb-a': 서버(풀 멤버) 6개(전체 10개 중) · 현재 세션 합 129")
        # A server in front of it is no place to take the rest from: it is the one asked for, as it was.
        self.table("srv-11 LB 세션테이블, vs-3 말고", "VM srv-11: 서버(풀 멤버) 1개(전체 10개 중) · 현재 세션 합 11")
        self.table("10.1.1.1 서버 LB 세션테이블 vs-3 말고", "ip 10.1.1.1: 서버(풀 멤버) 1개(전체 10개 중) · 현재 세션 합 11")
        self.table("vs-3 말고 lb-b LB 세션테이블", "'lb-b': 서버(풀 멤버) 4개(전체 10개 중) · 현재 세션 합 226")
        self.table("lb-b 의 vs-3 말고 vs-5 LB 세션테이블", "'lb-b', 'vs-5': 서버(풀 멤버) 2개(전체 10개 중) · 현재 세션 합 103")

    def test_an_address_of_no_member(self):
        out = self.ask("10.10.0.1 말고 LB 세션테이블")       # vs-1's own address: no server was taken out, and "제외: 서버 10개" said one was
        self.assertEqual((out["headline"], out["data"]), ("IP 10.10.0.1 를 멤버로 가진 LB 풀이 없어 뺄 서버가 없습니다.", []))
        head = self.table("10.10.0.1, 10.1.1.1 말고 LB 세션테이블", "10.1.1.1 제외: 서버(풀 멤버) 9개(전체 10개 중) · 현재 세션 합 344")
        self.assertIn(" · 10.10.0.1 은(는) 이 표에 없어 빼지 못함", head)
        self.assertNotIn("빼지 못함", self.head("10.1.1.1 말고 LB 세션테이블"))

    def test_a_read_that_failed_is_said(self):
        self.unread()
        self.assertTrue(self.table("LB 세션테이블 보여줘", "전체: 서버(풀 멤버) 6개 · 현재 세션 합 129").endswith(self.UNREAD.replace(" 통계", " · 통계", 1)))
        for q, said in (("lb-a 말고 LB 세션테이블", "lb-a 을(를) 빼면 남는 서버(풀 멤버)가 없습니다."),
                        ("pool-5 와 pool-6 LB 세션테이블", "'pool-5', 'pool-6' 의 서버(풀 멤버) 세션 값을 받지 못했습니다."),
                        ("lb-b LB 세션테이블", "'lb-b' 의 서버(풀 멤버) 세션 값을 받지 못했습니다."),
                        ("lb-b 의 pool-5 LB 세션테이블", "'lb-b', 'pool-5' 의 서버(풀 멤버) 세션 값을 받지 못했습니다."),
                        ("vs-3 말고 vs-5 LB 세션테이블", "'vs-5' 의 서버(풀 멤버) 세션 값을 받지 못했습니다."),
                        ("vs-5 말고 LB 세션테이블", "vs-5 의 서버(풀 멤버) 세션 값을 받지 못해 뺄 것이 없습니다."),
                        ("lb-b 의 vs-5 말고 LB 세션테이블", "'lb-b' 의 서버(풀 멤버) 세션 값을 받지 못했습니다."),
                        ("ks-db-vip-01 LB 세션테이블", "'ks-db-vip-01' 라는 풀 멤버나 VM 을 찾지 못했습니다.")):
            with self.subTest(sentence=q):
                out = self.ask(q)
                self.assertEqual((out["headline"], out["data"]), (said + self.UNREAD, []))
        # What was read is answered, and what was not is neither a missing name nor taken out.
        head = self.table("vs-3 vs-5 말고 LB 세션테이블", "vs-3 제외: 서버(풀 멤버) 4개(전체 6개 중) · 현재 세션 합 66")
        self.assertIn(" · vs-5 은(는) 이 표에 없어 빼지 못함 · 통계를 읽지 못한 LB 서비스: lb-b(HTTP 500)", head)
        for q in ("vs-3 vs-5 말고 LB 세션테이블", "lb-a 의 vs-5 말고 LB 세션테이블", "vs-1 LB 세션테이블 lb-b 는 빼고"):
            self.assertNotIn("이름 중에 없음", self.head(q), q)

    def test_no_read_failed_and_nothing_is_said_of_it(self):
        for q in ("lb-a 의 pool-5 LB 세션테이블", "10.10.0.1 말고 LB 세션테이블", "lb-b 의 vs-5, vs-6 말고 LB 세션테이블", "ks-db-vip-01 LB 세션테이블"):
            self.assertNotIn("읽지 못", self.head(q), q)

    def test_not_taken_out_after_all(self):
        for q in ("vs-3 은 제외 안 해도 돼 LB 세션테이블", "vs-3 은 안 빼도 돼 LB 세션테이블", "vs-3 제외할 필요 없어 LB 세션테이블", "vs-3 은 제외는 안 해 LB 세션테이블",
                  "vs-3 뺄 필요는 없어 LB 세션테이블"):
            self.table(q, "전체: 서버(풀 멤버) 10개 · 현재 세션 합 355")
        self.assertEqual(_turned_down("vs-3 은 제외 안 해도 돼", ["vs-3"]), ([], True))
        self.assertEqual(_turned_down("vs-3 은 제외해도 돼", ["vs-3"]), (["vs-3"], False))
        self.assertEqual(_turned_down("vs-3 제외, 안 되면 말고", ["vs-3"]), (["vs-3"], False))

    def test_the_managers_own_name_is_not_missing(self):
        own = mock.patch.object(NsxQuery, "_own_names", lambda self: ["ks-mgr9-01.rainbow.lab", "ks-mgr9-01"])
        for q in ("ks-mgr9-01 LB 세션테이블 vs-3", "ks-mgr9-01.rainbow.lab 의 vs-3 LB 세션테이블"):
            self.assertIn("이름 중에 없음", self.head(q), q)       # another manager's, or a name of nothing
            with own:
                head = self.table(q, "'vs-3': 서버(풀 멤버) 2개(전체 10개 중) · 현재 세션 합 63")
                self.assertNotIn("없음", head)
        with own:
            self.table("ks-mgr9-01 LB 세션테이블", "전체: 서버(풀 멤버) 10개")
            self.assertIn("'ks-mgr9-02' 은(는) LB 서비스·가상 서버·풀·멤버 이름 중에 없음", self.head("ks-mgr9-02 LB 세션테이블 vs-3"))
            self.assertEqual(self.head("ks-mgr9-02 LB 세션테이블"), "'ks-mgr9-02' 라는 풀 멤버나 VM 을 찾지 못했습니다.")

    def test_which_names_are_its_own(self):
        import dataclasses
        svc = demo_dryrun.build()
        for host, names in (("ks-mgr9-01.rainbow.lab", ["ks-mgr9-01.rainbow.lab", "ks-mgr9-01"]), ("KS-MGR9-01", ["ks-mgr9-01"]), ("192.168.201.20", []), ("", []), ("nx", [])):
            svc.nsx.config = dataclasses.replace(svc.nsx.config, nsx_host=host)
            self.assertEqual(svc.nsx._own_names(), names, host)


class TestTheManagerNodes(Lab):
    def test_a_controller_record_is_no_second_node(self):
        saved = demo_dryrun.CLUSTER_NODES
        self.addCleanup(setattr, demo_dryrun, "CLUSTER_NODES", saved)
        demo_dryrun.CLUSTER_NODES = [*saved, {"id": "c1", "display_name": "c1", "controller_role": {"type": "ControllerClusterRoleConfig"}}]
        self.assertTrue(self.ask("NSX 노드 OS 버전")["headline"].startswith("NSX 매니저 노드 1대"))
        self.assertNotIn("c1", str(self.ask("NSX NTP 서버 보여줘").get("data")))
        self.assertFalse([u for u in self.asked if "/cluster/c1/" in u])
        demo_dryrun.CLUSTER_NODES = [*saved, {"id": "n2", "display_name": "n2"}]           # neither role said: a node all the same
        self.assertTrue(self.ask("NSX 노드 OS 버전")["headline"].startswith("NSX 매니저 노드 2대"))


if __name__ == "__main__":
    unittest.main()
