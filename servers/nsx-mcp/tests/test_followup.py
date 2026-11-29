""""구체적인 해결 방법 VMware KB 문서를 확인" after an answer: the remedy for
the question answered last, from the documents -- not a question back.

PAIS opens a session per turn, so the model saw the sentence alone and asked
the user what problem they meant (2026-10-16). The server remembers.
"""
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
from nsx_mcp.config import Config                             # noqa: E402
from nsx_mcp.followup import asks_for_solution, solution_query  # noqa: E402
from nsx_mcp.handoff import Handoff                           # noqa: E402
from nsx_mcp.spec_index import ApiIndex                       # noqa: E402
from nsx_mcp.tools import ToolService, slim_result            # noqa: E402


class TestTheSentence(unittest.TestCase):
    def test_subjectless_asks_are_follow_ups(self):
        for s in ("구체적인 해결 방법 VMware KB 문서를 확인", "해결 방법 알려줘", "원인이 뭐야",
                  "조치 방법은?", "KB 문서 보여줘", "이 문제의 해결 방법을 KB 에서 찾아줘",
                  "그래서 어떻게 해결해?", "how to fix this?"):
            self.assertTrue(asks_for_solution(s), s)

    def test_a_sentence_with_its_own_subject_is_not(self):
        for s in ("KB 456648", "p.790 문서 확인", "NSX 터널이 안 뜨는 원인이 뭐야",
                  "방화벽 규칙 해결 방법 알려줘", "bvx-dev 해결 방법", "나머지 보여줘",
                  "세그먼트 목록 보여줘", "인증서 만료 오류 해결 방법"):
            self.assertFalse(asks_for_solution(s), s)

    def test_the_search_drops_object_names(self):
        q = solution_query("bvx-dev 과 bvx-mcp 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        self.assertNotIn("bvx", q)
        self.assertIn("방화벽 규칙", q)
        self.assertIn("해결 방법", q)


class TestTheService(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                     lean_tools=True, read_only=True, spec_source="/nonexistent",
                     handoff_dir=self.dir)
        self.svc = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())
        self.vcenter = Handoff(self.dir, "vcenter", "vcenter_query")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_nothing_to_refer_to_asks_for_the_problem_in_korean(self):
        out = self._ask("구체적인 해결 방법 VMware KB 문서를 확인")
        self.assertEqual(out.get("error"), "no_previous_question", out)
        self.assertIn("한 문장으로", out["suggested_reply"])

    def test_the_last_question_is_remembered_and_the_rest_is_not(self):
        self._ask("세그먼트 목록 보여줘")
        self._ask("나머지 보여줘")
        self.assertEqual(self.svc._last_question[0], "세그먼트 목록 보여줘")

    def test_handed_over_when_the_other_server_answered_last(self):
        self._ask("세그먼트 목록 보여줘")
        time.sleep(0.01)
        self.vcenter.note_answer()
        out = self._ask("구체적인 해결 방법 VMware KB 문서를 확인")
        self.assertEqual(out.get("redirect"), "other_tool", out)
        self.assertIn("vcenter_query", out["note"])
        self.assertIn("구체적인 해결 방법", out["note"])
        self.assertNotIn("suggested_reply", out)

    def test_without_documents_it_says_so_for_that_question(self):
        self._ask("web-01 과 db-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        out = self._ask("구체적인 해결 방법 VMware KB 문서를 확인")
        # No KB tar in this fixture: the Korean "ask for the problem" reply,
        # never a guess and never a question back about which VMs.
        self.assertTrue(out.get("error") or out.get("source") == "kb", out)
        self.assertNotIn("이름을 알려", str(out))


if __name__ == "__main__":
    unittest.main()
