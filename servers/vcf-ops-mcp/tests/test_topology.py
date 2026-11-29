"""구조 그림: VCF 플릿 구성도와 개체 관계도(부모 2단계 · 자식 2단계), 2026-10-20 관리자 요청.

대역은 159 랩 모양: 플릿(VCFWorld) -> ks-vcf -> ks-mgmt(MANAGEMENT) -> vCenter -> ks-mgmt-dc01 ->
ks-mgmt-cl01 -> 호스트 4, 그리고 K8s 클러스터 openwebui-k8s 의 노드가 VM 의 자식으로 걸린 모양
(ops-probe --adapter KubernetesAdapter, 2026-10-20). Operations 응답 모양(resourceKey …)으로 줘서
api_client 의 펴기를 함께 거친다.
"""
import asyncio
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import topology                          # noqa: E402
from product_mcp.config import Config                     # noqa: E402
from product_mcp.spec_index import ApiIndex               # noqa: E402
from product_mcp.tools import ToolService, wire_len       # noqa: E402

SPEC_PATH = os.path.join(os.path.dirname(__file__), "..", "specs", "vcf-ops.json")

R = {  # id: (name, kind, adapter, health)
    "w": ("ks-fleet", "VCFWorld", "VcfAdapter", "GREEN"),
    "u": ("Universe", "Universe", "Container", "GREEN"),
    "i1": ("ks-vcf", "VcfAdapterInstance", "VcfAdapter", "GREEN"),
    "d1": ("ks-mgmt", "VCFDomain", "VcfAdapter", "GREEN"),
    "vc1": ("ks-vcs9-mgmt.rainbow.lab", "VMwareAdapter Instance", "VMWARE", "GREEN"),
    "dc1": ("ks-mgmt-dc01", "Datacenter", "VMWARE", "GREEN"),
    "cl1": ("ks-mgmt-cl01", "ClusterComputeResource", "VMWARE", "YELLOW"),
    **{f"h{i}": (f"esx{i:02d}.rainbow.lab", "HostSystem", "VMWARE", "RED" if i == 9 else "GREEN")
       for i in range(8, 12)},
    **{f"v{i}": (f"vm-{i:02d}", "VirtualMachine", "VMWARE", "GREEN") for i in range(1, 13)},
    "kvm": ("kubernetes-cluster-2zt4-pqmqc-mg7m6", "VirtualMachine", "VMWARE", "GREEN"),
    "gone": ("vm-gone", "VirtualMachine", "VMWARE", "GREY"),
    "kw": ("K8S-World", "K8S-World", "KubernetesAdapter", "GREEN"),
    "k1": ("openwebui-k8s", "KubernetesAdapter Instance", "KubernetesAdapter", "GREEN"),
    "kn1": ("kubernetes-cluster-2zt4-pqmqc-mg7m6", "K8S-Minion", "KubernetesAdapter", "GREEN"),
    "kn2": ("kubernetes-cluster-2zt4-np-s3vq-ftjs4f9", "K8S-Minion", "KubernetesAdapter", "GREEN"),
    **{f"p{i}": (f"pod-{i}", "K8S-Pod", "KubernetesAdapter", "GREEN") for i in range(1, 19)},
    "ns1": ("open-webui", "K8S-Namespace", "KubernetesAdapter", "GREEN"),
    # 159: "VM Entity Status" groups come from the VMWARE adapter, "Environment" from Container.
    "grp": ("PoweredOn:ks-vcs9-mgmt.rainbow.lab", "VM Entity Status", "VMWARE", "GREEN"),
    "env": ("Non vSAN Datastores", "Environment", "Container", "GREEN"),
}
CHILDREN = {
    "w": ["i1"], "i1": ["d1"], "d1": ["vc1"], "vc1": ["dc1"], "dc1": ["cl1"],
    "cl1": [f"h{i}" for i in range(8, 12)],
    "h8": [f"v{i}" for i in range(1, 13)] + ["kvm", "gone"], "grp": ["h8"], "env": ["h8"],
    "kvm": ["kn1"], "kw": ["k1"], "k1": ["kn1", "kn2", "ns1"],
    "kn1": [f"p{i}" for i in range(1, 19)],
}
PARENTS: dict = {}
for parent, kids in CHILDREN.items():
    for kid in kids:
        PARENTS.setdefault(kid, []).append(parent)
for rid in ("i1", "w", "kw"):
    PARENTS.setdefault(rid, []).append("u")
PROPS = {"d1": {"configuration|DomainType": "MANAGEMENT"}}


def res(rid, related=False):
    # 159 (2026-10-20): the relationship list says GREY for nearly every object; /api/resources has
    # the real health. The fake does the same so the charts must re-read it.
    name, kind, adapter, health = R[rid]
    return {"identifier": rid, "resourceKey": {"name": name, "resourceKindKey": kind, "adapterKindKey": adapter},
            "resourceHealth": "GREY" if related else health,
            "resourceStatusStates": [{"resourceState": "NOT_EXISTING" if rid == "gone" else "STARTED"}]}


