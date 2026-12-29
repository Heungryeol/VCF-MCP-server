"""vCenter's own services, health marks and certificates (2026-11-21, GSS runbooks vCenter Unreachable / vCenter
Certificates).

"vCenter 서비스 상태 보여줘", "중지된 vCenter 서비스 있어?" and "vCenter 헬스 상태" had no route and went to the API
search; a certificate question read the Machine SSL certificate alone. One answer each now, read by fixed GET paths.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vcsa
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from demo_dryrun import fake_pem                          # noqa: E402
from vcenter_mcp import vcsa                              # noqa: E402
from vcenter_mcp.tools import slim_result, wire_len       # noqa: E402

NOW = datetime(2026, 11, 21, tzinfo=timezone.utc)
API = "/api/vcenter/certificate-management/vcenter"
GREEN = {f"/api/appliance/health/{key}": "green" for key, _ in vcsa.HEALTH}


def svc(state="STARTED", startup="AUTOMATIC", health="HEALTHY", message=""):
    info = {"startup_type": startup, "state": state}
    if state == "STARTED":
        info["health"] = health
        info["health_messages"] = [{"id": "x", "default_message": message, "args": []}] if message else []
    return info


SERVICES = {"vpxd": svc(), "vsphere-ui": svc(), "sts": svc(), "vmware-vpostgres": svc(),
            "vmcam": svc("STOPPED", "MANUAL"), "vcha": svc("STOPPED", "DISABLED")}


class Client:
    """path -> body (200), (status, body), or an exception to raise. Unknown paths are 404."""

    def __init__(self, answers):
        self.answers = answers
        self.asked = []

    async def send(self, prepared):
        path = "/" + prepared.url.split("://", 1)[-1].split("/", 1)[-1]
        self.asked.append(path)
        hit = self.answers.get(path, (404, {"error_type": "NOT_FOUND"}))
        if isinstance(hit, Exception):
            raise hit
        if isinstance(hit, tuple):
            return hit[0], hit[1], {}
        return 200, hit, {}


def appliance(services=None, cap=2800, **more):
    answers = dict(GREEN)
    answers[vcsa.SERVICES] = SERVICES if services is None else services
    answers[vcsa.UPTIME] = 1052340.5
    answers.update(more.pop("paths", {}))
    client = Client(answers)
    return vcsa.Vcsa(client, "https://vc.lab", cap, now=lambda: NOW, vc_host="vc.lab"), client


def services(request="vCenter 서비스 상태 보여줘", name="", **kw):
    box, _ = appliance(**kw)
    return asyncio.run(box.services(request, name))


def tls(days=341, cn="vc.lab"):
    return {"subject_dn": f"CN={cn},C=US", "issuer_dn": "CN=CA,DC=vsphere,DC=local",
            "valid_to": (NOW + timedelta(days=days, hours=5)).strftime("%Y-%m-%dT%H:%M:%S.000Z")}


def pem(cn, days, issuer="CA"):
    return fake_pem(cn, issuer, NOW + timedelta(days=days, hours=5))


def certs(request="vCenter 인증서 만료 상태", cap=2800, **paths):
    answers = {f"{API}/tls": tls(),
               f"{API}/signing-certificate": {"active_cert_chain": {"cert_chain": [pem("ssoserverSign", 3261), pem("CA", 3261)]},
                                              "signing_cert_chains": [{"cert_chain": [pem("ssoserverSign", 3261)]}]},
               f"{API}/trusted-root-chains": [{"chain": "aa11"}],
               f"{API}/trusted-root-chains/aa11": {"cert_chain": {"cert_chain": [pem("CA", 3261)]}}}
    answers.update({(k if k.startswith("/") else f"{API}/{k}"): v for k, v in paths.items()})
    client = Client(answers)
    out = asyncio.run(vcsa.Vcsa(client, "https://vc.lab", cap, now=lambda: NOW).certificates(request))
    return out, client


def table_rows(reply):
    return [ln for ln in reply.split("\n") if ln.startswith("| ") and not ln.startswith("| 서비스") and not ln.startswith("| 종류")]


class TestWhichSentences(unittest.TestCase):

    def test_the_state_of_vcenters_own_services_and_health_is_this_answer(self):
        for q in ("vCenter 서비스 상태 보여줘", "vCenter 어플라이언스 서비스 상태", "중지된 vCenter 서비스 있어?",
                  "vCenter 서비스 중 멈춘 것 있어?", "vCenter 서비스 전체 목록", "브이센터 서비스 상태",
                  "어플라이언스 서비스 상태", "show vcenter services", "vcenter service status",
                  # A service by a name nothing else has.
                  "vpxd 서비스 상태", "vpxd 상태", "vsphere-ui 죽었어?", "vmon 서비스 목록", "is vpxd running",
                  # vCenter and, right after it, how it is doing.
                  "vCenter 헬스 상태", "vCenter 어플라이언스 상태", "VCSA health", "vCenter 상태 보여줘", "vCenter 정상이야?",
                  "vCenter 서버 상태 확인", "vCenter 이상 없어?",
                  # "상태 어떻게 돼 있어" asks the state, not a how-to.
                  "vCenter 서비스 상태 어떻게 돼 있어?",
                  "vCenter 업타임 알려줘", "vCenter 가동 시간"):
            with self.subTest(q):
                self.assertTrue(vcsa.asks_services(q))

    def test_how_to_causes_logs_alarms_and_other_things_stay_where_they_went(self):
        for q in (
                # How to start one, why it died, what it is, its logs, an alarm: documents, cause analysis, other tools.
                "vCenter 서비스 재시작 방법", "vpxd 서비스 시작하는 법", "vCenter 서비스가 왜 죽었어", "vpxd 가 뭐야",
                "vCenter 서비스 로그 보여줘", "vCenter 서비스 알람 있어?", "vCenter 상태 알림 무슨 의미야",
                "Load Balancer 서비스 상태 알람 뜻이 뭐야",
                # An order, and symptoms told.
                "vCenter 재시작해줘", "vCenter 접속이 안 돼", "vCenter 가 응답이 없어",
                # Another product's services, a host's, a VM's.
                "Supervisor 서비스 상태", "NSX 서비스 상태", "SDDC Manager 서비스 상태 확인", "VCF Operations 서비스 상태",
                "vSphere Kubernetes Service 상태", "호스트의 hostd 서비스 상태", "esx08 서비스 상태", "VM 서비스 상태",
                # What the appliance API holds elsewhere, and other vCenter questions.
                "vCenter SSH 서비스 상태", "vCenter NTP 상태", "vCenter 백업 상태", "vCenter 라이선스 상태",
                "vCenter 인증서 상태", "vCenter 업그레이드 상태", "vCenter 디스크 사용량", "vCenter 버전",
                # vCenter is not the subject of the state.
                "vCenter 에 연결된 호스트 상태", "vCenter 클러스터 상태", "vCenter 연결 상태", "호스트 상태 보여줘",
                "인프라 상태 괜찮아?", "서비스 상태",
                # The API's own wording for one operation stays with the search (regress-50).
                "appliance health storage", "appliance system uptime", "appliance health system"):
            with self.subTest(q):
                self.assertFalse(vcsa.asks_services(q))

    def test_certificate_sentences_the_pinned_words_do_not_reach(self):
        for q in ("신뢰 루트 인증서 목록", "trusted root 인증서 만료", "STS 인증서 만료일", "서명 인증서 상태 확인",
                  "vCenter 인증서 전부 보여줘", "vCenter 인증서 목록", "솔루션 사용자 인증서 만료일", "VMCA 루트 인증서 만료"):
            with self.subTest(q):
                self.assertTrue(vcsa.asks_other_certificates(q))
        for q in ("vCenter 인증서 교체 방법", "STS 인증서 갱신 절차", "인증서가 뭐야", "ESXi 호스트 인증서 만료일",
                  "NSX 인증서 상태", "VKS 인증서 만료일 조회해줘", "Supervisor 인증서 만료 확인", "인증서 만료 알람 있어?",
                  "인증서 만료 관련 로그", "호스트 목록"):
            with self.subTest(q):
                self.assertFalse(vcsa.asks_other_certificates(q))


class TestServiceReading(unittest.TestCase):

    def test_the_map_and_the_older_list_form_are_both_read(self):
        rows = vcsa.service_rows({"vpxd": svc(message="x"), "vcha": svc("STOPPED", "DISABLED")})
        self.assertEqual([(r["id"], r["state"], r["startup"], r["health"]) for r in rows],
                         [("vcha", "STOPPED", "DISABLED", ""), ("vpxd", "STARTED", "AUTOMATIC", "HEALTHY")])
        self.assertEqual(rows[1]["message"], "x")
        older = {"value": [{"key": "vpxd", "value": svc()}, {"key": "sts", "value": svc("STOPPED")}]}
        self.assertEqual([r["id"] for r in vcsa.service_rows(older)], ["sts", "vpxd"])
        self.assertEqual(vcsa.service_rows(["vpxd", "sts"]), [])
        self.assertEqual(vcsa.service_rows(None), [])

    def test_what_each_state_reads_as(self):
        def status(*a, **kw):
            return vcsa.service_status(vcsa.service_rows({"x": svc(*a, **kw)})[0])
        self.assertEqual(status(), "정상")
        self.assertEqual(status("STOPPED"), "❗ 중지됨(STOPPED)")
        self.assertEqual(status("STARTING"), "❗ 시작 중(STARTING)")
        # Stopped because it is started by hand or disabled: how it was set, not an outage.
        self.assertEqual(status("STOPPED", "MANUAL"), "중지됨(수동 시작)")
        self.assertEqual(status("STOPPED", "DISABLED"), "중지됨(비활성 시작)")
        self.assertEqual(status(health="DEGRADED"), "❗ 실행 중 · 저하(DEGRADED)")
        self.assertEqual(status(health="HEALTHY_WITH_WARNINGS"), "주의 · 실행 중(HEALTHY_WITH_WARNINGS)")
        self.assertEqual(status(health=""), "실행 중(헬스 값 없음)")
        # No startup type and not running: not assumed to be meant.
        self.assertEqual(vcsa.service_status({"state": "STOPPED", "startup": "", "health": ""}), "❗ 중지됨(STOPPED)")


class TestTheServiceAnswer(unittest.TestCase):

    def test_everything_running(self):
        out = services()
        self.assertTrue(out["ok"])
        self.assertEqual(out["reply"],
                         "vCenter 서비스 6개 — 자동 시작 서비스 모두 실행 중 · 실행 중 4 · 중지 2(수동·비활성 시작이라 정상)."
                         " 어플라이언스 상태: 전체 정상(green), 항목 7개 모두 정상. 가동 12일 4시간."
                         "\n\n서비스별 목록은 \"vCenter 서비스 전체 목록\".")
        self.assertEqual(out["next"], vcsa.SERVICE_NEXT)

    def test_a_service_that_should_run_and_does_not_leads(self):
        out = services(services=dict(SERVICES, **{"vsphere-ui": svc("STOPPED"), "vpxd": svc(health="DEGRADED", message="vpxd is slow"),
                                                  "vapi-endpoint": svc(health="HEALTHY_WITH_WARNINGS", message="1 endpoint down")}))
        head = out["reply"].split("\n\n")[0]
        self.assertTrue(head.startswith("vCenter 서비스 7개 — ❗ 확인 필요 2개(vpxd 실행 중 · 저하(DEGRADED), vsphere-ui 중지됨(STOPPED))"
                                        " · 실행 중 4(경고 있는 것 1: vapi-endpoint) · 중지 2(수동·비활성 시작이라 정상)."), head)
        self.assertEqual(table_rows(out["reply"]),
                         ["| vpxd | ❗ 실행 중 · 저하(DEGRADED) | 자동 | vpxd is slow |",
                          "| vsphere-ui | ❗ 중지됨(STOPPED) | 자동 | - |",
                          "| vapi-endpoint | 주의 · 실행 중(HEALTHY_WITH_WARNINGS) | 자동 | 1 endpoint down |"])
        # The healthy ones are counted, not listed -- and the answer says how to get them.
        self.assertIn("표는 확인이 필요한 서비스만 — 전체는 \"vCenter 서비스 전체 목록\".", out["reply"])

    def test_the_whole_list_when_asked(self):
        out = services("vCenter 서비스 전체 목록")
        self.assertEqual([ln.split(" | ")[0][2:] for ln in table_rows(out["reply"])],
                         ["sts", "vcha", "vmcam", "vmware-vpostgres", "vpxd", "vsphere-ui"])
        self.assertNotIn("확인이 필요한 서비스만", out["reply"])

    def test_a_service_named_in_the_sentence_or_by_the_name_argument(self):
        out = services("vpxd 서비스 상태")
        self.assertTrue(out["reply"].startswith("vpxd: 정상, 자동 시작. 어플라이언스 상태: 전체 정상(green)"))
        self.assertEqual(table_rows(out["reply"]), ["| vpxd | 정상 | 자동 |"])
        self.assertEqual(table_rows(services("서비스 상태 보여줘", name="vcha")["reply"]), ["| vcha | 중지됨(비활성 시작) | 비활성 |"])
        # "vpostgres" is how people say vmware-vpostgres.
        self.assertIn("vmware-vpostgres: 정상", services("vCenter 서비스 상태", name="vpostgres")["reply"])
        # The name is vCenter itself: the whole answer. A name that is neither: not this answer.
        self.assertTrue(services(name="vc.lab")["reply"].startswith("vCenter 서비스 6개"))
        self.assertTrue(services(name="vCenter")["reply"].startswith("vCenter 서비스 6개"))
        self.assertIsNone(services(name="bvx-dev"))

    def test_the_health_marks_are_said_with_vspheres_own_word(self):
        out = services(paths={"/api/appliance/health/system": "red", "/api/appliance/health/mem": "yellow",
                              "/api/appliance/health/storage": "orange"})
        self.assertIn("어플라이언스 상태: ❗ 전체 위험(red) — 메모리 주의(yellow), 디스크 저하(orange).", out["reply"])
        # The answer may come as text with its quotes.
        self.assertIn("전체 주의(yellow)", services(paths={"/api/appliance/health/system": '"yellow"'})["reply"])

    def test_marks_not_read_are_said_not_called_green(self):
        out = services(paths={"/api/appliance/health/swap": (403, {}), "/api/appliance/health/load": (500, {})})
        # In the first line, beside the "정상" it qualifies -- and "읽은 항목", not every item.
        # Every item not read is named, by cause; a 403 says what it means here (Q776r2-3).
        self.assertIn("전체 정상(green), 읽은 항목 5개 모두 정상. 어플라이언스 상태 2개 항목은 읽지 못함"
                      "(CPU 부하: HTTP 500 · 스왑: HTTP 403 — 이 서버 계정의 권한).", out["reply"].split("\n\n")[0])
        same = services(paths={"/api/appliance/health/swap": (403, {}), "/api/appliance/health/mem": (403, {}),
                               "/api/appliance/health/load": (500, {})})
        self.assertIn("3개 항목은 읽지 못함(CPU 부하: HTTP 500 · 메모리, 스왑: HTTP 403 — 이 서버 계정의 권한).", same["reply"])
        # The item the sentence names, by name, before the summary (Q776r2-6).
        named = services("vCenter 메모리 상태", paths={"/api/appliance/health/mem": "yellow"})
        self.assertTrue(named["reply"].startswith("메모리: 주의(yellow). vCenter 서비스 6개"), named["reply"][:60])

    def test_what_was_not_read_outlives_the_table_rows_under_a_cap(self):
        # Q776-1: with many services down the table hit the cap, the fixed lines went first, and the head went on
        # saying "항목 5개 모두 정상" with nothing about the two it had not read.
        many = {f"svc-{i:02d}": svc(health="DEGRADED", message="degraded: dependency not ready") for i in range(40)}
        for cap in (2800, 1500, 1000):
            with self.subTest(cap=cap):
                box, _ = appliance(services=many, cap=cap, paths={"/api/appliance/health/mem": (500, {}),
                                                                  "/api/appliance/health/swap": (403, {})})
                out = asyncio.run(box.services("vCenter 서비스 상태 보여줘"))
                self.assertLess(len(table_rows(out["reply"])), 40)
                self.assertIn("읽은 항목 5개 모두 정상. 어플라이언스 상태 2개 항목은 읽지 못함(", out["reply"])
                self.assertLessEqual(len(json.dumps(out, ensure_ascii=False, indent=2)), cap)
        # The uptime that was asked for and not read is in the first line too.
        box, _ = appliance(services=many, cap=1500, paths={vcsa.UPTIME: (500, {})})
        self.assertIn("가동 시간은 읽지 못함.", asyncio.run(box.services("vCenter 업타임"))["reply"].split("\n\n")[0])

    def test_a_refused_login_is_not_an_appliance_that_does_not_answer(self):
        # Q776-3: vc_client raises RuntimeError when /api/session says no. vCenter answered; the account was refused
        # (in VCF the service account's password is rotated) -- "API 가 응답하지 않아 ... 5480" was the wrong place to send
        # the operator.
        refused = RuntimeError("vCenter login failed for vc.lab -- /api/session: HTTP 401 {\"error_type\":\"UNAUTHENTICATED\"}")
        box, client = appliance(paths={vcsa.SERVICES: refused})
        out = asyncio.run(box.services("vCenter 서비스 상태 보여줘"))
        self.assertEqual(out["error"], "query_failed")
        # Where and the code -- nothing of the response body (Q776r2-2).
        self.assertTrue(out["suggested_reply"].startswith(
            "vCenter 는 응답했지만 이 서버의 계정으로 로그인하지 못해 vCenter 안의 서비스 상태는 읽을 수 없습니다"
            "(vc.lab /api/session: HTTP 401). vCenter 가 내려간 것이 아닙니다"), out["suggested_reply"])
        self.assertNotIn("UNAUTHENTICATED", out["suggested_reply"] + str(out.get("detail")))
        self.assertIn("vCenter 가 내려간 것이 아닙니다", out["suggested_reply"])
        self.assertNotIn("5480", out["suggested_reply"])
        self.assertNotIn("응답하지 않아", out["suggested_reply"])
        self.assertEqual(client.asked, [vcsa.SERVICES])
        out, _ = certs(tls=refused)
        self.assertTrue(out["suggested_reply"].startswith("vCenter 는 응답했지만 이 서버의 계정으로 로그인하지 못해 vCenter 안의 인증서는"))
        # A connection that fails and a timeout keep their words.
        out, _ = certs(tls=TimeoutError())
        self.assertIn("vCenter API 가 응답하지 않아 vCenter 안의 인증서는 읽을 수 없습니다(TimeoutError).", out["suggested_reply"])

    def real_client(self, handler):
        """vc_client's own client over a mock transport: the login as it is really made."""
        import httpx
        from vcenter_mcp.config import Config
        from vcenter_mcp.vc_client import VCenterClient
        client = VCenterClient(Config(vc_host="vc", vc_user="svc-mcp@vsphere.local", vc_password="S3cr3t!Passw0rd#2026"))
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return vcsa.Vcsa(client, "https://vc", 2800, now=lambda: NOW, vc_host="vc")

    def test_a_login_that_never_reached_vcenter_is_not_a_refusal(self):
        # Q776r2-1: vc_client says "login failed" however the login failed. A vCenter that was down, a certificate
        # this server does not trust and a 503 all answered "vCenter 가 내려간 것이 아닙니다 — 암호 확인".
        import httpx

        def refuse(request):
            raise httpx.ConnectError("[Errno 111] Connection refused")

        def untrusted(request):
            raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed certificate "
                                     "in certificate chain")

        def slow(request):
            raise httpx.ReadTimeout("timed out")

        def booting(request):
            return httpx.Response(503, text="<html>Service Unavailable</html>")

        def denied(request):
            # A body that repeats the account: none of it may come out.
            return httpx.Response(401, text="user=svc-mcp@vsphere.local password=S3cr3t!Passw0rd#2026 denied")

        def no_id(request):
            return httpx.Response(200, json={})
        ask_ = "vCenter 서비스 상태 보여줘"
        for handler, kind in ((refuse, "ConnectError"), (slow, "ReadTimeout")):
            with self.subTest(kind):
                out = asyncio.run(self.real_client(handler).services(ask_))
                self.assertTrue(out["suggested_reply"].startswith(
                    f"vCenter API 가 응답하지 않아 vCenter 안의 서비스 상태는 읽을 수 없습니다({kind})."), out["suggested_reply"])
                self.assertNotIn("내려간 것이 아닙니다", out["suggested_reply"])
        out = asyncio.run(self.real_client(untrusted).services(ask_))
        self.assertTrue(out["suggested_reply"].startswith("이 서버가 vCenter 의 TLS 인증서를 검증하지 못해 vCenter 안의 서비스 상태는"))
        self.assertIn("vCenter 가 내려갔는지는 이 값으로 알 수 없습니다", out["suggested_reply"])
        out = asyncio.run(self.real_client(booting).services(ask_))
        self.assertTrue(out["suggested_reply"].startswith(
            "vCenter 는 응답했지만 로그인 요청에 오류를 돌려줘 vCenter 안의 서비스 상태는 읽을 수 없습니다(vc "), out["suggested_reply"])
        self.assertIn("HTTP 503). 계정 문제인지 vCenter 쪽 문제인지는 이 값으로 알 수 없습니다", out["suggested_reply"])
        self.assertNotIn("내려간 것이 아닙니다", out["suggested_reply"])
        self.assertNotIn("Service Unavailable", out["suggested_reply"])
        self.assertIn("세션 id 없는 응답", asyncio.run(self.real_client(no_id).services(ask_))["suggested_reply"])
        # The refusal itself: said as one, and nothing of the body in the reply or the detail.
        out = asyncio.run(self.real_client(denied).services(ask_))
        self.assertTrue(out["suggested_reply"].startswith("vCenter 는 응답했지만 이 서버의 계정으로 로그인하지 못해"))
        self.assertIn("HTTP 401). vCenter 가 내려간 것이 아닙니다", out["suggested_reply"])
        for leaked in ("S3cr3t", "svc-mcp", "password"):
            self.assertNotIn(leaked, json.dumps(out, ensure_ascii=False))
        # The certificate answer takes the same turn.
        cert = asyncio.run(self.real_client(refuse).certificates("vCenter 인증서 만료 상태"))
        self.assertTrue(cert["suggested_reply"].startswith("vCenter API 가 응답하지 않아 vCenter 안의 인증서는"))
        # An untyped message (a client that raises RuntimeError) is read by the code it carries.
        self.assertIsInstance(vcsa.login_outcome(RuntimeError("vCenter login failed for vc -- /api/session: HTTP 401 x")), vcsa.LoginRefused)
        self.assertEqual(vcsa.login_outcome(RuntimeError("vCenter login failed for vc -- ConnectError: refused")), "ConnectError")
        self.assertIsNone(vcsa.login_outcome(RuntimeError("something else")))

    def test_the_service_list_refused_still_shows_the_appliance(self):
        out = services(paths={vcsa.SERVICES: (403, {"error_type": "UNAUTHORIZED"})})
        self.assertTrue(out["reply"].startswith("vCenter 서비스 목록은 읽지 못함(HTTP 403 — 이 서버 계정의 권한). 어플라이언스 상태: 전체 정상(green)"))

    def test_everything_refused_is_a_failure_that_says_so(self):
        refused = {path: (403, {}) for path in GREEN}
        refused[vcsa.SERVICES] = (403, {})
        out = services(paths=refused)
        self.assertEqual(out["error"], "query_failed")
        self.assertIn("vCenter 서비스 상태와 어플라이언스 상태를 읽지 못했습니다(HTTP 403).", out["suggested_reply"])

    def test_no_answer_at_all_is_said_once_and_points_to_the_appliance_itself(self):
        box, client = appliance(paths={vcsa.SERVICES: ConnectionError("refused")})
        out = asyncio.run(box.services("vCenter 서비스 상태 보여줘"))
        self.assertEqual(out["error"], "query_failed")
        self.assertIn("vCenter API 가 응답하지 않아 vCenter 안의 서비스 상태는 읽을 수 없습니다(ConnectionError).", out["suggested_reply"])
        self.assertIn("service-control --status --all", out["suggested_reply"])
        # The other nine reads are not sent to wait out the same timeout.
        self.assertEqual(client.asked, [vcsa.SERVICES])

    def test_a_list_in_a_shape_not_known_is_not_called_all_running(self):
        out = services(services=["vpxd", "sts"])
        self.assertTrue(out["reply"].startswith("vCenter 서비스 목록을 받았지만 서비스를 하나도 읽지 못함(응답 형식 확인 필요)."))
        self.assertNotIn("모두 실행 중", out["reply"])

    def test_uptime_asked_is_answered_first(self):
        self.assertTrue(services("vCenter 업타임 알려줘")["reply"].startswith("vCenter 어플라이언스 가동 12일 4시간. vCenter 서비스 6개"))
        out = services("vCenter 가동 시간", paths={vcsa.UPTIME: (500, {})})
        self.assertIn("가동 시간은 읽지 못함.", out["reply"])
        self.assertNotIn("가동 12일", out["reply"])

    def test_every_read_is_a_get_on_a_fixed_path(self):
        box, client = appliance()
        asyncio.run(box.services("vCenter 서비스 상태 보여줘"))
        self.assertEqual(client.asked[0], "/api/vcenter/services")
        self.assertEqual(sorted(client.asked[1:]),
                         sorted([f"/api/appliance/health/{key}" for key, _ in vcsa.HEALTH] + ["/api/appliance/system/uptime"]))

    def test_a_long_list_fits_the_cap_and_says_how_many_rows_it_shows(self):
        many = {f"service-{i:02d}": svc() for i in range(40)}
        out = services("vCenter 서비스 전체 목록", services=many, cap=1000)
        self.assertLessEqual(len(json.dumps(out, ensure_ascii=False, indent=2)), 1000)
        shown = len(table_rows(out["reply"]))
        self.assertIn(f"표시 {shown}/40 — 이어보기 없음, 서비스 이름을 붙여 다시 물어 주세요.", out["reply"])
        self.assertTrue(5 < shown < 40, shown)


