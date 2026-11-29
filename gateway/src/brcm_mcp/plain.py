"""A finished answer reaches the model as plain text, not as a JSON string.

Every product writes its finished answer into `reply` (or `suggested_reply`
for a failure) and tells the model to print it verbatim. FastMCP sends a dict
result as JSON text plus structuredContent, so the model receives the Korean
answer inside a JSON string -- "\\n" for line breaks and, wherever a client
re-serialises it with Python's json.dumps defaults, "\\ud50c..." for every
Hangul syllable. gemma-4 then copied the escapes: the lab's "VCF 인프라 현황"
answer came out as "VCF \\ud50c\\ub9bf(Fleet)" with \\n in the table, and the
vSAN slack answer the same (2026-10-16). The data was right; only the wrapping
was wrong.

So the gateway sends such a result as its text alone: the reply, then the
follow-up questions (`next`) the products offer, nothing else. Results
without a finished answer (tables the model formats, KB passages, hand-over
notes) stay JSON, but as their text alone with Hangul unescaped and no
structuredContent: the same escaping garbled the Korean in KB answers (159,
2026-10-23). Tools no longer advertise an output schema, since a client that
sees one requires structuredContent and calls the plain result an error.

Test clients that read the JSON (brcm-setup ask, the products' regress
scripts) send the header X-BRCM-Raw: 1 and get it unchanged. A failure is
logged here ("CALL <tool> -> error: ..."), because the access log found
failures by the "error" in the JSON body, which plain text no longer has.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

log = logging.getLogger("brcm_mcp.plain")
RAW_HEADER = "x-brcm-raw"

NEXT_TITLE = "이어서 물어볼 만한 것:"


def finished_chips(note: Any):
    """(what stands before, the chips, what stands after) of the block the vCenter product ends `note` with
    (vcenter_mcp.tools.next_into_note, #236): "…these lines exactly as written (no other offers, nothing reworded):\n
    이어서 물어볼 만한 것:\n- chip\n- chip". None when `note` has no such block. The model prints these lines and
    not the `next` array, so whoever changes `next` (the fleet router, infraline.py) changes them here too."""
    if not isinstance(note, str):
        return None
    at = note.find(NEXT_TITLE + "\n- ")
    if at < 0:
        return None
    lines = note[at + len(NEXT_TITLE) + 1:].split("\n")
    n = next((i for i, one in enumerate(lines) if not one.startswith("- ")), len(lines))
    return note[:at], [one[2:] for one in lines[:n]], "".join("\n" + one for one in lines[n:])


def with_chips(note: str, chips, said: str = "") -> str:
    """`note` with its finished block's lines replaced by `chips`, and `said` as a line to write before the list."""
    before, _, after = finished_chips(note)
    return before + (said + "\n\n" if said else "") + NEXT_TITLE + "\n" + "\n".join(f"- {one}" for one in chips) + after


def plain_text(payload: Any) -> Optional[str]:
    """The text to send instead of the JSON, or None to leave the result alone."""
    if not isinstance(payload, dict):
        return None
    reply = payload.get("reply")
    if not isinstance(reply, str) or not reply.strip():
        # A failure the product already phrased; not a hand-over note, which
        # must reach the model as an instruction to call the other tool.
        # fallback_reply: A's name (snapshot 3) for the sentence used only when the other tool
        # is missing -- printed, like suggested_reply, only when nothing is redirected.
        reply = (payload.get("suggested_reply") or payload.get("fallback_reply")) if not payload.get("redirect") else None
        if not isinstance(reply, str) or not reply.strip():
            return None
    text = reply.rstrip()
    nxt = [q for q in payload.get("next") or [] if isinstance(q, str) and q.strip()]
    if nxt and NEXT_TITLE not in text:
        text += "\n\n" + NEXT_TITLE + "\n" + "\n".join(f"- {q}" for q in nxt)
    return text


def wants_raw() -> bool:
    try:
        from fastmcp.server.dependencies import get_http_headers
        value = (get_http_headers(include_all=True) or {}).get(RAW_HEADER, "")
    except Exception:  # noqa: BLE001 - no HTTP request (stdio, in-memory): the model's view
        return False
    return value.strip().lower() in ("1", "true", "yes", "on")


def make_plain_middleware():
    from fastmcp.server.middleware import Middleware
    from fastmcp.tools.tool import ToolResult
    from mcp.types import TextContent

    class PlainReply(Middleware):
        async def on_list_tools(self, context, call_next):
            tools = await call_next(context)
            return [t.model_copy(update={"output_schema": None}) if getattr(t, "output_schema", None) else t
                    for t in tools]

        async def on_call_tool(self, context, call_next):
            result = await call_next(context)
            payload: Dict[str, Any] = getattr(result, "structured_content", None) or {}
            # FastMCP wraps a non-object return as {"result": ...}.
            if set(payload) == {"result"}:
                payload = payload["result"]
            if wants_raw():
                return result                       # test clients read the JSON and structuredContent
            text = plain_text(payload)
            if text is None:
                if not getattr(result, "structured_content", None):
                    return result                   # a text-only result: nothing to re-serialise
                # Still JSON (a KB answer, a table, a hand-over note), but as its text only, Hangul as
                # is: the client re-serialised structuredContent with json.dumps defaults, every
                # syllable a \uXXXX escape, and gemma decoded the Korean already in a KB answer
                # wrongly every run ("스냅샷" -> "스토립", "형이거 일치도"; 159 on aa9260c) while the
                # English it translated came out clean. No tool has an output schema (on_list_tools),
                # so no client requires structuredContent.
                return ToolResult(content=[TextContent(type="text", text=json.dumps(
                    payload, ensure_ascii=False, indent=1))], structured_content=None)
            if payload.get("error"):
                log.warning("CALL %s -> error: %s %s", context.message.name, payload.get("error"),
                            str(payload.get("detail") or payload.get("suggested_reply") or "")[:300])
            return ToolResult(content=[TextContent(type="text", text=text)], structured_content=None)

    return PlainReply()
