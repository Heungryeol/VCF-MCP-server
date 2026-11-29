"""Table decoration reaches every answer exactly once, whichever exit of query() it takes.

Pinned before the decoration pass was deduplicated (refactor 2026-10-27): the early
returns of query() (a named datastore's VMs, "왜 공간이 부족해?") are decorated by
_account(), the answers of _query_body() by the last block of query(), and an answer
that meets both is decorated twice. These tests fix what the caller sees -- decorated
once, and a further pass changes nothing -- so the implementation may stop the second
pass without anyone noticing.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_tabledeco_passes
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
import test_datastore_vms as DSV                            # noqa: E402

STORE = "esx09-datastore-bay8"


def decorated(cap=2800, labels=True, units=True, marks=True):
    svc = D.build(cap)
    svc.config.table_labels = labels
    svc.config.table_units = units
    svc.config.table_marks = marks
    return svc


def header(out):
    data = out.get("data")
    table = data.get("table") if isinstance(data, dict) else ""
    return (table or "").splitlines()[0] if table else ""


class EarlyReturnsAreDecorated(unittest.TestCase):
    """The answers that leave query() before its last block still get the decoration."""

    def setUp(self):
        self.stores, self.vms = DSV.inventory()
        for target, value in (("STORES", self.stores), ("VMS", self.vms)):
            p = mock.patch.object(D, target, value)
            p.start()
            self.addCleanup(p.stop)

    def test_a_named_datastores_vm_list_has_korean_labels(self):
        svc = decorated()
        out = D.slim_result(asyncio.run(svc.query(request=f"{STORE} 에 있는 VM 목록", name=STORE)))
        self.assertFalse(out.get("error"), out)
        self.assertTrue(DSV.table_names(out), out)
        self.assertIn("| 이름 |", header(out))

    def test_the_space_users_answer_keeps_real_units_in_cells(self):
        # 관리자 결정 (159, 11-05): GB·GiB 같은 진짜 단위는 머리글과 칸 모두에
        # 둔다(긴 표에서 머리글이 스크롤로 사라진다). 세는 말 `개` 만 칸에서
        # 뺀다 -- 그 경우는 test_tabledeco 쪽이 고정한다.
        svc = decorated()
        out = D.slim_result(asyncio.run(svc.query(
            request=f"{STORE} 에서 가장 공간을 많이 차지하고 있는 개체 또는 VM 은?")))
        self.assertFalse(out.get("error"), out)
        self.assertIn("사용량(GB)", header(out))
        self.assertIn(" GB |", out["data"]["table"].splitlines()[2])

    def test_the_cell_keeps_the_unit_when_the_header_has_none(self):
        # VC_TABLE_LABELS=off · VC_TABLE_UNITS=cell 조합. 머리글이 영어 열 이름
        # (used_GB)이라 단위를 말하지 않으므로 칸이 유일한 자리다.
        svc = decorated(labels=False, units=True, marks=False)
        out = D.slim_result(asyncio.run(svc.query(
            request=f"{STORE} 에서 가장 공간을 많이 차지하고 있는 개체 또는 VM 은?")))
        self.assertFalse(out.get("error"), out)
        self.assertIn(" GB |", out["data"]["table"].splitlines()[2])

    def test_the_datastore_list_from_the_body_has_marks(self):
        svc = decorated()
        out = D.slim_result(asyncio.run(svc.query(request="데이터스토어 사용률 보여줘")))
        self.assertFalse(out.get("error"), out)
        self.assertIn("사용률(%)", header(out))

    def test_everything_off_leaves_the_header_as_the_columns(self):
        svc = decorated(labels=False, units=False, marks=False)
        out = D.slim_result(asyncio.run(svc.query(request=f"{STORE} 에 있는 VM 목록", name=STORE)))
        self.assertTrue(header(out).startswith("| name |"), header(out))


class ASecondPassChangesNothing(unittest.TestCase):
    """Whatever query() returns, decorating it once more is a no-op -- on every cap and
    every switch combination -- so one pass and two passes are the same answer."""

    def setUp(self):
        self.stores, self.vms = DSV.inventory()
        for target, value in (("STORES", self.stores), ("VMS", self.vms)):
            p = mock.patch.object(D, target, value)
            p.start()
            self.addCleanup(p.stop)

    SENTENCES = (
        (f"{STORE} 에 있는 VM 목록", STORE),
        (f"{STORE} 에서 가장 공간을 많이 차지하고 있는 개체 또는 VM 은?", ""),
        ("데이터스토어 사용률 보여줘", ""),
        ("호스트 목록", ""),
    )

    def test_the_finished_answer_is_a_fixed_point_of_the_decoration(self):
        for cap in (1000, 2800):
            for labels, units, marks in ((True, True, True), (True, False, False), (False, True, False),
                                         (False, False, True), (True, True, False)):
                svc = decorated(cap, labels, units, marks)
                for sentence, name in self.SENTENCES:
                    with self.subTest(cap=cap, labels=labels, units=units, marks=marks, sentence=sentence):
                        out = asyncio.run(svc.query(request=sentence, name=name))
                        again = copy.deepcopy(out)
                        svc._decorate_tables(again)
                        self.assertEqual(D.slim_result(again), D.slim_result(out))

    def test_decorate_tables_itself_is_idempotent_on_a_bare_table(self):
        from test_tabledeco import TABLE
        for labels, units, marks in ((True, True, True), (True, False, True), (False, True, False)):
            svc = decorated(2800, labels, units, marks)
            result = {"ok": True, "status": 200,
                      "data": {"_format": "markdown", "columns": ["name", "type", "used_pct",
                                                                  "used_GB", "capacity_GB", "free_GB"],
                               "table": TABLE}}
            svc._decorate_tables(result)
            once = copy.deepcopy(result)
            # A copy, not the same object: the second pass on the very dict it just decorated is
            # skipped by design (QA F1, 10-27), and this test is about the decoration being a
            # fixed point, not about the skip.
            again = copy.deepcopy(result)
            svc._decorate_tables(again)
            self.assertEqual(again, once, (labels, units, marks))

    def test_the_rest_host_list_keeps_its_not_read_line_with_decoration_on(self):
        # Issue #97: slim_result trims in place, and the measured trial became the result without
        # `used.path`, so the SDK-gap sentence never followed the headline when labels were on.
        svc = decorated(2800, True, False, False)
        svc.vim = None
        out = asyncio.run(svc.query(request="호스트 목록 보여줘", limit=20))
        self.assertIn("vSphere SDK 경로를 쓸 수 없어 읽지 못했습니다", out.get("headline", ""))
        self.assertTrue(out["data"]["table"].startswith("| 이름 |") or out["data"]["table"].startswith("| 호스트 |"), out["data"]["table"][:60])


if __name__ == "__main__":
    unittest.main()
