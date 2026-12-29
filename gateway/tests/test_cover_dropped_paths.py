"""W-779 step 5: the hand-overs besides the document peers that drop an answer, with no record of it kept.

test_cover_dropped pins `_other_documents` (vCenter's and NSX's documents weighed against each other), the one place that
still writes `Turn.dropped`. It was written in three more places, each a hand-over that asks a product first and goes on
with main's route when the answer is not the one wanted:

  * PNIC_NOW    -- a host's NIC drops of the last hour asked of vCenter; no NIC table back (a name it does not know);
  * PNIC_LONGER -- a longer period asked of Operations; a refusal back, or a total of part of the period;
  * LOGS_DOCS   -- a how-to said to logs_query asked of vCenter's documents; no document back.

These write none now (W-779 step 5, the second removal). Here the four products' real code answers (test_ga3_768.Lab;
Operations with the drop counters of the G-62 tests, vCenter with kb/vcenter and VC_TURN_MEMORY=global as 159 runs it),
each case in every setting of the ledger's follow. The table was pinned with the record kept and switched off before it was
taken away (#1034, #1045), and is the table without it:

  * no answer on these paths shows a page or a list the user was not shown;
  * one shape is worded differently than it was with the record: after a PNIC_NOW miss, with nothing answered before,
    "나머지 보여줘" (or "계속") asked of nsx_query was the gateway's own "nothing to continue" and is vCenter's now (one
    call more);
  * PNIC_LONGER left no record to act on even then.

A dropped answer is not the answer booked either (Turn.books, QA of #1034): what `_forward` wrote into the turn for it --
the product that answered last, most of all -- is put back when the answer is dropped. After Operations' part of a
period is set aside and NSX refuses, the turn is as it was before the question, not Operations'.

The dropped answers of today's products are refusals. What happens when one can be continued is in the last tests,
with vCenter made to answer so -- on these paths and on a fourth, the documents chip a value answered (LOGS_DOCS_CHIP):
with the follow read nothing of it reaches the user from any tool; with the follow off it is the product's own memory
again, from vcenter_query and from nsx_query (NSX has nothing and names vcenter_query) -- the cell the record covered.
"""
import json
import os
import tempfile
import unittest
from unittest import mock

import test_ga3_768 as G
import test_gateway as TG
import test_incident as TI
from _clock import kinds, still
from brcm_mcp import handover, ledger

LEDGER_ENV = ("BRCM_LEDGER", "BRCM_LEDGER_PATH", "BRCM_LEDGER_FOLLOW", "BRCM_LEDGER_FOLLOW_GROUPS", "BRCM_LEDGER_FOLLOW_HOURS")
GROUPS = "doc,rest,fleet,object,notes,question"
# The follow switched off, written, compared, read from the ledger's file (159) and read with no file -- each said in
# full, so the cases mean the same whatever a deployment's default is -- and "default": none of the variables set, what
# a fresh install runs (read with no file since W-779 step 5).
MODES = ("off", "on", "shadow", "read", "read, no file", "default")
READS = ("read", "read, no file", "default")
TOOLS = ("vcenter_query", "nsx_query", "ops_query", "logs_query")
REST = "나머지 보여줘"

NOTHING = "이어서 보여줄 내용이 없습니다. 이전 답이 완결됐거나 세션이 바뀌었습니다"       # vCenter's, NSX's
NO_OPS_LIST = "이어서 보여줄 Operations 목록이 없습니다"
NO_LOG_LIST = "이어 볼 로그 목록이 없습니다"
GATEWAYS = "직전 답은 이어서 볼 쪽이 없는 답이었습니다"                                     # handover.DROPPED_REST, not said here
VM_ROWS = "16~30번째"
CAUSE_REST = "KB 440685 · Cause (이어서)"

A_LIST = ("vcenter_query", "VM 목록 보여줘")
A_PAGE = ("vcenter_query", "KB 440685 Cause 보여줘")
UNKNOWN_HOST = "esx99 NIC 패킷 드롭"                      # PNIC_NOW: vCenter has no such host, Operations has no such object
WHOLE = "최근 7일 esx10 물리 NIC 드롭 있어?"             # PNIC_LONGER: Operations reads the seven days whole -- its answer
PART = "최근 60일 esx10 물리 NIC 드롭 있어?"             # ... 1,440 hourly sums, cut at 1,000: part of the period, set aside
PART_MAINS = "esx10 업링크 드롭 지난 60일"                # ... and main's route asks Operations the same: the answer set aside
PART_ON = "지난 60일 esx10 vmnic dropped 있어?"          # ... and NSX hands the sentence on to vCenter
NO_DOCUMENT = "auth 로그 수집 방법"                       # LOGS_DOCS: vCenter's roadmap refusal, Logs answers as on main

