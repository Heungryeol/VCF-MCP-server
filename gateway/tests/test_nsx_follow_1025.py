"""NSX's continuation memory in the ledger's follow column (W-779; #1025, the NSX part, step 1: written, not read).

vCenter's memory has been in the follow column since W-779 step 2 and read from it since step 4. NSX's -- the document
being read and where its next page starts, the remembered list and how much of it was shown -- was not, which is why
the last cover in the gateway (`Turn.dropped` for an NSX answer the document comparison dropped, and `same_page` beside
it) cannot be taken away yet: with the device off, 204 of 816 cells answered with the next page of an NSX document the
user never saw (#982, 12-14). This step puts NSX's slot in the column under a key of its own
(nsx_mcp.turn_context.TARGET) by the rule vCenter's slot follows: only the answer that reached the user. Nothing reads
it, so every answer is what it was; the comparison (shadow) and the read are the next two steps.

The first classes are handover.follow_pick / follow_commit / follow_box on boxes made by hand. The last one runs both
products' real code through the gateway with the ledger file on (the lab of test_cover_dropped) and reads the rows.

Run with:  cd tests && PYTHONPATH=../src:.:../../servers/vcenter-mcp/src:../../servers/nsx-mcp/src python3 -m unittest test_nsx_follow_1025
"""
import json
import os
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

import test_gateway as TG
from brcm_mcp import backends, handover, ledger

NSX = "nsx:"
LEDGER_ENV = ("BRCM_LEDGER", "BRCM_LEDGER_PATH", "BRCM_LEDGER_FOLLOW", "BRCM_LEDGER_FOLLOW_GROUPS", "BRCM_LEDGER_FOLLOW_HOURS")


def nsx_slot(**fields):
    """A slot as nsx_mcp.query.NsxQuery.follow_slot() hands it over."""
    base = {"kb_article": "", "kb_page": {}, "last_was_kb": False, "list_id": "", "list_shown": 0, "list_total": 0}
    base.update(fields)
    return base


def vc_slot(**fields):
    base = {"name": "", "collection": "", "identifier": "", "last_list": "", "said": [], "sent_chars": 0, "turns": 0,
            "last_kb": "", "last_was_kb": False, "kb_page": {}, "last_fleet": "", "fleet_shown": 0, "fleet_request": "",
            "fleet_args": {}, "rest_page": {}, "no_more_hint": ""}
    base.update(fields)
    return base


def box(out=None, calls=None):
    from vcenter_mcp.turn_memory import ContextBox
    made = ContextBox()
    made.out.update(out or {})
    made.calls.extend(calls or [])
    return made


DOC = nsx_slot(kb_article="vcf91-a", kb_page={"kb_id": "vcf91-a", "pos": 7, "offset": 120}, last_was_kb=True)
LIST = nsx_slot(list_id="1765760000.000#4", list_shown=15, list_total=19)


def untimed(slot):
    """A stored slot less its own time, which the ledger writes only when the row came a second or more after it: on a busy runner it did."""
    return {name: value for name, value in slot.items() if name != ledger.SLOT_TIME}


class TestTheKeyIsTheProducts(unittest.TestCase):
    def test_the_gateway_reads_the_key_and_the_groups_from_nsx_mcp(self):
        from nsx_mcp import turn_context
        var, target, groups = backends.nsx_turn_context()
        self.assertIs(var, turn_context.CONTEXT_BOX)
        self.assertEqual(target, NSX)
        self.assertEqual(groups, dict(turn_context.FOLLOW_GROUPS))
        self.assertEqual(tuple(nsx_slot()), turn_context.FOLLOW_FIELDS)        # the slot of these tests is the product's


