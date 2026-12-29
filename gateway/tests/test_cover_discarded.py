"""W-779 step 5, `discarded_page`, `seen_doc` and `vc_called` taken away: what the user is answered with after the second
log-document chip's search found a page and the gateway did not show it.

The chip "VCF Operations 로그 파티션 정리 문서 찾아줘" makes the gateway ask vCenter's documents (OTHER_LOG_DOCS); the page it
finds is not Operations' own, so the user is told nothing was found (logdiskother.not_found) -- and vCenter keeps that page as
the document to continue and the answer to follow up. What keeps "나머지 보여줘" and "해결 방법 알려줘" from reaching it
(review R772-2, R772-3, R772r2-1·2) is the ledger's follow, read unless it is switched off, and one record of the gateway's:
that its last answer was that "찾지 못했습니다" (`Turn.not_found`, logdiskother.NotFound -- gone with the next answer that is
not the gateway's own).

Both products' real code, VC_TURN_MEMORY=global as 159 runs it, each case in the two ways it can be set: the follow read
(nothing set: the six groups, kept in the process) and switched off (BRCM_LEDGER_FOLLOW=off). The table says where the two
differ:

  * read, "나머지" continues what the user saw or says there is nothing -- in the product's words, except right after the
    chip's "찾지 못했습니다": there the record answers "nothing to continue", of whichever tool the sentence is asked and
    said again (admin decisions of 12-10 and 12-11, G-61 (나); what the user read before the chip decides the chip offered);
  * switched off, vCenter holds the page the search found. The record stops the sentence right after the chip -- the
    document's rest asked by its number too, where the user read another section of it. Past the record, after another
    product's answer or a failed one of vCenter's, a rest that reaches vCenter is the one of the page that was not shown
    (P2-1 and N7 below, OFF_SHOWS_THE_PAGE_NOT_SHOWN): what the device taken away stopped and "off" does not, and why
    "off" is not what 159 or the template runs.
"""
import json
import os
import tempfile
import unittest
from unittest import mock

import test_gateway as TG
from brcm_mcp import handover, ledger, logdiskother

LEDGER_ENV = ("BRCM_LEDGER", "BRCM_LEDGER_PATH", "BRCM_LEDGER_FOLLOW", "BRCM_LEDGER_FOLLOW_GROUPS", "BRCM_LEDGER_FOLLOW_HOURS")
# How a case is run (run_case): nothing set -- the follow read, all six groups, kept in the process (READ); the same with
# the ledger's file on, as 159 runs (FILE); two groups read (NARROW); the follow switched off (OFF), and the ledger's file on
# with the follow only written or compared (`on`, `shadow`), which answer as OFF.
READ, FILE, NARROW, OFF = "read", "read, the file on", "read, doc and rest", "off"

CHIP = "VCF Operations 로그 파티션 정리 문서 찾아줘"
HELD = "직전 답은 VCF Operations 의 로그 파티션 정리 문서를 찾지 못했다는 답이었고"
NO_REMEDY = "이어 볼 해결 방법이 없습니다"
PRODUCT_NOTHING = "이전 답이 완결됐거나 세션이 바뀌었습니다"
# The rest of KB 440685's second part, the section the chip's search finds: a page the user was never shown where they did
# not read it before the chip -- the text is the same, what it is to the user is not.
KB_RESOLUTION_REST = "KB 440685 · Resolution (이어서)"
# Said again, or after another product's answer: "직전 답" is not the chip's any more.
HELD_AGAIN = "이어서 보여줄 내용이 없습니다 — 앞서 VCF Operations 의 로그 파티션 정리 문서를 찾을 때"
READ_CAUSE = ("vcenter_query", "KB 440685 Cause 보여줘")                     # another section than the search finds
READ_SAME = ("vcenter_query", "VCF Operations log disk full 해결 방법")       # the very section the search finds (Resolution)
SEEN_REST = "p.529 · VCF Operations (이어서)"

BOTH = (False, True)

