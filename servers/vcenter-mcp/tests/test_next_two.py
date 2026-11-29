"""Every answer offers at least two things to ask next, never the question
just asked. "VCF 9.1 문서 p.790 요약해줘" came back under its own outline,
with only one other line (2026-10-07)."""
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


class TestAtLeastTwoNext(unittest.TestCase):
    def setUp(self):
        demo_dryrun.build(2800)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800,
                     enable_vim=True, lean_tools=True, turn_memory="global", kb_source="")
        self.svc = ToolService(cfg, index, demo_dryrun.Rest())
        self.svc.vim = demo_dryrun.Vim()

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_a_profile_answer_offers_two(self):
        out = self._ask("bvx-testvm01 정보 전부 알려줘")
        self.assertTrue(out.get("ok"), out)
        self.assertGreaterEqual(len(out.get("next") or []), 2, out.get("next"))

    def test_an_empty_answer_offers_two(self):
        out = self._ask("bvx-testvm01 스냅샷 있어?")
        self.assertGreaterEqual(len(out.get("next") or []), 2, out.get("next"))

    def test_the_question_asked_is_never_offered(self):
        for q in ("VM 목록 보여줘", "꺼져 있는 VM만 보여줘", "데이터스토어 목록 보여줘"):
            out = self._ask(q)
            self.assertFalse([n for n in out.get("next") or [] if suggest._same_question(n, q)], (q, out.get("next")))
            self.assertGreaterEqual(len(out.get("next") or []), 2, (q, out.get("next")))

    def test_every_fallback_answers(self):
        for key, (ko, en) in suggest.FALLBACK_QUESTIONS.items():
            for q in ko + en:
                out = self._ask(q)
                self.assertTrue(out.get("ok") and not out.get("error"), (key, q, out))


if __name__ == "__main__":
    unittest.main()
