"""What the 159 run of #1135 (2026-12-23) found in the NSX lists: a count that was the reading limit, a list that left
the built-in ones out without a word, and a state nobody could read with no reason given."""
import asyncio
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "src"))

import demo_dryrun  # noqa: E402
from nsx_mcp import query as nsx_query  # noqa: E402
from nsx_mcp.routes import refine_services  # noqa: E402
from nsx_mcp.shape import wire_len  # noqa: E402

COUNTS = "보안 그룹 상세와 그 그룹을 사용하는 VM 의 갯수도 알려줘"


class Lab(unittest.TestCase):
    """The demo manager, with the groups, the services and the failures a test needs."""

    def setUp(self):
        self.asked, self.busy, self.most = [], 0, 0
        for what in ("GROUPS", "GROUP_VMS", "SERVICES"):
            self.addCleanup(setattr, demo_dryrun, what, getattr(demo_dryrun, what))
        real = demo_dryrun.FakeNsx.send
        self.addCleanup(setattr, demo_dryrun.FakeNsx, "send", real)
        self.fails = {}
        lab = self

        async def send(fake, prepared, *args, **kwargs):
            lab.asked.append(prepared.url)
            lab.busy += 1
            lab.most = max(lab.most, lab.busy)
            await asyncio.sleep(0)
            try:
                for part, (status, words) in lab.fails.items():
                    if part in prepared.url:
                        return status, {"error_message": words}, {}
                return await real(fake, prepared, *args, **kwargs)
            finally:
                lab.busy -= 1
        demo_dryrun.FakeNsx.send = send

    def groups(self, many):
        demo_dryrun.GROUPS = [{"id": f"id-{i}", "display_name": f"grp-{i:03d}"} for i in range(many)]
        demo_dryrun.GROUP_VMS = {f"id-{i}": [{"display_name": f"vm-{i}"}] for i in range(many)}

    def ask(self, *sentences, cap=2800, **more):
        svc = demo_dryrun.build(cap)

        async def talk():
            out = {}
            for sentence in sentences:
                out = await svc.query(request=sentence, **more)
            return out
        return asyncio.run(talk())

    def member_reads(self):
        return [u for u in self.asked if u.endswith("/members/virtual-machines")]


