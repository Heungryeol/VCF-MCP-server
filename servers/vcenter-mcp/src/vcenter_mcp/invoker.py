"""Turn an indexed Operation + user arguments into a concrete HTTP request.

Kept free of network code so the policy guard and URL construction are unit
testable without a live vCenter.
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from .schema_utils import resolve_ref
from .spec_index import Operation

_PATH_VAR = re.compile(r"\{([^}]+)\}")


def normalize_path(path: str) -> str:
    """Collapse '.' and '..' segments before any policy check.

    httpx normalizes dot segments on the wire, so a raw path like
    '/api/./vcenter/vm/vm-1/power/stop' would sail past a deny-glob and still
    reach the real endpoint. Normalizing first closes that bypass.

    Args:
        path: The path to normalize; a leading '/' is added when missing.

    Returns:
        The path with empty, '.' and '..' segments resolved, keeping a
        trailing slash when the input had one and the result is not '/'.
    """
    if not path.startswith("/"):
        path = "/" + path
    out: list = []
    for segment in path.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            if out:
                out.pop()
            continue
        out.append(segment)
    normalized = "/" + "/".join(out)
    return normalized + "/" if path.endswith("/") and normalized != "/" else normalized


# Never reachable through any tool: these hand out live vCenter session tokens.
RESERVED_PATHS = ("/api/session", "/rest/com/vmware/cis/session")


class PolicyError(PermissionError):
    """Raised when a call is blocked by the server's safety policy."""


class ValidationError(ValueError):
    """Raised when required arguments are missing or unknown."""


@dataclass
class PreparedRequest:
    """One HTTP request built from an Operation, ready for the HTTP client.

    Attributes:
        method: Upper-case HTTP verb.
        url: Absolute URL with every path placeholder already substituted.
        path_params: The substituted placeholder values, as strings.
        query: Query parameters; a list value means a repeated key.
        headers: Extra headers to send.
        body: The request body, or None.
    """

    method: str
    url: str
    path_params: Dict[str, str] = field(default_factory=dict)
    query: Dict[str, Any] = field(default_factory=dict)
    headers: Dict[str, str] = field(default_factory=dict)
    body: Optional[Any] = None

    def describe(self) -> str:
        """The request as it goes on the wire -- repeated keys for list values,
        not a Python repr of the list."""
        pairs = []
        for key, value in self.query.items():
            if isinstance(value, (list, tuple)):
                pairs.extend(f"{key}={item}" for item in value)
            else:
                pairs.append(f"{key}={value}")
        query = "&".join(pairs)
        return f"{self.method.upper()} {self.url}{'?' + query if query else ''}"


@dataclass
class Policy:
    """The safety rules this server applies before any request is sent.

    Attributes:
        read_only: When True, every mutating operation is refused.
        require_confirm: When True, a mutating call needs confirmed=True.
        deny_patterns: fnmatch globs; a matching path is refused.
        allow_patterns: fnmatch globs; when non-empty, a path must match at
            least one of them or it is refused.
    """

    read_only: bool = True
    require_confirm: bool = True
    deny_patterns: List[str] = field(default_factory=list)
    allow_patterns: List[str] = field(default_factory=list)

    def check(self, op: Operation, confirmed: bool) -> None:
        """Refuse an operation this server's policy does not permit.

        Args:
            op: The operation about to be invoked. Its full_path is
                normalized first, so '.' and '..' cannot slip past a glob.
            confirmed: Whether the caller passed confirm=true for this call.

        Returns:
            None, when the call is permitted.

        Raises:
            PolicyError: In this order, whichever applies first -- the path
                is under RESERVED_PATHS, which hand out vCenter session
                tokens and are permanently blocked; allow_patterns is
                non-empty and the path matches none of its globs; the path
                matches one of the deny_patterns globs; the operation is
                mutating while read_only is set; or the operation is mutating
                and require_confirm is set while confirmed is False.
        """
        normalized = normalize_path(op.full_path)
        if any(normalized.startswith(reserved) for reserved in RESERVED_PATHS):
            raise PolicyError(
                f"{normalized} is permanently blocked: it issues vCenter session "
                "tokens. The server manages its own session."
            )
        if self.allow_patterns and not any(
            fnmatch.fnmatch(normalized, pattern) for pattern in self.allow_patterns
        ):
            raise PolicyError(
                f"{op.path} is not in VC_ALLOW_PATHS; this server only exposes "
                f"{', '.join(self.allow_patterns)}"
            )
        for pattern in self.deny_patterns:
            if fnmatch.fnmatch(normalized, pattern):
                raise PolicyError(f"{op.path} is blocked by VC_DENY_PATHS ({pattern})")
        if op.is_mutating:
            if self.read_only:
                raise PolicyError(
                    f"{op.method.upper()} {op.path} is a mutating call and this "
                    "server runs in read-only mode (VC_READ_ONLY=true). Ask the "
                    "vCenter administrator to enable writes."
                )
            if self.require_confirm and not confirmed:
                raise PolicyError(
                    f"{op.method.upper()} {op.path} changes vCenter state. "
                    "Re-issue the call with confirm=true after telling the user "
                    "exactly what will change."
                )


