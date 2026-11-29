"""Small defects an outside user meets first, the NSX side (#764 rows K-16, K-53, K-57; review R805).

    다음 · 더 · next · more                        -> no_match          (K-53; the gateway sends them here as paging)
    a refused login                                -> the first 200 characters of the response body in the answer (K-57)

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

import demo_dryrun                                        # noqa: E402
from nsx_mcp import kb, shape                             # noqa: E402
from nsx_mcp.api_client import (DETAIL_CHARS, PASSWORD_MIN, ApiClient, failure_text, scrub_text,     # noqa: E402
                                scrub_values)
from nsx_mcp.config import Config                         # noqa: E402
from nsx_mcp.spec_index import ApiIndex                   # noqa: E402
from nsx_mcp.tools import ToolService, slim_result        # noqa: E402


def service():
    config = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=1200, lean_tools=True,
                    read_only=True, spec_source="/nonexistent")
    return ToolService(config, ApiIndex(), demo_dryrun.FakeNsx())


def ask(svc, question):
    return slim_result(dict(asyncio.run(svc.query(request=question))))


class TestABareNextIsPaging(unittest.TestCase):
    """K-53."""

    BARE = ("다음", "더", "next", "more", "Next", "MORE", "다음 보여줘", "더 보여주세요", "다음 10개", "다음 페이지", "더 줘",
            "네 다음", "다음.", "more please",
            # Review R805-6: the ways the bare word is actually typed.
            "다음꺼", "다음 꺼", "다음은?", "다음요", "더요", "다음으로", "다음 거", "다음 것", "다음꺼 보여줘", "더는?")
    OTHER = ("다음으로 큰 MTU 쓰는 세그먼트", "다음꺼 말고 세그먼트 목록", "다음은 세그먼트 목록 보여줘", "다음 거 말고 규칙 목록",
             "다음 홉이 뭐야", "더 큰 MTU 쓰는 세그먼트", "next hop 이 뭐야", "more than 10 rules", "다음 버전 언제 나와",
             "BGP 세션이 더 자주 flap 해", "next-gen firewall", "다음 단계가 뭐야", "규칙이 더 있어?", "nexthop 목록")

    def test_only_as_the_whole_sentence(self):
        for q in self.BARE:
            with self.subTest(q=q):
                self.assertTrue(shape._BARE_NEXT.match(q))
                self.assertTrue(shape.asks_for_rest(q))
                self.assertTrue(kb.asks_for_more(q))
        for q in self.OTHER:
            with self.subTest(q=q):
                self.assertIsNone(shape._BARE_NEXT.match(q))
                self.assertIsNone(kb._BARE_NEXT.match(q))
                self.assertFalse(shape.asks_for_rest(q))

    def test_the_two_copies_are_one_pattern(self):
        self.assertEqual(shape._BARE_NEXT.pattern, kb._BARE_NEXT.pattern)

    def test_a_bare_word_goes_on_with_the_list(self):
        svc = service()
        ask(svc, "세그먼트 목록 보여줘")
        rest = ask(svc, "나머지 보여줘")
        self.assertEqual(rest["used"]["query"], "segments")
        for q in ("다음", "더", "next", "more"):
            with self.subTest(q=q):
                svc = service()
                ask(svc, "세그먼트 목록 보여줘")
                out = ask(svc, q)
                self.assertNotIn("error", out)
                self.assertEqual((out["used"]["query"], out.get("headline")), ("segments", rest.get("headline")))


class TestTheRuleIsNamedForWhatItDecides(unittest.TestCase):
    """K-16."""

    def test_the_issue_number_is_not_the_name(self):
        self.assertFalse(hasattr(kb, "asks_a_document_507"))
        self.assertTrue(kb.asks_gone_raise_or_end_of_support("ESXi 7.0 EoL"))


class TestARefusedLoginSaysTheCodeOnly(unittest.TestCase):
    """K-57: the body of the refusal rode along into every answer that says why the login failed."""

    def test_the_response_body_is_not_in_the_message(self):
        config = Config(nsx_host="nsx.lab", nsx_user="svc-nsx@lab.local", nsx_password="Sup3r!S3cret#9", auth_mode="session")
        client = ApiClient(config)
        body = '{"error_message": "The credentials were incorrect for svc-nsx@lab.local / Sup3r!S3cret#9"}'
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(403, text=body)))
        with self.assertRaises(RuntimeError) as caught:
            asyncio.run(client._login())
        self.assertEqual(str(caught.exception), "login failed for nsx.lab -- HTTP 403")


USER, PASSWORD = "svc-nsx@lab.local", "Sup3r!S3cret#9"
LEAK = f"fault for {USER} ({PASSWORD}) Authorization: Basic YWJjOmRlZg== " + "w" * 600


class TestFailureTextCarriesNoAccount(unittest.TestCase):
    """K-57, review R805-3·4: NSX's own copy of the scrub (no import crosses the packages) and every place it stands."""

    def assertClean(self, text, clipped=True):
        text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
        for secret in (USER, PASSWORD, "YWJjOmRlZg=="):
            self.assertNotIn(secret, text)
        self.assertIn("****", text)
        if clipped:
            self.assertLessEqual(len(text), DETAIL_CHARS + 2)

    def config(self, **kw):
        return Config(nsx_host="nsx", nsx_user=USER, nsx_password=PASSWORD, max_response_chars=1200, lean_tools=True,
                      read_only=True, spec_source="/nonexistent", **kw)

    def test_the_two_products_scrub_alike(self):
        here = os.path.dirname(os.path.abspath(__file__))
        twin = os.path.join(here, "..", "..", "vcenter-mcp", "src", "vcenter_mcp", "vc_client.py")
        if not os.path.exists(twin):
            self.skipTest("the vCenter product is not beside this one")

        def block(path):
            text = open(path, encoding="utf-8").read()
            return text[text.index("# What a failure answer may carry"):text.index("def scrub_values")]
        self.assertEqual(block(os.path.join(here, "..", "src", "nsx_mcp", "api_client.py")), block(twin))

    def test_the_forms_of_an_account(self):
        from urllib.parse import quote, quote_plus
        for said in ("svc-nsx%40lab.local", "SVC-NSX@LAB.LOCAL", "lab.local\\svc-nsx", "LAB\\svc-nsx", "lab.local%5Csvc-nsx",
                     "LAB%5csvc-nsx"):
            with self.subTest(said=said):
                self.assertEqual(scrub_text(f"login of {said} refused", USER, ""), "login of **** refused")
        password = "p@ss w0rd!&x"
        for form in (quote(password, safe=""), quote_plus(password), quote(password, safe="!$&'()*+,;=")):
            with self.subTest(form=form):
                self.assertEqual(scrub_text(f"body was j_password={form}&x=1", "", password), "body was j_password=****&x=1")
        self.assertEqual(PASSWORD_MIN, 8)
        self.assertEqual(scrub_text("refused: Abcd!234 is wrong", "", "Abcd!234"), "refused: **** is wrong")
        self.assertEqual(scrub_text("refused: Abcd!23 is wrong", "", "Abcd!23"), "refused: Abcd!23 is wrong")
        self.assertEqual(scrub_text("Ask the NSX administrator about admin-seg-01", "admin", "1234"),
                         "Ask the NSX administrator about admin-seg-01")
        self.assertEqual(scrub_text("GET https://svc@lab.local:pw@nsx/api failed; Authorization: Bearer a.b.c; "
                                    "vmware-api-session-id: 77aa"),
                         "GET https://****@nsx/api failed; Authorization: Bearer ****; vmware-api-session-id: ****")
        self.assertEqual(failure_text(RuntimeError("no route to nsx")), "RuntimeError: no route to nsx")
        self.assertEqual(scrub_values({"error_message": f"bad {USER}", "n": 1, "l": [PASSWORD]}, USER, PASSWORD),
                         {"error_message": "bad ****", "n": 1, "l": ["****"]})

    def service(self, send):
        svc = ToolService(self.config(), ApiIndex(), demo_dryrun.FakeNsx())
        svc.client.send = send
        return svc

    def test_the_query_path_unreachable_refused_and_a_4xx(self):
        async def unreachable(prepared):
            raise httpx.ConnectError(LEAK)

        async def refused(prepared):
            raise RuntimeError(f"login failed for nsx -- {LEAK}")

        async def forbidden(prepared):
            return 403, {"error_message": LEAK, "error_code": 403}, {}
        for send, error in ((unreachable, "nsx_unreachable"), (refused, "nsx_auth_failed"), (forbidden, "nsx_request_failed")):
            with self.subTest(error=error):
                out = asyncio.run(self.service(send).nsx.get("/policy/api/v1/infra/segments"))
                self.assertEqual(out["error"], error)
                self.assertClean(out["detail"])
                self.assertClean(out, clipped=False)

    def test_the_two_request_failed_answers(self):
        async def broken(prepared):
            raise RuntimeError(LEAK)
        svc = self.service(broken)
        out = asyncio.run(svc.raw_request("GET", "/api/v1/node/version"))
        self.assertEqual(out["error"], "request_failed")
        self.assertTrue(out["detail"].startswith("RuntimeError: fault for **** (****)"))
        self.assertClean(out["detail"])
        # invoke_api's own: asked through an operation of the index.
        from nsx_mcp import tools as tools_module
        source = open(tools_module.__file__, encoding="utf-8").read()
        self.assertEqual(source.count('"detail": failure_text(exc, self.config.nsx_user, self.config.nsx_password)'), 2)
        self.assertNotIn('"detail": f"{type(exc).__name__}: {exc}"', source)

    def test_a_login_that_could_not_connect_and_health(self):
        config = self.config(auth_mode="session")
        client = ApiClient(config)

        def down(request):
            raise httpx.ConnectError(LEAK)
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(down))
        with self.assertRaises(RuntimeError) as caught:
            asyncio.run(client._login())
        self.assertTrue(str(caught.exception).startswith("login failed for nsx -- ConnectError: fault for **** (****)"))
        self.assertClean(str(caught.exception))
        info = asyncio.run(client.health())
        self.assertFalse(info["authenticated"])
        self.assertClean(info["error"])
        # The version read failing after a login that worked.
        basic = ApiClient(self.config())

        async def broken(prepared):
            raise RuntimeError(LEAK)
        basic.send = broken
        info = asyncio.run(basic.health())
        self.assertClean(info["node_version_error"])


if __name__ == "__main__":
    unittest.main()
