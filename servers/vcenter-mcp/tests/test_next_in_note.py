"""#236 (159, 2026-11-04): the model dropped the `next` list 0 of 3 times -- system message and prefix prompt alike --
but copied the finished sentence a `note` gave it. So the server writes the list out as finished lines at the end of
`note`, when the answer still fits its cap. `next` stays: the gateway reads it as data.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_next_in_note
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                              # noqa: E402
from vcenter_mcp import suggest                                 # noqa: E402
from vcenter_mcp.config import Config                           # noqa: E402
from vcenter_mcp.tools import NEXT_HEAD, next_into_note, slim_result, wire_len   # noqa: E402

CAP = 2800


def answer(**extra):
    out = {"ok": True, "headline": "전체 5대", "data": {"table": "| a |\n|---|\n| 1 |"},
           "note": "Print the table.", "next": ["나머지 보여줘", "꺼져 있는 VM만 보여줘"]}
    out.update(extra)
    return out


class TestTheListIsWrittenOutInNote(unittest.TestCase):
    def test_every_entry_comes_as_a_finished_line_after_the_heading(self):
        out = next_into_note(answer(), CAP)
        tail = out["note"].split(NEXT_HEAD + "\n", 1)[1].split("\n\n", 1)[0]
        self.assertEqual(tail, "- 나머지 보여줘\n- 꺼져 있는 VM만 보여줘")

    def test_the_existing_note_is_kept_and_next_stays_for_the_gateway(self):
        out = next_into_note(answer(), CAP)
        self.assertTrue(out["note"].endswith("\n\nPrint the table."))               # the rest of the note stays, after the lines
        self.assertEqual(out["next"], ["나머지 보여줘", "꺼져 있는 VM만 보여줘"])

    def test_an_answer_with_no_note_gets_one(self):
        out = next_into_note(answer(note=None), CAP)
        self.assertIn(NEXT_HEAD, out["note"])

    def test_it_is_said_once(self):
        out = next_into_note(next_into_note(answer(), CAP), CAP)
        self.assertEqual(out["note"].count(NEXT_HEAD), 1)


class TestTheLinesComeFirstAndTheCutSentenceIsOneInstructionWithThem(unittest.TestCase):
    """159 11-04 21시 (#236, PR #258): the server's `note` held the finished lines, and the model wrote the first sentence of it
    ("나머지 95대는 '나머지 보여줘' 로") on 3 of 3 answers and the 이어서 list on none. So the lines are the FIRST thing in `note`, and the cut
    sentence and the list are ONE instruction, not two."""

    CUT = ("Cut: 15 of 110. After the table, after a blank line, write: 나머지 95대는 '나머지 보여줘' 로. "
           "Then every `next` line.")

    def test_the_lines_are_first_in_the_note(self):
        out = next_into_note(answer(note="Print the table. Say the cut."), CAP)
        self.assertTrue(out["note"].startswith("End the answer with a blank line, then these lines exactly as written"), out["note"])
        self.assertTrue(out["note"].endswith("Print the table. Say the cut."))

    def test_the_cut_sentence_and_the_list_are_one_instruction(self):
        out = next_into_note(answer(note=self.CUT), CAP)
        self.assertEqual(out["note"], "After the table, after a blank line, write these lines exactly as written "
                                      "(no other offers, nothing reworded):\n"
                                      "나머지 95대는 '나머지 보여줘' 로.\n\n"
                                      "이어서 물어볼 만한 것:\n- 나머지 보여줘\n- 꺼져 있는 VM만 보여줘")
        self.assertEqual(out["note"].count("write"), 1)                     # one "write", not two instructions
        self.assertNotIn("Then every", out["note"])

    def test_the_rest_of_a_note_with_a_cut_sentence_follows_the_block(self):
        out = next_into_note(answer(note="Print the table. " + self.CUT), CAP)
        self.assertTrue(out["note"].startswith("After the table, after a blank line, write these lines"))
        self.assertTrue(out["note"].endswith("- 꺼져 있는 VM만 보여줘\n\nPrint the table."))

    def test_no_room_leaves_the_cut_note_as_it_was(self):
        before = answer(note=self.CUT)
        out = next_into_note(answer(note=self.CUT), wire_len(before) + 10)
        self.assertEqual(out["note"], self.CUT)


class TestItOnlyGoesWhereItFits(unittest.TestCase):
    def test_no_room_no_sentence_and_the_answer_is_untouched(self):
        before = answer()
        size = wire_len(before)
        out = next_into_note(answer(), size + 20)
        self.assertEqual(out, before)
        self.assertNotIn(NEXT_HEAD, out["note"])

    def test_the_answer_with_the_sentence_never_passes_the_cap(self):
        for cap in range(wire_len(answer()), wire_len(answer()) + 300, 7):
            out = next_into_note(answer(), cap)
            self.assertLessEqual(wire_len(out), cap, cap)

    def test_an_error_answer_is_left_alone(self):
        out = next_into_note(answer(error="no_match", suggested_reply="없습니다"), CAP)
        self.assertNotIn(NEXT_HEAD, out["note"])

    def test_no_next_no_sentence(self):
        for nxt in (None, [], [""], [3]):
            out = next_into_note(answer(next=nxt), CAP)
            self.assertNotIn(NEXT_HEAD, out["note"], nxt)

    def test_it_can_be_turned_off(self):
        out = next_into_note(answer(), CAP, enabled=False)
        self.assertNotIn(NEXT_HEAD, out["note"])

    def test_the_switch_reads_vc_next_in_note(self):
        old = os.environ.get("VC_NEXT_IN_NOTE")
        try:
            os.environ["VC_NEXT_IN_NOTE"] = "0"
            self.assertFalse(Config.from_env().next_in_note)
            os.environ.pop("VC_NEXT_IN_NOTE")
            self.assertTrue(Config.from_env().next_in_note)
        finally:
            if old is not None:
                os.environ["VC_NEXT_IN_NOTE"] = old


class TestOnTheDemoQuestions(unittest.TestCase):
    """The 60 demo questions, as the lean tool sends them: every answer that carries `next` and has room names
    all of its entries in `note`, and none passes the cap."""

    def test_the_demo_answers(self):
        svc = demo_dryrun.build(CAP)
        with_next = added = 0
        for number, sentence, name in demo_dryrun.QUESTIONS:
            out = slim_result(asyncio.run(svc.query(request=sentence, name=name, limit=15)))
            if not out.get("next") or out.get("error"):
                continue
            with_next += 1
            before = wire_len(out)
            next_into_note(out, CAP)
            self.assertLessEqual(wire_len(out), max(CAP, before), number)
            if NEXT_HEAD in str(out.get("note") or ""):
                added += 1
                for entry in out["next"]:
                    self.assertIn("- " + entry.strip(), out["note"], number)
        self.assertGreater(with_next, 40)
        self.assertGreaterEqual(added, with_next - 8)           # measured: 56 of 60 fit at 2,800

STOCK_KO = ["VM 목록 보여줘", "데이터스토어 목록 보여줘", "호스트 목록 보여줘"]


class TestStartingQuestionsOnAnAnswerWithNone(unittest.TestCase):
    """159, 2026-11-23: an error, a name that does not exist or a document not found had no `next`, so no chips under it.
    suggest.starter gives them the stock's three questions -- and only them."""

    def test_an_error_gets_the_stock_and_the_question_just_asked_is_left_out(self):
        err = {"ok": False, "error": "not_found", "suggested_reply": "'x' 이라는 이름의 객체가 없습니다."}
        self.assertEqual(suggest.starter(dict(err), "x 정보 알려줘", CAP, wire_len)["next"], STOCK_KO)
        self.assertEqual(suggest.starter(dict(err), "VM 목록 보여줘", CAP, wire_len)["next"], STOCK_KO[1:])

    def test_the_language_of_the_question(self):
        out = suggest.starter({"ok": False, "error": "not_found"}, "show me the vm named x", CAP, wire_len)
        self.assertEqual(out["next"], ["list VMs", "list datastores", "list hosts"])

    def test_an_answer_with_its_own_follow_ups_or_a_finished_list_is_left_alone(self):
        own = answer()
        self.assertEqual(suggest.starter(own, "VM 보여줘", CAP, wire_len)["next"], ["나머지 보여줘", "꺼져 있는 VM만 보여줘"])
        written = answer(note="x\n\n" + NEXT_HEAD + "\n- a")
        del written["next"]
        self.assertNotIn("next", suggest.starter(written, "VM 보여줘", CAP, wire_len))

    def test_a_hand_over_is_left_alone(self):
        out = {"ok": True, "redirect": "other_tool", "suggested_reply": "이어서 보여줄 내용이 없습니다."}
        self.assertNotIn("next", suggest.starter(out, "나머지 보여줘", CAP, wire_len))

    def test_the_gateways_own_marked_calls_are_answered_with_the_value_alone(self):
        for mark in ("[vm-topology-only]", "[vm-topology]", "[supervisor-presence-only]"):
            out = suggest.starter({"ok": True, "data": [], "error": "not_a_vm"}, f"ks-x VM 토폴로지 {mark}", CAP, wire_len)
            self.assertNotIn("next", out, mark)

    def test_never_a_shorter_answer_for_them(self):
        err = {"ok": False, "error": "not_found", "suggested_reply": "없습니다."}
        sizes = [wire_len(dict(err, next=STOCK_KO[:n])) for n in range(4)]
        self.assertEqual(sorted(set(sizes)), sizes)
        for n in range(4):
            out = suggest.starter(dict(err), "x", sizes[n], wire_len)
            self.assertEqual(out.get("next", []), STOCK_KO[:n], n)
        self.assertNotIn("next", suggest.starter(dict(err), "x", sizes[0] - 1, wire_len))

    def test_it_can_be_turned_off(self):
        out = suggest.starter({"ok": False, "error": "not_found"}, "x", CAP, wire_len, enabled=False)
        self.assertNotIn("next", out)

    def test_the_switch_reads_vc_starter_chips(self):
        old = os.environ.get("VC_STARTER_CHIPS")
        try:
            os.environ["VC_STARTER_CHIPS"] = "0"
            self.assertFalse(Config.from_env().starter_chips)
            os.environ.pop("VC_STARTER_CHIPS")
            self.assertTrue(Config.from_env().starter_chips)
        finally:
            if old is not None:
                os.environ["VC_STARTER_CHIPS"] = old

    def test_the_stock_is_answered_by_the_demo_service(self):
        svc = demo_dryrun.build(CAP)
        for sentence in STOCK_KO:
            out = asyncio.run(svc.query(request=sentence, limit=15))
            self.assertTrue(out.get("ok"), sentence)


def _has_fastmcp():
    try:
        import fastmcp  # noqa: F401
        return True
    except ImportError:
        return False


@unittest.skipUnless(_has_fastmcp(), "fastmcp is not installed")
class TestThroughTheLeanTool(unittest.TestCase):
    """The tool the model calls on 159 (MCP_LEAN_TOOLS): the note carries the lines, the cap holds, and
    VC_NEXT_IN_NOTE=0 gives the answer as it was."""

    def _tool(self, enabled):
        svc = demo_dryrun.build(CAP)
        svc.config.next_in_note = enabled
        return self._tool_for(svc)

    def _tool_for(self, svc):
        from vcenter_mcp import server

        class FakeMcp:
            def __init__(self): self.tools = {}
            def remove_tool(self, name): self.tools.pop(name, None)
            def tool(self, **kw):
                def deco(fn):
                    self.tools[kw.get("name")] = fn
                    return fn
                return deco

        mcp = FakeMcp()
        server._make_lean(mcp, svc, lambda fn: fn)
        return mcp.tools["vcenter_query"]

    def test_the_lines_reach_the_model_and_the_answer_fits(self):
        out = asyncio.run(self._tool(True)(request="Windows 포함 VM 보여줘"))
        self.assertIn(NEXT_HEAD + "\n- ", out["note"])
        self.assertTrue(out["note"].rstrip().endswith("- " + out["next"][-1]))
        self.assertLessEqual(wire_len(out), CAP)

    def test_switched_off_the_answer_is_as_it_was(self):
        out = asyncio.run(self._tool(False)(request="Windows 포함 VM 보여줘"))
        self.assertNotIn(NEXT_HEAD, str(out.get("note") or ""))
        self.assertTrue(out.get("next"))

    def test_an_error_and_a_table_without_follow_ups_get_starting_questions(self):
        tool = self._tool(True)
        err = asyncio.run(tool(request="zz-no-such 정보 전부 알려줘"))
        self.assertEqual(err.get("next"), STOCK_KO)
        self.assertNotIn(NEXT_HEAD, str(err.get("note") or ""))          # an error's suggested_reply is the answer: no note list
        self.assertLessEqual(wire_len(err), CAP)

    def test_a_name_that_is_not_there_is_text_for_the_gateway_with_its_chips(self):
        """#793 QA (159, 9620328): `headline` alone went out as JSON -- the gateway's plain layer turns only `reply` /
        `suggested_reply` into text -- so `next` was on the answer and no chip on the screen."""
        out = asyncio.run(self._tool(True)(request="zz-no-such-vm 정보 전부 알려줘"))
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertEqual(out.get("suggested_reply"), out.get("headline"), out)
        self.assertEqual(out.get("next"), STOCK_KO)
        gw = os.path.join(os.path.dirname(__file__), "..", "..", "..", "gateway", "src")
        if os.path.isdir(gw):
            sys.path.insert(0, gw)
            from brcm_mcp.plain import NEXT_TITLE, plain_text
            text = plain_text(out) or ""
            self.assertTrue(text.startswith("'zz-no-such-vm'"), text)
            self.assertIn(NEXT_TITLE + "\n- " + STOCK_KO[0], text)

    def test_the_starting_questions_follow_the_switch(self):
        self.assertTrue(Config.from_env().starter_chips)
        svc = demo_dryrun.build(CAP)
        svc.config.starter_chips = False
        got = asyncio.run(self._tool_for(svc)(request="zz-no-such 정보 전부 알려줘"))
        self.assertIsNone(got.get("next"))


if __name__ == "__main__":
    unittest.main()
