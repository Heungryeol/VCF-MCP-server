"""NSX's continuation memory read from the ledger's follow column (W-779; #1025, the NSX part, step 3: the read).

Step 1 wrote NSX's slot and step 2 compared it. With "nsx.doc" and "nsx.rest" named in BRCM_LEDGER_FOLLOW_GROUPS (or
"all") NSX sets those groups, at the start of every call, to what the ledger says the user last saw
(nsx_mcp.turn_context.reading, NsxQuery.follow_read) instead of what its one process happens to hold. They are not in the
default set: with the variable unset every answer is what it was.

What the read changes, pinned here through both products' real code (the lab of test_cover_dropped):

- an NSX page the document comparison asked for and dropped is not read on by a later "나머지" -- with the gateway's cover
  (Turn.dropped) and without it;
- a page the user did see is not read on once another product has answered (the ledger empties NSX's document group
  there, as it does vCenter's), and the list that document stood over does not come back in its place (#1080 QA P3-2);
- after a restart the document is read on from the ledger; a list is not (its rows were the process's).

And what it keeps: a page or a list NSX showed is read on as before, a list that was NSX's last answer is still read on
after another product's answer, and a page both products opened -- vCenter's copy shown, NSX's dropped -- is written as
seen (Turn.seen_too), so a "나머지" that reaches NSX goes on with it.

Run with:  cd tests && PYTHONPATH=../src:.:../../servers/vcenter-mcp/src:../../servers/nsx-mcp/src python3 -m unittest test_nsx_read_1025
"""
import json
import os
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import test_gateway as TG
from brcm_mcp import handover, ledger

NSX = "nsx:"
LEDGER_ENV = ("BRCM_LEDGER", "BRCM_LEDGER_PATH", "BRCM_LEDGER_FOLLOW", "BRCM_LEDGER_FOLLOW_GROUPS", "BRCM_LEDGER_FOLLOW_HOURS")
EDGE = "NSX Edge 배포 방법"
REST = "나머지 보여줘"
NSX_REST = "NSX 나머지 보여줘"
SEGMENTS = "세그먼트 목록 보여줘"
VMS = "VM 목록 보여줘"
DROPPED = "Segment 포트 연결 안 됨"                      # asked of vcenter_query: vCenter's KB 324542 stands, NSX's page is dropped
PNIC = "지난 60일 esx10 vmnic dropped 있어?"            # vCenter's NIC table: nothing to continue after it
NOTHING = "이어서 보여줄 내용이 없습니다"
N, V = "nsx_query", "vcenter_query"
READ = "all"
# NSX's groups not read: vCenter's six -- main before NSX's groups became the default (the admin's decision 3 on #1083).
# The cells below that say "unnamed" run in it.
UNREAD = "nsx.none"


# The continuations that take up the VM list a fleet table set aside (#982 F-4), as vcenter-mcp's test_rest_aside_982 has
# them: the list's word and the continuation and nothing else, with the ends of the request (#1129 QA r2 N1).
TAKES_THE_ASIDE = ("VM 나머지 보여줘", "vm 나머지", "vm나머지", "VM 목록 나머지 보여줘", "VM 목록 나머지 보여주세요", "VM들 나머지 보여줘",
                   "나머지 VM 보여줘", "나머지 VM들 보여줘", "가상머신 나머지 보여줘", "가상 머신 나머지 보여줘", "VM 나머지도 보여줘",
                   "VM 나머지 다 보여줘", "VM 더 보여줘", "VM 리스트 나머지 보여줘요", "show me the rest of the VMs",
                   "VM 나머지 좀 보여줘", "VM 나머지 보여줄 수 있어?", "VM 나머지 보여 주실래요?", "VM 나머지 보여 주시겠어요?",
                   "VM 나머지 보여줄 수 있나요?", "VM 나머지 알려줄래?", "VM 나머지 좀", "VM 나머지 줘", "나머지 VM 좀 보여줘",
                   "VM 나머지 더 보여줘", "VM 나머지 전부 보여줘", "VM 나머지 목록 보여줘", "나머지 VM 전부 보여줘", "VM 더 보여줘요",
                   "아까 VM 목록 나머지 보여줘", "방금 본 VM 목록 나머지 보여줘", "show me the rest of VMs", "the rest of the VM list",
                   "show me the rest of the VMs please", "show me the remaining VMs",
                   # #1133 QA Q1: one of every alternative of the rule (the product test's list)
                   "VM 나머지 보여줄래요?", "VM 나머지 보여줄 수 있어요?", "VM 나머지 보여줄 수 있을까?", "VM 나머지 보여 주실 수 있어요?",
                   "VM 나머지 보여 주실 수 있나요?", "VM 나머지 알려 주실 수 있을까요?", "VM 나머지 주세요", "앞서 본 VM 목록 나머지 보여줘",
                   "이전에 봤던 VM 나머지", "아까 보던 VM 나머지 보여줘", "방금 보여 준 VM 목록 나머지", "아까 나온 VM 나머지 보여줘",
                   "VM 나머지 모두 보여줘", "나머지 VM 모두 보여줘", "VM 나머지 리스트 보여줘", "VM list 나머지 보여줘", "VM 의 나머지 보여줘",
                   "VM 나머지만 보여줘", "give me the rest of the VMs", "list the remaining VMs", "show me the rest of the virtual machines")


def untimed(slot):
    """A stored slot less its own time, which the ledger writes only when the row came a second or more after it: on a busy runner it did."""
    return {name: value for name, value in slot.items() if name != ledger.SLOT_TIME}


