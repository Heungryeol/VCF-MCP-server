"""The datastores in the order the sentence says (159 sweep, 2026-12-29).

"제일 큰 데이터스토어" came in the order of the id column, and "여유 공간 많은 데이터스토어 3개" gave the three with the least
(src/vcenter_mcp/asked_plainly.datastore_order). The numbers beside the sentences are docs/KOREAN-PHRASING-CHECKLIST.md's.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_datastore_order_1229
"""
from __future__ import annotations

import time
import unittest
from unittest import mock

import demo_dryrun as D
from test_datastore_list_used import DatastoreListUsed, column
from vcenter_mcp.asked_plainly import datastore_order, in_datastore_order


def store(moid, name, kind, capacity, free):
    return {"moid": f"datastore-{moid}", "name": name, "type": kind, "capacity": int(capacity * D.GIB), "free": int(free * D.GIB)}


# The figures of the lab: the largest has the smallest id, the fullest is the smallest, the emptiest by % is not the one with the most room.
STORES = [store(15, "vsan01", "VSAN", 121615, 99286), store(9001, "nfs01", "NFS", 19.5, 1.01), store(74, "bay9-10", "VMFS", 3577, 362),
          store(73, "bay8-10", "VMFS", 3576, 2488), store(20, "bay9-08", "VMFS", 3578, 3575), store(31, "bay9-11", "VMFS", 3500, 763)]
SIZE = ["vsan01", "bay9-08", "bay9-10", "bay8-10", "bay9-11", "nfs01"]
FREE = ["vsan01", "bay9-08", "bay8-10", "bay9-11", "bay9-10", "nfs01"]
FULL = ["nfs01", "bay9-10", "bay9-11", "bay8-10", "vsan01", "bay9-08"]
USED = ["vsan01", "bay9-10", "bay9-11", "bay8-10", "nfs01", "bay9-08"]

ORDERED = (
    ("제일 큰 데이터스토어", SIZE, 5), ("가장 큰 데이터스토어", SIZE, 5), ("biggest datastore", SIZE, 5), ("what is the largest datastore?", SIZE, 5),
    ("제일 작은 데이터스토어", SIZE[::-1], 5), ("smallest datastore", SIZE[::-1], 5), ("가장 작은 데이터스토어 2개", SIZE[::-1], 2),
    ("데이터스토어 중에 제일 큰 거", SIZE, 5), ("데이터스토어 큰 순", SIZE, 0), ("데이터스토어 작은 순으로 3개", SIZE[::-1], 3),
    ("용량 큰 데이터스토어 3개", SIZE, 3), ("용량 작은 데이터스토어 3개 알려줘", SIZE[::-1], 3), ("데이터스토어 용량 큰 순", SIZE, 0), ("용량 제일 큰 데이터스토어 3개", SIZE, 3),
    ("여유 공간 많은 데이터스토어 3개", FREE, 3), ("여유공간이 많은 데이터스토어", FREE, 0), ("남은 용량 많은 데이터스토어 3개 보여 주세요", FREE, 3),
    ("여유 공간 적은 데이터스토어 3개", FREE[::-1], 3), ("남은 공간 제일 적은 데이터스토어", FREE[::-1], 5), ("여유 공간 부족한 데이터스토어 4개", FREE[::-1], 4),
    ("여유 공간 제일 많은 데이터스토어", FREE, 5), ("데이터스토어 여유 많은 순", FREE, 0),
    ("사용률 높은 데이터스토어 3개", FULL, 3), ("사용률 낮은 데이터스토어 3개", FULL[::-1], 3), ("사용률 제일 낮은 데이터스토어", FULL[::-1], 5),
    ("사용량 많은 데이터스토어 3개", USED, 3), ("사용량 적은 데이터스토어 3개", USED[::-1], 3),
)
NOT = (
    "제일 큰 데이터스토어 말고", "여유 공간 많은 데이터스토어 3개 빼고", "제일 큰 데이터스토어 제외하고 보여줘", "크지 않은 데이터스토어",          # 1
    "여유 공간 많지 않은 데이터스토어 3개", "여유 공간 많은 데이터스토어로 옮기는 방법", "가장 큰 데이터스토어를 쓰는 호스트",                       # 1, 4
    "여유 공간 많은 데이터스토어 3개 어제", "지난주 제일 큰 데이터스토어", "여유 공간 많은 데이터스토어 이력",                                      # 7
    "여유 공간 1TB 이상인 데이터스토어 3개", "여유 20% 이상 많은 데이터스토어 3개", "제일 큰 NFS 데이터스토어", "제일 큰 로컬 데이터스토어",         # 14
    "제일 큰 데이터스토어에 있는 VM", "제일 많은 데이터스토어", "용량 부족한 데이터스토어", "용량 적은 데이터스토어", "가장 느린 데이터스토어",        # 5
    "제일 큰 VM", "데이터스토어 목록", "데이터스토어 3개", "데이터스토어 용량", "큰 데이터스토어 몇 개야", "나머지 보여줘", "", None,
)


class DatastoreOrder(unittest.TestCase):
    ask = DatastoreListUsed.ask

    def setUp(self):
        patch = mock.patch.object(D, "STORES", STORES)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_order_is_the_one_said(self):
        for q, want, top in ORDERED:
            self.assertEqual(column(self.ask(q), "name"), want[:top or None], q)

    def test_any_other_sentence_is_as_it_was(self):
        for q in NOT:
            self.assertEqual(datastore_order(q), ("", False), q)

    def test_the_sentence_over_the_models_sort(self):
        import asyncio
        out = D.slim_result(asyncio.run(D.build(2800).query(request="여유 공간 많은 데이터스토어 3개", sort="used_pct desc", top=3, limit=15)))
        self.assertEqual(column(out, "name"), FREE[:3])

    def test_the_rest_goes_on_in_the_same_order(self):
        for q, want in (("여유 공간 많은 데이터스토어 3개", FREE), ("가장 작은 데이터스토어 2개", SIZE[::-1])):
            svc = D.build(2800)
            one, two = self.ask(q, svc=svc), self.ask("나머지 보여줘", svc=svc)
            got = column(one, "name") + column(two, "name")
            self.assertEqual(got, want[:len(got)], q)

    def test_a_row_with_no_figures_goes_last(self):
        rows = [{"name": "lost"}, {"name": "a", "capacity": 10, "free_space": 1}, {"name": "b", "capacity": 20, "free_space": 0}]
        for what in ("size", "free", "used", "rate"):
            for down in (True, False):
                self.assertEqual(in_datastore_order(rows, what, down)[-1]["name"], "lost")

    def test_a_long_run_of_blanks_is_cheap(self):
        began = time.process_time()
        for q in (" " * 100000, "제일 큰 데이터스토어" + " " * 50000 + "x", "여유 공간 " * 5000):
            datastore_order(q)
        self.assertLess(time.process_time() - began, 1.0)


if __name__ == "__main__":
    unittest.main()
