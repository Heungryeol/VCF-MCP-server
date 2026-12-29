"""Issue #45 (2026-10-21): "현재 라이선스 내역 알려줘" got no NSX licence. The
licenses route reads GET /api/v1/licenses: which sentences reach it, the
table (masked key, expiry with days left, evaluation, capacity, vCenters),
the headline counts, zero licences and a failed read.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_licenses
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp.routes import license_row, mask_license_key, match_route   # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402
from nsx_mcp.shape import wire_len                        # noqa: E402

FULL_KEYS = ("NX0EV-AL000-00000-00000-0EVAL", "AB0CD-1234E-56F7G-8H9J0-1AB2C")


def ask(svc, question):
    return slim_result(asyncio.run(svc.query(request=question, limit=15)))


class TestWhichSentences(unittest.TestCase):

    def test_licence_sentences(self):
        for q in ("NSX 라이선스 알려줘", "NSX 라이선스 만료일 언제야?", "어떤 라이선스 쓰고 있어?",
                  "현재 라이선스 내역 알려줘", "NSX license expiry", "평가판 라이선스 언제 끝나?"):
            route = match_route(q)
            self.assertIsNotNone(route, q)
            self.assertEqual(route.key, "licenses", q)

    def test_alarms_other_products_and_documents_stay(self):
        for q in ("라이선스 만료 알람 있어?", "License Is About To Expire 알람", "vCenter 라이선스 알려줘",
                  "ESXi 호스트 라이선스 만료일", "Operations 라이선스", "NSX 라이선스 추가하는 방법",
                  "라이선스가 왜 적용이 안 돼?", "NSX 라이선스 오류"):
            route = match_route(q)
            self.assertNotEqual(getattr(route, "key", ""), "licenses", q)


class TestRow(unittest.TestCase):

    def test_mask(self):
        self.assertEqual(mask_license_key("AB0CD-1234E-56F7G-8H9J0-1AB2C"), "AB0CD-1234E-56F7G-8H9J0-*****")
        self.assertEqual(mask_license_key("0123456789abcdef0123456789abcdef"), "0123456789abcdef01234567********")

    def test_expired_and_unlimited(self):
        row = license_row({"license_key": "AAAAA-BBBBB-CCCCC-DDDDD-EEEEE", "is_eval": False, "is_expired": True,
                           "expiry": int((time.time() - 3 * 86400) * 1000), "quantity": 0})
        self.assertIn("만료됨, 3일 지남", row["expires"])
        self.assertEqual(row["capacity"], "무제한")
        self.assertLess(row["_left"], 0)
        row = license_row({"license_key": "X", "is_expired": True, "expiry": 0})
        self.assertEqual(row["expires"], "만료됨")


class TestAnswers(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build(2800)

    def test_table_and_headline(self):
        out = ask(self.svc, "NSX 라이선스 알려줘")
        self.assertEqual(out["used"]["query"], "licenses")
        self.assertTrue(out["headline"].startswith("NSX 라이선스 2개 — 평가판 1, 30일 안에 만료 1."), out["headline"])
        self.assertNotIn("_query", out["headline"])          # the user reads it: no tool names (157)
        self.assertIn("vcenter_query", out["note"])
        table = out["data"]["table"]
        self.assertIn("NX0EV-AL000-00000-00000-*****", table)
        self.assertIn("20일 남음", table)
        self.assertIn("만료일 정보 없음(NSX 가 주지 않음)", table)   # not "없음" (review M4)
        self.assertIn("ks-vcs9-mgmt.rainbow.lab", table)
        self.assertNotIn("_left", table)
        dump = json.dumps(out, ensure_ascii=False)
        for key in FULL_KEYS:
            self.assertNotIn(key, dump)

    def test_vcf9_evaluation_licence(self):
        # 157: a VCF 9 licence -- UUID key, no product, is_eval false, description "Evaluation Mode".
        saved = demo_dryrun.LICENSES[:]
        try:
            demo_dryrun.LICENSES[:] = [{"license_key": "7a008b75-843a-4406-a947-0123456789ab", "is_eval": False,
                                        "is_expired": False, "expiry": int((time.time() + 55 * 86400) * 1000),
                                        "description": "Evaluation Mode", "quantity": 0,
                                        "vc_names": ["ks-vcs9-mgmt.rainbow.lab"]}]
            out = ask(self.svc, "NSX 라이선스 알려줘")
        finally:
            demo_dryrun.LICENSES[:] = saved
        self.assertTrue(out["headline"].startswith("NSX 라이선스 1개 — 평가판 1."), out["headline"])
        table = out["data"]["table"]
        self.assertNotIn("| product |", table)
        self.assertIn("| 예 |", table)
        self.assertIn("7a008b75-843a-4406-a947-************", table)
        self.assertNotIn("0123456789ab", json.dumps(out, ensure_ascii=False))

    def test_none_and_failure(self):
        saved = demo_dryrun.LICENSES[:]
        try:
            demo_dryrun.LICENSES.clear()
            out = ask(self.svc, "NSX 라이선스 알려줘")
            self.assertIn("등록된 라이선스가 없습니다", out["headline"])
        finally:
            demo_dryrun.LICENSES[:] = saved
        fake = demo_dryrun.FakeNsx
        real = fake.send

        async def refused(this, prepared):
            if prepared.url.split("?")[0].endswith("/api/v1/licenses"):
                return 403, {"error_code": 401, "error_message": "The credentials were incorrect or the account "
                             "specified has been locked."}, {}
            return await real(this, prepared)
        fake.send = refused
        try:
            out = ask(demo_dryrun.build(2800), "NSX 라이선스 알려줘")
        finally:
            fake.send = real
        self.assertTrue(out.get("error") or out.get("suggested_reply") or out.get("detail"), out)
        self.assertNotIn("라이선스 0", json.dumps(out, ensure_ascii=False))

    def test_small_cap(self):
        svc = demo_dryrun.build(1000)
        out = ask(svc, "NSX 라이선스 알려줘")
        self.assertLessEqual(wire_len(out), 1000)
        for key in FULL_KEYS:
            self.assertNotIn(key, json.dumps(out, ensure_ascii=False))


class TestQaOn52(unittest.TestCase):
    """Admin QA on #52 (2026-10-22)."""

    def setUp(self):
        self.svc = demo_dryrun.build(2800)

    def _ask(self, question, **kw):
        return slim_result(asyncio.run(self.svc.query(request=question, limit=15, **kw)))

    def test_h1_a_name_does_not_empty_the_table(self):
        for q, kw in (("ks-nsx9-mgr 라이선스", {}), ("라이선스 보여줘", {"name": "NSX"}),
                      ("NSX 라이선스", {"name": "nsx-mgr-01"})):
            out = self._ask(q, **kw)
            self.assertTrue(out["headline"].startswith("NSX 라이선스 2개"), (q, out.get("headline")))

    def test_m1_spaced_values_are_not_keys(self):
        from nsx_mcp.routes import license_field_mask, shown_license_value
        self.assertIsNone(license_field_mask("Evaluation Mode"))
        self.assertEqual(shown_license_value("SHORT"), "SHORT")
        row = license_row({"license_key": "Evaluation Mode", "description": "key AB0CD-1234E-56F7G-8H9J0-1AB2C"})
        self.assertEqual(row["key"], "Evaluation Mode")
        self.assertEqual(row["edition"], "key AB0CD-1234E-56F7G-8H9J0-*****")     # L1

    def test_m2_other_products_are_handed_over(self):
        for q, other in (("vCenter 라이선스 만료일", "vcenter_query"), ("esx08 에 할당된 라이선스", "vcenter_query"),
                         ("Operations 라이선스", "ops_query")):
            out = self._ask(q)
            self.assertEqual((out.get("redirect"), out.get("other_tool")), ("other_tool", other), q)

    def test_m3_evaluation_without_a_date(self):
        row = license_row({"license_key": "AAAAA-BBBBB-CCCCC-DDDDD-EEEEE", "is_eval": True, "expiry": 0})
        self.assertEqual(row["expires"], "만료일 모름(평가판)")
        row = license_row({"license_key": "AAAAA-BBBBB-CCCCC-DDDDD-EEEEE", "description": "Evaluation Mode"})
        self.assertEqual(row["expires"], "만료일 모름(평가판)")

    def test_m5_status_and_evaluation_end(self):
        for q in ("NSX 라이선스 상태 어떻게 돼?", "NSX 평가판 언제 끝나?"):
            self.assertEqual(self._ask(q)["used"]["query"], "licenses", q)
        self.assertNotEqual(getattr(match_route("NSX 라이선스 추가하는 방법"), "key", ""), "licenses")

    def test_l2_expiry_counts_said_when_zero(self):
        saved = demo_dryrun.LICENSES[:]
        try:
            demo_dryrun.LICENSES[:] = [x for x in saved if not x.get("is_eval")]
            out = self._ask("NSX 라이선스 만료일 언제야?")
        finally:
            demo_dryrun.LICENSES[:] = saved
        self.assertIn("30일 안에 만료 0, 만료됨 0", out["headline"])

    def test_l5_raw_reads_redact_the_key(self):
        from nsx_mcp.api_client import redact
        self.assertEqual(redact({"results": [{"license_key": FULL_KEYS[1]}]}),
                         {"results": [{"license_key": "***REDACTED***"}]})


