"""Defects the independent reviews of the first GA batch found (#764 rows K-56, K-63, K-64, K-66).

    인증서 수명 만료된 호스트 · DRS 지원이 종료된 클러스터   -> "… 지원 종료 여부로는 거르지 않았습니다 …" under the table  (K-63)
    {"url":"https://vc.lab","mail":"a@b.com"}           -> https://****@b.com in a failure's detail            (K-64)

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_ga2_764
"""
from __future__ import annotations

import asyncio
import html
import json
import os
import sys
import unittest
from unittest import mock

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                                  # noqa: E402

from vcenter_mcp import kb, vcsa, vim_client                        # noqa: E402
from vcenter_mcp.config import Config                               # noqa: E402
from vcenter_mcp.vc_client import (DETAIL_CHARS, LoginFailed, VCenterClient, scrub_text,   # noqa: E402
                                   scrub_values)
from test_vcsa import certs                                         # noqa: E402
from vcenter_mcp.tools import (CONDITION_UNFILTERED, SUPPORT_END_ASK, SUPPORT_END_UNFILTERED,       # noqa: E402
                               asks_product_support_end, asks_support_end,
                               power_filter, slim_result)

# Made-up credentials: nothing here is an account of any environment.
USER, PASSWORD = "svc-mcp@vsphere.local", "Sup3r!S3cret#9"
LEAK = f"fault for {USER} ({PASSWORD}) Authorization: Basic YWJjOmRlZg== " + "w" * 600


def ask(svc, question, **kw):
    return asyncio.run(svc.query(request=question, limit=kw.pop("limit", 20), **kw))


