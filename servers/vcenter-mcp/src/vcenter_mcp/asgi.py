"""Small ASGI helpers."""
from __future__ import annotations

import json
import logging
from typing import Awaitable, Callable

log = logging.getLogger("vcenter_mcp.asgi")


class ShutdownHook:
    """Run a coroutine when the ASGI server shuts down.

    Without this the vCenter session token is left dangling on the appliance
    until it expires, and the httpx connection pool is never closed.
    """

    def __init__(self, app, on_shutdown: Callable[[], Awaitable[None]]) -> None:
        """Wrap an ASGI app so a coroutine runs on lifespan shutdown.

        Args:
            app: The ASGI application to wrap; it still sees every message.
            on_shutdown: Awaited once, just before the wrapped app is told
                about `lifespan.shutdown`. Its exceptions are logged, never
                raised, so a failing hook cannot block shutdown.
        """
        self.app = app
        self.on_shutdown = on_shutdown

    async def __call__(self, scope, receive, send):
        """Delegate, wrapping `receive` for lifespan scopes only.

        Args:
            scope: ASGI scope; anything but "lifespan" is passed straight on.
            receive: ASGI receive callable, replaced by a wrapper that fires
                the hook when the shutdown message arrives.
            send: ASGI send callable, forwarded untouched.
        """
        if scope["type"] != "lifespan":
            await self.app(scope, receive, send)
            return

        async def wrapped_receive():
            """Await the next lifespan message, firing the hook on shutdown.

            Returns:
                The message exactly as received, so the wrapped app still
                sees an unmodified lifespan protocol.
            """
            message = await receive()
            if message["type"] == "lifespan.shutdown":
                try:
                    await self.on_shutdown()
                except Exception:  # noqa: BLE001 - shutdown must not raise
                    log.warning("shutdown hook failed", exc_info=True)
            return message

        await self.app(scope, wrapped_receive, send)


REQUIRED_ACCEPT = b"application/json, text/event-stream"


class AcceptNormalizer:
    """Make the MCP endpoint tolerant of a mangled Accept header.

    Streamable HTTP requires the client to accept both JSON and an SSE stream.
    A platform that lets an operator register custom headers -- and VCF
    Automation does -- will happily send `Accept: application/json`, and the
    MCP layer answers 406. From the console that looks like "the server
    returned no tools", with nothing to say a header was the reason.

    Rewriting a request nobody could have meant differently is cheaper than
    that debugging session.
    """

    def __init__(self, app, path: str = "/mcp") -> None:
        """Wrap an ASGI app and rewrite Accept on one path prefix.

        Args:
            app: The ASGI application to wrap.
            path: Path prefix to act on; requests outside it are untouched.
        """
        self.app = app
        self.path = path

    async def __call__(self, scope, receive, send):
        """Force an Accept header the Streamable HTTP layer will not reject.

        Args:
            scope: ASGI scope; only HTTP scopes under `path` are rewritten,
                and the scope is copied rather than mutated in place.
            receive: ASGI receive callable, forwarded untouched.
            send: ASGI send callable, forwarded untouched.
        """
        if scope["type"] != "http" or not scope.get("path", "").startswith(self.path):
            await self.app(scope, receive, send)
            return

        headers = list(scope.get("headers", []))
        accept = next((v for k, v in headers if k.lower() == b"accept"), b"")
        lowered = accept.lower()
        if b"text/event-stream" not in lowered or b"application/json" not in lowered:
            log.info("normalising Accept %r -> %r", accept, REQUIRED_ACCEPT)
            headers = [(k, v) for k, v in headers if k.lower() != b"accept"]
            headers.append((b"accept", REQUIRED_ACCEPT))
            scope = dict(scope)
            scope["headers"] = headers

        await self.app(scope, receive, send)


def _accepts_event_stream(scope) -> bool:
    """Whether the ORIGINAL request asked for an SSE stream.

    Args:
        scope: ASGI scope whose raw headers are inspected.

    Returns:
        True when an Accept header mentions text/event-stream.
    """
    for key, value in scope.get("headers", []):
        if key.lower() == b"accept" and b"text/event-stream" in value.lower():
            return True
    return False


