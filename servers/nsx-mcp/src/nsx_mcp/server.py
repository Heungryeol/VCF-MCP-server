"""FastMCP entrypoint.

Exposes six meta tools that together cover every operation in the loaded NSX
OpenAPI specs, over Streamable HTTP or SSE -- the two transports VCF
Automation's Private AI Services can register.
"""
from __future__ import annotations

import argparse
import inspect
import json
import logging
import os
import sys
from typing import Any, Dict, Optional

import functools

from .asgi import (AcceptNormalizer, CallLogger, JsonResponseAdapter,
                   ShutdownHook)
from .auth import HealthMiddleware, StaticTokenMiddleware
from .config import Config
from .spec_index import ApiIndex, parse_spec
from .tools import ToolService, slim_result, wire_len
from .wire import as_text
from .api_client import ApiClient

log = logging.getLogger("nsx_mcp")

# These sentences are the only thing telling the agent how to use the tools.
# Three of them earned their place in the field and should survive any edit:
# reads are ONE call, English terms are ADDED to the user's words rather than
# replacing them, and ids are never invented.
INSTRUCTIONS = """\
This server exposes the complete NSX REST API through a small set of meta
tools instead of one tool per endpoint.

READ questions: use nsx_query. ONE call, always. Describe what you want in
English and it finds the right operation and runs it.
  - "list X", "show me Y", "how many Z"  -> nsx_query(request="list X")
  - one object BY NAME                   -> nsx_query(request="<things>",
    name="<the-name>") -- it resolves the name to an id and returns that
    object's detail, still in one call.
Do not use the three-step flow for reads. Every extra tool call is a chance for
the agent runtime to cut the conversation short.

WRITE operations, or a read that nsx_query could not resolve:
  1. nsx_search_api   - find candidate operations from a natural-language need
  2. nsx_describe_api - read the exact parameters and body schema. Never
     guess a payload.
  3. nsx_invoke_api   - execute it.

Add ENGLISH terms, do not REPLACE the user's words. The catalog is indexed from
the English OpenAPI spec, so English ranks better there -- but some questions are
routed by the words the user actually used, and paraphrasing them away is how
those questions stop working. Keep their sentence and append the English terms.
Answer the user in whatever language they used.

Never invent `select` field names. If a select matches nothing the result comes
back with `available` listing the real field names -- use those.

Object IDs are required by most paths; obtain them from a list operation first,
never invent them. A name is not an id, and an id you saw earlier in the
conversation is not interchangeable with the name the user just said -- using a
stale id returns the wrong object's data with no error at all.

On the policy API the PATH IS THE ID. /infra/segments/web-01 is the segment
called web-01, and a policy object's `path` field is how every other object
refers to it -- a group's members, a rule's source, a segment's gateway are all
paths. When the user asks what something is attached to, read the path in that
field rather than looking the object up again.

ACCEPTED IS NOT APPLIED. NSX takes a configuration change as intent and pushes
it to the enforcement points afterwards. A 200 means the manager stored it, not
that it is in effect. When a user asks whether a change took, or why it has not,
read the realization state -- do not report success from the status code alone.

Firewall rules are ordered, and the order decides the outcome. When you list
rules, keep them in the order the API returned and say the sequence number.
A rule quoted out of order can read as allowing exactly what it denies.

Anything that is not a GET changes the customer's production network -- a
firewall rule or a gateway edit can take a running workload off the network.
State plainly what will change, get the user's agreement, then pass
confirm=true. If the server is in read-only mode such calls are refused.
"""

SHORT_INSTRUCTIONS = (
    "Read-only-first access to the NSX policy and manager REST API "
    "(segments, gateways, groups, distributed firewall, transport nodes). "
    "Use nsx_query for any read in ONE call; search/describe/invoke only for "
    "writes. On the policy API the path is the id, and a 200 means the intent "
    "was accepted, not realized. Search in English; answer in the user's "
    "language."
)


