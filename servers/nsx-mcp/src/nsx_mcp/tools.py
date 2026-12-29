"""The five meta tools.

Implemented as a plain class so the behaviour can be unit-tested without
FastMCP or a live NSX manager; server.py is a thin registration layer on top.
"""
from __future__ import annotations

import copy
import json
import os
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .config import Config
from .approval import ApprovalBroker, APPROVED, DENIED, TIMEOUT
from .build import source_hash
from .examples import usage_example
from .topics import unsupported_topic, topic_result
from .kb import KnowledgeBase, fold_blank_runs, NOT_FOUND as KB_NOT_FOUND, fresh, NOTE_NEAR, _OUR_LABEL, _summary_target
from .followup import asks_for_solution, solution_query, note_short_top
from .query import NsxQuery
from .routes import not_pinned
from .handoff import Handoff
from . import asked_short, suggest, turn_context
from .shape import asks_for_rest, is_kind_not_name
from .kb import name_is_the_sentence
from .kb import DOC_NEXT_TURN_ROOM

LAST_QUESTION_TTL = 1800.0  # seconds a follow-up may refer back
_NOTE_DOC_CONTINUES = (" Document continues: the \"나머지 보여줘\" in `next` is the only "
                       "continuation offer; never a \"나머지 N개\" line.")


_NOTE_DOC_ENDS = " Last page: \"문서의 끝입니다.\" on its own line after 요약, before `next`."

_CONTINUE_ASKS = ("나머지 보여줘", "show the rest")


_NOTE_SOURCE_URL = " `source_url`: append it to the headline line as ' · <url>'."


def fold_source_url(result) -> None:
    """The KB link goes into the headline itself, last thing before the answer
    ships: told to append `source_url`, Gemma left the first answer's headline
    bare (157, 2026-10-22, KB 326186) while it copies the headline as given.
    Kept a key of its own until here, so `next` and the suggestions still read
    the plain "KB n · section" headline."""
    if not isinstance(result, dict):
        return
    url = result.get("source_url")
    headline = result.get("headline")
    if not url or not isinstance(headline, str) or not headline or url in headline:
        return
    result["headline"] = f"{headline} · {url}"
    result.pop("source_url", None)
    note = result.get("note")
    if isinstance(note, str):
        result["note"] = note.replace(_NOTE_SOURCE_URL, "")


def fold_related(result, request: str, cap: int) -> None:
    """Related pages become offers in `next` ("KB 390983 요약해줘") and the
    `related` key goes: with a "관련:" rule in the instructions Gemma kept
    writing the `next` list under "관련:" on pages that had no related page
    (157, 2026-10-22, four times). No key, no rule, no "관련:" (dev-A's call).
    A manual page keeps its whole line ("VCF 9.1 문서 p.7084 · Monitor ...");
    dropped from the end if the cap has no room."""
    if not isinstance(result, dict) or "related" not in result:
        return
    related = result.pop("related") or []
    if not isinstance(related, list) or not related:
        return
    korean = suggest.wants_korean(request or "")
    offers = list(result.get("next") or [])
    base = len(offers)
    for item in related:
        line = str(item or "").strip()
        ref = line.split(" · ", 1)[0].strip()
        if not ref:
            continue
        page = re.search(r" p\.(\d+)$", ref)
        title = line.split(" · ", 1)[1].strip() if page and " · " in line else ""
        if page and title:
            # A page number with 요약해줘 summarizes the document the page is in ("VCF 9.1 문서 p.9058 · … 요약해줘" opened the
            # outline p.9051, "VMware Tools 12.5.3" opened 12.5.1: 3 of 53 chips opened their page, #482 admin QA). The title
            # with its number opens that page -- the form the sibling offers use.
            offer = f"{title} (p.{page.group(1)}) 보여줘" if korean else f"show {title} (p.{page.group(1)})"
            if offer not in offers:
                offers.append(offer)
            continue
        what = ref if ref.upper().startswith("KB ") else line
        offer = f"{what} 요약해줘" if korean else f"summarize {what}"
        if offer not in offers and not any(o.startswith(ref + " ") and ("요약" in o or "summar" in o)
                                           for o in offers):
            offers.append(offer)
    while len(offers) > base and cap and wire_len(
            {k: v for k, v in dict(result, next=offers).items() if not str(k).startswith("_")}) > cap:
        offers.pop()
    if offers:
        result["next"] = offers


def doc_cap(config, result) -> int:
    """The cap the lines added after a fit are measured by -- the follow-ups, the note's lines -- as in the vCenter server
    (vcenter_mcp.tools.doc_cap; #1060 QA P3-2).

    A document answer is fitted to its cap less DOC_NEXT_TURN_ROOM (NsxQuery._kb_budget), so the gateway's next-turn
    sentence has room. With NSX_KB_RESPONSE_CHARS unset these lines, measured by the answer cap, would take that room
    back: there they are measured by the cap less the room. Where the document cap is set apart, by the larger of the two
    -- the answer cap, or the document's less the room: measured by the answer cap alone (2,000 under a document cap of
    2,400 since #1038), a page past 2,000 characters lost every follow-up, "나머지 보여줘" first."""
    cap = int(getattr(config, "max_response_chars", 0) or 0)
    if isinstance(result, dict) and result.get("source") == "kb" and cap:
        doc = int(getattr(config, "kb_response_chars", 0) or 0)
        cap = max(cap, doc - DOC_NEXT_TURN_ROOM) if doc else max(1, cap - DOC_NEXT_TURN_ROOM)
    return cap