class TestTheGroupsAreNamed(unittest.TestCase):
    def groups(self, value):
        with mock.patch.dict(os.environ):
            for key in LEDGER_ENV:
                os.environ.pop(key, None)
            if value is not None:
                os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = value
            return set(ledger.follow_groups())

    def test_both_products_groups_are_read_by_default(self):
        built, nsx = set(ledger.READ_GROUPS_BUILT), set(ledger.READ_GROUPS_NAMED)
        self.assertFalse(built & nsx)
        self.assertEqual(nsx, {"nsx.doc", "nsx.rest"})
        for value in (None, "", "all", "ALL"):
            self.assertEqual(self.groups(value), built | nsx, value)          # the default reads NSX's too
        self.assertEqual(self.groups("doc;NSX.DOC"), {"doc", "nsx.doc"})
        self.assertEqual(self.groups("none"), set())                         # "none" alone: the shadow alone, as before
        self.assertEqual(self.groups(" - "), set())
        # NSX's list off by its own word, and only by it: the way back.
        self.assertEqual(self.groups("nsx.none"), built)
        self.assertEqual(self.groups("doc,rest,nsx.none"), {"doc", "rest"})
        self.assertEqual(self.groups("all,nsx.none"), built)
        self.assertEqual(self.groups("none,nsx.none"), set())
        # A value that names vCenter's groups says nothing about NSX's: the template's line, uncommented, reads all eight.
        self.assertEqual(self.groups("doc,rest,fleet,object,notes,question"), built | nsx)
        self.assertEqual(self.groups("doc,rest"), {"doc", "rest"} | nsx)

    def test_nsxs_names_alone_leave_vcenters_groups_as_they_are(self):
        # QA r1 of #1083, P2-2: "nsx.doc,nsx.rest" -- the line an operator writes to switch NSX's reading on -- read as
        # the whole list, and vCenter's six groups went off with it. The value is two lists: vCenter's names and NSX's.
        built = set(ledger.READ_GROUPS_BUILT)
        self.assertEqual(self.groups("nsx.doc, nsx.rest"), built | {"nsx.doc", "nsx.rest"})
        self.assertEqual(self.groups("nsx.rest"), built | {"nsx.rest"})
        self.assertEqual(self.groups("doc,rest,nsx.doc"), {"doc", "rest", "nsx.doc"})   # vCenter's named: those and no more
        self.assertEqual(self.groups("none,nsx.doc"), {"nsx.doc"})                      # NSX's and none of vCenter's
        self.assertEqual(self.groups("nsx.doc;-"), {"nsx.doc"})
        self.assertEqual(self.groups("all,nsx.doc"), built | {"nsx.doc", "nsx.rest"})
        # A name that is not built narrows nothing, whichever list it was meant for (QA r2, P3: "nsx" and "nsx_doc" have
        # no dot and read as vCenter's): it is warned about once, and the rest of the value is read without it.
        ledger._groups_warned.clear()
        with self.assertLogs("brcm_mcp.ledger", "WARNING") as logs:
            for wrong in ("nsx.list", "nsx", "nsx_doc", "nsx-doc", "dco"):
                self.assertEqual(self.groups(wrong), built | {"nsx.doc", "nsx.rest"}, wrong)   # the default, both lists
            self.assertEqual(self.groups("dco,nsx.doc"), built | {"nsx.doc"})
            self.assertEqual(self.groups("nsx,nsx.doc"), built | {"nsx.doc"})
            self.assertEqual(self.groups("doc,rset"), {"doc", "nsx.doc", "nsx.rest"})   # a built name beside it: that one
            self.assertEqual(self.groups("none,dco"), set())
        self.assertEqual(len(logs.output), 6)                                # each wrong name once
        self.assertIn("nsx.doc", logs.output[0])                             # the warning names what is built

    def test_the_names_are_nsxs_own(self):
        from nsx_mcp import turn_context
        self.assertEqual(set(ledger.READ_GROUPS_NAMED), {turn_context.GROUP_PREFIX + group for group in turn_context.FOLLOW_GROUPS})

    def test_off_and_the_shadow_alone_read_nothing(self):
        for mode in ("off", "on", "shadow"):
            with mock.patch.dict(os.environ, {"BRCM_LEDGER_FOLLOW": mode, "BRCM_LEDGER_FOLLOW_GROUPS": "all"}):
                self.assertEqual(set(ledger.follow_groups()), set(), mode)


class TestWhichSlotIsTheUsers(unittest.TestCase):
    DOC = {"kb_article": "vcf91-a", "kb_page": {"kb_id": "vcf91-a", "pos": 7}, "last_was_kb": True,
           "list_id": "", "list_shown": 0, "list_total": 0}

    def test_a_page_the_shown_answer_opens_too_is_written_as_seen(self):
        asked = SimpleNamespace(out={"": {"last_kb": "p"}}, calls=[("nsx_query", {NSX: self.DOC})])
        self.assertEqual(handover.follow_pick(asked, "vcenter"), {"": {"last_kb": "p"}})
        self.assertEqual(handover.follow_pick(asked, "vcenter", "nsx"), {"": {"last_kb": "p"}, NSX: self.DOC})
        own = SimpleNamespace(out={NSX: self.DOC}, calls=[("vcenter_query", {"": {"last_kb": "p"}})])
        self.assertEqual(handover.follow_pick(own, "vcenter", "nsx"), {"": {"last_kb": "p"}, NSX: self.DOC})
        self.assertEqual(handover.follow_pick(own, "vcenter", "vcenter"), {"": {"last_kb": "p"}})
        self.assertEqual(handover.follow_pick(SimpleNamespace(out={}, calls=[]), "vcenter", "nsx"), {})   # NSX wrote nothing

    def test_seen_as_well_is_of_one_answer(self):
        turn = handover.Turn()
        turn.seen_too = "nsx"
        with mock.patch.dict(os.environ, {"BRCM_LEDGER_FOLLOW": "off"}):
            with handover.follow_box(turn):
                self.assertIsNone(turn.seen_too)
        turn.seen_too = "nsx"
        with mock.patch.dict(os.environ):
            for key in LEDGER_ENV:
                os.environ.pop(key, None)
            with handover.follow_box(turn):
                self.assertIsNone(turn.seen_too)

    def test_a_seen_slot_is_not_emptied_by_the_answer_that_showed_it(self):
        turn = handover.Turn()
        turn.seen_too = "nsx"
        written = handover.follow_commit(turn, SimpleNamespace(out={}, calls=[("nsx_query", {NSX: self.DOC})]), "vcenter")
        self.assertEqual(written, {NSX: self.DOC})
        turn.follow_written.update(written)
        turn.seen_too = None                                                  # the next answer, another product's: emptied
        self.assertEqual(handover.follow_commit(turn, SimpleNamespace(out={}, calls=[]), "vcenter"),
                         {NSX: dict(self.DOC, kb_article="", kb_page={}, last_was_kb=False)})


