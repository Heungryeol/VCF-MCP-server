"""A Turn made while the ledger's file rested reads the follow again (W-779; the admin's decision on #1083, 4).

The file rests for ledger.BACKOFF_SECONDS after a failure, and what is read in that minute is {}. A conversation whose
Turn is made in it -- first seen by this process, or back after TURNS_KEPT others -- started with no follow and kept
that for as long as the Turn lived: the product was told "nothing to go on with" for a list the file still held, and the
first answer written after the rest covered the file's row. Now such a Turn is marked (Turn.unread) and the file is read
at the first question it can be read at; what the answers in between ended is ended in what is read, as follow_commit
would have ended it answer by answer (handover.follow_late).

Both products' slots pass the same code: vCenter's six groups, read by default, and NSX's two, read where they are
named (BRCM_LEDGER_FOLLOW_GROUPS). The lab is the one of test_nsx_read_1025.
"""
import os
import time
import sqlite3
import unittest
from unittest import mock

import test_gateway as TG
import test_nsx_read_1025 as R
from brcm_mcp import backends, handover, ledger

N, V = R.N, R.V
NSX = R.NSX
VMS, EDGE, SEGMENTS, REST, NSX_REST, NOTHING, DROPPED = (R.VMS, R.EDGE, R.SEGMENTS, R.REST, R.NSX_REST, R.NOTHING,
                                                         R.DROPPED)
VM_REST = "VM 나머지 보여줘"
SEGMENT_REST = "세그먼트 나머지 보여줘"
DETAIL = "더 자세히"
READ = R.READ


def gone(made):
    made._turns.clear()


def resting(made):
    ledger.get().failed("write", RuntimeError("the lab's"))


def rested(made):
    ledger.get()._paused_until = 0.0


class _Unreadable:
    def execute(self, *args, **kw):
        raise sqlite3.OperationalError("the lab's: the file cannot be read")


def unreadable(made):
    book = ledger.get()
    book._whole, book._db = book._db, _Unreadable()
    book._paused_until = 0.0


def readable(made):
    book = ledger.get()
    book._db = book._whole
    book._paused_until = 0.0


def window(at):
    """The Turn gone and the file resting when question `at` is asked; the file working again at the next."""
    return {at: [gone, resting], at + 1: [rested]}


