"""Search ranking against a realistic spec.

With ten operations any scoring works. Against the real 1,367-operation
vCenter spec, "list virtual machines" ranked
/vcenter/namespace-management/virtual-machine-classes first and "list clusters"
landed on a trust-authority KMS peer-certificate endpoint. These cases pin the
signals that fixed it: term coverage, the endpoint's own subject, path depth,
and the fact that a write never answers a collection question.
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.spec_index import ApiIndex, singular   # noqa: E402


def _spec():
    paths = {}

    def add(path, summary, method="get", params=True):
        entry = paths.setdefault(path, {})
        op = {"summary": summary, "responses": {"200": {"description": "ok"}}}
        if params and "{" in path:
            names = [seg[1:-1] for seg in path.split("/") if seg.startswith("{")]
            op["parameters"] = [{"name": n, "in": "path", "required": True,
                                 "schema": {"type": "string"}} for n in names]
        entry[method] = op

    # the endpoints a person actually means
    add("/vcenter/vm", "Returns information about at most 4000 visible virtual machines.")
    add("/vcenter/vm", "Creates a virtual machine.", method="post")
    add("/vcenter/vm/{vm}", "Returns information about a virtual machine.")
    add("/vcenter/host", "Returns information about at most 2500 visible hosts.")
    add("/vcenter/cluster", "Returns information about clusters in vCenter.")
    add("/vcenter/datastore", "Returns information about datastores.")
    add("/vcenter/network", "Returns information about networks.")
    add("/vcenter/folder", "Returns information about folders.")
    add("/vcenter/datacenter", "Returns information about datacenters.")
    add("/vcenter/resource-pool", "Returns information about resource pools.")
    add("/vcenter/vm/{vm}/power", "Returns the power state of a virtual machine.")
    add("/vcenter/vm/{vm}/power?action=start",
        "Powers on a powered-off or suspended virtual machine.", method="post")
    add("/vcenter/vm/{vm}/power?action=stop",
        "Powers off a powered-on or suspended virtual machine.", method="post")

    # the decoys that out-ranked them
    add("/vcenter/namespace-management/virtual-machine-classes",
        "Returns information about virtual machine classes in namespace management.")
    add("/vcenter/namespace-management/clusters/{cluster}/virtual-machine-classes",
        "Lists virtual machine classes associated with a namespace-management cluster.")
    add("/esx/hcl/hosts/{host}/compatibility-releases",
        "Returns compatibility releases for an ESXi host in the hardware compatibility list.")
    add("/vcenter/trusted-infrastructure/trust-authority-clusters/{cluster}"
        "/kms/providers/{provider}/peer-certs/current",
        "Returns the current peer certificates of a key provider on a trust authority cluster.")
    add("/vcenter/vm-template/library-items/{template_library_item}",
        "Returns information about a virtual machine template library item.")
    add("/esx/settings/clusters/{cluster}/software/drafts",
        "Returns information about software drafts for a cluster.")
    add("/vcenter/host/{host}/hardware", "Returns hardware information about a host.")
    add("/vcenter/datastore/{datastore}", "Returns information about a datastore.")
    add("/vcenter/vm/{vm}/hardware/ethernet", "Returns Ethernet adapter information.")
    add("/appliance/networking/interfaces", "Returns information about network interfaces.")

    return {"openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
            "paths": paths}


class RankingCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = ApiIndex()
        cls.index.add_spec(_spec(), "vcenter")

    def assertTop(self, query, method, path):
        hits = self.index.search(query, limit=5)
        self.assertTrue(hits, f"{query!r} matched nothing")
        top = hits[0][0]
        actual = f"{top.method.upper()} {top.full_path}"
        expected = f"{method} {path}"
        if actual != expected:
            ranked = "\n".join(f"    {score:7.1f} {op.method.upper()} {op.full_path}"
                               for op, score in hits[:4])
            self.fail(f"{query!r}\n  expected {expected}\n  got      {actual}\n{ranked}")


class TestEnglishCollectionQueries(RankingCase):
    def test_virtual_machines(self):
        self.assertTop("list virtual machines", "GET", "/api/vcenter/vm")

    def test_esxi_hosts(self):
        self.assertTop("list esxi hosts", "GET", "/api/vcenter/host")

    def test_clusters(self):
        self.assertTop("list clusters", "GET", "/api/vcenter/cluster")

    def test_datastores(self):
        self.assertTop("list datastores", "GET", "/api/vcenter/datastore")

    def test_networks(self):
        self.assertTop("list networks", "GET", "/api/vcenter/network")


class TestKoreanCollectionQueries(RankingCase):
    def test_vm_list(self):
        self.assertTop("VM 리스트 가져와줘", "GET", "/api/vcenter/vm")

    def test_powered_off_vms_is_a_read_of_the_collection(self):
        """The power state is a filter on the VM list, not a power endpoint."""
        self.assertTop("전원이 꺼진 VM 목록", "GET", "/api/vcenter/vm")

    def test_powered_on_vms(self):
        self.assertTop("켜져 있는 VM 목록 보여줘", "GET", "/api/vcenter/vm")

    def test_networks(self):
        self.assertTop("네트워크 목록", "GET", "/api/vcenter/network")

    def test_datacenters(self):
        self.assertTop("데이터센터 보여줘", "GET", "/api/vcenter/datacenter")

    def test_folders(self):
        self.assertTop("폴더 목록", "GET", "/api/vcenter/folder")

    def test_resource_pools(self):
        self.assertTop("리소스풀 조회", "GET", "/api/vcenter/resource-pool")


class TestActionQueries(RankingCase):
    def test_power_on(self):
        self.assertTop("power on virtual machine", "POST",
                       "/api/vcenter/vm/{vm}/power?action=start")

    def test_power_off(self):
        self.assertTop("power off a virtual machine", "POST",
                       "/api/vcenter/vm/{vm}/power?action=stop")

    def test_korean_power_off(self):
        self.assertTop("vm-101 전원 꺼줘", "POST",
                       "/api/vcenter/vm/{vm}/power?action=stop")

    def test_create(self):
        self.assertTop("create a new virtual machine", "POST", "/api/vcenter/vm")

    def test_power_state_of_one_vm(self):
        """No collection intent: the per-VM endpoint is the right answer."""
        self.assertTop("가상머신 전원 상태 확인", "GET", "/api/vcenter/vm/{vm}/power")


class TestRankingSignals(RankingCase):
    def test_a_write_never_answers_a_collection_question(self):
        hits = self.index.search("전원이 꺼진 VM 목록", limit=3)
        self.assertFalse(hits[0][0].is_mutating)

    def test_collection_queries_avoid_endpoints_needing_an_id(self):
        for query in ("list virtual machines", "list clusters", "VM 리스트"):
            top = self.index.search(query, limit=1)[0][0]
            self.assertNotIn("{", top.full_path, query)

    def test_deep_side_roads_lose_to_the_canonical_endpoint(self):
        ranked = [op.full_path for op, _ in
                  self.index.search("list virtual machines", limit=5)]
        self.assertLess(
            ranked.index("/api/vcenter/vm"),
            ranked.index("/api/vcenter/namespace-management/virtual-machine-classes"))

    def test_singular_handles_common_plurals(self):
        self.assertEqual(singular("clusters"), "cluster")
        self.assertEqual(singular("policies"), "policy")
        self.assertEqual(singular("classes"), "class")
        self.assertEqual(singular("vm"), "vm")


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestIdentifierIntent(RankingCase):
    """Penalising every path that takes an identifier made the collection
    endpoints unbeatable: asking for ONE VM's details, the model searched three
    times, never reached /vcenter/vm/{vm}, and gave up browsing categories."""

    def test_specific_vm_details_korean(self):
        self.assertTop("특정 VM의 상세정보 가져와", "GET", "/api/vcenter/vm/{vm}")

    def test_specific_vm_details_english(self):
        self.assertTop("get virtual machine details by ID", "GET",
                       "/api/vcenter/vm/{vm}")

    def test_a_managed_object_id_in_the_query_is_the_signal(self):
        self.assertTop("vm-25051 정보 알려줘", "GET", "/api/vcenter/vm/{vm}")

    def test_single_reads_as_identifier_intent(self):
        self.assertTop("show details of a single virtual machine", "GET",
                       "/api/vcenter/vm/{vm}")

    def test_naming_one_object_beats_a_generic_fetch_verb(self):
        """'가져와' means 'bring me', not 'list them all'."""
        top = self.index.search("특정 VM 상세정보 가져와", limit=1)[0][0]
        self.assertIn("{vm}", top.full_path)

    def test_collection_queries_are_unaffected(self):
        for query in ("list virtual machines", "VM 리스트 가져와줘",
                      "전원이 꺼진 VM 목록"):
            top = self.index.search(query, limit=1)[0][0]
            self.assertEqual(top.full_path, "/api/vcenter/vm", query)


class TestGenericLeavesDoNotWin(unittest.TestCase):
    """흔한 leaf 는 변별력이 없다.

    실환경: "check current vCenter certificate expiration status" 가
    /api/vcenter/deployment/size/status 를 33점으로 1등에 올리고, 정답인
    certificate-management 경로를 14점으로 밀어냈다. 질문의 'status' 가 그
    엔드포인트의 leaf 와 같다는 이유로 2.5배를 받았기 때문이다.
    """

    def _index(self):
        from vcenter_mcp.spec_index import ApiIndex
        spec = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}],
                "paths": {}}
        spec["paths"]["/api/vcenter/certificate-management/vcenter/tls"] = {
            "get": {"operationId": "cert", "summary": "tls certificate",
                    "parameters": [], "responses": {"200": {"description": "ok"}}}}
        # status 를 흔한 낱말로 만든다. 실제 스펙이 그렇다.
        for n in range(40):
            spec["paths"][f"/api/vcenter/thing{n}/status"] = {
                "get": {"operationId": f"t{n}", "summary": "thing status",
                        "parameters": [],
                        "responses": {"200": {"description": "ok"}}}}
        index = ApiIndex()
        index.add_spec(spec, "vcenter")
        return index

    def test_the_certificate_path_beats_the_status_endpoints(self):
        index = self._index()
        hits = index.search("check current vCenter certificate expiration status",
                            limit=3)
        self.assertTrue(hits)
        self.assertIn("certificate", hits[0][0].full_path)

    def test_a_real_status_question_still_finds_a_status_endpoint(self):
        index = self._index()
        hits = index.search("thing7 status", limit=3)
        self.assertIn("status", hits[0][0].full_path)
