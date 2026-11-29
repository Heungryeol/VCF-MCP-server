"""Talk MCP to the running gateway the way Private AI Services does.

    python3 selftest.py [--env /etc/brcm-mcp/brcm-mcp.env] [--host 127.0.0.1] [--min-tools 1]

initialize -> notifications/initialized -> tools/list, with the token and the
session id the server hands out (MCP_STATELESS=false). Exits 0 only when the
tool list comes back non-empty. Stdlib only, so it runs with any python3.

/healthz answering is not enough: the health probe sits in front of the
token check and the MCP app, so a gateway whose MCP side is broken still
says "ok". The OVA build runs this under systemd before exporting.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request


def env_value(path: str, key: str) -> str:
    """Last KEY=value in an EnvironmentFile, with one level of quotes removed."""
    value = ""
    with open(path, encoding="utf-8") as handle:
        for raw in handle:
            line = raw.strip()
            if line.startswith(key + "="):
                value = line.split("=", 1)[1].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value


def rpc(url: str, headers: dict, body: dict, timeout: float):
    request = urllib.request.Request(url, json.dumps(body).encode(), headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8", "replace")
        session = response.headers.get("mcp-session-id")
    for line in raw.splitlines():        # SSE framing, when the server streams
        if line.startswith("data:"):
            raw = line[5:]
            break
    return session, (json.loads(raw) if raw.strip() else None)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env", default="/etc/brcm-mcp/brcm-mcp.env")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--min-tools", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=60)
    args = parser.parse_args()

    port = env_value(args.env, "MCP_PORT") or "8080"
    path = env_value(args.env, "MCP_PATH") or "/mcp"
    token = env_value(args.env, "MCP_API_TOKEN")
    scheme = env_value(args.env, "MCP_API_TOKEN_SCHEME") or "Apikey"
    url = f"http://{args.host}:{port}{path}"
    headers = {"Content-Type": "application/json",
               "Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"{scheme} {token}"

    try:
        session, init = rpc(url, headers, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "brcm-selftest", "version": "1"}}}, args.timeout)
        if session:
            headers["Mcp-Session-Id"] = session
        rpc(url, headers, {"jsonrpc": "2.0", "method": "notifications/initialized"}, args.timeout)
        _, listing = rpc(url, headers, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, args.timeout)
    except urllib.error.HTTPError as exc:
        print(f"selftest: {url} answered HTTP {exc.code} "
              f"({'token rejected' if exc.code == 401 else exc.reason})")
        return 1
    except (urllib.error.URLError, OSError, ValueError) as exc:
        print(f"selftest: {url} -- {exc}")
        return 1

    tools = [t["name"] for t in (listing or {}).get("result", {}).get("tools", [])]
    server = (init or {}).get("result", {}).get("serverInfo", {}).get("name", "?")
    print(f"selftest: {server} at {url}, session={'yes' if session else 'no'}, "
          f"{len(tools)} tools: {', '.join(tools)}")
    return 0 if len(tools) >= args.min_tools else 1


if __name__ == "__main__":
    sys.exit(main())