def offer_the_rest_again(result, request: str, cap: int, gate: int = 0) -> None:
    """"나머지 보여줘" back on a document page that goes on, where the finished answer has room for it after all -- as in
    the vCenter server (ToolService._offer_the_rest_again, #1055).

    _at_least_two measures the offers before the source link is folded into the headline. A page that had filled its
    budget lost every offer there, the continuation first, and then went out shorter with the room to spare. Only the
    continuation, only where `more` says the document goes on and nothing is offered, and only inside `cap`; `more` goes
    with it (one tail), and the note's sentence about the offer follows where it fits."""
    if (not cap or not isinstance(result, dict) or result.get("source") != "kb" or result.get("more") != "yes"
            or result.get("next")):
        return
    offer = "나머지 보여줘" if suggest.wants_korean(request or "") else "show the rest"
    trial = {key: value for key, value in result.items() if key != "more"}
    trial["next"] = [offer]
    if wire_len(slim_result(copy.deepcopy(trial))) > cap:
        return
    result.clear()
    result.update(trial)
    note_doc_continues(result, cap, gate=gate)


def note_doc_continues(result, cap: int, gate: int = 0) -> None:
    """Without `more` the model fell back to the live-answer rule and
    printed "나머지 0개는 '나머지 보여줘' 로" under a document (2026-10-16).
    Say in the note what the offer in `next` means -- only with room for
    it (a 1,000-char cap would lose `next` itself)."""
    # `gate`: the cap before the next-turn room came off -- the 2,000 line is the profile's, not the fit's.
    if (gate or cap) < 2000 or not isinstance(result, dict) or result.get("source") != "kb":
        return
    nxt = result.get("next") or []
    note = result.get("note")
    if nxt and nxt[0] in ("나머지 보여줘", "show the rest") and isinstance(note, str) \
            and "only continuation offer" not in note:
        # Only inside the cap, measured as sent (the vcenter twin went to
        # 2,052 on a 2,000 cap, QA2 on #19): `related` goes first to make
        # room, then all of `next` but the continuation; failing that, no
        # sentence.
        def size(r):
            return wire_len({k: v for k, v in r.items() if not str(k).startswith("_")})
        trial = dict(result, note=note.rstrip() + _NOTE_DOC_CONTINUES)
        if size(trial) > cap and trial.get("related"):
            trial.pop("related")
        if size(trial) > cap and len(nxt) > 1:
            trial["next"] = nxt[:1]
        if size(trial) <= cap:
            result.clear()
            result.update(trial)
    elif (result.get("more") == "no" and result.get("data") and isinstance(note, str)
          and "(이어서)" in str(result.get("headline") or "") and "문서의 끝입니다" not in note):
        # The last "나머지" page: Gemma left out the end line with the
        # passages titled and `next` there (157, 2026-10-22, KB 326186).
        trial = dict(result, note=note.rstrip() + _NOTE_DOC_ENDS)
        if wire_len({k: v for k, v in trial.items() if not k.startswith("_")}) <= cap:
            result["note"] = trial["note"]
from .invoker import (Policy, PolicyError, ValidationError, build_request,
                      normalize_path)
from .schema_utils import (MAX_DEPTH_CEILING, body_schema_of,
                           compact_parameter, describe_parameter,
                           example_from_schema, summarize_schema)
from .spec_index import ApiIndex, singular
from .api_client import (unmatched_fields, compact_rows, drop_empty_columns,
                        enrich_rows, project, readable_rows, redact,
                        resolve_sort_key, sort_rows, truncate_json, failure_text, scrub_values)

log = logging.getLogger("nsx_mcp.tools")

# 이름을 식별자로 바꾸려고 목록을 읽을 때의 예산. 응답 캡과는 다른 값이다.
# 캡에 맞춰 자르면 찾으려던 행이 잘려 나간 뒤에 "없다" 고 답하게 된다.
LOOKUP_READ_BUDGET = 40_000

# What this product calls the human-readable name. NSX writes display_name on
# every policy object; the manager API still writes name on a few. Both are
# tried, in this order, wherever a row is matched against the name a person
# said. Getting this wrong is silent: the lookup matches nothing and the server
# answers "no such object" about an object that is right there.
NAME_FIELDS = ("display_name", "name")


def name_lookup_query(collection: Any, name: str) -> Dict[str, Any]:
    """The query that lists the rows a name lookup has to look through.

    The vCenter API can filter a collection by name server-side; the NSX
    policy API cannot -- /infra/segments takes a cursor and a page size and
    nothing else. So when no name filter exists, ask for the biggest page the
    collection allows and match the name here instead. Silently skipping the
    lookup, which is what the shared code used to do, made every "show me
    <name>" question fail on NSX.

    Args:
        collection: The collection Operation to list.
        name: The name being looked for; used only when a filter exists.

    Returns:
        The query dict to pass to the listing call. Empty when the collection
        takes neither a name filter nor a page size.
    """
    filters = {p["name"] for p in collection.query_params()}
    for key in ("names", "filter.names", "display_name"):
        if key in filters:
            return {key: [name] if key != "display_name" else name}
    return {"page_size": 1000} if "page_size" in filters else {}


