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

# A managed object id as a person would type it: vm-25051, domain-c7, host-12.
_MOID = re.compile(
    r"\b(?:vm|host|domain-[a-z]|datastore|network|resgroup|group|dvportgroup"
    r"|datacenter|folder)-[0-9a-z]+\b", re.IGNORECASE)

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
    # objects
    "가상머신": "vm virtual machine", "가상 머신": "vm virtual machine",
    "브이엠": "vm virtual machine", "머신": "vm machine",
    "호스트": "host", "에스엑스아이": "host esxi", "esxi": "host esxi",
    "클러스터": "cluster", "데이터센터": "datacenter",
    # Written apart (#764 K-52): "데이터 센터 목록 보여줘" matched only "목록" and was asked back "무엇의 목록인지".
    "데이터 센터": "datacenter",
    "데이터스토어": "datastore", "저장소": "datastore storage",
    "스토리지": "storage datastore", "디스크": "disk",
    "네트워크": "network", "네트워킹": "networking", "포트그룹": "network portgroup",
    "분산스위치": "distributed switch dvs", "분산포트그룹": "distributed portgroup network",
    "폴더": "folder", "리소스풀": "resource pool", "자원풀": "resource pool",
    "스냅샷": "snapshot", "템플릿": "template", "라이브러리": "library content",
    "태그": "tag tagging", "어플라이언스": "appliance", "인증서": "certificate",
    # 인증서 질문은 만료일·발급자로 들어온다. 이 말들이 없으면 검색이 인증서
    # 엔드포인트를 못 집어내고, 모델은 search → describe → invoke 로 헤맨다.
    # 실환경에서 그 세 번째 호출에서 턴이 죽었다.
    "만료": "expiry expiration expires", "만료일": "expiry expiration date",
    "유효기간": "validity expiration", "발급자": "issuer issued",
    "지문": "thumbprint fingerprint", "체인": "chain",
    "서명": "signature signing", "루트": "root",
    "라이선스": "license", "라이센스": "license", "사용자": "user account",
    "계정": "account user", "권한": "privilege permission", "역할": "role",
    "알람": "alarm", "경보": "alarm", "정책": "policy", "규칙": "rule", "이벤트": "event", "작업": "task",
    "태스크": "task", "서비스": "service", "백업": "backup", "메모리": "memory",
    "씨피유": "cpu", "프로세서": "cpu processor", "게스트": "guest",
    "운영체제": "guest os", "네트워크어댑터": "ethernet nic network",
    # actions
    "목록": "list", "리스트": "list", "조회": "get list", "가져와": "get retrieve",
    "보여": "list get", "알려": "get", "확인": "get status",
    "생성": "create", "만들": "create take taking", "추가": "create add", "배포": "deploy create",
    # "만드는" is 만+드, not 만+들: a separate key, or the verb is lost.
    "만드": "create take taking",
    # "스냅샷 찍어" / "스냅샷 만드는": the KB says "take a snapshot".
    "찍": "take taking snapshot",
    "되돌": "revert reverting restore", "롤백": "revert rollback",
    "삭제": "delete", "제거": "delete remove", "지워": "delete",
    "수정": "update", "변경": "update", "업데이트": "update",
    "설정": "config settings", "구성": "config",
    "복제": "clone copy", "클론": "clone", "이관": "migrate relocate",
    "마이그레이션": "migrate relocate",
    # power
    "전원": "power", "켜": "start power poweron", "시작": "start",
    "부팅": "boot start", "꺼": "stop power off", "종료": "stop shutdown",
    "정지": "stop suspend", "중지": "stop", "일시정지": "suspend",
    "재시작": "reset restart", "재부팅": "reset reboot", "리부팅": "reset reboot",
    # attributes
    "이름": "name", "상태": "state status", "정보": "info",
    "상세": "detail info", "특정": "specific", "단일": "single",
    "개별": "individual",
    "버전": "version", "개수": "count", "용량": "capacity size",
    # Quantity words. Without these "실제 디스크 사용량" reaches only "disk",
    # and a table shedding columns keeps power_state over used_GB.
    "비율": "pct percent ratio", "퍼센트": "pct percent",
    "실사용": "used actual", "사용량": "used usage", "사용중": "used",
    "실제": "used actual",
    "할당": "provisioned allocated", "여유": "free", "남은": "free remaining",
    "크기": "size", "시간": "time", "연결": "connection connect",
    "헬스": "health", "상태점검": "health status", "요약": "summary",
    # vSAN 데이터 축소·보안. 159 2026-11-05: "중복제거를 disable 하는 방법" 이 Snapshot Service
    # 문서를 답했다. "중복제거" 가 여기 없어 그 안의 "복제"(clone copy)와 "제거"(delete remove)가
    # 따로 걸렸고, 검색어가 "delete remove clone copy" 가 되어 "스냅샷을 삭제하고 … VM을 복제할
    # 수 있습니다" 라는 문서로 갔다. 띄어 쓴 "중복 제거" 는 "복제" 가 안 걸려 맞는 문서를 찾았다 --
    # 띄어쓰기 하나로 답이 갈렸다. 긴 열쇠가 짧은 것을 덮으므로 넣는 것만으로 막힌다.
    # "압축" 은 노이즈가 아니라 신호가 없던 쪽이다: expand_korean 이 빈 목록을 돌려줘 compression
    # 이라는 낱말이 검색어에 한 번도 들어가지 않았고, 압축 질문이 중복제거 문서로 갔다.
    # vSAN data reduction and security. 159 2026-11-05: "중복제거" was not a key, so "복제" (clone copy)
    # and "제거" (delete remove) matched inside it and the query searched for the opposite of what was asked.
    # The spaced form found the right pages -- one space decided the answer. "압축" had no signal at all.
    "중복제거": "deduplication dedup", "중복 제거": "deduplication dedup",
    # "데이터 축소" 는 efficiency+reduction 으로 보낸다. 적재된 KB 23,299절에서
    # 재면 data 가 23.7%, reduction 0.1%, efficiency 1.1% 다. "data reduction" 은
    # 공백에서 쪼개져 들어가므로 23.7% 짜리 낱말 하나를 질의에 얹는 셈이고, 그것이
    # #301 의 'clone copy' 와 같은 실패 방식이다 -- 실제로 "데이터 축소 기능 설명해줘"
    # 가 57.3점에 Monitor Effective Capacity 를 2위로 올렸고, efficiency 로 바꾸면
    # 78.1점에 1·2위가 모두 space efficiency 장이 된다. "전역" -> global 은 뺐다:
    # global 이 3.9%(909절)인데 "전역" 이라는 한국어가 질문에 거의 안 나와 얻는 것이
    # 없다. 사전은 덮어쓰지 않고 더하므로, 빠진 낱말은 공짜이고 흔한 낱말이 비싸다.
    # Map to the RAREST English word that names the thing: the glossary is additive
    # (callers do tokenize(q) + expand_korean(q)), so a miss costs nothing and a
    # common token costs ranking. Measured against the loaded KB, not guessed.
    "데이터 축소": "efficiency reduction", "데이터축소": "efficiency reduction",
    "압축": "compression", "암호화": "encryption",
    "비활성화": "disable", "일시 중지": "pause", "일시중지": "pause",
}

