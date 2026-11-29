"""One MCP endpoint for vCenter, NSX, VCF Operations and VCF Operations for Logs.

Private AI Services registers one URL and one token, and the agent sees
every product's tools in one list. Each product stays its own FastMCP
server (its own auth, response budget and tool names); the gateway mounts
them into a parent server and puts the shared HTTP plumbing -- token check,
health probe, Accept normaliser, JSON adapter, call log -- in front once.

Tool names are already prefixed per product (vcenter_*, nsx_*, ops_*, logs_*), so the
mount adds no prefix of its own: the names the agent instructions and the
regression fixtures already use stay valid.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from typing import List, Optional

from .backends import BACKENDS, Backend, build_backend, close_all, wanted

log = logging.getLogger("brcm_mcp")

ROUTING_HINT = (
    "Pick the product by the question: VMs, hosts, clusters, datastores, "
    "snapshots, port groups -> vcenter_*; segments, gateways, firewall, "
    "groups, transport/edge nodes -> nsx_*; alerts, metrics, trends, top-N "
    "by performance, capacity forecasts -> ops_*; why it failed, log lines, "
    "an alert with its logs, related objects' logs -> logs_*; a host's "
    "maintenance-mode vSAN pre-check (data to move) -> vcenter_query with the host as name; "
    "vSAN capacity/resync/slack/what-if/policy/forecast -> ops_query. One question, one call."
)


def fleet_hint(targets) -> str:
    """One line naming the other VCF domains, so the model keeps the name in `request`."""
    if not targets:
        return ""
    others = [t for t in targets if not t.primary]
    if not others:
        return ""
    keys = [t.domain.key for t in others[:20]]
    return ("Several VCF domains are connected: " + ", ".join(keys)
            + (" ..." if len(others) > 20 else "")
            + ". Keep the domain, vCenter or NSX name the user gave in `request`; the answer's first"
              " line names where it was read from (\"**<infrastructure>**(...) 에서 조회한 결과입니다.\" or"
              " [대상(target): ...]). Without one, the answer is from the default domain.")


def build_instructions(backends: List[Backend], targets=None) -> Optional[str]:
    """Combine the mounted products' instructions into one text.

    A mounted server's own instructions are not sent to the client -- only
    the parent's are -- so the gateway has to carry them. MCP_INSTRUCTIONS
    keeps the meaning it has in each product: unset = full text, "short" =
    one line per product, "none" = nothing, anything else = verbatim.
    """
    override = os.getenv("MCP_INSTRUCTIONS")
    if override is not None and override.strip().lower() in ("", "none", "off"):
        return None
    if override is not None and override.strip().lower() not in ("short",):
        return override
    short = override is not None
    parts = [ROUTING_HINT] + [h for h in [fleet_hint(targets)] if h]
    for backend in backends:
        text = backend.short_instructions if short else backend.instructions
        if text:
            parts.append(f"[{backend.spec.title}] {text.strip()}")
    return "\n\n".join(parts)


def compose(backends: List[Backend], targets=None):
    """Mount every built backend into one parent FastMCP server.

    `targets` are the fleet's other domains (fleet.py): copies of the
    per-domain products that are called, not mounted, so the tool list stays
    one set of names.
    """
    from fastmcp import FastMCP

    parent = FastMCP(name="brcm-mcp", instructions=build_instructions(backends, targets))
    for backend in backends:
        parent.mount(backend.mcp)
        log.info("[%s] mounted %s", backend.spec.name, backend.spec.title)
    # Outermost, so the hand-over and the fleet still read the products' JSON
    # and only the final answer is turned into plain text (plain.py).
    # BRCM_PLAIN_REPLY=false sends every result as JSON again.
    if os.getenv("BRCM_PLAIN_REPLY", "true").strip().lower() not in ("0", "false", "no", "off"):
        from .plain import make_plain_middleware
        parent.add_middleware(make_plain_middleware())
    # Inside the plain-text layer: it records the products' JSON and where the
    # hand-over/fleet sent the call (flow.py, read by `brcm-setup flow`).
    from .flow import make_flow_middleware
    flow = make_flow_middleware()
    if flow is not None:
        parent.add_middleware(flow)
    # Each product refuses another product's question as if it ran alone;
    # behind one endpoint the owner is mounted, so answer from it instead.
    from .handover import make_middleware
    parent.add_middleware(make_middleware(
        {f"{b.spec.tool_prefix}query" for b in backends}))
    # The infrastructure overview (infra.py) reads every vCenter: the mounted one through the hand-over,
    # the fleet's other domains and legacy vCenters through their copies.
    from . import infra
    infra.configure(targets)
    # The hand-over asks targets.gate whether a sentence names a legacy vCenter (vCenter tools only) or a target's
    # bare name (its infrastructure's summary).
    from . import targets as targets_mod
    targets_mod.configure(targets)
    if targets:
        # Between the hand-over and the fleet router: an every-environment question is fanned out to the configured
        # vCenter (through the router) and every copy, a forwarded one too; anything else falls through unchanged.
        parent.add_middleware(targets_mod.make_all_targets_middleware(targets))
        # Added after the handover, so a forwarded call reaches the named domain too.
        from .fleet import make_fleet_middleware
        parent.add_middleware(make_fleet_middleware(targets))
    return parent


def wrap_http(mcp_app, backends: List[Backend], path: str, targets=None):
    """Put the shared HTTP plumbing in front of the composed app.

    Same order, inside out, as each product's own main(): shutdown hook,
    Accept normaliser, JSON adapter, call log, token gate, health probe.
    The middleware classes come from the vCenter package because the three
    copies are the same code and vCenter's carries the call logger.
    asgi and auth import only the standard library, so a vCenter whose
    tools or documents fail to load does not stop them (QA 2026-10-16);
    vcenter_mcp.server is not imported on this path.
    """
    from vcenter_mcp.asgi import (AcceptNormalizer, CallLogger,
                                  JsonResponseAdapter, ShutdownHook)
    from vcenter_mcp.auth import HealthMiddleware, StaticTokenMiddleware

    close_backends = close_all(backends)

    async def close_everything() -> None:
        await close_backends()
        if targets:
            from .fleet import close_targets
            await close_targets(targets)
    app = ShutdownHook(mcp_app, close_everything)
    app = AcceptNormalizer(app, path=path)
    app = JsonResponseAdapter(app, path=path)
    app = CallLogger(app, path=path)

    token = os.getenv("MCP_API_TOKEN") or None
    if token:
        app = StaticTokenMiddleware(
            app, token=token,
            header=os.getenv("MCP_API_TOKEN_HEADER", "Authorization"),
            # Same default as every product's Config: a registration made
            # against a single-product server keeps working against this one.
            scheme=os.getenv("MCP_API_TOKEN_SCHEME", "Apikey"))
        log.info("static token auth enabled")
    else:
        log.warning("MCP_API_TOKEN is not set - the MCP endpoint is UNAUTHENTICATED")
    return HealthMiddleware(app)


def parse_env_value(raw: str) -> str:
    """Decode one EnvironmentFile value the way systemd 253 does.

    The installer writes passwords quoted (lib.sh quote_env) so that spaces,
    '#', '$' and quotes survive. Stripping the quotes is not enough: a value
    like "it's \\$x" must come back as it's $x, or a check run by hand logs
    in with a different password than the service uses.
      'single'   everything literal up to the closing quote
      "double"   backslash keeps a following " \\ ` $ ; before any other
                 character both are kept
      unquoted   backslash keeps the next character; whitespace trimmed
    """
    value = raw.strip()
    out, i = [], 0
    while i < len(value):
        ch = value[i]
        if ch == "'":
            end = value.find("'", i + 1)
            if end < 0:
                end = len(value)
            out.append(value[i + 1:end])
            i = end + 1
        elif ch == '"':
            i += 1
            while i < len(value) and value[i] != '"':
                if value[i] == "\\" and i + 1 < len(value):
                    nxt = value[i + 1]
                    out.append(nxt if nxt in '"\\`$' else "\\" + nxt)
                    i += 2
                else:
                    out.append(value[i])
                    i += 1
            i += 1
        elif ch == "\\" and i + 1 < len(value):
            out.append(value[i + 1])
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def load_env_file(path: str) -> None:
    """Read KEY=VALUE lines into the environment without overriding it.

    systemd passes the file to the service itself; this is for running by
    hand (`brcm-mcp --env-file ...`, `python -m brcm_mcp.check`), so values
    are decoded with systemd's rules -- see parse_env_value.
    """
    with open(path, encoding="utf-8") as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line[0] in "#;" or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), parse_env_value(value))


# The gateway owns these startup diagnostics. main() used to import them from
# vcenter_mcp.server, which loads vCenter's tools and documents: a broken
# vcenter_mcp then stopped the gateway even with vCenter not configured
# (CLAUDE.md rule 3; QA 2026-10-16). vCenter's versions started from the same
# idea but describe a single-product server; the two evolve separately and
# are not expected to stay in sync.
def _port_in_use(host: str, port: int) -> Optional[str]:
    """A short description of what holds the port, or None when it is free."""
    import socket

    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        if sock.connect_ex((probe_host, port)) != 0:
            return None
    # Something is listening. Try to name it, but never fail because we could not.
    try:
        import subprocess
        out = subprocess.run(["ss", "-tlnp"], capture_output=True, text=True, timeout=5).stdout
        for line in out.splitlines():
            if f":{port} " in line or line.rstrip().endswith(f":{port}"):
                return line.strip()
    except Exception:  # noqa: BLE001 - diagnostics only
        pass
    return f"something is already listening on {probe_host}:{port}"


def _mounted_paths(app) -> list:
    """Best-effort "METHODS path" list of an ASGI app's routes, for the startup log."""
    found = []
    try:
        for route in getattr(app, "routes", []):
            path_value = getattr(route, "path", None)
            if not path_value:
                continue
            methods = getattr(route, "methods", None)
            verbs = ",".join(sorted(methods)) if methods else "MOUNT"
            found.append(f"{verbs} {path_value}")
    except Exception:  # noqa: BLE001 - diagnostics must never break startup
        pass
    return found or ["(route table not introspectable)"]


