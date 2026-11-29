"""OpenAPI ingestion + search index.

This module is deliberately free of any MCP / network dependency so the hard
parts (parsing 1000+ vCenter operations, ranking them, flattening $refs) can be
unit-tested on their own.

Design note
-----------
The vSphere Automation API has well over a thousand operations. Exposing one
MCP tool per operation blows up the model's tool list, so instead we index every
operation here and expose a handful of *meta tools* (search / describe / invoke)
that read this index at call time.
"""
from __future__ import annotations

import json
import math
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover - yaml is a hard runtime dep
    yaml = None

HTTP_METHODS = ("get", "put", "post", "delete", "patch", "head", "options")
SAFE_METHODS = {"get", "head", "options"}

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SPLIT = re.compile(r"[^a-zA-Z0-9]+")
_PARAM_SEGMENT = re.compile(r"^\{.*\}$")

# Words that mean "give me the collection", in either language.
LIST_INTENT = {
    "list", "all", "every", "many", "each",
    "목록", "리스트", "전부", "모든", "몇", "개수", "보여",
}

# ...and the opposite: the user naming ONE object. Penalising every path that
# takes an identifier made the collection endpoints unbeatable, so "get the
# details of a specific VM" could not reach /vcenter/vm/{vm} at all.
ID_INTENT = {
    "detail", "specific", "single", "individual", "one", "id", "identifier",
    "상세", "특정", "단일", "하나", "개별",
}

# An object id as a person would paste it. vCenter used MOIDs (vm-25051);
# Operations identifies objects by UUID, and its auth token is itself a pair of
# UUIDs joined by "::". Recognise a bare UUID so a query that pastes one is
# treated as "already have the id" rather than a name to resolve.
_MOID = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE)

# Field weights used when scoring a search hit.
FIELD_WEIGHTS = {
    "op_id": 3.0,
    "path": 2.5,
    "tags": 2.0,
    "summary": 2.0,
    "description": 1.0,
}


# Korean query support.
#
# The index is built from an English OpenAPI spec, so a Hangul token can never
# match anything. In practice the agent translates intent into an English
# `query`, but if it ever passes Korean through verbatim the search returns
# nothing. This dictionary is the safety net: Korean terms are matched as
# SUBSTRINGS of the raw query (not as tokens) so attached particles --
# "가상머신의", "목록을", "꺼줘" -- still hit. Longest match wins.
KO_TERMS = {
    # ── objects (VCF Operations 의 핵심 객체) ──
    "리소스": "resource", "자원": "resource", "오브젝트": "resource object",
    "객체": "resource object", "대상": "resource",
    "가상머신": "resource virtual machine vm", "브이엠": "resource vm",
    "호스트": "resource host system", "클러스터": "resource cluster",
    "데이터스토어": "resource datastore", "월드": "resource",
    "어댑터": "adapter", "어댑터종류": "adapterkind", "어댑터카인드": "adapterkind",
    "컬렉터": "collector", "수집기": "collector",
    "알림": "alert", "알람": "alert", "경보": "alert", "얼럿": "alert",
    "증상": "symptom", "심톰": "symptom",
    "추천": "recommendation", "권고": "recommendation", "권장": "recommendation",
    "정책": "policy", "폴리시": "policy",
    "메트릭": "metric stat", "지표": "metric stat", "스탯": "stat metric",
    "통계": "stat statistics", "성능": "metric stat performance",
    "슈퍼메트릭": "supermetric", "수퍼메트릭": "supermetric",
    "속성": "property", "프로퍼티": "property",
    "심볼릭": "symptom", "정의": "definition",
    "알림정의": "alertdefinition", "증상정의": "symptomdefinition",
    "리포트": "report", "보고서": "report", "레포트": "report",
    "대시보드": "dashboard", "뷰": "view",
    "최적화": "optimization", "옵티마이제이션": "optimization",
    "워크로드": "workload placement", "배치": "placement workload",
    "용량": "capacity", "비용": "cost chargeback", "차지백": "chargeback",
    "과금": "chargeback billing cost", "청구": "billing chargeback",
    "애플리케이션": "application", "어플리케이션": "application", "앱": "application",
    "솔루션": "solution", "관리팩": "solution management pack", "매니지먼트팩": "solution",
    "통합": "integration", "인테그레이션": "integration",
    "자격증명": "credential", "크리덴셜": "credential", "인증정보": "credential",
    "인증서": "certificate", "써티피케이트": "certificate",
    "사용자": "user account", "계정": "account user", "유저": "user",
    "그룹": "group usergroup", "역할": "role", "권한": "privilege permission role",
    "롤": "role", "인증소스": "authsource", "auth source": "authsource",
    "감사": "audit", "이벤트": "event", "작업": "task", "태스크": "task",
    "워크플로우": "workflow", "워크플로": "workflow", "요청": "request",
    "알림플러그인": "alertplugin", "플러그인": "plugin",
    "알림규칙": "alert rule", "규칙": "rule",
    "유지보수": "maintenance", "점검": "maintenance schedule",
    "라이선스": "license", "라이센스": "license",
    "노티피케이션": "notification", "통지": "notification",
    "발견": "finding", "파인딩": "finding",
    "배포": "deployment", "디플로이먼트": "deployment",
    "로그": "log", "설정": "configuration config settings", "구성": "configuration config",
    "액션": "action", "동작정의": "actiondefinition",
    # ── actions ──
    "목록": "list", "리스트": "list", "조회": "get list", "가져와": "get retrieve",
    "보여": "list get", "알려": "get", "확인": "get status",
    "생성": "create", "만들": "create", "추가": "create add",
    "삭제": "delete", "제거": "delete remove", "지워": "delete",
    "수정": "update modify", "변경": "update", "업데이트": "update",
    "실행": "run execute", "시작": "start begin",
    "활성화": "enable", "비활성화": "disable", "켜": "enable",
    "끄": "disable", "취소": "cancel", "릴리스": "release",
    # ── attributes ──
    "이름": "name", "상태": "state status", "정보": "info",
    "상세": "detail info", "특정": "specific", "단일": "single",
    "개별": "individual", "전체": "all",
    "버전": "version", "개수": "count", "크기": "size",
    "시간": "time", "연결": "connection connect",
    "헬스": "health", "상태점검": "health status", "요약": "summary",
    "관계": "relationship", "부모": "parent", "자식": "child",
    "심각도": "severity criticality", "우선순위": "priority",
    "활성": "active", "위험": "risk", "효율": "efficiency",
}

