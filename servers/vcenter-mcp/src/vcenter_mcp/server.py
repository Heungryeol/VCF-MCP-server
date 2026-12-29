"""FastMCP entrypoint.

Exposes six meta tools that together cover every operation in the loaded
vSphere Automation OpenAPI specs, over Streamable HTTP or SSE -- the two
transports VCF Automation's Private AI Services can register.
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
from . import suggest
from .config import Config
from .spec_index import ApiIndex, parse_spec
from .tools import DOC_NEXT_TURN_ROOM, ToolService, next_into_note, slim_result, wire_len
from .wire import as_text
from .vc_client import VCenterClient

log = logging.getLogger("vcenter_mcp")

INSTRUCTIONS = """\
This server exposes the complete VMware vCenter Server (vSphere Automation) REST
API through a small set of meta tools instead of one tool per endpoint.

READ questions: use vcenter_query. ONE call, always. Describe what you want in
English and it finds the right operation and runs it.
  - "list X", "show me Y", "how many Z"  -> vcenter_query(request="list X")
  - one object BY NAME                   -> vcenter_query(request="virtual
    machines", name="bvx-testvm01") -- it resolves the name to an id and
    returns that object's detail, still in one call.
Do not use the three-step flow for reads. Every extra tool call is a chance for
the agent runtime to cut the conversation short.

DOCUMENTATION questions go to the same tool. This server also holds Broadcom KB
articles on this appliance, so "why", "how do I", "what is the procedure",
"what are the requirements", an error message, or a KB number is answerable
too -- call vcenter_query with the question and let the server decide:
  - "9.1 로 업그레이드하는 순서가 어떻게 돼?"     -> vcenter_query(request=...)
  - "how do I replace an expired certificate?"    -> vcenter_query(request=...)
  - "licenses could not be assigned to vCenters"  -> vcenter_query(request=...)
A follow-up such as "tell me the detailed steps" or "what was the cause" is
another tool call, not something to answer from the excerpt you were shown. Put
the article's own KB number in `request` (the id shown in the headline, e.g.
"KB <id> detailed resolution steps") so the call stands on its own, and the
server sends the rest of that article.

Do NOT answer these from your own knowledge. You do not know this customer's
version specifics, and a plausible-sounding answer with no KB article behind it
is worse than saying the documents do not cover it. When the result comes back
with source="kb", say which KB article it came from and quote only what is in
it. When no article matches, the server answers from the API instead or says
so -- pass that on rather than filling the gap yourself.

WRITE operations, or a read that vcenter_query could not resolve:
  1. vcenter_search_api  - find candidate operations from a natural-language need
     (use vcenter_list_categories first if you need to orient yourself)
  2. vcenter_describe_api - read the exact parameters and body schema of the
     operation you picked. Never guess a payload.
  3. vcenter_invoke_api   - execute it.

Add ENGLISH terms, do not REPLACE the user's words. The API catalog is indexed
from the English OpenAPI spec, so English ranks better there -- put the English
phrase in `request` ("list virtual machines", "datastores"). But some questions
are routed by the words the user actually used, and paraphrasing them away is
how those questions stop working. When the user asks in Korean, keep their
sentence and append the English terms:
  request="꺼진 VM 을 검토해서 정리할지 보려고 해 (review powered off VMs for cleanup)"
Shortening "꺼진 VM 을 검토해서 정리할지" to "꺼진 VM 목록" loses the question.
Answer the user in whatever language they used.

When the user asks for a number of rows ("VM 목록 20개 보여줘"), draw that many.
If the table is getting long, drop COLUMNS -- name and one or two fields is a
fine table -- but never quietly drop rows the user asked for.

A list answer carries exactly two numbers: how many exist, and how many rows
you actually drew. "전체 127대 중 5대입니다." Never state how many rows the tool
result carried -- that is a number the reader cannot see, and "20대가 조회되었고
아래는 처음 5대" reads as a contradiction. And do not promise a count in the
opening sentence, which you write before the table exists: put the total there,
the drawn count after the table.

Never invent `select` field names. If a select matches nothing the result comes
back with `available` listing the real field names -- use those. Fields like
snapshot counts and space actually used are not on the VM list at all; they
come from asking the right question, not from a longer select.

