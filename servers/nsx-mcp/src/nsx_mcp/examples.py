"""Turn one operation into an English usage example.

`describe_api` already returns an `example_call` -- a skeleton with `<value>`
placeholders. That tells a model the SHAPE of the call and nothing about when
to make it. A small model reading `{"query": {"power_states": "<value>"}}` still
has to invent a value, and inventing values is where this project has lost most
of its afternoons.

So: derive a sentence a person would say, and the call that answers it, filled
in with values taken from the spec rather than made up. Both are built on
demand from the operation itself. Nothing is stored per operation, because
storing 1,367 examples is exactly the token bill the meta-tool design exists to
avoid -- the example is paid for only by the handful of operations a model
actually looks at.
"""
import json
from typing import Any, Dict, Optional

from .invoker import _enum_values

# Segments that name the API rather than the thing, and read as noise in a
# sentence: "list policy api v1 infra segments" is worse English than
# "list segments".
# "infra" is in here for the same reason as the transport prefix: every
# policy path carries it, so it says nothing about what the call does.
_PREFIXES = ("policy", "api", "v1", "infra", "rest", "com", "vmware")

# Fields worth asking for by name, in the order they are worth having. Used to
# suggest a `select` so the example does not model an unbounded request.
_USEFUL = ("display_name", "id", "path", "admin_state", "connectivity_path",
           "capacity", "free_space", "connection_state", "type")

# What the spec calls things, and what a person calls them. Without this the
# example reads "list vm", which is the phrasing a model then copies.
_SPOKEN = {
    "segments": "segments",
    "segment": "segments",
    "ports": "segment ports",
    "tier-0s": "tier-0 gateways",
    "tier-1s": "tier-1 gateways",
    "tier-0": "tier-0 gateways",
    "tier-1": "tier-1 gateways",
    "groups": "security groups",
    "security-policies": "distributed firewall policies",
    "rules": "firewall rules",
    "services": "services",
    "context-profiles": "context profiles",
    "transport-nodes": "transport nodes",
    "transport-zones": "transport zones",
    "edge-clusters": "edge clusters",
    "ip-pools": "IP pools",
    "domains": "domains",
    "realized-state": "realization state",
}

# The same nouns in the singular, for "details of one <thing>".
_ONE = {"segments": "segment", "segment": "segment",
        "tier-0s": "tier-0 gateway", "tier-1s": "tier-1 gateway",
        "groups": "security group", "rules": "firewall rule",
        "security-policies": "distributed firewall policy",
        "transport-nodes": "transport node", "edge-clusters": "edge cluster"}

# A path ending in one of these returns a single object, not a collection, so
# "list ..." is the wrong sentence for it.
_SINGLETON = {"version", "uptime", "health", "status", "state", "summary",
              "info", "identity", "config", "configuration", "time",
              "timezone", "system", "query", "statistics", "realized-state"}


def resource_phrase(op) -> str:
    """The thing an operation is about, as words.

    /policy/api/v1/infra/segments/{segment-id}/ports -> "infra segments ports"

    Args:
        op: The indexed operation; only its `full_path` is read.

    Returns:
        The path segments joined by spaces, with the API prefixes and every
        {placeholder} segment removed.
    """
    parts = [s for s in op.full_path.split("?")[0].split("/")
             if s and not s.startswith("{")]
    while parts and parts[0].lower() in _PREFIXES:
        parts = parts[1:]
    return " ".join(p.replace("-", " ").replace("_", " ") for p in parts)


def _spoken(phrase: str) -> str:
    """The phrase as a person would say it, pluralised for a collection.

    Args:
        phrase: A resource phrase from `resource_phrase`.

    Returns:
        The spoken form: a mapped noun where `_SPOKEN` knows one, otherwise
        the phrase with a plural "s" unless it already looks plural.
    """
    if not phrase:
        return "resources"
    if phrase in _SPOKEN:
        return _SPOKEN[phrase]
    head, _, last = phrase.rpartition(" ")
    if last in _SPOKEN:
        return f"{head} {_SPOKEN[last]}".strip()
    if last.endswith(("s", "x", "ch", "sh")):
        return phrase
    return phrase + "s"


def _one(phrase: str) -> str:
    """The phrase naming a single item.

    Args:
        phrase: A resource phrase from `resource_phrase`.

    Returns:
        The phrase with its last word replaced by the singular spoken noun,
        or unchanged when `_ONE` has no mapping for it.
    """
    head, _, last = phrase.rpartition(" ")
    if last in _ONE:
        return f"{head} {_ONE[last]}".strip()
    return phrase


