"""159 rehearsal F2 (issue #57 section 2, 2026-10-22): "데이터스토어 목록이랑 용량 보여줘" answered twelve
datastores with "Capacity Provisioned" only. The answer now carries total, used, free and free%.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_ds_space
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import ds_space, paging                  # noqa: E402
from product_mcp.tools import wire_len                    # noqa: E402

import test_capacity_trend as lab                         # noqa: E402

GB = 1.0


class SpaceClient(lab.LabClient):
    """The lab client plus a statkeys catalog (the path that answered "Capacity Provisioned") and the
    three datastore space keys. sc-nfs01-ds is full: 0.27 GB free of 20 GB, as vCenter showed at 15:11."""

    KINDS = dict(lab.LabClient.KINDS, Datastore=[
        lab.res("d1", "esx08-datastore-bay9", "Datastore"), lab.res("d2", "ks-mgmt-cl01-ds-vsan01", "Datastore"),
        lab.res("d3", "sc-nfs01-ds", "Datastore"), lab.res("d4", "esx09-datastore-bay8", "Datastore")])
    LATEST = dict(lab.LabClient.LATEST, **{
        "diskspace|capacity": {"d1": 3577.0, "d2": 71538.0, "d3": 19.6, "d4": 3577.0},
        "capacity|used_space": {"d1": 3069.0, "d2": 55943.0, "d3": 19.33, "d4": 3576.996},
        "diskspace|freespace": {"d1": 508.0, "d2": 15595.0, "d3": 0.27, "d4": 0.004},
        "Capacity|Provisioned": {"d1": 4000.0, "d2": 80000.0, "d3": 18.0, "d4": 3000.0}})

    async def send(self, prepared):
        url = str(prepared.url)
        if prepared.method == "GET" and url.endswith("/statkeys"):
            return 200, {"resourceTypeAttributes": [
                {"key": "Capacity|Provisioned", "name": "Capacity|Provisioned", "unit": "GB"}]}, {}
        if prepared.method == "GET" and url.endswith("/properties"):
            return 200, {"resourceTypeAttributes": []}, {}
        return await super().send(prepared)


def service(cap=2_800):
    svc = lab.lab_service()
    svc.client = SpaceClient()
    svc.config.max_response_chars = cap
    return svc


class TestDatastoreSpaceList(unittest.TestCase):
    def setUp(self):
        paging.clear()

    def ask(self, q, svc=None):
        return asyncio.run((svc or service()).query(request=q))

    def test_the_showcase_sentence_shows_total_used_free_and_free_percent(self):
        out = self.ask("데이터스토어 목록이랑 용량 보여줘")
        reply = out["reply"]
        for col in ("총용량", "사용", "여유(GB)", "여유(%)"):
            self.assertIn(col, reply)
        self.assertNotIn("Provisioned", reply)
        self.assertEqual(out["used"]["attributes"], [ds_space.TOTAL, ds_space.USED, ds_space.FREE])
        # The full one comes first and its free space is a number, never a blank cell.
        lines = [ln for ln in reply.splitlines() if ln.startswith("| ") and "---" not in ln]
        self.assertIn("esx09-datastore-bay8", lines[1])
        # QA L4: 4 MB free reads "<0.01" end to end -- values are rounded only when shown.
        self.assertIn("| <0.01 |", lines[1])
        self.assertIn("sc-nfs01-ds", lines[2])
        self.assertIn("| 0.27 |", lines[2])
        self.assertIn("1.38", lines[2])
        # Free = total - used (vCenter's "사용됨"), not the provisioned figure.
        self.assertIn("| 3,577 | 3,069 | 508 | 14.2 |", reply)
        self.assertIn("수집 주기(약 5분)", reply)
        self.assertIn("수집 주기(약 5분)", out["note"])
        # QA L3: the note names vCenter, not a tool the model could call from here.
        self.assertNotIn("vcenter_query", reply)

    def test_other_wordings_of_the_list_get_the_same_table(self):
        for q in ("데이터스토어 여유 공간", "데이터스토어별 용량과 여유", "datastore free space",
                  "Operations 에서 데이터스토어 용량 보여줘", "데이터 스토어 용량 확인", "VCF Operations 데이터스토어 용량"):
            with self.subTest(q=q):
                self.assertIn("총용량", self.ask(q).get("reply", ""))

    def test_usage_asked_of_operations_gets_the_four_columns(self):
        # 2nd QA M-A: usage asked of Operations directly is this table's "사용" column.
        for q in ("데이터스토어 사용량 보여줘", "데이터스토어 용량이랑 사용량", "데이터스토어 사용량이랑 여유 공간",
                  "데이터스토어 사용률 보여줘"):
            with self.subTest(q=q):
                reply = self.ask(q).get("reply", "")
                self.assertIn("| 총용량(GB) | 사용(GB) | 여유(GB) | 여유(%) |", reply)
                self.assertNotIn("필터 없이", reply)

    def test_a_format_or_scope_says_the_table_is_not_filtered(self):
        for q in ("VMFS 데이터스토어 용량", "NFS 데이터스토어 목록이랑 용량", "데이터스토어 용량 클러스터별로",
                  "esx11 데이터스토어 용량", "데이터스토어 sc-nfs01-ds 여유 공간", "ks-mgmt-cl01 데이터스토어 용량"):
            with self.subTest(q=q):
                reply = self.ask(q).get("reply", "")
                self.assertTrue(reply.startswith(ds_space.SCOPE_LINE), reply[:80])
                self.assertIn("총용량", reply)

    def test_free_space_alone_is_used_when_used_space_is_missing(self):
        rows = ds_space.rows_of({"x": "ds-x"}, {"x": {ds_space.TOTAL: 100.0, ds_space.FREE: 25.0}})
        self.assertEqual(rows, [{"이름": "ds-x", "총용량(GB)": "100", "사용(GB)": "75", "여유(GB)": "25",
                                 "여유(%)": "25"}])
        # A sliver of free space is "<0.01", never 0 or a blank (issue #57 section 5).
        self.assertEqual(ds_space.rows_of({"x": "ds-x"}, {"x": {ds_space.TOTAL: 20.0, ds_space.USED: 19.996}})
                         [0]["여유(GB)"], "<0.01")
        rows = ds_space.rows_of({"x": "ds-x"}, {"x": {}})
        self.assertEqual(rows[0]["여유(GB)"], "-")

    def test_a_long_list_fits_the_cap_and_pages_the_rest(self):
        svc = service(cap=1_200)
        svc.client.KINDS = dict(SpaceClient.KINDS, Datastore=[lab.res(f"x{i}", f"ds-{i:02d}", "Datastore")
                                                               for i in range(40)])
        svc.client.LATEST = dict(SpaceClient.LATEST, **{
            "diskspace|capacity": {f"x{i}": 1000.0 for i in range(40)},
            "capacity|used_space": {f"x{i}": 10.0 * i for i in range(40)}})
        out = self.ask("데이터스토어 목록이랑 용량 보여줘", svc)
        self.assertLessEqual(wire_len(out), 1_200)
        self.assertIn("나머지 보여줘", out["reply"])
        # QA L2: rows are datastores ("개"), not events ("건").
        self.assertRegex(out["reply"], r"나머지 \d+개는")
        # Least free first: the fullest (ds-39) is never the one cut off.
        self.assertIn("ds-39", out["reply"])

    def test_no_value_at_all_keeps_the_old_path(self):
        svc = service()
        svc.client.LATEST = dict(lab.LabClient.LATEST)
        self.assertNotIn("총용량", str(self.ask("데이터스토어 목록이랑 용량 보여줘", svc)))

    def test_questions_other_paths_answer_are_not_taken(self):
        for q in ("상위 5개 데이터스토어 사용률", "데이터스토어 용량 추이 지난 7일", "데이터스토어 용량 부족 알림",
                  "데이터스토어 용량 언제 가득 차?", "데이터스토어 남은 용량", "vSAN 데이터스토어 용량",
                  "데이터스토어 여유 20% 미만", "데이터스토어 프로비저닝 용량", "데이터스토어 목록",
                  "VM 별 데이터스토어 용량", "데이터스토어 용량 늘리는 방법", "가장 여유 적은 데이터스토어",
                  # QA H1/H2 on f209ac8: analysis, charts, capacity analytics, Kubernetes words.
                  "데이터스토어 사용량 그래프로 보여줘", "데이터스토어 용량 분석", "데이터스토어 용량 그래프",
                  "데이터스토어 잔여 용량", "datastore capacity remaining", "데이터스토어 namespace 목록",
                  "datastore namespace free space", "꽉 찬 데이터스토어 있어?", "가득 찬 데이터스토어 있어?"):
            with self.subTest(q=q):
                self.assertFalse(ds_space.asks(q))


if __name__ == "__main__":
    unittest.main()
