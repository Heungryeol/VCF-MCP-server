"""When the Supervisor and VKS cluster certificates expire, in one answer.

Added 2026-11-12 at the admin's request: certificates that expire unnoticed
break VKS upgrades again and again, and nothing here could list them. Ops
shows one number for the Supervisor ("인증서 N일 남음"), Logs shows the x509
errors after the fact, and vcenter_query handed every "VKS 인증서" question to
Operations, which answered with the VCF Fleet certificate list -- a different
set of certificates.

What one question reads (GET everywhere but the Supervisor login, a POST
that only opens a session):

1. vCenter: the Supervisors (``/api/vcenter/namespace-management/supervisors/summaries``)
   and each one's Kubernetes API (VIP) certificate chain
   (``.../supervisors/{supervisor}/certificates``, vSphere 9.1 spec:
   ``certificates[].tls_endpoint_certificate_chain``). When that gives no
   date -- 404 before 9.1, a refusal, another shape -- the certificate is read
   off the endpoint (6443) and the reason is said.
2. The Supervisor's Kubernetes API, logged in through ``/wcp/login`` (the
   same login ``kubectl vsphere login`` uses) with an account set for it
   (VKS_SUPERVISOR_USER -- never the vCenter account by default: it would go
   to every Supervisor VIP on the workload network): the Cluster API Machines
   of every VKS control plane, whose ``status.certificatesExpiryDate`` the
   control-plane controller (KCP) reads off that node's kube-apiserver
   serving certificate, and each Cluster's ``controlPlaneCertificateRotation``
   variable (automatic rollout N days before expiry, KB 412331, VKS default
   on / 90 days). A cluster whose machines carry no date has its API endpoint
   read instead.

What it cannot read is said in the answer: the files on the nodes (the
Supervisor's WCP, etcd and kubelet certificates, ESXi spherelet, a VKS
cluster's CA and etcd) have no API; KB 323421 lists the commands. A sentence
that asks for one of those gets that, not this table.

Settings (environment, like the VSAN_* ones -- Config is not touched):
VKS_CERTS (on), VKS_SUPERVISOR_LOGIN (on), VKS_SUPERVISOR_USER /
VKS_SUPERVISOR_PASSWORD (no default: unset, the VKS clusters are not read and
the answer says which setting), VKS_SUPERVISOR_VERIFY_SSL /
VKS_SUPERVISOR_CA_BUNDLE (default: the vCenter ones), VKS_CERT_TIMEOUT (8 s
per request), VKS_CERT_BUDGET (25 s per answer, every read), VKS_CERT_PROBE
(on: read a certificate off its endpoint when no API gives the date),
VKS_CERT_WARN_DAYS (30) and VKS_CERT_NOTICE_DAYS (90: the Supervisor's own
warning, KB 392875, and the VKS rotation default).
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import socket
import ssl
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import httpx

from .invoker import PreparedRequest
from .vc_client import failure_text, scrub_text

log = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))

# ------------------------------------------------------------------ detector
_CERT_WORD = re.compile(r"인증서|certificates?|(?<![a-z])certs?(?![a-z])|x\.?509", re.I)
# The Kubernetes side of vSphere. "워크로드 클러스터" is the VKS (TKG) name;
# "워크로드 도메인" is VCF's and is not here.
_VKS_WORD = re.compile(
    r"(?<![a-z])(?:vks|tkgs?|tkc|k8s)(?![a-z])|supervisor|슈퍼\s*바이저|수퍼\s*바이저|쿠버네티스|kubernetes|tanzu|탄주"
    r"|게스트\s*클러스터|guest\s*clusters?|워크로드\s*클러스터|workload\s*clusters?", re.I)
# How to replace or renew is a document (KB 322994, 323453); why an error
# happens is the logs or a document. Both stay where they went before.
_HOWTO = re.compile(
    r"교체|갱신|재발급|재생성|바꾸|바꿔|변경|rotate|rotation|renew|replace|regenerat|방법|(?:하는|는)\s*법(?![률령])|어떻게"
    r"|how\s+to|절차|가이드|guide|문서|(?<![a-z])kb(?![a-z])|매뉴얼|manual|설명해|(?:이)?란\s*(?:\?|뭐|무엇|$)|개념"
    r"|what\s+(?:is|are)", re.I)
_SYMPTOM = re.compile(r"로그|(?<![a-z])logs?(?![a-z])|오류|에러|error|실패|fail|원인|왜|이유|why|안\s*돼|안\s*됨", re.I)
# Alerts on certificates are Operations' list (a warning, a severity, a colour,
# an event said is an alert: admin QA 11-12 F6); another product's certificate
# is that product's answer (vCenter's own, ESXi hosts', NSX, SDDC Manager, the
# VCF fleet); certificates inside the workloads are not readable here.
_ELSEWHERE = re.compile(
    r"알림|알람|alert|alarm|경보|경고|warning|critical|immediate|심각|(?<![a-z])(?:red|yellow)(?![a-z])|빨간|노란"
    r"|이벤트|(?<![a-z])events?(?![a-z])"
    r"|(?<![a-z])esxi?(?![a-z])|호스트|(?<![a-z])hosts?(?![a-z])|(?<![a-z])nsx|sddc|fleet|플릿"
    r"|operations|vcf\s*ops|aria|(?<![a-z])avi(?![a-z])|machine\s*ssl|vmca|(?<![a-z])sts(?![a-z])"
    r"|vcenter\s*(?:의\s*)?(?:서버\s*)?(?:인증서|certificate)"
    r"|cert-?manager|ingress|인그레스|contour|envoy|supervisor\s*services?|슈퍼\s*바이저\s*서비스"
    r"|시크릿|(?<![a-z])secrets?(?![a-z])|harbor|하버|registry|레지스트리|파드|(?<![a-z])pods?(?![a-z])"
    r"|애플리케이션|(?<![a-z])apps?(?![a-z])|앱", re.I)
# Certificates that are files on the nodes: no API reads them, so the table
# would answer with another certificate's date as "the soonest" (admin QA
# 11-12 F2). Such a sentence gets the way to check them instead.
_FILE_CERT = re.compile(
    r"etcd|kubelet|큐블릿|쿠블렛|spherelet|스피어렛|(?<![a-z])wcp(?![a-z])|front-?proxy|authproxy|pinniped|vip\.crt"
    r"|[a-z-]+\.(?:crt|key|pem)(?![a-z])|(?<![a-z])ca\s*인증서|(?<![a-z])ca\s*cert|루트\s*인증서|root\s*ca"
    r"|서비스\s*어카운트|service\s*account|(?<![a-z])sa\s*(?:키|key)", re.I)


# File names that are the Supervisor's alone: they name the subject without a VKS word ("spherelet 인증서 만료").
_SUPERVISOR_FILE = re.compile(r"(?<![a-z])wcp(?![a-z])|spherelet|스피어렛|pinniped|authproxy|vip\.crt", re.I)


def asks_vks_certificates(text: str) -> bool:
    """Whether the sentence asks which Supervisor / VKS certificates expire when.

    A certificate word and a VKS word, and none of: how to replace or renew
    (a document), a symptom or its logs, an alert, another product's
    certificate, a workload's own certificate. A node file certificate
    (etcd, kubelet, spherelet, WCP) is still this answer -- the one that says
    how to check it. Pure, so the gateway can import it (backends.GUARDED).
    """
    s = text or ""
    # "WCP 인증서" is the Supervisor's own (its files under /etc/vmware/wcp/tls); "VKS etcd 상태" is no certificate
    # question, so a certificate word (or a certificate file name) is always needed.
    cert = _CERT_WORD.search(s) or re.search(r"[a-z-]\.(?:crt|pem)(?![a-z])", s, re.I)
    if not (cert and (_VKS_WORD.search(s) or _SUPERVISOR_FILE.search(s))):
        return False
    # "ESXi spherelet 인증서" is the Supervisor's agent on the host, not the host's own certificate (vCenter's sweep).
    rest = re.sub(r"(?<![a-z])esxi?(?![a-z])|호스트|(?<![a-z])hosts?(?![a-z])", " ", s, flags=re.I) \
        if _SUPERVISOR_FILE.search(s) else s
    return not (_HOWTO.search(s) or _SYMPTOM.search(s) or _ELSEWHERE.search(rest))


# Whether this vCenter has a Supervisor at all. Operations' "0 VKS objects" can mean "no Supervisor" or "the
# SupervisorAdapter is not collecting"; vCenter's list tells the two apart, so the gateway asks for it when Operations
# has none (2026-11-12, admin request). Only the gateway asks, under this mark: no sentence of a user's is taken here
# -- two rounds of word rules for "is this a list question" kept taking neighbours ("활성화 요구사항", "활성화해도
# 돼?", #577 QA), so "Supervisor 목록" stays Operations' as before.
PRESENCE_MARK = "[supervisor-presence-only]"


def asks_file_certificates(text: str) -> List[str]:
    """The node file certificates the sentence names ("etcd", "kubelet" ...), [] for none."""
    return sorted({m.group(0).lower() for m in _FILE_CERT.finditer(text or "")})


# ------------------------------------------------------------- certificates
def _der_item(buf: bytes, pos: int) -> Tuple[int, int, int]:
    """(tag, content start, content end) of the DER item at `pos`."""
    tag = buf[pos]
    size = buf[pos + 1]
    pos += 2
    if size & 0x80:
        n = size & 0x7F
        size = int.from_bytes(buf[pos:pos + n], "big")
        pos += n
    return tag, pos, pos + size


def _der_time(tag: int, raw: bytes) -> datetime:
    text = raw.decode("ascii").rstrip("Z")
    if tag == 0x17:                                   # UTCTime, YYMMDDHHMMSS
        year = int(text[:2])
        text = ("19" if year >= 50 else "20") + text
    return datetime.strptime(text[:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)


_CN_OID = bytes.fromhex("550403")                     # 2.5.4.3 commonName


def _der_cn(buf: bytes, start: int, end: int) -> str:
    """The commonName inside a Name (SEQUENCE OF SET OF {OID, value})."""
    pos = start
    while pos < end:
        _, set_s, set_e = _der_item(buf, pos)
        inner = set_s
        while inner < set_e:
            _, av_s, av_e = _der_item(buf, inner)
            _, oid_s, oid_e = _der_item(buf, av_s)
            if buf[oid_s:oid_e] == _CN_OID:
                _, val_s, val_e = _der_item(buf, oid_e)
                return buf[val_s:val_e].decode("utf-8", "replace")
            inner = av_e
        pos = set_e
    return ""


def cert_facts(der: bytes) -> Dict[str, Any]:
    """Subject CN, issuer CN and notAfter of one DER certificate.

    A small reader of the X.509 layout, so the server does not need the
    `cryptography` package (it is not a dependency).
    """
    _, cert_s, _ = _der_item(der, 0)
    _, tbs_s, _ = _der_item(der, cert_s)
    pos = tbs_s
    tag, _, end = _der_item(der, pos)
    if tag == 0xA0:                                    # [0] version
        pos = end
    _, _, pos = _der_item(der, pos)                    # serialNumber
    _, _, pos = _der_item(der, pos)                    # signature algorithm
    _, iss_s, iss_e = _der_item(der, pos)
    pos = iss_e
    _, val_s, val_e = _der_item(der, pos)
    pos = val_e
    t1, _, nb_e = _der_item(der, val_s)                # notBefore
    t2, na_s, na_e = _der_item(der, nb_e)              # notAfter
    _, sub_s, sub_e = _der_item(der, pos)
    return {"subject": _der_cn(der, sub_s, sub_e), "issuer": _der_cn(der, iss_s, iss_e),
            "not_after": _der_time(t2, der[na_s:na_e])}


_PEM = re.compile(r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", re.S)


def leaf_facts(pem: str) -> Optional[Dict[str, Any]]:
    """The facts of the first certificate of a PEM chain (the leaf), or None."""
    m = _PEM.search(pem or "")
    if not m:
        return None
    try:
        return cert_facts(base64.b64decode("".join(m.group(1).split())))
    except Exception:                                  # noqa: BLE001 - a chain we cannot read is "not read"
        return None


def _tls_probe_blocking(host: str, port: int, timeout: float) -> str:
    # No verification on purpose: this reads the certificate, it does not
    # trust it -- an expired one is exactly what the reader asks about, and
    # nothing is sent over the connection.
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=host if not re.fullmatch(r"[\d.]+", host) else None) as tls:
            der = tls.getpeercert(binary_form=True)
    return ssl.DER_cert_to_PEM_cert(der)


async def tls_probe(host: str, port: int, timeout: float) -> str:
    """The PEM certificate the endpoint presents."""
    return await asyncio.wait_for(asyncio.to_thread(_tls_probe_blocking, host, port, timeout), timeout + 1)


# ----------------------------------------------------------------- settings
def _flag(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw not in ("0", "false", "no", "off")


def _number(name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(os.getenv(name, "") or default)
    except ValueError:
        value = default
    return max(low, min(high, value))


@dataclass
class Settings:
    enabled: bool = True
    login: bool = True
    user: str = ""
    password: str = field(default="", repr=False)
    verify: Union[bool, str] = True
    timeout: float = 8.0
    budget: float = 25.0
    probe: bool = True
    warn_days: int = 30
    notice_days: int = 90
    max_response_chars: int = 2800
    base_url: str = ""

    @classmethod
    def from_vcenter(cls, config) -> "Settings":
        vc_verify = bool(getattr(config, "vc_verify_ssl", True))
        verify: Union[bool, str] = _flag("VKS_SUPERVISOR_VERIFY_SSL", vc_verify)
        bundle = os.getenv("VKS_SUPERVISOR_CA_BUNDLE") or (getattr(config, "vc_ca_bundle", None) or "")
        if verify and bundle:
            verify = bundle
        host = getattr(config, "vc_host", "") or ""
        warn = int(_number("VKS_CERT_WARN_DAYS", 30, 1, 365))
        return cls(
            enabled=_flag("VKS_CERTS", True),
            login=_flag("VKS_SUPERVISOR_LOGIN", True),
            # No fallback to VC_USER: the login goes to every Supervisor VIP on the workload network, often with
            # verification off in a lab; the vCenter account is not sent there unless someone chose to (QA F7).
            user=os.getenv("VKS_SUPERVISOR_USER") or "",
            password=os.getenv("VKS_SUPERVISOR_PASSWORD") or "",
            verify=verify,
            timeout=_number("VKS_CERT_TIMEOUT", 8.0, 2.0, 60.0),
            budget=_number("VKS_CERT_BUDGET", 25.0, 5.0, 120.0),
            probe=_flag("VKS_CERT_PROBE", True),
            warn_days=warn,
            notice_days=max(warn, int(_number("VKS_CERT_NOTICE_DAYS", 90, 1, 730))),
            max_response_chars=int(getattr(config, "max_response_chars", 2800) or 2800),
            base_url=str(getattr(config, "base_url", "") or (f"https://{host}" if host else "")),
        )


# ------------------------------------------------------------------- answer
# Chips by KB number: the plain "VKS 클러스터 인증서 교체 방법" was answered with the vCenter Fixcerts KB 322249
# (its Korean sidecar matches 인증서·교체) before addon-vks-certs-20261112 and ops' VKS document pick; a number opens
# the article on vcenter_query and, moved by the gateway, on ops_query alike (measured 2026-11-12).
NEXT = ["KB 323453 VKS 클러스터 인증서 교체 방법", "KB 322994 보여줘", "KB 323421 Supervisor 인증서 점검 방법"]
NOT_READ = ("교체: Supervisor 는 KB 322994(certmgr), VKS 클러스터는 KB 323453. 노드 안의 파일 인증서(Supervisor 의 "
            "WCP·etcd·kubelet, ESXi spherelet, VKS 클러스터의 CA·etcd)는 API 가 없어 넣지 않았습니다 — KB 323421 의 점검 명령.")
VKS_RENEW = ("VKS 클러스터는 기본으로 만료 90일 전에 컨트롤 플레인 노드를 새로 만들어 인증서를 다시 받습니다(KB 412331, "
             "controlPlaneCertificateRotation) — 그 안에 남아 있으면 자동 교체가 꺼졌거나 막힌 것입니다.")
SUP_WARN = "Supervisor 는 만료 90일 전부터 vSphere Client 에 경고를 띄웁니다(KB 392875, 바꿀 수 없음)."
# "나머지 보여줘" after this answer: the table answers in one piece (QA F5; the vSAN pre-check's VSAN_NO_PAGING).
NO_PAGING = ("VKS·Supervisor 인증서 표는 한 번에 답하고 이어보기가 없습니다. 잘린 표는 이름을 붙여 다시 물어 주세요"
             "(예: \"tkc-prod VKS 인증서 만료일\", \"<네임스페이스> VKS 인증서 만료일\").")
FILE_CERTS = ("{names} 인증서는 노드 안의 파일이라 API 로 읽을 수 없어 이 서버는 만료일을 말하지 않습니다. 점검 명령은 "
              "KB 323421(Master vSphere Supervisor Certificate Guide)에 있습니다. API 로 읽는 것은 Supervisor API(VIP) "
              "인증서와 VKS 클러스터의 API 서버 인증서입니다.")
FILE_NEXT = ["KB 323421 Supervisor 인증서 점검 방법", "VKS 인증서 만료일 조회해줘"]
# Words that name the subject, not one object: "Supervisor 인증서 만료일" must not narrow to a Supervisor that happens
# to be called "supervisor", nor "VKS 인증서" to a namespace "vks" (QA F1, a silently short table).
_SUBJECT_WORDS = {"vks", "tkg", "tkgs", "tkc", "tanzu", "supervisor", "supervisors", "kubernetes", "k8s", "wcp",
                  "cluster", "clusters", "namespace", "namespaces", "guest", "workload", "cert", "certs",
                  "certificate", "certificates"}
_PROBE_PORTS = (6443, 443)


def _parse_time(text: Any) -> Optional[datetime]:
    if not isinstance(text, str) or not text:
        return None
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def _rotation(cluster: Dict[str, Any]) -> Optional[Tuple[bool, int]]:
    """(activate, daysBefore) of the cluster's controlPlaneCertificateRotation variable (KB 412331), None if absent."""
    for var in ((cluster.get("spec") or {}).get("topology") or {}).get("variables") or []:
        if isinstance(var, dict) and var.get("name") == "controlPlaneCertificateRotation":
            value = var.get("value") or {}
            if isinstance(value, dict):
                try:
                    return bool(value.get("activate", True)), int(value.get("daysBefore", 90))
                except (TypeError, ValueError):
                    return None
    return None


