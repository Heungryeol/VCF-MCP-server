"""The object the main-issues summary named first, asked about right after it (issuesfirst.py, #1146).

159, 2026-12-21: "현재 VCF 인프라 주요 이슈 정리해봐." answered for ks-sddc9-mgr with "가장 먼저 볼 것: esx10.rainbow.lab …";
"가장 먼저 확인이 필요한 객체 자세히 알려줘" right after it came back as "어느 인프라의 주요 이슈를 분석할까요? 아직 아무것도
분석하지 않았습니다 …". The lab here names esx11.rainbow.lab first; the three turns are the issue's.

What is not the follow-up is held to main's answer by comparing with BRCM_ISSUES_FIRST=off, which keeps no record and
so reads no sentence (TestWithNoRecordItIsMain pins what off answers to what main answered, sentence by sentence).
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first
from _clock import chips, still  # noqa: E402
import test_issues as TI                                             # noqa: E402
import test_incident as C                                            # noqa: E402
import test_name_ask_1025 as NA                                      # noqa: E402  (its lab and helpers, not its cases)

from brcm_mcp import handover, issues, issuesfirst                   # noqa: E402

reply, VMS, MODES = NA.reply, NA.VMS, NA.MODES
SDDC, FIRST = TI.SDDC, "esx11.rainbow.lab"
ASKED = ("ops_query", "현재 VCF 인프라 주요 이슈 정리해봐.")            # the issue's first turn
AS_TYPED = "가장 먼저 확인이 필요한 객체 자세히 알려줘"                  # its second turn, as the user typed it
AS_SENT = "주요 이슈 중 가장 먼저 확인이 필요한 객체 자세히 알려줘"      # with the summary's words in it, as a model sends it
TOOLS = ("ops_query", "vcenter_query", "logs_query")
LEAD = (f"직전 {SDDC} 주요 이슈 정리의 가장 먼저 볼 것은 {FIRST} 입니다 — 아래는 이 대상의 Operations 알림과 vCenter 트리거된 "
        "알람입니다(지금 다시 읽음, 읽지 못한 것은 그렇게 적음).")
CHIPS = [f"{FIRST} 왜 문제야?", "나머지 보여줘", f"{SDDC} 주요 이슈 정리해줘"]
ASK_AFTER = (f"어느 인프라의 주요 이슈를 분석할까요? 직전에는 {SDDC} 를 정리했습니다 — 다시 보거나 다른 인프라를 고르면 "
             "그 인프라의 알림·알람·로그를 읽습니다.")
OFF = {"BRCM_ISSUES_FIRST": "off"}

# docs/KOREAN-PHRASING-CHECKLIST.md, shape by shape: (shape number, sentence). TAKEN is the follow-up; NOT_TAKEN is main's.
TAKEN = (
    (0, AS_TYPED), (0, AS_SENT), (0, "가장 먼저 볼 것 자세히"), (0, "가장 먼저 볼 것 상세히 보여줘"),
    (2, "가장먼저볼것 자세히"), (2, "가장 먼저 볼것 자세히 알려줘"), (2, "가장 먼저   볼 것  상세히"), (2, "주요이슈 중 가장 먼저 볼 것 자세히"),
    (3, "가장 먼저 볼 것을 자세히 알려주세요"), (3, "가장 먼저 볼 것에 대해 자세히 설명해줘"), (3, "가장 먼저 볼 건 뭐야?"),
    (3, "가장 먼저 확인해야 할 대상을 좀 더 자세히 알려줄래요"), (3, "가장 먼저 봐야 하는 거 상세하게 보여줘"),
    (3, "먼저 볼 게 뭐야?"), (3, "가장 먼저 봐야 할 게 뭐야"), (3, "먼저 볼 걸 알려줘"), (3, "먼저 볼 건?"),
    (3, "제일 먼저 확인할 거 뭐야"), (3, "가장 먼저 볼 걸 자세히"),
    (5, "맨 먼저 살펴봐야 할 것 좀 자세히 말해줘"), (5, "앞서 정리에서 가장 먼저 볼 대상 뭐였지?"),
    (5, "제일 먼저 볼 것 자세히"), (5, "우선 확인할 객체 자세히 알려줘"), (5, "가장 먼저 점검이 필요한 항목 상세 내용 알려줘"),
    (5, "가장 먼저 살펴볼 대상 구체적으로 알려줘"),
    (9, "직전 요약에서 가장 먼저 볼 것 자세히"), (9, "방금 주요 이슈 정리 중 가장 먼저 볼 것 자세히 알려줘"), (9, "그럼 가장 먼저 볼 것 자세히"),
    (10, "가장 먼저 볼 object 자세히 알려줘"),
    (11, "가장 먼저 볼 Object 자세히"), (11, "가장 먼저 볼 것 자세히 알려줘？"),
)
NOT_TAKEN = (
    # 1 negation, prevention, setting aside
    (1, "가장 먼저 볼 것 자세히 말고 요약만"), (1, "가장 먼저 볼 것 빼고 자세히 알려줘"), (1, "가장 먼저 볼 것은 됐고 나머지 알려줘"),
    (1, "가장 먼저 볼 것 자세히 안 봐도 돼"), (1, "가장 먼저 볼 것 제외하고 알려줘"), (1, "가장 먼저 보지 않아도 되는 것 알려줘"),
    # 2 written together where a word boundary is lost, a hyphen
    (2, "가장먼저볼것자세히원인"), (2, "가장-먼저 볼 것 자세히"),
    # 3 an ending that is not the thing asked about: "-ㄹ게" is a promise (QA of #1193 F3)
    (3, "먼저 볼게"), (3, "우선 확인할게"), (3, "먼저 볼게."), (3, "먼저 확인할게요"), (3, "알겠어 먼저 볼게"),
    # the same letter by letter: "-ㄹ걸" a regret or a guess, "-ㄹ 거" a plan (QA r2 of #1193 N1)
    (3, "먼저 볼걸"), (3, "우선 확인할걸"), (3, "가장 먼저 볼걸."), (3, "먼저 볼걸 그랬네"), (3, "먼저 볼 건데"),
    (3, "먼저 볼 거"), (3, "먼저 볼 건"), (3, "먼저 볼 거야"),
    # 4 "정리해줘" asks for the summary, not for one object (QA of #1193 F4)
    (4, "가장 먼저 볼 것 정리해줘"), (4, "주요 이슈 중 우선 확인할 것 정리해줘"), (4, "요약에서 먼저 볼 것 정리해봐"),
    (4, "가장 먼저 볼 것 정리해주세요"), (4, "가장 먼저 볼 것 봐줘"),
    # 4 another head of the question
    (4, "가장 먼저 볼 것 원인 알려줘"), (4, "가장 먼저 볼 것 해결 방법 알려줘"), (4, "가장 먼저 볼 것 왜 그래?"),
    (4, "가장 먼저 볼 것 이력 보여줘"), (4, "가장 먼저 볼 것 확인 방법 알려줘"), (4, "가장 먼저 볼 것 몇 개야?"),
    # 5 the same meaning in words not listed
    (5, "가장 급한 것 자세히 알려줘"), (5, "제일 심각한 객체 자세히"), (5, "최우선 조치 대상 자세히 알려줘"), (5, "1순위 객체 자세히"),
    (5, "가장 먼저 볼 호스트 자세히"), (5, "가장 먼저 볼 문서 자세히"),
    # 6 one word, several meanings
    (6, "다음으로 볼 것 자세히"), (6, "가장 먼저 볼 것 다음 것 자세히"), (6, "가장 먼저 볼 것 상태 어때?"),
    # 7 time words
    (7, "어제 가장 먼저 볼 것 자세히"), (7, "지난 7일 가장 먼저 볼 것 자세히 알려줘"), (7, "오늘 새벽 가장 먼저 볼 것 자세히"),
    (7, "가장 먼저 볼 것 최근 24시간 자세히"),
    # 8 a name of something
    (8, "esx08 가장 먼저 볼 것 자세히"), (8, "가장 먼저 볼 것 esx10.rainbow.lab 자세히 알려줘"), (8, "10.0.0.5 가장 먼저 볼 것 자세히"),
    (8, "ks-vcs7 가장 먼저 볼 것 자세히"), (8, f"{SDDC} 주요 이슈 중 가장 먼저 볼 것 자세히"), (8, "Production 가장 먼저 볼 것 자세히"),
    # 9 a product or a scope in front
    (9, "NSX 가장 먼저 볼 것 자세히"), (9, "vCenter 가장 먼저 볼 것 자세히 알려줘"), (9, "VCF 인프라 주요 이슈 중 가장 먼저 볼 것 자세히"),
    (9, "레거시 환경 가장 먼저 볼 것 자세히"),
    # 10 English and mixed
    (10, "show the first thing to look at in detail"), (10, "가장 먼저 볼 것 details please"), (10, "top priority object 자세히"),
    # 12 two clauses, a tail
    (12, "가장 먼저 볼 것 자세히 그리고 HA 영향"), (12, "가장 먼저 볼 것 자세히 알려주고 호스트 목록도 보여줘"), (12, "가장 먼저 볼 것 KB"),
    (12, "가장 먼저 볼 것 차트로 그려줘"), (12, "가장 먼저 볼 것 자세히 vs 두 번째"),
    # 13 a fault report
    (13, "가장 먼저 볼 것이 안 나와요"), (13, "가장 먼저 볼 것 다운됐어"),
    # 14 a condition
    (14, "가장 먼저 볼 것이 호스트면 자세히 알려줘"), (14, "만약 가장 먼저 볼 것이 없으면 어떻게 해?"),
    # the routes that were there: the most urgent alarm's action (lead_chips), the rest, the summary itself
    (0, "가장 시급한 알람 조치 방안 알려줘"), (0, "가장 먼저 조치해야 하는 알람 조치 방안 자세히 알려줘"), (0, "나머지 보여줘"),
    (0, "더 자세히 알려줘"), (0, "주요 이슈 정리해줘"), (0, "가장 먼저 볼 것 나머지 보여줘"),
)


def answers(out):
    """What the model gets, less the log window's clock."""
    return still(reply(out)), chips(out), out.get("error"), (out.get("used") or {}).get("source")


