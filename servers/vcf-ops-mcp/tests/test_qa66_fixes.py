"""Independent QA of PR #66 (2026-10-24): Ops answers that broke one-question-one-call or the cap.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_qa66_fixes

The spec is the repository's specs/vcf-ops.json. The REST stand-in has the shape of the QA run's
fake (qa66/ops_fixture.py): seven active alerts, but the alert definition list holds only one
definition -- as on a site where the definition page did not carry the alert that fired.
Like that fake, /resources has no kind filter, so every object comes back as a "cluster"; that
is the fake's limit, used here only to get many clusters for the size checks.
"""
from __future__ import annotations

import asyncio
import datetime
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp.config import Config                     # noqa: E402
from product_mcp.spec_index import ApiIndex               # noqa: E402
from product_mcp.tools import ToolService, wire_len       # noqa: E402

SPEC_PATH = os.path.join(os.path.dirname(__file__), "..", "specs", "vcf-ops.json")
_INDEX = None


def index():
    global _INDEX
    if _INDEX is None:
        _INDEX = ApiIndex()
        with open(SPEC_PATH, encoding="utf-8") as fh:
            _INDEX.add_spec(json.load(fh), "vcf-ops")
    return _INDEX


def _ms(mm, dd, h, m):
    kst = datetime.timezone(datetime.timedelta(hours=9))
    return int(datetime.datetime(2026, mm, dd, h, m, tzinfo=kst).timestamp() * 1000)


def _recent(hours):
    # The detail route reads the last 7 days from now; keep the NTP alert inside it.
    return int((datetime.datetime.now(datetime.timezone.utc).timestamp() - hours * 3600) * 1000)


ALERTS = [("Objects are not receiving data from adapter instance", "IMMEDIATE", "c1", _ms(10, 9, 2, 57)),
          ("The Distributed Switch configuration is incorrect", "WARNING", "v9", _ms(10, 3, 23, 23)),
          ("NTP Servers are not reachable", "WARNING", "ops1", _recent(2))]
NAMES = {"c1": ("Container", "Container"), "v9": ("VDS-ESX09", "VmwareDistributedVirtualSwitch"),
         "v10": ("VDS-ESX10", "VmwareDistributedVirtualSwitch"),
         "ops1": ("VCF Operations Cluster-ks-ops", "vC-Ops-Cluster"),
         "h8": ("esx08.rainbow.lab", "HostSystem"), "h9": ("esx09.rainbow.lab", "HostSystem"),
         "h10": ("esx10.rainbow.lab", "HostSystem"), "h11": ("esx11.rainbow.lab", "HostSystem"),
         "cl1": ("ks-mgmt-cl01", "ClusterComputeResource"), "vm1": ("bvx-testvm01", "VirtualMachine")}
# Only one definition, and not the NTP one.
DEFS = [{"name": "The Distributed Switch configuration is incorrect", "resourceKindKey": "VmwareDistributedVirtualSwitch",
         "description": "dvs config out of sync", "states": [{"severity": "WARNING", "recommendationPriorityMap": {"r1": 1}}]}]


class OneDefinitionClient:
    async def send(self, p):
        url = str(p.url)
        path = url.split("?")[0]
        if p.method == "POST" and path.endswith("/alerts/query"):
            return 200, {"alerts": [{"alertId": f"a{i}", "resourceId": r, "alertDefinitionName": n, "alertLevel": lv,
                                     "status": "ACTIVE", "alertImpact": "HEALTH", "startTimeUTC": t}
                                    for i, (n, lv, r, t) in enumerate(ALERTS)]}, {}
        if "alertdefinitions" in path.lower():
            return 200, {"pageInfo": {"totalCount": 1}, "alertDefinitions": DEFS}, {}
        if "/recommendations/" in path:
            return 200, {"id": "r1", "description": "Check the dvs host member config."}, {}
        if path.endswith("/resources") or "/resources?" in url:
            return 200, {"resourceList": [{"identifier": k, "resourceKey": {"name": v[0], "resourceKindKey": v[1]}}
                                          for k, v in NAMES.items()]}, {}
        for k, v in NAMES.items():
            if f"/resources/{k}" in path:
                if "/relationships" in path:
                    return 200, {"resourceList": []}, {}
                return 200, {"identifier": k, "resourceKey": {"name": v[0], "resourceKindKey": v[1]}}, {}
        return 200, {}, {}


def service(cap=1500, lean=False):
    cfg = Config(api_host="product", api_user="u", api_password="p", max_response_chars=cap, lean_tools=lean)
    return ToolService(cfg, index(), OneDefinitionClient())


def ask(svc, request):
    return asyncio.run(svc.query(request=request, name="", select="", limit=15, sort="", top=0))


