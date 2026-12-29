"""VKS and Supervisor certificate expiry in one vcenter_query answer (vks_certs.py, 2026-11-12).

Before this, every "VKS 인증서 만료" sentence was handed to Operations, which answered with the
VCF Fleet certificate list -- other certificates -- and "워크로드 클러스터 인증서 남은 기간" came
back as the vSphere cluster list. The admin asked for one place that says which Supervisor and VKS
certificates expire when, because expired ones break every VKS upgrade.

The certificates below were made for these tests (fixed dates, no private key kept).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vks_certs
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from vcenter_mcp import vks_certs as V                    # noqa: E402

NOW = datetime(2026, 11, 12, 0, 0, tzinfo=timezone.utc)

VIP_2027_02_20 = """-----BEGIN CERTIFICATE-----
MIIBHzCBxqADAgECAgID6DAKBggqhkjOPQQDAjANMQswCQYDVQQDDAJDQTAeFw0y
NTAyMjAwMDAwMDBaFw0yNzAyMjAwMzAwMDBaMCUxDzANBgNVBAoMBlZNd2FyZTES
MBAGA1UEAwwJMTAuMTAuMC4yMFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEgYh+
8MZ1B/WkMu1+9A1kALDRWZWwe30GY3BMMmJP2N7OvD4TBmqI8cmGZOtGmgT1zv4/
FBT8pXwMph01GwLSGTAKBggqhkjOPQQDAgNIADBFAiEA463vHtWtQVv7WE0jybyU
SVhvtQ9AKMGQkxpQ0Siut4ICIAUApQlh7FlQk/ixunNJpev4K2qmMjQVq7t6O3bc
sKKP
-----END CERTIFICATE-----
"""

CA_2035 = """-----BEGIN CERTIFICATE-----
MIIBGTCBv6ADAgECAgID6DAKBggqhkjOPQQDAjANMQswCQYDVQQDDAJDQTAeFw0y
NTAxMDEwMDAwMDBaFw0zNTAxMDEwMDAwMDBaMB4xDzANBgNVBAoMBlZNd2FyZTEL
MAkGA1UEAwwCQ0EwWTATBgcqhkjOPQIBBggqhkjOPQMBBwNCAASBiH7wxnUH9aQy
7X70DWQAsNFZlbB7fQZjcEwyYk/Y3s68PhMGaojxyYZk60aaBPXO/j8UFPylfAym
HTUbAtIZMAoGCCqGSM49BAMCA0kAMEYCIQCtEysddkpfRJACM05xAqE5WYntlqZR
Q3JHEOyzB0vvnwIhAPiILR6KVFjGLORDmM06nk91eXT+i+YrfIz+AKfTBSyf
-----END CERTIFICATE-----
"""

TKC_2026_11_30 = """-----BEGIN CERTIFICATE-----
MIIBKzCB06ADAgECAgID6DAKBggqhkjOPQQDAjAVMRMwEQYDVQQDDAprdWJlcm5l
dGVzMB4XDTI1MTEzMDAwMDAwMFoXDTI2MTEzMDE1MzAwMFowKjEPMA0GA1UECgwG
Vk13YXJlMRcwFQYDVQQDDA5rdWJlLWFwaXNlcnZlcjBZMBMGByqGSM49AgEGCCqG
SM49AwEHA0IABIGIfvDGdQf1pDLtfvQNZACw0VmVsHt9BmNwTDJiT9jezrw+EwZq
iPHJhmTrRpoE9c7+PxQU/KV8DKYdNRsC0hkwCgYIKoZIzj0EAwIDRwAwRAIgLb6M
Iu+lV2W+TmiLuOyLmhzYJliDg1RLa3hJ3K+D9akCIAf2q47TL8IgP7gZfVJUpv/3
mWvs7wiPgqI8IHyzYHi2
-----END CERTIFICATE-----
"""

GEN_2051 = """-----BEGIN CERTIFICATE-----
MIIBGzCBwqADAgECAgID6DAKBggqhkjOPQQDAjANMQswCQYDVQQDDAJDQTAgFw00
OTAxMDEwMDAwMDBaGA8yMDUxMDYwMTAwMDAwMFowHzEPMA0GA1UECgwGVk13YXJl
MQwwCgYDVQQDDANmYXIwWTATBgcqhkjOPQIBBggqhkjOPQMBBwNCAASBiH7wxnUH
9aQy7X70DWQAsNFZlbB7fQZjcEwyYk/Y3s68PhMGaojxyYZk60aaBPXO/j8UFPyl
fAymHTUbAtIZMAoGCCqGSM49BAMCA0gAMEUCIQCCOR6kW5/UpofC0EyHRDkL1r9B
rDTSBJTaYi4j6htiqAIgNFHRTGUj5zE2Ss+P/83nIE1mhZVIRyNvmGRvZdpLcOA=
-----END CERTIFICATE-----
"""


def chain(*pems):
    return "".join(pems)


class Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("no body")
        return self._body


class FakeRest:
    """vCenter: two Supervisors, their certificates, the vSphere namespaces."""

    def __init__(self, summaries=None, certs=None, namespaces=None, fail=None):
        self.summaries = summaries if summaries is not None else {"items": [
            {"supervisor": "sup-1", "info": {"name": "ks-sup", "apiendpoint": "10.10.0.2", "config_status": "RUNNING"}}]}
        self.certs = certs if certs is not None else {
            "sup-1": (200, {"certificates": [{"endpoint": "VIP",
                                              "tls_endpoint_certificate_chain": chain(VIP_2027_02_20, CA_2035)}]})}
        self.namespaces = namespaces if namespaces is not None else (200, [
            {"supervisor": "sup-1", "namespace": "ns-prod", "config_status": "RUNNING"},
            {"supervisor": "sup-1", "namespace": "ns-dev", "config_status": "RUNNING"}])
        self.fail = fail or {}
        self.paths = []

    async def send(self, prepared):
        path = prepared.url.split("://", 1)[-1].split("/", 1)[-1]
        self.paths.append((prepared.method, path))
        if path in self.fail:
            raise self.fail[path]
        if path == "api/vcenter/namespace-management/supervisors/summaries":
            return (200, self.summaries, {}) if not isinstance(self.summaries, tuple) else (*self.summaries, {})
        if path == "api/vcenter/namespaces/instances/v2":
            return (*self.namespaces, {})
        for sid, got in self.certs.items():
            if path == f"api/vcenter/namespace-management/supervisors/{sid}/certificates":
                return (*got, {})
        return 404, {"error_type": "NOT_FOUND"}, {}


def machine(ns, cluster, name, expiry):
    status = {"phase": "Running"}
    if expiry:
        status["certificatesExpiryDate"] = expiry
    return {"metadata": {"namespace": ns, "name": name,
                         "labels": {"cluster.x-k8s.io/control-plane": ""}},
            "spec": {"clusterName": cluster}, "status": status}


def kcluster(ns, name, host="10.20.0.10", port=6443):
    return {"metadata": {"namespace": ns, "name": name},
            "spec": {"controlPlaneEndpoint": {"host": host, "port": port}}}


MACHINES = [machine("ns-prod", "tkc-prod", "tkc-prod-cp-a", "2026-11-30T15:30:00Z"),
            machine("ns-prod", "tkc-prod", "tkc-prod-cp-b", "2026-12-20T00:00:00Z"),
            machine("ns-prod", "tkc-prod", "tkc-prod-cp-c", "2027-01-05T00:00:00Z"),
            machine("ns-dev", "tkc-dev", "tkc-dev-cp-a", "2027-06-01T00:00:00Z")]
CLUSTERS = [kcluster("ns-prod", "tkc-prod"), kcluster("ns-dev", "tkc-dev", host="10.20.0.20")]


class FakeSupervisor:
    """The Supervisor's /wcp/login and Kubernetes API, one object per test."""

    TOKEN = "eyJhbGciOiJSUzI1NiJ9.secret-session"

    def __init__(self, login=200, cluster_wide=True, machines=None, clusters=None, denied=(), capi=True):
        self.login = login
        self.cluster_wide = cluster_wide
        self.machines = MACHINES if machines is None else machines
        self.clusters = CLUSTERS if clusters is None else clusters
        self.denied = set(denied)
        self.capi = capi
        self.clients = 0
        self.calls = []

    def __call__(self, **kw):
        self.clients += 1
        sup = self
        headers = dict(kw.get("headers") or {})

        class Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def post(self, url, auth=None):
                sup.calls.append(("POST", url, auth))
                if sup.login != 200:
                    return Resp(sup.login, {"message": "denied"})
                return Resp(200, {"session_id": sup.TOKEN})

            async def get(self, url):
                sup.calls.append(("GET", url, headers.get("Authorization")))
                assert headers.get("Authorization") == f"Bearer {sup.TOKEN}"
                path = url.split(":6443", 1)[1]
                base, _, query = path.partition("?")
                if base == "/apis/cluster.x-k8s.io":
                    if not sup.capi:
                        return Resp(404, {"kind": "Status"})
                    return Resp(200, {"preferredVersion": {"groupVersion": "cluster.x-k8s.io/v1beta1"}})
                parts = base.split("/")
                kind = parts[-1]
                rows = sup.machines if kind == "machines" else sup.clusters
                if "/namespaces/" in base:
                    ns = parts[parts.index("namespaces") + 1]
                    if ns in sup.denied:
                        return Resp(403, {"kind": "Status"})
                    return Resp(200, {"items": [r for r in rows if r["metadata"]["namespace"] == ns]})
                if not sup.cluster_wide:
                    return Resp(403, {"kind": "Status"})
                if kind == "machines":
                    assert query == "labelSelector=cluster.x-k8s.io/control-plane", query
                return Resp(200, {"items": rows})
        return Client()