class TestTheFileIsReadAtTheNextQuestion(unittest.TestCase):
    setUpClass = classmethod(lambda cls: TG.TestTheLifecycleTableIsADocumentAnswer.setUpClass.__func__(cls))
    ask_in_turn = TG.TestTheLifecycleTableIsADocumentAnswer.ask_in_turn
    run_flow = R.TestTheReadThroughTheGateway.run_flow

    def both(self, flow, at, groups):
        """The answers with nothing in the way, and with question `at` asked in the window."""
        whole, _calls, _rows = self.run_flow(flow, groups=groups)
        texts, _calls, rows = self.run_flow(flow, groups=groups, before=window(at))
        self.assertEqual(len(rows), len(flow) - 1)                           # the answer of that minute is not recorded
        return whole, texts

    def test_a_list_the_file_holds_is_read_on(self):
        # The question of the window is another product's: its answer does not need the follow, the one after it does.
        cells = [("vCenter's list, its groups read as by default", [(V, VMS), (N, EDGE), (V, VM_REST)], None, "16~30번째"),
                 ("vCenter's list, NSX's groups read too", [(V, VMS), (N, EDGE), (V, VM_REST)], READ, "16~30번째"),
                 ("NSX's list", [(N, SEGMENTS), (V, VMS), (N, SEGMENT_REST)], READ, "16~19번째")]
        for name, flow, groups, rows in cells:
            with self.subTest(name):
                whole, texts = self.both(flow, 1, groups)
                self.assertIn(rows, texts[2])
                self.assertEqual(texts[1:], whole[1:])
        # Both at once: one read gives each product its own list back.
        flow = [(V, VMS), (N, SEGMENTS), (V, VM_REST), (N, SEGMENT_REST)]
        for groups in (None, READ):
            with self.subTest("a list of each", groups=groups):
                whole, texts = self.both(flow, 1, groups)
                self.assertIn("16~30번째", texts[2])
                self.assertIn("16~19번째", texts[3])
                self.assertEqual(texts[1:], whole[1:])

    def test_what_the_answer_in_between_ended_stays_ended(self):
        # The slot the file gives back is not the one the user was left with: an answer has been shown since, and it
        # was another product's. What follow_commit empties at such an answer is emptied in the slot read late.
        asked, _calls, _rows = self.run_flow([(V, DROPPED), (V, DETAIL)])
        self.assertIn("KB 324542", asked[1])                                 # "더 자세히" has a document to open ...
        for groups in (None, READ):
            with self.subTest("vCenter's document", groups=groups):
                whole, texts = self.both([(V, DROPPED), (N, SEGMENTS), (V, DETAIL)], 1, groups)
                self.assertNotIn("KB 324542", texts[2])                      # ... and not after NSX's list
                self.assertEqual(texts[1:], whole[1:])
        with self.subTest("NSX's document"):
            whole, texts = self.both([(N, EDGE), (V, VMS), (N, NSX_REST)], 1, READ)
            self.assertIn(NOTHING, texts[2])
            self.assertEqual(texts[1:], whole[1:])
        with self.subTest("the list NSX's document stood over"):
            whole, texts = self.both([(N, SEGMENTS), (N, EDGE), (V, VMS), (N, NSX_REST)], 2, READ)
            self.assertIn(NOTHING, texts[3])
            self.assertNotIn("16~19번째", texts[3])
            self.assertEqual(texts[2:], whole[2:])

    def test_the_slot_an_answer_wrote_meanwhile_is_the_newer_one(self):
        # NSX answered in the window with a document: that is what "나머지" goes on with, not the list in the file's row.
        whole, texts = self.both([(N, SEGMENTS), (N, EDGE), (N, REST)], 1, READ)
        self.assertIn("(이어서)", texts[2])
        self.assertNotIn("16~19번째", texts[2])
        self.assertEqual(texts[1:], whole[1:])

    def test_asked_in_the_window_and_again_after_it(self):
        # In the window the follow has not been read, and an empty follow there means "not read", not "nothing": the box
        # reads nothing, and the products answer from their own memory, as with the follow off (QA r1 of #1093, F-3 --
        # it was "nothing to go on with", worse than off). When the file is back the answers go on from what the window
        # showed: the same pages as with nothing in the way.
        cells = [("vCenter's list", [(V, VMS), (V, VM_REST), (V, VM_REST)], (None, READ), ("16~30번째", "31~45번째")),
                 ("NSX's document", [(N, EDGE), (N, REST), (N, REST)], (None, READ), ("(이어서)", "(이어서)"))]
        for name, flow, settings, (first, second) in cells:
            for groups in settings:
                with self.subTest(name, groups=groups):
                    whole, texts = self.both(flow, 1, groups)
                    self.assertNotIn(NOTHING, texts[1])
                    self.assertIn(first, texts[1])
                    self.assertIn(second, texts[2])
                    self.assertEqual(texts[2], whole[2])                    # read on from the window, not from before it

    def test_in_the_window_the_list_the_product_holds_goes_on(self):
        # QA r1 of #1093, F-3, its three flows: what the follow off answers, the window answers too. "VM 나머지" after NSX's
        # document is vCenter's next rows (it was NSX's page, handed on: vCenter had nothing to read), and "더 자세히"
        # after a question vCenter answered is its KB.
        for groups in (None, READ):
            with self.subTest("the list, another product's answer in the window", groups=groups):
                texts, calls, _rows = self.run_flow([(V, VMS), (N, EDGE), (V, VM_REST)], groups=groups,
                                                    before={1: [gone, resting]})
                self.assertIn("16~30번째", texts[2])
                self.assertNotIn("p.2773", texts[2])
                self.assertEqual(calls, ["vcenter", "nsx", "vcenter"])
            with self.subTest("the list asked twice in the window", groups=groups):
                texts, _calls, _rows = self.run_flow([(V, VMS), (V, VM_REST), (V, VM_REST)], groups=groups,
                                                     before={1: [gone, resting]})
                self.assertIn("16~30번째", texts[1])
                self.assertIn("31~45번째", texts[2])
            with self.subTest("more detail after a question in the window", groups=groups):
                texts, _calls, _rows = self.run_flow([(V, R.DROPPED), (V, R.PNIC), (V, DETAIL)], groups=groups,
                                                     before={1: [gone, resting]})
                self.assertIn("KB 324542", texts[2])

    def test_a_list_nsx_was_called_about_in_the_window_is_read_on(self):
        # It was the limit (#1093): NSX called in the window came with no row for its list and dropped its rows, and the
        # slot read late named a list NSX no longer held. With the box reading nothing in the window NSX keeps its rows
        # and writes where it is: the list goes on as with nothing in the way.
        cells = [("asked to go on", [(N, SEGMENTS), (N, REST), (N, REST)], ("16~19번째", "목록의 끝")),
                 ("asked something else", [(N, SEGMENTS), (N, R.PNIC), (N, SEGMENT_REST)], (None, "16~19번째"))]
        for name, flow, (first, second) in cells:
            with self.subTest(name):
                whole, texts = self.both(flow, 1, READ)
                if first:
                    self.assertIn(first, texts[1])
                self.assertIn(second, texts[2])
                self.assertEqual(texts[1:], whole[1:])

    def test_a_read_that_fails_again_is_made_at_the_question_after(self):
        flow = [(V, VMS), (N, EDGE), (N, SEGMENTS), (V, VM_REST)]
        whole, _calls, _rows = self.run_flow(flow)
        for groups in (None, READ):
            with self.subTest(groups=groups):
                texts, _calls, rows = self.run_flow(flow, groups=groups,
                                                    before={1: [gone, resting], 2: [unreadable], 3: [readable]})
                self.assertEqual(len(rows), 2)                               # neither answer in between has a row
                self.assertIn("16~30번째", texts[3])
                self.assertEqual(texts[1:], whole[1:])

    def test_only_a_turn_made_in_the_window_reads_again(self):
        seen, reads = [], []

        def note(made):
            seen.extend(turn.unread for turn in made._turns.values())

        def counted(made):
            book = ledger.get()
            read = book.last_follow
            # the reads that reach the file: while it rests the answer is {} without one
            book.last_follow = lambda *args, **kw: (book.paused() or reads.append(1), read(*args, **kw))[1]

        # A Turn that was there when the file began to rest keeps what it holds: one read, when it was made.
        self.run_flow([(V, VMS), (N, EDGE), (V, VM_REST)],
                      before={0: [counted], 1: [note, resting], 2: [note, rested, note]})
        self.assertEqual((seen, len(reads)), ([None, None, None], 1))
        del seen[:], reads[:]
        # One made in the window: marked with the answers since, read once more, and not again after that.
        self.run_flow([(V, VMS), (N, EDGE), (V, VM_REST), (V, VM_REST)],
                      before={0: [counted], 1: [gone, resting], 2: [note, rested], 3: [note]})
        self.assertEqual((seen, len(reads)), ([{"by": {"nsx"}, "wrote": None}, None], 2))
        del seen[:], reads[:]

        def off(made):
            os.environ["BRCM_LEDGER_FOLLOW"] = "off"                         # run_flow sets its own environment first

        with mock.patch.dict(os.environ):
            self.run_flow([(V, VMS), (N, EDGE), (V, VM_REST)], before={1: [off, gone, resting], 2: [note, rested]})
        self.assertEqual(seen, [None])                                       # no follow: nothing to read later


