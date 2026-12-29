"""The sentences only VCF Operations answers, whichever tool the model picked (opsown.py, #1164)."""
import asyncio
import datetime
import unittest
from unittest import mock

import _checkout  # noqa: F401 - puts this checkout's sources first
from fastmcp import Client, FastMCP

import test_issues as TS
from brcm_mcp import backends, handover, issues, opsown

TOOLS = {"vcenter_query", "ops_query", "nsx_query", "logs_query", "logs_incident"}
OTHERS = sorted(TOOLS - {"ops_query"})

HOST = "어젯밤 ESX08 호스트가 Not Responding 상태가 된 원인이 뭐야?"
HA = "HA Admission Control은 슬롯 방식과 퍼센트 방식 중 우리 환경에 어느 쪽이 맞아?"
PRECHECK = "업그레이드 Precheck가 실패했는데 로그를 보고 원인을 알려줘"
GPU = "GPU 호스트별 vGPU 프로파일 할당 현황을 보여줘"
SMALL = "할당이 부족한(undersized) VM 있어?"
DEFINITIONS = '경보 정의 중 "host cpu" 와 관련된 것 보여줘'


def first(tool, sentence, name="", tools=TOOLS):
    routes = handover.pre_route(tool, sentence, {"name": name} if name else {}, None, set(tools), None)
    return routes[0] if routes else (tool, "")


class TestTheSixSentences(unittest.TestCase):
    def test_every_tool_reaches_operations(self):
        for sentence in (HOST, HA, PRECHECK, GPU, SMALL):
            for tool in OTHERS:
                with self.subTest(tool=tool, sentence=sentence):
                    self.assertEqual(first(tool, sentence)[0], "ops_query")

    def test_the_definitions_reach_operations(self):
        for tool in ("nsx_query", "logs_query", "logs_incident"):
            self.assertEqual(first(tool, DEFINITIONS)[0], "ops_query", tool)
        # vCenter's own refusal names Operations (post_route), as before.
        self.assertEqual(first("vcenter_query", DEFINITIONS), ("vcenter_query", ""))

    def test_asked_of_operations_they_stay(self):
        for sentence in (HOST, HA, PRECHECK, GPU, SMALL, DEFINITIONS):
            self.assertEqual(first("ops_query", sentence), ("ops_query", ""), sentence)

    def test_other_wordings(self):
        for sentence in ("어젯밤 esx-03이 vCenter에서 연결 끊긴 이유 알려줘", "어제 esx08.rainbow.lab 호스트 응답 없음 원인",
                         "why did esx08 disconnect yesterday?", "오늘 새벽 esx08 연결 끊긴 원인", "어제 저녁 esx08 끊긴 원인",
                         "지난 2시간 esx08 연결 끊긴 원인", "12월 20일 esx08 연결 해제된 원인", "어제 호스트가 응답하지 않은 이유",
                         "ks-mgmt-cl01 admission control 슬롯 퍼센트 중 추천해줘", "CPU 할당이 부족한 VM 보여줘", "HA admission control 슬롯이랑 퍼센트 중 우리 환경엔 뭐가 맞아?",
                         "ks-mgmt-cl01 HA 는 슬롯 vs 퍼센트 어느 게 나아?", "업그레이드 프리체크 실패했어. 원인 분석해줘",
                         "vGPU 프로파일 할당 현황 GPU 호스트별로", "언더사이즈 VM 목록", "과다할당된 가상 머신 몇 대야?",
                         "과다 할당 말고 할당이 부족한 VM"):
            for tool in OTHERS:
                with self.subTest(tool=tool, sentence=sentence):
                    self.assertEqual(first(tool, sentence)[0], "ops_query")



