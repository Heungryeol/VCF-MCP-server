"""NSX's continuation memory handed to the conversation ledger's context box (W-779; #1025, the NSX part, step 1).

The gateway keeps, in the ledger row of an answer the user got, what the product's continuation memory held after it.
vCenter has handed its memory over since W-779 step 2; this is NSX's side of the same road (nsx_mcp.turn_context): the
document being read and where its next page starts, the remembered list's mark and how much of it was shown. Step 1
writes only -- nothing reads the value yet, so every answer is what it was.

What is pinned here is the product's half: what a call puts in a box, that a call which did not touch the memory puts
nothing, and that a server on its own (no box) answers as before. The gateway's half -- which of the slots reaches the
ledger -- is gateway/tests/test_nsx_follow_1025.py.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_turn_context_1025
"""
import asyncio
import json
import os
import time
import unittest
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
KBDIR = os.path.join(REPO, "kb", "nsx")
HAS_BUNDLE = os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR))
REST = "나머지 보여줘"
DOC = "NSX Edge 배포 방법"
LIST = "세그먼트 목록 보여줘"


def service():
    import demo_dryrun
    from nsx_mcp.config import Config
    from nsx_mcp.spec_index import ApiIndex
    from nsx_mcp.tools import ToolService
    config = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800, lean_tools=True,
                    read_only=True, spec_source="/nonexistent", kb_source=KBDIR if HAS_BUNDLE else "")
    return ToolService(config, ApiIndex(), demo_dryrun.FakeNsx())


def asked(svc, questions, box=None):
    """The answers to the questions asked one after another, and what each call left in a box of its own -- the way the
    gateway gives every call of an answer its box, seeded with what the answers before it left (every one of them
    reached the user here). `box`: False asks with no box set at all (a server on its own)."""
    from nsx_mcp import turn_context

    async def go():
        answers, slots, seed = [], [], {}
        for question in questions:
            mine = SimpleNamespace(out={}, seed=dict(seed)) if box is None else box
            token = turn_context.CONTEXT_BOX.set(mine) if mine is not False else None
            try:
                answers.append(await svc.query(request=question, limit=15))
            finally:
                if token is not None:
                    turn_context.CONTEXT_BOX.reset(token)
            slots.append(dict(mine.out).get(turn_context.TARGET) if mine is not False else None)
            if slots[-1] is not None:
                seed = {turn_context.TARGET: {"ts": time.time(), "slot": slots[-1]}}
        return answers, slots
    return asyncio.run(go())


class TestWhatAListAnswerHandsOver(unittest.TestCase):
    def test_the_mark_of_the_list_and_how_much_of_it_was_shown(self):
        from nsx_mcp import turn_context
        svc = service()
        answers, slots = asked(svc, [LIST, REST, REST, LIST])
        first, second, third, again = slots
        self.assertEqual(tuple(first), turn_context.FOLLOW_FIELDS)            # the fields, in the order of the groups
        self.assertEqual((first["list_shown"], first["list_total"]), (15, 19), answers[0].get("headline"))
        self.assertTrue(first["list_id"])
        self.assertEqual((first["kb_article"], first["kb_page"], first["last_was_kb"]), ("", {}, False))
        # The next page of the same list: the same mark, further on.
        self.assertEqual((second["list_id"], second["list_shown"], second["list_total"]), (first["list_id"], 19, 19))
        # "목록의 끝입니다": the answer changed nothing in the memory, so the call hands nothing over.
        self.assertIn("목록의 끝", str(answers[2].get("headline")))
        self.assertIsNone(third)
        # The same question again is another list: a new mark, though every other value is the first answer's.
        self.assertNotEqual(again["list_id"], first["list_id"])
        self.assertEqual({k: v for k, v in again.items() if k != "list_id"}, {k: v for k, v in first.items() if k != "list_id"})

    def test_the_rows_are_not_handed_over(self):
        # The ledger is no place for a table of the customer's names: the slot is the mark and two counts.
        svc = service()
        answers, slots = asked(svc, [LIST])
        text = json.dumps(slots[0], ensure_ascii=False)
        rows = svc.nsx.pages._rows
        self.assertEqual(len(rows), 19)
        for row in rows:
            for value in row.values():
                if isinstance(value, str) and len(value) > 3:
                    self.assertNotIn(value, text)
        self.assertLess(len(text), 200)


