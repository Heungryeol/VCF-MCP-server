"""Small defects an outside user meets first (#764 rows K-04, K-13, K-16, K-52, K-53, K-57).

    데이터 센터 목록 보여줘                -> no_match "무엇의 목록인지"            (K-52; "데이터센터 목록" answered)
    다음 · 더 · next · more               -> no_match                             (K-53; the gateway sends them here as paging)
    지원 종료된 ESXi 호스트 있어?           -> "전체 4대 중 0대가 해당합니다" (power)  (K-13)
    a failed REST call / login            -> the exception's text, body and account, in `detail`   (K-57)

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_ga_small_764
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                                  # noqa: E402
from types import SimpleNamespace                                   # noqa: E402
from unittest import mock                                           # noqa: E402

from vcenter_mcp import kb, physical, turn_memory, vim_client, vks_certs       # noqa: E402
from vcenter_mcp.config import Config                               # noqa: E402
from vcenter_mcp.tools import (SUPPORT_END_ASK, SUPPORT_END_UNFILTERED, asks_support_end,     # noqa: E402
                               power_filter, slim_result)
from vcenter_mcp.vsan import vc as vsan_vc                          # noqa: E402
from vcenter_mcp.vsan.precheck import Settings as VsanSettings, VsanPrecheck      # noqa: E402
from vcenter_mcp.vsan.vc import VsanError                           # noqa: E402
from vcenter_mcp.vc_client import (DETAIL_CHARS, LoginFailed, PASSWORD_MIN, VCenterClient, failure_text,    # noqa: E402
                                   scrub_text, scrub_values)

USER, PASSWORD = "svc-mcp@vsphere.local", "Sup3r!S3cret#9"


def ask(svc, question, **kw):
    return asyncio.run(svc.query(request=question, limit=kw.pop("limit", 20), **kw))


class TestDatacenterWrittenApart(unittest.TestCase):
    """K-52."""

    def test_the_spaced_word_is_the_same_list(self):
        joined = ask(demo_dryrun.build(cap=2800), "데이터센터 목록 보여줘")
        # Two or more spaces read like one (review R805-7).
        for q in ("데이터 센터 목록 보여줘", "데이터 센터 목록", "데이터 센터 몇 개야", "데이터  센터 목록 보여줘",
                  "데이터   센터  목록"):
            with self.subTest(q=q):
                out = ask(demo_dryrun.build(cap=2800), q)
                self.assertNotIn("error", out, out.get("suggested_reply"))
                self.assertEqual(out["used"]["op_id"], "get_api_vcenter_datacenter")
        self.assertEqual(slim_result(ask(demo_dryrun.build(cap=2800), "데이터 센터 목록 보여줘"))["data"],
                         slim_result(joined)["data"])


class TestABareNextIsPaging(unittest.TestCase):
    """K-53."""

    BARE = ("다음", "더", "next", "more", "Next", "MORE", "다음 보여줘", "더 보여주세요", "다음 10개", "다음 페이지", "더 줘",
            "네 다음", "다음.", "more please",
            # Review R805-6: the ways the bare word is actually typed.
            "다음꺼", "다음 꺼", "다음은?", "다음요", "더요", "다음으로", "다음 거", "다음 것", "다음꺼 보여줘", "더는?")
    # Each has the word inside a longer sentence: this pattern is not what reads it. (What does read it is unchanged --
    # vCenter's older _PAGING still takes a "다음 …" sentence after a list, as on main; review R805-2.)
    OTHER = ("다음으로 큰 데이터스토어", "다음꺼 말고 호스트 목록", "다음은 호스트 목록 보여줘", "더요금 많이 나오는 VM", "다음 거 말고 VM 목록",
             "다음 주 유지보수 일정 알려줘", "더 큰 데이터스토어 있어?", "next hop 이 뭐야", "more than 10 snapshots",
             "다음 버전 언제 나와", "메모리 더 필요한 VM", "더 느려졌어", "next-gen firewall", "다음 단계가 뭐야",
             "VM 이 더 있어?", "morefs", "nextcloud VM 상태")

    def test_only_as_the_whole_sentence(self):
        for q in self.BARE:
            with self.subTest(q=q):
                self.assertTrue(turn_memory._BARE_NEXT.match(q))
                self.assertTrue(kb._BARE_NEXT.match(q))
                self.assertTrue(turn_memory.asks_for_rest(q))
                self.assertTrue(kb.asks_for_more(q))
        for q in self.OTHER:
            with self.subTest(q=q):
                self.assertIsNone(turn_memory._BARE_NEXT.match(q))
                self.assertIsNone(kb._BARE_NEXT.match(q))

    def test_the_two_copies_are_one_pattern(self):
        self.assertEqual(turn_memory._BARE_NEXT.pattern, kb._BARE_NEXT.pattern)

    def test_a_bare_word_goes_on_with_the_list(self):
        svc = demo_dryrun.build(cap=2800)
        first = slim_result(ask(svc, "VM 목록 보여줘"))
        rest = slim_result(ask(svc, "나머지 보여줘"))
        self.assertNotEqual(rest["data"], first["data"])
        for q in ("다음", "더", "next", "more"):
            with self.subTest(q=q):
                svc = demo_dryrun.build(cap=2800)
                ask(svc, "VM 목록 보여줘")
                out = slim_result(ask(svc, q))
                self.assertNotIn("error", out)
                self.assertEqual(out["data"], rest["data"])

    def test_a_longer_sentence_is_still_its_own_question(self):
        svc = demo_dryrun.build(cap=2800)
        ask(svc, "VM 목록 보여줘")
        rest = slim_result(ask(demo_dryrun.build(cap=2800), "호스트 목록 보여줘"))
        out = slim_result(ask(svc, "다음 호스트 목록 보여줘"))
        self.assertEqual((out.get("used") or {}).get("op_id"), (rest.get("used") or {}).get("op_id"))


class TestEndOfSupportIsNotPower(unittest.TestCase):
    """K-13, and review R805-1: a particle or a short word between "지원" and "종료", and the line the answer says."""

    ROWS = [{"name": "a", "power_state": "POWERED_ON"}, {"name": "b", "power_state": "POWERED_OFF"}]
    SUPPORT = ("지원 종료된 ESXi 호스트 있어?", "지원 종료된 ESXi 호스트", "지원종료된 버전 쓰는 VM", "수명 종료된 호스트",
               "서포트 종료된 ESXi 호스트 목록", "지원이 종료된 호스트 있어?", "지원 기간 종료된 호스트",
               "제품 지원이 종료된 VM 목록", "서포트가 종료된 호스트", "지원은 종료된 버전의 호스트", "지원 기간이 종료된 VM",
               "hosts whose support has ended")

    def test_the_filter_does_not_read_support_ending_as_powered_off(self):
        for q in self.SUPPORT:
            with self.subTest(q=q):
                self.assertTrue(asks_support_end(q))
                self.assertEqual(power_filter(self.ROWS, q), self.ROWS)

    def test_a_power_word_still_filters(self):
        for q in ("종료된 VM 목록", "종료된 VM", "꺼진 VM", "전원 꺼진 VM 목록", "전원 종료된 호스트", "powered-off VM",
                  # The support phrase is set aside and the power word after it still filters.
                  "지원 종료된 버전인데 종료된 VM", "지원이 종료된 버전의 꺼진 VM", "지원 기간 종료된 버전의 전원 꺼진 VM"):
            with self.subTest(q=q):
                self.assertEqual([r["name"] for r in power_filter(self.ROWS, q)], ["b"])
        for q in ("종료된 VM 목록", "전원 종료된 호스트", "꺼진 VM", "VM 목록 보여줘", "기술 지원 요청 방법", "지원되는 ESXi 버전"):
            with self.subTest(q=q):
                self.assertFalse(asks_support_end(q))

    def test_the_host_list_is_not_said_to_have_none(self):
        out = ask(demo_dryrun.build(cap=2800), "지원 종료된 ESXi 호스트 있어?")
        self.assertNotIn("power", str(out.get("filter") or ""))
        self.assertNotIn("0대가 해당", str(out.get("headline") or ""))
        # The powered-off VMs are still what "종료된 VM" asks for.
        off = ask(demo_dryrun.build(cap=2800), "종료된 VM 목록")
        self.assertIn("power:", str(off.get("filter") or ""))

    def test_the_unfiltered_list_says_it_is_not_filtered_by_support(self):
        # The bare "지원 종료된 ESXi 호스트 있어?" / "지원이 종료된 호스트 있어?" are the build table since #830 K-13.
        for q in ("지원 종료된 ESXi 호스트가 있으면 알려줘", "지원이 종료된 호스트 있는지 확인", "지원 기간 종료된 호스트", "제품 지원이 종료된 VM 목록",
                  "지원이 종료된 버전의 꺼진 VM"):
            with self.subTest(q=q):
                out = slim_result(ask(demo_dryrun.build(cap=2800), q))     # the lean reply: the headline is what it carries
                self.assertIn(SUPPORT_END_UNFILTERED, out["headline"])
                self.assertEqual(out["headline"].count(SUPPORT_END_UNFILTERED), 1)
                # No schedule is loaded in this service: the sentence that would answer nothing is not offered.
                self.assertNotIn(SUPPORT_END_ASK, out["headline"])
        # With a power word the rows are the powered-off ones, and the line is still true of them.
        off = ask(demo_dryrun.build(cap=2800), "지원이 종료된 버전의 꺼진 VM")
        self.assertIn("power:", str(off.get("filter") or ""))

    def test_the_line_points_at_the_schedule_only_where_it_answers(self):
        svc = demo_dryrun.build(cap=2800)
        svc.kb = SimpleNamespace(available=lambda: True, vsphere_eos_catalog=lambda request: {"reply": "table"})
        result = {"ok": True, "status": 200, "used": {"op_id": "get_api_vcenter_host"}, "data": [{"name": "esx08"}],
                  "headline": "호스트 1대를 표시합니다."}
        svc._say_support_end_unfiltered(result, "지원이 종료된 호스트 있어?")
        self.assertEqual(result["headline"], f"호스트 1대를 표시합니다. {SUPPORT_END_UNFILTERED} — 버전별 지원 종료일은 "
                                             f"'{SUPPORT_END_ASK}' 로 물어보세요.")
        svc.kb = SimpleNamespace(available=lambda: True, vsphere_eos_catalog=lambda request: None)
        result["headline"] = "호스트 1대를 표시합니다."
        svc._say_support_end_unfiltered(result, "지원이 종료된 호스트 있어?")
        self.assertNotIn(SUPPORT_END_ASK, result["headline"])
        self.assertIn(SUPPORT_END_UNFILTERED, result["headline"])

    def test_no_line_where_the_sentence_or_the_answer_is_another(self):
        svc = demo_dryrun.build(cap=2800)
        for q in ("종료된 VM 목록", "호스트 목록 보여줘", "전원 종료된 호스트"):
            with self.subTest(q=q):
                self.assertNotIn(SUPPORT_END_UNFILTERED, str(slim_result(ask(demo_dryrun.build(cap=2800), q)).get("headline")))
        for result in ({"ok": True, "source": "kb", "used": {"source": "knowledge-base"}, "data": [{"excerpt": "x"}], "headline": "KB 1"},
                       {"error": "not_found", "used": {"op_id": "get_api_vcenter_host"}, "headline": "x"},
                       {"ok": True, "redirect": "other_tool", "used": {"op_id": "x"}, "data": [], "headline": "x"}):
            before = dict(result)
            svc._say_support_end_unfiltered(result, "지원이 종료된 호스트 있어?")
            self.assertEqual(result, before)


class TestCaseDoesNotChangeTheDocumentGate(unittest.TestCase):
    """K-04: already the same answer on main with the bundles loaded (kb-line K70/K7Q hold the article); this holds the gates."""

    def test_the_gone_part_is_read_in_any_case(self):
        for q in ("vCLS VM 이 없어졌어", "vcls vm 이 없어졌어", "VCLS VM 이 없어졌어", "Vcls vm 이 없어졌어"):
            with self.subTest(q=q):
                self.assertTrue(kb.asks_gone_raise_or_end_of_support(q))
                self.assertTrue(kb.wants_kb(q))
                self.assertEqual(kb.tale_part_hint(q), "Missing vCLS VMs in Cluster")


class TestTheRuleIsNamedForWhatItDecides(unittest.TestCase):
    """K-16."""

    def test_the_issue_number_is_not_the_name(self):
        self.assertFalse(hasattr(kb, "asks_a_document_507"))
        self.assertTrue(kb.asks_gone_raise_or_end_of_support("ESXi 7.0 EoL"))
        self.assertFalse(kb.asks_gone_raise_or_end_of_support("eol-test 정보"))


class TestFailureTextCarriesNoAccount(unittest.TestCase):
    """K-57."""

    def cfg(self):
        return Config(vc_host="vc.lab", vc_user=USER, vc_password=PASSWORD, max_response_chars=2800)

    def client(self, handler):
        client = VCenterClient(self.cfg())
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return client

    BODY = json.dumps({"error_type": "UNAUTHENTICATED",
                       "messages": [{"default_message": f"Authentication failed for {USER} with {PASSWORD}"}]})

    def test_a_refused_login_says_host_path_and_code_only(self):
        client = self.client(lambda request: httpx.Response(401, text=self.BODY))
        with self.assertRaises(LoginFailed) as caught:
            asyncio.run(client.token())
        text = str(caught.exception)
        self.assertEqual(text, "vCenter login failed for vc.lab -- /rest/com/vmware/cis/session: HTTP 401")
        self.assertEqual((caught.exception.status, caught.exception.host), (401, "vc.lab"))

    def test_health_says_no_more(self):
        info = asyncio.run(self.client(lambda request: httpx.Response(401, text=self.BODY)).health())
        self.assertFalse(info["authenticated"])
        for secret in (USER, PASSWORD, "UNAUTHENTICATED"):
            self.assertNotIn(secret, json.dumps(info, ensure_ascii=False))
        self.assertIn("HTTP 401", info["error"])

    def test_the_account_and_the_urls_userinfo_are_taken_out_and_the_text_is_clipped(self):
        from urllib.parse import quote
        said = (f"ConnectError: all attempts failed for https://{quote(USER, safe='')}:{quote(PASSWORD, safe='')}@vc.lab/api "
                f"(user {USER}, password {PASSWORD}) " + "x" * 2000)
        out = scrub_text(said, USER, PASSWORD)
        for secret in (USER, PASSWORD, quote(PASSWORD, safe=""), quote(USER, safe="")):
            self.assertNotIn(secret, out)
        self.assertIn("https://****@vc.lab/api", out)
        self.assertLessEqual(len(out), DETAIL_CHARS + 2)
        # A URL's userinfo goes whatever the account is; a short password and a bare user name are ordinary words.
        self.assertEqual(scrub_text("GET https://root:pw@esx01/sdk failed"), "GET https://****@esx01/sdk failed")
        self.assertEqual(scrub_text("Ask the vCenter administrator about build 1234", "admin", "1234"),
                         "Ask the vCenter administrator about build 1234")
        self.assertEqual(scrub_text("xsvc-mcp@vsphere.local-2 is another name", USER, PASSWORD),
                         "xsvc-mcp@vsphere.local-2 is another name")
        self.assertEqual(failure_text(RuntimeError("no route to vc.lab")), "RuntimeError: no route to vc.lab")

    def test_a_failed_rest_call_answers_without_the_account(self):
        svc = demo_dryrun.build(cap=2800)
        svc.config.vc_user, svc.config.vc_password = USER, PASSWORD

        async def send(prepared):
            raise RuntimeError(f"vCenter login failed for vc -- /api/session: HTTP 401 {self.BODY} " + "y" * 900)
        svc.client.send = send
        out = ask(svc, "데이터센터 목록 보여줘")
        self.assertEqual(out.get("error"), "request_failed")
        self.assertTrue(out["detail"].startswith("RuntimeError: vCenter login failed for vc -- /api/session: HTTP 401"))
        text = json.dumps(out, ensure_ascii=False)
        for secret in (USER, PASSWORD):
            self.assertNotIn(secret, text)
        self.assertLessEqual(len(out["detail"]), DETAIL_CHARS + 2)

    def test_the_vks_certificate_answer_and_the_supervisor_count(self):
        class Client:
            config = self.cfg()

            async def send(self, prepared):
                raise RuntimeError(f"vCenter login failed for vc.lab -- /api/session: HTTP 401 {TestFailureTextCarriesNoAccount.BODY}"
                                   + " z" * 600)
        reader = vks_certs.VksCertificates(vks_certs.Settings(base_url="https://vc.lab", user="sup-admin@vsphere.local",
                                                              password="An0ther!Secret"), Client())
        for out in (asyncio.run(reader.answer("VKS 인증서 만료일 조회해줘")), asyncio.run(reader.supervisors())):
            self.assertEqual(out["error"], "query_failed")
            for secret in (USER, PASSWORD):
                self.assertNotIn(secret, json.dumps(out, ensure_ascii=False))
            self.assertIn("HTTP 401", out["detail"])
            self.assertLessEqual(len(out["detail"]), DETAIL_CHARS + 2)

    # ------------------------------------------------------------------ review R805-3: the forms of an account
    def test_the_user_name_in_every_spelling(self):
        user = "administrator@vsphere.local"
        for said in ("administrator%40vsphere.local", "ADMINISTRATOR@VSPHERE.LOCAL", "Administrator%40VSphere.Local",
                     "vsphere.local\\administrator", "VSPHERE\\administrator", "vsphere.local%5Cadministrator",
                     "VSPHERE%5cAdministrator", "VSPHERE\\\\administrator"):
            with self.subTest(said=said):
                self.assertEqual(scrub_text(f"login of {said} refused", user, ""), "login of **** refused")
        # Configured the other way round, the pair is still one account.
        for said in ("VSPHERE\\svc-backup", "svc-backup@vsphere", "vsphere%5Csvc-backup", "SVC-BACKUP@VSPHERE"):
            with self.subTest(said=said):
                self.assertEqual(scrub_text(f"user {said}.", "VSPHERE\\svc-backup", ""), "user ****.")
        # A bare name is an ordinary word, and so is a longer name that only starts like the account.
        self.assertEqual(scrub_text("Ask the administrator", "administrator", ""), "Ask the administrator")
        self.assertEqual(scrub_text("xadministrator@vsphere.local-2", user, ""), "xadministrator@vsphere.local-2")

    def test_header_values_are_masked_whoever_they_belong_to(self):
        for said, wanted in (
                ("Authorization: Basic YWRtaW46cGFzc3dvcmQ=", "Authorization: Basic ****"),
                ("authorization: bearer eyJhbGciOi.J9.sig-x_y", "authorization: bearer ****"),
                ("{'Authorization': 'Basic YWJjOmRlZg=='}", "{'Authorization': 'Basic ****'}"),
                ('"Authorization": "Bearer abc.def.ghi"', '"Authorization": "Bearer ****"'),
                ("vmware-api-session-id: 0123abcd-ef45", "vmware-api-session-id: ****"),
                ("{'vmware-api-session-id': '9f8e7d6c'}", "{'vmware-api-session-id': '****'}"),
                ("VMware-API-Session-ID=abc123; path=/", "VMware-API-Session-ID=****; path=/")):
            with self.subTest(said=said):
                self.assertEqual(scrub_text(f"headers {said} sent"), f"headers {wanted} sent")
        self.assertEqual(scrub_text("Basic authentication is not allowed"), "Basic authentication is not allowed")

    # ------------------------------------------------------------------ review R805-4: what each rule is there for
    def test_the_encoded_password_outside_a_url_is_hidden(self):
        from urllib.parse import quote, quote_plus
        password = "p@ss w0rd!&x"
        forms = {quote(password, safe=""), quote_plus(password), quote(password, safe="!$&'()*+,;=")}
        self.assertEqual(len(forms), 3)                 # three different spellings, each needing its own rule
        for form in forms:
            with self.subTest(form=form):
                self.assertEqual(scrub_text(f"body was j_password={form}&x=1", "", password), "body was j_password=****&x=1")

    def test_a_password_of_exactly_eight_characters_is_hidden_and_a_shorter_one_is_not(self):
        self.assertEqual(PASSWORD_MIN, 8)
        self.assertEqual(scrub_text("refused: Abcd!234 is wrong", "", "Abcd!234"), "refused: **** is wrong")
        # The stated limit: seven characters stay, because a short password is also an ordinary word or number.
        self.assertEqual(scrub_text("refused: Abcd!23 is wrong", "", "Abcd!23"), "refused: Abcd!23 is wrong")

    def test_the_supervisor_account_is_scrubbed_from_a_vcenter_failure_too(self):
        sup_user, sup_password = "sup-admin@vsphere.local", "An0ther!Secret"

        class Client:
            config = self.cfg()

            async def send(self, prepared):
                raise RuntimeError(f"proxy said: {sup_user} / {sup_password} and {USER} / {PASSWORD}")
        reader = vks_certs.VksCertificates(vks_certs.Settings(base_url="https://vc.lab", user=sup_user,
                                                              password=sup_password), Client())
        for out in (asyncio.run(reader.answer("VKS 인증서 만료일 조회해줘")), asyncio.run(reader.supervisors())):
            self.assertEqual(out["detail"], "RuntimeError: proxy said: **** / **** and **** / ****")

    def test_a_failed_version_read_in_health_is_scrubbed(self):
        client = self.client(lambda request: httpx.Response(200, json={"value": "token-0123456789"}))

        async def send(prepared):
            raise RuntimeError(f"GET https://{USER}:{PASSWORD}@vc.lab/api/appliance/system/version failed for {USER}")
        client.send = send
        info = asyncio.run(client.health())
        self.assertTrue(info["authenticated"])
        self.assertEqual(info["appliance_version_error"],
                         "GET https://****@vc.lab/api/appliance/system/version failed for ****")

    def test_a_failed_raw_request_answers_without_the_account(self):
        svc = demo_dryrun.build(cap=2800)
        svc.config.vc_user, svc.config.vc_password = USER, PASSWORD

        async def send(prepared):
            raise RuntimeError(f"refused {USER} with {PASSWORD} " + "y" * 900)
        svc.client.send = send
        out = asyncio.run(svc.raw_request("GET", "/api/vcenter/datacenter"))
        self.assertEqual(out["error"], "request_failed")
        self.assertTrue(out["detail"].startswith("RuntimeError: refused **** with **** yyy"))
        self.assertLessEqual(len(out["detail"]), DETAIL_CHARS + 2)

    # ------------------------------------------------------------------ review R805-3: the other places a backend text goes out
    LEAK = f"fault for {USER} ({PASSWORD}) Authorization: Basic YWJjOmRlZg== " + "w" * 600

    def assertClean(self, text, clipped=True):
        text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
        for secret in (USER, PASSWORD, "YWJjOmRlZg=="):
            self.assertNotIn(secret, text)
        self.assertIn("****", text)
        if clipped:
            self.assertLessEqual(len(text), DETAIL_CHARS + 2)

    def test_a_non_2xx_body_keeps_its_structure_and_loses_the_account(self):
        body = {"error_type": "UNAUTHENTICATED", "status": 401,
                "messages": [{"id": "x.y", "default_message": f"Authentication failed for {USER} with {PASSWORD}", "args": [USER]}]}
        self.assertEqual(scrub_values(body, USER, PASSWORD),
                         {"error_type": "UNAUTHENTICATED", "status": 401,
                          "messages": [{"id": "x.y", "default_message": "Authentication failed for **** with ****", "args": ["****"]}]})
        # Not clipped: the response cap sizes a body, and a cut JSON string is not the structure any more.
        self.assertEqual(len(scrub_values({"m": "z" * 900}, USER, PASSWORD)["m"]), 900)
        for path in ("query", "raw"):
            with self.subTest(path=path):
                svc = demo_dryrun.build(cap=2800)
                svc.config.vc_user, svc.config.vc_password = USER, PASSWORD

                async def send(prepared):
                    return 401, dict(body), {}
                svc.client.send = send
                out = (ask(svc, "데이터센터 목록 보여줘") if path == "query"
                       else asyncio.run(svc.raw_request("GET", "/api/vcenter/datacenter")))
                self.assertEqual((out["status"], out["ok"]), (401, False))
                self.assertClean(out, clipped=False)
                self.assertIn("UNAUTHENTICATED", json.dumps(out))
        # A 200 is not touched: a VM may be named like anything.
        svc = demo_dryrun.build(cap=2800)
        svc.config.vc_user, svc.config.vc_password = USER, PASSWORD

        async def fine(prepared):
            return 200, [{"datacenter": "dc-1", "name": USER}], {}
        svc.client.send = fine
        self.assertIn(USER, json.dumps(ask(svc, "데이터센터 목록 보여줘"), ensure_ascii=False))

    def vim(self):
        demo_dryrun.build(cap=2800)                     # sets the vim names the collectors read
        client = vim_client.VimClient.__new__(vim_client.VimClient)
        client.config = self.cfg()
        return client

    def test_a_host_certificate_row_that_failed(self):
        leak = self.LEAK

        class Host:
            name = "esx08"

            @property
            def configManager(self):
                raise RuntimeError(leak)
        view = SimpleNamespace(view=[Host()], Destroy=lambda: None)
        content = SimpleNamespace(rootFolder=None, viewManager=SimpleNamespace(CreateContainerView=lambda *a: view))
        rows = self.vim()._host_certs_blocking(SimpleNamespace(RetrieveContent=lambda: content))
        self.assertEqual(rows[0]["host"], "esx08")
        self.assertTrue(rows[0]["error"].startswith("fault for **** (****) Authorization: Basic ****"))
        self.assertClean(rows[0]["error"])

    def test_a_storage_path_row_that_failed(self):
        client = self.vim()
        client._collect_blocking = lambda si, kind, props: [
            {"name": "esx08", "runtime.connectionState": "connected", "config.storageDevice.scsiLun": [],
             "config.storageDevice.multipathInfo": object()}]

        def broken(*args, **kwargs):
            raise RuntimeError(self.LEAK)
        with mock.patch.object(vim_client, "storage_path_raw", broken):
            rows = client._storage_paths_blocking(None)
        self.assertEqual(rows[0]["host"], "esx08")
        self.assertClean(rows[0]["error"])

    def test_a_neighbour_query_that_failed(self):
        client = self.vim()
        fault = RuntimeError("x")
        fault.msg = self.LEAK

        def hint(device=None):
            raise fault
        host = {"name": "esx08", "_moid": "host-1", "runtime.connectionState": "connected",
                "config.network.pnic": [SimpleNamespace(device="vmnic0")],
                "configManager.networkSystem": SimpleNamespace(QueryNetworkHint=hint)}
        kinds = SimpleNamespace(DistributedVirtualSwitch="dvs", ClusterComputeResource="cluster", HostSystem="host")
        client._collect_blocking = lambda si, kind, props: [host] if kind == "host" else []
        rows = physical.collect_blocking(client, None, kinds)
        self.assertEqual((rows[0]["host"], len(rows)), ("esx08", 1))
        self.assertTrue(rows[0]["hint_error"].startswith("RuntimeError: fault for **** (****)"))
        self.assertClean(rows[0]["hint_error"])

    def test_a_vsan_precheck_that_failed(self):
        settings = VsanSettings(vc_host="vc.lab", vc_user=USER, vc_password=PASSWORD)
        for raised, starts in ((VsanError(self.LEAK), "fault for ****"), (RuntimeError(self.LEAK), "RuntimeError: fault for ****")):
            with self.subTest(kind=type(raised).__name__):
                class Vc:
                    async def precheck(self, name, mode, raised=raised):
                        raise raised
                out = asyncio.run(VsanPrecheck(settings, Vc()).precheck("esx08 유지보수 모드로 넣으면 데이터 이동량은?", "esx08"))
                self.assertEqual(out["error"], "query_failed")
                self.assertTrue(out["detail"].startswith(starts))
                self.assertClean(out["detail"])
                self.assertClean(out, clipped=False)        # the suggested_reply f-string too
                self.assertIn("vSAN 사전 점검 실패(pre-check failed)", out["suggested_reply"])

    def test_a_vsan_task_error(self):
        task = SimpleNamespace(info=SimpleNamespace(state="error", error=SimpleNamespace(msg=self.LEAK)), _moId="task-1")
        utils = SimpleNamespace(ConvertVsanTaskToVcTask=lambda t, stub: task)
        reader = vsan_vc.VsanVc(VsanSettings(vc_host="vc.lab", vc_user=USER, vc_password=PASSWORD))
        with mock.patch.object(vsan_vc, "vsanapiutils", utils):
            got = reader._run_and_wait(SimpleNamespace(_stub=None), SimpleNamespace(PerformResourceCheck=lambda s, c: None),
                                       None, None, 5)
        self.assertEqual(got["state"], "failed")
        self.assertClean(got["error"])

    def test_the_sdk_failures_of_the_query_path(self):
        svc = demo_dryrun.build(cap=2800)
        svc.config.vc_user, svc.config.vc_password = USER, PASSWORD

        async def broken(*args, **kwargs):
            raise RuntimeError(self.LEAK)
        for name in [n for n in dir(svc.vim) if not n.startswith("_") and callable(getattr(svc.vim, n))]:
            setattr(svc.vim, name, broken)
        seen = 0
        for q in ("VM 업타임 보여줘", "ESXi 호스트 빌드 번호 보여줘", "esx08 정보"):
            out = ask(svc, q)
            text = json.dumps(out, ensure_ascii=False)
            for secret in (USER, PASSWORD, "YWJjOmRlZg=="):
                self.assertNotIn(secret, text, q)
            if out.get("error") in ("vim_request_failed", "vim_unavailable"):
                seen += 1
                self.assertLessEqual(len(out["detail"]), DETAIL_CHARS + 2)
        self.assertGreater(seen, 0)



class TestSupportEndStartsAWord(unittest.TestCase):
    """Review R805b-1: read on the spaces-removed sentence, "미지원 종료된 VM" and "고객지원 종료된 VM" held "지원종료" and
    lost the power filter main applied (63 powered-off VMs became the unfiltered list)."""

    ROWS = [{"name": "a", "power_state": "POWERED_OFF"}, {"name": "b", "power_state": "POWERED_ON"}]

    def test_a_word_that_only_ends_in_the_support_word_keeps_the_power_filter(self):
        from vcenter_mcp import tools
        for q in ("미지원 종료된 VM", "고객지원 종료된 VM", "지원팀이 종료한 VM 말고 종료된 VM", "종료된 VM",
                  "지원이 종료된 버전의 꺼진 VM", "지원 종료된 버전인데 종료된 VM"):
            with self.subTest(q=q):
                self.assertEqual([r["name"] for r in tools.power_filter(list(self.ROWS), q)], ["a"])

    def test_the_end_of_support_is_still_not_a_power_word(self):
        from vcenter_mcp import tools
        for q in ("지원 종료된 ESXi 호스트 있어?", "지원이 종료된 호스트 있어?", "지원 기간 종료된 호스트", "제품 지원이 종료된 VM 목록",
                  "서포트가 종료된 호스트", "hosts whose support has ended", "지원종료된 호스트"):
            with self.subTest(q=q):
                self.assertEqual(len(tools.power_filter(list(self.ROWS), q)), 2)
                self.assertTrue(tools.asks_support_end(q))

if __name__ == "__main__":
    unittest.main()