class TestTheCertificateAnswer(unittest.TestCase):

    def test_the_three_sets_soonest_first(self):
        out, client = certs()
        self.assertEqual(out["reply"].split("\n\n")[0], "vCenter 인증서 3개 — 가장 빠른 만료 Machine SSL 2027-10-28(341일, 정상).")
        self.assertEqual(table_rows(out["reply"]),
                         ["| Machine SSL | vc.lab | CA | 2027-10-28 | 341 | 정상 |",
                          "| STS 서명(사용 중) | ssoserverSign | CA | 2035-10-26 | 3261 | 정상 |",
                          "| 신뢰 루트 | CA | CA | 2035-10-26 | 3261 | 정상 |"])
        self.assertTrue(out["reply"].endswith(vcsa.NOT_IN_API))
        self.assertEqual(sorted(client.asked), sorted([f"{API}/tls", f"{API}/signing-certificate",
                                                      f"{API}/trusted-root-chains", f"{API}/trusted-root-chains/aa11"]))

    def test_expired_and_expiring_are_marked_and_lead(self):
        out, _ = certs(tls=tls(days=12), **{"signing-certificate": {"active_cert_chain": {"cert_chain": [pem("ssoserverSign", -3)]}},
                                            "trusted-root-chains/aa11": {"cert_chain": {"cert_chain": [pem("CA", 60)]}}})
        self.assertEqual(out["reply"].split("\n\n")[0],
                         "vCenter 인증서 3개 — ❗ 30일 안 만료·만료됨 2개(STS 서명(사용 중) 2026-11-18, Machine SSL 2026-12-03)"
                         " · 30~90일 1개.")
        self.assertEqual([ln.split(" | ")[-1].rstrip(" |") for ln in table_rows(out["reply"])],
                         ["❗ 만료됨(3일 지남)", "❗ 12일 남음", "주의(90일 이내)"])

    def test_the_certificate_the_sentence_names_is_answered_first(self):
        out, _ = certs("STS 인증서 만료일")
        self.assertTrue(out["reply"].startswith("STS 서명(사용 중) 인증서 만료 2035-10-26(3261일, 정상). vCenter 인증서 3개"))
        self.assertTrue(table_rows(out["reply"])[0].startswith("| STS 서명(사용 중) |"))
        out, _ = certs("신뢰 루트 인증서 목록")
        self.assertTrue(out["reply"].startswith("신뢰 루트 인증서 만료 2035-10-26(3261일, 정상). "))
        out, _ = certs("vCenter machine ssl 인증서 만료일")
        self.assertTrue(out["reply"].startswith("Machine SSL 인증서 만료 2027-10-28(341일, 정상). "))

    def test_the_set_with_no_api_is_said_first_when_it_is_the_one_asked(self):
        out, _ = certs("솔루션 사용자 인증서 만료일")
        self.assertTrue(out["reply"].startswith(vcsa.NOT_IN_API + " 아래는 REST API 로 읽은 것. vCenter 인증서 3개"))
        self.assertEqual(out["reply"].count("vecs-cli"), 1)

    def test_a_verification_chain_that_differs_from_the_one_in_use_gets_its_own_row(self):
        out, _ = certs(**{"signing-certificate": {
            "active_cert_chain": {"cert_chain": [pem("ssoserverSign", 3261)]},
            "signing_cert_chains": [{"cert_chain": [pem("ssoserverSign", 3261)]}, {"cert_chain": [pem("ssoserverSign", 20)]}]}})
        kinds = [ln.split(" | ")[0][2:] for ln in table_rows(out["reply"])]
        self.assertEqual(kinds, ["STS 서명(검증용)", "Machine SSL", "STS 서명(사용 중)", "신뢰 루트"])

    def test_a_set_that_is_not_read_is_named_and_the_rest_shown(self):
        # A vCenter without the signing-certificate API answers 404; a refused list answers 403.
        out, _ = certs(**{"signing-certificate": (404, {}), "trusted-root-chains": (403, {})})
        self.assertEqual(len(table_rows(out["reply"])), 1)
        self.assertIn("읽지 못한 것: STS 서명(HTTP 404), 신뢰 루트(HTTP 403).", out["reply"])
        out, _ = certs(**{"trusted-root-chains/aa11": {"cert_chain": {"cert_chain": ["not a certificate"]}}})
        self.assertIn("읽지 못한 것: 신뢰 루트 1개(본문을 읽지 못함).", out["reply"])

    def test_the_certificate_asked_for_and_not_read_is_said_before_the_others(self):
        # Q776-2: "STS 인증서 만료일" with the STS read refused began "가장 빠른 만료 Machine SSL ... 정상".
        for q in ("STS 인증서 만료일", "STS signing certificate expiry"):
            with self.subTest(q):
                out, _ = certs(q, **{"signing-certificate": (403, {})})
                self.assertTrue(out["reply"].startswith(
                    "물은 STS 서명 인증서는 읽지 못했습니다(HTTP 403 — 이 서버 계정의 권한). 아래는 읽은 다른 인증서. "
                    "vCenter 인증서 2개(읽은 것) — 가장 빠른 만료 Machine SSL"), out["reply"][:160])
        out, _ = certs("신뢰 루트 인증서 목록", **{"trusted-root-chains": (404, {})})
        self.assertTrue(out["reply"].startswith("물은 신뢰 루트 인증서는 읽지 못했습니다(HTTP 404). 아래는 읽은 다른 인증서. "))
        out, _ = certs("vCenter machine ssl 인증서 만료일", tls=(403, {}))
        self.assertTrue(out["reply"].startswith("물은 Machine SSL 인증서는 읽지 못했습니다(HTTP 403 — 이 서버 계정의 권한). "))
        # Not asked by name, or asked and read: nothing is added.
        self.assertTrue(certs(**{"signing-certificate": (403, {})})[0]["reply"].startswith("vCenter 인증서 2개(읽은 것) — "))
        self.assertTrue(certs("STS 인증서 만료일")[0]["reply"].startswith("STS 서명(사용 중) 인증서 만료 2035-10-26"))

    def test_what_else_was_asked_and_is_not_in_the_table_is_said(self):
        # Q776-5 and Q776-7: half an answer, another product's certificates, an order, a thumbprint.
        out, _ = certs("NSX 인증서 만료일")
        self.assertTrue(out["reply"].startswith("아래는 vCenter 의 인증서입니다 — NSX 의 인증서는 이 도구가 읽지 않습니다. vCenter 인증서 3개"))
        self.assertTrue(certs("SDDC Manager 인증서 만료일")[0]["reply"].startswith("아래는 vCenter 의 인증서입니다 — SDDC Manager 의"))
        first = certs("ESXi 호스트와 vCenter 인증서 만료일")[0]["reply"].split("\n\n")[0]
        self.assertTrue(first.endswith("ESXi 호스트 인증서는 이 표에 없음 — \"ESXi 호스트 인증서 만료일\"."), first)
        first = certs("vCenter 서비스와 인증서 상태 보여줘")[0]["reply"].split("\n\n")[0]
        self.assertTrue(first.endswith("서비스 상태는 이 답에 없음 — \"vCenter 서비스 상태 보여줘\"."), first)
        self.assertTrue(certs("신뢰 루트 인증서 삭제해줘")[0]["reply"].startswith("읽기 전용이라 인증서를 삭제·추가하지 않습니다 — 아래는 지금 있는 것. "))
        first = certs("vCenter 인증서 thumbprint 알려줘")[0]["reply"].split("\n\n")[0]
        self.assertTrue(first.endswith("지문·일련번호는 싣지 않습니다(주체·발급자·만료일만)."), first)
        # "등록된·추가된 인증서 보여줘" asks what is there; it is not an order (Q776r2-4).
        for q in ("등록된 신뢰 루트 인증서 보여줘", "추가된 신뢰 루트 인증서 목록", "vCenter 에 등록된 인증서 전부 보여줘",
                  "vCenter 인증서 등록 상태"):
            with self.subTest(q):
                self.assertNotIn("읽기 전용이라", certs(q)[0]["reply"])
        self.assertIn("읽기 전용이라", certs("신뢰 루트 인증서 지워줘")[0]["reply"])
        # VCF beside vCenter is where this vCenter lives, not another product's certificates (Q776r2-5).
        for q in ("VCF 9 vCenter 인증서 만료일", "vCenter 인증서(VCF 관리 도메인) 만료일"):
            with self.subTest(q):
                self.assertNotIn("이 도구가 읽지 않습니다", certs(q)[0]["reply"])
        self.assertIn("VCF 의 인증서는 이 도구가 읽지 않습니다", certs("VCF 인증서 만료일")[0]["reply"])
        self.assertIn("NSX 의 인증서는 이 도구가 읽지 않습니다", certs("vCenter 와 NSX 인증서 만료일")[0]["reply"])
        first = certs("vCenter 상태랑 인증서 보여줘")[0]["reply"].split("\n\n")[0]
        self.assertTrue(first.endswith("서비스 상태는 이 답에 없음 — \"vCenter 서비스 상태 보여줘\"."), first)
        # The brackets do not nest, and a 200 that is not the record is not "(HTTP 200)" (Q776r2-3).
        out, _ = certs("신뢰 루트 인증서 목록", **{"trusted-root-chains/aa11": {"cert_chain": {"cert_chain": ["not a certificate"]}}})
        self.assertTrue(out["reply"].startswith("물은 신뢰 루트 인증서는 읽지 못했습니다(1개 — 본문을 읽지 못함). "), out["reply"][:70])
        out, _ = certs(**{"signing-certificate": ""})
        self.assertIn("STS 서명(응답 형식을 읽지 못함)", out["reply"])
        # Nothing else asked: nothing added.
        plain = certs()[0]["reply"].split("\n\n")[0]
        self.assertEqual(plain, "vCenter 인증서 3개 — 가장 빠른 만료 Machine SSL 2027-10-28(341일, 정상).")

    def test_the_root_of_a_chain_is_the_one_that_signed_itself_and_the_dates_say_utc(self):
        # Q776-8: a chain listed [intermediate, root] wrote the intermediate down as the trusted root.
        out, _ = certs(**{"trusted-root-chains/aa11": {"cert_chain": {"cert_chain": [pem("Issuing CA 01", 500, issuer="Corp Root"),
                                                                                     pem("Corp Root", 3000, issuer="Corp Root")]}}})
        root = [ln for ln in table_rows(out["reply"]) if ln.startswith("| 신뢰 루트 |")]
        self.assertEqual(len(root), 1)
        self.assertIn("| Corp Root | Corp Root |", root[0])
        self.assertIn("| 만료일(UTC) |", out["reply"])

    def test_what_was_not_read_outlives_the_certificate_rows_under_a_cap(self):
        # Q776-1: signing-certificate 404 and twenty roots under a cap of 1000 -- both notes went before a row did.
        ids = [f"c{i:02d}" for i in range(20)]
        paths = {"signing-certificate": (404, {}), "trusted-root-chains": [{"chain": cid} for cid in ids]}
        paths.update({f"trusted-root-chains/{cid}": {"cert_chain": {"cert_chain": [pem(f"root-{cid}", 5 + i)]}}
                      for i, cid in enumerate(ids)})
        for cap in (1000, 1500, 2800):
            with self.subTest(cap=cap):
                out, _ = certs(cap=cap, **paths)
                first = out["reply"].split("\n\n")[0]
                self.assertIn("읽지 못한 것: STS 서명(HTTP 404), 신뢰 루트 8개(처음 12개만 읽음).", first)
                if "표시 " in first:
                    # The fixed line (the solution-user note) goes before a table row does (M8).
                    self.assertNotIn("vecs-cli", out["reply"])
                self.assertLessEqual(len(json.dumps(out, ensure_ascii=False, indent=2)), cap)

    def test_many_trusted_roots_are_counted_past_the_first_twelve(self):
        ids = [f"c{i:02d}" for i in range(15)]
        paths = {"trusted-root-chains": [{"chain": cid} for cid in ids]}
        paths.update({f"trusted-root-chains/{cid}": {"cert_chain": {"cert_chain": [pem(f"root-{cid}", 1000 + i)]}}
                      for i, cid in enumerate(ids)})
        out, client = certs(**paths)
        self.assertEqual(len([p for p in client.asked if "/trusted-root-chains/" in p]), 12)
        self.assertIn("신뢰 루트 3개(처음 12개만 읽음)", out["reply"])

    def test_nothing_read_is_not_this_answer_and_no_answer_at_all_is_a_failure(self):
        # An answer without the date this reader knows, and nothing else: the caller's own read shows the record.
        out, _ = certs(tls={"subject": "CN=vc.lab"}, **{"signing-certificate": (404, {}), "trusted-root-chains": (404, {})})
        self.assertIsNone(out)
        out, client = certs(tls=TimeoutError())
        self.assertEqual(out["error"], "query_failed")
        self.assertIn("vCenter API 가 응답하지 않아 vCenter 안의 인증서는 읽을 수 없습니다(TimeoutError).", out["suggested_reply"])
        self.assertEqual(client.asked, [f"{API}/tls"])

    def test_a_long_table_fits_the_cap(self):
        ids = [f"c{i:02d}" for i in range(12)]
        paths = {"trusted-root-chains": [{"chain": cid} for cid in ids]}
        paths.update({f"trusted-root-chains/{cid}": {"cert_chain": {"cert_chain": [pem(f"root-authority-{cid}", 500 + i)]}}
                      for i, cid in enumerate(ids)})
        out, _ = certs(cap=1200, **paths)
        self.assertLessEqual(len(json.dumps(out, ensure_ascii=False, indent=2)), 1200)
        self.assertIn("(만료 빠른 순) — 이어보기 없음.", out["reply"])
        self.assertTrue(table_rows(out["reply"])[0].startswith("| Machine SSL |"))

    def test_pem_reading(self):
        facts = vcsa.pem_facts(pem("a", 10) + "junk" + pem("b", 20))
        self.assertEqual([f["subject"] for f in facts], ["a", "b"])
        self.assertEqual(vcsa.pem_facts("-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"), [])
        self.assertEqual(vcsa.cert_status(None), "만료일 읽지 못함")