class TestOperationsReadsWhatIsMoved(unittest.TestCase):
    """QA of #1164, round 1: the gateway's own copy of the words moved sentences Operations had no answer for."""

    MOVED = (HOST, HA, PRECHECK, GPU, SMALL, DEFINITIONS, "어제 esx08 끊긴 원인 알려줘", "지난주 esx08 disconnected 원인",
             "오늘 새벽 호스트 다운된 원인 분석해줘", "어제 저녁 esx08 끊긴 원인", "지난 2시간 esx08 연결 끊긴 원인", "어제 vc7-esx08 끊긴 원인",
             "우리 환경 HA 슬롯이랑 퍼센티지 중 뭐가 맞아", "HA slot vs % 우리 환경 추천", "ks-none-cl99 HA 슬롯 퍼센트 중 어느 쪽이 맞아?",
             "ks-mgmt-cl01 admission control 슬롯 퍼센트 중 추천해줘", "프리 체크 실패 원인", "업그레이드의 사전점검 실패 이유",
             "호스트별 vGPU 할당 현황", "gpu allocation per host", "right-sizing 권장 VM", "과소 할당된 VM 몇 대야",
             "메모리 할당 부족한 VM 있어?", "underprovisioned VM", "GPU 알람 정의 보여줘", "CPU 알림 정의 몇 개야")

    def test_operations_own_query_answers_it_as_that_subject(self):
        """Its real query, with the six answers behind it replaced by their names: the order it asks its readers is not copied."""
        from product_mcp import tools
        from product_mcp.spec_index import ApiIndex
        from product_mcp.config import Config
        answers = {"_disconnect_query": "disconnect", "_ha_query": "ha", "_gpu_query": "gpu", "_optimization_query": "rightsize",
                   "_alert_definitions_query": "definitions"}

        def named(subject):
            async def answer(*_a, **_k):
                return {"ok": True, "status": "ok", "reply": subject}
            return answer
        index = ApiIndex()
        for sentence in self.MOVED:
            with self.subTest(sentence):
                self.assertTrue(opsown.route("logs_incident", sentence))
                service = tools.ToolService(Config(api_host="ops.test", api_user="u", api_password="p"), index, None)
                with mock.patch.multiple(service, _all_alert_definitions=mock.AsyncMock(return_value=([], 0)),
                                         **{m: named(w) for m, w in answers.items()}), \
                        mock.patch.object(index, "get", return_value=object()):
                    out = asyncio.run(service.query(request=sentence))
                got = "precheck" if out.get("topic") == "upgrade_precheck" else out.get("reply")
                self.assertEqual(got, backends.ops_topic(sentence), out)

    def test_a_part_of_today_at_any_clock(self):
        """"오늘 새벽" asked at 03:30 is 00:00-03:30, the window of "오늘" too: "새벽" looked unread, and every CI run from 00 to 06 KST failed."""
        def moved(sentence, clock):
            hour, minute = map(int, clock.split(":"))
            at = datetime.datetime(2026, 12, 24, hour, minute, tzinfo=datetime.timezone(datetime.timedelta(hours=9))).timestamp()
            with mock.patch("time.time", return_value=at):
                return first("logs_incident", sentence)[0] == "ops_query"
        for clock in ("00:03", "03:30", "06:30", "14:00", "23:58"):
            for sentence in ("오늘 새벽 esx08 연결 끊긴 원인", "오늘 새벽 호스트 다운된 원인 분석해줘", "오늘 오전 esx08 끊긴 원인", "오늘 esx08 끊긴 원인"):
                self.assertTrue(moved(sentence, clock), (sentence, clock))
            for sentence in ("오늘 아침 esx08 끊긴 원인", "어젯밤 2시 esx08 끊긴 원인"):          # not read at any clock
                self.assertFalse(moved(sentence, clock), (sentence, clock))
            # Not begun before noon: Operations would answer with the day so far.
            self.assertEqual(moved("오늘 오후 esx08 끊긴 원인", clock), clock >= "14:00", clock)

    def test_words_operations_does_not_read_stay(self):
        for sentence in ("어제 esx08 응답 없는 원인", "어제 esx08 무응답 원인", "어제 esx08 통신 끊김 원인", "어제 esx08 연결이 해제된 원인",
                         "어제 esx08 연결 두절 원인", "과배정된 VM", "VM 적정 크기 알려줘", "라이트사이징 VM 목록", "할당된 자원이 부족한 VM 목록",
                         "할당이 부족한 VM 말고"):
            for tool in sorted(TOOLS):
                self.assertEqual(opsown.route(tool, sentence), "", (tool, sentence))

    def test_a_time_operations_does_not_read_stays(self):
        """It would answer with its default 30 days, or with the day around the hour asked."""
        for when in ("새벽", "오전", "14시", "20일", "어제 아침", "어젯밤 2시에", "간밤 2시에", "지난 밤 11시에", "간밤에 2시 30분", "간밤부터", "간밤 말고", "어제 낮", "밤사이", "엊저녁"):
            self.assertEqual(opsown.route("logs_query", f"{when} esx08 연결 끊긴 원인"), "", when)
        # Operations reads these as it reads "어젯밤" since bundle 13, and they go where that one goes.
        for when in ("어젯밤", "지난밤", "간밤", "지난 밤"):
            self.assertEqual(opsown.route("logs_query", f"{when} esx08 연결 끊긴 원인"), opsown.TOPIC, when)
        self.assertEqual(opsown.route("logs_query", "why did esx08 disconnect last night"), "")

    def test_a_period_operations_refuses_is_no_subject_of_its(self):
        self.assertEqual(backends.ops_topic("undersized VM 목록"), "rightsize")
        self.assertEqual(backends.ops_topic("새벽 undersized VM 목록"), "")

    def test_without_the_product_nothing_moves(self):
        with mock.patch.object(backends, "ops_topic", return_value=""):
            for sentence in (HOST, HA, PRECHECK, GPU, SMALL, DEFINITIONS):
                self.assertEqual(opsown.route("logs_incident", sentence), "")


