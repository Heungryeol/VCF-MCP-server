"""Issue #24 (showcase F4, 2026-10-20): the VMs whose snapshot chain needs
consolidating (runtime.consolidationNeeded) and vCenter's own triggered
alarms (triggeredAlarmState) -- which sentences reach them, the tables, the
zero cases, and what still goes to Operations.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_consolidation_alarms
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp.tools import slim_result, asks_consolidation, asks_vcenter_alarms   # noqa: E402


def ask(svc, question, **kw):
    return slim_result(asyncio.run(svc.query(request=question, limit=kw.pop("limit", 20), **kw)))


class TestWhichSentences(unittest.TestCase):

    def test_consolidation_sentences(self):
        for q in ("디스크 통합이 필요한 VM 있어?", "consolidation needed VM 보여줘", "스냅샷 통합 필요한 VM",
                  "통합 필요(consolidation needed) 상태인 VM 있어?", "디스크 통합 안 된 VM"):
            self.assertTrue(asks_consolidation(q), q)
        for q in ("스냅샷 있는 VM 이름이랑 며칠 됐는지 한 표로", "VM 목록 보여줘", "통합 환경 상태"):
            self.assertFalse(asks_consolidation(q), q)

    def test_vcenter_alarm_sentences_and_operations_ones(self):
        for q in ("vCenter 알람 보여줘", "트리거된 알람 목록 보여줘", "sc-fill01 알람", "vCenter 알람 발생한 거 보여줘",
                  "triggered alarm 목록"):
            self.assertTrue(asks_vcenter_alarms(q), q)
        # Operations keeps severity, risk, trend, alert definitions, Logs and hardware codes.
        for q in ("경보를 심각도별로 집계해줘", "지난 24시간 심각도 높은 알람은?", "알림 설정 보여줘",
                  "Datastore is running out of disk space 알림 조치 방법은?", "esx08 알림 원인 로그 분석",
                  "XCC 이벤트 FQXSPPW0002L", "VCF 인프라 상태 요약"):
            self.assertFalse(asks_vcenter_alarms(q), q)


class TestConsolidation(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_the_vms_that_need_it(self):
        out = ask(self.svc, "디스크 통합이 필요한 VM 있어?")
        self.assertEqual(out["used"]["source"], "vsphere-sdk", out)       # slim_result keeps `source` only
        self.assertEqual(out["headline"], "디스크 통합이 필요한 VM 1대 (VM 188대 중): bvx-testvm00.")
        table = out["data"]["table"]
        self.assertTrue(table.startswith("| vm | consolidation_needed | host | datastore | snapshots | power_state |"), table)
        self.assertIn("| bvx-testvm00 | 예 | esx08.rainbow.lab | rainbow-sr00-ds-00 | 1 | poweredOff |", table)
        self.assertIn("The parent virtual disk has been modified", " ".join(out["next"]))

    def test_one_vm_asked_by_name(self):
        out = ask(self.svc, "bvx-testvm00 통합 필요해?")
        self.assertEqual(out["headline"], "bvx-testvm00: 디스크 통합이 필요합니다 (스냅샷 1개, poweredOff, esx08.rainbow.lab).")
        out = ask(self.svc, "bvx-testvm01 디스크 통합 상태")
        self.assertIn("필요하지 않습니다", out["headline"])
        out = ask(self.svc, "no-such-vm 통합 필요해?")
        self.assertEqual(out.get("error"), "not_found")

    def test_zero_says_how_many_were_read(self):
        for v in demo_dryrun.VMS:
            pass
        svc = demo_dryrun.build(cap=2800)
        original = demo_dryrun.Vim.collect

        async def none_needed(self_, kind, props):
            rows = await original(self_, kind, props)
            for r in rows:
                r["runtime.consolidationNeeded"] = False
            return rows
        demo_dryrun.Vim.collect = none_needed
        try:
            out = ask(svc, "디스크 통합이 필요한 VM 있어?")
        finally:
            demo_dryrun.Vim.collect = original
        self.assertEqual(out["headline"], "디스크 통합이 필요한 VM 은 없습니다 (VM 188대의 runtime.consolidationNeeded 를 읽음).")
        self.assertEqual(out["data"], [])

    def test_the_snapshot_table_carries_the_column(self):
        out = ask(self.svc, "스냅샷 있는 VM 이름이랑 며칠 됐는지 한 표로")
        self.assertIn("| consolidation_needed |", out["data"]["table"])
        self.assertIn("| bvx-testvm00 | before-patch |", out["data"]["table"])


class TestVcenterAlarms(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_every_triggered_alarm_red_first(self):
        out = ask(self.svc, "vCenter 알람 보여줘")
        self.assertEqual(out["used"]["source"], "vsphere-sdk", out)
        self.assertEqual(out["headline"], "vCenter 에 트리거된 알람 2개 — red 1, yellow 1, 미확인 1.")
        rows = [line for line in out["data"]["table"].split("\n")[2:]]
        self.assertTrue(rows[0].startswith("| Host connection and power state | esx11.rainbow.lab | HostSystem | red |"), rows[0])
        self.assertTrue(rows[1].startswith("| Virtual machine Consolidation Needed status | bvx-testvm00 | VirtualMachine | yellow |"), rows[1])
        self.assertIn("| 예 | VSPHERE.LOCAL\\Administrator |", rows[0])

    def test_one_objects_alarms_and_none(self):
        out = ask(self.svc, "bvx-testvm00 알람")
        self.assertEqual(out["headline"], "bvx-testvm00 의 트리거된 알람 1개 — red 0, yellow 1, 미확인 1.")
        self.assertEqual(out["next"][0], "bvx-testvm00 스냅샷 보여줘")      # a consolidation alarm points at the snapshots
        out = ask(self.svc, "bvx-testvm01 알람")
        self.assertEqual(out["headline"], "bvx-testvm01 의 트리거된 알람이 없습니다 (vCenter 의 triggeredAlarmState 를 읽음).")
        # A host's alarms are Operations' alerts in the checklist (QA on #27).
        out = ask(self.svc, "esx10 알람")
        self.assertEqual(out.get("other_tool"), "ops_query", out)

    def test_operations_questions_still_go_to_ops(self):
        out = ask(self.svc, "경보를 심각도별로 집계해줘")
        self.assertEqual(out.get("other_tool"), "ops_query", out)
        self.assertIn("vCenter 알람 보여줘", out.get("fallback_reply", ""))


if __name__ == "__main__":
    unittest.main()


class TestAlarmTimes(unittest.TestCase):
    """157 showed the raw ISO UTC stamp; the table shows the local minute."""

    def test_the_stamp_is_the_local_minute(self):
        import datetime as dt
        from vcenter_mcp.vim_client import _local_stamp
        fired = dt.datetime(2026, 9, 16, 9, 28, 32, 88999, tzinfo=dt.timezone.utc)
        self.assertEqual(_local_stamp(fired), "2026-09-16 18:28 KST")
        self.assertEqual(_local_stamp(dt.datetime(2026, 9, 16, 9, 28)), "2026-09-16 18:28 KST")
        self.assertEqual(_local_stamp(None), "")
        self.assertEqual(_local_stamp("2026-09-16"), "2026-09-16")

    def test_the_cell_reads_yes_or_no(self):
        # 157 showed "false" in the consolidation_needed cell; the snapshot
        # table says 예, so this one says 예/아니오.
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "디스크 통합이 필요한 VM 있어?")
        self.assertIn("| 예 |", out["data"]["table"])
        self.assertNotIn("True", out["data"]["table"])
        out = ask(svc, "bvx-testvm01 통합 필요해?")
        self.assertEqual(out["data"][0]["consolidation_needed"], "아니오")


class TestQAOn27(unittest.TestCase):
    """Admin QA on PR #27 (2026-10-20)."""

    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_errors_and_how_to_are_documents_not_the_table(self):
        for q in ("An error occurred while consolidating disks: The parent virtual disk has been modified "
                  "since the child was created",
                  "스냅샷 통합이 Failed to lock the file 오류로 실패해 해결 방법",
                  "An error occurred while consolidating disks: Could not open/create change tracking file",
                  "디스크 통합 방법", "Consolidation Needed 알람 해결 방법", "sc-fill01 알람 원인"):
            self.assertFalse(asks_consolidation(q), q)
            self.assertFalse(asks_vcenter_alarms(q), q)

    def test_product_integration_is_not_disk_consolidation(self):
        for q in ("vCenter 와 NSX 통합 상태 보여줘", "SSO 통합 필요해?", "Aria 통합 상태"):
            self.assertFalse(asks_consolidation(q), q)
        for q in ("디스크 통합이 필요한 VM 있어?", "bvx-mcp 통합 필요해?", "consolidation needed VM 보여줘"):
            self.assertTrue(asks_consolidation(q), q)

    def test_filters_it_cannot_apply_go_back(self):
        for q in ("지난 24시간 알람", "VMware Tools 알람", "esx11 알람", "열린 알람 보여줘"):
            self.assertFalse(asks_vcenter_alarms(q), q)

    def test_colour_and_acknowledged_filters(self):
        out = ask(self.svc, "Critical vCenter 알람 보여줘")
        self.assertIn("트리거된 red 알람 1개", out["headline"])
        out = ask(self.svc, "미확인 vCenter 알람")
        self.assertIn("미확인 알람 1개", out["headline"])
        self.assertNotIn("| 예 |", out["data"]["table"])
        out = ask(self.svc, "vCenter 알람 보여줘")
        self.assertIn("| 아니오 |", out["data"]["table"])               # not a blank cell

    def test_a_name_not_in_vcenter_goes_back(self):
        # QA3 on #27: not_found is not handed on; a name vCenter does not
        # have (an NSX gateway, a switch) is Operations' alert.
        for q in ("no-such-vm99 알람", "T0-gw01 알람", "arista-leaf01 알람 있어?"):
            out = ask(self.svc, q)
            self.assertEqual(out.get("other_tool"), "ops_query", (q, out))

    def test_many_alarms_keep_alarm_and_entity(self):
        async def many():
            return [{"alarm": f"Virtual machine CPU usage alarm number {n}", "entity": f"vm-{n:03d}",
                     "entity_type": "VirtualMachine", "status": "yellow" if n % 3 else "red",
                     "time": f"2026-10-20 1{n % 10}:00 KST", "acknowledged": False, "acknowledged_by": "",
                     "description": ""} for n in range(40)]
        self.svc.vim.collect_triggered_alarms = many
        out = ask(self.svc, "vCenter 알람 보여줘")
        header = out["data"]["table"].split("\n")[0]
        for col in ("alarm", "entity", "status", "time"):
            self.assertIn(col, header, header)
        lines = out["data"]["table"].split("\n")[2:]
        self.assertTrue(lines[0].split("|")[3].strip() == "red" or "red" in lines[0], lines[0])