def settings(**kw):
    base = dict(user="ro@vsphere.local", password="pw-not-shown", verify=False, timeout=2.0, budget=10.0,
                probe=True, warn_days=30, max_response_chars=2800, base_url="https://vc")
    base.update(kw)
    return V.Settings(**base)


def answer(request="VKS 인증서 만료일 조회해줘", name="", rest=None, sup=None, probes=None, **kw):
    rest = rest or FakeRest()
    sup = sup or FakeSupervisor()
    probes = probes or {}
    seen = []

    async def fake_probe(host, port, timeout):
        seen.append((host, port))
        got = probes.get((host, port))
        if isinstance(got, Exception):
            raise got
        if got is None:
            raise OSError("no route")
        return got
    svc = V.VksCertificates(settings(**kw), rest, http=sup, probe=fake_probe, now=lambda: NOW)
    out = asyncio.run(svc.answer(request, name=name))
    return out, rest, sup, seen


def table_rows(reply):
    lines = [x for x in reply.splitlines() if x.startswith("| ") and not x.startswith("| 대상")]
    return [[c.strip() for c in x.strip("|").split("|")] for x in lines]


class TestTheDetector(unittest.TestCase):
    def test_vks_and_supervisor_certificate_expiry_questions_are_this_answer(self):
        for q in ("VKS 인증서 만료일 조회해줘", "VKS 클러스터 인증서 전부 보여줘", "Supervisor 인증서 만료 확인",
                  "슈퍼바이저 인증서 언제 만료돼?", "쿠버네티스 클러스터 인증서 만료 상태",
                  "VKS 업그레이드 전에 인증서 만료 점검해줘", "워크로드 클러스터 인증서 남은 기간",
                  "TKC 인증서 만료일", "supervisor certificate expiry", "VKS certs expiring soon",
                  "게스트 클러스터 인증서 만료 몇 일 남았어", "VKS 인증서 문제 있는지 확인해줘",
                  # QA P3: the other spelling; a node file certificate is this answer too (it says how to check it)
                  "수퍼바이저 인증서 만료일", "VKS etcd 인증서 만료일", "WCP 인증서 만료일", "spherelet 인증서 만료"):
            with self.subTest(q=q):
                self.assertTrue(V.asks_vks_certificates(q))

    def test_how_to_replace_symptoms_alerts_and_other_products_stay_where_they_went(self):
        for q in ("VKS 인증서 교체 방법", "Supervisor 인증서 갱신하는 방법", "VKS 클러스터 인증서 교체 방법",
                  "Supervisor 인증서 교체 방법", "VKS 인증서 오류 로그", "VKS 인증서 만료 알림",
                  "Supervisor 인증서 때문에 왜 로그인이 안 돼", "vCenter 인증서 만료 확인", "ESXi 호스트 인증서 만료일",
                  "NSX 인증서 만료일", "VKS 클러스터 상태", "Supervisor 상태 보여줘", "인증서 만료 확인",
                  "VKS 의 cert-manager 인증서 만료", "Supervisor Harbor 인증서", "VKS 파드 인증서",
                  "VKS 인증서란 뭐야", "x509 certificate has expired supervisor error",
                  # QA F6: a warning, a severity, a colour, an event is an alert (Operations)
                  "Supervisor 인증서 만료 경고 떴어", "Supervisor certificate warning", "VKS 인증서 critical",
                  "VKS 인증서 만료 심각", "Supervisor 인증서 상태 RED", "VKS 인증서 만료 이벤트",
                  # QA P3: a how-to said with 법; a Supervisor Service's or an app's certificate
                  "VKS 인증서 만료 전에 미리 확인하는 법", "Supervisor Service Contour 인증서 만료",
                  "VKS 앱 인증서 만료일", "VKS etcd 상태", "etcd 인증서 만료"):
            with self.subTest(q=q):
                self.assertFalse(V.asks_vks_certificates(q))


