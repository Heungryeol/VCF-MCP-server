"""A later page of a list carries no running `showing` count (159 11-09: "30 of 33" over a 15-row page).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_paging_showing_1109
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp.tools import slim_result                 # noqa: E402


def ask(svc, question, **kw):
    return slim_result(asyncio.run(svc.query(request=question, limit=kw.pop("limit", 20), **kw)))


class TestLaterPages(unittest.TestCase):

    def test_a_later_page_carries_no_running_showing_count(self):
        # `showing` counts everything shown so far, while the headline and `page` say which rows this page holds,
        # so only the first page keeps `showing`.
        svc = demo_dryrun.build(cap=2800)
        ask(svc, "vSphere 구성도 그려줘")
        first = ask(svc, "3번 펼쳐줘", limit=20)                       # the third box of the chart is esx08
        self.assertEqual(first.get("showing"), "20 of 47", first)
        second = ask(svc, "나머지 보여줘", limit=20)
        self.assertRegex(second.get("page", ""), r"^21-40 of 47$")
        self.assertNotIn("showing", second)
        self.assertIn("21~40번째", second["headline"])


if __name__ == "__main__":
    unittest.main()
