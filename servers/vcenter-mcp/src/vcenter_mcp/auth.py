"""Static-token gate for the MCP HTTP endpoint.

VCF Automation's Private AI Services attaches fixed custom headers to every
MCP request (its documented example is `Authorization: Apikey <token>`), so a
shared secret is the only authentication the platform can perform. This
middleware enforces it and is a no-op when MCP_API_TOKEN is unset.
"""
from __future__ import annotations

import hmac
import logging

log = logging.getLogger("vcenter_mcp.auth")

OPEN_PATHS = {"/healthz", "/readyz"}  # served by HealthMiddleware, never gated


class StaticTokenMiddleware:
    """Pure-ASGI middleware: no Starlette version coupling."""

    def __init__(self, app, token: str, header: str = "Authorization",
                 scheme: str = "Apikey") -> None:
        """Wrap an ASGI app with a shared-secret check.

        Args:
            app: The ASGI application to guard; reached only by a request
                that presents a matching token, or by an open path.
            token: The expected shared secret, compared in constant time.
            header: Request header carrying the token; lower-cased and
                encoded once here so the hot path compares bytes.
            scheme: Prefix stripped from the header value, and the scheme
                named in the WWW-Authenticate header of a 401.
        """
        self.app = app
        self.token = token
        self.header = header.lower().encode()
        self.scheme = scheme

    async def __call__(self, scope, receive, send):
        """Forward the request, or answer 401 when the token does not match.

        Args:
            scope: ASGI scope; non-HTTP scopes and OPEN_PATHS skip the gate.
            receive: ASGI receive callable, forwarded untouched.
            send: ASGI send callable, also used to emit the 401 response.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope.get("path") in OPEN_PATHS:
            await self.app(scope, receive, send)   # HealthMiddleware answers it
            return

        presented = ""
        for name, value in scope.get("headers", []):
            if name.lower() == self.header:
                presented = value.decode("latin-1")
                break

        if not self._matches(presented):
            log.warning("rejected unauthenticated MCP request to %s",
                        scope.get("path"))
            await send({
                "type": "http.response.start",
                "status": 401,
                "headers": [(b"content-type", b"application/json"),
                            (b"www-authenticate",
                             self.scheme.encode() + b' realm="vcenter-mcp"')],
            })
            await send({
                "type": "http.response.body",
                "body": b'{"error":"missing or invalid MCP API token"}',
            })
            return

        await self.app(scope, receive, send)

    def _matches(self, presented: str) -> bool:
        """Compare a presented header value against the configured token.

        Args:
            presented: Raw header value; empty never matches, and a leading
                scheme/Bearer/Apikey/Token prefix is stripped before the
                comparison.

        Returns:
            True when what remains equals the configured token.
        """
        if not presented:
            return False
        candidate = presented.strip()
        for prefix in (f"{self.scheme} ", "Bearer ", "Apikey ", "Token "):
            if candidate.lower().startswith(prefix.lower()):
                candidate = candidate[len(prefix):].strip()
                break
        # compare_digest raises TypeError on non-ASCII str, which would turn a
        # bad header into a 500 + traceback instead of a clean 401.
        return hmac.compare_digest(candidate.encode("utf-8", "surrogateescape"),
                                   self.token.encode("utf-8"))


class HealthMiddleware:
    """Answer /healthz and /readyz, always.

    FastMCP registers no such routes, so without this a probe 404s. It is a
    separate middleware from the token gate on purpose: health must not depend
    on whether authentication happens to be configured.
    """

    def __init__(self, app) -> None:
        """Wrap an ASGI app so health probes never reach it.

        Args:
            app: The ASGI application handling every path but OPEN_PATHS.
        """
        self.app = app

    async def __call__(self, scope, receive, send):
        """Answer /healthz and /readyz with 200, and delegate everything else.

        Args:
            scope: ASGI scope; only HTTP scopes on OPEN_PATHS answer here.
            receive: ASGI receive callable, forwarded untouched.
            send: ASGI send callable, used to emit the health response.
        """
        if scope["type"] != "http" or scope.get("path") not in OPEN_PATHS:
            await self.app(scope, receive, send)
            return
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"application/json"),
                                (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": b'{"status":"ok"}'})
