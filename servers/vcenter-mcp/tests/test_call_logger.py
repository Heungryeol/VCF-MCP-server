"""The journal has to show what the model sent even when the framework
rejects it before the tool runs.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_call_logger
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.asgi import CallLogger                  # noqa: E402


def run(app, body: bytes, response: bytes, method="POST", path="/mcp"):
    """Drive one request through the middleware and collect what the wrapped
    app received and what the client got back."""
    seen = {"body": b"", "sent": []}

    async def inner(scope, receive, send):
        chunks = b""
        while True:
            message = await receive()
            chunks += message.get("body", b"")
            if not message.get("more_body"):
                break
        seen["body"] = chunks
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": response,
                    "more_body": False})

    messages = [{"type": "http.request", "body": body[:5], "more_body": True},
                {"type": "http.request", "body": body[5:], "more_body": False}]

    async def receive():
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def send(message):
        seen["sent"].append(message)

    scope = {"type": "http", "method": method, "path": path}
    asyncio.run(CallLogger(inner, path="/mcp")(scope, receive, send))
    return seen


class TestCallLogger(unittest.TestCase):
    def test_the_body_reaches_the_app_unchanged(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "vcenter_query",
                                      "arguments": {"request": "list vm"}}}).encode()
        seen = run_app(body)
        self.assertEqual(seen["body"], body)

    def test_a_call_is_logged_before_the_framework_sees_it(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "vcenter_query",
                                      "arguments": {"request": "list vm",
                                                    "password": "hunter2"}}}).encode()
        with self.assertLogs("vcenter_mcp.asgi", level="INFO") as captured:
            run_app(body)
        line = next(l for l in captured.output if "CALL vcenter_query" in l)
        self.assertIn("list vm", line)
        self.assertNotIn("hunter2", line)

    def test_a_rejected_call_logs_the_frameworks_reason(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "vcenter_query",
                                      "arguments": {"limit": "twenty"}}}).encode()
        error = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {
            "isError": True, "content": [{"type": "text",
                                          "text": "Input validation error: limit"}]}}).encode()
        with self.assertLogs("vcenter_mcp.asgi", level="WARNING") as captured:
            run_app(body, response=error)
        self.assertTrue(any("validation error" in l for l in captured.output))

    def test_a_body_that_is_not_json_is_still_reported(self):
        with self.assertLogs("vcenter_mcp.asgi", level="WARNING") as captured:
            run_app(b'{"jsonrpc": "2.0", "method": "tools/call", "params": {"na')
        self.assertTrue(any("not JSON" in l for l in captured.output))

    def test_other_requests_are_left_alone(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}).encode()
        seen = run_app(body)
        self.assertEqual(seen["body"], body)


def run_app(body: bytes, response: bytes = b"{}"):
    return run(None, body, response)


if __name__ == "__main__":
    unittest.main()