class TestGroupsAreCountedWhole(Lab):
    def test_all_of_464(self):
        self.groups(464)
        out = self.ask(COUNTS)
        self.assertTrue(out["headline"].startswith("보안 그룹 464개 · 멤버 VM 합계 464대"), out["headline"])
        self.assertNotIn("읽지", out["headline"])
        self.assertEqual(len(self.member_reads()), 464)
        self.assertEqual(self.most, 6)                                   # a few at a time, not 464 at once

    def test_past_the_limit_the_rest_are_said(self):
        many = nsx_query.MAX_COUNTED_GROUPS + 20
        self.groups(many)
        out = self.ask(COUNTS)
        self.assertTrue(out["headline"].startswith(
            f"보안 그룹 {many}개 · 멤버 VM 합계 480대(멤버를 읽은 480개 그룹) · 20개 그룹은 한 번에 읽는 수(480개)를 넘어"),
            out["headline"])
        self.assertEqual(len(self.member_reads()), 480)
        self.assertIn("| grp-499 | 읽지 않음 |", self.ask(COUNTS, *["나머지 보여줘"] * 24, limit=20)["data"]["table"])

    def test_the_named_one_is_among_the_read(self):
        self.groups(nsx_query.MAX_COUNTED_GROUPS + 20)
        out = self.ask("보안 그룹 갯수", name="grp-499")
        self.assertIn("| grp-499 | 1 |", out["data"]["table"])

    def test_the_next_page_goes_on_past_eighty(self):
        self.groups(120)
        out = self.ask(COUNTS, *["나머지 보여줘"] * 5, limit=20)
        self.assertIn("전체 120개 중 101~120번째", out["headline"])
        self.assertIn("| grp-119 | 1 |", out["data"]["table"])

    def test_a_group_whose_members_were_not_read(self):
        self.fails = {"/groups/g-web/members/": (403, "Forbidden for this role")}
        out = self.ask(COUNTS)
        self.assertTrue(out["headline"].startswith(
            "보안 그룹 4개 · 멤버 VM 합계 2대(멤버를 읽은 3개 그룹) · 멤버를 읽지 못한 그룹: g-web(HTTP 403)"), out["headline"])
        self.assertIn("| g-web | 읽지 못함 |", out["data"]["table"])
        self.assertIn("| g-mgmt-ips | 0 |", out["data"]["table"])

    def test_a_vm_in_two_groups(self):
        demo_dryrun.GROUPS = [{"id": f"id-{i}", "display_name": f"grp-{i}"} for i in range(3)]
        demo_dryrun.GROUP_VMS = {f"id-{i}": [{"display_name": "one", "external_id": "1"}] for i in range(3)}
        self.assertTrue(self.ask(COUNTS)["headline"].startswith(
            "보안 그룹 3개 · 멤버 VM 합계 3대(그룹별 합이고 겹치는 VM 을 한 번만 세면 1대)"))

    def test_reads_that_all_fail_stop(self):
        # A sign-in for each of 464 refused reads, with NSX_AUTH_MODE=session (QA of #1189).
        self.groups(464)
        self.fails = {"/members/virtual-machines": (403, "Forbidden")}
        head = self.ask(COUNTS)["headline"]
        self.assertEqual(len(self.member_reads()), 24)
        self.assertTrue(head.startswith("보안 그룹 464개 · 멤버 VM 수를 읽지 못했습니다 · 이어진 24개를 모두 읽지 못해 멈췄고, 나머지 440개 그룹은 멤버를 읽지 않음"), head)
        self.asked.clear()
        self.fails = {f"/groups/id-{i}/members/": (403, "Forbidden") for i in range(23)}          # one of the first 24 is read: go on
        head = self.ask(COUNTS)["headline"]
        self.assertEqual(len(self.member_reads()), 464)
        self.assertTrue(head.startswith("보안 그룹 464개 · 멤버 VM 합계 441대(멤버를 읽은 441개 그룹)"), head)

    def test_no_group_read_is_not_zero(self):
        self.fails = {"/members/virtual-machines": (503, "busy")}
        out = self.ask(COUNTS)
        self.assertTrue(out["headline"].startswith("보안 그룹 4개 · 멤버 VM 수를 읽지 못했습니다"), out["headline"])
        self.assertNotIn("0대", out["headline"])

    def test_as_before(self):
        self.assertEqual(self.ask(COUNTS)["headline"].split(" 표")[0], "보안 그룹 4개 · 멤버 VM 합계 9대")
        demo_dryrun.GROUPS = []
        self.assertNotIn("0대", self.ask(COUNTS).get("headline", ""))


