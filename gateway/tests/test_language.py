"""Answer in the language the user asked in (admin decision 2026-12-01, roadmap #654): language.py, plain.py."""
import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from brcm_mcp import language  # noqa: E402


class TestAskedIn(unittest.TestCase):
    def test_english_words_are_english(self):
        for q in ("show the rest", "how many VMs are powered off?", "esx08 cpu usage last 24 hours",
                  "Why is web-vs slow?", "list datastores", "What is vSAN ESA?",
                  "The content ID of the parent virtual disk does not match"):
            with self.subTest(q=q):
                self.assertEqual(language.asked_in(q), "en")

    def test_any_hangul_is_korean_mixed_sentences_too(self):
        for q in ("나머지 보여줘", "esx08 CPU 사용률 trend", "show me 호스트 목록", "VM 목록", "ㅇㅇ", "ks-mgmt-cl01 상태"):
            with self.subTest(q=q):
                self.assertEqual(language.asked_in(q), "ko")

    def test_names_numbers_and_shorthand_alone_keep_the_default(self):
        # A Korean user's shorthand as often as an English one: no English word, no switch.
        for q in ("", "esx08", "esx08 cpu", "ks-mgmt-cl01 VM", "10.0.1.5", "#852", "KB 318352", "db-01 vsan",
                  "esx08.rainbow.lab", "vmk0 MTU", None, "漢字"):
            with self.subTest(q=q):
                self.assertEqual(language.asked_in(q), "ko")

    def test_the_switch_turns_it_off(self):
        with mock.patch.dict(os.environ, {"BRCM_ANSWER_LANGUAGE": "ko"}):
            self.assertFalse(language.enabled())
        with mock.patch.dict(os.environ, {"BRCM_ANSWER_LANGUAGE": "auto"}):
            self.assertTrue(language.enabled())

    def test_the_line_stays_short_it_rides_on_an_answer_already_fitted_to_the_cap(self):
        # Rule 4 (response cap): the products fit `reply` to the cap; this line is added on top of it.
        self.assertLessEqual(len(language.ENGLISH_LINE) + 2, 150)

    def test_marking_is_idempotent_and_changes_nothing_below_the_line(self):
        # Review P1 on #874: an English heading hid the chips -- the Open WebUI pipe finds them by the Korean one.
        text = "VM 3개입니다.\n\n이어서 물어볼 만한 것:\n- 나머지 보여줘"
        once = language.for_english(text)
        self.assertEqual(once, language.ENGLISH_LINE + "\n\n" + text)
        self.assertEqual(language.for_english(once), once)

    def test_the_pipe_still_finds_the_chips_of_an_english_answer(self):
        import re
        root = os.path.join(os.path.dirname(__file__), "..", "..")
        here = os.path.join(root, "release", "public")
        # The public snapshot has the overlay's files at its root.
        pipe = open(os.path.join(here if os.path.isdir(here) else root, "openwebui", "pais_multi_agent_pipe.py"),
                    encoding="utf-8").read()
        self.assertIn("이어서 물어볼 만한 것", pipe)       # the heading the pipe reads is the one kept
        self.assertTrue(re.search(r"이어서 물어볼 만한 것:\n- ", language.for_english("x\n\n이어서 물어볼 만한 것:\n- a")))


