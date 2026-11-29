"""Issue #449 (159, 2026-11-10 evening), the third suggestion: "NSX Manager 백업 주기/설정 여부" was answered "not available,
look in the NSX console" although the manager says it: GET /api/v1/cluster/backups/overview has the automated backup on or off,
the schedule, the backup file server and how the last cluster, node and inventory backups ended.

The sentences that reach the route (a setting or the state of the backup), the ones that do not (how to set one up, a restore,
a failure, another product's backup), the text of a schedule, and the answer with the demo manager and with the ways an
overview can look (off, a failed backup, one in progress, no history, a refused read).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_nsx_backup_449
"""
from __future__ import annotations

import asyncio
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                                             # noqa: E402
from nsx_mcp.config import Config                                              # noqa: E402
from nsx_mcp.routes import backup_headline, backup_rows, backup_schedule_text, match_route   # noqa: E402
from nsx_mcp.spec_index import ApiIndex                                        # noqa: E402
from nsx_mcp.tools import ToolService, slim_result                             # noqa: E402

MANAGER = "/api/v1"


class Nsx(demo_dryrun.FakeNsx):
    """The demo manager with its backup overview replaced (or refused)."""

    def __init__(self, overview=None, status=200):
        super().__init__()
        self.overview, self.status = overview, status

    async def send(self, prepared):
        path = prepared.url.split("https://nsx", 1)[1].split("?")[0]
        if path == f"{MANAGER}/cluster/backups/overview" and self.overview is not None:
            self.calls.append(path)
            return self.status, self.overview, {}
        return await super().send(prepared)


def ask(question, fake=None):
    cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800, lean_tools=True,
                 read_only=True, spec_source="/nonexistent")
    svc = ToolService(cfg, ApiIndex(), fake or demo_dryrun.FakeNsx())
    return slim_result(asyncio.run(svc.query(request=question, limit=15)))


def table_of(out):
    return out["data"]["table"]


class TestWhichSentences(unittest.TestCase):

    def test_a_setting_or_the_state_of_the_backup(self):
        for q in ("NSX Manager 백업 주기", "NSX Manager 백업 주기나 설정 여부 알려줘", "nsx 백업 스케줄 보여줘",
                  "NSX 백업 서버 어디로 설정돼 있어?", "NSX 마지막 백업 언제야", "nsx 백업 상태 알려줘", "NSX backup schedule",
                  "NSX 자동 백업 켜져 있어?"):
            with self.subTest(q=q):
                self.assertEqual(getattr(match_route(q), "key", ""), "nsx_backup", q)

    def test_not_a_how_to_a_restore_a_failure_or_another_product(self):
        for q in ("nsx 매니저 백업을 하려면 어떻게 해?", "NSX 백업 설정 방법", "NSX 백업 복원 방법", "NSX 백업 복구 설정",
                  "NSX 백업이 실패했어", "NSX 백업 오류 원인", "NSX 백업 실패 알람", "vCenter 백업 상태", "SDDC Manager 백업 주기",
                  "esx08 백업 설정", "NSX 백업 문서 알려줘",
                  "VCF 백업 상태", "Ops 백업 상태 알려줘", "관리 컴포넌트 마지막 백업 시각은?", "백업 주기 알려줘", "백업 상태"):
            with self.subTest(q=q):
                self.assertNotEqual(getattr(match_route(q), "key", ""), "nsx_backup", q)

    def test_the_manager_status_stays(self):
        for q in ("NSX Manager 상태", "NSX 매니저 클러스터 상태 알려줘", "NSX 버전"):
            with self.subTest(q=q):
                self.assertEqual(getattr(match_route(q), "key", ""), "cluster_status", q)


class TestTheSchedule(unittest.TestCase):

    def test_weekly(self):
        sched = {"backup_schedule": {"resource_type": "WeeklyBackupSchedule", "days_of_week": [3, 1], "hour_of_day": 2, "minute_of_day": 5}}
        self.assertEqual(backup_schedule_text(sched), "매주 월·수 02:05 (NSX Manager 시각)")

    def test_every_day(self):
        sched = {"backup_schedule": {"resource_type": "WeeklyBackupSchedule", "days_of_week": list(range(7)), "hour_of_day": 23, "minute_of_day": 0}}
        self.assertEqual(backup_schedule_text(sched), "매일 23:00 (NSX Manager 시각)")

    def test_interval(self):
        for seconds, text in ((3600, "1시간마다 (3600초)"), (86400, "1일마다 (86400초)"), (1800, "30분마다 (1800초)"), (90, "90초마다")):
            with self.subTest(seconds=seconds):
                sched = {"backup_schedule": {"resource_type": "IntervalBackupSchedule", "seconds_between_backups": seconds}}
                self.assertEqual(backup_schedule_text(sched), text)

    def test_none(self):
        self.assertEqual(backup_schedule_text({}), "일정 없음")
        self.assertEqual(backup_schedule_text({"backup_schedule": {"resource_type": "WeeklyBackupSchedule", "days_of_week": []}}),
                         "매주 요일 미지정 00:00 (NSX Manager 시각)")


