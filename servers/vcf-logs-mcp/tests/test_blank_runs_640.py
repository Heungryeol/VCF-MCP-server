"""Issue #640 item 2 (Logs): the server run alone -- no gateway to cut the sentence first -- took 8-11 s on any word
+ 20,000 blanks (timewin._HOUR and others, square in a blank run), and "다음" + 2,000 blanks 24 s (_BROWSE_NEXT, three
"\\s*(…)?\\s*" in a row: the cube of the run).

Two things, as vCenter·NSX did for #627:
  1. fold_blank_runs at the three doors (query, incident, correlate), for request, name and alert: a run of more than
     BLANK_RUN blanks is cut to BLANK_RUN.
  2. _BROWSE_NEXT takes the blanks inside each optional word -- "(?:(?:도|은|…)\\s*)?" -- the same sentences
     (89,392 compared, the question files, the tests, the doc set and every "다음 10줄 보여줘" shape, with widened blanks).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_blank_runs_640
"""
from __future__ import annotations

import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from logs_mcp import service as S                          # noqa: E402
from test_logs import FakeClient, run, service             # noqa: E402

LIMIT = 1.0   # seconds; main takes about 12 s on the _BROWSE_NEXT sentence below and minutes on 20,000 blanks


# This process's own time: on a busy machine the clock on the wall ran past the second while the search itself took a tenth of one.
def timed(fn, *args):
    start = time.process_time()
    fn(*args)
    return time.process_time() - start


class TestFold(unittest.TestCase):

    def test_long_runs_are_cut_and_short_ones_kept(self):
        self.assertEqual(S.BLANK_RUN, 32)
        for keep in ("", "esx08 최근 1시간 로그", "a" + " " * 32 + "b", "줄1\n\n줄2"):
            self.assertEqual(S.fold_blank_runs(keep), keep)
        self.assertEqual(S.fold_blank_runs("다음" + " " * 20000 + "x"), "다음" + " " * 32 + "x")
        self.assertEqual(S.fold_blank_runs("a\n" + " " * 50 + "b"), "a\n" + " " * 31 + "b")
        for blank in ("\t", "　", "\xa0"):
            with self.subTest(blank=repr(blank)):
                self.assertEqual(S.fold_blank_runs("알림" + blank * 40 + "x"), "알림" + blank * 32 + "x")
        self.assertIsNone(S.fold_blank_runs(None))


class TestBrowseNext(unittest.TestCase):

    def test_still_takes_its_sentences(self):
        for said in ("다음", "다음 10줄 보여줘", "나머지 보여 주세요?", "이어서 5개도 줘", "더 봐", "계속 알려 줘.", "next", "show more"):
            with self.subTest(said):
                self.assertTrue(S._BROWSE_NEXT.match(said))
        for not_said in ("다음 오류 원인", "esx08 다음 로그", "나머지 호스트 상태"):
            with self.subTest(not_said):
                self.assertFalse(S._BROWSE_NEXT.match(not_said))

    def test_linear_on_a_long_run(self):
        # 1,600 blanks: the old pattern takes about 12 s here (800: 1.5 s) -- a failure, not a hang.
        self.assertLess(timed(S._BROWSE_NEXT.match, "다음" + " " * 1600 + "x"), LIMIT)


class TestTheDoors(unittest.TestCase):
    """Each door hands the rest of the server the cut text: the first check behind each door is spied on."""

    LONG = "다음" + " " * 20000 + "x"
    CUT = "다음" + " " * 32 + "x"

    def test_query(self):
        seen = []
        with mock.patch.object(S, "asks_next_page", side_effect=lambda r: seen.append(r) or False):
            start = time.process_time()
            run(service(FakeClient()).query(self.LONG, name="esx08" + " " * 100))
        self.assertEqual(seen[0], self.CUT)
        self.assertLess(time.process_time() - start, LIMIT)

    def test_incident(self):
        seen = []
        real = S.asks_security_certification
        with mock.patch.object(S, "asks_security_certification", side_effect=lambda r: seen.append(r) or real(r)):
            start = time.process_time()
            run(service(FakeClient()).incident(self.LONG, alert="x" + " " * 100 + "y"))
        self.assertEqual(seen[0], self.CUT)
        self.assertLess(time.process_time() - start, LIMIT)

    def test_correlate(self):
        seen = []
        real = S.asks_security_certification
        with mock.patch.object(S, "asks_security_certification", side_effect=lambda r: seen.append(r) or real(r)):
            start = time.process_time()
            run(service(FakeClient()).correlate(self.LONG, name="esx08"))
        self.assertEqual(seen[0], self.CUT)
        self.assertLess(time.process_time() - start, LIMIT)


if __name__ == "__main__":
    unittest.main()