class TopoClient:
    def __init__(self):
        self.calls = []

    async def send(self, prepared):
        url, q = str(prepared.url), dict(prepared.query or {})
        self.calls.append(url)
        if prepared.method == "GET":
            m = re.search(r"/resources/([^/?]+)/relationships/(parents|children)", url)
            if m:
                table = PARENTS if m.group(2) == "parents" else CHILDREN
                return 200, {"resourceList": [res(r, related=True) for r in table.get(m.group(1), [])]}, {}
            kind = q.get("resourceKind")
            kind = kind[0] if isinstance(kind, list) else kind
            name = q.get("name")
            name = name[0] if isinstance(name, list) else name
            ids = q.get("resourceId")
            ids = [ids] if isinstance(ids, str) else ids
            rows = [res(r) for r, v in R.items()
                    if (not kind or v[1] == kind) and (not name or name.lower() in v[0].lower())
                    and (not ids or r in ids)]
            return 200, {"resourceList": rows}, {}
        body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else (prepared.body or {})
        if "propertyKeys" in body:
            return 200, {"values": [
                {"resourceId": rid, "property-contents": {"property-content": [
                    {"statKey": k, "values": [v]} for k, v in PROPS.get(rid, {}).items()
                    if k in body["propertyKeys"]]}} for rid in body.get("resourceIds", [])]}, {}
        return 200, {"values": []}, {}

    async def health(self):
        return {"reachable": True}


def svc(cap=1500):
    index = ApiIndex()
    with open(SPEC_PATH, encoding="utf-8") as fh:
        index.add_spec(json.load(fh), "vcf-ops")
    config = Config(api_host="product", api_user="u", api_password="p", max_response_chars=cap)
    return ToolService(config, index, TopoClient())


def mermaid_of(reply):
    """The chart's source without its frontmatter title (dev-A 2026-11-04: every chart has one)."""
    m = re.search(r"```mermaid\n(?:---\ntitle: .*?\n---\n)?(.*?)\n```", reply, re.S)
    return m.group(1) if m else ""


def title_of(reply):
    m = re.search(r'```mermaid\n---\ntitle: "(.*?)"\n---\n', reply)
    return m.group(1) if m else ""


class TestRelationQuestions(unittest.TestCase):
    def test_relation_words_are_recognised_but_logs_and_how_to_are_not(self):
        for q in ("ks-mgmt-cl01 관계 보여줘", "esx08.rainbow.lab 의 부모와 자식", "vm-01 연결된 객체",
                  "ks-mgmt-cl01 relationships", "openwebui-k8s 토폴로지", "esx08 상위 객체"):
            with self.subTest(q=q):
                self.assertTrue(topology.asks_relations(q))
        for q in ("esx08 주변 로그 비교", "관계 설정 방법", "ks-mgmt-cl01 CPU 사용률", "관계없이 전체 알림"):
            with self.subTest(q=q):
                self.assertFalse(topology.asks_relations(q))

    def test_the_name_keeps_its_case(self):
        self.assertEqual(topology.name_in("Ks-Mgmt-CL01 관계 보여줘"), "Ks-Mgmt-CL01")
        self.assertEqual(topology.name_in("VM 의 부모"), "")


class TestRelationChart(unittest.TestCase):
    def test_a_host_shows_two_levels_up_and_down(self):
        out = asyncio.run(svc(2800).query(request="esx08.rainbow.lab 관계 보여줘"))
        self.assertTrue(out.get("ok"), out)
        chart = mermaid_of(out["reply"])
        self.assertTrue(chart.startswith("flowchart TB"), chart)
        # Up: cluster, then its datacenter. Down: the VMs (13 > fold, so one counted box), deleted VM left out.
        for label in ("호스트: esx08.rainbow.lab", "클러스터: ks-mgmt-cl01", "데이터센터: ks-mgmt-dc01"):
            self.assertIn(label, chart)
        self.assertIn("VM ×13", chart)
        self.assertNotIn("vm-gone", out["reply"])
        self.assertNotIn("Universe", chart)
        # The target is ringed, the yellow cluster coloured.
        self.assertIn("style n1 stroke:#2563eb", chart)
        self.assertRegex(chart, r"class [n0-9,]+ warn")
        self.assertIn("클러스터 ks-mgmt-cl01 -- YELLOW", out["reply"])
        self.assertLessEqual(wire_len(out), 2800)

    def test_a_k8s_node_goes_up_through_its_vm_to_the_host(self):
        # The K8s node and its VM share a name; "노드" is not a kind the detector knows, so the
        # VirtualMachine wins and the reply says the other exists.
        out = asyncio.run(svc(2800).query(request="kubernetes-cluster-2zt4-pqmqc-mg7m6 관계 보여줘"))
        self.assertTrue(out.get("ok"), out)
        chart = mermaid_of(out["reply"])
        self.assertIn("VM: kubernetes-cluster-2zt4-pqmqc-mg7m6", chart)
        self.assertIn("호스트: esx08.rainbow.lab", chart)
        self.assertIn("K8s 노드", chart)
        self.assertIn("같은 이름의 다른 객체(same name): K8s 노드", out["reply"])
        # Saying the kind picks the K8s node instead: its pods below, the VM above.
        out = asyncio.run(svc(2800).query(request="kubernetes-cluster-2zt4-pqmqc-mg7m6 K8s 노드 관계"))
        chart = mermaid_of(out["reply"])
        self.assertIn("K8s 노드: kubernetes-cluster-2zt4-pqmqc-mg7m6", chart.split("\n")[1])
        self.assertIn("파드 ×18", chart)
        self.assertIn("K8s 클러스터: openwebui-k8s", chart)
        self.assertEqual(len(out.get("next") or []), 3)

    def test_it_fits_the_deployed_cap_by_folding(self):
        out = asyncio.run(svc(1500).query(request="esx08.rainbow.lab 관계 보여줘"))
        self.assertTrue(out.get("ok"), out)
        self.assertLessEqual(wire_len(out), 1500)
        self.assertIn("```mermaid", out["reply"])

    def test_a_missing_name_is_not_found_and_no_name_asks(self):
        out = asyncio.run(svc().query(request="no-such-thing01 관계 보여줘"))
        self.assertEqual(out.get("error"), "not_found", out)
        out = asyncio.run(svc().query(request="관계 보여줘"))
        self.assertEqual(out.get("error"), "needs_identifiers", out)
        # A kind without a name is a listing question, not a chart: the other routes answer (QA H1).
        self.assertIsNone(asyncio.run(topology.relations(svc(), "VM 과 데이터스토어 관계", "", 1500)))

    def test_every_tool_takes_the_relation_route(self):
        s = svc(2800)
        # ops_get_metric / ops_top_n call _shared_routes with the sentence and the name.
        out = asyncio.run(s._shared_routes("ks-mgmt-cl01 관계 보여줘", "ks-mgmt-cl01", None))
        self.assertIn("```mermaid", out.get("reply", ""), out)

    def test_chart_off_gives_the_lists_only(self):
        s = svc(2800)
        s.config.trend_chart = "off"
        out = asyncio.run(s.query(request="ks-mgmt-cl01 관계 보여줘"))
        self.assertNotIn("```mermaid", out["reply"])
        self.assertIn("자식(children) 1단계: 호스트 4", out["reply"])


