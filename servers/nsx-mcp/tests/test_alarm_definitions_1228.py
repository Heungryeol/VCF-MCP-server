"""158, 12-28: "NSX 알람 정의 보여줘" listed the three alarms that were open. The definitions are GET /api/v1/events.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_alarm_definitions_1228
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp.routes import alarm_definition_row, alarm_definitions_asked, match_route   # noqa: E402
from nsx_mcp.shape import wire_len                        # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402

# Shaped by the 9.1.1 spec (definitions.MonitoringEvent).
EVENTS = [{"id": f"feature_{i}.event_{i}", "feature_name": f"feature_{i}", "feature_display_name": f"Feature {i}",
           "event_type": f"event_{i}", "event_type_display_name": f"Event Number {i}", "severity": "LOW",
           "node_types": ["nsx_edge"], "is_disabled": False} for i in range(40)] + [
    {"id": "manager_health.manager_cpu_usage_very_high", "feature_name": "manager_health", "feature_display_name": "Manager Health",
     "event_type": "manager_cpu_usage_very_high", "event_type_display_name": "Manager CPU Usage Very High", "severity": "CRITICAL",
     "node_types": ["nsx_manager", "nsx_global_manager"], "threshold": 95, "threshold_unit_type": "PERCENT", "is_disabled": False},
    {"id": "certificates.certificate_expired", "feature_name": "certificates", "feature_display_name": "Certificates",
     "event_type": "certificate_expired", "event_type_display_name": "Certificate Expired", "severity": "CRITICAL",
     "node_types": ["nsx_manager"], "is_disabled": True},
    {"id": "ipam.high", "feature_display_name": "IPAM", "event_type_display_name": "IP Pool Usage Very High", "severity": "MEDIUM",
     "is_disabled": False, "suppress_alarm": True}]


def talk(*questions, answer=(200, {"results": EVENTS}), **kw):
    real = demo_dryrun.FakeNsx.send

    async def send(this, prepared):
        if prepared.url.split("?")[0].endswith("/api/v1/events"):
            return (*answer, {})
        return await real(this, prepared)
    with mock.patch.object(demo_dryrun.FakeNsx, "send", send):
        svc = demo_dryrun.build(1500)
        return [slim_result(asyncio.run(svc.query(request=q, limit=15, **kw))) for q in questions]


class TestAlarmDefinitions(unittest.TestCase):

    def test_the_bare_list_of_definitions(self):
        for q in ("NSX 알람 정의 보여줘", "NSX 알람 정의", "NSX 경보 정의 목록 보여줘", "NSX 이벤트정의 보여 주세요", "알람 정의 알려줘",
                  "NSX alarm definitions", "NSX 매니저의 알람 정의 목록 조회", "NSX 알람 정의 몇 개야?", "전체 알림 정의 보여줘",
                  "show NSX alarm definitions", "list the NSX alarm definitions", "NSX 알람 정의 리스트 뽑아줘"):
            self.assertTrue(alarm_definitions_asked(q), q)
            self.assertEqual(match_route(q).key, "alarm_definitions", q)

    def test_every_other_sentence_stays_where_it_was(self):
        for q in ("NSX 알람 정의가 뭐야", "NSX 알람 정의 변경 방법", "NSX CRITICAL 알람 정의 보여줘", "NSX 알람 정의 말고 열린 알람 보여줘",
                  "NSX 알람 정의 없이 알람 보여줘", "NSX 알람 정의별 발생 건수", "esx10 알람 정의 보여줘", "NSX 알람 보여줘", "전체 알람 보여줘",
                  "NSX 이벤트 보여줘", "NSX 이슈 현황", "NSX 알람 임계값 정의", "NSX 어제 알람 정의 보여줘", "NSX 알람 정의 수정해줘"):
            self.assertFalse(alarm_definitions_asked(q), q)
            self.assertEqual(match_route(q).key, "alarms", q)
        self.assertEqual(match_route("서비스 정의 목록").key, "services")

    def test_the_answer(self):
        first, rest = talk("NSX 알람 정의 보여줘", "나머지 보여줘")
        self.assertIn(f"전체 {len(EVENTS)}개 중", first["headline"])
        self.assertIn("| CRITICAL | Manager CPU Usage Very High | 95% | 예 |", first["data"]["table"])
        self.assertIn("| CRITICAL | Certificate Expired |  | 아니오 |", first["data"]["table"])
        self.assertIn("| MEDIUM | IP Pool Usage Very High |  | 예(알람 억제) |", first["data"]["table"])
        self.assertIn("알람 정의 이어서", rest["headline"])
        self.assertLessEqual(wire_len(first), 1500)

    def test_the_threshold_and_the_switch_as_nsx_gives_them(self):
        for record, said in (({"threshold": 0, "threshold_unit_type": "PERCENT"}, "0%"), ({"threshold": 5, "threshold_unit_type": "HOURS"}, "5 HOURS"),
                             ({"threshold": 5}, "5"), ({}, ""),
                             ({"threshold": 1, "threshold_floating_point": 66.6, "is_threshold_floating_point": True}, "66.6")):
            self.assertEqual(alarm_definition_row(record)["threshold"], said)
        self.assertEqual(alarm_definition_row({})["enabled"], "")          # not told is not "yes"

    def test_a_read_that_failed_is_not_no_definition(self):
        out, = talk("NSX 알람 정의 보여줘", answer=(403, {"error_message": "Forbidden"}))
        self.assertEqual(out["error"], "nsx_request_failed")
        self.assertNotIn("없습니다", str(out))

    def test_a_name_picks_the_definition(self):
        out, = talk("NSX 알람 정의 보여줘", name="CPU")
        self.assertIn("Manager CPU Usage Very High", out["data"]["table"])
        self.assertNotIn("Certificate", out["data"]["table"])


if __name__ == "__main__":
    unittest.main()
