"""Table decoration (admin, 2026-10-26 21:20): Korean labels with units, units in cells, usage marks."""
from __future__ import annotations

import os
import sys
import unittest
import unittest.mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.tabledeco import decorate_result, decorate_table, mark_for   # noqa: E402

TABLE = "\n".join([
    "| name | type | used_pct | used_GB | capacity_GB | free_GB |",
    "|---|---|---|---|---|---|",
    "| esx09-datastore-bay8 | VMFS | 95.8 | 3426 | 3577 | 151 |",
    "| esx10-datastore-bay9 | VMFS | 58.4 | 2087 | 3577 | 1489 |",
    "| sc-nfs01-ds | NFS | 84.0 | 16.4 | 19.5 | 3.1 |",
])


class TestDecorateTable(unittest.TestCase):

    def test_the_counting_word_gae_stays_out_of_cells_but_real_units_stay_in(self):
        # 159 11-05, 새 포트그룹 표: `| CPU(개) |` 위에 `| 1 개 |` 가 찍혔다.
        # 관리자 결정: 단위는 머리글과 칸에 모두 둔다 -- 긴 표에서는 머리글이
        # 스크롤로 사라지고 "1.0 GiB" 는 혼자서도 읽힌다. 세는 말 `개` 만 칸에서
        # 뺀다: 맨 숫자가 이미 다 말하고, "1 개" 는 더듬는 말로 읽힌다.
        table = ("| name | cpu_count | cores | memory_GiB |\n|---|---|---|---|\n"
                 "| sc-vm01 | 4 | 8 | 16.0 |")
        out = decorate_table(table, labels=True, units=True)
        self.assertIn("| CPU(개) | 코어(개) | 메모리(GiB) |", out)
        self.assertIn("| sc-vm01 | 4 | 8 | 16.0 GiB |", out)   # GiB 는 중복, 개 는 머리글만
        self.assertNotIn("4 개", out)
        self.assertNotIn("8 개", out)
        # labels 가 꺼지면 머리글이 영어 열 이름이라 개 도 칸에 남는다 -- 말할 곳이 거기뿐이다.
        off = decorate_table(table, labels=False, units=True)
        self.assertIn("| sc-vm01 | 4 개 | 8 개 | 16.0 GiB |", off)

    def test_everything_off_leaves_the_table_byte_identical(self):
        self.assertEqual(decorate_table(TABLE), TABLE)
        self.assertEqual(decorate_table(TABLE, labels=False, units=False, marks=False), TABLE)

    def test_labels_are_the_item_with_its_unit(self):
        out = decorate_table(TABLE, labels=True)
        self.assertEqual(out.splitlines()[0], "| 이름 | 종류 | 사용률(%) | 사용량(GB) | 전체 용량(GB) | 남은 용량(GB) |")
        self.assertEqual(out.splitlines()[2:], TABLE.splitlines()[2:])

    def test_units_go_into_the_cells(self):
        out = decorate_table(TABLE, units=True)
        self.assertIn("| esx09-datastore-bay8 | VMFS | 95.8 % | 3426 GB | 3577 GB | 151 GB |", out)

    def test_marks_are_red_from_95_and_yellow_from_80(self):
        out = decorate_table(TABLE, marks=True).splitlines()
        self.assertIn("| 95.8 🔴 |", out[2])
        self.assertIn("| 58.4 |", out[3])
        self.assertIn("| 84.0 ⚠️ |", out[4])
        # Only the usage column gets a mark: 3577 GB is not a percentage.
        self.assertNotIn("3577 🔴", "\n".join(out))

    def test_a_free_percentage_is_marked_the_other_way_round(self):
        self.assertEqual(mark_for("free_pct", "3.0"), "🔴")
        self.assertEqual(mark_for("free_pct", "15.0"), "⚠️")
        self.assertEqual(mark_for("free_pct", "60.0"), "")
        self.assertEqual(mark_for("CPU%", "97%"), "🔴")
        self.assertEqual(mark_for("메모리%", "85%"), "⚠️")
        self.assertEqual(mark_for("name", "95"), "")

    def test_brcm_emoji_modern_brings_the_yellow_circle_back(self):
        # The 2019 circle for PCs whose emoji font has it; the default stays ⚠️ (admin, 11-02).
        with unittest.mock.patch.dict(os.environ, {"BRCM_EMOJI": "modern"}):
            self.assertEqual(mark_for("메모리%", "85%"), "🟡")
            self.assertEqual(mark_for("CPU%", "97%"), "🔴")
        with unittest.mock.patch.dict(os.environ, {"BRCM_EMOJI": "legacy"}):
            self.assertEqual(mark_for("메모리%", "85%"), "⚠️")

    def test_an_unknown_column_keeps_its_name(self):
        out = decorate_table("| foo_bar | used_pct |\n|---|---|\n| x | 50 |", labels=True)
        self.assertEqual(out.splitlines()[0], "| foo_bar | 사용률(%) |")

    def test_result_columns_follow_the_labels(self):
        result = {"ok": True, "data": {"_format": "markdown", "columns": ["name", "used_pct"], "table": TABLE}}
        decorate_result(result, labels=True, marks=True)
        self.assertEqual(result["data"]["columns"], ["이름", "사용률(%)"])
        self.assertIn("🔴", result["data"]["table"])
        untouched = {"ok": True, "data": [{"name": "x"}]}
        self.assertEqual(decorate_result(untouched, labels=True), untouched)


if __name__ == "__main__":
    unittest.main()


class TestDecorationIsIdempotent(unittest.TestCase):

    def test_a_second_pass_changes_nothing(self):
        once = decorate_table(TABLE, labels=True, units=True, marks=True)
        twice = decorate_table(once, labels=True, units=True, marks=True)
        self.assertEqual(once, twice)