class TestWhichNsxSlotAnAnswerLeaves(unittest.TestCase):
    """handover.follow_pick: NSX's write is taken only when NSX's answer is the one the user got."""

    def test_the_calls_own_write_when_nsx_answered(self):
        self.assertEqual(handover.follow_pick(box(out={NSX: DOC}), "nsx"), {NSX: DOC})

    def test_not_when_another_product_or_the_gateway_answered(self):
        # The document comparison asked nsx_query and dropped its page: NSX's memory moved, the user saw vCenter's answer.
        asked = box(out={"": vc_slot(last_kb="324542")}, calls=[("nsx_query", {NSX: DOC})])
        self.assertEqual(handover.follow_pick(asked, "vcenter"), {"": vc_slot(last_kb="324542")})
        self.assertEqual(handover.follow_pick(asked, None), {})
        self.assertEqual(handover.follow_pick(box(out={NSX: DOC}), "vcenter"), {})
        self.assertEqual(handover.follow_pick(box(out={NSX: DOC}), "ops"), {})
        self.assertEqual(handover.follow_pick(box(out={NSX: DOC}), None), {})

    def test_the_last_question_the_gateway_asked_nsx_that_wrote(self):
        # vcenter_query was asked, the hand-over sent the sentence on to nsx_query and that answer went out.
        sent_on = box(out={"": vc_slot(last_kb="000000")}, calls=[("nsx_query", {NSX: DOC})])
        self.assertEqual(handover.follow_pick(sent_on, "nsx"), {NSX: DOC})
        twice = box(out={NSX: nsx_slot(list_id="old#1", list_shown=1, list_total=9)},
                    calls=[("nsx_query", {NSX: LIST}), ("vcenter_query", {"": vc_slot()}), ("nsx_query", {NSX: DOC})])
        self.assertEqual(handover.follow_pick(twice, "nsx"), {NSX: DOC})
        # A question of ours that did not touch NSX's memory is passed over (its redirect, a "nothing to continue").
        quiet = box(out={NSX: LIST}, calls=[("nsx_query", {NSX: DOC}), ("nsx_query", {})])
        self.assertEqual(handover.follow_pick(quiet, "nsx"), {NSX: DOC})
        none = box(out={NSX: LIST}, calls=[("nsx_query", {}), ("ops_query", {})])
        self.assertEqual(handover.follow_pick(none, "nsx"), {NSX: LIST})
        # Only a question asked of nsx_query counts, as only vcenter_query's does for vCenter's slot.
        other = box(calls=[("nsx_query", {NSX: DOC}), ("ops_query", {NSX: LIST})])
        self.assertEqual(handover.follow_pick(other, "nsx"), {NSX: DOC})

    def test_nsxs_slot_is_no_copy_of_vcenters(self):
        # A vCenter copy's write is kept whoever answered (the limit of #983 QA P2-2). NSX's key is not a copy.
        mixed = box(out={NSX: DOC, "ks-vcs7": vc_slot(last_kb="333333")})
        self.assertEqual(handover.follow_pick(mixed, "ops"), {"ks-vcs7": vc_slot(last_kb="333333")})
        self.assertEqual(handover.follow_pick(mixed, "nsx"), {"ks-vcs7": vc_slot(last_kb="333333"), NSX: DOC})
        # ...and a vcenter_query answer never brings NSX's key along.
        nested = box(calls=[("vcenter_query", {"": vc_slot(last_kb="111111"), NSX: DOC})])
        self.assertEqual(handover.follow_pick(nested, "vcenter"), {"": vc_slot(last_kb="111111")})

    def test_without_nsx_mcp_nothing_changes(self):
        with mock.patch.object(backends, "nsx_turn_context", return_value=(None, "", {})):
            self.assertEqual(handover.follow_pick(box(out={NSX: DOC}), "nsx"), {NSX: DOC})      # an unknown key: as a copy was
            self.assertEqual(handover.follow_pick(box(out={"": vc_slot(last_kb="1")}), "vcenter"), {"": vc_slot(last_kb="1")})
            turn = handover.Turn()
            turn.follow = {NSX: {"ts": 5.0, "slot": DOC}}
            self.assertEqual(handover.follow_commit(turn, box(), "vcenter"), {})
            self.assertEqual(turn.follow[NSX], {"ts": 5.0, "slot": DOC})


