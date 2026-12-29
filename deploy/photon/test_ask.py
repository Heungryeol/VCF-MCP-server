"""Offline tests for ask.py: question files, tool-call compaction, and the
Open WebUI flow against a local fake server (no network).

    cd deploy/photon && python3 -m unittest test_ask -v
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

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
    chip_paths: list = []
    # Where the follow-up task answers: 0.10~0.13 under /api/v1/tasks, 0.14 under /api/v1/system_model (#1142).
    follow_up_path = "/api/v1/tasks/follow_up/completions"
    miss_code = 404         # what the other path answers
    model_missing = 0       # times the right path first answers 0.10's 404 "Model not found" (routers/tasks.py)
    chip_code = 200         # what the right path answers: 401, 403, 500 ... for a follow-up task that fails
    chip_raw = None         # bytes the right path answers instead of JSON
    chat_reply = None       # chat id, chat -> what GET /api/v1/chats/<id> answers, when a version answers otherwise
    delete_reply = (200, True)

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
        if self.chat_reply:
            got = type(self).chat_reply(cid, self.chats[cid])
            if not isinstance(got, bytes):
                return self._send(got)
            self.send_response(200)                  # the web page Open WebUI answers for a path it does not have
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(got)))
            self.end_headers()
            return self.wfile.write(got)
        self._send({"id": cid, "chat": self.chats[cid]})

    def do_DELETE(self):
        cid = self.path.rsplit("/", 1)[1]
        if self.delete_reply != (200, True):
            return self._send(self.delete_reply[1], self.delete_reply[0])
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
        if self.path.endswith("/follow_up/completions"):
            self.chip_paths.append(self.path)
            if self.path != self.follow_up_path:
                return self._send({"detail": "Not Found"}, self.miss_code)
            if self.model_missing:
                type(self).model_missing -= 1
                return self._send({"detail": "Model not found"}, 404)
            self.chip_asks.append(body)
            if self.chip_raw is not None:
                self.send_response(200)
                self.send_header("Content-Length", str(len(self.chip_raw)))
                self.end_headers()
                return self.wfile.write(self.chip_raw)
            if self.chip_code != 200:
                return self._send({"detail": "token sk-secret is not valid"}, self.chip_code)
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
        FakeWebUI.chips, FakeWebUI.chip_asks, FakeWebUI.chip_paths = None, [], []
        FakeWebUI.follow_up_path = "/api/v1/tasks/follow_up/completions"
        FakeWebUI.miss_code = 404
        FakeWebUI.model_missing = 0
        FakeWebUI.chip_code, FakeWebUI.chip_raw = 200, None

    def test_the_chips_open_webui_shows_are_written_under_the_answer(self):
        FakeWebUI.chips = ["나머지 보여줘", "꺼져 있는 VM만 보여줘"]
        text = self.run_ask()
        self.assertIn("vSAN 클러스터 1개\n\n이어서 물어볼 만한 것:\n- 나머지 보여줘\n- 꺼져 있는 VM만 보여줘", text)
        asked = FakeWebUI.chip_asks[-1]
        self.assertEqual(asked["model"], "m")
        self.assertEqual(asked["messages"][0], {"role": "user", "content": "VM 목록 보여줘"})
        self.assertTrue(asked["chat_id"])

    def test_no_chips_is_said_and_a_disabled_task_is_not_read_as_none(self):
        FakeWebUI.chips = []
        text = self.run_ask()
        self.assertIn("이어서 물어볼 만한 것: (칩 없음)", text)
        self.assertNotIn("칩 읽지 못함", text)
        FakeWebUI.chips = None
        text = self.run_ask()
        self.assertNotIn("이어서 물어볼", text)
        self.assertIn("vSAN 클러스터 1개\n\n(칩 읽지 못함: 후속 질문 생성 꺼짐(disabled))\n", text)

    def test_a_follow_up_task_that_fails_is_said_with_its_status_and_nothing_else(self):
        # #1145 QA F2: no chips section on a 401/403/500 read as "no chips" to lab159, and "#next!" passed.
        FakeWebUI.chips = ["x"]
        for code in (401, 403, 500):
            with self.subTest(code=code):
                FakeWebUI.chip_code = code
                text = self.run_ask()
                self.assertIn(f"\n\n(칩 읽지 못함: HTTP {code})\n", text)
                self.assertNotIn("이어서 물어볼", text)
                self.assertNotIn("sk-secret", text)               # the server's words are not copied
                self.assertNotIn("Bearer", text)

    def test_an_answer_that_is_not_json_is_said(self):
        FakeWebUI.chip_raw = b"<html>login</html>"
        self.assertIn("(칩 읽지 못함: JSON 아님)", self.run_ask())

    def test_a_reply_without_follow_ups_is_said(self):
        FakeWebUI.chip_raw = json.dumps({"choices": [{"message": {"content": "no json here"}}]}).encode()
        self.assertIn("(칩 읽지 못함: 칩 JSON 아님)", self.run_ask())
        FakeWebUI.chip_raw = json.dumps({"choices": [{"message": {"content": '{"other": 1}'}}]}).encode()
        self.assertIn("(칩 읽지 못함: follow_ups 목록 없음)", self.run_ask())
        FakeWebUI.chip_raw = json.dumps({"detail": "Unexpected"}).encode()
        self.assertIn("(칩 읽지 못함: choices 없음)", self.run_ask())

    def test_braces_that_are_not_json_are_said(self):
        # QA #1149 F4 (mutation ask6): "{bad}" has braces, so it reached json.loads and the next check.
        FakeWebUI.chip_raw = json.dumps({"choices": [{"message": {"content": "{bad}"}}]}).encode()
        text = self.run_ask()
        self.assertIn("(칩 읽지 못함: 칩 JSON 아님)", text)
        self.assertNotIn("[error]", text)

    def test_an_odd_choices_shape_is_said_not_raised(self):
        # QA #1149 F3: choices as strings or as an object raised AttributeError / KeyError out of follow_ups, and the
        # question was counted as an error.
        for got in ({"choices": ["a"]}, {"choices": {"0": {"message": {}}}}, {"choices": [{"message": "x"}]}):
            with self.subTest(got=got):
                FakeWebUI.chip_raw = json.dumps(got).encode()
                text = self.run_ask()
                self.assertIn("(칩 읽지 못함: 응답 모양 이상)", text)
                self.assertIn("# 1 question(s), 0 with an error", text)

    def test_a_broken_http_response_is_said_without_its_bytes(self):
        # QA #1149 F3: http.client's exceptions are not OSError; BadStatusLine's message is the server's own line.
        import http.client
        webui = ask.WebUI(self.base, "k", "m", [], 5)
        for exc in (http.client.IncompleteRead(b"sk-secret partial"), http.client.BadStatusLine("sk-secret 200")):
            with self.subTest(exc=type(exc).__name__):
                def boom(*_, e=exc):
                    raise e
                webui._json = boom
                self.assertIsNone(webui.follow_ups("c", "q", "a"))
                self.assertEqual(webui.chips_unread, f"HTTP 응답 깨짐({type(exc).__name__})")

    def test_a_follow_up_task_that_cannot_be_reached_is_said_without_the_address(self):
        webui = ask.WebUI("http://127.0.0.1:9", "k", "m", [], 5)     # discard port: refused
        self.assertIsNone(webui.follow_ups("c", "q", "a"))
        self.assertEqual(webui.chips_unread, "연결 실패(URLError)")
        self.assertEqual(webui.follow_up_paths, list(ask.FOLLOW_UP_PATHS))   # #1145 path memory untouched

    def test_read_chips_clear_the_last_reason(self):
        webui = ask.WebUI(self.base, "k", "m", [], 5)
        FakeWebUI.chip_code = 500
        self.assertIsNone(webui.follow_ups("c", "q", "a"))
        self.assertEqual(webui.chips_unread, "HTTP 500")
        FakeWebUI.chip_code, FakeWebUI.chips = 200, ["나머지 보여줘"]
        self.assertEqual(webui.follow_ups("c", "q", "a"), ["나머지 보여줘"])
        self.assertEqual(webui.chips_unread, "")

    def test_open_webui_0_14_answers_the_follow_ups_under_system_model(self):
        # #1142: 0.14 moved the follow-up task to /api/v1/system_model; the old path is a 404 there. The chips are the
        # same, and the run asks the old path once only -- the second question goes straight to the new one.
        FakeWebUI.follow_up_path = "/api/v1/system_model/follow_up/completions"
        FakeWebUI.chips = ["나머지 보여줘", "꺼져 있는 VM만 보여줘"]
        text = self.run_ask_two()
        self.assertEqual(text.count("이어서 물어볼 만한 것:\n- 나머지 보여줘\n- 꺼져 있는 VM만 보여줘"), 2)
        self.assertEqual(FakeWebUI.chip_paths, ["/api/v1/tasks/follow_up/completions",
                                                "/api/v1/system_model/follow_up/completions",
                                                "/api/v1/system_model/follow_up/completions"])

    def test_open_webui_up_to_0_13_is_asked_where_it_always_was(self):
        FakeWebUI.chips = ["나머지 보여줘"]
        self.run_ask_two()
        self.assertEqual(FakeWebUI.chip_paths, ["/api/v1/tasks/follow_up/completions"] * 2)

    def test_a_model_not_found_404_does_not_drop_the_path_that_is_there(self):
        # #1145 QA F1: 0.10's follow-up task answers 404 "Model not found" on its own (old) path. That 404 is not
        # "no such path": the next question still asks the old path first, and gets its chips.
        FakeWebUI.model_missing = 1
        FakeWebUI.chips = ["나머지 보여줘"]
        text = self.run_ask_two()
        self.assertEqual(FakeWebUI.chip_paths, ["/api/v1/tasks/follow_up/completions",
                                                "/api/v1/system_model/follow_up/completions",
                                                "/api/v1/tasks/follow_up/completions"])
        self.assertEqual(text.count("이어서 물어볼 만한 것:\n- 나머지 보여줘"), 1)
        self.assertIn("호스트 목록 보여줘", text.split("이어서 물어볼 만한 것:\n- 나머지 보여줘")[0])

    def test_no_path_answers_no_chips_line(self):
        FakeWebUI.follow_up_path = "/nowhere"
        FakeWebUI.chips = ["x"]
        text = self.run_ask()
        self.assertNotIn("이어서 물어볼", text)
        self.assertIn("(칩 읽지 못함: HTTP 404, 404)", text)
        self.assertEqual(FakeWebUI.chip_paths, list(ask.FOLLOW_UP_PATHS))

    def test_a_method_not_allowed_is_another_path_too(self):
        # A server whose router has the path for GET only answers 405 for the POST: also "not here".
        FakeWebUI.follow_up_path = "/api/v1/system_model/follow_up/completions"
        FakeWebUI.miss_code = 405
        FakeWebUI.chips = ["나머지 보여줘"]
        self.assertIn("이어서 물어볼 만한 것:\n- 나머지 보여줘", self.run_ask())

    def test_every_code_is_said_in_the_order_asked(self):
        # #1149 P3-3: 0.10's old path said 404 "Model not found" and the new one 405, and "HTTP 405" alone read as a missing path.
        FakeWebUI.chips = ["x"]
        webui = ask.WebUI("http://127.0.0.1:9", "k", "m", [], 5)
        for codes, why in (((404, 405), "HTTP 404, 405"), ((405, 404), "HTTP 405, 404"), ((404, 500), "HTTP 404, 500"), ((500,), "HTTP 500"), ((401,), "HTTP 401")):
            left = list(codes)

            def refused(method, path, body=None):
                raise urllib.error.HTTPError(path, left.pop(0), "Model not found", None, None)
            with self.subTest(codes=codes), mock.patch.object(webui, "_json", refused):
                self.assertIsNone(webui.follow_ups("c", "q", "a"))
                self.assertEqual((webui.chips_unread, left), (why, []))
        self.assertEqual(webui.follow_up_paths, list(ask.FOLLOW_UP_PATHS))         # nothing answered: both are asked the next time

    def test_a_server_error_is_not_read_as_another_path(self):
        # Only "no such path" (404, 405) moves to the other path; a 500 on the first is no chips, as before.
        FakeWebUI.follow_up_path = "/api/v1/system_model/follow_up/completions"
        FakeWebUI.miss_code = 500
        FakeWebUI.chips = ["x"]
        text = self.run_ask()
        self.assertNotIn("이어서 물어볼", text)
        self.assertIn("(칩 읽지 못함: HTTP 500)", text)
        self.assertEqual(FakeWebUI.chip_paths, ["/api/v1/tasks/follow_up/completions"])

    def run_ask_two(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        old_log = ask.CHAT_LOG
        ask.CHAT_LOG = os.path.join(home, "chats")
        qfile, out = os.path.join(home, "q.txt"), os.path.join(home, "out.txt")
        with open(qfile, "w", encoding="utf-8") as f:
            f.write("VM 목록 보여줘\n호스트 목록 보여줘\n")
        argv = sys.argv
        sys.argv = ["ask.py", "-f", qfile, "--webui", self.base, "--key", "k", "--model", "m", "-o", out,
                    "--timeout", "20"]
        try:
            ask.main()
        finally:
            sys.argv, ask.CHAT_LOG = argv, old_log
        with open(out, encoding="utf-8") as handle:
            return handle.read()

    def test_no_chips_flag(self):
        FakeWebUI.chips = ["x"]
        text = self.run_ask("--no-chips")
        self.assertNotIn("이어서 물어볼", text)
        self.assertNotIn("칩 읽지 못함", text)                  # not asked is not "could not read"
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


class TestTheSavedChatOfAnotherVersion(_Server, unittest.TestCase):
    """The lab has 0.10.2 and 0.14.3. Create, read, append and delete are the same four routes in both (their
    routers/chats.py); a version that moves or reshapes one has to be said, not read as an empty answer."""

    KEY = "sk-lab-0123456789"

    def setUp(self):
        super().setUp()
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        self.addCleanup(setattr, FakeWebUI, "chat_reply", None)
        self.addCleanup(setattr, FakeWebUI, "delete_reply", (200, True))

    def run_ask(self, *argv, key=KEY, questions="VM 목록 보여줘\n"):
        qfile, out = os.path.join(self.home, "q.txt"), os.path.join(self.home, "out.txt")
        with open(qfile, "w", encoding="utf-8") as f:
            f.write(questions)
        shown = io.StringIO()
        with mock.patch.object(ask, "CHAT_LOG", os.path.join(self.home, "chats")), \
                mock.patch.object(sys, "argv", ["ask.py", *(argv or ("-f", qfile, "-o", out, "--timeout", "30")),
                                                "--webui", self.base, "--key", key, "--model", "m"]), \
                contextlib.redirect_stdout(shown), contextlib.redirect_stderr(shown):
            try:
                ask.main()
            except SystemExit as exc:
                shown.write(f"exit {exc.code}")
        self.assertNotIn(key.strip(), shown.getvalue())
        return shown.getvalue()

    def test_0_14_3s_extra_fields_and_output_items_are_read(self):
        def reply(cid, chat):
            history = json.loads(json.dumps(chat["history"]))
            for m in history["messages"].values():
                if m["role"] == "assistant" and m["content"]:
                    m["output"] = [{"type": "message", "content": [{"type": "output_text", "text": m["content"]}]}]
                    m["content"] = ""
            # ChatAccessResponse: `todos` for `tasks`, and the run and access fields (0.14.3 routers/chats.py)
            return {"id": cid, "chat": dict(chat, history=history), "todos": None, "current_message_id": "x",
                    "write_access": True, "context_usage": None, "run_ids": [], "variables": {}}
        FakeWebUI.chat_reply = reply
        self.assertIn("vSAN 클러스터 1개", self.run_ask())

    def test_a_chat_that_cannot_be_read_says_why_instead_of_an_empty_answer(self):
        for reply, why in ((lambda *_: b"<!doctype html><title>Open WebUI</title>", "NotJson: GET /api/v1/chats/"),
                           (lambda *_: None, "응답이 채팅 객체가 아님"),
                           (lambda cid, _: {"id": cid, "data": {}}, "chat 칸 없음"),
                           (lambda cid, _: {"id": cid, "chat": {"title": "t"}}, "메시지 없음"),
                           (lambda cid, _: {"id": cid, "chat": {"history": {"messages": ["a"]}}}, "모양이 다름")):
            with self.subTest(why=why), mock.patch.object(ask.time, "sleep"):
                FakeWebUI.chat_reply = reply
                started = time.monotonic()
                shown = self.run_ask()
                self.assertIn("[error] ", shown)
                self.assertIn(why, shown)
                self.assertNotIn("(empty answer)", shown)
                self.assertLess(time.monotonic() - started, 15)          # not the whole timeout for every question

    def test_a_follow_up_on_a_chat_that_cannot_be_read_is_not_asked_without_it(self):
        reads = []

        def reply(cid, chat):
            # Readable until the first answer is in, then another shape: the ">" line reads the chat to continue it.
            if any(m["role"] == "assistant" and m["content"] for m in chat["history"]["messages"].values()):
                reads.append(cid)
            return {"id": cid, "chat": chat} if len(reads) < 2 else {"id": cid}
        FakeWebUI.chat_reply = reply
        del FakeWebUI.completions[:]
        shown = self.run_ask(questions="VM 목록 보여줘\n> 나머지 보여줘\n")
        self.assertIn("이어 물을 채팅을 읽지 못함 -- chat 칸 없음", shown)
        self.assertEqual(len(FakeWebUI.completions), 1)

    def test_the_key_does_not_follow_a_redirect_to_another_host(self):
        import flow
        seen = []

        class Door(BaseHTTPRequestHandler):
            to = ""

            def log_message(self, *_):
                pass

            def do_GET(self):
                seen.append((self.server.server_address[1], self.path, self.headers.get("Authorization")))
                if self.path.startswith("/in"):
                    data = b"{}"
                    self.send_response(200)
                else:
                    data = b""
                    self.send_response(302)
                    self.send_header("Location", self.to + "/in")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        one, two = (ThreadingHTTPServer(("127.0.0.1", 0), Door) for _ in range(2))
        for server in (one, two):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{one.server_address[1]}"
        for host in (f"http://127.0.0.1:{two.server_address[1]}", f"http://localhost:{one.server_address[1]}"):
            Door.to = host
            for get in (lambda: ask.WebUI(base, self.KEY, "m", [], 5)._json("GET", "/x"), lambda: flow.fetch_chat(base, self.KEY, "c", False)):
                del seen[:]
                with self.assertRaises(ask.urllib.error.HTTPError) as got:
                    get()
                self.assertEqual((got.exception.code, len(seen)), (302, 1))
        self.assertIn("최종 주소를 적을 것", ask.moved(302))
        self.assertEqual(ask.moved(401), "")
        Door.to = ""                                            # the same host is followed as before
        self.assertEqual(ask.WebUI(base, self.KEY, "m", [], 5)._json("GET", "/x"), {})

    def test_the_https_step_of_the_same_host_is_followed(self):
        def go(old, new):
            req = ask.urllib.request.Request(old, headers={"Authorization": "x"})
            return ask.SameHost().redirect_request(req, None, 302, "", {}, new)
        self.assertIsNotNone(go("http://w.lab/a", "https://w.lab/a"))
        self.assertIsNone(go("https://w.lab/a", "http://w.lab/a"))
        self.assertIsNone(go("http://w.lab/a", "https://w.lab:8443/a"))

    def test_json_nested_past_the_parser_is_said(self):
        FakeWebUI.chat_reply = lambda *_: b"[" * 200000
        self.assertIn("[error] NotJson: GET /api/v1/chats/", self.run_ask())

    def test_a_delete_that_did_not_happen_is_counted_and_said(self):
        chat = str(uuid.uuid4())
        result = os.path.join(self.home, "r.txt")
        with open(result, "w", encoding="utf-8") as f:
            f.write(f"chat: {self.base}/c/{chat}\n")
        for reply, said in (((401, {"detail": "no"}), "deleted 0/1 chat(s) made by ask (not deleted: HTTP 401 1)"),
                            ((200, False), "deleted 0/1 chat(s) made by ask (not deleted: 지우지 않았다고 답함(false) 1)"),
                            ((404, {"detail": "x"}), "deleted 0/1 chat(s) made by ask (the rest were already gone or not yours)")):
            with self.subTest(reply=reply):
                FakeWebUI.delete_reply = reply
                FakeWebUI.chats[chat] = {}
                self.assertIn(said, self.run_ask("--cleanup", result))
        FakeWebUI.delete_reply = (200, True)
        self.assertEqual(self.run_ask("--cleanup", result).strip(), "deleted 1/1 chat(s) made by ask")

    def test_a_key_no_header_takes_is_refused_without_showing_it(self):
        # http.client raises "Invalid header value b'Bearer <key>'", which went to the screen and the answer file.
        for key in (self.KEY + "\r", "sk-\nabc", "sk-한글"):
            with self.subTest(key=key):
                self.assertIn("copy it again (not shown here)", self.run_ask(key=key))
                self.assertIn("copy it again (not shown here)", self.run_ask("--cleanup", key=key))


if __name__ == "__main__":
    unittest.main()
