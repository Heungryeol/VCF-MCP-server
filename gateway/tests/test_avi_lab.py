"""Avi through the middleware (review R931-1 P2-3): the gateway's lab (test_issues.Lab) with avi_query mounted -- the avi
product's own code over test_check's fake controller -- so the hand-over's `avi=` flags, the verdict's shared read and
the call limit are each seen working end to end, not only the merge functions."""
import os
import sys
import dataclasses
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import _checkout  # noqa: E402,F401
sys.path.insert(0, os.path.join(_checkout.ROOT, "servers", "avi-mcp", "tests"))
import test_incident as TI  # noqa: E402
import test_issues as TS  # noqa: E402
import test_check as TC  # noqa: E402  -- servers/avi-mcp/tests: the fake Avi controller
import test_vrf as TV  # noqa: E402  -- servers/avi-mcp/tests: its VRF context rows
from fastmcp import FastMCP  # noqa: E402
from brcm_mcp import handover  # noqa: E402


class AviLab(TS.Lab):
    def __init__(self, avi_rows=None, vrf=False, **kw):
        real = TI.make_middleware
        with mock.patch.object(TI, "make_middleware", lambda names: real(set(names) | {"avi_query"})):
            super().__init__(**kw)
        # vrf: the controller also answers /api/vrfcontext (test_vrf's rows), so "Avi VRF 목록" is Avi's VRF answer and not
        # its read error.
        svc = TC.service(**({"answers": dict(TC.ANSWERS, **{"/api/vrfcontext": {"count": len(TV.VRFS), "results": TV.VRFS}})}
                            if vrf else {}))
        if avi_rows is not None:          # a lower AVI_MAX_ROWS: Avi's lists cut at it ("…외 N개는 줄였습니다.")
            svc.config = dataclasses.replace(svc.config, max_rows=avi_rows)
        m = FastMCP("avi")
        calls = self.calls

        @m.tool(name="avi_query")
        async def avi_query(request: str, name: str = ""):
            calls.append(("avi_query", request, name))
            return await svc.query(request, name=name)
        self.parent.mount(m)


def avi_calls(lab):
    return [c for c in lab.calls if c[0] == "avi_query"]


class TestThroughTheMiddleware(unittest.TestCase):
    def test_the_main_issues_carry_avi(self):
        lab = AviLab()
        out = lab.ask("ops_query", TS.THE_SENTENCE)
        self.assertIn("5. Avi 로드 밸런서", out["reply"])
        self.assertEqual(len(avi_calls(lab)), 1)

    def test_the_verdict_counts_the_same_read_once(self):
        lab = AviLab()
        out = lab.ask("ops_query", "인프라 상태 괜찮아?")
        self.assertRegex(out["reply"], r"Avi 문제 객체 \d+개")          # counted, not "읽지 못함"
        self.assertNotIn("Avi 문제 객체(", out["reply"])
        self.assertEqual(len(avi_calls(lab)), 1)

    def test_the_cause_analysis_carries_avi(self):
        lab = AviLab()
        out = lab.ask("vcenter_query", "esx11 응답없음 에러 관련 원인 분석해봐")
        self.assertIn("Avi 로드 밸런서", out["reply"])

    def test_a_vip_avi_has_not_goes_back_to_the_tool_chosen(self):
        # R931-2 P2-B: Avi's "no such service" is no answer -- the tool the model chose answers.
        lab = AviLab()
        out = lab.ask("vcenter_query", "VIP 10.0.0.99 접속 안돼요")
        tools = [c[0] for c in lab.calls]
        self.assertIn("avi_query", tools)
        self.assertEqual(tools[-1], "vcenter_query")
        self.assertNotIn("가상 서비스(이름·VIP)가 없습니다", out.get("reply", "") + str(out))

    def test_a_declined_vip_cause_takes_mains_own_route(self):
        # R931-3 P1-1: main sends "… 장애 원인" to the logs incident; after Avi's "no such service" it still does, not the
        # tool the model chose (whose alert list was no cause).
        lab = AviLab()
        lab.ask("ops_query", "VIP 10.0.0.99 접속 장애 원인 알려줘")
        tools = [c[0] for c in lab.calls]
        base = TS.Lab()
        base.ask("ops_query", "VIP 10.0.0.99 접속 장애 원인 알려줘")
        self.assertEqual(tools[0], "avi_query")
        self.assertEqual(tools[1:], [c[0] for c in base.calls])

    def test_a_vip_avi_has_is_answered_by_avi(self):
        lab = AviLab()
        out = lab.ask("vcenter_query", "VIP 10.0.0.10 접속 안돼요")
        self.assertIn("점검", out.get("reply", ""))
        self.assertEqual([c[0] for c in lab.calls][-1], "avi_query")

    def test_without_avi_nothing_of_it(self):
        lab = TS.Lab()
        out = lab.ask("ops_query", TS.THE_SENTENCE)
        self.assertNotIn("Avi", out["reply"])