class TestQA2On27(unittest.TestCase):
    """Admin QA 2 on PR #27 (2026-10-21): scope words, cut count, read-only."""

    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_object_kinds_filter_by_entity_type(self):
        out = ask(self.svc, "호스트 알람")
        self.assertEqual(out["headline"], "vCenter 에 트리거된 호스트 알람 1개 — red 1, yellow 0, 미확인 0.")
        self.assertNotIn("VirtualMachine", out["data"]["table"])
        out = ask(self.svc, "VM 알람 보여줘")
        self.assertEqual(out["headline"], "vCenter 에 트리거된 VM 알람 1개 — red 0, yellow 1, 미확인 1.")
        out = ask(self.svc, "데이터스토어 알람")
        self.assertEqual(out["headline"], "vCenter 에 트리거된 데이터스토어 알람이 없습니다 (vCenter 의 triggeredAlarmState 를 읽음).")
        self.assertIn("vCenter 에 트리거된 알람 2개", ask(self.svc, "호스트와 VM 알람")["headline"])

    def test_a_fault_before_a_vm_is_the_vm_alarm_list(self):
        """#253: "오류 난 VM 있어?" went to the KB and ended "문서에서 해당 내용을 찾지 못했습니다". vCenter marks what is wrong
        with a VM as a triggered alarm on it, so it answers with that table (VM only)."""
        for q in ("오류 난 VM 있어?", "에러 난 VM 있어?", "문제 있는 VM 알려줘", "오류가 난 가상머신 보여줘"):
            self.assertTrue(asks_vcenter_alarms(q), q)
        for q in ("오류 난 VM 원인 알려줘", "VM 오류 해결 방법", "오류 난 호스트 있어?", "오류 난 VM 지난 24시간",
                  "오류 난 VM 의 GPU 상태"):
            self.assertFalse(asks_vcenter_alarms(q), q)
        out = ask(self.svc, "오류 난 VM 있어?")
        self.assertEqual(out["headline"], "vCenter 에 트리거된 VM 알람 1개 — red 0, yellow 1, 미확인 1.")
        self.assertIn("VM 알람", ask(self.svc, "문제 있는 VM 알려줘")["headline"])

    def test_topics_the_list_cannot_filter_go_back(self):
        for q in ("vSAN 알람", "HA 알람", "HA알람 보여줘", "인증서 알람", "certificate alarm", "네트워크 알람",
                  "라이선스 알람"):
            self.assertFalse(asks_vcenter_alarms(q), q)
        for q in ("vCenter 알람 보여줘", "트리거된 알람 목록", "호스트 알람", "VM알람"):
            self.assertTrue(asks_vcenter_alarms(q), q)

    def test_a_cut_table_says_how_many_it_shows(self):
        async def many():
            return [{"alarm": f"Virtual machine CPU usage alarm number {n}", "entity": f"vm-{n:03d}",
                     "entity_type": "VirtualMachine", "status": "yellow" if n % 3 else "red",
                     "time": f"2026-10-20 1{n % 10}:00 KST", "acknowledged": False, "acknowledged_by": "",
                     "description": ""} for n in range(40)]
        self.svc.vim.collect_triggered_alarms = many
        out = ask(self.svc, "vCenter 알람 보여줘")
        shown = len(out["data"]["table"].split("\n")) - 2
        self.assertIn(f"알람 40개 — red 14, yellow 26, 미확인 40. 표에는 그중 {shown}개 (red 먼저, 최근 순).",
                      out["headline"])

    def test_asking_to_consolidate_says_read_only(self):
        for q in ("디스크 통합 해줘", "bvx-testvm00 디스크 통합해줘", "스냅샷 통합 실행해줘"):
            self.assertTrue(ask(self.svc, q)["headline"].startswith("이 서버는 읽기 전용이라 통합을 실행하지 않습니다"), q)
        self.assertFalse(ask(self.svc, "디스크 통합이 필요한 VM 있어?")["headline"].startswith("이 서버는"))