def build_all(check_only: bool = False) -> List[Backend]:
    """Build every wanted backend; skip (with a log line) the ones that fail."""
    built: List[Backend] = []
    for spec in BACKENDS:
        if not wanted(spec):
            log.info("[%s] skipped (%s not set and not in BRCM_BACKENDS)",
                     spec.name, spec.host_env)
            continue
        try:
            backend = build_backend(spec, check_only=check_only)
        except Exception:  # noqa: BLE001 - one broken product must not take down the rest
            log.exception("[%s] failed to load", spec.name)
            continue
        if backend is not None:
            built.append(backend)
    return built


def build_fleet(backends: List[Backend]):
    """The fleet's other domains, or [] when FLEET_SDDC_MANAGERS is not set.

    Discovery failure is logged and leaves the configured products as they
    are: one SDDC Manager down must not stop the gateway (CLAUDE.md 3).
    """
    from .fleet import FleetConfig, build_targets, discover, fleet_left, legacy_only
    config = FleetConfig.from_env()
    if not config.enabled:
        return []
    problems = config.problems()
    if problems:
        # The problems are the SDDC Managers' (their account): a legacy vCenter with its own account still loads
        # (review R605-10 -- they all stayed off with the VCF half).
        alone = legacy_only(config)
        for problem in problems:
            log.error("fleet: %s -- %s", problem, fleet_left(alone))
        if alone is None:
            return []
        config = alone
    import asyncio
    try:
        domains, errors = asyncio.run(discover(config))
    except Exception:  # noqa: BLE001
        log.exception("fleet: discovery failed -- serving the configured products only")
        return []
    for error in errors:
        log.warning("fleet: %s", error)
    targets = build_targets(domains, backends, config.products)
    log.info("fleet: %d domain(s) found, %d other domain(s) with copies", len(domains),
             sum(1 for t in targets if not t.primary and t.servers))
    return targets


