"""#767 의 바깥 사용자가 만나는 견고성 행 -- O-38 · O-39 · O-40(되풀이) · O-41.

O-41: 긴 숫자가 계산에 닿으면 파이썬 예외가 도구 밖으로 나가고, MCP 층은 그 문구를 답으로 건넨다("int too large to convert to
      float", "timestamp out of range for platform time_t", "Exceeds the limit (4300 digits) …"). #712 가 "지난 N일" 꼴을 막은 뒤
      남은 꼴: full ops_query 의 `query` 칸, 점·하이픈에 붙은 수("0.999…9분 간격"), "N일 전부터"(느려짐·패킷 드롭).
O-39: 알림 답 첫 줄의 "'<name>' 이름의 객체 0개" 가 이름을 통째로 되풀이했다(name 1,211자 -> 3,036자, 상한 1,000~2,800).
O-40: 성공 답도 입력을 되풀이해 상한을 넘었다("esx08 알림 " + 3,700자 낱말 -> 4,262자; vSAN 답의 `name` -> 4,766자).
O-38: clip_error 가 wire_len(들여쓴 JSON)으로 잰다는 것을 지키는 시험이 없었다.

The robustness rows of #767 an outside caller meets. Each class reproduces what main answered. The stand-ins are the
other test modules' own (the 159-shaped metric lab, the alert lab).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_robust_input_767
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from fastmcp import Client                                  # noqa: E402

from product_mcp import door, paging, slowchart             # noqa: E402
from product_mcp import server as ops_server                # noqa: E402
from product_mcp.config import Config                       # noqa: E402
from product_mcp.tools import wire_len                      # noqa: E402
import test_alert_vsan_note as A                            # noqa: E402
import test_metric_named_638 as M                           # noqa: E402
import test_slowdown as S                                   # noqa: E402

# What an escaped exception looks like to the caller: the MCP layer answers "Error calling tool '…': <str(exc)>".
PYTHON_SAID = ("Error calling tool", "too large to convert", "out of range for platform", "Exceeds the limit",
               "set_int_max_str_digits", "Traceback")


def ask(tool, args, lean=True, cap=2_800):
    """실제 도구 셋(문 포함)으로 한 번, 159 꼴 인벤토리에. 답의 글 그대로. / One call through the real tools, door and all."""
    lab = S.lab_service(M.MetricLab())
    cfg = Config(api_host="product", api_user="u", api_password="p", max_response_chars=cap, lean_tools=lean)
    mcp = ops_server.build_server(cfg, lab.index, lab.client)

    async def run():
        async with Client(mcp) as c:
            r = await c.call_tool(tool, args, raise_on_error=False)
            return "".join(getattr(x, "text", "") for x in r.content)
    paging.clear()
    slowchart.clear()
    return asyncio.run(run())


def answered(test, text):
    """예외 문구가 아니라 답 꼴(JSON)이어야 한다. / An answer, not an exception's text."""
    for said in PYTHON_SAID:
        test.assertNotIn(said, text)
    return json.loads(text)