class TestReview931Round4(unittest.TestCase):
    """R931-4 P2-1: Avi declines, the chosen tool answers with an error -- Avi's refusal is no answer the user saw, so the
    next "나머지 보여줘" does not continue Avi's list (it goes where main sends it)."""

    def follow(self, lab, tool):
        lab.ask(tool, "db-vs 가상 서비스 접속 안 돼", name="db-vs")
        start = len(lab.calls)
        lab.ask(tool, "나머지 보여줘")
        return [c[0] for c in lab.calls[start:]]

    def test_declined_then_an_error_then_the_rest(self):
        for tool in ("vcenter_query", "ops_query"):
            with self.subTest(tool=tool):
                lab, base = AviLab(), TS.Lab()
                self.assertNotIn("avi_query", self.follow(lab, tool))
                self.assertEqual(self.follow(lab := AviLab(), tool), self.follow(base, tool))

    def test_the_list_before_the_decline_still_continues(self):
        # R935-1 P3-2: the product restored is the one before the question, not None -- "나머지" asked of the other tool
        # goes on with the list the user saw before Avi declined, as it does without Avi.
        for first, first_tool, rest_tool in (("VM 목록 보여줘", "vcenter_query", "ops_query"),
                                            ("알림 보여줘", "ops_query", "vcenter_query")):
            with self.subTest(first=first):
                seen = []
                for lab in (AviLab(), TS.Lab()):
                    lab.ask(first_tool, first)
                    lab.ask(first_tool, "db-vs 가상 서비스 접속 안 돼", name="db-vs")
                    start = len(lab.calls)
                    out = lab.ask(rest_tool, "나머지 보여줘")
                    seen.append(([c[0] for c in lab.calls[start:]], out.get("reply", "")[:200]))
                self.assertEqual(seen[0], seen[1])
                self.assertNotIn("avi_query", seen[0][0])

    def test_an_answered_avi_check_is_avis_answer(self):
        lab = AviLab()
        lab.ask("vcenter_query", "VIP 10.0.0.10 접속 안돼요")
        self.assertEqual([c[0] for c in lab.calls][-1], "avi_query")


# Written out, not read off handover: these are the words the user is told.
CHECK_NO_REST = "이어서 보여줄 내용이 없습니다 — 직전 답은 Avi 점검 결과로, 이어서 볼 쪽이 없는 답입니다."
VS_LIST = "Avi 가상 서비스 2개"