class TestWhatTheTurnAndTheRowKeep(unittest.TestCase):
    """handover.follow_commit for NSX's slot."""

    def turn(self, follow, written=None, ts=None):
        turn = handover.Turn()
        turn.follow = {t: {"ts": ts or time.time(), "slot": s} for t, s in follow.items()}
        turn.follow_written = dict(follow if written is None else written)
        return turn

    def test_an_nsx_answer_is_kept_and_written_once(self):
        turn = self.turn({})
        written = handover.follow_commit(turn, box(out={NSX: DOC}), "nsx")
        self.assertEqual(written, {NSX: DOC})
        self.assertEqual(turn.follow[NSX]["slot"], DOC)
        turn.follow_written.update(written)
        # The same memory after the next answer: nothing new for the row (NULL = as the row before).
        self.assertEqual(handover.follow_commit(turn, box(out={NSX: dict(DOC)}), "nsx"), {})
        moved = dict(DOC, kb_page={"kb_id": "vcf91-a", "pos": 7, "offset": 480})
        self.assertEqual(handover.follow_commit(turn, box(out={NSX: moved}), "nsx"), {NSX: moved})

    def test_an_answer_of_another_product_empties_nsxs_document_group_once(self):
        # The list was NSX's last answer (an article is still held from before it): the document fields go, the list stays.
        shown = dict(LIST, kb_article="vcf91-a", kb_page={"kb_id": "vcf91-a", "pos": 7, "offset": 120})
        for answered_by in ("vcenter", "ops", "logs"):
            with self.subTest(answered_by):
                turn = self.turn({NSX: shown}, ts=1000.0)
                # NSX was asked on the way and its answer dropped: its write is not taken, its document is not the user's.
                written = handover.follow_commit(turn, box(calls=[("nsx_query", {NSX: dict(DOC, kb_article="other")})]),
                                                 answered_by)
                self.assertEqual(written, {NSX: LIST})                          # the list fields stay
                self.assertEqual(turn.follow[NSX], {"ts": 1000.0, "slot": LIST})    # and the time of the row it came from
                turn.follow_written.update(written)
                self.assertEqual(handover.follow_commit(turn, box(), answered_by), {})     # nothing left to empty

    def test_the_list_a_document_stood_over_goes_with_it(self):
        # #1080 QA P3-2: "세그먼트 목록" -> "NSX Edge 배포 방법" -> another product's answer. The document was NSX's last answer;
        # emptied alone, the list from before it was "the last thing NSX showed" again and a "나머지" read from the ledger
        # went on with rows from two answers back.
        shown = dict(DOC, list_id="1765760000.000#4", list_shown=15, list_total=19)
        turn = self.turn({NSX: shown}, ts=1000.0)
        written = handover.follow_commit(turn, box(), "vcenter")
        self.assertEqual(written, {NSX: nsx_slot()})
        self.assertEqual(turn.follow[NSX], {"ts": 1000.0, "slot": nsx_slot()})

    def test_an_answer_of_nsx_or_of_the_gateway_leaves_it(self):
        for answered_by in ("nsx", None):
            with self.subTest(answered_by):
                turn = self.turn({NSX: DOC}, ts=1000.0)
                self.assertEqual(handover.follow_commit(turn, box(), answered_by), {})
                self.assertEqual(turn.follow[NSX], {"ts": 1000.0, "slot": DOC})

    def test_vcenters_slot_is_emptied_as_before_beside_it(self):
        held = vc_slot(last_kb="376425", last_was_kb=True, kb_page={"kb_id": "376425", "section": 2}, last_list="list_vm")
        turn = self.turn({"": held, NSX: LIST})
        written = handover.follow_commit(turn, box(out={NSX: DOC}), "nsx")
        self.assertEqual(written, {"": vc_slot(last_list="list_vm"), NSX: DOC})
        turn = self.turn({"": held, NSX: DOC})
        written = handover.follow_commit(turn, box(out={"": dict(held, last_kb="500009")}), "vcenter")
        self.assertEqual(written, {"": dict(held, last_kb="500009"), NSX: nsx_slot()})

    def test_a_row_takes_nsxs_slot_and_a_restart_reads_it_back(self):
        path = os.path.join(tempfile.mkdtemp(), "ledger.db")
        with mock.patch.dict(os.environ, {"BRCM_LEDGER": "on", "BRCM_LEDGER_PATH": path, "BRCM_LEDGER_FOLLOW": "on"}):
            ledger.reset()
            try:
                book = ledger.get()
                book.write("chat-1", "nsx_query", "nsx", "NSX Edge 배포 방법", {"headline": "p.2773"}, follow={NSX: DOC})
                book.write("chat-1", "vcenter_query", "vcenter", "VM 목록", {"headline": "VM"}, follow={"": vc_slot(last_list="list_vm")})
                book.write("chat-1", "nsx_query", "nsx", "세그먼트 목록", {"headline": "19"}, follow=None)
                ledger.reset()                                               # the gateway restarts
                found = ledger.get().last_follow("chat-1")
                self.assertEqual(found[NSX]["slot"], DOC)
                self.assertEqual(found[""]["slot"], vc_slot(last_list="list_vm"))
                self.assertEqual(ledger.get().last_follow("chat-2"), {})
            finally:
                ledger.reset()


