"""Flatten OpenAPI schemas into something an LLM can read without drowning.

vCenter schemas nest deeply and reference each other -- both cyclically
(VmInfo.parent -> VmInfo) and as branching DAGs where the same sub-schema is
reachable by many paths. The cycle guard alone is not enough for the second
case: a 14-schema DAG expanded to 110 MB at depth 13 during review. So this
module applies three independent limits: a cycle guard, a depth budget, and a
global node budget.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

MAX_ENUM_VALUES = 20
MAX_PROPERTIES = 60
MAX_DEPTH_CEILING = 8       # hard cap; callers may not exceed this
DEFAULT_NODE_BUDGET = 4000  # total schema nodes emitted per summarize call

_BUDGET_EXHAUSTED = {"note": "schema truncated - node budget exhausted"}


def resolve_ref(document: Dict[str, Any], ref: str) -> Optional[Dict[str, Any]]:
    """Resolve a local '#/components/schemas/Foo' pointer.

    Args:
        document: The document the pointer is resolved against.
        ref: A JSON pointer. Only document-local refs are supported; the
            '~1' and '~0' escapes are decoded in each segment.

    Returns:
        The referenced mapping, or None when the ref is not document-local,
        the path does not exist, or the target is not a dict.
    """
    if not ref.startswith("#/"):
        return None
    node: Any = document
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node if isinstance(node, dict) else None


def summarize_schema(
    schema: Optional[Dict[str, Any]],
    document: Dict[str, Any],
    max_depth: int = 4,
    _depth: int = 0,
    _seen: Optional[Set[str]] = None,
    _budget: Optional[List[int]] = None,
) -> Any:
    """Return a compact, human/LLM-readable description of a JSON schema.

    Args:
        schema: The schema node to summarize. None yields None and a
            non-dict value is returned unchanged.
        document: The document that '$ref' pointers are resolved against.
        max_depth: How many property/item levels to expand before replacing
            the rest with an 'elided' note. Clamped to 1..MAX_DEPTH_CEILING
            on the outermost call.
        _depth: Current recursion depth; internal.
        _seen: The '$ref's already expanded along this branch -- the cycle
            guard; internal.
        _budget: Single-element list holding the node budget shared by the
            whole call; internal, created on the outermost call.

    Returns:
        A plain dict describing the schema: type, description, format,
        default and enum facets, plus 'properties', 'items' or
        'additionalProperties' summarized recursively. allOf branches are
        merged into one object; oneOf/anyOf are kept as a list of branches.
        Every truncation is visible in the output -- 'note' for a recursive
        ref, an elided level or an exhausted node budget, and
        'enum_truncated' / 'properties_truncated' for the MAX_ENUM_VALUES and
        MAX_PROPERTIES caps.
    """
    if schema is None:
        return None
    if not isinstance(schema, dict):
        return schema

    if _budget is None:
        max_depth = max(1, min(int(max_depth), MAX_DEPTH_CEILING))
        _budget = [DEFAULT_NODE_BUDGET]
    if _budget[0] <= 0:
        return dict(_BUDGET_EXHAUSTED)
    _budget[0] -= 1

    seen = set(_seen or ())

    ref = schema.get("$ref")
    if ref:
        if ref in seen:
            return {"$ref": ref.split("/")[-1], "note": "recursive - see above"}
        target = resolve_ref(document, ref)
        if target is None:
            return {"$ref": ref, "note": "unresolved"}
        seen.add(ref)
        resolved = summarize_schema(target, document, max_depth, _depth, seen, _budget)
        if isinstance(resolved, dict):
            resolved.setdefault("title", ref.split("/")[-1])
        return resolved

    for combiner in ("allOf", "oneOf", "anyOf"):
        if combiner not in schema:
            continue
        branches = [
            summarize_schema(sub, document, max_depth, _depth, seen, _budget)
            for sub in schema[combiner][:5]
        ]
        siblings = {k: v for k, v in schema.items() if k != combiner}
        sibling_summary = (
            summarize_schema(siblings, document, max_depth, _depth, seen, _budget)
            if siblings else {}
        )
        if combiner != "allOf":
            out: Dict[str, Any] = {combiner: branches}
            if isinstance(sibling_summary, dict):
                out.update(sibling_summary)
            return out

        # allOf: merge every branch, keeping scalar facets (type/enum/format/
        # description) instead of forcing everything into an empty object.
        merged: Dict[str, Any] = {}
        properties: Dict[str, Any] = {}
        required: List[str] = []
        for branch in branches + [sibling_summary]:
            if not isinstance(branch, dict):
                continue
            for key, value in branch.items():
                if key == "properties":
                    properties.update(value or {})
                elif key == "required":
                    required.extend(value or [])
                elif key not in merged:
                    merged[key] = value
        if properties:
            merged["type"] = "object"
            merged["properties"] = properties
        if required:
            merged["required"] = sorted(set(required))
        return merged or {"type": "object"}

    out = {}
    schema_type = schema.get("type")
    if schema_type:
        out["type"] = schema_type
    if schema.get("description"):
        out["description"] = str(schema["description"]).strip()[:300]
    if schema.get("format"):
        out["format"] = schema["format"]
    if schema.get("default") is not None:
        out["default"] = schema["default"]
    if schema.get("enum"):
        values = schema["enum"]
        out["enum"] = values[:MAX_ENUM_VALUES]
        if len(values) > MAX_ENUM_VALUES:
            out["enum_truncated"] = len(values)

    if _depth >= max_depth:
        if schema.get("properties") or schema_type == "object":
            out["type"] = "object"
            out["note"] = "nested object elided - raise max_depth to expand"
        elif "items" in schema or schema_type == "array":
            out["type"] = "array"
            out["note"] = "array item schema elided - raise max_depth to expand"
        return out

    if "properties" in schema:
        out["type"] = "object"
        props: Dict[str, Any] = {}
        for name, sub in list(schema["properties"].items())[:MAX_PROPERTIES]:
            props[name] = summarize_schema(
                sub, document, max_depth, _depth + 1, seen, _budget)
        out["properties"] = props
        if len(schema["properties"]) > MAX_PROPERTIES:
            out["properties_truncated"] = len(schema["properties"])
        if schema.get("required"):
            out["required"] = list(schema["required"])

    if "items" in schema:
        out["type"] = "array"
        out["items"] = summarize_schema(
            schema["items"], document, max_depth, _depth + 1, seen, _budget)

    additional = schema.get("additionalProperties")
    if isinstance(additional, dict):
        out["additionalProperties"] = summarize_schema(
            additional, document, max_depth, _depth + 1, seen, _budget)
    return out


def describe_parameter(param: Dict[str, Any], document: Dict[str, Any],
                       max_depth: int = 3) -> Dict[str, Any]:
    """Normalize one OpenAPI parameter object.

    Args:
        param: The parameter object, or a '$ref' pointing at one.
        document: The document that refs are resolved against.
        max_depth: Depth budget handed to summarize_schema for the
            parameter's own schema.

    Returns:
        A dict with 'name', 'in' and 'required' (a path parameter defaults to
        required), plus 'description' (capped at 300 characters) and a
        summarized 'schema' when the parameter declares them.
    """
    if "$ref" in param:
        resolved = resolve_ref(document, param["$ref"])
        if resolved:
            param = resolved
    out: Dict[str, Any] = {
        "name": param.get("name", ""),
        "in": param.get("in", ""),
        "required": bool(param.get("required", param.get("in") == "path")),
    }
    if param.get("description"):
        out["description"] = str(param["description"]).strip()[:300]
    schema = param.get("schema")
    if schema:
        out["schema"] = summarize_schema(schema, document, max_depth)
    return out


def body_schema_of(request_body: Optional[Dict[str, Any]],
                   document: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Pull the JSON media-type schema out of a requestBody object.

    Args:
        request_body: A requestBody object, a '$ref' to one, or None.
        document: The document that refs are resolved against.

    Returns:
        The raw, unsummarized schema for the first JSON media type present,
        falling back to the first media type that declares a schema at all.
        None when there is no body, the ref does not resolve, or no media
        type carries a schema.
    """
    if not request_body:
        return None
    if "$ref" in request_body:
        resolved = resolve_ref(document, request_body["$ref"])
        if not resolved:
            return None
        request_body = resolved
    content = request_body.get("content") or {}
    for media_type in ("application/json", "application/json; charset=utf-8", "*/*"):
        if media_type in content:
            return content[media_type].get("schema")
    for value in content.values():
        if isinstance(value, dict) and "schema" in value:
            return value["schema"]
    return None