class TestTheSupportLineIsAboutAReleasesSupport(unittest.TestCase):
    """K-63."""

    OTHER = ("인증서 수명 만료된 호스트", "SSD 수명 만료 호스트", "root 암호 수명 만료 호스트 목록", "DRS 지원이 종료된 클러스터",
             "TPM 지원이 끝난 호스트 목록", "vMotion 지원이 끝난 VM", "IPv6 지원이 끝난 호스트", "인증서의 수명이 만료된 호스트",
             "비밀번호 수명 만료된 호스트", "NFS 3 기능 지원이 종료된 호스트", "DRS의 지원이 종료된 클러스터")
    RELEASE = ("지원 종료된 ESXi 호스트 있어?", "지원이 종료된 호스트 있어?", "지원 기간 종료된 호스트", "제품 지원이 종료된 VM 목록",
               "지원이 종료된 버전의 꺼진 VM", "수명 종료된 호스트", "ESXi 7.0 지원 종료된 호스트", "vSphere 6.7 지원이 끝난 호스트",
               "버전 지원이 종료된 호스트", "하드웨어 지원이 종료된 호스트", "이미 지원 종료된 호스트", "호스트 중 지원이 끝난 것",
               "hosts whose support has ended", "EOL 호스트 목록", "ESXi end of support hosts", "릴리스 지원이 끝난 호스트",
               # Review R810-2: a name glued to its version, a version with its update, a hardware or an OS model.
               "ESXi7 지원 종료된 호스트", "vSphere7 지원 종료된 호스트 목록", "ESXi7.0 지원 종료 호스트", "ESXi-7 지원 종료된 호스트",
               "7.0U3 지원 종료된 호스트", "6.7U3 지원이 끝난 호스트", "HPE Gen9 지원 종료된 호스트", "R640 지원 종료된 호스트",
               "Lenovo SR650 지원 종료된 호스트", "Windows Server 2012 R2 지원이 끝난 VM")
    ROWS = [{"name": "a", "power_state": "POWERED_ON"}, {"name": "b", "power_state": "POWERED_OFF"}]

    def test_whose_support_it_is(self):
        for q in self.OTHER:
            with self.subTest(q=q):
                self.assertFalse(asks_product_support_end(q))
        for q in self.RELEASE:
            with self.subTest(q=q):
                self.assertTrue(asks_product_support_end(q))
        for q in ("종료된 VM 목록", "호스트 목록 보여줘", "지원되는 ESXi 버전"):
            with self.subTest(q=q):
                self.assertFalse(asks_product_support_end(q))

    def test_the_power_filter_reads_the_phrase_as_before(self):
        # Only the line changed: the phrase is still set aside as "not a power word", whoever's support it is (#805).
        for q in self.OTHER + self.RELEASE:
            with self.subTest(q=q):
                wanted = ["b"] if "꺼진" in q else ["a", "b"]
                self.assertEqual([r["name"] for r in power_filter(list(self.ROWS), q)], wanted)
        for q in self.OTHER[:7]:
            with self.subTest(q=q):
                self.assertTrue(asks_support_end(q))

    def test_a_line_always_stays_and_only_its_wording_differs(self):
        # Review R810-3: the first version dropped the line here, and the unfiltered table read as the filtered one.
        seen = 0
        for q, said in (("인증서 수명 만료된 호스트", "인증서 수명 만료"), ("SSD 수명 만료 호스트", "SSD 수명 만료"),
                        ("root 암호 수명 만료 호스트 목록", "암호 수명 만료"), ("DRS 지원이 종료된 클러스터", "DRS 지원이 종료"),
                        ("TPM 지원이 끝난 호스트 목록", "TPM 지원이 끝난"), ("vMotion 지원이 끝난 VM", "vMotion 지원이 끝난"),
                        ("IPv6 지원이 끝난 호스트", "IPv6 지원이 끝난"), ("암호 수명이 만료된 호스트", "암호 수명이 만료"),
                        ("SSD 수명 만료된 호스트 목록", "SSD 수명 만료"), ("TLS 지원이 종료된 호스트", "TLS 지원이 종료"),
                        ("인증서의 수명이 종료된 호스트", "인증서의 수명이 종료"), ("XCC 지원 종료된 호스트", "XCC 지원 종료")):
            with self.subTest(q=q):
                head = str(slim_result(ask(demo_dryrun.build(cap=2800), q)).get("headline") or "")
                if "표시합니다" not in head and "해당합니다" not in head and "대:" not in head:
                    continue                    # not an inventory table (a refusal, a certificate table): no line, as on main
                seen += 1
                self.assertNotIn(SUPPORT_END_UNFILTERED, head)
                self.assertNotIn(SUPPORT_END_ASK, head)
                self.assertIn(f"'{said}' {CONDITION_UNFILTERED} — 어느 행이 그 조건에 해당하는지는 이 표로 알 수 없습니다.", head)
                self.assertEqual(head.count(CONDITION_UNFILTERED), 1)
        self.assertGreaterEqual(seen, 6)
        # Review R810-2: a product, a release or a model this list did not spell out keeps the end-of-support wording.
        # "지원 종료된 ESXi 호스트 있어?" itself is answered with the build table since #830 K-13 (test_eos_hosts_k13).
        for q in ("지원 종료된 ESXi 호스트가 있으면 알려줘", "ESXi 7.0 지원 종료된 호스트", "제품 지원이 종료된 VM 목록", "ESXi7 지원 종료된 호스트",
                  "vSphere7 지원 종료된 호스트 목록", "ESXi7.0 지원 종료 호스트", "ESXi-7 지원 종료된 호스트", "7.0U3 지원 종료된 호스트",
                  "6.7U3 지원이 끝난 호스트", "HPE Gen9 지원 종료된 호스트", "R640 지원 종료된 호스트", "Lenovo SR650 지원 종료된 호스트",
                  "Windows Server 2012 R2 지원이 끝난 VM"):
            with self.subTest(q=q):
                out = slim_result(ask(demo_dryrun.build(cap=2800), q))
                self.assertIn(SUPPORT_END_UNFILTERED, out["headline"])
                self.assertNotIn(CONDITION_UNFILTERED, out["headline"])

    def test_the_condition_is_quoted_without_a_blank_at_its_ends_and_cut_between_words(self):
        from vcenter_mcp.tools import support_end_condition
        self.assertEqual(support_end_condition("'XCC' 지원 종료된 호스트"), "XCC 지원 종료")
        self.assertEqual(support_end_condition('"SR-IOV" 지원이 끝난 호스트'), "SR-IOV 지원이 끝난")
        self.assertEqual(support_end_condition("인증서 수명 만료된 호스트"), "인증서 수명 만료")
        # Brackets around the word are not part of it (review R810c).
        self.assertEqual(support_end_condition("(DRS 지원이 종료된) 클러스터"), "DRS 지원이 종료")
        self.assertEqual(support_end_condition("[TLS] 지원이 종료된 호스트"), "TLS 지원이 종료")
        # Too long to quote whole: the phrase alone, never a fragment without it -- and then no quote at all.
        self.assertEqual(support_end_condition("abcdefghijklmnopqrstuvwxyz-abcdefghij 지원 기간이 종료된 호스트"), "지원 기간이 종료")
        svc = demo_dryrun.build(cap=2800)
        for q, said in (("abcdefghijklmnopqrstuvwxyz-abcdefghij 지원 기간이 종료된 호스트", "'지원 기간이 종료' "), ):
            result = {"ok": True, "status": 200, "used": {"op_id": "get_api_vcenter_host"}, "data": [{"name": "esx08"}],
                      "headline": "호스트 1대를 표시합니다."}
            svc._say_support_end_unfiltered(result, q)
            self.assertIn(said + CONDITION_UNFILTERED, result["headline"])
        with mock.patch("vcenter_mcp.tools.support_end_condition", lambda request: ""):
            result = {"ok": True, "status": 200, "used": {"op_id": "get_api_vcenter_host"}, "data": [{"name": "esx08"}],
                      "headline": "호스트 1대를 표시합니다."}
            svc._say_support_end_unfiltered(result, "DRS 지원이 종료된 클러스터")
            self.assertEqual(result["headline"], f"호스트 1대를 표시합니다. 문장의 {CONDITION_UNFILTERED} — 어느 행이 그 조건에 "
                                                 "해당하는지는 이 표로 알 수 없습니다.")

    def test_wherever_main_said_a_line_one_is_said(self):
        svc = demo_dryrun.build(cap=2800)
        for q in self.OTHER + self.RELEASE + ("XCC 지원 종료된 호스트", "vVols 지원이 종료된 데이터스토어", "미지원 종료된 VM"):
            with self.subTest(q=q):
                result = {"ok": True, "status": 200, "used": {"op_id": "get_api_vcenter_host"}, "data": [{"name": "esx08"}],
                          "headline": "호스트 1대를 표시합니다."}
                svc._say_support_end_unfiltered(result, q)
                self.assertEqual(asks_support_end(q), SUPPORT_END_UNFILTERED in result["headline"]
                                 or CONDITION_UNFILTERED in result["headline"])
                self.assertTrue(asks_support_end(q))
                again = dict(result)
                svc._say_support_end_unfiltered(again, q)
                self.assertEqual(again["headline"], result["headline"])        # said once