class TestWhatIsTakenFromTheFile(unittest.TestCase):
    """handover.follow_late on a Turn of its own: which slots are taken and what is emptied in them."""
    COPY = "ks-b"

    def setUp(self):
        self.cls = backends.turn_context()[1]
        self.groups = backends.nsx_turn_context()[2]
        if self.cls is None or not self.groups:
            self.skipTest("the products are not installed beside the gateway")
        self.vcenter = {"last_kb": "324542", "last_was_kb": True, "kb_page": {"pos": 2}, "last_list": "vms",
                        "rest_page": 2, "last_question": "esx10 왜 느려", "question_at": 100.0, "solution_reply": "a",
                        "why_reply": "b", "name": "esx10"}
        self.nsx = dict(R.TestWhichSlotIsTheUsers.DOC, list_id="segments", list_shown=15, list_total=19)
        self.found = {"": {"ts": 11.0, "slot": dict(self.vcenter)}, NSX: {"ts": 12.0, "slot": dict(self.nsx)},
                      self.COPY: {"ts": 13.0, "slot": {"last_kb": "9"}}}

    def late(self, by, wrote=None, held=None):
        turn = handover.Turn()
        turn.follow.update(held or {})
        turn.unread = {"by": set(by), "wrote": wrote}
        handover.follow_late(turn, self.found)
        self.assertIsNone(turn.unread)
        return turn

    def question(self, **changed):
        return {name: changed.get(name, self.vcenter.get(name)) for name in self.cls.group_fields("question")}

    def test_no_answer_in_between(self):
        for by in ((), (None,)):                                             # none, or only ones the user was not shown
            turn = self.late(by)
            self.assertEqual(turn.follow, self.found)
            self.assertEqual(turn.follow_written, {t: row["slot"] for t, row in self.found.items()})

    def test_another_products_answer_ends_the_document(self):
        turn = self.late({"nsx"})
        self.assertEqual(turn.follow[""], {"ts": 11.0, "slot": dict(self.vcenter, last_kb="", last_was_kb=False,
                                                                     kb_page={})})
        self.assertEqual(turn.follow[NSX], self.found[NSX])                  # NSX's own answer leaves NSX's slot
        self.assertEqual(turn.follow[self.COPY], self.found[self.COPY])      # a copy's slot is taken as it is
        self.assertEqual(turn.follow_written[""], self.vcenter)              # what the file has, not what was emptied
        turn = self.late({"vcenter"})
        self.assertEqual(turn.follow[""], self.found[""])
        # The document was NSX's last answer: the list under it goes with it (follow_commit, QA of #1080 P3-2).
        self.assertEqual(turn.follow[NSX], {"ts": 12.0, "slot": dict(self.nsx, kb_article="", kb_page={},
                                                                      last_was_kb=False, list_id="", list_shown=0,
                                                                      list_total=0)})
        self.found[NSX]["slot"]["last_was_kb"] = False                       # a list that was NSX's last answer stays
        turn = self.late({"logs"})
        self.assertEqual(turn.follow[NSX]["slot"], dict(self.nsx, kb_article="", kb_page={}, last_was_kb=False))

    def test_the_question_vcenter_was_left_with(self):
        gone_too = dict(self.vcenter, last_kb="", last_was_kb=False, kb_page={}, last_question="", question_at=0.0,
                        solution_reply="", why_reply="")
        kept = dict(self.vcenter, last_kb="", last_was_kb=False, kb_page={})
        self.assertEqual(self.late({"nsx"}, self.question()).follow[""]["slot"], kept)       # the same question: kept
        self.assertEqual(self.late({"nsx"}, self.question(last_question="vm01 왜 느려")).follow[""]["slot"], gone_too)
        self.assertEqual(self.late({"nsx"}, handover.SEVERAL).follow[""]["slot"], gone_too)
        # An answer the user was not shown (None) ends no document, and the question it left is still another one.
        self.assertEqual(self.late({None}, self.question(question_at=200.0)).follow[""]["slot"],
                         dict(self.vcenter, last_question="", question_at=0.0, solution_reply="", why_reply=""))

    def test_a_slot_written_meanwhile_stays(self):
        mine = {"": {"ts": 50.0, "slot": {"last_list": "hosts"}}}
        turn = self.late({"vcenter"}, held=mine)
        self.assertEqual(turn.follow[""], mine[""])
        self.assertNotIn("", turn.follow_written)                            # still to be written with its answer's row
        self.assertIn(NSX, turn.follow)

    def test_a_page_read_on_in_the_window_keeps_its_document(self):
        # NSX hands over what the box's row says the user saw with its own writes over it, and in the window there was no
        # row: the page it moved on to came without the document's name and "the last answer was a document". Of the
        # document the file's row was reading, they are the row's (F-3); of another document, or a slot that names its
        # own, nothing is taken.
        doc = self.nsx["kb_article"]
        moved = dict(self.nsx, kb_article="", last_was_kb=False, kb_page={"kb_id": doc, "pos": 9, "offset": 0})
        turn = self.late({"nsx"}, held={NSX: {"ts": 20.0, "slot": dict(moved)}})
        self.assertEqual(turn.follow[NSX]["slot"], dict(moved, kb_article=doc, last_was_kb=self.nsx["last_was_kb"]))
        other = dict(moved, kb_page={"kb_id": "another-document", "pos": 1, "offset": 0})
        self.assertEqual(self.late({"nsx"}, held={NSX: {"ts": 20.0, "slot": dict(other)}}).follow[NSX]["slot"], other)
        named = dict(moved, kb_article="another-document")
        self.assertEqual(self.late({"nsx"}, held={NSX: {"ts": 20.0, "slot": dict(named)}}).follow[NSX]["slot"], named)

    def about(self, turn, vm="web-01", found="web-01", answered_by=None):
        """One answer of the gateway's own about `vm`, vCenter asked about `found` for it (#953 C-09)."""
        box = self.cls({})
        box.calls.append(("vcenter_query", {"": {**self.vcenter, "name": found, "collection": "/api/vcenter/vm", "identifier": "vm-9"}}))
        turn.about_vm = vm
        written = handover.follow_commit(turn, box, answered_by)
        self.assertEqual(turn.about_vm, "")                                  # this call's alone
        return written

    def test_the_vm_of_the_gateways_own_answer_is_this_vm(self):
        shown = {"name": "web-01", "collection": "/api/vcenter/vm", "identifier": "vm-9"}
        now = time.time()
        turn = handover.Turn()
        # Its last question is another one, so the commit empties that group too -- which alone would keep the row's time.
        turn.follow[""] = {"ts": now - 60, "slot": dict(self.vcenter, name="db-01", last_question="다른 질문")}
        written = self.about(turn)
        slot = turn.follow[""]["slot"]
        self.assertEqual({k: slot[k] for k in shown}, shown)
        self.assertEqual(slot["rest_page"], self.vcenter["rest_page"])       # the list seen before goes on
        self.assertGreaterEqual(turn.follow[""]["ts"], now)
        self.assertEqual(written[""], slot)
        # Older than vCenter's memory lasts: the list in it was dropped, and a new time must not bring it back.
        turn = handover.Turn()
        turn.follow[""] = {"ts": now - 601, "slot": dict(self.vcenter, name="db-01")}
        self.about(turn)
        self.assertEqual({k: v for k, v in turn.follow[""]["slot"].items() if v}, shown)
        with mock.patch.dict(os.environ, {"VC_TURN_MEMORY_TTL": "3600"}):
            turn.follow[""] = {"ts": now - 601, "slot": dict(self.vcenter, name="db-01")}
            self.about(turn)
            self.assertEqual(turn.follow[""]["slot"]["rest_page"], self.vcenter["rest_page"])
        with mock.patch.dict(os.environ, {"VC_TURN_MEMORY_TTL": "ten"}):
            self.assertEqual(handover._vcenter_memory_ttl(), 600.0)
        # Nothing before it: the object alone.
        turn = handover.Turn()
        self.about(turn)
        self.assertEqual(turn.follow[""]["slot"], shown)

    def test_only_the_vm_vcenter_found_for_that_answer(self):
        held = {"ts": time.time(), "slot": dict(self.vcenter, name="db-01")}
        for case in ({"found": "other-vm"}, {"vm": ""}, {"answered_by": "nsx"}):
            with self.subTest(case):
                turn = handover.Turn()
                turn.follow[""] = dict(held)
                self.about(turn, **case)
                self.assertEqual(turn.follow[""]["slot"]["name"], "db-01")

    def test_the_vm_shown_while_the_file_rested_is_put_over_its_row(self):
        turn = handover.Turn()
        turn.unread = {"by": set(), "wrote": None}
        self.about(turn)
        self.assertNotIn("", turn.follow)                                    # the row is not read: it is not written over
        with mock.patch.dict(os.environ, {"VC_TURN_MEMORY_TTL": str(10 ** 12)}):
            handover.follow_late(turn, self.found)
        self.assertEqual(turn.follow[""]["slot"]["name"], "web-01")
        self.assertEqual(turn.follow[""]["slot"]["rest_page"], self.vcenter["rest_page"])
        # vCenter has answered since: its slot is the newer one. And an answer after vCenter's is put over that one.
        turn = handover.Turn()
        turn.unread = {"by": set(), "wrote": None}
        self.about(turn)
        box = self.cls({})
        box.out[""] = dict(self.vcenter, name="db-02")
        handover.follow_commit(turn, box, "vcenter")
        handover.follow_late(turn, self.found)
        self.assertEqual(turn.follow[""]["slot"]["name"], "db-02")
        turn = handover.Turn()
        turn.unread = {"by": set(), "wrote": None}
        handover.follow_commit(turn, box, "vcenter")
        self.about(turn)
        handover.follow_late(turn, self.found)
        self.assertEqual(turn.follow[""]["slot"]["name"], "web-01")
        # No row in the file: the object alone.
        turn = handover.Turn()
        turn.unread = {"by": set(), "wrote": None}
        self.about(turn)
        handover.follow_late(turn, {})
        self.assertEqual(turn.follow[""]["slot"]["name"], "web-01")

    def test_the_vm_shown_while_the_file_rested_keeps_its_time(self):
        # #1159 Codex P2, second: with the time it was read, an object ten minutes old was new again.
        def late(row_ts, wait):
            turn = handover.Turn()
            turn.unread = {"by": set(), "wrote": None}
            before = time.time()
            self.about(turn)
            real = time.time
            with mock.patch.object(time, "time", lambda: real() + wait):
                handover.follow_late(turn, {"": {"ts": before + row_ts, "slot": self.vcenter}})
                wrote = handover.follow_commit(turn, self.cls({}), "ops")
            return turn.follow[""], before, wrote
        held, shown_at, wrote = late(-200, 500)
        self.assertAlmostEqual(held["ts"], shown_at, delta=5)
        self.assertEqual(held["slot"]["name"], "web-01")
        self.assertEqual(held["slot"]["rest_page"], self.vcenter["rest_page"])   # fresh when the VM was shown, and still its time
        self.assertEqual(wrote[""]["name"], "web-01")
        held, shown_at, _wrote = late(-5, 700)                               # older than the products remember, and says so: what
        self.assertAlmostEqual(held["ts"], shown_at, delta=5)                # is written of it goes with this time (ledger.SLOT_TIME)
        held, _at, _wrote = late(-601, 10)
        self.assertFalse(held["slot"]["rest_page"])                          # the list was old when the VM was shown
        held, _at, _wrote = late(5, 10)
        self.assertEqual(held["slot"]["name"], self.vcenter["name"])                      # a row written after it is the newer one

    def test_what_the_file_lacks_is_written_with_the_next_answer(self):
        # #1159 Codex P2: once, whoever answers; not while the row is unread, and not past the products' own time.
        now = time.time()
        slot = dict(self.vcenter, last_kb="", last_was_kb=False, kb_page={})
        for ts, unread, want in ((now, None, {"": slot}), (now, {"by": set(), "wrote": None}, {}), (now - 601, None, {})):
            with self.subTest(age=round(now - ts), unread=bool(unread)):
                turn = handover.Turn()
                turn.follow[""] = {"ts": ts, "slot": slot}
                turn.unread = unread
                self.assertEqual(handover.follow_commit(turn, self.cls({}), "ops"), want)
                self.assertEqual(turn.follow[""]["ts"], ts)
        turn = handover.Turn()
        turn.follow[""], turn.follow_written[""] = {"ts": now, "slot": slot}, slot
        self.assertEqual(handover.follow_commit(turn, self.cls({}), "ops"), {})

    def test_the_box_of_a_turn_not_read_reads_and_compares_nothing(self):
        # F-3: an empty follow there is "not read"; the products answer from their own memory, and their writes are kept.
        turn = handover.Turn()
        turn.unread = {"by": set(), "wrote": None}
        with mock.patch.dict(os.environ, {"BRCM_LEDGER_FOLLOW_GROUPS": "all"}):
            with handover.follow_box(turn) as box:
                self.assertEqual(set(box.read), set())
                self.assertFalse(box.shadow)
            turn.unread = None
            with handover.follow_box(turn) as box:
                self.assertTrue(set(box.read))
                self.assertTrue(box.shadow)

    def test_a_turn_that_was_read_takes_nothing(self):
        turn = handover.Turn()
        handover.follow_late(turn, self.found)
        self.assertEqual((turn.follow, turn.follow_written, turn.unread), ({}, {}, None))

    def test_what_is_kept_of_the_answers_in_between(self):
        turn = handover.Turn()
        turn.unread = {"by": set(), "wrote": None}
        box = self.cls({})
        handover.follow_commit(turn, box, None)
        self.assertEqual(turn.unread, {"by": {None}, "wrote": None})
        first = self.question()
        box = self.cls({})
        box.calls.append(("vcenter_query", {"": dict(first, last_kb="1")}))
        handover.follow_commit(turn, box, "nsx")
        self.assertEqual(turn.unread, {"by": {None, "nsx"}, "wrote": first})
        handover.follow_commit(turn, box, "logs")                            # the same question again
        self.assertEqual(turn.unread["wrote"], first)
        box = self.cls({})
        box.out[""] = dict(first, question_at=300.0)
        handover.follow_commit(turn, box, "vcenter")                         # vCenter's own answer: its slot is the Turn's
        self.assertEqual(turn.unread["wrote"], first)
        self.assertEqual(turn.follow[""]["slot"], box.out[""])
        handover.follow_commit(turn, box, "nsx")                             # another question, not vCenter's answer
        self.assertIs(turn.unread["wrote"], handover.SEVERAL)
        self.assertEqual(turn.unread["by"], {None, "nsx", "logs", "vcenter"})
        handover.follow_commit(turn, self.cls({}), "nsx")
        self.assertIs(turn.unread["wrote"], handover.SEVERAL)