class TestTheRestAfterAnAnsweredCheck(unittest.TestCase):
    """#959 A-03 (from the #935 review): Avi answered the check and the user's next "나머지 보여줘" -- routed to Avi, the
    product that answered last -- was Avi's virtual-service list, a table the user never saw. A check is no list and Avi
    pages on nothing, so there is nothing to continue."""

    CHECKS = (("vcenter_query", "VIP 10.0.0.10 접속 안돼요", ""), ("avi_query", "VIP 10.0.0.11 접속 안 돼", ""),
              ("avi_query", "web-vs 점검해줘", "web-vs"))

    def after_check(self, check, tool, said, before=None):
        lab = AviLab()
        if before:
            lab.ask(*before)
        first = lab.ask(check[0], check[1], **({"name": check[2]} if check[2] else {}))
        self.assertIn("점검", first["reply"].split("\n")[0])
        start = len(lab.calls)
        return lab, lab.ask(tool, said), lab.calls[start:]

    def test_the_bare_rest_from_every_tool_is_nothing_to_continue(self):
        for check in self.CHECKS:
            for tool in ("avi_query", "vcenter_query", "nsx_query", "ops_query", "logs_query"):
                for said in ("나머지 보여줘", "나머지", "나머지는?", "더 보여줘", "나머지 다 보여줘"):
                    with self.subTest(check=check[1], tool=tool, said=said):
                        _lab, out, calls = self.after_check(check, tool, said)
                        self.assertEqual(out["reply"], CHECK_NO_REST)
                        self.assertEqual(calls, [])
                        self.assertNotIn(VS_LIST, str(out))

    def test_the_rest_said_to_avi_in_the_shapes_it_would_read_as_its_list(self):
        # Asked of avi_query these reach Avi as they came and Avi answers its service list: that answer is set aside
        # (#1126 QA r1 P2-1 -- judged by Avi's answer, so the one Avi call is made and nothing else).
        for said in ("나머지 서버 보여줘", "남은 거 보여줘", "남은 서버 보여줘"):
            with self.subTest(said=said):
                _lab, out, calls = self.after_check(self.CHECKS[0], "avi_query", said)
                self.assertEqual(out["reply"], CHECK_NO_REST)
                self.assertEqual(calls, [("avi_query", said, "")])
        # The bare one with a polite or asking end is asked as the bare one (_REST_SAID): the same answer, Avi not asked.
        for said in ("나머지 보여줘요", "나머지 보여줄래?", "나머지만 보여줘"):
            with self.subTest(said=said, asked="as the bare one"):
                _lab, out, calls = self.after_check(self.CHECKS[0], "avi_query", said)
                self.assertEqual(out["reply"], CHECK_NO_REST)
                self.assertEqual(calls, [])

    def test_a_list_seen_before_the_check_does_not_come_back(self):
        # The check was the last answer: the VM list before it is not what "나머지" continues (nor an unseen VS list).
        _lab, out, calls = self.after_check(self.CHECKS[0], "vcenter_query", "나머지 보여줘",
                                            before=("vcenter_query", "VM 목록 보여줘"))
        self.assertEqual(out["reply"], CHECK_NO_REST)
        self.assertEqual(calls, [])

    def test_what_stays_as_it_was(self):
        # The service list's own "나머지" is Avi's list again, as on main.
        lab = AviLab()
        lab.ask("avi_query", "Avi 가상 서비스 목록 보여줘")
        out = lab.ask("vcenter_query", "나머지 보여줘")
        self.assertIn(VS_LIST, out["reply"])
        self.assertEqual(avi_calls(lab)[-1][1], "나머지 보여줘")
        # ... also after a check: Avi's other answer ends the check's hold.
        lab, _out, _calls = self.after_check(self.CHECKS[0], "avi_query", "Avi 가상 서비스 목록 보여줘")
        self.assertIn(VS_LIST, lab.ask("vcenter_query", "나머지 보여줘")["reply"])
        # Another answer after the check ends it: the VM list goes on.
        lab, _out, _calls = self.after_check(self.CHECKS[0], "vcenter_query", "VM 목록 보여줘")
        self.assertIn("16~30번째", str(lab.ask("vcenter_query", "나머지 보여줘").get("headline")))
        # Avi's members table after the check is the members table's (#1107): its last row shown, no more servers.
        lab, out, _calls = self.after_check(self.CHECKS[0], "avi_query", "Avi 풀 멤버 상태 보여줘")
        self.assertEqual(out.get("kind"), "members")
        self.assertTrue(lab.ask("vcenter_query", "나머지 보여줘")["reply"].startswith("이어서 보여줄 서버가 없습니다"))
        # A table named before the continuation is a question Avi answers from its start.
        _lab, out, calls = self.after_check(self.CHECKS[0], "avi_query", "멤버 나머지 보여줘")
        self.assertEqual(out.get("kind"), "members")
        self.assertEqual(calls[0][:2], ("avi_query", "멤버 나머지 보여줘"))      # then vCenter for its VM column
        # A new question after the check is asked as said.
        _lab, out, calls = self.after_check(self.CHECKS[0], "avi_query", "Avi 알림 보여줘")
        self.assertEqual([c[0] for c in calls], ["avi_query"])
        self.assertNotEqual(out.get("reply"), CHECK_NO_REST)

    def test_a_declined_check_is_not_held(self):
        # Avi's "no such service" handed to the chosen tool (R931-4) leaves Avi's answer unseen: main's route, not this.
        lab = AviLab()
        lab.ask("vcenter_query", "VM 목록 보여줘")
        lab.ask("vcenter_query", "db-vs 가상 서비스 접속 안 돼", name="db-vs")
        out = lab.ask("ops_query", "나머지 보여줘")
        self.assertNotEqual(out.get("reply"), CHECK_NO_REST)



