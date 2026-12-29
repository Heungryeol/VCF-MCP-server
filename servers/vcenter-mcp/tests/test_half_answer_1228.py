"""The second half of "켜진 VM과 꺼진 VM 대수, 그리고 Tools 미설치 대수까지" (158, 2026-12-28, sweep question 80): "(표 없음)"."""
from __future__ import annotations

import asyncio
import unittest

import demo_dryrun
from vcenter_mcp.tools import NO_HALF_ANSWER, slim_result, wire_len

ASKED = "켜진 VM과 꺼진 VM 대수, 그리고 Tools 미설치 대수까지"


def all_have_tools(svc):
    read = svc.vim.collect
    other = {"toolsNotInstalled": "toolsOk", "guestToolsNotInstalled": "guestToolsUnmanaged"}

    async def collect(*a, **k):
        return [{key: other.get(v, v) if isinstance(v, str) else v for key, v in row.items()} for row in await read(*a, **k)]
    svc.vim.collect = collect
    return svc


def second(svc, answer):
    """The second half's block, with `answer` in place of what the half gives."""
    plain = type(svc).query

    async def query(self, request, **k):
        return dict(answer) if request == "Tools 미설치 대수" else await plain(self, request, **k)
    svc.__class__ = type("Svc", (type(svc),), {"query": query})
    return slim_result(asyncio.run(svc.query(request=ASKED, limit=15)))["data"]["table"].split("**Tools 미설치 대수**")[1].strip()


class TestTheSecondHalf(unittest.TestCase):

    def test_none_of_them_is_a_line_and_no_missing_table(self):
        for cap in (1000, 2000):
            out = slim_result(asyncio.run(all_have_tools(demo_dryrun.build(cap=cap)).query(request=ASKED, limit=15)))
            block = out["data"]["table"].split("**Tools 미설치 대수**")[1].strip()
            self.assertTrue(block.startswith("VM 188대 중 0대 해당"), block)
            self.assertNotIn("표 없음", block)
            self.assertLessEqual(wire_len(out), cap)

    def test_a_half_that_came_back_empty_says_so_and_names_no_number(self):
        for answer in ({"ok": True, "status": 200}, {"ok": True, "status": 200, "data": {"a": {"b": 1}}}):
            self.assertEqual(second(demo_dryrun.build(cap=2000), answer), NO_HALF_ANSWER)
        self.assertEqual(second(demo_dryrun.build(cap=2000), {"ok": True, "data": {"not_installed": 3, "_note": "x"}}), "not_installed: 3")

    def test_a_half_answered_in_words_keeps_its_first_line(self):
        self.assertEqual(second(demo_dryrun.build(cap=2000), {"ok": True, "reply": "미설치 3대입니다.\n\n표"}), "미설치 3대입니다.")

    def test_a_half_with_a_table_is_as_before(self):
        table = slim_result(asyncio.run(demo_dryrun.build(cap=2000).query(request=ASKED, limit=15)))["data"]["table"]
        self.assertIn("전체 188대 중 27대가 해당합니다.\n| Tools 상태 | VM 수 |", table)


if __name__ == "__main__":
    unittest.main()
