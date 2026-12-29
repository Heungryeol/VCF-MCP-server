"""Avi in the merged answers (admin 12-06 21:07 / 21:11): the main issues and the "괜찮아?" verdict read Avi's summary
only where avi_query is mounted; without it the answer is what it was, with no word of Avi."""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _checkout  # noqa: E402,F401 - this checkout's sources first
import test_incident  # noqa: E402,F401 - loads the package in the order the other tests do (issues <-> infra)

from brcm_mcp import incident, issues, statefine  # noqa: E402
from brcm_mcp.handover import AVI_SERVICE, pre_route  # noqa: E402


SUMMARY = {"kind": "summary", "source": "avi", "complete": True,
           "reply": "Avi 요약 — 문제 객체 2개\n\n- 가상 서비스 5개 중 UP 아님 1개",
           "problems": [{"kind": "가상 서비스", "name": "app-vs", "state": "DOWN", "why": "Pool app-pool down"},
                        {"kind": "서비스 엔진", "name": "ks-avi-se2", "state": "DOWN, 끊김", "why": "(호스트 esx10.lab)"}]}
CLEAN = dict(SUMMARY, reply="Avi 요약 — 문제 객체 없음", problems=[])


def caller(avi=SUMMARY, log=None):
    async def call(tool, arguments):
        if log is not None:
            log.append((tool, arguments.get("request")))
        if tool == "avi_query":
            if isinstance(avi, Exception):
                raise avi
            return avi
        raise RuntimeError("not in this test")
    return call


def run(mounted, **kw):
    return asyncio.run(issues.run(caller(**kw), mounted, "현재 VCF 인프라 주요 이슈를 정리해봐"))


THREE_OFF = {"vcenter": False, "ops": False, "logs": False}


class TestTheSummary(unittest.TestCase):
    def test_without_avi_no_word_of_it_and_no_call(self):
        log = []
        for mounted in (THREE_OFF, dict(THREE_OFF, avi=False)):
            out = asyncio.run(issues.run(caller(log=log), mounted, "현재 VCF 인프라 주요 이슈를 정리해봐"))
            self.assertNotIn("Avi", out["reply"])
            self.assertNotIn("avi_summary", out["used"]["read"])
        self.assertEqual(log, [])
        self.assertEqual(run(THREE_OFF)["reply"], run(dict(THREE_OFF, avi=False))["reply"])

    def test_with_avi_its_problem_objects_are_section_five(self):
        log = []
        out = asyncio.run(issues.run(caller(log=log), dict(THREE_OFF, avi=True), "현재 VCF 인프라 주요 이슈를 정리해봐"))
        r = out["reply"]
        self.assertIn("5. Avi 로드 밸런서", r)
        self.assertIn("가상 서비스 app-vs -- DOWN", r)
        self.assertIn("서비스 엔진 ks-avi-se2", r)
        self.assertIn("+ Avi 문제 객체", r.splitlines()[0])
        self.assertEqual(log, [("avi_query", issues.AVI_SUMMARY_REQUEST)])
        self.assertIn(issues.AVI_SUMMARY_REQUEST, out.get("next") or [])

    def test_a_failed_avi_read_is_said_never_filled(self):
        r = run(dict(THREE_OFF, avi=True), avi=RuntimeError("boom"))["reply"]
        self.assertIn("5. Avi 로드 밸런서", r)
        self.assertNotIn("문제 객체 없음", r)

    def test_a_clean_avi(self):
        r = run(dict(THREE_OFF, avi=True), avi=CLEAN)["reply"]
        self.assertIn("문제 객체 없음", r)

    def test_the_count_is_all_problems_not_the_rows_shown(self):
        many = dict(SUMMARY, problem_count=44)
        r = run(dict(THREE_OFF, avi=True), avi=many)["reply"]
        self.assertIn("문제 객체 44개", r)
        self.assertIn("2/44개 표시", r)

    def test_not_a_summary_answer_is_an_error(self):
        self.assertIn("error", issues.read_avi({"kind": "virtualservice", "reply": "Avi 가상 서비스 5개"}))
        self.assertIn("error", issues.read_avi(None))


