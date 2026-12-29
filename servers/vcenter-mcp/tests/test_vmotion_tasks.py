"""Failed vMotion and migration tasks from vCenter's task history (2026-11-21, GSS runbook vMotion).

"실패한 vMotion 있어?" was answered with the troubleshooting article (KB 376473), "vMotion 실패 내역 보여줘" with
"무엇의 목록인지 알려 주세요" and "storage vMotion 실패한 것 있어?" with a VM list. The answer reads the tasks that
ended in error in the window the sentence names and shows the migrations among them.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vmotion_tasks
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp import vmotion_tasks as V                # noqa: E402
from vcenter_mcp.tools import slim_result, wire_len       # noqa: E402

NOW = datetime(2026, 11, 21, 3, 0, tzinfo=timezone.utc)
DAY = (24, "")


class TestWhichSentences(unittest.TestCase):

    def test_a_question_about_the_record_of_failed_migrations_is_this_answer(self):
        for q in ("실패한 vMotion 있어?", "vMotion 실패 내역 보여줘", "최근 vMotion 실패 이력", "지난 3일 vMotion 실패한 작업",
                  "실패한 마이그레이션 작업 보여줘", "bvx-dev vMotion 실패 이력", "storage vMotion 실패한 것 있어?",
                  "오늘 vMotion 실패 몇 건이야", "vMotion 실패 건수", "어제 vMotion 에러 난 작업 목록", "vMotion 실패한 VM 알려줘",
                  "show failed vMotion tasks", "any failed migrations today", "list vmotion errors",
                  # Told with the word for the record ("작업"): the task and its error are what there is to show.
                  "vMotion 작업이 실패했어"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))

    def test_more_ways_to_ask_for_the_record(self):
        # Q777-8.
        for q in ("failed vMotions in the last 7 days", "vMotion 실패 없지?", "vMotion 실패가 없었는지 확인해줘", "VM 이관 실패 이력"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))
        # "X 간 마이그레이션" and cross-vCenter: between two of them, it is the VM that moves (Q777r2-7).
        for q in ("호스트 간 마이그레이션 실패 이력", "호스트간 마이그레이션 실패 있어?", "클러스터 간 마이그레이션 실패 이력",
                  "데이터센터 간 마이그레이션 실패 있어?", "vCenter 간 마이그레이션 실패 이력", "크로스 vCenter 마이그레이션 실패 있어?",
                  "failed migrations this week"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))
        # Q777r3-1: a checklist for when one fails is the article's, as on main -- "확인"·"알려" had made it the record's.
        for q in ("vMotion 실패 시 확인할 것", "vMotion 실패했을 때 확인할 것", "vMotion 실패시 점검 항목 알려줘", "vMotion 실패 시 확인 사항",
                  "vMotion 실패 시 확인해야 할 것 알려줘", "vMotion 실패했을 때 뭘 확인해?", "vMotion 실패 났을 때 확인할 것 알려줘",
                  "vMotion 실패 시 체크리스트 보여줘", "마이그레이션 실패 시 확인할 것", "클러스터 간 마이그레이션 실패 시 확인할 것"):
            with self.subTest(q):
                self.assertFalse(V.asks(q))
        for q in ("실패한 vMotion 있는지 확인해줘", "vMotion 실패 있었는지 확인", "지난 3시간 vMotion 실패 이력"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))
        for q in ("vMotion 실패 확인 방법", "vMotion 실패 원인 확인", "업무 이관 실패 이력", "vMotion 실패"):
            with self.subTest(q):
                self.assertFalse(V.asks(q))

    def test_a_migration_of_something_other_than_a_vm_is_not_this_record(self):
        # Q777-3: the VM task table read as "none failed" for a VCSA, HCX, NSX-V or VDS migration.
        for q in ("vCenter 마이그레이션 실패 이력", "VCSA 마이그레이션 실패 있어?", "HCX 마이그레이션 실패 있어?",
                  "V2T 마이그레이션 실패 있어?", "VDS 마이그레이션 실패 이력", "워크로드 도메인 마이그레이션 실패 이력",
                  "VKS 클러스터 마이그레이션 실패 있어?", "클러스터 마이그레이션 실패 내역", "vCenter migration failed 이력 보여줘",
                  "HCX vMotion 실패 이력", "인증서 마이그레이션 실패 있어?"):
            with self.subTest(q):
                self.assertFalse(V.asks(q))
        # A VM's: said alone, with vMotion, with the kind of move, a failure, record or time word, or a name.
        for q in ("실패한 마이그레이션 작업 보여줘", "마이그레이션 실패 목록", "콜드 마이그레이션 실패한 작업 있어?",
                  "DRS 마이그레이션 실패 내역 보여줘", "VM 마이그레이션 실패 이력", "VM 의 마이그레이션 실패 이력",
                  "데이터스토어 마이그레이션 실패 있어?", "스토리지 마이그레이션 실패 이력", "지난 3일 마이그레이션 실패한 작업",
                  "어제 마이그레이션 실패 있었어?", "bvx-dev 마이그레이션 실패 이력", "list failed migrations",
                  "migration error 있어?", "vCenter 에서 실패한 마이그레이션 작업 보여줘", "Cluster-01 클러스터 vMotion 실패 이력"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))

    def test_symptoms_documents_causes_logs_and_settings_stay_where_they_went(self):
        for q in (
                # A symptom told, and the bare words: the troubleshooting article's, as before.
                "vMotion 실패", "vMotion 이 실패했어", "vMotion 이 실패해, Destination host did not receive data from the source host",
                # How to fix it, why, what it means, what to do when: documents and the cause analysis.
                "vMotion 실패 해결 방법", "vMotion 실패 원인", "vMotion 왜 실패했어?", "vMotion 실패하면 어떻게 해?",
                "vMotion 실패 KB 보여줘", "vMotion 실패 관련 문서 있어?",
                # Log lines, alarms, counts over time: other tools'.
                "vMotion 실패 로그 보여줘", "지난 24시간 vMotion 실패 로그 시간대별로 몇 건이야", "vMotion 실패 로그 경로 어디야?",
                "vMotion 실패 알람 있어?", "vMotion 실패 추이 보여줘", "vMotion 실패 이벤트 있어?",
                # The vMotion network and its settings: the VMkernel table's.
                "vMotion vmk MTU 보여줘", "vMotion 네트워크 구성도", "vMotion 네트워크 오류 있어?", "vMotion 설정 확인",
                # No failure asked, or no migration.
                "vMotion 이력 보여줘", "오늘 vMotion 몇 번 했어?", "최근 실패한 작업 보여줘", "최근 작업 보여줘",
                "NSX 엣지 vMotion 권장 사항 알려줘", "vMotion 가능한 호스트 있어?", "VM 목록 보여줘"):
            with self.subTest(q):
                self.assertFalse(V.asks(q))


class TaskFilterSpec:
    class ByTime:
        def __init__(self, **kw):
            self.__dict__.update(kw)
    TimeOption = NS(startedTime="startedTime")


VIM = NS(TaskFilterSpec=TaskFilterSpec, TaskInfo=NS(State=NS(error="error")))


def task(key, vm="vm-01", desc="VirtualMachine.migrate", minutes=10, message="it failed", user="admin@vsphere.local", **more):
    info = NS(key=key, entityName=vm, descriptionId=desc, startTime=NOW - timedelta(minutes=minutes),
              error=NS(localizedMessage=message, fault=NS(msg="")), reason=NS(userName=user))
    info.__dict__.update(more)
    return info


class Collector:
    def __init__(self, pages, page_size_fails=False, read_fails_after=None):
        self.pages = list(pages)
        self.latestPage = self.pages.pop(0) if self.pages else []
        self.reads, self.destroyed, self.size = 0, False, None
        self.page_size_fails, self.read_fails_after = page_size_fails, read_fails_after

    def SetCollectorPageSize(self, n):
        if self.page_size_fails:
            raise ValueError("bad size")
        self.size = n

    def ReadPreviousTasks(self, maxCount):
        self.reads += 1
        if self.read_fails_after is not None and self.reads > self.read_fails_after:
            raise RuntimeError("session gone")
        return self.pages.pop(0) if self.pages else []

    def DestroyCollector(self):
        self.destroyed = True


def service_instance(collector, seen=None, fails=None):
    def create(filter):                                  # noqa: A002 - the SDK's argument name
        if fails:
            raise fails
        if seen is not None:
            seen.append(filter)
        return collector
    return NS(RetrieveContent=lambda: NS(taskManager=NS(CreateCollectorForTasks=create)))


class TestTheRead(unittest.TestCase):

    def test_only_tasks_that_ended_in_error_in_the_window_are_asked_for(self):
        spec = []
        col = Collector([[task("t1")]])
        rows = V.collect_blocking(service_instance(col, spec), VIM, 72, now=NOW)
        self.assertEqual((spec[0].state, spec[0].time.timeType), (["error"], "startedTime"))
        self.assertEqual((spec[0].time.beginTime, spec[0].time.endTime), (NOW - timedelta(hours=72), NOW))
        self.assertEqual([r["_key"] for r in rows], ["t1"])
        self.assertTrue(col.destroyed)

    def test_pages_are_read_back_until_two_in_a_row_bring_nothing_new(self):
        # A collector that does not scroll hands the same page again and again: the read stops, no row twice.
        first = [task("t3", minutes=5), task("t2", minutes=20)]
        col = Collector([first, [task("t1", minutes=40)], first, first, [task("t0", minutes=90)]])
        rows = V.collect_blocking(service_instance(col), VIM, 24, now=NOW)
        self.assertEqual([r["_key"] for r in rows], ["t3", "t2", "t1"])
        self.assertEqual(col.reads, 3)

    def test_the_first_read_back_repeating_the_latest_page_is_read_past(self):
        # Where the collector stands after it is made is the SDK's: if the first ReadPreviousTasks returns the latest
        # page once more, the older pages behind it are still read (they were dropped with no word of a cap).
        first = [task("t3", minutes=5), task("t2", minutes=20)]
        col = Collector([first, first, [task("t1", minutes=40)], [task("t0", minutes=90)]])
        rows = V.collect_blocking(service_instance(col), VIM, 24, now=NOW)
        self.assertEqual([r["_key"] for r in rows], ["t3", "t2", "t1", "t0"])
        self.assertFalse(any(r.get("_capped") for r in rows))

    def test_past_the_cap_the_newest_are_kept_and_the_answer_is_told(self):
        pages = [[task(f"t{p}-{i}", minutes=p * 100 + i) for i in range(V.PAGE)] for p in range(7)]
        rows = V.collect_blocking(service_instance(Collector(pages)), VIM, 24, now=NOW)
        self.assertEqual(len(rows), V.TASK_CAP)
        self.assertTrue(rows[0]["_capped"])
        self.assertEqual(rows[0]["_key"], "t0-0")              # newest first

    def test_a_refused_query_is_an_error_row_never_none(self):
        rows = V.collect_blocking(service_instance(None, fails=PermissionError("no access")), VIM, 24, now=NOW)
        self.assertEqual(rows, [{"_error": "PermissionError: no access"}])
        # The collector opens and its first page cannot be read: nothing was read, so it is the error too.

        class Broken(Collector):
            @property
            def latestPage(self):
                raise RuntimeError("session gone")

            @latestPage.setter
            def latestPage(self, value):
                pass
        col = Broken([])
        self.assertEqual(V.collect_blocking(service_instance(col), VIM, 24, now=NOW), [{"_error": "RuntimeError: session gone"}])
        self.assertTrue(col.destroyed)
        # An empty history is not an error: no failed task in the window.
        self.assertEqual(V.collect_blocking(service_instance(Collector([[]])), VIM, 24, now=NOW), [])

    def test_a_read_that_breaks_midway_keeps_what_it_has_and_says_it_is_not_all(self):
        col = Collector([[task("t2", minutes=5)], [task("t1", minutes=50)]], read_fails_after=1, page_size_fails=True)
        rows = V.collect_blocking(service_instance(col), VIM, 24, now=NOW)
        self.assertEqual([r["_key"] for r in rows], ["t2", "t1"])
        self.assertTrue(rows[0]["_capped"])
        self.assertTrue(col.destroyed)

    def test_what_a_task_reads_as(self):
        row = V.task_row(task("t1", vm="bvx-dev", message="  The vMotion failed\n because of X. "), lambda when: "STAMP")
        self.assertEqual((row["time"], row["vm"], row["task"], row["migration"], row["user"], row["error"]),
                         ("STAMP", "bvx-dev", "VirtualMachine.migrate", True, "admin@vsphere.local", "The vMotion failed because of X."))
        # Started by DRS or a schedule: no user name. No message: the fault's type. A naive time is UTC.
        class TaskReasonSchedule:                               # noqa: N801 - the SDK's type name
            pass

        class TaskReasonSystem:                                 # noqa: N801
            pass

        class NoCompatibleHost:
            msg = ""
        self.assertEqual(V.task_row(task("t", reason=TaskReasonSchedule()), str)["user"], "예약 작업")
        self.assertEqual(V.task_row(task("t", reason=TaskReasonSystem()), str)["user"], "시스템")
        bare = task("t", error=NS(localizedMessage="", fault=NoCompatibleHost()), startTime=datetime(2026, 11, 21, 1, 0))
        row = V.task_row(bare, str)
        self.assertEqual((row["error"], row["_when"]), ("NoCompatibleHost", datetime(2026, 11, 21, 1, 0, tzinfo=timezone.utc)))

    def test_which_tasks_are_migrations(self):
        for desc, kind in (("VirtualMachine.migrate", "호스트 이동(VirtualMachine.migrate)"),
                           ("VirtualMachine.relocate", "재배치(VirtualMachine.relocate)"),
                           ("Drm.ExecuteVMotionLRO", "DRS 이동(Drm.ExecuteVMotionLRO)")):
            self.assertTrue(V.is_migration(desc))
            self.assertEqual(V.kind_of(desc), kind)
        for desc in ("VirtualMachine.createSnapshot", "VirtualMachine.powerOn", "HostSystem.enterMaintenanceMode", ""):
            self.assertFalse(V.is_migration(desc))


def row(vm="vm-01", minutes=10, task_id="VirtualMachine.migrate", error="it failed", user="admin", **more):
    when = NOW - timedelta(minutes=minutes)
    return dict({"time": when.strftime("%m-%d %H:%M"), "_when": when, "vm": vm, "task": task_id,
                 "migration": V.is_migration(task_id), "user": user, "error": error, "_key": f"{vm}-{minutes}"}, **more)


UNSURE = ("'{}' 은 VM 이름으로 확인되지 않아 전체 VM 의 것을 보입니다(작업 기록에는 호스트·클러스터가 없어 "
          "그 이름으로는 가르지 못합니다). ")
UNREAD = "'{}' 이 VM 인지 확인하지 못해(VM 목록 읽기 실패) 전체 VM 의 것을 보입니다. "


def table_rows(reply):
    return [ln for ln in reply.split("\n") if ln.startswith("| ") and not ln.startswith("| 시각")]


class TestTheAnswer(unittest.TestCase):

    def test_the_failed_migrations_newest_first_with_the_other_failures_counted(self):
        raw = [row("vm-a", 5, error="no data from the source host"), row("vm-x", 30, "VirtualMachine.createSnapshot"),
               row("vm-b", 90, "VirtualMachine.relocate", "Insufficient disk space"), row("vm-a", 300, "Drm.ExecuteVMotionLRO")]
        out = V.answer(raw, "실패한 vMotion 있어?", "", DAY, 2800)
        self.assertTrue(out["ok"])
        self.assertEqual(out["reply"].split("\n\n")[0],
                         "지난 24시간 실패한 vMotion·마이그레이션 작업 3건(VM 2대) — 가장 최근 vm-a 11-21 02:55: "
                         "no data from the source host. 같은 기간 다른 종류의 실패 작업은 1건.")
        self.assertEqual(table_rows(out["reply"]),
                         ["| 11-21 02:55 | vm-a | 호스트 이동(VirtualMachine.migrate) | admin | no data from the source host |",
                          "| 11-21 01:30 | vm-b | 재배치(VirtualMachine.relocate) | admin | Insufficient disk space |",
                          "| 11-20 22:00 | vm-a | DRS 이동(Drm.ExecuteVMotionLRO) | admin | it failed |"])
        self.assertIn("출발·도착 호스트는 작업 기록에 없어 오류 문구로만 보입니다.", out["reply"])

    def test_what_to_ask_next_follows_the_error_in_the_table(self):
        # Q777-4: under "Insufficient disk space" the chips were the vMotion-network article and the vmk MTU table, and
        # "해결 방법 알려줘" searched the question's words.
        net = V.answer([row("vm-a", 5, error="The vMotion failed because the destination host did not receive data from "
                                             "the source host on the vMotion network.")], "실패한 vMotion 있어?", "", DAY, 2800)
        self.assertEqual(net["next"], V.NEXT)
        self.assertIn("원인은 \"vMotion 실패 해결 방법\"(문서)이나 로그로.", net["reply"])
        space = V.answer([row("vm-b", 5, "VirtualMachine.relocate", "Insufficient disk space on datastore 'ds-01'.")],
                         "실패한 vMotion 있어?", "", DAY, 2800)
        # By kind, never by the error text: the chip and a bare "해결 방법 알려줘" ask for the same article (Q777r3-2).
        self.assertEqual(net["solution_about"], V.NETWORK_ABOUT)
        for error in ("The migration was canceled because the amount of changing memory for the virtual machine was greater "
                      "than the available network bandwidth", "vMotion 네트워크에서 대상 호스트가 데이터를 받지 못했습니다.",
                      "Failed waiting for data. Error 195887179. Not found."):
            self.assertEqual(V.remedy(row(error=error))["about"], V.NETWORK_ABOUT, error)
        self.assertEqual(V.remedy(row(error="Enhanced vMotion Compatibility mode of the cluster does not allow this"))["about"],
                         "vMotion EVC CPU 호환성")
        self.assertEqual(net["solution_fixed"], "")
        # Q777r2-2: a search by the error text opened an unrelated article under most errors, headed with the error
        # as if it were its remedy. Only the kinds with a document that fits are searched.
        evc = V.answer([row("vm-e", 5, error="The target host does not support the virtual machine's current hardware "
                                             "requirements. Use a cluster with Enhanced vMotion Compatibility (EVC) enabled")],
                       "실패한 vMotion 있어?", "", DAY, 2800)
        self.assertEqual((evc["solution_about"], evc["next"]), ("vMotion EVC CPU 호환성", ["해결 방법 알려줘", "vm-e vMotion 실패 로그 보여줘"]))
        self.assertEqual(V.remedy(row(error="Host CPU is incompatible with the virtual machine's requirements at CPUID level 0x1"))["about"],
                         "vMotion EVC CPU 호환성")
        self.assertEqual(space["next"], ["여유 공간이 가장 적은 데이터스토어 3개", "vm-b vMotion 실패 로그 보여줘"])
        self.assertFalse(V.asks(space["next"][1]))                    # the log search's sentence, not this answer's
        self.assertEqual(space["solution_about"], "")
        self.assertTrue(space["solution_fixed"].startswith("이 오류('Insufficient disk space on datastore 'ds-01'.')는 데이터스토어 공간 부족입니다."))
        for error in ("Permission to perform this operation was denied.", "Operation timed out.",
                      "Unable to migrate: connected device 'CD/DVD drive 1' is not accessible", "GenericVmConfigFault", ""):
            with self.subTest(error):
                other = V.answer([row("vm-c", 5, error=error)], "실패한 vMotion 있어?", "", DAY, 2800)
                self.assertEqual(other["next"], ["vm-c vMotion 실패 로그 보여줘"])
                self.assertEqual(other["solution_about"], "")
                self.assertIn("에 맞는 문서를 찾지 못했습니다 — 오류 문구 그대로와 로그를 보세요.", other["solution_fixed"])
                self.assertIn("이 오류에 맞는 문서는 찾아 두지 않았습니다", other["reply"])
        # Cancelled by its user: nothing to fix. A vMotion the host gave up on is not that (Q777r2-6).
        gone = V.answer([row("vm-u", 5, error="The task was canceled by a user.")], "실패한 vMotion 있어?", "", DAY, 2800)
        self.assertIn("사용자가 취소한 작업이라 고칠 것이 없습니다", gone["solution_fixed"])
        slow = V.answer([row("vm-s", 5, error="The migration was canceled because the amount of changing memory for the "
                                              "virtual machine was greater than the available network bandwidth")],
                        "실패한 vMotion 있어?", "", DAY, 2800)
        self.assertNotIn("사용자가 취소한", slow["reply"])
        self.assertEqual(slow["next"], V.NEXT)

    def test_the_other_failures_counted_are_this_vms_when_the_answer_is_one_vms(self):
        # Q777-5: "다른 종류의 실패 작업은 1건" under bvx-testvm01 was another VM's failed snapshot.
        raw = [row("vm-a", 5), row("vm-x", 30, "VirtualMachine.createSnapshot"), row("vm-b", 90)]
        self.assertNotIn("다른 종류", V.answer(raw, "vm-a vMotion 실패 이력", "", DAY, 2800)["reply"])
        mine = raw + [row("vm-a", 40, "VirtualMachine.createSnapshot")]
        self.assertIn("같은 기간 vm-a 의 다른 종류의 실패 작업은 1건.", V.answer(mine, "vm-a vMotion 실패 이력", "", DAY, 2800)["reply"])
        self.assertIn("같은 기간 다른 종류의 실패 작업은 2건.", V.answer(mine, "실패한 vMotion 있어?", "", DAY, 2800)["reply"])

    def test_an_order_is_answered_with_the_record_and_says_it_changes_nothing(self):
        # Q777-7.
        raw = [row("vm-a", 5)]
        for q in ("vMotion 실패한 작업 취소해줘", "실패한 vMotion 작업 삭제해줘"):
            with self.subTest(q):
                self.assertTrue(V.answer(raw, q, "", DAY, 2800)["reply"].startswith(
                    "읽기 전용이라 작업을 취소·삭제·재시도하지 않습니다(실패로 끝난 작업은 취소할 것이 없습니다). 아래는 기록. 지난 24시간"))
        self.assertTrue(V.answer(raw, "실패한 vMotion 있어?", "", DAY, 2800)["reply"].startswith("지난 24시간"))

    def test_a_cancelled_task_is_in_the_count_and_said(self):
        raw = [row("vm-a", 5, error="The task was canceled by a user."), row("vm-b", 50)]
        self.assertIn("작업 2건(VM 2대) — 가장 최근 vm-a 11-21 02:55: The task was canceled by a user. 이 중 1건은 사용자가 취소한 작업.",
                      V.answer(raw, "실패한 vMotion 있어?", "", DAY, 2800)["reply"])

    def test_a_period_the_window_does_not_read_is_said(self):
        # Q777-6: minutes, "지난달" and a time of day were read as the default window with no word of it.
        self.assertEqual(V.unread_period("지난 30분 vMotion 실패 있어?"), "요청 30분 → 분 단위는 읽지 못함")
        self.assertEqual(V.unread_period("지난달 vMotion 실패 이력"), "요청 지난달 → 달 단위는 읽지 못함")
        self.assertEqual(V.unread_period("어제 밤 2시 vMotion 실패 있었어?"), "요청한 시각 범위는 읽지 못함")
        # Q777r2-3: a week whose words are not that calendar week (test_week_calendar_1222) is read as the seven days the
        # record goes back at most; a month, "그저께", a weekday are said not to be read.
        for q, word in (("이번 주 vMotion 실패 이력", "이번 주"), ("지난주 마이그레이션 실패 이력", "지난주"),
                        ("금주 vMotion 실패 있어?", "금주"), ("주말 동안 vMotion 실패 있어?", "주말")):
            self.assertEqual(V.window_for(q, 24, ""), (168, f"요청 {word} → 지난 7일로 조회"), q)
        self.assertEqual(V.window_for("지난 한 달 vMotion 실패 이력", 24, ""), (24, "요청 한 달 → 읽지 못함"))
        self.assertEqual(V.window_for("그저께 vMotion 실패 있어?", 24, ""), (24, "요청 그저께 → 읽지 못함"))
        self.assertEqual(V.window_for("지난 금요일 vMotion 실패 있어?", 24, ""), (24, "요청 금요일 → 읽지 못함"))
        for q, word in (("이번 분기 vMotion 실패 이력", "분기"), ("올해 vMotion 실패 이력", "올해"), ("주간 vMotion 실패 이력", "주간")):
            self.assertEqual(V.window_for(q, 24, ""), (24, f"요청 {word} → 읽지 못함"), q)
        # What the shared reader did read is left alone.
        self.assertEqual(V.window_for("최근 일주일 vMotion 실패", 168, ""), (168, ""))
        self.assertEqual(V.window_for("지난 2주 vMotion 실패", 168, "요청 14일 → 최대 7일로 조회"), (168, "요청 14일 → 최대 7일로 조회"))
        for q in ("지난 3일 vMotion 실패한 작업", "최근 24시간 vMotion 실패", "실패한 vMotion 있어?"):
            self.assertEqual(V.unread_period(q), "", q)

    def test_none_is_said_with_the_window_and_what_none_means(self):
        out = V.answer([], "지난 3일 vMotion 실패한 작업", "", (72, ""), 2800)
        self.assertEqual(out["reply"], "지난 3일 실패한 vMotion·마이그레이션 작업 없음 (조회한 기간에 기록 없음; "
                                       "작업 기록 보존 기간 밖이면 보이지 않습니다).")
        # Other tasks failed: said, so "none" is not read as "nothing failed".
        out = V.answer([row("vm-x", 30, "VirtualMachine.createSnapshot")], "실패한 vMotion 있어?", "", DAY, 2800)
        self.assertTrue(out["reply"].endswith("같은 기간 다른 종류의 실패 작업은 1건."))
        # The window the read used is what the line says, with its note (a cut ask, an ignored date).
        out = V.answer([], "지난 2주 vMotion 실패 이력", "", (168, "요청 14일 → 최대 7일로 조회"), 2800)
        self.assertTrue(out["reply"].startswith("지난 7일(요청 14일 → 최대 7일로 조회) 실패한 vMotion"))

    def test_one_vm_by_the_sentence_or_the_name_argument(self):
        raw = [row("bvx-dev", 5, error="E1"), row("bvx-web02", 60, error="E2")]
        out = V.answer(raw, "bvx-dev vMotion 실패 이력", "", DAY, 2800)
        self.assertTrue(out["reply"].startswith("bvx-dev: 지난 24시간 실패한 vMotion·마이그레이션 작업 1건 — 가장 최근 11-21 02:55: E1."))
        self.assertEqual(len(table_rows(out["reply"])), 1)
        self.assertEqual(len(table_rows(V.answer(raw, "vMotion 실패 이력", "BVX-WEB02", DAY, 2800)["reply"])), 1)
        # A VM of the inventory with no failed migration: said for that VM, with the others counted -- by the
        # name argument and by the sentence alike (Q777-2).
        known = ["bvx-dev", "bvx-web02", "BVX-DB01"]
        none = "BVX-DB01: 지난 24시간 실패한 vMotion·마이그레이션 작업 없음 (같은 기간 다른 VM 의 실패 2건은 있음)."
        self.assertEqual(V.answer(raw, "vMotion 실패 이력", "bvx-db01", DAY, 2800, known_vms=known)["reply"], none)
        self.assertEqual(V.answer(raw, "bvx-db01 vMotion 실패 이력", "", DAY, 2800, known_vms=known, asked="bvx-db01")["reply"],
                         none)
        # "bvx-dev" inside a longer name is not that VM.
        self.assertEqual(len(table_rows(V.answer(raw, "bvx-dev-02 vMotion 실패 이력", "", DAY, 2800)["reply"])), 2)

    def test_a_name_that_is_the_subject_or_a_host_does_not_narrow(self):
        raw = [row("bvx-dev", 5), row("bvx-web02", 60)]
        for name in ("vMotion", "vCenter", "VM"):
            self.assertEqual(len(table_rows(V.answer(raw, "vMotion 실패 이력", name, DAY, 2800)["reply"])), 2, name)
        out = V.answer(raw, "esx08 vMotion 실패 이력", "esx08.rainbow.lab", DAY, 2800, known_vms=[])
        self.assertEqual(len(table_rows(out["reply"])), 2)
        self.assertTrue(out["reply"].startswith(UNSURE.format("esx08.rainbow.lab") + "지난 24시간 실패한"), out["reply"][:160])

    def test_a_name_not_known_to_be_a_vm_is_never_answered_with_none(self):
        # Q777-1: "ks-esxi-01: 실패한 vMotion 없음 (다른 VM 의 실패 2건은 있음)" was said of a host. The record has no
        # host or cluster, so a name that is neither a failed task's VM nor a VM of the inventory does not narrow.
        raw = [row("bvx-dev", 5), row("bvx-web02", 60)]
        known = ["bvx-dev", "bvx-web02", "bvx-db01"]
        for name in ("ks-esxi-01", "esxi-01.corp.local", "ks-mgmt-cl01", "192.168.201.11", "ks-vcs8", "sr650-01", "esx08"):
            for vms in (known, None, []):                  # the inventory read, not read, empty
                with self.subTest(name=name, known=vms):
                    out = V.answer(raw, "vMotion 실패 이력", name, DAY, 2800, known_vms=vms)
                    # The inventory not read (None): that is what is not known -- the name is not called a host's
                    # (Q777r2-4).
                    said = (UNREAD if vms is None else UNSURE).format(name)
                    self.assertTrue(out["reply"].startswith(said + "지난 24시간 실패한 vMotion·마이그레이션 작업 2건(VM 2대)"))
                    self.assertNotIn("없음", out["reply"].split("\n")[0])
                    self.assertEqual(len(table_rows(out["reply"])), 2)
        # The same name in the sentence, lifted by the caller or seen as a host or an address (Q777-2).
        for q, asked, word in (("ks-esxi-01 vMotion 실패 이력", "ks-esxi-01", "ks-esxi-01"),
                               ("Cluster-01 클러스터 vMotion 실패 이력", "Cluster-01", "Cluster-01"),
                               ("bvx-testvm0 vMotion 실패 이력", "bvx-testvm0", "bvx-testvm0"),
                               ("192.168.201.11 호스트 vMotion 실패 이력", "", "192.168.201.11"),
                               ("esx08 vMotion 실패 이력", "", "esx08")):
            with self.subTest(q):
                out = V.answer(raw, q, "", DAY, 2800, known_vms=known, asked=asked)
                self.assertTrue(out["reply"].startswith(UNSURE.format(word)), out["reply"][:120])
                self.assertEqual(len(table_rows(out["reply"])), 2)
        # Nothing failed at all: still not "none for this name".
        out = V.answer([], "vMotion 실패 이력", "ks-esxi-01", DAY, 2800, known_vms=known)
        self.assertTrue(out["reply"].startswith(UNSURE.format("ks-esxi-01") + "지난 24시간 실패한 vMotion·마이그레이션 작업 없음 (조회한"))
        # A VM of the inventory asked in capitals is that VM (Q777r2-8).
        loud = V.answer(raw, "vMotion 실패 이력", "BVX-DB01", DAY, 2800, known_vms=known)
        self.assertTrue(loud["reply"].startswith("bvx-db01: 지난 24시간 실패한 vMotion·마이그레이션 작업 없음 (같은 기간 다른 VM"), loud["reply"][:80])
        self.assertTrue(V.answer(raw, "BVX-DB01 vMotion 실패 이력", "", DAY, 2800, known_vms=known, asked="BVX-DB01")["reply"]
                        .startswith("bvx-db01: 지난 24시간"))
        # The read-only sentence stays behind the name's (Q777r2-5).
        order = V.answer(raw, "ks-esxi-01 vMotion 실패 작업 취소해줘", "", DAY, 2800, known_vms=known, asked="ks-esxi-01")
        self.assertTrue(order["reply"].startswith(UNSURE.format("ks-esxi-01") + "읽기 전용이라 작업을 취소·삭제·재시도하지 않습니다"))

    def test_two_names_in_the_sentence_are_each_answered(self):
        # Q777r2-1: the longest name alone was answered; the other VM's failure was nowhere in the answer.
        raw = [row("bvx-testvm00", 5, error="E0"), row("bvx-testvm01", 60, error="E1"), row("vm-z", 90, error="Ez")]
        known = ["bvx-testvm00", "bvx-testvm01", "bvx-testvm02", "vm-z"]
        for q in ("bvx-testvm00 이랑 bvx-testvm01 vMotion 실패 이력", "bvx-testvm00, bvx-testvm01 vMotion 실패 있어?"):
            with self.subTest(q):
                out = V.answer(raw, q, "", DAY, 2800, known_vms=known)
                self.assertTrue(out["reply"].startswith("bvx-testvm00, bvx-testvm01: 지난 24시간 실패한 vMotion·마이그레이션 작업 2건"
                                                        "(VM 2대) — 가장 최근 bvx-testvm00 11-21 02:55: E0."), out["reply"][:120])
                self.assertEqual(len(table_rows(out["reply"])), 2)
        # One failed, one of the inventory without a failure: both are said.
        out = V.answer(raw, "bvx-testvm00 bvx-testvm02 vMotion 실패 이력", "", DAY, 2800, known_vms=known)
        self.assertTrue(out["reply"].startswith("bvx-testvm00: 지난 24시간 실패한 vMotion·마이그레이션 작업 1건 — 가장 최근 11-21 02:55: E0. "
                                                "bvx-testvm02 는 이 기간 실패한 vMotion·마이그레이션 없음."), out["reply"][:150])
        self.assertEqual(len(table_rows(out["reply"])), 1)
        # One failed, one that is no VM: the VM's rows, and the other is said to be left out.
        out = V.answer(raw, "esx08 에서 bvx-testvm00 vMotion 실패 있어?", "", DAY, 2800, known_vms=known)
        self.assertTrue(out["reply"].startswith("'esx08' 은 VM 이름으로 확인되지 않아 뺐습니다. bvx-testvm00: 지난 24시간"), out["reply"][:90])
        self.assertEqual(len(table_rows(out["reply"])), 1)
        # Neither has a failure and one is no VM: every VM's, and that is said.
        out = V.answer(raw, "bvx-testvm02 랑 ks-esxi-01 vMotion 실패 이력", "", DAY, 2800, known_vms=known)
        self.assertTrue(out["reply"].startswith(UNSURE.format("ks-esxi-01") + "지난 24시간 실패한 vMotion·마이그레이션 작업 3건(VM 3대)"))
        self.assertIn("bvx-testvm02 는 이 기간 실패한 vMotion·마이그레이션 없음.", out["reply"])
        # Q777r3-3: a name that is the start of another is its own VM.
        near = [row("app-db10", 5, error="E10")]
        both = ["app-db1", "app-db10"]
        for q in ("app-db1 이랑 app-db10 vMotion 실패 이력", "app-db10 이랑 app-db1 vMotion 실패 이력"):
            with self.subTest(q):
                out = V.answer(near, q, "", DAY, 2800, known_vms=both)
                self.assertTrue(out["reply"].startswith("app-db10: 지난 24시간 실패한 vMotion·마이그레이션 작업 1건"), out["reply"][:60])
                self.assertIn("app-db1 은 이 기간 실패한 vMotion·마이그레이션 없음.", out["reply"])
        self.assertTrue(V.needs_inventory(near, "app-db1 이랑 app-db10 vMotion 실패 이력", ""))
        self.assertTrue(V.answer(near, "app-db1 vMotion 실패 이력", "", DAY, 2800, known_vms=both, asked="app-db1")["reply"]
                        .startswith("app-db1: 지난 24시간 실패한 vMotion·마이그레이션 작업 없음 (같은 기간 다른 VM 의 실패 1건은 있음)."))
        # A host by its short name and its FQDN is one name.
        fq = V.answer(raw, "esx08 vMotion 실패 이력", "esx08.rainbow.lab", DAY, 2800, known_vms=known)
        self.assertTrue(fq["reply"].startswith(UNSURE.format("esx08.rainbow.lab")), fq["reply"][:80])
        # Q777r3-4: several names in the name argument, and a name argument beside another name in the sentence.
        out = V.answer(raw, "vMotion 실패 이력", "bvx-testvm00, bvx-testvm01", DAY, 2800, known_vms=known)
        self.assertTrue(out["reply"].startswith("bvx-testvm00, bvx-testvm01: 지난 24시간 실패한 vMotion·마이그레이션 작업 2건"), out["reply"][:70])
        out = V.answer(raw, "bvx-testvm01 vMotion 실패 이력", "bvx-testvm00", DAY, 2800, known_vms=known)
        self.assertEqual(len(table_rows(out["reply"])), 2)
        self.assertTrue(out["reply"].startswith("bvx-testvm00, bvx-testvm01: "))
        # One name stays as it was.
        self.assertEqual(len(table_rows(V.answer(raw, "bvx-testvm00 의 vMotion 실패 기록", "", DAY, 2800, known_vms=known)["reply"])), 1)
        self.assertEqual(len(table_rows(V.answer(raw, "실패한 vMotion 있어?", "", DAY, 2800, known_vms=known)["reply"])), 3)
        # No name anywhere: nothing is added.
        self.assertTrue(V.answer(raw, "실패한 vMotion 있어?", "", DAY, 2800, known_vms=known)["reply"].startswith("지난 24시간"))

    def test_what_was_not_read_is_said(self):
        raw = [row("vm-a", 5, _capped=True), row("vm-b", 50)]
        out = V.answer(raw, "vMotion 실패 몇 건이야", "", DAY, 2800)
        self.assertIn("❗ 실패 작업이 500건 상한을 넘어 최신 2건만 읽었습니다", out["reply"])
        self.assertIn("실패로 끝난 작업만 읽어, 성공한 vMotion 건수는 세지 않았습니다.", out["reply"])
        self.assertNotIn("성공한 vMotion 건수", V.answer(raw, "실패한 vMotion 있어?", "", DAY, 2800)["reply"])

    def test_a_refused_read_is_a_failure_not_none(self):
        out = V.answer([{"_error": "NoPermission: Permission to perform this operation was denied."}], "실패한 vMotion 있어?", "", DAY, 2800)
        self.assertEqual(out["error"], "vim_request_failed")
        self.assertEqual(out["headline"], "지난 24시간 작업 이력을 읽지 못했습니다: NoPermission: Permission to perform this operation was denied..")
        self.assertIn("Do not say there were no failed migrations", out["note"])

    def test_a_long_error_is_cut_and_a_bar_in_it_does_not_break_the_table(self):
        out = V.answer([row("vm-a", 5, error="x" * 200 + " | tail")], "실패한 vMotion 있어?", "", DAY, 2800)
        line = table_rows(out["reply"])[0]
        self.assertTrue(line.endswith("x" * 140 + "… |"), line[-30:])
        self.assertEqual(line.count("|"), 6)
        self.assertIn("x" * 90 + "…", out["reply"].split("\n\n")[0])
        self.assertNotIn("x" * 91, out["reply"].split("\n\n")[0])

    def test_many_failures_fit_the_cap_and_say_how_many_rows_are_shown(self):
        raw = [row(f"vm-{i:02d}", i + 1, error="The vMotion failed because the destination host did not receive data") for i in range(40)]
        for cap in (2800, 1500, 1000):
            with self.subTest(cap=cap):
                out = V.answer(raw, "실패한 vMotion 있어?", "", DAY, cap)
                self.assertLessEqual(len(json.dumps(out, ensure_ascii=False, indent=2)), cap)
                shown = len(table_rows(out["reply"]))
                self.assertIn(f"표시 {shown}/40(최신 순) — 이어보기 없음, VM 이름을 붙여 다시 물어 주세요.", out["reply"])
                self.assertTrue(table_rows(out["reply"])[0].startswith("| 11-21 02:59 | vm-00 |"))


def ask(service, question, **kw):
    return slim_result(asyncio.run(service.query(request=question, limit=kw.pop("limit", 20), **kw)))


class TestThroughTheService(unittest.TestCase):

    HEAD = ("지난 24시간 실패한 vMotion·마이그레이션 작업 2건(VM 2대) — 가장 최근 bvx-testvm00 2026-11-21 10:12 KST: "
            "The vMotion failed because the destination host did not receive data from the source host… "
            "같은 기간 다른 종류의 실패 작업은 1건.")

    def test_the_sentences_that_got_another_answer(self):
        service = demo_dryrun.build(2800)
        # main: "무엇의 목록인지 알려 주세요" x2, a VM list, and (with the documents loaded) KB 376473.
        for q in ("vMotion 실패 내역 보여줘", "실패한 마이그레이션 작업 보여줘", "storage vMotion 실패한 것 있어?",
                  "실패한 vMotion 있어?", "최근 vMotion 실패 이력"):
            with self.subTest(q):
                out = ask(service, q)
                self.assertIsNone(out.get("error"))
                self.assertEqual(out["used"]["source"], "vsphere-sdk")
                self.assertEqual(out["reply"].split("\n\n")[0], self.HEAD)
        one = ask(service, "vMotion 실패 이력", name="bvx-testvm01")
        self.assertTrue(one["reply"].startswith("bvx-testvm01: 지난 24시간 실패한 vMotion·마이그레이션 작업 1건"))

    def test_the_window_the_sentence_names_is_the_window_read(self):
        service = demo_dryrun.build(2800)
        asked = []
        inner = service.vim.collect_failed_tasks

        async def spy(hours):
            asked.append(hours)
            return await inner(hours)
        service.vim.collect_failed_tasks = spy
        self.assertTrue(ask(service, "지난 3일 vMotion 실패한 작업")["reply"].startswith("지난 3일 실패한"))
        self.assertTrue(ask(service, "지난 2주 vMotion 실패 이력")["reply"].startswith("지난 7일(요청 14일 → 최대 7일로 조회)"))
        ask(service, "실패한 vMotion 있어?")
        self.assertEqual(asked, [72, 168, 24])

    def test_with_the_documents_loaded_the_record_is_read_and_the_symptom_keeps_its_article(self):
        try:
            from test_chip_rest_section_552 import service as kb_service
            service = kb_service()
        except Exception as exc:                               # noqa: BLE001
            self.skipTest(f"no document bundle in this checkout: {exc}")
        if not service.kb.available():
            self.skipTest("no document bundle in this checkout")
        for q in ("실패한 vMotion 있어?", "최근 vMotion 실패 이력"):
            with self.subTest(q):
                self.assertEqual(ask(service, q)["reply"].split("\n\n")[0], self.HEAD)
        for q in ("vMotion 이 실패했어", "vMotion 실패 해결 방법", "vMotion 실패 원인"):
            with self.subTest(q):
                out = ask(service, q)
                self.assertEqual(out.get("source"), "kb")
                self.assertNotIn("마이그레이션 작업", str(out.get("reply") or ""))

    def test_the_remedy_asked_after_the_table_is_about_the_error_it_showed(self):
        # Through the service: the answer leaves what its remedy is about, and a period it did not read is in the line.
        svc = demo_dryrun.build(cap=2800)
        ask(svc, "bvx-testvm01 vMotion 실패 이력")
        # A datastore-space failure: no document is searched; the follow-up says so, and it is that answer's only.
        self.assertEqual(svc._last_question[0], "bvx-testvm01 vMotion 실패 이력")
        after = ask(svc, "해결 방법 알려줘")
        self.assertTrue(after["headline"].startswith("이 오류('Insufficient disk space on datastore 'rainbow-sr01-ds-01'.')는 "
                                                     "데이터스토어 공간 부족입니다."), after)
        self.assertNotIn("KB", str(after))
        net = demo_dryrun.build(cap=2800)
        ask(net, "bvx-testvm00 vMotion 실패 이력")
        self.assertEqual(net._last_question[0], V.NETWORK_ABOUT)
        self.assertEqual(net._solution_reply, ("", 0.0))
        ask(svc, "bvx-testvm01 vMotion 실패 이력")
        ask(svc, "호스트 목록 보여줘")
        self.assertEqual(svc._last_question[0], "호스트 목록 보여줘")          # the hint is that one answer's
        self.assertEqual(svc._solution_reply, ("", 0.0))
        out = ask(demo_dryrun.build(cap=2800), "지난 30분 vMotion 실패 있어?")
        self.assertTrue(out["reply"].startswith("지난 30분 실패한 vMotion"), out["reply"][:80])
        self.assertNotIn("solution_about", out)
        self.assertNotIn("solution_fixed", out)
        week = ask(demo_dryrun.build(cap=2800), "이번 주 vMotion 실패 이력")
        # The calendar week since the admin's decision of 2026-12-22 (test_week_calendar_1222).
        self.assertRegex(week["reply"], r"^이번 주\(\d\d-\d\d 월요일 0시부터\) 실패한 vMotion")

    def test_a_host_a_cluster_or_an_unknown_name_is_not_told_none(self):
        # Through the service: the inventory says which names are VMs (bvx-testvm02 is one, with no failure).
        for q, name in (("vMotion 실패 이력", "ks-esxi-01"), ("vMotion 실패 이력", "ks-mgmt-cl01"),
                        ("vMotion 실패 이력", "192.168.201.11"), ("bvx-db01 vMotion 실패 이력", None),
                        ("Cluster-01 클러스터 vMotion 실패 이력", None), ("esx08 vMotion 실패 이력", None)):
            with self.subTest(q=q, name=name):
                out = ask(demo_dryrun.build(cap=2800), q, **({"name": name} if name else {}))
                self.assertIn("은 VM 이름으로 확인되지 않아 전체 VM 의 것을 보입니다", out["reply"].split("\n")[0])
                self.assertEqual(len(table_rows(out["reply"])), 2)
        for q, name in (("vMotion 실패 이력", "bvx-testvm02"), ("bvx-testvm02 vMotion 실패 이력", None)):
            with self.subTest(q=q, name=name):
                out = ask(demo_dryrun.build(cap=2800), q, **({"name": name} if name else {}))
                self.assertTrue(out["reply"].startswith("bvx-testvm02: 지난 24시간 실패한 vMotion·마이그레이션 작업 없음 "
                                                        "(같은 기간 다른 VM 의 실패 2건은 있음)."))
        # The inventory not read: the name is not confirmed, and that is what is said.
        svc = demo_dryrun.build(cap=2800)

        async def broken(kind, properties):
            raise RuntimeError("down")
        svc.vim.collect_map = broken
        out = ask(svc, "vMotion 실패 이력", name="bvx-testvm02")
        self.assertTrue(out["reply"].startswith(UNREAD.format("bvx-testvm02").replace("' 이 VM", "' 가 VM")), out["reply"][:60])
        # The inventory is read only for a name that is not a failed task's VM already (Q777r2-4).
        seen = []
        svc = demo_dryrun.build(cap=2800)
        kept = svc.vim.collect_map

        async def counted(kind, properties):
            seen.append(kind)
            return await kept(kind, properties)
        svc.vim.collect_map = counted
        ask(svc, "vMotion 실패 이력", name="BVX-TESTVM01")
        ask(svc, "실패한 vMotion 있어?")
        self.assertEqual(seen, [])
        ask(svc, "vMotion 실패 이력", name="ks-esxi-01")
        self.assertEqual(len(seen), 1)
        # Another migration is not answered from the VM task record.
        for q in ("vCenter 마이그레이션 실패 이력", "HCX 마이그레이션 실패 있어?", "VDS 마이그레이션 실패 이력"):
            with self.subTest(q):
                self.assertNotIn("실패한 vMotion·마이그레이션 작업", str(ask(demo_dryrun.build(cap=2800), q)))

    def test_the_neighbours_keep_their_answers(self):
        service = demo_dryrun.build(2800)
        self.assertIn("vmk", str(ask(service, "vMotion vmk MTU 보여줘").get("headline") or "").lower())
        for q in ("vMotion 실패 로그 보여줘", "vMotion 이력 보여줘", "최근 실패한 작업 보여줘", "VM 목록 보여줘"):
            with self.subTest(q):
                self.assertNotIn("마이그레이션 작업", str(ask(service, q).get("reply") or ""))

    def test_without_the_sdk_or_with_a_failed_read_none_is_not_said(self):
        service = demo_dryrun.build(2800)

        async def broken(hours):
            raise RuntimeError("session expired")
        service.vim.collect_failed_tasks = broken
        out = ask(service, "실패한 vMotion 있어?")
        self.assertEqual((out["error"], out["headline"]), ("vim_request_failed", "작업 이력을 읽지 못했습니다(vSphere SDK 조회 실패)."))
        service.vim = None
        out = ask(service, "실패한 vMotion 있어?")
        self.assertEqual(out["error"], "vim_unavailable")
        self.assertIn("작업 이력은 vSphere SDK 경로로만", out["headline"])

    def test_small_caps(self):
        for cap in (1500, 1000):
            with self.subTest(cap=cap):
                out = ask(demo_dryrun.build(cap), "실패한 vMotion 있어?")
                self.assertLessEqual(wire_len(out), cap)
                self.assertTrue(out["reply"].startswith("지난 24시간 실패한 vMotion·마이그레이션 작업 2건(VM 2대)"))


class TestQaRound4(unittest.TestCase):
    """#777 QA round 4."""

    def test_a_word_the_record_is_not_asked_with_leaves_the_sentence_where_it_went(self):
        # Q777r4-1, the fourth of its kind: "vMotion 실패 + a noun + 알려줘" went to the table whenever the noun was not in
        # the list of document words. The reading is the other way round now -- every word must be one the record is
        # asked with -- so a noun nobody listed is the article's again.
        for q in ("vMotion 실패 트러블슈팅 알려줘", "vMotion 실패 대처법 알려줘", "vMotion 실패 확인 포인트 알려줘",
                  "vMotion 실패 트러블슈팅 순서 알려줘", "vMotion 실패 사전 점검 알려줘", "vMotion 실패 대응 방안 알려줘",
                  "vMotion 실패 확인 순서 알려줘", "vMotion 실패 확인법 알려줘", "vMotion 실패 확인하는 법 알려줘",
                  "vMotion 실패 진단 알려줘", "vMotion 실패 디버깅 알려줘", "vMotion 실패 팁 알려줘", "vMotion 실패 관련 자료 있어?",
                  "vMotion 실패 사례 알려줘", "vMotion 실패 대표적인 오류 알려줘", "vMotion 실패 주요 오류 코드 알려줘",
                  "vMotion 실패 자주 나는 오류 알려줘", "list of things to check when vMotion failed",
                  "show me vMotion failure troubleshooting steps", "vMotion 실패 점검 리스트 알려줘", "vMotion 실패 점검 순서 보여줘",
                  "vMotion 실패 확인 리스트",
                  # Nouns made up for this test: none of them is in any list.
                  "vMotion 실패 노하우 알려줘", "vMotion 실패 교훈 보여줘", "vMotion 실패 요령 있어?", "vMotion 실패 대비책 알려줘",
                  "vMotion 실패 보고서 만들어줘", "vMotion failure playbook 보여줘",
                  # A noun stuck to the failure word is another word.
                  "vMotion 실패사례 알려줘", "vMotion 오류코드 알려줘", "vMotion 실패시 알려줘",
                  # The checklists of round 3, now kept out by a word that is not the record's.
                  "vMotion 실패 시 확인할 것", "vMotion 실패 확인할 것 알려줘", "vMotion 실패했을 때 뭘 확인해?",
                  "vMotion 실패 점검 항목", "vMotion 실패 체크리스트"):
            with self.subTest(q):
                self.assertFalse(V.asks(q))
        # Each of these is kept out by its own term alone (the mutations that lived: "했을 때", "확인할 것").
        for q in ("vMotion 실패했을때 알려줘", "vMotion 실패 확인 리스트", "vMotion 실패 확인 목록 보여줘"):
            with self.subTest(q):
                self.assertTrue(V.only_asks_the_record(q))
                self.assertFalse(V.asks(q))
        # What the record is asked with is still taken -- its fields, a count, a time, names, an order it refuses.
        for q in ("실패한 vMotion 작업 보여줘", "어제 실패한 vMotion", "esx11 vMotion 실패 이력", "오늘 vMotion 실패 몇 건?",
                  "vMotion 실패 몇 건이야", "show failed vMotion tasks", "실패한 vMotion 목록 알려주세요", "실패한 vMotion 있는지 확인해줘",
                  "vMotion 실패 있었는지 확인", "vMotion 실패 메시지 보여줘", "vMotion 실패 시각 알려줘", "vMotion 실패 시간 알려줘",
                  "어제 vMotion 에러 난 작업 목록", "bvx-testvm00 이랑 bvx-testvm01 vMotion 실패 이력", "esx08 에서 bvx-testvm00 vMotion 실패 있어?",
                  "VM 의 마이그레이션 실패 이력", "호스트간 마이그레이션 실패 있어?", "데이터센터 간 마이그레이션 실패 있어?",
                  "이번 분기 vMotion 실패 이력", "올해 vMotion 실패 이력", "최근 일주일 vMotion 실패", "실패한 vMotion 작업 삭제해줘",
                  "failed vMotions in the last 7 days", "any failed migrations today?", "DRS 가 시도한 vMotion 중 실패한 것 있어?",
                  # Q777r4-4: "실패 시점" is when it failed, as 시각 and 시간 are.
                  "vMotion 실패 시점 알려줘", "bvx-testvm00 vMotion 실패 시점", "vMotion 실패 시점 보여줘", "vMotion 실패한 시점 알려줘"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))
        # A name is a word with a digit, a hyphen or a dot -- or anything in quotes. A bare word is not known to be one.
        self.assertTrue(V.asks("'webserver' vMotion 실패 이력"))
        self.assertFalse(V.asks("webserver vMotion 실패 이력"))

    def test_between_two_switches_it_is_not_a_vm_that_moves(self):
        # Q777r3-7: "X 간" made any migration a VM's.
        for q in ("VSS 와 VDS 간 마이그레이션 실패 이력", "NSX-V 와 NSX-T 간 마이그레이션 실패 이력", "VDS간 마이그레이션 실패 있어?"):
            with self.subTest(q):
                self.assertFalse(V.asks(q))
        for q in ("호스트 간 마이그레이션 실패 이력", "vCenter 간 마이그레이션 실패 있어?", "클러스터간 마이그레이션 실패 있어?"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))

    def test_an_inventory_that_was_not_read_is_not_a_name_that_is_no_vm(self):
        # Q777r4-3: with the VM list unread, a real VM beside a failed one was told "VM 이름으로 확인되지 않아 뺐습니다".
        raw = [row("bvx-testvm00", 5, error="E0"), row("app-db10", 9, error="E1")]
        out = V.answer(raw, "bvx-testvm00 vMotion 실패 이력", "bvx-testvm02", DAY, 2800, known_vms=None)
        self.assertTrue(out["reply"].startswith("'bvx-testvm02' 가 VM 인지 확인하지 못해(VM 목록 읽기 실패) 뺐습니다. bvx-testvm00: "),
                        out["reply"][:90])
        both = V.answer(raw, "app-db1 이랑 app-db10 vMotion 실패 이력", "", DAY, 2800, known_vms=None)
        self.assertTrue(both["reply"].startswith("'app-db1' 이 VM 인지 확인하지 못해(VM 목록 읽기 실패) 뺐습니다. "), both["reply"][:90])
        # Read, and not in it: that is what "확인되지 않아" means.
        read = V.answer(raw, "bvx-testvm00 vMotion 실패 이력", "ks-esxi-01", DAY, 2800, known_vms=["bvx-testvm00", "app-db10"])
        self.assertTrue(read["reply"].startswith("'ks-esxi-01' 은 VM 이름으로 확인되지 않아 뺐습니다. "), read["reply"][:90])

    def test_why_it_failed_asked_after_the_table_is_the_error_the_record_has(self):
        # Q777r4-2: "왜 실패했어?" after the table opened KB 389239 (a VCSA backup over SFTP).
        for q in ("왜 실패했어?", "왜 실패한 거야?", "실패 이유는?", "실패 원인 알려줘", "why did it fail?"):
            with self.subTest(q):
                self.assertTrue(V.asks_why(q))
        for q in ("vMotion 왜 실패했어?", "bvx-testvm00 왜 실패했어?", "해결 방법 알려줘", "왜?", "백업이 왜 실패했어?", "스냅샷 삭제는 왜 실패했어?",
                  "어제 그 작업 왜 실패했는지 로그로 알려줘"):
            with self.subTest(q):
                self.assertFalse(V.asks_why(q))
        svc = demo_dryrun.build(cap=2800)
        ask(svc, "실패한 vMotion 있어?")
        why = ask(svc, "왜 실패했어?")
        self.assertTrue(why["headline"].startswith("가장 최근 실패(bvx-testvm00 2026-11-21 10:12 KST)에 vCenter 가 남긴 사유: "
                                                   "'The vMotion failed because the destination host did not receive data"), why)
        self.assertEqual(why["used"]["source"], "follow-up")
        self.assertNotIn("solution_why", ask(demo_dryrun.build(cap=2800), "실패한 vMotion 있어?"))
        # The remedy after it is still the table's, and the reply is that answer's only.
        self.assertEqual(svc._last_question[0], V.NETWORK_ABOUT)
        ask(svc, "호스트 목록 보여줘")
        self.assertEqual(svc._why_reply, ("", 0.0))
        self.assertNotIn("vCenter 가 남긴 사유", str(ask(svc, "왜 실패했어?")))