class FirstCase(NA.NameAskCase):
    def setUp(self):
        super().setUp()
        saved = os.environ.pop("BRCM_ISSUES_FIRST", None)
        if saved is not None:
            self.addCleanup(os.environ.__setitem__, "BRCM_ISSUES_FIRST", saved)

    def is_detail(self, out, lead=LEAD):
        self.assertEqual(reply(out).split("\n")[0], lead)
        self.assertEqual(out["used"]["source"], issuesfirst.SOURCE)


class TestTheIssuesThreeTurns(FirstCase):
    def test_as_the_user_typed_it_and_as_a_model_sends_it(self):
        for second in (AS_TYPED, AS_SENT):
            for mode in MODES:
                with self.subTest(second=second, mode=mode):
                    one, two, three = self.turns(ASKED, ("ops_query", second), ("ops_query", FIRST), mode=mode)
                    self.assertIn(f"{SDDC} 인프라 주요 이슈", reply(one).split("\n")[0])
                    self.assertIn(f"가장 먼저 볼 것: {FIRST} -- ", reply(one))
                    self.assertNotIn("아직 아무것도 분석하지 않았습니다", reply(two))
                    self.assertNotEqual(two["used"]["source"], issues.ASK_SOURCE)
                    self.is_detail(two)
                    # Operations' own answer about the object, its head and its table as they came.
                    self.assertIn(f"- 대상(object) '{FIRST}' 알람 3건(진행 중 3건, 해소 0건)이 있습니다 -- CRITICAL 1", reply(two))
                    self.assertIn(f"| Host has lost connection to vCenter Server | CRITICAL | 1 | 1 | {FIRST} |", reply(two))
                    self.assertEqual(two["next"], CHIPS)
                    self.assertTrue(two["ok"])
                    # The name alone is what it was with nothing before it.
                    self.assertEqual(answers(three), answers(self.turns(("ops_query", FIRST), mode=mode)[-1]))

    def test_vcenters_alarms_on_the_object_where_vcenter_reads_its_memory_from_the_ledger(self):
        out = self.turns(ASKED, ("ops_query", AS_TYPED))[-1]
        self.assertIn("2. vCenter 알람(트리거됨)\n- Host connection and power state (red, ", reply(out))
        self.assertEqual(out["used"]["read"], {"ops_alerts": "ok", "vcenter_alarms": "ok"})
        self.assertEqual(out["used"]["object"], FIRST)
        self.assertEqual(out["used"]["infra"], SDDC)
        self.assertRegex(out["note"], r"^[\x00-\x7f]*읽지 못함[\x00-\x7f]*$")       # English, but for the words it quotes

    def test_where_it_does_not_vcenter_is_not_asked_and_its_part_says_so(self):
        # The one gate of the gateway's hidden vCenter questions (GATEWAY-RULES 1.22): with the follow off vCenter
        # answers from its own slot, and a question of ours would take the place of the list the user saw.
        lab = TI.Estate()
        self.turns(ASKED, lab=lab, mode="off")
        lab.forget()
        out = self.turns(("ops_query", AS_TYPED), lab=lab, mode="off")[-1]
        self.is_detail(out)
        self.assertIn("2. vCenter 알람(트리거됨)\n- 읽지 못함: vCenter 에 묻지 않음", reply(out))
        self.assertIn("(없다는 뜻이 아님)", reply(out))
        self.assertEqual(out["used"]["read"], {"ops_alerts": "ok", "vcenter_alarms": "skipped"})
        self.assertEqual([c[0] for c in lab.calls], ["ops_query"])

    def test_every_tool_gives_the_same_answer(self):
        for said in (AS_TYPED, AS_SENT, "가장 먼저 볼 것 자세히", "가장 먼저 볼 것 상세히 보여줘"):
            got = [self.turns(ASKED, (tool, said))[-1] for tool in TOOLS]
            with self.subTest(said=said):
                self.is_detail(got[0])
                self.assertEqual([answers(g) for g in got[1:]], [answers(got[0])] * 2)

    def test_one_infrastructure_registered_names_none(self):
        outs = self.turns(("ops_query", "주요 이슈 정리해줘"), ("vcenter_query", AS_TYPED), lab=TI.Estate(legacy=()))
        self.assertTrue(reply(outs[0]).startswith("VCF 인프라 주요 이슈 -- "))
        self.is_detail(outs[1], LEAD.replace(f"{SDDC} ", ""))
        self.assertEqual(outs[1]["next"], CHIPS[:2] + [issues.BACK_CHIP])
        self.assertNotIn("infra", outs[1]["used"])

    def test_a_product_that_fails_is_a_part_not_read(self):
        lab = TI.Estate()
        self.turns(ASKED, lab=lab)
        real = issuesfirst.ops_request
        with mock.patch.object(issuesfirst, "ops_request", lambda name: "이것은 Operations 가 모르는 문장 zzqx"):
            out = self.turns(("ops_query", AS_TYPED), lab=lab)[-1]
        self.assertEqual(real(FIRST), f"{FIRST} 알림 보여줘")
        self.is_detail(out)
        self.assertIn("1. Operations 알림\n- 읽지 못함: ", reply(out))
        self.assertNotIn("나머지 보여줘", out["next"])
        self.assertIn("- Host connection and power state (red, ", reply(out))

    def test_an_operations_answer_about_something_else_is_not_shown_under_the_name(self):
        got = issuesfirst.read_ops({"ok": True, "reply": "알림(Alerts) 진행 중(ACTIVE) 10건 -- CRITICAL 3\n| a |\n|---|\n| b |"}, FIRST)
        self.assertEqual(got, {"error": issuesfirst.NOT_FOUND})


