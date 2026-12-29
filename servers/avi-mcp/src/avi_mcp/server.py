"""FastMCP server for VMware Avi Load Balancer.

The gateway builds it like every product: Config.from_env(), load_index(), build_server(config, index,
client). Run alone with `avi-mcp` (MCP over HTTP on MCP_PORT, default 8085).
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import Any, Dict

from .api_client import AviClient
from .config import Config
from .service import AviService

log = logging.getLogger("avi_mcp")

SHORT_INSTRUCTIONS = (
    "Avi (avi_*): the Avi Load Balancer -- virtual services, VIPs, health scores, pools and their "
    "servers, service engines, Avi VrfContext objects, Avi alerts -> avi_query. Print `reply` verbatim.")

INSTRUCTIONS = SHORT_INSTRUCTIONS + (
    " One call per question; the server picks the object kind from the sentence. Read-only: it never "
    "changes the controller. A failed sign-in is said as such, never answered from memory.")

QUERY_DESC = ("Avi Load Balancer question in one call: virtual services (state UP/DOWN, health score, "
              "VIP, ports, pool), pools (servers up/total), service engines (state, connected, SE group, "
              "version) or recent Avi alerts -- the sentence decides which. 'down'/'문제' lists only "
              "the ones not UP, 'health' sorts lowest first. Also: 'Avi 상태 요약' (every problem object at once), "
              "'VIP 10.0.0.10 접속 안 돼' / 'web-vs 점검' (one service: its engines and their hosts, its pool's "
              "servers, its alerts), 'web-pool 멤버 상태' / 'Avi 풀 멤버 10.1.1.5' (servers one by one), "
              "'Avi VRF 컨텍스트' (the Avi controller's VrfContext objects in every tenant with the NSX VPC path each "
              "stands for -- 'VrfContext not found', a VPC whose VIP is not allocated; an NSX Tier-0 VRF gateway "
              "is nsx_query's). "
              "`request` the user's sentence, `name` an "
              "optional part of the object name ('web-vs'). Print `reply` verbatim.")


class _NoIndex:
    """Avi has no spec index; the gateway still asks every backend for one and its stats."""

    def stats(self) -> Dict[str, Any]:
        return {"index": "none"}


def load_index(config: Config) -> _NoIndex:
    return _NoIndex()


def build_server(config: Config, index: Any, client: AviClient):
    from fastmcp import FastMCP

    service = AviService(config, client)
    override = os.getenv("MCP_INSTRUCTIONS")
    text = INSTRUCTIONS if override is None else (
        SHORT_INSTRUCTIONS if override.strip().lower() == "short" else
        None if override.strip().lower() in ("", "none", "off") else override)
    mcp = FastMCP(name="avi-mcp", instructions=text)
    lean = os.getenv("MCP_LEAN_TOOLS", "false").strip().lower() in ("1", "true", "yes", "on")

    @mcp.tool(name="avi_query", description=QUERY_DESC)
    async def avi_query(request: str, name: str = "") -> Dict[str, Any]:
        log.info("TOOL avi_query %s", {k: v for k, v in {"request": request, "name": name}.items() if v})
        return await service.query(request, name=name)

    if not lean:
        @mcp.tool(name="avi_server_info",
                  description="Sign-in to the Avi Controller, its version, the API version used and "
                              "how many virtual services, pools and service engines it reports.")
        async def avi_server_info() -> Dict[str, Any]:
            return await service.server_info()

    mcp.service = service      # tests and the gateway's check reach the service here
    return mcp


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="avi-mcp")
    parser.add_argument("--port", type=int, default=int(os.getenv("MCP_PORT", "8085")))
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
    mcp = build_server(config, load_index(config), AviClient(config))
    mcp.run(transport="http", host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