class TestALongNumberIsAnsweredNotRaised(unittest.TestCase):
    """O-41 (Q696-3)."""

    def test_a_digit_run_in_the_full_query_argument(self):
        # main: "Error calling tool 'ops_query': Exceeds the limit (4300 digits) for integer string conversion: value has
        # 5000 digits; use sys.set_int_max_str_digits() to increase the limit" -- json.loads raises a plain ValueError there.
        for raw in ("1" * 5000, "[" * 3000):
            with self.subTest(raw=raw[:3]):
                out = answered(self, ask("ops_query", {"request": "VM 목록", "query": raw}, lean=False))
                self.assertEqual(out.get("error"), "invalid_arguments")
                self.assertLessEqual(wire_len(out), 2_800)
                self.assertNotIn(raw[:200], json.dumps(out))            # the run is not handed back whole

    def test_a_filter_that_is_json_is_read_as_before(self):
        out = answered(self, ask("ops_query", {"request": "VM 목록", "query": '{"name": "sc-fill01"}'}, lean=False))
        self.assertNotEqual(out.get("error"), "invalid_arguments")
        out = answered(self, ask("ops_query", {"request": "VM 목록", "query": "{not json"}, lean=False))
        self.assertEqual(out.get("error"), "invalid_arguments")
        self.assertIn("must be a JSON object", out["detail"])

    def test_a_count_written_onto_a_dot_or_a_hyphen(self):
        # main: OverflowError "int too large to convert to float" (_pick_interval) and "timestamp out of range for
        # platform time_t" (_kst). #712's candidate pattern skips a count after "." or "-" on purpose (names).
        for q in ("esx08 CPU 사용률 0." + "9" * 400 + "분 간격", "esx08 CPU 사용률 -" + "9" * 40 + "분 간격"):
            with self.subTest(q=q[:24]):
                out = answered(self, ask("ops_get_metric", {"name": "esx08", "metric": "CPU 사용률", "request": q}))
                self.assertEqual(out.get("error"), "no_match", out)
                self.assertIn("refusing to fall back to a default period", out["detail"])

    def test_an_onset_no_date_holds(self):
        # main: OverflowError out of slowdown._compare_at -- "N일 전부터" is read by slowdown, not by the period reader.
        for n in ("9" * 19, "9" * 25, "9" * 400):
            with self.subTest(digits=len(n)):
                out = answered(self, ask("ops_get_metric", {"name": "esx08", "metric": "CPU 사용률",
                                                            "request": f"esx08 {n}일 전부터 느려졌어"}))
                self.assertEqual(out.get("error"), "no_match", out)
                self.assertIn("일 전부터' 부분을", out["suggested_reply"])
                self.assertNotIn("9" * 31, out["suggested_reply"])       # the digits are not echoed whole

    def test_an_onset_a_date_holds_is_compared_as_before(self):
        out = answered(self, ask("ops_get_metric", {"name": "esx08", "metric": "CPU 사용률", "request": "esx08 3일 전부터 느려졌어"}))
        self.assertIsNone(out.get("error"), out)
        self.assertIn("esx08.rainbow.lab", out["reply"])

    def test_the_packet_drop_route_reads_the_same_onset(self):
        # main (3,000 digits): no_data for a window starting 10^3000 ms ago, the count written out as a number twice --
        # 3,657 characters under a cap of 2,800 (clip_error cuts texts, not numbers).
        for n in ("9" * 25, "9" * 3000):
            with self.subTest(digits=len(n)):
                out = answered(self, ask("ops_get_metric", {"name": "sc-fill01", "metric": "CPU 사용률",
                                                            "request": f"sc-fill01 {n}일 전부터 패킷 드롭 있어?"}))
                self.assertEqual(out.get("error"), "no_match", out)
                self.assertLessEqual(wire_len(out), 2_800)
        out = answered(self, ask("ops_get_metric", {"name": "sc-fill01", "metric": "CPU 사용률",
                                                    "request": "sc-fill01 3일 전부터 패킷 드롭 있어?"}))
        self.assertNotEqual(out.get("error"), "no_match", out)           # an onset a date holds is still read


class TestAPeriodNotReadIsNotAPeriodNotGiven(unittest.TestCase):
    """리뷰 R806-2: 날짜가 담지 못하는 기간을 None("기간을 말하지 않음")으로만 돌려주니 기본 24시간 표·기간 없는 전체 알림이 나갔다.
    main 은 이 꼴들에서 예외("year -25353 is out of range")였다 -- 예외를 묻지 않은 기간의 답으로 바꾼 셈이다(규칙 1)."""

    N = "9" * 40
    FORMS = (("esx08 CPU 사용률 지난 ９９９９９９９일", "９９９９９９９일"),                 # fullwidth digits
             ("esx08 CPU 사용률 last ９９９９９９９ days", "９９９９９９９"),
             (f"esx08 CPU 사용률 -{N}일 전부터 -{N}일 전까지", "일 전"),
             (f"esx08 CPU 사용률 0.{N}일 전부터 0.{N}일 전까지", "일 전"),
             ("esx08 CPU 사용률 0001-01-01", "0001-01-01"))

    def test_the_metric_tools_say_the_part_they_could_not_read(self):
        for q, part in self.FORMS:
            for tool, args in (("ops_get_metric", {"name": "esx08", "metric": "CPU 사용률", "request": q}),
                               ("ops_query", {"request": q}),
                               ("ops_top_n", {"kind": "VM", "metric": "CPU 사용률", "request": q})):
                with self.subTest(q=q[:30], tool=tool):
                    out = answered(self, ask(tool, args))
                    self.assertEqual(out.get("error"), "no_match", out)
                    self.assertRegex(out["suggested_reply"], rf"'[^']*{part}[^']*' 부분을 ")
                    self.assertNotIn("data", out)                       # no table for a period nobody asked

    def test_the_alert_path_does_not_answer_all_alerts_without_the_period(self):
        for q, part in (("0001-01-01 알림 요약", "0001-01-01"), ("지난 ９９９９９９９일 알림 요약", "９９９９９９９일")):
            with self.subTest(q=q):
                svc = S.lab_service(A.LabClient())
                out = S.run(svc.query(request=q))
                self.assertEqual(out.get("error"), "no_match", out)
                self.assertIn(f"'{part}' 부분을 ", out["suggested_reply"])
                self.assertEqual(svc.client.calls, 0)

    def test_the_routes_ahead_of_the_period_door_say_so_too(self):
        # 느려짐·패킷 드롭은 ops_get_metric 에서 `_unread_time` 보다 먼저다: 30일 탐색·"지난 24시간(기본)" 표로 답했다.
        for q in ("esx08 지난 ９９９９９９９일 느려졌어", "sc-fill01 패킷 드롭 지난 ９９９９９９９일"):
            with self.subTest(q=q):
                out = answered(self, ask("ops_get_metric", {"name": q.split()[0], "metric": "CPU 사용률", "request": q}))
                self.assertEqual(out.get("error"), "no_match", out)
                self.assertIn("'９９９９９９９일' 부분을 ", out["suggested_reply"])

    def test_the_part_quoted_is_the_period_not_the_name(self):
        svc = S.lab_service(M.MetricLab())
        self.assertEqual(svc._off_calendar("esx08 CPU 사용률 지난 ９９９９９９９일"), "９９９９９９９일")
        self.assertEqual(svc._off_calendar("esx08 CPU 사용률 0001-01-01"), "0001-01-01")
        for readable in ("esx08 CPU 사용률", "esx08 CPU 사용률 지난 ７일", "rack-1205-03-12 CPU 사용률", "esx08 CPU 사용률 1969-12-31"):
            self.assertIsNone(svc._off_calendar(readable), readable)

    def test_fullwidth_digits_a_date_holds_read_as_on_main(self):
        for q, days in (("esx08 CPU 사용률 지난 ７일", 7), ("esx08 CPU 사용률 지난 ３０일", 30)):
            with self.subTest(q=q):
                span = S.lab_service(M.MetricLab())._parse_time_range(q, now_ms=1_800_000_000_000)
                self.assertEqual(span[1] - span[0], days * 86_400_000)
                out = answered(self, ask("ops_get_metric", {"name": "esx08", "metric": "CPU 사용률", "request": q}))
                self.assertIsNone(out.get("error"), out)
                self.assertIn("esx08.rainbow.lab CPU 사용률, 기간(period)", out["reply"])