class TestTheAnswer(unittest.TestCase):

    def test_the_demo_manager(self):
        out = ask("NSX Manager 백업 주기")
        self.assertEqual(out["used"]["query"], "nsx_backup")
        head = out["headline"]
        self.assertIn("백업 켜짐", head)
        self.assertIn("매주 월·수 02:00", head)
        self.assertIn("마지막 클러스터 백업 성공 · 2026-11-10 02:01 KST", head)
        table = table_of(out)
        for line in ("| 자동 백업 | 켜짐 |", "| 백업 서버 | sftp://sftp.rainbow.lab:22/backup/nsx |",
                     "| 마지막 노드 백업 | 성공 · 2026-11-10 02:02 KST |", "| 마지막 인벤토리 백업 | 성공 · 2026-11-10 11:00 KST |"):
            self.assertIn(line, table)

    def test_the_same_answer_for_the_other_asks(self):
        base = ask("NSX Manager 백업 주기")["headline"]
        for q in ("NSX Manager 백업 설정 여부", "NSX 마지막 백업 언제야", "nsx 백업 상태 알려줘"):
            with self.subTest(q=q):
                self.assertEqual(ask(q)["headline"], base)

    def test_the_managers_name_is_not_a_backup_name(self):
        # QA of #453: "ks-nsx9-mgr 백업 주기 알려줘" -- also with the name as an argument -- answered "'ks-nsx9-mgr' 이름의
        # 백업 항목(은)는 없습니다" over a backup that is there: the rows are one manager cluster's settings, no name column.
        base = ask("NSX Manager 백업 주기")
        for q in ("ks-nsx9-mgr 백업 주기 알려줘", "nsx 매니저 ks-nsx9-mgr 백업 설정 여부"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(out["used"]["query"], "nsx_backup", out)
                self.assertEqual(out["headline"], base["headline"])
                self.assertIn("| 자동 백업 | 켜짐 |", table_of(out))
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800, lean_tools=True,
                     read_only=True, spec_source="/nonexistent")
        svc = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())
        named = slim_result(asyncio.run(svc.query(request="NSX Manager 백업 주기", name="ks-nsx9-mgr", limit=15)))
        self.assertEqual(named["headline"], base["headline"])
        self.assertIn("| 자동 백업 | 켜짐 |", table_of(named))

    def test_it_is_off(self):
        overview = copy.deepcopy(demo_dryrun.BACKUP_OVERVIEW)
        overview["backup_config"]["backup_enabled"] = False
        out = ask("NSX 백업 설정 여부", Nsx(overview))
        self.assertTrue(out["headline"].startswith("NSX Manager 백업 꺼짐 · 마지막 클러스터 백업"), out["headline"])
        self.assertNotIn("매주", out["headline"])

    def test_the_last_backup_failed(self):
        overview = copy.deepcopy(demo_dryrun.BACKUP_OVERVIEW)
        overview["backup_operation_history"]["cluster_backup_statuses"].append(
            {"backup_id": "b3", "start_time": 1794330000000, "end_time": 1794330060000, "success": False,
             "error_code": "BACKUP_SERVER_UNREACHABLE", "error_message": "sftp.rainbow.lab: connection timed out"})
        out = ask("NSX 마지막 백업 언제야", Nsx(overview))
        self.assertIn("마지막 클러스터 백업 실패 · 2026-11-11 ", out["headline"])
        self.assertIn("BACKUP_SERVER_UNREACHABLE", table_of(out))

    def test_one_in_progress(self):
        overview = copy.deepcopy(demo_dryrun.BACKUP_OVERVIEW)
        overview["current_backup_operation_status"] = {"operation_type": "BACKUP", "current_step": "BACKUP_CREATING_NODE_BACKUP",
                                                       "current_step_message": "Creating node backup", "start_time": 1794243600000}
        out = ask("NSX 백업 상태", Nsx(overview))
        self.assertIn("| 진행 중 | Creating node backup · 시작 2026-11-10 02:00 KST |", table_of(out))

    def test_no_history_and_no_server(self):
        overview = {"backup_config": {"backup_enabled": False}, "backup_operation_history": {}}
        out = ask("NSX 백업 설정 여부", Nsx(overview))
        self.assertEqual(out["headline"], "NSX Manager 백업 꺼짐 · 마지막 클러스터 백업 기록 없음")
        self.assertIn("| 백업 서버 | 등록 안 됨 |", table_of(out))

    def test_a_refused_read_is_said_not_made_up(self):
        out = ask("NSX 백업 주기", Nsx({"error_code": 403, "error_message": "Forbidden"}, status=403))
        self.assertNotIn("켜짐", str(out))
        self.assertFalse(out.get("ok", False) and "table" in (out.get("data") or {}), out)

    def test_no_secret_is_shown(self):
        overview = copy.deepcopy(demo_dryrun.BACKUP_OVERVIEW)
        overview["backup_config"]["passphrase"] = "S3cr3t-Passphrase!"
        overview["backup_config"]["remote_file_server"]["protocol"]["ssh_fingerprint"] = "SHA256:abcdef"
        overview["backup_config"]["remote_file_server"]["protocol"]["authentication_scheme"] = {"username": "backupsvc", "password": "pw"}
        out = str(ask("NSX Manager 백업 주기", Nsx(overview)))
        for secret in ("S3cr3t", "SHA256:abcdef", "backupsvc", "'pw'"):
            self.assertNotIn(secret, out)

    def test_the_rows_without_an_overview(self):
        self.assertEqual(backup_headline(backup_rows({})), "NSX Manager 백업 꺼짐 · 마지막 클러스터 백업 기록 없음")


if __name__ == "__main__":
    unittest.main()
