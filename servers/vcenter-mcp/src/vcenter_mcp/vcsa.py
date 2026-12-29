"""vCenter itself: the appliance's services and health marks, and the certificates it holds.

GSS runbooks "vCenter Unreachable" and "vCenter Certificates" (2026-11-21). Two answers:

1. Services. "vCenter 서비스 상태 보여줘", "중지된 vCenter 서비스 있어?", "vpxd 서비스 상태" and "vCenter 헬스 상태" had no
   route of their own: they went to the API search, which picks a different operation by the words around them (or asks
   "무엇의 목록인지 알려 주세요"). One question now reads the services vCenter runs (``/api/vcenter/services``: state,
   startup type, health), the appliance's health marks (``/api/appliance/health/*``) and its uptime
   (``/api/appliance/system/uptime``).
2. Certificates. A certificate question was pinned to the Machine SSL certificate alone
   (``/api/vcenter/certificate-management/vcenter/tls``), with a note that the STS signing certificate is "a different
   object". The same question now reads the three sets the REST API has -- Machine SSL, the STS signing chains
   (``.../signing-certificate``) and the trusted roots (``.../trusted-root-chains``) -- into one table, soonest expiry
   first.

Every call is a GET. What these values cannot say is said in the answer: when vCenter does not answer at all nothing
in it can be read (the reply points to the appliance's own page and shell), and the solution user certificates (vpxd,
vpxd-extension, machine, vsphere-webclient ... in VECS) have no REST API.

vCenter 자신의 서비스·헬스·인증서. 모두 읽기. 응답이 없으면 읽을 수 없다고, VECS 의 솔루션 사용자 인증서는 API 가 없다고 말한다.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote

from .invoker import PreparedRequest

log = logging.getLogger("vcenter_mcp.vcsa")

Row = Dict[str, Any]

SERVICES = "/api/vcenter/services"
UPTIME = "/api/appliance/system/uptime"
ADAPTERS = "/api/appliance/networking/interfaces"
# (path under /api/appliance/health, what the answer calls it). "system" is the appliance's overall mark.
HEALTH = (("system", "전체"), ("applmgmt", "관리 서비스"), ("database-storage", "DB 저장소"), ("load", "CPU 부하"),
          ("mem", "메모리"), ("storage", "디스크"), ("swap", "스왑"), ("software-packages", "패키지"))
HEALTH_KO = {"green": "정상", "yellow": "주의", "orange": "저하", "red": "위험", "gray": "알 수 없음"}
TLS = "/api/vcenter/certificate-management/vcenter/tls"
SIGNING = "/api/vcenter/certificate-management/vcenter/signing-certificate"
ROOTS = "/api/vcenter/certificate-management/vcenter/trusted-root-chains"
ROOTS_READ = 12                 # trusted root chains read one by one; more are counted, not read
WARN_DAYS, NOTICE_DAYS = 30, 90
TIMEOUT, BUDGET = 8.0, 25.0     # seconds per request, and for one answer

SERVICE_NEXT = ["vCenter 인증서 만료 상태", "호스트 목록 보여줘"]
CERT_NEXT = ["ESXi 호스트 인증서 만료일", "vCenter 서비스 상태 보여줘"]
UNREACHABLE = ("vCenter API 가 응답하지 않아 vCenter 안의 {what} 읽을 수 없습니다({why}). vCenter 가 응답하지 않을 때는 "
               "어플라이언스 관리 화면(https://<vCenter>:5480)이나 어플라이언스 셸의 `service-control --status --all` 로 "
               "확인합니다.")
# vCenter answered and refused this server's account: not "vCenter is down". The account's password is rotated by
# SDDC Manager / Fleet in VCF, and on that day "API 가 응답하지 않아 ... 5480" sent the operator to the wrong place.
LOGIN_FAILED = ("vCenter 는 응답했지만 이 서버의 계정으로 로그인하지 못해 vCenter 안의 {what} 읽을 수 없습니다({why}). "
                "vCenter 가 내려간 것이 아닙니다 — 이 서버에 설정된 vCenter 계정·암호(암호가 교체됐는지)와 SSO 를 확인합니다.")


class LoginRefused(str):
    """vCenter answered the login with 401/403: where and the code -- never the response body."""


class LoginError(str):
    """vCenter answered the login with something else (5xx, no session id): reached, and neither let in nor refused."""


class TlsFailed(str):
    """The TLS handshake with vCenter failed on this side (certificate not trusted)."""


LOGIN_ERROR = ("vCenter 는 응답했지만 로그인 요청에 오류를 돌려줘 vCenter 안의 {what} 읽을 수 없습니다({why}). 계정 문제인지 "
               "vCenter 쪽 문제인지는 이 값으로 알 수 없습니다 — vCenter 가 부팅 중이거나 SSO 에 문제가 있을 수 있으니 잠시 뒤 "
               "다시 묻거나 어플라이언스 관리 화면(https://<vCenter>:5480)에서 서비스를 확인합니다.")
TLS_FAILED = ("이 서버가 vCenter 의 TLS 인증서를 검증하지 못해 vCenter 안의 {what} 읽을 수 없습니다({why}). vCenter 가 "
              "내려갔는지는 이 값으로 알 수 없습니다 — vCenter 의 Machine SSL 인증서가 바뀌었다면 이 서버의 CA 번들을 "
              "갱신해야 합니다.")


def login_outcome(exc: BaseException) -> Optional[str]:
    """What a failed login was, from vc_client's LoginFailed (or its message, for a client that raises it untyped):
    LoginRefused for a 401/403, LoginError for another answer, TlsFailed for a certificate this side does not trust,
    the transport error's name when vCenter did not answer -- and None when the exception is not a login's.

    "login failed" is in the message however the login failed: read as "refused", a vCenter that was down answered
    "vCenter 가 내려간 것이 아닙니다 — 암호 확인" (Q776r2-1)."""
    text = str(exc)
    if "login failed" not in text.lower():
        return None
    status = getattr(exc, "status", None)
    transport = str(getattr(exc, "transport", "") or "")
    if not hasattr(exc, "status"):
        code = re.search(r"--\s*\S+:\s*HTTP (\d{3})(?!\d)", text)
        status = int(code.group(1)) if code else None
        kind = re.search(r"--\s*([A-Za-z]\w*(?:Error|Timeout|Exception))\b", text)
        transport = kind.group(1) if kind else ""
    host, path = str(getattr(exc, "host", "") or ""), str(getattr(exc, "path", "") or "")
    if not host:
        found = re.search(r"login failed for (\S+) --", text, re.I)
        host = found.group(1) if found else ""
    if not path:
        found = re.search(r"--\s*(/\S+):", text)
        path = found.group(1) if found else ""
    where = " ".join(p for p in (host, path) if p)
    if status in (401, 403):
        return LoginRefused(f"{where}: HTTP {status}".lstrip(": "))
    if status in (200, 201):
        return LoginError(f"{where}: 세션 id 없는 응답".lstrip(": "))
    if status is not None:
        return LoginError(f"{where}: HTTP {status}".lstrip(": "))
    if re.search(r"CERTIFICATE_VERIFY_FAILED|certificate verify|\[SSL", text, re.I):
        return TlsFailed(transport or "TLS")
    if not transport:
        return LoginError(f"{where}: 세션 id 없는 응답".lstrip(": "))
    return transport                                       # did not answer: the caller's own words for that


NOT_IN_API = ("솔루션 사용자 인증서(vpxd·vpxd-extension·machine·vsphere-webclient 등, VECS 저장소)는 REST API 가 없어 읽지 "
              "않았습니다 — 어플라이언스 셸의 vecs-cli 로 확인합니다.")

# ------------------------------------------------------------------ which sentences
# vCenter said as itself, or one of its services by a name nothing else has.
_VC_WORD = re.compile(r"v\s*center|v\s*센터|브이\s*센터|(?<![a-z])vcsa(?![a-z])|어플라이언스|appliance", re.I)
_OWN_SERVICE = re.compile(r"(?<![a-z0-9-])(?:vpxd(?:-svcs)?|vsphere-ui|vmon|lookupsvc|(?:vmware-)?vpostgres|rhttpproxy"
                          r"|vapi-endpoint|vlcm|vstats|applmgmt|updatemgr|content-library|perfcharts|trustmanagement"
                          r"|certificatemanagement)(?![a-z0-9-])", re.I)
_SERVICE_WORD = re.compile(r"서비스|(?<![a-z])services?(?![a-z])|데몬|(?<![a-z])daemons?(?![a-z])", re.I)
_STATE_ASKED = re.compile(r"상태|현황|헬스|건강|정상|이상|문제|괜찮|중지|정지|멈춘|멈췄|죽은|죽었|내려간|내려갔|꺼진|꺼졌|실행|동작"
                          r"|목록|리스트|전체|전부|확인|보여|알려|점검|체크|있어|있나|있는|몇\s*개|개수"
                          r"|(?<![a-z])(?:status|state|health|healthy|stopped|down|running|started|list|show|check|all)"
                          r"(?![a-z])", re.I)
# "vCenter 헬스 상태", "VCSA health", "vCenter 어플라이언스 상태", "vCenter 상태 보여줘", "vCenter 정상이야?": vCenter and,
# right after it, how it is doing. Not "vCenter 에 연결된 호스트 상태".
# A bare "appliance health storage" is the API's own wording for one operation and stays with the search (regress-50).
_VC_NAME = re.compile(r"v\s*center|v\s*센터|브이\s*센터|(?<![a-z])vcsa(?![a-z])", re.I)
_VC_HEALTH = re.compile(r"(?:v\s*center|v\s*센터|브이\s*센터|(?<![a-z])vcsa(?![a-z]))\s*(?:서버|server)?\s*"
                        r"(?:어플라이언스|appliance)?\s*(?:의|가|는|이)?\s*"
                        # One of the health marks this answer reads, named: "vCenter DB 상태", "vCenter 메모리 상태".
                        r"(?:(?:db|데이터베이스|database|메모리|memory|스왑|swap|cpu)\s*)?(?:is\s+)?"
                        r"(?:헬스|건강|상태|정상|괜찮|이상\s*(?:없|있)|(?<![a-z])(?:health|status|healthy|ok|okay)(?![a-z]))", re.I)
# How long it has been up, or whether it restarted -- asked, not ordered ("vCenter 재시작해줘" is not a question).
_UPTIME_ASKED = re.compile(r"업\s*타임|(?<![a-z])uptime(?![a-z])|가동\s*시간|언제\s*(?:재시작|재부팅|리부팅|켜)"
                           r"|마지막\s*(?:재시작|재부팅|리부팅)|last\s+(?:reboot|restart)"
                           r"|(?:재시작|재부팅|리부팅)\s*(?:됐|되었|된\s*적|했어|했나|한\s*적)", re.I)
# Not a state: how to start or restart one, why, what it means, its logs, an alarm. Not another product's services
# (Supervisor, NSX, SDDC Manager, Operations ...), not a host's (hostd, vpxa), not a VM's, and not the settings the
# appliance API holds elsewhere (SSH, NTP, DNS, syslog, backup, update, licence).
_SERVICE_NOT = re.compile(
    r"방법|절차|어떻게|하는\s*법|해결|조치|복구|시작하|시작시|재시작\s*(?:방법|하|시)|restart\s+(?:the|a|vpxd|service)|중지하|중지시"
    r"|(?<![a-z])(?:how|why|fix|resolve|troubleshoot)(?![a-z])|원인|이유|왜"
    r"|뭐야|무엇|뜻|의미|이란|역할|차이|개념|설명|(?<![a-z])(?:what\s+is|meaning|difference)(?![a-z])"
    r"|(?<![a-z])kbs?(?![a-z])|문서|가이드|guide|매뉴얼|manual"
    r"|로그|(?<![a-z])logs?(?![a-z])|알림|알람|경보|경고|(?<![a-z])(?:alerts?|alarms?|warnings?)(?![a-z])|이벤트|events?"
    r"|그래프|차트|추이|추세|트렌드|(?<![a-z])(?:charts?|graphs?|trends?)(?![a-z])"
    r"|supervisor|슈퍼\s*바이저|수퍼\s*바이저|(?<![a-z])(?:vks|tkgs?|k8s|nsx|sddc|avi|aria)(?![a-z])|kubernetes|쿠버네티스"
    r"|operations|automation|로드\s*밸런서|load\s*balancer|(?<![a-z])edge(?![a-z])|엣지|fleet|플릿"
    # "vCenter vSAN 서비스 상태" asks vSAN's health, not the vsan-health service's state (Q776-7).
    r"|(?<![a-z])vsan(?![a-z])"
    r"|호스트|(?<![a-z])(?:hosts?|esxi?\d*|hostd|vpxa)(?![a-z])|(?<![a-z])vms?(?![a-z0-9])|가상\s*머신|게스트|guest"
    r"|(?<![a-z])(?:ssh|ntp|dns|syslog|snmp|smtp)(?![a-z])|백업|backup|업데이트|update|패치|patch|업그레이드|upgrade"
    r"|라이선스|라이센스|licen[cs]e|계정|account|권한|permission|역할|role|인증서|certificate"
    r"|데이터스토어|datastore|클러스터|cluster|네트워크|network|디스크\s*사용|용량|사용량|사용률|(?<![a-z])usage(?![a-z])", re.I)


def asks_services(request: str) -> bool:
    """"vCenter 서비스 상태 보여줘", "중지된 vCenter 서비스 있어?", "vpxd 서비스 상태", "vCenter 헬스 상태",
    "VCSA health", "vCenter 정상이야?"."""
    from .kb import without_state_ask           # "상태 어떻게 돼 있어?" asks the state, not a how-to
    text = without_state_ask(request or "")
    if _SERVICE_NOT.search(text):
        return False
    if _VC_HEALTH.search(text) or (_VC_NAME.search(text) and _UPTIME_ASKED.search(text)):
        return True
    if _OWN_SERVICE.search(text):
        return bool(_STATE_ASKED.search(text) or _SERVICE_WORD.search(text))
    return bool(_VC_WORD.search(text) and _SERVICE_WORD.search(text) and _STATE_ASKED.search(text))


# "VCSA 네트워크 어댑터 상태": the appliance's own NIC. The whole sentence, nothing beside it (an allow-list, docs/KOREAN-
# PHRASING-CHECKLIST.md): with a bare "vCenter" the word may be where the VMs' NICs are looked for, so that one needs
# "서버" or "어플라이언스" behind it.
_ADAPTERS_ASKED = re.compile(
    r"\s*(?:vcsa|v\s*center\s*(?:서버|server|어플라이언스|appliance))\s*(?:의|에)?\s*"
    r"(?:네트워크|network)?\s*(?:어댑터|adapters?|인터페이스|interfaces?|카드|(?<![a-z])nics?(?![a-z]))\s*(?:의|은|는|이|가|을|를)?\s*"
    r"(?:(?:링크|link)\s*)?(?:상태|정보|현황|목록|status|state|info)?\s*(?:은|는|이|가|을|를|좀)?\s*"
    r"(?:보여\s*(?:줘요?|주세요)|알려\s*(?:줘요?|주세요)|확인\s*(?:해\s*줘|해\s*주세요)?|조회\s*(?:해\s*줘|해\s*주세요)?|어때요?|괜찮아)?\s*[?？.!]*\s*",
    re.I)


def asks_adapters(request: str) -> bool:
    """"VCSA 네트워크 어댑터 상태", "vCenter 어플라이언스 NIC 상태"."""
    return bool(_ADAPTERS_ASKED.fullmatch(request or ""))


_CERT_WORD = re.compile(r"인증서|certificates?|(?<![a-z])certs?(?![a-z])", re.I)
_STS_SAID = re.compile(r"(?<![a-z])sts(?![a-z])|서명\s*인증서|signing|사이닝|토큰\s*서명", re.I)
_ROOT_SAID = re.compile(r"신뢰\s*(?:할\s*수\s*있는\s*)?루트|루트\s*인증서|trusted\s*roots?|root\s*(?:ca|cert)|(?<![a-z])vmca(?![a-z])"
                        r"|(?<![a-z])ca\s*인증서", re.I)
_SSL_SAID = re.compile(r"machine\s*ssl|머신\s*ssl|(?<![a-z])(?:ssl|tls)(?![a-z])", re.I)
_SOLUTION_SAID = re.compile(r"솔루션\s*(?:사용자|유저)|solution\s*users?|(?<![a-z])vecs(?![a-z])|vpxd-extension"
                            r"|vsphere-webclient", re.I)
_CERT_NOT = re.compile(
    r"교체|갱신|재발급|재생성|바꾸|바꿔|변경|rotate|rotation|renew|replace|regenerat|방법|절차|어떻게|하는\s*법"
    r"|(?<![a-z])(?:how|why|fix|resolve)(?![a-z])|원인|이유|왜|뭐야|무엇|뜻|의미|이란|차이|개념|설명"
    r"|(?<![a-z])kbs?(?![a-z])|문서|가이드|guide|매뉴얼|manual|로그|(?<![a-z])logs?(?![a-z])"
    r"|알림|알람|경보|(?<![a-z])(?:alerts?|alarms?)(?![a-z])|이벤트|events?"
    r"|supervisor|슈퍼\s*바이저|수퍼\s*바이저|(?<![a-z])(?:vks|tkgs?|k8s|nsx|sddc|avi|aria)(?![a-z])|kubernetes|쿠버네티스"
    r"|operations|automation|fleet|플릿|호스트|(?<![a-z])(?:hosts?|esxi?\d*)(?![a-z])", re.I)


def asks_other_certificates(request: str) -> bool:
    """A vCenter certificate the pinned route's words do not reach: "신뢰 루트 인증서 목록", "STS 인증서",
    "vCenter 인증서 전부 보여줘". The sentences the pinned route takes come here by that route (tools.py)."""
    text = request or ""
    if not _CERT_WORD.search(text) or _CERT_NOT.search(text):
        return False
    return bool(_STS_SAID.search(text) or _ROOT_SAID.search(text) or _SOLUTION_SAID.search(text)
                or _MACHINE_SSL_SAID.search(text)       # "머신SSL 인증서" written as one word was a VM list
                or (_VC_WORD.search(text) and _STATE_ASKED.search(text)))


_MACHINE_SSL_SAID = re.compile(r"machine\s*ssl|머신\s*ssl", re.I)
# Asked beside the vCenter certificates and not in this table: said, so half an answer is not read as the whole.
_OTHER_PRODUCT = re.compile(r"(?<![a-z])(nsx|sddc(?:\s*manager)?|vcf|operations|automation|aria|avi)(?![a-z])", re.I)
_HOST_SAID = re.compile(r"호스트|(?<![a-z])(?:hosts?|esxi?\d*)(?![a-z])", re.I)
# An order, not "등록된 인증서 보여줘" (which asks what is there; Q776r2-4).
# The ending does not make it less of an order (#764 K-56, Q776r3-1): "만료된 신뢰 루트 인증서 삭제" ends in the noun, and
# "… 삭제 부탁해", "… 제거 요청", "… 삭제 바랍니다", "… 삭제하고 싶어", "… 삭제할래" use another ending -- each got the table
# without the line that nothing is deleted here. A noun that goes on ("삭제 이력", "추가 일자", "등록 상태") asks what is there.
_CHANGE_ASKED = re.compile(r"(?:삭제|제거|추가|등록)\s*(?:해|하자|시켜|좀|부탁|요청|바람|바랍|하고\s*싶|할래|할게|[.!~\s]*$)"
                           r"|지워\s*(?:줘|주|라)|지우자"
                           r"|(?<![a-z])(?:delete|remove|import)(?![a-z])|(?<![a-z])add\s+(?:a|the|this)(?![a-z])", re.I)
# "vCenter 와 VCF 인증서 만료일" (K-56, Q776r3-2): VCF joined to vCenter by "and" is the other thing asked about, not where
# this vCenter lives ("VCF 9 vCenter 인증서") -- the line that VCF's certificates are not read here was dropped for both.
_VC_SPELT = r"(?:v\s*center|v\s*센터|브이\s*센터|vcsa)"
_JOINED_BY = r"\s*(?:와|과|이?랑|하고|및|그리고|&|\+|(?<![a-z])and(?![a-z]))\s*"
_VCF_BESIDE_VCENTER = re.compile(rf"(?<![a-z]){_VC_SPELT}{_JOINED_BY}vcf(?![a-z])|(?<![a-z])vcf{_JOINED_BY}{_VC_SPELT}", re.I)
_HEALTH_SAID = ((re.compile(r"(?<![a-z])db(?![a-z])|데이터베이스|database", re.I), "DB 저장소"),
                (re.compile(r"메모리|(?<![a-z])memory(?![a-z])", re.I), "메모리"),
                (re.compile(r"(?<![a-z])cpu(?![a-z])", re.I), "CPU 부하"),
                (re.compile(r"스왑|(?<![a-z])swap(?![a-z])", re.I), "스왑"))
_PRINT_ASKED = re.compile(r"thumbprint|fingerprint|지문|일련\s*번호|시리얼|(?<![a-z])serial(?![a-z])", re.I)
# What the sentence may call a service whose id says it another way.
_SERVICE_ALIAS = (("vcha", r"v\s*center\s*-?\s*ha(?![a-z])|v\s*센터\s*ha(?![a-z])|(?<![a-z])vcha(?![a-z])|고가용성"),
                  ("content-library", r"콘텐츠\s*라이브러리|컨텐츠\s*라이브러리|content\s+library"),
                  ("vmware-vpostgres", r"(?<![a-z])postgres(?:ql)?(?![a-z])"))


# ------------------------------------------------------------------ certificates
_PEM = re.compile(r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", re.S)


def pem_facts(pem: str) -> List[Row]:
    """Subject CN, issuer CN and notAfter of every certificate in a PEM text (the small X.509 reader the VKS
    certificate answer uses, so no `cryptography` package is needed). A body that cannot be read is left out."""
    from .vks_certs import cert_facts
    out = []
    for m in _PEM.finditer(pem or ""):
        try:
            out.append(cert_facts(base64.b64decode("".join(m.group(1).split()))))
        except Exception:                               # noqa: BLE001 - a body we cannot read is "not read"
            continue
    return out


def _stamp(text: Any) -> Optional[datetime]:
    if not isinstance(text, str) or not text:
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _cn(dn: Any) -> str:
    m = re.search(r"(?:^|,)\s*CN=([^,]+)", str(dn or ""), re.I)
    return (m.group(1).strip() if m else str(dn or "").strip())[:48]


def _chains(body: Any) -> List[str]:
    """Every PEM text under a certificate-management answer, whatever the nesting (cert_chain inside cert_chain)."""
    found: List[str] = []

    def walk(value: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(value, str):
            if "BEGIN CERTIFICATE" in value:
                found.append(value)
        elif isinstance(value, list):
            for item in value:
                walk(item, depth + 1)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item, depth + 1)
    walk(body)
    return found


def _left_and_status(row: Dict[str, Any]) -> str:
    """"341일, 정상"; for 0 the status alone ("❗ 1일 미만 남음"): "0일" read as none left, and the status says it."""
    return row["상태"] if row["남은 일"] == 0 else f"{row['남은 일']}일, {row['상태']}"


def cert_status(days: Optional[int]) -> str:
    if days is None:
        return "만료일 읽지 못함"
    if days < 0:
        return f"❗ 만료됨({-days}일 지남)"
    if days == 0:
        # timedelta.days floors: 0 is "some hours left", and "0일 남음" read as none left (#1074 QA P3-3).
        return "❗ 1일 미만 남음"
    if days < WARN_DAYS:
        return f"❗ {days}일 남음"
    return "주의(90일 이내)" if days < NOTICE_DAYS else "정상"


# ------------------------------------------------------------------ services
def service_rows(body: Any) -> List[Row]:
    """/api/vcenter/services as plain rows. The answer is a map of service id -> info; the older /rest form
    ({"value": [{"key", "value"}]}) is read too."""
    if isinstance(body, dict) and isinstance(body.get("value"), (list, dict)):
        body = body["value"]
    pairs: List[Tuple[str, Any]] = []
    if isinstance(body, dict):
        pairs = list(body.items())
    elif isinstance(body, list):
        pairs = [(str(it.get("key") or ""), it.get("value")) for it in body if isinstance(it, dict)]
    rows = []
    for sid, info in pairs:
        if not sid or not isinstance(info, dict):
            continue
        messages = [str(m.get("default_message") or "") for m in (info.get("health_messages") or []) if isinstance(m, dict)]
        rows.append({"id": str(sid), "state": str(info.get("state") or "").upper(),
                     "startup": str(info.get("startup_type") or "").upper(),
                     "health": str(info.get("health") or "").upper(), "message": next((m for m in messages if m), "")})
    rows.sort(key=lambda r: r["id"])
    return rows


def adapter_rows(body: Any) -> List[Row]:
    """/api/appliance/networking/interfaces as table rows. A state that is not up or down is given as it came, and a
    missing one is "읽지 못함"."""
    if isinstance(body, dict):
        body = body.get("value")
    rows = []
    for one in body if isinstance(body, list) else []:
        if not isinstance(one, dict) or not one.get("name"):
            continue
        state, v4 = str(one.get("status") or ""), one.get("ipv4") if isinstance(one.get("ipv4"), dict) else {}
        address = str(v4.get("address") or "")
        rows.append({"어댑터": str(one["name"]), "상태": {"up": "연결됨", "down": "끊김"}.get(state.lower(), state or "읽지 못함"),
                     "IPv4": (f"{address}/{v4['prefix']}" if v4.get("prefix") is not None else address) if address else "-",
                     "게이트웨이": str(v4.get("default_gateway") or "-"), "할당": str(v4.get("mode") or "-"),
                     "MAC": str(one.get("mac") or "-")})
    return rows


_STATE_KO = {"STARTED": "실행 중", "STOPPED": "중지됨", "STARTING": "시작 중", "STOPPING": "중지 중"}
_STARTUP_KO = {"AUTOMATIC": "자동", "MANUAL": "수동", "DISABLED": "비활성"}


def service_status(r: Row) -> str:
    """One cell: ❗ on a service that should be running and is not, or that says it is degraded. A stopped service
    whose startup is manual or disabled is how it was set, not an outage."""
    state, startup, health = r.get("state") or "", r.get("startup") or "", r.get("health") or ""
    if state != "STARTED":
        word = _STATE_KO.get(state, state or "상태 값 없음")
        if startup == "AUTOMATIC" or not startup:
            return f"❗ {word}({state or '-'})"
        return f"{word}({_STARTUP_KO.get(startup, startup)} 시작)"
    if health == "DEGRADED":
        return "❗ 실행 중 · 저하(DEGRADED)"
    if health == "HEALTHY_WITH_WARNINGS":
        return "주의 · 실행 중(HEALTHY_WITH_WARNINGS)"
    return "정상" if health == "HEALTHY" else "실행 중(헬스 값 없음)"


def _duration(seconds: Any) -> str:
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds < 0:
        return ""
    days, rest = divmod(int(seconds), 86400)
    hours, minutes = rest // 3600, (rest % 3600) // 60
    return f"{days}일 {hours}시간" if days else (f"{hours}시간 {minutes}분" if hours else f"{minutes}분")


def _table(rows: Sequence[Row]) -> str:
    if not rows:
        return ""
    cols = list(rows[0])
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in rows]
    return "\n".join(out)


class Vcsa:
    """The two answers for vcenter_query."""

    def __init__(self, client: Any, base_url: str, cap: int = 2800, *,
                 now: Optional[Callable[[], datetime]] = None, vc_host: str = ""):
        self.client = client
        self.base_url = base_url
        self.cap = cap
        self.vc_host = vc_host
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._deadline = 0.0

    @classmethod
    def from_config(cls, config, client) -> "Vcsa":
        host = getattr(config, "vc_host", "") or ""
        return cls(client, str(getattr(config, "base_url", "") or (f"https://{host}" if host else "")),
                   int(getattr(config, "max_response_chars", 2800) or 2800), vc_host=host)

    async def _get(self, path: str) -> Tuple[int, Any]:
        """(status, body); status 0 with the exception's name when the request did not come back."""
        left = max(0.5, min(TIMEOUT, self._deadline - time.monotonic()))
        try:
            status, body, _ = await asyncio.wait_for(
                self.client.send(PreparedRequest(method="GET", url=f"{self.base_url}{path}")), left)
        except Exception as exc:                        # noqa: BLE001
            log.info("vcsa: GET %s failed: %s", path, exc)
            return 0, login_outcome(exc) or type(exc).__name__
        return int(status), body

    @staticmethod
    def _no_answer(what: str, body: Any) -> str:
        """The reply when the first read did not come back: refused at the login, or no answer at all."""
        text = (LOGIN_FAILED if isinstance(body, LoginRefused) else LOGIN_ERROR if isinstance(body, LoginError)
                else TLS_FAILED if isinstance(body, TlsFailed) else UNREACHABLE)
        return text.format(what=what, why=str(body))

    @staticmethod
    def _why(status: int, body: Any) -> str:
        return str(body) if status == 0 else f"HTTP {status}"

    @classmethod
    def _why_said(cls, status: int, body: Any) -> str:
        """`_why` with what a 401/403 means here: the account this server logs in with may not read it."""
        why = cls._why(status, body)
        return why + " — 이 서버 계정의 권한" if status in (401, 403) else why

    def _fit(self, head: str, rows: List[Row], tail: List[str], used: Row, nexts: List[str], cut: str) -> Row:
        """head, the table and the fixed lines within the cap: the fixed lines go from the last, then table rows from
        the end (the rows that matter are first). What was not read is in `head`, which is never given up: as a
        fixed line it went before the first table row did, and the head went on saying "모두 정상" (Q776-1)."""
        def build(keep: int, lines: List[str]) -> Row:
            first = head + (" " + cut.format(keep=keep, total=len(rows)) if keep < len(rows) else "")
            reply = "\n\n".join(b for b in (first, _table(rows[:keep]), " ".join(lines)) if b)
            return {"status": "ok", "ok": True, "reply": reply, "used": used, "next": list(nexts),
                    "note": "Print `reply` verbatim, the whole table. One call answered it."}

        def size(value: Row) -> int:
            return len(json.dumps(value, ensure_ascii=False, indent=2))
        keep, lines = len(rows), list(tail)
        out = build(keep, lines)
        while lines and size(out) > self.cap:
            lines.pop()
            out = build(keep, lines)
        while keep > 1 and size(out) > self.cap:
            keep -= 1
            out = build(keep, lines)
        return out

    # -------------------------------------------------------------- services
    async def services(self, request: str, name: str = "") -> Optional[Row]:
        """The service and health answer; None when the name asked for is not one of vCenter's services (the caller
        goes on as before)."""
        used = {"source": "vcenter appliance", "query": "vcenter/services + appliance/health + system/uptime"}
        self._deadline = time.monotonic() + BUDGET
        status, body = await self._get(SERVICES)
        if status == 0:
            # Nothing came back at all: the other reads would wait out the same timeout.
            return {"error": "query_failed", "detail": f"GET {SERVICES}: {body}", "used": used,
                    "suggested_reply": self._no_answer("서비스 상태는", body),
                    "note": "Reply with `suggested_reply` only."}
        rows = service_rows(body) if status == 200 else []
        wanted = self._named(rows, request, name)
        if wanted is None:
            return None
        marks = await asyncio.gather(*(self._get(f"/api/appliance/health/{key}") for key, _ in HEALTH),
                                     self._get(UPTIME))
        health = [(label, str(b).strip().strip('"').lower() if s == 200 and isinstance(b, str) else "", s, b)
                  for (key, label), (s, b) in zip(HEALTH, marks[:-1])]
        up = _duration(marks[-1][1]) if marks[-1][0] == 200 else ""
        if status != 200 and not any(color for _, color, _, _ in health):
            why = self._why(status, body)
            return {"error": "query_failed", "detail": f"GET {SERVICES}: {why}", "used": used,
                    "suggested_reply": (f"vCenter 서비스 상태와 어플라이언스 상태를 읽지 못했습니다({why}). 403 이면 이 서버의 "
                                        "vCenter 계정에 어플라이언스 조회 권한이 없는 것입니다."),
                    "note": "Reply with `suggested_reply` only."}

        # ---- the services
        for r in rows:
            r["status"] = service_status(r)
        flagged = [r for r in rows if r["status"].startswith("❗")]
        warned = [r for r in rows if r["status"].startswith("주의")]
        running = [r for r in rows if r["state"] == "STARTED"]
        idle = [r for r in rows if r["state"] != "STARTED" and not r["status"].startswith("❗")]
        whole = bool(re.search(r"목록|리스트|전체|전부|모두|모든|(?<![a-z])(?:list|all|every)(?![a-z])", request or "", re.I))
        if wanted:
            head = "; ".join(f"{r['id']}: {r['status']}, {_STARTUP_KO.get(r['startup'], r['startup'] or '?')} 시작"
                             for r in wanted[:3]) + "."
            shown = wanted
        elif status != 200:
            head = f"vCenter 서비스 목록은 읽지 못함({self._why_said(status, body)})."
            shown = []
        elif not rows:
            # The list answered in a shape this reader does not know: said, never "all running".
            head = "vCenter 서비스 목록을 받았지만 서비스를 하나도 읽지 못함(응답 형식 확인 필요)."
            shown = []
        else:
            head = f"vCenter 서비스 {len(rows)}개 — "
            if flagged:
                names = ", ".join(f"{r['id']} {r['status'][2:]}" for r in flagged[:3])
                head += f"❗ 확인 필요 {len(flagged)}개({names}{' 외 ' + str(len(flagged) - 3) + '개' if len(flagged) > 3 else ''})"
            else:
                head += "자동 시작 서비스 모두 실행 중"
            head += f" · 실행 중 {len(running)}"
            if warned:
                head += f"(경고 있는 것 {len(warned)}: {', '.join(r['id'] for r in warned[:3])})"
            if idle:
                head += f" · 중지 {len(idle)}(수동·비활성 시작이라 정상)"
            head += "."
            shown = (flagged + warned + [r for r in rows if r not in flagged and r not in warned]) if whole \
                else flagged + warned
        table = [{"서비스": r["id"], "상태": r["status"], "시작 유형": _STARTUP_KO.get(r["startup"], r["startup"] or "-"),
                  "메시지": (r["message"] or "-")[:70]} for r in shown]
        if not any(r["message"] for r in shown):
            for t in table:
                t.pop("메시지")

        # ---- the appliance
        read = [(label, color) for label, color, _, _ in health if color]
        unread = [(label, s, b) for label, color, s, b in health if not color]
        if read:
            overall = next((color for label, color in read if label == "전체"), "")
            off = [f"{label} {HEALTH_KO.get(color, color)}({color})" for label, color in read
                   if label != "전체" and color != "green"]
            line = "어플라이언스 상태: "
            if overall:
                line += ("❗ " if overall in ("orange", "red") else "") + f"전체 {HEALTH_KO.get(overall, overall)}({overall})"
            parts = len([1 for label, _ in read if label != "전체"])
            if off:
                line += (" — " if overall else "") + ", ".join(off)
            elif parts:
                line += (", " if overall else "") + (f"읽은 항목 {parts}개 모두 정상" if unread else f"항목 {parts}개 모두 정상")
            head += " " + line + "."
        if unread:
            # In the first line, beside the "정상" it qualifies.
            # By cause, every item named: "메모리: HTTP 500" alone hid the swap item and its 403 (Q776r2-3).
            causes: Dict[str, List[str]] = {}
            for label, s, b in unread:
                causes.setdefault(self._why_said(s, b), []).append(label)
            head += (f" 어플라이언스 상태 {len(unread)}개 항목은 읽지 못함("
                     + " · ".join(f"{', '.join(labels)}: {why}" for why, labels in causes.items()) + ").")
        item = next((label for said, label in _HEALTH_SAID if said.search(request or "")), "")
        mark = next((color for label, color in read if label == item), "")
        if item and mark and not wanted:
            # "vCenter 메모리 상태": the item asked for, by name, before the summary.
            head = f"{item}: {HEALTH_KO.get(mark, mark)}({mark}). " + head
        if up and _UPTIME_ASKED.search(request or ""):
            head = f"vCenter 어플라이언스 가동 {up}. " + head     # the question's own answer first
        elif up:
            head += f" 가동 {up}."
        tail = []
        if _UPTIME_ASKED.search(request or "") and not up:
            head += " 가동 시간은 읽지 못함."
        nexts = list(SERVICE_NEXT)
        if status == 200 and rows and not wanted:
            asked = sorted({m.group(0).lower() for m in _OWN_SERVICE.finditer(request or "")})
            if asked:
                # A service the sentence names that this vCenter does not list: said, not answered with the summary.
                head = f"'{', '.join(asked)}' 는 이 vCenter 의 서비스 목록에 없습니다. " + head
        if (not wanted and not _SERVICE_WORD.search(request or "") and not _UPTIME_ASKED.search(request or "")
                and not _OWN_SERVICE.search(request or "")):
            # "vCenter 상태 보여줘", "vCenter 정상이야?": this is the services and the appliance. A triggered alarm is
            # not in it, and "모두 실행 중 · 전체 정상" is not "vCenter has no alarm".
            head += " 트리거된 알람은 이 답에 없음."
            nexts = ["vCenter 트리거된 알람 보여줘"] + nexts[:1]
        if status == 200 and not whole and not wanted and len(rows) > len(shown):
            tail.append("표는 확인이 필요한 서비스만 — 전체는 \"vCenter 서비스 전체 목록\"." if shown
                        else "서비스별 목록은 \"vCenter 서비스 전체 목록\".")
        return self._fit(head, table, tail, used, nexts,
                         "표시 {keep}/{total} — 이어보기 없음, 서비스 이름을 붙여 다시 물어 주세요.")

    # -------------------------------------------------------------- the appliance's own network adapters
    async def adapters(self, request: str) -> Row:
        """The appliance's NICs with their state and address, as its own API gives them."""
        used = {"source": "vcenter appliance", "query": "appliance/networking/interfaces"}
        self._deadline = time.monotonic() + BUDGET
        status, body = await self._get(ADAPTERS)
        rows = adapter_rows(body) if status == 200 else []
        if not rows:
            why = (self._why_said(status, body) if status != 200 else "응답 형식 확인 필요")
            said = (self._no_answer("네트워크 어댑터 상태는", body) if status == 0 else
                    f"vCenter 어플라이언스의 네트워크 어댑터 상태를 읽지 못했습니다({why}). 어플라이언스 관리 화면"
                    "(https://<vCenter>:5480)의 네트워킹에서 확인합니다.")
            return {"error": "query_failed", "detail": f"GET {ADAPTERS}: {why}", "used": used, "suggested_reply": said,
                    "note": "Reply with `suggested_reply` only."}
        up = [r for r in rows if r["상태"] == "연결됨"]
        rest = [f"{r['어댑터']} {r['상태']}" for r in rows if r not in up]
        head = (f"vCenter 어플라이언스 네트워크 어댑터 {len(rows)}개 — 연결됨 {len(up)}"
                + (f", ❗ {', '.join(rest[:3])}" if rest else "") + ".")
        return self._fit(head, rows, ["어플라이언스 자신의 어댑터이고, VM·호스트의 어댑터는 이 표에 없습니다."], used,
                         ["vCenter 서비스 상태 보여줘", "네트워크 목록 보여줘"], "표시 {keep}/{total}.")

    def _named(self, rows: List[Row], request: str, name: str) -> Optional[List[Row]]:
        """The services the sentence (or the name argument) names: [] when none is named, None when a name was given
        that is neither vCenter itself nor one of its services."""
        low = (request or "").lower()

        def said(service_id: str) -> bool:
            # By its id, by the id without the "vmware-" the appliance puts before some, or by another name for it
            # ("vpostgres 서비스 상태", "vmon 상태", "vCenter HA 서비스 상태" got the whole summary; Q776-4).
            sid = service_id.lower()
            names = {sid, sid[len("vmware-"):] if sid.startswith("vmware-") else sid}
            if any(re.search(rf"(?<![a-z0-9-]){re.escape(n)}(?![a-z0-9-])", low) for n in names):
                return True
            return any(re.search(alias, low) for target, alias in _SERVICE_ALIAS if target == sid)
        hit = [r for r in rows if said(r["id"])]
        short = (name or "").strip().lower()
        if not short:
            return hit
        by_name = [r for r in rows if r["id"].lower() == short or r["id"].lower() == f"vmware-{short}"]
        if by_name:
            return by_name
        return hit if self.is_own(short) or _OWN_SERVICE.fullmatch(short) else None

    def is_own(self, name: str) -> bool:
        """Whether a name argument is vCenter itself ("vCenter", "vc", this vCenter's host name)."""
        short = (name or "").strip().lower()
        return bool(short) and short in {"vcenter", "vcsa", "vc", "appliance", (self.vc_host or "").lower(),
                                         (self.vc_host or "").lower().split(".")[0]}

    # ---------------------------------------------------------- certificates
    async def certificates(self, request: str) -> Optional[Row]:
        """The certificate table; None when none of the three sets could be read (the caller goes on as before)."""
        used = {"source": "vcenter certificates", "query": "certificate-management: tls + signing-certificate + trusted-root-chains"}
        self._deadline = time.monotonic() + BUDGET
        now = self._now()
        rows: List[Row] = []
        notes: List[str] = []

        def add(kind: str, subject: str, issuer: str, when: Optional[datetime]) -> None:
            days = (when - now).days if when else None
            rows.append({"종류": kind, "주체": subject or "-", "발급자": issuer or "-",
                         "만료일": when.astimezone(timezone.utc).strftime("%Y-%m-%d") if when else "-",
                         "남은 일": days if days is not None else "-", "상태": cert_status(days), "_d": days})

        status, body = await self._get(TLS)
        if status == 200 and isinstance(body, dict) and _stamp(body.get("valid_to")):
            add("Machine SSL", _cn(body.get("subject_dn")), _cn(body.get("issuer_dn")), _stamp(body.get("valid_to")))
        elif status == 200:
            # An answer without the date this reader knows (valid_to): not a row with a blank date -- when nothing
            # else is read either, the caller's own read of this path shows the record as it came.
            notes.append("Machine SSL(응답에 valid_to 없음)")
        else:
            notes.append(f"Machine SSL({self._why(status, body)})")
        any_answer = status != 0
        (s_status, s_body), (r_status, r_body) = await asyncio.gather(self._get(SIGNING), self._get(ROOTS)) \
            if any_answer else ((0, body), (0, body))
        if s_status == 200 and isinstance(s_body, dict):
            active = [f for pem in _chains(s_body.get("active_cert_chain")) for f in pem_facts(pem)][:1]
            seen = set()
            for f in active:
                seen.add((f["subject"], f["not_after"]))
                add("STS 서명(사용 중)", f["subject"], f["issuer"], f["not_after"])
            for chain in (s_body.get("signing_cert_chains") or []):
                for f in [x for pem in _chains(chain) for x in pem_facts(pem)][:1]:
                    if (f["subject"], f["not_after"]) not in seen:
                        seen.add((f["subject"], f["not_after"]))
                        add("STS 서명(검증용)", f["subject"], f["issuer"], f["not_after"])
            if not seen:
                notes.append("STS 서명(인증서 본문을 읽지 못함)")
        else:
            notes.append("STS 서명(응답 형식을 읽지 못함)" if s_status == 200 else f"STS 서명({self._why(s_status, s_body)})")
        if r_status == 200 and isinstance(r_body, (list, dict)):
            items = r_body if isinstance(r_body, list) else (r_body.get("value") or [])
            ids = [str(it.get("chain") or "") for it in items if isinstance(it, dict) and it.get("chain")]
            got = await asyncio.gather(*(self._get(f"{ROOTS}/{quote(cid, safe='')}") for cid in ids[:ROOTS_READ]))
            failed = 0
            for cid, (c_status, c_body) in zip(ids, got):
                every = [f for pem in _chains(c_body) for f in pem_facts(pem)] if c_status == 200 else []
                # The root of a chain is the certificate that signed itself, wherever the chain puts it: an
                # intermediate listed first was written down as the trusted root (Q776-8). None such: the first.
                facts = ([f for f in every if f["subject"] and f["subject"] == f["issuer"]] or every)[:1]
                if not facts:
                    failed += 1
                for f in facts:
                    add("신뢰 루트", f["subject"], f["issuer"], f["not_after"])
            if failed:
                notes.append(f"신뢰 루트 {failed}개(본문을 읽지 못함)")
            if len(ids) > ROOTS_READ:
                notes.append(f"신뢰 루트 {len(ids) - ROOTS_READ}개(처음 {ROOTS_READ}개만 읽음)")
        else:
            notes.append(f"신뢰 루트({self._why(r_status, r_body)})")
        if not rows:
            if not any_answer:
                return {"error": "query_failed", "detail": f"GET {TLS}: {body}", "used": used,
                        "suggested_reply": self._no_answer("인증서는", body),
                        "note": "Reply with `suggested_reply` only."}
            return None

        rows.sort(key=lambda r: (r["_d"] is None, r["_d"] if r["_d"] is not None else 0))
        dated = [r for r in rows if r["_d"] is not None]
        soon = [r for r in dated if r["_d"] < WARN_DAYS]
        notice = [r for r in dated if WARN_DAYS <= r["_d"] < NOTICE_DAYS]
        head = f"vCenter 인증서 {len(rows)}개{'(읽은 것)' if notes else ''} — "
        if soon:
            head += (f"❗ {WARN_DAYS}일 안 만료·만료됨 {len(soon)}개("
                     + ", ".join(f"{r['종류']} {r['만료일']}" for r in soon[:3]) + ")")
        elif dated:
            first = dated[0]
            head += f"가장 빠른 만료 {first['종류']} {first['만료일']}({first['남은 일']}일, {first['상태']})"
        else:
            head += "만료일을 읽은 인증서 없음"
        if notice:
            head += f" · {WARN_DAYS}~{NOTICE_DAYS}일 {len(notice)}개"
        head += "."
        # The certificate the sentence names, said first: "STS 인증서 만료일" is answered by its own date.
        for said, prefix in ((_STS_SAID, "STS 서명"), (_ROOT_SAID, "신뢰 루트"), (_SSL_SAID, "Machine SSL")):
            if said.search(request or ""):
                mine = [r for r in dated if r["종류"].startswith(prefix)]
                if mine:
                    head = (f"{mine[0]['종류']} 인증서 만료 {mine[0]['만료일']}({_left_and_status(mine[0])})"
                            + (f" 외 {len(mine) - 1}개" if len(mine) > 1 else "") + ". " + head)
                    rows = mine + [r for r in rows if r not in mine]
                else:
                    # The certificate that was asked for is the one not read: said before the others' dates, or the
                    # first line is another certificate's "정상" (Q776-2).
                    why = next((n[len(prefix):].strip() for n in notes if n.startswith(prefix)), "(응답에 없음)")
                    why = why[1:-1] if why.startswith("(") and why.endswith(")") else why
                    why = re.sub(r"^(\d+개)\((.*)\)$", r"\1 — \2", why)      # "1개(본문을…)" inside the brackets
                    if re.search(r"HTTP 40[13]", why):
                        why += " — 이 서버 계정의 권한"
                    head = f"물은 {prefix} 인증서는 읽지 못했습니다({why}). 아래는 읽은 다른 인증서. " + head
                break
        if notes:
            # In the first line: under a small cap the fixed lines go before the table rows do (Q776-1).
            head += " 읽지 못한 것: " + ", ".join(notes) + "."
        asked = request or ""
        # VCF beside vCenter is where this vCenter lives ("VCF 9 vCenter 인증서 만료일"), not another product's set.
        other = next((m for m in _OTHER_PRODUCT.finditer(asked)
                      if not (m.group(1).lower() == "vcf" and _VC_NAME.search(asked)
                              and not _VCF_BESIDE_VCENTER.search(asked))), None)
        if other:
            # "NSX 인증서 만료일" sent here: the table is vCenter's and says whose it is not.
            head = f"아래는 vCenter 의 인증서입니다 — {other.group(1)} 의 인증서는 이 도구가 읽지 않습니다. " + head
        if _HOST_SAID.search(asked):
            head += " ESXi 호스트 인증서는 이 표에 없음 — \"ESXi 호스트 인증서 만료일\"."
        if (_SERVICE_WORD.search(asked) or _VC_HEALTH.search(asked)) and not _SOLUTION_SAID.search(asked):
            head += " 서비스 상태는 이 답에 없음 — \"vCenter 서비스 상태 보여줘\"."
        if _CHANGE_ASKED.search(asked):
            head = "읽기 전용이라 인증서를 삭제·추가하지 않습니다 — 아래는 지금 있는 것. " + head
        if _PRINT_ASKED.search(asked):
            head += " 지문·일련번호는 싣지 않습니다(주체·발급자·만료일만)."
        tail = []
        tail.append(NOT_IN_API)
        if _SOLUTION_SAID.search(request or ""):
            # Asked for the one set that is not here: said first, so the table is not read as its answer.
            head = NOT_IN_API + " 아래는 REST API 로 읽은 것. " + head
            tail.remove(NOT_IN_API)
        # The dates are UTC days: one that ends after 15:00Z is the next day in KST, so the column says its basis.
        rows = [{("만료일(UTC)" if key == "만료일" else key): value for key, value in r.items() if key != "_d"} for r in rows]
        return self._fit(head, rows, tail, used, CERT_NEXT,
                         "표시 {keep}/{total}(만료 빠른 순) — 이어보기 없음.")