class TestTheNetUnderTheDoor(unittest.TestCase):
    """O-41: 찾지 못한 자리의 OverflowError 도 답 꼴로 -- 다른 예외는 결함이므로 그대로 올라간다."""

    def test_an_overflow_with_a_long_number_in_the_input_says_the_number(self):
        @door.guarded(cap=2_800)
        async def tool(**kwargs):
            return float(10 ** 400)

        with self.assertLogs("product_mcp.door", level="WARNING"):
            # 수로 쓴 숫자 줄일 때만 문장의 수다 -- 혼자 선 숫자 줄은 이름일 수 있다(#767 O-50, test_review_rows_767).
            # Only a run written as a count is the sentence's number; one standing alone may be a name (#767 O-50).
            out = asyncio.run(tool(request="esx08 지난 " + "9" * 30 + "일"))
        self.assertEqual(out["error"], "no_match")
        self.assertIn("숫자가 너무 커서", out["suggested_reply"])
        self.assertIsNot(out, door.NUMBER_TOO_LARGE)                    # a caller that edits its answer edits a copy

    def test_an_overflow_without_one_does_not_blame_the_sentence(self):
        # 리뷰 R806-4: 넘침이 Operations 가 준 값에서 났으면 문장에는 줄일 숫자가 없다 -- "no route" 도 아니다.
        @door.guarded(cap=2_800)
        async def tool(**kwargs):
            return float(10 ** 400)

        for request in ("esx08 CPU 사용률", "esx08 지난 7일 CPU 사용률", "VM 123456789012345 상태"):
            with self.subTest(request=request), self.assertLogs("product_mcp.door", level="WARNING") as logged:
                out = asyncio.run(tool(request=request, top=5))
                self.assertEqual(out["error"], "no_match")
                self.assertNotIn("숫자", out["suggested_reply"])
                self.assertNotIn("no route", out["suggested_reply"])
                self.assertIn("계산하다 수가 계산 범위를 넘어", out["suggested_reply"])
                self.assertTrue(logged.records[0].exc_info)             # the traceback stays in the log

    def test_any_other_exception_stays_loud(self):
        @door.guarded(cap=2_800)
        async def tool(**kwargs):
            return {}["missing"]

        with self.assertRaises(KeyError):
            asyncio.run(tool(request="x"))