def load_index(config: Config) -> ApiIndex:
    """Load OpenAPI specs from a directory, a file, or an https URL.

    Args:
        config: Supplies `spec_source` and, for an https source, the TLS
            verification setting.

    Returns:
        An ApiIndex holding every operation found in the source.

    Raises:
        FileNotFoundError: The local spec path does not exist.
        RuntimeError: The source parsed but held no operations.
        httpx.HTTPStatusError: A remote spec URL answered with an error.
    """
    index = ApiIndex()
    source = config.spec_source
    if source.startswith(("http://", "https://")):
        import httpx
        verify: Any = config.tls_verify()
        response = httpx.get(source, verify=verify, timeout=120.0,
                             follow_redirects=True)
        response.raise_for_status()
        document = parse_spec(response.text, source)
        count = index.add_spec(document, os.path.basename(source) or "remote")
        log.info("indexed %d operations from %s", count, source)
    else:
        if not os.path.exists(source):
            raise FileNotFoundError(
                f"NSX_SPEC_SOURCE '{source}' does not exist. Pull the spec off "
                "the manager with scripts/fetch-spec.sh, or mount the offline "
                "spec bundle into the container at /opt/specs."
            )
        count = index.load_path(source)
        log.info("indexed %d operations from %s", count, source)
    if not index.operations:
        raise RuntimeError(f"no OpenAPI operations found in {source}")

    # The repo ships a 10-operation demo spec whose paths collide with the real
    # ones. Loaded alongside vcenter.yaml it wins the plain op_ids on filename
    # order, so searches surface the toy contract and the real operation gets a
    # suffixed id -- a subtle way to demo against the wrong schema.
    if "mini-nsx" in index.specs and len(index.specs) > 1:
        others = ", ".join(n for n in sorted(index.specs) if n != "mini-nsx")
        log.error("=" * 72)
        log.error("THE DEMO SPEC IS SHADOWING YOUR REAL API")
        log.error("'mini-nsx' is loaded alongside %s.", others)
        log.error("Its 10 operations use the /api prefix that the real spec")
        log.error("leaves to its servers block, so they win the plain op_ids")
        log.error("and every query resolves to the toy contract.")
        log.error("  rm %s/mini-nsx.yaml && systemctl restart nsx-mcp",
                  source)
        log.error("=" * 72)
    return index


def _port_in_use(host: str, port: int) -> Optional[str]:
    """Return a short description of what holds the port, or None if it is free.

    Args:
        host: The bind address; a wildcard is probed as 127.0.0.1.
        port: The TCP port to probe.

    Returns:
        The matching `ss -tlnp` line, a generic sentence when the process
        cannot be named, or None when the port is free.
    """
    import socket

    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        if sock.connect_ex((probe_host, port)) != 0:
            return None

    # Something is listening. Try to name it, but never fail because we could not.
    try:
        import subprocess
        out = subprocess.run(["ss", "-tlnp"], capture_output=True, text=True,
                             timeout=5).stdout
        for line in out.splitlines():
            if f":{port} " in line or line.rstrip().endswith(f":{port}"):
                return line.strip()
    except Exception:  # noqa: BLE001 - diagnostics only
        pass
    return f"something is already listening on {probe_host}:{port}"


def _mounted_paths(app) -> list:
    """Best-effort list of the paths an ASGI app registered, for the startup log.

    Args:
        app: The ASGI app to introspect. Anything without a usable `routes`
            attribute simply yields the placeholder.

    Returns:
        One "VERB path" string per route (or "MOUNT path" for a mount), or a
        single placeholder entry when nothing could be read.
    """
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


