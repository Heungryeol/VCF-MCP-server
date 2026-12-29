"""FastMCP entrypoint.

Exposes six meta tools that together cover every operation in the loaded
vSphere Automation OpenAPI specs, over Streamable HTTP or SSE -- the two
transports VCF Automation's Private AI Services can register.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import logging
import os
import sys
from typing import Any, Dict, Optional

import functools

from .asgi import AcceptNormalizer, JsonResponseAdapter, ShutdownHook
from .auth import HealthMiddleware, StaticTokenMiddleware
from .config import Config
from .spec_index import ApiIndex, parse_spec
from . import alert_checks, asked_answers, asked_shapes, door, listask, namepick, overall, paging, scope, slowchart, suggest, uptime, vm_space, weekspan
from .tools import CARRY_SEEN as carry_seen, METRIC_FIELD as metric_field, METRIC_REQUEST as metric_request, ToolService, wire_len
from .api_client import ApiClient

log = logging.getLogger("product_mcp")

# 이 문장들은 Agent 가 도구를 어떻게 쓸지 정하는 유일한 근거다. 제품 이름과
# 예시만 바꾸고 구조는 그대로 두는 것을 권한다. 특히 "읽기는 한 번의 호출로",
# "영어 용어는 더하되 사용자의 말을 지우지 말 것", "id 를 지어내지 말 것" 세
# 가지는 실환경에서 반복해서 값을 했다.
INSTRUCTIONS = """\
This server exposes the complete VCF Operations REST API through a small set of meta
tools instead of one tool per endpoint.

READ questions: use ops_query. ONE call, always. Describe what you want in
English and it finds the right operation and runs it.
  - "list X", "show me Y", "how many Z"  -> ops_query(request="list X")
  - one object BY NAME                   -> ops_query(request="<things>",
    name="<the-name>") -- it resolves the name to an id and returns that
    object's detail, still in one call.
Do not use the three-step flow for reads. Every extra tool call is a chance for
the agent runtime to cut the conversation short.

WRITE operations, or a read that ops_query could not resolve:
  1. ops_search_api   - find candidate operations from a natural-language need
  2. ops_describe_api - read the exact parameters and body schema. Never
     guess a payload.
  3. ops_invoke_api   - execute it.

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