_KO_KEYS = sorted(KO_TERMS, key=len, reverse=True)


def expand_korean(text: str) -> List[str]:
    """Map Korean terms in a raw query to the English tokens the index holds.

    Args:
        text: The raw query. Matching runs against substrings of the
            lowercased text rather than tokens, so attached particles still
            hit; where two entries overlap, the longer one wins.

    Returns:
        The English tokens of every matched term, in match order. Empty when
        the text is empty or holds no known Korean term.
    """
    if not text:
        return []
    lowered = text.lower()
    out: List[str] = []
    matched_spans: List[Tuple[int, int]] = []
    for key in _KO_KEYS:
        start = 0
        while True:
            idx = lowered.find(key, start)
            if idx < 0:
                break
            span = (idx, idx + len(key))
            # longest-match-wins: skip a key already covered by a longer one
            if not any(a <= span[0] and span[1] <= b for a, b in matched_spans):
                matched_spans.append(span)
                out.extend(KO_TERMS[key].split())
            start = idx + 1
    return out


# Domain synonyms: users say "power off a VM", the spec says "stop".
SYNONYMS = {
    # Operations groups its telemetry under a few canonical nouns. A query that
    # says "virtual machine" or "vm" has to reach the token "resource", because
    # in Operations every monitored thing -- VM, host, datastore -- is a
    # resource; the object-specific word only appears inside adapter/resource
    # kind names, not in the high-traffic /api/resources paths.
    "vm": ["resource", "virtualmachine"],
    "vms": ["resource", "vm"],
    "virtual": ["resource"],
    "machine": ["resource"],
    "machines": ["resource"],
    "host": ["resource", "system"],
    "hosts": ["resource", "host"],
    "datastore": ["resource"],
    "object": ["resource"],
    "objects": ["resource"],
    "inventory": ["resource", "resources"],
    # alerts / symptoms / recommendations travel together
    "alarm": ["alert"],
    "alarms": ["alert", "alerts"],
    "alert": ["alerts"],
    "symptom": ["symptoms"],
    "recommendation": ["recommendations"],
    "recommend": ["recommendation"],
    # metrics / stats are the same thing in this API
    "metric": ["stat", "stats", "statkey"],
    "metrics": ["stat", "stats"],
    "stat": ["metric", "stats"],
    "stats": ["stat", "metric"],
    "performance": ["stat", "metric"],
    "supermetric": ["supermetrics"],
    # adapters / collectors / solutions
    "adapter": ["adapterkind", "adapters"],
    "adapters": ["adapter"],
    "collector": ["collectors"],
    "solution": ["solutions", "managementpack"],
    "integration": ["integrations"],
    # cost / chargeback
    "cost": ["chargeback", "billing"],
    "chargeback": ["cost", "billing"],
    "billing": ["chargeback", "cost"],
    "capacity": ["optimization"],
    # policies / definitions
    "policy": ["policies"],
    "definition": ["definitions"],
    "report": ["reports", "reportdefinition"],
    # accounts / access
    "user": ["users", "account"],
    "group": ["usergroup", "groups"],
    "credential": ["credentials"],
    "cert": ["certificate", "tls"],
    # generic verbs (product independent)
    "delete": ["remove", "destroy"],
    "remove": ["delete"],
    "create": ["add"],
    "list": ["get", "enumerate"],
    "update": ["modify", "reconfigure"],
    "enable": ["activate"],
    "disable": ["deactivate"],
}