class TestAnAlertWhoseDefinitionIsNotListedStillAnswers(unittest.TestCase):
    """E3: "NTP 알림의 상세 정보 보여줘" ended in IndexError (`same[0]` in _alert_kb_cell) and the model got
    "Error calling tool 'ops_query': list index out of range"."""

    def test_the_ntp_detail_question_answers_without_an_exception(self):
        for cap in (1000, 1500, 16000):
            with self.subTest(cap=cap):
                out = ask(service(cap), "NTP 알림의 상세 정보 보여줘")
                self.assertTrue(out.get("ok"), out)
                self.assertIn("NTP Servers are not reachable", out["reply"])
                self.assertLessEqual(wire_len(out), cap)

    def test_a_missing_definition_is_said_not_turned_into_zero_symptoms(self):
        out = ask(service(), "NTP 알림의 상세 정보 보여줘")
        self.assertIn("definition not found", out["reply"])
        # No definition means no symptom ids were read -- "0 symptoms left in Operations" would be a guess.
        self.assertNotIn("증상 기록(symptoms) 0건", out["reply"])

    def test_the_kb_cell_uses_the_recommendations_alone_when_there_is_no_definition(self):
        svc = service()
        svc._kb_links = lambda: {}
        self.assertEqual(svc._alert_kb_cell("NTP Servers are not reachable", [], ["See KB 12345 first."]),
                         "KB 12345 (in Operations text)")
        self.assertEqual(svc._alert_kb_cell("NTP Servers are not reachable", [], []), "Operations 권고 안에 0건")


class TestAnOutOfScopeQuestionAsksForNoSecondCall(unittest.TestCase):
    """E5g: "커피 추천해줘" matched GET /recommendations/{id} and came back invalid_arguments with
    "Run ops_describe_api(...)" -- a second call, to a tool the lean set does not even have."""

    def test_coffee_gets_the_no_route_answer(self):
        for lean in (False, True):
            with self.subTest(lean=lean):
                out = ask(service(lean=lean), "커피 추천해줘")
                self.assertEqual(out.get("error"), "no_match", out)
                self.assertIn("suggested_reply", out)
                self.assertNotIn("ops_describe_api", json.dumps(out, ensure_ascii=False))

    def test_the_lean_set_never_names_a_tool_it_does_not_serve(self):
        lean = asyncio.run(service(lean=True).invoke_api("get_suite_api_api_recommendations_id"))
        self.assertEqual(lean.get("error"), "invalid_arguments")
        self.assertNotIn("ops_describe_api", json.dumps(lean, ensure_ascii=False))
        # The full set serves ops_describe_api, so the hint stays there.
        full = asyncio.run(service(lean=False).invoke_api("get_suite_api_api_recommendations_id"))
        self.assertIn("ops_describe_api", full.get("hint", ""))


class TestOpsAnswersFitTheCap(unittest.TestCase):
    """E5h: with many clusters the HA Admission Control answer was 1,678 characters at the 1,500 (16k)
    and 1,000 (4k) caps; the capacity forecast was 1,009 at 1,000."""

    def test_ha_admission_control_drops_clusters_and_says_how_many(self):
        q = "HA Admission Control은 슬롯 방식과 퍼센트 방식 중 우리 환경에 어느 쪽이 맞아?"
        for cap in (1000, 1500):
            with self.subTest(cap=cap):
                out = ask(service(cap), q)
                self.assertTrue(out.get("ok"), out)
                self.assertLessEqual(wire_len(out), cap)
                self.assertRegex(out["reply"], r"클러스터 10개 중 \d+개만 표시\(showing \d+ of 10\)")
        out = ask(service(16000), q)
        self.assertNotIn("showing", out["reply"])
        self.assertEqual(out["reply"].count("HA Admission Control 판단 근거"), 10)

    def test_the_capacity_forecast_fits_the_cap(self):
        # 클러스터 10개의 예측 표가 상한에 맞는지 -- 없는 이름("Prod")은 #353(11-07) 부터 0 match 라 이름 없이 묻는다.
        # The 10-cluster forecast fits the cap; asked without a name since an unknown one is 0 match (#353).
        # "Prod" 안내 줄이 빠져 1000 에는 들어가므로 700 으로 잰다(그래도 줄이지 않으면 넘는다).
        # Without the "Prod" line it fits 1000, so the cut is measured at 700 (still over without it).
        q = "현재 증가 추세라면 클러스터 메모리는 언제 부족해져?"
        out = ask(service(700), q)
        self.assertTrue(out.get("ok"), out)
        self.assertLessEqual(wire_len(out), 700)
        self.assertIn("표시(shown)", out["reply"])
        out = ask(service(16000), q)
        self.assertNotIn("표시(shown)", out["reply"])


if __name__ == "__main__":
    unittest.main()