@unittest.skipUnless(HAS_BUNDLE, "kb/nsx bundle not in this checkout")
class TestWhatADocumentAnswerHandsOver(unittest.TestCase):
    def test_the_article_and_where_its_next_page_starts(self):
        svc = service()
        answers, slots = asked(svc, [DOC, REST])
        first, second = slots
        self.assertIn("p.2773", str(answers[0].get("headline")))
        self.assertTrue(first["last_was_kb"])
        self.assertTrue(first["kb_article"])
        self.assertEqual(first["kb_page"]["kb_id"], first["kb_article"])
        self.assertEqual((first["list_id"], first["list_shown"], first["list_total"]), ("", 0, 0))
        # "나머지 보여줘" read on: the same article, a later place.
        self.assertIn("(이어서)", str(answers[1].get("headline")))
        self.assertEqual(second["kb_article"], first["kb_article"])
        self.assertGreater((second["kb_page"]["pos"], second["kb_page"]["offset"]),
                           (first["kb_page"]["pos"], first["kb_page"]["offset"]))
        # What the slot says is what the service holds: the next "나머지" starts there.
        self.assertEqual(second["kb_page"], svc.nsx._kb_page)

    def test_a_list_after_a_document_is_what_is_continued(self):
        svc = service()
        _answers, slots = asked(svc, [DOC, LIST])
        after = slots[1]
        self.assertFalse(after["last_was_kb"])
        self.assertEqual((after["list_shown"], after["list_total"]), (15, 19))
        self.assertEqual(after["kb_article"], slots[0]["kb_article"])          # kept by the service, as before this change

    def test_what_was_handed_over_is_a_copy(self):
        svc = service()
        _answers, slots = asked(svc, [DOC])
        before = json.dumps(slots[0], sort_keys=True)
        svc.nsx._kb_page["offset"] = 999999
        svc.nsx._kb_page = {}
        self.assertEqual(json.dumps(slots[0], sort_keys=True), before)

    def test_the_same_document_asked_again_is_handed_over_again(self):
        # Not "only when the value changed": the gateway may have emptied its copy since (another product answered),
        # and the same page written again has to reach it again -- a write is a write, as in vCenter's TurnMemory.
        svc = service()
        _answers, slots = asked(svc, [DOC, DOC])
        self.assertIsNotNone(slots[1])
        self.assertEqual(slots[1], slots[0])