class TestCertificateReading(unittest.TestCase):
    def test_the_leaf_of_a_chain_is_read_not_the_ca(self):
        facts = V.leaf_facts(chain(VIP_2027_02_20, CA_2035))
        self.assertEqual(facts["subject"], "10.10.0.2")
        self.assertEqual(facts["issuer"], "CA")
        self.assertEqual(facts["not_after"], datetime(2027, 2, 20, 3, 0, tzinfo=timezone.utc))

    def test_a_date_after_2049_uses_generalized_time_and_is_read_too(self):
        self.assertEqual(V.leaf_facts(GEN_2051)["not_after"], datetime(2051, 6, 1, tzinfo=timezone.utc))

    def test_text_that_is_not_a_certificate_is_not_read(self):
        self.assertIsNone(V.leaf_facts("not a pem"))
        self.assertIsNone(V.leaf_facts("-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"))


class TestTheAnswer(unittest.TestCase):
    def test_the_supervisor_vip_and_each_vks_control_plane_come_back_soonest_first(self):
        out, rest, sup, seen = answer()
        self.assertTrue(out["ok"])
        rows = table_rows(out["reply"])
        self.assertEqual([r[0] for r in rows], ["VKS ns-prod/tkc-prod", "Supervisor ks-sup", "VKS ns-dev/tkc-dev"])
        # The earliest of the three control-plane nodes, in KST (15:30Z is the next day there).
        # KCP's date is each node's kube-apiserver serving certificate: said as that (QA F2).
        self.assertEqual(rows[0][1], "API 서버 인증서(컨트롤 플레인 3대 중 가장 이른 것)")
        self.assertEqual(rows[0][2:5], ["2026-12-01", "18", "❗ 만료 임박"])
        self.assertEqual(rows[1][2:5], ["2027-02-20", "100", "정상"])
        self.assertEqual(rows[1][5], "vCenter API")
        self.assertIn("가장 빠른 만료 VKS ns-prod/tkc-prod 2026-12-01 (18일)", out["reply"].splitlines()[0])
        self.assertIn("30일 안 만료·만료됨 1개.", out["reply"].splitlines()[0])
        self.assertIn("KB 323421", out["reply"])
        self.assertIn("KB 412331", out["reply"])
        self.assertIn("KB 392875", out["reply"])
        self.assertEqual(out["next"], V.NEXT)
        # Every control plane had its date: no endpoint was probed, one client opened for the reads.
        self.assertEqual(seen, [])
        self.assertEqual(sup.clients, 2)                  # the login, then the reads
        self.assertTrue(all(m == "GET" for m, _ in rest.paths))

    def test_a_cluster_whose_machines_carry_no_date_is_read_off_its_endpoint(self):
        machines = [machine("ns-prod", "tkc-prod", "a", None), machine("ns-dev", "tkc-dev", "b", None)]
        out, _, _, seen = answer(sup=FakeSupervisor(machines=machines),
                                 probes={("10.20.0.10", 6443): TKC_2026_11_30})
        rows = {r[0]: r for r in table_rows(out["reply"])}
        self.assertEqual(rows["VKS ns-prod/tkc-prod"][1], "API 서버 인증서(10.20.0.10:6443)")
        self.assertEqual(rows["VKS ns-prod/tkc-prod"][2:6], ["2026-12-01", "18", "❗ 만료 임박", "엔드포인트 TLS"])
        # Unreachable is "not read", never "fine".
        self.assertIn("연결 실패(OSError)", rows["VKS ns-dev/tkc-dev"][1])
        self.assertEqual(rows["VKS ns-dev/tkc-dev"][4], "읽지 못함")
        self.assertEqual(sorted(seen), [("10.20.0.10", 6443), ("10.20.0.20", 6443)])

    def test_without_the_probe_a_dateless_cluster_says_its_nodes_have_no_date(self):
        machines = [machine("ns-prod", "tkc-prod", "a", None)]
        out, _, _, seen = answer(sup=FakeSupervisor(machines=machines, clusters=CLUSTERS[:1]), probe=False)
        rows = {r[0]: r for r in table_rows(out["reply"])}
        self.assertEqual(rows["VKS ns-prod/tkc-prod"][1], "API 서버 인증서(노드에 만료일 값이 없음)")
        self.assertEqual(seen, [])

    def test_a_refused_login_still_shows_the_supervisor_certificate_and_says_why_vks_was_not_read(self):
        out, _, sup, _ = answer(sup=FakeSupervisor(login=401))
        rows = table_rows(out["reply"])
        self.assertEqual([r[0] for r in rows], ["Supervisor ks-sup"])
        self.assertIn("Supervisor 로그인 거부(HTTP 401)", out["reply"])
        self.assertIn("VKS 클러스터 인증서는 읽지 못함", out["reply"])
        self.assertNotIn("KB 412331", out["reply"])       # no VKS row, no VKS line
        # Nothing in the table expires soon, but the VKS clusters were not read: the head line says both.
        head = out["reply"].splitlines()[0]
        self.assertIn("표의 1개 중 90일 안에 만료되는 것은 없습니다(노드 안 파일 인증서는 읽지 않음).", head)
        self.assertIn("읽지 못한 것이 있습니다(아래).", head)

    def test_no_cluster_wide_permission_falls_back_to_each_namespace_and_names_the_denied_ones(self):
        out, _, sup, _ = answer(sup=FakeSupervisor(cluster_wide=False, denied={"ns-dev"}))
        rows = [r[0] for r in table_rows(out["reply"])]
        self.assertEqual(rows, ["VKS ns-prod/tkc-prod", "Supervisor ks-sup"])
        self.assertIn("권한이 없어 읽지 못한 네임스페이스 1개: ns-dev", out["reply"])
        urls = [u for m, u, _ in sup.calls if m == "GET"]
        self.assertIn("https://10.10.0.2:6443/apis/cluster.x-k8s.io/v1beta1/namespaces/ns-prod/machines"
                      "?labelSelector=cluster.x-k8s.io/control-plane", urls)

    def test_vsphere_before_9_1_reads_the_vip_off_the_endpoint(self):
        rest = FakeRest(certs={"sup-1": (404, {"error_type": "NOT_FOUND"})})
        out, _, _, seen = answer(rest=rest, probes={("10.10.0.2", 6443): chain(VIP_2027_02_20, CA_2035)})
        sup_row = [r for r in table_rows(out["reply"]) if r[0] == "Supervisor ks-sup"][0]
        self.assertEqual(sup_row[2], "2027-02-20")
        self.assertEqual(sup_row[5], "엔드포인트 TLS")
        self.assertIn("vCenter 인증서 API 없음(vSphere 9.1 이전) — 엔드포인트에서 직접 읽음", out["reply"])
        self.assertIn(("10.10.0.2", 6443), seen)

    def test_a_supervisor_without_cluster_api_has_no_vks_rows_and_says_so(self):
        out, _, _, _ = answer(sup=FakeSupervisor(capi=False))
        self.assertEqual([r[0] for r in table_rows(out["reply"])], ["Supervisor ks-sup"])
        self.assertIn("Cluster API 가 없음", out["reply"])

    def test_an_empty_supervisor_list_is_the_fact_that_there_is_none(self):
        out, _, sup, _ = answer(rest=FakeRest(summaries={"items": []}))
        self.assertTrue(out["ok"])
        self.assertTrue(out["absent_means_none"])
        self.assertIn("Supervisor 가 없습니다", out["reply"])
        self.assertEqual(sup.calls, [])

    def test_a_failed_supervisor_list_is_a_failure_not_none(self):
        for rest, word in ((FakeRest(summaries=(503, {"error_type": "SERVICE_UNAVAILABLE"})), "HTTP 503"),
                           (FakeRest(fail={"api/vcenter/namespace-management/supervisors/summaries": OSError("down")}),
                            "OSError"),
                           (FakeRest(summaries=(404, {})), "8.0 U1 이전")):
            with self.subTest(word=word):
                out, _, _, _ = answer(rest=rest)
                self.assertEqual(out["error"], "query_failed")
                self.assertIn(word, out["suggested_reply"])
                self.assertIn("확인하지 못했습니다", out["suggested_reply"])

    def test_a_named_cluster_narrows_the_table(self):
        out, _, _, _ = answer("tkc-dev VKS 인증서 만료일")
        self.assertEqual([r[0] for r in table_rows(out["reply"])], ["VKS ns-dev/tkc-dev"])
        head = out["reply"].splitlines()[0]
        self.assertIn("VKS·Supervisor 인증서 1개(tkc-dev, 전체 3개 중)", head)
        # The rows set aside still count: tkc-prod expires in 18 days (QA F1).
        self.assertIn("나머지 2개 중 30일 안 1개.", head)
        out, _, _, _ = answer(name="ks-sup")
        self.assertEqual([r[0] for r in table_rows(out["reply"])][0:1], ["VKS ns-prod/tkc-prod"])
        self.assertEqual(len(table_rows(out["reply"])), 3)    # the Supervisor's own clusters are its rows

    def test_a_name_that_is_nowhere_is_said_and_the_whole_table_shown(self):
        out, _, _, _ = answer(name="tkc-nope")
        self.assertIn("'tkc-nope' 이름의 Supervisor·VKS 클러스터가 없어 전체를 보임", out["reply"])
        self.assertEqual(len(table_rows(out["reply"])), 3)

    def test_the_token_and_password_never_reach_the_answer(self):
        out, _, sup, _ = answer()
        text = json.dumps(out, ensure_ascii=False)
        self.assertNotIn(FakeSupervisor.TOKEN, text)
        self.assertNotIn("pw-not-shown", text)
        self.assertEqual(sup.calls[0], ("POST", "https://10.10.0.2/wcp/login", ("ro@vsphere.local", "pw-not-shown")))

    def test_no_supervisor_account_skips_the_login_and_says_which_setting(self):
        out, rest, sup, _ = answer(user="", password="")
        self.assertEqual(sup.calls, [])
        self.assertIn("읽기 전용 Supervisor 계정(VKS_SUPERVISOR_USER·VKS_SUPERVISOR_PASSWORD)을 설정하면 읽습니다", out["reply"])
        self.assertNotIn(("GET", "api/vcenter/namespaces/instances/v2"), rest.paths)

    def test_a_long_answer_fits_the_cap_and_says_how_many_rows_it_shows(self):
        machines = [machine(f"ns-{i:02d}", f"tkc-{i:02d}", f"cp-{i}", f"2027-{1 + i % 12:02d}-01T00:00:00Z")
                    for i in range(40)]
        clusters = [kcluster(f"ns-{i:02d}", f"tkc-{i:02d}") for i in range(40)]
        out, _, _, _ = answer(sup=FakeSupervisor(machines=machines, clusters=clusters), max_response_chars=2800)
        size = len(json.dumps(out, ensure_ascii=False, indent=2))
        self.assertLessEqual(size, 2800)
        shown = len(table_rows(out["reply"]))
        self.assertIn(f"표시 {shown}/41(만료 빠른 순)", out["reply"])

    def test_a_supervisor_slower_than_the_budget_is_said_not_dropped_silently(self):
        class Slow(FakeRest):
            async def send(self, prepared):
                if "/certificates" in prepared.url:
                    await asyncio.sleep(3)
                return await super().send(prepared)
        out, _, _, _ = answer(rest=Slow(), budget=0.3, timeout=5.0)
        self.assertIn("ks-sup: 0초 안에 끝나지 않아 일부만 표시", out["reply"])

    def test_login_off_reads_only_vcenter_and_says_so(self):
        out, rest, sup, _ = answer(login=False)
        self.assertEqual(sup.calls, [])
        self.assertNotIn(("GET", "api/vcenter/namespaces/instances/v2"), rest.paths)
        self.assertIn("VKS_SUPERVISOR_LOGIN=off", out["reply"])


