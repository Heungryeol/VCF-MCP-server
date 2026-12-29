"""Avi VRF contexts (vrf.py, #1070). The shapes follow the Avi API guide's VrfContext: name, tenant_ref, cloud_ref,
attrs[{key, value}] -- the NSX import writes the VPC's path under the key "tier1path"."""
import asyncio
import unittest

import httpx

from avi_mcp import service as S
import test_check as T
from avi_mcp import vrf as V
from avi_mcp.api_client import AviClient
from avi_mcp.config import Config

P = "/orgs/default/projects/11111111-aaaa/vpcs/default-region"
SUP = "/orgs/default/projects/default/vpcs/sup-vpc"
VRFS = [
    {"name": "global", "tenant_ref": "https://c/api/tenant/admin#admin", "cloud_ref": "https://c/api/cloud/c-1#nsx-cloud"},
    {"name": "org-a-default", "tenant_ref": "https://c/api/tenant/t-1#org-a", "cloud_ref": "https://c/api/cloud/c-1#nsx-cloud"},
    {"name": "orgs:default:projects:default:vpcs:sup-vpc", "tenant_ref": "https://c/api/tenant/admin#admin",
     "cloud_ref": "https://c/api/cloud/c-1#nsx-cloud",
     "attrs": [{"key": "tier1path", "value": SUP}, {"key": "createdby", "value": "DSync"}]},
]
ORG_VPC = {"name": "orgs:default:projects:11111111-aaaa:vpcs:default-region", "tenant_ref": "https://c/api/tenant/t-1#org-a",
           "cloud_ref": "https://c/api/cloud/c-1#nsx-cloud", "attrs": [{"key": "tier1path", "value": P}], "created_by": "admin"}


def controller(seen, rows, star=200, total=None):
    def handle(req):
        seen.append((req.method, req.url.path, req.headers.get("x-avi-tenant")))
        if req.url.path == "/login":
            return httpx.Response(200, json={"version": {"Version": "32.1.3"}}, headers={"set-cookie": "sessionid=a; Path=/"})
        if req.method != "GET":
            return httpx.Response(405)
        if req.url.path != "/api/vrfcontext":
            return httpx.Response(404)
        if req.headers.get("x-avi-tenant") == "*" and star != 200:
            return httpx.Response(star)
        return httpx.Response(200, json={"count": total or len(rows), "results": rows})
    return httpx.MockTransport(handle)


def ask(text, rows=None, name="", cap=None, max_rows=None, **kw):
    seen = []
    cfg = Config(host="ctl", user="u", password="p", **({"max_response_chars": cap} if cap else {}),
                 **({"max_rows": max_rows} if max_rows else {}))
    svc = S.AviService(cfg, AviClient(cfg, transport=controller(seen, VRFS if rows is None else rows, **kw)))
    return asyncio.run(svc.query(text, name=name)), seen, svc


class TestWhichSentencesAreAboutVrf(unittest.TestCase):
    def test_the_spellings_seen(self):
        for text in ("Avi VRF 목록 보여줘", "VrfContext 보여줘", "avi vrf context list", "VRF컨텍스트 상태", "VRF 컨텍스트 뭐 있어?",
                     "VRF가 Avi 에 생겼어?", "VrfContext not found for " + P, "vrf-context 가 안 만들어졌어", "Avi vrf_context 확인",
                     "VRFs in avi", "list vrf contexts", P + "가 없대", "VRF."):
            self.assertTrue(V.asks(text), text)

    def test_a_name_with_the_letters_in_it_is_not_the_word(self):
        for text in ("vrf-blue-vs 상태", "myvrf 풀 멤버", "web-vrf 점검", "Avi 가상 서비스 목록", "Avi 풀 상태", "vrf2 VS 보여줘",
                     "vrf.web 상태", "vrf:blue 상태", "app.vrf 점검"):
            self.assertFalse(V.asks(text), text)

    def test_an_alert_sentence_keeps_its_alerts(self):
        self.assertEqual(S.kind_of("VRF 관련 알림 보여줘"), "alert")
        self.assertFalse(V.takes("VRF 관련 알림 보여줘", "alert"))


