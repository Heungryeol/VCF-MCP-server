"""Every answer offers at least two things to ask next, never the question
just asked (2026-10-07)."""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                            # noqa: E402
from nsx_mcp import suggest                                   # noqa: E402
from nsx_mcp.config import Config                             # noqa: E402
from nsx_mcp.query import FOLLOW_UPS                          # noqa: E402
from nsx_mcp.routes import match_route                        # noqa: E402
from nsx_mcp.spec_index import ApiIndex                       # noqa: E402
from nsx_mcp.tools import ToolService, slim_result            # noqa: E402


class TestAtLeastTwoNext(unittest.TestCase):
    def setUp(self):
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                     lean_tools=True, read_only=True, spec_source="/nonexistent")
        self.svc = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_every_route_has_two_follow_ups_that_route(self):
        for key, lines in FOLLOW_UPS.items():
            self.assertGreaterEqual(len(lines), 2, key)
            for line in lines:
                self.assertIsNotNone(match_route(line), (key, line))

    def test_the_question_asked_is_never_offered_and_two_remain(self):
        for q in ("보안 그룹 목록 보여줘", "세그먼트 목록 보여줘", "분산 방화벽 정책 목록 보여줘", "열린 알람 보여줘"):
            out = self._ask(q)
            self.assertTrue(out.get("ok"), (q, out))
            self.assertFalse([n for n in out.get("next") or [] if suggest._same_question(n, q)], (q, out.get("next")))
            self.assertGreaterEqual(len(out.get("next") or []), 2, (q, out.get("next")))

    def test_every_fallback_routes(self):
        for ko, en in suggest.FALLBACK_QUESTIONS.values():
            for q in ko:
                self.assertIsNotNone(match_route(q), q)


if __name__ == "__main__":
    unittest.main()