class TestSentencesThatFollowTheTurnBefore(unittest.TestCase):
    def setUp(self):
        language._last.update(lang="ko", at=0.0)

    def test_a_continuation_keeps_the_language_of_the_answer_it_continues(self):
        # Review P2-a on #874: the instructions send "show the rest" as request="나머지 보여줘".
        self.assertEqual(language.answer_language("how many vms are off"), "en")
        for q in ("나머지 보여줘", "더 보여줘", "계속", "나머지 다 보여줘"):
            with self.subTest(q=q):
                self.assertEqual(language.answer_language(q), "en")
        self.assertEqual(language.answer_language("VM 목록"), "ko")
        self.assertEqual(language.answer_language("나머지 보여줘"), "ko")

    def test_a_pasted_error_text_alone_follows_the_turn_before_korean_by_default(self):
        # Review P2-c on #874: Korean operators paste English errors alone; that is not a vote for English.
        errors = ("The content ID of the parent virtual disk does not match", "Host is not responding",
                  "Cannot complete login due to an incorrect user name or password.",
                  "A general system error occurred: vix error codes = (1, 0).")
        for q in errors:
            with self.subTest(q=q, before="none"):
                language._last.update(lang="ko", at=0.0)
                self.assertEqual(language.answer_language(q), "ko")
        language.answer_language("show the host list")
        for q in errors:
            with self.subTest(q=q, before="en"):
                self.assertEqual(language.answer_language(q), "en")

    def test_an_english_symptom_with_an_error_word_is_english(self):
        # Review round 2 on #874: an English user's first sentence is usually a symptom, with "error"/"failed" in it.
        for q in ("errors on esx08 in the last hour", "esx08 errors last 30 minutes", "backup job failed last night",
                  "vMotion failed between esx08 and esx09 after upgrade", "esx08 not responding since yesterday",
                  "DFW rule denied traffic to web01", "upgrade failed at precheck stage, root cause",
                  "certificate invalid on vcenter", "Failed to connect to host esx08"):
            with self.subTest(q=q):
                language._last.update(lang="ko", at=0.0)
                self.assertEqual(language.answer_language(q), "en")

    def test_a_pasted_error_with_its_own_please_tail_is_still_pasted(self):
        for q in ("Cannot complete the operation. Please check the logs for details.",
                  "The operation failed. Check the vpxd log for more information.",
                  "An error occurred while communicating with the remote host. Please contact your administrator."):
            with self.subTest(q=q):
                language._last.update(lang="ko", at=0.0)
                self.assertEqual(language.answer_language(q), "ko")

    def test_an_error_asked_about_is_a_question_in_its_language(self):
        for q in ("why does esx08 show Host is not responding?", "how do I fix Cannot complete login",
                  "what does vix error code 1 mean"):
            with self.subTest(q=q):
                self.assertEqual(language.answer_language(q), "en")

    def test_a_fragment_of_product_words_follows_the_turn_before(self):
        # Review P3-a on #874: "DRS", "esx08 memory", "VM snapshot" -- a Korean operator's shorthand as often as not.
        fragments = ("DRS", "SDDC Manager", "esx08 memory", "VM snapshot", "vsan status", "certificate expiry")
        for q in fragments:
            with self.subTest(q=q, before="none"):
                language._last.update(lang="ko", at=0.0)
                self.assertEqual(language.answer_language(q), "ko")
        language.answer_language("show the host list")
        for q in fragments:
            with self.subTest(q=q, before="en"):
                self.assertEqual(language.answer_language(q), "en")
        for q in ("delete this vm", "alarms on esx08", "summarize KB 318373", "list vms"):
            with self.subTest(q=q, sentence=True):
                language._last.update(lang="ko", at=0.0)
                self.assertEqual(language.answer_language(q), "en")

    def test_the_memory_ends(self):
        language.answer_language("show the host list")
        language._last["at"] -= language.FOLLOW_SECONDS + 1
        self.assertEqual(language.answer_language("나머지 보여줘"), "ko")


class TestAKoreanChipOfAnEnglishAnswer(unittest.TestCase):
    """Phase 2 (admin 12-01): the chips stay Korean (they are sentences the products route), so one pressed under an
    English answer is that English user's question and is answered in English."""

    def setUp(self):
        language._last.update(lang="ko", at=0.0)
        language._offered.update(chips=frozenset(), at=0.0)

    def test_a_pressed_chip_is_english_and_only_within_the_window(self):
        language.answer_language("show the vm list")
        language.offer(["나머지 보여줘", "esx08 CPU 사용률 추이 보여줘"])
        self.assertEqual(language.answer_language("esx08 CPU 사용률 추이 보여줘"), "en")
        self.assertEqual(language.answer_language(" esx08  CPU 사용률 추이 보여줘? "), "en")     # spacing, a question mark
        self.assertEqual(language.answer_language("esx08 메모리 보여줘"), "ko")        # typed in Korean: Korean
        language._offered["at"] -= language.FOLLOW_SECONDS + 1
        self.assertEqual(language.answer_language("esx08 CPU 사용률 추이 보여줘"), "ko")

    def test_the_gateway_line_follows_the_answer_language(self):
        from brcm_mcp import infraline
        token = language.set_current("en")
        try:
            self.assertEqual(infraline.lead("ks-sddc9", ["VCF 9.x", "mgmt 도메인 vCenter ks-vcs9"]),
                             "Read from **ks-sddc9** (VCF 9.x, mgmt domain, vCenter ks-vcs9). ")
            self.assertEqual(infraline.lead("ks-vcs7", ["레거시 vCenter"]), "Read from **ks-vcs7** (legacy vCenter). ")
            from brcm_mcp import infra
            self.assertNotRegex(infraline.lead("ks-vcs8", [f"vCenter 8.0 {infra.UNSURE_KIND}"]), "[가-힣]")   # #887 P3-3
            said = infraline.guide(["ks-vcs7", "ks-vcs8", "a", "b"], "데이터스토어 목록 보여줘", mounted="ks-sddc9")
            self.assertNotRegex(said, "[가-힣]{2,}\\s*(?:처럼|물어|이름|답입니다|등록)")
            self.assertIn('"ks-vcs7 데이터스토어 목록 보여줘"', said)                 # the question, a chip, stays as asked
            self.assertIn("and 1 more", said)
        finally:
            language._current.reset(token)
        self.assertIn("에서 조회한 결과입니다", infraline.lead("ks-sddc9", ["VCF 9.x"]))   # Korean as on main