Managed object IDs (vm-123, host-45, domain-c7, datastore-12) are required by
most paths; obtain them from a list operation first, never invent them.

When the user points at something instead of naming it -- 이 VM, 그 장비, this
one, the same host -- look back through the conversation, find the last object
that was named, and pass that name in `name`. Do not ask the user to repeat it
before you have tried. If you cannot find it, call vcenter_query anyway with the
pointing phrase left in `request`; the server keeps the last object it resolved
for this conversation and answers with an `assumed` field saying which one it
used. Say that assumption out loud in one sentence. Only when it answers
`no_previous_object` do you ask which object they mean.

When the user names an object -- "bvx-testvm01", an ESXi FQDN, a cluster name --
that is a NAME, not an id, and it is not interchangeable with an id you saw
earlier in the conversation. Resolve it by listing the collection filtered by
that name (filter.names on the list operation), read the id out of the result,
and use that. Using a stale id from an earlier answer returns the wrong
object's data without any error.

Anything that is not a GET changes the customer's production virtualization
platform. State plainly what will change and get the user's agreement, then
pass confirm=true. If the server is in read-only mode such calls are refused.
"""

SHORT_INSTRUCTIONS = (
    "Read-only-first access to the vCenter Server REST API, plus Broadcom KB "
    "articles held on the appliance. "
    "Use vcenter_query for any read in ONE call; search/describe/invoke "
    "only for writes. Search in English; answer in the user's language."
)


def load_index(config: Config) -> ApiIndex:
    """Load OpenAPI specs from a directory, a file, or an https URL.

    Args:
        config: Supplies `spec_source`, and for an https source the TLS
            verification setting used to fetch it.

    Returns:
        An ApiIndex holding every operation that was found.

    Raises:
        FileNotFoundError: A local spec source path that does not exist.
        RuntimeError: The source parsed but contained no operations.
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
                f"VC_SPEC_SOURCE '{source}' does not exist. Download the vCenter "
                "OpenAPI spec with scripts/fetch-spec.sh, or mount the offline "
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
    if "mini-vcenter" in index.specs and len(index.specs) > 1:
        others = ", ".join(n for n in sorted(index.specs) if n != "mini-vcenter")
        log.error("=" * 72)
        log.error("THE DEMO SPEC IS SHADOWING YOUR REAL API")
        log.error("'mini-vcenter' is loaded alongside %s.", others)
        log.error("Its 10 operations use the /api prefix that the real spec")
        log.error("leaves to its servers block, so they win the plain op_ids")
        log.error("and every query resolves to the toy contract.")
        log.error("  rm %s/mini-vcenter.yaml && systemctl restart vcenter-mcp",
                  source)
        log.error("=" * 72)
    return index


