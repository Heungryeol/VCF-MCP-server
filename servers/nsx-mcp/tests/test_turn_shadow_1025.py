"""NSX's continuation memory compared with the conversation ledger's (W-779; #1025, the NSX part, step 2: the shadow).

Step 1 put NSX's slot in the ledger's follow column. This step looks, without touching an answer, at how often the memory
NSX answers from is not the one the ledger says the user last saw: the first time a call reads a group of the memory --
the document being read ("nsx.doc"), the remembered list ("nsx.rest") -- its value and the ledger's go into the box
(`box.compared`), and the gateway counts and logs them (handover.follow_shadow_report). A difference is an NSX answer the
gateway asked for and dropped, another product's answer in between, or a restart; the step after this one makes NSX read
the ledger's value there.

What is pinned here is the product's half: when a comparison is made, what it holds, and that the answer is the same with
it. The flows through the gateway are gateway/tests/test_nsx_shadow_1025.py.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_turn_shadow_1025
"""
import asyncio
import json
import os
import time
import unittest
from unittest import mock
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
KBDIR = os.path.join(REPO, "kb", "nsx")
HAS_BUNDLE = os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR))
REST = "나머지 보여줘"
DOC = "NSX Edge 배포 방법"
LIST = "세그먼트 목록 보여줘"
NSX = "nsx:"


def service():
    import demo_dryrun
    from nsx_mcp.config import Config
    from nsx_mcp.spec_index import ApiIndex
    from nsx_mcp.tools import ToolService
    config = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800, lean_tools=True,
                    read_only=True, spec_source="/nonexistent", kb_source=KBDIR if HAS_BUNDLE else "")
    return ToolService(config, ApiIndex(), demo_dryrun.FakeNsx())


def a_box(seed=None, shadow=True, read=()):
    """A box as the gateway's is, as far as this server looks at it."""
    return SimpleNamespace(seed=dict(seed or {}), out={}, shadow=shadow, read=frozenset(read), compared=[])


def ask(svc, question, box):
    from nsx_mcp import turn_context

    async def go():
        token = turn_context.CONTEXT_BOX.set(box) if box is not None else None
        try:
            return await svc.query(request=question, limit=15)
        finally:
            if token is not None:
                turn_context.CONTEXT_BOX.reset(token)
    return asyncio.run(go())


def conversation(svc, questions, shadow=True, keep=lambda n, out: True, read=()):
    """The questions asked one after another the way the gateway does it: every call a box of its own, seeded with what
    the answers so far left -- of the calls `keep` says reached the user. [(answer, the box's comparisons)]."""
    seed, got = {}, []
    for n, question in enumerate(questions):
        box = a_box(seed, shadow=shadow, read=read)
        out = ask(svc, question, box)
        got.append((out, list(box.compared)))
        if NSX in box.out and keep(n, out):
            seed = {NSX: {"ts": time.time(), "slot": box.out[NSX]}}
    return got


