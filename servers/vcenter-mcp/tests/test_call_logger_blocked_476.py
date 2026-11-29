"""#476: the call logger must not fail a call when the redactor's module cannot load.

The gateway puts vCenter's CallLogger in front of every product. It imported `redact` from vc_client per call and caught
only ValueError/UnicodeDecodeError, so with vc_client unloadable (a bad deploy, a missing dependency) every tools/call --
NSX, Ops, Logs -- raised ModuleNotFoundError before reaching its app. The call goes on now; its arguments are not logged,
and the reason is logged (once per logger: the gateway has one).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_call_logger_blocked_476
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from test_call_logger import run          # noqa: E402

MODULE = "vcenter_mcp.vc_client"
LOGGER = "vcenter_mcp.asgi"


def _call(name="nsx_query", arguments=None):
    return json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments or {"request": "NSX 알람"}}}).encode()


class TestARedactorThatDoesNotLoad(unittest.TestCase):

    def setUp(self):
        # None in sys.modules is how Python marks a module whose import failed: "import halted".
        self.block = mock.patch.dict(sys.modules, {MODULE: None})
        self.block.start()

    def tearDown(self):
        self.block.stop()

    def test_the_call_reaches_the_app(self):
        body = _call()
        seen = run(None, body, b'{"jsonrpc":"2.0","id":1,"result":{}}')
        self.assertEqual(seen["body"], body)
        starts = [m for m in seen["sent"] if m["type"] == "http.response.start"]
        self.assertEqual(starts[0]["status"], 200)

    def test_the_tool_name_is_logged_without_the_arguments_and_the_reason_said(self):
        with self.assertLogs(LOGGER, level="INFO") as captured:
            for _ in range(3):
                run(None, _call(arguments={"request": "NSX 알람", "password": "hunter2"}), b"{}")
        calls = [line for line in captured.output if "CALL nsx_query" in line]
        self.assertEqual(len(calls), 3)
        for line in calls:
            self.assertNotIn("hunter2", line)
            self.assertIn("arguments not logged", line)
        self.assertTrue(any("ModuleNotFoundError" in line for line in captured.output))


class TestTheRedactorStillRedacts(unittest.TestCase):

    def test_a_loaded_redactor_masks_the_password(self):
        with self.assertLogs(LOGGER, level="INFO") as captured:
            run(None, _call(arguments={"request": "NSX 알람", "password": "hunter2"}), b"{}")
        line = next(l for l in captured.output if "CALL nsx_query" in l)
        self.assertIn("NSX 알람", line)
        self.assertNotIn("hunter2", line)
        self.assertNotIn("arguments not logged", line)


if __name__ == "__main__":
    unittest.main()
