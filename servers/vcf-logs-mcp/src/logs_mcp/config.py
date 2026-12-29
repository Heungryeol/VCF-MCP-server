"""Settings for the Logs server, read once from the environment.

VCF 9.1 does not give Log Management its own login: a VCF Operations token is
exchanged for a JWT (POST /suite-api/api/auth/token/exchange, serviceKeys
["ops-li"]) and the same call returns where the log service listens. So the
Logs server signs in with the Operations account (OPS_* in a combined env
file, API_* when the Operations server runs alone) and needs no address of its
own unless LOGS_HOST overrides the one Operations reports.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List


def _env(*names: str, default: str = "") -> str:
    for name in names:
        value = os.getenv(name)
        if value is not None and value.strip() != "":
            return value.strip()
    return default


def _bool(*names: str, default: bool) -> bool:
    raw = _env(*names, default="")
    if raw == "":
        return default
    return raw.lower() not in ("0", "false", "no", "off")


def _int(*names: str, default: int) -> int:
    raw = _env(*names, default="")
    try:
        return int(raw) if raw else default
    except ValueError:
        return default

# 글자 상한은 "기준 모델 길이"(기본 16384 토큰, 지금 16K 판)의 값으로 적고, vLLM --max-model-len 이 바뀌면(BRCM_MAX_MODEL_LEN)
# 읽는 곳에서 그 비율만큼 곱한다 -- 28개 상한을 손으로 고치지 않게(#990, 관리자 결정 12-09 A 안). 값이 없거나 기준과 같으면
# 배율 1 이라 지금 설정 그대로다. 배율은 1~8 로 자른다 -- 키우기만 한다(작은 모델은 profile 4k 가 맡는다; 0.25 까지 줄이게 두었더니
# Ops 상한 375 에서 답 16개 중 10개가 상한을 넘었고, 4k profile 값에 4096 을 넣으면 두 번 줄어 모든 상한이 300 이 됐다 -- R999 P2-1).
# 0·음수(꺼짐·"기본 사용" 표시)는 곱하지 않는다. 같은 규칙의 사본이 제품마다·게이트웨이에 있다(제품은 서로 import 하지 않는다).
# Character caps are written for the base model length (16384 tokens by default, today's 16K build) and multiplied where
# read when vLLM's --max-model-len changes (BRCM_MAX_MODEL_LEN), so 28 caps are not edited by hand (#990, decision A).
# Unset or equal to the base: factor 1, today's values byte for byte. The factor is clipped to 1-8 -- it only grows
# (small models are the 4k profile's job: shrinking to 0.25 left Ops at 375 with 10 of 16 answers over it, and 4096 on
# top of the 4k profile values shrank twice, every cap 300 -- R999 P2-1). Zero or negative is not multiplied.
def _model_scale() -> float:
    try:
        top = int(os.getenv("BRCM_MAX_MODEL_LEN", "") or 0)
        base = int(os.getenv("BRCM_BASE_MODEL_LEN", "") or 16384)
    except ValueError:
        return 1.0
    if top <= 0 or base <= 0:
        return 1.0
    return min(8.0, max(1.0, top / base))


def _scaled(value: int) -> int:
    f = _model_scale()
    if value <= 0 or f == 1.0:
        return value
    return int(round(value * f))


def _json_list(name: str) -> List[Dict[str, Any]]:
    import json
    raw = os.getenv(name, "").strip()
    if not raw:
        return []
    try:
        val = json.loads(raw)
    except ValueError:
        return []
    return [c for c in (val if isinstance(val, list) else [val]) if isinstance(c, dict)]


@dataclass
class Config:
    # Where the log service is. "auto" (or empty with Operations configured)
    # takes the address the token exchange reports.
    logs_host: str = "auto"
    logs_port: int = 0
    logs_scheme: str = "https"
    logs_api_prefix: str = ""
    # The Operations account the JWT is exchanged from.
    ops_host: str = ""
    ops_user: str = ""
    # Kept out of repr: a Config printed in a log line or a traceback would
    # carry the Operations password in clear text.
    ops_password: str = field(default="", repr=False)
    ops_auth_source: str = ""
    verify_ssl: bool = True
    ca_bundle: str = ""
    timeout: float = 60.0
    # Field names in the log store. The 9.1 spec does not list them; these are
    # the Operations for Logs defaults. logs_server_info prints the fields a
    # real hit carries, so a site whose names differ can see and set them.
    host_field: str = "hostname"
    text_field: str = "text"
    time_field: str = "timestamp"
    indices: List[str] = field(default_factory=list)
    # How many lines one search brings back. Analysis happens on the server;
    # the model only sees counts and a few sample lines.
    fetch_limit: int = 1000
    max_response_chars: int = 2800
    # Pattern packs beyond the built-in ones, and the documents searched for
    # "관련 문서". Comma lists of directories.
    pattern_source: str = ""
    docs_source: str = ""
    docs_cache_dir: str = "/var/lib/brcm-mcp"
    read_only: bool = True
    # The 9.1 spec says "X-JWT-Token: <jwt>". `brcm-setup logs-probe` tries the
    # alternatives when a lab answers 403; set what it finds here.
    auth_header: str = "X-JWT-Token"
    auth_scheme: str = ""
    # "vCenter 로그 보여줘" names a product, not a host. The gateway's env file
    # already holds each product's address, so the product word becomes that
    # appliance's host name. Product word -> host.
    product_hosts: Dict[str, str] = field(default_factory=dict)
    # Clauses that keep Kubernetes audit records out of the error search, as
    # JSON (LOGS_AUDIT_EXCLUDE). The phrase below did not exclude them on the
    # first lab; `brcm-setup logs-probe` counts the candidates and prints
    # the one that works for this store.
    audit_exclude: List[Dict[str, Any]] = field(default_factory=list)
    # A KB and its fix are named only when the log line matches the article by
    # this share of its words (operator rule 2026-10-15: 80%); else what to check.
    kb_match: float = 0.8
    # Cloud proxies whose logs explain adapter-instance alerts, besides the
    # Operations node itself (LOGS_ADAPTER_HOSTS, comma list).
    adapter_hosts: List[str] = field(default_factory=list)
    # "평소 대비": the window's count beside the count of the window just before it, read with one
    # more count-only search (LOGS_BASELINE=off turns it off; design from the AIops 2.1 review, #106).
    baseline: bool = True

    @classmethod
    def from_env(cls) -> "Config":
        kb_root = os.getenv("BRCM_KB_ROOT", "/opt/brcm-mcp-data/kb")
        indices = [s.strip() for s in _env("LOGS_INDICES").split(",") if s.strip()]
        return cls(
            logs_host=_env("LOGS_HOST", default="auto"),
            logs_port=_int("LOGS_PORT", default=0),
            logs_scheme=_env("LOGS_SCHEME", default="https"),
            logs_api_prefix=_env("LOGS_API_PREFIX").rstrip("/"),
            ops_host=_env("LOGS_OPS_HOST", "OPS_HOST", "API_HOST"),
            ops_user=_env("LOGS_OPS_USER", "OPS_USER", "API_USER"),
            ops_password=_env("LOGS_OPS_PASSWORD", "OPS_PASSWORD", "API_PASSWORD"),
            ops_auth_source=_env("LOGS_OPS_AUTH_SOURCE", "OPS_AUTH_SOURCE", "API_AUTH_SOURCE"),
            verify_ssl=_bool("LOGS_VERIFY_SSL", "OPS_VERIFY_SSL", "API_VERIFY_SSL", default=True),
            ca_bundle=_env("LOGS_CA_BUNDLE", "OPS_CA_BUNDLE", "API_CA_BUNDLE"),
            timeout=float(_int("LOGS_TIMEOUT", default=60)),
            host_field=_env("LOGS_HOST_FIELD", default="hostname"),
            text_field=_env("LOGS_TEXT_FIELD", default="text"),
            time_field=_env("LOGS_TIME_FIELD", default="timestamp"),
            indices=indices,
            fetch_limit=min(2000, max(50, _int("LOGS_FETCH_LIMIT", default=1000))),   # spec max size 2000
            max_response_chars=_scaled(_int("LOGS_MAX_RESPONSE_CHARS", default=2800)),
            pattern_source=_env("LOGS_PATTERN_SOURCE", default=os.path.join(kb_root, "logs")),
            docs_source=_env("LOGS_DOCS_SOURCE", default=",".join(
                os.path.join(kb_root, d) for d in ("logs", "vcenter", "nsx"))),
            docs_cache_dir=_env("LOGS_DOCS_CACHE_DIR", default="/var/lib/brcm-mcp"),
            auth_header=_env("LOGS_AUTH_HEADER", default="X-JWT-Token"),
            auth_scheme=_env("LOGS_AUTH_SCHEME"),
            product_hosts={k: v for k, v in (
                ("vcenter", _env("LOGS_VCENTER_HOST", "VC_HOST")),
                ("nsx", _env("LOGS_NSX_HOST", "NSX_HOST")),
                ("operations", _env("LOGS_OPS_HOST", "OPS_HOST", "API_HOST")),
                # "SDDC Manager 로그" read every host (100-question run #90): its address, when given.
                ("sddc", _env("LOGS_SDDC_HOST", "SDDC_HOST")),
            ) if v},
            audit_exclude=_json_list("LOGS_AUDIT_EXCLUDE"),
            kb_match=min(1.0, max(0.5, _int("LOGS_KB_MATCH_PCT", default=80) / 100)),
            adapter_hosts=[h.strip() for h in _env("LOGS_ADAPTER_HOSTS").split(",") if h.strip()],
            baseline=_bool("LOGS_BASELINE", default=True),
        )

    def validate(self) -> List[str]:
        problems = []
        if not self.ops_host:
            problems.append("LOGS needs the VCF Operations address (OPS_HOST): "
                            "the log service JWT is exchanged from an Operations token")
        if not self.ops_user or not self.ops_password:
            problems.append("LOGS needs the VCF Operations account (OPS_USER / OPS_PASSWORD)")
        return problems

    def tls_verify(self):
        if self.ca_bundle:
            return self.ca_bundle
        return self.verify_ssl
