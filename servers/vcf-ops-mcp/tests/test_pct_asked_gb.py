"""A percentage asked, a GB number answered: the answer says so (159 lab, 2026-11-19).

"ks-nsx9-edge-01 디스크 사용률" came back as 7.67 under "디스크 사용량" with a GB column -- a reader who asked for a
percentage took 7.67 for one. The unit was right; nothing said the question and the number were of different kinds.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_pct_asked_gb
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_name_rows_658 as T  # noqa: E402

SAID = "사용률(%) 지표가 아니라 사용량(GB)으로 답했습니다"


class TestAPercentageAskedAndGbAnswered(unittest.TestCase):
    def test_a_disk_usage_rate_says_it_is_gb(self):
        for q in ("esx08 디스크 사용률 지난 24시간", "sc-fill01 VM 디스크 사용률 지난 24시간"):
            with self.subTest(q):
                out, _, _ = T.call("ops_query", request=q)
                head = T.text(out).split("\n")[0]
                self.assertIn(SAID, head)
                self.assertIn("| GB |", T.text(out))

    def test_asking_for_the_amount_or_for_gb_is_not_corrected(self):
        for q in ("esx08 디스크 사용량 지난 24시간", "esx08 디스크 사용률 GB 로 지난 24시간"):
            with self.subTest(q):
                self.assertNotIn(SAID, T.text(T.call("ops_query", request=q)[0]))

    def test_a_percentage_answered_in_percent_is_not_corrected(self):
        self.assertNotIn(SAID, T.text(T.call("ops_query", request="esx08 CPU 사용률 지난 24시간")[0]))


if __name__ == "__main__":
    unittest.main()