class TestTheBoxNsxWritesTo(unittest.TestCase):
    """handover.follow_box / follow_call set nsx_mcp's variable to the box vCenter writes to."""

    def setUp(self):
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(ledger.reset)
        for key in LEDGER_ENV:
            os.environ.pop(key, None)
        ledger.reset()

    def test_one_box_for_the_answer_and_one_for_each_question_of_ours(self):
        from nsx_mcp import turn_context
        from vcenter_mcp.turn_memory import CONTEXT_BOX
        self.assertIsNone(turn_context.CONTEXT_BOX.get())
        with handover.follow_box(handover.Turn()) as outer:
            self.assertIs(turn_context.CONTEXT_BOX.get(), outer)
            self.assertIs(CONTEXT_BOX.get(), outer)
            with handover.follow_call("nsx_query"):
                inner = turn_context.CONTEXT_BOX.get()
                self.assertIsNot(inner, outer)
                self.assertIs(CONTEXT_BOX.get(), inner)
                turn_context.publish(DOC)
            self.assertIs(turn_context.CONTEXT_BOX.get(), outer)             # back to the answer's own box
            self.assertEqual(outer.calls, [("nsx_query", {NSX: DOC})])
            self.assertEqual(outer.out, {})
            turn_context.publish(LIST)
            self.assertEqual(outer.out, {NSX: LIST})
        self.assertIsNone(turn_context.CONTEXT_BOX.get())
        self.assertIsNone(CONTEXT_BOX.get())

    def test_the_box_is_reset_when_the_call_fails(self):
        from nsx_mcp import turn_context
        with self.assertRaises(RuntimeError):
            with handover.follow_box(handover.Turn()):
                with handover.follow_call("nsx_query"):
                    raise RuntimeError("the product failed")
        self.assertIsNone(turn_context.CONTEXT_BOX.get())

    def test_with_the_follow_off_nsx_sees_no_box(self):
        from nsx_mcp import turn_context
        os.environ["BRCM_LEDGER_FOLLOW"] = "off"
        with handover.follow_box(handover.Turn()) as outer:
            self.assertIsNone(outer)
            self.assertIsNone(turn_context.CONTEXT_BOX.get())
            with handover.follow_call("nsx_query"):
                self.assertIsNone(turn_context.CONTEXT_BOX.get())
                turn_context.publish(DOC)                                    # nowhere to go: nothing happens

    def test_the_seed_carries_nsxs_slot_and_vcenter_does_not_read_it(self):
        turn = handover.Turn()
        turn.follow = {NSX: {"ts": time.time(), "slot": DOC}}
        with handover.follow_box(turn) as outer:
            self.assertEqual(outer.seed[NSX]["slot"], DOC)                   # there for the steps after this one
            self.assertEqual(outer.hydrated, {})