def singular(token: str) -> str:
    """Crude English de-pluralisation -- enough to match 'clusters' to the
    /cluster endpoint without pulling in a stemming dependency.

    Args:
        token: A single token, normally already lowercased.

    Returns:
        The de-pluralised token, or the token unchanged when it is four
        characters or shorter, or ends in 'ss'.
    """
    if len(token) > 3:
        if token.endswith("ies"):
            return token[:-3] + "y"
        if token.endswith("ses") or token.endswith("xes"):
            return token[:-2]
        if token.endswith("s") and not token.endswith("ss"):
            return token[:-1]
    return token


def tokenize(text: str) -> List[str]:
    """Lowercase word tokens, with camelCase and dotted names split apart.

    Args:
        text: Any text; empty input yields an empty list.

    Returns:
        The lowercase tokens in source order, with separators discarded.
    """
    if not text:
        return []
    text = _CAMEL.sub(" ", text)
    return [t.lower() for t in _SPLIT.split(text) if t]


def server_base_path(document: Dict[str, Any]) -> str:
    """The path prefix an OpenAPI document's paths are relative to.

    A spec whose servers entry is 'https://{server}/api' lists its paths
    WITHOUT that prefix. Ignoring the servers block sends those calls to the
    wrong URL and vCenter answers 404 -- with nothing in the error to say the
    prefix was the problem.

    Args:
        document: A parsed OpenAPI document; its 'servers' list is scanned in
            order and the first usable entry wins.

    Returns:
        The path prefix without a trailing slash, e.g. '/api'. Empty string
        when there is no servers block, or every candidate URL has no path or
        still contains an unresolved '{template}' segment.
    """
    for server in (document.get("servers") or []):
        url = (server or {}).get("url") or ""
        if not url:
            continue
        if url.startswith("/"):
            path = url
        else:
            rest = url.split("://", 1)[-1]
            slash = rest.find("/")
            path = rest[slash:] if slash >= 0 else ""
        path = path.rstrip("/")
        if path and "{" not in path:      # unresolvable template: skip
            return path
    return ""


