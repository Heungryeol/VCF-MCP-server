"""문장이 여러 컬렉션을 언급할 때, 이름이 어느 쪽 것인지 찾아내는 경로.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_name_fallback
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.config import Config              # noqa: E402
from vcenter_mcp.spec_index import ApiIndex        # noqa: E402
from vcenter_mcp.tools import ToolService          # noqa: E402


def op(oid, params=None):
    return {"get": {"operationId": oid, "summary": oid.replace("_", " "),
                    "parameters": params or [],
                    "responses": {"200": {"description": "ok"}}}}


def path_param(n):
    return [{"name": n, "in": "path", "required": True,
             "schema": {"type": "string"}}]


NAMES = [{"name": "names", "in": "query",
          "schema": {"type": "array", "items": {"type": "string"}}}]

SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
    "/api/vcenter/network/projects": op("list network projects", NAMES),
    "/api/vcenter/datastore": op("list datastore storage", NAMES),
    "/api/vcenter/datastore/{datastore}": op("get datastore", path_param("datastore")),
    "/api/vcenter/network": op("list network", NAMES),
    "/api/vcenter/vm": op("list virtual machine", NAMES),
    "/api/vcenter/vm/{vm}": op("get virtual machine", path_param("vm")),
    "/api/vcenter/vm/{vm}/tools": op("get vm tools", path_param("vm")),
}}

DETAIL = {"name": "bvx-testvm01", "power_state": "POWERED_OFF",
          "cpu": {"count": 2}, "memory": {"size_MiB": 4096},
          "disks": [{"key": "2000", "value": {
              "label": "Hard disk 1", "capacity": 21474836480,
              "backing": {"type": "VMDK_FILE",
                          "vmdk_file": "[vsanDatastore] a/b.vmdk"}}}],
          "nics": [{"key": "4000", "value": {
              "label": "Network adapter 1", "type": "VMXNET3",
              "state": "CONNECTED",
              "backing": {"network_name": "VM Network"}}}]}


class Client:
    def __init__(self, projects_have_names=True):
        self.sent = []
        self.projects_have_names = projects_have_names

    async def send(self, prepared):
        self.sent.append(prepared.describe())
        path = prepared.url.split("://", 1)[-1].split("/", 1)[-1].split("?")[0]
        if path == "api/vcenter/network/projects":
            # 이 엔드포인트는 names 필터를 무시하고 자기 목록을 그대로 준다.
            # 실환경에서 실제로 이렇게 동작하는 것을 봤다.
            if self.projects_have_names:
                return 200, [{"project": "prj-1", "name": "default"},
                             {"project": "prj-2", "name": "lab"}], {}
            # 이름 열조차 없는 경우. 이 줄이 그 객체인지 확인할 방법이 없다.
            return 200, [{"project": "prj-1"}, {"project": "prj-2"}], {}
        if path == "api/vcenter/datastore":
            return 200, [], {}                       # 그런 이름의 데이터스토어는 없다
        if path == "api/vcenter/network":
            return 200, [], {}
        if path == "api/vcenter/vm":
            # 실제 vCenter 는 names 필터를 지킨다. 대역이 그것을 무시하면
            # 테스트가 없는 이름도 찾아낸 것처럼 통과한다.
            wanted = prepared.query.get("names") or []
            rows = [{"vm": "vm-25051", "name": "bvx-testvm01"}]
            return 200, [r for r in rows if r["name"] in wanted], {}
        if path.endswith("/tools"):
            return 200, {"run_state": "NOT_RUNNING"}, {}
        return 200, DETAIL, {}


def service(projects_have_names=True):
    index = ApiIndex()
    index.add_spec(SPEC, "vcenter")
    client = Client(projects_have_names=projects_have_names)
    return ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                              max_response_chars=4000), index, client), client


class TestNameFallback(unittest.TestCase):
    def test_a_vm_name_in_a_datastore_sentence_still_resolves(self):
        # 실환경 사고: "bvx-testvm01은 어느 데이터스토어를 쓰고 네트워크는 어디에
        # 붙어 있어?" 가 데이터스토어 컬렉션을 골라 not_found 로 끝났다.
        # 사용자에게는 없는 VM 이라고 읽힌다.
        svc, client = service()
        out = asyncio.run(svc.query(
            request="bvx-testvm01은 어느 데이터스토어를 쓰고 네트워크는 어디에 붙어 있어?",
            name="bvx-testvm01"))
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out["data"]["name"], "bvx-testvm01")
        # 그리고 물어본 두 가지가 실제로 답 안에 있어야 한다.
        self.assertEqual(out["data"]["disks"][0]["datastore"], "vsanDatastore")
        self.assertEqual(out["data"]["networks"][0]["network"], "VM Network")

    def test_a_collection_that_ignores_the_filter_is_not_accepted(self):
        # 오류 없이 엉뚱한 객체의 데이터가 나가는 것이 가장 나쁜 실패다.
        # 물어본 이름과 다른 줄은 답이 아니다.
        svc, _ = service()
        out = asyncio.run(svc.query(
            request="bvx-testvm01 네트워크 프로젝트 정보", name="bvx-testvm01"))
        self.assertTrue(out.get("ok"), out)
        # 필터를 무시한 컬렉션의 항목이 답으로 나가면 안 된다.
        self.assertEqual(out["data"]["name"], "bvx-testvm01")
        self.assertNotIn("network_projects", out["used"]["op_id"])

    def test_rows_with_no_name_are_not_taken_on_trust(self):
        # 이름 열이 없으면 그 줄이 그 객체인지 확인할 방법이 없다. 확인 가능한
        # 후보가 남아 있으면 그쪽을 먼저 본다.
        svc, _ = service(projects_have_names=False)
        out = asyncio.run(svc.query(
            request="bvx-testvm01 네트워크 프로젝트 정보", name="bvx-testvm01"))
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out["data"]["name"], "bvx-testvm01")

    def test_a_genuinely_unknown_name_still_says_not_found(self):
        svc, _ = service()
        out = asyncio.run(svc.query(request="데이터스토어 정보", name="no-such-thing"))
        self.assertEqual(out.get("error"), "not_found")

    def test_the_retry_costs_at_most_a_couple_of_list_reads(self):
        svc, client = service()
        asyncio.run(svc.query(
            request="bvx-testvm01은 어느 데이터스토어를 쓰고 네트워크는 어디에 붙어 있어?",
            name="bvx-testvm01"))
        listings = [c for c in client.sent if "names=" in c]
        self.assertLessEqual(len(listings), 4, client.sent)


if __name__ == "__main__":
    unittest.main()
