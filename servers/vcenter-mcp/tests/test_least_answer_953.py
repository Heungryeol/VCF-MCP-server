"""The least a table answer is, and the word on a cap set under it (#953 C-17, admin decision 12-23).

A fleet table is cut to the cap by columns and rows, never past one row, the line above it and the way to the rest. Under
VC_MAX_RESPONSE_CHARS=1000 that can be longer than the cap: it goes out as it is, and the operator is told -- the value is not refused.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_least_answer_953
"""
import asyncio
import os
import unittest
from unittest import mock

import demo_dryrun
from vcenter_mcp import server
from vcenter_mcp.config import LEAST_RESPONSE_CHARS, Config
from vcenter_mcp.tools import slim_result, wire_len

TABLES = ("VM 업타임 보여줘", "호스트 VMkernel 어댑터 보여줘", "호스트 빌드 버전 보여줘", "VM Tools 상태 보여줘", "호스트 물리 NIC 보여줘", "호스트 스토리지 경로 보여줘",
          "로그인 실패 이력 보여줘", "VM 스냅샷 목록 보여줘", "VM 게스트 IP 목록 보여줘", "VM 배치 보여줘", "VM별 데이터스토어 보여줘", "VM 디스크 사용량 보여줘",
          "VM 하드웨어 버전 보여줘")


def ask(question, cap):
    return slim_result(asyncio.run(demo_dryrun.build(cap).query(request=question, limit=15)))


class TestTheLeastATableIs(unittest.TestCase):
    def test_from_the_recommended_cap_up_every_table_fits(self):
        for cap in (LEAST_RESPONSE_CHARS, 2000, 2800):
            for q in TABLES:
                with self.subTest(q, cap=cap):
                    self.assertLessEqual(wire_len(ask(q, cap)), cap)

    def test_under_it_a_row_and_the_way_to_the_rest_stay(self):
        for q in TABLES:
            with self.subTest(q):
                got = ask(q, 400)
                self.assertGreater(wire_len(got), 400)                   # it goes over, and by no more than the least there is
                self.assertLessEqual(wire_len(got), LEAST_RESPONSE_CHARS)
                self.assertNotIn("error", got)
                self.assertEqual(got["data"]["table"].count("\n"), 2)     # the header, its rule and one row
                self.assertTrue(got["headline"])
                self.assertIn("나머지 보여줘", str(got["more"]) + got["note"])


class TestTheOperatorIsTold(unittest.TestCase):
    @staticmethod
    def config(**env):
        with mock.patch.dict(os.environ, dict({"VC_HOST": "vc.lab.test", "VC_USER": "u", "VC_PASSWORD": "p"}, **env)):
            for key in ("VC_MAX_RESPONSE_CHARS", "BRCM_MAX_MODEL_LEN", "BRCM_BASE_MODEL_LEN"):
                if key not in env:
                    os.environ.pop(key, None)
            return Config.from_env()

    def test_a_cap_under_it_is_said_and_used(self):
        config = self.config(VC_MAX_RESPONSE_CHARS="999")
        self.assertEqual(config.max_response_chars, 999)
        self.assertTrue(config.small_cap().startswith("VC_MAX_RESPONSE_CHARS is 999, under 1000: "), config.small_cap())
        self.assertFalse([p for p in config.validate() if "RESPONSE_CHARS" in p])      # not a configuration error: the server starts
        for env in ({}, {"VC_MAX_RESPONSE_CHARS": "1000"}, {"VC_MAX_RESPONSE_CHARS": "2000"},
                    {"VC_MAX_RESPONSE_CHARS": "600", "BRCM_MAX_MODEL_LEN": "32768"}):                 # 1200 after the scale
            with self.subTest(env):
                self.assertEqual(self.config(**env).small_cap(), "")

    def test_the_server_says_it_when_it_is_built(self):
        service = demo_dryrun.build(700)
        with self.assertLogs("vcenter_mcp", level="WARNING") as logs:
            server.build_server(service.config, service.index, service.client)
        self.assertEqual([m for m in logs.output if "VC_MAX_RESPONSE_CHARS is 700" in m], [f"WARNING:{server.log.name}:{service.config.small_cap()}"])
        service = demo_dryrun.build(1000)
        with mock.patch.object(server.log, "warning") as said:
            server.build_server(service.config, service.index, service.client)
        self.assertNotIn("RESPONSE_CHARS", str(said.mock_calls))


if __name__ == "__main__":
    unittest.main()
