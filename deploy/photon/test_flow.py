"""brcm-setup flow on the lab chat of 2026-10-16 (deploy/photon/flow.py)."""
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import flow  # noqa: E402

CHAT = """### USER
vcenter 백업 상태

### ASSISTANT
마지막 백업 성공 시각은 다음과 같습니다.

| 컴포넌트(Component) | 마지막 백업(Last backup, KST) |
|---|---|
| NSX Manager | 2026-10-16 10:41 |
| vCenter | - |

vCenter 의 경우 Operations 를 통한 백업 기록이 확인되지 않습니다.

### USER
NSX Manager의 백업 상태도 확인해줘

### ASSISTANT
마지막 백업 성공 시각은 다음과 같습니다.

| 컴포넌트(Component) | 마지막 백업(Last backup, KST) |
|---|---|
| NSX Manager | 2026-10-16 10:41 |
| vCenter | - |

### USER
분산 스위치 설정 오류의 원인을 분석해줘

### ASSISTANT
정확한 원인 분석을 위해 해당 객체의 로그를 확인하는 것이 좋습니다.

### USER
VDS-ESX09의 로그를 보여줘

### ASSISTANT
수집된 로그가 없습니다.

### USER
분산 스위치 현황 정보 보여줘

### ASSISTANT
"""

BACKUP = ("마지막 백업 성공 시각은 다음과 같습니다.\n\n| 컴포넌트(Component) | 마지막 백업(Last backup, KST) |\n"
          "|---|---|\n| NSX Manager | 2026-10-16 10:41 |\n| vCenter | - |")


def call(ts, tool, request, reply="", name="", error="", routes=()):
    args = {"request": request}
    if name:
        args["name"] = name
    result = {"reply": reply} if reply else {}
    if error:
        result = {"error": error, "suggested_reply": "모르는 질문입니다(no route)."}
    return {"ts": ts, "time": "t", "tool": tool, "args": args, "routes": list(routes), "result": result, "ms": 5}