# name: (the questions before, {the tool "나머지 보여줘" is asked of: a text its answer holds}).
CASES = {}
for _name, _before, _wanted in (
        # PNIC_NOW. vCenter's "no such host" is dropped and Operations says the same: no answer of a product's to go on with.
        ("the last hour, a host nobody knows", [("logs_query", UNKNOWN_HOST)],
         {"vcenter_query": NOTHING, "nsx_query": NOTHING, "ops_query": NO_OPS_LIST, "logs_query": NO_LOG_LIST}),
        # ... and what the user was reading before it is what goes on, from whichever tool.
        ("a list, then the last hour of a host nobody knows", [A_LIST, ("logs_query", UNKNOWN_HOST)], VM_ROWS),
        ("a page, then the last hour of a host nobody knows", [A_PAGE, ("nsx_query", UNKNOWN_HOST)], CAUSE_REST),
        # PNIC_LONGER. Read whole, Operations' answer is the user's: nothing is dropped.
        ("a longer period Operations reads whole", [("nsx_query", WHOLE)], NO_OPS_LIST),
        # Part of the period: set aside. Main's route asks Operations the same, and the answer set aside is shown after all.
        ("part of the period, main's route is Operations too", [("vcenter_query", PART_MAINS)], NO_OPS_LIST),
        # ... or the tool asked answers: vCenter itself, Logs, NSX with its refusal, NSX handing it on to vCenter.
        ("part of the period, vCenter answers", [("vcenter_query", PART)], NOTHING),
        ("part of the period, Logs answers", [("logs_query", PART)], NO_LOG_LIST),
        # NSX's refusal is what the user got: nothing is booked, as after any refusal (Operations' part was set aside).
        ("part of the period, NSX refuses", [("nsx_query", PART)],
         {"vcenter_query": NOTHING, "nsx_query": NOTHING, "ops_query": NO_OPS_LIST, "logs_query": NO_LOG_LIST}),
        ("part of the period, NSX hands it on to vCenter", [("nsx_query", PART_ON)], NOTHING),
        ("a list, then part of the period and NSX's refusal", [A_LIST, ("nsx_query", PART)], VM_ROWS),
        ("a page, then part of the period handed on to vCenter", [A_PAGE, ("nsx_query", PART_ON)], NOTHING),
        # LOGS_DOCS. vCenter's refusal is dropped and Logs answers: its "나머지" is Logs', from whichever tool.
        ("a how-to the documents do not have", [("logs_query", NO_DOCUMENT)], NO_LOG_LIST),
        ("a page, then a how-to the documents do not have", [A_PAGE, ("logs_query", NO_DOCUMENT)], NO_LOG_LIST),
        ("a list, then a how-to the documents do not have", [A_LIST, ("logs_query", NO_DOCUMENT)], NO_LOG_LIST)):
    CASES[_name] = (_before, _wanted if isinstance(_wanted, dict) else dict.fromkeys(TOOLS, _wanted))

# Turn.last_product when the questions before have been answered: the product whose answer the user got.
LEFT = {
    "the last hour, a host nobody knows": None,
    "a list, then the last hour of a host nobody knows": "vcenter",
    "a page, then the last hour of a host nobody knows": "vcenter",
    "a longer period Operations reads whole": "ops",
    "part of the period, main's route is Operations too": "ops",
    "part of the period, vCenter answers": "vcenter",
    "part of the period, Logs answers": "logs",
    "part of the period, NSX refuses": None,
    "part of the period, NSX hands it on to vCenter": "vcenter",
    "a list, then part of the period and NSX's refusal": "vcenter",
    "a page, then part of the period handed on to vCenter": "vcenter",
    "a how-to the documents do not have": "logs",
    "a page, then a how-to the documents do not have": "logs",
    "a list, then a how-to the documents do not have": "logs",
}