class TestFleetDiagram(unittest.TestCase):
    def test_overview_words_now_include_state_summary_and_diagram(self):
        s = svc()
        for q in ("인프라 상태 요약", "VCF 인프라 상태요약 보여줘", "VCF 플릿 구성도", "fleet topology", "VCF 구성 그림"):
            with self.subTest(q=q):
                self.assertTrue(s._asks_vcf_overview(q))
        for q in ("VCF 인프라 이번 주 상태 요약", "VCF 전체 상태 어때?", "인프라 상태 괜찮아?"):
            with self.subTest(q=q):
                self.assertFalse(s._asks_vcf_overview(q))

    def test_the_overview_draws_fleet_to_clusters_and_k8s(self):
        out = asyncio.run(svc(2800).query(request="VCF 인프라 상태 요약"))
        self.assertTrue(out.get("ok"), out)
        chart = mermaid_of(out["reply"])
        self.assertTrue(chart.startswith("flowchart LR"), chart)
        for label in ("플릿: ks-fleet", "VCF 인스턴스: ks-vcf", "ks-mgmt · MANAGEMENT",
                      "vCenter: ks-vcs9-mgmt.rainbow.lab", "ks-mgmt-cl01 · 호스트 4", "K8s: openwebui-k8s · 노드 2"):
            self.assertIn(label, chart)
        # 2026-10-21: 한 줄의 수 나열 대신 단계마다 한 줄, 하나면 이름(관리자: 범위가 읽히지 않았다).
        for scope in ("구성 범위(scope) -- 플릿 ks-fleet 아래:", "- VCF 인스턴스: ks-vcf", "- 도메인: ks-mgmt",
                      "- vCenter: ks-vcs9-mgmt.rainbow.lab", "- 클러스터: ks-mgmt-cl01, 호스트 4대",
                      "- Operations 에 등록된 K8s 클러스터: openwebui-k8s(노드 2)"):
            self.assertIn(scope, out["reply"])
        self.assertIn("호스트 esx09.rainbow.lab -- RED", out["reply"])
        self.assertLessEqual(wire_len(out), 2800)

    def test_the_overview_fits_1500(self):
        out = asyncio.run(svc(1500).query(request="VCF 인프라 현황 알려줘"))
        self.assertTrue(out.get("ok"), out)
        self.assertLessEqual(wire_len(out), 1500)
        self.assertIn("```mermaid", out["reply"])

    def test_versions_alone_stay_a_table(self):
        out = asyncio.run(svc(2800).query(request="VCF 인스턴스 버전 알려줘"))
        self.assertNotIn("```mermaid", out.get("reply", ""))


class TestRefactorReview(unittest.TestCase):
    """리팩토링 검수(2026-10-20): 이름 속 막는 낱말, chart off 상한, 같은 관계를 두 번 읽던 VCF 현황."""

    def test_a_stop_word_inside_a_name_does_not_block_the_chart(self):
        saved = dict(R)
        R.update({"e1": ("edge-ha-01", "HostSystem", "VMWARE", "GREEN"),
                  "e2": ("ks-vsan-ds01", "Datastore", "VMWARE", "GREEN")})
        try:
            for q in ("edge-ha-01 관계 보여줘", "ks-vsan-ds01 관계 보여줘"):
                with self.subTest(q=q):
                    out = asyncio.run(svc(1500).query(request=q))
                    self.assertIn("의 관계입니다", out.get("reply", ""), out)
                    self.assertNotIn("Admission", out.get("reply", ""))
        finally:
            R.clear()
            R.update(saved)
        # The stop words still work outside a name.
        self.assertFalse(topology.asks_relations("edge-01 HA 관계 상태"))
        self.assertTrue(topology.asks_relations("10.0.0.15 관계 보여줘"))
        self.assertEqual(topology.name_in("10.0.0.15 관계 보여줘"), "10.0.0.15")

    def test_chart_off_keeps_the_cap(self):
        s = svc(400)
        s.config.trend_chart = "off"
        out = asyncio.run(s.query(request="ks-mgmt-cl01 관계 보여줘"))
        self.assertLessEqual(wire_len(out), 400)

    def test_the_overview_reads_each_relationship_once(self):
        s = svc(2800)
        asyncio.run(s.query(request="VCF 인프라 상태 요약"))
        rel = [u for u in s.client.calls if "/relationships/" in u]
        self.assertEqual(len(rel), len(set(rel)), sorted(rel))
        # ...and the cache does not outlive the question.
        n = len(s.client.calls)
        asyncio.run(s.query(request="VCF 인프라 상태 요약"))
        self.assertGreater(len([u for u in s.client.calls[n:] if "/relationships/" in u]), 0)