class TestTheRecord(FirstCase):
    def test_what_is_kept_is_read_from_the_reply_the_user_got(self):
        lab = TI.Estate()
        with mock.patch.object(issuesfirst, "note", wraps=issuesfirst.note) as noted:
            out = self.turns(ASKED, lab=lab)[-1]
        seen = noted.call_args[0][0].issues_seen
        self.assertEqual((seen.infra, seen.first, seen.chip), (SDDC, FIRST, f"{SDDC} 주요 이슈 정리해줘"))
        self.assertNotIn("first", out["used"])               # nothing added to the summary: its bytes are main's
        # Terse, at the cap: the line is "가장 먼저 볼 것: <name> (4절)."
        terse = issuesfirst.read({"used": {"source": "gateway-issues"},
                                  "reply": f"{SDDC} 인프라 주요 이슈(Operations·Logs·vCenter)\n가장 먼저 볼 것: {FIRST} (4절).\n"})
        self.assertEqual((terse.infra, terse.first), (SDDC, FIRST))
        for other in ({"used": {"source": issues.ASK_SOURCE, "view": "question"}, "reply": "x"},
                      {"used": {"source": "gateway-issues-fine"}, "reply": "x"}, {"error": "no_match"}, None):
            self.assertIsNone(issuesfirst.read(other))

    def test_at_every_cap_the_summary_still_leaves_its_first_object(self):
        for chars in ("600", "1000", "1500", "2800"):
            with self.subTest(chars=chars), mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": chars}):
                one, two = self.turns(ASKED, ("logs_query", AS_TYPED))
                self.assertIn(f"가장 먼저 볼 것: {FIRST}", reply(one))
                self.assertTrue(reply(two).startswith(f"직전 {SDDC} 주요 이슈 정리의 가장 먼저 볼 것은 {FIRST} 입니다"), reply(two)[:200])
                if chars == "600":
                    # Past every shape the smallest goes out, as the summary's does (1,245 here): the line, each
                    # product's count and no chip.
                    self.assertLessEqual(issues.wire_len(two), 720)
                    self.assertNotIn("next", two)
                    self.assertIn("- 트리거된 알람 1개.", reply(two))
                    self.assertIn(f"- (표 1행 생략 — 전체는 '{FIRST} 알림 보여줘')", reply(two))
                else:
                    self.assertLessEqual(issues.wire_len(two), int(chars))
                    self.assertEqual(two["next"], CHIPS)

    def test_it_lives_as_long_as_a_question_back(self):
        lab = TI.Estate()
        self.turns(ASKED, lab=lab)
        with mock.patch.dict(os.environ, {"VC_TURN_MEMORY_TTL": "0"}):
            late = self.turns(("ops_query", AS_SENT), lab=lab)[-1]
        self.is_question(late)                                  # main: "아직 아무것도 분석하지 않았습니다"
        turn = handover.Turn()
        turn.issues_seen = issuesfirst.Seen(SDDC, "c", FIRST)
        turn.issues_seen.at -= 599
        issuesfirst.expire(turn)
        self.assertIsNotNone(turn.issues_seen)
        turn.issues_seen.at -= 2
        issuesfirst.expire(turn)
        self.assertIsNone(turn.issues_seen)

    def test_another_answer_ends_it(self):
        for between in (VMS, ("ops_query", "알림 보여줘"), ("vcenter_query", "esx08"), ("ops_query", "인프라 상태 괜찮아?")):
            with self.subTest(between=between):
                with mock.patch.dict(os.environ, OFF):
                    want = self.turns(ASKED, between, ("ops_query", AS_SENT))[-1]
                got = self.turns(ASKED, between, ("ops_query", AS_SENT))[-1]
                self.assertEqual(answers(got), answers(want))
                self.assertNotEqual(got["used"]["source"], issuesfirst.SOURCE)

    def test_the_gateways_early_answer_about_a_rest_ends_it_too(self):
        # QA of #1193 F5: "나머지는 됐어" is answered before the rest of the call, and is an answer the user got.
        outs = self.turns(ASKED, ("ops_query", "나머지는 됐어"), ("ops_query", AS_SENT))
        self.assertNotEqual((outs[1].get("used") or {}).get("source"), issuesfirst.SOURCE)
        self.is_question(outs[2])

    def test_its_own_answers_keep_it(self):
        again = ("ops_query", "주요 이슈 정리해줘")
        outs = self.turns(ASKED, ("ops_query", AS_TYPED), ("vcenter_query", AS_TYPED), again, again, ("logs_query", AS_TYPED))
        for out in (outs[1], outs[2], outs[5]):
            self.is_detail(out)
        for out in outs[3:5]:
            self.assertEqual(reply(out).split("\n")[0], ASK_AFTER)

    def test_a_newer_summary_takes_its_place(self):
        out = self.turns(ASKED, ("ops_query", "ks-vcs7 주요 이슈 정리해줘"), ("ops_query", AS_TYPED))[-1]
        self.assertIn("직전 ks-vcs7.rainbow.lab 주요 이슈 정리에는", reply(out))


class TestNoObjectNamed(FirstCase):
    def test_said_so_with_the_way_back_to_the_summary(self):
        legacy = ("ops_query", "ks-vcs7 주요 이슈 정리해줘")
        for tool in TOOLS:
            with self.subTest(tool=tool):
                lab = TI.Estate()
                one = self.turns(legacy, lab=lab)[-1]
                self.assertEqual(one["used"]["scope"], "vcenter-only")
                lab.forget()
                out = self.turns((tool, AS_TYPED), lab=lab)[-1]
                self.assertTrue(reply(out).startswith(
                    "직전 ks-vcs7.rainbow.lab 주요 이슈 정리에는 가장 먼저 볼 것으로 꼽힌 대상이 없었습니다 — "), reply(out))
                self.assertEqual(out["next"], ["ks-vcs7.rainbow.lab 주요 이슈 정리해줘"])
                self.assertEqual((out["used"]["source"], out["used"]["view"]), (issuesfirst.SOURCE, "none"))
                self.assertEqual((lab.calls, lab.vc7.calls, lab.vc8.calls), ([], [], []))      # nothing read, nothing made up
                # The chip gives that summary again.
                back = self.turns((tool, out["next"][0]), lab=lab)[-1]
                self.assertEqual(still(reply(back)), still(reply(one)))


