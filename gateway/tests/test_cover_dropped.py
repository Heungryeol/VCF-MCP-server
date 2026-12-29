"""W-779 step 5, before any cover device is taken away: what the user is answered with after a hand-over dropped an answer.

`Turn.dropped` (handover.dropped_rest) stops a "나머지 보여줘" from continuing an answer the hand-over asked of the other
product and dropped. The ledger's read mode (BRCM_LEDGER_FOLLOW=read, groups doc and rest) is meant to make it unnecessary for
vCenter's memory. These cases run the questions that device was written for (R771r3-2, R771r4-1, R771r4-3) through both
products' real code with VC_TURN_MEMORY=global, the way 159 runs, the device kept or switched off, in every
setting of the ledger's follow (MODES) -- and pin the answer of each. The answers are the same in all of them today: that is what
a PR taking the device away has to keep, and where one of these cells ever changes, the PR says so.

The memory of the test lab of test_gateway.TestTheLifecycleTableIsADocumentAnswer is "none"; this one is "global".

The device is still written here, by `_other_documents`, and only here (W-779 step 5: the other three hand-overs that wrote it
write none, test_cover_dropped_paths) -- for NSX's dropped answer and for vCenter's alike. vCenter's half was taken away
once and put back (#1078): a dropped "찾지 못했습니다" of vCenter's never reaches the ledger's follow, so the follow still holds
what the user saw before it, and without the record a "나머지" handed to vCenter went on with a list from two questions back
(QA round 2, P1); a dropped table of vCenter's has a next page of its own (QA round 1, P2). NSX's half stands only where
NSX does not read its memory from the ledger ("nsx.none", the follow off; #982 decision (나), handover.nsx_reads_the_ledger):
there what it stops is a page in NSX's process memory -- with vCenter's own memory off a "나머지" asked of vcenter_query is
handed to NSX right after the question; with it on (159) the same happens once a question answered by a hand-over has come
in between (QA of #1052). Where NSX reads its groups (the default since the admin's decision 3 on #1083) the record is not
read: NSX starts from the ledger's row, which never held the dropped page, and says itself that there is nothing to go on
with (the last tests).
"""
import json
import os
import tempfile
import unittest
from unittest import mock

import test_gateway as TG
from brcm_mcp import backends, handover, ledger

NOTHING = "이어서 보여줄 내용이 없습니다"
# NSX's own "nothing to continue" (nsx_mcp, its paging answer's suggested_reply), the answer where the record is not read.
NSX_NOTHING = "이전 답이 완결됐거나 세션이 바뀌었습니다"
LEDGER_ENV = ("BRCM_LEDGER", "BRCM_LEDGER_PATH", "BRCM_LEDGER_FOLLOW", "BRCM_LEDGER_FOLLOW_GROUPS", "BRCM_LEDGER_FOLLOW_HOURS")
# The settings a deployment can have: the follow switched off, the ledger on and its follow column written (`on`), the
# column compared with the product's memory (`shadow`), the groups doc and rest read from it (`read`), and nothing set
# (`default`: every group read, kept in the process -- what a deployment runs with since W-779 step 5).
MODES = ("off", "on", "shadow", "read", "default")