class TestLab5a141e4(unittest.TestCase):
    """159 on 5a141e4: every neighbour GREY (relationship list health), grouping objects in the charts,
    esx08's chart dropped at 1,500."""

    def test_health_comes_from_the_resource_not_the_relationship_list(self):
        out = asyncio.run(svc(1500).query(request="esx08.rainbow.lab 관계 보여줘"))
        self.assertNotIn("GREY", out["reply"])
        self.assertIn("클러스터 ks-mgmt-cl01 -- YELLOW", out["reply"])
        out = asyncio.run(svc(1500).query(request="VCF 인프라 상태 요약"))
        self.assertNotIn("수집 안 됨", out["reply"])
        self.assertIn("호스트 esx09.rainbow.lab -- RED", out["reply"])

    def test_grouping_objects_are_left_out(self):
        out = asyncio.run(svc(2800).query(request="esx08.rainbow.lab 관계 보여줘"))
        self.assertNotIn("PoweredOn", out["reply"])

    def test_a_named_drawing_request_is_that_object_chart(self):
        # QA 2회차 H2: "esx08 그림으로 보여줘" 가 어댑터 표, "ks-mgmt-cl01 구성도" 가 logs configuration 이었다.
        for q in ("esx08.rainbow.lab 그림으로 보여줘", "ks-mgmt-cl01 클러스터 구성도 그려줘", "ks-mgmt-cl01 구성도"):
            with self.subTest(q=q):
                out = asyncio.run(svc(1500).query(request=q))
                self.assertIn("의 관계입니다", out.get("reply", ""), out)
        # vCenter's own relations and lists, and event words, are not charts.
        for q in ("vm-01 스냅샷 부모 자식 관계", "ks-mgmt-cl01 DRS 규칙 VM 관계", "esx08 하위 객체 VM 목록",
                  "esx08 부모 자식 어제 무슨 일", "ks-mgmt-cl01 하위 객체 10:00~10:30"):
            with self.subTest(q=q):
                self.assertFalse(topology.asks_relations(q))

    def test_the_status_line_counts_only_what_is_shown(self):
        # QA 2회차 M2: 2단계를 모두 생략한 답에 그림에 없는 객체의 상태가 나갔다.
        saved = dict(R)
        R["dc1"] = ("ks-mgmt-dc01", "Datacenter", "VMWARE", "RED")
        try:
            big = asyncio.run(svc(2800).query(request="esx08.rainbow.lab 관계 보여줘"))
            self.assertIn("데이터센터: ks-mgmt-dc01", mermaid_of(big["reply"]))
            self.assertIn("데이터센터 ks-mgmt-dc01 -- RED", big["reply"])
            dropped = 0
            for cap in range(450, 900, 30):
                small = asyncio.run(svc(cap).query(request="esx08.rainbow.lab 관계 보여줘"))
                if "데이터센터: ks-mgmt-dc01" not in mermaid_of(small["reply"]):
                    dropped += 1
                    self.assertNotIn("ks-mgmt-dc01(데이터센터", small["reply"], cap)
            self.assertGreater(dropped, 0)
        finally:
            R.clear()
            R.update(saved)

    def test_a_health_read_failure_is_not_a_missing_object(self):
        class NoHealth(TopoClient):
            async def send(self, prepared):
                if (prepared.query or {}).get("resourceId"):
                    return 500, {"message": "boom"}, {}
                return await super().send(prepared)
        s = svc(2800)
        s.client = NoHealth()
        out = asyncio.run(s.query(request="esx08.rainbow.lab 관계 보여줘"))
        self.assertIn("건강 값 읽기 실패(health read failed)", out["reply"])
        self.assertNotIn("그림에 빠진 객체가 있음", out["reply"])

    def test_names_go_before_the_chart(self):
        out = asyncio.run(svc(1000).query(request="esx08.rainbow.lab 관계 보여줘"))
        self.assertIn("```mermaid", out["reply"])
        self.assertLessEqual(wire_len(out), 1000)