class TestAVrfNamedBesideAnotherQuestion(unittest.TestCase):
    """#1071 review P2: the table took sentences that only name a VRF as the scope of something else."""

    def kind(self, text, name=""):
        seen = []
        cfg = Config(host="ctl", user="u", password="p")
        svc = S.AviService(cfg, AviClient(cfg, transport=controller(seen, VRFS)))
        out = asyncio.run(svc.query(text, name=name))
        return out.get("kind") or out.get("error"), [p for _m, p, _t in seen if p != "/login"]

    def test_another_object_keeps_its_answer(self):
        for text in ("VRF 의 가상 서비스 목록", "global VRF 의 VS 다운된 거 있어?", "VRF별 서비스 엔진 상태", "VRF 에 있는 풀 멤버 상태",
                     "VRF 의 VIP 10.0.0.10 접속 안 돼", "VRF 관련 알림 보여줘", "VRF 의 풀을 못 찾아"):
            kind, paths = self.kind(text)
            self.assertNotEqual(kind, "vrf", text)
            self.assertNotIn("/api/vrfcontext", paths, text)

    def test_an_address_given_as_the_name_is_a_check(self):
        self.assertNotEqual(self.kind("VRF 접속 확인", name="10.0.0.10")[0], "vrf")

    def test_out_of_scope_stays_out_of_scope(self):
        for text in ("VRF 설정 방법", "Avi 에서 VRF 설정 변경하려면", "how to configure vrf in avi", "VRF 트래픽 얼마나 돼", "VRF 로그 보여줘",
                     "VRF 인증서 확인", "VRF 헬스 모니터 보여줘", "VRF 어떻게 만들어", "VRF 추가해야 해?", "VRF 삭제해도 돼?",
                     # #1071 review r2 P2-A: a was-made word beside a how-to, a metric or a log request
                     "VRF 생기는 방법", "VRF 만들어지는 방법", "VRF 생성되는 방법 알려줘", "VRF 생긴 이후 트래픽 줄었어",
                     "VRF 생성된 후 로그 보여줘", "VRF 가 없을 때 설정 방법", P + " 설정 방법", "VRF 안 만들어지면 어떻게 해"):
            self.assertEqual(self.kind(text)[0], "out_of_scope", text)

    def test_unless_it_says_one_is_missing_or_orders_one(self):
        for text in ("VrfContext 가 안 만들어졌어", "VRF 만들어줘", "AKO 로그에 VrfContext not found 가 나와",
                     "VRF 만들어졌어?", "VrfContext 생성됐어?", "VRF 가 왜 안 생성됐어", "VrfContext 가 만들어지지 않아",
                     "AKO 로그 보면 VrfContext not found 떠"):
            self.assertEqual(self.kind(text)[0], "vrf", text)

    def test_a_vs_word_always_keeps_the_vs_answer_and_the_table_is_offered(self):
        # Three rounds tried to read which of the two is missing; now it is not guessed (r1 P2-1, r2 P3-B, r3 P2-A).
        cfg = Config(host="ctl.example", user="ro", password="pw")
        for text in ("VrfContext 없어서 VS VIP 가 할당 안 돼", "VRF 컨텍스트가 없어서 가상 서비스에 VIP 안 나와",
                     "VRF 없어서 Avi VS 외부 IP 못 받아", "VRF 확인했는데 VIP 없는 VS 보여줘", "VRF 별로 VIP 없는 가상 서비스",
                     "global VRF 에서 다운 실패한 VS", "VRF 무관하게 VIP 못 받은 VS", "VRF가 없는 VS 목록"):
            svc = S.AviService(cfg, AviClient(cfg, transport=T.controller([])))
            out = asyncio.run(svc.query(text))
            self.assertEqual(out["kind"], "virtualservice", text)
            self.assertEqual(out["next"][0], V.CHIP, text)
            self.assertLessEqual(len(out["next"]), 3, text)

    def test_no_chip_on_the_table_itself_or_on_a_failed_read(self):
        out, _s, _ = ask("VrfContext 가 없어")                                   # the VRF table: no chip back to itself
        self.assertNotIn(V.CHIP, out["next"])
        cfg = Config(host="ctl.example", user="ro", password="pw")
        svc = S.AviService(cfg, AviClient(cfg, transport=T.controller([], missing=("/api/virtualservice-inventory",))))
        out = asyncio.run(svc.query("VRF 없어서 VS 가 안 보여"))
        self.assertIn("error", out)
        self.assertNotIn(V.CHIP, out.get("next") or [])

    def test_a_summary_or_a_check_asked_by_its_own_words_is_kept(self):
        # r4 P3-2: "web-vs" is a name, not a VS word; the check and the summary were lost to the table.
        cfg = Config(host="ctl.example", user="ro", password="pw")
        for text, name, want in (("VRF 없어서 Avi 상태 요약", "", "summary"), ("VRF 없어서 web-vs 점검", "web-vs", "check"),
                                 ("VrfContext not found 라서 web-vs 원인", "web-vs", "check"),
                                 ("VRF 가 빠져서 전체 현황 정리", "", "summary")):
            svc = S.AviService(cfg, AviClient(cfg, transport=T.controller([])))
            out = asyncio.run(svc.query(text, name=name))
            self.assertEqual(out.get("kind"), want, text)
            self.assertEqual(out["next"][0], V.CHIP, text)

    def test_every_reason_clause_that_keeps_the_summary_or_check_carries_the_chip(self):
        # r9 P3-2: "때문에" and "안 생겨서" are reason clauses (_BECAUSE) and no missing words (_MISSING); the summary
        # was kept and the chip was not given, so the VRF was gone from the answer (the base gave the VRF table).
        cfg = Config(host="ctl.example", user="ro", password="pw")
        for text, name, want in (("VRF 때문에 Avi 상태 요약해줘", "", "summary"), ("VrfContext 가 안 생겨서 Avi 요약해줘", "", "summary"),
                                 ("VRF 때문에 web-vs 점검", "web-vs", "check"), ("VrfContext 안 생성돼서 Avi 전체 요약", "", "summary"),
                                 ("VRF 오류 뜨는데 Avi 상태 요약해줘", "", "summary"),
                                 # the neighbours that had it already
                                 ("VRF 없어서 Avi 상태 요약", "", "summary"), ("vrf missing, avi summary", "", "summary")):
            svc = S.AviService(cfg, AviClient(cfg, transport=T.controller([])))
            out = asyncio.run(svc.query(text, name=name))
            self.assertEqual(out.get("kind"), want, text)
            self.assertEqual(out["next"][0], V.CHIP, text)
            self.assertTrue(V.chip_for(text), text)
        # the reason clause is still read after the VRF word only, and NSX's own VRF still has no chip
        for text in ("풀 때문에 VRF 요약", "NSX VRF 때문에 Tier-0 확인", "VRF 확인 후 VS 다운 없는지 봐줘"):
            self.assertFalse(V.chip_for(text), text)

    def test_a_reason_clause_that_is_not_the_vrfs_offers_no_vrf_table(self):
        # #1072 follow-up: the first connective anywhere after the VRF word was the VRF's reason, so a sentence that set the
        # VRF aside got the chip. The answer it gets stays what it was (after_the_reason still finds what is asked);
        # only the chip goes, for a clause that turns away from the VRF or names another reason before "때문에".
        cfg = Config(host="ctl.example", user="ro", password="pw")
        for text, want in (("VRF 말고 다른 이유 때문에 Avi 상태 요약", "summary"), ("VRF 는 정상인데 인증서 때문에 Avi 요약해줘", "out_of_scope"),
                           ("VRF 아닌 다른 원인 때문에 Avi 요약", "summary"), ("VRF 외에 다른 문제 때문에 Avi 상태 요약", "summary"),
                           ("VRF 정상이고 인증서 때문에 Avi 요약해줘", "out_of_scope"), ("VRF 확인했는데 풀 때문에 Avi 요약해줘", "pool"),
                           ("VRF 랑 상관없이 인증서 때문에 Avi 요약", "out_of_scope"), ("VRF 상태 정상 인증서 때문에 Avi 요약", "out_of_scope"),
                           ("VRF 인증서 때문에 Avi 요약해줘", "out_of_scope"), ("인증서 때문에 Avi 요약해줘", "out_of_scope")):
            with self.subTest(text):
                self.assertFalse(V.chip_for(text))
                self.assertFalse(V.the_vrf_is_the_reason(text))
                svc = S.AviService(cfg, AviClient(cfg, transport=T.controller([])))
                out = asyncio.run(svc.query(text))
                self.assertEqual(out.get("kind"), want)
                self.assertNotIn(V.CHIP, out.get("next") or [])
        # The VRF's own reason, its own trouble word before "때문에", other words inside the one clause, and the VRF said
        # again after a turned-aside clause: the chip, as before.
        for text in ("VRF 때문에 Avi 상태 요약해줘", "VrfContext 가 안 생겨서 Avi 요약해줘", "VRF 문제 때문에 Avi 상태 요약해줘",
                     "VRF 오류 때문에 Avi 요약", "VRF 컨텍스트 때문에 Avi 요약", "VRF 가 Avi 에 안 생겨서 Avi 요약해줘",
                     "VRF 오류 뜨는데 Avi 상태 요약해줘", "vrf missing, avi summary", "VrfContext not found 라서 web-vs 원인",
                     "VRF 는 정상인데 VRF 컨텍스트가 없어서 Avi 요약", "VRF 때문에 web-vs 점검"):
            with self.subTest(text):
                self.assertTrue(V.the_vrf_is_the_reason(text))
                self.assertTrue(V.chip_for(text))
                svc = S.AviService(cfg, AviClient(cfg, transport=T.controller([])))
                name = "web-vs" if "web-vs" in text else ""
                self.assertEqual(asyncio.run(svc.query(text, name=name))["next"][0], V.CHIP)
        # #1153 QA P3-6: the VRF's own trouble in any words, and the VRF said again as "그".
        for text in ("VRF 컨텍스트가 없기 때문에 Avi 상태 요약", "VRF 설정 때문에 Avi 상태 요약", "VRF 삭제 때문에 Avi 상태 요약",
                     "VRF 변경 때문에 Avi 상태 요약", "VRF 충돌 때문에 Avi 상태 요약", "VRF 라우팅 때문에 Avi 상태 요약",
                     "VRF 관련 문제 때문에 Avi 상태 요약", "VRF 가 삭제됐기 때문에 Avi 상태 요약", "VRF 들 때문에 Avi 상태 요약",
                     "VRF 가 꼬이고 있기 때문에 Avi 상태 요약", "VRF, 라우팅 때문에 Avi 상태 요약", "VRF 를 바꿨는데 그 때문에 Avi 상태 요약",
                     "VRF 가 SE 에 안 생겨서 Avi 상태 요약", "VRF 'prod' 때문에 Avi 상태 요약"):
            with self.subTest(text):
                self.assertTrue(V.chip_for(text))
        for text in ("VRF 는 봤는데 VS 때문에 Avi 상태 요약", "VRF 쪽 서비스 엔진 때문에 Avi 상태 요약", "VRF 다른 원인 때문에 Avi 상태 요약",
                     "VRF 확인했고 라이선스 때문에 Avi 상태 요약", "VRF 정상, SE 때문에 Avi 상태 요약", "VRF pool 때문에 Avi 상태 요약"):
            with self.subTest(text):
                self.assertFalse(V.chip_for(text))
        # Far from the VRF word, another object is still the reason.
        far = "VRF 상태 확인 결과 정상 판정 받은 인증서 쪽 설정 누락으로 Avi 요약"
        self.assertTrue(V.after_the_reason(far))
        self.assertFalse(V.the_vrf_is_the_reason(far))
        # A missing word keeps the chip as #1071 r3 decided (which of the two is missing is not guessed).
        self.assertTrue(V.chip_for("VRF 말고 인증서가 없어서 Avi 요약해줘"))
        self.assertFalse(V.the_vrf_is_the_reason("VRF 말고 인증서가 없어서 Avi 요약해줘"))

    def test_the_reason_clause(self):
        # r2 P3-d: the words after the connective only, the connective after the VRF word only.
        self.assertEqual(V.after_the_reason("VRF 없어서 web-vs 점검"), " web-vs 점검")
        self.assertEqual(V.after_the_reason("VRF 상태 요약해줘"), "")
        self.assertEqual(V.after_the_reason("풀이 없어서 VRF 요약"), "")            # the reason is not the VRF
        for text in ("VRF 없다는데 Avi 전체 상태 정리", "VRF 빠진 후 web-vs 왜 안돼", "vrf missing, check web-vs", "VRF 없길래 Avi 요약"):
            self.assertTrue(V.after_the_reason(text), text)
        # still about the VRF: no target named after the reason, a name that is not in those words
        for text, name in (("VRF 없는데 왜 그래?", "global"), ("VRF 없어서 요약하면?", ""), ("VRF 없어서 점검", "web-vs"),
                           ("VRF 없어서 VRF 전체 정리해줘", ""), ("VRF 없는데 전체 VRF 요약", ""), ("vrf missing, all vrf summary", ""),
                           ("VRF 없어서 컨트롤러 VRF 정리", "")):
            self.assertEqual(self.kind(text, name)[0], "vrf", text)
        cfg = Config(host="ctl.example", user="ro", password="pw")
        svc = S.AviService(cfg, AviClient(cfg, transport=T.controller([])))
        out = asyncio.run(svc.query("VRF 없길래 Avi 요약"))
        self.assertEqual((out["kind"], out["next"][0]), ("summary", V.CHIP))
        # only a VS question keeps its answer this way: a pool sentence is the pool's by its own word already
        self.assertFalse(S.AviService._asked_after_the_vrf_reason("VRF 상태 요약해줘", ""))

    def test_a_summary_or_check_word_about_the_vrf_itself_is_the_vrf_table(self):
        # #1072 review P2-1: 16 of 21 VRF sentences went to the controller summary or a VS check.
        for text, name in (("VRF 상태 요약해줘", ""), ("Avi VRF 전체 현황", ""), ("VrfContext overview", ""), ("vrf context summary", ""),
                           ("VrfContext 점검해줘", "VrfContext"), ("VRF 컨텍스트 왜 없어?", "global"), ("check vrf context", "global"),
                           ("AKO VrfContext not found 원인", "VrfContext"), ("global VRF 컨텍스트 정리해줘", ""),
                           ("VRF 없어서 서버 상태 봐줘", ""), ("VRF 서버 목록", "")):
            self.assertEqual(self.kind(text, name)[0], "vrf", text)

    def test_no_chip_without_both_words(self):
        cfg = Config(host="ctl.example", user="ro", password="pw")
        for text in ("VRF 의 가상 서비스 목록", "VIP 없는 VS 보여줘", "global VRF 의 VS 중 문제 없는 거",
                     "VRF 확인 후 VS 다운 없는지 봐줘", "VRF 의 VS 다운된 거 없어?", "NSX VRF 게이트웨이 없어"):
            svc = S.AviService(cfg, AviClient(cfg, transport=T.controller([])))
            self.assertNotIn(V.CHIP, asyncio.run(svc.query(text)).get("next") or [], text)

    def test_a_path_segment_is_no_word(self):
        # r2 P3-C: a project or VPC named like a VS or NSX word.
        for path in ("/orgs/default/projects/vs/vpcs/gateway", "/orgs/default/projects/t0/vpcs/pool"):
            self.assertEqual(self.kind("VrfContext not found for " + path)[0], "vrf", path)

    def test_nsx_vrfs_are_not_this_table(self):
        for text in ("NSX VRF 게이트웨이 목록", "Tier-0 VRF BGP 상태", "T0 VRF 라우팅 확인"):
            self.assertFalse(V.takes(text, "virtualservice"), text)
        for text in ("NSX 클라우드의 Avi VRF 목록", "NSX VPC 의 VrfContext 보여줘", "AKO 가 VRF 를 못 찾아"):
            self.assertTrue(V.takes(text, "virtualservice"), text)


