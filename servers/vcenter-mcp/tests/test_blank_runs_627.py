"""Issue #627 (main da9f6bc): "알림" + 20,000 blanks held the gateway's pre_route 4.2 s (100,000 blanks: 106 s).

The sentence patterns read "\\s*(…)?\\s*" in many places; with a long blank run between, each such pair costs the
square of the run (some, with three or four optional words in a row, far more). Two things now:
  1. fold_blank_runs at the door of query (and of the gateway): a run of more than BLANK_RUN blanks is cut to
     BLANK_RUN, so every run a pattern meets is short.
  2. The patterns that cost more than the square of a run (a cut run of 32 still made them slow) take the blanks
     inside the optional group -- "\\s*(?:(?:은|는)\\s*)?" in place of "\\s*(?:은|는)?\\s*" -- the same sentences
     with the same spans (12,641 sentences of the question files, the tests and the doc set, each also with its
     blanks widened, compared before and after).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_blank_runs_627
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp import kb, tools, vim_client, vm_detail  # noqa: E402
from vcenter_mcp.config import Config                     # noqa: E402
from vcenter_mcp.spec_index import ApiIndex               # noqa: E402

# Each pattern with the sentence that made it slow and one it must still take.
SLOW = (
    ("_ALERT_MEANING", "알림", "x", "vAPI 경보는 무슨 뜻이야?"),
    ("_LIVE_FAULT", "오류", "x", "오류 난 거 있어?"),
    ("_PRODUCT_FACT", "디폴트", "x", "디폴트 값은 얼마야?"),
    ("_VSAN_POLICY", "ftt", "", "FTT = 2 정책 가능해?"),
)
LIMIT = 1.0   # seconds; before the change each of these took minutes on 20,000 blanks


def timed(fn, *args):
    start = time.perf_counter()
    fn(*args)
    return time.perf_counter() - start


class TestFold(unittest.TestCase):

    def test_long_runs_are_cut_and_short_ones_kept(self):
        self.assertEqual(kb.BLANK_RUN, 32)
        for keep in ("", "esx08 알림 보여줘", "a" + " " * 32 + "b", "줄1\n\n줄2", "    def f():\n        return 1"):
            self.assertEqual(kb.fold_blank_runs(keep), keep)
        self.assertEqual(kb.fold_blank_runs("알림" + " " * 20000 + "x"), "알림" + " " * 32 + "x")
        self.assertEqual(kb.fold_blank_runs("a" + "\n" + " " * 50 + "b"), "a" + "\n" + " " * 31 + "b")
        self.assertIsNone(kb.fold_blank_runs(None))

    def test_fold_itself_is_linear(self):
        self.assertLess(timed(kb.fold_blank_runs, ("알림" + " " * 31) * 5000), LIMIT)
        self.assertLess(timed(kb.fold_blank_runs, "알림" + " " * 200000 + "x"), LIMIT)


class TestPatterns(unittest.TestCase):

    def test_still_take_their_sentences(self):
        for name, _, _, sentence in SLOW:
            with self.subTest(name):
                self.assertTrue(getattr(kb, name).search(sentence))

    def test_linear_on_a_long_run(self):
        for name, word, tail, _ in SLOW:
            for blank in (" ", "\n"):
                with self.subTest(name, blank=repr(blank)):
                    self.assertLess(timed(getattr(kb, name).findall, word + blank * 20000 + tail), LIMIT)

    def test_objects_before_eul_reul_bounded(self):
        self.assertEqual(kb.object_phrases("엣지 클러스터를 늘려도 돼?"),
                         kb.object_phrases("엣지 클러스터" + " " * 32 + "를 늘려도 돼?"))
        # 5,000 blanks, not 20,000: the bounded pattern is linear but slow per blank (20,000: 0.35-0.48 s, over 1 s on a
        # loaded runner), and "\s*" in its place takes 5 s at 5,000 where 20,000 did not end in 120 s -- a failure, not a hang.
        self.assertLess(timed(kb.object_phrases, "을" + " " * 5000 + "x"), LIMIT)


class TestVcenterOnly(unittest.TestCase):

    # The same sentence without the cut at query's door (the six patterns still fixed) took 0.36 s at 4,000 blanks,
    # 1.6 s at 8,000 and 12.9 s at 20,000 -- some other pattern on the way is still square in a run. 12,000 fails
    # this limit in a few seconds; a run that never ends would not fail at all (631-5).
    DOOR_RUN = 12000

    def test_query_folds_at_its_door(self):
        # Importing the cut proves nothing: with the line at query's door gone this passed (631-3). So ask the demo
        # service, and look at the sentence the body of query was handed.
        self.assertIs(tools.fold_blank_runs, kb.fold_blank_runs)
        demo_dryrun.build(2800)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True,
                     lean_tools=True, turn_memory="none")
        svc = tools.ToolService(cfg, index, demo_dryrun.Rest())
        svc.vim = demo_dryrun.Vim()
        seen = []
        body = svc._query_body

        async def spy(request, *args, **kwargs):
            seen.append(request)
            return await body(request, *args, **kwargs)
        svc._query_body = spy
        asyncio.run(svc.query(request="알림 보여줘"))   # the first call pays a one-time 0.6 s that is not the sentence's
        seen.clear()
        start = time.perf_counter()
        asyncio.run(svc.query(request="왜" + " " * self.DOOR_RUN + "x"))
        took = time.perf_counter() - start
        self.assertEqual(seen, ["왜" + " " * kb.BLANK_RUN + "x"])
        self.assertLess(took, LIMIT)

    def test_bare_info(self):
        for keep in ("정보 알려줘", "VM 정보 좀 보여 주세요?", "가상 머신의 정보"):
            self.assertTrue(vm_detail._BARE_INFO.search(keep), keep)
        self.assertFalse(vm_detail._BARE_INFO.search("정보 전부 알려줘"))
        self.assertLess(timed(vm_detail._BARE_INFO.search, "정보" + " " * 20000 + "x"), LIMIT)

    def test_called_other(self):
        self.assertTrue(vim_client._CALLED_OTHER.match(" 의 클러스터"))
        self.assertTrue(vim_client._CALLED_OTHER.match("호스트"))
        self.assertLess(timed(vim_client._CALLED_OTHER.match, "\n" * 20000 + "x"), LIMIT)   # read with match at one place


if __name__ == "__main__":
    unittest.main()