class TestFlow(unittest.TestCase):
    def report(self, calls):
        turns = flow.turns_from_text(CHAT)
        flow.attach(turns, calls)
        return turns, flow.findings(turns)

    def test_the_lab_chat_is_explained_turn_by_turn(self):
        calls = [call(100, "ops_query", "vcenter 백업 상태", BACKUP),
                 call(200, "ops_query", "NSX Manager의 백업 상태도 확인해줘", BACKUP),
                 call(400, "logs_query", "VDS-ESX09의 로그를 보여줘",
                      "로그(Logs) VDS-ESX09 10-15 ~ 10-16 KST: 0줄", name="VDS-ESX09"),
                 call(500, "vcenter_query", "분산 스위치 현황 정보 보여줘", error="no_match")]
        turns, flags = self.report(calls)
        self.assertEqual([len(t.calls) for t in turns], [1, 1, 0, 1, 1])
        text = [" ".join(f) for f in flags]
        self.assertIn("ADDED", text[0])                     # "vCenter 의 경우 ..." is the model's
        self.assertIn("SAME_AS_PREV: 1번", text[1])
        self.assertIn("REFERS_BACK", text[1])               # "...도 확인해줘"
        self.assertIn("NO_CALL", text[2])
        self.assertIn("ZERO_LINES", text[3])
        self.assertIn("EMPTY", text[4])
        self.assertIn("ERROR: vcenter_query -> no_match", text[4])
        self.assertIn("# summary:", flow.render(turns, "test"))

    def test_other_chats_and_reworded_calls_land_on_the_right_turn(self):
        # QA F1-F3: yesterday's same sentence in another session, a reworded call, a later chat.
        calls = [dict(call(-86400, "ops_query", "NSX Manager의 백업 상태도 확인해줘", BACKUP), session="old"),
                 dict(call(100, "ops_query", "vcenter backup status", BACKUP), session="s1"),
                 dict(call(200, "ops_query", "NSX Manager의 백업 상태도 확인해줘", BACKUP), session="s1"),
                 dict(call(300, "logs_incident", "distributed switch config error cause"), session="s1"),
                 dict(call(400, "logs_query", "VDS-ESX09의 로그를 보여줘"), session="s1"),
                 dict(call(401, "logs_query", "esx09 로그"), session="s1"),
                 dict(call(500, "vcenter_query", "분산 스위치 현황 정보 보여줘"), session="s1"),
                 dict(call(9000, "vcenter_query", "VM 목록 보여줘"), session="other")]
        turns = flow.turns_from_text(CHAT)
        flow.attach(turns, flow.window(calls, 0, None))
        got = [[c["args"]["request"] for c in t.calls] for t in turns]
        self.assertEqual(got, [["vcenter backup status"], ["NSX Manager의 백업 상태도 확인해줘"],
                               ["distributed switch config error cause"],
                               ["VDS-ESX09의 로그를 보여줘", "esx09 로그"], ["분산 스위치 현황 정보 보여줘"]])

    def test_refers_back_and_changed_lines(self):
        self.assertFalse(flow._REFERS_BACK.search("GPU 온도 알려줘"))
        self.assertFalse(flow._REFERS_BACK.search("esx08 속도 보여줘"))
        self.assertTrue(flow._REFERS_BACK.search("NSX Manager의 백업 상태도 확인해줘"))
        self.assertTrue(flow._REFERS_BACK.search("이 오류와 관련된 로그를 보여줘"))
        t = flow.Turn("vSAN 페이징", answer="vSAN 답은 한 번에 끝나요. 이름으로 좁혀 물어보세요",
                      calls=[call(1, "ops_query", "vSAN 페이징", "vSAN 답은 한 번에 끝납니다. 이름으로 좁혀 물어보세요(no paging).")])
        text = " ".join(flow.findings([t])[0])
        self.assertIn("CHANGED", text)
        self.assertNotIn("ADDED", text)

    def test_a_timed_chat_before_the_flow_log_falls_back_to_the_journal(self):
        from unittest import mock
        chat = {"chat": {"history": {"currentId": "a1", "messages": {
            "u1": {"id": "u1", "role": "user", "content": "vcenter 백업 상태", "timestamp": 1760580000, "parentId": None},
            "a1": {"id": "a1", "role": "assistant", "content": "표", "timestamp": 1760580001, "parentId": "u1"}}}}}
        # As read_journal now asks for it (-o short-iso): the journal's own time with its offset.
        line = ('2025-10-16T02:00:05+0000 vm brcm-mcp[1]: '
                '2025-10-16 02:00:05,100 INFO    vcenter_mcp.asgi: CALL ops_query {"request": "vcenter 백업 상태"}')
        seen = {}

        def fake(since, until=""):
            seen.update(since=since, until=until)
            return [line]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(flow, "read_journal", fake), \
                mock.patch.object(flow, "fetch_chat", lambda *a: chat), mock.patch("builtins.print"):
            flow.main(["--webui", "https://w", "--key", "k", "--chat", "c", "--log", os.path.join(d, "none"),
                       "-o", os.path.join(d, "r.txt")])
            with open(os.path.join(d, "r.txt"), encoding="utf-8") as fh:
                report = fh.read()
        self.assertTrue(seen["since"].startswith("@"))
        self.assertIn("CALL", report.split("=== [1]")[1])
        self.assertIn("journalctl", report.splitlines()[0])

    def test_a_cut_journal_line_keeps_its_request(self):
        line = ('2026-10-16 02:20:01,100 INFO    vcenter_mcp.asgi: CALL ops_query '
                '{"request": "아주 긴 질문 \\"인용\\" 끝", "query": "{\\"a\\": ...')
        got = flow.calls_from_journal([line])
        self.assertEqual(got[0]["args"]["request"], '아주 긴 질문 "인용" 끝')

    def test_without_any_call_on_record_no_call_is_not_claimed(self):
        _, flags = self.report([])
        self.assertFalse(any("NO_CALL" in f for fl in flags for f in fl))

    def test_the_flow_log_and_the_journal_are_read(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "flow.jsonl")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(call(2, "ops_query", "b")) + "\n")
                fh.write(json.dumps(dict(call(1, "ops_query", "a"), raw_client=True)) + "\n")
                fh.write("not json\n")
            with open(path + ".1", "w", encoding="utf-8") as fh:
                fh.write(json.dumps(call(0, "ops_query", "z")) + "\n")
            self.assertEqual([c["args"]["request"] for c in flow.calls_from_flow_log(path)], ["z", "b"])
        lines = [
            '2026-10-16 02:20:01,100 INFO    vcenter_mcp.asgi: CALL ops_query {"request": "vcenter 백업 상태"}',
            "2026-10-16 02:20:01,200 INFO    brcm_mcp.handover: handover: ops_query -> vcenter_query (x) for 'y'",
            '2026-10-16 02:21:01,100 INFO    vcenter_mcp.asgi: CALL ops_query {"request": "VCF 현황"}',
            '2026-10-16 02:21:01,101 WARNING vcenter_mcp.asgi: CALL ops_query -> error: {"error":"no_match"}']
        got = flow.calls_from_journal(lines)
        self.assertEqual([c["args"]["request"] for c in got], ["vcenter 백업 상태", "VCF 현황"])
        self.assertEqual(got[0]["routes"], ["handover ops_query -> vcenter_query (x) for 'y'"])
        self.assertIn("no_match", got[1]["result"]["error"])

    def test_a_json_export_is_matched_by_time(self):
        chat = {"chat": {"history": {"currentId": "a2", "messages": {
            "u1": {"id": "u1", "role": "user", "content": "VCF 현황", "timestamp": 100, "parentId": None},
            "a1": {"id": "a1", "role": "assistant", "content": "표", "timestamp": 101, "parentId": "u1"},
            "u2": {"id": "u2", "role": "user", "content": "이거 자세히", "timestamp": 200, "parentId": "a1"},
            "a2": {"id": "a2", "role": "assistant", "content": "", "timestamp": 201, "parentId": "u2"}}}}}
        turns = flow.turns_from_chat(chat)
        flow.attach(turns, [call(150, "ops_query", "VCF 현황", "표"), call(205, "ops_query", "완전히 다른 문장")])
        self.assertEqual([len(t.calls) for t in turns], [1, 1])

    def test_a_call_just_before_the_next_question_lands_on_one_turn(self):
        # Turn 2's window starts 2 s before its question; turn 1 used to run up to
        # the question itself, so a call at 199 was on both (false REWORDED/SAME_AS_PREV).
        turns = [flow.Turn("VCF 현황", answer="표", ts=100), flow.Turn("vSAN 현황", answer="표", ts=200)]
        left = flow.attach(turns, [call(150, "ops_query", "VCF 현황"), call(199, "ops_query", "vSAN 현황")])
        self.assertEqual([[c["ts"] for c in t.calls] for t in turns], [[150], [199]])
        self.assertEqual(left, [])

    def in_zone(self, zone):
        old = os.environ.get("TZ")
        os.environ["TZ"] = zone
        time.tzset()

        def back():
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()
        self.addCleanup(back)

    def test_since_and_journal_times_agree_outside_utc(self):
        # Review S1: journal times were read as UTC, --since as local time, so on a
        # VM in Asia/Seoul every call fell 9 h outside the window.
        self.in_zone("Asia/Seoul")
        q = '{"request": "vcenter 백업 상태"}'
        lines = [  # one without the journal's stamp (asctime = local), one with it (-o short-iso)
            f"2026-10-16 11:05:00,100 INFO    vcenter_mcp.asgi: CALL ops_query {q}",
            f"2026-10-16T11:05:10+09:00 vm brcm-mcp[1]: 2026-10-16 11:05:10,100 INFO    vcenter_mcp.asgi: CALL ops_query {q}"]
        epoch = 1792116300.0                                   # 2026-10-16 02:05:00 UTC = 11:05 KST
        got = flow.calls_from_journal(lines)
        self.assertEqual([c["ts"] for c in got], [epoch, epoch + 10])
        self.assertEqual(got[0]["time"], "2026-10-16T02:05:00Z")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(flow, "read_journal", lambda *a: lines), \
                mock.patch("builtins.print"):
            chat = os.path.join(d, "chat.txt")
            with open(chat, "w", encoding="utf-8") as fh:
                fh.write("### USER\nvcenter 백업 상태\n\n### ASSISTANT\n표\n")
            flow.main([chat, "--journal", "--since", "2026-10-16 11:00", "--until", "2026-10-16 11:30",
                       "-o", os.path.join(d, "r.txt")])
            with open(os.path.join(d, "r.txt"), encoding="utf-8") as fh:
                report = fh.read()
        self.assertEqual(report.split("=== [1]")[1].count("  CALL "), 2, report)

    def test_a_journal_stamp_with_its_offset_does_not_depend_on_the_zone(self):
        line = ('2026-10-16T02:05:00+0000 vm brcm-mcp[1]: 2026-10-16 02:05:00,100 INFO    x: '
                'CALL ops_query {"request": "a"}')
        for zone in ("UTC", "Asia/Seoul", "America/New_York"):
            self.in_zone(zone)
            self.assertEqual(flow.calls_from_journal([line])[0]["ts"], 1792116300.0, zone)


