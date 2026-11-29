"""The five meta tools.

Implemented as a plain class so the behaviour can be unit-tested without
FastMCP or a live vCenter; server.py is a thin registration layer on top.
"""
from __future__ import annotations

import asyncio
import contextvars
import copy
import json
import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .config import Config
from .approval import ApprovalBroker, APPROVED, DENIED, TIMEOUT
from .build import source_hash
from .examples import usage_example
from .topics import ENCRYPTION, asks_encryption, unsupported_topic, topic_result, certification_topic, _names_object
from . import (alert_checks, alert_tiers, bom, capacity, catalog, ds_space, ds_vms, heatmap, namepick, netdrop, overall, paging, scope, slowchart, slowdown, suggest,
               timeofday, topology,
               trend, vks, vmotion, vsan_groups)
# _topn_query 안에는 지역 변수 trend(추이 여부)가 있어 그 함수에서는 모듈 trend 를 못 쓴다.
from .trend import split_periods as _split_periods
from .invoker import (Policy, PolicyError, ValidationError, build_request,
                      normalize_path)
from .schema_utils import (MAX_DEPTH_CEILING, body_schema_of,
                           compact_parameter, describe_parameter,
                           example_from_schema, summarize_schema)
from .spec_index import ApiIndex, singular
from .api_client import (unmatched_fields, compact_rows, drop_empty_columns,
                        enrich_rows, flatten_operations, project, readable_rows,
                        redact, resolve_sort_key, sort_rows, summarize_timeseries,
                        truncate_json, unit_of, LICENSE_KEY_TOKEN_RE,
                        mask_license_key, is_license_key_token, hide_license_key_tokens_n, hide_dashed_keys_n,
                        license_field_mask)

log = logging.getLogger("product_mcp.tools")

# 이름을 식별자로 바꾸려고 목록을 읽을 때의 예산. 응답 캡과는 다른 값이다.
# 캡에 맞춰 자르면 찾으려던 행이 잘려 나간 뒤에 "없다" 고 답하게 된다.
LOOKUP_READ_BUDGET = 40_000

# 이름으로 부르는 대상이 가장 많이 사는 컬렉션. 후보 선택이 헛돌 때의 마지막
# 보루다. 제품마다 한두 개 적어 둔다. vCenter 서버는 "/api/vcenter/vm".
FALLBACK_COLLECTIONS = ()


# 질문 하나 동안의 관계 조회 기억. VCF 현황은 구성도(topology.fleet)와 버전 표(_vcf_versions_query)가 같은
# 인스턴스 -> 도메인 -> vCenter -> 데이터센터 -> 클러스터 관계를 따로 읽어 22번 중 12번이 겹쳤다(리팩토링 검수
# 2026-10-20). _vcf_overview_query 가 연 범위 안에서만 기억한다 -- 객체에 두면 질문 사이에 낡은 관계가 남는다.
_REL_CACHE: contextvars.ContextVar = contextvars.ContextVar("ops_relationship_cache", default=None)


def wire_len(value: Any) -> int:
    """How many characters this result becomes on the wire.

    The MCP layer serialises a tool result with pydantic_core.to_json(...,
    indent=2), so what the platform receives is pretty-printed. We measured
    with a compact json.dumps and therefore under-counted by roughly half on
    row-heavy payloads: a response we budgeted at 1,500 arrived as 3,600.
    That is why answers kept crossing the platform's limit while the server
    believed they fit. Measure it the way it is sent.

    Args:
        value: Any tool result to measure. Objects json cannot encode are
            measured through their ``str()`` form, as they are on the wire.

    Returns:
        The character count of the indented JSON encoding.
    """
    return len(json.dumps(value, ensure_ascii=False, default=str, indent=2))


class ArgumentError(ValueError):
    """A tool argument could not be interpreted.

    Raised by parse_json_arg and turned into a model-readable result by
    bad_argument; it never escapes a tool method.
    """


def parse_json_arg(name: str, raw: Any) -> Any:
    """Accept a JSON string, a real object, or nothing.

    Tool-calling stacks differ: some hand nested objects straight through,
    others can only express flat string parameters. Taking both means the same
    tool works on either without a second code path.

    Args:
        name: Parameter name, used only to build the error message.
        raw: The incoming value -- a dict/list (returned unchanged), a JSON
            string (parsed), or None. The strings "", "{}" and "null" are
            treated as "not set".

    Returns:
        The parsed object or list, or None when nothing was supplied.

    Raises:
        ArgumentError: If a string is not valid JSON, or the value is
            neither a string, a dict/list, nor None.
    """
    if raw is None:
        return None
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text or text in ("{}", "null"):
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ArgumentError(
                f"{name} must be a JSON object, e.g. "
                '{"vm": "vm-101"} -- got %r (%s)' % (raw[:120], exc)
            ) from exc
        except (ValueError, RecursionError) as exc:
            # json.loads 는 JSONDecodeError 만 내지 않는다: 4,300자리를 넘는 숫자 줄은 int() 의 맨 ValueError, 깊이 겹친 "[" 는
            # RecursionError 다. 둘 다 잡지 않아 full ops_query 의 `query="1" * 5000` 이 예외로 도구를 빠져나갔고, 부른 쪽은
            # 인터프리터의 문장("… use sys.set_int_max_str_digits() …")을 답으로 받았다(#767 O-41, QA Q696-3).
            # json.loads raises more than JSONDecodeError: a digit run past 4,300 is a plain ValueError out of int()
            # ("Exceeds the limit (4300 digits) for integer string conversion ... use sys.set_int_max_str_digits()"),
            # and a few thousand nested "[" a RecursionError. Neither was caught, so `query="1" * 5000` on the full
            # ops_query left the tool as an exception and the caller read the interpreter's sentence as the answer
            # (#767 O-41, QA Q696-3). Python's own text is not repeated: it tells the caller nothing it can act on.
            raise ArgumentError(
                f"{name} must be a JSON object, e.g. "
                '{"vm": "vm-101"} -- got %r… (%d characters, not readable as JSON)' % (raw[:40], len(raw))
            ) from exc
    raise ArgumentError(f"{name} must be a JSON object or string, got {type(raw).__name__}")


# 게이트웨이가 객체 종류만 묻는 표식(#659 G-04). 게이트웨이 brcm_mcp/colourkind.py 에 사본이 있고 시험이 두 사본을 대조한다.
# The gateway's mark for the object-kind call (#659 G-04); gateway brcm_mcp/colourkind.py holds a copy, a test compares them.
KIND_MARK = "[object-kind-only]"


def _as_records(payload: Any) -> List[Dict[str, Any]]:
    """Return payload as a list of records, whatever shape it arrived in.

    A collection read can come back as a plain list, as a single object, or as
    the columns+rows form compact_rows produces. Callers that just want to look
    at rows should not have to know which.

    Args:
        payload: The "data" value of an invoke_api result.

    Returns:
        A list of dict records. Empty when there is nothing dict-shaped to
        return.
    """
    if isinstance(payload, dict):
        if payload.get("_format") == "columns+rows":
            columns = payload.get("columns") or []
            return [dict(zip(columns, row)) for row in payload.get("rows") or []]
        return [payload]
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return []


def looks_truncated(raw: Any) -> bool:
    """JSON 이 중간에서 끊겼는지.

    Playground 로그에서 모델의 도구 호출이 `{"names":` 에서 그대로 끝난 것을
    봤다. 모델이 틀린 값을 보낸 것이 아니라 출력이 잘린 것이다. 그 둘을
    같은 문장으로 돌려보내면 모델은 필터를 고치려 들고, 고칠 것이 없으니
    같은 호출을 반복하다 턴이 죽는다.

    Detect whether a JSON argument was cut off mid-value.

    Args:
        raw: The raw argument as received. Non-strings are never truncated
            and return False.

    Returns:
        True when the text opens like JSON and its braces, brackets or
        quotes are unbalanced -- i.e. the value stops in the middle.
    """
    if not isinstance(raw, str):
        return False
    text = raw.strip()
    if not text.startswith(("{", "[")):
        return False
    return (text.count("{") > text.count("}")
            or text.count("[") > text.count("]")
            or text.count('"') % 2 == 1)


def bad_argument(exc: Exception, *raws: Any) -> Dict[str, Any]:
    """인자를 못 읽었을 때, 다음에 무엇을 하면 되는지까지 돌려준다.

    Build the error result for an unparseable tool argument.

    Args:
        exc: The ArgumentError raised while parsing; its text becomes
            "detail".
        *raws: The raw argument values, checked with looks_truncated to tell
            a cut-off call apart from a genuinely wrong filter.

    Returns:
        Dict with "error" ("invalid_arguments"), "detail" and "next_step".
        When any raw value looks truncated, "detail" is extended and
        "next_step" tells the model not to repeat the call.
    """
    out: Dict[str, Any] = {"error": "invalid_arguments", "detail": str(exc)}
    if any(looks_truncated(r) for r in raws):
        out["detail"] = (str(exc) + " -- the value stops in the middle, so this "
                         "tool call was cut off before it was finished.")
        out["next_step"] = ("Do not repeat this call. Ask again with the "
                            "question in `request` alone and no `query` at "
                            "all -- this server chooses the filter itself.")
    else:
        out["next_step"] = ('`query` is one JSON object of filters, for example '
                            '{"names": ["example-01"]}. When in doubt leave it '
                            "out and put the whole question in `request`.")
    return out


def _r2(x):
    """숫자를 소수 둘째 자리로; 아니면 그대로."""
    try:
        return round(float(x), 2)
    except (TypeError, ValueError):
        return x


_COL_EN = {"이름": "이름(Name)", "평균": "평균(avg)", "최대": "최대(max)", "최대값": "최대값(max)", "최근": "최근(last)",
           "현재값": "현재(current)", "변화량": "변화량(change)", "단위": "단위(unit)",
           "호스트": "호스트(Host)", "항목": "항목(Item)", "건수": "건수(Count)", "값": "값(Value)",
           "구성요소": "컴포넌트(Component)", "마지막 백업(KST)": "마지막 백업(Last backup, KST)",
           "근거": "근거(Evidence)",
           "사용률(%)": "사용률(Usage %)", "사용량(GB)": "사용량(Used GB)",
           "Resync 개체": "Resync 개체(objects)", "Resync 남은 데이터(GB)": "Resync 남은 데이터(GB left)",
           "Resync 상태": "Resync 상태(status)"}


def _md_safe(text: str) -> str:
    """"09-01~09-30 대비 10-01~10-12" 처럼 붙은 물결표 두 개를 마크다운이 취소선으로 그렸다
    (2026-10-12 Playground, 첫 줄이 "09-0109-30 대비 10-01..." 로 지워져 보임). 물결표 양쪽에
    빈칸을 넣으면 취소선 기호로 읽히지 않는다."""
    # 숫자 사이의 물결표만("09-01~09-30"). "(~2026-10-25)" 의 "(~" 는 취소선을 만들지 않는다.
    return re.sub(r"(?<=\d)~(?=\d)", " ~ ", text)


def _num(value: Any) -> Optional[float]:
    """속성 값("350.0", "2.5165824E7")을 숫자로. 숫자가 아니면 None."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _offers(route: str):
    """전용 경로의 답에 그 경로의 다음 질문(suggest.ROUTE_NEXT)을 붙인다.

    경로마다 return 이 여러 곳이고 부르는 곳도 tool 세 개에 흩어져 있어, 함수 자체를
    감싼다. 자리가 모자라면 offer 가 제안을 버린다(답은 그대로)."""
    import functools

    def wrap(fn):
        @functools.wraps(fn)
        async def inner(self, *args, **kwargs):
            out = await fn(self, *args, **kwargs)
            # 알림 답은 자기 칩을 이미 정했다(없기로 한 것 포함) -- 일반 칩으로 채우지 않는다(#413, QA 612-3).
            # An alert answer has settled its own chips, none included: it is not filled from the generic list.
            if isinstance(out, dict) and out.pop("_alert_chips", False):
                return out
            if isinstance(out, dict) and out.get("ok") and "next" not in out:
                asked = args[0] if args and isinstance(args[0], str) else ""
                suggest.offer(out, suggest.ROUTE_NEXT.get(route, []),
                              self.config.max_response_chars, wire_len, asked=asked)
            return out
        return inner
    return wrap


# An object name ("esxi01", "ks-mgmt-cl09") and a best-practice ask (#830 O-30). The name is topics' own judgement --
# product versions and standard levels (ESXi8, x86, TLS1.2, RAID5) are no object -- not a second copy that drifts
# (review R841r2-3).
_ADVICE_WORD = re.compile(r"모범\s*사례|권장|best\s*practices?|recommend", re.I)


def _NAMED_ADVICE(request: str) -> bool:
    text = request or ""
    return bool(_ADVICE_WORD.search(text) and _names_object(text))


class ToolService:
    """The five meta tools, plus the one-shot natural-language front door.

    Holds the loaded API index, the HTTP client and the write policy, and
    turns each tool call into a result that fits the platform's response
    cap. server.py registers these methods as MCP tools; every method
    returns a plain dict and reports failure in-band rather than raising.
    """

    def _fit(self, payload: Any, assemble, budget: Optional[int] = None) -> Dict[str, Any]:
        """Shrink the data until the WHOLE result fits the cap.

        Budgeting the payload alone was not enough: the request line, column
        headers and truncation note pushed the assembled result back over the
        platform's limit. Shrinking in a loop keeps the response structured --
        the generic fallback in truncate_json would replace it with a text
        preview and lose the 'data' key entirely.

        Args:
            payload: The response data to shrink, passed to truncate_json.
            assemble: Callable (data, was_truncated) -> dict that wraps the
                shrunken data in the final result.
            budget: Starting character budget and the cap the assembled
                result must meet; defaults to config.max_response_chars.

        Returns:
            The assembled result dict. After eight rounds, or once the
            budget floor of 120 characters is reached, the last attempt is
            returned even if it still exceeds the cap.
        """
        cap = budget or self.config.max_response_chars
        budget = cap
        for _ in range(8):
            data, was_truncated = truncate_json(payload, budget)
            result = assemble(data, was_truncated)
            if wire_len(result) <= cap:
                return result
            # 하한이 300 이었을 때 VM 목록이 5행에서 멈춰 1,053자로 상한을 넘긴
            # 채 나갔다(2026-10-08 시험지 채점). 행 하나가 들여쓴 JSON 으로 ~110자,
            # 안내·경로 정보가 ~400자라 1,000자 상한이면 4행 이하로 내려가야 한다.
            if budget <= 120:
                break
            budget = max(120, int(budget * 0.6))
        return result

    def _fit_items(self, items: List[Any], build) -> Dict[str, Any]:
        """Shrink a structured result by dropping items, never by flattening it.

        truncate_json's generic fallback replaces an oversized dict with a text
        preview. For a search result that means the model receives prose where
        it expected a list of op_ids, and the three-step flow dies at step one
        while the logs still say 'ok'.

        Args:
            items: The full list of entries, ordered best first.
            build: Callable (kept, dropped) -> dict that builds the result
                from the surviving entries and the number left out.

        Returns:
            The result dict built from the largest leading slice of items
            that fits config.max_response_chars, or from an empty list if
            even one entry is too large.
        """
        cap = self.config.max_response_chars
        kept = list(items)
        while True:
            result = build(kept, len(items) - len(kept))
            if wire_len(result) <= cap or not kept:
                return result
            # drop ~20% of what is left, at least one
            kept = kept[:max(0, len(kept) - max(1, len(kept) // 5))]

    def __init__(self, config: Config, index: ApiIndex, client) -> None:
        """Wire the service to its configuration, spec index and HTTP client.

        Args:
            config: Runtime configuration -- base URL, response caps and the
                read-only/confirm/allow/deny policy switches.
            index: The loaded OpenAPI index used to search and describe
                operations.
            client: The HTTP client; must provide async send(prepared) and
                async health().
        """
        self.config = config
        self.index = index
        self.client = client
        self.policy = Policy(
            read_only=config.read_only,
            require_confirm=config.require_confirm,
            deny_patterns=config.denied_path_patterns,
            allow_patterns=config.allowed_path_patterns,
        )
        self.approvals = ApprovalBroker(
            directory=config.approval_dir,
            timeout=config.approval_timeout,
        ) if config.require_approval else None

    # ------------------------------------------------------------------ 1/5
    def list_categories(self, prefix: str = "", depth: int = 2) -> Dict[str, Any]:
        """List the API categories present in the loaded specs.

        Args:
            prefix: Keep only categories under this dotted prefix; "" keeps
                all of them.
            depth: How many dotted segments of each category name to keep,
                clamped to 1..4. Larger values split the tree more finely.

        Returns:
            Dict with "total_operations", "categories" (the 60 largest, then
            shrunk to fit the cap), "hint", and "omitted_smaller_categories"
            when entries had to be dropped.
        """
        depth = max(1, min(int(depth), 4))
        categories = self.index.categories(prefix=prefix, depth=depth)
        def build(kept: List[Any], dropped: int) -> Dict[str, Any]:
            """Assemble the category listing from the entries that fit."""
            out: Dict[str, Any] = {
                "total_operations": len(self.index.operations),
                "categories": kept,
                "hint": ("Pass a category to ops_search_api to narrow a "
                         "search, e.g. category='vcenter.vm'."),
            }
            if dropped:
                out["omitted_smaller_categories"] = dropped
            return out

        return self._fit_items(categories[:60], build)

    # ------------------------------------------------------------------ 2/5
    def search_api(
        self,
        query: str,
        limit: int = 8,
        method: Optional[str] = None,
        category: Optional[str] = None,
        include_mutating: bool = True,
    ) -> Dict[str, Any]:
        """Rank the indexed operations against a free-text query.

        Args:
            query: The search text; matched against op_id, summary and path.
            limit: Maximum hits to rank, clamped to 1..max_search_results.
            method: Restrict to one HTTP method; "" or None means any.
            category: Restrict to one dotted category; "" or None means any.
            include_mutating: When False, drop non-GET operations from the
                results.

        Returns:
            Dict with "query", "match_count", "results" (one brief() per
            operation), "next_step", and "omitted_lower_ranked" when hits
            had to be dropped to fit the cap.
        """
        limit = max(1, min(int(limit), self.config.max_search_results))
        # "" is how a scalar-only tool-calling stack says "not set"
        hits = self.index.search(
            query=query, limit=limit, method=method or None,
            category=category or None, include_mutating=include_mutating,
        )
        results = [op.brief() for op, _ in hits]

        def build(kept: List[Any], dropped: int) -> Dict[str, Any]:
            """Assemble the search result from the hits that fit."""
            out: Dict[str, Any] = {
                "query": query,
                "match_count": len(kept),
                "results": kept,
                "next_step": ("Call ops_describe_api with an op_id to see "
                              "its parameters before invoking it."),
            }
            if dropped:
                out["omitted_lower_ranked"] = dropped
            return out

        return self._fit_items(results, build)

    # ------------------------------------------------------------------ 3/5
    def describe_api(
        self,
        op_id: str,
        max_depth: Optional[int] = None,
        include_example: bool = True,
    ) -> Dict[str, Any]:
        """Describe one operation: parameters, body, responses, examples.

        Args:
            op_id: The operation to describe, as returned by search_api.
            max_depth: How deep to expand $ref-ed schemas; clamped to
                1..MAX_DEPTH_CEILING. None or 0 uses config.max_schema_depth.
            include_example: When True, add "example_call" (and
                "example_usage" if config.usage_examples is on).

        Returns:
            Dict with "op_id", "method", "path", "category", "spec",
            "summary", "description", "deprecated", "mutating",
            "path_parameters", "query_parameters", "request_body" and
            "responses" (at most six statuses), plus "safety" for mutating
            operations and the example keys. Oversized results are degraded
            by _shrink_description. If op_id is unknown, returns
            {"error": ..., "did_you_mean": [...]} instead.
        """
        op = self.index.get(op_id)
        if op is None:
            suggestions = [o.brief() for o, _ in self.index.search(op_id, limit=5)]
            return {
                "error": f"unknown operation '{op_id}'",
                "did_you_mean": suggestions,
            }
        document = self.index.specs.get(op.spec_name, {})
        # Unclamped, a model-supplied max_depth turns a branching $ref graph
        # into a multi-hundred-MB expansion. Ceiling it. 0 means "use default".
        depth = max(1, min(int(max_depth or self.config.max_schema_depth),
                           MAX_DEPTH_CEILING))

        body_schema = body_schema_of(op.request_body, document)
        body_summary = summarize_schema(body_schema, document, depth) if body_schema else None

        responses: Dict[str, Any] = {}
        for status, response in list(op.responses.items())[:6]:
            if not isinstance(response, dict):
                continue
            schema = body_schema_of(response, document)
            responses[str(status)] = {
                "description": str(response.get("description", ""))[:200],
                "schema": summarize_schema(schema, document, min(depth, 3)) if schema else None,
            }

        out: Dict[str, Any] = {
            "op_id": op.op_id,
            "method": op.method.upper(),
            "path": op.full_path,
            "category": op.category,
            "spec": op.spec_name,
            "summary": op.summary,
            "description": op.description[:1500],
            "deprecated": op.deprecated,
            "mutating": op.is_mutating,
            "path_parameters": [describe_parameter(p, document) for p in op.path_params()],
            "query_parameters": [describe_parameter(p, document) for p in op.query_params()],
            "request_body": body_summary,
            "responses": responses,
        }
        if op.is_mutating:
            out["safety"] = (
                "read-only server: this call will be refused"
                if self.config.read_only else
                "mutating: pass confirm=true to product_invoke_api after telling "
                "the user exactly what will change"
            )
        if include_example and self.config.usage_examples:
            # The skeleton below says how to shape the call. This says when to
            # make it, in the words a person would use -- which is the half a
            # small model keeps getting wrong.
            out["example_usage"] = usage_example(op, document,
                                                 read_only=self.config.read_only)
        if include_example:
            out["example_call"] = {
                "op_id": op.op_id,
                "path_params": {p["name"]: f"<{p['name']}>" for p in op.path_params()},
                "query": {p["name"]: "<value>" for p in op.query_params()
                          if p.get("required")},
                "body": example_from_schema(body_summary) if body_summary else None,
            }
        return self._shrink_description(out, op, document, depth)

    def _shrink_description(self, out: Dict[str, Any], op, document: Dict[str, Any],
                            depth: int) -> Dict[str, Any]:
        """Fit a description into the cap while keeping it a description.

        This is the step that tells the model which parameters exist. Letting
        the generic truncation replace it with a text preview would leave the
        model to guess the payload -- exactly what the three-step flow exists
        to prevent. So degrade by detail, in the order that costs the model
        least: schema depth, then the response schemas, then the examples,
        then prose, then parameter detail, and only last the parameters
        themselves.

        Args:
            out: The description dict built by describe_api; mutated in
                place as detail is dropped.
            op: The Operation being described, re-read to rebuild parameters
                at a shallower depth.
            document: The OpenAPI document the operation came from, used to
                resolve $refs.
            depth: The schema depth already used, the starting point for
                stepping down.

        Returns:
            The same dict once it fits, carrying "omitted" (keys removed),
            "schema_depth", "parameter_format" or "more_query_parameters"
            as applicable. If nothing else works, a minimal dict of op_id,
            method, path, parameter names and a "note".
        """
        cap = self.config.max_response_chars

        def size(candidate: Dict[str, Any]) -> int:
            """Return the on-the-wire length of a candidate result."""
            return wire_len(candidate)

        def done() -> bool:
            """Report whether the description now fits the cap."""
            return size(out) <= cap

        if done():
            return out

        body_schema = body_schema_of(op.request_body, document)
        for shallower in range(depth - 1, 0, -1):
            if body_schema:
                out["request_body"] = summarize_schema(body_schema, document,
                                                       shallower)
            out["path_parameters"] = [describe_parameter(p, document, 1)
                                      for p in op.path_params()]
            out["query_parameters"] = [describe_parameter(p, document, 1)
                                       for p in op.query_params()]
            out["schema_depth"] = shallower
            if done():
                return out

        # 버리는 순서가 곧 중요도 순서다. 응답 스키마는 나중에 다시 물어보면
        # 되지만, 요청 본문 예시를 잃으면 모델이 페이로드를 지어낸다. 그래서
        # 응답부터 버리고 example_call 을 가장 끝까지 들고 간다.
        for key in ("responses", "example_usage", "example_call"):
            if key in out:
                del out[key]
                out.setdefault("omitted", []).append(key)
                if done():
                    return out

        # One line per parameter. An operation like GET /vcenter/vm has a dozen
        # filters: the nested form does not fit, a list of bare names is not
        # actionable, and this middle form -- name, type, and enum values -- is
        # exactly what the model needs to build the call.
        out["path_parameters"] = [compact_parameter(p, document)
                                  for p in op.path_params()]
        out["query_parameters"] = [compact_parameter(p, document)
                                   for p in op.query_params()]
        out["parameter_format"] = "name (in, type[, required]) one of: values"
        if done():
            return out

        for key in ("description", "request_body", "summary"):
            if key in out:
                del out[key]
                out.setdefault("omitted", []).append(key)
                if done():
                    return out

        for keep in (12, 8, 5, 3, 2, 1):
            if len(out.get("query_parameters", [])) > keep:
                out["more_query_parameters"] = (
                    len(out["query_parameters"]) - keep)
                out["query_parameters"] = out["query_parameters"][:keep]
                if done():
                    return out

        # Parameters are the one thing worth keeping if nothing else fits.
        def name_of(param: Any) -> str:
            """Return a parameter's name, whether it is a string or a dict."""
            return param if isinstance(param, str) else param.get("name", "?")

        essential = {
            "op_id": out["op_id"],
            "method": out["method"],
            "path": out["path"],
            "path_parameters": [name_of(p) for p in out.get("path_parameters", [])],
            "query_parameters": [name_of(p) for p in out.get("query_parameters", [])],
            "note": ("Schema too large for one response. Parameter names only; "
                     "raise VC_MAX_RESPONSE_CHARS for their types."),
        }
        if out.get("mutating"):
            essential["mutating"] = True
        return essential

    # ------------------------------------------------------------------ 4/5

    async def _await_approval(self, prepared) -> Optional[Dict[str, Any]]:
        """None means go ahead; a dict is the refusal to return to the model.

        Read requests and an unconfigured broker are waved through; every
        other method blocks on an operator decision.

        Args:
            prepared: The prepared request awaiting approval; its method,
                url and describe() are shown to the operator.

        Returns:
            None when the call may proceed, otherwise a dict with "error"
            ("denied_by_operator", "approval_timeout" or
            "approval_unavailable"), "detail", "request", and "request_id"
            for the first two.
        """
        if self.approvals is None:
            return None
        if prepared.method.upper() in ("GET", "HEAD", "OPTIONS"):
            return None

        decision = await self.approvals.wait_for(
            summary=f"{prepared.method.upper()} {prepared.url}",
            detail=prepared.describe(),
        )
        if decision.outcome == APPROVED:
            return None
        if decision.outcome == DENIED:
            return {"error": "denied_by_operator",
                    "detail": "An operator declined this change on the server.",
                    "request": prepared.describe(),
                    "request_id": decision.request_id}
        if decision.outcome == TIMEOUT:
            return {"error": "approval_timeout",
                    "detail": (f"No operator decision within "
                               f"{self.approvals.timeout:.0f}s, so nothing was "
                               f"changed. Ask the user to have an operator "
                               f"approve request {decision.request_id} on the "
                               f"MCP host, then try again."),
                    "request": prepared.describe(),
                    "request_id": decision.request_id}
        return {"error": "approval_unavailable",
                "detail": ("Writes require operator approval and the approval "
                           "channel is not working, so the call was refused: "
                           + decision.detail),
                "request": prepared.describe()}

    async def invoke_api(
        self,
        op_id: str,
        path_params: Any = None,
        query: Any = None,
        body: Any = None,
        confirm: bool = False,
        strict: bool = True,
        select: str = "",
        budget: Optional[int] = None,
        sort: str = "",
        top: int = 0,
        limit: int = 0,
    ) -> Dict[str, Any]:
        """Call one operation by op_id and shape the response for the model.

        Arguments are parsed, checked against the write policy, optionally
        sent for operator approval, then sent; the payload is redacted,
        enriched, sorted, cut and shrunk to fit the response cap.

        Args:
            op_id: The operation to invoke.
            path_params: Values for the path placeholders, as a dict or a
                JSON string.
            query: Query filters, as a dict or a JSON string.
            body: Request body, as a dict/list or a JSON string.
            confirm: Must be True for a mutating call when the policy
                requires confirmation.
            strict: When True, reject arguments the spec does not declare.
            select: Comma-separated field names to project; "" keeps every
                field but drops columns that are empty throughout.
            budget: Character budget for the result; defaults to
                config.max_response_chars.
            sort: Field to order rows by before cutting. An unresolvable
                field leaves rows unsorted and disables `top`.
            top: Keep only the first N rows after sorting; 0 means no cut.
            limit: Fallback row cap used when `top` is not set.

        Returns:
            Dict with "request", "status", "ok" and "data", plus "showing",
            "sort_not_applied", "note", "truncated" and "hint" as they
            apply. On failure, one of {"error": "invalid_arguments" |
            "blocked_by_policy" | "request_failed" | unknown-operation, ...}
            with "detail" and sometimes "hint"/"did_you_mean", or the
            refusal dict from _await_approval.
        """
        try:
            path_params = parse_json_arg("path_params", path_params)
            query = parse_json_arg("query", query)
            body = parse_json_arg("body", body)
        except ArgumentError as exc:
            return bad_argument(exc, path_params, query, body)
        op = self.index.get(op_id)
        if op is None:
            suggestions = [o.brief() for o, _ in self.index.search(op_id, limit=5)]
            return {"error": f"unknown operation '{op_id}'",
                    "did_you_mean": suggestions}
        try:
            self.policy.check(op, confirmed=bool(confirm))
            prepared = build_request(
                op, self.config.base_url,
                path_params=path_params, query=query, body=body, strict=strict,
                document=self.index.specs.get(op.spec_name),
            )
        except PolicyError as exc:
            return {"error": "blocked_by_policy", "detail": str(exc)}
        except ValidationError as exc:
            bad = {"error": "invalid_arguments", "detail": str(exc)}
            # lean 도구 묶음(MCP_LEAN_TOOLS)에는 ops_describe_api 가 없다. 이름을 대면 모델이 없는 도구를
            # 부르러 간다(QA #66 E5g).
            # The lean set (MCP_LEAN_TOOLS) removes ops_describe_api; naming it sends the model after a tool
            # that is not there (QA #66 E5g).
            if not self.config.lean_tools:
                bad["hint"] = f"Run ops_describe_api(op_id='{op.op_id}')."
            return bad

        refusal = await self._await_approval(prepared)
        if refusal is not None:
            return refusal

        log.info("invoke %s", prepared.describe())
        try:
            status, payload, headers = await self.client.send(prepared)
        except Exception as exc:  # noqa: BLE001 - reported back to the model
            return {"error": "request_failed", "detail": f"{type(exc).__name__}: {exc}",
                    "request": prepared.describe()}

        payload = redact(payload)
        # Operations 의 중첩 응답({"resourceList": [...]} 등)을 먼저 평평한
        # 레코드로 편다. 이걸 해 두지 않으면 아래 select/sort/compact 가 값을
        # 찾지 못한다(이름이 resourceKey.name 안에 있기 때문). Operations 모양이
        # 아니면 그대로 통과하므로 다른 엔드포인트에는 영향이 없다.
        payload = flatten_operations(payload)
        # Derive, order, then cut. Doing this before the response is trimmed is
        # the whole point: "the five largest" must be chosen from all the rows,
        # not from the ones that happened to fit.
        payload = enrich_rows(payload)
        if self.config.readable_units:
            payload = readable_rows(payload)
        # 정렬을 못 했는데 상위 몇 개만 잘라 보내면, 아무 스무 줄이 "가장 큰
        # 스무 개" 가 된다. 실환경에서 모델이 sort=used_space_GB 로 부른 것을
        # REST 목록이 조용히 무시하고 top 20 을 그대로 잘라 보냈다.
        sort_note = ""
        if sort:
            usable, columns = resolve_sort_key(payload, sort)
            if usable:
                payload = sort_rows(payload, usable)
            else:
                sort_note = (f"Could not order by {sort!r}: this collection has "
                             f"no such field. Fields: {', '.join(columns[:8])}. "
                             "The rows below are in inventory order, so do not "
                             "call them the top or bottom of anything.")
                top = 0
        showing = ""
        if top and isinstance(payload, list):
            payload = payload[:max(1, int(top))]
        elif limit and isinstance(payload, list) and len(payload) > limit:
            # `limit` 은 도구 설명에 "가져올 최대 행 수" 라고 적어 두고도 검색 후보
            # 개수에만 쓰이고 있었다. 모델은 매번 limit=20 을 보냈고 응답은 그와
            # 무관하게 커졌다. 자르되, 몇 개 중 몇 개인지는 말해 준다.
            showing = f"{limit} of {len(payload)}"
            payload = payload[:limit]
        missing: List[str] = []
        available: List[str] = []
        if select:
            missing = unmatched_fields(payload, select)
            if missing:
                # Say what the fields are actually called. Without this the
                # model only learns that its guess produced nothing, and its
                # next move is another round trip it may not be able to afford.
                sample = payload[0] if isinstance(payload, list) and payload \
                    else payload
                if isinstance(sample, dict):
                    available = list(sample)[:12]
            payload = project(payload, select)
        else:
            # 콕 집어 고른 열이 아니라면, 이 환경에서 한 번도 채워지지 않는
            # 열은 빼고 준다.
            payload = drop_empty_columns(payload)
        if self.config.compact_lists:
            payload = compact_rows(payload)

        def assemble(data: Any, was_truncated: bool) -> Dict[str, Any]:
            """Wrap the (possibly shrunken) rows in the final result dict."""
            out: Dict[str, Any] = {
                "request": prepared.describe(),
                "status": status,
                "ok": 200 <= status < 300,
                "data": data,
            }
            if showing:
                out["showing"] = showing
                # limit 으로 먼저 자르고(15 of 99) 크기로 또 줄이면(5 of 15), 크기
                # 단계의 안내가 15 를 전체로 적었다. VM 99대가 "15대 중 5대" 로
                # 읽혔다(2026-10-08 시험지 채점). 전체는 limit 전의 수로 고친다.
                if isinstance(data, dict) and data.get("_truncated"):
                    total = showing.split(" of ")[-1]
                    kept = len(data.get("rows") or data.get("items") or [])
                    data = dict(data, _total_items=int(total) if total.isdigit() else total,
                                _note=(f"showing {kept} of {total} rows. Tell the user the "
                                       "total and show these rows; offer to narrow by "
                                       "name, kind, severity or period."))
                    out["data"] = data
            if sort_note:
                out["sort_not_applied"] = sort_note
            if missing:
                # Say it in a way that closes the loop. Reporting the miss as
                # a bare fact ("select_ignored") reads as a failure, and the
                # model spends another turn retrying a call whose data it is
                # already holding.
                out["note"] = (
                    "select matched no fields, so every field is included "
                    "instead -- answer from this data, do not call again. "
                    "Field names are: " + ", ".join(available)
                    if available else
                    "select matched no fields; every field is included instead."
                )
            if was_truncated:
                out["truncated"] = True
            if status >= 400:
                out["hint"] = _error_hint(status)
            return out

        return self._fit(payload, assemble, budget)

    # ------------------------------------------------------------------ 5/5
    async def server_info(self) -> Dict[str, Any]:
        """Report build, spec index, limits, policy and target health.

        Returns:
            Dict with "build" (source fingerprint), "spec_index" stats,
            "limits" (max_response_chars, compact_lists), "policy"
            (read_only, require_confirm, allow_paths, deny_paths) and
            "target" (the client health probe). The per-spec breakdown is
            dropped if the result would exceed the response cap.
        """
        info: Dict[str, Any] = {
            # 서버가 실제로 적재한 소스의 지문. 배포가 됐는지 여기서 확인한다.
            "build": source_hash(),
            "spec_index": self.index.stats(),
            "limits": {
                # 게이트에서 응답이 크다고 걸릴 때 제일 먼저 볼 값이다.
                # 플랫폼이 잘라내는 지점은 3KB 부근이므로 2800 이 맞다.
                "max_response_chars": self.config.max_response_chars,
                "compact_lists": self.config.compact_lists,
            },
            "policy": {
                "read_only": self.config.read_only,
                "require_confirm": self.config.require_confirm,
                "allow_paths": self.config.allowed_path_patterns or ["*"],
                "deny_paths": self.config.denied_path_patterns or [],
            },
        }
        info["target"] = await self.client.health()
        cap = self.config.max_response_chars

        def size(candidate: Dict[str, Any]) -> int:
            """Return the on-the-wire length of a candidate result."""
            return wire_len(candidate)

        if size(info) > cap:
            info["spec_index"].pop("specs", None)
        return info

    # ------------------------------------------------- one-round-trip lookup
    def _collection_for_subresource(self, request: str):
        """A collection whose sub-resources the request names.

        "example-01의 VMware Tools 상태" carries no word for the collection
        itself, so the plain search picked whatever happened to score on
        "status" -- deployment size, ESX depot contents, local accounts. The
        sub-resource word is the only clue in the sentence, and the spec knows
        which collection it hangs off. Use that instead of guessing.

        Args:
            request: The user's sentence. Its words are expanded by
                _search_terms and matched against the tail segments of every
                '/{id}/...' GET path.

        Returns:
            The Operation for the parent collection endpoint (a GET with no
            path parameters) whose sub-resource words the request names, or
            None when nothing matches. A collection whose own leaf name
            appears in the sentence scores two extra points; ties are broken
            towards the shorter path.
        """
        terms = self._search_terms(request)
        if not terms:
            return None

        by_path = {}
        for op in self.index.operations.values():
            if (op.method == "get" and "{" not in op.full_path
                    and not op.path_params()):
                by_path.setdefault(op.full_path, op)

        best_collection, best_op, best_score = None, None, 0
        for op in self.index.operations.values():
            if op.method != "get":
                continue
            m = re.match(r"^(?P<base>.+?)/\{[^}]+\}/(?P<rest>.+)$", op.full_path)
            if not m:
                continue
            tail = [seg for seg in m.group("rest").split("/")
                    if seg and not seg.startswith("{")]
            if not tail:
                continue
            words = [w for seg in tail
                     for w in seg.replace("-", " ").replace("_", " ").split()]
            score = sum(1 for w in words if w.lower() in terms)
            if not score:
                continue
            collection = by_path.get(m.group("base"))
            if collection is None:
                continue

            # 컬렉션 자신의 이름이 문장에 있으면 훨씬 강한 신호다.
            # /storage/policies/{policy}/vm 도 'vm' 으로 1점을 받는다. 그 vm 은
            # "이 정책을 쓰는 VM들" 이라는 뜻이지 우리가 찾는 대상이 아니다.
            # /vcenter/vm 은 이름 자체가 vm 이므로 여기서 갈린다.
            if singular(collection.leaf) in terms or collection.leaf in terms:
                score += 2

            better = (score > best_score
                      or (score == best_score and best_op is not None
                          and len(op.full_path) < len(best_op.full_path)))
            if better:
                best_collection, best_op, best_score = collection, op, score
        return best_collection

    def _detail_operation(self, collection):
        """The '/{id}' sibling of a collection endpoint, if the spec has one.

        Args:
            collection: The collection Operation whose detail endpoint is
                wanted.

        Returns:
            The shortest GET whose path is the collection path plus exactly
            one identifier segment, or None if the spec has no such
            endpoint.
        """
        prefix = collection.full_path.rstrip("/") + "/{"
        best = None
        for op in self.index.operations.values():
            if op.method != "get" or not op.full_path.startswith(prefix):
                continue
            remainder = op.full_path[len(collection.full_path):]
            # exactly one more segment, and that segment is the identifier
            if remainder.count("/") == 1 and remainder.endswith("}"):
                if best is None or len(op.full_path) < len(best.full_path):
                    best = op
        return best

    def _subresource_operation(self, collection, request: str):
        """A '/{id}/...' endpoint the request actually asked for.

        "example-01의 VMware Tools 상태" resolves the name to an id and then
        wants /vm/{vm}/tools, not /vm/{vm}. _detail_operation only ever returns
        the bare object, so every question about a sub-resource of a named
        object came back as the object summary.

        Asking about several aspects at once is different. "power state,
        memory, CPU count, VMware Tools status" matches four sub-resources;
        answering with any one of them is worse than the object detail, which
        already carries most of what was asked. So: one area, take it. Several,
        fall back to the detail endpoint.

        Args:
            collection: The collection whose '/{id}/...' children are
                searched. None returns None.
            request: The user's sentence, expanded by _search_terms.

        Returns:
            The Operation for the sub-resource the sentence asked for, or
            None when the request names nothing, names more than one area,
            or the collection has no matching child. Candidates need exactly
            one identifier segment, since a second one could not be filled
            in.
        """
        if not request or collection is None:
            return None
        terms = self._search_terms(request)
        if not terms:
            return None
        prefix = collection.full_path.rstrip("/") + "/{"
        best, best_score = None, 0
        areas = set()
        exact: List[Any] = []
        for op in self.index.operations.values():
            if op.method != "get" or not op.full_path.startswith(prefix):
                continue
            segments = [s for s in op.full_path[len(collection.full_path):]
                        .strip("/").split("/") if s]
            # the identifier plus at least one more segment, and no second
            # identifier we would have no way to fill in
            if len(segments) < 2 or sum(s.startswith("{") for s in segments) != 1:
                continue
            words = [w for s in segments if not s.startswith("{")
                     for w in s.replace("-", " ").replace("_", " ").split()]
            if not words:
                continue
            score = sum(1 for w in words if w.lower() in terms)
            if not score:
                continue
            areas.add(words[0].lower())
            # 꼬리가 한 마디이고 그 한 마디가 문장이 부른 말 그대로인 경우.
            # "전원 상태만 알려줘" 의 /vm/{vm}/power 가 여기 해당한다. 같은
            # 단어가 더 깊은 경로에도 나타나면 영역이 둘로 갈려 상세로 물러나
            # 버리는데, 사용자가 부른 것은 이 한 마디짜리 쪽이다.
            if len(words) == 1 and words[0].lower() in terms:
                exact.append(op)
            if (score > best_score
                    or (score == best_score and best is not None
                        and len(op.full_path) < len(best.full_path))):
                best, best_score = op, score
        if len(exact) == 1:
            return exact[0]
        if len(areas) > 1:
            return None
        return best

    # Words a person uses for a sub-resource, and what the path calls it.
    # 자연어의 객체 종류 → Operations resourceKind 필터.
    # "가상 머신 목록"처럼 종류만 묻는 질문에 /api/resources 는 전체(수천 개)를
    # 준다. 여기서 종류를 잡아 resourceKind 를 자동으로 붙이면 그 종류만 나온다.
    # resourceKind 키는 vSphere 어댑터 기준. 환경에 맞게 회귀로 조정한다.
    _RESOURCE_KINDS = {
        "vm": "VirtualMachine", "가상머신": "VirtualMachine",
        "virtual machine": "VirtualMachine", "virtualmachine": "VirtualMachine",
        "브이엠": "VirtualMachine", "인스턴스": "VirtualMachine",
        "가상시스템": "VirtualMachine", "가상 서버": "VirtualMachine", "게스트": "VirtualMachine",
        "host": "HostSystem", "호스트": "HostSystem", "esxi": "HostSystem",
        "물리 서버": "HostSystem", "물리서버": "HostSystem", "하이퍼바이저": "HostSystem",
        "hypervisor": "HostSystem",
        "hostsystem": "HostSystem", "에server": "HostSystem",
        "datastore": "Datastore", "데이터스토어": "Datastore",
        "데이터스토": "Datastore", "스토리지": "Datastore",
        "cluster": "ClusterComputeResource", "클러스터": "ClusterComputeResource",
        "datacenter": "Datacenter", "데이터센터": "Datacenter", "dc": "Datacenter",
        "resource pool": "ResourcePool", "리소스풀": "ResourcePool",
        "resourcepool": "ResourcePool",
        "network": "DistributedVirtualPortgroup", "네트워크": "DistributedVirtualPortgroup",
        "포트그룹": "DistributedVirtualPortgroup",
    }
    # 종류 낱말은 긴 것부터 매칭(예: "resource pool"이 "pool"보다 먼저).
    # Kind words are tried longest first ("resource pool" before "pool").
    # 영문 종류 낱말은 앞뒤가 영문자·숫자·`_`·`-`·`.` 에 붙지 않고 서 있을 때만 인정한다(한글 종류 낱말과 그 뒤 조사 "VM별"·"VM들"·
    # "호스트의" 는 그대로). 부분 문자열로 찾던 때 "VMkernel"·"vMotion"·"vmk0"·"VMware" 의 "vm" 이 VM, "hostd"·"hostname" 의 "host"
    # 가 호스트, "DCUI"·"dc01" 의 "dc" 가 데이터센터, 이름 조각 "esxi-01" 이 호스트가 되어, 지표 경로가 이름이 겹친 다른 종류의
    # 객체(VM esx08-holodeck-911)를 골라 그 숫자를 "esx08 CPU 사용률" 로 냈다(#638, 리뷰 636-3).
    # An English kind word counts only standing free of letters, digits, `_`, `-` and `.` (a Korean kind word, and
    # the particle after "VM별"/"VM들"/"호스트의", as before). Matched as substrings, the "vm" in "VMkernel",
    # "vMotion", "vmk0" and "VMware" was a VM, "host" in "hostd"/"hostname" a host, "dc" in "DCUI"/"dc01" a
    # datacenter and the name piece "esxi-01" a host -- and the metric path then picked another kind's object
    # sharing the name (VM esx08-holodeck-911) and printed its numbers as "esx08 CPU usage" (#638, review 636-3).
    # 영문 복수형("VMs 목록", "hosts", ops_top_n 의 kind="Datastores")은 이 경로에서 종류다 -- 목록·순위·필터가 이 판정에 기대고,
    # 부분 문자열 시절에도 종류였다. 낱말을 사전에 더하지 않고 영문 낱말 끝의 "s" 하나를 받는다. _stated_kind 는 받지 않는다(애매).
    # English plurals ("VMs 목록", "hosts", ops_top_n's kind="Datastores") are a kind on this path: lists, rankings
    # and filters lean on it and substrings always matched them. One trailing "s" is accepted rather than adding
    # dictionary words; _stated_kind does not accept it (ambiguous there).
    # 경계의 점·줄표는 이름 안에서만 막는다(리뷰 650-3): 점·줄표 앞뒤가 이름 글자로 이어질 때 -- 앞은 "숫자-"·"글자.",
    # 뒤는 "-숫자"·".글자". "List all VMs."·"Show hosts." 의 문장 끝 마침표와 "per-VM"·"VM-level"·"multi-VM"·"sub-cluster" 의
    # 합성어 줄표는 main 처럼 종류다 -- 점·줄표를 통째로 막았더니 이 문장들이 종류를 잃고 no_match 가 됐다. "esxi-01"(뒤 -숫자),
    # "esx10-datastore-bay8"(앞 숫자-), "bvx-testvm01"(앞 글자)은 여전히 종류가 아니다.
    # A dot or hyphen at the edge blocks only inside a name (review 650-3): "digit-" or "letter." before, "-digit" or
    # ".letter" after. The sentence-final dot of "List all VMs." / "Show hosts." and the compound hyphen of "per-VM",
    # "VM-level", "multi-VM", "sub-cluster" keep the kind as on main -- blocking every dot and hyphen made them no_match.
    # "esxi-01" (-digit after), "esx10-datastore-bay8" (digit- before) and "bvx-testvm01" (a letter before) stay non-kinds.
    _KIND_BEFORE = r"(?<![a-z0-9_])(?<![a-z0-9]\.)(?<![0-9]-)"
    _KIND_AFTER = r"(?![a-z0-9_])(?!\.[a-z0-9])(?!-[0-9])"
    _RESOURCE_KIND_MATCH = None  # 최초 사용 시 채운다 / filled on first use: [(word, kind, singular_re, plural_re)]

    # 종류 목록(이름·health·state·status)이 보여 줄 수 없는 것. 종류 낱말만
    # 보고 목록을 내던 시절에 "VCF 인스턴스와 도메인별 버전" 이 VM 목록으로,
    # "vSAN 클러스터별 사용률과 Resync" 가 클러스터 목록으로 나갔다
    # (2026-10-07~08) -- 묻는 값이 하나도 없는 표가 정상 답처럼 보였다.
    # 영문 짧은 낱말은 낱말 경계로 본다(ip 가 equipment 에 걸리지 않게).
    _UNLISTABLE_WORDS = (
        "사용률", "사용량", "용량", "capacity", "usage", "버전", "version", "빌드",
        "build", "설정", "구성", "config", "정책", "policy", "원인", "이유", "why",
        "진행", "지연", "latency", "성능", "performance", "온도", "라이선스",
        "license", "인증서", "certificate", "만료", "백업", "backup", "스냅샷",
        "snapshot", "패치", "patch", "펌웨어", "firmware", "드라이버", "driver",
        "resync", "동기화", "전원", "꺼진", "켜진", "power", "ip", "주소",
        "address", "drs", "vmotion", "마이그레이션", "migration", "비용", "cost",
        "예측", "forecast", "남은", "잔여", "여유", "부족", "tools", "툴즈",
        "운영체제", "게스트",
        # 시험지 Q7 "호스트 1대를 유지보수 모드로 넣으면 데이터 이동량과 소요
        # 시간" 이 호스트 목록으로 나갔다(2026-10-08).
        "유지보수", "maintenance", "이동량", "소요")

    def _asked_attribute(self, request: str) -> Optional[str]:
        """목록이 보여 줄 수 없는 값을 묻는다면 그 낱말, 아니면 None."""
        low = request.lower()
        for w in self._UNLISTABLE_WORDS:
            if w.isascii():
                if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", low):
                    return w
            elif w in low:
                return w
        return None

    # ------------------------------------------------- attribute catalog (3번)
    # 종류 낱말 -> (adapterKind, resourceKind, 한국어 이름). 긴 말부터 맞춘다.
    # _RESOURCE_KINDS 와 따로 둔다 -- 그쪽 "인스턴스" 는 VM 이지만 여기서는
    # "vcf 인스턴스" 처럼 더 긴 말이 먼저 걸리게 한다.
    _CATALOG_KINDS = {
        "VirtualMachine": ("VMWARE", "가상 머신"), "HostSystem": ("VMWARE", "호스트"),
        "ClusterComputeResource": ("VMWARE", "클러스터"), "Datastore": ("VMWARE", "데이터스토어"),
        "Datacenter": ("VMWARE", "데이터센터"), "VMwareAdapter Instance": ("VMWARE", "vCenter"),
        "VirtualSANDCCluster": ("VirtualAndPhysicalSANAdapter", "vSAN 클러스터"),
        "VCFDomain": ("VcfAdapter", "VCF 도메인"), "VcfAdapterInstance": ("VcfAdapter", "VCF 인스턴스"),
        "ManagementCluster": ("NSXTAdapter", "NSX Manager"),
    }
    _CATALOG_KIND_WORDS = {
        "vsan 클러스터": "VirtualSANDCCluster", "vsan cluster": "VirtualSANDCCluster",
        "vcf 인스턴스": "VcfAdapterInstance", "vcf instance": "VcfAdapterInstance",
        "vcf 도메인": "VCFDomain", "도메인": "VCFDomain", "domain": "VCFDomain",
        "nsx 매니저": "ManagementCluster", "nsx manager": "ManagementCluster",
        "vcenter": "VMwareAdapter Instance", "브이센터": "VMwareAdapter Instance",
        "가상 머신": "VirtualMachine", "가상머신": "VirtualMachine", "가상 시스템": "VirtualMachine",
        "가상시스템": "VirtualMachine", "vm": "VirtualMachine",
        "esxi": "HostSystem", "호스트": "HostSystem", "host": "HostSystem",
        "클러스터": "ClusterComputeResource", "cluster": "ClusterComputeResource",
        "데이터스토어": "Datastore", "datastore": "Datastore",
        "데이터센터": "Datacenter", "datacenter": "Datacenter",
    }

    def _catalog_kind(self, request: str) -> Optional[str]:
        """질문 속 종류 낱말 -> 카탈로그 종류. 영어는 낱말 경계로 본다."""
        low = request.lower()
        for word in sorted(self._CATALOG_KIND_WORDS, key=len, reverse=True):
            if word.isascii():
                if re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", low):
                    return self._CATALOG_KIND_WORDS[word]
            elif word in low:
                return self._CATALOG_KIND_WORDS[word]
        return None

    async def _catalog_for(self, kind: str) -> List[Dict[str, str]]:
        """그 종류의 지표·속성 목록(화면 이름·단위). 처음 한 번 받아 둔다."""
        cache = self.__dict__.setdefault("_catalog_cache", {})
        if kind in cache:
            return cache[kind]
        adapter = self._CATALOG_KINDS[kind][0]
        attrs = []
        # invoke_api 를 쓰지 않는다: redact 가 "key" 필드를 가려 지표 식별자가
        # ***REDACTED*** 가 된다. 읽기 전용 GET 두 개라 정책 검사 대상도 아니다.
        for op_id, typ in (("getResourceTypeAttributesForAdapterType", "stat"),
                           ("getResourceTypePropertiesForAdapterType", "prop")):
            op = self.index.get(op_id)
            if op is None:
                continue
            try:
                prepared = build_request(op, self.config.base_url,
                                         path_params={"adapterKindKey": adapter,
                                                      "resourceKindKey": kind},
                                         document=self.index.specs.get(op.spec_name))
                _status, payload, _headers = await self.client.send(prepared)
            except Exception as exc:  # noqa: BLE001 - 카탈로그가 없으면 이 경로를 안 쓸 뿐
                log.warning("catalog %s/%s %s: %s", adapter, kind, op_id, exc)
                continue
            for a in (payload.get("resourceTypeAttributes") or []) if isinstance(payload, dict) else []:
                if a.get("key"):
                    attrs.append({"key": a["key"], "name": a.get("name") or "",
                                  "unit": a.get("unit") or "", "type": typ})
        if attrs:
            cache[kind] = attrs
        return attrs

    async def _catalog_query(self, request: str, kind: str, name: str = "",
                             budget: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """질문이 묻는 지표·속성을 카탈로그에서 찾아 읽고, 완성된 답(reply)을 만든다.

        Returns:
            답 dict, 맞는 항목이 없으면 "처리하지 못했다" dict, 값을 묻는 질문이
            아니면(목록 질문) None -- 그러면 부르는 쪽이 원래 경로로 간다.
        """
        attrs_all = await self._catalog_for(kind)
        if not attrs_all:
            return None
        security = any(w in request.lower() for w in ("보안", "security", "hardening"))
        attrs = [a for a in attrs_all if catalog.usable(a, security)]
        vocab = frozenset().union(*(catalog.tokens(a["name"]) for a in attrs))
        groups = catalog.query_groups(
            request, vocab,
            strip=[w for w, k in self._CATALOG_KIND_WORDS.items() if k == kind] + ([name] if name else []))
        picked, missing = catalog.match(attrs, groups)
        if missing == "":
            return None
        ko = self._CATALOG_KINDS[kind][1]
        if not picked:
            return self._cannot_answer(
                f"no {kind} attribute in the Operations catalog matches {missing!r}",
                f"{ko}의 Operations 지표·속성에서 '{missing}' 에 해당하는 항목을 찾지 못했습니다.")
        # 대상: 이름을 댔으면 그 객체, 아니면 그 종류 전부.
        listing = await self.invoke_api(
            "getResources", query=dict({"resourceKind": kind}, **({"name": [name]} if name else {})),
            limit=1000, budget=5_000_000)
        objs = {(r.get("id") or r.get("identifier")): r.get("name")
                for r in _as_records(listing.get("data"))
                if (r.get("id") or r.get("identifier")) and r.get("name")
                and (not name or str(r.get("name")).lower().split(".")[0] == name.lower().split(".")[0])}
        if not objs:
            return {"error": "not_found",
                    "detail": f"'{name or ko}' 에 해당하는 {kind} 를 찾지 못했습니다.",
                    "next_step": "이름을 확인해 달라고 안내."}
        # 이름이 맞아도 값이 빈 항목이 있다(호스트 "NTP Servers" 는 비고 "NTP
        # Server(s)" 에 값, VM "Network|IP Address" 는 비고 Guest OS IP 에 값).
        # 한 항목을 묻는 질문은 순위 3위까지 값이 있는 것을 찾는다.
        tries = ([[a] for a in catalog.ranked(attrs, groups)[:3]] if len(picked) == 1
                 else [picked])
        for cand in tries:
            values = await self._catalog_values(objs, cand)
            if any(v for row in values.values() for v in row.values()):
                return self._catalog_reply(ko, objs, cand, values, budget, request=request)
        tried = ", ".join(a["name"] for c in tries for a in c)
        return self._cannot_answer(
            f"matched {tried} but Operations holds no value for {kind}",
            f"{ko}의 해당 항목({tried}) Operations 수집값(collected values): 0건(no data).")

    async def _catalog_values(self, objs, picked) -> Dict[str, Dict[str, Any]]:
        """objs(id -> 이름)의 picked 항목 값. 속성은 한 번에, 지표는 키마다
        (지표 응답의 statKey.key 는 redact 에 가려 여러 키를 한 번에 못 묻는다)."""
        values: Dict[str, Dict[str, Any]] = {rid: {} for rid in objs}
        props = [a for a in picked if a["type"] == "prop"]
        if props:
            got = await self._latest_props(objs, [a["key"] for a in props])
            for rid, p in got.items():
                for a in props:
                    if a["key"] in p and rid in values and str(p[a["key"]]).strip():
                        values[rid][a["key"]] = p[a["key"]]
        latest_op = self.index.get("post_suite_api_api_resources_stats_latest_query")
        for a in (x for x in picked if x["type"] == "stat"):
            if latest_op is None:
                break
            ids = list(objs)
            for i in range(0, len(ids), 100):
                out = await self.invoke_api(latest_op.op_id, body={
                    "resourceId": ids[i:i + 100], "statKey": [a["key"]], "currentOnly": True},
                    budget=5_000_000)
                data = out.get("data")
                for v in (data.get("values") or []) if isinstance(data, dict) else []:
                    for st in (v.get("stat-list", {}).get("stat") or []):
                        nums = [x for x in (st.get("data") or []) if isinstance(x, (int, float))]
                        if nums and v.get("resourceId") in values:
                            values[v["resourceId"]][a["key"]] = round(nums[-1], 2)
        return values

    async def _kind_of(self, name: str) -> Optional[str]:
        """이름 -> 카탈로그 종류. 같은 이름이 여러 관점으로 등록되므로(호스트가
        HostSystem·TransportNode·vSAN 디스크...) 카탈로그 종류 중 앞선 것을 고른다."""
        if not name:
            return None
        out = await self.invoke_api("getResources", query={"name": [name]}, limit=100,
                                    budget=500000)
        # 이름 검색은 부분 일치라 "esx08" 에 VM "esx08-holodeck..." 도 걸린다.
        # 이름(점 앞)이 정확히 같은 것만 본다 -- 안 그러면 종류를 VM 으로 잘못 정했다.
        short = name.lower().split(".")[0]
        kinds = {r.get("kind") for r in _as_records(out.get("data"))
                 if str(r.get("name", "")).lower().split(".")[0] == short}
        return next((k for k in self._CATALOG_KINDS if k in kinds), None)

    async def _catalog_for_name(self, request: str, name: str,
                                budget: Optional[int]) -> Optional[Dict[str, Any]]:
        """이름을 댄 질문을 카탈로그로. 종류는 문장에서, 없으면 이름으로 찾는다."""
        kind = self._catalog_kind(request) or await self._kind_of(name)
        if kind is None:
            return None
        return await self._catalog_query(request, kind, name, budget)

    def _catalog_reply(self, ko, objs, picked, values, budget, request: str = "") -> Dict[str, Any]:
        """이름 + 고른 항목 열의 표를 완성된 답으로. 열 이름은 화면 이름의 마지막
        마디(영어) -- gemma 가 영어는 정확히 옮기고 한국어 낱말은 바꿔 적었다."""
        def col(a):
            # 마지막 마디가 한 낱말이면("Enabled") 무엇의 값인지 모르니 앞 마디도.
            parts = a["name"].split("|")
            label = " ".join(parts[-2:]) if len(catalog.tokens(parts[-1])) < 2 and len(parts) > 1 \
                else parts[-1]
            unit = a.get("unit") or ""
            return label + (f" ({unit})" if unit and not is_date(a) else "")

        def is_date(a):
            return "date" in a["name"].lower() or "time" in a["name"].lower() and a.get("unit") == "ms"

        def show(a, v):
            # 날짜 속성은 epoch 밀리초로 온다 -> KST 날짜.
            try:
                if is_date(a) and float(v) > 1e12:
                    return self._kst(int(float(v)))[:10]
            except (TypeError, ValueError):
                pass
            return v
        cols = [col(a) for a in picked]
        # "이름에 zzz 가 들어가는 호스트 CPU 상위 3개"(사용률 낱말 없음)는 순위 경로가 아니라 이 카탈로그 표로 와서 이름 조건이
        # 조용히 사라졌다(A 리뷰 #399 P2 1, #390 과 같은 모양). 여기서도 이름으로 거르고 적는다; 없으면 0 match.
        # A host "CPU top 3" without the usage word lands here, not in the ranking, and lost its name condition (A's
        # review on #399): filter and say so here too; nothing matching is 0 match.
        name_cond = scope.name_filter(request)
        cond_txt = ""
        if name_cond:
            kept_ids = scope.filter_names({rid: str(nm) for rid, nm in objs.items()}, name_cond)
            if not kept_ids:
                return {"status": "ok", "ok": True,
                        "reply": f"{ko} 중 {scope.filter_label(name_cond)} 0개입니다(0 match, 있는 {len(objs)}개 중). "
                                 "이름을 확인해 주세요.",
                        "used": {"attributes": [a["key"] for a in picked], "name_filter": list(name_cond)}}
            objs = {rid: nm for rid, nm in objs.items() if rid in kept_ids}
            cond_txt = f" 조건(Filter): {scope.filter_label(name_cond)}."
        rows = sorted(objs.items(), key=lambda x: str(x[1]))
        lines_all = [f"| {nm} | " + " | ".join(str(show(a, values[rid].get(a["key"], "-")))
                                               for a in picked) + " |"
                     for rid, nm in rows]
        # 값 종류가 몇 개 안 되는 속성(전원 상태 등)은 개수를 센다. "꺼진 VM 몇 대" 를
        # 표를 다 옮기지 않고도 답할 수 있게.
        counts = ""
        if len(rows) > 10 and len(picked) == 1 and picked[0]["type"] == "prop":
            vals = [str(values[rid].get(picked[0]["key"], "-")) for rid, _ in rows]
            kinds = sorted(set(vals), key=lambda v: -vals.count(v))
            if len(kinds) <= 6:
                # "-" 는 Operations 가 값을 안 가진 것이다. "Powered On 62개, - 23개" 가 상태가 세 가지로
                # 읽혔다(2026-10-19 A 12번).
                counts = ", ".join(f"{'값 없음(no value)' if v == '-' else v} {vals.count(v)}개" for v in kinds)
        source = "Operations 화면 이름: " + ", ".join(a["name"] for a in picked)
        cap = budget or self.config.max_response_chars

        def render(n):
            head = (f"{ko} {len(rows)}개의 {', '.join(cols)}입니다."
                    + (f" ({counts})" if counts else "")
                    + cond_txt
                    + (f" 표시 {n}개 / 전체 {len(rows)}개." if n < len(rows) else ""))
            table = ["| 이름 | " + " | ".join(cols) + " |",
                     "|" + "---|" * (len(cols) + 1)] + lines_all[:n]
            return {"status": "ok", "ok": True,
                    "reply": "\n".join([head, ""] + table + ["", source]),
                    "note": "카탈로그 검색으로 고른 항목. 화면 이름으로 Operations 와 대조할 수 있다.",
                    "used": {"attributes": [a["key"] for a in picked]}}
        n = len(lines_all)
        result = render(n)
        while n > 1 and wire_len(result) > cap:
            n = max(1, n - max(1, n // 4))
            result = render(n)
        if n < len(rows):
            result["reply"] = result["reply"].replace(f" 표시 {n}개 / 전체 {len(rows)}개.",
                                                      f" 표시 {n}개 / 전체 {len(rows)}개. " + paging.rest_note(n, len(rows)), 1)
        paging.remember(f"{ko} {', '.join(cols)}",
                        [dict({"이름": nm}, **{c: str(show(a, values[rid].get(a["key"], "-")))
                                              for c, a in zip(cols, picked)}) for rid, nm in rows],
                        n, self.config.paging)
        return result

    def _room_for_used(self, budget: Optional[int]) -> int:
        """invoke_api 가 크기를 맞춘 뒤 query() 가 used(경로 정보, 약 100자)와
        제안을 덧붙여 상한을 넘었다(VM 목록 1,053자, 2026-10-08 시험지 채점).
        그 자리를 미리 비워 둔 예산."""
        return (budget or self.config.max_response_chars) - 150

    @staticmethod
    def _cannot_answer(detail: str, reply: str, prefix: bool = True) -> Dict[str, Any]:
        """확신 없이 아무 목록이나 내보내는 대신 "처리하지 못했다" 고 말한다.
        no_match 와 같은 모양이라 Instructions 의 suggested_reply 규칙을 탄다."""
        # "처리하지 못했습니다(결과가 없는 것이 아닙니다)" 였을 때 gemma 가 "결과가
        # 없습니다" 로 부정을 뒤집어 옮겼다(2026-10-08 비밀번호 만료 질문) -- 사용자는
        # "만료 임박 계정 없음" 으로 읽는다. 모델이 옮길 문장에는 부정을 쓰지 않는다.
        return {"error": "no_match", "detail": detail,
                # prefix=False: 확인할 곳이 정해진 질문. 앞 문장이 붙으면 gemma 가 그 문장만 옮기고
                # 확인할 곳을 버렸다(2026-10-13 자동 대조 7번). 11번처럼 확인할 곳만 주면 그대로 옮겼다.
                "suggested_reply": ("이 서버가 아직 답하는 방법을 모르는 질문입니다(no route). " if prefix else "")
                + reply}

    @classmethod
    def _alert_read_failed(cls, out: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """알림 조회가 실패했으면 그 사실을 답으로. 아니면 None.

        실패 응답의 data 를 레코드로 읽으면 연결 실패가 "진행 중 알람 0건" 으로,
        HTTP 500 본문이 "알림 1건 | message | internal |" 로 나갔다(2026-10-14 QA).
        장애 중 Operations 가 대답하지 않을 때 "알람 0건" 은 가장 나쁜 답이다."""
        status = out.get("status")
        if not out.get("error") and out.get("ok", True) and not (isinstance(status, int) and status >= 400):
            return None
        why = out.get("detail") or out.get("error") or f"HTTP {status}"
        return cls._cannot_answer(
            f"alert query failed: {why}",
            f"Operations 알림 조회 실패(alert query failed): {str(why)[:120]}. "
            "확인할 곳(Where to check): Operations 연결과 계정(brcm-setup check).",
            prefix=False)

    _SUBRESOURCE_TERMS = {
        # vCenter 의 VM 하위 리소스(tools, cdrom, ethernet ...)는 Operations 에
        # 없다. Operations 의 하위 리소스는 객체마다 다르다: alert 의 notes,
        # resource 의 stats/properties/relationships, adapter 의 resources 등.
        # 정확한 매핑은 실제 질문으로 회귀 픽스처를 만들며 확정한다(LESSONS 참고).
        # 지금은 경로 단어와 철자가 다른 한국어만 최소로 둔다.
        "노트": "notes", "메모": "notes", "코멘트": "notes",
        "지표": "stats", "메트릭": "stats", "통계": "stats",
        "속성": "properties", "프로퍼티": "properties",
        "관계": "relationships", "관계도": "relationships",
        "증상": "symptoms", "기여증상": "contributingsymptoms",
        "리소스": "resources", "자식리소스": "resources",
        # 영어 후속 질문 중 경로 철자와 다른 것
        "note": "notes", "metric": "stats", "property": "properties",
        "relationship": "relationships",
    }

    @classmethod
    def _search_terms(cls, request: str) -> set:
        """Words from the request, plus the path words they stand for.

        Args:
            request: The user's sentence, in any of the languages
                _SUBRESOURCE_TERMS covers.

        Returns:
            A set of lowercase terms: the sentence's own words, the path
            words their spoken forms map to, "identity" for a guest-OS/IP
            phrasing, and the singular of every ASCII term.
        """
        lowered = request.lower()
        terms = {t for t in re.split(r"[^a-z0-9가-힣]+", lowered) if t}
        glued = re.sub(r"[^a-z0-9가-힣]+", "", lowered)
        for spoken, path_word in cls._SUBRESOURCE_TERMS.items():
            key = re.sub(r"[^a-z0-9가-힣]+", "", spoken)
            if not key:
                continue
            # 짧은 라틴 약어는 통째 단어로만 인정한다. "ip" 를 부분 문자열로
            # 찾으면 equipment, description 같은 데서 걸린다.
            if len(key) <= 3 and key.isascii():
                hit = key in terms
            else:
                hit = key in glued
            if hit:
                terms.add(path_word)
        # "게스트 OS", "IP" 처럼 따로 떨어져 나온 단어도 identity 로 본다.
        if terms & {"os", "ip"} and ("guest" in terms or "게스트" in terms):
            terms.add("identity")
        # 경로는 단수형이고 사람은 복수형으로 말한다. "show the disks" 가
        # /hardware/disk 에 닿으려면 여기서 붙여줘야 한다.
        terms |= {singular(t) for t in list(terms) if t.isascii()}
        return terms

    @staticmethod
    def _identifier_of(record: Dict[str, Any], collection) -> Optional[str]:
        """Pull the managed object id out of one summary record.

        vCenter names that field after the resource: a VM summary carries
        'vm', a host summary 'host'. Falling back to anything that looks like a
        moid keeps this working for the endpoints that break the convention.

        Args:
            record: One summary row from a collection listing.
            collection: The collection the row came from; its leaf name is
                the first key tried.

        Returns:
            The identifier string, or None when no key holds one and no
            value looks like a moid ("prefix-suffix"). The "name" key is
            never used as an identifier.
        """
        leaf = collection.leaf.replace("-", "_")
        for key in (leaf, leaf.rstrip("s"), "id", "value"):
            value = record.get(key)
            if isinstance(value, str) and value:
                return value
        for key, value in record.items():
            if key == "name" or not isinstance(value, str):
                continue
            if re.match(r"^[a-z]+-[0-9a-z]+$", value):
                return value
        return None

    async def _identifier_for(self, collection, name: str) -> Optional[str]:
        """컬렉션을 이름으로 걸러 식별자 하나를 얻는다.

        Filter a collection by object name and return that object's id.

        Args:
            collection: The collection Operation to list. It must accept a
                "names" or "filter.names" query filter.
            name: The object name to match, compared case-insensitively
                against each row's "name" field.

        Returns:
            The identifier of the single exactly-named row, or None when the
            collection has no name filter, the listing failed, or no row
            matches the name.
        """
        filters = {p["name"] for p in collection.query_params()}
        key = next((k for k in ("names", "filter.names") if k in filters), None)
        if key is None:
            return None
        listing = await self.invoke_api(collection.op_id, query={key: [name]},
                                        budget=LOOKUP_READ_BUDGET)
        if not listing.get("ok"):
            return None
        records = _as_records(listing.get("data"))
        wanted = name.strip().lower()
        exact = [r for r in records
                 if str(r.get("name", "")).strip().lower() == wanted]
        if not exact:
            return None
        return self._identifier_of(exact[0], collection)

    def _other_name_candidates(self, hits, chosen) -> List[Any]:
        """이름으로 찾아볼 만한 다른 컬렉션들. 순위 순서.

        마지막에 VM 컬렉션을 덧붙인다. vCenter 에서 이름으로 부르는 객체는
        대부분 VM 이고, 문장이 다른 컬렉션 이름을 함께 담고 있으면 검색이
        그쪽을 고르기 때문이다. 확인 비용은 이름으로 거른 목록 조회 한 번이라
        틀렸을 때도 싸다. 추측으로 답하지 않고 실제로 찾아본다.

        Other collections worth trying a name lookup against, best first.

        Args:
            hits: The ranked (operation, score) pairs from an index search.
            chosen: The collection already tried, skipped here. May be None.

        Returns:
            A list of at most two GET Operations that take no path
            parameters and accept a "names"/"filter.names" filter, followed
            by every FALLBACK_COLLECTIONS path not already listed.
        """
        name_filters = {"names", "filter.names"}
        seen = {chosen.full_path} if chosen is not None else set()
        out: List[Any] = []
        for op, _ in hits:
            if op.method != "get" or op.full_path in seen:
                continue
            if op.path_params():
                continue
            if not (name_filters & {p["name"] for p in op.query_params()}):
                continue
            seen.add(op.full_path)
            out.append(op)
            if len(out) == 2:
                break
        # 마지막 보루는 순위와 무관하게 항상 붙인다. 위에서 두 개를 다 쓰고
        # 잘라 버리면, 정작 답이 있는 곳을 못 보고 끝난다. 이 제품에서 "이름으로
        # 부르는 대상" 이 가장 많이 사는 컬렉션 경로를 여기에 적을 것.
        for path in FALLBACK_COLLECTIONS:
            if path in seen:
                continue
            op = next((o for o in self.index.operations.values()
                       if o.method == "get" and o.full_path == path
                       and not o.path_params()), None)
            if op is not None:
                out.append(op)
        return out

    async def _resolve_by_name(self, collection, name: str, select: str,
                               budget: int, request: str = "",
                               strict_name: bool = False) -> Optional[Dict[str, Any]]:
        """Filter the collection by name, then read that object's detail.

        Args:
            collection: The collection to filter. It must accept a "names"
                or "filter.names" query filter.
            name: The object name asked for; a row must carry exactly this
                name (case-insensitively) to be used.
            select: Comma-separated fields to project from the detail read.
            budget: Character budget for the detail read; the listing gets
                half of it, with a floor of 400.
            request: The original sentence, used to pick a sub-resource
                endpoint over the plain detail one.
            strict_name: When True, refuse rows that carry no name field
                instead of trusting the first one.

        Returns:
            None when the collection has no name filter, so the caller can
            fall back. Otherwise the detail result plus "used_detail"
            (op_id, path, identifier); the summary row with a "note" when
            there is no detail endpoint or no identifier; the failed listing
            as-is; or an error dict with "error" ("not_found" or
            "unverified_name"), "detail" and "next_step".
        """
        filters = {p["name"] for p in collection.query_params()}
        filter_key = next((k for k in ("names", "filter.names") if k in filters),
                          None)
        if filter_key is None:
            return None

        listing = await self.invoke_api(collection.op_id,
                                        query={filter_key: [name]},
                                        budget=max(400, budget // 2))
        if not listing.get("ok"):
            return listing

        data = listing.get("data")
        records: List[Dict[str, Any]] = []
        if isinstance(data, list):
            records = [r for r in data if isinstance(r, dict)]
        elif isinstance(data, dict):
            if data.get("_format") == "columns+rows":
                columns = data.get("columns") or []
                records = [dict(zip(columns, row)) for row in data.get("rows", [])]
            elif isinstance(data.get("items"), list):
                records = [r for r in data["items"] if isinstance(r, dict)]
            else:
                records = [data]

        if not records:
            return {"error": "not_found",
                    "detail": f"no object named {name!r} in {collection.full_path}",
                    "next_step": "List the collection to see the available names."}
        # 필터를 무시하는 엔드포인트가 있다. names=example-01 로 걸렀는데
        # 그 컬렉션의 항목들을 그대로 돌려주는 식이다. 그때 첫 줄을 집으면
        # 오류 없이 엉뚱한 객체의 데이터가 답으로 나간다. 서버 안내문에 "지난
        # 답변의 id 를 재사용하면 오류 없이 다른 객체의 데이터가 온다" 고 적어
        # 둔 바로 그 사고를, 정작 이쪽에서 내고 있었다.
        #
        # 물어본 이름과 같은 줄만 받는다. 이름 열이 아예 없는 컬렉션은 검증할
        # 방법이 없으므로 예전대로 첫 줄을 쓴다.
        wanted = name.strip().lower()
        exact = [r for r in records
                 if str(r.get("name", "")).strip().lower() == wanted]
        unverified = False
        if exact:
            records = exact[:1]
        elif any("name" in r for r in records):
            return {"error": "not_found",
                    "detail": (f"{collection.full_path} answered, but none of "
                               f"the rows is named {name!r}. The collection "
                               "either ignored the name filter or does not "
                               "hold this object."),
                    "next_step": "List the collection to see the available names."}
        elif strict_name:
            # 이름 열이 없어서 이 줄이 정말 그 객체인지 확인할 방법이 없다.
            # 다른 후보가 남아 있으면 확인 가능한 쪽을 먼저 본다. 오류 없이
            # 엉뚱한 객체를 답으로 내보내는 것이 가장 나쁜 결과다.
            return {"error": "unverified_name",
                    "detail": (f"{collection.full_path} returned rows with no "
                               f"name field, so there is no way to confirm the "
                               f"row is {name!r}."),
                    "next_step": "Try a collection whose rows carry a name."}
        else:
            records = records[:1]
            unverified = True

        identifier = self._identifier_of(records[0], collection)
        detail_op = (self._subresource_operation(collection, request)
                     or self._detail_operation(collection))
        if identifier is None or detail_op is None:
            summary_note = "summary only; no detail endpoint for this resource"
            if unverified:
                summary_note += (f"; the rows carry no name, so this could not "
                                 f"be confirmed to be {name!r}")
            return {"status": listing.get("status"), "ok": True,
                    "data": records[0], "note": summary_note}

        param = re.findall(r"\{([^}]+)\}", detail_op.full_path)[-1]
        # 확장 지점: 객체 하나를 물었을 때 원본을 그대로 흘려보내지 않고 사람이
        # 읽는 한 장으로 정리하고 싶다면 여기서 갈라낸다. vCenter 서버는
        # profile.py 를 두고 상세 + Tools + 게스트 정보를 한 번에 모은다.
        detail = await self.invoke_api(detail_op.op_id,
                                       path_params={param: identifier},
                                       select=select, budget=budget)
        detail.pop("request", None)
        detail["used_detail"] = {"op_id": detail_op.op_id,
                                 "path": detail_op.full_path,
                                 param: identifier}
        # 확장 지점: 어떤 하위 리소스는 조건이 맞아야만 값이 온다(예: vCenter 의
        # /guest/ 는 Tools 가 돌 때만). 빈손을 그대로 돌려주면 모델은 같은 인자로
        # 다시 부르고, 그 두 번째 호출에서 턴이 죽는다. 대신 같은 질문에 답이
        # 되는 다른 필드를 읽어 주거나, 왜 비었는지를 note 로 말할 것.
        return detail

    # ------------------------------------------------ one call, one answer
    # 자연어 지표 이름 -> Operations statKey. 실제 환경에서 뽑은 키 기준.
    # (VM/호스트의 statkeys 조회로 확인함) 환경마다 다를 수 있어 회귀로 조정.
    _STAT_KEYS = {
        # 2026-10-07: Operations 9.1.1 에서 cpu|usage_average 는 "(DEP) Usage"
        # (사용 중단 예정)로 표시되고 클러스터에는 아예 없다. 호스트에서 값이
        # 소수 둘째 자리까지 같은 Capacity Usage 로 옮겼다. VM 에는 Capacity
        # Usage 가 없어 _latency_key_for_kind 가 VM 이면 usage_average 로 되돌린다.
        "cpu 사용률": "cpu|capacity_usagepct_average",
        "cpu 사용량": "cpu|capacity_usagepct_average",
        "cpu usage": "cpu|capacity_usagepct_average",
        "씨피유 사용률": "cpu|capacity_usagepct_average",
        "cpu 부하": "cpu|capacity_usagepct_average", "cpu load": "cpu|capacity_usagepct_average",
        "cpu 점유": "cpu|capacity_usagepct_average", "cpu util": "cpu|capacity_usagepct_average",
        "cpu 사용": "cpu|capacity_usagepct_average", "프로세서 사용": "cpu|capacity_usagepct_average",
        "cpu 준비": "cpu|readyPct",
        # "ks-mgmt-cl01 에서 CPU 많이 쓰는 VM top 5" found no metric (ops_top_n no_metric, ops_query fell to the
        # catalog's CPU-in-Hz table, 2026-10-22 159) -- "CPU 많이 쓰는" is CPU usage, as "GPU 많이 쓰" is below.
        "cpu 많이 쓰": "cpu|capacity_usagepct_average", "cpu를 많이 쓰": "cpu|capacity_usagepct_average",
        "cpu 많이 사용": "cpu|capacity_usagepct_average", "cpu를 많이 사용": "cpu|capacity_usagepct_average",
        "cpu 가장 많이": "cpu|capacity_usagepct_average", "cpu를 가장 많이": "cpu|capacity_usagepct_average",
        "cpu 제일 많이": "cpu|capacity_usagepct_average", "cpu를 제일 많이": "cpu|capacity_usagepct_average",
        "cpu 많이 먹": "cpu|capacity_usagepct_average", "cpu를 많이 먹": "cpu|capacity_usagepct_average",
        "cpu 많이 잡아먹": "cpu|capacity_usagepct_average", "cpu를 많이 잡아먹": "cpu|capacity_usagepct_average",
        # GPU 는 호스트 지표(GPU|Compute Utilization, GPU|Memory Usage). 이 낱말이 없을 때
        # "esx08 GPU 사용률" 이 "사용률" 만 보고 호스트 CPU 사용률로, "GPU 메모리 사용률" 은
        # "메모리 사용률"(RAM)로 답했다 -- GPU 값인 것처럼(2026-10-13).
        "gpu 사용률": "gpu|utilization_average", "gpu 사용량": "gpu|utilization_average",
        # "GPU 제일 많이 쓰는 VM 10개" 가 지표를 못 찾아 GPU 와 상관없는 VM 목록으로 나갔다
        # (2026-10-14 표현 시험 P5b).
        "gpu 제일 많이": "gpu|utilization_average", "gpu 가장 많이": "gpu|utilization_average",
        "gpu를 제일 많이": "gpu|utilization_average", "gpu를 가장 많이": "gpu|utilization_average",
        "gpu 많이 쓰": "gpu|utilization_average",
        "gpu 이용률": "gpu|utilization_average",
        "gpu 부하": "gpu|utilization_average", "gpu usage": "gpu|utilization_average",
        "gpu util": "gpu|utilization_average",
        "gpu 메모리 사용": "gpu|mem.usage_average", "gpu memory usage": "gpu|mem.usage_average",
        "gpu mem usage": "gpu|mem.usage_average",
        # 호스트 GPU 그룹의 나머지 지표(2026-10-15 관리자 화면). 추이·순위(ops_get_metric,
        # ops_top_n)에서 쓴다. 좁은 낱말이 먼저 맞도록 "gpu 메모리 사용" 뒤에 둔다.
        "gpu 전력": "gpu|power.used_latest", "gpu power": "gpu|power.used_latest",
        "gpu 소비 전력": "gpu|power.used_latest",
        "gpu 총 메모리": "gpu|total_memory_average", "gpu total memory": "gpu|total_memory_average",
        "gpu 전체 메모리": "gpu|total_memory_average",
        "gpu 메모리 사용 용량": "gpu|mem.used_average", "gpu memory used": "gpu|mem.used_average",
        "gpu 수": "gpu|numberOfGPUs", "gpu 개수": "gpu|numberOfGPUs", "number of gpus": "gpu|numberOfGPUs",
        "vgpu vm 수": "gpu|numberOfVGpuConfiguredVms", "vgpu 구성 vm": "gpu|numberOfVGpuConfiguredVms",
        "number of vgpu": "gpu|numberOfVGpuConfiguredVms",
        "램 사용": "mem|usage_average", "ram 사용": "mem|usage_average",
        "ram usage": "mem|usage_average", "memory util": "mem|usage_average",
        "메모리 점유": "mem|usage_average", "mem 사용": "mem|usage_average",
        "스토리지 지연": "datastore:Aggregate of all instances|totalLatency_average",
        "storage latency": "datastore:Aggregate of all instances|totalLatency_average",
        "io 지연": "datastore:Aggregate of all instances|totalLatency_average",
        "i/o 지연": "datastore:Aggregate of all instances|totalLatency_average",
        "응답 지연": "datastore:Aggregate of all instances|totalLatency_average",
        "cpu ready": "cpu|readyPct", "cpu 레디": "cpu|readyPct",
        "레디": "cpu|readyPct", "ready": "cpu|readyPct",
        "cpu demand": "cpu|demandPct", "cpu 수요": "cpu|demandPct",
        "메모리 사용률": "mem|usage_average", "memory usage": "mem|usage_average",
        "메모리 사용량": "mem|usage_average", "mem usage": "mem|usage_average",
        "메모리": "mem|usage_average",
        # datastore latency 는 Datastore 리소스가 아니라 HostSystem 에 있다
        # (실환경 확인: Datastore 의 statKey 에는 latency 가 0개). "디스크
        # latency"(virtualDisk) 는 VM 용이고, 호스트에 그 키로 물으면 no_data.
        # 회귀 픽스처 3번이 no_data 로 실패해 분리했다.
        "datastore latency": "datastore:Aggregate of all instances|totalLatency_average",
        "datastore 지연": "datastore:Aggregate of all instances|totalLatency_average",
        "데이터스토어 latency": "datastore:Aggregate of all instances|totalLatency_average",
        "데이터스토어 지연": "datastore:Aggregate of all instances|totalLatency_average",
        "디스크 지연": "virtualDisk:Aggregate of all instances|totalLatency",
        "디스크 latency": "virtualDisk:Aggregate of all instances|totalLatency",
        "disk latency": "virtualDisk:Aggregate of all instances|totalLatency",
        # "latency" 한 낱말만 쓴 질문("esx08 의 Latency 가 10ms 초과")이
        # no_metric 으로 떨어졌다(2026-09-14). 낱말만으로는 호스트/VM 을 못
        # 가르므로 일단 호스트 키로 두고, _metric_query 가 대상의 종류를 안 뒤
        # VM 이면 virtualDisk 키로 바꾼다(_latency_key_for_kind).
        "latency": "datastore:Aggregate of all instances|totalLatency_average",
        "레이턴시": "datastore:Aggregate of all instances|totalLatency_average",
        "지연 시간": "datastore:Aggregate of all instances|totalLatency_average",
        "지연시간": "datastore:Aggregate of all instances|totalLatency_average",
        "디스크 읽기": "virtualDisk|read_average", "disk read": "virtualDisk|read_average",
        "디스크 쓰기": "virtualDisk|write_average", "disk write": "virtualDisk|write_average",
        # "sc-fill01 지난 7일 디스크 쓰기 지연 추이" 가 위의 "디스크 쓰기"(처리량)에 걸려 24.21 을 단위 없이 냈다 --
        # 같은 VM 의 느려짐 답은 쓰기 지연을 1.28 ms 라고 했다(#589, 159 11-13). 느려짐 표(slowdown.VM_KEYS)가 쓰는
        # 이름을 그대로 묻게 한다. 키는 랩 9.1.1 의 statkeys 에 있는 이름(slowdown.ALT_KEYS, #336).
        # "disk write latency trend" matched the shorter "디스크 쓰기" (throughput) and answered 24.21 with no unit,
        # while the slowdown table said 1.28 ms for the same VM (#589). The names of the slowdown table, as asked.
        "디스크 쓰기 지연": "virtualDisk:Aggregate of all instances|totalWriteLatency_average",
        "디스크 쓰기 latency": "virtualDisk:Aggregate of all instances|totalWriteLatency_average",
        "disk write latency": "virtualDisk:Aggregate of all instances|totalWriteLatency_average",
        "쓰기 지연": "virtualDisk:Aggregate of all instances|totalWriteLatency_average",
        "write latency": "virtualDisk:Aggregate of all instances|totalWriteLatency_average",
        "디스크 읽기 지연": "virtualDisk:Aggregate of all instances|totalReadLatency_average",
        "디스크 읽기 latency": "virtualDisk:Aggregate of all instances|totalReadLatency_average",
        "disk read latency": "virtualDisk:Aggregate of all instances|totalReadLatency_average",
        "읽기 지연": "virtualDisk:Aggregate of all instances|totalReadLatency_average",
        "read latency": "virtualDisk:Aggregate of all instances|totalReadLatency_average",
        "디스크 쓰기 iops": "virtualDisk:Aggregate of all instances|numberWriteAveraged_average",
        "disk write iops": "virtualDisk:Aggregate of all instances|numberWriteAveraged_average",
        "쓰기 iops": "virtualDisk:Aggregate of all instances|numberWriteAveraged_average",
        "디스크 읽기 iops": "virtualDisk:Aggregate of all instances|numberReadAveraged_average",
        "disk read iops": "virtualDisk:Aggregate of all instances|numberReadAveraged_average",
        "읽기 iops": "virtualDisk:Aggregate of all instances|numberReadAveraged_average",
        # 디스크 "사용량"은 datastore 의 diskspace 계열이다(위의 virtualDisk
        # 지연/처리량과 다른 지표). 실환경 statkeys 조회로 확인한 키.
        "디스크 사용량": "diskspace|used", "disk usage": "diskspace|used",
        "디스크 사용": "diskspace|used", "디스크 용량 사용": "diskspace|used",
        "diskspace": "diskspace|used", "스토리지 사용량": "diskspace|used",
        "저장 공간": "diskspace|used", "used space": "diskspace|used",
        "디스크 여유": "diskspace|freespace", "free space": "diskspace|freespace",
        "여유 공간": "diskspace|freespace", "남은 공간": "diskspace|freespace",
        "디스크 용량": "diskspace|capacity", "disk capacity": "diskspace|capacity",
        "전체 용량": "diskspace|capacity",
        "스냅샷 용량": "diskspace|snapshot", "snapshot space": "diskspace|snapshot",
        # "스냅샷이 차지하는 용량이 얼마야?"(데모 질문 43)가 처리 못함이었다(2026-10-13).
        "스냅샷이 차지": "diskspace|snapshot", "스냅샷 크기": "diskspace|snapshot",
        "스냅샷 공간": "diskspace|snapshot", "스냅샷이 쓰는": "diskspace|snapshot",
        "스냅샷 사용량": "diskspace|snapshot", "snapshot size": "diskspace|snapshot",
        "snapshot usage": "diskspace|snapshot",
        "프로비저닝": "diskspace|provisioned", "provisioned space": "diskspace|provisioned",
        "고아 디스크": "reclaimable|orphaned_disk|diskspace",
        "회수 가능": "reclaimable|orphaned_disk|diskspace",
        "orphaned disk": "reclaimable|orphaned_disk|diskspace",
        # ── Operations 가 이미 계산해 둔 용량 분석(예측) 지표 ──
        #   "언제 꽉 차나 / 얼마나 남았나"는 Operations 의 capacity analytics 가
        #   이미 산출해 둔다. 우리가 추세를 계산하지 않고 그 값을 가져온다.
        "소진까지": "OnlineCapacityAnalytics|diskspace|total|timeRemaining",
        "언제 꽉": "OnlineCapacityAnalytics|diskspace|total|timeRemaining",
        "남은 시간": "OnlineCapacityAnalytics|diskspace|total|timeRemaining",
        "time remaining": "OnlineCapacityAnalytics|diskspace|total|timeRemaining",
        "디스크 잔여 기간": "OnlineCapacityAnalytics|diskspace|total|timeRemaining",
        "남은 용량": "OnlineCapacityAnalytics|diskspace|total|capacityRemaining",
        "잔여 용량": "OnlineCapacityAnalytics|diskspace|total|capacityRemaining",
        "capacity remaining": "OnlineCapacityAnalytics|diskspace|total|capacityRemaining",
        "권장 크기": "OnlineCapacityAnalytics|diskspace|total|recommendedSize",
        "recommended size": "OnlineCapacityAnalytics|diskspace|total|recommendedSize",
        "cpu 잔여": "OnlineCapacityAnalytics|cpu|capacityRemaining",
        "cpu 남은 용량": "OnlineCapacityAnalytics|cpu|capacityRemaining",
        "메모리 잔여": "OnlineCapacityAnalytics|mem|capacityRemaining",
        "메모리 남은 용량": "OnlineCapacityAnalytics|mem|capacityRemaining",
        # ── 비용 ──
        "스토리지 비용": "cost|storageRate", "storage cost": "cost|storageRate",
        # ── 네트워크 ── "네트워크 사용량이 가장 많은 VM 5대" 가 키가 없어 종류 기본값(CPU 사용률)으로
        #   답했다(2026-10-19 A). net|usage_average 는 VM·호스트의 Network Usage Rate(KBps).
        "네트워크 사용량": "net|usage_average", "네트워크 사용": "net|usage_average",
        "네트워크 트래픽": "net|usage_average", "네트워크 처리량": "net|usage_average",
        "network usage": "net|usage_average", "network throughput": "net|usage_average",
        "network traffic": "net|usage_average", "트래픽": "net|usage_average",
        "대역폭": "net|usage_average", "bandwidth": "net|usage_average",
        "네트워크 수신": "net|received_average", "network received": "net|received_average",
        "네트워크 송신": "net|transmitted_average", "network transmitted": "net|transmitted_average",
    }
    _STAT_KEY_KEYS = None  # 최초 사용 시 채운다(긴 것부터)

    @staticmethod
    def _keep_asked_key(payload: Any, stat_key: str) -> None:
        """stats 응답에서 대상마다 물은 statKey 와 똑같은 시계열 하나만 남긴다(제자리).

        GPU 지표는 한 키로 물어도 같은 대상의 시계열이 두 개 왔다(2026-10-13 esx08
        gpu|utilization_average) -- 순위표에 esx08 이 두 번, 지표 답의 data 가 두 줄로
        나갔다. invoke_api 의 redact 가 statKey.key 를 가려서 어느 줄이 물은 키인지 못
        가를 때가 많다 -- 그때는 같은 대상의 **값이 똑같은** 시계열만 하나로 합친다. 값이
        다르면 어느 쪽이 맞는지 모르므로 고르지 않고 그대로 둔다.
        """
        values = payload.get("values") if isinstance(payload, dict) else None
        if not isinstance(values, list):
            return

        def key_of(s):
            k = s.get("statKey")
            return k.get("key") if isinstance(k, dict) else k

        seen = {}   # resourceId -> 이미 남긴 시계열의 (data, timestamps)
        for v in values:
            sl = v.get("stat-list") if isinstance(v, dict) else None
            stats = sl.get("stat") if isinstance(sl, dict) else None
            if not isinstance(stats, list):
                continue
            exact = [s for s in stats if isinstance(s, dict) and key_of(s) == stat_key]
            if exact:
                stats = exact[:1]
            kept = seen.setdefault(v.get("resourceId"), [])
            out = []
            for s in stats:
                sig = (s.get("data"), s.get("timestamps")) if isinstance(s, dict) else None
                if sig is not None and sig in kept:
                    continue
                kept.append(sig)
                out.append(s)
            sl["stat"] = out
        values[:] = [v for v in values
                     if not isinstance(v, dict) or not isinstance(v.get("stat-list"), dict)
                     or v["stat-list"].get("stat") != []]

    def _detect_stat_key(self, request: str) -> Optional[str]:
        """질문에서 성능 지표를 찾아 statKey 를 돌려준다. 못 찾으면 None.

        "CPU 사용률 추이" -> "cpu|usage_average". 긴 표현부터 매칭한다
        ("cpu ready"가 "cpu"보다 먼저). 공백은 무시한다(한국어 띄어쓰기 편차).
        """
        if type(self)._STAT_KEY_KEYS is None:
            type(self)._STAT_KEY_KEYS = sorted(
                self._STAT_KEYS, key=len, reverse=True)
        low = request.lower()
        low_ns = low.replace(" ", "")
        for word in type(self)._STAT_KEY_KEYS:
            if word in low or word.replace(" ", "") in low_ns:
                # "CPU 많이 쓰는 VM 알림" was no_metric on main; the CPU-heavy phrasing must not turn a
                # question about something else into a CPU ranking (independent QA #54).
                if word in self._CPU_HEAVY_WORDS and self._OTHER_SUBJECT.search(low):
                    return None
                return self._STAT_KEYS[word]
        # "<이름> 지난 7일 지연 추이" 는 답이 싣는 칩의 문장이다 -- "지연" 만으로는 지표가 아니어서 종류 낱말이 빠진 칩이 no_match
        # 이거나(클러스터·VM), 이름 속 "esx" 가 아래의 호스트 기본값을 불러 CPU 사용률로 답했다(#650 리뷰 650b-5, #658 O-27).
        # 낱말 표에 넣지 않고 여기서 앞 낱말을 본다: 표에 넣었더니 "읽기 지연 추이" 를 이겨 총 지연으로 답하고 "네트워크 지연
        # 추이" 가 디스크 지연이 됐다(QA F2·F3). 수식 없는 "지연 추이" 만 -- 앞이 없거나 이름·기간·종류 낱말일 때.
        # "<name> 지난 7일 지연 추이" is a chip sentence the answers carry: "지연" alone is no metric, so without its kind
        # word the chip was no_match, or the "esx" inside the name called the host default below and CPU usage was the
        # answer. Not in the word table but here, looking at the word before: in the table it beat "읽기 지연 추이"
        # (answering total latency) and turned "네트워크 지연 추이" into disk latency. Only an unqualified "지연 추이":
        # nothing before it, or a name, a period or a kind word.
        if self._bare_latency_trend(low):
            return self._HOST_LATENCY
        # 지표를 말했는데 표에 없으면 종류 기본값(CPU)으로 바꾸지 않는다 -- "네트워크 사용량" 이 CPU 사용률
        # 순위로 나가 모델이 "죄송합니다, CPU 가 조회되었습니다" 라고 썼다(2026-10-19 A).
        if self._UNMAPPED_METRIC.search(low):
            return None
        return self._stat_key_for_kind(low_ns)

    _LATENCY_TREND = re.compile(r"지연\s*(?:추이|추세)")
    _BEFORE_LATENCY_OK = re.compile(
        r"(?:\d+\s*(?:분|시간|일|주|개월|달|년)(?:간|동안)?|지난|최근|어제|오늘|이번|지난주|지난달|이번주|이번달"
        r"|호스트|클러스터|데이터\s*스토어|가상\s*머신|vms?|hosts?|clusters?|datastores?)(?:의)?")

    def _bare_latency_trend(self, low: str) -> bool:
        m = self._LATENCY_TREND.search(low)
        if not m:
            return False
        before = low[:m.start()].split()
        while before and before[-1] in ("에서", "의", "에"):          # "esx08 에서 지연 추이": the particle stands apart
            before.pop()
        if not before:
            return True
        prev = re.sub(r"(?<=[a-z0-9가-힣])(?:에서|에)$", "", before[-1]) or before[-1]
        # 이름꼴: 글자와 숫자·줄표·점이 섞인 낱말(esx08, ks-mgmt-cl01, esx08.rainbow.lab) + 조사 "의".
        # Name-shaped: letters mixed with digits, hyphens or dots, with an optional possessive particle.
        named = re.fullmatch(r"(?=.*[a-z])(?=.*[0-9._-])[a-z0-9][a-z0-9._-]*(?:의)?", prev)
        return bool(named or self._BEFORE_LATENCY_OK.fullmatch(prev))

    # "지연": 표의 지연 낱말(디스크·읽기·쓰기·응답 지연 …)에도, 수식 없는 "지연 추이" 에도 맞지 않은 지연은 무슨 지연인지 모른다 --
    # "esx08 지난 일주일 지연 추이"·"esx08 작업 지연 추이" 가 호스트 기본값인 CPU 사용률로 답했다(QA R2-2, 기존).
    # "지연": a latency that matched neither the table's latency words nor the unqualified "지연 추이" is of unknown
    # kind; it was answered with the host default, CPU usage.
    _UNMAPPED_METRIC = re.compile(r"지연|네트워크|(?<![\w-])network(?![\w-])|패킷|packet|드롭|(?<![\w-])drop(?![\w-])|전력|"
                                  r"(?<![\w-])power(?![\w-])|온도|temperature|iops|처리량|throughput|에러율|error rate")

    # 지표를 말하지 않고 종류만 말하는 질문이 있다: "데이터스토어 사용량 추이".
    # 그 종류에서 "사용량" 이 무엇을 뜻하는지는 정해져 있으므로 되묻지 않는다.
    _KIND_DEFAULT_STATS = (
        ("데이터스토어", "diskspace|used"),
        ("datastore", "diskspace|used"),
        ("스토리지", "diskspace|used"),
        ("storage", "diskspace|used"),
        ("호스트", "cpu|capacity_usagepct_average"),
        ("hostsystem", "cpu|capacity_usagepct_average"),
        ("esxi", "cpu|capacity_usagepct_average"),
        ("esx", "cpu|capacity_usagepct_average"),
        ("가상시스템", "cpu|usage_average"),     # 팀원 질문 표기(2026-09-14)
        ("클러스터", "cpu|capacity_usagepct_average"),
        ("cluster", "cpu|capacity_usagepct_average"),
        ("가상머신", "cpu|usage_average"),
        ("virtualmachine", "cpu|usage_average"),
        ("vm", "cpu|usage_average"),
    )
    # 종류 목록에서 사람이 실제로 보는 열. 나머지(식별자, 어댑터 종류, 링크,
    # 생성시각…)는 답을 만드는 데 쓰이지 않으면서 행을 밀어낸다.
    LIST_COLUMNS = "name,health,state,status"
    # resourceId stays in the projection for the 대상(Object) column; it is swapped for the name before
    # the table goes out (2026-11-02 관리자).
    ALERT_COLUMNS = "alert,resourceId,criticality,status,startTime"

    async def _alert_object_names(self, rows) -> Optional[Dict[str, str]]:
        """알림 행의 resourceId -> 객체 이름. 조회 자체가 실패하면 None 이다 -- 이름이 없는 것과
        읽지 못한 것은 다르고, 둘 다 '-' 로 보이면 운영자가 구분할 수 없다(실패와 0건 구분, 11-02 QA).
        / resourceId -> object name. None when the lookup itself failed: "this alert has no object" and
        "the names could not be read" both print '-', so the caller says which one it was."""
        rids = sorted({str(r.get("resourceId")) for r in rows if r.get("resourceId")})
        if not rids:
            return {}
        try:
            got = await self.invoke_api("getResources", query={"resourceId": rids[:500]}, limit=500, budget=500000)
        except Exception:  # noqa: BLE001 - the alert list is the answer; its names are decoration
            log.warning("alert object names: getResources failed", exc_info=True)
            return None
        if not isinstance(got, dict) or got.get("error") or got.get("ok") is False:
            # ok=False with no "error" key logged itself as "answered None", which reads as a successful
            # empty read while analysing a failure (QA 2026-11-03). Say what was actually refused.
            why = (got or {}).get("error") or (got or {}).get("status") or "not a dict"
            log.warning("alert object names: getResources refused the read (%s)", why)
            return None
        return {str(r.get("id") or r.get("identifier")): str(r.get("name"))
                for r in _as_records(got.get("data"))
                if (r.get("id") or r.get("identifier")) and r.get("name")}

    @staticmethod
    def _kst(ms: int) -> str:
        """epoch ms -> 'YYYY-MM-DD HH:MM KST'. 응답의 startTime 과 같은 형식."""
        import datetime as _dt
        return (_dt.datetime.fromtimestamp(ms / 1000, _dt.timezone.utc)
                + _dt.timedelta(hours=9)).strftime("%Y-%m-%d %H:%M KST")

    _VAGUE_METRIC = ("사용량", "사용률", "usage", "용량", "capacity", "추이",
                     "추세", "변화", "trend")

    def _stat_key_for_kind(self, low_ns: str) -> Optional[str]:
        """종류만 말한 질문의 기본 지표. 아니면 None.

        Args:
            low_ns: 소문자에 공백을 지운 질문.

        Returns:
            그 종류에서 "사용량" 이 뜻하는 statKey, 또는 None.
        """
        if not any(word in low_ns for word in self._VAGUE_METRIC):
            return None
        # GPU 를 물었는데 GPU 지표 낱말이 안 맞았으면 종류 기본값(CPU)으로 답하지 않는다.
        # "esx08 GPU 사용률" 에 CPU 사용률이 GPU 값처럼 나갔다(2026-10-13).
        if "gpu" in low_ns:
            return None
        for kind, stat_key in self._KIND_DEFAULT_STATS:
            if kind in low_ns:
                return stat_key
        return None

    # A kind described by high usage ("사용률이 높은 클러스터", "CPU 많이 쓰는 VM") is a ranking even without
    # "top"/"가장". Not "높은지" (a yes/no about the value), not "높은 시간대" (the hour profile).
    _HIGH_USAGE = re.compile(
        r"(?:사용률|사용량|부하|usage|cpu|메모리|memory)\s*(?:이|가|을|를)?\s*(?:높은|많은)(?!\s*시간)(?![지가데편])"
        r"|많이\s*(?:쓰|사용|먹|잡아먹|차지)")
    # Another subject in the sentence means the usage words only qualify it ("…의 남은 시간", "… 스냅샷",
    # "꺼진 VM 중", "몇 개야?"): a usage ranking would drop that subject (independent QA #54). "켜진" is not here
    # -- the ranking applies it (scope.asks_powered_on). 용량 is not the one inside 사용량.
    # "전원 켜진" 도 켜진 것이다 -- 맨 "전원" 이 "전원 켜진 VM 중 CPU 많이 쓰는 VM 3대" 를 no_match 로 막았다(#337, 158).
    # 전원 상태·꺼짐·전원 사용량은 여전히 다른 주제다.
    # "전원 켜진" is powered on too: a bare 전원 blocked that ranking as no_match (#337, 158); power state, off and
    # power use are still another subject.
    _OTHER_SUBJECT = re.compile(
        r"남은\s*(?:시간|기간|용량)|time\s*remaining|(?<!사)(?<!사용 )용량|capacity|스냅샷|snapshot"
        r"|전원(?!\s*(?:이\s*)?(?:켜|on))|꺼진|powered\s*off"
        r"|알림|알람|경고|alert|alarm|몇\s*(?:개|대|건)|개수|how\s*many|(?<![가-힣\w])수(?:는|가|를)?(?:\s|\?|$)")
    _CPU_HEAVY_WORDS = frozenset(("cpu 많이 쓰", "cpu를 많이 쓰", "cpu 많이 사용", "cpu를 많이 사용",
                                  "cpu 가장 많이", "cpu를 가장 많이", "cpu 제일 많이", "cpu를 제일 많이",
                                  "cpu 많이 먹", "cpu를 많이 먹", "cpu 많이 잡아먹", "cpu를 많이 잡아먹"))

    # 시계열을 묻는 말(추이·기간)과, 한 대상의 시계열이 아닌 말(순위·목록·비교 대상 여럿·알림 요약).
    # A time-series ask (trend, period) and what is not one object's series (ranking, list, summary).
    # "과거 1년"·"저번 45분" 도 기간이다(#767 O-53) -- 기간 읽기는 "지난" 과 같이 읽는데 이 낱말 목록에 없어 한 대상의 시계열로
    # 가지 않고 검색 폴백의 no_match 였다("과거 30일" 은 "30일" 덕에 왔다). 수+단위가 바로 뒤일 때만: "과거 이력" 은 이미 "이력".
    # "과거 1년" and "저번 45분" are periods too (#767 O-53): read as "지난" by the period reader but missing here, they
    # went to the search fallback's no_match instead of the object's series. Only with a count and unit right after.
    _SERIES_ASK = re.compile(r"추이|추세|그래프|차트|trend|history|이력|지난|최근\s*\d|동안|어제|오늘|이번\s*주|지난주"
                             r"|일주일|하루|\d+\s*(?:시간|일|주|개월|달)"
                             r"|(?<![가-힣])(?:과거|저번)\s*\d+\s*(?:분(?!기)|시간|일|주|개월|달|년)", re.I)
    _NOT_ONE_SERIES = re.compile(r"상위|하위|top\s*\d|bottom|가장|제일|순위|rank|많이|높은|낮은|목록|리스트|\blist\b"
                                 r"|전체|모든|별로|별\s|마다|요약|현황|알림|알람|경보|alert|alarm", re.I)

    # 이 상한 이하에서만 vSAN 객체 안내가 표 행을 양보한다(#658 O-11). / Only at or under this cap does the vSAN remark yield rows.
    _NARROW_REMARK_CAP = 1000
    # 검색 폴백이 부르지 않는 영어 문서 질문의 첫머리(#658 O-28). / The opening of an English how-to the search fallback never calls.
    _HOW_DO_I = re.compile(r"\s*how\s+(?:(?:do|can|should|would)\s+(?:i|we|you)|to)\b", re.I)

    _HOST_PART = re.compile(r"^(?:vmk|vmnic|vusb|vmhba)\d+$", re.I)

    _CPU_MEM_SAID = re.compile(r"(?<![a-z0-9_])cpu(?![a-z0-9_])|프로세서|메모리|(?<![a-z0-9_])(?:memory|mem|ram)(?![a-z0-9_])", re.I)
    _NET_DISK_SAID = re.compile(r"네트워크|트래픽|수신|송신|패킷|드롭|처리량|대역|디스크|스토리지|지연|레이턴시|입출력|읽기|쓰기"
                                r"|network|traffic|throughput|packet|drop|disk|storage|latency|iops|(?<![a-z])(?:rx|tx|io)(?![a-z])", re.I)

    def _host_part_beside(self, request: str, found: Optional[Sequence[str]] = None) -> str:
        """다른 이름 옆에 있는 부품 이름들(vmk0 …, "·" 로 이음) -- 문장의 지표가 CPU·메모리일 때만, 아니면 "".
        The part names (vmk0 …, joined by "·") standing beside another name, only when the sentence's metric is CPU or memory; else ""."""
        text = request or ""
        if found is None:
            strong, loose = scope.candidates(text)
            found = list(dict.fromkeys(strong + loose))
        parts = [t for t in found if self._HOST_PART.match(t)]
        if not parts or len(parts) == len(found):
            return ""
        key = self._detect_stat_key(text) or ""
        if not key.startswith(("cpu|", "mem|")) or not self._CPU_MEM_SAID.search(text) or self._NET_DISK_SAID.search(text):
            return ""
        return "·".join(parts)

    def _sentence_object(self, request: str) -> str:
        """name 인자 없이 온 한 대상 시계열 질문의 대상 이름(#348). 이름처럼 생긴 낱말이 꼭 하나이고 지표·기간 낱말이
        있을 때만 -- 순위·목록·요약·알림 문장은 그대로 둔다.
        The object of a one-object series question that came without `name` (#348): exactly one name-like token,
        a metric and a period/trend word; rankings, lists, summaries and alert sentences keep their routes."""
        text = request or ""
        if not self._SERIES_ASK.search(text) or self._NOT_ONE_SERIES.search(text):
            return ""
        if self._detect_stat_key(request) is None:
            return ""
        strong, loose = scope.candidates(text)
        found = list(dict.fromkeys(strong + loose))
        # 호스트의 부품 이름(vmk0·vmnic1 …)은 Operations 의 객체가 아니다 -- 이름처럼 생겨 둘째 후보가 되면 "esx08 vmk0 지난
        # 24시간 CPU 사용률 추이" 가 "이름이 하나가 아님" 으로 검색 폴백에 떨어져 [error] 나 esx08 없는 답이 됐다(#767 O-29,
        # 159 11-15). 다른 이름이 함께 있을 때만 뺀다(이름이 그것뿐이면 그대로 두어 not_found 가 그 이름을 말한다).
        # A host's part names (vmk0, vmnic1 …) are no Operations objects. Looking like a name, one became a second
        # candidate and "esx08 vmk0 지난 24시간 CPU 사용률 추이" fell to the search fallback as "not exactly one name":
        # an [error], or an answer without esx08 (#767 O-29, 159 on 11-15). Dropped only beside another name; alone it
        # stays, so not_found names it.
        # CPU·메모리를 낱말로 말한 문장에서만 뺀다(리뷰 R809-2): 네트워크·디스크 지표는 그 부품(vmnic0·vmhba1)의 값을 묻는
        # 말인데 호스트 합계를 말없이 답했다 -- "esx08 vmnic0 수신 추이 지난 7일" 은 CPU 사용률, "esx08 vmhba1 … 디스크 지연" 은
        # 호스트 전체 지연이었다(main 은 no_match). 뺀 것은 답 첫 줄이 말한다(_metric_query 의 _host_part_line).
        # Dropped only in a sentence that says CPU or memory in words (review R809-2): a network or disk metric asks
        # about that part (vmnic0, vmhba1), and the host's total went out without a word -- "esx08 vmnic0 수신 추이
        # 지난 7일" as CPU usage, "esx08 vmhba1 … 디스크 지연" as the host's latency (main: no_match). What was dropped is
        # said on line one (_host_part_line in _metric_query).
        if len(found) > 1 and self._host_part_beside(request, found):
            found = [t for t in found if not self._HOST_PART.match(t)]
        if len(found) != 1:
            return ""
        # "ks-mgmt-cl01 의 VM CPU 사용률 추이", "esx08 에 올라간 VM 메모리 추이": 이름은 범위이고 대상은 그 안의 종류다 --
        # 그 이름 객체 자체의 추이로 바꾸면 다른 값을 조용히 답한다(QA 11-07 F1, 규칙 1; scope.py 의 범위 추이 경로 몫).
        # Turning that into the named object's own series answers another value silently (QA 11-07 F1, rule 1).
        if scope.excluded(text):
            return ""
        # "web-01 의 지난 7일 추이" 의 의 는 소유격이라 범위가 아니다 -- 종류 낱말이 이름에 붙지 않고 따로 있을 때만 범위다.
        # 데이터스토어는 부분 일치(ks-mgmt-cl01 -> ks-mgmt-cl01-ds-vsan01)로 엉뚱한 객체를 잡으므로 여기서 받지 않는다.
        # A bare particle after the name is possessive, not a scope; only a kind word standing apart is. Datastores are left
        # to the existing path (a partial match took the wrong object).
        rest = re.sub(r"(?<![A-Za-z0-9_.\-])" + re.escape(found[0]) + r"\s*(?:호스트|host|클러스터|cluster|vm)?", " ", text, flags=re.I)
        if re.search(r"(?<![A-Za-z가-힣])(?:vms?|가상\s*머신|호스트|hosts?|클러스터|clusters?|데이터\s*스토어|datastores?)(?![A-Za-z])",
                     rest, re.I):
            return ""
        return found[0]

    _LIST_LABELS = (("name", "이름(Name)"), ("health", "건강(Health)"), ("state", "상태(State)"),
                    ("status", "수집(Collecting)"))
    # 목록을 달라는 문장만 표로 다듬는다. 종류 목록은 다른 질문이 떨어지는 바닥이기도 하다 -- "ESX 호스트를 클러스터에
    # 추가하려면?", "VCF 에서 지원하는 주 스토리지 종류" 도 여기 온다. 그런 문장에 깔끔한 표를 주면 틀린 답이 더 그럴듯해
    # 보인다(규칙 1). 묶어 세기(각·별·몇 대)·방법·원인·있는지를 묻는 말, 이 표에 없는 값(연결·전원 상태·버전·IP·용량 --
    # "상태(State)" 열은 Operations 의 객체 상태 STARTED 이지 vCenter 연결 상태가 아니다)도 이 표의 답이 아니다.
    # Only a sentence that asks for a list gets the tidy table: the kind list is also where other questions land
    # ("ESX 호스트를 클러스터에 추가하려면?"), and a tidy table would make that wrong answer look right (rule 1). A value
    # the table lacks (connection or power state, version, IP) is not its answer either: State is Operations' STARTED.
    _LIST_ASK = re.compile(r"목록|리스트|(?<![a-z])list(?![a-z])", re.I)
    _NOT_A_LIST = re.compile(r"각\s|마다|별로|별\s|몇\s*(?:대|개|명)|개수|갯수|어떻게|방법|하려면|절차|원인|이유|왜"
                             r"|있어\?|있나|있는지|어느|어디|돌고|연결|전원|버전|사양|용량|(?<![a-z])ip(?![a-z])|종류|노트|문서"
                             # 건강·색 조건이 든 목록("상태 RED 인 것만", "안 좋은 VM 목록")은 거르지 못하므로 표로 선언하지 않는다(QA 11-07 F3).
                             # A health/colour filter the table cannot apply must not come back as a tidy whole list (QA 11-07 F3).
                             r"|red|yellow|orange|grey|green|빨간|노란|주황|회색|초록|안\s*좋|문제|이상|비정상|건강|만\s*보|것만|만$",
                             re.I)

    async def _kind_list_answer(self, request: str, kind: str, q, want, budget, resources_op):
        """종류 목록(이름·건강·상태)을 한국어 첫 줄 + 표로(#351). 원시 JSON 과 모델에게 하는 영문 `_note`("Tell the user
        the total …")가 그대로 나갔고, 행 수가 세 군데서 달랐다(rows 4 / _note "4 of 101" / showing "15 of 101", 158).
        쪽을 넘겨 다 읽고(scope.list_kind), 없어진 객체(NOT_EXISTING)는 세지 않고 그렇다고 적는다. 모델이 준 다른
        필터가 있으면 None -- 원래 경로가 그대로 맡는다.
        A kind list as a Korean head line and a table (#351: raw JSON with an English model instruction and three
        different row counts went out). Every page is read, gone objects are not counted (and said so); other
        filters from the model keep the raw path (None)."""
        # 이름이 든 목록("rainbow-sr04-ds-04 에 있는 VM 목록")은 그 대상 안의 목록인데 이 표는 종류 전체다 -- 원래 경로로.
        # A list scoped by a name ("<datastore> 에 있는 VM 목록") is not this whole-kind table: the raw path keeps it.
        # 이름 조건의 낱말("ks-nsx 로 시작하는")은 범위 이름이 아니다 -- 이름처럼 생겨 원시 경로로 빠졌다(A 리뷰 #399 뒤 158).
        # The word of a name condition is not a scope name; it looked like one and sent the list to the raw path.
        name_cond = scope.name_filter(request or "")
        cands = [c for c in sum(scope.candidates(request or ""), [])
                 if not (name_cond and c.lower() == name_cond[1].lower())]
        if (any(k != "resourceKind" for k in (q or {})) or not self._LIST_ASK.search(request or "")
                or self._NOT_A_LIST.search(request or "") or cands):
            return None
        label = topology.KIND_WORD.get(kind, kind)
        rows, why, partial = await scope.list_kind(self, kind)
        if why and not rows:
            return {"error": "read_failed",
                    "detail": f"{label} 목록을 읽지 못했습니다(read failed: {why}) -- 0개라는 뜻이 아닙니다."}
        # 이름 없는 레코드는 행이 아니다 -- 빈 몸체가 "| - | - | - | - |" 한 행이 되었다(시험 A3 꼴).
        # A record without a name is no row: an empty body became one "| - | - |" row.
        named = [r for r in rows if str(r.get("name") or "").strip()]
        live = [r for r in named if str(r.get("state") or "").upper() != "NOT_EXISTING"]
        gone = len(named) - len(live)
        # "db 로 시작하는 VM 목록" 의 조건이 사라져 전체 목록이 나갔다(#390) -- 이름으로 거르고 첫 줄에 적는다. 맞는 이름이
        # 없으면 0 match(전체 목록으로 넓히지 않는다, 규칙 1).
        # "VMs starting with db" lost its condition and listed everything (#390): filter, say so, 0 match when none fit.
        cond_note = ""
        if name_cond:
            kept = scope.filter_names({str(i): str(r.get("name")) for i, r in enumerate(live)}, name_cond)
            if not kept:
                return {"status": "ok", "ok": True,
                        "reply": f"{label} 중 {scope.filter_label(name_cond)} 0개입니다(0 match, 있는 {len(live)}개 중). "
                                 "이름을 확인해 주세요.",
                        "used": {"op_id": resources_op.op_id, "resourceKind": kind, "name_filter": list(name_cond)}}
            live = [live[int(i)] for i in sorted(kept, key=int)]
            cond_note = f" 조건(Filter): {scope.filter_label(name_cond)}."
        table = [{col: (r.get(key) if r.get(key) not in (None, "") else "-") for key, col in self._LIST_LABELS}
                 for r in sorted(live, key=lambda r: str(r.get("name") or "").lower())]
        total = len(table)
        notes = (cond_note
                 + (f" 없어진 객체 {gone}개는 세지 않음(not counted: NOT_EXISTING)." if gone else "")
                 + (f" 목록을 끝까지 읽지 못함(partial{': ' + why if why else ''}) -- 개수는 읽은 것 기준."
                    if why or partial else ""))
        used = {"op_id": resources_op.op_id, "method": resources_op.method.upper(), "path": resources_op.full_path,
                "resourceKind": kind}
        if not total:
            # 빈 목록은 원래 경로의 빈 답 가드(_no_bare_empty)가 "0 이라는 뜻이 아님" 으로 말한다 -- 종류 이름이 이
            # 어댑터에 없을 때도 0 이다. / An empty list keeps the raw path, whose guard does not call it zero.
            return None
        cap = budget or self.config.max_response_chars

        def render(k):
            head = f"{label} {total}개 중 {k}개 표시(showing {k} of {total}), 이름 순." + notes
            if k < total:
                head += " " + paging.rest_note(k, total, unit="개")
            return {"status": "ok", "ok": True, "reply": self._reply_with_table(head, table[:k]), "used": used}
        k = max(1, min(int(want or 15), total))
        result = render(k)
        while wire_len(result) > cap and k > 1:
            k -= 1
            result = render(k)
        paging.remember(f"{label} 목록", table, k, self.config.paging, unit="개", caveat=notes.strip())
        return result

    def _asks_high_usage(self, request: str) -> bool:
        low = request.lower()
        return bool(self._HIGH_USAGE.search(low)) and not self._OTHER_SUBJECT.search(low)

    def _ranking_count(self, request: str):
        """(N, descending) for a ranking: _detect_top_n, or the user's "N개/N대" when it saw no top word.

        "CPU 사용률 높은 VM 3개" has no top/상위/가장, so _detect_top_n returned None and the default 5 replaced
        the user's 3 (independent QA #54)."""
        got = self._detect_top_n(request)
        if got is not None:
            return got
        m = re.search(r"(\d+)\s*(?:개(?!월)|대(?!역)|건)", request.lower())
        return (max(1, min(int(m.group(1)), 20)) if m else 5), True

    def _detect_top_n(self, request: str):
        """질문에서 Top-N 요청을 읽어 (개수, 내림차순여부)를 돌려준다.

        "CPU ready 가장 높은 Top 5 VM" -> (5, True)
        "메모리 가장 낮은 3개 호스트"  -> (3, False)
        Top-N 요청이 아니면 None. 개수를 못 찾으면 기본 5.
        """
        import re
        low = request.lower()
        top_words = ("top", "상위", "가장 높", "가장 많", "최고", "제일 높",
                     "하위", "가장 낮", "가장 적", "최저", "제일 낮",
                     "제일 많", "제일 적", "가장 큰", "제일 큰", "가장 작은", "제일 작은",
                     "높은 순", "많은 순", "큰 순", "낮은 순", "적은 순", "작은 순",
                     "순위", "랭킹", "ranking", "highest", "lowest", "bottom")
        if not any(w in low for w in top_words):
            return None
        # 내림차순(높은 순)이 기본. "낮은/적은/하위/최저"면 오름차순.
        asc_words = ("하위", "가장 낮", "가장 적", "최저", "제일 낮", "lowest", "bottom",
                     "제일 적", "가장 작은", "제일 작은", "낮은 순", "적은 순", "작은 순")
        descending = not any(w in low for w in asc_words)
        # 개수: "top 5", "상위 5개", "5개" 등에서 숫자를 찾는다.
        m = re.search(r"(?:top|상위|하위)\s*(\d+)", low)
        if not m:
            # "6개월" 의 "6개" 가 개수로 잡히면 "지난 6개월 ... 가장 많이 늘어난
            # 데이터스토어" 가 5개가 아니라 6개를 돌려준다(회귀 픽스처 4번에서
            # 발견). "개" 뒤에 "월" 이 붙으면 기간이므로 제외한다.
            m = re.search(r"(\d+)\s*(?:개(?!월)|대|건)", low)
        if m:
            n = int(m.group(1))
        elif (re.search(r"가장|제일|최고|최저|highest|lowest", low)
              and not re.search(r"top|상위|하위|순위|랭킹|ranking|목록|리스트|list|\S\s*들(?:은|는|이|을)?|것들|"
                                r"순(?:으로|서)?\b", low)
              # 하나를 묻는 꼴만: "… VM 은?", "어느 호스트", "1위". "가장 많이 줄어든 호스트" 는 목록이다.
              and re.search(r"(?:은|는)\s*(?:뭐|무엇|어디|누구)?\s*(?:야|지|니|인가요?|일까|예요|에요)?\s*\??\s*$"
                            r"|어느|어떤|하나만|1위|1등|which\s+(?:one|vm|host)", low)):
            # "가장 많이 오른 VM 은?" 은 하나를 묻는다. 5개 표가 나갔다(2026-10-19 A 5번).
            n = 1
        else:
            n = 5
        n = max(1, min(n, 20))  # 1~20 으로 제한(응답 크기 보호)
        return (n, descending)

    # 1일 묶음은 Operations 가 UTC 0시에 끊는다 -- 한국 시간으로 하루가 09:00~다음 날 09:00 이다.
    # 답 어디에도 적혀 있지 않아 "10-15" 칸에 16일 새벽이 든 것을 알 수 없었다(2026-10-16 사용자
    # 요청: 하루로 계산한 모든 답에 안내). 첫 줄·표 아래 줄은 모델이 자주 빼므로 표의 칸/행으로 넣는다.
    _DAY_SPAN = ("하루(day, KST)", "09:00 ~ 09:00")

    @staticmethod
    def _pick_interval(span):
        """기간 길이에 맞는 (intervalType, quantifier)를 고른다.

        기간이 길수록 촘촘한 간격을 쓰면 포인트가 수천 개가 되어 응답 크기
        상한에 걸려 잘린다. 잘리면 "끝값"이 실제 기간의 끝이 아니라 잘린
        지점이 되어 증가량·추세가 조용히 틀린다(실환경에서 6개월 조회가
        HOURS/1 이면 4,320 포인트가 되어 그렇게 틀렸다).
        포인트를 대략 30~200 개 사이로 유지한다.

        24시간 이하는 (None, None) -- 묶지 않고 5분 원본(최대 288포인트)을
        받는다. 1시간 평균은 5분짜리 피크를 지운다: esx09 의 24시간 최대가
        Operations 차트에서는 64.83% 인데 1시간 평균으로는 21.09% 였다
        (2026-10-07 화면 대조). 원본은 차트와 값·시각이 같다. 호출하는 쪽은
        None 이면 rollUpType/intervalType 을 보내지 않는다(rollUpType=NONE 은
        9.1.1 에서 400).
        """
        if not span:
            return ("HOURS", 1)
        hours = (span[1] - span[0]) / 3600000.0
        if hours <= 24:            # 하루 이하 -> 5분 원본 (최대 288포인트)
            return (None, None)
        if hours <= 48:            # 이틀 이하 -> 1시간 (최대 48포인트)
            return ("HOURS", 1)
        if hours <= 24 * 14:       # 2주 이하 -> 6시간 (최대 56포인트)
            return ("HOURS", 6)
        if hours <= 24 * 400:      # 13개월 이하 -> 1일 (최대 400포인트)
            # 예전에는 2개월까지만 1일이었다. "3개월 이상 유휴 VM" 이 7일 묶음으로
            # 와서 대상마다 데이터가 언제부터인지 7일 오차로만 알 수 있었다
            # (2026-10-08, 데이터 일수가 전부 6일로 나옴).
            # 100일 넘으면 7일 묶음이었는데, 묶음 시각은 구간 **끝** 이라 "6개월 증가량" 이
            # 실제 시작(09-16) 대신 첫 묶음 끝(09-23)부터 "19일치" 로 나갔고, 변화량도
            # 첫 주 평균 기준이었다(2026-10-12 캡처 3번). 포인트 수는 _topn_query 가
            # 묶음 크기(CHUNK)로 조절한다.
            return ("DAYS", 1)
        return ("WEEKS", 4)        # 그 이상 -> 4주

    def _detect_threshold(self, request: str):
        """질문에서 "N 초과/이상" 같은 임계값을 읽어 (값, 초과여부)를 돌려준다.

        "Latency 가 10ms 초과" -> (10.0, True)   # 값보다 큰 것을 센다
        "사용률이 90% 이상"    -> (90.0, True)
        "5 미만"               -> (5.0, False)  # 값보다 작은 것을 센다
        임계값이 없으면 None.
        """
        import re
        low = request.lower()
        over_words = ("초과", "넘", "이상", "over", "above", "exceed", "greater")
        under_words = ("미만", "이하", "below", "under", "less")
        has_over = any(w in low for w in over_words)
        has_under = any(w in low for w in under_words)
        if not (has_over or has_under):
            return None
        # 숫자를 찾는다. "10ms", "90%", "10 초과" 모두 잡는다.
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:ms|%|밀리초|퍼센트)?\s*(?:를|을|이|가)?\s*(?:초과|넘|이상|미만|이하|over|above|below|under)", low)
        if not m:
            m = re.search(r"(\d+(?:\.\d+)?)\s*(?:ms|%|밀리초|퍼센트)", low)
        if not m:
            return None
        return (float(m.group(1)), has_over and not has_under)

    def _threshold_inclusive(self, request: str) -> bool:
        """기준값 바로 뒤의 말이 "이상/이하" 면 True(경계값 포함).

        "90% 이상" 을 "90% 초과" 로 세고 그렇게 적었다(2026-10-14 Playground "GPU 사용률
        90% 이상 서버는?"). 숫자 바로 뒤의 말만 본다 -- "3개월 이상 CPU 5% 미만" 의
        "이상" 은 기간에 붙은 말이다."""
        m = re.search(r"\d+(?:\.\d+)?\s*(?:ms|%|밀리초|퍼센트)?\s*(?:를|을|이|가)?\s*"
                      r"(초과|넘|이상|미만|이하|over|above|below|under)", request.lower())
        return bool(m) and m.group(1) in ("이상", "이하")

    @staticmethod
    def _threshold_words(over: bool, inclusive: bool):
        """(한국어 낱말, 표에 적을 말) -- 초과(over)/이상(>=)/미만(under)/이하(<=)."""
        if over:
            return ("이상", "이상(>=)") if inclusive else ("초과", "초과(over)")
        return ("이하", "이하(<=)") if inclusive else ("미만", "미만(under)")

    _NOW_WORDS = ("현재", "지금", "right now", "currently", "now ")

    def _asks_now(self, request: str) -> bool:
        """"현재 GPU 사용률이 90% 이상인 서버" -- 기간 없이 "현재" 를 물었으면 현재값으로
        비교한다. 기본 7일 최대값으로 답해 지금 0%인 서버가 "50% 이상 1개" 로 나갔다(2026-10-14)."""
        low = request.lower() + " "
        return any(w in low for w in self._NOW_WORDS)

    _PEAK_WORDS = ("최고", "최대", "피크", "peak", "가장 높았", "가장 컸", "넘은 적",
                   "넘었던", "초과한 적", "적이 있", "적 있", "maximum", "highest ever")
    _ALL_WORDS = ("전부", "모두", "모든", "전체", "리스트", "목록", "all ", "every")

    _HOST_LATENCY = "datastore:Aggregate of all instances|totalLatency_average"
    _VM_LATENCY = "virtualDisk:Aggregate of all instances|totalLatency"
    _CPU_CAPACITY_USAGE = "cpu|capacity_usagepct_average"
    _CPU_DEP_USAGE = "cpu|usage_average"
    # 데이터스토어 지연. 일반(VMFS) 데이터스토어는 자기 객체에 Datastore|Total
    # Latency 가 있다. vSAN 데이터스토어는 지연 지표가 0개이고, vSAN 수집
    # 어댑터의 "vSAN Cluster(<클러스터>)" 객체(VirtualSANDCCluster, 데이터스토어의
    # 부모)에 vSAN|Performance|* 로 있다(2026-10-07 9.1.1 실환경 확인).
    _DS_LATENCY = "datastore|totalLatency_average"
    _VSAN_TOTAL_LATENCY = "vsan|performance|total_latency"
    _VSAN_READ_LATENCY = "vsan|performance|latencyAvgRead"
    _VSAN_WRITE_LATENCY = "vsan|performance|latencyAvgWrite"

    def _latency_key_for_kind(self, stat_key: str, kind: Optional[str]) -> str:
        """latency·CPU 사용률 키를 대상 종류에 맞춘다.

        같은 "latency" 라도 호스트는 datastore:Aggregate…, VM 은
        virtualDisk:Aggregate…, 데이터스토어는 datastore|totalLatency_average
        에 있다(vSAN 데이터스토어는 예외 -- _metric_query 가 vSAN Cluster 로
        올라간다). 낱말만 보고 고른 키가 종류와 어긋나면 no_data 가 되므로
        대상을 확정한 뒤 바꾼다.

        CPU 사용률도 같다(9.1.1 실환경 확인, 2026-10-07): 호스트·클러스터는
        Capacity Usage, VM 은 Capacity Usage 가 없어 (DEP) Usage 뿐이다.
        클러스터에는 (DEP) Usage 가 없다."""
        if kind == "VirtualMachine" and stat_key == self._HOST_LATENCY:
            return self._VM_LATENCY
        if kind == "HostSystem" and stat_key == self._VM_LATENCY:
            return self._HOST_LATENCY
        if kind == "Datastore" and stat_key in (self._HOST_LATENCY, self._VM_LATENCY):
            return self._DS_LATENCY
        # 읽기·쓰기 지연도 종류마다 이름이 다르다(slowdown.HOST_KEYS 는 datastore 쪽) -- VM 키로 호스트에 물으면 no_data(#589).
        # Read/write latency has per-kind names too (hosts keep it under datastore); the VM key on a host is no_data.
        for rw in ("Read", "Write"):
            if stat_key == f"virtualDisk:Aggregate of all instances|total{rw}Latency_average":
                if kind == "HostSystem":
                    return f"datastore:Aggregate of all instances|total{rw}Latency_average"
                if kind == "Datastore":
                    return f"datastore|total{rw}Latency_average"
        if kind == "VirtualMachine" and stat_key == self._CPU_CAPACITY_USAGE:
            return self._CPU_DEP_USAGE
        if (kind in ("HostSystem", "ClusterComputeResource")
                and stat_key == self._CPU_DEP_USAGE):
            return self._CPU_CAPACITY_USAGE
        # 데이터스토어 "디스크 사용량" 은 vCenter 요약의 "사용됨"(용량 - 여유)과 같은
        # capacity|used_space 로. diskspace|used 는 VM 데이터만 세어 vSAN 에서는
        # 복제본·메타데이터(otherused)가 빠진다: vsan01 8,154 GB vs 실제 19,998 GB
        # (2026-10-12 3번·6번 숫자 대조).
        if kind == "Datastore" and stat_key == self._DS_DISK_USED:
            return self._DS_USED_SPACE
        # VM 의 GPU 는 vGPU 지표다. 호스트 키(gpu|…)로 물으면 VM 에는 값이 없어 "GPU 사용률이
        # 가장 높은 가상머신" 이 no_data 였다(2026-10-13). gemma VM: 3D/Compute 3.13%, 메모리 2.73%.
        if kind == "VirtualMachine" and stat_key in self._VM_GPU:
            return self._VM_GPU[stat_key]
        return stat_key

    _DS_DISK_USED = "diskspace|used"
    _DS_USED_SPACE = "capacity|used_space"
    _MEM_USAGE = "mem|usage_average"            # VM 자기 설정 메모리 대비 %
    _MEM_CONSUMED = "mem|consumed_average"      # VM 이 호스트 메모리를 실제로 차지한 양(KB). _topn_query 가 GB 로 바꾼다.

    def _rank_unit(self, stat_key):
        # mem|consumed_average 는 KB 로 오고 순위 경로(_topn_query·_topn_compare)만 GB 로 바꾼다 -- 단위 표(_UNITS)에 두면
        # 추이·요약 경로가 KB 숫자에 GB 를 달았다.
        return "GB" if stat_key == self._MEM_CONSUMED else unit_of(stat_key)

    # "호스트(의) 전체 메모리 (용량) 중/에서" -- 점유율이라고 말해도 호스트 기준이다.
    _ASKS_HOST_SHARE = re.compile(r"호스트(?:의|에서)?\s*(?:전체\s*)?(?:메모리|자원|리소스)(?:\s*용량)?\s*(?:중|에서|을|를|의)")
    # "호스트의 리소스 중 메모리 사용률이 높은 VM" -- "사용률" 은 VM 자기 % 다. 호스트 기준 표현은 점유율·%에만 이긴다(QA 2차 11-04).
    _ASKS_RATE = re.compile(r"사용률|이용률|utiliz", re.I)
    _DS_USED_PCT = "capacity|usedSpacePct"
    # "사용률·%" 는 비율이다. "사용량이 가장 많은" 은 GB 가 맞다(가장 큰 vSAN 이 1위) -- 비율 낱말이 없으면 그대로 둔다.
    # 비율 낱말이 있으면 "용량 사용률", "사용량 80% 이상" 도 % 다: GB 로 두면 80% 를 80 GB 와 견줬다(독립 QA 10-25).
    # GB·TB 단위를 말했을 때만 GB.
    _ASKS_PCT = re.compile(r"사용률|이용률|점유율|퍼센트|percent|utiliz|\d\s*%|%\s*(?:이상|이하|초과|미만)|\(\s*%\s*\)|usage\s*%", re.I)
    _ASKS_GB = re.compile(r"(?<![a-z])gb(?![a-z])|(?<![a-z])tb(?![a-z])|기가|테라", re.I)
    _PCT_ASKED_GB_SAID = " 사용률(%) 지표가 아니라 사용량(GB)으로 답했습니다(asked a percentage, answered in GB)."

    def _ds_pct_key(self, stat_key: str, kind: Optional[str], request: str) -> str:
        """데이터스토어 "사용률" 은 % 로. GB 순위·추이로 답했다 -- "사용률이 높은 데이터스토어 top 5" 에 사용 16% 인
        vSAN(20 TB) 이 1위, "지난 1달간 사용률 추이" 에 GB 그래프(159 Open WebUI 2026-10-23, #54 M3). 키는 .158
        ops-probe 로 확인한 capacity|usedSpacePct(= used_space / capacity, esx09-datastore-bay8 87.37)."""
        if (kind == "Datastore" and stat_key in (self._DS_DISK_USED, self._DS_USED_SPACE)
                and self._ASKS_PCT.search(request or "") and not self._ASKS_GB.search(request or "")):
            return self._DS_USED_PCT
        return stat_key
    _SNAPSHOT_KEY = "diskspace|snapshot"
    _VM_GPU = {"gpu|utilization_average": "vgpu|vgpu_total_compute_utilization",
               "gpu|mem.usage_average": "vgpu|vgpu_total_memory_utilization"}

    def _rollup_for(self, request: str, threshold) -> str:
        """이 질문에 맞는 rollUpType 을 고른다: AVG / MAX.

        기간이 길면 _pick_interval 이 6시간·1일 구간으로 묶어 조회하는데, 구간
        **평균**은 순간 스파이크를 지운다. "latency 10ms 초과가 몇 번" 을 6시간
        평균 28개로 보면 5분짜리 15ms 스파이크가 0.3ms 로 묻혀 "0회" 가 된다
        (2026-09-14 Playground 에서 확인 -- 이 랩은 진짜 조용해 0회가 맞았지만,
        스파이크가 있는 환경에서는 조용히 틀린 답). 그래서:

            "N 초과/이상 몇 번"·"최고/최대/넘은 적"  -> MAX (구간 최대값)
            "N 미만/이하" (idle·저사용 찾기)        -> AVG (지속적으로 낮은 것)
            그 외(추이·평균)                        -> AVG
        """
        low = request.lower()
        if threshold is not None and threshold[1]:      # 초과/이상
            return "MAX"
        if any(w in low for w in self._PEAK_WORDS):
            return "MAX"
        return "AVG"

    def _explicit_count(self, request: str) -> bool:
        """질문에 개수(Top 5, 상위 3개)가 명시됐는지. _detect_top_n 은 없어도
        기본 5 를 돌려주므로 여기서 따로 본다."""
        import re
        low = request.lower()
        return bool(re.search(r"(?:top|상위|하위)\s*\d+", low)
                    or re.search(r"\d+\s*(?:개(?!월)|대|건)", low))

    def _detect_growth_mode(self, request: str) -> bool:
        """질문이 "증가량" 기준인지 판단한다.

        "가장 많이 늘어난 / 증가한 / 늘어난" 은 평균이 아니라 기간의 시작과
        끝의 차이(끝-시작)로 순위를 매겨야 한다. 평균으로 답하면 "원래 크던
        것"이 1위가 되어 조용히 틀린 답이 된다.
        """
        low = request.lower()
        # "추이/변화/흐름/시간대별" 은 넣지 않는다. 2026-10-06 에 넣었다가
        # "ESXi CPU 추이" 가 끝-시작 숫자 하나로 나가, 평균 75% 인 esx10 이
        # 1.67 로 맨 아래에 깔렸고 모델은 그 숫자를 "평균" 이라고 적었다.
        # 추이는 _topn_query 가 대상별 평균·최대·최근값으로 답한다.
        words = ("늘어난", "증가", "많이 늘", "커진", "상승", "growth",
                 "grew", "increase", "증가량", "줄어든", "감소", "decrease",
                 "떨어진", "늘었", "줄었", "급증", "급감", "높아진", "낮아진", "불어난",
                 # "가장 많이 오른 VM" 이 30일 평균 순위로 나갔다(2026-10-19 A 5번).
                 "올라간", "올랐", "치솟", "내려간", "내린")
        return any(w in low for w in words) or bool(re.search(r"오른(?!쪽)", low))

    # "추이/추세/변화" 는 기간을 묻는 말이다. 기간을 안 적었다고 "지금 이
    # 순간" 값으로 답하면 물어본 것과 다른 답이 조용히 나간다(현장에서
    # "데이터스토어 사용량 추이" 가 현재값 Top-5 로 나왔다).
    _TREND_WORDS = ("추이", "추세", "변화", "trend", "over time",
                    "늘어난", "증가", "커진", "상승", "growth", "grew",
                    "increase", "줄어든", "감소", "decrease",
                    "떨어진", "흐름", "시간대별", "변동", "시계열", "history",
                    "히스토리", "늘었", "줄었", "급증", "급감", "높아진", "낮아진", "불어난",
                    "올라간", "올랐", "내려간")
    TREND_DEFAULT_DAYS = 7

    def _asks_for_a_trend(self, request: str) -> bool:
        """질문이 기간을 뜻하는 말을 쓰는지. 기간 자체는 안 적었을 수 있다."""
        low = request.lower()
        return any(word in low for word in self._TREND_WORDS)

    # 그리라는 말. 기간 없는 추이 질문에 이 말이 있으면 전체 이력도 그래프로 그린다(아래 _history_pics).
    # Words that ask for a picture: with one of them a whole-history trend is drawn too.
    _DRAW_WORDS = re.compile(r"그래프|차트|그려|chart|graph|plot", re.I)

    def _asks_for_a_chart(self, request: str) -> bool:
        return bool(self._DRAW_WORDS.search(request or ""))

    def _history_pics(self, series, span, itype, iq, unit, title, metric) -> List[str]:
        """전체 이력 추이에 그릴 그림 후보(전체 init+읽는 법 -> 짧은 init+읽는 법 -> 전체 -> 짧은 것), 못 그리면 [].

        기간을 말한 추이(_trend_reply)와 같은 모양이다: 같은 제목 꼴(『 』), 같은 축 이름·읽는 법.
        Same picture as the ranged trend (_trend_reply): title in 『 』, same axis names and caption.
        """
        if self.config.trend_chart != "mermaid":
            return []
        bucket_ms = 0 if itype is None else iq * (3600 * 1000 if itype == "HOURS" else 86_400_000)
        step, rows = trend.buckets(sorted(series), span, bucket_ms)
        span_ms = span[1] - span[0]
        chart = trend.mermaid(title, step, rows, unit, span_ms, metric)
        if not chart:
            return []
        lean = trend.mermaid(title, step, rows, unit, span_ms, metric, lean=True)
        note = trend.caption(step, metric, unit)
        return [pic + ("\n" + n if n else "") for pic, n in ((chart, note), (lean, note), (chart, ""), (lean, "")) if pic]

    _HOST_WORDS = ("호스트", "host", "esxi", "esx 호스트", "어느 호스트", "어디에")

    async def _attach_parent_host(self, request: str, kind: str, rows, ids):
        """질문이 호스트도 물었으면 각 VM 행에 `호스트` 를 붙인다.

        "CPU Ready 상위 10개 VM 과 해당 호스트" -- VM 이 어느 호스트에 있는지는
        metric 이 아니라 property(`summary|parentHost`)라 stats 로는 안 나온다.
        지난주(2026-09-11)에는 모델이 이 자리에서 호스트 목록을 따로 불러 4대를
        그냥 나열했다(대응 관계 없음). 서버가 상위 N 개의 id 로
        POST /api/resources/properties/latest/query 를 **한 번** 더 불러 붙이면
        tool 호출은 그대로 한 번이다. property 를 못 받으면 열을 안 붙인다
        (지어내지 않는다)."""
        low = request.lower()
        if kind != "VirtualMachine" or not rows or not ids:
            return rows
        if not any(w in low for w in self._HOST_WORDS):
            return rows
        prop_op = (self.index.get("queryLatestPropertiesOfResources")
                   or self.index.get("post_suite_api_api_resources_properties_latest_query"))
        if prop_op is None:
            return rows
        try:
            out = await self.invoke_api(
                prop_op.op_id,
                body={"resourceIds": list(ids), "propertyKeys": ["summary|parentHost"]},
                budget=500000)
        except Exception:                       # 붙이는 건 덤이다. 본문은 살린다.
            return rows
        host_of = {}
        data = out.get("data")
        for v in (data.get("values") or []) if isinstance(data, dict) else []:
            rid = v.get("resourceId")
            contents = v.get("property-contents", {})
            items = contents.get("property-content", []) if isinstance(contents, dict) else []
            for it in items:
                vals = it.get("values") or []
                if vals:
                    host_of[rid] = vals[-1]
                    break
        if not host_of:
            return rows
        for row, rid in zip(rows, ids):
            if rid in host_of:
                row["호스트"] = host_of[rid]
        return rows

    def _detect_optimization(self, request: str):
        """Operations 의 Reclaim / Rightsizing 판정을 묻는 질문인지.

        Operations 는 Optimize 화면에서 idle VM·꺼진 VM·스냅샷·고아 디스크
        (Reclaim)와 오버/언더사이즈 VM(Rightsizing)을 자기 기준으로 골라 두고,
        `GET /api/optimization/datacenters/{id}/reclaim|rightsize/resources` 로
        그대로 내준다(2026-09-14 실환경 확인: IDLE 2대, OVERSIZED 38대). 사용자가
        "회수 가능한 VM", "사이즈 축소 권장" 이라고 물으면 UI 와 같은 그 값을
        줘야 하고, 서버가 따로 계산하면 UI 와 어긋난다.

        단, "CPU 5% 미만" 처럼 **조건을 직접 준** 회수 질문은 사용자 기준이므로
        여기 걸리지 않고 _topn_query 의 임계값 필터(+설정값 합산)로 간다.

        Returns:
            ("reclaim", reason) / ("rightsize", reason) / None
        """
        low = request.lower()
        # "Right-sizing"(하이픈)·"과다 할당" 을 몰라 "회수 가능한 자원량" 만 보고 Reclaim
        # (유휴 0개)으로 갔다 -- 실제 오버사이즈는 26개(2026-10-08 질문 14).
        if any(w in low for w in ("오버사이즈", "오버 사이즈", "oversized", "사이즈 축소",
                                  "크기 축소", "축소 권장", "다운사이즈", "downsize",
                                  "rightsiz", "right-siz", "right siz", "라이트사이즈",
                                  "라이트 사이즈", "적정 크기", "줄여도", "과다 할당", "과다할당",
                                  "과할당", "과다 배정", "overprovision", "over-provision",
                                  "오버프로비저닝", "오버 프로비저닝")):
            return ("rightsize", "OVERSIZED")
        if any(w in low for w in ("언더사이즈", "undersized", "사이즈 증설", "크기 증설",
                                  "증설 권장", "늘려야")):
            return ("rightsize", "UNDERSIZED")
        if self._detect_threshold(request) is not None:
            return None
        # "리클레임 가능한 리소스" is the UI's own word in Korean letters (200-question run, 2026-10-29).
        if any(w in low for w in ("회수", "reclaim", "회수 가능", "리클레임")):
            if any(w in low for w in ("스냅샷", "snapshot")):
                return ("reclaim", "SNAPSHOT")
            if any(w in low for w in ("꺼진", "꺼져", "powered off", "전원 꺼", "power off")):
                return ("reclaim", "POWERED_OFF")
            if any(w in low for w in ("고아", "orphan")):
                return ("reclaim", "ORPHANED_DISK")
            return ("reclaim", "IDLE")
        # "유휴(idle) VM 이나 전원만 켜져 있는 VM" 이 괄호 때문에 걸리지 않아 전원 상태 목록이 나갔다(2026-10-19 A 12번).
        if re.search(r"(?:유휴|idle)\s*(?:\([^)]*\))?\s*(?:vm|가상|머신)|놀고\s*있는|전원만\s*켜|켜져만\s*있|"
                     r"(?:사용하지|안\s*쓰는|쓰지\s*않는)\s*(?:vm|가상)", low):
            return ("reclaim", "IDLE")
        return None

    @_offers("optimization")
    async def _optimization_query(self, request: str, mode: str, reason: str):
        """Reclaim / Rightsize 목록을 datacenter 마다 페이지로 모아 돌려준다."""
        op = self.index.get("getReclaimData" if mode == "reclaim" else "getRightsizeData")
        if op is None:
            return {"error": "not_available_yet",
                    "detail": f"{mode} 오퍼레이션이 이 Operations 스펙에 없습니다."}
        dcs = await self.invoke_api("getResources", query={"resourceKind": "Datacenter"},
                                    limit=50, budget=200000)
        dc_records = _as_records(dcs.get("data"))
        dc_ids = [(r.get("id") or r.get("identifier"), r.get("name"))
                  for r in dc_records if (r.get("id") or r.get("identifier"))]
        if not dc_ids:
            return {"error": "not_found", "detail": "Datacenter 리소스를 찾지 못했습니다."}
        items, total = [], 0
        for dc_id, dc_name in dc_ids:
            page = 0
            while True:
                out = await self.invoke_api(
                    op.op_id, path_params={"id": dc_id},
                    query={"reason": reason, "page": page, "pageSize": 100},
                    budget=500000)
                data = out.get("data")
                if not isinstance(data, dict):
                    break
                got = data.get("reclaimRightsizeResources") or []
                for it in got:
                    it = dict(it); it["datacenter"] = dc_name
                    items.append(it)
                info = data.get("pageInfo") or {}
                total += int(info.get("totalCount") or 0) if page == 0 else 0
                if not got or len(items) >= total or page > 20:
                    break
                page += 1
        # 답은 완성된 reply(첫 줄 + 표). 예전에는 영어 키 JSON 행이라 1,000자에 26개 중
        # 2개만 들어갔고, 권장 크기는 모델이 현재-회수량을 빼서 만들어야 했다(질문 14).
        def num(x):
            # 소수 둘째 자리, 끝의 0 은 뗀다(:g 는 큰 수를 반올림한다: 12345.67 -> 12345.7).
            try:
                return f"{float(x):.2f}".rstrip("0").rstrip(".")
            except (TypeError, ValueError):
                return "-" if x is None else str(x)

        # 열 이름·첫 줄은 한국어 + 괄호 영어. "vCPU 현재→권장" 을 gemma 가 "현재→회수" 로 옮겨
        # "192→99" 가 "99 GB 회수" 로 읽혔다(실제 회수 93 GB, 2026-10-12). 회수량은 따로 열로.
        if mode == "reclaim":
            rows = [{"이름(Name)": it.get("name"),
                     "회수 vCPU(Reclaim)": it.get("reclaimableCpu"),
                     "회수 메모리 GB(Reclaim)": _r2(it.get("reclaimableMemory")),
                     "회수 디스크 GB(Reclaim)": _r2(it.get("reclaimableDiskSpace")),
                     **({"유휴 일수(Idle days)": it.get("duration")} if it.get("duration") is not None else {})}
                    for it in items]
            rows.sort(key=lambda r: (r["회수 vCPU(Reclaim)"] or 0, r["회수 메모리 GB(Reclaim)"] or 0),
                      reverse=True)
            totals = {"vms": len(items),
                      "vcpu": sum(int(it.get("reclaimableCpu") or 0) for it in items),
                      "memGB": _r2(sum(float(it.get("reclaimableMemory") or 0) for it in items)),
                      "diskGB": _r2(sum(float(it.get("reclaimableDiskSpace") or 0) for it in items))}
            label = {"IDLE": "유휴(idle)", "POWERED_OFF": "전원 꺼짐(POWERED_OFF)", "SNAPSHOT": "스냅샷(snapshot)",
                     "ORPHANED_DISK": "고아 디스크(orphaned disk)"}[reason]
            head = f"Operations Reclaim {label.split('(')[0]} VM {len(items)}개입니다."
            info = [("판정(Verdict)", label),
                    ("회수 합계(Reclaimable total)", f"vCPU {totals['vcpu']}개, 메모리 {num(totals['memGB'])} GB, "
                                                     f"디스크 {num(totals['diskGB'])} GB"),
                    ("기준(Basis)", "Operations Reclaim 판정값")]
        else:
            rows = []
            for it in items:
                cpu, rcpu = it.get("allocatedCpu"), it.get("reclaimableCpu")
                mem, rmem = it.get("allocatedMemory"), it.get("reclaimableMemory")
                sign = -1 if reason == "OVERSIZED" else 1
                # 열 이름은 영어를 앞에 -- "현재→권장" 을 gemma 가 "현재→회수" 로 옮겨 권장 크기가
                # 회수량처럼 읽혔다(2026-10-12 캡처 14번).
                rows.append({
                    "이름(Name)": it.get("name"),
                    "vCPU Current->Recommended(현재->권장)": (
                        f"{cpu}->{cpu + sign * rcpu}"
                        if isinstance(cpu, (int, float)) and isinstance(rcpu, (int, float)) else num(cpu)),
                    "MEM GB Current->Recommended(현재->권장)": (
                        f"{num(mem)}->{num(mem + sign * rmem)}"
                        if isinstance(mem, (int, float)) and isinstance(rmem, (int, float)) else num(mem)),
                    "회수 vCPU / GB(Reclaim)": f"{num(rcpu)} / {num(rmem)}",
                    "_key": (rcpu or 0, rmem or 0)})
            rows.sort(key=lambda r: r["_key"], reverse=True)
            for r in rows:
                r.pop("_key")
            totals = {"vms": len(items),
                      "vcpu": sum(int(it.get("reclaimableCpu") or 0) for it in items),
                      "memGB": _r2(sum(float(it.get("reclaimableMemory") or 0) for it in items))}
            # 첫 줄은 짧게, 합계·기준은 세부 표로(2026-10-13 자동 대조 14번: 긴 첫 줄을 줄여 썼다).
            over = reason == "OVERSIZED"
            head = f"Operations Rightsizing {reason} VM {len(items)}개입니다."
            info = [("판정(Verdict)", reason),
                    ("회수 합계(Reclaimable total)" if over else "증설 합계(Increase total)",
                     f"vCPU {totals['vcpu']}개, 메모리 {num(totals['memGB'])} GB"),
                    ("기준(Basis)", "Operations Rightsizing")]
        used = {"op_id": op.op_id, "method": "GET", "path": op.full_path,
                "reason": reason, "datacenters": [n for _, n in dc_ids]}

        def build(kept, dropped):
            shown = [("표시(Shown)", f"{len(kept)} / {len(rows)}")] if dropped else []
            line = head + (" " + paging.rest_note(len(kept), len(rows)) if dropped else "")
            return {"status": "ok", "ok": True,
                    "reply": self._reply_with_info(line, info + shown, kept),
                    "matched": len(rows), "showing": len(kept), "totals": totals,
                    "used": used}
        if not rows:
            return build([], 0)
        result = self._fit_items(rows, build)
        paging.remember(f"Operations Rightsizing·Reclaim {reason}", rows, result.get("showing", len(rows)),
                        self.config.paging)
        return result

    _RECLAIM_WORDS = ("회수", "reclaim", "총량", "합계", "합산", "총 vcpu", "총 메모리",
                      "얼마나 되", "얼마나 줄")

    async def _vm_sizing(self, ids):
        """VM id -> {"vcpu": n, "memGB": m} (설정값, property).

        "idle VM 의 회수 가능한 리소스 총량" 은 각 VM 에 배정된 vCPU·메모리를
        더한 값이다. 모델에게 33행을 주고 더하라고 하면 잘린 행 때문에 틀리므로
        서버가 property 한 번 조회로 모아 더한다."""
        prop_op = (self.index.get("queryLatestPropertiesOfResources")
                   or self.index.get("post_suite_api_api_resources_properties_latest_query"))
        if prop_op is None or not ids:
            return {}
        try:
            out = await self.invoke_api(
                prop_op.op_id,
                body={"resourceIds": list(ids),
                      "propertyKeys": ["config|hardware|numCpu", "config|hardware|memoryKB"]},
                budget=500000)
        except Exception:
            return {}
        sizing = {}
        data = out.get("data")
        for v in (data.get("values") or []) if isinstance(data, dict) else []:
            rid = v.get("resourceId")
            contents = v.get("property-contents", {})
            items = contents.get("property-content", []) if isinstance(contents, dict) else []
            rec = {}
            for it in items:
                key = it.get("statKey") or (it.get("statKey", {}) or {}).get("key")
                vals = it.get("values") or it.get("data") or []
                if not vals:
                    continue
                try:
                    num = float(vals[-1])
                except (TypeError, ValueError):
                    continue
                if key == "config|hardware|numCpu":
                    rec["vcpu"] = int(num)
                elif key == "config|hardware|memoryKB":
                    rec["memGB"] = round(num / 1024 / 1024, 1)
            if rec:
                sizing[rid] = rec
        return sizing

    # vSAN 사용률·resync 질문. 이 값들은 vSphere 클러스터가 아니라 vSAN 수집
    # 어댑터의 "vSAN Cluster(<클러스터>)" 객체(VirtualSANDCCluster)에 있다
    # (2026-10-07 9.1.1 실환경 확인). 감지가 없을 때는 "클러스터" 낱말만 잡혀
    # 클러스터 목록(health/state)이 사용률·resync 의 답처럼 나갔다.
    _VSAN_WORDS = ("vsan", "브이샌")
    _VSAN_ASK_WORDS = ("사용률", "사용량", "용량", "capacity", "usage", "used",
                       "resync", "리싱크", "재동기화", "동기화")
    # 맨 "동기화" 는 resync 다("vSAN 동기화 진행 중인 객체 있어?", "vsan 동기화 현황"). 한때
    # 뺐더니 이 질문들이 처리하지 못함으로 떨어졌다(QA 2026-10-16 2차). 다만 시간 동기화는
    # resync 가 아니다 -- "vSAN 호스트 시간 동기화 상태", "vsan 클러스터 NTP 동기화" 가 resync
    # 표로 나갔다(QA 2026-10-16). 그래서 시각 낱말이 함께 있으면 맨 "동기화" 만으로는 잡지 않는다.
    # ("재동기화"·"resync" 처럼 분명한 낱말은 시각 낱말이 있어도 resync 다.)
    _VSAN_TIME_WORDS = ("시간", "시각", "ntp", "time", "clock", "chrony")
    # 걸리는 시간을 묻는 말. 여기의 "시간" 은 시계가 아니라 resync 기간이다.
    _VSAN_DURATION = re.compile(r"(?:남은|예상|소요|완료)\s*시간|시간\s*(?:이\s*)?(?:얼마나\s*)?걸[려리]")

    # "vSAN 상태" 는 vSAN 클러스터 자체의 상태다 -- 낱말 목록에 없어 no route 였고, "vSAN 클러스터 상태 보여줘" 는
    # 클러스터 목록(ClusterComputeResource GREEN)이 원시 JSON 으로 나갔다. 158 의 vSAN Cluster 는 RED 였다(#350).
    # vSAN 바로 뒤(클러스터·조사만 끼어)의 상태 낱말만 본다 -- "vSAN 디스크 상태" 는 클러스터 표의 답이 아니고,
    # 헬스 체크·테스트 결과는 vCenter 의 vSAN 헬스 서비스 몫이다.
    # "vSAN 상태" is the vSAN cluster's own state: no route before, and "vSAN 클러스터 상태 보여줘" sent the
    # compute cluster list (GREEN) as raw JSON while 158's vSAN Cluster was RED (#350). Only a state word right
    # after vSAN counts; disk state and health-check results are other answers.
    _VSAN_HEALTH = re.compile(r"(?:(?<![a-z0-9-])vsan(?![a-z0-9])|브이샌)\s*(?:클러스터|cluster)?\s*(?:의|은|는|이|가)?\s*"
                              r"(?:상태|status|health|헬스|건강)(?!\s*(?:체크|check|테스트|test|진단|검사))")

    _VSAN_WHY = re.compile(r"이유|원인|왜|어째서|빨간|빨개|노란|노래|(?<![a-z])(?:red|yellow|orange|why)(?![a-z])")

    def _asks_vsan_usage_or_resync(self, request: str) -> bool:
        low = request.lower()
        if not any(w in low for w in self._VSAN_WORDS):
            return False
        hits = [w for w in self._VSAN_ASK_WORDS if w in low]
        if not hits:
            # "vSAN 상태가 빨간 이유" 는 상태 표가 아니라 원인 질문이다(건강 이유 경로, test_fix1026).
            # "why is vSAN red" is a cause question for the health-reason path, not the state table.
            return bool(self._VSAN_HEALTH.search(low)) and not self._VSAN_WHY.search(low)
        # "재동기화" 안에도 "동기화" 가 들어 있으므로, 맨 "동기화" 하나만 잡힌 경우만 따로 본다.
        # "남은 시간" 은 resync 의 남은 시간이지 시계가 아니라서 시각 낱말로 치지 않는다.
        # "완료 예상 시간", "소요 시간", "얼마나 시간 걸려?" 도 같은 질문(resync 가 얼마나 걸리나)인데
        # "남은 시간" 만 빼 주어서 처리하지 못함으로 떨어졌다(QA 2026-10-16 3차).
        if set(hits) == {"동기화"}:
            rest = self._VSAN_DURATION.sub(" ", low)
            if any(w in rest for w in self._VSAN_TIME_WORDS):
                return False
        return True
    # (열 이름, statKey, 변환). 열 이름에 단위를 넣는다 -- 지표가 여러 개라
    # 행 하나에 "단위" 열 하나로는 못 적는다.
    _VSAN_STATS = (
        ("사용률(%)", "vsan|diskSpace|diskSpaceUsed", 1),
        ("사용량(GB)", "vsan|diskSpace|usedDiskSpace", 1),
        ("Resync 개체", "vsan|resync|resyncingObjects", 1),
        ("Resync 남은 데이터(GB)", "vsan|resync|bytesLeftToResync", 1 / 1024 ** 3),
    )
    _VSAN_RESYNC_STATUS = "vsan|resync|status"

    @_offers("vsan")
    async def _vsan_query(self, request: str, budget):
        """vSAN 클러스터마다 사용률·사용량·resync 상태를 한 줄로.

        최신값은 지표마다 따로 묻는다. 한 번에 여러 지표를 물으면 응답의
        statKey.key 가 redact 의 "key" 규칙에 가려져 어느 값이 어느 지표인지
        알 수 없다. 그래도 tool 호출은 한 번이다."""
        listing = await self.invoke_api(
            "getResources", query={"resourceKind": "VirtualSANDCCluster"},
            limit=50, budget=200000)
        records = _as_records(listing.get("data"))
        id_to_name = {(r.get("id") or r.get("identifier")): (r.get("name") or "")
                      for r in records if (r.get("id") or r.get("identifier"))}
        if not id_to_name:
            return {"error": "not_found",
                    "detail": ("vSAN Cluster 객체(VirtualSANDCCluster)를 찾지 못했습니다. "
                               "vSAN 수집(vSAN data): Operations 0건 -- 사용률·resync N/A."),
                    "next_step": "Operations 의 vSAN 수집 설정을 확인해 달라고 안내."}
        ids = list(id_to_name)
        rows = {rid: {"이름": nm} for rid, nm in id_to_name.items()}
        # 상태를 물었으면 vSAN Cluster 객체의 Operations 건강(목록에 이미 있다 -- 호출이 늘지 않는다)을 열과 첫 줄에.
        # 사용률·resync 만 물은 답은 전과 같다.
        # Asked for the state: the vSAN Cluster object's Operations health (already in the listing, no extra call)
        # goes in a column and the head line; a usage/resync answer stays as it was.
        health = {}
        if self._VSAN_HEALTH.search(request.lower()):
            health = {(r.get("id") or r.get("identifier")): str(r.get("health") or "").upper()
                      for r in records if (r.get("id") or r.get("identifier")) in rows}
            for rid, h in health.items():
                rows[rid]["건강(Health)"] = h or "-"
        latest_op = self.index.get("post_suite_api_api_resources_stats_latest_query")
        for col, key, scale in self._VSAN_STATS:
            if latest_op is None:
                break
            out = await self.invoke_api(
                latest_op.op_id,
                body={"resourceId": ids, "statKey": [key], "currentOnly": True},
                budget=500000)
            data = out.get("data")
            for v in (data.get("values") or []) if isinstance(data, dict) else []:
                sl = v.get("stat-list", {})
                for s in (sl.get("stat", []) if isinstance(sl, dict) else []):
                    nums = [x for x in (s.get("data") or []) if isinstance(x, (int, float))]
                    if nums and v.get("resourceId") in rows:
                        rows[v["resourceId"]][col] = round(nums[-1] * scale, 2)
        # resync 상태는 지표가 아니라 속성("Not running" 등)이다.
        prop_op = (self.index.get("queryLatestPropertiesOfResources")
                   or self.index.get("post_suite_api_api_resources_properties_latest_query"))
        if prop_op is not None:
            out = await self.invoke_api(
                prop_op.op_id,
                body={"resourceIds": ids, "propertyKeys": [self._VSAN_RESYNC_STATUS]},
                budget=200000)
            data = out.get("data")
            for v in (data.get("values") or []) if isinstance(data, dict) else []:
                contents = v.get("property-contents", {})
                for it in (contents.get("property-content", []) if isinstance(contents, dict) else []):
                    vals = it.get("values") or []
                    if vals and v.get("resourceId") in rows:
                        rows[v["resourceId"]]["Resync 상태"] = vals[-1]
        kept = list(rows.values())
        missing = [c for c, _, _ in self._VSAN_STATS
                   if not any(c in r for r in kept)]
        # 완성된 답(한국어 + 괄호 영어). 재료만 줬더니 gemma 가 표를 직접 그렸다(2026-10-12 캡처
        # 6번) -- 다른 답처럼 서버가 쓴다. 부정문("resync 가 없다는 뜻") 대신 진행 중 개수를 숫자로.
        resyncing = sum(1 for r in kept if (r.get("Resync 개체") or 0) > 0
                        or (r.get("Resync 남은 데이터(GB)") or 0) > 0)
        # 첫 줄은 짧게(2026-10-13 자동 대조: "최신값(latest)" 을 "최신" 으로 줄여 썼다).
        colours = [h for h in health.values() if h]
        tally = ", ".join(f"{c} {colours.count(c)}" for c in ("RED", "ORANGE", "YELLOW", "GREEN", "GREY") if c in colours)
        note = (f"vSAN 클러스터 {len(kept)}개" + (f" -- 건강(Health) {tally}" if tally else "")
                + f", Resync 진행 중 {resyncing}개입니다."
                + (f" 값 없는 항목(no data): {', '.join(missing)}." if missing else ""))
        used = {"op_id": latest_op.op_id if latest_op else None,
                "resourceKind": "VirtualSANDCCluster",
                "statKeys": [k for _, k, _ in self._VSAN_STATS] + [self._VSAN_RESYNC_STATUS]}

        def build(kept_rows, dropped):
            line = note + (f" 표시(shown) {len(kept_rows)}/{len(kept)}." if dropped else "")
            # reply 만 -- data·note 는 같은 내용을 한 번 더 실어 963자가 되었고, 추천 질문이
            # 들어갈 자리가 없었다(2026-10-12 캡처 6번).
            return {"status": "ok", "ok": True,
                    "reply": self._reply_with_table(line, kept_rows), "used": used}
        return self._fit_items(kept, build)

    # HA / Admission Control 질문. "슬롯 방식과 퍼센트 방식 중 우리 환경에
    # 어느 쪽이 맞아?" 에 모델이 tool 을 아예 안 불렀다(2026-10-07). 사실(현재
    # 설정, 여유, 호스트 구성)은 Operations 에 있으므로 여기서 주고, 어느 방식이
    # 맞는지의 판단은 문서·권고 지식이라 vCenter MCP 로 넘긴다.
    _HA_WORDS = ("admission", "어드미션", "슬롯", "slot", "failover", "페일오버",
                 "고가용성", "vsphere ha", "ha 설정", "ha설정", "ha 구성", "ha 정책")
    _HA_PROPS = (
        ("HA", "configuration|dasConfig|enabled"),
        ("Admission Control", "configuration|dasConfig|admissionControlEnabled"),
        ("허용 호스트 장애(대)", "configuration|dasConfig|hostFailoverLevel"),
        ("예약 CPU(%)", "configuration|dasConfig|cpuFailoverPercent"),
        ("예약 메모리(%)", "configuration|dasConfig|memFailoverPercent"),
    )
    _HA_STATS = (
        ("현재 여유 CPU(%)", "configuration|dasConfig|currentCpuFailoverResourcesPercent"),
        ("현재 여유 메모리(%)", "configuration|dasConfig|currentMemoryFailoverResourcesPercent"),
        ("호스트 수", "summary|total_number_hosts"),
    )

    def _asks_about_ha(self, request: str) -> bool:
        """HA / Admission Control 설정을 묻는 질문인지. "ha" 두 글자만으로는
        다른 낱말에 섞이므로(chart 등) 낱말 경계로 본다."""
        import re
        low = request.lower()
        return (any(w in low for w in self._HA_WORDS)
                or re.search(r"(?<![a-z])ha(?![a-z])", low) is not None)

    @staticmethod
    def _ha_row(name: str, r: dict) -> list:
        """한 클러스터의 HA 판단 근거를 [{"항목", "값"}] 세로 표로, 규칙에 따른
        '판단' 을 마지막 행에.

        규칙(VMware 의 일반 권고를 이 데이터로 옮긴 것):
          슬롯 추정이 켜진 VM 수보다 적음 -> 퍼센트. 슬롯 방식이면 VM 을 다 못 켠다
          예약 VM 없음                    -> 퍼센트. 슬롯은 기본 최소 크기로 낙관적
          예약 VM 이 25% 이하             -> 퍼센트. 슬롯이 최대 예약 크기로 과소 산정
          그 밖                           -> 슬롯도 가능. 호스트 크기가 다르면 퍼센트
        모델에게 판단을 맡겼더니 "vCenter 권장 사항에 따르면" 을 지어냈다
        (2026-10-07). 결론은 서버가 규칙으로 내고 근거를 함께 싣는다.

        슬롯 추정: 슬롯 크기 = 켜진 VM 의 최대 CPU·메모리 예약. 호스트마다
        min(가용 CPU ÷ 슬롯 CPU, 가용 메모리 ÷ 슬롯 메모리) 개, 장애 허용 대수만큼
        슬롯이 가장 많은 호스트를 뺀다. VM 오버헤드는 넣지 않아 실제보다 조금
        많게 나온다(그래도 ks-mgmt-cl01 은 CPU 28.8 GHz 때문에 호스트당 3개)."""
        # 한국어 + 괄호 영어로 쓴다(2026-10-12 사용자 선택). 한국어만 줬더니 gemma 가
        # "장애 대비 후 남는 용량" 을 "장비 대비 훌훌은 용량", "켜짐" 을 "커스텀", "최대 예약"
        # 을 "최후 경고" 로 적고 결론 "퍼센트 방식" 을 "슬롯 방식" 으로 뒤집었다. 영어만 주니
        # 정확했지만 사용자가 한국어를 원했다 -- 결론은 영어 낱말(PERCENTAGE/SLOT)이 기준.
        # "클러스터"·"판단" 은 render 가 찾는 내부 키라 그대로 둔다.
        items = [("클러스터", name)]
        if r.get("HA") == "꺼짐":
            items.append(("현재 설정(Current policy)", "HA 꺼짐(disabled)"))
        elif r.get("Admission Control") == "꺼짐":
            items.append(("현재 설정(Current policy)", "Admission Control 꺼짐(disabled)"))
        elif "예약 CPU(%)" in r or "예약 메모리(%)" in r:
            # 영어로 -- "추정" -> "차정", "호스트 1대 장애 허용" -> "클러스터 1대 장애 허용"
            # 으로 옮겨졌다(2026-10-12 캡처 9번, 두 번).
            items.append(("현재 설정(Current policy)",
                          (f"PERCENTAGE (estimated), host failures tolerated: {r.get('허용 호스트 장애(대)', '?')}, "
                           f"CPU {r.get('예약 CPU(%)', '?')}% / MEM {r.get('예약 메모리(%)', '?')}% 예약(reserved)")))
        if "현재 여유 CPU(%)" in r or "현재 여유 메모리(%)" in r:
            # "여유" 만 적었더니 qwen 이 사용률로 읽었다(2026-10-07) -- "not usage" 를 값에.
            items.append(("장애 후 여유(Failover headroom)",
                          f"CPU {r.get('현재 여유 CPU(%)', '?')}% / MEM {r.get('현재 여유 메모리(%)', '?')}% "
                          f"여유(free)"))
        sizes = r.get("hosts_gb") or []
        uneven = len(set(sizes)) > 1
        if sizes:
            items.append(("호스트(Hosts)", f"{len(sizes)}대 (MEM " + ", ".join(
                f"{gb} GB {sizes.count(gb)}대" for gb in sorted(set(sizes), reverse=True)) + ")"))
        n_vm, n_on = r.get("vms", 0), r.get("vms_on", 0)
        cpu_n, cpu_max, cpu_vm = r.get("cpu_res", (0, 0, None))
        mem_n, mem_max, mem_vm = r.get("mem_res", (0, 0, None))
        if n_vm:
            items.append(("VM(VMs)", f"powered-on {n_on} / total {n_vm}, "
                                     f"예약 VM(reserved): MEM {mem_n}, CPU {cpu_n}"))
            if mem_n and cpu_n and mem_vm == cpu_vm:
                items.append(("최대 예약(Max reservation)", f"CPU {cpu_max:g} GHz, MEM {mem_max:g} GB ({mem_vm})"))
            elif mem_n or cpu_n:
                items.append(("최대 예약(Max reservation)", ", ".join(
                    ([f"CPU {cpu_max:g} GHz ({cpu_vm})"] if cpu_n else [])
                    + ([f"MEM {mem_max:g} GB ({mem_vm})"] if mem_n else []))))
        # 슬롯 추정 -- 예약이 있을 때만(없으면 기본 최소 슬롯이라 숫자가 뜻이 없다).
        usable = None
        caps = r.get("host_caps") or []
        if caps and (cpu_n or mem_n):
            per_host = sorted((min(int(c // cpu_max) if cpu_n else 10 ** 6,
                                   int(m // mem_max) if mem_n else 10 ** 6)
                               for c, m in caps), reverse=True)
            tolerate = int(r.get("허용 호스트 장애(대)", 1) or 1)
            usable = sum(per_host[tolerate:])
            # 방향까지 값에 쓴다 -- qwen 이 "오버헤드 미포함이라 과소평가" 로 거꾸로
            # 읽었다. 오버헤드를 빼고 셌으니 실제 슬롯은 더 적다.
            items.append(("슬롯(Slot estimate)",
                          f"호스트당 {'/'.join(map(str, per_host))} 슬롯, 장애 후 ~{usable} 슬롯 = "
                          f"최대 VM ~{usable}대(max ~{usable} VMs) "
                          f"(overhead excluded, actual fewer)"))
        reserved = max(mem_n, cpu_n)
        also = (" Host sizes differ."
                if uneven else "")
        if not n_vm:
            verdict = "판단 보류(N/A) -- VM 예약 정보 0건(no data)"
        elif usable is not None and usable < n_on:
            verdict = (f"퍼센트 방식(PERCENTAGE). 슬롯 방식(SLOT)이면 VM ~{usable}대 vs powered-on VM {n_on}대."
                       + also)
        elif reserved == 0:
            verdict = ("퍼센트 방식(PERCENTAGE). 예약 VM 0대(no reservation) -- 슬롯 방식(SLOT)은 최소 "
                       "슬롯 크기로 계산해 낙관적(too optimistic)." + also)
        elif reserved <= max(n_on, 1) * 0.25:
            verdict = ("퍼센트 방식(PERCENTAGE). 예약 VM 은 소수인데 최대 예약이 큼 -- 슬롯 방식(SLOT)은 "
                       "모든 슬롯을 그 크기로 계산해 슬롯이 모자람(undercounts)." + also)
        else:
            verdict = ("슬롯(SLOT) 또는 퍼센트(PERCENTAGE) 둘 다 가능. 예약이 여러 VM 에 걸림."
                       + (" Host sizes differ."
                          if uneven else ""))
        items.append(("판단", verdict))
        return [{"항목": k, "값": v} for k, v in items]

    async def _latest_props(self, ids, keys) -> dict:
        """id -> {속성키: 마지막 값}. 속성 응답의 statKey 는 문자열이라 redact 의
        "key" 규칙에 안 가린다(지표 응답과 달리 여러 키를 한 번에 물어도 된다)."""
        prop_op = (self.index.get("queryLatestPropertiesOfResources")
                   or self.index.get("post_suite_api_api_resources_properties_latest_query"))
        got = {}
        if prop_op is None or not ids:
            return got
        out = await self.invoke_api(prop_op.op_id,
                                    body={"resourceIds": list(ids), "propertyKeys": list(keys)},
                                    budget=500000)
        data = out.get("data")
        for v in (data.get("values") or []) if isinstance(data, dict) else []:
            contents = v.get("property-contents", {})
            for it in (contents.get("property-content", []) if isinstance(contents, dict) else []):
                vals = it.get("values") or it.get("data") or []
                if vals and isinstance(it.get("statKey"), str):
                    got.setdefault(v.get("resourceId"), {})[it["statKey"]] = vals[-1]
        return got

    async def _relationship(self, rid, rel: str) -> Dict[str, Any]:
        """관계 조회 하나(rel: parents/children). _REL_CACHE 범위 안이면 같은 (rid, rel) 은 한 번만 부른다.
        꺼낼 때 복사한다 -- topology.refresh_health 가 레코드에 건강 값을 써 넣는다."""
        cache = _REL_CACHE.get()
        key = (str(rid), rel)
        if cache is not None and key in cache:
            return copy.deepcopy(cache[key])
        out = await self.invoke_api("getRelationship", path_params={"id": rid, "relationshipType": rel},
                                    budget=500000)
        if cache is not None and not self._read_failed(out):
            cache[key] = copy.deepcopy(out)
        return out

    async def _fleet_of(self, rid) -> str:
        """VCF 인스턴스가 속한 VCF 플릿 이름. Operations 관계는 플릿 -> 인스턴스 -> 관리·워크로드 도메인
        순이다(2026-10-16 사용자 확인). 종류 이름에 fleet 이 들었거나 VCFWorld 인 부모. 없거나 조회가
        실패하면 "" -- 버전 표는 그대로 낸다."""
        out = await self._relationship(rid, "parents")
        for r in _as_records(out.get("data")):
            # 랩(9.1.1, 2026-10-16 fleet-probe): 인스턴스의 부모는 Universe 와 VCF World(VCFWorld) 뿐이다.
            # Operations 하나가 플릿 하나를 보므로 VCFWorld 를 플릿으로 읽는다.
            if re.search(r"fleet|vcfworld", str(r.get("kind") or "").lower()) and r.get("name"):
                return str(r["name"])
        return ""

    async def _children(self, rid, kinds) -> dict:
        """rid 의 자식 중 종류가 kinds 에 드는 것: id -> 이름."""
        return (await self._children_checked(rid, kinds))[0]

    @staticmethod
    def _read_failed(out: Dict[str, Any]) -> str:
        """조회가 실패했으면 이유(짧게), 아니면 "". _alert_read_failed 와 같은 기준."""
        status = out.get("status")
        if not out.get("error") and out.get("ok", True) and not (isinstance(status, int) and status >= 400):
            return ""
        return str(out.get("detail") or out.get("error") or f"HTTP {status}")[:80]

    async def _children_checked(self, rid, kinds):
        """(_children 의 결과, 실패 이유 또는 ""). _children 은 실패를 빈 dict 로 돌려 "자식 0개" 와
        구별이 안 된다 -- 버전 표에서 관계 조회 500 이 "도메인 0개" 로 나갔다(QA 2026-10-16)."""
        out = await self._relationship(rid, "children")
        why = self._read_failed(out)
        if why:
            return {}, why
        return ({(r.get("id") or r.get("identifier")): r.get("name")
                 for r in _as_records(out.get("data"))
                 if r.get("kind") in kinds and (r.get("id") or r.get("identifier"))}, "")

    # "GPU 호스트별 vGPU 프로파일 할당 현황" -- 카탈로그는 "vGPU 를 쓰는 VM 수" 한 열만
    # 냈다(2026-10-08 질문 15). 호스트에는 GPU 장치(gpu:<PCI>|device_name 등)와 GPU
    # 메모리, VM 에는 vGPU 프로파일(vgpu:<n>|vgpu_profile_name)이 속성으로 있다 --
    # 키에 장치 번호가 붙어 카탈로그의 "vgpu|vgpu_profile_name" 으로는 값이 안 온다.
    _GPU_WORDS = ("gpu", "그래픽", "nvidia", "l40s", "h100", "h200", "a100", "vram")
    # 메모리 낱말도 -- "GPU 메모리 사용률이 가장 높은 호스트" 가 호스트 일반 메모리(RAM) 순위로
    # 나갔다(2026-10-12). GPU 메모리는 이 경로의 "GPU 메모리 예약" 열에 있다.
    _GPU_ASK_WORDS = ("프로파일", "profile", "할당", "배정", "allocation", "현황",
                      "메모리", "memory", "vram", "framebuffer", "프레임버퍼")

    # "현재 사용중인 gpu 보여줘" 가 no_match(confident match 0건)였다(2026-10-15 랩). 사용 중인
    # GPU = GPU 를 가진 호스트와 vGPU 를 쓰는 VM 이므로 이 표가 답이다. 목록 낱말은 지표·알림·순위
    # 낱말이 없을 때만 -- "GPU 사용률이 가장 높은 VM 보여줘", "GPU 알림 보여줘" 는 각자 경로로.
    _GPU_LIST_WORDS = ("사용중", "사용 중", "쓰고 있", "in use", "목록", "리스트", "list",
                       "보여", "show", "상태", "status", "정보", "어떤", "무슨", "종류", "모델", "장착",
                       "inventory", "인벤토리", "달린", "붙은", "있는", "have", "있어", "있나",
                       "몇 장", "몇장")
    # 장애·문제를 묻는 문장은 장비 목록이 답이 아니다. "GPU 장애 있어?" 가 알림 경로에서
    # 이 표로 바뀌어 "GPU 호스트 4대가 있습니다" 를 이상 없음처럼 읽게 했다(QA 2026-10-15).
    _GPU_FAULT_RE = re.compile(
        r"장애|에러|오류|경고|error|fault|\bfail(?!over)|실패|문제|고장|괜찮|xid|problem|issue"
        r"|\bdown\b|다운|죽은|죽었|안\s*보|인식\s*(?:이\s*)?안|사라|안\s*잡"
        # "이상" 은 "2장 이상"(≥)이 아닐 때만 비정상
        r"|(?<![\d장개대])(?<![\d장개대]\s)이상(?!\s*(?:장착|인|의))")
    # GPU 모델 이름은 대상(호스트) 이름이 아니다.
    _GPU_MODEL_RE = re.compile(r"\b(?:l40s?|l4|t4|a10g?|a16|a30|a40|a100|h100|h200|b200|rtx\s*\w+)\b")
    _GPU_NOT_LIST = ("사용률", "이용률", "사용량", "utilization", "usage", "추이", "추세", "trend",
                     "온도", "전력", "power", "알림", "알람", "alert", "alarm", "이슈", "가장", "제일", "많이", "얼마나", "부하", "load", "top",
                     "상위", "하위", "높은", "낮은", "예측", "forecast", "용량", "capacity", "%",
                     # 라이선스·드라이버·VIB 는 Operations 의 GPU 표에 없다(QA 2026-10-15).
                     "라이선스", "license", "드라이버", "driver", "vib", "버전", "version")

    # 바꿔 읽는 모델 이름은 GPU 로만 쓰이는 것만. L4/T4/A10 은 "NSX L4 LB", "T4 인스턴스" 처럼
    # 다른 뜻이 흔해 넣지 않는다(QA 2026-10-15).
    # 경계는 영문·숫자·점·하이픈만: \w 는 한글도 포함해 "h200의", "A100은" 이 안 걸렸다
    # (QA 2026-10-15). "H100s", "8xH100" 도 GPU.
    _GPU_ALIAS_RE = re.compile(r"(?<![A-Za-z0-9.-])(?:\d+x)?(?:nvidia|l40s?|a30|a40|a100|h100|h200|b200)s?"
                               r"(?![A-Za-z0-9.-])", re.IGNORECASE)

    def gpu_alias(self, request: str) -> str:
        """GPU 모델 이름만 쓴 문장을 "GPU" 문장으로.

        "h200 사용률 가장 높은 호스트" 가 지표 판정에서 GPU 로 읽히지 않아 CPU 사용률 순위로
        나갔다(QA 2026-10-15). 지표·경로 판정이 모두 "gpu" 낱말을 보므로 입구에서 바꾼다.
        Operations 의 GPU 지표는 모델별로 나뉘지 않아 모델 이름으로 거를 것이 없다.
        이름에 붙은 토큰(esx-a100, l40s.lab, L40S-48Q)은 그대로. 알림 문장도 그대로 -- 주제
        필터가 'gpu' 로 바뀌어 "NVIDIA 알림" 이 이름에 GPU 없는 알림을 0건으로 답할 수 있다."""
        low = (request or "").lower()
        out = request or ""
        if ("gpu" not in low and self._GPU_ALIAS_RE.search(low)
                and not any(w in low for w in ("알림", "알람", "alert", "alarm", "경고", "이슈", "issue",
                                               "장애", "에러", "오류", "error", "fault", "다운", "down"))):
            out = self._GPU_ALIAS_RE.sub("GPU", out)
            out = re.sub(r"\bGPU(?:\s+GPU)+\b", "GPU", out)
        # "GPU의 사용률", "h200의 사용률" -> "GPU 사용률": 지표 낱말("gpu 사용률")이 붙어 있어야
        # 맞는다. 조사가 끼면 호스트 목록이 "사용률을 보일 수 없음" 으로 끝났다(QA 2026-10-15).
        return re.sub(r"(?i)\b(gpu)(?:의|이|가|은|는|을|를)(?=\s)", r"\1", out)

    def _asks_about_gpu(self, request: str) -> bool:
        low = request.lower()
        if not any(w in low for w in self._GPU_WORDS):
            return False
        if any(w in low for w in self._GPU_ASK_WORDS):
            return True
        # 호스트·클러스터를 문장에 쓰면 이 표(전체 GPU 호스트)가 그 대상의 답처럼 읽힌다 --
        # 범위를 거르는 경로가 아니므로 가져가지 않는다(QA 2026-10-15 "esx08 GPU 목록").
        scoped = (any(w in low for w in ("클러스터", "cluster"))
                  or self._host_token(low))
        return (any(w in low for w in self._GPU_LIST_WORDS)
                and not any(w in low for w in self._GPU_NOT_LIST)
                and not self._GPU_FAULT_RE.search(low)
                and not scoped)

    # 가장 크게 할당된 vGPU VM 을 굵게. 네 줄이 같은 모양이면 어느 것이 큰 할당인지 눈으로 세어야
    # 하고, 고객 장표에서 쓰는 모양도 그 줄만 굵다(관리자 11-05). 색은 쓰지 않는다 -- 표 꾸밈 이모지와
    # 달리 굵기는 Open WebUI 와 PPT 양쪽에서 같게 보인다. 표를 만드는 쪽과 떼어 두어 시험할 수 있게 한다.
    # The largest vGPU allocation in bold: four look-alike rows make the reader count GB by eye. No colour --
    # bold reads the same in Open WebUI and in the deck. Kept out of the table builder so it can be tested.
    _GPU_BOLD = ("VM", "vGPU 프로파일(Profile)", "프로파일 메모리(Profile GB)")

    @staticmethod
    def bold_largest_vgpu(vm_rows):
        """The rows holding the largest profile memory, with those cells in markdown bold.

        Every row at the maximum is bolded: picking one of a tie would make "the largest" a false claim
        (rule 1). Nothing is bolded when the rows are all the same size -- every row bold is no emphasis --
        or when no size can be read.
        """
        sizes = []
        for r in vm_rows:
            try:
                sizes.append(float(str(r.get("프로파일 메모리(Profile GB)"))))
            except (TypeError, ValueError):
                sizes.append(None)                       # "-" 는 겨루지 않는다
        known = [x for x in sizes if x is not None]
        if not known or min(known) == max(known):
            return vm_rows
        biggest = max(known)
        for r, size in zip(vm_rows, sizes):
            if size == biggest:
                for col in ToolService._GPU_BOLD:
                    if r.get(col) not in (None, ""):
                        r[col] = f"**{r[col]}**"
        return vm_rows

    @_offers("gpu")
    async def _gpu_query(self, request: str, budget):
        """GPU 호스트마다 GPU 장치·모드·GPU 메모리 예약, vGPU VM 마다 프로파일."""
        hosts = {(r.get("id") or r.get("identifier")): r.get("name")
                 for r in _as_records((await self.invoke_api(
                     "getResources", query={"resourceKind": "HostSystem"}, limit=500,
                     budget=500000)).get("data"))
                 if r.get("id") or r.get("identifier")}
        if not hosts:
            return {"error": "not_found", "detail": "HostSystem 리소스를 찾지 못했습니다."}

        async def latest(key):
            # 지표 응답의 statKey 는 redact 가 가려서 한 번에 한 키씩 묻는다.
            out = await self.invoke_api("post_suite_api_api_resources_stats_latest_query",
                                        body={"resourceId": list(hosts), "statKey": [key]},
                                        budget=500000)
            data = out.get("data")
            got = {}
            for v in (data.get("values") or []) if isinstance(data, dict) else []:
                for s in ((v.get("stat-list") or {}).get("stat") or []):
                    nums = [x for x in (s.get("data") or []) if isinstance(x, (int, float))]
                    if nums:
                        got[v.get("resourceId")] = nums[-1]
            return got

        n_gpu = await latest("gpu|numberOfGPUs")
        gpu_hosts = [rid for rid, n in n_gpu.items() if n and n > 0]
        n_vgpu_vms = await latest("gpu|numberOfVGpuConfiguredVms")
        total_kb = await latest("gpu|total_memory_average")
        reserved_kb = await latest("gpu|mem.reserved_latest")

        prop_op = (self.index.get("getResourceProperties")
                   or self.index.get("get_suite_api_api_resources_id_properties"))
        host_rows = []
        for rid in sorted(gpu_hosts, key=lambda r: hosts.get(r) or ""):
            devices, modes = {}, set()
            if prop_op is not None:
                out = await self.invoke_api(prop_op.op_id, path_params={"id": rid}, budget=200000)
                data = out.get("data")
                for p in (data.get("property") or []) if isinstance(data, dict) else []:
                    name, value = str(p.get("name") or ""), p.get("value")
                    if name.startswith("gpu:") and name.endswith("|device_name"):
                        devices[name.split("|")[0]] = value
                    elif name.startswith("gpu:") and name.endswith("|active_type"):
                        modes.add(str(value))
            models = {}
            for model in devices.values():
                models[model] = models.get(model, 0) + 1
            total, reserved = total_kb.get(rid), reserved_kb.get(rid)
            mem = "-"
            if total:
                gb = lambda kb: f"{kb / 1048576:.1f}".rstrip("0").rstrip(".")
                mem = f"{gb(reserved or 0)} / {gb(total)} GB ({(reserved or 0) / total * 100:.0f}%)"
            host_rows.append({
                "호스트(Host)": hosts.get(rid),
                "GPU": ", ".join(f"{m} x{c}" for m, c in models.items())
                       or f"{int(n_gpu.get(rid, 0))}개",
                "모드(Mode)": ", ".join(sorted(modes)) or "-",
                "GPU 메모리 예약(Reserved, host)": mem,
                "vGPU VM": int(n_vgpu_vms.get(rid, 0))})

        # VM 의 vGPU 프로파일. 장치가 여럿이면 vgpu:0, vgpu:1 ... 로 온다.
        vms = {(r.get("id") or r.get("identifier")): r.get("name")
               for r in _as_records((await self.invoke_api(
                   "getResources", query={"resourceKind": "VirtualMachine"}, limit=2000,
                   budget=500000)).get("data"))
               if r.get("id") or r.get("identifier")}
        # 프로파일 이름은 여러 대상 속성 조회(properties/latest/query)로는 빈 값이 온다
        # (실서버 확인). vGPU 메모리 예약은 오므로 그것으로 vGPU VM 을 고르고, 그
        # VM 들만 속성 전체(GET /resources/{id}/properties)를 읽는다.
        props = await self._latest_props(list(vms), ["vgpu|vgpu_total_mem_reserved",
                                                     "summary|parentHost"])
        vm_rows = []
        for rid, p in props.items():
            if p.get("vgpu|vgpu_total_mem_reserved") in (None, "", 0, 0.0):
                continue
            profiles = []
            if prop_op is not None:
                out = await self.invoke_api(prop_op.op_id, path_params={"id": rid}, budget=200000)
                data = out.get("data")
                profiles = sorted(
                    (str(x.get("name")), str(x.get("value")))
                    for x in ((data.get("property") or []) if isinstance(data, dict) else [])
                    if str(x.get("name") or "").startswith("vgpu:")
                    and str(x.get("name")).endswith("|vgpu_profile_name") and x.get("value"))
                profiles = [v for _, v in profiles]
            if not profiles:
                profiles = ["-"]
            fb = p.get("vgpu|vgpu_total_mem_reserved")
            try:
                fb = f"{float(fb) / 1048576:.0f}"
            except (TypeError, ValueError):
                fb = "-"
            vm_rows.append({"호스트(Host)": p.get("summary|parentHost") or "-", "VM": vms.get(rid, rid),
                            "vGPU 프로파일(Profile)": ", ".join(profiles), "프로파일 메모리(Profile GB)": fb})
        # 두 메모리 열은 Operations 에서 출처가 다르다: 호스트는 GPU 지표(gpu|mem.reserved),
        # VM 은 프로파일 크기. 실서버에서 26.4 GB vs 24+4 GB 로 달라(화면 값과 서버 값은 같음)
        # 같은 것처럼 읽히지 않게 열 이름을 나눴다(2026-10-08).
        vm_rows.sort(key=lambda r: (str(r["호스트(Host)"]), str(r["VM"])))
        # 프로파일 개수를 세기 전에 굵게 한다 -- counts 는 굵힌 글자가 아니라 원래 이름을 세야 한다.
        counted = [dict(r) for r in vm_rows]
        self.bold_largest_vgpu(vm_rows)

        counts = {}
        for r in counted:
            for prof in r["vGPU 프로파일(Profile)"].split(", "):
                counts[prof] = counts.get(prof, 0) + 1
        # 짧게, 한국어 + 괄호 영어. "vGPU 프로파일이 할당된 VM" 에서 gemma 가 "프로파일이" 를
        # 수백 번 반복하며 유니코드 코드로 출력했다(2026-10-12) -- 긴 한국어 구절을 뺀다.
        # 2026-10-13: 첫 줄은 결론만(프로파일 개수는 아래 VM 표에 있다).
        # "GPU 호스트 1/4대" 를 gemma 가 "GPU 1/4개 중" 으로 옮겼다(2026-10-15 랩) -- 분수를 풀어 쓴다.
        head = (f"GPU 가 있는 호스트 {len(host_rows)}대(전체 호스트 {len(hosts)}대), "
                f"vGPU VM {len(vm_rows)}개.")
        used = {"host_stats": ["gpu|numberOfGPUs", "gpu|numberOfVGpuConfiguredVms",
                               "gpu|total_memory_average", "gpu|mem.reserved_latest"],
                # 꺾쇠(<n>) 없이. 이 답에서만 gemma 가 한국어를 \uXXXX 로 썼다(2026-10-12 캡처 15번
                # 두 번, 서버 응답에는 이스케이프 0개). 다른 답에 없는 것이 꺾쇠라 뺀다.
                "vm_property": "vgpu:N|vgpu_profile_name"}
        cap = budget or self.config.max_response_chars

        def render(k):
            line = head + (f" VM 표시 {k}/{len(vm_rows)}." if k < len(vm_rows) else "")
            reply = self._reply_with_table(line, host_rows)
            if vm_rows:
                reply += "\n\n" + self._reply_with_table("vGPU VM:", vm_rows[:k])
            return {"status": "ok", "ok": True, "reply": reply, "used": used}
        k = len(vm_rows)
        result = render(k)
        while k > 1 and wire_len(result) > cap:
            k -= 1
            result = render(k)
        return result

    # ---- GPU 운영 질문(2026-10-14 질문 목록 "GPU 운영 모니터링 TOP 10") ----------------
    # 10개 중 7개가 "모르는 질문(no route)" 이었다. Operations 에 있는 것(실서버 확인):
    #   호스트 지표 -- gpu|utilization_average, gpu|mem.usage_average, gpu|mem.used_average,
    #     gpu|total_memory_average, gpu|power.used_latest, 장치별 gpu:<PCI>|temperature_average
    #   호스트 속성 -- gpu:<PCI>|power_limit, |slowdown_temperature, |shutdown_temperature
    #   VM 지표 -- vgpu|vgpu_total_compute_utilization, 속성 vgpu|vgpu_total_mem_used
    # 없는 것: 프로세스(PID)·작업(job)·소유자, Xid/ECC 오류 카운터, 추론 지연·처리량
    # (PAIS 관리 팩 mpb_pais_http 에는 World 객체만 있다). 없는 것은 0건이라고 적는다.
    _GPU_IDLE_PCT = 5      # "유휴" 기준. 질문에 기준이 없어 정한 값이라 열 이름에 적는다.

    async def _shared_routes(self, request: str, name: str = "", budget=None):
        """질문 종류가 정해진 전용 경로. 세 tool(ops_query·ops_top_n·ops_get_metric)이 여기를
        같이 쓴다 -- gemma 가 고른 tool 에 따라 같은 질문의 답이 달랐다(2026-10-14: "GPU 사용률
        90% 이상 서버" 를 ops_top_n 으로 불러 GPU 경로를 건너뛰었고, 표현 시험 29개 중 4개가
        같은 이유로 틀렸다). 해당 없으면 None -- 각 tool 의 원래 경로로 간다.

        name(대상 이름)이 있으면 그 대상의 지표 질문일 수 있어 목록형 경로(GPU 장치 표,
        vSAN 지연 순위)는 보지 않는다."""
        low = request.lower()
        if (self._asks_about_disconnect(request)
                and not any(w in low for w in ("방법", "절차", "how to", "kb"))):
            return await self._disconnect_query(request, name, budget)
        # "db-01 어제 15시부터 느려졌어": 그 대상의 지표가 T 전후로 달라졌는지(slowdown.py, 이슈 #98 1단계,
        # 2026-10-27 관리자). 시점이 없으면 되묻고, "모르겠어" 면 30일에서 변화점을 찾는다.
        # "db-01 slow since 15:00 yesterday": which of its metrics changed around T (slowdown.py, #98 stage 1).
        # No onset -> ask back; "don't know" -> change-point search over 30 days.
        # "db-01 CPU 히트맵": 요일×시 표(heatmap.py, 이슈 #98, 2026-10-29 관리자). 느림 비교보다 먼저 본다 --
        # "느려진 뒤 히트맵" 같은 문장도 히트맵이다.
        # "db-01 CPU heatmap": the weekday x hour table (heatmap.py, #98). Checked before the slowdown route.
        if heatmap.asks(request, name):
            return await heatmap.answer(self, request, name, budget)
        if slowdown.asks(request, name):
            return await slowdown.answer(self, request, name, budget)
        # "sc-fill01 VM 패킷 드롭 있어?": 그 대상의 수신·송신 드롭 합계(netdrop.py, #418 #410, 2026-11-10 B). 느려짐 뒤에
        # 둔다 -- "느려졌어 … 드롭 있어?" 는 느려짐 비교의 네트워크 층이 답한다. 지표 경로는 드롭 낱말을 거절한다(_UNMAPPED_METRIC).
        # "packet drops on sc-fill01?": rx/tx drop totals (netdrop.py, #418 #410). After slowdown so "slow since … drops?"
        # stays the slowdown's network layer; the metric path itself refuses drop words (_UNMAPPED_METRIC).
        if netdrop.asks(request, name):
            return await netdrop.answer(self, request, name, budget)
        # "ks-mgmt-cl01 vMotion 몇 번 했어?"·"esx08 지난 7일 vMotion 횟수"·"vMotion 추이": 클러스터·호스트의 vMotion 횟수 합계(vmotion.py,
        # #767 O-48, 2026-11-27 B). main 은 no_match 였고 "ks-mgmt-cl01 vMotion 추이" 는 아래 지표 경로가 클러스터 기본 지표(CPU)로 답했다.
        # 받는 문장은 좁다(vmotion.asks) -- 실패 사유·네트워크·MTU·방법 문장은 그대로 지나간다.
        # "how many vMotions on ks-mgmt-cl01?" / "vMotion trend": the period's vMotion count sums of clusters and hosts
        # (vmotion.py, #767 O-48). Main said no_match, and "ks-mgmt-cl01 vMotion 추이" got the cluster's default metric (CPU)
        # from the metric path below. Narrow on purpose (vmotion.asks): failure-reason / network / MTU / how-to sentences pass.
        if vmotion.asks(request, name):
            return await vmotion.answer(self, request, name, budget)
        # 이름 + 추이 낱말의 vMotion 문장이 허용 목록 밖이면 아래 지표 경로가 CPU 표를 낸다 -- 거절로(vmotion.refuses, QA 4차). / Named vMotion trend outside the list: refuse, not the CPU table.
        refused = vmotion.refuses(self, request, name)
        if refused:
            return refused
        # "ks-mgmt-cl01 관계 보여줘": 부모 2단계·자식 2단계를 그림으로(2026-10-20 관리자). 객체 주변 로그 비교는
        # logs_correlate 몫이다(topology._REL_NOT).
        if topology.asks_relations(request, name) and not self._asks_vcf_overview(request):
            out = await topology.relations(self, request, name, budget or self.config.max_response_chars,
                                           chart=self.config.trend_chart == "mermaid")
            if out is not None:
                if out.get("ok"):
                    suggest.offer(out, [], budget or self.config.max_response_chars, wire_len, asked=request)
                return out
        # 대상 없는 "전체 리소스 사용량(CPU, Memory) 추이" -> 클러스터마다 CPU·메모리 추이(overall.py). 세 tool 모두
        # 답할 경로가 없어 159 에서 "대상을 지정해 달라" 로 끝났다(2026-10-21).
        if overall.asks(self, request, name):
            return await overall.answer(self, request, budget)
        # "사용률이 높은 데이터스토어에 있는 vm들" -> 사용률(%) 순위 + 1위의 VM(ds_vms.py). ops_top_n 이 사용량(GB)
        # 순위만 내고 VM 은 빠졌다(159 Open WebUI 2026-10-23).
        if not name and ds_vms.asks(request):
            out = await ds_vms.answer(self, request, budget)
            if out is not None:
                return out
        # "ks-mgmt-cl01 의 VM CPU top 5" 를 모델이 name="ks-mgmt-cl01" 로 보내면 아래 지표 경로가 클러스터
        # 자신의 CPU 를 답한다. VM 순위를 묻고 name 이 클러스터·호스트면 그 안의 VM 순위로(scope.py).
        if name:
            out = await scope.ranking_in_named(self, request, name, budget)
            if out is not None:
                return out
        if ((self._asks_alert_detail(request) or self._asks_license_alert(request))
                and self.index.get("getAlertDefinitions") is not None):
            out = await self._alert_detail_query(request, budget, name)
            if out is not None:
                return out
        if self._asks_alert_fix(request) and self.index.get("getAlertDefinitions") is not None:
            out = await self._alert_fix_query(request, budget)
            if out is not None:
                return out
        out = await self._capacity_routes(request, name, budget)
        if out is not None:
            return out
        if any(w in low for w in self._CERT_WORDS):
            out = await self._certificate_query(request, name, budget)
            if out is not None:
                return out
        if self._asks_license(request) and self.index.get("getLicenseInfo") is not None:
            out = await self._license_query(request, budget, name)
            if out is not None:
                return out
        topic = unsupported_topic(request)
        if topic is None or topic.key != "documentation":
            # 한 호스트의 GPU 지표 추이("esx08 GPU 전력 추이", ops_get_metric(name="esx08",
            # metric="GPU 전력", request="지난 24시간"))는 시계열로. 현재 표나 no_match 가
            # 나갔다(QA 2026-10-15). 대상은 name 인자나 문장의 호스트 이름.
            gpu_key = self._detect_stat_key(request) if any(w in low for w in self._GPU_WORDS) else None
            target = name or self._host_token(low)
            # 순위·임계값·클러스터 문장은 한 대상의 시계열이 아니다 -- name 칸이 채워져 와도
            # ("지난 24시간 GPU 사용률 90% 이상", "GPU 사용률 top5 호스트 지난 24시간", QA 2026-10-15).
            # "%" 는 숫자 뒤일 때만 기준값("사용률(%) 추이", "Memory Usage % 추이" 는 추이),
            # "높은/낮은 시간대" 는 한 호스트의 추이다(QA 2026-10-15).
            ranked = re.search(r"가장|제일|상위|하위|top|bottom|\d+\s*(?:%|퍼센트|이상|이하|초과|미만)"
                               r"|(?:높은|낮은)(?!\s*시간)|많이|적게|클러스터|cluster|순위|rank", low)
            if (gpu_key and gpu_key.startswith("gpu|") and target and not ranked
                    and re.search(r"추이|추세|trend|변화|이력|history|지난|동안|\d+\s*시간|일간|주일|\d+\s*일", low)):
                return await self._metric_query(request, target, gpu_key, budget)
            mode = self._gpu_ops_mode(request)
            # 기준값 없는 사용률 질문은 전체 호스트 순위다. 대상(name)이나 클러스터·평균을 물으면
            # 그 답이 아니다 -- 원래 경로로(2026-10-14 QA: name="esx03" 에 상위 5개가 나갔다).
            if (mode == "util" and not re.search(r"\d+\s*(?:%|퍼센트)", low)
                    and (name or any(w in low for w in ("클러스터", "cluster", "평균", "average")))):
                mode = None
            # 대상이 name 칸으로만 오면 문장에 이름이 없어 overview 로 못 갔다
            # (ops_query(request="GPU 정보", name="esx08") 가 라이선스 op 로, QA 2026-10-15).
            if (mode is None and name and any(w in low for w in self._GPU_WORDS)
                    and re.search(r"정보|상태|현황|목록|보여|알려|지표|메트릭|metric|status|info|show", low)
                    and not re.search(r"할당|배정|프로파일|profile|allocation|알림|알람|alert|alarm", low)):
                mode = "overview"
            if mode is not None:
                return await self._gpu_ops_query(request, mode, budget, name=name)
        if not name and self._asks_about_gpu(request):
            return await self._gpu_query(request, budget)
        # 이름이 온 호출은 한 시계열을 묻는 문장일 때만 -- name + "vSAN 지연 알림 보여줘" 가 알림 길 대신 지연 시계열로 갔다(QA R2-1).
        # With a name only a one-series sentence: name + "vSAN 지연 알림 보여줘" went to the latency series, not the alerts.
        if self._asks_vsan_latency(request) and (not name or (
                self._SERIES_ASK.search(request) and not self._NOT_ONE_SERIES.search(request))):
            out = await self._vsan_latency_query(request, budget, name or "")
            if out is not None:
                return out
        return None

    def _gpu_ops_mode(self, request: str) -> Optional[str]:
        """GPU 운영 질문이면 어떤 표를 낼지. 아니면 None(기존 경로로)."""
        low = request.lower()
        if not any(w in low for w in self._GPU_WORDS):
            return None
        # 알림을 묻는 문장은 알림 경로로 -- "esx08 GPU 온도 알림 있어?" 가 온도 표로 갔다
        # (2026-10-14 evalq G4).
        if any(w in low for w in ("알림", "알람", "경고", "alert", "alarm")):
            return None

        def has(*words):
            return any(w in low for w in words)
        # 한 대상의 GPU 추이("esx08 GPU 전력 추이")는 지표 경로(ops_get_metric)가 맡는다.
        trend = has("추이", "추세", "trend", "변화", "이력", "history", "지난", "동안")
        named = self._host_token(low)
        if has("추론", "inference", "처리량", "throughput"):
            return "inference"
        if has("유휴", "idle", "낮았", "놀고", "놀았", "안 쓰", "쉬고"):
            return "idle"
        if has("작업", "job", "프로세스", "process") and has("top", "상위", "가장 많이", "많이 사용"):
            return "top"
        if has("느린", "느려", "느림", "slow", "병목", "bottleneck"):
            return "slow"
        # 온도는 장치 키(gpu:<PCI>|temperature)라 추이 경로가 없다 -- 추이를 물어도 현재 표.
        if has("온도", "발열", "temperature", "thermal", "쓰로틀", "throttl"):
            return "temp"
        if has("전력", "power", "watt"):
            return "power"
        if has("메모리", "memory", "vram") and has("부족", "프로세스", "process"):
            return "mem"
        # "프로파일 별로 vram 사용률 보여줘" 가 할당 표(_gpu_query: 예약만, 사용 없음)로 갔다
        # (2026-10-15 랩). 사용량·사용률이면 실제 사용(vgpu_total_mem_used) 표로. 한 대상의
        # 추이나 이름이 붙은 문장("esx08 GPU 메모리 사용률")은 원래 경로.
        if (has("vram", "메모리", "memory", "framebuffer", "프레임버퍼")
                and has("사용률", "사용량", "usage", "used", "얼마나", "사용 중", "사용중")
                and not has("추이", "추세", "trend", "변화", "이력", "history")
                and not self._host_token(low)):
            return "mem"
        # "GPU 가용 용량(capacity) 예측해줘" (2026-10-15 랩, 모델이 낸 후속 질문)가 no_match 였다.
        # Operations 호스트 GPU 그룹의 지표를 한 표로(2026-10-15 관리자 화면: Compute Utilization,
        # Memory Usage/Used, Total Memory, Power Used, Number of GPUs, vGPU VMs, 장치 온도).
        # "esx08 GPU 정보/상태" 처럼 호스트 이름이 붙은 문장도 이 표를 그 호스트로 거른다.
        # 할당·프로파일·현황은 할당 표(_gpu_query)가 답이다("GPU 할당 현황 요약", QA 2026-10-15).
        alloc = has("할당", "배정", "프로파일", "profile", "allocation") or (
            has("현황") and not named and not has("지표", "메트릭", "metric", "성능", "performance"))
        if not trend and not alloc and (
                has("지표", "메트릭", "metric", "수치", "성능", "performance", "요약",
                              "summary", "overview", "한눈", "대시보드", "전체 값", "모든 값")
                          or (named and has("정보", "상태", "현황", "목록", "보여", "status", "show",
                                            "info", "알려"))):
            return "overview"
        if has("사용 가능", "사용가능", "available", "할당할 수", "몇 개", "몇개",
               "가용", "여유", "남은", "free", "capacity") or (
                re.search(r"(?<!사)용량", low)
                and not self._host_token(low)):
            # "용량" 은 "사용량" 안에도 있어 앞 글자로 가른다("GPU 용량" 이 다른 op 로 갔다).
            # "esx08 GPU 용량" 처럼 대상이 있으면 전체 표가 아니라 원래 경로로.
            return "capacity"
        if has("사용률", "이용률", "utilization", "usage") and re.search(r"\d+\s*(?:%|퍼센트)", low):
            return "util"
        # 기준값 없는 "현재 GPU 사용량 보여줘" 가 어느 경로에도 안 걸려 no_match 로 끝났다
        # (2026-10-14 bvx-merged). 같은 순위 경로(사용률 높은 순 5개)로 보낸다. 메모리를 묻는
        # 문장은 GPU 메모리 표(_gpu_query)가 맡으므로 여기서 가져가지 않는다.
        # 좁게: 한 대상의 추이("esx08 GPU 사용률")는 ops_get_metric, VM 의 vGPU 는 VM 경로,
        # 순위("가장 높은")는 각 tool 의 원래 경로가 맡는다 -- 그런 문장은 건드리지 않는다.
        if (has("사용률", "이용률", "사용량", "utilization", "usage", "얼마나 쓰", "부하", "load")
                and not has("메모리", "memory", "vram", "프로파일", "profile", "할당",
                            "추이", "추세", "trend", "변화", "이력", "history",
                            "가상머신", "vm", "vgpu", "가장", "top", "상위", "하위", "높은", "낮은", "|")
                and not re.search(r"[a-z][a-z0-9-]*\d", low.replace("gpu", ""))):
            return "util"
        return None

    async def _latest_stat(self, ids, key) -> dict:
        """id -> 그 지표의 마지막 값. 지표 응답의 statKey 는 redact 가 가려 한 키씩 묻는다."""
        got = {}
        if not ids:
            return got
        out = await self.invoke_api("post_suite_api_api_resources_stats_latest_query",
                                    body={"resourceId": list(ids), "statKey": [key]}, budget=500000)
        data = out.get("data")
        for v in (data.get("values") or []) if isinstance(data, dict) else []:
            for s in ((v.get("stat-list") or {}).get("stat") or []):
                nums = [x for x in (s.get("data") or []) if isinstance(x, (int, float))]
                if nums:
                    got[v.get("resourceId")] = nums[-1]
        return got

    async def _gpu_devices(self):
        """GPU 장치마다 한 줄: 호스트·모델·사용률·메모리·온도·전력과 장치의 한계값.
        (장치 목록, 전체 호스트 수)를 돌려준다."""
        hosts = {(r.get("id") or r.get("identifier")): r.get("name")
                 for r in _as_records((await self.invoke_api(
                     "getResources", query={"resourceKind": "HostSystem"}, limit=500,
                     budget=500000)).get("data"))
                 if r.get("id") or r.get("identifier")}
        n_gpu = await self._latest_stat(list(hosts), "gpu|numberOfGPUs")
        gpu_hosts = sorted((rid for rid, n in n_gpu.items() if n and n > 0),
                           key=lambda r: hosts.get(r) or "")
        prop_op = (self.index.get("getResourceProperties")
                   or self.index.get("get_suite_api_api_resources_id_properties"))
        devices = []
        for rid in gpu_hosts:
            props = {}
            if prop_op is not None:
                out = await self.invoke_api(prop_op.op_id, path_params={"id": rid}, budget=200000)
                data = out.get("data")
                for p in (data.get("property") or []) if isinstance(data, dict) else []:
                    pname = str(p.get("name") or "")
                    if pname.startswith("gpu:") and "|" in pname:
                        dev, field = pname.split("|", 1)
                        props.setdefault(dev, {})[field] = p.get("value")
            for dev in sorted(props)[:8]:
                devices.append({"host_id": rid, "host": hosts.get(rid), "dev": dev,
                                "model": props[dev].get("device_name") or dev,
                                "mode": props[dev].get("active_type") or "-",
                                "power_limit": _num(props[dev].get("power_limit")),
                                "slowdown": _num(props[dev].get("slowdown_temperature")),
                                "shutdown": _num(props[dev].get("shutdown_temperature"))})
        # 장치 키(gpu:<PCI>|...)는 호스트마다 다를 수 있어 장치 번호별로 묻는다.
        fields = {"util": "utilization_average", "mem_pct": "mem.usage_average",
                  "mem_used": "mem.used_average", "mem_total": "total_memory_average",
                  "temp": "temperature_average", "power": "power.used_latest"}
        for dev in sorted({d["dev"] for d in devices}):
            ids = [d["host_id"] for d in devices if d["dev"] == dev]
            for field, suffix in fields.items():
                got = await self._latest_stat(ids, f"{dev}|{suffix}")
                for d in devices:
                    if d["dev"] == dev:
                        d[field] = got.get(d["host_id"])
        return devices, len(hosts)

    async def _vgpu_vms(self):
        """vGPU 를 쓰는 VM 마다: 이름·호스트·연산 사용률·vGPU 메모리 사용/예약(KB)."""
        vms = {(r.get("id") or r.get("identifier")): r.get("name")
               for r in _as_records((await self.invoke_api(
                   "getResources", query={"resourceKind": "VirtualMachine"}, limit=2000,
                   budget=500000)).get("data"))
               if r.get("id") or r.get("identifier")}
        props = await self._latest_props(list(vms), ["vgpu|vgpu_total_mem_reserved",
                                                     "vgpu|vgpu_total_mem_used", "summary|parentHost"])
        ids = [rid for rid, p in props.items() if _num(p.get("vgpu|vgpu_total_mem_reserved"))]
        compute = await self._latest_stat(ids, "vgpu|vgpu_total_compute_utilization")
        return [{"id": rid, "vm": vms.get(rid, rid), "host": props[rid].get("summary|parentHost") or "-",
                 "compute": compute.get(rid),
                 "used": _num(props[rid].get("vgpu|vgpu_total_mem_used")),
                 "reserved": _num(props[rid].get("vgpu|vgpu_total_mem_reserved"))} for rid in ids]

    def _alert_name_tokens(self, request: str) -> List[str]:
        """알림 문장 속 이름꼴 낱말 -- "esx08 알림 있어?" 가 전체 ACTIVE 27건으로 나갔다(#391 M12). 따옴표 속 말(알림
        이름 조건)은 보지 않고, 제품·버전 낱말(vsphere8·vcf9 …)은 뺀다. 객체인지는 _alert_objects_named 가 확인한다.
        여기서 3개로 자르지 않는다: 넷째 이름이 말없이 빠졌다(관리자 QA #447 F1) -- 자르는 곳은 _alert_scoped 이고 첫 줄에 적는다.
        The name-like words of an alert sentence (#391 M12). Quoted text (an alert-name filter) and product/version
        words are skipped; _alert_objects_named confirms which are objects. Not cut to 3 here: a fourth name vanished
        without a word (admin QA on #447 F1); _alert_scoped cuts and says so on the first line."""
        text = re.sub(r"[\"'“”‘’][^\"'“”‘’]*[\"'“”‘’]", " ", request or "")
        found: List[str] = []
        for m in self._HEALTH_NAME.finditer(text):
            tok = m.group(1).rstrip(".")
            if re.fullmatch(r"(?:top|bottom|x|pcie|gen|vsphere|vcf|v|esxi|nsx|vsan|l)\d+[a-z]?", tok.lower()):
                continue
            if tok not in found:
                found.append(tok)
        return found

    @staticmethod
    def _said_names(names) -> str:
        """첫 줄이 인용하는 이름들: '·' 로 잇고, 지나치게 긴 이름은 앞뒤만 남긴다.

        "'<name>' 이름의 객체 0개"·"이름 확인 실패" 머리말이 이름을 통째로 되풀이했다. 모델이 `name` 에 문단을 붙여 넣으면(1,211자)
        상한 1,000~2,800 에서 3,036자가 나갔다 -- 머리말은 표를 상한에 맞춘 뒤에 붙어 아무도 재지 않는다(#767 O-39, QA Q699-3).
        Operations 의 객체 이름은 이만큼 길지 않으므로 실제 이름은 잘리지 않고, 글자 수가 인용이 전부가 아님을 알린다.

        The names as the first line quotes them: joined with '·', an over-long one cut to its head and tail.

        The "'<name>' 이름의 객체 0개" / "이름 확인 failed" leads repeated the name whole. A model that pastes a paragraph
        into `name` (1,211 characters) got 3,036 characters back under a cap of 1,000-2,800: the lead is written after
        the table is fitted, so nothing downstream measures it (#767 O-39, QA Q699-3). No object of Operations has a
        name near this long, so a real name is never cut; the count tells the reader the quote is not the whole."""
        return "·".join(n if len(n) <= 80 else f"{n[:40]}…({len(n):,}자)…{n[-12:]}" for n in names)

    @staticmethod
    def _without_names(text: str, names: List[str]) -> str:
        """문장에서 대상 이름을 지운 것(긴 이름부터, 이름 경계에서만). 이름 안의 낱말이 종류("prod-host-a" 의 host)나 알림
        이름 조건("vSAN Cluster(...)" 의 vsan)으로 다시 읽히지 않게 한다(리뷰 R447-1·2).
        The sentence without the target names (longest first, at name boundaries only), so a word inside a name is not
        read again as a kind ("host" in "prod-host-a") or an alert-name filter ("vsan" in "vSAN Cluster(...)")."""
        out = text or ""
        for n in sorted({x for x in names if x}, key=len, reverse=True):
            out = re.sub(rf"(?<![A-Za-z0-9_.\-]){re.escape(n)}(?![A-Za-z0-9_\-])", " ", out, flags=re.I)
        return out

    # `name` 인자에서 종류 낱말과 군말을 걷어 내고 남는 것이 없을 때만 종류다("데이터스토어", "hosts", "ESXi 호스트", "모든 VM",
    # "호스트 알림", "all the hosts", "호스트(host)", "호스트별"). 낱말은 공백·괄호·쉼표로 나눈 조각 전체가 맞아야 한다 --
    # "prod-host-a" 의 host 는 조각이 아니다(리뷰 R447-2). 정해진 꼴 하나(종류 낱말만)로 판정했더니 모델이 붙이는 군말
    # ("호스트 알림", "host alerts", "호스트 목록", "the cluster")이 객체 조회로 가 "객체 0개 -- 전체 알림" 이 됐다(QA 616-2).
    # An argument is a kind only when nothing is left once kind words and filler are taken out. A word must be a whole
    # piece between spaces, brackets and commas, so "host" in "prod-host-a" is none (review R447-2). One fixed shape
    # (kind words only) sent the filler a model adds ("호스트 알림", "host alerts", "the cluster") to the object lookup and
    # answered "no such object -- all alerts" (QA 616-2).
    _ARG_KIND = re.compile(r"(?:데이터스토어|datastores?|호스트|esxi|hosts?|hostsystem|vms?|virtualmachine|가상머신|"
                           r"클러스터|clusters?|clustercomputeresource)(?:들|별)?")
    _ARG_FILLER = re.compile(r"알림|알람|경보|alerts?|alarms?|목록|list|별|각|the|all|every|전체|모든|모두|객체|objects?")
    # 인자가 이름 여럿을 든 꼴(쉼표·세미콜론·and·와/과). 그런 이름의 객체 하나는 없으므로 통째 조회가 헛돈다(QA 616-4).
    # An argument listing several names: no single object has that name, so the whole-name lookup is wasted (QA 616-4).
    _ARG_LIST = re.compile(r"[,;]|\sand\s|[와과]\s+\S|\s[및와과]\s", re.I)

    def _alert_argument_rest(self, name: str) -> str:
        """`name` 인자에서 종류 낱말·군말을 뺀 나머지("esx08 호스트" -> "esx08", "호스트 알림" -> ""). 괄호가 든 인자는 조각이
        모두 종류·군말일 때만 비우고("호스트(host)"), 아니면 손대지 않는다 -- "vSAN Cluster(ks-mgmt-cl01)" 의 Cluster 는
        이름의 일부다(리뷰 R447-1).
        The `name` argument without kind words and filler. A bracketed argument is emptied only when every piece is one
        ("호스트(host)"); otherwise it is left alone: "Cluster" in "vSAN Cluster(ks-mgmt-cl01)" is part of the name."""
        whole = re.sub(r"가상\s+머신", "가상머신", re.sub(r"데이터\s+스토어", "데이터스토어", (name or "").strip()))

        def extra(piece: str) -> bool:
            # 조사·문장부호가 붙은 종류 낱말("호스트의", "Hosts:")도 종류 낱말이다 -- 군말 목록에 "의" 를 더하는 대신(616-R2-5).
            # A kind word with a particle or punctuation is still one, instead of growing the filler list (616-R2-5).
            return bool(self._arg_kind_word(piece) or self._ARG_FILLER.fullmatch(piece.lower()))
        pieces = [x for x in re.split(r"[\s()\[\],·]+", whole) if x]
        if all(extra(x) for x in pieces):
            return ""
        if re.search(r"[()\[\],·]", whole):
            return (name or "").strip()
        return " ".join(x for x in whole.split() if not extra(x))

    # 종류 낱말에 붙는 조사·소유격. 군말 목록(_ARG_FILLER)을 늘리는 대신 낱말에서 이것만 뗀다.
    # Particles and the possessive on a kind word; these are stripped instead of growing the filler list.
    _ARG_KIND_TAIL = r"(?:에서|에는|에도|에게|으로|마다|의|은|는|이|가|을|를|에|와|과|도|만|로|'s|’s)?"

    def _alert_argument_kind(self, name: str) -> Optional[str]:
        """객체로 확인되지 않은 `name` 인자의 낱말 가운데 종류 낱말이 있으면 그 종류. 모델은 종류를 이름 칸에 군말째 넣는다
        ("each host", "호스트 상태", "hosts in cluster") -- 군말 목록에 없는 말이 하나라도 붙으면 "'호스트 상태' 이름의 객체 0개 --
        전체 알림" 이 됐다(QA 616-R2-5, d45f372 는 종류로 답했다). 군말은 다 적을 수 없으므로 목록을 늘리지
        않고, 객체 조회가 빗나간 뒤에 낱말(조사·문장부호를 뗀 것)이 종류 낱말인지만 본다. 하이픈·숫자로 다른 글자와 붙은 것
        ("db-cluster", "host01")은 낱말이 아니라 이름꼴이다 -- 없는 이름은 "객체 0개" 라고 답해야 한다(리뷰 R447-2).
        The kind named by a word of a `name` argument that turned out to be no object. A model puts the kind in the name
        slot with filler; any word missing from the filler list answered "no object '호스트 상태' -- all alerts" (QA 616-R2-5;
        d45f372 answered the kind). No filler list is complete, so none is grown: once the object lookups miss, a word
        (particles and punctuation off) that is a kind word decides. A kind word joined to other characters by a hyphen
        or digits ("db-cluster", "host01") is a name, not a word: a missing name must still say "no such object"."""
        whole = re.sub(r"가상\s+머신", "가상머신", re.sub(r"데이터\s+스토어", "데이터스토어", (name or "").strip().lower()))
        # 이름꼴 낱말이 같이 있으면("esx99 호스트") 그 이름을 물은 것이다 -- 없는 이름을 말없이 호스트 전체로 바꾸지 않는다.
        # With a name-like word beside it ("esx99 호스트") that name was asked: a missing name is not turned into every host.
        if self._ALERT_KIND_OFF.search(whole) or self._arg_has_name_piece(name):
            return None
        pieces = [x for x in re.split(r"[\s()\[\],·;:]+", whole) if x]
        found = [k for k in (self._arg_kind_word(x) for x in pieces) if k]
        return self._alert_kind(" ".join(found)) if found else None

    def _arg_has_name_piece(self, name: str) -> bool:
        """`name` 인자에 이름꼴 조각이 있는가: 이름꼴 낱말(esx08)이거나, 종류 낱말이 아니면서 하이픈·밑줄·점·숫자가 든 조각
        ("db-cluster 클러스터" 의 db-cluster, "SQL Prod 01 VM" 의 01). 있으면 그 이름을 물은 것이다 -- 없는 이름은 "객체 0개"
        라고 답하고(리뷰 R447-2), 종류 낱말을 뺀 나머지도 조회해 볼 값이 있다. 없으면 나머지가 군말인지에 달렸다
        (_arg_rest_is_filler): "호스트 상태" 의 상태는 조회가 헛돌고(#617: 호출 5회), "운영디비 VM" 의 운영디비는 객체 이름이다(QA 618-1).
        Does the `name` argument hold a name-shaped piece: a name-like word (esx08), or a piece that is no kind word and
        has a hyphen, underscore, dot or digit. With one, that name was asked: a missing name answers "no such object"
        (review R447-2) and the remainder without kind words is worth a lookup. Without one it depends on whether the
        remainder is filler (_arg_rest_is_filler): the lookup of "상태" in "호스트 상태" is wasted (#617: 5 calls), while
        "운영디비" in "운영디비 VM" is an object name (QA 618-1)."""
        whole = re.sub(r"가상\s+머신", "가상머신", re.sub(r"데이터\s+스토어", "데이터스토어", (name or "").strip().lower()))
        if self._alert_name_tokens(name or ""):
            return True
        return any(re.search(r"[-_.\d]", x.strip(".?!:")) for x in re.split(r"[\s()\[\],·;:]+", whole)
                   if x and not self._arg_kind_word(x))

    # 종류 낱말 옆에 흔히 붙는 군말 가운데 위 목록들(_ARG_FILLER, _TOPIC_STOP, _TOPIC_QUIET)에 없는 것. 이 목록은 호출 한 번을
    # 아낄 뿐 답을 정하지 않는다 -- 빠진 군말은 조회가 한 번 빗나가고 같은 답이 나온다. 그래서 다 적지 못해도 틀린 답은 없다.
    # Filler seen beside a kind word that the lists above lack. This list only saves a call and decides no answer: a
    # filler word missing here costs one lookup that misses, then the same answer. Incomplete, it still cannot be wrong.
    _ARG_REST_FILLER = re.compile(r"상태|현황|상황|정보|요약|전부|관련|대한|쪽|들|in|of|on|at|by|to|my|is|a|an")

    def _arg_rest_is_filler(self, rest: str) -> bool:
        """종류 낱말을 뺀 나머지가 군말뿐인가("호스트 상태" 의 상태, "each host" 의 each, "hosts in cluster" 의 in). 그러면 객체
        이름일 수 없어 조회하지 않는다(#617 A, 규칙 2). 그 밖의 나머지는 이름일 수 있다 -- 이름꼴 조각(숫자·하이픈)이 있을 때만
        조회했더니 `name="운영디비 VM"` 이 그 VM 이 아니라 VM 전체로 답했다(QA 618-1, 080fcb0 은 그 VM 을 답했다).
        Is the remainder without kind words filler only ("상태" of "호스트 상태", "each" of "each host", "in" of "hosts in
        cluster"). Then it can be no object name and is not looked up (#617 A, rule 2). Any other remainder may be a
        name: looked up only with a name-shaped piece (digit, hyphen), `name="운영디비 VM"` answered for every VM, not
        that VM (QA 618-1; 080fcb0 answered the VM)."""
        def filler(piece: str) -> bool:
            w = piece.strip(".?!:").lower()
            # 글자가 없는 조각("호스트 | 상태" 의 |)은 이름이 아니다 / a piece with no letter or digit ("|") names nothing
            return bool(not re.search(r"\w", w) or self._ARG_FILLER.fullmatch(w) or self._ARG_REST_FILLER.fullmatch(w)
                        or self._TOPIC_STOP.match(w) or self._TOPIC_QUIET.match(w))
        return all(filler(x) for x in re.split(r"[\s()\[\],·;:]+", rest or ""))

    def _arg_kind_word(self, piece: str) -> str:
        """조각이 종류 낱말(+조사)이면 그 종류 낱말, 아니면 "". / The kind word when the piece is one (particle allowed), else ""."""
        m = re.fullmatch(rf"({self._ARG_KIND.pattern}){self._ARG_KIND_TAIL}", piece.strip(".?!:").lower())
        return m.group(1) if m else ""

    def _alert_kind_only(self, name: str) -> bool:
        """`name` 인자가 객체 이름이 아니라 종류 낱말인가. 종류 낱말이 들어 있기만 한 이름("prod-host-a", "nfs-datastore",
        "db-cluster")은 객체 이름이다 -- 이름을 버리고 그 종류 전체로 답했다(리뷰 R447-2).
        Is the `name` argument a kind word, not an object name. A name that merely holds a kind word ("prod-host-a",
        "nfs-datastore", "db-cluster") is an object name: it was dropped and the whole kind answered (review R447-2)."""
        return bool((name or "").strip() and self._alert_kind(name) and not self._alert_argument_rest(name))

    async def _alert_argument_names(self, name: str) -> Tuple[List[str], Dict[str, list]]:
        """`name` 인자 -> (확인할 이름들, 여기서 이미 읽은 객체 조회 {이름: 레코드}). 인자 그대로인 객체가 있으면 그것 하나,
        없으면 종류 낱말·군말을 뺀 나머지("prod-host-a 호스트" -> prod-host-a, 군말뿐인 나머지는 빼고), 그것도 없으면 전처럼 이름꼴 낱말들.
        평범한 이름("esx08", "esx08 호스트")과 이름 여럿을 든 인자는 여기서 조회하지 않고, 통째로 확인한 이름은 그 조회를
        _alert_objects_named 에 넘긴다 -- 같은 이름을 두 번 읽어 호출이 하나 늘었다(QA 616-4, 규칙 2).
        The `name` argument -> (names to confirm, lookups already read here {name: records}): the argument itself when an
        object has exactly that name, else what is left without kind words and filler (unless that is filler only),
        else its name-like words as before. A plain name ("esx08", "esx08 호스트") and an argument listing several names are not looked up here, and a
        lookup that confirmed a name is handed to _alert_objects_named: reading it twice cost one more call (QA 616-4)."""
        whole = (name or "").strip()
        if self._alert_kind_only(whole):
            return [whole], {}
        toks = self._alert_name_tokens(whole)
        rest = self._alert_argument_rest(whole) or whole
        if toks == [rest] or (not toks and rest == whole):
            return toks or [name], {}
        # 이름 여럿: 구분자가 있거나, 조각마다 이름꼴 낱말일 때("esx08 esx09", "esx08/esx09").
        # Several names: a separator, or every piece a name-like word ("esx08 esx09", "esx08/esx09").
        # 종류 낱말·군말이 옆에 있어도 같다("esx08 esx09 호스트") -- 통째·나머지 조회 둘이 헛돌았다(QA 616-R2-7).
        # The same beside kind words and filler ("esx08 esx09 호스트"): the whole and remainder lookups were both wasted.
        # 조사가 붙은 종류 낱말도 같다("esx08 호스트의 데이터스토어") -- 이름꼴 낱말 말고 남는 것이 없으면 그 이름들이다.
        # A kind word with a particle counts too: when nothing but the name-like words is left, those are the names.
        pieces = [x for x in re.split(r"[\s/]+", re.sub(r"가상\s+머신", "가상머신", re.sub(r"데이터\s+스토어", "데이터스토어", whole))) if x]
        names_only = [x for x in pieces if not self._arg_kind_word(x) and not self._ARG_FILLER.fullmatch(x.lower())]
        if self._ARG_LIST.search(whole) or (len(toks) > 1 and toks == pieces) or (toks and toks == names_only):
            return toks or [name], {}
        known: Dict[str, list] = {}
        # 군말뿐인 나머지("호스트 상태" 의 상태, "each host" 의 each)는 조회하지 않는다 -- 159 에서 모델은 `name` 에 객체 이름만
        # 넣었고(30문장 관찰, 2026-11-14) 그런 나머지의 조회는 늘 빗나갔다(#617 A). 그 밖의 나머지는 조회한다: 이름꼴 조각이
        # 있을 때만 조회했더니 숫자·하이픈 없는 이름("운영디비 VM", "VM 운영디비")이 그 객체가 아니라 VM 전체로 답했다(QA 618-1).
        # 종류 답은 알림을 읽고 알림이 걸린 객체만 종류로 거르므로 거기서 이름을 대조할 수 없다 -- 알림이 없는 객체를 "없다" 고
        # 하게 된다. 그래서 값은 조회 한 번이다(없는 이름 "Staging Cluster" 는 080fcb0 처럼 5회, 답은 그대로).
        # A remainder of filler only ("상태" of "호스트 상태") is not looked up: on 159 the model put object names alone in
        # `name` (30 sentences watched) and such a lookup always missed (#617 A). Any other remainder is looked up:
        # done only with a name-shaped piece, a name without digit or hyphen ("운영디비 VM", "VM 운영디비") answered for
        # every VM instead of that object (QA 618-1). The kind answer reads alerts and sorts only the objects that have
        # one by kind, so the name cannot be matched there: an object with no alert would be called missing. Hence
        # the price is one lookup (a missing name, "Staging Cluster", costs 5 calls as in 080fcb0; same answer).
        cands = (whole, rest) if self._arg_has_name_piece(whole) or not self._arg_rest_is_filler(rest) else (whole,)
        for cand in dict.fromkeys(cands):
            # 제품 낱말만 남은 나머지("vSAN Cluster" 의 vSAN)는 객체 이름이 아니다 -- 조회 한 번을 아낀다.
            # A remainder that is only a product word ("vSAN" of "vSAN Cluster") is no object name: one lookup saved.
            if cand != whole and re.fullmatch(self._ALERT_KIND_OFF.pattern, cand.lower()):
                continue
            got = await self.invoke_api("getResources", query={"name": [cand]}, limit=50, budget=200000)
            if self._alert_read_failed(got) is not None:
                continue
            # 못 찾은 조회도 넘긴다 -- 낱말이 없는 인자("vSAN Cluster")는 인자 그대로 다시 확인되므로 같은 조회를 두 번 한다.
            # A miss is handed on too: an argument with no name-like word is confirmed again as itself, the same lookup.
            known[cand] = _as_records(got.get("data"))
            if any(slowdown.name_fits(cand, str(r.get("name") or "")) for r in known[cand]):
                return [cand], known
        return toks or [name], known

    # "<낱말 1~3개>(<name>)" -- 괄호는 낱말에 붙어 있어야 한다(객체 이름의 꼴 "vSAN Cluster(ks-mgmt-cl01)"). 전각 괄호도 같다.
    # "<1-3 words>(<name>)": the bracket touches the word, as in the object name "vSAN Cluster(ks-mgmt-cl01)"; full-width too.
    _ARG_WRAPPED = r"((?:[^\s()（）\[\],]+[ \t]+){{0,2}}[^\s()（）\[\],]+)([(（])[ \t]*{name}[ \t]*([)）])"

    def _wrapped_shape(self, request: str, plain: str):
        """문장에 "<낱말 1~3개>(<plain>)" 꼴이 있고 괄호 앞이 종류 낱말·군말뿐이 아니면 그 match, 아니면 None. 조회 없이 꼴만
        본다 -- 조회(_alert_wrapped_name)와 칩 확인(_alert_sentence_reads)이 같은 판정을 쓰도록 떼어 냈다(사본을 두면 어긋난다).
        The match when the sentence holds "<1-3 words>(<plain>)" and the words before the bracket are not kind words and
        filler only, else None. Shape only, no lookup: split out so the lookup (_alert_wrapped_name) and the chip check
        (_alert_sentence_reads) share one judgement instead of two copies that drift."""
        if not plain or re.search(r"[()（）]", plain):
            return None
        m = re.search(self._ARG_WRAPPED.format(name=re.escape(plain)), request or "", flags=re.I)
        if not m:
            return None
        if all(self._arg_kind_word(w) or self._ARG_FILLER.fullmatch(w.lower()) for w in m.group(1).split()):
            return None
        return m

    async def _alert_wrapped_name(self, request: str, name: str,
                                  unread: Optional[List[Tuple[str, str]]] = None) -> Tuple[str, Dict[str, list], str]:
        """문장에서 `name` 을 괄호로 감싼 더 긴 객체 이름 -> (그 이름, {이름: 레코드}, 문장에 적힌 꼴); 그런 꼴이 없거나 객체가
        없으면 ("", {}, ""). 전각 괄호로 적은 문장은 반각으로 바꿔 묻고(객체 이름은 반각이다) 적힌 꼴을 같이 돌려준다 -- 부르는
        쪽이 문장의 그 자리를 객체 이름으로 바꿔야 이름 안의 낱말(vSAN, Cluster)이 조건·종류로 다시 읽히지 않는다.
        조회는 한 번이다: 가장 짧은 꼴("Cluster(ks-mgmt-cl01)")로 묻고 -- Operations 의 name 조회는 부분 일치라 긴 이름도
        돌아온다 -- 받은 객체 이름이 문장의 낱말 1~3개 + 괄호와 정확히 같을 때만 고른다(긴 것부터). 가장 긴 꼴로 물으면 이름 앞의
        군말("지금 vSAN Cluster(...)")째로 조회해 빗나간다. 앞 낱말이 종류 낱말·군말뿐이면("호스트(esx08)") 이름이 아니라
        설명이므로 조회하지 않는다(규칙 2).
        The longer object name that wraps `name` in brackets in the sentence -> (that name, {name: records}, the text as
        written); ("", {}, "") when the sentence has no such shape or no object is named so. Full-width brackets are
        asked as half-width (object names use those) and the written text is returned too: the caller swaps it for the
        object name, or the words inside the name (vSAN, Cluster) are read again as a filter and a kind. One lookup: the shortest form is asked
        ("Cluster(ks-mgmt-cl01)" -- the Operations name query matches substrings, so the longer name comes back) and a
        returned object is taken only when its name equals 1-3 words of the sentence + the brackets, longest first.
        Asking the longest form would carry a filler word before the name ("지금 vSAN Cluster(...)") and miss. When the
        words before the bracket are kind words and filler only ("호스트(esx08)") they describe, not name: no lookup.
        unread: 조회가 실패하면 (괄호 꼴 이름, 문장에 적힌 꼴) 을 여기 담는다. 실패는 "그런 객체 없음" 이 아니다 -- 둘을 같은 빈손으로 돌려주자 문장 길이
        괄호 안 낱말(컴퓨트 클러스터)에 'vsan' 조건으로 답했고 실패는 어디에도 적히지 않았다(QA 619-3).
        unread: a failed lookup puts (the bracketed name, the text as written) here. A failure is not "no such object": returned as the same empty hand, the
        sentence path answered for the word in the brackets (the compute cluster) with a 'vsan' filter and the failure
        was said nowhere (QA 619-3)."""
        plain = (name or "").strip()
        m = self._wrapped_shape(request, plain)
        if not m:
            return "", {}, ""
        words = m.group(1).split()
        tail = f"({plain})"
        got = await self.invoke_api("getResources", query={"name": [words[-1] + tail]}, limit=50, budget=200000)
        if self._alert_read_failed(got) is not None:
            if unread is not None:
                # 실패한 것은 괄호 꼴 이름의 조회다 -- 괄호 안 낱말만 적으면 그 이름(다른 객체)의 조회가 실패한 것으로 읽힌다.
                # 어디까지가 이름인지는 조회가 돼야 안다. 앞 낱말 가운데 이름일 수 없는 것 -- 군말·종류 낱말, 한글뿐인 낱말
                # ("지금", "과"), 문장의 다른 이름("ks-wld-cl01 과 vSAN Cluster(...)") -- 은 뺀다.
                # What failed is the lookup of the bracketed name: naming the word in the brackets alone reads as that
                # (other) object's lookup failing. How far the name reaches is known only from a lookup, so the leading
                # words that cannot be part of it are left out: filler and kind words, Hangul-only words ("지금", "과"),
                # another name of the sentence ("ks-wld-cl01 과 vSAN Cluster(...)").
                others = {t.lower() for t in self._alert_name_tokens(request or "")}
                for i in range(len(words) - 2, -1, -1):
                    # 기간·심각도 낱말("7일", "24h", "critical")도 이름일 수 없다 -- "지난 7일 vSAN Cluster(ks-mgmt-cl01) 알림 요약은?"
                    # 의 실패가 "'7일 vSAN Cluster(ks-mgmt-cl01)' 이름 확인 실패" 로 적혔다(#658 O-08, R619-10).
                    # Period and severity words cannot be part of the name either: the failure above was written
                    # "'7일 vSAN Cluster(ks-mgmt-cl01)' lookup failed" (#658 O-08, R619-10).
                    if words[i].lower() in others or re.fullmatch(
                            r"[가-힣]+|and|&|\d+(?:[가-힣]+|[a-z]{1,5})|last|past|critical|immediate|warning|info(?:rmation)?",
                            words[i].lower()):
                        words = words[i + 1:]
                        break
                while len(words) > 1 and (self._arg_kind_word(words[0]) or self._ARG_FILLER.fullmatch(words[0].lower())):
                    words = words[1:]
                start = m.start(1) + len(m.group(1)) - len(m.group(1).split(None, len(m.group(1).split()) - len(words))[-1])
                unread.append((" ".join(words) + tail, (request or "")[start:m.end()]))
            return "", {}, ""
        recs = _as_records(got.get("data"))
        for i in range(len(words)):
            cand = " ".join(words[i:]) + tail
            if any(slowdown.name_fits(cand, str(r.get("name") or "")) for r in recs):
                # 적힌 꼴: 고른 낱말부터 닫는 괄호까지 / as written: from the first chosen word to the closing bracket
                start = m.start(1) + len(m.group(1)) - len(m.group(1).split(None, i)[-1]) if i else m.start(1)
                return cand, {cand: recs}, (request or "")[start:m.end()]
        return "", {}, ""

    async def _alert_objects_named(self, names: List[str], known: Optional[Dict[str, list]] = None,
                                   seen: Optional[Dict[str, list]] = None, failed: Optional[List[str]] = None
                                   ) -> Tuple[List[str], List[str], List[str], Set[str]]:
        """이름들을 Operations 객체로 확인 -> (확인된 이름, 조회 실패한 이름, 객체가 없는 이름, 확인된 객체의 종류들).
        문장 속 이름(_alert_objects_in)과 모델이 넘긴 `name` 인자가 같은 확인을 거친다 -- 인자 쪽만 확인 없이 "대상 'esx99'
        알람 0건" 을 냈다(관리자 2차 QA #447, 159 에이전트 경로는 이름 문장 넷 모두 `name` 을 넣었다). 종류는 "esx08 호스트의
        데이터스토어 알림" 처럼 종류 낱말이 이름 아닌 다른 객체를 가리키는지 보려고 돌려준다.
        Confirm names as Operations objects -> (confirmed, lookup failed, no such object, kinds of the confirmed objects).
        The sentence's names and the model's `name` argument go through the same check: the argument alone answered
        "target 'esx99' 0 alerts" unchecked (admin 2nd QA on #447; on 159 the agent passed `name` for all four named
        sentences). The kinds tell whether a kind word ("esx08 호스트의 데이터스토어 알림") names other objects.
        seen: 여기서 읽은(또는 known 으로 받은) 조회를 {이름: 레코드} 로 담아 준다 -- 컴퓨트 클러스터의 vSAN 객체를 같은 조회에서
        찾아 호출을 더하지 않으려는 것이다(_vsan_object_beside). / seen: filled with the lookups read here (or handed in as
        known), {name: records}, so the cluster's vSAN object can be found in the same lookup at no extra call.
        failed: 괄호 꼴 조회(_alert_wrapped_name)가 이미 실패한 이름 -- 다시 묻지 않고 "조회 실패" 로 둔다. 다시 물어 성공하면
        그 이름이 괄호 밖의 객체인 것처럼 답하게 된다(QA 619-3).
        failed: names whose bracketed lookup (_alert_wrapped_name) already failed; they stay "lookup failed" without
        being asked again. A retry that succeeds would answer as if the name stood outside the brackets (QA 619-3)."""
        kept: List[str] = []
        unread: List[str] = []
        missing: List[str] = []
        kinds: Set[str] = set()
        for tok in names:
            if failed and tok in failed:
                unread.append(tok)
                continue
            # known: _alert_argument_names 가 이미 읽은 조회 -- 다시 읽지 않는다(QA 616-4).
            # known: lookups _alert_argument_names already read; not read again (QA 616-4).
            if known and tok in known:
                recs = known[tok]
            else:
                got = await self.invoke_api("getResources", query={"name": [tok]}, limit=50, budget=200000)
                if self._alert_read_failed(got) is not None:
                    unread.append(tok)
                    continue
                recs = _as_records(got.get("data"))
            if seen is not None:
                seen[tok] = recs
            fits = [r for r in recs if slowdown.name_fits(tok, str(r.get("name") or ""))]
            if fits:
                kept.append(tok)
            else:
                # 같은 이름이 없으면 노드 번호를 붙인 이름("ks-nsx9-mgr" -> ks-nsx9-mgr-01·02·03)을 그 대상으로 읽는다 --
                # "객체 0개 -- 전체 알림" 이 NSX 관리자 노드 셋의 알림을 가렸다(관리자 QA #447 F3). 돌려주는 이름이 물은
                # 이름과 다르므로 _alert_scoped 가 첫 줄에 적는다.
                # With no such name, the node-numbered names ("ks-nsx9-mgr" -> ks-nsx9-mgr-01..03) are the target: "no
                # such object -- all alerts" hid the three NSX Manager nodes' alerts (admin QA on #447 F3). The names
                # returned differ from the one asked, so _alert_scoped says so on the first line.
                nodes = self._alert_nodes_of(tok, recs)
                fits = [r for r in recs if str(r.get("name") or "") in nodes]
                if nodes:
                    kept.extend(n for n in nodes if n not in kept)
                else:
                    missing.append(tok)
            kinds.update(str(r.get("kind")) for r in fits if r.get("kind"))
        return kept, unread, missing, kinds

    @staticmethod
    def _alert_nodes_of(tok: str, records) -> List[str]:
        """tok 에 구분자(-·_)와 노드 번호를 붙인 객체 이름들(정렬). 구분자가 있어야 한다 -- "esx1" 이 esx10·esx11 을 가리키면
        다른 호스트의 알림이다(관리자 QA #430 과 같은 사고). / The object names that are tok + a separator (- or _) + a node
        number, sorted. The separator is required: "esx1" meaning esx10 or esx11 would be another host's alerts (#430)."""
        stem = re.escape((tok or "").strip().lower())
        if not stem:
            return []
        return sorted({str(r.get("name")) for r in records
                       if re.fullmatch(stem + r"[-_]\d{1,3}", str(r.get("name") or "").strip().lower().split(".")[0])})

    async def _vsan_object_beside(self, name: str, recs) -> Optional[Dict[str, Any]]:
        """컴퓨트 클러스터 `name` 의 vSAN 을 나타내는 다른 객체 "vSAN Cluster(<name>)" -> {"name", "ids"}; 대상이 컴퓨트 클러스터
        하나가 아니거나 그 객체가 없거나 조회가 실패하면 None.
        #447 뒤로 알림은 이름이 정확히 맞는 객체의 것만 센다. 그래서 "ks-mgmt-cl01 알림 현황" 이 "0건" 인데 같은 클러스터의 vSAN
        객체에는 CRITICAL 2건(vMotion ping)이 있었고, 운영자는 0건을 "이 클러스터는 깨끗하다" 로 읽었다(159 11-14, 관리자 결정).
        두 객체를 합쳐 세지는 않는다(#579 QA F2/F3: 합치면 클러스터의 답이 vSAN 객체의 알림으로 설명된다) -- 있다고만 알린다.
        recs 는 대상 이름을 확인한 조회다. Operations 의 name 조회는 부분 일치라(159, #617 A-2 가 같은 것에 기댄다)
        "vSAN Cluster(ks-mgmt-cl01)" 도 거기 들어 있다 -- 그래서 호출 +0 이고, vSAN 객체가 없는 클러스터도 +0 이다. 목록이
        50개에서 잘렸을 때만 정확한 이름으로 한 번 더 묻는다(잘린 목록에 없다고 "없다" 고 하지 않는다, 규칙 1). 클러스터마다
        정확한 이름을 늘 묻는 쪽은 vSAN 객체가 없는 클러스터의 알림 답마다 호출이 하나 늘어 쓰지 않았다. 조회 실패는
        "없음" 이 아니라 안내를 붙이지 않는 것이다.
        The other object that stands for compute cluster `name`'s vSAN, "vSAN Cluster(<name>)" -> {"name", "ids"}; None
        unless the target is one compute cluster, when there is no such object, or when the lookup failed.
        Since #447 alerts are counted for the exactly named object only, so "ks-mgmt-cl01 알림 현황" said 0 while the
        cluster's vSAN object had two CRITICAL vMotion ping alerts and the operator read 0 as "this cluster is clean"
        (159, 11-14; admin decision). The two objects are not counted together (#579 QA F2/F3) -- the remark only says
        they exist. recs is the lookup that confirmed the target: the Operations name query matches substrings (159;
        #617 A-2 leans on the same), so the vSAN object is already in it -- no extra call, and none for a cluster with
        no vSAN object either. Only a list cut at 50 is asked again by the exact name (absent from a cut list is not
        "none", rule 1). Always asking the exact name would add a call to every alert answer of a cluster without a
        vSAN object, so that was not done. A failed lookup adds no remark."""
        clusters = [r for r in recs if r.get("kind") == "ClusterComputeResource"
                    and slowdown.name_fits(name, str(r.get("name") or ""))]
        if len(clusters) != 1:
            return None
        vname = f"vSAN Cluster({clusters[0].get('name')})"

        def named(rows):
            return [r for r in rows if str(r.get("name") or "").strip().lower() == vname.lower()]
        hits = named(recs)
        if not hits and len(recs) >= 50:
            got = await self.invoke_api("getResources", query={"name": [vname]}, limit=50, budget=200000)
            if self._alert_read_failed(got) is not None:
                return None
            hits = named(_as_records(got.get("data")))
        ids = {r.get("id") or r.get("identifier") for r in hits} - {None}
        return {"name": str(hits[0].get("name")), "ids": ids} if ids else None

    @staticmethod
    def _fit_vsan_note(forms: List[str], build, cap: int):
        """안내를 긴 꼴부터 차례로 넣어 보고 상한 안에 드는 첫 답 -> (답, 넣은 안내); 어느 꼴도 안 들면 (안내 없는 답, "").
        build(안내) 는 그 안내로 답을 끝까지 맞춘 것(행·칩 줄이기 포함)을 돌려준다. 안내가 붙는 세 경로(0건, 표, 부른 단계 0건)가
        저마다 맞추다 어긋났다: 표 경로는 짧은 꼴로도 넘치면 넘긴 채 내보냈고(R619-2: 상한 400 에 415), 0건 경로는 빼 둔 칩을
        되돌리지 않았고(619-5), 단계 0건 경로는 재지도 않았다. "안 들면 안내가 없던 때의 답" 이 한 곳에서 정해진다.
        Tries the remark longest form first and returns the first answer within the cap -> (answer, the remark used); when
        no form fits, (the answer without a remark, ""). build(remark) returns the answer fully fitted for that remark
        (rows and chips cut). The three paths that carry the remark (zero, table, named level with none) each fitted on
        their own and drifted: the table path sent an answer over the cap when even the short form did not fit (R619-2:
        415 for a cap of 400), the zero path left the chips it had set aside dropped (619-5), the named-level path did
        not measure at all. "No room -> the answer as it was before the remark" is now decided in one place."""
        for note in forms:
            out = build(note)
            if wire_len(out) <= cap:
                return out, note
        return build(""), ""

    def _vsan_beside_note(self, beside: Dict[str, Any], theirs, zero: bool, brief: bool = False,
                          scope: str = "", topic: str = "", counts: bool = True) -> str:
        """안내 문장. zero: 클러스터가 0건일 때 "… 알람 0건입니다." 의 "0건입니다." 자리에 이어 붙는 꼴(0건과 vSAN N건이 한 문장 --
        모델이 첫 문장만 옮겨도 뜻이 전해진다). brief: 상한 1,000 에서 긴 꼴이 못 들어갈 때의 짧은 꼴.
        scope: 그 수에 적용된 조건(심각도·기간)을 적는 말 -- "CRITICAL 알림" 을 물은 답이 "알람이 2건" 이라고만 해 vSAN 객체의
        알림이 모두 2건인 것으로 읽혔다(QA 619-7). 조건이 없으면 비어 있고 문장은 159 에서 확인한 그대로다.
        topic: 대상에 쓴 알림 이름 조건. vSAN 객체의 수에는 쓰지 않으므로(_alert_summary, QA 619-1) 그렇다고 적는다 -- 안 적으면
        앞 절의 "'vsan' 포함된 알람은 0건이나" 에 이어 같은 조건의 수로 읽힌다.
        The remark. zero: the form that continues "… 알람 0건입니다." in place of "0건입니다." (zero and the vSAN count in
        one sentence, so a model that copies the first sentence alone still carries it). brief: for a cap the long form
        does not fit.
        scope: words for the conditions the count is under (severity, period): the answer to "CRITICAL 알림" said just
        "2 alerts", which read as all the vSAN object has (QA 619-7). Empty without conditions, and the sentence is
        then the one confirmed on 159.
        topic: the alert-name filter applied to the target. It is not applied to the vSAN object's count
        (_alert_summary, QA 619-1), and the remark says so: unsaid, the count reads as one under the filter named in
        the clause right before it.
        counts: False 면 심각도 내역("CRITICAL 2, WARNING 2")을 뺀다. "알림(Alerts) …" 로 시작하는 첫 줄은 게이트웨이의 파이가
        심각도별 건수로 읽는다(charts.ops_alert_charts) -- 내역이 거기 있으면 대상의 WARNING 1 과 vSAN 객체의 CRITICAL 2 가 한
        파이에 들어 "진행 중 알림 3건" 이 됐다(R619-1: 합쳐 세지 않는다는 결정이 게이트웨이에서 깨졌다).
        counts: False leaves the per-severity detail out. A first line starting "알림(Alerts) …" is read by the gateway's
        pie as severity counts (charts.ops_alert_charts): with the detail there, the target's WARNING 1 and the vSAN
        object's CRITICAL 2 shared one pie, "3 active alerts" (R619-1: the two objects were counted together after all)."""
        by: Dict[str, int] = {}
        for a in theirs:
            by[a.get("criticality") or "-"] = by.get(a.get("criticality") or "-", 0) + 1
        detail = ", ".join(f"{c} {by[c]}" for c in sorted(by, key=lambda c: self._CRIT_ORDER.get(c, 9)))
        n = len(theirs)
        # 읽은 쪽이 가득 찼으면(1,000건) 수를 단정하지 않는다 -- 더 있을 수 있다(#658 O-10, R619-3; 규칙 1).
        # A full page read (1,000) does not settle the count: there may be more (#658 O-10, R619-3; rule 1).
        if beside.get("capped"):
            n = f"{n}건 이상(읽은 1,000건 기준)" if not brief else f"{n}건 이상"
        else:
            n = f"{n}건"
        scope = scope + " " if scope else ""
        if brief:
            tail = "(이름 조건 없이)." if topic else "."
            return (f"은 0건이나 vSAN 객체에 {scope}알람 {n} 따로 있음{tail}" if zero
                    else f" vSAN 객체에 {scope}알람 {n} 따로 있음{tail}")
        if zero:
            if topic:
                return (f"은 0건이나, 이 클러스터의 vSAN 객체 '{beside['name']}' 에는 {scope}알람이 모두 {n} 있습니다"
                        f"({detail} -- '{topic}' 조건 없이 따로 셉니다, counted separately without the name filter).")
            return (f"은 0건이나, 이 클러스터의 vSAN 객체 '{beside['name']}' 에는 {scope}알람이 {n} 있습니다"
                    f"({detail} -- 따로 셉니다, counted separately).")
        detail = detail + " -- " if counts else ""
        if topic:
            return (f" 이 클러스터의 vSAN 객체 '{beside['name']}' 에는 {scope}알람이 따로 모두 {n} 있습니다"
                    f"({detail}'{topic}' 조건 없이 셈, 위 건수에 넣지 않음; no name filter, not in the count above).")
        return (f" 이 클러스터의 vSAN 객체 '{beside['name']}' 에는 {scope}알람이 따로 {n} 있습니다"
                f"({detail}위 건수에 넣지 않음, not in the count above).")

    async def _alert_scoped(self, request: str, alert_op, alert_body, budget, names: List[str],
                            known: Optional[Dict[str, list]] = None,
                            argument: str = "", failed: Optional[List[str]] = None):
        """이름으로 좁힌 알림 답(문장 속 이름과 `name` 인자가 같이 쓴다). 답할 것이 없으면 None.
        - 종류 낱말이 확인된 객체와 다른 종류를 가리키면("esx08 호스트의 데이터스토어 알림") 그 종류 + 이름 부분 일치(QA L11) --
          이름 경로가 종류를 버려 호스트 자신의 알림을 답했다(관리자 2차 QA #447 1번).
        - 확인되면 그 객체의 알림, 칩도 그 대상으로(아래 _scoped_next).
        - 객체가 없으면 첫 줄에 그렇다고 적고 전체 알림.
        - 조회 실패: 문장 속 이름이든 `name` 인자든 첫 줄에 적고 전체(#797 -- 인자를 _alert_summary 에 넘기면 "0건" 이 됐다).
        The alert answer narrowed by names, shared by the sentence's names and the `name` argument; None when nothing to say.
        A kind word naming another kind than the confirmed objects keeps the kind + substring match (QA L11; the name path
        dropped the kind and answered the host's own alerts, admin 2nd QA on #447 item 1). Confirmed -> that object's
        alerts with chips about it. No such object -> said on the first line, then all alerts. A failed lookup: said the
        same way, for the sentence's names and for the `name` argument alike (#797: handed to _alert_summary, the
        argument came out as "0 alerts")."""
        # 종류 낱말이 이름으로 오면(`name="데이터스토어"`, 모델이 종류를 이름 칸에 넣는다 -- NSX 도 같은 꼴, #474) 객체 확인을
        # 하지 않는다: "'데이터스토어' 이름의 객체 0개 -- 전체 알림: 데이터스토어 객체의 알람 1건" 처럼 맞는 답이 "없다" 로 시작했다.
        # A kind word passed as the name (`name="데이터스토어"`; NSX saw the same, #474) is not looked up as an object: the
        # right answer opened with "no such object -- all alerts: 1 datastore alert".
        # 인자 전체가 종류 낱말일 때만이다 -- 들어 있기만 하면 종류로 읽어 `name="prod-host-a"` 가 "호스트 객체의 알람 4건"
        # (호스트 전체)이 됐다(리뷰 R447-2). / Only when the whole argument is kind words: read as a kind whenever it held
        # one, `name="prod-host-a"` answered "4 alerts on host objects", every host (review R447-2).
        kindish = [n for n in names if self._alert_kind_only(n)]
        names = [n for n in names if n not in kindish]
        if kindish and not names:
            return await self._alert_summary(request, alert_op, alert_body, budget,
                                             kind=self._alert_kind(" ".join(kindish)))
        # 이름은 3개까지 확인한다(이름마다 객체 조회 한 번). 넘는 이름은 첫 줄에 적는다 -- "esx08, esx09, esx10, edge01 알림" 의
        # edge01 이 말없이 빠졌다(관리자 QA #447 F1). / Up to 3 names are checked (one lookup each); the rest are named on
        # the first line -- edge01 in "esx08, esx09, esx10, edge01 알림" vanished without a word (admin QA on #447 F1).
        over, names = names[3:], names[:3]
        over_note = f"이름은 앞의 3개만 확인(first 3 names checked) -- '{self._said_names(over)}' 은 확인 전(not checked)" if over else ""
        seen: Dict[str, list] = {}
        who, unread, missing, kinds = await self._alert_objects_named(names, known, seen, failed)
        # 노드 이름으로 읽은 이름("ks-nsx9-mgr" -> ks-nsx9-mgr-01·02·03): who 에는 노드 이름이 들어 있다.
        # Names read as their nodes ("ks-nsx9-mgr" -> ks-nsx9-mgr-01..03): who holds the node names instead.
        grown = [n for n in names if n not in who and n not in unread and n not in missing]
        if who:
            # 확인된 이름이 하나라도 있으면 그 이름들만 답하되, 빠진 이름(조회 실패·객체 없음·3개 넘음)은 첫 줄에 적는다 --
            # "esx08과 esx99 알림 있어?" 가 esx08 의 알림만 내고 esx99 는 말이 없었다(관리자 QA #447 F1).
            # With any name confirmed only those are answered, but the names left out (lookup failed, no such object,
            # past 3) are named on the first line: "esx08과 esx99 알림 있어?" answered esx08 and said nothing of esx99.
            shown = [n for n in names if n in who or n in grown]
            notes = [f"'{n}' 는 노드 이름으로 읽음(read as its nodes: "
                     f"{'·'.join(w for w in who if w.lower().split('.')[0].startswith(n.lower()))})" for n in grown]
            left = [t for t in (over_note,
                                f"'{self._said_names(unread)}' 이름 확인 실패(object lookup failed)" if unread else "",
                                f"'{self._said_names(missing)}' 이름의 객체 0개(no such object in Operations)" if missing else "")
                    if t]
            lead = ""
            if notes or left:
                lead = "; ".join(notes + left) + (f" -- 아래는 '{'·'.join(shown)}' 의 알림만(only these): " if left else ". ")
            # 종류 낱말은 이름을 지운 문장에서 찾는다 -- VM "web-host-proxy" 의 host 가 종류로 읽혀 "이름에 … 포함된 호스트
            # 객체 0건" 이 됐다(R447-2 와 같은 뿌리). / The kind word is looked for outside the names: "host" inside the VM
            # name "web-host-proxy" read as the kind and answered "0 host objects holding …" (same root as R447-2).
            asked = self._alert_kind(self._without_names(request, list(names) + list(who)))
            beside = None
            if asked and kinds and not (kinds & set(self._ALERT_KIND_SET.get(asked, (asked,)))):
                out = await self._alert_summary(request, alert_op, alert_body, budget, name=who, kind=asked,
                                                maybe=self._alert_topic_words(request, who), lead=lead)
            else:
                # 대상이 컴퓨트 클러스터 하나일 때만 그 클러스터의 vSAN 객체를 찾는다(호스트·VM·이름 여럿은 호출 +0).
                # Only for one compute cluster is its vSAN object looked for (hosts, VMs, several names: no extra call).
                if len(names) == 1 and who == names:
                    beside = await self._vsan_object_beside(who[0], seen.get(who[0]) or [])
                out = await self._alert_summary(request, alert_op, alert_body, budget, name=who,
                                                maybe=self._alert_topic_words(request, who), lead=lead, vsan_obj=beside)
            # 칩은 물은 이름으로 -- 노드 셋을 "과" 로 이은 칩은 읽을 수 없다. / Chips use the asked names, not three node names.
            out = self._scoped_next(out, request, shown, alert_body)
            if beside and beside.get("said") and isinstance(out, dict) and out.get("ok"):
                # 안내 줄이 붙은 답의 첫 칩은 그 vSAN 객체의 알림이다 -- "따로 4건" 이라고만 하면 운영자가 이름을 다시 쳐야 한다.
                # 칩은 `name` 없이 문장으로 돌아오므로, 문장 길이 그 객체로 읽을 때만 낸다(616-3 과 같은 규칙).
                # The first chip of an answer carrying the remark asks for that vSAN object's alerts; "4 apart" alone
                # leaves the operator to type the name. A chip comes back as a sentence without `name`, so it is
                # offered only when the sentence path reads that object from it (the rule of 616-3).
                chip = f"{beside['name']} 알림 보여줘"
                was = list(out.get("next") or [])
                lead_chips = [chip] if self._alert_sentence_reads(chip, [beside["name"]], wrapped=True) else []
                # 대상이 0건이고 안내가 센 vSAN 객체의 알림이 VMkernel 핑·MTU 시험이면 그 확인 질문이 맨 앞이다(#384) --
                # "vSAN 클러스터(ks-mgmt-cl01)의 네트워크 통신(vMotion) 이슈 정리해줘" 의 답이 이 꼴이고, 핑 실패 다음에 할 일은
                # VMkernel MTU 확인인데 그리로 가는 칩이 없었다. 대상의 표에 알림이 보이면 그 알림의 칩이 먼저다 -- 조치 칩이
                # 있는지가 아니라 표에 알림이 있는지로 정한다(정의에 없는 알림은 조치 칩이 없다, 621-6). 확인 칩은 그때 vSAN
                # 객체의 알림 답(아래 칩을 누른 답)에 나온다.
                # 문장이 다른 것을 물었으면("용량 알림", "스토리지 알림") 붙이지 않는다 -- 물은 것과 무관한 칩이다(621-5, R2-1:
                # alert_checks.fits_question 의 양의 조건).
                # With a zero target and the remark's vSAN alerts being a VMkernel ping / MTU test, the check question
                # leads (#384): the issue's sentence is answered in this shape and had no chip towards the VMkernel MTU.
                # When the target's table shows alerts, their chips come first -- decided by the table, not by whether
                # a fix chip exists (an alert without a definition has none, 621-6); the check chip then comes with the
                # vSAN object's alert answer, one press away. Not offered when the sentence asked about something else
                # ("capacity alerts", "certificate alerts"): a chip unrelated to the question (621-5).
                check = ""
                if beside.get("zero") and not any(alert_checks.is_chip(q) for q in was):
                    bare = self._without_names(request, list(names) + list(who))
                    if suggest.wants_korean(request) and alert_checks.fits_question(bare):
                        check = alert_checks.first_chip([(n, "") for n in beside.get("alerts") or []], cluster=who[0])
                    if check:
                        lead_chips.insert(0, check)
                if lead_chips:
                    # suggest.offer 로 넣지 않는다: 그 비교는 한쪽이 다른 쪽에 들어 있으면 같은 질문으로 보아 "ks-mgmt-cl01 진행 중
                    # 알림 보여줘"(대상 칩)를 이 칩과 같다며 빼고 그 자리를 일반 칩으로 채웠다. 넘치면 뒤(일반 칩)부터 뺀다.
                    # 자리가 하나뿐이면(상한 700·800) 확인 칩이 아니라 vSAN 객체의 알림 칩이 남는다 -- 무슨 알림인지 보는 길이
                    # 먼저다; 확인 칩은 그 답에 다시 나온다(621-5).
                    # Not through suggest.offer: its comparison calls two questions the same when one holds the other,
                    # so it dropped the target's own chip "ks-mgmt-cl01 진행 중 알림 보여줘" as a duplicate of this one
                    # and kept a general chip instead. Over the limit, the last (general) chips go first. With room
                    # for one chip only (caps of 700 and 800) the vSAN object's alert chip stays, not the check: seeing
                    # which alerts they are comes first, and the check chip is offered again under that answer.
                    out.pop("next", None)
                    kept = (lead_chips + [q for q in was if q not in lead_chips])[:suggest.MAX]
                    while kept:
                        out["next"] = kept
                        if wire_len(out) <= self.config.max_response_chars:
                            break
                        kept = kept[1:] if kept[0] == check and len(kept) == 2 and kept[1] == chip else kept[:-1]
                    else:
                        out.pop("next", None)
                        if was:
                            out["next"] = was      # no room for the chip at all: the chips that fitted stay
            return out
        out = None
        if unread:
            # `name` 인자의 조회 실패도 문장 속 이름과 같이 첫 줄에 적고 전체 알림이다. 전에는 "전처럼 _alert_summary 가 실패로
            # 답한다" 고 믿고 name=unread 로 넘겼는데(#447 관리자 1차 수정 2번), _alert_summary 는 알림의 resourceId 조회가
            # 실패할 때만 실패를 말하고 이름 조회의 실패는 모른다 -- 그 이름으로 걸러 "대상 '…' 알람 0건" 을 냈다. 159 11-24
            # 00:42(#797): 칩 "알림 보여줘" 에 모델이 앞 대화의 이름을 "ks-sdd09-mgr…" 로 틀려 붙였고, 답 첫 줄이 "그 대상 알람
            # 0건" 으로 진행 중 32건 옆에 나갔다. 158 에서 같은 인자는 조회가 성공해 "객체 0개 -- 전체 알림" 이었으니, "0건" 은
            # 이 조회 실패 경로뿐이다. 조회 실패는 "없음" 도 "0건" 도 아니다(규칙 1).
            # A failed lookup of the `name` argument is said on the first line like the sentence's names, then all alerts.
            # It was handed to _alert_summary(name=unread) on the belief that it "reports the failure as before" (#447,
            # admin's first fix, item 2) -- but _alert_summary only reports a failed resourceId lookup and never learns the
            # name lookup failed, so it filtered by that name and answered "target '…' 0 alerts". 159 11-24 00:42 (#797):
            # the model put a misspelt name from the talk before ("ks-sdd09-mgr…") on the chip "알림 보여줘", and the
            # first line read "0 alerts" for it beside 32 active. On 158 the same argument looked up fine and answered
            # "no such object -- all alerts", so "0" comes from this failed-lookup path alone. A failed lookup is neither
            # "absent" nor "0" (rule 1).
            lead = (f"'{self._said_names(unread)}' 이름 확인 실패(object lookup failed)"
                    + (f"; '{self._said_names(missing)}' 이름의 객체 0개(no such object in Operations)" if missing else "")
                    + " -- 이름으로 거르지 못해 전체 알림(all objects, unfiltered): ")
            # 머리말이 "전체" 라고 했으니 답도 전체다: 문장에 이름을 남기면 이름 속 낱말("DR Cluster(…)" 의 Cluster)이 종류·이름
            # 조건으로 다시 읽혀 "전체 알림: 이름에 'ks-mgmt-cl01' 포함된 클러스터 객체의 알람 4건" 이 한 줄에 나갔다(#658 O-09, R619-12).
            # The lead says "all", so the answer is all: with the names left in the sentence a word inside one (Cluster)
            # was read again as a kind and a name filter, and one line said both "all alerts" and "4 on clusters named …".
            out = await self._alert_summary(self._without_names(request, list(unread) + list(missing)),
                                            alert_op, alert_body, budget, lead=lead)
        elif missing:
            # `name` 인자가 객체가 아니고 그 낱말에 종류 낱말이 있으면 종류로 답한다(_alert_argument_kind, QA 616-R2-5).
            # A `name` argument that is no object but holds a kind word as a word is answered as that kind.
            arg_kind = self._alert_argument_kind(argument) if argument else None
            if arg_kind:
                # 이름을 찾아 봤고 없어서 종류로 답하는 것이므로 첫 줄에 그렇다고 적는다 -- 말없이 종류 전체로 바꾸면 `name` 을
                # 준 쪽은 그 이름의 알림으로 읽는다(#617 B, 규칙 1). 종류 낱말뿐인 인자(위 kindish)는 이름을 찾은 적이 없어 적지 않는다.
                # The name was looked up, is no object, and the kind answers instead: the first line says so. Swapped in
                # silence, the caller reads the kind's alerts as that name's (#617 B, rule 1). An argument of kind words
                # only (kindish above) was never looked up as a name, so nothing is said there.
                ko = {"Datastore": "데이터스토어", "HostSystem": "호스트", "VirtualMachine": "VM",
                      "ClusterComputeResource": "클러스터"}.get(arg_kind, "")
                lead = (f"'{self._said_names([argument.strip()])}' 이름의 객체는 없어 {ko}({arg_kind}) 전체로 답함"
                        f"(no object by that name; answered for the kind) -- ")
                out = await self._alert_summary(request, alert_op, alert_body, budget, kind=arg_kind, lead=lead)
                # 부른 단계가 0건인 답("… 중 CRITICAL 0건입니다")은 머리말 없이 한 줄만 낸다 -- 거기에도 붙인다.
                # The "named level has 0" answer is one line built without the lead: it gets the remark too.
                if (isinstance(out, dict) and out.get("ok") and isinstance(out.get("reply"), str)
                        and not out["reply"].startswith(lead)):
                    out["reply"] = lead + out["reply"]
                return out
            # 객체가 아닌 낱말은 알림 이름에 들어 있으면 이름 조건이고, 어디에도 없으면 "객체 0개" 머리말 + 전체(_alert_summary).
            # A word that is no object is an alert-name filter when some alert name holds it; otherwise the lead + all.
            out = await self._alert_summary(request, alert_op, alert_body, budget, unknown=missing)
            if isinstance(out, dict) and out.get("ok") and (out.get("used") or {}).get("no_object"):
                # 이름을 못 찾은 답에는 이름을 찾을 수 있는 칩 -- 일반 칩(개선 항목·용량 남은 기간)은 엉뚱했다(관리자 2차 QA #447 3번).
                # Chips that help find a name; the generic ones (improvements, runway) were beside the point.
                out.pop("next", None)
                # pad=False: 셋 중 하나가 방금 물은 문장이라 빠져도 그 자리를 용량·개선 칩으로 채우지 않는다(#413, #612).
                # pad=False: when one of the three is the question just asked, its place is not filled with a capacity chip.
                suggest.offer(out, ["호스트 목록 보여줘", "VM 목록 보여줘", suggest.NEXT_TEXT["critical24"]],
                              self.config.max_response_chars, wire_len, asked=request, pad=False)
        if over_note and isinstance(out, dict) and out.get("ok") and isinstance(out.get("reply"), str):
            out["reply"] = f"{over_note}; " + out["reply"]
        return out

    # 이름 옆 영문 낱말을 알림 이름 조건 후보로 고를 때 빼는 말(알림·심각도·기간·흔한 영어). 종류 낱말은 _alert_kind 로 뺀다.
    # Words never taken as an alert-name filter beside a name (alert, severity, period, common English); kind words via _alert_kind.
    _TOPIC_STOP = re.compile(r"^(?:alerts?|alarms?|warnings?|critical|immediate|info|information|errors?|issues?|events?|active|"
                             r"status|show|list|all|any|the|and|for|with|last|past|days?|weeks?|hours?|today|now|current|"
                             r"ops|operations|vcf|top|please|check|"
                             # 영어 문장의 기능어와 색·단계 말 -- "are there any alerts on esx08?" 의 are 가 "NTP Servers are
                             # not reachable" 에 걸려 CRITICAL 이 빠졌다(리뷰 R447-3). 목록은 다 적을 수 없으므로 조건이 되는
                             # 것은 _alert_summary 가 대상의 알림에서 낱말 단위로 다시 확인한다.
                             # English function words and colour/level words: "are" in "are there any alerts on esx08?"
                             # matched "NTP Servers are not reachable" and dropped the CRITICAL one (review R447-3). No
                             # list is complete, so _alert_summary still confirms a word against the target's own alerts.
                             r"are|was|were|been|has|have|had|does|did|can|could|there|here|what|which|who|how|why|"
                             r"this|that|these|those|you|your|our|its|their|some|not|but|from|about|into|"
                             r"tell|give|get|see|view|display|find|look|know|need|want|"
                             r"red|yellow|orange|green|gr[ae]y|high|low|medium|severe|severity|level|"
                             r"open|new|recent|latest|currently|still|ongoing|raised|firing|fired|triggered)$")
    # 문장의 군말(many, right, count, out …). 2회차에 위 목록에 더했더니 대상의 알림에 실제로 있는 조건까지 말없이 지웠다 --
    # "esx08 count 알림 있어?" 가 'count' 1건에서 전체 8건이 됐다(QA 616-R2-3). 그래서 무시 목록이 아니라 "대상의 알림
    # 이름에 있으면 조건, 없으면 조용히" 다: 없을 때 첫 줄에 "조건으로 쓰지 않음" 을 적지 않는 것만 다른 낱말과 다르다
    # ("how many alerts does esx08 have?" 가 "'many' …" 로 시작하지 않게, QA 616-1).
    # Sentence filler. Added to the list above in round 2, it silently removed filters the target's alerts really hold:
    # "esx08 count 알림 있어?" went from 1 'count' alert to all 8 (QA 616-R2-3). So these are not ignored: a word the
    # target's alert names hold filters, one they lack is dropped quietly. The only difference from any other word is
    # that the first line does not name it ("how many alerts does esx08 have?" must not open with "'many' …").
    _TOPIC_QUIET = re.compile(r"^(?:many|much|more|most|count|number|total|since|yesterday|tonight|right|wrong|"
                              r"when|where|will|would|should|just|also|only|every|each|per|than|then|"
                              r"over|under|during|within|before|after|until|ago|minutes?|months?|years?|"
                              r"summary|summarize|report|overview|details?|happening|happened|problems?|"
                              r"them|they|his|her|mine|out|off|one|two|own|let|got|"
                              r"thanks?|sorry|hello|okay|yes)$")

    @staticmethod
    def _word_forms(word: str) -> Set[str]:
        """낱말과 그 단·복수 꼴(-s, 그리고 ss·x·z·ch·sh 뒤의 -es 를 뗀 것). 뗀 꼴이 3자 미만이거나 "ss" 로 끝나면 떼지 않는다 --
        "dns" 가 dn, "access" 가 acces, "licenses" 가 licens 가 되어 다른 낱말에 맞지 않게. / The word and its singular
        (-s off; -es off after ss, x, z, ch, sh). Nothing is stripped down to under 3 letters or off "ss", and "licenses"
        loses only its -s: "dns" must not become "dn" nor "licenses" "licens"."""
        out = {word}
        if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
            out.add(word[:-1])
            if re.search(r"(?:ss|x|z|ch|sh)es$", word) and len(word) > 4:
                out.add(word[:-2])
        return out

    @classmethod
    def _same_word(cls, word: str, words: List[str], exact: bool) -> str:
        """words 안에 word 가 낱말로 있으면 맞은 꼴(없으면 ""). exact 가 아니면 단·복수를 같은 낱말로 본다("uplink" ~
        "uplinks", "addresses" ~ "address") -- 못 맞추면 "License is about to expire" 를 두고 licenses 가 없다고 적는다.
        The matched form when `words` holds `word` as a whole word, else "". Unless exact, singular and plural are the
        same word; without it the line says no alert holds "licenses" beside "License is about to expire"."""
        if exact:
            return word if word in words else ""
        mine = cls._word_forms(word)
        for other in words:
            both = mine & cls._word_forms(other)
            if both:
                return min(both, key=len)
        return ""

    def _alert_topic_words(self, request: str, names: List[str]) -> List[str]:
        """이름으로 좁힌 알림 문장의 나머지 영문 낱말(군말 말고 최대 3개) -- "esx08 NTP 알림 있어?" 가 esx08 로는 좁히고 NTP 로는 거르지
        않았다(관리자 2차 QA #447). 알림 이름에 실제로 들어 있는 낱말만 조건이 된다(_alert_summary 의 maybe).
        The other Latin words of a name-narrowed alert sentence (at most 3 besides filler): "esx08 NTP 알림 있어?" narrowed to esx08 but
        not to NTP (admin 2nd QA on #447). Only a word some alert name really holds becomes a filter (_alert_summary maybe)."""
        low_names = {n.lower() for n in names}
        out: List[str] = []
        real = 0
        # 이름을 먼저 지운다 -- 공백이 든 이름("vSAN Cluster(ks-mgmt-cl01)")의 낱말이 조건 후보가 되지 않게(리뷰 R447-1).
        # Names go first, so the words of a name with spaces ("vSAN Cluster(ks-mgmt-cl01)") are no filter candidates.
        text = re.sub(r"[\"'“”‘’][^\"'“”‘’]*[\"'“”‘’]", " ", self._without_names(request or "", names))
        for w in re.findall(r"(?<![A-Za-z0-9_.\-])[A-Za-z][A-Za-z\-]{2,}(?![A-Za-z0-9_.\-])", text):
            wl = w.lower()
            if wl in low_names or wl in out or self._TOPIC_STOP.match(wl) or self._alert_kind(wl):
                continue
            # 군말은 3개 상한에 세지 않는다 -- 영어 문장의 군말이 뒤에 온 진짜 조건을 밀어내지 않게.
            # Filler does not count toward the cap of 3, so an English sentence's filler cannot push a real word out.
            if self._TOPIC_QUIET.match(wl):
                out.append(wl)
            elif real < 3:
                real += 1
                out.append(wl)
        return out

    def _scoped_next(self, out, request: str, names: List[str], body: Optional[Dict[str, Any]] = None):
        """이름으로 좁힌 알림 답의 칩을 그 대상으로. 일반 칩("가장 시급한 개선 항목은?", "클러스터별 용량 남은 기간은?")은 대상을
        모른다 -- 159 칩 판정 FAIL(관리자 2차 QA #447 3번, #413). 경로가 직접 정한 칩("CRITICAL 알림 보여줘" 같은)은 둔다.
        Chips about the target for a narrowed alert answer. The generic chips knew nothing of the target (159 chip check
        FAIL, admin 2nd QA on #447 item 3, #413); chips a path set itself ("CRITICAL 알림 보여줘") stay.

        순서(관리자 결정 2026-11-14, #447 + #612): ① 그 대상의 표에 보인 알림의 조치 질문(_offer_alert_chips 가 정의를 확인해
        이미 골라 둔 것) → ② 대상 이름 칩 → ③ 알림 쪽 일반 질문. 두 PR 을 따로 두면 조치 칩이 있는 답은 "경로가 정한 칩" 으로
        읽혀 대상 이름 칩이 통째로 빠졌고, 0건 답은 대상을 모르는 "진행 중 알림 보여줘" 만 남았다.
        Order (admin decision, #447 + #612): (1) the fix questions of the target's alerts shown, already checked against
        the definitions by _offer_alert_chips, (2) the chips naming the target, (3) general alert questions. Kept apart,
        an answer with fix chips read as "chips the path chose" and lost every named chip, and a zero answer kept only
        "진행 중 알림 보여줘", which knows nothing of the target."""
        if not (isinstance(out, dict) and out.get("ok")):
            return out
        was = list(out.get("next") or [])
        # 확인 칩(alert_checks, #384)도 ① 이다 -- 꼬리로 두면 "경로가 정한 칩" 으로 읽혀 대상 이름 칩이 통째로 빠진다.
        # The check chip (#384) is group (1) too: left among the tails it reads as a chip the path chose and every
        # named chip is dropped.
        fixes = [q for q in was if q.endswith(self._FIX_CHIP_TAIL) or alert_checks.is_chip(q)]
        tails = [q for q in was if q not in fixes]
        general = set(suggest.NEXT_TEXT.values()) | {self._OPEN_ALERTS_CHIP}
        if not all(q in general for q in tails):
            return out
        who = "과 ".join(names)
        # 방금 답한 것을 다시 권하지 않는다(#612 의 612-2·R2-3 을 대상 칩에도): 조건 없는 진행 중 답 밑의 "<대상> 진행 중 알림
        # 보여줘", 조건 없는 7일 답 밑의 "지난 7일 <대상> 알림 요약은?". 문장이 아니라 답의 조건(본문의 기간·심각도, 첫 줄의
        # 이름 조건)으로 정한다 -- "알림"/"알람" 한 글자 차이로 0건 답이 자기 자신을 권했다(612-R2-3).
        # Never the question just answered (612-2, 612-R2-3, now for the named chips too): not "<target> 진행 중 알림
        # 보여줘" under an unconditioned open-alert answer, nor the seven-day chip under an unconditioned seven-day answer.
        # Decided by what was answered (the body's period and severity, a name filter on the first line), not by
        # comparing sentences: "알림" vs "알람" let a zero answer offer itself.
        body = body or {}
        rng = body.get("startTimeRange") or {}
        days = ((rng.get("endTime", 0) - rng.get("startTime", 0)) / 86_400_000) if rng else 0
        first = str(out.get("reply") or "").split("\n", 1)[0]
        narrowed = bool(body.get("alertCriticality")) or bool(re.search(r"이름에 '[^']*' 포함", first))
        named = []
        if narrowed or not 6.5 <= days <= 7.5:
            named.append(f"지난 7일 {who} 알림 요약은?")
        # 진행 중 칩은 기간 답과, 조건 때문에 0건인 답에만: "esx08 critical 알림 있어?" 의 단계 표는 "esx08 진행 중 알림 보여줘" 와
        # 같은 답이다(가장 높은 단계부터) -- 눌러도 같은 표가 다시 나왔다.
        # The open-alert chip follows a period answer or one that is zero because of a condition: the tiered table of
        # "esx08 critical 알림 있어?" is the answer "esx08 진행 중 알림 보여줘" gives (worst level first) -- the same table again.
        # "0건이나": vSAN 객체 안내가 이어 붙은 0건 첫 줄(_vsan_beside_note) -- 0건인 것은 같다.
        # "0건이나": a zero first line continued by the vSAN remark (_vsan_beside_note); it is zero all the same.
        if rng or (narrowed and re.search(r" 0건(?:입니다|이나)", first)):
            named.append(f"{who} 진행 중 알림 보여줘")
        # 칩은 `name` 없이 문장으로 돌아온다. 문장 길이 그 문장에서 같은 이름을 읽지 못하면 이름 칩을 내지 않는다 -- `name` 으로
        # 맞게 답한 "prod-host-a"·"VDS-ESX09/10"·"vSAN Cluster(…)"·"운영DB01" 의 칩이 눌리면 호스트 전체, "'VDS-ESX09' 객체
        # 0개", 다른 객체의 답이 됐다(QA 616-3). 문장 길(#581)은 여기서 고치지 않고, 읽는 함수를 그대로 불러 확인한다.
        # A chip comes back as a sentence without `name`. When the sentence path does not read the same names from it,
        # the named chips are not offered: pressed, the chips of "prod-host-a", "VDS-ESX09/10", "vSAN Cluster(…)" and
        # "운영DB01" (answered right through `name`) gave every host, "no object 'VDS-ESX09'" or another object (QA 616-3).
        # The sentence path itself (#581) is not changed here; its own reader is called to check.
        named = [q for q in named if self._alert_sentence_reads(q, names)]
        # ③: 답이 스스로 고른 알림 질문(#612: 0건 답의 "진행 중 알림 보여줘" 등)이 먼저, 그 뒤에 #447 의 둘.
        # (3): the alert questions the answer chose itself (#612) first, then the two #447 offered.
        rest = tails + [suggest.NEXT_TEXT["critical24"], suggest.NEXT_TEXT["alert_week"]]
        cap = self.config.max_response_chars

        def put(chips):
            out.pop("next", None)
            # pad=False: 이름 칩을 뺀 자리를 대상을 모르는 일반 칩(용량 남은 기간)으로 채우지 않는다. / No padding with a chip
            # that knows nothing of the target.
            # 대상 칩은 방금 물은 문장과 견주지 않는다 -- 위에서 답의 조건으로 이미 걸렀다. suggest 의 비교는 한쪽이 다른 쪽에
            # 들어 있으면 같은 질문으로 보아, "esx08 알림 보여줘" 가 "지난 7일 esx08 알림 요약은?" 안에 든다며 대상 칩을 모두
            # 뺐다(QA 612-M-1: 가장 흔한 문장에 대상 칩이 하나도 없었다). 나머지 칩은 전처럼 견준다.
            # A named chip is not compared with the sentence just asked: it was already chosen by what the answer
            # held. suggest's comparison calls two questions the same when one contains the other, so "esx08 알림
            # 보여줘" (inside "지난 7일 esx08 알림 요약은?") lost every named chip (QA 612-M-1, the commonest sentence).
            # The other chips are compared as before.
            kept = [q for q in chips if q in named or not suggest._same(q, request)]
            suggest.offer(out, kept, cap, wire_len, asked="", pad=False)
            return out.get("next") or []
        got = put(fixes + named + rest)
        # 조치 칩 둘은 이름이 길다(각 100자 안팎) -- 남은 자리를 다 쓰면 대상 이름 칩이 하나도 안 들어간다. 그때는 조치 칩을
        # 가장 심한 것 하나로 줄여 대상 칩의 자리를 낸다(#447 의 목적: 칩이 대상을 싣는다).
        # Two fix chips are long (about 100 characters each): when they use up the room no named chip gets in. Then only
        # the worst alert's fix chip is kept so a chip still carries the target (what #447 is for).
        if named and len(fixes) > 1 and not any(q in got for q in named):
            got = put(fixes[:1] + named + rest)
        if not got and was:
            out["next"] = was          # nothing fitted that the answer's own chips did not already fit
        return out

    def _alert_sentence_reads(self, sentence: str, names: List[str], wrapped: bool = False) -> bool:
        """`name` 없이 온 이 문장에서 문장 길이 바로 이 이름들을 읽는가(query() 가 쓰는 두 읽기: _sentence_object,
        _alert_name_tokens). / Does the no-`name` path read exactly these names from the sentence (the two readers
        query() uses: _sentence_object and _alert_name_tokens).
        wrapped: 이름이 "<낱말>(<이름꼴 낱말>)" 꼴의 객체 하나일 때("vSAN Cluster(ks-mgmt-cl01)") -- 문장 길은 괄호 안 낱말을
        읽은 뒤 _alert_wrapped_name 으로 긴 이름을 찾으므로, 같은 꼴 판정(_wrapped_shape)이 바로 그 이름을 내는지 본다. 객체가
        있는지는 부르는 쪽이 이미 확인했다. 기본값은 끈다: 켜면 vSAN 객체 답의 이름 칩(616-3 에서 뺀 것)이 한꺼번에 돌아온다 --
        이 변경의 범위가 아니다.
        wrapped: for one object named "<words>(<name-like word>)". The sentence path reads the word in the brackets and
        then finds the longer name through _alert_wrapped_name, so the same shape test (_wrapped_shape) must give that
        very name; the caller has already confirmed the object exists. Off by default: on, every named chip of a vSAN
        object's answer (dropped in 616-3) would come back at once, which is outside this change."""
        obj = self._sentence_object(sentence)
        toks = self._alert_name_tokens(sentence)
        if wrapped:
            if len(names) != 1 or len(toks) != 1 or (obj and obj != toks[0]):
                return False
            # 알림 문장으로 읽히고, 이름 블록보다 먼저 보는 vSAN 길(그룹·사용률)에 걸리지 않아야 한다.
            # It must read as an alert sentence and not be taken by the vSAN routes seen before the name block.
            if (self._detect_alert_query(sentence) is None or vsan_groups.asks(sentence)
                    or self._asks_vsan_usage_or_resync(sentence)):
                return False
            m = self._wrapped_shape(sentence, toks[0])
            if not m:
                return False
            words = m.group(1).split()
            return any(" ".join(words[i:]) + f"({toks[0]})" == names[0] for i in range(len(words)))
        return toks == list(names) and (not obj or obj in names)

    def _host_token(self, low: str) -> str:
        """문장 속 대상 이름 후보(숫자가 붙은 낱말, GPU 모델 이름 제외). 없으면 ""."""
        # 숫자가 붙어도 호스트일 수 없는 말만 뺀다: top5, x86, pcie4, gen4, vsphere8 (QA 2026-10-15).
        # esxi01·sm01·vcf01·p4 는 실제 호스트 이름일 수 있어 빼지 않는다. 낱말 "gpu" 만 지우고
        # gpu01·gpu-host-01·gpunode01 같은 이름은 그대로 둔다.
        text = re.sub(r"(?<![a-z0-9-])gpus?(?![a-z0-9-])", " ", self._GPU_MODEL_RE.sub(" ", low or ""))
        for m in re.finditer(r"(?<![a-z0-9.-])[a-z][a-z0-9-]*\d[a-z0-9-]*", text):
            if not re.fullmatch(r"(?:top|bottom|x|pcie|gen|vsphere)\d+[a-z]?", m.group(0)):
                return m.group(0)
        return ""

    @staticmethod
    def _no_voltage(request: str) -> str:
        # "gpu 온도 전압 정보" 에 온도 표만 나가고 전압은 말없이 빠졌다(2026-10-15 랩).
        if re.search(r"전압|voltage|볼트", (request or "").lower()):
            return " 전압(voltage) 지표: 0건(not in Operations)."
        return ""

    async def _vgpu_profiles(self, ids) -> dict:
        """VM id -> "프로파일, 프로파일". _gpu_query 와 같은 읽기: 여러 대상 속성 조회로는
        프로파일 이름이 빈 값이라(실서버 확인) VM 마다 속성 전체를 읽는다. 이름에 장치 번호가
        붙는다(vgpu:0|vgpu_profile_name)."""
        prop_op = (self.index.get("getResourceProperties")
                   or self.index.get("get_suite_api_api_resources_id_properties"))
        got = {}
        if prop_op is None:
            return got
        for rid in ids:
            out = await self.invoke_api(prop_op.op_id, path_params={"id": rid}, budget=200000)
            data = out.get("data")
            names = sorted(str(x.get("value"))
                           for x in ((data.get("property") or []) if isinstance(data, dict) else [])
                           if str(x.get("name") or "").startswith("vgpu:")
                           and str(x.get("name")).endswith("|vgpu_profile_name") and x.get("value"))
            if names:
                got[rid] = ", ".join(names)
        return got

    @_offers("gpu")
    async def _gpu_ops_query(self, request: str, mode: str, budget, name: str = ""):
        """GPU 운영 질문 한 개 = 표 한두 개. Operations 에 없는 항목은 "0건(not in Operations)"."""
        cap = budget or self.config.max_response_chars
        if mode == "inference":
            return self._cannot_answer(
                "inference latency/throughput metrics are not collected in Operations "
                "(PAIS management pack has no endpoint objects).",
                "확인할 곳(Where to check): Private AI Services 모델 엔드포인트 지표. "
                "VCF Operations 의 추론 지연·처리량(inference latency, throughput) 지표: 0건(not in Operations).",
                prefix=False)
        if mode == "util":
            # ops_top_n 과 같은 순위·임계값 경로로 -- 도구마다 기준이 달랐다(ops_query 는 현재값,
            # ops_top_n 은 기본 7일 최대값, 2026-10-14). 기준은 그 경로가 첫 줄에 적는다.
            return await self._topn_query(request, "gpu|utilization_average", "HostSystem",
                                          5, True, budget, as_reply=True)
        devices, n_hosts = await self._gpu_devices()
        if not devices:
            return self._cannot_answer("no host reports gpu|numberOfGPUs > 0.",
                                       f"GPU 호스트(GPU hosts): 0대, 전체 호스트 {n_hosts}대.", prefix=False)

        def f1(x, unit=""):
            return "-" if x is None else f"{x:.1f}".rstrip("0").rstrip(".") + unit

        def gb(kb):
            return None if kb is None else kb / 1048576
        n = len(devices)
        tables, used = [], {"host_stats": [], "host_property": []}
        if mode == "overview":
            want = (name or "").lower().split(".")[0] or self._host_token(request.lower())
            note = ""
            if want:
                # 짧은 이름이 정확히 같은 호스트만: "esx1" 이 esx10 을 가져갔다(QA 2026-10-15).
                def short(h):
                    return str(h or "").lower().split(".")[0]
                picked = [d for d in devices if short(d["host"]) == want]
                if not picked:
                    got = await self.invoke_api("getResources", query={"resourceKind": "HostSystem"},
                                                limit=2000, budget=500000)
                    if self._alert_read_failed(got) is not None:
                        # 목록을 못 읽은 것을 "호스트 이름이 아님" 으로 말하지 않는다.
                        return self._cannot_answer(
                            f"host list read failed: {got.get('detail') or got.get('error')}",
                            f"Operations 호스트 목록 조회 실패(host list read failed). '{want}' 의 GPU 는 확인하지 못함.",
                            prefix=False)
                    every = [str(r.get("name") or "") for r in _as_records(got.get("data"))]
                    hosts = ", ".join(sorted({str(d["host"]) for d in devices}))
                    if any(short(h) == want for h in every):
                        # 첫 "호스트" 에도 영어를 붙인다. 영어 짝이 없던 이 낱말을 gemma 가
                        # "최선 'esx09'에 GPU 0개" 로 옮겼다(2026-10-16 Open WebUI, 뒤쪽
                        # "호스트(GPU hosts)" 는 그대로 나옴).
                        return self._cannot_answer(
                            f"host {want} has no GPU",
                            f"호스트(host) '{want}': GPU 0개. GPU 가 있는 호스트(GPU hosts): {hosts}.", prefix=False)
                    # 호스트가 아닌 말("wld01 클러스터", "PCIe gen4", "vSphere8")로 거르지 않는다 --
                    # 이름이 비슷한 호스트를 고르거나 "0건" 이라고 하면 지어낸 범위다.
                    note = f" '{want}' 는 호스트 이름이 아니어서 거르지 않음(not a host name, all GPUs)."
                    want = ""
                else:
                    devices = picked
            n_vgpu = await self._latest_stat(sorted({d["host_id"] for d in devices}),
                                             "gpu|numberOfVGpuConfiguredVms")
            # "GPU 1개, GPU 호스트 1대" 를 gemma 가 "GPU 프로필 1대" 로 옮겼다(2026-10-15 랩) --
            # 같은 낱말을 겹쳐 쓰지 않는다.
            head = (f"GPU 지표(GPU metrics) 현재(current): GPU {len(devices)}개"
                    + (f", 대상(object) '{want}'" if want else f", 호스트(hosts) {len({d['host'] for d in devices})}대")
                    + "." + note + self._no_voltage(request))
            tables.append(("", [{"호스트(Host)": d["host"], "GPU": d["model"],
                                 "연산 사용률(Compute %)": f1(d.get("util")),
                                 "메모리 사용률(Mem %)": f1(d.get("mem_pct")),
                                 "메모리 사용 / 전체(Used / total GB)":
                                     f"{f1(gb(d.get('mem_used')))} / {f1(gb(d.get('mem_total')))}",
                                 "온도(Temp C)": f1(d.get("temp")),
                                 "전력 / 한도(Power / limit W)": f"{f1(d.get('power'))} / {f1(d.get('power_limit'))}",
                                 "vGPU VM": f1(n_vgpu.get(d["host_id"]))} for d in devices]))
            used = {"host_stats": ["gpu:N|utilization_average", "gpu:N|mem.usage_average",
                                   "gpu:N|mem.used_average", "gpu:N|total_memory_average",
                                   "gpu:N|temperature_average", "gpu:N|power.used_latest",
                                   "gpu|numberOfVGpuConfiguredVms"],
                    "host_property": ["gpu:N|device_name", "gpu:N|power_limit"]}
        elif mode == "temp":
            def state(d):
                t = d.get("temp")
                if t is None or d["slowdown"] is None:
                    return "-"
                if d["shutdown"] is not None and t >= d["shutdown"]:
                    return "CRITICAL"
                return "THROTTLING" if t >= d["slowdown"] else "OK"
            devices.sort(key=lambda d: -(d.get("temp") or 0))
            hot = [d for d in devices if state(d) in ("THROTTLING", "CRITICAL")]
            # 2026-10-14 화면 대조: 긴 첫 줄의 "성능저하 기준" 을 "위험 수준" 으로 바꿔 옮겼다 -- 판정은 영어로.
            # "현재값" 을 "회전율" 로 두 번 옮겼다(2026-10-14 재대조) -- gemma 가 스스로 쓰는 "현재" 로.
            head = f"GPU 온도(Temperature) 현재(current), THROTTLING(>= slowdown) GPU {len(hot)}개 / 전체 {n}개."
            head += self._no_voltage(request)
            tables.append(("", [{"호스트(Host)": d["host"], "GPU": d["model"], "온도(Temp C)": f1(d.get("temp")),
                                 "성능저하 기준(Slowdown C)": f1(d["slowdown"]),
                                 "종료 기준(Shutdown C)": f1(d["shutdown"]), "상태(Status)": state(d)}
                                for d in devices]))
            used = {"host_stats": ["gpu:N|temperature_average"],
                    "host_property": ["gpu:N|slowdown_temperature", "gpu:N|shutdown_temperature"]}
        elif mode == "power":
            def pct(d):
                return (d["power"] / d["power_limit"] * 100
                        if d.get("power") is not None and d["power_limit"] else None)
            devices.sort(key=lambda d: -(d.get("power") or 0))
            capped = [d for d in devices if pct(d) is not None and pct(d) >= 100]
            # "전력 높은 순" 을 "전력 낮은 순" 으로 뒤집어 옮겼다(2026-10-14 화면 대조) -- 정렬은 영어로만.
            head = f"GPU 전력(Power) 현재(current), AT LIMIT GPU {len(capped)}개 / 전체 {n}개. 정렬(sort): Power W desc."
            head += self._no_voltage(request)
            tables.append(("", [{"호스트(Host)": d["host"], "GPU": d["model"], "전력(Power W)": f1(d.get("power")),
                                 "전력 제한(Limit W)": f1(d["power_limit"]), "제한 대비(Of limit %)": f1(pct(d)),
                                 "상태(Status)": "-" if pct(d) is None else ("AT LIMIT" if pct(d) >= 100 else "OK")}
                                for d in devices]))
            used = {"host_stats": ["gpu:N|power.used_latest"], "host_property": ["gpu:N|power_limit"]}
        elif mode == "slow":
            def signals(d):
                s = []
                if d.get("temp") is not None and d["slowdown"] is not None and d["temp"] >= d["slowdown"]:
                    s.append("THERMAL")
                if d.get("power") is not None and d["power_limit"] and d["power"] >= d["power_limit"]:
                    s.append("POWER LIMIT")
                if d.get("mem_pct") is not None and d["mem_pct"] >= 90:
                    s.append("GPU MEM >= 90%")
                return ", ".join(s) or "0 signals"
            flagged = [d for d in devices if signals(d) != "0 signals"]
            # "병목" 을 "뽑은" 으로 옮겼다(2026-10-14 화면 대조) -- 짧게, 판정은 영어로.
            head = (f"GPU 현재(current), 신호(signals) 있는 GPU {len(flagged)}개 / 전체 {n}개. "
                    "작업 단위 원인(job level cause): 0건(not in Operations).")
            tables.append(("", [{"호스트(Host)": d["host"], "사용률(Util %)": f1(d.get("util")),
                                 "GPU 메모리(Mem %)": f1(d.get("mem_pct")),
                                 "온도 / 기준(Temp / slowdown C)": f"{f1(d.get('temp'))} / {f1(d['slowdown'])}",
                                 "전력 / 제한(Power / limit W)": f"{f1(d.get('power'))} / {f1(d['power_limit'])}",
                                 "신호(Signals)": signals(d)} for d in devices]))
            used = {"host_stats": ["gpu:N|utilization_average", "gpu:N|mem.usage_average",
                                   "gpu:N|temperature_average", "gpu:N|power.used_latest"],
                    "host_property": ["gpu:N|slowdown_temperature", "gpu:N|power_limit"]}
        elif mode == "capacity":
            per_host = {}
            for d in devices:
                h = per_host.setdefault(d["host"], {"n": 0, "models": set(), "modes": set(), "free": 0.0, "total": 0.0})
                h["n"] += 1
                h["models"].add(str(d["model"]))
                h["modes"].add(str(d["mode"]))
                if d.get("mem_total") is not None:
                    h["total"] += gb(d["mem_total"])
                    h["free"] += gb(d["mem_total"] - (d.get("mem_used") or 0))
            head = f"GPU {n}개, GPU 호스트 {len(per_host)}대입니다(전체 호스트 {n_hosts}대)."
            m = re.search(r"(\d+)\s*개(?:의)?\s*gpu|gpu\s*(\d+)\s*개", request.lower())
            if m:
                want = int(m.group(1) or m.group(2))
                enough = [h for h, v in per_host.items() if v["n"] >= want]
                head += f" GPU {want}개 이상 호스트(hosts with >= {want} GPUs): {len(enough)}대."
            if re.search(r"예측|forecast|전망", request.lower()):
                # Operations 의 GPU 지표에는 용량 예측(남은 기간)이 없다. 현재 여유를 예측처럼 읽지 않게.
                head += " 예측(forecast) 값은 GPU 지표에 없음. 아래는 현재 여유(now)."
            tables.append(("", [{"호스트(Host)": h, "GPU 수(GPUs)": v["n"], "모델(Model)": ", ".join(sorted(v["models"])),
                                 "모드(Mode)": ", ".join(sorted(v["modes"])),
                                 "GPU 메모리 여유 / 전체(Free / total GB)": f"{f1(v['free'])} / {f1(v['total'])}"}
                                for h, v in sorted(per_host.items(), key=lambda kv: -kv[1]["n"])]))
            used = {"host_stats": ["gpu|numberOfGPUs", "gpu:N|mem.used_average", "gpu:N|total_memory_average"],
                    "host_property": ["gpu:N|device_name", "gpu:N|active_type"]}
        elif mode in ("mem", "top"):
            vms = await self._vgpu_vms()
            if mode == "mem":
                devices.sort(key=lambda d: -(d.get("mem_pct") or 0))
                vms.sort(key=lambda v: -(v["used"] or 0))
                # "높은 순입니다" 를 "높은 순은 없습니다" 로 뒤집어 옮겼다(2026-10-14 화면 대조) -- 정렬은 영어로.
                head = ("GPU 메모리(GPU memory) 현재(current), 정렬(sort): Mem % desc. "
                        "프로세스(process, PID): 0건(not in Operations), VM 단위(per VM).")
                tables.append(("", [{"호스트(Host)": d["host"], "GPU": d["model"],
                                     "사용 / 전체(Used / total GB)": f"{f1(gb(d.get('mem_used')))} / {f1(gb(d.get('mem_total')))}",
                                     "사용률(Mem %)": f1(d.get("mem_pct"))} for d in devices]))
                # 프로파일 열과 사용률: "프로파일 별로 vram 사용률" (2026-10-15 랩).
                profiles = await self._vgpu_profiles([v["id"] for v in vms])
                tables.append(("vGPU VM:", [{"VM": v["vm"], "vGPU 프로파일(Profile)": profiles.get(v["id"], "-"),
                                             "vGPU 메모리 사용 / 예약(Used / reserved GB)":
                                                 f"{f1(gb(v['used']))} / {f1(gb(v['reserved']))}",
                                             "사용률(Used %)": f1(100.0 * v["used"] / v["reserved"])
                                             if v["used"] is not None and v["reserved"] else "-"}
                                            for v in vms]))
                used = {"host_stats": ["gpu:N|mem.usage_average", "gpu:N|mem.used_average"],
                        "vm_property": ["vgpu|vgpu_total_mem_used", "vgpu|vgpu_total_mem_reserved"]}
            else:
                m = re.search(r"top\s*(\d+)|상위\s*(\d+)", request.lower())
                want = int(m.group(1) or m.group(2)) if m else 10
                vms.sort(key=lambda v: (-(v["compute"] or 0), -(v["used"] or 0)))
                head = (f"vGPU VM {len(vms)}개, 현재(current), 정렬(sort): Compute % desc. "
                        "작업·소유자(job, owner): 0건(not in Operations), VM 단위(per VM).")
                tables.append(("", [{"#": i + 1, "VM": v["vm"], "호스트(Host)": v["host"],
                                     "연산 사용률(Compute %)": f1(v["compute"]),
                                     "vGPU 메모리 사용(Used GB)": f1(gb(v["used"]))}
                                    for i, v in enumerate(vms[:want])]))
                used = {"vm_stats": ["vgpu|vgpu_total_compute_utilization"],
                        "vm_property": ["vgpu|vgpu_total_mem_used"]}
        elif mode == "idle":
            import time as _time
            rng = self._parse_time_range(request)
            if rng is None:
                end = int(_time.time() * 1000)
                rng = (end - 7 * 86400000, end)
            rows, bands, all_pts = [], {}, 0
            for d in devices:
                out = await self.invoke_api(
                    "post_suite_api_api_resources_stats_query",
                    body={"resourceId": [d["host_id"]], "statKey": [f"{d['dev']}|utilization_average"],
                          "begin": rng[0], "end": rng[1], "rollUpType": "AVG",
                          "intervalType": "HOURS", "intervalQuantifier": 1}, budget=500000)
                data = out.get("data")
                pts = []
                for v in (data.get("values") or []) if isinstance(data, dict) else []:
                    for s in ((v.get("stat-list") or {}).get("stat") or []):
                        pts += [(t, x) for t, x in zip(s.get("timestamps") or [], s.get("data") or [])
                                if isinstance(x, (int, float))]
                if not pts:
                    rows.append({"호스트(Host)": d["host"], "GPU": d["model"], "평균(avg %)": "-", "최대(max %)": "-",
                                 f"유휴 시간(idle hours, < {self._GPU_IDLE_PCT}%)": "0건(no data)"})
                    continue
                all_pts += len(pts)
                idle = sum(1 for _, x in pts if x < self._GPU_IDLE_PCT)
                rows.append({"호스트(Host)": d["host"], "GPU": d["model"],
                             "평균(avg %)": f"{sum(x for _, x in pts) / len(pts):.2f}",
                             "최대(max %)": f"{max(x for _, x in pts):.2f}",
                             f"유휴 시간(idle hours, < {self._GPU_IDLE_PCT}%)": f"{idle}/{len(pts)}"})
                for t, x in pts:
                    # KST 시각의 6시간 띠(00-06, 06-12, 12-18, 18-24).
                    band = ((t // 3600000 + 9) % 24) // 6
                    b = bands.setdefault(band, [0, 0, 0.0])
                    b[0] += 1
                    b[1] += 1 if x < self._GPU_IDLE_PCT else 0
                    b[2] += x
            if not all_pts:
                return self._cannot_answer(
                    "gpu utilization history returned no points for the period.",
                    f"GPU 사용률 기록(GPU utilization history) {self._kst(rng[0])} ~ {self._kst(rng[1])}: 0건(no data).",
                    prefix=False)
            rows.sort(key=lambda r: _num(r["평균(avg %)"]) if _num(r["평균(avg %)"]) is not None else 1e9)
            head = (f"GPU 사용률(Utilization) {self._kst(rng[0])[5:16]} ~ {self._kst(rng[1])[5:]}, "
                    f"1시간 평균(hourly avg) 기준입니다. 유휴(idle) 기준: {self._GPU_IDLE_PCT}% 미만(below).")
            tables.append(("", rows))
            tables.append(("시간대(Time of day, KST):",
                           [{"시간대(Hours KST)": f"{b * 6:02d}-{b * 6 + 6:02d}",
                             "평균 사용률(avg %)": f"{bands[b][2] / bands[b][0]:.2f}",
                             "유휴 비율(idle %)": f"{bands[b][1] / bands[b][0] * 100:.0f}"}
                            for b in sorted(bands, key=lambda b: -bands[b][1] / bands[b][0])]))
            used = {"host_stats": ["gpu:N|utilization_average"], "interval": "HOURS"}

        def render(k):
            # 줄였으면 몇 줄 중 몇 줄인지 적는다 -- 말없이 자르지 않는다.
            def shown(i, rows):
                return f" 표시(showing) {k[i]}/{len(rows)}." if k[i] < len(rows) else ""
            parts = [self._reply_with_table(head + shown(0, tables[0][1]), tables[0][1][:k[0]])]
            for i, (title, rows) in enumerate(tables[1:], 1):
                if rows:
                    parts.append(self._reply_with_table(title + shown(i, rows), rows[:k[i]]))
            return {"status": "ok", "ok": True, "reply": "\n\n".join(parts), "used": used}
        k = [len(rows) for _, rows in tables]
        result = render(k)
        # 넘치면 뒤 표부터 한 줄씩 줄인다(첫 표 = 질문의 답).
        while wire_len(result) > cap and any(x > 1 for x in k):
            i = max(range(len(k)), key=lambda j: (k[j] > 1, j))
            k[i] -= 1
            result = render(k)
        return result

    # "관리 컴포넌트(vCenter, NSX Manager, VCF Operations)의 마지막 백업 성공 시각"
    # (2026-10-08 질문 16). Operations 에 있는 백업 정보(실서버 확인):
    #   NSX Manager -- NSXTAdapter 의 ManagementCluster 속성 LastBackupTime(UTC 문자열,
    #     "2026/10/08 05:41:09:437" 이 14:45 KST 수집에 바뀜 = 14:41 KST), BackupEnabled.
    #   백업 작업 객체 -- VMWARE_INFRA_HEALTH 의 NSX_BACKUP_JOB / VCENTER_BACKUP_JOB(S) /
    #     SDDC_MANAGER_BACKUP_JOB, 속성 BACKUPJOB|STATE·NO_OF_DAYS_OLD. 이 환경은 NSX 만 3개.
    #   VCF -- VcfAdapterInstance 의 configuration|External_BackupServer_Configured.
    #   VCF Operations 자신 -- 백업 속성 없음.
    _BACKUP_WORDS = ("백업", "backup")
    _BACKUP_JOB_KINDS = {"NSX Manager": ("NSX_BACKUP_JOB",),
                         "vCenter": ("VCENTER_BACKUP_JOB", "VCENTER_BACKUP_JOBS"),
                         "SDDC Manager": ("SDDC_MANAGER_BACKUP_JOB",)}

    _BACKUP_COMPONENT_WORDS = (("vCenter", ("vcenter", "v센터", "브이센터")),
                               ("NSX Manager", ("nsx",)),
                               ("SDDC Manager", ("sddc",)),
                               ("VCF Operations", ("operations", "오퍼레이션", "ops ")))

    @classmethod
    def _backup_rows_asked(cls, request: str, rows: List[Dict[str, Any]]):
        """구성요소를 말했으면 그 행만: (행, 좁혔는지). "vcenter 백업 상태", "NSX Manager의 백업 상태도" 가
        앞 턴과 같은 세 구성요소 표를 받았다(2026-10-16 랩 대화 4·5턴). "VCF Operations 에서 …" 는
        어디에 묻는지이지 어느 구성요소인지가 아니다."""
        asked = cls._backup_components_asked(request)
        picked = [r for r in rows if r["구성요소"] in asked]
        # 물은 구성요소의 행이 0개여도 전체 표로 되돌리지 않는다: "SDDC Manager 백업 상태" 가 SDDC 행 없이
        # NSX·vCenter 표를 받아 그것이 답처럼 읽혔다(QA 2026-10-16). 0건은 _backup_missing 이 첫 줄에 적는다.
        if not asked or len(picked) == len(rows):
            return rows, False
        # 예외: Ops 만 말한 "Ops 백업 상태 알려줘" 는 Ops 어플라이언스 자신의 백업인지, Ops 에서 보이는
        # 백업인지 갈린다. Ops 행이 없는데 빈 답만 주면 운영자는 아무것도 못 본다 -- 0건을 첫 줄에 적고
        # (_backup_missing) 전체 표를 "다른 구성요소의 기록" 으로 붙인다(QA 2026-10-16 2차).
        if asked == {"VCF Operations"} and not picked:
            return rows, False
        return picked, True

    # "Operations 에서 vCenter 백업 상태", "ops 에서 백업 상태" 의 Ops 는 어디에 묻는지(장소)이지
    # 어느 구성요소의 백업인지가 아니다. 전에는 문장 맨 앞의 "VCF Operations 에서" 만 지워서
    # "ops 에서 …" 가 Ops 행만(0건) 받아 vCenter·NSX 행이 사라졌고, "Operations 에서 vCenter …" 에는
    # 묻지도 않은 "VCF Operations 백업 기록 0건" 이 붙었다(QA 2026-10-16 2차). 그래서 위치와 관계없이
    # 조사(에서/에/로 …)가 붙은 Ops 를 지운다. 조사 없는 "Ops 백업", "VCF Operations 의 백업" 은
    # 구성요소로 남는다. 뒤의 (?![가-힣]) 는 "ops 로그" 의 "로" 를 조사로 읽지 않으려는 것이다.
    _BACKUP_OPS_AS_PLACE = re.compile(
        r"(?<![a-z])(?:vcf\s*)?(?:operations|ops|오퍼레이션)\s*"
        r"(?:에서(?:의|는|도)?|에(?:는|도)?|으?로)(?![가-힣])")
    # SDDC Manager 도 같다: "SDDC Manager 에서 vCenter 백업 상태" 의 SDDC Manager 는 어디서 보는지인데
    # 구성요소로 읽혀 묻지도 않은 "SDDC Manager 백업 기록 0건" 이 첫 줄에 붙었다(QA 2026-10-16 3차).
    # 조사 규칙은 Ops 와 같게 두어, 조사 없는 "SDDC Manager 백업 상태" 는 그대로 구성요소다.
    _BACKUP_SDDC_AS_PLACE = re.compile(
        r"(?<![a-z])sddc\s*(?:manager|매니저)?\s*"
        r"(?:에서(?:의|는|도)?|에(?:는|도)?|으?로)(?![가-힣])")

    @classmethod
    def _backup_components_asked(cls, request: str) -> set:
        low = cls._BACKUP_OPS_AS_PLACE.sub(" ", request.lower())
        low = cls._BACKUP_SDDC_AS_PLACE.sub(" ", low)
        return {c for c, words in cls._BACKUP_COMPONENT_WORDS if any(w in low for w in words)}

    @classmethod
    def _backup_missing(cls, request: str, rows: List[Dict[str, Any]]) -> List[str]:
        """물었는데 행이 0개인 구성요소. "vCenter 와 SDDC Manager 백업" 이 SDDC 를 말없이 빼고
        vCenter 만 답했다(QA 2026-10-16) -- 물은 것이 비었으면 비었다고 첫 줄에 말한다."""
        asked = cls._backup_components_asked(request)
        have = {r["구성요소"] for r in rows}
        return [c for c, _ in cls._BACKUP_COMPONENT_WORDS if c in asked and c not in have]

    @_offers("backup")
    async def _backup_query(self, request: str, budget):
        """구성요소마다 마지막 백업 시각(KST)과 백업 작업 상태. Operations 값만."""
        import datetime as _dt

        async def resources(kind):
            out = await self.invoke_api("getResources", query={"resourceKind": kind},
                                        limit=200, budget=200000)
            return {(r.get("id") or r.get("identifier")): r.get("name")
                    for r in _as_records(out.get("data")) if r.get("id") or r.get("identifier")}

        def utc_to_kst(text):
            m = re.match(r"(\d{4})/(\d{2})/(\d{2}) (\d{2}):(\d{2}):(\d{2})", str(text or ""))
            if not m:
                return None
            t = _dt.datetime(*map(int, m.groups()), tzinfo=_dt.timezone.utc)
            return (t + _dt.timedelta(hours=9)).strftime("%Y-%m-%d %H:%M")

        # 백업 작업: 이름이 "inventory [ks-nsx9-mgr.rainbow.lab]" 처럼 대상이 괄호에 있다.
        jobs = {}   # 구성요소 -> 대상 이름 -> [(작업, 상태, 경과일)]
        for comp, kinds in self._BACKUP_JOB_KINDS.items():
            for kind in kinds:
                found = await resources(kind)
                props = await self._latest_props(list(found), ["BACKUPJOB|STATE",
                                                               "BACKUPJOB|NO_OF_DAYS_OLD"])
                for rid, name in found.items():
                    m = re.match(r"(.*?)\s*\[(.+?)\s*\]$", str(name))
                    job, target = (m.group(1), m.group(2)) if m else (name, "-")
                    p = props.get(rid, {})
                    jobs.setdefault(comp, {}).setdefault(target, []).append(
                        (job, p.get("BACKUPJOB|STATE"), p.get("BACKUPJOB|NO_OF_DAYS_OLD")))

        def job_text(lst):
            states = {}
            for _, st, _ in lst:
                states[str(st)] = states.get(str(st), 0) + 1
            days = [d for _, _, d in lst if isinstance(d, (int, float))]
            return (f"백업 작업(jobs) {len(lst)}개: " + ", ".join(f"{k} {v}" for k, v in states.items())
                    + (f", 경과(age) {int(max(days))}일" if days else ""))

        rows = []
        # NSX Manager: 마지막 백업 시각은 관리 클러스터 속성.
        nsx = await resources("ManagementCluster")
        nprops = await self._latest_props(list(nsx), ["LastBackupTime", "BackupEnabled"])
        nsx_targets = set()
        for rid, name in nsx.items():
            target = re.sub(r"^.*\[(.+?)\s*\]$", r"\1", str(name))
            nsx_targets.add(target)
            p = nprops.get(rid, {})
            basis = [f"백업 설정(Backup) {p['BackupEnabled']}"] if p.get("BackupEnabled") else []
            if jobs.get("NSX Manager", {}).get(target):
                basis.insert(0, job_text(jobs["NSX Manager"][target]))
            rows.append({"구성요소": "NSX Manager", "이름": target,
                         "마지막 백업(KST)": utc_to_kst(p.get("LastBackupTime")) or "-",
                         "근거": ", ".join(basis) or "Operations 백업 기록(records) 0건"})
        for target, lst in jobs.get("NSX Manager", {}).items():
            if target not in nsx_targets:
                rows.append({"구성요소": "NSX Manager", "이름": target, "마지막 백업(KST)": "-",
                             "근거": job_text(lst)})
        # vCenter: 백업 작업 객체만(이 환경은 0개).
        vcs = await resources("VMwareAdapter Instance")
        vjobs = jobs.get("vCenter", {})
        for name in sorted(set(vcs.values()) | set(vjobs)):
            rows.append({"구성요소": "vCenter", "이름": name, "마지막 백업(KST)": "-",
                         "근거": job_text(vjobs[name]) if vjobs.get(name)
                         else "Operations 백업 작업(jobs) 0개"})
        for target, lst in jobs.get("SDDC Manager", {}).items():
            rows.append({"구성요소": "SDDC Manager", "이름": target, "마지막 백업(KST)": "-",
                         "근거": job_text(lst)})
        # VCF Operations 자신: 백업 속성이 없다.
        for name in (await resources("vC-Ops-Cluster")).values():
            rows.append({"구성요소": "VCF Operations", "이름": name, "마지막 백업(KST)": "-",
                         "근거": "Operations 백업 기록(records) 0건"})
        vcf = await resources("VcfAdapterInstance")
        vprops = await self._latest_props(list(vcf), ["configuration|External_BackupServer_Configured"])
        sftp = [f"{vcf[rid]} {p.get('configuration|External_BackupServer_Configured')}"
                for rid, p in vprops.items()
                if p.get("configuration|External_BackupServer_Configured") is not None]

        missing = self._backup_missing(request, rows)
        rows, narrowed = self._backup_rows_asked(request, rows)
        timed = [r for r in rows if r["마지막 백업(KST)"] != "-"]
        # 첫 줄은 결론만, 설명은 세부 표(2026-10-13 자동 대조 16번: 긴 첫 줄의 낱말을 바꿔 썼다).
        head = ("마지막 백업 성공 시각은 다음과 같습니다." if timed   # "관리 컴포넌트(Item)" 으로 두 번 옮겼다
                else "백업 시각이 수집된 관리 컴포넌트 0개입니다.")
        if narrowed:
            head = f"{', '.join(dict.fromkeys(r['구성요소'] for r in rows))} 백업: " + head
        others = missing == ["VCF Operations"] and not narrowed and bool(rows)
        if missing:
            # 첫 줄 맨 앞에 -- 뒤에 두면 gemma 가 줄여 옮길 때 빠진다. "없음" 이 아니라 Operations 기록 0건.
            gone = f"{', '.join(missing)} 백업 기록 0건(no backup records in Operations)."
            if others:
                # Ops 만 물었고 Ops 행이 없어 전체 표를 붙인 경우(_backup_rows_asked). 표가 Ops 의 답처럼
                # 읽히지 않도록 다른 구성요소의 기록이라고 적는다.
                gone += " 아래는 다른 구성요소의 백업 기록입니다(records of the other components)."
            head = gone + (" " + head if rows else "")
        info = [("기준(Basis)", "Operations 수집, KST"),
                ("'-' 표시", "Operations 백업 기록 0건 -- 각 제품 화면에서 확인")]
        if sftp:
            # "외부" 를 gemma 가 새 대화에서도 두 번 "오류" 로 옮겼다(2026-10-12 캡처 16번) -- 영어로.
            info.append(("VCF external SFTP backup", ", ".join(sftp)))

        def render(k):
            h = head if k >= len(rows) else f"{head} (표시 {k}/{len(rows)})"
            return {"status": "ok", "ok": True, "reply": self._reply_with_info(h, info, rows[:k]),
                    "used": {"nsx": "ManagementCluster LastBackupTime(UTC -> KST)",
                             "jobs": [k2 for ks in self._BACKUP_JOB_KINDS.values() for k2 in ks]}}
        # 상한은 wire_len 으로 잰다. 전체 표를 붙이는 경우가 생겨(위) 줄 수가 늘 수 있다 -- 넘치면 행을
        # 줄이고 몇 개 중 몇 개인지 첫 줄에 적는다(말없이 자르지 않는다).
        cap = budget or self.config.max_response_chars
        k = len(rows)
        result = render(k)
        while wire_len(result) > cap and k > 1:
            k -= 1
            result = render(k)
        return result

    # "지난달 대비 용량, 성능, 장애 추이를 비교해줘" -- 전에는 "장애" 만 보고 지난달
    # 알림 197건 중 2행 목록이 나갔다(2026-10-08 질문 18). 두 기간을 나란히 센다.
    _COMPARE_WORDS = ("대비", "비교", "compare", "compared", " vs", "전월", "전주")

    def _asks_to_compare(self, request: str) -> bool:
        """종류를 특정하지 않은 "기간 대비 비교" 질문인지."""
        low = request.lower()
        return (any(w in low for w in self._COMPARE_WORDS)
                and self._parse_time_range(request) is not None
                and self._detect_resource_kind(request) is None)

    @_offers("compare")
    async def _compare_periods(self, request: str, budget):
        """앞 기간과 뒤 기간의 용량·성능·장애를 한 표로. 값은 모두 Operations 값."""
        import time as _time
        DAY = 86_400_000
        now = int(_time.time() * 1000)
        p1 = self._parse_time_range(request)
        if p1[1] < now - 3_600_000:        # 지난달·지난주: 그 다음부터 지금까지와 비교
            p2 = (p1[1], now)
        else:                               # 지난 7일 대비: 그 앞 같은 길이와 비교
            p1, p2 = (p1[0] - (p1[1] - p1[0]), p1[0]), p1

        def label(p):
            return f"{self._kst(p[0])[5:10]}~{self._kst(p[1] - 1)[5:10]}"

        async def ids(kind):
            out = await self.invoke_api("getResources", query={"resourceKind": kind},
                                        limit=500, budget=500000)
            return [r.get("id") or r.get("identifier") for r in _as_records(out.get("data"))
                    if r.get("id") or r.get("identifier")]

        async def series(rids, key, p, rollup="AVG"):
            # 기간마다 따로 조회한다 -- 한 번에 받아 시각으로 나누면 1일 묶음의 시각이
            # 경계에 걸려 하루가 엉뚱한 기간으로 갈 수 있다.
            got = {}
            for i in range(0, len(rids), 100):
                out = await self.invoke_api(
                    "post_suite_api_api_resources_stats_query",
                    body={"resourceId": rids[i:i + 100], "statKey": [key], "begin": p[0],
                          "end": p[1], "rollUpType": rollup, "intervalType": "DAYS",
                          "intervalQuantifier": 1}, budget=500000)
                data = out.get("data")
                for v in (data.get("values") or []) if isinstance(data, dict) else []:
                    for s in ((v.get("stat-list") or {}).get("stat") or []):
                        pts = [(t, x) for t, x in zip(s.get("timestamps") or [], s.get("data") or [])
                               if isinstance(x, (int, float))]
                        if pts:
                            got[v.get("resourceId")] = pts
            return got

        def mean_of_means(got):
            ms = [sum(x for _, x in pts) / len(pts) for pts in got.values() if pts]
            return sum(ms) / len(ms) if ms else None

        def max_of(got):
            xs = [x for pts in got.values() for _, x in pts]
            return max(xs) if xs else None

        def last_sum(got):
            xs = [pts[-1][1] for pts in got.values() if pts]
            return sum(xs) if xs else None

        hosts, dss = await ids("HostSystem"), await ids("Datastore")
        # vSAN 데이터스토어의 지연은 vSAN Cluster 객체에 있다(데이터스토어 키는 VMFS 만).
        vsans = await ids("VirtualSANDCCluster")
        # 지연은 데이터스토어 객체의 키로 -- 호스트 집계 키는 vSAN 환경에서 0 만 왔다
        # (VMFS 데이터스토어는 Datastore 에 datastore|totalLatency_average 가 있다).
        lat_key = "datastore|totalLatency_average"
        alert_op = self.index.get("post_suite_api_api_alerts_query")
        cols = {}
        first = {}
        for name, p in (("p1", p1), ("p2", p2)):
            cpu = await series(hosts, "cpu|capacity_usagepct_average", p)
            cpu_max = await series(hosts, "cpu|capacity_usagepct_average", p, "MAX")
            mem = await series(hosts, "mem|usage_average", p)
            lat = await series(dss, lat_key, p)
            vlat = await series(vsans, "vsan|performance|total_latency", p) if vsans else {}
            used = await series(dss, self._DS_USED_SPACE, p)   # vCenter "사용됨" 기준(_latency_key_for_kind 참고)
            cap = await series(dss, "diskspace|capacity", p)
            stamps = [t for g in (cpu, used) for pts in g.values() for t, _ in pts]
            # 1일 묶음 시각은 구간 끝 -- 하루 빼야 데이터 시작일(09-16)이 맞다(_topn_query 와 같음).
            first[name] = (min(stamps) - DAY) if stamps else None
            alerts = []
            if alert_op is not None:
                out = await self.invoke_api(alert_op.op_id, query={"pageSize": 1000},
                                            body={"activeOnly": False, "startTimeRange":
                                                  {"startTime": p[0], "endTime": p[1]}},
                                            budget=5_000_000)
                alerts = [a for a in _as_records(out.get("data")) if isinstance(a, dict)]
            u, c = last_sum(used), last_sum(cap)
            # 일평균의 날 수는 데이터가 있는 날부터 센다(지난달은 09-17 부터).
            start = max(p[0], first[name] or p[0])
            days = max(1.0, (p[1] - start) / DAY)
            crit = sum(1 for a in alerts if a.get("criticality") in ("CRITICAL", "IMMEDIATE"))
            cols[name] = {
                "데이터스토어 사용량(GB, end)": u,
                "데이터스토어 사용률(%)": (u / c * 100) if u is not None and c else None,
                "호스트 CPU 평균(avg %)": mean_of_means(cpu),
                "호스트 CPU 최대(max %)": max_of(cpu_max),
                "호스트 메모리 평균(avg %)": mean_of_means(mem),
                "VMFS 지연 평균(avg ms)": mean_of_means(lat),
                "vSAN 지연 평균(avg ms)": mean_of_means(vlat),
                "알람 건수(alerts)": len(alerts),
                "알람 일평균(alerts per day)": len(alerts) / days,
                "CRITICAL+IMMEDIATE 알람": crit,
            }

        def num(x):
            return "-" if x is None else f"{x:,.2f}".rstrip("0").rstrip(".")

        def diff(a, b):
            if a is None or b is None:
                return "-"
            d = b - a
            return "0" if abs(d) < 0.005 else ("+" if d > 0 else "") + num(d)

        # 열 이름에 날짜를 넣었더니 gemma 가 머리글 칸을 비우고 열을 밀었다(2026-10-13 자동 대조 18번).
        # 열 이름은 짧게, 날짜는 첫 행으로.
        h1, h2 = "Before", "After"   # "현재 기간" 을 두 번 연속 "Tracem" 으로 옮겼다(2026-10-13)

        def cover(name, p):
            f = first[name]
            if f is None:
                return "0일"
            start = max(p[0], f)
            return (f"{self._kst(start)[5:10]}~{self._kst(p[1] - 1)[5:10]} "
                    f"{max(1, round((p[1] - start) / DAY))}일치")
        # 데이터 범위·대상 수도 표의 행으로. 첫 줄에 두었더니 gemma 가 "… 비교 결과입니다." 로 줄여
        # 썼다(2026-10-13 자동 대조 18번) -- 첫 줄을 그 모양으로 두고 세부는 표에.
        rows = [{"항목(Item)": "기간(period)", h1: label(p1), h2: label(p2), "변화(Change)": "-"},
                {"항목(Item)": "실제 데이터(data)", h1: cover("p1", p1), h2: cover("p2", p2), "변화(Change)": "-"},
                ]   # 대상 수 행은 뺐다 -- "같음" 을 gemma 가 "없음" 으로 뒤집었다(2026-10-13 자동 대조 18번)
        rows += [{"항목(Item)": k, h1: num(cols["p1"][k]), h2: num(cols["p2"][k]),
                  "변화(Change)": diff(cols["p1"][k], cols["p2"][k])} for k in cols["p1"]]
        groups = {"데이터스토어 사용량(GB, end)": "용량", "데이터스토어 사용률(%)": "용량",
                  "알람 건수(alerts)": "장애", "알람 일평균(alerts per day)": "장애", "CRITICAL+IMMEDIATE 알람": "장애"}
        for r in rows[2:]:
            r["항목(Item)"] = f"[{groups.get(r['항목(Item)'], '성능')}] {r['항목(Item)']}"
        # 이 비교는 늘 1일 묶음이다(위 intervalType DAYS) -- 하루가 몇 시부터인지도 행으로.
        rows.insert(2, {"항목(Item)": self._DAY_SPAN[0], h1: self._DAY_SPAN[1], h2: self._DAY_SPAN[1],
                        "변화(Change)": "-"})
        head = f"{label(p1)} 대비 {label(p2)} 비교 결과입니다."
        return {"status": "ok", "ok": True, "reply": self._reply_with_table(head, rows),
                "used": {"interval": "1일 평균(CPU 최대는 1일 최대)", "alerts": "startTime 기준"}}

    # "지금 우리 VCF 환경에서 가장 시급한 개선 항목 3가지는?" (2026-10-08 질문 19) --
    # 검색 점수 53 으로 처리 못함이었다. "시급함" 은 서버가 지어내지 않는다. Operations
    # 가 이미 판정한 것만 모아(진행 중 알림, 용량 분석의 남은 기간, Findings(진단),
    # Rightsizing) 아래 규칙 순서로 세우고, 규칙을 답에 적는다(HA 판단과 같은 방식).
    _PRIORITY_WORDS = ("시급", "우선순위", "우선 순위", "개선 항목", "개선 사항", "개선사항",
                       "개선할", "개선해야", "조치해야", "해결해야", "먼저 해야", "급한",
                       "priority", "priorities", "가장 위험", "리스크 항목")
    # 짧게: 진행 중 알림의 "조치 방법은?" 추천이 들어갈 자리가 없었다(2026-10-13, 답 998자).
    _PRIORITY_RULE = ("ACTIVE CRITICAL/IMMEDIATE alerts -> capacity left <= 30 days -> "
                      "Findings -> capacity left <= 90 days -> Rightsizing")

    @_offers("priority")
    async def _priority_query(self, request: str, budget):
        """Operations 판정 항목을 규칙 순서로 세워 상위 N 개."""
        m = re.search(r"(\d+)\s*(?:가지|개|건)", request)
        n = max(1, min(int(m.group(1)), 10)) if m else 3
        items = []      # (순위키, 항목, 대상, 근거)

        async def names_of(kind):
            out = await self.invoke_api("getResources", query={"resourceKind": kind},
                                        limit=500, budget=500000)
            return {(r.get("id") or r.get("identifier")): r.get("name")
                    for r in _as_records(out.get("data")) if r.get("id") or r.get("identifier")}

        # 1) 진행 중 CRITICAL/IMMEDIATE 알림.
        alert_op = self.index.get("post_suite_api_api_alerts_query")
        active = []
        if alert_op is not None:
            out = await self.invoke_api(alert_op.op_id, query={"pageSize": 1000},
                                        body={"activeOnly": True,
                                              "alertCriticality": ["CRITICAL", "IMMEDIATE"]},
                                        budget=5_000_000)
            active = [a for a in _as_records(out.get("data")) if isinstance(a, dict)]
        groups = {}
        for a in active:
            groups.setdefault((a.get("alert") or "-", a.get("criticality")), []).append(a)
        # 대상 칸에 건수만 있었다("1건") -- 어느 객체인지가 대상이다(2026-10-12 캡처 19번).
        rids = sorted({a.get("resourceId") for a in active if a.get("resourceId")})
        rnames = {}
        if rids:
            got = await self.invoke_api("getResources", query={"resourceId": rids[:500]},
                                        limit=500, budget=500000)
            rnames = {(r.get("id") or r.get("identifier")): r.get("name")
                      for r in _as_records(got.get("data"))}
        for (name, crit), lst in groups.items():
            objs = sorted({str(rnames.get(a.get("resourceId"), (a.get("resourceId") or "-")[:8]))
                           for a in lst})
            who = ", ".join(objs[:2]) + (f" +{len(objs) - 2}" if len(objs) > 2 else "")
            items.append(((0, self._CRIT_ORDER.get(crit, 9), -len(lst)), f"ACTIVE alert: {name}",
                          who, f"{crit}, {len(lst)}건"))
        # 2·4) 용량 분석의 남은 기간(Operations Capacity). 클러스터·데이터스토어.
        for kind, label in (("ClusterComputeResource", "클러스터"), ("Datastore", "데이터스토어")):
            nm = await names_of(kind)
            if not nm:
                continue
            # 대상이 최대 500개라 응답 예산을 키운다(최근값 읽기는 _latest_values 하나로).
            days = await self._latest_values(nm, "OnlineCapacityAnalytics|timeRemaining", budget=500000)
            pct = await self._latest_values(nm, "OnlineCapacityAnalytics|capacityRemainingPercentage",
                                            budget=500000)
            for rid, d in days.items():
                if d > 90:
                    continue
                items.append(((1 if d <= 30 else 3, d, 0), f"{label} 용량 소진 임박(capacity running out)",
                              nm.get(rid, rid),
                              f"time remaining {d:g} days"
                              + (f", capacity remaining {pct[rid]:.1f}%" if rid in pct else "")))
        # 3) Findings(Operations 진단). 심각도 → 진단(Diagnostic) → 대상 수.
        sev_order = {"critical": 0, "immediate": 1, "warning": 2, "info": 3}
        fop = self.index.get("queryFindings")
        aop = self.index.get("queryAffectedObjects")
        findings = []
        if fop is not None:
            out = await self.invoke_api(fop.op_id, query={"pageSize": 200},
                                        body={"filter": {}}, budget=500000)
            data = out.get("data")
            findings = (data.get("findings") or []) if isinstance(data, dict) else []
        for f in findings:
            sev = str(f.get("severity") or "").lower()
            who = f"{f.get('affectedObjectsCount') or 0}개"
            if aop is not None and f.get("ruleUuid"):
                got = await self.invoke_api(aop.op_id, path_params={"ruleUuid": f["ruleUuid"]},
                                            query={"pageSize": 20}, body={"filter": {}},
                                            budget=200000)
                data = got.get("data")
                objs = [o.get("name") for o in ((data.get("affectedObjects") or [])
                                                 if isinstance(data, dict) else []) if o.get("name")]
                total = f.get("affectedObjectsCount") or len(objs)
                if objs:
                    who = ", ".join(sorted(objs)[:2]) + (f" 외 {total - 2}" if total > 2 else "")
            rule = str(f.get("ruleName") or "-")
            km = re.search(r"_KB_(\d+)$", rule)
            title = re.sub(r"_KB_\d+$", "", rule).replace("_", " ")
            items.append(((2, sev_order.get(sev, 9),
                           0 if f.get("findingType") == "Diagnostic" else 1,
                           -(f.get("affectedObjectsCount") or 0)),
                          f"Findings: {title}", who,
                          f"{sev.upper()}, {f.get('category')}"
                          + (f", KB {km.group(1)}" if km else "")))
        # 5) Rightsizing(오버사이즈) -- 회수 가능량.
        rs = await self._optimization_query(request, "rightsize", "OVERSIZED")
        tot = rs.get("totals") if isinstance(rs, dict) else None
        if tot and tot.get("vms"):
            items.append(((4, 0, 0), "Rightsizing: OVERSIZED VM", f"VM {tot['vms']}대",
                          f"reclaim vCPU {tot['vcpu']}, MEM {tot['memGB']:g} GB"))

        items.sort(key=lambda x: x[0])
        # "순위" 를 "선위" 로, "진행 중 알림" 을 "진급 중 알람"·"긴급 알람" 으로 옮겼다(2026-10-12·13) --
        # 순번 열은 "#", 알림 항목은 영어로. 첫 줄은 결론만, 규칙·건수는 세부 표.
        rows = [{"#": i + 1, "항목(Item)": it[1], "대상(Object)": it[2], "Operations 근거(Evidence)": it[3]}
                for i, it in enumerate(items[:n])]
        head = f"가장 시급한 개선 항목 {len(rows)}개입니다."
        info = [("후보(Candidates)", f"Operations 항목 {len(items)}개 중 상위 {len(rows)}개"),
                ("서버 규칙(Server rule)", self._PRIORITY_RULE),
                ("ACTIVE CRITICAL/IMMEDIATE 알람", f"{len(active)}건")]
        out = {"status": "ok", "ok": True, "reply": self._reply_with_info(head, info, rows),
               "used": {"sources": ["alerts(active)", "OnlineCapacityAnalytics|timeRemaining",
                                    "diagnostics/findings", "rightsize(OVERSIZED)"]}}
        # "10가지" 를 물으면 1,103자로 상한을 넘었다(2026-10-13) -- 뒤 행부터 빼고 몇 개를 보였는지 적는다.
        cap = budget or self.config.max_response_chars
        asked = len(rows)
        while len(rows) > 1 and wire_len(out) > cap:
            rows = rows[:-1]
            info[0] = ("후보(Candidates)",
                       f"Operations 항목 {len(items)}개 중 상위 {asked}개, 크기 제한으로 {len(rows)}개 표시")
            out["reply"] = self._reply_with_info(
                f"가장 시급한 개선 항목 {asked}개 중 {len(rows)}개 표시입니다.",
                info, rows)
        # 표에 진행 중 알림이 있으면 그 알림의 Operations 권고를 먼저 권한다(_alert_fix_query).
        fixes = [f"{it[1].split(': ', 1)[1]} 알림 조치 방법은?"
                 for it in items[:n] if it[1].startswith("ACTIVE alert: ")]
        if fixes:
            suggest.offer(out, fixes[:1] + suggest.ROUTE_NEXT["priority"],
                          self.config.max_response_chars, wire_len, asked=request)
        return out

    # 클러스터 남은 기간·남은 용량은 capacity.py 에 있다(2026-10-19 옮김). 테스트와 query()·_shared_routes 가
    # 이 이름들을 부르므로 얇은 위임으로 남긴다. 추천 붙이기(@_offers("runway"))는 여기 메서드에 걸린다 --
    # capacity.routes() 가 svc._runway_query·svc._headroom_query 를 부르므로 그 경로에도 붙는다.
    _RUNWAY_WORDS = capacity.RUNWAY_WORDS
    _RUNWAY_KEYS = capacity.RUNWAY_KEYS
    _HEADROOM_WORDS = capacity.HEADROOM_WORDS
    _HEADROOM_KEYS = capacity.HEADROOM_KEYS
    _TREND_USAGE = capacity.TREND_USAGE

    def _asks_for_runway(self, request: str) -> bool:
        return capacity.asks_for_runway(self, request)

    async def _pick_clusters(self, request: str, name: str):
        return await capacity.pick_clusters(self, request, name)

    async def _latest_values(self, rids, key: str, budget: int = 200000, current: bool = False) -> Dict[str, float]:
        return await capacity.latest_values(self, rids, key, budget, current)

    def _asks_for_headroom(self, request: str) -> bool:
        return capacity.asks_for_headroom(self, request)

    @_offers("runway")
    async def _headroom_query(self, request: str, name: str, budget):
        return await capacity.headroom(self, request, name, budget)

    @_offers("runway")
    async def _runway_query(self, request: str, name: str, budget):
        return await capacity.runway(self, request, name, budget)

    async def _usage_trend(self, picked, span) -> Dict[str, Dict[str, str]]:
        return await capacity.usage_trend(self, picked, span)

    async def _capacity_routes(self, request: str, name: str, budget):
        return await capacity.routes(self, request, name, budget)

    def _next_page(self, budget) -> Dict[str, Any]:
        cap = budget or self.config.max_response_chars
        out = paging.next_page(lambda head, rows: {"status": "ok", "ok": True,
                                                   "reply": self._reply_with_table(head, rows)},
                               lambda o: wire_len(o) <= cap) if self.config.paging else None
        if out is None:
            return {"status": "ok", "ok": True,
                    "reply": ("이어서 보여줄 Operations 목록이 없습니다(이전 목록이 끝났거나 15분이 지남). "
                              "질문을 다시 해 주세요(no list to continue).")}
        return out

    # "관리 중인 VCF 인스턴스와 도메인별 현재 버전" -- 감지가 없을 때는 이름에
    # vcf 가 든 VM 목록이 답처럼 나갔다(2026-10-08). VCF 어댑터에 인스턴스
    # (VCF 버전)와 도메인(유형·상태·vCenter·NSX 버전)이 있고, ESXi 는 도메인 ->
    # vCenter -> 데이터센터 -> 클러스터 -> 호스트로 따라가 모은다.
    # "우리 vcf 버전 호환성 안맞는거 있어?" 는 버전 표가 답이되, 호환성 판정은 이 서버가 못 한다고 표에 적는다
    # (_vcf_versions_query 의 _COMPAT_ASK). "호환" 만 있고 "버전" 이 없는 문장도 같은 표로(2026-11-10 159).
    # A compatibility question gets the version table plus a "not checked" line (_COMPAT_ASK); "호환" without
    # "버전" routes to the same table (159, 2026-11-10).
    _VERSION_WORDS = ("버전", "version", "빌드", "build", "호환", "compatib", "interop")
    _COMPAT_ASK = re.compile(r"호환|compatib|interop|상호\s*운용", re.I)
    # 하드웨어·펌웨어·드라이버·VMware Tools·게스트 OS 의 호환성은 BOM 이 아니라 HCL(Broadcom Compatibility Guide)·Interop
    # Matrix 의 일이다 -- "vcf 하드웨어 호환성 확인" 에 "함께 검증한 조합" 이 나갔다(관리자 QA #439 3번).
    # Hardware, firmware, driver, VMware Tools and guest-OS compatibility belong to the HCL / Interop Matrix, not the
    # BOM -- "vcf hardware compatibility" got "validated set" (admin QA on #439, item 3).
    _COMPAT_HW = re.compile(r"하드웨어|hardware|(?<![a-z])hcl(?![a-z])|호환\s*가이드|compatibility\s*guide|펌웨어|firmware"
                            r"|드라이버|driver|(?<![a-z])tools(?![a-z])|게스트|guest|(?<![a-z])os(?![a-z])|서버\s*모델"
                            r"|(?<![a-z])(?:nic|hba|ssd|nvme|cpu)(?![a-z])", re.I)
    _VCF_SCOPE_WORDS = ("vcf", "인스턴스", "instance", "도메인", "domain", "sddc")
    # "VCF 현황정보 알려줘" 가 "모르는 질문(no route)" 이었다(2026-10-16 랩, 합친 에이전트). vCenter 만
    # 붙인 에이전트는 vCenter·NSX 버전 표로 답했다. 주제 없이 VCF(인프라) 전체의 현황·개요를 물으면
    # 인스턴스·도메인·vCenter·NSX·ESXi 버전 표가 그 답이다. 알림·용량·인증서 같은 주제가 있으면
    # 그 경로의 질문이므로 넘기지 않는다.
    # "상태" 는 넣지 않는다: "VCF 전체 상태 어때?" 는 건강 질문이라 버전 표가 "다 괜찮다" 로 읽힌다(QA A2).
    _OVERVIEW_WORDS = ("현황", "개요", "overview", "요약", "정보", "구성", "구성도", "구조도", "토폴로지",
                       "topology", "도식", "다이어그램", "diagram", "그림")
    # 대상이 VCF 전체여야 한다. "VCF Operations 에서 클러스터 정보 요약" 의 vcf 는 제품 이름이고, 그 질문은
    # 클러스터 목록의 질문이다(QA A1) -- 제품 이름은 지우고 본다. "sddc manager" 도 장비 하나다.
    _OVERVIEW_PRODUCT = re.compile(r"vcf\s*(?:operations|automation|ops|logs?)\w*(?:\s*for\s*\w+)?|sddc\s*manager")
    _OVERVIEW_SCOPE = re.compile(r"vcf|vmware\s*cloud\s*foundation|sddc|인프라|infrastructure|전체\s*환경|플릿|fleet")
    # "인프라 상태 요약" 은 플릿 구성도가 붙는 현황이다(2026-10-20 관리자) -- "상태" 만은 아니다("VCF 전체 상태
    # 어때?" 는 알림 요약), 기간이 붙어도 아니다("이번 주 상태 요약").
    _OVERVIEW_STATE = re.compile(r"상태\s*(?:요약|현황|개요|구성도|그림)")
    _OVERVIEW_PERIOD = re.compile(r"이번\s*주|지난|어제|오늘|금주|this\s*week|최근")
    _OVERVIEW_NOT = re.compile(
        r"알림|알람|경고|alert|alarm|이슈|문제|조치|장애|용량|capacity|성능|cpu|메모리|memory|gpu|vsan|백업|backup"
        r"|인증서|cert|비밀번호|패스워드|password|로그|\blog|(?<![a-z])vms?(?![a-z])|가상\s*머신|호스트|host"
        r"|데이터스토어|datastore|네트워크|network|라이선스|라이센스|license|규정|compliance|권장|개선|추이|trend"
        r"|지난|top\s*\d|상위|방법|절차|클러스터|cluster|리소스\s*풀|resource\s*pool|객체|object|nsx|vcenter"
        r"|esxi|패치|patch|기능|feature|업그레이드|upgrade|서비스|service|상태"
        # 심각도·건강 요약은 알림 요약이지 플릿 구성도가 아니다(QA 95299d7 M3).
        r"|심각|critical|immediate|위험|건강|헬스|health")

    # 객체 이름 안의 vcf/sddc 는 범위가 아니다: "ks-sddc9-mgr 정보 알려줘", "vcf01-esx01 정보",
    # "ks-vcf-ops01 구성 정보" 가 VCF 전체 버전 표로 나갔다(QA 2026-10-16) -- 장비 하나를 물은 것이다.
    # 하이픈·점·숫자가 붙은 낱말이면 이름으로 보고 지운다. "VCF9", "vcf9.1" 처럼 vcf + 버전 숫자뿐인
    # 낱말은 이름이 아니라 "VCF 9" 를 붙여 쓴 것이라 남긴다.
    _OVERVIEW_NAME_TOKEN = re.compile(r"[\w.\-]*(?:vcf|sddc)[\w.\-]*")

    @staticmethod
    def _drop_name_tokens(m) -> str:
        tok = m.group(0).strip(".-")
        if re.fullmatch(r"vcf\d+(?:\.\d+)*", tok):
            return tok
        return " " if re.search(r"[\-.\d]", tok) else tok

    def _asks_vcf_overview(self, request: str) -> bool:
        low = self._OVERVIEW_PRODUCT.sub(" ", request.lower())
        low = self._OVERVIEW_NAME_TOKEN.sub(self._drop_name_tokens, low)
        if not self._OVERVIEW_PERIOD.search(low):
            low = self._OVERVIEW_STATE.sub(" 요약 ", low)
        return (bool(self._OVERVIEW_SCOPE.search(low)) and any(w in low for w in self._OVERVIEW_WORDS)
                and not self._OVERVIEW_NOT.search(low))

    _DIAGRAM_ASK = re.compile(r"구성도|구조도|토폴로지|topology|도식|다이어그램|diagram|그림|그려")

    @_offers("vcf_versions")
    async def _vcf_overview_query(self, request: str, budget):
        """VCF 현황: 플릿 구성도(mermaid) + 버전 표. "구성도·그림" 을 물으면 그림을 먼저(상한 전체로) 넣고
        표는 남는 자리에, "현황·개요·요약" 이면 표를 먼저 넣고 그림은 남는 자리에 -- 4k 프로필(1000)에서
        "VCF 현황" 의 버전 표가 그림에 밀려 빠졌다(QA 95299d7 M1). 버전만 물으면 _vcf_versions_query 가
        따로 답하고, 그림을 끈 배포(API_TREND_CHART=off)는 버전 표 그대로."""
        token = _REL_CACHE.set({})
        try:
            out = await self._vcf_overview_body(request, budget)
            # 답 크기를 잰 뒤에 붙인다(답 안에 실어 두면 그만큼 상한 판정이 달라진다). / Added after the fit was measured.
            bad = _REL_CACHE.get().get("_fleet_bad")
        finally:
            _REL_CACHE.reset(token)
        return self._offer_health_followups(out, bad, request, budget)

    def _health_followups(self, bad) -> List[str]:
        """"상태 주의(not GREEN)" 의 개체마다 "왜 그 색이야?" 한 문장(심한 색부터), 그다음 가장 심한 개체의 알림 원인 로그
        분석 한 문장. 159 화면(2026-10-26)에서 esx11 RED·vCenter ORANGE 아래 후속이 백업·인증서·알람이라 상태와 무관했다
        (관리자). 색 질문은 이 서버의 _asks_health_reason 이 그대로 받는 꼴만(이름이 그 판별에 걸리는지 확인해 넣는다),
        로그 문장은 게이트웨이가 logs_incident 로 보내는 꼴("<이름> 알림 원인 로그 분석", handover.asks_for_alert_logs).
        One "why is it that colour?" per not-GREEN object (worst first), then one alert-cause log analysis for the
        worst one. On the 159 screen (2026-10-26) the follow-ups under esx11 RED / vCenter ORANGE were backups,
        certificates and alerts, unrelated to the state (admin). A colour question only in the shape this server's
        _asks_health_reason takes (checked per name); the log sentence in the shape the gateway sends to
        logs_incident ("<name> 알림 원인 로그 분석", handover.asks_for_alert_logs)."""
        out: List[str] = []
        worst = ""
        for name, _kind, colour in bad or []:
            q = f"{name} 이 왜 {colour} 상태야?"
            plain = self._health_reason_target(q, "") == ("name", name)
            if not plain:
                # 공백·괄호가 든 이름("vSAN Cluster(ks-mgmt-cl01)")은 따옴표로 -- 건너뛰면 RED 가 빠지고 YELLOW 만 칩이 됐다
                # (159 11-11, 관리자: 알림이 있는 객체는 모두, 심각도 순으로).
                # A name with spaces or brackets goes in quotes: skipped, the RED object vanished and only the YELLOW ones
                # were offered (159, 11-11; admin: every object with alerts, most severe first).
                q = f"'{name}' 이 왜 {colour} 상태야?"
                if self._health_reason_target(q, "") != ("name", name):
                    continue
            out.append(q)
            # 로그 분석 칩은 이름 낱말로 찾을 수 있는 가장 심한 개체만 -- 따옴표 이름을 로그 도구는 다른 객체(같은 이름의 컴퓨트
            # 클러스터)로 읽어 "심각한 알림 없음" 이라 답했다(159 11-11).
            # The log chip only for the worst object the logs can find by its name word: a quoted name was read by the
            # logs tool as another object (the compute cluster of the same name) with "no severe alert" (159, 11-11).
            if plain:
                worst = worst or name
            if len(out) >= 5:
                break
        if worst:
            out.append(f"{worst} 알림 원인 로그 분석")
        return out

    def _offer_health_followups(self, out: Dict[str, Any], bad, request: str, budget) -> Dict[str, Any]:
        """플릿 현황 답의 next: 상태 주의 개체의 후속을 앞에, 기존 일반 후속(vcf_versions)을 뒤에. 상태 주의가 없으면 그대로
        (@_offers 가 전처럼 붙인다). / The fleet answer's next: health follow-ups first, then the usual ones."""
        qs = self._health_followups(bad) if bad else []
        if not qs or not isinstance(out, dict) or not out.get("ok") or "next" in out:
            return out
        # 상태 주의 객체는 모두(심한 색부터) -- 셋에서 자르면 넷째 객체와 로그 분석 칩이 빠졌다. 일반 칩은 상태 칩이 셋보다 적을 때만
        # 남은 자리를 채운다(159 11-11, 관리자: 알림이 있는 객체는 모두 칩으로, 심각도 순으로).
        # Every not-GREEN object, worst first -- cut at three, the fourth object and the log chip fell off. The usual chips
        # fill in only when there are fewer than three health chips (159, 11-11; admin).
        return suggest.offer(out, qs + list(suggest.ROUTE_NEXT.get("vcf_versions", [])),
                             budget or self.config.max_response_chars, wire_len, asked=request,
                             most=max(suggest.MAX, len(qs)))

    async def _vcf_overview_body(self, request: str, budget):
        cap = budget or self.config.max_response_chars
        info = await topology.fleet(self) if self.config.trend_chart == "mermaid" else None
        if info is None:
            return await self._vcf_versions_query(request, budget)
        _REL_CACHE.get()["_fleet_bad"] = info.get("bad")

        def measure(text):
            return wire_len({"reply": text}) - wire_len({"reply": ""})
        # 자리 어림은 수만 쓴 범위(line_short)로 한다: 이름 판으로 어림하니 큰 플릿의 그림이 접히거나 빠졌다(QA #40 H2).
        facts = info["line_short"] + " " + info["status"]
        used = {"resourceKind": "VcfAdapterInstance", "op_id": "getRelationship", "chart": "fleet"}
        # 범위 줄은 이름 판 -> 수만 쓴 판 -> 생략 순으로 넣어 본다. 그림을 접기 전에 범위 줄부터 뺀다: 접지 않은 그림에
        # 범위가 다 보이는데, 랩(도메인 1개)이 1000 에서 "도메인 ×1 · vCenter 1 · 클러스터 1" 한 칸으로 접혔고
        # 900~950 에서는 그림이 빠졌다(QA #40 리뷰 M1).
        lines = (info["line"], info["line_short"], "")
        charts = topology.fleet_charts(info)

        def merged(ver, chart, cut, line, reading=topology.FLEET_READING):
            head, _, table = ver["reply"].partition("\n\n")
            # 범위는 줄마다 한 단계라 그림 아래에 따로 둔다(한 줄에 늘어놓은 수가 읽히지 않았다, 관리자 2026-10-21).
            out = dict(ver, reply="\n\n".join(p for p in (head, chart and chart + ("\n" + reading if reading else ""), line,
                                                             info["status"] + (" " + cut if cut else ""), table) if p),
                       used=used)
            out.pop("next", None)
            return out

        # 그림만 나가는 답도 첫 줄은 무엇의 그림인지 말한다: 바로 ```mermaid 로 시작하면 에이전트가 앞뒤 설명 없이
        # 블록만 옮겼다(QA #40 리뷰 M2, main 은 "VCF 플릿(Fleet) ks-fleet 구성: …" 로 시작).
        title = (f"VCF 플릿(Fleet) {info['name']} 구성도(diagram)." if info.get("name")
                 else "VCF 플릿(Fleet) 구성도(diagram).")

        def chart_only(chart, cut, hint, line, reading=topology.FLEET_READING):
            # 요약(merged)과 같은 순서: 그림 -> 범위 -> 상태(QA #40 낮음 -- 둘이 달랐다).
            reply = "\n\n".join(p for p in (title, chart and chart + ("\n" + reading if reading else ""), line, info["status"] + (" " + cut if cut else ""), hint) if p)
            return {"status": "ok", "ok": True, "reply": reply, "used": used,
                    "note": "Operations 관계(플릿 -> 인스턴스 -> 도메인 -> vCenter -> 클러스터·저장소·네트워크, SDDC Manager·Automation)로 그린 구성도."}

        def first_fit(make, options):
            # 줄어드는 순서: 범위 이름 판 -> 수만 쓴 판 -> 범위 없음 -> 읽는 법 줄 없음 -> 그림 접기. 읽는 법 줄(dev-A 2026-11-04)은 범위 줄이
            # 다 빠진 뒤에, 그림을 접기 전에 뺀다. / Shed in this order: the named scope, the counted scope, no scope, no reading line, then fold.
            for chart, cut in options:
                for line, reading in [(ln, topology.FLEET_READING) for ln in lines] + [("", "")]:
                    out = make(chart, cut, line, reading)
                    if wire_len(out) <= cap:
                        return out
            return None

        if self._DIAGRAM_ASK.search(request.lower()):
            hint = "버전 표(versions): \"VCF 버전 알려줘\"."
            chart, cut = topology.fit_fleet(info, cap - measure(facts) - measure(hint) - measure(title) - 160, measure)
            room = cap - measure(chart) - measure(facts) - 140
            if chart and room > 450:
                ver = await self._vcf_versions_query(request, room)
                if ver.get("ok"):
                    # 표를 넣으려고 그림을 접지는 않는다 -- 그림을 물은 질문이다. 범위 줄만 넣고 뺀다.
                    out = first_fit(lambda c, k, line, rd: merged(ver, c, k, line, rd), [(chart, cut)])
                    if out:
                        return out
            out = first_fit(lambda c, k, line, rd: chart_only(c, k, hint, line, rd), charts + [("", topology._FLEET_LEFT_OUT)])
            return out or chart_only("", topology._FLEET_LEFT_OUT, "", "")
        ver = await self._vcf_versions_query(request, max(450, cap - measure(facts) - 140))
        if not ver.get("ok"):
            return ver
        # 접었다는 문장(cut)은 그림 자리 밖에 붙는다: 자리를 어림으로 맞추면 그 문장만큼 넘쳐 그림을 통째로 버렸다
        # (QA #40 H2, 3 인스턴스 x 3 도메인이 2800 에서 그림 없이 1,657자). 그래서 그림마다 실제로 잰다.
        out = first_fit(lambda c, k, line, rd: merged(ver, c, k, line, rd),
                        charts + [("", "구성도(diagram): \"VCF 구성도 그려줘\".")])
        if out:
            return out
        # 마지막 대체도 다시 잰다: 상한 1000 에서 범위 줄과 상태가 버전 표 예산을 넘겨 1,133자가 나갔다(QA #40 H1).
        out = merged(ver, "", "", "")
        if wire_len(out) <= cap:
            return out
        return ver if wire_len(ver) <= cap else out

    @_offers("vcf_versions")
    async def _vcf_versions_query(self, request: str, budget):
        """VCF 인스턴스마다 VCF 버전, 도메인별 유형·상태·vCenter·NSX·ESXi 버전."""
        listing = await self.invoke_api("getResources", query={"resourceKind": "VcfAdapterInstance"},
                                        limit=50, budget=200000)
        # 조회 실패를 "0개(not found)" 로 말하지 않는다 -- HTTP 503 이 "VCF 어댑터가 없다" 로 읽혔다(QA 2026-10-16).
        why = self._read_failed(listing)
        if why:
            return self._cannot_answer(
                f"VcfAdapterInstance read failed: {why}",
                f"VCF 인스턴스(VcfAdapterInstance) 조회 실패(read failed): {why}. "
                "확인할 곳(Where to check): Operations 연결과 계정(brcm-setup check).",
                prefix=False)
        instances = {(r.get("id") or r.get("identifier")): r.get("name")
                     for r in _as_records(listing.get("data"))
                     if (r.get("id") or r.get("identifier")) and r.get("name")}
        if not instances:
            return {"error": "not_found",
                    "detail": "VCF 인스턴스(VcfAdapterInstance): Operations 0개(not found).",
                    "next_step": "VCF 어댑터가 구성돼 있는지 확인해 달라고 안내."}
        inst_props = await self._latest_props(instances, ["configuration|VCF_Version"])
        fleets = {iid: await self._fleet_of(iid) for iid in instances}
        # 블록 = (제목, 행들, 도메인 조회 실패 이유). 크기를 맞출 때 다시 그리려고 문자열로 굳히지 않는다.
        blocks, n_domains, failed = [], 0, []
        # 호환성을 물었으면 인스턴스마다 BOM 대조 줄(bom.py). 릴리스 BOM 이 없으면 빈 줄 -> 아래 "판정 안 함" 으로.
        # A compatibility question gets a BOM line per instance (bom.py); no table for that release -> "not checked".
        compat = bool(self._COMPAT_ASK.search(request or ""))
        compat_hw = compat and bool(self._COMPAT_HW.search(request or ""))
        bom_lines, bom_short, bom_states = [], [], {}
        for iid, iname in instances.items():
            domains, dwhy = await self._children_checked(iid, ("VCFDomain",))
            dom_info = []
            dprops = await self._latest_props(domains, [
                "configuration|DomainType", "configuration|DomainState",
                "configuration|VCVersion", "configuration|NSXVersion"])
            rows = []
            for did, dname in sorted(domains.items(), key=lambda x: str(x[1])):
                p = dprops.get(did, {})
                # ESXi: 도메인 -> vCenter 어댑터 -> 데이터센터 -> 클러스터 -> 호스트.
                # 중간 관계 조회가 실패하면 "-"(값 없음)가 아니라 실패로 적는다.
                hosts, hwhy = {}, ""
                vcs, w = await self._children_checked(did, ("VMwareAdapter Instance",))
                hwhy = hwhy or w
                for vc in vcs:
                    dcs, w = await self._children_checked(vc, ("Datacenter",))
                    hwhy = hwhy or w
                    for dc in dcs:
                        cls_, w = await self._children_checked(dc, ("ClusterComputeResource",))
                        hwhy = hwhy or w
                        for cl in cls_:
                            hs, w = await self._children_checked(cl, ("HostSystem",))
                            hwhy = hwhy or w
                            hosts.update(hs)
                hver = await self._latest_props(hosts, ["summary|version"])
                vers = [p2.get("summary|version") for p2 in hver.values() if p2.get("summary|version")]
                esxi = ", ".join(f"{v} ({vers.count(v)}대)" for v in sorted(set(vers))) or "-"
                if hwhy:
                    # 읽은 버전이 하나도 없으면 "일부" 가 아니다 -- vCenter 어댑터 관계부터 실패해
                    # 호스트를 하나도 못 읽었는데 "호스트 일부 조회 실패" 라고 적었다(QA 2026-10-16 2차).
                    esxi = (esxi + ", 호스트 일부 조회 실패(read failed)" if vers
                            else "호스트 조회 실패(read failed)")
                rows.append(f"| {dname} | {p.get('configuration|DomainType', '-')} | "
                            f"{p.get('configuration|DomainState', '-')} | "
                            f"{p.get('configuration|VCVersion', '-')} | "
                            f"{p.get('configuration|NSXVersion', '-')} | {esxi} |")
                dom_info.append((dname, p.get("configuration|VCVersion", ""), p.get("configuration|NSXVersion", ""), vers))
            n_domains += len(rows)
            if dwhy:
                failed.append(f"{iname} ({dwhy})")
            ver = inst_props.get(iid, {}).get("configuration|VCF_Version", "-")
            if compat and not compat_hw:
                line, short_line, states = bom.verdict(iname, ver, dom_info)
                if line:
                    bom_lines.append(line)
                    bom_short.append(short_line)
                    bom_states.update({f"{iname}/{k}": v for k, v in states.items()})
            fleet = f" (플릿(Fleet) {fleets[iid]})" if fleets.get(iid) else ""
            blocks.append((f"**{iname}** -- VCF {ver}{fleet}", rows, dwhy))
        # VCF Automation 은 인스턴스 아래가 아니라 따로 수집된다.
        auto = await self.invoke_api("getResources", query={"resourceKind": "AutomationAdapter Instance"},
                                     limit=10, budget=200000)
        autos = {(r.get("id") or r.get("identifier")): r.get("name")
                 for r in _as_records(auto.get("data")) if (r.get("id") or r.get("identifier"))}
        aprops = await self._latest_props(autos, ["General|vcfaProductVersion"])
        # 첫 줄·끝 줄은 짧게(2026-10-13 자동 대조 10번: "(instances)", "(version)" 을 빼고 옮겼다).
        tail = [f"{autos[a]} 버전: {p['General|vcfaProductVersion']}"
                for a, p in aprops.items() if "General|vcfaProductVersion" in p]
        names = sorted({f for f in fleets.values() if f})
        # 도메인을 못 읽은 인스턴스가 있으면 "도메인 N개" 는 센 것이 아니다 -- 첫 줄에 실패를 적는다.
        dom = (f"도메인 {n_domains}개" if not failed
               else f"읽은 도메인 {n_domains}개(도메인 조회 실패(domain read failed): {', '.join(failed)})")
        head = ((f"VCF 플릿(Fleet) {', '.join(names)}: " if names else "")
                + f"VCF 인스턴스 {len(instances)}개, {dom}의 현재 버전입니다.")
        # 호환성을 물었으면 첫 줄에 "판정 안 함" 을 서버가 적는다. 버전 표만 나가자 모델이 "별도의 호환성 오류나 경고는
        # 나타나지 않습니다" 라고 지어 썼다(159, 2026-11-10) -- Operations API 에는 상호운용성 매트릭스가 없다.
        # "VCF 전체 상태 어때?" 의 버전 표가 "다 괜찮다" 로 읽힌 것(QA A2)과 같은 꼴.
        # When compatibility was asked the server writes "not checked" first: with the bare table the model invented
        # "no compatibility errors or warnings" (159, 2026-11-10). The Operations API has no interoperability matrix.
        # BOM 표가 있는 릴리스면 대조 결과(bom.verdict)가 그 자리를 대신한다(2026-11-10 저녁) -- 일치/다른 릴리스/표에 없음을
        # 근거(BOM 출처)와 함께 적고, 표에 없는 릴리스(9.0.x …)만 "판정 안 함" 으로 남는다.
        # With a BOM table for the release the comparison takes this place; only releases without a table stay "not checked".
        base_head = head

        def compat_prefix(short: bool) -> str:
            if not compat:
                return ""
            if compat_hw:
                return ("하드웨어·펌웨어·드라이버·VMware Tools·게스트 OS 호환성은 BOM 밖이라 이 서버는 판정하지 않습니다(not checked)"
                        " -- 아래는 설치된 VCF 구성 요소 버전뿐. 확인할 곳(Where to check): Broadcom Compatibility Guide(HCL), "
                        "Interoperability Matrix, vSAN HCL DB 건강 점검.\n")
            if bom_lines:
                return "\n".join(bom_short if short else bom_lines) + "\n"
            return ("호환성(interoperability) 판정은 이 서버가 하지 않습니다(not checked, 이 릴리스의 BOM 표 없음) -- 아래는 설치된 "
                    "버전뿐. 확인할 곳(Where to check): Broadcom Interoperability Matrix, VCF Operations 업그레이드 사전 점검(pre-check).\n")
        header = ["| 도메인(Domain) | 유형(Type) | 상태(State) | vCenter | NSX | ESXi |", "|---|---|---|---|---|---|"]

        def render(nb, ks, short: bool = False, table: bool = True):
            # BOM 머리줄이 줄이는 단계 밖에 있어 상한 500·700 에서 973자가 나갔다(관리자 QA #439 2번) -- 짧은 꼴, 그 다음 표 없이.
            # The BOM line sat outside the ladder and 973 chars went out at cap 500/700 (admin QA on #439, item 2):
            # the short form, then the head alone.
            head = compat_prefix(short) + base_head
            # 3 인스턴스 x 8 도메인이 3,356자로 상한(2,800)을 넘었다(QA 2026-10-16) -- 줄였으면 몇 개 중
            # 몇 개를 보였는지 적는다. 말없이 자르지 않는다.
            parts = []
            for (title, rows, dwhy), k in zip(blocks[:nb], ks):
                shown = f" 표시(showing) {k}/{len(rows)}." if k < len(rows) else ""
                body = (rows[:k] if rows else
                        ["| 도메인 조회 실패(read failed) | - | - | - | - | - |" if dwhy
                         else "| - | - | - | - | - | - |"])
                parts.append("\n".join([title + shown, ""] + header + body))
            more = (f"\n\nVCF 인스턴스 표시(showing) {nb}/{len(blocks)}, 크기 제한(size limit)."
                    if nb < len(blocks) else "")
            if not table:
                reply = head + "\n\n표는 크기 제한으로 생략(table omitted, size limit) -- \"VCF 버전 알려줘\" 로 따로."
            else:
                reply = (head + "\n\n" + "\n\n".join(parts) + more
                         + ("\n\n" + "\n".join(tail) if tail else ""))
            return {"status": "ok", "ok": True, "reply": reply,
                    "note": ("Operations 가 수집한 버전(VCF 어댑터, vCenter, NSX, 호스트 속성)."
                             + (" Print the first line (BOM comparison) as is -- add no verdict of your own."
                                if compat and bom_lines and not compat_hw else
                                " Compatibility is NOT checked here -- print the first line as is, add no verdict."
                                if compat else "")),
                    "used": {"resourceKind": "VcfAdapterInstance",
                             **({"compatibility": "bom", "bom": bom_states} if compat and bom_lines and not compat_hw
                                else {"compatibility": "not checked"} if compat else {})}}
        cap = budget or self.config.max_response_chars
        nb, ks = len(blocks), [len(r) for _, r, _ in blocks]
        out = render(nb, ks)
        # 먼저 가장 긴 블록의 행을 한 줄씩(모든 인스턴스가 보이게), 그래도 넘치면 뒤 인스턴스부터 뺀다. 그래도 넘치면 BOM 줄을
        # 짧은 꼴로, 마지막에는 표 없이 머리줄만(판정은 남는다).
        short = False
        while wire_len(out) > cap:
            if any(k > 1 for k in ks[:nb]):
                i = max(range(nb), key=lambda j: ks[j])
                ks[i] -= 1
            elif nb > 1:
                nb -= 1
            elif compat and bom_lines and not short:
                short = True
            else:
                break
            out = render(nb, ks, short)
        # 호환 질문일 때만 표를 뺀다 -- 다른 호출자(VCF 현황의 버전 표, 좁은 room)는 전처럼 표를 그대로 받아 자기가 맞춘다.
        # Only a compatibility question drops the table; other callers (the VCF overview with a tight room) fit it themselves.
        if compat and wire_len(out) > cap:
            out = render(nb, ks, short, table=False)
            out["used"]["shrunk"] = "table omitted (over cap)"
        if compat and wire_len(out) > cap:
            out["used"].pop("bom", None)            # 구성요소별 상태는 reply 첫 줄이 이미 말한다 / the first line already says it
        return out

    # 비밀번호 만료 질문. VCF 9 Operations 의 Fleet 비밀번호 관리가 VCF 가 관리하는
    # 계정(ESX·vCenter·NSX·SDDC Manager·Operations ...)의 상태(ACTIVE/EXPIRING/
    # EXPIRED)와 만료일을 준다 -- 비밀번호 값은 이 응답에 없다. 감지가 없을 때는
    # 검색이 사용자 목록 API(점수 43)를 골라 "처리 못함" 으로 나갔다(2026-10-08).
    _PASSWORD_WORDS = ("패스워드", "비밀번호", "password", "암호", "자격 증명", "자격증명",
                       "credential")

    @classmethod
    def _asks_password(cls, low: str) -> bool:
        """비밀번호 낱말이 있는가 -- "암호화" 의 "암호" 는 세지 않는다. "vSAN 암호화 켜져 있어?" 가 비밀번호 만료 계정
        표("만료 임박 계정 0개")로 답했다: 숫자는 사실이지만 물은 것의 답이 아니다(#517, 159 에서 재현).
        A password word, not the "암호" inside "암호화": "is vSAN encryption on?" got the expiring-accounts table --
        true numbers that answer nothing asked (#517, reproduced on 159)."""
        return any(w in low for w in cls._PASSWORD_WORDS if w != "암호") or bool(re.search(r"암호(?!화)", low))

    @_offers("password")
    async def _password_query(self, request: str, budget):
        """VCF 관리 계정의 비밀번호 상태별 개수와 만료가 가까운 계정."""
        import time as _time
        op = self.index.get("getVcfPasswordAccounts")
        if op is None:
            return None
        out = await self.invoke_api(op.op_id, query={"pageSize": 500}, body={},
                                    budget=5_000_000)
        data = out.get("data")
        accts = (_as_records(data.get("vcfPasswordAccounts")) if isinstance(data, dict)
                 else _as_records(data))
        if not out.get("ok") and not accts:
            return {"error": "request_failed", "detail": "비밀번호 계정 조회가 실패했습니다.",
                    "used": {"op_id": op.op_id}}
        status = [a.get("status") or "NO_STATUS" for a in accts]
        counts = ", ".join(f"{s} {status.count(s)}개" for s in sorted(set(status), key=lambda s: -status.count(s)))
        types = sorted({str(a.get("accountType") or "-") for a in accts})
        now = int(_time.time() * 1000)
        # expiryDate 0 은 "만료 없음" 이다(SDDC Manager admin, vCenter root 등 4개).
        # 그대로 정렬했더니 1970-01-01, -20735일 로 맨 위에 올라왔다(2026-10-08).
        dated = sorted((a for a in accts if isinstance(a.get("expiryDate"), (int, float))
                        and a["expiryDate"] > 0), key=lambda a: a["expiryDate"])
        no_expiry = len(accts) - len(dated)
        # 만료 임박·만료는 Operations 가 매긴 상태가 기준. 숫자로 적어 모델이 그대로
        # 옮기게 한다(부정문 대신 "EXPIRING 0개").
        expiring = status.count("EXPIRING")
        expired = status.count("EXPIRED")

        def row(a):
            days = (a["expiryDate"] - now) // 86_400_000
            return (f"| {self._kst(a['expiryDate'])[:10]} | {days}일 | "
                    f"{a.get('displayApplianceType') or a.get('appliance') or '-'} | "
                    f"{a.get('applianceFqdn') or '-'} | {a.get('userName') or '-'} | {a.get('status') or '-'} |")
        # 한국어 + 괄호 영어. "VCF 비밀번호 계정 27개" 를 gemma 가 "VCF 만료 임박 계정 27개" 로
        # 옮겨 27개 전부 만료 임박처럼 읽혔고(실제 0개), 표 제목을 빼 표가 "만료 임박 목록"
        # 처럼 보였다(2026-10-12). 결론(EXPIRING 0개)을 첫머리에, 표는 상태와 무관함을 적는다.
        # 첫 줄은 결론만, 나머지는 세부 표(2026-10-13 자동 대조 12번: 첫 문단에서 결론만 남기고 뺐다).
        head = f"만료 임박 계정 {expiring}개, 만료된 계정 {expired}개입니다."
        info = [("전체 계정(Accounts)", f"VCF 비밀번호 계정 {len(accts)}개"),
                ("상태(Status)", counts),
                ("만료일 미설정(No expiry date)", f"{no_expiry}개"),
                ("계정 유형(Type)", ", ".join(types)),
                ("출처(Source)", "Operations Fleet 비밀번호 관리")]
        cap = budget or self.config.max_response_chars

        def render(n):
            # 표 제목을 첫 문단 끝에 붙인다 -- 따로 두면 gemma 가 빼서(2026-10-12 캡처 12번)
            # "만료 임박 0개" 바로 아래 표가 만료 임박 목록처럼 보였다.
            table = ["| 만료일(Expiry) | 남은 일수(Days) | 구성 요소(Component) | FQDN | 계정(Account) | 상태(Status) |",
                     "|---|---|---|---|---|---|"]
            more = info + [("표 내역(Table)", f"만료일이 가장 가까운 계정 {n}개 (상태와 무관)")]
            return {"status": "ok", "ok": True,
                    "reply": "\n\n".join([self._reply_with_info(head, more, []),
                                          "\n".join(table + [row(a) for a in dated[:n]])]),
                    "used": {"op_id": op.op_id}}
        n = min(5, len(dated))
        result = render(n)
        while n > 1 and wire_len(result) > cap:
            n -= 1
            result = render(n)
        return result

    # 인증서 만료 질문. 비밀번호와 같은 Fleet 관리의 인증서 관리(certificates/query)가
    # VCF 구성요소(vCenter·NSX·ESX·SDDC Manager·Operations·Automation ...)의 인증서 57개를
    # 남은 일수·만료일·상태와 함께 준다(2026-10-12 확인). 전에는 카탈로그가 vCenter
    # 속성의 빈 만료일만 보고 "수집한 값이 없다" 고 답했다.
    _CERT_WORDS = ("인증서", "certificate", "ssl", "tls 인증")
    _CERT_SCOPE = (("vcenter", "vCenter"), ("nsx", "NSX Manager"), ("esx", "ESX"),
                   ("sddc", "SDDC Manager"), ("operations", "VCF Operations"),
                   ("automation", "VCF Automation"), ("supervisor", "Supervisor"))

    @_offers("certificate")
    async def _certificate_query(self, request: str, name: str, budget):
        """VCF 인증서 개수, N일 이내 만료 개수, 만료가 가까운 인증서."""
        op = self.index.get("getVcfCertificates")
        if op is None:
            return None
        out = await self.invoke_api(op.op_id, query={"pageSize": 500}, body={},
                                    budget=5_000_000)
        data = out.get("data")
        certs = (_as_records(data.get("vcfCertificateModels")) if isinstance(data, dict)
                 else _as_records(data))
        if not out.get("ok") and not certs:
            return {"error": "request_failed", "detail": "인증서 조회가 실패했습니다.",
                    "used": {"op_id": op.op_id}}
        # 몇 일 이내: "30일 이내", "3개월 안에", "1년" -- 없으면 30일.
        low = request.lower()
        m = re.search(r"(\d+)\s*(일|주|개월|달|년)", low)
        days = int(m.group(1)) * {"일": 1, "주": 7, "개월": 30, "달": 30, "년": 365}[m.group(2)] if m else 30
        # 구성요소를 말했으면 그것만("vCenter 인증서 만료일").
        scope = [label for word, label in self._CERT_SCOPE if word in low or word in (name or "").lower()]
        if scope:
            certs = [c for c in certs if c.get("displayApplianceType") in scope]
        if name and not scope:
            certs = [c for c in certs if name.lower() in str(c.get("applianceFqdn") or "").lower()]

        def left(c):
            d = c.get("daysToExpire")
            return d if isinstance(d, (int, float)) else 10 ** 9
        certs.sort(key=left)
        within = [c for c in certs if left(c) <= days]
        status = {}
        for c in certs:
            status[c.get("displayStatus") or "-"] = status.get(c.get("displayStatus") or "-", 0) + 1

        def when(c):
            e = c.get("expiryDate")
            return self._kst(e)[:10] if isinstance(e, (int, float)) and e > 0 else "-"

        def row(c):
            return (f"| {when(c)} | {left(c)} | {c.get('displayApplianceType') or '-'} | "
                    f"{c.get('applianceFqdn') or '-'} | {c.get('categoryDisplayName') or '-'} | "
                    f"{c.get('displayStatus') or '-'} |")
        # 한국어 + 괄호 영어(2026-10-12 사용자 선택). 0 도 숫자로 적는다(부정문 대신).
        # 첫 줄은 결론만, 나머지는 세부 표(2026-10-13 자동 대조 21번: 첫 문단을 한 문장으로 바꿔 썼다).
        # 구성요소를 말했으면(scope) 첫 문장에 -- 항목 표의 "(vCenter)" 를 없애면서(2026-10-20) "0개" 가 무엇의
        # 0개인지 문장에서 보이게 한다.
        head = f"{days}일 이내 만료되는 {'·'.join(scope) + ' ' if scope else ''}인증서 {len(within)}개입니다."
        info = [("전체 인증서(Certificates)", f"{len(certs)}개" + (f" ({', '.join(scope)})" if scope else "")),
                ("상태(Status)", ", ".join(f"{k} {v}" for k, v in status.items()))]
        if certs:
            info.append(("가장 빨리 만료(Soonest)", f"{left(certs[0])}일 후 (~{when(certs[0])}) "
                         f"{certs[0].get('displayApplianceType')} {certs[0].get('categoryDisplayName')}"))
        info.append(("출처(Source)", "Operations Fleet 인증서 관리"))
        cap = budget or self.config.max_response_chars
        listed = within if within else certs

        def render(n):
            # 표 제목·표시 개수·출처를 첫 문단 끝에 붙인다 -- 따로 두면 gemma 가 빼서 "0개" 바로
            # 아래 표가 만료 목록처럼 보였다(2026-10-12 캡처 21번, 비밀번호 12번과 같음).
            title = (f"{days}일 이내 만료 인증서 {n}개" if within
                     else f"만료일 가까운 순 {n}개")
            table = ["| 만료일(Expiry) | 남은 일수(Days) | 구성 요소(Component) | FQDN | "
                     "종류(Type) | 상태(Status) |", "|---|---|---|---|---|---|"]
            more = info + [("표 내역(Table)", f"{title} / 전체 {len(listed)}개")]
            return {"status": "ok", "ok": True,
                    "reply": "\n\n".join([self._reply_with_info(head, more, []),
                                          "\n".join(table + [row(c) for c in listed[:n]])]),
                    "used": {"op_id": op.op_id}}
        n = min(len(listed), 10 if within else 5)
        result = render(n)
        while n > 1 and wire_len(result) > cap:
            n -= 1
            result = render(n)
        return result

    @_offers("ha")
    async def _ha_query(self, request: str, budget):
        """클러스터마다 HA·Admission Control 현재 설정과 여유, 호스트 메모리 구성."""
        listing = await self.invoke_api(
            "getResources", query={"resourceKind": "ClusterComputeResource"},
            limit=50, budget=200000)
        clusters = {(r.get("id") or r.get("identifier")): r.get("name")
                    for r in _as_records(listing.get("data"))
                    if (r.get("id") or r.get("identifier")) and r.get("name")}
        if not clusters:
            return {"error": "not_found", "detail": "클러스터를 찾지 못했습니다."}
        prop_op = (self.index.get("queryLatestPropertiesOfResources")
                   or self.index.get("post_suite_api_api_resources_properties_latest_query"))
        props_of = self._latest_props

        def plain(v):
            """속성 값 정리: true/Enabled -> 켜짐, "25.0" -> 25."""
            s = str(v)
            if s.lower() in ("true", "enabled"):
                return "켜짐"
            if s.lower() in ("false", "disabled"):
                return "꺼짐"
            try:
                f = float(s)
                return int(f) if f == int(f) else round(f, 2)
            except ValueError:
                return s
        # 값을 먼저 다 모으고(raw), 마지막에 행을 짧게 만든다. 열이 11개였을 때
        # 작은 모델이 표를 옮기며 값을 섞었다(HA "켜짐" -> "클러스터", 2026-10-07).
        raw = {rid: {} for rid in clusters}
        got = await props_of(clusters, [k for _, k in self._HA_PROPS])
        for rid in clusters:
            p = got.get(rid, {})
            for col, key in self._HA_PROPS:
                if key in p:
                    raw[rid][col] = plain(p[key])
        latest_op = self.index.get("post_suite_api_api_resources_stats_latest_query")
        for col, key in self._HA_STATS:
            if latest_op is None:
                break
            out = await self.invoke_api(latest_op.op_id,
                                        body={"resourceId": list(clusters), "statKey": [key],
                                              "currentOnly": True}, budget=200000)
            data = out.get("data")
            for v in (data.get("values") or []) if isinstance(data, dict) else []:
                for st in (v.get("stat-list", {}).get("stat") or []):
                    nums = [x for x in (st.get("data") or []) if isinstance(x, (int, float))]
                    if nums and v.get("resourceId") in raw:
                        raw[v["resourceId"]][col] = plain(nums[-1])
        for rid in clusters:
            # 호스트 메모리 -- 크기가 다르면 퍼센트 값이 가장 큰 호스트 기준으로
            # 잡힌다(ks-mgmt-cl01: 1024 GB 1대 + 768 GB 3대 -> 메모리 31%).
            ch = await self.invoke_api("getRelationship",
                                       path_params={"id": rid, "relationshipType": "children"},
                                       budget=200000)
            hosts = {(h.get("id") or h.get("identifier")): h.get("name")
                     for h in _as_records(ch.get("data")) if h.get("kind") == "HostSystem"}
            mem = await props_of(hosts, ["hardware|memorySize"])
            sizes = [round(float(m["hardware|memorySize"]) / 1024 / 1024)
                     for h, m in mem.items() if h in hosts and "hardware|memorySize" in m]
            # VM 예약값 -- 슬롯 방식은 "가장 큰 예약" 으로 슬롯 하나의 크기를 정한다.
            # 이게 이 질문의 결정적 근거다(ks-mgmt-cl01: VM 100대 중 메모리 예약
            # 8대, CPU 예약 2대, 최대 64 GB / 28.8 GHz -- AI 모델 VM).
            vms = {}
            for hid in hosts:
                kids = await self.invoke_api("getRelationship",
                                             path_params={"id": hid, "relationshipType": "children"},
                                             budget=500000)
                vms.update({(v.get("id") or v.get("identifier")): v.get("name")
                            for v in _as_records(kids.get("data")) if v.get("kind") == "VirtualMachine"})
            res = await props_of(vms, ["config|cpuAllocation|reservation",
                                       "config|memoryAllocation|reservation",
                                       "summary|runtime|powerState"])
            # 슬롯은 켜진 VM 만 차지하고, 슬롯 크기도 켜진 VM 의 예약으로 정해진다.
            on = {v for v, p in res.items()
                  if str(p.get("summary|runtime|powerState", "")).lower() == "powered on"}

            def biggest(key, scale):
                """켜진 VM 기준 (예약 있는 VM 수, 최대값, 그 VM 이름)."""
                vals = [(float(p[key]) * scale, vms.get(v)) for v, p in res.items()
                        if v in on and key in p and float(p[key]) > 0]
                top = max(vals, default=(0, None))
                return len(vals), round(top[0], 1), top[1]
            # 슬롯 수 추정에 쓸 호스트 가용 용량(VM 에 줄 수 있는 CPU MHz, 메모리 KB).
            caps = {h: {} for h in hosts}
            for key in ("cpu|totalCapacity_average", "mem|totalCapacity_average"):
                if latest_op is None:
                    break
                out = await self.invoke_api(latest_op.op_id,
                                            body={"resourceId": list(hosts), "statKey": [key],
                                                  "currentOnly": True}, budget=200000)
                data = out.get("data")
                for v in (data.get("values") or []) if isinstance(data, dict) else []:
                    for st in (v.get("stat-list", {}).get("stat") or []):
                        nums = [x for x in (st.get("data") or []) if isinstance(x, (int, float))]
                        if nums and v.get("resourceId") in caps:
                            caps[v["resourceId"]][key] = nums[-1]
            raw[rid].update({
                "hosts_gb": sizes, "vms": len(vms), "vms_on": len(on),
                "host_caps": [(c["cpu|totalCapacity_average"] / 1000,
                               c["mem|totalCapacity_average"] / 1024 / 1024)
                              for c in caps.values()
                              if "cpu|totalCapacity_average" in c and "mem|totalCapacity_average" in c],
                "cpu_res": biggest("config|cpuAllocation|reservation", 1 / 1000),
                "mem_res": biggest("config|memoryAllocation|reservation", 1 / 1024 / 1024)})
        # 항목/값 두 열의 세로 표. 클러스터 하나를 10열 가로 표로 줬더니 작은
        # 모델이 값을 섞었다(HA "켜짐" -> "클러스터", 최대 예약 자리에 호스트
        # 메모리, 2026-10-07 두 번).
        per_cluster = {rid: self._ha_row(clusters[rid], raw[rid]) for rid in clusters}
        # 키 목록까지 싣으면 행 하나에도 1,000자를 넘어 _fit_items 가 행을
        # 다 버렸다(테스트에서 발견). 무엇을 불렀는지만 남긴다.
        used = {"op_id": prop_op.op_id if prop_op else None}

        def render(skip, keep=None):
            """완성된 답(제목 + 항목/값 표 + 판단)을 마크다운 한 덩어리로.

            작은 모델은 JSON 을 표로 다시 짜다가 값을 섞었다 -- 10열 가로 표도,
            2열 세로 표도 틀렸다(2026-10-07, "클러스터" 가 항목 칸에 반복되고
            "최세대 경고" 같은 말을 지어냄). 반면 `next` 처럼 완성된 문장을
            "그대로 옮겨라" 한 것은 한 번도 안 틀렸다. 그래서 답을 서버가 다
            쓰고 모델은 복사만 한다."""
            blocks = []
            shown = list(per_cluster.items())[:keep]
            for rid, items in shown:
                vals = {x["항목"]: x["값"] for x in items}
                lines = [f"{vals.get('클러스터')} HA Admission Control 판단 근거(evidence)", "",
                         "| 항목(Item) | 값(Value) |", "|---|---|"]
                lines += [f"| {x['항목']} | {x['값']} |" for x in items
                          if x["항목"] not in ("클러스터", "판단") and x["항목"] not in skip]
                # 권장도 표의 마지막 행으로. 표 아래 문장은 gemma 가 끝을 잘라 옮겼다(2026-10-13 자동 대조 9번).
                lines += [f"| 권장(Recommendation) | {vals.get('판단')} |"]
                blocks.append("\n".join(lines))
            # note("슬롯 수는 추정…")는 슬롯 행 값에 이미 있다. 빼야 추천 질문 자리가 난다
            # (2026-10-12 캡처 9번, 946자).
            if len(shown) < len(per_cluster):
                # 뺀 것을 말한다 -- 말없이 짧아진 목록은 클러스터가 그것뿐인 것으로 읽힌다.
                # Say what was left out -- a silently shorter list reads as all the clusters there are.
                blocks.append(f"클러스터 {len(per_cluster)}개 중 {len(shown)}개만 표시(showing {len(shown)} of "
                              f"{len(per_cluster)}). 나머지는 클러스터 이름을 넣어 다시 물어보세요.")
            return {"status": "ok", "ok": True, "reply": "\n\n".join(blocks), "used": used}
        # 크기가 넘치면 덜 중요한 항목부터 뺀다. 판단과 슬롯 추정은 남긴다.
        cap = budget or self.config.max_response_chars
        skip = []
        result = render(skip)
        for optional in ("장애 후 여유(Failover headroom)", "호스트(Hosts)", "VM(VMs)"):
            if wire_len(result) <= cap:
                break
            skip.append(optional)
            result = render(skip)
        # 선택 항목을 다 빼고도 넘친다: 클러스터가 많을 때(10개에서 1,500 상한에 1,678 자, QA #66 E5h).
        # 뒤에서부터 클러스터를 통째로 빼고, 클러스터의 권장 행은 빼지 않는다.
        # Still over with every optional row gone: many clusters (1,678 at the 1,500 cap with ten, QA #66 E5h).
        # Drop whole clusters from the end, never a cluster's recommendation row.
        keep = len(per_cluster)
        while wire_len(result) > cap and keep > 1:
            keep -= 1
            result = render(skip, keep)
        return result

    # 호스트 연결 끊김(Not Responding) 질문. Operations 는 "끊겼다" 는 알림과
    # 그 앞뒤의 지표·다른 알림은 갖고 있지만, 왜 끊겼는지(vCenter 이벤트, ESXi
    # 로그)는 갖고 있지 않다. 그래서 원인을 지어내지 않고 정황을 시간순으로
    # 모아 준다. 2026-10-07 esx08 09-21 사례: 13:05 네트워크 1.1 GB/s 급증,
    # 13:10 CPU·메모리 급감 + vSAN 유지보수 모드 알림, 13:30 끊김, 13:40 가동
    # 시간 512초(재부팅) -- 이 정황만으로도 계획된 유지보수 재부팅이 보인다.
    _DISCONNECT_WORDS = ("not responding", "notresponding", "응답 없음", "응답없음",
                         "응답하지", "연결 끊", "연결이 끊", "끊겼", "끊긴",
                         "disconnect", "lost connection", "연결 해제", "응답이 없",
                         "끊어진", "끊어졌", "호스트 다운", "호스트가 다운", "host down",
                         "통신 두절", "통신이 끊")
    _HOST_LOST_ALERTS = ("lost connection to vcenter", "not responding", "disconnected")
    _DISCONNECT_DEFAULT_DAYS = 30

    def _asks_about_disconnect(self, request: str) -> bool:
        """호스트가 끊겼던 일을 묻는 질문인지."""
        low = request.lower()
        return any(w in low for w in self._DISCONNECT_WORDS)

    @_offers("disconnect")
    async def _disconnect_query(self, request: str, name: str, budget):
        """호스트 연결 끊김의 시각·지속·재부팅 여부·직전 지표·앞뒤 알림을 한 번에."""
        import re
        import time as _time
        low = request.lower()
        listing = await self.invoke_api(
            "getResources", query={"resourceKind": "HostSystem"}, limit=500, budget=500000)
        hosts = [h for h in _as_records(listing.get("data"))
                 if (h.get("id") or h.get("identifier")) and h.get("name")]
        hid = {h["name"]: (h.get("id") or h.get("identifier")) for h in hosts}

        def short(n):
            return n.lower().split(".")[0]
        # 대상 호스트: name 인자 -> 문장 속 호스트 이름 -> "esx-03" 같은 낱말.
        # 이름을 댔는데 없는 호스트면 지어내지 않고 있는 호스트를 알려 준다.
        # 이름을 안 댔으면 모든 호스트에서 찾는다.
        wanted = (name or "").strip().lower()
        if wanted:
            picked = [h for h in hid if h.lower() == wanted or short(h) == short(wanted)]
        else:
            picked = [h for h in hid if short(h) in low]
            token = re.search(r"esx[\w\-]*\d", low)
            if not picked and token:
                wanted = token.group(0)
        if wanted and not picked:
            return {"error": "not_found",
                    "detail": f"'{name or wanted}' 호스트(host): Operations 0개(not found).",
                    "next_step": ("있는 호스트(" + ", ".join(sorted(hid)[:10])
                                  + ") 중에서 다시 물어봐 달라고 안내.")}
        targets = picked or sorted(hid)
        span = self._parse_time_range(request)
        if span is None:
            now = int(_time.time() * 1000)
            span = (now - self._DISCONNECT_DEFAULT_DAYS * 86400 * 1000, now)
            period = f"최근 {self._DISCONNECT_DEFAULT_DAYS}일"
        else:
            period = f"{self._kst(span[0])[:16]} ~ {self._kst(span[1])[:16]}"
        alert_op = self.index.get("post_suite_api_api_alerts_query")
        if alert_op is None:
            return {"error": "not_available_yet", "detail": "alerts query 오퍼레이션이 없습니다."}
        # 끊김 알림은 CRITICAL 이다. 심각도로 먼저 거른다 -- esx08 은 NTP 경고가
        # 거의 매시간 나서 30일이면 수백 건이고, 목록 상한에 오래된 끊김이 밀린다.
        out = await self.invoke_api(
            alert_op.op_id, query={"pageSize": 1000},
            body={"resourceId": [hid[h] for h in targets], "activeOnly": False,
                  "alertCriticality": ["CRITICAL", "IMMEDIATE"],
                  "startTimeRange": {"startTime": span[0], "endTime": span[1]}},
            budget=5_000_000)
        lost = sorted((a for a in _as_records(out.get("data"))
                       if any(w in (a.get("alert") or "").lower() for w in self._HOST_LOST_ALERTS)
                       and isinstance(a.get("startMs"), (int, float))),
                      key=lambda a: a["startMs"])
        who = targets[0] if len(targets) == 1 else f"호스트 {len(targets)}대"
        used = {"op_id": alert_op.op_id, "hosts": targets if len(targets) <= 4 else len(targets),
                "period": period}
        # 완성된 답(한국어 + 괄호 영어, 0 은 숫자로). "알림이 없습니다" 처럼 부정문으로
        # 나갔다(2026-10-12 캡처 8번) -- gemma 가 부정문을 뒤집을 수 있다.
        if not lost:
            # reply 만 -- data·note 의 "없음"/"없다" 를 gemma 가 뒤집을 수 있다(2026-10-12 정리).
            # 항목/값 표 없이 한 문장(2026-10-20 사용자 요청) -- 호스트·0건은 문장에 이미 있고, 기간과 확인할 곳만 붙인다.
            return {"status": "ok", "ok": True,
                    "reply": _md_safe(f"{who} vCenter disconnect 알람 0건입니다. 기간(Period) {period} · "
                                      "확인할 곳(Where to check) vCenter Events, ESXi logs (vpxa, hostd)"),
                    "used": used}
        ev = lost[-1]
        s, e = ev["startMs"], ev.get("cancelMs")
        rid = ev.get("resourceId") or hid[targets[0]]
        host = next((h for h, i in hid.items() if i == rid), who)

        def hm(ms):
            return self._kst(ms)[11:16]
        data = {"호스트": host,
                "연결 끊김": (f"{self._kst(s)[:16]} ~ " + (f"{hm(e)} ({round((e - s) / 60000)}분)"
                                                       if e else "아직 복구 안 됨"))}
        # 직전 1시간과 끊긴 동안의 지표. 끊기면 수집도 멈추므로 공백이 생기고,
        # 가동시간(uptime)이 처음부터 다시 시작하면 재부팅이다.
        stats_op = self.index.get("get_suite_api_api_resources_id_stats")
        series = {}
        if stats_op is not None:
            for key in (self._CPU_CAPACITY_USAGE, "mem|usage_average",
                        "net|usage_average", "sys|uptime_latest"):
                got = await self.invoke_api(
                    stats_op.op_id, path_params={"id": rid},
                    query={"statKey": [key], "begin": s - 3600_000,
                           "end": (e or s) + 600_000},
                    budget=500000)
                raw = got.get("data")
                for v in (raw.get("values") or []) if isinstance(raw, dict) else []:
                    for st in (v.get("stat-list", {}).get("stat") or []):
                        pts = [(t, x) for t, x in zip(st.get("timestamps") or [], st.get("data") or [])
                               if isinstance(t, (int, float)) and isinstance(x, (int, float))]
                        if pts:
                            series[key] = pts
        up = series.get("sys|uptime_latest", [])
        boot = next((t - x * 1000 for (t0, x0), (t, x) in zip(up, up[1:]) if x < x0), None)
        # 결론은 영어 낱말로. "있음 -- 13:31 경 부팅(가동시간이 처음부터 다시 셈)" 을 gemma 가
        # "없음 -- … (가장 최근이 채점자 다드시 선수)" 로 뒤집어 옮겼다(2026-10-12 캡처 8-1).
        data["재부팅"] = (f"YES (rebooted) {hm(boot)} 재부팅(boot, uptime reset)" if boot
                         else "NO (uptime kept rising)" if len(up) > 1 else "NO DATA (uptime metric)")
        stamps = [t for t, _ in series.get(self._CPU_CAPACITY_USAGE, [])]
        gap = max(zip(stamps, stamps[1:]), key=lambda p: p[1] - p[0], default=None)
        if gap and gap[1] - gap[0] > 10 * 60000:
            data["지표 공백"] = f"{hm(gap[0])} ~ {hm(gap[1])} (no data)"
        for key, label in ((self._CPU_CAPACITY_USAGE, "직전 1시간 CPU(%)"),
                           ("mem|usage_average", "직전 1시간 메모리(%)")):
            before = [x for t, x in series.get(key, []) if t < s]
            if before:
                data[label] = f"{before[0]:.1f} -> {before[-1]:.1f}"
        net = [(t, x) for t, x in series.get("net|usage_average", []) if t < s]
        if net:
            t_max, x_max = max(net, key=lambda p: p[1])
            data["직전 1시간 네트워크 최대"] = f"{x_max / 1024:.0f} MB/s ({hm(t_max)})"
        # 앞뒤 1시간의 다른 알림 -- 같은 호스트뿐 아니라 같은 이름의 다른 관점
        # (NSX Transport Node 등)과 부모(클러스터, vSAN Cluster)까지.
        related = {rid}
        same = await self.invoke_api("getResources", query={"name": [host]}, limit=50, budget=200000)
        related |= {r.get("id") or r.get("identifier") for r in _as_records(same.get("data"))}
        rel = await self.invoke_api(
            "getRelationship", path_params={"id": rid, "relationshipType": "parents"},
            budget=200000)
        related |= {r.get("id") or r.get("identifier") for r in _as_records(rel.get("data"))}
        near = await self.invoke_api(
            alert_op.op_id, query={"pageSize": 200},
            body={"resourceId": sorted(x for x in related if x), "activeOnly": False,
                  "startTimeRange": {"startTime": s - 3600_000, "endTime": s + 3600_000}},
            budget=500000)
        # 한 칸이 1,700자였다(159 11-04, #262): NSX 계정 잠김 메시지 600자가 시각만 달리 두 번. 알림 이름은 앞
        # 부분만, 같은 알림은 한 줄로 접고("(2건, 마지막 23:38)"), 칸 전체에도 상한을 둔다.
        folded: Dict[str, List[Any]] = {}
        for a in sorted(_as_records(near.get("data")), key=lambda a: a.get("startMs") or 0):
            if not a.get("startMs") or (a.get("startMs") == s and a.get("alert") == ev.get("alert")):
                continue
            name = self._near_alert_name(a.get("alert"))
            if name in folded:
                folded[name][1] += 1
                folded[name][2] = a["startMs"]
            else:
                folded[name] = [a["startMs"], 1, a["startMs"]]
        entries = [(f"{hm(first)} {name}" + (f" ({n}건, 마지막 {hm(last)})" if n > 1 else ""), n)
                   for name, (first, n, last) in folded.items()]
        around, hidden = [t for t, _ in entries], 0
        while len(", ".join(around + ([f"외 {hidden}건"] if hidden else []))) > self._NEAR_CELL_MAX and len(around) > 1:
            hidden += entries[len(around) - 1][1]
            around.pop()
        data["앞뒤 1시간 다른 알림"] = around + ([f"외 {hidden}건"] if hidden else [])
        if len(lost) > 1:
            data["같은 기간 다른 끊김"] = [self._kst(a["startMs"])[:16] for a in lost[:-1]][-5:]
        result = {"status": "ok", "ok": True, "data": data,
                  "note": (f"{period} 동안 {who} 연결 끊김 {len(lost)}회, 가장 최근 것을 정리했다. "
                           "원인(cause) 기록: Operations 0건 -- 위 항목은 정황(evidence). "
                           "확정하려면 vCenter 이벤트와 ESXi 로그(vpxa, hostd)를 봐야 한다."),
                  "used": used}
        labels = {"호스트": "호스트(Host)", "연결 끊김": "Disconnected",   # 연결 끊김 -> 뽑음·상실 (2026-10-13)
                  "재부팅": "재부팅(Reboot)", "지표 공백": "데이터 공백(Data gap)",
                  "직전 1시간 CPU(%)": "직전 1시간 CPU(%, 1h before)",
                  "직전 1시간 메모리(%)": "직전 1시간 메모리(%, 1h before)",
                  "직전 1시간 네트워크 최대": "직전 1시간 네트워크 최대(net max, 1h before)",
                  "앞뒤 1시간 다른 알림": "주변 1시간 다른 알람(other alerts ±1h)",
                  "같은 기간 다른 끊김": "같은 기간 다른 끊김(other disconnects)"}

        def render():
            d = data
            rows = [{"항목(Item)": labels.get(k, k),
                     "값(Value)": ", ".join(v) if isinstance(v, list) else v} for k, v in d.items()]
            rows.append({"항목(Item)": "확인할 곳(Where to check)",
                         "값(Value)": "vCenter Events, ESXi logs (vpxa, hostd)"})
            # 기간·원인 안내는 표 행으로 -- 첫 줄에 두었더니 gemma 가 "원인은 기록되어 있지 않습니다" 로
            # 바꿔 쓰거나 뺐다(2026-10-13 자동 대조 8-1번).
            rows[1:1] = [{"항목(Item)": "기간(Period)", "값(Value)": period},
                         {"항목(Item)": "원인(Cause)", "값(Value)": "Operations 기록 0건 (evidence below)"}]
            result["reply"] = self._reply_with_table(f"{host} vCenter disconnect {len(lost)}회입니다.", rows)
        render()
        cap = budget or self.config.max_response_chars
        if wire_len(result) > cap:
            # reply 가 답이다. 같은 내용의 재료(data·note)는 상한을 넘으면 뺀다.
            result.pop("data", None)
            result.pop("note", None)
        # 그래도 길면 알림 목록을 뒤에서부터 덜어낸다(행 구조는 유지).
        while wire_len(result) > cap and around:
            hidden += entries[len(around) - 1][1]
            around.pop()
            data["앞뒤 1시간 다른 알림"] = around + [f"외 {hidden}건"]
            render()
        return result

    # 끊김 분석 표의 "주변 1시간 다른 알람" 칸: 알림 이름 하나는 이만큼, 칸 전체는 이만큼까지.
    _NEAR_NAME_MAX = 72
    _NEAR_CELL_MAX = 420

    @classmethod
    def _near_alert_name(cls, alert: Any) -> str:
        """알림 이름 앞부분. NSX 알림은 이름이 "종류: 긴 설명 …" 꼴이라 콜론 앞이 이름이고, 그래도 길면 낱말에서 자른다."""
        name = " ".join(str(alert or "").split())
        head, colon, _ = name.partition(": ")
        if colon and len(head) >= 20:
            name = head
        if len(name) <= cls._NEAR_NAME_MAX:
            return name
        cut = name[:cls._NEAR_NAME_MAX]
        space = cut.rfind(" ")
        return (cut[:space] if space > cls._NEAR_NAME_MAX // 2 else cut).rstrip(" ,.-") + "…"

    # 답 첫 줄에 쓸 종류 이름.
    _KIND_LABEL = {"VirtualMachine": "VM", "HostSystem": "ESXi 호스트",
                   "Datastore": "데이터스토어", "ClusterComputeResource": "클러스터"}

    # 항목/값 표에서 첫 줄로 옮겨 남기는 것 -- 빼면 답의 숫자를 잘못 읽게 되는 것만. 나머지(지표 키,
    # 비교 대상 수, 기준·출처 문구, 본 표와 겹치는 상태 수 …)는 답에 싣지 않는다.
    _INFO_KEEP = ("데이터(", "하루(", "표시(", "알람 종류 표시(", "'-' 표시", "후보(", "표 내역(",
                  "기간(", "구분(", "회수 합계(", "증설 합계(", "회수 가능 총량(", "합계(Total)",
                  "알림(Alert)", "KB 번호(", "조건(Filter)", "값 없음(", "요청한 클러스터(",
                  "계산(", "기간 추세(",
                  # Dropped by #16 and needed to read the numbers right (admin QA, 2026-10-20, 259 questions
                  # before/after): the denominator ("80% 초과 0개" of how many), the threshold, what an
                  # estimate is based on, how a ranking was ordered, where the SDDC Manager backup goes.
                  # Not the total account count: gemma copied "VCF 비밀번호 계정 27개" as "만료 임박 27개"
                  # (2026-10-12); "표 내역(Table)" already says how many were read.
                  "대상(Objects)", "조건(Condition)", "기준(Basis)", "서버 규칙(", "ACTIVE CRITICAL",
                  "만료일 미설정(", "출처(Source)", "VCF external SFTP backup",
                  # #362 F13: a host list read that stopped early -- without it "N개 중" reads as the whole fleet.
                  "일부만 읽음(")

    def _reply_with_info(self, head: str, info, rows: List[Dict[str, Any]]) -> str:
        """첫 줄 + 본 표. 항목/값 표는 두지 않는다.

        2026-10-13 에는 긴 첫 줄을 gemma 가 줄여 써서 세부를 항목/값 표로 옮겼다. 2026-10-20 사용자:
        받는 사람에게 그 표는 필요 없다, "아예 다 안 나오게" -- 오류를 줄이는 것은 서버가 할 일이다.
        그래서 빼면 숫자를 잘못 읽게 되는 것(실제 데이터 일수, 잘림, 하루 경계, 합계, 물은 대상과 다른
        대상 …, _INFO_KEEP)만 첫 줄 끝에 " · " 로 붙이고, 첫 줄에 이미 있는 값은 다시 쓰지 않는다.
        괄호로 감싸지 않는다 -- 값에 괄호가 있어 겹 괄호가 되면 evalq 가 떨어뜨린다.
        """
        extra = []
        for k, v in info or []:
            v = str(v).strip()
            keep = k.startswith(self._INFO_KEEP)
            # "대상(Objects) VM 66개 (…)" 의 괄호 영어가 뒤 괄호와 겹쳐 읽기 어려웠다(2026-10-21) -- "대상:" 으로.
            shown = "대상:" if k.startswith("대상(Objects)") else k
            if keep and k.startswith("대상(Objects)"):
                # "30개 중 16개 표시 — 대상(Objects) VM 30개" says the count twice. Only "N개 중": "상위 4개입니다" with
                # "VM 4개 (있는 6개 중 …)" is a different count that happens to match (2026-10-21).
                n = re.search(r"\d[\d,]*개", v)
                # 빠진 것을 적은 줄("없어진 객체 1개는 세지 않음", "있는 5개 중 … 제외")은 같은 수가 첫 줄에 있어도
                # 남긴다 -- 범위만 준 질문에서 없어진 객체 안내가 사라졌다(A 리뷰 #41).
                keep = not (n and f"{n.group(0)} 중" in head and not re.search(r"제외|세지|읽음|실패", v))
            # Said already, apart from the English glosses: "조건(Condition) … 80.0% 초과(over)" repeated the head.
            # Not the objects line: its parentheses are the excluded counts, not glosses.
            core = re.sub(r"\([^)]*\)", " ", v).split()
            if keep and core and all(w in head for w in core) and not k.startswith("대상(Objects)"):
                keep = False
            if keep and v and v not in head:
                extra.append(f"{shown} {v}")
        line = head.rstrip()
        if extra:
            # " — " between the sentence and the notes: "…입니다. 표 내역(Table) …" read as one sentence.
            line = f"{line} — {' · '.join(extra)}"
        parts = [_md_safe(line)]
        if rows:
            parts.append(self._reply_with_table("", rows).strip())
        return "\n\n".join(parts)

    @staticmethod
    def _reply_with_table(head: str, rows: List[Dict[str, Any]]) -> str:
        """첫 줄 + markdown 표. 모델이 그대로 옮길 완성된 답."""
        if not rows:
            return _md_safe(head)
        cols = []
        for r in rows:
            cols += [k for k in r if k not in cols]
        # 한국어만인 열 이름은 표에 낼 때 괄호 영어를 붙인다(내부 키는 그대로 -- 테스트·data
        # 가 쓴다). gemma 가 "권장" 을 "회수" 로 옮겨 숫자 뜻이 바뀐 일이 있었다(2026-10-12).
        # 첫 줄의 statKey "cpu|readyPct" 를 gemma 가 "cpu|readyPct 지점" 처럼 옮겼다(2026-10-13 자동 대조
        # 1·4번) -- 첫 줄에도 "|" 를 두지 않는다.
        head = re.sub(r"(?<=\w)\|(?=\w)", "/", head)
        lines = ["| " + " | ".join(_md_safe(_COL_EN.get(str(c), str(c))) for c in cols) + " |",
                 "|" + "---|" * len(cols)]
        # 칸 안의 "|" 는 표 구분 기호와 겹쳐 칸이 밀린다("vsan|performance|total_latency",
        # 2026-10-12) -- " / " 로 바꾼다.
        def cell(v):
            return "-" if v is None else _md_safe(str(v).replace("|", " / "))
        lines += ["| " + " | ".join(cell(r.get(c)) for c in cols) + " |" for r in rows]
        return _md_safe(head) + "\n\n" + "\n".join(lines)

    # "사용률" 은 퍼센트를 묻는다 -- 카탈로그는 같은 낱말을 `Utilization`(KB)·`Usage`(MHz) 열에 맞췄다(#347).
    # "사용률" asks for a percentage; the catalog matched the word to KB/MHz columns (#347).
    _USAGE_PCT_KINDS = ("ClusterComputeResource", "HostSystem")
    _USAGE_PCT_WORDS = re.compile(r"사용률|이용률|usage\s*rate|utili[sz]ation\s*%|usage\s*%")
    _PCT_CPU = re.compile(r"cpu|씨피유|프로세서", re.I)
    _PCT_MEM = re.compile(r"메모리|memory|(?<![a-z])mem(?![a-z])|(?<![a-z])ram(?![a-z])|램", re.I)

    def _asks_usage_pct(self, request: str) -> bool:
        """클러스터·호스트의 "사용률" 현재값을 묻는 문장인가(#347). GPU·네트워크·디스크처럼 다른 지표를 말하면 아니다.
        Whether the sentence asks a cluster's or host's current CPU/memory usage % (#347); other metrics are not."""
        low = request.lower()
        return bool(self._USAGE_PCT_WORDS.search(low)
                    and (self._PCT_CPU.search(low) or self._PCT_MEM.search(low))
                    and not re.search(r"gpu|네트워크|network|디스크|disk|스토리지|storage|데이터스토어|datastore", low))

    async def _usage_pct_query(self, request: str, kind: str, budget):
        """CPU·메모리 중 말한 것마다 현재 사용률(%) 표를 한 답으로(#347). 둘 다 말했으면 두 표를 잇는다.
        One % table per metric named (CPU and/or memory), joined in one answer (#347)."""
        low = request.lower()
        metrics = []
        if self._PCT_CPU.search(low):
            metrics.append(self._detect_stat_key("cpu 사용률"))
        if self._PCT_MEM.search(low):
            metrics.append(self._detect_stat_key("메모리 사용률"))
        metrics = [m for m in metrics if m]
        if not metrics:
            return None
        cap = budget or self.config.max_response_chars
        names = {"cpu": "CPU", "mem": "메모리(Memory)"}
        # 대상이 10개를 넘고 문장이 그중 몇을 지목했으면 지목한 것만 -- 상위 10 은 지목한 클러스터·호스트를 밖으로 밀어냈다
        # (#362 F5: 클러스터 12개에서 `ks-wld-cl12 클러스터 CPU 사용률` 의 표에 ks-wld-cl12 가 없었다). 10개 이하이면 전과
        # 같은 순위 표(159 에서 잰 답과 글자까지 같다).
        # With more than 10 targets and some named in the sentence, answer those (#362 F5: the top 10 pushed the named
        # cluster out). Up to 10 targets keep the ranked table exactly as measured on 159.
        # "X 제외하고" 의 X 는 지목이 아니다 -- 지목 경로가 뺀 클러스터의 값만 냈다(#364 QA F-1). 제외 문장은 전처럼 순위
        # 경로로 가서 "뺀 순위는 계산하지 못한다" 는 정직한 거절을 받는다.
        # The X of "X 제외하고" is not a pick (#364 QA F-1): the sentence keeps the ranked path and its honest refusal.
        tokens = [] if scope.excluded(request) else sum(scope.candidates(request), [])
        if tokens:                       # 이름처럼 생긴 낱말이 없으면 목록을 더 읽지 않는다 / no name-like token: no second read
            objs, _why = await scope._existing(self, kind)
            picked: Dict[str, str] = {}
            for tok in tokens:
                picked.update(scope._match(objs, tok))
            if picked and len(objs) > 10:
                return await self._usage_pct_named(request, kind, metrics, picked, cap)
        for n in (10, 5, 3):
            replies, used, missed, failed = [], {}, [], None
            for key in metrics:
                got = await self._topn_query(request, key, kind, n, True, budget, as_reply=True)
                if not (isinstance(got, dict) and got.get("ok") and isinstance(got.get("reply"), str)):
                    # 한 지표가 실패했다고 카탈로그(KB·MHz 원값)로 떨어지면 이 경로가 막으려던 답이 다시 나간다 --
                    # 오타 클러스터에 다른 클러스터의 원값이 나갔다(#359 QA F4). 읽힌 지표는 표로, 못 읽은 지표는
                    # 그렇다고 적고, 하나도 못 읽었으면 그 실패(0 match 등)를 그대로 낸다.
                    # One failed metric must not drop to the catalog's KB/MHz columns (#359 QA F4): keep what was
                    # read, say what was not, and with nothing read return the failure itself (0 match ...).
                    failed = failed or got
                    missed.append(names.get(key.split("|", 1)[0], key))
                    continue
                replies.append(got["reply"])
                used = got.get("used") or used
            if not replies:
                if isinstance(failed, dict):
                    return failed
                return {"error": "not_read",
                        "detail": f"{'·'.join(missed)} 사용률(%) 값을 읽지 못했습니다(not read)."}
            if missed:
                replies.append(f"{'·'.join(missed)} 사용률(%)은 읽지 못했습니다(not read).")
            out = {"status": "ok", "ok": True, "reply": "\n\n".join(replies), "used": dict(used)}
            out["used"]["usage_pct"] = ", ".join(metrics)
            if wire_len(out) <= cap:
                return out
        # 셋째 단에서도 상한을 넘으면 넘는 답을 내지 않는다(#362) -- 지목해서 묻는 길을 알려 준다.
        # Still over the cap at the last rung: no over-cap answer (#362); say how to ask for one.
        label = self._KIND_LABEL.get(kind, kind)
        # 예시 이름은 이 환경의 것으로 -- 랩 이름을 고정해 두면 다른 환경에서 없는 이름을 권한다(#364 QA F-5).
        # The example name is one of this site's, not the lab's (#364 QA F-5).
        objs, _why = await scope._existing(self, kind)
        example = sorted(objs.values())[0].split(".")[0] if objs else ("esx01" if kind == "HostSystem" else "cluster-01")
        word = "호스트" if kind == "HostSystem" else "클러스터"
        return {"status": "ok", "ok": True,
                "reply": (f"{label} 사용률(%) 표가 응답 상한({cap}자)에 들어가지 않았습니다 -- 이름을 넣어 물어봐 주세요"
                          f"(예: '{example} {word} CPU 사용률')."),
                "used": {"usage_pct": ", ".join(metrics), "over_cap": True}}

    async def _usage_pct_named(self, request: str, kind: str, metrics, picked: Dict[str, str], cap: int):
        """지목한 클러스터·호스트의 현재 사용률(%) 표, 지표마다 하나(#362 F5). 값은 순위 표와 같은 키로 읽는다.
        The named clusters'/hosts' current usage % -- one table per metric, read with the same keys the ranked table uses."""
        label = self._KIND_LABEL.get(kind, kind)
        names = {"cpu": "CPU", "mem": "메모리(Memory)"}
        blocks, missed = [], []
        for key in metrics:
            real = self._ds_pct_key(self._latency_key_for_kind(key, kind), kind, request)
            got = await self._latest_values(picked, real, current=True)
            metric = names.get(key.split("|", 1)[0], key)
            if not got:
                missed.append(metric)
                continue
            rows = sorted(((got[rid], picked[rid]) for rid in got), key=lambda r: -r[0])
            lines = [f"| {nm} | {round(v, 2)} | % |" for v, nm in rows]      # 순위 표와 같은 자리수 / as the ranked table
            absent = [picked[rid] for rid in picked if rid not in got]
            blocks.append(f"{label} {metric} 사용률 현재(current) -- 지목한 {len(picked)}개입니다."
                          + (f" 값 없음(no value): {', '.join(sorted(absent))}." if absent else "")
                          + "\n\n| 이름(Name) | 현재(current) | 단위(unit) |\n|---|---|---|\n" + "\n".join(lines))
        if not blocks:
            return {"error": "not_read",
                    "detail": f"{'·'.join(missed)} 사용률(%) 값을 읽지 못했습니다(not read)."}
        if missed:
            blocks.append(f"{'·'.join(missed)} 사용률(%)은 읽지 못했습니다(not read).")
        out = {"status": "ok", "ok": True, "reply": "\n\n".join(blocks),
               "used": {"usage_pct": ", ".join(metrics), "named": ", ".join(sorted(picked.values()))}}
        if wire_len(out) > cap:
            return {"status": "ok", "ok": True,
                    "reply": f"지목한 {label} {len(picked)}개의 사용률(%) 표가 응답 상한({cap}자)에 들어가지 않았습니다 -- 하나씩 물어봐 주세요.",
                    "used": out["used"]}
        return out

    async def _topn_query(self, request: str, stat_key: str, kind: str,
                          n: int, descending: bool, budget, as_reply: bool = False, own_series: bool = False):
        """여러 리소스의 지표를 한 번에 가져와 정렬해 상위 N 개를 돌려준다.

        Operations 의 topn endpoint 는 이 환경에서 빈 결과라 쓸 수 없다. 대신
        POST /api/resources/stats/latest/query 가 여러 resourceId 의 최신값을
        한 번에 주므로, 그것으로 값을 모아 서버가 정렬한다(모델에게 수십 개
        값을 넘기지 않기 위해 정렬·절단은 서버 몫이다).

        흐름: 종류로 리소스 목록 -> id 수집 -> POST 로 값 일괄 조회 ->
              정렬 -> 상위 N -> id 를 이름으로 되돌려 표시.

        as_reply: 실제 tool 호출(ops_query·ops_top_n)은 True -- data·note 대신
        note 를 첫 줄로 한 완성된 답(reply)을 준다. gemma 가 표만 옮기고 note 의
        기간·"20일치로 계산함" 을 버려, "3개월 이상 유휴 VM" 이 확인된 것처럼
        읽혔다(2026-10-08 Playground). 단위 테스트는 False 로 행을 직접 본다.
        """
        # 0) Operations 의 Reclaim/Rightsizing 판정을 묻는 질문이면 그 API 로.
        opt = self._detect_optimization(request)
        if opt is not None:
            return await self._optimization_query(request, *opt)
        unread = self._unread_time(request)     # ops_top_n 으로 바로 온 질문
        if unread is not None:
            return unread
        # 종류가 정해져 있으니 키를 그 종류에 맞춘다(VM 에는 Capacity Usage 가
        # 없고, 클러스터에는 (DEP) Usage 가 없다).
        kind = scope.ranked_kind(self, request, kind)
        raw_key = stat_key
        stat_key = self._ds_pct_key(self._latency_key_for_kind(stat_key, kind), kind, request)
        # 0-범위) "ks-mgmt-cl01 에서 작동중인 VM 중 … top 5" 가 클러스터와 "작동중인" 을 버리고 Operations 의 VM
        #   전부로 순위를 매겼다(2026-10-21 159). 말한 클러스터·호스트 안의 객체만, 못 찾으면 그렇다고(scope.py).
        lists: Dict[str, Any] = {}          # 이 질문에서 읽은 종류 목록(범위 확인과 순위가 같이 쓴다)
        # 이름 조건의 낱말("ks-o 로 시작하는")은 범위가 아니다 -- 이름처럼 생겨 "범위를 찾지 못해 전체" 가 되었다(#390 후속).
        # The word of a name condition is no scope: it looked like a name and gave "scope not found, whole fleet".
        name_cond = scope.name_filter(request)
        scope_req = re.sub(re.escape(name_cond[1]), " ", request, flags=re.I) if name_cond else request
        where = await scope.resolve(self, scope_req, kind, lists)
        if where is not None and "error" in where:
            return where["error"]
        if where is not None and "itself" in where:
            # 문장의 이름이 범위가 아니라 물은 종류의 객체 자신이다("호스트 esx08 CPU 추이" 의 esx08 은 호스트다). 한 대상의
            # 시계열을 물은 문장이면 그 객체의 추이로 답한다 -- 종류 전체로 가서 "HostSystem 에서 … 값을 가진 리소스를 찾지
            # 못했습니다" 였고 esx08 은 답에 없었다(#372 5, #658 O-03). 순위·목록 문장은 전처럼 종류 전체다.
            # "esx08 호스트 …" 는 이미 그 객체로 갔다(_sentence_object); 이름 앞의 종류 낱말은 범위일 수 있어
            # ("호스트 ks-mgmt-cl01 CPU 추이" = 그 클러스터의 호스트들) 조회로 확인한 여기서 가른다.
            # The sentence's name is no scope but an object of the asked kind itself. A one-object series question is
            # answered with that object's series: it went to the whole kind and the name was not in the answer. A
            # ranking or a list keeps the whole kind. A kind word before a name may also be a scope ("호스트
            # ks-mgmt-cl01 …" = that cluster's hosts), so it is told apart here, after the lookup.
            # own_series: 종류 질문의 일반 길(query 의 순위 길, ops_top_n)에서만. #347 의 % 표(_usage_pct_query)·GPU·스냅샷은
            # 지표마다 이 함수를 불러 표를 잇는다 -- 거기서 한 객체의 긴 시계열을 돌려주면 표가 상한을 넘어 "들어가지
            # 않았습니다" 가 되고 호출이 5회에서 26회로 늘었다(QA F1).
            # own_series: only from the general kind route (the ranking branch of query, ops_top_n). The #347 % tables,
            # GPU and snapshot callers join one table per metric from this function; a long one-object series there
            # took the answer over the cap and the calls from 5 to 26.
            own, where = where["itself"], None
            if (own_series and own and self._SERIES_ASK.search(request) and not self._NOT_ONE_SERIES.search(request)
                    and len(set(sum(scope.candidates(request), []))) == 1):
                out = await self._metric_query(request, own, raw_key, budget)
                if isinstance(out, dict) and out.get("ok") and out.get("error") not in namepick.ASK_CODES:
                    suggest.offer(out, suggest.for_metric(
                        stat_key=raw_key, name=((out.get("used") or {}).get("resolved_name") or own), spanned=True,
                        korean=suggest.wants_korean(request)), budget or self.config.max_response_chars, wire_len, asked=request)
                return out
        if where is not None and where.get("kind") and where["kind"] != kind:
            # "<데이터스토어> 에서 … 개체" 를 kind=Datastore 로 받은 것: 그 안의 VM 순위로(scope.resolve 주석). 키도
            # VM 것으로 -- 데이터스토어용 capacity|used_space 로 두면 VM 에 값이 없다.
            # kind=Datastore for "object inside <datastore>": rank its VMs, with the VM key (scope.resolve).
            kind = where["kind"]
            stat_key = self._ds_pct_key(self._latency_key_for_kind(raw_key, kind), kind, request)
        if (where is not None and where.get("datastore") and kind == "VirtualMachine"
                and stat_key.startswith("cpu|") and not re.search(r"cpu|프로세서|processor", request, re.I)
                and re.search(r"공간|디스크|용량|space|disk|storage", request, re.I)):
            # 데이터스토어 범위의 공간 질문이 CPU 키로 간 것: 데이터스토어 이름에 호스트 이름이 들어("esx08-local 에서
            # 가장 많은 공간을 차지하는 개체/VM") _detect_stat_key 가 이름에 끌렸다(3·4차 QA 10-29). CPU 를 말하지
            # 않았으면 디스크 사용량으로. 메모리·지연 키는 건드리지 않는다("메모리 용량이 가장 큰 개체").
            # A space question in a datastore scope that landed on a CPU key (host-like datastore name): disk usage.
            stat_key = self._DS_DISK_USED
        if (where is not None and where.get("compute") and kind == "VirtualMachine" and stat_key == self._MEM_USAGE
                and (not self._ASKS_PCT.search(request)
                     or (self._ASKS_HOST_SHARE.search(request) and not self._ASKS_RATE.search(request)))
                and self._detect_threshold(request) is None):
            # 호스트 안에서 "메모리를 가장 많이 점유하는 VM" 은 그 호스트의 메모리를 얼마나 차지하느냐(GB)다.
            # mem|usage_average 는 VM 자기 설정 메모리 대비 % 라, 2 GB 쓰는 작은 VM 의 77% 가 31 GB 쓰는 VM 의 73%
            # 위에 섰다(159 11-04 00:59, esx10 "메모리를 가장 많이 점유하고 있는 vm top3"). "사용률" 을 말했으면 % 그대로,
            # "호스트 전체 메모리 용량 중 점유율" 은 호스트 기준이니 GB. 범위 없는 전체 VM 순위는 전과 같이 %.
            # 임계값 질문("호스트 메모리를 90% 이상 쓰는 VM")은 % 그대로 -- GB 로 바꾸면 90 을 90 GB 와 견줘
            # "0개" 가 됐다(QA 11-04, 10-25 의 "80% 를 80 GB 와 비교" 와 같은 부류).
            # Inside a host, "the VM taking the most memory" is host memory consumed (GB), not the VM's own usage %.
            stat_key = self._MEM_CONSUMED
        unmatched = ""
        if where is not None and "unmatched" in where:
            unmatched = where["unmatched"]
            where = None
        kind_label = self._KIND_LABEL.get(kind, kind)
        prefix = f"{where['label']} 의 " if where else ""
        # 1) 그 종류의 리소스 목록(이름과 id). 큰 budget 으로 잘리지 않게. 범위가 있으면 관계에서 읽은 그 안의 객체.
        if where is not None:
            records = [{"id": rid, "name": nm} for rid, nm in where["members"].items()]
            if not records:
                return {"status": "ok", "ok": True, "used": {"resourceKind": kind, "scope": where["label"]},
                        "reply": f"{prefix}{kind_label} 0개입니다(관계 조회 기준"
                                 + (f", 없어진 객체 {where['gone']}개는 세지 않음" if where["gone"] else "")
                                 + ") -- 순위를 매길 대상이 없습니다."}
        else:
            # 쪽을 넘겨 다 읽는다. limit=200 한 번이면 VM 606개 랩에서 "있는 199개" 를 전체처럼 적었다(QA #41).
            records, why, partial = await scope.list_kind(self, kind, lists)
            if why and not records:
                return {"error": "request_failed", "detail": f"{kind} 목록을 읽지 못했습니다({why}).",
                        "next_step": "잠시 뒤 다시 물어봐 주세요."}
            # (읽은 수, 실패 이유) -- 상한에 닿은 것과 중간 쪽 실패를 다르게 적는다(QA2 #41).
            list_partial = (len(records), why) if (partial or why) else 0
        if not records:
            return {"error": "not_found",
                    "detail": f"{kind} 리소스를 찾지 못했습니다.",
                    "next_step": "종류 이름을 확인해 주세요."}
        id_to_name = {}
        gone = where["gone"] if where else 0
        if where is not None:
            list_partial = 0
        for r in records:
            rid = r.get("id") or r.get("identifier")
            # 없어진 객체(NOT_EXISTING)는 순위에 넣지 않는다: 지운 VM brcm-mcp-photon5-build 가 "지난 30일 가장
            # 많이 오른 VM" 1위로 나갔다(2026-10-19 159, ops-probe 에서 state=NOT_EXISTING).
            if str(r.get("state") or "").upper() == "NOT_EXISTING":
                gone += 1
                continue
            if rid:
                id_to_name[rid] = r.get("name") or rid
        if not id_to_name:
            return {"error": "not_found",
                    "detail": "리소스 식별자를 읽지 못했습니다.",
                    "next_step": "다시 시도해 주세요."}
        # 0-켜진 VM) "작동중인/켜진/running VM" 은 전원 상태가 Powered On 인 VM 만. 읽지 못하면 적용하지 못했다고 적는다.
        existing = len(id_to_name)
        off = unknown = 0
        on_word, power_note = "", ""
        if kind == "VirtualMachine" and scope.asks_powered_on(request):
            on, off, unknown = await scope.powered_on(self, list(id_to_name))
            if on is None:
                power_note = "켜짐(powered on) 미적용: 전원 상태 값 0개"
            else:
                id_to_name = {rid: nm for rid, nm in id_to_name.items() if rid in on}
                on_word = "켜진 "
                if not id_to_name:
                    return {"status": "ok", "ok": True,
                            "used": {"resourceKind": kind, "property": "summary|runtime|powerState"},
                            "reply": f"{prefix}켜진 {kind_label} 0개입니다(있는 {existing}개 중 꺼진 {off}개"
                                     + (f"·전원 상태 모름 {unknown}개" if unknown else "") + ")."}
        # 0-이름 조건) "이름에 db 가 들어가는 VM CPU 상위 5개" 의 조건이 조용히 사라져 전체 순위가 나갔다(#390). 이름으로
        #   거르고 첫 줄에 조건을 적는다; 맞는 이름이 없으면 전체로 넓히지 않고 0 match 다(규칙 1).
        # A name condition silently dropped gave the whole ranking (#390): filter by name, say so on the head line,
        #   and answer 0 match rather than widening when nothing fits.
        name_dropped = 0
        if name_cond:
            kept = scope.filter_names(id_to_name, name_cond)
            name_dropped = len(id_to_name) - len(kept)
            if not kept:
                return {"status": "ok", "ok": True, "used": {"resourceKind": kind, "name_filter": list(name_cond)},
                        "reply": f"{prefix}{on_word}{kind_label} 중 {scope.filter_label(name_cond)} 0개입니다"
                                 f"(0 match, 있는 {len(id_to_name)}개 중). 이름을 확인해 주세요."}
            id_to_name = kept
            on_word = f"{on_word}{scope.filter_label(name_cond)} "

        # 2) 값 일괄 조회. 한 번에 너무 많으면 나눠 보낸다(요청 크기 보호).
        #    질문에 기간이 있으면(예: "지난 3시간") 그 기간의 평균으로 순위를
        #    매겨야 한다. latest 는 "지금 이 순간" 값이라 기간을 물었는데
        #    latest 로 답하면 조용히 틀린 답이 된다. 그래서 기간이 잡히면
        #    stats/query(begin/end/rollUpType=AVG)를, 없으면 latest 를 쓴다.
        span = self._parse_time_range(request)
        # "지난주 대비 이번 주 가장 바빠진 호스트" 는 두 기간의 평균 차이로 줄을 세워야 한다. 한 기간(이번 주)
        # 평균 순위로 답했다 -- 늘 높은 호스트가 "가장 바빠진" 으로 나갔다(2026-10-20). 기준값 질문은 제외.
        pair = (None if self._detect_threshold(request) is not None
                else _split_periods(request, self._parse_time_range))
        if pair is not None:
            return await self._topn_compare(request, stat_key, kind, n, descending, budget,
                                            as_reply, id_to_name, pair, label_prefix=prefix + on_word)
        # 기간을 안 적었지만 "추이/늘어난" 처럼 기간을 뜻하는 말을 썼으면 기본
        # 구간을 쓴다. 되묻지 않고, 어느 구간을 썼는지는 note 에 적는다.
        assumed_span = False
        if span is None and self._asks_for_a_trend(request):
            import time as _time
            _end = int(_time.time() * 1000)
            span = (_end - self.TREND_DEFAULT_DAYS * 24 * 3600 * 1000, _end)
            assumed_span = True
        growth = self._detect_growth_mode(request) and span is not None
        # "가장 많이 줄어든" 은 _detect_top_n 이 "가장 많" 을 보고 내림차순을
        # 넘긴다. 변화량(끝-시작)은 줄어든 것이 음수라, 그대로 두면 가장 많이
        # 늘어난 것이 맨 위에 나왔다(2026-10-06 코드 검토에서 발견). 감소를
        # 물었으면 작은 값부터 세운다.
        shrinking = growth and any(
            w in request.lower() for w in ("줄어든", "감소", "떨어진", "decrease"))
        if shrinking:
            descending = False
        # 임계값 질문("5% 미만 전부", "90% 이상인 VM")은 상위 N 이 아니라 조건
        # 필터다. 값을 모은 뒤 조건에 맞는 것만 남기고, 개수를 명시하지 않았으면
        # 다 돌려준다(상한은 _fit 이 맞춘다).
        threshold = self._detect_threshold(request)
        rollup = self._rollup_for(request, threshold)
        # 임계값·피크 질문에 기간이 없으면 기본 구간을 쓴다 -- "90% 넘은 적"
        # 은 현재값 한 점으로 답할 수 없다.
        if (span is None and (threshold is not None or rollup == "MAX")
                and not (threshold is not None and self._asks_now(request))):
            import time as _time
            _end = int(_time.time() * 1000)
            span = (_end - self.TREND_DEFAULT_DAYS * 24 * 3600 * 1000, _end)
            assumed_span = True
        # "추이/흐름" 은 순위 숫자 하나가 아니라 대상마다 어떻게 움직였는지를
        # 묻는다. 평균·최대·최근값을 행에 붙여 Operations 차트에서
        # 보는 것과 같은 숫자로 답한다(2026-10-07).
        trend = (span is not None and not growth and threshold is None
                 and self._asks_for_a_trend(request))
        detail = {}   # rid -> 추이 행에 붙일 값
        ids = list(id_to_name)
        CHUNK = 100
        _it, _step = None, 0
        if span is not None:
            # 한 번에 받는 포인트 수를 묶음 크기로 제한한다(대상 수 x 포인트 수).
            # 90일 x 1일 x 100대면 응답이 내부 상한(500,000자)에 걸려 잘릴 수 있다.
            _it, _iq = self._pick_interval(span)
            _step = {"HOURS": 3_600_000, "DAYS": 86_400_000,
                     "WEEKS": 7 * 86_400_000}.get(_it, 300_000) * (_iq or 1)
            CHUNK = max(10, min(100, 10000 // max(1, (span[1] - span[0]) // _step)))
        pairs = []  # (값, 이름)
        first_seen = {}  # rid -> 가장 이른 데이터 시각(요청 기간을 채웠는지 보려고)
        if span is not None:
            query_op = self.index.get("post_suite_api_api_resources_stats_query")
            # 영어를 함께 적는다 -- "지난 7일 최대값 기준" 을 gemma 가 "지점" 으로 옮겼다
            # (2026-10-12). gemma 는 영어는 정확히 옮겨 기준점이 된다.
            agg = {"AVG": "평균(avg)", "MAX": "최대값(max)"}[rollup]
            basis = "기간(period) 변화량(end - start)" if growth else f"기간(period) {agg}"
            if assumed_span:
                basis = (f"최근 {self.TREND_DEFAULT_DAYS}일(last {self.TREND_DEFAULT_DAYS} days) "
                         + ("변화량(end - start)" if growth else agg))
            # 모델이 표를 "지금 가장 높은 것" 으로 읽지 않도록 어느 기간으로
            # 셌는지를 note 에 그대로 적는다(변화량·추이 둘 다).
            hours = round((span[1] - span[0]) / 3_600_000)
            import time as _time
            if assumed_span:
                period = f"기본 {self.TREND_DEFAULT_DAYS}일(default {self.TREND_DEFAULT_DAYS} days)"
            elif (_time.time() * 1000 - span[1] > 3_600_000
                  or re.search(r"이번\s*(주|달)|금주|금월|올해|금년|this (week|month|year)",
                               request.lower())):
                # 지금에서 끝나지 않는 기간(지난주·지난달·9월 21일)이나 달력 기간은
                # "지난 N일" 로 적으면 틀린다 -- 실제 시작·끝 시각을 적는다.
                a, b = self._kst(span[0])[:16], self._kst(span[1])[:16]
                if a.endswith("00:00") and b.endswith("00:00"):
                    # 자정~자정이면 날짜만, 끝은 마지막 날로(지난달 -> 09-01~09-30).
                    # 시각까지 적으니 note·basis 가 길어져 5개 중 4개만 들어갔다.
                    period = f"{a[:10]}~{self._kst(span[1] - 1)[:10]}"
                else:
                    period = f"{a}~{b}"
            elif hours < 1:
                period = f"지난 {round((span[1] - span[0]) / 60_000)}분(last {round((span[1] - span[0]) / 60_000)} min)"
            elif hours <= 48:
                period = f"지난 {hours}시간(last {hours} hours)"
            else:
                period = f"지난 {round(hours / 24)}일(last {round(hours / 24)} days)"
            if growth:
                # "현재값 순위가 아니라 … (끝-시작)" 을 gemma 가 "회차당 순위가 아닐라 …
                # (밑-시작)" 으로 옮겼다(2026-10-08). 부정 표현과 짧은 한국어 낱말을 빼고
                # 계산식은 영어로 -- gemma 는 영어·숫자는 정확히 옮긴다.
                basis = f"{period} 변화량(end - start)"
            elif not assumed_span:
                # "기간 평균" 만 적었더니 몇 개월인지 답에 안 드러났다(3개월 유휴 VM).
                basis = f"{period} {agg}"
        else:
            query_op = self.index.get(
                "post_suite_api_api_resources_stats_latest_query")
            basis = "현재(current)"
        if query_op is None:
            return {"error": "not_available_yet",
                    "detail": "stats query 오퍼레이션을 찾지 못했습니다."}
        for i in range(0, len(ids), CHUNK):
            batch = ids[i:i + CHUNK]
            if span is not None:
                itype, iq = self._pick_interval(span)
                body = {"resourceId": batch, "statKey": [stat_key],
                        "begin": span[0], "end": span[1]}
                if itype is not None:
                    body.update({"rollUpType": rollup, "intervalType": itype,
                                 "intervalQuantifier": iq})
            else:
                body = {"resourceId": batch, "statKey": [stat_key],
                        "currentOnly": True}
            out = await self.invoke_api(
                query_op.op_id, body=body, budget=500000)
            data = out.get("data")
            self._keep_asked_key(data, stat_key)
            values = data.get("values") if isinstance(data, dict) else None
            if not isinstance(values, list):
                continue
            for v in values:
                rid = v.get("resourceId")
                stat_list = v.get("stat-list", {})
                stats = stat_list.get("stat", []) if isinstance(stat_list, dict) else []
                for s in stats:
                    nums = [x for x in (s.get("data") or [])
                            if isinstance(x, (int, float))]
                    if nums and stat_key == self._MEM_CONSUMED:
                        nums = [x / 1024 / 1024 for x in nums]     # KB -> GB (159: 32,400,860 KB = 30.9 GB)
                    if nums:
                        if growth and len(nums) >= 2:
                            # 증가량: 기간 끝 - 시작. "가장 많이 늘어난"은
                            # 평균이 아니라 변화폭으로 줄을 세워야 한다.
                            value = nums[-1] - nums[0]
                        elif span is not None and rollup == "MAX":
                            # 구간 최대값들 중 최대 = 기간의 피크.
                            value = max(nums)
                        elif span is not None:
                            # 기간 조회는 포인트가 여럿이므로 평균이 대표값.
                            value = sum(nums) / len(nums)
                        else:
                            value = nums[-1]  # latest 는 한 개
                        pairs.append((value, id_to_name.get(rid, rid), rid))
                        stamps = [t for t in (s.get("timestamps") or []) if isinstance(t, (int, float))]
                        if stamps:
                            # 묶음 시각은 구간 끝이다(1일 묶음의 첫 점이 09-16 23:59 UTC
                            # = 09-17 KST). 구간 시작으로 되돌려야 데이터 시작일이 맞다.
                            first_seen[rid] = min(stamps) - (_step if _it else 0)
                        if trend:
                            # 열 이름은 한국어 -- 모델이 표 머리글로 그대로 옮긴다
                            # (2026-10-07 Playground, 사용자 요청: 최대 시각은 빼고
                            # 마지막 값은 "최근값").
                            detail[rid] = {
                                "평균": round(sum(nums) / len(nums), 2),
                                "최대": round(max(nums), 2),
                                "최근": round(nums[-1], 2)}

        if not pairs:
            return {"error": "no_data",
                    "detail": (f"{kind} 에서 '{stat_key}' 값을 가진 리소스를 "
                               f"찾지 못했습니다."),
                    "next_step": "다른 지표나 종류로 물어봐 주세요."}

        # 요청한 기간을 데이터가 다 채우는가. "3개월 이상 5% 미만 유휴 VM" 을 90일로
        # 조회했지만 Operations 데이터는 2026-09-18 부터 20일치뿐이었고, 답은 "지난
        # 90일 평균" 이라고 말했다 -- 확인할 수 없는 조건을 확인한 것처럼(2026-10-08).
        # 부정문은 gemma 가 뒤집으므로 날짜와 숫자로 적는다.
        # 처음에는 이 문장을 note 끝에 붙이고 기준은 "지난 90일 평균" 그대로 두었다.
        # 답 첫머리가 "90일 평균 5% 미만 45개" 라 3개월이 확인된 것처럼 읽혔다
        # (2026-10-08 Playground, 사용자: "3개월을 확인할 수 있는 수치가 없다").
        # 그래서 실제 기간을 첫머리에 두고, 기준도 실제 일수로 적는다. 행마다
        # "10-02부터 6일" 같은 대상별 기간도 붙여 봤지만 "3개월을 물었는데 왜
        # 6일로 재냐" 로 읽혀 뺐다(2026-10-08 사용자 선택).
        cover = ""
        cover_info = []   # 답의 "세부" 표에 넣을 데이터 범위 행(2026-10-13: 첫 줄은 짧게, 세부는 표로)
        if span is not None and first_seen:
            DAY_MS = 86_400_000
            earliest = min(first_seen.values())
            slack = max(2 * DAY_MS, (span[1] - span[0]) // 10)
            if earliest > span[0] + slack:
                full = sum(1 for t in first_seen.values() if t <= span[0] + slack)
                req = round((span[1] - span[0]) / DAY_MS)
                have = max(1, round((span[1] - earliest) / DAY_MS))
                # 끝은 마지막 날(지난달이면 10-01 0시가 아니라 09-30).
                # 한국어 + 괄호 영어, 괄호 속 문장으로 두지 않는다 -- "(90일을 다 채운 VM 0개)" 를
                # gemma 가 통째로 빼먹어 3개월 조건을 만족한 것처럼 읽혔다(2026-10-12 캡처 13번).
                cover = (f"요청 기간(requested) {req}일 중 실제 데이터(data) {have}일치"
                         f"({self._kst(earliest)[:10]} ~ {self._kst(span[1] - 1)[:10]}). "
                         f"{req}일 전체 데이터가 있는 {self._KIND_LABEL.get(kind, kind)}(full period): {full}개. ")
                # 한 행으로 -- 세부 표가 7~9행이면 gemma 가 통째로 뺐다(2026-10-13 자동 대조 3·13번).
                # "요청 지난" 은 "요청 지점", "다 채운" 은 "다회·다가온" 으로 거듭 깨졌다(2026-10-13 5·7차).
                cover_info = [("데이터(Data)", f"{period if period.startswith('지난') else f'{period}({req}일)'} 중 "
                               f"{have}일치 ({self._kst(earliest)[5:10]} ~ {self._kst(span[1] - 1)[5:10]}), "
                               f"full period {self._KIND_LABEL.get(kind, kind)} {full}개")]
                if not assumed_span:
                    period = f"데이터가 있는 {have}일({have} days with data)"
                    basis = (f"{period} 변화량(end - start)" if growth
                             else f"{period} {agg}")

        # 값이 없는 대상은 순위에서 빠진다. "vSAN latency" 를 데이터스토어 순위로 셌더니 vSAN
        # 데이터스토어(이 지표 없음)가 빠진 채 "8개 중 0개" 로 나갔다(2026-10-12) -- 빠진 수를 적는다.
        skipped = len(id_to_name) - len({rid for _, _, rid in pairs})
        skip_txt = (f"(전체 {len(id_to_name)}개 중 값 없는 {skipped}개 제외, {skipped} no data) " if skipped > 0 else "")
        metric_label = suggest.metric_word(stat_key)
        # 대상 줄: "대상(Objects) VM 66개 (전체 78개 중 12개 제외, no data) (없어진 객체 11개 제외, NOT_EXISTING)" 는
        # 78 이 무엇의 수인지, 11 이 78 안인지 밖인지 읽히지 않았다(2026-10-21 159). 78 은 지금 있는 객체 수,
        # 11 은 그 밖의 없어진 객체 수다(66 = 78 - 12). 한 괄호에 그 관계대로 적는다.
        dropped_parts = (([f"꺼진 {off}개"] if off else []) + ([f"전원 상태 모름 {unknown}개"] if unknown else [])
                         + ([f"이름 조건에 안 맞는 {name_dropped}개"] if name_dropped else [])
                         + ([f"데이터 없는 {skipped}개"] if skipped > 0 else []))
        notes = (([f"있는 {existing}개 중 {'·'.join(dropped_parts)} 제외"] if dropped_parts else [])
                 + ([f"없어진 객체 {gone}개는 세지 않음"] if gone else [])
                 # 목록을 끝까지 못 읽었으면 "있는 N개" 가 전체가 아니다.
                 + ([f"목록 {list_partial[0]}개까지 읽고 다음 쪽 읽기 실패({list_partial[1]})" if list_partial[1]
                     else f"목록은 {list_partial[0]}개까지만 읽음(그 뒤는 세지 않음)"] if list_partial else []))
        # 데이터스토어 범위의 VM 디스크 값은 VM 전체 값이다 -- 다른 데이터스토어에 있는 디스크도 들어 있어 "이 데이터스토어에서
        # 차지한 용량" 과 다를 수 있다. 데이터스토어별 VM 몫은 이 서버가 읽지 않는다.
        if where is not None and where.get("datastore") and stat_key.startswith("diskspace"):
            notes.append("VM 디스크 값은 VM 전체 기준(다른 데이터스토어의 디스크 포함, whole VM)")
        objects_txt = (f"{kind_label} {len(pairs)}개" + (f" ({', '.join(notes)})" if notes else ""))
        if unmatched:
            # 이름처럼 보이는 낱말을 범위로 확인하지 못했다 -- 전체로 답한다는 것을 첫 줄에.
            kind_label = f"'{unmatched}' 범위를 찾지 못해 전체 {kind_label}"
        if prefix or on_word:
            # 범위·켜짐을 말한 질문은 첫 줄이 "ks-mgmt-cl01 의 켜진 VM 60개 중 CPU 사용률 … 상위 5개입니다." 로
            # 몇 개 중에서 골랐는지까지 말한다. 값 없는 것이 있으면 "켜진 VM 5개 중 값 있는 4개 중"(QA #41 LOW).
            # 대상 줄에는 빠진 것만 남기고, 빠진 것이 없으면 대상 줄은 쓰지 않는다(같은 수를 두 번 적지 않게).
            # "VM 5개 중 값 있는 4개 중 4개의" 처럼 "중" 이 세 번 나왔다(A 리뷰 #41) -- 값 있는 수는 괄호로.
            kind_label = (f"{prefix}{on_word}{kind_label} {len(id_to_name)}개(값 있는 {len(pairs)}개) 중"
                          if skipped > 0 else f"{prefix}{on_word}{kind_label} {len(pairs)}개 중")
            objects_txt = ", ".join(notes)
        # 데이터가 요청 기간보다 짧으면(cover_info) 기간 행 대신 요청·실제 데이터 행을 쓰고, 기준은
        # 집계 방식만 -- 같은 "27일" 이 세 줄에 나왔다.
        base_info = ([("지표(Metric)", stat_key.replace("|", " / "))]
                     + ([] if cover_info else [("기간(Period)", (period if span is not None else "현재(current)"))])
                     + [("대상(Objects)", objects_txt)]
                     + ([("조건(Filter)", power_note)] if power_note else [])
                     + cover_info)
        if span is not None and self._pick_interval(span)[0] == "DAYS":
            base_info.append(self._DAY_SPAN)    # 1일 묶음이면 하루가 몇 시부터인지(_DAY_SPAN)
        info_basis =(("변화량(end - start)" if growth else agg) if cover_info and span is not None
                      else basis)
        # 행의 열 이름은 한국어로, 값 열은 무엇을 센 값인지가 이름에 드러나게
        # 한다. "value" 한 낱말이면 작은 모델이 그 숫자를 아무 이름으로나
        # 부른다(2026-10-06 변화량을 "평균" 이라고 적었다).
        if growth:
            vcol = "변화량"
        elif span is None:
            vcol = "현재값"
        else:
            vcol = "최대값" if rollup == "MAX" else "평균"   # gemma 가 "최대" 를 "최대값" 으로 옮겼다(2026-10-13)

        # 3-임계값) 조건에 맞는 것만. "N 초과/이상" 은 큰 순, "미만/이하" 는
        #    작은 순으로 보여준다. 개수를 안 적었으면 전부(_fit 이 상한을 맞춤).
        if threshold is not None:
            limit_value, over = threshold
            incl = self._threshold_inclusive(request)
            ko_word, direction = self._threshold_words(over, incl)
            matched = [(v, nm, rid) for v, nm, rid in pairs
                       if ((v >= limit_value if incl else v > limit_value) if over
                           else (v <= limit_value if incl else v < limit_value))]
            matched.sort(reverse=over)
            keep = n if self._explicit_count(request) else 50
            unit = self._rank_unit(stat_key)
            rows = [dict({"이름": nm, vcol: round(val, 2)},
                         **({"단위": unit} if unit else {}))
                    for val, nm, _ in matched[:keep]]
            kept_ids = [rid for _, _, rid in matched[:keep]]
            rows = await self._attach_parent_host(request, kind, rows, kept_ids)
            # 회수 총량: 조건에 맞는 VM **전부**의 vCPU·메모리 설정값을 서버가
            # 더한다(표시에서 잘린 행도 포함). 행에는 각자의 값을 붙인다.
            totals = None
            low = request.lower()
            if kind == "VirtualMachine" and any(w in low for w in self._RECLAIM_WORDS):
                sizing = await self._vm_sizing([rid for _, _, rid in matched])
                if sizing:
                    names = {"vcpu": "vCPU", "memGB": "메모리(GB)"}
                    for row, rid in zip(rows, kept_ids):
                        row.update({names[k]: v for k, v in sizing.get(rid, {}).items()
                                    if k in names})
                    totals = {"vms": len(matched),
                              "vcpu": sum(x.get("vcpu", 0) for x in sizing.values()),
                              "memGB": round(sum(x.get("memGB", 0.0) for x in sizing.values()), 1),
                              "sized": len(sizing)}
            # note 는 짧게, 부정문 없이. "0개는 ... 없다는 뜻이다(데이터 없음이 아님)" 는
            # gemma 가 뒤집어 옮길 수 있고(비밀번호 질문에서 실제로 뒤집음), used 의
            # 경로·범위까지 실으면 1,000자에 3행밖에 안 들어갔다(3개월 유휴 VM 45개 중 3개).
            base_note = (cover + f"{self._KIND_LABEL.get(kind, kind)} {len(pairs)}개 {skip_txt}중 {stat_key} {basis} 기준 "
                         f"{limit_value}{unit or ''} {direction} {len(matched)}개"
                         + (f", 단위(unit) {unit}" if unit else "") + ".")
            if totals:
                base_note += (f" 회수 가능 총량(설정 기준, {totals['sized']}대 합산): "
                              f"vCPU {totals['vcpu']}개, 메모리 {totals['memGB']} GB.")
            used = {"op_id": query_op.op_id, "statKey": stat_key, "basis": basis}

            # 기준(현재값·최근 7일 최대값…)을 첫 줄에 적는다 -- gemma 가 항목 표를 빼고 첫 줄과
            # 결과 표만 옮겨, 7일 최대값 80% 가 "지금 80%" 로 읽혔다(2026-10-14 Playground).
            # 데이터가 요청 기간보다 짧을 때는 집계 방식만(기간·데이터 범위는 항목 표) -- 긴 첫 줄은
            # gemma 가 줄여 썼다(2026-10-13).
            head = f"{kind_label} {metric_label} {info_basis} {limit_value}{unit or ''} {ko_word} {len(matched)}개입니다."
            info = base_info + [("조건(Condition)", f"{info_basis} {limit_value}{unit or ''} {direction}")]
            if totals:
                info.append(("회수 가능 총량(Reclaimable)", f"vCPU {totals['vcpu']}개, 메모리 {totals['memGB']} GB"))

            def build(kept, dropped):
                note = base_note + (f" 표시 {len(kept)}개 / 전체 {len(matched)}개."
                                    if len(kept) < len(matched) else "")
                # 일부만 보일 때는 첫 줄에 -- gemma 가 세 번 연속 세부 표를 빼고 첫 줄을
                # "… 35개 중 9개 표시" 로 바꿔 썼다(2026-10-13 자동 대조 13번). 그 모양으로 준다.
                line = (head[:-len("개입니다.")] + f"개 중 {len(kept)}개 표시"
                        if len(kept) < len(matched) and head.endswith("개입니다.") else head)
                out = {"status": "ok", "ok": True,
                       **({"reply": self._reply_with_info(line, info, kept)} if as_reply
                          else {"data": kept, "note": note}),
                       "matched": len(matched), "showing": len(kept),
                       "used": used}
                if totals:
                    out["totals"] = totals
                return out
            return self._fit_items(rows, build)

        # 3) 정렬 후 상위 N. 값은 소수 둘째 자리로 정리한다.
        pairs.sort(reverse=descending)
        # 단위는 행마다 붙인다. note 에만 적으면 모델이 표를 그릴 때 흘린다
        # (현장에서 "value (GiB)" 라고 스스로 지어냈다 -- 실제로는 GB 다).
        # 지표 요약(summarize_timeseries)도 행마다 unit 을 다는 것과 같은 모양.
        unit = self._rank_unit(stat_key)
        if trend:
            # 추이: 행마다 평균·최대·최근값. 열 이름이 "value" 하나면
            # 작은 모델이 그 숫자를 아무 이름으로나 부른다(2026-10-06 변화량을
            # "평균" 이라고 적었다).
            top = [dict({"이름": nm}, **detail.get(rid, {"평균": round(val, 2)}),
                        **({"단위": unit} if unit else {}))
                   for val, nm, rid in pairs[:n]]
        else:
            top = [dict({"이름": nm, vcol: round(val, 2)},
                        **({"단위": unit} if unit else {}))
                   for val, nm, _ in pairs[:n]]
        top = await self._attach_parent_host(
            request, kind, top, [rid for _, _, rid in pairs[:n]])
        order = "감소 큰 순(largest decrease)" if shrinking else "상위(top)" if descending else "하위(bottom)"
        if trend:
            itype, iq = self._pick_interval(span)
            step = {"HOURS": "시간", "DAYS": "일"}.get(itype, "주")
            grain = ("5분 단위(5-min raw) = Operations 차트 값" if itype is None else
                     f"{iq}{step} 평균(avg) -- 차트 순간 최대와 다를 수 있음")
            # 괄호 안에 괄호를 두지 않는다 -- "추이(5분 원본(5-min raw) = …)" 가 화면에서 괄호가
            # 안 맞는 문장으로 보였다(2026-10-13 피드백: 표현·괄호 차이도 서버 버그로 고칠 것).
            note = (cover + f"{self._KIND_LABEL.get(kind, kind)} {len(pairs)}개 {skip_txt}{stat_key} {period} 추이(trend). {grain}. "
                    f"{'평균(avg)' if rollup == 'AVG' else '최대(max)'} 높은 순(desc) "
                    f"{len(top)}개" + (f", 단위(unit) {unit}" if unit else "") + ".")
        else:
            note = (cover + f"{self._KIND_LABEL.get(kind, kind)} {len(pairs)}개 {skip_txt}중 {stat_key} {basis} 기준 "
                    f"{order} {len(top)}개" + (f", 단위(unit) {unit}" if unit else "")
                    + ("." if cover else ""))
        used = {"op_id": query_op.op_id, "method": "POST",
                "path": query_op.full_path, "statKey": stat_key,
                "resourceKind": kind, "compared": len(pairs),
                "basis": basis, "rollUpType": rollup if span is not None else None,
                "range": (None if span is None else
                          {"beginMs": span[0], "endMs": span[1]})}
        if trend:
            # 추이 행이 크다. 기간·기준은 note 에 있으니 used 는 무엇을 불렀는지만
            # 남긴다(340자 -> 120자). 이것 없이는 호스트 4대 중 2대만 나갔다.
            used = {k: used[k] for k in ("op_id", "statKey", "resourceKind")}

        def build(kept, dropped):
            full = note + (f" 표시 {len(kept)}개, {dropped}개는 크기 제한으로 생략."
                           if dropped else "")
            if as_reply:
                # 첫 줄은 결론 한 문장, 기간·기준·데이터 범위는 세부 표로(2026-10-13 사용자 선택:
                # 긴 첫 줄은 gemma 가 자기 말로 줄여 썼고 표는 그대로 옮겼다).
                if trend:
                    # 해석 기준(기간)을 첫 줄에 -- gemma 가 항목 표를 빼고 옮기는 일이 잦다(2026-10-14).
                    head = f"{kind_label} {len(kept)}개의 {metric_label} 추이, {period}입니다."
                    info = base_info + [("구분(Interval)", grain)]
                else:
                    word = "감소 큰 순" if shrinking else "상위" if descending else "하위"
                    # 무엇으로 줄 세웠는지(현재값·기간 평균·최대·변화량)를 첫 줄에(2026-10-14).
                    head = f"{kind_label} {metric_label} {info_basis} {word} {len(kept)}개입니다."
                    if cover_info:
                        # 데이터가 요청 기간보다 짧다는 것은 첫 줄에도 -- 3번은 네 번 중 세 번 세부 표를
                        # 통째로 뺐다(2026-10-13 자동 대조). 첫 줄은 거의 그대로 옮긴다.
                        head = head[:-1] + f" (데이터 {have}일치)."
                    info = base_info + [("기준(Basis)", info_basis)]
                    # "스냅샷이 차지하는 용량이 얼마야?" 는 합계가 답이다(데모 질문 43). 행에서 잘린
                    # VM 까지 전부 더한다.
                    if stat_key == self._SNAPSHOT_KEY and span is None:
                        snap = [v for v, _, _ in pairs if v > 0]
                        head = (f"{kind_label} 스냅샷 용량 합계 {sum(snap):.2f} GB입니다.")
                        info.insert(0, ("합계(Total)", f"{sum(snap):.2f} GB, 스냅샷 용량이 있는 "
                                                       f"{kind_label} {len(snap)}개"))
                if dropped:
                    info.append(("표시(Shown)", f"{len(kept)} / {len(kept) + dropped}"))
                return {"status": "ok", "ok": True,
                        "reply": self._reply_with_info(head, info, kept),
                        "used": {k: v for k, v in used.items() if k != "basis"}}
            return {"status": "ok", "ok": True, "data": kept, "note": full,
                    "used": used}
        # 추이 행은 값 하나짜리 행보다 커서, 개수를 많이 물으면 상한을 넘는다.
        result = self._fit_items(top, build)
        # 이어서 물어볼 것. 행보다 뒤다 -- 자리가 모자라면 제안을 버린다.
        return suggest.offer(
            result,
            # 호스트 점유(GB) 순위의 추천은 "메모리 사용률" 로 -- "메모리 사용량(호스트 점유) 추이" 칩을 누르면
            # ops_get_metric 이 % 추이를 그려 칩과 답이 어긋났다(158 11-04). 추이 경로는 KB 키를 모른다.
            # Suggest the % metric after a consumed-GB ranking: the trend path has no KB->GB conversion.
            suggest.for_metric(stat_key=self._MEM_USAGE if stat_key == self._MEM_CONSUMED else stat_key, kind=kind,
                               spanned=span is not None,
                               korean=suggest.wants_korean(request),
                               top_name=(top[0].get("이름") if top else "") or ""),
            budget or self.config.max_response_chars, wire_len, asked=request)

    # 낱말 하나씩이 아니라 구절로 읽는다(2026-10-20, QA 1~4차): 낱말 목록만 늘렸더니 "여유 메모리 가장 많이
    # 줄어든·줄어든 호스트 없어?·클러스터 안 호스트·표로 적어줘" 가 차례로 정반대 순위로 나갔다.
    #  1) 문장의 마지막 변화 낱말(술어)이 방향이다 -- "적게 쓰다가 많이 쓰게 된" 은 늘어난 쪽.
    #  2) 부정은 그 낱말 바로 앞("안 줄어든")이나 바로 뒤("줄어들지 않은·떨어진 적 없는·감소 없는")만.
    #  3) "덜" 이 바로 앞이면 뒤집는다("덜 한가해진" = 더 바빠진).
    #  4) 그 낱말이 붙은 말(앞 세 낱말, 꾸밈말 빼고, 영어는 바로 뒤 한 낱말도)에 여유·idle·free 가 있으면
    #     뒤집는다 -- 여유가 줄었다 = 더 쓴다. 지표가 여유 값 자체(mem|free…)면 뒤집지 않는다.
    # 영어 경계는 \b 로 보지 않는다 -- 파이썬에서 한글도 단어 글자라 "drop된" 을 못 잡았다(QA 3차).
    _EN = r"(?<![a-z]){}(?![a-z])"
    _CHANGE = re.compile(
        r"(?P<dec>덜\s*(?:쓰|바빠)|줄어|줄었|줄인|감소|급감|작아|낮아|떨어|내려|내린|하락|적게|적어지|적어진|한가해|한가한|"
        # 줄고·급락·폭락·다운·빠진·조용해·least·quiet: read as "늘어난 순 1위" (admin QA on #16, 2026-10-20).
        r"한산|없어지|없어진|줄고|급락|폭락|다운|빠진|빠졌|조용해|조용한|잠잠해|"
        + _EN.format(r"(?:decreas\w*|declin\w*|reduc\w*|drop\w*|fell|lower(?:ed)?|down|less|least|quiet\w*|calm\w*)")
        + r")|(?P<inc>늘어|늘었|늘지|증가|높아|올라|오른|많이\s*쓰|많아지|많아진|많아졌|바빠|"
        + _EN.format(r"(?:increas\w*|rose|rising|grew|higher|up)") + r")"
        # 생긴·많아·more 는 여유 말에 붙었을 때만 변화 낱말이다("여유 생긴", "more idle"). 늘 넣었더니 물음 끝
        # "줄어든 호스트 많아?/생겼어?", "dropped more than 10%" 가 늘어난 순으로 뒤집혔다(QA 5차).
        # "많아진(=늘어난)" 은 위 inc 에 따로 있다("패킷 drop 많아진").
        r"|(?P<spare>생긴|생겼|많아|" + _EN.format("more") + r")", re.I)
    _ADVERB = {"가장", "제일", "많이", "크게", "더", "꽤", "확", "급격히", "급격하게", "부쩍", "most", "the"}
    _SPARE = re.compile(r"여유|idle|free|남은|잔여", re.I)

    @classmethod
    def _asks_decrease(cls, request: str, stat_key: str) -> bool:
        """두 기간 비교에서 줄어든 쪽을 물었는가(위 주석의 1~4). 정해지지 않으면 늘어난 쪽(기본)."""
        low = request.lower()

        def attached(m):
            # 변화 낱말이 붙은 말: 앞 세 낱말(꾸밈말 빼고), 영어 낱말이면 바로 뒤 한 낱말도.
            words = [w for w in low[:m.start()].split() if w not in cls._ADVERB][-3:]
            return words + (low[m.end():].split()[:1] if re.match(r"[a-z]", m.group(0)) else [])

        def spare_in(m):
            return any(cls._SPARE.search(w) for w in attached(m))
        verbs = [m for m in cls._CHANGE.finditer(low) if m.group("spare") is None or spare_in(m)]
        if not verbs:
            return False
        m = verbs[-1]
        dec = m.group("dec") is not None
        before, after = low[:m.start()], low[m.end():]
        # 뒤 부정은 낱말 끝(지 않: 두 글자, 없: 한 글자) 안에서만 본다 -- "\S*" 로 보았더니 "줄어든호스트
        # 없어?·감소한거 없나?" 의 "든호스트·한거" 를 삼켜 "없어?" 를 부정으로 읽었다(QA 5차).
        if (re.search(r"(^|\s)(안|못)\s*$", before)
                or re.match(r"[가-힣]{0,2}?(지\s*(도\s*)?(않|못))", after)
                or re.match(r"[가-힣]?\s*(적\s*(이|은|도)?\s*)?없", after)):
            return False
        if re.search(r"(^|\s)덜\s*$", before):
            dec = not dec
        free_metric = any(w in stat_key.lower() for w in ("free", "avail", "unused", "idle"))
        if not free_metric and spare_in(m):
            dec = not dec
        return dec

    async def _topn_compare(self, request: str, stat_key: str, kind: str, n: int, descending: bool,
                            budget, as_reply: bool, id_to_name: Dict[str, str], pair, label_prefix: str = ""):
        """두 기간의 평균 차이(뒤 - 앞)로 줄 세운 순위. "지난주 대비 이번 주 가장 바빠진 호스트".

        두 기간을 합친 범위를 한 번에 받아(tool 호출 한 번) 대상마다 기간별 평균을 따로 낸다. 한쪽 기간에
        값이 없는 대상은 차이를 낼 수 없어 순위에서 빼고 몇 개인지 첫 줄에 적는다(빈손을 0 으로 세지 않는다).
        """
        import datetime as _dt
        a_word, pa, b_word, pb = pair
        # split_periods 가 주는 말은 "이번 주 가장 바빠진 호스트는?" 처럼 문장 나머지까지라 기간 말만 남긴다.
        period_re = (r"(지난|저번|이번)\s*(주|달)|금주|금월|어제|오늘|그저께|"
                     r"지난\s*\d+\s*(분|시간|일|주|개월|달)|\d{1,2}\s*월(\s*\d{1,2}\s*일)?|last week|this week")

        def word_of(text, fallback):
            m = re.search(period_re, text, re.I)
            return m.group(0) if m else fallback
        a_word, b_word = word_of(a_word, "앞 기간"), word_of(b_word, "뒤 기간")
        span = (min(pa[0], pb[0]), max(pa[1], pb[1]))
        query_op = self.index.get("post_suite_api_api_resources_stats_query")
        if query_op is None:
            return {"error": "not_available_yet", "detail": "stats query 오퍼레이션을 찾지 못했습니다."}
        # 5주 이하는 1시간 묶음. 2주를 6시간 묶음으로 받았더니 묶음 경계(UTC 6시간)가 "7일 전" 경계와 어긋나
        # 경계 묶음이 통째로 한쪽에 들고, 진행 중인 덜 찬 묶음도 같은 무게로 들어가 esx09 뒤 평균이 5분 원본
        # 29.32 대신 31.14 로 나갔다(2026-10-20 대조). 1시간이면 경계 오차가 168칸 중 1칸 이하다.
        itype, iq = (("HOURS", 1) if span[1] - span[0] <= 35 * 86_400_000 else self._pick_interval(span))
        # 5분 원본은 쓰지 않는다: 2주면 대상마다 약 4,000점인데 응답 정리(redact)가 목록을 1,000개에서 잘라
        # 앞 기간만 남는다(조용히 틀린 평균). 1시간 묶음(2주 336점)은 경계·진행 중 칸 때문에 원본과 0.2 남짓
        # 어긋난다(2026-10-20 esx09 뒤 평균 29.51, 원본 29.32) -- 순서와 크기는 같다.
        step = ({"HOURS": 3_600_000, "DAYS": 86_400_000, "WEEKS": 7 * 86_400_000}.get(itype, 0)
                * (iq or 1))
        # 대상 x 점 수가 한 응답 상한(500,000자)을 넘지 않게 한 번에 받는 대상 수를 줄인다.
        per = max(1, (span[1] - span[0]) // max(1, step or 300_000))
        chunk = max(5, min(100, 8000 // per))
        # 줄어든·한가해진 쪽을 물으면 작은(음수) 차이부터.
        if self._asks_decrease(request, stat_key):
            descending = False
        ids = list(id_to_name)
        before, after = {}, {}
        for i in range(0, len(ids), chunk):
            body = {"resourceId": ids[i:i + chunk], "statKey": [stat_key], "begin": span[0], "end": span[1]}
            if itype is not None:
                body.update({"rollUpType": "AVG", "intervalType": itype, "intervalQuantifier": iq})
            out = await self.invoke_api(query_op.op_id, body=body, budget=500000)
            failed = self._alert_read_failed(out)
            if failed is not None:
                return failed
            data = out.get("data")
            self._keep_asked_key(data, stat_key)
            for v in (data.get("values") or []) if isinstance(data, dict) else []:
                rid = v.get("resourceId")
                for s in ((v.get("stat-list") or {}).get("stat") or []):
                    series = [(t, x) for t, x in zip(s.get("timestamps") or [], s.get("data") or [])
                              if isinstance(t, (int, float)) and isinstance(x, (int, float))]
                    if stat_key == self._MEM_CONSUMED:
                        # KB -> GB. 순위 경로(_topn_query)만 바꾸고 여기를 두어 "지난주 대비 … 점유하게 된 VM" 이
                        # 23,854,477.98 GB 로 나갔다(QA 2차 11-04). KB->GB here too, or the compare path printed KB as GB.
                        series = [(t, x / 1024 / 1024) for t, x in series]
                    # 묶음 시각은 구간 끝 -- step 만큼 당겨 어느 기간인지 가른다.
                    sa, sb = trend.stats_of(series, pa, step), trend.stats_of(series, pb, step)
                    if sa:
                        before[rid] = sa["avg"]
                    if sb:
                        after[rid] = sb["avg"]
                    break
        both = [rid for rid in ids if rid in before and rid in after]
        missing = len(ids) - len(both)
        unit = self._rank_unit(stat_key) or ""
        if not both:
            return {"error": "no_data",
                    "detail": f"{kind} '{stat_key}' 두 기간 모두 값이 있는 대상 0개.",
                    "suggested_reply": (f"{self._KIND_LABEL.get(kind, kind)} {suggest.metric_word(stat_key)}: "
                                        f"{a_word}·{b_word} 두 기간 모두 값이 있는 대상 0개(no data in both).")}
        ranked = sorted(both, key=lambda r: after[r] - before[r], reverse=descending)[:max(1, n)]

        def day(ms):
            s = self._kst(ms)
            return f"{s[5:10]}({'월화수목금토일'[_dt.datetime.strptime(s[:10], '%Y-%m-%d').weekday()]})"
        la = f"{a_word} {day(pa[0])}~{day(pa[1] - 1)}"
        lb = f"{b_word} {day(pb[0])}~{day(pb[1] - 1)}"
        # 퍼센트끼리의 차이는 %p 다. 표에 "+17.93" 과 단위 "%" 만 주었더니 모델이 "사용률이 17.93% 증가" 라고
        # 적었다(2026-10-20, 11.58% -> 29.51% 는 17.93%p 오른 것). 차이 칸에 단위를 붙이고, 첫 줄에 1위를
        # 앞·뒤 값과 함께 적어 모델이 그 문장을 그대로 옮기게 한다.
        u = unit if unit == "%" else (f" {unit}" if unit else "")
        du = "%p" if unit == "%" else u

        def change(r):
            # 화면에 보이는 두 값끼리 뺀다. 반올림 전 값으로 뺐더니 29.52 - 11.58 인데 +17.93 이 나와
            # 직접 빼 보는 사람에게 틀려 보였다(2026-10-20).
            d = round(round(after[r], 2) - round(before[r], 2), 2)
            return ("+" if d > 0 else "") + f"{d:.2f}{du}"
        def delta(r):
            return round(round(after[r], 2) - round(before[r], 2), 2)
        rows = [{"이름(Name)": id_to_name.get(r, r),
                 "앞 평균(before)": round(before[r], 2), "뒤 평균(after)": round(after[r], 2),
                 "변화(change, 뒤 - 앞)": change(r),
                 "단위(unit)": unit or "-"} for r in ranked]
        word = "줄어든 순(largest decrease)" if not descending else "늘어난 순(largest increase)"
        top = ranked[0]
        # 아무것도 늘지 않았는데 "늘어난 순 1위: esx10 50% -> 45%, -5%p" 로 답했다(2026-10-20 QA M3) --
        # "가장 바빠진" 에 한가해진 호스트를 1위로 내는 셈. 그런 쪽이 0개면 그렇게 말하고 1위는 적지 않는다.
        none_moved = delta(top) <= 0 if descending else delta(top) >= 0
        # 10개 중 1개만 늘었는데 "늘어난 순 5개" 만 적으면 모델이 "바빠진 5개" 로 옮긴다(QA 재검토) --
        # 그 방향으로 실제 움직인 수를 함께 적는다.
        moved = sum(1 for r in both if (delta(r) > 0 if descending else delta(r) < 0))
        if none_moved:
            word = "순(by change)"                    # 첫 줄에서 "변화 순(by change)"
            top_line = (" 늘어난 대상 0개(none increased)." if descending
                        else " 줄어든 대상 0개(none decreased).")
        else:
            top_line = (f" 1위(top): {id_to_name.get(top, top)} {round(before[top], 2)}{u} → "
                        f"{round(after[top], 2)}{u}, {change(top)}.")
            if moved < len(ranked):
                top_line += (f" 늘어난 대상은 {moved}개(increased)." if descending
                             else f" 줄어든 대상은 {moved}개(decreased).")

        def make_head(shown):
            # 비교한 대상 수와 실제로 보이는 행 수를 함께 적는다. 크기 맞추기에서 행을 줄인 뒤에도 원래
            # head 에 replace 를 해 두 번째부터 "10개입니다" 가 그대로 나갔다(2026-10-20 QA H1).
            count = (f"{len(both)}개 중 변화 {word} {shown}개입니다." if shown == len(ranked)
                     else f"{len(both)}개 중 변화 {word} {len(ranked)}개, 크기 제한으로 {shown}개 표시(showing).")
            # 범위("ks-mgmt-cl01 의 ")를 첫 줄에 -- 범위로 좁혀 놓고 첫 줄에는 "VM" 만 적었다(QA #41 MED7).
            h = (f"{label_prefix}{self._KIND_LABEL.get(kind, kind)} {suggest.metric_word(stat_key)} 평균(avg): {la} 대비 {lb}, "
                 f"{count}{top_line}"
                 + (f" 두 기간 중 값이 없는 기간이 있는 {missing}개는 제외(excluded, no data)." if missing else ""))
            if itype == "DAYS":
                h += f" {self._DAY_SPAN[0]} {self._DAY_SPAN[1]}"
            return h
        head = make_head(len(rows))
        used = {"op_id": query_op.op_id, "statKey": stat_key, "resourceKind": kind,
                "before": [pa[0], pa[1]], "after": [pb[0], pb[1]]}
        result = {"status": "ok", "ok": True, "reply": self._reply_with_info(head, [], rows), "used": used}
        while wire_len(result) > (budget or self.config.max_response_chars) and len(rows) > 1:
            rows = rows[:-1]
            head = make_head(len(rows))
            result["reply"] = self._reply_with_info(head, [], rows)
        if not as_reply:
            result.update({"data": rows, "note": head})
        return result

    def _asks_vsan_latency(self, request: str) -> bool:
        low = request.lower()
        return ("vsan" in low or "브이샌" in low) and any(
            w in low for w in ("latency", "지연", "레이턴시"))

    async def _vsan_latency_query(self, request: str, budget, name: str = ""):
        """이름 없이 "vSAN latency 10ms 초과" 를 물은 경우, 그리고 이름이 와도 그 이름의 vSAN 데이터스토어가 있는 경우 -- 모델이
        ops_get_metric(name="ks-mgmt-cl01", metric="vSAN 지연 추이") 로 부르면 이름 인자 때문에 이 길을 지나쳐 클러스터에 호스트의
        지연 키를 물었다(159 11-15, #658 O-32). 이름이 있으면 그 이름이거나 "<이름>-ds-vsan01" 꼴(159 의 이름 짓기)인 vSAN
        데이터스토어 하나만 본다; 없거나 여럿이면 None 이고 전처럼 이름 경로가 맡는다. 데이터스토어 순위로 가면 vSAN
        데이터스토어는 datastore|totalLatency_average 가 없어 통째로 빠지고 "VMFS 8개 중
        0개" 가 나갔다(2026-10-12). vSAN 데이터스토어를 찾아 이름 지정 경로(_metric_query:
        부모 vSAN Cluster 의 vsan|performance 지연으로 셈)로 보낸다."""
        out = await self.invoke_api("getResources", query={"resourceKind": "Datastore"},
                                    limit=500, budget=500000)
        names = sorted(r.get("name") for r in _as_records(out.get("data"))
                       if "vsan" in str(r.get("name") or "").lower())
        if name:
            # With a name only the vSAN datastore of that name, or one carrying it ("<cluster>-ds-vsan01"); else None.
            # 부분 문자열로 보면 ks-mgmt-cl01 이 ks-mgmt-cl010-ds-vsan01 을, "kr" 이 첫 vSAN 데이터스토어를 골랐다(QA F5).
            # 그 이름 자신이거나 "<이름>-ds-vsan…"·"<이름>-vsan…" 꼴일 때만, 그리고 하나일 때만.
            # A substring made ks-mgmt-cl01 pick ks-mgmt-cl010-ds-vsan01 and "kr" the first vSAN datastore. Only the
            # name itself or "<name>-ds-vsan…" / "<name>-vsan…", and only when there is one.
            mine = re.compile(re.escape(name.lower()) + r"(?:[-_](?:ds[-_])?vsan[\w.-]*)?")
            names = [n for n in names if mine.fullmatch(n.lower())]
            if len(names) != 1:
                return None
        if not names:
            return None
        result = await self._metric_query(request, names[0], self._DS_LATENCY, budget)
        if isinstance(result, dict) and len(names) > 1:
            result["note"] = ((result.get("note") or "") +
                              f" vSAN 데이터스토어 {len(names)}개 중 {names[0]} 기준(나머지는 이름으로 물어볼 것).")
        if isinstance(result, dict) and result.get("ok") and "next" not in result:
            suggest.offer(result, suggest.ROUTE_NEXT["vsan_latency"],
                          budget or self.config.max_response_chars, wire_len, asked=request)
        return result

    async def _metric_query(self, request: str, name: str, stat_key: str, budget):
        """_metric_core 에 시간대 조건(업무 시간·주말·야간·매일 N~M시)과 시각별 평균을 더한다.

        시간대는 기간 안에서 볼 시각이다. 예전에는 "업무 시간" 같은 말을 못 읽은 기간으로
        거절했다(2026-10-19 사용자: 질문의 조건을 더 읽어야 한다)."""
        # "esx08 vmk0 지난 24시간 CPU 사용률": 부품 이름을 빼고 호스트 값을 답한다는 것을 첫 줄에(리뷰 R809-2) -- 말없이
        # 답하면 vmk0 의 값으로 읽힌다. 본문은 그 줄만큼 작은 상한에 맞춘다(종류 줄과 같은 셈).
        # "esx08 vmk0 지난 24시간 CPU 사용률": line one says the part name was set aside and the host's value is the
        # answer (review R809-2); unsaid, it reads as vmk0's value. The body is fitted to a cap smaller by that line.
        part = self._host_part_beside(request) if stat_key.startswith(("cpu|", "mem|")) else ""
        part_line = (f"'{part}' 은(는) 장치(부품) 이름이라 따로 읽지 않고 {name} 전체의 값입니다(whole object, not {part})."
                     if part else "")
        top = budget or self.config.max_response_chars
        inner = (top - slowdown.note_cost(part_line)) if part_line else budget
        mask = self._time_mask(request)
        profile = self._asks_hour_profile(request)
        if mask is None and not profile:
            state = {}
            out = self._kind_noted(await self._metric_core(request, name, stat_key, inner, state), state, inner)
        else:
            state = {"mask": mask, "profile": profile}
            out = await self._metric_core(request, name, stat_key, inner, state)
            out = self._time_labelled(out, state, mask)
            out = self._kind_noted(out, state, inner)
        if part_line and isinstance(out, dict) and out.get("ok") and not out.get("error"):
            out = slowdown.noted(out, part_line, top)
        return out

    def _kind_noted(self, out, state: Dict[str, Any], budget):
        # The kind line goes on last so that it is line one, above the time-filter label too (slowdown.noted).
        # 친 조각으로 시작하는 후보 하나의 답(#638)이면 칩이 쓸 온전한 이름을 used 에 남긴다 -- 조각("sc-fill")을 실은 칩은 다시
        # 고르기가 되고, 그 조각에 맞는 객체가 늘면 다른 답이 된다.
        # For the answer of the one candidate starting with what was typed (#638), used carries the full name for the
        # chips: a chip carrying the fragment ("sc-fill") is a new pick, and a different one once more objects match it.
        if state.get("start_name") and isinstance(out, dict) and isinstance(out.get("used"), dict):
            out["used"]["resolved_name"] = state["start_name"]
        return slowdown.noted(out, state.get("kind_note") or "", budget or self.config.max_response_chars)

    @staticmethod
    def _time_labelled(out, state: Dict[str, Any], mask):
        if mask is not None and isinstance(out, dict):
            kept, total = state.get("kept", 0), state.get("total", 0)
            label = f"시간대 조건(time filter): {mask[0]} KST, {kept}/{total}개 점(points, 1시간 묶음)."
            if out.get("reply"):
                out["reply"] = label + " " + out["reply"]
            elif out.get("error") == "no_data":
                out["detail"] = label + " " + str(out.get("detail") or "")
                if out.get("suggested_reply"):
                    out["suggested_reply"] = label + " " + out["suggested_reply"]
        return out

    _NAME_LOOKUP = 200          # rows read of a lookup by name; `showing` says when even that was cut

    async def _perf_resource(self, name: str, request: str, named_only: bool = False,
                             answerable: Optional[Sequence[str]] = None, cap: Optional[int] = None) -> Dict[str, Any]:
        """name 으로 성능 지표가 있는 리소스 하나를 고른다 -> {"id", "kind", "name"} 또는 {"error": …}.
        _metric_core 의 고르기 블록을 뺀 것에서 시작했고(2026-10-27 관리자) 지금은 네 호출부(지표·느려짐·히트맵·패킷 드롭)가
        named_only 로 부른다 -- 그 뒤 #623·#636·#638(되묻기, namepick.py)로 고르기가 바뀌었다.
        Pick the one performance-bearing resource for `name`: {"id", "kind", "name"} or {"error": …}. It began as
        _metric_core's pick block (admin, 2026-10-27); the four callers now use named_only, and #623 / #636 / #638
        (the ask-back, namepick.py) changed the pick since.

        named_only: 고른 것의 이름이 물은 이름이 아니면 거절하는 호출부(느려짐·히트맵·패킷 드롭 -- slowdown.name_fits)가 준다.
        그 이름인 후보가 있으면 그 안에서만 고른다 -- 문장의 종류 낱말은 그 사이의 순서만 정한다. 종류 힌트가 이름보다 먼저라
        "esx08 어제 15시부터 느려졌어 VMkernel MTU 문제인 것 같아" 의 VMkernel 이 "vm" 으로 읽혀 VM esx08-holodeck-911 이
        뽑혔고, 호출부가 그것을 거절해 있는 호스트 esx08.rainbow.lab 을 "0개" 라고 답했다(#623, 159 11-14). 짐작을 붙이지
        않은 문장은 힌트가 없어 호스트로 갔다. "스토리지 지연 같아"(데이터스토어 힌트), "vMotion 때문"도 같은 길이었다.
        named_only: set by the callers that reject a pick whose name is not the asked one (slowdown, heatmap, packet
        drops -- slowdown.name_fits). When some candidate carries that name, the pick is made among those only and the
        sentence's kind word merely orders them. With the kind hint ranked above the name, "VMkernel" in a slowdown
        sentence read as "vm", VM esx08-holodeck-911 was picked, the caller rejected it, and the existing host
        esx08.rainbow.lab was reported as "0 found" (#623). The same sentence without the hunch had no hint and got
        the host; "스토리지 지연 같아" (datastore hint) and "vMotion 때문" went the same way.
        """
        # 1) name 으로 리소스 찾기 -> resourceId.
        #    한 이름(예: esx08)이 Operations 에서 여러 관점으로 중복 등록된다:
        #    같은 호스트가 HostSystem(VMWARE), TransportNode(NSX),
        #    KubernetesNode(Supervisor), Vsan2Disk(SAN) ... 로 다 잡힌다.
        #    성능 메트릭(CPU/메모리 등)은 VMWARE 어댑터의 실제 객체
        #    (HostSystem/VirtualMachine/Datastore/Cluster)에만 있으므로,
        #    이름만 맞다고 첫 행을 쓰면 vSAN 디스크를 잡아 "데이터 없음"이 된다.
        #    그래서 여러 개를 가져와 성능이 있을 종류를 우선 고른다.
        # select 로 필요한 필드만(작게) 받고 budget 을 크게 줘서, 동명 리소스가
        # 응답 크기 상한에 잘리지 않게 한다. 리소스 찾기는 "사용자에게 보여주기"가
        # 아니라 "내부에서 고르기" 목적이므로 큰 budget 을 써도 된다.
        # 또한 응답이 columns+rows 형식으로 압축돼 오면 _as_records 로 dict
        # 레코드 리스트로 되돌린다(그래야 아래 select 로직이 필드를 읽는다).
        # 200, not 100 (admin, 2026-11-14): a short name ("esx1") is inside more than 100 object names once every host
        # is also a TransportNode and a set of vSAN disks, and the object asked for was then past the cut.
        find = await self.invoke_api(
            "getResources", query={"name": [name]}, limit=self._NAME_LOOKUP, budget=self._NAME_LOOKUP * 2000)
        candidates = found = _as_records(find.get("data"))     # `found`: the list as Operations gave it, before narrowing
        # 목록이 limit 에서 잘렸으면(`showing` = "100 of 132", 안 잘리면 그 키가 없다) 읽지 못한 후보가 있다. 문장이 VM·호스트라고
        # 말했는데 읽은 것 안에 그 종류의 그 이름이 없으면, 그 종류로 좁혀 한 번 더 읽는다(알림 경로의 `_vsan_object_beside` 이
        # 꽉 찬 목록에서 한 번 더 읽는 것과 같은 관례) -- 호스트 esx08 + VM esx08-nested-000~129 뒤의 VM `esx08`(132번째)을 읽지도 않고
        # "'esx08' 이름의 VM 은 없어" 라고 단정했다(리뷰 636b-1). 다시 읽은 것도 잘렸거나 실패했으면 `cut` 이 남고, 호출부는
        # "없어" 대신 "읽은 후보 N개(전체 M개) 안에는 없어" 라고 말한다.
        # A list cut at `limit` (`showing` = "100 of 132"; the key is absent otherwise) leaves candidates unread. When the
        # sentence said VM / host and none of that kind carries the name among those read, one more lookup narrowed to
        # that kind is made (what the alert path does on a full list): with host esx08, VMs esx08-nested-000…129 and
        # then VM `esx08` as the 132nd, "no VM named esx08" was asserted without that VM ever being read (review
        # 636b-1). If the second list is cut too, or fails, `cut` stays and the caller says "none among the N of M
        # read" instead of "none".
        cut: Optional[Dict[str, str]] = None
        stated = self._stated_kind(request) if named_only else None
        if find.get("showing"):
            cut = {"showing": str(find["showing"]), "kind": ""}
            if stated and not any((c.get("kind") or "") == stated and slowdown.name_fits(name, str(c.get("name") or ""))
                                  for c in found):
                more = await self.invoke_api("getResources", query={"resourceKind": stated, "name": [name]},
                                             limit=self._NAME_LOOKUP, budget=self._NAME_LOOKUP * 2000)
                if isinstance(more, dict) and more.get("ok") and not more.get("error"):
                    seen = {c.get("id") or c.get("identifier") for c in found}
                    extra = [c for c in _as_records(more.get("data")) if (c.get("id") or c.get("identifier")) not in seen]
                    candidates = found = found + extra
                    narrowed = _as_records(more.get("data"))
                    if more.get("showing"):
                        cut = {"showing": str(more["showing"]), "kind": stated}
                    elif any((c.get("kind") or "") == stated and slowdown.name_fits(name, str(c.get("name") or ""))
                             for c in narrowed):
                        cut = None
                    # 좁혀 읽은 목록에 말한 종류의 그 이름이 없으면 처음 목록의 잘림(`showing`)을 그대로 둔다: 답은 처음 목록의 다른
                    # 종류에서 나오는데, 그 목록은 잘렸다. 지우면 "esx1 VM …" 이 잘림 밖의 호스트 esx1 을 두고 "정확히 같은 이름은
                    # 없어 esx10 …" 이라고 단정했다(리뷰 650-1).
                    # Without the stated kind's object in the narrowed list the first list's cut stays: the answer comes
                    # from that list's other kinds, and it was cut. Cleared, "esx1 VM …" said "no exact name, esx10 …"
                    # with host esx1 past the cut (review 650-1).
        if not candidates:
            return {"error": "not_found",
                    "detail": f"'{name}' 에 해당하는 리소스를 찾지 못했습니다.",
                    "next_step": "이름을 확인하거나 목록에서 정확한 이름을 고르세요."}
        # 성능 메트릭을 가지는 종류(우선순위 순). 이 목록 밖(vSAN 디스크 등)은
        # 뒤로 밀린다.
        PERF_KINDS = namepick.PERF_KINDS

        # 질문이 말한 종류("클러스터")와 이름 완전일치를 종류 우선순위보다 먼저 본다.
        # "ks-mgmt-cl01 클러스터의 cpu 사용량 추이" 가 이름이 ks-mgmt-cl01 로 시작하는
        # 데이터스토어(ks-mgmt-cl01-ds-vsan01)를 골라 빈 값이 나갔다(2026-10-14 캡처) --
        # PERF_KINDS 에서 Datastore 가 Cluster 보다 앞이었다.
        asked_kind = self._detect_resource_kind(request)
        # 되묻기(#638, 관리자 승인안 -- namepick.py 머리말): 정확히 맞는 후보가 둘 이상이면 점수가 같아 Operations 가 먼저 준 쪽이
        # 답했고(dup01.a.lab·dup01.b.lab, 같은 이름의 호스트와 VM), 이름 일부만 친 문장은 후보가 둘뿐이어도 not_found 였다. 그때는 값을
        # 내지 않고 고르게 한다. 문장이 성능 종류가 아닌 종류를 말했고 그 종류에 이름이 정확히 같은 후보가 있으면(포트그룹 prod-web)
        # 보지 않는다 -- 그 종류의 거절이 답이다(리뷰 636-1).
        # Ask back (#638, as approved -- see namepick.py): two exact fits tied and the one listed first answered, and a
        # typed part of a name was not_found even with two candidates. Then the candidates are shown, no value. Not when
        # the sentence names a non-performance kind that has an exact candidate (portgroup prod-web): that kind's refusal
        # is the answer (review 636-1).
        start_of = None
        if named_only and not (asked_kind not in PERF_KINDS and any(
                (c.get("kind") or "") == asked_kind and (c.get("name") or "") == name for c in candidates)):
            said = [k for k in (stated, asked_kind if asked_kind in PERF_KINDS else None) if k]
            able = tuple(answerable or PERF_KINDS)
            decision = namepick.decide(name, candidates, said, able, cut)
            pool = [c for c in candidates if (c.get("kind") or "") in PERF_KINDS]
            said_words = list(self._kind_words((request or "").lower()))
            room = cap or self.config.max_response_chars
            if decision is not None and decision[0] in ("ask", "more"):
                return namepick.ask_back(name, request, decision, cut, said_words, room, wire_len, pool,
                                         self._kind_reroutes, self._without_other_kinds, able)
            if decision is not None and decision[0] == "other":
                return namepick.other_not_found(name, request, decision, said_words, room, wire_len, able, pool,
                                                self._kind_reroutes, self._without_other_kinds)
            if decision is None and not any((c.get("kind") or "") in PERF_KINDS
                                            and slowdown.name_fits(name, str(c.get("name") or "")) for c in candidates):
                # 이름에 맞는 성능 객체가 없다 -- 아래에서 고른 것은 not_found 의 closest 로만 쓰인다. 그 closest 는 답할 수 있는 종류에서
                # 고른다(650-7: CPU 지표에 데이터스토어를 대면 "가장 가까운 것" 으로 읽혔다). 하나도 없으면 그렇다고 답한다.
                # No performance object fits the name: the pick below only becomes not_found's closest, chosen among the
                # kinds this caller answers (650-7). With none of those, say so.
                fit = [c for c in candidates if (c.get("kind") or "") in able]
                if fit:
                    candidates = fit
                elif pool:
                    return namepick.none_answerable(name, candidates, cut, able)
            if decision is not None:
                # 하나로 정해졌다: 아래 고르기는 그 하나만 본다. / Settled on one: the pick below sees that row only.
                candidates = [decision[1]]
                start_of = name if decision[0] == "start" else None
        # 문장이 말한 종류에 이름이 정확히 같은 후보가 있으면 좁히지 않는다: 좁히면 성능 종류가 아닌 후보(포트그룹 prod-web)가
        # 사라져 아래 QA F2 예외가 꺼지고, "prod-web 포트그룹 패킷 드롭 있어?" 가 "포트그룹에는 드롭 지표가 없다" 대신 같은
        # 이름의 VM 값으로 답했다(리뷰 636-1).
        # No narrowing when a candidate of the kind the sentence names carries the name exactly: narrowing removed the
        # non-performance candidate (portgroup prod-web), which switched off the QA F2 exception below, and "prod-web
        # 포트그룹 패킷 드롭 있어?" answered with the same-named VM's counts instead of "a portgroup has no drop metric"
        # (review 636-1).
        if named_only and not any((c.get("kind") or "") == asked_kind and (c.get("name") or "") == name
                                  for c in candidates):
            # 성능 종류만: NSX transport node 와 vSAN 디스크도 호스트 이름을 달고 있다 -- 그것만 남기면 "찾지 못함" 이
            # "TransportNode 종류라 비교하지 않음" 으로 바뀐다.
            # Performance kinds only: the NSX transport node and the vSAN disks carry the host's name too, and
            # narrowing to them alone would trade "not found" for "no metric set for kind TransportNode".
            fitting = [c for c in candidates if (c.get("kind") or "") in PERF_KINDS
                       and slowdown.name_fits(name, str(c.get("name") or ""))]
            candidates = fitting or candidates
        # 성능 지표가 없는 종류 힌트는 버린다: "esx09 네트워크 문제로 느려진 것 같아" 의 "네트워크" 가 포트그룹
        # 종류가 되어, 이름에 esx09 가 든 포트그룹이 호스트보다 먼저 뽑히고 not_found 가 나갔다(159 11-02 리허설).
        # A kind hint outside PERF_KINDS is dropped: "네트워크" in a slowdown sentence became the portgroup
        # kind and a portgroup named after esx09 outranked the host, so not_found went out (159 rehearsal, 11-02).
        # 다만 그 종류에 이름이 정확히 맞는 후보가 있으면(포트그룹 prod-web 과 VM prod-web-01, QA F2) 힌트는 맞는 것이다.
        # Unless a candidate of that kind matches the name exactly (portgroup prod-web beside VM prod-web-01, QA F2).
        if asked_kind not in PERF_KINDS and not any(
                (c.get("kind") or "") == asked_kind and (c.get("name") or "") == name for c in candidates):
            asked_kind = None

        def score(c):
            # 낮을수록 우선. (질문의 종류와 다름, 성능 없는 종류, 이름정확도, 종류우선순위, VMWARE여부)
            kind = c.get("kind") or ""
            adapter = (c.get("adapter") or "").upper()
            cname = (c.get("name") or "")
            try:
                k = PERF_KINDS.index(kind)
            except ValueError:
                k = 99  # 성능 없는 종류(Vsan2Disk, StoragePool 등)는 맨 뒤
            other_kind = 1 if asked_kind and kind != asked_kind else 0
            # 이름 완전일치 우선. FQDN 의 호스트 부분이 같은 것(esx1 -> esx1.rainbow.lab)도 완전일치로 본다 -- 아니면
            # esx10.rainbow.lab 과 같은 순위가 되어 먼저 뽑히고, 뒤의 name_fits 가 그것을 걸러 "esx1 0개" 가 나갔다
            # (관리자 재QA #430, 11-10: 있는 호스트를 없다고 답함).
            # Exact name first; the FQDN's host label counts as exact (esx1 -> esx1.rainbow.lab). Otherwise esx10 tied
            # with it, was picked first, and name_fits then rejected it: "esx1" was reported missing (admin re-QA #430).
            low = cname.lower()
            exact = 0 if (cname == name or low == name.lower() or low.startswith(name.lower() + ".")) else 1
            vmware = 0 if adapter == "VMWARE" else 1  # VMWARE 어댑터 우선
            # 마지막은 이름·종류: 동점이면 Operations 가 준 순서로 갈려 not_found 의 closest 가 순서마다 달랐다(리뷰 650 하네스, 142문).
            # Name and kind last: ties fell to the order Operations listed them, so not_found's closest changed with it.
            return (other_kind, 1 if k == 99 else 0, exact, k, vmware, low, kind)

        best = min(candidates, key=score)
        # 성능 지표가 있는 종류가 하나도 없고 이름도 정확히 같지 않으면, 이름 일부가
        # 겹친 엉뚱한 객체다. "Prod" 가 "Product Licensing"(Licensing) 으로 잡혀 빈 값이
        # 정상 답처럼 나갔다(2026-10-12) -- 조용히 틀리지 않게 찾지 못했다고 답한다.
        if score(best)[1] == 1 and (best.get("name") or "") != name:
            # 잘린 목록이면 "0개" 가 아니라 읽은 것 안에서다(650-1: vSAN 디스크 210개 뒤의 클러스터를 두고 "0개" 라고 했다).
            # A cut list says "none among those read", not "0" (650-1: a cluster past 210 vSAN disks was called missing).
            m = re.fullmatch(r"(\d+) of (\d+)", str((cut or {}).get("showing") or ""))
            none = (f"읽은 후보 {m.group(1)}개(전체 {m.group(2)}개) 안에는 '{name}' 이름의 VM·호스트·데이터스토어·클러스터 없음"
                    if m else f"읽은 후보 일부(목록이 잘림) 안에는 '{name}' 이름의 VM·호스트·데이터스토어·클러스터 없음"
                    if cut else f"'{name}' 이름의 VM·호스트·데이터스토어·클러스터 0개")
            return {"error": "not_found",
                    "detail": (f"{none}. 이름이 "
                               f"겹친 다른 객체(other matches): "
                               + ", ".join(f"{c.get('name')}({c.get('kind')})"
                                           for c in sorted(candidates, key=lambda c: (str(c.get("name") or ""),
                                                                                      str(c.get("kind") or "")))[:3])),
                    "next_step": "정확한 대상 이름을 물어봐 달라고 안내."}
        rid = best.get("id") or best.get("identifier")
        if not rid:
            return {"error": "not_found",
                    "detail": f"'{name}' 의 식별자를 찾지 못했습니다.",
                    "next_step": "이름을 확인해 주세요."}
        picked = {"id": rid, "kind": best.get("kind"), "name": best.get("name") or name}
        # The lookup was cut (and, with a stated kind, the narrowed re-read too): a caller that refuses a pick whose name
        # is not the asked one must not then say the name is nowhere -- it was among the rows not read (#638 plan A).
        if cut:
            picked["lookup_cut"] = cut
        # 친 조각으로 시작하는 후보가 하나뿐이라 그 객체로 답한다 -- 호출부는 이름 검사(slowdown.named)를 이것으로 넘기고 첫 줄에
        # 밝힌다(slowdown.kind_note -> namepick.start_note).
        # The one candidate starting with what was typed answers: callers pass the name check on this (slowdown.named)
        # and say so on line one (slowdown.kind_note -> namepick.start_note).
        if start_of:
            picked["start_of"] = start_of
        # 문장이 VM·호스트라고 말했는데 그 종류에 그 이름이 없어 다른 종류를 골랐다 -- 호출부가 답 첫 줄에 밝힌다
        # (slowdown.kind_note, 리뷰 636-2). "VMkernel" 안의 "vm" 은 말한 것이 아니다(_stated_kind).
        # The sentence said VM / host and no object of that kind has the name, so another kind was picked: the caller
        # says so on line one (slowdown.kind_note, review 636-2). The "vm" inside "VMkernel" is not a stated kind.
        # 힌트(asked_kind)와 따로 본다: "esx08 VM … 네트워크 문제인 것 같아" 의 힌트는 더 긴 낱말 "네트워크" 가 가져가 버려진다.
        # "없다" 는 말은 후보에서 직접 확인한다 -- 순위가 아니라 그 종류에 그 이름이 정말 없을 때만.
        # Read apart from the hint: in "esx08 VM … 네트워크 문제인 것 같아" the longer word "네트워크" takes the hint and is
        # dropped. "None of that kind" is checked against the candidates themselves, not inferred from the ranking.
        if stated and picked["kind"] != stated and not any(
                (c.get("kind") or "") == stated and slowdown.name_fits(name, str(c.get("name") or "")) for c in found):
            picked["stated_kind"] = stated
            if cut:
                picked["candidates_cut"] = cut
        return picked

    _STATED_KINDS = ("VirtualMachine", "HostSystem")

    def _kind_reroutes(self, text: str, bare: str, kind: str) -> bool:
        """되묻기 칩(namepick.chip)의 종류 낱말이 문장을 다른 경로로 보낼 수 있는가. 둘이다:
        (1) 낱말을 넣으면 주제 게이트(unsupported_topic)의 판정이 바뀐다 -- "web01-clone VM …" 의 "clone VM" 이 VM 복제 안내가 됐다.
        (2) VM 이 아닌 종류 낱말 + 느려짐·히트맵·패킷 드롭이 아닌 문장(지표 문장) -- 그 셋은 _shared_routes 맨 앞에서 받아 낱말이 길을
            바꾸지 않지만, 지표 문장의 "호스트·클러스터 … CPU 사용률" 은 #347 의 사용률 표로, "데이터스토어 … 지연" 은 데이터스토어 순위로 갔다.
        Whether an ask-back chip's kind word may send the sentence elsewhere: (1) the word changes the topic gate's verdict
        ("clone VM" in "web01-clone VM …" became the VM-clone notice), or (2) a non-VM kind word on a sentence that is not a
        slowdown, heatmap or packet-drop one -- those three are taken first in _shared_routes, but on a metric sentence
        "호스트·클러스터 … CPU 사용률" went to the #347 usage table and "데이터스토어 … 지연" to the datastore ranking."""
        if (unsupported_topic(text) is None) != (unsupported_topic(bare) is None):
            return True
        # 리소스풀·데이터센터 낱말은 그렇게 보내는 경로가 없다(칩 왕복에서 그 객체 하나를 읽었다).
        # Resource-pool and datacenter words have no such path (the round trip read that one object).
        return (kind in ("HostSystem", "ClusterComputeResource", "Datastore")
                and not (heatmap.asks(text) or slowdown.asks(text) or netdrop.asks(text) or vmotion.asks(text)))

    def _without_other_kinds(self, text: str, keep: str) -> str:
        """문장의 성능 종류 낱말 가운데 `keep` 이 아닌 종류의 것을 뺀다(같은 경계 규칙 -- _kind_words 의 표). 되묻기 칩이 다른 종류의
        객체를 낼 때 말한 낱말과 칩의 낱말이 부딪치지 않게(namepick.chip, 리뷰 650-8). 느려짐 문장은 VM·호스트 낱말만 뺀다 -- 그
        문장의 "스토리지·데이터스토어" 는 종류가 아니라 의심하는 층이다(suspect.py).
        Remove the sentence's kind words of a performance kind other than `keep`, under the same edge rule, so an
        ask-back chip offering another kind carries one kind (namepick.chip, review 650-8). A slowdown sentence loses only
        VM / host words: its "스토리지·데이터스토어" is the suspected layer, not a kind (suspect.py)."""
        next(self._kind_words(""), None)               # builds the table on first use
        # the chip masks the name with NUL; slowdown.asks needs a name-like token to say yes
        kinds = self._STATED_KINDS if slowdown.asks((text or "").replace("\x00", "x01")) else namepick.PERF_KINDS
        out = text or ""
        for word, kind, one, many in type(self)._RESOURCE_KIND_MATCH:
            if kind not in kinds or kind == keep:
                continue
            if one is None:
                out = out.replace(word, " ")
            else:
                out = re.compile(many.pattern, re.I).sub(" ", out)
        return re.sub(r"\s+", " ", out).strip()

    def _stated_kind(self, request: str) -> Optional[str]:
        """문장이 낱말로 말한 VM·호스트 종류(없으면 None). _detect_resource_kind 는 가장 긴 낱말 하나만 준다 -- 여기서는 말한 VM·호스트
        낱말을 모두 본다. 영문 종류 낱말은 글자·숫자·줄표·점에 붙지 않고 서 있을 때만(한글 종류 낱말은 그대로, #638 부터 두 판정이 같은 규칙).
        애매하면(복수형 "VMs", 이름 조각 "vm-01") None: 호출부는 그때 아무 말도 덧붙이지 않는다.
        데이터스토어·클러스터 낱말은 보지 않는다 -- 느려짐 문장에서는 의심하는 층·범위다("스토리지 지연 같아").
        The VM / host kind the sentence states as a word, else None. _detect_resource_kind gives only the longest
        word; here every VM / host word said is read. An English kind word counts only standing free of letters,
        digits, hyphens and dots (a Korean kind word as it is; since #638 both use the same rule). In doubt
        (plural "VMs", a name piece "vm-01") None, and the caller then adds nothing. Datastore / cluster words are
        not read: in a slowdown sentence they are the suspected layer or scope."""
        # 판정은 _detect_resource_kind 와 같은 _kind_words 다(복수형만 빼고) -- 두 사본이 어긋나지 않게.
        # The same matcher as _detect_resource_kind (minus plurals), so the two cannot drift apart.
        said = {kind for kind in self._kind_words((request or "").lower(), plural=False)
                if kind in self._STATED_KINDS}
        # 둘 다 말했으면("esx08 호스트의 VM 들") 어느 쪽을 물었는지 모른다. / Both said: which one was asked is unknown.
        return said.pop() if len(said) == 1 else None

    async def _metric_core(self, request: str, name: str, stat_key: str,
                           budget, state: Optional[Dict[str, Any]] = None):
        """특정 대상의 지표 시계열을 가져와 요약한다.

        흐름: name 으로 리소스를 찾아 resourceId 를 얻고, 그 id 로
        /resources/{id}/stats 를 statKey·기간과 함께 호출한 뒤,
        summarize_timeseries 로 한 줄 요약(avg/min/max/추세)한다. "지난
        24시간 esx08 CPU 사용률 추이" 같은 질문을 한 번의 호출로 답한다.

        Returns:
            요약된 invoke_api 결과. 대상을 못 찾으면 not_found 에러.
        """
        import time as _time
        unread = self._unread_time(request, masked_ok=True)     # ops_get_metric 으로 바로 온 질문
        if unread is not None:
            return unread
        mask = (state or {}).get("mask")
        profile = (state or {}).get("profile")
        # 1) name 으로 리소스 찾기 -> resourceId (_perf_resource 에 왜가 적혀 있다 / the why is on _perf_resource).
        # The metric answer takes the slowdown rule (#636 -> #638 plan A): the pick is made among the objects that carry
        # the asked name, and an object whose name only overlaps is not answered for. Without it, "esx08 지난 24시간 CPU
        # 사용률 추이 VMkernel" read "vm" inside "VMkernel" as the VM kind, picked VM esx08-holodeck-911 and sent its
        # numbers out under the head line "esx08 CPU 사용률" -- another object's values under the asked name, with no
        # error to show it (#638). A not_found with the closest name is the honest answer to a name that fits nothing.
        # 되묻기 후보(#638): 데이터스토어에는 CPU·메모리 지표가 없다 -- "esx08-local-ds 데이터스토어 CPU 사용률" 칩은 빈 답으로 끝난다.
        # Ask-back candidates (#638): a datastore has no CPU / memory metric, and such a chip would end in no data.
        # 네트워크 지표도 데이터스토어에는 없다(리뷰 650-8: "… 네트워크 사용량 …" 칩이 데이터스토어로 가 no_data).
        # Nor a network metric (review 650-8: a "… 네트워크 사용량 …" chip for a datastore ended in no_data).
        able = tuple(k for k in namepick.PERF_KINDS
                     if not (k == "Datastore" and str(stat_key or "").split("|")[0] in ("cpu", "mem", "net")))
        picked = await self._perf_resource(name, request, named_only=True, answerable=able,
                                           cap=(budget or self.config.max_response_chars))
        if picked.get("error"):
            return picked
        if not slowdown.named(name, picked):
            # A cut candidate list proves nothing about the rows not read (review 636b-1): say how many were read.
            return slowdown.not_named(name, picked, "VM·호스트·데이터스토어·클러스터")
        # The sentence said VM / host and that kind has no object of the name, so another kind answers: line one says
        # so (slowdown.kind_note, the same line slowdown, heatmap and packet drops give). The body is fitted to a cap
        # that much smaller, and _metric_query puts the line on top, above any time-filter label.
        note = slowdown.kind_note(name, picked)
        if note and state is not None:
            state["kind_note"] = note
            budget = (budget or self.config.max_response_chars) - slowdown.note_cost(note)
        if picked.get("start_of") and state is not None:
            state["start_name"] = picked.get("name")
        # The answer text names the object read (esx08.rainbow.lab for "esx08"), as the slowdown, heatmap and drop
        # answers already do; `used.resource` and the chips keep the asked name. With two hosts dup01.a.lab and
        # dup01.b.lab, "dup01 CPU 추이" otherwise gave one of them under the bare "dup01" (#638 3) -- the head line now
        # at least shows which.
        shown = picked.get("name") or name
        rid, picked_kind = picked["id"], picked["kind"]
        stat_key = self._ds_pct_key(self._latency_key_for_kind(stat_key, picked_kind), picked_kind, request)
        # 1-vSAN) 데이터스토어 지연을 물었는데 그 데이터스토어가 vSAN 이면 지연은
        #   부모 "vSAN Cluster(<클러스터>)" 객체에 있다. 데이터스토어로 물으면
        #   "데이터 없음" 이 나갔다(2026-10-07: ks-mgmt-cl01-ds-vsan01 10ms 초과
        #   질문 -- 실제로는 7일 최대 6.61ms, 0회). 부모를 한 번 더 조회해도
        #   tool 호출은 그대로 한 번이다.
        measured_on = None
        # 읽기·쓰기 지연 키(#589)도 같은 길로: "ds-shared01 write latency 추이" 가 새 낱말에 먼저 맞아 이 조건을 건너뛰고
        # 데이터스토어 객체에 물어 "측정값 0개" 가 됐다 -- 이름에 vsan 이 없는 vSAN 데이터스토어의 회귀(독립 QA 593-1).
        # The read/write latency keys (#589) take the same climb: the new words matched first, skipped this test and
        # asked the datastore object itself -- "0 points" for a vSAN datastore without "vsan" in its name (QA 593-1).
        ds_rw = {"datastore|totalReadLatency_average": self._VSAN_READ_LATENCY,
                 "datastore|totalWriteLatency_average": self._VSAN_WRITE_LATENCY}
        if picked_kind == "Datastore" and (stat_key == self._DS_LATENCY or stat_key in ds_rw):
            rel = await self.invoke_api(
                "getRelationship",
                path_params={"id": rid, "relationshipType": "parents"},
                budget=200000)
            vsan = next((p for p in _as_records(rel.get("data"))
                         if p.get("kind") == "VirtualSANDCCluster"
                         and (p.get("id") or p.get("identifier"))), None)
            if vsan is not None:
                low = request.lower()
                if stat_key in ds_rw:
                    stat_key = ds_rw[stat_key]
                elif any(w in low for w in ("읽기", "read")):
                    stat_key = self._VSAN_READ_LATENCY
                elif any(w in low for w in ("쓰기", "write")):
                    stat_key = self._VSAN_WRITE_LATENCY
                else:
                    stat_key = self._VSAN_TOTAL_LATENCY
                rid = vsan.get("id") or vsan.get("identifier")
                picked_kind = vsan.get("kind")
                measured_on = vsan.get("name") or rid
        vsan_note = (f"vSAN 데이터스토어라 지연은 {measured_on} 의 {stat_key} 로 셈. "
                     if measured_on else "")
        # 2) 기간: 파싱되면 그 범위. 기간 없이 "추이" 를 물으면 데이터가 있는 전체(최대 1년,
        #    1일 묶음) -- 24시간으로 잘라 "데이터가 없습니다" 가 나갔다(2026-10-14 사용자:
        #    "24시간 이내라는 말은 없었다, 지금까지의 전체 추이를 보여줘야지"). 그 밖은 24시간.
        # 시간대 조건이 있으면 그 말을 뺀 문장에서 기간을 읽는다("지난 7일 매일 14시~16시" 의 14~16시는
        # 기간이 아니다). 기간이 없으면 7일 -- 하루치 업무 시간은 9개 점뿐이다.
        span = self._parse_time_range(mask[3] if mask else request)
        # "지난주 대비 이번 주": 두 기간을 따로 읽어 합친 기간으로 한 번 받고, 기간마다 한 줄로 놓는다.
        pair = None if (mask or profile) else trend.split_periods(request, self._parse_time_range)
        if pair is not None:
            span = (min(pair[1][0], pair[3][0]), max(pair[1][1], pair[3][1]))
        all_history = False
        if span is None and (mask or profile):
            end = int(_time.time() * 1000)
            span = (end - 7 * 24 * 3600 * 1000, end)
        if span is None:
            end = int(_time.time() * 1000)
            if self._asks_for_a_trend(request):
                span = (end - 365 * 24 * 3600 * 1000, end)
                all_history = True
            else:
                span = (end - 24 * 3600 * 1000, end)
        # 3) stats 조회. op_id 는 getResourceStats(개별 리소스 stats).
        stats_op = self.index.get("get_suite_api_api_resources_id_stats")
        if stats_op is None:
            # op_id 를 못 찾으면 경로로 직접 부른다(raw).
            return {"error": "not_available_yet",
                    "detail": "stats 오퍼레이션을 인덱스에서 찾지 못했습니다."}
        # budget 을 크게 줘서 원본 시계열을 통째로 받는다. 여기서 잘리면
        # summarize_timeseries 가 원본 구조(values -> stat-list -> stat)를
        # 잃어 요약을 못 하고, 잘린 채로 나가 "데이터가 너무 커서 생략됨"이 된다.
        # 요약 후에는 한 줄(avg/min/max)이라 작으므로 상한 걱정이 없다.
        threshold = self._detect_threshold(request)
        rollup = self._rollup_for(request, threshold)
        itype, iq = self._pick_interval(span)
        if (mask or profile) and itype is not None:
            itype, iq = "HOURS", 1  # 시각으로 거르려면 1시간 묶음(6개월이면 4,320점 -- budget 안)
        query = {"statKey": [stat_key], "begin": span[0], "end": span[1]}
        if itype is not None:       # None 이면 5분 원본(차트와 같은 값)
            query.update({"rollUpType": rollup,
                          "intervalType": itype, "intervalQuantifier": iq})
        out = await self.invoke_api(
            stats_op.op_id,
            path_params={"id": rid},
            query=query,
            budget=500000)
        self._keep_asked_key(out.get("data"), stat_key)
        bucket = 3600 * 1000 if itype == "HOURS" else 0
        if profile:
            prof = self._hour_profile(out.get("data"), mask, bucket, stat_key, shown, measured_on, span)
            if prof is not None:
                prof["used"] = {"op_id": stats_op.op_id, "resource": name, "resolved_kind": picked_kind,
                                "statKey": stat_key}
                return prof
        if mask:
            state["kept"], state["total"] = self._mask_series(out.get("data"), mask, bucket)
        if pair is not None:
            return self._compare_reply(out, pair, bucket, stat_key, measured_on or shown, picked_kind,
                                       stats_op.op_id)
        # 4-임계값) "10ms 초과가 몇 번" 같은 질문이면 원본 시계열에서 센다.
        #   요약(평균/최대)만으로는 "몇 번 넘었는지"를 알 수 없으므로, 접기
        #   전에 원본 포인트를 훑는다. 중요한 원칙: 데이터가 없는 것과 "0회"는
        #   다르다. 데이터가 0개면 0회라고 답하지 않고 데이터 없음을 명시한다
        #   (그러지 않으면 "문제 없음"으로 잘못 읽힌다).
        if threshold is not None:
            limit_value, count_over = threshold
            raw = out.get("data")
            series, stamps = [], []
            if isinstance(raw, dict):
                for v in (raw.get("values") or []):
                    sl = v.get("stat-list", {})
                    for s in (sl.get("stat", []) if isinstance(sl, dict) else []):
                        series = [x for x in (s.get("data") or [])
                                  if isinstance(x, (int, float))]
                        stamps = s.get("timestamps") or []
                        break
                    if series:
                        break
            if not series:
                # 무엇을 어디서 찾았는지를 말한다. "다른 기간으로 물어보라" 만
                # 주면 모델이 그대로 옮겨, 사용자는 왜 없는지 알 수 없었다.
                return {"error": "no_data",
                        "detail": (f"'{measured_on or shown}'({picked_kind}) 에서 "
                                   f"'{stat_key}' 이 기간 측정값(points): 0개(no data). "
                                   f"초과 횟수(count): N/A."),
                        "next_step": ("Operations 화면에서 이 대상의 Metrics 에 해당 "
                                      "지표가 있는지 확인해 달라고 안내."),
                        "used": {"resource": name, "statKey": stat_key,
                                 "points": 0}}
            import datetime as _dt
            incl = self._threshold_inclusive(request)
            hits = []
            for i, val in enumerate(series):
                crossed = ((val >= limit_value if incl else val > limit_value) if count_over
                           else (val <= limit_value if incl else val < limit_value))
                if crossed:
                    when = None
                    if i < len(stamps) and isinstance(stamps[i], (int, float)):
                        kst = _dt.datetime.fromtimestamp(
                            stamps[i] / 1000, _dt.timezone.utc) + _dt.timedelta(hours=9)
                        when = kst.strftime("%Y-%m-%d %H:%M KST")
                    hits.append({"time": when, "value": round(val, 2)})
            # 완성된 답(한국어 + 괄호 영어). 재료(data·note)만 줬더니 모델이 문장을 직접
            # 써야 했고, gemma 는 한국어를 옮기다 낱말·결론을 바꿨다(2026-10-12 사용자:
            # "틀린 답은 절대 안 된다"). data 는 두되, 상한을 넘으면 reply 만 남긴다.
            unit = unit_of(stat_key) or ""
            word = self._threshold_words(count_over, incl)[1]
            grain = ("5분 원본(5-min raw)" if itype is None else
                     f"{iq}{'시간' if itype == 'HOURS' else '일' if itype == 'DAYS' else '주'} 구간 "
                     + ("최대" if rollup == "MAX" else "평균"))   # 괄호 영어는 gemma 가 뺐다(2026-10-13 자동 대조 2번)
            # 첫 줄은 짧은 결론, 그 아래 항목/값 표는 늘 붙인다. 한 문장만 줬더니(0회일 때)
            # 표가 사라졌고 gemma 가 "사례는 없습니다" 같은 자기 문장을 앞에 붙였다(2026-10-12).
            head = (f"{shown} {limit_value:g}{unit} {word}: {len(hits)}회(times), "
                    f"기간(period) {self._kst(span[0])[:16]} ~ {self._kst(span[1])[:16]} KST.")
            # 항목/값 표는 두지 않는다(2026-10-20 사용자: "아예 다 안 나오게"). 횟수·기간은 이미 첫 줄에 있고,
            # 지표 키는 싣지 않는다. 빼면 잘못 읽게 되는 것만 첫 줄 끝에 -- 다른 대상에서 쟀으면 그 대상(vSAN),
            # 관측 범위(0회여도 데이터는 있었고 최대가 얼마였는지), 무엇으로 셌는지(5분 원본 / 구간 최대), 하루 경계.
            extra = []
            if measured_on:
                extra.append(f"측정 대상(Measured on) {measured_on}")
            extra.append(f"관측 범위(Range) {min(series):.2f} ~ {max(series):.2f}{unit}")
            extra.append(f"기준(Basis) {grain}")
            if itype == "DAYS":     # 1일 묶음이면 하루가 몇 시부터인지(_DAY_SPAN)
                extra.append(f"{self._DAY_SPAN[0]} {self._DAY_SPAN[1]}")
            head = f"{head} {' · '.join(extra)}"
            rows = [{"시각(Time, KST)": h["time"] or "-", f"값(Value{', ' + unit if unit else ''})": h["value"]}
                    for h in hits]

            def threshold_reply(k):
                text = _md_safe(head)
                if hits and k:
                    text += "\n\n" + self._reply_with_table(f"{word} 시각(Occurrences):", rows[:k])
                if k < len(hits):
                    text += f"\n\n표시(shown) {k}/{len(hits)}."
                return text
            k = min(len(rows), 20)
            cap = budget or self.config.max_response_chars
            while k > 0 and len(threshold_reply(k)) > cap - 250:
                k -= 1
            result = {
                "status": "ok", "ok": True,
                "reply": threshold_reply(k),
                "data": {
                    "threshold": limit_value,
                    "direction": "초과" if count_over else "미만",
                    "count": len(hits),
                    "points_checked": len(series),
                    "rollUpType": rollup if itype is not None else None,
                    "interval": f"{iq} {itype}" if itype is not None else "5분 원본",
                    "observed_min": round(min(series), 2),
                    "observed_max": round(max(series), 2),
                    "occurrences": hits[:20],
                },
                "note": (vsan_note
                         + (f"5분 원본 {len(series)}개 중 " if itype is None else
                          f"{iq}{'시간' if itype == 'HOURS' else '일' if itype == 'DAYS' else '주'} "
                          f"구간 {len(series)}개의 {'최대값' if rollup == 'MAX' else '평균'} 중 ")
                         + f"{limit_value} {'초과' if count_over else '미만'} {len(hits)}회. "
                         f"관측 범위 {min(series):.2f}~{max(series):.2f}"
                         + (", occurrences 에 초과 구간의 시각" if hits else "")),
                "used": dict({"op_id": stats_op.op_id, "method": "GET",
                              "path": stats_op.full_path, "resource": name,
                              "resolved_kind": picked_kind, "statKey": stat_key},
                             **({"measured_on": measured_on} if measured_on else {})),
            }
            if wire_len(result) > cap:
                # reply 가 답이다. 같은 내용의 재료(data·note)는 상한을 넘으면 뺀다.
                result.pop("data", None)
                result.pop("note", None)
            return result

        # 4) 시계열 요약 -> 한 줄로 접는다. 요약이 끝나면 truncated 표시는
        #    더 이상 맞지 않으므로 지운다(모델이 "생략됐다"고 오해하지 않게).
        # 전체 기간으로 물었으면 실제 데이터가 시작한 날을 적는다(묶음 시각은 구간 끝 -- 한 칸 뺀다).
        stamps, series = [], []
        raw = out.get("data")
        for v in (raw.get("values") or []) if isinstance(raw, dict) else []:
            for s in ((v.get("stat-list") or {}).get("stat") or []):
                if not series:
                    series = [(t, x) for t, x in zip(s.get("timestamps") or [], s.get("data") or [])
                              if isinstance(t, (int, float)) and isinstance(x, (int, float))]
                    # 시작 날짜도 표에 쓰는 이 묶음에서 읽는다. 같은 키에 묶음이 두 개 오면
                    # (esx08 gpu|power.used_latest: 09-21 부터 실제 값, 09-16 부터 0W) 날짜만
                    # 둘에서 골라 첫 줄 "09-16 ~" 과 표 "09-21 ~" 이 어긋났다(2026-10-16).
                    stamps = [t for t, _ in series]
        if "data" in out:
            summarized = summarize_timeseries(out["data"])
            out["data"] = summarized
            if isinstance(summarized, list) and summarized:
                out.pop("truncated", None)
                out.pop("_truncated", None)
        out.pop("request", None)
        out["used"] = {"op_id": stats_op.op_id, "method": "GET",
                       "path": stats_op.full_path, "resource": name,
                       "resolved_kind": picked_kind}
        if measured_on:
            out["used"]["measured_on"] = measured_on
            out["note"] = vsan_note.strip()
        # 어느 기간으로 셌는지 적는다. 지난주·지난달처럼 달력 기간이 들어오면서
        # 답만 보고는 기간을 검증할 수 없었다.
        out["note"] = ((out.get("note") + " ") if out.get("note") else "") + \
            f"기간 {self._kst(span[0])[:16]}~{self._kst(span[1])[:16]}"
        # 완성된 답(한국어 + 괄호 영어). 기준값 초과 답과 같은 이유.
        rows = out.get("data") if isinstance(out.get("data"), list) else []
        if not (rows and isinstance(rows[0], dict) and "avg" in rows[0]):
            # 조회는 됐는데 값이 0개다. 예전에는 빈 values 를 ok 로 내보내 모델이 "데이터가
            # 없습니다" 한 줄만 썼다(2026-10-14) -- 무엇을 어디서 찾았는지 말한다.
            return {"error": "no_data",
                    "detail": (f"'{measured_on or shown}'({picked_kind}) 의 '{stat_key}' "
                               f"{self._kst(span[0])[:16]} ~ {self._kst(span[1])[:16]} 측정값: 0개."),
                    "suggested_reply": (f"{measured_on or shown}({picked_kind}) "
                                        f"{suggest.metric_word(stat_key)}: Operations 측정값 0개"
                                        f"(no data, {self._kst(span[0])[:10]} ~ {self._kst(span[1])[:10]})."),
                    "used": out.get("used")}
        if rows and isinstance(rows[0], dict) and "avg" in rows[0]:
            unit = unit_of(stat_key) or ""
            r0 = rows[0]
            target = (f"{shown} (측정 대상(measured on): {measured_on})" if measured_on else shown)
            if all_history and stamps:
                step = 24 * 3600 * 1000 if itype == "DAYS" else 0
                first = min(stamps) - step
                # 1일 묶음이면 점 하나가 하루다 -- "31개(points)" 보다 "31일(days)" 가 맞고 읽힌다.
                count = (f"{r0.get('points', '-')}일(days)" if itype == "DAYS"
                         else f"{r0.get('points', '-')}개(points)")
                head = (f"{target} {suggest.metric_word(stat_key)}, 전체 데이터(all data) "
                        f"{self._kst(first)[:10]} ~ {self._kst(span[1])[:16]} KST, {count}, "
                        + ("1일 최대(daily max)." if rollup == "MAX" else "1일 평균(daily avg)."))
                out["note"] = f"전체 데이터 {self._kst(first)[:10]}~{self._kst(span[1])[:16]}"
                # 왜 전체인지 한 줄(#767 O-25): 이 도구의 약속은 "기간이 없으면 지난 24시간" 인데 추이를 물으면 전체(최대 1년)다
                # (2026-10-14 사용자 결정 -- 위 2) 의 주석). 답만 보고는 왜 1년치인지 알 수 없었다.
                # Why all of it, in a line (#767 O-25): the tool promises the last 24 hours when no period is given, yet a
                # trend question gets everything (up to a year; the user's decision of 2026-10-14, see step 2 above).
                # The answer alone did not say why it covered a year.
                head += self._NO_PERIOD_SAID
            else:
                head = (f"{target} {suggest.metric_word(stat_key)}, 기간(period) {self._kst(span[0])[:16]} ~ "
                        f"{self._kst(span[1])[:16]} KST, {r0.get('points', '-')}개(points)"
                        + (", 5분 원본(5-min raw)" if itype is None else "") + ".")
            # 말한 읽는 간격을 그대로 쓰지 못했으면 그렇다고 적는다(#767 O-49). 간격은 기간 길이가 정한다(_pick_interval: 24시간까지
            # 5분 원본, 그 위는 1시간·6시간·1일 묶음 -- 긴 기간의 5분 원본은 수천 점이다). 전에는 "지난 7일 5분 간격" 이 5분짜리
            # 기간으로 읽혔다: 간격을 맞추려고 기간을 줄이지 않는다.
            # An interval that was said and not used is said so (#767 O-49). The span picks the interval (_pick_interval:
            # raw 5-minute samples up to 24 hours, then 1-hour, 6-hour, 1-day buckets; raw samples over a long span are
            # thousands of points). "지난 7일 5분 간격" used to be read as a five-minute period: the period is never
            # shrunk to fit the interval.
            asked_step = None if (mask or profile) else self._asked_interval(request)
            used_ms = (300_000 if itype is None else
                       iq * {"MINUTES": 60_000, "HOURS": 3_600_000, "DAYS": 86_400_000, "WEEKS": 7 * 86_400_000}.get(itype, 0))
            if asked_step is not None and used_ms and asked_step[1] != used_ms:
                used_word = ("5분 원본" if itype is None else
                             f"{iq}{'시간' if itype == 'HOURS' else '일' if itype == 'DAYS' else '주'} 평균"
                             if rollup != "MAX" else f"{iq}{'시간' if itype == 'HOURS' else '일' if itype == 'DAYS' else '주'} 최대")
                head += (f" '{asked_step[0]}' 은(는) 적용하지 않음 -- 이 기간은 {used_word}{'로' if used_word.endswith('대') else '으로'} 읽음"
                         "(interval not applied; the span sets it).")
            if unit == "GB" and self._ASKS_PCT.search(request or "") and not self._ASKS_GB.search(request or ""):
                # "ks-nsx9-edge-01 디스크 사용률" answered 7.67 GB under a heading that said 사용량: the question
                # asked a percentage and the number read as one (159 lab, 2026-11-19). Say which it is.
                head += self._PCT_ASKED_GB_SAID
            table = [{"평균(avg)": r0.get("avg"), "최소(min)": r0.get("min"), "최대(max)": r0.get("max"),
                      "처음(first)": r0.get("first"), "마지막(last)": r0.get("last"),
                      "단위(unit)": unit or "-"}]
            # 전체 추이: 1일 평균만 쓰면 "최대" 가 일평균의 최대라 차트의 순간 최고점보다 낮다
            # (2026-10-14 사용자 선택: 순간 최대도 함께). 같은 기간을 1일 MAX 로 한 번 더 받는다
            # -- tool 호출은 그대로 한 번. 첫 표는 일평균 평균 + 순간 최대(날짜), 주별 표는 평균·순간 최대.
            peaks = []
            if all_history and series:
                if rollup == "MAX":
                    peaks = list(series)
                else:
                    got = await self.invoke_api(stats_op.op_id, path_params={"id": rid},
                                                query=dict(query, rollUpType="MAX"), budget=500000)
                    self._keep_asked_key(got.get("data"), stat_key)
                    pd = got.get("data")
                    for v in (pd.get("values") or []) if isinstance(pd, dict) else []:
                        for s in ((v.get("stat-list") or {}).get("stat") or []):
                            if not peaks:
                                peaks = [(t, x) for t, x in zip(s.get("timestamps") or [], s.get("data") or [])
                                         if isinstance(t, (int, float)) and isinstance(x, (int, float))]
            day = 24 * 3600 * 1000
            if peaks:
                pt, pv = max(peaks, key=lambda p: p[1])
                table = [{"평균(avg)": r0.get("avg"), "순간 최대(peak)": round(pv, 2),
                          "최대인 날(peak day)": self._kst(pt - day)[5:10],
                          "처음(first day)": r0.get("first"), "마지막(last day)": r0.get("last"),
                          "단위(unit)": unit or "-"}]
                # 설명문은 낱말마다 영어 짝을 붙여 짧게. "1일 묶음(1-day): 평균은 일평균, peak 는 5분 값
                # 최대." 를 gemma 가 "1일 每일", "1일 일범위 … 5분 경과 최대" 로 옮겼다(2026-10-16).
                head = head.replace("1일 평균(daily avg).", "1일 평균(daily avg), peak = 5분 최대(5-min max).")
            if itype == "DAYS":     # 1일 묶음이면 하루가 몇 시부터인지(_DAY_SPAN), 요약 표의 마지막 칸
                table[0][self._DAY_SPAN[0]] = self._DAY_SPAN[1]
            out["reply"] = self._reply_with_table(head, table)
            # 기간을 준 추이: 요약 한 줄만으로는 흐름이 없다(2026-10-19 A "지난 24시간 메모리 사용률 추이"
            # 가 288개 점의 평균 한 줄). 12칸 안팎의 구간 표와 스파크라인, 그릴 수 있으면 그래프.
            if not all_history and self._asks_for_a_trend(request) and len(series) >= 4:
                rest = wire_len({k: v for k, v in out.items() if k not in ("reply", "data")})
                # 제목에 대상·지표·기간을, 세로축에 지표 이름과 단위를 적는다(#229).
                # The title carries subject, metric and period; the y axis the metric and its unit.
                period = f"{self._kst(span[0])[5:16]} ~ {self._kst(span[1])[5:16]} KST"
                text = self._trend_reply(head, table, series, span, itype, iq, unit,
                                         f"{measured_on or shown} {suggest.metric_word(stat_key)} 추이 ({period})",
                                         budget, rest, metric=suggest.metric_word(stat_key))
                if text is not None:
                    out["reply"] = text
                    out.pop("data", None)      # 구간 표가 같은 숫자를 싣는다(전체 추이와 같은 이유)
            # 전체 추이는 요약 한 줄로는 흐름이 안 보인다 -- 7일씩 끊은 평균·순간 최대를 붙인다.
            summary = out["reply"]
            weekly_text = ""
            if all_history and len(series) > 7:
                series.sort()
                start0 = series[0][0] - day
                pk = dict(peaks)

                def week_of(t):
                    return int((t - start0 - 1) // (7 * day))
                def blocks(n):
                    """n 주씩 묶은 표(n=1 이 main 의 7일 단위 표 그대로). / The table in blocks of n weeks; n=1 is main's own."""
                    weeks = {}
                    for t, x in series:
                        weeks.setdefault(week_of(t) // n, []).append((t, x))
                    wrows = []
                    for w in sorted(weeks):
                        pts = weeks[w]
                        xs = [x for _, x in pts]
                        # 1일 묶음은 UTC 0시(KST 09시)에 끊긴다 -- 시각을 빼고 날짜만, 주는 시작일+6일
                        # (겹치게 "09-16 ~ 09-23", 마지막 주가 내일 "10-15" 로 나갔다).
                        a = start0 + w * n * 7 * day
                        # 여러 주를 묶은 칸은 그 칸의 마지막 점의 날까지(사이에 빈 날이 있을 수 있다).
                        # A block of several weeks ends on the day of its last point (days may be missing in between).
                        b = min(a + (len(xs) - 1) * day if n == 1 else pts[-1][0] - day, span[1])
                        row = {("주(Week)" if n == 1 else "구간(Period)"): f"{self._kst(a)[5:10]} ~ {self._kst(b)[5:10]}",
                               "평균(avg)": round(sum(xs) / len(xs), 2)}
                        wk_peaks = [pk[t] for t, _ in pts if t in pk]
                        if wk_peaks:
                            row["순간 최대(peak)"] = round(max(wk_peaks), 2)
                        else:
                            row["일평균 최대(max of daily avg)"] = round(max(xs), 2)
                        row["일수(days)"] = len(xs)
                        wrows.append(row)
                    # "주별" 은 영어 짝이 있어도 gemma 가 두 번 다 "주례" 로 옮겼다(2026-10-16
                    # "esx08 GPU 전력 추이") -- 숫자와 흔한 낱말로 쓴다. 실제로도 7일씩 끊는다.
                    title = "7일 단위(weekly):" if n == 1 else f"{7 * n}일 단위(every {7 * n} days):"
                    return self._reply_with_table(title, wrows).strip()
                weekly_text = blocks(1)
                out["reply"] = summary + "\n\n" + weekly_text
            # 기간 없이 "추이 그래프 그려줘" 를 물으면 전체 이력이라 표만 나갔고, 모델이 그 표로 막대그래프를 제멋대로 그렸다
            # (159 2026-11-05: 제목 『 』 없음, 세로축 이름이 눈금과 겹침, 읽는 법 없음). 그리라는 말이 있을 때만 같은 선그래프를 그린다.
            # 순서는 기간을 말한 추이와 같다: 요약 표 -> 그래프 -> 읽는 법 -> (7일 단위 표).
            if all_history and stamps and self._asks_for_a_chart(request) and len(series) >= 4:
                step_ms = 24 * 3600 * 1000 if itype == "DAYS" else 0
                hist = (min(stamps) - step_ms, span[1])
                rest = wire_len({k: v for k, v in out.items() if k not in ("reply", "data")})
                cap = (budget or self.config.max_response_chars) - rest - 20
                title = (f"{measured_on or shown} {suggest.metric_word(stat_key)} 추이 "
                         f"({self._kst(hist[0])[5:10]} ~ {self._kst(hist[1])[5:16]} KST)")
                for pic in self._history_pics(series, hist, itype, iq, unit, title, suggest.metric_word(stat_key)):
                    framed = trend.above(pic)
                    full = (summary + "\n\n" + (trend.below(framed) + "\n\n" + weekly_text if weekly_text else framed))
                    if wire_len({"reply": full}) <= cap:
                        out["reply"] = full
                        break
            # 전체 추이는 reply(첫 줄 + 표 두 개)에 숫자가 다 있어 data 는 같은 내용이다. 상한
            # 안이라도 뺀다 -- 1,314자 답을 bvx-merged(지시문 1만 자, tool 11개)는 빈 답으로
            # 끝냈고, dev-b-agent 는 "평균"→"폽표", "묶음"→"每일" 로 옮겼다(2026-10-16).
            if all_history or wire_len(out) > (budget or self.config.max_response_chars):
                out.pop("data", None)      # reply 가 답이다(같은 내용의 재료는 뺀다)
            # 전체 이력 답에는 상한 사다리가 없었다: 1년이면 7일 단위 표가 53행이라 배포 상한 1,500 을 늘 넘었고(랩의 24행도
            # 1,600자, "esx08 메모리 사용률 2주 추이"·"esx08 CPU 히트맵 말고 추이"), 그래프를 그리라는 말이 있어도 표가 자리를 다 써
            # 그래프가 빠졌다(#767 O-49). 넘을 때만: 표를 14·28·91일 단위로 묶고(전체 기간은 그대로 덮는다 -- 오래된 주를 버리지
            # 않는다), 그래도 넘으면 표를 빼고 그렇다고 한 줄. 그래프를 물었으면 단마다 그래프가 먼저다(기간을 말한 추이와 같은 순서).
            # 상한 안의 답은 글자까지 그대로다.
            # The whole-history answer had no cap ladder: a year is 53 weekly rows, always over the deployed cap of 1,500
            # (the lab's 24 rows were 1,600 already), and a chart that was asked for lost its room to the table (#767
            # O-49). Only when over: the table in blocks of 14, 28, 91 days (the whole history stays covered; no old week
            # is dropped), then no table and a line saying so. An asked chart goes first on every rung, as in the ranged
            # trend. An answer under the cap is byte for byte what it was.
            top = budget or self.config.max_response_chars
            if all_history and weekly_text and wire_len(out) > top:
                room = top - wire_len({k: v for k, v in out.items() if k != "reply"}) - 20
                pics = []
                if stamps and self._asks_for_a_chart(request) and len(series) >= 4:
                    step_ms = 24 * 3600 * 1000 if itype == "DAYS" else 0
                    hist = (min(stamps) - step_ms, span[1])
                    title = (f"{measured_on or shown} {suggest.metric_word(stat_key)} 추이 "
                             f"({self._kst(hist[0])[5:10]} ~ {self._kst(hist[1])[5:16]} KST)")
                    pics = [trend.above(pic) for pic in
                            self._history_pics(series, hist, itype, iq, unit, title, suggest.metric_word(stat_key))]
                tables = [blocks(n) for n in self._HISTORY_BLOCKS]
                dropped = self._HISTORY_TABLE_DROPPED
                tries = ([summary + "\n\n" + trend.below(pic) + "\n\n" + t for t in tables for pic in pics]
                         + [summary + "\n\n" + pic for pic in pics]
                         + [summary + "\n\n" + t for t in tables]
                         + [summary + "\n\n" + dropped])
                for text in tries:
                    out["reply"] = text
                    if wire_len({"reply": text}) <= room:
                        break
                if wire_len(out) > top:
                    # 머리줄과 요약 표만으로도 넘는 좁은 상한: 기간은 머리줄에 있으니 같은 말의 note 를 뺀다.
                    # A cap the head and the summary alone exceed: the period is on the head line, so the note saying it goes.
                    out.pop("note", None)
                if wire_len(out) > top:
                    # 그래도 넘으면 "읽은 기간이 없어 …" 줄을 뺀다 -- 표를 뺐다는 줄이 기간을 붙이라고 이미 말한다.
                    # Still over: the "no period read" line goes; the line about the dropped table already says to add a period.
                    out["reply"] = out["reply"].replace(self._NO_PERIOD_SAID, "", 1)
        return out

    # "기간을 말하지 않아" 라고 쓰지 않는다: "2주 추이" 처럼 말했는데 읽지 못한 기간도 이 길로 온다.
    # Not "no period was said": a period that was said and not read ("2주 추이") comes this way too.
    _NO_PERIOD_SAID = " 읽은 기간이 없어 전체(최대 1년)를 봄 -- '지난 7일'·'지난 2주' 처럼 말하면 그 기간."
    # 전체 이력 표를 묶는 단(주 수): 14일 · 28일 · 91일. / The blocks the whole-history table is folded into, in weeks.
    _HISTORY_BLOCKS = (2, 4, 13)
    _HISTORY_TABLE_DROPPED = "7일 단위 표는 응답 상한 때문에 뺌(table left out, over the response cap) -- 기간을 붙여 물으면 구간별 표가 나옵니다."

    @staticmethod
    def _period_basis(request: str) -> str:
        """기간 말을 어떻게 읽었는지(날짜 앞에 붙일 짧은 설명). 달력·뜻이 갈리는 말만, 나머지는 "".

        "이번 주 가장 자주 발생한 경보" 의 첫 줄이 "10-19 00:00 ~ 10-20 13:38 KST" 뿐이라 하루치가
        "이번 주" 로 맞는지 알 수 없었다 -- 화요일이라 월요일 0시부터가 맞다(2026-10-20 사용자:
        "기간을 어떻게 정했는지는 보여줘야지"). "지난주 수요일" 처럼 요일이 붙으면 그 날짜가 곧 설명이라 뺀다.
        """
        low = request.lower()
        if re.search(r"[월화수목금토일]요일", low):
            return ""
        for pat, text in ((r"(지난|저번)\s*주(?![일말])|last week", "지난주(last 7 days)"),
                          (r"이번\s*주(?!말)|금주|this week", "이번 주(last 7 days)"),
                          (r"(지난|저번)\s*달|전월|last month", "지난달(last month, 1일~말일)"),
                          (r"이번\s*달|금월|this month", "이번 달(this month, 1일부터)")):
            if re.search(pat, low):
                return text
        return ""

    # 기간을 뜻하는 말. "최근"·"요즘" 처럼 단위 없는 말은 넣지 않는다 -- 기본
    # 기간(현재값·24시간·7일)이 그 뜻에 가깝고, note 에 어느 기간인지 적힌다.
    _TIME_HINT = re.compile(
        r"\d+\s*(?:분|시간|일|주|개월|달|년)\s*(?:전|간|동안|이상|이내|넘게|째|내내|사이)"
        r"|(?:지난|저번|이번)\s*\d*\s*(?:분|시간|주|달|개월|해)"
        r"|요일|주말|평일|새벽|야간|업무\s*시간|근무\s*시간|분기|상반기|하반기")

    def _unread_time(self, request: str, masked_ok: bool = False, name: str = "") -> Optional[Dict[str, Any]]:
        """기간 표현이 있는데 _parse_time_range 가 못 읽었으면 그 사실을 답으로.

        예전에는 못 읽은 기간을 버리고 기본값으로 계산했다. "지난달 상위 5개" 가
        지금 이 순간 값으로 나갔고, 답만 보면 지난달 답처럼 읽혔다(2026-10-08).

        masked_ok: 시간대 조건("업무 시간", "주말", "야간", "매일 14시~16시")을 적용하는 경로(대상 하나의
        지표)에서 부를 때 True. 그 밖의 경로는 시간대를 거르지 않으므로 못 읽은 것으로 답한다.
        """
        # 히트맵의 "요일별" 은 축이지 기간이 아니다(#590). 히트맵 경로가 받는 문장에서만 뺀다(대상 이름이 있어야 한다).
        # "요일별" in a heatmap question names an axis, not a period (#590) -- only where the heatmap route takes it.
        request = heatmap.without_axis_words(request, name)
        # 읽는 간격("5분 간격")은 기간 말이 아니다 -- 기간 낱말 판정(_TIME_HINT 의 "N분 간")이 그것을 못 읽은 기간으로 보지 않게.
        # A sampling interval is no period phrase: kept out of the hint test, whose "N분 간" would call it an unread period.
        request = self._without_interval(request)
        low = request.lower()
        off = self._off_calendar(request)
        if off is not None and heatmap.asks(request, name):
            # 히트맵은 기간을 스스로 읽고(1주·2주·한 달) 그 밖의 기간에는 기간 칩 셋으로 되묻는다 -- 여기서 막으면 그 칩이 없어진다.
            # The heatmap reads its own periods and asks back with its three period chips: refused here, the chips are lost.
            return None
        if off is not None:
            return self._cannot_answer(
                f"period {off!r} starts before 1970 or does not fit a date; refusing to fall back to a default period.",
                f"'{off}' 부분을 지난 7일, 지난주, 지난달, 9월 21일, "
                f"어제 오후 6시부터 오늘 오전 8시까지 같은 형식으로 바꿔 다시 물어봐 주세요.")
        mask = self._time_mask(request)
        if mask is not None:
            if masked_ok:
                rest = mask[3]
                m = self._TIME_HINT.search(rest.lower())
                if m is None or self._parse_time_range(rest) is not None:
                    return None
            elif self._parse_time_range(request) is not None:
                return None     # "어제 새벽 알림", "주말 동안 경보": 기간으로 읽힌다
            else:
                return self._time_of_day_refusal(mask, request)
        m = self._TIME_HINT.search(low)
        if m is None or self._parse_time_range(request) is not None:
            return None
        return self._cannot_answer(
            f"time phrase {m.group(0)!r} was not understood; refusing to fall back "
            f"to a default period.",
            # 모델이 옮길 문장이라 부정을 쓰지 않는다(_cannot_answer 참고).
            f"'{m.group(0)}' 부분을 지난 7일, 지난주, 지난달, 9월 21일, "
            f"어제 오후 6시부터 오늘 오전 8시까지 같은 형식으로 바꿔 다시 물어봐 주세요.")

    # 시간대 조건("업무 시간", "주말", "야간", "매일 14시~16시")과 시각별 평균은 timeofday.py 에 있다
    # (2026-10-19 옮김). _metric_query·기간 안내·테스트가 이 이름들을 부르므로 얇은 위임으로 남긴다.
    _WEEKDAYS = timeofday.WEEKDAYS
    _HOUR_RANGE = timeofday.HOUR_RANGE
    _DAILY = timeofday.DAILY
    _RELATIVE_SPAN = timeofday.RELATIVE_SPAN
    _PROFILE = timeofday.PROFILE

    def _time_mask(self, request: str):
        return timeofday.time_mask(request)

    def _time_of_day_refusal(self, mask, request: str = "") -> Dict[str, Any]:
        # One wording for every route that cannot filter by time of day (overall.answer too, A re-review #41),
        # so the model relays the same guidance whichever tool it picked.
        # No "no route" prefix: the question is understood and the notice names where it applies. With the prefix
        # and only a one-object example, the agent told the user an overall trend is unsupported (2026-10-22 159).
        example = "'esx08 업무 시간 CPU 사용률 지난 7일'"
        plain = timeofday.without_time_of_day(request) if request else ""
        # Offer it only if that exact sentence would be answered (no mask left, period readable, overall route).
        if (plain and self._time_mask(plain) is None and overall.asks(self, plain)
                and self._unread_time(plain) is None):
            # The overall trend itself is answerable; offer the user's sentence minus the time-of-day.
            return self._cannot_answer(
                f"time-of-day filter {mask[0]!r} is applied only to one object's metric; "
                f"the overall trend without it is answerable: {plain!r}.",
                f"시간대 조건({mask[0]})은 대상 하나의 지표에 적용합니다(예: {example}). "
                f"시간대 조건 없이 전체 사용률 추이는 바로 볼 수 있습니다: '{plain}' 처럼 물어봐 주세요.",
                prefix=False)
        return self._cannot_answer(
            f"time-of-day filter {mask[0]!r} is applied only to one object's metric.",
            f"시간대 조건({mask[0]})은 대상 하나의 지표 질문에서 적용합니다. "
            f"{example} 처럼 대상 이름과 지표를 함께 물어봐 주세요.",
            prefix=False)

    def _asks_hour_profile(self, request: str) -> bool:
        return timeofday.asks_hour_profile(request)

    def _trend_reply(self, head, table, series, span, itype, iq, unit, title, budget, rest: int = 0,
                     metric: str = "") -> Optional[str]:
        """요약 표 + 구간 표(12칸 안팎) + 스파크라인 + (켜져 있으면) mermaid 그래프. 상한을 넘으면 그래프부터 뺀다.
        기간 안의 점으로 구간이 두 칸도 안 나오면 None(요약 표만 둔다)."""
        bucket_ms = 0 if itype is None else iq * (3600 * 1000 if itype == "HOURS" else 86_400_000)
        step, rows = trend.buckets(sorted(series), span, bucket_ms)
        if len(rows) < 2:
            return None
        line = trend.sparkline([r["avg"] for r in rows])
        top = self._reply_with_table(head.rstrip(".") + f". 흐름(trend) {line}", table)
        by_interval = self._reply_with_table("구간별(by interval):",
                                             trend.table_rows(step, rows, unit, span[1] - span[0])).strip()
        text = top + "\n\n" + by_interval
        cap = (budget or self.config.max_response_chars) - rest - 20  # used·note 자리. next 는 남는 자리에만
        span_ms = span[1] - span[0]
        mode = self.config.trend_chart == "mermaid"
        chart = trend.mermaid(title, step, rows, unit, span_ms, metric) if mode else ""
        # 전체 init 줄이 안 들어가면 짧은 줄(눈금 글자·여백 설정을 뺀 것)로 한 번 더 -- 그래프도 표도 없는 것보다
        # 모양이 조금 거친 그래프가 낫다. The lean init line is tried before the chart is given up.
        lean = trend.mermaid(title, step, rows, unit, span_ms, metric, lean=True) if mode else ""
        # 상한은 wire_len(들여쓴 JSON, 줄바꿈 이스케이프 포함)으로 잰다 -- len(text) 로 재서 1,500 을 넘었다(QA H3).
        # 그래프 밑 한 줄(읽는 법)은 그림 꾸밈(전체 init 줄)보다 먼저 지킨다: 전체+설명 -> 짧은 그림+설명 ->
        # 전체 -> 짧은 그림. The caption is kept before the chart's decoration is.
        note = trend.caption(step, metric, unit) if chart else ""
        pics = [p for p in ((chart, note), (lean, note), (chart, ""), (lean, "")) if p[0]]
        pics = [pic + ("\n" + line if line else "") for pic, line in pics]
        # 순서: 요약 표 -> 그래프 -> 읽는 법 -> 구간별 표 (환경 전체 추이 overall._one 과 같다. 2026-11-04 사용자:
        # 구간별 표는 그래프 밑에). Order is summary, chart, caption, then the by-interval table -- same as overall.
        # 그래프 위·아래에 빈 줄 한 줄씩(trend.SPACER). 아래 빈 줄은 구간별 표가 이어질 때만. 2026-11-04 사용자.
        for pic in pics:
            full = top + "\n\n" + trend.below(trend.above(pic)) + "\n\n" + by_interval
            if wire_len({"reply": full}) <= cap:
                return full
        if chart:
            # 그래프가 추이의 답이다(2026-10-19 사용자: 그래프가 best) -- 둘 다 안 들어가면 구간 표 대신 그래프.
            # 1,500 상한에서 13칸 표와 그래프가 함께 들어가지 않아 그래프가 빠졌다(159).
            for pic in pics:
                alone = (self._reply_with_table(head.rstrip(".") + f". 흐름(trend) {line}", table)
                         + "\n\n" + trend.above(pic))
                if wire_len({"reply": alone}) <= cap:
                    return alone
        while wire_len({"reply": text}) > cap and len(rows) > 2:
            rows = rows[1:]                                              # 오래된 구간부터 뺀다
            text = self._reply_with_table(head.rstrip(".") + f". 흐름(trend) {line}", table)
            text += "\n\n" + self._reply_with_table(f"구간별(by interval, 최근 {len(rows)}칸):",
                                                     trend.table_rows(step, rows, unit, span_ms)).strip()
        return text

    @staticmethod
    def _span_words(ms: int) -> str:
        h = ms / 3_600_000
        return f"{h / 24:.0f}일" if h >= 36 else f"{h:.0f}시간"

    def _compare_reply(self, out, pair, bucket_ms, stat_key, target, kind, op_id) -> Dict[str, Any]:
        """두 기간을 두 줄로, 셋째 줄에 차이. 한 기간이라도 값이 없으면 그렇다고 적는다."""
        series = []
        raw = out.get("data")
        for v in (raw.get("values") or []) if isinstance(raw, dict) else []:
            for st in ((v.get("stat-list") or {}).get("stat") or []):
                series = [(t, x) for t, x in zip(st.get("timestamps") or [], st.get("data") or [])
                          if isinstance(t, (int, float)) and isinstance(x, (int, float))]
                break
            if series:
                break
        unit = unit_of(stat_key) or ""
        a_word, a_span, b_word, b_span = pair
        rows, got = [], []
        for word, sp in ((a_word, a_span), (b_word, b_span)):
            st = trend.stats_of(series, sp, bucket_ms)
            got.append(st)
            label = f"{self._kst(sp[0])[:16]} ~ {self._kst(sp[1])[:16]}"
            rows.append({"기간(Period, KST)": label,
                         f"평균(avg{', ' + unit if unit else ''})": round(st["avg"], 2) if st else "-",
                         "최대(max)": round(st["max"], 2) if st else "-",
                         "최소(min)": round(st["min"], 2) if st else "-",
                         "점(points)": st["n"] if st else 0})
        la, lb = a_span[1] - a_span[0], b_span[1] - b_span[0]
        uneven = (f" 두 기간 길이가 다름({self._span_words(la)} 대 {self._span_words(lb)}) -- 평균으로 비교."
                  if max(la, lb) > 1.2 * min(la, lb) else "")
        if got[0] and got[1]:
            d = got[1]["avg"] - got[0]["avg"]
            rows.append({"기간(Period, KST)": "차이(change, 뒤 - 앞)",
                         f"평균(avg{', ' + unit if unit else ''})": f"{d:+.2f}",
                         "최대(max)": f"{got[1]['max'] - got[0]['max']:+.2f}",
                         "최소(min)": f"{got[1]['min'] - got[0]['min']:+.2f}", "점(points)": "-"})
            head = (f"{target} {suggest.metric_word(stat_key)} 기간 비교(comparison): 평균 "
                    f"{got[0]['avg']:.2f}{unit} → {got[1]['avg']:.2f}{unit} ({d:+.2f}{'%p' if unit == '%' else unit})."
                    + uneven)
        elif not got[0] and not got[1]:
            head = f"{target} {suggest.metric_word(stat_key)} 기간 비교(comparison): 두 기간 모두 측정값 0개(no data)."
        else:
            head = (f"{target} {suggest.metric_word(stat_key)} 기간 비교(comparison): "
                    "한쪽 기간의 측정값 0개(no data) -- 아래 표의 점(points) 0 인 줄.")
        return {"status": "ok", "ok": True, "reply": self._reply_with_table(head, rows),
                "used": {"op_id": op_id, "resource": target, "resolved_kind": kind, "statKey": stat_key}}

    def _hour_profile(self, payload, mask, bucket_ms: int, stat_key: str, name: str, measured_on, span):
        return timeofday.hour_profile(self, payload, mask, bucket_ms, stat_key, name, measured_on, span)

    @staticmethod
    def _mask_series(payload, mask, bucket_ms: int):
        return timeofday.mask_series(payload, mask, bucket_ms)

    def _parse_time_range(self, request: str, now_ms: Optional[int] = None):
        """`_read_time_range` 가 읽은 기간, 단 수로 말한 기간이 달력 밖이면(`_off_calendar`) None(못 읽음).

        "db-01 지난 99999999일 CPU 사용률 추이" 는 시작이 기원전 27만 년이라 머리줄의 날짜를 만들다 ValueError("year -271764
        is out of range")가, 더 긴 숫자는 int() 에서 ValueError 가 났고 사용자는 파이썬 예외 문구를 답으로 받았다(#658 O-41,
        QA Q696-3). 그런 기간은 None 으로 돌려준다 -- 문 앞의 `_unread_time` 이 "그 부분을 … 형식으로 바꿔 다시" 로 답하고,
        그 문을 거치지 않는 호출부도 예외 대신 "기간 없음" 을 받는다. 날짜 꼴("1969-12-31", 이름 속 "1205-03-12")은 수로 말한
        기간이 아니므로 main 이 읽던 그대로다(리뷰 712 F1).

        What `_read_time_range` read, except that a counted period no calendar holds (`_off_calendar`) is None (unread).
        "지난 99999999일" starts in the year -271764: building the head line's date raised ValueError, longer digit runs
        raised inside int(), and the user got the Python exception text as the answer (#658 O-41). `_unread_time` at the
        door says so; a caller that does not pass that door gets "no period" rather than an exception. Date-shaped text
        ("1969-12-31", the "1205-03-12" inside a name) is no counted period and is read exactly as on main (review 712 F1).
        """
        if self._off_calendar(request, now_ms, counted_only=True) is not None:
            return None
        # 날짜가 담지 못하는 기간은 어떤 꼴로 썼든 None 이다(예외가 아니라) -- 무엇을 못 읽었는지는 `_off_calendar` 가
        # `_undatable_part` 로 말한다. 여기서는 한 번만 읽는다: 읽는 쪽은 긴 숫자 줄에서 제곱 시간이 든다.
        # A period no datetime holds is None, not an exception, whatever shape wrote it; which part was not read is
        # `_off_calendar`'s to say (`_undatable_part`). Read once here: the reader is quadratic in a long digit run.
        try:
            span = self._read_time_range(request, now_ms)
        except (OverflowError, ValueError):
            return None
        if span is not None and not all(isinstance(x, (int, float)) and self._FIRST_MS <= x <= self._LAST_MS
                                        for x in span[:2]):
            return None
        return span

    def _undatable(self, request: str, now_ms: Optional[int] = None) -> bool:
        """읽는 쪽이 이 글을 기간으로 읽되 날짜가 담지 못하는 기간으로 읽는가(또는 읽다가 예외인가).
        Whether the reader takes this text for a period no datetime can hold (or raises while reading it)."""
        try:
            span = self._read_time_range(request, now_ms)
        except (OverflowError, ValueError):
            return True
        return span is not None and not all(isinstance(x, (int, float)) and self._FIRST_MS <= x <= self._LAST_MS
                                            for x in span[:2])

    def _undatable_part(self, request: str, now_ms: Optional[int] = None) -> Optional[str]:
        """날짜가 담지 못하는 기간으로 읽히는 대목(없으면 None) -- `_off_calendar` 의 후보 꼴이 건너뛰는 것들.

        `_PERIOD_COUNT` 는 낱말로 선 ASCII 수만 본다(이름 때문에 일부러). 읽는 쪽은 그 밖의 꼴도 기간으로 읽는다: 점·하이픈에
        붙은 수("0.999…9분 간격" -- OverflowError 가 도구를 빠져나갔다, #767 O-41), 전각 숫자("지난 ９９９９９９９일"), 날짜 꼴
        ("0001-01-01" -- KST 로 옮기면 1년 앞). 그런 기간을 None 으로만 돌려주면 호출부는 "기간을 말하지 않음" 으로 읽어 기본 24시간
        표나 기간 없는 전체 알림을 냈다 -- 묻지 않은 기간의 답이다(리뷰 R806-2, 규칙 1). 그래서 못 읽은 대목을 돌려주고
        `_off_calendar` 가 그것을 달력 밖 기간과 같은 말로 거절하게 한다. 날짜가 담는 것(이름 속 "1205-03-12")은 여기 걸리지 않는다
        (리뷰 712 F1). 인용은 그렇게 읽히는 가장 짧은 낱말 묶음(셋까지), 못 좁히면 숫자가 든 첫 낱말.

        The part read as a period no datetime can hold, else None: the shapes `_off_calendar`'s candidate pattern skips.
        `_PERIOD_COUNT` takes an ASCII count standing as a word (on purpose, for names). The reader reads more: a count
        on a dot or hyphen ("0.999…9분 간격" left the tool as OverflowError, #767 O-41), fullwidth digits ("지난
        ９９９９９９９일"), a date ("0001-01-01", before year 1 once moved to KST). Handing such a period back as plain None
        made every caller read "no period given" and answer the default 24 hours or all alerts with no period: an answer
        for a period nobody asked (review R806-2, rule 1). So the unread part is returned and refused in the words used
        for an off-calendar period. What a date still holds (the "1205-03-12" inside a name) is not caught (review 712
        F1). The quote is the shortest run of words (up to three) that reads so, else the first word with a digit.
        """
        if not self._undatable(request, now_ms):
            return None
        # 인용할 대목은 "그것을 빼면 나머지가 읽히는" 가장 짧은 낱말 묶음이다. 낱말만 따로 읽혀 보면 틀린다: "esx08" 하나도 읽는
        # 쪽에는 날짜 꼴이라, "'esx08' 부분을 … 형식으로" 가 나왔다. 긴 숫자 줄은 `_off_calendar` 처럼 16자리로 바꿔 판정한다
        # (읽는 쪽의 정규식은 숫자 줄 길이의 제곱 시간이 든다).
        # The part to quote is the shortest run of words whose removal leaves a sentence that reads. Reading a word on
        # its own misleads: "esx08" alone is date-shaped to the reader, and the answer said "'esx08' 부분을 …". A long
        # digit run is judged as 16 digits, as `_off_calendar` does (the reader's patterns are quadratic in the run).
        shown = (request or "").split()
        words = [re.sub(r"\d{17,}", "9" * 16, w) for w in shown]
        if self._undatable(" ".join(words), now_ms):
            said = next((" ".join(shown[i:i + n]) for n in (1, 2, 3) for i in range(len(words) - n + 1)
                         if any(ch.isdigit() for w in words[i:i + n] for ch in w)
                         and not self._undatable(" ".join(words[:i] + words[i + n:]), now_ms)), None)
        else:
            said = None
        # 한 묶음으로 좁히지 못하면(못 읽는 대목이 둘: "-N일 전부터 -N일 전까지") 숫자가 든 낱말들을 그대로.
        # Not narrowed to one run (two unread parts): the words that hold a digit, as written.
        said = said or " ".join(w for w in shown if any(ch.isdigit() for ch in w)) or "기간"
        return said if len(said) <= 30 else f"{said[:12]}…{said[-6:]}"

    # 0001-01-01 과 9999-12-31 UTC 의 epoch ms: 이 밖에서는 datetime 이 답 대신 예외를 낸다.
    # 0001-01-01 and 9999-12-31 UTC in epoch ms: outside them datetime raises instead of answering.
    _FIRST_MS, _LAST_MS = -62_135_596_800_000, 253_402_300_799_000

    # 수로 말한 기간의 후보("지난 99999999일", "last 40000 days", "99999999일 동안") -- 수, 단위, 그리고 그 대목을 기간으로 읽게
    # 하는 앞말(지난·최근)과 뒷말(붙여 쓴 한글, 띄어 쓴 두 글자까지: "동안"·"이상"·"전"). 후보일 뿐이다: 이것이 기간인지는
    # `_read_time_range` 가 그 대목만 받아 정한다. 숫자 줄의 중간에서 시작하지 않는다: 단위 없는 긴 숫자 줄(4,000자 입력)에서
    # 자리마다 다시 훑으면 제곱 시간이 든다(#640 의 종류).
    # A candidate counted period: the count, the unit, and what makes the reader take it as a period -- the lead word and
    # what follows (Hangul written on, or up to two letters after a blank: "동안", "이상", "전"). Only a candidate:
    # whether it is a period is `_read_time_range`'s call, given that phrase alone. It never starts inside a digit run: a
    # long run with no unit, rescanned from every digit, is quadratic time (the #640 kind of stall).
    # Not right after a name's letters ("svc-1000달러", "tmp-30000일간": A's required 1 on #712, R712r2-1), and "달" is no
    # month in "달러". re.A: re.I alone matched the Turkish ı/İ ("mınutes", "MİN") and _UNIT_MS had no such key -- a new
    # KeyError where main said no_match (A's required 2, R712r2-3).
    _PERIOD_COUNT = re.compile(
        r"(?:(?:지난|최근|과거|저번|past|last)\s*)?(?<![\dA-Za-z_.\-])(?P<n>\d+)\s*"
        r"(?P<unit>분|시간|일|주|개월|달(?!러)|년|min|hour|day|week|month|year)[a-z]{0,5}"
        r"(?P<on>[가-힣]{0,4})(?P<after>\s+[가-힣]{1,2})?", re.I | re.A)
    # 읽는 쪽(`_read_time_range`)이 곱하는 값 그대로: 개월·달 30일, 년 365일. / The reader's own multipliers.
    _UNIT_MS = {"분": 60_000, "min": 60_000, "시간": 3_600_000, "hour": 3_600_000, "일": 86_400_000, "day": 86_400_000,
                "주": 7 * 86_400_000, "week": 7 * 86_400_000, "개월": 30 * 86_400_000, "달": 30 * 86_400_000,
                "month": 30 * 86_400_000, "년": 365 * 86_400_000, "year": 365 * 86_400_000}

    # 읽는 간격을 말한 대목: 수(4자리까지 -- 더 긴 수는 달력 밖 판정이 본다) + 단위 + 간격·단위·마다·주기. 이름 뒤의 수는 아니다.
    # A sampling interval as said: a count (up to four digits; a longer one is the off-calendar check's), a unit, then
    # 간격 / 단위 / 마다 / 주기. Not a count that ends a name.
    _INTERVAL_SAID = re.compile(r"(?<![\dA-Za-z_.\-])(?:매\s*)?(\d{1,4})\s*(분|시간|일|주)\s*(?:간격|단위|마다|주기)(?:으로|로)?", re.A)
    _INTERVAL_MS = {"분": 60_000, "시간": 3_600_000, "일": 86_400_000, "주": 7 * 86_400_000}

    # 기간 앞말(지난·최근·과거·last·past)이 수 바로 앞이면 그 대목은 기간이다 -- "지난 7일 단위"·"최근 2시간 단위로"·
    # "지난 3일마다" 를 간격으로 읽어 떼었더니 기간이 사라져 24시간(추이는 1년)으로 답했다(main 은 7일·2시간·3일; 리뷰 R809-3).
    # With a period lead word (지난, 최근, 과거, last, past) right before the count the phrase is a period: read as an
    # interval and removed, "지난 7일 단위", "최근 2시간 단위로" and "지난 3일마다" lost their period and answered 24
    # hours (a year for a trend) where main read 7 days, 2 hours, 3 days (review R809-3).
    _PERIOD_LEAD = re.compile(r"(?:지난|최근|과거|저번|last|past)\s*$", re.I)

    def _intervals_said(self, request: str):
        text = request or ""
        return [m for m in self._INTERVAL_SAID.finditer(text) if not self._PERIOD_LEAD.search(text[:m.start()])]

    def _without_interval(self, request: str) -> str:
        """읽는 간격을 말한 대목을 뺀 문장. / The sentence without the phrases that say a sampling interval."""
        text = request or ""
        for m in reversed(self._intervals_said(text)):
            text = text[:m.start()] + " " + text[m.end():]
        return text

    def _asked_interval(self, request: str):
        """문장이 말한 읽는 간격 -> (말한 그대로, ms), 없으면 None. / The interval the sentence said: (as said, ms), else None."""
        m = next(iter(self._intervals_said(request)), None)
        if m is None or int(m.group(1)) == 0:
            return None
        return m.group(0).strip(), int(m.group(1)) * self._INTERVAL_MS[m.group(2)]

    # 수로 읽히지 않는 수로 말한 기간: 지수 꼴("지난 1e999일", "지난 9e9일"), 소수("지난 1.5일"), 쉼표("지난 1,000일"). 읽는 쪽은
    # 숫자 줄만 읽으므로 이런 기간은 "기간 없음" 이 되어 ops_get_metric 이 말없이 기본 24시간으로 답했다(#767 O-49, 리뷰 R806-7:
    # 못 읽은 기간은 말하지 않은 기간이 아니다). 앞말(지난·최근·last·past)이 바로 앞일 때만 -- 버전·이름 속의 수는 아니다.
    # A counted period whose count is not a plain digit run: exponent form ("지난 1e999일", "지난 9e9일"), a decimal
    # ("지난 1.5일"), a thousands comma ("지난 1,000일"). The reader takes digit runs only, so such a period became "no
    # period" and ops_get_metric silently answered the default 24 hours (#767 O-49, review R806-7: a period not read is
    # not a period not given). Only right after a lead word (지난, 최근, last, past), so no version or name is caught.
    _ODD_COUNT = re.compile(
        r"(?:지난|최근|과거|저번|past|last)\s*(?P<n>\d[\d.,]*(?:e[+\-]?\d+|[.,]\d+))\s*"
        r"(?:분|시간|일|주|개월|달(?!러)|년|min|hour|day|week|month|year)[a-z]{0,5}", re.I | re.A)

    def _off_calendar(self, request: str, now_ms: Optional[int] = None, counted_only: bool = False) -> Optional[str]:
        """수로 말한 기간("지난 99999999일") 가운데 달력에 놓을 수 없는 것(1970년 앞에서 시작)이 있으면 그 대목, 없으면 None.

        판정은 그 대목 하나를 놓고 한다: 수 × 단위가 1970년까지의 길이를 넘고, `_read_time_range` 가 **그 대목만** 받아 그렇게
        읽을 때다. 처음에는 문장 전체를 읽은 결과의 시작이 음수인지를 봤는데, 읽는 쪽은 이름·숫자 속의 날짜 꼴도 날짜로 읽으므로
        ("rack-1205-03-12", "1500.5.1 버전", "포트 1521/1/2") 그 객체를 문장으로 물을 길이 없어졌다 -- 기간을 쓰지 않는 질문
        (상태·알림 근거·히트맵)까지 문 앞에서 거절됐다(리뷰 712 F1). 대목만 읽히면 날짜 꼴은 판정에 들어오지 않는다. 문장의
        모든 대목을 본다: "지난 7일 대비 지난 99999999일" 의 둘째도. 인용할 수 대목이 없으면 거절하지 않는다.

        The counted period in the sentence that no calendar holds (it starts before 1970), else None. Judged on that
        phrase alone: count x unit is longer than the time back to 1970, and `_read_time_range`, given only the phrase,
        reads it so. The first version looked at the start of what the whole sentence read as, but the reader also takes
        date-shaped digits in a name or a number for a date ("rack-1205-03-12", "1500.5.1 버전", "포트 1521/1/2"): such
        an object could no longer be asked about in a sentence at all, period or not (review 712 F1). With only the
        phrase read, date-shaped text never enters the judgement. Every phrase is looked at, the second of "지난 7일 대비
        지난 99999999일" too. No counted phrase to quote, no refusal.
        """
        if now_ms is None:
            import time as _time
            now_ms = int(_time.time() * 1000)
        for m in self._PERIOD_COUNT.finditer(request or ""):
            digits = m.group("n")
            # 15자리를 넘는 수는 어느 단위로도 달력 밖이다 -- int() 가 받지 않는 길이(4,300자리)도 여기서 걸린다.
            # Past 15 digits every unit is off the calendar; this also keeps int() from a run it refuses (4,300 digits).
            long_run = len(digits) > 15
            if not long_run and int(digits) * self._UNIT_MS[m.group("unit").lower()] < now_ms:
                continue
            # 인용은 읽히는 가장 짧은 꼴로: 붙여 쓴 낱말까지("지난 99999999분기", "99999999년간"), 띄어 쓴 뒷말은 필요한 만큼만
            # ("99999999시간 전부터" 는 "99999999시간 전").
            # The quote is the shortest form that reads: the word as written on, and of what follows a blank only as much
            # as the reader needs ("99999999시간 전부터" quotes "99999999시간 전").
            core, after = m.group(0)[:m.end("on") - m.start()], m.group("after") or ""
            gap = len(after) - len(after.lstrip())
            for said in dict.fromkeys(core + after[:gap + k] for k in range(len(after) - gap + 1)):
                # 긴 숫자 줄은 16자리로 바꿔 묻는다: 읽히는지는 꼴이 정하고, 읽는 쪽의 정규식은 숫자 줄 길이의 제곱 시간이 들며
                # (3,990자리에 5초) int() 는 4,300자리부터 예외다.
                # A long run is asked about as 16 digits: the shape decides whether it reads, the reader's patterns take
                # time quadratic in the run (five seconds for 3,990 digits) and int() raises from 4,300 digits on.
                span = self._read_time_range(said.replace(digits, "9" * 16, 1) if long_run else said, now_ms)
                if span is not None and span[0] < 0:
                    said = said.strip()
                    # 숫자 수백 자리를 그대로 되풀이하지 않는다(#699 의 오류 답 상한과 같은 이유).
                    # Hundreds of digits are not echoed back (the reason #699 capped the error answers).
                    return said if len(said) <= 30 else f"{said[:12]}…{said[-6:]}"
        if counted_only:
            return None
        odd = self._ODD_COUNT.search(request or "")
        if odd is not None:
            said = odd.group(0).strip()
            return said if len(said) <= 30 else f"{said[:12]}…{said[-6:]}"
        return self._undatable_part(request, now_ms)

    def _read_time_range(self, request: str, now_ms: Optional[int] = None):
        """질문의 상대 시간 표현을 (startMs, endMs) epoch 밀리초로.

        Operations 의 시간 필터는 밀리초 epoch 두 개를 받는다. 자연어의 흔한
        상대 표현만 여기서 처리한다 -- 확실한 것만(조용히 틀리지 않기 위해):

            "지난 24시간" / "past 24 hours"     -> 지금부터 24시간 전 ~ 지금
            "지난 N일" / "past N days" / "일주일" -> N일 전 ~ 지금
            "지난 N주" / "past N weeks"          -> N주 전 ~ 지금
            "지난 N개월" / "past N months"       -> N*30일 전 ~ 지금
            "어제" / "yesterday"                 -> 어제 0시 ~ 오늘 0시 (KST)
            "오늘" / "today"                     -> 오늘 0시 ~ 지금 (KST)
            "어제 오후 6시부터 오늘 오전 8시까지"   -> 그 시각 그대로 (KST)
            "어제 저녁 6시 이후"                  -> 그 시각 ~ 지금
            "지난주" / "이번 주"                  -> 지난 7일 (2026-10-20 사용자 결정; 둘을 비교하면
                                                     지난주는 그 앞 7일 -- trend.split_periods)
            "지난달" / "이번 달" / "9월"           -> 1일 0시 기준 달력 월
            "작년" / "올해" / "2025년"             -> 1월 1일 기준 달력 연
            "지난 금요일" / "이번 주 월요일"        -> 그 날 하루
            "10/7", "2026-10-01", "9월 21일 오후 1시" -> 그 날(그 시각의 한 시간)
            "지난 30분" / "최근 1년"               -> N분·N*365일 전 ~ 지금

        못 알아보면 None. 기간을 뜻하는 말이 있는데 None 이면 호출하는 쪽이
        _unread_time 으로 "못 읽었다" 고 답한다(기본 기간으로 조용히 바꾸지 않게).

        날짜 경계는 KST(UTC+9) 다. 예전에는 `now_ms // DAY` 로 잘라 UTC 자정을
        썼는데, 표시는 KST 로 하면서 필터는 UTC 로 자르니 "어제" 가 실제로는
        어제 09:00 ~ 오늘 09:00 KST 가 되어 범위 밖 알림(오늘 08:57)이 섞여
        나왔다(2026-09-14 Playground). 에러 없이 그럴듯한 목록이 나와 못
        잡던 종류라, 여기서는 반드시 KST 로 계산한다.

        "어제 6시부터 오늘 8시" 같은 구체적 시각도 여기서 푼다. 예전 주석은
        모델이 begin/end 로 넘기라고 했지만 작은 모델은 그렇게 하지 않았고,
        "어제" 한 낱말만 보고 하루 전체를 조회해 조용히 틀렸다.

        Args:
            request: 질문 원문.
            now_ms: 테스트용 기준 시각(epoch ms). 없으면 지금.

        Returns:
            (start_ms, end_ms) 또는 None.
        """
        import re, time as _time
        # 읽는 간격("5분 간격", "1시간 단위로")은 기간이 아니다(#767 O-49) -- 아래 "N분 간" 규칙이 "5분 간격" 의 "간" 에 걸렸다.
        # A sampling interval ("5분 간격", "1시간 단위로") is no period (#767 O-49): the "N분 간" rule below took the "간" of "간격".
        low = self._without_interval(request).lower()
        # "과거 30일"·"저번 7일" 은 "지난 30일" 과 같은 말이다 -- 아래 상대 기간 규칙의 앞말에 과거·저번이 없어 말없이 기본
        # 24시간으로 답했다(#767 O-53; `_PERIOD_LEAD` 는 이미 둘을 안다). 수 바로 앞일 때만 바꾼다: "과거 이력"·"저번에 본" 은 그대로.
        # "과거 10분기" 는 바꾸지 않는다 -- "지난 10분기" 는 분 규칙에 걸려 10분으로 읽히고, main 은 그 문장을 못 읽은 기간으로 되물었다.
        # "과거 30일" and "저번 7일" say "지난 30일": the relative rules below had neither lead word, so they silently got the
        # default 24 hours (#767 O-53; `_PERIOD_LEAD` already knows both). Only right before a count: "과거 이력" stays.
        # "과거 10분기" is left alone: as "지난 10분기" the minute rule reads ten minutes, where main asked to rephrase.
        low = re.sub(r"(?<![가-힣])(?:과거|저번)(?=\s*\d)(?!\s*\d+\s*분기)", "지난", low)
        if now_ms is None:
            now_ms = int(_time.time() * 1000)
        HOUR = 3600 * 1000
        DAY = 24 * HOUR
        KST = 9 * HOUR

        # ── 날짜 낱말 + 시각 (KST) ──────────────────────────────────────
        # "어제 오후 6시부터 오늘 오전 8시까지", "어제 저녁 6시 이후", "오늘",
        # "그저께 밤 11시 ~ 어제 새벽 2시". 상대 기간("지난 N일")보다 먼저
        # 본다 -- 두 표현이 같이 오는 일은 드물고, 날짜 낱말이 더 구체적이다.
        today_kst = ((now_ms + KST) // DAY) * DAY - KST     # 오늘 0시 KST (epoch ms)
        # "어젯밤" 은 "어제" 와 글자가 달라(젯) 아래 낱말 표에 안 걸린다. 밤사이
        # 일은 자정을 넘기므로 어제 18시 ~ 오늘 9시로 본다(2026-10-07 예상 질문
        # "어젯밤 호스트가 Not Responding 된 원인").
        low = low.replace("어젯밤", "어제 저녁 6시부터 오늘 오전 9시까지")
        # "어제 밤"·"어제 저녁"(시각 없이)은 "어제" 하루 전체로 읽혔다(2026-10-19 점검).
        low = re.sub(r"어제\s*밤(?!\s*\d)", "어제 저녁 6시부터 오늘 오전 9시까지", low)
        low = re.sub(r"어제\s*저녁(?!\s*\d)", "어제 저녁 6시부터 오늘 0시까지", low)
        # "어제 새벽 알림" -- 날짜 낱말과 함께 쓴 새벽은 그 날 0~6시(기간)다(QA 7c5bad6 H5).
        low = re.sub(r"(어제|오늘|그제|그저께)\s*새벽(?!\s*\d)", r"\1 0시부터 \1 6시까지", low)
        # "어제 14:00~15:00": 콜론 시각을 "14시" 로. 읽지 못해 어제 하루 전체가 됐다(2026-10-19 A 21번, Logs 와 같은 고침).
        # "10.0.0.1:22", "vm-01:23" 은 시각이 아니다(QA 7c5bad6 M3).
        low = re.sub(r"(?<![A-Za-z0-9_.:\-])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])", lambda m: f"{int(m.group(1))}시", low)
        # 수를 낱말로 쓴 기간: "석 달", "두 달간", "반년", "이틀" 이 기간 없음으로 떨어졌다(2026-10-19 점검).
        low = low.replace("반년", "6개월").replace("이틀", "2일간").replace("사흘", "3일간").replace("나흘", "4일간")
        _num = {"한": 1, "두": 2, "세": 3, "석": 3, "네": 4, "넉": 4, "다섯": 5, "여섯": 6,
                "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
        low = re.sub(r"(?<![가-힣])(한|두|세|석|네|넉|다섯|여섯|일곱|여덟|아홉|열)\s*(달|주|해)(?![말일요당])",
                     lambda m: f"{_num[m.group(1)]}" + {"달": "개월", "주": "주간", "해": "년간"}[m.group(2)], low)
        low = re.sub(r"(\d+)\s*주일", r"\1주간", low)          # "1주일", "2주일 동안"
        # 날짜 낱말 없이 "14시~16시": 오늘의 그 시각. 예전에는 기간 없음으로 기본 기간이 됐다.
        if not re.search(r"그저께|그제|어제|오늘|yesterday|today|\d\s*월|\d{4}-|\d/\d|오전|오후|아침|저녁|밤|새벽", low):
            low = re.sub(r"(?<![\d시])(\d{1,2}\s*시\s*(?:부터|~|-|에서)\s*\d{1,2}\s*시)", r"오늘 \1", low, count=1)
        import datetime as _dt
        kst_tz = _dt.timezone(_dt.timedelta(hours=9))
        now_dt = _dt.datetime.fromtimestamp(now_ms / 1000, kst_tz)
        AMPM = r"(오전|오후|아침|저녁|밤|새벽|am|pm)?"

        def to_ms(d):
            return int(d.timestamp() * 1000)

        def clip(start, end):
            # 아직 오지 않은 끝은 지금까지로. 시작이 미래면 읽을 기간이 없다.
            return (start, min(end, now_ms)) if start < now_ms else None

        def hour_of(ampm, h):
            h = int(h)
            if ampm in ("오후", "저녁", "밤", "pm") and h < 12:
                h += 12
            if ampm in ("오전", "새벽", "아침", "am") and h == 12:
                h = 0
            return h if 0 <= h <= 24 else None

        # ── 달력 날짜 (KST) ─────────────────────────────────────────────
        # "9월 21일", "2026-10-01", "10/7", 뒤에 붙은 시각("9월 21일 오후 1시")까지.
        # 예전에는 "M월 D일" 만 읽고 시각은 버려 하루 전체를 조회했고, "10/7" 이나
        # "2026-10-01부터 2026-10-07까지" 는 못 읽어 기본 기간으로 답했다(2026-10-08).
        # 연도가 없으면 올해, 그 날이 아직 안 왔으면 작년.
        date_re = re.compile(
            r"(\d{4})\s*[-./]\s*(\d{1,2})\s*[-./]\s*(\d{1,2})"        # 2026-10-01
            r"|(?:(\d{4})\s*년\s*)?(\d{1,2})\s*월\s*(\d{1,2})\s*일"     # (2026년) 9월 21일
            r"|(?<![\d/.])(\d{1,2})/(\d{1,2})(?![\d/])")               # 10/7
        time_re = re.compile(r"\s*" + AMPM + r"\s*(\d{1,2})\s*시(?!간)")

        def g_named(text, m):
            # 이름에 하이픈·글자로 붙은 날짜 꼴은 이름의 일부다(#767 O-50): "vm-0002-01-01 CPU 사용률" 이 2년 1월 1일 하루의
            # 기간으로 읽혔고 "vm-0001-01-01" 은 그 이름을 못 읽은 기간이라며 거절했다 -- 그 객체를 문장으로 물을 길이 없었다.
            # 같은 낱말 안에서 날짜 꼴 앞에 영문자가 있거나, 뒤에 하이픈·밑줄로 영문자가 이어지면 날짜로 읽지 않는다.
            # "2026-10-01부터", "(2026-10-01)", "2026-10-01~2026-10-07", "2026-10-20T09:00" 은 그대로 날짜다.
            # A date shape glued to a name by hyphens or letters is part of the name (#767 O-50): "vm-0002-01-01 CPU
            # 사용률" was read as the one-day period of 1 January of the year 2, and "vm-0001-01-01" refused as an
            # unread period, so such an object could not be asked about in a sentence. Not a date when, inside the same
            # word, an ASCII letter comes before the shape or one follows it across a hyphen or underscore.
            if m.group(1) is None:
                return False                # only the YYYY-MM-DD shape: the others carry Hangul or their own guards
            head = re.search(r"[a-z0-9_.\-]*$", text[:m.start()]).group(0)
            return bool(re.search(r"[a-z]", head)) or bool(re.match(r"[\-_][a-z]", text[m.end():]))
        # 시작에 달이 있는 범위의 줄인 끝을 온전한 날짜로 편다(#767 O-53): "11월 20일부터 25일까지"·"11월 20일~25일" 은 끝("25일")에
        # 달이 없어 날짜 꼴에 걸리지 않았고 11월 20일 하루로 답했다. "11-20 부터 11-25 까지" 는 날짜로 읽히지 않아 말없이 기본 기간이
        # 됐다. 날짜 문법(M월 D일, M-D)에 붙은 것만 편다: "N일간"·"N일 동안"·"N일 단위" 는 길이이고, 이름 속 "vm-11-20" 은 날짜가 아니다.
        # The shortened end of a range whose start names a month is spelled out as a full date (#767 O-53): the "25일" of
        # "11월 20일부터 25일까지" has no month, so the date pattern never took it and the answer was 20 November alone;
        # "11-20 부터 11-25 까지" read as no date at all and silently got the default period. Only real date syntax (M월 D일,
        # M-D) is spelled out: "N일간", "N일 동안", "N일 단위" are lengths, and the "11-20" inside "vm-11-20" is a name.
        not_length = r"(?!\s*(?:간|동안|정도|걸|소요|이상|이내|넘|째|내내|전|후|단위|마다|주기|씩|치))"
        # 달을 말한 범위는 뒤에 조건 말("…까지 미해결"·"…까지 남은")이 붙어도 달력 범위로 읽는다(관리자 결정 R813b). 조건·용량 문장을 막던
        # 낱말 목록은 달 없는 범위를 위한 것이었고, 달을 붙인 용량 문장 29개는 목록 없이도 main 과 바이트까지 같았다.
        # A range that names a month is a calendar range even with a condition word after it (admin decision R813b). The
        # condition and runway word lists guarded month-less ranges; 29 capacity sentences with a month added answer
        # byte for byte as on main without them.
        def month_after(mo, d1, d2):
            # 끝 날이 시작 날보다 앞이면 다음 달이다("11월 28일부터 3일까지" = 12월 3일).
            # An end day before the start day is in the next month ("11월 28일부터 3일까지" is 3 December).
            return mo if d2 >= d1 else mo % 12 + 1
        # 줄인 끝은 닫는 말이 있을 때만 날짜다(리뷰 R813-1·결정 1): "부터 25일까지" 나 "~25일"·"- 25일" 은 끝, "부터 3일" 은 길이일 수 있어 main 그대로.
        # A shortened end is a date only when closed (review R813-1, decision 1): "부터 25일까지", "~25일", "- 25일";
        # "부터 3일" may be a length and stays as on main.
        low = re.sub(r"((\d{1,2})\s*월\s*(\d{1,2})\s*일)(\s*부터\s*)(\d{1,2})\s*일(?=\s*까지)"
                     + r"|((\d{1,2})\s*월\s*(\d{1,2})\s*일)(\s*(?:~|-|–)\s*)(\d{1,2})\s*일" + not_length,
                     lambda m: (lambda g: f"{g[0]}{g[3]}{month_after(int(g[1]), int(g[2]), int(g[4]))}월 {g[4]}일")(
                         m.groups()[:5] if m.group(1) else m.groups()[5:]), low)
        low = re.sub(r"(?<![\da-z_.\-/:가-힣])(1[0-2]|0?[1-9])-(3[01]|[12]\d|0?[1-9])(\s*(?:부터|~|–)\s*)"
                     r"(1[0-2]|0?[1-9])-(3[01]|[12]\d|0?[1-9])(?![\da-z_\-/.:])",
                     lambda m: (f"{int(m.group(1))}월 {int(m.group(2))}일{m.group(3)}"
                                f"{int(m.group(4))}월 {int(m.group(5))}일"), low)

        # 달 없이 날만 말한 범위("20일부터 25일까지")는 읽지 않는다 -- main 그대로(#767 O-53 의 남은 부분, 관리자 결정 R813b).
        # 이번 달로 읽은 두 판이 리뷰에서 떨어졌다: "작년 20일부터 25일까지"·"지난 분기 1일부터 10일까지"·"2025년 20일부터 25일까지" 의
        # 해·분기를 버렸고, "알림 발생 후 1일부터 3일까지 미해결" 같은 조건을 기간으로 읽었다.
        # A month-less range ("20일부터 25일까지") is not read: main's reading (the open part of #767 O-53, admin decision
        # R813b). Both versions that put it in this month failed review: they dropped the year or quarter said before
        # it ("작년 20일부터 25일까지", "지난 분기 1일부터 10일까지") and took conditions for periods.
        dates = []
        cal = []                    # (the date, whether its year was said), beside `dates`
        for m in date_re.finditer(low):
            if g_named(low, m):
                continue
            g = m.groups()
            y, mo, d = ((g[0], g[1], g[2]) if g[1] else
                        (g[3], g[4], g[5]) if g[4] else (None, g[6], g[7]))
            try:
                day = _dt.datetime(int(y) if y else now_dt.year, int(mo), int(d),
                                   tzinfo=kst_tz)
                moved = not y and day > now_dt          # not come yet this year: main's rule puts it last year
                if moved:
                    day = day.replace(year=day.year - 1)
                # "작년 11월 20일" 은 작년의 그 날이다 -- 날짜가 먼저 읽혀 "작년" 이 버려지고 올해의 그 날로 답했다(#767 O-53).
                # "작년 11월 20일" is that day last year: the date was read first, "작년" was dropped and this year's day answered.
                if not y and re.search(r"(?:작년|지난해)\s*$", low[:m.start()]):
                    day = day.replace(year=now_dt.year - 1)
                    y = str(day.year)
                    moved = False
            except ValueError:
                continue            # 2월 30일 같은 없는 날짜는 무시
            cal.append((day, bool(y), moved))
            t = None
            tm = time_re.match(low, m.end())
            end_at = m.end()
            if tm is not None:
                h = hour_of(tm.group(1), tm.group(2))
                if h is not None:
                    t = to_ms(day) + h * HOUR
                    end_at = tm.end()
            dates.append((to_ms(day), t, low[end_at:end_at + 6], end_at))
        if dates:
            if len(dates) >= 2:
                (a0, at, _, _), (b0, bt, _, _) = dates[0], dates[1]
                # 연도 없는 끝은 시작의 해를 따른다(달이 해를 넘기면 다음 해). 날짜마다 따로 "아직 안 왔으면 작년" 을 적용했더니
                # 오늘이 11월 27일일 때 "11월 20일부터 11월 30일까지" 의 끝이 작년 11월 30일이 되어 시작보다 앞섰고(하루로 답함),
                # "2025년 11월 20일부터 11월 25일까지" 는 끝이 올해라 1년이 넘는 기간이 됐다.
                # An end with no year takes the start's year (the next year when the month wraps). The rule "not yet come,
                # so last year" applied to each date alone put the end of "11월 20일부터 11월 30일까지" (on 27 November) a
                # year back, before its start (one day was answered), and gave "2025년 11월 20일부터 11월 25일까지" an end
                # in this year, a span of more than a year.
                (d0, _, _), (d1, said1, _) = cal[0], cal[1]
                if not said1:
                    try:
                        cand = d1.replace(year=d0.year)
                        if cand < d0 and cand.month < d0.month:
                            cand = cand.replace(year=d0.year + 1)
                    except ValueError:
                        cand = None
                    if cand is not None and cand >= d0:
                        shift = to_ms(cand) - b0
                        b0, bt = b0 + shift, (bt + shift if bt is not None else None)
                span = clip(at if at is not None else a0, bt if bt is not None else b0 + DAY)
                if span and span[1] > span[0]:
                    return span
            day0, t, tail, end_at = dates[0]
            if t is None:
                # "11월 20일부터"·"11월 20일 이후" 는 그 날부터 지금까지다 -- 그 날 하루로 답했다(#767 O-53). 뒤에 다른 끝
                # ("…부터 25까지")이 있으면 읽지 못한 끝이라 전처럼 둔다. "…부터 3일간" 은 그 날부터 3일.
                # "11월 20일부터" and "11월 20일 이후" run from that day to now; that day alone was answered (#767
                # O-53). With another end after it ("…부터 25까지") the end is unread and the old answer stays.
                # "…부터 3일간" is three days from that day.
                # 뒤에 수·길이 말·다른 날짜가 있으면 main 그대로(리뷰 R813-1·결정 2): "12월 1일부터 1주일"·"…부터 48시간" 이 지금까지(거의 1년)로
                # 읽혔다. 길이는 읽는 쪽이 이미 읽는 꼴("3일간"·"2주간"·"1개월간"·"12시간 동안")만 그 날부터 그 길이로, 지금을 넘으면 main 그대로.
                # A number, a length word or another date after it leaves main's reading (review R813-1, decision 2):
                # "12월 1일부터 1주일" was read up to now, nearly a year. A length is read only in a shape the reader
                # already reads ("3일간", "2주간", "1개월간", "12시간 동안"), from that day; past now, main's reading.
                rest = low[end_at:]
                mb = re.match(r"\s*(?:부터|이후)", rest)
                if mb is not None:
                    after = rest[mb.end():]
                    n = re.match(r"\s*(\d{1,3}\s*(?:일|주|개월|시간)\s*(?:간|동안))", after)
                    if n is not None:
                        ln = self._read_time_range(n.group(1), now_ms)
                        if ln is not None and day0 + (ln[1] - ln[0]) <= now_ms:
                            return (day0, day0 + (ln[1] - ln[0]))
                    elif not re.search(r"\d|주|달|개월|시간|분|일간|동안|보름|하루|이틀|사흘|나흘|열흘|년|까지|사이|안에|이내|"
                                       r"until|\bto\b|week|day|month|hour|year",
                                       re.sub(r"^\s*(?:지금|현재|오늘)\s*까지", "", after)) and (
                            # 연도 없이 아직 안 온 날("12월 5일부터" 를 11월 27일에)은 작년으로 옮겨진 날이다 -- 그 날부터 지금까지는
                            # 1년 가까운 창이라 main 그대로(그 날 하루) 둔다. 문장이 지금까지라고 말했을 때만 지금까지(리뷰 R813c-1).
                            # A date with no year that has not come yet was moved to last year: from it to now is nearly a
                            # year, so main's reading (that day) stays -- unless the sentence itself says up to now (R813c-1).
                            not cal[0][2] or re.match(r"\s*(?:(?:지금|현재|오늘)\s*까지|계속)", after)):
                        return clip(day0, now_ms)
                return clip(day0, day0 + DAY)                 # 그 날 하루
            # "9월 21일 오후 1시부터 3시까지": 끝 시각에 날짜가 없다. 오전/오후가
            # 없으면 시작과 같은 쪽으로 본다(1시부터 3시 -> 13시~15시).
            m2 = re.search(AMPM + r"\s*(\d{1,2})\s*시\s*까지", low[end_at:])
            if m2 is not None:
                h2 = hour_of(m2.group(1), m2.group(2))
                if h2 is not None:
                    if m2.group(1) is None and day0 + h2 * HOUR <= t:
                        h2 += 12
                    return clip(t, day0 + h2 * HOUR)
            if "까지" in tail or "이전" in tail or "전에" in tail:
                return clip(day0, t)                          # 그 날 0시 ~ 그 시각
            if "부터" in tail or "이후" in tail or "에서" in tail:
                return clip(t, now_ms)                        # 그 시각 ~ 지금
            return clip(t, t + HOUR)                          # 그 시각의 한 시간

        # ── 달력 기간: 연·월·요일·주 ────────────────────────────────────
        # "지난달" 은 지난달 1일 ~ 이번 달 1일이다. "지난주"·"이번 주" 는 지난 7일(지금부터 7일 전 ~
        # 지금)이다 -- 처음엔 월요일 0시 기준 달력 주였는데, 사용자가 둘 다 7일로 잡으라고 정했다
        # (2026-10-20). "지난주 수요일" 처럼 요일이 붙으면 그 날 하루(달력)다.
        # 이것들을 못 읽어 "지난달 상위 5개" 가 현재값 순위로 나갔다(2026-10-08 시간 표현 점검).
        today0 = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        this_mon = today0 - _dt.timedelta(days=today0.weekday())
        month1 = today0.replace(day=1)
        prev_month1 = (month1 - _dt.timedelta(days=1)).replace(day=1)
        year1 = today0.replace(month=1, day=1)
        # 분기·반기: "지난 분기", "3분기", "상반기" 가 기간을 못 읽은 것으로 떨어졌다(2026-10-19 점검).
        # 연도: "2025년"·"작년"·"올해" 가 앞에 오면 그 해, 없으면 올해(아직 안 왔으면 작년).
        qy = re.search(r"(\d{4})\s*년\s*(?=\d\s*분기|[상하]반기)", low)
        year = (int(qy.group(1)) if qy else
                now_dt.year - 1 if re.search(r"(작년|지난해)\s*(?=\d\s*분기|[상하]반기)", low) else None)

        def quarter_span(y, q):
            a0 = today0.replace(year=y, month=3 * q - 2, day=1)
            b0 = (a0 + _dt.timedelta(days=95)).replace(day=1)
            return a0, b0
        cur_q = (now_dt.month - 1) // 3 + 1
        if re.search(r"(?:지난|저번|직전|전)\s*분기|last\s*quarter", low):
            y, q = (now_dt.year, cur_q - 1) if cur_q > 1 else (now_dt.year - 1, 4)
            a0, b0 = quarter_span(y, q)
            return clip(to_ms(a0), to_ms(b0))
        if re.search(r"이번\s*분기|금\s*분기|this\s*quarter", low):
            a0, _ = quarter_span(now_dt.year, cur_q)
            return clip(to_ms(a0), now_ms)
        m = re.search(r"(?<![\w-])([1-4])\s*분기|(?<![\w-])q([1-4])(?![\w-])", low)
        if m:
            q = int(m.group(1) or m.group(2))
            y = year or now_dt.year
            if year is None and q > cur_q:
                y -= 1
            a0, b0 = quarter_span(y, q)
            return clip(to_ms(a0), to_ms(b0))
        m = re.search(r"([상하])반기", low)
        if m:
            first = m.group(1) == "상"
            y = year or now_dt.year
            if year is None and not first and now_dt.month < 7:
                y -= 1
            a0 = today0.replace(year=y, month=1 if first else 7, day=1)
            b0 = today0.replace(year=y, month=7, day=1) if first else today0.replace(year=y + 1, month=1, day=1)
            return clip(to_ms(a0), to_ms(b0))
        m = re.search(r"(\d{4})\s*년(?!\s*\d)", low)                  # 2025년
        if m:
            y = int(m.group(1))
            if 1970 < y <= now_dt.year:
                return clip(to_ms(year1.replace(year=y)), to_ms(year1.replace(year=y + 1)))
        m = re.search(r"(?<!\d)(\d{1,2})\s*월(?!\s*\d)(?!요일)", low)    # 9월
        if m and 1 <= int(m.group(1)) <= 12:
            start = month1.replace(month=int(m.group(1)))
            if start > now_dt:
                start = start.replace(year=start.year - 1)
            nxt = (start + _dt.timedelta(days=32)).replace(day=1)
            return clip(to_ms(start), to_ms(nxt))
        m = re.search(r"(지난\s*주|저번\s*주|이번\s*주|금주)?\s*([월화수목금토일])요일", low)
        if m:
            idx = "월화수목금토일".index(m.group(2))
            which = (m.group(1) or "").replace(" ", "")
            if which in ("지난주", "저번주"):
                day = this_mon - _dt.timedelta(days=7) + _dt.timedelta(days=idx)
            elif which in ("이번주", "금주"):
                day = this_mon + _dt.timedelta(days=idx)
            else:   # "지난 금요일" / "금요일": 오늘 이전의 가장 가까운 그 요일
                day = today0 - _dt.timedelta(days=((today0.weekday() - idx) % 7) or 7)
            return clip(to_ms(day), to_ms(day + _dt.timedelta(days=1)))
        # "주말 동안 발생한 경보": 가장 최근 주말(토 0시 ~ 월 0시, 주말 중이면 지금까지). 목록·알림 경로의 기간.
        m = re.search(r"(지난|저번|이번)?\s*주말", low)
        if m:
            sat = this_mon - _dt.timedelta(days=2)
            if today0.weekday() >= 5:
                sat = this_mon + _dt.timedelta(days=5)
            if (m.group(1) or "") in ("지난", "저번") and today0.weekday() >= 5:
                sat -= _dt.timedelta(days=7)
            return clip(to_ms(sat), to_ms(sat + _dt.timedelta(days=2)))
        if re.search(r"(지난|저번)\s*주(?![일말])|last week", low):
            return clip(now_ms - 7 * DAY, now_ms)          # 지난 7일(2026-10-20 사용자 결정)
        if re.search(r"이번\s*주(?!말)|금주|this week", low):
            # "이번 주" 도 지난 7일(2026-10-20 사용자 결정). 월요일 0시부터였더니 화요일에 하루 반치
            # 알림만 나와 "이번 주" 라고 믿기 어려웠다.
            return clip(now_ms - 7 * DAY, now_ms)
        if re.search(r"(지난|저번)\s*달|전월|last month", low):
            return clip(to_ms(prev_month1), to_ms(month1))
        if re.search(r"이번\s*달|금월|this month", low):
            return clip(to_ms(month1), now_ms)
        if re.search(r"작년|지난해|last year", low):
            return clip(to_ms(year1.replace(year=year1.year - 1)), to_ms(year1))
        if re.search(r"올해|금년|this year", low):
            return clip(to_ms(year1), now_ms)

        DAY_WORDS = {"그저께": -2, "그제": -2, "어제": -1, "yesterday": -1,
                     "오늘": 0, "today": 0}
        day_pat = "|".join(re.escape(w) for w in DAY_WORDS)
        # 날짜 낱말 없이 시각만: "오전 9시부터 오후 6시까지" 는 오늘로 본다.
        if not re.search(day_pat, low):
            low = re.sub(r"(오전|오후|아침|저녁|밤|새벽)(\s*\d{1,2}\s*시)", r"오늘 \1\2", low)
        anchor_re = re.compile(
            rf"({day_pat})\s*{AMPM}\s*(\d{{1,2}})?\s*(시|:00|시간)?")
        anchors = []
        for m in anchor_re.finditer(low):
            word, ampm, hour, unit = m.group(1), m.group(2), m.group(3), m.group(4)
            if hour is not None and unit == "시간":
                hour = None         # "어제 24시간" 은 시각이 아니다
            if hour is not None and unit is None and ampm is None:
                hour = None         # "어제 5개" 같은 숫자는 시각이 아니다
            base = today_kst + DAY_WORDS[word] * DAY
            t = None
            if hour is not None:
                h = hour_of(ampm, hour)
                if h is not None:
                    t = base + h * HOUR
            tail = low[m.end():m.end() + 6]
            anchors.append((word, base, t, tail, m.end()))
        if anchors:
            if len(anchors) >= 2:
                a, b = anchors[0], anchors[1]
                start = a[2] if a[2] is not None else a[1]
                end = min(b[2] if b[2] is not None else b[1] + DAY, now_ms)
                if end > start:
                    return (start, end)
            word, base, t, tail, at = anchors[0]
            if t is not None:
                # "오늘 오후 2시부터 4시 사이": 끝 시각에 날짜 낱말이 없다. 예전에는 2시 ~ 지금이었다.
                m2 = re.match(r"\s*(?:부터|~|-|에서)\s*" + AMPM + r"\s*(\d{1,2})\s*시", low[at:])
                if m2 is not None:
                    h2 = hour_of(m2.group(1), m2.group(2))
                    if h2 is not None:
                        end = base + h2 * HOUR
                        if m2.group(1) is None and end <= t:
                            end += 12 * HOUR
                        if end > t:
                            return (t, min(end, now_ms)) if t < now_ms else None
                if "까지" in tail or "이전" in tail or "전에" in tail:
                    return (base, t)                      # 그 날 0시 ~ 그 시각
                return (t, now_ms)                        # 그 시각 ~ 지금
            # 낱말만: 그 날 0시 ~ 다음 날 0시 (오늘이면 지금까지)
            return (base, min(base + DAY, now_ms))

        # 분 단위: "지난 30분", "15분 전", "10분 동안"
        m = re.search(r"(?:지난|최근|past|last)\s*(\d+)\s*(분|min)", low) or \
            re.search(r"(\d+)\s*분\s*(?:간|동안|이내|전|사이)", low)
        if m:
            return (now_ms - int(m.group(1)) * 60 * 1000, now_ms)
        # 연 단위: "최근 1년", "2년간" -> N*365일
        m = re.search(r"(?:지난|최근|past|last)\s*(\d+)\s*(년|year)", low) or \
            re.search(r"(\d+)\s*년\s*(?:간|동안|이상|넘게|이내|째|내내)", low)
        if m:
            return (now_ms - int(m.group(1)) * 365 * DAY, now_ms)
        # 시간 단위
        m = re.search(r"(?:지난|최근|past|last)\s*(\d+)\s*(시간|hour)", low) or \
            re.search(r"(\d+)\s*시간\s*전", low)
        if m:
            return (now_ms - int(m.group(1)) * HOUR, now_ms)
        # 주 단위 (일보다 먼저: "일주일"이 "일"에 안 걸리게)
        m = re.search(r"(?:지난|최근|past|last)\s*(\d+)\s*(주|week)", low)
        if m:
            return (now_ms - int(m.group(1)) * 7 * DAY, now_ms)
        if "일주일" in low or "한 주" in low or "한주" in low or "past week" in low or "last week" in low:
            return (now_ms - 7 * DAY, now_ms)
        # 개월 단위
        m = re.search(r"(?:지난|최근|past|last)\s*(\d+)\s*(개월|달|month)", low)
        if m:
            return (now_ms - int(m.group(1)) * 30 * DAY, now_ms)
        if "한 달" in low or "한달" in low or "past month" in low or "last month" in low:
            return (now_ms - 30 * DAY, now_ms)
        # 일 단위
        m = re.search(r"(?:지난|최근|past|last)\s*(\d+)\s*(일|day)", low)
        if m:
            return (now_ms - int(m.group(1)) * DAY, now_ms)
        # "지난/최근" 없이 기간만 쓴 말: "3개월 이상 CPU 5% 미만", "2주간", "30일 동안".
        # 이것을 못 읽어 "3개월 이상 유휴 VM" 이 기본 7일 평균으로 셌다(2026-10-08).
        # 뒤에 기간을 뜻하는 말(간·동안·이상·넘게·이내·째)이 붙을 때만 -- "5일" 같은
        # 날짜나 "Top 5개" 와 섞이지 않게. 개월은 그 자체로 기간이라 붙지 않아도 된다.
        tail = r"\s*(?:간|동안|이상|넘게|이내|째|내내)"
        m = re.search(r"(\d+)\s*(?:개월|달)", low)
        if m:
            return (now_ms - int(m.group(1)) * 30 * DAY, now_ms)
        m = re.search(rf"(\d+)\s*주(?:일)?{tail}", low)
        if m:
            return (now_ms - int(m.group(1)) * 7 * DAY, now_ms)
        m = re.search(rf"(\d+)\s*일{tail}", low)
        if m:
            return (now_ms - int(m.group(1)) * DAY, now_ms)
        m = re.search(rf"(\d+)\s*시간{tail}", low)
        if m:
            return (now_ms - int(m.group(1)) * HOUR, now_ms)
        return None

    # "심각한/높은" 을 뜻하는 낱말 -> Operations 심각도 값(높은 쪽).
    _HIGH_CRITICALITY = ("critical", "immediate", "심각", "위험", "중대", "높은",
                         "높음", "긴급", "심한")

    # 알림을 "요약/현황" 으로 물으면 목록(1,000자에 2~15행) 대신 서버가 센 요약을 준다.
    # "이번 주 인프라 전체 이슈와 조치 현황" 이 86건 중 2행 목록으로 나갔다(질문 17).
    _SUMMARY_WORDS = ("요약", "현황", "summary", "summar", "통계", "집계", "건수", "몇 건")
    _CRIT_ORDER = {"CRITICAL": 0, "IMMEDIATE": 1, "WARNING": 2, "INFORMATION": 3, "INFO": 3}

    # "알림 정의 목록" 은 발생한 알림이 아니라 Operations 에 등록된 알림 정의(규칙)다. 전에는
    # "알림" 낱말만 보고 발생한 알림 목록(startTime 열)을 냈다(시험지 U6).
    _DEFINITION_WORDS = ("정의", "definition")

    async def _all_alert_definitions(self):
        """알림 정의 전부와 totalCount. 10분 동안 기억한다(정의는 거의 안 바뀌고, 2쪽에 4초 걸린다).

        응답은 {"pageInfo": {"totalCount": …}, "alertDefinitions": [...]}. pageSize 를 크게
        줘도 한 번에 1000개까지만 와서 "1000개" 로 답했다 -- totalCount 까지 페이지를 넘긴다."""
        import time as _time
        cached = self.__dict__.get("_alertdef_cache")
        if cached and _time.time() - cached[0] < 600:
            return cached[1], cached[2]
        defs, total = [], None
        for page in range(20):
            out = await self.invoke_api("getAlertDefinitions",
                                        query={"pageSize": 1000, "page": page},
                                        budget=20_000_000)
            data = out.get("data")
            if not isinstance(data, dict) or not isinstance(data.get("alertDefinitions"), list):
                break
            total = (data.get("pageInfo") or {}).get("totalCount", total)
            got = [d for d in data["alertDefinitions"] if isinstance(d, dict) and d.get("name")]
            defs += got
            if not got or total is None or len(defs) >= total:
                break
        if defs and (total is None or len(defs) >= total):
            self.__dict__["_alertdef_cache"] = (_time.time(), defs, total)
        return defs, total

    # "<알림 이름> 알림 조치 방법은?" -- Operations 알림 정의의 설명과 권고(Recommendation).
    # "조치 방법" 낱말 때문에 주제 게이트가 vCenter 문서 검색으로 넘기므로 게이트보다 먼저 본다.
    # 질문에 실제 알림 정의 이름이 들어 있을 때만 -- 이름이 없으면 문서 질문이 맞다.
    _FIX_WORDS = ("조치", "해결", "권고", "권장 조치", "방법", "뜻", "의미", "설명", "원인",
                  "recommend", "how to fix", "fix", "meaning", "what does")

    # 한국어 낱말 -> Operations 알림 이름의 영어 낱말(logs_mcp.service.ALERT_WORDS_KO 와 같은 목록).
    _ALERT_WORDS_KO = (("분산 스위치", "distributed switch"), ("분산스위치", "distributed switch"),
                       ("업링크", "uplink"), ("이중화", "redundan"), ("설정", "configuration"),
                       ("구성", "configuration"), ("ntp", "ntp"), ("ip 풀", "ip pool"), ("ip풀", "ip pool"),
                       ("어댑터", "adapter"), ("데이터 수신", "receiving data"), ("인증서", "certificate"),
                       ("응답 없", "not responding"), ("연결 끊", "disconnected"), ("gpu", "gpu"),
                       ("메모리", "memory"), ("디스크", "disk"), ("데이터스토어", "datastore"))

    # 한국어 낱말 대조를 알림 이름으로 쓸 조건. 알림 낱말 외에 "오류"·"문제" 같은 이상 낱말도 넣는다:
    # 랩 대화 8턴의 실제 질문은 "분산 스위치 설정 오류에 대해서 구체적으로 설명해봐" 로, 모델이 알림을
    # "설정 오류" 로 옮겨 불렀고 알림 낱말은 없었다. "응답 없"·"연결 끊" 은 그 자체가 이상 상태다.
    _ALERT_SIGNAL_RE = re.compile(r"알림|알람|경보|경고|alert|alarm|warning|오류|에러|error|문제|problem"
                                  r"|잘못|incorrect|장애|fault|응답\s*없|연결\s*끊")

    async def _active_alert_names(self) -> set:
        """지금 진행 중인 알림의 정의 이름. 못 읽으면 빈 집합(그러면 후보를 그대로 보인다)."""
        op = self.index.get("post_suite_api_api_alerts_query")
        if op is None:
            return set()
        out = await self.invoke_api(op.op_id, query={"pageSize": 1000}, body={"activeOnly": True},
                                    budget=5_000_000)
        return {str(a.get("alertDefinitionName") or a.get("alert") or "")
                for a in _as_records(out.get("data")) if isinstance(a, dict)} - {""}

    @classmethod
    def _alert_words_ko(cls, request: str) -> List[str]:
        low = (request or "").lower()
        return list(dict.fromkeys(en for ko, en in cls._ALERT_WORDS_KO if ko in low))

    def _asks_alert_fix(self, request: str) -> bool:
        """조치·해결·방법 낱말이 있는지. "알림" 낱말은 요구하지 않는다 -- "NTP Servers are not
        reachable 의 조치 방법은?" 이 문서 검색(vCenter)으로 넘어갔다(2026-10-13 캡처). 알림인지는
        _alert_fix_query 가 실제 알림 정의 이름과 맞춰 본다(안 맞으면 None)."""
        low = request.lower()
        return any(w in low for w in self._FIX_WORDS)

    _KB_LINKS = None

    @classmethod
    def _kb_links(cls) -> Dict[str, List[str]]:
        """kb_links.json -> {정규화한 알림 이름: [KB 번호...]}. 파일이 없으면 빈 표."""
        if cls._KB_LINKS is None:
            import json as _json
            import os as _os
            path = _os.path.join(_os.path.dirname(__file__), "kb_links.json")
            try:
                with open(path, encoding="utf-8") as fh:
                    raw = _json.load(fh)
            except (OSError, ValueError) as exc:
                log.warning("kb_links.json: %s", exc)
                raw = {}
            cls._KB_LINKS = {re.sub(r"[^a-z0-9가-힣]+", "", k.lower()): [str(x) for x in v]
                             for k, v in raw.items() if not k.startswith("_") and isinstance(v, list)}
        return cls._KB_LINKS

    @staticmethod
    def _plain(text: Any, limit: int) -> str:
        """권고 문구의 HTML 태그·공백을 걷어 한 줄로, limit 자까지."""
        import html as _html
        s = re.sub(r"<[^>]+>", " ", str(text or ""))
        s = re.sub(r"\s+", " ", _html.unescape(s)).strip()
        if len(s) <= limit:
            return s
        # 낱말 중간에서 자르지 않는다 -- "reached from th..." 로 나갔다(2026-10-13 캡처).
        cut = s[:limit - 3]
        return (cut.rsplit(" ", 1)[0] if " " in cut else cut).rstrip(" ,.;") + "..."

    @staticmethod
    def _norm_alert(s) -> str:
        return re.sub(r"[^a-z0-9가-힣]+", "", str(s or "").lower())

    async def _match_alert_names(self, request: str, defs):
        """질문에 든 알림 정의 이름(긴 것부터). 영어 이름이 없으면 한국어 낱말 두 개 이상이 모두 든 정의.
        여럿이라 하나를 고를 수 없으면 후보를 묻는 답(dict), 없으면 []."""
        norm = self._norm_alert
        q = norm(request)
        names = sorted({d["name"] for d in defs if len(norm(d["name"])) >= 8 and norm(d["name"]) in q},
                       key=lambda n: -len(norm(n)))
        if not names:
            # 한국어로 부른 알림 이름. 모델이 앞 턴에서 "분산 스위치 설정 오류" 로 옮긴 뒤로 영어 이름이
            # 질문에 없어 알림 목록만 나갔다(2026-10-16 랩 대화 8턴). 낱말 둘 이상이 모두 든 정의 중
            # 가장 짧은 이름(군더더기가 적은 것)을 고른다.
            words = self._alert_words_ko(request)
            # 한국어 낱말은 알림 이름이 아니라 그냥 주제일 수 있다. "분산 스위치 설정 방법 알려줘",
            # "분산 스위치 구성 설명해줘" 가 두 낱말(분산 스위치·설정)이 맞아 알림 권고로 나갔다(QA 2026-10-16)
            # -- 설정 방법 질문인데 알림 답이 왔다. 알림·이상을 말하는 낱말이 있을 때만 알림 이름으로 읽는다.
            if len(words) >= 2 and self._ALERT_SIGNAL_RE.search(request.lower()):
                cands = sorted({d["name"] for d in defs if all(w in str(d.get("name", "")).lower() for w in words)},
                               key=lambda n: len(n))
                # 같은 낱말이 든 정의가 여럿이면(분산 스위치 "configuration" 류) 지금 걸려 있는 알림 것만.
                # 그래도 여럿이면 하나를 골라 확신 있게 답하지 않고 후보를 보인다(QA M1 2026-10-16).
                if len(cands) > 1:
                    live = await self._active_alert_names()
                    cands = [c for c in cands if c in live] or cands
                if len(cands) > 1:
                    # "candidates" 는 호출한 쪽이 고르는 데만 쓰고 답에서는 뺀다(_without_candidates) -- 12개가
                    # 그대로 실려 상한 1000 에서 1,810자가 나갔다(A 리뷰 #44 높음 1). 표는 8줄까지, 나머지는 건수로.
                    more = f" {min(8, len(cands))}개만 표시(showing {min(8, len(cands))} of {len(cands)})." if len(cands) > 8 else ""
                    return {"status": "ok", "ok": True,
                            "reply": self._reply_with_table(
                                f"이 이름에 맞는 알림 정의 {len(cands)}개입니다. 어느 것인지 영어 이름으로 다시 물어보세요"
                                f"(ask again with the English name).{more}",
                                [{"알림 정의(Alert definition)": c} for c in cands[:8]]),
                            "used": {"op_id": "getAlertDefinitions", "match": "korean words", "words": words},
                            "candidates": cands}
                names = cands
        return names

    @staticmethod
    def _without_candidates(out: dict) -> dict:
        """후보 묻기 답에서 내부용 candidates 를 뺀 것(답 크기는 main 과 같게)."""
        return {k: v for k, v in out.items() if k != "candidates"}

    async def _alert_recommendations(self, same) -> List[str]:
        """알림 정의(같은 이름 여럿일 수 있음)의 권고 문구, 우선순위 순으로 5개까지."""
        rec_ids = []
        for d in same:
            for st in d.get("states") or []:
                pm = st.get("recommendationPriorityMap") or {}
                for rid in sorted(pm, key=lambda r: pm[r] if isinstance(pm[r], (int, float)) else 99):
                    if rid not in rec_ids:
                        rec_ids.append(rid)
        recs = []
        for rid in rec_ids[:5]:
            got = await self.invoke_api("getRecommendationById", path_params={"id": rid},
                                        budget=200000)
            data = got.get("data")
            text = data.get("description") if isinstance(data, dict) else None
            if text:
                recs.append(text)
        return recs

    def _alert_kb_cell(self, name: str, same, recs: List[str]) -> str:
        """KB 번호는 권고·설명 글 안에 실제로 적힌 것만(KB 1234, kb.vmware.com/…/1234,
        knowledge.broadcom.com/…/article/1234). 지어내지 않는다 -- 없으면 0건."""
        norm = self._norm_alert
        # 알림 정의 목록에 뜬 알림이 없을 수 있다(QA #66 E3: 정의 하나만 있고 NTP 알림이 진행 중) --
        # 그때는 권고 글만 KB 를 말할 수 있다.
        # The definition list can lack the alert that fired (QA #66 E3: one definition listed, the NTP alert
        # active) -- then only the recommendations can name a KB.
        kb_text = " ".join([str(same[0].get("description") or "") if same else ""] + recs)
        kbs = []
        for m in re.finditer(r"(?:\bKB\s*#?\s*|kb\.vmware\.com/s/article/|"
                             r"knowledge\.broadcom\.com/external/article/?\??(?:legacyId=)?)(\d{4,7})",
                             kb_text, re.I):
            if m.group(1) not in kbs:
                kbs.append(m.group(1))
        # 그다음 kb_links.json: 제목에 이 알림 이름이 그대로 든 Broadcom KB(2026-10-13 웹 검색,
        # "일치" 등급만 -- 사용자 확인). 한 알림에 5개까지 있어 3개만 보인다(1000자 상한).
        found = [k for k in self._kb_links().get(norm(name), []) if k not in kbs]
        shown = (kbs + found)[:3]
        rest = len(kbs) + len(found) - len(shown)
        parts = []
        if kbs:
            parts.append(", ".join(f"KB {k}" for k in kbs if k in shown) + " (in Operations text)")
        if any(k in shown for k in found):
            parts.append(", ".join(f"KB {k}" for k in found if k in shown)
                         + (f" +{rest}" if rest else "") + " (Broadcom KB, title match)")
        return "; ".join(parts) or "Operations 권고 안에 0건"

    async def _alert_fix_query(self, request: str, budget):
        """질문에 든 알림 정의 이름 -> 그 정의의 설명·대상 종류·권고. 이름이 없으면 None."""
        defs, _total = await self._all_alert_definitions()
        names = await self._match_alert_names(request, defs)
        if isinstance(names, dict):
            return self._without_candidates(names)
        if not names:
            return None
        name = names[0]
        same = [d for d in defs if d.get("name") == name]
        recs = await self._alert_recommendations(same)
        kinds = sorted({str(d.get("resourceKindKey") or "-") for d in same})
        sev = sorted({str(st.get("severity")) for d in same for st in (d.get("states") or [])
                      if st.get("severity")})
        # severity AUTO = 심각도를 증상(symptom)이 정한다.
        sev_text = ", ".join("AUTO (by symptom)" if s == "AUTO" else s for s in sev) or "-"
        kb_cell = self._alert_kb_cell(name, same, recs)
        head = f"알림 권고(Recommendation) {len(recs)}개입니다."
        cap = budget or self.config.max_response_chars
        used = {"op_id": "getAlertDefinitions+getRecommendationById", "method": "GET"}
        limit = 260
        while True:
            info = [("알림(Alert)", name),
                    ("대상 종류(Object type)", ", ".join(kinds[:4]) + (f" +{len(kinds) - 4}" if len(kinds) > 4 else "")),
                    ("심각도(Severity)", sev_text),
                    ("설명(Description)", (self._plain(same[0].get("description"), min(limit, 160)) if same else "")
                     or "-"),
                    # "KB 아님" 을 gemma 가 "KB 자료" 로 옮겨 뜻이 뒤집혔다(2026-10-13) -- 부정 대신 영어.
                    ("출처(Source)", "Operations alert definition (Recommendation)"),
                    ("KB 번호(KB)", kb_cell)]
            rows = [{"#": i + 1, "권고(Recommendation)": self._plain(t, limit)} for i, t in enumerate(recs)]
            out = {"status": "ok", "ok": True, "reply": self._reply_with_info(head, info, rows), "used": used}
            if wire_len(out) <= cap or limit <= 60:
                break
            limit -= 20
        return out

    # ---- 알림 상세: 이 알림을 실제로 일으킨 증상(symptom) ------------------------------------
    # "NTP 알림의 상세 정보 보여줘" 가 NTP 와 상관없는 진행 중 알림 목록 14건으로 나갔고(그 NTP 알림은 마침
    # 해소돼 목록에도 없었다), "License will soon expire 이 알림에서 어떤 라이선스가 expire 되는거야?" 는
    # 답이 없었다(2026-10-21 bvx-merged 화면). 정의의 설명·권고만으로는 "어느 장비가, 무엇 때문에" 를 못 한다
    # -- 그 알림의 증상을 객체별로 읽는다: 지표 증상은 넘은 지표(인스턴스 이름에 NTP 서버 주소가 든다),
    # 이벤트 증상은 이벤트 메시지(라이선스 만료일이 든다).
    _DETAIL_WORDS = ("상세", "자세히", "자세한", "세부", "구체적", "왜", "원인", "이유", "어떤", "어느", "무슨", "뭐가",
                     "무엇이", "detail", "why", "which", "root cause")
    # 알림 이름 없이 주제만 말한 상세 질문("라이선스 상세 정보 보여줘")은 지금 걸려 있는 알림 중 이 낱말이 든
    # 것만 본다. 인증서 등은 따로 답하는 경로가 있어 넣지 않는다.
    # 알림·만료 낱말이 함께 있어야 한다 -- 없으면 "어떤 라이선스 쓰고 있어?", "NTP 서버 어떤거 써?", "esx01 ntp 상태
    # 자세히" 같은 설정·인벤토리 질문까지 알림 답으로 끌려왔다(QA 2026-10-21).
    _DETAIL_TOPIC = (("라이선스", "licens"), ("라이센스", "licens"), ("license", "licens"), ("ntp", "ntp"))
    _DETAIL_TOPIC_SIGNAL = re.compile(r"알림|알람|경보|경고|alert|alarm|warning|만료|expir|unreach")
    _DETAIL_ALERT_WORD = re.compile(r"알림|알람|경보|경고|alert|alarm|warning")
    # 알림을 "뜬다" 로 말하는 문장("NTP 왜 자꾸 떠?", "왜 떴어")도(QA 2차). 다만 "떠/뜨" 를 통째로 넣었더니
    # "ntpd 서비스 왜 안 떠?", "라이선스 화면이 왜 안 떠?", "NTP 서버 어느 게 떠있어?" 까지 끌려왔다(QA 3차) --
    # 반복 낱말과 함께이거나 "떴다·뜨는 이유" 만, 안 뜸·떠 있음·화면·서비스 이야기는 뺀다.
    _DETAIL_POP_SIGNAL = re.compile(r"(자꾸|계속|또|자주)\s*(떠|뜨|떴)|떴|뜨는\s*(이유|원인)")
    _DETAIL_POP_NOT = re.compile(r"안\s*(떠|뜨|떴)|떠\s*있|뜨게|화면|창|페이지|page|서비스|service|데몬|daemon|ntpd")
    # 라이선스 키: 5자 묶음 5개(이상)를 '-' 로 이은 꼴 또는 32자 hex, 그리고 "license ... is <토큰>" 의 토큰. 랩에서 본 것은
    # 5x5 대문자지만 소문자·끝 묶음만 가린 꼴은 그대로 나갔다(QA 2026-10-21). 띄어 쓴 5자 낱말 줄은 키 모양으로 보지
    # 않는다 -- "License usage on hosts esx01 esx02 esx03 esx04", "port 27000 27001 …", "license capacity 12345
    # 12346 …" 까지 가렸다(QA 5차). 6묶음은 끝 묶음이 새지 않게 통째로 가린다. 구분자 없는 16자 이상 키도 가린다
    # (QA #49 확인 N1). 판단은 api_client.LICENSE_KEY_TOKEN_RE 하나 -- 필드 값(licenseKey)과 사본이 어긋나지 않게.
    _LICENSE_KEY_RE = LICENSE_KEY_TOKEN_RE
    # 글자만인 키("AAAAA-BBBBB-…")는 키라고 말한 문장에서만 가린다 -- 숫자가 없으면 키인지 알 수 없다(QA 5차:
    # "Product key AAAAA-…", "serial key ABCDE-…" 가 샜다).
    _LICENSE_KEY_CTX = re.compile(r"licen[sc]e\s+key|product\s+key|serial\s+key|라이[선센]스\s*키", re.I)
    # "license (key)(about to expire) is <토큰>" 의 토큰(띄어쓰기 없는 한 덩어리). 가리는 것은 그 토큰이 키 모양
    # (api_client.is_license_key_token)일 때만 -- 10자 이상 낱말이면 다 가렸더니 "The license is Evaluation Mode" 가
    # "is [license key hidden] Mode" 가 됐다(A 리뷰 #44 낮음). 띄어쓰기가 든 값은 키가 아니다(2026-10-21 사용자 결정).
    # "license is about to expire on Dec 15" 의 날짜까지 가리면 묻는 답(만료일)이 사라진다.
    _LICENSE_IS_RE = re.compile(r"(licen[sc]e(?: key)?(?: about to expire)? is\s+)"
                                r"([0-9A-Za-z*][0-9A-Za-z*-]{9,})(?![0-9A-Za-z*-])", re.I)
    # 판단을 붙이는 인스턴스 지표: 여러 장비가 함께 보는 원격 대상만(NTP 서버). GPU 카드 PCI 주소·vmnic 은 장비마다
    # 따로 있는 장치라 "같은 대상" 이 아니다(QA 2026-10-21 -- "같은 대상 0000:33:00.0 쪽" 으로 단정했다).
    _REMOTE_INSTANCE = ("ntp",)
    # 메시지가 제품(라이선스 종류)을 말하는지 -- "License for VMware vSphere 8 Enterprise Plus …", "license of type …",
    # 제품 이름. 말하면 "어느 제품의 키인지는 이 알림 메시지에 없음" 을 붙이지 않는다(독립 QA #44 M3).
    _LICENSE_PRODUCT_RE = re.compile(r"licen[sc]e\s+(?:for|of\s+type)\s+\S|vSphere|vSAN|NSX|vCenter|ESXi|"
                                     r"Cloud\s+Foundation|\bVCF\b|Aria|Tanzu|HCX|Evaluation", re.I)

    @classmethod
    def _hide_license_key(cls, text: str) -> str:
        return cls._hide_license_key_n(text)[0]

    @classmethod
    def _hide_license_key_n(cls, text: str) -> tuple:
        """(가린 글, 가린 키 개수). 개수로 "어느 제품의 키인지" 문구를 정한다 -- 글 속 '*****' 로 보았더니 원래
        별표가 든 메시지까지 키로 셌다(독립 QA #44 M3)."""
        # 라이선스·키 말이 있는 메시지에서만 가린다 -- 모든 이벤트 메시지에 걸었더니 "esx01 esx02 esx03 esx04 are in
        # maintenance", "port 10001 10002 …" 까지 가렸다(QA 2차). 그 안에서는 숫자(또는 *)가 든 묶음이면 가린다 --
        # 글자도 섞인 것만 보았더니 "Product key …", 숫자만인 키가 샜다(QA 3차). 키는 새면 되돌릴 수 없다.
        # "key" 를 부분 문자열로 보았더니 "SSH host key …", "statKey …", "Monkey …" 의 호스트 이름·빌드·포트까지
        # 가렸다(QA 4차) -- 라이선스·제품 키·시리얼 문맥만.
        if not re.search(r"licen[sc]|라이[선센]스|product\s+key|serial\s+(?:number|key)", text, re.I):
            # 문맥 낱말이 없어도 '-' 5x5 는 키다(독립 QA #44 L3).
            return hide_dashed_keys_n(text)
        keyed = bool(cls._LICENSE_KEY_CTX.search(text))
        text, n = hide_license_key_tokens_n(text, keyed)
        cnt = [n]

        # 키 값은 어디서나 같은 규칙으로 뒤쪽만 가린다(api_client.mask_license_key, 2026-10-21 사용자 결정).
        def is_(m):
            tok = m.group(2)
            if is_license_key_token(tok) and mask_license_key(tok) != tok:
                cnt[0] += 1
                return m.group(1) + mask_license_key(tok)
            return m.group(0)
        return cls._LICENSE_IS_RE.sub(is_, text), cnt[0]

    # 라이선스 알림 메시지의 만료일. "Dec 15, 2026" 꼴만 보았더니 "expires on 2026-12-20" 이 만료 칸 "-" 가 됐다
    # (QA #49 L1). 월 이름(줄임·전체)과 연도가 앞에 오는 숫자 꼴만 읽는다 -- 03/04/2027 처럼 일·월 순서를 알 수
    # 없는 꼴은 날짜를 지어내느니 "-" 로 둔다.
    _LIC_DAY_FORMS = (
        (re.compile(r"\b([A-Z][a-z]{2,8}\.? \d{1,2}, \d{4})\b"), ("%b %d, %Y", "%B %d, %Y", "%b. %d, %Y")),
        (re.compile(r"\b(\d{4}-\d{1,2}-\d{1,2})(?!\d)"), ("%Y-%m-%d",)),
        (re.compile(r"\b(\d{4}/\d{1,2}/\d{1,2})(?!\d)"), ("%Y/%m/%d",)),
        (re.compile(r"\b(\d{1,2} [A-Z][a-z]{2,8} \d{4})\b"), ("%d %b %Y", "%d %B %Y")),
    )

    @classmethod
    def _license_msg_day(cls, msg: str):
        import datetime as _dt
        found = []
        for rx, fmts in cls._LIC_DAY_FORMS:
            for m in rx.finditer(msg):
                for f in fmts:
                    try:
                        found.append((m.start(), _dt.datetime.strptime(m.group(1), f).date()))
                        break
                    except ValueError:
                        continue
        # 메시지에 날짜가 둘 이상이면 앞에 나온 것(만료일 문장이 앞, 뒤는 보통 발생 시각)을 쓴다.
        return min(found)[1] if found else None

    def _asks_alert_detail(self, request: str) -> bool:
        low = request.lower()
        return any(w in low for w in self._DETAIL_WORDS)

    @staticmethod
    def _symptom_ids(node) -> List[str]:
        """알림 정의 states 의 증상 묶음(겹친 composite 포함)에서 증상 정의 id 를 모두."""
        out = []
        if isinstance(node, dict):
            out += [str(x) for x in node.get("symptomDefinitionIds") or []]
            for k in ("base-symptom-set", "symptom-sets"):
                v = node.get(k)
                for sub in (v if isinstance(v, list) else [v]):
                    out += ToolService._symptom_ids(sub)
        elif isinstance(node, list):
            for sub in node:
                out += ToolService._symptom_ids(sub)
        return list(dict.fromkeys(out))

    async def _alert_scope(self, request: str, name: str, names) -> tuple:
        """(첫 줄에 붙일 범위 문구, 범위 객체 id 집합 또는 None=Ops 전체, 대상 이름).
        "esx08 NTP 알림 왜 떠?", name="esx08" 에 Ops 전체 알림이 나가 판단이 "esx09 한 대만" 을 탓했다(QA #44 M1)
        -- 대상 이름을 말했으면 그 객체와 하위 객체(클러스터 -> 호스트 -> VM, 2단계)의 알림·증상만 본다. 알림이 상위
        객체에 걸리고 증상만 하위에 남는 것(클러스터 알림, 호스트 증상)도 있어 하위까지 읽는다."""
        want = (name or "").strip()
        # 모델이 알림 이름을 name 에 넣으면("NTP Servers are not reachable") 첫 줄이 "대상 … 을 찾지 못해 Ops 전체
        # 기준" 이 됐다(A 리뷰 #44 낮음). 맞춘 알림 이름과 같거나 서로 포함이면 대상이 아니다.
        nw = self._norm_alert(want)
        if nw and any(nw in self._norm_alert(n) or self._norm_alert(n) in nw for n in names or []):
            want = ""
        if not want:
            text = request
            # 알림 이름 속 낱말을 대상으로 읽지 않게 지운다. 한글 조사가 붙은 이름("esx08의")은 한글을 떼어 본다.
            for n in names or []:
                text = re.sub(re.escape(n), " ", text, flags=re.I)
            want = topology.name_in(re.sub(r"[가-힣]+", " ", text))
        if not want:
            return "", None, ""
        target, others, _note = await topology._pick(self, request, want)
        if target is None:
            # 못 찾은 이름을 말없이 버리면 Ops 전체 답이 그 대상의 답처럼 읽힌다.
            return f"대상 '{want}' 을 찾지 못해 Ops 전체 기준({self._plain(others, 80)}).", None, ""
        tid = topology._rid(target)
        tname = str(target.get("name") or want)
        scope = {tid}
        level1, why = await topology.related(self, tid, "children")
        scope |= {topology._rid(r) for r in level1}
        fails = [why] if why else []
        # 2단계는 1단계가 작을 때만 -- 호스트 수백 대면 수백 번 부르게 된다. 빠진 것은 문구에 적는다.
        if level1 and len(level1) <= self._ALERT_SCOPE_FANOUT:
            got = await topology.related_many(self, [topology._rid(r) for r in level1], "children")
            for recs, w in got.values():
                scope |= {topology._rid(r) for r in recs}
                if w:
                    fails.append(w)
        elif level1:
            fails.append(f"하위 {len(level1)}개라 2단계는 읽지 않음")
        scope.discard("")
        line = f"대상(Scope): {tname}({topology.kind_word(target.get('kind'))}) 와 하위 객체 {len(scope) - 1}개 기준."
        if fails:
            line += f" 하위 객체 일부 조회 못 함(children read partly failed: {self._plain(fails[0], 60)})."
        return line, scope, tname

    # 2단계 하위 조회를 할 1단계 크기 한도. 40 이었더니 호스트 40대 클러스터를 대상으로 48번 불렀다(A 리뷰 #44 낮음).
    _ALERT_SCOPE_FANOUT = 8

    # 이름 붙은 기간은 그 말을 앞에 붙인다 -- "어젯밤" 이 "10-20 18:00~지금" 으로만 나가 질문과 맞는지 알기
    # 어려웠다(독립 QA #44 L6).
    _WINDOW_WORDS = ("어젯밤", "어제", "오늘", "지난주", "지난 주", "이번 주", "이번주", "지난달", "지난 달", "이번 달",
                     "이번달", "지난 분기", "이번 분기", "yesterday", "today", "last week", "this week", "last month",
                     "this month")

    @classmethod
    def _window_label(cls, span, now: int, request: str = "") -> str:
        """알림 상세가 본 기간을 답에 적을 말. 기간이 없으면 "지난 7일"."""
        if not span:
            return "지난 7일"
        low = (request or "").lower()
        word = next((w for w in cls._WINDOW_WORDS if w in low), "")
        plain = cls._window_range(span, now)
        return f"{word}({plain})" if word and not plain.startswith("지난") else plain

    @classmethod
    def _window_range(cls, span, now: int) -> str:
        start, end = span
        hours = (end - start) / 3_600_000
        # 달력 기간("오늘", "어제부터 오늘까지")은 KST 자정에서 시작한다 -- "지난 33시간" 보다 시작 시각이 읽기 쉽다.
        midnight = cls._kst(start)[11:16] == "00:00"
        if end >= now - 60_000:
            mins = hours * 60
            if not midnight and hours < 1 and abs(mins - round(mins)) < 0.5:
                return f"지난 {round(mins)}분"
            if not midnight and abs(hours - round(hours)) < 0.01:
                h = round(hours)
                return f"지난 {h}시간" if h < 48 or h % 24 else f"지난 {h // 24}일"
            return f"{cls._kst(start)[5:16]}~지금"
        return f"{cls._kst(start)[5:16]}~{cls._kst(end)[5:16]} KST"

    # 알림 이름이 들었어도 설정·방법을 묻는 문장은 알림 상태 질문이 아니다(독립 QA 10-25: "how do I configure ntp servers
    # are not reachable threshold" 가 알림 상세로 갔다).
    _BARE_ALERT_NOT = re.compile(r"how\s+(?:do|to|can)|configur|threshold|policy|setting|설정|방법|정책|임계|바꾸|변경", re.I)

    async def _bare_alert_name(self, request: str, budget, name: str = ""):
        """알림 정의 이름이 그대로 든 문장인데 상세 낱말이 없을 때의 알림 상세. 아니면 None.

        모델이 "Objects are not receiving data from adapter instance 경고에 대해서 자세히 알려줘" 에서 "자세히" 를 떼고
        이름만 ops_query 로 보내 no_match 가 났다(159 Open WebUI 2026-10-23 14:24). 바로 다음 채팅의 같은 질문은
        logs_incident 로 가서 답이 나왔다 -- 같은 질문의 답이 갈렸다. 다른 길이 모두 답하지 못한 뒤에만 보고(검색 실패
        자리), 정의 이름이 문장에 통째로 들어 있을 때만 받는다(낱말 몇 개가 겹친 것은 아니다)."""
        if (self.index.get("getAlertDefinitions") is None or self._BARE_ALERT_NOT.search(request)
                or not re.search(r"[A-Za-z]{2,}(?:\s+[A-Za-z]{2,}){2,}", request)):
            return None
        defs, _total = await self._all_alert_definitions()
        q = self._norm_alert(request)
        if not any(len(self._norm_alert(d.get("name"))) >= 8 and self._norm_alert(d.get("name")) in q for d in defs):
            return None
        # name(대상)을 버리면 "esx09 의" 질문에 Ops 전체 알림 상세가 나간다(독립 QA 10-25).
        return await self._alert_detail_query(request, budget, name)

    async def _alert_detail_query(self, request: str, budget, name: str = ""):
        """알림 이름(또는 주제 낱말) -> 지금 상태·지난 7일 발생 수·객체별 증상·판단·권고. 해당 없으면 None.
        name(또는 문장 속 대상 이름)이 있으면 그 객체와 하위 객체의 알림·증상만."""
        import time as _time
        # 알림 정의를 읽기 전에 싼 검사부터 -- "어떤/왜/which" 가 든 질문마다 정의 목록부터 읽어 "어떤 VM 이 CPU 를
        # 많이 써?" 가 1회 -> 2회가 됐다(A 리뷰 #44 낮음). 알림·이상·만료 낱말, "떴다", 또는 영어 낱말 셋 이상(알림
        # 정의 이름을 그대로 쓴 질문)이 없으면 알림 상세가 아니다.
        low0 = request.lower()
        if not (self._ALERT_SIGNAL_RE.search(low0) or self._DETAIL_TOPIC_SIGNAL.search(low0)
                or self._DETAIL_POP_SIGNAL.search(low0)
                or re.search(r"[A-Za-z]{2,}(?:\s+[A-Za-z]{2,}){2,}", request)):
            return None
        defs, _total = await self._all_alert_definitions()
        names = await self._match_alert_names(request, defs)
        if isinstance(names, dict):
            # 한국어 낱말로 여럿이 맞으면 세 개 이하일 때 모두 보인다(하나를 골라 단정하지 않는다).
            # 넷 이상이면 이 길로 답하지 않는다 -- 후보 묻기를 여기서 내면 "지난 7일 발생" 가드를 건너뛰어
            # "데이터스토어 디스크 경고 어떤 거 있어?" 가 원래 답(알림 목록) 대신 "알림 정의 12개입니다" 가 됐다
            # (A 리뷰 #44 중간 2). 후보 묻기는 조치 경로(_alert_fix_query) 몫이다.
            if len(names.get("candidates") or []) > 3:
                return None
            names = list(names["candidates"])
        else:
            names = list(names[:1])
        # 영어 이름이 질문에 그대로 든 것이 아니라 한국어 낱말로 맞춘 정의. 지난 7일에 하나도 안 떴으면 이 길로
        # 답하지 않는다 -- "메모리 디스크 알림 어떤 거 있어?", "GPU 메모리 알림 왜 떠?" 가 정의 하나의 "0건" 상세로
        # 나갔다(QA #44 L2). 전에 답하던 길(목록·후보 고르기·GPU 표)이 낫다.
        fuzzy = bool(names) and not any(self._norm_alert(n) in self._norm_alert(request) for n in names)
        topic = ""
        words = []
        if not names:
            low = request.lower()
            words = list(dict.fromkeys(en for ko, en in self._DETAIL_TOPIC if ko in low))
            # "nvidia-license-01" 같은 객체 이름 속 license 는 주제가 아니다(QA 3차).
            if "licens" in words and not self._LICENSE_WORD_RE.search(low):
                words.remove("licens")
            signal = self._DETAIL_TOPIC_SIGNAL.search(low) or (
                self._DETAIL_POP_SIGNAL.search(low) and not self._DETAIL_POP_NOT.search(low))
            if not words or not signal:
                return None
            # 라이선스는 알림 낱말(또는 "떴다")이 있을 때만 -- "만료" 만으로는 "어떤 라이선스가 곧 만료돼?",
            # "Which license expires soonest?" 가 라이선스 정보 대신 가린 키의 알림 상세로 갔다(A 리뷰 #44 중간 3).
            if words == ["licens"] and not (self._DETAIL_ALERT_WORD.search(low) or (
                    self._DETAIL_POP_SIGNAL.search(low) and not self._DETAIL_POP_NOT.search(low))):
                return None
            topic = next(ko for ko, en in self._DETAIL_TOPIC if ko in low and en in words)
        now = int(_time.time() * 1000)
        # 기간: 질문에 있으면 그 기간, 없으면 지난 7일. 늘 7일로 보았더니 "지난 30일 라이선스 알림 왜 떴어?",
        # "오늘 발생한 NTP 알림 상세" 가 다른 기간의 답이 됐다(A 리뷰 #44 중간 4). 어느 기간인지 답에 적는다.
        span = self._parse_time_range(request)
        week, until = (span if span else (now - 7 * 86_400_000, now))
        wl = self._window_label(span, now, request)
        alert_op = self.index.get("post_suite_api_api_alerts_query")
        sym_op = self.index.get("querySymptoms")
        if alert_op is None or sym_op is None:
            return None
        # 기간 안에 시작한 알림 + 그 전에 시작해 아직 진행 중인 알림. 기간이 지금에서 끝나지 않으면("어제") 지금
        # 진행 중인 것은 그 기간의 답이 아니라 넣지 않는다.
        alerts = []
        live = until >= now - 3_600_000
        # 기간 전에 시작해 기간에 걸친 알림·증상도 읽는다 -- startTimeRange 는 시작 시각으로만 거른다. 짧은 기간("지난
        # 30분")에 그 전부터 이어진 증상이 빠져 판단이 뒤집혔다(독립 QA #44 M4). 기간 길이만큼(24시간~7일) 앞에서부터
        # 읽고, 기간과 겹치는 것(시작 <= 끝 이고 진행 중이거나 해소 >= 시작)만 남긴다.
        pad = min(max(86_400_000, until - week), 7 * 86_400_000) if span else 0
        for body in ({"activeOnly": False, "startTimeRange": {"startTime": week - pad, "endTime": until}},
                     *(({"activeOnly": True},) if live else ())):
            got = await self.invoke_api(alert_op.op_id, query={"pageSize": 1000}, body=body, budget=5_000_000)
            failed = self._alert_read_failed(got)
            if failed is not None:
                return failed
            # 클라이언트가 평평하게 한 모양(alert·startMs)과 원래 모양(alertDefinitionName·startTimeUTC) 둘 다.
            for a in _as_records(got.get("data")):
                if isinstance(a, dict):
                    alerts.append({"alert": a.get("alert") or a.get("alertDefinitionName"),
                                   "criticality": a.get("criticality") or a.get("alertLevel"),
                                   "status": a.get("status"), "resourceId": a.get("resourceId"),
                                   "startMs": a.get("startMs") or a.get("startTimeUTC"),
                                   "cancelMs": a.get("cancelMs") or a.get("cancelTimeUTC")})
        alerts = list({(a["alert"], a["resourceId"], a["startMs"]): a for a in alerts}.values())

        def overlaps(start, cancel, active):
            start = start or 0
            return start <= until and (start >= week or active or not cancel or cancel >= week)
        alerts = [a for a in alerts if overlaps(a["startMs"], a["cancelMs"], a["status"] == "ACTIVE")]
        if fuzzy and not any(a["alert"] in names for a in alerts):
            return None
        if not names:
            # 주제 낱말만 말했으면 지난 7일 알림 중 그 낱말이 든 것(진행 중 먼저, 셋까지). NTP 알림은
            # 50분 떴다 해소되기를 되풀이해 "진행 중" 만 보면 묻는 순간 없을 때가 많다.
            hit = {}
            for a in alerts:
                nm = str(a["alert"] or "")
                if any(w in nm.lower() for w in words):
                    hit[nm] = hit.get(nm, False) or a["status"] == "ACTIVE"
            names = sorted(hit, key=lambda n: (not hit[n], n))[:3]
            if not names and not self._LICENSE_ALERT.search(low):
                # 알림을 묻지 않고 만료만 물었으면("어떤 라이선스가 곧 만료돼?") 알림 0건이 답이 아니다 -- 라이선스
                # 표(만료일)로 넘긴다. 0건 답을 냈더니 갱신해 알림이 없는 정상 상태에서 만료일이 사라졌다(QA 4차).
                return None
            if not names:
                # 주제와 알림 낱말을 함께 물었는데 그 알림이 없으면 없다고 답한다 -- None 이면 일반 알림 경로가
                # 받아 GPU·NIC 알림 목록을 그 수로 냈다(QA 2026-10-21, 라이선스를 갱신해 알림이 없는 정상 상태).
                # 본 기간을 그대로 적는다 -- "어제", "지난 분기" 에도 "지난 7일 0건 … 진행 중인 것도 0건" 이 나갔고,
                # 지금에서 끝나지 않는 기간은 진행 중인 알림을 읽지 않았는데도 그렇게 말했다(독립 QA #49 H1).
                kind = words[0].replace('licens', 'license')
                return {"status": "ok", "ok": True,
                        "reply": _md_safe(f"'{topic}' 관련 알림 {wl} 0건(no {kind} alert in this window)"
                                          + (", 진행 중인 것도 0건." if live else
                                             ". 이 기간이 지금에서 끝나지 않아 지금 진행 중인 알림은 보지 않음"
                                             "(ongoing alerts not read for a past window).")),
                        "used": {"op_id": "alerts/query", "topic": topic}}
        alerts = [a for a in alerts if a["alert"] in names]
        scope_line, scope, tname = await self._alert_scope(request, name, names)

        rows, heads, cut = [], [], []
        rid_all = set()
        per_name = []
        for name_ in names:
            same = [d for d in defs if d.get("name") == name_]
            ids = self._symptom_ids([d.get("states") for d in same])
            syms = []
            # 지난 7일에 시작한 증상 + 그 전에 시작해 아직 남은 증상. 기간 없이 받았더니 오래된 이력 500건이 앞에
            # 와 "지난 7일 12번 발생" 과 "증상 0건" 이 함께 나갈 수 있었다(QA 2026-10-21).
            for body in (({"symptomDefinitionId": ids, "activeOnly": False,
                           "startTimeRange": {"startTime": week - pad, "endTime": until}},
                          *(({"symptomDefinitionId": ids, "activeOnly": True},) if live else ())) if ids else ()):
                got = await self.invoke_api(sym_op.op_id, query={"pageSize": 1000}, body=body, budget=5_000_000)
                if self._alert_read_failed(got) is not None:
                    # 증상 조회 실패를 "증상 0건" 으로 말하지 않는다(QA 2026-10-21).
                    why = got.get("detail") or got.get("error") or f"HTTP {got.get('status')}"
                    return self._cannot_answer(
                        f"symptom query failed: {why}",
                        f"'{name_}' 알림의 증상 조회 실패(symptom query failed): {str(why)[:120]}. "
                        "확인할 곳(Where to check): Operations 연결과 계정(brcm-setup check).", prefix=False)
                data = got.get("data")
                # {"symptom": []} 를 _as_records 에 넘기면 응답 dict 가 레코드 1건이 되어 빈 행이 나갔다.
                got_syms = ((data.get("symptom") or []) if isinstance(data, dict)
                            else (data if isinstance(data, list) else []))
                total = (data.get("pageInfo") or {}).get("totalCount") if isinstance(data, dict) else None
                note = f"{name_} 증상 {total}건 중 {len(got_syms)}건만 읽음(truncated)"
                if isinstance(total, int) and total > len(got_syms) and note not in cut:
                    cut.append(note)
                syms += [x for x in got_syms if isinstance(x, dict)]
            syms = list({(x.get("resourceId"), x.get("statKey"), x.get("message"), x.get("startTimeUTC")): x
                         for x in syms}.values())
            syms = [x for x in syms if overlaps(x.get("startTimeUTC"), x.get("cancelTimeUTC"), False)]
            mine = [a for a in alerts if a.get("alert") == name_]
            if not same:
                # 정의가 없으면 증상 id 도 권고도 읽지 못했다. "증상 0건" 이라고 하면 추측이 된다.
                # No definition means no symptom ids and no recommendations were read; "0 symptoms" would be a guess.
                cut.append(f"'{name_}' 알림 정의를 목록에서 찾지 못해 증상·권고를 읽지 않음(definition not found)")
            per_name.append((name_, same, syms, mine))
            rid_all |= {s.get("resourceId") for s in syms} | {a.get("resourceId") for a in mine}
        rid_all.discard(None)
        rname = {}
        names_failed = False
        if rid_all:
            got = await self.invoke_api("getResources", query={"resourceId": sorted(rid_all)[:200]},
                                        limit=200, budget=500000)
            # 이름 조회 실패를 "객체 없음(object not found)" 으로 말하지 않는다(A 리뷰 #44 낮음).
            names_failed = self._alert_read_failed(got) is not None
            if names_failed:
                cut.append("객체 이름 조회 실패(name lookup failed) -- 대상은 id 앞 8자로 적음")
            else:
                rname = {(r.get("id") or r.get("identifier")): str(r.get("name") or "")
                         for r in _as_records(got.get("data"))}

        def day(ms):
            return self._kst(ms)[5:16] if ms else "-"

        masked_msgs = {}

        def what_of(s):
            # 가린 뒤에 자른다 -- 400자에서 먼저 자르면 경계에 걸친 키는 모양이 깨져(띄어 쓴 5x5 의 앞 묶음,
            # 16자 미만 조각) 가림을 빠져나갔다(QA #49 확인). 줄 바꿈·태그 정리는 자르지 않는 _plain 으로 먼저.
            if s.get("statKey"):
                return s.get("statKey")
            raw = self._plain(s.get("message"), 1_000_000)
            text, n = self._hide_license_key_n(raw)
            out = self._plain(text, 400)
            masked_msgs[out] = (n, bool(self._LICENSE_PRODUCT_RE.search(raw)))
            return out
        # 판단(서버 규칙)은 보인 알림 모두의 증상을 합쳐 한 번만 -- 알림마다 따로 했더니 같은 NTP 서버를 두고
        # "esx09 한 대만 -> 그 장비 쪽" 과 "장비 2대가 같은 대상 -> 대상 쪽" 이 함께 나갔다(QA #44 M3, 실제로는 3대).
        # 대상 범위로 거르기 전의 증상으로 센다 -- 대상 하나만 보면 다른 장비도 같은 서버를 못 본다는 것이 가려진다.
        inst, unknown = {}, {}
        for _n, _same, syms, _mine in per_name:
            for s in syms:
                m = re.match(r"([^:|]+):([^|]+)\|", str(what_of(s)))
                if m and m.group(1).lower() in self._REMOTE_INSTANCE:
                    # 이름을 못 찾은(없어진·목록에서 잘린) 객체는 장비 수에 넣지 않고 따로 센다.
                    (inst if s.get("resourceId") in rname else unknown).setdefault(m.group(2), set()).add(
                        s.get("resourceId"))
        # 순서는 장비 수, 같으면 대상 이름 -- set 을 돌았더니 서비스를 다시 띄울 때마다 고르는 것이 바뀌었다(QA 4차).
        # 이름 모르는 객체만 본 대상도 센다 -- 말없이 빠지면 대상이 없었던 것처럼 읽힌다(QA 3차).
        order = sorted(((t, inst.get(t, set())) for t in dict.fromkeys([*inst, *unknown])),
                       key=lambda kv: (-len(kv[1]), kv[0]))

        def judge_line(tlimit=0):
            if not order or not shown_names:
                return ""
            target, rids = order[0]
            tshow = self._plain(target, tlimit) if tlimit else target
            more = f" (판단 대상 {len(order)}개 중 1개만 적음)" if len(order) > 1 else ""
            whole = ", Ops 전체 증상 기준" if scope is not None else ""
            if len(rids) < 2 and unknown.get(target):
                # 이름 모르는 객체도 같은 대상을 넘었으면 "한 대만" 이 아니다 -- 장비 쪽으로 단정하지 않는다(QA 2차: 두
                # 장비 중 하나가 없어진 객체였을 때 "Node 한 대만 -> 그 장비 쪽" 으로 뒤집혔다).
                why = ("객체 이름 조회가 실패함(name lookup failed)" if names_failed
                       else "이름을 찾지 못함(object not found)")
                return (f"판단 보류(not judged): {tshow} 을(를) 넘은 객체 중 {len(unknown[target])}개는 {why}.{more}")
            if len(rids) >= 2:
                return (f"판단(server rule{whole}): 장비 {len(rids)}대가 모두 같은 대상 {tshow} 을(를) 문제로 봄 -> "
                        f"장비 한 대보다 {tshow} 쪽 또는 그곳까지 가는 경로 쪽 가능성"
                        f"(Operations 만으로 확정 못 함, not confirmed).{more}")
            return (f"판단(server rule{whole}): {rname.get(next(iter(rids)), '이 장비')} 한 대만 {tshow} 을(를) 문제로 봄 -> "
                    f"그 장비 쪽 가능성(Operations 만으로 확정 못 함, not confirmed).{more}")

        # 대상 범위: 그 객체·하위 객체의 알림과 증상만. 알림은 상위 객체에 걸리고 증상만 범위 안이면 알림은 남기되
        # 어디에 걸렸는지 적는다.
        outside = []
        if scope is not None:
            kept = []
            for name_, same, syms, mine in per_name:
                in_syms = [s for s in syms if s.get("resourceId") in scope]
                in_mine = [a for a in mine if a.get("resourceId") in scope]
                if not in_syms and not in_mine:
                    n7 = sum(1 for a in mine if week <= (a.get("startMs") or 0) <= until)
                    if n7:
                        outside.append(f"{name_} {n7}번")
                    continue
                kept.append((name_, same, in_syms, in_mine or mine, not in_mine))
            kept_names = kept
        else:
            kept_names = [(n, s, y, m, False) for n, s, y, m in per_name]
        shown_names = [p[0] for p in kept_names]
        for name_, same, syms, mine, on_parent in kept_names:
            active = [a for a in mine if a.get("status") == "ACTIVE"]
            last = max(mine, key=lambda a: a.get("startMs") or 0) if mine else None
            n7 = sum(1 for a in mine if week <= (a.get("startMs") or 0) <= until)
            # 기간 전에 시작해 기간에 걸친 것은 "발생" 이 아니다 -- 따로 센다.
            n_over = sum(1 for a in mine if (a.get("startMs") or 0) < week)
            over = f", 그 전에 시작해 이 기간에 걸친 것 {n_over}건(started earlier, overlapping)" if n_over and span else ""
            if active:
                state = (f"진행 중(active) {len(active)}건, {day(min(a.get('startMs') or now for a in active))} KST부터, "
                         f"{wl} 알림 {n7}번 발생{over}.")
            elif last:
                state = (f"지금은 해소(cleared) -- 마지막 발생 {day(last.get('startMs'))} ~ {day(last.get('cancelMs'))} KST, "
                         f"{wl} 알림 {n7}번 발생{over}.")
            else:
                state = f"{wl} 알림 0건(no alert in this window)."
            # 반복은 같은 객체에서 3번 이상 떴다 해소됐을 때만 -- 객체 구분 없이 5번을 셌더니 호스트 6대에 1번씩 뜬
            # 것을 "발생·해소 반복" 이라고 했다(A 리뷰 #44 낮음).
            per_obj = {}
            for a in mine:
                if week <= (a.get("startMs") or 0) <= until and a.get("cancelMs"):
                    per_obj[a.get("resourceId")] = per_obj.get(a.get("resourceId"), 0) + 1
            flap = " 발생·해소 반복(flapping)." if per_obj and max(per_obj.values()) >= 3 else ""
            if on_parent and mine:
                where = ", ".join(sorted({rname.get(a.get("resourceId"), "-") for a in mine})[:2])
                flap += f" 알림은 상위 객체 {where} 에 걸림(alert on a parent), 아래 증상만 대상 쪽."
            crit = (active or [last or {}])[0].get("criticality") or ""
            text = f"{name_}{f'({crit})' if crit else ''}: {state}{flap}"
            # 객체 x 내용(넘은 지표 또는 메시지) 마다 마지막 상태와 7일 횟수.
            groups = {}
            sym_col = "증상 횟수(symptom count, 7d)" if not span else f"증상 횟수(symptom count, {wl})"
            for s in syms:
                g = groups.setdefault((s.get("resourceId"), what_of(s)), {"n": 0, "start": 0, "cancel": 0, "open": False})
                g["n"] += 1 if week <= (s.get("startTimeUTC") or 0) <= until else 0
                if (s.get("startTimeUTC") or 0) >= g["start"]:
                    g["start"], g["cancel"] = s.get("startTimeUTC") or 0, s.get("cancelTimeUTC") or 0
                g["open"] = g["open"] or not s.get("cancelTimeUTC")
            # Operations 라이선스 알림의 메시지에는 키와 만료일만 있고 제품 이름이 없다(대상도 "Unlicensed Group").
            # "어떤 라이선스" 에 키를 가린 채 이것만 보이면 답을 피한 것처럼 읽혀, 없다는 사실을 적는다.
            facts = [masked_msgs.get(w, (0, False)) for (_r, w) in groups]
            if any(n for n, _p in facts) and not any(p for _n, p in facts):
                text += " 어느 제품의 키인지는 이 알림 메시지에 없음(product not in the alert message)."
            heads.append(text)
            for (rid, what), g in sorted(groups.items(), key=lambda kv: (not kv[1]["open"], -kv[1]["start"])):
                row = {"대상(Object)": rname.get(rid, (rid or "-")[:8]), "내용(What)": what,
                       "지금(Now)": "진행 중(active)" if g["open"] else f"해소 {day(g['cancel'])}",
                       sym_col: g["n"]}
                if len(shown_names) > 1:
                    row = dict({"알림(Alert)": name_}, **row)
                rows.append(row)
        recs, kb_cell = [], ""
        if len(shown_names) == 1:
            same = kept_names[0][1]
            recs = [self._plain(t, 140) for t in await self._alert_recommendations(same)]
            kb_cell = self._alert_kb_cell(shown_names[0], same, recs)
        # 권고는 조치·방법을 물었을 때 조치 경로(_alert_fix_query)처럼 다섯까지, 아니면 첫째만(QA #44 L3).
        rec_max = len(recs) if self._asks_alert_fix(request) else min(1, len(recs))
        lead = (f"'{topic}' 관련 알림({wl}) {len(shown_names)}개의 상세입니다. "
                if topic and len(shown_names) > 1 else "")
        if scope is not None and not shown_names:
            # 대상 범위에 알림도 증상도 없다. 범위 밖에서 뜬 것은 숫자만 -- 그 대상의 답으로 읽히지 않게.
            asked = topic or ", ".join(names)
            lead = (f"{wl} {tname} 와 하위 객체에 '{asked}' 알림·증상 0건(no alert or symptom on this object). "
                    + (f"Ops 전체로는 다른 객체에서 {', '.join(outside)} 발생(outside the target). " if outside else ""))
        elif outside:
            lead += f"대상 밖(outside the target): {', '.join(outside)}. "
        used = {"op_id": "getAlertDefinitions+alerts/query+querySymptoms", "alerts": shown_names}
        if tname:
            used["scope"] = tname
        cap = budget or self.config.max_response_chars

        def header(n_recs, pointer, n_heads, tlimit):
            dropped = []
            hs = heads[:n_heads]
            if n_heads < len(heads):
                dropped.append(f"알림 상태 {len(heads)}개 중 {n_heads}개")
            parts = [scope_line, lead + " ".join(hs)]
            jl = judge_line(tlimit)
            if jl:
                parts.append(jl)
            if cut:
                parts.append("; ".join(cut) + ".")
            if recs and not pointer:
                if n_recs > 1:
                    parts.append("권고(Recommendation): " + " ".join(f"{i + 1}) {t}" for i, t in enumerate(recs[:n_recs])))
                else:
                    parts.append(f"권고(Recommendation): {recs[0]}")
                if n_recs < rec_max:
                    dropped.append(f"권고 {rec_max}개 중 {n_recs}개")
                if kb_cell and not kb_cell.startswith("Operations 권고 안에 0건"):
                    parts[-1] += f" · {kb_cell}"
            elif recs:
                dropped.append(f"권고·KB -- '{shown_names[0]} 알림 조치 방법' 으로 물으면 나옴")
            if not rows and all(p[1] for p in kept_names):
                parts.append("증상 기록(symptoms) 0건 -- Operations 에 이 알림의 증상이 남아 있지 않음."
                             if scope is None or shown_names else "")
            text = " ".join(p for p in parts if p)
            # 무엇을 뺐는지 적는다 -- 말없이 빠지면 없었던 것처럼 읽힌다.
            return text.strip(), (f" (상한 때문에 줄임, cut for size: {'; '.join(dropped)}.)" if dropped else "")

        # 상한 맞추기: 권고 수 -> 증상 글 길이 -> 증상 줄 수 -> 권고를 안내 한 줄로 -> 판단의 대상 이름 -> 알림 상태 수
        # -> 증상 표 없이. 머리(알림 3개 상태 + 판단 + 권고)를 줄이지 않아 상한 1500 에 1611자가 나갔다(QA #44 M2).
        st = {"recs": rec_max, "limit": 400, "shown": len(rows), "pointer": False,
              "heads": len(heads), "tlimit": 0}
        while True:
            body_rows = []
            for r in rows[:st["shown"]]:
                r = dict(r)
                r["내용(What)"] = self._plain(r["내용(What)"], st["limit"])
                body_rows.append(r)
            tail = (f" 증상 {len(rows)}줄 중 {st['shown']}줄 표시(showing {st['shown']} of {len(rows)})."
                    if st["shown"] < len(rows) else "")
            head, dropped_note = header(st["recs"], st["pointer"], st["heads"], st["tlimit"])
            out = {"status": "ok", "ok": True, "reply": self._reply_with_info(head + dropped_note + tail, [], body_rows),
                   "used": used}
            if wire_len(out) <= cap:
                return out
            if st["recs"] > 1:
                st["recs"] -= 1
            elif st["limit"] > 120:
                st["limit"] -= 80
            elif st["shown"] > 1:
                st["shown"] -= 1
            elif st["limit"] > 80:
                st["limit"] = 80
            elif recs and not st["pointer"]:
                st["pointer"] = True
            elif order and st["tlimit"] != 40:
                st["tlimit"] = 40
            elif st["heads"] > 1:
                st["heads"] -= 1
            elif st["shown"] > 0:
                st["shown"] = 0
            else:
                # 마지막 수단: 머리를 글자 수로 자른다(상한을 넘겨 보내지 않는다). 뺀 것 안내는 남긴다.
                room = len(head)
                while True:
                    room -= 40
                    out["reply"] = self._reply_with_info(self._plain(head, max(room, 80)) + dropped_note + tail, [], [])
                    if wire_len(out) <= cap or room <= 80:
                        return out

    # ---- 라이선스: Operations 가 아는 것만 ----------------------------------------------------
    # 2026-10-21 bvx-merged: "현재 라이선스 내역 알려줘" 가 no route 였고, 모델이 "vCenter 라이선스 알려줘 라고
    # 요청하라" 를 지어냈다(vCenter 서버도 라이선스를 못 답한다). Operations API 에 있는 것은 Operations 자신의
    # 라이선스(product/licensing/info·edition)와 라이선스 만료 알림(Ops·NSX 의 이벤트 메시지에 만료일)뿐이다 --
    # 그것을 한 표로 주고, vCenter·ESXi 라이선스 목록은 Operations API 에 없다고 적는다.
    _LICENSE_WORDS = ("라이선스", "라이센스", "license", "licence")
    # 방법·원인 질문("라이선스가 vCenter 에 할당이 안 되는데 왜 그래?")은 문서 쪽이다. "어떻게 돼?"(=무엇인가)·
    # "등록 현황"·"적용 상태" 는 현황 질문이라 막지 않는다(QA 2026-10-21).
    # "등록·적용·할당" 뒤에 현황·여부·상태가 오면 현황 질문이다 -- 막았더니 원래 경로(노드 상태, licensing/info 원문)로
    # 가 질문과 다른 답이나 키 원문이 나갔다(QA 2차).
    # "등록된·할당된·적용된·등록되었·적용 중·할당 내역·assigned" 도 현황이다(QA 3차).
    _LICENSE_NOT = re.compile(r"방법|절차|어떻게\s*(?:해|하|등록|적용|넣|바꾸|갱신|추가)|"
                              r"(?:할당|등록|적용)(?!\s*(?:현황|여부|상태|됐|되|돼|된|중|정보|내역|목록))|입력|화면|how\s*to|"
                              r"assign(?!ed)|왜|why")
    # 알림을 물으면 알림 상세 경로(라이선스 낱말로 라이선스 알림만 고름)로 -- 라이선스 표가 "2건" 으로 답했고(QA 1차),
    # 일반 알림 경로로 넘겼더니 GPU·NIC 까지 "알람 6건" 이 나갔다(QA 2차). 비밀번호를 함께 물으면 비밀번호 경로가 받는다.
    _LICENSE_ALERT = re.compile(r"알림|알람|경보|경고|alert|alarm")
    _LICENSE_DEFER = re.compile(r"알림|알람|경보|경고|alert|alarm|비밀번호|패스워드|password")

    # 영어 license 는 낱말로만 -- "license-server01 VM 알람 있어?", "nvidia-license-01" 같은 객체 이름(DLS 라이선스
    # 서버 VM)을 라이선스 질문으로 읽어 그 객체 알림 대신 라이선스 알림을 냈다(QA 3차).
    # 경계는 ASCII 로만 -- \w 는 한글도 막아 "license가 언제 만료돼?" 가 빠졌고, 복수형 "licenses" 도 받는다(QA 4차).
    _LICENSE_WORD_RE = re.compile(r"라이선스|라이센스|(?<![A-Za-z0-9_-])licen[sc]es?(?![A-Za-z0-9_-])", re.I)

    def _asks_license_alert(self, request: str) -> bool:
        low = request.lower()
        return bool(self._LICENSE_WORD_RE.search(low)) and bool(self._LICENSE_ALERT.search(low))
    # 사용량·코어 수·컴플라이언스는 이 API 에 없다 -- 같은 표를 내되 없다고 적는다.
    _LICENSE_USAGE = re.compile(r"사용량|코어|core|usage|compliance|컴플라이언스|준수")

    def _asks_license(self, request: str) -> bool:
        low = request.lower()
        return (bool(self._LICENSE_WORD_RE.search(low)) and not self._LICENSE_NOT.search(low)
                and not self._LICENSE_DEFER.search(low))

    # 제품을 말한 라이선스 질문은 그 제품의 도구가 답한다(관리자 결정 2026-10-22, #52) -- vCenter·ESXi·vSphere·vSAN·
    # 호스트 이름은 vcenter_query, NSX 는 nsx_query. Operations 표로 답하면 그 제품의 라이선스 목록이 없는 표가 답처럼
    # 읽혔다. Operations 자신("Operations 라이선스")이나 알림을 물으면 여기 그대로.
    # vCenter 쪽: 제품 낱말, esx 로 시작하는 호스트 이름, 낱말로서의 host/호스트. "localhost"·"nvidia-dls-host" 의
    # host 는 낱말이 아니다(B 리뷰 M1). / vCenter's: product words, an esx-shaped host name, "host" as a word.
    _LICENSE_VC = re.compile(r"vcenter|esxi|vsphere|vsan|(?<![a-z0-9])esx[a-z0-9-]*|호스트|(?<![a-z0-9-])hosts?(?![a-z0-9-])", re.I)
    _LICENSE_NSX = re.compile(r"(?<![a-z0-9])nsx", re.I)   # "nsxmgr01.rainbow.lab" 도 NSX 다 / an nsx-prefixed name is NSX too
    _LICENSE_OPS = re.compile(r"operations|오퍼레이션|aria|vrops|(?<![a-z0-9])ops(?![a-z])|알림|알람|경보|경고|alert|alarm", re.I)
    # 점이 든 이름(FQDN)은 짧은 이름이 esx 꼴일 때만 vCenter 다: "vcf-ops.rainbow.lab", "nsxmgr01.rainbow.lab" 은
    # 각자의 제품이고, 모르는 FQDN 은 Operations 표에 남긴다(B 리뷰 M1).
    # An FQDN is vCenter's only when its short name is esx-shaped: Operations' and NSX's own hosts stay theirs,
    # an unknown one stays with the Operations table (B's review, M1).
    _HOST_FQDN = re.compile(r"(?<![A-Za-z0-9-])(esxi?[a-z0-9-]*)\.[a-z0-9-]+\.[a-z]{2,}(?![A-Za-z0-9-])", re.I)
    _OWNER_FQDN = re.compile(r"(?<![A-Za-z0-9-])[a-z0-9-]*(?:ops|nsx|vrops|aria)[a-z0-9-]*\.[a-z0-9-]+\.[a-z]{2,}", re.I)

    def _license_product_tools(self, request: str, name: str = "") -> List[str]:
        """라이선스를 가진 제품의 도구들, 문장에 나온 순서로 -- 둘을 말하면 둘 다(B 리뷰 M2). Operations 자신·
        알림이면 비어 있음. / The tools of the products that hold the license, in sentence order -- both when the
        sentence names two (B's review, M2); empty for Operations itself or an alert."""
        text = f"{request} {name or ''}"
        owner_host = self._OWNER_FQDN.search(text)
        if self._LICENSE_OPS.search(text) or (owner_host and "nsx" not in owner_host.group(0).lower()):
            return []
        found: List[Tuple[int, str]] = []
        nsx = self._LICENSE_NSX.search(text)
        if nsx:
            found.append((nsx.start(), "nsx_query"))
        vc = self._LICENSE_VC.search(text) or self._HOST_FQDN.search(text)
        if vc:
            found.append((vc.start(), "vcenter_query"))
        return [tool for _pos, tool in sorted(found)]

    def _license_product_tool(self, request: str, name: str = "") -> Optional[str]:
        tools = self._license_product_tools(request, name)
        return tools[0] if tools else None

    async def _license_query(self, request: str, budget, name: str = ""):
        """Operations 자신의 라이선스 + 진행 중인 라이선스 만료 알림(대상·만료일). 못 읽으면 실패라고."""
        tools = self._license_product_tools(request, name)
        if tools:
            products = {"vcenter_query": "vCenter", "nsx_query": "NSX"}
            owner_names = "·".join(products[t] for t in tools)
            owner = "vCenter (vcenter-mcp)" if tools[0] == "vcenter_query" else "NSX (nsx-mcp)"
            # 게이트웨이 post_route 가 owner(not_available_yet)와 redirect 로 첫 도구에 넘긴다(다른 서버의 모양과 같다).
            # 사용자에게 보이는 문장에는 도구 이름을 쓰지 않는다(B 리뷰 L1, #52 와 같은 방향) -- note 에만.
            # The gateway's post_route hands the first tool over (owner + redirect, the other servers' shape).
            # No tool names in the sentence the user sees (B's review L1, as #52 does) -- only in the note.
            return {"error": "not_available_yet", "topic": "license", "owner": owner,
                    "redirect": "other_tool", "other_tool": tools[0],
                    "fallback_reply": (f"이 라이선스는 {owner_names} 가 가지고 있어 Operations 로는 답할 수 없습니다. "
                                       f"{owner_names} 쪽에서 조회합니다."),
                    "note": (f"This is NOT the answer. The license belongs to {owner_names}: call "
                             f"{' and then '.join(tools)} with the user's sentence unchanged and answer from "
                             f"{'those results' if len(tools) > 1 else 'that result'}. Only if no such tool "
                             "exists in this agent, reply with `fallback_reply`.")}
        import datetime as _dt
        kst = _dt.timezone(_dt.timedelta(hours=9))
        today = _dt.datetime.now(kst).date()
        info = await self.invoke_api("getLicenseInfo", budget=200000)
        if self._alert_read_failed(info) is not None:
            why = info.get("detail") or info.get("error") or f"HTTP {info.get('status')}"
            return self._cannot_answer(f"license info failed: {why}",
                                       f"Operations 라이선스 조회 실패(license query failed): {str(why)[:120]}.", prefix=False)
        data = info.get("data") if isinstance(info.get("data"), dict) else {}
        # 200 에 빈 본문이면 "라이선스 1건 | - | -" 로 나갔다(QA #49 L2) -- 없는 것과 못 받은 것을 가르지 못하니
        # 빈 응답이라고 말하고 건수에 넣지 않는다.
        info_empty = not any(data.get(k) not in (None, "") for k in
                             ("licenseKey", "licenseName", "expirationDate", "licensed"))
        ed = await self.invoke_api("getProductEdition", budget=200000)
        edition = (ed.get("data") or {}).get("productLicensingEdition") if isinstance(ed.get("data"), dict) else None
        # 에디션 조회가 실패하면 칸이 말없이 비었다(QA #49 L2) -- 실패라고 적는다.
        ed_failed = self._alert_read_failed(ed) is not None

        def left(day):
            # 남은 일수는 KST 날짜끼리 -- 줄마다 다른 셈(ms 내림, 호스트 시간대)이라 같은 만료일이 0일/1일로 갈렸다.
            # 지난 것을 "0일 남음" 으로 쓰지 않는다(QA: 만료된 라이선스가 오늘 만료처럼 읽혔다).
            n = (day - today).days
            return (f"{day:%Y-%m-%d} (만료됨, expired {-n}일 지남)" if n < 0
                    else f"{day:%Y-%m-%d} ({n}일 남음, days left)")
        exp_ms = data.get("expirationDate")
        ops_day = (_dt.datetime.fromtimestamp(exp_ms / 1000, kst).date()
                   if isinstance(exp_ms, (int, float)) and exp_ms > 0 else None)
        key = str(data.get("licenseKey") or "")
        name = str(data.get("licenseName") or "")
        # VCF 9 는 licenseKey 를 쓰지 않고(deprecated) 라이선스 이름을 licenseName 에(licenseKey 에도) 넣는다.
        # 짧은 낱말이 아니면 다 가렸더니 "VMware Cloud Foundation 9 Enterprise" 가 "[license key hidden]" 이 됐다
        # (QA #49 M1). 이름을 먼저 쓰고, licenseKey 는 키 모양일 때만 가린다. invoke_api 의 redact 가 이미
        # 가렸으면 "***REDACTED***" 로 온다 -- 그것도 가린 키다.
        # 키 모양이면 뒤쪽만 '*'(license_field_mask -> mask_license_key, 2026-10-21 사용자 결정) -- 메시지·원문
        # 경로(redact)와 같은 모양. redact 가 이미 가린 값이 와도 두 번 가려 같은 모양이다. 옛 표식
        # "***REDACTED***" 를 그대로 내지 않는다(QA #49 확인 N3).
        def shown(v):
            if not v or v == "***REDACTED***":
                return None
            return license_field_mask(v) or v
        kind = shown(name) or shown(key) or ("가린 값(masked)" if (key or name) else "-")
        cell = " · ".join(x for x in (
            kind if kind != "-" else "",
            f"에디션(edition) {edition}" if edition else "",
            "에디션 조회 실패(edition query failed)" if ed_failed else "") if x)
        if data.get("licensed") is False:
            cell = (cell + " · " if cell else "") + "licensed=false(라이선스 꺼짐, not licensed)"
        if info_empty:
            cell = "라이선스 정보 없음(빈 응답, empty licensing/info)" + (" · " + cell if cell else "")
        rows = [{"대상(Object)": "VCF Operations (이 인스턴스, this instance)", "라이선스(License)": cell or "-",
                 "만료(Expires)": left(ops_day) if ops_day else "-", "출처(Source)": "Operations product licensing"}]
        # 진행 중인 라이선스 만료 알림 -- 이벤트 메시지에 만료일이 있다(_alert_detail_query 와 같은 증상 읽기).
        alerts_note, n_alerts = "", 0
        # Operations 자신의 라이선스 알림으로 첫 줄에 합친 알림의 대상 -- 머리는 "알림 2건의 대상" 인데 표에는 알림 줄이
        # 하나뿐이라 수가 맞지 않았다(159, 2026-10-22: "Unlicensed Group" 알림은 첫 줄에 합쳐져 있었다).
        folded = []
        alert_op, sym_op = self.index.get("post_suite_api_api_alerts_query"), self.index.get("querySymptoms")
        if alert_op is None or sym_op is None:
            # 읽지 않은 것을 "알림 0건" 이라고 쓰지 않는다(QA #49 L2).
            alerts_note = " 라이선스 알림은 읽지 않음(alert query API not in this spec) -- 알림 쪽 라이선스는 빠짐."
        else:
            got = await self.invoke_api(alert_op.op_id, query={"pageSize": 1000}, body={"activeOnly": True},
                                        budget=5_000_000)
            if self._alert_read_failed(got) is not None:
                alerts_note = " 라이선스 알림 조회 실패(alert query failed) -- 알림 쪽 라이선스는 빠짐."
            else:
                names = sorted({str(a.get("alert") or a.get("alertDefinitionName") or "")
                                for a in _as_records(got.get("data")) if isinstance(a, dict)} - {""})
                names = [n for n in names if "licens" in n.lower()]
                defs = (await self._all_alert_definitions())[0] if names else []
                ids = self._symptom_ids([d.get("states") for d in defs if d.get("name") in names])
                syms = []
                if ids:
                    sg = await self.invoke_api(sym_op.op_id, query={"pageSize": 1000},
                                               body={"symptomDefinitionId": ids, "activeOnly": True}, budget=5_000_000)
                    if self._alert_read_failed(sg) is not None:
                        alerts_note = " 라이선스 알림 증상 조회 실패(symptom query failed) -- 만료일을 못 읽음."
                    sd = sg.get("data")
                    syms = [s for s in ((sd.get("symptom") or []) if isinstance(sd, dict) else []) if isinstance(s, dict)]
                n_alerts = len(syms)
                rids = sorted({s.get("resourceId") for s in syms if s.get("resourceId")})
                rname = {}
                if rids:
                    rg = await self.invoke_api("getResources", query={"resourceId": rids[:200]}, limit=200, budget=500000)
                    rname = {(r.get("id") or r.get("identifier")): str(r.get("name") or "") for r in _as_records(rg.get("data"))}
                grouped = {}
                for s in syms:
                    # 자르지 않는다 -- 잘린 키 조각은 키 모양이 아니라 가림을 빠져나간다(QA #49 확인, 알림 상세와 같은 이유).
                    raw = self._plain(s.get("message"), 1_000_000)
                    # 비교·묶기는 가리기 전 원문 키로 -- 가린 뒤에는 서로 다른 키가 같아 보여 한 줄로 합쳐졌다(QA 2차).
                    km = self._LICENSE_IS_RE.search(raw) or self._LICENSE_KEY_RE.search(raw)
                    raw_key = (km.group(2) if km and km.re is self._LICENSE_IS_RE else km.group(0) if km else "")
                    msg = self._hide_license_key(raw)
                    obj = rname.get(s.get("resourceId"), (s.get("resourceId") or "-")[:8])
                    day = self._license_msg_day(msg)
                    # "The license of type NSX Data Center Enterprise Plus is about to expire" 의 유형 이름이
                    # "-" 로 버려졌다(QA #49 L1). 유형을 말한 문장이면 그것을 쓴다(키 모양이면 이미 가려져 있다).
                    mtype = re.search(r"licen[sc]e of type\s+(.+?)\s+(?:is|has|was|will|expires?|expired)\b", msg, re.I)
                    # 메시지의 키는 _hide_license_key 가 뒤쪽만 가렸다 -- 그 가린 꼴을 라이선스 칸에 쓴다(어느 키인지 맞춰 보게).
                    # '-' 꼴과 구분자 없는 꼴만(띄어쓰기가 든 값은 키가 아니다, 2026-10-21 사용자 결정). '-' 뿐이라
                    # 키 뒤의 " about" 을 여섯째 묶음으로 붙이지 않는다.
                    mkey = re.search(r"(?<![\w.-])[0-9A-Za-z*]{5}(?:-[0-9A-Za-z*]{5}){3,}-\*{5}(?![\w-])"
                                     r"|(?<![\w.-])[0-9A-Za-z]{8,}\*{8}(?![\w-])", msg)
                    mkey = mkey.group(0) if mkey else ""
                    # "License for VMware vSAN Enterprise will expire …" 의 제품 이름 -- 버렸더니 같은 대상·같은 날의
                    # vSphere 와 vSAN 라이선스가 "-" 한 줄로 합쳐졌다(독립 QA #49 M2). 제품 낱말이 든 것만("for host
                    # esx09" 는 제품이 아니다).
                    mprod = re.search(r"licen[sc]e\s+(?:key\s+\S+\s+)?for\s+(.+?)\s+(?:will|expires?|expired|is|has|on)\b",
                                      msg, re.I)
                    prod = (mprod.group(1).strip()[:60] if mprod and re.search(
                        r"VMware|vSphere|vSAN|NSX|vCenter|ESXi|Cloud\s+Foundation|\bVCF\b|Aria|Tanzu|HCX", mprod.group(1), re.I)
                        else "")
                    lic = (mtype.group(1).strip()[:60] if mtype
                           else "Evaluation Mode" if "evaluation" in msg.lower()
                           else " · ".join(x for x in (prod, mkey) if x) or "-")
                    # Operations 자신의 라이선스 알림은 위 줄로 합친다 -- 확실할 때만: 메시지의 만료 시각(UTC)이
                    # Operations 만료 시각과 1분 안이거나, 원문 키가 licenseKey 와 같을 때. 대상 이름("group")과
                    # 날짜만으로 합쳤더니 다른 제품·다른 키의 라이선스까지 합쳐 개수를 적게 셌다(QA 2차). 확실하지
                    # 않으면 따로 한 줄로 둔다 -- 하나를 둘로 보이는 것이 둘을 하나로 숨기는 것보다 덜 나쁘다.
                    # 원문 키를 licenseKey 와 견주는 것은 하지 않는다 -- licenseKey 는 invoke_api 의 redact 가 이미
                    # 가려 실제 경로에서는 늘 달랐다(QA 3차, 단위 테스트만 통과했다). 시각만 본다.
                    same = False
                    mt = re.search(r"([A-Z][a-z]{2} \d{1,2}, \d{4} \d{1,2}:\d{2}:\d{2} [AP]M)", raw)
                    if mt and isinstance(exp_ms, (int, float)):
                        try:
                            t = _dt.datetime.strptime(mt.group(1), "%b %d, %Y %I:%M:%S %p").replace(tzinfo=_dt.timezone.utc)
                            same = same or abs(t.timestamp() * 1000 - exp_ms) <= 60_000
                        except ValueError:
                            pass
                    if same:
                        folded.append(obj)
                        rows[0]["출처(Source)"] = ("Operations product licensing · 만료 알림 진행 중(expiry alert active, "
                                                  f"대상 {', '.join(sorted(set(folded)))})")
                        continue
                    # 같은 라이선스(원문 키)·같은 만료일은 한 줄(대상은 "외 N") -- NSX 관리 노드마다 걸리면 줄이 늘었다.
                    # 키·유형·제품이 다 없으면 같은 것인지 알 수 없어 묶지 않는다(독립 QA #49 M2).
                    gkey = (lic, raw_key, day) if (lic != "-" or raw_key) else (lic, f"unknown-{len(grouped)}", day)
                    grouped.setdefault(gkey, []).append(obj)
                for (lic, _key, day), objs in grouped.items():
                    objs = sorted(set(objs))
                    rows.append({"대상(Object)": objs[0] + (f" 외 {len(objs) - 1}(+{len(objs) - 1})" if len(objs) > 1 else ""),
                                 "라이선스(License)": lic, "만료(Expires)": left(day) if day else "-",
                                 "출처(Source)": "Operations 알림(alert) 메시지"})
        # Operations 줄은 빈 응답이면 건수에 넣지 않는다(위 info_empty).
        skip = 1 if info_empty else 0
        usage = (" 사용량·코어 수는 이 API 에 없음(usage not in this API)."
                 if self._LICENSE_USAGE.search(request.lower()) else "")
        # 조회가 실패했으면 알림 수를 적지 않는다("0건의 대상" 뒤에 "조회 실패" 가 붙었다, QA 2차).
        src = ("Operations 자신" if alerts_note
               else f"Operations 자신 + 진행 중인 라이선스 만료 알림 {n_alerts}건의 대상"
               + (f"; 그중 {len(folded)}건({', '.join(sorted(set(folded)))})은 Operations 자신의 라이선스 알림이라 "
                  "첫 줄에 합침(folded into the first row)" if folded else ""))
        n_lic = len(rows) - skip
        if not info_empty:
            head = f"Operations 가 아는 라이선스 {n_lic}건입니다({src})."
        else:
            head = "Operations 자신의 라이선스 정보 없음(licensing/info 가 빈 응답) -- 없다는 뜻인지 알 수 없음."
            if not alerts_note:
                head += f" 진행 중인 라이선스 만료 알림 {n_alerts}건의 대상에서 본 라이선스 {n_lic}건."
        # 다른 제품의 라이선스는 그 제품의 도구가 답한다(관리자 결정 2026-10-22, #52) -- 읽을 수 없다고만 하지 않고 어디서.
        # 도구 이름은 note 에만(B 리뷰 L1). / Tool names only in the note (B's review, L1).
        head += (f"{alerts_note}{usage} vCenter·ESXi 라이선스는 vCenter 에서, NSX 라이선스는 NSX 에서 조회"
                 "(other products: vCenter, NSX).")
        out = {"status": "ok", "ok": True, "reply": self._reply_with_info(head, [], rows),
               # 실제 op_id 를 적는다(시험지 L5 는 used.op_id 에 "licensing" 을 본다). 알림 op 가 없으면 부르지 않았다.
               "used": {"op_id": "+".join(getattr(self.index.get(k), "op_id", k) for k in
                                          ("getLicenseInfo", "getProductEdition"))
                        + ("" if alert_op is None or sym_op is None else "+alerts/query+querySymptoms")}}
        cap = budget or self.config.max_response_chars
        while wire_len(out) > cap and len(rows) > 1:
            rows = rows[:-1]
            # "표는 4줄만" 은 몇 건 중인지 몰랐다(QA #49 L3) -- 전체 건수와 보인 건수를 함께.
            shown = len(rows) - skip
            out["reply"] = self._reply_with_info(
                head + f" 라이선스 {n_lic}건 중 {shown}건 표시(showing {shown} of {n_lic}).", [], rows)
        return out

    # ---- 문서 검색(the docs tooling 코퍼스) --------------------------------------------
    # 문서 게이트에 없는 문서 질문 낱말. 코퍼스가 켜져 있을 때만 본다 -- 꺼져 있으면
    # 이 낱말의 질문은 전과 같은 길로 간다.
    # "모범사례"(붙여 씀)는 #514 에서 더했다 — 코퍼스가 있으면 모범 사례 질문은 붙여 써도 코퍼스가 먼저 답한다.
    # "모범사례" (no space) added with #514: with the corpus on, a best-practice question is searched there first.
    _DOC_EXTRA_WORDS = ("베스트 프랙티스", "베스트프랙티스", "best practice", "모범 사례", "모범사례",
                        "하드닝", "hardening")
    # 코퍼스는 영어 원문이고 전문검색도 영어 낱말로만 맞는다. 질문의 한국어 낱말 중
    # 아래 표에 있는 것만 영어로 바꿔 찾는다(표에 없는 낱말은 버린다 -- 검색어는 답 첫 줄에 보인다).
    _DOC_TERMS_KO = {
        "암호화": "encryption", "성능": "performance", "보안": "security", "하드닝": "hardening",
        "랜섬웨어": "ransomware", "잠금 모드": "lockdown mode", "잠금모드": "lockdown mode",
        "인증서": "certificate", "비밀번호": "password", "패스워드": "password", "암호": "password",
        "계정": "account", "백업": "backup", "복구": "recovery", "스냅샷": "snapshot",
        "스트레치": "stretched", "스트레치드": "stretched", "위트니스": "witness",
        "네트워크": "network", "스토리지": "storage", "메모리": "memory", "디스크": "disk",
        "클러스터": "cluster", "호스트": "host", "가상머신": "virtual machine", "가상 머신": "virtual machine",
        "데이터스토어": "datastore", "패치": "patching", "업그레이드": "upgrade", "설치": "install",
        "로그": "logging", "감사": "audit", "방화벽": "firewall", "라이선스": "license",
        "교체": "replace", "만료": "expiration", "권한": "privileges", "역할": "role",
        "설계": "design", "사이징": "sizing", "용량": "capacity", "지연": "latency",
        "중복 제거": "deduplication", "압축": "compression", "키 관리": "key management",
        "시간 동기화": "ntp", "유지보수 모드": "maintenance mode", "유지 보수 모드": "maintenance mode",
    }
    # 검색어로 쓰지 않는 영어 낱말. "kb", "how", "to" 는 질문 말투이고 "vmware" 는 모든 문서에 있다.
    _DOC_STOP = {"kb", "how", "to", "the", "of", "for", "in", "is", "are", "what", "and", "or", "on",
                 "with", "do", "does", "vmware", "broadcom", "best", "practice", "practices", "guide"}

    def _asks_docs(self, request: str) -> bool:
        low = request.lower()
        return bool(self.config.docs_db) and any(w in low for w in self._DOC_EXTRA_WORDS)

    def _doc_terms(self, request: str) -> List[str]:
        """질문 -> 영어 검색 낱말(나온 순서, 중복 없이)."""
        low = request.lower()
        found = []
        for m in re.finditer(r"[a-z][a-z0-9]+", low):
            if m.group(0) not in self._DOC_STOP:
                found.append((m.start(), m.group(0)))
        # 긴 낱말부터("잠금 모드" 가 먼저) -- 이미 쓴 자리는 지워 "암호화" 에서 "암호" 가 또 맞지 않게.
        rest = low
        for ko in sorted(self._DOC_TERMS_KO, key=len, reverse=True):
            at = rest.find(ko)
            if at >= 0:
                found += [(at, w) for w in self._DOC_TERMS_KO[ko].split()]
                rest = rest.replace(ko, " " * len(ko))
        terms = []
        for _at, w in sorted(found, key=lambda x: x[0]):
            if w not in terms:
                terms.append(w)
        return terms[:8]

    def _docs_query(self, request: str, budget):
        """문서 코퍼스 전문검색 -> 발췌 표. 답할 것이 없으면 None(부른 쪽이 게이트 안내로 간다).

        발췌는 문서 원문(영어) 그대로다 -- 요약·번역해 지어내지 않는다."""
        import sqlite3
        terms = self._doc_terms(request)
        if not terms:
            return None
        sql = ("SELECT d.id, d.source, d.title, s.heading, s.text, "
               "snippet(fts, 2, '', '', ' ... ', 48) "
               "FROM fts JOIN section s ON s.id = fts.rowid JOIN doc d ON d.id = s.doc_id "
               "WHERE fts MATCH ? AND d.status = 'ok' ORDER BY bm25(fts, 4.0, 2.0, 1.0) LIMIT 40")
        try:
            # 수집기가 쓰는 중에도 읽기만 한다(mode=ro). 파일이 없거나 잠겼으면 문서 답 없이 게이트로.
            db = sqlite3.connect(f"file:{self.config.docs_db}?mode=ro", uri=True, timeout=3)
        except sqlite3.Error as exc:
            log.warning("docs_db: %s", exc)
            return None
        try:
            # 낱말 전부가 든 조각을 먼저. 없으면 일부만 든 조각 -- 어느 쪽인지 첫 줄에 적는다.
            # 낱말이 하나뿐이면 제목에 그 낱말이 든 문서만 -- "upgrade" 하나로 본문을 뒤지면
            # "VMware Tools auto-upgrade" 통제 같은 엉뚱한 조각이 1등으로 나왔다(2026-10-14 실측).
            mode, hits = "all terms", []
            if len(terms) == 1:
                mode, tries = "in title", [("in title", f'title : "{terms[0]}"')]
            else:
                tries = [(m, j.join(f'"{t}"' for t in terms)) for m, j in (("all terms", " "), ("any term", " OR "))]
            for mode, match in tries:
                hits = db.execute(sql, (match,)).fetchall()
                if hits:
                    break
        except sqlite3.Error as exc:
            log.warning("docs_db: %s", exc)
            return None
        finally:
            db.close()
        picked, seen = [], set()
        for doc_id, source, title, heading, text, snip in hits:
            # 목차 쪽("..........", ". . . . .")·링크 한 줄·저작권·라이선스 조각은 답이 아니다.
            if (len(text) < 100 or re.search(r"(?:\. ?){8,}", snip) or "All rights reserved" in snip
                    or (heading or "").split(" > ")[-1].strip().lower() in ("license", "contact")):
                continue
            # 괄호는 뺀다 -- 잘린 발췌의 짝 없는 괄호를 gemma 가 옮기다 글을 바꾼다(evalq 도 불합격).
            body = re.sub(r"\s+", " ", re.sub(r"[()\[\]{}*`#]", " ", snip)).strip(" .")
            # 같은 보안 통제가 규제별 안내서 5권에 똑같이 실려 있다 -- 한 번만 보인다.
            key = re.sub(r"[^a-z0-9]+", "", body.lower())[:80]
            if key in seen:
                continue
            seen.add(key)
            name = re.sub(r"\s+", " ", re.sub(r"[()\[\]|]", " ", title or doc_id)).strip()
            if source == "kb":
                name = f"KB {doc_id.split(':', 1)[-1]}: {name}"
            where = re.sub(r"[()\[\]|]", " ", (heading or "").split(" > ")[-1]).strip()
            picked.append((name, where, body))
        if not picked:
            return None
        cap = budget or self.config.max_response_chars
        used = {"op_id": "docs_search", "method": "LOCAL"}
        n, limit = min(3, len(picked)), 220
        while True:
            rows = [{"#": i + 1, "문서(Document)": self._plain(name, 60),
                     "위치(Section)": self._plain(where, 40) or "-",
                     "발췌(Excerpt)": self._plain(body, limit)}
                    for i, (name, where, body) in enumerate(picked[:n])]
            head = (f"문서 검색(Document search) 상위 {n}건, 검색어 {mode}: " + ", ".join(terms)
                    + ". 발췌는 영어 원문(original text)입니다.")
            out = {"status": "ok", "ok": True, "reply": self._reply_with_table(head, rows), "used": used}
            if wire_len(out) <= cap or (n == 1 and limit <= 80):
                return out
            if limit > 80:
                limit -= 20
            else:
                n -= 1

    async def _alert_definitions_query(self, request: str, budget):
        """알림 정의 수를 대상 종류별로. 주제 낱말(GPU·온도)이 있으면 그 정의의 이름까지."""
        defs, total = await self._all_alert_definitions()
        if total is not None and len(defs) < total:
            return self._cannot_answer(
                f"getAlertDefinitions paging stopped at {len(defs)} of {total}.",
                f"Operations 알림 정의 {total}개 중 {len(defs)}개만 받음 -- 개수를 확정할 수 없습니다.")
        if not defs:
            return self._cannot_answer("getAlertDefinitions returned no rows.",
                                       "Operations 알림 정의(Alert definitions) 조회 결과: 0건.")
        topics = self._alert_name_filter(request)
        topic = "+".join(n[0] for n in topics)
        if topics:
            defs = [d for d in defs if all(any(s in str(d.get("name")).lower() for s in grp)
                                           for grp in topics)]
        kinds: Dict[str, int] = {}
        for d in defs:
            k = str(d.get("resourceKindKey") or "-")
            kinds[k] = kinds.get(k, 0) + 1
        info = [("기준(Basis)", "Operations 알림 정의(Alert definitions), 발생한 알림 아님")]
        if topic:
            info.append(("조건(Filter)", f"정의 이름에 '{topic}' 포함"))
        head = f"알림 정의 {len(defs)}개가 있습니다."
        if topics and len(defs) <= 12:
            rows = [{"알림 정의(Definition)": d.get("name"),
                     "대상 종류(Object type)": d.get("resourceKindKey") or "-"}
                    for d in sorted(defs, key=lambda d: str(d.get("name")))]
        else:
            top = sorted(kinds.items(), key=lambda kv: (-kv[1], kv[0]))
            rows = [{"대상 종류(Object type)": k, "정의 수(Count)": c} for k, c in top[:10]]
            if len(top) > 10:
                info.append(("표 내역(Table)", f"대상 종류 {len(top)}종 중 정의가 많은 10종"))
        cap = budget or self.config.max_response_chars
        while rows and len(self._reply_with_info(head, info, rows)) > cap - 150:
            rows = rows[:-1]
        return {"status": "ok", "ok": True,
                "reply": self._reply_with_info(head, info, rows),
                "used": {"op_id": "getAlertDefinitions", "method": "GET",
                         "path": "/suite-api/api/alertdefinitions"}}

    # 개체 이름 + "상태가 YELLOW/빨간 … 인 이유/왜"(A3, 159 Open WebUI 2026-10-26). 이 문장은 검색으로 가서
    # /deployment/node/status 의 빈 data 가 ok 로 나갔고, 모델이 그 위에 이유를 지어냈다. 다른 회차에서는 9월
    # Notification event 하나를 이유로 댔다 -- 바로 앞 답(그 개체의 ACTIVE 알림 8건)이 맞는 답이었다.
    # A name plus "why is its health YELLOW/RED" (A3, 159 Open WebUI 2026-10-26) went to the search, whose empty
    # node-status body went out as ok and the model invented a reason; another run named one September event.
    # The answer just before it in that chat -- the object's 8 ACTIVE alerts -- was the right one.
    _HEALTH_COLOUR = re.compile(r"(?<![a-z])(?:yellow|red|orange|warning)(?![a-z])|노란|노랑|빨간|빨강|주황|주의", re.I)
    _HEALTH_WHY = re.compile(r"이유|왜|원인|(?<![a-z])why(?![a-z])", re.I)
    # 알림·로그·이벤트를 직접 말한 문장은 지금의 알림 경로가 맡는다(main 과 같은 답). 방법·설정은 문서 쪽이다.
    # A sentence naming alerts, logs or events keeps today's alert path; how-to and settings are documents.
    _HEALTH_NOT = re.compile(r"알림|알람|경보|경고|(?<![a-z])(?:alerts?|alarms?|events?|logs?)(?![a-z])|이벤트|로그"
                             r"|방법|절차|how\s*to|설정|임계|threshold|목록|리스트|(?<![a-z])list(?![a-z])", re.I)
    # 이름은 숫자가 든 낱말(esx09, ks-mgmt-cl01, ks-vcs9-mgmt.rainbow.lab). 한글 조사는 이름이 아니다("esx09가").
    # A name is a word with a digit in it; a Korean particle glued to it is not part of it ("esx09가").
    _HEALTH_NAME = re.compile(r"(?<![A-Za-z0-9_.\-])([A-Za-z][A-Za-z0-9_.\-]*\d[A-Za-z0-9_.\-]*[A-Za-z0-9]|[A-Za-z]+\d)"
                              r"(?![A-Za-z0-9_\-])")
    _HEALTH_VCENTER = re.compile(r"vcenter|v\s*센터|브이센터", re.I)
    # #830 O-43 (#759): "왜 vc가 레드야" -- the vCenter by a short word and the colour transliterated -- was no_match with
    # Operations alone. Only the whole sentence "vCenter + why + colour (+ a short ending, 이유/원인)" is read as the
    # vCenter's colour question; any other word keeps main's route. Widening the two word lists above took "vc 인증서
    # 왜 레드야", "vc 호스트 왜 레드야", "vCenter 스레드 왜 많아" and "레드팀 점검 때 esx08 왜 느려졌어" off the routes main gave
    # them (#835 review P1-1, P1-2) -- the gateway's vccolour leaves those to other answers on purpose.
    # 문장 전체가 "vCenter + 왜 + 색(+ 짧은 끝말·이유/원인)" 일 때만 vCenter 색 질문 -- 낱말 목록을 넓히니 vccolour 가 일부러 넘긴 문장을 받았다.
    # The whole sentence, not a word in it: anything else in the sentence is main's.
    _VC_SUBJECT = r"(?:vc|vcsa|vcenter|v\s*센터|브이\s*센터)(?:\s*(?:가|는|은|이|의))?"
    _VC_COLOUR = r"(?:레드|빨간\s*색|빨간|빨강|빨갛|붉|red|오렌지|주황\s*색|주황|orange|옐로우|옐로|노란\s*색|노란|노랑|노랗|yellow)"
    # A closed list of endings of the colour word. An open "any four Hangul" ending took words written onto the colour
    # ("레드인증서", "레드어제", "레드알림", "레드아냐") -- the sentences vccolour leaves to other answers (#835 review r2 P1).
    # 색 낱말 뒤 끝말은 닫힌 목록 -- 열린 끝말이 붙여 쓴 다른 낱말(레드인증서·레드어제·레드아냐)을 받았다.
    _VC_TAIL = (r"(?:\s*(?:색|상태))?(?:\s*(?:이야|야|임|인지|인가요|인가|이에요|예요|이지|지|이냐|냐|뜸|떠|로\s*떠|로\s*뜸"
                r"|로\s*나와|네))?")
    _VC_ASKS = r"(?:\s*(?:이유|원인))?(?:\s*(?:좀\s*)?알려\s*(?:줘|주세요))?\s*[?？!.~]*"
    _VC_COLOUR_ONLY = re.compile(
        r"^\s*(?:(?:왜|why)\s*" + _VC_SUBJECT + r"\s*" + _VC_COLOUR + _VC_TAIL
        + r"|" + _VC_SUBJECT + r"\s*(?:왜|why)\s*" + _VC_COLOUR + _VC_TAIL
        + r"|" + _VC_SUBJECT + r"\s*" + _VC_COLOUR + r"(?:\s*(?:색|상태))?(?:\s*(?:인|인\s*지|인\s*거))?\s*(?:이유|원인)"
        + r"|" + _VC_SUBJECT + r"\s*" + _VC_COLOUR + _VC_TAIL + r"\s*왜\s*(?:그래|그래요|그런\s*거야)?"
        + r")" + _VC_ASKS + r"$", re.I)

    def _asks_health_reason(self, request: str) -> bool:
        """색(YELLOW·RED …) + 이유를 묻고, 알림·방법·지표 질문이 아닌 문장.
        Colour plus "why", and not an alert, how-to or metric question."""
        text = request or ""
        return bool(self._HEALTH_COLOUR.search(text) and self._HEALTH_WHY.search(text)
                    and not self._HEALTH_NOT.search(text) and self._detect_stat_key(text) is None)

    def _health_reason_target(self, request: str, name: str):
        """("name", 이름) / ("vcenter", "") / None. 이름이 없고 vCenter 만 말했으면 vCenter 계열.
        ("name", name), ("vcenter", "") or None: no name but "vCenter" means the vCenter Operations has."""
        if not (name or "").strip() and self._VC_COLOUR_ONLY.match(request or ""):
            return ("vcenter", "")
        if not self._asks_health_reason(request):
            return None
        if (name or "").strip():
            return ("name", name.strip())
        # 따옴표 속 이름은 통째로 -- "vSAN Cluster(ks-mgmt-cl01)" 처럼 공백·괄호가 든 객체 이름은 이름 낱말 규칙에 안 걸려,
        # 플릿 현황의 RED 칸(vSAN)이 칩에서 빠지고 YELLOW 만 남았다(159 11-11, 관리자).
        # A quoted name is taken whole: an object name with spaces and brackets ("vSAN Cluster(ks-mgmt-cl01)") fails the
        # name-word rule, so the fleet summary's RED vSAN object was left out of the chips (159, 11-11).
        # 다만 따옴표 밖에 이름 낱말이 있으면 그것이 대상이다 -- "esx08 이 'Host has lost connectivity' 때문에 왜 RED야?" 처럼
        # 운영자는 알림 이름을 따옴표로 붙여 묻는데, 따옴표 속 글을 이름으로 써 esx08 을 읽지 않고 "객체 0개" 였다(#524 B 리뷰 P2-1).
        # 따옴표 속 글을 통째로 쓰는 것은 밖에 이름이 없을 때만 -- 숫자 없는 이름("ks-nsx-mgr.rainbow.lab")도 그 길로 묻는다.
        # A name word outside the quotes wins: operators quote the alert name ("esx08 이 'Host has lost connectivity'
        # 때문에 왜 RED야?") and taking the quoted text read no esx08 and found "0 objects" (#524 B review P2-1). The quoted
        # text is taken whole only when nothing outside names an object -- a name without a digit is asked that way too.
        quoted = re.search(r"[\'\"“‘「]([^\'\"”’」]{2,80})[\'\"”’」]", request or "")
        if quoted and quoted.group(1).strip():
            outside = self._health_name_word(request[:quoted.start()] + " " + request[quoted.end():])
            return ("name", outside or quoted.group(1).strip())
        tok = self._health_name_word(request)
        if tok:
            return ("name", tok)
        if self._HEALTH_VCENTER.search(request):
            return ("vcenter", "")
        return None

    def _health_name_word(self, text: str) -> str:
        """문장에서 처음 나오는 이름 낱말(숫자가 든 낱말), 없으면 "". / The first name word (a word with a digit), or ""."""
        for m in self._HEALTH_NAME.finditer(text or ""):
            tok = m.group(1).rstrip(".")
            # _host_token 과 같은 예외: 숫자가 붙어도 이름이 아닌 말. / Same exceptions as _host_token.
            if not re.fullmatch(r"(?:top|bottom|x|pcie|gen|vsphere|vcf|v)\d+[a-z]?", tok.lower()):
                return tok
        return ""

    # "vSAN" 이 그 이름에 붙어 있을 때만 vSAN 클러스터 객체를 묻는 문장이다: "vSAN 클러스터 (ks-mgmt-cl01)",
    # "vSAN ks-mgmt-cl01", "ks-mgmt-cl01 (의) vSAN 이 왜 …", "ks-mgmt-cl01(vSAN)". 문장 어디엔가 있기만 하면 바꾸던 때 "ks-mgmt-cl01 왜 RED야? vSAN 은
    # 정상인데" 가 사용자가 정상이라고 한 vSAN 객체로 답했고, "esx08 vSAN 때문에 왜 RED야?" 는 vSAN Cluster(esx08) 를 한 번 더
    # 조회했다(#524 B 리뷰 P2-2). 이름 뒤의 vSAN 이 원인("때문에"·"문제로")이거나 정상이라는 말이면 그 이름 자체가 대상이다.
    # The vSAN cluster object is asked only when "vSAN" is attached to the name. Anywhere in the sentence, "ks-mgmt-cl01
    # 왜 RED야? vSAN 은 정상인데" answered with the vSAN object the user called healthy, and "esx08 vSAN 때문에 왜 RED야?"
    # looked up vSAN Cluster(esx08) for nothing (#524 B review P2-2). A vSAN after the name that is the cause or is
    # said to be fine leaves the name itself as the target.
    _VSAN_NOT_IT = (r"(?!\s*(?:은|는|이|가|도)?\s*(?:정상|문제\s*없|괜찮|멀쩡|green|초록|녹색|때문|탓|문제|영향|으로\s*인)"
                    r"|\s*(?:(?:클러스터|cluster|health|헬스)\s*)?(?:is\s+|looks?\s+|seems?\s+)+(?:fine|ok|okay|healthy|good|green)(?![a-z])"
                    r")")
    # (#830 G-43) Before the name, and in the widened branch after it, only the English said-fine forms ("vSAN x looks fine but").
    # #832 review Q832-1: the Korean ones (정상·괜찮 after 클러스터/health/상태 or the name) also took "정상 아님", "정상이었는데",
    # "정상인지" -- 21 questions about the vSAN object, the same way #683 was cut back three times. Those are main's.
    _VSAN_SAID_FINE = (r"(?!\s*(?:is\s+|looks?\s+|seems?\s+)+(?:fine|ok|okay|healthy|good|green)(?![a-z])"
                       r")")

    def _names_the_vsan_object(self, request: str, who: str) -> bool:
        name = re.escape(who)
        before = (r"(?<![a-z])vsan\s*(?:클러스터|cluster)?\s*[(（\[]?\s*['\"“‘「]?" + name + r"(?![A-Za-z0-9_\-])"
                  r"(?=(?P<shut>\s*['\"”’」]?\s*[)）\]]?))(?P=shut)" + self._VSAN_SAID_FINE)
        after = (r"(?<![A-Za-z0-9_.\-])" + name + r"\s*[)）\]]?\s*(?:의\s*)?[(（\[]?\s*vsan(?![a-z])(?:\s*(?:클러스터|cluster))?"
                 + self._VSAN_NOT_IT)
        text = request or ""
        return bool(re.search(before, text, re.I) or re.search(after, text, re.I))

    async def _health_reason_query(self, request: str, name: str, budget):
        """그 개체(이름이 든 객체들)의 진행 중(ACTIVE) 알림을 심각도 순으로. 해당 없으면 None.
        That object's (objects whose name holds it) ACTIVE alerts, most severe first; None when not asked."""
        target = self._health_reason_target(request, name)
        alert_op = self.index.get("post_suite_api_api_alerts_query")
        if target is None or alert_op is None:
            return None
        how, who = target

        def lookup_failed(got, what):
            why = str(got.get("detail") or got.get("error") or f"HTTP {got.get('status')}").split(" Pass strict=")[0]
            return self._cannot_answer(
                f"resource lookup failed: {why}",
                f"Operations 객체 조회 실패(resource lookup failed): {why[:120]}. {what} 상태 이유는 확인하지 못함. "
                "확인할 곳(Where to check): Operations 연결과 계정(brcm-setup check).", prefix=False)
        targets: Any = who      # what the alerts are filtered by; the node names when `who` names a cluster of nodes
        note = ""
        vsan_chip = ""          # the question about the cluster's own vSAN object when that is not healthy (see below)
        if how == "vcenter":
            # 이름 없는 "vCenter 상태" 는 Operations 의 vCenter(VMwareAdapter Instance)가 하나일 때만 그것이다.
            # 여럿이면 고르지 않는다 -- 다른 vCenter 의 알림을 이유로 대면 조용히 틀린 답이다.
            # "vCenter" without a name is Operations' only vCenter; with several, picking one would be silently wrong.
            got = await self.invoke_api("getResources", query={"resourceKind": "VMwareAdapter Instance"},
                                        limit=100, budget=200000)
            if self._alert_read_failed(got) is not None:
                return lookup_failed(got, "vCenter")
            # 종류는 응답에서 다시 본다 -- 필터를 무시한 응답(오프라인 대역)에서 VM·호스트를 vCenter 로 셌다.
            # The kind is checked again on the rows: a reply that ignored the filter counted VMs as vCenters.
            names = sorted({str(r.get("name")) for r in _as_records(got.get("data"))
                            if r.get("name") and r.get("kind") in (None, "VMwareAdapter Instance")})
            if len(names) != 1:
                return self._cannot_answer(
                    f"{len(names)} vCenter objects; no name in the request",
                    f"Operations 의 vCenter {len(names)}개" + (f"({', '.join(names[:5])})" if names else "")
                    + " -- 어느 vCenter 의 상태인지 확인하지 못함. vCenter 이름을 붙여 다시 물어봐 주세요.",
                    prefix=False)
            who = targets = names[0]
        else:
            # "vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?" 의 대상은 vSAN 클러스터 객체(vSAN Cluster(ks-mgmt-cl01))다. 이름 낱말은
            # 컴퓨트 클러스터 ks-mgmt-cl01 이라, 그 객체의 알림(없음)을 보고 vSAN 의 CRITICAL 2건(vMotion ping)을 놓쳤다(159 11-11).
            # Operations 에 그 vSAN 객체가 있을 때만 바꾼다.
            # "vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?" is about the vSAN cluster object; the name word is the compute
            # cluster, whose alerts (none) hid the vSAN object's two CRITICAL vMotion ping alerts (159, 11-11). Switched
            # only when Operations has that vSAN object.
            if not who.lower().startswith("vsan cluster(") and self._names_the_vsan_object(request, who):
                vsan_name = f"vSAN Cluster({who})"
                got_vsan = await self.invoke_api("getResources", query={"name": [vsan_name]}, limit=20, budget=200000)
                # 조회 실패면 컴퓨트 클러스터로 돌아가지 않는다 -- 그 답은 vSAN 객체의 CRITICAL 을 빼고 RED 를 WARNING
                # 으로 설명한다(#447 이 거르기를 정확 일치로 바꾼 뒤, main 병합 QA M1).
                # A failed lookup does not fall back to the compute cluster: that answer would explain the RED without
                # the vSAN object's CRITICAL alerts (exact-name filtering since #447; merge QA M1).
                if self._alert_read_failed(got_vsan) is not None:
                    return lookup_failed(got_vsan, f"'{vsan_name}'")
                if any(slowdown.name_fits(vsan_name, str(r.get("name") or ""))
                       for r in _as_records(got_vsan.get("data"))):
                    # 거르는 이름(targets)도 바꾼다 -- #447 과 #524 를 합칠 때 targets 가 옛 이름으로 남아 vSAN 객체의
                    # CRITICAL 2건을 "0건" 으로 냈다(main 병합, B).
                    # The filter name (targets) follows: merging #447 with #524 left it on the old name and the vSAN
                    # object's two CRITICAL alerts read as "0".
                    who = targets = vsan_name
                else:
                    # vSAN 객체가 없으면 그렇다고 적고 이름 낱말로 읽는다(병합 QA L1).
                    # No such vSAN object: say so, then read the name word (merge QA L1).
                    note = f"'{vsan_name}' 객체 없음(no vSAN object) -- '{who}' 로 읽음. "
            # 없는 이름에 "알람 0건" 을 내면 그 객체가 건강하다는 말로 읽힌다 -- 먼저 객체가 있는지 본다.
            # "0 alerts" for a name Operations does not have reads as a healthy object; check it exists first.
            got = await self.invoke_api("getResources", query={"name": [who]}, limit=100, budget=200000)
            if self._alert_read_failed(got) is not None:
                return lookup_failed(got, f"'{who}'")
            recs = _as_records(got.get("data"))
            # 있는지는 알림을 거르는 것과 같은 검사(slowdown.name_fits)로 본다 -- 부분 일치로 "있음" 이라 하고 알림은 같은
            # 이름으로만 걸러 "esx1"(esx10·esx11 만 있음)과 "ks-nsx9-mgr"(노드 -01·02·03 만 있음)에 "알람 0건" 이 나갔다:
            # 건강하다는 말로 읽힌다(관리자 QA #447 F3). 같은 이름이 없으면 노드 이름(_alert_nodes_of), 그것도 없으면 비슷한
            # 이름을 보이고 답하지 않는다.
            # Existence is checked the way the alerts are filtered (slowdown.name_fits): a substring said "exists", the
            # alerts were then filtered by the exact name, and "esx1" (only esx10, esx11) and "ks-nsx9-mgr" (only nodes
            # -01..03) got "0 alerts", which reads as healthy (admin QA on #447 F3). No such name -> its nodes; none ->
            # the near names, unanswered.
            exact = [r for r in recs if slowdown.name_fits(who, str(r.get("name") or ""))]
            # The sentence without the target's own name: "ks-vsan-cl01 왜 RED" is not a sentence that says vSAN (QA F5).
            asked = re.sub(re.escape(who), " ", request or "", flags=re.I)
            if (exact and targets == who and not who.lower().startswith("vsan cluster(")
                    and not re.search(r"(?<![a-z])vsan", asked, re.I)
                    and any(r.get("kind") == "ClusterComputeResource" for r in exact)):
                # "ks-mgmt-cl01 왜 RED 상태야?" (vSAN 낱말 없음): 컴퓨트 클러스터 자체의 진행 중 알림은 0건이고, 같은 이름의 vSAN
                # 객체가 RED 였다(CRITICAL 2건). 정확 일치 거르기(#447) 전에는 부분 일치로 그 알림이 잡혔고, 뒤에는 "알람 0건" 으로
                # 끝나 이유를 묻는 사람이 빈손이 됐다(159 11-12, 관리자 QA). 두 객체를 한 표로 합치면 "왜 YELLOW" 에 vSAN 객체의
                # CRITICAL 이 클러스터 색의 근거로 나갔다(#579 독립 QA F2·F3) -- 그래서 표는 그 클러스터의 것 그대로 두고, 같은
                # 이름의 vSAN 객체가 정상이 아니면 그 색을 첫 줄에 적고 그 객체를 묻는 칩을 맨 앞에 둔다(건강 색은 이미 받은 목록에 있다).
                # "ks-mgmt-cl01 왜 RED 상태야?" (no vSAN word): the compute cluster itself had no ACTIVE alert and the vSAN
                # object of the same name was RED (two CRITICAL). Substring filtering caught them before #447; exact
                # filtering answered "0 alerts", leaving a why-question empty-handed (159, 11-12, admin QA). Merging both
                # objects into one table explained "왜 YELLOW" with the vSAN object's CRITICAL (#579 QA F2/F3) -- so the
                # table stays the cluster's own, and a vSAN object that is not healthy is named with its colour on the
                # first line, with a chip asking about it first (the health comes with the lookup). A sentence that says
                # vSAN at all ("vSAN 은 정상인데", "vSAN 때문에") keeps the named object alone (P2-2 of the earlier admin QA).
                vsan_name = f"vSAN Cluster({who})"
                got_vsan = await self.invoke_api("getResources", query={"name": [vsan_name]}, limit=20, budget=200000)
                if self._alert_read_failed(got_vsan) is not None:
                    # 색 문구처럼 "건수" 로 -- 0건 답의 표에는 플릿 전체 행도 있다(#579 QA R3-2, N3 와 같은 까닭).
                    # "count", as in the colour wording: a zero answer's table also holds the fleet-wide row (R3-2).
                    note += (f"같은 이름의 vSAN 객체 '{vsan_name}' 는 조회 실패(not read) -- '{who}' 건수는 컴퓨트 클러스터 "
                             "자체의 것. ")
                else:
                    hit = [r for r in _as_records(got_vsan.get("data"))
                           if slowdown.name_fits(vsan_name, str(r.get("name") or ""))]
                    # The worst colour of them all: one cluster name in two vCenters gives two vSAN objects, and the
                    # first one in the reply decided the answer (#579 QA N2).
                    worst = {"RED": 3, "ORANGE": 2, "YELLOW": 1}
                    colours = [str(r.get("health") or "").upper() for r in hit]
                    colour = max(colours, key=lambda c: worst.get(c, 0), default="")
                    if colour in worst:
                        # "건수에 들지 않음", not "아래 표는 클러스터의 것": a zero answer's table also holds the fleet-wide
                        # total row, which does count the vSAN object's alerts (#579 QA N3).
                        # 개수는 괄호 안에 -- "RED 2개 중" 은 "RED 객체 2개" 로 읽혔다(#579 QA R3-3).
                        # The count inside the brackets: "RED 2개 중" read as "two RED objects" (R3-3).
                        many = f"같은 이름 {len(hit)}개 중 가장 나쁜 색, " if len(hit) > 1 else ""
                        note += (f"같은 이름의 vSAN 객체 '{vsan_name}' 는 {colour}({many}별도 객체 -- '{who}' 건수에는 들지 "
                                 "않음). ")
                        vsan_chip = f"'{vsan_name}' 이 왜 {colour} 상태야?"
            if not exact:
                nodes = self._alert_nodes_of(who, recs)
                if nodes:
                    targets = nodes
                    note += f"'{who}' 는 노드 이름으로 읽음(read as its nodes: {'·'.join(nodes)}). "
                else:
                    near = sorted({str(r.get("name")) for r in recs
                                   if r.get("name") and who.lower() in str(r.get("name")).lower()})
                    return self._cannot_answer(
                        f"no Operations object named {who!r}" + (f"; near: {', '.join(near[:5])}" if near else ""),
                        f"'{who}' 이름의 Operations 객체 0개(0 match)"
                        + (f" -- 비슷한 이름(near names): {', '.join(near[:5])}" if near else "")
                        + " -- 상태 이유는 확인하지 못함. 정확한 객체 이름으로 물어봐 주세요.",
                        prefix=False)
        lead = (f"'{who}' 상태 색의 근거(basis): Operations 진행 중(ACTIVE) 알림, 가장 높은 단계부터(worst level first). "
                + note)
        # request 는 넘기지 않는다: 따옴표 속 이름이 알림 이름 조건이 되고, "용량" 같은 낱말이 주제 필터가 된다.
        # The sentence is not passed on: a quoted name would become an alert-name filter, "용량" a topic filter.
        # fix_chips: 표에 보인 (가장 높은 단계의) 알림마다 "<알림> 알림 조치 방법은?" 칩 -- 상태 답의 칩이 "클러스터별 용량 남은
        # 기간은?" 같은 일반 칩이라 답과 무관했다(159 11-11, 관리자: 칩은 그 답에서 이어질 질문이어야 한다). 단계 표와 첫 줄의
        # 단계별 건수(색을 정한 단계)는 그대로 둔다 -- fix 모드는 단계 표를 끄고 모든 단계를 늘어놓는다.
        # fix_chips: a "<alert> 알림 조치 방법은?" chip per alert shown (the highest level) -- the state answer's chips were
        # generic ("클러스터별 용량 남은 기간은?") and unrelated to it (159, 11-11; admin: chips must follow from the answer).
        # The tiered table and the per-level counts on the first line (the level that set the colour) stay; fix mode
        # would turn the tiers off and list every level.
        out = await self._alert_summary("", alert_op, {"activeOnly": True}, budget, name=targets, lead=lead,
                                        fix_chips=True)
        if out.get("ok") and isinstance(out.get("reply"), str) and not out["reply"].startswith(lead):
            out["reply"] = lead + out["reply"]          # 0건 답(_alert_summary_zero) / the zero answer
        if vsan_chip and out.get("ok"):
            # 그 객체를 묻는 칩이 맨 앞 -- 첫 줄이 가리키는 것. 크기를 다시 잰다: 상한에 맞춘 답 뒤에 붙였더니 1500 에서 1524 가
            # 됐다(#579 QA N1). 자리가 모자라면 offer 가 들어가는 짧은 칩을 대신 넣는다 -- 그때도 첫 줄이 그 객체를 이름으로
            # 가리킨다(#579 QA R3-4: 주석을 실제 동작에 맞춤).
            # The chip the first line points at comes first, measured again: appended after the answer had been fitted,
            # it made 1524 of a 1500 cap (#579 QA N1). Short of room offer puts in a shorter chip that fits; the first
            # line still names the object (R3-4: the comment now says what the code does).
            # asked="" -- rest 는 이미 걸렀다. 문장이 "왜 RED 상태야?" 뿐이고 이름이 name= 으로 오면 offer 가 vSAN 칩을
            # "방금 물은 질문" 으로 보고 뺐다(#579 QA R3-1).
            # asked="": rest is already filtered; with the name passed as name= and the sentence only "왜 RED 상태야?",
            # offer took the vSAN chip for the question just asked and dropped it (R3-1).
            rest = [q for q in out.pop("next", None) or [] if q != vsan_chip]
            # 문장 뒤쪽에 붙은 다른 질문("… 가장 시급한 개선 항목은?")은 계속 거른다 -- 첫 offer 는 문장을 보지 않는다(QA L1).
            # Still filter a second question tacked onto the sentence; the first offer never saw the sentence (QA L1).
            # pad=False: 0건인 클러스터 답에서 vSAN 칩 뒤 빈자리에 "클러스터별 용량 남은 기간은?" 이 다시 붙었다(#447 + #612).
            # pad=False: after the vSAN chip of a zero cluster answer the gap was filled with the capacity chip again.
            out = suggest.offer(out, [vsan_chip] + rest, budget or self.config.max_response_chars, wire_len,
                                asked="" if suggest._same(vsan_chip, request) else request, pad=False)
        return out

    # "가장 오래 열려 있는 경보 5개는?" -- 오래 열린 순은 단계와 무관하게 시작 시각 오름차순이다. 단계 표시가 CRITICAL
    # 4건 일반 목록으로 답했다(#349, 158).
    # Oldest open first is start-time ascending whatever the level; the tiered list answered CRITICAL 4 (#349, 158).
    _OLDEST = re.compile(r"(?:가장|제일)\s*오래|오래\s*(?:된|열린|열려|지속|떠\s*있|남아|켜져)|오래된\s*순"
                         r"|(?<![a-z])(?:oldest|longest)(?![a-z])", re.I)

    # 같은 문구가 세 목록(단계별·oldest·기간)에 있었다 -- 한 곳. / One copy for the three alert lists.
    _NAMES_FAILED_NOTE = " 대상 이름 조회 실패(객체 이름 미표시 -- not read, not absent)."

    # 조치 칩을 정하려고 알림 답이 기다리는 시간과, 정의를 못 읽은 뒤 다시 읽지 않는 시간(초).
    # How long an alert answer waits for the definitions, and how long a failed read is not retried (seconds).
    _ALERTDEF_WAIT, _ALERTDEF_RETRY = 3.0, 600.0

    async def _defined_alert_names(self) -> set:
        """정규화한 알림 정의 이름들. 못 읽으면 빈 집합 -- 그러면 조치 칩을 권하지 않는다.

        칩은 덤이고 답이 본문이다. 정의 목록은 실장비에서 2쪽에 4초쯤 걸리고 Operations 가 느리면 더 걸리는데, 기다린 만큼
        모든 알림 답이 늦어졌고 실패는 기억하지 않아 답마다 다시 기다렸다(독립 재QA 612-R2-1). 그래서 읽기는 뒤에서 계속
        돌게 두고(shield) 답은 _ALERTDEF_WAIT 초만 기다린다 -- 그 안에 못 오면 이 답은 조치 칩 없이 나가고, 다 읽히면
        다음 답부터 붙는다. 읽기가 실패하면(예외·빈 목록) _ALERTDEF_RETRY 초 동안 다시 읽지 않는다.
        The normalised alert definition names; empty when not read, and then no fix chip is offered. Chips are optional,
        the answer is not: the definitions take about four seconds on real hardware and every alert answer waited that
        long, again on each answer after a failure (re-QA 612-R2-1). The read now runs on in the background (shielded)
        and the answer waits _ALERTDEF_WAIT seconds; a failed read is not retried for _ALERTDEF_RETRY seconds."""
        import time as _time
        state = self.__dict__
        if _time.time() - state.get("_alertdef_failed_at", 0.0) < self._ALERTDEF_RETRY:
            return set()
        cached = state.get("_alertdef_cache")
        if cached and _time.time() - cached[0] < 600:
            defs = cached[1]
        else:
            task = state.get("_alertdef_task")
            if task is None or task.cancelled():            # cancelled: left behind by an event loop that closed
                try:
                    self.index.get("getAlertDefinitions")
                except Exception:                           # noqa: BLE001 -- this spec has no such operation
                    state["_alertdef_failed_at"] = _time.time()
                    return set()
                task = state["_alertdef_task"] = asyncio.ensure_future(self._all_alert_definitions())
            try:
                defs = (await asyncio.wait_for(asyncio.shield(task), timeout=self._ALERTDEF_WAIT))[0]
            except asyncio.TimeoutError:
                return set()                                # still reading: the next answer gets the chips
            except Exception:                               # noqa: BLE001 -- chips are optional, the answer is not
                defs = []
            state.pop("_alertdef_task", None)
            if not defs:
                state["_alertdef_failed_at"] = _time.time()
                return set()
        return {self._norm_alert(d.get("name")) for d in defs if len(self._norm_alert(d.get("name"))) >= 8}

    # 조치 칩의 꼬리와 0건 답의 "진행 중" 칩: _offer_alert_chips 가 만들고 _scoped_next 가 같은 글자로 알아본다.
    # The fix chip's tail and the zero answer's open-alert chip: made by _offer_alert_chips, recognised by _scoped_next.
    _FIX_CHIP_TAIL = " 알림 조치 방법은?"
    _OPEN_ALERTS_CHIP = "진행 중 알림 보여줘"

    async def _offer_alert_chips(self, out, names, tails, request: str, cap: int, wrapped: bool = False,
                                 korean: Optional[bool] = None):
        """알림 답의 이어서 물어볼 것: 표에 보인 알림 둘의 "<알림> 알림 조치 방법은?" 과 알림 쪽 질문.

        CRITICAL 알림 표 밑에 "클러스터별 용량 남은 기간은?"·"가장 시급한 개선 항목은?" 이 붙었다 -- 방금 보여 준 알림과
        상관없는 질문이다(#413, 159 11-10·11-12; 관리자: 칩은 그 답에서 이어질 질문이어야 한다). 조치 질문은 이 서버의
        _alert_fix_query 가 알림 정의의 권고로 답한다 -- 그래서 **정의에 같은 이름이 있는 알림만** 권한다. 정의가 없는
        이름의 칩은 눌렀을 때 문서 검색으로 넘어가거나 "ops_query 를 부르라" 로 되돌아왔다(독립 QA 612-1). 꼬리 질문은
        방금 물은 문장과 같으면 뺀다(612-2). 아무것도 못 붙여도 일반 칩으로 채우지 않는다(612-3).
        What follows an alert answer: "<alert> 알림 조치 방법은?" for the first two alerts shown, and alert questions.
        A CRITICAL alert table was followed by capacity and improvement chips (#413). The fix question is answered from
        the alert definition, so only an alert whose name a definition carries is offered: a chip without one went to
        the document search or bounced back to ops_query (QA 612-1). A tail question equal to the one just asked is
        dropped (612-2), and nothing generic fills the gap when no chip fits (612-3).

        names 의 항목은 알림 이름이거나 (알림 이름, 표의 대상) 쌍이다. 보인 알림이 VMkernel 핑·MTU 시험이면 그 확인 질문
        ("<클러스터> vMotion VMkernel MTU 보여줘", alert_checks)이 맨 앞에 오고 조치 질문은 하나로 준다 -- 핑 실패 알림
        밑에 MTU 를 확인하러 갈 칩이 없었다(#384, 159 11-09·11-11). 조치 쪽 칩은 그래서 늘 둘까지다. 확인 질문은 정의를
        보지 않는다: 답하는 것이 알림 정의가 아니라 vCenter 의 VMkernel 표다. 문장의 클러스터 이름은 표의 대상이
        "vSAN Cluster(<이름>)" 꼴일 때의 <이름>이고, 실릴 뿐이다 -- vCenter 의 표는 클러스터로 좁히지 않는다(전체 호스트, 621-3).
        An item of names is an alert name or an (alert name, object shown) pair. When an alert shown is a VMkernel ping /
        MTU test, its check question (alert_checks) leads and one fix question follows: a ping-failure alert had no chip
        leading to the MTU (#384). So there are still at most two action chips. The check question needs no definition:
        vCenter's VMkernel table answers it, not the alert definition. The cluster name in the sentence is the <name> of
        an object shown as "vSAN Cluster(<name>)" and only rides along: vCenter's table does not narrow to a cluster
        (every host, review 621-3)."""
        if not isinstance(out, dict) or not out.get("ok"):
            return out
        if wrapped:                 # tells @_offers (alert_summary) not to fill from the generic list; popped there
            out["_alert_chips"] = True
        # korean: 상태 색 답은 이 함수에 문장을 넘기지 않는다(따옴표 속 이름이 알림 이름 조건이 되므로) -- 그때는 부르는 쪽이 말한다.
        # korean: the colour answer passes no sentence here (a quoted name would become an alert-name filter); it says so itself.
        if not (suggest.wants_korean(request) if korean is None else korean):
            return out
        chips: List[str] = []
        pairs = [n if isinstance(n, (tuple, list)) else (n, "") for n in names or []]
        check = alert_checks.first_chip(pairs)
        if check:
            chips.append(check)
        wanted = [str(n or "").strip() for n, _obj in pairs]
        wanted = [n for n in wanted if n and n != "-" and not n.endswith("…") and len(n) <= 120]
        if wanted:
            known = await self._defined_alert_names()
            for n in wanted:
                chip = f"{n}{self._FIX_CHIP_TAIL}"
                if self._norm_alert(n) in known and chip not in chips:
                    chips.append(chip)
                if len(chips) == 2:
                    break
        chips += [t for t in tails if not suggest._same(t, request)]
        return suggest.offer(out, chips, cap, wire_len, asked="", pad=False)

    @staticmethod
    def _alert_label(name, limit: int = 120) -> str:
        """표·첫 줄에 쓰는 알림 이름. NSX 알림은 이벤트 본문 전체(약 700자)가 이름이라 머리줄과 표에 두 번 들어가
        상한을 다 먹었다(#354, 158: 1,794자, 23종 중 1종). ": " 앞 식별자가 있으면 그것까지, 없으면 limit 자.
        An alert name for the table and head line. An NSX notification's name is its whole event text (~700
        chars) and filled the cap twice (#354, 158); cut at the ": " identifier if there is one, else at limit."""
        text = str(name or "-")
        if len(text) <= limit:
            return text
        ident, sep, _ = text.partition(": ")
        if sep and 12 <= len(ident) <= limit:
            return ident + " …"
        return text[:limit - 1].rstrip() + "…"

    def _oldest_alert_list(self, rows, want: int, cap: int, alert_op, names_failed: bool = False,
                           crit=None, read: Optional[int] = None) -> Dict[str, Any]:
        """진행 중 알림을 오래 열린 순으로(시작 오름차순) N건, 열린 기간 열과 함께.
        The ACTIVE alerts oldest first (start ascending), N of them, with how long each has been open."""
        import datetime as _dt
        start_col = "시작(Start)"
        now = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9)))

        def open_for(text):
            try:
                at = _dt.datetime.strptime(str(text)[:16], "%Y-%m-%d %H:%M").replace(tzinfo=now.tzinfo)
            except ValueError:
                return "-"
            mins = max(0, int((now - at).total_seconds() // 60))
            days, hours = mins // 1440, (mins % 1440) // 60
            return f"{days}일 {hours}시간" if days else (f"{hours}시간 {mins % 60}분" if hours else f"{mins}분")
        dated = sorted((r for r in rows if r.get(start_col)), key=lambda r: str(r[start_col]))
        ordered = [dict(r, **{"열린 기간(Open for)": open_for(r.get(start_col))}) for r in dated] \
            + [dict(r, **{"열린 기간(Open for)": "-"}) for r in rows if not r.get(start_col)]
        total = len(ordered)
        # read: 이 목록을 고르기 전에 읽은 알림 수(단계로 거른 목록은 그보다 적다) -- 쪽이 가득 찼는지는 그 수가 말한다.
        # read: how many alerts were read before this list was picked from them; that number says whether the page was full.
        read = total if read is None else read
        unread = self._NAMES_FAILED_NOTE if names_failed else ""
        used = {"op_id": alert_op.op_id, "method": "POST", "path": alert_op.full_path, "order": "oldest first"}

        def render(k):
            head = (f"알림(Alerts) 진행 중(ACTIVE) {self._page_bounded(total, read)} 중 가장 오래 열린 {k}건(oldest first) -- "
                    + (f"심각도 {'/'.join(crit)} 만(severity filter), " if crit else "심각도 단계와 무관하게 ")
                    + "시작(Start) 오름차순." + unread)
            if k < total:
                head += " " + paging.rest_note(k, total)
            return {"status": "ok", "ok": True, "reply": self._reply_with_table(head, ordered[:k]), "used": used}
        k = max(1, min(want, total))
        result = render(k)
        while wire_len(result) > cap and k > 1:
            k -= 1
            result = render(k)
        paging.remember("알림(Alerts)", ordered, k, self.config.paging, caveat=unread)
        return result

    def _tiered_alert_list(self, request: str, rows, want: int, cap: int, alert_body, alert_op,
                           names_failed: bool = False) -> Dict[str, Any]:
        """진행 중 알림 목록을 단계별로: 가장 높은 단계(또는 문장이 부른 단계)만 표, 아래 단계는 개수 줄, 다음 단계는
        "나머지 보여줘". / The ACTIVE list by level: the highest (or named) level as a table, the rest as counts."""
        ordered, tiers = alert_tiers.arrange(rows, lambda r: r.get("심각도(Criticality)"),
                                             lambda r: r.get("시작(Start)"))
        # 부른 단계가 0건이면 다른 단계의 표를 보여주지 않는다 -- "정보 알림 보여줘" 가 CRITICAL 표로 답했다(QA 11-03).
        # A named level with no rows is answered as 0, not with another level's table (rule 1).
        gone = alert_tiers.absent_named(tiers, request)
        if gone:
            said = "/".join(gone)
            # 가득 찬 쪽에서는 그 단계의 0건도 읽은 것 안의 0건이다(#767 O-51). / Off a full page the level's zero is within what was read.
            full = len(rows) >= self._ALERT_PAGE
            head = (f"알림(Alerts) 진행 중(ACTIVE) {self._page_bounded(len(rows))} 중 {said} "
                    + (f"알림은 {self._PAGE_NONE}에 없습니다" if full else "0건입니다")
                    + f" -- {alert_tiers.counts(tiers)}." + (" 심각도 "
                    f"{'/'.join(alert_body.get('alertCriticality') or [])} 만(severity filter)."
                    if alert_body.get("alertCriticality") else ""))
            return {"status": "ok", "ok": True, "reply": head,
                    # 요약 길의 같은 안내와 한 벌이다(#658 O-24) -- 한국어. / The twin of the summary path's note, in Korean.
                    "note": ((f"{said} 단계의 진행 중(ACTIVE) 알림은 읽은 1,000건 안에 없습니다(전체는 확인 못 함). " if full else
                              f"{said} 단계의 진행 중(ACTIVE) 알림은 0건입니다. ")
                             + "`reply` 를 그대로 옮기고, 다른 단계의 알림을 답으로 내지 않습니다."),
                    "next": [f"{lv} 알림 보여줘" for lv, _ in tiers[:2]],
                    "used": {"op_id": alert_op.op_id, "method": "POST", "path": alert_op.full_path}}
        start, n, names = alert_tiers.pick(tiers, request)
        k_first = alert_tiers.level_index(tiers, names[0]) if names else 0
        k_last = alert_tiers.level_index(tiers, names[-1]) if names else 0
        total = len(ordered)
        crit = alert_body.get("alertCriticality")
        scope = (f" 심각도 {'/'.join(crit)} 만(severity filter)." if crit else "")
        used = {"op_id": alert_op.op_id, "method": "POST", "path": alert_op.full_path}
        shown_rows = ordered[start:start + n]
        above = alert_tiers.above_line(tiers, k_first)

        # The same sentence on every page, not just the first (QA 2026-11-03): it is about the rows.
        unread = self._NAMES_FAILED_NOTE if names_failed else ""

        def render(k):
            head = (f"알림(Alerts) 진행 중(ACTIVE) {self._page_bounded(total)} -- {alert_tiers.counts(tiers)}."
                    + f" {'/'.join(names)} {n}건 중 {k}건 표시(showing {k} of {n})." + scope
                    + unread
                    + (f" {above}" if above else ""))
            if k < n:
                head += " " + paging.rest_note(k, n)
            else:
                below = alert_tiers.below_line(tiers, k_last + 1)
                head += (" " + below) if below else ""
            return {"status": "ok", "ok": True, "reply": self._reply_with_table(head, shown_rows[:k]), "used": used}
        k = min(want, n)
        result = render(k)
        while wire_len(result) > cap and k > 1:
            k -= 1
            result = render(k)
        # 부른 단계만 맡긴다 -- 부르지 않은 위 단계는 이어 보지 않는다. / Only from the named level on is paged.
        paging.remember("알림(Alerts)", ordered[start:], k, self.config.paging, tiers=tiers[k_first:],
                        caveat=unread)
        # (알림, 대상) 쌍: 확인 칩이 대상의 클러스터 이름을 쓴다(#384). / Pairs: the check chip names the object's cluster.
        result["_shown_alerts"] = [(r.get("알림(Alert)"), r.get("대상(Object)")) for r in shown_rows[:k]]   # chips: the async caller
        return result

    # 알림 질의 한 번이 주는 쪽의 크기. 읽은 수가 이만큼이면 더 있을 수 있어, 거기서 센 수는 하한이고 0건은 단정이 아니다
    # (#658 O-10, 리뷰 R806-3). / The page one alert query returns. That many read means there may be more: a count off
    # it is a lower bound and a zero is no verdict.
    _ALERT_PAGE = 1000
    _PAGE_NONE = "읽은 1,000건 안"
    # "1,000건을 넘어" 는 아는 것보다 많이 말했다: 쪽이 꼭 찼다는 것은 1,000건 이상일 수 있다는 것뿐이고, 정확히 1,000건이면
    # 틀린 말이다(#767 O-51, 리뷰 R806b-2). / "over 1,000" said more than is known: a full page only means there may be
    # 1,000 or more, and with exactly 1,000 it was wrong (#767 O-51, review R806b-2).
    _PAGE_MORE = "알림이 1,000건 이상일 수 있어 전체는 확인 못 함"

    def _page_bounded(self, n: int, read: Optional[int] = None) -> str:
        """머리줄의 "N건": 읽은 쪽이 가득 찼으면 "N건 이상(읽은 1,000건 기준)". 수는 그대로 맨 앞에 둔다 -- 게이트웨이가
        "진행 중(ACTIVE) N건" 을 숫자로 읽는다(statefine._OPS_TOTAL 과 issues.read_ops_list 의 정규식: "진행 중(ACTIVE)" 또는
        "ACTIVE)" 바로 뒤의 숫자와 "건"). 하한 표시는 `_alert_summary` 의 대상 수에만 있었고 단계 목록의 "진행 중(ACTIVE)
        1000건" 은 정확한 수처럼 나갔다(#767 O-51, 리뷰 R806b-3).
        The head line's "N건": with the page read full, "N건 이상(읽은 1,000건 기준)". The number stays first and bare:
        the gateway reads "진행 중(ACTIVE) N건" as a number (the two patterns above). The lower bound existed only for the
        target counts of `_alert_summary`; the tiered list's "진행 중(ACTIVE) 1000건" read as an exact count (#767 O-51)."""
        return f"{n}건 이상(읽은 1,000건 기준)" if (n if read is None else read) >= self._ALERT_PAGE else f"{n}건"

    @_offers("alert_summary")
    async def _alert_summary(self, request: str, alert_op, body, budget, name: str = "",
                             fix: bool = False, lead: str = "", kind: Optional[str] = None,
                             maybe: Optional[List[str]] = None, unknown: Optional[List[str]] = None,
                             fix_chips: bool = False, vsan_obj: Optional[Dict[str, Any]] = None):
        """기간 알림을 진행/해소·심각도·조치 상태로 세고, 알림 이름별 표로.

        maybe: 대상의 알림 이름에 들어 있으면 이름 조건이 되는 낱말(없을 때는 아래 "이름 옆 낱말" 주석의 순서대로). unknown: 같되, 어느 알림 이름에도 없으면 "객체 0개"
        머리말을 붙이고 used.no_object 에 남긴다(_alert_scoped 의 칩). / maybe: words that filter by alert name when the
        target's alert names hold them (else as the comment on words beside the name says below). unknown: the same, but a word in no alert name gets the "no such object" lead and
        is kept in used.no_object (for _alert_scoped's chips).

        vsan_obj: 대상(컴퓨트 클러스터)의 vSAN 객체 {"name", "ids"}(_vsan_object_beside). 그 객체의 알림은 여기서 이미 읽은 목록
        (같은 본문 = 같은 진행 중·기간·심각도)에서 세므로 호출이 늘지 않는다. 문장의 낱말·이름 조건은 쓰지 않는다(QA 619-1).
        1건 이상이면 첫 줄에 한 문장을 붙이고 vsan_obj["said"] 를 켠다(칩은 _alert_scoped 가 붙인다). 표·건수·used 는 대상의 것 그대로다.
        vsan_obj: the vSAN object of the target compute cluster. Its alerts are counted in the list already read here (same
        body = same active/period/severity scope), at no extra call; the sentence's word and name filters are not
        applied to it (QA 619-1). With one or more, a sentence joins the first line and vsan_obj["said"] is set (the
        chip is _alert_scoped's). Table, counts and `used` stay the target's own.

        name: 대상 이름(일부). "esx08 GPU 온도 알림" 에서 모델이 name 을 따로 넘기면 알림 경로를
        타지 않고 현재 온도 값이 나갔다(2026-10-12) -- 대상 이름으로도 거른다."""
        out = await self.invoke_api(alert_op.op_id, query={"pageSize": 1000}, body=body,
                                    budget=5_000_000)
        failed = self._alert_read_failed(out)
        if failed is not None:
            return failed
        alerts = [a for a in _as_records(out.get("data")) if isinstance(a, dict)]
        every = alerts
        # 주제 낱말은 대상 이름을 지운 문장에서 찾는다 -- "rtx-gpu01 알림 있어?" 의 gpu, "nas-capacity01" 의 capacity 가 알림
        # 이름 조건이 되어 "'gpu' 포함된 알람 0건" 이 나갔다(관리자 QA #447 F4). 이름 옆에 따로 쓴 낱말("esx08 GPU 알림")은 남는다.
        # Topic words come from the sentence without the target names: gpu in "rtx-gpu01" and capacity in
        # "nas-capacity01" became alert-name filters and gave "0 alerts holding 'gpu'" (admin QA on #447 F4). A word
        # written beside the name ("esx08 GPU 알림") stays.
        topic_text = request or ""
        for n in sorted((x for x in (name if isinstance(name, (list, tuple)) else [name]) if x), key=len, reverse=True):
            topic_text = re.sub(rf"(?<![A-Za-z0-9_.\-]){re.escape(n)}(?![A-Za-z0-9_\-])", " ", topic_text, flags=re.I)
        topics = self._alert_name_filter(topic_text)
        # 객체가 아닌 낱말(L2-VPN, 이름 옆의 NTP)은 어느 알림 이름에 들어 있으면 이름 조건이다 -- "L2-VPN 알림 현황" 이 "'L2-VPN'
        # 이름의 객체 0개 -- 전체 알림" 으로, "esx08 NTP 알림 있어?" 가 esx08 의 알림 전부로 나갔다(관리자 2차 QA #447).
        # A word that is no object (L2-VPN, NTP beside a name) filters by alert name when some name holds it: "L2-VPN 알림 현황"
        # came out as "no such object -- all alerts", "esx08 NTP 알림 있어?" as all of esx08's alerts (admin 2nd QA on #447).
        # 낱말은 따옴표 조건과 같이 글자 덩어리로 나눠 모두 들어 있어야 한다("l2-vpn" -> l2 + vpn: "L2 VPN …" 도 잡힌다).
        # Split like a quoted filter, every part must be in the name ("l2-vpn" -> l2 + vpn, so "L2 VPN …" matches too).
        no_object: List[str] = []
        for w in unknown or []:
            parts = re.findall(r"[a-z0-9가-힣]{2,}", w.lower())
            if parts and any(all(pt in str(a.get("alert") or "").lower() for pt in parts) for a in alerts):
                topics = topics + tuple((pt,) for pt in parts if (pt,) not in topics)
            else:
                no_object.append(w)
        if no_object and not lead:
            lead = (f"'{self._said_names(no_object)}' 이름의 객체 0개(no such object in Operations) -- 이름으로 거르지 않고 "
                    f"전체 알림(all objects): ")
        topic = "+".join(n[0] for n in topics)
        if topics:
            alerts = [a for a in alerts if all(any(s in str(a.get("alert") or "").lower() for s in grp)
                                               for grp in topics)]
        # 이름 여럿("esx08과 esx09 알림 현황", #371 A 리뷰 ①)은 목록으로 온다 -- 거르기는 어느 하나라도 들어 있으면,
        # 표시는 "esx08·esx09". / Several names arrive as a list: keep an alert whose object holds any of them.
        names = [n for n in (name if isinstance(name, (list, tuple)) else [name]) if n]
        name = "·".join(names)
        # 이름과 함께 종류를 받으면(_alert_scoped: 종류 낱말이 이름 아닌 다른 객체를 가리킬 때) 그 종류로도 거른다.
        # A kind passed beside a name (_alert_scoped: the kind word names other objects than the name) filters too.
        kind = kind or (self._alert_kind(request) if not name else None)
        # "esx08 호스트의 데이터스토어 알림": 종류(데이터스토어)와 함께 말한 대상 이름(esx08)도 거른다. 이름을
        # 버리고 전체 데이터스토어 알림을 "데이터스토어 객체의 알람" 으로 답했다(QA 7c5bad6 L11).
        if kind and not name:
            name = self._host_token(request.lower())
            names = [name] if name else []
        rkind: Dict[Any, Any] = {}
        if name:
            rids = sorted({a.get("resourceId") for a in alerts if a.get("resourceId")})
            got = (await self.invoke_api("getResources", query={"resourceId": rids[:500]},
                                         limit=500, budget=500000)) if rids else {}
            # 이름 조회가 실패하면 모든 알림이 "대상 아님" 으로 걸러져 "알람 0건" 이 됐다(QA 2026-10-15).
            # 객체 이름을 모르는 것은 0건이 아니다.
            if rids and self._alert_read_failed(got) is not None:
                why = got.get("detail") or got.get("error") or f"HTTP {got.get('status')}"
                # 운영자에게 갈 문장이다. 내부 안내("Pass strict=false ...")가 잘린 채 나갔다(QA 2026-10-15).
                why = str(why).split(" Pass strict=")[0].rstrip(". ")
                return self._cannot_answer(
                    f"resource name lookup failed: {why}",
                    f"Operations 객체 이름 조회 실패(resource lookup failed): {str(why)[:120]}. "
                    f"'{name}' 의 알람 수는 확인하지 못함. "
                    "확인할 곳(Where to check): Operations 연결과 계정(brcm-setup check).",
                    prefix=False)
            rname = {(r.get("id") or r.get("identifier")): str(r.get("name") or "")
                     for r in _as_records(got.get("data"))}
            rkind = {(r.get("id") or r.get("identifier")): r.get("kind") for r in _as_records(got.get("data"))}
            # 대상 이름은 같거나 FQDN 의 호스트 부분이 같을 때만(slowdown.name_fits) -- 부분 일치는 "esx1" 에 esx11 의 알림을
            # 붙였다(관리자 QA #447). 종류와 함께 온 이름("esx08 호스트의 데이터스토어 알림" 의 esx08, QA L11)은 그 호스트의
            # 데이터스토어(esx08-datastore-…)를 찾는 말이라 부분 일치 그대로.
            # The object name must equal or be the FQDN's host label (slowdown.name_fits): substring matching attached esx11's
            # alerts to "esx1" (admin QA on #447). A name beside a kind word (esx08 in "esx08 host's datastore alerts", QA L11)
            # names that host's datastores (esx08-datastore-…), so it stays a substring match.
            # 모델이 `name="esx08.rainbow.lab"` 처럼 FQDN 을 넘기면 통째로는 esx08-datastore-… 에 안 들어 있어 0건이 됐다 --
            # 호스트 부분(첫 라벨)으로 찾는다. / An FQDN `name` (esx08.rainbow.lab) is not inside esx08-datastore-… as a
            # whole and gave 0: match by the host label.
            if kind:
                labels = [n.lower().split(".")[0] for n in names]
                alerts = [a for a in alerts
                          if any(lab and lab in rname.get(a.get("resourceId"), "").lower() for lab in labels)]
            else:
                alerts = [a for a in alerts
                          if any(slowdown.name_fits(n, rname.get(a.get("resourceId"), "")) for n in names)]
            # 대상 이름은 알림 이름 필터가 아니라 객체 필터다. "@esx08" 을 topic 에 붙여
            # "알림 이름에 '@esx08' 포함" 이라고 적었다(랩 QA 2026-10-15).
        # 이름 옆 낱말(maybe)의 근거는 하나다: 지금 질문의 범위(진행 중·심각도·기간)로 읽은, 그 대상의 알림 이름. 회차마다 낱말
        # 목록을 늘리다 이웃 문장이 깨졌다(R447-3 -> 616-1 -> 616-R2-3) -- 목록은 _TOPIC_STOP(항상 무시)과 _TOPIC_QUIET
        # (없을 때 조용히)뿐이고 나머지는 아래 순서로 정한다.
        #   1. _TOPIC_STOP 의 낱말은 여기 오지 않는다(_alert_topic_words) -- R447-3 의 답은 그대로다.
        #   2. 대상의 알림 이름에 낱말 단위로 있으면 조건("esx08 count 알림" -> 'count' 1건). 전체 알림의 부분 문자열로 찾아
        #      "esx08 high 알림" 이 다른 객체의 알림에 걸려 0건이 됐다(R447-3).
        #   3. 낱말로는 없고 부분 문자열로 있으면 그 부분 문자열이 조건(part -> partition, snap -> snapshot). "없어" 라고 적고
        #      바로 아래 표에 "vSAN cluster partition detected" 를 냈다(616-R2-4). 군말(_TOPIC_QUIET)은 여기서 보지 않는다(616-R3-3).
        #   4. 없고 군말(_TOPIC_QUIET)이면 조용히 버린다.
        #   5. 없고 같은 범위의 다른 객체 알림에 낱말로 있으면 실제 알림 주제다: 조건으로 적용해 0건 + 대상의 알림 수(616-1).
        #      그 밖에는 조건 없이 답하되, 읽은 범위만 말한다 -- "esx10 critical memory 알림" 에 "'memory' 이(가) 든 알림
        #      이름은 없어" 라고 단정했는데 esx10 의 WARNING 알림에는 memory 가 있었다(616-R2-1).
        # A word beside the name (maybe) is judged on one thing: the alert names of the target, as read for this
        # question's scope (active, severity, period). Growing word lists broke a neighbouring sentence every round
        # (R447-3 -> 616-1 -> 616-R2-3), so the only lists are _TOPIC_STOP (never a filter) and _TOPIC_QUIET (dropped
        # without a word); everything else follows this order.
        #   1. A _TOPIC_STOP word never gets here (_alert_topic_words): the R447-3 answers stay as they are.
        #   2. A whole word of the target's alert names filters. Matched as a substring of every alert, "high" hit
        #      another object's alert and esx08 came out as 0 (R447-3).
        #   3. Not a word but a substring of them: that substring filters (part -> partition). The line said "no alert
        #      name holds 'part'" right above a table row "vSAN cluster partition detected" (616-R2-4). Filler
        #      (_TOPIC_QUIET) is not tried here (616-R3-3).
        #   4. Absent and filler (_TOPIC_QUIET): dropped quietly.
        #   5. Absent, but a whole word of another object's alert in the same scope: a real alert topic, so it filters,
        #      the answer is 0 and the target's own count goes beside it (616-1). Otherwise nothing is filtered and
        #      the line speaks of what was read only: "no alert name holds 'memory'" was said for "esx10 critical
        #      memory 알림" while a WARNING alert of esx10 held it (616-R2-1).
        def words_of(a) -> List[str]:
            return re.findall(r"[a-z0-9가-힣]+", str(a.get("alert") or "").lower())

        def as_words(parts, among):
            # 물은 낱말이 그대로 든 알림이 있으면 그 낱말과 그 복수형만 맞춘다(물은 낱말을 깎지는 않는다: "windows" 가 window 에,
            # "https" 가 http 에 걸리지 않게) -- 단·복수를 양쪽으로 맞추는 것은 그다음이다. 3회차에는 그대로인 낱말만 맞춰,
            # "esx08 uplink 알림" 이 "Network uplink down" 1건만 내고 CRITICAL "Host has lost redundant uplinks" 를
            # 뺐다(QA 616-R3-1; d45f372 는 2건).
            # When some alert holds the word as written, it and its plural match (the asked word is never cut down, so
            # "windows" does not reach window nor "https" http); matching both ways comes after. Round 3 kept the word as
            # written only: "esx08 uplink 알림" answered 1 alert, "Network uplink down", and left out the CRITICAL "Host
            # has lost redundant uplinks" (QA 616-R3-1; d45f372 gave both).
            def as_asked(pt, a):
                return pt if any(pt in self._word_forms(o) for o in words_of(a)) else ""

            def either_way(pt, a):
                return self._same_word(pt, words_of(a), False)
            for exact, same in ((True, as_asked), (False, either_way)):
                for a in among:
                    labels = [self._same_word(pt, words_of(a), exact) for pt in parts]
                    if all(labels):
                        return labels, (lambda a, same=same: all(same(pt, a) for pt in parts))
            return None

        def as_substring(parts, among):
            def test(a):
                return all(pt in str(a.get("alert") or "").lower() for pt in parts)
            return (list(parts), test) if any(test(a) for a in among) else None
        # 이름 + 종류("esx08 호스트의 데이터스토어 … 알림")의 대상은 그 종류의 객체다 -- 같은 이름의 호스트 알림으로 낱말을
        # 판정하지 않는다. / With name + kind the target is the objects of that kind, not the host of the same name.
        mine = alerts
        if maybe and kind and name:
            mine = [a for a in alerts if rkind.get(a.get("resourceId")) in self._ALERT_KIND_SET.get(kind, (kind,))]
        elsewhere = False
        unused: List[str] = []
        word_labels: List[str] = []
        word_tests = []
        for w in maybe or []:
            parts = re.findall(r"[a-z0-9가-힣]{2,}", w.lower())
            # 이미 조건인 낱말("esx08 GPU 알림" 의 gpu, _ALERT_TOPICS)은 다시 따지지 않는다 -- "조건으로 쓰지 않음" 과
            # "'gpu' 포함된 0건" 이 한 줄에 같이 나갔다. / A word that already filters is not judged again: one line said
            # both "not applied" and "0 alerts holding 'gpu'".
            if not parts or all((pt,) in topics for pt in parts):
                continue
            # 군말은 낱말 단위(규칙 2)로만 조건이다 -- 부분 문자열(규칙 3)까지 보면 "what alerts does esx08 own?" 의 own 이
            # "Network uplink down" 에, two 가 network 에 걸려 1건으로 좁아졌다(QA 616-R3-3, 1회차는 esx08 전체).
            # Filler filters as a whole word only (rule 2): through rule 3 "own" in "what alerts does esx08 own?" hit
            # "Network uplink down" and "two" hit "network", narrowing to 1 alert (QA 616-R3-3; round 1 gave all of esx08).
            quiet = bool(self._TOPIC_QUIET.match(w))
            hit = as_words(parts, mine) or (None if quiet else as_substring(parts, mine))
            if not hit:
                if quiet:
                    continue
                hit = as_words(parts, every)
                if not hit:
                    unused.append(w)
                    continue
                elsewhere = True
            word_labels.extend(x for x in hit[0] if x not in word_labels)
            word_tests.append(hit[1])
        crit_read = body.get("alertCriticality")
        kind_ko = {"Datastore": "데이터스토어", "HostSystem": "호스트", "VirtualMachine": "VM",
                   "ClusterComputeResource": "클러스터"}.get(kind or "", "")
        whose = (f"이름에 '{'·'.join(dict.fromkeys(n.lower().split('.')[0] for n in names))}' 포함된 {kind_ko}"
                 if kind and kind_ko else f"'{name}'")
        if unused:
            # "지금 읽은" 이 무엇인지(기간·심각도·진행 중)를 같이 적는다 -- 읽지 않은 알림까지 단정하지 않는다.
            # What "read" covers (period, severity, active) is spelled out: nothing is claimed about alerts not read.
            read = " ".join(x for x in ("기간 내" if body.get("startTimeRange") else "",
                                        "/".join(crit_read) if crit_read else "",
                                        "진행 중" if body.get("activeOnly") else "") if x)
            # 낱말도 잘라 인용한다(_said_names): "esx08 알림" 옆의 3,700자 낱말이 이 줄에 통째로 돌아와 상한 2,800 에서
            # 4,262자였다(#767 O-40).
            # The words are quoted cut (_said_names): a 3,700-character token beside "esx08 알림" came back whole on
            # this line, 4,262 characters under a cap of 2,800 (#767 O-40).
            lead = (f"'{self._said_names(unused)}' 은(는) 지금 읽은 {whose} {read + ' ' if read else ''}알림 이름에 없어 "
                    f"조건으로 쓰지 않음(not in the alert names read, not applied) -- " + lead)
        of_target = len(mine)
        if word_tests:
            topic = "+".join(([topic] if topic else []) + word_labels)
            alerts = [a for a in alerts if all(test(a) for test in word_tests)]
        # vSAN 객체의 알림: 읽은 목록 전체(every)에서 그 객체의 것만. 0건이면 아무것도 붙이지 않는다.
        # 문장의 낱말 조건은 쓰지 않는다 -- 안내는 "그 객체에 알림이 있다" 는 말이지 같은 검색의 결과가 아니다. 조건을 쓰면
        # "ks-mgmt-cl01 vSAN 알림 보여줘" 가 이름에 vSAN 이 든 2건만 세어 "2건(WARNING 2)" 이라 했고 CRITICAL 2건(vMotion ping)이
        # 또 가려졌다(QA 619-1). 낱말을 낱말로 맞출지 부분 문자열로 맞출지도 대상의 알림 이름으로 정한 것이라 다른 객체에
        # 쓰면 어긋났다(619-2). 본문의 조건(진행 중·기간·심각도)은 읽은 목록에 이미 들어 있다.
        # The vSAN object's alerts: its own among everything read. None -> no remark.
        # The sentence's word filters are not applied: the remark says the object has alerts, it is not the same search
        # run again. Filtered, "ks-mgmt-cl01 vSAN 알림 보여줘" counted only the two alerts named "vSAN …" and said
        # "2 (WARNING 2)", hiding the two CRITICAL vMotion ping alerts once more (QA 619-1). Whether a word matches as a
        # word or as a substring is also decided on the target's alert names and went wrong on another object (619-2).
        # The body's conditions (active, period, severity) are already in the list read.
        theirs = []
        if vsan_obj and vsan_obj.get("ids"):
            theirs = [a for a in every if a.get("resourceId") in vsan_obj["ids"]]
            # 안내가 센 알림의 이름: _alert_scoped 가 확인 칩(#384)을 고를 때 쓴다. / The names behind the remark's count,
            # for _alert_scoped to pick the check chip from.
            vsan_obj["alerts"] = [a.get("alert") for a in theirs]
            # 한 번에 읽는 알림은 1,000건(한 쪽)까지다 -- 그 쪽이 가득 찼으면 vSAN 객체의 수도 읽은 것 안의 수일 뿐이다(#658 O-10, R619-3).
            # One read is one page of 1,000 alerts: with that page full, the vSAN object's count is only within what was read.
            vsan_obj["capped"] = len(every) >= self._ALERT_PAGE
        other = 0
        if kind and alerts:
            rids = sorted({a.get("resourceId") for a in alerts if a.get("resourceId")})
            got = await self.invoke_api("getResources", query={"resourceId": rids[:500]}, limit=500, budget=500000)
            if self._alert_read_failed(got) is not None:
                return self._alert_read_failed(got)
            kinds = {(r.get("id") or r.get("identifier")): r.get("kind") for r in _as_records(got.get("data"))}
            wanted = self._ALERT_KIND_SET.get(kind, (kind,))
            before = len(alerts)
            alerts = [a for a in alerts if kinds.get(a.get("resourceId")) in wanted]
            other = before - len(alerts)
        kind_word = kind_ko
        # 이름 있는 알림 답("esx08 호스트 알림 현황")의 머리줄에는 종류가 없었다 -- 이름이 있으면 종류를 읽지 않는다(위 `kind = kind
        # or …`). 문장이 종류를 말했고, 이름으로 거른 뒤 남은 알림의 객체가 모두 그 종류일 때만 대상 앞에 적는다(#767 O-44; "대상(object) '<이름>' 알람 N건" 꼴은 그대로 둔다 -- 시험과 읽는 쪽이 그 꼴을 본다):
        # 종류는 Operations 가 준 객체 종류이지 문장의 낱말이 아니다. 0건이면 적지 않는다(종류를 말해 줄 객체가 없다).
        # A named alert answer ("esx08 호스트 알림 현황") carried no kind on its head line: with a name the kind is not
        # read (see `kind = kind or …` above). It is written before the target (the "대상(object) '<name>' 알람 N건" shape stays as it is) only when the sentence said a kind and every
        # alert left after the name filter sits on an object of that kind (#767 O-44): the kind is the one Operations
        # gave, not the sentence's word. With no alert left nothing is written (no object to say the kind).
        head_kind = ""
        if name and not kind and alerts:
            # 이름을 지운 문장에서 읽는다 -- "prod-host-a 알림" 의 host 는 이름의 일부이지 말한 종류가 아니다(리뷰 R447-2).
            # Read off the sentence without the names: "host" in "prod-host-a 알림" is part of the name, not a kind said.
            said_kind = self._alert_kind(topic_text)
            label = {"Datastore": "데이터스토어", "HostSystem": "호스트", "VirtualMachine": "VM",
                     "ClusterComputeResource": "클러스터"}.get(said_kind or "", "")
            if label and all(rkind.get(a.get("resourceId")) == said_kind for a in alerts):
                head_kind = f"{label}({said_kind}) "
        # 이름 + 종류는 호스트 부분(첫 라벨)으로 걸렀으므로 첫 줄에도 그것을 적는다 / name + kind filtered by the host label
        held = "·".join(dict.fromkeys(n.lower().split(".")[0] for n in names)) if kind else name
        rng = body.get("startTimeRange")
        period = (f"{self._kst(rng['startTime'])[:16]} ~ {self._kst(rng['endTime'])[:16]} KST"
                  if rng else "현재 진행 중")

        def beside_note(zero: bool, brief: bool = False, counts: bool = True) -> str:
            return self._vsan_beside_note(vsan_obj, theirs, zero, brief, topic=topic, counts=counts,
                                          scope=" ".join(x for x in ("같은 기간" if rng else "",
                                                                     "/".join(crit_read) if crit_read else "") if x))
        if vsan_obj is not None:
            # 대상의 표에 알림이 보이는지: _alert_scoped 가 확인 칩(#384)을 앞에 둘지 정할 때 쓴다(621-6).
            # Whether the target's own table shows alerts, for _alert_scoped to place the check chip (621-6).
            vsan_obj["zero"] = not alerts
        if not alerts:
            # 이름 + 종류("esx08 호스트의 데이터스토어 알림")의 0건은 대상에 종류도 적는다 -- "대상 'esx08' 알람 0건" 은 호스트
            # 자신을 센 것으로 읽힌다. / Zero for name + kind says the kind too: "target 'esx08' 0 alerts" reads as the host itself.
            # 이름 + 종류는 이름 부분 일치로 거른 것이다 -- "esx08 의 VM" 은 그 호스트에서 도는 VM 으로 읽히는데, 실제로는
            # 이름에 esx08 이 든 VM 이다(관리자 QA #447 F5). / Name + kind filtered by a substring of the name: "esx08 의 VM"
            # reads as the VMs running on that host, but it is the VMs whose name holds esx08 (admin QA on #447 F5).
            target = (f"이름에 '{held}' 포함된 {kind_word}({kind})" if name and kind and kind_word else
                      name or (f"{kind_word}({kind}) 객체" if kind else ""))
            # korean: 상태 색 답(fix_chips)은 문장을 넘기지 않는다 -- 빈 문장을 "한국어 아님" 으로 읽어 0건인 "왜 RED 야?" 답에
            # 칩이 하나도 없었다(612-R3-5). #447 뒤로는 이름이 정확히 맞는 객체만 세어 컴퓨트 클러스터의 0건이 흔하다.
            # korean: the colour answer (fix_chips) passes no sentence, and the empty one read as "not Korean", so a zero
            # "why RED" answer had no chip at all (612-R3-5). Since #447 counts the exactly named object only, a compute
            # cluster with zero alerts is the common case.
            zero = await self._alert_summary_zero(alert_op, body, period, topic, target=target, asked=request,
                                                  korean=True if fix_chips and not request else None)
            if kind and other and isinstance(zero.get("reply"), str):
                # 종류로 걸러 0건이면 걸러낸 수를 첫 줄에 -- 빈손을 "없음" 으로 읽지 않게.
                zero["reply"] = zero["reply"].replace(" 0건입니다.", f" 0건입니다(다른 종류 객체의 알림 {other}건은 제외, "
                                                      f"excluded {other} on other object types).", 1)
            elif elsewhere and of_target and isinstance(zero.get("reply"), str):
                # 조건 때문에 0건이지 대상이 조용한 것은 아니다 -- 대상의 알림 수를 같은 줄에(QA 616-1).
                # Zero because of the word, not because the target is quiet: its own total goes on the same line.
                # 수가 무엇을 센 것인지 적는다 -- 심각도로 좁힌 1건을 "모두 1건" 이라 했다(진행 중은 2건, 616-R2-2).
                # What the count covers is said: 1 alert narrowed by severity was called "1 in all" (2 active).
                beside = (f"같은 조건의 {whose} 알림은 {of_target}건, {of_target} on the target under the same conditions"
                          if crit_read or rng or not body.get("activeOnly") else
                          f"{whose}{' ' if whose.endswith(chr(39)) else ''}의 진행 중 알림은 모두 {of_target}건, "
                          f"{of_target} active on the target in all")
                zero["reply"] = zero["reply"].replace(" 0건입니다.", f" 0건입니다({beside}).", 1)
            # 머리말(객체 0개·확인 실패)은 0건 답에도 -- 전체가 0건이면 머리말 없이 "0건" 만 나갔다.
            # The lead (no such object / lookup failed) goes on the zero answer too; with no alerts at all it was dropped.
            if lead and isinstance(zero.get("reply"), str) and not zero["reply"].startswith(lead):
                zero["reply"] = lead + zero["reply"]
            if no_object and isinstance(zero, dict):
                zero.setdefault("used", {})["no_object"] = [self._said_names([n]) for n in no_object]
            if theirs and isinstance(zero.get("reply"), str) and zero.get("ok"):
                # 0건이라는 말과 vSAN 객체의 건수를 한 문장에 둔다 -- 다음 문장으로 떼면 모델이 "0건입니다" 만 옮긴다.
                # 다른 말이 이미 이어 붙은 첫 줄("0건입니다(같은 조건의 …)")에는 그 줄 끝에 붙인다.
                # Zero and the vSAN object's count share one sentence: as a second sentence the model copies "0건입니다"
                # alone. A first line that already carries a remark ("0건입니다(…)") gets it at the end of that line.
                # 꼴마다 원래 답(칩 포함)에서 새로 맞춘다 -- 긴 꼴을 맞추느라 뺀 칩이 짧은 꼴에서도, 안내를 못 붙이고 문장을 되돌린
                # 답에서도 빠진 채였다(QA 619-5: 안내도 없고 칩도 없는 답).
                # Each form is fitted from the answer as it came, chips and all: those dropped while fitting the long
                # form stayed dropped for the short one, and for the answer put back without the remark (QA 619-5: no
                # remark and no chips either).
                cap0 = budget or self.config.max_response_chars
                line, sep, tail = zero["reply"].partition("\n")
                ends = line.endswith(" 알람 0건입니다.")

                def with_note(note, base=zero):
                    out = dict(base)
                    if not note:
                        return out
                    out["reply"] = (line[:-len(" 0건입니다.")] if ends else line) + note + sep + tail
                    # 0건 답의 칩은 남은 자리에 맞춰 이미 붙어 있다 -- 안내가 들어갈 자리는 뒤의 칩부터 비워 낸다.
                    # The zero answer's chips already fill the room left; the remark takes it back from the last chip on.
                    while wire_len(out) > cap0 and out.get("next"):
                        out["next"] = out["next"][:-1]
                        if not out["next"]:
                            del out["next"]
                    return out
                zero, fitted_note = self._fit_vsan_note([beside_note(ends, brief) for brief in (False, True)],
                                                        with_note, cap0)
                if fitted_note:
                    vsan_obj["said"] = True
            if len(every) >= self._ALERT_PAGE and zero.get("ok") and isinstance(zero.get("reply"), str):
                # 읽은 쪽(1,000건)이 가득 찼으면 대상의 0건도 "읽은 것 안에 없음" 일 뿐이다 -- "ks-wld-cl01 알림 보여줘" 가
                # 그 클러스터의 알림이 첫 쪽 밖에 있는데 "대상 'ks-wld-cl01' 알람 0건입니다" 로 단정했고, "'ks-mgmt-cl01'
                # 알람은 0건이나 … vSAN 객체 … 2건 이상" 은 한 문장에 단정과 하한을 섞었다(리뷰 R806-3, 규칙 1: 빈손을 "없음" 으로
                # 바꿔 말하지 않는다). 1,000건 미만이면 이 갈래를 타지 않아 답은 글자까지 그대로다.
                # With the page read (1,000) full, the target's zero is only "none among those read": "ks-wld-cl01 알림
                # 보여줘" said "대상 'ks-wld-cl01' 알람 0건입니다" while its alert lay beyond the page, and "'ks-mgmt-cl01'
                # 알람은 0건이나 … vSAN 객체 … 2건 이상" put an exact zero and a lower bound in one sentence (review
                # R806-3; rule 1: an empty hand is not "none"). Under 1,000 this branch is not taken: the answer is
                # the same to the byte.
                line, sep, tail = zero["reply"].partition("\n")
                for said, bounded in (("은 0건이나", f"은 {self._PAGE_NONE}에는 없으나({self._PAGE_MORE})"),
                                      (" 0건입니다", f"은 {self._PAGE_NONE}에 없습니다({self._PAGE_MORE})")):
                    if said in line:
                        # 바로 뒤에 괄호가 또 오면("…)(다른 종류 객체의 알림 100건은 제외 …)") 한 괄호로 잇는다(리뷰 R809-6).
                        # A bracket following at once is joined into this one (review R809-6).
                        line = line.replace(said, bounded, 1).replace(f"({self._PAGE_MORE})(", f"({self._PAGE_MORE}; ", 1)
                        break
                zero = dict(zero, reply=line + sep + tail)
                cap0 = budget or self.config.max_response_chars
                while wire_len(zero) > cap0 and zero.get("next"):
                    zero["next"] = zero["next"][:-1]
                    if not zero["next"]:
                        del zero["next"]
            return zero

        # 알림 이름 + 심각도별로 묶는다.
        groups = {}
        for a in alerts:
            g = groups.setdefault((a.get("alert") or "-", a.get("criticality") or "-"),
                                  {"n": 0, "active": 0, "res": set(), "last": 0})
            g["n"] += 1
            g["active"] += 1 if a.get("status") == "ACTIVE" else 0
            if a.get("resourceId"):
                g["res"].add(a["resourceId"])
            g["last"] = max(g["last"], a.get("startMs") or 0)
        # 대상 이름: 한 번에 id 로 조회.
        ids = sorted({r for g in groups.values() for r in g["res"]})
        names = {}
        if ids:
            got = await self.invoke_api("getResources", query={"resourceId": ids[:500]},
                                        limit=500, budget=500000)
            names = {(r.get("id") or r.get("identifier")): r.get("name")
                     for r in _as_records(got.get("data"))}

        def who(res):
            nm = sorted(str(names.get(r, r[:8])) for r in res)
            return ", ".join(nm[:2]) + (f" 외 {len(nm) - 2}" if len(nm) > 2 else "")
        group = self._alert_group(request)
        fix = fix and group is None          # 조치 열은 알림 이름별 표에만 붙는다
        if group == "name":
            # 종류(이름)별 많은 순. 같은 이름의 심각도가 둘이면 한 칸에 함께.
            by_name = {}
            for (nm, c), g in groups.items():
                b = by_name.setdefault(nm, {"n": 0, "active": 0, "res": set(), "last": 0, "crit": set()})
                b["n"] += g["n"]
                b["active"] += g["active"]
                b["res"] |= g["res"]
                b["last"] = max(b["last"], g["last"])
                b["crit"].add(c)
            rows = [{"알람(Alert)": self._alert_label(nm), "건수(Count)": b["n"], "진행 중(Active)": b["active"],
                     "심각도(Severity)": "/".join(sorted(b["crit"], key=lambda c: self._CRIT_ORDER.get(c, 9))),
                     "대상 수(Objects)": len(b["res"]),
                     "최근 발생(Last)": self._kst(b["last"])[5:16] if b["last"] else "-"}
                    for nm, b in sorted(by_name.items(), key=lambda kv: (-kv[1]["n"], kv[0]))]
        elif group == "object":
            by_obj = {}
            for a in alerts:
                rid = a.get("resourceId") or "-"
                b = by_obj.setdefault(rid, {"n": 0, "active": 0, "names": {}})
                b["n"] += 1
                b["active"] += 1 if a.get("status") == "ACTIVE" else 0
                nm = a.get("alert") or "-"
                b["names"][nm] = b["names"].get(nm, 0) + 1
            rows = [{"대상(Object)": str(names.get(rid, rid[:8])), "건수(Count)": b["n"], "진행 중(Active)": b["active"],
                     "알림 종류 수(Kinds)": len(b["names"]),
                     "가장 많은 알림(Top)": self._alert_label(max(b["names"], key=b["names"].get))}
                    for rid, b in sorted(by_obj.items(), key=lambda kv: -kv[1]["n"])]
        elif group == "crit":
            by_crit = {}
            for a in alerts:
                b = by_crit.setdefault(a.get("criticality") or "-", {"n": 0, "active": 0, "names": {}})
                b["n"] += 1
                b["active"] += 1 if a.get("status") == "ACTIVE" else 0
                nm = a.get("alert") or "-"
                b["names"][nm] = b["names"].get(nm, 0) + 1
            rows = [{"심각도(Severity)": c, "건수(Count)": b["n"], "진행 중(Active)": b["active"],
                     "알림 종류 수(Kinds)": len(b["names"]),
                     "가장 많은 알림(Top)": self._alert_label(max(b["names"], key=b["names"].get))}
                    for c, b in sorted(by_crit.items(), key=lambda kv: self._CRIT_ORDER.get(kv[0], 9))]
        else:
            ordered = sorted(groups.items(), key=lambda kv: (-kv[1]["active"],
                                                              self._CRIT_ORDER.get(kv[0][1], 9),
                                                              -kv[1]["n"]))
            rows = [{"알람(Alert)": self._alert_label(name), "_full": name, "심각도(Severity)": c, "건수(Count)": g["n"],
                     "진행 중(Active)": g["active"], "대상(Object)": who(g["res"]) or "-",
                     "최근 발생(Last)": self._kst(g["last"])[5:16] if g["last"] else "-",
                     "_last": g["last"]}
                    for (name, c), g in ordered]
        # 진행 중(ACTIVE) 알림의 종류 표는 단계 표시(alert_tiers.py, 2026-10-26 관리자): 단계 순 + 최근 순, 가장 높은
        # 단계(또는 문장이 부른 단계)만 표, 아래 단계는 건수, 다음 단계는 "나머지 보여줘". 기간 질문은 전과 같다.
        # The ACTIVE kinds table is tiered (alert_tiers.py, admin 2026-10-26): level then newest, the highest (or
        # named) level only, the levels below as counts, the next level by paging. A period question is as before.
        tiered = group is None and not rng and not fix
        tiers = tier_counts = None
        if tiered:
            rows, tiers = alert_tiers.arrange(rows, lambda r: r["심각도(Severity)"], lambda r: r["_last"])
            tier_counts = alert_tiers.weighted(tiers, rows, lambda r: int(r["건수(Count)"]))
            # 부른 단계가 0건이면 다른 단계를 요약하지 않는다 -- "정보 알림 현황 요약해줘" 가 CRITICAL
            # 요약으로 답했다(#341). 목록 경로의 absent_named 와 같은 규칙(규칙 1).
            # A named level with no rows is answered as 0, never with another level's summary --
            # the same rule the list path applies (#341, rule 1).
            gone = alert_tiers.absent_named(tier_counts, request)
            if gone:
                said = "/".join(gone)
                full = len(every) >= self._ALERT_PAGE
                head = (f"알림(Alerts) 진행 중(ACTIVE) {self._page_bounded(sum(n for _, n in tier_counts), len(every))} 중 {said} "
                        + (f"알림은 {self._PAGE_NONE}에 없습니다" if full else "0건입니다")
                        + f" -- {alert_tiers.counts(tier_counts)}.")

                def level_gone(note):
                    return {"status": "ok", "ok": True, "reply": head + note,
                            # 한국어 안내다 -- 영문 지시 조각이 답에 섞여 나온 적이 있다(#259, #372 10, #658 O-24).
                            # In Korean: fragments of an English instruction have shown up in answers (#259).
                            "note": ((f"{said} 단계의 진행 중(ACTIVE) 알림은 읽은 1,000건 안에 없습니다(전체는 확인 못 함). " if full else
                                      f"{said} 단계의 진행 중(ACTIVE) 알림은 0건입니다. ")
                                     + "`reply` 를 그대로 옮기고, 다른 단계의 요약을 답으로 내지 않습니다."),
                            "next": [f"{lv} 알림 보여줘" for lv, _ in tier_counts[:2]],
                            "used": {"op_id": alert_op.op_id, "method": "POST", "path": alert_op.full_path}}
                # 이 첫 줄은 게이트웨이의 파이가 읽는다 -- 안내에 심각도 내역을 싣지 않는다(_vsan_beside_note 의 counts).
                # The gateway's pie reads this first line: the remark carries no severity detail (see counts there).
                out, fitted_note = self._fit_vsan_note(
                    [beside_note(False, counts=False), beside_note(False, brief=True)] if theirs else [],
                    level_gone, budget or self.config.max_response_chars)
                if fitted_note:
                    vsan_obj["said"] = True
                return out
            t_start, t_n, t_names = alert_tiers.pick(tiers, request)
            t_first = alert_tiers.level_index(tiers, t_names[0]) if t_names else 0
            t_above = alert_tiers.above_line(tier_counts, t_first)
            t_all = alert_tiers.counts(tier_counts)
            # 부른 단계부터 맡긴다 -- 부르지 않은 위 단계는 이어 보지 않는다. / Paged from the named level on.
            rows, tiers, tier_counts = rows[t_start:], tiers[t_first:], tier_counts[t_first:]
        # 표·첫 줄에는 줄인 이름(_alert_label), KB 찾기와 조치 질문에는 원래 이름 -- 줄인 이름으로는 제목이 맞지 않는다.
        # The shortened name goes in the table and head line; the KB lookup and fix chips keep the full one.
        full_names = [r.pop("_full", r.get("알람(Alert)")) for r in rows]
        # 확인 칩(#384)이 쓸 대상 -- 아래 fix 갈래가 열을 지우기 전에. / The objects for the check chip, before `fix` drops the column.
        shown_objects = [r.get("대상(Object)") for r in rows]
        for r in rows:
            r.pop("_last", None)
        # "어제부터 오늘까지 발생한 알림이랑 해결방법" -- 알림마다 제목 일치 KB(kb_links.json) 한 개,
        # 해결 방법(Operations 권고)은 "<알림> 알림 조치 방법은?" 추천으로(_alert_fix_query).
        if fix:
            links = self._kb_links()
            for r, full in zip(rows, full_names):
                kb = links.get(re.sub(r"[^a-z0-9가-힣]+", "", str(full).lower()))
                r["KB"] = f"KB {kb[0]}" + (f" +{len(kb) - 1}" if len(kb) > 1 else "") if kb else "-"
                del r["대상(Object)"]

        used = {"op_id": alert_op.op_id, "groups": len(rows)}
        if no_object:
            # 첫 줄과 같이 자른다(_said_names): `used` 도 나가는 글이라 여기의 1,211자만으로 상한 1,000 을 넘었다(#767 O-39).
            # Cut as on the first line (_said_names): `used` is on the wire too, and 1,211 characters here alone
            # put the answer over a 1,000 cap (#767 O-39).
            used["no_object"] = [self._said_names([n]) for n in no_object]
        cap = budget or self.config.max_response_chars

        # 첫 줄은 결론 한 문장, 나머지는 세부 표(2026-10-13 자동 대조: 긴 첫 줄은 gemma 가 줄여 썼다).
        # 기간을 첫 줄에(짧게) -- 항목 표가 빠지면 "언제" 가 사라진다(2026-10-14).
        # 기간 말을 어떻게 읽었는지도 날짜 앞에("이번 주(this week, 월요일 00:00부터) 10-19 00:00 ~ …").
        # 날짜에는 요일도 -- gemma 가 앞의 "이번 주(…월요일 00:00부터)" 를 지우고 날짜만 옮겼다(2026-10-20
        # 확인). 날짜는 지운 적이 없어 "10-19(월) 00:00 ~ 10-20(화)" 이면 지워져도 월요일부터인 것이 보인다.
        basis = self._period_basis(request) if rng else ""

        def day(ms):
            import datetime as _dt
            s = self._kst(ms)
            wd = "월화수목금토일"[_dt.datetime.strptime(s[:10], "%Y-%m-%d").weekday()]
            return f"{s[5:10]}({wd}) {s[11:16]}"
        when = ((f"{basis} " if basis else "")
                + f"{day(rng['startTime'])} ~ {day(rng['endTime'])} KST "
                if rng else "")
        active = sum(1 for a in alerts if a.get("status") == "ACTIVE")
        # 대상은 첫 줄에 -- 표가 잘리면 "어느 객체의 알람인지" 가 사라진다(QA 2026-10-15).
        short = (lead + f"{when}"
                 + (f"이름에 '{held}' 포함된 {kind_word}({kind}) 객체의 " if name and kind and kind_word else
                    (f"{head_kind}대상(object) '{name}' " if name else "") + (f"{kind_word}({kind}) 객체의 " if kind else ""))
                 + (f"알람 이름에 '{topic}' 포함된 " if topic else "")
                 # Totals on the first line: once the table is cut to fit, its Active column no longer adds up
                 # to the whole and "진행 중 몇 건?" had no answer (admin QA on #16, 2026-10-20).
                 + f"알람 {len(alerts)}건(진행 중 {active}건, 해소 {len(alerts) - active}건)이 있습니다.")
        if len(every) >= self._ALERT_PAGE:
            # 가득 찬 쪽에서 센 수는 하한이다(리뷰 R806-3) -- 건수 꼴("알람 N건(진행 중 …")은 그대로 두고(게이트웨이가 그 꼴을
            # 읽는다) 뒷말만 바꾼다. / A count off a full page is a lower bound (review R806-3): the "알람 N건(진행 중 …"
            # shape stays as it is (the gateway reads it) and only what follows says so.
            # 괄호 둘이 잇달아 나왔다("알람 99건(진행 중 …)이 읽은 1,000건 안(알림이 …)에 있습니다", #767 O-51 리뷰 R806b-2) --
            # 까닭은 문장 끝에 따로 적는다(아래 capped). / Two brackets ran together; the reason is a sentence of its own (below).
            short = short[:-len("이 있습니다.")] + f"이 {self._PAGE_NONE}에 있습니다."
        tie = len(rows) > 1 and group in ("name", "object") and rows[0]["건수(Count)"] == rows[1]["건수(Count)"]
        if group == "object" and rows:
            short = short[:-len("있습니다.")] + (f"있고, 알림이 가장 많은 대상은 '{rows[0]['대상(Object)']}' "
                                               f"{rows[0]['건수(Count)']}건입니다(by object)."
                                               + (" 같은 건수의 대상이 더 있음(tie)." if tie else ""))
        elif group == "name" and rows:
            short = short[:-len("있습니다.")] + (f"있고, 가장 자주 발생한 것은 '{rows[0]['알람(Alert)']}' "
                                               f"{rows[0]['건수(Count)']}건입니다(most frequent)."
                                               + (" 같은 건수의 알림이 더 있음(tie)." if tie else ""))
        elif group == "crit" and rows and len(every) >= self._ALERT_PAGE:
            # 가득 찬 쪽: "… 읽은 1,000건 안 -- 심각도별" 로 문장이 끊겼다 -- 하한임을 그 자리에 적는다(#767 O-51).
            # Off a full page the sentence broke off as "… 읽은 1,000건 안 -- 심각도별": the bound is said right there.
            short = short[:-len(f"이 {self._PAGE_NONE}에 있습니다.")] + " -- 심각도별(by severity, 읽은 1,000건 기준) " + \
                ", ".join(f"{r['심각도(Severity)']} {r['건수(Count)']}건" for r in rows) + "."
        elif group == "crit" and rows:
            short = short[:-len("이 있습니다.")] + " -- 심각도별(by severity) " + \
                ", ".join(f"{r['심각도(Severity)']} {r['건수(Count)']}건" for r in rows) + "."
        # 항목/값 표(기간·진행 중·해소·심각도·조치 상태)는 두지 않는다. 받는 사람에게는 첫 줄과 알림 표면
        # 충분하고, 심각도·진행 중은 알림 표의 열에 있다(2026-10-20 사용자: "첫 줄만 의미가 있고 아래 항목과
        # 값은 빼줘. 기간을 어떻게 정했는지는 보여줘야지"). 기간·읽은 방법은 첫 줄에, 잘림은 첫 줄 끝
        # (paging.rest_note)에 붙는다.
        if fix:
            # Without this a "-" KB cell read as "no fix exists" (admin QA on #16).
            short += " 해결 방법: 알림별 Operations 권고는 아래 추천 질문, KB 는 제목이 같은 Broadcom KB('-' = 같은 제목 KB 없음)."

        if tiered:
            # 단계별 건수를 첫 줄에, 보이는 단계와 아래 단계 안내도. / Per-level counts on the first line, the level
            # shown and the levels below too.
            short = short[:-len("있습니다.")] + f"있습니다 -- {t_all}."
            if t_above:
                short += " " + t_above
            # 단계가 하나뿐이면 전부 보이는 것이라 적지 않는다. / One level only: everything is shown, no note.
            if len(tier_counts) > 1 or t_above:
                short += f" {'/'.join(t_names)} 단계 {t_n}건을 표시합니다(showing level)."
        if len(every) >= self._ALERT_PAGE:
            short += f" {self._PAGE_MORE}."

        n_all = t_n if tiered else len(rows)
        # vSAN 객체 안내는 대상의 결론 문장 바로 뒤, 잘림·아래 단계 안내보다 앞 -- render 가 재는 첫 줄 안에 있어 길면 표 행이 준다.
        # The vSAN remark follows the target's own sentence, before the cut and below-level notes: inside the first line
        # render measures, so a long one costs table rows, not the cap.
        beside_line = ""

        def render(k):
            # 잘림·아래 단계 안내를 잰 뒤에 붙였더니 안내 길이만큼 상한을 넘겼다(#354, 158: 1,794/1,500) -- 안내까지 재서 줄인다.
            # The cut and below-line notes were added after measuring and pushed the answer over the cap (#354):
            # measure with them in.
            head = short + beside_line
            if tiered and k >= t_n:
                below = alert_tiers.below_line(tier_counts, len(t_names))
                head += (" " + below) if below else ""
            if k < n_all:
                # Rows are alert kinds, not alerts: "알람 80건 … 나머지 44건" read as 44 alerts (admin QA on #16).
                head += f" 알람 종류(kinds) {n_all}개 중 {k}개 표시. " + paging.rest_note(k, n_all, unit="개")
            return {"status": "ok", "ok": True, "reply": self._reply_with_info(head, [], rows[:k]),
                    "used": used}
        k = n_all

        def fitted(note):
            # 안내마다 행을 처음부터 다시 줄인다 -- 짧은 꼴은 긴 꼴이 내준 행을 되찾고, 안내 없는 답은 안내가 없던 때와 같다.
            # Rows are cut afresh for each remark: the short form wins back the rows the long one cost, and the answer
            # without a remark is the one there was before it.
            nonlocal k, beside_line
            beside_line, k = note, n_all
            out = render(k)
            while k > 1 and wire_len(out) > cap:
                k -= 1
                out = render(k)
            return out
        forms = [beside_note(False), beside_note(False, brief=True)] if theirs else []
        result, fitted_note = self._fit_vsan_note(forms, fitted, cap)
        if fitted_note and fitted_note == forms[0] and cap <= self._NARROW_REMARK_CAP:
            # 좁은 상한에서 긴 안내가 표 행을 밀어내면 짧은 꼴로 -- 상한 1,000 에서 긴 줄이 대상 자신의 알림 행을 1~3행 밀어냈다
            # (#658 O-11, 619-4). 그때는 행이 먼저다: 안내가 말하는 객체 이름은 첫 칩에 남는다. 행이 같으면 긴 꼴 그대로. 1,500(159)
            # 부터는 긴 안내가 행보다 먼저라는 #619 의 결정 그대로다(test_a_long_table_gives_up_rows_for_the_sentence).
            # Under a narrow cap the long remark costing table rows gives way to the short form: at 1,000 it pushed one to
            # three of the target's own rows out. There rows come first; the object it names stays in the first chip. Equal
            # rows keep the long form. From 1,500 (159) on, #619's decision stands: the long remark before rows.
            k_long = k
            short_out = fitted(forms[1])
            if k > k_long and wire_len(short_out) <= cap:
                result, fitted_note = short_out, forms[1]
            else:
                result = fitted(forms[0])
        if fitted_note:
            vsan_obj["said"] = True
        paging.remember("알람 종류(Alert kinds)", rows, k, self.config.paging, tiers=tiers, tier_counts=tier_counts,
                        unit="개")
        # fix_chips: 단계 표(tiered)는 그대로 두고 칩만 조치 질문으로 -- 상태 색 답(_health_reason_query)의 칩이 일반 칩이었다.
        # fix_chips: keep the tiered table and offer only the fix questions -- the colour answer's chips were generic.
        # 조치 질문은 어느 갈래에서나 _offer_alert_chips 를 거친다 -- "왜 RED 야?"(fix_chips)·조치 목록(fix) 갈래만 정의 확인
        # 없이 칩을 권해, 정의가 없는 이름의 칩이 다시 나왔다(독립 재QA 612-R2-2). 이 갈래는 건수 많은 것부터.
        # Every branch offers the fix questions through _offer_alert_chips: the "why RED" (fix_chips) and fix-list
        # branches alone skipped the definition check and offered chips nothing answers (re-QA 612-R2-2).
        if fix or fix_chips:
            top = sorted(zip(rows[:k], full_names[:k], shown_objects[:k]), key=lambda rf: -rf[0]["건수(Count)"])
            await self._offer_alert_chips(result, [(full, obj) for _r, full, obj in top], [suggest.NEXT_TEXT["alert_week"]],
                                          request, cap, wrapped=True, korean=None if request else True)
        else:
            # 표에 보인 알림(가장 높은 단계부터)의 조치 질문 -- @_offers 의 일반 칩 대신(#413).
            # The fix questions of the alerts shown, worst level first -- instead of @_offers' generic chips (#413).
            await self._offer_alert_chips(result, list(zip(full_names[:k], shown_objects[:k])),
                                          [suggest.NEXT_TEXT["critical24"]], request, cap, wrapped=True)
        return result

    async def _alert_summary_zero(self, alert_op, body, period, topic="", target="", asked="",
                                  korean: Optional[bool] = None):
        """조건에 맞는 알림이 0건일 때. 한 줄만 주면 허술했고(2026-10-12 "표가 안 나온다")
        gemma 가 "심각도: 0건" 을 "최종 통계: 0건" 으로 바꿔 적었다. 같은 기간의 전체 알림과
        지금 진행 중인 심각 알림을 표로 함께 준다 -- 0건이 무엇을 뜻하는지 보이게."""
        rows = []
        crit = body.get("alertCriticality")
        crit_word = "·".join(crit) if crit else ""
        label = f"{crit_word} 알람(alerts)" if crit else "알람(alerts)"
        if topic:
            label = f"이름에 '{topic}' 포함(name contains) " + label
        if target:
            # "이름에 'esx08' 포함된 VM(…)" 은 이미 대상 표현이다(이름 + 종류, F5) -- 따옴표 안에 다시 넣지 않는다.
            # "이름에 'esx08' 포함된 VM(…)" is already a target phrase (name + kind, F5); it is not quoted again.
            label = (f"{target} 객체의 " if target.startswith("이름에 ") else f"대상(object) '{target}' ") + label
        scope = "기간 내" if body.get("startTimeRange") else "진행 중(ACTIVE)"
        rows.append({"항목(Item)": f"{scope} {label}", "건수(Count)": "0"})
        if crit or topic or target:
            wide = {k: v for k, v in body.items() if k != "alertCriticality"}
            got = await self.invoke_api(alert_op.op_id, query={"pageSize": 1000}, body=wide,
                                        budget=5_000_000)
            if self._alert_read_failed(got) is not None:
                return self._alert_read_failed(got)
            every = [a for a in _as_records(got.get("data")) if isinstance(a, dict)]
            by = {}
            for a in every:
                by[a.get("criticality") or "-"] = by.get(a.get("criticality") or "-", 0) + 1
            detail = ", ".join(f"{k} {by[k]}" for k in sorted(by, key=lambda k: self._CRIT_ORDER.get(k, 9)))
            # 가득 찬 쪽에서 센 수는 하한이다 -- 표의 "진행 중(ACTIVE) 전체 알람 | 1000" 이 정확한 수처럼 나갔다(#767 O-51).
            # A count off a full page is a lower bound: the table's "… 전체 알람 | 1000" read as an exact number.
            more = " 이상(읽은 1,000건 기준)" if len(every) >= self._ALERT_PAGE else ""
            rows.append({"항목(Item)": f"{scope} 전체 알람(all severities)",
                         "건수(Count)": f"{len(every)}{more}" + (f" ({detail})" if detail else "")})
        now = await self.invoke_api(alert_op.op_id, query={"pageSize": 1000},
                                    body={"activeOnly": True,
                                          "alertCriticality": ["CRITICAL", "IMMEDIATE"]},
                                    budget=5_000_000)
        if self._alert_read_failed(now) is not None:
            return self._alert_read_failed(now)
        active = [a for a in _as_records(now.get("data")) if isinstance(a, dict)]
        # 이 행을 위해 읽어 놓고 표에 넣지 않았다(QA 2026-10-16: docstring 이 약속한 행이 없었다) --
        # "기간 내 0건" 만 보면 지금도 아무 일 없는 것처럼 읽힌다. 물은 것이 바로 이것(진행 중 심각
        # 알림, 이름·대상 조건 없음)이면 첫 행과 같은 말이라 다시 적지 않는다.
        if body.get("startTimeRange") or not crit or topic or target:
            rows.append({"항목(Item)": "지금 진행 중 CRITICAL·IMMEDIATE 알람(ACTIVE now)",
                         "건수(Count)": f"{len(active)}" + (" 이상(읽은 1,000건 기준)" if len(active) >= self._ALERT_PAGE else "")})
        # "지금 진행 중인" 을 gemma 가 "즉시 실행이 필요한" 으로 옮겼다(2026-10-12) -- 괄호 영어.
        rng0 = body.get("startTimeRange")
        head = ((f"{self._kst(rng0['startTime'])[5:16]} ~ {self._kst(rng0['endTime'])[5:16]} KST " if rng0
                 else "지금 진행 중(ACTIVE now) ")
                + ((f"{target} 객체의 " if target.startswith("이름에 ") else f"대상(object) '{target}' ") if target else "")
                + (f"알람 이름에 '{topic}' 포함된 " if topic else "")
                + (f"{crit_word} 알람" if crit else "알람") + " 0건입니다.")
        rows.insert(0, {"항목(Item)": "기간(Period)",
                        "건수(Count)": (f"{period} (startTime 기준)" if body.get("startTimeRange")
                                        else "지금 진행 중(ACTIVE now)")})
        out = {"status": "ok", "ok": True, "reply": self._reply_with_table(head, rows),
               "used": {"op_id": alert_op.op_id}}
        # 0건 답도 알림 쪽 질문만 권한다 -- "지난 24시간 심각도 높은 알람은?" 0건 밑에 "가장 시급한 개선 항목은?"·"클러스터별
        # 용량 남은 기간은?" 이 붙었다(159 2026-11-13, #413). 표가 방금 센 것(진행 중 알림, 지난 7일)을 이어 묻게 한다.
        # The zero answer offers alert questions too: under "0 critical alerts in 24 hours" came improvement and capacity
        # chips (159, #413). It leads on to what the table just counted: the alerts open now, the last seven days.
        # 방금 물은 것과 같은 질문은 권하지 않는다: 진행 중 0건을 답한 뒤 "진행 중 알림 보여줘", "지난 7일 알람 요약은?" 0건 뒤
        # 자기 자신(독립 QA 612-2). / Never the question just asked: not "open alerts" after answering that none is open.
        # 같은지는 문장이 아니라 답의 조건으로 정한다: "지난 7일 알림 요약" 은 칩 "지난 7일 알람 요약은?" 과 글자가 달라
        # 0건 답이 자기 자신을 권했다(독립 재QA 612-R2-3). / Decided by what was answered, not by comparing sentences:
        # "알림" vs the chip's "알람" let a seven-day zero answer offer itself (re-QA 612-R2-3).
        plain = not crit and not topic and not target
        rng = body.get("startTimeRange") or {}
        days = ((rng.get("endTime", 0) - rng.get("startTime", 0)) / 86_400_000) if rng else 0
        tails = [] if plain and not rng else [self._OPEN_ALERTS_CHIP]
        if not (plain and 6.5 <= days <= 7.5):
            tails.append(suggest.NEXT_TEXT["alert_week"])
        return await self._offer_alert_chips(out, [], tails, asked, self.config.max_response_chars, wrapped=True,
                                             korean=korean)

    # 알림 이름 조건. "지난 24시간 GPU 관련 알림", "esx08 GPU 온도 알림" 이 GPU 와 관계없는 NTP
    # 알림 목록으로 나갔다(2026-10-12) -- 질문의 주제 낱말을 알림 이름에서 찾는다. 묶음끼리는
    # 모두 맞아야 한다("GPU 온도" = GPU 이고 temperature).
    _ALERT_TOPICS = {"gpu": ("gpu",), "그래픽": ("gpu",), "vgpu": ("gpu",),
                     "온도": ("temperature",), "temperature": ("temperature",),
                     # "데이터스토어 용량 경보가 걸린 대상 있어?" 가 진행 중 알림 전체로 나갔다(2026-10-19 A 17번).
                     "용량": ("capacity", "space", "full", "usage", "disk", "provision"),
                     "공간": ("space", "capacity", "full", "disk"), "capacity": ("capacity", "space", "full")}

    # 알림을 묶는 기준. "경보를 심각도별로 집계해줘" 는 심각도마다 한 줄, "이번 주 가장 자주 발생한 경보 종류는?"
    # 는 알림 이름마다 한 줄(많은 순)이다. 둘 다 목록으로 나갔다(2026-10-19 A 14·18번).
    # "알림 중 가장 많이 발생한 호스트는?" 은 대상별이다 -- 알림 이름별로 답했다(QA 7c5bad6 L4).
    _ALERT_GROUPS = (("object", re.compile(r"(?:대상|객체|호스트|vm|가상\s*머신|클러스터|데이터\s*스토어)\s*별|"
                                           r"가장\s*(?:많이|자주)\s*(?:발생|걸린|뜬|난)\S*\s*"
                                           r"(?:대상|객체|호스트|vm|가상\s*머신|클러스터|데이터\s*스토어)|by\s*object")),
                     ("crit", re.compile(r"심각도\s*별|등급\s*별|severity|criticality|by\s*level")),
                     ("name", re.compile(r"종류\s*별|종류는|이름\s*별|가장\s*(?:자주|많이)|자주\s*(?:발생|뜨|나)|빈도|"
                                         r"most\s*(?:frequent|common)|top\s*alerts?")))
    # 알림이 걸린 객체의 종류. 질문이 종류를 말하면 그 종류 객체의 알림만.
    _ALERT_KINDS = (("Datastore", re.compile(r"데이터\s*스토어|datastore")),
                    ("HostSystem", re.compile(r"호스트|esxi|host(?!\s*cpu)")),
                    ("VirtualMachine", re.compile(r"(?<![a-z])vms?(?![a-z])|가상\s*머신")),
                    ("ClusterComputeResource", re.compile(r"클러스터|cluster")))
    # 한 낱말이 가리키는 Operations 종류 묶음. vSAN 클러스터는 VirtualSANDCCluster 다.
    _ALERT_KIND_SET = {"ClusterComputeResource": ("ClusterComputeResource", "VirtualSANDCCluster")}
    # NSX·vSAN·Supervisor 객체는 다른 어댑터의 다른 종류에 알림이 걸린다 -- 종류로 거르면 있는 알림이 0건이 됐다
    # ("NSX 호스트 전송 노드 알림", "vSAN 클러스터 경보", QA 7c5bad6 H4). 그런 말이 있으면 종류로 거르지 않는다.
    _ALERT_KIND_OFF = re.compile(r"nsx|vsan|edge|엣지|전송\s*노드|transport|supervisor|슈퍼바이저|vks|쿠버네티스|kubernetes")

    def _alert_group(self, request: str) -> Optional[str]:
        low = request.lower()
        return next((key for key, rx in self._ALERT_GROUPS if rx.search(low)), None)

    def _alert_kind(self, request: str) -> Optional[str]:
        low = request.lower()
        if self._ALERT_KIND_OFF.search(low):
            return None
        return next((kind for kind, rx in self._ALERT_KINDS if rx.search(low)), None)

    def _alert_name_filter(self, request: str):
        """질문에 있는 주제 낱말 -> 알림 이름에서 찾을 말 묶음(없으면 빈 튜플).

        따옴표 안의 말은 낱말마다 한 묶음이다: '경보 정의 중 "host cpu" 와 관련된 것' 이 정의 이름으로
        걸러지지 않고 진행 중 알림 목록으로 나갔다(2026-10-19 A 16번)."""
        low = request.lower()
        groups = []
        for phrase in re.findall(r"(?<![a-z])[\"'“”‘’]([^\"'“”‘’]{2,40})[\"'“”‘’]", low):
            for word in re.findall(r"[a-z0-9가-힣]{2,}", phrase):
                # '"경보" 목록' 의 경보는 알림이라는 말이지 이름 조건이 아니다(QA L3).
                if re.fullmatch(r"알림|알람|경보|경고|alerts?|alarms?|목록|정의", word):
                    continue
                if (word,) not in groups:
                    groups.append((word,))
        for word, needles in self._ALERT_TOPICS.items():
            if word in low and needles not in groups:
                groups.append(needles)
        return tuple(groups)

    def _detect_alert_query(self, request: str):
        """경고/알림 질문이면 alerts/query 에 보낼 필터를, 아니면 None.

        Operations 는 알림을 이미 심각도별로 분류해 두었다. 우리는 계산하지
        않고 POST /api/alerts/query 로 조건을 보내 가져오기만 한다. 이 헬퍼는
        질문에서 "알림/경고" 여부와 "심각도 높은" 여부를 읽어 필터 dict 를
        만든다.

        Returns:
            {"activeOnly": True, ...} 같은 alerts/query 바디. 알림 질문이
            아니면 None(그러면 이 경로를 타지 않는다).
        """
        low = request.lower()
        # "이슈/장애" 도 Operations 에서는 알림이다("이번 주 인프라 전체 이슈와 조치
        # 현황" 이 검색 점수 5 로 처리 못함이 됐다, 2026-10-08 질문 17).
        # 사용자는 같은 것을 여러 말로 부른다(2026-10-08 사용자: "이슈나 경고 등 다양한
        # 언어로 물어볼 수 있다"). 모델은 문장을 그대로 넘기므로 동의어는 여기서 받는다.
        # "문제" 한 낱말은 너무 넓어("문제 VM 이름") 구로만 넣는다.
        alert_words = ("alert", "alarm", "경고", "알림", "알람", "얼럿", "경보",
                       "이슈", "issue", "장애", "incident", "인시던트", "오류", "에러",
                       "error", "fault", "문제 발생", "문제가 발생", "문제가 생", "문제 있는",
                       "문제가 있는", "트러블", "trouble", "이벤트", "event", "이상 징후",
                       "이상징후", "anomal", "warning")
        if not any(w in low for w in alert_words):
            return None
        body = {"activeOnly": True}
        # "심각도별로 집계" 의 "심각도" 는 묶는 기준이지 조건이 아니다 -- IMMEDIATE 1건만 남았다(2026-10-19 A 14번).
        sev = re.sub(r"심각도|severity|criticality", " ", low)
        if re.search(r"(?<![a-z])critical(?![a-z])|크리티컬|치명", sev) and not re.search(r"immediate|즉시|심각|높은", sev):
            # "Critical 경보" 는 Operations 의 CRITICAL 등급 하나다. IMMEDIATE 가 섞여 나갔다(A 13번).
            body["alertCriticality"] = ["CRITICAL"]
        elif any(w in sev for w in self._HIGH_CRITICALITY):
            body["alertCriticality"] = ["CRITICAL", "IMMEDIATE"]
        # 시간 범위를 알아보면 startTimeRange 로 붙인다. 못 알아보면 안 붙임
        # (전체 기간) -- "어제 6시" 같은 구체 시각은 모델이 begin/end 로 넘긴다.
        span = self._parse_time_range(request)
        # 숫자 없는 "최근"("최근 GPU 오류가 발생한 서버")은 지난 7일로 읽는다(2026-10-14 사용자 결정).
        # 알림 질문에서만 -- 지표 질문의 "최근" 은 현재값이다.
        if span is None and re.search(r"최근(?!\s*\d)|요즘|요새|recent", request.lower()):
            import time as _time
            _end = int(_time.time() * 1000)
            span = (_end - 7 * 86400000, _end)
        if span is not None:
            body["startTimeRange"] = {"startTime": span[0], "endTime": span[1]}
            # 시간 범위를 물으면 활성만이 아니라 그 기간의 알림 전부를 봐야
            # 한다(이미 해소된 것 포함). activeOnly 를 끈다.
            body["activeOnly"] = False
        return body

    def _detect_resource_kind(self, request: str) -> Optional[str]:
        """질문에서 객체 종류를 찾아 대응하는 resourceKind 를 돌려준다.

        "가상 머신 목록 보여줘" -> "VirtualMachine". 못 찾으면 None(그러면 필터를
        붙이지 않고 원래대로 동작한다 -- 조용히 틀리지 않기 위해, 확실할 때만
        붙인다). 긴 낱말부터 보므로 "resource pool"이 "pool"에 가리지 않는다.
        """
        low = request.lower()
        # "네트워크 사용량이 가장 많은 VM" 의 네트워크는 지표다 -- 종류가 포트그룹이 되어 no_data 였다(2026-10-19 159).
        low = re.sub(r"네트워크\s*(?:사용량|사용|트래픽|처리량|수신|송신|대역폭)|network\s*(?:usage|throughput|traffic|received|transmitted)",
                     " ", low)
        return next(self._kind_words(low), None)

    def _kind_words(self, low: str, plural: bool = True):
        """lower() 한 문장이 말한 종류들, 긴 낱말부터(_RESOURCE_KINDS 의 값). 영문 낱말은 경계가 있을 때만(_KIND_BEFORE 주석).
        The kinds a lower-cased sentence names, longest word first. English words only with an edge (see _KIND_BEFORE)."""
        cls = type(self)
        if cls._RESOURCE_KIND_MATCH is None:
            table = []
            for word in sorted(cls._RESOURCE_KINDS, key=len, reverse=True):
                one = many = None
                if word.isascii():
                    # 낱말 안의 공백은 있어도 없어도("virtual machine"·"virtualmachine") -- 공백 제거본에서도 찾던 것과 같다.
                    # A space inside the word may be there or not, as the old squeezed-text lookup allowed.
                    body = r"\s*".join(re.escape(p) for p in word.split())
                    one = re.compile(cls._KIND_BEFORE + body + cls._KIND_AFTER)
                    many = re.compile(cls._KIND_BEFORE + body + "s?" + cls._KIND_AFTER)
                table.append((word, cls._RESOURCE_KINDS[word], one, many))
            cls._RESOURCE_KIND_MATCH = table
        # 한국어는 띄어쓰기가 들쭉날쭉하다("가상 머신" vs "가상머신"). 원문과 공백 제거본 양쪽에서 찾는다.
        # Korean spacing varies ("가상 머신" vs "가상머신"): the text and its squeezed copy are both searched.
        low_nospace = low.replace(" ", "")
        for word, kind, one, many in cls._RESOURCE_KIND_MATCH:
            if one is None:
                hit = word in low or word.replace(" ", "") in low_nospace
            else:
                hit = (many if plural else one).search(low) is not None
            if hit:
                yield kind

    # A3, the shape this server exists to prevent: ok=true, status=200, data={} and nothing that
    # says anything to the user, so the model writes its own story over it. One guard at the single
    # exit of query(), because the generic operation path is not the only route that can produce it
    # -- "클러스터 목록 보여줘" reached it from the resources path with only a technical note
    # ("select matched no fields") attached (QA 2026-11-03).
    _ANSWER_KEYS = ("headline", "reply", "suggested_reply")
    EMPTY_BODY_REPLY = (
        "이 질문에 해당하는 값을 Operations 에서 찾지 못했습니다(no data) -- 값이 0 이라는 뜻이 아닙니다. "
        "대상 이름이나 기간을 붙여 다시 물어봐 주시거나, 제품 용어의 뜻이라면 문서 쪽(vCenter MCP)이 답합니다.")

    def _no_bare_empty(self, request: str, out: Dict[str, Any]) -> Dict[str, Any]:
        """Replace a successful-but-empty answer that says nothing with one that says so.

        `note` is not counted as saying something: it can be a remark about response shape. An
        answer that carries rows, a headline or a reply is returned unchanged, and so is an error.
        """
        if not isinstance(out, dict) or out.get("error"):
            return out
        if not out.get("ok") or out.get("data") not in ({}, [], None):
            return out
        if any(out.get(k) for k in self._ANSWER_KEYS):
            return out
        op = ((out.get("used") or {}).get("op_id")) if isinstance(out.get("used"), dict) else None
        return self._cannot_answer(f"{op or 'the chosen operation'} returned no data for {request!r}",
                                   self.EMPTY_BODY_REPLY, prefix=False)

    async def query(
        self,
        request: str,
        name: str = "",
        query: Any = None,
        select: str = "",
        limit: int = 20,
        sort: str = "",
        top: int = 0,
        budget: Optional[int] = None,
    ) -> Dict[str, Any]:
        """자연어 한 문장 하나를 답한다. 판정은 `_query_routed`, 이 자리는 빈 답 가드뿐이다.
        One sentence, one answer. The routing is `_query_routed`; this is the empty-body guard only."""
        if (request or "").startswith(KIND_MARK):
            # 게이트웨이의 표식 호출(#659 G-04, 관리자 결정 11-19): 그 이름의 Operations 객체 종류만. 이어보기·변화점 기억은
            # 건드리지 않는다 -- 게이트웨이가 버릴 수 있는 답이다(CLAUDE.md 규칙 1 의 표식 호출 예외, R582-5).
            # The gateway's marked call (#659 G-04, admin decision 11-19): the kinds of the Operations objects of that
            # name, nothing else. Paging and chart memory stay as they are: the gateway may discard this answer.
            return await self._object_kinds(request[len(KIND_MARK):].strip() or name)
        # 제품 보안 인증 질문은 어느 경로보다 먼저 -- 뒤에서 걸리면 인증서 목록·엉뚱한 오퍼레이션이 먼저 불린다(#230).
        # A certification question first, before any route that could take "CC 인증서" for a certificate list.
        cert = certification_topic(request)
        if cert is not None:
            return topic_result(cert)
        out = await self._query_routed(request=request, name=name, query=query, select=select,
                                       limit=limit, sort=sort, top=top, budget=budget)
        return self._no_bare_empty(request, out)

    async def _object_kinds(self, name: str) -> Dict[str, Any]:
        """이름이 정확히 맞는(slowdown.name_fits: 같거나 FQDN 의 호스트 부분) 지금 있는 객체들의 종류. 읽기 실패는 실패로.
        The kinds of the existing objects whose name fits exactly (slowdown.name_fits); a failed read is a failure."""
        name = (name or "").strip()
        if not name:
            return {"ok": False, "error": "no_name", "kinds": []}
        got = await self.invoke_api("getResources", query={"name": [name]}, limit=50, budget=200000)
        failed = self._alert_read_failed(got)
        if failed is not None:
            return {"ok": False, "error": "read_failed", "detail": str(failed)[:200], "kinds": []}
        recs = [r for r in _as_records(got.get("data"))
                if slowdown.name_fits(name, str(r.get("name") or ""))
                and str(r.get("state") or "").upper() != "NOT_EXISTING"]
        return {"ok": True, "status": 200, "kinds": sorted({str(r.get("kind") or "") for r in recs if r.get("kind")}),
                "used": {"source": "VCF Operations", "op_id": "getResources", "mark": KIND_MARK}}

    async def _query_routed(
        self,
        request: str,
        name: str = "",
        query: Any = None,
        select: str = "",
        limit: int = 20,
        sort: str = "",
        top: int = 0,
        budget: Optional[int] = None,
    ) -> Dict[str, Any]:
        """자연어 한 문장을 한 번의 호출로 답한다.

        이것이 이 서버의 심장이다. 검색 → 설명 → 호출을 모델에게 시키면 세 번의
        호출이 되고, 플랫폼이 모델 출력을 중간에서 자르기 때문에 세 번째에 닿기
        전에 턴이 죽는다. 그래서 이름 해석과 하위 리소스 선택까지 서버 안에서
        끝낸다.

        순서를 바꾸지 말 것. 아래 각 단계는 그 자리에 있어야 하는 이유가 있다.

        Answer one natural-language question in a single call.

        Args:
            request: The question, in natural language. Drives topic
                filtering, operation choice and sub-resource selection.
            name: The object name being asked about. When set, the server
                resolves it to an identifier and reads that object instead
                of listing the collection.
            query: Extra filters for the collection read, as a dict or a
                JSON string.
            select: Comma-separated fields to project from the result.
            limit: Maximum rows to keep from a collection read.
            sort: Field to order rows by before cutting.
            top: Keep only the first N rows after sorting; 0 means no cut.
            budget: Character budget for the result; defaults to
                config.max_response_chars.

        Returns:
            The invoke_api result with "request" replaced by "used" (op_id,
            method, path), or the resolved-by-name result. On failure, the
            bad-argument dict, the unsupported-topic result, or
            {"error": "no_match", "detail": ...} when nothing in the index
            matched.
        """
        # 1) 인자를 먼저 푼다. 플랫폼이 중첩 객체를 표현하지 못해 모델은 query 를
        #    '{"names": ["a"]}' 처럼 문자열로 보낸다. 여기서 풀지 않으면 아래에서
        #    필터를 보고 판단하는 코드가 전부 죽은 코드가 된다. 실제로 그랬다.
        try:
            query = parse_json_arg("query", query)
        except ArgumentError as exc:
            return bad_argument(exc, query)
        request = self.gpu_alias(request)
        # "다음 변화점 보여줘": 느려진 대상의 다음 T ±2시간 그래프(slowchart.py, 2026-10-30) -- 맡긴 변화점이 있을 때만,
        # 목록의 "나머지 보여줘" 보다 먼저. / "Next change point": the next T ±2h chart, only while one is pending.
        if slowchart.asks_next(request) and (not name or slowchart.pending_for(name)):
            return await slowchart.next_point(self, request, budget)
        # "나머지 보여줘": 앞의 목록 답이 맡긴 행의 다음 묶음(paging.py). 다른 질문이면 맡긴 것을 지운다.
        if paging.asks_for_rest(request) and not name:
            return self._next_page(budget)
        paging.clear()
        slowchart.clear()

        # 1-연결 끊김) "호스트가 Not Responding 된 원인" 은 주제 게이트보다 먼저
        #    본다. 게이트의 문서 낱말에 "원인이 뭐" 가 있어 이 질문이 vCenter 문서
        #    검색으로 넘어갔을 것이다. 해결 "방법"·"절차" 를 묻는 문장은 문서
        #    질문이 맞으므로 게이트에 맡긴다.
        if (self._asks_about_disconnect(request)
                and not any(w in request.lower() for w in ("방법", "절차", "how to", "kb"))):
            return await self._disconnect_query(request, name, budget)
        # 1-알림 권고) "<알림 이름> 알림 조치 방법은?" -- 게이트의 "조치 방법" 에 걸리기 전에.
        #    질문에 실제 알림 정의 이름이 없으면 None 이라 아래로 그대로 간다.
        #    상세·원인·"어떤" 을 물으면 권고보다 먼저 그 알림의 증상을 객체별로(_alert_detail_query).
        if ((self._asks_alert_detail(request) or self._asks_license_alert(request))
                and self.index.get("getAlertDefinitions") is not None):
            out = await self._alert_detail_query(request, budget, name)
            if out is not None:
                return out
        if self._asks_alert_fix(request) and self.index.get("getAlertDefinitions") is not None:
            out = await self._alert_fix_query(request, budget)
            if out is not None:
                return out
            # 알림 이름 없이 기간이 있으면("어제부터 오늘까지 발생한 알림이랑 해결방법") 그 기간의
            # 알림 요약 + 알림별 KB·조치 방법 추천. 전에는 "해결방법" 때문에 vCenter 문서 검색으로
            # 넘겼다(2026-10-13 캡처) -- 이 기간 알림은 Operations 에 있다.
            fix_body = self._detect_alert_query(request)
            fix_op = self.index.get("post_suite_api_api_alerts_query")
            if fix_op is not None and fix_body and fix_body.get("startTimeRange"):
                return await self._alert_summary(request, fix_op, fix_body, budget,
                                                 name=name or "", fix=True)

        # 2) 이 서버가 다루지 않는 주제는 검색보다 먼저 걸러낸다. 없는 것을
        #    찾겠다고 인덱스를 뒤지면 엉뚱한 오퍼레이션을 호출하고, 사용자에게는
        #    오류로만 보인다.
        # 2-VKS 문서) Supervisor·VKS 문서 질문은 vCenter 가 "VKS" 로 거절해 여기 온다 -- 아래 문서 게이트가
        #   다시 vCenter 를 가리키면 제자리를 돈다. 적재된 KB 로 답한다(vks.py, 관리자 2026-10-16).
        docs = vks.docs_answer(self, request, budget)
        if docs is not None:
            return docs
        blocked = unsupported_topic(request)
        # 2-문서) 문서 코퍼스(API_DOCS_DB)가 켜져 있으면 문서 질문은 거기서 찾아 답한다.
        #    찾은 것이 없으면 전처럼 게이트 안내 -- 코퍼스에 없다고 "없다" 고 답하지 않는다.
        if self.config.docs_db and (self._asks_docs(request)
                                    or (blocked is not None and blocked.key == "documentation")):
            found = self._docs_query(request, budget)
            if found is not None:
                return found
        if blocked is not None:
            return topic_result(blocked)
        # 2-기간) 기간을 말했는데 못 읽었으면 기본 기간으로 바꿔 답하지 않는다.
        # 대상 하나의 지표 질문이면 시간대 조건(업무 시간·주말·야간)을 지표 경로가 적용한다.
        # "esx08 3일 전부터 느려졌어": "N일 전부터" 는 느려짐·패킷 드롭 길이 스스로 읽는 시점이다(slowdown._AGO) -- 기간 읽기는
        # 그것을 모르므로 ops_query 는 "'3일 전' 부분을 …" 로 거절하고 ops_get_metric 은 비교로 답했다(#767 O-50). 그 길이 받을
        # 문장이고 시점을 읽을 수 있으면 그 대목을 뺀 나머지만 여기서 본다. 그 길이 못 읽는 시점("5년 전부터")은 두 도구 모두 거절이다.
        # "esx08 3일 전부터 느려졌어": "N days ago" is an onset the slowdown and packet-drop routes read themselves
        # (slowdown._AGO). The period reader does not, so ops_query refused "'3일 전' 부분을 …" where ops_get_metric
        # answered the comparison (#767 O-50). For a sentence those routes take, with an onset they read, only the
        # rest of the sentence is judged here. An onset they cannot read ("5년 전부터") is refused on both tools.
        judged = request
        if slowdown._AGO.search(request) and not heatmap.asks(request, name or "") and (
                slowdown.asks(request, name or "") or netdrop.asks(request, name or "")
                or vmotion.asks(request, name or "")):
            judged = slowdown._AGO.sub(" ", request)
        unread = self._unread_time(judged, masked_ok=bool(name) and self._detect_stat_key(request) is not None,
                                   name=name or "")
        if unread is not None:
            return unread
        # 2-GPU 운영) GPU 온도·전력·유휴·작업 순위 등(2026-10-14 질문 목록). 문서 게이트 뒤에 둔다
        #    -- "GPU 온도 조치 방법" 같은 방법 질문은 문서 쪽이 맞다.
        #    ops_top_n·ops_get_metric 과 같은 전용 경로 묶음(_shared_routes)을 여기서 본다.
        # 2-상태 색 이유) "X 가 YELLOW 인 이유" -> X 의 진행 중 알림(A3, _health_reason_query 주석).
        #   2-health colour) "why is X YELLOW" -> X's ACTIVE alerts (A3, see _health_reason_query).
        health = await self._health_reason_query(request, name or "", budget)
        if health is not None:
            return health
        shared = await self._shared_routes(request, name or "", budget)
        if shared is not None:
            return shared

        # 3) 확장 지점 — REST 가 구조적으로 답할 수 없는 질문을 다른 경로로 넘긴다.
        #    vCenter 서버는 여기서 vSphere SDK 의 전수 속성 질의로 간다.
        #    ("전체 VM 의 Tools 상태" 는 REST 로는 VM 수만큼 호출해야 한다.)
        #    Operations/NSX 도 같은 자리가 필요할 것이다. 없으면 그냥 통과한다.

        # 3-보강-메트릭) 특정 대상의 성능 지표는 stats 조회로 직결한다.
        #   "esx08 의 CPU 사용률 추이" 처럼 name(대상)과 지표가 함께 있으면,
        #   그 리소스의 시계열을 가져와 요약한다. name 이 있어야 대상을 특정할
        #   수 있으므로 not-name 블록 밖에 둔다. Operations API 는 "여러 개
        #   Top-N"은 잘 안 되지만(topn 빈 결과), "특정 대상 시계열"은 된다.
        # 3-용량 남은 기간) "언제 부족해져?" 는 Operations 용량 분석의 예측값으로(질문 20).
        #   "증가" 낱말에 걸려 증가량 순위로 가지 않게 지표 경로보다 먼저 본다.
        out = await self._capacity_routes(request, name, budget)
        if out is not None:
            return out
        # 3-vSAN 지연) 이름 없이 "vSAN latency" -> vSAN 데이터스토어(부모 vSAN Cluster)로.
        # 이름이 온 호출은 한 시계열을 묻는 문장일 때만 -- name + "vSAN 지연 알림 보여줘" 가 알림 길 대신 지연 시계열로 갔다(QA R2-1).
        # With a name only a one-series sentence: name + "vSAN 지연 알림 보여줘" went to the latency series, not the alerts.
        if self._asks_vsan_latency(request) and (not name or (
                self._SERIES_ASK.search(request) and not self._NOT_ONE_SERIES.search(request))):
            out = await self._vsan_latency_query(request, budget, name or "")
            if out is not None:
                return out
        # 3-vSAN 그룹) Slack·효율·스냅샷·예측·What If·컴포넌트·정책·성능(vsan_groups.py, 따로 있던
        #   vsan-mcp 에서 옮김 2026-10-15). 모델이 클러스터 이름을 name 으로 넘기므로 이름 블록보다
        #   먼저 본다. 사용률·resync 만 물으면 아래 _vsan_query 가 그대로 맡는다.
        if vsan_groups.asks(request):
            out = await vsan_groups.answer(self, request, name or "", budget)
            if out is not None:
                return out
        # 3-VKS) VKS 클러스터·Supervisor 노드·네임스페이스·파드·PVC·서비스·알림(vks.py, 2026-10-16
        #   관리자 추가, B 검토 필요). 모델이 클러스터·파드 이름을 name 으로 넘기므로 이름 블록보다 먼저.
        if vks.asks(request, name or ""):
            # None: "노드 수가 0 인 이유" 꼴인데 VKS 클러스터를 읽어 보니 그 질문이 아니었다(#497 리뷰 622-2·9) -- 아래로.
            # None: shaped like "why is the node count 0" but, the VKS clusters read, not that question: goes on below.
            out = await vks.answer(self, request, name or "", budget)
            if out is not None:
                return out
        # 3-vSAN 상태·사용률·resync) 이름 블록 앞에서 본다. 아래 이름 없는 블록 안에만 있어서, 모델이 클러스터 이름을
        #   name 으로 넘긴 "vSAN 클러스터 상태 보여줘" 는 이름 경로로 떨어져 deployment/node/status 원시 JSON(ONLINE)이
        #   나갔다 -- 실제 vSAN Cluster 는 RED(#387, 158 11-09). _vsan_query 는 vSAN Cluster 객체를 스스로 고른다.
        # Seen before the name block: inside the no-name block only, "vSAN 클러스터 상태 보여줘" with the cluster as
        #   `name` fell to the named path and returned raw node status (ONLINE) while vSAN was RED (#387).
        if self._asks_vsan_usage_or_resync(request):
            out = await self._vsan_query(request, budget)
            # _vsan_query 는 name 을 받지 않고 vSAN 클러스터 전부를 답한다. vSAN 클러스터가 아닌 name("esx08")이 오면
            # 그 이름이 말없이 버려지므로 첫 줄에 적는다(A 리뷰 #399 P2 2, 규칙 1).
            # _vsan_query answers every vSAN cluster; a `name` that is not one ("esx08") would be dropped silently, so
            # the head line says so (A's review on #399).
            short = (name or "").lower().split(".")[0]
            if short and isinstance(out, dict) and isinstance(out.get("reply"), str) and short not in out["reply"].lower():
                # 잘라 인용한다(_said_names): 이 줄은 _vsan_query 가 표를 상한에 맞춘 뒤에 붙으므로 3,700자 `name` 이 상한
                # 2,800 에서 4,766자를 만들었다(#767 O-39·O-40).
                # Quoted cut (_said_names): the line is added after _vsan_query fitted its table to the cap, so a
                # 3,700-character `name` made 4,766 characters under a cap of 2,800 (#767 O-39·O-40).
                out["reply"] = (f"name '{self._said_names([name])}' 은 vSAN 클러스터 이름과 맞지 않아 적용하지 않음(not a vSAN cluster) "
                                "-- 아래는 vSAN 클러스터 전체.\n\n" + out["reply"])
            return out
        # name 없이 "esx10 CPU 사용률 추이 보여줘" -- 대상·지표·기간이 다 있는데 no route 였다(#348, 158). lean 모델은
        # ops_query 에 request 만 자주 보낸다. 문장의 이름 하나를 name 으로 삼아 아래 이름 경로(알림·지표·카탈로그)에 맡긴다.
        # With no name, "esx10 CPU 사용률 추이 보여줘" had object, metric and period and still got no route (#348): the
        # sentence's one name goes down the named path below.
        if not name:
            name = self._sentence_object(request)
        if name:
            # 이름 + 알림 -> 그 대상의 알림 요약. 지표·카탈로그로 가면 "esx08 GPU 온도 알림 있어?"
            # 에 현재 온도 값이 나갔다(2026-10-12).
            alert_body = self._detect_alert_query(request)
            alert_op = self.index.get("post_suite_api_api_alerts_query")
            # 모델이 정의 이름("host cpu")을 name 으로 넘겨도 정의 질문이다.
            if (alert_body is not None and any(w in request.lower() for w in self._DEFINITION_WORDS)
                    and self.index.get("getAlertDefinitions") is not None):
                return await self._alert_definitions_query(f'{request} "{name}"', budget)
            if alert_body is not None and alert_op is not None:
                # 인자 이름도 문장 이름과 같이 낱말로 읽고, 문장에만 있는 이름을 더한다 -- "esx08과 esx09 알림 현황" 에 모델이
                # name="esx08" 만 넣으면 esx09 가 말없이 빠졌다(관리자 QA #447 F2).
                # The argument is tokenised like the sentence and the sentence's other names are added: with name="esx08"
                # for "esx08과 esx09 알림 현황" esx09 vanished without a word (admin QA on #447 F2).
                # 인자는 먼저 통째로 객체인지 본다 -- 낱말로만 읽어 `name="vSAN Cluster(ks-mgmt-cl01)"` 이 ks-mgmt-cl01(다른
                # 객체, 0건)이 되고 `name="VDS-ESX09/10"` 이 "'VDS-ESX09' 이름의 객체 0개" 가 됐다(리뷰 R447-1). 문장의 다른
                # 이름은 인자를 지운 문장에서 찾는다 -- 인자 안의 낱말(ks-mgmt-cl01)이 둘째 대상으로 다시 들어오지 않게.
                # The argument is tried whole first: read only as words, `name="vSAN Cluster(ks-mgmt-cl01)"` became
                # ks-mgmt-cl01 (another object, 0 alerts) and `name="VDS-ESX09/10"` became "no object 'VDS-ESX09'" (review
                # R447-1). The sentence's other names come from the sentence without the argument, so a word inside the
                # argument (ks-mgmt-cl01) does not come back as a second target.
                # 종류로 읽기 전에 인자를 통째로 조회한다 -- 4회차에 호출을 줄이려고 조회 없이 종류로 읽었더니
                # `name="Management Cluster"` 같은 실제 객체 이름이 클러스터 전체로 답했다(QA 616-R4-1, R447-2 가 다시 열림).
                # 종류 + 군말 인자("호스트 상태")의 호출이 d45f372 보다 1회 많은 것은 그 값이다(군말뿐인 나머지의 조회는 #617 에서 뺐다).
                # The argument is looked up whole before it is read as a kind: reading it as a kind without a lookup
                # (round 4, to save calls) made a real object named "Management Cluster" answer for every cluster
                # (QA 616-R4-1, review R447-2 reopened). A kind word with filler costs 1 call more than d45f372 for it (the
                # lookup of a filler-only remainder went in #617).
                # 모델이 괄호 안만 뽑아 보낸 이름: "vSAN Cluster(ks-mgmt-cl01) 알림 보여줘" 에 name="ks-mgmt-cl01" 이 왔고
                # (159 관찰 30문장 가운데 하나뿐인 어긋남, 2026-11-14) 그 이름의 컴퓨트 클러스터가 따로 있어 다른 객체의 알림을
                # 답했다. 문장에 그 꼴이 있을 때만 긴 이름을 한 번 조회하고, 객체가 있으면 그것이 대상이다(#617 A-2).
                # A name the model cut out of brackets: name="ks-mgmt-cl01" came for "vSAN Cluster(ks-mgmt-cl01) 알림 보여줘"
                # (the one mismatch in 30 sentences watched on 159), and a compute cluster of that very name answered with
                # another object's alerts. Only when the sentence has that shape is the longer name looked up, once; an
                # object by that name is the target (#617 A-2).
                wrapped, known, written = await self._alert_wrapped_name(request, name)
                if wrapped:
                    name, asked = wrapped, [wrapped]
                    request = request.replace(written, wrapped)
                else:
                    asked, known = await self._alert_argument_names(name)
                more = [t for t in self._alert_name_tokens(self._without_names(request, [name] + asked))
                        if not any(slowdown.name_fits(t, a) or slowdown.name_fits(a, t) for a in asked)]
                # 문장에 다른 이름이 있으면 인자를 종류로 읽지 않는다 -- 그 이름이 없다는 말이 빠진다.
                # With another name in the sentence the argument is not read as a kind: "no such object" would be lost.
                scoped = await self._alert_scoped(request, alert_op, alert_body, budget, asked + more,
                                                  known=known, argument="" if more else name)
                if scoped is not None:
                    return scoped
                return await self._alert_summary(request, alert_op, alert_body, budget, name=name)
            # "<클러스터|호스트> CPU·메모리 사용률" 은 name 이 와도 % 표 둘이다(#347 의 고침은 이름 없는 블록 안에만 있어,
            # name="ks-mgmt-cl01" 이면 _metric_query 가 지표 하나(메모리 24시간 추이)만 답했다 -- #387, 158 11-09).
            # 종류 낱말이 문장에 없으면 종류를 모르니 전처럼 이름 경로다.
            # With `name` the same sentence must still give the two % tables (#387): the #347 fix lived only in the
            # no-name block, so the named path answered one metric's 24h trend. No kind word: the named path as before.
            pkind = self._detect_resource_kind(request)
            if pkind in self._USAGE_PCT_KINDS and self._asks_usage_pct(request):
                asked = request if name.lower() in request.lower() else f"{name} {request}"
                out = await self._usage_pct_query(asked, pkind, budget)
                if out is not None:
                    return out
            stat_key = self._detect_stat_key(request)
            if stat_key is not None:
                out = await self._metric_query(request, name, stat_key,
                                               budget)
                # 되묻기(name_ambiguous, #638)도 ok 다 -- offer 가 후보 칩을 지표 칩으로 덮어쓰면 고를 길이 사라진다.
                # An ask-back (#638) is ok too: offer would replace the candidate chips with metric chips.
                if isinstance(out, dict) and out.get("ok") and out.get("error") not in namepick.ASK_CODES:
                    suggest.offer(
                        out,
                        suggest.for_metric(
                            stat_key=stat_key, name=((out.get("used") or {}).get("resolved_name") or name), spanned=True,
                            korean=suggest.wants_korean(request))
                        or (suggest.ROUTE_NEXT["vsan_latency"]
                            if stat_key == self._DS_LATENCY else []),
                        budget or self.config.max_response_chars, wire_len, asked=request)
                return out
            # 지표가 아니면 카탈로그(속성 포함)로: "esx08 BIOS 버전".
            out = await self._catalog_for_name(request, name, budget)
            if out is not None:
                return out

        # 3-보강) 종류·알림 질문은 검색보다 먼저 직결한다.
        #   왜 검색 앞이냐: "어제 6시부터 심각한 경고" 같은 긴 자연어 문장은
        #   역색인 검색이 아무것도 못 찾아 no_match 로 튕긴다. 그러면 아래
        #   알림 감지에 닿지도 못한다(실환경에서 한국어 문장이 그렇게 실패했다).
        #   종류/알림은 검색 결과를 쓰지 않고 스스로 엔드포인트를 고르므로,
        #   검색 앞에 두고 잡히면 검색을 건너뛴다.
        if not name:
            # 기간 대비 비교(종류 특정 없음) -> 용량·성능·장애 한 표. 알림 감지보다
            # 먼저 -- "장애" 낱말에 걸려 지난달 알림 목록만 나갔다(질문 18).
            if self._asks_to_compare(request):
                return await self._compare_periods(request, budget)
            # "가장 시급한 개선 항목" -> Operations 판정 항목을 규칙 순서로(질문 19).
            if any(w in request.lower() for w in self._PRIORITY_WORDS):
                return await self._priority_query(request, budget)
            # 알림/경고 -> POST /api/alerts/query 로 직결(Operations 가 이미
            # 심각도별로 계산해 둔 것을 가져오기만 한다).
            opt = self._detect_optimization(request)
            if opt is not None:
                return await self._optimization_query(request, *opt)
            alert_body = self._detect_alert_query(request)
            if (alert_body is not None and self.index.get("getAlertDefinitions") is not None
                    and any(w in request.lower() for w in self._DEFINITION_WORDS)):
                return await self._alert_definitions_query(request, budget)
            if alert_body is not None:
                alert_op = self.index.get("post_suite_api_api_alerts_query")
                # "esx08 알림 있어?" 가 전체 ACTIVE 27건(esx11 의 알림)으로 나갔다(#391 M12, 158 11-09) -- 문장의 이름을
                # 안 봤다. _sentence_object 는 지표·기간 낱말이 있어야 이름을 주므로 알림 문장은 여기서 따로 본다:
                # 이름꼴 낱말이 Operations 객체로 확인되면 그 객체(들)의 알림만(이름 둘이면 둘 다, #371 ①). 객체가 없는
                # 낱말("L2-VPN", "k8s", #371 ②)은 이름이 아니라 그대로 두어 전처럼 알림 이름·종류 필터가 맡는다.
                # "esx08 알림 있어?" answered all 27 ACTIVE alerts (#391 M12): the sentence's name was never read.
                # _sentence_object needs a metric and period word, so alert sentences look here: a name-like token that
                # Operations confirms as an object scopes the alerts (two names -> both); an unconfirmed word is not a name.
                if alert_op is not None:
                    # 이름을 확인하지 못했으면(조회 실패·객체 없음) 전체 알림을 내되 첫 줄에 그렇다고 적는다 -- 말없이 전체를
                    # 내면 "esx99 알림 있어?" 가 esx99 의 알림인 양 읽힌다(관리자 QA #447 2·3번). 판단은 _alert_scoped 하나.
                    # When no name was confirmed (lookup failed / no such object) the whole list goes out, but the first line
                    # says so (admin QA on #447, items 2 and 3). One decision, in _alert_scoped.
                    found = self._alert_name_tokens(request)
                    # `name` 없이 온 "vSAN Cluster(ks-mgmt-cl01) 알림 보여줘" 는 괄호 안 낱말(컴퓨트 클러스터)에 'vsan' 조건으로
                    # 읽혔다(R447-5, #581). vSAN 안내 줄의 칩이 바로 이 문장이라, `name` 이 올 때(#617 A-2)와 같은 판정을 여기도
                    # 쓴다: 문장에 "<낱말 1~3개>(<읽은 이름>)" 꼴이 있을 때만 한 번 조회하고, 그 이름의 객체가 있으면 그것이 대상.
                    # 괄호 앞이 종류 낱말·군말뿐이면("호스트(esx08)") 조회하지 않는다. 이름이 괄호 밖에도 따로 있으면 둘 다 대상이다.
                    # Without `name`, "vSAN Cluster(ks-mgmt-cl01) 알림 보여줘" read as the word in the brackets (the compute
                    # cluster) plus a 'vsan' filter (R447-5, #581). The vSAN remark's chip is this very sentence, so the
                    # judgement used when `name` comes (#617 A-2) applies here too: only with "<1-3 words>(<the name
                    # read>)" in the sentence is there one lookup, and an object so named is the target. Kind words and
                    # filler before the bracket ("호스트(esx08)") mean no lookup. A name also written outside stays a target.
                    asked_as, known_w = request, {}
                    failed_w: List[str] = []
                    for tok in list(found):
                        lost: List[Tuple[str, str]] = []
                        long_name, got_w, written = await self._alert_wrapped_name(asked_as, tok, lost)
                        if lost:
                            # 조회가 실패한 괄호 꼴 이름을 대상 자리에 두고 "확인 실패" 로 넘긴다(QA 619-3) -- 다시 묻지 않는다.
                            # The bracketed name whose lookup failed takes the target's place, marked as failed (QA 619-3).
                            long_name, written = lost[0]
                            failed_w.append(long_name)
                        if not long_name:
                            continue
                        alone = tok in self._alert_name_tokens(asked_as.replace(written, " "))
                        asked_as = asked_as.replace(written, long_name)
                        found = [x for t in found for x in ([long_name, tok] if t == tok and alone else
                                                           [long_name] if t == tok else [t])]
                        known_w.update(got_w)
                    scoped = (await self._alert_scoped(asked_as, alert_op, alert_body, budget, found,
                                                       known=known_w or None, failed=failed_w or None)) if found else None
                    if scoped is not None:
                        return scoped
                if alert_op is not None and (any(w in request.lower() for w in self._SUMMARY_WORDS)
                                             or self._alert_name_filter(request)
                                             or self._alert_group(request) is not None
                                             or self._alert_kind(request) is not None):
                    return await self._alert_summary(request, alert_op, alert_body, budget)
                if alert_op is not None:
                    # 기본 열: 리소스 목록의 LIST_COLUMNS 와 같은 이유. alert
                    # 레코드는 resourceId(36자)·impact 까지 실려 1,000자에 2행밖에
                    # 못 들어갔다(2026-09-14, "어제 18시~오늘 8시 경고" 가 15건
                    # 중 2건). resourceId 는 사용자에게 뜻이 없어 뺀다.
                    # 들여쓴 JSON 행은 알림 하나에 ~170자라 1,500자 상한에서 15건 중 5~6건만
                    # 남았는데 showing 은 "15 of 166" 그대로였다. 모델은 그 수를 첫 줄에 쓰고
                    # 6행만 그렸고, 다음 질문("가장 심각한 알람 5개만")에서는 실제 1건을 "5 of
                    # 166 ... 나머지 161개" 로 옮겼다(2026-10-14 bvx-merged). 다른 전용 경로처럼
                    # 완성된 답(첫 줄 + 표)으로 낸다: 행이 3배 가볍고, 수는 실제로 보인 행 수다.
                    # Operations 에는 "나머지 보여줘" 이어보기가 없어 좁혀 묻는 안내를 붙인다.
                    out = await self.invoke_api(alert_op.op_id, body=alert_body,
                                                select=(select + ",resourceId" if select and "resourceId" not in select
                                                        else select) or self.ALERT_COLUMNS,
                                                sort=sort, top=0, limit=0, budget=500000)
                    failed = self._alert_read_failed(out)
                    if failed is not None:
                        return failed
                    rows = _as_records(out.get("data"))
                    # 0건이면 빈 목록 대신 0건 표(같은 기간 전체 알림·지금 진행 중인 심각 알림).
                    # 빈 목록은 "select matched no fields" 와 함께 나가 모델이 문장을 지어냈다
                    # (2026-10-12 "지난 24시간 심각도 높은 알림은?").
                    if not rows:
                        return await self._alert_summary(request, alert_op, alert_body, budget)
                    if out.get("sort_not_applied"):
                        top = 0
                    # "가장 심각한 알람 5개" -- API 순서(최근 순)로 자르면 심각도와 무관한 5개다.
                    if not sort and any(w in request.lower() for w in ("심각", "중요", "critical", "severe")):
                        # Operations 심각도: Critical(빨강) > Immediate(주황) > Warning > Info.
                        rows.sort(key=lambda r: self._CRIT_ORDER.get(str(r.get("criticality", "")).upper(), 9))
                    # 어느 객체의 알림인지가 열에 없었다 -- "esx11 에서 난 건지 vCenter 에서 난 건지"
                    # 를 표만 보고는 알 수 없다(2026-11-02 관리자). 이름 조회 한 번(≤500 id)을 더한다.
                    # The table never said which object raised each alert (admin 2026-11-02); one more
                    # name lookup (≤500 ids) fills a 대상(Object) column next to the alert name.
                    rnames = await self._alert_object_names(rows)
                    names_failed = rnames is None
                    rnames = rnames or {}
                    label = {"alert": "알림(Alert)", "criticality": "심각도(Criticality)",
                             "status": "상태(Status)", "startTime": "시작(Start)"}
                    rows = [{**{"알림(Alert)": self._alert_label(r.get("alert")), "대상(Object)": rnames.get(r.get("resourceId"), "-")},
                             **{label.get(c, c): v for c, v in r.items() if c not in ("alert", "resourceId")}}
                            for r in rows]
                    cap = budget or self.config.max_response_chars
                    total = len(rows)
                    # "알람 10개 보여줘" -- 모델이 top 을 안 넘겨도 문장의 개수를 쓴다.
                    said = None if top else re.search(r"top\s*(\d+)|(\d+)\s*(?:개|건)", request.lower())
                    said_n = int(said.group(1) or said.group(2)) if said else 0
                    want = min(total, int(top) if top else (said_n or (int(limit) if limit else 15)))
                    # 진행 중(ACTIVE) 목록은 단계 표시(alert_tiers.py): 159 "현재 인프라 주요 이슈" 가 18건 중 8건을
                    # 시작 시각 순으로 섞어 냈다(2026-10-26 관리자). 기간 질문(해소 포함)은 전과 같다.
                    # An ACTIVE list is tiered (alert_tiers.py): on 159 "현재 인프라 주요 이슈" mixed the levels in
                    # start-time order (admin 2026-10-26). A period question (resolved included) is as before.
                    if alert_body.get("activeOnly") and not sort and self._OLDEST.search(request):
                        # 문장이 부른 단계("WARNING 중 가장 오래")는 그 단계만 -- 전체 oldest 로 답했다(QA 11-07 F-1).
                        # A named level ("WARNING 중 가장 오래") keeps to that level (QA 11-07 F-1).
                        named_lv = [lv for lv in alert_tiers.named(request)]
                        # 본문이 이미 한 단계만 받아 왔으면(alertCriticality) 라벨도 그 안으로 -- "WARNING 이나 CRITICAL" 에서
                        # 읽지 않은 WARNING 을 읽은 것처럼 적었다(A 리뷰 #371). 부른 단계가 0건이면 oldest 가 아니라 목록
                        # 쪽("… 중 INFORMATION 0건입니다")으로 -- "0건 중 1건" 이 나왔다.
                        # The label stays within what the body fetched (A's review on #371); a named level with no rows
                        # falls through to the tiered list, which says "0건" honestly.
                        fetched = [str(c).upper() for c in (alert_body.get("alertCriticality") or [])]
                        if named_lv and fetched:
                            named_lv = [lv for lv in named_lv if lv in fetched] or fetched
                        picked_rows = ([r for r in rows if str(r.get("심각도(Criticality)") or "").upper() in named_lv]
                                       if named_lv else rows)
                        if picked_rows:
                            return self._oldest_alert_list(picked_rows, want, cap, alert_op, names_failed=names_failed,
                                                           crit=named_lv or None, read=len(rows))
                    if alert_body.get("activeOnly") and not sort and not top:
                        listed = self._tiered_alert_list(request, rows, want, cap, alert_body, alert_op,
                                                       names_failed=names_failed)
                        return await self._offer_alert_chips(
                            listed, listed.pop("_shown_alerts", []), [suggest.NEXT_TEXT["alert_week"]],
                            request, cap)
                    # 한 번에 받는 알림은 한 페이지(1000건)까지다. 그 이상이면 정확한 총수를 모른다.
                    total_txt = f"{total}건 이상(1000+)" if total >= 1000 else f"{total}건"
                    crit = alert_body.get("alertCriticality")
                    scope = (f" 심각도 {'/'.join(crit)} 만(severity filter)." if crit else "")
                    rng = alert_body.get("startTimeRange")
                    period = (f" 기간(period) {self._kst(rng['startTime'])} ~ {self._kst(rng['endTime'])}"
                              f" (startTime 기준, 해소된 알림 포함 -- resolved included).") if rng else ""
                    used = {"op_id": alert_op.op_id, "method": "POST", "path": alert_op.full_path}

                    # The object names are decoration, but silence about a failed lookup is not: every
                    # row then shows '-' and the operator cannot tell "no object" from "not read" (11-02 QA).
                    unread = self._NAMES_FAILED_NOTE if names_failed else ""

                    def render(k):
                        head = (f"알림(Alerts) {total_txt} 중 {k}건 표시(showing {k} of "
                                f"{total}{'+' if total >= 1000 else ''})." + scope + period + unread)
                        if k < total:
                            head += " " + paging.rest_note(k, total)
                        return {"status": "ok", "ok": True,
                                "reply": self._reply_with_table(head, rows[:k]), "used": used}
                    k = want
                    result = render(k)
                    while wire_len(result) > cap and k > 1:
                        k -= 1
                        result = render(k)
                    paging.remember("알림(Alerts)", rows, k, self.config.paging, caveat=unread)
                    # 표는 API 순서지만 칩은 심각한 것부터 -- INFORMATION·WARNING 의 조치 질문이 CRITICAL 보다 먼저 나왔다(QA 612-5).
                    # The table keeps the API order; the chips go worst first (QA 612-5).
                    worst = sorted(rows[:k], key=lambda r: self._CRIT_ORDER.get(str(r.get("심각도(Criticality)") or ""), 9))
                    return await self._offer_alert_chips(
                        result, [(r.get("알림(Alert)"), r.get("대상(Object)")) for r in worst],
                        [suggest.NEXT_TEXT["alert_week"]],
                        request, budget or self.config.max_response_chars)
            # vSAN 사용률·resync 는 위(이름 블록 앞)에서 봤다 -- "클러스터" 가 잡혀 목록이 답처럼 나가지 않게
            # 종류 목록보다 먼저여야 한다는 점은 그대로다(2026-10-07).
            # vSAN usage/resync was handled above the name block; it still precedes the kind list (2026-10-07).
            low = request.lower()
            # HA / Admission Control 설정 -> 클러스터별 사실 표. "클러스터" 가
            # 들어 있어도 목록이 아니라 설정을 묻는 것이다.
            if self._asks_about_ha(request):
                return await self._ha_query(request, budget)
            # GPU / vGPU 프로파일 할당 -> 호스트 GPU 장치 + VM 프로파일 표.
            if self._asks_about_gpu(request):
                return await self._gpu_query(request, budget)
            # 백업 -> 구성요소별 마지막 백업 시각·백업 작업 상태. 전에는 검색 점수가
            # 낮아 "처리하지 못함" 이거나 node status 로 갔다.
            if any(w in low for w in self._BACKUP_WORDS):
                return await self._backup_query(request, budget)
            # VCF 인스턴스·도메인 버전 -> VCF 어댑터. "도메인" 이나 "vcf" 만으로는
            # 목록 질문일 수 있어 "버전" 낱말이 함께 있을 때만.
            if (any(w in low for w in self._VERSION_WORDS)
                    and any(w in low for w in self._VCF_SCOPE_WORDS)):
                return await self._vcf_versions_query(request, budget)
            # 비밀번호 만료 -> Fleet 비밀번호 관리(상태·만료일, 비밀번호 값은 없음).
            if self._asks_password(low):
                out = await self._password_query(request, budget)
                if out is not None:
                    return out
            # 암호화 상태 -> 이 서버는 읽지 못함, 확인할 곳. 비밀번호 표가 이 문장들을 가로채던 자리다(#517).
            # 비밀번호 관리 API 가 없는 스펙에서는 main 이 이 문장을 뒤 경로로 흘렸지만, 여기서는 그때도 이 답이다.
            # Encryption state: not read here, where to check -- the spot where the password table took them (#517).
            # On a spec without the password API main let these fall through; here they still get this answer.
            if asks_encryption(request):
                return topic_result(ENCRYPTION)
            # 인증서 만료 -> Fleet 인증서 관리(구성요소별 남은 일수·상태).
            if any(w in low for w in self._CERT_WORDS):
                out = await self._certificate_query(request, "", budget)
                if out is not None:
                    return out
            # VCF 전체 현황·개요 -> 인스턴스·도메인 버전 표(_asks_vcf_overview 주석).
            if self._asks_vcf_overview(request):
                return await self._vcf_overview_query(request, budget)
            # 종류 + 지표 + 조건(5% 미만·기간·순위·추이) -> ops_top_n 과 같은 경로.
            # 모델이 이런 질문을 ops_query 로 보내면 카탈로그가 조건을 버리고 현재값
            # 표(CPU MHz)를 냈다(2026-10-08 "3개월 이상 CPU 5% 미만 유휴 VM").
            mkind = self._detect_resource_kind(request)
            mkey = self._detect_stat_key(request) if mkind else None
            # 스냅샷 용량은 VM 지표다. 종류를 말하지 않아도 VM 전체의 합계·순위로(데모 질문 43).
            if mkind is None and self._detect_stat_key(request) == self._SNAPSHOT_KEY:
                n, descending = self._detect_top_n(request) or (5, True)
                return await self._topn_query(request, self._SNAPSHOT_KEY, "VirtualMachine",
                                              n, descending, budget, as_reply=True)
            # "CPU 사용률이 높은 클러스터" / "CPU 많이 쓰는 VM" rank too: without this the catalog answered with a
            # current-value table in MHz/Hz while ops_top_n gave the usage-% Top N (2026-10-22 159).
            if mkey and (self._detect_threshold(request) is not None
                         or self._parse_time_range(request) is not None
                         or self._detect_top_n(request) is not None
                         or self._asks_for_a_trend(request)
                         or self._asks_high_usage(request)):
                n, descending = self._ranking_count(request)
                return await self._topn_query(request, mkey, mkind, n, descending, budget,
                                              as_reply=True, own_series=True)
            # 종류 + 값을 묻는 질문 -> 카탈로그. 값을 묻지 않으면(목록) None 이라
            # 아래 목록 경로로 간다.
            # Datastore space list: total/used/free/free% instead of the one catalog attribute
            # "용량" matched (Capacity Provisioned, 159 F2 issue #57). See ds_space.py.
            # 지금 용량이 부족한 데이터스토어 -> vcenter_query(A5, ds_space.asks_shortage 주석). 카탈로그보다 먼저.
            # A datastore short of space now -> vcenter_query (A5, see ds_space.asks_shortage); before the catalog.
            if ds_space.asks_shortage(request):
                return ds_space.shortage_redirect()
            if ds_space.asks(request):
                out = await ds_space.answer(self, request, budget)
                if out is not None:
                    return out
            # "<클러스터|호스트> CPU·메모리 사용률" 은 %를 묻는 문장이다(#347). 카탈로그는 "사용률" 을 `Utilization`
            # (KB)·`Usage`(MHz) 원값 열에 맞춰 2,024,414,981 을 냈다. 클러스터·호스트는 현재 사용률(%) 표로.
            # "CPU·memory usage" of a cluster or host asks for a percentage; the catalog matched the KB/MHz columns (#347).
            if mkind in self._USAGE_PCT_KINDS and self._asks_usage_pct(request):
                out = await self._usage_pct_query(request, mkind, budget)
                if out is not None:
                    return out
            ckind = self._catalog_kind(request)
            if ckind is not None:
                out = await self._catalog_query(request, ckind, "", budget)
                if out is not None:
                    return out
            # "ks-mgmt-cl01 vMotion VMkernel MTU 보여줘": 알림 답의 확인 칩(#384)이 이 도구로 돌아왔고 위의 전용 경로가 아무것도
            # 받지 않았으면 vCenter 로 넘긴다 -- 이 서버는 VMkernel 어댑터의 MTU 를 읽지 않는데, 여기서 아래로 내려가면 객체 목록
            # (이름·종류·id)이나 no_match 가 답처럼 나갔다. 맨 앞(_shared_routes)에 두었을 때는 느려짐·관계 문장을 빼앗았다(리뷰 621-1).
            # The alert answer's check chip (#384) came back to this tool and no dedicated route above took it: handed to
            # vCenter. This server does not read a VMkernel adapter's MTU, and from here down the sentence got the bare object
            # list or no_match. At the head of _shared_routes it took slowdown and relations sentences (review 621-1).
            moved = alert_checks.handover(request)
            if moved is not None:
                return moved
            # 종류만 묻는 질문 -> /api/resources 를 직접 고르고 resourceKind
            # 필터를 붙인다("가상 머신 목록"이 id-필수 경로로 새는 것 방지).
            kind = self._detect_resource_kind(request)
            asked = self._asked_attribute(request) if kind is not None else None
            if asked is not None:
                # 목록은 이름·상태뿐이다. 묻는 값이 없는 표를 내보내지 않는다.
                if asked in ("유지보수", "maintenance", "이동량", "소요"):
                    # 유지보수 모드의 데이터 이동량·소요 시간은 vCenter vSAN 사전 점검이 계산한다.
                    # 확인할 곳을 먼저(2026-10-12 캡처 7번: "어디서 보는지" 가 없었다).
                    return self._cannot_answer(
                        f"{kind} listing cannot show {asked!r}; maintenance pre-check is vCenter's.",
                        "확인할 곳(Where to check): vCenter > 클러스터 > 모니터 > vSAN > "
                        "Data Migration Pre-check (데이터 이동량·소요 시간). "
                        "VCF Operations에 있는 이 정보: 0건(not in Operations).", prefix=False)
                return self._cannot_answer(
                    f"{kind} listing cannot show {asked!r}; no route answers it yet.",
                    f"'{asked}' 정보: 이 서버의 목록(이름·상태)에 0건(not in this list).")
            if kind is not None and _NAMED_ADVICE(request):
                # #830 O-30 (review R841-1): "esxi01 호스트 모범 사례" -- a name and a best-practice ask beside a kind word --
                # got that kind's whole list with "do not call again", as if the list answered for esxi01. The list is
                # not advice about a named object. Leaving it to the search below called whatever ranked first with the
                # score floor off (audit/system); it is no_match, as "esxi01 모범 사례" without the kind word already is.
                # After the asked-attribute answers (review R841r2-1): "esx08 호스트 유지보수 모드 권장 사항" has its own
                # answer there (the vCenter pre-check), and "esx08 호스트 펌웨어 권장 버전" says what the list lacks.
                # 이름 + 모범 사례·권장 문장에 그 종류의 전체 목록을 답하지 않는다 -- no_match.
                return self._cannot_answer(
                    f"{request!r}: a named best-practice question; a {kind} listing does not answer it.",
                    "대상 이름·종류·metric·기간 중 빠진 것을 붙여 다시 물어봐 주세요.")
            if kind is not None:
                resources_op = self.index.get("getResources")
                if resources_op is not None:
                    accepted = {p["name"] for p in resources_op.query_params()}
                    if "resourceKind" in accepted:
                        q = dict(query) if isinstance(query, dict) else {}
                        if "resourceKind" not in q:
                            q["resourceKind"] = kind
                        # 목록 질문에는 열을 줄여서 준다. 리소스 레코드는
                        # 열이 많아 상한(1,000자)에 몇 줄밖에 안 들어간다
                        # -- 현장에서 "데이터스토어 15개 중 2개" 가 나왔다.
                        # 행이 열보다 중요하다. project 는 fail-open 이라
                        # 이름이 하나도 안 맞으면 원래대로 전부 준다.
                        if not select and not sort:
                            listed = await self._kind_list_answer(request, kind, q, top or limit, budget, resources_op)
                            if listed is not None:
                                return suggest.offer(
                                    listed, suggest.for_listing(kind=kind, korean=suggest.wants_korean(request)),
                                    budget or self.config.max_response_chars, wire_len, asked=request)
                        out = await self.invoke_api(
                            resources_op.op_id, query=q,
                            select=select or self.LIST_COLUMNS,
                            sort=sort, top=top, limit=limit,
                            budget=self._room_for_used(budget))
                        out.pop("request", None)
                        out["used"] = {"op_id": resources_op.op_id,
                                       "method": resources_op.method.upper(),
                                       "path": resources_op.full_path}
                        return suggest.offer(
                            out, suggest.for_listing(
                                kind=kind,
                                korean=suggest.wants_korean(request)),
                            budget or self.config.max_response_chars, wire_len, asked=request)

        # 이름이 있는 문장의 같은 넘김(위 이름 없는 블록의 주석, #384 · 621-1): 지표·알림·카탈로그가 받지 않은 뒤.
        # The same hand-over for a sentence with a name (see the no-name block above): after metric, alerts and catalog.
        if name:
            moved = alert_checks.handover(request, name)
            if moved is not None:
                return moved
        # 4) 후보 선택. 문장이 컬렉션 이름을 직접 부르면 순위보다 그것이 우선한다.
        # 한 글자 낱말은 보지 않는다: camelCase 를 쪼개면 "vMotion"·"vDS" 가 맨 "v" 가 되고, 그 "v" 하나가 vCenter 매핑 오퍼레이션
        # (POST …/applications/vccpmappings/query)에 맞아 점수 1 남짓으로 1등이 됐다. 안 B 로 "vMotion" 의 vm 이 종류가 아니게 되자
        # "vMotion 실패" 류 9문장이 그것을 자동으로 불러 원본 data 를 ok 로 냈다(리뷰 650-2; 배포 기본 API_MIN_SEARCH_SCORE=100 이면
        # 이름 없는 문장은 걸렸지만 점수 기준을 끈 설정·이름이 있는 문장에서는 그대로 불렸다).
        # One-letter tokens are not looked up: the camelCase split makes "vMotion"/"vDS" a bare "v", and that "v" alone
        # matched the vCenter-mapping operation (POST …/vccpmappings/query) at a score of about 1. Once plan B stopped
        # reading "vm" in "vMotion" as a kind, nine such sentences called it and returned its raw data as ok (review
        # 650-2; the deployed API_MIN_SEARCH_SCORE=100 stopped the unnamed ones, not a config with the floor off nor a
        # sentence with a name).
        hits = self.index.search(request, limit=24 if name else 8,
                                 include_mutating=False, min_token_len=2)
        if not hits or (not name and hits[0][1] < self.config.min_search_score):
            out = await self._bare_alert_name(request, budget, name)
            if out is not None:
                return out
        if not hits:
            # "no_match" 는 결과 0건이 아니라 "문장을 처리하지 못했다" 다. 모델이
            # 이를 "조건에 맞는 것이 없다" 로 옮겨 답한 일이 있어(2026-09-11,
            # "최고 90% 이상 VM"), 사용자에게 할 말을 suggested_reply 로 준다.
            return {"error": "no_match",
                    "detail": f"nothing matched {request!r}. This means the "
                              "question could not be routed, not that nothing "
                              "was found.",
                    # 부정 표현은 gemma 가 뒤집어 옮긴다(_cannot_answer 참고).
                    "suggested_reply": "이 서버가 아직 답하는 방법을 모르는 질문입니다. "
                                       "대상 이름·종류·metric·"
                                       "기간 중 빠진 것을 붙여 다시 물어봐 주세요."}
        chosen = None
        if name:
            # 이름이 있으면 그 이름으로 걸러낼 수 있는 컬렉션이어야 한다.
            collection = self._collection_for_subresource(request)
            if collection is not None:
                chosen = collection
        if chosen is None:
            # 이름 없이 검색 1등을 그대로 고르면, 점수가 낮을 때 엉뚱한 API 를
            # 답으로 내보낸다("백업 상태" -> node status, "NTP 설정" -> IAM 설정).
            # 확신이 없으면 고르지 않는다. 이름이 있으면 아래 이름 해석이 검증한다.
            # "how do I …" 로 시작하는 영어 문서 질문은 검색 1등을 부르지 않는다 -- 점수 기준 0 에서 "how do I configure ntp servers are
            # not reachable threshold" 가 POST …/resources/stats/dt/query 를 불렀다(#658 O-28, 650b-4). 배포 기준 100 에서는 이미 no_match 다.
            # 한국어 "방법" 은 넣지 않았다 -- 그 말이 든 문장의 검색 답을 바꾸는지 잰 적이 없다.
            # An English how-to opening never calls the top search hit: with the floor at 0 the sentence above called the
            # stats/dt query (#658 O-28). The deployed floor of 100 already says no_match. Korean "방법" is not included:
            # how it would change the search answers of such sentences was not measured.
            if not name and (hits[0][1] < self.config.min_search_score or self._HOW_DO_I.match(request or "")):
                return self._cannot_answer(
                    f"best match {hits[0][0].op_id} scored {hits[0][1]:.0f} "
                    f"(< {self.config.min_search_score}); not confident enough to answer.",
                    "Operations에서 고를 수 있는 정보(confident match): 0건.")
            chosen = hits[0][0]

        # 5) 이름 해석. 이름은 식별자가 아니다. 컬렉션을 이름으로 걸러 식별자를
        #    얻고, 하위 리소스 또는 상세를 읽는 것까지 여기서 한다. 이 두 번의
        #    왕복을 모델에게 시키면 그 왕복에서 턴이 죽는다.
        if name:
            cap = budget or self.config.max_response_chars
            resolved = await self._resolve_by_name(chosen, name, select, cap,
                                                   request)
            # 고른 컬렉션에 그 이름이 없을 수 있다. 이름이 사는 곳이 다른
            # 컬렉션이었다는 뜻이지 그런 대상이 없다는 뜻이 아니다. 여기서
            # 포기하면 모델이 같은 질문을 다시 던지고, 그 왕복에서 턴이 죽는다.
            retryable = {"not_found", "unverified_name"}
            if resolved is not None and resolved.get("error") not in retryable:
                return resolved
            for other in self._other_name_candidates(hits, chosen):
                again = await self._resolve_by_name(other, name, select, cap,
                                                    request)
                if again is not None and again.get("error") not in retryable:
                    again["used"] = {"op_id": other.op_id,
                                     "method": other.method.upper(),
                                     "path": other.full_path}
                    return again
            if resolved is not None:
                return resolved

        # 6) 컬렉션 조회. 정렬 → 자르기 → 열 고르기 → 크기 맞춤은 invoke_api 가 한다.
        # 이 호출은 경로 매개변수를 넘기지 않으므로 URL 에 매개변수가 있는 오퍼레이션은 invalid_arguments 로만
        # 돌아온다 -- 그 답이 모델에게 lean 묶음에 없는 ops_describe_api 를 두 번째로 부르라고 했다
        # ("커피 추천해줘" -> /recommendations/{id}, "esx08 네트워크 사용량 바뀐 기록" -> /optimization/...,
        # QA #66 E5g). 대신 이 질문은 경로가 없다고 답한다.
        # This call passes no path parameters, so an operation with one in its URL can only come back
        # invalid_arguments -- which told the model to run ops_describe_api, a second call to a tool the lean
        # set does not serve ("커피 추천해줘" -> /recommendations/{id}, "esx08 네트워크 사용량 바뀐 기록" ->
        # /optimization/datacenters/{dataCenterId}/..., QA #66 E5g). Say the question has no route instead.
        if re.search(r"\{[^}]+\}", chosen.full_path):
            return self._cannot_answer(
                f"best match {chosen.op_id} needs a path parameter this question cannot fill.",
                "Operations에서 고를 수 있는 정보(confident match): 0건.")
        out = await self.invoke_api(chosen.op_id, query=query, select=select,
                                    sort=sort, top=top, limit=limit,
                                    budget=self._room_for_used(budget))
        # 어느 오퍼레이션으로 답했는지는 늘 함께 돌려준다. 회귀 스크립트가 이
        # 값으로 "맞는 경로로 갔는가" 를 판정하고, 사람이 로그를 읽을 때도 이것부터
        # 본다. 이것이 없으면 틀린 답과 맞는 답이 똑같이 생겼다.
        out.pop("request", None)
        out["used"] = {"op_id": chosen.op_id, "method": chosen.method.upper(),
                       "path": chosen.full_path}
        # 대상 없는 "상태가 빨간 이유" 가 여기서 빈 data 를 ok 로 받으면 모델이 이유를 지어낸다(A3) -- 확인하지 못했다고.
        # An unnamed "why is it RED" landing here with an empty body made the model invent a reason (A3).
        if (bool(out.get("ok")) and out.get("data") in ({}, [], None)
                and self._asks_health_reason(request)):
            return self._cannot_answer(
                f"{chosen.op_id} returned no data for a health-colour question without an object",
                "어느 개체의 상태인지 확인하지 못함(no object name). 상태 색의 이유는 그 개체의 진행 중 알림입니다 -- "
                "개체 이름(예: 호스트·클러스터·vCenter 이름)을 붙여 다시 물어봐 주세요.", prefix=False)
        # 나머지 빈 답은 query() 의 출구 가드(_no_bare_empty)가 받는다.
        # Any other empty body is caught by query()'s exit guard, _no_bare_empty.
        return out

    # ---------------------------------------------------------- escape hatch
    async def raw_request(
        self,
        method: str,
        path: str,
        query: Any = None,
        body: Any = None,
        confirm: bool = False,
    ) -> Dict[str, Any]:
        """Call an endpoint that is missing from the loaded spec.

        The path is checked against the same write policy and approval flow
        as invoke_api, but no spec validation is applied.

        Args:
            method: HTTP verb; anything outside get/put/post/delete/patch/
                head/options is refused.
            path: Request path. Normalised first so '.'/'..' segments cannot
                slip past a deny-glob.
            query: Query parameters, as a dict or a JSON string.
            body: Request body, as a dict/list or a JSON string.
            confirm: Must be True for a mutating call when the policy
                requires confirmation.

        Returns:
            Dict with "request", "status", "ok", "data" and "truncated" when
            the payload was shrunk. On failure, {"error": ..., "detail":
            ...} with "invalid_arguments", "blocked_by_policy" or
            "request_failed", or the refusal dict from _await_approval.
        """
        try:
            query = parse_json_arg("query", query)
            body = parse_json_arg("body", body)
        except ArgumentError as exc:
            return bad_argument(exc, query, body)
        from .spec_index import Operation
        # httpx collapses '.'/'..' on the wire, so a path like
        # '/api/./vcenter/vm/vm-1/power/stop' would slip past a deny-glob and
        # still hit the real endpoint. Normalize before checking, and send the
        # normalized form.
        path = normalize_path(path)
        if method.lower() not in {"get", "put", "post", "delete", "patch",
                                  "head", "options"}:
            return {"error": "invalid_arguments",
                    "detail": f"unsupported HTTP method {method!r}"}
        pseudo = Operation(op_id="raw", method=method.lower(), path=path,
                           spec_name="raw")
        try:
            self.policy.check(pseudo, confirmed=bool(confirm))
            prepared = build_request(pseudo, self.config.base_url,
                                     query=query, body=body, strict=False)
        except PolicyError as exc:
            return {"error": "blocked_by_policy", "detail": str(exc)}
        except ValidationError as exc:
            return {"error": "invalid_arguments", "detail": str(exc)}

        refusal = await self._await_approval(prepared)
        if refusal is not None:
            return refusal

        try:
            status, payload, _ = await self.client.send(prepared)
        except Exception as exc:  # noqa: BLE001
            return {"error": "request_failed", "detail": f"{type(exc).__name__}: {exc}"}
        payload = redact(payload)
        if self.config.compact_lists:
            payload = compact_rows(payload)

        def assemble(data: Any, was_truncated: bool) -> Dict[str, Any]:
            """Wrap the (possibly shrunken) payload in the final result."""
            return {"request": prepared.describe(), "status": status,
                    "ok": 200 <= status < 300, "data": data,
                    **({"truncated": True} if was_truncated else {})}

        return self._fit(payload, assemble)


def _error_hint(status: int) -> str:
    """One line of advice for an HTTP error status.

    Args:
        status: The HTTP status code returned by the target API.

    Returns:
        A short hint naming the likely cause and the next thing to check;
        a generic "returned HTTP <status>" line for codes not listed.
    """
    # 템플릿(vCenter 서버)에서 온 문구가 남아 Operations 오류에 "check vpxd logs" 를 권했다(QA 2026-10-16).
    # 이 서버의 대상은 VCF Operations Suite API 다 -- 객체 ID 도 vm-1234 가 아니라 UUID.
    return {
        400: "VCF Operations rejected the payload; re-check the request_body schema.",
        401: "Session rejected. The service account credentials may be wrong.",
        403: "The service account lacks the required VCF Operations permission (role).",
        404: "Object not found - verify the Operations resource ID (UUID).",
        405: "Wrong HTTP verb for this path; search again for the right op_id.",
        409: "Conflicting state (object busy, or already in the target state).",
        500: "VCF Operations internal error; check the Operations node logs (analytics/api).",
    }.get(status, f"VCF Operations returned HTTP {status}.")