class TestTheTable(unittest.TestCase):
    def test_every_tenant_is_read_and_vpc_contexts_come_first(self):
        out, seen, svc = ask("Avi VRF 목록 보여줘", VRFS + [ORG_VPC])
        self.assertIn(("GET", "/api/vrfcontext", "*"), seen)
        self.assertEqual({m for m, p, _t in seen if p != "/login"}, {"GET"})       # read-only
        self.assertIn("Avi VRF 컨텍스트 4개 — VPC 경로(tier1path)가 있는 것 2개 (모든 테넌트)", out["reply"])
        self.assertEqual([r["vpc"] for r in svc.last_rows], [SUP, P, "-", "-"])
        self.assertIn("| orgs:default:projects:11111111-aaaa:vpcs:default-region | org-a | nsx-cloud | " + P + " | admin |", out["reply"])
        self.assertIn("| DSync |", out["reply"])
        self.assertNotIn("참고(", out["reply"])                                      # a plain list carries no guide
        self.assertEqual(out["kind"], "vrf")

    def test_a_role_that_cannot_read_every_tenant_says_so(self):
        out, seen, _ = ask("Avi VRF 목록 보여줘", star=403)
        self.assertEqual([t for _m, p, t in seen if p == "/api/vrfcontext"], ["*", "admin"])
        self.assertIn("테넌트 admin 만 — 이 계정은 다른 테넌트를 읽지 못함", out["reply"])

    def test_a_failed_read_is_said_and_nothing_is_made_up(self):
        out, _seen, _ = ask("Avi VRF 목록 보여줘", star=500)
        self.assertEqual(out["error"], "avi_read")
        self.assertIn("지어내지 않고", out["reply"])

    def test_vpc_only_and_a_name(self):
        out, _s, svc = ask("VPC VRF 만 보여줘", VRFS + [ORG_VPC])
        self.assertEqual(len(svc.last_rows), 2)
        self.assertIn("VPC 경로가 있는 것만", out["reply"])
        out, _s, svc = ask("Avi VRF 보여줘", VRFS + [ORG_VPC], name="org-a")
        self.assertEqual({r["tenant"] for r in svc.last_rows}, {"org-a"})

    def test_none_at_all(self):
        out, _s, _ = ask("Avi VRF 목록", [])
        self.assertIn("Avi VRF 컨텍스트 0개", out["reply"])
        self.assertIn("조건에 맞는 VRF 컨텍스트가 없습니다", out["reply"])