class TestQA3On27(unittest.TestCase):
    """Admin QA 3 on PR #27 (2026-10-21)."""

    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_red_is_a_whole_word(self):
        for q in ("vCenter triggered alarms", "triggered alarm 목록", "triggered alarms in vCenter"):
            out = ask(self.svc, q)
            self.assertIn("트리거된 알람 2개", out["headline"], q)
        for q in ("red 알람 보여줘", "Critical vCenter 알람", "심각 알람 보여줘", "심각 알람 있어?", "심각한 알람"):
            self.assertIn("트리거된 red 알람 1개", ask(self.svc, q)["headline"], q)
        self.assertIn("트리거된 yellow 알람 1개", ask(self.svc, "warning 알람")["headline"])

    def test_a_topic_the_list_cannot_filter_goes_back(self):
        for q in ("GPU 알람", "용량 알람", "온도 알람", "디스크 알람", "vMotion 알람", "스냅샷 알람",
                  "supervisor 알람", "VM 성능 알람", "데이터스토어 용량 알람"):
            self.assertFalse(asks_vcenter_alarms(q), q)
        for q in ("vCenter 알람 발생한 거 보여줘", "현재 vCenter 알람 뭐 있어?", "호스트와 VM 알람",
                  "트리거된 경보 보여줘", "bvx-testvm00 알람"):
            self.assertTrue(asks_vcenter_alarms(q), q)
        self.assertFalse(asks_vcenter_alarms("경보를 심각도별로 집계해줘"))
        self.assertFalse(asks_vcenter_alarms("경보 보여줘"))                 # alone: Operations', as on main

    def test_the_rest_of_a_cut_table_says_how_to_narrow(self):
        async def many():
            return [{"alarm": f"Virtual machine CPU usage alarm number {n}", "entity": f"vm-{n:03d}",
                     "entity_type": "VirtualMachine", "status": "yellow" if n % 3 else "red",
                     "time": f"2026-10-20 1{n % 10}:00 KST", "acknowledged": False, "acknowledged_by": "",
                     "description": ""} for n in range(40)]
        self.svc.vim.collect_triggered_alarms = many
        self.assertIn("표에는 그중", ask(self.svc, "vCenter 알람 보여줘")["headline"])
        out = ask(self.svc, "나머지 보여줘")
        self.assertTrue(out["headline"].startswith("알람 표는 이어 보기가 없습니다"), out)

    def test_an_alarm_answer_ends_the_document_paging(self):
        self.svc.turns.remember_kb("kb-345254", {"kb_id": "kb-345254", "pos": 1, "offset": 10})
        ask(self.svc, "디스크 통합이 필요한 VM 있어?")
        out = ask(self.svc, "나머지 보여줘")
        self.assertNotEqual(out.get("source"), "kb", out)
        self.assertNotIn("이어서", str(out.get("headline", "")))

    def test_every_request_to_consolidate_gets_the_notice(self):
        for q in ("통합 실행해줘", "통합 진행해줘", "bvx-testvm00 consolidate 해줘"):
            self.assertTrue(asks_consolidation(q), q)
            self.assertTrue(ask(self.svc, q)["headline"].startswith("이 서버는 읽기 전용이라"), q)


class TestQA4On27(unittest.TestCase):
    """Admin QA 4 on PR #27 (2026-10-21)."""

    def test_merging_tables_is_not_disk_consolidation(self):
        for q in ("VM 목록이랑 호스트 목록 한 표로 통합해줘", "두 결과 통합해줘"):
            self.assertFalse(asks_consolidation(q), q)
        for q in ("통합 실행해줘", "통합 진행해줘", "bvx-testvm00 통합해줘", "디스크 통합 해줘"):
            self.assertTrue(asks_consolidation(q), q)

    def test_english_words_are_whole(self):
        for q in ("show me vCenter alarms", "show alarms", "show triggered alarms"):
            self.assertTrue(asks_vcenter_alarms(q), q)
        self.assertTrue(asks_consolidation("show consolidation needed VMs"))
        self.assertFalse(asks_vcenter_alarms("how do I fix this alarm"))

    def test_more_sentence_endings(self):
        for q in ("vCenter 알람 있어요?", "vCenter 에 알람 떴어?", "알람 몇 개 떠 있어?", "알람 있음?", "vCenter 알람 요약"):
            self.assertTrue(asks_vcenter_alarms(q), q)
