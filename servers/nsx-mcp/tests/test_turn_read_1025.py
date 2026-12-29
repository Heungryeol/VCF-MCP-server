"""NSX's continuation memory read from the ledger (W-779; #1025, the NSX part, step 3: the read).

When the gateway's box names this server's groups in `read` ("nsx.doc", "nsx.rest"), a call starts by setting them to
what the ledger says the user last saw (turn_context.reading, NsxQuery.follow_read, PageMemory.read_from): the document
being read and where its next page starts; which list, and how far. What an answer the gateway asked for and dropped left
in the process is then not what the next "나머지 보여줘" goes on with.

What is pinned here is the product's half, with boxes made by hand: which slot is read (this answer's own write before
the ledger's row), that a missing row is an empty group, that the list is read on only when the process still holds the
very list the user saw, that reading is no write, and that a box which names none of these groups -- or no box -- leaves
the memory the process's. The flows through the gateway are gateway/tests/test_nsx_read_1025.py.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_turn_read_1025
"""
import json
import time
import unittest
from types import SimpleNamespace

from test_turn_shadow_1025 import DOC, HAS_BUNDLE, LIST, NSX, REST, a_box, ask, conversation, service

BOTH = ("nsx.doc", "nsx.rest")
OTHER_DOC = "Tier-1 게이트웨이 추가 방법"


def head(out):
    return str(out.get("headline") or out.get("suggested_reply") or "")


def seed_of(slot, age=0.0):
    return {NSX: {"ts": time.time() - age, "slot": json.loads(json.dumps(slot))}}      # as the ledger's file gives it back


@unittest.skipUnless(HAS_BUNDLE, "kb/nsx bundle not in this checkout")
class TestTheDocumentIsTheOneTheUserSaw(unittest.TestCase):
    def test_a_dropped_answer_is_not_read_on(self):
        # The user saw DOC; the gateway then asked for another document and dropped it. The process holds the dropped one.
        plain = service()
        seen_then_rest = [head(out) for out, _lines in conversation(plain, [DOC, REST], read=BOTH)]
        svc = service()
        got = conversation(svc, [DOC, OTHER_DOC, REST], read=BOTH, keep=lambda n, out: n != 1)
        self.assertNotEqual(head(got[1][0]), seen_then_rest[0])               # the dropped answer was another page
        self.assertEqual(head(got[2][0]), seen_then_rest[1])                  # and the rest is of the page the user saw
        # Unread, the process's memory is what goes on: the dropped page.
        svc = service()
        got = conversation(svc, [DOC, OTHER_DOC, REST], keep=lambda n, out: n != 1)
        self.assertNotEqual(head(got[2][0]), seen_then_rest[1])

    def test_no_row_is_no_document(self):
        svc = service()
        ask(svc, DOC, None)                                                   # the process read a document nobody was shown
        out = ask(svc, REST, a_box(read=BOTH))
        self.assertEqual(out.get("redirect"), "other_tool")
        self.assertEqual(svc.nsx.follow_slot()["kb_article"], "")

    def test_after_a_restart_the_page_goes_on_from_the_row(self):
        first = service()
        box = a_box()
        shown = ask(first, DOC, box)
        self.assertTrue(head(shown))
        want = head(ask(first, REST, None))                                   # the process that never restarted
        fresh = service()                                                     # a new process: nothing held
        out = ask(fresh, REST, a_box(seed_of(box.out[NSX]), read=BOTH))
        self.assertEqual(head(out), want)

    def test_this_answers_own_write_comes_before_the_row(self):
        # A question of the gateway's own inside an answer: its box starts with what the answer has written so far.
        svc = service()
        box = a_box()
        ask(svc, DOC, box)
        mine = box.out[NSX]
        want = head(ask(svc, REST, None))
        inner = a_box(seed_of(dict(mine, kb_article="", kb_page={}, last_was_kb=False)), read=BOTH)   # the row before this answer
        inner.out[NSX] = json.loads(json.dumps(mine))
        out = ask(service(), REST, inner)                                     # any process: the box says what to read
        self.assertEqual(head(out), want)
        row_only = a_box(seed_of(dict(mine, kb_article="", kb_page={}, last_was_kb=False)), read=BOTH)
        self.assertEqual(ask(service(), REST, row_only).get("redirect"), "other_tool")

    def test_only_the_group_named(self):
        svc = service()
        ask(svc, DOC, None)
        held = svc.nsx.follow_slot()
        ask(svc, REST, a_box(read=("nsx.rest",)))                            # the list from the ledger; the document stays
        self.assertEqual(svc.nsx.follow_slot()["kb_article"], held["kb_article"])
        ask(svc, "esx99 트랜스포트 노드 상태", a_box(read=("doc", "rest")))       # vCenter's names are not ours
        self.assertEqual(svc.nsx.follow_slot()["kb_article"], held["kb_article"])