def _param_key(name: str) -> str:
    """Fold case, separators and a trailing plural so near-misses match."""
    key = "".join(ch for ch in str(name).lower() if ch.isalnum())
    return key[:-1] if len(key) > 3 and key.endswith("s") else key


def normalize_param_names(op, query: dict) -> dict:
    """Snap filter NAMES onto the spec's spelling.

    vCenter calls it `power_states`; a model asking for powered-on machines
    writes `power_state`. Rejecting that costs a round trip the agent runtime
    may not have left, and the correction is unambiguous: the spec declares
    exactly one parameter that folds to the same key.

    Args:
        op: The operation whose declared query parameters give the spelling.
        query: The caller's query dict; returned unchanged when empty.

    Returns:
        A new dict in which a name the spec does not declare is replaced by
        the declared parameter folding to the same key, but only when exactly
        one does; otherwise the caller's own name is kept.
    """
    if not query:
        return query
    declared = {}
    for param in op.query_params():
        declared.setdefault(_param_key(param["name"]), []).append(param["name"])
    out = {}
    for name, value in query.items():
        if name in {p["name"] for p in op.query_params()}:
            out[name] = value
            continue
        matches = declared.get(_param_key(name)) or []
        out[matches[0] if len(matches) == 1 else name] = value
    return out


def _enum_values(param: dict, document: Optional[dict] = None) -> list:
    """Enum values for a query parameter, following $ref if it takes one.

    The real vSphere spec rarely inlines an enum: `power_states` points at
    `#/components/schemas/VcenterVmPowerState`. Reading only the inline form
    finds nothing, and every filter this module could have inferred or
    corrected is silently skipped.

    Args:
        param: The query parameter object to read values from.
        document: The document $refs resolve against; without it a $ref
            yields no values.

    Returns:
        The string enum values, taken from the schema, else from its array
        items, else from the description prose; empty when none are found.
    """
    def deref(node: Any, depth: int = 0) -> dict:
        """Follow a chain of $refs, at most six hops deep.

        Args:
            node: A schema node that may itself be a '$ref'.
            depth: How many hops were already followed.

        Returns:
            The resolved dict, or {} when it cannot be resolved.
        """
        while isinstance(node, dict) and "$ref" in node and depth < 6:
            if document is None:
                return {}
            resolved = resolve_ref(document, node["$ref"])
            if resolved is None:
                return {}
            node, depth = resolved, depth + 1
        return node if isinstance(node, dict) else {}

    schema = deref(param.get("schema") or {})
    values = schema.get("enum")
    if isinstance(values, list):
        return [v for v in values if isinstance(v, str)]
    items = deref(schema.get("items") or {})
    values = items.get("enum")
    if isinstance(values, list):
        return [v for v in values if isinstance(v, str)]
    return _enum_from_description(param.get("description"))


# vSphere's own spec documents accepted values in prose rather than in an
# `enum`, as a markdown list under "Possible values:". Nothing machine
# readable declares them, so read the prose -- otherwise power_states looks
# like free text and every filter this module could apply is skipped.
_DOC_ENUM = re.compile(r"`([A-Z][A-Z0-9_]{2,})`")


def _enum_from_description(description: Any) -> list:
    """Read enum values out of the backtick-quoted names in prose.

    Args:
        description: The parameter description. A non-string, or text with no
            backtick, yields nothing; scanning starts at "possible value"
            when that phrase appears.

    Returns:
        The UPPER_SNAKE names found, in order and without duplicates.
    """
    if not isinstance(description, str) or "`" not in description:
        return []
    text = description
    marker = text.lower().find("possible value")
    if marker != -1:
        text = text[marker:]
    seen, out = set(), []
    for value in _DOC_ENUM.findall(text):
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _enum_key(value: str) -> str:
    """Fold one enum value to lowercase alphanumerics for loose comparison."""
    return "".join(ch for ch in str(value).lower() if ch.isalnum())