class TestReviewOn52(unittest.TestCase):
    """Admin review on #52 (2026-10-23 13:21 KST)."""

    def setUp(self):
        self.svc = demo_dryrun.build(2800)

    def _ask(self, question, **kw):
        return slim_result(asyncio.run(self.svc.query(request=question, limit=15, **kw)))

    def test_h1_other_products_are_no_nsx_table(self):
        for q in ("Avi 라이선스", "vGPU 라이선스 확인", "HCX 라이선스", "엔비디아 라이선스"):
            with self.subTest(q=q):
                self.assertNotEqual(getattr(match_route(q), "key", ""), "licenses")
                self.assertNotIn("NSX 라이선스", str(self._ask(q).get("headline") or ""))
        out = self._ask("VCF 라이선스 알려줘")
        self.assertEqual((out.get("redirect"), out.get("other_tool")), ("other_tool", "ops_query"))
        # Still ours: NSX named, or no product at all.
        for q in ("NSX 라이선스 알려줘", "라이선스 알려줘"):
            self.assertEqual(match_route(q).key, "licenses", q)

    def test_m1_change_requests_say_read_only_first(self):
        for q in ("NSX 라이선스 삭제해줘", "NSX 라이선스 키 변경해줘"):
            with self.subTest(q=q):
                out = self._ask(q)
                self.assertEqual(out["used"]["query"], "licenses")
                self.assertTrue(out["headline"].startswith("이 서버는 읽기 전용이라 라이선스를 추가·변경·삭제하지 않습니다"),
                                out["headline"])
        self.assertNotIn("읽기 전용", self._ask("NSX 라이선스 알려줘")["headline"])

    def test_m2_another_objects_name_is_handed_over(self):
        for q, kw in (("라이선스 알려줘", {"name": "esx08"}), ("ks-vcs9-mgmt 라이선스", {})):
            with self.subTest(q=q, kw=kw):
                out = self._ask(q, **kw)
                self.assertEqual((out.get("redirect"), out.get("other_tool")), ("other_tool", "vcenter_query"))

    def test_m3_a_long_list_says_what_it_shows_and_sorts_by_expiry(self):
        now = time.time()
        many = [{"license_key": f"AAAAA-BBBBB-CCCCC-DDDDD-{i:05d}", "description": f"NSX Enterprise #{i}",
                 "product_name": "NSX", "product_version": "9.1", "is_eval": False, "is_expired": False,
                 "expiry": int((now + (200 - 3 * i) * 86400) * 1000), "quantity": 8, "capacity_type": "CPU"}
                for i in range(40)]
        saved = demo_dryrun.LICENSES[:]
        try:
            demo_dryrun.LICENSES[:] = many
            out = self._ask("NSX 라이선스 만료일 언제야?")
        finally:
            demo_dryrun.LICENSES[:] = saved
        self.assertIn("NSX 라이선스 40개", out["headline"])
        self.assertRegex(out["headline"], r"표에는 1~\d+번째\.$")
        table = out["data"]["table"] if isinstance(out.get("data"), dict) else str(out.get("data"))
        first = [ln for ln in table.splitlines() if "#" in ln][0]
        self.assertIn("#39", first)                      # 200 - 117 = 83 days, the nearest

    def test_m4_undated_is_not_no_expiry(self):
        row = license_row({"license_key": "AAAAA-BBBBB-CCCCC-DDDDD-EEEEE", "is_eval": False})
        self.assertEqual(row["expires"], "만료일 정보 없음(NSX 가 주지 않음)")

    def test_l1_the_key_column_is_always_masked(self):
        for raw, shown in (("ABCDE-12345", "ABCDE-*****"), ("abcd1234", "********"),
                           ("Evaluation Mode", "Evaluation Mode")):
            self.assertEqual(license_row({"license_key": raw})["key"], shown, raw)

    def test_l2_usage_is_said_missing(self):
        self.assertIn("사용량은 이 목록에 없음", self._ask("NSX 라이선스 사용량")["headline"])

    def test_l3_an_edge_licence_is_a_licence(self):
        for q in ("NSX Edge 라이선스", "엣지 노드 라이선스 확인"):
            self.assertEqual(match_route(q).key, "licenses", q)

    def test_l4_seoul_without_tzdata_is_still_kst(self):
        from datetime import timedelta
        from unittest import mock
        from nsx_mcp import routes
        with mock.patch.object(routes, "ZoneInfo", side_effect=Exception("no tzdata")):
            self.assertEqual(routes._user_tz().utcoffset(None), timedelta(hours=9))