def is_collection(op) -> bool:
    """True when the operation answers with a list worth pluralising.

    Args:
        op: The indexed operation; its path parameters and path are read.

    Returns:
        False when the path takes an id, or when it ends in a singleton
        noun such as "status" or "summary"; True otherwise.
    """
    if op.path_params() or "{" in op.full_path:
        return False
    last = (resource_phrase(op).rsplit(" ", 1) or [""])[-1]
    return last not in _SINGLETON


def _first_enum_filter(op, document: Optional[dict]) -> Optional[tuple]:
    """A query parameter with real accepted values, and one of those values.

    Args:
        op: The indexed operation whose query parameters are scanned.
        document: The spec the operation came from, needed to resolve $ref-ed
            enums; None limits the search to inline ones.

    Returns:
        (parameter name, first accepted value), or None when no query
        parameter declares an enum.
    """
    for param in op.query_params():
        values = _enum_values(param, document)
        if values:
            return param["name"], values[0]
    return None


def _quote(value: Any) -> str:
    """Render one argument value as it would appear inside a call.

    Args:
        value: The value to render.

    Returns:
        A JSON-flavoured literal: quoted strings, JSON for dicts and lists,
        lowercase true/false for booleans, str() for anything else.
    """
    if isinstance(value, str):
        return f'"{value}"'
    if isinstance(value, (dict, list)):
        return json.dumps(value)          # JSON, not Python repr
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _call(tool: str, **kwargs) -> str:
    """Render a tool call as the one-line string an example shows.

    Args:
        tool: Tool name to print before the parentheses.
        **kwargs: Arguments to render. Empty strings, None, {} and [] are
            dropped, so the example shows only what matters.

    Returns:
        A string such as `nsx_query(request="list hosts", top=10)`.
    """
    inner = ", ".join(f"{k}={_quote(v)}" for k, v in kwargs.items()
                      if v not in ("", None, {}, []))
    return f"{tool}({inner})"


def usage_example(op, document: Optional[dict] = None,
                  read_only: bool = True) -> Dict[str, str]:
    """One English question, and the call that answers it.

    Returns {"ask": ..., "call": ...}; either may be absent when the operation
    is one no sentence describes usefully.

    Args:
        op: The indexed operation to build the example from.
        document: The spec the operation came from, used to pull a real enum
            value for the example filter; None simply omits that filter.
        read_only: Whether this server refuses writes. Only changes the
            wording of the warning on a mutating operation.
    """
    phrase = resource_phrase(op) or "resource"
    needs_id = bool(op.path_params()) or "{" in op.full_path

    if op.is_mutating:
        # Say what it costs before saying how to call it. A model that reads
        # only the first clause should still not fire this blind.
        guard = ("this server is read-only and will refuse it"
                 if read_only else "confirm=true is required")
        return {
            "ask": f'A person asks for a change to {_one(phrase)}. '
                   f'Say what will change before calling — {guard}.',
            "call": _call("nsx_invoke_api", op_id=op.op_id, confirm=True),
        }

    if needs_id:
        return {
            "ask": f'Ask: "show me the details of <name>" for one {_one(phrase)}.',
            "call": _call("nsx_query", request=f"{_one(phrase)} details",
                          name="<name>"),
        }

    if not is_collection(op):
        # A singleton: one object, no filtering, nothing to pluralise.
        return {
            "ask": f'Ask: "what is the {phrase}?"',
            "call": _call("nsx_query", request=phrase),
        }

    spoken = _spoken(phrase)
    enum = _first_enum_filter(op, document)
    if enum:
        param, value = enum
        readable = str(value).replace("_", " ").lower()
        return {
            "ask": f'Ask: "list {spoken} that are {readable}".',
            "call": _call("nsx_query", request=f"list {spoken}",
                          query={param: [value]}, select="display_name", top=10),
        }

    return {
        "ask": f'Ask: "list {spoken}" — add "top 10" or name the columns, or the '
               f"answer may exceed the platform's size limit.",
        "call": _call("nsx_query", request=f"list {spoken}",
                      select="display_name", top=10),
    }


def useful_select(sample: Any) -> str:
    """A `select` worth suggesting, given a row that came back.

    Args:
        sample: A result row, or a list of rows whose first entry is used.

    Returns:
        A comma-separated list of `_USEFUL` field names, keeping only the
        ones the row actually has; "" when the sample is not a mapping.
    """
    row = sample[0] if isinstance(sample, list) and sample else sample
    if not isinstance(row, dict):
        return ""
    return ",".join(f for f in _USEFUL if f in row)
