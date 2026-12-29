"""Avi's pool members table goes on with "나머지 보여줘" (#959 A-01, after #1094).

Avi's members answer names where it stopped (`more.after`, #1094) and reads that place back off the sentence; Avi keeps no
memory of its own. Before this, a "나머지 보여줘" after the table reached Avi bare and Avi answered its virtual-service list
(159, run 49959736277), so the table offered no chip and the README said why. The gateway now holds the place of the last
members answer the user got (Turn.avi_after) and asks Avi the same question from it -- whichever tool the continuation came
in on -- with "나머지 보여줘" as the table's first chip; after the last row it says there is no more (AVI_MEMBERS_END).

The lab is test_avi_members_vm's: the two products' own code behind the gateway, a pool of N servers 10.2.0.1..N.
"""
from __future__ import annotations

import collections
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first

import test_avi_members_vm as AV  # noqa: E402
from brcm_mcp import handover  # noqa: E402
from brcm_mcp.vmtopo import wire_len  # noqa: E402

ASK = AV.ASK
REST = "나머지 보여줘"
END = handover.AVI_MEMBERS_END["reply"]
# Written out, not read off handover: the words are what the user is told, so a change of them should fail here (#1107 QA r3
# P3-A: going back to "일부 서버를 줄였고..." -- a part cut, when Avi had left out servers -- passed against the constant).
STOPPED = ("여기서 더 이어 볼 수 없습니다(상한) — 직전 답의 Avi 풀 멤버 표는 상한 때문에 서버를 다 싣지 못했고, "
           "풀 이름이 길어 다음 쪽을 이어 물을 수 없습니다.")
LONG = "big-pool-" + "ako-namespace-application-ingress-" * 12


def rows(out):
    return [line.split("|")[3].strip() for line in str(out.get("reply") or "").split("\n") if line.startswith("| big-pool")]


def pages(lab, tool, rest=REST, most=20):
    outs = [lab.ask(*ASK)]
    while REST in (outs[-1].get("next") or []) and len(outs) < most:
        outs.append(lab.ask(tool, rest))
    return outs