def no_rest(said):
    return f"이어서 보여줄 내용이 없습니다 — 직전 답은 {said}, 이어서 볼 쪽이 없는 답입니다."


class TestTheRestAfterAnyAviAnswerButItsServiceList(unittest.TestCase):
    """#959 A-03, the shape and not the check alone (main's note on the first round): after Avi's problem summary, its pool,
    service engine or alert list, or its out-of-scope note, "나머지 보여줘" reached Avi bare as well and Avi answered its
    virtual-service list. Only after that list is the bare continuation Avi's own (its list again, as on main)."""

    # (question, Avi's kind, how the answer is named to the user)
    KINDS = (("VIP 10.0.0.10 접속 안돼요", "check", "Avi 점검 결과로"),
             ("Avi 문제 요약해줘", "summary", "Avi 문제 요약으로"),
             ("Avi 풀 목록 보여줘", "pool", "Avi 풀 목록으로"),
             ("Avi 서비스 엔진 상태 보여줘", "serviceengine", "Avi 서비스 엔진 목록으로"),
             ("Avi 알림 보여줘", "alert", "Avi 알림 목록으로"),
             ("Avi 인증서 만료 알려줘", "out_of_scope", "Avi 범위 밖 안내로"))

    def test_every_kind_from_every_tool_is_nothing_to_continue(self):
        for asked, kind, said in self.KINDS:
            for tool in ("avi_query", "vcenter_query", "nsx_query", "ops_query", "logs_query"):
                for rest in ("나머지 보여줘", "나머지", "더 보여줘", "나머지 다 보여줘"):
                    with self.subTest(kind=kind, tool=tool, rest=rest):
                        lab = AviLab()
                        first = lab.ask("avi_query", asked)
                        self.assertEqual(first.get("kind"), kind)
                        start = len(lab.calls)
                        out = lab.ask(tool, rest)
                        self.assertEqual(out["reply"], no_rest(said))
                        self.assertEqual(lab.calls[start:], [])
                        self.assertEqual(out["next"], ["Avi 가상 서비스 목록 보여줘", "Avi 알림 보여줘"])

    def test_the_shapes_said_to_avi_after_every_kind(self):
        for asked, kind, said in self.KINDS:
            for rest in ("나머지 보여줘요", "나머지 서버 보여줘"):
                with self.subTest(kind=kind, rest=rest):
                    lab = AviLab()
                    lab.ask("avi_query", asked)
                    self.assertEqual(lab.ask("avi_query", rest)["reply"], no_rest(said))

    def test_a_kind_not_named_is_still_avis_answer(self):
        # A kind Avi adds later is said generally, not let through to the service list.
        self.assertEqual(handover.avi_no_rest("gslb")["reply"], no_rest("Avi 의 답으로"))
        self.assertEqual(handover.avi_no_rest("")["reply"], no_rest("Avi 의 답으로"))

    def test_the_service_list_and_the_members_table_stay(self):
        for tool in ("avi_query", "vcenter_query", "ops_query"):
            with self.subTest(tool=tool):
                lab = AviLab()
                lab.ask("avi_query", "Avi 가상 서비스 목록 보여줘")
                self.assertIn(VS_LIST, lab.ask(tool, "나머지 보여줘")["reply"])
                lab = AviLab()
                self.assertEqual(lab.ask("avi_query", "Avi 풀 멤버 상태 보여줘").get("kind"), "members")
                self.assertTrue(lab.ask(tool, "나머지 보여줘")["reply"].startswith("이어서 보여줄 서버가 없습니다"))
        # Each kind's hold ends with the next answer: the service list after the pool list goes on as Avi's own.
        lab = AviLab()
        lab.ask("avi_query", "Avi 풀 목록 보여줘")
        lab.ask("avi_query", "Avi 가상 서비스 목록 보여줘")
        self.assertIn(VS_LIST, lab.ask("vcenter_query", "나머지 보여줘")["reply"])
        # A check Avi declined, answered by the tool chosen (R931-4), leaves the answer before it the last one.
        for first, wanted in (("Avi 풀 목록 보여줘", no_rest("Avi 풀 목록으로")), ("Avi 가상 서비스 목록 보여줘", VS_LIST)):
            for tool in ("vcenter_query", "ops_query"):
                with self.subTest(first=first, tool=tool):
                    lab = AviLab()
                    lab.ask("avi_query", first)
                    lab.ask(tool, "db-vs 가상 서비스 접속 안 돼", name="db-vs")
                    self.assertIn(wanted, lab.ask(tool, "나머지 보여줘")["reply"])
        # ... and the list of another product after it goes on as that product's.
        lab = AviLab()
        lab.ask("avi_query", "Avi 알림 보여줘")
        lab.ask("vcenter_query", "VM 목록 보여줘")
        self.assertIn("16~30번째", str(lab.ask("vcenter_query", "나머지 보여줘").get("headline")))