class TestQa95299d7(unittest.TestCase):
    """vcf-qa on 95299d7: questions taken from other routes, NSX neighbours sent to Ops, "모두 GREEN" over
    red objects, short names, versions lost at 1000, folding, failed reads written as "없음"."""

    def test_other_routes_keep_their_questions(self):
        for q in ("ks-mgmt-cl01 하위 객체 알림", "vm-01 과 관계된 알림 있어?", "esx08.rainbow.lab 부모 클러스터 CPU 사용률",
                  "esx08.rainbow.lab 인증서 관계", "ks-vcs9-mgmt.rainbow.lab 비밀번호 관계", "VKS 클러스터 부모 Supervisor 상태",
                  "Supervisor 네임스페이스 자식 파드 실행 안 됨", "vSAN 클러스터 의존 관계",
                  "esx08.rainbow.lab CPU 사용률과 VM 수 상관관계", "esx08.rainbow.lab 장애 인과관계",
                  "T0-gw01 BGP 이웃 관계", "edge-01 HA 관계 상태", "CPU 사용률 높은 VM top5 와 부모 호스트",
                  "esx08.rainbow.lab 부모 자식 오류 비교", "VCF 9.1 아키텍처 다이어그램 문서"):
            with self.subTest(q=q):
                self.assertFalse(topology.asks_relations(q))
        for q in ("ks-mgmt-cl01 관계 어떻게 돼?", "esx08.rainbow.lab 어떤 객체와 연결돼 있어?", "esx08 위아래 객체",
                  "esx08 의 상위 하위"):
            with self.subTest(q=q):
                self.assertTrue(topology.asks_relations(q))
        self.assertEqual(topology.name_in("ESXi-8.0 호스트 top5 의 T0 관계"), "")
        self.assertEqual(topology.name_in("esx08 관계"), "esx08")

    def test_fleet_topology_is_the_fleet_not_a_dead_end(self):
        out = asyncio.run(svc(2800).query(request="fleet topology"))
        self.assertIn("플릿: ks-fleet", out.get("reply", ""), out)

    def test_a_short_host_name_finds_the_fqdn(self):
        out = asyncio.run(svc(2800).query(request="esx08 관계 보여줘"))
        self.assertTrue(out.get("ok"), out)
        self.assertIn("'esx08' 은 esx08.rainbow.lab 으로 찾았습니다", out["reply"])

    def test_red_and_grey_objects_are_never_all_green(self):
        saved = dict(R)
        R["d1"] = ("ks-mgmt", "VCFDomain", "VcfAdapter", "ORANGE")
        R["vc1"] = ("ks-vcs9-mgmt.rainbow.lab", "VMwareAdapter Instance", "VMWARE", "RED")
        R["h10"] = ("esx10.rainbow.lab", "HostSystem", "VMWARE", "GREY")
        try:
            out = asyncio.run(svc(2800).query(request="VCF 인프라 상태 요약"))
            self.assertNotIn("모두 GREEN", out["reply"])
            self.assertIn("vCenter ks-vcs9-mgmt.rainbow.lab -- RED", out["reply"])
            self.assertIn("도메인 ks-mgmt -- ORANGE", out["reply"])
            self.assertIn("수집 안 됨(GREY, 판단 불가) 1개: esx10.rainbow.lab", out["reply"])
            out = asyncio.run(svc(2800).query(request="esx10.rainbow.lab 관계 보여줘"))
            self.assertIn("수집 안 됨(GREY", out["reply"])
            self.assertIn("class n1 unk", mermaid_of(out["reply"]))     # the target keeps its colour
        finally:
            R.clear()
            R.update(saved)

    def test_status_overview_keeps_the_versions_at_1000(self):
        out = asyncio.run(svc(1000).query(request="VCF 현황 알려줘"))
        self.assertTrue(out.get("ok"), out)
        self.assertIn("| 도메인(Domain) |", out["reply"])
        self.assertLessEqual(wire_len(out), 1000)

    def test_failed_reads_are_not_written_as_none(self):
        class Failing(TopoClient):
            async def send(self, prepared):
                if re.search(r"/resources/h8/relationships/", str(prepared.url)):
                    return 500, {"message": "boom"}, {}
                if re.search(r"/resources/k1/relationships/children", str(prepared.url)):
                    return 500, {"message": "boom"}, {}
                return await super().send(prepared)
        s = svc(2800)
        s.client = Failing()
        out = asyncio.run(s.query(request="esx08.rainbow.lab 관계 보여줘"))
        self.assertIn("부모(parents) 1단계: 조회 실패(read failed)", out["reply"])
        self.assertNotIn("모두 GREEN", out["reply"])
        out = asyncio.run(s.query(request="VCF 플릿 구성도 그려줘"))
        self.assertIn("노드 미확인", out["reply"])

    def test_a_shared_nsx_counts_once_and_a_witness_host_is_drawn(self):
        saved_r, saved_c = dict(R), {k: list(v) for k, v in CHILDREN.items()}
        R.update({"d2": ("ks-wld01", "VCFDomain", "VcfAdapter", "GREEN"),
                  "nsx1": ("ks-nsx9", "NSXTAdapter Instance", "NSXTAdapter", "GREEN"),
                  "wit": ("witness01.rainbow.lab", "HostSystem", "VMWARE", "RED")})
        CHILDREN["i1"].append("d2")
        CHILDREN["d1"].append("nsx1")
        CHILDREN["d2"] = ["nsx1"]
        CHILDREN["dc1"].append("wit")
        try:
            out = asyncio.run(svc(2800).query(request="VCF 플릿 구성도 그려줘"))
            self.assertIn("NSX: ks-nsx9\n", out["reply"])             # one NSX, named once
            self.assertIn("호스트 5대(단독 호스트 1대 포함)", out["reply"])
            self.assertIn("단독 호스트 ×1", out["reply"])
            self.assertIn("단독 호스트 witness01.rainbow.lab -- RED", out["reply"])
        finally:
            R.clear()
            R.update(saved_r)
            CHILDREN.clear()
            CHILDREN.update(saved_c)

    def test_names_that_break_mermaid_are_cleaned(self):
        self.assertNotIn("@", topology.safe("svc-account@vsphere.local"))
        self.assertFalse(topology.safe("/var-vm").startswith("/"))