class TestADocumentNamedByItsNumber(unittest.TestCase):
    """handover.doc_number_rest: the one shape the guard of #1091 hands on where NSX's groups are read -- a document's
    number and a bare continuation, as a whole sentence (the admin's call on #1091: (나) for the document number only)."""

    SEEN = "VCF 9.1 문서 p.529 · VCF Operations"           # Turn.last_ref: the page vCenter showed last

    def test_the_number_and_a_bare_continuation_only(self):
        for said in ("KB 440685 나머지만 보여줘", "KB 440685 나머지 보여줘", "KB440685 나머지", "KB-440685 나머지만",
                     "p.529 나머지만 보여줘", "p 529 나머지 다 보여줘", "p.529의 나머지 보여줘", "VCF 9.1 문서 p.529 나머지 보여줘",
                     "kb 440685 계속", "KB 440685 더 보여줘"):
            self.assertTrue(handover.doc_number_rest(said, self.SEEN), said)
        # A word beside it, a number with no "KB"/"p", a name with a number, a section, a verb the bare forms do not know:
        # not this shape -- NSX's "nothing" stays the answer.
        for said in ("KB 440685 보여줘", "KB 440685 Cause 나머지", "p.529 세그먼트 나머지", "440685 나머지 보여줘",
                     "print01 나머지", "pnic01 나머지 보여줘", "KB 440685 나머지 출력해줘", "나머지만 보여줘", "p.529 말고 나머지",
                     "KB 440685 그 나머지 보여줘", ""):
            self.assertFalse(handover.doc_number_rest(said, self.SEEN), said)

    def test_a_page_number_is_vcenters_only_where_vcenter_showed_that_page(self):
        # #1103 QA r1 P2-1: each bundle numbers its own copy of the manual -- NSX's p.2773 is not vCenter's. A KB number is
        # one article wherever it is.
        for said, seen, wanted in (("p.529 나머지 보여줘", self.SEEN, True), ("p.529 나머지 보여줘", "", False),
                                   ("p.2773 나머지 보여줘", self.SEEN, False), ("p.529 나머지 보여줘", "KB 440685 · Cause", False),
                                   ("VCF 9.1 문서 p.529 나머지 보여줘", self.SEEN, True),
                                   ("VCF 9.0 문서 p.529 나머지 보여줘", self.SEEN, False),
                                   ("p.529 나머지 보여줘", "NVIDIA vGPU 19 문서 p.529 · Overview", True),
                                   ("VCF 9.1 문서 p.529 나머지 보여줘", "NVIDIA vGPU 19 문서 p.529 · Overview", False),
                                   ("p.52 나머지 보여줘", self.SEEN, False),
                                   ("KB 440685 나머지 보여줘", "", True), ("KB 440685 나머지 보여줘", self.SEEN, True)):
            with self.subTest(said=said, seen=seen):
                self.assertIs(handover.doc_number_rest(said, seen), wanted)

    def test_the_document_is_the_one_shown_not_one_of_a_list(self):
        # #1103 QA r2 P3-B: the document ahead of "p.N" is read against Turn.last_ref's document, not a list of names --
        # another manual's chip goes on; a version said shorter is the one shown, another version is not; a polite end.
        lenovo = "Lenovo SR650 V4 이벤트 코드 p.52 · FQXSPEM4000I"
        for said, seen, wanted in (("Lenovo SR650 V4 이벤트 코드 p.52 나머지 보여줘", lenovo, True),
                                   ("lenovo sr650v4 이벤트코드 p.52 나머지", lenovo, True),
                                   ("Lenovo SR650 V4 이벤트 코드 p.52 나머지 보여줘", self.SEEN, False),
                                   ("Lenovo SR650 V3 이벤트 코드 p.52 나머지 보여줘", lenovo, False),
                                   ("p.529 나머지 보여줘요", self.SEEN, True), ("KB 440685 나머지 보여줘요", "", True),
                                   ("VCF 9 문서 p.529 나머지 보여줘", self.SEEN, True),
                                   ("vcf9.1 문서 p.529 나머지 보여줘", self.SEEN, True),
                                   ("VCF 9.1 문서p.529 나머지 보여줘", self.SEEN, True),
                                   ("VCF 9.0 문서 p.529 나머지 보여줘", self.SEEN, False),
                                   ("VCF 문서 p.529 나머지 보여줘", self.SEEN, False),
                                   ("세그먼트 p.529 나머지 보여줘", self.SEEN, False),
                                   ("p.529 나머지 보여줘요 그리고 VM 목록", self.SEEN, False),
                                   ("p.529 VM 나머지 보여줘요", self.SEEN, False)):
            with self.subTest(said=said, seen=seen):
                self.assertIs(handover.doc_number_rest(said, seen), wanted)

    def test_the_polite_shapes_the_bare_forms_already_knew(self):
        # #1103 QA r3 R3-1: taking "요" off first turned "보여주세요" into "보여주세", and these stopped at NSX's "nothing".
        for said, seen in (("KB 440685 나머지 보여주세요", ""), ("KB 440685 나머지 알려주세요", ""),
                           ("KB 440685 나머지 다 보여주세요", ""), ("p.529 나머지 보여주세요", self.SEEN),
                           ("VCF 9.1 문서 p.529 나머지 보여주세요", self.SEEN), ("p.529 나머지만 보여주세요", self.SEEN),
                           ("p.529 나머지 보여줘요", self.SEEN), ("p.529 나머지요", self.SEEN)):
            with self.subTest(said=said):
                self.assertTrue(handover.doc_number_rest(said, seen))
        self.assertFalse(handover.doc_number_rest("VCF 9.0 문서 p.529 나머지 보여주세요", self.SEEN))

    def test_a_shorter_name_of_another_document_is_not_the_one_shown(self):
        # #1103 QA r3 R3-2: names that share their beginning -- the whole name is compared, not its start, or a shorter
        # name would open another document's page.
        for said, seen in (("Lenovo SR650 V4 p.52 나머지 보여줘", "Lenovo SR650 V4 이벤트 코드 p.52 · FQXSPEM4000I"),
                           ("Lenovo SR650 V4 사용 설명서 p.52 나머지 보여줘", "Lenovo SR650 V4 이벤트 코드 p.52 · FQXSPEM4000I"),
                           ("NVIDIA vGPU 19 p.12 나머지 보여줘", "NVIDIA vGPU 19 릴리스 노트 p.12 · Known Issues"),
                           ("VCF Operations p.529 나머지 보여줘", "VCF Operations for Logs 문서 p.529 · Overview")):
            with self.subTest(said=said):
                self.assertFalse(handover.doc_number_rest(said, seen))


