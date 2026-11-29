"""Time words alone stay with vCenter; only a trend subject goes to Operations.

2026-10-13: "실시간", "최근 24시간", "최신", "지난주" describe a window on
facts vCenter holds (creation time, snapshots, power state). They used to
be roadmap triggers in their own right. Now only 추이/이력/시계열/대비 and
the metric words send a question to VCF Operations.
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                              # noqa: E402
from vcenter_mcp.roadmap import unsupported_topic               # noqa: E402
from vcenter_mcp.tools import slim_result                       # noqa: E402


def ask(svc, q):
    return slim_result(asyncio.run(svc.query(request=q, limit=15)))


class TestTimeWords(unittest.TestCase):
    def test_time_words_alone_do_not_hit_the_roadmap(self):
        for q in ("최근 24시간 안에 생성된 VM 있어?", "지난주 생성된 VM", "실시간 VM 전원 상태 보여줘",
                  "최신 스냅샷 보여줘", "지난달 만든 VM", "최근 1시간 안에 생성된 VM"):
            self.assertIsNone(unsupported_topic(q), q)

    def test_trend_and_metric_subjects_still_go_to_operations(self):
        for q in ("지난 6개월 사용량 추이", "최근 24시간 CPU 사용률", "지난달 대비 VM 수가 얼마나 늘었어?",
                  "시간대별 IOPS"):
            topic = unsupported_topic(q)
            self.assertIsNotNone(topic, q)
            self.assertEqual(topic.product, "VCF Operations", q)

    def test_an_hour_window_is_judged_on_the_clock(self):
        svc = demo_dryrun.build()
        out = ask(svc, "최근 24시간 안에 생성된 VM 있어?")
        self.assertTrue(out.get("ok"), out)
        self.assertIn("1대가 해당", out.get("headline", ""))          # fixture: one VM created today
        self.assertIn("bvx-testvm00", out["data"]["table"])
        self.assertNotIn("_age_hours", out["data"]["table"])         # the helper never reaches the table
        out = ask(svc, "최근 30일 안에 생성된 VM 있어?")
        self.assertIn("17대가 해당", out.get("headline", ""))

    def test_last_week_is_the_previous_calendar_week(self):
        # 2026-10-13 (Tue): "지난주 생성된 VM" listed VMs made on the 12th
        # (this Monday) and today. Last week is Monday..Sunday before this
        # Monday, on the user's calendar (VC_TZ, Asia/Seoul by default).
        from datetime import datetime, timedelta
        from vcenter_mcp.vim_client import _local_tz
        now = datetime.now(_local_tz())
        monday = (now - timedelta(days=now.weekday())).date()
        svc = demo_dryrun.build()
        out = ask(svc, "지난주 생성된 VM")
        rows = out["data"]["table"].split("\n")[2:] if isinstance(out.get("data"), dict) else []
        for row in rows:
            made = datetime.fromisoformat(row.split("|")[2].strip()).date()
            self.assertTrue(monday - timedelta(days=7) <= made < monday, row)
        out = ask(svc, "이번주 생성된 VM")
        rows = out["data"]["table"].split("\n")[2:] if isinstance(out.get("data"), dict) else []
        for row in rows:
            made = datetime.fromisoformat(row.split("|")[2].strip()).date()
            self.assertTrue(monday <= made <= now.date(), row)

    def test_newest_first_without_an_explicit_sort(self):
        svc = demo_dryrun.build()
        out = ask(svc, "최신 VM 5개 보여줘")
        self.assertEqual(out["used"].get("source"), "vsphere-sdk", out)
        rows = out["data"]["table"].split("\n")[2:]
        self.assertEqual(len(rows), 5)
        self.assertIn("bvx-testvm00", rows[0])                       # created today
        ages = [int(r.split("|")[3]) for r in rows]
        self.assertEqual(ages, sorted(ages))


if __name__ == "__main__":
    unittest.main()