class TestThePlainLayerMarksEnglishQuestions(unittest.TestCase):
    def setUp(self):
        language._last.update(lang="ko", at=0.0)
        language._offered.update(chips=frozenset(), at=0.0)

    def test_the_chips_of_an_english_answer_pressed_are_answered_in_english(self):
        self.call("ops_query", "how many vms")
        self.assertTrue(self.call("ops_query", "나머지 보여줘").startswith(language.ENGLISH_MARK))
        self.assertFalse(self.call("ops_query", "VM 몇 개야").startswith(language.ENGLISH_MARK))
        # After a Korean answer the same chip is a Korean user's: Korean (nothing is remembered from the English one).
        self.assertFalse(self.call("ops_query", "나머지 보여줘").startswith(language.ENGLISH_MARK))

    def test_the_chips_in_a_vcenter_note_block_are_remembered_and_a_chipless_answer_forgets(self):
        # #887 P3-4: vCenter's lean server writes its chips into `note` (finished block), not only `next`.
        from brcm_mcp import plain
        mw = plain.make_plain_middleware()

        class Msg:
            name = "vcenter_query"
            def __init__(self, request):
                self.arguments = {"request": request}

        class Ctx:
            def __init__(self, request):
                self.message = Msg(request)

        def answer(structured):
            async def nxt(_):
                from fastmcp.tools.tool import ToolResult
                from mcp.types import TextContent
                return ToolResult(content=[TextContent(type="text", text="x")], structured_content=structured)
            return nxt
        note = "Write these lines exactly as written:\n" + plain.NEXT_TITLE + "\n- esx08 상세 정보 보여줘"
        with mock.patch.object(plain, "wants_raw", lambda: False):
            asyncio.run(mw.on_call_tool(Ctx("show the hosts"), answer({"ok": True, "reply": "호스트 3대", "note": note})))
            self.assertTrue(language.pressed_chip("esx08 상세 정보 보여줘"))
            # An English answer with no chips (text only) leaves none pressable (#887 P3-1).
            asyncio.run(mw.on_call_tool(Ctx("any errors on esx08"), answer(None)))
        self.assertFalse(language.pressed_chip("esx08 상세 정보 보여줘"))

    def test_the_gateway_lines_inside_the_call_see_the_language(self):
        from brcm_mcp import plain
        mw = plain.make_plain_middleware()
        seen = []

        class Msg:
            name = "ops_query"
            def __init__(self, request):
                self.arguments = {"request": request}

        class Ctx:
            def __init__(self, request):
                self.message = Msg(request)

        async def nxt(_):
            from fastmcp.tools.tool import ToolResult
            from mcp.types import TextContent
            seen.append(language.current())
            return ToolResult(content=[TextContent(type="text", text="x")], structured_content=None)
        with mock.patch.object(plain, "wants_raw", lambda: False):
            asyncio.run(mw.on_call_tool(Ctx("show the hosts"), nxt))
            asyncio.run(mw.on_call_tool(Ctx("호스트 보여줘"), nxt))
        self.assertEqual(seen, ["en", "ko"])
        self.assertEqual(language.current(), "ko")                               # reset after the call

    def server(self):
        from fastmcp import FastMCP
        from brcm_mcp.plain import make_plain_middleware
        m = FastMCP("t")

        @m.tool(name="ops_query")
        async def ops_query(request: str) -> dict:
            if "fail" in request:
                return {"error": "no_match", "suggested_reply": "모르는 질문입니다."}
            if "table" in request:
                return {"ok": True, "headline": "VM 3개", "rows": [{"이름": "a"}]}
            return {"ok": True, "reply": "VM 3개입니다.", "next": ["나머지 보여줘"]}

        @m.tool(name="logs_query")
        async def logs_query(request: str) -> str:
            return "로그 0줄"
        m.add_middleware(make_plain_middleware())
        return m

    def call(self, tool, request):
        from fastmcp import Client
        from brcm_mcp import plain

        async def _call():
            async with Client(self.server()) as c:
                r = await c.call_tool(tool, {"request": request}, raise_on_error=False)
                return r.content[0].text
        with mock.patch.object(plain, "wants_raw", lambda: False):
            return asyncio.run(_call())

    def test_a_finished_answer_to_an_english_question_carries_the_line_and_nothing_else_changes(self):
        text = self.call("ops_query", "how many vms")
        self.assertEqual(text, language.ENGLISH_LINE + "\n\nVM 3개입니다.\n\n이어서 물어볼 만한 것:\n- 나머지 보여줘")

    def test_a_korean_or_mixed_question_is_answered_as_before(self):
        for q in ("VM 몇 개야", "vm count 알려줘"):
            with self.subTest(q=q):
                self.assertEqual(self.call("ops_query", q), "VM 3개입니다.\n\n이어서 물어볼 만한 것:\n- 나머지 보여줘")

    def test_a_json_answer_carries_the_line_as_its_first_key(self):
        text = self.call("ops_query", "show the table")
        self.assertTrue(text.lstrip("{\n ").startswith('"answer_language"'), text)
        self.assertIn('"headline"', text)
        self.assertNotIn("answer_language", self.call("ops_query", "table 보여줘"))

    def test_a_result_with_no_structured_content_is_marked_too(self):
        # Review P3-c: the text-only branch, reached through the middleware itself.
        from fastmcp.tools.tool import ToolResult
        from mcp.types import TextContent
        from brcm_mcp import plain
        mw = plain.make_plain_middleware()

        class Msg:
            name = "logs_query"
            def __init__(self, request):
                self.arguments = {"request": request}

        class Ctx:
            def __init__(self, request):
                self.message = Msg(request)

        async def nxt(_):
            return ToolResult(content=[TextContent(type="text", text="로그 0줄")], structured_content=None)
        with mock.patch.object(plain, "wants_raw", lambda: False):
            en = asyncio.run(mw.on_call_tool(Ctx("any errors on esx08 today?"), nxt))
            ko = asyncio.run(mw.on_call_tool(Ctx("esx08 오류"), nxt))
        self.assertEqual(en.content[0].text, language.ENGLISH_LINE + "\n\n로그 0줄")
        self.assertEqual(ko.content[0].text, "로그 0줄")

    def test_a_failure_and_a_raw_client(self):
        from brcm_mcp import plain
        self.assertTrue(self.call("ops_query", "fail please").startswith(language.ENGLISH_LINE))
        with mock.patch.object(plain, "wants_raw", lambda: True):
            from fastmcp import Client

            async def _raw():
                async with Client(self.server()) as c:
                    return (await c.call_tool("ops_query", {"request": "how many vms"})).structured_content
            self.assertNotIn("answer_language", asyncio.run(_raw()))      # test clients read the JSON as on main

    def test_a_text_only_answer_is_marked_too(self):
        self.assertTrue(self.call("logs_query", "any errors on esx08").startswith(language.ENGLISH_MARK))
        self.assertEqual(self.call("logs_query", "esx08 오류"), "\"로그 0줄\"")   # as on main (a str result is JSON text)

    def test_off_means_every_answer_as_before(self):
        with mock.patch.dict(os.environ, {"BRCM_ANSWER_LANGUAGE": "ko"}):
            self.assertNotIn(language.ENGLISH_MARK, self.call("ops_query", "how many vms"))


if __name__ == "__main__":
    unittest.main()