class TestACallThatDidNotTouchTheMemory(unittest.TestCase):
    def test_nothing_to_continue_hands_nothing_over(self):
        svc = service()
        answers, slots = asked(svc, [REST])
        self.assertEqual(answers[0].get("redirect"), "other_tool")
        self.assertEqual(slots, [None])

    def test_every_write_is_told_to_the_call_it_happens_in(self):
        from nsx_mcp import turn_context
        svc = service()

        def told(act):
            call = turn_context.begin()
            try:
                act()
                return turn_context.wrote()
            finally:
                turn_context.end(call)
        page = {"kb_id": "kb-1", "pos": 1, "offset": 0}
        once = told(lambda: svc.nsx._remember_kb("kb-1", page))
        self.assertEqual(once, {"kb_article": "kb-1", "kb_page": page, "last_was_kb": True})
        # The same values again are a write again: a call that asked the same document is the last to have answered.
        self.assertEqual(told(lambda: svc.nsx._remember_kb("kb-1", page)), once)
        listed = told(lambda: svc.nsx.pages.remember(["name"], [{"name": "a"}, {"name": "b"}, {"name": "c"}], 1, {}))
        self.assertEqual((listed["list_shown"], listed["list_total"]), (1, 3))
        self.assertTrue(listed["list_id"])
        paged = told(lambda: svc.nsx.pages.next_page(1))
        self.assertEqual(paged, {**listed, "list_shown": 2})
        self.assertEqual(told(lambda: svc.nsx.pages.move_to(1)), listed)
        # Reading is no write.
        self.assertEqual(told(lambda: (svc.nsx.follow_slot(), svc.nsx.pages.follow(), svc.nsx.pages.envelope(),
                                       svc.nsx.pages.keep(), svc.nsx._kb_article, svc.nsx._kb_page,
                                       svc.nsx._last_was_kb)), {})
        # What was told is a copy, all the way down, and a write outside a call is told to no one.
        page["pos"] = 9
        self.assertEqual(once["kb_page"]["pos"], 1)
        deep = {"kb_id": "kb-1", "seen": [1, 2]}

        def writes_then_changes():
            svc.nsx._kb_page = deep
            deep["seen"].append(3)
        self.assertEqual(told(writes_then_changes)["kb_page"]["seen"], [1, 2])
        svc.nsx._remember_kb("kb-2", {})
        self.assertEqual(turn_context.wrote(), {})

    def test_a_list_read_to_its_end_and_asked_once_more_is_no_write(self):
        from nsx_mcp import turn_context
        svc = service()
        svc.nsx.pages.remember(["name"], [{"name": "a"}], 1, {})
        call = turn_context.begin()
        try:
            _columns, page, start, total, _envelope = svc.nsx.pages.next_page(5)
            self.assertEqual((page, start, total), ([], 1, 1))
            self.assertEqual(turn_context.wrote(), {})
        finally:
            turn_context.end(call)

    def test_a_call_that_failed_hands_nothing_over(self):
        # The memory was written and then the call raised: no answer came of it, and nothing is handed over -- as before.
        from nsx_mcp import turn_context
        svc = service()

        async def breaks(request, **_kw):
            svc.nsx.pages.remember(["name"], [{"name": "a"}, {"name": "b"}], 1, {})
            raise RuntimeError("after the write")
        svc._query_in_call = breaks

        async def go():
            box = SimpleNamespace(out={})
            token = turn_context.CONTEXT_BOX.set(box)
            try:
                with self.assertRaises(RuntimeError):
                    await svc.query(request=LIST, limit=15)
            finally:
                turn_context.CONTEXT_BOX.reset(token)
            return box.out, turn_context.wrote()
        self.assertEqual(asyncio.run(go()), ({}, {}))

    def test_when_every_answer_reached_the_user_the_slot_is_the_memory_itself(self):
        # One call after another, each seeded with what the one before left: the ledger's row with the call's own
        # writes over it is what the process holds.
        from nsx_mcp import turn_context
        svc = service()
        questions = [LIST, REST, "esx99 트랜스포트 노드 상태", REST, LIST] + ([DOC, REST, LIST, REST] if HAS_BUNDLE else [])

        async def go():
            handed, seed = 0, {}
            for question in questions:
                box = SimpleNamespace(out={}, seed=dict(seed))
                token = turn_context.CONTEXT_BOX.set(box)
                try:
                    await svc.query(request=question, limit=15)
                finally:
                    turn_context.CONTEXT_BOX.reset(token)
                if turn_context.TARGET in box.out:
                    handed += 1
                    self.assertEqual(box.out[turn_context.TARGET], svc.nsx.follow_slot(), question)
                    seed = {turn_context.TARGET: {"ts": time.time(), "slot": box.out[turn_context.TARGET]}}
            return handed
        self.assertGreaterEqual(asyncio.run(go()), 4)