def two_supervisors(second_days=18):
    """Supervisors called "supervisor" (100 days) and "supervisor-02" (`second_days`) -- lab names (QA F1)."""
    from datetime import timedelta
    soon = (NOW + timedelta(days=second_days, hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rest = FakeRest(summaries={"items": [
        {"supervisor": "sup-1", "info": {"name": "supervisor", "apiendpoint": "10.10.0.2"}},
        {"supervisor": "sup-2", "info": {"name": "supervisor-02", "apiendpoint": "10.10.0.3"}}]},
        certs={"sup-1": (200, {"certificates": [{"tls_endpoint_certificate_chain": VIP_2027_02_20}]}),
               "sup-2": (200, {"certificates": []})},
        namespaces=(200, []))
    return rest, soon


class TestQaFindings(unittest.TestCase):
    """Independent QA of the first cut (admin-qa, 2026-11-12): F1-F7 and the P3 list."""

    def test_a_subject_word_is_never_a_name_that_narrows_the_table(self):
        # F1: a Supervisor called "supervisor" took "Supervisor 인증서 만료일 알려줘" for its name and the
        # 18-day one vanished under "30일 안에 만료되는 것은 없습니다".
        rest, _ = two_supervisors()
        out, _, _, _ = answer("Supervisor 인증서 만료일 알려줘", rest=rest, login=False,
                              probes={("10.10.0.3", 6443): TKC_2026_11_30})
        names = [r[0] for r in table_rows(out["reply"])]
        self.assertEqual(names, ["Supervisor supervisor-02", "Supervisor supervisor"])
        self.assertIn("30일 안 만료·만료됨 1개", out["reply"].splitlines()[0])
        # A namespace called "vks" is not "VKS" either.
        machines = [machine("vks", "tkc-a", "a", "2027-06-01T00:00:00Z"),
                    machine("ns-prod", "tkc-prod", "b", "2026-11-20T00:00:00Z")]
        rest = FakeRest(namespaces=(200, [{"supervisor": "sup-1", "namespace": "vks"},
                                          {"supervisor": "sup-1", "namespace": "ns-prod"}]))
        out, _, _, _ = answer("VKS 인증서 만료일 조회해줘", rest=rest,
                              sup=FakeSupervisor(machines=machines, clusters=[]))
        self.assertIn("VKS ns-prod/tkc-prod", [r[0] for r in table_rows(out["reply"])])

    def test_a_node_file_certificate_gets_the_way_to_check_it_not_another_date(self):
        # F2: "VKS etcd 인증서 만료일" put the API server's date in as "the soonest".
        for q, said in (("VKS etcd 인증서 만료일", "ETCD"), ("Supervisor kubelet 인증서 만료", "kubelet"),
                        ("WCP 인증서 만료일", "WCP"), ("spherelet 인증서 만료", "spherelet"),
                        ("ESXi spherelet 인증서 만료", "spherelet")):
            with self.subTest(q=q):
                self.assertTrue(V.asks_vks_certificates(q))
                out, rest, sup, seen = answer(q)
                self.assertIn(f"{said} 인증서는 노드 안의 파일이라 API 로 읽을 수 없어", out["reply"])
                self.assertIn("KB 323421", out["reply"])
                self.assertEqual(out["next"][0], "KB 323421 Supervisor 인증서 점검 방법")
                self.assertEqual((rest.paths, sup.calls, seen), ([], [], []))     # nothing read at all

    def test_ninety_days_is_the_products_own_line(self):
        # F3: the Supervisor warns at 90 days (KB 392875) and VKS rolls the control plane 90 days before (KB 412331,
        # controlPlaneCertificateRotation); a row inside that is no "정상".
        def cluster(ns, name, rotation):
            c = kcluster(ns, name)
            if rotation is not None:
                c["spec"]["topology"] = {"variables": [{"name": "controlPlaneCertificateRotation",
                                                        "value": {"activate": rotation[0], "daysBefore": rotation[1]}}]}
            return c
        machines = [machine("ns-a", "on", "a", "2027-01-11T00:00:00Z"),      # 60 days, rotation on at 90
                    machine("ns-b", "off", "b", "2027-01-11T00:00:00Z"),     # 60 days, rotation off
                    machine("ns-c", "late", "c", "2027-01-11T00:00:00Z"),    # 60 days, rotation on at 30
                    machine("ns-d", "unset", "d", "2027-01-11T00:00:00Z")]   # 60 days, no variable read
        clusters = [cluster("ns-a", "on", (True, 90)), cluster("ns-b", "off", (False, 90)),
                    cluster("ns-c", "late", (True, 30)), cluster("ns-d", "unset", None)]
        out, _, _, _ = answer(sup=FakeSupervisor(machines=machines, clusters=clusters))
        rows = {r[0]: r for r in table_rows(out["reply"])}
        self.assertEqual(rows["VKS ns-a/on"][4], "🔶 자동 교체 시점(90일 전) 지남")
        self.assertIn("· 자동 교체 90일 전", rows["VKS ns-a/on"][1])
        self.assertEqual(rows["VKS ns-b/off"][4], "🔶 90일 안 · 자동 교체 꺼짐")
        self.assertIn("· 자동 교체 꺼짐", rows["VKS ns-b/off"][1])
        self.assertEqual(rows["VKS ns-c/late"][4], "🔶 90일 안")
        self.assertEqual(rows["VKS ns-d/unset"][4], "🔶 90일 안")
        self.assertNotIn("자동 교체", rows["VKS ns-d/unset"][1])
        self.assertIn("30~90일 4개", out["reply"].splitlines()[0])

    def test_no_date_from_the_vcenter_api_reads_the_vip_and_says_why(self):
        # F4: another shape, a refusal or an error kept the date away and nothing said why or read the VIP.
        for got, why in (((200, {"certificates": [{"certificate": VIP_2027_02_20}]}), "응답에 읽을 인증서가 없음"),
                         ((200, [{"x": 1}]), "응답에 읽을 인증서가 없음"),
                         ((403, {"error_type": "UNAUTHORIZED"}), "권한(System.Read)이 없음"),
                         ((500, {"error_type": "ERROR"}), "HTTP 500")):
            with self.subTest(why=why):
                out, _, _, seen = answer(rest=FakeRest(certs={"sup-1": got}), login=False,
                                         probes={("10.10.0.2", 6443): VIP_2027_02_20})
                row = table_rows(out["reply"])[0]
                self.assertEqual((row[2], row[5]), ("2027-02-20", "엔드포인트 TLS"))
                self.assertIn(f"{why} — 엔드포인트에서 직접 읽음", out["reply"])
                self.assertEqual(seen, [("10.10.0.2", 6443)])

    def test_an_api_endpoint_found_nowhere_is_said(self):
        rest = FakeRest(summaries={"items": [{"supervisor": "sup-1", "info": {"name": "ks-sup", "apiendpoint": ""}}]},
                        certs={"sup-1": (404, {})})
        out, _, sup, seen = answer(rest=rest)
        self.assertIn("Supervisor API 주소를 찾지 못함", out["reply"])
        self.assertEqual((sup.calls, seen), ([], []))

    def test_no_api_endpoint_in_the_summaries_takes_the_clusters_view(self):
        # 159 (vCenter 9.1, 11-12): the summaries' apiendpoint was empty for a running Supervisor; the cluster view
        # keeps api_server_cluster_endpoint under the cluster id a cluster-based Supervisor shares.
        class Clusters(FakeRest):
            def __init__(self, by_id=True, **kw):
                super().__init__(**kw)
                self.by_id = by_id

            async def send(self, prepared):
                path = prepared.url.split("://", 1)[-1].split("/", 1)[-1]
                if path == "api/vcenter/namespace-management/clusters":
                    self.paths.append(("GET", path))
                    return 200, [{"cluster": "domain-c8", "cluster_name": "ks-mgmt-cl01"}], {}
                if path == "api/vcenter/namespace-management/clusters/domain-c8":
                    self.paths.append(("GET", path))
                    return 200, {"api_server_cluster_endpoint": "10.10.0.2"}, {}
                if path == "api/vcenter/namespace-management/clusters/sup-1" and self.by_id:
                    self.paths.append(("GET", path))
                    return 200, {"api_server_cluster_endpoint": "10.10.0.2"}, {}
                return await super().send(prepared)
        empty = {"items": [{"supervisor": "sup-1", "info": {"name": "ks-sup", "config_status": "RUNNING"}}]}
        for by_id, source in ((True, "clusters/{id}"), (False, "clusters list")):
            with self.subTest(by_id=by_id):
                out, rest, sup, _ = answer(rest=Clusters(by_id=by_id, summaries=empty))
                self.assertEqual(out["used"]["endpoint_from"], {"ks-sup": source})
                self.assertEqual(sup.calls[0][1], "https://10.10.0.2/wcp/login")
                self.assertIn("VKS ns-prod/tkc-prod", [r[0] for r in table_rows(out["reply"])])
                self.assertNotIn("주소를 찾지 못함", out["reply"])

    def test_machines_not_read_is_not_no_machines(self):
        # P3: a failed machines list with the probe off said "컨트롤 플레인 노드가 없음".
        class NoMachines(FakeSupervisor):
            def __call__(self, **kw):
                client = super().__call__(**kw)
                real_get = getattr(client, "get", None)

                async def get(url):
                    if "/machines" in url:
                        return Resp(500, {"kind": "Status"})
                    return await real_get(url)
                if real_get is not None:
                    client.get = get
                return client
        out, _, _, _ = answer(sup=NoMachines(), probe=False)
        rows = {r[0]: r for r in table_rows(out["reply"])}
        self.assertEqual(rows["VKS ns-prod/tkc-prod"][1], "API 서버 인증서(컨트롤 플레인 노드를 읽지 못함)")
        self.assertIn("machines 목록 읽기 실패(HTTP 500)", out["reply"])

    def test_only_the_api_ports_are_dialled(self):
        # P3: the endpoint comes from a Cluster object a namespace editor writes.
        machines = [machine("ns-x", "tkc-x", "a", None)]
        out, _, _, seen = answer(sup=FakeSupervisor(machines=machines, clusters=[kcluster("ns-x", "tkc-x", "10.9.9.9", 22)]))
        self.assertEqual(seen, [])
        self.assertIn("포트가 6443·443 이 아니라 읽지 않음", out["reply"])

    def test_the_budget_covers_every_read_not_only_the_supervisors(self):
        # P3: the summaries and namespaces reads ran before the budget started.
        class Slow(FakeRest):
            async def send(self, prepared):
                if "instances/v2" in prepared.url:
                    await asyncio.sleep(5)
                return await super().send(prepared)
        import time as _t
        began = _t.monotonic()
        out, _, _, _ = answer(rest=Slow(), budget=1.0, timeout=5.0)
        self.assertLess(_t.monotonic() - began, 3.0)
        self.assertIn("vSphere 네임스페이스 목록 실패(TimeoutError)", out["reply"])

    def test_a_small_cap_drops_the_fixed_lines_before_rows(self):
        # P3: at the demo cap (1000) the rows went to one before the fixed paragraph did.
        out, _, _, _ = answer(max_response_chars=1000)
        self.assertLessEqual(len(json.dumps(out, ensure_ascii=False, indent=2)), 1000)
        self.assertEqual(len(table_rows(out["reply"])), 3)
        self.assertNotIn("KB 412331", out["reply"])

    def test_something_soon_with_something_unread_says_both(self):
        # P3: the "soon" head line left out that part was not read.
        out, _, _, _ = answer(sup=FakeSupervisor(cluster_wide=False, denied={"ns-dev"}))
        head = out["reply"].splitlines()[0]
        self.assertIn("30일 안 만료·만료됨 1개.", head)
        self.assertIn("읽지 못한 것이 있습니다(아래).", head)

    def test_a_cut_table_says_there_is_no_rest_to_ask_for(self):
        machines = [machine(f"ns-{i:02d}", f"tkc-{i:02d}", f"cp-{i}", f"2027-{1 + i % 12:02d}-01T00:00:00Z")
                    for i in range(40)]
        out, _, _, _ = answer(sup=FakeSupervisor(machines=machines, clusters=[]))
        self.assertIn("이어보기 없음, 이름을 붙여 다시 물어 주세요.", out["reply"].splitlines()[0])



class TestSettings(unittest.TestCase):
    def test_the_supervisor_account_is_its_own_and_never_the_vcenter_one_by_default(self):
        from vcenter_mcp.config import Config
        cfg = Config(vc_host="vc.lab", vc_user="u@vsphere.local", vc_password="p", vc_verify_ssl=False)
        with mock.patch.dict(os.environ, {}, clear=False):
            for k in [k for k in os.environ if k.startswith("VKS_")]:
                os.environ.pop(k)
            s = V.Settings.from_vcenter(cfg)
        # The vCenter account is never sent to the Supervisor VIPs unless chosen (QA F7).
        self.assertEqual((s.user, s.password, s.verify, s.base_url), ("", "", False, "https://vc.lab"))
        self.assertEqual((s.warn_days, s.notice_days), (30, 90))
        env = {"VKS_SUPERVISOR_USER": "ro@vsphere.local", "VKS_SUPERVISOR_PASSWORD": "q",
               "VKS_SUPERVISOR_VERIFY_SSL": "true", "VKS_SUPERVISOR_CA_BUNDLE": "/etc/ssl/vmca.pem",
               "VKS_CERT_BUDGET": "500", "VKS_CERTS": "off"}
        with mock.patch.dict(os.environ, env):
            s = V.Settings.from_vcenter(cfg)
        self.assertEqual((s.user, s.password, s.verify, s.budget, s.enabled),
                         ("ro@vsphere.local", "q", "/etc/ssl/vmca.pem", 120.0, False))
        self.assertNotIn("q", repr(s).replace("ro@vsphere.local", ""))


class TestSupervisorCount(unittest.TestCase):
    """The gateway's question after Operations collected no VKS object: how many Supervisors this vCenter has
    (2026-11-12, admin request). A read that failed or answered in another shape is not "none"."""

    def count(self, rest):
        svc = V.VksCertificates(settings(), rest, http=FakeSupervisor(), probe=None, now=lambda: NOW)
        return asyncio.run(svc.supervisors())

    def test_the_count_comes_with_the_vcenters_name_outside_used(self):
        out = self.count(FakeRest())
        self.assertEqual((out["supervisor_count"], out["vcenter"], out["running"]), (1, "vc", 1))   # lean strips `used`
        many = {"items": [{"supervisor": f"s{i}", "info": {"name": f"n{i}", "config_status": "RUNNING" if i == 11 else "ERROR"}}
                          for i in range(12)]}
        out12 = self.count(FakeRest(summaries=many))
        self.assertEqual((out12["supervisor_count"], len(out12["supervisors"]), out12["running"]), (12, 10, 1))
        self.assertEqual(out["supervisors"][0]["name"], "ks-sup")
        none = self.count(FakeRest(summaries={"items": []}))
        self.assertEqual((none["ok"], none["supervisor_count"], none["supervisors"]), (True, 0, []))

    def test_a_list_that_could_not_be_read_is_not_zero(self):
        listed = {"items": []}
        for rest in (FakeRest(summaries=(503, listed)), FakeRest(summaries=(404, listed)), FakeRest(summaries=(403, listed)),
                     FakeRest(summaries={"items": [{"supervisor": "domain-c8", "info": "x"}]}),
                     FakeRest(fail={"api/vcenter/namespace-management/supervisors/summaries": OSError("down")}),
                     # a 200 that is not a ListResult (#577 QA F5)
                     FakeRest(summaries={}), FakeRest(summaries={"value": []}), FakeRest(summaries=(200, None)),
                     FakeRest(summaries=(200, "<html>")), FakeRest(summaries={"items": None}),
                     FakeRest(summaries={"items": ["x"]})):
            with self.subTest(s=str(rest.summaries)[:40]):
                out = self.count(rest)
                self.assertEqual(out.get("error"), "query_failed")
                self.assertNotIn("supervisor_count", out)


class TestTheQueryPath(unittest.TestCase):
    """Through ToolService.query: before the roadmap gate that sent these to Operations."""

    def setUp(self):
        import shutil
        import tempfile
        import demo_dryrun
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        demo_dryrun.build(2800)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800,
                     enable_vim=True, lean_tools=True, turn_memory="global", handoff_dir=self.dir)
        self.svc = ToolService(cfg, index, demo_dryrun.Rest())
        self.svc.vim = demo_dryrun.Vim()
        self.calls = []
        svc = self

        class Fake:
            enabled = True

            async def answer(self, request, name=""):
                svc.calls.append((request, name))
                return {"status": "ok", "ok": True, "reply": "cert table", "next": list(V.NEXT),
                        "note": "Print `reply` verbatim.", "used": {"source": "vks certificates"}}
            listed = {"status": "ok", "ok": True, "vcenter": "vc", "supervisor_count": 0, "supervisors": [],
                      "reply": "vCenter(vc) 의 Supervisor 0개.", "used": {"source": "vks certificates"}}

            async def supervisors(self):
                svc.calls.append(("supervisors", ""))
                return dict(self.listed)
        self.svc.vks_certs = self.fake = Fake()

    def ask(self, sentence, **kw):
        return asyncio.run(self.svc.query(request=sentence, **kw))

    def test_vks_certificate_sentences_are_answered_here_not_redirected(self):
        for q in ("VKS 인증서 만료일 조회해줘", "Supervisor 인증서 만료 확인", "워크로드 클러스터 인증서 남은 기간",
                  "VKS 업그레이드 전에 인증서 만료 점검해줘"):
            with self.subTest(q=q):
                self.calls.clear()
                out = self.ask(q)
                self.assertEqual(out.get("reply"), "cert table")
                self.assertNotIn("redirect", out)
                self.assertEqual(self.calls, [(q, "")])

    def test_the_rest_after_the_table_is_said_to_be_none_in_one_call(self):
        # QA F5: "나머지 보여줘" got the generic "previous answer complete -- call nsx_query ONCE".
        self.ask("VKS 인증서 만료일 조회해줘")
        out = self.ask("나머지 보여줘")
        self.assertEqual(out.get("reply"), V.NO_PAGING)
        self.assertNotIn("other_tool", out)
        # Another question in between: the rest is no longer this table's.
        self.ask("VM 목록 보여줘")
        self.assertNotEqual(self.ask("나머지 보여줘").get("reply"), V.NO_PAGING)

    def test_the_name_argument_reaches_the_answer(self):
        self.ask("인증서 만료 VKS", name="tkc-prod")
        self.assertEqual(self.calls, [("인증서 만료 VKS", "tkc-prod")])

    def test_turned_off_the_old_redirect_comes_back(self):
        self.fake.enabled = False
        out = self.ask("VKS 인증서 만료일 조회해줘")
        self.assertEqual(self.calls, [])
        self.assertEqual(out.get("other_tool"), "ops_query")

    def test_the_vcenter_certificate_and_host_certificates_are_not_taken(self):
        for q in ("vCenter 인증서 만료 확인", "ESXi 호스트 인증서 만료일", "VKS 인증서 교체 방법"):
            with self.subTest(q=q):
                self.calls.clear()
                self.ask(q)
                self.assertEqual(self.calls, [])


    def test_only_the_gateways_mark_reads_the_supervisor_count(self):
        # A user's "Supervisor 목록" stays Operations' (the roadmap): word rules for "a list question" took
        # "활성화 요구사항" and "활성화해도 돼?" from the documents twice (#577 QA F2, R2-2).
        for q in ("Supervisor 목록", "Supervisor 있어?", "Supervisor 활성화해도 돼?", "Supervisor 활성화 요구사항"):
            with self.subTest(q=q):
                self.calls.clear()
                self.ask(q)
                self.assertEqual(self.calls, [])
        out = self.ask(f"vCenter 의 Supervisor 수 {V.PRESENCE_MARK}")
        self.assertEqual((self.calls, out["supervisor_count"], out["vcenter"]), ([("supervisors", "")], 0, "vc"))

    def test_the_marked_call_changes_nothing_in_the_conversation(self):
        # #577 QA F4: "나머지 보여줘" after a presence call the gateway discarded continued nothing.
        self.ask("VM 목록 보여줘")
        noted = []
        self.svc.handoff.note_answer = lambda *a, **k: noted.append(1)
        self.svc._vks_answered = self.svc._vsan_answered = "kept"
        for listed in (self.fake.listed, {"error": "query_failed", "detail": "summaries HTTP 403"}):
            with self.subTest(ok=listed.get("ok")):
                self.fake.listed = listed
                out = self.ask(f"vCenter 의 Supervisor 수 {V.PRESENCE_MARK}")
                self.assertEqual(out.get("error"), listed.get("error"))     # its failure comes back as the failure
        self.assertEqual((noted, self.svc._vks_answered, self.svc._vsan_answered), ([], "kept", "kept"))
        self.assertEqual(self.ask("나머지 보여줘").get("page"), "21-40 of 188")


class TestSomeHoursLeftIsNotZeroDays(unittest.TestCase):
    def test_the_first_line(self):
        # #1074 QA P3-3 / #1075 review P3-2: the count floors, and "(0일)" read as none left.
        soon = [machine("ns-prod", "tkc-prod", f"tkc-prod-cp-{i}", "2026-11-12T05:00:00Z") for i in range(3)]
        others = [m for m in MACHINES if m["spec"]["clusterName"] != "tkc-prod"]
        out, _rest, _sup, _seen = answer(sup=FakeSupervisor(machines=soon + others))
        self.assertIn("가장 빠른 만료 VKS ns-prod/tkc-prod 2026-11-12 (1일 미만)", out["reply"].splitlines()[0])
        self.assertNotIn("(0일)", out["reply"])


if __name__ == "__main__":
    unittest.main()
