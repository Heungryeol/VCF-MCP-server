"""#696 QA 가 찾은 기존 결함 둘(#658 후속) -- 둘 다 세 읽기 도구의 문(door.py)에서 한 곳으로 막는다.

1. 공백 수(와 줄바꿈)에 따라 답이 달랐다: "클러스터  남은 용량 알려줘"(2칸)는 no_match "listing cannot show '용량'", 한 칸은 클러스터
   용량 길. "db-01   에   문제가 있는 것 같아"(3칸)는 no_match, 한두 칸은 느려짐 차트. "esx08" + 9칸 + "warning 뜬 이유가
   뭐야" 는 문서 넘김, 1~5칸은 esx08 을 찾는 길. → 판정이 읽는 칸(request·metric·kind·sort)의 공백 묶음을 한 칸으로.
2. 오류 답이 입력을 되풀이해 답 상한을 넘었다: 3,900자 입력 14,000호출 가운데 6,602건이 2,800 초과(가장 큰 것 11,799자).
   → 상한을 넘은 오류 답의 가장 긴 글부터 앞뒤만 남긴다.

Two defects the #696 QA found on main (#658 follow-up), both closed at the door of the three read tools:
the answer depended on how many blanks stood between two words, and an error answer repeated the input past the cap.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_blank_echo_658
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import door                                # noqa: E402
from product_mcp.tools import wire_len                      # noqa: E402
from test_long_input_640 import call                        # noqa: E402

CAP = 2_800


def shape(out):
    """답의 길: 오류 코드, ok, 오퍼레이션, 답 머리. / The route an answer took."""
    return (out.get("error"), out.get("ok"), (out.get("used") or {}).get("op_id"),
            str(out.get("reply") or out.get("detail") or "")[:40])


class TestSqueeze(unittest.TestCase):

    def test_a_run_is_one_blank_and_so_is_a_newline(self):
        for given, want in (("클러스터  남은 용량", "클러스터 남은 용량"), ("a \t b", "a b"), ("a　b", "a b"), ("a\xa0\xa0b", "a b"),
                            ("  앞뒤  ", "앞뒤"), ("줄1\n\n\n줄2", "줄1 줄2"), ("줄1 \n  줄2", "줄1 줄2"), ("줄1\r\n줄2", "줄1 줄2"), ("줄1\n줄2", "줄1 줄2"),
                            ("a" + " " * 20000 + "b", "a b"), ("a\u2003b", "a b"), ("VCF\u200b 가", "VCF 가"), ("끝\u200b", "끝"), ("\ufeff앞", "앞")):
            with self.subTest(given=given[:12]):
                self.assertEqual(door.squeeze(given), want)

    def test_an_ordinary_sentence_and_a_non_string_are_left_as_they_are(self):
        for keep in ("", "db-01 CPU 히트맵 보여줘", "esx08 지난 24시간 CPU 사용률", "a-b_c.d|e"):
            self.assertEqual(door.squeeze(keep), keep)
        for other in (None, 0, {"a": "  "}, ["x  y"]):
            self.assertIs(door.squeeze(other), other)

    def test_the_name_argument_is_looked_up_as_written(self):
        # 객체 이름 안의 두 칸은 이름이다. 판정이 읽는 칸만 한 칸으로 만든다. / Two blanks inside an object name are the name.
        self.assertEqual(door.SQUEEZED_ARGS, ("request", "metric", "kind", "sort"))
        seen = {}

        @door.guarded
        async def tool(**kwargs):
            seen.update(kwargs)
            return {"ok": True}
        asyncio.run(tool(request="VM  목록", name=" My  VM\t", metric=" CPU   사용률 ", kind="\tVM", sort="usage  desc", query="a  b", top=3))
        self.assertEqual(seen, {"request": "VM 목록", "name": "My  VM", "metric": "CPU 사용률", "kind": "VM", "sort": "usage desc",
                                "query": "a  b", "top": 3})


class TestTheAnswerDoesNotDependOnTheBlankCount(unittest.TestCase):

    def test_the_sentences_that_changed_with_two_three_and_nine_blanks(self):
        # QA 가 main 에서 잰 세 문장과 이웃. / The three sentences measured on main, and their neighbours.
        for said in ("클러스터 남은 용량 알려줘", "db-01 에 문제가 있는 것 같아", "esx08 warning 뜬 이유가 뭐야",
                     "db-01 어제 15시부터 느려졌어", "db-01 CPU 히트맵 보여줘", "VM 목록 보여줘"):
            one = shape(call("ops_query", {"request": said})[0])
            for wide in ("  ", "   ", " " * 9, "\t", "　", " " * 33, "\n", "\r\n", " \n "):
                with self.subTest(said=said, blanks=len(wide)):
                    self.assertEqual(shape(call("ops_query", {"request": said.replace(" ", wide)})[0]), one)

    def test_blanks_around_the_name_argument_change_nothing(self):
        # 지표 길의 이름 찾기는 앞뒤 공백을 떼지 않았다: name=" db-01 " 은 not_found. / The metric route did not strip it.
        args = {"metric": "CPU 사용률", "request": "지난 24시간 추이"}
        one = shape(call("ops_get_metric", dict(args, name="db-01"))[0])
        self.assertNotIn("찾지 못했습니다", one[3])
        for name in (" db-01 ", "db-01\n", "\tdb-01"):
            with self.subTest(name=repr(name)):
                self.assertEqual(shape(call("ops_get_metric", dict(args, name=name))[0]), one)

    def test_an_unseen_character_beside_a_blank_changes_nothing(self):
        for said in ("VCF 가 CC 인증 취득 했나요?", "db-01 CPU 히트맵 보여줘", "클러스터 남은 용량 알려줘"):
            one = shape(call("ops_query", {"request": said})[0])
            for given in (said.replace(" ", "\u200b "), said.replace(" ", " \u200b", 1), said + "\u200b", "\ufeff" + said):
                with self.subTest(said=said, given=repr(given[:10])):
                    self.assertEqual(shape(call("ops_query", {"request": given})[0]), one)

    def test_one_newline_inside_a_sentence_changes_nothing(self):
        # QA 가 잰 두 문장: 줄바꿈 하나에 no_match 가 됐다. / The two sentences one newline turned into no_match.
        for said in ("db-01 에 문제가 있는 것\n같아", "여유 공간이\n20% 미만인 데이터스토어에 할당된 VM 목록", "안녕하세요.\n클러스터 남은 용량 알려줘"):
            with self.subTest(said=said[:12]):
                self.assertEqual(shape(call("ops_query", {"request": said})[0]), shape(call("ops_query", {"request": said.replace("\n", " ")})[0]))

    def test_blanks_at_the_ends_change_nothing(self):
        for said in ("클러스터 남은 용량 알려줘", "db-01 CPU 히트맵 보여줘"):
            one = shape(call("ops_query", {"request": said})[0])
            for given in ("  " + said, said + "  ", "\n" + said + "\n", " \t" + said + " \t"):
                with self.subTest(given=repr(given[:8])):
                    self.assertEqual(shape(call("ops_query", {"request": given})[0]), one)

    def test_the_other_tools_read_the_same_sentence(self):
        for tool, args in (("ops_get_metric", {"name": "db-01", "metric": "CPU 사용률", "request": "지난 24시간 추이"}),
                           ("ops_top_n", {"kind": "VM", "metric": "CPU 사용률", "request": "상위 5 보여줘"})):
            one = shape(call(tool, args)[0])
            wide = {k: (v.replace(" ", "   ") if k != "name" else v) for k, v in args.items()}
            with self.subTest(tool=tool):
                self.assertEqual(shape(call(tool, wide)[0]), one)


class TestAnErrorAnswerStaysUnderTheCap(unittest.TestCase):

    def test_the_inputs_that_went_over_the_cap(self):
        # main: 1,900자 no_match 5,348자; 3,900자 no_metric 4,035자, no_match 4,155~11,799자, not_found 3,995자.
        pad = ("zzq " * 1000)[:3800]
        for tool, args in (("ops_query", {"request": ("클러스터 x\n줄 ") * 180}), ("ops_query", {"request": "demand 지표가 무슨 뜻이야 " + pad}),
                           ("ops_query", {"request": "데이터스토어 목록이랑 용량 보여줘 " + pad}), ("ops_query", {"request": "esx08 warning 뜬 이유가 뭐야 " + pad}),
                           ("ops_get_metric", {"request": "VCF 가 CC 인증 취득 했나요? " + pad}), ("ops_get_metric", {"name": "esx08", "metric": pad}),
                           ("ops_top_n", {"kind": "VM", "metric": pad}), ("ops_top_n", {"request": pad})):
            with self.subTest(tool=tool, said=next(iter(args.values()))[:16]):
                out, _, _ = call(tool, args)
                self.assertTrue(out.get("error"))
                self.assertLessEqual(wire_len(out), CAP)
                # 배포 상한은 2,800 이 아니라 1,500(16k)·1,000(4k)이다(deploy/ova/guest/brcm-setup). / The deployed caps.
                for cap in (1_500, 1_000):
                    small, _, _ = call(tool, args, cap=cap)
                    self.assertLessEqual(wire_len(small), cap, cap)

    def test_the_full_tool_set_has_the_same_cap(self):
        # lean 이 아닐 때의 ops_query 는 다른 함수다. / Without MCP_LEAN_TOOLS ops_query is another function.
        for cap in (2_800, 1_500):
            out, _, _ = call("ops_query", {"request": "demand 지표가 무슨 뜻이야 " + ("zzq " * 1000)[:3800]}, lean=False, cap=cap)
            self.assertTrue(out.get("error"))
            self.assertLessEqual(wire_len(out), cap)

    def test_what_is_cut_says_so_and_keeps_both_ends(self):
        # request 를 같이 준다: request 없이 metric 칸에 문장이 오면 그 문장을 질문으로 읽는다(#658 O-07) -- 여기서 보려는 것은
        # "지표를 알아내지 못했습니다" 답이 잘리는 모양이다. / With a request: a sentence alone in `metric` is read as the
        # question since #658 O-07, and this test is about how the "no metric" answer is cut.
        out, _, _ = call("ops_get_metric", {"name": "esx08", "request": "esx08", "metric": "머리말 " + "가나다 " * 900 + "꼬리말"})
        self.assertEqual(out["error"], "no_metric")
        self.assertIn("'머리말 가나다", out["detail"])
        self.assertIn("꼬리말' 에서 지표를 알아내지 못했습니다.", out["detail"])       # the sentence after the echo survives
        cut = re.search(r"…\(([\d,]+)자 가운데 ([\d,]+)자 줄임\)…", out["detail"])
        whole, gone = (int(n.replace(",", "")) for n in cut.groups())
        self.assertEqual(whole, len("'머리말 " + "가나다 " * 900 + "꼬리말' 에서 지표를 알아내지 못했습니다."))
        self.assertEqual(whole - gone, len(out["detail"]) - len(f" …({cut.group(1)}자 가운데 {cut.group(2)}자 줄임)… "))
        self.assertIn("CPU 사용률", out["next_step"])                                  # the short fields are untouched

    def test_an_answer_under_the_cap_is_the_same_object(self):
        short = {"error": "no_metric", "detail": "'x' 에서 지표를 알아내지 못했습니다."}
        self.assertIs(door.clip_error(short, CAP, wire_len), short)
        self.assertIs(door.clip_error(short, 0, wire_len), short)               # no cap given: nothing is measured

    def test_an_answer_that_is_not_an_error_is_never_cut(self):
        # 성공 답은 길마다 상한에 맞춘다. 여기서 자르면 표가 가운데서 잘린다. / A table cut in its middle is worse.
        ok = {"ok": True, "reply": "| a |\n" * 2000}
        self.assertIs(door.clip_error(ok, CAP, wire_len), ok)

    def test_the_longest_text_is_cut_first_and_the_given_answer_is_not_changed(self):
        big = {"error": "no_match", "detail": "x" * 9000, "suggested_reply": "짧은 안내", "used": {"asked": ["y" * 5000]}}
        before = json.dumps(big)
        out = door.clip_error(big, CAP, wire_len)
        self.assertEqual(json.dumps(big), before)
        self.assertLessEqual(wire_len(out), CAP)
        self.assertEqual(out["suggested_reply"], "짧은 안내")
        self.assertLess(len(out["detail"]), 700)
        self.assertLess(len(out["used"]["asked"][0]), 700)
        self.assertEqual((out["detail"][:5], out["detail"][-5:]), ("xxxxx", "xxxxx"))

    def test_a_small_cap_is_met_too(self):
        # 158 은 상한이 작다. / 158 runs with a small cap.
        big = {"error": "no_match", "detail": "x" * 9000, "suggested_reply": "y" * 9000}
        for cap in (1500, 1000, 600, 420):
            with self.subTest(cap=cap):
                out = door.clip_error(big, cap, wire_len)
                self.assertLessEqual(wire_len(out), cap)
                # 두 번 줄여도 "N자 가운데" 는 처음 길이다. / Cut twice, the count is still of the text as it came.
                self.assertIn("…(9,000자 가운데 ", out["detail"])
        self.assertEqual(door.CLIP_KEEP[-1], 40)


if __name__ == "__main__":
    unittest.main()