class TestWhatACallDidNotWriteIsTheLedgers(unittest.TestCase):
    """#1082 QA P2-1: the fields a call left alone were filled from the process's memory -- and that memory holds what
    answers the gateway asked for and dropped wrote. "Segment 포트 연결 안 됨" asked of vcenter_query drops NSX's page; the
    row of the next NSX answer, a list, carried that page's article as the one being read, and a "더 자세히" after it
    opened a document the ledger said the user had seen."""

    def row(self, slot):
        from nsx_mcp import turn_context
        return {turn_context.TARGET: {"ts": time.time(), "slot": json.loads(json.dumps(slot))}}

    def list_after(self, svc, seed):
        from nsx_mcp import turn_context
        _answers, slots = asked(svc, [LIST], box=SimpleNamespace(out={}, seed=seed))
        self.assertTrue(slots[0]["list_id"])
        self.assertEqual(slots[0]["list_total"], 19)
        self.assertFalse(slots[0]["last_was_kb"])
        return slots[0], svc.nsx.follow_slot(), turn_context

    def dropped_document(self):
        svc = service()
        svc.nsx._remember_kb("dropped", {"kb_id": "dropped", "pos": 4, "offset": 0})    # an answer nobody was shown
        return svc

    def test_a_dropped_document_does_not_ride_into_the_next_row(self):
        slot, held, _tc = self.list_after(self.dropped_document(), {})
        self.assertEqual(held["kb_article"], "dropped")                       # the process holds it, as it always did
        self.assertEqual((slot["kb_article"], slot["kb_page"]), ("", {}))     # the ledger had no row: nothing was read

    def test_the_article_the_user_saw_stays(self):
        seen = {"kb_article": "seen", "kb_page": {"kb_id": "seen", "pos": 2, "seen": [1]}, "last_was_kb": True,
                "list_id": "", "list_shown": 0, "list_total": 0}
        slot, held, _tc = self.list_after(self.dropped_document(), self.row(seen))
        self.assertEqual(held["kb_article"], "dropped")
        self.assertEqual((slot["kb_article"], slot["kb_page"]), ("seen", seen["kb_page"]))

    def test_a_group_the_gateway_emptied_stays_empty(self):
        # Another product answered after NSX's document: the row's document group is empty (handover.follow_commit).
        emptied = {"kb_article": "", "kb_page": {}, "last_was_kb": False, "list_id": "", "list_shown": 0, "list_total": 0}
        slot, held, _tc = self.list_after(self.dropped_document(), self.row(emptied))
        self.assertEqual((slot["kb_article"], slot["kb_page"]), ("", {}))

    def test_a_dropped_list_does_not_ride_into_a_document_answers_row(self):
        from nsx_mcp import turn_context
        svc = service()
        svc.nsx.pages.remember(["name"], [{"name": n} for n in "abc"], 1, {})              # a list nobody was shown
        seen = {"kb_article": "", "kb_page": {}, "last_was_kb": False, "list_id": "1765760000.000#4", "list_shown": 15, "list_total": 19}
        for seed, want in (({}, ("", 0, 0)), (self.row(seen), ("1765760000.000#4", 15, 19))):
            box = SimpleNamespace(out={}, seed=seed)
            token = turn_context.CONTEXT_BOX.set(box)
            call = turn_context.begin()
            try:
                svc.nsx._remember_kb("kb-1", {"kb_id": "kb-1", "pos": 1})
                turn_context.hand_over()
            finally:
                turn_context.end(call)
                turn_context.CONTEXT_BOX.reset(token)
            slot = box.out[turn_context.TARGET]
            self.assertEqual((slot["list_id"], slot["list_shown"], slot["list_total"]), want)
            self.assertEqual(slot["kb_article"], "kb-1")

    def test_what_this_answer_already_wrote_comes_before_the_row(self):
        from nsx_mcp import turn_context
        older = {"kb_article": "older", "kb_page": {}, "last_was_kb": False, "list_id": "", "list_shown": 0, "list_total": 0}
        box = SimpleNamespace(out={turn_context.TARGET: dict(older, kb_article="this-answer")}, seed=self.row(older))
        token = turn_context.CONTEXT_BOX.set(box)
        try:
            self.assertEqual(turn_context.last_seen()["kb_article"], "this-answer")
        finally:
            turn_context.CONTEXT_BOX.reset(token)
        self.assertEqual(turn_context.last_seen(), turn_context.EMPTY_SLOT)   # no box: nothing

    def test_a_row_that_is_not_a_row_is_no_row_and_the_row_is_not_touched(self):
        from nsx_mcp import turn_context
        for seed in ({turn_context.TARGET: "no"}, {turn_context.TARGET: {"slot": ["no"]}}, None,
                     {turn_context.TARGET: {"slot": {"kb_article": 7, "kb_page": "x", "last_was_kb": "yes", "list_shown": "many"}}}):
            box = SimpleNamespace(out={}, seed=seed)
            token = turn_context.CONTEXT_BOX.set(box)
            try:
                self.assertEqual(turn_context.last_seen(), turn_context.EMPTY_SLOT)
            finally:
                turn_context.CONTEXT_BOX.reset(token)
        page = {"kb_id": "seen", "seen": [1]}
        row = {turn_context.TARGET: {"ts": 1.0, "slot": dict(turn_context.EMPTY_SLOT, kb_article="seen", kb_page=page)}}
        box = SimpleNamespace(out={}, seed=row)
        token = turn_context.CONTEXT_BOX.set(box)
        try:
            turn_context.last_seen()["kb_page"]["seen"].append(2)             # a copy: the gateway's row is its own
        finally:
            turn_context.CONTEXT_BOX.reset(token)
        self.assertEqual(page, {"kb_id": "seen", "seen": [1]})
        self.assertEqual(turn_context.EMPTY_SLOT["kb_page"], {})