class TestTheTableGoesOn(unittest.TestCase):
    def test_every_server_once_from_every_tool_then_no_more(self):
        for n in (40, 70):
            for tool in ("avi_query", "vcenter_query", "ops_query", "logs_query"):
                with self.subTest(n=n, tool=tool), AV.mock_env():
                    lab = AV.lab_with(n)
                    outs = pages(lab, tool)
                    seen = [r for o in outs for r in rows(o)]
                    self.assertGreater(len(outs), 1)
                    self.assertEqual(collections.Counter(seen), collections.Counter(f"10.2.0.{i}:80" for i in range(1, n + 1)))
                    for o in outs[:-1]:
                        self.assertEqual(o["next"][0], REST)
                        self.assertIn("more", o)
                    self.assertNotIn(REST, outs[-1].get("next") or [])
                    self.assertNotIn("more", outs[-1])
                    self.assertIn("이어서", rows(outs[1]) and outs[1]["reply"].split("\n")[0])
                    end = lab.ask(tool, REST)
                    self.assertEqual(end["reply"].split("\n")[0], END)
                    self.assertNotIn("가상 서비스", end["reply"].split("\n")[0])

    def test_one_page_of_all_says_there_is_no_more(self):
        # 159's lab: six pools, eighteen servers, all on one page -- "나머지 보여줘" was Avi's service list.
        for tool in ("avi_query", "vcenter_query"):
            with self.subTest(tool=tool), AV.mock_env():
                lab = AV.lab_with(3)
                first = lab.ask(*ASK)
                self.assertNotIn(REST, first.get("next") or [])
                self.assertEqual(lab.ask(tool, REST)["reply"].split("\n")[0], END)

    def test_the_continuation_said_with_the_members(self):
        # "나머지 서버 보여줘" (its noun after) and "멤버 나머지 보여줘" (before, bare_continuation's shape) go on too;
        # "나머지 멤버 보여줘" asked of avi_query was Avi's first page again.
        for said in ("나머지 서버 보여줘", "나머지 멤버 보여줘", "남은 서버 보여줘", "멤버 나머지 보여줘", "서버 나머지 보여줘",
                     "show me the rest of the members", "나머지 다 보여줘"):
            for tool in ("avi_query", "vcenter_query"):
                with self.subTest(said=said, tool=tool), AV.mock_env():
                    lab = AV.lab_with(40)
                    first = lab.ask(*ASK)
                    out = lab.ask(tool, said)
                    self.assertTrue(set(rows(out)).isdisjoint(rows(first)), out["reply"][:200])
                    self.assertEqual(rows(out)[0], f"10.2.0.{len(rows(first)) + 1}:80")

    def test_what_is_not_a_continuation_of_the_table(self):
        # A new question after the table is asked as said; a list noun of another product is not the table's.
        for tool, said, wanted in (("vcenter_query", "VM 목록 보여줘", "전체 188대"),
                                   ("avi_query", "Avi 가상 서비스 목록 보여줘", "Avi 가상 서비스"),
                                   ("vcenter_query", "호스트 나머지 보여줘", None)):
            with self.subTest(said=said), AV.mock_env():
                lab = AV.lab_with(40)
                lab.ask(*ASK)
                before = len(lab.calls)
                out = lab.ask(tool, said)
                asked = [c for c in lab.calls[before:] if c[0] == "avi_query"]
                self.assertFalse([c for c in asked if "avi-members-after" in c[1]])
                if wanted:
                    self.assertIn(wanted, str(out.get("reply") or out.get("headline")))

    def test_another_answer_in_between_ends_the_place(self):
        with AV.mock_env():
            lab = AV.lab_with(40)
            lab.ask(*ASK)
            lab.ask("vcenter_query", "VM 목록 보여줘")
            out = lab.ask("vcenter_query", REST)
        self.assertIn("16~30번째", str(out.get("headline")))
        with AV.mock_env():
            lab = AV.lab_with(40)
            lab.ask(*ASK)
            lab.ask("avi_query", "Avi 가상 서비스 목록 보여줘")      # Avi's own other answer ends it too
            before = len(lab.calls)
            lab.ask("avi_query", REST)
        self.assertFalse([c for c in lab.calls[before:] if "avi-members-after" in c[1]])

    def test_a_question_no_product_answered_leaves_the_place(self):
        # Operations' no_match is no answer of a product's (Turn.last_product stays Avi's, and main's paging sends the bare
        # "나머지" to Avi as well): the table the user saw is still the one that goes on.
        with AV.mock_env():
            lab = AV.lab_with(40)
            first = lab.ask(*ASK)
            self.assertEqual(lab.ask("ops_query", "zzzz qqqq").get("error"), "no_match")
            out = lab.ask("avi_query", REST)
        self.assertEqual(rows(out)[0], f"10.2.0.{len(rows(first)) + 1}:80")

    def test_the_place_lasts_as_long_as_a_products_list(self):
        with AV.mock_env(), mock.patch.object(handover, "AVI_REST_SECONDS", -1.0):
            lab = AV.lab_with(40)
            lab.ask(*ASK)
            before = len(lab.calls)
            out = lab.ask("avi_query", REST)
        self.assertFalse([c for c in lab.calls[before:] if "avi-members-after" in c[1]])
        self.assertIn("Avi 가상 서비스", out["reply"])                     # Avi's own reading of a bare "나머지", as on main

    def test_a_pool_not_found_has_no_last_row(self):
        with AV.mock_env():
            lab = AV.lab_with(40)
            first = lab.ask("avi_query", "Avi no-such-pool 풀 멤버 상태")
            self.assertNotIn(REST, first.get("next") or [])
            out = lab.ask("avi_query", REST)
        self.assertNotEqual(out["reply"].split("\n")[0], END)

    def test_the_name_the_table_was_asked_with_goes_on_with_it(self):
        # #1107 QA r1 P3-2: two pools, the table asked with name="big-pool". The continuation is asked with the name held
        # (Turn.avi_after), not the call's: without it Avi read both pools and went on with another table.
        for tool in ("avi_query", "vcenter_query"):
            with self.subTest(tool=tool), AV.mock_env():
                lab = AV.lab_with(40, other=20)
                first = lab.ask("avi_query", "Avi 풀 멤버 상태 보여줘", name="big-pool")
                self.assertIn("풀 'big-pool'", first["reply"].split("\n")[0])
                out = lab.ask(tool, REST)
                self.assertIn("풀 'big-pool'", out["reply"].split("\n")[0])
                self.assertEqual(rows(out)[0], f"10.2.0.{len(rows(first)) + 1}:80")
                self.assertFalse([line for line in out["reply"].split("\n") if line.startswith("| other-pool")])
                self.assertEqual(lab.calls[-1][2] if lab.calls[-1][0] == "avi_query" else
                                 [c for c in lab.calls if c[0] == "avi_query"][-1][2], "big-pool")

    def test_the_name_in_the_call_is_not_read(self):
        with AV.mock_env():
            lab = AV.lab_with(40)
            first = lab.ask(*ASK)
            out = lab.ask("avi_query", REST, name="big-pool")
        self.assertEqual(rows(out)[0], f"10.2.0.{len(rows(first)) + 1}:80")