MEMBERS_HEAD = "Avi 풀 2개의 서버 3대"


class TestTheRestJudgedByAvisAnswer(unittest.TestCase):
    """#1126 QA r1: the first fix read the shapes "나머지 서버 보여줘"·"남은 멤버 보여줘" (#1107's _AVI_REST_NAMED) as "Avi will
    list its virtual services" and stopped them before Avi -- but Avi answers the members words with its members table,
    which main showed (P2-1, 23 sentences of the QA corpus). Only the bare continuation is stopped before Avi; any other
    shape goes to Avi, and only its virtual-service list given for it is set aside."""

    KINDS = TestTheRestAfterAnyAviAnswerButItsServiceList.KINDS
    MEMBERS = ("남은 멤버 보여줘", "나머지 멤버 보여줘", "나머지 풀 멤버 보여줘", "남은 백엔드 보여줘", "the rest of the members")

    def test_the_members_words_get_avis_members_table_after_every_kind(self):
        for asked, kind, _said in self.KINDS:
            for rest in self.MEMBERS:
                with self.subTest(kind=kind, rest=rest):
                    lab = AviLab()
                    lab.ask("avi_query", asked)
                    start = len(lab.calls)
                    out = lab.ask("avi_query", rest)
                    self.assertEqual(out.get("kind"), "members")
                    self.assertTrue(out["reply"].startswith(MEMBERS_HEAD), out["reply"][:80])
                    self.assertEqual(lab.calls[start][:2], ("avi_query", rest))      # then vCenter for its VM column

    def test_the_server_words_and_the_polite_ends_avi_reads_as_its_list(self):
        for asked, kind, said in self.KINDS:
            for rest in ("나머지 서버 보여줘", "남은 서버 보여줘", "나머지 보여줘요", "나머지 보여줄래?",
                         "the rest of the servers"):
                bare = rest in ("나머지 보여줘요", "나머지 보여줄래?")       # asked as "나머지 보여줘" (_REST_SAID): before Avi
                with self.subTest(kind=kind, rest=rest):
                    lab = AviLab()
                    lab.ask("avi_query", asked)
                    start = len(lab.calls)
                    out = lab.ask("avi_query", rest)
                    self.assertEqual(out["reply"], no_rest(said))
                    self.assertNotIn(VS_LIST, str(out))
                    self.assertEqual(lab.calls[start:], [] if bare else [("avi_query", rest, "")])
                    # The list set aside is not the answer "나머지" is measured against next: still the one before it.
                    start = len(lab.calls)
                    self.assertEqual(lab.ask("vcenter_query", "나머지 보여줘")["reply"], no_rest(said))
                    self.assertEqual(lab.calls[start:], [])

    def test_the_rest_with_all_in_it(self):
        # _rest_tail's own shapes (_REST_ALL): asked as the bare continuation (bare_continuation), so stopped before Avi.
        for rest in ("나머지 전부 다 보여줘", "남은 거 전부 보여줘", "show all the rest"):
            with self.subTest(rest=rest):
                lab = AviLab()
                lab.ask("avi_query", "Avi 풀 목록 보여줘")
                start = len(lab.calls)
                self.assertEqual(lab.ask("avi_query", rest)["reply"], no_rest("Avi 풀 목록으로"))
                self.assertEqual(lab.calls[start:], [])

    def test_a_question_that_names_the_service_list_gets_it(self):
        # The boundary of the answer's kind: the service list asked for is the user's, after any kind.
        for asked, kind, _said in self.KINDS:
            for new in ("Avi 가상 서비스 목록 보여줘", "나머지 가상 서비스 보여줘", "가상 서비스 상태 보여줘"):
                with self.subTest(kind=kind, new=new):
                    lab = AviLab()
                    lab.ask("avi_query", asked)
                    out = lab.ask("avi_query", new)
                    self.assertIn(VS_LIST, out["reply"])
                    # ... and is then the last answer: "나머지" is Avi's list again, as on main.
                    self.assertIn(VS_LIST, lab.ask("vcenter_query", "나머지 보여줘")["reply"])

    def test_without_an_avi_answer_before_the_shapes_are_mains(self):
        # The answer is set aside only after an Avi answer that was not its service list: first in a chat, or after
        # another product's answer, Avi's list for "나머지 서버 보여줘" is main's.
        for before in (None, ("vcenter_query", "VM 목록 보여줘")):
            with self.subTest(before=before):
                lab = AviLab()
                if before:
                    lab.ask(*before)
                self.assertIn(VS_LIST, lab.ask("avi_query", "나머지 서버 보여줘")["reply"])

    def test_the_vrf_answer(self):
        lab = AviLab(vrf=True)
        self.assertEqual(lab.ask("avi_query", "Avi VRF 목록 보여줘").get("kind"), "vrf")
        for tool, rest in (("avi_query", "나머지 보여줘"), ("nsx_query", "나머지"), ("ops_query", "더 보여줘"),
                           ("avi_query", "나머지 서버 보여줘")):
            with self.subTest(tool=tool, rest=rest):
                self.assertEqual(lab.ask(tool, rest)["reply"], no_rest("Avi VRF 답으로"))

    def test_the_question_number_ahead_of_the_bare_rest(self):
        # 159 asks with the sheet's number ("Q4 나머지 보여줘"): read as the bare continuation, so Avi is not asked.
        for tool in ("vcenter_query", "ops_query", "avi_query"):
            with self.subTest(tool=tool):
                lab = AviLab()
                lab.ask("avi_query", "Avi 알림 보여줘")
                start = len(lab.calls)
                self.assertEqual(lab.ask(tool, "Q4 나머지 보여줘")["reply"], no_rest("Avi 알림 목록으로"))
                self.assertEqual(lab.calls[start:], [])