class TestTheReadThroughTheGateway(unittest.TestCase):
    # The lab of the lifecycle tests, borrowed and not named in the module, so that the loader does not take its tests too.
    setUpClass = classmethod(lambda cls: TG.TestTheLifecycleTableIsADocumentAnswer.setUpClass.__func__(cls))
    ask_in_turn = TG.TestTheLifecycleTableIsADocumentAnswer.ask_in_turn

    def run_flow(self, questions, groups=UNREAD, path=None, cover=True, memory="global", before=None):
        """(the answers, the products called, the follow column of each ledger row). `groups`: BRCM_LEDGER_FOLLOW_GROUPS
        (UNREAD unless said: NSX's groups not read, as these cells were written; "" the shipped default, which is READ);
        `path`: a ledger file to go on with (a restart); `cover` False takes the gateway's cover (dropped_rest) away;
        `memory`: vCenter's VC_TURN_MEMORY ("global" as on 159, "none" where it holds none); `before`: {the place of a
        question: [what happens to the gateway before it is asked -- functions of the hand-over middleware]}."""
        import vcenter_mcp.config as vcc
        original = vcc.Config

        def with_memory(**kw):
            kw["turn_memory"] = memory
            return original(**kw)

        path = path or os.path.join(tempfile.mkdtemp(), "ledger.db")
        env = {"BRCM_STARTER_CHIPS": "off", "BRCM_LEDGER": "on", "BRCM_LEDGER_PATH": path}
        if groups is not None:
            env["BRCM_LEDGER_FOLLOW_GROUPS"] = groups
        patches = [mock.patch.object(vcc, "Config", with_memory), mock.patch.dict(os.environ)]
        if not cover:
            patches.append(mock.patch.object(handover, "dropped_rest", lambda *a, **k: False))
        if before:
            asked, make = [0], handover.make_middleware

            def with_events(*args, **kw):
                made = make(*args, **kw)
                on_call_tool = made.on_call_tool

                async def counted(context, call_next):
                    if not handover._forwarding.get():               # the user's question, not the gateway's own
                        for event in before.get(asked[0], ()):
                            event(made)
                        asked[0] += 1
                    return await on_call_tool(context, call_next)
                made.on_call_tool = counted
                return made
            patches.append(mock.patch.object(handover, "make_middleware", with_events))
        for patch in patches:
            patch.start()
        try:
            for key in LEDGER_ENV:
                os.environ.pop(key, None)
            os.environ.update(env)
            ledger.reset()
            handover.shadow_reset()
            texts, calls = self.ask_in_turn(questions)
            ledger.reset()
            db = sqlite3.connect(path)
            rows = [(product, json.loads(follow, object_hook=untimed) if follow else None)
                    for product, follow in db.execute("SELECT product, follow FROM turns ORDER BY id")]
            db.close()
        finally:
            for patch in reversed(patches):
                patch.stop()
            ledger.reset()
        return texts, calls, rows

    def test_unnamed_the_answers_are_what_they_were(self):
        flow = [(V, DROPPED), (V, PNIC), (V, REST)]
        texts, calls, _rows = self.run_flow(flow)
        self.assertIn("(이어서)", texts[2])                                  # NSX's dropped page, read on (the cover's limit)
        self.assertIn("p.8786", texts[2])
        named, named_calls, _rows = self.run_flow(flow, groups="doc,rest,fleet,object,notes,question,nsx.none")
        self.assertEqual((named, named_calls), (texts, calls))
        # The default now is the read: unset is "all".
        unset, unset_calls, _rows = self.run_flow(flow, groups="")
        read, read_calls, _rows = self.run_flow(flow, groups=READ)
        self.assertEqual((unset, unset_calls), (read, read_calls))
        self.assertNotIn("p.8786", unset[2])

    def test_a_dropped_page_is_not_read_on(self):
        flow = [(V, DROPPED), (V, PNIC), (V, REST)]
        before, _calls, _rows = self.run_flow(flow)
        for cover in (True, False):
            with self.subTest(cover=cover):
                texts, calls, rows = self.run_flow(flow, groups=READ, cover=cover)
                self.assertEqual(texts[:2], before[:2])
                self.assertIn(NOTHING, texts[2])
                self.assertNotIn("p.8786", texts[2])
                self.assertFalse(any(NSX in (follow or {}) and (follow[NSX].get("kb_article") or follow[NSX].get("list_id"))
                                     for _product, follow in rows), rows)    # nothing of NSX's was the user's

    def test_only_the_named_group_is_read(self):
        flow = [(V, DROPPED), (V, PNIC), (V, REST)]
        texts, _calls, _rows = self.run_flow(flow, groups="nsx.rest")        # the list alone: the document is the process's
        self.assertIn("p.8786", texts[2])
        texts, _calls, _rows = self.run_flow(flow, groups="nsx.doc")
        self.assertIn(NOTHING, texts[2])

    def test_what_nsx_showed_is_read_on_as_before(self):
        for flow in ([(N, EDGE), (N, REST)], [(N, EDGE), (V, REST)], [(N, SEGMENTS), (N, REST)], [(N, SEGMENTS), (V, REST)],
                     [(N, SEGMENTS), (N, EDGE), (N, REST)], [(N, EDGE), (N, SEGMENTS), (N, REST)]):
            with self.subTest(flow=flow):
                before, before_calls, _rows = self.run_flow(flow)
                texts, calls, _rows = self.run_flow(flow, groups=READ)
                self.assertEqual((texts, calls), (before, before_calls))
                self.assertNotIn(NOTHING, texts[-1])

    def test_a_number_to_confirm_is_the_question_before_its(self):
        # "그래서 내가 총 134대가 있다는거지?" (#1137) names nothing: vCenter reads the question before it from the ledger.
        said = "그래서 내가 총 188대가 있다는거지?"
        texts, _calls, _rows = self.run_flow([(V, "지금 vcenter 에 vm 몇 개 있어?"), (V, said)], groups="")
        self.assertIn("네, VM 188대입니다(켜짐 125, 꺼짐 63).", texts[1])
        texts, _calls, _rows = self.run_flow([(V, "VM 몇 대야?"), (N, SEGMENTS), (V, "총 19개라는거지?")], groups="")
        self.assertIn("다른 것의 수라면 무엇인지 함께 말해 주세요.", texts[2])                      # NSX's 19 is no "아니요" of the VMs
        texts, _calls, _rows = self.run_flow([(V, said)], groups="")
        self.assertIn("무엇의 수인지 함께 말해 주세요", texts[0])

    def test_another_products_answer_ends_the_document(self):
        flow = [(N, EDGE), (V, PNIC), (V, REST)]
        before, _calls, _rows = self.run_flow(flow)
        self.assertIn("p.2773", before[2])                                   # today: the page from two answers ago
        texts, _calls, rows = self.run_flow(flow, groups=READ)
        self.assertEqual(texts[:2], before[:2])
        self.assertIn(NOTHING, texts[2])
        self.assertEqual([product for product, _follow in rows][:2], ["nsx", "vcenter"])
        self.assertEqual(rows[1][1][NSX]["kb_article"], "")                  # vCenter's row emptied it

    def test_the_list_a_document_stood_over_does_not_come_back(self):
        # #1080 QA P3-2. With the document alone emptied the read gave the segments from two answers back (16~19).
        flow = [(N, SEGMENTS), (N, EDGE), (V, VMS), (N, NSX_REST)]
        texts, calls, rows = self.run_flow(flow, groups=READ)
        self.assertNotIn("19개 중 16~19", texts[3])
        # NSX has nothing. This test first pinned vCenter's VMs here ("NSX names vCenter: its list goes on") -- for a
        # sentence that says "NSX" (QA r1 of #1083, P2-1): it is NSX's "nothing" now, and vCenter is not asked.
        self.assertIn(NOTHING, texts[3])
        self.assertEqual(calls[-2:], ["vcenter", "nsx"])
        self.assertEqual(rows[2][1][NSX], {"kb_article": "", "kb_page": {}, "last_was_kb": False,
                                           "list_id": "", "list_shown": 0, "list_total": 0})

    def test_a_list_that_was_nsxs_last_answer_is_still_read_on(self):
        flow = [(N, SEGMENTS), (V, VMS), (N, NSX_REST)]
        before, _calls, _rows = self.run_flow(flow)
        texts, calls, _rows = self.run_flow(flow, groups=READ)
        self.assertEqual(texts, before)
        self.assertIn("19개 중 16~19", texts[2])

    def test_the_same_page_from_both_products_is_read_on(self):
        # vCenter's copy of p.2773 is shown, NSX's is dropped -- the same page. vCenter holds no memory here, so the "나머지"
        # is handed to NSX: it goes on with the page the user read. Its slot is in the row of vCenter's answer, as seen.
        flow = [(V, EDGE), (V, REST)]
        before, before_calls, _rows = self.run_flow(flow, memory="none")
        self.assertIn("p.2773", before[0])
        self.assertIn("(이어서)", before[1])
        for cover in (True, False):
            with self.subTest(cover=cover):
                texts, calls, rows = self.run_flow(flow, groups=READ, memory="none", cover=cover)
                self.assertEqual((texts, calls), (before, before_calls))
                self.assertEqual(rows[0][0], "vcenter")
                self.assertTrue(rows[0][1][NSX]["last_was_kb"])

    def test_the_same_page_when_the_other_products_copy_is_the_one_shown(self):
        # The other way round: asked of nsx_query, both open p.2623, and vCenter's copy is taken for the better one (no
        # sentence of the corpus does that today -- the comparison is forced here). NSX's is dropped, and seen.
        upgrade = "9.1 로 업그레이드하는 순서가 어떻게 돼?"
        texts, calls, rows = self.run_flow([(N, upgrade)], groups=READ)
        self.assertEqual((calls, rows[0][0]), (["nsx", "vcenter"], "nsx"))   # today NSX's own answer stands
        with mock.patch.object(handover, "better_document", lambda mine, theirs: True):
            texts, calls, rows = self.run_flow([(N, upgrade)], groups=READ)
        self.assertIn("p.2623", texts[0])
        self.assertEqual(rows[0][0], "vcenter")
        self.assertTrue(rows[0][1][NSX]["last_was_kb"])
        self.assertTrue(rows[0][1][NSX]["kb_article"])

    def test_after_a_restart_the_document_is_read_on_and_a_list_is_not(self):
        path = os.path.join(tempfile.mkdtemp(), "ledger.db")
        whole, _calls, _rows = self.run_flow([(N, EDGE), (N, REST)])
        first, _calls, _rows = self.run_flow([(N, EDGE)], path=path)
        self.assertEqual(first[0], whole[0])
        # A new gateway and new products on the same file: NSX's memory starts from nothing, the turn from the ledger.
        texts, _calls, _rows = self.run_flow([(N, REST)], groups=READ, path=path)
        self.assertEqual(texts[0], whole[1])                                 # the very page a process that never restarted gives
        path = os.path.join(tempfile.mkdtemp(), "ledger.db")
        self.run_flow([(N, SEGMENTS)], path=path)
        texts, _calls, _rows = self.run_flow([(N, REST)], groups=READ, path=path)
        self.assertIn(NOTHING, texts[0])                                     # the rows were the process's

    def test_a_continuation_nsx_has_nothing_for_is_not_handed_on(self):
        # QA r1 of #1083, P2-1 -- the flow it was found in. NSX's list, an NSX document over it, vCenter's VM list: the
        # ledger then holds nothing of NSX's to go on with (the document ended with vCenter's answer, and the list went
        # with the document). "세그먼트 나머지 보여줘" of nsx_query: NSX says "nothing here, ask vcenter_query", and
        # vCenter -- which pages on any sentence with "나머지" in it -- gave VMs 16~30 for a question about segments.
        # Telling the named ones from the bare ones by their words was read wrong four times (#1083 r2, #1091 r1 and r2):
        # since #1091 r2 none is handed on where NSX reads the ledger. The sentences are the ones each round found, the
        # bare ones among them.
        before = [(N, SEGMENTS), (N, EDGE), (V, VMS)]
        for said in ("세그먼트 나머지 보여줘", "NSX 나머지 보여줘", "세그먼트 목록 나머지", "호스트 나머지 보여줘",
                     "세그먼트나머지 보여줘", "나머지 세그먼트 보여줘", "show the rest of the segments", "the rest of segments",
                     "VM 이전 나머지 보여줘", "위 세그먼트 나머지", "세그먼트 나머지 출력해줘",
                     "출력포트 나머지 보여줘", "표시이름 나머지", "출력물 나머지 보여줘", "보이스 나머지", "알려진이슈 나머지",
                     "print01 나머지", "display01 나머지 보여줘", "other01 나머지", "VIEW01 나머지", "나머지 출력1",
                     # bare ones the routing before the call does not know as the rest of the last answer: NSX is asked,
                     # and its "nothing" is the answer -- the price of the narrower rule (they were handed on before)
                     "VM나머지 보여줘", "계속해", "나머지 부분 보여줘", "다음 페이지"):
            for memory in ("global", "none"):                                # vCenter's own memory: with none it has
                with self.subTest(said, memory=memory):                      # nothing either, and its redirect went out
                    texts, calls, _rows = self.run_flow(before + [(N, said)], groups=READ, memory=memory)
                    self.assertIn(NOTHING, texts[3])
                    self.assertNotIn("188대", texts[3])
                    self.assertEqual(calls, ["nsx", "nsx", "vcenter", "nsx"])    # vCenter is not asked for it
                    self.assertNotIn("vcenter_query", texts[3])             # ... and the model is not told to ask it
                    self.assertNotIn("nsx_query", texts[3])
                    self.assertNotIn("other_tool", texts[3])
        # The bare ones the routing knows before any call (pre_route: the rest of the product that answered last) go to
        # vCenter without NSX being asked -- the chip's "나머지 보여줘" among them -- and so does any of it asked of the
        # tool that answered last.
        for said in (REST, "VM 나머지 보여줘", "나머지 다 보여줘", "나머지", "나머지만 보여줘", "그 나머지 보여줘"):
            with self.subTest(said, routed="before"):
                texts, calls, _rows = self.run_flow(before + [(N, said)], groups=READ)
                self.assertIn("188대 중 16~30번째", texts[3])
                self.assertEqual(calls, ["nsx", "nsx", "vcenter", "vcenter"])
        texts, _calls, _rows = self.run_flow(before + [(V, REST)], groups=READ)
        self.assertIn("188대 중 16~30번째", texts[3])
        # With the document alone read from the ledger the list is still the process's: the segments go on.
        texts, _calls, _rows = self.run_flow(before + [(N, "세그먼트 나머지 보여줘")], groups="nsx.doc")
        self.assertIn("19개 중 16~19번째", texts[3])
        # Where NSX does not read the ledger nothing is held back: main's answers, the hand-over to vCenter among them.
        texts, _calls, _rows = self.run_flow(before + [(N, "세그먼트 나머지 보여줘")])
        self.assertIn("(이어서)", texts[3])                                  # the document NSX's process still holds
        texts, calls, _rows = self.run_flow([(V, VMS), (N, "세그먼트 나머지 보여줘")])
        self.assertIn("188대 중 16~30번째", texts[1])
        self.assertEqual(calls, ["vcenter", "nsx", "vcenter"])
        texts, calls, _rows = self.run_flow([(V, VMS), (N, REST)])
        self.assertIn("188대 중 16~30번째", texts[1])
        # ... and with the read, nothing NSX is asked for is handed on from nsx_query.
        for said in ("세그먼트 나머지 보여줘", "나머지 부분 보여줘"):
            texts, calls, _rows = self.run_flow([(V, VMS), (N, said)], groups=READ)
            self.assertIn(NOTHING, texts[1])
            self.assertEqual(calls, ["vcenter", "nsx"])
        _texts, calls, _rows = self.run_flow([(N, REST)], groups=READ)
        self.assertEqual(calls, ["nsx"])
        # Either NSX group read is enough for the hold (QA r3 P3-1 of #1091: the guard asks for any, not all of them),
        # and none read is main's hand-over.
        for groups, held in (("nsx.doc", True), ("nsx.rest", True), ("doc,nsx.rest", True), ("doc,rest,nsx.none", False)):
            for said in ("print01 나머지", "나머지 부분 보여줘"):
                with self.subTest(said, groups=groups):
                    texts, calls, _rows = self.run_flow([(V, VMS), (N, said)], groups=groups)
                    if held:
                        self.assertIn(NOTHING, texts[1])
                        self.assertEqual(calls, ["vcenter", "nsx"])
                    else:
                        self.assertIn("188대 중 16~30번째", texts[1])
                        self.assertEqual(calls, ["vcenter", "nsx", "vcenter"])
        # The rule is this side's only: vCenter handing a named one on to NSX is as on main.
        texts, calls, _rows = self.run_flow([(N, SEGMENTS), (V, "VM 나머지 보여줘")], groups=READ)
        self.assertEqual(calls, ["nsx", "vcenter", "nsx"])
        self.assertIn("19개 중 16~19번째", texts[1])

    def test_more_of_a_document_the_user_was_not_shown(self):
        # QA r1 of #1083, P3 -- its flow. vCenter's KB stands and NSX's page is dropped, an NSX list, "더 자세히 알려줘":
        # the dropped document is not opened (the read). What NSX says instead is its sentence for "더 자세히" with no
        # document open, on main too ("... 답하는 항목에 없습니다"): a sentence of its own for it needs the bare forms of
        # "더 자세히" told from "no-such-vm01 상세 사양" (kb.asks_for_more takes both), which is not this change.
        flow = [(V, DROPPED), (N, SEGMENTS), (N, "더 자세히 알려줘")]
        texts, _calls, _rows = self.run_flow(flow)                           # unnamed: the process's document, as on main
        self.assertIn("문서 p.", texts[2])
        texts, _calls, _rows = self.run_flow(flow, groups=READ)
        self.assertNotIn("문서 p.", texts[2])
        self.assertIn("답하는 항목에 없습니다", texts[2])
        fresh, _calls, _rows = self.run_flow([(N, "더 자세히 알려줘")])       # the same words to a process with nothing open
        self.assertIn("답하는 항목에 없습니다", fresh[0])

    def test_a_question_nsx_hands_on_whole_is_still_handed_on(self):
        # Found by measuring the 1,992 flows again: the rule above first held EVERY redirect of nsx_query's whose
        # sentence had a word beside "go on" -- and a question NSX gives to vCenter whole is a redirect too. Its first
        # answer became "이어서 보여줄 내용이 없습니다". Only NSX's own paging answer is held (paging_nothing).
        asked = 0
        for said in ("라이선스 서버가 다운되면 vCenter 에 무슨 영향이 있어?", "vCenter 에서 라이선스 서버 다운 시 영향 보여줘",
                     "ESXi 호스트 목록 보여줘", "VM 목록 보여줘"):
            with self.subTest(said):
                before, calls_before, _rows = self.run_flow([(N, said)])
                texts, calls, _rows = self.run_flow([(N, said)], groups=READ)
                self.assertEqual(texts, before)
                self.assertEqual(calls, calls_before)
                self.assertNotIn(NOTHING, texts[0])
                asked += calls == ["nsx", "vcenter"]
        self.assertGreaterEqual(asked, 2)                                    # the lab does hand at least two of them on
        self.assertTrue(handover.paging_nothing({"redirect": "other_tool", "used": {"source": "paging"}, "suggested_reply": "…"}))
        for other in ({"redirect": "other_tool", "error": "not_available_yet", "used": {"source": "paging"}},
                      {"redirect": "other_tool", "used": {"source": "nsx", "query": "licenses"}},
                      {"redirect": "other_tool"}, {"used": {"source": "paging"}}, None):
            self.assertFalse(handover.paging_nothing(other), other)

    def test_which_continuations_name_a_list(self):
        for said in ("세그먼트 나머지 보여줘", "NSX 나머지 보여줘", "세그먼트 목록 나머지", "호스트 나머지 보여줘", "segments next page"):
            self.assertTrue(handover.names_its_list(said), said)
            self.assertTrue(handover.continuation_shaped(said), said)
        for said in (REST, "나머지 다 보여줘", "show the rest", "계속", "세그먼트 목록 보여줘", "NSX Edge 배포 방법", ""):
            self.assertFalse(handover.names_its_list(said), said)

    def test_a_page_number_after_nsxs_page_is_not_vcenters_page(self):
        # #1103 QA r1 P2-1, read the shipped way ("" -- every group) and with "all". NSX's page, another product's answer,
        # then NSX's page by its number: vCenter's p.2773 is another section ("Set the Standby NSX Global Manager") and
        # p.8786 another document ("Sample Code for Storage") -- NSX's "nothing" is the answer. vCenter's own page by its
        # number, and any KB number, still go to vCenter.
        nothing = [([(N, EDGE), (V, VMS), (N, "p.2773 나머지 보여줘")], "Set the Standby"),
                   ([(N, EDGE), (V, VMS), (N, "VCF 9.1 문서 p.2773 나머지 보여줘")], "Set the Standby"),
                   ([(N, EDGE), (V, VMS), (N, "p.2773 나머지만 보여줘")], "Set the Standby"),
                   ([(V, "Segment 포트 연결 안 됨"), (N, "p.8786 나머지 보여줘")], "Sample Code for Storage"),
                   ([(V, "VCF Operations 로그 파티션 꽉 찼어"), (N, "VCF 9.0 문서 p.529 나머지 보여줘")], "VCF Operations"),
                   ([(V, "VCF Operations 로그 파티션 꽉 찼어"), (N, "p.52 나머지 보여줘")], "Lenovo")]
        handed = [([(V, "VCF Operations 로그 파티션 꽉 찼어"), (N, "p.529 나머지만 보여줘")], "p.529 · VCF Operations (이어서)"),
                  ([(V, "VCF Operations 로그 파티션 꽉 찼어"), (N, "VCF 9.1 문서 p.529 나머지 보여줘")], "p.529 · VCF Operations (이어서)"),
                  ([(V, "Segment 포트 연결 안 됨"), (N, "KB 324542 나머지 보여줘")], "KB 324542"),
                  ([(V, VMS), (N, "KB 440685 나머지 보여줘")], "KB 440685"),
                  # QA r2 P3-B: another manual's chip, a polite end, a version said shorter.
                  ([(V, "Lenovo SR650 V4 FQXSPEM4000I 이벤트 뜻"), (N, "Lenovo SR650 V4 이벤트 코드 p.52 나머지 보여줘")],
                   "Lenovo SR650 V4 이벤트 코드 p.52 ·"),
                  ([(V, "VCF Operations 로그 파티션 꽉 찼어"), (N, "p.529 나머지 보여줘요")], "p.529 · VCF Operations (이어서)"),
                  ([(V, "VCF Operations 로그 파티션 꽉 찼어"), (N, "VCF 9 문서 p.529 나머지 보여줘")],
                   "p.529 · VCF Operations (이어서)")]
        for groups in ("", "all"):
            for flow, never in nothing:
                with self.subTest(flow[-1][1], groups=groups):
                    texts, calls, _rows = self.run_flow(flow, groups=groups)
                    self.assertIn(NOTHING, texts[-1])
                    self.assertNotIn(never, texts[-1])
                    self.assertEqual(calls[-1], "nsx")
            for flow, wanted in handed:
                with self.subTest(flow[-1][1], groups=groups):
                    texts, calls, _rows = self.run_flow(flow, groups=groups)
                    self.assertIn(wanted, texts[-1])
                    self.assertEqual(calls[-1], "vcenter")

    def test_the_vm_list_goes_on_after_a_fleet_table_when_the_rest_names_it(self):
        # #982 F-4 (the first reproduction of #1093 QA r1): the cut VM list, an NSX document, vCenter's NIC table (a fleet
        # answer, whole), then "VM 나머지 보여줘" -- nothing to go on with in every setting and on main, because the fleet
        # answer emptied the cut list. It is set aside now (rest_aside, group rest) and a continuation that names its kind
        # takes it up; the bare one is read as before.
        named = "VM 나머지 보여줘"
        for groups in ("", READ):
            for flow in ([(V, VMS), (N, EDGE), (V, PNIC), (V, named)], [(V, VMS), (V, PNIC), (V, named)]):
                with self.subTest(len(flow), groups=groups):
                    texts, calls, _rows = self.run_flow(flow, groups=groups)
                    self.assertIn("16~30번째", texts[-1])
                    self.assertEqual(calls[-1], "vcenter")
            with self.subTest("the next page after it", groups=groups):
                texts, _calls, _rows = self.run_flow([(V, VMS), (V, PNIC), (V, named), (V, named)], groups=groups)
                self.assertIn("31~45번째", texts[-1])
            # #1129 QA r1 R1: only the list's word and the continuation, the whole sentence; a word around it keeps main's
            # reading (here: nothing to go on with). Every form the product takes, through the real path (#1129 QA r2 N2:
            # four of fifteen were seen here) -- and the ends of the request at once (N1).
            for said in TAKES_THE_ASIDE:
                with self.subTest(said, groups=groups):
                    texts, _calls, _rows = self.run_flow([(V, VMS), (V, PNIC), (V, said)], groups=groups)
                    self.assertIn("16~30번째", texts[-1])
            for other in (REST, "호스트 나머지 보여줘", "VM 말고 나머지 보여줘", "VM 나머지는 필요 없어", "가상 스위치 나머지 보여줘",
                          "ks-vm-01 나머지 보여줘", "VM 나머지 말고 호스트 보여줘", "VM 나머지 빼고 보여줘", "VM 나머지 보여주지 마",
                          "나머지 VM 말고 호스트", "show me the rest of the VMs and hosts", "VM 은 나머지",
                          # N2: not a continuation to vCenter -- a new VM list, its first page, before and after
                          "남은 VM 보여줘", "VM 더 줘", "rest of the VMs",
                          # #1133 QA r1 Q1: another verb, a tail after the English, a turned-down question after the ask
                          "VM 나머지 다 지워줘", "나머지 VM 전부 꺼줘", "VM 나머지 좀 지워줘", "the remaining VMs are fine",
                          "don't show me the remaining VMs", "VM 나머지 보여줄 수 있어? 아니 됐어"):
                with self.subTest(other, groups=groups):
                    texts, _calls, _rows = self.run_flow([(V, VMS), (V, PNIC), (V, other)], groups=groups)
                    self.assertNotIn("16~30번째", texts[-1])
            # R2: a VM table since (whole) -- which VMs cannot be told; main's reading.
            with self.subTest("a VM table since", groups=groups):
                texts, _calls, _rows = self.run_flow([(V, VMS), (V, "vGPU 쓰는 VM 보여줘"), (V, named)], groups=groups)
                self.assertNotIn("16~30번째", texts[-1])
        # A restart in between: the aside is in the ledger's row, as the cut list itself would be.
        path = os.path.join(tempfile.mkdtemp(), "ledger.db")
        whole, _calls, _rows = self.run_flow([(V, VMS), (V, PNIC), (V, named)], groups="")
        self.run_flow([(V, VMS), (V, PNIC)], groups="", path=path)
        texts, _calls, _rows = self.run_flow([(V, named)], groups="", path=path)
        self.assertEqual(texts[0], whole[-1])

    def test_a_memory_the_process_has_and_the_ledger_does_not(self):
        # QA r3 of #1080, the note for this step. "No row = nothing" (turn_context.last_seen) means a memory NSX's process
        # still holds and the conversation's seed does not is not read on once the group is read. Where that happens:
        # the conversation's Turn is no longer kept by the gateway (TURNS_KEPT others came in between) AND the file cannot
        # give the row back -- it is older than BRCM_LEDGER_FOLLOW_HOURS, or it was never written (the file failed at that
        # answer). With the Turn kept, or the row in the file, or the file failing now (F-3), nothing changes. NSX's memory
        # is one for all chats, so what "today" reads on in these cells is whatever NSX opened last, this chat's or not.
        def gone(made):
            made._turns.clear()

        def a_day_older(made):
            book = ledger.get()
            with book._lock:
                book._db.execute("UPDATE turns SET ts = ts - 90000")
                book._db.commit()

        def failing(made):
            ledger.get().failed("write", RuntimeError("the lab's"))

        def working(made):
            ledger.get()._paused_until = 0.0

        document = [(N, EDGE), (N, REST)]
        whole, _calls, _rows = self.run_flow(document)
        self.assertIn("(이어서)", whole[1])
        cells = [("the turn gone, the row there", {1: [gone]}, True),
                 ("the row a day old, the turn kept", {1: [a_day_older]}, True),
                 ("the write failed, the turn kept", {0: [failing], 1: [working]}, True),
                 ("the turn gone and the row a day old", {1: [a_day_older, gone]}, False),
                 ("the turn gone and the row never written", {0: [failing], 1: [working, gone]}, False),
                 # A Turn made while the file fails is not read (Turn.unread, QA r1 of #1093 F-3): NSX answers from its
                 # own memory, as with the follow off.
                 ("the turn gone while the file fails", {1: [gone, failing]}, True)]
        for name, before, read_on in cells:
            with self.subTest(name):
                today, _calls, _rows = self.run_flow(document, before=before)
                self.assertEqual(today[1], whole[1])                         # unnamed: the process's memory, as it was
                texts, _calls, _rows = self.run_flow(document, groups=READ, before=before)
                if read_on:
                    self.assertEqual(texts[1], whole[1])
                else:
                    self.assertIn(NOTHING, texts[1])
        # A list is the same where the row was never written; a day later the product has dropped it by itself (600 s).
        a_list = [(N, SEGMENTS), (N, REST)]
        before = {0: [failing], 1: [working, gone]}
        today, _calls, _rows = self.run_flow(a_list, before=before)
        self.assertIn("16~19번째", today[1])
        texts, _calls, _rows = self.run_flow(a_list, groups=READ, before=before)
        self.assertIn(NOTHING, texts[1])

    def test_a_write_that_failed_is_made_with_the_next_answer(self):
        # ... and why the cells above need the Turn gone: the slot the file did not take stays "not written yet" in the
        # Turn (follow_written), so the next answer's row carries it.
        def failing(made):
            ledger.get().failed("write", RuntimeError("the lab's"))

        def working(made):
            ledger.get()._paused_until = 0.0

        _texts, _calls, rows = self.run_flow([(N, EDGE), (V, VMS)], before={0: [failing], 1: [working]})
        self.assertEqual(len(rows), 1)                                       # the first answer has no row
        self.assertIn(NSX, rows[0][1] or {})                                 # ... and its slot came with the second's


if __name__ == "__main__":
    unittest.main()
