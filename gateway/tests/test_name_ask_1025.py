"""The gateway's question back about an infrastructure's name (infratypo.question) as the last answer the user got
(#957 G-64 (3), #1025; the admin's decision of 2026-12-22).

"'ks-sddd9-mgr…' 은 등록된 인프라 이름이 아닙니다. … 뜻하셨나요?" was returned before anything was written down: the ledger
had no row of it, and the turn was left as the answer before it had made it. "나머지 보여줘" after the question went on with
the VM list, the alerts or the KB section from before it, and "해결 방법 알려줘" opened a document about the problem from
before it. The question is recorded as the main-issues summary's question back is, and what follows it is held by the
record that holds a rest after the second log-document chip's "찾지 못했습니다" (Turn.not_found).

It is asked where the VM probe did not answer, and always with BRCM_INFRA_TYPO_ASK=on. Each case runs with the ledger's
follow read (the default, no file) and switched off.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first
import test_cover_discarded as CD                                    # noqa: E402  (the lab with documents)
import test_issues as TI                                             # noqa: E402  (the estate, the real products)

from brcm_mcp import fleet, handover, infra, infratypo, ledger       # noqa: E402

SDDC = TI.SDDC
SAID = "ks-sddd9-mgr.rainbow.lab"
ISSUES = "주요 이슈 정리해줘"
ASK = ("ops_query", f"{SAID} {ISSUES}")
CHIP = f"{SDDC} {ISSUES}"
# The admin, 2026-12-24: held answers say the context was not understood (askback.MISREAD).
HELD = f"문맥을 이해하지 못했습니다 — 직전 답은 '{SAID}' 이 등록된 인프라 '{SDDC}' 를 뜻하는지 되물은 것이라 이어 볼 내용이 없습니다."
HELD_REMEDY = HELD.replace("이어 볼 내용이", "이어 볼 해결 방법이")
HELD_DETAIL = HELD.replace("이어 볼 내용이", "더 자세히 볼 내용이")
HELD_AGAIN = f"문맥을 이해하지 못했습니다 — 앞서 '{SAID}' 이 등록된 인프라 '{SDDC}' 를 뜻하는지 되물었고, 그 뒤로 이어 볼 내용이 없습니다."
VMS, ALERTS = ("vcenter_query", "VM 목록 보여줘"), ("ops_query", "알림 보여줘")
MODES = ("read", "off")


def reply(out):
    data = out.get("data")
    return str(out.get("reply") or (data.get("summary") if isinstance(data, dict) else "") or out)


class NameAskCase(TI.EstateCase):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"BRCM_INFRA_TYPO_ASK": "on"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(ledger.reset)
        for key in CD.LEDGER_ENV:
            os.environ.pop(key, None)
        ledger.reset()

    def turns(self, *questions, mode="read", lab=None):
        """The answers to `questions`, one conversation, with the follow in `mode`."""
        with mock.patch.dict(os.environ, {} if mode == "read" else {"BRCM_LEDGER_FOLLOW": mode}):
            ledger.reset()
            lab = lab or TI.Estate()
            return [lab.ask(q[0], q[1], **(q[2] if len(q) > 2 else {})) for q in questions]

    def assert_held(self, out, text=HELD):
        self.assertTrue(reply(out).startswith(text), reply(out)[:300])
        self.assertEqual(out["used"]["source"], infratypo.ASK_SOURCE)
        self.assertEqual(out["next"][0], CHIP)


class TestTheQuestionIsInTheLedger(NameAskCase):
    def rows(self, *questions, lab=None):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {
                "BRCM_LEDGER": "on", "BRCM_LEDGER_PATH": os.path.join(tmp, "ledger.db")}):
            ledger.reset()
            lab = lab or TI.Estate()
            for tool, request in questions:
                lab.ask(tool, request)
            got = ledger.get().recent("global", 9)
            ledger.reset()
        return [(r["tool"], r["product"], r["request"], r["chips"]) for r in got]

    def test_a_row_as_the_summarys_question_back_has(self):
        asked = self.rows(VMS, ASK)
        self.assertEqual(asked[0], ("ops_query", None, ASK[1], [CHIP]))
        self.assertEqual(len(asked), 2)
        issues = self.rows(VMS, ("ops_query", ISSUES))
        self.assertEqual(issues[0][:3], ("ops_query", None, ISSUES))        # the pattern: no product answered

    def test_the_held_rest_is_a_row_too_and_no_product_s(self):
        self.assertEqual([r[:2] for r in self.rows(VMS, ASK, ("vcenter_query", "나머지 보여줘"))],
                         [("vcenter_query", None), ("ops_query", None), ("vcenter_query", "vcenter")])

    def test_the_default_that_asks_only_where_the_probe_did_not_answer(self):
        with mock.patch.dict(os.environ, {"BRCM_INFRA_TYPO_ASK": "off", "BRCM_TARGET_VM_TIMEOUT": "0.3"}):
            self.assertEqual(self.rows(ASK, lab=TI.Estate(vc="down")), [("ops_query", None, ASK[1], [CHIP])])


class TestNothingFromBeforeTheQuestionGoesOn(NameAskCase):
    def test_the_rest_of_any_tool(self):
        for before in (VMS, ALERTS):
            for tool in ("vcenter_query", "ops_query", "nsx_query", "logs_query"):
                for mode in MODES:
                    with self.subTest(before=before[1], tool=tool, mode=mode):
                        out = self.turns(before, ASK, (tool, "나머지 보여줘"), mode=mode)[-1]
                        self.assert_held(out)
                        self.assertEqual(out["next"], [CHIP, before[1]])    # the way back to the list, asked again

    def test_the_sentences_vcenter_reads_as_a_rest(self):
        for said in ("다음 페이지", "호스트 나머지 보여줘", "esx08 나머지 보여줘"):
            for mode in MODES:
                with self.subTest(said=said, mode=mode):
                    self.assert_held(self.turns(VMS, ASK, ("vcenter_query", said), mode=mode)[-1])

    def test_no_product_is_asked_for_a_held_rest(self):
        lab = TI.Estate()
        self.turns(VMS, ASK, lab=lab)
        lab.forget()
        self.assert_held(self.turns(("vcenter_query", "나머지 보여줘"), lab=lab)[-1])
        self.assertEqual((lab.calls, lab.vc7.calls, lab.vc8.calls), ([], [], []))

    def test_held_as_often_as_it_is_asked(self):
        rest = ("vcenter_query", "나머지 보여줘")
        for out in self.turns(VMS, ASK, rest, rest, rest)[3:]:
            self.assert_held(out, HELD_AGAIN)

    def test_asked_twice_the_way_back_is_kept(self):
        # #790: the model copies the chip with a slip again and is asked again.
        self.assertEqual(self.turns(VMS, ASK, ASK, ("vcenter_query", "나머지 보여줘"))[-1]["next"], [CHIP, VMS[1]])

    def test_a_remedy_and_more_detail(self):
        for said, text in (("해결 방법 알려줘", HELD_REMEDY), ("더 자세히 알려줘", HELD_DETAIL)):
            for mode in MODES:
                with self.subTest(said=said, mode=mode):
                    self.assert_held(self.turns(VMS, ASK, ("vcenter_query", said), mode=mode)[-1], text)

    def test_with_nothing_before_the_question_the_one_chip(self):
        self.assertEqual(self.turns(ASK, ("ops_query", "나머지 보여줘"))[-1]["next"], [CHIP])


class TestWhatIsNotHeld(NameAskCase):
    def test_the_chip_answers_and_its_rest_is_its_own(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                outs = self.turns(VMS, ASK, ("ops_query", CHIP), ("ops_query", "나머지 보여줘"), mode=mode)
                self.assertTrue(reply(outs[2]).startswith(f"{SDDC} 인프라 주요 이슈 -- "), reply(outs[2])[:200])
                right = self.turns(("ops_query", CHIP), ("ops_query", "나머지 보여줘"), mode=mode)[-1]
                self.assertEqual(TI.still(reply(outs[3])), TI.still(reply(right)))
                self.assertIn("알림(Alerts) 이어서(continued)", reply(outs[3]))

    def test_the_chip_of_a_rest_is_not_asked_the_question_again(self):
        # "나머지 보여줘" with the slip beside it: the chip is itself a rest, and pressing it is the answer to the question.
        outs = self.turns(ALERTS, ("ops_query", "나머지 보여줘", {"name": SAID}))
        self.assertEqual(outs[-1]["next"], [f"{SDDC} 나머지 보여줘"])
        self.assertIn("뜻하셨나요?", reply(outs[-1]))
        for tool in ("ops_query", "vcenter_query"):
            with self.subTest(tool=tool):
                pressed = self.turns(VMS, ("ops_query", "나머지 보여줘", {"name": SAID}), (tool, outs[-1]["next"][0]))[-1]
                self.assertNotIn("되물", reply(pressed))
        # The registered name in a rest that is not the chip: vCenter reads no name in it and went on with the VM list.
        self.assert_held(self.turns(VMS, ASK, ("vcenter_query", f"{SDDC} 나머지 보여줘"))[-1])

    def test_a_rest_with_the_slip_beside_it_is_asked_about_and_not_given_the_last_page_again(self):
        # The agent's repeat guard answers a second "나머지 보여줘" with the first one's page: this one is another question.
        rest = "나머지 보여줘"
        with mock.patch.object(handover, "from_agent", return_value=True):
            out = self.turns(ALERTS, ("ops_query", rest), ("ops_query", rest, {"name": SAID}))[-1]
        self.assertIn("뜻하셨나요?", reply(out))

    def test_another_answer_ends_it(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                out = self.turns(ALERTS, ASK, VMS, ("vcenter_query", "나머지 보여줘"), mode=mode)[-1]
                self.assertIn("16~30번째", reply(out))

    def test_a_list_goes_on_where_no_name_was_asked_about(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                self.assertIn("16~30번째", reply(self.turns(VMS, ("vcenter_query", "나머지 보여줘"), mode=mode)[-1]))
                self.assertIn("이어서(continued)", reply(self.turns(ALERTS, ("ops_query", "나머지 보여줘"), mode=mode)[-1]))

    def test_a_name_read_as_the_registered_one_is_an_answer_like_any_other(self):
        with mock.patch.dict(os.environ, {"BRCM_INFRA_TYPO_ASK": "off"}):
            out = self.turns(VMS, ASK, ("ops_query", "나머지 보여줘"))[-1]
        self.assertIn("알림(Alerts) 이어서(continued)", reply(out))

    def test_a_question_of_its_own_goes_where_it_went(self):
        for q in (("vcenter_query", "호스트 목록 보여줘"), ("ops_query", "알림 보여줘")):
            with self.subTest(q=q):
                self.assertEqual(TI.still(reply(self.turns(VMS, ASK, q)[-1])), TI.still(reply(self.turns(VMS, q)[-1])))


class TestADocumentBeforeTheQuestion(unittest.TestCase):
    """The same after a document answer: vCenter's and NSX's real documents (test_cover_discarded's lab)."""

    _CD = CD.TestWhatTheUserIsAnsweredAfterAPageThatWasNotShown
    setUpClass = classmethod(lambda cls: cls._CD.setUpClass.__func__(cls))
    ask_in_turn, run_case = _CD.ask_in_turn, _CD.run_case
    ASK = ("vcenter_query", f"{SAID} 인프라 현황 보여줘")

    def setUp(self):
        env = mock.patch.dict(os.environ, {"VC_HOST": "ks-vcs9-mgmt.rainbow.lab", "BRCM_PRIMARY_PLATFORM": "vcf",
                                           "BRCM_INFRA_TYPO_ASK": "on"})
        env.start()
        self.addCleanup(env.stop)
        for key in ("BRCM_INFRA", "BRCM_ISSUES", "BRCM_TARGETS"):
            os.environ.pop(key, None)
        infra.configure([fleet.Target(fleet.Domain(
            SDDC, "ks-m01", "MANAGEMENT", vcenter=fleet.Account("ks-vcs9-mgmt.rainbow.lab", "u", "p")), primary=True)])
        self.addCleanup(infra.configure, [])

    def test_neither_its_rest_nor_its_remedy_goes_on(self):
        for said, text in (("나머지 보여줘", HELD), ("해결 방법 알려줘", HELD_REMEDY), ("더 자세히 알려줘", HELD_DETAIL)):
            for mode in (CD.READ, CD.OFF):
                with self.subTest(said=said, mode=mode):
                    text_out = self.run_case([CD.READ_CAUSE, self.ASK, ("vcenter_query", said)], mode)
                    self.assertTrue(text_out.startswith(text), text_out[:300])
                    self.assertIn("KB 440685 나머지 보여줘", text_out)       # the way back to what they were reading
                    # The same without the question: the document goes on, as before.
                    self.assertIn("440685", self.run_case([CD.READ_CAUSE, ("vcenter_query", said)], mode)[:400])

    def test_nsx_handing_the_rest_to_vcenter_is_held_too(self):
        for mode in (CD.READ, CD.OFF):
            with self.subTest(mode=mode):
                out = self.run_case([CD.READ_CAUSE, self.ASK, ("nsx_query", "나머지만 보여줘")], mode)
                self.assertTrue(out.startswith(HELD), out[:300])

    def test_the_document_named_by_its_number_goes_on(self):
        for mode in (CD.READ, CD.OFF):
            with self.subTest(mode=mode):
                self.assertIn("KB 440685 · Cause (이어서)", self.run_case(
                    [CD.READ_CAUSE, self.ASK, ("vcenter_query", "KB 440685 나머지 보여줘")], mode))


if __name__ == "__main__":
    unittest.main()
