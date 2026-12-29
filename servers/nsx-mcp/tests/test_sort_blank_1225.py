"""A row nothing was read of led a descending list (QA 2026-12-25): the same sort is in all three products."""
import unittest

from nsx_mcp.api_client import sort_rows
from nsx_mcp.shape import apply_sort_top


class TestARowWithoutTheValueIsLast(unittest.TestCase):
    ROWS = [{"name": "a", "x": None}, {"name": "b", "x": 1}, {"name": "c"}, {"name": "d", "x": 3}, {"name": "e", "x": 3}]

    def test_both_ways(self):
        for sort in (sort_rows, lambda rows, spec: apply_sort_top(rows, spec, 0)):
            self.assertEqual("".join(r["name"] for r in sort(self.ROWS, "x desc")), "debac")
            self.assertEqual("".join(r["name"] for r in sort(self.ROWS, "x asc")), "bdeac")


if __name__ == "__main__":
    unittest.main()
