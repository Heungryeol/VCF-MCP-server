"""#768 G-66: a continuation the gateway had already taken from one product to the other came back to the model as the
second product's redirect to the very tool the model had called ("call nsx_query ONCE with 나머지 보여줘" under an
nsx_query call). Called again, the gateway routed it the same way and got the same note: a loop, and a breach of one
question, one call. vCenter's and NSX's real product code answer here (vCenter on its demo SDK shapes, NSX on its demo
manager), with Operations and Logs as in test_incident, behind the hand-over -- and behind the plain layer as on 159.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first (#659 G-33, R677-2)
from _caches import forget_tool_caches  # noqa: E402 - fastmcp's tool caches kept every lab built (#1118)
import json  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

import test_incident as TI  # noqa: E402
import test_state_fine as SF  # noqa: E402

from brcm_mcp import handover  # noqa: E402

TOOLS = ("vcenter_query", "nsx_query", "ops_query", "logs_query")
NO_MORE = "이어서 보여줄 내용이 없습니다. 이전 답이 완결됐거나 세션이 바뀌었습니다. 질문을 다시 해 주세요."


def reached(tool, other):
    """The calls a continuation with nothing to go on with ends in. Asked of nsx_query where NSX's groups are read from
    the ledger (the default since the admin's decision 3 on #1083), NSX's "nothing" is the answer and vCenter is not asked
    (the guard of #1091); with BRCM_LEDGER_FOLLOW_GROUPS=nsx.none it is handed on, as on main. One answer either way."""
    nsx_reads = any(g in handover.ledger.follow_groups() for g in handover.ledger.READ_GROUPS_NAMED)
    return [tool] if tool == "nsx_query" and nsx_reads else [tool, other]


class Lab:
    """The four products' real code behind the hand-over (and, with `plain`, the plain-text layer outside it)."""

    def __init__(self, plain=False):
        import asyncio
        from fastmcp import FastMCP
        forget_tool_caches()  # fastmcp's tool caches kept every lab built (#1118, _caches.py)
        from vcenter_mcp.tools import slim_result as vc_slim, next_into_note
        from nsx_mcp.tools import slim_result as nsx_slim
        from product_mcp import paging
        self.calls = []
        calls = self.calls
        vc_svc = TI.VC_DEMO.build(2800)
        vc_svc.vim = TI.NotRespondingVim()
        ops_svc = TI.OPS_T.service(TI.OpsFake(), cap=2800)
        logs_svc = TI.TL.service(client=TI.logs_client(), cap=2800)
        nsx_svc = SF.nsx_demo().build(cap=2800)
        paging.clear()
        # Logs keeps its last plain view per process too (logs_mcp.service._BROWSE), not per service: a lab built after a
        # gateway test that listed logs answered logs_query "나머지 보여줘" with that test's list ("15줄 중 11~15번째",
        # then "이미 마지막 줄까지") -- test_cover_dropped_paths failed nine cells only when run with other modules
        # (#953 C-19). A new lab starts as a fresh process does, with neither page kept.
        sys.modules[type(logs_svc).__module__]._BROWSE.clear()
        vc_m, nsx_m, ops_m, logs_m = FastMCP("vc"), FastMCP("nsx"), FastMCP("ops"), FastMCP("logs")

        @vc_m.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append("vcenter_query")
            # As the vCenter lean server ends a result (MCP_LEAN_TOOLS on 159).
            return next_into_note(vc_slim(await vc_svc.query(request=request, name=name, limit=15)), 2800)

        @nsx_m.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            calls.append("nsx_query")
            return nsx_slim(await nsx_svc.query(request=request, name=name, limit=15))

        @ops_m.tool(name="ops_query")
        async def ops_query(request: str, name: str = ""):
            calls.append("ops_query")
            return await ops_svc.query(request=request, name=name or "", select="", limit=15, sort="", top=0)

        @logs_m.tool(name="logs_query")
        async def logs_query(request: str, name: str = ""):
            calls.append("logs_query")
            return await logs_svc.query(request, name=name)

        self.parent = FastMCP("brcm")
        for m in (vc_m, nsx_m, ops_m, logs_m):
            self.parent.mount(m)
        if plain:
            from brcm_mcp.plain import make_plain_middleware
            self.parent.add_middleware(make_plain_middleware())
        self.parent.add_middleware(handover.make_middleware(set(TOOLS)))
        self._run = asyncio.run

    def text(self, tool, request):
        from fastmcp import Client

        async def _call():
            async with Client(self.parent) as client:
                result = await client.call_tool(tool, {"request": request}, raise_on_error=False)
                return "".join(getattr(c, "text", "") for c in result.content)
        return self._run(_call())

    def ask(self, tool, request):
        return json.loads(self.text(tool, request))

    def asked(self, tool, request):
        """(the answer, the product tools this one call reached)."""
        before = len(self.calls)
        out = self.ask(tool, request)
        return out, self.calls[before:]


class TestARedirectBackToTheCallerIsTheEnd(unittest.TestCase):

    def test_nothing_answered_yet(self):
        # nsx_query -> NSX has nothing -> post_route to vCenter -> vCenter has nothing and names nsx_query.
        for tool, other in (("nsx_query", "vcenter_query"), ("vcenter_query", "nsx_query")):
            for rest in ("나머지 보여줘", "다음", "더 보여줘", "계속"):
                with self.subTest(tool=tool, rest=rest):
                    for groups in ("", "nsx.none"):
                        with mock.patch.dict(os.environ, {"BRCM_LEDGER_FOLLOW_GROUPS": groups}):
                            out, calls = Lab().asked(tool, rest)
                            self.assertEqual(calls, reached(tool, other), groups)
                            self.assertNotIn("redirect", out)
                            self.assertEqual(out["reply"], NO_MORE)
                            self.assertEqual(out["used"]["source"], "gateway-no-rest")

    def test_after_the_other_products_answer_that_had_no_more(self):
        # The 159 shape of #768 G-66: vCenter answered last, the model sent "나머지 보여줘" to nsx_query, the gateway paged
        # vCenter, and vCenter's note sent the model back to nsx_query. And vCenter's one-page alarm table, continued on
        # vcenter_query: vCenter has nothing, NSX (post_route) has nothing and names vcenter_query.
        for first, tool, reached in ((("vcenter_query", "vCenter 버전 알려줘"), "nsx_query", ["vcenter_query"]),
                                     (("vcenter_query", "트리거된 알람 보여줘"), "vcenter_query",
                                      ["vcenter_query", "nsx_query"])):
            with self.subTest(first=first, tool=tool):
                lab = Lab()
                lab.ask(*first)
                out, calls = lab.asked(tool, "나머지 보여줘")
                self.assertEqual(calls, reached)
                self.assertNotIn("redirect", out)
                self.assertEqual(out["reply"], NO_MORE)

    def test_the_plain_layer_prints_the_sentence_not_the_note(self):
        lab = Lab(plain=True)
        lab.text("vcenter_query", "vCenter 버전 알려줘")
        text = lab.text("nsx_query", "나머지 보여줘")
        self.assertNotIn("ONCE", text)
        self.assertTrue(text.startswith(NO_MORE), text[:200])


class TestEverythingElseIsMains(unittest.TestCase):

    def test_a_real_list_goes_on(self):
        lab = Lab()
        lab.ask("nsx_query", "세그먼트 목록 보여줘")
        out, calls = lab.asked("nsx_query", "나머지 보여줘")
        self.assertEqual(calls, ["nsx_query"])
        self.assertIn("16~19번째", out["headline"])
        lab = Lab()
        lab.ask("vcenter_query", "VM 목록 보여줘")
        out, calls = lab.asked("nsx_query", "나머지 보여줘")      # paged to vCenter, the list goes on
        self.assertEqual(calls, ["vcenter_query"])
        self.assertNotIn("redirect", out)
        self.assertIn("16", json.dumps(out, ensure_ascii=False))

    def test_a_redirect_to_another_tool_is_passed_on(self):
        # ops_query's continuation paged to vCenter, which names nsx_query: not the tool asked, so main's note stands.
        lab = Lab()
        lab.ask("vcenter_query", "vCenter 버전 알려줘")
        out, calls = lab.asked("ops_query", "나머지 보여줘")
        self.assertEqual(calls, ["vcenter_query"])
        self.assertEqual(out.get("redirect"), "other_tool")
        self.assertIn("nsx_query", out["note"])

    def test_only_a_continuation_is_looked_at(self):
        # A redirect to the asked tool on any other sentence is not this case: the function is not even asked.
        from unittest import mock
        with mock.patch.object(handover, "back_to_the_caller", side_effect=AssertionError("asked")):
            Lab().ask("nsx_query", "세그먼트 목록 보여줘")

    def test_the_judgement_is_the_redirects_target_against_the_tool(self):
        note = {"ok": True, "data": [], "redirect": "other_tool", "suggested_reply": "끝",
                "note": "If another tool (nsx_query) answered the previous question, call that tool ONCE"}
        self.assertEqual(handover.back_to_the_caller(note, "nsx_query")["reply"], "끝")
        for tool in ("vcenter_query", "ops_query", "logs_query", ""):
            self.assertIsNone(handover.back_to_the_caller(note, tool))
        self.assertIsNone(handover.back_to_the_caller({"ok": True, "headline": "nsx_query"}, "nsx_query"))
        bare = dict(note)
        bare.pop("suggested_reply")
        self.assertEqual(handover.back_to_the_caller(bare, "nsx_query")["reply"], handover.DROPPED_REST["reply"])
        # The module's constant is not changed by the copy.
        self.assertNotIn("redirect_to", handover.DROPPED_REST["used"])
        # What later steps read to know whose answer it was is kept: the router's copy mark, the keys under `used`.
        copied = dict(note, target="legacy/ks-vcs7", used={"source": "paging", "vm_check": {"x": "no"}})
        out = handover.back_to_the_caller(copied, "nsx_query")
        self.assertEqual(out["target"], "legacy/ks-vcs7")
        self.assertEqual(out["used"], {"source": "gateway-no-rest", "vm_check": {"x": "no"}, "redirect_to": "nsx_query"})
        self.assertNotIn("target", handover.back_to_the_caller(note, "nsx_query"))


class TestAFleetCopysNothingStaysTheCopys(unittest.TestCase):
    """Review R812-1: in a fleet the redirect that pointed back came from a legacy copy, marked by the router (`target`).
    The first fix built its answer without that mark, so the gateway took the copy's "nothing" for the mounted vCenter's:
    the "해결 방법" door of the page set aside shut (a page the user never saw came back as "(앞서 본 KB 440685 외)") and
    the next "나머지" went on with that page. The copy's mark travels on, and the steps after it are main's (R812-3).
    The default vCenter and the two legacy copies are vCenter's real code with kb/vcenter loaded, NSX its demo."""

    @classmethod
    def setUpClass(cls):
        kb = os.path.join(TI.ROOT, "kb", "vcenter")
        if not os.path.isfile(os.path.join(kb, "kb-vcf91-vcenter-20261006.tar")):
            raise unittest.SkipTest("kb/vcenter not in this checkout")
        from vcenter_mcp.kb import KnowledgeBase
        cls.KB = KnowledgeBase(source=kb).load()

    def setUp(self):
        from unittest import mock
        import test_legacy_targets as LT
        from brcm_mcp import infra, targets
        self.LT = LT
        saved = {k: os.environ.get(k) for k in LT.ENV}
        for k, v in LT.ENV.items():
            if v:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)
        infra._RELEASES.clear()

        def restore():
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            infra.configure([])
            targets.configure([])
            infra._RELEASES.clear()
        self.addCleanup(restore)
        build, kb = LT.VC_DEMO.build, self.KB

        def with_kb(*a, **k):
            svc = build(*a, **k)
            svc.kb = kb
            return svc
        patcher = mock.patch.object(LT.VC_DEMO, "build", with_kb)
        patcher.start()
        self.addCleanup(patcher.stop)

    def lab(self):
        from fastmcp import FastMCP
        from nsx_mcp.tools import slim_result
        svc = SF.nsx_demo().build(cap=2800)
        nsx = FastMCP("nsx")

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            return slim_result(await svc.query(request=request, name=name, limit=15))
        return self.LT.Lab(nsx=nsx)

    ASKED_BACK = "어떤 문제의 해결 방법인지 한 문장으로 알려 주세요"

    def test_the_page_not_shown_is_not_followed_up_after_the_copys_nothing(self):
        # The reviewer's D1 and D7. The copy's answer ends the gateway's record of the "찾지 못했습니다" answer (W-779 step 5),
        # and the mounted vCenter reads what it follows up and continues from the ledger: the page the chip's search found
        # was never shown, so the remedy is asked back -- not "(앞서 본 KB 440685 외)" -- and the rest continues nothing.
        for follow in ("해결 방법", "조치 방법 알려줘"):
            with self.subTest(follow=follow):
                lab = self.lab()
                lab.ask("vcenter_query", "VCF Operations 로그 파티션 정리 문서 찾아줘")
                lab.ask("vcenter_query", "ks-vcs7 클러스터 목록 보여줘")
                out = lab.ask("nsx_query", "나머지 보여줘")
                self.assertTrue(out["reply"].startswith("[대상(target): legacy/ks-vcs7] " + NO_MORE), out["reply"])
                self.assertEqual(out["target"], "legacy/ks-vcs7")
                self.assertNotIn("redirect", out)
                # A copy's answer gets no starting questions: they would be the mounted VCF NSX's (R812-2).
                self.assertNotIn("next", out)
                solution = lab.ask("vcenter_query", follow)
                self.assertIn(self.ASKED_BACK, solution.get("suggested_reply", ""), solution)
                self.assertNotIn("440685", json.dumps(solution, ensure_ascii=False))
                rest = lab.ask("vcenter_query", "나머지 보여줘")
                self.assertIn("이어서 보여줄 내용이 없습니다", rest.get("reply", ""), rest)
                self.assertNotIn("(이어서)", json.dumps(rest, ensure_ascii=False))

    def test_the_other_legacy_copy_too(self):
        # D6: ks-vcs8, "다음", the SDDC Manager page not shown.
        lab = self.lab()
        lab.ask("vcenter_query", "SDDC Manager 로그 파티션 정리 문서 찾아줘")
        lab.ask("vcenter_query", "ks-vcs8 호스트 목록 보여줘")
        out = lab.ask("nsx_query", "다음")
        self.assertTrue(out["reply"].startswith("[대상(target): legacy/ks-vcs8] " + NO_MORE), out["reply"])
        self.assertEqual(out["target"], "legacy/ks-vcs8")
        self.assertNotIn("next", out)
        solution = lab.ask("vcenter_query", "해결 방법")
        self.assertIn(self.ASKED_BACK, solution.get("suggested_reply", ""), solution)
        self.assertNotIn("앞서 본", json.dumps(solution, ensure_ascii=False))

    def test_with_the_follow_switched_off_the_page_not_shown_is_followed_up_again(self):
        # The price of BRCM_LEDGER_FOLLOW=off since W-779 step 5: the record ends with the copy's answer and the mounted
        # vCenter's own memory is the page the search found -- review R772-3's wrong answer, which the device taken away
        # held until vCenter answered something else. Pinned so that it is seen, not wanted (test_cover_discarded).
        from unittest import mock
        with mock.patch.dict(os.environ, {"BRCM_LEDGER_FOLLOW": "off"}):
            lab = self.lab()
            lab.ask("vcenter_query", "VCF Operations 로그 파티션 정리 문서 찾아줘")
            lab.ask("vcenter_query", "ks-vcs7 클러스터 목록 보여줘")
            lab.ask("nsx_query", "나머지 보여줘")
            solution = lab.ask("vcenter_query", "해결 방법")
        self.assertIn("앞서 본 KB 440685 외", json.dumps(solution, ensure_ascii=False))



class TestEveryContinuationShapeEndsTheLoop(unittest.TestCase):
    """#852 G-71: "호스트 나머지 보여줘", "알람 나머지 보여줘" (a noun that is not the last list's) and "나머지 다 보여줘" were
    not taken for continuations, so the redirect pointing back at the tool went out and the model's second call was the one
    cut -- two calls. The same judgement now: the redirect's target against the tool."""

    def test_noun_forms_and_all_forms_end_in_one_call(self):
        for tool, other in (("nsx_query", "vcenter_query"), ("vcenter_query", "nsx_query")):
            for rest in ("호스트 나머지 보여줘", "알람 나머지 보여줘", "나머지 다 보여줘", "남은 거 전부 보여줘",
                         "알람 목록 나머지", "show all the rest"):
                with self.subTest(tool=tool, rest=rest):
                    for groups in ("", "nsx.none"):
                        with mock.patch.dict(os.environ, {"BRCM_LEDGER_FOLLOW_GROUPS": groups}):
                            out, calls = Lab().asked(tool, rest)
                            self.assertEqual(calls, reached(tool, other), groups)
                            self.assertNotIn("redirect", out)
                            self.assertEqual(out["reply"], NO_MORE)

    def test_all_the_rest_after_a_list_is_its_next_page(self):
        lab = Lab()
        lab.ask("vcenter_query", "VM 목록 보여줘")
        out, calls = lab.asked("vcenter_query", "나머지 다 보여줘")
        self.assertEqual(calls, ["vcenter_query"])
        self.assertIn("16~30번째", out["headline"])

    def test_the_shapes(self):
        for q in ("나머지 다 보여줘", "나머지 전부", "남은 거 모두 보여주세요", "나머지도 다 알려줘", "show all the rest",
                  "호스트 나머지 보여줘", "호스트 나머지 다 보여줘", "알람 목록 나머지"):
            self.assertTrue(handover.continuation_shaped(q), q)
        # Not continuations: "all" alone, another verb, a question that only has the word in it.
        for q in ("다 보여줘", "나머지 다 지워줘", "VM 전부 보여줘", "나머지 VM 은 왜 꺼졌어?", "남은 용량 다 보여줘"):
            self.assertFalse(handover.continuation_shaped(q), q)
            self.assertEqual(handover.bare_continuation(q, "vcenter"), "", q)
        self.assertEqual(handover.bare_continuation("나머지 다 보여줘", "vcenter"), "나머지 보여줘")


class TestTheAllFormsFollowUp(unittest.TestCase):
    """R928 P3: the doubled "전부 다", a "요" end and "show me all the rest"; the noun form that continues another product's
    list; the bare form after a verdict's NSX read."""

    def test_more_all_forms_end_in_one_call(self):
        for q in ("나머지 전부 다 보여줘", "나머지 다 보여줘요", "show me all the rest"):
            with self.subTest(q=q):
                self.assertTrue(handover.continuation_shaped(q))
                self.assertEqual(handover.bare_continuation(q, "vcenter"), "나머지 보여줘")
                for groups in ("", "nsx.none"):
                    with mock.patch.dict(os.environ, {"BRCM_LEDGER_FOLLOW_GROUPS": groups}):
                        out, calls = Lab().asked("nsx_query", q)
                        self.assertEqual(calls, reached("nsx_query", "vcenter_query"), groups)
                        self.assertNotIn("redirect", out)
                        self.assertEqual(out["reply"], NO_MORE)

    def test_the_alert_noun_with_all_continues_operations_alerts(self):
        # The noun form's tail is read by _rest_tail: "알림 나머지 다 보여줘" after Operations' alerts is their next page.
        lab = Lab()
        lab.ask("ops_query", "진행 중 알림 보여줘")
        out, calls = lab.asked("vcenter_query", "알림 나머지 다 보여줘")
        self.assertEqual(calls, ["ops_query"])
        self.assertNotEqual(out.get("reply"), NO_MORE)
        self.assertNotIn("redirect", out)


if __name__ == "__main__":
    unittest.main()