class TestTheListIsTheOneTheUserSaw(unittest.TestCase):
    def shown_list(self):
        svc = service()
        box = a_box()
        out = ask(svc, LIST, box)
        self.assertIn("19개", head(out))
        return svc, box.out[NSX]

    def test_the_list_goes_on_from_where_the_user_stopped(self):
        svc, slot = self.shown_list()
        self.assertEqual(slot["list_shown"], 15)
        ask(svc, REST, a_box())                                               # a "나머지" whose answer never reached the user
        self.assertEqual(svc.nsx.follow_slot()["list_shown"], 19)
        out = ask(svc, REST, a_box(seed_of(slot), read=BOTH))
        self.assertIn("16~19번째", head(out))                                 # the rows the user has not seen, again
        out = ask(svc, REST, a_box(seed_of(slot)))                            # unread: the process says it is at the end
        self.assertNotIn("16~19번째", head(out))

    def test_another_list_held_is_no_list_to_go_on_with(self):
        svc, slot = self.shown_list()
        ask(svc, "Tier-1 게이트웨이 목록 보여줘", a_box())                      # asked for and dropped: the process holds this one now
        self.assertNotEqual(svc.nsx.follow_slot()["list_id"], slot["list_id"])
        out = ask(svc, REST, a_box(seed_of(slot), read=BOTH))
        self.assertEqual(out.get("redirect"), "other_tool")
        self.assertEqual(svc.nsx.pages.follow(), ("", 0, 0))                  # the list nobody saw is let go

    def test_no_row_and_a_restart_are_no_list(self):
        svc, slot = self.shown_list()
        self.assertEqual(ask(svc, REST, a_box(read=BOTH)).get("redirect"), "other_tool")
        self.assertEqual(ask(service(), REST, a_box(seed_of(slot), read=BOTH)).get("redirect"), "other_tool")

    def test_the_memory_itself(self):
        from nsx_mcp.shape import PageMemory
        memory = PageMemory(ttl=600.0)
        memory.remember(["name"], [{"name": n} for n in "abcde"], 2, {"k": 1})
        mark, stamp = memory.follow()[0], memory._stamp
        memory.next_page(2)
        memory.read_from(mark, 2)
        self.assertEqual(memory.follow(), (mark, 2, 5))
        self.assertEqual(memory._stamp > 0, stamp > 0)
        memory.read_from(mark, 99)
        self.assertEqual(memory.follow(), (mark, 5, 5))                       # never past the end
        memory.read_from(mark, -3)
        self.assertEqual(memory.follow(), (mark, 0, 5))
        memory.read_from("", 2)                                               # the ledger holds no list
        self.assertEqual((memory.follow(), memory.envelope(), memory.keep()), (("", 0, 0), {}, ()))
        self.assertIsNone(memory.next_page(5))
        memory.remember(["name"], [{"name": "a"}], 1, {})
        memory.read_from("1.000#0", 1)                                        # another list's mark
        self.assertEqual(memory.follow(), ("", 0, 0))

    def test_the_time_the_list_was_remembered_stays(self):
        from nsx_mcp.shape import PageMemory
        memory = PageMemory(ttl=600.0)
        memory.remember(["name"], [{"name": n} for n in "abc"], 1, {})
        memory._stamp -= 1000                                                 # remembered long ago
        memory.read_from(memory.follow()[0], 1)
        self.assertIsNone(memory.next_page(5))                                # the TTL is the process's, as before