def ask(service, question, **kw):
    return slim_result(asyncio.run(service.query(request=question, limit=kw.pop("limit", 20), **kw)))


def demo(cap=2800):
    service = demo_dryrun.build(cap=cap)
    service.vcsa._now = lambda: NOW
    return service


class TestThroughTheService(unittest.TestCase):

    SERVICES = ("vCenter 서비스 21개 — 자동 시작 서비스 모두 실행 중 · 실행 중 18(경고 있는 것 1: vapi-endpoint)"
                " · 중지 3(수동·비활성 시작이라 정상). 어플라이언스 상태: 전체 정상(green), 항목 7개 모두 정상. 가동 12일 4시간.")
    CERTS = "vCenter 인증서 3개 — 가장 빠른 만료 Machine SSL 2027-10-28(341일, 정상)."

    def test_the_sentences_that_had_no_route(self):
        service = demo()
        # main: "무엇의 목록인지 알려 주세요", no_match.
        for q in ("vCenter 서비스 상태 보여줘", "중지된 vCenter 서비스 있어?", "vCenter 헬스 상태", "VCSA health",
                  "vCenter 어플라이언스 서비스 상태", "vCenter 정상이야?"):
            with self.subTest(q):
                out = ask(service, q)
                self.assertIsNone(out.get("error"))
                self.assertEqual(out["used"]["source"], "vcenter appliance")
                # Asked as "vCenter 가 어떤가" with no service word: the line says alarms are not in this answer.
                alarms = "" if "서비스" in q else " 트리거된 알람은 이 답에 없음."
                self.assertEqual(out["reply"].split("\n\n")[0], self.SERVICES + alarms)
                self.assertEqual(out["next"][0], "vCenter 트리거된 알람 보여줘" if alarms else vcsa.SERVICE_NEXT[0])
        one = ask(service, "vpxd 서비스 상태", name="vpxd")
        self.assertTrue(one["reply"].startswith("vpxd: 정상, 자동 시작."))

    def test_a_service_said_without_its_prefix_or_by_another_name_is_that_service(self):
        # Q776-4: "vpostgres 서비스 상태" (the id is vmware-vpostgres) and "vCenter HA 서비스 상태" got the whole summary,
        # which read "HA 정상" while vcha is disabled.
        service = demo()
        for q, head in (("vpostgres 서비스 상태", "vmware-vpostgres: 정상, 자동 시작."),
                        ("vCenter HA 서비스 상태", "vcha: 중지됨(비활성 시작), 비활성 시작."),
                        ("vCenter 콘텐츠 라이브러리 서비스 상태", "content-library: 정상, 자동 시작.")):
            with self.subTest(q):
                out = ask(service, q)
                self.assertTrue(out["reply"].startswith(head), out["reply"][:120])
                self.assertEqual(len(table_rows(out["reply"])), 1)
        # A service of vCenter's this vCenter does not list: said, before the summary.
        out = ask(service, "perfcharts 서비스 상태")
        self.assertTrue(out["reply"].startswith("'perfcharts' 는 이 vCenter 의 서비스 목록에 없습니다. vCenter 서비스 21개"), out["reply"][:90])

    def test_more_sentences_about_vcenter_itself(self):
        # Q776-7: these had no answer (no_match, the host list).
        for q in ("vCenter 서비스 몇 개야", "vCenter is healthy?", "Is vCenter OK", "vCenter DB 상태", "vCenter 데이터베이스 상태",
                  "vCenter 메모리 상태", "vCenter 마지막 재부팅"):
            with self.subTest(q):
                self.assertTrue(vcsa.asks_services(q))
        # vSAN's health asked through vCenter is not the vsan-health service's state; a host's services are the host's.
        for q in ("vCenter vSAN 서비스 상태", "vCenter 호스트 서비스 상태", "vCenter 에 연결된 호스트 상태", "vCenter 스토리지 상태"):
            with self.subTest(q):
                self.assertFalse(vcsa.asks_services(q))
        self.assertTrue(vcsa.asks_other_certificates("머신SSL 인증서"))

    def test_a_name_argument_that_is_vcenter_itself_keeps_the_certificate_answer(self):
        # Q776-6: name="vCenter" switched the certificate answer off (no_match) while the service answer took it.
        service = demo()
        for name in ("vCenter", "vc"):
            with self.subTest(name):
                out = ask(service, "vCenter 인증서 만료일", name=name)
                self.assertEqual((out.get("used") or {}).get("source"), "vcenter certificates", out)
        # A name that is something else still is not this answer.
        self.assertNotEqual((ask(service, "vCenter 인증서 만료일", name="esx08").get("used") or {}).get("source"),
                            "vcenter certificates")

    def test_a_certificate_question_reads_the_three_sets(self):
        service = demo()
        for q in ("vCenter 인증서 만료 상태", "현재 vCenter의 인증서 만료 상태 확인", "인증서 발급자와 유효기간 알려줘",
                  "vCenter 인증서 전부 보여줘"):
            with self.subTest(q):
                out = ask(service, q)
                self.assertEqual(out["used"]["source"], "vcenter certificates")
                self.assertEqual(out["reply"].split("\n\n")[0], self.CERTS)
        self.assertTrue(ask(service, "STS 인증서 만료일")["reply"].startswith("STS 서명(사용 중) 인증서 만료 2035-10-26"))

    def test_the_neighbours_keep_their_answers(self):
        service = demo()
        self.assertIn("호스트 4대 인증서", ask(service, "ESXi 호스트 인증서 만료일")["headline"])
        for q in ("vCenter 인증서 교체 방법", "vCenter 서비스 재시작 방법", "호스트 목록 보여줘", "vCenter 버전",
                  "appliance health storage", "Supervisor 서비스 상태"):
            with self.subTest(q):
                out = ask(service, q)
                self.assertNotIn((out.get("used") or {}).get("source"), ("vcenter appliance", "vcenter certificates"))
        # A VM's name with a service word is that VM's question, as before.
        self.assertNotEqual((ask(service, "서비스 상태 보여줘", name="bvx-dev").get("used") or {}).get("source"),
                            "vcenter appliance")

    def test_small_caps(self):
        for cap in (1500, 1000):
            for q in ("vCenter 서비스 전체 목록", "vCenter 서비스 상태 보여줘", "vCenter 인증서 만료 상태"):
                with self.subTest(cap=cap, q=q):
                    out = ask(demo(cap), q)
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertIn(out["reply"].split(" — ")[0], ("vCenter 서비스 21개", "vCenter 인증서 3개"))

    def test_the_pinned_read_still_answers_when_the_sets_are_not_read(self):
        # test_routing_fixes.TestPinnedRoutes keeps the old path: a vCenter whose answers this reader does not know.
        from vcenter_mcp.tools import pinned_route
        self.assertIn("certificate-management", pinned_route("인증서 만료 상태 확인"))



