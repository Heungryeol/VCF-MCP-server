"""A sentence with nothing but a word for a state is no question about the deployment size (#1144, 158 12-21).

"가장 먼저 확인이 필요한 객체 자세히 알려줘" went to /vcenter/deployment/size/status: "확인" is "get status" in the word list, and that path was
the best of a poor lot. The model told the user that the deployment size had failed. The spec is test_doc_tone_route_510's.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vague_state_1144
"""
from __future__ import annotations

import unittest

import test_doc_tone_route_510 as wide

SIZE = "get_api_vcenter_deployment_size_status"


class TestAStateWordAlone(unittest.TestCase):
    setUp, tearDown, ask = (wide.TestTheToneSentencesOpenTheirArticles.__dict__[n] for n in ("setUp", "tearDown", "ask"))

    def op(self, q):
        out = self.ask(q)
        return out.get("error") or (out.get("used") or {}).get("op_id")

    def test_it_finds_nothing(self):
        for q in ("가장 먼저 확인이 필요한 객체 자세히 알려줘", "첫 번째 확인할 것 보여줘", "그거 확인해줘", "뭐가 문제인지 확인해줘", "그 상태 왜 그래", "로드 밸런서 상태 확인"):
            self.assertEqual(self.op(q), "no_match", q)
        self.assertNotEqual(self.op("red 는 왜그런거야?"), SIZE)

    def test_a_subject_keeps_its_operation(self):
        for q, op in (("배포 크기 상태", SIZE), ("vCenter 배포 크기 확인", SIZE), ("deployment size status", SIZE), ("버전 확인해줘", "get_api_appliance_system_version"),
                      ("클러스터 상태 확인", "get_api_vcenter_cluster"), ("호스트 상태 확인", "get_api_vcenter_host"), ("네트워크 상태", "get_api_vcenter_network")):
            self.assertEqual(self.op(q), op, q)


class TestASizingTableUnasked(unittest.TestCase):
    """Through query(), with the two sizing tables in the catalogue: "용량" and "정보" find them first (159, 12-29)."""
    tearDown, ask = (wide.TestTheToneSentencesOpenTheirArticles.__dict__[n] for n in ("tearDown", "ask"))
    op = TestAStateWordAlone.op

    def setUp(self):
        plain = wide._wide_spec

        def with_sizes():
            spec = plain()
            for path, name, text in (("/api/vcenter/deployment/size", "list_deployment_size", "Get the sizes supported: memory, disk and capacity of the appliance."),
                                     ("/api/vcenter/namespace-management/cluster-size-info", "get_cluster_size_info", "Get information about each size: memory and capacity.")):
                spec["paths"][path] = wide.demo_dryrun.op(name, [])
                spec["paths"][path]["get"]["description"] = text
            return spec
        wide._wide_spec = with_sizes
        try:
            wide.TestTheToneSentencesOpenTheirArticles.setUp(self)
        finally:
            wide._wide_spec = plain

    def test_a_name_in_no_field_is_not_answered_with_sizes(self):
        for q in ("vsan01 용량", "bay8 용량", "bvxmcp 정보"):
            self.assertNotRegex(str(self.op(q)), "deployment|size", q)

    def test_a_kind_said_keeps_its_list(self):
        for q, op in (("VM 용량", "vcenter_vm"), ("VM 크기", "vcenter_vm"), ("클러스터 용량 정보 보여줘", "cluster"), ("전체 클러스터 용량 정보", "cluster")):
            got = self.ask(q)
            self.assertTrue(got.get("ok"), (q, got.get("error")))
            self.assertNotRegex(str((got.get("used") or {}).get("op_id")), "deployment|size", q)


if __name__ == "__main__":
    unittest.main()