class TestTwoCallsAtTheSameTime(unittest.TestCase):
    """#1080 QA P2-1: the memory is the process's, the box is the call's. "Did this call write" was told by a count kept
    for the whole process and "what" by the memory when the call ended -- so the list another call remembered meanwhile
    went into the box of a call that had written nothing, and from there into the ledger row of its answer."""

    @staticmethod
    def slow_service(slow=("transport-node",), seconds=0.05):
        import demo_dryrun
        svc = service()

        class Slow(demo_dryrun.FakeNsx):
            async def send(self, prepared):
                if any(word in prepared.url for word in slow):
                    await asyncio.sleep(seconds)
                return await super().send(prepared)
        fake = Slow()
        for holder in (svc, svc.nsx, getattr(svc, "invoker", None)):
            for name, value in list(vars(holder).items()) if holder is not None else []:
                if isinstance(value, demo_dryrun.FakeNsx):
                    setattr(holder, name, fake)
        return svc, fake

    def test_a_call_that_wrote_nothing_takes_nothing_of_the_call_beside_it(self):
        from nsx_mcp import turn_context
        svc, fake = self.slow_service()

        async def one(question, box):
            turn_context.CONTEXT_BOX.set(box)                      # a task of its own: the variable is this call's
            return await svc.query(request=question, limit=15)

        async def go():
            missing, listed = SimpleNamespace(out={}), SimpleNamespace(out={})
            answers = await asyncio.gather(asyncio.create_task(one("esx99 트랜스포트 노드 상태", missing)),
                                           asyncio.create_task(one(LIST, listed)))
            return answers, missing, listed
        (no_node, segments), missing, listed = asyncio.run(go())
        self.assertTrue(any("transport-node" in path for path in fake.calls), fake.calls)   # the slow road was taken
        self.assertIn("없습니다", json.dumps(no_node, ensure_ascii=False))
        self.assertTrue(segments.get("ok"))
        # The list was remembered while the other call waited for NSX: it is the list call's, and only its.
        self.assertTrue(listed.out[turn_context.TARGET]["list_id"])
        self.assertEqual(listed.out[turn_context.TARGET], svc.nsx.follow_slot())
        self.assertEqual(missing.out, {})

    @unittest.skipUnless(HAS_BUNDLE, "needs the NSX KB bundle")
    def test_a_document_read_meanwhile_is_not_in_the_slot_of_the_list_call(self):
        # The list call waits for NSX; a document is read and answered meanwhile. The list call wrote its list and
        # "the last answer was no document" -- the article and its page are the other call's, and its slot keeps the
        # ledger's (no row here). The memory as it stood when the call ended would have carried the other call's article.
        from nsx_mcp import turn_context
        svc, _fake = self.slow_service(slow=("segments",))

        async def one(question, box, after=0.0):
            turn_context.CONTEXT_BOX.set(box)
            await asyncio.sleep(after)
            return await svc.query(request=question, limit=15)

        async def go():
            lst, doc = SimpleNamespace(out={}), SimpleNamespace(out={})
            await asyncio.gather(asyncio.create_task(one(LIST, lst)), asyncio.create_task(one(DOC, doc, after=0.01)))
            return lst.out[turn_context.TARGET], doc.out[turn_context.TARGET]
        lst, doc = asyncio.run(go())
        self.assertTrue(doc["kb_article"])
        self.assertTrue(doc["last_was_kb"])
        self.assertEqual((doc["list_id"], doc["list_shown"], doc["list_total"]), ("", 0, 0))    # as the document call found it
        self.assertTrue(lst["list_id"])
        self.assertEqual((lst["kb_article"], lst["kb_page"], lst["last_was_kb"]), ("", {}, False))
        # The process's memory: the list that was remembered last, and the article the other call left.
        self.assertEqual(svc.nsx.follow_slot(), {**lst, "kb_article": doc["kb_article"], "kb_page": doc["kb_page"]})

    def test_what_another_call_wrote_meanwhile_is_not_handed_over(self):
        from nsx_mcp import turn_context
        svc = service()
        page = {"kb_id": "kb-1", "pos": 1, "offset": 0}

        async def reads_a_document(box, began, go_on):
            turn_context.CONTEXT_BOX.set(box)
            call = turn_context.begin()
            try:
                began.set()
                await go_on.wait()                                 # NSX is slow; the other call runs meanwhile
                svc.nsx._remember_kb("kb-1", page)
                turn_context.hand_over()
            finally:
                turn_context.end(call)

        async def lists(box, began, go_on):
            turn_context.CONTEXT_BOX.set(box)
            await began.wait()
            call = turn_context.begin()
            try:
                svc.nsx.pages.remember(["name"], [{"name": "a"}, {"name": "b"}], 1, {})
                svc.nsx._last_was_kb = False
                turn_context.hand_over()
            finally:
                turn_context.end(call)
            go_on.set()

        async def go():
            doc, lst = SimpleNamespace(out={}), SimpleNamespace(out={})
            began, go_on = asyncio.Event(), asyncio.Event()
            await asyncio.gather(asyncio.create_task(reads_a_document(doc, began, go_on)),
                                 asyncio.create_task(lists(lst, began, go_on)))
            return doc.out[turn_context.TARGET], lst.out[turn_context.TARGET]
        doc, lst = asyncio.run(go())
        # The list call: its list, and the document fields as the ledger has them -- no row, nothing read.
        self.assertEqual((lst["list_shown"], lst["list_total"], lst["kb_article"], lst["last_was_kb"]), (1, 2, "", False))
        # The document call: its document, and the list fields as the ledger has them -- not the list remembered meanwhile.
        self.assertEqual(doc, {"kb_article": "kb-1", "kb_page": page, "last_was_kb": True,
                               "list_id": "", "list_shown": 0, "list_total": 0})
        # The process's memory holds both, as it always did: that is what the next answer reads until the ledger is read.
        self.assertEqual(svc.nsx.follow_slot(), {**doc, **{name: lst[name] for name in turn_context.FOLLOW_GROUPS["rest"]}})

    def test_what_the_call_left_alone_is_the_rows_and_a_copy_of_it(self):
        # QA of #1080, round 2, P3 asked for the copy of "what the call found" to be pinned. Since #1082 QA P2-1 there
        # is no such thing: the fields a call leaves alone are the ledger's row. Nothing the process does to its own
        # page moves them, and what is handed over is not the gateway's row itself.
        from nsx_mcp import turn_context
        svc = service()
        page = {"kb_id": "kb-1", "pos": 1, "seen": [1], "then": {"pos": 2}}
        row = dict(turn_context.EMPTY_SLOT, kb_article="kb-1", kb_page=page, last_was_kb=True)
        svc.nsx._remember_kb("kb-1", {"kb_id": "kb-1", "pos": 1, "seen": [1], "then": {"pos": 2}})
        box = SimpleNamespace(out={}, seed={turn_context.TARGET: {"ts": time.time(), "slot": row}})
        token = turn_context.CONTEXT_BOX.set(box)
        call = turn_context.begin()
        try:
            held = svc.nsx.__dict__["_held_kb_page"]
            held["seen"].append(2)                                            # the process's page, in place: no write is told
            held["then"]["pos"] = 9
            svc.nsx.pages.remember(["name"], [{"name": "a"}, {"name": "b"}], 1, {})   # the call's own write, another group
            turn_context.hand_over()
        finally:
            turn_context.end(call)
            turn_context.CONTEXT_BOX.reset(token)
        handed = box.out[turn_context.TARGET]
        self.assertEqual(handed["kb_page"], {"kb_id": "kb-1", "pos": 1, "seen": [1], "then": {"pos": 2}})
        self.assertEqual(handed["list_total"], 2)
        handed["kb_page"]["seen"].append(3)
        self.assertEqual(page["seen"], [1])                                   # the row is the gateway's own

    def test_a_call_inside_a_call_is_the_same_call(self):
        from nsx_mcp import turn_context
        svc = service()
        box = SimpleNamespace(out={})
        token = turn_context.CONTEXT_BOX.set(box)
        outer = turn_context.begin()
        try:
            svc.nsx.pages.remember(["name"], [{"name": "a"}, {"name": "b"}], 1, {})
            inner = turn_context.begin()
            self.assertIsNone(inner)
            svc.nsx._remember_kb("kb-1", {})
            turn_context.end(inner)
            self.assertEqual(sorted(turn_context.wrote()), sorted(turn_context.FOLLOW_FIELDS))
            turn_context.hand_over()
        finally:
            turn_context.end(outer)
            turn_context.CONTEXT_BOX.reset(token)
        self.assertEqual(box.out[turn_context.TARGET], svc.nsx.follow_slot())
        self.assertEqual(turn_context.wrote(), {})