def build_server(config: Config, index: ApiIndex, client: ApiClient):
    """Create the FastMCP server and register the meta tools on it.

    The tool signatures depend on `config.simple_schema`: flat scalars by
    default, richer Optional/dict types when it is switched off. The
    instructions text can be shrunk or dropped with MCP_INSTRUCTIONS.

    Args:
        config: Runtime settings. Decides the instructions text, the schema
            mode, and the safety policy the tools go on to enforce.
        index: The loaded OpenAPI operations the tools search and invoke.
        client: HTTP client used to reach the product API.

    Returns:
        A configured FastMCP instance, ready to run over stdio or to mount
        as an ASGI app.
    """
    from fastmcp import FastMCP

    service = ToolService(config, index, client)
    # Some platforms store or validate the initialize result and quietly give
    # up on tool discovery when it is larger than they expect. MCP_INSTRUCTIONS
    # lets an operator shrink or drop the instructions text without a rebuild:
    #   unset          -> the full text (default)
    #   "short"        -> a one-line summary
    #   "none"/""      -> no instructions at all
    #   anything else  -> used verbatim
    override = os.getenv("MCP_INSTRUCTIONS")
    if override is None:
        instructions = INSTRUCTIONS
    elif override.strip().lower() == "short":
        instructions = SHORT_INSTRUCTIONS
    elif override.strip().lower() in ("", "none", "off"):
        instructions = None
    else:
        instructions = override
    log.info("instructions: %d chars",
             len(instructions) if instructions else 0)

    mcp = FastMCP(name="nsx-mcp", instructions=instructions)

    # Every parameter below is a flat scalar. Optional[str] renders as
    # {"anyOf":[{"type":"string"},{"type":"null"}]} and a dict parameter as a
    # nested object schema -- neither of which some tool-calling stacks can
    # express, and they respond by never calling the tool at all rather than
    # by reporting an error. "" and 0 stand in for "not set". Set
    # MCP_SIMPLE_SCHEMA=false to expose the richer signatures instead.
    simple = config.simple_schema
    log.info("tool schema mode: %s", "simple scalars" if simple else "rich types")

    def traced(fn):
        """Log every tool call: name, arguments, and how it turned out.

        A tool that returns {"error": ...} still answers HTTP 200, so from the
        transport logs alone a failing agent looks identical to a healthy one.
        This is the line that tells them apart.

        Args:
            fn: The tool function to wrap; sync and async are both handled.

        Returns:
            A wrapper carrying the original name and signature, so FastMCP
            still derives the right parameter schema from it.
        """
        name = fn.__name__

        def summarize(result: Any) -> str:
            """Describe what a tool returned, in one log line.

            Args:
                result: The tool's return value.

            Returns:
                "ERROR <code>: <detail>" for an error dict, otherwise the
                wire size and the first few keys.
            """
            if isinstance(result, dict):
                if "error" in result:
                    return f"ERROR {result['error']}: {str(result.get('detail', ''))[:200]}"
                # 게이트와 같은 자로 잰다. 예전에는 여기만 압축 JSON 이라
                # 로그의 숫자가 실제로 나가는 크기의 절반으로 보였다.
                size = wire_len(result)
                shown = list(result)[:6]
                keys = ",".join(shown)
                if len(result) > len(shown):
                    keys += f",+{len(result) - len(shown)}"
                return f"ok ({size} chars; keys: {keys})"
            return f"ok ({type(result).__name__})"

        def render_args(kwargs: Dict[str, Any]) -> str:
            """Render the call's arguments short enough for one log line.

            Args:
                kwargs: The keyword arguments the tool was called with.

            Returns:
                JSON of the arguments that were actually set, with strings
                cut to 120 characters and the whole line to 400.
            """
            shown = {k: (v[:120] if isinstance(v, str) else v)
                     for k, v in kwargs.items() if v not in ("", None, False)}
            return json.dumps(shown, ensure_ascii=False, default=str)[:400]

        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def awrapper(**kwargs):
                """Log the call, await the tool, then log the outcome."""
                log.info("TOOL %s %s", name, render_args(kwargs))
                result = await fn(**kwargs)
                log.info("TOOL %s -> %s", name, summarize(result))
                return as_text(result)
            return awrapper

        @functools.wraps(fn)
        def wrapper(**kwargs):
            """Log the call, run the tool, then log the outcome."""
            log.info("TOOL %s %s", name, render_args(kwargs))
            result = fn(**kwargs)
            log.info("TOOL %s -> %s", name, summarize(result))
            return as_text(result)
        return wrapper

    @mcp.tool(
        output_schema=None,
        name="nsx_list_categories",
        description=("List the NSX API namespaces (e.g. "
                     "with operation counts. "
                     "Use this to orient yourself before searching."),
    )
    @traced
    def nsx_list_categories(prefix: str = "", depth: int = 2) -> Dict[str, Any]:
        """MCP tool: list the API namespaces with their operation counts.

        Args:
            prefix: Keep only categories under this dotted prefix; "" keeps
                all of them.
            depth: How many dotted segments of each category name to keep,
                clamped to 1..4 by the service.

        Returns:
            The service's category listing, trimmed to the response cap.
        """
        return service.list_categories(prefix=prefix, depth=depth)

    @mcp.tool(
        output_schema=None,
        name="nsx_search_api",
        description=("Search every NSX API operation by natural language, in "
                     "ENGLISH, e.g. 'power off a virtual machine' or 'list "
                     "datastores in a cluster'. Returns ranked op_ids to pass to "
                     "nsx_describe_api. Leave method and category empty "
                     "unless you need to narrow the search."),
    )
    @traced
    def nsx_search_api(
        query: str,
        limit: int = 8,
        method: str = "",
        category: str = "",
        include_mutating: bool = True,
    ) -> Dict[str, Any]:
        """MCP tool: rank indexed operations against a free-text query.

        Args:
            query: What to search for, in English.
            limit: Maximum hits to return, clamped to the configured
                maximum.
            method: Restrict to one HTTP method; "" means any.
            category: Restrict to one dotted category; "" means any.
            include_mutating: When False, drop every non-GET operation.

        Returns:
            The service's ranked results, each a brief op summary carrying
            the op_id to pass on to nsx_describe_api.
        """
        return service.search_api(query=query, limit=limit, method=method,
                                  category=category,
                                  include_mutating=include_mutating)

    @mcp.tool(
        output_schema=None,
        name="nsx_describe_api",
        description=("Show the full contract of one operation: path parameters, "
                     "query parameters, request body schema, responses and an "
                     "example call. Always call this before invoking. Pass "
                     "max_depth=0 for the server default."),
    )
    @traced
    def nsx_describe_api(
        op_id: str,
        max_depth: int = 0,
        include_example: bool = True,
    ) -> Dict[str, Any]:
        """MCP tool: show the full contract of one operation.

        Args:
            op_id: The operation to describe, as returned by search_api.
            max_depth: How deep to expand $ref-ed schemas; 0 means use the
                server default (config.max_schema_depth).
            include_example: When True, include an example call and, if the
                server has usage examples on, an English usage sentence.

        Returns:
            The service's description of the operation, or an error dict
            with "did_you_mean" when op_id is unknown.
        """
        return service.describe_api(op_id=op_id, max_depth=max_depth,
                                    include_example=include_example)

    invoke_description = (
        "Execute a NSX API operation. op_id comes from nsx_search_api. "
        'path_params, query and body are JSON objects passed as strings, e.g. '
        'path_params=\'{"vm": "vm-101"}\' and query=\'{"names": ["web01"]}\'. '
        "Leave them as empty strings when the operation needs none. "
        'Pass select="vm,name,power_state" to keep only those fields of each '
        "result -- do this whenever the user asked about specific attributes, "
        "so more records fit in the response. Non-GET calls change production "
        "state and require confirm=true."
    )

    if simple:
        @mcp.tool(output_schema=None, name="nsx_invoke_api", description=invoke_description)
        @traced
        async def nsx_invoke_api(
            op_id: str,
            path_params: str = "",
            query: str = "",
            body: str = "",
            confirm: bool = False,
            select: str = "",
        ) -> Dict[str, Any]:
            """MCP tool (flat-scalar variant): execute one operation.

            Args:
                op_id: The operation to invoke, from nsx_search_api.
                path_params: Path placeholder values as a JSON object
                    string, e.g. '{"vm": "vm-101"}'; "" when there are none.
                query: Query filters as a JSON object string; "" for none.
                body: Request body as a JSON string; "" for none.
                confirm: Must be True for a mutating call when the policy
                    requires confirmation.
                select: Comma-separated fields to keep per result, so more
                    records fit in the response; "" keeps every field.

            Returns:
                The service's shaped response, or an error dict when the
                arguments, the policy, or the API call itself failed.
            """
            return await service.invoke_api(op_id=op_id, path_params=path_params,
                                            query=query, body=body,
                                            confirm=confirm, select=select)

        @mcp.tool(
        output_schema=None,
            name="nsx_raw_request",
            description=("Escape hatch for endpoints missing from the loaded "
                         "OpenAPI spec. Prefer nsx_invoke_api. query and "
                         "body are JSON objects passed as strings. Same "
                         "confirmation rules apply."),
        )
        @traced
        async def nsx_raw_request(
            method: str,
            path: str,
            query: str = "",
            body: str = "",
            confirm: bool = False,
        ) -> Dict[str, Any]:
            """MCP tool (flat-scalar variant): call an unindexed endpoint.

            Args:
                method: HTTP method to use.
                path: API path to call, relative to the configured host.
                query: Query parameters as a JSON object string; "" for
                    none.
                body: Request body as a JSON string; "" for none.
                confirm: Must be True for a mutating call when the policy
                    requires confirmation.

            Returns:
                The service's shaped response, under the same read-only and
                confirmation rules as nsx_invoke_api.
            """
            return await service.raw_request(method=method, path=path,
                                             query=query, body=body,
                                             confirm=confirm)
    else:
        @mcp.tool(output_schema=None, name="nsx_invoke_api", description=invoke_description)
        @traced
        async def nsx_invoke_api(  # noqa: F811
            op_id: str,
            path_params: Optional[Dict[str, Any]] = None,
            query: Optional[Dict[str, Any]] = None,
            body: Optional[Any] = None,
            confirm: bool = False,
            select: str = "",
        ) -> Dict[str, Any]:
            """MCP tool (rich-schema variant): execute one operation.

            Same behaviour as the flat-scalar variant; only the declared
            types differ, so objects arrive as objects instead of as JSON
            strings.

            Args:
                op_id: The operation to invoke, from nsx_search_api.
                path_params: Path placeholder values; None when none apply.
                query: Query filters; None when none apply.
                body: Request body; None when none applies.
                confirm: Must be True for a mutating call when the policy
                    requires confirmation.
                select: Comma-separated fields to keep per result; "" keeps
                    every field.

            Returns:
                The service's shaped response, or an error dict when the
                arguments, the policy, or the API call itself failed.
            """
            return await service.invoke_api(op_id=op_id, path_params=path_params,
                                            query=query, body=body,
                                            confirm=confirm, select=select)

        @mcp.tool(
        output_schema=None,
            name="nsx_raw_request",
            description=("Escape hatch for endpoints missing from the loaded "
                         "OpenAPI spec. Prefer nsx_invoke_api."),
        )
        @traced
        async def nsx_raw_request(  # noqa: F811
            method: str,
            path: str,
            query: Optional[Dict[str, Any]] = None,
            body: Optional[Any] = None,
            confirm: bool = False,
        ) -> Dict[str, Any]:
            """MCP tool (rich-schema variant): call an unindexed endpoint.

            Args:
                method: HTTP method to use.
                path: API path to call, relative to the configured host.
                query: Query parameters; None when none apply.
                body: Request body; None when none applies.
                confirm: Must be True for a mutating call when the policy
                    requires confirmation.

            Returns:
                The service's shaped response, under the same read-only and
                confirmation rules as nsx_invoke_api.
            """
            return await service.raw_request(method=method, path=path,
                                             query=query, body=body,
                                             confirm=confirm)

    @mcp.tool(
        output_schema=None,
        name="nsx_query",
        description=("ONE-CALL read shortcut: describe what you want in English "
                     "('list virtual machines', 'datastores', 'esxi hosts') and "
                     "this searches, picks the best read-only operation and runs "
                     "it, all in a single tool call. Prefer this for any "
                     "read/list question. Pass name=\"example-01\" when the "
                     "user names one object and this resolves the name to its "
                     "id and returns that object's DETAIL -- still one call. "
                     "It returns which operation it used and the filters "
                     "available for refining. "
                     "The server does the arithmetic for you: rows that carry "
                     "capacity and free_space also come back with free_pct "
                     "(percent free, one decimal). Pass sort=\"free_pct asc\" "
                     "or sort=\"memory_size_MiB desc\" to order rows, and "
                     "top=5 to keep only the first few -- both are applied "
                     "across the WHOLE collection before the response is "
                     "trimmed, so \"the five largest\" really is the five "
                     "largest. Do not sort or compute percentages yourself. "
                     "If the user points at an earlier object instead of "
                     "naming it ('이 VM', 'that host'), pass the real "
                     "name if you can find it in the conversation; if you "
                     "cannot, call anyway and the server falls back to the "
                     "last object it resolved in this conversation and tells "
                     "you so in an `assumed` field. "
                     "It never changes anything -- for "
                     "that, use search/describe/invoke with confirm=true."),
    )
    @traced
    async def nsx_query(
        request: str,
        name: str = "",
        # Accept an object as readily as a string. Declaring this `str` made
        # query={"power_states": ["POWERED_ON"]} -- the natural thing to send --
        # fail schema validation before it ever reached the server.
        query: Any = None,
        select: str = "",
        limit: int = 20,
        sort: str = "",
        top: int = 0,
    ) -> Dict[str, Any]:
        """MCP tool: answer one English read question in a single call.

        The server searches, picks the best read-only operation, resolves a
        name to an id when one is given, runs the call and shapes the
        result. It never changes anything.

        Args:
            request: What the user wants, in natural language.
            name: The name of one object the user asked about; the server
                resolves it to an id and returns that object's detail.
                "" for a plain collection question.
            query: Filters to pass to the operation, as a dict or as a JSON
                object string; either form is accepted.
            select: Comma-separated fields to keep per row; "" keeps every
                field that is not empty throughout.
            limit: Row cap used when `top` is not set.
            sort: Field and direction to order by, e.g. "free_pct asc",
                applied across the whole collection before trimming.
            top: Keep only the first N rows after sorting; 0 means no cut.

        Returns:
            The service's shaped response, including which operation was
            used and the filters available for refining, or an error dict
            such as {"error": "no_match"} or a blocked-topic reply.
        """
        return await service.query(request=request, name=name, query=query,
                                   select=select, limit=limit,
                                   sort=sort, top=top)

    @mcp.tool(
        output_schema=None,
        name="nsx_server_info",
        description=("Health and capability report: which specs are indexed, how "
                     "many operations, whether the API session is valid, and "
                     "the active safety policy."),
    )
    @traced
    async def nsx_server_info() -> Dict[str, Any]:
        """MCP tool: report health, indexed specs, limits and safety policy.

        Returns:
            The service's info dict: the loaded source fingerprint, spec
            index statistics, the response limits, the active policy, and
            the result of a health probe against the target API.
        """
        return await service.server_info()

    if config.lean_tools:
        _make_lean(mcp, service, traced)
    return mcp


