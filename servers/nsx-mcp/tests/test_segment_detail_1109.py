"""The segments table's detail cell (159 11-09): a VLAN segment read "VLAN VLAN 121".

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_segment_detail_1109
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from nsx_mcp.query import _segment_detail   # noqa: E402


class TestSegmentDetail(unittest.TestCase):

    def test_a_vlan_segment_says_vlan_once(self):
        self.assertEqual(_segment_detail({"type": "VLAN", "vlan": "121"}), "VLAN 121")
        self.assertEqual(_segment_detail({"type": "VLAN", "vlan": "0"}), "VLAN 0")

    def test_overlay_and_empty_stay_as_they_were(self):
        self.assertEqual(_segment_detail({"type": "overlay", "vlan": ""}), "overlay")
        self.assertEqual(_segment_detail({"type": "overlay"}), "overlay")
        self.assertEqual(_segment_detail({}), "")
        self.assertEqual(_segment_detail({"type": "", "vlan": "7"}), "VLAN 7")

    def test_another_type_with_an_id_keeps_both(self):
        self.assertEqual(_segment_detail({"type": "overlay", "vlan": "5"}), "overlay VLAN 5")


if __name__ == "__main__":
    unittest.main()