def normalize_enums(op, query: dict,
                    document: Optional[dict] = None) -> dict:
    """Snap filter values onto the exact spelling the spec declares.

    A model asked for powered-on VMs sends `power_states=poweredOn`; vCenter
    calls it POWERED_ON and answers 400. The model then spends its remaining
    turns re-reading the schema. The spec already carries the accepted values,
    so match case- and separator-insensitively and substitute the real one.

    Args:
        op: The operation whose query parameters declare the accepted values.
        query: The caller's query dict; returned unchanged when empty.
        document: The document used to resolve $ref'd enum schemas.

    Returns:
        A copy of query in which each string value -- or each item of a list
        value -- is replaced by the declared spelling it folds to. Values
        with no match, and parameters with no enum, are left untouched.
    """
    if not query:
        return query
    by_name = {p["name"]: p for p in op.query_params()}
    out = dict(query)
    for name, value in query.items():
        allowed = _enum_values(by_name.get(name) or {}, document)
        if not allowed:
            continue
        lookup = {_enum_key(v): v for v in allowed}

        def fix(item):
            """Return the declared spelling of one value, else the value."""
            if isinstance(item, str):
                return lookup.get(_enum_key(item), item)
            return item

        out[name] = ([fix(v) for v in value] if isinstance(value, list)
                     else fix(value))
    return out


def _enum_variants(value: str) -> list:
    """Spellings a person (or a model) might write for one enum value.

    POWERED_OFF is what the spec says; "power off" is what gets typed. Drop a
    trailing -ed from each word and accept that form too, which also covers
    SUSPENDED -> suspend and CONNECTED -> connect.

    Args:
        value: One enum value, split on '_' and '-'.

    Returns:
        Lowercase spellings with the words glued together, e.g. 'poweredoff'
        and 'poweroff'; capped at eight to keep the fan-out trivial.
    """
    words = [w for w in str(value).replace("-", "_").split("_") if w]
    if not words:
        return []
    forms = [[w.lower()] + ([w.lower()[:-2]]
                            if len(w) > 4 and w.lower().endswith("ed") else [])
             for w in words]
    out = [""]
    for choices in forms:
        out = [prefix + choice for prefix in out for choice in choices]
        if len(out) > 8:                      # keep the fan-out trivial
            out = out[:8]
    return out


_MAX_ENUM_GAP = 2       # words allowed between "power" and "off"


def _enum_word_forms(value: str) -> list:
    """Per-word spellings of one enum value, in order.

    POWERED_OFF -> [{"powered", "power"}, {"off"}].  Same -ed trimming as
    _enum_variants, but kept per word so the words can be matched separately.

    Args:
        value: One enum value, split on '_' and '-'.

    Returns:
        One set of accepted spellings per word, in the value's own word order.
    """
    words = [w for w in str(value).replace("-", "_").split("_") if w]
    forms = []
    for word in words:
        low = word.lower()
        alts = {low}
        if len(low) > 4 and low.endswith("ed"):
            alts.add(low[:-2])
        forms.append(alts)
    return forms


def _matches_spaced(value: str, tokens: list) -> bool:
    """True when the enum's words appear as separate words, nearly adjacent.

    "list virtual machines with power state off" carries POWERED_OFF, but not
    as one run of characters -- "state" sits between "power" and "off", so the
    glued-together match in _enum_variants misses it and the filter is lost.
    Match word by word instead, in order, allowing a small gap.  Every word
    must be a whole token, so "off" never matches inside "office".

    Args:
        value: The enum value to look for.
        tokens: The request sentence split into lowercase word tokens.

    Returns:
        True when every word of the value matches a whole token, in order,
        with at most _MAX_ENUM_GAP tokens between consecutive matches.
        Always False for a single-word value, which the substring test in
        _enum_variants already covers.
    """
    forms = _enum_word_forms(value)
    if len(forms) < 2:                        # single word: substring is enough
        return False
    start = 0
    for alts in forms:
        for index in range(start, len(tokens)):
            if tokens[index] in alts:
                if start and index - start > _MAX_ENUM_GAP:
                    return False
                start = index + 1
                break
        else:
            return False
    return True