T1 = "/infra/tier-1s/t1-vks-data"
T1_ROW = {"name": "t1-vks-data", "tenant_ref": "https://c/api/tenant/admin#admin", "cloud_ref": "https://c/api/cloud/c-1#nsx-cloud",
          "attrs": [{"key": "tier1path", "value": T1}]}


class TestATier1PathIsNoVpc(unittest.TestCase):
    """A's review of #1071 (P2): 159 has four contexts with tier1path and one of them is a plain Tier-1's."""

    def test_it_is_counted_apart_and_the_column_is_named_for_both(self):
        out, _s, svc = ask("Avi VRF 목록 보여줘", VRFS + [ORG_VPC, T1_ROW])
        self.assertIn("Avi VRF 컨텍스트 5개 — VPC 경로(tier1path)가 있는 것 2개 · Tier-1 등 다른 NSX 경로 1개 (모든 테넌트)", out["reply"])
        self.assertIn("| NSX 경로(tier1path) |", out["reply"])
        self.assertEqual([r["vpc"] for r in svc.last_rows][:3], [SUP, T1, P])       # by tenant, then name -- as before

    def test_vpc_only_leaves_it_out(self):
        _out, _s, svc = ask("VPC VRF 만 보여줘", VRFS + [ORG_VPC, T1_ROW])
        self.assertEqual(sorted(r["vpc"] for r in svc.last_rows), sorted([SUP, P]))

    def test_its_path_asked_gets_a_verdict(self):
        out, _s, _ = ask("VRF " + T1 + " 확인", VRFS + [T1_ROW])
        self.assertIn(f"`{T1}` 의 VrfContext 는 있습니다: t1-vks-data (테넌트 admin).", out["reply"])
        out, _s, _ = ask("VRF " + T1 + " 확인", VRFS)
        self.assertIn(f"`{T1}` 를 tier1path 로 가진 VrfContext 가 Avi 에 없습니다", out["reply"])
        self.assertNotIn("참고(", out["reply"])                     # the guide is a VPC's (QA r4 P3-3)

    def test_the_symptom_words_bring_no_vpc_guide_over_a_tier1_path(self):
        out, _s, _ = ask("VrfContext not found for /infra/tier-1s/zz-none 왜 그래?", VRFS)
        self.assertIn("`/infra/tier-1s/zz-none` 를 tier1path 로 가진 VrfContext 가 Avi 에 없습니다", out["reply"])
        self.assertNotIn("참고(", out["reply"])
        out, _s, _ = ask("VrfContext not found for " + P + " 왜 그래?", VRFS)
        self.assertIn("참고(", out["reply"])
        # "Tier-1 만" is no filter: tried (QA r6) and it took names that end in t1 ("tenant1 만", "vrf-test1 만").
        _out, _s, svc = ask("VRF tenant1 만 보여줘", VRFS + [ORG_VPC, T1_ROW])
        self.assertEqual(len(svc.last_rows), 5)

    def test_tier1_only_is_said_not_to_be_applied(self):
        # Every row came with no word of the condition; a filter is not tried again (see the test above).
        rows = VRFS + [ORG_VPC, T1_ROW]
        for text in ("VRF 목록에서 Tier-1 만 보여줘", "Avi VRF 티어1만", "VRF 컨텍스트 tier1 인 것만 알려줘", "VRF Tier-1 경로만 보여주세요"):
            out, _s, svc = ask(text, rows)
            self.assertEqual(len(svc.last_rows), 5, text)
            self.assertIn(V.T1_NOT_APPLIED, out["reply"], text)
        for text in ("VRF tenant1 만 보여줘", "VRF vrf-test1 만 보여줘", "VRF my-tier1 만 보여줘", "VRF Tier-1 만 있어?",
                     "VRF Tier-1 만 빼고 보여줘", "VRF 목록 보여줘", f"VRF {T1} 만 보여줘"):
            self.assertNotIn("적용하지 않았습니다", ask(text, rows)[0]["reply"], text)
        self.assertNotIn("적용하지 않았습니다", ask("VRF Tier-1 만 보여줘", rows, name="tier-1")[0]["reply"])

    def test_a_projects_tier1_path_is_read_whole(self):
        # QA r4 P2-2: cut to "/infra/tier-1s/t1-a" the context that exists was said absent.
        path = "/orgs/default/projects/proj-a/infra/tier-1s/t1-a"
        row = dict(T1_ROW, name="t1-a", attrs=[{"key": "tier1path", "value": path}])
        for text in (f"VRF {path} 있어?", f"AKO VrfContext not found {path}", f"VRF {path}는 있어?"):
            out, _s, _ = ask(text, VRFS + [row])
            self.assertIn(f"`{path}` 의 VrfContext 는 있습니다: t1-a", out["reply"], text)
            self.assertNotIn("Avi 에 없습니다", out["reply"], text)
        # QA r5 P3-A: a particle glued before the path, NSX's API URL; never the tail of a VPC's path.
        self.assertEqual(V._T1_PATH.findall(f"GET /policy/api/v1{T1}"), [T1])       # the pattern; where a URL sentence goes is not this
        for text in (f"VRF 경로는{T1} 있어?", f"VRF '{T1}' 있어?"):
            out, _s, _ = ask(text, VRFS + [T1_ROW])
            self.assertIn(f"`{T1}` 의 VrfContext 는 있습니다", out["reply"], text)
        out, _s, _ = ask(f"VRF {SUP}{T1} 있어?", VRFS + [T1_ROW])
        self.assertNotIn(f"`{T1}`", out["reply"])