def estate(name, kind, more=()):
    """The admin's three infrastructures and a workload domain, where Operations has a CRITICAL alert of `name` and the logs its hung task: what the summary then
    names first. `more`: further alerts of it."""
    def logs():
        return C.TL.FakeClient(lines=[C.TL.line(name, "kernel: INFO: task java:123 blocked for more than 120 seconds.", 20 - k) for k in range(3)], alerts=list(C.TL.ALERTS))

    class Ops(C.OpsFake):
        def __init__(self, **kw):
            at = C.OPS_T._ms(15, 9)
            super().__init__(alerts=[("vCenter hung task detected", "CRITICAL", "x1", "ACTIVE", at), *((a, "CRITICAL", "x1", "ACTIVE", at) for a in more),
                                     *(a for a in C.OPS_ALERTS if a[2] != "h11")], **kw)
    with mock.patch.object(C, "OPS_OBJECTS", dict(C.OPS_OBJECTS, x1=(name, kind))), mock.patch.object(TI, "logs_client", logs), mock.patch.object(C, "OpsFake", Ops):
        return TI.Estate(workload=True)


class TestAVcenterNamedFirst(FirstCase):
    """#1224: the alarms of the hosts and VMs under a registered vCenter stood there as the vCenter's own, and Operations, whose alert had put it first, as
    a failed read."""
    KIND = "VMwareAdapter Instance"
    OF = {TI.VCS7: "vc7-", TI.WLD_VC: "wld-", "ks-vcs9-mgmt.rainbow.lab": ""}

    def test_whose_alarm_each_is_and_operations_own(self):
        for name, prefix in self.OF.items():
            box = estate(name, self.KIND)
            one, two = box.ask(*ASKED), box.ask("ops_query", AS_TYPED)
            with self.subTest(vcenter=name):
                self.assertIn(f"가장 먼저 볼 것: {name} -- ", reply(one))
                self.assertIn("이 vCenter 아래 객체들의 트리거된 알람입니다", reply(two).split("\n")[0])
                self.assertIn("- 이 vCenter 아래 객체들의 알람 2개입니다.", reply(two))
                self.assertIn(f"- Host connection and power state -- {prefix}esx11.rainbow.lab (red", reply(two))
                self.assertIn(f"- Virtual machine Consolidation Needed status -- {prefix}bvx-testvm00 (yellow", reply(two))
                self.assertIn(f"- 대상(object) '{name}' 알람 ", reply(two))
                self.assertIn("vCenter hung task detected", reply(two))
                self.assertNotIn(issuesfirst.UNREAD, reply(two))
                self.assertEqual(two["used"]["read"], {"ops_alerts": "ok", "vcenter_alarms": "ok"})

    def test_the_users_own_sentence_is_refused_as_before(self):
        box = estate(TI.VCS7, self.KIND)
        self.assertEqual(box.ask("ops_query", f"{TI.VCS7} 알림 보여줘").get("error"), "legacy_vcenter_only")
        box.ask(*ASKED)
        box.ask("ops_query", AS_TYPED)
        self.assertEqual(box.ask("ops_query", f"{TI.VCS7} 알림 보여줘").get("error"), "legacy_vcenter_only")

    def test_only_that_question_goes_through(self):
        # fleet._legacy_door, the last door into Operations and Logs: the one read of issuesfirst.answer and nothing beside it.
        from brcm_mcp import fleet
        router = next(m for m in estate(TI.VCS7, self.KIND).parent.middleware if hasattr(m, "_legacy_door"))

        async def refused(tool, request, args):
            token = fleet.OF_OBJECT.set(TI.VCS7)
            try:
                return await router._legacy_door(None, None, tool, request, args) is not None
            finally:
                fleet.OF_OBJECT.reset(token)
        mine = f"{TI.VCS7} 알림 보여줘"
        self.assertFalse(asyncio.run(refused("ops_query", mine, {})))
        for tool, request, args in (("logs_query", mine, {}), ("ops_query", mine, {"name": TI.VCS7}), ("ops_query", f"{TI.VCS8} 알림 보여줘", {}), ("ops_query", f"심각 {mine}", {})):
            self.assertTrue(asyncio.run(refused(tool, request, args)), (tool, request, args))
        self.assertIsNotNone(asyncio.run(router._legacy_door(None, None, "ops_query", mine, {})))

    def test_no_chip_that_is_refused(self):
        box = estate(TI.VCS7, self.KIND, more=[f"alert of a long name number {n} that takes its room in the table" for n in range(12)])
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": "900"}):
            box.ask(*ASKED)
            two = box.ask("ops_query", AS_TYPED)
        self.assertNotIn(f"{TI.VCS7} 알림 보여줘", two.get("next") or [])
        self.assertNotIn("전체는", reply(two))
        for chip in two.get("next") or []:
            self.assertNotIn(estate(TI.VCS7, self.KIND).ask("ops_query", chip).get("error"), ("no_match", "legacy_vcenter_only"), chip)

    def test_a_host_is_as_it_was(self):
        box = estate("esx11.rainbow.lab", "HostSystem")
        box.ask(*ASKED)
        self.assertIn("- Host connection and power state (red", reply(box.ask("ops_query", AS_TYPED)))


class TestTheChips(FirstCase):
    def test_the_cause_analysis_only_of_a_name_it_takes(self):
        for name in ("ks-gpu-vm01", "ks-mgmt-cl01-ds-vsan01"):
            self.assertEqual(issues.about_chip(name), f"{name} 알림 보여줘")
        for name in ("esx08.rainbow.lab", "ks-mgmt-cl01", "ks-vcs9-mgmt.rainbow.lab"):
            self.assertEqual(issues.about_chip(name), f"{name} 왜 문제야?")

    def test_and_it_is_answered(self):
        box = estate("ks-gpu-vm01", "VirtualMachine")
        one, two = box.ask(*ASKED), box.ask("ops_query", AS_TYPED)
        for out in (one, two):
            self.assertIn("ks-gpu-vm01 알림 보여줘", out["next"])
            self.assertNotIn("ks-gpu-vm01 왜 문제야?", out["next"])
        self.assertIn("대상(object) 'ks-gpu-vm01' 알람", reply(estate("ks-gpu-vm01", "VirtualMachine").ask("ops_query", "ks-gpu-vm01 알림 보여줘")))

    def test_back_to_the_summary_of_the_same_period(self):
        for said, period in (("지난 30일 ", "지난 30일 "), ("어제 ", "어제 "), ("", ""), ("지난 7일 ", "")):
            box = TI.Estate()
            box.ask("ops_query", f"{SDDC} {said}주요 이슈 정리해줘")
            chip = box.ask("ops_query", AS_TYPED)["next"][-1]
            self.assertEqual(chip, f"{SDDC} {period}주요 이슈 정리해줘", said)
            self.assertEqual(issues.period_of(chip), issues.period_of(f"{said}주요 이슈"), said)
        # A period the sentence would not be read by again is left out of it.
        payload = {"used": {"source": "gateway-issues", "period": "12/20~12/22"}, "reply": "가장 먼저 볼 것: esx11 -- x."}
        with mock.patch.object(issues, "period_of", lambda q: q):
            self.assertEqual(issuesfirst.read(payload).chip, issues.BACK_CHIP)