def main(argv: Optional[list] = None) -> int:
    """Build the products, compose them, and serve on one port.

    Returns:
        0 on a clean exit or after --check, 2 when no product could be
        loaded, 3 when the port is already in use.
    """
    parser = argparse.ArgumentParser(prog="brcm-mcp")
    parser.add_argument("--transport", choices=["http", "sse", "stdio"])
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--env-file", help="KEY=VALUE file to load first")
    parser.add_argument("--check", action="store_true",
                        help="load each product's spec, print index stats, and exit")
    parser.add_argument("--log-level", default=os.getenv("LOG_LEVEL", "INFO"))
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    if args.env_file:
        load_env_file(args.env_file)

    backends = build_all(check_only=args.check)
    if args.check:
        print(json.dumps({b.spec.name: b.stats for b in backends}, indent=2))
        return 0 if backends else 2
    if not backends:
        log.error("no product was loaded - set at least one of %s",
                  ", ".join(s.host_env for s in BACKENDS))
        return 2

    targets = build_fleet(backends)
    mcp = compose(backends, targets)
    transport = args.transport or os.getenv("MCP_TRANSPORT", "http")
    if transport == "stdio":
        mcp.run(transport="stdio")
        return 0

    import uvicorn

    host = args.host or os.getenv("MCP_HOST", "0.0.0.0")
    port = args.port or int(os.getenv("MCP_PORT", "8080"))
    transport = "sse" if transport == "sse" else "http"
    path = "/sse" if transport == "sse" else os.getenv("MCP_PATH", "/mcp")
    stateless = os.getenv("MCP_STATELESS", "true").strip().lower() not in ("0", "false", "no", "off")

    mcp_app = mcp.http_app(path=path, transport=transport, stateless_http=stateless)
    app = wrap_http(mcp_app, backends, path, targets)

    for route in _mounted_paths(mcp_app):
        log.info("route: %s", route)
    log.info("products: %s", ", ".join(f"{b.spec.name}({b.spec.tool_prefix}*)" for b in backends))
    log.info("serving MCP over %s at http://%s:%d%s", transport, host, port, path)
    log.info("health: http://%s:%d/healthz", host, port)

    holder = _port_in_use(host, port)
    if holder:
        log.error("port %d is already in use (%s). Stop that process, or set "
                  "MCP_PORT to a free port.", port, holder)
        return 3
    uvicorn.run(app, host=host, port=port, log_level=args.log_level.lower())
    return 0


if __name__ == "__main__":
    sys.exit(main())