class TestRowsCutWithNoPlace(unittest.TestCase):
    """#1107 QA r1 P2-1: a long pool name at a low cap -- Avi cuts the rows and, the place not fitting, carries none (avi-mcp's
    last_resort). That is not a table shown to its last row: "나머지" after it says it cannot go on, never AVI_MEMBERS_END."""

    def flow(self, length, cap, tool="avi_query"):
        lab = AV.lab_with(40, name=LONG[:length], cap=cap)
        outs = [lab.ask("avi_query", f"Avi {LONG[:length]} 풀 멤버 상태")]
        while "more" in outs[-1] and len(outs) < 45:
            outs.append(lab.ask(tool, REST))
        return lab, outs

    def test_after_a_cut_answer_with_no_place_it_cannot_go_on(self):
        # QA's cases (name length, cap, the answer cut with no place): the first answer, or the second after a page of one
        # row. Every server shown once up to there, and no chip on the cut one.
        for length, cap, cut_at in ((120, 1000, 0), (158, 1000, 0), (220, 1200, 0), (158, 1200, 1)):
            for tool in ("avi_query", "vcenter_query"):
                with self.subTest(length=length, cap=cap, tool=tool), AV.mock_env():
                    lab, outs = self.flow(length, cap, tool)
                    self.assertEqual(len(outs) - 1, cut_at)
                    self.assertRegex(outs[-1]["reply"], r"…외 \d+대는 줄였습니다\(상한\)\.|\(풀 서버 \d+대는 상한으로 줄였습니다\.\)")
                    self.assertNotIn(REST, outs[-1].get("next") or [])
                    seen = [r for o in outs for r in rows(o)]
                    self.assertEqual(len(seen), len(set(seen)))
                    self.assertLess(len(seen), 40)
                    for said in (REST, "나머지 서버 보여줘", "멤버 나머지 보여줘"):
                        out = lab.ask(tool, said)
                        self.assertEqual(out["reply"].split("\n")[0], STOPPED)
                        self.assertNotIn("마지막 서버까지", out["reply"])

    def test_a_place_too_long_to_ask_with_is_no_place(self):
        # #1107 QA r2 N1: past AVI_AFTER_TOKEN's 512, a pool name of thousands of characters makes a place the continuation
        # cannot be asked with -- the question and the place over the door's MAX_CHARS ("질문을 줄여 다시 물어봐 주세요"). Held
        # as no place: no chip, and "나머지" is told it cannot go on. 1,500 characters at 8,000 still goes on.
        long = ("big-pool-" + "ako-namespace-application-ingress-" * 100)
        for length, cap, goes_on in ((1500, 8000, True), (1700, 8000, False), (2000, 9000, False)):
            with self.subTest(length=length, cap=cap), AV.mock_env():
                lab = AV.lab_with(40, name=long[:length], cap=cap)
                first = lab.ask("avi_query", f"Avi {long[:length]} 풀 멤버 상태")
                self.assertIn("more", first)                                # Avi carried a place
                self.assertIs(REST in (first.get("next") or []), goes_on)
                out = lab.ask("avi_query", REST)
                if goes_on:
                    self.assertEqual(rows(out)[0], f"10.2.0.{len(rows(first)) + 1}:80")
                else:
                    self.assertEqual(out["reply"].split("\n")[0], STOPPED)
                    self.assertNotIn("error", out)

    def test_the_name_argument_is_part_of_the_length(self):
        # #1107 QA r3 P3-A: the continuation is asked with the name held, so a pool name given as name= counts as much as
        # one said in the question. 1,700 characters in name= with a short question: the place alone would fit, the place
        # and the name do not -- measured without the name, the chip was offered and "나머지" got "질문을 줄여...".
        long = ("big-pool-" + "ako-namespace-application-ingress-" * 100)[:1700]
        with AV.mock_env():
            lab = AV.lab_with(40, name=long, cap=8000)
            first = lab.ask("avi_query", "풀 멤버 상태 보여줘", name=long)
            self.assertIn("more", first)
            self.assertLess(len("풀 멤버 상태 보여줘 [avi-members-after ]") + len(first["more"]["after"]), handover.MAX_CHARS)
            self.assertNotIn(REST, first.get("next") or [])
            out = lab.ask("avi_query", REST)
        self.assertEqual(out["reply"].split("\n")[0], STOPPED)
        self.assertNotIn("error", out)

    def test_the_edge_of_the_door(self):
        # #1107 QA r3 P3-A: at 8,000 a 1,685-character name makes a continuation of exactly 4,000 characters (asked) and
        # 1,686 one of 4,002 (not) -- the door's own count, so a rough measure of the place alone misses one side.
        long = ("big-pool-" + "ako-namespace-application-ingress-" * 100)
        for length, goes_on in ((1685, True), (1686, False)):
            with self.subTest(length=length), AV.mock_env():
                lab = AV.lab_with(40, name=long[:length], cap=8000)
                first = lab.ask("avi_query", f"Avi {long[:length]} 풀 멤버 상태")
                self.assertIn("more", first)
                self.assertIs(REST in (first.get("next") or []), goes_on)
                out = lab.ask("avi_query", REST)
                if goes_on:
                    self.assertEqual(rows(out)[0], f"10.2.0.{len(rows(first)) + 1}:80")
                    self.assertNotIn("error", out)
                else:
                    self.assertEqual(out["reply"].split("\n")[0], STOPPED)

    def test_the_neighbours_go_on_to_the_last_row(self):
        # 400:2800 was QA's fifth case: Avi carried the place, but at 600-odd characters the gateway's shape (512) refused it
        # and the next "나머지" was told the table had ended. Taken now, it goes on to the last row.
        for length, cap in ((60, 1000), (120, 1500), (250, 2800), (300, 2800), (400, 2800)):
            with self.subTest(length=length, cap=cap), AV.mock_env():
                lab, outs = self.flow(length, cap)
                self.assertEqual(collections.Counter(r for o in outs for r in rows(o)),
                                 collections.Counter(f"10.2.0.{i}:80" for i in range(1, 41)))
                self.assertEqual(lab.ask("avi_query", REST)["reply"].split("\n")[0], END)

    def test_what_says_the_rows_were_cut(self):
        cut = handover.avi_members_cut
        table = "Avi 풀 'p' 서버 40대\n\n| p | vs | 10.2.0.1:80 |"
        base = {"kind": "members", "source": "avi", "found": 1, "member_count": 40}
        self.assertTrue(cut(dict(base, reply=table, pools=[{}]), False))               # a first answer: 1 of 40
        self.assertFalse(cut(dict(base, reply=table, pools=[{}] * 40), False))
        self.assertFalse(cut(dict(base, reply=table, pools=[{}]), True))               # goes on: only the line says it
        for line in ("…외 1대는 줄였습니다(상한).", "(풀 서버 3대는 상한으로 줄였습니다.)"):
            self.assertTrue(cut(dict(base, reply=f"{table}\n{line}\n- 노트", pools=[{}]), True), line)
        self.assertFalse(cut(dict(base, reply=f"{table}\n…외 3건은 줄였습니다.", pools=[{}]), True))