# What the rows of a conversation hold, asked through both products' real code.
EDGE = "NSX Edge 배포 방법"
REST = "나머지 보여줘"
SEGMENTS = "세그먼트 목록 보여줘"


class TestTheRowsOfAConversation(unittest.TestCase):
    # The lab of the lifecycle tests, borrowed and not named in the module, so that the loader does not take its tests too.
    setUpClass = classmethod(lambda cls: TG.TestTheLifecycleTableIsADocumentAnswer.setUpClass.__func__(cls))
    ask_in_turn = TG.TestTheLifecycleTableIsADocumentAnswer.ask_in_turn

    def run_flow(self, questions, follow=None, book=True):
        """(the answers, the products called, [(tool, product, the row's follow or None)])."""
        path = os.path.join(tempfile.mkdtemp(), "ledger.db")
        env = {"BRCM_STARTER_CHIPS": "off"}
        if book:
            env.update({"BRCM_LEDGER": "on", "BRCM_LEDGER_PATH": path})
        if follow is not None:
            env["BRCM_LEDGER_FOLLOW"] = follow
        import vcenter_mcp.config as vcc
        original = vcc.Config

        def with_memory(**kw):
            kw["turn_memory"] = "global"                 # the lab's is "none"; 159 runs with the product's memory on
            return original(**kw)

        with mock.patch.object(vcc, "Config", with_memory), mock.patch.dict(os.environ):
            for key in LEDGER_ENV:
                os.environ.pop(key, None)
            os.environ.update(env)
            ledger.reset()
            handover.shadow_reset()
            try:
                texts, calls = self.ask_in_turn(questions)
            finally:
                ledger.reset()
        rows = []
        if book:
            db = sqlite3.connect(path)
            try:
                if "follow" in [r[1] for r in db.execute("PRAGMA table_info(turns)")]:
                    rows = [(tool, product, json.loads(text, object_hook=untimed) if text else None)
                            for tool, product, text in db.execute("SELECT tool, product, follow FROM turns ORDER BY id")]
                else:
                    rows = [(tool, product, None) for tool, product in db.execute("SELECT tool, product FROM turns ORDER BY id")]
            finally:
                db.close()
        return texts, calls, rows

    def nsx_of(self, rows):
        return [(row[2] or {}).get(NSX) for row in rows]

    def others_of(self, rows):
        """The rows without NSX's key -- vCenter's slots as they are, less the one clock time in them (question_at)."""
        return [(tool, product, {target: {name: value for name, value in slot.items() if name != "question_at"}
                                 for target, slot in (follow or {}).items() if target != NSX} or None)
                for tool, product, follow in rows]

    def test_a_document_read_on_and_a_list_paged(self):
        texts, calls, rows = self.run_flow([("nsx_query", EDGE), ("nsx_query", REST), ("nsx_query", SEGMENTS),
                                            ("nsx_query", REST), ("nsx_query", REST)])
        self.assertEqual([r[1] for r in rows], ["nsx"] * 5)
        first, second, listed, paged, ended = self.nsx_of(rows)
        self.assertIn("p.2773", texts[0])
        self.assertTrue(first["last_was_kb"])
        self.assertEqual(first["kb_page"]["kb_id"], first["kb_article"])
        self.assertIn("(이어서)", texts[1])
        self.assertEqual(second["kb_article"], first["kb_article"])
        self.assertGreater((second["kb_page"]["pos"], second["kb_page"]["offset"]),
                           (first["kb_page"]["pos"], first["kb_page"]["offset"]))
        self.assertEqual((listed["last_was_kb"], listed["list_shown"], listed["list_total"]), (False, 15, 19))
        self.assertTrue(listed["list_id"])
        self.assertEqual((paged["list_id"], paged["list_shown"], paged["list_total"]), (listed["list_id"], 19, 19))
        # "목록의 끝입니다" changed nothing: the row has no follow (NULL = as the row before).
        self.assertIn("목록의 끝", texts[4])
        self.assertIsNone(rows[4][2])

    def test_an_nsx_answer_the_comparison_dropped_is_in_no_row(self):
        # vCenter's page stood and NSX's was dropped (test_cover_dropped's case): NSX was asked, its memory moved, and
        # the rows hold nothing of it -- this is what the last cover has to be replaced by.
        texts, calls, rows = self.run_flow([("vcenter_query", "Segment 포트 연결 안 됨"), ("vcenter_query", REST)])
        self.assertEqual(calls, ["vcenter", "nsx", "vcenter"])
        self.assertIn("KB 324542", texts[0])
        self.assertEqual([r[1] for r in rows], ["vcenter", "vcenter"])
        self.assertEqual(self.nsx_of(rows), [None, None])
        self.assertIn("", rows[0][2])                                        # vCenter's own slot is there as before

    def test_a_page_the_user_saw_then_another_products_answer_then_a_dropped_one(self):
        texts, calls, rows = self.run_flow([("nsx_query", EDGE), ("vcenter_query", "VM 목록 보여줘"),
                                            ("vcenter_query", "Segment 포트 연결 안 됨"), ("nsx_query", EDGE)])
        self.assertEqual([r[1] for r in rows], ["nsx", "vcenter", "vcenter", "nsx"])
        seen, emptied, dropped, again = self.nsx_of(rows)
        self.assertTrue(seen["last_was_kb"])
        # The VM table is what the user saw last: the document group of NSX's slot is emptied, once.
        self.assertEqual(emptied, nsx_slot())
        # The comparison asked NSX and dropped it: no new value, and nothing left to empty.
        self.assertIsNone(dropped)
        # NSX answers again with the same page: written again, though its process held that page all along.
        self.assertEqual(again, seen)

    def test_a_dropped_document_is_not_in_the_row_of_the_next_nsx_answer(self):
        # QA of #1082, P2-1. NSX's page for "Segment 포트 연결 안 됨" is dropped; NSX's process still holds it. The next NSX
        # answer is a list: its row said the dropped page's article was the one being read, and "더 자세히" after it
        # opened a document the ledger called seen. The fields a call does not write are the ledger's.
        texts, calls, rows = self.run_flow([("vcenter_query", "Segment 포트 연결 안 됨"), ("nsx_query", SEGMENTS)])
        self.assertEqual([r[1] for r in rows], ["vcenter", "nsx"])
        _none, listed = self.nsx_of(rows)
        self.assertEqual((listed["kb_article"], listed["kb_page"], listed["last_was_kb"]), ("", {}, False))
        self.assertEqual((listed["list_shown"], listed["list_total"]), (15, 19))
        # Three NSX lists after it: none of the rows carries the dropped article.
        texts, calls, rows = self.run_flow([("vcenter_query", "Segment 포트 연결 안 됨"), ("nsx_query", "Tier-0 게이트웨이 목록 보여줘"),
                                            ("nsx_query", "IP 풀 목록 보여줘"), ("nsx_query", "트랜스포트 노드 목록 보여줘")])
        self.assertEqual([slot["kb_article"] for slot in self.nsx_of(rows)[1:] if slot], [""] * len([s for s in self.nsx_of(rows)[1:] if s]))
        self.assertGreaterEqual(len([s for s in self.nsx_of(rows)[1:] if s]), 2)

    def test_a_document_group_emptied_stays_empty_in_the_next_nsx_row(self):
        # The same in the neighbouring flow: NSX's page seen, another product's answer (the group is emptied), then an NSX
        # list -- the emptied group came back with the list's row.
        texts, calls, rows = self.run_flow([("nsx_query", EDGE), ("vcenter_query", "VM 목록 보여줘"), ("nsx_query", SEGMENTS)])
        seen, emptied, listed = self.nsx_of(rows)
        self.assertTrue(seen["kb_article"])
        self.assertEqual(emptied, nsx_slot())
        self.assertEqual((listed["kb_article"], listed["kb_page"]), ("", {}))
        self.assertEqual(listed["list_total"], 19)
        # And where NSX answered all along the list's row keeps the article the user did read.
        texts, calls, rows = self.run_flow([("nsx_query", EDGE), ("nsx_query", SEGMENTS)])
        seen, listed = self.nsx_of(rows)
        self.assertEqual((listed["kb_article"], listed["last_was_kb"]), (seen["kb_article"], False))

    def test_the_hand_over_sent_the_sentence_to_nsx(self):
        # Asked of vcenter_query, answered by NSX: its document was the better one, or the sentence was NSX's to begin with.
        for question, called, ref in (("Edge 노드 CPU 높음 원인", ["vcenter", "nsx"], "KB 312645"),
                                      ("Tier-1 게이트웨이 추가 방법", ["nsx"], "p.3133")):
            with self.subTest(question):
                texts, calls, rows = self.run_flow([("vcenter_query", question)])
                self.assertEqual(calls, called)
                self.assertIn(ref, texts[0])
                self.assertEqual((rows[0][0], rows[0][1]), ("vcenter_query", "nsx"))
                self.assertEqual(sorted(rows[0][2]), [NSX])                  # NSX's slot, and not vCenter's dropped one
                self.assertTrue(rows[0][2][NSX]["last_was_kb"])
                self.assertTrue(rows[0][2][NSX]["kb_article"])

    def test_the_answers_are_the_same_whether_it_is_written_or_not(self):
        # Step 1 writes and nothing reads. Each flow is asked with NSX's variable wired and with it left alone (what main
        # does), in every setting of the follow: the answers and the calls are the same, and so is vCenter's own slot in
        # every row -- NSX's key is the one thing added.
        flows = ([("nsx_query", EDGE), ("nsx_query", REST), ("vcenter_query", "VM 목록 보여줘"), ("nsx_query", REST)],
                 [("nsx_query", SEGMENTS), ("vcenter_query", "Segment 포트 연결 안 됨"), ("nsx_query", REST)],
                 [("vcenter_query", "Edge 노드 CPU 높음 원인"), ("vcenter_query", REST)],
                 [("nsx_query", "vSphere 7 지원 종료일"), ("vcenter_query", REST)])
        wrote = 0
        for questions in flows:
            for follow, book in ((None, True), (None, False), ("shadow", True), ("on", True), ("off", True)):
                with self.subTest(first=questions[0][1], follow=follow, book=book):
                    texts, calls, rows = self.run_flow(questions, follow=follow, book=book)
                    with mock.patch.object(backends, "nsx_turn_context", return_value=(None, "", {})):
                        as_main, main_calls, main_rows = self.run_flow(questions, follow=follow, book=book)
                    self.assertEqual((texts, calls), (as_main, main_calls))
                    self.assertEqual(self.nsx_of(main_rows), [None] * len(main_rows))
                    self.assertEqual(self.others_of(rows), self.others_of(main_rows))
                    if follow == "off":
                        self.assertEqual([row[2] for row in rows], [None] * len(rows))      # off writes no follow at all
                    wrote += sum(1 for slot in self.nsx_of(rows) if slot)
        self.assertGreater(wrote, 0)


if __name__ == "__main__":
    unittest.main()