# Words of the API list only (#443, admin QA of #446). "스토리지 정책" is storage policies (SPBM), not the datastores: "스토리지" alone is
# "storage datastore", and the datastore path tied the policy list on a Korean sentence and won on the shorter path. The longer key
# hides "스토리지" in it. The knowledge base does NOT use these: `kb.expand_korean` is the default (api=False), because
# "스토리지 정책 생성 방법" opened the PbmService Java snippet (p.9058) instead of the manual's page (p.2710) once "policy" was in.
KO_TERMS_API = {
    "스토리지 정책": "storage policy policies", "스토리지정책": "storage policy policies",
    "저장소 정책": "storage policy policies", "저장소정책": "storage policy policies",
}

_KO_KEYS = sorted(KO_TERMS, key=len, reverse=True)
_KO_TERMS_ALL = {**KO_TERMS, **KO_TERMS_API}
_KO_KEYS_API = sorted(_KO_TERMS_ALL, key=len, reverse=True)


def expand_korean(text: str, api: bool = False) -> List[str]:
    """Map Korean terms in a raw query to the English tokens the index holds.

    Args:
        text: The raw query. Keys are matched case-insensitively as
            substrings, longest first, so attached particles still hit.
        api: True from the API index's own search, which also knows `KO_TERMS_API`; the knowledge base and the other callers
            use the plain glossary.

    Returns:
        The English tokens of every matched term, in match order and possibly
        with duplicates; empty when nothing matches.
    """
    if not text:
        return []
    # A run of spaces reads as one (#764 K-52, review R805-7): the keys written apart ("데이터 센터", "가상 머신") hold a
    # single space, and "데이터  센터 목록" matched only "목록".
    lowered = re.sub(r"[ \t\u3000]{2,}", " ", text.lower())
    out: List[str] = []
    matched_spans: List[Tuple[int, int]] = []
    terms = _KO_TERMS_ALL if api else KO_TERMS
    for key in (_KO_KEYS_API if api else _KO_KEYS):
        start = 0
        while True:
            idx = lowered.find(key, start)
            if idx < 0:
                break
            span = (idx, idx + len(key))
            # longest-match-wins: skip a key already covered by a longer one
            if not any(a <= span[0] and span[1] <= b for a, b in matched_spans):
                matched_spans.append(span)
                out.extend(terms[key].split())
            start = idx + 1
    return out