class TestWhenOperationsCannotBeAsked(unittest.TestCase):
    """No connection, a refused account or no answer in time: what answered before this route. Any other refusal stands."""

    def ask(self, tool, sentence, payload):
        calls = []
        parent = FastMCP("gw")
        for name in ("vcenter_query", "nsx_query", "logs_query", "logs_incident"):
            add_tool(parent, name, {"ok": True, "status": "ok", "reply": f"answer of {name}"}, calls)
        add_tool(parent, "ops_query", payload, calls)
        parent.add_middleware(handover.make_middleware(set(TOOLS)))

        async def go():
            async with Client(parent) as c:
                return (await c.call_tool(tool, {"request": sentence}, raise_on_error=False)).content[0].text
        return calls, asyncio.run(go())

    def test_not_reached(self):
        for detail in ("host list read failed: ConnectError: conn refused", "host list read failed: HTTP 401",
                       "cluster list read failed: HTTP 403", "alert query failed: ReadTimeout: ",
                       "datacenter list read failed: RuntimeError: login failed for ops.test -- x"):
            with self.subTest(detail):
                calls, text = self.ask("vcenter_query", SMALL, {"error": "no_match", "detail": detail, "suggested_reply": "x"})
                self.assertEqual(calls, ["ops_query", "vcenter_query"])
                self.assertIn("answer of vcenter_query", text)

    def test_the_route_it_had_stands_behind(self):
        """Not only the chosen tool: this sentence went to the logs before there was a route to Operations."""
        routes = handover.pre_route("vcenter_query", PRECHECK, {}, None, set(TOOLS), None)
        self.assertEqual([t for t, _ in routes], ["ops_query", "logs_query"])

    def test_answered(self):
        for payload in ({"error": "not_found", "detail": "'esx99' 호스트(host): Operations 0개(not found).", "suggested_reply": "0개"},
                        {"error": "no_match", "detail": "host list read failed: HTTP 500", "suggested_reply": "조회 실패"},
                        {"error": "not_found", "detail": "'http401-cl01' HTTP 401 0개", "suggested_reply": "0개"}):
            calls, text = self.ask("vcenter_query", SMALL, payload)
            self.assertEqual(calls, ["ops_query"], payload)
            self.assertIn(payload["suggested_reply"], text)

    def test_too_slow(self):
        with mock.patch.object(issues, "CALL_TIMEOUT", 0.2):
            calls, text = self.ask("vcenter_query", SMALL, None)
        self.assertEqual(calls, ["ops_query", "vcenter_query"])
        self.assertIn("answer of vcenter_query", text)


def add_tool(parent, name, answer, calls):
    tool_name = name

    @parent.tool(name=tool_name)
    async def fn(request: str, name: str = "") -> dict:
        calls.append(tool_name)
        if answer is None:
            await asyncio.sleep(5)
        return answer
    return fn


