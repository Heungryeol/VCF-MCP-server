"""The whole HTTP stack, the way Private AI Services drives it.

The unit tests call ToolService directly, so the ASGI middleware (token
check, call logger, accept normaliser) is never exercised. The first real
deployment died on exactly that: every tools/call answered 500 because
asgi.py still imported `vc_client.redact` from the vCenter tree, while
start-up, healthz and tools/list were all fine (2026-10-07). This test boots
the real server on a free port and walks initialize -> initialized ->
tools/list -> tools/call, then reads the log for a traceback.

Needs no NSX: the call reaches the fake host and must come back as a tool
result (an `nsx_request_failed` body), not as an HTTP error.
"""
import json
import os
import socket
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
SRC = os.path.join(ROOT, "src")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _post(url, body, headers):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Accept": "application/json, text/event-stream",
                                          **headers})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status, dict(resp.headers), resp.read().decode("utf-8", "replace")


def _payload(text: str) -> dict:
    """The JSON-RPC body out of an SSE frame or a plain JSON reply."""
    for line in text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    return json.loads(text)


class TestHttpRoundTrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = _free_port()
        cls.log_path = os.path.join(HERE, ".roundtrip.log")
        env = dict(os.environ,
                   PYTHONPATH=SRC,
                   NSX_HOST="127.0.0.1:9",            # nothing listens: fails fast
                   NSX_USER="u", NSX_PASSWORD="p", NSX_VERIFY_SSL="false",
                   NSX_TIMEOUT="3",
                   NSX_SPEC_SOURCE=os.path.join(ROOT, "specs"),
                   MCP_TRANSPORT="http", MCP_HOST="127.0.0.1", MCP_PORT=str(cls.port),
                   MCP_PATH="/mcp", MCP_API_TOKEN="roundtrip-token",
                   MCP_API_TOKEN_SCHEME="Apikey", MCP_STATELESS="false",
                   MCP_LEAN_TOOLS="true", MCP_INSTRUCTIONS="short",
                   NSX_KB_SOURCE="", LOG_LEVEL="INFO")
        cls.log = open(cls.log_path, "w")
        cls.proc = subprocess.Popen([sys.executable, "-W", "ignore", "-m", "nsx_mcp.server"],
                                    env=env, stdout=cls.log, stderr=subprocess.STDOUT, cwd=ROOT)
        deadline = time.time() + 60
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/healthz", timeout=2) as r:
                    if r.status == 200:
                        break
            except (urllib.error.URLError, ConnectionError, OSError):
                time.sleep(0.5)
        else:
            cls._stop()
            raise RuntimeError("server did not come up; see " + cls.log_path)
        if cls.proc.poll() is not None:
            raise RuntimeError("server exited early; see " + cls.log_path)

    @classmethod
    def _stop(cls):
        if cls.proc.poll() is None:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
        cls.log.close()

    @classmethod
    def tearDownClass(cls):
        cls._stop()

    def _log_text(self) -> str:
        self.log.flush()
        with open(self.log_path, encoding="utf-8", errors="replace") as f:
            return f.read()

    def test_initialize_list_and_call(self):
        url = f"http://127.0.0.1:{self.port}/mcp"
        auth = {"Authorization": "Apikey roundtrip-token"}

        # No token -> refused before anything else.
        with self.assertRaises(urllib.error.HTTPError) as refused:
            _post(url, {"jsonrpc": "2.0", "id": 0, "method": "tools/list"}, {})
        self.assertEqual(refused.exception.code, 401)

        status, headers, text = _post(url, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "roundtrip", "version": "1"}}}, auth)
        self.assertEqual(status, 200)
        sid = {k.lower(): v for k, v in headers.items()}.get("mcp-session-id")
        self.assertTrue(sid, headers)
        self.assertEqual(_payload(text)["result"]["serverInfo"]["name"], "nsx-mcp")
        session = {**auth, "mcp-session-id": sid}

        status, _, _ = _post(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, session)
        self.assertIn(status, (200, 202))

        status, _, text = _post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, session)
        self.assertEqual(status, 200)
        names = sorted(t["name"] for t in _payload(text)["result"]["tools"])
        self.assertEqual(names, ["nsx_query", "nsx_server_info"])

        # The call that killed the first deployment. It must come back as a
        # tool result; the NSX host is unreachable, and that is the content.
        for name, arguments in (("nsx_server_info", {}),
                                ("nsx_query", {"request": "NSX 매니저 클러스터 상태 알려줘"}),
                                ("nsx_query", {"request": "세그먼트 목록 보여줘"})):
            status, _, text = _post(url, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                          "params": {"name": name, "arguments": arguments}},
                                    session)
            self.assertEqual(status, 200, (name, text[:300]))
            result = _payload(text)["result"]
            self.assertFalse(result.get("isError"), (name, text[:500]))
            self.assertTrue(result.get("content"), (name, text[:300]))
            if name == "nsx_query":
                body = result["content"][0]["text"]
                self.assertIn("nsx_unreachable", body, body[:300])
                self.assertIn("suggested_reply", body, body[:300])

        log = self._log_text()
        self.assertNotIn("Exception in ASGI application", log)
        self.assertNotIn("Traceback", log)
        self.assertIn("CALL nsx_query", log)


if __name__ == "__main__":
    unittest.main()
