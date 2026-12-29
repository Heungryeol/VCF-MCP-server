"""The snapshot table reads as the tables beside it (B, Open WebUI 2026-12-24).

"3일이 지난 스냅샷이 있는 vm" came back as `VM | snapshot | created | age_days | 전원` with the creation time
"2026-09-22T02:27:28.647225+00:00" beside a snapshot named "VM Snapshot 9/22/2026, 11:27:23 AM": three English
headers between two Korean ones, and a UTC value that read as a different time from the one in the name.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_snapshot_table_readable
"""
from __future__ import annotations

import os
import sys
import types
import unittest
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import vim_client                                   # noqa: E402
from vcenter_mcp.tabledeco import decorate_table                     # noqa: E402

MADE = datetime(2026, 9, 22, 2, 27, 28, 647225, tzinfo=timezone.utc)


def node(name, created, children=None):
    return types.SimpleNamespace(name=name, createTime=created, description="", childSnapshotList=children or [])


def vm(name, nodes):
    return {"name": name, "snapshot": types.SimpleNamespace(rootSnapshotList=nodes), "runtime.powerState": "poweredOn"}


class TestTheCreationTimeIsTheUsersCalendar(unittest.TestCase):

    def rows(self, created, tz="Asia/Seoul"):
        with mock.patch.dict(os.environ, {"VC_TZ": tz}):
            return vim_client._flatten_snapshots([vm("0.PAIS-Auth-MCP", [node("VM Snapshot 9/22/2026, 11:27:23 AM", created)])])

    def test_the_snapshot_of_the_report_reads_the_minute_in_seoul(self):
        row = self.rows(MADE)[0]
        self.assertEqual(row["created"], "2026-09-22 11:27 KST")           # the 11:27 the snapshot's own name says
        self.assertNotIn("+00:00", row["created"])
        self.assertNotIn("T", row["created"].split(" ")[0])

    def test_a_time_without_a_zone_is_utc_as_pyvmomi_hands_it_over(self):
        self.assertEqual(self.rows(MADE.replace(tzinfo=None))[0]["created"], "2026-09-22 11:27 KST")

    def test_the_day_changes_with_the_calendar(self):
        late = datetime(2026, 9, 22, 23, 30, tzinfo=timezone.utc)          # the 23rd in Seoul
        self.assertEqual(self.rows(late)[0]["created"], "2026-09-23 08:30 KST")
        self.assertTrue(self.rows(late, tz="UTC")[0]["created"].startswith("2026-09-22 23:30"))

    def test_an_unknown_time_stays_empty_and_the_age_unknown(self):
        row = self.rows(None)[0]
        self.assertEqual(row["created"], "")
        self.assertIsNone(row["age_days"])

    def test_the_age_is_counted_as_before(self):
        row = self.rows(MADE)[0]
        self.assertEqual(row["age_days"], (datetime.now(timezone.utc) - MADE).days)

    def test_rows_still_sort_by_the_text_of_the_time(self):
        # resolve_sort_key orders "created" as text: the new shape sorts as the calendar does.
        with mock.patch.dict(os.environ, {"VC_TZ": "Asia/Seoul"}):
            rows = vim_client._flatten_snapshots([vm("a", [node("old", datetime(2026, 1, 5, 3, 0, tzinfo=timezone.utc),
                                                              [node("new", datetime(2026, 11, 30, 20, 0, tzinfo=timezone.utc))])])])
        self.assertEqual([r["snapshot"] for r in sorted(rows, key=lambda r: r["created"])], ["old", "new"])


class TestTheHeadersAreKorean(unittest.TestCase):
    TABLE = ("| vm | snapshot | created | age_days | power_state |\n|---|---|---|---|---|\n"
             "| 0.PAIS-Auth-MCP | VM Snapshot 9/22/2026, 11:27:23 AM | 2026-09-22 11:27 KST | 93 | poweredOn |")

    def test_the_three_headers_that_read_english(self):
        out = decorate_table(self.TABLE, labels=True)
        self.assertEqual(out.splitlines()[0], "| VM | 스냅샷 | 생성일 | 경과(일) | 전원 |")
        self.assertIn("| 2026-09-22 11:27 KST | 93 | poweredOn |", out)    # cells untouched without the unit switch

    def test_the_age_says_its_unit_in_the_cell_when_units_are_on(self):
        out = decorate_table(self.TABLE, labels=True, units=True)
        self.assertIn("| 93 일 |", out)
        self.assertIn("| 2026-09-22 11:27 KST |", out)                     # a time is no number: no unit after it

    def test_the_vm_creation_table_reads_the_same_labels(self):
        table = "| name | created | age_days | power_state |\n|---|---|---|---|\n| sc-vm01 | 2026-12-01 | 23 | poweredOn |"
        self.assertEqual(decorate_table(table, labels=True).splitlines()[0], "| 이름 | 생성일 | 경과(일) | 전원 |")

    def test_with_labels_off_the_table_is_as_before(self):
        self.assertEqual(decorate_table(self.TABLE), self.TABLE)


if __name__ == "__main__":
    unittest.main()
