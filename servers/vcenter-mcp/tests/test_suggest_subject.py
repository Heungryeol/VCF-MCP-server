"""제안 문장은 그 자체로 질문이어야 한다.

턴마다 새 MCP 세션을 여는 플랫폼에서 "꺼져 있는 것만 보여줘" 는 주어 없는
문장이다. 2026-10-02 Gemma 4 는 그것을 받아 도구를 부르지 않고 되물었고,
서버에 그대로 보냈어도 검색은 클러스터 목록을 골랐다. 그래서 제안마다
주어를 박고, 서버가 낸 제안은 **기억 없는 새 서비스**에서도 답이 나와야 한다.
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                            # noqa: E402
from vcenter_mcp import suggest                               # noqa: E402
from vcenter_mcp.config import Config                         # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                   # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result        # noqa: E402

CONTINUE = {"나머지 보여줘", "show the rest"}


def fresh() -> ToolService:
    demo_dryrun.build(2800)
    index = ApiIndex()
    index.add_spec(demo_dryrun.SPEC, "vcenter")
    cfg = Config(vc_host="vc", vc_user="u", vc_password="p",
                 max_response_chars=2800, enable_vim=True, lean_tools=True,
                 turn_memory="global")
    svc = ToolService(cfg, index, demo_dryrun.Rest())
    svc.vim = demo_dryrun.Vim()
    return svc


def ask(svc, sentence):
    return slim_result(asyncio.run(svc.query(request=sentence, limit=15)))


class TestEverySuggestionCarriesItsSubject(unittest.TestCase):
    def test_vm_columns_name_the_vm(self):
        picked = suggest.for_rows(columns=["name", "cpu_count", "memory_GiB"])
        self.assertTrue(picked)
        self.assertTrue(all("VM" in p for p in picked), picked)

    def test_datastore_columns_name_the_datastore(self):
        picked = suggest.for_rows(columns=["name", "type", "free_pct"])
        self.assertTrue(picked)
        self.assertTrue(all("데이터스토어" in p for p in picked), picked)

    def test_a_table_whose_subject_is_unknown_offers_no_column_question(self):
        # 주어를 모르면 열 제안을 내지 않는다 -- 주어 없는 문장은 엉뚱한
        # 컬렉션으로 간다. 이어보기만 남는다.
        picked = suggest.for_rows(columns=["name", "power_state"],
                                  has_more=True)
        self.assertEqual(picked, ["나머지 보여줘"])

    def test_the_subject_comes_from_the_operation_first(self):
        self.assertEqual(suggest.subject_of(
            used={"op_id": "get_api_vcenter_datastore"},
            columns=["name", "cpu_count"]), "datastore")

    def test_then_from_the_columns(self):
        self.assertEqual(suggest.subject_of(
            used={"source": "vsphere-sdk"}, columns=["name", "tools_status"]),
            "vm")

    def test_then_from_the_sentence(self):
        self.assertEqual(suggest.subject_of(
            used=None, columns=["name"], request="호스트 목록 보여줘"), "host")

    def test_a_profile_question_carries_the_object_name(self):
        picked = suggest.for_profile(fields=["name", "hardware_disk"],
                                     name="bvx-testvm01")
        self.assertEqual(picked, ["bvx-testvm01 디스크 목록 보여줘"])

    def test_a_markdown_table_is_counted_by_its_rows(self):
        data = {"_format": "markdown",
                "table": "| name |\n|---|\n| a |\n| b |\n| c |\n| d |"}
        self.assertEqual(suggest.row_count_of(data), 4)


class TestEverySuggestionIsAnswerableAlone(unittest.TestCase):
    """서버가 낸 제안을 **기억 없는** 새 서비스에 그대로 넣어도 답이 나온다."""

    SEEDS = ("VM 목록 보여줘", "데이터스토어 목록이랑 용량 보여줘",
             "호스트 목록 보여줘", "VMware Tools 상태 보여줘",
             "켜져 있는 VM만 골라서 이름이랑 CPU 개수, 메모리 크기를 표로",
             "list virtual machines", "list hosts", "show VMware Tools status")

    def test_each_offered_question_gets_its_own_answer(self):
        offered = 0
        for seed in self.SEEDS:
            out = ask(fresh(), seed)
            for q in out.get("next", []):
                if q in CONTINUE:
                    continue
                offered += 1
                ans = ask(fresh(), q)
                head = ans.get("headline", "")
                self.assertTrue(ans.get("ok") and not ans.get("error"),
                                (seed, q, ans))
                if "개 보여줘" in q or q.startswith("top"):
                    self.assertRegex(head, r"[35](대|개)를 표시", (seed, q, head))
                elif "만 보여줘" in q or "powered-off" in q or "not running" in q:
                    self.assertIn("해당", head, (seed, q, head))
        self.assertGreaterEqual(offered, 10)

    def test_a_vm_list_offers_two(self):
        out = ask(fresh(), "VM 목록 보여줘")
        self.assertGreaterEqual(
            len([q for q in out.get("next", []) if q not in CONTINUE]), 2, out)

    def test_an_sdk_sweep_offers_too(self):
        # Tools 상태는 SDK 전수 조회 경로다. 전에는 REST 경로만 제안을 붙였다.
        out = ask(fresh(), "VMware Tools 상태 보여줘")
        self.assertIn("VMware Tools 가 안 도는 VM만 보여줘", out.get("next", []), out)


if __name__ == "__main__":
    unittest.main()
