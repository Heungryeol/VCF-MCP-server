"""When Operations finds no VKS object, vCenter's Supervisor list says whether VKS exists on it (vkspresence.py).

2026-11-12 (admin request): a customer without VKS was told "Operations 에 SupervisorCluster 객체 0개 --
SupervisorAdapter 설정·상태 확인. 없다고 판단하지 않음", which reads as a setup problem.
"""
import asyncio
import importlib.util
import os
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first (#659 G-33, R677-2)
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)

from test_gateway import call_tool  # noqa: E402

OPS_NONE = {"error": "no_data", "detail": "no SupervisorCluster/GuestCluster",
            "suggested_reply": "Operations 에 SupervisorCluster/GuestCluster 객체 0개(지금 있는 것 기준) -- vSphere Supervisor "
                               "수집(SupervisorAdapter) 설정·상태 확인. 없다고 판단하지 않음.",
            "note": "Reply with `suggested_reply` only.", "used": {"source": "VCF Operations VKS"}}
NO_PODS = dict(OPS_NONE, detail="no KubernetesPod", suggested_reply="Operations 에 KubernetesPod 객체 0개 -- 없다고 판단하지 않음.")
VC_NONE = {"status": "ok", "ok": True, "vcenter": "ks-vc01", "supervisor_count": 0, "supervisors": [],
           "reply": "vCenter(ks-vc01) 의 Supervisor 0개."}
VC_TWO = {"status": "ok", "ok": True, "vcenter": "ks-vc01", "supervisor_count": 2,
          "supervisors": [{"name": "ks-sup01", "config_status": "RUNNING"},
                          {"name": "ks-sup02", "config_status": "CONFIGURING"}], "reply": "Supervisor 2개"}
VC_FAILED = {"error": "query_failed", "suggested_reply": "Supervisor 목록을 읽지 못했습니다(HTTP 503)"}
HOSTS = {"OPS_HOST": "", "API_HOST": "ks-ops01", "VC_HOST": "ks-vc-env"}
BOTH_NONE = ("VCF Operations(ks-ops01)에서 수집된 VKS 객체(SupervisorCluster/GuestCluster)가 0개이며, "
             "vCenter(ks-vc01)에도 Supervisor 가 없습니다.")
# The whole sentence, word for word (A's review of #582, QA R2-1): without "그쪽에 Supervisor 가 있다면" the last
# clause is an order to check the setup -- what a customer with no VKS was not to be told.
WHOLE_NONE = (BOTH_NONE + " 다른 vCenter 는 이 확인에 들어 있지 않습니다 -- 그쪽에 Supervisor 가 있다면 Operations 의 "
              "수집(SupervisorAdapter) 설정·상태를 확인하세요.")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@mock.patch.dict(os.environ, HOSTS)