class TestTitlesAndReadingLines(unittest.TestCase):
    """dev-A 2026-11-04: every chart has a 『 … 』 title and a "※ 읽는 법" line under it."""

    def test_the_relation_chart_has_a_title_and_a_reading_line(self):
        out = asyncio.run(svc(2800).query(request="esx08.rainbow.lab 관계 보여줘"))
        self.assertEqual(title_of(out["reply"]), "『 esx08.rainbow.lab 관계도 -- 부모 1개, 자식 13개 』")
        self.assertIn("\n```\n" + topology.RELATION_READING + "\n\n- 부모(parents) 1단계:", out["reply"])

    def test_the_fleet_chart_has_a_title_and_a_reading_line_before_its_scope_lines(self):
        out = asyncio.run(svc(2800).query(request="VCF 인프라 구성도 그려줘"))
        self.assertEqual(title_of(out["reply"]), "『 VCF 플릿 ks-fleet 구성도 』")
        self.assertIn("\n```\n" + topology.FLEET_READING + "\n\n구성 범위(scope)", out["reply"])

    def test_a_small_cap_sheds_the_reading_line_then_the_title_before_it_folds_the_chart(self):
        seen = set()
        for cap in range(800, 1100, 25):
            out = asyncio.run(svc(cap).query(request="VCF 인프라 현황 정보 요약해"))
            self.assertLessEqual(wire_len(out), cap, cap)
            reply = out["reply"]
            if "```mermaid" not in reply:
                continue
            seen.add((bool(title_of(reply)), topology.FLEET_READING in reply))
        # Roomy caps keep both; some smaller cap keeps the chart without the reading line; the title goes last.
        self.assertIn((True, True), seen)
        self.assertTrue({(True, False), (False, False)} & seen, seen)