@dataclass
class Operation:
    """One HTTP operation -- a method plus a path -- taken from a spec.

    The declared fields mirror the spec entry the operation was parsed from.
    The derived properties below (full_path, segments, leaf, category, ...)
    are what the search ranking and the describe/invoke tools actually read.
    """

    op_id: str                       # canonical, always unique
    method: str                      # lowercase http verb
    path: str                        # as written in the spec/{vm}
    spec_name: str                   # which spec file it came from
    summary: str = ""
    description: str = ""
    tags: List[str] = field(default_factory=list)
    operation_id: str = ""           # original operationId from the spec
    parameters: List[Dict[str, Any]] = field(default_factory=list)
    request_body: Optional[Dict[str, Any]] = None
    responses: Dict[str, Any] = field(default_factory=dict)
    deprecated: bool = False
    base_path: str = ""              # from the spec's servers block

    @property
    def full_path(self) -> str:
        """The path to actually request.

        Returns:
            The spec path with the server base prefix prepended, or the path
            unchanged when it already starts with that prefix.
        """
        if self.base_path and not self.path.startswith(self.base_path + "/"):
            return self.base_path + self.path
        return self.path

    @property
    def segments(self) -> List[str]:
        """Path segments with the base prefix and any parameters removed.

        Returns:
            The literal segments of full_path, with any query string, a
            leading 'api' or 'rest', and every '{param}' segment dropped.
        """
        parts = [p for p in self.full_path.split("?")[0].split("/") if p]
        if parts and parts[0] in ("api", "rest"):
            parts = parts[1:]
        return [p for p in parts if not _PARAM_SEGMENT.match(p)]

    @property
    def takes_identifiers(self) -> bool:
        """True when the path contains a '{param}' placeholder."""
        return "{" in self.full_path

    @property
    def leaf(self) -> str:
        """The last meaningful segment -- what the endpoint is *about*.

        Returns:
            The final entry of `segments`, or '' when there is none.
        """
        parts = self.segments
        return parts[-1] if parts else ""

    @property
    def category(self) -> str:
        """Dotted namespace derived from the URL, e.g. vcenter.vm.power.

        Returns:
            The first three literal path segments joined by dots, ignoring a
            leading 'api' or 'rest' and any '{param}' segment; 'root' when no
            such segment exists.
        """
        parts = [p for p in self.full_path.split("/") if p and not p.startswith("{")]
        if parts and parts[0] in {"api", "rest"}:
            parts = parts[1:]
        return ".".join(parts[:3]) or "root"

    @property
    def is_mutating(self) -> bool:
        """True when the HTTP method can change server state.

        Returns:
            False for the read-only verbs in SAFE_METHODS, True otherwise.

        예외: VCF Operations 는 복잡한 조건 검색을 POST 로 받는다(조건을 URL
        파라미터로 못 담기 때문). `/query` 로 끝나는 POST, 그리고 `stats`/
        `statkeys` 조회 POST 는 이름과 달리 아무것도 바꾸지 않는 읽기다. 이걸
        mutating 으로 두면 읽기 전용 모드에서 알림·통계 조회가 통째로 막힌다.
        그래서 이 좁은 패턴만 읽기로 취급한다 -- 확신할 수 있는 것만.
        """
        if self.method not in SAFE_METHODS:
            path = (self.full_path or self.path or "").lower()
            if self.method == "post" and (
                path.endswith("/query")
                or path.endswith("/stats")
                or path.endswith("/stats/latest")
                or path.endswith("/stats/topn")
            ):
                return False
        return self.method not in SAFE_METHODS

    def path_params(self) -> List[Dict[str, Any]]:
        """The parameters this operation takes in the URL path.

        Returns:
            The raw parameter objects whose 'in' is 'path'.
        """
        return [p for p in self.parameters if p.get("in") == "path"]

    def query_params(self) -> List[Dict[str, Any]]:
        """The parameters this operation takes in the query string.

        Returns:
            The raw parameter objects whose 'in' is 'query'.
        """
        return [p for p in self.parameters if p.get("in") == "query"]

    def header_params(self) -> List[Dict[str, Any]]:
        """The parameters this operation takes as request headers.

        Returns:
            The raw parameter objects whose 'in' is 'header'.
        """
        return [p for p in self.parameters if p.get("in") == "header"]

    def brief(self) -> Dict[str, Any]:
        """One search hit, kept small.

        Tool-calling platforms cap a tool result far below a model's context
        window, so every field here costs search breadth. Flags are emitted
        only when true rather than as always-present false values.

        Returns:
            A dict with 'op_id', 'method' (uppercased) and 'path', plus
            'summary' (first line, capped at 100 characters) when there is
            one, and the 'mutating' / 'deprecated' keys only when they hold.
        """
        out: Dict[str, Any] = {
            "op_id": self.op_id,
            "method": self.method.upper(),
            "path": self.full_path,
        }
        summary = (self.summary or self.description or "").split("\n")[0].strip()
        if summary:
            out["summary"] = summary[:100]
        if self.is_mutating:
            out["mutating"] = True
        if self.deprecated:
            out["deprecated"] = True
        return out


# 질문의 뜻을 담은 낱말 중 이 경로가 설명하는 비율. search() 안에서 점수 가중치로
# 쓰던 계산을 밖에서도 쓸 수 있게 뽑아낸 것이다. 0 이면 그 경로는 질문과 아무 관계가
# 없다는 뜻이고, 검색이 그냥 가장 덜 나쁜 것을 집어 온 상황이다.
_COVERAGE_STOP = {"a", "an", "the", "of", "in", "on", "for", "to", "and", "or",
                  "me", "any", "are", "is", "there", "do", "does", "have", "has",
                  "with", "about", "please"}