class TestWithNoRecordItIsMain(FirstCase):
    def test_nothing_before_it(self):
        # What main answered (43321a7): the bare sentence is no route of Operations', the one with the summary's words
        # is the summary's question back.
        bare = self.turns(("ops_query", AS_TYPED))[-1]
        self.assertEqual(bare["error"], "no_match")
        self.is_question(self.turns(("ops_query", AS_SENT))[-1])
        self.is_question(self.turns(("ops_query", "주요 이슈 정리해줘"))[-1])

    def test_the_switch_off_is_main_after_a_summary_too(self):
        with mock.patch.dict(os.environ, OFF):
            for tool in TOOLS:
                with self.subTest(tool=tool):
                    self.is_question(self.turns(ASKED, (tool, AS_SENT))[-1])
                    self.assertNotEqual((self.turns(ASKED, (tool, AS_TYPED))[-1].get("used") or {}).get("source"),
                                        issuesfirst.SOURCE)
            self.assertEqual(self.turns(ASKED, ("ops_query", AS_TYPED))[-1]["error"], "no_match")
            self.is_question(self.turns(ASKED, ("ops_query", "주요 이슈 정리해줘"))[-1])

    def test_the_switch_turned_off_drops_a_record_already_kept(self):
        lab = TI.Estate()
        self.turns(ASKED, lab=lab)
        with mock.patch.dict(os.environ, OFF):
            self.is_question(self.turns(("ops_query", AS_SENT), lab=lab)[-1])


class TestTheQuestionBackSaysWhatWasSummarised(FirstCase):
    def test_the_first_line_and_nothing_else_of_the_question(self):
        plain = self.turns(("ops_query", "주요 이슈 정리해줘"))[-1]
        for tool in TOOLS:
            with self.subTest(tool=tool):
                out = self.turns(ASKED, (tool, "주요 이슈 정리해줘"))[-1]
                lines = reply(out).split("\n")
                self.assertEqual(lines[0], ASK_AFTER)
                self.assertNotIn("아직 아무것도", reply(out))
                self.assertEqual(lines[1:], reply(plain).split("\n")[1:])           # the names, as without a record
                self.assertEqual(out["next"], plain["next"])
                self.assertEqual(out["used"], plain["used"])
                self.assertNotIn("|", reply(out))                                   # no table (the admin, 11-17)
                self.assertEqual(out["note"], issuesfirst.ASK_NOTE)
        self.assertEqual(reply(plain).split("\n")[0], TI.THE_QUESTION)
        self.assertEqual(plain["note"], issues.ASK_NOTE)

    def test_at_no_cap_fewer_chips_or_names_than_the_question_without_a_record(self):
        # QA of #1193 F1: the longer first line and note went into the ladder as they were, and at 600 two chips became
        # none. The words about the summary are the first rung to go: where they would cost a chip, the names or the
        # hint, the question is main's, byte for byte.
        said = []
        for chars in range(560, 801, 20):
            with self.subTest(chars=chars), mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": str(chars)}):
                got = self.turns(ASKED, ("ops_query", "주요 이슈 정리해줘"))[-1]
                with mock.patch.dict(os.environ, OFF):
                    want = self.turns(ASKED, ("ops_query", "주요 이슈 정리해줘"))[-1]
                self.assertEqual((reply(got).split("\n")[1:], got.get("next")), (reply(want).split("\n")[1:], want.get("next")))
                self.assertEqual(got["used"], want["used"])
                first = reply(got).split("\n")[0]
                if first != ASK_AFTER:
                    self.assertEqual((reply(got), got["note"]), (reply(want), want["note"]))
                else:
                    self.assertLessEqual(issues.wire_len(got), max(chars, issues.wire_len(want)))
                said.append(first == ASK_AFTER)
        self.assertFalse(said[0])                       # 560: main's words
        self.assertTrue(said[-1])                       # 800: the summary before is named

    def test_what_is_held_after_the_question_keeps_the_record(self):
        # QA of #1193 F5: three turns after the summary the question said "아직 아무것도 분석하지 않았습니다" again.
        again = ("ops_query", "주요 이슈 정리해줘")
        outs = self.turns(ASKED, again, ("ops_query", "해결 방법 알려줘"), again, ("vcenter_query", "나머지 보여줘"), again)
        self.assertEqual(outs[2]["used"]["source"], "gateway-question-held")
        for out in (outs[1], outs[3], outs[5]):
            self.assertEqual(reply(out).split("\n")[0], ASK_AFTER)

    def test_what_follows_the_question_is_held_as_before(self):
        out = self.turns(ASKED, ("ops_query", "주요 이슈 정리해줘"), ("vcenter_query", "나머지 보여줘"))[-1]
        self.assertEqual(out["used"]["source"], "gateway-question-held")
        # The admin, 12-24: it says the context was not understood -- and no longer "아직 아무것도 분석하지 않았습니다",
        # which was not true right after a summary.
        self.assertEqual(reply(out), "문맥을 이해하지 못했습니다 — 직전 답은 어느 인프라의 주요 이슈를 볼지 되물은 것이라 이어 볼 내용이 "
                                     "없습니다. 인프라를 골라 다시 물어 주세요.")

    def test_a_legacy_summary_before_it(self):
        out = self.turns(("ops_query", "ks-vcs7 주요 이슈 정리해줘"), ("ops_query", "주요 이슈 정리해줘"))[-1]
        self.assertEqual(reply(out).split("\n")[0], ASK_AFTER.replace(SDDC, "ks-vcs7.rainbow.lab"))


