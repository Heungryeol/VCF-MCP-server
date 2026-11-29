"""도구 결과는 텍스트 한 덩어리로 나간다.

FastMCP 는 dict 반환값을 text 블록과 structuredContent 둘로 보낸다. VCF
Automation 은 둘째 것을 다시 직렬화해 모델에 넘기는데 그때 ASCII 로
이스케이프되어 "문서" 가 "\\ubb38\\uc11c" 로 갔다(2026-10-02, Gemma 4 가 그대로
붙여 넣었다). 플랫폼이 다시 직렬화할 객체를 주지 않는다.
"""
import asyncio
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from vcenter_mcp import wire                                  # noqa: E402
from vcenter_mcp.config import Config                         # noqa: E402
from vcenter_mcp.server import build_server                   # noqa: E402
from test_core import FakeClient, load_index                  # noqa: E402


class TestAsText(unittest.TestCase):
    def test_a_dict_becomes_one_text_block_without_structured_content(self):
        out = wire.as_text({"headline": "VCF 9.1 문서 p.2623 · 제목"})
        self.assertIsNone(out.structured_content)
        self.assertEqual(len(out.content), 1)
        self.assertIn("문서 p.2623 · 제목", out.content[0].text)
        self.assertNotIn("\\u", out.content[0].text)

    def test_the_text_is_the_json_the_caps_were_measured_against(self):
        value = {"a": ["문서", 1]}
        self.assertEqual(wire.render(value),
                         json.dumps(value, ensure_ascii=False, indent=2))

    def test_anything_else_passes_through(self):
        self.assertEqual(wire.as_text("plain"), "plain")
        self.assertIsNone(wire.as_text(None))


class TestOverTheProtocol(unittest.TestCase):
    """실제 MCP 왕복: tools/list 에 outputSchema 가 없고, tools/call 은
    structuredContent 없이 UTF-8 텍스트만 돌려준다."""

    def run_client(self, coro):
        return asyncio.run(coro)

    def test_lean_tools_over_the_wire(self):
        from fastmcp import Client
        os.environ["MCP_INSTRUCTIONS"] = "short"
        cfg = Config(vc_host="vcsa.lab.local", vc_user="u", vc_password="p",
                     read_only=True, lean_tools=True)
        mcp = build_server(cfg, load_index(), FakeClient())

        async def go():
            async with Client(mcp) as c:
                tools = await c.list_tools()
                info = await c.call_tool("vcenter_server_info", {})
                return tools, info
        tools, info = self.run_client(go())
        self.assertEqual(sorted(t.name for t in tools),
                         ["vcenter_query", "vcenter_server_info"])
        for t in tools:
            self.assertIsNone(t.outputSchema, t.name)
        self.assertIsNone(info.structured_content)
        self.assertEqual(len(info.content), 1)
        parsed = json.loads(info.content[0].text)
        self.assertIn("build", parsed)


if __name__ == "__main__":
    unittest.main()