class TestAServerOnItsOwn(unittest.TestCase):
    def test_with_no_box_the_answers_are_the_same(self):
        questions = [LIST, REST, REST] + ([DOC, REST] if HAS_BUNDLE else [])
        alone, none = asked(service(), questions, box=False)
        boxed, _slots = asked(service(), questions)
        self.assertEqual(none, [None] * len(questions))
        self.assertEqual(json.dumps(alone, ensure_ascii=False, sort_keys=True, default=str),
                         json.dumps(boxed, ensure_ascii=False, sort_keys=True, default=str))

    def test_a_box_that_cannot_take_the_slot_does_not_fail_the_answer(self):
        class Broken:
            @property
            def out(self):
                raise RuntimeError("no box today")
        from nsx_mcp import turn_context
        svc = service()

        async def go():
            token = turn_context.CONTEXT_BOX.set(Broken())
            try:
                return await svc.query(request=LIST, limit=15)
            finally:
                turn_context.CONTEXT_BOX.reset(token)
        self.assertIn("19개", str(asyncio.run(go()).get("headline")))

    def test_the_memory_reads_as_it_did(self):
        # The three document values are counted properties now: unset they are still "no such attribute" to getattr,
        # which tools._solution_for_last relies on, and set they read back what was written.
        from nsx_mcp.query import NsxQuery
        bare = NsxQuery.__new__(NsxQuery)
        self.assertIs(getattr(bare, "_last_was_kb", False), False)
        with self.assertRaises(AttributeError):
            bare._kb_page
        svc = service()
        self.assertEqual((svc.nsx._kb_article, svc.nsx._kb_page, svc.nsx._last_was_kb), ("", {}, False))