class TestTheVerdict(unittest.TestCase):
    def look(self, avi, mounted=None):
        return statefine.look_mounted(mounted or {"vcenter": False, "ops": False, "avi": True}, {}, {}, avi=avi)

    def test_problems_make_it_not_fine(self):
        look = self.look(issues.read_avi(SUMMARY))
        self.assertEqual(look.state, statefine.NOT_FINE)
        self.assertIn("Avi 문제 객체 2개", look.some)

    def test_clean_counts_as_zero_partial_read_as_unread(self):
        self.assertIn("Avi 문제 객체 0개", self.look(issues.read_avi(CLEAN)).zero)
        partial = issues.read_avi(dict(CLEAN, complete=False))
        self.assertEqual(self.look(partial).zero, [])
        self.assertTrue(any("Avi" in u for u in self.look(partial).unread))

    def test_not_mounted_is_not_looked_at(self):
        look = self.look(issues.read_avi(SUMMARY), {"vcenter": False, "ops": False})
        self.assertFalse(any("Avi" in x for x in look.some + look.zero + look.unread))


CHECK = {"kind": "check", "source": "avi", "found": 1,
         "reply": ("Avi 'web-vs' 점검 — 이상 1건, 주의 0건\n✖ 풀 web-pool: 서버 2대 모두 UP 아님\n\n"
                   "| 가상 서비스 | 상태 | 헬스 | VIP | 포트 |\n|---|---|---|---|---|\n| web-vs | UP | 72.0 | 10.0.0.10 | 443 |"),
         "verdict": ["✖ 풀 web-pool: 서버 2대 모두 UP 아님"]}
NOT_A_VS = {"kind": "check", "source": "avi", "found": 0, "reply": "Avi 에 'esx10' 인 가상 서비스(이름·VIP)가 없습니다."}


class TestTheCauseAnalysis(unittest.TestCase):
    def ask(self, name, answers, mounted):
        log = []

        async def call(tool, arguments):
            log.append((tool, arguments.get("request")))
            if tool == "avi_query":
                return answers.pop(0)
            raise RuntimeError("not in this test")
        out = asyncio.run(incident.run(name, f"{name} 원인 분석해줘", mounted, call))
        return out, log

    def test_an_avi_service_name_gets_its_check(self):
        out, log = self.ask("web-vs", [CHECK], dict(THREE_OFF, avi=True))
        self.assertIn("Avi 로드 밸런서", out["reply"])
        self.assertIn("✖ 풀 web-pool", out["reply"])
        self.assertIn("Avi: 풀 web-pool", out["reply"].split("종합 판단")[1])
        self.assertEqual([t for t, _ in log], ["avi_query"])

    def test_a_host_finds_its_engines_in_the_summary(self):
        out, log = self.ask("esx10", [NOT_A_VS, SUMMARY], dict(THREE_OFF, avi=True))
        self.assertIn("서비스 엔진 ks-avi-se2", out["reply"])
        self.assertEqual(len(log), 2)

    def test_nothing_about_it_says_so(self):
        out, _ = self.ask("esx77", [NOT_A_VS, SUMMARY], dict(THREE_OFF, avi=True))
        self.assertIn("관련된 Avi 문제 객체 없음", out["reply"])

    def test_without_avi_the_answer_has_no_avi_and_no_call(self):
        out, log = self.ask("esx10", [], THREE_OFF)
        self.assertNotIn("Avi", out["reply"])
        self.assertEqual(log, [])


class TestReview931Round1(unittest.TestCase):
    def ask(self, name, answers):
        async def call(tool, arguments):
            return answers.pop(0)
        return asyncio.run(incident.run(name, f"{name} 원인 분석해줘", dict(THREE_OFF, avi=True), call))

    def test_a_short_host_name_does_not_take_a_longer_ones_engine(self):
        self.assertIn("관련된 Avi 문제 객체 없음", self.ask("esx1", [NOT_A_VS, SUMMARY])["reply"])
        self.assertIn("ks-avi-se2", self.ask("esx10.lab.local", [NOT_A_VS, SUMMARY])["reply"])

    def test_a_check_of_another_service_by_a_part_of_the_name_is_not_taken(self):
        app = dict(CHECK, reply=CHECK["reply"].replace("web-vs", "app-vs"))
        out = self.ask("app", [app, SUMMARY])
        self.assertNotIn("Avi: 풀 web-pool", out["reply"])

    def test_the_route_falls_back_when_avi_has_no_such_service(self):
        from brcm_mcp import handover
        self.assertIn(AVI_SERVICE, handover.FALL_BACK_ON_REFUSAL)
        self.assertFalse(handover.avi_checked(NOT_A_VS))
        self.assertFalse(handover.avi_checked({"kind": "out_of_scope", "reply": "범위 밖"}))
        self.assertTrue(handover.avi_checked(CHECK))

    def test_the_smallest_issues_shape_fits_with_avi(self):
        # 700: the answer without Avi fits in 658 here; with Avi the title-line shape fits (the section's would be 728).
        out = asyncio.run(issues.run(caller(), dict(THREE_OFF, avi=True), "현재 VCF 인프라 주요 이슈를 정리해봐", limit=700))
        self.assertLessEqual(issues.wire_len(out), 700)
        self.assertIn("Avi 문제 2개", out["reply"].splitlines()[0])


