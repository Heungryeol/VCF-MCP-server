"""Small ASGI helpers."""
from __future__ import annotations

import logging
from typing import Awaitable, Callable

log = logging.getLogger("product_mcp.asgi")


class ShutdownHook:
    """Run a coroutine when the ASGI server shuts down.

    Without this the vCenter session token is left dangling on the appliance
    until it expires, and the httpx connection pool is never closed.
    """

    def __init__(self, app, on_shutdown: Callable[[], Awaitable[None]]) -> None:
        """Wrap an ASGI app with a shutdown callback.

        Args:
            app: The downstream ASGI application.
            on_shutdown: Coroutine function awaited once, when the lifespan
                shutdown message arrives.
        """
        self.app = app
        self.on_shutdown = on_shutdown

    async def __call__(self, scope, receive, send):
        """Forward everything, wrapping `receive` on the lifespan scope.

        Args:
            scope: ASGI connection scope; only `type == "lifespan"` is
                intercepted.
            receive: ASGI receive callable; wrapped so the shutdown message
                triggers the callback before it is returned.
            send: ASGI send callable, forwarded unchanged.
        """
        if scope["type"] != "lifespan":
            await self.app(scope, receive, send)
            return

        async def wrapped_receive():
            """Await the next lifespan message, running the hook on shutdown.

            Returns:
                The message unchanged. A failing hook is logged, never
                raised, so a broken cleanup cannot block shutdown.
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
        """Wrap an ASGI app and normalise Accept on its MCP endpoint.

        Args:
            app: The downstream ASGI application.
            path: Path prefix to normalise; other paths pass through
                untouched.
        """
        self.app = app
        self.path = path

    async def __call__(self, scope, receive, send):
        """Force `Accept` to name both JSON and SSE on requests under `path`.

        Args:
            scope: ASGI connection scope. A shallow copy with rewritten
                headers goes downstream, so the caller's scope is intact.
            receive: ASGI receive callable, forwarded unchanged.
            send: ASGI send callable, forwarded unchanged.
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
    """Whether the client's own Accept header asked for an SSE stream.

    Args:
        scope: ASGI connection scope to read `headers` from.

    Returns:
        True when text/event-stream appears in Accept.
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
        body: The fully buffered body of an SSE response.

    Returns:
        The last `data:` line that parses as JSON, or b"" when none does.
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
        """Wrap an ASGI app and unwrap SSE replies on its MCP endpoint.

        Args:
            app: The downstream ASGI application.
            path: Path prefix to adapt; other paths pass through untouched.
        """
        self.app = app
        self.path = path

    async def __call__(self, scope, receive, send):
        """Buffer an SSE reply and hand back JSON, for JSON-only clients.

        Non-HTTP scopes, requests outside `path`, and clients that really
        did ask for an event stream are forwarded with no buffering at all.

        Args:
            scope: ASGI connection scope; its ORIGINAL Accept header decides
                whether the response is adapted.
            receive: ASGI receive callable, forwarded unchanged.
            send: ASGI send callable; the wrapped app sees `capture`
                instead.
        """
        if (scope["type"] != "http"
                or not scope.get("path", "").startswith(self.path)
                or _accepts_event_stream(scope)):
            await self.app(scope, receive, send)
            return

        state = {"convert": False, "start": None, "body": bytearray()}

        async def capture(message):
            """Intercept the wrapped app's response messages.

            Holds back the response start when its content type is SSE,
            accumulates the body, and on the last chunk emits one JSON
            response with a corrected content-type and content-length. Every
            other message is passed straight to `send`.

            Args:
                message: One ASGI response message from the wrapped app.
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