class TestQa40FleetScope(unittest.TestCase):
    """QA on #40: the per-level scope lines ate the chart's room (3 instances lost their domains at 2800),
    went over the cap at 1000, and wrote "없음" for a level whose read failed."""

    def setUp(self):
        self.saved = (dict(R), {k: list(v) for k, v in CHILDREN.items()}, {k: list(v) for k, v in PARENTS.items()},
                      dict(PROPS))

    def tearDown(self):
        for live, old in zip((R, CHILDREN, PARENTS, PROPS), self.saved):
            live.clear()
            live.update(old)

    @staticmethod
    def _big(instances=3, domains=3, clusters=2, hosts=4):
        R.pop("i1", None)                                        # the small lab instance is not part of this fleet
        CHILDREN["w"] = []
        for i in range(instances):
            iid = f"I{i}"
            R[iid] = (f"ks-vcf-site{i:02d}", "VcfAdapterInstance", "VcfAdapter", "GREEN")
            CHILDREN["w"].append(iid)
            CHILDREN[iid] = []
            for d in range(domains):
                did, vid, dc = f"D{i}{d}", f"V{i}{d}", f"DC{i}{d}"
                R[did] = (f"site{i:02d}-wld{d:02d}", "VCFDomain", "VcfAdapter", "GREEN")
                R[vid] = (f"ks-vcs9-site{i:02d}-wld{d:02d}.rainbow.lab", "VMwareAdapter Instance", "VMWARE", "GREEN")
                R[dc] = (f"dc-{i}{d}", "Datacenter", "VMWARE", "GREEN")
                PROPS[did] = {"configuration|DomainType": "MANAGEMENT" if d == 0 else "VI"}
                CHILDREN[iid].append(did)
                CHILDREN[did] = [vid]
                CHILDREN[vid] = [dc]
                CHILDREN[dc] = []
                for c in range(clusters):
                    cid = f"C{i}{d}{c}"
                    R[cid] = (f"site{i:02d}-wld{d:02d}-cl{c:02d}", "ClusterComputeResource", "VMWARE", "GREEN")
                    CHILDREN[dc].append(cid)
                    CHILDREN[cid] = []
                    for h in range(hosts):
                        hid = f"H{i}{d}{c}{h}"
                        R[hid] = (f"esx{i}{d}{c}{h}.rainbow.lab", "HostSystem", "VMWARE", "GREEN")
                        CHILDREN[cid].append(hid)
        PARENTS.clear()
        for parent, kids in CHILDREN.items():
            for kid in kids:
                PARENTS.setdefault(kid, []).append(parent)
        PARENTS.setdefault("w", []).append("u")
        for i in range(instances):
            PARENTS.setdefault(f"I{i}", []).append("u")

    QUESTIONS = ("VCF 인프라 현황 정보 요약해", "VCF 구성도 그려줘", "인프라 상태 요약")

    def test_a_big_fleet_keeps_its_chart_and_every_reply_fits(self):
        self._big()
        # 955d643 went to 835 at cap 800; sweep the small caps where that happened, not just the round ones.
        for cap in list(range(800, 1050, 50)) + [1500, 2000, 2400, 2800]:
            for q in self.QUESTIONS:
                with self.subTest(cap=cap, q=q):
                    out = asyncio.run(svc(cap).query(request=q))
                    self.assertLessEqual(wire_len(out), cap)
        out = asyncio.run(svc(2800).query(request="VCF 구성도 그려줘"))
        chart = mermaid_of(out["reply"])
        self.assertIn("site01-wld02", chart)                     # domains drawn, not folded per instance
        self.assertIn("- 도메인: 9개(MANAGEMENT 3, VI 6)", out["reply"])
        # 955d643 sent the 3 x 3 x 2 summary at 2800 with no chart at all (1,657 chars).
        out = asyncio.run(svc(2800).query(request="VCF 인프라 현황 정보 요약해"))
        self.assertIn("```mermaid", out["reply"])
        self.assertIn("| 도메인(Domain) |", out["reply"])

    def test_every_fleet_shape_fits_every_small_cap(self):
        for shape in ((2, 2, 2), (1, 2, 3), (1, 1, 1)):
            self.tearDown()
            self._big(*shape)
            for cap in range(800, 1050, 50):
                for q in self.QUESTIONS:
                    with self.subTest(shape=shape, cap=cap, q=q):
                        out = asyncio.run(svc(cap).query(request=q))
                        self.assertLessEqual(wire_len(out), cap)

    def test_the_lab_summary_drops_the_scope_before_folding_the_chart(self):
        # PR head 2eef2cc folded the one-domain lab into "도메인 ×1 · vCenter 1 · 클러스터 1" at 1000 and lost the
        # chart at 900-950, where main kept it unfolded (dev A review on #40).
        for cap in (900, 950, 1000):
            with self.subTest(cap=cap):
                out = asyncio.run(svc(cap).query(request="VCF 인프라 현황 정보 요약해"))
                self.assertLessEqual(wire_len(out), cap)
                chart = mermaid_of(out["reply"])
                self.assertIn("ks-mgmt-cl01 · 호스트 4", chart)
                self.assertNotIn("도메인 ×", chart)
                self.assertNotIn("접음", out["reply"])
                self.assertIn("| 도메인(Domain) |", out["reply"])

    def test_a_chart_only_reply_says_what_it_is_first(self):
        # Chart-only replies started with ```mermaid; main began "VCF 플릿(Fleet) ks-fleet 구성: …" (review M2).
        cases = [(None, 1000), ((2, 2, 2), 1500), ((3, 3, 2), 2400)]
        for shape, cap in cases:
            self.tearDown()
            if shape:
                self._big(*shape)
            with self.subTest(shape=shape, cap=cap):
                out = asyncio.run(svc(cap).query(request="VCF 플릿 구성도 그려줘"))
                self.assertLessEqual(wire_len(out), cap)
                self.assertIn("```mermaid", out["reply"])
                self.assertTrue(out["reply"].startswith("VCF 플릿(Fleet) ks-fleet "), out["reply"][:60])

    def test_a_failed_read_is_never_written_as_none(self):
        CHILDREN["i1"] = []                                      # stands in for a read the store did not answer
        orig = TopoClient.send

        async def failing(client, prepared):
            if "/resources/i1/relationships/children" in str(prepared.url):
                return 500, {"message": "boom"}, {}
            return await orig(client, prepared)
        TopoClient.send = failing
        try:
            out = asyncio.run(svc(2800).query(request="VCF 인프라 현황 정보 요약해"))
        finally:
            TopoClient.send = orig
        self.assertIn("- 도메인: 확인 못 함(관계 조회 실패)", out["reply"])
        self.assertNotIn(": 없음", out["reply"])

    def _failing(self, pattern, q="VCF 인프라 현황 정보 요약해", cap=2800):
        orig = TopoClient.send

        async def failing(client, prepared):
            if re.search(pattern, f"{prepared.url} {prepared.query}"):    # the kind is in the query, not the URL
                return 500, {"message": "boom"}, {}
            return await orig(client, prepared)
        TopoClient.send = failing
        try:
            return asyncio.run(svc(cap).query(request=q))
        finally:
            TopoClient.send = orig

    def test_a_failed_cluster_read_does_not_say_zero_hosts(self):
        out = self._failing(r"/resources/dc1/relationships/children")
        self.assertIn("- 클러스터: 확인 못 함(관계 조회 실패), 호스트 확인 못 함", out["reply"])
        self.assertNotIn("호스트 0대", out["reply"])

    def test_a_k8s_list_failure_leaves_the_cluster_line_alone(self):
        out = self._failing(r"KubernetesAdapter Instance")
        self.assertIn("- 클러스터: ks-mgmt-cl01, 호스트 4대", out["reply"])
        self.assertIn("- Operations 에 등록된 K8s 클러스터: 목록 조회 실패", out["reply"])

    def test_host_notes_share_one_parenthesis(self):
        R.update({"cl2": ("ks-mgmt-cl02", "ClusterComputeResource", "VMWARE", "GREEN"),
                  "wit": ("witness01.rainbow.lab", "HostSystem", "VMWARE", "GREEN")})
        CHILDREN["dc1"] += ["cl2", "wit"]
        out = self._failing(r"/resources/cl2/relationships/children")
        self.assertIn("확인된 호스트 5대(클러스터 1개는 호스트 조회 실패, 단독 호스트 1대 포함)", out["reply"])
        self.assertNotIn(")(", out["reply"])


if __name__ == "__main__":
    unittest.main()