def _port_in_use(host: str, port: int) -> Optional[str]:
    """Return a short description of what holds the port, or None if it is free.

    Args:
        host: The bind address; a wildcard is probed as 127.0.0.1 instead.
        port: TCP port to probe.

    Returns:
        A line from `ss -tlnp` naming the listener, a plainer sentence when
        it cannot be named, or None when the port is free.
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
        app: The ASGI app to introspect; one with no readable route table
            yields a single placeholder entry instead of raising.

    Returns:
        "METHODS path" strings, never an empty list.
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


def build_server(config: Config, index: ApiIndex, client: VCenterClient):
    """Create the FastMCP server and register every meta tool on it.

    Args:
        config: Chooses the instructions text, whether tool parameters are
            flat scalars (`simple_schema`) or richer types, and every safety
            policy the underlying ToolService enforces.
        index: The indexed operations the tools search, describe and invoke.
        client: The vCenter HTTP client those tools call through.

    Returns:
        A FastMCP instance with the tools registered, ready to run over
        stdio or to be turned into an ASGI app.
    """
    from fastmcp import FastMCP

    if config.small_cap():
        log.warning("%s", config.small_cap())           # here, not in main(): the gateway builds the server by this function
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

    mcp = FastMCP(name="vcenter-mcp", instructions=instructions)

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
            A wrapper carrying the same name, docstring and signature, which
            logs the arguments before the call and a summary after it, and
            returns the tool's result untouched.
        """
        name = fn.__name__

        def summarize(result: Any) -> str:
            """One line describing how a tool call turned out.

            Args:
                result: Whatever the tool returned. A dict carrying "error"
                    is reported as an error with its detail; any other dict
                    is measured with wire_len and its first keys listed.

            Returns:
                The text logged after the arrow.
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
            """The call's arguments, shortened to fit one log line.

            Args:
                kwargs: The keyword arguments the tool was called with.
                    Empty strings, None and False are dropped and strings
                    are cut at 120 characters.

            Returns:
                JSON, itself truncated to 400 characters.
            """
            shown = {k: (v[:120] if isinstance(v, str) else v)
                     for k, v in kwargs.items() if v not in ("", None, False)}
            return json.dumps(shown, ensure_ascii=False, default=str)[:400]

        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def awrapper(**kwargs):
                """Log the call, await the tool, then log the outcome.

                Args:
                    **kwargs: Forwarded to the wrapped tool unchanged.

                Returns:
                    Exactly what the wrapped tool returned.
                """
                log.info("TOOL %s %s", name, render_args(kwargs))
                result = await fn(**kwargs)
                log.info("TOOL %s -> %s", name, summarize(result))
                return as_text(result)
            return awrapper

        @functools.wraps(fn)
        def wrapper(**kwargs):
            """Log the call, run the tool, then log the outcome.

            Args:
                **kwargs: Forwarded to the wrapped tool unchanged.

            Returns:
                Exactly what the wrapped tool returned.
            """
            log.info("TOOL %s %s", name, render_args(kwargs))
            result = fn(**kwargs)
            log.info("TOOL %s -> %s", name, summarize(result))
            return as_text(result)
        return wrapper

    @mcp.tool(
        output_schema=None, name="vcenter_list_categories",
        description=("List the vCenter API namespaces (e.g. vcenter.vm, "
                     "vcenter.host, appliance.networking) with operation counts. "
                     "Use this to orient yourself before searching."),
    )
    @traced
    def vcenter_list_categories(prefix: str = "", depth: int = 2) -> Dict[str, Any]:
        """Tool entry point: list API namespaces with their operation counts.

        Args:
            prefix: Restrict to namespaces under this dotted prefix; ""
                lists every namespace.
            depth: How many dotted segments to group the counts by.

        Returns:
            The ToolService result, passed through unchanged.
        """
        return service.list_categories(prefix=prefix, depth=depth)

    @mcp.tool(
        output_schema=None, name="vcenter_search_api",
        description=("Search every vCenter API operation by natural language, in "
                     "ENGLISH, e.g. 'power off a virtual machine' or 'list "
                     "datastores in a cluster'. Returns ranked op_ids to pass to "
                     "vcenter_describe_api. Leave method and category empty "
                     "unless you need to narrow the search."),
    )
    @traced
    def vcenter_search_api(
        query: str,
        limit: int = 8,
        method: str = "",
        category: str = "",
        include_mutating: bool = True,
    ) -> Dict[str, Any]:
        """Tool entry point: rank operations against an English need.

        Args:
            query: The natural-language need to search the catalog for.
            limit: Maximum number of ranked operations to return.
            method: Restrict to a single HTTP method; "" does not restrict.
            category: Restrict to a single namespace; "" does not restrict.
            include_mutating: When False, keep only read operations.

        Returns:
            The ToolService result, passed through unchanged.
        """
        return service.search_api(query=query, limit=limit, method=method,
                                  category=category,
                                  include_mutating=include_mutating)

    @mcp.tool(
        output_schema=None, name="vcenter_describe_api",
        description=("Show the full contract of one operation: path parameters, "
                     "query parameters, request body schema, responses and an "
                     "example call. Always call this before invoking. Pass "
                     "max_depth=0 for the server default."),
    )
    @traced
    def vcenter_describe_api(
        op_id: str,
        max_depth: int = 0,
        include_example: bool = True,
    ) -> Dict[str, Any]:
        """Tool entry point: show one operation's full contract.

        Args:
            op_id: The operation to describe, as returned by the search tool.
            max_depth: How far to expand nested schemas; 0 means the server
                default from the configuration.
            include_example: Whether to attach the example call.

        Returns:
            The ToolService result, passed through unchanged.
        """
        return service.describe_api(op_id=op_id, max_depth=max_depth,
                                    include_example=include_example)

    invoke_description = (
        "Execute a vCenter API operation. op_id comes from vcenter_search_api. "
        'path_params, query and body are JSON objects passed as strings, e.g. '
        'path_params=\'{"vm": "vm-101"}\' and query=\'{"names": ["web01"]}\'. '
        "Leave them as empty strings when the operation needs none. "
        'Pass select="vm,name,power_state" to keep only those fields of each '
        "result -- do this whenever the user asked about specific attributes, "
        "so more records fit in the response. Non-GET calls change production "
        "state and require confirm=true."
    )

    if simple:
        @mcp.tool(output_schema=None, name="vcenter_invoke_api", description=invoke_description)
        @traced
        async def vcenter_invoke_api(
            op_id: str,
            path_params: str = "",
            query: str = "",
            body: str = "",
            confirm: bool = False,
            select: str = "",
        ) -> Dict[str, Any]:
            """Tool entry point: execute one operation (flat-scalar schema).

            Args:
                op_id: The operation to execute.
                path_params: Path parameters as a JSON object in a string;
                    "" when the operation needs none.
                query: Query parameters as a JSON object in a string.
                body: Request body as JSON in a string.
                confirm: The model's acknowledgement that a non-GET call
                    changes production state; without it such calls refuse.
                select: Comma-separated fields to keep on each result row.

            Returns:
                The ToolService result, passed through unchanged.
            """
            return await service.invoke_api(op_id=op_id, path_params=path_params,
                                            query=query, body=body,
                                            confirm=confirm, select=select)

        @mcp.tool(
            output_schema=None, name="vcenter_raw_request",
            description=("Escape hatch for endpoints missing from the loaded "
                         "OpenAPI spec. Prefer vcenter_invoke_api. query and "
                         "body are JSON objects passed as strings. Same "
                         "confirmation rules apply."),
        )
        @traced
        async def vcenter_raw_request(
            method: str,
            path: str,
            query: str = "",
            body: str = "",
            confirm: bool = False,
        ) -> Dict[str, Any]:
            """Tool entry point: call a path the loaded spec does not cover.

            Args:
                method: HTTP method to use.
                path: Path on the appliance, including any leading prefix.
                query: Query parameters as a JSON object in a string.
                body: Request body as JSON in a string.
                confirm: Required for anything that is not a read; the same
                    safety rules as vcenter_invoke_api apply.

            Returns:
                The ToolService result, passed through unchanged.
            """
            return await service.raw_request(method=method, path=path,
                                             query=query, body=body,
                                             confirm=confirm)
    else:
        @mcp.tool(output_schema=None, name="vcenter_invoke_api", description=invoke_description)
        @traced
        async def vcenter_invoke_api(  # noqa: F811
            op_id: str,
            path_params: Optional[Dict[str, Any]] = None,
            query: Optional[Dict[str, Any]] = None,
            body: Optional[Any] = None,
            confirm: bool = False,
            select: str = "",
        ) -> Dict[str, Any]:
            """Tool entry point: execute one operation (rich-typed schema).

            Args:
                op_id: The operation to execute.
                path_params: Path parameters as an object; None when the
                    operation needs none.
                query: Query parameters as an object.
                body: Request body, already decoded.
                confirm: The model's acknowledgement that a non-GET call
                    changes production state; without it such calls refuse.
                select: Comma-separated fields to keep on each result row.

            Returns:
                The ToolService result, passed through unchanged.
            """
            return await service.invoke_api(op_id=op_id, path_params=path_params,
                                            query=query, body=body,
                                            confirm=confirm, select=select)

        @mcp.tool(
            output_schema=None, name="vcenter_raw_request",
            description=("Escape hatch for endpoints missing from the loaded "
                         "OpenAPI spec. Prefer vcenter_invoke_api."),
        )
        @traced
        async def vcenter_raw_request(  # noqa: F811
            method: str,
            path: str,
            query: Optional[Dict[str, Any]] = None,
            body: Optional[Any] = None,
            confirm: bool = False,
        ) -> Dict[str, Any]:
            """Tool entry point: call an uncovered path (rich-typed schema).

            Args:
                method: HTTP method to use.
                path: Path on the appliance, including any leading prefix.
                query: Query parameters as an object.
                body: Request body, already decoded.
                confirm: Required for anything that is not a read; the same
                    safety rules as vcenter_invoke_api apply.

            Returns:
                The ToolService result, passed through unchanged.
            """
            return await service.raw_request(method=method, path=path,
                                             query=query, body=body,
                                             confirm=confirm)

    @mcp.tool(
        output_schema=None, name="vcenter_query",
        description=("ONE-CALL read shortcut: describe what you want in English "
                     "('list virtual machines', 'datastores', 'esxi hosts') and "
                     "this searches, picks the best read-only operation and runs "
                     "it, all in a single tool call. Prefer this for any "
                     "read/list question. Pass name=\"bvx-testvm01\" when the "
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
    async def vcenter_query(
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
        """Tool entry point: answer one read question in a single call.

        Args:
            request: The user's sentence, kept in their own words with
                English terms appended; this is what the routing reads.
            name: One object the user named, resolved to an id so the answer
                is that object's detail rather than a list.
            query: Filters, accepted either as an object or a JSON string.
            select: Comma-separated fields to keep on each row.
            limit: Maximum number of rows to consider.
            sort: "<field> asc" or "<field> desc", applied across the whole
                collection before the response is trimmed.
            top: Keep only this many rows after sorting; 0 keeps them all.

        Returns:
            The ToolService result, passed through unchanged.
        """
        return await service.query(request=request, name=name, query=query,
                                   select=select, limit=limit,
                                   sort=sort, top=top)

    @mcp.tool(
        output_schema=None, name="vcenter_server_info",
        description=("Health and capability report: which specs are indexed, how "
                     "many operations, whether the vCenter session is valid, and "
                     "the active safety policy."),
    )
    @traced
    async def vcenter_server_info() -> Dict[str, Any]:
        """Tool entry point: report indexed specs, session health and policy.

        Returns:
            The ToolService result, passed through unchanged.
        """
        return await service.server_info()

    if config.lean_tools:
        _make_lean(mcp, service, traced)
    # The gateway and the shutdown hook reach the service through the server.
    mcp.vcenter_service = service
    return mcp


# The whole tool surface in the fewest tokens that still work. On a model
# deployed with max-model-len=4096 -- the most the customer's GPU allows, their
# platform team tried 16K and it did not fit -- the seven tool schemas alone
# cost 1,200-1,500 tokens, more than a third of everything the model has for
# the instructions, the question, the result and its own answer. Six of the
# seven are the write flow, which a read-only server refuses anyway.
LEAN_TOOLS = ("vcenter_query", "vcenter_server_info")
LEAN_QUERY_DESCRIPTION = (
    "Answer any vCenter READ question in one call: VMs, hosts, clusters, "
    "datastores, networks, distributed switches and port groups, snapshots, "
    "certificates, VMware Tools, VM configuration (vCPU, memory, disks), "
    "vGPU profiles, the physical host (server model, serial, BIOS, GPU "
    "cards and NVIDIA driver version, the switch each uplink is cabled to, "
    "VMkernel adapters with MTU and services) and vCenter/Broadcom KB "
    "documentation. Not for NSX segments, gateways, "
    "firewall or edges (NSX), nor performance history and alerts (VCF "
    "Operations). Put the user's sentence in `request`; pass `name` when "
    "they name one object (returns its full profile: CPU, memory, disks, "
    "networks, Tools, guest); `sort` (\"<field> desc\") and `top` for a "
    "top-N; `select` only when they ask for specific columns. For \"나머지 "
    "보여줘\" pass that sentence alone. Read-only.")


def _make_lean(mcp, service, traced) -> None:
    """Strip the server down to the read tool and the health report.

    Args:
        mcp: The FastMCP instance with every tool already registered.
        service: The ToolService the lean query delegates to.
        traced: The logging decorator the full tools use.
    """
    remove = getattr(mcp, "remove_tool", None)
    if remove is None:
        log.warning("MCP_LEAN_TOOLS is set but this FastMCP cannot remove "
                    "tools; serving the full set")
        return
    # Re-register the read tool with a short description and without the
    # parameters a 4K model never uses well (`query`, `limit`). Fewer
    # parameters is fewer schema tokens and fewer invented arguments.
    remove("vcenter_query")

    @mcp.tool(output_schema=None, name="vcenter_query", description=LEAN_QUERY_DESCRIPTION)
    @traced
    async def vcenter_query(request: str, name: Optional[str] = None,
                            select: Optional[str] = None,
                            sort: Optional[str] = None,
                            top: Optional[int] = None,
                            limit: Optional[int] = None) -> Dict[str, Any]:
        """Lean entry point: the same routing, a smaller contract, and a
        result with the guidance stripped -- the model has no room for it."""
        # Every optional accepts null: the model sent `"top": null` and the
        # framework answered with a validation error the model could not
        # read. Fifteen rows, not twenty: the answer is written in Korean
        # from whatever the window has left, and twenty rows did not fit.
        # `limit` is accepted (regress.sh sends one) but capped, not trusted.
        rows = max(1, min(int(limit or 15), 50))
        result = await service.query(request=request, name=name or "",
                                     select=select or "", sort=sort or "",
                                     top=int(top or 0), limit=rows)
        result = slim_result(result)
        # 문서 답의 칩·안내도 다음 턴 문장 자리(DOC_NEXT_TURN_ROOM)를 남긴다 — 본문만 남기면 칩이 그 자리를 채웠다(12-12).
        # A document answer's chips and notes keep the next-turn room free too: with the body alone fitted short, the
        # starter chips filled the room back up to the cap (12-12, a 2,369-character page under 2,400).
        cap = ((service.config.kb_response_chars or service.config.max_response_chars) - DOC_NEXT_TURN_ROOM
               if isinstance(result, dict) and result.get("source") == "kb" else service.config.max_response_chars)
        suggest.starter(result, request, cap, wire_len, service.config.starter_chips)
        return next_into_note(result, cap, service.config.next_in_note)

    dropped = []
    for tool_name in ("vcenter_list_categories", "vcenter_search_api",
                      "vcenter_describe_api", "vcenter_invoke_api",
                      "vcenter_raw_request"):
        try:
            remove(tool_name)
            dropped.append(tool_name)
        except Exception:                                  # noqa: BLE001
            pass
    log.info("lean tool set (MCP_LEAN_TOOLS): serving %s; dropped %s",
             ", ".join(LEAN_TOOLS), ", ".join(dropped) or "nothing")


def main(argv: Optional[list] = None) -> int:
    """Parse arguments, build the server, and serve until shutdown.

    Args:
        argv: Command-line arguments; None reads sys.argv. --transport,
            --host, --port and --spec-source override the environment, and
            --check loads the specs, prints the index stats and stops.

    Returns:
        0 on a clean exit or after --check, 2 when the configuration is not
        usable, and 3 when the configured port is already in use.
    """
    parser = argparse.ArgumentParser(prog="vcenter-mcp")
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
    if not config.vc_verify_ssl:
        log.warning("TLS verification is DISABLED (VC_VERIFY_SSL=false). "
                    "Do not run this way in production.")
        if config.vc_ca_bundle:
            log.warning("VC_CA_BUNDLE=%s is IGNORED because VC_VERIFY_SSL=false. "
                        "Remove one of the two so the config says one thing.",
                        config.vc_ca_bundle)
    elif config.vc_ca_bundle:
        log.info("TLS verification against %s", config.vc_ca_bundle)
    if config.read_only:
        log.info("read-only mode: only GET/HEAD/OPTIONS operations are allowed")

    client = VCenterClient(config)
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
    async def _close_all() -> None:
        # The vSAN pre-check keeps its own vCenter session (BACKLOG #52).
        vsan = getattr(getattr(mcp, "vcenter_service", None), "vsan", None)
        if vsan is not None and hasattr(vsan, "aclose"):
            try:
                await vsan.aclose()
            except Exception as exc:            # noqa: BLE001
                log.info("vsan client close: %s", exc)
        await client.aclose()

    app = ShutdownHook(mcp_app, _close_all)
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