@unittest.skipUnless(HAS_BUNDLE, "kb/nsx bundle not in this checkout")
class TestTheDocumentBeingRead(unittest.TestCase):
    def test_what_the_user_saw_is_what_is_read_on(self):
        got = conversation(service(), [DOC, REST, REST])
        first, second, third = (lines for _out, lines in got)
        # The first question looks at the article being read (there is none) before it answers: both sides nothing.
        self.assertEqual([(t, g, same, mine, theirs) for t, g, _m, same, mine, theirs, _a, _s in first],
                         [(NSX, "nsx.doc", True, None, None)])
        for lines, (out, _lines) in ((second, got[0]), (third, got[1])):
            self.assertEqual(len(lines), 1)
            target, group, method, same, mine, theirs, seed_age, slot_age = lines[0]
            self.assertEqual((target, group, method, same), (NSX, "nsx.doc", "last_was_kb", True))
            self.assertEqual(mine, theirs)
            self.assertEqual(sorted(mine), ["kb_article", "kb_page", "last_was_kb"])
            self.assertTrue(0 <= seed_age < 60)
            self.assertIsNone(slot_age)
        self.assertNotEqual(second[0][4]["kb_page"], third[0][4]["kb_page"])        # each "나머지" from where the last stopped

    def test_an_answer_the_user_never_got_shows_as_a_difference(self):
        # The second question is one the gateway asked and dropped: NSX's memory moved, the ledger's did not.
        got = conversation(service(), [DOC, "Tier-1 게이트웨이 추가 방법", REST], keep=lambda n, out: n != 1)
        (shown, _a), (dropped, _b), (rest, lines) = got
        self.assertIn("p.3133", str(dropped.get("headline")))
        self.assertIn("p.3133", str(rest.get("headline")))                          # the answer is main's: the page not seen
        target, group, method, same, mine, theirs, _age, _slot = lines[0]
        self.assertEqual((group, method, same), ("nsx.doc", "last_was_kb", False))
        self.assertNotEqual(mine["kb_article"], theirs["kb_article"])
        self.assertIn("p.2773", str(shown.get("headline")))

    def test_a_dropped_answer_with_no_row_before_it(self):
        got = conversation(service(), [DOC, REST], keep=lambda n, out: False)
        _out, lines = got[1]
        self.assertEqual([(g, same, theirs) for _t, g, _m, same, _mine, theirs, _a, _s in lines], [("nsx.doc", False, None)])
        self.assertTrue(lines[0][4]["last_was_kb"])
        self.assertIsNone(lines[0][6])                                              # no row: no age

    def test_a_restart_shows_as_the_product_having_nothing(self):
        first_box = a_box()
        ask(service(), DOC, first_box)
        seed = {NSX: {"ts": time.time() - 5, "slot": first_box.out[NSX]}}       # the row of the answer, five seconds old
        restarted = service()                                                       # a new process: its memory is empty
        box = a_box(seed)
        out = ask(restarted, REST, box)
        self.assertEqual(out.get("redirect"), "other_tool")                         # main's answer: nothing to continue
        doc = [line for line in box.compared if line[1] == "nsx.doc"]
        self.assertEqual([(same, mine) for _t, _g, _m, same, mine, _theirs, _a, _s in doc], [(False, None)])
        self.assertTrue(doc[0][5]["kb_article"])
        self.assertTrue(4 < doc[0][6] < 60)

    def test_the_document_path_reads_the_article_too(self):
        # Not only "나머지": a new question is first looked up in the document being read (a section name, a line of it).
        got = conversation(service(), [DOC, "Tier-1 게이트웨이 추가 방법"])
        _out, lines = got[1]
        self.assertEqual([(g, m, same) for _t, g, m, same, _mine, _theirs, _a, _s in lines], [("nsx.doc", "kb_article", True)])


class TestTheRememberedList(unittest.TestCase):
    def test_the_list_the_user_saw_is_the_one_paged(self):
        got = conversation(service(), [LIST, REST])
        _out, lines = got[1]
        by_group = {g: (m, same, mine, theirs) for _t, g, m, same, mine, theirs, _a, _s in lines}
        self.assertEqual(sorted(by_group), ["nsx.doc", "nsx.rest"])
        method, same, mine, theirs = by_group["nsx.rest"]
        self.assertEqual((method, same), ("next_page", True))
        self.assertEqual((mine["list_shown"], mine["list_total"]), (15, 19))
        self.assertEqual(mine, theirs)
        self.assertEqual(by_group["nsx.doc"][1:], (True, None, None))               # no document on either side

    def test_a_list_the_user_never_got(self):
        svc = service()
        got = conversation(svc, [LIST, "전송 노드 목록 보여줘", REST], keep=lambda n, out: n != 1)
        _out, lines = got[2]
        rest = [line for line in lines if line[1] == "nsx.rest"][0]
        self.assertFalse(rest[3])
        self.assertNotEqual(rest[4]["list_id"], rest[5]["list_id"])
        self.assertEqual((rest[5]["list_shown"], rest[5]["list_total"]), (15, 19))  # what the user saw: the segments

    def test_a_list_past_its_time_is_no_list_on_either_side(self):
        svc = service()
        box = a_box()
        ask(svc, LIST, box)
        old = {NSX: {"ts": time.time() - 700, "slot": box.out[NSX]}}                # the row of an answer 700 s ago
        svc.nsx.pages._stamp -= 700                                                 # ... and the memory of it, as old
        later = a_box(old)
        out = ask(svc, REST, later)
        self.assertEqual(out.get("redirect"), "other_tool")
        rest = [line for line in later.compared if line[1] == "nsx.rest"]
        self.assertEqual([(same, mine, theirs, age) for _t, _g, _m, same, mine, theirs, age, _s in rest], [(True, None, None, None)])
        # The memory fresh and the row old (the ledger restored after a restart would not be; a clock set back is): differ.
        svc.nsx.pages._stamp = time.time()
        fresh = a_box(old)
        ask(svc, REST, fresh)
        rest = [line for line in fresh.compared if line[1] == "nsx.rest"]
        self.assertEqual([(same, theirs) for _t, _g, _m, same, _mine, theirs, _a, _s in rest], [(False, None)])

    def test_a_document_read_on_does_not_look_at_the_list(self):
        if not HAS_BUNDLE:
            self.skipTest("kb/nsx bundle not in this checkout")
        got = conversation(service(), [LIST, DOC, REST])
        _out, lines = got[2]
        self.assertEqual([g for _t, g, *_ in lines], ["nsx.doc"])