class TestTwoPathsAndALongTable(unittest.TestCase):
    def test_each_path_in_the_sentence_gets_its_own_line(self):
        # P3-1: the second was dropped in silence.
        out, _s, _ = ask(f"VRF {SUP} 와 {P} 있어?")
        self.assertIn(f"`{SUP}` 의 VrfContext 는 있습니다", out["reply"])
        self.assertIn(f"`{P}` 를 tier1path 로 가진 VrfContext 가 Avi 에 없습니다", out["reply"])
        self.assertIn("참고(", out["reply"])                         # one is missing
        out, _s, _ = ask(f"VRF {P} 와 {SUP} 있어?", VRFS + [ORG_VPC])
        self.assertNotIn("참고(", out["reply"])
        self.assertEqual(out["reply"].count("의 VrfContext 는 있습니다"), 2)

    def test_five_paths_the_first_four_written_and_one_twice_is_one_line(self):
        # QA r4 P3-2 and two mutants that lived: order of writing, the "first four" line, a path written twice.
        five = [SUP, P, T1, "/orgs/default/projects/default/vpcs/four", "/orgs/default/projects/default/vpcs/five"]
        out, _s, _ = ask("VRF " + " ".join(five) + " 있어?", VRFS + [T1_ROW])
        self.assertIn("(경로 5개 중 앞의 4개만 판정했습니다.)", out["reply"])
        at = [out["reply"].find(f"`{p}`") for p in five]
        self.assertTrue(0 < at[0] < at[1] < at[2] < at[3], at)
        self.assertEqual(at[4], -1)
        out, _s, _ = ask(f"VRF {SUP} 랑 {SUP}/ 있어?")
        self.assertEqual(out["reply"].count("의 VrfContext 는 있습니다"), 1)

    def test_the_row_asked_about_leads_the_table(self):
        # P3-2: over the row cap the verdict named a context the table did not show.
        many = [{"name": f"a-{i:02d}", "tenant_ref": "https://c/api/tenant/admin#admin", "attrs": [{"key": "tier1path",
                 "value": f"/orgs/default/projects/default/vpcs/v{i:02d}"}]} for i in range(40)]
        out, _s, svc = ask("VRF " + P + " 확인", many + [ORG_VPC])
        self.assertEqual(svc.last_rows[0]["vpc"], P)
        table = out["reply"].split("| 이름 |", 1)[1]
        self.assertIn(P, table)


