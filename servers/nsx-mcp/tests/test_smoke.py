"""What has to hold before any NSX-specific feature is worth adding.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_smoke

These run against a synthetic spec shaped like the real policy API, so they
need no NSX manager. Check they are green BEFORE adding anything: building on
a red suite means never knowing which change broke what.
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from nsx_mcp.config import Config                     # noqa: E402
from nsx_mcp.invoker import Policy, PolicyError       # noqa: E402
from nsx_mcp.server import INSTRUCTIONS               # noqa: E402
from nsx_mcp.spec_index import ApiIndex               # noqa: E402
from nsx_mcp.tools import ToolService, wire_len, name_of   # noqa: E402
from nsx_mcp.topics import unsupported_topic          # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC_FILE = os.path.join(HERE, "..", "specs", "mini-nsx.yaml")


class FakeClient:
    """Stands in for the manager. Records what it was asked for."""

    def __init__(self, rows):
        self.rows = rows
        self.sent = []

    async def send(self, prepared):
        self.sent.append(prepared)
        return 200, self.rows, {}

    async def health(self):
        return {"reachable": True}


def service(rows, **overrides):
    index = ApiIndex()
    index.load_path(SPEC_FILE)
    settings = dict(nsx_host="nsx01", nsx_user="u", nsx_password="p",
                    max_response_chars=2_800)
    settings.update(overrides)
    return ToolService(Config(**settings), index, FakeClient(rows))


SEGMENTS = [
    {"id": "web-01", "display_name": "web-01", "path": "/infra/segments/web-01",
     "connectivity_path": "/infra/tier-1s/t1-prod", "admin_state": "UP"},
    {"id": "db-01", "display_name": "db-01", "path": "/infra/segments/db-01",
     "connectivity_path": "/infra/tier-1s/t1-prod", "admin_state": "UP"},
]


class TestTheSkeletonRuns(unittest.TestCase):
    def test_the_spec_becomes_a_searchable_index(self):
        out = service([]).search_api("list segments")
        self.assertTrue(out["results"])

    def test_a_plain_question_reaches_the_collection(self):
        svc = service(SEGMENTS)
        out = asyncio.run(svc.query(request="list segments"))
        self.assertTrue(out["ok"], out)
        # The pinned path answers segments now (routes.py); the generic
        # search is the fallback for everything it does not know.
        self.assertEqual(out["used"]["query"], "segments")
        self.assertIn("web-01", out["data"]["table"])

    def test_a_korean_question_reaches_the_same_collection(self):
        svc = service(SEGMENTS)
        out = asyncio.run(svc.query(request="세그먼트 목록 보여줘"))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["used"]["query"], "segments")

    def test_the_old_name_for_segments_still_finds_them(self):
        # Customers and older runbooks still say "logical switch".
        svc = service(SEGMENTS)
        out = asyncio.run(svc.query(request="논리 스위치 목록"))
        self.assertEqual(out["used"]["query"], "segments")

    def test_every_response_fits_the_platform_cap(self):
        rows = [{"id": f"seg-{i}", "display_name": f"segment-{i}",
                 "path": f"/infra/segments/seg-{i}", "note": "x" * 200}
                for i in range(200)]
        svc = service(rows)
        out = asyncio.run(svc.query(request="list segments"))
        self.assertLessEqual(wire_len(out), 2_800)

    def test_a_cut_off_call_is_told_not_to_repeat_itself(self):
        svc = service([])
        out = asyncio.run(svc.query(request="list segments", query='{"page_size":'))
        self.assertEqual(out["error"], "invalid_arguments")
        self.assertIn("cut off", out["detail"])


class TestTheTopicGate(unittest.TestCase):
    """NSX does not own the VM, the metric, or the pod. Say so, do not guess."""

    def test_an_inventory_question_is_sent_to_vcenter(self):
        svc = service([])
        out = asyncio.run(svc.query(request="VM 목록 보여줘"))
        self.assertEqual(out["error"], "not_available_yet")
        self.assertIn("vCenter", out["owner"])
        self.assertEqual(svc.client.sent, [])

    def test_a_metric_question_is_sent_to_operations(self):
        self.assertEqual(unsupported_topic("CPU 사용률 추이").key, "performance")

    def test_network_questions_are_not_blocked(self):
        for question in ["세그먼트 목록", "T1 게이트웨이 상태",
                         "분산방화벽 정책 보여줘", "전송 노드 목록"]:
            self.assertIsNone(unsupported_topic(question), question)


class TestNameResolution(unittest.TestCase):
    """A name is not an id, and NSX writes the name in display_name."""

    def test_display_name_is_read_as_the_name(self):
        self.assertEqual(name_of(SEGMENTS[0]), "web-01")
        self.assertEqual(name_of({"name": "legacy"}), "legacy")
        self.assertEqual(name_of({"id": "x"}), "")

    def test_a_name_becomes_an_id_within_one_call(self):
        # The policy API has no name filter, so this only works if the server
        # lists the collection and matches display_name itself.
        svc = service(SEGMENTS)
        out = asyncio.run(svc.query(request="segments", name="web-01"))
        self.assertTrue(out["ok"], out)
        # One list read, matched on display_name by the server: no detail
        # call is needed because the list row carries everything shown.
        self.assertEqual(len(svc.client.sent), 1)
        self.assertEqual(out["resolved_name"], "web-01")
        self.assertIn("| web-01 | t1-prod |", out["data"]["table"])
        self.assertNotIn("db-01", out["data"]["table"])

    def test_a_name_that_is_nowhere_says_so_instead_of_guessing(self):
        svc = service(SEGMENTS)
        out = asyncio.run(svc.query(request="segments", name="ghost"))
        self.assertEqual(out["data"], [])
        self.assertIn("'ghost' 이름의 세그먼트", out["headline"])


class TestSafety(unittest.TestCase):
    def test_the_session_endpoint_can_never_be_called(self):
        index = ApiIndex()
        index.add_spec({"openapi": "3.0.0", "paths": {
            "/api/session/create": {"post": {"operationId": "login",
                                             "responses": {"200": {"description": "ok"}}}}}},
            "nsx")
        op = index.operations["post_session_create"]
        with self.assertRaises(PolicyError):
            Policy(read_only=False, require_confirm=False).check(op, confirmed=True)

    def test_certificates_are_blocked_even_with_writes_enabled(self):
        index = ApiIndex()
        index.add_spec({"openapi": "3.0.0", "paths": {
            "/api/v1/trust-management/certificates": {
                "get": {"operationId": "certs",
                        "responses": {"200": {"description": "ok"}}}}}}, "nsx")
        op = index.operations["get_trust_management_certificates"]
        with self.assertRaises(PolicyError):
            Policy(read_only=False, require_confirm=False).check(op, confirmed=True)

    def test_a_write_is_refused_while_read_only(self):
        index = ApiIndex()
        index.load_path(SPEC_FILE)
        op = index.operations["patch_infra_segments_segment_id"]
        with self.assertRaises(PolicyError):
            Policy(read_only=True).check(op, confirmed=True)

    def test_a_write_needs_a_person_to_confirm_it(self):
        index = ApiIndex()
        index.load_path(SPEC_FILE)
        op = index.operations["delete_infra_segments_segment_id"]
        with self.assertRaises(PolicyError):
            Policy(read_only=False, require_confirm=True).check(op, confirmed=False)
        Policy(read_only=False, require_confirm=True).check(op, confirmed=True)


class TestConfig(unittest.TestCase):
    def test_only_the_two_auth_modes_are_accepted(self):
        base = dict(nsx_host="nsx01", nsx_user="u", nsx_password="p")
        self.assertEqual(Config(**base, auth_mode="basic").validate(), [])
        self.assertEqual(Config(**base, auth_mode="session").validate(), [])
        self.assertTrue(Config(**base, auth_mode="cookie").validate())

    def test_a_host_with_a_scheme_is_not_silently_accepted(self):
        self.assertTrue(Config(nsx_host="https://nsx01/policy", nsx_user="u",
                               nsx_password="p").validate())


class TestTheAgentInstructions(unittest.TestCase):
    """The three NSX facts a model gets wrong without being told."""

    def test_it_says_the_path_is_the_id(self):
        self.assertIn("PATH IS THE ID", INSTRUCTIONS)

    def test_it_says_accepted_is_not_applied(self):
        self.assertIn("ACCEPTED IS NOT APPLIED", INSTRUCTIONS)

    def test_it_says_firewall_rules_are_ordered(self):
        self.assertIn("ordered", INSTRUCTIONS)



class PathClient(FakeClient):
    """Answers per path, like the manager does."""

    def __init__(self, by_path):
        super().__init__([])
        self.by_path = by_path

    async def send(self, prepared):
        self.sent.append(prepared)
        for suffix, rows in self.by_path.items():
            if prepared.url.split("?")[0].endswith(suffix):
                return 200, {"results": rows, "result_count": len(rows)}, {}
        return 200, {"results": [], "result_count": 0}, {}


class TestLabQA20261015(unittest.TestCase):
    """PAIS lab test, 2026-10-15: bugs the operator found, fixed on request."""

    def svc(self, by_path):
        index = ApiIndex()
        index.load_path(SPEC_FILE)
        return ToolService(Config(nsx_host="nsx01", nsx_user="u", nsx_password="p",
                                  max_response_chars=2_800), index, PathClient(by_path))

    def test_gateways_and_segments_come_back_in_one_table(self):
        by_path = {
            "/infra/tier-0s": [{"id": "ks-vcf9-external-gw", "display_name": "ks-vcf9-external-gw",
                                "ha_mode": "ACTIVE_STANDBY"}],
            "/infra/tier-1s": [{"id": "t1-avi-mgmt", "display_name": "t1-avi-mgmt",
                                "tier0_path": "/infra/tier-0s/ks-vcf9-external-gw", "ha_mode": "ACTIVE_STANDBY"}],
            "/infra/segments": [{"id": "seg-avi-mgmt", "display_name": "seg-avi-mgmt",
                                 "connectivity_path": "/infra/tier-1s/t1-avi-mgmt",
                                 "subnets": [{"network": "192.168.180.0/24"}]}],
        }
        out = asyncio.run(self.svc(by_path).query(request="T0, T1 게이트웨이 정보와 세그먼트 보여줘"))
        self.assertEqual(out["used"]["query"], "gateways_segments", out)
        self.assertIn("게이트웨이 2개(Tier-0 1, Tier-1 1)와 세그먼트 1개", out.get("headline", ""))
        table = out["data"]["table"]
        for name in ("ks-vcf9-external-gw", "t1-avi-mgmt", "seg-avi-mgmt", "192.168.180.0/24"):
            self.assertIn(name, table)
        self.assertLessEqual(wire_len(out), 2800)

    def test_a_condition_that_matches_nothing_says_how_many_there_are(self):
        alarms = [{"id": "a1", "severity": "MEDIUM", "status": "OPEN", "event_type": "ip_pool_usage_very_high",
                   "feature_name": "ipam", "summary": "IP pool usage is very high"}]
        out = asyncio.run(self.svc({"/alarms": alarms}).query(request="critical NSX 알람 보여줘"))
        self.assertIn("조건에 맞는 알람 0개 (열린 알람 전체 1개)", out.get("headline", ""), out)
        worst = asyncio.run(self.svc({"/alarms": alarms}).query(request="가장 심각한 NSX 알람 원인이 뭐야?"))
        self.assertIn("ip_pool_usage_very_high", str(worst.get("data")), worst)
        self.assertIn("IP pool usage is very high", str(worst.get("data")), worst)   # cause column

    ALARMS = [{"id": f"a{i}", "severity": sev, "status": "OPEN", "event_type": f"ev_{sev.lower()}"}
              for i, sev in enumerate(("CRITICAL", "HIGH", "MEDIUM", "LOW"))]

    def _severities(self, request):
        out = asyncio.run(self.svc({"/alarms": self.ALARMS}).query(request=request))
        return [sev for sev in ("CRITICAL", "HIGH", "MEDIUM", "LOW") if sev in str(out.get("data"))]

    def test_the_word_severity_is_not_a_severe_filter(self):
        every = ["CRITICAL", "HIGH", "MEDIUM", "LOW"]
        for q in ("심각도별 알람 보여줘", "알람을 심각도 순으로 정렬해줘", "알람 심각도 분포"):
            with self.subTest(q=q):
                self.assertEqual(self._severities(q), every)
        for q in ("심각도 낮은 알람", "심각도가 낮은 알람만"):
            with self.subTest(q=q):
                self.assertEqual(self._severities(q), ["LOW"])
        self.assertEqual(self._severities("심각하지 않은 알람"), ["MEDIUM", "LOW"])
        self.assertEqual(self._severities("심각한 알람 있어?"), ["CRITICAL", "HIGH"])
        # Second QA pass: "높은", orders and negations.
        for q, want in (("심각도 높은 알람", ["CRITICAL", "HIGH"]),
                        ("심각도 낮은 순으로 알람 보여줘", every),
                        ("not critical alarms", ["HIGH", "MEDIUM", "LOW"]),
                        ("critical 아닌 알람", ["HIGH", "MEDIUM", "LOW"]),
                        ("치명적이지 않은 알람", ["HIGH", "MEDIUM", "LOW"]),
                        ("덜 심각한 알람", ["MEDIUM", "LOW"]),
                        ("low 아닌 알람", ["CRITICAL", "HIGH", "MEDIUM"])):
            with self.subTest(q=q):
                self.assertEqual(self._severities(q), want)

    def test_a_named_severity_survives_time_and_order_words(self):
        # Third QA pass: an order word dropped the named severity; "높은"
        # alone is not a severity; negations after "알람" and over a list.
        for q, want in (("어제부터 생긴 critical 알람", ["CRITICAL"]),
                        ("오늘 아침부터 high 알람 있어?", ["HIGH"]),
                        ("critical 알람을 시간 순서로", ["CRITICAL"]),
                        ("high 알람 정렬해줘", ["HIGH"]),
                        ("sort critical alarms by time", ["CRITICAL"]),
                        ("메모리 사용량 높은 알람", ["CRITICAL", "HIGH", "MEDIUM", "LOW"]),
                        ("critical 알람 빼고", ["HIGH", "MEDIUM", "LOW"]),
                        ("critical 이나 high 가 아닌 알람", ["MEDIUM", "LOW"]),
                        ("심각한 거 말고 알람", ["MEDIUM", "LOW"]),
                        ("high 이상 알람", ["CRITICAL", "HIGH"]),
                        ("critical 말고 high 알람", ["HIGH"]),
                        ("follow up alarms", ["CRITICAL", "HIGH", "MEDIUM", "LOW"])):
            with self.subTest(q=q):
                self.assertEqual(self._severities(q), want)

    def test_severity_words_inside_names_and_bounds(self):
        # Fourth QA pass.
        every = ["CRITICAL", "HIGH", "MEDIUM", "LOW"]
        from nsx_mcp.routes import refine_alarms
        for q in ("edge-high-01 알람 보여줘", "critical-app 알람", "high_availability 알람"):
            with self.subTest(q=q):        # a name, not a severity filter
                self.assertEqual([r["severity"] for r in refine_alarms(self.ALARMS, q)], every)
        for q, want in (("critical 알람 아니면 high 알람", ["CRITICAL", "HIGH"]),
                        ("medium 이하 알람", ["MEDIUM", "LOW"]),
                        ("critical 미만 알람", ["HIGH", "MEDIUM", "LOW"]),
                        ("low 보다 높은 알람", ["CRITICAL", "HIGH", "MEDIUM"]),
                        ("medium 초과 알람", ["CRITICAL", "HIGH"]),
                        ("alarms except critical", ["HIGH", "MEDIUM", "LOW"]),
                        ("alarms other than critical", ["HIGH", "MEDIUM", "LOW"]),
                        ("not severe alarms", ["MEDIUM", "LOW"]),
                        ("non-critical 알람", ["HIGH", "MEDIUM", "LOW"])):
            with self.subTest(q=q):
                self.assertEqual(self._severities(q), want)

    def test_fifth_pass_severity_spellings(self):
        for q, want in (("high-severity alarms", ["HIGH"]), ("critical-level 알람", ["CRITICAL"]),
                        ("medium 이상인 알람", ["CRITICAL", "HIGH", "MEDIUM"]),
                        ("critical 알람만 빼고 다 보여줘", ["HIGH", "MEDIUM", "LOW"]),
                        ("critical 알람은 아니고", ["HIGH", "MEDIUM", "LOW"]),
                        ("critical 외 알람", ["HIGH", "MEDIUM", "LOW"]),
                        ("high 를 뺀 알람", ["CRITICAL", "MEDIUM", "LOW"]),
                        ("all alarms but critical", ["HIGH", "MEDIUM", "LOW"])):
            with self.subTest(q=q):
                self.assertEqual(self._severities(q), want)
        out = asyncio.run(self.svc({"/alarms": self.ALARMS}).query(request="critical 알람", name="critical"))
        self.assertIn("ev_critical", out["data"]["table"])        # name="critical" is a severity

    def test_alarms_are_found_by_fqdn_part_and_by_event_id(self):
        alarms = [{"id": "a1", "severity": "HIGH", "status": "OPEN", "event_type": "certificate_expiration_approaching",
                   "event_type_display_name": "Certificate Expiration Approaching",
                   "node_display_name": "esx-01.rainbow.lab"},
                  {"id": "a2", "severity": "HIGH", "status": "OPEN", "event_type": "x",
                   "event_type_display_name": "X", "node_display_name": "esx-010.rainbow.lab"}]
        out = asyncio.run(self.svc({"/alarms": alarms}).query(request="esx-01 알람", name="esx-01"))
        self.assertIn("esx-01.rainbow.lab", out["data"]["table"])
        self.assertNotIn("esx-010", out["data"]["table"])
        out = asyncio.run(self.svc({"/alarms": alarms}).query(
            request="certificate_expiration_approaching 알람 원인", name="certificate_expiration_approaching"))
        self.assertIn("Certificate Expiration Approaching", out["data"]["table"])

    def test_a_cause_question_pages_rows_with_their_causes(self):
        long = "The CPU usage on Edge node is above the very high threshold value of 95%. " * 3
        alarms = [{"id": f"a{i}", "severity": "CRITICAL", "status": "OPEN", "event_type": f"ev{i}",
                   "summary": long, "node_display_name": "ks-edge-01"} for i in range(26)]
        out = asyncio.run(self.svc({"/alarms": alarms}).query(request="critical 알람 원인 알려줘"))
        self.assertIn("summary", out["data"]["columns"])
        self.assertIn("나머지 보여줘", out["next"])
        self.assertNotIn("물어보기", out["headline"])
        self.assertLessEqual(wire_len(out), 2800)

    def test_sixth_pass_but_and_additions(self):
        for q, want in (("not critical but high", ["HIGH"]),
                        ("alarms but critical only", ["CRITICAL"]),
                        ("all but low", ["CRITICAL", "HIGH", "MEDIUM"]),
                        ("high 외에 critical 도 알람", ["CRITICAL", "HIGH"]),
                        ("high 알람 이상해", ["HIGH"])):
            with self.subTest(q=q):
                self.assertEqual(self._severities(q + ("" if "알람" in q else " alarms")), want)

    def test_seventh_pass_bounds_with_particles_and_ranges(self):
        from nsx_mcp.routes import refine_alarms
        for q, want in (("medium 이상만 알람", ["CRITICAL", "HIGH", "MEDIUM"]),
                        ("medium 이상부터 알람", ["CRITICAL", "HIGH", "MEDIUM"]),
                        ("high 이하로 알람", ["HIGH", "MEDIUM", "LOW"]),
                        ("medium 이상이고 high 이하 알람", ["HIGH", "MEDIUM"]),
                        ("critical 외의 high 알람", ["HIGH"]),
                        ("low 외에 medium 알람만", ["MEDIUM"]),
                        ("anything but low alarms", ["CRITICAL", "HIGH", "MEDIUM"])):
            with self.subTest(q=q):
                self.assertEqual(self._severities(q), want)
        self.assertEqual(refine_alarms(self.ALARMS, "critical 초과 알람"), [])

    def test_eighth_pass_a_bound_belongs_to_its_own_severity(self):
        for q, want in (("critical 하고 medium 이하 알람", ["CRITICAL", "MEDIUM", "LOW"]),
                        ("critical 이나 medium 이하 알람", ["CRITICAL", "MEDIUM", "LOW"]),
                        ("critical 또는 medium 이상 알람 보여줘", ["CRITICAL", "HIGH", "MEDIUM"]),
                        ("high 하고 low 이상 알람", ["CRITICAL", "HIGH", "MEDIUM", "LOW"]),
                        ("high 등급 이상 알람", ["CRITICAL", "HIGH"]),
                        ("high 알람 이상없음", ["HIGH"]),
                        ("high 알람 이상이 있어", ["HIGH"]),
                        ("high 외에 critical 알람도", ["CRITICAL", "HIGH"])):
            with self.subTest(q=q):
                self.assertEqual(self._severities(q), want)

    def test_ninth_pass_comparison_particles_and_english(self):
        for q, want in (("high 이상은 몇 개야? 알람", ["CRITICAL", "HIGH"]),
                        ("medium 이상을 보여줘 알람", ["CRITICAL", "HIGH", "MEDIUM"]),
                        ("high 이상 있어? 알람", ["CRITICAL", "HIGH"]),
                        ("medium 심각도 이상 알람", ["CRITICAL", "HIGH", "MEDIUM"]),
                        ("medium severity or higher alarms", ["CRITICAL", "HIGH", "MEDIUM"]),
                        ("alarms at least high", ["CRITICAL", "HIGH"]),
                        ("medium 이하는 빼고 알람", ["CRITICAL", "HIGH"]),
                        ("high 알람 이상 없어?", ["HIGH"])):
            with self.subTest(q=q):
                self.assertEqual(self._severities(q), want)

    def test_the_next_page_of_a_cause_answer_keeps_the_causes(self):
        long = "The CPU usage on Edge node is above the very high threshold value of 95%. " * 3
        alarms = [{"id": f"a{i}", "severity": "CRITICAL", "status": "OPEN", "event_type": f"ev{i}",
                   "summary": long, "node_display_name": "ks-edge-01"} for i in range(25)]
        svc = self.svc({"/alarms": alarms})
        asyncio.run(svc.query(request="critical 알람 원인 알려줘"))
        rest = asyncio.run(svc.query(request="나머지 보여줘"))
        self.assertIn("summary", rest["data"]["columns"])
        self.assertLessEqual(wire_len(rest), 2800)

    def test_a_summary_request_is_the_whole_list(self):
        alarms = [dict(a, id=f"x{i}") for i, a in enumerate(self.ALARMS * 5)]
        out = asyncio.run(self.svc({"/alarms": alarms}).query(request="NSX 알람 요약해줘"))
        self.assertNotIn("summary", out["data"]["columns"])

    def test_alarm_names_match_exactly_first_and_exist_under_a_condition(self):
        alarms = [{"id": "a1", "severity": "HIGH", "status": "OPEN", "event_type": "e1",
                   "node_display_name": "edge1"},
                  {"id": "a2", "severity": "HIGH", "status": "OPEN", "event_type": "e2",
                   "node_display_name": "edge10"},
                  {"id": "a3", "severity": "MEDIUM", "status": "OPEN", "event_type": "e3",
                   "node_display_name": "nsx-mgr-01"}]
        out = asyncio.run(self.svc({"/alarms": alarms}).query(request="edge1 알람", name="edge1"))
        self.assertIn("edge1", out["data"]["table"])
        self.assertNotIn("edge10", out["data"]["table"])
        out = asyncio.run(self.svc({"/alarms": alarms}).query(request="nsx-mgr-01 critical 알람",
                                                              name="nsx-mgr-01"))
        self.assertIn("있지만 질문의 조건에 맞지 않습니다", out["headline"])

    def test_an_alarm_name_is_its_node_or_event(self):
        alarms = [dict(a, node_display_name=f"edge-0{i}") for i, a in enumerate(self.ALARMS)]
        out = asyncio.run(self.svc({"/alarms": alarms}).query(request="edge-02 알람 원인", name="edge-02"))
        self.assertIn("ev_medium", out["data"]["table"])
        self.assertNotIn("ev_critical", out["data"]["table"])

    UUID_GW = {
        "/infra/tier-0s": [{"id": "0f5e-uuid-t0", "display_name": "ks-vcf9-external-gw"}],
        "/infra/tier-1s": [{"id": "8a1c-uuid", "display_name": "T1-Prod",
                            "tier0_path": "/infra/tier-0s/0f5e-uuid-t0"},
                           {"id": "t1-web", "display_name": "t1-web",
                            "tier0_path": "/infra/tier-0s/0f5e-uuid-t0"}],
        "/infra/segments": [
            {"id": "seg-prod", "display_name": "seg-prod", "connectivity_path": "/infra/tier-1s/8a1c-uuid"},
            {"id": "web", "display_name": "web", "connectivity_path": "/infra/tier-1s/t1-web"},
            {"id": "seg-db", "display_name": "seg-db", "connectivity_path": "/infra/tier-1s/t1-web"}],
    }

    def test_segments_on_a_gateway_match_its_display_name(self):
        out = asyncio.run(self.svc(self.UUID_GW).query(request="T1-Prod 에 연결된 세그먼트", name="T1-Prod"))
        self.assertIn("seg-prod", out["data"]["table"])
        self.assertNotIn("seg-db", out["data"]["table"])
        self.assertIn("T1-Prod", out["data"]["table"])
        self.assertNotIn("8a1c-uuid", out["data"]["table"])
        out = asyncio.run(self.svc(self.UUID_GW).query(request="어떤 세그먼트가 t1-web 에 연결돼 있어?",
                                                       name="t1-web"))
        for seg in ("web", "seg-db"):
            self.assertIn(f"| {seg} |", out["data"]["table"])

    def test_a_named_tier0_brings_everything_below_it(self):
        out = asyncio.run(self.svc(self.UUID_GW).query(request="ks-vcf9-external-gw 게이트웨이와 세그먼트",
                                                       name="ks-vcf9-external-gw"))
        self.assertIn("게이트웨이 3개(Tier-0 1, Tier-1 2)와 세그먼트 3개", out["headline"])
        self.assertIn("T1-Prod", out["data"]["table"])           # not the UUID

    def test_lowest_first_puts_low_on_top(self):
        out = asyncio.run(self.svc({"/alarms": self.ALARMS}).query(request="심각도 낮은 순으로 알람 보여줘"))
        body = [line for line in out["data"]["table"].splitlines()[2:]]
        self.assertTrue(body[0].startswith("| LOW"), body)

    def test_many_alarms_keep_a_shortened_cause(self):
        long = "The CPU usage on Edge node is above the very high threshold value of 95%. " * 2
        alarms = [{"id": f"a{i}", "severity": "HIGH", "status": "OPEN", "event_type": f"ev{i}",
                   "summary": long, "node_display_name": "ks-edge-01"} for i in range(20)]
        out = asyncio.run(self.svc({"/alarms": alarms}).query(request="가장 심각한 알람 원인이 뭐야?"))
        self.assertIn("summary", out["data"]["columns"])
        self.assertIn("The CPU usage", out["data"]["table"])
        self.assertLessEqual(wire_len(out), 2800)

    def test_which_gateway_is_about_the_segment_itself(self):
        segs = {"/infra/segments": [
            {"id": "web", "display_name": "web", "connectivity_path": "/infra/tier-1s/t1-web"},
            {"id": "seg-db", "display_name": "seg-db", "connectivity_path": "/infra/tier-1s/t1-web"}]}
        for q in ("web 세그먼트는 어느 게이트웨이에 연결돼 있어?", "web 에 붙은 세그먼트"):
            with self.subTest(q=q):
                out = asyncio.run(self.svc(segs).query(request=q, name="web"))
                self.assertNotIn("seg-db", out["data"]["table"])

    def test_a_named_gateway_with_segments_brings_its_segments(self):
        out = asyncio.run(self.svc(self.GS).query(request="t1-tenant-01 게이트웨이와 세그먼트",
                                                  name="t1-tenant-01"))
        self.assertIn("게이트웨이 1개(Tier-0 0, Tier-1 1)와 세그먼트 15개", out["headline"])

    def test_zero_open_alarms_does_not_ask_to_drop_a_condition_never_given(self):
        resolved = [{"id": "r1", "severity": "CRITICAL", "status": "RESOLVED", "event_type": "x"},
                    {"id": "r2", "severity": "LOW", "status": "RESOLVED", "event_type": "y"}]
        out = asyncio.run(self.svc({"/alarms": resolved}).query(request="NSX 알람 보여줘"))
        self.assertIn("열린 NSX 알람 0개 (해결된 것 포함 전체 2개)", out["headline"])
        self.assertNotIn("조건을 빼고", out["headline"])
        out = asyncio.run(self.svc({"/alarms": resolved}).query(request="critical 알람"))
        self.assertIn("해결된 것 포함 전체 2개", out["headline"])
        self.assertIn("해결된 알람 포함 전체 알람", out["headline"])

    def test_node_counts_use_the_node_counter(self):
        nodes = [{"id": "h1", "display_name": "esx08", "node_deployment_info": {"resource_type": "HostNode"}}]
        out = asyncio.run(self.svc({"/transport-nodes": nodes}).query(request="엣지 노드 목록"))
        self.assertIn("트랜스포트 노드 0대 (조건 없이 전체 1대)", out["headline"])

    def test_a_name_that_exists_but_fails_the_condition_is_not_denied(self):
        segs = [{"id": "web", "display_name": "web", "type": "ROUTED"}]
        out = asyncio.run(self.svc({"/infra/segments": segs}).query(request="VLAN 세그먼트", name="web"))
        self.assertNotIn("이름의 세그먼트(은)는 없습니다", out["headline"])
        self.assertIn("있지만 질문의 조건에 맞지 않습니다", out["headline"])

    GS = {
        "/infra/tier-0s": [{"id": "t0-a", "display_name": "t0-a"}],
        # The segment's `gateway` is the last part of connectivity_path, the
        # gateway id; in the lab the ids are the display names.
        "/infra/tier-1s": [{"id": f"t1-tenant-0{i}", "display_name": f"t1-tenant-0{i}",
                            "tier0_path": "/infra/tier-0s/t0-a"} for i in (1, 2)],
        "/infra/segments": [{"id": f"seg-{i:02d}", "display_name": f"seg-{i:02d}",
                             "connectivity_path": f"/infra/tier-1s/t1-tenant-0{1 + i % 2}"}
                            for i in range(30)],
    }

    def test_the_combined_headline_counts_the_rows_answered(self):
        out = asyncio.run(self.svc(self.GS).query(request="게이트웨이랑 세그먼트", name="seg-07"))
        self.assertIn("게이트웨이 0개(Tier-0 0, Tier-1 0)와 세그먼트 1개", out["headline"])
        out = asyncio.run(self.svc(self.GS).query(request="게이트웨이랑 세그먼트"))
        self.assertIn("게이트웨이 3개(Tier-0 1, Tier-1 2)와 세그먼트 30개", out["headline"])
        self.assertIn("33개 중 20개 표시", out["headline"])

    def test_segments_on_a_gateway_are_filtered_by_that_gateway(self):
        out = asyncio.run(self.svc(self.GS).query(request="t1-tenant-01 게이트웨이에 연결된 세그먼트"))
        self.assertEqual(out["used"]["query"], "segments", out)
        table = out["data"]["table"]
        self.assertIn("seg-02", table)          # even ones hang off t1-tenant-01
        self.assertNotIn("seg-01", table)
        self.assertIn("15", out["headline"])

if __name__ == "__main__":
    unittest.main()
