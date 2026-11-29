"""The datastore list told as used space, fullest first (admin, 2026-10-26).

Until then "데이터스토어 목록이랑 용량 보여줘" (showcase F1 Q1) answered name,
type, free_pct, capacity_GB, free_GB in inventory order: the reader had to
subtract to see how full each one was, and the full one sat wherever vCenter
listed it.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_datastore_list_used
"""
from __future__ import annotations

import asyncio
import copy
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

import demo_dryrun as D                                     # noqa: E402
from vcenter_mcp.tools import datastore_used_columns, wire_len   # noqa: E402

LEAD = ["name", "type", "used_pct", "used_GB", "capacity_GB", "free_GB"]


def table(out):
    data = out.get("data") or {}
    rows = [[c.strip() for c in line.strip("|").split("|")]
            for line in (data.get("table") or "").splitlines()[2:]]
    return data.get("columns") or [], rows


def column(out, name):
    cols, rows = table(out)
    at = cols.index(name)
    return [r[at] for r in rows]


class DatastoreListUsed(unittest.TestCase):

    def ask(self, sentence, cap=2800, svc=None):
        svc = svc or D.build(cap)
        return D.slim_result(asyncio.run(svc.query(request=sentence, limit=15)))

    def test_the_showcase_list_has_the_admins_columns_fullest_first(self):
        out = self.ask("데이터스토어 목록이랑 용량 보여줘")
        cols, rows = table(out)
        self.assertEqual(cols, LEAD)
        used = [float(x) for x in column(out, "used_pct")]
        self.assertEqual(used, sorted(used, reverse=True))
        self.assertEqual(len(rows), len(D.STORES))
        for store in D.STORES:
            row = next(r for r in rows if r[0] == store["name"])
            want = round(100 - round(store["free"] / store["capacity"] * 100, 1), 1)
            self.assertEqual(float(row[2]), want, store["name"])

    def test_used_gb_is_capacity_less_free(self):
        out = self.ask("데이터스토어 용량 보여줘")
        for name, used, cap, free in zip(column(out, "name"), column(out, "used_GB"),
                                         column(out, "capacity_GB"), column(out, "free_GB")):
            self.assertLessEqual(abs(float(used) - (float(cap) - float(free))), 1.0, name)

    def test_an_explicit_order_still_means_what_it_says(self):
        least = self.ask("여유 공간이 가장 적은 데이터스토어 3개 보여줘")
        most = self.ask("여유 공간이 가장 많은 데이터스토어")
        fullest = max(D.STORES, key=lambda s: 1 - s["free"] / s["capacity"])
        emptiest = max(D.STORES, key=lambda s: s["free"])
        self.assertEqual(column(least, "name")[0], fullest["name"])
        self.assertEqual(len(column(least, "name")), 3)
        self.assertEqual(column(most, "name")[0], emptiest["name"])

    def test_a_free_ratio_question_keeps_free_pct(self):
        out = self.ask("여유 20% 미만 데이터스토어를 여유 적은 순으로")
        # The figure the condition was checked against, in used_pct's place.
        self.assertEqual(table(out)[0][:3], ["name", "type", "free_pct"])
        self.assertIn("used_GB", table(out)[0])

    def test_the_4k_list_keeps_every_row_and_fits(self):
        out = self.ask("데이터스토어 목록이랑 용량 보여줘", cap=1000)
        self.assertEqual(len(table(out)[1]), len(D.STORES))
        self.assertIn("used_pct", table(out)[0])
        self.assertLessEqual(wire_len(out), 1000)

    def test_pages_continue_in_the_same_order(self):
        stores = copy.deepcopy(D.STORES)
        for i in range(30):
            stores.append({"moid": f"datastore-x{i}", "name": f"extra-ds-{i:02d}", "type": "VMFS",
                           "capacity": 1000 * D.GIB, "free": (i * 37 % 100) * 10 * D.GIB})
        with mock.patch.object(D, "STORES", stores):
            svc = D.build(1000)
            one = self.ask("데이터스토어 목록", svc=svc)
            two = self.ask("나머지 보여줘", svc=svc)
        first = [float(x) for x in column(one, "used_pct")]
        second = [float(x) for x in column(two, "used_pct")]
        self.assertTrue(first and second, (one, two))
        self.assertEqual(first + second, sorted(first + second, reverse=True))
        self.assertFalse(set(column(one, "name")) & set(column(two, "name")))

    def test_rows_without_the_byte_pair_pass_through(self):
        rows = [{"name": "a", "type": "NFS"}]
        self.assertEqual(datastore_used_columns(rows), rows)


if __name__ == "__main__":
    unittest.main()


class DatastoreUsageThreshold(DatastoreListUsed):
    """159 (2026-10-26): "데이터스토어 사용률 80% 이상 알려줘" was handed to Operations on the word
    "사용률", and its metric path read 80 as GB. The list computes used_pct, so it answers."""

    def test_a_used_pct_line_filters_the_list_here(self):
        out = self.ask("데이터스토어 사용률 80% 이상 알려줘")
        self.assertFalse(out.get("error"), out)
        want = {s["name"] for s in D.STORES if 100 - s["free"] / s["capacity"] * 100 >= 80}
        self.assertEqual(set(column(out, "name")), want)

    def test_a_plain_usage_list_or_order_answers_here(self):
        for q in ("데이터스토어 사용률 보여줘", "데이터스토어 사용률 높은 순으로"):
            out = self.ask(q)
            self.assertFalse(out.get("error"), (q, out))
            used = [float(x) for x in column(out, "used_pct")]
            self.assertEqual(used, sorted(used, reverse=True), q)

    def test_a_trend_a_period_or_a_vm_usage_still_goes_to_operations(self):
        for q in ("데이터스토어 사용률 추이", "최근 7일 데이터스토어 사용률", "VM CPU 사용률 80% 이상"):
            out = self.ask(q)
            self.assertEqual(out.get("error"), "not_available_yet", q)