class TestAOneTurnChatEndsAtItsOwnSave(unittest.TestCase):
    """lab159 asks thirty questions in thirty one-turn chats about 5 s apart; with only the 180 s tail every chat took
    the calls of the next thirty, and each row of the 11-11 VKS run read ERROR, REWORDED and ZERO_LINES from other
    questions. The chat's own last save (`updated_at`) ends its window when it holds the answer."""

    def chat(self, answer="표", updated=106):
        return {"id": "c1", "updated_at": updated, "chat": {"history": {"currentId": "a1", "messages": {
            "u1": {"id": "u1", "role": "user", "content": "VKS 클러스터 상태 알려줘", "timestamp": 100, "parentId": None},
            "a1": {"id": "a1", "role": "assistant", "content": answer, "timestamp": 101, "parentId": "u1"}}}}}

    def test_the_save_time_is_read_in_seconds_or_milliseconds(self):
        self.assertEqual(flow.chat_end({"updated_at": 1762839006}), 1762839006)
        self.assertEqual(flow.chat_end({"updated_at": 1762839006000}), 1762839006)
        self.assertEqual(flow.chat_end([{"updated_at": 1762839006}]), 1762839006)      # a .json export is a list
        self.assertIsNone(flow.chat_end({}))
        self.assertIsNone(flow.chat_end({"updated_at": "x"}))

    def test_the_next_chats_calls_are_not_this_chats(self):
        data = self.chat()
        turns = flow.turns_from_chat(data)
        until = flow.chat_until(turns, flow.chat_end(data))
        self.assertEqual(until, 111)
        mine, next_chat = call(103, "ops_query", "VKS 클러스터 상태 알려줘", "표"), call(112, "ops_query", "Supervisor 노드 상태")
        flow.attach(turns, flow.window([mine, next_chat], 95, until))
        self.assertEqual([c["ts"] for c in turns[0].calls], [103])

    def test_an_empty_answer_keeps_the_long_tail(self):
        # nothing was saved after the question: updated_at is the creation, and cutting there would drop the turn's calls
        data = self.chat(answer="", updated=100)
        turns = flow.turns_from_chat(data)
        self.assertEqual(flow.chat_until(turns, flow.chat_end(data)), 100 + flow.TAIL_SECONDS)

    def test_a_save_before_the_question_is_not_the_end(self):
        data = self.chat(updated=50)
        turns = flow.turns_from_chat(data)
        self.assertEqual(flow.chat_until(turns, flow.chat_end(data)), 100 + flow.TAIL_SECONDS)

    def test_a_json_export_with_its_save_time_is_cut_the_same_way(self):
        folder = tempfile.mkdtemp()
        export, log = os.path.join(folder, "chat.json"), os.path.join(folder, "flow.jsonl")
        with open(export, "w", encoding="utf-8") as fh:
            json.dump([self.chat()], fh)
        with open(log, "w", encoding="utf-8") as fh:
            for c in (call(103, "ops_query", "VKS 클러스터 상태 알려줘", "표"), call(112, "ops_query", "Supervisor 노드 상태", "노드")):
                fh.write(json.dumps(c, ensure_ascii=False) + "\n")
        out = os.path.join(folder, "report.txt")
        with mock.patch("sys.stdout"):
            flow.main([export, "--log", log, "-o", out])
        text = open(out, encoding="utf-8").read()
        self.assertIn("VKS 클러스터 상태 알려줘", text)
        self.assertNotIn("Supervisor 노드 상태", text)