class TestTheScrubKeepsWhatIsNotAnAccount(unittest.TestCase):
    """K-64 (a) and (c)."""

    def test_a_urls_userinfo_ends_where_userinfo_ends(self):
        for text in ('{"url":"https://vc.lab","mail":"a@b.com"}',
                     "https://vc.lab:443;Contact=admin@corp.com",
                     "https://vc.lab?next=x&mail=ops@corp.com failed",
                     "see https://vc.lab, then mail ops@corp.com",
                     "<a href='https://vc.lab'>x</a> ops@corp.com",
                     "https://vc.lab#frag@x", "hosts [https://vc.lab] ops@corp.com", "ssh://esx01 and root@esx02"):
            with self.subTest(text=text):
                self.assertEqual(scrub_text(text), text)
        # What it is there for still goes (review R805-3's forms).
        self.assertEqual(scrub_text("GET https://root:pw@esx01/sdk failed"), "GET https://****@esx01/sdk failed")
        self.assertEqual(scrub_text("GET https://svc@vsphere.local:pw@vc/ failed"), "GET https://****@vc/ failed")
        self.assertEqual(scrub_text('{"url":"https://root:pw@vc.lab","mail":"a@b.com"}'),
                         '{"url":"https://****@vc.lab","mail":"a@b.com"}')
        self.assertEqual(scrub_text("https://u:p@[fe80::1]:443/sdk"), "https://****@[fe80::1]:443/sdk")
        # The configured password with "#" in it, written unencoded: taken out before the userinfo is looked for.
        self.assertEqual(scrub_text(f"GET https://{USER}:{PASSWORD}@vc.lab/api failed", USER, PASSWORD),
                         "GET https://****@vc.lab/api failed")
        self.assertEqual(scrub_text("https://root:pw@vc.lab:443;Contact=admin@corp.com"),
                         "https://****@vc.lab:443;Contact=admin@corp.com")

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
                     html.escape(password).replace("&#x27;", "&#39;"), password.lower(), password.upper(),
                     json.dumps("Pässw0rd!secret")[1:-1]):
            with self.subTest(form=form):
                secret = "Pässw0rd!secret" if "\\u00e4" in form else password
                self.assertEqual(scrub_text(f"refused: {form} is wrong", "", secret), "refused: **** is wrong")
        self.assertEqual(scrub_text("refused: sup3r!s3cret#9 / SUP3R!S3CRET#9 / Sup3r%21s3cret%239", "", PASSWORD),
                         "refused: **** / **** / ****")
        self.assertEqual(scrub_values({"m": [PASSWORD.lower()]}, "", PASSWORD), {"m": ["****"]})

    def test_the_stated_limits(self):
        # A password of letters only is matched as written: its lower-cased form can be a word of the message.
        self.assertEqual(scrub_text("the administrator said Administrator is wrong", "", "Administrator"),
                         "the administrator said **** is wrong")
        # Shorter than 8 characters, and a user name without a domain: not hidden (the comment above scrub_text says so).
        self.assertEqual(scrub_text("refused: Abcd!23 is wrong for admin", "admin", "Abcd!23"),
                         "refused: Abcd!23 is wrong for admin")