class TestQaRound5(unittest.TestCase):
    """#777 QA round 5 (all P3)."""

    def test_a_hyphened_word_is_a_name_only_before_what_moved(self):
        # Q777r5-1: "vMotion 실패 best-practice 알려줘" was read as a VM called best-practice and answered with the table.
        for q in ("vMotion 실패 best-practice 알려줘", "vMotion 실패 trouble-shooting 알려줘", "vMotion 실패 pre-check 알려줘",
                  "vMotion 실패 check-list 알려줘", "vMotion 실패 step-by-step 알려줘", "vMotion 실패 work-around 알려줘",
                  "vMotion 실패 post-mortem 보여줘", "vMotion 실패 Q-A 알려줘"):
            with self.subTest(q):
                self.assertFalse(V.asks(q))
        # A name stands before the migration word, comes in quotes, or is the name argument.
        for q, name in (("bvx-dev vMotion 실패 이력", ""), ("esx-a.rainbow.lab 에서 실패한 vMotion 있어?", ""),
                        ("실패한 vMotion 중 'bvx-dev' 것 있어?", ""), ("vMotion 실패 이력 bvx-dev", "bvx-dev"),
                        ("vMotion 실패 이력 web-a 랑 web-b", "web-a, web-b"), ("webserver vMotion 실패 이력", "webserver")):
            with self.subTest(q):
                self.assertTrue(V.asks(q, name))
        self.assertFalse(V.asks("vMotion 실패 이력 bvx-dev"))
        # Through the service: the name argument that came with the sentence is what makes it one.
        svc = demo_dryrun.build(cap=2800)
        named = ask(svc, "vMotion 실패 이력 web-a", name="web-a")
        self.assertIn("실패한 vMotion·마이그레이션 작업", str(named.get("reply")))
        self.assertNotIn("실패한 vMotion·마이그레이션 작업", str(ask(svc, "vMotion 실패 이력 web-a").get("reply")))

    def test_a_number_of_kinds_and_the_word_about(self):
        # Q777r5-2: "3가지", "top5" count kinds out of a document; "관련" alone is no word of the record.
        for q in ("vMotion 실패 3가지 알려줘", "vMotion 실패 2가지 있어?", "vMotion 실패 top5 알려줘", "vMotion 실패 Top-5 알려줘",
                  "vMotion 실패 관련 알려줘", "vMotion 실패 관련 있어?", "vMotion 실패 관련 보여줘"):
            with self.subTest(q):
                self.assertFalse(V.asks(q))
        for q in ("vMotion 실패 3건 있어?", "지난 3일 vMotion 실패 이력", "최근 5개 vMotion 실패 작업 보여줘"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))

    def test_every_time_the_answer_reads_is_a_word_of_the_record(self):
        # Q777r5-3: the window's own patterns read "이번주", "저번 주", "엊그제"; the word list did not, and those sentences
        # went back to the article. Now the same patterns are what is taken out.
        for q in ("이번주 vMotion 실패 이력", "저번주 vMotion 실패 이력", "저번 주 vMotion 실패 이력", "이번달 vMotion 실패 있어?",
                  "엊그제 vMotion 실패 이력", "지난달 vMotion 실패 이력", "방금 vMotion 실패한 것 있어?", "야간 vMotion 실패 이력",
                  "월요일 새벽 vMotion 실패 있어?", "vMotion 실패한거 있어", "this week failed vMotion tasks",
                  # "조회" is how an operator asks for a record.
                  "vMotion 실패 이력 조회해줘", "실패한 vMotion 조회", "실패한 vMotion 찾아줘", "vMotion 실패 있는지 체크해줘"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))
        for q in ("이번주 vMotion 실패 체크리스트", "vMotion 실패 체크 포인트 알려줘"):
            with self.subTest(q):
                self.assertFalse(V.asks(q))
        out = ask(demo_dryrun.build(cap=2800), "vMotion 실패 이력 조회해줘")
        self.assertTrue(out["reply"].startswith("지난 24시간 실패한 vMotion·마이그레이션 작업 2건"), str(out)[:200])

    def test_why_it_failed_in_its_commonest_words_and_only_right_after_the_table(self):
        # Q777r5-4.
        for q in ("왜 안 됐어?", "왜 안 됐어요?", "왜 안 된 거야?", "실패 원인 분석해줘", "왜 실패했나요?", "실패 사유 알려줘"):
            with self.subTest(q):
                self.assertTrue(V.asks_why(q))
        svc = demo_dryrun.build(cap=2800)
        ask(svc, "실패한 vMotion 있어?")
        why = ask(svc, "왜 안 됐어?")
        self.assertTrue(why["headline"].startswith("가장 최근 실패(bvx-testvm00 "), why)
        self.assertEqual(why["next"][0], "해결 방법 알려줘")
        # An answer that failed in between ends it: the sentence is asked as it stands, not of a question long gone.
        ask(svc, "실패한 vMotion 있어?")
        self.assertEqual(ask(svc, "esx99 상태 보여줘").get("error"), "not_found")
        after = ask(svc, "왜 실패했어?")
        self.assertNotIn("vCenter 가 남긴 사유", str(after))
        self.assertNotEqual(after.get("error"), "no_previous_question")
        # Past the follow-up's time the reply is gone -- also for the sentence the remedy follow-up takes too.
        ask(svc, "실패한 vMotion 있어?")
        long_ago = svc._last_question[1] - 10 * 3600
        svc._last_question = (svc._last_question[0], long_ago)
        svc._why_reply = (svc._why_reply[0], long_ago)
        late = ask(svc, "실패 원인 알려줘")
        self.assertNotIn("vCenter 가 남긴 사유", str(late))

    def test_the_particle_follows_the_name(self):
        raw = [row("bvx-testvm00", 5, error="E0")]
        for name, said in (("bvx-testvm02", "'bvx-testvm02' 가 VM 인지"), ("app-db1", "'app-db1' 이 VM 인지"), ("웹서버", "'웹서버' 가 VM 인지")):
            with self.subTest(name):
                self.assertTrue(V.answer(raw, "vMotion 실패 이력", name, DAY, 2800, known_vms=None)["reply"].startswith(said))
        known = V.answer(raw, "vMotion 실패 이력", "db-node2", DAY, 2800, known_vms=["bvx-testvm00"])["reply"]
        self.assertTrue(known.startswith("'db-node2' 는 VM 이름으로 확인되지 않아 전체 VM 의 것을 보입니다"), known[:60])


