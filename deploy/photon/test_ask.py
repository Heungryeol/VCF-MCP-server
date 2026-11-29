"""Offline tests for ask.py: question files, tool-call compaction, and the
Open WebUI flow against a local fake server (no network).

    cd deploy/photon && python3 -m unittest test_ask -v
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ask  # noqa: E402

# The fake server is on 127.0.0.1: a VM-wide http_proxy must not catch it.
os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"


class FakeWebUI(BaseHTTPRequestHandler):
    """Answers like the PAIS pipe on the lab: completion returns null, the
    reply lands later as another assistant message."""
    chats: dict = {}
    delay = 0.2
    deleted: list = []
    completions: list = []
    chips = None            # the follow-up task's answer: a list, or None for "disabled"
    chip_asks: list = []

    def log_message(self, *args):
        pass

    def _send(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"null")

    def do_GET(self):
        if self.path.startswith("/api/v1/models/model"):
            return self._send({"id": "m", "meta": {}})
        cid = self.path.rsplit("/", 1)[1]
        if cid not in self.chats:
            return self._send({"detail": "not found"}, 404)
        self._send({"id": cid, "chat": self.chats[cid]})

    def do_DELETE(self):
        cid = self.path.rsplit("/", 1)[1]
        if self.chats.pop(cid, None) is None:
            return self._send({"detail": "not found"}, 404)
        self.deleted.append(cid)
        self._send(True)

    def do_POST(self):
        body = self._body()
        if self.path == "/api/v1/chats/new":
            if "broken" in json.dumps(body, ensure_ascii=False):
                return self._send(None)              # a server that returns no chat
            cid = str(uuid.uuid4())
            self.chats[cid] = body["chat"]
            return self._send({"id": cid})
        if self.path.startswith("/api/v1/chats/") and self.path != "/api/v1/chats/new":
            cid = self.path.rsplit("/", 1)[1]
            if cid not in self.chats:
                return self._send({"detail": "not found"}, 404)
            self.chats[cid].update(body["chat"])             # the real server merges the top level only
            return self._send({"id": cid})
        if self.path == "/api/v1/tasks/follow_up/completions":
            self.chip_asks.append(body)
            if self.chips is None:
                return self._send({"detail": "Follow-up generation is disabled"})
            return self._send({"choices": [{"message": {"content": json.dumps({"follow_ups": self.chips},
                                                                              ensure_ascii=False)}}]})
        if self.path == "/api/chat/completions":
            cid, uid = body["chat_id"], body["user_message"]["id"]
            self.completions.append(body)

            def later():
                time.sleep(self.delay)
                nid = str(uuid.uuid4())
                self.chats[cid]["history"]["messages"][nid] = {
                    "id": nid, "role": "assistant", "parentId": uid, "done": True,
                    "timestamp": time.time(),
                    "content": '<details type="tool_calls" done="true" name="ops_query" '
                               'arguments="{&quot;request&quot;: &quot;x&quot;}" result="big">\n'
                               "</details>\nvSAN 클러스터 1개"}
            threading.Thread(target=later, daemon=True).start()
            return self._send(None)
        return self._send({"detail": "no"}, 404)


class TestParsing(unittest.TestCase):
    def test_follow_up_questions_are_shown(self):
        out = ask.shown({"reply": "알림 …", "next": ["esx10 vSAN 로그 보여줘"]}, raw=False)
        self.assertIn("이어서 물어볼 만한 것:\n- esx10 vSAN 로그 보여줘", out)

    def test_question_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:  # removed below
            f.write("# comment\n\nops_query | vSAN 상태 | ks-mgmt-cl01\nlogs_query | 로그 # 그대로\n그냥 질문\n")
        try:
            rows = ask.parse_file(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual(rows, [("ops_query", "vSAN 상태", "ks-mgmt-cl01"),
                                ("logs_query", "로그 # 그대로", ""), ("", "그냥 질문", "")])

    def test_tool_call_blocks_become_one_line(self):
        text = ('<details type="tool_calls" name="ops_query" arguments="{&quot;request&quot;: '
                '&quot;vSAN&quot;}" result="&quot;big&quot;">\n<summary>x</summary>\n</details>\n답')
        self.assertEqual(ask.compact_tool_calls(text), '[tool call] ops_query {"request": "vSAN"}\n답')

    def test_the_answer_is_found_where_the_server_saved_it(self):
        got = {"chat": {"history": {"currentId": "b", "messages": {
            "u": {"id": "u", "role": "user"},
            "a": {"id": "a", "role": "assistant", "content": ""},
            "b": {"id": "b", "role": "assistant", "parentId": "u", "content": "답", "timestamp": 2}}}}}
        self.assertEqual(ask.WebUI._answer(got, "u", "a")["content"], "답")
        got["chat"]["history"]["messages"]["a"]["content"] = "자리 표시자 답"
        self.assertEqual(ask.WebUI._answer(got, "u", "a")["content"], "자리 표시자 답")


class TestOutputItems(unittest.TestCase):
    def test_open_webui_0_10_output_is_read(self):
        # Lab 2026-10-15: done=True, content '', the answer under `output`.
        msg = {"role": "assistant", "content": "", "done": True, "output": [
            {"type": "function_call", "name": "ops_query", "arguments": '{"request": "vSAN 상태"}'},
            {"type": "function_call_output", "output": "{big json}"},
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "vSAN 클러스터 1개"}]}]}
        self.assertEqual(ask.message_text(msg), '[tool call] ops_query {"request": "vSAN 상태"}\nvSAN 클러스터 1개')
        self.assertEqual(ask.message_text({"content": "그대로"}), "그대로")


class _Server:
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeWebUI)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        FakeWebUI.chats.clear()


class TestWebUIFlow(_Server, unittest.TestCase):

    def test_a_background_answer_is_waited_for_and_deleted_on_request(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        old_log = ask.CHAT_LOG
        ask.CHAT_LOG = os.path.join(home, "chats")
        qfile = os.path.join(home, "q.txt")
        out = os.path.join(home, "out.txt")
        with open(qfile, "w", encoding="utf-8") as f:
            f.write("x | 질문 1\nx | 질문 2\n")
        argv = sys.argv
        sys.argv = ["ask.py", "-f", qfile, "--webui", self.base, "--key", "k", "--model", "m",
                    "-o", out, "--delete-every", "2", "--timeout", "20"]
        try:
            code = ask.main()
        finally:
            sys.argv, ask.CHAT_LOG = argv, old_log
        with open(out, encoding="utf-8") as handle:
            text = handle.read()
        self.assertEqual(code, 0)
        self.assertEqual(text.count("[tool call] ops_query"), 2)
        self.assertIn("vSAN 클러스터 1개", text)
        self.assertIn("# deleted 2/2 chat(s)", text)
        self.assertEqual(FakeWebUI.chats, {})


class TestWebUIChips(_Server, unittest.TestCase):
    """The pipe hides the follow-up list from the saved answer; ask.py reads the chips the UI shows."""

    def run_ask(self, *extra):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        old_log = ask.CHAT_LOG
        ask.CHAT_LOG = os.path.join(home, "chats")
        qfile, out = os.path.join(home, "q.txt"), os.path.join(home, "out.txt")
        with open(qfile, "w", encoding="utf-8") as f:
            f.write("VM 목록 보여줘\n")
        argv = sys.argv
        sys.argv = ["ask.py", "-f", qfile, "--webui", self.base, "--key", "k", "--model", "m", "-o", out,
                    "--timeout", "20", *extra]
        try:
            ask.main()
        finally:
            sys.argv, ask.CHAT_LOG = argv, old_log
        with open(out, encoding="utf-8") as handle:
            return handle.read()

    def tearDown(self):
        FakeWebUI.chips, FakeWebUI.chip_asks = None, []

    def test_the_chips_open_webui_shows_are_written_under_the_answer(self):
        FakeWebUI.chips = ["나머지 보여줘", "꺼져 있는 VM만 보여줘"]
        text = self.run_ask()
        self.assertIn("vSAN 클러스터 1개\n\n이어서 물어볼 만한 것:\n- 나머지 보여줘\n- 꺼져 있는 VM만 보여줘", text)
        asked = FakeWebUI.chip_asks[-1]
        self.assertEqual(asked["model"], "m")
        self.assertEqual(asked["messages"][0], {"role": "user", "content": "VM 목록 보여줘"})
        self.assertTrue(asked["chat_id"])

    def test_no_chips_is_said_and_a_disabled_task_adds_nothing(self):
        FakeWebUI.chips = []
        self.assertIn("이어서 물어볼 만한 것: (칩 없음)", self.run_ask())
        FakeWebUI.chips = None
        self.assertNotIn("이어서 물어볼", self.run_ask())

    def test_no_chips_flag(self):
        FakeWebUI.chips = ["x"]
        self.assertNotIn("이어서 물어볼", self.run_ask("--no-chips"))
        self.assertEqual(FakeWebUI.chip_asks, [])


class TestWebUIContinuation(_Server, unittest.TestCase):
    def test_a_question_starting_with_gt_continues_the_chat_before_it(self):
        """The demo's follow-ups in one conversation: ">" sends the next turn into the same chat, with
        the earlier turns in the completion's messages (admin, 2026-10-29)."""
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        old_log, ask.CHAT_LOG = ask.CHAT_LOG, os.path.join(home, "chats")
        qfile, out = os.path.join(home, "q.txt"), os.path.join(home, "out.txt")
        with open(qfile, "w", encoding="utf-8") as f:
            f.write("질문 1\n> 나머지 보여줘\n> 3번 구성도\n질문 2\n")
        FakeWebUI.chats.clear()
        FakeWebUI.completions.clear()
        argv = sys.argv
        sys.argv = ["ask.py", "-f", qfile, "--webui", self.base, "--key", "k", "--model", "m", "-o", out, "--timeout", "20"]
        try:
            code = ask.main()
        finally:
            sys.argv, ask.CHAT_LOG = argv, old_log
        self.assertEqual(code, 0)
        self.assertEqual(len(FakeWebUI.chats), 2)                       # two conversations, not four chats
        first = [c for c in FakeWebUI.chats.values() if c["title"] == "[ask] 질문 1"][0]
        roles = [m["role"] for m in first["history"]["messages"].values()]
        self.assertEqual(roles.count("user"), 3)                        # 질문 1, 나머지, 3번 구성도
        third = FakeWebUI.completions[2]
        self.assertEqual([t["role"] for t in third["messages"]], ["user", "assistant", "user", "assistant", "user"])
        self.assertEqual(third["messages"][-1]["content"], "3번 구성도")
        self.assertIn("vSAN 클러스터 1개", third["messages"][1]["content"])
        self.assertIn("[tool call] ops_query", third["messages"][1]["content"])   # the block is one line in context
        with open(out, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("=== [2/4] agent (이어서) (no name)\nQ: 나머지 보여줘", text)
        self.assertEqual(text.count("(이어서)"), 4)                     # two labels, two chat links
        with open(os.path.join(home, "chats"), encoding="utf-8") as handle:
            self.assertEqual(len(handle.read().split()), 2)


class TestWebUIContinuationEdges(_Server, unittest.TestCase):
    def test_a_gt_line_with_no_chat_to_continue_starts_a_new_chat_and_says_so(self):
        """QA round 2 F4/F5: after --delete-every took the chat, or after a failed question, or on the
        first line, ">" cannot continue anything -- a new chat, labelled as such, not a 404."""
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        old_log, ask.CHAT_LOG = ask.CHAT_LOG, os.path.join(home, "chats")
        qfile, out = os.path.join(home, "q.txt"), os.path.join(home, "out.txt")
        with open(qfile, "w", encoding="utf-8") as f:
            f.write("> 첫 줄\n질문 1\n> 이어서\nbroken 질문\n> 실패 뒤\n")
        FakeWebUI.chats.clear()
        argv = sys.argv
        sys.argv = ["ask.py", "-f", qfile, "--webui", self.base, "--key", "k", "--model", "m", "-o", out, "--timeout", "20"]
        try:
            ask.main()
        finally:
            sys.argv, ask.CHAT_LOG = argv, old_log
        with open(out, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("=== [1/5] agent (새 채팅 -- 이어갈 채팅 없음)", text)
        self.assertIn("=== [3/5] agent (이어서)", text)
        self.assertIn("=== [5/5] agent (새 채팅 -- 이어갈 채팅 없음)", text)
        # Chat ids are random hex and the port is random, so the three digits turn
        # up in a URL about one run in thirty. Only an [error] line carries a status.
        errors = [line for line in text.splitlines() if "[error]" in line]
        self.assertEqual(1, len(errors), errors)   # just the deliberately broken question
        self.assertNotIn("404", errors[0])

    def test_a_gt_line_after_a_deletion_starts_a_new_chat(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        old_log, ask.CHAT_LOG = ask.CHAT_LOG, os.path.join(home, "chats")
        qfile, out = os.path.join(home, "q.txt"), os.path.join(home, "out.txt")
        with open(qfile, "w", encoding="utf-8") as f:
            f.write("질문 1\n> 나머지 보여줘\n")
        FakeWebUI.chats.clear()
        argv = sys.argv
        sys.argv = ["ask.py", "-f", qfile, "--webui", self.base, "--key", "k", "--model", "m", "-o", out,
                    "--timeout", "20", "--delete-every", "1"]
        try:
            code = ask.main()
        finally:
            sys.argv, ask.CHAT_LOG = argv, old_log
        with open(out, encoding="utf-8") as handle:
            text = handle.read()
        self.assertEqual(code, 0)
        self.assertIn("=== [2/2] agent (새 채팅 -- 이어갈 채팅 없음)", text)
        self.assertEqual(text.count("# deleted 1/1"), 2)


class TestWebUIFailures(_Server, unittest.TestCase):
    def test_a_failed_chat_counts_and_records_nothing(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        old_log = ask.CHAT_LOG
        ask.CHAT_LOG = os.path.join(home, "chats")
        qfile, out = os.path.join(home, "q.txt"), os.path.join(home, "out.txt")
        with open(qfile, "w", encoding="utf-8") as f:
            f.write("x | 정상 질문\nx | broken 질문\n")
        argv = sys.argv
        sys.argv = ["ask.py", "-f", qfile, "--webui", self.base, "--key", "k", "--model", "m",
                    "-o", out, "--timeout", "20"]
        try:
            code = ask.main()
        finally:
            sys.argv, ask.CHAT_LOG = argv, old_log
        with open(out, encoding="utf-8") as handle:
            text = handle.read()
        with open(os.path.join(home, "chats"), encoding="utf-8") as handle:
            recorded = [c for c in handle.read().split() if c]
        self.assertEqual(code, 1)
        self.assertIn("1 with an error", text)
        self.assertIn("no chat id", text)
        self.assertEqual(len(recorded), 1)        # the failed create did not re-record the first chat


if __name__ == "__main__":
    unittest.main()