# 어느 경로에나 있는 구조적인 낱말. 이것만 겹쳤다면 주제가 맞은 것이 아니다.
# "quantum flux capacitor status" 가 /vcenter/deployment/size/status 를 불렀던
# 이유가 이것이다. status 하나가 겹쳤을 뿐 나머지는 아무 관계가 없었다.
_GENERIC = {"status", "info", "information", "detail", "state", "summary",
            "data", "value", "type", "setting", "config", "configuration"}


def term_coverage(op, query: str) -> float:
    """Fraction of the query's meaningful terms that a path's segments cover.

    Args:
        op: The operation to measure; only its `segments` are inspected.
        query: The raw user query. It is tokenized and Korean-expanded here,
            then stripped of stop words, list-intent words and the generic
            words in _GENERIC, so only subject-bearing terms are counted. A
            term also counts as covered when one of its synonyms matches.

    Returns:
        A ratio in 0.0..1.0: covered terms over meaningful terms. 1.0 when
        the query carries no meaningful term at all. 0.0 means the path is
        unrelated to the question and the search merely surfaced the least
        bad candidate.
    """
    tokens = list(tokenize(query)) + list(expand_korean(query))
    stop = {singular(w) for w in LIST_INTENT} | _COVERAGE_STOP | _GENERIC
    terms = []
    for token in tokens:
        base = singular(token)
        if base in stop or len(base) < 2:
            continue
        terms.append({base} | {singular(a) for a in SYNONYMS.get(token, ())})
    if not terms:
        return 1.0
    segment_tokens = {singular(t) for seg in op.segments for t in tokenize(seg)}
    covered = sum(1 for satisfied in terms if satisfied & segment_tokens)
    return covered / len(terms)


def _canonical_op_id(method: str, path: str) -> str:
    """Build the index's own stable id for an operation, e.g. 'get_vcenter_vm'.

    Args:
        method: The HTTP verb; lowercased and used as the id prefix.
        path: The request path. Every run of non-alphanumeric characters
            collapses to one underscore, so '/vm/{vm}' and '/vm/vm' produce
            the same id -- add_spec is what disambiguates that collision.

    Returns:
        The lowercase id string.
    """
    slug = _SPLIT.sub("_", path.strip("/"))
    slug = re.sub(r"_+", "_", slug).strip("_")
    return f"{method.lower()}_{slug}".lower()