class TestTheBuiltInServices(Lab):
    def test_said_when_left_out(self):
        out = self.ask("서비스 정의 목록 보여줘")
        self.assertTrue(out["headline"].startswith("전체 2개 중 1개가 해당합니다. NSX 기본 제공 1개는 뺐습니다"), out["headline"])
        self.assertIn("전체 서비스 목록", out["headline"])

    def test_the_sentence_it_offers_works(self):
        out = self.ask("전체 서비스 목록")
        self.assertIn("| HTTP |", out["data"]["table"])
        self.assertNotIn("뺐습니다", out["headline"])

    def test_the_named_one_is_shown_built_in_or_not(self):
        for sentence, name in (("서비스 정의 목록", "HTTP"), ("HTTP 서비스 정의 보여줘", "")):
            out = self.ask(sentence, name=name)
            self.assertIn("| HTTP |", out["data"]["table"], sentence)
            self.assertNotIn("erp-8443", out["data"]["table"], sentence)
            self.assertNotIn("뺐습니다", out["headline"], sentence)

    def test_a_name_to_leave_out_is_not_the_one_shown(self):
        # "HTTP 말고 서비스 정의 목록" showed HTTP alone under "전체 N개 중 1개가 해당합니다" (QA of #1189).
        for sentence in ("HTTP 말고 서비스 정의 목록", "HTTP 빼고 서비스 정의 목록", "HTTP 외 서비스 정의 목록", "HTTP를 제외한 서비스 목록", "HTTP 아닌 서비스 정의 목록",
                         "직접 만든 HTTP 서비스 정의", "내가 만든 HTTP 서비스 정의", "사용자 정의 HTTP 서비스 정의", "service definitions except HTTP", "custom HTTP service definition"):
            out = self.ask(sentence)
            self.assertIn("| erp-8443 |", out["data"]["table"], sentence)
            self.assertNotIn("| HTTP |", out["data"]["table"], sentence)
            self.assertIn("기본 제공 1개는 뺐습니다", out["headline"], sentence)
        self.assertNotIn("| HTTP |", str(self.ask("HTTP 말고 서비스 정의 목록", name="HTTP").get("data")))
        rows = [{"name": n, "default": True} for n in ("HTTP", "SSH", "ICMP", "ICMP ALL")] + [{"name": "erp", "default": False}]
        for sentence, names in (("HTTP 서비스 정의 보여줘", ["HTTP"]), ("HTTP와 SSH 서비스 정의", ["HTTP", "SSH"]), ("ICMP ALL 서비스 정의", ["ICMP ALL"]),
                                ("HTTP서비스 정의 보여줘", ["HTTP"]), ("HTTP 서비스 정의 확인해줘", ["HTTP"]), ("HTTP 서비스 정의 조회해줘", ["HTTP"]), ("HTTP 서비스 정의 표로 보여줘", ["HTTP"]),
                                ("HTTP 서비스 정의에 어떤 포트가 있어?", ["HTTP"]), ("HTTP 서비스 정의 포트 몇 번이야?", ["HTTP"]), ("show me the HTTP service definition", ["HTTP"]),
                                ("전체 서비스 목록", ["HTTP", "SSH", "ICMP", "ICMP ALL", "erp"]), ("SSH 말고 HTTP 서비스 정의", ["erp"]), ("HTTP 를 쓰는 규칙의 서비스 정의", ["erp"])):
            self.assertEqual([r["name"] for r in refine_services(rows, sentence)], names, sentence)

    def test_a_longer_name_is_not_the_shorter_one(self):
        demo_dryrun.SERVICES = demo_dryrun.SERVICES + [{"id": "x", "display_name": "HTTP-ALT", "is_default": True}]
        table = self.ask("HTTP-ALT 서비스 정의 보여줘")["data"]["table"]
        self.assertIn("| HTTP-ALT |", table)
        self.assertNotIn("| HTTP |", table)
        rows = [{"name": n, "default": True} for n in ("HTTP", "HTTP-ALT", "ALT")] + [{"name": "erp", "default": False}]
        for sentence, names in (("http-alt 서비스 정의", ["HTTP-ALT"]), ("HTTP 서비스 정의", ["HTTP"]), ("서비스 정의", ["erp"])):
            self.assertEqual([r["name"] for r in refine_services(rows, sentence)], names, sentence)

    def test_only_built_in_ones(self):
        demo_dryrun.SERVICES = demo_dryrun.SERVICES[:1]
        out = self.ask("서비스 정의 목록 보여줘")
        self.assertIn("| HTTP |", out["data"]["table"])
        self.assertNotIn("뺐습니다", out["headline"])


