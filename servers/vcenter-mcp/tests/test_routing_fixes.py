"""실환경 게이트가 잡아낸 라우팅 사고들.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_routing_fixes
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


def op(oid, summary, params=None):
    return {"get": {"operationId": oid, "summary": summary,
                    "parameters": params or [],
                    "responses": {"200": {"description": "ok"}}}}


def pp(n):
    return [{"name": n, "in": "path", "required": True,
             "schema": {"type": "string"}}]


NAMES = [{"name": "names", "in": "query",
          "schema": {"type": "array", "items": {"type": "string"}}}]

SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
    "/api/vcenter/vm": op("list_vm", "list virtual machines", NAMES),
    "/api/vcenter/vm/{vm}": op("get_vm", "virtual machine details", pp("vm")),
    "/api/vcenter/vm/{vm}/power": op("get_power", "power state", pp("vm")),
    # 같은 단어가 더 깊은 경로에도 나온다. 예전에는 이것 때문에 영역이 둘로
    # 갈려 상세로 물러났다.
    "/api/vcenter/vm/{vm}/guest/power": op("get_guest_power", "guest power",
                                           pp("vm")),
    "/api/vcenter/vm/{vm}/hardware/cdrom": op("list_cdrom", "cdrom devices",
                                              pp("vm")),
    # 이름으로 거를 수 없는 컬렉션. 검색이 이쪽을 고르면 예전에는 이름을
    # 무시하고 이 목록을 통째로 답으로 냈다.
    "/api/vcenter/namespace-management/clusters": op(
        "list_ns", "namespace management clusters information"),
    # 전원이라는 말에 걸리는 엉뚱한 컬렉션.
    "/api/appliance/shutdown": op("get_shutdown", "shutdown power off status"),
}}

VM_DETAIL = {"name": "bvx-testvm01", "power_state": "POWERED_OFF",
             "cpu": {"count": 2}, "memory": {"size_MiB": 4096}}


class Client:
    def __init__(self):
        self.sent = []

    async def send(self, prepared):
        self.sent.append(prepared.describe())
        path = prepared.url.split("://", 1)[-1].split("/", 1)[-1].split("?")[0]
        if path == "api/vcenter/vm":
            wanted = prepared.query.get("names") or []
            rows = [{"vm": "vm-25051", "name": "bvx-testvm01"}]
            return 200, ([r for r in rows if r["name"] in wanted]
                         if wanted else rows), {}
        if path.endswith("/power"):
            return 200, {"state": "POWERED_OFF"}, {}
        if path.endswith("/cdrom"):
            return 200, [{"cdrom": "16000", "label": "CD/DVD drive 1"}], {}
        if path == "api/vcenter/namespace-management/clusters":
            return 200, [{"cluster": "domain-c7", "name": "wcp-1"}], {}
        if path == "api/appliance/shutdown":
            return 200, {"action": ""}, {}
        return 200, VM_DETAIL, {}


def service():
    index = ApiIndex()
    index.add_spec(SPEC, "vcenter")
    client = Client()
    return ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                              max_response_chars=4000), index, client), client


def used(out):
    return (out.get("used_detail") or out.get("used") or {}).get("op_id")


class TestRouting(unittest.TestCase):
    def test_power_only_goes_to_the_power_endpoint(self):
        # 같은 단어가 /guest/power 에도 있어 영역이 둘로 갈렸고, 그때마다 VM
        # 상세 전체가 나갔다. 사용자가 부른 것은 한 마디짜리 쪽이다.
        svc, _ = service()
        out = asyncio.run(svc.query(request="bvx-testvm01 전원 상태만 알려줘",
                                    name="bvx-testvm01"))
        self.assertEqual(used(out), "get_api_vcenter_vm_vm_power")

    def test_cd_dvd_is_read_as_cdrom(self):
        # 스펙의 경로 단어는 cdrom 이고 사람은 CD/DVD 라고 쓴다.
        svc, _ = service()
        terms = svc._search_terms("bvx-testvm01 CD/DVD 연결되어 있어?")
        self.assertIn("cdrom", terms)

    def test_the_cdrom_word_reaches_the_cdrom_endpoint(self):
        svc, _ = service()
        out = asyncio.run(svc.query(request="bvx-testvm01 cdrom 연결되어 있어?",
                                    name="bvx-testvm01"))
        self.assertEqual(used(out), "get_api_vcenter_vm_vm_hardware_cdrom")

    def test_a_collection_that_cannot_filter_by_name_is_not_the_answer(self):
        # "bvx-testvm01 정보 전부 알려줘" 가 namespace 목록을 답으로 냈다.
        # 이름으로 거를 수 없는 컬렉션은 이름 질의의 답이 될 수 없다.
        svc, _ = service()
        out = asyncio.run(svc.query(request="bvx-testvm01 정보 전부 알려줘",
                                    name="bvx-testvm01"))
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out["data"]["name"], "bvx-testvm01")
        self.assertNotIn("namespace", str(out.get("used")))

    def test_a_korean_vm_list_question_stays_on_the_vm_collection(self):
        # "켜져 있는 VM만 골라서..." 가 /api/appliance/shutdown 을 골랐다.
        # 켜짐과 전원이 그쪽에 걸린 것인데, 문장에는 VM 이라고 적혀 있다.
        svc, _ = service()
        out = asyncio.run(svc.query(
            request="켜져 있는 VM만 골라서 이름이랑 CPU 개수를 표로 정리해줘"))
        self.assertEqual(out["used"]["op_id"], "get_api_vcenter_vm")


class TestServerInfoReportsTheCap(unittest.TestCase):
    """응답이 크다고 걸릴 때 제일 먼저 볼 값이 응답 안에 있어야 한다."""

    def test_the_build_is_visible(self):
        # 배포가 됐는지 서버가 스스로 답해야 한다. 디스크의 어느 경로를 재느냐는
        # 사람이 정하는 것이고, 그래서 압축을 푼 자리를 재고 배포됐다고 착각한 적이
        # 있다.
        from vcenter_mcp.build import source_hash
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")

        class Health:
            async def health(self):
                return {"reachable": True}

        svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                                 max_response_chars=4000), index, Health())
        out = asyncio.run(svc.server_info())
        self.assertEqual(out["build"], source_hash())
        self.assertRegex(out["build"], r"^[0-9a-f]{12}$")

    def test_the_cap_is_visible(self):
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")

        class Health:
            async def health(self):
                return {"reachable": True}

        svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p",
                                 max_response_chars=2800), index, Health())
        out = asyncio.run(svc.server_info())
        self.assertEqual(out["limits"]["max_response_chars"], 2800)


class TestEmptyColumns(unittest.TestCase):
    """이 환경에서 한 번도 채워지지 않는 열은 표에서 뺀다."""

    def test_an_all_empty_column_is_dropped(self):
        from vcenter_mcp.vc_client import drop_empty_columns
        rows = [{"vm": "a", "snapshot": "s1", "description": ""},
                {"vm": "b", "snapshot": "s2", "description": ""}]
        out = drop_empty_columns(rows)
        self.assertNotIn("description", out[0])
        self.assertIn("snapshot", out[0])

    def test_zero_and_false_are_values_not_emptiness(self):
        from vcenter_mcp.vc_client import drop_empty_columns
        rows = [{"name": "a", "snapshots": 0, "connected": False},
                {"name": "b", "snapshots": 0, "connected": False}]
        out = drop_empty_columns(rows)
        self.assertIn("snapshots", out[0])
        self.assertIn("connected", out[0])

    def test_a_column_with_one_value_survives(self):
        from vcenter_mcp.vc_client import drop_empty_columns
        rows = [{"vm": "a", "note": ""}, {"vm": "b", "note": "keep me"}]
        out = drop_empty_columns(rows)
        self.assertIn("note", out[0])


if __name__ == "__main__":
    unittest.main()


class TestSayingHowManyRowsYouShowed(unittest.TestCase):
    """말과 표가 어긋나면 사용자는 다섯 대가 전부인지 알 수 없다.

    실환경: 서버가 20행을 보냈는데 모델은 "20개를 보여드리고 있습니다" 라고
    쓰고 표에는 5줄만 그렸다.
    """

    def test_a_long_table_carries_the_instruction(self):
        from vcenter_mcp.tools import display_hint
        hint = display_hint(20)
        self.assertIn("two numbers", hint)
        self.assertIn("drew", hint)

    def test_the_opening_line_is_told_to_carry_the_total_only(self):
        # 실환경: 첫 문장 "20대를 보여드리고 있습니다" 와 각주 "처음 5대만
        # 표시" 가 한 답변 안에서 부딪혔다. 첫 문장은 표보다 먼저 쓰이므로
        # 거기 적은 "보여주는 수" 는 지킬 수 없는 약속이다.
        from vcenter_mcp.tools import display_hint
        hint = display_hint(20, 127)
        self.assertIn("127", hint)
        # 이 결과가 몇 행을 실어 왔는지는 사용자에게 말하지 않는다.
        self.assertNotIn("20 rows", hint)
        self.assertIn("two numbers", hint)
        self.assertIn("never", hint.lower())

    def test_a_short_table_does_not(self):
        from vcenter_mcp.tools import display_hint
        self.assertEqual(display_hint(5), "")

    def test_the_row_count_survives_the_compact_form(self):
        from vcenter_mcp.tools import row_count
        compact = {"_format": "columns+rows", "columns": ["a"],
                   "rows": [[1], [2], [3]]}
        self.assertEqual(row_count(compact), 3)
        self.assertEqual(row_count([{"a": 1}, {"a": 2}]), 2)
        self.assertEqual(row_count({"a": 1}), 0)


class TestStoppingTheThreeStepFlowOnReads(unittest.TestCase):
    """읽기 질문이 describe → invoke 로 가면 그 턴은 죽는다.

    실환경: 인증서 질문이 vcenter_query 를 거치지 않고 describe → invoke 로
    갔고, 세 번째 호출이 잘려 턴이 죽었다. describe 응답에서 멈춰 세운다.
    """

    def test_a_read_describe_points_back_at_the_one_call_path(self):
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.config import Config
        from vcenter_mcp.tools import ToolService
        spec = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
            "/api/vcenter/thing": {"get": {"operationId": "get_thing",
                                           "summary": "read a thing",
                                           "parameters": [],
                                           "responses": {"200": {"description": "ok"}}}},
        }}
        index = ApiIndex()
        index.add_spec(spec, "vcenter")
        svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p"),
                          index, None)
        out = svc.describe_api(op_id="get_api_vcenter_thing")
        self.assertIn("read_hint", out)
        self.assertIn("vcenter_query", out["read_hint"])


class TestCertificateBodiesBecomeFacts(unittest.TestCase):
    """인증서 본문은 답이 아니다. 발급자와 만료일이 답이다.

    실환경: /certificate-management/vcenter/signing-certificate 가 PEM 을
    통째로 돌려줬다. 수천 자라 응답이 잘렸고, 남은 것은 의미 없는 base64
    조각이었다. 모델은 쓸 것이 없어 같은 호출을 반복하다 턴이 죽었다.
    """

    PEM = ("-----BEGIN CERTIFICATE-----\n"
           + "MIIB" + "A" * 900 + "\n-----END CERTIFICATE-----\n")

    def test_an_unparseable_body_is_replaced_not_carried(self):
        from vcenter_mcp.vc_client import summarize_certificates
        out = summarize_certificates({"cert_chain": [self.PEM]})
        self.assertNotIn("MIIB", str(out))
        self.assertIn("omitted", str(out))

    def test_a_real_certificate_becomes_issuer_and_expiry(self):
        import subprocess, tempfile, os as _os
        from vcenter_mcp.vc_client import summarize_certificates
        with tempfile.TemporaryDirectory() as tmp:
            crt = _os.path.join(tmp, "c.pem")
            key = _os.path.join(tmp, "k.pem")
            done = subprocess.run(
                ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-keyout",
                 key, "-out", crt, "-days", "30", "-nodes", "-subj",
                 "/CN=vc.example.lab"], capture_output=True)
            if done.returncode != 0:
                self.skipTest("openssl not available")
            with open(crt) as handle:
                pem = handle.read()
        out = summarize_certificates({"cert_chain": [pem]})
        row = out["cert_chain"][0]
        if isinstance(row, str):
            self.skipTest("cryptography not installed")
        self.assertIn("vc.example.lab", row["subject"])
        self.assertIn("expires", row)
        self.assertFalse(row["expired"])

    def test_ordinary_payloads_are_untouched(self):
        from vcenter_mcp.vc_client import summarize_certificates
        rows = [{"name": "vm-01", "power_state": "POWERED_ON"}]
        self.assertEqual(summarize_certificates(rows), rows)


class TestPinnedRoutes(unittest.TestCase):
    """답이 어디 있는지 아는 질문은 검색에 맡기지 않는다.

    실환경: "인증서 만료 상태 확인" 이 흔한 낱말 'status' 때문에
    /api/vcenter/deployment/size/status 로 가서 500 을 받았다. 순위 보정을
    두 번 했지만 실제 스펙에서는 부족했다.
    """

    def test_certificate_questions_are_pinned(self):
        from vcenter_mcp.tools import pinned_route
        for text in ("현재 vCenter의 인증서 만료 상태 확인",
                     "vCenter 어플라이언스의 현재 인증서 상태 확인",
                     "check current vCenter certificate expiration status",
                     "인증서 발급자와 유효기간 알려줘"):
            self.assertIn("certificate-management", pinned_route(text), text)

    def test_everything_else_still_goes_through_search(self):
        from vcenter_mcp.tools import pinned_route
        for text in ("VM 목록 보여줘", "데이터스토어 여유 공간",
                     "KB 318968 해결 방법", "호스트 목록이랑 연결 상태"):
            self.assertEqual(pinned_route(text), "", text)

    def test_the_pinned_answer_says_which_certificate_it_is(self):
        import asyncio
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.config import Config
        from vcenter_mcp.tools import ToolService
        spec = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
            "/api/vcenter/certificate-management/vcenter/tls": {
                "get": {"operationId": "tls", "summary": "tls certificate",
                        "parameters": [],
                        "responses": {"200": {"description": "ok"}}}}}}
        index = ApiIndex()
        index.add_spec(spec, "vcenter")

        class Client:
            async def send(self, prepared):
                return 200, {"subject": "CN=vc.lab"}, {}

            async def health(self):
                return {}

        svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p"),
                          index, Client())
        out = asyncio.run(svc.query(request="인증서 만료 상태 확인"))
        self.assertEqual(out["used"]["matched_by"], "pinned route")
        self.assertIn("signing certificate", out["note"])