# name: (questions, {the follow read or not: a text the last answer holds})
CASES = {
    # G-61 (나), admin decision of 12-10: the rest right after "찾지 못했습니다" is not continued, whichever page the product or
    # the ledger holds -- read or not.
    "R2 the rest right after the chip": (
        [("nsx_query", CHIP), ("vcenter_query", "나머지 보여줘")],
        {False: HELD, True: HELD}),
    "R3 the remedy right after the chip": (
        [("nsx_query", CHIP), ("vcenter_query", "해결 방법 알려줘")],
        {False: NO_REMEDY, True: NO_REMEDY}),
    "R1 the user saw another page first, then the chip, then the rest": (
        [("vcenter_query", "VCF Operations 로그 파티션 꽉 찼어"), ("nsx_query", CHIP), ("vcenter_query", "나머지 보여줘")],
        {False: HELD, True: HELD}),
    "R4 another answer of vCenter's between ends it": (
        [("nsx_query", CHIP), ("vcenter_query", "VM 목록 보여줘"), ("vcenter_query", "나머지 보여줘")],
        {cell: "16~30번째" for cell in BOTH}),
    "R5 a page the user did see: its rest right after the chip is not offered (G-61 (나))": (
        [("vcenter_query", "VCF Operations log disk full 해결 방법"), ("nsx_query", CHIP), ("vcenter_query", "나머지 보여줘")],
        {False: HELD, True: HELD}),
    # The page the chip's search found is the one the user read two turns before (159, run 48560129881): still not continued
    # right after the chip, and offered by its number; asked by it, or after another answer, it is theirs as before.
    "G61-1 the page the user read is the page the chip's search found, then the rest": (
        [("vcenter_query", "KB 440685 Cause 보여줘"), ("nsx_query", CHIP), ("vcenter_query", "나머지 보여줘")],
        {False: HELD, True: HELD}),
    "G61-2 the same, the rest asked by the page's number": (
        [("vcenter_query", "KB 440685 Cause 보여줘"), ("nsx_query", CHIP), ("vcenter_query", "KB 440685 나머지 보여줘")],
        # Read, the ledger goes on with what they read. Switched off vCenter holds the section the search found, not the
        # one the user read: its second part is not handed out for the document's number either (QA of #1026, P1;
        # NotFound.chosen_in).
        {False: HELD, True: "KB 440685 · Cause (이어서)"}),
    "G61-3 the same, another answer between": (
        [("vcenter_query", "KB 440685 Cause 보여줘"), ("nsx_query", CHIP), ("vcenter_query", "VM 목록 보여줘"),
         ("vcenter_query", "나머지 보여줘")],
        {cell: "16~30번째" for cell in BOTH}),
    # A list before the chip is not continued either (159, run 48579517313: "VM 목록 보여줘" ... chip, "나머지 보여줘" came
    # back as rows 16~30): the last answer the user saw is the chip's, and it has nothing to continue.
    "G61-5 a list before the chip, then the rest": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("vcenter_query", "나머지 보여줘")],
        {False: HELD, True: HELD}),
    # #1044 QA P2-1: the number set aside ("440685 말고") does not name the page -- vCenter reads the sentence as a bare
    # "나머지" since #1044, and the door opened on the number went on with the list from before the chip (rows 16~30).
    "G61-5b a list before the chip, then the rest with the page's number set aside": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("vcenter_query", "440685 말고 나머지 보여줘")],
        {False: HELD, True: HELD}),
    "G61-5c the same, set aside with 제외": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("vcenter_query", "440685번 제외하고 나머지 보여줘")],
        {False: HELD, True: HELD}),
    # ... and asked of another tool, where only the gateway's own reading of a bare "나머지" holds it (the sentence without
    # the number set aside, logdiskother.without_set_aside): it went on with the list read, with the page not shown off.
    "G61-5d the same, asked of NSX": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "440685 말고 나머지 보여줘")],
        {False: HELD, True: HELD}),
    "G61-5e the same, with KB said": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "KB 440685 말고 나머지 보여줘")],
        {False: HELD, True: HELD}),
    # #1044 QA r2 P2-1: the set-aside word going on with a particle or ending -- the leftover "는 나머지" was not a bare
    # "나머지", and NSX went on with the list from before the chip (rows 16~30) in read, the page not shown in off.
    "G61-5f the same, set aside with 말고는": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "440685 말고는 나머지 보여줘")],
        {False: HELD, True: HELD}),
    "G61-5g the same, set aside with 제외하곤": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "440685 제외하곤 나머지 보여줘")],
        {False: HELD, True: HELD}),
    "G61-5h the same, set aside with 말고요": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "440685 말고요 나머지 보여줘")],
        {False: HELD, True: HELD}),
    "G61-5i the same, set aside with 제외시키고": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "440685 제외시키고 나머지 보여줘")],
        {False: HELD, True: HELD}),
    "G61-5j the same, KB-number set aside": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "KB-440685 말고 나머지 보여줘")],
        {False: HELD, True: HELD}),
    # #1044 review: a rest in other words than the gateway's bare one, asked of nsx_query. NSX is asked first, has nothing of
    # its own to go on with and names vcenter_query (post_route) -- the one road to vCenter the door did not see: the list
    # from before the chip (rows 16~30) in read, the page not shown in off. No number has to be set aside for it.
    "G61-5k a rest in other words, handed on by NSX": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "나머지만 보여줘")],
        {False: HELD, True: HELD}),
    "G61-5l the same, pointing back": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "그 나머지 보여줘")],
        {False: HELD, True: HELD}),
    "G61-5m the same, of a kind": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "VM 나머지 보여줘")],
        {False: HELD, True: HELD}),
    "G61-5n the same, a number set aside in it": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "440685 말고 나머지만 보여줘")],
        {False: HELD, True: HELD}),
    # #1044 QA P3-3: the number of the document read before the chip, set aside -- not the way back to it (names_before).
    "G61-5p the document read before the chip, its number set aside": (
        [("vcenter_query", "VCF Operations 로그 파티션 꽉 찼어"), ("nsx_query", CHIP), ("vcenter_query", "529 말고 나머지 보여줘")],
        {False: HELD, True: HELD}),
    "G61-5q the same, asked of nsx_query": (
        [("vcenter_query", "VCF Operations 로그 파티션 꽉 찼어"), ("nsx_query", CHIP), ("nsx_query", "p.529 말고 나머지 보여줘")],
        {False: HELD, True: HELD}),
    # QA of #1050, P3-1: what the hold on NSX's road lets through, as the door does -- a document named by its number, the one
    # the search found and the one read before the chip. (Switched off, the first is the page not shown: the user chose it by
    # its number, R772r2-2.) A call with a name is the third, test_a_call_with_a_name_is_the_products_on_either_road.
    "G61-5r handed on by NSX, the document the search found named": (
        [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "KB 440685 나머지만 보여줘")],
        {False: KB_RESOLUTION_REST, True: 'KB 440685 · Issue/Introduction"'}),
    "G61-5s handed on by NSX, the page read before the chip named": (
        [("vcenter_query", "VCF Operations 로그 파티션 꽉 찼어"), ("nsx_query", CHIP), ("nsx_query", "p.529 나머지만 보여줘")],
        {False: 'VCF 9.1 문서 p.529 · VCF Operations"', True: SEEN_REST}),
    # Not handed on, so not this road: NSX reads these words as its own rest and pages its list from before the chip, as it
    # did -- while the bare "나머지 보여줘" there is held (P2-2 below, admin decision of 12-11). Pinned, not chosen: holding
    # it needs NSX's own rule for a rest, as vCenter's is used above (backends.vcenter_reads_rest). "나머지만 보여줘" was one of
    # them until the gateway took it for the bare one (handover._REST_SAID): held now, as the bare one is.
    "G61-5o NSX's own list before the chip, a rest in other words": (
        [("nsx_query", "세그먼트 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "나머지 부분 보여줘")],
        {cell: "16~19번째" for cell in BOTH}),
    "G61-5t the same, the bare rest with a particle": (
        [("nsx_query", "세그먼트 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "나머지만 보여줘")],
        {False: HELD, True: HELD}),
    # G-61 ②, no chip in it: the rest asked by the page's number after a list is that page (opened again -- where its reading
    # stopped went with the list), not the list's next rows. The product's own rule (tools._rest_of_what_is_open).
    "G61-6 the page read, a list, then the page's rest by its number": (
        [("vcenter_query", "KB 440685 Cause 보여줘"), ("vcenter_query", "VM 목록 보여줘"), ("vcenter_query", "KB 440685 나머지 보여줘")],
        {cell: "KB 440685 · Issue/Introduction" for cell in BOTH}),
    "G61-7 the same with the chip between the page and the list": (
        [("vcenter_query", "KB 440685 Cause 보여줘"), ("nsx_query", CHIP), ("vcenter_query", "VM 목록 보여줘"),
         ("vcenter_query", "KB 440685 나머지 보여줘")],
        {cell: "KB 440685 · Issue/Introduction" for cell in BOTH}),
    "G61-4 the remedy after the chip, the page read before it": (
        [("vcenter_query", "KB 440685 Cause 보여줘"), ("nsx_query", CHIP), ("vcenter_query", "해결 방법 알려줘")],
        {False: NO_REMEDY, True: NO_REMEDY}),
}
# Neighbours of "나머지 보여줘" and of "해결 방법 알려줘" (QA of #1015, P3-2): the same sentence in other words must land in
# the same place as its twin, and the chip's own suggested next question ("KB 440685 보여줘") must be continued (P3-1).
REST_AFTER_CHIP = {False: HELD, True: HELD}
# The sentences vCenter reads as a rest by its own judgement (a noun before it, a question number) are not the gateway's
# bare "나머지": asked of vCenter they are held by its own rule (backends.vcenter_reads_rest), before the call. The bare
# sentence is held of whichever tool it is asked (admin decision of 12-11).
REST_QUALIFIED_AFTER_CHIP = {False: HELD, True: HELD}
REMEDY_AFTER_CHIP = {False: NO_REMEDY, True: NO_REMEDY}
for _tool, _words, _wanted in (("vcenter_query", "VM 나머지 보여줘", REST_QUALIFIED_AFTER_CHIP), ("vcenter_query", "더 보여줘", REST_AFTER_CHIP),
                               ("vcenter_query", "이어서 보여줘", REST_AFTER_CHIP),
                               ("vcenter_query", "1번 나머지 보여줘", REST_QUALIFIED_AFTER_CHIP),
                               ("nsx_query", "나머지 보여줘", REST_AFTER_CHIP)):
    CASES["N the rest asked as %s: %s" % (_tool, _words)] = ([("nsx_query", CHIP), (_tool, _words)], _wanted)
for _words in ("어떻게 해결해?", "조치 방법은?"):
    CASES["N the remedy asked as: %s" % _words] = ([("nsx_query", CHIP), ("vcenter_query", _words)], REMEDY_AFTER_CHIP)
# R772r2-1: vCenter asked anything since the chip -- here a not_found -- and its follow-up memory is that question's; the
# record went with that answer, and the sentence is asked what problem it is about.
CASES["N6 a not_found answer of vCenter's closes the remedy door"] = (
    [("nsx_query", CHIP), ("vcenter_query", "ks-nothere-vm99 상태 알려줘"), ("vcenter_query", "해결 방법 알려줘")],
    {cell: "어떤 문제의 해결 방법인지 한 문장으로 알려 주세요" for cell in BOTH})
CASES["N1 the page the chip's answer suggests, then its rest"] = (
    [("nsx_query", CHIP), ("vcenter_query", "KB 440685 보여줘"), ("vcenter_query", "나머지 보여줘")],
    {cell: "KB 440685 · Cause (이어서)" for cell in BOTH})

# QA of #1026 and the admin decisions of 12-11. Said again after the answer that held it (K14): held again, "앞서".
for _name, _before in (("a page never shown", []), ("another section read", [READ_CAUSE]), ("the very section read", [READ_SAME])):
    CASES["K14 the rest said again, %s" % _name] = (
        _before + [("nsx_query", CHIP), ("vcenter_query", "나머지 보여줘"), ("vcenter_query", "나머지 보여줘")],
        {False: HELD_AGAIN, True: HELD_AGAIN})
# ... and with something of the user's before the chip, which is what the second "나머지" went on with while the door stood
# for the first one only (rows 16~30 of the list, the page read before).
CASES["K14 the rest said again, a list before the chip"] = (
    [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("vcenter_query", "나머지 보여줘"), ("vcenter_query", "나머지 보여줘")],
    {False: HELD_AGAIN, True: HELD_AGAIN})
CASES["K14 the rest said again, another page read before the chip"] = (
    [("vcenter_query", "VCF Operations 로그 파티션 꽉 찼어"), ("nsx_query", CHIP), ("vcenter_query", "나머지 보여줘"),
     ("vcenter_query", "나머지 보여줘")],
    {False: HELD_AGAIN, True: HELD_AGAIN})
# The chip of the answer that held the rest, pressed: the section the user read, opened; the rest of the very section read.
CASES["P1 the chip offered where another section was read"] = (
    [READ_CAUSE, ("nsx_query", CHIP), ("vcenter_query", "나머지 보여줘"), ("vcenter_query", "KB 440685 Cause 보여줘")],
    {cell: 'KB 440685 · Cause"' for cell in BOTH})
CASES["P1 the chip offered where the very section was read"] = (
    [READ_SAME, ("nsx_query", CHIP), ("vcenter_query", "나머지 보여줘"), ("vcenter_query", "KB 440685 나머지 보여줘")],
    {False: KB_RESOLUTION_REST, True: KB_RESOLUTION_REST})
# A list shown after the document: the chip pressed then is of a page never shown, and opens the document -- not the list.
CASES["P1 a list after the document, the chip, the rest"] = (
    [READ_CAUSE, ("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("vcenter_query", "나머지 보여줘")],
    {False: HELD, True: HELD})
CASES["P1 the same, then the chip offered"] = (
    [READ_CAUSE, ("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP), ("vcenter_query", "나머지 보여줘"),
     ("vcenter_query", "KB 440685 보여줘")],
    {cell: 'KB 440685 · Issue/Introduction"' for cell in BOTH})
# Another product's list before the chip, its rest asked of that product's tool (admin decision of 12-11, P2-2).
CASES["P2-2 NSX's list, the chip, the rest asked of nsx_query"] = (
    [("nsx_query", "세그먼트 목록 보여줘"), ("nsx_query", CHIP), ("nsx_query", "나머지 보여줘")],
    {False: HELD, True: HELD})
# The neighbours of the bare sentence where the document was read before the chip: held too (accepted, admin decision of 12-11).
for _tool, _words in (("vcenter_query", "VM 나머지 보여줘"), ("vcenter_query", "1번 나머지 보여줘"), ("nsx_query", "나머지 보여줘"),
                      ("vcenter_query", "이 문서 나머지 보여줘")):
    CASES["N another section read, the rest asked as %s: %s" % (_tool, _words)] = (
        [READ_CAUSE, ("nsx_query", CHIP), (_tool, _words)],
        {False: HELD, True: HELD})
    CASES["N the very section read, the rest asked as %s: %s" % (_tool, _words)] = (
        [READ_SAME, ("nsx_query", CHIP), (_tool, _words)],
        {False: HELD, True: HELD})
# After another product's answer the record is gone. Read, the sentence is NSX's by then (its list's next rows). Switched
# off it is vCenter's, and vCenter holds the section the search found: its own to the user who read that very section, a
# page not shown to the other two -- which the device held (SetAside.live; P2-1) and "off" does not.
# Neither is the answer wanted (QA of #1033, P3): the user said "VM" and the segment list has no VM in it -- rows 16~19 of
# NSX's list go out because NSX answered last and vCenter, read from the ledger, holds no list. Pinned as it is; what a
# rest that names another product's noun should get is not decided here.
for _name, _before in (("a page never shown", []), ("another section read", [READ_CAUSE]), ("the very section read", [READ_SAME])):
    CASES["P2-1 after another product's answer, %s" % _name] = (
        _before + [("nsx_query", CHIP), ("nsx_query", "세그먼트 목록 보여줘"), ("vcenter_query", "VM 나머지 보여줘")],
        {False: KB_RESOLUTION_REST, True: "16~19번째"})
# The same past an answer of vCenter's that failed (a name it does not know): the record is gone, vCenter's page is not
# moved. Read, the rest is of what the user was last shown -- nothing, or the section they read before the chip.
for _name, _before, _read in (("a page never shown", [], PRODUCT_NOTHING), ("another section read", [READ_CAUSE], "KB 440685 · Cause (이어서)")):
    CASES["N7 after a failed answer of vCenter's, %s" % _name] = (
        _before + [("nsx_query", CHIP), ("vcenter_query", "ks-nothere-vm99 상태 알려줘"), ("vcenter_query", "나머지 보여줘")],
        {False: KB_RESOLUTION_REST, True: _read})
# The cells where switching the follow off hands out a page that was not shown (docs/GATEWAY-RULES.md, W-779 step 5).
OFF_SHOWS_THE_PAGE_NOT_SHOWN = ("P2-1 after another product's answer, a page never shown",
                                "P2-1 after another product's answer, another section read",
                                "N7 after a failed answer of vCenter's, a page never shown",
                                "N7 after a failed answer of vCenter's, another section read")


class TestWhatTheUserIsAnsweredAfterAPageThatWasNotShown(unittest.TestCase):
    # The lab of the lifecycle tests, borrowed and not named in the module, so that the loader does not take its tests too.
    setUpClass = classmethod(lambda cls: TG.TestTheLifecycleTableIsADocumentAnswer.setUpClass.__func__(cls))
    ask_in_turn = TG.TestTheLifecycleTableIsADocumentAnswer.ask_in_turn

    def run_case(self, questions, mode, record=True):
        import vcenter_mcp.config as vcc
        original = vcc.Config

        def with_memory(**kw):
            kw["turn_memory"] = "global"
            return original(**kw)

        env = {"BRCM_STARTER_CHIPS": "off"}
        if mode == NARROW:
            env["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc,rest"
        elif mode == OFF:
            env["BRCM_LEDGER_FOLLOW"] = "off"                               # has to be said: unset is "read"
        elif mode != READ:
            env.update({"BRCM_LEDGER": "on", "BRCM_LEDGER_PATH": os.path.join(tempfile.mkdtemp(), "ledger.db")})
            if mode != FILE:
                env["BRCM_LEDGER_FOLLOW"] = mode
        patches = [mock.patch.object(vcc, "Config", with_memory)]
        if not record:
            patches.append(mock.patch.object(logdiskother, "NotFound", lambda *a, **k: None))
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

    def test_each_case_with_the_follow_read_and_switched_off(self):
        for name, (questions, wanted) in CASES.items():
            for read, text_wanted in wanted.items():
                with self.subTest(name, read=read):
                    text = self.run_case(questions, READ if read else OFF)
                    self.assertIn(text_wanted, text, text[:300])

    def test_the_ledger_s_file_changes_no_answer(self):
        # The follow is read from what the process keeps of the turn; the ledger's file (BRCM_LEDGER=on, as 159 runs) is
        # what survives a restart, and no answer is different for it -- the whole text, not the part the table names. So
        # the default without a file answers as 159 does. Two of the six groups read answer the table's cells too.
        for name, (questions, wanted) in CASES.items():
            with self.subTest(name):
                self.assertEqual(self.run_case(questions, FILE), self.run_case(questions, READ))
                self.assertIn(wanted[True], self.run_case(questions, NARROW))

    def test_the_follow_written_or_compared_answers_as_switched_off(self):
        # 159 can run with the ledger on and the follow column written or compared, nothing read: the answers are the ones
        # of the follow off (QA of #1014, P3-2).
        for name, (questions, _wanted) in CASES.items():
            off = self.run_case(questions, OFF)
            for mode in ("on", "shadow"):
                with self.subTest(name, ledger=mode):
                    self.assertEqual(self.run_case(questions, mode), off)

    def test_an_environment_that_reads_the_ledger_does_not_change_the_case(self):
        questions, wanted = CASES["G61-2 the same, the rest asked by the page's number"]
        seen, ask = [], self.ask_in_turn
        self.ask_in_turn = lambda qs: (seen.append((os.environ.get("BRCM_LEDGER"), os.environ.get("BRCM_LEDGER_FOLLOW"))), ask(qs))[1]
        with mock.patch.dict(os.environ, {"BRCM_LEDGER": "on", "BRCM_LEDGER_FOLLOW": "read", "BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest"}):
            self.assertIn(wanted[False], self.run_case(questions, OFF))
            self.assertEqual(seen, [(None, "off")])                               # the case ran with the follow off
            self.assertEqual(os.environ["BRCM_LEDGER_FOLLOW"], "read")

    def test_where_switching_the_follow_off_hands_out_the_page_not_shown(self):
        # CLAUDE.md ③ for the device taken away: these are the answers `discarded_page` stopped whatever the ledger's
        # setting, and that only the follow read stops now. Switched off, each ends with the second part of the section
        # the search found -- which the user was shown no part of -- and read, with something of their own.
        for name in OFF_SHOWS_THE_PAGE_NOT_SHOWN:
            questions, wanted = CASES[name]
            with self.subTest(name):
                self.assertIn(KB_RESOLUTION_REST, self.run_case(questions, OFF))
                for mode in (READ, FILE, NARROW):
                    self.assertNotIn("KB 440685 · Resolution", self.run_case(questions, mode))

    def test_the_remedy_after_the_chip_is_never_the_page_not_shown(self):
        # R772-3: "해결 방법" after the chip followed up the page the gateway did not show ("앞서 본 KB 440685 외" -- seen
        # before, of a page never seen). The record answers it before vCenter is asked, whatever is read: a question the
        # user was shown before the chip is not what it follows either (QA of #1021, P2-1).
        before = ([], [("vcenter_query", "VCF Operations 로그 파티션 꽉 찼어")], [("vcenter_query", "vCenter 로그 디스크 정리 방법")])
        for first in before:
            for remedy in ("해결 방법 알려줘", "조치 방법은?"):
                questions = first + [("nsx_query", CHIP), ("vcenter_query", remedy)]
                for mode in (READ, NARROW, OFF):
                    with self.subTest("%s | %s" % (first[0][1] if first else "", remedy), mode=mode):
                        text = self.run_case(questions, mode)
                        self.assertIn(NO_REMEDY, text)
                        for page in ("440685", "326216", "앞서 본"):
                            self.assertNotIn(page, text)

    def test_what_the_one_record_is_kept_for(self):
        # Admin decision of 12-11 (b-1): of the device only "the last answer was the chip's 찾지 못했습니다" stays. Without it
        # (NotFound never made) the follow read still shows nothing of the page -- but in the product's words, with no chip
        # under it, and the remedy is the page itself where the group "question" is not read or the follow is off.
        rest, remedy = CASES["R2 the rest right after the chip"][0], CASES["R3 the remedy right after the chip"][0]
        self.assertIn(PRODUCT_NOTHING, self.run_case(rest, READ, record=False))
        self.assertNotIn("KB 440685 보여줘", self.run_case(rest, READ, record=False))
        self.assertIn(KB_RESOLUTION_REST, self.run_case(rest, OFF, record=False))
        self.assertIn("어떤 문제의 해결 방법인지 한 문장으로 알려 주세요", self.run_case(remedy, READ, record=False))
        for mode in (NARROW, OFF):
            with self.subTest(mode=mode):
                self.assertIn("440685", self.run_case(remedy, mode, record=False))

    def test_more_detail_right_after_the_chip_has_nothing_to_say_more_of(self):
        # QA of #1015, P3-3 and of #1033, P3: "더 자세히 알려줘" right after the chip is neither a rest nor a remedy, and the
        # record did not cover it. Switched off it answered with KB 440685's body, a page the user was never shown; read,
        # with whatever a sentence with no subject finds ("대상 하나 단위로 조회합니다", "클러스터 2개를 표시합니다",
        # no_match). The bare sentence is the gateway's now, of whichever tool and in either setting.
        # ... in the forms the first list left out as well (QA of #1050, P3-2): an ending, a word pointing at the answer,
        # "more" with a verb that explains, English.
        for said in ("더 자세히 알려줘", "자세히 설명해줘", "상세히 알려줘", "전체 절차 알려줘", "more detail please",
                     "더 자세히요", "자세히 설명 부탁드립니다", "그거 자세히 알려줘", "좀 더 설명해줘", "tell me more"):
            for tool in ("vcenter_query", "nsx_query"):
                for mode in (READ, OFF):
                    with self.subTest(said, asked=tool, mode=mode):
                        text = self.run_case([("nsx_query", CHIP), (tool, said)], mode)
                        self.assertIn("더 자세히 볼 내용이 없습니다 — " + HELD, text)
                        self.assertIn("KB 440685 보여줘", text)                 # the page itself, if they want it
                        self.assertNotIn('"summary"', text)
        # Asked again it is still held, said "앞서 …"; and the rest after it too (the gateway's own answers keep the record).
        again = [("nsx_query", CHIP), ("vcenter_query", "더 자세히 알려줘")]
        self.assertIn("더 자세히 볼 내용이 없습니다 — 앞서", self.run_case(again + [("vcenter_query", "더 자세히 알려줘")], READ))
        self.assertIn(HELD_AGAIN, self.run_case(again + [("vcenter_query", "나머지 보여줘")], READ))
        # A sentence with a subject of its own goes where it went: read, vCenter answers it as on main.
        for said, wanted in (("VM 상세 정보 알려줘", "중 15대를 표시합니다"), ("클러스터 상세 보여줘", "클러스터 2개")):
            with self.subTest(said):
                text = self.run_case([("nsx_query", CHIP), ("vcenter_query", said)], READ)
                self.assertIn(wanted, text)
                self.assertNotIn("더 자세히 볼 내용이 없습니다", text)

    def test_with_the_follow_off_a_sentence_with_detail_in_it_is_the_page_not_shown(self):
        # The price of BRCM_LEDGER_FOLLOW=off, as in test_where_switching_the_follow_off_hands_out_the_page_not_shown:
        # vCenter reads any sentence with "상세" or "자세히" in it as more of the document it answered last, and that is the
        # page the chip's search found. Pinned so that it is seen, not wanted (#982) -- only the bare sentence is the
        # gateway's. The same for a rest with another thing's number in it ("VM 440685 나머지", QA of #1035 P3-2): read,
        # vCenter has nothing to continue; off, it goes on with the page.
        for said in ("VM 상세 정보 알려줘", "클러스터 상세 보여줘"):
            with self.subTest(said):
                self.assertIn("KB 440685 · Resolution", self.run_case([("nsx_query", CHIP), ("vcenter_query", said)], OFF))
        rest = [("nsx_query", CHIP), ("vcenter_query", "VM 440685 나머지 보여줘")]
        self.assertIn(KB_RESOLUTION_REST, self.run_case(rest, OFF))
        text = self.run_case(rest, READ)
        self.assertIn(PRODUCT_NOTHING, text)
        self.assertNotIn("KB 440685", text)

    def test_the_way_back_to_a_document_read_to_its_end_opens_it_again(self):
        # QA of #1032, P3: the chip back to the document read before the chip was "<문서> 나머지 보여줘" also when that
        # document had been read to its end -- pressed, "문서의 끝입니다". vCenter's last page says so (`more: "no"`); the
        # chip then opens the document again.
        read, rest = ("vcenter_query", "KB 322793 Cause 보여줘"), ("vcenter_query", "나머지 보여줘")
        pages = 0
        while "- 나머지 보여줘" in self.run_case([read] + [rest] * pages, READ):
            pages += 1
            self.assertLess(pages, 15, "KB 322793 does not end")
        self.assertGreater(pages, 1)                                             # a document of several pages
        for mode in (READ, OFF):
            with self.subTest("read to its end", mode=mode):
                asked = [read] + [rest] * pages + [("nsx_query", CHIP), rest]
                held = self.run_case(asked, mode)
                self.assertIn(HELD, held)
                self.assertIn("- KB 322793 보여줘\n- KB 440685 보여줘", held)
                self.assertNotIn("KB 322793 나머지 보여줘", held)
                opened = self.run_case(asked + [("vcenter_query", "KB 322793 보여줘")], mode)
                self.assertIn("KB 322793 · ", opened)
                self.assertNotIn("문서의 끝입니다", opened)
            with self.subTest("still being read", mode=mode):
                held = self.run_case([read, rest, ("nsx_query", CHIP), rest], mode)
                self.assertIn("- KB 322793 나머지 보여줘\n- KB 440685 보여줘", held)
        # ... which is what "나머지" of it was: the end, with the follow read (off, vCenter's place went with the chip).
        self.assertIn("문서의 끝입니다", self.run_case([read] + [rest] * pages + [("nsx_query", CHIP), rest,
                                                                          ("vcenter_query", "KB 322793 나머지 보여줘")], READ))

    def test_a_failed_answer_ends_the_question_a_remedy_follows_up(self):
        # QA of #1021, P1 (QA #72 N3 on the product): "해결 방법" after a failed answer is not about the question before it.
        # The failed answer is one the user got and the gateway does not count as vCenter's, so its row has no follow -- and
        # a missing follow is "as the row before", which held the earlier question. Three failures, the follow read and
        # not: always the question back, never the page of the earlier question.
        for middle in ("esx99 상태 보여줘", "ks-nothere-vm99 상태 알려줘", "esx77 정보 알려줘"):
            questions = [("vcenter_query", "vCenter 로그 디스크 정리 방법"), ("vcenter_query", middle),
                         ("vcenter_query", "해결 방법 알려줘")]
            for mode in (OFF, READ):
                with self.subTest(middle, mode=mode):
                    text = self.run_case(questions, mode)
                    self.assertIn("어떤 문제의 해결 방법인지 한 문장으로 알려 주세요", text)
                    self.assertNotIn("326216", text)

    def test_a_call_with_a_name_is_the_products_on_either_road(self):
        # QA of #1050, P3-1: a call that carries a name is about that object, and the gateway holds no rest of it -- at the door
        # (vcenter_query) and where NSX hands the sentence on (nsx_query). The products here do not read `name`, so what they
        # answer with is not the point; that the gateway does not answer for them is.
        asked = [("vcenter_query", "VM 목록 보여줘"), ("nsx_query", CHIP)]
        for tool in ("nsx_query", "vcenter_query"):
            for mode in (READ, OFF):
                with self.subTest(tool=tool, mode=mode):
                    self.assertIn(HELD, self.run_case(asked + [(tool, "나머지만 보여줘")], mode))
                    self.assertNotIn(HELD, self.run_case(asked + [(tool, "나머지만 보여줘", {"name": "ks-vm-01"})], mode))

    def test_the_chip_under_the_held_rest_is_what_the_user_read(self):
        # G-61 (나): the answer says nothing continues and offers the way on -- the rest where the user read the very section
        # the search found, the section they read where it found another (QA of #1026, P1: offered "나머지", that chip went on
        # with the section not shown), the document itself where they never saw it or a list came after it.
        for mode in (OFF, READ):
            for name, chip, others in (
                    ("R5 a page the user did see: its rest right after the chip is not offered (G-61 (나))", "KB 440685 나머지 보여줘", ()),
                    ("G61-1 the page the user read is the page the chip's search found, then the rest", "KB 440685 Cause 보여줘",
                     ("KB 440685 나머지", "KB 440685 보여줘")),
                    ("R2 the rest right after the chip", "KB 440685 보여줘", ("KB 440685 나머지", "Cause 보여줘")),
                    ("P1 a list after the document, the chip, the rest", "KB 440685 보여줘", ("KB 440685 나머지", "Cause 보여줘"))):
                with self.subTest(name, mode=mode):
                    text = self.run_case(CASES[name][0], mode)
                    self.assertIn(chip, text)
                    for other in others:
                        self.assertNotIn(other, text)

    def test_a_page_read_more_than_one_part_deep_before_the_chip(self):
        # Switched off, the chip's search opens the section again, so vCenter's place in it is back after its first part:
        # read two parts deep, "KB 440685 나머지 보여줘" hands out the second part once more. Read, the place is the ledger's
        # and the next part comes.
        rest, by_number = ("vcenter_query", "나머지 보여줘"), ("vcenter_query", "KB 440685 나머지 보여줘")
        two_deep = [READ_SAME, rest]
        after_chip = two_deep + [("nsx_query", CHIP), rest, by_number]

        def data(questions, mode):
            return json.loads(self.run_case(questions, mode))["data"]

        self.assertEqual(data(after_chip, OFF), data(two_deep, OFF))                          # the part already read
        for mode in (READ, FILE, NARROW):
            with self.subTest(mode=mode):
                self.assertNotEqual(data(after_chip, mode), data(two_deep, mode))
                self.assertEqual(data(after_chip, mode), data(two_deep + [rest], mode))        # the part after it
        # Three parts deep the user is in another section by then ("KB 440685 · Issue/Introduction (이어서)"), and the chip
        # under the held rest opens the section they were in. Asked by the document's number instead: read, the ledger
        # goes on where they were; switched off, vCenter's place is the search's (the second part of Resolution, read two
        # answers before), so it stays held.
        three_deep = [READ_SAME, rest, rest, ("nsx_query", CHIP), rest]
        flows = (
            ("the rest right after the chip", three_deep, {False: HELD, True: HELD}),
            ("then the rest by the number", three_deep + [by_number], {False: HELD_AGAIN, True: "KB 440685 · Cause (이어서)"}),
            ("then the chip offered", three_deep + [("vcenter_query", "KB 440685 Issue/Introduction 보여줘")],
             {cell: 'KB 440685 · Issue/Introduction"' for cell in BOTH}))
        for name, questions, wanted in flows:
            for read, text_wanted in wanted.items():
                with self.subTest(name, read=read):
                    self.assertIn(text_wanted, self.run_case(questions, READ if read else OFF))
        for mode in (OFF, READ):
            self.assertIn("KB 440685 Issue/Introduction 보여줘", self.run_case(three_deep, mode))

    def test_the_page_asked_by_its_number_alone_and_by_one_of_its_sections(self):
        # QA of #1026, P3. The number without "KB" is the document's too ("440685 나머지 보여줘" after a list went on with the
        # list). And a section said by its heading is that section: asked for the section the search found, the answer
        # that holds its rest offers that section from its top (it offered the one read before, Cause), and with the
        # follow read -- or with no chip at all -- vCenter opens it (it went on with Cause).
        chip_then = [READ_CAUSE, ("nsx_query", CHIP)]
        opened = {cell: 'KB 440685 · Resolution"' for cell in BOTH}
        flows = (
            ("the number alone after a list",
             [READ_CAUSE, ("vcenter_query", "VM 목록 보여줘"), ("vcenter_query", "440685 나머지 보여줘")],
             {cell: 'KB 440685 · Issue/Introduction"' for cell in BOTH}),
            ("the section the search found, by its heading",
             chip_then + [("vcenter_query", "KB 440685 Resolution 나머지 보여줘")], {False: HELD, True: 'KB 440685 · Resolution"'}),
            ("the section read, by its heading",
             chip_then + [("vcenter_query", "KB 440685 Cause 나머지 보여줘")], {False: 'KB 440685 · Cause"', True: "KB 440685 · Cause (이어서)"}),
            ("another section by its heading, no chip", [READ_CAUSE, ("vcenter_query", "KB 440685 Resolution 나머지 보여줘")], opened))
        for name, questions, wanted in flows:
            for read, text_wanted in wanted.items():
                with self.subTest(name, read=read):
                    self.assertIn(text_wanted, self.run_case(questions, READ if read else OFF))
        # Another document read before the chip (admin decision of 12-11): the rest stays held however often it is asked, so
        # the answer offers the way back to that document first, and the document the search found after it. Pressed, the
        # ledger goes on where the user was; switched off, vCenter's place went with the chip's search and the page is opened.
        read_before = [("vcenter_query", "VCF Operations 로그 파티션 꽉 찼어"), ("nsx_query", CHIP), ("vcenter_query", "나머지 보여줘")]
        back = ("vcenter_query", "VCF 9.1 문서 p.529 나머지 보여줘")
        for questions in (read_before, read_before + [("vcenter_query", "나머지 보여줘")]):
            for mode in (OFF, READ):
                with self.subTest("the way back is offered", asked=len(questions), mode=mode):
                    text = self.run_case(questions, mode)
                    self.assertIn("VCF 9.1 문서 p.529 나머지 보여줘", text)
                    self.assertIn("KB 440685 보여줘", text)
                    self.assertLess(text.index("VCF 9.1 문서 p.529 나머지 보여줘"), text.index("KB 440685 보여줘"))
        wanted = {OFF: 'VCF 9.1 문서 p.529 · VCF Operations"', READ: SEEN_REST, FILE: SEEN_REST}
        for questions in (read_before + [back], read_before[:2] + [back]):
            for mode, text_wanted in wanted.items():
                with self.subTest("the way back, pressed", asked=len(questions), mode=mode):
                    self.assertIn(text_wanted, self.run_case(questions, mode))
        held = self.run_case(flows[1][1], OFF)
        self.assertIn("KB 440685 Resolution 보여줘", held)
        self.assertNotIn("Cause 보여줘", held)


if __name__ == "__main__":
    unittest.main()