class TestTheContinuationSaid(unittest.TestCase):
    """#1107 QA r1 P3-1, P3-3: the forms no product pages on, read only right after Avi's members table -- in the middle of
    it they go on, after its last row they are told there is no more; other lists' words and new questions stay as said."""

    GO_ON = ("서버 나머지 보여줘", "멤버 나머지 보여줘", "멤버 목록 나머지 보여줘", "나머지 보여줘요", "나머지 멤버들도 보여줄래?",
             "남은 서버 목록 보여줘", "나머지 서버 보여주세요", "나머지는?", "남은 거 보여줘", "나머지 서버 보여 줘",
             "나머지 백엔드 보여줘", "show the rest of the servers", "나머지 멤버 볼래요?", "나머지 서버 주세요")
    NOT = ("호스트 나머지 보여줘", "VM 나머지 보여줘", "나머지 VM 보여줘", "나머지 말고 처음부터 보여줘")

    def test_the_forms(self):
        for said in self.GO_ON:
            self.assertTrue(handover.avi_members_rest(said), said)
        for said in self.NOT + ("다음 페이지", "Avi 가상 서비스 목록 보여줘", "big-pool 서버 목록 보여줘"):
            self.assertFalse(handover.avi_members_rest(said), said)

    def test_in_the_middle_and_after_the_last_row(self):
        for n, said in [(n, s) for n in (40, 3) for s in self.GO_ON]:
            with self.subTest(n=n, said=said), AV.mock_env():
                lab = AV.lab_with(n)
                first = lab.ask(*ASK)
                out = lab.ask("vcenter_query", said)
                if n == 40:
                    self.assertEqual(rows(out)[0], f"10.2.0.{len(rows(first)) + 1}:80")
                else:
                    self.assertEqual(out["reply"].split("\n")[0], END)
        for said in self.NOT:
            with self.subTest(said=said), AV.mock_env():
                lab = AV.lab_with(3)
                lab.ask(*ASK)
                out = lab.ask("avi_query", said)
                self.assertNotEqual(str(out.get("reply") or "").split("\n")[0], END)


