"""Settings for the Avi server, read once from the environment (AVI_*)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List


def _env(*names: str, default: str = "") -> str:
    for name in names:
        value = os.getenv(name)
        if value is not None and value.strip() != "":
            return value.strip()
    return default


def _bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if raw == "":
        return default
    return raw.lower() not in ("0", "false", "no", "off")


def _int(name: str, default: int) -> int:
    raw = _env(name)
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


@dataclass
class Config:
    host: str = ""
    user: str = ""
    # Kept out of repr: a Config printed in a log line or a traceback would carry it in clear text.
    password: str = field(default="", repr=False)
    # Every Avi call names a tenant; "admin" is the controller's default tenant.
    tenant: str = "admin"
    # X-Avi-Version decides the shape of every answer. Empty means "the controller's own version",
    # read from the login answer -- a fixed default would ask a 22.x controller for 32.x objects.
    api_version: str = ""
    verify_ssl: bool = True
    ca_bundle: str = ""
    timeout: float = 30.0
    max_response_chars: int = 2800
    # Rows one answer lists before it says how many it left out.
    max_rows: int = 30
    # The gateway sets a spec directory for every backend; Avi has no spec index, so it is unused.
    spec_source: str = ""

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            host=_env("AVI_HOST"),
            user=_env("AVI_USER"),
            password=_env("AVI_PASSWORD"),
            tenant=_env("AVI_TENANT", default="admin"),
            api_version=_env("AVI_API_VERSION"),
            verify_ssl=_bool("AVI_VERIFY_SSL", True),
            ca_bundle=_env("AVI_CA_BUNDLE"),
            timeout=float(_int("AVI_TIMEOUT", 30)),
            max_response_chars=_scaled(_int("AVI_MAX_RESPONSE_CHARS", 2800)),
            max_rows=max(5, min(200, _int("AVI_MAX_ROWS", 30))),
            spec_source=_env("AVI_SPEC_SOURCE"),
        )

    def validate(self) -> List[str]:
        problems = []
        if not self.host:
            problems.append("AVI needs the controller address (AVI_HOST)")
        if not self.user or not self.password:
            problems.append("AVI needs a controller account (AVI_USER / AVI_PASSWORD) -- a read-only role is enough")
        return problems

    def tls_verify(self):
        if self.ca_bundle:
            return self.ca_bundle
        return self.verify_ssl