def example_from_schema(schema: Any, _depth: int = 0) -> Any:
    """Build a minimal example payload from a summarized schema.

    Args:
        schema: A schema, normally one already run through
            summarize_schema.
        _depth: Current recursion depth; internal. Nesting deeper than 4
            yields None so a wide schema cannot expand without bound.

    Returns:
        A sample value: the first enum value or the declared default when
        present; a dict of the required properties, or of the first four
        properties when nothing is required; a one-element list for an array;
        a placeholder ('<string>', 0, False) for a scalar type; and None for
        a missing or unrecognised type.
    """
    if not isinstance(schema, dict) or _depth > 4:
        return None
    if "enum" in schema and schema["enum"]:
        return schema["enum"][0]
    if schema.get("default") is not None:
        return schema["default"]
    for combiner in ("oneOf", "anyOf"):
        if schema.get(combiner):
            return example_from_schema(schema[combiner][0], _depth + 1)
    schema_type = schema.get("type")
    if schema_type == "object" or "properties" in schema:
        required = set(schema.get("required") or [])
        props = schema.get("properties") or {}
        keys = [k for k in props if k in required] or list(props)[:4]
        return {k: example_from_schema(props[k], _depth + 1) for k in keys}
    if schema_type == "array":
        return [example_from_schema(schema.get("items"), _depth + 1)]
    return {
        "string": "<string>", "integer": 0, "number": 0,
        "boolean": False,
    }.get(schema_type, None)