class _Login(Exception):
    """The Supervisor login failed; the message says why, in Korean."""


class VksCertificates:
    """The certificate answer for vcenter_query."""

    def __init__(self, settings: Settings, client: Any, *,
                 http: Optional[Callable[..., Any]] = None,
                 probe: Optional[Callable[[str, int, float], Any]] = None,
                 now: Optional[Callable[[], datetime]] = None):
        self.s = settings
        self.client = client
        # Factories, so tests stand in for the Supervisor and the endpoints.
        self._http = http or (lambda **kw: httpx.AsyncClient(**kw))
        self._probe = probe or tls_probe
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._deadline = 0.0

    @classmethod
    def from_config(cls, config, client) -> "VksCertificates":
        return cls(Settings.from_vcenter(config), client)

    @property
    def enabled(self) -> bool:
        return self.s.enabled

    def _left(self) -> float:
        """Seconds left of the answer's budget for one more read (never above the per-request timeout)."""
        return max(0.5, min(self.s.timeout, self._deadline - time.monotonic()))

    # ------------------------------------------------------------- vCenter
    async def _vc_get(self, path: str) -> Tuple[int, Any]:
        prepared = PreparedRequest(method="GET", url=f"{self.s.base_url}{path}")
        status, payload, _ = await asyncio.wait_for(self.client.send(prepared), self._left())
        return status, payload

    # ---------------------------------------------------------- Supervisor
    async def _login(self, endpoint: str) -> str:
        try:
            async with self._http(verify=self.s.verify, timeout=self._left()) as http:
                resp = await http.post(f"https://{endpoint}/wcp/login", auth=(self.s.user, self.s.password))
        except httpx.ConnectError as exc:
            reason = "TLS 확인 실패(VKS_SUPERVISOR_VERIFY_SSL·VKS_SUPERVISOR_CA_BUNDLE)" \
                if "certificate" in str(exc).lower() or "ssl" in str(exc).lower() else "연결 실패"
            raise _Login(f"Supervisor {endpoint} {reason}") from exc
        except (httpx.HTTPError, asyncio.TimeoutError) as exc:
            raise _Login(f"Supervisor {endpoint} 로그인 시간 초과·실패({type(exc).__name__})") from exc
        if resp.status_code in (401, 403):
            raise _Login(f"Supervisor 로그인 거부(HTTP {resp.status_code}) — 계정·권한 확인(VKS_SUPERVISOR_USER)")
        if resp.status_code >= 300:
            raise _Login(f"Supervisor 로그인 실패(HTTP {resp.status_code})")
        try:
            token = (resp.json() or {}).get("session_id") or ""
        except ValueError:
            token = ""
        if not token:
            raise _Login("Supervisor 로그인 응답에 세션이 없음")
        return token

    @staticmethod
    def _k8s(http: Any, endpoint: str) -> Callable[[str], Any]:
        """A GET for the Supervisor's Kubernetes API on one open client: path -> (status, json)."""
        async def get(path: str) -> Tuple[int, Any]:
            resp = await http.get(f"https://{endpoint}:6443{path}")
            try:
                body = resp.json()
            except ValueError:
                body = None
            return resp.status_code, body
        return get

    async def _listed(self, get, version: str, kind: str, namespaces: List[str],
                      selector: str, notes: List[str]) -> Optional[List[Dict[str, Any]]]:
        """Every `kind` object: across the Supervisor when the account may,
        namespace by namespace when it may not. None when nothing was read."""
        query = f"?labelSelector={selector}" if selector else ""
        status, body = await get(f"/apis/{version}/{kind}{query}")
        if status == 200 and isinstance(body, dict):
            return list(body.get("items") or [])
        if status not in (401, 403):
            notes.append(f"{kind} 목록 읽기 실패(HTTP {status})")
            return None
        if not namespaces:
            notes.append(f"Supervisor 전체의 {kind} 를 읽을 권한이 없고, 네임스페이스 목록도 없음")
            return None
        sem = asyncio.Semaphore(6)
        denied: List[str] = []

        async def one(ns: str) -> List[Dict[str, Any]]:
            async with sem:
                st, got = await get(f"/apis/{version}/namespaces/{ns}/{kind}{query}")
            if st == 200 and isinstance(got, dict):
                return list(got.get("items") or [])
            denied.append(ns)
            return []
        items: List[Dict[str, Any]] = []
        for part in await asyncio.gather(*(one(ns) for ns in namespaces)):
            items.extend(part)
        if denied and kind == "machines":
            notes.append(f"권한이 없어 읽지 못한 네임스페이스 {len(denied)}개: {', '.join(sorted(denied)[:5])}"
                         + (" …" if len(denied) > 5 else ""))
        return items

    async def _vks_rows(self, sup: Dict[str, str], namespaces: List[str],
                        rows: List[Dict[str, Any]], notes: List[str]) -> None:
        endpoint = sup["endpoint"]
        try:
            token = await self._login(endpoint)
        except _Login as exc:
            notes.append(f"{sup['name']}: {exc} — VKS 클러스터 인증서는 읽지 못함")
            return
        # One client for every read of this Supervisor (a namespace-by-namespace
        # read is two GETs per namespace; a handshake each would eat the budget).
        async with self._http(verify=self.s.verify, timeout=self._left(),
                              headers={"Authorization": f"Bearer {token}"}) as http:
            await self._vks_read(sup, namespaces, self._k8s(http, endpoint), rows, notes)

    async def _vks_read(self, sup: Dict[str, str], namespaces: List[str], get: Callable[[str], Any],
                        rows: List[Dict[str, Any]], notes: List[str]) -> None:
        status, disc = await get("/apis/cluster.x-k8s.io")
        if status == 404:
            notes.append(f"{sup['name']}: Cluster API 가 없음 — VKS 클러스터가 없는 Supervisor")
            return
        version = ((disc or {}).get("preferredVersion") or {}).get("groupVersion") if isinstance(disc, dict) else ""
        if status != 200 or not version:
            notes.append(f"{sup['name']}: Cluster API 확인 실패(HTTP {status})")
            return
        machines = await self._listed(get, version, "machines", namespaces,
                                      "cluster.x-k8s.io/control-plane", notes)
        clusters = await self._listed(get, version, "clusters", namespaces, "", notes)
        if machines is None and clusters is None:
            return
        by_cluster: Dict[Tuple[str, str], List[Optional[datetime]]] = {}
        for m in machines or []:
            meta = m.get("metadata") or {}
            key = (str(meta.get("namespace") or ""), str((m.get("spec") or {}).get("clusterName") or ""))
            by_cluster.setdefault(key, []).append(_parse_time((m.get("status") or {}).get("certificatesExpiryDate")))
        endpoints: Dict[Tuple[str, str], Tuple[str, int]] = {}
        rotation: Dict[Tuple[str, str], Tuple[bool, int]] = {}
        for c in clusters or []:
            meta = c.get("metadata") or {}
            key = (str(meta.get("namespace") or ""), str(meta.get("name") or ""))
            by_cluster.setdefault(key, [])
            cpe = (c.get("spec") or {}).get("controlPlaneEndpoint") or {}
            if cpe.get("host"):
                endpoints[key] = (str(cpe["host"]), int(cpe.get("port") or 6443))
            rot = _rotation(c)
            if rot is not None:
                rotation[key] = rot
        probes = []
        for (ns, cname), dates in sorted(by_cluster.items()):
            known = [d for d in dates if d is not None]
            target = f"VKS {ns}/{cname}" if ns else f"VKS {cname}"
            row = {"target": target, "not_after": None, "source": "Cluster API Machine",
                   "supervisor": sup["name"], "names": (ns, cname), "rotation": rotation.get((ns, cname))}
            if known:
                count = f"컨트롤 플레인 {len(dates)}대 중 가장 이른 것" if len(dates) > 1 else "컨트롤 플레인 1대"
                # KCP fills certificatesExpiryDate from each node's kube-apiserver serving certificate: it is that
                # certificate, not "the control plane's" (etcd's may expire first, KB 323453's example; QA F2).
                rows.append({**row, "kind": f"API 서버 인증서({count})", "not_after": min(known)})
            elif self.s.probe and (ns, cname) in endpoints:
                probes.append((row, endpoints[(ns, cname)]))
            else:
                why = ("컨트롤 플레인 노드를 읽지 못함" if machines is None
                       else "컨트롤 플레인 노드가 없음" if not dates else "노드에 만료일 값이 없음")
                rows.append({**row, "kind": f"API 서버 인증서({why})"})
        await asyncio.gather(*(self._probe_row(r, ep, rows) for r, ep in probes))

    async def _probe_row(self, row: Dict[str, Any], ep: Tuple[str, int], rows: List[Dict[str, Any]]) -> None:
        host, port = ep
        row = {**row, "kind": f"API 서버 인증서({host}:{port})", "source": "엔드포인트 TLS"}
        if port not in _PROBE_PORTS:
            # The endpoint comes from a Cluster object a namespace editor can write: only the API ports are dialled.
            row["kind"] += " 포트가 6443·443 이 아니라 읽지 않음"
        else:
            try:
                facts = leaf_facts(await self._probe(host, port, self._left()))
                if facts:
                    row["not_after"] = facts["not_after"]
                else:
                    row["kind"] += " 읽지 못함"
            except Exception as exc:                      # noqa: BLE001 - unreachable is "not read", never "fine"
                row["kind"] += f" 연결 실패({type(exc).__name__})"
        rows.append(row)

    async def _supervisor_rows(self, sup: Dict[str, str], namespaces: List[str],
                               rows: List[Dict[str, Any]], notes: List[str]) -> None:
        row = {"target": f"Supervisor {sup['name']}", "kind": "Kubernetes API(VIP) 인증서", "not_after": None,
               "source": "vCenter API", "supervisor": sup["name"], "names": (sup["name"],), "rotation": None}
        why = ""
        try:
            status, body = await self._vc_get(
                f"/api/vcenter/namespace-management/supervisors/{sup['id']}/certificates")
        except Exception as exc:                          # noqa: BLE001
            status, body, why = 0, None, f"vCenter 인증서 API 실패({type(exc).__name__})"
        if status == 200:
            for cert in (body.get("certificates") if isinstance(body, dict) else None) or []:
                if not isinstance(cert, dict):
                    continue
                facts = leaf_facts(cert.get("tls_endpoint_certificate_chain") or cert.get("tls_endpoint_certificate")
                                   or "")
                if facts:
                    row["not_after"] = facts["not_after"]
                    break
            if row["not_after"] is None:
                why = "vCenter 인증서 API 응답에 읽을 인증서가 없음"
        elif status == 404:
            why = "vCenter 인증서 API 없음(vSphere 9.1 이전)"
        elif status in (401, 403):
            why = "vCenter 계정에 Supervisor 인증서를 읽을 권한(System.Read)이 없음"
        elif status:
            why = f"vCenter 인증서 API HTTP {status}"
        if row["not_after"] is None and self.s.probe and sup.get("endpoint"):
            # Whatever kept the API from giving the date, the VIP shows its certificate itself (QA F4).
            row["source"] = "엔드포인트 TLS"
            try:
                facts = leaf_facts(await self._probe(sup["endpoint"], 6443, self._left()))
                row["not_after"] = facts["not_after"] if facts else None
                if facts is None:
                    row["kind"] += " 읽지 못함"
            except Exception as exc:                      # noqa: BLE001
                row["kind"] += f" 연결 실패({type(exc).__name__})"
        if why:
            notes.append(f"{sup['name']}: {why}" + (" — 엔드포인트에서 직접 읽음" if row["source"] == "엔드포인트 TLS" else ""))
        rows.append(row)
        if self.s.login and self.s.user and self.s.password and sup.get("endpoint"):
            await self._vks_rows(sup, namespaces, rows, notes)

    # -------------------------------------------------------------- shape
    def _status(self, days: Optional[int], rot: Optional[Tuple[bool, int]], vks: bool) -> str:
        if days is None:
            return "읽지 못함"
        if days < 0:
            return "❗ 만료됨"
        if days < self.s.warn_days:
            return "❗ 만료 임박"
        if vks and rot is not None:
            active, before = rot
            if active and days < before:
                return f"🔶 자동 교체 시점({before}일 전) 지남"
            if not active and days < self.s.notice_days:
                return f"🔶 {self.s.notice_days}일 안 · 자동 교체 꺼짐"
        if days < self.s.notice_days:
            return f"🔶 {self.s.notice_days}일 안"
        return "정상"

    def _shown(self, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        now = self._now()
        out = []
        for r in rows:
            until = r["not_after"]
            days = (until - now).days if until else None
            kind = r["kind"]
            rot = r.get("rotation")
            if r["target"].startswith("VKS ") and rot is not None:
                kind += f" · 자동 교체 {rot[1]}일 전" if rot[0] else " · 자동 교체 꺼짐"
            out.append({"대상": r["target"], "인증서": kind,
                        "만료(KST)": until.astimezone(KST).strftime("%Y-%m-%d") if until else "",
                        "남은 일수": "" if days is None else days,
                        "상태": self._status(days, rot, r["target"].startswith("VKS ")), "출처": r["source"],
                        "_d": days})
        out.sort(key=lambda x: (x["_d"] is None, x["_d"] if x["_d"] is not None else 0, x["대상"]))
        return out

    def _counts(self, shown: List[Dict[str, Any]]) -> Tuple[int, int]:
        soon = sum(1 for x in shown if x["_d"] is not None and x["_d"] < self.s.warn_days)
        notice = sum(1 for x in shown if x["_d"] is not None and self.s.warn_days <= x["_d"] < self.s.notice_days)
        return soon, notice

    def _render(self, rows: List[Dict[str, Any]], every: List[Dict[str, Any]], notes: List[str],
                picked: str, used: Dict[str, Any]) -> Dict[str, Any]:
        shown = self._shown(rows)
        dated = [x for x in shown if x["_d"] is not None]
        soon, notice = self._counts(shown)
        partial = bool(notes) or len(dated) < len(shown)
        w, n = self.s.warn_days, self.s.notice_days
        scope = f"표의 {len(shown)}개" if not picked else f"{picked} {len(shown)}개"
        if dated:
            first = dated[0]
            head = (f"VKS·Supervisor 인증서 {len(shown)}개{f'({picked}, 전체 {len(every)}개 중)' if picked else ''}"
                    f" — 가장 빠른 만료 {first['대상']} {first['만료(KST)']} ({'1일 미만' if first['_d'] == 0 else str(first['_d']) + '일'}). ")
            if soon or notice:
                parts = ([f"{w}일 안 만료·만료됨 {soon}개"] if soon else []) + ([f"{w}~{n}일 {notice}개"] if notice else [])
                head += " · ".join(parts) + "."
            else:
                # "Nothing soon" is about the table only: the node files are not in it, and with
                # something unread it is about what was read (QA F2).
                head += f"{scope} 중 {n}일 안에 만료되는 것은 없습니다(노드 안 파일 인증서는 읽지 않음)."
        else:
            head = (f"VKS·Supervisor 인증서 {len(shown)}개{f'({picked}, 전체 {len(every)}개 중)' if picked else ''}"
                    " — 만료일을 하나도 읽지 못했습니다.")
        if partial and dated:
            head += " 읽지 못한 것이 있습니다(아래)."
        if picked:
            rest = self._shown([r for r in every if r not in rows])
            r_soon, r_notice = self._counts(rest)
            if r_soon or r_notice:
                parts = ([f"{w}일 안 {r_soon}개"] if r_soon else []) + ([f"{w}~{n}일 {r_notice}개"] if r_notice else [])
                head += f" 나머지 {len(rest)}개 중 " + " · ".join(parts) + "."
        for x in shown:
            x.pop("_d")
        extra = []
        if any(r["target"].startswith("VKS ") for r in rows):
            extra.append(VKS_RENEW)
        if any(r["target"].startswith("Supervisor ") for r in rows):
            extra.append(SUP_WARN)
        extra.append(NOT_READ)
        return self._fit(head, shown, "읽지 못한 것: " + " / ".join(notes) if notes else "", " ".join(extra), used)

    def _fit(self, head: str, rows: List[Dict[str, Any]], unread: str, extra: str,
             used: Dict[str, Any]) -> Dict[str, Any]:
        """head, the table, what was not read, the fixed lines -- within the cap. The fixed lines go first, then
        table rows from the end (the latest expiries), and only then is the unread line shortened (QA P3: rows
        were cut to one before the fixed paragraph went)."""
        cap = self.s.max_response_chars

        def table(part: List[Dict[str, Any]]) -> str:
            if not part:
                return ""
            cols = list(part[0])
            out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
            out += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in part]
            return "\n".join(out)

        def build(keep: int, note: str, tail: str) -> Dict[str, Any]:
            first = head + (f" 표시 {keep}/{len(rows)}(만료 빠른 순) — 이어보기 없음, 이름을 붙여 다시 물어 주세요."
                            if keep < len(rows) else "")
            reply = "\n\n".join(b for b in (first, table(rows[:keep]), note, tail) if b)
            return {"status": "ok", "ok": True, "reply": reply, "used": used, "next": list(NEXT),
                    "note": "Print `reply` verbatim, the whole table. One call answered it."}

        def size(value: Dict[str, Any]) -> int:
            return len(json.dumps(value, ensure_ascii=False, indent=2))
        keep, note, tail = len(rows), unread, extra
        out = build(keep, note, tail)
        if size(out) > cap:
            tail = NOT_READ if NOT_READ in extra else ""
            out = build(keep, note, tail)
        if size(out) > cap:
            tail = ""
            out = build(keep, note, tail)
        while keep > 1 and size(out) > cap:
            keep -= 1
            out = build(keep, note, tail)
        while note and size(out) > cap:
            over = size(out) - cap
            note = note[:max(0, len(note) - over - 4)].rstrip() + " …" if len(note) - over > 40 else ""
            out = build(keep, note, tail)
        return out

    async def _fill_endpoints(self, sups: List[Dict[str, str]], used: Dict[str, Any]) -> None:
        """The Supervisor API address when the summaries leave it out.

        159 (vCenter 9.1, 11-12): the summaries' `apiendpoint` (added in 9.1.0.0, "missing if not yet configured")
        came back empty for a running Supervisor whose certificate the 9.1 API did give. The older cluster view keeps
        `api_server_cluster_endpoint` -- "the one configured in kubeconfig after login" (7.0 spec) -- under the
        cluster id, which a cluster-based Supervisor shares; else the one enabled cluster when there is one Supervisor.
        """
        found: Dict[str, str] = {}
        listed: Optional[List[Dict[str, Any]]] = None
        for sup in [s for s in sups if not s["endpoint"]]:
            for cluster in (sup["id"],):
                try:
                    st, info = await self._vc_get(f"/api/vcenter/namespace-management/clusters/{cluster}")
                except Exception:                         # noqa: BLE001 - the next way, then "not found"
                    st, info = 0, None
                if st == 200 and isinstance(info, dict) and info.get("api_server_cluster_endpoint"):
                    sup["endpoint"] = str(info["api_server_cluster_endpoint"])
                    found[sup["name"]] = "clusters/{id}"
            if sup["endpoint"]:
                continue
            if listed is None:
                try:
                    st, body = await self._vc_get("/api/vcenter/namespace-management/clusters")
                    listed = [c for c in body if isinstance(c, dict)] if st == 200 and isinstance(body, list) else []
                except Exception:                         # noqa: BLE001
                    listed = []
            named = [c for c in listed if str(c.get("cluster_name") or "") == sup["name"]]
            pick = named or (listed if len(listed) == 1 and len(sups) == 1 else [])
            if len(pick) == 1 and pick[0].get("cluster"):
                try:
                    st, info = await self._vc_get(f"/api/vcenter/namespace-management/clusters/{pick[0]['cluster']}")
                except Exception:                         # noqa: BLE001
                    st, info = 0, None
                if st == 200 and isinstance(info, dict) and info.get("api_server_cluster_endpoint"):
                    sup["endpoint"] = str(info["api_server_cluster_endpoint"])
                    found[sup["name"]] = "clusters list"
        if found:
            used["endpoint_from"] = found

    def _why(self, exc: BaseException) -> str:
        """The `detail` of a failed vCenter read: the exception's kind and text without either account, clipped
        (#764 K-57 -- it went out as it was, and a client library that repeats the request repeats the sign-in)."""
        cfg = getattr(self.client, "config", None)
        text = failure_text(exc, str(getattr(cfg, "vc_user", "") or ""), str(getattr(cfg, "vc_password", "") or ""))
        return scrub_text(text, self.s.user, self.s.password)

    @staticmethod
    def _fail(detail: str, reply: str) -> Dict[str, Any]:
        return {"error": "query_failed", "detail": detail, "suggested_reply": reply,
                "note": "Reply with `suggested_reply` only.", "used": {"source": "vks certificates"}}

    # --------------------------------------------------------- presence
    def _host(self) -> str:
        return self.s.base_url.split("://", 1)[-1].split("/", 1)[0]

    async def supervisors(self) -> Dict[str, Any]:
        """How many Supervisors this vCenter has (one read of its list), for the gateway's PRESENCE_MARK call.

        An empty list from the API that answered is a fact about this vCenter. A list API that is missing, refused,
        failed or answered in another shape is not "none". The host is a top-level key: lean mode keeps only
        op_id and source of `used` (tools.slim_result), and the gateway names the vCenter in its sentence."""
        host = self._host()
        used = {"source": "vks certificates", "query": "supervisors/summaries"}
        # A local budget: self._deadline belongs to a certificate answer that may be running beside this one.
        deadline = time.monotonic() + self.s.timeout
        try:
            prepared = PreparedRequest(method="GET",
                                      url=f"{self.s.base_url}/api/vcenter/namespace-management/supervisors/summaries")
            status, body, _ = await asyncio.wait_for(self.client.send(prepared),
                                                     max(0.5, deadline - time.monotonic()))
        except Exception as exc:                          # noqa: BLE001
            return self._fail(self._why(exc),
                              f"Supervisor 목록을 vCenter 에서 읽지 못했습니다({type(exc).__name__}).")
        if status != 200:
            return self._fail(f"summaries HTTP {status}", f"Supervisor 목록을 읽지 못했습니다(HTTP {status}).")
        items = body.get("items") if isinstance(body, dict) else None
        if not isinstance(items, list) or not all(
                isinstance(it, dict) and isinstance(it.get("info") or {}, dict) for it in items):
            # ListResult.items is required: another shape (an HTML page, {}, an error body) is not an empty list.
            return self._fail("summaries: unexpected body", "Supervisor 목록 응답의 모양이 예상과 달라 읽지 못했습니다.")
        sups = [{"name": str((it.get("info") or {}).get("name") or it.get("supervisor") or ""),
                 "config_status": str((it.get("info") or {}).get("config_status") or "")} for it in items]
        # `running` counts all of them: the names are cut at ten, and "none is RUNNING" said from the first ten
        # would be a guess about the rest (#582 QA Q4).
        return {"status": "ok", "ok": True, "used": used, "vcenter": host, "supervisor_count": len(sups),
                "running": sum(1 for s in sups if s["config_status"].upper() == "RUNNING"),
                "supervisors": sups[:10], "reply": f"vCenter({host}) 의 Supervisor {len(sups)}개."}

    # ------------------------------------------------------------- entry
    async def answer(self, request: str, name: str = "") -> Dict[str, Any]:
        used: Dict[str, Any] = {"source": "vks certificates",
                                "query": "supervisors/summaries + certificates + cluster.x-k8s.io machines"}
        files = asks_file_certificates(request)
        if files:
            # Asked for a node file certificate: no API has it, and the table would put another certificate's
            # date where that one's should be (QA F2). Say so, and where the check commands are -- no read at all.
            names = "·".join(dict.fromkeys(f.upper() if len(f) <= 4 else f for f in files))
            return {"status": "ok", "ok": True, "used": {**used, "query": "none (node file certificates)"},
                    "reply": FILE_CERTS.format(names=names), "next": list(FILE_NEXT),
                    "note": "Print `reply` verbatim."}
        self._deadline = time.monotonic() + self.s.budget
        try:
            status, body = await self._vc_get("/api/vcenter/namespace-management/supervisors/summaries")
        except Exception as exc:                          # noqa: BLE001
            return self._fail(self._why(exc),
                              f"Supervisor 목록을 vCenter 에서 읽지 못했습니다({type(exc).__name__}). "
                              "VKS 인증서 만료일은 확인하지 못했습니다.")
        if status == 404:
            return self._fail("summaries 404", "이 vCenter 에는 Supervisor 목록 API 가 없습니다(vSphere 8.0 U1 이전). "
                                               "VKS 인증서 만료일은 확인하지 못했습니다.")
        if status != 200:
            return self._fail(f"summaries HTTP {status}",
                              f"Supervisor 목록을 읽지 못했습니다(HTTP {status}). VKS 인증서 만료일은 확인하지 못했습니다.")
        items = body.get("items") if isinstance(body, dict) else body
        sups = []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            info = it.get("info") or {}
            sups.append({"id": str(it.get("supervisor") or ""), "name": str(info.get("name") or it.get("supervisor") or ""),
                         "endpoint": str(info.get("apiendpoint") or "")})
        if not sups:
            # The list API answered and it is empty: there is no Supervisor, so
            # no Supervisor or VKS certificate either -- a fact, not a guess.
            return {"status": "ok", "ok": True, "used": used, "absent_means_none": True,
                    "reply": "이 vCenter 에는 Supervisor 가 없습니다 — 그래서 Supervisor·VKS 인증서도 없습니다.",
                    "note": "Print `reply` verbatim."}
        namespaces: Dict[str, List[str]] = {}
        notes: List[str] = []
        if any(not s["endpoint"] for s in sups):
            await self._fill_endpoints(sups, used)
        for s in sups:
            if not s["endpoint"]:
                notes.append(f"{s['name']}: Supervisor API 주소를 찾지 못함(summaries 의 apiendpoint, clusters 의 "
                             "api_server_cluster_endpoint) — 엔드포인트·VKS 는 읽지 않음")
        logs_in = self.s.login and bool(self.s.user and self.s.password)
        if logs_in:
            try:
                st, ns_body = await self._vc_get("/api/vcenter/namespaces/instances/v2")
                if st == 200:
                    for n in (ns_body if isinstance(ns_body, list) else []):
                        if isinstance(n, dict):
                            namespaces.setdefault(str(n.get("supervisor") or ""), []).append(str(n.get("namespace") or ""))
                else:
                    notes.append(f"vSphere 네임스페이스 목록 HTTP {st}")
            except Exception as exc:                      # noqa: BLE001
                notes.append(f"vSphere 네임스페이스 목록 실패({type(exc).__name__})")
        elif not self.s.login:
            notes.append("VKS 클러스터 인증서는 읽지 않음(VKS_SUPERVISOR_LOGIN=off)")
        else:
            notes.append("VKS 클러스터 인증서는 읽지 않음 — 읽기 전용 Supervisor 계정(VKS_SUPERVISOR_USER·"
                         "VKS_SUPERVISOR_PASSWORD)을 설정하면 읽습니다")
        rows: List[Dict[str, Any]] = []
        tasks = {asyncio.ensure_future(self._supervisor_rows(s, namespaces.get(s["id"], []), rows, notes)): s
                 for s in sups}
        done, pending = await asyncio.wait(list(tasks), timeout=max(0.5, self._deadline - time.monotonic()))
        for t in pending:
            t.cancel()
            notes.append(f"{tasks[t]['name']}: {self.s.budget:.0f}초 안에 끝나지 않아 일부만 표시")
        for t in done:
            exc = t.exception()
            if exc is not None:
                log.info("vks certs: %s failed: %r", tasks[t]["name"], exc)
                notes.append(f"{tasks[t]['name']}: 읽기 실패({type(exc).__name__})")
        every = list(rows)
        picked = ""
        want = (name or "").strip().lower()
        low = (request or "").lower()
        known = {n for r in rows for n in r.get("names", ()) if n and n.lower() not in _SUBJECT_WORDS}
        hit = [n for n in known if (want and n.lower() == want)
               or (len(n) >= 3 and re.search(rf"(?<![a-z0-9-]){re.escape(n.lower())}(?![a-z0-9-])", low))]
        if hit:
            keep = [r for r in rows if any(h in r.get("names", ()) for h in hit) or (r.get("supervisor") in hit)]
            if keep:
                rows = keep
                picked = ", ".join(sorted(hit))
        elif want and want not in _SUBJECT_WORDS | {"슈퍼바이저", "수퍼바이저", "쿠버네티스"}:
            notes.insert(0, f"'{name}' 이름의 Supervisor·VKS 클러스터가 없어 전체를 보임")
        return self._render(rows, every, notes, picked, used)