class TestWhyTheStateWasNotRead(Lab):
    WORDS = "The path=[/infra/lb-services/lb-prod] is invalid"

    def test_the_status_and_what_nsx_said(self):
        self.fails = {"/detailed-status": (404, self.WORDS), "/statistics": (404, self.WORDS)}
        for sentence in ("로드밸런서 서비스 상태 알려줘", "LB 풀 멤버 상태"):
            head = self.ask(sentence)["headline"]
            self.assertIn("런타임 상태(detailed-status): 읽지 못함 2 · 상태를 읽지 못한 LB 서비스: lb-prod(HTTP 404)", head)
            self.assertIn("NSX 의 응답: " + self.WORDS, head)
        self.assertIn("LB 서비스 lb-prod 의 통계(statistics)를 읽지 못했습니다(HTTP 404).", self.ask("LB 세션테이블 보여줘")["headline"])

    def test_read_but_not_in_the_answer(self):
        saved = demo_dryrun.LB_SERVICE_STATUS
        self.addCleanup(setattr, demo_dryrun, "LB_SERVICE_STATUS", saved)
        demo_dryrun.LB_SERVICE_STATUS = {"lb-prod": {"results": []}}
        head = self.ask("로드밸런서 상태")["headline"]
        self.assertIn("런타임 상태(detailed-status): 상태 없음 2", head)
        self.assertNotIn("읽지 못", head)

    def test_a_member_is_unread_by_its_own_service(self):
        # One service refused made the members of the one that answered "읽지 못함" too (Codex on #1189).
        for what in ("LB_VSERVERS", "LB_POOLS", "LB_SERVICE_STATUS"):
            self.addCleanup(setattr, demo_dryrun, what, getattr(demo_dryrun, what))
        demo_dryrun.LB_VSERVERS = [{"id": f"vs-{s}", "display_name": f"vs-{s}", "ip_address": "10.0.0.1", "ports": ["80"], "enabled": True,
                                    "pool_path": f"/infra/lb-pools/p-{s}", "lb_service_path": f"/infra/lb-services/lb-{s}"} for s in ("a", "b")]
        demo_dryrun.LB_POOLS = [{"id": f"p-{s}", "display_name": f"pool {s}", "path": f"/infra/lb-pools/p-{s}",
                                 "members": [{"ip_address": f"10.1.{n}.{i}", "port": "80"} for i in range(n)]} for s, n in (("a", 1), ("b", 2), ("idle", 4))]
        demo_dryrun.LB_SERVICE_STATUS = {"lb-a": {"results": []}, "lb-b": {"results": []}}
        self.fails = {"/lb-services/lb-b/": (404, "x")}
        head = self.ask("LB 풀 멤버 상태")["headline"]
        self.assertIn("상태 없음 5, 읽지 못함 2 · 상태를 읽지 못한 LB 서비스: lb-b(HTTP 404)", head)

    def test_a_secret_in_nsxs_words(self):
        said = nsx_query._unread({"a": {"status": 403, "detail": "token=abc123 password: hunter22, JSESSIONID=XYZ9; X-XSRF-TOKEN='q-1' path=/infra"}})
        for secret in ("abc123", "hunter22", "XYZ9", "q-1"):
            self.assertNotIn(secret, said)
        self.assertIn("path=/infra", said)
        plain = "Invalid token: unexpected end of input, no session: retry"                    # a word after a colon is no secret
        self.assertIn(plain, nsx_query._unread({"a": {"status": 400, "detail": plain}}))

    def test_many_are_counted_not_listed(self):
        said = nsx_query._unread({f"lb-{i}": {"status": 404 if i else 500, "detail": "d" * 300} for i in range(100)})
        self.assertTrue(said.startswith("lb-0(HTTP 500), lb-1, lb-2, lb-3, lb-4 외 95개(HTTP 404)"), said)
        self.assertLess(len(said), 340)
        self.assertEqual(nsx_query._unread({"a": {"status": 404, "detail": "why"}}, 1500), "a(HTTP 404)")     # a small cap

    def test_no_answer_at_all(self):
        self.assertEqual(nsx_query._unread({"a": {"error": "nsx_unreachable", "status": 0, "detail": "10.0.0.1"}}), "a(연결 실패)")
        self.assertEqual(nsx_query._unread({"a": {"error": "nsx_auth_failed", "status": 0}}), "a(인증 실패)")
        self.assertEqual(nsx_query._unread({"a": []}), "a(응답 형식이 다름)")

    def test_the_cap_holds(self):
        self.fails = {"/detailed-status": (404, self.WORDS * 9), "/members/": (404, self.WORDS * 9)}
        self.groups(500)
        for cap in (1000, 1500, 2000, 2800):
            self.assertLessEqual(wire_len(self.ask(COUNTS, cap=cap)), cap, cap)
        for cap in (1700, 2000, 2800):                                   # the LB table's note alone is 1,400
            for sentence in ("로드밸런서 상태", "LB 풀 멤버 상태"):
                self.assertLessEqual(wire_len(self.ask(sentence, cap=cap)), cap, (cap, sentence))


if __name__ == "__main__":
    unittest.main()