# (questions, a text the last answer holds). Each is a case of the device's own tests, with the product's memory on.
CASES = {
    "the page nsx_query had was replaced by vCenter's table, the rest is asked of vCenter":
        ([("nsx_query", "vSphere 7 지원 종료일"), ("vcenter_query", "나머지 보여줘")], NOTHING),
    "the page nsx_query had was replaced by vCenter's table, the rest is asked of nsx_query":
        ([("nsx_query", "vSphere 7 지원 종료일"), ("nsx_query", "나머지 보여줘")], NOTHING),
    "vCenter's page stood and NSX's was dropped, the rest is asked of vCenter":
        ([("vcenter_query", "Segment 포트 연결 안 됨"), ("vcenter_query", "나머지 보여줘")], "KB 324542"),
    "vCenter's page stood and NSX's was dropped, the rest is asked of nsx_query":
        ([("vcenter_query", "Segment 포트 연결 안 됨"), ("nsx_query", "나머지 보여줘")], "KB 324542"),
    "the same page from both products goes on":
        ([("vcenter_query", "Tier-0 BGP neighbor down 해결 방법"), ("vcenter_query", "나머지 보여줘")], "p.3098"),
    "a page the user did see is continued":
        ([("nsx_query", "NSX Edge 배포 방법"), ("nsx_query", "나머지 보여줘")], "p.2773"),
    "NSX chosen and vCenter asked, the rest asked of vCenter":
        ([("nsx_query", "Edge 노드 CPU 높음 원인"), ("vcenter_query", "나머지 보여줘")], "KB 312645"),
    "NSX chosen and vCenter asked, the rest asked of nsx_query":
        ([("nsx_query", "Edge 노드 CPU 높음 원인"), ("nsx_query", "나머지 보여줘")], "KB 312645"),
    "vCenter chosen and weak, the rest asked of nsx_query":
        ([("vcenter_query", "vCLS VM 이 없어졌어 왜 그래?"), ("nsx_query", "나머지 보여줘")], "KB 376425"),
    "a question between lets the rest go on":
        ([("nsx_query", "vSphere 7 지원 종료일"), ("vcenter_query", "VM 목록 보여줘"), ("vcenter_query", "나머지 보여줘")],
         "16~30번째"),
}