# Domain synonyms: users say "power off a VM", the spec says "stop".
SYNONYMS = {
    "off": ["stop", "shutdown", "poweroff"],
    "on": ["start", "poweron"],
    "shutdown": ["stop", "off"],
    "poweroff": ["stop"],
    "poweron": ["start"],
    "reboot": ["reset", "restart"],
    "restart": ["reset", "reboot"],
    "vm": ["virtual", "machine"],
    "vms": ["vm", "virtual", "machine"],
    # ...and the other way round: the canonical endpoint is /vcenter/vm, so a
    # query saying "virtual machines" has to reach the token "vm" or it only
    # matches the verbose namespace-management paths that spell it out.
    "virtual": ["vm"],
    "machine": ["vm"],
    "machines": ["vm"],
    "esxi": ["host"],
    "server": ["host"],
    "storage": ["datastore", "disk"],
    "nic": ["ethernet", "network"],
    "snapshot": ["snapshots"],
    "delete": ["remove", "destroy"],
    "remove": ["delete"],
    "create": ["add", "deploy"],
    "deploy": ["create", "clone", "instantiate"],
    "list": ["get", "enumerate"],
    "resize": ["update", "reconfigure"],
    "folder": ["folders"],
    "tag": ["tagging", "tags"],
    "backup": ["backups"],
    "cert": ["certificate", "tls"],
}

def singular(token: str) -> str:
    """Crude English de-pluralisation -- enough to match 'clusters' to the
    /cluster endpoint without pulling in a stemming dependency."""
    if len(token) > 3:
        if token.endswith("ies"):
            return token[:-3] + "y"
        if token.endswith("ses") or token.endswith("xes"):
            return token[:-2]
        if token.endswith("s") and not token.endswith("ss"):
            return token[:-1]
    return token


# 어느 경로에나 붙는 말. leaf 가 이것이면 "그 엔드포인트의 주제" 가 아니다.
GENERIC_LEAVES = {"status", "state", "info", "detail", "summary", "current",
                  "data", "list", "config", "settings", "value", "type"}


# Product names that are camelCase in print and one word in lower or upper case: split as the camelCase one is.
_LOWER_NAMES = {"vcls": ("v", "cls")}


def tokenize(text: str) -> List[str]:
    """Lowercase word tokens, with camelCase and dotted names split apart."""
    if not text:
        return []
    text = _CAMEL.sub(" ", text)
    words = [t.lower() for t in _SPLIT.split(text) if t]
    # "vCLS" splits into v + cls, "vcls" and "VCLS" do not: the one name was two different searches (#764 K-73). Said the
    # same way on both sides, the page text and the sentence, so every spelling finds the pages "vCLS" finds.
    return [part for w in words for part in (_LOWER_NAMES.get(w) or (w,))]