class TestTheSentence(FirstCase):
    def test_the_follow_up_and_nothing_else(self):
        for shape, said in TAKEN:
            with self.subTest(shape=shape, said=said):
                self.assertTrue(issuesfirst.asks_first(said))
        for shape, said in NOT_TAKEN:
            with self.subTest(shape=shape, said=said):
                self.assertFalse(issuesfirst.asks_first(said))

    def test_every_shape_has_sentences_on_both_sides(self):
        self.assertEqual(len({said for _shape, said in TAKEN + NOT_TAKEN}), len(TAKEN) + len(NOT_TAKEN))
        refused = {shape for shape, _said in NOT_TAKEN}
        self.assertEqual(refused - {0}, {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 13, 14})
        for shape in refused - {0}:
            self.assertGreaterEqual(sum(1 for s, _ in NOT_TAKEN if s == shape), 2, shape)
        self.assertEqual({shape for shape, _said in TAKEN} - {0}, {2, 3, 5, 9, 10, 11})

    def test_a_name_beside_the_sentence_is_not_taken(self):
        seen = issuesfirst.Seen(SDDC, "c", FIRST)
        self.assertTrue(issuesfirst.takes(seen, "ops_query", AS_TYPED))
        self.assertFalse(issuesfirst.takes(seen, "ops_query", AS_TYPED, "esx08"))
        self.assertFalse(issuesfirst.takes(seen, "nsx_query", AS_TYPED))
        self.assertFalse(issuesfirst.takes(None, "ops_query", AS_TYPED))
        with mock.patch.dict(os.environ, OFF):
            self.assertFalse(issuesfirst.takes(seen, "ops_query", AS_TYPED))
        on = self.turns(ASKED, ("ops_query", AS_TYPED, {"name": "esx08"}))[-1]
        with mock.patch.dict(os.environ, OFF):
            off = self.turns(ASKED, ("ops_query", AS_TYPED, {"name": "esx08"}))[-1]
        self.assertEqual(answers(on), answers(off))

    def test_the_name_the_model_fills_in(self):
        # 159 12-24 (#1199), as the model called it: no route.
        sent = f"가장 먼저 확인이 필요한 객체 {FIRST} 자세히 알려줘"
        for tool in TOOLS:
            self.is_detail(self.turns(ASKED, (tool, sent, {"name": FIRST}))[-1])
        seen = issuesfirst.Seen(SDDC, "c", FIRST)
        for said in (sent, AS_TYPED, "가장 먼저 볼 것 esx11 자세히", "가장 먼저 확인이 필요한 객체(esx11.rainbow.lab)를 자세히 알려줘", "가장 먼저 확인이 필요한 객체 'ESX11.rainbow.lab' 자세히 알려줘",
                     "esx11.rainbow.lab, 가장 먼저 볼 것 자세히", "가장 먼저 확인이 필요한 객체 esx11.rainbow.lab 을 자세히 알려줘", "가장 먼저 확인이 필요한 객체 esx11.rainbow.lab에 대해 자세히 알려줘",
                     "주요 이슈 중 가장 먼저 볼 것 esx11.rainbow.lab 의 상세 내용 알려줘"):
            for name in ("", FIRST, "ESX11", f"'{FIRST}'", said, "가장 먼저 확인이 필요한 객체", "가장 먼저 볼 것"):
                self.assertTrue(issuesfirst.takes(seen, "ops_query", said, name), (said, name))
            for name in ("esx08", "esx11.other.lab", "esx110", "ks-esx11", f"{FIRST}, esx08", "호스트"):
                self.assertFalse(issuesfirst.takes(seen, "ops_query", said, name), (said, name))
        for said in ("가장 먼저 볼 것 esx08 자세히", "가장 먼저 볼 것 esx11.other.lab 자세히", "가장 먼저 볼 것 esx110 자세히", "가장 먼저 볼 것 ks-esx11 자세히", f"가장 먼저 볼 것 {FIRST} 와 esx08 자세히",
                     f"{FIRST} 자세히 알려줘", FIRST, f"{FIRST} 알림 보여줘", f"가장 먼저 볼 것 {FIRST} 원인 알려줘", f"가장 먼저 볼 것 {FIRST} 말고 자세히", f"가장 먼저 볼 것 {FIRST} 로그 자세히"):
            for name in ("", FIRST):
                self.assertFalse(issuesfirst.takes(seen, "ops_query", said, name), (said, name))
        # A summary that named none, and an address, whose first label is no name.
        self.assertTrue(issuesfirst.takes(issuesfirst.Seen(SDDC, "c", ""), "ops_query", AS_TYPED))
        self.assertFalse(issuesfirst.takes(issuesfirst.Seen(SDDC, "c", ""), "ops_query", AS_TYPED, FIRST))
        self.assertFalse(issuesfirst.takes(issuesfirst.Seen(SDDC, "c", "10.0.0.5"), "ops_query", "가장 먼저 볼 것 10 자세히"))
        self.assertTrue(issuesfirst.takes(issuesfirst.Seen(SDDC, "c", "vSAN Cluster(ks-mgmt-cl01)"), "ops_query", "가장 먼저 볼 것 vSAN Cluster(ks-mgmt-cl01) 자세히"))

    def test_taken_from_every_tool_after_the_summary(self):
        for _shape, said in TAKEN:
            with self.subTest(said=said):
                self.is_detail(self.turns(ASKED, ("vcenter_query", said))[-1])

    def test_what_is_not_taken_is_answered_as_with_the_switch_off(self):
        # Right after the summary, where the record lives: byte for byte main's answer but for the log window's clock.
        for _shape, said in NOT_TAKEN:
            for tool in (TOOLS if _shape in (0, 1, 8) else ("ops_query",)):
                with self.subTest(said=said, tool=tool):
                    got = self.turns(ASKED, (tool, said))[-1]
                    with mock.patch.dict(os.environ, OFF):
                        want = self.turns(ASKED, (tool, said))[-1]
                    self.assertNotEqual((got.get("used") or {}).get("source"), issuesfirst.SOURCE)
                    if (want.get("used") or {}).get("source") == issues.ASK_SOURCE:
                        # The question back is main's but for its first line, which names the summary before it.
                        self.assertEqual(reply(got).split("\n")[0], ASK_AFTER)
                        self.assertEqual((reply(got).split("\n")[1:], got.get("next")), (reply(want).split("\n")[1:], want.get("next")))
                    else:
                        self.assertEqual(answers(got), answers(want))

    def test_the_most_urgent_alarms_action_keeps_its_route(self):
        # The admin's two-clause sentence (R718-3) right after a summary: still the summary's question, its chips the same.
        for said in ("가장 시급한 알람 조치 방안 알려줘", TI.WHOLE):
            with self.subTest(said=said):
                self.assertFalse(issuesfirst.asks_first(said))
        got = self.turns(ASKED, ("ops_query", TI.WHOLE))[-1]
        with mock.patch.dict(os.environ, OFF):
            want = self.turns(ASKED, ("ops_query", TI.WHOLE))[-1]
        self.assertEqual((got["used"], got["next"]), (want["used"], want["next"]))
        self.assertEqual(got["used"]["source"], issues.ASK_SOURCE)


class TestWhatFollowsTheAnswer(FirstCase):
    DETAIL = ("ops_query", AS_TYPED)

    def test_the_rest_is_the_next_level_of_the_objects_alerts(self):
        for tool in TOOLS:
            for mode in MODES:
                with self.subTest(tool=tool, mode=mode):
                    out = self.turns(ASKED, self.DETAIL, (tool, "나머지 보여줘"), mode=mode)[-1]
                    self.assertIn("이어서(continued): IMMEDIATE 1개 중 1 ~ 1번째(전체 3개)", reply(out))
                    self.assertIn(f"| Host has lost redundant uplinks | IMMEDIATE | 1 | 1 | {FIRST} |", reply(out))

    def test_a_remedy_and_more_detail_are_what_they_were_after_the_summary(self):
        for said in ("해결 방법 알려줘", "더 자세히 알려줘"):
            for tool in ("ops_query", "vcenter_query"):
                with self.subTest(said=said, tool=tool):
                    got = self.turns(ASKED, self.DETAIL, (tool, said))[-1]
                    want = self.turns(ASKED, (tool, said))[-1]
                    self.assertEqual(answers(got), answers(want))

    def test_the_list_the_user_was_reading_is_not_replaced(self):
        # The hidden questions are the gateway's: vCenter's list from before the summary goes on as it does without the
        # detail in between, with the follow read and off.
        for mode in MODES:
            for said in ("VM 나머지 보여줘", "VM 목록 나머지 보여줘"):
                with self.subTest(mode=mode, said=said):
                    got = self.turns(VMS, ASKED, self.DETAIL, ("vcenter_query", said), mode=mode)[-1]
                    want = self.turns(VMS, ASKED, ("vcenter_query", said), mode=mode)[-1]
                    self.assertEqual(reply(got), reply(want))
                    if mode == "read":
                        self.assertIn("esx09a-esx-15a", reply(got))         # rows 16~30 of the list from before the summary
                    # off: the summary's own alarm question already took that list's place, as on main (1.22's limit).