class TestTheOtherHandOversThatDropAnAnswer(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        kb = os.path.join(TI.ROOT, "kb", "vcenter")
        if not os.path.isfile(os.path.join(kb, "kb-vcf91-vcenter-20261006.tar")):
            raise unittest.SkipTest("kb/vcenter not in this checkout")
        from vcenter_mcp.kb import KnowledgeBase
        cls.KB = KnowledgeBase(source=kb).load()
        # Operations with a host's drop counters behind it (#768 G-62): the fake of test_incident has none to read.
        drops = TG.TestAHostNicsDropsOperationsAnswer
        drops.setUpClass()
        cls.operations = staticmethod(lambda: drops("test_the_line_takes_the_place_of_the_vm_advice").ops_service(2800))

    def run_case(self, questions, mode="off", vcenter_answers=None, logs_fails=()):
        """(the last answer, the tools the last call reached, (Turn.dropped, Turn.last_product) after it). `vcenter_answers`
        makes vCenter answer a sentence as it answers another ({sentence: the other}); Logs fails the sentences in
        `logs_fails`. None of the ledger's variables set is the mode "default"."""
        env = {"BRCM_STARTER_CHIPS": "off", "BRCM_LEDGER_FOLLOW": "off"}
        if mode == "default":
            del env["BRCM_LEDGER_FOLLOW"]
        elif mode != "off":
            env["BRCM_LEDGER_FOLLOW"] = "read" if mode.startswith("read") else mode
            if mode.startswith("read"):
                env["BRCM_LEDGER_FOLLOW_GROUPS"] = GROUPS
            if mode != "read, no file":
                env.update({"BRCM_LEDGER": "on", "BRCM_LEDGER_PATH": os.path.join(tempfile.mkdtemp(), "ledger.db")})
        build, kb, answers, logs_service = TI.VC_DEMO.build, self.KB, vcenter_answers or {}, TI.TL.service

        def vcenter(*a, **k):
            svc = build(*a, **k)
            svc.kb = kb
            if answers:
                ask = svc.query

                async def query(request="", **kw):
                    return await ask(request=answers.get(request, request), **kw)
                svc.query = query
            return svc

        def logs(*a, **k):
            svc = logs_service(*a, **k)
            ask = svc.query

            async def query(request, **kw):
                if request in logs_fails:
                    return {"error": "request_failed", "detail": "Logs did not answer (made to fail here)"}
                return await ask(request, **kw)
            svc.query = query
            return svc
        # The libraries under the tools keep every tool function they have seen (fastmcp's and docket's caches of signatures),
        # and a lab's tool functions hold its four services -- some 7 MB a lab, several hundred labs. The services are
        # emptied when the case is over.
        made = []

        def kept(make):
            def service(*a, **k):
                made.append(make(*a, **k))
                return made[-1]
            return service
        nsx = G.SF.nsx_demo()
        patches = [mock.patch.dict(os.environ), mock.patch.object(TI.VC_DEMO, "build", kept(vcenter)),
                   mock.patch.object(TI.OPS_T, "service", kept(lambda *a, **k: self.operations())),
                   mock.patch.object(TI.TL, "service", kept(logs)), mock.patch.object(nsx, "build", kept(nsx.build))]
        for p in patches:
            p.start()
        try:
            for key in LEDGER_ENV:
                os.environ.pop(key, None)
            os.environ.update(env)
            ledger.reset()
            handover.shadow_reset()
            lab = G.Lab()
            for tool, question in questions:
                before = len(lab.calls)
                text = lab.text(tool, question)
            turns = [t for m in lab.parent.middleware for t in getattr(m, "_turns", {}).values()]
            return still(text), lab.calls[before:], [(t.dropped, t.last_product) for t in turns][0]
        finally:
            for p in reversed(patches):
                p.stop()
            ledger.reset()
            for service in made:
                vars(service).clear()

    def test_each_case_in_every_setting_of_the_follow(self):
        for name, (before, wanted) in CASES.items():
            for tool, said in wanted.items():
                answers = {}
                for mode in MODES:
                    with self.subTest(name, asked=tool, follow=mode):
                        text = self.run_case(before + [(tool, REST)], mode)[0]
                        self.assertIn(said, text, text[:300])
                        self.assertNotIn(GATEWAYS, text)
                        answers[mode] = text
                with self.subTest(name, asked=tool, same="in every setting"):
                    # One answer in every setting -- where NSX's groups are read (read and the default, since the
                    # admin's decision 3 on #1083) NSX's "nothing" itself, vCenter not asked: the same sentence.
                    def said_of(text):
                        try:
                            return json.loads(text).get("reply") or text
                        except ValueError:
                            return text
                    self.assertEqual(len(kinds(said_of(t) for t in answers.values())), 1)
                    for reads in (True, False):
                        self.assertLessEqual(len(kinds(t for m, t in answers.items() if (m in READS) == reads)), 1)

    def test_what_the_question_before_leaves_in_the_turn(self):
        # No record of a dropped answer is left by these paths (`Turn.dropped` stays as it was: nothing). The product
        # booked as the last to answer is the one whose answer the user got: after NSX's refusal it is not Operations (its
        # part of the period was set aside) but whoever it was before.
        self.assertEqual(set(LEFT), set(CASES))
        for name, last_product in LEFT.items():
            with self.subTest(name):
                self.assertEqual(self.run_case(CASES[name][0])[2], (None, last_product))

    def test_the_one_cell_the_record_used_to_word(self):
        # After the miss nothing is booked as answered, so NSX is asked, has nothing and names vcenter_query. The record
        # answered there in the gateway's words ("직전 답은 이어서 볼 쪽이 없는 답이었습니다") with no call more; now vCenter is
        # asked and says its own "nothing to continue". Neither is a page or a list.
        # Any sentence the gateway reads as the rest ("계속" too, QA of #1052 P3-1): one shape, not one sentence.
        for rest in (REST, "계속"):
            questions = CASES["the last hour, a host nobody knows"][0] + [("nsx_query", rest)]
            for mode in ("off", "read", "read, no file", "default"):
                with self.subTest(rest, follow=mode):
                    text, reached, _left = self.run_case(questions, mode)
                    self.assertIn(NOTHING, text)
                    self.assertNotIn(GATEWAYS, text)
                    # Where NSX's groups are read its "nothing" is the answer (the guard of #1091, the default since the
                    # admin's decision 3 on #1083); elsewhere vCenter is asked and says its own.
                    self.assertEqual(reached, ["nsx_query"] if mode in READS else ["nsx_query", "vcenter_query"])

    # Today's products refuse on these paths. Made to answer with something that has a rest, the dropped answer is one the
    # user could be handed on "나머지 보여줘":
    #   PNIC_NOW        vCenter answers the sentence with a page -- as it did with the KB loaded, a document for "호스트별
    #                   NIC 드롭 많은 순서" (review R786-4) -- the page is dropped and Operations' "no such object" is shown;
    #   LOGS_DOCS       vCenter answers the how-to with a cut list, the list is dropped, and Logs fails;
    #   LOGS_DOCS_CHIP  the documents chip pressed, vCenter answers its core with a cut list, and the gateway says the
    #                   documents were not searched.
    # (the question, what vCenter is made to answer, what Logs fails, a text of what the user is shown, a text of the
    # dropped answer's rest).
    FORCED = {"PNIC_NOW": (("nsx_query", UNKNOWN_HOST), {UNKNOWN_HOST: "KB 317923 보여줘"}, (), "not_found",
                           "KB 317923 · Issue/Introduction (이어서)"),
              "LOGS_DOCS": (("logs_query", NO_DOCUMENT), {NO_DOCUMENT: "VM 목록 보여줘"}, (NO_DOCUMENT,), "request_failed", VM_ROWS),
              "LOGS_DOCS_CHIP": (("logs_query", NO_DOCUMENT + " 문서에서 찾아줘"), {NO_DOCUMENT: "VM 목록 보여줘"}, (),
                                 "문서 검색이 이 문장을 받지 않았습니다", VM_ROWS)}

    def test_a_dropped_answer_that_could_be_continued_is_not_the_answer_booked(self):
        # QA of #1034: the forward had booked the turn as vCenter's by the time the answer was dropped, an error does
        # not book it again, so "나머지" from any tool was sent straight to vCenter and the follow of that turn was written
        # as vCenter's -- a page (rows) the user never saw, in every setting. The turn is put back as it was (Turn.books):
        # nobody answered, and with the follow read no tool hands the dropped answer out -- with no record of it kept.
        for path, (question, vcenter_answers, logs_fails, shown, unseen) in self.FORCED.items():
            for mode in READS:
                with self.subTest(path, follow=mode):
                    text, _reached, left = self.run_case([question], mode, vcenter_answers, logs_fails)
                    self.assertIn(shown, text)                              # what the user was shown
                    self.assertEqual(left, (None, None))                    # no record, nobody booked
                for tool, said in (("vcenter_query", NOTHING), ("nsx_query", NOTHING), ("ops_query", NO_OPS_LIST),
                                   ("logs_query", NO_LOG_LIST)):
                    with self.subTest(path, follow=mode, asked=tool):
                        text, reached, _left = self.run_case([question, (tool, REST)], mode, vcenter_answers, logs_fails)
                        self.assertIn(said, text)
                        self.assertNotIn(unseen, text)
                        self.assertEqual(reached[0], tool)                  # asked where the model asked: no last product
        # ... and with something read before it, that is what goes on -- from every tool, as after any failed question.
        for path, first, reading in (("PNIC_NOW", A_LIST, VM_ROWS), ("LOGS_DOCS", A_PAGE, CAUSE_REST), ("LOGS_DOCS_CHIP", A_PAGE, CAUSE_REST)):
            question, vcenter_answers, logs_fails, _shown, unseen = self.FORCED[path]
            for mode in READS:
                for tool in TOOLS:
                    with self.subTest(path, read_before=first[1], follow=mode, asked=tool):
                        text, reached, left = self.run_case([first, question, (tool, REST)], mode, vcenter_answers, logs_fails)
                        self.assertIn(reading, text)
                        self.assertNotIn(unseen, text)
                        self.assertEqual(reached, ["vcenter_query"])

    def test_what_is_put_back_is_all_an_answer_asked_for_writes(self):
        # _forward writes the product, the KBs the answer named and (Operations) what an alert answer promised next.
        turn = handover.Turn()
        turn.last_product, turn.last_kb = "ops", [{"kb": "440685"}]
        turn.ops_next, turn.ops_cut, turn.ops_gantt = (1.0, ["WARNING"]), (1.0, "WARNING", 5), True
        was = (turn.last_product, turn.answers, turn.last_kb, turn.ops_next, turn.ops_cut, turn.ops_gantt)
        books = turn.books()
        turn.last_product, turn.last_kb, turn.ops_next, turn.ops_cut, turn.ops_gantt = "vcenter", None, None, None, False
        self.assertEqual(turn.answers, was[1] + 1)
        turn.put_back(books)
        self.assertEqual((turn.last_product, turn.answers, turn.last_kb, turn.ops_next, turn.ops_cut, turn.ops_gantt), was)

    def test_with_the_follow_off_the_dropped_answer_is_the_products_memory_again(self):
        # The price of BRCM_LEDGER_FOLLOW=off, as for the page not shown (test_ga3_768, test_cover_discarded; #982): the
        # product continues what it answered last, shown or not. Pinned so that it is seen, not wanted. The turn is put
        # back all the same, so with nothing read before it only a "나머지" that reaches vCenter gets it: asked of
        # vcenter_query, or of nsx_query (NSX has nothing and names vcenter_query). The second is the cell the record
        # covered on PNIC_NOW and LOGS_DOCS while it was kept -- with a dropped answer that can be continued, which
        # today's products do not give on these paths.
        for path, (question, vcenter_answers, logs_fails, _shown, unseen) in self.FORCED.items():
            with self.subTest(path):
                ask = lambda tool: self.run_case([question, (tool, REST)], "off", vcenter_answers, logs_fails)   # noqa: E731
                self.assertIn(unseen, ask("vcenter_query")[0])
                text, reached, _left = ask("nsx_query")
                self.assertIn(unseen, text)
                self.assertEqual(reached, ["nsx_query", "vcenter_query"])
                self.assertIn(NO_OPS_LIST, ask("ops_query")[0])
                self.assertIn(NO_LOG_LIST, ask("logs_query")[0])
        # With a vCenter answer read before it the turn is vCenter's -- rightly -- and every tool's "나머지" reaches the
        # product, whose own memory is the dropped answer and not the list (the page) the user was reading.
        for path, first in (("PNIC_NOW", A_LIST), ("LOGS_DOCS", A_PAGE), ("LOGS_DOCS_CHIP", A_PAGE)):
            question, vcenter_answers, logs_fails, _shown, unseen = self.FORCED[path]
            for tool in TOOLS:
                with self.subTest(path, read_before=first[1], asked=tool):
                    text, reached, _left = self.run_case([first, question, (tool, REST)], "off", vcenter_answers, logs_fails)
                    self.assertIn(unseen, text)
                    self.assertEqual(reached, ["vcenter_query"])

    def test_a_dropped_list_asked_for_by_its_noun(self):
        # LOGS_DOCS with Logs answering, as on main: vCenter's cut list is dropped and the bare "나머지" is Logs' (it
        # answered last). With the list's noun the sentence is vCenter's: rows 16~30 of a list the user never saw with the
        # follow off or only written (seen, not wanted, as above), vCenter's "nothing" with it read -- the ledger's doing,
        # as it was while the record was kept (the record read the bare sentence only).
        a_list = {NO_DOCUMENT: "VM 목록 보여줘"}
        for mode, said in (("off", VM_ROWS), ("shadow", VM_ROWS), ("read", NOTHING), ("read, no file", NOTHING), ("default", NOTHING)):
            with self.subTest(follow=mode):
                asked = [("logs_query", NO_DOCUMENT), ("vcenter_query", "VM 나머지 보여줘")]
                self.assertIn(said, self.run_case(asked, mode, a_list)[0])
                asked = [("logs_query", NO_DOCUMENT), ("vcenter_query", REST)]
                self.assertIn(NO_LOG_LIST, self.run_case(asked, mode, a_list)[0])

if __name__ == "__main__":
    unittest.main()