class TestReview931Round2(unittest.TestCase):
    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "avi_query"}

    def test_the_operators_own_endings_are_taken(self):
        for tool, q, name in (("ops_query", "VIP 10.0.0.10 연결 불가 원인 알려줘", ""),
                              ("vcenter_query", "VIP 10.0.0.10 접속 안 되는 이유 알려줘", ""),
                              ("nsx_query", "VIP 10.0.0.10 으로 접속이 안 됩니다 확인 부탁드려요", ""),
                              ("ops_query", "web-vs 가상 서비스 연결 안 되는 원인 보여줘", "web-vs"),
                              ("vcenter_query", "VIP 10.0.0.10 접속 안 됨, 원인 확인해 주세요", ""),
                              ("vcenter_query", "ALB VIP 10.0.0.10 접속 실패했어", ""),
                              ("vcenter_query", "VIP 10.0.0.10 HTTPS 443 포트 접속 안 돼", ""),
                              ("vcenter_query", "VMware Avi 로드 밸런서 VIP 10.0.0.10 접속 안 돼", ""),
                              ("nsx_query", "Avi 로드 밸런서 web-vs 접속 불가", "web-vs"),
                              ("nsx_query", "Avi Load Balancer VIP 10.0.0.10 unreachable", "")):
            args = {"request": q, **({"name": name} if name else {})}
            self.assertEqual(pre_route(tool, q, args, None, self.MOUNTED)[:1], [("avi_query", AVI_SERVICE)], q)

    def test_a_pool_cell_is_no_service(self):
        reply = ("Avi 'web' 점검 — …\n\n| 가상 서비스 | 상태 | 헬스 | VIP | 포트 |\n|---|---|---|---|---|\n| web-vs | UP | 9 | x | 1 |\n\n"
                 "| 풀 | 서버 | 이름 | 상태 | 사유 |\n|---|---|---|---|---|\n| web | 10.1.1.1:80 | - | UP |  |")
        self.assertEqual(incident._checked_names(reply), ["web-vs"])

    def test_an_address_is_named_whole(self):
        for text, named in (("SE on 10.10.10.8 is down", True), ("host 10.10.10.80 down", False), ("10.10.20.8 down", False), ("down for 최근 10일", False), ("10 engines", False)):
            with self.subTest(text):
                self.assertEqual(incident._names("10.10.10.8", text), named)
        self.assertTrue(incident._names("esx10.lab.local", "SE on esx10.lab is down"))

    def test_the_brief_counts_all_problems(self):
        self.assertEqual(issues.avi_brief(issues.read_avi(dict(SUMMARY, problem_count=44))), "Avi 문제 44개")

    def test_an_unread_avi_is_named_as_not_confirmed_and_the_title_says_avi(self):
        async def call(tool, arguments):
            raise RuntimeError("down")
        out = asyncio.run(incident.run("esx10", "esx10 원인 분석해줘", dict(THREE_OFF, avi=True), call))
        self.assertIn("확인하지 못한 것", out["reply"])
        self.assertIn("Avi", out["reply"].split("확인하지 못한 것")[1])
        self.assertIn("Logs, Avi 를 한 번에", out["reply"])

    def test_the_summary_takes_a_name_whole(self):
        out = asyncio.run(incident.run("app", "app 원인 분석해줘", dict(THREE_OFF, avi=True), caller_seq([NOT_A_VS, SUMMARY])))
        self.assertIn("관련된 Avi 문제 객체 없음", out["reply"])