class TestATableTheCapCut(FirstCase):
    """QA of #1193 F2: Operations remembers the whole level as shown; under a table the cap cut, "나머지 보여줘" skipped the
    rows left out. The chip is offered only under a reply that shows every row Operations gave."""
    WHOLE = f"{FIRST} 알림 보여줘"
    ROW = f"| Host has lost connection to vCenter Server | CRITICAL | 1 | 1 | {FIRST} |"

    def test_the_lab_at_the_caps_that_cut_its_one_row(self):
        for chars in ("760", "840", "960"):
            for tool in ("ops_query", "vcenter_query"):
                with self.subTest(chars=chars, tool=tool), mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": chars}):
                    lab = TI.Estate()
                    detail = self.turns(ASKED, ("ops_query", AS_TYPED), lab=lab)[-1]
                    self.assertLessEqual(issues.wire_len(detail), int(chars))
                    if self.ROW in reply(detail):
                        self.assertNotIn("cut", detail["used"])
                        continue
                    self.assertTrue(detail["used"]["cut"])
                    self.assertIn(f"- (표 1행 생략 — 전체는 '{self.WHOLE}')", reply(detail))
                    # All three chips, or at the smallest caps the one that shows the rows left out.
                    self.assertIn(detail["next"], ([f"{FIRST} 왜 문제야?", self.WHOLE, f"{SDDC} 주요 이슈 정리해줘"], [self.WHOLE]))
                    lab.forget()
                    rest = self.turns((tool, "나머지 보여줘"), lab=lab)[-1]
                    self.assertTrue(reply(rest).startswith("이어서 보여줄 내용이 없습니다 — 직전 답은 "), reply(rest))
                    self.assertEqual((rest["next"], rest["used"]["source"], rest["used"]["view"]),
                                     ([self.WHOLE], issuesfirst.SOURCE, "held"))
                    self.assertEqual(lab.calls, [])                             # no product asked: nothing skipped
                    with mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": "2800"}):
                        whole = self.turns((tool, rest["next"][0]), lab=lab)[-1]
                    self.assertIn(self.ROW, reply(whole))                       # the chip shows the row that was cut

    def test_at_least_one_of_those_caps_cuts(self):
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": "760"}):
            self.assertTrue(self.turns(ASKED, ("ops_query", AS_TYPED))[-1]["used"].get("cut"))

    def test_operations_answers_of_several_rows(self):
        import asyncio

        def ops(name, n):
            rows = "".join(f"\n| Alert number {i} of this object | CRITICAL | 1 | 1 | {name} | 10-15 09:0{i} |" for i in range(n))
            return {"ok": True, "reply": f"대상(object) '{name}' 알람 {n + 2}건(진행 중 {n + 2}건, 해소 0건)이 있습니다 -- CRITICAL {n}, "
                    f"WARNING 2. CRITICAL 단계 {n}건을 표시합니다(showing level). WARNING 2건은 '나머지 보여줘' 로.\n"
                    "| 알람(Alert) | 심각도(Severity) | 건수(Count) | 진행 중(Active) | 대상(Object) | 최근 발생(Last) |\n|---|---|---|---|---|---|" + rows}
        long_name = "esx-with-a-very-long-name-0123456789.rainbow.lab"
        for name, n, cap in ((FIRST, 4, 1000), (FIRST, 8, 1500), (long_name, 2, 1000), (FIRST, 4, 2800), (FIRST, 8, 2800),
                             (FIRST, 1, 1000), (long_name, 2, 1500), (FIRST, 6, 1200), (FIRST, 5, 2000)):
            with self.subTest(name=name, n=n, cap=cap):
                async def call(tool, arguments, name=name, n=n):
                    if tool == "ops_query":
                        return ops(name, n)
                    return {"headline": "vCenter 에 트리거된 알람 0개", "used": {"source": "vsphere-sdk"}, "data": []}
                out = asyncio.run(issuesfirst.answer(issuesfirst.Seen(SDDC, "back", name), call,
                                                     {"ops": True, "vcenter": True, "logs": True}, limit=cap))
                shown = out["reply"].count("| Alert number ")
                self.assertLessEqual(issues.wire_len(out), cap)
                if shown == n:
                    self.assertNotIn("cut", out["used"])
                    self.assertEqual(out["next"], [f"{name} 왜 문제야?", "나머지 보여줘", "back"])
                else:
                    self.assertTrue(out["used"]["cut"])
                    self.assertNotIn("나머지 보여줘", out.get("next", []))
                    if "next" in out:
                        self.assertEqual(out["next"], [f"{name} 왜 문제야?", f"{name} 알림 보여줘", "back"])
                    # The head's own promise of a rest is not printed beside a table that was cut (QA r2 N4).
                    self.assertNotIn("'나머지 보여줘' 로", out["reply"])
                    self.assertIn(f"- (표 {shown}/{n}행 표시 — 전체는 '{name} 알림 보여줘')" if shown else
                                  f"- (표 {n}행 생략 — 전체는 '{name} 알림 보여줘')", out["reply"])
        # Both sides were seen: a whole table and a cut one.


class TestARestThatNamesItsListPassesTheCutTable(FirstCase):
    """QA r2 of #1193 N2: after a table the cap cut, "VM 나머지 보여줘" was told about the alert table. Held is Operations'
    bare rest; a rest that names its list goes where it goes without the detail in between."""

    def test_the_vm_list_from_before_the_summary(self):
        detail = ("ops_query", AS_TYPED)
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": "840"}):
            self.assertTrue(self.turns(ASKED, detail)[-1]["used"].get("cut"))
            for mode in MODES:
                for said in ("VM 나머지 보여줘", "VM 목록 나머지 보여줘", "VM 목록 다음 페이지 보여줘"):
                    with self.subTest(mode=mode, said=said):
                        got = self.turns(VMS, ASKED, detail, ("vcenter_query", said), mode=mode)[-1]
                        want = self.turns(VMS, ASKED, ("vcenter_query", said), mode=mode)[-1]
                        self.assertEqual(reply(got), reply(want))
                        self.assertNotIn("줄여 보인 것", reply(got))
                with self.subTest(mode=mode, said="bare"):
                    held = self.turns(VMS, ASKED, detail, ("vcenter_query", "나머지 보여줘"), mode=mode)[-1]
                    self.assertEqual((held["used"]["source"], held["used"]["view"]), (issuesfirst.SOURCE, "held"))