class TestReadingIsNoWrite(unittest.TestCase):
    def test_what_was_read_is_not_handed_over(self):
        svc = service()
        box = a_box()
        ask(svc, LIST, box)
        slot = box.out[NSX]
        ask(svc, REST, a_box())
        ask(svc, REST, a_box())                                               # the process is at the end of the list
        again = a_box(seed_of(dict(slot, list_shown=19)), read=BOTH)
        out = ask(svc, REST, again)
        self.assertIn("끝", head(out))
        self.assertEqual(again.out, {})                                       # read, answered, nothing written

    def test_the_call_finds_what_was_read(self):
        from nsx_mcp import turn_context
        svc = service()
        svc.nsx._remember_kb("dropped", {"kb_id": "dropped", "pos": 4})
        row = dict(svc.nsx.follow_slot(), kb_article="seen", kb_page={"kb_id": "seen", "pos": 1})
        box = a_box(seed_of(row), read=BOTH)
        token = turn_context.CONTEXT_BOX.set(box)
        try:
            svc.nsx.follow_read()
            self.assertEqual(turn_context.wrote(), {})
            call = turn_context.begin()
            try:
                svc.nsx.pages.remember(["name"], [{"name": "a"}, {"name": "b"}], 1, {})
                turn_context.hand_over()
            finally:
                turn_context.end(call)
        finally:
            turn_context.CONTEXT_BOX.reset(token)
        self.assertEqual((box.out[NSX]["kb_article"], box.out[NSX]["kb_page"]), ("seen", {"kb_id": "seen", "pos": 1}))
        self.assertEqual(box.compared, [])                                    # a group that is read is not compared

    def test_what_is_read_is_a_copy(self):
        svc = service()
        row = dict(svc.nsx.follow_slot(), kb_article="seen", kb_page={"kb_id": "seen", "seen": [1]}, last_was_kb=True)
        box = a_box({NSX: {"ts": time.time(), "slot": row}}, read=BOTH)
        from nsx_mcp import turn_context
        token = turn_context.CONTEXT_BOX.set(box)
        try:
            svc.nsx.follow_read()
        finally:
            turn_context.CONTEXT_BOX.reset(token)
        svc.nsx._kb_page["seen"].append(2)
        self.assertEqual(row["kb_page"]["seen"], [1])


class TestAServerOnItsOwnAndABrokenBox(unittest.TestCase):
    def test_no_box_and_no_group_named_leave_the_memory(self):
        svc = service()
        ask(svc, LIST, None)
        held = svc.nsx.follow_slot()
        for box in (None, a_box(), a_box(read=("doc", "rest", "fleet")), SimpleNamespace(out={})):
            out = ask(svc, "esx99 트랜스포트 노드 상태", box)
            self.assertIn("없습니다", json.dumps(out, ensure_ascii=False))
            self.assertEqual(svc.nsx.follow_slot(), held)

    def test_a_row_that_is_not_a_row_is_an_empty_group_and_the_answer_goes_out(self):
        for seed in ({NSX: "not a row"}, {NSX: {"ts": "x", "slot": ["no"]}}, {NSX: {"slot": {"list_shown": "many", "kb_page": 7}}}):
            svc = service()
            ask(svc, LIST, None)
            box = SimpleNamespace(seed=seed, out={}, shadow=True, read=frozenset(BOTH), compared=[])
            out = ask(svc, LIST, box)
            self.assertIn("19개", head(out))
            self.assertTrue(box.out[NSX]["list_id"])
        box = SimpleNamespace(out={}, read=frozenset(BOTH))                   # no seed at all
        self.assertIn("19개", head(ask(service(), LIST, box)))


if __name__ == "__main__":
    unittest.main()