class TestTheContextThatIsNotThere(unittest.TestCase):
    """The field case: the organisation's VPC has no VrfContext, AKO says "not found"."""

    def test_the_path_from_the_ako_line_is_looked_for(self):
        out, _s, _ = ask("VrfContext not found for " + P + " 왜 그래?")
        self.assertIn(f"`{P}` 를 tier1path 로 가진 VrfContext 가 Avi 에 없습니다 (이 계정이 읽을 수 있는 테넌트 기준).", out["reply"])
        self.assertIn("참고(VCF 9.1.2 구축 사례 기준)", out["reply"])
        self.assertIn("Broadcom 지원(SR)", out["reply"])

    def test_it_is_found_when_it_is_there(self):
        out, _s, _ = ask("VrfContext not found for " + P, VRFS + [ORG_VPC])
        self.assertIn(f"`{P}` 의 VrfContext 는 있습니다: orgs:default:projects:11111111-aaaa:vpcs:default-region (테넌트 org-a).", out["reply"])

    def test_a_particle_or_a_full_stop_glued_to_the_path_is_not_part_of_it(self):
        # #1071 review P1: "…/vpcs/default-region가" was looked for whole and the context that exists was said absent.
        for text in (f"VrfContext not found for {P}가 없어", f"{P}의 VRF 있어?", f"VRF {P}은 있어?", f"VrfContext not found for {P}.",
                     f"VRF {P}/ 확인", f'msg="VrfContext not found for {P}, skipping"'):
            out, _s, _ = ask(text, VRFS + [ORG_VPC])
            self.assertIn(f"`{P}` 의 VrfContext 는 있습니다", out["reply"], text)

    def test_a_trailing_slash_on_the_controller_side(self):
        row = dict(ORG_VPC, attrs=[{"key": "Tier1Path", "value": P + "/"}])
        out, _s, _ = ask("VRF " + P + " 확인", VRFS + [row])
        self.assertIn(f"`{P}` 의 VrfContext 는 있습니다", out["reply"])

    def test_two_for_one_vpc_are_both_named(self):
        out, _s, _ = ask("VRF " + P + " 확인", VRFS + [ORG_VPC, dict(ORG_VPC, name="manual-vrf")])
        self.assertIn("VrfContext 가 2개 있습니다 — 하나여야 합니다", out["reply"])
        self.assertIn("manual-vrf (테넌트 org-a)", out["reply"])

    def test_a_path_alone_brings_the_guide_only_when_absent_and_keeps_the_whole_table(self):
        out, _s, svc = ask("VRF " + P + " 확인")
        self.assertIn("Avi 에 없습니다 (이 계정이 읽을 수 있는 테넌트 기준).", out["reply"])
        self.assertIn("참고(", out["reply"])
        self.assertEqual(len(svc.last_rows), 3)                     # "vpcs" in the path is no "VPC only" filter
        out, _s, _ = ask("VRF " + P + " 확인", VRFS + [ORG_VPC])
        self.assertNotIn("참고(", out["reply"])

    def test_absent_is_not_said_over_a_partial_read(self):
        for kw in ({"total": 900}, {"star": 403}):
            out, _s, _ = ask("VrfContext not found for " + P, **kw)
            self.assertIn("없다고 단정하지 않습니다", out["reply"], kw)
            self.assertNotIn("Avi 에 없습니다", out["reply"], kw)
        out, _s, _ = ask("Avi VRF 목록", total=900)
        self.assertIn("Avi VRF 컨텍스트 900개 — 읽은 3개 중 VPC 경로(tier1path)가 있는 것 1개", out["reply"])

    def test_the_symptom_words_bring_the_guide(self):
        for text in ("VPC 의 VRF 가 Avi 에 안 만들어졌어", "VrfContext 가 없어", "VRF 가 안 생겼어", "vrf context missing",
                     "VRF 빠진 VPC 있어?", "VRF 때문에 VIP 가 5분마다 끊겨", "VRF 문제로 VIP 할당이 안 돼"):
            out, _s, _ = ask(text)
            self.assertIn("참고(VCF 9.1.2 구축 사례 기준)", out["reply"], text)
            self.assertIn("NSX 에 어떤 VPC 가 있는지도 알지 못합니다", out["reply"], text)

    def test_all_well_and_a_tenant_filter_bring_no_guide(self):
        for text in ("VRF 이상 없어?", "VRF 문제 없지?", "VRF 없는 테넌트 알려줘"):
            out, _s, _ = ask(text)
            self.assertNotIn("참고(", out["reply"], text)

    def test_an_order_to_create_one_is_refused_and_the_table_still_shown(self):
        for text in ("Avi VRF 만들어줘", "VrfContext 생성해 주세요", "create vrf context for org-a", "VRF 삭제해줘",
                     "VRF 하나 만들어 줄래?", "VRF 지워줄 수 있어?"):
            out, seen, _ = ask(text)
            self.assertIn(V.READ_ONLY, out["reply"], text)
            self.assertIn("| global |", out["reply"], text)
            self.assertEqual({m for m, p, _t in seen if p != "/login"}, {"GET"}, text)

    def test_asking_whether_it_was_made_is_no_order(self):
        for text in ("VRF 만들어졌어?", "VrfContext 생성됐어?", "VRF 가 왜 안 만들어졌어"):
            out, _s, _ = ask(text)
            self.assertNotIn(V.READ_ONLY, out["reply"], text)


class TestTheCap(unittest.TestCase):
    def test_the_guide_survives_a_long_table(self):
        many = [dict(ORG_VPC, name=f"orgs:default:projects:p{i:04d}:vpcs:v", attrs=[{"key": "tier1path", "value": f"/orgs/default/projects/p{i:04d}/vpcs/v"}])
                for i in range(150)]
        out, _s, svc = ask("VRF 가 없어", many, cap=2400)
        self.assertLessEqual(len(out["reply"]), 2400 - S.ENVELOPE)
        self.assertIn("참고(VCF 9.1.2 구축 사례 기준)", out["reply"])
        self.assertIn(f"…외 {150 - out['shown']}개는 줄였습니다", out["reply"])

    def test_the_row_limit(self):
        out, _s, svc = ask("Avi VRF 목록", [dict(ORG_VPC, name=f"v{i}") for i in range(10)], max_rows=5)
        self.assertEqual((out["shown"], len(svc.last_rows)), (5, 5))
        self.assertIn("…외 5개는 줄였습니다", out["reply"])


if __name__ == "__main__":
    unittest.main()