class TestWhenNothingIsCompared(unittest.TestCase):
    def test_a_box_that_does_not_ask(self):
        got = conversation(service(), [LIST, REST], shadow=False)
        self.assertEqual([lines for _out, lines in got], [[], []])

    def test_a_group_the_box_reads_from_the_ledger(self):
        got = conversation(service(), [LIST, REST], read=("nsx.doc", "nsx.rest"))
        self.assertEqual([lines for _out, lines in got], [[], []])
        got = conversation(service(), [LIST, REST], read=("nsx.rest", "doc", "rest"))       # vCenter's names are not ours
        self.assertEqual([[g for _t, g, *_ in lines] for _out, lines in got], [["nsx.doc"], ["nsx.doc"]])

    def test_the_first_read_of_a_call_and_no_other(self):
        from nsx_mcp import turn_context
        svc = service()
        box = a_box()
        token = turn_context.CONTEXT_BOX.set(box)
        try:
            call = turn_context.begin()
            try:
                _ = (svc.nsx._last_was_kb, svc.nsx._kb_article, svc.nsx._kb_page, svc.nsx._last_was_kb)
                svc.nsx._compare_list("next_page")
                svc.nsx._compare_list("next_page")
            finally:
                turn_context.end(call)
        finally:
            turn_context.CONTEXT_BOX.reset(token)
        self.assertEqual([(g, m) for _t, g, m, *_ in box.compared], [("nsx.doc", "last_was_kb"), ("nsx.rest", "next_page")])

    def test_a_group_the_call_wrote_before_it_read_it(self):
        from nsx_mcp import turn_context
        svc = service()
        box = a_box({NSX: {"ts": time.time(), "slot": dict(svc.nsx.follow_slot(), kb_article="seen", last_was_kb=True)}})
        token = turn_context.CONTEXT_BOX.set(box)
        try:
            call = turn_context.begin()
            try:
                svc.nsx._remember_kb("kb-1", {"kb_id": "kb-1", "pos": 1, "offset": 0})     # the call's own answer
                svc.nsx.pages.remember(["name"], [{"name": "a"}, {"name": "b"}], 1, {})
                _ = svc.nsx._kb_article                                               # ... read back: its own, not compared
                svc.nsx._compare_list("next_page")
                self.assertFalse(turn_context.unread("doc"))
            finally:
                turn_context.end(call)
        finally:
            turn_context.CONTEXT_BOX.reset(token)
        self.assertEqual(box.compared, [])

    def test_what_another_call_wrote_meanwhile_is_still_compared(self):
        # #1080 QA P2-1, the shadow's side: "this call wrote the group before it read it" was told by a count kept for
        # the whole process, so a write of a call running at the same time made this call skip its comparison -- the
        # one case the shadow is there to see (the memory was changed under the conversation).
        from nsx_mcp import turn_context
        svc = service()
        seen = dict(svc.nsx.follow_slot(), kb_article="seen", kb_page={"kb_id": "seen", "pos": 1}, last_was_kb=True)
        box = a_box({NSX: {"ts": time.time(), "slot": seen}})

        async def reads(began, go_on):
            turn_context.CONTEXT_BOX.set(box)
            call = turn_context.begin()
            try:
                began.set()
                await go_on.wait()
                _ = svc.nsx._last_was_kb
            finally:
                turn_context.end(call)

        async def writes(began, go_on):
            await began.wait()
            call = turn_context.begin()
            try:
                svc.nsx._remember_kb("kb-other", {"kb_id": "kb-other", "pos": 3, "offset": 0})
            finally:
                turn_context.end(call)
            go_on.set()

        async def go():
            began, go_on = asyncio.Event(), asyncio.Event()
            await asyncio.gather(asyncio.create_task(reads(began, go_on)), asyncio.create_task(writes(began, go_on)))
        asyncio.run(go())
        self.assertEqual([(g, same, mine["kb_article"], theirs["kb_article"]) for _t, g, _m, same, mine, theirs, *_ in box.compared],
                         [("nsx.doc", False, "kb-other", "seen")])

    @unittest.skipUnless(HAS_BUNDLE, "kb/nsx bundle not in this checkout")
    def test_a_dropped_document_opened_two_answers_later_is_still_told(self):
        # QA of #1082, P2-1. A document the gateway asked for and dropped, then a list the user did get, then "더 자세히":
        # NSX opens the dropped document. The list's row used to carry that document's article (step 1 filled what the
        # call did not write from the process's memory), so the ledger called it seen and the shadow had no line here --
        # at the very read it is there for.
        svc = service()
        got = conversation(svc, [DOC, LIST, "더 자세히 알려줘"], keep=lambda n, out: n != 0)
        self.assertIn("19개", str(got[1][0].get("headline")))
        doc = [line for line in got[2][1] if line[1] == "nsx.doc"]
        self.assertEqual([(same, theirs) for _t, _g, _m, same, _mine, theirs, *_ in doc], [(False, None)])
        self.assertTrue(doc[0][4]["kb_article"])                              # the product holds the dropped article

    def test_a_value_that_cannot_be_made_does_not_fail_the_answer(self):
        # QA of #1082, P3-1. The value to compare was made outside the comparison's guard and on every call: with it
        # failing, "세그먼트 목록 보여줘" and "나머지 보여줘" failed -- under the shadow, and on a server of its own.
        from nsx_mcp import turn_context
        made = []

        def broken(group, slot):
            made.append(group)
            raise RuntimeError("no value")
        with mock.patch.object(turn_context, "group_value", broken):
            for box in (a_box(), a_box(shadow=False), None):
                del made[:]
                svc = service()
                self.assertIn("19개", str(ask(svc, LIST, box).get("headline")))
                self.assertIn("16~19번째", str(ask(svc, REST, box).get("headline")))
                if box is None or not box.shadow:
                    self.assertEqual(made, [])                                # nobody compares: nothing is made
                else:
                    self.assertTrue(made)
                    self.assertEqual(box.compared, [])

    def test_outside_a_call_and_on_a_server_of_its_own(self):
        from nsx_mcp import turn_context
        svc = service()
        box = a_box()
        token = turn_context.CONTEXT_BOX.set(box)
        try:
            _ = svc.nsx._kb_article                       # no call began: nothing to compare with
            turn_context.compare("doc", "kb_article", None)
            self.assertFalse(turn_context.unread("doc"))
        finally:
            turn_context.CONTEXT_BOX.reset(token)
        self.assertEqual(box.compared, [])
        out = ask(svc, LIST, None)                        # no box at all
        self.assertIn("19개", str(out.get("headline")))

    def test_a_call_ends_with_its_answer(self):
        # Two questions in one task: after the first returns no call is open, and the second is a call of its own.
        from nsx_mcp import turn_context
        svc = service()
        box = a_box()

        async def go():
            token = turn_context.CONTEXT_BOX.set(box)
            try:
                await svc.query(request=LIST, limit=15)
                between = (turn_context.unread("doc"), turn_context.unread("rest"))
                _ = svc.nsx._last_was_kb                    # read between two calls: not a call's read
                lines = len(box.compared)
                await svc.query(request=REST, limit=15)
                return between, lines
            finally:
                turn_context.CONTEXT_BOX.reset(token)
        between, lines = asyncio.run(go())
        self.assertEqual(between, (False, False))
        self.assertEqual(lines, 1)
        self.assertEqual([g for _t, g, *_ in box.compared], ["nsx.doc", "nsx.doc", "nsx.rest"])

    def test_looking_at_the_memory_for_the_ledger_is_no_read(self):
        from nsx_mcp import turn_context
        svc = service()
        box = a_box()
        token = turn_context.CONTEXT_BOX.set(box)
        try:
            call = turn_context.begin()
            try:
                svc.nsx.follow_slot(), svc.nsx.pages.follow(), turn_context.wrote()
                self.assertTrue(turn_context.unread("doc"))
                self.assertTrue(turn_context.unread("rest"))
            finally:
                turn_context.end(call)
        finally:
            turn_context.CONTEXT_BOX.reset(token)
        self.assertEqual(box.compared, [])

    def test_a_box_that_cannot_take_the_line_does_not_fail_the_answer(self):
        box = SimpleNamespace(seed={NSX: "not a row"}, out={}, shadow=True, read=frozenset())      # no `compared` at all
        out = ask(service(), LIST, box)
        self.assertIn("19개", str(out.get("headline")))
        self.assertIn(NSX, box.out)


