"""NSX's continuation memory compared with the ledger's follow column (W-779; #1025, the NSX part, step 2: the shadow).

Step 1 wrote NSX's slot. This step has NSX compare, at the first read of its memory in a call, what it holds with what the
ledger says the user last saw (nsx_mcp.turn_context.compare), and the gateway count and log the lines as it does vCenter's
(handover.follow_shadow_report), under group names of their own: "nsx.doc", "nsx.rest". No answer changes.

The flows below run both products' real code through the gateway (the lab of test_cover_dropped, the product's memory on
as on 159) and pin two things at once: the line the shadow leaves, and the answer the user gets today. The second is what
the read step is measured against -- three of these answers are ones it is there to change:

- an NSX page the document comparison dropped, continued after a question answered with no hand-over in between (the
  limit of the cover, R771r4-1: `Turn.dropped` is cleared by such a question);
- the same, where the cover does stop it (a question answered by a hand-over in between): NSX is not even asked for the
  rest, but it read the dropped article while it looked at the question in between;
- a page the user did see, continued two answers later after another product's answer (the ledger empties NSX's document
  group there, as it does vCenter's);
- and one it has to keep: both products opened the same page, vCenter's stood, NSX's copy of it is in no row.

The comparison is made where NSX's groups are not read from the ledger: since they are read by default (the admin's
decisions 2 and 3 on #1083) the flows run with "nsx.none" -- the setting these cells were written in.

Run with:  cd tests && PYTHONPATH=../src:.:../../servers/vcenter-mcp/src:../../servers/nsx-mcp/src python3 -m unittest test_nsx_shadow_1025
"""
import os
import tempfile
import unittest
from unittest import mock

import test_gateway as TG
from brcm_mcp import handover, ledger

NSX = "nsx:"
LEDGER_ENV = ("BRCM_LEDGER", "BRCM_LEDGER_PATH", "BRCM_LEDGER_FOLLOW", "BRCM_LEDGER_FOLLOW_GROUPS", "BRCM_LEDGER_FOLLOW_HOURS")
EDGE = "NSX Edge 배포 방법"
REST = "나머지 보여줘"
SEGMENTS = "세그먼트 목록 보여줘"
DROPPED = "Segment 포트 연결 안 됨"                      # asked of vcenter_query: vCenter's KB 324542 stands, NSX's page is dropped
PNIC = "지난 60일 esx10 vmnic dropped 있어?"            # vCenter's NIC table: nothing to continue after it
NOTHING = "이어서 보여줄 내용이 없습니다"