class TestTheMerge(unittest.TestCase):

    def test_only_operations_vks_no_data_is_checked(self):
        from brcm_mcp import vkspresence as P
        self.assertEqual(P.ops_found_none(OPS_NONE), "SupervisorCluster/GuestCluster")
        self.assertEqual(P.ops_found_none(NO_PODS), "KubernetesPod")
        for other in ({"status": "ok", "ok": True, "reply": "VKS 클러스터 2개"},
                      dict(OPS_NONE, error="query_failed"),               # a failed read is not "none"
                      dict(OPS_NONE, used={"source": "VCF Operations"}),  # another Operations answer
                      None, "text"):
            with self.subTest(other=other):
                self.assertEqual(P.ops_found_none(other), "")

    def test_both_facts_are_said_each_with_its_systems_name(self):
        # admin, 11-13: "Ops(이름)에서도 수집되는게 0개이며, vCenter(이름)에도 없습니다"
        from brcm_mcp import vkspresence as P
        out = P.merge(OPS_NONE, VC_NONE, "SupervisorCluster/GuestCluster")
        self.assertEqual(out["suggested_reply"], WHOLE_NONE)
        # one vCenter's fact (#577 QA F1), and the advice for the Supervisor this check cannot see (#582 QA Q1)
        self.assertIn("다른 vCenter 는 이 확인에 들어 있지 않습니다", out["suggested_reply"])
        self.assertIn("SupervisorAdapter", out["suggested_reply"])
        self.assertEqual(out["error"], "no_data")                          # still Operations' finding, with a fact added
        self.assertNotIn("checked", OPS_NONE["used"])                      # the original is not changed

    def test_a_deeper_kind_gets_the_same_two_facts_when_vcenter_has_none(self):
        # #577 QA R2-1: "파드 목록" without VKS still read "없다고 판단하지 않음" and the vCenter answer was dropped.
        from brcm_mcp import vkspresence as P
        out = P.merge(NO_PODS, VC_NONE, "KubernetesPod")
        # "에는", not "에도": pods at zero do not say Operations has no Supervisor (review R582-2, admin 11-14).
        self.assertIn("수집된 VKS 객체(KubernetesPod)가 0개이고, vCenter(ks-vc01)에는 Supervisor 가 없습니다. 다른 vCenter 는",
                      out["suggested_reply"])
        self.assertNotIn("에도", out["suggested_reply"])
        # The kinds as Operations writes them (#659 G-28, review R754-3·4): NamespaceV2 is the vSphere namespace, the rest the
        # Supervisor adapter's (product_mcp.vks) -- a GuestCluster alone is inside a Supervisor too.
        for kind in ("NamespaceV2", "KubernetesNamespace", "SupervisorService", "KubernetesPersistentVolumeClaim",
                     "KubernetesDeployment", "KubernetesDeployment/KubernetesStatefulset/KubernetesDaemonset", "GuestCluster"):
            self.assertIn(f"({kind})가 0개이고, vCenter(ks-vc01)에는 Supervisor 가 없습니다", P.merge(NO_PODS, VC_NONE, kind)["suggested_reply"])
        for kind in ("SupervisorCluster", "SupervisorCluster/GuestCluster"):
            self.assertIn(f"({kind})가 0개이며, vCenter(ks-vc01)에도 Supervisor 가 없습니다", P.merge(NO_PODS, VC_NONE, kind)["suggested_reply"])
        self.assertIsNone(P.merge(NO_PODS, VC_TWO, "KubernetesPod"))       # vCenter's count adds nothing there

    def test_supervisors_operations_does_not_have_are_named_with_their_state(self):
        from brcm_mcp import vkspresence as P
        out = P.merge(OPS_NONE, VC_TWO, "SupervisorCluster/GuestCluster")
        said = out["suggested_reply"]
        self.assertIn("0개인데, vCenter(ks-vc01)에는 Supervisor 가 2개 있습니다(ks-sup01 RUNNING, ks-sup02 CONFIGURING)", said)
        self.assertIn("SupervisorAdapter", said)

    def test_the_collection_is_blamed_only_when_one_is_running(self):
        from brcm_mcp import vkspresence as P
        for status, word, absent in (("CONFIGURING", "RUNNING 인 것이 없어", "SupervisorAdapter"),
                                     ("", "수집 상태와 vCenter 의 Supervisor 상태", "RUNNING 인 것이 없어")):
            with self.subTest(status=status):
                vc = dict(VC_TWO, supervisor_count=1, supervisors=[{"name": "ks-sup02", "config_status": status}])
                said = P.merge(OPS_NONE, vc, "SupervisorCluster/GuestCluster")["suggested_reply"]
                self.assertIn(word, said)
                self.assertNotIn(absent, said)

    def test_more_supervisors_than_named_are_not_called_not_running(self):
        # #582 QA Q4: ten CONFIGURING names of eleven said "none is RUNNING"; the eleventh was.
        from brcm_mcp import vkspresence as P
        ten = [{"name": f"s{i}", "config_status": "CONFIGURING"} for i in range(10)]
        said = P.merge(OPS_NONE, dict(VC_TWO, supervisor_count=11, supervisors=ten, running=1),
                       "SupervisorCluster")["suggested_reply"]
        self.assertIn("SupervisorAdapter", said)
        self.assertIn("(s0 CONFIGURING, s1 CONFIGURING, s2 CONFIGURING, s3 CONFIGURING, s4 CONFIGURING 외 6개)", said)
        unknown = P.merge(OPS_NONE, dict(VC_TWO, supervisor_count=11, supervisors=ten), "SupervisorCluster")
        self.assertNotIn("RUNNING 인 것이 없어", unknown["suggested_reply"])

    def test_the_rest_is_counted_from_the_names_written(self):
        # review of #582, R582-9: an item with no name is not written, and "외 N개" counted from five.
        from brcm_mcp import vkspresence as P
        mixed = [{"name": "", "config_status": "RUNNING"}] * 3 + [{"name": f"s{i}", "config_status": "RUNNING"} for i in range(3)]
        said = P.merge(OPS_NONE, dict(VC_TWO, supervisor_count=6, supervisors=mixed, running=6),
                       "SupervisorCluster")["suggested_reply"]
        self.assertIn("Supervisor 가 6개 있습니다(s0 RUNNING, s1 RUNNING, s2 RUNNING 외 3개)", said)
        one = P.merge(OPS_NONE, dict(VC_TWO, supervisor_count=2, supervisors=mixed[2:4], running=2), "SupervisorCluster")
        self.assertIn("Supervisor 가 2개 있습니다(s0 RUNNING 외 1개)", one["suggested_reply"])
        self.assertNotIn("외", P.merge(OPS_NONE, VC_TWO, "SupervisorCluster")["suggested_reply"])     # all of them named
        none = P.merge(OPS_NONE, dict(VC_TWO, supervisor_count=3, supervisors=mixed[:3]), "SupervisorCluster")
        self.assertIn("Supervisor 가 3개 있습니다. ", none["suggested_reply"])                          # no name: no brackets

    def test_a_state_in_small_letters_is_the_same_state(self):
        # review of #582, R582-4: without `running` (another build of the product) the states are all there is.
        from brcm_mcp import vkspresence as P
        vc = dict(VC_TWO, supervisor_count=1, supervisors=[{"name": "ks-sup01", "config_status": "running"}])
        self.assertIn("SupervisorAdapter", P.merge(OPS_NONE, vc, "SupervisorCluster")["suggested_reply"])

    def test_names_come_from_the_answer_then_the_env_and_may_be_missing(self):
        from brcm_mcp import vkspresence as P
        bare = {k: v for k, v in VC_NONE.items() if k != "vcenter"}
        self.assertIn("vCenter(ks-vc-env)에도", P.merge(OPS_NONE, bare, "SupervisorCluster")["suggested_reply"])
        # API_HOST is the one the product connects to; a URL keeps only its host (#582 QA Q3)
        with mock.patch.dict(os.environ, {"OPS_HOST": "ks-ops-A", "API_HOST": "https://ops.lab:443/suite-api/", "VC_HOST": ""}):
            said = P.merge(OPS_NONE, bare, "SupervisorCluster")["suggested_reply"]
        self.assertTrue(said.startswith("VCF Operations(ops.lab:443)에서 수집된"), said)
        with mock.patch.dict(os.environ, {"OPS_HOST": "ks-ops-A", "API_HOST": "", "VC_HOST": ""}):
            self.assertIn("VCF Operations(ks-ops-A)", P.merge(OPS_NONE, bare, "SupervisorCluster")["suggested_reply"])
        self.assertIn("연결된 vCenter에도 Supervisor 가 없습니다", said)

    def test_a_vcenter_that_could_not_read_its_list_is_said_not_silent(self):
        # #852 G-27 (R582-6): a read-only account's 403 turned the check off without a word.
        from brcm_mcp import vkspresence as P
        vc403 = {"error": "query_failed", "detail": "summaries HTTP 403",
                 "suggested_reply": "Supervisor 목록을 읽지 못했습니다(HTTP 403).", "used": {"source": "vks certificates"}}
        out = P.merge(OPS_NONE, vc403, "SupervisorCluster/GuestCluster")
        said = out["suggested_reply"]
        self.assertTrue(said.startswith(OPS_NONE["suggested_reply"]), said)      # Operations' answer stands, first
        self.assertIn("vCenter(ks-vc-env)의 Supervisor 목록도 읽어 보았지만 읽지 못해 함께 확인하지 못했습니다(HTTP 403 -- "
                      "연결 계정에 Supervisor 목록(Namespace Management) 읽기 권한이 없을 수 있습니다)", said)
        self.assertNotIn("Supervisor 가 없습니다", said)                        # not a fact about Supervisors
        # The answer's own host first (the fleet router writes the domain it asked).
        self.assertIn("vCenter(ks-wld01-vc)의", P.merge(OPS_NONE, dict(vc403, vcenter="ks-wld01-vc"), "KubernetesPod")["suggested_reply"])

        def why(**vc):
            return P.merge(OPS_NONE, dict({"error": "query_failed", "used": {"source": "vks certificates"}}, **vc),
                           "SupervisorCluster/GuestCluster")["suggested_reply"]
        # R907-P2-1: only the list's 403 is a permission hint; 401 and a sign-in failure are authentication.
        self.assertIn("(HTTP 503)", P.merge(OPS_NONE, VC_FAILED, "SupervisorCluster/GuestCluster")["suggested_reply"])
        said = why(detail="summaries HTTP 401", suggested_reply="Supervisor 목록을 읽지 못했습니다(HTTP 401).")
        self.assertIn("HTTP 401 -- vCenter 가 연결 계정의 인증을 받아들이지 않았습니다", said)
        self.assertNotIn("권한", said)
        said = why(detail="LoginFailed: vCenter login failed for ks-vc01.lab -- /api/session: HTTP 401",
                   suggested_reply="Supervisor 목록을 vCenter 에서 읽지 못했습니다(LoginFailed).")
        self.assertIn("(vCenter 로그인 실패 -- 연결 계정·비밀번호를 확인하세요)", said)
        self.assertNotIn("HTTP 401", said)
        # R907r2: a sign-in that never reached vCenter, or a vCenter restarting, is not the account's.
        said = why(detail="LoginFailed: vCenter login failed for ks-vc01.lab -- ConnectError: All connection attempts failed",
                   suggested_reply="Supervisor 목록을 vCenter 에서 읽지 못했습니다(LoginFailed).")
        self.assertIn("(vCenter 로그인 실패: ConnectError)", said)
        self.assertNotIn("비밀번호", said)
        said = why(detail="LoginFailed: vCenter login failed for ks-vc01.lab -- /api/session: HTTP 503",
                   suggested_reply="Supervisor 목록을 vCenter 에서 읽지 못했습니다(LoginFailed).")
        self.assertIn("(vCenter 로그인 실패: HTTP 503)", said)
        # R907-P3: the older session path's refusal and a 403 sign-in are the account's too; a 200 with no session is
        # neither the account nor the network.
        for tail in ("/rest/com/vmware/cis/session: HTTP 401", "/api/session: HTTP 403",
                     "/rest/com/vmware/cis/session: HTTP 403"):
            with self.subTest(tail):
                said = why(detail=f"LoginFailed: vCenter login failed for ks-vc01.lab -- {tail}",
                           suggested_reply="Supervisor 목록을 vCenter 에서 읽지 못했습니다(LoginFailed).")
                self.assertIn("(vCenter 로그인 실패 -- 연결 계정·비밀번호를 확인하세요)", said)
                self.assertNotIn("연결 안 됨", said)
        said = why(detail="LoginFailed: vCenter login failed for ks-vc01.lab -- /rest/com/vmware/cis/session: no session id "
                          "in response", suggested_reply="Supervisor 목록을 vCenter 에서 읽지 못했습니다(LoginFailed).")
        self.assertIn("(vCenter 로그인 응답에 세션이 없음(no session id))", said)
        self.assertNotIn("비밀번호", said)
        self.assertNotIn("연결 안 됨", said)
        # The product tries both session paths, so a vCenter restarting ends on the older path's code (R909-P3-1): the
        # code is said, not "연결 안 됨", and never the account.
        for tail, code in (("/rest/com/vmware/cis/session: HTTP 503", "HTTP 503"),
                           ("/rest/com/vmware/cis/session: HTTP 500", "HTTP 500"),
                           ("/rest/com/vmware/cis/session: HTTP 404", "HTTP 404")):
            with self.subTest(tail):
                said = why(detail=f"LoginFailed: vCenter login failed for ks-vc01.lab -- {tail}",
                           suggested_reply="Supervisor 목록을 vCenter 에서 읽지 못했습니다(LoginFailed).")
                self.assertIn(f"(vCenter 로그인 실패: {code})", said)
                self.assertNotIn("비밀번호", said)
                self.assertNotIn("연결 안 됨", said)
        # Parentheses inside the product's cause do not cut the cause short.
        said = why(detail="LoginFailed: vCenter login failed for ks-vc01.lab -- ConnectTimeout: timed out (connect (10s))",
                   suggested_reply="Supervisor 목록을 vCenter 에서 읽지 못했습니다(LoginFailed).")
        self.assertIn("(vCenter 로그인 실패: ConnectTimeout)", said)
        # R907-P3: 404 says the version, and the product's own cause is kept.
        self.assertIn("8.0 U1 이전", why(detail="summaries HTTP 404", suggested_reply="Supervisor 목록을 읽지 못했습니다(HTTP 404)."))
        self.assertIn("(ConnectError)", why(detail="ConnectError: refused",
                                            suggested_reply="Supervisor 목록을 vCenter 에서 읽지 못했습니다(ConnectError)."))
        self.assertIn("(응답 모양이 예상과 다름)", why(detail="summaries: unexpected body",
                                                  suggested_reply="Supervisor 목록 응답의 모양이 예상과 달라 읽지 못했습니다."))
        # Another tool's failure, or another error code, is not this list's (R907-P2-2).
        self.assertIsNone(P.merge(OPS_NONE, {"error": "query_failed", "suggested_reply": "VM 목록 실패"}, "KubernetesPod"))
        self.assertIsNone(P.merge(OPS_NONE, {"error": "not_available_yet", "suggested_reply": "Supervisor 목록은 준비 중"},
                                  "KubernetesPod"))

    def test_a_vcenter_that_could_not_tell_changes_nothing(self):
        from brcm_mcp import vkspresence as P
        for vc in ({"ok": True, "reply": "VM 목록"}, {"ok": True, "supervisor_count": True},
                   {"ok": True, "supervisor_count": "0"}, {"ok": True, "supervisor_count": -1}, None, "text"):
            with self.subTest(vc=vc):
                self.assertIsNone(P.merge(OPS_NONE, vc, "SupervisorCluster/GuestCluster"))

    def test_the_mark_is_the_products(self):
        from brcm_mcp import vkspresence as P
        from vcenter_mcp import vks_certs
        self.assertEqual(P.PRESENCE_MARK, vks_certs.PRESENCE_MARK)
        self.assertIn(vks_certs.PRESENCE_MARK, P.PRESENCE_REQUEST)

    def test_settings(self):
        from brcm_mcp import vkspresence as P
        with mock.patch.dict(os.environ, {"BRCM_VKS_PRESENCE": "off", "BRCM_VKS_PRESENCE_TIMEOUT": "x"}):
            self.assertFalse(P.enabled())
            self.assertEqual(P.timeout(), 10.0)
        with mock.patch.dict(os.environ, {"BRCM_VKS_PRESENCE_TIMEOUT": "500"}):
            self.assertEqual(P.timeout(), 60.0)