class TestQaRound6(unittest.TestCase):
    """#777 QA round 6 (all P3)."""

    def first_line(self, question):
        return str(ask(demo_dryrun.build(cap=2800), question).get("reply") or "")

    def test_a_weekend_is_read_whole(self):
        # Q777r6-1: "이번 주말" was read as "이번 주" and the "말" left over sent the sentence back to the article.
        for q, said in (("이번 주말 vMotion 실패 있어?", "이번 주말"), ("지난 주말 vMotion 실패 이력", "지난 주말"),
                        ("이번 주말에 vMotion 실패 있었어?", "이번 주말"), ("지난주말 vMotion 실패 있었어?", "지난주말"),
                        ("주말에 vMotion 실패 있었어?", "주말")):       # "이번 주", "저번주": test_week_calendar_1222
            with self.subTest(q):
                self.assertTrue(V.asks(q))
                self.assertEqual(V.window_for(q, 24, ""), (168, f"요청 {said} → 지난 7일로 조회"))
                self.assertTrue(self.first_line(q).startswith(f"지난 7일(요청 {said} → 지난 7일로 조회) 실패한 vMotion"), self.first_line(q)[:80])

    def test_a_time_the_window_does_not_read_is_said(self):
        # Q777r6-2, r6-4: "야간" and "저번" were words that meant nothing to the answer; "어젯밤" was not taken at all.
        for q in ("야간 vMotion 실패 있었어?", "야간 마이그레이션 실패 있어?", "어젯밤 vMotion 실패 있었어?", "지난밤 vMotion 실패 있었어?",
                  "간밤에 vMotion 실패 있었어?", "새벽 vMotion 실패 있었어?", "정오 vMotion 실패 있었어?"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))
                self.assertEqual(V.unread_period(q), "요청한 시각 범위는 읽지 못함")
                self.assertTrue(self.first_line(q).startswith("지난 24시간(요청한 시각 범위는 읽지 못함) 실패한 vMotion"), self.first_line(q)[:80])
        for q, said in (("저번 vMotion 실패 이력", "저번"), ("지난번 vMotion 실패 이력", "지난번")):
            with self.subTest(q):
                self.assertTrue(V.asks(q))
                self.assertTrue(self.first_line(q).startswith(f"지난 24시간(요청 {said} → 읽지 못함) 실패한 vMotion"), self.first_line(q)[:80])
        # "저번 주" and "저번 달" are the week and the month, not that one time before.
        self.assertEqual(V.unread_period("저번 주 vMotion 실패 이력"), "")
        self.assertEqual(V.unread_period("저번 달 vMotion 실패 이력"), "요청 지난달 → 달 단위는 읽지 못함")
        # Inside a day and with the newest time in the first line: nothing to add.
        self.assertTrue(self.first_line("방금 vMotion 실패 있었어?").startswith("지난 24시간 실패한 vMotion"))
        # "이틀", "사흘" and the day of "어제 저녁" are read since 12-22 (vmotion_tasks.said_span, test_week_calendar_1222).
        for q, said in (("이틀 vMotion 실패 있었어?", "지난 2일"), ("사흘간 vMotion 실패 이력", "지난 3일")):
            with self.subTest(q):
                self.assertTrue(V.asks(q))
                self.assertTrue(self.first_line(q).startswith(said + " 실패한 vMotion"), self.first_line(q)[:60])
        # So many days ago is one day, which is not read, and no length back from now (Codex, #1176).
        for q, word in (("이틀 전 vMotion 실패 있었어?", "이틀"), ("사흘 전 vMotion 실패 이력", "사흘"), ("한 달 전 vMotion 실패 이력", "한 달")):
            with self.subTest(q):
                self.assertTrue(self.first_line(q).startswith(f"지난 24시간(요청 {word} → 읽지 못함) 실패한 vMotion"), self.first_line(q)[:80])
        self.assertRegex(self.first_line("어제 저녁 vMotion 실패 있었어?"), r"^어제\(\d\d-\d\d; 요청한 시각 범위는 읽지 못함\) 실패한 vMotion")
        for q, said in (("아침 vMotion 실패 있었어?", "요청한 시각 범위는 읽지 못함"),):
            with self.subTest(q):
                self.assertTrue(V.asks(q))
                self.assertIn(f"({said}) 실패한 vMotion", self.first_line(q)[:60])
        # A time the answer has its own pattern for is not also a word of the sentence reader's: a time word nobody
        # reads is then a word nobody knows, and the two lists cannot drift apart again.
        for word in ("야간", "저번", "어젯밤", "지난밤", "주말", "새벽", "밤", "아침", "저녁", "오전", "오후", "이틀", "사흘", "그제", "월요일"):
            with self.subTest(word):
                self.assertIsNone(V._KNOWN_WORD.fullmatch(word))
                self.assertTrue(V.asks(f"{word} vMotion 실패 있었어?"))
                self.assertRegex(self.first_line(f"{word} vMotion 실패 있었어?")[:30], {
                    "이틀": "^지난 2일 ", "사흘": "^지난 3일 ", "그제": r"^그저께\("}.get(word, r"\(요청"))

    def test_related_is_a_word_of_the_record_only_before_the_failure_word(self):
        # Q777r6-3: "vMotion 관련 실패 이력 보여줘" was answered "과거 시점의 값은 vCenter API 가 제공하지 않아".
        for q in ("vMotion 관련 실패 이력 보여줘", "vMotion 관련 실패 이력", "관련 vMotion 실패 이력", "마이그레이션 관련 실패 작업 있어?"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))
                self.assertTrue(self.first_line(q).startswith("지난 24시간 실패한 vMotion·마이그레이션 작업 2건"), self.first_line(q)[:80])
        for q in ("vMotion 실패 관련 알려줘", "vMotion 실패 관련 있어?", "vMotion 실패 관련 보여줘", "vMotion 관련 실패 사례 알려줘",
                  "vMotion 관련 실패 KB", "vMotion 관련 문서 실패 이력"):
            with self.subTest(q):
                self.assertFalse(V.asks(q))

    def test_checked_is_asked_like_confirmed(self):
        for q in ("vMotion 실패 체크해줘", "vMotion 실패 있는지 체크해줘", "vMotion 실패 확인해줘"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))
        for q in ("vMotion 실패 시 체크해야 할 항목", "vMotion 실패 체크해야 해?", "vMotion 실패 체크리스트", "이번주 vMotion 실패 체크리스트",
                  "vMotion 실패 내역 체크해야"):
            with self.subTest(q):
                self.assertFalse(V.asks(q))

    def test_after_the_cause_the_next_steps_are_the_remedy_and_that_vms_log(self):
        svc = demo_dryrun.build(cap=2800)
        ask(svc, "실패한 vMotion 있어?")
        self.assertEqual(ask(svc, "왜 안 됐어?")["next"], ["해결 방법 알려줘", "bvx-testvm00 vMotion 실패 로그 보여줘"])


if __name__ == "__main__":
    unittest.main()