Anything that is not a GET changes the customer's production system. State
plainly what will change, get the user's agreement, then pass confirm=true. If
the server is in read-only mode such calls are refused.
"""

SHORT_INSTRUCTIONS = (
    "Read-only-first access to the VCF Operations REST API. "
    "Use ops_query for any read in ONE call; search/describe/invoke "
    "only for writes. Search in English; answer in the user's language."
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
                f"API_SPEC_SOURCE '{source}' does not exist. Download the product "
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
    if "mini-product" in index.specs and len(index.specs) > 1:
        others = ", ".join(n for n in sorted(index.specs) if n != "mini-product")
        log.error("=" * 72)
        log.error("THE DEMO SPEC IS SHADOWING YOUR REAL API")
        log.error("'mini-product' is loaded alongside %s.", others)
        log.error("Its 10 operations use the /api prefix that the real spec")
        log.error("leaves to its servers block, so they win the plain op_ids")
        log.error("and every query resolves to the toy contract.")
        log.error("  rm %s/mini-product.yaml && systemctl restart product-mcp",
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

    mcp = FastMCP(name="vcf-ops-mcp", instructions=instructions)

    # Every parameter below is a flat scalar. Optional[str] renders as
    # {"anyOf":[{"type":"string"},{"type":"null"}]} and a dict parameter as a
    # nested object schema -- neither of which some tool-calling stacks can
    # express, and they respond by never calling the tool at all rather than
    # by reporting an error. "" and 0 stand in for "not set". Set
    # MCP_SIMPLE_SCHEMA=false to expose the richer signatures instead.
    simple = config.simple_schema
    log.info("tool schema mode: %s", "simple scalars" if simple else "rich types")

    guard = door.guarded(cap=config.max_response_chars)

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

        if asyncio.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def awrapper(**kwargs):
                """Log the call, await the tool, then log the outcome."""
                log.info("TOOL %s %s", name, render_args(kwargs))
                result = await fn(**kwargs)
                log.info("TOOL %s -> %s", name, summarize(result))
                return result
            return awrapper

        @functools.wraps(fn)
        def wrapper(**kwargs):
            """Log the call, run the tool, then log the outcome."""
            log.info("TOOL %s %s", name, render_args(kwargs))
            result = fn(**kwargs)
            log.info("TOOL %s -> %s", name, summarize(result))
            return result
        return wrapper

    @mcp.tool(
        name="ops_list_categories",
        description=("List the VCF Operations API namespaces (e.g. "
                     "with operation counts. "
                     "Use this to orient yourself before searching."),
    )
    @traced
    def ops_list_categories(prefix: str = "", depth: int = 2) -> Dict[str, Any]:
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
        name="ops_search_api",
        description=("Search every VCF Operations API operation by natural language, in "
                     "ENGLISH, e.g. 'power off a virtual machine' or 'list "
                     "datastores in a cluster'. Returns ranked op_ids to pass to "
                     "ops_describe_api. Leave method and category empty "
                     "unless you need to narrow the search."),
    )
    @traced
    def ops_search_api(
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
            the op_id to pass on to ops_describe_api.
        """
        return service.search_api(query=query, limit=limit, method=method,
                                  category=category,
                                  include_mutating=include_mutating)

    @mcp.tool(
        name="ops_describe_api",
        description=("Show the full contract of one operation: path parameters, "
                     "query parameters, request body schema, responses and an "
                     "example call. Always call this before invoking. Pass "
                     "max_depth=0 for the server default."),
    )
    @traced
    def ops_describe_api(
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
        "Execute a VCF Operations API operation. op_id comes from ops_search_api. "
        'path_params, query and body are JSON objects passed as strings, e.g. '
        'path_params=\'{"vm": "vm-101"}\' and query=\'{"names": ["web01"]}\'. '
        "Leave them as empty strings when the operation needs none. "
        'Pass select="vm,name,power_state" to keep only those fields of each '
        "result -- do this whenever the user asked about specific attributes, "
        "so more records fit in the response. Non-GET calls change production "
        "state and require confirm=true."
    )

    if simple:
        @mcp.tool(name="ops_invoke_api", description=invoke_description)
        @traced
        async def ops_invoke_api(
            op_id: str,
            path_params: str = "",
            query: str = "",
            body: str = "",
            confirm: bool = False,
            select: str = "",
        ) -> Dict[str, Any]:
            """MCP tool (flat-scalar variant): execute one operation.

            Args:
                op_id: The operation to invoke, from ops_search_api.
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
            name="ops_raw_request",
            description=("Escape hatch for endpoints missing from the loaded "
                         "OpenAPI spec. Prefer ops_invoke_api. query and "
                         "body are JSON objects passed as strings. Same "
                         "confirmation rules apply."),
        )
        @traced
        async def ops_raw_request(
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
                confirmation rules as ops_invoke_api.
            """
            return await service.raw_request(method=method, path=path,
                                             query=query, body=body,
                                             confirm=confirm)
    else:
        @mcp.tool(name="ops_invoke_api", description=invoke_description)
        @traced
        async def ops_invoke_api(  # noqa: F811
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
                op_id: The operation to invoke, from ops_search_api.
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
            name="ops_raw_request",
            description=("Escape hatch for endpoints missing from the loaded "
                         "OpenAPI spec. Prefer ops_invoke_api."),
        )
        @traced
        async def ops_raw_request(  # noqa: F811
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
                confirmation rules as ops_invoke_api.
            """
            return await service.raw_request(method=method, path=path,
                                             query=query, body=body,
                                             confirm=confirm)

    @mcp.tool(
        name="ops_query",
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
    @guard                # door.py: blank runs made one blank, an over-long input answered unread, an error answer kept under the cap (#640, #658)
    async def ops_query(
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
        name="ops_server_info",
        description=("Health and capability report: which specs are indexed, how "
                     "many operations, whether the API session is valid, and "
                     "the active safety policy."),
    )
    @traced
    async def ops_server_info() -> Dict[str, Any]:
        """MCP tool: report health, indexed specs, limits and safety policy.

        Returns:
            The service's info dict: the loaded source fingerprint, spec
            index statistics, the response limits, the active policy, and
            the result of a health probe against the target API.
        """
        return await service.server_info()

    @mcp.tool(
        name="ops_get_metric",
        description=(LEAN_METRIC_DESCRIPTION if config.lean_tools else
                     "Fetch a performance METRIC time series for ONE named "
                     "object and return a summary (average, min, max, first, "
                     "last). USE THIS for any question about CPU, memory, "
                     "disk, or latency of a specific VM, host, datastore, or "
                     "cluster over time -- e.g. 'esx08 CPU usage trend', "
                     "'web-01 memory over the past week', 'CPU ready of "
                     "host X'. This is the ONLY correct tool for metrics; do "
                     "NOT use ops_search_api/ops_invoke_api to look up a "
                     "'status' endpoint -- status is not a metric. "
                     "Pass `name` = the object's name as the user wrote it "
                     "(e.g. 'esx08'; a host's short name finds its FQDN; "
                     "when the name fits several objects, or is the start "
                     "of several, the answer lists them for the person to "
                     "choose -- ask the person, never pick one yourself) and "
                     "`metric` = what to measure in plain words ('CPU "
                     "usage', 'CPU ready', 'memory usage', 'disk latency'). "
                     "Put any time range in `request` ('past 24 hours', "
                     "'지난 일주일'); the server parses it and defaults to the "
                     "last 24 hours."),
    )
    @traced
    @guard                # door.py: blank runs made one blank, an over-long input answered unread, an error answer kept under the cap (#640, #658)
    @service.says_the_cut
    async def ops_get_metric(
        # 비어도 받는다 -- 모델이 request 만 보내면 pydantic 영문 오류("1 validation error … Missing required
        # argument")가 그대로 답이 되었고 모델은 그것을 옮기거나 다시 불렀다(#352, 158).
        # Optional: with only `request` the pydantic error text became the answer and the model relayed it
        # or called again (#352, 158).
        name: str = "",
        metric: str = "",
        request: str = "",
    ) -> Dict[str, Any]:
        """MCP tool: fetch and summarise a metric time series for one object.

        Resolves `name` to a resource, maps `metric` (or a metric phrase in
        `request`) to a statKey, fetches the time series for the parsed time
        range, and returns a one-row summary (avg/min/max/first/last). This
        is the metric path exposed as its own tool so a small model reaches
        for it directly instead of hunting status endpoints.

        Args:
            name: The object's name (VM, host, datastore, cluster). A host's
                short name finds its FQDN. A name several objects carry, or
                the start of 2-5 names, is asked back with the candidates
                (#638); the start of exactly one name answers for that object
                and says so on line one; a name that neither fits nor starts
                any object is not_found with the closest name.
            metric: What to measure in plain words -- "CPU usage", "CPU
                ready", "memory usage", "disk latency". If empty, the
                server reads the metric from `request`.
            request: Free text carrying the time range ("past 24 hours",
                "지난 일주일"); defaults to the last 24 hours.

        Returns:
            The summarised metric response, or an error dict such as
            {"error": "not_found"} when the named object is not found.
        """
        # metric 칸에 지표 이름이 낱말 하나뿐이면("memory"·"RAM"·"메모리") 그 지표의 사용률로 읽는다 -- 낱말 표에 영어 맨 "memory" 가
        # 없어 종류 기본값 CPU 로 답했다(12-12 159 run 48902729234 12번: metric="memory" → "esx09-holodeck-911b CPU 사용률").
        # 표에 맨 "memory" 를 넣으면 "memory contention"·"memory balloon" 같은 다른 지표가 말없이 사용률이 되어 칸 전체가 그 낱말이고
        # 문장이 지표를 말하지 않을 때만(문장의 "CPU ready" 를 칸의 memory 가 이겼다, #1043 QA r5 P2-C).
        # A metric field that is one bare word for memory reads as memory usage: the bare English "memory" was answered as
        # CPU (159, 12-12). Only the whole field -- in the word table it would turn "memory contention" into usage silently.
        if name and (not metric or uptime.asked(metric)):
            out = await service.uptime_trend(request, name)          # "업타임 추이" + name=esx08: the value now, and the words that say so (#1179)
            if out is not None:
                return out
            if not metric and uptime.trend_alone(request, name) is not None:          # a metric field that says uptime is no question about CPU
                # 하나로 좁혀지지 않은 이름(호스트와 VM 이 같은 이름)은 ops_query 처럼 전의 길로: 아래로 내려가면 카탈로그가 말없이 VM 을 골랐다(#1249 QA).
                # A name not narrowed to one object (a host and a VM of the same name) takes the way before, as in ops_query: further down the catalog picked the VM unsaid.
                token = uptime.AS_MAIN.set(True)
                try:
                    return await service.query(request=request, name=name)
                finally:
                    uptime.AS_MAIN.reset(token)
        request = service._time_said(service._without_own_name(request, name))
        request = await service._rank_canonical(request, name)       # a bare-CPU ranking sent here, with or without `name`
        # 아는 statKey("mem|usage_average")는 두 길 모두 낱말로 바꿔 읽는다 -- 이름 있는 길은 키를 그대로 문장에 합쳐 표에 맞지 않았고,
        # main 은 조용히 CPU 사용률, #1056 은 no_metric 이었다(A 리뷰 #1056 5번). 모르는 키는 그대로 두어 아래에서 멈춘다.
        # A known statKey reads as its word on both paths: the named path merged the key into the sentence, where no table
        # word matched -- main answered CPU usage silently, #1056 stopped (A's review of #1056, item 5). Unknown keys stay.
        # 이름 있는 길은 아는 키를 **그 키 그대로** 읽는다 -- 낱말로 바꿨다가 `_detect_stat_key` 로 되읽는 왕복에서 28개 중 12개가 다른 키가
        # 됐다(#1068 Codex P2: mem|consumed_average(KB) → "메모리 사용량(호스트 점유)" → mem|usage_average(%), capacity|usedSpacePct → None,
        # vgpu → gpu). 낱말은 문장에 합쳐 전용 경로·이어 묻기를 보는 데만 쓴다.
        # The named path reads a known key as that key: the word round trip (key → word → `_detect_stat_key`) changed 12 of the 28
        # keys (Codex P2: consumed KB became usage %, usedSpacePct became None, vgpu became gpu). The word only joins the sentence
        # for the shared routes and the carried metric.
        metric = service.bare_memory_metric(request, metric)
        known_key = ""
        if name and service._other_metric_said((request or "").lower()):
            metric = ""                         # "esx08 스왑 추이": the sentence has its metric, whatever the field says ("VM swap", mem|usage_average)
        elif metric.strip() in suggest._METRIC_WORD:
            if service.field_key(request, metric.strip()):
                known_key = metric.strip()
                metric = suggest._METRIC_WORD[known_key]
        elif service._COUNTER_WORD.fullmatch(metric.strip().lower()) and service._METRIC_SUBJECT.search(request or ""):
            metric = ""                         # "esx08 CPU 추이" + mem_usage: the sentence has its metric, as on main
        elif name and (request or "").strip() and service._other_metric_matches(metric.lower()):
            # 종류는 문장에서 읽는다: "추이" + "VM swap" + name=esx08 은 esx08 이다. / The kind is the sentence's, not the field's.
            metric = re.sub(r"(?<![a-z])(?:vms?|hosts?|clusters?)(?![a-z])|가상\s*머신|호스트|클러스터", " ", metric, flags=re.I).strip()
        if not (name or "").strip() and service.follows_the_field(request, metric) and not service._other_metric_said((request or "").lower()):
            # "esx08 메모리, 스왑 추이" + swap: 이름을 준 것과 같은 길. 종류면 그 종류의 표. / The same path as with the name given; a kind gets its table.
            kind = service._catalog_kind(request)
            named = list(dict.fromkeys(sum(scope.candidates(service._OTHER_METRIC.sub(" ", request)), [])))
            if kind is None and len(named) == 1:
                name = named[0]
            elif kind is not None and service._METRIC_SUBJECT.search(request):
                out = await service._other_metric_answer(f"{request} {metric}", "", kind, None, field=True)
                if not out.get("error"):
                    return out
        # name 이 없으면 ops_query 와 같은 길 -- 문장 속 대상·지표·기간은 거기서 읽는다(#352, #348).
        # No name: the ops_query path, which reads the object, metric and period from the sentence (#352, #348).
        if not (name or "").strip():
            # metric 은 statKey 문자열("mem|usage_average")일 수 있어 문장에 합치면 이름 후보가 된다(QA 11-07 F4) -- 지표는 따로 풀어
            # 한국어 낱말로 바꿔 붙이고, 기간이 없으면 이 도구의 약속(기본 24시간)대로 붙인다.
            # `metric` may be a statKey string and would read as a name in the sentence (QA 11-07 F4): resolve it apart and add
            # the default period this tool promises.
            whole = service.asks_new_metric(request, metric)
            if whole is not None and not service._other_metric_said(whole.lower()):
                request, metric, whole = whole, "", None           # said aside ("… 90% 넘은 적 있어? 스왑도"): the sentence's own metric, below
            if whole is not None:
                out = await service.query(request=whole)
                named = list(dict.fromkeys(sum(scope.candidates(service._OTHER_METRIC.sub(" ", whole)), [])))
                if out.get("error") in ("no_match", "request_failed") and "부분을" not in str(out.get("suggested_reply")) and len(named) == 1 \
                        and service._other_metric_said(whole.lower()) and service._catalog_kind(whole) is None:
                    # "esx08 swap since monday": 길이 없으면 그 이름의 카탈로그 값(main 의 답). / With no route, that name's catalog value, as on main.
                    found = await service._catalog_for_name(whole, named[0], None)
                    out = found if found is not None and not found.get("error") else out
                return out
            raw = (metric or "").strip()
            if "|" in raw:
                # 사전 밖의 statKey 를 버리면 문장의 "CPU 사용률" 로 답한다 -- disk|… 를 묻고 CPU 값을 받았다(QA 11-07 F-3).
                # 아는 키는 위에서 낱말이 됐으니 여기 남은 것은 모르는 키다 -- 지표를 말로 적어 달라고 한다(name 을 줘도 읽지 못한다,
                # A 리뷰 #1056 5번). / Dropping an unknown statKey answered CPU for disk|… (QA 11-07 F-3). Known keys became words
                # above; what reaches here is unknown and asks for the metric in words (name does not help either, A's review).
                metric_word = suggest._METRIC_WORD.get(raw, "")
                if not metric_word:
                    return {"error": "not_available_yet",
                            "detail": f"statKey '{raw}' 은 지표 표에 없어 읽지 못합니다 -- "
                                      "지표를 말로 적어 주세요(예: '디스크 사용률').",
                            "used": {"metric": raw}}
            else:
                metric_word = raw
            sentence = f"{request} {metric_word}".strip()
            # 기본 24시간은 "한 대상의 지표" 문장에만 붙인다. 아무 문장에나 붙였더니 "나머지 보여줘" 가 이어보기 판정(끝 앵커)을
            # 못 넘어 no route 가 되고, "esx08 알림 있어?" 는 "지난 24시간" 이 기간 조건이 되어 진행 중 필터가 꺼진 채 해소
            # 알림까지 51건이 나갔다(#386, 158 11-09). 붙여 본 문장이 한 대상 시계열로 읽힐 때만 쓰고, 아니면 원문 그대로.
            # The default 24h only for a one-object metric sentence: appended blindly, "나머지 보여줘" missed the paging
            # anchor (no route) and "esx08 알림 있어?" got a time range that switched activeOnly off (#386). Keep the
            # appended form only when it reads as one object's series; otherwise send the sentence untouched.
            # VMkernel MTU 를 읽어 달라는 문장(알림 답의 확인 칩, #384)에도 붙이지 않는다 -- 문장에 Ops 객체 이름이 있으면
            # "추이" 가 붙어 넘김(alert_checks.handover)을 지나쳤고 객체 목록이 답이 됐다(리뷰 621-2).
            # Nor for a sentence asking to read the VMkernel MTU (the alert answer's check chip, #384): with an Ops object
            # named in it the appended "추이" took it past the hand-over and the object list was the answer (review 621-2).
            # MTU 만 말한 문장도 같다 -- "esx08 MTU 보여줘" 에 "추이" 가 붙어 esx08 의 CPU 사용률이 답으로 나갔다(#658 O-06).
            # Nor for a bare MTU sentence: with "추이" appended "esx08 MTU 보여줘" was answered with esx08's CPU usage.
            if (not service._SERIES_ASK.search(sentence) and not alert_checks.asks_vmk_mtu(sentence)
                    and not alert_checks.asks_mtu_alone(sentence)):
                with_period = sentence + " 지난 24시간 추이"
                if service._sentence_object(with_period):
                    sentence = with_period
            # 이름 없는 길에도 모르는 metric 칸은 멈춘다(#1056 QA r1 P2-3: name 없이 metric="memory contention" 이 그대로 CPU 였다).
            # 검사는 query() 안의 지표 갈래가 한다(METRIC_FIELD) -- 여기서 먼저 막았더니 알림·느려짐·vMotion 문장이 전용 경로에
            # 닿기 전에 no_metric 으로 끝났다(QA r2 P1-B). request 가 비면 칸이 곧 문장(모델이 칩 문장을 칸에 넣는다)이라 넘기지 않는다.
            # The name-less path stops on an unknown metric field too (QA r1 P2-3), but inside query()'s metric branch
            # (METRIC_FIELD): stopping here first ended alert/slowdown/vMotion sentences in no_metric before their routes
            # (QA r2 P1-B). With no request the field is the sentence itself and is not handed over.
            token = metric_field.set(metric_word if (request or "").strip() else "")
            # 검사는 칸이 붙기 전의 원문으로(#1059, A 리뷰 3) -- 붙인 문장에는 칸이 늘 "있다".
            # The check reads the request before the field was appended (#1059, A's item 3): the appended sentence always "has" it.
            token_req = metric_request.set((request or "").strip())
            try:
                return await service.query(request=sentence, name="")
            finally:
                metric_request.reset(token_req)
                metric_field.reset(token)
        # 지표 낱말 없이 이어 묻는 추이는 이 이름 경로에서도 앞 답의 지표를 잇는다 -- 12-11 159 의 실제 호출이
        # `ops_get_metric name=esx09-holodeck-911b request="… 사용 추세 지난 24시간동안"` 이었고 query() 만 잇던 #1036 뒤에도
        # CPU 사용률로 답했다(#1037 QA r3 P1). 판정은 query() 와 같은 `_carried_metric`(metric 칸까지 합친 글로).
        # A trend asked with no metric word carries the last metric on this named path too: the 12-11 call came here
        # with `name`, and only query() carried (QA r3 P1). Same `_carried_metric`, on the request plus the metric field.
        carried = service._carried_metric(f"{request} {metric}".strip(), name)
        if carried is not None:
            request, carried_word = carried
            metric = ""
        # 판정 뒤 기억을 중간에 지우지 않는다 -- 지우면 나란히 온 다른 지표 호출("esx08 이랑 esx10 사용 추이")이 빈 기억을 읽어
        # 조용히 CPU 로 답했다(#1043 QA P2-1). 대신 끝날 때 기억이 이 호출이 읽은 그대로면(아무도 다시 적지 않았으면) 지운다 --
        # 먼저 답하고 나가는 길(느려짐·알림·카탈로그)이 앞 지표를 남기지 않게(#1039 QA P2). 다른 호출이 그 사이 적은 기억은 둔다.
        # No clearing mid-call: a metric call running beside this one read the cleared slot and answered CPU (#1043 QA P2-1).
        # At the end the memory is forgotten only if it is still the one this call read, so early returns do not leave it.
        async def _named(request: str, metric: str, name: str, carried, carried_word: str) -> Dict[str, Any]:
            # metric 인자를 request 에 합쳐, statKey 감지가 둘 다 보게 한다.
            combined = service.gpu_alias(f"{request} {metric}".strip())
            # "나머지 보여줘" 를 이 tool 로 보내도 앞 목록을 잇고, 다른 질문이면 맡긴 목록을 지운다(QA 7c5bad6 M5).
            # The pending slowdown chart first, as in ops_query (slowchart.py, QA F6); then the list page.
            # `request`, not `combined`: the metric word the model adds ("performance") sits after the anchor.
            if slowchart.asks_next(request) and (not name or slowchart.pending_for(name)):
                return await slowchart.next_point(service, request, None)
            if paging.asks_for_rest(combined):
                return service._next_page(None)
            paging.clear()
            slowchart.clear()
            # 연결 끊김 원인·알림 조치·용량 예측·인증서·GPU 운영 질문은 세 tool 이 같은 전용
            # 경로로(service._shared_routes). gemma 가 고른 tool 에 따라 답이 달랐다(2026-10-14).
            # 칸의 키를 그대로 쓰는 문장도 전용 경로는 main 처럼 원래 칸이 붙은 문장으로 본다("왜 느려?", "지난 7일 히트맵"). 되읽으면 다른 키가 되는 칸은
            # 문장만 준다 -- "GPU 사용률" 이 GPU 경로로 가 vgpu 키를 잃었다(#1068 Codex P2). 이름 안의 순위("VM top 5")는 키를 그대로 넘긴다(#1188).
            # The shared routes read the sentence with the field as it came, as on main; a key whose word reads back as another one is
            # left out of it ("GPU 사용률" took the GPU route and lost the vgpu key). A ranking inside the named scope gets the key.
            word_key = service._detect_stat_key(metric) if known_key else None
            same_key = word_key == known_key or {word_key, known_key} <= set(overall.CPU_KEYS)
            # A VM ranking by memory is in KB unless its sentence says "사용률": the word goes along with a key it reads back to.
            out = await scope.ranking_in_named(service, combined if same_key else request, name, None, known_key) if known_key else None
            if out is None:
                literal = known_key.startswith(("cpu|", "mem|"))                # "gpu|power…" as it came takes the GPU host route
                shared = combined if not known_key or same_key and not literal else f"{request} {known_key}" if same_key else request
                out = await service._shared_routes(service.gpu_alias((shared or "").strip()), name, None)
            if out is not None:
                return out
            # metric 칸의 아는 statKey 는 그대로 쓴다(위 known_key) -- 낱말 왕복이 키를 바꿨다(#1068 Codex P2). 칸이 아는 키면 모르는 칸 검사도 없다.
            # A known statKey in the field is used as is (known_key above): the word round trip changed it (Codex P2). A known key
            # needs no unknown-field check either.
            stat_key = known_key or service._detect_stat_key(combined)
            # 영어 순위 꼴은 이름 하나의 지표가 아니다(tools.query 의 이름 경로와 같은 까닭, #952 r4 P2-1).
            # An English ranking is not one named object's metric (as on the named route of tools.query).
            if stat_key is not None and not known_key and service._EN_RANK_BY.fullmatch(combined.lower()):
                stat_key = None
            # metric 칸에 표에 없는 값이 있으면 문장 쪽 기본값으로 답하지 않는다 -- metric="memory contention" 이 이름 속 "esx" 의
            # 종류 기본값으로 CPU 사용률이 됐다(#1054, 158·main). 아래 None 갈래(카탈로그 → 넘김 → no_metric)로 간다 -- 문구는 그대로(#658 의 길이 시험이 본다).
            # A metric field value the table does not know must not fall to the sentence's kind default: metric="memory
            # contention" became CPU usage via the "esx" in the name (#1054). It takes the None branch below (catalog, hand-over, no_metric); the wording stays (#658's cap test reads it).
            # name 도 넘긴다: 12-11 159 의 호출 꼴(request "사용 추세 지난 24시간동안" 에 이름 없음, metric 칸 = name)이 no_metric 이 됐다
            # (#1056 QA 4회차 P2). / Pass name too: the 159 call shape (no name in request, metric = name) ended in no_metric.
            unknown = not known_key and service.unknown_metric_field(metric, request, stat_key, name or "")
            if unknown:
                stat_key = None
            if stat_key is None:
                # 지표 목록에 없는 말이면 카탈로그(속성 포함)에서 찾는다:
                # "esx08 BIOS 버전" 을 모델이 이 tool 로 보낼 수 있다.
                out = await service._catalog_for_name(combined, name, None, field=unknown)
                if out is not None:
                    return out
                # 전용 경로·지표·카탈로그가 모두 받지 않은 "… VMkernel MTU 보여줘"(알림 답의 확인 칩, #384)는 no_metric 대신
                # vCenter 로 넘긴다(tools.query 의 같은 갈래, 리뷰 621-1). / The check chip no route, metric or catalog took is
                # handed to vCenter instead of no_metric (the same branch as tools.query, review 621-1).
                moved = alert_checks.handover(combined, name)
                if moved is not None:
                    return moved
                # request 없이 metric 칸에 문장이 온 호출(모델이 칩 문장을 metric 에 넣는다: name="esx08", metric="esx08 알림
                # 보여줘")은 그 문장을 ops_query 로 읽는다 -- 지표가 아니라는 답으로 끝났다(#624 R2-4, #658 O-07). metric 칸의 글이
                # 지표 낱말이 아니고 문장일 때만(낱말이 둘 이상), 한 번만.
                # A call with no `request` and a sentence in `metric` (the model puts a chip sentence there) is read as that
                # sentence by ops_query; it ended in "no metric". Only when the text is a sentence (two words or more), once.
                if not (request or "").strip() and len((metric or "").split()) >= 2:
                    return await service.query(request=metric.strip(), name=name)
                return {"error": "no_metric",
                        "detail": f"'{metric or request}' 에서 지표를 알아내지 "
                                  f"못했습니다.",
                        "next_step": ("CPU 사용률 / CPU ready / 메모리 사용률 / "
                                      "디스크 지연 중 하나로 말해 주세요.")}
            out = await service._metric_query(combined, name, stat_key, None)
            service._say_aside_left_out(request, out, None, metric=True)
            service._remember_metric(combined, out)   # 이어 묻는 추이의 지표 기억(#1036 QA P2-3) / the carried metric
            if carried is not None:
                service._note_carried(out, carried_word)
            # ops_query 의 이름 지정 경로와 같은 추천. 이 tool 로 오면 추천이 빠졌다(2026-10-12 캡처 2번).
            # 되묻기(#638)에는 붙이지 않는다 -- 상한에 칩이 모두 빠진 되묻기에 지표 칩이 붙으면 고르지 않은 객체의 질문이 된다.
            # Not on an ask-back (#638): one whose chips the cap removed would get metric chips for an object nobody chose.
            if isinstance(out, dict) and out.get("ok") and "next" not in out and out.get("error") not in namepick.ASK_CODES:
                suggest.offer(
                    out,
                    suggest.for_metric(stat_key=stat_key, name=((out.get("used") or {}).get("resolved_name") or name),
                                       spanned=True, korean=suggest.wants_korean(combined))
                    or (suggest.ROUTE_NEXT["vsan_latency"]
                        if stat_key == service._DS_LATENCY else []),
                    config.max_response_chars, wire_len, asked=combined)
            return out

        seen = getattr(service, "_last_metric", None)
        carry_seen.set(seen)
        try:
            return await _named(request, metric, name, carried, carried_word if carried is not None else "")
        finally:
            service._forget_unless_changed(seen)


    @mcp.tool(
        name="ops_top_n",
        description=(LEAN_TOPN_DESCRIPTION if config.lean_tools else
                     "Rank MANY objects of one KIND by a metric and return "
                     "the top/bottom N. USE THIS whenever the user compares "
                     "objects -- 'which ones are highest / lowest / grew the "
                     "most / increased / decreased'. Examples: 'top 5 VMs by "
                     "CPU ready', 'CPU ready 가장 높은 VM 5개', 'hosts with "
                     "the highest memory usage', '가장 사용률 높은 "
                     "데이터스토어', and ALSO growth questions such as "
                     "'지난 6개월 동안 디스크 사용량이 가장 많이 늘어난 "
                     "데이터스토어', 'datastores that grew the most', "
                     "'메모리 사용률이 가장 많이 증가한 호스트'. "
                     "The server fetches every object's values in one batched "
                     "call and sorts them: by period AVERAGE normally, and by "
                     "GROWTH (end minus start) when the question says grew / "
                     "increased / 늘어난 / 증가. "
                     "Do NOT use ops_query with sort/top for these -- "
                     "ops_query cannot compute growth or rank across objects. "
                     "Pass `kind` = the object kind (VirtualMachine, "
                     "HostSystem, Datastore, ClusterComputeResource), "
                     "`metric` = what to rank by in plain words ('CPU ready', "
                     "'CPU usage', 'memory usage', 'disk usage'), and "
                     "`request` = the user's full question (the server reads "
                     "N, highest/lowest, growth mode, and the time range from "
                     "it; default is top 5)."),
    )
    @traced
    @guard                # door.py: blank runs made one blank, an over-long input answered unread, an error answer kept under the cap (#640, #658)
    @service.says_the_cut
    async def ops_top_n(
        kind: str = "",
        metric: str = "",
        request: str = "",
        sort: str = "",
        top: int = 0,
    ) -> Dict[str, Any]:
        """MCP tool: rank objects of one kind by a metric, return top/bottom N.

        Resolves `metric` to a statKey, lists every resource of `kind`, fetches
        all their latest values in batched POST calls, sorts server-side, and
        returns only the top N rows. Sorting happens on the server so the model
        never has to hold dozens of raw values.

        Args:
            kind: Resource kind to rank -- "VirtualMachine", "HostSystem",
                "Datastore", "ClusterComputeResource".
            metric: What to rank by in plain words ("CPU ready", "CPU usage",
                "memory usage"). If empty, read from `request`.
            request: The user's question; the server reads N (default 5) and
                whether they want highest or lowest from it.

        Returns:
            {"data": [{"name": ..., "value": ..., "unit": ...}, ...]} with
            the top N rows, or an error dict such as {"error": "no_data"}.
            `unit` is omitted for a statKey whose unit is unknown -- better
            than printing a made-up one.
        """
        # metric 칸이 낱말 하나인 메모리면 사용률로(ops_get_metric 과 같은 이유, 159 12-12). / A bare memory word reads as usage.
        metric = service.bare_memory_metric(request, metric)
        # 순위는 도중에 앞 지표 기억을 지우지 않는다 -- 에이전트가 ops_top_n 과 ops_get_metric 을 같은 턴에 나란히 부르면 순위가 먼저
        # 지운 기억을 지표 호출이 읽어 CPU 로 답했다(12-12 159 run 48890967059). 끝날 때 기억이 읽은 그대로면(성공한 순위가 다시 적지 않았으면)
        # 지운다 -- 먼저 답하고 나가는 길이 앞 지표를 남기지 않게(#1043 QA P3-1).
        # No clearing mid-call (a metric call beside it read the cleared slot, 159 12-12); at the end, forgotten only if
        # unchanged, so the early returns do not leave the earlier metric (#1043 QA P3-1).
        async def _rank(request: str, metric: str, kind: str, top: int, sort: str) -> Dict[str, Any]:
            # 맨 "CPU 가장 낮은 VM 5개" 는 metric="CPU" 로 와도 no_metric 이었다(#956 O-73, _rank_canonical).
            # A bare-CPU ranking was no_metric here, metric="CPU" included (#956 O-73, see _rank_canonical).
            request = service._time_said(request)
            if asked_shapes.load_rank(request) is not None:
                return await service.query(request=request)
            short = asked_shapes.short_rank(request)
            if short is not None and asked_shapes.usage_field(metric, short.request):
                return await service.query(request=request, top=int(top or 0))
            request = asked_shapes.ranking(await service._rank_canonical(request))
            # 읽기·쓰기를 말하지 않은 IOPS, 할당된 디스크: ops_query 와 같은 답(159 12-29). / IOPS with neither side said, and the disk given: ops_query's answer.
            if asked_shapes.disk_allocation(request):
                return asked_answers.allocation_elsewhere()
            if asked_shapes.iops_rank(request):
                return await service.query(request=request)
            if vm_space.as_disk_usage(request) != request:
                # "실사용 용량이 가장 큰 VM 5개": no_metric (158 12-28); 칸의 "실사용 용량" 도 같은 말이다. / and the same words in the field.
                request, metric = vm_space.as_disk_usage(request), "디스크 사용량"
            combined = service.gpu_alias(f"{request} {metric}".strip())
            # "나머지 보여줘" 를 이 tool 로 보내도 앞 목록을 잇고, 다른 질문이면 맡긴 목록을 지운다(QA 7c5bad6 M5).
            # The pending slowdown chart first, as in ops_query (slowchart.py, QA F6); then the list page.
            # No `name` guard here: ops_top_n takes no name argument.
            if slowchart.asks_next(request):
                return await slowchart.next_point(service, request, None)
            if paging.asks_for_rest(combined):
                return service._next_page(None)
            paging.clear()
            slowchart.clear()
            # 문장이 스왑·경합·벌룬을 말하면 칸이 무엇이든 ops_query 의 답이다. no_metric 을 받은 모델은 metric="메모리 사용률" 로 다시 불러 메모리 순위를
            # 스왑의 답으로 냈다(159 12-24). / A sentence that says swap, contention or balloon gets ops_query's answer whatever the field:
            # told no_metric, the model called again with memory usage and gave that ranking as the swap answer.
            whole = service.asks_new_metric(request, metric)
            if whole is not None and service._other_metric_said(whole.lower()) and not (listask.asks_list(request) and not service._other_metric_said(request.lower())):
                if service._catalog_kind(whole) is None and not sum(scope.candidates(service._OTHER_METRIC.sub(" ", whole)), []):
                    whole = f"{service._KIND_LABEL.get(service._detect_resource_kind(kind) or kind, kind)} {whole}".strip()
                out = await service.query(request=whole)
                used = out.get("used") if isinstance(out.get("used"), dict) else {}
                if used.get("attributes") or out.get("error") or not str(used.get("path") or "").endswith("/api/resources"):
                    return out
                paging.clear()                   # answered with the bare list of objects: no_metric below
            if whole is not None and service._METRIC_SUBJECT.search(request or ""):
                metric = ""                      # "스왑 때문에 메모리 높은 VM 5개" + swap: the sentence ranks by memory
                combined = service.gpu_alias((request or "").strip())
            # Operations 의 Reclaim/Rightsizing 판정을 묻는 질문("사이즈 축소 권장
            # VM", "회수 가능한 VM")은 지표가 없어도 답할 수 있다 -- 지표 검사보다
            # 먼저 본다(2026-09-14: "리소스 사용률" 이 no_metric 으로 먼저 막혔다).
            opt = service._detect_optimization(combined)
            if opt is not None:
                return await service._optimization_query(combined, *opt)
            # GPU 운영·vGPU 할당(질문 15)·용량 예측·vSAN 지연(2026-10-12)·인증서 등은 세 tool 이
            # 같은 전용 경로로(service._shared_routes) -- "GPU 사용률 90% 이상 서버" 를 이 tool 로
            # 부르면 GPU 경로를 건너뛰었다(2026-10-14).
            out = await service._shared_routes(combined, "", None)
            if out is not None:
                return out
            # "지난달 대비 용량, 성능, 장애 비교" 를 모델이 이 tool 로 보낼 수 있다(질문 18,
            # metric=용량 으로 no_metric). kind 는 질문이 정한 것이 아니므로 request 만 본다.
            if service._asks_to_compare(request or combined):
                return await service._compare_periods(weekspan.as_seven_days(request or combined), None)
            if any(w in (request or combined).lower() for w in service._PRIORITY_WORDS):
                return await service._priority_query(request or combined, None)
            stat_key = service._detect_stat_key(combined)
            # metric 칸에 표에 없는 값이 있으면 종류 기본값(CPU)으로 순위를 매기지 않는다(#1054, ops_get_metric 과 같은 까닭).
            # A metric field value the table does not know must not rank by the kind default (#1054, as in ops_get_metric).
            if stat_key is not None and service.unknown_metric_field(metric, request, stat_key):
                stat_key = None
            if stat_key is None:
                # ops_get_metric 과 같은 넘김(#384, 리뷰 621-1): 지표를 못 읽은 "… VMkernel MTU 보여줘" 는 vCenter 의 것이다.
                # The same hand-over as ops_get_metric: a "… VMkernel MTU 보여줘" with no metric read is vCenter's.
                moved = alert_checks.handover(combined)
                if moved is not None:
                    return moved
                # 순위를 묻지 않은 목록 문장은 지표가 없어도 ops_query 의 답이 있다(159 12-23). / A list question needs no metric.
                listed = await listask.answer(service, request, metric)
                if listed is not None:
                    return listed
                return {"error": "no_metric",
                        "detail": f"'{metric or request}' 에서 지표를 알아내지 "
                                  f"못했습니다.",
                        "next_step": ("CPU 사용률 / CPU ready / 메모리 사용률 / "
                                      "디스크 사용량 / latency 중 하나로 말해 주세요.")}
            n, descending = service._ranking_count(combined)
            # 에이전트 지시문이 "sort/top 을 붙여라" 고 하므로 모델이 top="5", sort="usage desc" 를 보낸다. 받는 칸이 없어
            # pydantic 이 "Unexpected keyword argument" 로 호출 자체를 거부했고, 모델은 데이터 없이 답했다(158·159 로그
            # 10-19~10-28, 9건: "VM 중 CPU 사용률이 가장 높은 10대는?" top="10" 등). top 은 N, sort 의 asc 는 오름차순.
            # The agent instructions tell the model to add sort/top; without these parameters pydantic rejected the whole
            # call ("Unexpected keyword argument", 9 real calls 10-19..10-28) and the model answered with no data.
            # 문장이 원본이다: 문장에 순위 표현("가장 낮은", "상위 5", "3대")이 있으면 그것이 이기고, 없을 때만 모델의
            # top/sort 로 보완한다. "메모리 사용률이 가장 낮은 호스트 3대" 에 모델이 sort="usage desc" 를 붙이면 반대
            # 순위가 조용히 나갔다(QA 10-29). 모델이 적은 열 이름(free, usage)은 쓰지 않는다 -- 서버의 statKey 와 다를 수 있다.
            # The sentence is the source: its own ranking words win; top/sort only fill in when the sentence has none.
            # sort="usage desc" on "lowest 3 hosts" silently inverted the order (QA 10-29). The column name in sort is ignored.
            said = service._detect_top_n(combined)
            if top and said is None and not re.search(r"\d+\s*(?:개(?!월)|대(?!역)|건)", combined.lower()):
                n = max(1, min(int(top), 20))
            # 낮은 쪽을 말한 문장도 방향을 말한 것이다 -- "CPU 사용률 낮은 VM 5개" 에 모델의 sort="usage desc" 가 이겼다(#952 r1).
            # A sentence that says the low side has said its direction; the model's sort must not win over it.
            if sort and said is None and not service._says_low_only(combined):
                if re.search(r"(?<![a-z])asc(?:ending)?(?![a-z])|오름", sort, re.I):
                    descending = False
                elif re.search(r"(?<![a-z])desc(?:ending)?(?![a-z])|내림", sort, re.I):
                    descending = True
            # kind 를 정규화한다. 사용자가 "VM"/"가상 머신"처럼 말했을 수 있다. kind 는 선택 칸이다 --
            # 필수였을 때 "지난달 대비 전체 비교" 에서 gemma 가 kind 를 못 채워 호출 없이 멈췄다
            # (2026-10-12). 비우면 질문 문장에서 찾고, 그래도 없으면 무엇이 필요한지 답한다.
            resolved_kind = (service._detect_resource_kind(kind) if kind else None) or kind \
                or service._detect_resource_kind(combined)
            if not resolved_kind:
                return {"error": "no_kind",
                        "detail": "순위를 매길 대상 종류(kind)를 질문에서 찾지 못했습니다.",
                        "suggested_reply": ("순위를 매길 대상 종류를 함께 적어 다시 물어봐 주세요"
                                            "(예: VM, 호스트(Host), 데이터스토어(Datastore), 클러스터(Cluster)).")}
            out = await service._topn_query(combined, stat_key, resolved_kind,
                                            n, descending, None, as_reply=True, own_series=True)
            service._say_aside_left_out(request, out, None, metric=True)
            service._remember_metric(combined, out)   # 이어 묻는 추이의 지표 기억(#1036 QA P2-3) / the carried metric
            return out

        seen = getattr(service, "_last_metric", None)
        carry_seen.set(seen)
        try:
            return await _rank(request, metric, kind, top, sort)
        finally:
            service._forget_unless_changed(seen)

    if config.lean_tools:
        _make_lean(mcp, service, traced)
    return mcp


# 4K 모델에 vCenter 서버와 나란히 붙일 때 쓰는 최소 집합. tool 9개의 스키마는
# 대략 1,800~2,000 토큰으로 창의 절반이고, 그 중 여섯은 진단·탈출구라 읽기
# 질문에는 쓰이지 않는다. 읽기 경로 셋만 남긴다 -- 지표와 순위를 ops_query 로
# 합치면 작은 모델이 status endpoint 로 새기 때문에 셋이다.
LEAN_TOOLS = ("ops_query", "ops_get_metric", "ops_top_n")
# "a comparison is ... ops_top_n" 이라고 적었더니 "지난달 대비 용량, 성능, 장애 비교" 를 gemma 가
# ops_top_n 으로 보내려다 kind 를 못 채워 호출 없이 멈췄다(2026-10-12). 전체 요약·비교·우선순위는
# 이 tool 이다.
LEAN_QUERY_DESCRIPTION = (
    "VCF Operations overall questions: 알림/이슈 요약, 지난달 대비 전체 비교, 시급한 개선 항목, "
    "용량 남은 기간, HA, vSAN, VKS/Supervisor, versions, GPU, backup, certificates, passwords, Right-sizing, "
    "lists. Sentence in `request`; `name` for one object. Read-only. A metric trend of one "
    "object -> ops_get_metric; ranking one kind by a metric -> ops_top_n."
    " Print `reply` verbatim, all tables.")
LEAN_METRIC_DESCRIPTION = (
    "Metric over time for ONE NAMED object: 추이/추세/변화/trend of CPU, "
    "memory, disk space, latency. `name` the object ('esx08'), `metric` in "
    "plain words, `request` the sentence with the period. Returns avg/min/max "
    "with the unit and threshold crossings. Several objects -> ops_top_n."
    " Print `reply` verbatim, all tables.")
LEAN_TOPN_DESCRIPTION = (
    "Rank or filter MANY objects of one KIND by a metric: 가장 높은/낮은 N개, "
    "가장 많이 늘어난, or all over/under a value (5% 미만). `kind`: "
    "VirtualMachine, HostSystem, Datastore, ClusterComputeResource; `metric` "
    "in plain words; `request` the sentence (N, period, threshold are read). "
    "A kind with no object named ('데이터스토어 추이') is this."
    " Print `reply` verbatim, all tables.")


def _make_lean(mcp, service, traced) -> None:
    """Strip the server down to the three read tools.

    The descriptions are the expensive part: `ops_top_n` alone carried 1,102
    characters, and every one of them is in the window on every turn whether
    the tool is called or not. The behaviour underneath does not change --
    only what the model has to read to choose.

    Args:
        mcp: The FastMCP instance with every tool already registered.
        service: The ToolService the lean tools delegate to.
        traced: The logging decorator the full tools use.
    """
    guard = door.guarded(cap=service.config.max_response_chars)
    remove = getattr(mcp, "remove_tool", None)
    if remove is None:
        log.warning("MCP_LEAN_TOOLS is set but this FastMCP cannot remove "
                    "tools; serving the full set")
        return

    # ops_query without `query` and `select`: on a 4K model those two are
    # never filled well -- the platform's own instructions spend a paragraph
    # telling it not to use `query` -- and every parameter costs schema.
    remove("ops_query")
    @mcp.tool(name="ops_query", description=LEAN_QUERY_DESCRIPTION)
    @traced
    @guard                # door.py: blank runs made one blank, an over-long input answered unread, an error answer kept under the cap (#640, #658)
    async def ops_query_lean(request: str, name: str = "", sort: str = "",
                             top: int = 0, limit: int = 15) -> Dict[str, Any]:
        """Lean entry point: same routing, a smaller contract."""
        rows = max(1, min(int(limit or 15), 50))
        return await service.query(request=request, name=name or "",
                                   select="", limit=rows,
                                   sort=sort or "", top=int(top or 0))

    dropped = []
    for tool_name in ("ops_list_categories", "ops_search_api",
                      "ops_describe_api", "ops_invoke_api",
                      "ops_raw_request", "ops_server_info"):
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
    parser = argparse.ArgumentParser(prog="product-mcp")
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
    if not config.api_verify_ssl:
        log.warning("TLS verification is DISABLED (API_VERIFY_SSL=false). "
                    "Do not run this way in production.")
        if config.api_ca_bundle:
            log.warning("API_CA_BUNDLE=%s is IGNORED because API_VERIFY_SSL=false. "
                        "Remove one of the two so the config says one thing.",
                        config.api_ca_bundle)
    elif config.api_ca_bundle:
        log.info("TLS verification against %s", config.api_ca_bundle)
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