class TestTheDayItRunsOut(unittest.TestCase):
    """2026-12-15: the lab's evaluation licence ran out that day and the row said "0일 남음"."""

    def test_today_is_said_as_today(self):
        import datetime as dt
        from nsx_mcp.routes import _user_tz
        tz = _user_tz()
        noon = dt.datetime.now(tz).replace(hour=12, minute=0, second=0, microsecond=0)
        for days, want in ((0, "(오늘 만료)"), (1, "(1일 남음)"), (-1, "(만료됨, 1일 지남)")):
            when = noon + dt.timedelta(days=days)
            row = license_row({"license_key": "X", "is_eval": True, "expiry": int(when.timestamp() * 1000)})
            self.assertEqual(row["expires"], f"{when.date().isoformat()} {want}", days)

    def test_expired_wins_over_today(self):
        # #1074 QA P3-2: NSX says is_expired on the day itself once the hour has passed -- "만료됨", not "오늘 만료".
        import datetime as dt
        from nsx_mcp.routes import _user_tz
        noon = dt.datetime.now(_user_tz()).replace(hour=12, minute=0, second=0, microsecond=0)
        row = license_row({"license_key": "X", "is_eval": True, "is_expired": True, "expiry": int(noon.timestamp() * 1000)})
        self.assertEqual(row["expires"], f"{noon.date().isoformat()} (만료됨)")

if __name__ == "__main__":
    unittest.main()