def cut_rest(cut, said):
    josa = "은" if cut.endswith("건") else "는"
    return (f"줄인 {cut}{josa} 이어 볼 수 없습니다 — 직전 답은 {said}, 이어서 볼 쪽이 없는 답입니다. "
            "이름(name)이나 상태로 좁혀 물어보세요.")


class TestTheRestAfterAnAnswerAviCut(unittest.TestCase):
    """#1126 QA r1 P3-1: after an Avi answer that left rows out at its cap ("…외 1개는 줄였습니다."), "nothing to continue"
    was untrue -- rows were left out; they cannot be paged to. Said so, with how to reach them (as AVI_MEMBERS_STOPPED)."""

    CUT = (("Avi 풀 목록 보여줘", "1개", "Avi 풀 목록으로"), ("Avi 알림 보여줘", "1건", "Avi 알림 목록으로"),
           ("Avi 서비스 엔진 상태 보여줘", "1대", "Avi 서비스 엔진 목록으로"), ("Avi 문제 요약해줘", "4개", "Avi 문제 요약으로"),
           ("Avi VRF 목록 보여줘", "2개", "Avi VRF 답으로"))

    def test_each_cut_answer(self):
        for asked, cut, said in self.CUT:
            for tool, rest in (("vcenter_query", "나머지 보여줘"), ("avi_query", "나머지 서버 보여줘")):
                with self.subTest(asked=asked, tool=tool, rest=rest):
                    lab = AviLab(avi_rows=1, vrf=True)
                    lab.ask("avi_query", asked)
                    self.assertEqual(lab.ask(tool, rest)["reply"], cut_rest(cut, said))
        lab = AviLab(avi_rows=1)
        lab.ask("vcenter_query", "VIP 10.0.0.10 접속 안돼요")
        self.assertEqual(lab.ask("ops_query", "나머지 보여줘")["reply"], cut_rest("1대", "Avi 점검 결과로"))

    def test_an_answer_cut_nowhere_is_nothing_to_continue(self):
        lab = AviLab(avi_rows=5)
        lab.ask("avi_query", "Avi 풀 목록 보여줘")
        self.assertEqual(lab.ask("vcenter_query", "나머지 보여줘")["reply"], no_rest("Avi 풀 목록으로"))

    def test_the_cut_lines_read(self):
        said = handover.avi_cut_said
        self.assertEqual(said({"reply": "표\n\n…외 3개는 줄였습니다."}), "3개")
        self.assertEqual(said({"reply": "…외 2개는 줄였습니다. 이름(name)으로 좁혀 물어보세요."}), "2개")
        self.assertEqual(said({"reply": "표\n…외 2대는 줄였습니다(상한).\n표\n(알림 1건은 상한으로 줄였습니다.)"}), "2대·1건")
        self.assertEqual(said({"reply": "가상 서비스 2개 — 줄였습니다 없음"}), "")
        self.assertEqual(said(None), "")
        self.assertEqual(handover.avi_no_rest("alert", "2대·1건")["reply"], cut_rest("2대·1건", "Avi 알림 목록으로"))