class TestTheChip(unittest.TestCase):
    def test_the_chip_takes_the_last_of_avis_chips_and_the_answer_does_not_grow(self):
        payload = {"kind": "members", "source": "avi", "reply": "x", "more": {"after": "abc", "left": 3},
                   "next": ["Avi 풀 상태 보여줘", "Avi 가상 서비스 목록 보여줘"]}
        out = handover.with_rest_chip(payload, 10)
        self.assertEqual(out["next"], [REST, "Avi 풀 상태 보여줘"])
        self.assertLessEqual(wire_len(out), wire_len(payload))
        self.assertEqual(handover.with_rest_chip(dict(payload, next=[]), 10)["next"], [])            # past the cap: none
        self.assertEqual(handover.with_rest_chip(dict(payload, next=[]), 10_000)["next"], [REST])
        self.assertEqual(handover.with_rest_chip(dict(payload, next=["a"]), 10)["next"], [REST, "a"])

    def test_the_place_is_read_only_from_avis_members_answer(self):
        good = {"kind": "members", "source": "avi", "more": {"after": "WyJBIl0", "left": 1}}
        self.assertEqual(handover.avi_place(good), "WyJBIl0")
        self.assertEqual(handover.avi_place(dict(good, more={"after": "A" * 700})), "A" * 700)      # a long pool name's
        self.assertEqual(handover.avi_place(dict(good, more={"after": "A" * 5000})), "A" * 5000)    # QA r2 N2: not 1,024
        for bad in (dict(good, kind="pools"), dict(good, source="nsx"), dict(good, more={"after": "a b"}),
                    dict(good, more={"after": "x]"}), dict(good, more=None), None):
            self.assertIsNone(handover.avi_place(bad))


if __name__ == "__main__":
    unittest.main()
