"""이슈 #640 의 2·3번(Ops): 서버를 따로 띄우면(게이트웨이가 문장을 먼저 자르지 않으면) 긴 입력 하나가 판정을 수십 초 붙잡았다.
"알림" + 공백 20,000 + "x" 는 60초 넘게, "1" × 20,000 은 40초, ops_top_n(metric="cpu" + 공백 8,000 + "x") 는 6.5초.

door.py 가 세 읽기 도구의 문에서 두 가지를 한다:
  1. BLANK_RUN(32)을 넘는 공백 묶음을 32칸으로 줄인다 -- vCenter·NSX(#627), Logs(#640)와 같은 값.
  2. 줄인 뒤에도 문장으로 읽히는 인자(request·name·metric·kind·sort)의 합이 MAX_CHARS(4,000)를 넘으면 읽지 않고 request_too_long 으로 답한다(자르지 않는다).

Issue #640 items 2 and 3 (Ops): run alone, one long input held the judgement for tens of seconds. door.py cuts long
blank runs at the door of the three read tools and answers an input still over MAX_CHARS unread (never truncated).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_long_input_640
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from fastmcp import Client                                  # noqa: E402

from product_mcp import door, paging, slowchart             # noqa: E402
from product_mcp import server as ops_server                # noqa: E402
from product_mcp.config import Config                       # noqa: E402
from product_mcp.tools import wire_len                      # noqa: E402
import test_slowdown as S                                   # noqa: E402

LIMIT = 3.0   # seconds; main takes 40 s to over a minute on each stalled input below, the door about 0.1 s
B = " " * 20000


def call(tool, args, lean=True, cap=2_800):
    """실제 도구 셋으로 한 번 부른다. (답, 걸린 초, Operations 로 나간 요청 수). / One call through the real tools."""
    lab = S.lab_service()
    sent = {"n": 0}
    real = lab.client.send

    async def send(prepared):
        sent["n"] += 1
        return await real(prepared)
    lab.client.send = send
    cfg = Config(api_host="product", api_user="u", api_password="p", max_response_chars=cap, lean_tools=lean)
    mcp = ops_server.build_server(cfg, lab.index, lab.client)

    async def run():
        async with Client(mcp) as c:
            start = time.perf_counter()
            r = await c.call_tool(tool, args, raise_on_error=False)
            return "".join(getattr(x, "text", "") for x in r.content), time.perf_counter() - start
    paging.clear()
    slowchart.clear()
    text, took = asyncio.run(run())
    return json.loads(text), took, sent["n"]


class TestFold(unittest.TestCase):

    def test_long_runs_are_cut_and_short_ones_kept(self):
        self.assertEqual(door.BLANK_RUN, 32)
        for keep in ("", "esx08 지난 24시간 CPU 사용률", "a" + " " * 32 + "b", "줄1\n\n줄2"):
            self.assertEqual(door.fold_blank_runs(keep), keep)
        self.assertEqual(door.fold_blank_runs("알림" + B + "x"), "알림" + " " * 32 + "x")
        self.assertEqual(door.fold_blank_runs("a\n" + " " * 50 + "b"), "a\n" + " " * 31 + "b")
        for blank in ("\t", "　", "\xa0", "\n"):
            with self.subTest(blank=repr(blank)):
                self.assertEqual(door.fold_blank_runs("알림" + blank * 40 + "x"), "알림" + blank * 32 + "x")

    def test_what_is_not_a_string_is_left_as_it_is(self):
        # ops_query 의 `query` 는 dict 일 수 있고 top·limit 은 수다. / `query` may be a dict, top and limit are numbers.
        for other in (None, 0, 5, True, {"a": " " * 50}, ["x"]):
            self.assertIs(door.fold_blank_runs(other), other)
        self.assertIsNone(door.too_long(query={"a": "1" * 5000}, top=5, limit=None))

    def test_a_dict_filter_reaches_the_tool_as_a_dict(self):
        # 문이 str 아닌 값을 문자열로 바꾸면 필터가 깨진다 -- 함수만 보던 시험은 그것을 못 봤다(QA 1회차, 변이 M11).
        # The door turning a non-string into a string would break the filter; the function-only test missed it (M11).
        seen = {}

        @door.guarded
        async def tool(**kwargs):
            seen.update(kwargs)
            return {"ok": True}
        given = {"request": "VM 목록" + " " * 50 + "보여줘", "query": {"k": " " * 50}, "top": 5, "limit": None, "flag": True}
        self.assertEqual(asyncio.run(tool(**given)), {"ok": True})
        self.assertEqual(seen["request"], "VM 목록 보여줘")          # one blank since the squeeze (#658 follow-up)
        for k in ("query", "top", "limit", "flag"):
            self.assertIs(seen[k], given[k])
        full, _, sent = call("ops_query", {"request": "VM 목록 보여줘", "query": {"k": " " * 50}}, lean=False)
        plain, _, sent_plain = call("ops_query", {"request": "VM 목록 보여줘", "query": {"k": " " * 50 + ""}}, lean=False)
        self.assertEqual((full.get("error"), sent), (plain.get("error"), sent_plain))
        self.assertNotEqual(full.get("error"), door.TOO_LONG)


class TestTheLengthLine(unittest.TestCase):

    def test_the_line_is_the_sum_of_the_sentence_arguments(self):
        self.assertEqual(door.MAX_CHARS, 4000)
        self.assertIsNone(door.too_long(request="1" * door.MAX_CHARS))
        self.assertIsNone(door.too_long(request="1" * 2000, metric="2" * 2000, name=""))
        out = door.too_long(request="1" * 2000, metric="2" * 2001)
        self.assertEqual(out["error"], door.TOO_LONG)
        self.assertEqual(out["used"], {"argument": "metric", "chars": 4001, "max_chars": 4000})
        for arg in ("request", "name", "metric", "kind", "sort"):       # written out: a name dropped from the tuple must fail here
            with self.subTest(arg=arg):
                self.assertEqual(door.too_long(**{arg: "1" * 4001})["used"]["argument"], arg)

    def test_a_filter_or_a_field_list_is_not_counted(self):
        # `query`·`select` 는 문장 판정에 닿지 않는다. 세면 같은 필터가 JSON 문자열이면 막히고 dict 면 지나갔다(QA P3-1).
        # `query` and `select` never reach the sentence patterns; counted, a filter was refused as JSON and passed as a dict.
        self.assertIsNone(door.too_long(request="VM 목록 보여줘", query=json.dumps({"name": "1" * 5000}), select="name," * 1000))
        for args in ({"query": json.dumps({"name": "1" * 5000})}, {"select": "name," * 1000}):
            with self.subTest(arg=next(iter(args))):
                out, took, _ = call("ops_query", dict(args, request="VM 목록 보여줘"), lean=False)
                self.assertLess(took, LIMIT)
                self.assertNotEqual(out.get("error"), door.TOO_LONG)

    def test_the_answer_says_it_was_not_read_and_does_not_echo_the_input(self):
        out = door.too_long(request="가" * 20000)
        self.assertIn("20,000자", out["suggested_reply"])
        self.assertIn("4,000자", out["suggested_reply"])
        self.assertIn("읽지 않았습니다", out["suggested_reply"])
        self.assertIn("긴 공백을 줄인 뒤", out["suggested_reply"])       # the count is of the cut input, not of what was typed
        self.assertNotIn("가가", json.dumps(out, ensure_ascii=False))
        self.assertLessEqual(wire_len(out), 2_800)

    def test_a_pasted_alert_text_with_the_question_is_read(self):
        # 붙여 넣은 알림 설명·로그 2,100~3,900자 + 질문은 멈춘 적 없는 보통 글이다. / Ordinary prose that never stalled.
        line = "2026-11-16T04:12:09Z esx08 vmkernel: cpu12:2098431)NMP: nmp_ThrottleLogForDevice:3867: Cmd 0x2a to dev naa.600 failed H:0x0 D:0x2\n"
        for size in (2100, 3000, 3900):
            with self.subTest(size=size):
                out, took, _ = call("ops_query", {"request": (line * 40)[:size] + " 이 로그가 뜨는 esx08 알림 보여줘"})
                self.assertLess(took, LIMIT)
                self.assertNotEqual(out.get("error"), door.TOO_LONG)

    def test_the_longest_real_question_is_far_under_the_line(self):
        # 질문 파일에서 가장 긴 문장이 183자다. 상한이 그 근처로 내려오면 실제 질문이 막힌다.
        # The longest sentence in the question files is 183 characters; a line near that would refuse real questions.
        self.assertGreaterEqual(door.MAX_CHARS, 183 * 10)


class TestBlankRunsNoLongerStall(unittest.TestCase):
    """이슈의 2번: 낱말 + 공백 20,000 + "x". / Item 2: a word + 20,000 blanks + "x"."""

    def test_a_word_and_20000_blanks_answers_in_time_on_every_tool(self):
        for word in ("왜", "알림", "다음", "여유", "vsan"):
            for tool in ("ops_query", "ops_get_metric", "ops_top_n"):
                with self.subTest(word=word, tool=tool):
                    out, took, _ = call(tool, {"request": word + B + "x"})
                    self.assertLess(took, LIMIT)
                    self.assertNotEqual(out.get("error"), door.TOO_LONG)      # cut and read, not refused

    def test_the_cut_sentence_gets_the_answer_of_the_short_one(self):
        # 긴 공백을 줄인 문장은 공백 한 칸 문장과 같은 길로 가서 같은 것을 읽는다 -- 히트맵 표, 지표 읽기, 목록.
        # The cut sentence takes the route of the one-blank one and reads the same: the heatmap table, a metric, a list.
        seen = set()
        for said in ("db-01 CPU 히트맵 보여줘", "db-01 지난 24시간 CPU 사용률", "VM 목록 보여줘"):
            with self.subTest(said=said):
                wide, took, sent_wide = call("ops_query", {"request": said.replace(" ", B)})
                short, _, sent_short = call("ops_query", {"request": said})
                self.assertLess(took, LIMIT)
                shape = (short.get("error"), short.get("ok"), (short.get("used") or {}).get("op_id"), sent_short)
                self.assertEqual((wide.get("error"), wide.get("ok"), (wide.get("used") or {}).get("op_id"), sent_wide), shape)
                self.assertGreater(sent_short, 0)
                seen.add(shape[:3])
        self.assertEqual(len(seen), 3)                 # three different routes, not one fall-through answer three times
        heat, _, _ = call("ops_query", {"request": "db-01 CPU 히트맵 보여줘".replace(" ", B)})
        self.assertIn("히트맵", heat["reply"])

    def test_the_other_arguments_are_cut_too(self):
        # 이슈의 1번: ops_top_n(metric="cpu" + 공백 8,000 + "x") 6.5초(ds_vms._TRAILING_METRIC).
        # Item 1: ops_top_n(metric="cpu" + 8,000 blanks + "x") took 6.5 s.
        wide = "cpu" + " " * 8000 + "x"
        for tool, args in (("ops_top_n", {"metric": wide, "request": "VM 상위 5"}), ("ops_top_n", {"kind": wide, "metric": "CPU 사용률"}),
                           ("ops_top_n", {"sort": wide, "kind": "VM", "metric": "CPU 사용률"}),
                           ("ops_get_metric", {"metric": wide, "name": "esx08"}), ("ops_get_metric", {"name": wide, "metric": "CPU 사용률"}),
                           ("ops_query", {"name": wide, "request": "CPU 사용률"})):
            with self.subTest(tool=tool, arg=next(iter(args))):
                out, took, _ = call(tool, args)
                self.assertLess(took, LIMIT)
                self.assertNotEqual(out.get("error"), door.TOO_LONG)


class TestAnOverLongInputIsAnsweredUnread(unittest.TestCase):
    """이슈의 3번: 공백이 아닌 되풀이. / Item 3: a repeat that is not blanks."""

    def test_20000_characters_are_refused_in_time_with_no_call_to_operations(self):
        for text in ("1" * 20000, "a" * 20000, "a-" * 10000, "가" * 20000, "." * 20000, "알림 " * 4000):
            for tool, arg in (("ops_query", "request"), ("ops_get_metric", "request"), ("ops_get_metric", "metric"),
                              ("ops_top_n", "request"), ("ops_top_n", "metric")):
                with self.subTest(text=text[:4], tool=tool, arg=arg):
                    out, took, sent = call(tool, {arg: text} if arg == "request" else {arg: text, "request": "VM 상위 5"})
                    self.assertLess(took, LIMIT)
                    self.assertEqual(out.get("error"), door.TOO_LONG)
                    self.assertEqual(sent, 0)
                    self.assertLessEqual(wire_len(out), 2_800)

    def test_the_full_tool_set_has_the_same_door(self):
        # lean 이 아닐 때의 ops_query 는 다른 함수다. / Without MCP_LEAN_TOOLS ops_query is another function.
        out, took, sent = call("ops_query", {"request": "1" * 20000}, lean=False)
        self.assertEqual((out.get("error"), sent), (door.TOO_LONG, 0))
        self.assertLess(took, LIMIT)
        out, took, _ = call("ops_query", {"request": "알림" + B + "x"}, lean=False)
        self.assertLess(took, LIMIT)
        self.assertNotEqual(out.get("error"), door.TOO_LONG)

    def test_the_worst_input_at_the_line_is_read_and_bounded(self):
        # 상한 바로 아래는 읽는다. 그 길이의 최악 입력은 숫자 되풀이로, 혼자 돌려 1.3초("알림 " 을 앞에 두면 2.9초)였다(11-16,
        # 45꼴 × 6호출) -- `\d+\s*(단위)` 꼴 판정 열두 곳에 퍼져 있어 한 곳씩 고칠 수 없다. 느린 CI 를 보아 넉넉히 잡는다:
        # 이 시험은 "읽는다" 와 "상한이 시간을 묶는다"(main 의 20,000자는 40초 이상)를 지킨다.
        # Just under the line the input is read. The worst of that length is a digit run: 1.3 s alone (2.9 s after
        # "알림 "), spread over a dozen `\d+\s*(unit)` patterns. A generous limit for a slow CI: the test keeps "it is
        # read" and "the line bounds the time" (20,000 characters take over 40 s on main).
        for unit in ("1", "a", "esx", "가", "1 ", "a-"):
            with self.subTest(unit=unit):
                out, took, _ = call("ops_query", {"request": (unit * door.MAX_CHARS)[:door.MAX_CHARS]})
                self.assertLess(took, 4 * LIMIT)
                self.assertNotEqual(out.get("error"), door.TOO_LONG)

    def test_an_ordinary_question_is_untouched(self):
        for tool, args in (("ops_query", {"request": "진행 중인 알림 보여줘"}), ("ops_get_metric", {"name": "esx08", "metric": "CPU 사용률", "request": "지난 24시간"}),
                           ("ops_top_n", {"kind": "VM", "metric": "CPU 사용률", "request": "상위 5", "top": 5})):
            with self.subTest(tool=tool):
                out, _, sent = call(tool, args)
                self.assertNotEqual(out.get("error"), door.TOO_LONG)
                self.assertGreater(sent, 0)


if __name__ == "__main__":
    unittest.main()
