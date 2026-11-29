"""Defects the independent reviews of the first GA batch found, the NSX side (#765 N-28; #764 K-64, K-66).

    a 4xx body {"error_message": "… svc-nsx@lab.local …"}        -> passed on as `data` with the account in it      (N-28)
    {"url":"https://nsx.lab","mail":"a@b.com"}                    -> https://****@b.com in a failure's detail        (K-64)
    Edge 노드 재배포 failure domain 설정                           -> read as "the redeploy failed"                    (K-66)

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_ga2_765
"""
from __future__ import annotations

import asyncio
import html
import json
import os
import sys
import unittest

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp import kb                                    # noqa: E402
from nsx_mcp.api_client import DETAIL_CHARS, ApiClient, scrub_text, scrub_values     # noqa: E402
from nsx_mcp.config import Config                         # noqa: E402
from nsx_mcp.spec_index import ApiIndex                   # noqa: E402
from nsx_mcp.tools import ToolService                     # noqa: E402

# Made-up credentials: nothing here is an account of any environment.
USER, PASSWORD = "svc-nsx@lab.local", "Sup3r!S3cret#9"
LEAK = f"fault for {USER} ({PASSWORD}) Authorization: Basic YWJjOmRlZg== " + "w" * 600


def config(**kw):
    return Config(nsx_host="nsx", nsx_user=USER, nsx_password=PASSWORD, max_response_chars=4000, lean_tools=True,
                  read_only=True, spec_source="/nonexistent", **kw)


class TestANon2xxBodyIsScrubbed(unittest.TestCase):
    """N-28."""

    BODY = {"error_code": 403, "error_message": f"user {USER} with {PASSWORD} is not allowed",
            "related_errors": [{"error_message": f"GET https://{USER}:{PASSWORD}@nsx/api/v1/node refused"}],
            "module_name": "node-services"}

    def service(self, status, body):
        svc = ToolService(config(), ApiIndex(), demo_dryrun.FakeNsx())

        async def send(prepared):
            return status, json.loads(json.dumps(body)), {}
        svc.client.send = send
        return svc

    def assertClean(self, out):
        text = json.dumps(out, ensure_ascii=False)
        for secret in (USER, PASSWORD):
            self.assertNotIn(secret, text)

    def test_a_raw_request_that_was_refused(self):
        out = asyncio.run(self.service(403, self.BODY).raw_request("GET", "/api/v1/node/version"))
        self.assertEqual((out["status"], out["ok"]), (403, False))
        self.assertClean(out)
        # Strings only, the structure kept.
        self.assertEqual(out["data"], {"error_code": 403, "error_message": "user **** with **** is not allowed",
                                       "related_errors": [{"error_message": "GET https://****@nsx/api/v1/node refused"}],
                                       "module_name": "node-services"})

    def test_an_answer_that_succeeded_is_not_touched(self):
        body = {"node_version": "9.1.0", "note": f"https://nsx.lab mail a@b.com {USER}"}
        out = asyncio.run(self.service(200, body).raw_request("GET", "/api/v1/node/version"))
        self.assertEqual(out["data"], body)

    def test_both_places_that_pass_a_body_on(self):
        # invoke_api's own, which needs an operation of the index: held by the source, as #805's test of its `detail` is.
        from nsx_mcp import tools as tools_module
        source = open(tools_module.__file__, encoding="utf-8").read()
        self.assertEqual(source.count("payload = redact(payload)\n        if status >= 400:\n"), 2)
        self.assertEqual(source.count("payload = scrub_values(payload, self.config.nsx_user, self.config.nsx_password)"), 2)


