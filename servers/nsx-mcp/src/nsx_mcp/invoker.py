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
        path: A request path as written in the spec or by the caller, with or
            without a leading slash.

    Returns:
        The path with empty and "." segments removed and each ".." popping the
        segment before it, always starting with "/". A trailing slash on the
        input is preserved unless the whole result collapses to "/".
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


# Never reachable through any tool, whatever the policy says.
#
# The session endpoints hand out live credentials; the server opens its own
# session and no caller needs another. The trust-management tree stores
# certificates and private keys, and an agent that can read a private key can
# leak it into a chat transcript -- there is no read-only version of that
# mistake.
RESERVED_PATHS = ("/api/session/create", "/api/session/destroy",
                  "/api/v1/trust-management/certificates",
                  "/api/v1/trust-management/principal-identities",
                  "/policy/api/v1/infra/certificates")


class PolicyError(PermissionError):
    """Raised when a call is blocked by the server's safety policy."""


class ValidationError(ValueError):
    """Raised when required arguments are missing or unknown."""


@dataclass
class PreparedRequest:
    """One HTTP request, fully resolved and ready for `ApiClient.send`.

    Attributes:
        method: Upper-case HTTP verb.
        url: Absolute URL, with path parameters already substituted.
        path_params: The values that were substituted, as strings, kept for
            logging and for echoing back to the caller.
        query: Query parameters; a list or tuple value is sent as a repeated
            key.
        headers: Extra request headers. The session header and a JSON
            Content-Type are added by `ApiClient.send`, not here.
        body: JSON body, or None for a request that has none.
    """

    method: str
    url: str
    path_params: Dict[str, str] = field(default_factory=dict)
    query: Dict[str, Any] = field(default_factory=dict)
    headers: Dict[str, str] = field(default_factory=dict)
    body: Optional[Any] = None

    def describe(self) -> str:
        """The request as it goes on the wire -- repeated keys for list values,
        not a Python repr of the list.

        Returns:
            A single "METHOD url?a=1&a=2" line, with the "?" omitted when there
            is no query. List and tuple values are expanded into one repeated
            key each, matching what httpx actually sends.
        """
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
    """The safety rules an Operation has to clear before it can be called.

    Attributes:
        read_only: When True, every mutating operation is refused outright.
        require_confirm: When True, a mutating call needs the caller to have
            confirmed it first.
        deny_patterns: fnmatch globs; a normalized path matching any of them is
            refused.
        allow_patterns: fnmatch globs; when non-empty, a path must match at
            least one of them or it is refused.
    """

    read_only: bool = True
    require_confirm: bool = True
    deny_patterns: List[str] = field(default_factory=list)
    allow_patterns: List[str] = field(default_factory=list)

    def check(self, op: Operation, confirmed: bool) -> None:
        """Raise unless `op` may be called under this policy; else return None.

        Args:
            op: The indexed operation. Its `full_path` is normalized before
                every pattern test -- see `normalize_path` -- and its
                `is_mutating` flag decides whether the write rules apply.
            confirmed: Whether the caller passed confirm=true. Only consulted
                for a mutating call when `require_confirm` is set.

        Raises:
            PolicyError: For a RESERVED_PATHS session endpoint (always
                blocked), a path outside `allow_patterns`, a path matching a
                deny pattern, a mutating call while `read_only`, or an
                unconfirmed mutating call. Each message says what the caller
                should do next.
        """
        normalized = normalize_path(op.full_path)
        if any(normalized.startswith(reserved) for reserved in RESERVED_PATHS):
            raise PolicyError(
                f"{normalized} is permanently blocked: it hands out session "
                "credentials or private key material. The server manages its "
                "own session, and keys never travel through a tool."
            )
        if self.allow_patterns and not any(
            fnmatch.fnmatch(normalized, pattern) for pattern in self.allow_patterns
        ):
            raise PolicyError(
                f"{op.path} is not in NSX_ALLOW_PATHS; this server only exposes "
                f"{', '.join(self.allow_patterns)}"
            )
        for pattern in self.deny_patterns:
            if fnmatch.fnmatch(normalized, pattern):
                raise PolicyError(f"{op.path} is blocked by NSX_DENY_PATHS ({pattern})")
        if op.is_mutating:
            if self.read_only:
                raise PolicyError(
                    f"{op.method.upper()} {op.path} is a mutating call and this "
                    "server runs in read-only mode (NSX_READ_ONLY=true). Ask "
                    "the NSX administrator to enable writes."
                )
            if self.require_confirm and not confirmed:
                raise PolicyError(
                    f"{op.method.upper()} {op.path} changes NSX configuration. "
                    "Re-issue the call with confirm=true after telling the user "
                    "exactly what will change."
                )


def _param_key(name: str) -> str:
    """Fold case, separators and a trailing plural so near-misses match.

    Args:
        name: A parameter name, as declared by the spec or written by the
            caller.

    Returns:
        Only the lowercase alphanumerics of the name, with a trailing "s"
        dropped when more than three characters remain -- so "power_states",
        "powerState" and "power_state" all fold to "powerstate".
    """
    key = "".join(ch for ch in str(name).lower() if ch.isalnum())
    return key[:-1] if len(key) > 3 and key.endswith("s") else key