class TestSomeHoursLeftIsNotZeroDays(unittest.TestCase):
    """#1074 QA P3-3: timedelta.days floors, so 0 is some hours left; "0일 남음" read as none left."""

    def test_the_status_word(self):
        from vcenter_mcp import vcsa
        self.assertEqual(vcsa.cert_status(0), "❗ 1일 미만 남음")
        self.assertEqual(vcsa.cert_status(1), "❗ 1일 남음")
        self.assertEqual(vcsa.cert_status(-1), "❗ 만료됨(1일 지남)")

    def test_the_table_and_the_named_certificate_through_the_answer(self):
        out, _ = certs("Machine SSL 인증서 만료일", tls=tls(days=0))
        head = out["reply"].split("\n\n")[0]
        self.assertIn("Machine SSL 인증서 만료 2026-11-21(❗ 1일 미만 남음)", head)
        self.assertNotRegex(out["reply"], r"(?<!\d)0일")
        self.assertIn("❗ 1일 미만 남음", " ".join(map(str, table_rows(out["reply"]))))
        out, _ = certs("Machine SSL 인증서 만료일", tls=tls(days=12))
        self.assertIn("(12일, ❗ 12일 남음)", out["reply"].split("\n\n")[0])

    def test_the_host_summary_says_it_as_the_headline_does(self):
        # #1075 review P3-1: the headline said "1일 미만" and the same answer's summary "(0일)".
        from vcenter_mcp.vim_client import _host_cert_summary
        row = {"host": "esx11.lab", "issuer": "CA", "expires": "2026-12-15", "status": "❗ 만료 임박"}
        self.assertEqual(_host_cert_summary([dict(row, days_left=0)])["soonest"], "esx11.lab 2026-12-15 (1일 미만)")
        self.assertEqual(_host_cert_summary([dict(row, days_left=12)])["soonest"], "esx11.lab 2026-12-15 (12일)")
        self.assertEqual(_host_cert_summary([dict(row, days_left=-1)])["soonest"], "esx11.lab 2026-12-15 (-1일)")

    def test_the_esxi_answer(self):
        import asyncio
        from datetime import timedelta
        import demo_dryrun
        from vcenter_mcp.tools import _cert_days, slim_result
        self.assertEqual((_cert_days(0), _cert_days(341)), ("1일 미만", "341일"))
        left = {"off": timedelta(hours=5)}

        async def collect(_self):
            now = datetime.now(timezone.utc)
            return [{"host": h["name"], "subject": f"CN={h['name']}", "issuer": "CN=CA", "not_before": now - timedelta(days=30),
                     "not_after": now + (left["off"] if h["name"].startswith("esx11") else timedelta(days=700)), "status": "good"}
                    for h in demo_dryrun.HOSTS]
        patched = [(c, c.collect_host_certs) for c in vars(demo_dryrun).values()
                   if isinstance(c, type) and "collect_host_certs" in vars(c)]
        for c, _old in patched:
            c.collect_host_certs = collect
        try:
            for q in ("ESXi 호스트 인증서 만료일 보여줘", "esx11 인증서 만료일"):
                raw = asyncio.run(demo_dryrun.build(2800).query(request=q, limit=20))
                text = json.dumps(raw, ensure_ascii=False)
                self.assertIn("(1일 미만, ❗ 만료 임박)", str(slim_result(raw).get("headline")), q)
                self.assertNotRegex(text, r"\(0일[,)]", q)                 # the summary's soonest too (#1075 review P3-1)
            left["off"] = timedelta(hours=-2)                              # just expired: floored to -1, as before
            raw = asyncio.run(demo_dryrun.build(2800).query(request="esx11 인증서 만료일", limit=20))
            self.assertIn("(-1일, ❗ 만료됨)", str(slim_result(raw).get("headline")))
        finally:
            for c, old in patched:
                c.collect_host_certs = old

if __name__ == "__main__":
    unittest.main()
