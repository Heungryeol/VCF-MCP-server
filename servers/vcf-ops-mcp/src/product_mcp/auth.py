"""Static-token gate for the MCP HTTP endpoint.

VCF Automation's Private AI Services attaches fixed custom headers to every
MCP request (its documented example is `Authorization: Apikey <token>`), so a
shared secret is the only authentication the platform can perform. This
middleware enforces it and is a no-op when MCP_API_TOKEN is unset.
"""
from __future__ import annotations

import hmac
import logging

log = logging.getLogger("product_mcp.auth")

OPEN_PATHS = {"/healthz", "/readyz"}  # served by HealthMiddleware, never gated


class StaticTokenMiddleware:
    """Pure-ASGI middleware: no Starlette version coupling."""

    def __init__(self, app, token: str, header: str = "Authorization",
                 scheme: str = "Apikey") -> None:
        """Wrap an ASGI app with a shared-secret check.

        Args:
            app: The downstream ASGI application to guard.
            token: The expected secret; a request must present exactly this.
            header: Request header carrying the secret, matched
                case-insensitively.
            scheme: Prefix stripped from the presented value, and the scheme
                echoed back in WWW-Authenticate on a 401.
        """
        self.app = app
        self.token = token
        self.header = header.lower().encode()
        self.scheme = scheme

    async def __call__(self, scope, receive, send):
        """Forward the request, or answer 401 when the token does not match.

        Non-HTTP scopes and the OPEN_PATHS probes are passed straight
        through, so health checks never depend on authentication.

        Args:
            scope: ASGI connection scope; its `path` and `headers` are read.
            receive: ASGI receive callable, forwarded unchanged.
            send: ASGI send callable, also used directly to emit the 401.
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
                             self.scheme.encode() + b' realm="product-mcp"')],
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
            presented: The raw header value, with or without a scheme
                prefix (the configured scheme, Bearer, Apikey or Token).

        Returns:
            True when the remainder equals the configured token. The
            comparison is constant-time and an empty value is always False.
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
        """Wrap an ASGI app so the probe paths are answered ahead of it.

        Args:
            app: The downstream ASGI application, called for every other
                path.
        """
        self.app = app

    async def __call__(self, scope, receive, send):
        """Answer OPEN_PATHS with a 200 JSON body, forward everything else.

        Args:
            scope: ASGI connection scope; its `type` and `path` are read.
            receive: ASGI receive callable, forwarded unchanged.
            send: ASGI send callable, used directly for the health response.
        """
        if scope["type"] != "http" or scope.get("path") not in OPEN_PATHS:
            await self.app(scope, receive, send)
            return
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"application/json"),
                                (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": b'{"status":"ok"}'})
