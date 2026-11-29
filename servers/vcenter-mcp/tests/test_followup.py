""""구체적인 해결 방법 VMware KB 문서를 확인" after an answer, a two-name
comparison without digits, and a top-N that exceeds what exists -- three
Playground findings of 2026-10-16."""
import asyncio
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                            # noqa: E402
from vcenter_mcp.config import Config                         # noqa: E402
from vcenter_mcp.followup import (asks_for_solution, asked_top,  # noqa: E402
                                  note_short_top, solution_query)
from vcenter_mcp.handoff import Handoff                       # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                   # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result        # noqa: E402
from vcenter_mcp.turn_memory import names_to_compare          # noqa: E402


class TestTheSentence(unittest.TestCase):
    def test_subjectless_asks_are_follow_ups(self):
        for s in ("구체적인 해결 방법 VMware KB 문서를 확인", "해결 방법 알려줘", "원인이 뭐야",
                  "조치 방법은?", "KB 문서 보여줘", "how to fix this?"):
            self.assertTrue(asks_for_solution(s), s)

    def test_a_sentence_with_its_own_subject_is_not(self):
        for s in ("KB 456648", "p.790 문서 확인", "VMware Tools 안 뜨는 원인이 뭐야",
                  "bvx-dev 해결 방법", "나머지 보여줘", "VM 목록 보여줘"):
            self.assertFalse(asks_for_solution(s), s)

    def test_the_search_drops_object_names(self):
        q = solution_query("bvx-dev 과 bvx-mcp 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        self.assertNotIn("bvx", q)
        self.assertIn("해결 방법", q)


class TestCompareNamesWithoutDigits(unittest.TestCase):
    def test_korean_hyphenated_names_compare(self):
        # "bvx-mcp과 ks-dsm를 나란히 비교해줘" -> "확인되지 않습니다": neither
        # name carries a digit, and the compare rule wanted one.
        self.assertEqual(names_to_compare("bvx-mcp과 ks-dsm를 나란히 비교해줘"), ["bvx-mcp", "ks-dsm"])
        self.assertEqual(names_to_compare("bvx-testvm01과 ks-llmtest3win을 비교"),
                         ["bvx-testvm01", "ks-llmtest3win"])

    def test_product_words_are_not_names(self):
        self.assertEqual(names_to_compare("power-off 된 VM 과 read-only 를 비교"), [])


class TestTopNShortfall(unittest.TestCase):
    def test_the_asked_count(self):
        self.assertEqual(asked_top("호스트 메모리 사용률 상위 5개는? (top 5 hosts by memory usage)"), 5)
        self.assertEqual(asked_top("스냅샷 3개 이상인 VM"), 0)
        self.assertEqual(asked_top("VM 목록 10개"), 0)

    def test_fewer_rows_than_asked_is_said_in_the_headline(self):
        r = {"ok": True, "headline": "전체 4대 중 4대를 표시합니다.", "data": [1, 2, 3, 4]}
        note_short_top(r, "메모리 사용률 상위 5대 호스트", 4)
        self.assertIn("상위 5대를 요청하셨지만 전체가 4대뿐", r["headline"])
        r = {"ok": True, "headline": "전체 9개 중 5개를 표시합니다.", "data": [1] * 5}
        note_short_top(r, "여유 공간 상위 5개 데이터스토어", 5)
        self.assertNotIn("요청하셨지만", r["headline"])


class TestTheService(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        demo_dryrun.build(2800)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800,
                     enable_vim=True, lean_tools=True, turn_memory="global", handoff_dir=self.dir)
        self.svc = ToolService(cfg, index, demo_dryrun.Rest())
        self.svc.vim = demo_dryrun.Vim()
        self.nsx = Handoff(self.dir, "nsx", "nsx_query")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_nothing_to_refer_to_asks_for_the_problem_in_korean(self):
        out = self._ask("구체적인 해결 방법 VMware KB 문서를 확인")
        self.assertEqual(out.get("error"), "no_previous_question", out)
        self.assertIn("한 문장으로", out["suggested_reply"])

    def test_the_last_question_is_remembered_and_the_rest_is_not(self):
        self._ask("VM 목록 보여줘")
        self._ask("나머지 보여줘")
        self.assertEqual(self.svc._last_question[0], "VM 목록 보여줘")

    def test_handed_over_when_nsx_answered_last(self):
        self._ask("VM 목록 보여줘")
        time.sleep(0.01)
        self.nsx.note_answer()
        out = self._ask("구체적인 해결 방법 VMware KB 문서를 확인")
        self.assertEqual(out.get("redirect"), "other_tool", out)
        self.assertIn("nsx_query", out["note"])
        self.assertNotIn("suggested_reply", out)


if __name__ == "__main__":
    unittest.main()
