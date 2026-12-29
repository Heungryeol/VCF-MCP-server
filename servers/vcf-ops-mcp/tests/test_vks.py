"""VKS·Supervisor 질문(vks.py)을 ops_query 한 번으로 답하는지.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vks

스펙은 저장소의 specs/vcf-ops.json(실제 Operations 스펙). REST 대역의 객체·키·값은 159 랩
(VCF 9.1.1)의 `brcm-setup ops-probe --adapter SupervisorAdapter` (2026-10-16) 에서 본 것이다.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import vks                               # noqa: E402
from product_mcp.config import Config                     # noqa: E402
from product_mcp.spec_index import ApiIndex               # noqa: E402
from product_mcp.tools import ToolService, wire_len       # noqa: E402

SPEC_PATH = os.path.join(os.path.dirname(__file__), "..", "specs", "vcf-ops.json")
_INDEX = None


def index():
    global _INDEX
    if _INDEX is None:
        _INDEX = ApiIndex()
        with open(SPEC_PATH, encoding="utf-8") as fh:
            _INDEX.add_spec(json.load(fh), "vcf-ops")
    return _INDEX


def obj(i, name, kind, adapter="SupervisorAdapter", health="GREEN", gone=False):
    return {"identifier": i, "resourceHealth": "GREY" if gone else health,
            "resourceKey": {"name": name, "adapterKindKey": adapter, "resourceKindKey": kind},
            "resourceStatusStates": [{"resourceState": "NOT_EXISTING" if gone else "STARTED"}]}


OBJECTS = [
    obj("sup", "ks-sup01", "SupervisorCluster"),
    obj("vsup", "ks-sup01", "SupervisorCluster", adapter="VMWARE"),
    obj("vsup-old", "ks-sup01", "SupervisorCluster", adapter="VMWARE", gone=True),
    obj("g1", "pais-c0965260", "GuestCluster"), obj("g2", "kubernetes-cluster-2zt4", "GuestCluster", health="YELLOW"),
    obj("n1", "esx10.rainbow.lab", "KubernetesNode"), obj("n2", "423c8ee791df214a01895a643bacd3ab", "KubernetesNode"),
    obj("ns1", "svc-velero-hkhu7", "KubernetesNamespace"), obj("ns2", "pais-ns-267w9", "KubernetesNamespace"),
    obj("p1", "harbor-database-0", "KubernetesPod"), obj("p2", "pais-ingress-85f689fbwhh7j", "KubernetesPod"),
    obj("p3", "pais-rex-idx-29863500dvxxm", "KubernetesPod", gone=True),
    obj("p4", "pais-rex-idx-29861380qldfd", "KubernetesPod", gone=True),
    obj("p5", "pais-agent-ses-298599b2hmg", "KubernetesPod"),
    obj("d1", "pais-prometheus-server-c0965260", "KubernetesDeployment"),
    obj("d2", "storage-quota-webhook", "KubernetesDeployment"),
    obj("ss1", "harbor-database", "KubernetesStatefulset"),
    obj("c1", "nginx", "KubernetesContainer"), obj("c2", "delete-expired-sessions", "KubernetesContainer"),
    obj("vns1", "pais-ns-267w9", "NamespaceV2", adapter="VMWARE"),
    obj("vns2", "svc-tkg-emi02", "NamespaceV2", adapter="VMWARE", health="YELLOW"),
    obj("v1", "pais-c0965260-9bxnb-gwtzr-54548fe6", "KubernetesPersistentVolumeClaim"),
    obj("v2", "kubernetes-cluster-2zt4-np-s3v-fa96cb5b", "KubernetesPersistentVolumeClaim"),
    obj("s1", "velero.vsphere.vmware.com", "VeleroSupervisorService"),
    obj("s2", "tkg.vsphere.vmware.com", "TKGSupervisorService"),
    obj("ps", "Supervisor Services", "ParentSupervisorService"),
]
# 랩에서는 정의가 "CPU|Usage"·"Summary|Status" 인데 값은 소문자로 왔다 -- 대역도 그렇게 답한다.
STATS = {
    "sup": {"Summary|NodeCount": 7, "Summary|NodesDown": 0, "Summary|KubeletsDown": 0, "Summary|NamespaceCount": 36,
            "Summary|PodCount": 139, "Summary|NumberOfPodsNotRunning": 0, "CPU|UsagePercent": 12.34,
            "Memory|UsagePercent": 30.0},
    "g1": {"Summary|NodeCount": 0, "Summary|PodCount": 0, "Summary|NodesDown": 0, "Summary|NumberOfPodsNotRunning": 0},
    "g2": {"Summary|NodeCount": 4, "Summary|PodCount": 40, "Summary|NodesDown": 1, "Summary|NumberOfPodsNotRunning": 2},
    "n1": {"Summary|NumberOfPods": 5, "Summary|NumberOfPodsNotRunning": 0},
    "n2": {"Summary|NumberOfPods": 30, "Summary|NumberOfPodsNotRunning": 2, "ETCDMetrics|HasLeader": 1,
           "ETCDMetrics|IsLeader": 1, "ETCDMetrics|MVCCDBUsage": 42.5},
    "ns1": {"Summary|PodCount": 4, "Summary|NumberOfPodsNotRunning": 0, "Summary|DeploymentCount": 2},
    "ns2": {"Summary|PodCount": 60, "Summary|NumberOfPodsNotRunning": 3, "Summary|DeploymentCount": 20},
    "p1": {"Summary|RestartCount": 0}, "p2": {"Summary|RestartCount": 14},
    "c1": {"Summary|RestartCount": 0, "Memory|OutOfMemory": 0}, "c2": {"Summary|RestartCount": 3, "Memory|OutOfMemory": 2},
    "d1": {"Summary|NumberOfPods": 1, "Summary|NumberOfPodsNotRunning": 0, "Status|AvailableReplicas": 0,
           "Status|Replicas": 1},
    "d2": {"Summary|NumberOfPods": 2, "Summary|NumberOfPodsNotRunning": 0, "Status|AvailableReplicas": 2,
           "Status|Replicas": 2},
    "ss1": {"Summary|NumberOfPods": 1, "Summary|NumberOfPodsNotRunning": 1},
    "vns1": {"summary|total_number_vks_clusters": 1, "summary|total_number_pods": 12, "summary|total_number_vms": 3},
    "v1": {"Volume|UsagePercent": 91.5},
    "ps": {"Summary|NotReadySupervisorServices": 1},
}
PROPS = {
    "sup": {"summary|Distribution": "TKGs", "CertificateSummaryPropGroup|NumberOfDaysToExpire": "348.0"},
    "vsup": {"summary|config_status": "REMOVING", "summary|kubernetes_status": "WARNING"},
    "vsup-old": {"summary|config_status": "RUNNING", "summary|kubernetes_status": "READY"},
    "g1": {"Status|AddonsReconciled": "True"},
    "g2": {"Status|AddonsReconciled": "False", "Status|Available": "False"},
    "n1": {"Status|Status": "true", "Summary|KubeletVersion": "v1.34.5-sph-c8d5566"},
    "n2": {"Status|Status": "false", "Status|DiskPressure": "true"},
    "p1": {"summary|Status": "Running", "Summary|Ready": "1.0"},
    "p2": {"summary|Status": "CrashLoopBackOff", "Summary|Ready": "0.0"},
    # phase 는 Running 이어도 컨테이너가 CrashLoopBackOff 면 Ready 0 이다(QA M6).
    "p5": {"summary|Status": "Running", "Summary|Ready": "0.0"},
    "v1": {"summary|Status": "Bound", "Summary|StorageClass": "vsan-esa-auto-raid-policy", "Summary|StorageRequest": "20.0"},
    "v2": {"summary|Status": "Pending"},
    "s1": {"summary|version": "1.9.0-embedded", "summary|Status": "ReconcileSucceeded"},
    "s2": {"summary|version": "3.7.0-embedded", "summary|Status": "ReconcileSucceeded"},
}
PARENTS = {"sup": [obj("vsup", "ks-sup01", "SupervisorCluster", adapter="VMWARE"),
                   obj("w", "Supervisor World", "SupervisorWorld")],
           "g1": [obj("nsv", "pais-ns-267w9", "NamespaceV2", adapter="VMWARE"), obj("sup", "ks-sup01", "SupervisorCluster")],
           "g2": [obj("nsv2", "ks-vks-ns", "NamespaceV2", adapter="VMWARE")]}
ALERTS = [{"alertId": "a1", "resourceId": "sup", "alertLevel": "IMMEDIATE", "startTimeUTC": 2,
           "alertDefinitionName": "Objects are not receiving data from adapter instance"},
          {"alertId": "a2", "resourceId": "g2", "alertLevel": "CRITICAL", "startTimeUTC": 1,
           "alertDefinitionName": "VKS Cluster Not Heathy"}]


def _lower(d):
    return {k.lower(): v for k, v in d.items()}


class OpsRest:
    """URL 로 답하는 Operations 대역. fail 이면 그 경로가 HTTP 500."""

    def __init__(self, objects=None, alerts=None, fail="", vc_alerts=None, stats=None):
        self.objects = OBJECTS if objects is None else objects
        self.alerts = ALERTS if alerts is None else alerts
        self.vc_alerts = vc_alerts or []
        self.stats = STATS if stats is None else stats
        self.fail, self.sent = fail, []

    async def send(self, prepared):
        self.sent.append(prepared)
        url, q, body = prepared.url, prepared.query or {}, prepared.body or {}
        if self.fail and self.fail in url:
            return 500, {"message": "internal"}, {}
        if url.endswith("/api/resources") and prepared.method == "GET":
            kinds, ids = q.get("resourceKind"), q.get("resourceId")
            kinds = [kinds] if isinstance(kinds, str) else kinds
            ids = [ids] if isinstance(ids, str) else ids
            rows = [o for o in self.objects
                    if (not q.get("adapterKind") or o["resourceKey"]["adapterKindKey"] == q["adapterKind"])
                    and (not kinds or o["resourceKey"]["resourceKindKey"] in kinds)
                    and (not ids or o["identifier"] in ids)]
            return 200, {"resourceList": rows, "pageInfo": {"totalCount": len(rows)}}, {}
        if url.endswith("/relationships/parents"):
            rid = url.split("/api/resources/")[1].split("/")[0]
            return 200, {"resourceList": PARENTS.get(rid, [])}, {}
        if url.endswith("/stats/latest/query"):
            want = {k.lower() for k in body["statKey"]}
            vals = []
            for rid in body["resourceId"]:
                stats = [{"statKey": {"key": k.lower()}, "data": [v]} for k, v in self.stats.get(rid, {}).items()
                         if k.lower() in want]
                vals.append({"resourceId": rid, "stat-list": {"stat": stats}})
            return 200, {"values": vals}, {}
        if url.endswith("/properties/latest/query"):
            # 정의 표기("Summary|Status")와 값 표기("summary|Status")가 다르다: 요청에 그 표기가 있어야 답한다.
            keys = set(body["propertyKeys"])
            vals = []
            for rid in body["resourceIds"]:
                items = [{"statKey": k, "values": [v]} for k, v in PROPS.get(rid, {}).items() if k in keys]
                vals.append({"resourceId": rid, "property-contents": {"property-content": items}})
            return 200, {"values": vals}, {}
        if url.endswith("/alerts/query"):
            if body["resource-query"]["adapterKind"] == ["VMWARE"]:
                assert set(body["resource-query"]["resourceKind"]) == {"Pod", "NamespaceV2", "SupervisorCluster"}
                return 200, {"alerts": self.vc_alerts}, {}
            assert body["resource-query"]["adapterKind"] == ["SupervisorAdapter"]
            return 200, {"alerts": self.alerts}, {}
        return 404, {}, {}

    async def health(self):
        return {"reachable": True}


def service(rest=None, cap=2800):
    config = Config(api_host="ops.lab", api_user="u", api_password="p", max_response_chars=cap)
    return ToolService(config, index(), rest or OpsRest())


def ask(svc, sentence, name=""):
    return asyncio.run(svc.query(request=sentence, name=name))


class TestWhichSentences(unittest.TestCase):
    def test_vks_and_supervisor_questions_are_asked_here(self):
        for q in ("VKS 클러스터 상태 알려줘", "Supervisor 상태", "슈퍼바이저 노드 상태", "쿠버네티스 네임스페이스별 파드",
                  "실행 안 되는 파드 있어?", "재시작 많은 pod 보여줘", "VKS PVC 사용률", "Supervisor 서비스 상태",
                  "VKS 알림 있어?", "tanzu kubernetes cluster health"):
            with self.subTest(q=q):
                self.assertTrue(vks.asks(q))

    def test_how_to_certificates_and_other_routes_go_elsewhere(self):
        for q in ("VKS 클러스터 업그레이드 방법", "VKS 클러스터 설치 절차", "Supervisor 인증서 만료일",
                  "esx08 CPU 사용률", "vSAN 성능 지표 보여줘", "가장 심각한 알림",
                  # QA M3: chargeback, rankings, vSAN, HA and snapshots had their own routes.
                  "namespace 별 비용", "파드 CPU 사용률 상위 5개", "VKS 클러스터 CPU 사용률 top 5",
                  "supervisor 의 vSAN 사용량", "Supervisor 클러스터 HA 상태", "VKS 노드 VM 스냅샷 있어?"):
            with self.subTest(q=q):
                self.assertFalse(vks.asks(q))
        # An object's metric goes to the metric route.
        self.assertFalse(vks.asks("pais-ns-267w9 네임스페이스 CPU", "pais-ns-267w9"))

    def test_participles_are_not_change_requests(self):
        # QA M2: "설치된", "생성된" read as install/create and fell to the generic search.
        for q in ("설치된 Supervisor 서비스 목록", "생성된 네임스페이스 목록"):
            with self.subTest(q=q):
                self.assertTrue(vks.asks(q))
                self.assertFalse(vks.unsupported(q))

    def test_a_change_request_is_declined_as_read_only(self):
        for q in ("VKS 클러스터 삭제해줘", "vSphere 네임스페이스 생성해줘"):
            with self.subTest(q=q):
                out = ask(service(), q)
                self.assertEqual(out["error"], "read_only")
                self.assertIn("읽기 전용", out["suggested_reply"])

    def test_trends_causes_logs_and_changes_are_said_unsupported_not_searched(self):
        for q in ("파드가 재시작되는 원인", "Supervisor CPU 지난 일주일 추이", "VKS 파드 로그 보여줘",
                  "최근 1시간 파드 재시작"):
            with self.subTest(q=q):
                self.assertTrue(vks.asks(q))
                out = ask(service(), q)
                self.assertEqual(out["error"], "not_supported")
                self.assertIn("지원 안 함", out["suggested_reply"])

    def test_the_view_comes_from_the_words(self):
        cases = {"VKS 클러스터 상태": "overview", "Supervisor 노드 Ready 상태": "nodes",
                 "VKS 클러스터 노드 다운": "overview", "네임스페이스별 파드 수": "namespaces",
                 "TKG cluster node count": "overview", "쿠버네티스 클러스터 노드 상태": "overview",
                 "vSphere 네임스페이스 목록": "vsphere_ns",
                 "네임스페이스 안 실행 안 되는 파드": "pods",
                 "Supervisor 네임스페이스 목록": "namespaces", "재시작 많은 파드": "pods", "PVC 사용률": "pvc",
                 "Supervisor 서비스 상태": "services", "VKS 알림": "alerts"}
        for q, v in cases.items():
            with self.subTest(q=q):
                self.assertEqual(vks.view(q), v)


class FakeKB:
    """vcenter_mcp.kb.KnowledgeBase 의 쓰는 부분만. 랩 KB 묶음(kb/vcenter)에 있는 문서 id·제목."""

    class S:
        def __init__(self, kb_id, title, heading):
            self.kb_id, self.title, self.heading = kb_id, title, heading

    def __init__(self, ids=None):
        docs = {"vcf91-troubleshooting-failures-in-supervisor-services-pod-image-pu":
                "Troubleshooting Failures in Supervisor Services Pod Image Pulls (p.7460)",
                "vcf91-troubleshooting-core-supervisor-issues": "Troubleshooting Core Supervisor Issues (p.7455)",
                "vcf91-vsphere-supervisor-monitoring": "Enabling Monitoring for vSphere Supervisor (p.4546)",
                "vcf91-troubleshooting-vsphere-supervisor": "Troubleshooting vSphere Supervisor (p.7070)",
                "kb-415800": "VMware vSphere Kubernetes Service (VKS)"}
        docs = {k: v for k, v in docs.items() if ids is None or k in ids}
        self.sections = [self.S(k, "VMware Cloud Foundation (VCF) Known Issues" if k.startswith("kb-") else k, v)
                         for k, v in docs.items()]
        self._by_id = {s.kb_id: [i] for i, s in enumerate(self.sections)}
        self.queries = []

    def search(self, request, limit=3):
        self.queries.append(request)
        return [(s, 20.0) for s in self.sections]

    def answer(self, request, limit=2, max_chars=0, **kw):
        self.queries.append(request)
        if "Supervisor" not in request:
            return None
        return {"status": 200, "ok": True, "source": "kb", "data": [{"kb_id": self.sections[0].kb_id,
                "excerpt": "Most of the Supervisor Services run as vSphere Pods."}],
                "used": {"source": "knowledge-base"}, "note": "Documentation held on this server.",
                "_continue": {"kb_id": "x"}, "_article": "x"}


class TestRelatedDocuments(unittest.TestCase):
    def tearDown(self):
        vks._KB_OBJ = None

    def test_a_failed_service_gets_the_pinned_troubleshooting_document(self):
        # Not "Pod Image Pulls": nothing ties a ReconcileFailed service to image pulls (BACKLOG #85).
        vks._KB_OBJ = FakeKB()
        reply = ask(service(), "Supervisor 서비스 상태")["reply"]
        head = reply.split("\n\n")[0]
        self.assertIn("관련 문서(related docs, 적재된 KB 에서)", head)
        self.assertIn("'Troubleshooting vSphere Supervisor'", head)
        self.assertNotIn("Pod Image Pulls", head)
        self.assertNotIn("(p.7070)", head)

    def test_a_vks_upgrade_question_takes_the_upgrade_kb_when_the_bundle_has_it(self):
        kb = FakeKB()
        kb.sections.append(kb.S("kb-455622", "How to Upgrade the vSphere Kubernetes Service (VKS) Version",
                                "How to Upgrade the vSphere Kubernetes Service (VKS) Version"))
        kb._by_id["kb-455622"] = [len(kb.sections) - 1]
        vks._KB_OBJ = kb
        vks.docs_answer(service(), "VKS 클러스터 업그레이드 방법 문서")
        self.assertTrue(kb.queries[-1].startswith("How to Upgrade the vSphere Kubernetes Service"), kb.queries)
        # Certificate or node-OS work is not the VKS service upgrade (QA on 16965e8).
        for q in ("VKS 클러스터 인증서 업그레이드 방법", "VKS 클러스터 노드 OS 업그레이드 문서"):
            with self.subTest(q=q):
                vks.docs_answer(service(), q)
                self.assertFalse(kb.queries[-1].startswith("How to Upgrade"), kb.queries[-1])

    def test_the_stale_collection_warning_points_at_supervisor_monitoring(self):
        vks._KB_OBJ = FakeKB()
        head = ask(service(), "Supervisor 노드 상태")["reply"].split("\n\n")[0]
        self.assertIn("Enabling Monitoring for vSphere Supervisor", head)

    def test_healthy_answers_carry_no_documents(self):
        vks._KB_OBJ = FakeKB()
        objs = [o for o in OBJECTS if o["identifier"] not in ("n2",)]
        reply = ask(service(OpsRest(objects=objs, alerts=[])), "Supervisor 노드 상태")["reply"]
        self.assertNotIn("관련 문서", reply)

    def test_a_document_answer_offers_no_follow_up_call(self):
        # "나머지 보여줘" 를 권하면 다음 질문은 Ops 로 가서 "한 번에 끝남" 으로 막힌다(QA 2026-10-17).
        # 대신 이 모듈이 답하는 지금 상태 질문만 권한다(#492, 159 11-11).
        # Instead only this module's own state questions are offered (#492, 159 11-11).
        from product_mcp import vks as v
        v._KB_OBJ = FakeKB()
        out = v.docs_answer(service(), "Troubleshooting Supervisor 문서 보여줘")
        for k in ("more", "note", "_continue", "_article"):
            self.assertNotIn(k, out)
        for line in out["next"]:
            with self.subTest(line=line):
                self.assertNotRegex(line, r"나머지|요약해줘|KB \d+")
                self.assertTrue(v.asks(line) and v.docs_answer(service(), line) is None, line)

    def test_a_certificate_replacement_question_gets_the_replacement_kb(self):
        from product_mcp import vks as v
        kb = FakeKB()
        kb.sections.append(kb.S("kb-322994", "Replace vSphere Supervisor (Previously known as vSphere with Tanzu) "
                                "Certificates", "Replace vSphere Supervisor Certificates"))
        kb._by_id["kb-322994"] = [len(kb.sections) - 1]
        v._KB_OBJ = kb
        v.docs_answer(service(), "Supervisor 인증서 교체 방법")
        self.assertTrue(kb.queries[-1].startswith("Replace vSphere Supervisor Certificates"), kb.queries)

    def test_a_vks_cluster_certificate_replacement_gets_the_vks_kb_not_the_supervisor_one(self):
        # 관리자 2026-11-12: "VKS 클러스터 인증서 교체 방법" 이 vCenter Machine SSL 교체 KB(344924)로 답했다 --
        # VKS 클러스터 인증서는 Supervisor 의 certmgr(322994)가 아니라 KB 323453 이 바꾼다.
        # Admin, 2026-11-12: a VKS cluster's certificates are KB 323453's, not the Supervisor's certmgr (322994).
        from product_mcp import vks as v
        kb = FakeKB()
        for doc, title in (("kb-322994", "certmgr Usage Guide"),
                           ("kb-323453", "Replace VKS Cluster (Previously known as vSphere with Tanzu Guest Cluster) "
                                         "Certificates")):
            kb.sections.append(kb.S(doc, title, title))
            kb._by_id[doc] = [len(kb.sections) - 1]
        v._KB_OBJ = kb
        for q in ("VKS 클러스터 인증서 교체 방법", "VKS 인증서 교체 방법", "게스트 클러스터 인증서 교체 절차",
                  "TKC certificate replace 방법"):
            with self.subTest(q=q):
                v.docs_answer(service(), q)
                self.assertTrue(kb.queries[-1].startswith("Replace VKS Cluster"), kb.queries[-1])
        for q in ("Supervisor 인증서 교체 방법", "슈퍼바이저 VKS 인증서 교체 방법"):
            with self.subTest(q=q):
                v.docs_answer(service(), q)
                self.assertTrue(kb.queries[-1].startswith("certmgr Usage Guide"), kb.queries[-1])
        # Without 323453 in the bundle the Supervisor KB stays the pick.
        del kb._by_id["kb-323453"]
        v.docs_answer(service(), "VKS 클러스터 인증서 교체 방법")
        self.assertTrue(kb.queries[-1].startswith("certmgr Usage Guide"), kb.queries[-1])

    def test_a_document_missing_from_the_bundle_is_not_named(self):
        # 묶음에 없는 문서는 이름도 대지 않는다 -- 엉뚱한 KB 보다 없는 게 낫다.
        vks._KB_OBJ = FakeKB(ids=())
        self.assertNotIn("관련 문서", ask(service(), "Supervisor 서비스 상태")["reply"])
        vks._KB_OBJ = False                     # vcenter_mcp 가 없는 Ops 단독
        self.assertNotIn("관련 문서", ask(service(), "Supervisor 서비스 상태")["reply"])

    def test_a_vks_document_question_is_answered_from_the_loaded_kb(self):
        # 랩: vCenter 가 "Supervisor" 문장을 문서 검색 전에 거절하고, Ops 문서 게이트는 vCenter 를 가리켰다.
        vks._KB_OBJ = FakeKB()
        out = ask(service(), "Troubleshooting Failures in Supervisor Services Pod Image Pulls 문서 보여줘")
        self.assertEqual(out["source"], "kb")
        self.assertIn("via ops_query VKS", out["used"]["source"])
        self.assertNotIn("_continue", out)
        # 인증서 만료일은 문서 질문이 아니다(Fleet 인증서 경로).
        self.assertIsNone(vks.docs_answer(service(), "Supervisor 인증서 만료일"))
        # KB 가 없으면 평소 경로(문서 게이트)로.
        vks._KB_OBJ = False
        self.assertIsNone(vks.docs_answer(service(), "Troubleshooting vSphere Supervisor 문서 보여줘"))

    def test_why_documents_are_missing_is_in_used(self):
        vks._KB_OBJ = None
        old = os.environ.pop("VC_KB_SOURCE", None)
        try:
            out = ask(service(), "Supervisor 서비스 상태")
        finally:
            if old is not None:
                os.environ["VC_KB_SOURCE"] = old
        self.assertEqual(out["used"]["docs"], "off: VC_KB_SOURCE empty")

    def test_a_broadcom_kb_is_named_by_its_number(self):
        vks._KB_OBJ = FakeKB(ids=("kb-415800",))
        head = ask(service(), "Supervisor 서비스 상태")["reply"].split("\n\n")[0]
        self.assertIn("KB 415800 VMware Cloud Foundation (VCF) Known Issues > VMware vSphere Kubernetes Service (VKS)", head)


class TestHundredQuestionRun(unittest.TestCase):
    """2026-10-17: 100 operator questions; what went to the wrong table."""

    def test_control_plane_vms_are_the_node_table(self):
        self.assertEqual(vks.view("Supervisor 제어 VM 상태"), "nodes")
        self.assertEqual(vks.view("Supervisor control plane 상태"), "nodes")

    def test_etcd_adds_its_columns(self):
        reply = ask(service(), "Supervisor ETCD 상태")["reply"]
        self.assertIn("etcd DB 사용(MVCC)", reply)
        self.assertIn("42.5", reply)
        self.assertNotIn("etcd DB", ask(service(), "Supervisor 노드 상태")["reply"])

    def test_workloads_show_replicas_and_the_short_ones_first(self):
        self.assertTrue(vks.asks("StatefulSet 상태 보여줘"))
        self.assertEqual(vks.view("Deployment 가용 replica 부족한 것"), "workloads")
        reply = ask(service(), "StatefulSet 상태 보여줘")["reply"]
        self.assertIn("워크로드(StatefulSet) 1개", reply)
        self.assertNotIn("storage-quota-webhook", reply)
        reply = ask(service(), "Deployment 가용 replica 부족한 것")["reply"]
        table = reply.split("\n\n", 1)[1]
        self.assertLess(table.index("pais-prometheus-server"), table.index("storage-quota-webhook"))
        self.assertIn("0/1", reply)

    def test_oom_is_counted_on_containers(self):
        reply = ask(service(), "Supervisor 컨테이너 OOM 있어?")["reply"]
        self.assertIn("메모리 부족 종료(OOM) 1회 이상 1개", reply)
        self.assertIn("delete-expired-sessions", reply)

    def test_vks_namespaces_are_the_vsphere_namespaces(self):
        # A 의 Playground(2026-10-19): "VKS 네임스페이스 목록" 이 개요로 갔다.
        self.assertEqual(vks.view("VKS 네임스페이스 목록"), "vsphere_ns")
        self.assertEqual(vks.view("vSphere 네임스페이스 목록"), "vsphere_ns")
        self.assertEqual(vks.view("네임스페이스별 파드 수"), "namespaces")

    def test_a_name_does_not_turn_the_others_into_gone_objects(self):
        # 랩: "pais-ns-267w9 네임스페이스 상태" -> "1개 (없어진 객체 35개 제외)".
        reply = ask(service(), "pais-ns-267w9 네임스페이스 상태", name="pais-ns-267w9")["reply"]
        self.assertIn("1개", reply)
        self.assertNotIn("없어진 객체", reply)

    def test_etcd_columns_are_dashes_on_esxi_nodes(self):
        reply = ask(service(), "Supervisor ETCD 상태")["reply"]
        row = next(l for l in reply.splitlines() if l.startswith("| esx10.rainbow.lab"))
        self.assertTrue(row.rstrip(" |").endswith("- | - | - | -"), row)

    @unittest.skipUnless(importlib.util.find_spec("vcenter_mcp"), "shape_excerpt lives in vcenter_mcp.kb (Ops-standalone env has none; #362)")
    def test_kb_code_line_marks_do_not_leak_into_a_document_answer(self):
        # 159 100문 #37: "\u0004+-----" 가 발췌 첫 줄에 그대로 나왔다(개발자 A: shape_excerpt 를 거칠 것).
        # vcenter_mcp 가 없는 Ops 단독 환경에서는 shape_excerpt 도 없어 그대로 나가는 것이 맞다(vks.py 주석) -- 건너뛴다.
        class KB(FakeKB):
            def answer(self, request, limit=2, max_chars=0, **kw):
                return {"ok": True, "source": "kb", "used": {},
                        "data": [{"kb_id": "kb-322994", "excerpt": "Run:\n\u0004kubectl get pods\n\u0004kubectl get nodes"}]}
        vks._KB_OBJ = KB()
        try:
            out = vks.docs_answer(service(), "Supervisor 인증서 교체 방법")
        finally:
            vks._KB_OBJ = None
        text = out["data"][0]["excerpt"]
        self.assertNotIn("\u0004", text)
        self.assertIn("kubectl get pods", text)

    def test_a_vks_document_question_prefers_the_supervisor_documents(self):
        class KB(FakeKB):
            def search(self, request, limit=3):
                ops_doc = self.S("vcf91-upgrading-vcf-operations", "vcf91-upgrading-vcf-operations",
                                 "Upgrading to VCF Operations 9.1 (p.2540)")
                return [(ops_doc, 30.0)] + [(s, 20.0) for s in self.sections]

            def answer(self, request, limit=2, max_chars=0, **kw):
                self.queries.append(request)
                return {"ok": True, "source": "kb", "data": [{"kb_id": "x"}], "used": {}}
        kb = KB()
        vks._KB_OBJ = kb
        try:
            ask(service(), "VKS 클러스터 업그레이드 방법 문서")
        finally:
            vks._KB_OBJ = None
        self.assertTrue(kb.queries[-1].startswith("Troubleshooting Failures in Supervisor Services Pod Image Pulls"),
                        kb.queries)

    def test_namespace_limits_are_shown_when_asked(self):
        PROPS["ns1"] = {"CPU|resourceRequests": "0.4", "CPU|resourceLimits": "1.6"}
        try:
            reply = ask(service(), "Supervisor 네임스페이스 리소스 제한")["reply"]
        finally:
            del PROPS["ns1"]
        self.assertIn("0.4/1.6", reply)
        self.assertIn("단위 표기 없음", reply)

    def test_version_and_usage_say_what_operations_does_not_have(self):
        reply = ask(service(), "VKS 클러스터 버전")["reply"]
        self.assertIn("Kubernetes 버전 값은 이 Operations 에 없음", reply)
        stats = {k: v for k, v in STATS.items()}
        stats["sup"] = {k: v for k, v in STATS["sup"].items() if "Percent" not in k}
        reply = ask(service(OpsRest(stats=stats)), "Supervisor CPU 사용률")["reply"]
        self.assertIn("CPU·메모리 사용률 값 없음", reply)


class TestAnswers(unittest.TestCase):
    def test_overview_says_supervisor_clusters_alerts_and_stale_collection_in_one_call(self):
        out = ask(service(), "VKS 클러스터 상태 알려줘")
        self.assertTrue(out["ok"], out)
        reply = out["reply"]
        self.assertIn("**Supervisor ks-sup01 — 상태 정상(GREEN)**", reply)
        self.assertIn("노드 7(다운 0, kubelet 다운 0)", reply)
        # The fake's Supervisor counts 0 not running while its node n2 counts 2: both are said (159 11-19).
        self.assertIn("파드 139(실행 안 됨: Supervisor 집계 0, 노드별 합 2 -- 파드 하나하나는 '실행 안 되는 파드 있어?')", reply)
        self.assertIn("인증서 348일 남음", reply)
        # vCenter 쪽 구성 상태(랩: REMOVING/WARNING). 없어진 같은 이름 객체의 값은 쓰지 않는다.
        self.assertIn("REMOVING/WARNING", reply)
        self.assertNotIn("RUNNING/READY", reply)
        self.assertIn("pais-ns-267w9", reply)                 # vSphere 네임스페이스는 부모 관계에서
        self.assertIn("수집 경고", reply)
        self.assertIn("VKS Cluster Not Heathy", reply)
        self.assertLessEqual(wire_len(out), 2800)

    def test_zero_nodes_in_a_vks_cluster_is_not_called_no_nodes(self):
        # #497: 0 은 Supervisor 통합의 값이고, 클러스터 안은 Kubernetes 통합이 수집한다 -- 그 계정을 찾지 못하면 "미수집" 이고
        # 표의 칸은 0 이 아니라 "-" 다(test_vks_zero_497 이 159 의 모양으로 본다).
        # #497: the 0 is the Supervisor integration's; the inside is the Kubernetes integration's to collect. With no
        # such account found the cluster reads "not collected" and its cells are "-", not 0 (test_vks_zero_497).
        reply = ask(service(), "VKS 클러스터 상태")["reply"]
        self.assertIn("pais-c0965260: 노드·파드 수 미수집(not collected) -- Supervisor 통합의 값은 0", reply)
        self.assertIn("| pais-c0965260 | pais-ns-267w9 | 정상(GREEN) | - | True | - (-) | - (-) | 0 |", reply)
        self.assertNotIn("kubernetes-cluster-2zt4: 노드·파드 수", reply)

    def test_pods_that_no_longer_exist_are_not_counted(self):
        # 랩: KubernetesPod 1,128개 중 139개만 있다.
        reply = ask(service(), "실행 안 되는 파드 있어?")["reply"]
        self.assertIn("파드(pods) 3개(Operations 객체 5개 중 지금 있는 것; 없어진 파드 2개 제외)", reply)
        self.assertIn("CrashLoopBackOff", reply)
        self.assertIn("pais-agent-ses-298599b2hmg", reply)    # Running 이지만 Ready 0
        self.assertNotIn("harbor-database-0", reply)          # Running
        self.assertNotIn("29863500dvxxm", reply)              # 없어진 파드

    def test_restarts_are_sorted_and_zero_is_left_out(self):
        reply = ask(service(), "재시작 많은 pod 보여줘")["reply"]
        self.assertIn("파드(pod) 단위(Operations 누적값), 1회 이상 1개", reply)
        self.assertIn("재시작 값이 없는 파드 1개는 세지 않음", reply)
        self.assertIn("14", reply)
        self.assertNotIn("harbor-database-0", reply)

    def test_restarts_fall_back_to_containers_when_pods_have_no_value(self):
        # 랩: Summary|RestartCount 값은 KubernetesContainer 에서만 보였다.
        stats = {k: v for k, v in STATS.items() if k not in ("p1", "p2")}
        reply = ask(service(OpsRest(stats=stats)), "재시작 많은 파드")["reply"]
        self.assertIn("컨테이너(container) 단위", reply)
        self.assertIn("delete-expired-sessions", reply)
        self.assertNotIn("| nginx |", reply)
        # 값이 하나도 없으면 "0개" 가 아니라 판단할 수 없다고.
        reply = ask(service(OpsRest(stats={})), "재시작 많은 파드")["reply"]
        self.assertIn("판단할 수 없음", reply)

    def test_a_missing_ready_value_is_not_counted_as_not_ready(self):
        props = dict(PROPS)
        objs = OBJECTS + [obj("n3", "423ca9eef8e78438b80e43600029cafc", "KubernetesNode")]
        reply = ask(service(OpsRest(objects=objs)), "Supervisor 노드 상태")["reply"]
        self.assertIn("Ready 아님 1개, Ready 값 없음 1개", reply)
        self.assertEqual(props, PROPS)

    def test_no_pod_objects_is_not_no_problem(self):
        objs = [o for o in OBJECTS if o["resourceKey"]["resourceKindKey"] != "KubernetesPod"]
        out = ask(service(OpsRest(objects=objs)), "실행 안 되는 파드 있어?")
        self.assertEqual(out["error"], "no_data")
        self.assertIn("없다고 판단하지 않음", out["suggested_reply"])

    def test_the_stale_collection_warning_leads_every_view(self):
        for q in ("Supervisor 노드 상태", "실행 안 되는 파드", "VKS PVC", "Supervisor 서비스 상태"):
            with self.subTest(q=q):
                self.assertTrue(ask(service(), q)["reply"].startswith("⚠️ 수집 경고"))

    def test_vcenter_status_is_read_from_the_supervisors_own_parent_only(self):
        # QA H1: 같은 이름 ks-sup01 이 넷. 부모로 이어지지 않은 STARTED 찌꺼기의 값은 쓰지 않는다.
        objs = OBJECTS + [obj("vsup-x", "ks-sup01", "SupervisorCluster", adapter="VMWARE")]
        PROPS["vsup-x"] = {"summary|config_status": "CONFIGURING", "summary|kubernetes_status": "ERROR"}
        try:
            reply = ask(service(OpsRest(objects=objs)), "Supervisor 상태")["reply"]
        finally:
            del PROPS["vsup-x"]
        self.assertIn("REMOVING/WARNING", reply)
        self.assertNotIn("CONFIGURING", reply)

    def test_vks_clusters_worst_first_and_never_silently_cut(self):
        many = OBJECTS + [obj(f"gx{i}", f"vks-{i:02d}", "GuestCluster") for i in range(14)]
        out = ask(service(OpsRest(objects=many)), "VKS 클러스터 상태", )
        reply = out["reply"]
        self.assertIn("- VKS 클러스터 16개", reply)
        table = reply.split("\n\n", 1)[1]
        self.assertTrue(table.splitlines()[2].startswith("| kubernetes-cluster-2zt4"), table)   # YELLOW 먼저
        rows = len(table.splitlines()) - 2
        if rows < 16:
            self.assertIn(f"- 표에는 16개 중 {rows}개만 표시", reply)

    def test_vsphere_namespaces_are_namespacev2_not_the_36_kubernetes_ones(self):
        out = ask(service(), "vSphere 네임스페이스 목록")
        reply = out["reply"]
        self.assertIn("vSphere 네임스페이스(VMWARE NamespaceV2) 2개", reply)
        self.assertLess(reply.index("svc-tkg-emi02"), reply.index("pais-ns-267w9"))
        self.assertNotIn("svc-velero-hkhu7", reply)

    def test_critical_only_widens_to_immediate_and_says_so(self):
        alerts = [a for a in ALERTS if a["alertLevel"] != "CRITICAL"]
        reply = ask(service(OpsRest(alerts=alerts)), "VKS 심각 알림만")["reply"]
        self.assertIn("Critical 0건이라 Immediate 로 넓힘", reply)

    def test_vcenter_pod_alerts_are_included(self):
        pod = {"alertId": "a3", "resourceId": "p1", "alertLevel": "WARNING", "startTimeUTC": 3,
               "alertDefinitionName": "Pod is in an invalid or orphaned state"}
        reply = ask(service(OpsRest(vc_alerts=[pod])), "VKS 알림 있어?")["reply"]
        self.assertIn("Pod is in an invalid or orphaned state", reply)

    def test_nodes_not_ready_first_with_pressure(self):
        out = ask(service(), "Supervisor 노드 상태")
        reply = out["reply"]
        self.assertIn("Ready 아님 1개", reply)
        self.assertLess(reply.index("423c8ee791df214a01895a643bacd3ab"), reply.index("esx10.rainbow.lab"))
        self.assertIn("disk", reply)
        self.assertIn("v1.34.5", reply)
        self.assertEqual(out["used"]["view"], "nodes")

    def test_namespaces_sorted_by_not_running(self):
        reply = ask(service(), "Supervisor 네임스페이스 목록")["reply"]
        self.assertLess(reply.index("pais-ns-267w9"), reply.index("svc-velero-hkhu7"))
        self.assertIn("실행 안 되는 파드가 있는 곳 1개", reply)

    def test_pvc_unbound_first_and_missing_usage_is_said(self):
        reply = ask(service(), "VKS PVC 사용률")["reply"]
        self.assertIn("Bound 아님 1개", reply)
        self.assertIn("91.5", reply)
        self.assertIn("사용률 값이 없는 PVC 1개", reply)

    def test_a_failed_service_is_named_even_when_its_health_is_green(self):
        # 랩: harbor ReconcileFailed, Operations health GREEN.
        PROPS["s1"] = {"summary|version": "2.14.2", "summary|Status": "ReconcileFailed"}
        try:
            reply = ask(service(), "Supervisor 서비스 상태")["reply"]
        finally:
            PROPS["s1"] = {"summary|version": "1.9.0-embedded", "summary|Status": "ReconcileSucceeded"}
        self.assertIn("준비 안 됨으로 보이는 것(not reconciled): velero.vsphere.vmware.com(ReconcileFailed)", reply)
        self.assertNotIn("어느 것인지 확인되지 않음", reply)

    def test_the_overview_names_a_failed_service(self):
        # QA M1 (BACKLOG #84): "Supervisor 전체 상태" said nothing of harbor ReconcileFailed.
        PROPS["s1"] = {"summary|version": "2.14.2", "summary|Status": "ReconcileFailed"}
        try:
            reply = ask(service(), "Supervisor 전체 상태")["reply"]
        finally:
            PROPS["s1"] = {"summary|version": "1.9.0-embedded", "summary|Status": "ReconcileSucceeded"}
        self.assertIn("- Supervisor 서비스 준비 안 됨: velero.vsphere.vmware.com(ReconcileFailed)", reply)

    def test_a_missing_node_count_is_a_dash_not_zero(self):
        # BACKLOG #84 / #79: no value is not 0 -- "0 (0)" for a cluster Operations did not collect.
        saved = STATS.get("g2")
        STATS["g2"] = {}
        try:
            reply = ask(service(), "VKS 클러스터 목록")["reply"]
        finally:
            if saved is None:
                STATS.pop("g2", None)
            else:
                STATS["g2"] = saved
        row = next(l for l in reply.splitlines() if l.startswith("| kubernetes-cluster-2zt4"))
        self.assertIn("| - (-) |", row)

    def test_storage_class_totals_when_asked_by_class(self):
        reply = ask(service(), "스토리지 클래스별 PVC 용량")["reply"]
        self.assertIn("클래스별(by class): vsan-esa-auto-raid-policy", reply)

    def test_not_ready_service_count_that_no_service_shows_is_said(self):
        reply = ask(service(), "Supervisor 서비스 상태")["reply"]
        self.assertIn("준비 안 됨(NotReadySupervisorServices) 1개", reply)
        self.assertIn("어느 것인지 확인되지 않음", reply)
        self.assertIn("3.7.0-embedded", reply)

    def test_alerts_name_their_objects_worst_first(self):
        reply = ask(service(), "VKS 알림 있어?")["reply"]
        self.assertIn("2건", reply)
        self.assertLess(reply.index("VKS Cluster Not Heathy"), reply.index("not receiving data"))
        self.assertIn("kubernetes-cluster-2zt4", reply)

    def test_a_name_narrows_the_rows(self):
        reply = ask(service(), "VKS 클러스터 상태", name="kubernetes-cluster-2zt4")["reply"]
        self.assertIn("- VKS 클러스터 1개", reply)
        self.assertNotIn("pais-c0965260", reply.split("\n\n", 1)[1])
        reply = ask(service(), "VKS 클러스터 상태", name="nope")["reply"]
        self.assertIn("'nope' 이름의 객체 없음", reply)

    def test_a_failure_is_a_failure(self):
        out = ask(service(OpsRest(fail="/stats/latest/query")), "VKS 클러스터 상태")
        self.assertEqual(out["error"], "query_failed")
        self.assertIn("HTTP 500", out["suggested_reply"])

    def test_no_supervisor_objects_says_so(self):
        out = ask(service(OpsRest(objects=[], alerts=[])), "VKS 클러스터 상태")
        self.assertIn("0개", out["suggested_reply"])

    def test_only_reads_are_sent(self):
        rest = OpsRest()
        svc = service(rest)
        for q in ("VKS 클러스터 상태", "Supervisor 노드 상태", "재시작 많은 파드", "VKS PVC", "Supervisor 서비스",
                  "VKS 알림"):
            ask(svc, q)
        posts = {p.url.split("/suite-api")[-1] for p in rest.sent if p.method == "POST"}
        self.assertLessEqual(posts, {"/api/resources/stats/latest/query", "/api/resources/properties/latest/query",
                                     "/api/alerts/query"})

    def test_a_small_budget_cuts_rows_and_says_so(self):
        many = OBJECTS + [obj(f"x{i}", f"ns-{i:03d}-with-a-long-name", "KubernetesNamespace") for i in range(80)]
        out = ask(service(OpsRest(objects=many)), "Supervisor 네임스페이스 목록")
        self.assertLessEqual(wire_len(out), 2800)
        self.assertIn("표시(shown)", out["reply"])



class TestTheCertificateDaysOfTheSupervisor(unittest.TestCase):
    """#1074 QA P3-3: int() cut -0.5 to "0일 남음" (already expired), and a numeric 0 dropped the line."""

    KEY = "CertificateSummaryPropGroup|NumberOfDaysToExpire"

    def said(self, value):
        old = PROPS["sup"][self.KEY]
        PROPS["sup"][self.KEY] = value
        try:
            return ask(service(), "VKS 클러스터 상태 알려줘")["reply"]
        finally:
            PROPS["sup"][self.KEY] = old

    def test_some_hours_left(self):
        for value in ("0.5", "0.0", "0", "0.9"):                      # props() hands every value over as a string
            reply = self.said(value)
            self.assertIn("인증서 1일 미만 남음", reply, value)
            self.assertNotIn("인증서 0일 남음", reply, value)

    def test_already_expired(self):
        self.assertIn("인증서 만료됨(1일 지남)", self.said("-0.5"))
        self.assertIn("인증서 만료됨(3일 지남)", self.said("-3.0"))
        self.assertIn("인증서 만료됨(4일 지남)", self.said("-3.2"))

    def test_a_value_that_is_no_day_count_leaves_the_line_out(self):
        for value in ("inf", "nan", "abc", ""):                       # "inf" raised out of the answer (#1075 review P3-3)
            reply = self.said(value)
            self.assertNotRegex(reply, r"인증서 [^\n|]{0,12}(?:남음|지남)", value)

    def test_days_are_unchanged(self):
        self.assertIn("인증서 1일 남음", self.said("1.9"))
        self.assertIn("인증서 348일 남음", self.said("348.0"))

if __name__ == "__main__":
    unittest.main()