def name_of(record: Any) -> str:
    """The human-readable name of one row, whichever field carries it.

    Args:
        record: A summary row from a collection listing.

    Returns:
        The first non-empty NAME_FIELDS value as a string; "" when the row
        carries no name at all.
    """
    if not isinstance(record, dict):
        return ""
    for field in NAME_FIELDS:
        value = record.get(field)
        if isinstance(value, str) and value.strip():
            return value
    return ""


# Collections that objects called by name most often live in -- the last
# resort when candidate selection comes up empty. On NSX almost everything a
# person names is a segment or a gateway.
FALLBACK_COLLECTIONS = (
    "/policy/api/v1/infra/segments",
    "/policy/api/v1/infra/tier-1s",
    "/policy/api/v1/infra/tier-0s",
    "/policy/api/v1/infra/domains/default/groups",
)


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
    raise ArgumentError(f"{name} must be a JSON object or string, got {type(raw).__name__}")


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


# Keys the lean tool strips before anything ships: guidance the full tool
# set needs and a 16K model has no room for.
_ADVISORY_KEYS = ("available_filters", "refine_hint", "display_hint",
                  "candidates_note", "session_note", "truncated_note")


def slim_result(result: Dict[str, Any]) -> Dict[str, Any]:
    """The lean tool's answer: the same facts, the advice stripped, `used`
    down to its source and query.

    Args:
        result: A full query result.

    Returns:
        The trimmed result (a copy).
    """
    if not isinstance(result, dict):
        return result
    out = {k: v for k, v in result.items() if k not in _ADVISORY_KEYS}
    used = out.get("used")
    if isinstance(used, dict):
        out["used"] = {k: used[k] for k in ("source", "query", "op_id") if k in used}
    return out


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
            budget floor of 300 characters is reached, the last attempt is
            returned even if it still exceeds the cap.
        """
        cap = budget or self.config.max_response_chars
        budget = cap
        for _ in range(8):
            data, was_truncated = truncate_json(payload, budget)
            result = assemble(data, was_truncated)
            if wire_len(result) <= cap:
                return result
            if budget <= 300:
                break
            budget = max(300, int(budget * 0.6))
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
        # Documents held inside this server (NSX_KB_SOURCE). Empty when unset,
        # and left unread with NSX_KB_MODE=external: the platform's knowledge
        # base answers documentation then (query.py hands the question over).
        # Which server answered last, shared with vcenter-mcp on the same VM.
        self.handoff = Handoff(getattr(config, "handoff_dir", ""), "nsx", "nsx_query")
        if self.handoff.enabled:
            log.info("handoff: shared directory %s (%s)", self.handoff.directory,
                     "writable" if os.access(self.handoff.directory, os.W_OK) else
                     "NOT writable -- check ReadWritePaths in the unit and the 1777 mode")
        else:
            log.info("handoff: off (no MCP_HANDOFF_DIR and no /var/lib/mcp-shared)")
        self.kb_external = getattr(config, "kb_mode", "builtin") == "external"
        if self.kb_external and config.kb_source:
            log.info("knowledge base: mode external -- %s left unread, "
                     "documentation questions are redirected to the platform "
                     "knowledge base", config.kb_source)
        self.kb = KnowledgeBase(source="" if self.kb_external else config.kb_source,
                                min_score=config.kb_min_score,
                                translate=config.kb_translate).load()
        # The pinned read path: demo questions, paging, documents.
        self.nsx = NsxQuery(config, client, self.kb)
        # The last question this server answered, for "해결 방법 KB 확인"
        # follow-ups (global on purpose: PAIS opens a session per turn).
        self._last_question: Tuple[str, float] = ("", 0.0)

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
                "hint": ("Pass a category to nsx_search_api to narrow a "
                         "search, e.g. category='infra.segments'."),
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
                "next_step": ("Call nsx_describe_api with an op_id to see "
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
                "mutating: pass confirm=true to nsx_invoke_api after telling "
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

        # One line per parameter. An operation like GET /infra/segments has a dozen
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
            return {"error": "invalid_arguments", "detail": str(exc),
                    "hint": f"Run nsx_describe_api(op_id='{op.op_id}')."}

        refusal = await self._await_approval(prepared)
        if refusal is not None:
            return refusal

        log.info("invoke %s", prepared.describe())
        try:
            status, payload, headers = await self.client.send(prepared)
        except Exception as exc:  # noqa: BLE001 - reported back to the model
            # Scrubbed and clipped (#764 K-57, review R805-3): the exception's text went out as it was.
            return {"error": "request_failed", "detail": failure_text(exc, self.config.nsx_user, self.config.nsx_password),
                    "request": prepared.describe()}

        payload = redact(payload)
        if status >= 400:
            # An error body is free text under any key, and redact() masks by key only (#765 N-28, review R805b-5; vCenter's
            # twin does the same since #764 K-57). Strings only, the structure kept; a 2xx answer is not touched.
            payload = scrub_values(payload, self.config.nsx_user, self.config.nsx_password)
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
        kb_status = dict(self.kb.status())
        kb_status["mode"] = "external" if self.kb_external else "builtin"
        if self.kb_external:
            kb_status["documents_answered_by"] = "platform knowledge base"
            if self.config.kb_source:
                kb_status["source_unread"] = self.config.kb_source
        info["knowledge_base"] = kb_status
        info["topology_chart"] = getattr(self.config, "topology_chart", "mermaid")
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

            # The collection's own name in the sentence is a far stronger
            # signal. /infra/tier-1s/{id}/segments also scores on 'segments',
            # but those are "the segments attached to this gateway", not the
            # collection being asked about. /infra/segments is named after the
            # thing itself, and that is what separates the two here.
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
    _SUBRESOURCE_TERMS = {
        "툴즈": "tools", "툴": "tools", "vmware tools": "tools",
        "게스트os": "identity", "게스트 os": "identity", "운영체제": "identity",
        "아이피": "identity", "ip주소": "identity", "ip address": "identity",
        "hostname": "identity", "호스트네임": "identity", "호스트명": "identity",
        "네트워킹": "networking",
        "디스크": "disk", "하드디스크": "disk",
        "네트워크어댑터": "ethernet", "랜카드": "ethernet", "nic": "ethernet",
        "어댑터": "ethernet",
        "메모리": "memory", "시피유": "cpu",
        "부팅": "boot", "부트": "boot",
        "전원": "power", "시디롬": "cdrom", "시디": "cdrom",
        "cd": "cdrom", "dvd": "cdrom", "cddvd": "cdrom", "cd/dvd": "cdrom",
        "광학": "cdrom",
        "게스트": "guest", "하드웨어": "hardware",
        "identity": "identity", "신원": "identity",
        # 영어로 물어오는 후속 질문. 경로 단어와 철자가 다른 것만 적는다.
        "adapter": "ethernet", "network adapter": "ethernet",
        "guest os": "identity", "operating system": "identity",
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

        NSX names that field after the resource: a segment summary carries
        'vm', a host summary 'host'. Falling back to anything that looks like a
        moid keeps this working for the endpoints that break the convention.

        Args:
            record: One summary row from a collection listing.
            collection: The collection the row came from; its leaf name is
                the first key tried.

        Returns:
            The identifier string, or None when no key holds one and no
            value looks like a moid ("prefix-suffix"). A NAME_FIELDS key is
            never used as an identifier.
        """
        leaf = collection.leaf.replace("-", "_")
        for key in (leaf, leaf.rstrip("s"), "id", "value"):
            value = record.get(key)
            if isinstance(value, str) and value:
                return value
        for key, value in record.items():
            if key in NAME_FIELDS or not isinstance(value, str):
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
                against whichever NAME_FIELDS entry the row carries.

        Returns:
            The identifier of the single exactly-named row, or None when the
            listing failed or no row matches the name.
        """
        listing = await self.invoke_api(collection.op_id,
                                        query=name_lookup_query(collection, name),
                                        budget=LOOKUP_READ_BUDGET)
        if not listing.get("ok"):
            return None
        records = _as_records(listing.get("data"))
        wanted = name.strip().lower()
        exact = [r for r in records
                 if name_of(r).strip().lower() == wanted]
        if not exact:
            return None
        return self._identifier_of(exact[0], collection)

    def _other_name_candidates(self, hits, chosen) -> List[Any]:
        """이름으로 찾아볼 만한 다른 컬렉션들. 순위 순서.

        The fallback collections go last. On NSX the object a person names is
        usually a segment or a gateway, and when the sentence also carries
        another collection's name the search picks that one instead. Checking
        costs one filtered list call, so being wrong here is cheap -- cheaper
        than answering from a guess.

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
            The detail result plus "used_detail"
            (op_id, path, identifier); the summary row with a "note" when
            there is no detail endpoint or no identifier; the failed listing
            as-is; or an error dict with "error" ("not_found" or
            "unverified_name"), "detail" and "next_step".
        """
        listing = await self.invoke_api(collection.op_id,
                                        query=name_lookup_query(collection, name),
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
                 if name_of(r).strip().lower() == wanted]
        unverified = False
        if exact:
            records = exact[:1]
        elif any(name_of(r) for r in records):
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
        # Extension point: to hand back one readable page instead of the raw
        # object, branch here. On NSX the page worth building is the segment
        # profile -- the segment plus its gateway, subnets and realization
        # status, which a person always asks for together.
        detail = await self.invoke_api(detail_op.op_id,
                                       path_params={param: identifier},
                                       select=select, budget=budget)
        detail.pop("request", None)
        detail["used_detail"] = {"op_id": detail_op.op_id,
                                 "path": detail_op.full_path,
                                 param: identifier}
        # Extension point: some sub-resources only carry values under the
        # right conditions -- on NSX, statistics need the segment realized on
        # an enforcement point, and an unrealized one answers empty. Handing
        # that emptiness straight back makes the model call again with the
        # same arguments, and the turn dies on that second call. Read a field
        # that does answer the question instead, or say in `note` why it is
        # empty.
        return detail

    # ------------------------------------------------ one call, one answer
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
        """The read entry point. One call of it is one "call" to the conversation ledger (W-779, turn_context): what
        the call itself wrote of the continuation memory is what it hands to the gateway's context box, when there is
        one -- over what the ledger says the user last saw, not over the process's memory. Keeping only the answer that
        reached the user is the gateway's part (handover.follow_commit). Without a box (a server on its own) nothing
        happens. And it is one call to the shadow: the first read of the continuation memory inside it is compared with
        what the ledger holds. The answer is _query_in_call's, untouched.

        대화 원장(W-779): 이 호출이 이어보기 기억에 쓴 값만 게이트웨이의 맥락 상자에 내놓는다. 프로세스 전체의 쓰기 횟수로
        가리지 않고(같은 때 도는 다른 호출의 쓰기가 들어갔다, #1080 QA P2-1), 쓰지 않은 필드는 프로세스의 기억이 아니라
        원장의 값이다(버려진 답이 연 문서가 다음 답의 줄에 실렸다, #1082 QA P2-1)."""
        # 읽기(3단계): 상자가 원장에서 읽으라고 한 묶음은 호출이 시작하기 전에 원장의 값으로 놓는다.
        # Read (step 3): the groups the box says to read are set from the ledger before the call begins.
        self.nsx.follow_read()
        call = turn_context.begin()
        try:
            result = await self._query_in_call(request, name=name, query=query, select=select, limit=limit, sort=sort,
                                               top=top, budget=budget)
            turn_context.hand_over()
            return result
        finally:
            turn_context.end(call)

    async def _query_in_call(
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
        """The read, with the cross-server hand-off around it.

        "나머지 보여줘" belongs to whichever server answered last. When the
        other server did (MCP_HANDOFF_DIR says so), hand the sentence over
        instead of continuing a stale list of this one; every real answer
        notes itself so the next "나머지" finds its way back.
        """
        if isinstance(request, str):
            request = fold_blank_runs(request)   # #627: no long blank run reaches the sentence patterns
        # A `name` that only names a KIND ("보안 그룹", "NSX") is no name, at the door: past it, "not name" picks the
        # Korean no-match reply, the hand-off of "나머지" and the route itself (#474).
        if name and is_kind_not_name(name):
            name = ""
        if name_is_the_sentence(name, request):
            # The question itself copied into `name` is no name (#632): "NSX Edge 노드 재배포" with that same name was
            # looked up as a transport node ("그 이름의 노드는 없습니다").
            log.info("name %r is the whole sentence; dropped", name)
            name = ""
        if not query and isinstance(request, str):
            if re.fullmatch(r"\s*\d{1,2}\s*번(?:\s*째)?\s*", name or "") and asked_short.nth_alarm(request if name.strip() in request else f"{name} {request}"):
                request, name = (request if name.strip() in request else f"{name} {request}"), ""
            alarms, self.nsx.alarms_shown = self.nsx.alarms_shown, ([], 0.0)
            nth = asked_short.nth_alarm(request) if not name and time.time() - alarms[1] <= LAST_QUESTION_TTL and not self.handoff.other_answered_later() else 0
            of_it = asked_short.alarm_question(alarms[0], nth) if nth else ""
            if of_it:
                # The documents were searched for "NSX 알람 있어?", the question before it, and gave the page of another alarm (158, 12-29).
                carded = await self._query_in_call(of_it, select=select, limit=limit, budget=budget)
                self.nsx.alarms_shown = alarms                  # "2번 원인" next is of the same table
                if isinstance(carded, dict) and carded.get("ok") and carded.get("headline"):
                    carded["headline"] = f"앞 표의 {nth}번 알람입니다. {carded['headline']}"
                return carded
            known = asked_short.known_as(request) if not name else None
            if known is not None:
                answered = await self._query_in_call(known.request, select=select, limit=limit, sort=sort, top=top, budget=budget)
                if known.lead and isinstance(answered, dict) and answered.get("ok") and answered.get("headline"):
                    answered["headline"] = known.lead + answered["headline"]
                return answered
        if not name and not query and asks_for_rest(request or ""):
            other = self.handoff.other_answered_later()
            if other:
                log.info("handoff: %r -> %s (it answered after this server)", request, other)
                return {
                    "ok": True, "status": 200, "data": [],
                    "redirect": "other_tool",
                    # No `suggested_reply` here on purpose: given one, the
                    # model printed it instead of calling the other tool
                    # (2026-10-07). With nothing to print it has to call.
                    "note": (f"This is NOT the answer. The previous question was "
                             f"answered by {other}, not by this server. You MUST now "
                             f"call {other} with request=\"나머지 보여줘\" and answer "
                             "from that result. Do not reply before you have it."),
                    "used": {"source": "paging"},
                }
        held = self.kb.available() and asked_short.counts_documents(request or "")
        followup = bool(not name and not query and asks_for_solution(request or "") and not held)
        if followup:
            other = self.handoff.other_answered_later()
            if other:
                log.info("handoff: %r -> %s (it answered the question this refers to)", request, other)
                return {
                    "ok": True, "status": 200, "data": [],
                    "redirect": "other_tool",
                    "note": (f"This is NOT the answer. The question this sentence refers "
                             f"to was answered by {other}, not by this server. You MUST "
                             f"now call {other} with request=\"{request}\" unchanged and "
                             "answer from that result. Do not reply before you have it."),
                    "used": {"source": "follow-up"},
                }
            result = self._solution_for_last(request or "")
        else:
            result = await self._query_body(request, name=name, query=query, select=select,
                                            limit=limit, sort=sort, top=top, budget=budget)
        result = self._kb_miss_handoff(result, request or "")
        if isinstance(result, dict) and result.get("ok") and not result.get("redirect") \
                and not result.get("error"):
            self.handoff.note_answer()
            if not followup and not held and not asks_for_rest(request or ""):
                self._last_question = (request or "", time.time())
        elif isinstance(result, dict) and result.get("error") and not followup:
            # A failed answer is the last one: "해결 방법" after "esx99 상태
            # 보여줘" (not_found) opened the remedy of the question before it
            # (QA on #72, N3).
            self._last_question = ("", 0.0)
        if isinstance(result, dict):
            data = result.get("data")
            listed = isinstance(data, list) or (isinstance(data, dict) and ("rows" in data or "table" in data))
            note_short_top(result, request or "", suggest.row_count_of(data) if listed else 0)
            # A document answer's late lines keep the next-turn room free, as its body does (#1060 QA P3-2).
            fitted = doc_cap(self.config, result)
            note_doc_continues(result, fitted, gate=int(getattr(self.config, "max_response_chars", 0) or 0))
            self._at_least_two(result, request or "")
            fold_related(result, request or "", fitted)
            fold_source_url(result)
            offer_the_rest_again(result, request or "", fitted, gate=int(getattr(self.config, "max_response_chars", 0) or 0))
        return result

    def _solution_for_last(self, request: str) -> Dict[str, Any]:
        """"구체적인 해결 방법 KB 문서를 확인" -- the remedy for the question
        answered last.

        The model sees that sentence in a fresh session and, with no subject
        to call a tool about, asked the user what they meant (2026-10-16).
        This server remembers its last question, so the sentence becomes a
        document search for that question's remedy. Nothing to refer to ->
        a Korean sentence asking for the problem, not a guess.
        """
        last, at = self._last_question
        if not last or time.time() - at > LAST_QUESTION_TTL or not self.kb.available():
            return {
                "ok": True, "status": 200, "data": [],
                "error": "no_previous_question",
                "suggested_reply": ("어떤 문제의 해결 방법인지 한 문장으로 알려 주세요. 예: "
                                    "\"엣지와 호스트 사이 터널이 안 뜨는데 해결 방법 KB 문서 확인\""),
                "note": "Reply with `suggested_reply` only.",
                "used": {"source": "follow-up"},
            }
        wanted = solution_query(last)
        log.info("follow-up: %r -> documents for %r", request, wanted)
        answered = self.kb.answer(wanted, limit=1, max_chars=self.nsx._kb_budget(), lean=True)
        short = last if len(last) <= 40 else last[:38] + "…"
        if answered is None:
            self.nsx._remember_kb("", None)         # a miss ends the page before it (QA #66 E5a)
            missed = fresh(KB_NOT_FOUND)
            missed["headline"] = f"'{short}' 의 해결 방법을 다룬 문서를 찾지 못했습니다."
            near = self.kb.nearest(wanted)
            if near:
                missed["next"] = near
                missed["note"] = NOTE_NEAR
            missed["used"] = {"source": "follow-up"}
            return missed
        rows = answered.get("data") or []
        page = answered.pop("_continue", None)
        article = answered.pop("_article", "") or (rows[0].get("kb_id", "") if rows else "")
        # The Edge deploy-failure catalog reached from here (R671-11): its marker is the query's, not the reply's.
        forget = answered.pop("_forget_article", False)
        # The article just shown is not "more": "관련 kb 찾아줘" after a KB answer would open it again (#434).
        shown = self.nsx._kb_article if getattr(self.nsx, "_last_was_kb", False) else ""
        again = ""
        if article and shown and article == shown:
            ref = self.kb.another_ref(wanted, shown, last)
            other = self.kb.answer(ref, limit=1, max_chars=self.nsx._kb_budget(), lean=True) if ref else None
            if other is None:
                # Nothing related enough to open: say so (admin QA of #437), and offer the nearest ones to ask for.
                short_shown = self.kb._ref(shown, "")[0]
                missed = fresh(KB_NOT_FOUND)
                missed["headline"] = f"'{short}' 관련 문서를 더 찾지 못했습니다 (앞서 본 {short_shown} 외)."
                near = self.kb.related_lines(shown)
                if near:
                    missed["next"] = near
                    missed["note"] = NOTE_NEAR
                missed["used"] = {"source": "follow-up", "follow_up_of": last}
                return missed
            if other is not None:
                again = self.kb._ref(shown, "")[0]
                answered = other
                rows = answered.get("data") or []
                page = answered.pop("_continue", None)
                article = answered.pop("_article", "") or (rows[0].get("kb_id", "") if rows else "")
                forget = answered.pop("_forget_article", False)
        if forget:
            self.nsx._kb_article = ""
        self.nsx._remember_kb(article, page)
        answered["headline"] = f"'{short}' 관련 문서 — {answered.get('headline', '')}".rstrip(" —")
        if again:
            answered["headline"] += f" (앞서 본 {again} 외)"
        answered.setdefault("used", {})["follow_up_of"] = last
        return answered

    def _kb_miss_handoff(self, result: Dict[str, Any], request: str) -> Dict[str, Any]:
        """A KB asked for by number that this server does not hold goes to
        the other server once.

        Mirror of vcenter's: "KB 456648" went to vcenter_query, which does not
        hold NSX articles, and the user saw "찾지 못했습니다" (2026-10-12). The
        hand-off directory keeps a note of the miss so the other server, when
        it lacks the article too, answers "not found" instead of bouncing it
        back. Single-server setups (no hand-off directory) are unchanged.
        """
        if not isinstance(result, dict) or not self.handoff.enabled:
            return result
        used = result.get("used") or {}
        if not (result.get("source") == "kb" and not result.get("data")
                and used.get("matched_by") == "nothing"):
            return result
        kb = self.kb
        number = kb.article_number_in(request) if kb is not None else ""
        if not number or kb.article_id_in(request):
            return result
        if self.handoff.other_missed(number):
            log.info("handoff: KB %s missing on both servers; answering not found", number)
            return result
        self.handoff.note_kb_miss(number)
        other = "vcenter_query"
        log.info("handoff: KB %s not held here -> %s", number, other)
        return {
            "ok": True, "status": 200, "data": [],
            "redirect": "other_tool",
            "note": (f"This is NOT the answer. This server does not hold KB {number}. "
                     f"You MUST now call {other} with the same sentence and answer "
                     "from that result. Do not reply before you have it."),
            "used": {"source": "knowledge-base", "matched_by": "nothing"},
        }

    def _at_least_two(self, result: Dict[str, Any], request: str) -> None:
        """Two things to ask next under every answer, never the one just
        asked (2026-10-07). Only questions that answer: the pinned routes'
        stock list for live answers, the summary of this page and of a
        related page for documents. Dropped again when the answer has no
        room left."""
        if not result.get("ok") or result.get("error") or result.get("redirect"):
            return
        offered = result.get("next") or []
        # A question back (#830 N-31): its chips are the choices, none dropped as the question just asked and none
        # added. "Esx80.lab 터널 상태" over nodes ESX80.lab and esx80.lab dropped both (review R846 round 1 fix).
        asked_back = (result.get("used") or {}).get("view") == "question"
        picked = list(offered) if asked_back else suggest.drop_asked(offered, request)
        # "나머지 보여줘" asked again is still the way on while the document
        # goes on: page 2 of KB 326186 said more=yes and offered no way to
        # page 3 (157, 2026-10-22).
        if result.get("more") == "yes":
            for item in offered:
                if item in _CONTINUE_ASKS and item not in picked:
                    picked.insert(0, item)
        if len(picked) < 2 and not asked_back:
            korean = suggest.wants_korean(request)
            if result.get("source") == "kb" and self.kb.available():
                headline = str(result.get("headline") or "")
                ref = headline.split(" · ", 1)[0] if " · " in headline else ""
                title = headline.split(" · ", 1)[1].split(" · ")[0] if " · " in headline else ""
                lines = []
                # The rest of a cut page comes first, as the document
                # builder orders it; a page summary of something already
                # under "관련:" is no new offer (the two lists came out
                # identical, 2026-10-07).
                if result.get("more") == "yes":
                    lines.append("나머지 보여줘" if korean else "show the rest")
                if ref and " · 개요 · " not in headline:
                    # The citation that finds the page: a manual without page numbers cites only "vSphere 9.0 문서", and
                    # "vSphere 9.0 문서 요약해줘" opened KB 401497's outline (#482 admin QA) -- as the title-carrying target
                    # `_summary_target` makes, the way the sibling offers already do.
                    target = _summary_target(_OUR_LABEL.sub("", headline)) or ref
                    lines.append(f"{target} 요약해줘" if korean else f"summarize {target}")
                # A page is told apart by its citation when the manual numbers its pages, by the citation and the title when it
                # does not ("vSphere 9.0 문서" is the same for every page of that manual: "MTU 변경 방법" dropped every neighbour
                # and its answer had no chips, #482 admin QA, F5).
                def page_key(line, here_title=""):
                    head, _, rest = str(line).partition(" · ")
                    return head if re.search(r" p\.\d+$", head) or not (rest or here_title) \
                        else f"{head} · {(rest or here_title).split(' · ')[0].rstrip('…').strip()[:30].lower()}"
                here_key = page_key(ref, title)
                listed = {page_key(r) for r in (result.get("related") or [])}
                for section, _score in (self.kb.search(title, limit=8) if title else []):
                    other = self.kb.neighbour(ref, section)
                    if other and page_key(other) != here_key and page_key(other) not in listed:
                        line = self.kb.neighbour_offer(other, section, korean)
                        if line not in lines:
                            lines.append(line)
                    if len(lines) >= 3:
                        break
                for line in lines:
                    if len(picked) >= 2:
                        break
                    if line not in picked and (line in _CONTINUE_ASKS
                                                or not suggest._same_question(line, request)):
                        picked.append(line)
            else:
                picked = suggest.fill_to_two(picked, korean=korean, request=request)
        cap = doc_cap(self.config, result)
        without = slim_result(copy.deepcopy({k: v for k, v in result.items() if k != "next"}))
        while picked and cap and wire_len(without) + wire_len({"next": picked}) > cap:
            picked = picked[:-1]
        if picked:
            result["next"] = picked
            # One tail only: with "나머지 보여줘" at the head of the list the
            # `more` line is redundant, and the model printed "이어서 보려면"
            # twice when it had both (2026-10-07).
            if picked[0] in ("나머지 보여줘", "show the rest"):
                result.pop("more", None)
        else:
            result.pop("next", None)

    async def _query_body(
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

        # 2) The pinned path first: paging, documents, the demo questions.
        #    It answers None when the sentence is none of those.
        if not query:
            pinned = await self.nsx.answer(request, name=name, select=select,
                                           sort=sort, top=top, limit=limit)
            if pinned is not None:
                return pinned

        # 2b) 이 서버가 다루지 않는 주제는 검색보다 먼저 걸러낸다. 없는 것을
        #    찾겠다고 인덱스를 뒤지면 엉뚱한 오퍼레이션을 호출하고, 사용자에게는
        #    오류로만 보인다.
        blocked = unsupported_topic(request)
        if blocked is not None:
            return topic_result(blocked)

        # 2c) A Korean sentence that no pinned route answers does not go to
        #    the index: the search shares one word with some operation and
        #    calls it, and the model explains the unrelated result as an
        #    error. English / path-like requests still reach the search.
        if (not query and not name and re.search(r"[가-힣]", request or "")
                and "/" not in (request or "")):
            return not_pinned(request)

        # 3) Extension point -- questions the REST surface cannot answer in
        #    one call go down another path here. On NSX that path is the
        #    search API (/policy/api/v1/search/query): "every segment with no
        #    ports" or "all groups holding this VM" would otherwise cost one
        #    call per object. Falls through untouched while it is unwired.

        # 4) 후보 선택. 문장이 컬렉션 이름을 직접 부르면 순위보다 그것이 우선한다.
        hits = self.index.search(request, limit=24 if name else 8,
                                 include_mutating=False)
        if not hits:
            return {"error": "no_match",
                    "detail": f"nothing matched {request!r}. Try English terms, "
                              "or use nsx_search_api to browse."}
        chosen = None
        if name:
            # 이름이 있으면 그 이름으로 걸러낼 수 있는 컬렉션이어야 한다.
            collection = self._collection_for_subresource(request)
            if collection is not None:
                chosen = collection
        if chosen is None:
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
        out = await self.invoke_api(chosen.op_id, query=query, select=select,
                                    sort=sort, top=top, limit=limit,
                                    budget=budget)
        # 어느 오퍼레이션으로 답했는지는 늘 함께 돌려준다. 회귀 스크립트가 이
        # 값으로 "맞는 경로로 갔는가" 를 판정하고, 사람이 로그를 읽을 때도 이것부터
        # 본다. 이것이 없으면 틀린 답과 맞는 답이 똑같이 생겼다.
        out.pop("request", None)
        out["used"] = {"op_id": chosen.op_id, "method": chosen.method.upper(),
                       "path": chosen.full_path}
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
        # '/policy/api/./v1/infra/segments/web' would slip past a deny-glob
        # and still hit the real endpoint. Normalize before checking, and send
        # the normalized form.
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
            return {"error": "request_failed", "detail": failure_text(exc, self.config.nsx_user, self.config.nsx_password)}     # #764 K-57
        payload = redact(payload)
        if status >= 400:
            # An error body is free text under any key, and redact() masks by key only (#765 N-28, review R805b-5; vCenter's
            # twin does the same since #764 K-57). Strings only, the structure kept; a 2xx answer is not touched.
            payload = scrub_values(payload, self.config.nsx_user, self.config.nsx_password)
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
    return {
        400: "NSX rejected the payload; re-check the request_body schema.",
        401: "Session rejected. The service account credentials may be wrong.",
        # NSX answers both a wrong role and an expired session with 403, so
        # name both -- a reader who only hears "privilege" re-checks the role
        # and never notices the session died.
        403: ("Refused: the service account lacks the NSX role for this "
              "path, or the session expired."),
        404: ("Object not found -- on the policy API the path IS the id, so "
              "check the last segment (e.g. /infra/segments/<segment-id>)."),
        405: "Wrong HTTP verb for this path; search again for the right op_id.",
        409: "Conflicting state (object busy, or already in the target state).",
        # A policy realization failure is not an HTTP failure: the API accepts
        # the intent and the enforcement point rejects it later. Say where to
        # look, or the answer becomes "it worked" when it did not.
        500: ("NSX internal error; check /var/log/proton/nsxapi.log on the "
              "manager. If a write returned 200 but nothing changed, read the "
              "realization status under /infra/realized-state."),
    }.get(status, f"NSX returned HTTP {status}.")
