"""One JSON line per tool call, so a conversation can be followed afterwards.

The journal shows "CALL <tool> {args}" and nothing of the answer, and Open
WebUI keeps only what the model wrote. When a chat went wrong (lab
2026-10-16: "vcenter 백업 상태" and "NSX Manager 백업 상태도" got the same
whole table; "이 오류와 관련된 로그" got an alert list; the last turn was
empty) nobody could tell which tool ran, what it returned, and what the model
added. This file keeps, per call: the time, the MCP session, the tool and its
arguments, where the gateway sent it (hand-over, fleet), how long it took and
what came back (the finished reply, or the start of the JSON). The analyzer
(deploy/photon/flow.py, `brcm-setup flow`) lines it up with the chat.

BRCM_FLOW_LOG names the file (default /var/lib/brcm-mcp/flow.jsonl, the
service's state directory); empty turns it off. It rotates at
BRCM_FLOW_LOG_MB (default 20) to one .1 file. Arguments are the user's
sentence and an object name (credential-looking keys are masked); answers
were already redacted by the products, but log answers carry log lines.
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional

log = logging.getLogger("brcm_mcp.flow")

DEFAULT_PATH = "/var/lib/brcm-mcp/flow.jsonl"
_routes: contextvars.ContextVar[Optional[List[str]]] = contextvars.ContextVar("brcm_flow_routes", default=None)
_lock = threading.Lock()


def note_route(text: str) -> None:
    """Called by the hand-over and the fleet router: where this call went."""
    routes = _routes.get()
    if routes is not None:
        routes.append(text)


_SECRET_KEY = re.compile(r"password|passwd|token|secret|session_id|api_?key|authorization|credential", re.I)


def _masked(value: Any, depth: int = 0) -> Any:
    """Arguments by key name, like the access log's redact(): the model may repeat
    anything it saw, and this file outlives the request (refactor review 2026-10-16)."""
    if depth > 4:
        return "..."
    if isinstance(value, dict):
        return {k: ("****" if _SECRET_KEY.search(str(k)) else _masked(v, depth + 1)) for k, v in value.items()}
    if isinstance(value, list):
        return [_masked(v, depth + 1) for v in value[:20]]
    if isinstance(value, str):
        return value[:2000]
    return value if isinstance(value, (int, float, bool)) or value is None else str(value)[:200]


def _summary(payload: Any, limit: int = 4000) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        return {"shape": type(payload).__name__}
    out: Dict[str, Any] = {}
    for key in ("ok", "error", "redirect", "target"):
        if key in payload:
            out[key] = payload[key]
    if isinstance(payload.get("used"), dict):
        out["used"] = {k: v for k, v in payload["used"].items() if isinstance(v, (str, int, float, bool))}
    for key in ("reply", "suggested_reply", "fallback_reply", "headline", "note", "detail"):
        if isinstance(payload.get(key), str):
            out[key] = payload[key][:limit if key in ("reply", "suggested_reply") else 500]
    if isinstance(payload.get("next"), list):
        out["next"] = [q for q in payload["next"] if isinstance(q, str)][:4]
    if not any(k in out for k in ("reply", "suggested_reply")):
        # A table the model formats itself: keep the start, enough to see what it was given.
        out["json"] = json.dumps(payload, ensure_ascii=False)[:limit]
    out["chars"] = len(json.dumps(payload, ensure_ascii=False))
    return out


class FlowWriter:
    def __init__(self, path: str, max_mb: float):
        self.path = path
        self.max_bytes = int(max_mb * 1024 * 1024)
        self.warned = False

    def write(self, record: Dict[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with _lock:
            try:
                if os.path.exists(self.path) and os.path.getsize(self.path) > self.max_bytes:
                    os.replace(self.path, self.path + ".1")
                with open(self.path, "a", encoding="utf-8") as handle:
                    handle.write(line)
            except OSError as exc:
                # A full or read-only disk must not fail the answer; say it once.
                if not self.warned:
                    log.warning("flow log %s: %s (calls are not recorded)", self.path, exc)
                    self.warned = True


def _session() -> str:
    try:
        from fastmcp.server.dependencies import get_http_headers
        headers = get_http_headers(include_all=True) or {}
    except Exception:  # noqa: BLE001 - stdio or in-memory
        return ""
    return headers.get("mcp-session-id", "")


def make_flow_middleware(path: Optional[str] = None):
    """None when BRCM_FLOW_LOG is empty."""
    from fastmcp.server.middleware import Middleware
    from .handover import result_payload
    from .plain import wants_raw

    path = os.getenv("BRCM_FLOW_LOG", DEFAULT_PATH) if path is None else path
    if not path.strip():
        return None
    try:
        max_mb = float(os.getenv("BRCM_FLOW_LOG_MB", "") or 20)
    except ValueError:
        max_mb = 20.0
    writer = FlowWriter(path.strip(), max_mb)

    class FlowLog(Middleware):
        async def on_call_tool(self, context, call_next):
            routes: List[str] = []
            token = _routes.set(routes)
            started = time.time()
            args = dict(context.message.arguments or {})
            record: Dict[str, Any] = {
                "ts": round(started, 3),
                "time": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(started)) + "Z",
                "session": _session(), "tool": context.message.name,
                "args": _masked(args),
            }
            if wants_raw():
                record["raw_client"] = True          # brcm-setup ask / regress, not the agent
            try:
                result = await call_next(context)
            except Exception as exc:
                record.update(ms=int((time.time() - started) * 1000), routes=routes,
                              result={"exception": f"{type(exc).__name__}: {exc}"[:500]})
                writer.write(record)
                raise
            finally:
                _routes.reset(token)
            record.update(ms=int((time.time() - started) * 1000), routes=routes,
                          result=_summary(result_payload(result)))
            writer.write(record)
            return result

    return FlowLog()