class TestEveryHiddenVcenterQuestionHasOneGate(unittest.TestCase):
    # #1104 QA r1: "no question of the gateway's own to vCenter in a Turn made while the ledger's file rests" was written
    # three times -- the vMotion summary's had the Turn, Avi's members' VM column only the setting (F-1). One gate now
    # (handover._vcenter_reads_ledger); this holds the list of its callers, read from the source, so a fourth hidden
    # question to vCenter has to say which gate it stands behind, and a gate on the setting alone cannot come back.
    # _issues_first (#1146): the alarms of the summary's first object stand beside Operations' alerts of it -- a part, not
    # the body -- so where the gate is false vCenter is not asked and the part says 읽지 못함.
    # _vcenter_of_version (12-29): the versions of the registered vCenters, by vcenter_server_info alone -- no vcenter_query.
    CALLERS = {"_avi_member_vms", "_avi_se_hosts", "_vmotion", "_issues_first", "_vcenter_of_version"}
    # Reads the gate and asks vCenter nothing: whether vCenter would continue from its own memory (#953 C-07).
    ASKS_NOTHING = {"rest_of_an_unseen_list"}
    # G-1 of #1104 QA r2: the count above was of the callers of the gate, and six of the nine hidden `_caller` sites stood
    # outside it -- "VM 목록 -> (the ledger resting) 주요 이슈 정리해줘 -> 다음 페이지" had nothing to go on with. Now every
    # `_caller` site says `vcenter_ok`: the gate's answer, or True where it is named here with why it must ask.
    EXEMPT = {
        "_vm_lb": "the VM's guest address is the first step; not asked, Avi is never asked and there is no answer",
        "_infra": "every vCenter's overview is the whole answer; not asked, there is no infrastructure to show",
        "_target_summary": "the infrastructure's overview is the whole answer, as _infra",
        # A's review P2-1 on #1113: vCenter is these answers' body, not a column added to another product's answer; gated,
        # off (the way back to main) and the ledger's rest lost it. Their hidden questions stay in vCenter's own memory where
        # the gate is false -- main's behaviour, the limit in GATEWAY-RULES 1.22 (TestAMergedAnswerAsksVcenterAsMainDoes).
        "_incident": "the host's state and alarms are the cause analysis's body",
        "_vcenter_colour": "the question is the vCenter's colour; its alarms are that colour",
        "_issues": "vCenter's alarms are half the summary, and '괜찮아?' counts a part not read as not fine",
    }

    @staticmethod
    def caller_sites(module):
        """[(function, how `vcenter_ok` is given)] for every self._caller(...) in `module`: "gate" for the gate's own call
        or a name the same function bound to it, "True" for the constant, else what was written."""
        import ast
        import inspect
        tree = ast.parse(inspect.getsource(module))
        sites = []

        def is_gate(node):
            return isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_vcenter_reads_ledger"

        def walk(node, fn, bound):
            # `bound`: the names the enclosing function assigned from the gate (`ok = _vcenter_reads_ledger(turn)`).
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn = node
                bound = {t.id for a in ast.walk(node) if isinstance(a, ast.Assign) and is_gate(a.value)
                         for t in a.targets if isinstance(t, ast.Name)}
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_caller":
                given = {k.arg: k.value for k in node.keywords}.get("vcenter_ok")
                how = ("gate" if is_gate(given) or (isinstance(given, ast.Name) and given.id in bound)
                       else "True" if isinstance(given, ast.Constant) and given.value is True
                       else ast.dump(given) if given is not None else "missing")
                sites.append((fn.name if fn is not None else "", how))
            for child in ast.iter_child_nodes(node):
                walk(child, fn, bound)
        walk(tree, None, set())
        return sites

    def test_every_hidden_caller_is_behind_the_gate_or_exempt(self):
        sites = self.caller_sites(handover)
        self.assertGreaterEqual(len(sites), 9)                              # the nine of #1104, read from the source
        for fn, how in sites:
            with self.subTest(fn):
                self.assertIn(how, ("gate", "True"))
                self.assertEqual(how == "True", fn in self.EXEMPT, "exempt sites give True, the others the gate")
        self.assertEqual({fn for fn, how in sites if how == "gate"}, self.CALLERS)
        self.assertEqual({fn for fn, how in sites if how == "True"}, set(self.EXEMPT))
        # #1113 QA r1 P3-1: one reason stands for one site -- a second `_caller` inside an exempt function would pass the
        # name check above unexplained, so the count of sites per function is held too.
        import collections
        self.assertEqual(collections.Counter(fn for fn, _how in sites), collections.Counter(self.CALLERS | set(self.EXEMPT)))
        # `vcenter_ok` cannot be left out and fall to a default.
        import inspect
        param = inspect.signature(self._caller_function()).parameters["vcenter_ok"]
        self.assertEqual((param.kind, param.default), (inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.empty))

    # #1113 QA r1 P3-2: the gateway's own questions to vCenter that do not go through `_caller` (self._call(…,
    # "vcenter_query", …)) are outside the gate and outside the list above -- held here by name with why, so that a new one
    # is a decision and not an accident. Their questions stay in vCenter's own memory where the gate is false (main's).
    DIRECT = {
        "_vks_presence": "Operations found no Supervisor/VKS; vCenter is asked whether it has one -- the answer itself",
        "probe": "the infrastructure overview's marker calls (R582-5) -- what the overview is made of",
        "_target_summary": "a VM named in the overview question is looked up in its own vCenter -- the answer itself",
        "_row_said": "whether the inventory has a VM really called \"1번 VM\" -- the VM probe, which changes no memory (rowpick.py)",
        "is_vm": "whether a word in a chart question is a VM -- decides which product the chart is drawn from",
    }

    def test_every_direct_question_to_vcenter_is_named(self):
        import ast
        import collections
        import inspect
        found = []

        def walk(node, fn):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn = node.name
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_call"
                    and any(isinstance(a, ast.Constant) and a.value == "vcenter_query" for a in node.args)):
                found.append(fn)
            for child in ast.iter_child_nodes(node):
                walk(child, fn)
        walk(ast.parse(inspect.getsource(handover)), None)
        self.assertEqual(collections.Counter(found), collections.Counter(list(self.DIRECT)))

    @staticmethod
    def _caller_function():
        """The hand-over's `_caller`, unbound (the middleware's class is made inside make_middleware)."""
        return type(handover.make_middleware({"vcenter_query"}))._caller

    def test_the_call_does_not_ask_vcenter_where_the_gate_is_false(self):
        import asyncio
        from brcm_mcp import incident
        asked = []

        class Owner:
            async def _call(self, context, call_next, tool, arguments):
                asked.append(tool)
                return {"ok": True, "reply": tool}
        caller = self._caller_function()
        for ok in (True, False):
            del asked[:]
            call = caller(Owner(), None, None, "t", vcenter_ok=ok)

            async def both():
                a = incident.Asker(call, 5, 5)
                got = [await a("vc", "vcenter_query", {"request": "q"}), await a("ops", "ops_query", {"request": "q"})]
                return a, got
            ask, got = asyncio.run(both())
            with self.subTest(vcenter_ok=ok):
                self.assertEqual(asked, ["vcenter_query", "ops_query"] if ok else ["ops_query"])
                self.assertEqual(got[0][1], "" if ok else incident.NOT_ASKED)
                self.assertEqual(ask.read, {"vc": "ok" if ok else "skipped", "ops": "ok"})

    @staticmethod
    def calls_in(module):
        import ast
        import inspect
        tree = ast.parse(inspect.getsource(module))
        found = []

        def walk(node, where):
            for child in ast.iter_child_nodes(node):
                inner = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else where
                if isinstance(child, ast.Call):
                    f = child.func
                    name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
                    base = getattr(f.value, "id", "") if isinstance(f, ast.Attribute) else ""
                    found.append((inner, base, name, {k.arg for k in child.keywords}))
                walk(child, inner)
        walk(tree, "")
        return found

    def test_the_callers_of_the_one_gate(self):
        from brcm_mcp import vmotionsum
        calls = self.calls_in(handover)
        self.assertEqual({w for w, _b, n, _k in calls if n == "_vcenter_reads_ledger"},
                         self.CALLERS | self.ASKS_NOTHING)
        # The setting alone is read in the gate only.
        self.assertEqual({w for w, b, n, _k in calls if b == "ledger" and n in ("follow_reads_vcenter", "follow_reads")},
                         {"_vcenter_reads_ledger"})
        # The vMotion summary is given the gate's answer at every call.
        runs = [k for _w, b, n, k in calls if b == "vmotionsum" and n == "run"]
        self.assertTrue(runs)
        self.assertTrue(all("vcenter_ok" in k for k in runs))
        # ... and reads the setting itself only as the default without one.
        own = [w for w, _b, n, _k in self.calls_in(vmotionsum) if n == "vcenter_may_be_asked"]
        self.assertEqual(own, ["run"])

    def test_the_gate(self):
        turn = handover.Turn()
        with mock.patch.object(ledger, "follow_reads_vcenter", return_value=True):
            self.assertTrue(handover._vcenter_reads_ledger(turn))
            turn.unread = {"by": set(), "wrote": None}
            self.assertFalse(handover._vcenter_reads_ledger(turn))
        turn.unread = None
        with mock.patch.object(ledger, "follow_reads_vcenter", return_value=False):
            self.assertFalse(handover._vcenter_reads_ledger(turn))