def server_base_path(document: Dict[str, Any]) -> str:
    """The path prefix an OpenAPI document's paths are relative to.

    A spec whose servers entry is 'https://{server}/api' lists its paths
    WITHOUT that prefix. Ignoring the servers block sends those calls to the
    wrong URL and vCenter answers 404 -- with nothing in the error to say the
    prefix was the problem.

    Args:
        document: The parsed OpenAPI document whose 'servers' block is read.

    Returns:
        The prefix without a trailing slash, e.g. '/api'; "" when no servers
        entry yields a usable, non-templated path.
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
    """One HTTP operation (a method plus a path) taken from an OpenAPI spec.

    Built by ApiIndex.add_spec; it is the unit that search, describe and
    invoke all operate on. The field comments below say what each part holds.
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
        """The path to actually request."""
        if self.base_path and not self.path.startswith(self.base_path + "/"):
            return self.base_path + self.path
        return self.path

    @property
    def segments(self) -> List[str]:
        """Path segments with the base prefix and any parameters removed."""
        parts = [p for p in self.full_path.split("?")[0].split("/") if p]
        if parts and parts[0] in ("api", "rest"):
            parts = parts[1:]
        return [p for p in parts if not _PARAM_SEGMENT.match(p)]

    @property
    def takes_identifiers(self) -> bool:
        """True when the path still carries a '{...}' placeholder to fill in."""
        return "{" in self.full_path

    @property
    def leaf(self) -> str:
        """The last meaningful segment -- what the endpoint is *about*."""
        parts = self.segments
        return parts[-1] if parts else ""

    @property
    def category(self) -> str:
        """Dotted namespace derived from the URL, e.g. vcenter.vm.power."""
        parts = [p for p in self.full_path.split("/") if p and not p.startswith("{")]
        if parts and parts[0] in {"api", "rest"}:
            parts = parts[1:]
        return ".".join(parts[:3]) or "root"

    @property
    def is_mutating(self) -> bool:
        """True for any verb outside SAFE_METHODS, i.e. the call can write."""
        return self.method not in SAFE_METHODS

    def path_params(self) -> List[Dict[str, Any]]:
        """The declared parameters that are substituted into the URL path."""
        return [p for p in self.parameters if p.get("in") == "path"]

    def query_params(self) -> List[Dict[str, Any]]:
        """The declared parameters that go in the query string."""
        return [p for p in self.parameters if p.get("in") == "query"]

    def header_params(self) -> List[Dict[str, Any]]:
        """The declared parameters that are sent as HTTP headers."""
        return [p for p in self.parameters if p.get("in") == "header"]

    def brief(self) -> Dict[str, Any]:
        """One search hit, kept small.

        Tool-calling platforms cap a tool result far below a model's context
        window, so every field here costs search breadth. Flags are emitted
        only when true rather than as always-present false values.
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
    """Fraction of the query's meaningful terms that the path segments explain.

    Args:
        op: The operation whose path segments are compared against the query.
        query: The raw query; it is tokenized and its Korean terms expanded.

    Returns:
        A ratio from 0.0 to 1.0, where 1.0 is also returned when the query
        carries no meaningful term at all.
    """
    tokens = list(tokenize(query)) + list(expand_korean(query, api=True))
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


# The words an operation says of any reading ("Get the current status of ..."): what the question's verb becomes, and no subject.
_ASKING = {"get", "show", "view", "check", "verify", "find", "current", "enumerate"}


def only_its_state_matched(op, query: str) -> bool:
    """Whether a "…/status" operation was found by that word alone.

    "가장 먼저 확인이 필요한 객체" has "확인" (get status) and nothing else the catalogue knows, and
    /vcenter/deployment/size/status answered it; the model then told the user the deployment size had failed and made
    that the cause of a RED vSAN (#1144, #1146). A word of the query found in the rest of the path or in what the operation says of itself
    is a subject and keeps the operation.

    Args:
        op: The operation the search ranked first.
        query: The sentence.
    """
    generic = {singular(w) for w in _GENERIC}              # singular() makes "statu" of "status", on both sides
    if singular(op.leaf or "") not in generic:
        return False
    known = {singular(t) for t in list(tokenize(query)) + list(expand_korean(query, api=True))}
    known |= {singular(a) for t in list(known) for a in SYNONYMS.get(t, ())}
    known -= {singular(w) for w in LIST_INTENT} | _COVERAGE_STOP | _ASKING | generic | {"api", "vcenter", "vsphere"}
    own = {singular(t) for seg in op.segments for t in tokenize(seg)} | {singular(t) for t in tokenize(f"{op.summary} {op.description}")}
    return not known & own


# The two tables of how large a vCenter or a Supervisor may be deployed. "용량" and "정보" alone are "size" and "info" to the search.
_SIZING_TABLES = ("/vcenter/deployment/size", "/namespace-management/cluster-size-info")
_OF_SIZING = re.compile(r"배포|설치|deploy|install|appliance|어플라이언스|vcsa|vcenter|supervisor|슈퍼바이저|네임\s*스페이스|namespace|control\s*plane|컨트롤\s*플레인|제어\s*(?:영역|평면)"
                        r"|sizing|size\s*info|크기\s*(?:옵션|종류|표|정보)|(?<![a-z])tiny(?![a-z])", re.I)


def a_sizing_table_unasked(op, query: str) -> bool:
    """Whether the search found one of the sizing tables for a sentence with no word of a deployment: "vsan01 용량" and "bvxmcp 정보" with the
    name in no field were answered with the sizes of a vCenter and of a Supervisor (159, 12-29)."""
    return op.full_path.rstrip("/").endswith(_SIZING_TABLES) and not _OF_SIZING.search(query or "")


def _canonical_op_id(method: str, path: str) -> str:
    """Build the index's own identifier for one operation.

    Args:
        method: HTTP verb; lowercased into the identifier.
        path: Spec path; runs of non-alphanumerics collapse to one underscore.

    Returns:
        A slug such as 'get_api_vcenter_vm_vm'. Two different paths can
        collapse to the same slug, which add_spec resolves by suffixing.
    """
    slug = _SPLIT.sub("_", path.strip("/"))
    slug = re.sub(r"_+", "_", slug).strip("_")
    return f"{method.lower()}_{slug}".lower()


class ApiIndex:
    """Holds every operation from one or more OpenAPI documents."""

    def __init__(self) -> None:
        """Create an empty index holding no specs and no operations."""
        self.operations: Dict[str, Operation] = {}
        self.specs: Dict[str, Dict[str, Any]] = {}     # spec_name -> raw document
        self._alias: Dict[str, str] = {}               # operationId / path key -> op_id
        self._postings: Dict[str, Dict[str, float]] = defaultdict(dict)
        self._doc_count = 0

    # ------------------------------------------------------------------ load
    def add_spec(self, document: Dict[str, Any], spec_name: str) -> int:
        """Index one OpenAPI document. Returns how many operations were added.

        Args:
            document: The parsed document; its 'servers' block supplies the
                base path and its 'paths' block supplies the operations.
            spec_name: Label stored on every Operation, also used to make an
                op_id unique when two paths canonicalize the same way.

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
            source: A spec file, or a directory whose .yaml/.yml/.json files
                are loaded in sorted name order.

        Returns:
            The total number of operations added.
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
        """Read and index one spec file.

        Args:
            filepath: Path to a JSON or YAML document; its basename without
                the extension becomes the spec name.

        Returns:
            The number of operations added, or 0 when the parsed document is
            not a dict or has no 'paths'.

        Raises:
            RuntimeError: If the file needs YAML and PyYAML is not installed.
        """
        with open(filepath, "r", encoding="utf-8") as handle:
            raw = handle.read()
        document = _parse_spec(raw, filepath)
        if not isinstance(document, dict) or "paths" not in document:
            return 0
        return self.add_spec(document, os.path.splitext(os.path.basename(filepath))[0])

    # ----------------------------------------------------------------- index
    def _build_postings(self) -> None:
        """Rebuild the token -> {op_id: weight} postings from every operation.

        Each indexed field adds its FIELD_WEIGHTS value once per distinct
        token it contains. Called at the end of every add_spec, so the
        postings always cover the full set of loaded operations.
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
        """Look up one operation by any name it is known under.

        Args:
            key: An op_id, the spec's own operationId, or a 'METHOD /path'
                string. A bare '/path' is also tried against every HTTP
                method. Matching is case-insensitive and collapses runs of
                whitespace.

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
        """Group the loaded operations by their dotted URL namespace.

        Args:
            prefix: Keep only categories starting with this text; "" keeps all.
            depth: How many leading path segments make up a category name.

        Returns:
            Dicts of {category, operations, methods}, most populous first and
            then alphabetical.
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
    ) -> List[Tuple[Operation, float]]:
        """Rank the indexed operations against a natural-language query.

        Args:
            query: Free text, English or Korean. Tokens are camelCase-split,
                Korean terms are expanded to English, and synonyms are added
                at a reduced weight.
            limit: Maximum number of hits returned.
            method: Keep only this HTTP verb (case-insensitive); None keeps all.
            category: Keep only operations whose dotted category starts with
                this prefix; None keeps all.
            include_mutating: When False, drop every non-safe-method operation.

        Returns:
            At most `limit` (Operation, score) pairs, highest score first,
            ties broken by full path then method. The score is a relative
            ranking weight only -- not a probability, a percentage or a
            distance -- and is comparable solely between the pairs returned by
            one call; the same operation scores differently for another query
            or another index. It starts as a TF-IDF style sum over the query
            tokens using FIELD_WEIGHTS (prefix matches and synonyms count for
            less), and is then multiplied by these factors: a bonus when the
            path's last segment is the thing the query names; how many of the
            query's meaningful terms the path segments cover; a penalty that
            grows with path depth; a penalty for a mutating operation when the
            query asks for a collection; a bonus or a penalty for taking an
            identifier, depending on whether the query names one object or a
            collection; a bonus when the raw query appears verbatim inside the
            path; and a penalty for a deprecated operation.
        """
        tokens = tokenize(query)
        expanded: List[Tuple[str, float]] = [(t, 1.0) for t in tokens]
        # A Korean query tokenizes to nothing the English index can match, so
        # translate it before scoring rather than returning zero results.
        for korean_token in expand_korean(query, api=True):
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

        # 스펙 전체에서 드문 낱말. 경로에 그 말이 있는지가 답을 가른다.
        rare_terms = set()
        for token in tokens:
            base = singular(token)
            if base in stop_words or len(base) < 3 or base in GENERIC_LEAVES:
                continue
            postings = self._postings.get(token) or self._postings.get(base)
            # 전체의 2% 안에만 나오는 말. 합성 스펙처럼 작은 인덱스에서는
            # 거의 아무것도 걸리지 않게 하한을 둔다.
            if (postings and self._doc_count >= 200
                    and len(postings) <= self._doc_count // 50):
                rare_terms.add(base)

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
            # 다만 leaf 가 흔한 말이면 그 보너스는 변별력이 없다. 실환경에서
            # "check current vCenter certificate expiration status" 가
            # /deployment/size/status 를 1등으로 골랐다. 질문의 'status' 가
            # 그 엔드포인트의 leaf 와 같다는 이유 하나로 2.5배를 받았고, 정작
            # 변별력 있는 'certificate' 를 가진 경로를 눌렀다.
            if op.leaf and singular(op.leaf) in wanted:
                score *= 1.15 if singular(op.leaf) in GENERIC_LEAVES else 2.5

            # 질문에 드문 낱말이 있으면 그것을 가진 경로가 답일 가능성이 높다.
            # certificate, snapshot, license 처럼 스펙 전체에서 몇 번 안 나오는
            # 말이 그렇다. 흔한 말만 겹치는 경로와 갈라 준다.
            if rare_terms:
                matched_rare = sum(1 for term in rare_terms
                                   if term in segment_tokens)
                if matched_rare:
                    score *= 1.0 + 0.8 * matched_rare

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
        """Summarise what the index currently holds.

        Returns:
            Dict with the loaded spec names, the operation count, a count per
            HTTP method, the number of distinct categories, and how many
            distinct tokens the postings contain.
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
    """Parse spec text as JSON when it looks like JSON, otherwise as YAML.

    Args:
        raw: The whole document as text.
        hint: Name shown in the error message when YAML support is missing.

    Returns:
        The decoded document, normally a dict.

    Raises:
        RuntimeError: If YAML parsing is needed but PyYAML is not installed.
        json.JSONDecodeError: If the text starts with '{' but is invalid JSON.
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
    """Public wrapper around _parse_spec, with identical behaviour.

    Args:
        raw: The whole document as text.
        hint: Name shown in the error message when YAML support is missing.

    Returns:
        The decoded document, normally a dict.

    Raises:
        RuntimeError: If YAML parsing is needed but PyYAML is not installed.
    """
    return _parse_spec(raw, hint)