class ApiIndex:
    """Holds every operation from one or more OpenAPI documents."""

    def __init__(self) -> None:
        """Create an empty index; specs arrive via add_spec or load_path."""
        self.operations: Dict[str, Operation] = {}
        self.specs: Dict[str, Dict[str, Any]] = {}     # spec_name -> raw document
        self._alias: Dict[str, str] = {}               # operationId / path key -> op_id
        self._postings: Dict[str, Dict[str, float]] = defaultdict(dict)
        self._doc_count = 0

    # ------------------------------------------------------------------ load
    def add_spec(self, document: Dict[str, Any], spec_name: str) -> int:
        """Index one OpenAPI document. Returns how many operations were added.

        Every method/path pair in the document becomes an Operation, alias
        keys are registered for its operationId and its 'method path'
        spellings, and the search postings map is rebuilt at the end.

        Args:
            document: The parsed OpenAPI document.
            spec_name: Label for the source spec. It is stored on every
                Operation and is used to disambiguate an op_id that collides
                with one already indexed.

        Returns:
            The number of operations added by this call.
        """
        self.specs[spec_name] = document
        base_path = server_base_path(document)
        if base_path:
            log_paths = list((document.get("paths") or {}))[:1]
            if log_paths and log_paths[0].startswith(base_path + "/"):
                base_path = ""      # already baked into the paths
        base_paths = document.get("paths") or {}
        added = 0
        for path, item in base_paths.items():
            if not isinstance(item, dict):
                continue
            shared_params = item.get("parameters", []) or []
            for method in HTTP_METHODS:
                op = item.get(method)
                if not isinstance(op, dict):
                    continue
                params = list(shared_params) + list(op.get("parameters", []) or [])
                op_id = _canonical_op_id(method, (base_path + path)
                                         if base_path else path)
                if op_id in self.operations:
                    # '/vm/{vm}' and '/vm/vm' canonicalize identically; never
                    # let the second one silently overwrite the first.
                    candidate = f"{op_id}__{spec_name}"
                    suffix = 2
                    while candidate in self.operations:
                        candidate = f"{op_id}__{spec_name}_{suffix}"
                        suffix += 1
                    op_id = candidate
                operation = Operation(
                    op_id=op_id,
                    method=method,
                    path=path,
                    spec_name=spec_name,
                    summary=(op.get("summary") or "").strip(),
                    description=(op.get("description") or "").strip(),
                    tags=list(op.get("tags") or []),
                    operation_id=op.get("operationId") or "",
                    parameters=params,
                    request_body=op.get("requestBody"),
                    responses=op.get("responses") or {},
                    deprecated=bool(op.get("deprecated")),
                    base_path=base_path,
                )
                self.operations[op_id] = operation
                if operation.operation_id:
                    self._alias.setdefault(operation.operation_id.lower(), op_id)
                self._alias.setdefault(f"{method.lower()} {path}".lower(), op_id)
                if base_path:
                    self._alias.setdefault(
                        f"{method.lower()} {base_path}{path}".lower(), op_id)
                added += 1
        self._build_postings()
        return added

    def load_path(self, source: str) -> int:
        """Load a single spec file or every spec in a directory.

        Args:
            source: A spec file path, or a directory whose .yaml/.yml/.json
                files are all loaded, in sorted filename order.

        Returns:
            The total number of operations added across the files loaded.
        """
        total = 0
        if os.path.isdir(source):
            names = sorted(
                n for n in os.listdir(source)
                if n.lower().endswith((".yaml", ".yml", ".json"))
            )
            for name in names:
                total += self._load_file(os.path.join(source, name))
        else:
            total += self._load_file(source)
        return total

    def _load_file(self, filepath: str) -> int:
        """Parse one spec file and index it under its filename stem.

        Args:
            filepath: Path to a JSON or YAML OpenAPI document.

        Returns:
            The number of operations added, or 0 when the file does not parse
            into a mapping that contains 'paths'.

        Raises:
            RuntimeError: If the file is YAML and PyYAML is not installed.
        """
        with open(filepath, "r", encoding="utf-8") as handle:
            raw = handle.read()
        document = _parse_spec(raw, filepath)
        if not isinstance(document, dict) or "paths" not in document:
            return 0
        return self.add_spec(document, os.path.splitext(os.path.basename(filepath))[0])

    # ----------------------------------------------------------------- index
    def _build_postings(self) -> None:
        """Rebuild the token -> {op_id: weight} postings map from scratch.

        Each operation's op_id, path, tags, summary and truncated description
        are tokenized, and every distinct token in a field adds that field's
        FIELD_WEIGHTS value to the operation's weight -- so a token in a
        heavier field contributes more to a search hit. Also refreshes the
        document count that search() uses for its idf term.
        """
        self._postings = defaultdict(dict)
        for op_id, op in self.operations.items():
            fields = {
                "op_id": f"{op.op_id} {op.operation_id}",
                "path": op.full_path,
                "tags": " ".join(op.tags),
                "summary": op.summary,
                "description": op.description[:600],
            }
            scores: Dict[str, float] = defaultdict(float)
            for field_name, text in fields.items():
                weight = FIELD_WEIGHTS[field_name]
                for token in set(tokenize(text)):
                    scores[token] += weight
            for token, score in scores.items():
                self._postings[token][op_id] = score
        self._doc_count = max(len(self.operations), 1)

    # ---------------------------------------------------------------- lookup
    def get(self, key: str) -> Optional[Operation]:
        """Look up one operation by id, operationId, or 'METHOD /path'.

        Args:
            key: An op_id, the spec's own operationId, a 'get /vcenter/vm'
                string, or a bare path. Matching is case-insensitive and
                whitespace-normalised, and a bare path is tried against every
                HTTP method in turn.

        Returns:
            The matching Operation, or None when nothing matches.
        """
        if not key:
            return None
        if key in self.operations:
            return self.operations[key]
        lowered = key.lower().strip()
        if lowered in self.operations:
            return self.operations[lowered]
        if lowered in self._alias:
            return self.operations[self._alias[lowered]]
        # allow "GET /api/vcenter/vm" and bare "/api/vcenter/vm"
        normalized = re.sub(r"\s+", " ", lowered)
        if normalized in self._alias:
            return self.operations[self._alias[normalized]]
        for method in HTTP_METHODS:
            candidate = f"{method} {normalized}"
            if candidate in self._alias:
                return self.operations[self._alias[candidate]]
        return None

    def categories(self, prefix: str = "", depth: int = 2) -> List[Dict[str, Any]]:
        """Group the indexed operations by their dotted category namespace.

        Args:
            prefix: Keep only categories starting with this string; an empty
                value keeps everything.
            depth: How many dotted segments of Operation.category to keep, so
                depth=1 gives 'vcenter' and depth=3 'vcenter.vm.power'.

        Returns:
            A list of {'category', 'operations', 'methods'} dicts -- the
            category name, how many operations fall under it, and the sorted
            uppercase HTTP methods it offers -- ordered by descending
            operation count, then by category name.
        """
        counts: Dict[str, int] = defaultdict(int)
        methods: Dict[str, set] = defaultdict(set)
        for op in self.operations.values():
            cat = ".".join(op.category.split(".")[:depth])
            if prefix and not cat.startswith(prefix):
                continue
            counts[cat] += 1
            methods[cat].add(op.method.upper())
        return [
            {"category": cat, "operations": counts[cat],
             "methods": sorted(methods[cat])}
            for cat in sorted(counts, key=lambda c: (-counts[c], c))
        ]

    # ---------------------------------------------------------------- search
    def search(
        self,
        query: str,
        limit: int = 25,
        method: Optional[str] = None,
        category: Optional[str] = None,
        include_mutating: bool = True,
        min_token_len: int = 1,
    ) -> List[Tuple[Operation, float]]:
        """Rank the indexed operations against a natural-language query.

        Query tokens, their Korean expansions, and their synonyms (the latter
        at 0.6 weight) are looked up in the postings map, each contributing
        field weight * idf * boost; a token of three or more characters that
        matches nothing falls back to prefix matching at half weight. The raw
        score is then reshaped: 2.5x when the path's leaf segment is the
        thing the user named, a term-coverage factor between 0.3 and 2.3, a
        divisor that grows with path depth, 0.25x for a write when the query
        asks for a collection, an identifier factor (0.12x / 2.0x / 0.75x /
        0.55x) matching the query's intent against whether the path takes an
        id, 1.6x when the whole query appears verbatim in the path, and 0.5x
        when the operation is deprecated.

        Args:
            query: Free-text query, English or Korean.
            limit: Maximum number of hits to return.
            method: If given, keep only operations with this HTTP method
                (compared case-insensitively).
            category: If given, keep only operations whose dotted category
                starts with this prefix.
            include_mutating: When False, drop every operation whose method
                is not in SAFE_METHODS.
            min_token_len: Query tokens shorter than this are not looked up.
                The camelCase split turns "vMotion"/"vDS" into a bare "v",
                which alone matched the vCenter-mapping operations; the
                query() search fallback passes 2 (#650-2).

        Returns:
            Up to `limit` (Operation, score) pairs, best first. The score is a
            relative ranking number on no fixed scale -- it is only meaningful
            against the other scores from the same call. Ties break on full
            path, then method.
        """
        tokens = [t for t in tokenize(query) if len(t) >= min_token_len]
        expanded: List[Tuple[str, float]] = [(t, 1.0) for t in tokens]
        # A Korean query tokenizes to nothing the English index can match, so
        # translate it before scoring rather than returning zero results.
        for korean_token in expand_korean(query):
            expanded.append((korean_token, 1.0))
            tokens.append(korean_token)
        for token in tokens:
            for alias in SYNONYMS.get(token, ()):
                expanded.append((alias, 0.6))

        scores: Dict[str, float] = defaultdict(float)

        for token, boost in expanded:
            postings = self._postings.get(token)
            if postings:
                idf = math.log(1 + self._doc_count / (1 + len(postings)))
                for op_id, weight in postings.items():
                    scores[op_id] += weight * idf * boost
            else:
                # prefix fallback so "snap" still finds "snapshot"
                for indexed_token, postings in self._postings.items():
                    if indexed_token.startswith(token) and len(token) >= 3:
                        idf = math.log(1 + self._doc_count / (1 + len(postings)))
                        for op_id, weight in postings.items():
                            scores[op_id] += weight * idf * 0.5 * boost

        phrase = query.lower().strip()
        # What the user is asking *about* and whether they want a collection.
        wanted = {singular(t) for t, _ in expanded}
        wants_collection = bool(wanted & {singular(w) for w in LIST_INTENT})
        wants_identifier = bool(wanted & {singular(w) for w in ID_INTENT}) \
            or bool(_MOID.search(query))
        # Naming one object wins over a generic "get me": "특정 VM 상세정보" is a
        # request for that VM, not for the collection.
        wants_collection = wants_collection and not wants_identifier

        # The terms that carry meaning, each with the synonyms that could
        # satisfy it. Coverage of THESE is what separates the endpoint the user
        # means from one that merely shares a noun with it: "power off a
        # virtual machine" is about {power, off, virtual, machine}, and only
        # /vm/{vm}/power/stop accounts for all four.
        stop_words = {singular(w) for w in LIST_INTENT} | {
            "a", "an", "the", "of", "in", "on", "for", "to", "and", "or", "me"}
        terms = []
        for token in tokens:
            base = singular(token)
            if base in stop_words or len(base) < 2:
                continue
            satisfied = {base} | {singular(a) for a in SYNONYMS.get(token, ())}
            terms.append(satisfied)

        results: List[Tuple[Operation, float]] = []
        for op_id, score in scores.items():
            op = self.operations[op_id]
            if method and op.method != method.lower():
                continue
            if category and not op.category.startswith(category):
                continue
            if not include_mutating and op.is_mutating:
                continue

            segment_tokens = {singular(t) for seg in op.segments
                              for t in tokenize(seg)}

            # The endpoint's own subject matters far more than an incidental
            # token match somewhere in a long path: /vcenter/vm IS virtual
            # machines, while /vcenter/namespace-management/virtual-machine-
            # classes merely mentions them.
            if op.leaf and singular(op.leaf) in wanted:
                score *= 2.5

            # How much of what the user actually said does this path account
            # for? A create endpoint shares the noun with "power off a virtual
            # machine" but accounts for none of the verb.
            if terms:
                covered = sum(1 for satisfied in terms
                              if satisfied & segment_tokens)
                score *= 0.3 + 2.0 * (covered / len(terms))

            # Depth still signals a side road, but coverage now carries most of
            # that weight, so the penalty can be gentler.
            depth = len(op.segments)
            score /= 1.0 + 0.30 * max(0, depth - 2)

            # You cannot answer "list the powered-off VMs" by powering one off.
            # A write is never the response to a collection question.
            if wants_collection and op.is_mutating:
                score *= 0.25

            # Whether an endpoint takes an identifier is a match or a mismatch
            # depending on what was asked -- not a fixed penalty. "list X"
            # cannot be answered by a path needing an ID; "details of THIS vm"
            # can only be answered by one.
            if op.takes_identifiers:
                if wants_collection:
                    score *= 0.12
                elif wants_identifier:
                    score *= 2.0
                else:
                    score *= 0.75
            elif wants_identifier and not wants_collection:
                score *= 0.55

            if phrase and phrase in op.full_path.lower():
                score *= 1.6
            if op.deprecated:
                score *= 0.5
            results.append((op, score))

        results.sort(key=lambda pair: (-pair[1], pair[0].full_path, pair[0].method))
        return results[:limit]

    # ------------------------------------------------------------------ misc
    def stats(self) -> Dict[str, Any]:
        """Summarize what the index currently holds.

        Returns:
            A dict with 'specs' (sorted spec names), 'operations' (total
            count), 'by_method' (count per uppercase HTTP method),
            'categories' (number of distinct categories) and 'index_tokens'
            (number of distinct tokens in the postings map).
        """
        by_method: Dict[str, int] = defaultdict(int)
        for op in self.operations.values():
            by_method[op.method.upper()] += 1
        return {
            "specs": sorted(self.specs.keys()),
            "operations": len(self.operations),
            "by_method": dict(sorted(by_method.items())),
            "categories": len({op.category for op in self.operations.values()}),
            "index_tokens": len(self._postings),
        }


def _parse_spec(raw: str, hint: str = "") -> Any:
    """Parse a spec's raw text as JSON or YAML.

    Args:
        raw: The file contents. Text whose first non-space character is '{'
            is parsed as JSON; anything else is parsed as YAML.
        hint: Filename used only to make the missing-PyYAML error readable.

    Returns:
        The parsed document -- normally a dict, but whatever the source
        contains.

    Raises:
        RuntimeError: If the text needs a YAML parser and PyYAML is missing.
    """
    stripped = raw.lstrip()
    if stripped.startswith("{"):
        return json.loads(raw)
    if yaml is None:
        raise RuntimeError(
            f"PyYAML is required to read {hint or 'YAML specs'}; pip install pyyaml"
        )
    return yaml.safe_load(raw)


def parse_spec(raw: str, hint: str = "") -> Any:
    """Public wrapper around _parse_spec for callers outside this module.

    Args:
        raw: Raw spec text, JSON or YAML.
        hint: Filename used only to make the missing-PyYAML error readable.

    Returns:
        The parsed document, normally a dict.

    Raises:
        RuntimeError: If the text needs a YAML parser and PyYAML is missing.
    """
    return _parse_spec(raw, hint)