class TestThePlacesAFailureTextGoesOut(unittest.TestCase):
    """K-64 (b): the places PR #805 covered whose scrub no test held (review R805b-4) -- taking the scrub out of any of
    them left every test green."""

    def assertClean(self, text):
        text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
        for secret in (USER, PASSWORD, "YWJjOmRlZg=="):
            self.assertNotIn(secret, text)
        self.assertIn("****", text)

    def service(self):
        svc = demo_dryrun.build(cap=2800)
        svc.config.vc_user, svc.config.vc_password = USER, PASSWORD
        return svc

    def test_health_when_the_login_raised_with_the_account_in_its_text(self):
        config = Config(vc_host="vc.lab", vc_user=USER, vc_password=PASSWORD)
        client = VCenterClient(config)

        async def token():
            raise httpx.ConnectError(LEAK)
        client.token = token
        info = asyncio.run(client.health())
        self.assertFalse(info["authenticated"])
        self.assertClean(info["error"])
        self.assertLessEqual(len(info["error"]), DETAIL_CHARS + 2)

    def test_the_physical_nic_and_the_task_history_failures(self):
        async def broken(*args, **kwargs):
            raise RuntimeError(LEAK)
        for method, attr in (("_physical_topology", "collect_physical"), ("_failed_migrations", "collect_failed_tasks")):
            with self.subTest(method=method):
                svc = self.service()
                setattr(svc.vim, attr, broken)
                out = asyncio.run(getattr(svc, method)("실패한 vMotion 작업 보여줘", ""))
                self.assertEqual(out["error"], "vim_request_failed")
                self.assertTrue(out["detail"].startswith("RuntimeError: fault for **** (****)"), out["detail"])
                self.assertClean(out["detail"])
                self.assertLessEqual(len(out["detail"]), DETAIL_CHARS + 2)

    def test_the_sdk_path_said_to_be_unavailable(self):
        svc = self.service()

        async def unavailable(*args, **kwargs):
            raise vim_client.VimUnavailable(LEAK)
        svc._collect_tolerant = unavailable
        out = ask(svc, "VM 업타임 보여줘")
        self.assertEqual(out["error"], "vim_unavailable")
        self.assertClean(out["detail"])
        self.assertLessEqual(len(out["detail"]), DETAIL_CHARS + 2)


class TestAFailureWordIsNotAFieldName(unittest.TestCase):
    """K-66: vCenter's copy of kb.py (the two are one text)."""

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