class TestAMergedAnswerAsksVcenterAsMainDoes(unittest.TestCase):
    # G-1 of #1104 QA r2 put these three answers' vCenter part behind the gate; A's review P2-1 on #1113 showed what that
    # lost: off (the way back to main), shadow, on and the ledger's rest answered "주요 이슈"·"왜 vc가 레드야"·the cause
    # analysis without vCenter, and "괜찮아?" could never say "정상". They are exempt now: in every setting the answer and
    # its vCenter calls are main's. The limit kept (GATEWAY-RULES 1.22): where vCenter does not read its memory from the
    # ledger, the hidden question stays in vCenter's own slot, so "VM 목록 -> 주요 이슈 정리해줘 -> 다음 페이지" does not go
    # on with the list there -- as on main. A fix of that limit changes the last assertion on purpose.
    REST = "다음 페이지"
    SETTINGS = (("", False), ("", True), ("off", False), ("shadow", False), ("on", False))

    def flow(self, lab_of, question, rests, mode="", **more):
        """(the three answers, the vcenter_query calls the middle question made) with a real ledger file."""
        import tempfile
        import test_vmotion_summary as T
        path = os.path.join(tempfile.mkdtemp(), "ledger.db")
        with T.env(BRCM_LEDGER="on", BRCM_LEDGER_PATH=path, BRCM_LEDGER_FOLLOW=mode, **more):
            ledger.reset()
            try:
                lab = lab_of()
                made = next(m for m in lab.parent.middleware if hasattr(m, "_turns"))
                outs = [lab.ask("vcenter_query", "VM 목록 보여줘")]
                before = len(lab.calls)
                if rests:
                    gone(made)
                    resting(made)
                outs.append(lab.ask("vcenter_query", question))
                hidden = [c for c in lab.calls[before:] if c[0] == "vcenter_query"]
                outs.append(lab.ask("vcenter_query", self.REST))
                return outs, hidden
            finally:
                ledger.reset()

    def cells(self):
        """(name, lab, question, source, vcenter calls on main, environment) -- the counts measured on main 8da8d60."""
        import test_incident as I
        import test_vmotion_summary as T
        return [("issues", T.Lab, "주요 이슈 정리해줘", "gateway-issues", 1, {}),
                ("fine", T.Lab, "인프라 상태 괜찮아?", "gateway-issues", 1, {}),
                ("incident", I.Lab, I.THE_SENTENCE, "gateway-incident", 2, {}),
                ("vcenter colour", T.Lab, "왜 vc가 레드야", "gateway-vcenter-colour", 1, {"VC_HOST": "vc.lab"})]

    def test_vcenter_is_asked_and_the_answer_is_the_same_in_every_setting(self):
        from brcm_mcp import incident
        for name, lab_of, question, source, calls, more in self.cells():
            answers = {}
            # One clock for the five answers: the labs' alerts start so many hours before the question, to the minute, and a
            # minute that turned between two settings made two answers of one (CI of #1176, 2026-12-23 11:00).
            asked_at = time.time()
            for mode, rests in self.SETTINGS:
                with self.subTest(name, mode=mode or "default", rests=rests), mock.patch("time.time", return_value=asked_at), \
                        mock.patch("logs_mcp.timewin.now_ms", return_value=int(asked_at * 1000)), \
                        mock.patch("logs_mcp.service.now_ms", return_value=int(asked_at * 1000)):          # Logs reads datetime.now
                    outs, hidden = self.flow(lab_of, question, rests, mode, **more)
                    self.assertIn("15대", str(outs[0].get("headline")))
                    self.assertEqual(outs[1]["used"]["source"], source)
                    self.assertEqual(len(hidden), calls)
                    self.assertNotIn(incident.NOT_ASKED, outs[1]["reply"])
                    answers[(mode, rests)] = outs[1]["reply"]
                    goes_on = "16~30번째" in str(outs[2].get("headline"))
                    # Only where vCenter reads its memory from the ledger does the list go on past the hidden question.
                    self.assertEqual(goes_on, (mode, rests) == ("", False))
            with self.subTest(name, same="every setting"):
                self.assertEqual(len(set(answers.values())), 1)