# The whole tool surface in the fewest tokens that still work: the read tool
# and the health report. The write flow is refused by a read-only server
# anyway, and its schemas cost the model tokens on every turn.
LEAN_TOOLS = ("nsx_query", "nsx_server_info")
LEAN_QUERY_DESCRIPTION = (
    "Answer any NSX READ question in one call: segments, Tier-0/Tier-1 "
    "gateways, the network topology drawn as a chart (\"NSX 토폴로지 그려줘\", "
    "\"<gateway> 구성도\"), transport zones and nodes, edge nodes (status, CPU/memory, BGP "
    "peers), edge clusters, IP pools, distributed and gateway firewall "
    "policies and rules (including which rules apply between two VMs), "
    "groups and their member VMs, services, NSX alarms, NSX Manager cluster "
    "status, and NSX documentation. Not for VM/host/datastore inventory "
    "(vCenter) or performance history (VCF Operations). Put the user's "
    "sentence in `request`; pass `name` when they name one object (a "
    "segment, gateway, policy or group); `sort` (\"<field> desc\") and `top` "
    "for a top-N; `select` only when they ask for specific columns. For "
    "\"나머지 보여줘\" pass that sentence alone. Read-only.")


def _make_lean(mcp, service, traced) -> None:
    """Strip the server down to the read tool and the health report."""
    remove = getattr(mcp, "remove_tool", None)
    if remove is None:
        log.warning("MCP_LEAN_TOOLS is set but this FastMCP cannot remove "
                    "tools; serving the full set")
        return
    remove("nsx_query")

    @mcp.tool(output_schema=None, name="nsx_query", description=LEAN_QUERY_DESCRIPTION)
    @traced
    async def nsx_query(request: str, name: Optional[str] = None,
                        select: Optional[str] = None,
                        sort: Optional[str] = None,
                        top: Optional[int] = None,
                        limit: Optional[int] = None) -> Dict[str, Any]:
        """Lean entry point: the same routing, a smaller contract."""
        rows = max(1, min(int(limit or 15), 50))
        result = await service.query(request=request, name=name or "",
                                     select=select or "", sort=sort or "",
                                     top=int(top or 0), limit=rows)
        return slim_result(result)

    dropped = []
    for tool_name in ("nsx_list_categories", "nsx_search_api",
                      "nsx_describe_api", "nsx_invoke_api", "nsx_raw_request"):
        try:
            remove(tool_name)
            dropped.append(tool_name)
        except Exception:                                  # noqa: BLE001
            pass
    log.info("lean tool set (MCP_LEAN_TOOLS): serving %s; dropped %s",
             ", ".join(LEAN_TOOLS), ", ".join(dropped) or "nothing")


