"""A period that has not come yet is asked again politely before any tool runs (future.py, admin 12-02; review R900)."""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first

from brcm_mcp import future  # noqa: E402


class TestFutureWord(unittest.TestCase):
    ASKED_AGAIN = [
        ("ops_query", "다음 주 알림 이력 보여줘", "다음 주"),
        ("ops_query", "다음주 vMotion 횟수", "다음주"),                 # form 2
        ("ops_query", "다음주에 장애 날까", "다음주"),                  # form 3
        ("ops_query", "다음 주 알림 몇 건 와?", "다음 주"),
        ("ops_query", "다음 주요?", "다음 주"),                       # 요 ends the sentence
        ("ops_query", "다음 주말 알림", "다음 주말"),                  # R900 P2-4
        ("ops_query", "차주 알림", "차주"),
        ("ops_query", "3일 후에 알림", "3일 후"),
        ("ops_query", "한 달 후 경고", "한 달 후"),
        ("ops_query", "향후 7일 알림 건수", "향후 7일"),
        ("ops_query", "오는 금요일 알림", "오는 금요일"),
        ("ops_query", "내일 vSAN 상태", "내일"),
        ("ops_query", "내일 esx08 알림", "내일"),                     # form 8: the name is taken off
        ("logs_query", "내일 에러 로그 보여줘", "내일"),
        ("ops_get_metric", "다음 달 CPU 사용률 추이", "다음 달"),
        ("ops_top_n", "다음 분기 메모리 많이 쓰는 VM", "다음 분기"),
        ("logs_incident", "모레 장애 원인", "모레"),
        ("ni_query", "내년 경고 건수", "내년"),
        ("avi_query", "3일 후 가상 서비스 상태", "3일 후"),
        ("logs_correlate", "다음 월요일 이벤트 연관", "다음 월요일"),
        ("logs_query", "show errors for next week", "next week"),     # form 10
        ("logs_query", "errors next 7 days", "next 7 days"),
        ("avi_query", "tomorrow pool status", "tomorrow"),
        # Asking endings, counts, "다음 주 + 요일", full-width ？, NSX Manager (R900r2 P2-3; forms 3, 11).
        ("ops_query", "다음 주 알림 몇 개야?", "다음 주"),
        ("ops_query", "다음 주 경고 몇 건이야?", "다음 주"),
        ("ops_query", "다음 주 알림 조회해줘", "다음 주"),
        ("ops_query", "다음 주 알림 이력 확인해줘", "다음 주"),
        ("ops_query", "다음 주 알림 알려줄래?", "다음 주"),
        ("ops_query", "다음 주 알림 보여줄 수 있어?", "다음 주"),
        ("logs_query", "내일 에러 로그 있니?", "내일"),
        ("ops_query", "다음 주 월요일 알림", "다음 주 월요일"),
        ("ops_top_n", "다음 주 top 5 VM", "다음 주"),
        ("ops_query", "내일 critical 알림 3개", "내일"),
        ("logs_query", "다음 주 NSX Manager 에러 로그", "다음 주"),
        ("ops_query", "다음 주 알림 ？", "다음 주"),
        ("ops_query", "다음 주 알림 확인해 주세요", "다음 주"),
        ("ops_query", "다음 주 알림 확인 해줘", "다음 주"),               # form 2
        ("ops_query", "다음 주 장애인가요?", "다음 주"),                  # endings on a record word (R904 P3-3)
        ("ops_query", "다음 주 알림 주세요", "다음 주"),
        # A clock time on the future day, "next N hours" (R900r3 P3-3, P3-2).
        ("ops_query", "내일 10시 알림", "내일"),
        ("logs_query", "내일 오후 3시 30분 에러 로그", "내일"),
        ("logs_query", "next 3 hours alerts", "next 3 hours"),
    ]
    LEFT_ALONE = [
        # Form 6: "다음" of another meaning, and words that start like a time word (R900 P2-1).
        "다음 주요 알림 보여줘", "다음 주기 확인", "다음 해결 방법", "다음 10개", "다음에 볼 알림", "다음 해당 알림",
        "다음 주소로 가는 경로 10.1.1.1", "로그 들어오는 주기 확인해줘", "들어오는 주요 트래픽 보여줘",
        "다음 해시값 들어간 로그 검색", "다음 주의사항 알려줘",
        # Operations' forecasts and headroom, answered today (R900 P1-1).
        "다음 달 용량 예측", "언제 꽉 차?", "다음 달에 ks-mgmt-cl01 메모리 모자라?", "ks-mgmt-cl01 다음 달에 VM 몇 대 더 올릴 수 있어?",
        "ks-mgmt-cl01 time remaining next month", "다음 분기까지 얼마나 버틸 수 있어?", "what will cpu be next month forecast",
        # A plan, a how-to, a condition, a negation, "now" (R900 P1-2; forms 1, 4, 12, 14).
        "내일 보고할 critical 알림 정리해줘", "내일까지 처리해야 할 알림 목록", "다음 주 패치 전에 확인할 알림 보여줘",
        "현재 활성 알림 내일 회의에 공유할 거야", "다음 주 알림 말고 지금 알림", "내일 패치할 호스트 목록",
        "다음 주 업그레이드 전 사전 점검", "내일 syslog 서버 바꿔도 돼?", "내일 호스트 재부팅하면 HA 영향 있어?",
        "다음 주에 알림 안 오게 하려면", "how to suppress alerts next week",
        # Expiry (form 5).
        "다음 주에 끝나는 인증서", "다음 주에 만료되는 인증서",
        # A past period (form 7, 12).
        "지난 7일 횟수 다음 주에 보고", "10월 20일 다음 주에 알림", "3일 전 로그", "errors in 24 hours",
        "업그레이드 1시간 후 에러 로그",
        # Names (form 8, R900 P3-1/2).
        "tomorrow-vm 로그 보여줘", "esx-내일01 로그", "내일 10.0.0.0/24 대역 에러",
        # A Hangul word ending in a time word's start; a possibility; a future risk badge; a future date (R900r2 P3-2).
        "들어오는 주 알림", "내일 vMotion 될까?", "다음 달 위험 상태 클러스터", "2027년 알림",
        # Orders: "해·해줘" on a record word is not an asking ending (R900r3 P3-1).
        "내일 vMotion해줘", "다음 주에 마이그레이션해줘", "내일 vm 연결해줘", "다음 주 cpu 사용해", "다음 주 알림 사용해줘",
        "내일 세션 연결해",
        "",
    ]

    def test_future_periods_are_asked_again(self):
        for tool, q, word in self.ASKED_AGAIN:
            with self.subTest(q=q):
                self.assertEqual(future.future_word(tool, q), word)

    def test_other_sentences_go_to_the_tool(self):
        for q in self.LEFT_ALONE:
            for tool in ("ops_query", "logs_query"):
                with self.subTest(q=q, tool=tool):
                    self.assertIsNone(future.future_word(tool, q))

    def test_documents_and_inventory_are_not_judged(self):
        self.assertIsNone(future.future_word("vcenter_query", "다음 주 알림"))
        self.assertIsNone(future.future_word("nsx_query", "내일 알림"))

    def test_the_name_argument_is_an_object(self):
        self.assertIsNone(future.future_word("logs_query", "tomorrow 로그", name="tomorrow"))

    def test_the_hints_are_runway_sentences(self):
        # The examples the ask-again points to must be answered by Operations as runway (R904 P2-1).
        from brcm_mcp import backends
        runway = backends.ops_capacity_words()[0]
        if not runway:
            self.skipTest("product_mcp not importable here")
        for example in (future.HINT_KO_EXAMPLE, future.HINT_EN_EXAMPLE):
            with self.subTest(example=example):
                self.assertTrue(any(w.lower() in example.lower() for w in runway), (example, runway))
        self.assertIn(future.HINT_EN_EXAMPLE, future.reply("next week", "ops_query", english=True))
        self.assertIn(future.HINT_KO_EXAMPLE, future.reply("다음 주", "ops_query", english=False))

    def test_the_switch_turns_it_off(self):
        with mock.patch.dict(os.environ, {"BRCM_FUTURE_ASK": "off"}):
            self.assertIsNone(future.future_word("ops_query", "다음 주 알림"))

    def test_the_reply_is_polite_and_asks_again(self):
        ko = future.reply("다음 주", "logs_query", english=False)
        self.assertIn("'다음 주'", ko)
        self.assertIn("다시 질문해 주시겠어요?", ko)
        self.assertNotIn("꽉 차", ko)
        # The hint names a sentence Operations answers ('다음 달 용량 예측' was no_match on 159, 12-03).
        self.assertIn("'클러스터 언제 꽉 차?'", future.reply("다음 주", "ops_query", english=False))
        self.assertNotIn("용량 예측", future.reply("다음 주", "ops_query", english=False))
        en = future.reply("next week", "avi_query", english=True)
        self.assertIn("'next week'", en)
        self.assertIn("ask again", en)


