"""What a tool result looks like on the wire.

A tool here returns a dict. FastMCP turns that into two things: a text
content block (the dict as JSON, UTF-8, Korean intact) and a
`structuredContent` object -- the same dict again, as JSON data. VCF
Automation reads the second one and serialises it for the model with
Python's default `json.dumps`, which escapes everything outside ASCII. So
the model never saw "VCF 9.1 문서 p.2623 · ..." -- it saw
"VCF 9.1 \\ubb38\\uc11c p.2623 \\u00b7 ...", six characters for every
Hangul syllable, and a model told to paste the headline verbatim pasted
the escapes (Gemma 4, 2026-10-02). The 4K model had quietly decoded them,
which also means every Korean passage cost it three to four tokens a
character instead of one.

The fix is to give the platform nothing to re-serialise: hand back ONE
text block, serialised here with `ensure_ascii=False`, and no structured
content. `output_schema=None` on the tool keeps FastMCP from advertising
an output schema that a strict client would then expect structured
content for.

`indent=2` matches `tools.wire_len`, which has always measured the
response as indented JSON; the caps were set against that size.
"""

from __future__ import annotations

import json
from typing import Any

from fastmcp.tools.tool import ToolResult
from mcp.types import TextContent


def render(value: Any) -> str:
    """The JSON text the model receives for a tool result.

    Args:
        value: The dict (or list) a tool returned.

    Returns:
        Indented JSON with non-ASCII characters left as they are.
    """
    return json.dumps(value, ensure_ascii=False, default=str, indent=2)


def as_text(value: Any) -> Any:
    """Wrap a tool's dict result as a text-only MCP result.

    Anything that is not a dict or list (a str, an existing ToolResult) is
    returned untouched, so a tool that already shapes its own result keeps
    working.

    Args:
        value: Whatever the tool returned.

    Returns:
        A ToolResult carrying one TextContent and no structured content,
        or `value` itself when it is not JSON data.
    """
    if not isinstance(value, (dict, list)):
        return value
    return ToolResult(content=[TextContent(type="text", text=render(value))],
                      structured_content=None)