class TestTheShadowThroughTheGateway(unittest.TestCase):
    # The lab of the lifecycle tests, borrowed and not named in the module, so that the loader does not take its tests too.
    setUpClass = classmethod(lambda cls: TG.TestTheLifecycleTableIsADocumentAnswer.setUpClass.__func__(cls))
    ask_in_turn = TG.TestTheLifecycleTableIsADocumentAnswer.ask_in_turn

    def run_flow(self, questions, follow=None, path=None, compare=True, groups="nsx.none"):
        """(the answers, the products called, NSX's lines of each answer's box, the shadow's log lines).
        `path`: a ledger file to go on with (a restart); `compare` False leaves NSX's comparison out -- step 1 as it was;
        `groups`: BRCM_LEDGER_FOLLOW_GROUPS (None: unset, the shipped default, which reads NSX's groups)."""
        import vcenter_mcp.config as vcc
        from nsx_mcp import turn_context
        original = vcc.Config

        def with_memory(**kw):
            kw["turn_memory"] = "global"                 # the lab's is "none"; 159 runs with the product's memory on
            return original(**kw)

        env = {"BRCM_STARTER_CHIPS": "off", "BRCM_LEDGER": "on",
               "BRCM_LEDGER_PATH": path or os.path.join(tempfile.mkdtemp(), "ledger.db")}
        if follow is not None:
            env["BRCM_LEDGER_FOLLOW"] = follow
        if groups is not None:
            env["BRCM_LEDGER_FOLLOW_GROUPS"] = groups
        seen = []
        report = handover.follow_shadow_report

        def kept(box, *turn):
            seen.append([line for line in (box.compared if box is not None else []) if line[0] == NSX])
            return report(box, *turn)

        patches = [mock.patch.object(vcc, "Config", with_memory), mock.patch.object(handover, "follow_shadow_report", kept),
                   mock.patch.dict(os.environ)]
        if not compare:
            patches.append(mock.patch.object(turn_context, "compare", lambda *a, **k: None))
        for patch in patches:
            patch.start()
        try:
            for key in LEDGER_ENV:
                os.environ.pop(key, None)
            os.environ.update(env)
            ledger.reset()
            handover.shadow_reset()
            with self.assertLogs("brcm_mcp.handover", "INFO") as logs:
                handover.log.info("flow starts")         # assertLogs needs one line
                texts, calls = self.ask_in_turn(questions)
            stats = {group: list(counts) for group, counts in handover._shadow_stats.items()}
        finally:
            for patch in reversed(patches):
                patch.stop()
            ledger.reset()
        said = [record.getMessage() for record in logs.records if "handover ledger shadow" in record.getMessage()]
        return texts, calls, seen, said, stats

    def brief(self, lines):
        return [(group, method, same, mine is None, theirs is None) for _t, group, method, same, mine, theirs, _a, _s in lines]

    def test_a_conversation_nsx_answered_itself_has_no_difference(self):
        texts, calls, seen, said, stats = self.run_flow([("nsx_query", EDGE), ("nsx_query", REST), ("nsx_query", SEGMENTS),
                                                         ("nsx_query", REST)])
        self.assertIn("p.2773", texts[0])
        self.assertIn("(이어서)", texts[1])
        self.assertIn("16~19번째", texts[3])
        self.assertTrue(all(line[3] for lines in seen for line in lines), seen)
        self.assertEqual(self.brief(seen[1]), [("nsx.doc", "last_was_kb", True, False, False)])
        self.assertIn(("nsx.rest", "next_page", True, False, False), self.brief(seen[3]))
        self.assertEqual(said, [])                                           # nothing to say: every line the same
        self.assertEqual(stats["nsx.doc"][1], 0)
        self.assertEqual(stats["nsx.rest"], [1, 0])
        self.assertEqual(sorted(stats), ["nsx.doc", "nsx.rest"])             # vCenter's six groups are read, not compared

    def test_a_dropped_page_read_on_after_a_question_between(self):
        # The cover's own limit (R771r4-1): a question answered with no hand-over clears Turn.dropped, and the rest after
        # it reaches the page NSX was asked for and the user never got. The shadow sees it; the read step ends it.
        texts, calls, seen, said, stats = self.run_flow([("vcenter_query", DROPPED), ("vcenter_query", PNIC),
                                                         ("vcenter_query", REST)])
        self.assertEqual(calls, ["vcenter", "nsx", "vcenter", "vcenter", "nsx"])
        self.assertIn("KB 324542", texts[0])
        self.assertIn("(이어서)", texts[2])
        self.assertNotIn("KB 324542", texts[2])                              # today's answer: NSX's page, not seen before
        self.assertEqual(self.brief(seen[2]), [("nsx.doc", "last_was_kb", False, False, True)])
        mine = seen[2][0][4]
        self.assertTrue(mine["last_was_kb"] and mine["kb_article"])
        self.assertEqual(len(said), 1)
        self.assertIn("nsx.doc.last_was_kb: the ledger has nothing (target 'nsx:', ledger row none): product ", said[0])
        self.assertTrue(said[0].endswith("ledger null"))
        self.assertEqual(stats["nsx.doc"][1], 1)

    def test_where_the_cover_stops_the_rest_nsx_is_not_asked_for_it(self):
        texts, calls, seen, said, stats = self.run_flow([("vcenter_query", DROPPED), ("nsx_query", PNIC),
                                                         ("vcenter_query", REST)])
        self.assertIn(NOTHING, texts[2])
        self.assertIn("직전 답은 이어서 볼 쪽이 없는 답", texts[2])           # the cover's own sentence
        self.assertEqual(seen[2], [])                                        # no NSX call, so nothing compared
        # ... but the question in between came to nsx_query, and NSX looked at the article it holds -- the dropped one --
        # before the gateway's answer took over.
        self.assertEqual(self.brief(seen[1]), [("nsx.doc", "kb_article", False, False, True)])
        self.assertEqual(len(said), 1)
        self.assertIn("nsx.doc.kb_article: the ledger has nothing", said[0])

    def test_a_page_the_user_saw_and_another_products_answer_after_it(self):
        texts, calls, seen, said, stats = self.run_flow([("nsx_query", EDGE), ("vcenter_query", PNIC), ("vcenter_query", REST)])
        self.assertIn("p.2773", texts[0])
        self.assertIn("p.2773", texts[2])                                    # today's answer: the page from two answers ago
        self.assertIn("(이어서)", texts[2])
        # The row of vCenter's answer emptied NSX's document group (step 1, as for vCenter's own slot): a difference.
        self.assertEqual(self.brief(seen[2]), [("nsx.doc", "last_was_kb", False, False, True)])
        self.assertIsNotNone(seen[2][0][6])                                  # there is a row, and it says "no document"
        self.assertIn("the ledger has nothing (target 'nsx:', ledger row ", said[0])
        self.assertNotIn("ledger row none", said[0])

    def test_a_dropped_document_opened_after_an_nsx_list(self):
        # QA of #1082, P2-1 -- the flow it was found in. vCenter's KB stands and NSX's page is dropped; an NSX list the
        # user does get; "더 자세히 알려줘" then opens the dropped document. The list's row used to say that document was
        # the one being read, and the shadow had no line at the read that mattered.
        texts, calls, seen, said, stats = self.run_flow([("vcenter_query", DROPPED), ("nsx_query", SEGMENTS),
                                                         ("nsx_query", "더 자세히 알려줘")])
        self.assertIn("KB 324542", texts[0])
        self.assertIn("19개", texts[1])
        self.assertIn("문서", texts[2])                                      # today's answer: a document nobody was shown
        doc = [line for line in seen[2] if line[1] == "nsx.doc"]
        self.assertEqual([(same, theirs is None) for _t, _g, _m, same, _mine, theirs, *_ in doc], [(False, True)])
        self.assertTrue(doc[0][4]["kb_article"])
        self.assertTrue(any("nsx.doc." in line and "the ledger has nothing" in line for line in said), said)

    def test_a_stale_document_met_at_every_question_is_one_finding_met_again(self):
        # QA r2 of #1082, P3 -- its flow. NSX's page is dropped and stays in NSX's memory; every NSX question after it
        # looks at that document first (is the sentence a section of it, does it quote it), so each one compares and each
        # one differs. All of them are counted and logged; from the second line with the same two values they say "again".
        # The first list answer is not one of those: it took last_was_kb off, so the value it was compared with is another.
        texts, calls, seen, said, stats = self.run_flow([("vcenter_query", DROPPED), ("nsx_query", "T0 게이트웨이 보여줘"),
                                                         ("nsx_query", "IP 풀 목록"), ("nsx_query", "트랜스포트 노드 목록"),
                                                         ("nsx_query", "더 자세히 알려줘")])
        self.assertIn("KB 324542", texts[0])
        self.assertEqual([self.brief(lines) for lines in seen[1:]], [[("nsx.doc", "kb_article", False, False, True)]] * 4)
        self.assertEqual([seen[k][0][4]["last_was_kb"] for k in (1, 2, 3, 4)], [True, False, False, False])
        self.assertEqual(stats["nsx.doc"], [5, 4])
        self.assertEqual(len(said), 4)
        self.assertEqual([", again (target" in line for line in said], [False, False, True, True])
        self.assertTrue(all("nsx.doc.kb_article: the ledger has nothing" in line for line in said))
        self.assertIn("문서", texts[4])                                      # the read that matters still has its line

    def test_the_same_page_from_both_products(self):
        # vCenter's copy of p.2773 stood, NSX's is in no row (it did not answer) -- and it is the page the user read.
        # The shadow calls it a difference. (Step 3 writes NSX's copy as seen -- Turn.seen_too -- so a "나머지" right after
        # it goes on; in this flow vCenter's answer comes in between, and the read ends the document there as it does any
        # NSX page another product answered after: test_nsx_read_1025.)
        texts, calls, seen, said, stats = self.run_flow([("vcenter_query", EDGE), ("vcenter_query", PNIC), ("vcenter_query", REST)])
        self.assertEqual(calls[:2], ["vcenter", "nsx"])
        self.assertIn("p.2773", texts[0])
        self.assertIn("p.2773", texts[2])
        self.assertIn("(이어서)", texts[2])
        self.assertEqual(self.brief(seen[2]), [("nsx.doc", "last_was_kb", False, False, True)])

    def test_after_a_restart_the_product_has_nothing(self):
        path = os.path.join(tempfile.mkdtemp(), "ledger.db")
        texts, _calls, _seen, _said, _stats = self.run_flow([("nsx_query", EDGE)], path=path)
        self.assertIn("p.2773", texts[0])
        # A new gateway and new products on the same file: the turn starts from the ledger, NSX's memory from nothing.
        texts, calls, seen, said, stats = self.run_flow([("nsx_query", REST)], path=path)
        self.assertIn(NOTHING, texts[0])                                     # today's answer after a restart
        doc = [line for line in seen[0] if line[1] == "nsx.doc"]
        self.assertEqual(self.brief(doc), [("nsx.doc", "last_was_kb", False, True, False)])
        self.assertTrue(doc[0][5]["kb_article"])
        self.assertTrue(any("nsx.doc.last_was_kb: the product has nothing (target 'nsx:'" in line for line in said), said)

    def test_only_a_setting_that_compares(self):
        flow = [("vcenter_query", DROPPED), ("vcenter_query", PNIC), ("vcenter_query", REST)]
        for follow, compared in (("off", False), ("on", False), ("shadow", True), ("read", True), (None, True)):
            with self.subTest(follow):
                _texts, _calls, seen, said, stats = self.run_flow(flow, follow=follow)
                self.assertEqual(any(seen), compared)
                self.assertEqual("nsx.doc" in stats, compared)
                self.assertEqual(any("nsx." in line for line in said), compared)
                if follow == "shadow":
                    # vCenter's own groups are compared in this setting too: counted apart from NSX's of the same name.
                    self.assertIn("doc", stats)
        # The shipped default reads NSX's groups: nothing of NSX's is compared there (a group read is not compared).
        _texts, _calls, seen, said, stats = self.run_flow(flow, groups=None)
        self.assertEqual((any(seen), "nsx.doc" in stats, any("nsx." in line for line in said)), (False, False, False))

    def test_the_answers_are_the_same_with_the_comparison_and_without(self):
        flows = ([("nsx_query", EDGE), ("nsx_query", REST), ("nsx_query", SEGMENTS), ("nsx_query", REST)],
                 [("vcenter_query", DROPPED), ("vcenter_query", PNIC), ("vcenter_query", REST)],
                 [("vcenter_query", DROPPED), ("nsx_query", PNIC), ("vcenter_query", REST)],
                 [("nsx_query", EDGE), ("vcenter_query", PNIC), ("vcenter_query", REST)],
                 [("vcenter_query", EDGE), ("vcenter_query", PNIC), ("nsx_query", "더 자세히 알려줘")])
        lines = 0
        for questions in flows:
            for follow in (None, "shadow"):
                with self.subTest(first=questions[0], follow=follow):
                    texts, calls, seen, _said, _stats = self.run_flow(questions, follow=follow)
                    plain, plain_calls, unseen, _s, _t = self.run_flow(questions, follow=follow, compare=False)
                    self.assertEqual((texts, calls), (plain, plain_calls))
                    self.assertFalse(any(unseen))
                    lines += sum(len(of) for of in seen)
        self.assertGreater(lines, 20)


if __name__ == "__main__":
    unittest.main()