@mock.patch.dict(os.environ, HOSTS)
class TestThroughTheGateway(unittest.TestCase):
    """The handover middleware with a fake Operations and vCenter, on both the direct and the moved path."""

    def build(self, vc=VC_NONE, ops=OPS_NONE, mounted=("ops_query", "vcenter_query"), slow=0.0):
        from fastmcp import FastMCP
        from brcm_mcp import vkspresence as P
        from brcm_mcp.handover import make_middleware
        m = FastMCP("t")
        self.calls = calls = []

        @m.tool(name="ops_query")
        async def ops_query(request: str, name: str = "") -> dict:
            calls.append(("ops_query", request))
            return dict(ops)

        @m.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = "") -> dict:
            calls.append(("vcenter_query", request))
            if request != P.PRESENCE_REQUEST:
                # vCenter's roadmap gate: Kubernetes is Operations' (vcenter_mcp/roadmap.py)
                return {"error": "not_available_yet", "owned_by": "VCF Operations (VKS)",
                        "suggested_reply": "VKS 는 VCF Operations(VKS) 가 답합니다."}
            if slow:
                await asyncio.sleep(slow)
            if isinstance(vc, Exception):
                raise vc
            return dict(vc)
        m.add_middleware(make_middleware(set(mounted)))
        return m

    def test_both_facts_on_the_direct_call(self):
        from brcm_mcp import vkspresence as P
        text = call_tool(self.build(), "ops_query", {"request": "Supervisor 전체 상태"})
        self.assertIn(BOTH_NONE, text)
        self.assertNotIn("없다고 판단하지 않음", text)
        self.assertEqual(self.calls, [("ops_query", "Supervisor 전체 상태"), ("vcenter_query", P.PRESENCE_REQUEST)])

    def test_a_vks_sentence_moved_from_vcenter_to_operations_is_checked_too(self):
        text = call_tool(self.build(), "vcenter_query", {"request": "VKS 클러스터 목록"})
        self.assertIn(BOTH_NONE, text)
        self.assertEqual([c[0] for c in self.calls], ["vcenter_query", "ops_query", "vcenter_query"])

    def test_any_sentence_gets_the_facts_not_a_verdict(self):
        # No rule about which sentences: pods, a how-to, a concept -- two true facts either way (#577 QA F11, R2-5).
        for q, ops, vc in (("파드 목록", NO_PODS, "에는"), ("Supervisor 활성화 요구사항", OPS_NONE, "에도"),
                           ("VKS 가 뭐야?", OPS_NONE, "에도")):
            with self.subTest(q=q):
                text = call_tool(self.build(ops=ops), "ops_query", {"request": q})
                self.assertIn(f"vCenter(ks-vc01){vc} Supervisor 가 없습니다", text)
                self.assertNotIn("VKS)가 없습니다", text)

    def test_supervisors_in_vcenter_are_named(self):
        text = call_tool(self.build(vc=VC_TWO), "ops_query", {"request": "Supervisor 전체 상태"})
        self.assertIn("vCenter(ks-vc01)에는 Supervisor 가 2개 있습니다", text)

    def test_operations_answer_stands_when_vcenter_fails_is_slow_or_is_not_mounted(self):
        for kw in ({"vc": VC_FAILED}, {"vc": RuntimeError("down")}, {"mounted": ("ops_query",)}):
            with self.subTest(kw=kw):
                text = call_tool(self.build(**kw), "ops_query", {"request": "Supervisor 전체 상태"})
                self.assertIn("없다고 판단하지 않음", text)
                self.assertNotIn("에도 Supervisor 가 없습니다", text)
                # A list vCenter answered it could not read is said (#852 G-27); a raised call or no vCenter says nothing.
                self.assertEqual("함께 확인하지 못했습니다" in text, kw.get("vc") is VC_FAILED, text)
        with mock.patch.dict(os.environ, {"BRCM_VKS_PRESENCE_TIMEOUT": "1"}):
            text = call_tool(self.build(slow=3.0), "ops_query", {"request": "Supervisor 전체 상태"})
        self.assertIn("없다고 판단하지 않음", text)

    def test_turned_off_or_an_answer_with_objects_asks_vcenter_nothing(self):
        with mock.patch.dict(os.environ, {"BRCM_VKS_PRESENCE": "off"}):
            call_tool(self.build(), "ops_query", {"request": "Supervisor 전체 상태"})
        self.assertEqual([c[0] for c in self.calls], ["ops_query"])
        call_tool(self.build(ops={"status": "ok", "ok": True, "reply": "Supervisor ks-sup01 상태 정상"}),
                  "ops_query", {"request": "Supervisor 전체 상태"})
        self.assertEqual([c[0] for c in self.calls], ["ops_query"])


