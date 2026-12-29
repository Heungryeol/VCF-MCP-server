"""Can the gateway actually reach and log in to each product?

    python -m brcm_mcp.check [--env-file /etc/brcm-mcp/brcm-mcp.env]

Builds the products exactly as the gateway does and calls each one's own
health() probe: log in, then one cheap read. Prints one line per product
and exits 0 only when every configured product authenticated.

Avi and Operations for Networks clients have no health(), only login() (and
read calls). Rule 1 of CLAUDE.md keeps this file from adding one to
servers/, so _login_probe does the same two steps here with the client's own
login() and one read the product server itself already makes. vDefend's
client has neither: it signs every call with basic auth, so _read_probe's one
read is its login. A client with none of the three is printed as NOT CHECKED.

This is a different question from selftest.py, which proves the MCP
endpoint answers. A gateway can serve its tool list perfectly while every
tool call fails because a password is wrong or a certificate is not
trusted; this is the check that says so before a user asks a question.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import sys
from typing import Any, Awaitable, Callable, Dict, List, Tuple

from .backends import Backend
from .server import build_all, load_env_file


def _summary(info: Dict[str, Any]) -> str:
    if info.get("unsupported"):
        return f"NOT CHECKED -- {info['error']}"
    if not info.get("authenticated"):
        return f"LOGIN FAILED -- {_gloss(str(info.get('error', 'no detail')))}"
    detail = []
    for key in ("appliance_version_status", "node_version_status"):
        if key in info:
            label = "API read" if info.get("probe_path") else "version probe"
            detail.append(f"{label} HTTP {info[key]}")
    if "read_status" in info:
        detail.append(f"API read {info.get('probe_path', '')} HTTP {info['read_status']}".replace("  ", " "))
    if "version" in info:
        detail.append(f"version {info['version']}")
    for key in ("appliance_version_error", "node_version_error", "read_error"):
        if key in info:
            label = "API read error" if key == "read_error" else "version probe error"
            detail.append(f"{label}: {_gloss(str(info[key]))}")
    tls = "TLS verified" if info.get("verify_ssl") else "TLS NOT verified"
    return "ok, logged in" + (f" ({', '.join(detail)})" if detail else "") + f", {tls}"


# The read each product server already makes, cheapest first: one row of an
# inventory the server lists (Avi service.py KINDS) / the count search the
# NI server's own diagnostics run (ni_mcp.service, "VirtualMachine_count").
# A path a server never calls could fail for reasons no question would meet.
# vDefend's client sends basic auth on every call and has no login() (vdefend_mcp
# api_client.py), so its read is the sign-in: the IDS settings object, the
# first GET its service makes for the IDS/IPS questions (api_client.IDS).
_VDEFEND_IDS = "/policy/api/v1/infra/settings/firewall/security/intrusion-services"
_READS: Dict[str, Tuple[str, Callable[[Any], Awaitable[Any]]]] = {
    "avi": ("/api/serviceengine-inventory",
            lambda c: c.get("/api/serviceengine-inventory", {"page_size": 1})),
    "ni": ("/api/ni/search",
           lambda c: c.search({"entity_type": "VirtualMachine", "size": 1})),
    "vdefend": (_VDEFEND_IDS, lambda c: c.get(_VDEFEND_IDS)),
}

# httpx raises its timeouts with an empty message, so a client's
# f"{type}: {exc}" ends in "ConnectTimeout: " and the line names a class, not
# what happened (QA #1132: "LOGIN FAILED -- AviError: login: ConnectTimeout: ").
_EMPTY_EXC = {"ConnectTimeout": "connect timed out", "ReadTimeout": "read timed out",
              "WriteTimeout": "write timed out", "PoolTimeout": "connection pool timed out",
              "TimeoutError": "timed out", "ConnectError": "could not connect"}
_EMPTY_TAIL = re.compile(r"\b(" + "|".join(_EMPTY_EXC) + r"):[ \t]*(?=$|[.(])")


def _gloss(text: str) -> str:
    return _EMPTY_TAIL.sub(lambda m: f"{m.group(1)} ({_EMPTY_EXC[m.group(1)]})"
                           + (" " if m.end() < len(text) and text[m.end()] == "(" else ""), text).rstrip()


def _error_text(exc: Exception) -> str:
    # AviError / NiError / VdefendError carry kind and detail ("login: HTTP 401");
    # their str() already says both and never the request body, so no secret leaves here.
    return _gloss(f"{type(exc).__name__}: {exc}")


def _where(client: Any) -> Dict[str, Any]:
    config = getattr(client, "config", None)
    return {"host": getattr(config, "host", "") or "?",
            "verify_ssl": bool(config.tls_verify()) if hasattr(config, "tls_verify")
            else bool(getattr(config, "verify_ssl", False))}


async def _login_probe(name: str, client: Any) -> Dict[str, Any]:
    """health() for a client that only has login(): sign in, then one read."""
    info = _where(client)
    try:
        found = await client.login()
    except Exception as exc:  # noqa: BLE001 - a probe must report, not crash
        info["authenticated"] = False
        info["error"] = _error_text(exc)
        return info
    info["authenticated"] = True
    if isinstance(found, str) and found:
        info["version"] = found            # Avi answers its version on sign-in
    read = _READS.get(name)
    if read is None:
        return info
    info["probe_path"] = read[0]
    try:
        await read[1](client)
        info["read_status"] = 200
    except Exception as exc:  # noqa: BLE001 - signed in but the read failed: say so, still a login
        status = getattr(exc, "status", 0)
        if status:
            info["read_status"] = status
        info["read_error"] = _error_text(exc)
    return info


async def _read_probe(name: str, client: Any) -> Dict[str, Any]:
    """health() for a client that signs every call: the read is the login.

    Only a refusal of the account (401/403) or no answer at all is a failed login. A 404, a 5xx or a body that is
    not JSON came back past the credentials: that is the account working and the read failing, printed the way
    _login_probe prints Avi's and NI's failed read (QA #1132 N-4 -- a 404 for an unlicensed IDS read as a bad
    password)."""
    info = _where(client)
    path, read = _READS[name]
    info["probe_path"] = path
    try:
        await read(client)
    except Exception as exc:  # noqa: BLE001 - a probe must report, not crash
        status = getattr(exc, "status", 0) or 0
        # VdefendError chains the cause: httpx's transport error (no answer) or ValueError (an answer, not JSON).
        answered = (status and status not in (401, 403)) or isinstance(exc.__cause__, ValueError)
        info["authenticated"] = bool(answered)
        info["read_error" if answered else "error"] = _error_text(exc)
        if answered and status:
            info["read_status"] = status
        return info
    info["authenticated"] = True
    info["read_status"] = 200
    return info


async def _health(backend: Backend) -> Dict[str, Any]:
    client = backend.client
    if hasattr(client, "health"):
        return await client.health()
    if hasattr(client, "login"):
        return await _login_probe(backend.spec.name, client)
    if backend.spec.name in _READS:
        return await _read_probe(backend.spec.name, client)
    # A product added without a probe here: say so instead of an AttributeError
    # that reads like the product failed. Not "ok" either -- nothing was checked.
    info = _where(client)
    info.update(authenticated=False, unsupported=True,
                error=f"check does not support {type(client).__name__} yet (no health(), login() or a read in check._READS)")
    return info


async def _probe(backends: List[Backend]) -> List[bool]:
    results = []
    for backend in backends:
        try:
            info = await _health(backend)
        except Exception as exc:  # noqa: BLE001 - a probe must report, not crash
            info = {"authenticated": False, "error": _error_text(exc)}
        ok = bool(info.get("authenticated"))
        # A probe that raised says no host; the client's config still knows where it went.
        host = info.get("host") or getattr(getattr(backend.client, "config", None), "host", "") or "?"
        print(f"  {backend.spec.title:<15} {host:<34} {_summary(info)}")
        # Logs finds its endpoint from the Operations token exchange; when it
        # fails, where it went is the first thing to know.
        if "logs_endpoint" in info:
            print(f"      log endpoint: {info['logs_endpoint']}  (exchange: {info.get('logs_service')})")
            if info.get("sample_fields"):
                print(f"      fields in a real line: {', '.join(info['sample_fields'][:12])}")
        # A setting that works but not as set (vCenter's cap under 1000, #953 C-17): said, and no failed check.
        small_cap = getattr(getattr(backend.client, "config", None), "small_cap", None)
        if callable(small_cap) and small_cap():
            print(f"      WARNING: {small_cap()}")
        results.append(ok)
        closer = getattr(backend.client, "aclose", None)
        if closer:
            try:
                await closer()
            except Exception:  # noqa: BLE001 - one product's close must not skip the next product's check
                pass
    return results


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="brcm-mcp-check", description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", default="/etc/brcm-mcp/brcm-mcp.env")
    args = parser.parse_args(argv)
    # Product warnings (TLS off, read-only) are not what this answers.
    logging.basicConfig(level=logging.ERROR, format="%(levelname)s %(name)s: %(message)s")
    if args.env_file and os.path.exists(args.env_file):
        load_env_file(args.env_file)

    backends = build_all()
    if not backends:
        print("  no product configured (set VC_HOST / NSX_HOST / OPS_HOST)")
        return 2
    results = asyncio.run(_probe(backends))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