class TestOnlyAnAnswerOperationsScopedToTheObject(FirstCase):
    """Codex on #1193: Operations answers `ok` with every object's alerts when it knows no object of the name (or could
    not look it up), the name in the first line. Only "대상(object) '<name>' 알람 N건" is the object's answer."""
    GONE = "zz-no-such-host.rainbow.lab"
    TABLE = "\n| 알람(Alert) | 심각도(Severity) |\n|---|---|\n| Somebody else's alert | CRITICAL |"

    def test_the_two_fallbacks_of_operations_as_it_writes_them(self):
        # product_mcp.tools: the lead of an answer not filtered by the name, and of a lookup that failed.
        for head in (f"'{self.GONE}' 이름의 객체 0개(no such object in Operations) -- 이름으로 거르지 않고 전체 알림(all objects): "
                     "알람 10건(진행 중 10건, 해소 0건)이 있습니다 -- CRITICAL 3. IMMEDIATE 3건은 '나머지 보여줘' 로.",
                     f"'{self.GONE}' 이름 확인 실패(object lookup failed) -- 알람 10건(진행 중 10건, 해소 0건)이 있습니다.",
                     f"'{self.GONE}' 이름 확인 실패(object lookup failed); 'x' 이름의 객체 0개(no such object in Operations) 알람 3건"):
            with self.subTest(head=head[:60]):
                self.assertEqual(issuesfirst.read_ops({"ok": True, "reply": head + self.TABLE}, self.GONE),
                                 {"error": issuesfirst.NOT_FOUND})
        # Another object's scoped answer, a list with no object, a shape not known: not read either.
        for head in ("대상(object) 'esx08.rainbow.lab' 알람 2건(진행 중 2건, 해소 0건)이 있습니다.",
                     "알림(Alerts) 진행 중(ACTIVE) 10건 -- CRITICAL 3", f"호스트 {self.GONE} 의 알람 3건"):
            with self.subTest(head=head[:40]):
                self.assertIn("error", issuesfirst.read_ops({"ok": True, "reply": head + self.TABLE}, self.GONE))

    def test_the_real_operations_says_it_that_way(self):
        gone = "zz-no-such-obj77.rainbow.lab"
        got = reply(TI.Estate().ask("ops_query", issuesfirst.ops_request(gone)))
        self.assertIn(f"'{gone}' 이름의 객체 0개(no such object in Operations)", got.split("\n")[0])
        self.assertIn("error", issuesfirst.read_ops({"ok": True, "reply": got.split("에서 조회한 결과입니다. ", 1)[-1]}, gone))
        # A name with a kind word in it is read as that kind -- every host's alerts, the name nowhere: not read either.
        hosts = reply(TI.Estate().ask("ops_query", issuesfirst.ops_request(self.GONE))).split("에서 조회한 결과입니다. ", 1)[-1]
        self.assertTrue(hosts.startswith("호스트(HostSystem) 객체의 알람 "), hosts[:80])
        self.assertIn("error", issuesfirst.read_ops({"ok": True, "reply": hosts}, self.GONE))

    def test_the_answer_scoped_to_the_object_with_and_without_alerts(self):
        some = issuesfirst.read_ops({"ok": True, "reply": f"대상(object) '{FIRST}' 알람 3건(진행 중 3건, 해소 0건)이 있습니다." + self.TABLE}, FIRST)
        self.assertEqual(len(some["table"]), 3)
        short = issuesfirst.read_ops({"ok": True, "reply": "대상(object) 'esx11' 알람 1건(진행 중 1건, 해소 0건)이 있습니다." + self.TABLE}, FIRST)
        self.assertIn("head", short)                       # the short name of the same object
        none = issuesfirst.read_ops({"ok": True, "reply": f"지금 진행 중(ACTIVE now) 대상(object) '{FIRST}' 알람 0건입니다.\n"
                                     "| 항목(Item) | 건수(Count) |\n|---|---|\n| 진행 중(ACTIVE) 대상(object) 알람(alerts) | 0 |"}, FIRST)
        self.assertTrue(none["head"].endswith("알람 0건입니다."))

    def test_zero_alerts_is_an_answer_not_a_failure(self):
        import asyncio

        async def call(tool, arguments):
            if tool == "ops_query":
                return {"ok": True, "reply": f"지금 진행 중(ACTIVE now) 대상(object) '{FIRST}' 알람 0건입니다.\n"
                        "| 항목(Item) | 건수(Count) |\n|---|---|\n| 진행 중(ACTIVE) 알람(alerts) | 0 |"}
            return {"headline": "vCenter 에 트리거된 알람 0개", "used": {"source": "vsphere-sdk"}, "data": []}
        out = asyncio.run(issuesfirst.answer(issuesfirst.Seen(SDDC, "back", FIRST), call, {"ops": True, "vcenter": True, "logs": True}))
        self.assertIn(f"1. Operations 알림\n- 지금 진행 중(ACTIVE now) 대상(object) '{FIRST}' 알람 0건입니다.", out["reply"])
        self.assertNotIn("읽지 못함", out["reply"])
        self.assertEqual((out["used"]["read"]["ops_alerts"], out["next"]), ("ok", [f"{FIRST} 왜 문제야?", "back"]))

    def test_through_the_gateway_an_object_operations_does_not_know(self):
        real = issuesfirst.read

        def read(payload):
            seen = real(payload)
            if seen is not None:
                seen.first = self.GONE          # as if the summary's first object were one only Logs and vCenter know
            return seen
        for tool in ("ops_query", "vcenter_query"):
            with self.subTest(tool=tool), mock.patch.object(issuesfirst, "read", read):
                detail, rest = self.turns(ASKED, ("ops_query", AS_TYPED), (tool, "나머지 보여줘"))[1:]
                self.assertIn(f"1. Operations 알림\n- 읽지 못함: {issuesfirst.NOT_FOUND}(없다는 뜻이 아님).", reply(detail))
                self.assertNotIn("| CRITICAL |", reply(detail))               # nobody else's alerts under this heading
                self.assertNotIn("vCenter Server service health", reply(detail))
                self.assertEqual(detail["used"]["read"]["ops_alerts"], issuesfirst.NOT_SCOPED)
                self.assertEqual(detail["next"], [f"{self.GONE} 왜 문제야?", f"{SDDC} 주요 이슈 정리해줘"])
                if tool != "ops_query":
                    # No Operations list is left to go on with from another tool (Turn.last_product is none).
                    self.assertNotIn("이어서(continued)", reply(rest))


class TestTheChipsGoWhereTheySay(FirstCase):
    def test_each_chip_pressed(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                detail = self.turns(ASKED, ("ops_query", AS_TYPED))[-1]
                why, rest, back = detail["next"]
                out = self.turns(ASKED, ("ops_query", AS_TYPED), (tool, why))[-1]
                self.assertEqual(out["used"]["source"], "gateway-incident")
                self.assertTrue(reply(out).startswith(f"{FIRST} 원인 분석"))
                out = self.turns(ASKED, ("ops_query", AS_TYPED), (tool, rest))[-1]
                self.assertIn(f"IMMEDIATE | 1 | 1 | {FIRST} |", reply(out))
                out = self.turns(ASKED, ("ops_query", AS_TYPED), (tool, back))[-1]
                self.assertEqual(out["used"]["source"], "gateway-issues")
                self.assertIn(f"{SDDC} 인프라 주요 이슈", reply(out).split("\n")[0])

    def test_no_rest_chip_where_operations_promised_none(self):
        seen = issuesfirst.Seen(SDDC, "back", "ks-mgmt-cl01")

        async def call(tool, arguments):
            if tool == "ops_query":
                return {"ok": True, "reply": "대상(object) 'ks-mgmt-cl01' 알람 1건(진행 중 1건, 해소 0건)이 있습니다 -- CRITICAL 1.\n"
                                             "| 알람(Alert) |\n|---|\n| vSAN cluster health is red |"}
            return {"headline": "vCenter 에 트리거된 알람 0개", "used": {"source": "vsphere-sdk"}, "data": []}
        import asyncio
        out = asyncio.run(issuesfirst.answer(seen, call, {"ops": True, "vcenter": True, "logs": True}))
        self.assertEqual(out["next"], ["ks-mgmt-cl01 왜 문제야?", "back"])
        self.assertIn("- 이 대상에 트리거된 알람 없음", out["reply"])


if __name__ == "__main__":
    unittest.main()