def infer_filters(op, request: str,
                  document: Optional[dict] = None) -> dict:
    """Read filter values the caller left in the sentence.

    A model asked for powered-off machines writes
    request="list virtual machines with power state powered off" and leaves
    `query` empty -- so the filter never reaches vCenter, all 122 rows come
    back, and the answer is too big to use. The accepted values are in the
    spec; if one of them appears in the sentence, apply it.

    The sentence is read two ways: glued together, which catches "poweredoff"
    and "power off", and word by word, which catches "power state off".

    Args:
        op: The operation whose query parameters are scanned.
        request: The caller's sentence; an empty one yields no filters.
        document: The document used to resolve $ref'd enum schemas.

    Returns:
        {parameter name: [matched enum values]} for every query parameter
        with at least one hit; empty when nothing matches.
    """
    found = {}
    if not request:
        return found
    lowered = request.lower()
    text = "".join(ch for ch in lowered if ch.isalnum())
    tokens = [t for t in re.split(r"[^a-z0-9]+", lowered) if t]
    for param in op.query_params():
        hits = [v for v in _enum_values(param, document)
                if any(form in text for form in _enum_variants(v))
                or _matches_spaced(v, tokens)]
        if hits:
            found[param["name"]] = hits
    return found


def build_request(
    op: Operation,
    base_url: str,
    path_params: Optional[Dict[str, Any]] = None,
    query: Optional[Dict[str, Any]] = None,
    body: Optional[Any] = None,
    headers: Optional[Dict[str, str]] = None,
    strict: bool = True,
    document: Optional[Dict[str, Any]] = None,
) -> PreparedRequest:
    """Turn an Operation plus caller arguments into a concrete HTTP request.

    Args:
        op: The operation to call.
        base_url: Scheme and host the path is appended to; a trailing slash
            on it is dropped.
        path_params: Values for the '{...}' placeholders; None values are
            dropped, and the values are URL-quoted on substitution.
        query: Query parameters; None values are dropped, then names and enum
            values are snapped onto the spelling the spec declares.
        body: The request body, passed through untouched.
        headers: Extra headers, copied into the result.
        strict: When True, the query is validated against the spec.
        document: The document used to resolve $ref'd enum schemas.

    Returns:
        A PreparedRequest whose URL has every placeholder substituted, and
        whose query also carries any discriminator the spec embedded in the
        path key (e.g. '?action=start') without overwriting a caller value.

    Raises:
        ValidationError: If a path parameter declared by the spec, or written
            as a placeholder in the path, has no value. Additionally when
            strict is True: if the query holds a parameter the spec does not
            declare -- 'action' and any key embedded in the path being always
            allowed -- or omits one the spec marks required.
    """
    path_params = {k: v for k, v in (path_params or {}).items() if v is not None}
    query = {k: v for k, v in (query or {}).items() if v is not None}
    query = normalize_param_names(op, query)
    query = normalize_enums(op, query, document)

    required_path = {p["name"] for p in op.path_params()}
    declared_in_url = set(_PATH_VAR.findall(op.full_path))
    needed = required_path | declared_in_url

    missing = sorted(name for name in needed if name not in path_params)
    if missing:
        raise ValidationError(
            f"missing required path parameter(s): {', '.join(missing)} "
            f"for {op.method.upper()} {op.full_path}"
        )

    if strict:
        known_query = {p["name"] for p in op.query_params()}
        # vCenter uses `action=` as a query discriminator on many POST endpoints
        known_query |= {"action"}
        if "?" in op.full_path:
            embedded = op.full_path.split("?", 1)[1]
            known_query |= {pair.partition("=")[0] for pair in embedded.split("&")}
        unknown = sorted(set(query) - known_query)
        if unknown:
            valid = sorted(known_query - {"action"})
            raise ValidationError(
                f"unknown query parameter(s): {', '.join(unknown)}. "
                f"Valid: {', '.join(valid) if valid else '(none)'}. "
                "Pass strict=false only if the spec is known to be stale."
            )

        required_query = sorted(
            p["name"] for p in op.query_params()
            if p.get("required") and p["name"] not in query
        )
        if required_query:
            raise ValidationError(
                f"missing required query parameter(s): {', '.join(required_query)}"
            )

    url_path = op.full_path
    for name, value in path_params.items():
        url_path = url_path.replace("{" + name + "}", quote(str(value), safe=""))

    # vCenter's OpenAPI encodes action discriminators inside the path key, e.g.
    # '/vcenter/vm/{vm}/power?action=start'. Left in the URL string it collides
    # with any query parameters the caller passes -- two '?' in one URL, and
    # vCenter rejects the request.
    if "?" in url_path:
        url_path, embedded = url_path.split("?", 1)
        merged = dict(query)
        for pair in embedded.split("&"):
            if not pair:
                continue
            key, _, value = pair.partition("=")
            merged.setdefault(key, value)
        query = merged

    return PreparedRequest(
        method=op.method.upper(),
        url=f"{base_url.rstrip('/')}{url_path}",
        path_params={k: str(v) for k, v in path_params.items()},
        query=query,
        headers=dict(headers or {}),
        body=body,
    )
