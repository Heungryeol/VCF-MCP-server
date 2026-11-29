"""Can the gateway actually reach and log in to each product?

    python -m brcm_mcp.check [--env-file /etc/brcm-mcp/brcm-mcp.env]

Builds the products exactly as the gateway does and calls each one's own
health() probe: log in, then one cheap read. Prints one line per product
and exits 0 only when every configured product authenticated.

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
import sys
from typing import Any, Dict, List

from .backends import Backend
from .server import build_all, load_env_file


def _summary(info: Dict[str, Any]) -> str:
    if not info.get("authenticated"):
        return f"LOGIN FAILED -- {info.get('error', 'no detail')}"
    detail = []
    for key in ("appliance_version_status", "node_version_status"):
        if key in info:
            label = "API read" if info.get("probe_path") else "version probe"
            detail.append(f"{label} HTTP {info[key]}")
    for key in ("appliance_version_error", "node_version_error"):
        if key in info:
            detail.append(f"version probe error: {info[key]}")
    tls = "TLS verified" if info.get("verify_ssl") else "TLS NOT verified"
    return "ok, logged in" + (f" ({', '.join(detail)})" if detail else "") + f", {tls}"


async def _probe(backends: List[Backend]) -> List[bool]:
    results = []
    for backend in backends:
        try:
            info = await backend.client.health()
        except Exception as exc:  # noqa: BLE001 - a probe must report, not crash
            info = {"authenticated": False, "error": f"{type(exc).__name__}: {exc}"}
        ok = bool(info.get("authenticated"))
        host = info.get("host", "?")
        print(f"  {backend.spec.title:<15} {host:<34} {_summary(info)}")
        # Logs finds its endpoint from the Operations token exchange; when it
        # fails, where it went is the first thing to know.
        if "logs_endpoint" in info:
            print(f"      log endpoint: {info['logs_endpoint']}  (exchange: {info.get('logs_service')})")
            if info.get("sample_fields"):
                print(f"      fields in a real line: {', '.join(info['sample_fields'][:12])}")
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