def _last_json_from_sse(body: bytes) -> bytes:
    """Pull the final JSON payload out of an SSE frame sequence.

    Streamable HTTP answers a POST with `event: message` / `data: {...}`.
    A client that never asked for an event stream cannot parse that, and the
    failure is silent -- it sees 200 OK and no tools.

    Args:
        body: The complete SSE response body.

    Returns:
        The last `data:` line that parses as JSON, still encoded; b"" when
        no line does, which the caller treats as "pass the original on".
    """
    import json

    payloads = []
    for raw_line in body.split(b"\n"):
        line = raw_line.rstrip(b"\r")
        if not line.startswith(b"data:"):
            continue
        chunk = line[5:].strip()
        if not chunk:
            continue
        try:
            json.loads(chunk)
        except Exception:  # noqa: BLE001 - a partial frame is not fatal
            continue
        payloads.append(chunk)
    return payloads[-1] if payloads else b""


class JsonResponseAdapter:
    """Unwrap an SSE response for a client that only speaks JSON.

    `AcceptNormalizer` stops the 406, but it does so by promising the MCP
    layer that the caller understands `text/event-stream` -- and that is a
    lie when the caller sent `Accept: application/json`. VCF Automation's
    connection test passes (it only checks the status code) while tool
    discovery quietly yields nothing, which is the worst possible shape for
    a bug to have.

    So: if the ORIGINAL request did not ask for an event stream and the
    response came back as one, buffer it and hand back the JSON body the
    client was expecting. Clients that do accept SSE are untouched.
    """

    def __init__(self, app, path: str = "/mcp") -> None:
        """Wrap an ASGI app and unwrap SSE responses on one path prefix.

        Args:
            app: The ASGI application to wrap.
            path: Path prefix to act on; requests outside it are untouched.
        """
        self.app = app
        self.path = path

    async def __call__(self, scope, receive, send):
        """Buffer an SSE answer into JSON when the client never asked for SSE.

        Args:
            scope: ASGI scope; HTTP scopes under `path` whose original
                Accept did not include text/event-stream are converted.
            receive: ASGI receive callable, forwarded untouched.
            send: ASGI send callable, wrapped so the response can be
                rewritten before it reaches the client.
        """
        if (scope["type"] != "http"
                or not scope.get("path", "").startswith(self.path)
                or _accepts_event_stream(scope)):
            await self.app(scope, receive, send)
            return

        state = {"convert": False, "start": None, "body": bytearray()}

        async def capture(message):
            """Stand in for `send`, converting an SSE response to JSON.

            Args:
                message: One ASGI response message. A start message with an
                    event-stream content type is held back and its body
                    buffered; everything else is sent straight through.
            """
            if message["type"] == "http.response.start":
                headers = message.get("headers", [])
                ctype = next((v for k, v in headers
                              if k.lower() == b"content-type"), b"")
                if ctype.lower().startswith(b"text/event-stream"):
                    state["convert"] = True
                    state["start"] = message
                    return
                await send(message)
                return

            if message["type"] == "http.response.body" and state["convert"]:
                state["body"].extend(message.get("body", b""))
                if message.get("more_body"):
                    return
                payload = _last_json_from_sse(bytes(state["body"]))
                if not payload:
                    # Nothing parseable -- pass the original through rather
                    # than inventing a body the client cannot use either.
                    payload = bytes(state["body"])
                    ctype = b"text/event-stream"
                else:
                    ctype = b"application/json"
                    log.info("unwrapped SSE -> JSON for a json-only client "
                             "(%d bytes)", len(payload))
                start = state["start"]
                headers = [(k, v) for k, v in start.get("headers", [])
                           if k.lower() not in (b"content-type",
                                                b"content-length",
                                                b"transfer-encoding")]
                headers.append((b"content-type", ctype))
                headers.append((b"content-length",
                                str(len(payload)).encode("ascii")))
                await send({**start, "headers": headers})
                await send({"type": "http.response.body", "body": payload,
                            "more_body": False})
                return

            await send(message)

        await self.app(scope, receive, capture)