class TestSweep1229(unittest.TestCase):
    """159, 12-29 (#1195): where the sentence goes. The answers are each product's own tests."""
    TOOLS = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident", "avi_query"}

    def route(self, source, q, name=""):
        return handover.pre_route(source, q, {"request": q, **({"name": name} if name else {})}, None, self.TOOLS)

    def test_the_segment_a_vm_is_on(self):
        for q in ("sc-fill01 이 붙은 세그먼트 이름이랑 게이트웨이 IP", "sc-mig01 이 연결된 세그먼트는?", "sc-mig01 이 물려 있는 세그먼트 알려줘"):
            self.assertEqual(self.route("nsx_query", q), [("vcenter_query", "vm topology")], q)
        for q in ("sc-fill01 이 안 붙은 세그먼트", "sc-fill01 이 붙은 세그먼트 말고 다른 세그먼트", "t1-prod 가 연결된 세그먼트", "seg-test 가 연결된 세그먼트",
                  "sc-fill01 이 붙은 세그먼트의 방화벽 규칙", "VM 이 붙은 세그먼트", "web-01 VM 과 db-01 VM 이 연결된 세그먼트", "sc-fill01 이 붙은 세그먼트 삭제해도 돼?"):
            self.assertEqual(self.route("nsx_query", q), [], q)
        self.assertEqual(self.route("nsx_query", "seg-test 에 연결된 VM"), [("vcenter_query", "segment vms")])

    def test_the_host_of_an_edge_node(self):
        for q in ("ks-nsx9-edge-01 어느 호스트에 떠 있어?", "ks-nsx9-edge-01 은 어느 호스트에 있어?", "ks-nsx9-edge-01 어떤 호스트에서 돌고 있어?"):
            self.assertEqual(self.route("nsx_query", q), [("vcenter_query", handover.VM_HOST)], q)
        self.assertEqual(self.route("nsx_query", "ks-nsx9-edge-01 어느 호스트에 떠 있어?", "ks-nsx9-edge-01"), [("vcenter_query", handover.VM_HOST)])
        for q in ("엣지 노드가 어느 호스트에 떠 있어?", "esx08 어느 호스트에 있어?", "ks-nsx9-edge-01 어느 호스트로 옮겨야 돼?", "ks-nsx9-edge-01 상태"):
            self.assertEqual(self.route("nsx_query", q), [], q)

    def test_the_dates_of_nsx_certificates(self):
        for q in ("NSX 인증서 만료일", "NSX 인증서 중 60일 안에 만료되는 것", "NSX 인증서 언제 만료돼?", "NSX Manager 인증서 만료일 알려줘"):
            self.assertEqual(self.route("nsx_query", q), [("ops_query", handover.NSX_CERTS)], q)
        for q in ("NSX 인증서 교체 방법", "NSX 인증서 만료 알람", "NSX 인증서 만료되면 어떻게 돼?", "NSX 인증서 만료 전에 할 일", "인증서 만료일", "NSX 인증서 만료일 말고 목록"):
            self.assertEqual(self.route("nsx_query", q), [], q)

    def test_pool_members_asked_of_avi_are_avis(self):
        for q in ("다운된 풀 멤버 있어?", "kube-dns 풀 멤버 상태", "풀 멤버 다운된 풀 있어?"):       # neither Avi nor VS said: NSX's
            self.assertEqual(self.route("avi_query", q), [("nsx_query", "sweep lb_config")], q)
        for q in ("풀 멤버 172.30.0.2 는 어느 VS 뒤에 있어?", "가상 서비스 web 의 풀 멤버 상태"):
            self.assertEqual(self.route("avi_query", q), [], q)
            self.assertEqual(self.route("vcenter_query", q), [("nsx_query", "sweep lb_config")], q)       # as decided: any other tool
        for q in ("NSX LB 풀 멤버 상태", "LB 풀 멤버 상태", "로드밸런서 풀 멤버 상태"):
            self.assertEqual(self.route("avi_query", q), [("nsx_query", "sweep lb_config")], q)
        lab = AviLab()
        self.assertEqual(lab.ask("avi_query", "풀 멤버 10.1.1.1 은 어느 VS 뒤에 있어?").get("kind"), "members")


if __name__ == "__main__":
    unittest.main()