class TestTheScrubKeepsWhatIsNotAnAccount(unittest.TestCase):
    """K-64 (a) and (c): NSX's copy (test_ga_small_764 holds the two copies to one text)."""

    def test_a_urls_userinfo_ends_where_userinfo_ends(self):
        for text in ('{"url":"https://nsx.lab","mail":"a@b.com"}', "https://nsx.lab:443;Contact=admin@corp.com",
                     "https://nsx.lab?next=x&mail=ops@corp.com failed", "see https://nsx.lab, then mail ops@corp.com"):
            with self.subTest(text=text):
                self.assertEqual(scrub_text(text), text)
        self.assertEqual(scrub_text("GET https://svc@lab.local:pw@nsx/api failed"), "GET https://****@nsx/api failed")
        self.assertEqual(scrub_text('{"url":"https://admin:pw@nsx.lab","mail":"a@b.com"}'),
                         '{"url":"https://****@nsx.lab","mail":"a@b.com"}')

    def test_an_unencoded_password_with_a_delimiter_is_still_a_userinfo(self):
        # Review R810-4: bounding the userinfo left "https://root:p#ssw0rd99@esx01/sdk" whole; main masked it.
        for mark in "#?&,;'":
            with self.subTest(mark=mark):
                self.assertEqual(scrub_text(f"https://root:pa{mark}ss0rd99@esx01/sdk"), "https://****@esx01/sdk")
        self.assertEqual(scrub_text("proxy https://bob:Hunter2pass@proxy.corp:3128 refused"), "proxy https://****@proxy.corp:3128 refused")
        self.assertEqual(scrub_text("'https://root:p#w@vc.lab','mail':'a@b.com'"), "'https://****@vc.lab','mail':'a@b.com'")
        # ...and what the bound was for stays: a port is not a password, a host is not a user.
        for text in ("https://vc:443;Contact=admin@corp.com", "'https://vc:443','mail':'a@b.com'", "https://vc.lab:8443?mail=a@b.com",
                     '{"url":"https://vc","mail":"a@b.com"}', "{https://nsx01}{me@x.y}", "https://vc.lab' (owner 'ops@corp.com')",
                     "https://[fd00::1]:443 admin@corp.com", "ldaps://dc01.corp.local:636 bind failed for cn=svc,dc=corp"):
            with self.subTest(text=text):
                self.assertEqual(scrub_text(text), text)
        # The stated limit: a password with both "@" and a delimiter is masked up to that "@".
        self.assertEqual(scrub_text("https://root:p@ss#w@esx01/sdk"), "https://****@ss#w@esx01/sdk")

    def test_the_password_in_the_forms_a_body_writes_it_in(self):
        password = 'Sup3r"S3cret\\<&>\'9'
        for form in (json.dumps(password)[1:-1], html.escape(password), html.escape(password, quote=False),
                     html.escape(password).replace("&#x27;", "&#39;"), password.lower(), password.upper()):
            with self.subTest(form=form):
                self.assertEqual(scrub_text(f"refused: {form} is wrong", "", password), "refused: **** is wrong")
        self.assertEqual(scrub_values({"m": [PASSWORD.lower()]}, "", PASSWORD), {"m": ["****"]})
        # The stated limits: letters only is matched as written; under 8 characters and a bare user name are not hidden.
        self.assertEqual(scrub_text("the administrator said Administrator is wrong", "", "Administrator"),
                         "the administrator said **** is wrong")
        self.assertEqual(scrub_text("refused: Abcd!23 is wrong for admin", "admin", "Abcd!23"),
                         "refused: Abcd!23 is wrong for admin")

    def test_health_when_the_login_raised_with_the_account_in_its_text(self):
        # K-64 (b): #805's test reached health() through _login, which had scrubbed the text already (review R805b-4).
        client = ApiClient(config())

        async def token():
            raise httpx.ConnectError(LEAK)
        client.token = token
        info = asyncio.run(client.health())
        self.assertFalse(info["authenticated"])
        for secret in (USER, PASSWORD, "YWJjOmRlZg=="):
            self.assertNotIn(secret, info["error"])
        self.assertIn("****", info["error"])
        self.assertLessEqual(len(info["error"]), DETAIL_CHARS + 2)


class TestAFailureWordIsNotAFieldName(unittest.TestCase):
    """K-66."""

    FILLER = "Storage settings are read from the placement record of the appliance. " * 6
    PAGE = (FILLER + "\n"
            + '"description": "NSX Edge node redeploy failed failure", "failure_domain_id": "4fc1e3b0", "resource_type": "TransportNode"\n'
            + "Error 78006 is displayed when the state is not the expected one.\n" + FILLER)

    def section(self):
        return kb.Section(kb_id="vcf91-redeploy-an-nsx-edge-node", title="vcf91", heading="Redeploy an NSX Edge Node (p.3859)",
                          text=self.PAGE, source="t")

    def test_the_field_is_not_a_failure(self):
        hint = kb.EDGE_REDEPLOY_HINT
        for sentence in ("Edge 노드 재배포 failure domain 설정", "엣지 재배포 시 failure_domain_id 값", "Edge 재배포 failure-domain",
                         "Edge 노드 재배포 failure domains", "Edge 노드 재배포 failover",
                         "Edge 재배포 fail-safe 옵션", "Edge 재배포 fail-over 설정"):       # review R810-6
            with self.subTest(sentence):
                self.assertFalse(kb.edge_redeploy_failed(f"{sentence} ({hint})"))
        for sentence in ("edge-01 재배포 실패했어?", "Edge 노드 재배포 실패 원인", "Edge 노드 재배포 failure 원인", "edge 재배포 failed",
                         "Edge 재배포 fails", "Edge 재배포 FAILED 상태", "Edge 재배포 failures", "Edge 재배포 fail", "redeploy-failed edge",
                         "Edge 재배포(failed)"):
            with self.subTest(sentence):
                self.assertTrue(kb.edge_redeploy_failed(f"{sentence} ({hint})"))

    def test_a_question_about_the_field_is_not_opened_on_the_check_lines(self):
        base = kb.KnowledgeBase(source="/nonexistent")
        for sentence in ("Edge 노드 재배포 failure domain 설정", "엣지 재배포 시 failure_domain_id 값"):
            with self.subTest(sentence):
                shown = base.excerpt(self.section(), f"{sentence} ({kb.EDGE_REDEPLOY_HINT})", 300)
                self.assertFalse(shown.startswith("Error 78006"), shown)
                self.assertIn("failure_domain_id", shown)

    def test_a_payload_line_scores_nothing_for_a_failed_redeploy(self):
        # Review R804b-3: on #804's own page the check line won by its +3 with or without the zero, so taking `hits = 0` out
        # left every test green. Here the payload line holds more of the sentence's words than the check line's 3.
        shown = kb.KnowledgeBase(source="/nonexistent").excerpt(
            self.section(), f"edge-01 재배포 실패했어? ({kb.EDGE_REDEPLOY_HINT})", 300)
        self.assertTrue(shown.startswith("Error 78006 is displayed"), shown)
        self.assertNotIn("failure_domain_id", shown)


if __name__ == "__main__":
    unittest.main()
