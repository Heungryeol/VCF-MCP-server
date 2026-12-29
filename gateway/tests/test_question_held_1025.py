"""What follows the main-issues summary's question ("어느 인프라의 주요 이슈를 분석할까요?") and the state's ("무엇의 상태를 볼까요?")
goes on with nothing from before it (askback.py; #1025, the admin's decision of 2026-12-22).

Right after a VM list and the question, vcenter_query's "나머지 보여줘" gave rows 16~30 while ops_query said it had no list and
logs_query gave its own words; "해결 방법 알려줘" opened a document about the problem from before it. Now one answer, whichever
tool. An answer to the question -- an infrastructure's name, a target, a chip -- goes where it went. The question back about
the name is test_name_ask_1025's.
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first
import test_cover_discarded as CD                                    # noqa: E402
import test_issues as TI                                             # noqa: E402
import test_name_ask_1025 as NA                                      # noqa: E402  (its lab and helpers, not its cases)

from brcm_mcp import askback, handover, issues, statefine            # noqa: E402

VMS, ALERTS, MODES, reply = NA.VMS, NA.ALERTS, NA.MODES, NA.reply
SUMMARY, STATE = ("ops_query", "주요 이슈 정리해줘"), ("ops_query", "vMotion 이후 상태 어때?")
# The admin, 2026-12-24: what is held after a question back says the context was not understood (askback.MISREAD), no
# longer "이어서 보여줄 내용이 없습니다 — … 아직 아무것도 분석하지 않았습니다".
NONE, REMEDY, DETAIL = "이어 볼 내용이 없습니다", "이어 볼 해결 방법이 없습니다", "더 자세히 볼 내용이 없습니다"
ASKED = {SUMMARY: ("어느 인프라의 주요 이슈를 볼지", "인프라를 골라 다시 물어 주세요."),
         STATE: ("무엇의 상태를 볼지", "볼 것을 골라 다시 물어 주세요.")}


def held(ask, none=NONE):
    return f"문맥을 이해하지 못했습니다 — 직전 답은 {ASKED[ask][0]} 되물은 것이라 {none}. {ASKED[ask][1]}"
SOURCE = {SUMMARY: issues.ASK_SOURCE, STATE: statefine.ASK_SOURCE}
REST = ("vcenter_query", "나머지 보여줘")


class TestOneAnswerWhicheverTool(NA.NameAskCase):
    def test_the_rest(self):
        for ask in (SUMMARY, STATE):
            for before in (VMS, ALERTS):
                for tool in ("vcenter_query", "ops_query", "logs_query", "nsx_query"):
                    for mode in MODES:
                        with self.subTest(ask=ask[1], before=before[1], tool=tool, mode=mode):
                            _, asked, out = self.turns(before, ask, (tool, "나머지 보여줘"), mode=mode)
                            self.assertEqual(asked["used"]["source"], SOURCE[ask])
                            self.assertEqual(reply(out), held(ask))
                            self.assertNotIn("아직 아무것도", reply(out))
                            self.assertEqual(out["next"], asked["next"] + [before[1]])

    def test_the_question_from_another_tool_and_its_other_sentences(self):
        for ask in (("vcenter_query", STATE[1]), ("logs_query", STATE[1]), ("logs_query", SUMMARY[1]), ("ops_query", "상태 어때?")):
            with self.subTest(ask=ask):
                self.assertIn("문맥을 이해하지 못했습니다 — 직전 답은 ", reply(self.turns(VMS, ask, REST)[-1]))

    def test_the_sentences_vcenter_reads_as_a_rest_a_remedy_and_more_detail(self):
        for ask in (SUMMARY, STATE):
            for q, none in ((("vcenter_query", "다음 페이지"), NONE), (("vcenter_query", "호스트 나머지 보여줘"), NONE),
                            (("vcenter_query", "esx08 나머지 보여줘"), NONE), (("vcenter_query", "목록 나머지 보여줘"), NONE),
                            (("vcenter_query", "해결 방법 알려줘"), REMEDY), (("ops_query", "해결 방법 알려줘"), REMEDY),
                            (("vcenter_query", "더 자세히 알려줘"), DETAIL), (("ops_query", "더 자세히 알려줘"), DETAIL)):
                with self.subTest(ask=ask[1], q=q):
                    self.assertEqual(reply(self.turns(VMS, ask, q)[-1]), held(ask, none))

    def test_held_again_and_the_way_back_through_a_second_question(self):
        outs = self.turns(VMS, SUMMARY, REST, REST, STATE, REST)
        self.assertEqual(reply(outs[3]), "문맥을 이해하지 못했습니다 — 앞서 어느 인프라의 주요 이슈를 볼지 되물었고, 그 뒤로 "
                                         "이어 볼 내용이 없습니다. 인프라를 골라 다시 물어 주세요.")
        self.assertEqual(outs[5]["next"][-1], VMS[1])
        self.assertIn("직전 답은 무엇의 상태를 볼지", reply(outs[5]))

    def test_the_words_are_in_step_with_the_questions(self):
        self.assertEqual(set(askback._QUESTIONS), set(SOURCE.values()))


class TestTheAnswerToTheQuestionGoesWhereItWent(NA.NameAskCase):
    def test_a_name_a_target_and_a_chip(self):
        # As the same sentence is answered with no question before it.
        for ask in (SUMMARY, STATE):
            for q in (("ops_query", "ks-vcs7"), ("vcenter_query", "ks-vcs7.rainbow.lab"), ("vcenter_query", "esx08"),
                      ("ops_query", "ks-vcs7 주요 이슈 정리해줘"), ("ops_query", "VCF 인프라 주요 이슈"),
                      ("vcenter_query", "ks-vcs7 나머지 보여줘"), ("vcenter_query", "호스트별 vMotion VMkernel MTU 보여줘"),
                      ("vcenter_query", "호스트 목록 보여줘")):
                for mode in MODES:
                    with self.subTest(ask=ask[1], q=q, mode=mode):
                        got, want = self.turns(VMS, ask, q, mode=mode)[-1], self.turns(VMS, q, mode=mode)[-1]
                        self.assertNotIn("되물", reply(got))
                        self.assertEqual(TI.still(reply(got)), TI.still(reply(want)))

    def test_the_rest_of_the_chosen_answer_is_its_own(self):
        out = self.turns(VMS, SUMMARY, ("ops_query", f"{TI.SDDC} 주요 이슈 정리해줘"), ("ops_query", "나머지 보여줘"))[-1]
        self.assertIn("알림(Alerts) 이어서(continued)", reply(out))

    def test_another_answer_ends_it(self):
        self.assertIn("16~30번째", reply(self.turns(SUMMARY, VMS, REST)[-1]))

    def test_the_question_about_a_period_to_come_still_leaves_the_list(self):
        # R900r2 P2-1, kept by the admin's decision of 12-22.
        for mode in MODES:
            with self.subTest(mode=mode):
                self.assertIn("16~30번째", reply(self.turns(VMS, ("ops_query", "내일 알림 보여줘"), REST, mode=mode)[-1]))

    def test_a_summary_that_asked_nothing_is_not_held(self):
        # One infrastructure registered: the same sentence is the answer, and its rest is Operations' next level.
        out = self.turns(SUMMARY, ("ops_query", "나머지 보여줘"), lab=TI.Estate(legacy=()))[-1]
        self.assertIn("알림(Alerts) 이어서(continued)", reply(out))


class TestTheListNamedGoesOn(NA.NameAskCase):
    """The rest that says which list it means, the one shown right before the question (the admin's decision on the QA)."""

    def test_the_vm_list_by_its_name(self):
        for ask in (SUMMARY, STATE, NA.ASK):
            for said in ("VM 나머지 보여줘", "VM 목록 나머지", "VM 목록 나머지 보여줘", "VM 나머지만 보여줘"):
                for tool in ("vcenter_query", "ops_query"):
                    for mode in MODES:
                        with self.subTest(ask=ask[1], said=said, tool=tool, mode=mode):
                            self.assertIn("16~30번째", reply(self.turns(VMS, ask, (tool, said), mode=mode)[-1]))

    def test_after_it_was_held_and_then_on_from_there(self):
        outs = self.turns(VMS, SUMMARY, REST, ("vcenter_query", "VM 나머지 보여줘"), REST)
        self.assertIn("되물", reply(outs[2]))
        self.assertIn("16~30번째", reply(outs[3]))
        self.assertIn("31~45번째", reply(outs[4]))

    def test_the_alerts_by_their_name(self):
        for ask in (SUMMARY, STATE, NA.ASK):
            for mode in MODES:
                with self.subTest(ask=ask[1], mode=mode):
                    out = self.turns(ALERTS, ask, ("ops_query", "알림 나머지 보여줘"), mode=mode)[-1]
                    self.assertIn("알림(Alerts) 이어서(continued)", reply(out))

    def test_another_lists_name_is_not_it(self):
        # vCenter reads any "… 나머지" as its last list's: "호스트 나머지" gave VMs.
        for before, said in ((VMS, "호스트 나머지 보여줘"), (ALERTS, "VM 나머지 보여줘"), (VMS, "esx08 VM 나머지 보여줘"),
                             (("vcenter_query", "esx08 호스트의 VM 목록 보여줘"), "호스트 나머지 보여줘")):
            with self.subTest(before=before[1], said=said):
                self.assertIn("되물", reply(self.turns(before, SUMMARY, ("vcenter_query", said))[-1]))

    def test_the_name_of_a_list_is_the_last_one_its_question_says(self):
        self.assertEqual(askback._kinds("esx08 호스트의 VM 목록 보여줘"), ["host", "vm"])
        turn = handover.Turn()
        turn.not_found = askback.Asked("x", "조회", "y", [], listed="esx08 호스트의 VM 목록 보여줘", product="vcenter")
        self.assertEqual(askback.named_list(turn, "호스트 나머지만 보여줘", {}), "호스트 나머지만 보여줘")
        self.assertEqual(askback.named_list(turn, "VM 나머지만 보여줘", {"name": "esx08"}), "VM 나머지만 보여줘")
        self.assertIsNotNone(turn.not_found)
        self.assertEqual(askback.named_list(turn, "VM 나머지만 보여줘", {}), "VM 나머지 보여줘")
        self.assertEqual((turn.not_found, turn.last_product, turn.more), (None, "vcenter", True))

    def test_a_word_for_any_list_names_none(self):
        # Also where the question before says no list's name either.
        turn = handover.Turn()
        turn.not_found = kept = askback.Asked("x", "조회", "y", [], listed="ks-vcs8 주요 이슈 정리해줘", product="ops")
        self.assertEqual(askback.named_list(turn, "목록 나머지 보여줘", {}), "목록 나머지 보여줘")
        self.assertIs(turn.not_found, kept)
        askback.named_list(turn, "알림 나머지 보여줘", {}, ops_alerts=True)        # Operations' alerts under a summary are one
        self.assertIsNone(turn.not_found)


class TestAQuestionIsKeptAsLongAsTheListIs(NA.NameAskCase):
    def rest_after(self, ask, seconds, tool="vcenter_query", mode="read", before=VMS):
        """The rest `seconds` after the question; only the question's own age moves."""
        lab = TI.Estate()
        self.turns(before, ask, lab=lab, mode=mode)
        turn = next(m for m in lab.parent.middleware if hasattr(m, "_turns"))._turns["global"]
        turn.not_found.at -= seconds
        with mock.patch.dict(os.environ, {} if mode == "read" else {"BRCM_LEDGER_FOLLOW": mode}):
            return reply(lab.ask(tool, "나머지 보여줘"))

    def test_past_vcenters_time_it_is_as_before(self):
        for ask in (SUMMARY, STATE, NA.ASK):
            for mode in MODES:
                with self.subTest(ask=ask[1], mode=mode):
                    self.assertIn("되물", self.rest_after(ask, 590, mode=mode))
                    self.assertIn("16~30번째", self.rest_after(ask, 610, mode=mode))
        # The question about a name had left the turn to the list's product, whichever tool is asked.
        self.assertIn("16~30번째", self.rest_after(NA.ASK, 610, tool="ops_query"))
        self.assertIn("이어서 보여줄 Operations 목록이 없습니다", self.rest_after(SUMMARY, 610, tool="ops_query"))

    def test_the_time_is_vcenters_setting(self):
        with mock.patch.dict(os.environ, {"VC_TURN_MEMORY_TTL": "60"}):
            self.assertIn("되물", self.rest_after(SUMMARY, 50))
            self.assertIn("16~30번째", self.rest_after(SUMMARY, 70))
        for said in ("", "ten"):
            with mock.patch.dict(os.environ, {"VC_TURN_MEMORY_TTL": said}):
                self.assertEqual(askback.ttl(), 600.0)


class TestADocumentBeforeTheQuestion(unittest.TestCase):
    _NA = NA.TestADocumentBeforeTheQuestion
    setUpClass = classmethod(lambda cls: cls._NA.setUpClass.__func__(cls))
    _CD = _NA._CD
    ask_in_turn, run_case = _NA.ask_in_turn, _NA.run_case

    def setUp(self):
        self._NA.setUp(self)
        # The document lab mounts vCenter and NSX; the state is asked back where two of the summary's products are there.
        # Operations is counted as mounted and never asked: the question reads nothing.
        real = handover.make_middleware
        patch = mock.patch.object(handover, "make_middleware", lambda tools: real(set(tools) | {"ops_query"}))
        patch.start()
        self.addCleanup(patch.stop)

    def test_neither_its_rest_nor_its_remedy_goes_on(self):
        ask = ("vcenter_query", STATE[1])
        for said, none in (("나머지 보여줘", NONE), ("해결 방법 알려줘", REMEDY), ("더 자세히 알려줘", DETAIL)):
            for mode in (CD.READ, CD.OFF):
                with self.subTest(said=said, mode=mode):
                    out = self.run_case([CD.READ_CAUSE, ask, ("vcenter_query", said)], mode)
                    self.assertTrue(out.startswith(held(STATE, none)), out[:300])
                    self.assertIn("KB 440685 나머지 보여줘", out)

    def test_a_section_that_was_found_and_not_shown_is_not_the_way_back(self):
        # KB 440685 Cause read, the log chip's search finds its Resolution and does not show it, then the question: with the
        # follow off vCenter holds the Resolution, so the way back is the section read, not "KB 440685 나머지".
        chip, ask = ("nsx_query", CD.CHIP), ("vcenter_query", STATE[1])
        for mode in (CD.READ, CD.OFF):
            for asks in ((ask,), (ask, ("vcenter_query", "HA 설정 바꾼 뒤 상태 어때?"))):
                with self.subTest(mode=mode, asks=len(asks)):
                    out = self.run_case([CD.READ_CAUSE, chip, *asks, REST], mode)
                    self.assertIn("KB 440685 Cause 보여줘", out)
                    self.assertNotIn("KB 440685 나머지 보여줘", out)
        by_number = [CD.READ_CAUSE, chip, ask, ("vcenter_query", "KB 440685 나머지 보여줘")]
        self.assertIn("KB 440685 · Cause (이어서)", self.run_case(by_number, CD.READ))
        self.assertIn("되물", self.run_case(by_number, CD.OFF))
        self.assertIn('KB 440685 · Cause"', self.run_case(by_number[:3] + [("vcenter_query", "KB 440685 Cause 보여줘")], CD.OFF))


if __name__ == "__main__":
    unittest.main()