def main(argv: Optional[list] = None) -> int:
    """Command-line entrypoint: configure, load the specs, and serve.

    Command-line flags override the environment. With --check the index
    statistics are printed and nothing is served. Over HTTP or SSE the app
    is wrapped in the shutdown hook, the Accept normaliser, the JSON
    adapter, the optional token gate, and the health endpoint, in that
    order from the inside out.

    Args:
        argv: Argument list to parse; None reads sys.argv.

    Returns:
        A process exit code: 0 on a clean run or after --check, 2 when the
        configuration is invalid, 3 when the port is already in use.
    """
    parser = argparse.ArgumentParser(prog="nsx-mcp")
    parser.add_argument("--transport", choices=["http", "sse", "stdio"])
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--spec-source")
    parser.add_argument("--check", action="store_true",
                        help="load the spec, print index stats, and exit")
    parser.add_argument("--log-level", default=os.getenv("LOG_LEVEL", "INFO"))
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )

    config = Config.from_env()
    if args.transport:
        config.transport = args.transport
    if args.host:
        config.host = args.host
    if args.port:
        config.port = args.port
    if args.spec_source:
        config.spec_source = args.spec_source

    index = load_index(config)

    if args.check:
        print(json.dumps(index.stats(), indent=2))
        return 0

    problems = config.validate()
    if problems:
        for problem in problems:
            log.error("configuration error: %s", problem)
        return 2
    if not config.nsx_verify_ssl:
        log.warning("TLS verification is DISABLED (NSX_VERIFY_SSL=false). "
                    "Do not run this way in production.")
        if config.nsx_ca_bundle:
            log.warning("NSX_CA_BUNDLE=%s is IGNORED because NSX_VERIFY_SSL=false. "
                        "Remove one of the two so the config says one thing.",
                        config.nsx_ca_bundle)
    elif config.nsx_ca_bundle:
        log.info("TLS verification against %s", config.nsx_ca_bundle)
    if config.read_only:
        log.info("read-only mode: only GET/HEAD/OPTIONS operations are allowed")

    client = ApiClient(config)
    mcp = build_server(config, index, client)

    if config.transport == "stdio":
        mcp.run(transport="stdio")
        return 0

    import uvicorn

    transport = "sse" if config.transport == "sse" else "http"
    path = "/sse" if transport == "sse" else config.path
    # stateless_http keeps no per-pod session state, so the Deployment can run
    # more than one replica behind a plain ClusterIP Service without clients
    # losing their Mcp-Session-Id on the next request.
    mcp_app = mcp.http_app(path=path, transport=transport,
                           stateless_http=config.stateless_http)
    log.info("stateless_http=%s (MCP_STATELESS) - a client that insists on "
             "an Mcp-Session-Id needs this false", config.stateless_http)
    app = ShutdownHook(mcp_app, client.aclose)
    app = AcceptNormalizer(app, path=path)
    # Outside the normalizer, so it can still see what the client really sent.
    app = JsonResponseAdapter(app, path=path)
    # Inside the token check, so only authenticated bodies are ever logged.
    app = CallLogger(app, path=path)

    if config.api_token:
        app = StaticTokenMiddleware(app, token=config.api_token,
                                    header=config.api_token_header,
                                    scheme=config.api_token_scheme)
        log.info("static token auth enabled on header %r", config.api_token_header)
    else:
        log.warning("MCP_API_TOKEN is not set - the MCP endpoint is UNAUTHENTICATED")

    # Outermost, so probes work with or without a token configured.
    app = HealthMiddleware(app)

    # Whether the endpoint ends up at /mcp or /mcp/ is a detail of the MCP
    # framework's mounting, and getting it wrong is an opaque 404. Print what
    # was actually registered instead of making anyone guess.
    for route in _mounted_paths(mcp_app):
        log.info("route: %s", route)
    log.info("serving MCP over %s at http://%s:%d%s",
             transport, config.host, config.port, path)
    log.info("health: http://%s:%d/healthz", config.host, config.port)

    # uvicorn reports a bind clash only after the whole app has initialized, so
    # the real cause scrolls past under a screenful of healthy startup logs and
    # then systemd restarts the loop. Say it up front instead.
    holder = _port_in_use(config.host, config.port)
    if holder:
        log.error("port %d is already in use (%s). Stop that process, or set "
                  "MCP_PORT to a free port and open it in the firewall.",
                  config.port, holder)
        return 3
    uvicorn.run(app, host=config.host, port=config.port, log_level=args.log_level.lower())
    return 0


if __name__ == "__main__":
    sys.exit(main())