class TestTheNeighboursKeepTheirRoute(unittest.TestCase):
    def test_not_taken(self):
        for sentence in (
                "호스트가 Not Responding 되는 원인이 뭐야?", "esx08 호스트가 Not Responding 된 원인", "어젯밤 esx08 Not Responding 로그 보여줘",
                "어젯밤 esx08 GPU is not responding 알림 원인", "어젯밤 web01 VM 연결 끊긴 원인", "어젯밤 esx08 PSOD 원인",
                "어젯밤 esx08 Not Responding 해결 방법", "어젯밤 esx08 연결이 끊긴 원인 말고 언제였는지",
                "HA Admission Control 슬롯과 퍼센트 차이가 뭐야?", "HA Admission Control 퍼센트로 바꾸는 방법", "우리 환경 HA 설정 보여줘",
                "HA Admission Control 슬롯이랑 퍼센트 중 뭐가 맞아?", "vGPU 프로파일 할당 현황 보여줘",
                "vSAN precheck 실패 원인 알려줘", "업그레이드 precheck 하는 방법", "업그레이드 Precheck 실패 로그 보여줘",
                "SDDC Manager 업그레이드 precheck 실패했는데 비밀번호 만료 때문인지 원인 알려줘",
                "vGPU 프로파일 할당된 VM 보여줘", "GPU 호스트별 온도 보여줘", "vGPU 프로파일이 뭐야?",
                "undersized VM 이 무슨 뜻이야?", "undersized VM 크기 늘리는 방법", "web01 VM undersized 야?", "undersized 아닌 VM 보여줘", "할당이 부족하지 않은 VM", "라이선스 할당이 부족한 VM",
                "NSX 알람 정의 보여줘", '"nsx host" 알람 정의 보여줘', "알림 정의 만드는 방법", "경보 정의 베스트 프랙티스"):
            for tool in sorted(TOOLS):
                with self.subTest(tool=tool, sentence=sentence):
                    self.assertEqual(opsown.route(tool, sentence), "")

    def test_a_general_precheck_failure_moves_from_the_log_tools_only(self):
        sentence = "업그레이드 Precheck 실패 원인"
        self.assertEqual(opsown.route("vcenter_query", sentence), "")
        self.assertEqual(opsown.route("logs_incident", sentence), opsown.PRECHECK)

    def test_nsx_keeps_a_bare_definition_question(self):
        """The model drops "NSX" on its way to nsx_query."""
        for sentence in ("알람 정의 보여줘", '"cpu" 관련 알람 정의'):
            self.assertEqual(opsown.route("nsx_query", sentence), "", sentence)
            self.assertEqual(opsown.route("logs_incident", sentence), opsown.TOPIC, sentence)

    def test_a_named_object_is_another_question(self):
        self.assertEqual(opsown.route("vcenter_query", GPU, "esx08"), "")
        self.assertEqual(opsown.route("vcenter_query", SMALL, "web01"), "")
        self.assertEqual(opsown.route("vcenter_query", SMALL, "undersized VM"), opsown.TOPIC)
        self.assertEqual(opsown.route("vcenter_query", HOST, "esx08"), opsown.TOPIC)
        self.assertEqual(opsown.route("vcenter_query", HA, "ks-mgmt-cl01"), opsown.TOPIC)

    def test_a_host_profile_is_vspheres(self):
        for sentence in ("호스트 프로파일 GPU 호스트별 현황", "GPU 호스트 프로파일 보여줘"):
            self.assertEqual(opsown.route("vcenter_query", sentence), "", sentence)

    def test_a_pasted_text_stays(self):
        self.assertEqual(opsown.route("vcenter_query", "undersized VM " * 10), opsown.TOPIC)
        self.assertEqual(opsown.route("vcenter_query", "undersized VM " * 30), "")

    def test_without_operations_nothing_moves(self):
        for tool in OTHERS:
            for sentence in (HOST, HA, GPU, SMALL):
                self.assertNotEqual(first(tool, sentence, tools=TOOLS - {"ops_query"})[0], "ops_query")

    def test_a_legacy_vcenter_keeps_its_sentence(self):
        """Operations reads the mounted vCenter only."""
        with mock.patch.object(handover.targets_mod, "legacy_named", return_value=object()):
            self.assertNotEqual(first("vcenter_query", SMALL)[1], opsown.TOPIC)


NO_DISCONNECT = ("esx08.rainbow.lab vCenter disconnect 알람 0건입니다. 기간(Period) 2026-12-27 18:00 ~ 2026-12-28 09:00 · "
        "확인할 곳(Where to check) vCenter Events, ESXi logs (vpxa, hostd)")


# 158 (2026-12-28): "지난밤 esx08 연결 끊긴 원인" asked of logs_query read no log -- "확인할 곳 ESXi logs" was the whole answer.
class TestTheLogsOneTapAway(TS.EstateCase):
    def test_the_chip_reads_the_logs_of_that_host_and_period(self):
        lab = TS.Estate()
        out = lab.ask("logs_query", "어제 esx08 연결 끊긴 원인")
        self.assertIn("esx08.rainbow.lab vCenter disconnect 알람 0건입니다.", out["reply"])
        chip = out["next"][0]
        self.assertRegex(chip, r"^esx08\.rainbow\.lab \d{4}-\d\d-\d\d 00:00 ~ \d{4}-\d\d-\d\d \d\d:\d\d hostd vpxa 로그 보여줘$")
        self.assertEqual(len(out["next"]), 3)
        self.assertLessEqual(issues.wire_len(out), 1500)
        for tool in ("logs_query", "ops_query", "vcenter_query"):
            with self.subTest(tool=tool):
                lab.forget()
                read = lab.ask(tool, chip)
                self.assertEqual([c[0] for c in lab.calls if c[0] != tool or tool == "logs_query"], ["logs_query"])
                self.assertIn("esx08.rainbow.lab 주제 hostd", read["reply"])
                self.assertIn(chip.split(" ", 1)[1].split(" hostd")[0], read["reply"])

    def test_only_a_zero_for_one_host(self):
        one = {"reply": NO_DISCONNECT, "used": {"hosts": ["esx08.rainbow.lab"]}}
        self.assertTrue(opsown.logs_chip(one))
        for other in (None, {}, dict(one, reply=NO_DISCONNECT.replace("0건", "2건")), dict(one, used={"hosts": ["a", "b"]}), dict(one, used={"hosts": 7}),
                      dict(one, reply=NO_DISCONNECT.replace("2026-12-27 18:00 ~ 2026-12-28 09:00", "최근 30일"))):
            self.assertEqual(opsown.logs_chip(other), "")


if __name__ == "__main__":
    unittest.main()