def compact_parameter(param: Dict[str, Any], document: Dict[str, Any]) -> str:
    """One parameter as a single readable line.

    Between the full nested form and a bare list of names there is a whole
    useful middle ground. A model needs a filter's NAME, its type, and -- for
    an enum -- the values it accepts; it does not need the nested JSON Schema
    that carries them.

    Args:
        param: The parameter object, or a '$ref' to one.
        document: The document that refs are resolved against -- for the
            parameter itself, its schema, and an array's item schema.

    Returns:
        A line such as 'names (query, array[string], required)', followed by
        ' one of: a|b|c' when the parameter or its array items declare an
        enum. At most six enum values are shown, with '...' if more exist.
    """
    if "$ref" in param:
        param = resolve_ref(document, param["$ref"]) or param
    name = param.get("name", "?")
    where = param.get("in", "")
    schema = param.get("schema") or {}
    if "$ref" in schema:
        schema = resolve_ref(document, schema["$ref"]) or schema

    kind = schema.get("type", "")
    values = schema.get("enum")
    if kind == "array":
        items = schema.get("items") or {}
        if "$ref" in items:
            items = resolve_ref(document, items["$ref"]) or items
        kind = f"array[{items.get('type', 'object')}]"
        values = values or items.get("enum")

    parts = [f"{name} ({where}"]
    if kind:
        parts.append(f", {kind}")
    if param.get("required"):
        parts.append(", required")
    parts.append(")")
    line = "".join(parts)
    if values:
        shown = [str(v) for v in values[:6]]
        more = "..." if len(values) > 6 else ""
        line += " one of: " + "|".join(shown) + more
    return line
