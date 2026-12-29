"""An alert named in English before "알림" is looked for by that name, and said to be missing when it is (158, 2026-12-28:
"esx08 GPU is not responding 알림 원인" gave the cause of a security guide alert with no word of the GPU one)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_logs import ALERTS, FakeClient, MIN, NOW, run, service  # noqa: E402

from logs_mcp.api_client import LogsError  # noqa: E402
from logs_mcp.service import english_alert_name, wire_len  # noqa: E402

GUIDE = {"alertId": "g", "alertDefinitionName": "ESX Host is Violating VCF 9.0 Security Configuration Guide Guidelines",
         "alertLevel": "CRITICAL", "status": "ACTIVE", "resourceId": "h8", "startTimeUTC": NOW - 27 * 24 * 60 * MIN}
WARN = {"alertId": "w", "alertDefinitionName": "NTP Servers are not reachable", "alertLevel": "WARNING",
        "status": "ACTIVE", "resourceId": "h8", "startTimeUTC": NOW - 10 * MIN}


def ask(text, alerts, cap=2800):
    return run(service(FakeClient(alerts=alerts), cap).incident(text, name="esx08"))


class TestTheAlertNamed(unittest.TestCase):
    Q = "esx08 GPU is not responding 알림 원인"

    def test_an_alert_that_is_not_there_is_said_and_the_rest_is_the_answer_without_it(self):
        out, plain = ask(self.Q, [GUIDE])["reply"], ask("esx08 알림 원인", [GUIDE])["reply"]
        said = "esx08 에 'GPU is not responding' 이름의 알림 0건(no alert by that name)이라 심각도로 고름. "
        self.assertTrue(out.startswith(said + "알림(Alert) ESX Host is Violating"), out[:200])
        self.assertEqual(out[len(said):], plain)

    def test_the_named_one_is_explained_over_a_worse_one(self):
        for text, name in (("esx08 NTP Servers are not reachable 알림 원인", WARN["alertDefinitionName"]),
                           ("esx08 NTP server is not reachable 알람 왜 떴어?", WARN["alertDefinitionName"]),
                           ('esx08의 "Host has lost redundant uplinks" 심각 알림 로그 분석해줘', ALERTS[0]["alertDefinitionName"]),
                           ("esx08 ESX Host is Violating VCF 9.0 Security Configuration Guide Guidelines 알림 원인",
                            GUIDE["alertDefinitionName"])):
            with self.subTest(text):
                self.assertTrue(ask(text, ALERTS + [GUIDE, WARN])["reply"].startswith(f"알림(Alert) {name} ·"))

    def test_one_picked_by_its_name_is_not_said_the_worst_of_all(self):
        away = {**WARN, "alertDefinitionName": "Host is disconnected from vCenter"}
        q = "Host is disconnected from vCenter 알림 원인"
        out = run(service(FakeClient(alerts=ALERTS + [away])).incident(q))["reply"]
        self.assertTrue(out.startswith("알림(Alert) Host is disconnected from vCenter ·"), out[:200])
        out = run(service(FakeClient(alerts=ALERTS)).incident(q))["reply"]
        self.assertTrue(out.startswith("제품 범위 없이 전체 중 가장 심각한 알림"), out[:200])          # not there: the worst, said so

    def test_no_alert_at_all_still_reads_the_logs(self):
        out = ask(self.Q, [])["reply"]
        self.assertIn("'GPU is not responding' 이름의 알림 0건", out)
        self.assertIn("그래서 esx08 로그를 분석함", out)

    def test_a_failed_read_by_name_is_not_said_as_none(self):
        class NameReadFails(FakeClient):
            async def ops(self, method, path, params=None, json=None):
                if path == "/alerts/query" and not json.get("alertCriticality"):
                    raise LogsError("ops", "HTTP 503", 503)
                return await super().ops(method, path, params, json)
        out = run(service(NameReadFails(alerts=[GUIDE])).incident(self.Q, name="esx08"))["reply"]
        self.assertTrue(out.startswith("말한 이름의 알림은 조회 실패라 있는지 모름, 심각도로 고름. 알림(Alert) ESX Host"), out[:200])
        self.assertNotIn("이름의 알림 0건", out)

    def test_the_answer_stays_within_the_cap(self):
        for cap in (1000, 1500):
            for text in (self.Q, "어제 " + self.Q):
                with self.subTest(f"{cap} {text}"):
                    out = ask(text, [GUIDE], cap)
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertIn("이름의 알림 0건", out["reply"])

    def test_the_cap_holds_when_the_period_asked_holds_the_lines(self):
        # "어제" holds the fake's lines only after midnight: the suite passed all day and failed the 00:00 deploy.
        out = ask("지난 3시간 " + self.Q, [GUIDE], 1000)
        self.assertIn("알려진 패턴 2종", out["reply"])
        self.assertLessEqual(wire_len(out), 1000)
        self.assertIn("알림 ESX Host is Violating", out["reply"])
        self.assertIn("알림(Alert) ESX Host", ask("지난 3시간 " + self.Q, [GUIDE], 1500)["reply"])

    def test_what_is_no_alert_name(self):
        for text in ("esx08 알림 원인", "esx08 GPU 알림 원인", "esx08 vSAN cluster 알림 원인", "NSX Manager 알림 원인",
                     "VCF Operations critical 알림 원인", "esx08 link down 알림 원인", "esx08 GPU is not responding 원인",
                     "esx08 GPU is not responding 알림 말고 다른 알림 원인", "esx08 GPU is not responding 알림 빼고 원인",
                     "esx08 GPU is not responding 알림 제외한 원인", "esx08 GPU is not responding 알림 없어?",
                     "esx08 GPU is not responding 알림이 아닌 것의 원인", "esx08 GPU is not responding 알림 끄는 방법",
                     "show why the GPU is not responding alert on esx08"):
            with self.subTest(text):
                self.assertEqual(english_alert_name(text), "")


if __name__ == "__main__":
    unittest.main()