class TestWhatTheUserIsAnsweredAfterADroppedAnswer(unittest.TestCase):
    # The lab of the lifecycle tests, borrowed and not named in the module, so that the loader does not take its tests too.
    setUpClass = classmethod(lambda cls: TG.TestTheLifecycleTableIsADocumentAnswer.setUpClass.__func__(cls))
    ask_in_turn = TG.TestTheLifecycleTableIsADocumentAnswer.ask_in_turn

    def run_case(self, questions, device, mode, memory="global"):
        import vcenter_mcp.config as vcc
        original = vcc.Config

        def with_memory(**kw):
            kw["turn_memory"] = memory
            return original(**kw)

        # Off has to be said: unset is "read" since W-779 step 5. "nsx.none": the default with NSX's groups not read --
        # the default before the admin's decision 3 on #1083.
        env = {"BRCM_STARTER_CHIPS": "off", "BRCM_LEDGER_FOLLOW": "off"}
        if mode in ("default", "nsx.none"):
            env.pop("BRCM_LEDGER_FOLLOW")
            if mode == "nsx.none":
                env["BRCM_LEDGER_FOLLOW_GROUPS"] = "nsx.none"
        elif mode != "off":
            env.update({"BRCM_LEDGER": "on", "BRCM_LEDGER_PATH": os.path.join(tempfile.mkdtemp(), "ledger.db"),
                        "BRCM_LEDGER_FOLLOW": mode})
            if mode == "read":
                env["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc,rest"
        patches = [mock.patch.object(vcc, "Config", with_memory)]
        if not device:
            patches.append(mock.patch.object(handover, "dropped_rest", lambda *a, **k: False))
        # What the environment outside holds of the ledger's settings is not the case's: cleared, then the case's set.
        patches.append(mock.patch.dict(os.environ))
        for p in patches:
            p.start()
        try:
            for key in LEDGER_ENV:
                os.environ.pop(key, None)
            os.environ.update(env)
            ledger.reset()
            handover.shadow_reset()
            texts, _ = self.ask_in_turn(questions)
            return texts[-1]
        finally:
            for p in reversed(patches):
                p.stop()
            ledger.reset()

    def test_the_answers_are_the_same_with_the_device_and_without_it_and_in_every_setting_of_the_ledger(self):
        for name, (questions, wanted) in CASES.items():
            answers = {}
            for device in (True, False):
                for mode in MODES:
                    with self.subTest(name, device=device, ledger=mode):
                        text = self.run_case(questions, device, mode)
                        self.assertIn(wanted, text, text[:300])
                        answers[(device, mode)] = json.loads(text) if text.lstrip().startswith("{") else text
            with self.subTest(name, same="in all"):
                self.assertEqual(len({json.dumps(a, sort_keys=True, ensure_ascii=False) for a in answers.values()}), 1)

    def test_without_vcenters_memory_the_device_is_what_stops_nsxs_dropped_page(self):
        # Why `Turn.dropped` is not taken away with the rest (W-779 step 5). NSX's page was dropped for vCenter's answer;
        # with vCenter's memory on, vCenter answers the "나머지" itself (the cases above). With it off (VC_TURN_MEMORY=off,
        # "none" here) vCenter has nothing and names nsx_query, and NSX goes on with the page it was asked for -- one the
        # user never saw (review R771r3-2). The ledger's follow does not change it: NSX's memory is not in the ledger.
        for name, unseen in (("the page nsx_query had was replaced by vCenter's table, the rest is asked of vCenter", "p.3190"),
                             ("vCenter's page stood and NSX's was dropped, the rest is asked of vCenter", "p.8786")):
            questions = CASES[name][0]
            for mode in ("off", "nsx.none", "default"):
                with self.subTest(name, ledger=mode):
                    held = self.run_case(questions, True, mode, memory="none")
                    self.assertNotIn(unseen, held)
                    without = self.run_case(questions, False, mode, memory="none")
                    if mode == "default":
                        # NSX's groups read (the default since the admin's decision 3 on #1083): NSX starts from the
                        # ledger's slot, which never held the page, and the record is not read (#982 decision (나)) --
                        # NSX's own "nothing", the same with the device switched off.
                        self.assertIn(NSX_NOTHING, held)
                        self.assertNotIn(handover.DROPPED_REST["reply"], held)
                        self.assertEqual(held, without)
                    else:
                        self.assertIn(handover.DROPPED_REST["reply"], held)
                        self.assertIn(unseen + " ", without)                       # without the device

    def test_with_a_question_handed_on_in_between_the_device_stops_it_with_vcenters_memory_on_too(self):
        # QA of #1052, P2. "With vCenter's memory on the device changes no answer" holds for the two-question cases above
        # only. A question answered by a hand-over in between (nsx_query's "지난 60일 …" is vCenter's to answer) leaves the
        # record as it is and vCenter with an answer that has no rest: asked "나머지" it names nsx_query, and NSX goes on with
        # the page dropped on the first question. So the device stops a page the user never saw as 159 runs too
        # (VC_TURN_MEMORY=global), in every setting of the follow -- taking it away needs NSX's memory read from the
        # ledger first, and these cells are what that has to keep.
        handed_on = ("nsx_query", "지난 60일 esx10 vmnic dropped 있어?")
        for first, unseen in ((("vcenter_query", "Segment 포트 연결 안 됨"), "p.8786"), (("nsx_query", "vSphere 7 지원 종료일"), "p.3190")):
            self.assertIn("vCenter 실시간 통계에 없음", self.run_case([first, handed_on], True, "default"))     # vCenter's answer
            questions = [first, handed_on, ("vcenter_query", "나머지 보여줘")]
            for memory in ("global", "none"):
                for mode in ("off", "nsx.none", "default"):
                    with self.subTest(first=first[1], memory=memory, ledger=mode):
                        held = self.run_case(questions, True, mode, memory=memory)
                        self.assertNotIn(unseen, held)
                        without = self.run_case(questions, False, mode, memory=memory)
                        if mode == "default":                                 # NSX's groups read: the page is in no slot
                            self.assertIn(NSX_NOTHING, held)
                            self.assertNotIn(handover.DROPPED_REST["reply"], held)
                            self.assertEqual(held, without)
                        else:
                            self.assertIn(handover.DROPPED_REST["reply"], held)
                            self.assertIn(unseen + " ", without)                   # without the device

    def test_without_the_box_the_cover_stays_in_the_default_too(self):
        # #1105 QA r1 P2-1, its repros: the shipped setting, a guarded import that failed (no box reaches NSX, or none at
        # all). NSX answers from its own memory, so the page it was asked for and dropped is there -- the cover says so.
        handed_on = ("nsx_query", "지난 60일 esx10 vmnic dropped 있어?")
        cells = [([("vcenter_query", "Segment 포트 연결 안 됨"), handed_on, ("vcenter_query", "나머지 보여줘")], "global", "p.8786"),
                 ([("vcenter_query", "Segment 포트 연결 안 됨"), ("vcenter_query", "나머지 보여줘")], "none", "p.8786"),
                 ([("nsx_query", "vSphere 7 지원 종료일"), handed_on, ("vcenter_query", "나머지 보여줘")], "global", "p.3190"),
                 ([("nsx_query", "vSphere 7 지원 종료일"), ("vcenter_query", "나머지 보여줘")], "none", "p.3190")]
        for broken, patch in (("NSX's variable", lambda: mock.patch.object(backends, "nsx_turn_context", lambda: (None, "", {}))),
                              ("vCenter's variable", lambda: mock.patch.object(backends, "turn_context", lambda: (None, None)))):
            for questions, memory, unseen in cells:
                with self.subTest(broken=broken, first=questions[0][1], memory=memory), patch():
                    held = self.run_case(questions, True, "default", memory=memory)
                    self.assertNotIn(unseen, held)
                    self.assertIn(handover.DROPPED_REST["reply"], held)

    def test_a_dropped_miss_of_vcenters_is_recorded_too_and_what_that_stops(self):
        # #982 proposed taking this record away first, and #1078 did: nsx_query finds nothing, vCenter finds nothing either
        # and its miss is dropped, so -- the reasoning went -- vCenter has nothing to go on with and the record only puts
        # the gateway's sentence where vCenter would say the same in its own words. That holds when nothing came before.
        # With the follow read, vCenter's memory is the ledger's, and the dropped miss is in no row: the follow still
        # holds the list the user was shown before the question, and the "나머지" NSX hands on to vCenter went on with it --
        # "전체 188대 중 16~30번째" right after an answer that said "찾지 못했습니다" (QA of #1078, round 2, P1; against the
        # decision of 12-11 that the rest right after a not-found answer is not continued). The record stops it, in
        # every setting, so it stays until NSX's memory is read from the ledger and the device goes as a whole.
        gateways = "직전 답은 이어서 볼 쪽이 없는 답이었습니다"                              # handover.DROPPED_REST
        self.assertIn(gateways, handover.DROPPED_REST["reply"])
        listed = ("vcenter_query", "VM 목록 보여줘")
        for question in ("VM 이 응답하지 않을 때 방법", "GPU Operator 버전 올리기", "VM이응답하지않을때방법"):
            for rest in ("나머지 보여줘", "더 보여줘"):
                flow = [listed, ("nsx_query", question), ("nsx_query", rest)]
                for mode in ("off", "default"):
                    for memory in ("global", "none"):
                        with self.subTest(question, rest=rest, ledger=mode, memory=memory):
                            answer = self.run_case(flow, True, mode, memory=memory)
                            self.assertIn(gateways, answer)
                            self.assertNotIn("번째를 표시", answer)
                # What the record stands in front of where NSX's groups are not read: the list from two questions back.
                # Where they are (the default since the admin's decision 3 on #1083) NSX's "nothing" is the answer and
                # vCenter is not asked (the guard of #1091) -- the list is not continued without the record either.
                with self.subTest(question, rest=rest, without="the record"):
                    self.assertIn("전체 188대 중 16~30번째", self.run_case(flow, False, "nsx.none", memory="global"))
                    without = self.run_case(flow, False, "default", memory="global")
                    self.assertIn(NOTHING, without)
                    self.assertNotIn("번째를 표시", without)
        # With no list before it the record changes the wording alone: vCenter says there is nothing in its own words.
        for question in ("VM 이 응답하지 않을 때 방법", "GPU Operator 버전 올리기"):
            flow = [("nsx_query", question), ("nsx_query", "나머지 보여줘")]
            for mode in ("off", "default"):
                for memory in ("global", "none"):
                    with self.subTest(question, ledger=mode, memory=memory, before="nothing"):
                        self.assertIn("문서에서 해당 내용을 찾지 못했습니다", self.run_case(flow[:1], True, mode, memory=memory))
                        self.assertIn(gateways, self.run_case(flow, True, mode, memory=memory))
                        without = self.run_case(flow, False, mode, memory=memory)
                        self.assertIn(NOTHING, without)
                        self.assertNotIn(gateways, without)
                        self.assertNotIn("번째를 표시", without)

    def test_the_host_list_asked_of_nsx_query_is_vcenters_and_its_rest_goes_on(self):
        # #953 C-06. The table the test below had dropped is the answer: asked of nsx_query it is the one vcenter_query
        # gives, and its "나머지" is its second page, from either tool and in every setting.
        listed = "ESXi 호스트 목록이랑 연결 상태 보여줘"
        self.assertEqual(self.run_case([("nsx_query", listed)], True, "default"),
                         self.run_case([("vcenter_query", listed)], True, "default"))
        hosts = self.vc_demo.HOSTS
        hosts.extend([dict(hosts[0], moid=f"host-{4 + i}", name=f"esx{12 + i:02d}.rainbow.lab") for i in range(18)])
        try:
            for mode in ("off", "default"):
                for tool in ("nsx_query", "vcenter_query"):
                    with self.subTest(ledger=mode, rest=tool):
                        self.assertIn("전체 22대 중 16~22번째", self.run_case([("nsx_query", listed), (tool, "나머지 보여줘")], True, mode))
        finally:
            del hosts[4:]

    def test_a_dropped_table_of_vcenters_is_still_recorded(self):
        # QA of #1078, P2. What vCenter answers under NSX's miss is not always a document: "지원 종료된 ESXi 호스트 있어?" asked
        # of nsx_query gets vCenter's host table, which is no document and so cannot replace the miss -- it is dropped,
        # and vCenter remembers it (the plain host list was one of these until #953 C-06, the test above). With more hosts than a page holds, the follow off and vCenter's memory on,
        # the "나머지" handed to vCenter came back as "전체 22대 중 16~22번째": the second page of a table the user never
        # saw, under an answer that said "찾지 못했습니다". The record stops it, so this one stays -- in every setting.
        gateways = handover.DROPPED_REST["reply"]
        hosts = self.vc_demo.HOSTS
        more = [dict(hosts[0], moid=f"host-{4 + i}", name=f"esx{12 + i:02d}.rainbow.lab") for i in range(18)]
        hosts.extend(more)                                                    # the demo has four: twenty-two is two pages
        try:
            for question in ("지원 종료된 ESXi 호스트 있어?", "ESXi 호스트 중에 지원종료된 거 있어?"):
                flow = [("nsx_query", question), ("nsx_query", "나머지 보여줘")]
                for mode in ("off", "default"):
                    for memory in ("global", "none"):
                        with self.subTest(question, ledger=mode, memory=memory):
                            rest = self.run_case(flow, True, mode, memory=memory)
                            self.assertIn(gateways, rest)
                            self.assertNotIn("번째를 표시", rest)
                # What the record stands in front of, where the ledger is not read: the page nobody was shown.
                with self.subTest(question, without="the record"):
                    self.assertIn("전체 22대 중 1", self.run_case(flow, False, "off", memory="global"))
                    self.assertIn("번째를 표시", self.run_case(flow, False, "off", memory="global"))
        finally:
            del hosts[4:]
        self.assertEqual(len(self.vc_demo.HOSTS), 4)

    def test_every_wording_of_the_rest_is_the_bare_one_where_vcenter_holds_the_dropped_list(self):
        # #953 C-07. nsx_query answers with a document page and vCenter's table, asked for beside it, is dropped. "나머지 보여줘"
        # goes to NSX, who answered; "나머지만 보여줘" the gateway did not take for a continuation, vCenter did, and with the
        # follow off its memory is the process's: "전체 18대 중 16~18번째" of a list nobody was shown. Every setting now goes
        # on with the page the user saw.
        seen = ("nsx_query", "스냅샷 통합 실패한 VM 있어?")
        for rest in ("나머지 보여줘", "나머지만 보여줘", "나머지를 보여줘", "나머지 목록 보여줘", "나머지 VM만 보여줘", "다음 페이지"):
            for mode in ("off", "nsx.none", "default"):
                with self.subTest(rest, ledger=mode):
                    answer = self.run_case([seen, ("vcenter_query", rest)], True, mode)
                    self.assertIn("p.5325", answer)
                    self.assertIn("(이어서)", answer)
                    self.assertNotIn("번째를 표시", answer)

    # The bare "나머지 보여줘" in the words the gateway takes for it (handover._REST_SAID), and sentences it leaves as they are.
    SAME = ("나머지만 보여줘", "나머지만", "나머지를 보여줘", "나머지 것만 보여주세요", "그 나머지 보여줘", "나머지 좀 보여줘",
            "나머지 마저 보여줘", "나머지 보여줄래?", "나머지만 보여주실래요?", "나머지 보여줄 수 있어?", "나머지 알려줄래요?", "나머지만 부탁해요",
            "나머지 보여줘요", "나머지 보여줘봐", "Q4 나머지만 보여줘", "나머지만  보여 줘 .")
    LEFT = ("VM 나머지만 보여줘", "나머지 VM만 보여줘", "나머지 목록 보여줘", "다음 페이지", "KB 440685 나머지만 보여줘", "p.529 나머지만 보여줘",
            "440685 말고 나머지만 보여줘", "나머지만 삭제해줘", "나머지는 필요 없어", "나머지는 괜찮아?", "나머지 부분 보여줘", "나머지 15개만 보여줘",
            "나머지만 정렬해줘", "그 나머지 VM 보여줘", "그거 보여줘", "보여줘", "")

    def test_the_rest_with_a_particle_or_an_asking_end_is_the_bare_one(self):
        def asked(q):
            return handover.bare_continuation(handover.strip_question_label(q), "nsx", None)
        for q in self.SAME:
            with self.subTest(q):
                self.assertEqual(asked(q), "나머지 보여줘")
        for q in self.LEFT:
            with self.subTest(q, left="as it is"):
                self.assertEqual(asked(q), "")

    def test_the_rest_with_a_particle_goes_on_with_the_answer_seen_last(self):
        # QA of #1156: "VM 목록 -> an NSX document -> 나머지만 보여줘" of vcenter_query went on with the VM list of two answers
        # back as shipped (every group read), and "나머지 보여줘" there with the document. One answer for every wording, on
        # whichever tool, in every setting.
        listed, page = ("vcenter_query", "VM 목록 보여줘"), ("nsx_query", "NSX Edge 배포 방법")
        for mode in ("off", "nsx.none", "default"):
            want = self.run_case([listed, page, ("vcenter_query", "나머지 보여줘")], True, mode)
            self.assertIn("p.2773", want)
            for tool, rest in (("vcenter_query", "나머지만 보여줘"), ("vcenter_query", "그 나머지 좀 보여줄래?"), ("nsx_query", "나머지만 보여줘")):
                with self.subTest(rest, tool=tool, ledger=mode):
                    self.assertEqual(self.run_case([listed, page, (tool, rest)], True, mode), want)
        # The other way round: the list seen last, asked of the tool of the document before it.
        for mode in ("off", "default"):
            with self.subTest(ledger=mode, last="the list"):
                self.assertIn("VM 이어서: 전체 188대 중 16~30번째", self.run_case([page, listed, ("nsx_query", "나머지만 보여줘")], True, mode))
        # A noun with it names its list: still the VM list, not the document.
        with self.subTest(named="VM"):
            self.assertIn("188대 중 16~30번째", self.run_case([listed, page, ("vcenter_query", "VM 나머지만 보여줘")], True, "default"))

    def test_a_list_the_user_saw_goes_on_in_every_wording(self):
        # The neighbours of the case above, the follow off: vCenter's own list shown last is vCenter's to go on with, with
        # a dropped answer before it or without one; a document named by its number is that document.
        dropped, listed = ("nsx_query", "스냅샷 통합 실패한 VM 있어?"), ("vcenter_query", "VM 목록 보여줘")
        for before in ([], [dropped]):
            with self.subTest(before=len(before)):
                answer = self.run_case(before + [listed, ("vcenter_query", "나머지만 보여줘")], True, "off")
                self.assertIn("전체 188대 중 16~30번째", answer)
        numbered = self.run_case([dropped, ("vcenter_query", "KB 440685 나머지만 보여줘")], True, "off")
        self.assertNotIn("p.5325", numbered)

    def test_when_the_rest_of_an_unseen_list_is_asked_as_the_bare_one(self):
        def held(source="vcenter_query", request="나머지만 보여줘", args=None, last="nsx", dropped="vcenter", reads=False):
            turn = handover.Turn()
            turn.last_product, turn.dropped = last, dropped
            with mock.patch.object(handover, "_vcenter_reads_ledger", lambda _turn: reads):
                return handover.rest_of_an_unseen_list(source, request, args or {}, turn)
        self.assertTrue(held())
        self.assertFalse(held(source="nsx_query"))                 # NSX is the one who answered
        self.assertFalse(held(dropped=None))
        self.assertFalse(held(dropped="nsx"))
        self.assertFalse(held(last="vcenter"))
        self.assertFalse(held(last=None))
        self.assertFalse(held(args={"name": "web-01"}))
        self.assertFalse(held(reads=True))                         # the ledger never held the dropped list
        self.assertFalse(held(request="KB 440685 나머지만 보여줘"))
        self.assertFalse(held(request="VM 목록 보여줘"))

    def test_what_the_turn_holds_after_each_side_was_dropped(self):
        # QA of #1078, P3-2: both places _other_documents writes the record, read off the turn itself -- the tool asked
        # kept its answer and the other product's was dropped, or the other product's was better and the asked tool's
        # was dropped. (tool, question) -> (who answered, Turn.dropped).
        turns = []

        class Seen(handover.Turn):
            __slots__ = ()

            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                turns.append(self)

        cases = (
            # the asked tool's answer stood
            (("nsx_query", "VM 이 응답하지 않을 때 방법"), "문서에서 해당 내용을 찾지 못했습니다", "vcenter"),   # vCenter's miss dropped
            (("nsx_query", "지원 종료된 ESXi 호스트 있어?"), "문서에서 해당 내용을 찾지 못했습니다", "vcenter"),  # vCenter's table dropped
            (("vcenter_query", "Segment 포트 연결 안 됨"), "KB 324542", "nsx"),                               # NSX's page dropped
            # the other product's answer was the better one
            (("vcenter_query", "NSX Manager NTP 서버 변경 방법"), "p.", "vcenter"),                           # vCenter's miss dropped
            (("vcenter_query", "No space left on device 오류 해결"), "", "vcenter"),                          # vCenter's weak page dropped
            (("nsx_query", "vSphere 7 지원 종료일"), "", "nsx"),                                              # NSX's page dropped
        )
        for first, shown, dropped in cases:
            with self.subTest(first):
                del turns[:]
                with mock.patch.object(handover, "Turn", Seen):
                    answer = self.run_case([first], True, "default")
                self.assertIn(shown, answer)
                self.assertEqual([turn.dropped for turn in turns], [dropped])

    def test_an_environment_that_reads_the_ledger_does_not_change_the_case(self):
        # The case with the ledger off is off whatever the outside holds (QA of #1014, P3-2).
        questions, wanted = CASES["a page the user did see is continued"]
        seen, ask = [], self.ask_in_turn
        self.ask_in_turn = lambda qs: (seen.append((os.environ.get("BRCM_LEDGER"), os.environ.get("BRCM_LEDGER_FOLLOW"))), ask(qs))[1]
        with mock.patch.dict(os.environ, {"BRCM_LEDGER": "on", "BRCM_LEDGER_FOLLOW": "read", "BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest"}):
            self.assertIn(wanted, self.run_case(questions, True, "off"))
            self.assertEqual(seen, [(None, "off")])                              # the case ran with the follow off
            self.assertEqual(os.environ["BRCM_LEDGER_FOLLOW"], "read")           # and what was outside is back


class TestNsxsRecordIsReadOnlyWhereNsxDoesNotReadTheLedger(unittest.TestCase):
    # #982 decision (나), the last step: the record of NSX's dropped answer stops a "나머지" only where NSX's memory at the
    # call is the process's. The cells above are the answers; these are the switch.
    def settings(self, **env):
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in LEDGER_ENV:
            os.environ.pop(key, None)
        os.environ.update(env)

    def test_where_nsx_reads_its_memory_from_the_ledger(self):
        turn = handover.Turn()
        for name, env, reads in (("unset: every group, NSX's too", {}, True),
                                 ("all", {"BRCM_LEDGER_FOLLOW_GROUPS": "all"}, True),
                                 ("vCenter's list named, NSX's left to its default", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest"}, True),
                                 ("NSX's switched off", {"BRCM_LEDGER_FOLLOW_GROUPS": "nsx.none"}, False),
                                 ("one of NSX's two", {"BRCM_LEDGER_FOLLOW_GROUPS": "none,nsx.doc"}, False),
                                 ("the other of NSX's two", {"BRCM_LEDGER_FOLLOW_GROUPS": "none,nsx.rest"}, False),
                                 ("NSX's two named", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,nsx.doc,nsx.rest"}, True),
                                 ("the follow off", {"BRCM_LEDGER_FOLLOW": "off"}, False),
                                 ("the shadow", {"BRCM_LEDGER_FOLLOW": "shadow"}, False)):
            with self.subTest(name):
                self.settings(**env)
                self.assertIs(handover.nsx_reads_the_ledger(turn), reads)
        self.settings()
        self.assertFalse(handover.nsx_reads_the_ledger(None))
        turn.unread = {}                    # made while the file rested: not read yet, the products' own memory
        self.assertFalse(handover.nsx_reads_the_ledger(turn))

    def test_nsx_given_no_box_is_not_reading_the_ledger(self):
        # #1105 QA r1 P2-1: a guarded import that failed sets no box on NSX (or on either product): NSX then answers from its
        # own memory whatever the setting says, so the record is read.
        turn = handover.Turn()
        self.settings()
        self.assertTrue(handover.nsx_reads_the_ledger(turn))
        for name, patch in (("NSX's variable", mock.patch.object(backends, "nsx_turn_context", lambda: (None, "", {}))),
                            ("vCenter's variable", mock.patch.object(backends, "turn_context", lambda: (None, None)))):
            with self.subTest(name), patch:
                self.assertFalse(handover.nsx_reads_the_ledger(turn))

    def test_only_nsxs_half_and_only_the_rest(self):
        rest = "나머지 보여줘"
        self.assertFalse(handover.dropped_rest(rest, "nsx_query", "nsx", True))
        self.assertTrue(handover.dropped_rest(rest, "nsx_query", "nsx", False))
        self.assertTrue(handover.dropped_rest(rest, "nsx_query", "nsx"))
        self.assertTrue(handover.dropped_rest(rest, "vcenter_query", "vcenter", True))   # vCenter's half: every setting
        self.assertFalse(handover.dropped_rest("VM 목록 보여줘", "nsx_query", "nsx", False))
        self.assertFalse(handover.dropped_rest(rest, "vcenter_query", "nsx", False))


if __name__ == "__main__":
    unittest.main()