class TestTheLineIsItsOwn(unittest.TestCase):
    def test_the_values_of_a_line_are_copies(self):
        # The seed is the gateway's own record of the turn and the memory goes on being written: a line holds neither.
        from nsx_mcp import turn_context
        svc = service()
        svc.nsx._remember_kb("kb-1", {"kb_id": "kb-1", "pos": 1, "offset": 0, "seen": [1]})
        row = dict(svc.nsx.follow_slot(), kb_page={"kb_id": "kb-1", "pos": 2, "offset": 0, "seen": [1, 2]})
        box = a_box({NSX: {"ts": time.time(), "slot": row}})
        token = turn_context.CONTEXT_BOX.set(box)
        try:
            call = turn_context.begin()
            try:
                _ = svc.nsx._last_was_kb
            finally:
                turn_context.end(call)
        finally:
            turn_context.CONTEXT_BOX.reset(token)
        _t, _g, _m, same, mine, theirs, _a, _s = box.compared[0]
        self.assertFalse(same)
        row["kb_page"]["seen"].append(3)
        svc.nsx._kb_page["seen"].append(9)
        self.assertEqual(theirs["kb_page"]["seen"], [1, 2])
        self.assertEqual(mine["kb_page"]["seen"], [1])


class TestTheAnswerIsTheSame(unittest.TestCase):
    def test_with_the_shadow_and_without(self):
        questions = [LIST, REST, REST] + ([DOC, REST, "Tier-1 게이트웨이 추가 방법", REST, LIST, REST] if HAS_BUNDLE else [])
        plain = [out for out, _lines in conversation(service(), questions, shadow=False)]
        seen = conversation(service(), questions)
        dropped = conversation(service(), questions, keep=lambda n, out: n % 2 == 0)       # every other answer "dropped"

        def text(outs):
            return json.dumps(outs, ensure_ascii=False, sort_keys=True, default=str)
        self.assertEqual(text([out for out, _lines in seen]), text(plain))
        self.assertEqual(text([out for out, _lines in dropped]), text(plain))
        self.assertTrue(any(not line[3] for _out, lines in dropped for line in lines))      # and there were differences to see
        self.assertFalse(any(not line[3] for _out, lines in seen for line in lines))