class CallLogger:
    """Log every tools/call as it arrives, and its answer when that is an error.

    The tool function logs its own arguments -- but only once it is entered.
    A call the MCP layer rejects first (an unknown tool name, an argument of
    the wrong type, a body the model cut off mid-JSON) never gets there, and
    the journal then shows "Processing request of type CallToolRequest"
    followed three milliseconds later by "Terminating session" and nothing in
    between. That is exactly what a 4K-context model produced in the
    Playground, and there was no way to tell from the server what it had
    sent. This middleware reads the request body before the framework does.
    """

    def __init__(self, app, path: str = "/mcp", limit: int = 600) -> None:
        """
        Args:
            app: The ASGI application to wrap.
            path: Path prefix to watch; only POSTs under it are read.
            limit: Longest argument/error text to put in one log line.
        """
        self.app = app
        self.path = path
        self.limit = limit
        self._warned = False

    async def __call__(self, scope, receive, send):
        """Buffer a POST body, log a tools/call, replay it to the app.

        Args:
            scope: ASGI scope; only HTTP POSTs under `path` are inspected.
            receive: ASGI receive callable; its body messages are read here
                and replayed to the wrapped app unchanged.
            send: ASGI send callable, wrapped only for a tools/call so the
                response can be checked for an error.
        """
        if (scope["type"] != "http" or scope.get("method") != "POST"
                or not scope.get("path", "").startswith(self.path)):
            await self.app(scope, receive, send)
            return

        chunks = []
        while True:
            message = await receive()
            chunks.append(message)
            if message["type"] != "http.request" or not message.get("more_body"):
                break
        body = b"".join(m.get("body", b"") for m in chunks
                        if m["type"] == "http.request")

        name = ""
        try:
            parsed = json.loads(body.decode("utf-8", "replace"))
            if isinstance(parsed, dict) and parsed.get("method") == "tools/call":
                params = parsed.get("params") or {}
                name = str(params.get("name", ""))
                arguments = params.get("arguments")
                # The model's arguments, exactly as sent. Credentials never
                # belong in a tool call, but a model can echo anything it was
                # shown, so mask the usual key names before logging.
                try:
                    from .vc_client import redact
                    rendered = json.dumps(redact(arguments), ensure_ascii=False,
                                          default=str)
                except Exception as exc:          # noqa: BLE001 -- a log line never fails the call
                    # The redactor is imported here, per call, so that this module needs only the standard
                    # library. When its module cannot load (a bad deploy, a missing dependency) the gateway still
                    # puts this logger in front of every product, and the ImportError went out of the request:
                    # NSX, Ops and Logs calls all failed with vCenter's module (#476). The call goes on; its
                    # arguments are not logged, said once.
                    if not self._warned:
                        self._warned = True
                        log.warning("CALL arguments are not logged: %s: %s", type(exc).__name__, exc)
                    rendered = "(arguments not logged)"
                log.info("CALL %s %s", name or "?",
                         rendered[:self.limit] + ("..." if len(rendered) > self.limit else ""))
        except (ValueError, UnicodeDecodeError):
            # Not JSON at all. That is worth a line too: it is what a body
            # cut off mid-token looks like from here.
            log.warning("CALL body is not JSON (%d bytes): %r", len(body),
                        body[:120])

        async def replay():
            """Hand the buffered messages back, then defer to the real receive."""
            if chunks:
                return chunks.pop(0)
            return await receive()

        if not name:
            await self.app(scope, replay, send)
            return

        collected = bytearray()

        async def capture(message):
            """Pass the response through, logging it when it carries an error."""
            if message["type"] == "http.response.body":
                collected.extend(message.get("body", b""))
                if not message.get("more_body"):
                    text = collected.decode("utf-8", "replace")
                    if '"isError": true' in text or '"isError":true' in text \
                            or '"error"' in text:
                        # The framework's own wording, which names the
                        # parameter or the tool it did not like.
                        snippet = _last_json_from_sse(collected) or text.encode()
                        log.warning("CALL %s -> error: %s", name,
                                    snippet.decode("utf-8", "replace")[:self.limit])
            await send(message)

        await self.app(scope, replay, capture)
