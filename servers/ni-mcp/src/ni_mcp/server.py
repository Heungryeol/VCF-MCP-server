"""FastMCP server for VCF Operations for Networks (Network Insight).

The gateway builds it like every product: Config.from_env(), load_index(), build_server(config, index, client).
Run alone with `ni-mcp` (MCP over HTTP on MCP_PORT, default 8086).
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import Any, Dict

from .api_client import NiClient
from .config import Config
from .service import NiService

log = logging.getLogger("ni_mcp")

SHORT_INSTRUCTIONS = (
    "Operations for Networks (ni_*): open network problem events, the flows between two VMs or to/from one VM, "
    "and a VM's IPs -> ni_query. Print `reply` verbatim.")

INSTRUCTIONS = SHORT_INSTRUCTIONS + (
    " One call per question. Read-only. Firewall path analysis and micro-segmentation planning are not served yet: "
    "the reply says so -- never answer them from memory.")

QUERY_DESC = ("VCF Operations for Networks question in one call: open problem events (severity, object, status; NI's alerts are these), "
              "flows between two VMs (`name` and `peer`) or to/from one VM (`name`) with port, protocol and firewall "
              "action, or a VM's IP addresses (`name` alone). The period is read from the sentence ('최근 3일'), "
              "default last 24 hours. `request` the user's sentence. Print `reply` verbatim.")


class _NoIndex:
    """No spec index; the gateway still asks every backend for one and its stats."""

    def stats(self) -> Dict[str, Any]:
        return {"index": "none"}


def load_index(config: Config) -> _NoIndex:
    return _NoIndex()


def build_server(config: Config, index: Any, client: NiClient):
    from fastmcp import FastMCP

    service = NiService(config, client)
    override = os.getenv("MCP_INSTRUCTIONS")
    text = INSTRUCTIONS if override is None else (
        SHORT_INSTRUCTIONS if override.strip().lower() == "short" else
        None if override.strip().lower() in ("", "none", "off") else override)
    mcp = FastMCP(name="ni-mcp", instructions=text)
    lean = os.getenv("MCP_LEAN_TOOLS", "false").strip().lower() in ("1", "true", "yes", "on")

    @mcp.tool(name="ni_query", description=QUERY_DESC)
    async def ni_query(request: str, name: str = "", peer: str = "") -> Dict[str, Any]:
        log.info("TOOL ni_query %s", {k: v for k, v in {"request": request, "name": name, "peer": peer}.items() if v})
        return await service.query(request, name=name, peer=peer)

    if not lean:
        @mcp.tool(name="ni_server_info",
                  description="Sign-in to Operations for Networks and how many VMs and problem events it reports.")
        async def ni_server_info() -> Dict[str, Any]:
            return await service.server_info()

    mcp.service = service
    return mcp


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="ni-mcp")
    parser.add_argument("--port", type=int, default=int(os.getenv("MCP_PORT", "8086")))
    parser.add_argument("--host", default=os.getenv("MCP_HOST", "0.0.0.0"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    config = Config.from_env()
    problems = config.validate()
    if problems:
        for p in problems:
            log.error(p)
        return 2
    mcp = build_server(config, load_index(config), NiClient(config))
    mcp.run(transport="http", host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