@mock.patch.dict(os.environ, HOSTS)
class TestWithTheRealProducts(unittest.TestCase):
    """QA of #577, F7: the shapes both sides rely on, from the products' own code -- Operations' VKS answer with
    no object (product_mcp.vks) and vCenter's Supervisor list under the mark (vcenter_mcp.vks_certs)."""

    class VcClient:
        def __init__(self, items):
            self.items = items

        async def send(self, prepared):
            assert prepared.url.endswith("/api/vcenter/namespace-management/supervisors/summaries"), prepared.url
            return 200, {"items": self.items}, {}

    def build(self, items):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        from vcenter_mcp import vks_certs
        ops_tests = _load("ops_test_vks_for_presence", os.path.join(ROOT, "servers", "vcf-ops-mcp", "tests", "test_vks.py"))
        ops = ops_tests.service(ops_tests.OpsRest(objects=[], alerts=[]))
        certs = vks_certs.VksCertificates(vks_certs.Settings(base_url="https://ks-vc01.lab"), self.VcClient(items))
        m = FastMCP("t")

        @m.tool(name="ops_query")
        async def ops_query(request: str, name: str = "") -> dict:
            return await ops.query(request=request, name=name)

        @m.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = "") -> dict:
            # vCenter's query() sends the mark here first (tests/test_vks_certs.py TestTheQueryPath).
            assert vks_certs.PRESENCE_MARK in request, request
            # through lean mode's slimming, as deployed (#577 QA R2-3: it strips `used`)
            from vcenter_mcp.tools import slim_result
            self.answers.append(slim_result(await certs.supervisors()))
            return self.answers[-1]
        self.answers = []
        m.add_middleware(make_middleware({"ops_query", "vcenter_query"}))
        return m

    def test_no_supervisor_on_either_side(self):
        text = call_tool(self.build([]), "ops_query", {"request": "VKS 클러스터 상태 알려줘"})
        self.assertIn("VCF Operations(ks-ops01)에서 수집된 VKS 객체(SupervisorCluster/GuestCluster)가 0개이며, "
                      "vCenter(ks-vc01.lab)에도 Supervisor 가 없습니다.", text)

    def test_a_kind_inside_the_supervisor_from_the_real_operations_answer(self):
        # #659 G-28: the deeper kinds with the real Operations code, as the fakes above only spell them -- "에는", not "에도".
        for q, kind in (("파드 목록 보여줘", "KubernetesPod"), ("실행 안 되는 파드 있어?", "KubernetesPod"),
                        ("vSphere 네임스페이스 목록 보여줘", "NamespaceV2"), ("쿠버네티스 네임스페이스 목록", "KubernetesNamespace"),
                        ("PVC 목록 보여줘", "KubernetesPersistentVolumeClaim"), ("디플로이먼트 목록", "KubernetesDeployment")):
            with self.subTest(q=q):
                text = call_tool(self.build([]), "ops_query", {"request": q})
                self.assertIn(f"수집된 VKS 객체({kind})가 0개이고, vCenter(ks-vc01.lab)에는 Supervisor 가 없습니다.", text)
                self.assertNotIn("에도", text)

    def test_a_supervisor_operations_does_not_collect(self):
        items = [{"supervisor": "domain-c8", "info": {"name": "ks-sup01", "config_status": "RUNNING",
                                                      "kubernetes_status": "READY"}}]
        text = call_tool(self.build(items), "ops_query", {"request": "VKS 클러스터 상태 알려줘"})
        self.assertIn("vCenter(ks-vc01.lab)에는 Supervisor 가 1개 있습니다(ks-sup01 RUNNING)", text)

    @staticmethod
    def items(*states):
        return [{"supervisor": f"domain-c{i}", "info": {"name": f"ks-sup{i:02d}", "config_status": state}}
                for i, state in enumerate(states, 1)]

    def test_none_running_as_the_product_says_it(self):
        # review of #582, R582-4: the product always sends `running`, so its 0 -- not a missing key, as the fakes
        # above have it -- is what "none is RUNNING" is said from. Eleven: the names stop at ten, the count does not.
        for states in (["CONFIGURING"], ["CONFIGURING"] * 11, ["configuring", "Error"]):
            with self.subTest(states=states):
                text = call_tool(self.build(self.items(*states)), "ops_query", {"request": "VKS 클러스터 상태 알려줘"})
                self.assertIn(f"Supervisor 가 {len(states)}개 있습니다(ks-sup01 {states[0]}", text)
                self.assertIn("RUNNING 인 것이 없어", text)
                self.assertNotIn("SupervisorAdapter", text)
                self.assertEqual((self.answers[-1]["running"], self.answers[-1]["supervisor_count"]), (0, len(states)))
                self.assertEqual(len(self.answers[-1]["supervisors"]), min(10, len(states)))
                if len(states) > 5:
                    self.assertIn("ks-sup05 CONFIGURING 외 6개)", text)

    def test_one_running_among_many_and_in_small_letters(self):
        # The eleventh is past the names sent, and "running" is the same state as "RUNNING".
        for states in (["CONFIGURING"] * 10 + ["RUNNING"], ["running"], ["CONFIGURING", "Running"]):
            with self.subTest(states=states):
                text = call_tool(self.build(self.items(*states)), "ops_query", {"request": "VKS 클러스터 상태 알려줘"})
                self.assertIn("SupervisorAdapter", text)
                self.assertNotIn("RUNNING 인 것이 없어", text)
                self.assertEqual((self.answers[-1]["running"], self.answers[-1]["supervisor_count"]), (1, len(states)))