class TestAChatThatCannotBeRead(unittest.TestCase):
    """--webui: a refused or reshaped chat used to be a traceback or "no user turns", which lab159 read as no flags."""

    def run_flow(self, fetched, key="k"):
        shown = io.StringIO()
        fake = mock.Mock(side_effect=fetched) if isinstance(fetched, Exception) else mock.Mock(return_value=fetched)
        with mock.patch.object(flow, "fetch_chat", fake), contextlib.redirect_stdout(shown), contextlib.redirect_stderr(shown):
            try:
                code = flow.main(["--webui", "https://w", "--key", key, "--chat", "c1"])
            except SystemExit as exc:
                code = exc.code
        return code, shown.getvalue()

    def test_the_reason_is_said_as_a_flag_without_the_servers_words(self):
        import http.client
        import urllib.error
        for got, why in ((urllib.error.HTTPError("https://w/x", 401, "secret words", {}, None), "HTTP 401"),
                         (ValueError("Expecting value: secret words"), "JSON 아님"),
                         (urllib.error.URLError("secret words"), "연결 실패(URLError)"),
                         (http.client.IncompleteRead(b"secret words"), "연결 실패(IncompleteRead)"),
                         (None, "응답이 채팅 객체가 아님"), ({"id": "c1", "chat": {}}, "메시지 없음")):
            with self.subTest(why=why):
                code, shown = self.run_flow(got)
                self.assertEqual(code, 1)
                self.assertTrue(shown.startswith("UNREAD: 저장된 채팅을 읽지 못함 -- " + why), shown)
                self.assertNotIn("secret words", shown)

    def test_a_key_no_header_takes_is_not_shown(self):
        code, shown = self.run_flow({}, key="sk-0123\r")
        self.assertEqual(code, 2)
        self.assertNotIn("sk-0123", shown)


if __name__ == "__main__":
    unittest.main()