class TestReview931Round3(unittest.TestCase):
    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "avi_query", "logs_query", "logs_incident"}

    def taken(self, q, tool="vcenter_query"):
        return pre_route(tool, q, {"request": q}, None, self.MOUNTED)[:1] == [("avi_query", AVI_SERVICE)]

    def test_requests_glued_and_the_old_name(self):
        for q in ("VIP 10.0.0.10 접속 점검해줘", "VIP 10.0.0.10 접속 확인해 줘", "VIP 10.0.0.10 접속 안 되는지 확인해줘",
                  "VIP 10.0.0.10 접속 문제 있어?", "VIP 10.0.0.10 연결 진단해줘", "VIP 10.0.0.10 접속이 안되는데요",
                  "NSX ALB VIP 10.0.0.10 접속 안 돼", "AVI LB VIP 10.0.0.10 접속 안 돼", "VIP 10.0.0.10 접속 안 돼？", "VIP10.0.0.10 접속안돼"):
            self.assertTrue(self.taken(q), q)

    def test_one_unknown_word_is_enough_to_stay(self):
        # Minimal pairs: each sentence is a taken one plus one word of another kind (review R931-3 P2-2).
        for q in ("VIP 10.0.0.10 말고 10.0.0.11 접속 안 돼", "VIP 10.0.0.10 접속 안 돼 KB", "VIP 10.0.0.10 접속 안 돼 해결방법",
                  "어제 VIP 10.0.0.10 접속 안 돼", "VIP 10.0.0.10 접속 안 되면?", "VIP 10.0.0.10 접속 안 돼 CPU",
                  "VIP 10.0.0.10 접속 안 돼 알림", "esx10 VIP 접속 안 돼", "10.0.0.10 vs 10.0.0.11 접속 안 돼"):
            self.assertFalse(self.taken(q), q)


def caller_seq(answers):
    async def call(tool, arguments):
        return answers.pop(0)
    return call


class TestTheServiceRoute(unittest.TestCase):
    MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "avi_query"}

    def test_a_vip_that_cannot_be_reached_goes_to_avi(self):
        for q in ("VIP 10.0.0.10 접속이 안 돼", "10.0.0.10 VIP 연결 안 돼요", "web-vs 가상 서비스 접속 안 됨 원인"):
            args = {"request": q, "name": "web-vs"} if "web-vs" in q else {"request": q}
            self.assertEqual(pre_route("nsx_query", q, args, None, self.MOUNTED)[:1], [("avi_query", AVI_SERVICE)], q)

    def test_other_products_vips_logs_documents_and_negations_stay(self):
        for tool, q in (("vcenter_query", "VIP 10.0.0.10 접속 안 돼 로그 보여줘"), ("nsx_query", "ks-nsx9-mgr VIP 접속이 안 돼"),
                        ("vcenter_query", "로드밸런서 VIP 10.0.0.10 연결 끊김"), ("nsx_query", "NSX Manager 클러스터 VIP 10.0.0.20 접속 안 돼"),
                        ("nsx_query", "T0 HA VIP 10.0.0.1 통신 안 돼"), ("vcenter_query", "Supervisor 컨트롤 플레인 VIP 10.0.0.30 접속 안 돼"),
                        ("vcenter_query", "VIP 10.0.0.10 접속 안 될 때 조치 방법 KB"), ("ops_query", "VIP 10.0.0.10 접속 안 되는데 CPU 사용률 보여줘"),
                        ("vcenter_query", "VIP 말고 esx10 호스트 연결 안 돼"), ("vcenter_query", "esx01 vs esx02 통신 비교"),
                        ("nsx_query", "DFW 때문에 VIP 10.0.0.10 통신 안 되는지 확인")):
            args = {"request": q}
            if "ks-nsx9-mgr" in q:
                args["name"] = "ks-nsx9-mgr"
            if "esx01" in q:
                args["name"] = "esx01"
            self.assertNotIn(("avi_query", AVI_SERVICE), pre_route(tool, q, args, None, self.MOUNTED), q)

    def test_not_without_avi_or_without_a_service_word(self):
        q = "VIP 10.0.0.10 접속이 안 돼"
        self.assertNotIn(("avi_query", AVI_SERVICE), pre_route("nsx_query", q, {"request": q}, None, self.MOUNTED - {"avi_query"}))
        for q in ("10.0.0.5 연결 안 돼", "esx10 접속 안 돼 원인", "sc-fill01 VM 통신 안 돼"):
            self.assertNotIn(("avi_query", AVI_SERVICE), pre_route("vcenter_query", q, {"request": q}, None, self.MOUNTED), q)

    def test_avi_itself_keeps_its_call(self):
        q = "VIP 10.0.0.10 접속이 안 돼"
        self.assertNotIn(("avi_query", AVI_SERVICE), pre_route("avi_query", q, {"request": q}, None, self.MOUNTED))


if __name__ == "__main__":
    unittest.main()