class TestTheCertificateAnswerSaysWhatItDoesNotDo(unittest.TestCase):
    """K-56 (#776 QA round 3, Q776r3-1·2·3)."""

    READ_ONLY = "읽기 전용이라 인증서를 삭제·추가하지 않습니다 — 아래는 지금 있는 것. "

    def test_an_order_ending_in_a_noun_or_another_ending_is_an_order(self):
        for q in ("만료된 신뢰 루트 인증서 삭제", "만료된 신뢰 루트 인증서 삭제 부탁해", "신뢰 루트 인증서 삭제 부탁드립니다",
                  "신뢰 루트 인증서 제거 요청", "신뢰 루트 인증서 삭제해줘", "신뢰 루트 인증서 지워줘", "신뢰 루트 인증서 삭제 바랍니다",
                  "신뢰 루트 인증서 삭제.", "새 신뢰 루트 인증서 추가", "신뢰 루트 인증서 삭제하고 싶어", "신뢰 루트 인증서 삭제할래"):
            with self.subTest(q):
                self.assertTrue(certs(q)[0]["reply"].startswith(self.READ_ONLY), certs(q)[0]["reply"][:80])
        # What is there is asked, not ordered (Q776r2-4), and a word that only holds the noun.
        for q in ("등록된 신뢰 루트 인증서 보여줘", "추가된 신뢰 루트 인증서 목록", "vCenter 에 등록된 인증서 전부 보여줘",
                  "vCenter 인증서 등록 상태", "vCenter 인증서 만료 상태", "삭제된 신뢰 루트 인증서 있어?", "신뢰 루트 인증서 삭제 이력",
                  "신뢰 루트 인증서 추가 일자", "인증서 등록 현황"):
            with self.subTest(q):
                self.assertNotIn("읽기 전용이라", certs(q)[0]["reply"])

    def test_vcf_asked_beside_vcenter_is_said_not_to_be_read(self):
        for q in ("vCenter 와 VCF 인증서 만료일", "vCenter랑 VCF 인증서 만료일", "VCF 와 vCenter 인증서 만료일",
                  "vCenter 및 VCF 인증서 만료 상태", "vCenter and VCF certificate expiry"):
            with self.subTest(q):
                self.assertIn("VCF 의 인증서는 이 도구가 읽지 않습니다", certs(q)[0]["reply"])
        # VCF as where this vCenter lives (Q776r2-5) is still not another product's set.
        for q in ("VCF 9 vCenter 인증서 만료일", "vCenter 인증서(VCF 관리 도메인) 만료일", "VCF vCenter 인증서 만료일"):
            with self.subTest(q):
                self.assertNotIn("이 도구가 읽지 않습니다", certs(q)[0]["reply"])

    def login(self, answers):
        client = VCenterClient(Config(vc_host="vc.lab", vc_user=USER, vc_password=PASSWORD))

        def handler(request):
            answer = answers[request.url.path]
            if isinstance(answer, Exception):
                raise answer
            return httpx.Response(answer, text="{}")
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with self.assertRaises(LoginFailed) as caught:
            asyncio.run(client.token())
        return caught.exception

    def test_a_refusal_on_one_session_path_is_the_outcome_whatever_the_other_said(self):
        api, rest = "/api/session", "/rest/com/vmware/cis/session"
        # api 401 + rest 404: 9.x without the /rest session path answers a wrong password so; it read as "알 수 없음".
        exc = self.login({api: 401, rest: 404})
        self.assertEqual((exc.status, exc.path), (401, api))
        self.assertEqual(str(exc), "vCenter login failed for vc.lab -- /api/session: HTTP 401")
        self.assertIsInstance(vcsa.login_outcome(exc), vcsa.LoginRefused)
        exc = self.login({api: 403, rest: httpx.ConnectError("down")})
        self.assertEqual((exc.status, exc.path, exc.transport), (403, api, ""))
        self.assertIsInstance(vcsa.login_outcome(exc), vcsa.LoginRefused)
        # As before: the last answer when no path refused, and the last refusal when both did.
        exc = self.login({api: 401, rest: 401})
        self.assertEqual((exc.status, exc.path), (401, rest))
        exc = self.login({api: 404, rest: 401})
        self.assertEqual((exc.status, exc.path), (401, rest))
        exc = self.login({api: 500, rest: 404})
        self.assertEqual((exc.status, exc.path), (404, rest))
        exc = self.login({api: 404, rest: httpx.ConnectError("down")})
        self.assertEqual((exc.status, exc.transport), (None, "ConnectError"))


if __name__ == "__main__":
    unittest.main()