class TestWhatAGroupHolds(unittest.TestCase):
    def test_nothing_is_none(self):
        from nsx_mcp import turn_context
        empty = {"kb_article": "", "kb_page": {}, "last_was_kb": False, "list_id": "", "list_shown": 0, "list_total": 0}
        self.assertIsNone(turn_context.group_value("doc", empty))
        self.assertIsNone(turn_context.group_value("rest", empty))
        self.assertIsNone(turn_context.group_value("doc", {}))
        # A miss is the last answer ("문서의 끝입니다" follows it): something, though no article and no page.
        self.assertEqual(turn_context.group_value("doc", dict(empty, last_was_kb=True)),
                         {"kb_article": "", "kb_page": {}, "last_was_kb": True})
        # The article kept after a list answer is something too: "더 자세히" reads on from it.
        self.assertEqual(turn_context.group_value("doc", dict(empty, kb_article="kb-1"))["kb_article"], "kb-1")
        self.assertEqual(turn_context.group_value("rest", dict(empty, list_id="1.0#1", list_shown=3, list_total=9)),
                         {"list_id": "1.0#1", "list_shown": 3, "list_total": 9})
        self.assertEqual(turn_context.GROUP_PREFIX, "nsx.")


if __name__ == "__main__":
    unittest.main()