def call_tool(mcp, name, args):
    from fastmcp import Client
    from brcm_mcp import language
    language._last.update(lang="ko", at=0.0)

    async def _call():
        async with Client(mcp) as client:
            result = await client.call_tool(name, args, raise_on_error=False)
            return "".join(getattr(c, "text", "") for c in result.content)
    return asyncio.run(_call())


class TestFutureInTheGateway(unittest.TestCase):
    """Judged in the hand-over, on the tool it routes to; recorded like any answer (R900 P2-2, P2-3)."""

    def setUp(self):
        from fastmcp import FastMCP
        from brcm_mcp.flow import make_flow_middleware
        from brcm_mcp.handover import make_middleware
        from brcm_mcp.plain import make_plain_middleware
        self.dir = tempfile.TemporaryDirectory()
        self.flow = os.path.join(self.dir.name, "flow.jsonl")
        m = FastMCP("t")
        self.calls = []

        @m.tool(name="ops_query")
        async def ops_query(request: str, name: str = "") -> dict:
            self.calls.append(("ops_query", request))
            return {"ok": True, "reply": "지난 7일 알림 3건"}

        @m.tool(name="logs_query")
        async def logs_query(request: str, name: str = "") -> dict:
            self.calls.append(("logs_query", request))
            return {"ok": True, "reply": "지난 24시간 에러 2건"}

        @m.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = "") -> dict:
            self.calls.append(("vcenter_query", request))
            return {"ok": True, "reply": "문서"}
        m.add_middleware(make_plain_middleware())
        m.add_middleware(make_flow_middleware(self.flow))
        m.add_middleware(make_middleware({"ops_query", "logs_query", "vcenter_query"}))
        self.m = m
        env = mock.patch.dict(os.environ, {"BRCM_STARTER_CHIPS": "off"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.dir.cleanup)

    def flow_rows(self):
        with open(self.flow, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]

    def test_the_tool_is_not_called_and_the_ask_is_recorded(self):
        text = call_tool(self.m, "ops_query", {"request": "다음 주 알림 이력"})
        self.assertEqual(self.calls, [])
        self.assertTrue(text.startswith("죄송합니다. '다음 주'처럼 아직 오지 않은 기간"), text)
        rows = self.flow_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["result"]["used"]["source"], "gateway future period")
        self.assertTrue(any("future period '다음 주'" in r for r in rows[0]["routes"]), rows[0]["routes"])

    def test_a_logs_question_asked_of_vcenter_is_judged_as_logs(self):
        from brcm_mcp import handover
        with mock.patch.object(handover, "pre_route", return_value=[("logs_query", "logs")]):
            text = call_tool(self.m, "vcenter_query", {"request": "내일 vCenter 에러 로그 보여줘"})
        self.assertEqual(self.calls, [])
        self.assertIn("'내일'", text)

    def test_an_english_question_is_asked_again_in_english(self):
        with mock.patch.dict(os.environ, {"BRCM_ANSWER_LANGUAGE": "on"}):
            text = call_tool(self.m, "logs_query", {"request": "show errors for next week"})
        self.assertEqual(self.calls, [])
        self.assertTrue(text.startswith("Sorry -- 'next week'") or "Sorry -- 'next week'" in text, text)

    def test_a_raw_client_gets_the_same_ask(self):
        # brcm-setup ask (tool mode) sends X-BRCM-Raw and reads the JSON: the same ask, as `reply`.
        with mock.patch("brcm_mcp.plain.wants_raw", return_value=True):
            text = call_tool(self.m, "ops_query", {"request": "내일 알림"})
        self.assertEqual(self.calls, [])
        self.assertIn("'내일'", json.loads(text)["reply"])

    def test_a_raw_client_gets_english_for_an_english_question(self):
        # plain.py sets no answer language for a raw client; the hand-over reads it from the sentence (R900r2 P2-2).
        with mock.patch("brcm_mcp.plain.wants_raw", return_value=True):
            text = call_tool(self.m, "logs_query", {"request": "show errors for next week"})
        self.assertTrue(json.loads(text)["reply"].startswith("Sorry -- 'next week'"), text)

    def test_the_turn_stays_and_the_ledger_records_the_ask(self):
        # R900r2 P2-1: the ask-again asks no product, so the product the user last read stays the one "나머지" goes to,
        # and the ledger keeps that product with the ask-again as the last answer.
        from brcm_mcp import ledger
        path = os.path.join(self.dir.name, "ledger.sqlite")
        with mock.patch.dict(os.environ, {"BRCM_LEDGER": "on", "BRCM_LEDGER_PATH": path}):
            ledger.reset()
            try:
                call_tool(self.m, "vcenter_query", {"request": "VM 목록 보여줘"})
                call_tool(self.m, "ops_query", {"request": "내일 알림 보여줘"})
                last = ledger.get().last(ledger.conversation_key() if ledger.get() else "global")
                self.assertEqual((last["tool"], last["product"], last["request"]), ("ops_query", "vcenter", "내일 알림 보여줘"))
                call_tool(self.m, "ops_query", {"request": "나머지 보여줘"})
            finally:
                ledger.reset()
        self.assertEqual(self.calls[0][0], "vcenter_query")
        self.assertEqual(self.calls[-1], ("vcenter_query", "나머지 보여줘"))
        self.assertEqual(len(self.calls), 2)

    def test_the_rest_right_after_it_says_what_it_goes_on_with(self):
        from brcm_mcp import handover
        call_tool(self.m, "vcenter_query", {"request": "VM 목록 보여줘"})
        call_tool(self.m, "ops_query", {"request": "내일 알림 보여줘"})
        self.assertTrue(call_tool(self.m, "vcenter_query", {"request": "나머지 보여줘"}).startswith(handover.FUTURE_ASIDE))
        self.assertNotIn(handover.FUTURE_ASIDE, call_tool(self.m, "vcenter_query", {"request": "호스트 목록 보여줘"}))
        self.assertNotIn(handover.FUTURE_ASIDE, call_tool(self.m, "vcenter_query", {"request": "나머지 보여줘"}))

    def test_a_long_input_and_a_continuation_are_not_judged(self):
        # Both carry a future word, so only the door check and the continuation check keep them from future_word (R900r3 P3-2).
        from brcm_mcp import handover
        self.assertIsNotNone(handover.too_long({"request": "내일 알림 " + "알림 " * 3000}))
        with mock.patch.object(handover.future, "future_word", return_value=None) as judged:
            call_tool(self.m, "ops_query", {"request": "내일 알림 " + "알림 " * 3000})
            # asks_for_rest takes only bare "나머지" sentences today; a continuation that carried a time word would still be
            # a continuation, not a new question.
            with mock.patch.object(handover, "asks_for_rest", return_value=True):
                call_tool(self.m, "ops_query", {"request": "내일 알림 나머지"})
        judged.assert_not_called()

    def test_a_gateway_route_is_judged_on_the_called_tool(self):
        # pre_route picking a gateway route (issues) is not a product tool: the sentence is judged on ops_query (R900r2 P3-1).
        from brcm_mcp import handover
        with mock.patch.object(handover, "pre_route", return_value=[("issues", "issues")]):
            text = call_tool(self.m, "ops_query", {"request": "다음 주 상태 어때?"})
        self.assertEqual(self.calls, [])
        self.assertIn("'다음 주'", text)

    def test_records_asked_of_vcenter_are_of_the_future_too(self):
        # 12-25: today's alerts and the last seven days' summary came for "다음 주", with no word of it.
        for q in ("다음 주 알림 보여줘", "내일 주요 이슈 정리해줘", "다음 주 주요 이슈 정리해줘", "다음 달 에러 로그",
                  "ks-sddc9-mgr.rainbow.lab 다음 주 주요 이슈 정리해줘", "다음 주 ks-sddc9-mgr.rainbow.lab 의 주요 이슈 정리해줘"):
            with self.subTest(sentence=q):
                self.assertIn("아직 오지 않은 기간", call_tool(self.m, "vcenter_query", {"request": q}))
        self.assertIn("아직 오지 않은 기간", call_tool(self.m, "ops_query", {"request": "다음 주 주요 이슈 정리해줘"}))
        self.assertEqual(self.calls, [])
        for q in ("다음 주요 알림 보여줘", "내일 VM 목록 보여줘", "다음 달 인증서 만료", "내일 보고할 주요 이슈 문서"):
            with self.subTest(sentence=q):
                self.assertNotIn("아직 오지 않은", call_tool(self.m, "vcenter_query", {"request": q}))

    def test_past_periods_and_plans_reach_the_tool(self):
        self.assertEqual(call_tool(self.m, "ops_query", {"request": "지난주 알림 이력"}), "지난 7일 알림 3건")
        self.assertEqual(call_tool(self.m, "ops_query", {"request": "내일 보고할 알림 정리해줘"}), "지난 7일 알림 3건")
        self.assertEqual(call_tool(self.m, "vcenter_query", {"request": "다음 주 패치 일정 문서"}), "문서")
        self.assertEqual([t for t, _ in self.calls], ["ops_query", "ops_query", "vcenter_query"])


if __name__ == "__main__":
    unittest.main()