def normalize_param_names(op, query: dict) -> dict:
    """Snap filter NAMES onto the spec's spelling.

    vCenter calls it `power_states`; a model asking for powered-on machines
    writes `power_state`. Rejecting that costs a round trip the agent runtime
    may not have left, and the correction is unambiguous: the spec declares
    exactly one parameter that folds to the same key.

    Args:
        op: The operation whose `query_params()` supply the declared spellings.
        query: The caller's query parameters; values are never touched.

    Returns:
        A dict with the same values, re-keyed to the spec's spelling wherever a
        name folds (via `_param_key`) to exactly one declared parameter. Names
        already spelled as the spec declares them, and names that fold to zero
        or to several declared parameters, are left as the caller wrote them.
        An empty query is returned unchanged.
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
        param: One OpenAPI parameter object.
        document: The full spec document, needed to follow a "$ref". Without
            it, a referenced schema resolves to nothing and yields no values.

    Returns:
        The string enum values declared on the parameter's schema, or on its
        `items` schema for an array parameter, falling back to the values
        parsed out of the description prose. Empty when nothing is found.
    """
    def deref(node: Any, depth: int = 0) -> dict:
        """Follow "$ref" links (at most six hops) down to a concrete schema."""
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
    """Read accepted values out of vSphere's "Possible values:" prose.

    Args:
        description: A parameter description. Anything that is not a string
            containing a backtick yields no values.

    Returns:
        The backticked SHOUTY_CASE tokens, de-duplicated and in the order they
        appear. When the phrase "possible value" occurs, only the text from
        there onwards is read, so unrelated backticked words above it are
        ignored.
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
    """Fold an enum value to lowercase alphanumerics for loose matching.

    Args:
        value: A spec enum value, or the caller's spelling of one.

    Returns:
        Only the lowercase alphanumerics, so "poweredOn", "powered_on" and
        "POWERED_ON" all fold to "poweredon".
    """
    return "".join(ch for ch in str(value).lower() if ch.isalnum())


def normalize_enums(op, query: dict,
                    document: Optional[dict] = None) -> dict:
    """Snap filter values onto the exact spelling the spec declares.

    A model asked for powered-on VMs sends `power_states=poweredOn`; vCenter
    calls it POWERED_ON and answers 400. The model then spends its remaining
    turns re-reading the schema. The spec already carries the accepted values,
    so match case- and separator-insensitively and substitute the real one.

    Args:
        op: The operation whose declared query parameters carry the enums.
        query: The caller's query parameters. Names should already have been
            put right by `normalize_param_names`, since an unknown name has no
            declared enum to match against.
        document: The full spec document, handed to `_enum_values` so "$ref"-ed
            enums resolve.

    Returns:
        A copy of `query` in which every string value that folds (via
        `_enum_key`) to a declared enum value is replaced by that value's exact
        spelling; list values are fixed element by element. Parameters with no
        discoverable enum, and values that fold to nothing, are left alone. An
        empty query is returned unchanged.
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
            """Swap one value for the spec's spelling; non-strings pass on."""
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
        value: One enum value, e.g. "POWERED_OFF".

    Returns:
        The lowercase glued-together spellings ("poweredoff", "poweroff", ...),
        capped at eight so the fan-out stays trivial. Empty when the value has
        no words. Meant to be tested against a sentence with its own
        separators stripped out.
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
        value: One enum value, e.g. "POWERED_OFF".

    Returns:
        One set of accepted lowercase spellings per word, in the value's own
        word order. Empty when the value has no words.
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
        value: The enum value to look for, e.g. "POWERED_OFF".
        tokens: The caller's sentence split into lowercase word tokens.

    Returns:
        True when every word of `value` appears as a whole token, in order,
        with at most _MAX_ENUM_GAP tokens between consecutive matches. Always
        False for a single-word value, which `_enum_variants` already covers.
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
        op: The operation whose query parameters may declare enums.
        request: The caller's sentence, read for values it mentions. An empty
            string infers nothing.
        document: The full spec document, handed to `_enum_values` so "$ref"-ed
            enums resolve.

    Returns:
        A dict of parameter name -> list of the enum values found in the
        sentence, ready to merge into a query (a parameter appears only when at
        least one of its values matched). Empty when `request` is empty or
        nothing matched.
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
    """Resolve an Operation plus caller arguments into a PreparedRequest.

    Does no network I/O: it normalizes the query, validates it against the
    spec, substitutes the path parameters, and folds any action discriminator
    embedded in the spec's path key back into the query.

    Args:
        op: The indexed operation to call.
        base_url: Scheme and host, e.g. "https://vcenter.example.com". A
            trailing slash is stripped before the path is appended.
        path_params: Values for the "{name}" placeholders in the path. None
            values are dropped, and each value is URL-quoted before it goes in.
        query: Query parameters. None values are dropped, names are snapped to
            the spec's spelling, and values to the spec's enum spelling.
        body: JSON body to send, or None for a request without one.
        headers: Extra request headers, copied onto the result. The session
            header is added later, by `ApiClient.send`.
        strict: When True (the default), reject query parameters the spec does
            not declare and require every one it marks required. Pass False
            only when the bundled spec is known to be stale.
        document: The full spec document, needed to resolve "$ref"-ed enums
            while normalizing values.

    Returns:
        A PreparedRequest with an upper-case method, an absolute URL, the
        path parameters stringified, the normalized query (including any
        discriminator lifted out of the path key), and the body as given.

    Raises:
        ValidationError: When a required path parameter is missing, or -- under
            `strict` -- when a query parameter is not declared by the spec or a
            required query parameter is absent. The message lists the valid
            names.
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