class TestFleetRoles20261104(unittest.TestCase):
    """2026-11-04 사용자: "VCF 인프라 전체 현황" 이 저장소·네트워크·관리 평면을 안 보였다. 158 랩에서 vSAN 클러스터
    객체는 RED, NSX 관리 노드 ks-nsx9-mgr-01 은 YELLOW 였는데 답은 vCenter YELLOW 만 말했다(NSX 어댑터 객체는 GREEN).
    노드는 NSX 어댑터 -> ManagementCluster -> ManagementAppliances 아래다(처음엔 한 단계 위에서 찾아 비어 있었다).
    158 lab (2026-11-04): the fleet summary hid a RED vSAN cluster and a YELLOW NSX management node."""

    def setUp(self):
        self.saved = (dict(R), {k: list(v) for k, v in CHILDREN.items()}, {k: list(v) for k, v in PARENTS.items()})
        R.update({
            "nsx1": ("ks-nsx9-mgr.rainbow.lab", "NSXTAdapterInstance", "NSXTAdapter", "GREEN"),
            "mc1": ("ks-nsx9-mgr.rainbow.lab", "ManagementCluster", "NSXTAdapter", "GREEN"),
            "ma1": ("Management Appliances [ks-nsx9-mgr.rainbow.lab]", "ManagementAppliances", "NSXTAdapter", "GREEN"),
            "mn1": ("ks-nsx9-mgr-01.rainbow.lab", "ManagementNode", "NSXTAdapter", "YELLOW"),
            "vs1": ("vSAN Cluster(ks-mgmt-cl01)", "VirtualSANDCCluster", "VirtualAndPhysicalSANAdapter", "RED"),
            "sddc": ("ks-sddc9-mgr.rainbow.lab", "VCF_DEPLOYMENT", "VcfAdapter", "GREEN"),
            "auto": ("VCF Automation", "AutomationAdapter Instance", "VCFAutomation", "GREEN"),
            **{f"ds{i}": (f"esx{8 + i // 3:02d}-datastore-bay{i % 3 + 8}", "Datastore", "VMWARE", "GREEN")
               for i in range(12)},
            **{f"vds{i}": (f"ks-mgmt-cl01-vds0{i}", "VmwareDistributedVirtualSwitch", "VMWARE", "GREEN")
               for i in range(1, 5)},
        })
        CHILDREN["i1"].append("sddc")
        CHILDREN["d1"].append("nsx1")
        CHILDREN["nsx1"] = ["mc1"]
        CHILDREN["mc1"] = ["ma1"]          # 158: 관리 클러스터 아래 묶음 중 Management Appliances 에 노드가 있다
        CHILDREN["ma1"] = ["mn1"]
        CHILDREN["dc1"] += ["vs1"] + [f"ds{i}" for i in range(12)] + [f"vds{i}" for i in range(1, 5)]
        CHILDREN["cl1"].append("vs1")

    def tearDown(self):
        for live, old in zip((R, CHILDREN, PARENTS), self.saved):
            live.clear()
            live.update(old)

    def test_the_summary_shows_storage_network_and_management_plane(self):
        out = asyncio.run(svc(2800).query(request="VCF 인프라 전체 현황 정보 상세 요약해봐"))
        self.assertTrue(out.get("ok"), out)
        chart = mermaid_of(out["reply"])
        for label in ("저장소: vSAN 1 · 데이터스토어 12", "네트워크: VDS 4", "SDDC Manager: ks-sddc9-mgr.rainbow.lab",
                      "Automation: VCF Automation", "NSX: ks-nsx9-mgr.rainbow.lab · 관리 노드 1"):
            self.assertIn(label, chart, chart)
        for line in ("- 저장소: vSAN 클러스터 vSAN Cluster(ks-mgmt-cl01) · 데이터스토어 12개",
                     "- 네트워크: VDS 4개(ks-mgmt-cl01-vds01, ks-mgmt-cl01-vds02 …) · NSX 관리 노드 ks-nsx9-mgr-01.rainbow.lab",
                     "- 관리 평면(management): SDDC Manager ks-sddc9-mgr.rainbow.lab · VCF Automation VCF Automation"):
            self.assertIn(line, out["reply"], out["reply"])
        # 상태 문장: vSAN RED 가 먼저, NSX 관리 노드 YELLOW 도 센다(어댑터 객체가 GREEN 이어도).
        self.assertIn("vSAN 클러스터 vSAN Cluster(ks-mgmt-cl01) -- RED", out["reply"])
        self.assertIn("NSX 관리 노드 ks-nsx9-mgr-01.rainbow.lab -- YELLOW", out["reply"])
        self.assertLess(out["reply"].index("vSAN Cluster(ks-mgmt-cl01) -- RED"),
                        out["reply"].index("ks-nsx9-mgr-01.rainbow.lab -- YELLOW"))

    def test_the_nsx_and_storage_boxes_take_the_worst_colour_beneath_them(self):
        out = asyncio.run(svc(2800).query(request="VCF 플릿 구성도 그려줘"))
        chart = mermaid_of(out["reply"])
        nsx = re.search(r"(n\d+)\[NSX: ks-nsx9-mgr", chart).group(1)
        st = re.search(r"(n\d+)\[저장소: vSAN", chart).group(1)
        self.assertRegex(chart, rf"class (?:[n0-9]+,)*{nsx}(?:,[n0-9]+)* warn")
        self.assertRegex(chart, rf"class (?:[n0-9]+,)*{st}(?:,[n0-9]+)* bad")

    def test_small_caps_drop_the_role_boxes_before_the_clusters_and_keep_the_status(self):
        for cap in (1000, 1500):
            with self.subTest(cap=cap):
                out = asyncio.run(svc(cap).query(request="VCF 인프라 현황 정보 요약해"))
                self.assertLessEqual(wire_len(out), cap)
                self.assertIn("vSAN Cluster(ks-mgmt-cl01) -- RED", out["reply"])
                self.assertIn("| 도메인(Domain) |", out["reply"])
                if cap >= 1500:
                    # 158 상한(1500): 역할 칸까지 그린 그림이 범위 줄 없이 들어간다(1,390자). 1000 에서는 그림이 접히지만
                    # 상태 문장이 vSAN RED 를 말한다 -- 그림보다 상태가 먼저다.
                    self.assertIn("저장소: vSAN 1 · 데이터스토어 12", mermaid_of(out["reply"]))