class TestNsxsPageReadOnKeepsTheRowsKind(unittest.TestCase):
    # #1104 QA r1 F-4: a mutant that set last_was_kb True always went unseen. The row says whether the user's last NSX
    # answer was the document; a page read on in the rest window takes that, not True.
    def test_last_was_kb_is_the_rows(self):
        for was in (True, False):
            with self.subTest(last_was_kb=was):
                entry = {"slot": {"kb_article": "", "kb_page": {"kb_id": "VCF91:2773", "pos": 2}}}
                handover._nsx_page_read_on(entry, {"kb_article": "VCF91:2773", "last_was_kb": was})
                self.assertEqual(entry["slot"]["kb_article"], "VCF91:2773")
                self.assertIs(entry["slot"]["last_was_kb"], was)
        # Another document's page, or a slot that names its document, is left as it is.
        for slot in ({"kb_article": "", "kb_page": {"kb_id": "VCF91:999"}}, {"kb_article": "KB1", "kb_page": {"kb_id": "VCF91:2773"}}):
            entry = {"slot": dict(slot)}
            handover._nsx_page_read_on(entry, {"kb_article": "VCF91:2773", "last_was_kb": True})
            self.assertEqual(entry["slot"], slot)


if __name__ == "__main__":
    unittest.main()