class TestAnOverLongNameIsQuotedCut(unittest.TestCase):
    """O-39 (Q699-3) · O-40 (Q696-2): 첫 줄이 이름·낱말을 통째로 되풀이해 성공 답이 상한을 넘었다."""

    LONG = "zq-" + "x" * 1208                                           # the 1,211 characters of the finding

    def test_the_no_such_object_line_fits_every_deployed_cap(self):
        # main: 3,039 characters at each of these caps.
        for cap in (2_800, 1_500, 1_000):
            with self.subTest(cap=cap):
                out = A._ask("알림 보여줘", name=self.LONG, cap=cap)
                self.assertLessEqual(wire_len(out), cap)
                first = out["reply"].splitlines()[0]
                self.assertTrue(first.startswith("'zq-x"), first[:60])
                self.assertIn("…(1,211자)…", first)
                self.assertIn("이름의 객체 0개(no such object in Operations)", first)
                self.assertNotIn("x" * 60, json.dumps(out, ensure_ascii=False))     # `used` is on the wire too

    def test_a_failed_lookup_quotes_it_cut_too(self):
        out = A._ask("알림 보여줘", name=self.LONG, client=A.LabClient(fail="zq-"), cap=1_500)
        first = out["reply"].splitlines()[0]
        self.assertIn("…(1,211자)…", first)
        self.assertIn("이름 확인 실패(object lookup failed)", first)
        self.assertLessEqual(wire_len(out), 1_500)

    def test_a_name_an_object_could_have_is_quoted_whole(self):
        for name in ("no-such-thing", "ks-" + "a" * 77):                # 80 characters: still whole
            with self.subTest(name=name[:16]):
                out = A._ask("알림 보여줘", name=name)
                self.assertTrue(out["reply"].startswith(f"'{name}' 이름의 객체 0개(no such object in Operations)"), out["reply"][:120])
                self.assertEqual(out["used"]["no_object"], [name])

    def test_a_long_word_beside_a_name_is_not_echoed_whole(self):
        # main: 4,262 characters -- "'xxx…' 은(는) 지금 읽은 'esx08' 진행 중 알림 이름에 없어 조건으로 쓰지 않음".
        out = A._ask("esx08 알림 " + "x" * 3700)
        self.assertLessEqual(wire_len(out), 2_800)
        self.assertIn("…(3,700자)…", out["reply"].splitlines()[0])
        self.assertIn("대상(object) 'esx08' 알람 2건", out["reply"].splitlines()[0])   # the answer itself is main's

    def test_a_name_the_vsan_answer_does_not_apply(self):
        # main: 4,766 characters -- the line is added after the table was fitted to the cap.
        def vsan(name):
            return S.run(S.lab_service(A.LabClient()).query(request="vSAN 상태", name=name))
        out = vsan("x" * 3700)
        self.assertLessEqual(wire_len(out), 2_800)
        self.assertIn("…(3,700자)…", out["reply"].splitlines()[0])
        self.assertTrue(vsan("web-zz01")["reply"].startswith("name 'web-zz01' 은 vSAN 클러스터 이름과 맞지 않아 적용하지 않음"))


class TestTheErrorClipMeasuresTheWire(unittest.TestCase):
    """O-38 (Q699-1): 문의 clip_error 는 wire_len(들여쓴 JSON -- MCP 층이 보내는 꼴)으로 잰다. 압축 JSON 으로 재면 행이 많은
    답이 절반으로 재져 상한을 넘은 채 나간다(tools.wire_len 머리말의 사고)."""

    CAP = 2_800
    # Fits the cap as compact JSON, is over it as sent: the indentation of the nested rows is the difference.
    ANSWER = {"error": "no_match", "detail": "가" * 2000, "rows": [[1, 2]] * 40}

    def test_the_stand_in_is_between_the_two_rulers(self):
        self.assertLessEqual(len(json.dumps(self.ANSWER, ensure_ascii=False)), self.CAP)
        self.assertGreater(wire_len(self.ANSWER), self.CAP)

    def test_the_door_cuts_what_only_the_wire_ruler_finds_over(self):
        @door.guarded(cap=self.CAP)
        async def tool(**kwargs):
            return self.ANSWER

        out = asyncio.run(tool(request="x"))
        self.assertIsNot(out, self.ANSWER)
        self.assertLessEqual(wire_len(out), self.CAP)
        self.assertIn("자 줄임)…", out["detail"])
        self.assertEqual(out["rows"], self.ANSWER["rows"])              # only the long text is cut

    def test_both_tool_sets_hand_the_door_their_cap(self):
        # The cap comes from the configuration at registration: an error answer over 1,000 is cut on either tool set.
        for lean in (True, False):
            with self.subTest(lean=lean):
                text = ask("ops_get_metric", {"name": "esx08", "request": "esx08", "metric": "가나다 " * 900}, lean=lean, cap=1_000)
                out = json.loads(text)
                self.assertTrue(out.get("error"), out)
                self.assertLessEqual(wire_len(out), 1_000)


if __name__ == "__main__":
    unittest.main()