@mock.patch.dict(os.environ, HOSTS)
class TestInAFleet(unittest.TestCase):
    """Review of #582, R582-1 and R582-8: the marked call under the real fleet router. It is the gateway's own
    question, so it goes to the default vCenter whatever its words are and is not a turn of the conversation."""

    def stub(self, label, supervisors=0):
        from fastmcp import FastMCP
        from brcm_mcp import vkspresence as P
        m = FastMCP(label)
        pages = {"n": 0}

        @m.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = "") -> dict:
            self.seen.append((label, request))
            if P.PRESENCE_MARK in request:
                if supervisors == "403":
                    # vks_certs._fail: no host in a failure (R907-P1).
                    return {"error": "query_failed", "detail": "summaries HTTP 403",
                            "suggested_reply": "Supervisor 목록을 읽지 못했습니다(HTTP 403).", "used": {"source": "vks certificates"}}
                return dict(VC_TWO if supervisors else VC_NONE, vcenter=label)
            pages["n"] += 1
            return {"status": "ok", "ok": True, "reply": f"{label} 답 {pages['n']}"}

        @m.tool(name="ops_query")
        async def ops_query(request: str, name: str = "") -> dict:
            return dict(NO_PODS if "파드" in request else OPS_NONE)
        return m

    def build(self, *names):
        from fastmcp import FastMCP
        from brcm_mcp.fleet import Account, Domain, Target, make_fleet_middleware
        from brcm_mcp.handover import make_middleware
        self.seen = []
        targets = [Target(Domain("sddc-a.lab.test", "ks-m01", vcenter=Account("vc.lab.test", "u", "p")), primary=True)]
        for name in names:
            targets.append(Target(Domain("sddc-a.lab.test", name, vcenter=Account(f"{name}-vc.lab.test", "u", "p")),
                                  servers={"vcenter": self.stub(name, supervisors=2)}))
        parent = FastMCP("brcm")
        parent.mount(self.stub("primary"))
        parent.add_middleware(make_middleware({"vcenter_query", "ops_query"}))
        parent.add_middleware(make_fleet_middleware(targets))
        return parent

    def test_the_list_of_another_domain_is_still_continued_there(self):
        from brcm_mcp import vkspresence as P
        parent = self.build("ks-wld01")
        self.assertIn("[대상(target): sddc-a/ks-wld01] ks-wld01 답 1",
                      call_tool(parent, "vcenter_query", {"request": "ks-wld01의 VM 목록"}))
        # Operations is one per fleet; its "no pods" is checked against the default vCenter.
        self.assertIn("vCenter(primary)에는 Supervisor 가 없습니다", call_tool(parent, "ops_query", {"request": "ks-wld01 파드 목록"}))
        self.assertEqual(self.seen[-1], ("primary", P.PRESENCE_REQUEST))
        # R582-1: this read "primary 답 1" -- another vCenter's first page, with no tag to say so.
        text = call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"})
        self.assertIn("[대상(target): sddc-a/ks-wld01] ks-wld01 답 2", text)
        self.assertEqual([label for label, _ in self.seen], ["ks-wld01", "primary", "ks-wld01"])

    def test_the_default_domains_own_turn_still_ends_it(self):
        # Only the marked call is left out: a question the default vCenter answered is still the last turn.
        parent = self.build("ks-wld01")
        call_tool(parent, "vcenter_query", {"request": "ks-wld01의 VM 목록"})
        call_tool(parent, "ops_query", {"request": "파드 목록"})
        call_tool(parent, "vcenter_query", {"request": "호스트 목록"})
        self.assertIn("primary 답 2", call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"}))

    def test_the_requests_own_words_name_no_domain(self):
        # R582-8: "Supervisor" in PRESENCE_REQUEST is a name a domain or a vCenter may have (fleet.GENERIC_NAMES
        # has "vcenter", not this one); the sentence then named the copy with two Supervisors as the default vCenter's.
        from brcm_mcp import vkspresence as P
        from brcm_mcp.fleet import named_targets, Account, Domain, Target
        domain = Target(Domain("sddc-a.lab.test", "supervisor", vcenter=Account("supervisor-vc.lab.test", "u", "p")))
        self.assertEqual(named_targets([domain], P.PRESENCE_REQUEST), [domain])     # the words do name it
        parent = self.build("supervisor")
        text = call_tool(parent, "ops_query", {"request": "VKS 클러스터 상태"})
        self.assertIn("vCenter(primary)에도 Supervisor 가 없습니다", text)
        self.assertNotIn("대상(target)", text)
        self.assertEqual(self.seen, [("primary", P.PRESENCE_REQUEST)])


@mock.patch.dict(os.environ, HOSTS)
class TestTheDomainTheSentenceNames(unittest.TestCase):
    """#659 G-20 (#585, review R582-3): in a fleet the Supervisor count was read from the default vCenter whatever the
    sentence named -- "ks-wld01-vc 에 Supervisor 있어?" was told "…vCenter(primary)에도 Supervisor 가 없습니다" while
    ks-wld01 had two. Set up as server.compose sets it up: the targets registered (targets.configure) -- TestInAFleet
    above has none registered, the hand-over then names no domain, and its default-vCenter answers stay as they were."""

    stub = TestInAFleet.stub

    def build(self, *names, supervisors=2, bare=()):
        from fastmcp import FastMCP
        from brcm_mcp import targets as targets_mod
        from brcm_mcp.fleet import Account, Domain, Target, make_fleet_middleware
        from brcm_mcp.handover import make_middleware
        self.seen = []
        made = [Target(Domain("sddc-a.lab.test", "ks-m01", vcenter=Account("vc.lab.test", "u", "p")), primary=True)]
        made += [Target(Domain("sddc-a.lab.test", n, vcenter=Account(f"{n}-vc.lab.test", "u", "p")),
                        servers={"vcenter": self.stub(n, supervisors=supervisors)}) for n in names]
        # A domain SDDC Manager gave no vCenter account for: no copy to ask.
        made += [Target(Domain("sddc-a.lab.test", n, vcenter=Account(f"{n}-vc.lab.test", "u", "p"))) for n in bare]
        targets_mod.configure(made)
        self.addCleanup(targets_mod.configure, [])
        parent = FastMCP("brcm")
        parent.mount(self.stub("primary"))
        parent.add_middleware(make_middleware({"vcenter_query", "ops_query"}))
        parent.add_middleware(make_fleet_middleware(made))
        return parent

    def test_the_named_domains_vcenter_is_the_one_checked(self):
        from brcm_mcp import vkspresence as P
        for q, args in (("ks-wld01-vc 에 Supervisor 있어?", {}), ("ks-wld01 VKS 클러스터 상태", {}),
                        ("Supervisor 있어?", {"name": "ks-wld01"})):
            with self.subTest(q=q):
                parent = self.build("ks-wld01", "ks-wld02")
                text = call_tool(parent, "ops_query", dict(args, request=q))
                self.assertIn("vCenter(ks-wld01)에는 Supervisor 가 2개 있습니다", text)
                self.assertNotIn("vCenter(primary)", text)
                self.assertEqual(self.seen, [("ks-wld01", P.PRESENCE_REQUEST)])

    def test_a_named_domain_that_could_not_read_its_list_is_named_itself(self):
        # R907-P1: the failure named the default vCenter (VC_HOST) and its account's permission while ks-wld01 was asked.
        with mock.patch.dict(os.environ, {"VC_HOST": "ks-vc-env"}):
            for q, args in (("ks-wld01-vc 에 Supervisor 있어?", {}), ("Supervisor 있어?", {"name": "ks-wld01"})):
                with self.subTest(q=q):
                    parent = self.build("ks-wld01", "ks-wld02", supervisors="403")
                    text = call_tool(parent, "ops_query", dict(args, request=q))
                    self.assertIn("vCenter(ks-wld01-vc.lab.test)의 Supervisor 목록도 읽어 보았지만", text)
                    self.assertNotIn("ks-vc-env", text)

    def test_none_there_names_the_vcenters_that_were_not_checked(self):
        parent = self.build("ks-wld01", "ks-wld02", supervisors=0)
        text = call_tool(parent, "ops_query", {"request": "ks-wld01 에 Supervisor 있어?"})
        self.assertIn("vCenter(ks-wld01)에도 Supervisor 가 없습니다. 다른 vCenter(vc, ks-wld02-vc)는 이 확인에 들어 있지 "
                      "않습니다", text)
        # Nothing named: the default vCenter, and the domains' vCenters named as not looked at.
        text = call_tool(self.build("ks-wld01", "ks-wld02", supervisors=0), "ops_query", {"request": "VKS 클러스터 상태"})
        self.assertIn("vCenter(primary)에도 Supervisor 가 없습니다. 다른 vCenter(ks-wld01-vc, ks-wld02-vc)는", text)

    def test_two_domains_named_or_one_without_a_copy_is_the_default_said_so(self):
        from brcm_mcp import vkspresence as P
        parent = self.build("ks-wld01", "ks-wld02")
        text = call_tool(parent, "ops_query", {"request": "ks-wld01 와 ks-wld02 Supervisor 있어?"})
        self.assertIn("vCenter(primary)에도 Supervisor 가 없습니다. 다른 vCenter(ks-wld01-vc, ks-wld02-vc)는", text)
        self.assertEqual(self.seen, [("primary", P.PRESENCE_REQUEST)])
        parent = self.build("ks-wld01", bare=("ks-wld03",))
        text = call_tool(parent, "ops_query", {"request": "ks-wld03 에 Supervisor 있어?"})
        self.assertIn("vCenter(primary)에도 Supervisor 가 없습니다. 다른 vCenter(ks-wld01-vc, ks-wld03-vc)는", text)
        self.assertEqual(self.seen, [("primary", P.PRESENCE_REQUEST)])

    def test_the_domains_list_is_still_continued_after_its_check(self):
        parent = self.build("ks-wld01")
        call_tool(parent, "vcenter_query", {"request": "ks-wld01의 VM 목록"})
        call_tool(parent, "ops_query", {"request": "ks-wld01 파드 목록"})
        self.assertEqual(self.seen[-1][0], "ks-wld01")
        self.assertIn("[대상(target): sddc-a/ks-wld01] ks-wld01 답 2", call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"}))

    def test_two_domains_of_one_vcenter_are_that_vcenter(self):
        # R761-5: two domains on one vCenter appliance (fleet.same_appliance) named by that vCenter are one to check.
        from brcm_mcp import vkspresence as P
        from brcm_mcp.fleet import Account, Domain, Target
        bare = Target(Domain("sddc-a.lab.test", "ks-wld01", vcenter=Account("shared-vc.lab.test", "u", "p")))
        copy = Target(Domain("sddc-a.lab.test", "ks-wld02", vcenter=Account("shared-vc.lab.test", "u", "p")),
                      servers={"vcenter": object()})
        self.assertEqual(P.request_args([bare, copy], "shared-vc 에 Supervisor 있어?"),
                         {"request": P.PRESENCE_REQUEST, "name": "sddc-a/ks-wld02"})

    def test_without_a_fleet_the_call_and_the_sentence_are_as_before(self):
        from brcm_mcp import vkspresence as P
        self.assertEqual(P.request_args([], "ks-wld01 에 Supervisor 있어?"), {"request": P.PRESENCE_REQUEST})
        self.assertIn(WHOLE_NONE.split(" 다른")[0] + " 다른 vCenter 는 이 확인에",
                      P.merge(OPS_NONE, VC_NONE, "SupervisorCluster/GuestCluster")["suggested_reply"])


if __name__ == "__main__":
    unittest.main()