class TestTheFieldsAreOneList(unittest.TestCase):
    def test_the_slot_the_groups_and_the_field_list_agree(self):
        from nsx_mcp import turn_context
        svc = service()
        self.assertEqual(tuple(svc.nsx.follow_slot()), turn_context.FOLLOW_FIELDS)
        self.assertEqual(sorted(n for names in turn_context.FOLLOW_GROUPS.values() for n in names),
                         sorted(turn_context.FOLLOW_FIELDS))
        self.assertEqual(set(turn_context.FOLLOW_GROUPS), {"doc", "rest"})
        self.assertIn(":", turn_context.TARGET)          # no vCenter copy is keyed so: a domain name has no colon

    def test_publish_hands_over_its_own_copy_of_the_six_fields(self):
        from nsx_mcp import turn_context
        slot = {"kb_article": "kb-1", "kb_page": {"kb_id": "kb-1", "pos": 3, "offset": 0, "seen": [1, 2]},
                "last_was_kb": True, "list_id": "", "list_shown": 0, "list_total": 0, "rows": [{"name": "seg-a"}]}
        box = SimpleNamespace(out={})
        token = turn_context.CONTEXT_BOX.set(box)
        try:
            turn_context.publish(slot)
        finally:
            turn_context.CONTEXT_BOX.reset(token)
        handed = box.out[turn_context.TARGET]
        self.assertEqual(tuple(handed), turn_context.FOLLOW_FIELDS)          # nothing but the fields: no "rows"
        slot["kb_page"]["seen"].append(3)
        slot["kb_article"] = "kb-2"
        self.assertEqual(handed["kb_page"]["seen"], [1, 2])
        self.assertEqual(handed["kb_article"], "kb-1")
        turn_context.publish(slot)                                           # no box set: nothing happens
        self.assertEqual(box.out[turn_context.TARGET], handed)

    def test_two_memories_never_share_a_mark(self):
        from nsx_mcp.shape import PageMemory
        marks = set()
        for _ in range(3):
            memory = PageMemory()
            self.assertEqual(memory.follow(), ("", 0, 0))
            for _n in range(50):
                memory.remember(["name"], [{"name": "a"}], 1, {})
                marks.add(memory.follow()[0])
        self.assertEqual(len(marks), 150)

    def test_a_list_with_no_row_is_no_list_to_continue(self):
        # "0개" was the answer: next_page has nothing to give, and the slot says so -- no mark, though one was made.
        from nsx_mcp.shape import PageMemory
        memory = PageMemory()
        memory.remember(["name"], [{"name": "a"}], 1, {})
        self.assertTrue(memory.follow()[0])
        memory.remember(["name"], [], 0, {})
        self.assertIsNone(memory.next_page(5))
        self.assertEqual(memory.follow(), ("", 0, 0))


if __name__ == "__main__":
    unittest.main()
