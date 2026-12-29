"""The fleet's main issues from three products: Operations' ACTIVE alerts, the week's log patterns
and vCenter's triggered alarms, merged in the gateway (issues.py; issue #114, 2026-10-29).

"현재 VCF 인프라 주요 이슈를 정리해봐" reached ops_query alone. The real products answer here, as in
test_incident.py: vcenter_mcp's ToolService on the demo SDK shapes, product_mcp's on the fix-1026
Operations fake and logs_mcp's on the logs tests' store with a week of lines -- mounted as plain
tools behind the gateway's middleware, so the sentences the gateway sends each product are the ones
their routing really answers. Tests may import product code; gateway src does not.
"""
from __future__ import annotations

import gc
import time
import json
import os
import re
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first (#659 G-33, R677-2)
from _clock import still  # noqa: E402 - the clock out of two answers compared
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_incident as TI                                                        # noqa: E402

from brcm_mcp import issues                                                       # noqa: E402
from brcm_mcp.handover import asks_for_issues, issues_pick, issues_with_action, pre_route           # noqa: E402

VC_DEMO, OPS_T, TL = TI.VC_DEMO, TI.OPS_T, TI.TL
INCIDENT_LOGS = TI.logs_client            # the incident lab's store (its alerts), before Lab patches the name
MOUNTED = TI.MOUNTED
ESX11 = TI.ESX11
THE_SENTENCE = "현재 VCF 인프라 주요 이슈를 정리해봐"
DAY = 24 * 60


def logs_client():
    """A week of lines: esx08's Xid 79 twice this week (once the week before: 2x), esx11's six
    remote-syslog failures two days ago, and esx11's vpxa line; the Operations alerts of the incident lab."""
    line = TL.line
    lines = list(TL.LINES)
    lines += [line(ESX11, "vobd: [esx.problem.vmsyslogd.remote.failure] Remote logging host SSL://ks-logs:1514 "
                          "has become unreachable", 2 * DAY + k) for k in range(6)]
    lines += [line(ESX11, "vpxa[2100]: [Originator@6876 sub=vpxaHalCnxHostagent] Lost connection to vCenter "
                          "server, retrying heartbeat", 3 * DAY)]
    lines += [line("esx08.rainbow.lab", "vmkernel: NVRM: Xid (PCI:0000:3b:00): 79, GPU has fallen off the bus.", 10 * DAY)]
    return TL.FakeClient(lines=lines, alerts=INCIDENT_LOGS().alerts)


class Lab(TI.Lab):
    """test_incident's lab with the week's log store."""

    def __init__(self, **kw):
        with mock.patch.object(TI, "logs_client", logs_client):
            super().__init__(**kw)


def ask(tool="ops_query", request=THE_SENTENCE, **kw):
    return Lab(**kw).ask(tool, request)


class TestTheAdminsSentence(unittest.TestCase):
    """The 159 sentence from ops_query or logs_query: four sections, the names seen twice first."""

    def setUp(self):
        self._env = {k: os.environ.get(k) for k in ("LOGS_MAX_RESPONSE_CHARS", "BRCM_ISSUES_CHARS", "BRCM_ISSUES")}
        os.environ["LOGS_MAX_RESPONSE_CHARS"] = "2800"
        os.environ.pop("BRCM_ISSUES_CHARS", None)
        os.environ.pop("BRCM_ISSUES", None)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_four_sections_from_the_three_products(self):
        lab = Lab()
        out = lab.ask("ops_query", THE_SENTENCE)
        reply = out["reply"]
        self.assertEqual(out["used"]["source"], "gateway-issues")
        self.assertEqual(out["used"]["period"], "지난 7일")
        read = out["used"]["read"]
        self.assertEqual({read[k] for k in ("ops_objects", "ops_alerts", "logs_week", "vcenter_alarms")}, {"ok"})
        for head in ("1. 진행 중 알림(Operations)", "2. 지난 7일 로그(Logs)", "3. vCenter 알람(트리거됨)", "4. 겹치는 대상"):
            self.assertIn(head, reply)
        # Operations: today's tiered list, head and CRITICAL rows as Operations wrote them.
        self.assertIn("알림(Alerts) 진행 중(ACTIVE) 10건 -- CRITICAL 3, IMMEDIATE 3, WARNING 4. CRITICAL 3건 중 3건 표시", reply)
        self.assertIn("IMMEDIATE 3건, WARNING 4건은 '나머지 보여줘' 로", reply)
        self.assertIn("| Host has lost connection to vCenter Server | esx11.rainbow.lab | CRITICAL | ACTIVE |", reply)   # 대상(Object) column, 11-02
        self.assertNotIn("| Host has lost redundant uplinks |", reply)          # IMMEDIATE: counted, not listed
        # Logs: the week's candidates against the week before, the pattern table with the topic counts.
        self.assertIn("- 오류 후보 13줄(전체 14줄), 알려진 패턴 6종; 직전 기간 1건 대비 13배 (", reply)
        self.assertIn("| 패턴 | 건수 | 직전 기간(주제 기준) | 호스트 | 마지막 발생 |", reply)
        self.assertIn("| GPU 가 PCIe 버스에서 떨어짐(Xid 79) | 2 | 2배 (직전 1) | esx08 |", reply)
        self.assertIn("| 원격 syslog 전송 끊김(Logs 로 못 보냄) | 6 | - | esx11 |", reply)   # no topic: not counted
        self.assertIn("| vCenter 와 연결 끊김(Not Responding) | 1 | - | esx11 |", reply)
        self.assertIn("직전 기간 열은 패턴의 주제 낱말이 든 줄 수를 직전 같은 길이 기간과 견준 것(괄호는 그때의 줄 수); '-' 는 세지 않음.", reply)
        # vCenter: its own alarms with the object each fired on.
        self.assertIn("vCenter 에 트리거된 알람 2개", reply)
        self.assertIn("- Host connection and power state -- esx11.rainbow.lab (red", reply)
        # Overlap: esx11 is in all three, esx08 in Operations and the logs.
        self.assertTrue(reply.startswith("VCF 인프라 주요 이슈 -- "), reply.split("\n")[0])
        self.assertIn("가장 먼저 볼 것: esx11.rainbow.lab -- Ops 알림 Host has lost connection to vCenter Server + "
                      "로그 원격 syslog 전송 끊김(Logs 로 못 보냄) + vCenter 알람 Host connection and power state.", reply)
        self.assertIn("- esx08.rainbow.lab: Ops 알림 Host has lost redundant uplinks + 로그 GPU 가 PCIe 버스에서 떨어짐(Xid 79)", reply)
        # The charts did not fit beside four sections at 2,800: each is a chip after the answer's own. The
        # 대상(Object) column (11-02) cost the "왜 문제야?" chip at the cap (chart chips outrank product chips, #170); the head line's
        # English glosses "(next page: lower levels)" and "(higher levels)" went on 11-04 (#236) and gave that room back.
        self.assertEqual(out["next"], ["GPU 가 PCIe 버스에서 떨어짐(Xid 79) 로그 보여줘", "esx11.rainbow.lab 왜 문제야?", "나머지 보여줘",
                                       "알림 심각도 원형 그래프로 그려줘", "진행 중 알림 간트 차트로 그려줘", "지난 7일 로그 패턴 간트 차트로 그려줘"])
        self.assertNotIn("```mermaid", reply)
        self.assertIn("print `reply` as is", out["note"])
        self.assertLessEqual(issues.wire_len(out), 2800)

    def test_the_calls_each_product_got_are_its_own_routes_and_at_most_twelve(self):
        lab = Lab()
        lab.ask("logs_query", THE_SENTENCE)
        calls = lab.calls
        self.assertLessEqual(len(calls), issues.MAX_CALLS)
        self.assertEqual(calls[:0], [])
        ops = [c for c in calls if c[0] == "ops_query"]
        # The password question (12-16) beside the by-object read, the tiered list last (its "나머지 보여줘").
        self.assertEqual(ops[-1], ("ops_query", "현재 인프라 주요 이슈", ""))
        self.assertEqual(sorted(ops[:-1]), sorted([("ops_query", "진행 중 알림 대상별로 보여줘", ""),
                                                   ("ops_query", issues.PASSWORD_REQUEST, "")]))
        self.assertIn(("vcenter_query", "vCenter 트리거된 알람 보여줘", ""), calls)
        logs = [c[1] for c in calls if c[0] == "logs_query"]
        self.assertEqual(logs[0], "지난 7일 오류 로그 보여줘")
        # One topic question per pattern Logs knows a topic for, the week's window kept.
        self.assertIn("지난 7일 GPU 가 PCIe 버스에서 떨어짐(Xid 79) 로그", logs)
        self.assertIn("지난 7일 물리 NIC 링크 다운 / 업링크 이중화 손실 로그", logs)
        self.assertNotIn("지난 7일 원격 syslog 전송 끊김(Logs 로 못 보냄) 로그", logs)
        self.assertLessEqual(len(logs), 1 + issues.PATTERN_CALLS)

    def test_korean_table_labels_keep_the_alarm_names(self):
        # 159 runs VC_TABLE_LABELS=ko: vCenter's alarm table came with "알람 | entity | 상태 | 시각" headers and
        # the 10-29 run listed every alarm as "  --  esx10-holodeck-911b ()".
        lab = Lab()
        lab.vc_svc.config.table_labels = True
        reply = lab.ask("ops_query", THE_SENTENCE)["reply"]
        self.assertIn("- Host connection and power state -- esx11.rainbow.lab (red", reply)
        self.assertIn("vCenter 알람 Host connection and power state", reply)
        self.assertNotIn("  --  ", reply)

    def test_the_same_answer_from_vcenter_and_logs_incident(self):
        for tool in ("vcenter_query", "logs_incident", "logs_query"):
            with self.subTest(tool=tool):
                out = Lab().ask(tool, THE_SENTENCE)
                self.assertEqual(out["used"]["source"], "gateway-issues")

    def test_a_period_in_the_sentence_moves_the_logs_window(self):
        # The lab's lines sit minutes before "now": for a few hours after midnight KST they fall on
        # "어제", and the zero-line assertions below are not this test's subject then (CI, 2026-10-30 00:05).
        import datetime as _dt
        from logs_mcp.timewin import KST as _KST
        today = _dt.datetime.now(_KST).date()
        stamps = [ln["msgContent"]["logTimestamp"] for ln in logs_client().lines]
        if any(_dt.datetime.fromtimestamp(t / 1000, _KST).date() < today for t in stamps
               if _dt.datetime.fromtimestamp(t / 1000, _KST).date() >= today - _dt.timedelta(days=1)):
            self.skipTest("fixture lines fall on yesterday around midnight KST")
        lab = Lab()
        out = lab.ask("ops_query", "어제 인프라에 이상 있는지 점검해줘")
        self.assertEqual(out["used"]["period"], "어제")
        self.assertIn("2. 어제 로그(Logs)", out["reply"])
        self.assertIn(("logs_query", "어제 오류 로그 보여줘", ""), lab.calls)
        self.assertIn("- 오류 후보 0줄(전체 0줄), 알려진 패턴 0종 (받은 로그 0줄 = 판단할 로그 없음", out["reply"])   # QA F6: whole, once
        # "어제" is a window of the real clock, not of the fixture (the literal "10-28 ~ 10-29" failed on 10-30).
        y = today - _dt.timedelta(days=1)
        self.assertEqual(out["reply"].count(f"{y:%m-%d} 00:00 ~ {today:%m-%d} 00:00"), 1)
        self.assertEqual(out["next"][0], "어제 오류 로그 보여줘")                                      # QA F3: no topic asked
        # Operations' tiered list whatever the period says (QA F1): sent as written, "지난 3일 문제 정리해봐"
        # was no_match and "어제 인프라 이슈 정리" yesterday's period list, and the section said 조회 실패.
        for q in ("지난 3일 문제 정리해봐", "어제 인프라 이슈 정리", "어젯밤 2시~3시 사이 문제 있었어?"):
            with self.subTest(q=q):
                lab = Lab()
                out = lab.ask("ops_query", q)
                self.assertEqual(out["used"]["source"], "gateway-issues", out)
                self.assertIn("CRITICAL 3건 중 3건 표시", out["reply"])
                self.assertIn(("ops_query", "현재 인프라 주요 이슈", ""), lab.calls)
                own = [c for c in out["next"] if "차트" not in c and "그래프" not in c]
                self.assertEqual(own[-1], "나머지 보여줘")                     # the chart chips come after the answer's own
        self.assertEqual(out["used"]["period"], "어젯밤 2시~3시 사이")
        self.assertIn(("logs_query", "어젯밤 2시~3시 사이 오류 로그 보여줘", ""), lab.calls)   # the clock range is Logs' to parse
        # "어젯밤 2시~3시" is the latest 2~3 window that has started: today's from 02:00 KST on, else
        # yesterday's (CI at 00:5x KST on 10-31 expected today's; at 02:2x Logs rightly gave today's).
        night = today if _dt.datetime.now(_KST).hour >= 2 else today - _dt.timedelta(days=1)
        # While that hour runs its end is now (the same assertion failed at 02:01 on 12-27).
        now = _dt.datetime.now(_KST)
        ends = [f"{now - _dt.timedelta(minutes=n):%H:%M}" for n in (0, 1, 2)] if now.hour == 2 else ["03:00"]
        self.assertTrue(any(f"{night:%m-%d} 02:00 ~ {night:%m-%d} {end}" in out["reply"] for end in ends), out["reply"][:600])

    def test_the_rest_after_the_answer_opens_operations_next_level(self):
        lab = Lab()
        lab.ask("ops_query", THE_SENTENCE)
        second = lab.ask("logs_query", "나머지 보여줘")        # whichever tool the model picks
        self.assertTrue(str(second.get("reply", "")).startswith("알림(Alerts) 이어서(continued): IMMEDIATE 3건 중"), second)

    def test_what_the_model_sees_is_the_reply_text(self):
        from brcm_mcp.plain import plain_text
        text = plain_text(Lab().ask("ops_query", THE_SENTENCE))
        self.assertTrue(text.startswith("VCF 인프라 주요 이슈"))
        self.assertIn("이어서 물어볼 만한 것:", text)


class TestOneProductFails(unittest.TestCase):
    """CLAUDE.md rule 3: a product that is down, slow or not mounted is a line in its section."""

    def setUp(self):
        self._timeout, self._budget = issues.CALL_TIMEOUT, issues.TOTAL_BUDGET
        # 2 s, not 0.3: the hanging fake sleeps 30 s, so this still tells "hung" from "answered", and the products that
        # do answer were late past 0.3 s on a loaded runner -- test_vcenter_down failed now and then (#659 G-29).
        issues.CALL_TIMEOUT = 2.0
        os.environ.pop("BRCM_ISSUES", None)

    def tearDown(self):
        issues.CALL_TIMEOUT, issues.TOTAL_BUDGET = self._timeout, self._budget

    def test_vcenter_down(self):
        out = ask(vc="down")
        self.assertEqual(out["used"]["read"]["vcenter_alarms"], "failed")
        self.assertIn("- vCenter 가 조회가 실패해 읽지 못함.", out["reply"])
        self.assertIn("CRITICAL 3건 중 3건 표시", out["reply"])
        self.assertIn("가장 먼저 볼 것: esx11.rainbow.lab -- Ops 알림", out["reply"])      # two sources still agree

    def test_operations_hangs(self):
        out = ask(ops="hang")
        self.assertEqual(out["used"]["read"]["ops_objects"], "timeout")
        self.assertIn("- Operations 가 제때 답하지 않아 읽지 못함.", out["reply"])
        self.assertIn("| GPU 가 PCIe 버스에서 떨어짐(Xid 79) | 2 |", out["reply"])
        self.assertIn("- esx11.rainbow.lab: 로그 원격 syslog 전송 끊김(Logs 로 못 보냄) + vCenter 알람", out["reply"])
        self.assertNotIn("나머지 보여줘", out["next"])                 # no list to page (QA F1/F6)

    def test_logs_down(self):
        out = ask(logs="down")
        self.assertEqual(out["used"]["read"]["logs_week"], "failed")
        self.assertIn("- Logs 가 조회가 실패해 읽지 못함.", out["reply"])
        self.assertNotIn("logs_topic", json.dumps(out["used"]["read"]))
        # The answer sat at 2,797 of 2,800 with both Operations charts drawn; the frame under each chart (blank line,
        # 읽는 법 line, the init line that sizes it) now pushes the gantt out to its chip.
        self.assertEqual(out["next"], ["esx11.rainbow.lab 왜 문제야?", "나머지 보여줘", "진행 중 알림 간트 차트로 그려줘"])
        self.assertEqual(out["reply"].count("```mermaid"), 1)

    def test_operations_down_drops_the_paging_chip(self):
        # "나머지 보여줘" pages the list Operations answered last; with no such answer the chip is gone (QA F1/F6).
        out = ask(ops="down")
        self.assertNotIn("나머지 보여줘", out["next"])
        out = ask(mounted=("vcenter", "logs"))
        self.assertNotIn("나머지 보여줘", out["next"])
        self.assertIn("- Operations 가 이 MCP 에 연결되어 있지 않아 읽지 못함.", out["reply"])

    def test_logs_not_mounted(self):
        out = ask(mounted=("vcenter", "ops"))
        self.assertIn("- Logs 가 이 MCP 에 연결되어 있지 않아 읽지 못함.", out["reply"])
        self.assertNotIn("logs_week", out["used"]["read"])

    def test_one_product_alone_keeps_todays_answer(self):
        out = ask(mounted=("ops",))
        self.assertNotEqual((out.get("used") or {}).get("source"), "gateway-issues")
        self.assertTrue(str(out.get("reply", "")).startswith("알림(Alerts) 진행 중(ACTIVE) 10건"), out)

    def test_the_budget_runs_out_and_the_answer_is_partial(self):
        # vCenter must answer inside the 0.5 s budget, and one gen2 collection after a heavy module (test_gateway leaves
        # ~5M objects) held the interpreter 0.4-3.4 s, so vCenter timed out with Operations and the section said nothing
        # was read (#1096 QA). The collector is off only while the answer is built; what is tested -- a product past
        # the budget is a line, the others still answer -- does not depend on it.
        if gc.isenabled():
            gc.disable()
            self.addCleanup(gc.enable)
        issues.CALL_TIMEOUT = 5.0
        issues.TOTAL_BUDGET = 0.5
        started = time.monotonic()
        out = ask(ops="hang")
        # The budget, not CALL_TIMEOUT, must end the wait: with the budget ignored, the 5 s call timeout still turned
        # Operations into "timeout" and every assertion below held (#1099 QA F1: 5-10.9 s vs 1.3 s with the budget).
        self.assertLess(time.monotonic() - started, 4.0)
        self.assertEqual(out["used"]["read"]["ops_objects"], "timeout")
        self.assertIn("읽지 못함", out["reply"])
        self.assertIn("vCenter 에 트리거된 알람 2개", out["reply"])

    def test_a_merge_crash_leaves_the_chosen_tool_to_answer(self):
        lab = Lab()
        with mock.patch.object(issues, "run", side_effect=RuntimeError("boom")):
            out = lab.ask("ops_query", THE_SENTENCE)
        self.assertTrue(str(out.get("reply", "")).startswith("알림(Alerts) 진행 중(ACTIVE) 10건"), out)


class TestNothingRead(unittest.TestCase):
    def test_the_first_line_does_not_say_it_was_read(self):
        lab = Lab(vc="down", ops="down", logs="down")
        first = lab.ask("ops_query", "현재 인프라 주요 이슈 정리해줘")["reply"].split("\n")[0]
        self.assertEqual(first, "VCF 인프라 주요 이슈 -- Operations·Logs·vCenter 를 모두 읽지 못해, 지금 이슈가 있는지 알 수 없습니다.")
        self.assertIn("한 번에 읽은 답입니다", Lab(vc="down", logs="down").ask("ops_query", "현재 인프라 주요 이슈 정리해줘")["reply"].split("\n")[0])


class TestTheTopicCounts(unittest.TestCase):
    """The 직전 기간 column (QA F4, F5): topics wider than their pattern are not counted, at most
    BRCM_ISSUES_TOPICS topic questions are asked, and the chip ranks the asked patterns by count."""

    def test_a_broad_topic_is_not_asked(self):
        for title, label in (("관리 에이전트(hostd/vpxa) 이상", "hostd"), ("vSAN 디스크 장애", "vSAN"),
                             ("메모리 부족으로 프로세스 강제 종료(OOM)", "메모리 부족(OOM)"), ("드라이브 장애·예측 경고(PFA)", "디스크·드라이브")):
            with self.subTest(title=title):
                from brcm_mcp.backends import logs_topic_label
                self.assertEqual(logs_topic_label(title), label)
                self.assertIn(label, issues.BROAD_TOPICS)
        self.assertNotIn("GPU", issues.BROAD_TOPICS)

    def test_at_most_the_configured_topics_are_asked(self):
        lab = Lab()
        with mock.patch.object(issues, "PATTERN_CALLS", 1):
            out = lab.ask("ops_query", THE_SENTENCE)
        topics = [c for c in lab.calls if c[0] == "logs_query" and c[1] != "지난 7일 오류 로그 보여줘"]
        self.assertEqual(topics, [("logs_query", "지난 7일 GPU 가 PCIe 버스에서 떨어짐(Xid 79) 로그", "")])
        self.assertIn("| 물리 NIC 링크 다운 / 업링크 이중화 손실 | 1 | - |", out["reply"])
        self.assertEqual(out["next"][0], "GPU 가 PCIe 버스에서 떨어짐(Xid 79) 로그 보여줘")
        self.assertEqual(issues.PATTERN_CALLS, 4)                      # the default (QA F5)

    def test_the_chip_is_the_biggest_asked_pattern_by_count(self):
        logs = {"patterns": [{"pattern": "A", "count": 9}, {"pattern": "B", "count": 3}, {"pattern": "C", "count": 5}]}
        topics = {"B": {"baseline": {"now": 3, "before": 0, "mult": ""}}, "C": {"error": "x"}}   # A not a topic
        self.assertEqual(issues.followups({}, {}, logs, topics, [], "지난 7일")[0], "C 로그 보여줘")
        self.assertEqual(issues.followups({}, {}, logs, {}, [], "지난 3일"), ["지난 3일 오류 로그 보여줘"])

    def test_ties_go_critical_then_red_alarm(self):
        ops_objects = {"rows": [{"object": "b.lab", "active": 1, "top": "warn"}, {"object": "c.lab", "active": 1, "top": "crit"}]}
        logs = {"patterns": [{"pattern": "P", "hosts": "a, b, c"}]}
        alarms = {"rows": [{"alarm": "X", "entity": "a.lab", "status": "red"}]}
        found = issues.overlaps(ops_objects, logs, alarms, {"crit"})
        self.assertEqual([e["name"] for e in found], ["c.lab", "a.lab", "b.lab"])


class TestThePeriodSaid(unittest.TestCase):
    """The words of time the summary was not cut by are said (#1195): "월요일 9시" was the last seven days without a word."""

    def test_what_is_not_applied(self):
        for q, period, words in (("월요일 9시 주요 이슈 정리해줘", "지난 7일", "월요일 9시"), ("월요일 18시까지 주요 이슈 정리해줘", "지난 7일", "월요일 18시까지"),
                                 ("평일 9시부터 18시까지 주요 이슈", "지난 7일", "평일 9시부터 18시까지"), ("Monday 9 to 18 주요 이슈", "지난 7일", "Monday 9 to 18"),
                                 ("어제 9시~10시 EST 주요 이슈", "어제 9시~10시", "EST"), ("12월 20일 주요 이슈", "지난 7일", "12월 20일"), ("이번 주 주요 이슈", "지난 7일", "이번 주"),
                                 ("어제 새벽 빼고 어제 주요 이슈", "어제", "새벽 빼고"), ("어제 9시~18시 빼고 어제 주요 이슈", "어제", "9시~18시 빼고"),
                                 ("어제 말고 주요 이슈", "지난 7일", "어제 말고"), ("어제 빼고 지난 3일 주요 이슈", "지난 3일", "어제 빼고")):
            with self.subTest(sentence=q):
                self.assertEqual(issues.not_applied(q, period), f" 문장의 '{words}' 은(는) 기간으로 적용하지 않았습니다.")

    def test_the_part_of_a_day_is_said_not_to_be_read(self):
        for q, words in (("어제 업무 시간 주요 이슈 정리해줘", "업무 시간"), ("어제 야간 주요 이슈 정리해줘", "야간")):
            lab = Lab()
            out = lab.ask("ops_query", q)
            self.assertIn(("logs_query", "어제 오류 로그 보여줘", ""), lab.calls)
            self.assertIn(f"문장의 '{words}' 은(는) 기간으로 적용하지 않았습니다", out["reply"].split("\n")[0])
        for q in ("야간 배치 관련 주요 이슈", "야간 점검 주요 이슈", "어제 업무 시간 대비 오늘 주요 이슈"):
            self.assertNotRegex(issues.not_applied(q, issues.period_of(q)), "야간|업무")

    def test_what_is(self):
        for q in ("주요 이슈 정리해줘", "현재 인프라 주요 이슈 정리해줘", "어제 주요 이슈", "지난 3일 주요 이슈", "어제 9시~10시 주요 이슈", "월요일 9시부터 18시까지 주요 이슈", "어제 주요 이슈 9시부터 18시까지", "9시부터 18시까지 주요 이슈", "매일 9시~18시 주요 이슈", "주요 이슈 5개 정리해줘",
                  "금요일까지 보고할 어제 주요 이슈 정리해줘", "오후 3시 회의인데 주요 이슈 정리해줘", "last 3 days main issues", "ks-m01 주요 이슈", "어제 말고 오늘 주요 이슈"):
            with self.subTest(sentence=q):
                self.assertEqual(issues.not_applied(q, issues.period_of(q)), "")

    def test_minutes_of_something_else(self):
        """"배포 시간 30분 전 주요 이슈" was told that its "30분" was not applied as a period."""
        for q in ("배포 시간 30분 전 주요 이슈", "응답 시간 30분 넘는 이슈 주요 이슈", "재부팅 시간 5분 걸린 호스트 주요 이슈", "재부팅한 시간 5분 전 주요 이슈"):
            self.assertEqual(issues.not_applied(q, issues.period_of(q)), "", q)
        for said in ("어제 9시부터 1시간 30분", "어제 9시부터 1 시간 30분"):
            self.assertEqual(issues.not_applied(f"{said} 말고 주요 이슈", "지난 7일"), f" 문장의 '{said} 말고' 은(는) 기간으로 적용하지 않았습니다.")

    def test_a_length_with_a_word_that_moves_it(self):
        """What follows that length is not in it: taken alone, "어제 9시부터 2시간 이후" was answered with the two hours themselves."""
        self.assertEqual(issues.period_of("어제 9시부터 2시간 주요 이슈"), "어제 9시부터 2시간")
        for behind in ("이후", "빼고", "말고"):
            self.assertNotEqual(issues.period_of(f"어제 9시부터 2시간 {behind} 주요 이슈"), "어제 9시부터 2시간", behind)

    def test_the_second_of_two(self):
        for q, period in (("3일 전 9시~18시 말고 어제 주요 이슈 정리해줘", "어제"), ("어제 말고 오늘 주요 이슈", "오늘"), ("어제가 아니라 지난 3일 주요 이슈", "지난 3일"), ("어제 빼고 지난 3일 주요 이슈", "지난 3일"),
                          ("어제 로그 말고 주요 이슈", "어제"), ("지난주 주말 빼고 주요 이슈", "지난주"), ("9시~18시 말고 주요 이슈", "9시~18시 말고"), ("어제 업무 시간 말고 주요 이슈", "어제")):
            with self.subTest(sentence=q):
                self.assertEqual(issues.period_of(q), period)

    def test_a_day_set_aside_is_not_the_one_read(self):
        for q in ("어제 말고 주요 이슈", "어제는 말고 주요 이슈 정리해줘", "어제 빼고 주요 이슈", "월요일 말고 주요 이슈", "지난주 말고 주요 이슈", "어제 9시~18시 말고 주요 이슈", "주요 이슈 정리해줘 어제 말고"):
            with self.subTest(sentence=q):
                self.assertEqual(issues.period_of(q), issues.DEFAULT_PERIOD)
        lab = Lab()
        first = lab.ask("ops_query", "어제 말고 주요 이슈 정리해줘")["reply"].split("\n")[0]
        self.assertIn(("logs_query", "지난 7일 오류 로그 보여줘", ""), lab.calls)
        self.assertIn("문장의 '어제 말고' 은(는) 기간으로 적용하지 않았습니다", first)

    def test_a_stretch_set_aside_is_set_aside_whole(self):
        """#1226 sets a period aside by its words, #1227 reads longer ones ("다음 날 9시까지", "1시간 30분 동안"): of those the first half alone was set aside,
        and "어제 18시부터 다음 날 9시까지 말고 주요 이슈" read from yesterday's 18:00 on, the very hours not asked for."""
        for said in ("어제 18시부터 다음 날 9시까지", "18시부터 다음 날 9시까지", "그제 9시부터 익일 18시까지", "월요일 9시부터 다음 날 오후 6시까지", "어제 9시부터 2시간", "어제 9시부터 1시간 30분 동안", "어제 14:30부터 30분간", "어제 9시부터 지금까지"):
            for aside in ("말고", "빼고", "제외하고"):
                q = f"{said} {aside} 주요 이슈 정리해줘"
                self.assertEqual(issues.period_of(q), issues.DEFAULT_PERIOD, q)
                self.assertEqual(issues.not_applied(q, issues.DEFAULT_PERIOD), f" 문장의 '{said} {aside}' 은(는) 기간으로 적용하지 않았습니다.")
                for other in ("오늘", "지난 3일", "어제 18시부터 다음 날 9시까지", "어제 9시부터 2시간", "월요일 9시부터 18시까지"):
                    if other != said:
                        self.assertEqual(issues.period_of(f"{said} {aside} {other} 주요 이슈 정리해줘"), other, (said, aside, other))
        for aside in ("월요일", "3일 전 9시~18시", "지난주", "오늘"):
            for said in ("어제 18시부터 다음 날 9시까지", "그제 9시부터 다음 날 18시까지", "어제 9시부터 2시간", "어제 14:30부터 30분간", "12월 21일 9시부터 2시간"):
                for q in (f"{aside} 말고 {said} 주요 이슈 정리해줘", f"{said} 주요 이슈 정리해줘 {aside} 말고"):
                    self.assertEqual(issues.period_of(q), said, q)

    def test_what_is_read_now_is_not_said_to_be_left_out(self):
        for said in ("어제 18시부터 다음 날 9시까지", "18시부터 다음 날 9시까지", "월요일 9시부터 다음 날 18시까지", "월요일 9시부터 18시까지", "어제 9시부터 2시간", "어제 9시부터 1시간 30분 동안", "어제 14:30부터 30분간", "어제 9시부터 지금까지"):
            q = f"{said} 주요 이슈 정리해줘"
            self.assertEqual((issues.period_of(q), issues.not_applied(q, issues.period_of(q))), (said, ""), q)
        for q, period, left in (("어제 9시부터 2시간 EST 주요 이슈", "어제 9시부터 2시간", "EST"), ("매일 9시부터 지금까지 주요 이슈", "지난 7일", "매일 9시부터 지금까지"), ("12/21 18시부터 다음 날 9시까지 주요 이슈", "지난 7일", "12/21 18시부터 다음 날 9시까지"),
                                ("월요일 9시부터 2시간 주요 이슈", "지난 7일", "월요일 9시부터 2시간")):
            self.assertEqual((issues.period_of(q), issues.not_applied(q, period)), (period, f" 문장의 '{left}' 은(는) 기간으로 적용하지 않았습니다."), q)
        for q in ("다음 날 배포 준비용 주요 이슈", "30분 안에 볼 주요 이슈", "지금까지 주요 이슈 정리해줘"):          # words of a stretch, with no stretch
            self.assertEqual(issues.not_applied(q, issues.period_of(q)), "", q)

    def test_the_line_under_the_first_one_stands_under_it(self):
        logs = {"window": "12-25 18:00 ~ 12-25 18:17", "how": "그 시간대", "night_begun": "NIGHT"}
        lines = issues.compose("q", "18시부터 9시까지", {"ops": True, "logs": True, "vcenter": True}, {}, {}, logs, {}, {}, [], aside=" ASIDE").split("\n")
        self.assertTrue(lines[0].endswith(" ASIDE"), lines[:3])
        self.assertIn("NIGHT", lines[1:4])

    def test_spaces_cost_nothing(self):
        for q in ("어제" + " " * 2000 + "업무" + " " * 2000 + "시간 주요 이슈", " " * 2000):
            start = time.monotonic()
            for read in (issues.without_turned_down, issues.period_of, lambda q: issues.not_applied(q, "어제")):
                read(q)
            self.assertLess(time.monotonic() - start, 0.3)

    def test_in_the_first_line(self):
        out = Lab().ask("vcenter_query", "월요일 9시 주요 이슈 정리해줘")
        self.assertIn("한 번에 읽은 답입니다. 문장의 '월요일 9시' 은(는) 기간으로 적용하지 않았습니다.", out["reply"].split("\n")[0])
        self.assertNotIn("적용하지", Lab().ask("vcenter_query", "주요 이슈 정리해줘")["reply"].split("\n")[0])


class TestTheCap(unittest.TestCase):
    """Past the cap: the log table's rows first, then the vCenter alarms, then the log table."""

    def test_a_small_cap_keeps_every_section(self):
        with mock.patch.dict(os.environ, {"LOGS_MAX_RESPONSE_CHARS": "1200"}):
            out = Lab(cap=1200).ask("ops_query", THE_SENTENCE)
        self.assertLessEqual(issues.wire_len(out), 1200)
        for head in ("1. 진행 중 알림(Operations)", "2. 지난 7일 로그(Logs)", "3. vCenter 알람(트리거됨)", "4. 겹치는 대상"):
            self.assertIn(head, out["reply"])

    def test_the_order_rows_then_alarms_then_the_table(self):
        mounted = {"vcenter": True, "ops": True, "logs": True}
        ops = {"head": "알림(Alerts) 진행 중(ACTIVE) 1건 -- CRITICAL 1.", "rows": [], "table": [
            "| 알림(Alert) | 심각도(Criticality) |", "|---|---|", "| vSAN cluster health is red | CRITICAL |"], "total": 1}
        logs = {"head": "", "window": "10-22 17:08 ~ 10-29 17:08", "how": "지난 7일", "total": 100, "candidates": 50,
                "kinds": 6, "baseline": {"now": 50, "before": 5, "mult": "10배", "said": ""}, "capped": False,
                "patterns": [{"pattern": f"패턴 {i}", "severity": "ERROR", "count": 10 - i, "span": "10-28 10:00 ~ 11:00",
                              "hosts": f"esx0{i}"} for i in range(6)]}
        alarms = {"head": "vCenter 에 트리거된 알람 4개", "rows": [
            {"alarm": f"alarm {i}", "entity": f"vm0{i}", "status": "red", "time": ""} for i in range(4)]}

        def shape(limit):
            out = issues.build(THE_SENTENCE, "지난 7일", mounted, ops, {"rows": []}, logs, {}, alarms, {}, limit)
            self.assertLessEqual(issues.wire_len(out), limit, limit)
            r = out["reply"]
            return (r.count("| 패턴 ") - 1 if "| 패턴 |" in r else 0, r.count("  - alarm "), "| vSAN" in r, "next" in out)
        full = issues.build(THE_SENTENCE, "지난 7일", mounted, ops, {"rows": []}, logs, {}, alarms, {}, 10_000)
        self.assertEqual(shape(10_000), (6, 4, True, True))
        shapes = [shape(limit) for limit in range(issues.wire_len(full), 650, -20)]
        # Every step gives up something in the order rows -> alarms -> the table -> Operations' table -> chips.
        order = [(6, 4, True, True), (5, 4, True, True), (3, 4, True, True), (3, 2, True, True), (3, 1, True, True),
                 (0, 1, True, True), (0, 1, False, True), (0, 0, False, True)]
        seen = []
        for sh in shapes:
            if sh[3] and sh not in seen:
                seen.append(sh)
        self.assertEqual(seen, [o for o in order if o in seen])
        self.assertIn((3, 1, True, True), seen)         # the alarms went before the table did
        self.assertIn((0, 1, True, True), seen)         # the table went while an alarm stayed
        self.assertFalse(shapes[-1][3])                 # the chips go last

    def test_at_every_cap_the_sections_shrink_first_and_the_chips_go_once(self):
        with mock.patch.dict(os.environ, {"LOGS_MAX_RESPONSE_CHARS": "2800"}):
            full = TI.cap_ladder(self, issues, Lab(), "ops_query", THE_SENTENCE)
        self.assertEqual(full["next"], ["GPU 가 PCIe 버스에서 떨어짐(Xid 79) 로그 보여줘", "esx11.rainbow.lab 왜 문제야?", "나머지 보여줘"])

    def test_the_cap_env_overrides_the_logs_cap(self):
        with mock.patch.dict(os.environ, {"LOGS_MAX_RESPONSE_CHARS": "2800", "BRCM_ISSUES_CHARS": "1400"}):
            out = Lab().ask("ops_query", THE_SENTENCE)
        self.assertLessEqual(issues.wire_len(out), 1400)


class TestTheSwitch(unittest.TestCase):
    """BRCM_ISSUES=off keeps the shape before this merge: Operations' tiered list alone."""

    def test_off_leaves_the_sentence_with_operations(self):
        with mock.patch.dict(os.environ, {"BRCM_ISSUES": "off"}):
            self.assertEqual(pre_route("ops_query", THE_SENTENCE, {}, None, MOUNTED), [])
            lab = Lab()
            out = lab.ask("ops_query", THE_SENTENCE)
        self.assertTrue(out["reply"].startswith("알림(Alerts) 진행 중(ACTIVE) 10건"), out["reply"])
        self.assertEqual(lab.calls, [("ops_query", THE_SENTENCE, "")])

    def test_on_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BRCM_ISSUES", None)
            self.assertTrue(issues.enabled())
            self.assertEqual(pre_route("ops_query", THE_SENTENCE, {}, None, MOUNTED), [(issues.ROUTE, "issues summary")])


class TestTheRoute(unittest.TestCase):
    """Which sentences the summary takes, and which stay exactly where they were."""

    def setUp(self):
        os.environ.pop("BRCM_ISSUES", None)

    def route(self, tool, q, name=""):
        return pre_route(tool, q, {"name": name} if name else {}, None, MOUNTED)

    def test_the_sentences_that_move(self):
        for tool, q in (("ops_query", THE_SENTENCE), ("logs_query", THE_SENTENCE), ("vcenter_query", THE_SENTENCE),
                        ("logs_incident", "주요 이슈 정리해줘"), ("ops_query", "인프라 주요 이슈 정리"),
                        ("ops_query", "지금 뭐가 문제야?"), ("ops_query", "이상 있는지 봐줘"),
                        ("logs_query", "어제 인프라에 이상한 거 있어?"), ("ops_query", "인프라 상태 점검해줘"),
                        ("ops_query", "하드웨어 문제 있어?"), ("ops_query", "DIMM 문제 있어?"),
                        ("ops_query", "지난 3일 문제 정리해봐"), ("ops_query", "what's wrong with the infrastructure"),
                        # The model's rewrite of the showcase sentence (11-02 rehearsal): an alert word next to the
                        # strong ask is the summary's first section, not a subject of its own.
                        ("ops_query", "현재 VCF 인프라의 주요 이슈와 알람을 정리해줘."),
                        ("ops_query", "주요 이슈와 알림 요약해줘"), ("ops_query", "알림 및 주요 이슈 정리")):
            with self.subTest(q=q, tool=tool):
                self.assertEqual(self.route(tool, q), [(issues.ROUTE, "issues summary")])

    def test_the_sentences_that_stay(self):
        for tool, q, name in (("ops_query", "esx11 무슨 문제야?", ""),                       # a name: the incident analysis
                              ("ops_query", "esx08 상태 점검", ""),
                              ("ops_query", "VCF 인프라 상태 요약", ""),                     # Operations' fleet summary
                              ("ops_query", "알림 보여줘", ""),
                              ("ops_query", "알람 문제 있어?", ""),                        # the weak ask keeps the alert subject
                              # An alert word that is the subject stays Operations' alert answer (QA F1, 11-02).
                              ("ops_query", "warning 알림 이슈 정리", ""), ("ops_query", "어제 알람 주요 이슈 정리해줘", ""),
                              ("ops_query", "알림 심각도별 문제 정리", ""), ("ops_query", "지난 3일 알림 이슈 정리", ""),
                              ("ops_query", "esx08 유지보수 모드 사전 점검", ""),
                              ("ops_query", "업그레이드 사전 점검 항목", ""),
                              ("nsx_query", "NSX 주요 이슈 정리", ""),
                              ("ops_query", "VKS 클러스터 문제 있는지 확인", ""),
                              ("ops_query", "주요 이슈 해결 방법", ""),
                              ("ops_query", "나머지 보여줘", ""),
                              ("ops_query", "VCF 9.1 에서 알려진 이슈가 뭐가 있어?", ""),   # the documents
                              ("ops_query", "데이터스토어 용량 문제 있어?", ""),             # the datastore list (F2)
                              # A subject of its own keeps its route whichever words ask (QA F2).
                              ("ops_query", "GPU 이슈 정리", ""), ("ops_query", "용량 이슈 정리", ""),
                              ("ops_query", "성능 이슈 정리", ""), ("ops_query", "스토리지 이슈 정리", ""),
                              ("ops_query", "ESXi 이슈 정리", ""), ("logs_query", "로그 이슈 정리", ""),
                              ("ops_query", "워크로드 도메인 이슈 정리", ""), ("ops_query", "MGMT 도메인 주요 이슈", ""),
                              ("ops_query", "192.168.201.10 문제 있어?", ""),
                              ("ops_query", "esx08 호스트 이상 있어?", ""),
                              ("logs_query", "GPU 문제 있는지 봐줘", ""),
                              ("logs_incident", THE_SENTENCE, ESX11)):
            with self.subTest(q=q, tool=tool):
                self.assertNotIn(issues.ROUTE, [t for t, _ in self.route(tool, q, name)])
                self.assertFalse(asks_for_issues(tool, q, {"name": name} if name else {}, MOUNTED))

    def test_without_two_products_nothing_moves(self):
        self.assertFalse(asks_for_issues("ops_query", THE_SENTENCE, {}, {"ops_query"}))
        # 159 40-question run (2026-10-29): Operations answered no_match to these.
        for q in ("지금 인프라 상태 어때? 문제되는 거 알려줘", "요즘 우리 인프라에 뭐가 문제야?", "VCF 환경에 이상 있는지 점검해줘"):
            self.assertTrue(asks_for_issues("ops_query", q, {}, MOUNTED), q)
        self.assertFalse(asks_for_issues("ops_query", "esx09 상태 어때?", {}, MOUNTED))
        self.assertTrue(asks_for_issues("ops_query", THE_SENTENCE, {}, {"ops_query", "logs_query"}))


class TestReaders(unittest.TestCase):
    """The product answers are read as data; a shape that is not the expected answer is "읽지 못함"."""

    def test_the_logs_first_line(self):
        got = issues.read_logs_fleet({"ok": True, "reply": (
            "로그(Logs) 전체 호스트(all hosts) 10-22 17:08 ~ 10-29 17:08 KST (지난 7일): 전체 13줄 중 오류 후보 12줄, "
            "알려진 패턴 5종. 최근 7일 12건, 직전 7일 1건(12배).\n\n| 패턴(Pattern) | 심각도(Severity) | 건수(Count) | "
            "처음~마지막(First~Last) | 호스트(Hosts) |\n|---|---|---|---|---|\n| X | ERROR | 6 | 10-27 17:03 ~ 17:08 | esx11, esx08 |")})
        self.assertEqual((got["total"], got["candidates"], got["kinds"]), (13, 12, 5))
        self.assertEqual(got["baseline"], {"now": 12, "before": 1, "mult": "12배", "said": "최근 7일 12건, 직전 7일 1건(12배)"})
        self.assertEqual(got["patterns"][0]["hosts"], "esx11, esx08")
        usual = issues.read_baseline("... 최근 7일 2건. 평소 수준(직전 7일 3건).")
        self.assertEqual((usual["before"], usual.get("usual")), (3, True))
        self.assertEqual(issues.read_baseline("최근 1시간 142건, 직전 1시간 9건(15배)")["mult"], "15배")

    def test_a_topic_answer_that_is_not_a_topic_is_not_a_count(self):
        self.assertIn("error", issues.read_logs_topic({"ok": True, "reply": "로그(Logs) 전체 호스트(all hosts) 10-22 ~ 10-29 KST (지난 7일): 전체 13줄 중 오류 후보 12줄, 알려진 패턴 5종. 최근 7일 12건, 직전 7일 1건(12배)."}))
        self.assertIn("error", issues.read_logs_topic({"ok": True, "reply": "로그 수집 확인(Collection) ..."}))
        got = issues.read_logs_topic({"ok": True, "reply": "로그(Logs) 전체 호스트(all hosts) 주제 GPU(topic; 본문에 Xid 포함) 10-22 ~ 10-29 KST (지난 7일): 이 기간 로그 13줄 중 그 말이 든 줄 2줄, 그중 오류 후보 2줄, 알려진 패턴 1종. 최근 7일 2건, 직전 7일 1건(2배)."})
        self.assertEqual(got["baseline"]["mult"], "2배")

    def test_names_are_matched_by_their_first_label(self):
        found = issues.overlaps({"rows": [{"object": "esx08.rainbow.lab", "active": 1, "top": "A"},
                                          {"object": "esx09.rainbow.lab", "active": 0, "top": "B"}]},
                                {"patterns": [{"pattern": "P", "hosts": "ESX08, esx09 외 2대(+2 more)"}]},
                                {"rows": [{"alarm": "C", "entity": "esx09.rainbow.lab"}]})
        self.assertEqual([(e["name"], sorted(e["sources"])) for e in found],
                         [("esx08.rainbow.lab", ["logs", "ops"]), ("esx09.rainbow.lab", ["logs", "vcenter"])])

    def test_operations_answers_that_are_not_the_list(self):
        self.assertIn("error", issues.read_ops_list({"error": "no_match", "suggested_reply": "x"}))
        self.assertIn("error", issues.read_ops_list({"ok": True, "reply": "클러스터 용량 ..."}))
        self.assertIn("error", issues.read_vc_alarms({"ok": True, "reply": "지금 진행 중 ... 알람 0건입니다.",
                                                       "used": {"op_id": "post_suite_api_api_alerts_query"}}))


class TestTheSampleStaysInTheConclusion(unittest.TestCase):
    """Issue #296 (159 11-05 15:16): Logs read 1,846 of 734,747,290 lines and the model's answer said "알려진 오류
    패턴은 발견되지 않았습니다" -- it had rewritten the head line and the parenthesis "1846줄만 분석" went with it.
    The conclusion line itself now carries the scope, so a copy or a shortening of that one sentence stays true."""

    MOUNTED = {"vcenter": True, "ops": True, "logs": True}
    OPS = {"head": "알림(Alerts) 진행 중(ACTIVE) 1건 -- CRITICAL 1.", "rows": [], "table": [], "total": 1}
    ALARMS = {"head": "vCenter 에 트리거된 알람 0개", "rows": []}

    def logs(self, zero_why: str, capped: bool = False, candidates: int = 42195937):
        return {"head": "", "window": "10-29 15:16 ~ 11-05 15:16", "how": "지난 7일", "total": 734747290,
                "candidates": candidates, "zero_why": zero_why, "kinds": 0,
                "baseline": {"now": -1, "before": 43969813, "mult": "", "said": "", "usual": True},
                "patterns": [], "capped": capped}

    def section(self, logs, terse=False):
        return "\n".join(issues._logs_section("지난 7일", self.MOUNTED, logs, {}, 8, terse))

    ROW = "| 지난 7일 | 전체 734,747,290줄 중 1,846줄 (앞 1000줄과 뒤 1000줄) | 0종 (없음) |"
    HEADER = "| 기간 | 분석한 줄 | 알려진 오류 패턴 |"

    def test_a_sampled_read_is_a_one_row_table_with_the_scope(self):
        out = self.section(self.logs("앞 1000줄과 뒤 1000줄, 1846줄만 분석"))
        self.assertIn(self.HEADER, out)
        self.assertIn("|---|---|---|", out)
        self.assertIn(self.ROW, out)
        self.assertNotIn("- 알려진 오류 패턴 없음.", out)          # the bare sentence is what the model kept

    def test_the_head_line_says_the_sample_as_its_subject_not_in_a_parenthesis(self):
        # #628: the parenthesis after "0종" was what the model left behind. The count now hangs on the sample.
        out = self.section(self.logs("앞 1000줄과 뒤 1000줄, 1846줄만 분석"))
        self.assertIn("- 전체 734,747,290줄 중 분석한 1,846줄(앞 1,000 + 뒤 1,000 표본)에서 알려진 오류 패턴 0종; "
                      "전체 오류 후보 42,195,937줄은 직전 기간 대비 평소 수준(직전 43,969,813건) (10-29 15:16 ~ 11-05 15:16 KST).", out)
        self.assertNotIn("만 분석", out)

    def test_the_terse_shape_leaves_the_count_to_the_table(self):
        # The smallest shape: the row is the claim and has the scope in its cells; the line above keeps only
        # the store's own count, said as the whole's.
        out = self.section(self.logs("앞 1000줄과 뒤 1000줄, 1846줄만 분석"), terse=True)
        self.assertNotIn("만 분석", out)
        self.assertNotIn("0종;", out)
        self.assertIn("- 전체 오류 후보 42,195,937줄은 직전 기간 대비 평소 수준(직전 43,969,813건).", out)
        self.assertIn(self.ROW, out)

    def test_the_wording_without_the_line_count(self):
        out = self.section(self.logs("앞 1000줄과 뒤 1000줄만 분석 -- 창 가운데는 분석하지 않아 그 사이 줄은 보지 않음"))
        self.assertIn("| 지난 7일 | 전체 734,747,290줄 중 앞 1000줄과 뒤 1000줄 | 0종 (없음) |", out)

    def test_a_read_that_was_not_sampled_is_a_table_with_the_total(self):
        out = self.section(self.logs("", candidates=0))
        self.assertIn(self.HEADER, out)
        self.assertIn("| 지난 7일 | 전체 734,747,290줄 | 0종 (없음) |", out)
        self.assertNotIn("- 알려진 오류 패턴 없음.", out)

    def test_the_zero_line_case_is_left_as_it_was(self):
        # Not this issue: no lines were received, said once in the head line (QA F6).
        out = self.section(self.logs("받은 로그 0줄 = 판단할 로그 없음, no logs received", candidates=0))
        self.assertIn("- 받은 로그가 없어 오류 패턴을 판단하지 못함.", out)        # was "- 알려진 오류 패턴 없음.", a verdict on nothing (#1195)
        self.assertNotIn(self.HEADER, out)

    def test_the_whole_reply_carries_the_row(self):
        out = issues.build(THE_SENTENCE, "지난 7일", self.MOUNTED, self.OPS, {"rows": []},
                           self.logs("앞 1000줄과 뒤 1000줄, 1846줄만 분석"), {}, self.ALARMS, {}, 10_000)
        self.assertIn(self.ROW, out["reply"])



# A number with a unit a reader takes as a finding, and the words that say what it is a number of.
_COUNT = re.compile(r"\d\s*(?:종|건|줄)")
_SCOPE = re.compile(r"분석한|표본|전체")


def sentences(text):
    """The pieces a model may copy alone: each line, cut again at "; " and at a sentence's end."""
    out = []
    for ln in text.split("\n"):
        out += [p.strip() for p in re.split(r"(?<=[.;])\s+", ln) if p.strip()]
    return out


def logs_section(reply):
    """The logs section of a merged reply (between its heading and vCenter's)."""
    return reply[reply.index("\n2. "):reply.index("\n3. ")]


def unscoped(text):
    """The sentences that give a count and do not say what it is a count of."""
    return [s for s in sentences(text) if _COUNT.search(s) and not _SCOPE.search(s)]


class SampledLab(Lab):
    """The week's lab with Logs' fetch cap at 5: 13 candidates, so Logs reads the first 5 and the last 5 and
    says so in its own words -- the sentence this gateway reads the sample from (logs service.py _coverage)."""

    def __init__(self, **kw):
        import dataclasses
        real = TL.service

        def capped(*a, **k):
            svc = real(*a, **k)
            svc.config = dataclasses.replace(svc.config, fetch_limit=5)
            return svc
        with mock.patch.object(TL, "service", capped):
            super().__init__(**kw)


class TestEveryCountNamesItsScope(unittest.TestCase):
    """Issue #628 (#296 again, 159 11-14 on the newest instructions): the reply said "(앞 1000줄과 뒤 1000줄, 1775줄만
    분석)" and the agent's answer had neither "줄만 분석" nor "표본" -- it copied "알려진 패턴 N종" and left the
    parenthesis. A sentence the model copies alone must not turn a sample's count into the window's: every
    sentence of the logs section that gives a count (N종, N건, N줄) says in itself whether that is of the lines
    analysed or of the whole."""

    MOUNTED = {"vcenter": True, "ops": True, "logs": True}
    OPS = {"head": "알림(Alerts) 진행 중(ACTIVE) 1건 -- CRITICAL 1.", "rows": [], "table": [
        "| 알림(Alert) | 심각도(Criticality) |", "|---|---|", "| vSAN cluster health is red | CRITICAL |"], "total": 1}
    ALARMS = {"head": "vCenter 에 트리거된 알람 2개", "rows": [
        {"alarm": f"alarm {i}", "entity": f"vm0{i}", "status": "red", "time": ""} for i in range(2)]}
    WITH_COUNT = "앞 1000줄과 뒤 1000줄, 1775줄만 분석"
    NO_COUNT = "앞 1000줄과 뒤 1000줄만 분석"
    AUDIT = ("가져온 줄 대부분인 1900줄이 쿠버네티스 감사 로그(audit)라 제외 -- 실제 오류가 가려졌을 수 있음, 기간을 좁혀(예: 지난 5분) "
             "다시 물어보세요; 관리자: brcm-setup logs-probe 의 audit 항목")

    def fleet(self, why, pats=6, rows=None):
        """Logs' own answer text with `why` in the place _coverage puts it, read by the gateway's reader.
        `rows`: the table's rows when fewer than the `pats` kinds the first line counts."""
        head = ("로그(Logs) 전체 호스트(all hosts) 11-07 15:16 ~ 11-14 15:16 KST (지난 7일): 전체 108270896줄 중 오류 후보 4219593줄"
                + (f"({why})" if why else "") + f", 알려진 패턴 {pats}종. 평소 수준(직전 7일 4396981건)."
                + (" 아래 건수는 분석한 줄 안의 수(counts within the lines read)." if why and pats else ""))
        rows = "".join(f"\n| 패턴 {i} | ERROR | {9 - i} | 11-10 17:03 ~ 11-13 17:08 | esx0{i} |"
                       for i in range(pats if rows is None else rows))
        table = ("\n\n| 패턴(Pattern) | 심각도(Severity) | 건수(Count) | 처음~마지막(First~Last) | 호스트(Hosts) |\n|---|---|---|---|---|"
                 + rows) if pats else ""
        return issues.read_logs_fleet({"ok": True, "reply": head + table})

    def build(self, logs, limit=10_000):
        return issues.build(THE_SENTENCE, "지난 7일", self.MOUNTED, self.OPS, {"rows": []}, logs, {}, self.ALARMS, {}, limit)

    def test_the_reader_takes_the_sample_from_logs_own_words_and_makes_none_up(self):
        self.assertEqual(self.fleet(self.WITH_COUNT)["sample"], {"head": 1000, "tail": 1000, "read": 1775})
        self.assertEqual(self.fleet(self.NO_COUNT)["sample"], {"head": 1000, "tail": 1000, "read": -1})
        self.assertEqual(self.fleet(self.AUDIT)["sample"], {"partial": True, "read": -1})
        self.assertIsNone(self.fleet("")["sample"])
        self.assertIsNone(self.fleet("받은 로그 0줄 = 판단할 로그 없음, no logs received", pats=0)["sample"])

    def test_the_admins_example(self):
        r = logs_section(self.build(self.fleet(self.WITH_COUNT, pats=3))["reply"])
        self.assertIn("- 전체 108,270,896줄 중 분석한 1,775줄(앞 1,000 + 뒤 1,000 표본)에서 알려진 오류 패턴 3종; "
                      "전체 오류 후보 4,219,593줄은 직전 기간 대비 평소 수준(직전 4,396,981건) (11-07 15:16 ~ 11-14 15:16 KST).", r)
        self.assertIn("| 패턴 | 분석한 1,775줄 중 건수 | 직전 기간(주제 기준) | 호스트 | 마지막 발생 |", r)
        self.assertNotIn("만 분석", r)                         # no detached parenthesis left to drop
        self.assertNotIn("표의 건수는 분석한 줄 안의 수", r)        # the header says it now

    def test_a_sampled_read_every_sentence_with_a_count_has_its_scope(self):
        for why in (self.WITH_COUNT, self.NO_COUNT, self.AUDIT):
            for pats in (6, 3, 0):
                logs = self.fleet(why, pats)
                for logs_rows in (8, 3, 0):
                    for terse in (False, True):
                        text = "\n".join(issues._logs_section("지난 7일", self.MOUNTED, logs, {}, logs_rows, terse))
                        with self.subTest(why=why[:12], pats=pats, rows=logs_rows, terse=terse):
                            self.assertEqual(unscoped(text), [], text)
                            self.assertRegex(text, r"분석한|표본")
                            self.assertNotIn("- 알려진 오류 패턴 없음.", text)
        # The number Logs gave is in the answer as "분석한 N줄" (what 159's agent answer is checked for).
        text = "\n".join(issues._logs_section("지난 7일", self.MOUNTED, self.fleet(self.WITH_COUNT), {}, 8, False))
        self.assertRegex(text, r"분석한 \d[\d,]*줄")

    def test_no_size_is_made_up_when_logs_gave_none(self):
        text = "\n".join(issues._logs_section("지난 7일", self.MOUNTED, self.fleet(self.NO_COUNT, 3), {}, 8, False))
        self.assertIn("전체 108,270,896줄 중 분석한 표본(앞 1,000줄 + 뒤 1,000줄)에서 알려진 오류 패턴 3종", text)
        self.assertIn("| 패턴 | 분석한 표본 중 건수 |", text)
        self.assertNotRegex(text, r"분석한 \d")
        text = "\n".join(issues._logs_section("지난 7일", self.MOUNTED, self.fleet(self.AUDIT, 0), {}, 8, False))
        self.assertIn("전체 108,270,896줄 중 일부만 분석한 표본에서 알려진 오류 패턴 0종 (가져온 줄 대부분인 1900줄이", text)
        self.assertIn("| 지난 7일 | 전체 108,270,896줄 중 일부(표본) | 0종 (없음) |", text)   # was "전체 108,270,896줄": all of it
        self.assertNotRegex(text, r"분석한 \d")

    def test_a_read_of_everything_is_worded_as_before(self):
        # Not sampled: the sentences of main, to the letter (the whole section, both shapes, with and without rows).
        logs = self.fleet("", 3)
        self.assertEqual(issues._logs_section("지난 7일", self.MOUNTED, logs, {}, 2, False), [
            "", "2. 지난 7일 로그(Logs)",
            "- 오류 후보 4219593줄(전체 108270896줄), 알려진 패턴 3종; 직전 기간 대비 평소 수준(직전 4396981건) (11-07 15:16 ~ 11-14 15:16 KST).",
            "| 패턴 | 건수 | 직전 기간(주제 기준) | 호스트 | 마지막 발생 |", "|---|---|---|---|---|",
            "| 패턴 0 | 9 | - | esx00 | 11-13 17:08 |", "| 패턴 1 | 8 | - | esx01 | 11-13 17:08 |", "- (패턴 2/3종 표시)",
            "- 직전 기간 열은 패턴의 주제 낱말이 든 줄 수를 직전 같은 길이 기간과 견준 것(괄호는 그때의 줄 수); '-' 는 세지 않음."])
        self.assertEqual(issues._logs_section("지난 7일", self.MOUNTED, logs, {}, 0, True), [
            "", "2. 지난 7일 로그(Logs)",
            "- 오류 후보 4219593줄(전체 108270896줄), 알려진 패턴 3종; 직전 기간 대비 평소 수준(직전 4396981건).",
            "- 패턴: 패턴 0 9건, 패턴 1 8건 외 1종."])
        self.assertEqual(issues._logs_section("지난 7일", self.MOUNTED, self.fleet("", 0), {}, 8, True), [
            "", "2. 지난 7일 로그(Logs)",
            "- 오류 후보 4219593줄(전체 108270896줄), 알려진 패턴 0종; 직전 기간 대비 평소 수준(직전 4396981건).",
            "| 기간 | 분석한 줄 | 알려진 오류 패턴 |", "|---|---|---|", "| 지난 7일 | 전체 108,270,896줄 | 0종 (없음) |"])
        none = self.fleet("받은 로그 0줄 = 판단할 로그 없음, no logs received", 0)
        self.assertEqual(issues._logs_section("지난 7일", self.MOUNTED, none, {}, 8, False)[2:], [
            "- 오류 후보 4219593줄(전체 108270896줄), 알려진 패턴 0종 (받은 로그 0줄 = 판단할 로그 없음, no logs received); "
            "직전 기간 대비 평소 수준(직전 4396981건) (11-07 15:16 ~ 11-14 15:16 KST).", "- 받은 로그가 없어 오류 패턴을 판단하지 못함."])

    def test_at_every_cap_a_count_goes_with_its_scope_or_not_at_all(self):
        # The cap picks a smaller shape; it never cuts one. So at each limit the logs section either gives a count
        # with its scope in the same sentence, or does not give that count -- never the count with the scope cut off.
        for why, pats in ((self.WITH_COUNT, 6), (self.WITH_COUNT, 0), (self.NO_COUNT, 6), (self.AUDIT, 6)):
            logs = self.fleet(why, pats)
            full = self.build(logs)
            seen = set()
            for limit in range(issues.wire_len(full), 400, -7):
                out = self.build(logs, limit)
                section = logs_section(out["reply"])
                seen.add(section)
                with self.subTest(why=why[:12], pats=pats, limit=limit):
                    self.assertEqual(unscoped(section), [], section)
                    self.assertRegex(section, r"분석한|표본")
                    if "알려진 오류 패턴" in section and "| 기간 |" not in section:
                        self.assertRegex(section, r"(?:분석한|표본)[^\n;]*에서 알려진 오류 패턴 \d+종")
            self.assertGreater(len(seen), 1, (why, pats))           # the sweep did pass through the smaller shapes
        for limit in (1000, 1500, 2800):
            self.assertLessEqual(issues.wire_len(self.build(self.fleet(self.WITH_COUNT, 6), limit)), limit)

    def test_what_the_sampled_wording_costs_in_chips_with_logs_real_sample(self):
        # #296 (11-06): a scope table took three chips at 2,800; the sentence form was to cost none. #635 (633-4):
        # that was checked on one hand-written first line. With Logs' real sample of this lab it holds at 1,500 and
        # not at 2,800 -- there the read of everything is already within a few characters of the cap with all its
        # chips, the scope adds about forty, and charts.attach keeps "나머지 보여줘" and the chart chips and lets the
        # other product chips go. The scope is not what gives way: the full shape and every count's scope stay.
        def chips(cap, **how):
            with mock.patch.dict(os.environ, {"LOGS_MAX_RESPONSE_CHARS": str(cap)}):
                return TI.partial_lab(lab=Lab, cap=cap, **how).ask("ops_query", "현재 인프라 주요 이슈 정리해줘")
        for fetch_limit in (5, 10):                   # with a line count, and without one
            with self.subTest(fetch_limit=fetch_limit):
                whole, part = chips(1500), chips(1500, fetch_limit=fetch_limit)
                self.assertEqual(part.get("next"), whole.get("next"))
                self.assertTrue(part.get("next"))
                whole, part = chips(2800), chips(2800, fetch_limit=fetch_limit)
                self.assertLessEqual(issues.wire_len(part), 2800)
                # Why chips go here: the read of everything plus what the scope adds to the logs section does not fit.
                # Measured on the two answers, not on the lab's wording (#659 G-17, review 641-7: "2800 - 30" held only
                # while this lab's sentences kept their length).
                added = len(logs_section(part["reply"])) - len(logs_section(whole["reply"]))
                self.assertGreater(added, 0)
                self.assertGreater(issues.wire_len(whole) + added, 2800)
                kept = part.get("next") or []
                self.assertEqual(kept, [c for c in whole["next"] if c in kept])   # none new, the order kept
                self.assertIn("나머지 보여줘", kept)
                self.assertEqual([c for c in whole["next"] if "그려줘" in c], [c for c in kept if "그려줘" in c])
                section = logs_section(part["reply"])
                self.assertEqual(section.count("\n| ") - 1, 6, section)          # the table whole: its header and six rows
                self.assertEqual(unscoped(section), [], section)
        # The hand-written line of #633, which has the room: no chip lost at either cap.
        for limit in (1500, 2800):
            whole, part = self.build(self.fleet("", 6), limit), self.build(self.fleet(self.WITH_COUNT, 6), limit)
            self.assertEqual(part.get("next"), whole.get("next"), limit)
            self.assertTrue(part.get("next"), limit)

    def test_the_rest_after_the_names_is_counted_from_the_kinds(self):
        # #635 (633-11): Logs' table can hold fewer rows than the kinds its first line counts (its own cap cut it),
        # and "알려진 오류 패턴 6종" stood over "… 외 1종" under two names. The rest is the kinds less the names shown.
        for why, lead in ((self.WITH_COUNT, "분석한 1,775줄 안의 패턴"), ("", "패턴")):
            logs = self.fleet(why, pats=6, rows=3)
            self.assertEqual((logs["kinds"], len(logs["patterns"])), (6, 3))
            self.assertEqual(issues._logs_section("지난 7일", self.MOUNTED, logs, {}, 0, True)[-1],
                             f"- {lead}: 패턴 0 9건, 패턴 1 8건 외 4종.")
            self.assertEqual(issues._logs_section("지난 7일", self.MOUNTED, logs, {}, 0, False)[-1],
                             f"- {lead}: 패턴 0 9건, 패턴 1 8건, 패턴 2 7건 외 3종.")
            one = self.fleet(why, pats=6, rows=1)
            self.assertEqual(issues._logs_section("지난 7일", self.MOUNTED, one, {}, 0, True)[-1], f"- {lead}: 패턴 0 9건 외 5종.")
            # As many rows as kinds: the sentence of before.
            self.assertEqual(issues._logs_section("지난 7일", self.MOUNTED, self.fleet(why, 3), {}, 0, True)[-1],
                             f"- {lead}: 패턴 0 9건, 패턴 1 8건 외 1종.")
            self.assertEqual(issues._logs_section("지난 7일", self.MOUNTED, self.fleet(why, 2), {}, 0, True)[-1],
                             f"- {lead}: 패턴 0 9건, 패턴 1 8건.")

    def test_logs_real_sentence_end_to_end(self):
        # Logs' real code capped (the wording is Logs', not this test's): the question as 159 asks it.
        # 1,000 is under this lab's smallest shape (the read of everything is over it too): the scope holds there as well.
        for cap in (2800, 1500, 1000):
            with mock.patch.dict(os.environ, {"LOGS_MAX_RESPONSE_CHARS": str(cap)}):
                out = SampledLab(cap=cap).ask("ops_query", "현재 인프라 주요 이슈 정리해줘")
            section = logs_section(out["reply"])
            with self.subTest(cap=cap):
                self.assertEqual(out["used"]["source"], "gateway-issues")
                self.assertRegex(section, r"전체 14줄 중 분석한 10줄(?:\(앞 5 \+ 뒤 5 표본\)| 표본)에서 알려진 오류 패턴 \d+종; 전체 오류 후보 13줄")
                self.assertEqual(unscoped(section), [], section)
                self.assertNotIn("만 분석", section)
                if cap >= 1500:
                    self.assertLessEqual(issues.wire_len(out), cap)


def week_and(*more):
    """The week's lines with more lines after them."""
    lines = list(logs_client().lines)
    for extra in more:
        lines += extra
    return lines


def audit_records(text, n=1200):
    """`n` Kubernetes audit records of one Supervisor node, a few milliseconds apart (the first lab's ks-vsp)."""
    return [TL.line("ks-vsp", text, 30 + i * 0.001) for i in range(n)]


def syslog_failures(n):
    """`n` remote-syslog failures over six days and twelve hosts: more error candidates than a small fetch reads."""
    return [TL.line(f"esx{i % 12:02d}.rainbow.lab", "vobd: [esx.problem.vmsyslogd.remote.failure] Remote logging host "
                    f"SSL://ks-logs:1514 has become unreachable #{i}", 10 + (i * 6 * DAY) // n) for i in range(n)]


class TestLogsOwnPartialReads(unittest.TestCase):
    """#635 (the review of #633): three shapes of Logs' first line that a hand-written sentence in a test did not
    have, each made here by Logs' real code and taken through the gateway --

    - no line count: "(앞 10줄과 뒤 10줄만 분석)" (the candidates were no more than the lines read);
    - a fetch filled with audit records: "(가져온 줄 대부분인 N줄이 쿠버네티스 감사 로그(audit)라 제외 -- …)";
    - two parentheses: "(감사 로그(audit)가 많아 timeout 단어를 빼고 다시 검색)(앞 100줄과 뒤 100줄, 200줄만 분석)",
      which the reader took for a line of another shape and passed on whole ("알려진 패턴 5종." with the scope behind it).

    What each test pins is the reading (`sample`), so a change of Logs' wording fails here instead of sending
    the answer back to counts with no scope."""

    Q = "현재 인프라 주요 이슈 정리해줘"

    def ask(self, cap=2800, **how):
        seen, patch = TI.reads_of(issues, "read_logs_fleet")
        with patch, mock.patch.dict(os.environ, {"LOGS_MAX_RESPONSE_CHARS": str(cap)}):
            out = TI.partial_lab(lab=Lab, cap=cap, **how).ask("ops_query", self.Q)
        self.assertEqual(out["used"]["source"], "gateway-issues")
        return out, seen[0]

    def every_count_has_its_scope(self, out, logs, cap):
        section = logs_section(out["reply"])
        self.assertEqual(unscoped(section), [], section)
        self.assertRegex(section, r"(?:분석한|표본)[^\n;]*에서 알려진 오류 패턴 \d+종")
        self.assertNotIn("줄만 분석", section)                     # no parenthesis left behind the count
        self.assertNotIn("..", section)
        first = [ln for ln in section.split("\n") if ln.startswith("- 전체")][0]
        self.assertLessEqual(first.count("직전 기간"), 1, first)     # the baseline once (it was said twice)
        # The numbers are the ones Logs gave: its total, its candidates, its kinds.
        self.assertIn(f"전체 {logs['total']:,}줄 중 ", section)
        self.assertIn(f"전체 오류 후보 {logs['candidates']:,}줄", section)
        self.assertIn(f"알려진 오류 패턴 {logs['kinds']}종", section)
        self.assertIn(f"알려진 패턴 {logs['kinds']}종", logs["head"])
        return section

    def test_a_capped_read_with_no_line_count(self):
        for cap in (2800, 1500, 1000):
            with self.subTest(cap=cap):
                out, logs = self.ask(cap, fetch_limit=10)
                self.assertIn("(앞 10줄과 뒤 10줄만 분석), 알려진 패턴", logs["head"])       # Logs' words, as it writes them today
                self.assertEqual(logs["sample"], {"head": 10, "tail": 10, "read": -1})
                self.assertTrue(logs["capped"])                    # "아래 건수는 분석한 줄 안의 수": read on its own too
                section = self.every_count_has_its_scope(out, logs, cap)
                self.assertRegex(section, r"전체 14줄 중 분석한 표본(?:\(앞 10줄 \+ 뒤 10줄\))?에서 알려진 오류 패턴 \d+종; 전체 오류 후보 13줄")
                self.assertNotRegex(section, r"분석한 \d")           # no size made up

    def test_a_fetch_filled_with_audit_records(self):
        lines = week_and(audit_records(TL.AUDIT_ERR))
        for cap in (2800, 1000):
            with self.subTest(cap=cap):
                out, logs = self.ask(cap, lines=lines, audit_slips_through=True)
                self.assertIn("쿠버네티스 감사 로그(audit)라 제외", logs["head"])
                self.assertEqual(logs["sample"], {"partial": True, "read": -1})
                # Each of Logs' two ways of saying it is read on its own: the parenthesis, and the sentence after.
                self.assertEqual(issues.read_sample(logs["zero_why"]), {"partial": True, "read": -1})
                self.assertTrue(logs["capped"])
                section = self.every_count_has_its_scope(out, logs, cap)
                self.assertIn("중 일부만 분석한 표본에서 알려진 오류 패턴", section)
                self.assertNotRegex(section, r"분석한 \d")

    def test_two_parentheses_the_search_redone_and_the_read_capped(self):
        lines = week_and(audit_records(TL.AUDIT), syslog_failures(300))
        for cap in (2800, 1000):
            with self.subTest(cap=cap):
                out, logs = self.ask(cap, lines=lines, audit_slips_through=True, fetch_limit=100)
                self.assertIn("(감사 로그(audit)가 많아 timeout 단어를 빼고 다시 검색)(앞 100줄과 뒤 100줄, 200줄만 분석), 알려진 패턴", logs["head"])
                self.assertEqual(logs["sample"], {"head": 100, "tail": 100, "read": 200})
                self.assertEqual(logs["notes"], ["감사 로그(audit)가 많아 timeout 단어를 빼고 다시 검색"])
                self.assertEqual((logs["total"], logs["candidates"]), (1514, 313))
                section = self.every_count_has_its_scope(out, logs, cap)
                if cap == 2800:
                    self.assertIn("- 전체 1,514줄 중 분석한 200줄(앞 100 + 뒤 100 표본)에서 알려진 오류 패턴 5종; 전체 오류 후보 313줄"
                                  "(감사 로그(audit)가 많아 timeout 단어를 빼고 다시 검색)은 직전 기간 1건 대비 313배 (", section)
                    self.assertIn("| 패턴 | 분석한 200줄 중 건수 |", section)
                else:
                    self.assertIn("- 전체 1,514줄 중 분석한 200줄 표본에서 알려진 오류 패턴 5종; 전체 오류 후보 313줄.", section)

    def test_the_search_redone_alone_is_a_read_of_everything(self):
        # The same note with no cap: not a sample, and worded as before.
        out, logs = self.ask(lines=week_and(audit_records(TL.AUDIT)), audit_slips_through=True)
        self.assertIsNone(logs["sample"])
        section = logs_section(out["reply"])
        self.assertIn("- 오류 후보 13줄(전체 1214줄), 알려진 패턴 6종 (감사 로그(audit)가 많아 timeout 단어를 빼고 다시 검색); "
                      "직전 기간 1건 대비 13배 (", section)
        self.assertNotRegex(section, r"분석한 표본|표본에서")


class TestASampleInWordsNotKnown(unittest.TestCase):
    """#635: the reading is a pattern over Logs' wording. When the words move, the answer must not go back to
    "알려진 패턴 N종" with no scope -- the fault #628 was filed for. A first line that still says it is a sample
    ("만 분석", "표본", "only", the "counts within the lines read" sentence) is said as one, with no size made up."""

    HEAD = "로그(Logs) 전체 호스트(all hosts) 11-07 15:16 ~ 11-14 15:16 KST (지난 7일): "
    ROWS = ("\n\n| 패턴(Pattern) | 심각도(Severity) | 건수(Count) | 처음~마지막(First~Last) | 호스트(Hosts) |\n|---|---|---|---|---|"
            "\n| A | ERROR | 9 | 11-10 17:03 ~ 11-13 17:08 | esx01 |")
    BASE = " 최근 7일 40건, 직전 7일 1건(40배)."

    def section(self, first, terse=False):
        logs = issues.read_logs_fleet({"ok": True, "reply": self.HEAD + first + self.ROWS})
        return logs, "\n".join(issues._logs_section("지난 7일", {"logs": True}, logs, {}, 0 if terse else 8, terse))

    def test_the_parenthesis_reworded(self):
        for why in ("first 10 and last 10 lines, 20 analysed", "20줄만 읽음", "일부만 분석", "표본 20줄", "20 lines only",
                    "앞 10줄(first)과 뒤 10줄(last), 20줄만 분석"):
            for terse in (False, True):
                with self.subTest(why=why, terse=terse):
                    logs, text = self.section(f"전체 500줄 중 오류 후보 40줄({why}), 알려진 패턴 3종." + self.BASE, terse)
                    self.assertEqual(logs["sample"], {"partial": True, "read": -1})
                    self.assertIn("- 전체 500줄 중 일부만 분석한 표본에서 알려진 오류 패턴 3종", text)
                    self.assertEqual(unscoped(text), [], text)
                    self.assertNotRegex(text, r"분석한 \d")
        # Loose spaces are still Logs' numbers.
        logs, text = self.section("전체 500줄 중 오류 후보 40줄(앞 10 줄과 뒤 10 줄,20 줄만 분석), 알려진 패턴 3종." + self.BASE)
        self.assertEqual(logs["sample"], {"head": 10, "tail": 10, "read": 20})

    def test_a_head_of_another_shape_ends_with_one_full_stop(self):
        # #659 G-16: a head line of another shape already ended with "." and the section added one -- "알려진 패턴 0종..".
        for first in ("감사 로그(audit)를 빼고 다시 찾음, 알려진 패턴 0종.", "다른 꼴의 첫 줄 0종."):
            with self.subTest(first=first):
                _logs, text = self.section(first)
                self.assertNotIn("..", text)

    def test_a_sample_in_a_head_of_another_shape_with_no_pattern_is_the_one_row_table(self):
        # #659 G-16, review R750-4: the change to _none_found had no test -- the case above has pattern rows. A sampled read
        # whose first line is of another shape and found no pattern still says how much was read, not "패턴 없음" alone.
        first = "총 500줄 가운데 오류 후보 40줄(앞 10줄과 뒤 10줄, 20줄만 분석), 알려진 패턴 0종."
        logs = issues.read_logs_fleet({"ok": True, "reply": self.HEAD + first})
        self.assertEqual(logs["candidates"], -1)
        self.assertEqual(logs["sample"], {"head": 10, "tail": 10, "read": 20})
        text = "\n".join(issues._none_found(logs, "지난 7일"))
        self.assertNotIn("- 알려진 오류 패턴 없음.", text)
        self.assertIn("| 지난 7일 | 20줄 (앞 10줄과 뒤 10줄) | 0종 (없음) |", text)

    def test_the_counts_reworded(self):
        # The counts are not read ("총 … 가운데"), the sample is: Logs' line whole, the scope before its pattern count,
        # the baseline and the "counts within" sentence once each.
        logs, text = self.section("총 500줄 가운데 오류 후보 40줄(앞 10줄과 뒤 10줄, 20줄만 분석), 알려진 패턴 3종." + self.BASE
                                  + " 아래 건수는 분석한 줄 안의 수(counts within the lines read).")
        self.assertEqual(logs["candidates"], -1)
        self.assertIn("- 총 500줄 가운데 오류 후보 40줄, 그 가운데 분석한 20줄(앞 10줄 + 뒤 10줄 표본)에서 알려진 패턴 3종. "
                      "최근 7일 40건, 직전 7일 1건(40배). 아래 건수는 분석한 줄 안의 수(counts within the lines read).\n", text)
        self.assertEqual(text.count("직전 7일"), 1)             # the baseline once, in Logs' words (it was said again after)
        self.assertNotIn("..", text)
        # No pattern count to hang the scope on: it leads the line.
        logs, text = self.section("500 lines, 20 lines only were analysed; patterns 3." + self.BASE)
        self.assertIn("- 일부만 분석한 표본의 결과 -- 500 lines, 20 lines only were analysed; patterns 3. 최근 7일", text)

    def test_a_read_of_everything_is_never_called_a_sample(self):
        # Logs' own sentences for reads of everything that hold "분석" or a number of lines.
        for first in ("전체 500줄 중 오류 후보 40줄, 알려진 패턴 3종." + self.BASE,
                      "전체 500줄 중 오류 후보 40줄(감사 로그(audit)가 많아 timeout 단어를 빼고 다시 검색), 알려진 패턴 3종." + self.BASE,
                      "전체 1줄 중 오류 후보 0줄 (오류로 보이는 줄 0줄, 본문 필드 text 기준), 알려진 패턴 0종.",
                      "전체 0줄 중 오류 후보 0줄 (받은 로그 0줄 = 판단할 로그 없음, no logs received), 알려진 패턴 0종.",
                      "전체 13줄 중 오류 후보 13줄, 알려진 패턴 0종. 분석한 13줄에서 오류 수준 줄을 못 찾음(패턴·미분류 0, no error-level line found)"
                      " -- 아래 최근 줄로 판단하세요.",
                      "Critical 알림 0건. 그래서 Immediate(긴급) 알림을 분석함. 전체 500줄 중 오류 후보 40줄, 알려진 패턴 3종."):
            with self.subTest(first=first[:40]):
                logs, text = self.section(first)
                self.assertIsNone(logs["sample"])
                self.assertNotRegex(text, r"표본|분석한 (?!줄 \|)")
        # The object's name is not the read: a host called "sample-only-01".
        self.assertIsNone(TI.incident.read_sample("로그(Logs) sample-only-01 11-14 18:06 ~ 11-14 19:31 KST (알림 1시간 전부터): "
                                                  "전체 8줄 중 오류 후보 8줄, 알려진 패턴 3종."))

    def test_the_reading_takes_one_pass(self):
        # 40,000 characters of unclosed parentheses took 483 ms in the pattern this replaced.
        import time
        for first in ("전체 1줄 중 오류 후보 1줄 (" + "(a" * 20000, "전체 1줄 중 오류 후보 1줄" + "(a" * 20000 + ", 알려진 패턴 3종",
                      "전체 1줄 중 오류 후보 1줄" + "(a)" * 13000 + ", 알려진 패턴 3종", "앞 " + "1," * 20000 + "줄과 뒤 1줄",
                      "first " * 7000, "전체 1" * 9000 + ", 알려진 패턴 3종"):
            began = time.process_time()
            issues.read_logs_fleet({"ok": True, "reply": self.HEAD + first})
            TI.incident.scoped_coverage(self.HEAD + first)
            self.assertLess(time.process_time() - began, 0.2, first[:30])


class TestTheChipsFollowTheMostSevereAlert(unittest.TestCase):
    """#412 (159, 2026-11-10): "현재 VCF 인프라 주요 이슈 정리해봐" led with four CRITICAL alerts and offered
    "나머지 보여줘" -- nothing about the vMotion ping failure or the full datastore the table itself showed."""

    def test_the_vmotion_alert_offers_the_vmkernel_mtu_table(self):
        ops = {"head": "알림 26건", "rows": [
            {"alert": "Ping test with small packet size between all VMKernel adapters with vMotion traffic enabled has issues.",
             "severity": "CRITICAL", "object": "vSAN Cluster(ks-mgmt-cl01)"},
            {"alert": "Operations for Networks-Supervisor Cluster status is not healthy.", "severity": "CRITICAL", "object": "ks-sup01"}]}
        chips = issues.followups(ops, {"rows": []}, {}, {}, [], "지난 7일")
        self.assertEqual(chips[0], "ks-mgmt-cl01 vMotion VMkernel MTU 보여줘")
        self.assertIn("나머지 보여줘", chips)
        self.assertLessEqual(len(chips), 4)

    def test_a_datastore_alert_offers_the_space_users(self):
        self.assertEqual(issues.alert_chips("Datastore usage on disk", "esx09-datastore-bay8"),
                         ["esx09-datastore-bay8 용량 많이 쓰는 VM 보여줘"])
        self.assertEqual(issues.alert_chips("NSX password expired", "ks-nsx9-mgr-01"), ["NSX password expired 알림이 떠"])
        # Nothing specific for the name: no chip here -- the colour question comes from the overlap logic as before.
        self.assertEqual(issues.alert_chips("Operations for Networks-Supervisor Cluster status is not healthy.", "ks-sup01"), [])

    def test_every_specific_chip_is_a_sentence_a_product_routes(self):
        """The chips are not guesses: each one reaches a product route (vcenter's host_vmk / space-user
        table, the gateway's kb symptom route), checked with the real product code."""
        from brcm_mcp.handover import pre_route
        from vcenter_mcp.tools import asks_datastore_space_users
        from vcenter_mcp.vim_client import match_fleet_query
        mounted = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident"}
        fq = match_fleet_query("ks-mgmt-cl01 vMotion VMkernel MTU 보여줘")
        self.assertEqual(getattr(fq, "key", None), "host_vmk")
        self.assertTrue(asks_datastore_space_users("esx09-datastore-bay8 용량 많이 쓰는 VM 보여줘"))
        self.assertEqual(pre_route("ops_query", "NSX password expired 알림이 떠", {}, None, mounted), [("nsx_query", "kb symptom")])

    def test_the_vmkernel_chip_names_the_service_the_alert_names(self):
        # The service comes from the alert's name, not the object's ("vSAN Cluster(...)" under a vMotion alert).
        self.assertEqual(issues.alert_chips("Ping test with large packet size between all VMKernel adapters with vMotion traffic enabled has issues.",
                                            "vSAN Cluster(ks-mgmt-cl01)"), ["ks-mgmt-cl01 vMotion VMkernel MTU 보여줘"])
        self.assertEqual(issues.alert_chips("vSAN: MTU check (ping with large packet size)", "ks-mgmt-cl01"),
                         ["ks-mgmt-cl01 vSAN VMkernel MTU 보여줘"])
        from vcenter_mcp.vim_client import match_fleet_query
        for q in ("ks-mgmt-cl01 vMotion VMkernel MTU 보여줘", "ks-mgmt-cl01 vSAN VMkernel MTU 보여줘"):
            self.assertEqual(getattr(match_fleet_query(q), "key", None), "host_vmk", q)

    # The Operations table of 159, 2026-11-10 14:36 KST, in its own order.
    TABLE_1436 = [
        {"alert": "Guest OS CPU queue has reached a critical level", "severity": "CRITICAL", "object": "ks-vro"},
        {"alert": "Ping test with small packet size between all VMKernel adapters with vMotion traffic enabled has issues.",
         "severity": "CRITICAL", "object": "vSAN Cluster(ks-mgmt-cl01)"},
        {"alert": "Ping test with large packet size between all VMKernel adapters with vMotion traffic enabled has issues.",
         "severity": "CRITICAL", "object": "vSAN Cluster(ks-mgmt-cl01)"},
        {"alert": "Datastore is running out of disk space", "severity": "CRITICAL", "object": "esx09-datastore-bay8"},
        {"alert": "Operations for Networks-Supervisor Cluster status is not healthy.", "severity": "CRITICAL", "object": "ks-sup01"},
        {"alert": "Operations for Networks-NSX Logical Port Operational Status is 'Down'.", "severity": "CRITICAL",
         "object": "Operations for Networks Alerts"},
    ]

    def test_a_first_row_with_nothing_specific_does_not_hide_the_alerts_under_it(self):
        """The first CRITICAL row that afternoon was a guest CPU queue alert, which has no chip of its own:
        reading only that row gave no alert chip at all."""
        self.assertEqual(issues.alert_chips(self.TABLE_1436[0]["alert"], self.TABLE_1436[0]["object"]), [])
        chips = issues.lead_chips({"rows": self.TABLE_1436})
        self.assertEqual(chips, ["ks-mgmt-cl01 vMotion VMkernel MTU 보여줘", "esx09-datastore-bay8 용량 많이 쓰는 VM 보여줘"])

    def test_the_lead_chips_are_critical_rows_only_and_at_most_two(self):
        rows = ([{"alert": "Datastore usage on disk", "severity": "WARNING", "object": "ds-a"}] + self.TABLE_1436
                + [{"alert": "NSX password expired", "severity": "CRITICAL", "object": "ks-nsx9-mgr-01"}])
        chips = issues.lead_chips({"rows": rows})
        self.assertEqual(len(chips), issues.LEAD_CHIPS)
        self.assertNotIn("ds-a 용량 많이 쓰는 VM 보여줘", chips)             # a WARNING row leads nothing
        self.assertNotIn("NSX password expired 알림이 떠", chips)            # the third specific alert waits its turn
        self.assertEqual(issues.lead_chips({"rows": [{"alert": "Datastore usage on disk", "severity": "WARNING", "object": "ds-a"}]}), [])
        self.assertEqual(issues.lead_chips({}), [])

    def test_the_whole_list_that_afternoon(self):
        logs = {"patterns": [{"pattern": "Supervisor 서비스·컨트롤러 조정 실패", "count": 1}]}
        topics = {"Supervisor 서비스·컨트롤러 조정 실패": {}}
        found = [{"name": "esx09-datastore-bay8"}]
        chips = issues.followups({"head": "알림 30건", "rows": self.TABLE_1436}, {"rows": []}, logs, topics, found, "지난 7일")
        self.assertEqual(chips, ["ks-mgmt-cl01 vMotion VMkernel MTU 보여줘", "esx09-datastore-bay8 용량 많이 쓰는 VM 보여줘",
                                 "Supervisor 서비스·컨트롤러 조정 실패 로그 보여줘", "esx09-datastore-bay8 알림 보여줘"])      # "… 왜 문제야?" was no_match (#1224)

    def test_the_space_chip_only_goes_to_a_datastore(self):
        """Review of #422: "disk space"/"capacity" alerts on a VM or a cluster must not offer the datastore question."""
        from vcenter_mcp.tools import asks_datastore_space_users
        self.assertEqual(issues.alert_chips("Datastore usage on disk", "Datastore(esx09-ds-bay8)"),
                         ["esx09-ds-bay8 용량 많이 쓰는 VM 보여줘"])
        self.assertEqual(issues.alert_chips("vSAN datastore capacity is low", "ks-ds-01"), ["ks-ds-01 용량 많이 쓰는 VM 보여줘"])
        self.assertEqual(issues.alert_chips("Guest file system partition utilization is critical, disk space", "Virtual Machine(web-vm-01)"), [])
        self.assertEqual(issues.alert_chips("Cluster capacity remaining is low", "Cluster Compute Resource(ks-mgmt-cl01)"), [])
        # A datastore whose name has "cluster": vcenter's space route would not take the sentence, so no chip.
        self.assertFalse(asks_datastore_space_users("ks-mgmt-cluster-ds01 용량 많이 쓰는 VM 보여줘"))
        self.assertEqual(issues.alert_chips("Datastore usage on disk", "Datastore(ks-mgmt-cluster-ds01)"), [])


class TestShownOfTheKindsCounted(unittest.TestCase):
    """#659 G-15 (review 641-2): the "shown" line under the pattern table counted Logs' rows, not the kinds the line
    above counted -- "알려진 오류 패턴 6종" over "(분석한 1,775줄의 패턴 3종 중 2종 표시)"."""

    def section(self, sample):
        pats = [{"pattern": f"p{i}", "count": 10 - i, "span": "11-15 10:00 ~ 11-15 11:00", "hosts": "esx08"} for i in range(3)]
        logs = {"patterns": pats, "kinds": 6, "total": 9000, "candidates": 400, "sample": sample}
        return "\n".join(issues._logs_section("지난 7일", {"logs": True}, logs, {}, 2, False))

    def test_the_kinds_are_the_head_lines(self):
        out = self.section({"head": 1000, "tail": 1000, "read": 1775})
        self.assertIn("알려진 오류 패턴 6종", out)
        self.assertRegex(out, r"패턴 6종 중 2종 표시")
        self.assertNotIn("3종 중", out)
        self.assertIn("(패턴 2/6종 표시)", self.section(None))


# ------------------------------------------------------------------ which infrastructure (the admin, 2026-11-17)
SDDC = "ks-sddc9-mgr.rainbow.lab"
VCS7, VCS8 = "ks-vcs7.rainbow.lab", "ks-vcs8.rainbow.lab"
WLD_VC = "ks-wld01-vc01.rainbow.lab"
PLAIN = "주요 이슈 정리해줘"
ADMIN_ASKED = "현재 발생 중인 주요 장애 또는 이슈를 요약해서 보여줘"
# The question alone, then the names (the admin, 11-17 23:18 -- a table under it read as "no issues" on 159).
THE_QUESTION = ("어느 인프라의 주요 이슈를 분석할까요? 아직 아무것도 분석하지 않았습니다 — 인프라를 고르면 그 인프라의 "
                "알림·알람·로그를 읽습니다.")
THE_NAMES = ("등록된 인프라 3개: ks-sddc9-mgr.rainbow.lab(VCF 9.x), ks-vcs8.rainbow.lab(vSphere 8.0), "
             "ks-vcs7.rainbow.lab(vSphere 7.0).")
# #717 (merged 11-17) puts one line in front of an environment answer when several infrastructures are registered
# ("**VCF Operations ks-ops.rainbow.lab** 에서 조회한 결과입니다. …", or "**…**: " near the cap). These tests pin the
# product's own first sentence under it; that the line is there is test_infra_line's.
_INFRA_LINE = re.compile(r"^\*\*[^*\n]+\*\*(?:\([^)\n]*\))?(?: 에서 조회한 결과입니다\. |: )")


def product_first(reply: str) -> str:
    return _INFRA_LINE.sub("", reply or "", count=1)


ESTATE_ENV = {"VC_HOST": "ks-vcs9-mgmt.rainbow.lab", "OPS_HOST": "ks-ops.rainbow.lab", "BRCM_PRIMARY_PLATFORM": "vcf",
              "LOGS_MAX_RESPONSE_CHARS": "2800", "BRCM_INFRA_CHARS": "2800", "API_HOST": ""}
ESTATE_UNSET = ("BRCM_ISSUES", "BRCM_ISSUES_ASK", "BRCM_ISSUES_CHARS", "BRCM_INFRA", "BRCM_TARGETS", "BRCM_CHARTS")


class Estate(Lab):
    """The admin's lab as test_legacy_targets builds it, with every product real: the mounted VCF 9 vCenter, Operations
    and Logs of test_incident's lab (real product code, their calls recorded in `calls`) as the SDDC Manager's
    management domain, and the legacy vCenters ks-vcs7 / ks-vcs8 as fleet targets whose copies are the real vCenter
    product too (`vc7.calls`, `vc8.calls`) -- behind the hand-over, the every-environment fan-out and the fleet
    router, in compose()'s order. `legacy`: which legacy vCenters are registered; `copies`: False leaves them with no
    account (no copy). `workload`: a VI domain ks-wld01 of the same SDDC Manager, its vCenter ks-wld01-vc01 a copy
    (`wld.calls`) -- one infrastructure of two vCenters, as VCF 9 is most often deployed; None leaves it with no
    account."""

    def __init__(self, legacy=("ks-vcs7", "ks-vcs8"), copies=True, broken=None, primary=True, workload=False, **kw):
        from fastmcp import FastMCP
        import test_legacy_targets as LT
        from brcm_mcp import fleet, infra
        from brcm_mcp import targets as T
        super().__init__(**kw)
        info = FastMCP("info")

        @info.tool(name="vcenter_server_info")
        async def vcenter_server_info():
            return {"vcenter": {"host": "ks-vcs9-mgmt.rainbow.lab", "authenticated": True,
                                "appliance": {"version": "9.1.1.0", "build": "24957454"}}}
        self.parent.mount(info)
        self.vc7 = LT.vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800", broken=broken)
        self.vc8 = LT.vcenter("vc8", [("legacy8-cl01", 2, "green")], "8.0.3.00400")
        self.targets = []
        if primary:
            self.targets.append(fleet.Target(fleet.Domain(
                SDDC, "ks-m01", "MANAGEMENT", vcenter=fleet.Account("ks-vcs9-mgmt.rainbow.lab", "u", "p")), primary=True))
        if workload is not False:
            self.wld = LT.vcenter("wld", [("wld01-cl01", 5, "green")], "9.1.1.0")
            self.targets.append(fleet.Target(fleet.Domain(
                SDDC, "ks-wld01", "VI", vcenter=fleet.Account(WLD_VC, "u", "p")),
                servers={"vcenter": self.wld} if workload else {}))
        for name in legacy:
            self.targets.append(LT.legacy(f"{name}.rainbow.lab", getattr(self, "vc" + name[-1]) if copies else None))
        infra.configure(self.targets)
        T.configure(self.targets)
        self.parent.add_middleware(T.make_all_targets_middleware(self.targets))
        self.parent.add_middleware(fleet.make_fleet_middleware(self.targets))

    def forget(self):
        del self.calls[:], self.vc7.calls[:], self.vc8.calls[:]
        if hasattr(self, "wld"):
            del self.wld.calls[:]

    def products(self):
        """The tools of the mounted products that were asked (not the legacy copies)."""
        return sorted({c[0] for c in self.calls})


class EstateCase(unittest.TestCase):
    def setUp(self):
        from brcm_mcp import infra
        self._saved = {k: os.environ.get(k) for k in list(ESTATE_ENV) + list(ESTATE_UNSET)}
        os.environ.update({k: v for k, v in ESTATE_ENV.items() if v})
        for k in [k for k, v in ESTATE_ENV.items() if not v] + list(ESTATE_UNSET):
            os.environ.pop(k, None)
        infra._RELEASES.clear()

    def tearDown(self):
        from brcm_mcp import infra
        from brcm_mcp import targets as T
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        infra.configure([])
        T.configure([])
        infra._RELEASES.clear()

    def is_question(self, out):
        self.assertEqual(out["used"]["source"], issues.ASK_SOURCE, out.get("reply"))
        self.assertEqual(out["reply"].split("\n")[0], THE_QUESTION)


class TestWhichInfrastructureFirst(EstateCase):
    """Three infrastructures registered: the summary asks which one before it reads anything of any."""

    def test_the_summary_asks_which_infrastructure_and_reads_no_issue(self):
        for tool in ("ops_query", "vcenter_query", "logs_query", "logs_incident"):
            with self.subTest(tool=tool):
                lab = Estate()
                out = lab.ask(tool, ADMIN_ASKED)
                self.is_question(out)
                reply = out["reply"]
                # The question and the names only: no table, no 연결/정상 -- on 159 the model turned the table
                # into "현재 확인된 이슈가 없습니다", with and without that column (11-17 22:43, 23:15).
                self.assertEqual(reply, THE_QUESTION + "\n" + THE_NAMES)
                self.assertNotIn("|", reply)
                self.assertNotIn("정상", reply)
                self.assertNotIn("error", out)
                self.assertEqual(out["next"], [f"{SDDC} 주요 이슈 정리해줘", f"{VCS8} 주요 이슈 정리해줘",
                                               f"{VCS7} 주요 이슈 정리해줘"])
                # A question, not an answer: nothing of Operations, Logs or any vCenter's alarms was read for it --
                # only the version each vCenter was asked for the list (vcenter_server_info, not recorded here).
                self.assertEqual(lab.calls, [])
                self.assertEqual(lab.vc7.calls + lab.vc8.calls, [])
                self.assertEqual(out["used"]["view"], "question")
                self.assertIn("Nothing was analysed yet", out["note"])
                # 159 11-17: the model read 연결 "정상" as "no issues" -- the first sentence and the note say otherwise.
                self.assertIn("아직 아무것도 분석하지 않았습니다", reply.split("\n")[0])
                self.assertIn("Never say there are no issues", out["note"])
                self.assertNotIn("진행 중 알림", reply)
                self.assertLessEqual(issues.wire_len(out), 2800)

    def test_every_sentence_the_summary_took_now_asks(self):
        for q in (PLAIN, "인프라 주요 이슈 정리", "지금 뭐가 문제야?", "이상 있는지 봐줘", "인프라 상태 점검해줘",
                  "지난 3일 문제 정리해봐", "주요 이슈와 알림 요약해줘", "VMware 환경 상태 어때요", "전체 환경 주요 이슈 정리해줘",
                  "지금 인프라 상태 어때? 문제되는 거 알려줘"):
            with self.subTest(q=q):
                self.assertTrue(asks_for_issues("ops_query", q, {}, MOUNTED))
                self.is_question(Estate().ask("ops_query", q))

    def test_the_question_names_the_infrastructures_in_the_overviews_order(self):
        lab = Estate()
        asked, listed = lab.ask("ops_query", PLAIN), lab.ask("ops_query", "VMware 인프라 현황 보여줘")
        self.assertEqual(listed["used"]["source"], "gateway-infra")
        self.assertEqual(listed["next"], [f"{n} 인프라 현황 보여줘" for n in (SDDC, VCS8, VCS7)])
        self.assertEqual(asked["next"], [f"{n} 주요 이슈 정리해줘" for n in (SDDC, VCS8, VCS7)])
        self.assertEqual(asked["reply"].split("\n")[1], THE_NAMES)

    def test_past_the_cap_the_names_go_before_the_chips(self):
        # Review R724r2-1: chips were dropped first and the hint was left pointing at none.
        import test_legacy_targets as LT
        from brcm_mcp import infra
        lab = Estate()
        infra.configure(lab.targets + [LT.legacy(f"ks-old{i}.rainbow.lab", LT.vcenter(f"old{i}", [("cl", 1, "green")],
                                                                                         "7.0.3.01800")) for i in range(3)])
        full = lab.ask("ops_query", PLAIN)
        self.assertEqual(len(full["next"]), 4)
        self.assertIn(issues.ASK_HINT, full["reply"])
        for cap in (700, 600):
            with self.subTest(cap=cap), mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": str(cap)}):
                out = lab.ask("ops_query", PLAIN)
                self.assertLessEqual(issues.wire_len(out), cap)
                self.assertTrue(out["reply"].startswith(THE_QUESTION))
                self.assertTrue(out.get("next"), out["reply"])                 # the way on stays longest
                self.assertNotIn("ks-old0", out["reply"])                       # the names went first
                if issues.ASK_HINT in out["reply"]:
                    self.assertTrue(out["next"])

    def test_an_infrastructure_that_was_not_read_says_so_beside_its_name(self):
        lab = Estate(broken=RuntimeError("vCenter unreachable"))
        out = lab.ask("ops_query", PLAIN)
        self.assertEqual(out["used"]["source"], issues.ASK_SOURCE)
        self.assertTrue(out["reply"].startswith(issues.QUESTION))
        self.assertIn(f"{VCS7}(vSphere (버전 읽지 못함))", out["reply"])         # its kind as not read, never guessed
        self.assertIn(f"{VCS7} 주요 이슈 정리해줘", out["next"])

    def test_more_infrastructures_than_chips_says_how_to_ask_the_rest(self):
        import test_legacy_targets as LT
        lab = Estate()
        more = [LT.legacy(f"ks-old{i}.rainbow.lab", LT.vcenter(f"old{i}", [("cl", 1, "green")], "7.0.3.01800"))
                for i in range(3)]
        from brcm_mcp import infra
        infra.configure(lab.targets + more)
        out = lab.ask("ops_query", PLAIN)
        self.assertEqual(out["used"]["source"], issues.ASK_SOURCE)
        self.assertEqual(len(out["next"]), 4)
        self.assertIn("칩에 없는 인프라는 '<이름> 주요 이슈 정리해줘' 로 물어보기.", out["reply"])
        self.assertNotIn("종류별로 보기", out["reply"])                # those sentences open the overview's lists
        self.assertLessEqual(issues.wire_len(out), 2800)


class TestTheOwnNameOnTheNextPage(EstateCase):
    def test_only_another_name_is_said_again(self):
        # vCenter says on each page what the list was not cut by; ks-m01 is its own domain, which only the gateway knows.
        lab = Estate()
        for q, said in (("ks-m01 의 VM 목록", False), ("no-such 의 VM 목록", True)):
            for text in (q, "나머지 보여줘"):
                with self.subTest(sentence=q, page=text):
                    out = lab.ask("vcenter_query", text)
                    self.assertEqual("조건으로 적용하지 않았습니다" in str(out.get("headline")), said, out.get("headline"))
            self.assertIn("16~30번째", out["headline"])


class TestTheInfrastructureChosen(EstateCase):
    """The chip of the question, or the same question with an infrastructure's name: that infrastructure's answer."""

    def test_the_vcf_chip_is_the_summary_as_it_was_under_that_name(self):
        lab = Estate()
        chip = lab.ask("ops_query", PLAIN)["next"][0]
        lab.forget()
        out = lab.ask("ops_query", chip)
        self.assertEqual(out["used"]["source"], "gateway-issues")
        self.assertTrue(out["reply"].startswith(f"{SDDC} 인프라 주요 이슈 -- Operations 진행 중 알림 + 지난 7일 로그 + "
                                                "vCenter 트리거된 알람을 한 번에 읽은 답입니다.\n"), out["reply"][:120])
        for head in ("1. 진행 중 알림(Operations)", "2. 지난 7일 로그(Logs)", "3. vCenter 알람(트리거됨)", "4. 겹치는 대상"):
            self.assertIn(head, out["reply"])
        # The products got the summary's own sentences: the name chose the infrastructure and went no further.
        ops = [c for c in lab.calls if c[0] == "ops_query"]
        self.assertEqual(ops[-1], ("ops_query", "현재 인프라 주요 이슈", ""))
        self.assertEqual(sorted(ops[:-1]), sorted([("ops_query", "진행 중 알림 대상별로 보여줘", ""),
                                                   ("ops_query", issues.PASSWORD_REQUEST, "")]))
        self.assertIn(("vcenter_query", "vCenter 트리거된 알람 보여줘", ""), lab.calls)
        self.assertFalse([c for c in lab.calls if "ks-sddc9" in c[1] or c[2]])
        self.assertEqual(lab.vc7.calls + lab.vc8.calls, [])
        self.assertLessEqual(issues.wire_len(out), 2800)
        # Everything under the first line is the answer one infrastructure gets (main's), chips included.
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_ASK": "off"}):
            before = Estate().ask("ops_query", PLAIN)
        self.assertEqual(still(out["reply"]).split("\n")[1:], still(before["reply"]).split("\n")[1:])
        self.assertEqual(set(out["next"]) - set(before["next"]), set())

    def test_the_most_urgent_alerts_chips_stay_with_the_chosen_infrastructure(self):
        # What the summary already offers for "가장 시급한 알람의 조치": the CRITICAL alerts' own next questions (#412).
        ops = {"head": "알림(Alerts) 진행 중(ACTIVE) 1건 -- CRITICAL 1.", "table": [], "total": 1, "rows": [
            {"alert": "vMotion ping test failed", "severity": "CRITICAL", "object": "vSAN Cluster(ks-mgmt-cl01)"}]}
        out = issues.build(PLAIN, "지난 7일", {"vcenter": True, "ops": True, "logs": True}, ops, {"rows": []},
                           {"error": "x"}, {}, {"rows": []}, {}, 2800, title=f"{SDDC} 인프라")
        self.assertEqual(out["next"][0], "ks-mgmt-cl01 vMotion VMkernel MTU 보여줘")
        self.assertTrue(out["reply"].startswith(f"{SDDC} 인프라 주요 이슈 -- "))

    def test_the_rest_after_the_vcf_answer_is_operations_next_level(self):
        lab = Estate()
        lab.ask("ops_query", f"{SDDC} 주요 이슈 정리해줘")
        rest = lab.ask("ops_query", "나머지 보여줘")
        self.assertIn("IMMEDIATE 3건", rest["reply"])

    def test_a_chart_chip_of_the_vcf_answer_draws_that_infrastructures_chart_not_the_question(self):
        with mock.patch.dict(os.environ, {"LOGS_MAX_RESPONSE_CHARS": "2800"}):
            lab = Estate()
            out = lab.ask("ops_query", f"{SDDC} 주요 이슈 정리해줘")
            chips = [c for c in out["next"] if "그려줘" in c]
            # At this cap the last drawing gives way to the product's own chips (review R718-4); typed, it still draws.
            self.assertEqual(chips, ["알림 심각도 원형 그래프로 그려줘", "진행 중 알림 간트 차트로 그려줘"])
            for chip in chips + ["지난 7일 로그 패턴 간트 차트로 그려줘"]:
                with self.subTest(chip=chip):
                    lab.forget()
                    drawn = lab.ask("ops_query", chip)
                    # The base question is asked again of the mounted Operations / Logs -- this infrastructure's --
                    # and the chart is drawn: not the question, and no legacy vCenter is asked.
                    self.assertEqual(drawn["used"]["source"], "gateway-chart", drawn.get("reply"))
                    self.assertIn("```mermaid", drawn["reply"])
                    self.assertEqual(len(lab.calls), 1)
                    self.assertEqual(lab.vc7.calls + lab.vc8.calls, [])

    def test_a_legacy_chip_reads_that_vcenters_alarms_and_asks_operations_and_logs_nothing(self):
        for tool in ("ops_query", "logs_query", "vcenter_query", "logs_incident"):
            with self.subTest(tool=tool):
                lab = Estate()
                chip = lab.ask("ops_query", PLAIN)["next"][2]
                self.assertEqual(chip, f"{VCS7} 주요 이슈 정리해줘")
                lab.forget()
                out = lab.ask(tool, chip)
                reply = out["reply"]
                self.assertEqual(reply.split("\n")[0], f"{VCS7} (vSphere 7.0) 인프라의 주요 이슈 — vCenter 트리거된 알람 2개; "
                                                       "이 인프라에서 읽을 수 있는 것은 vCenter 알람뿐입니다.")
                self.assertEqual(reply.split("\n")[1],
                                 f"Operations 진행 중 알림과 로그 패턴은 묻지 않았습니다 — 이 게이트웨이에 {VCS7} 은 vCenter 로만 "
                                 f"연결돼 있어 Operations·Logs({SDDC} 의 것)의 답이 {VCS7} 의 값인지 확인할 수 없습니다.")
                self.assertIn("vCenter 알람(트리거됨) — ks-vcs7", reply)
                # ks-vcs7's own alarms (its copy renames the demo's objects "vc7-…"), tagged by the router that sent it.
                self.assertIn("- [대상(target): legacy/ks-vcs7] vCenter 에 트리거된 알람 2개", reply)
                self.assertIn("  - Host connection and power state -- vc7-esx11.rainbow.lab (red", reply)
                # The 159 incident (VCF's values under a legacy name): Operations, Logs and the VCF vCenter got nothing.
                self.assertEqual(lab.calls, [])
                self.assertEqual(lab.vc7.calls, [("vCenter 트리거된 알람 보여줘", "")])
                self.assertEqual(lab.vc8.calls, [])
                for vcf in ("esx08", "Xid 79", "IMMEDIATE", "지난 7일", "겹치는 대상"):
                    self.assertNotIn(vcf, reply)
                self.assertEqual(out["used"], {"source": "gateway-issues", "infra": VCS7, "scope": "vcenter-only",
                                               "read": {f"vcenter_alarms:{VCS7}": "ok"}, "not_asked": ["ops", "logs"]})
                self.assertEqual(out["next"], ["ks-vcs7 트리거된 알람 보여줘", "ks-vcs7 호스트 목록 보여줘",
                                               f"{VCS7} 인프라 현황 보여줘", PLAIN])
                self.assertNotIn("```mermaid", reply)
                self.assertLessEqual(issues.wire_len(out), 2800)

    def test_the_legacy_answers_chips_stay_on_that_vcenter(self):
        lab = Estate()
        chips = lab.ask("ops_query", f"{VCS7} 주요 이슈 정리해줘")["next"]
        lab.forget()
        alarms = lab.ask("vcenter_query", chips[0])
        self.assertEqual(alarms.get("target"), "legacy/ks-vcs7")
        self.assertEqual(lab.vc7.calls, [("트리거된 알람 보여줘", "")])
        hosts = lab.ask("vcenter_query", chips[1])
        self.assertEqual(hosts.get("target"), "legacy/ks-vcs7")
        self.assertEqual(lab.ask("ops_query", chips[2])["used"].get("infra"), VCS7)
        self.assertEqual(lab.calls, [])                                   # none of them asked the VCF's products
        self.is_question(lab.ask("ops_query", chips[3]))                  # the way back to the question

    def test_the_short_name_and_the_name_argument_choose_too(self):
        for tool, q, args in (("ops_query", "ks-vcs8 주요 이슈 정리해줘", {}), ("ops_query", "ks-vcs8 의 주요 이슈를 요약해줘", {}),
                              ("logs_query", PLAIN, {"name": "ks-vcs8"}), ("vcenter_query", PLAIN, {"name": VCS8}),
                              ("ops_query", "ks-vcs8 어제 주요 이슈 정리해줘", {"name": "ks-vcs8"})):
            with self.subTest(q=q, args=args):
                lab = Estate()
                out = lab.ask(tool, q, **args)
                self.assertEqual(out["used"].get("infra"), VCS8, out.get("reply") or out)
                self.assertEqual(lab.calls, [])
                self.assertEqual(lab.vc8.calls, [("vCenter 트리거된 알람 보여줘", "")])
        lab = Estate()
        out = lab.ask("ops_query", PLAIN, name="ks-sddc9-mgr")
        self.assertTrue(out["reply"].startswith(f"{SDDC} 인프라 주요 이슈 -- "))
        self.assertFalse([c for c in lab.calls if c[2]])                  # the name went to no product

    def test_a_feature_said_beside_the_issues(self):
        # "ks-vcs8 vSphere HA 문제 정리해줘" (#1195) was the whole summary with no word of HA.
        said = "'vSphere HA' 만 골라내지는 못해 전체 이슈입니다."
        for q in ("ks-vcs8 vSphere HA 문제 정리해줘", "ks-sddc9-mgr vSphere HA 문제 정리해줘"):
            self.assertIn(said, Estate().ask("ops_query", q)["reply"].split("\n")[0], q)
        self.assertNotIn("골라내지", Estate().ask("ops_query", "ks-vcs8 주요 이슈 정리해줘")["reply"])
        self.assertNotIn("골라내지", Estate(broken=RuntimeError("down")).ask("ops_query", "ks-vcs7 HA 문제 정리해줘")["reply"])
        for q, what in (("HA 문제 정리해줘", "HA"), ("DRS 관련 이슈 요약해줘", "DRS"), ("NTP 문제 있어?", "NTP"), ("스냅샷 주요 이슈 정리해줘", "스냅샷"), ("고가용성 문제 정리", "고가용성")):
            self.assertEqual(issues.feature_not_applied(q), f" '{what}' 만 골라내지는 못해 전체 이슈입니다.", q)
        for q in ("주요 이슈 정리해줘", "문제 있어?", "vMotion 이후 인프라 문제 정리해줘", "HA 켠 뒤로 주요 이슈", "HA 문제 말고 다른 이슈 정리해줘", "HA 구성된 인프라 주요 이슈", "Alpha 문제 정리", "ks-ha 문제 정리해줘", "하드웨어 교체 뒤 문제 있어?"):
            self.assertEqual(issues.feature_not_applied(q), "", q)

    def test_a_legacy_vcenter_that_could_not_be_read_is_never_no_issues(self):
        for kw, why in (({"broken": RuntimeError("vCenter unreachable")}, "알람 표를 돌려주지 않음"),
                        ({"copies": False}, "연결 안 됨(계정 없음)")):
            with self.subTest(why=why):
                lab = Estate(**kw)
                out = lab.ask("ops_query", f"{VCS7} 주요 이슈 정리해줘")
                reply = out["reply"]
                self.assertTrue(reply.startswith(f"{VCS7} 인프라의 주요 이슈를 읽지 못했습니다 — vCenter 트리거된 알람을 읽지 못함"
                                                 "(이슈가 없다는 뜻이 아님)."), reply)
                self.assertIn(why, reply)
                self.assertFalse(out["ok"])
                self.assertNotIn("알람 없음", reply)
                self.assertNotIn("0개", reply)
                self.assertEqual(lab.calls, [])
                if "copies" in kw:
                    # No account: nothing was asked, and no chip asks that vCenter what it cannot be asked.
                    self.assertEqual(lab.vc7.calls, [])
                    self.assertEqual(out["next"], [f"{VCS7} 인프라 현황 보여줘", PLAIN])

    def test_no_triggered_alarm_is_said_of_vcenter_alone(self):
        one = types_infra("ks-vcs7.rainbow.lab")
        text = issues.compose_vcenter_only(one, "vSphere 7.0", [(one.sites[0], {"head": "h", "rows": []})], 0, SDDC, 8, False)
        self.assertIn("vCenter 트리거된 알람 0개; 이 인프라에서 읽을 수 있는 것은 vCenter 알람뿐입니다.", text.split("\n")[0])
        self.assertIn("Operations 진행 중 알림과 로그 패턴은 묻지 않았습니다", text)
        self.assertIn("- 트리거된 알람 없음(vCenter 의 triggeredAlarmState).", text)

    def test_the_family_word_chooses_when_one_infrastructure_is_of_it(self):
        # The showcase sentence says VCF and one VCF instance is registered: asking back would ask what it said.
        lab = Estate()
        out = lab.ask("ops_query", THE_SENTENCE)
        self.assertTrue(out["reply"].startswith(f"{SDDC} 인프라 주요 이슈 -- "), out["reply"][:80])
        # Two legacy vCenters: "레거시 환경" still leaves a choice. One: that one, from its vCenter alone.
        self.is_question(Estate().ask("ops_query", "레거시 환경 주요 이슈 정리해줘"))
        lab = Estate(legacy=("ks-vcs7",))
        out = lab.ask("ops_query", "레거시 환경 주요 이슈 정리해줘")
        self.assertEqual(out["used"].get("infra"), VCS7)
        self.assertEqual(lab.calls, [])


def types_infra(host):
    from brcm_mcp import infra
    return infra.Infra(host, infra.LEGACY, [infra.Site(host.split(".")[0], infra.LEGACY, "", None, host)])


class TestTheCapsOfTheThreeAnswers(EstateCase):
    def test_the_question_and_both_answers_within_each_cap(self):
        for cap in (2800, 1500, 1200):
            with self.subTest(cap=cap), mock.patch.dict(os.environ, {"LOGS_MAX_RESPONSE_CHARS": str(cap)}):
                lab = Estate(cap=cap)
                asked = lab.ask("ops_query", PLAIN)
                self.is_question(asked)
                self.assertEqual(len(asked["next"]), 3)                       # the chips are how one is chosen
                vcf = lab.ask("ops_query", asked["next"][0])
                self.assertTrue(vcf["reply"].startswith(f"{SDDC} 인프라 주요 이슈"), vcf["reply"][:60])
                old = lab.ask("ops_query", asked["next"][2])
                self.assertTrue(old["reply"].startswith(f"{VCS7} (vSphere 7.0) 인프라의 주요 이슈 — vCenter 트리거된 알람 2개"))
                self.assertIn("묻지 않", old["reply"])
                self.assertIn("vc7-esx11.rainbow.lab", old["reply"])
                for out in (asked, vcf, old):
                    self.assertLessEqual(issues.wire_len(out), cap)

    def test_at_1000_the_question_and_the_legacy_answer_fit_and_the_vcf_answer_is_as_main(self):
        with mock.patch.dict(os.environ, {"LOGS_MAX_RESPONSE_CHARS": "1000"}):
            lab = Estate(cap=1000)
            asked = lab.ask("ops_query", PLAIN)
            self.is_question(asked)
            self.assertEqual(len(asked["next"]), 3)
            self.assertLessEqual(issues.wire_len(asked), 1000)
            old = lab.ask("ops_query", asked["next"][2])
            self.assertLessEqual(issues.wire_len(old), 1000)
            self.assertIn("Operations 알림·로그 패턴은 묻지 않음", old["reply"])   # the short wording still says it
            self.assertIn("vc7-esx11.rainbow.lab", old["reply"])            # an alarm row outlasts two chips
            self.assertEqual(old["next"], ["ks-vcs7 트리거된 알람 보여줘", "ks-vcs7 호스트 목록 보여줘"])
            # The summary's smallest shape is over 1,000 on this lab with or without a name (the ladder's last rung
            # goes out whole, TI.cap_ladder): the name costs its own length and nothing else.
            vcf = lab.ask("ops_query", asked["next"][0])
            with mock.patch.dict(os.environ, {"BRCM_ISSUES_ASK": "off"}):
                before = Estate(cap=1000).ask("ops_query", PLAIN)
            self.assertEqual(issues.wire_len(vcf) - issues.wire_len(before), len(f"{SDDC} 인프라") - len("VCF 인프라"))

    def test_the_legacy_answer_gives_up_alarm_rows_before_its_two_sentences(self):
        one = types_infra(VCS7)
        rows = [{"alarm": f"alarm {i}", "entity": f"vm{i:02d}", "status": "red", "time": "2026-11-17 10:00 KST"}
                for i in range(12)]
        full = issues.compose_vcenter_only(one, "vSphere 7.0", [(one.sites[0], {"head": "알람 12개", "rows": rows})], 0, SDDC, 8, False)
        small = issues.compose_vcenter_only(one, "vSphere 7.0", [(one.sites[0], {"head": "알람 12개", "rows": rows})], 0, SDDC, 0, True)
        self.assertIn("(알람 8/12개 표시)", full)
        self.assertEqual(full.split("\n")[0], small.split("\n")[0])
        self.assertIn("묻지 않음", small)
        self.assertIn("(알람 0/12개 표시)", small)


class TestOneInfrastructureIsAsItWas(EstateCase):
    def test_one_infrastructure_registered_is_the_answer_main_gave(self):
        for tool in ("ops_query", "vcenter_query", "logs_query"):
            with self.subTest(tool=tool):
                before = Lab().text(tool, THE_SENTENCE)                       # no fleet at all: main's own lab
                one = Estate(legacy=())                                       # the SDDC Manager's domain alone
                self.assertEqual(still(one.text(tool, THE_SENTENCE)), still(before))
                self.assertEqual(still(Estate(legacy=(), primary=False).text(tool, PLAIN)), still(Lab().text(tool, PLAIN)))

    def test_the_switch_off_is_main_with_three_registered(self):
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_ASK": "off"}):
            self.assertFalse(issues.ask_enabled())
            lab = Estate()
            self.assertEqual(still(lab.text("ops_query", THE_SENTENCE)), still(Lab().text("ops_query", THE_SENTENCE)))
            # A legacy name is the vCenter-tools-only reply again, and Operations is not asked.
            lab.forget()
            out = lab.ask("ops_query", f"{VCS7} 주요 이슈 정리해줘")
            self.assertEqual(out.get("error"), "legacy_vcenter_only")
            self.assertEqual(lab.calls + lab.vc7.calls, [])
            self.assertIsNone(issues_pick("ops_query", f"{VCS7} 주요 이슈 정리해줘", {}, MOUNTED))

    def test_the_summarys_own_switch_and_the_overviews_keep_their_meaning(self):
        with mock.patch.dict(os.environ, {"BRCM_ISSUES": "off"}):
            lab = Estate()
            out = lab.ask("ops_query", THE_SENTENCE)
            self.assertTrue(product_first(out["reply"]).startswith("알림(Alerts) 진행 중(ACTIVE) 10건"), out["reply"])
            self.assertEqual(lab.ask("ops_query", f"{VCS7} 주요 이슈 정리해줘").get("error"), "legacy_vcenter_only")
        with mock.patch.dict(os.environ, {"BRCM_INFRA": "off"}):
            # No overview, no list to ask with: the summary as it was.
            self.assertTrue(Estate().ask("ops_query", PLAIN)["reply"].startswith("VCF 인프라 주요 이슈 -- "))

    def test_without_a_mounted_vcenter_nothing_asks(self):
        # The list is read from the vCenters, and the mounted Operations' own infrastructure would not be in it.
        lab = Estate(mounted=("ops", "logs"))
        out = lab.ask("ops_query", PLAIN)
        self.assertTrue(out["reply"].startswith("VCF 인프라 주요 이슈"), out["reply"][:60])
        self.assertIsNone(issues_pick("ops_query", f"{VCS7} {PLAIN}", {}, {"ops_query", "logs_query"}))


class TestTheNeighboursOfTheQuestion(EstateCase):
    """What is not the object-less summary keeps its answer with three infrastructures registered."""

    def same_as_switched_off(self, tool, q, **args):
        on = Estate().text(tool, q, **args)
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_ASK": "off"}):
            off = Estate().text(tool, q, **args)
        self.assertEqual(still(on), still(off), q)
        return json.loads(on)

    def test_the_sentences_that_keep_their_answer(self):
        out = self.same_as_switched_off("logs_incident", "esx11 응답없음 에러 관련 원인 분석해봐")
        self.assertEqual(out["used"]["source"], "gateway-incident")
        out = self.same_as_switched_off("ops_query", "지금 알람 현황보여줘")
        self.assertTrue(product_first(out["reply"]).startswith("알람 10건"), out["reply"][:120])
        out = self.same_as_switched_off("ops_query", "VMware 인프라 현황 보여줘")
        self.assertEqual(out["used"]["source"], "gateway-infra")
        self.assertEqual(self.same_as_switched_off("ops_query", "VMware 인프라 상태 보여줘")["used"]["source"], "gateway-infra")
        # The admin's sentence word for word: one clause is not the summary's ("알람" reads as its subject), and
        # with the switch off it is Operations' most-urgent list as on main. With it on: TestTheAdminsWholeSentence.
        self.assertFalse(asks_for_issues("ops_query", WHOLE, {}, MOUNTED))
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_ASK": "off"}):
            self.assertTrue(product_first(Estate().ask("ops_query", WHOLE)["reply"]).startswith("가장 시급한 개선 항목"))

    def test_a_name_with_other_words_is_not_the_summary_of_that_infrastructure(self):
        Estate()                                                          # the three are registered (infra.configure)
        self.assertIsNotNone(issues_pick("ops_query", "ks-vcs7 주요 이슈 정리해줘", {}, MOUNTED))
        for tool, q, args in (("ops_query", "ks-vcs7 상태 어때", {}), ("ops_query", "ks-vcs7 문제 있어?", {}),
                              ("vcenter_query", "ks-vcs7 상태 점검해줘", {}), ("ops_query", "ks-vcs7 알람 이슈 정리", {}),
                              ("ops_query", "ks-vcs7 vSAN 주요 이슈 정리", {}), ("ops_query", "ks-vcs7 주요 이슈 해결 방법", {}),
                              ("ops_query", "esx11 주요 이슈 정리해줘", {}), ("ops_query", PLAIN, {"name": "esx11"}),
                              ("ops_query", f"{VCS7} 주요 이슈 정리해줘", {"name": "esx11"}),
                              ("nsx_query", f"{VCS7} 주요 이슈 정리해줘", {}), ("vcenter_query", "ks-vcs7", {}),
                              ("ops_query", "ks-m01 주요 이슈 정리해줘", {})):
            with self.subTest(q=q, args=args):
                self.assertIsNone(issues_pick(tool, q, args, MOUNTED | {"nsx_query"}))
        for tool, q in (("ops_query", "ks-vcs7 상태 어때"), ("ops_query", "ks-vcs7 문제 있어?"),
                        ("vcenter_query", "ks-vcs7"), ("ops_query", "esx11 주요 이슈 정리해줘")):
            with self.subTest(answer=q):
                self.same_as_switched_off(tool, q)

    def test_the_route_names_the_infrastructure_only_with_two_registered(self):
        Estate()
        self.assertEqual(pre_route("ops_query", f"{VCS7} 주요 이슈 정리해줘", {}, None, MOUNTED),
                         [(issues.ROUTE, "issues summary of one infrastructure")])
        self.assertEqual(issues_pick("vcenter_query", f"'{SDDC}' 의 지난 3일 주요 이슈를 정리해줘", {}, MOUNTED)[1],
                         "지난 3일 주요 이슈를 정리해줘")
        Estate(legacy=())
        self.assertIsNone(issues_pick("ops_query", f"{SDDC} 주요 이슈 정리해줘", {}, MOUNTED))
        self.assertNotIn(issues.ROUTE, [t for t, _ in pre_route("ops_query", f"{SDDC} 주요 이슈 정리해줘", {}, None, MOUNTED)])


WHOLE = ("현재 발생 중인 주요 장애 또는 이슈를 요약해서 보여주고, 가장 시급하게 조치 취해야 하는 알람에 대한 조치 방안 "
         "상세하게 정리해봐.")
# Two clauses: the summary, and what to do about the most urgent alarm (review R718-3, the admin's decision 11-17).
TAKEN = (
    WHOLE,
    "주요 이슈 정리해주고, 가장 시급한 알람 조치 방안 알려줘",
    "현재 주요 이슈를 요약하고 가장 급한 알림의 해결 방법도 알려줘",
    "지금 뭐가 문제야? 제일 시급한 알람 조치 방법 알려줘",
    "인프라 주요 이슈 요약해줘. 그리고 가장 시급한 알림 조치 방안 정리해줘",
    "가장 시급한 알람의 조치 방안을 정리하고, 주요 이슈도 요약해줘",
    "현재 발생 중인 주요 이슈를 정리해주고 우선 조치해야 할 알람의 조치 방법을 상세히 알려줘",
    "주요 이슈 요약해줘, 가장 긴급한 알람 대응 방안도 정리해줘",
    "이슈 정리해주고 제일 급한 알림 해결책 알려줘",
    "주요 이슈 정리하고 최우선 알람 조치 방안 제시해줘",
    "문제를 요약해서 보여주고 가장 시급한 알람 하나의 조치 방법을 자세히 설명해줘",
    "지난 3일 주요 이슈 정리해주고, 가장 시급한 알림에 대한 조치 방안 정리해줘",
    "현재 VCF 인프라 주요 이슈를 정리해보고, 가장 시급한 알람 조치 방안도 알려줘",
    "주요 장애와 이슈를 요약하고, 먼저 조치할 알람의 조치 방안을 구체적으로 정리해줘",
    "주요 이슈 정리해줘; 가장 시급한 알람 조치 방법은?",
    "뭐가 문제인지 요약해주고 가장 시급한 알람 조치 방안 알려줘",
)
# (tool, sentence, name): what must stay where it was -- one clause, an object in either clause, a second clause that
# is another question (a how-to, a KB, a chart, a list, a page), no rank or no fix asked, another tool.
NOT_TAKEN = (
    ("ops_query", "가장 시급한 알람 조치 방안 알려줘", ""),
    ("ops_query", "지금 알람 현황보여줘", ""),
    ("ops_query", "알림 목록 보여줘", ""),
    ("ops_query", "주요 이슈 요약해서 보여주고 esx11 알람 조치 방법 알려줘", ""),
    ("ops_query", "esx11 주요 이슈 요약해서 보여주고, 가장 시급한 알람 조치 방안 정리해줘", ""),
    ("ops_query", "주요 이슈 요약해서 보여주고, vSAN 디스크 교체 방법 알려줘", ""),
    ("ops_query", "주요 이슈 요약해서 보여주고, 가장 시급한 알람 조치 방법 KB 문서 찾아줘", ""),
    ("ops_query", "알림 목록 보여주고, 심각도 원형 그래프로 그려줘", ""),
    ("ops_query", "주요 이슈 정리해주고, 알림 심각도 원형 그래프로 그려줘", ""),
    ("ops_query", "주요 이슈 정리해주고, CRITICAL 알람 목록 보여줘", ""),
    ("ops_query", "주요 이슈 정리해주고, 가장 시급한 알람 보여줘", ""),
    ("ops_query", "주요 이슈 정리해주고, 알람 조치 방안 알려줘", ""),
    ("ops_query", "주요 이슈 정리해주고, 가장 시급한 인증서 조치 방안 알려줘", ""),
    ("ops_query", "주요 이슈 정리해주고, ks-vcs7 가장 시급한 알람 조치 방안 알려줘", ""),
    ("ops_query", "ks-vcs7 주요 이슈 정리해주고, 가장 시급한 알람 조치 방안 알려줘", ""),
    ("ops_query", "주요 이슈 정리해주고, 가장 시급한 NSX 알람 조치 방안 알려줘", ""),
    ("ops_query", "주요 이슈 정리해주고, 가장 시급한 알람의 로그 보여줘", ""),
    ("ops_query", "알람 현황 보여주고, 가장 시급한 알람 조치 방안 알려줘", ""),
    ("ops_query", "호스트 목록 보여주고, 주요 이슈 정리해줘", ""),
    ("ops_query", "주요 이슈 정리해주고, 나머지 보여줘", ""),
    ("ops_query", "주요 이슈 정리해주고, 가장 시급한 알람 조치 방안을 esx11 기준으로 알려줘", ""),
    ("ops_query", WHOLE, "esx11"),
    ("ops_query", "문제 있어? 가장 시급한 알람 조치 방안 알려줘", ""),
    ("nsx_query", WHOLE, ""),
    ("ops_query", "주요 이슈 정리해주고, 가장 시급한 알람 조치 방법 매뉴얼 알려줘", ""),
    ("ops_query", "주요 이슈 정리해주고, 10.0.0.5 가장 시급한 알람 조치 방안", ""),
    ("ops_query", "주요 이슈 정리해주고, 가장 시급한 알람 조치 방안을 간트 차트로 그려줘", ""),
    ("ops_query", "주요 이슈 정리해주고, 가장 시급한 warning 알람 조치 방안 알려줘", ""),
    # The summary set aside, not asked for (review 2, R718r2-1): "…말고 " ends a clause as "…고 " does.
    ("ops_query", "주요 이슈 말고 가장 시급한 알람 조치 방안만 알려줘", ""),
    ("ops_query", "주요 이슈는 됐고, 가장 시급한 알람 조치 방안 알려줘", ""),
    ("ops_query", "주요 이슈 정리 말고 가장 시급한 알람 조치 방안", ""),
    ("ops_query", "주요 이슈는 필요 없고 가장 시급한 알람 조치 방안 알려줘", ""),
)


class TestTheAdminsWholeSentence(EstateCase):
    """R718-3: the admin's sentence as typed asks which infrastructure, and only where there is a choice to ask about."""

    def test_the_whole_sentence_asks_which_infrastructure(self):
        for tool in ("ops_query", "vcenter_query", "logs_query", "logs_incident"):
            with self.subTest(tool=tool):
                lab = Estate()
                self.is_question(lab.ask(tool, WHOLE))
                self.assertEqual(lab.calls + lab.vc7.calls + lab.vc8.calls, [])

    def test_the_two_clause_sentences_taken_and_their_neighbours(self):
        self.assertGreaterEqual(len(TAKEN), 15)
        self.assertGreaterEqual(len(NOT_TAKEN), 15)
        Estate()
        mounted = MOUNTED | {"nsx_query"}
        for q in TAKEN:
            with self.subTest(taken=q):
                self.assertTrue(issues_with_action("ops_query", q, {}, mounted))
        for tool, q, name in NOT_TAKEN:
            with self.subTest(left=q, name=name):
                self.assertFalse(issues_with_action(tool, q, {"name": name} if name else {}, mounted))

    def test_one_infrastructure_or_the_switch_off_is_main(self):
        Estate(legacy=())
        self.assertFalse(issues_with_action("ops_query", WHOLE, {}, MOUNTED))
        for tool in ("ops_query", "vcenter_query", "logs_query"):
            with self.subTest(tool=tool):
                self.assertEqual(still(Estate(legacy=()).text(tool, WHOLE)), still(Lab().text(tool, WHOLE)))
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_ASK": "off"}):
            Estate()
            self.assertFalse(issues_with_action("ops_query", WHOLE, {}, MOUNTED))
            self.assertEqual(still(Estate().text("ops_query", WHOLE)), still(Lab().text("ops_query", WHOLE)))
        with mock.patch.dict(os.environ, {"BRCM_ISSUES": "off"}):
            Estate()
            self.assertFalse(issues_with_action("ops_query", WHOLE, {}, MOUNTED))

    def test_the_neighbours_answer_as_with_the_switch_off(self):
        for tool, q in (("ops_query", "가장 시급한 알람 조치 방안 알려줘"),
                        ("ops_query", "주요 이슈 요약해서 보여주고 esx11 알람 조치 방법 알려줘"),
                        ("ops_query", "주요 이슈 정리해주고, 알림 심각도 원형 그래프로 그려줘"),
                        ("vcenter_query", "주요 이슈 요약해서 보여주고, 가장 시급한 알람 조치 방법 KB 문서 찾아줘")):
            with self.subTest(q=q):
                on = Estate().text(tool, q)
                with mock.patch.dict(os.environ, {"BRCM_ISSUES_ASK": "off"}):
                    off = Estate().text(tool, q)
                self.assertEqual(still(on), still(off))
                self.assertNotEqual(json.loads(on).get("used", {}).get("source"), issues.ASK_SOURCE)

    def test_a_family_in_the_whole_sentence_and_the_chip_after_the_question(self):
        lab = Estate()
        out = lab.ask("ops_query", TAKEN[12])
        self.assertTrue(out["reply"].startswith(f"{SDDC} 인프라 주요 이슈 -- "), out["reply"][:60])
        asked = lab.ask("ops_query", WHOLE)
        picked = lab.ask("ops_query", asked["next"][0])
        self.assertEqual(picked["used"]["source"], "gateway-issues")
        self.assertTrue(picked["reply"].startswith(f"{SDDC} 인프라 주요 이슈 -- "))


class TestALegacyNameBeforeTheSummarysRung(EstateCase):
    """R718-1: the gate is skipped only when the summary is what the sentence gets. A rung before _issues (slowdown,
    incident, health colour) took a legacy vCenter's name into a merge that asks Operations and Logs."""

    EARLIER = ("ks-vcs7 뭐가 문제야 원인 분석해줘", "ks-vcs7 주요 이슈 원인 분석해줘", "ks-vcs7 장애 원인 뭐가 문제야",
               "ks-vcs7 왜 빨간색이야 무슨 문제야")

    def setUp(self):
        # These pin the gate's own refusal (the summary must not skip it); since the legacy upgrade guidance (11-17) a
        # cause analysis of a legacy vCenter is that guidance when it is on -- test_with_the_upgrade_guidance_on.
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"BRCM_LEGACY_UPGRADE": "off"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_with_the_upgrade_guidance_on_they_are_the_guidance(self):
        from brcm_mcp import targets as T
        with mock.patch.dict(os.environ, {"BRCM_LEGACY_UPGRADE": "on"}):
            for q in self.EARLIER:
                for tool in ("ops_query", "logs_query", "logs_incident", "vcenter_query"):
                    with self.subTest(q=q, tool=tool):
                        lab = Estate()
                        out = lab.ask(tool, q)
                        self.assertEqual(out.get("error"), "legacy_cause_upgrade", out.get("reply", "")[:80])
                        # Only ks-vcs7's copy; no merge, no product.
                        self.assertEqual(lab.calls + lab.vc8.calls, [])
                        # Its alarms and the document search (side by side: any order).
                        self.assertEqual(sorted(c[0] for c in lab.vc7.calls),
                                         sorted([T.ALARM_QUESTION] + list(T.UPGRADE_QUESTIONS)))

    def test_the_sentences_are_issue_words_beside_a_legacy_name(self):
        Estate()
        for q in self.EARLIER:
            with self.subTest(q=q):
                # The pick alone says yes -- which is why it cannot decide the gate by itself.
                self.assertIsNotNone(issues_pick("ops_query", q, {}, MOUNTED))
                self.assertNotEqual(pre_route("ops_query", q, {}, None, MOUNTED)[:1],
                                    [(issues.ROUTE, "issues summary of one infrastructure")])

    def test_they_are_refused_as_before_and_no_product_is_asked(self):
        for q in self.EARLIER:
            for tool in ("ops_query", "logs_query", "logs_incident"):
                with self.subTest(q=q, tool=tool):
                    lab = Estate()
                    out = lab.ask(tool, q)
                    self.assertEqual(out.get("error"), "legacy_vcenter_only", out.get("reply", "")[:80])
                    self.assertEqual(lab.calls + lab.vc7.calls + lab.vc8.calls, [])

    def test_vcenter_query_keeps_the_copys_own_answer(self):
        for q in self.EARLIER:
            with self.subTest(q=q):
                lab = Estate()
                on = lab.text("vcenter_query", q)
                self.assertEqual(lab.products(), [])                  # the mounted Operations, Logs, vCenter: not asked
                self.assertNotIn(json.loads(on).get("used", {}).get("source"), ("gateway-incident", "gateway-issues"))
                with mock.patch.dict(os.environ, {"BRCM_ISSUES_ASK": "off"}):
                    self.assertEqual(still(on), still(Estate().text("vcenter_query", q)))

    def test_the_neighbours(self):
        lab = Estate()
        out = lab.ask("ops_query", "ks-vcs7 주요 이슈 정리해줘")
        self.assertEqual((out["used"]["source"], out["used"]["scope"]), ("gateway-issues", "vcenter-only"))
        self.assertEqual(lab.ask("ops_query", "ks-vcs7 응답없음 원인 분석").get("error"), "legacy_vcenter_only")
        self.assertEqual(lab.ask("ops_query", "esx11 응답없음 원인 분석")["used"]["source"], "gateway-incident")


class TestAFamilyIsChosenOnlyInTheOverviewsShape(EstateCase):
    """R718-2: "VCF 인프라 …", "레거시 환경 …" choose; the family word anywhere does not."""

    NOT_A_CHOICE = ("vSphere HA 문제 정리해줘", "vSphere DRS 문제 정리", "vSphere Client 뭐가 문제야", "vSphere vMotion 이슈 정리",
                    "레거시 장비 문제 정리", "vSphere 9 환경 문제 정리", "vSphere 8 환경 주요 이슈 정리해줘",
                    "VCF 말고 다른 인프라 주요 이슈 정리해줘", "VCF 5 환경 주요 이슈 정리해줘", "VCF 와 레거시 주요 이슈",
                    "VCF 환경과 레거시 환경 주요 이슈 정리해줘", "VCF 99 환경 주요 이슈 정리해줘",
                    # the family set aside (review 2, R718r2-1)
                    "VCF 인프라가 아닌 환경 주요 이슈 정리", "VCF 환경 말고 다른 인프라 주요 이슈 정리해줘",
                    "레거시 환경 빼고 주요 이슈 정리해줘")

    def asked(self, lab, q, tool="ops_query"):
        out = lab.ask(tool, q)
        self.assertEqual(out["used"]["source"], issues.ASK_SOURCE, out["reply"][:80])
        self.assertEqual(lab.calls + lab.vc7.calls + lab.vc8.calls, [])

    def test_with_one_vcf_and_one_legacy(self):
        for q in self.NOT_A_CHOICE:
            with self.subTest(q=q):
                self.asked(Estate(legacy=("ks-vcs7",)), q)

    def test_the_sentences_that_choose(self):
        lab = Estate(legacy=("ks-vcs7",))
        for q, first in ((THE_SENTENCE, f"{SDDC} 인프라 주요 이슈 -- "), ("VCF 9 환경 주요 이슈 정리해줘", f"{SDDC} 인프라 주요 이슈 -- "),
                         ("레거시 환경 주요 이슈 정리해줘", VCS7), ("vSphere 7 환경 주요 이슈 정리해줘", VCS7),
                         ("vSphere 7.0 인프라 주요 이슈 정리해줘", VCS7)):
            with self.subTest(q=q):
                out = lab.ask("ops_query", q)
                self.assertEqual(out["used"]["source"], "gateway-issues")
                self.assertTrue(out["reply"].startswith(first), out["reply"][:80])
                self.assertEqual(out["used"].get("infra", SDDC), first.split(" ")[0])

    def test_with_two_legacy_the_family_is_a_question_and_a_version_chooses(self):
        lab = Estate()
        self.asked(lab, "레거시 환경 주요 이슈 정리해줘")
        self.asked(lab, "vSphere 환경 주요 이슈 정리해줘")
        # 11-18: the version word may stand before the number, as infra.py reads it.
        for q in ("vSphere 8 환경 주요 이슈 정리해줘", "vSphere 버전8 환경 주요 이슈 정리해줘"):
            out = lab.ask("ops_query", q)
            self.assertTrue(out["reply"].startswith(f"{VCS8} (vSphere 8.0) 인프라의 주요 이슈"), (q, out["reply"][:80]))
        self.assertEqual(lab.vc7.calls, [])
        self.assertTrue(lab.ask("vcenter_query", THE_SENTENCE)["reply"].startswith(f"{SDDC} 인프라 주요 이슈 -- "))

    def test_a_version_that_was_not_read_is_a_question(self):
        self.asked(Estate(legacy=("ks-vcs7",), broken=RuntimeError("vCenter unreachable")), "vSphere 7 환경 주요 이슈 정리해줘")
        # ks-vcs8 says 8.0, ks-vcs7 says nothing: it may be an 8 too, so "the vSphere 8 one" is not known to be one.
        self.asked(Estate(broken=RuntimeError("vCenter unreachable")), "vSphere 8 환경 주요 이슈 정리해줘")

    def test_a_vcenter_nothing_says_is_vcf_is_of_neither_family(self):
        # No OPS_HOST and no BRCM_PRIMARY_PLATFORM: the mounted vCenter is 미확인 (infra.UNSURE). It is not the VCF
        # "VCF 인프라" names, and it may be the vSphere "vSphere 환경" names: both are still the question.
        for q in (THE_SENTENCE, "VCF 인프라 주요 이슈 정리해줘", "vSphere 환경 주요 이슈 정리해줘", "레거시 환경 주요 이슈 정리해줘",
                  "vSphere 7 환경 주요 이슈 정리해줘"):
            with self.subTest(q=q):
                os.environ.pop("OPS_HOST", None)
                os.environ.pop("BRCM_PRIMARY_PLATFORM", None)
                from brcm_mcp import infra
                lab = Estate(legacy=("ks-vcs7",), primary=False)
                self.assertEqual([i.platform for i in infra.infras(infra._no_call)], [infra.UNSURE, infra.LEGACY])
                self.asked(lab, q)


class TestWhatTheReviewsMutantsChanged(EstateCase):
    """The six changes review round 1 made that no test noticed."""

    def second_instance(self, lab, n, broken=()):
        """A second VCF instance of `n` domains the mounted products do not read: (its name, its vCenters)."""
        import test_legacy_targets as LT
        from brcm_mcp import fleet, infra
        from brcm_mcp import targets as T
        name, copies = "ks-sddc5-mgr.rainbow.lab", []
        for i in range(n):
            copies.append(LT.vcenter(f"s5vc{i}", [("cl", 1, "green")], "8.0.3.00400",
                                     broken=RuntimeError("vCenter unreachable") if i in broken else None))
            lab.targets.append(fleet.Target(fleet.Domain(
                name, f"s5-d{i:02d}", "VI", vcenter=fleet.Account(f"ks-s5vc{i}.rainbow.lab", "u", "p")),
                servers={"vcenter": copies[-1]}))
        infra.configure(lab.targets)
        T.configure(lab.targets)
        return name, copies

    def test_at_most_four_vcenters_of_one_infrastructure_are_asked(self):
        lab = Estate(legacy=())
        name, copies = self.second_instance(lab, 5)
        out = lab.ask("ops_query", f"{name} 주요 이슈 정리해줘")
        self.assertEqual(out["used"]["scope"], "vcenter-only", out["reply"][:80])
        self.assertEqual(issues.VC_ONLY_SITES, 4)
        self.assertEqual(sum(1 for c in copies if c.calls), 4)
        self.assertIn("vCenter 1대는 묻지 않음(한 번에 4대까지).", out["reply"])
        self.assertEqual(lab.calls, [])

    def test_the_first_sentence_counts_the_vcenters_not_read(self):
        lab = Estate(legacy=())
        name, _copies = self.second_instance(lab, 2, broken=(1,))
        out = lab.ask("ops_query", f"{name} 주요 이슈 정리해줘")
        self.assertIn("(vCenter 2대 중 1대는 읽지 못함)", out["reply"].split("\n")[0])
        self.assertTrue(out["ok"])

    def test_a_chip_is_left_only_for_an_infrastructure_its_sentence_opens(self):
        import test_legacy_targets as LT
        from brcm_mcp import infra
        lab = Estate()
        # A name under three letters names nothing in a sentence (infra._labels): its chip would ask something else.
        infra.configure(lab.targets + [LT.legacy("v6", LT.vcenter("v6", [("cl", 1, "green")], "6.7.0.50000"))])
        out = lab.ask("ops_query", PLAIN)
        self.assertEqual(out["used"]["source"], issues.ASK_SOURCE)
        self.assertIn(" v6(", out["reply"])                               # named, with no chip
        self.assertEqual(out["next"], [f"{n} 주요 이슈 정리해줘" for n in (SDDC, VCS8, VCS7)])

    def test_the_question_leaves_no_product_to_continue(self):
        # The question read nothing of Operations: "나머지 보여줘" after it is not Operations' next alert level.
        lab = Estate()
        self.is_question(lab.ask("vcenter_query", PLAIN))
        lab.forget()
        lab.text("vcenter_query", "나머지 보여줘")
        self.assertNotIn("ops_query", lab.products())
        # After an answer that did read Operations' list, it is (as on main).
        lab.ask("vcenter_query", THE_SENTENCE)
        lab.forget()
        lab.text("vcenter_query", "나머지 보여줘")
        self.assertIn("ops_query", lab.products())

    def test_the_product_chips_stay_ahead_of_the_drawings_at_the_cap(self):
        # R718-4: the name makes the first line longer; at 2,800 the overlap's chip went and three chart chips stayed.
        out = Estate().ask("ops_query", THE_SENTENCE)
        chips = out["next"]
        self.assertIn("esx11.rainbow.lab 왜 문제야?", chips)
        drawn = [i for i, c in enumerate(chips) if "그려줘" in c]
        self.assertTrue(drawn and min(drawn) > chips.index("나머지 보여줘"), chips)
        self.assertLessEqual(issues.wire_len(out), 2800)
        # With one infrastructure the chips are main's, whatever attach() gave up.
        self.assertEqual(Estate(legacy=()).ask("ops_query", THE_SENTENCE)["next"], Lab().ask("ops_query", THE_SENTENCE)["next"])



class TestANameSetAsideIsNoChoice(EstateCase):
    """#768 G-63 (review R778-5): "ks-sddc9-mgr 환경 말고 다른 인프라 주요 이슈" answered the issues of the one it set aside.
    A sentence that names an infrastructure and sets something aside asks back, as the family shape does (R718r2-1) --
    two names too: which one is meant is a reading this does not make."""

    SET_ASIDE = ("ks-sddc9-mgr 환경 말고 다른 인프라 주요 이슈", "ks-sddc9-mgr 환경 말고 다른 인프라 주요 이슈 정리해줘",
                 f"{SDDC} 말고 다른 인프라 주요 이슈 정리해줘", "ks-vcs7 빼고 주요 이슈 정리해줘", "ks-vcs7 은 빼고 주요 이슈",
                 "ks-vcs7 제외하고 주요 이슈 정리해줘", "ks-vcs8 말고 주요 이슈 정리해줘", "ks-vcs7 이 아닌 인프라 주요 이슈 정리해줘",
                 # two names: was the vCenter-tools-only reply on Operations and query_failed on vCenter
                 "ks-vcs7 말고 ks-vcs8 주요 이슈 정리해줘", "ks-vcs7 대신 ks-vcs8 주요 이슈 정리해줘")

    def test_a_name_set_aside_asks_which_infrastructure(self):
        for q in self.SET_ASIDE:
            for tool in ("ops_query", "vcenter_query", "logs_query"):
                with self.subTest(q=q, tool=tool):
                    lab = Estate()
                    out = lab.ask(tool, q)
                    self.is_question(out)
                    self.assertEqual(lab.calls + lab.vc7.calls + lab.vc8.calls, [])
                    self.assertIsNone(issues.named_pick(q))
        # The model's `name` beside a sentence that sets aside: no pick either.
        lab = Estate()
        self.is_question(lab.ask("ops_query", "말고 다른 인프라 주요 이슈 정리해줘", name="ks-sddc9-mgr"))

    def test_a_name_chosen_is_still_that_infrastructure(self):
        for q, first in (("ks-vcs7 주요 이슈 정리해줘", VCS7), ("ks-vcs8 주요 이슈 정리해줘", VCS8),
                         ("ks-sddc9-mgr 주요 이슈 정리해줘", SDDC)):
            with self.subTest(q=q):
                out = Estate().ask("ops_query", q)
                self.assertNotEqual(out["used"]["source"], issues.ASK_SOURCE)
                self.assertTrue(out["reply"].startswith(first), out["reply"][:80])
        # Not the summary once the name is out: the legacy gate as on main.
        self.assertEqual(Estate().ask("ops_query", "ks-vcs7 주요 이슈 말고 알람만 보여줘").get("error"), "legacy_vcenter_only")
        self.assertIsNone(issues_pick("ops_query", "ks-vcs7 주요 이슈 말고 알람만 보여줘", {}, MOUNTED))

    def test_words_that_filter_the_answer_set_no_name_aside(self):
        # Review R780-2: the set-aside words anywhere in the sentence asked back where main answered for the name.
        Estate()
        for q in ("ks-vcs7 주요 이슈 정리해줘 warning 은 제외", "ks-vcs7 주요 이슈 중 정상이 아닌 것만 정리해줘",
                  "ks-vcs7 주요 이슈 정리해줘 (ack 된 것 제외)", "ks-vcs7 주요 이슈 요약해줘, 길게 말고",
                  "ks-vcs7 main issues without charts", "ks-vcs7 주요 이슈 정리해줘 차트는 필요 없어"):
            with self.subTest(q=q):
                self.assertIsNone(issues.set_aside(q))
                found = issues_pick("ops_query", q, {}, MOUNTED)
                self.assertIsNotNone(found)
                self.assertIsNotNone(found[0])
        out = Estate().ask("ops_query", "ks-vcs7 주요 이슈 정리해줘 warning 은 제외")
        self.assertNotEqual(out["used"]["source"], issues.ASK_SOURCE)
        self.assertTrue(out["reply"].startswith(VCS7), out["reply"][:80])
        # English sets aside before the name.
        for q in ("except ks-vcs7 주요 이슈 정리해줘", "all but ks-vcs7 main issues"):
            with self.subTest(q=q):
                self.assertIsNotNone(issues.set_aside(q))
        # A bare "but" before the name chooses it (review R780r2-2).
        self.assertIsNone(issues.set_aside("nothing but ks-vcs7 주요 이슈"))
        # The name beside a sentence that only filters: no question back (review R780r2-3).
        self.assertIsNone(issues.set_aside("주요 이슈 정리해줘 차트는 빼고", "ks-vcs7"))
        self.assertIsNotNone(issues.set_aside("말고 다른 인프라 주요 이슈 정리해줘", "ks-vcs7"))

    def test_how_the_estate_is_keeps_mains_neighbours(self):
        # Review R780-1: the allow-list of #768 G-53 sent 94 neighbours of "상태 어때?" from the summary to no_match.
        from brcm_mcp.handover import asks_fleet_fine
        for q in ("저희 상태 어때요?", "요즘 인프라 상태 어때?", "오늘 상태 어때?", "혹시 인프라 상태 괜찮아?",
                  "인프라 상태가 어떤지 궁금해", "상태어때", "인프라상태어때", "운영 환경 상태 어때?", "프로덕션 상태 어때?",
                  "prod 상태 어때?", "사이트 상태 어때?", "DC 상태 어때?", "클라우드 상태 어때?", "장비 상태 어때?",
                  "서버들 상태 어때?", "vSphere 환경 상태 어때?", "플릿 상태 어때?", "Fleet 상태 어때?", "대체로 상태 괜찮아?"):
            with self.subTest(q=q):
                self.assertTrue(asks_fleet_fine(q))
                self.assertTrue(asks_for_issues("ops_query", q, {}, MOUNTED))
        # The admin 11-22: asked whether the fleet is fine, the summary answers.
        self.assertTrue(asks_for_issues("ops_query", "Fleet 상태 괜찮아?", {}, MOUNTED))
        # Review R780r2-1: a word no list has is main's answer, not no_match.
        for q in ("인프라 상태가 어때 보여?", "인프라 상태 어떤지 보여줘", "인프라 상태 어떤지 정리해줘", "일단 상태 어때?",
                  "우리 회사 전산 상태 어때?", "현재 저희 인프라 상태 어떤지 확인 부탁드립니다", "가상화 인프라 상태 어때?",
                  "overall 인프라 상태 어때?", "개발 환경 상태 어때?", "DR 사이트 상태 어때?", "본사 상태 어때?"):
            with self.subTest(q=q):
                self.assertTrue(asks_for_issues("ops_query", q, {}, MOUNTED))
        # Review R780r3-1: the estate's state, whatever else the sentence mentions; "연결된" is the fleet's adjective.
        for q in ("연결된 인프라 상태 어떤지 보여줘", "VCF Operations 기준으로 전체 상태 어때?", "vMotion 이후 인프라 상태 어떤지 알려줘",
                  "tools 말고 인프라 상태 어때?", "하드웨어 포함해서 전체 상태 어때?", "HA 구성된 인프라 상태 어때?",
                  "드라이버 업데이트 후 인프라 상태 어때?", "DNS 바꾼 뒤 인프라 상태 어때?", "PowerCLI 로 보면 상태 어때?",
                  "연결돼 있는 것들 상태 어때?"):
            with self.subTest(q=q):
                self.assertTrue(asks_for_issues("ops_query", q, {}, MOUNTED))
        self.assertFalse(asks_for_issues("ops_query", "연결 상태 어때?", {}, MOUNTED))
        # A's review A780-1: the estate word right after a product's subject measures that subject.
        for q in ("스냅샷 전체 상태 어때?", "DRS 전체 상태 어때?", "하드웨어 전체 상태 어때?", "HA 시스템 상태 어때?",
                  "SDDC Manager 시스템 상태 어때?", "Tier-0 전체 상태 어때?", "NTP 환경 상태 어때?", "DNS 전체 상태 어떤지 알려줘",
                  "전원 시스템 상태 어때?", "복제 환경 상태 어때?", "Operations 시스템 상태 어때?", "스냅샷의 전체 상태 어때?"):
            with self.subTest(q=q):
                self.assertFalse(asks_for_issues("ops_query", q, {}, MOUNTED))
        for q in ("스냅샷 정리 후 전체 상태 어때?", "DRS 켠 뒤 환경 상태 어때?", "펌웨어 올린 뒤 시스템 상태 어때?",
                  "스냅샷이랑 전체 상태 어때?"):
            with self.subTest(q=q):
                self.assertTrue(asks_for_issues("ops_query", q, {}, MOUNTED))
        for q in ("스냅샷 상태 어때?", "DRS 상태 어때?", "NTP 상태 어때?", "Tier-0 상태 어때?", "HA 상태 어때?",
                  "SDDC Manager 상태 어때?", "esx11 상태 어때?", "ks-vcs7 상태 어때"):
            with self.subTest(q=q):
                self.assertFalse(asks_for_issues("ops_query", q, {}, MOUNTED))

    def test_the_words_are_read_with_the_names_taken_out(self):
        from brcm_mcp import infra
        estate = [infra.Infra("dc-not-01.lab", infra.LEGACY, []), infra.Infra("ks-vcs7.rainbow.lab", infra.LEGACY, [])]
        self.assertIsNone(issues.set_aside("dc-not-01 주요 이슈 정리해줘", "", estate))
        self.assertEqual(issues.named_pick("dc-not-01 주요 이슈 정리해줘", "", estate)[0], estate[0])
        self.assertEqual(issues.set_aside("dc-not-01 말고 주요 이슈", "", estate), "말고 주요 이슈")
        # Nothing named: not this rule's (the family shape and the two-clause rule have their own).
        self.assertIsNone(issues.set_aside("VCF 환경 말고 다른 인프라 주요 이슈", "", estate))


class TestTheFamilyPickIsStricterThanTheKindAnswer(unittest.TestCase):
    """BACKLOG #115: family_pick picks a version as the infrastructure overview's kind answer does (infra._by_version),
    and is stricter after it -- the overview may list what matched and say what it left out, the summary must know the
    one infrastructure or ask. Held here against the rows themselves (no lab), so the difference outlives the day the
    two share the picking."""

    Q8, Q9 = "vSphere 8 환경 주요 이슈 정리해줘", "VCF 9 환경 주요 이슈 정리해줘"

    @staticmethod
    def one(name, platform):
        from brcm_mcp import infra
        return infra.Infra(f"{name}.lab", platform, [infra.Site(name, platform, call=1)])

    def pick(self, q, *read):
        """family_pick's answer (the name chosen, or None) for the estate `read` -- (name, platform, version or None) --
        the read it made (the mock), and what infra._by_version chose of the same rows."""
        import asyncio
        from brcm_mcp import infra
        estate = [self.one(name, platform) for name, platform, _ in read]
        rows = [infra.list_row(i, [{"release": v, "connected": True} if v else {"error": "TimeoutError"}])
                for i, (_, _, v) in zip(estate, read)]
        with mock.patch.object(infra, "read_rows", mock.AsyncMock(return_value=(rows, {}))) as reader:
            found = asyncio.run(issues.family_pick(q, estate))
            # The whole estate is read, not the family's part of it: the answer that follows reads the same rows,
            # and a narrower read here would be a second set of calls (review of #1047, P3-2).
            for read_call in reader.await_args_list:
                self.assertIs(read_call.args[0], estate)
            # What the overview's kind answer picks from the same rows, for the same kind ("vSphere 8 환경 보여줘").
            kind = infra.pick_of(q.split(" 주요")[0] + " 보여줘", estate)
            chosen = asyncio.run(infra._by_version(kind, estate)) if kind and kind.major is not None else None
        if found is not None:
            self.assertEqual(found[1], q)
        return (found[0].name if found else None), reader, chosen

    def lab(self, vcf="9.1.1.0", vc7="7.0.3.01800", vc8="8.0.3.00400"):
        from brcm_mcp import infra
        return (("sddc9", infra.VCF, vcf), ("vcs7", infra.LEGACY, vc7), ("vcs8", infra.LEGACY, vc8))

    def test_one_of_the_version_is_chosen_with_one_read(self):
        name, reader, _ = self.pick(self.Q8, *self.lab())
        self.assertEqual(name, "vcs8.lab")
        self.assertEqual(reader.await_count, 2)      # family_pick's one read, and this test's own _by_version
        self.assertEqual(self.pick(self.Q9, *self.lab())[0], "sddc9.lab")
        self.assertEqual(self.pick("vSphere 8.0 인프라 주요 이슈", *self.lab())[0], "vcs8.lab")
        self.assertIsNone(self.pick("vSphere 8.5 인프라 주요 이슈", *self.lab())[0])

    def test_an_unread_one_of_the_family_is_a_question_where_the_overview_lists(self):
        # ks-vcs7 said nothing: the overview shows ks-vcs8 and says it left one out; the summary does not know that
        # ks-vcs8 is "the vSphere 8 one".
        name, _, chosen = self.pick(self.Q8, *self.lab(vc7=None))
        self.assertIsNone(name)
        self.assertEqual([r.infra.name for r in chosen.match], ["vcs8.lab"])
        self.assertEqual([r.infra.name for r in chosen.unread], ["vcs7.lab"])
        # ... also when the unread one is the only one of the family, and when the one asked for is the unread one.
        self.assertIsNone(self.pick("vSphere 7 환경 주요 이슈", *self.lab(vc7=None))[0])
        self.assertIsNone(self.pick(self.Q9, *self.lab(vcf=None))[0])

    def test_an_unread_one_of_the_other_family_is_not_a_doubt(self):
        self.assertEqual(self.pick(self.Q8, *self.lab(vcf=None))[0], "vcs8.lab")
        self.assertEqual(self.pick(self.Q9, *self.lab(vc7=None, vc8=None))[0], "sddc9.lab")

    def test_two_or_none_of_the_version_is_a_question(self):
        from brcm_mcp import infra
        two = self.lab() + (("vcs8b", infra.LEGACY, "8.0.2.00100"),)
        name, _, chosen = self.pick(self.Q8, *two)
        self.assertIsNone(name)
        self.assertEqual(len(chosen.match), 2)
        self.assertIsNone(self.pick("vSphere 9 환경 주요 이슈", *self.lab())[0])     # the only 9 is VCF
        self.assertIsNone(self.pick("vSphere 6 환경 주요 이슈", *self.lab())[0])

    def test_one_of_no_known_family_is_a_question_before_anything_is_read(self):
        from brcm_mcp import infra
        # The overview answers for ks-vcs8 and names the doubt (it may be of the family, at that version or unread);
        # the summary asks, whatever the 미확인 one's version -- and without asking a vCenter its version.
        for version in ("8.0.3.00400", "7.0.3.01800", None):
            with self.subTest(version=version):
                read = (("mounted", infra.UNSURE, version), ("vcs7", infra.LEGACY, "7.0.3.01800"), ("vcs8", infra.LEGACY, "8.0.3.00400"))
                name, reader, chosen = self.pick(self.Q8, *read)
                self.assertIsNone(name)
                self.assertEqual(reader.await_count, 1)      # this test's own _by_version alone
                self.assertEqual([r.infra.name for r in chosen.match], ["vcs8.lab"])
                self.assertEqual(bool(chosen.unsure), version != "7.0.3.01800")
        self.assertIsNone(self.pick("레거시 환경 주요 이슈", ("mounted", infra.UNSURE, "9.1.1.0"), ("vcs7", infra.LEGACY, "7.0.3.01800"))[0])

    def test_a_family_alone_reads_nothing(self):
        from brcm_mcp import infra
        name, reader, _ = self.pick("VCF 인프라 주요 이슈 정리해줘", *self.lab(vcf=None))
        self.assertEqual((name, reader.await_count), ("sddc9.lab", 0))
        self.assertIsNone(self.pick("레거시 환경 주요 이슈", *self.lab())[0])
        self.assertEqual(self.pick("레거시 환경 주요 이슈", ("sddc9", infra.VCF, None), ("vcs7", infra.LEGACY, None))[0], "vcs7.lab")
        # A number that is no version is not read for either.
        name, reader, _ = self.pick("VCF 99 환경 주요 이슈 정리해줘", *self.lab())
        self.assertEqual((name, reader.await_count), (None, 0))

    def test_the_number_beside_vcf_is_its_generation(self):
        from brcm_mcp import infra
        read = (("sddc9", infra.VCF, "9.1.1.0"), ("sddc5", infra.VCF, "8.0.3.00400"), ("vcs8", infra.LEGACY, "8.0.3.00400"))
        self.assertEqual(self.pick("VCF 5 환경 주요 이슈", *read)[0], "sddc5.lab")
        self.assertEqual(self.pick("VCF 5.2 환경 주요 이슈", *read)[0], "sddc5.lab")     # the minor of a generation before 9 is not told apart
        self.assertIsNone(self.pick("VCF 8 환경 주요 이슈", *read)[0])                    # no such generation
        self.assertEqual(self.pick("vSphere 8 환경 주요 이슈", *read)[0], "vcs8.lab")    # the VCF on vCenter 8 is no vSphere 8
        self.assertEqual(self.pick("VCF 9.1 환경 주요 이슈", *read)[0], "sddc9.lab")
        self.assertIsNone(self.pick("VCF 9.0 환경 주요 이슈", *read)[0])

# ---- an infrastructure only its vCenter is asked about (158, 2026-12-28): "ks-vcs8 주요 이슈 정리해줘" said "트리거된 알람 0개" while the
# same vCenter's cluster list said "상태 주의: dev-cl01"; "레거시 환경 주요 이슈 정리해줘" offered the VCF too.
VCS8_ASK = "ks-vcs8 주요 이슈 정리해줘"


def silent_vcs8(clusters, silent=True):
    """The estate with ks-vcs8 holding `clusters` and, when `silent`, no triggered alarm."""
    import test_legacy_targets as LT
    made = LT.vcenter

    def vcenter(tag, given, version, **kw):
        if tag != "vc8":
            return made(tag, given, version, **kw)

        async def none(self):
            return []
        with mock.patch.object(LT.VC_DEMO.Vim, "collect_triggered_alarms", none) if silent else mock.MagicMock():
            return made(tag, clusters, version, **kw)
    with mock.patch.object(LT, "vcenter", vcenter):
        return Estate()


class TestAClusterThatIsRedWithoutAnAlarm(EstateCase):
    def test_it_is_named_beside_the_zero_alarms(self):
        made = silent_vcs8([("dev-cl01", 2, "red"), ("dev-cl02", 2, "green")])
        out = made.ask("ops_query", VCS8_ASK)
        first = out["reply"].split("\n")[0]
        self.assertEqual(first, f"{VCS8} 인프라의 주요 이슈 — vCenter 트리거된 알람 0개, 클러스터 상태 주의 1개: "
                                "dev-cl01(red); 이 인프라에서 읽을 수 있는 것은 vCenter 알람과 클러스터 상태뿐입니다.")
        self.assertIn("- 클러스터 상태(overallStatus) 주의: dev-cl01(red) — ", out["reply"])
        self.assertEqual(out["next"][:2], ["ks-vcs8 클러스터 목록 보여줘", "ks-vcs8 트리거된 알람 보여줘"])
        self.assertEqual(made.vc8.calls, [("vCenter 트리거된 알람 보여줘", ""), ("클러스터 목록 보여줘", "")])   # one more read
        self.assertEqual(made.calls + made.vc7.calls, [])

    def test_green_clusters_leave_the_answer_as_it_was(self):
        out = silent_vcs8([("dev-cl01", 2, "green")]).ask("ops_query", VCS8_ASK)
        self.assertTrue(out["reply"].split("\n")[0].endswith("vCenter 트리거된 알람 0개; 이 인프라에서 읽을 수 있는 것은 vCenter 알람뿐입니다."))
        self.assertNotIn("클러스터", out["reply"])
        self.assertEqual(out["next"][:2], ["ks-vcs8 트리거된 알람 보여줘", "ks-vcs8 호스트 목록 보여줘"])

    def test_with_alarms_nothing_more_is_read(self):
        made = silent_vcs8([("dev-cl01", 2, "red")], silent=False)
        made.ask("ops_query", VCS8_ASK)
        self.assertEqual(made.vc8.calls, [("vCenter 트리거된 알람 보여줘", "")])

    def test_clusters_that_were_not_read_are_not_called_fine(self):
        with mock.patch.object(issues, "CLUSTER_REQUEST", "데이터스토어 목록 보여줘"):
            reply = silent_vcs8([("dev-cl01", 2, "red")]).ask("ops_query", VCS8_ASK)["reply"]
        self.assertIn("- 클러스터 상태는 읽지 못함(정상이라는 뜻이 아님).", reply)
        self.assertIn("알람 0개; 이 인프라에서", reply)

    def test_the_verdict_over_it_is_not_fine(self):
        out = silent_vcs8([("dev-cl01", 2, "yellow")]).ask("ops_query", "ks-vcs8 인프라 상태 괜찮아?")
        from brcm_mcp import statefine
        self.assertEqual(out["used"]["verdict"], statefine.NOT_FINE)
        self.assertIn("클러스터 상태 주의 dev-cl01(yellow)", out["reply"].split("\n")[0])

    def test_the_users_list_of_that_vcenter_is_still_the_one_continued(self):
        # QA 12-28: the cluster read took the place of ks-vcs8's own VM list and "나머지" had nothing to continue.
        for clusters in ([("dev-cl01", 2, "red")], [("dev-cl01", 2, "green")], []):
            for ask in (VCS8_ASK, "ks-vcs8 인프라 상태 괜찮아?"):
                with self.subTest(clusters=clusters, ask=ask):
                    made = silent_vcs8(clusters)
                    made.ask("vcenter_query", "ks-vcs8 VM 목록 보여줘")
                    made.ask("ops_query", ask)
                    self.assertIn(("클러스터 목록 보여줘", ""), made.vc8.calls)
                    self.assertIn("16~30번째", str(made.ask("vcenter_query", "나머지 보여줘").get("headline")))
                    self.assertIn("31~45번째", str(made.ask("vcenter_query", "나머지 보여줘").get("headline")))

    def test_a_vcenter_without_a_cluster_was_read(self):
        self.assertNotIn("클러스터", silent_vcs8([]).ask("ops_query", VCS8_ASK)["reply"])

    def test_the_answer_keeps_the_cap(self):
        many = [(f"production-cluster-number-{i:03d}", 2, "red") for i in range(40)]
        for cap in ("600", "1500", "2800"):
            with self.subTest(cap=cap), mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": cap}):
                out = silent_vcs8(many).ask("ops_query", VCS8_ASK)
                # At 600 the smallest shape is past the cap with green clusters too; the red ones add one name to it.
                plain = issues.wire_len(silent_vcs8([("a", 1, "green")]).ask("ops_query", VCS8_ASK))
                self.assertLessEqual(issues.wire_len(out), max(int(cap), plain + 180))
                self.assertIn("클러스터 상태 주의 40개: production-cluster-number-000", out["reply"])


class TestTheKindTheSentenceSaid(EstateCase):
    def test_two_legacy_vcenters_are_the_whole_choice(self):
        for q in ("레거시 환경 주요 이슈 정리해줘", "vSphere 환경 주요 이슈 정리해줘", "레거시 인프라 주요 이슈 요약해줘", "레거시 환경의 주요 이슈 알려줘"):
            with self.subTest(q):
                made = Estate()
                out = made.ask("ops_query", q)
                self.is_question(out)
                self.assertEqual(out["next"], [f"{VCS8} 주요 이슈 정리해줘", f"{VCS7} 주요 이슈 정리해줘"])
                self.assertTrue(out["reply"].split("\n")[1].startswith("등록된 인프라 3개 중 레거시 환경 2개: "), out["reply"])
                self.assertNotIn(SDDC, out["reply"])
                self.assertEqual(made.calls + made.vc7.calls + made.vc8.calls, [])

    def test_any_doubt_still_offers_all(self):
        for q in (PLAIN, "vSphere HA 문제 정리해줘", "레거시 환경 말고 다른 인프라 주요 이슈", "VCF 말고 레거시 환경 주요 이슈", "레거시 장비 문제 정리해줘",
                  "레거시 환경 빼고 주요 이슈 정리해줘", "VCF 환경과 레거시 환경 주요 이슈", "vSphere 9 환경 문제 정리해줘",
                  "레거시 환경 포함 전체 주요 이슈 정리해줘", "레거시 환경까지 포함해서 주요 이슈 정리해줘", "레거시 환경 외 주요 이슈 정리해줘",
                  "레거시 환경은 이미 봤어, 주요 이슈 정리해줘", "레거시 환경은 정상이니 주요 이슈 정리해줘", "레거시 환경도 주요 이슈 정리해줘",
                  "레거시 환경 주요 이슈는 봤고 전체 주요 이슈 정리해줘", "전체에서 레거시 환경 주요 이슈 뺀 주요 이슈"):
            with self.subTest(q):
                self.assertEqual(len(Estate().ask("ops_query", q)["next"]), 3)


class TestReadingTheClusterList(unittest.TestCase):
    def test_a_cluster_past_the_table_keeps_its_name(self):
        got = issues.read_clusters({"headline": "**x** 클러스터 30개 — 호스트 2대. 상태 주의: a-cl.lab, b-cl.", "data": {
            "table": "| name | hosts | status |\n|---|---|---|\n| a-cl.lab | 2 | yellow |"}})
        self.assertEqual(got, {"bad": [("a-cl.lab", "yellow"), ("b-cl", "")]})

    def test_another_answer_is_not_read(self):
        for payload in (None, {}, {"error": "x", "headline": "클러스터 1개"}, {"headline": "데이터스토어 3개"}):
            self.assertIn("error", issues.read_clusters(payload))


if __name__ == "__main__":
    unittest.main()
