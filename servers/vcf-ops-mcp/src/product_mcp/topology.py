"""구조 그림: VCF 플릿 구성도, 개체 하나의 관계도(부모 2단계 · 자식 2단계). Mermaid flowchart.

왜 따로 두나(2026-10-20 관리자 요청): "인프라 상태 요약" 이 버전 표 한 장이라 플릿 -> 인스턴스 -> 도메인 ->
vCenter -> 클러스터의 모양이 안 보였고, "X 의 관계" 는 답하는 경로가 없었다. 둘 다 Operations 관계 API
(GET /api/resources/{id}/relationships/parents|children, op getRelationship)를 한 tool 호출 안에서
단계마다 부른다 -- 모델이 여러 번 부르지 않는다.

종류 이름은 159 랩에서 본 것만 쓴다: VCFWorld -> VcfAdapterInstance -> VCFDomain -> "VMwareAdapter Instance"
-> Datacenter -> ClusterComputeResource -> HostSystem (버전 표, 2026-10-16), K8s 는 K8S-World ->
"KubernetesAdapter Instance" -> K8S-Minion / K8S-Namespace, K8S-Minion 의 부모에 VirtualMachine
(ops-probe --adapter KubernetesAdapter, 2026-10-20). 도메인 아래 NSX 종류는 랩에서 확인하지 못해
종류 이름에 nsx 가 든 자식만 NSX 로 그린다 -- 없으면 그리지 않는다(지어내지 않는다).

크기: wire_len 으로 잰다. 상한이 모자라면 같은 종류 형제를 "VM ×12" 한 칸으로 접고, 그래도 넘치면
2단계를 뺀다. 무엇을 접고 뺐는지는 답에 적는다.

상태 문장(QA 95299d7 H3): 그림에 그린 모든 객체의 건강을 본다. GREY 는 "수집 안 됨"이지 정상이 아니고,
건강 값이 없거나 읽기가 실패했으면 "모두 GREEN" 이라고 쓰지 않는다.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, List, Optional, Tuple

from .objname import first_label
from .trend import CAPTION_MARK, TITLE_CLOSE, TITLE_OPEN

# 사람이 읽는 종류 이름. 없는 종류는 Operations 이름 그대로.
KIND_WORD = {
    "VCFWorld": "플릿", "VcfAdapterInstance": "VCF 인스턴스", "VCFDomain": "도메인",
    "VMwareAdapter Instance": "vCenter", "Datacenter": "데이터센터", "ClusterComputeResource": "클러스터",
    "HostSystem": "호스트", "VirtualMachine": "VM", "Datastore": "데이터스토어", "ResourcePool": "리소스 풀",
    "VirtualSANDCCluster": "vSAN 클러스터", "DistributedVirtualPortgroup": "포트그룹",
    "VmwareDistributedVirtualSwitch": "vDS", "vSphere World": "vSphere World", "StoragePod": "데이터스토어 클러스터",
    "KubernetesAdapter Instance": "K8s 클러스터", "K8S-Minion": "K8s 노드",
    "K8S-Master": "K8s 컨트롤 플레인", "K8S-Namespace": "네임스페이스", "K8S-Pod": "파드", "Container": "컨테이너",
    "K8S-Deployment": "디플로이먼트", "K8S-Statefulset": "스테이트풀셋", "K8S-Daemonset": "데몬셋",
    "K8S-Service": "서비스", "K8S-ReplicaSet": "레플리카셋",
    # 159 관계도에서 본 종류(2026-10-20).
    "VirtualAndPhysicalSANAdapter Instance": "vSAN 어댑터", "SupervisorCluster": "Supervisor",
    "TransportNode": "NSX 전송 노드", "KubernetesNode": "Supervisor 노드", "Pod": "vSphere 파드",
    "NsxSubnet": "NSX 서브넷", "StoragePool": "스토리지 풀", "NSXTAdapter Instance": "NSX",
    # 플릿 현황의 저장소·네트워크·관리 평면(158 랩 2026-11-04): NSX 어댑터 -> ManagementCluster -> ManagementNode,
    # VCF 인스턴스의 자식 VCF_DEPLOYMENT 가 SDDC Manager, Automation 은 AutomationAdapter Instance 로 따로 수집된다.
    "NSXTAdapterInstance": "NSX", "ManagementCluster": "NSX 관리 클러스터", "ManagementAppliances": "NSX 관리 어플라이언스",
    "ManagementNode": "NSX 관리 노드",
    "VCF_DEPLOYMENT": "SDDC Manager", "AutomationAdapter Instance": "VCF Automation",
}
# 모든 객체(또는 한 어댑터의 모든 객체)의 부모라 그림을 채우기만 한다.
SKIP_KINDS = ("Universe", "K8S-World", "VM Entity Status")
# Operations 가 스스로 만든 묶음("Environment: Non vSAN Datastores" 는 Container 어댑터, "VM Entity Status:
# PoweredOn:…" 는 VMWARE 어댑터)이 159 의 관계도 절반을 채웠다(2026-10-20) -- 인프라 객체가 아니다.
SKIP_ADAPTERS = ("Container",)

# Operations 건강(resourceHealth) -> 칠할 종류. GREEN 은 칠하지 않는다(글자를 아낀다).
_HEALTH_CLASS = {"RED": "bad", "ORANGE": "bad", "YELLOW": "warn", "GREY": "unk", "GRAY": "unk"}
_HEALTH_RANK = {"RED": 0, "ORANGE": 1, "YELLOW": 2, "GREY": 3, "GRAY": 3, "": 4, "GREEN": 5}
_CLASS_DEF = {
    "bad": "fill:#fde2e1,stroke:#c0392b,color:#7f1d1d",
    "warn": "fill:#fef3c7,stroke:#b45309,color:#78350f",
    "unk": "fill:#eeeeee,stroke:#888888,color:#333333",
}
_TARGET_STYLE = "stroke:#2563eb,stroke-width:3px"
_HEALTH_MAX = 300   # 건강을 다시 읽는 객체 수 상한(50개씩 6번).
_PARALLEL = 6       # 동시에 부르는 관계 조회 수. 순차로 부르면 도메인 8개 플릿이 80번 넘게 기다렸다(QA M6).

_REL_WORDS = re.compile(
    r"(?<!상관)(?<!인과)관계(?!\s*없)|연관\s*(?:된\s*)?(?:객체|리소스)|연결(?:된|돼\s*있는)\s*(?:객체|것|리소스|대상)"
    r"|어떤\s*객체(?:와|랑)\s*연결|부모|자식|상위\s*(?:객체|하위)|하위\s*객체|위아래\s*객체|토폴로지|topology"
    r"|relationships?|relations\b|parents?\b|children\b"
    # "ks-mgmt-cl01 클러스터 구성도 그려줘", "esx08 그림으로 보여줘": 이름 하나의 그림은 그 객체의 관계도다
    # (QA 2회차 H2 -- 어댑터 표·logs configuration 이 나갔다). 이름이 없으면 relations() 가 넘긴다.
    r"|구성도|구조도|그림으로|그려|다이어그램|diagram")
# 다른 경로의 질문(QA 95299d7 H1/H2/L6): 로그 비교는 logs_correlate, 알림·지표·인증서·비밀번호·VKS·vSAN 은
# 각 경로, BGP/OSPF "이웃 관계"·HA 관계는 NSX, 문서·방법은 문서 검색, 원인·비교는 로그 쪽.
_REL_NOT = re.compile(
    r"로그|\blogs?\b|방법|절차|어떻게\s*(?:해|하|확인|설정|보|만들|구성|찾|알)|how\s+to|설정|구성\s*방법|추가|삭제|만들|변경"
    r"|알림|알람|경고|alert|alarm|cpu|메모리|memory|사용률|사용량|usage|성능|performance|지표|metric|지연|latency"
    r"|인증서|cert|비밀번호|패스워드|password|상관|인과|correlat|vsan|supervisor|vks|tkg|실행\s*안|재시작|restart"
    r"|bgp|ospf|peer|피어|이웃|인접|neighbor|\bha\b|문서|\bkb\b|가이드|매뉴얼|guide|아키텍처|architecture"
    r"|원인|이유|비교|의심|오류|에러|장애|error|top\s*\d|상위\s*\d|하위\s*\d|가장"
    # vCenter 고유 관계(스냅샷 트리·linked clone·템플릿·DRS 규칙·affinity·vmk)와 목록·전원은 vCenter 답이고,
    # 이벤트·실패·문제·시각은 로그 질문이다(QA 2회차 M1/H1).
    r"|스냅샷|snapshot|linked\s*clone|클론|템플릿|template|drs|affinity|어피니티|vmk\d|목록|\blist\b|전원|power"
    r"|이벤트|event|실패|fail|문제|이상\s*징후|warning|다운|\bdown\b|psod|timeout|syslog|무슨\s*일|먼저"
    r"|어제|오늘|새벽|어젯밤|지난|\d+\s*분|\d{1,2}:\d{2}|시간대|업링크|uplink|vmnic|lldp|스위치|switch|stretched|witness|연결\s*끊|disconnect")
# 이름 후보가 아닌 낱말.
_NOT_NAME = {"vcf", "vm", "vms", "nsx", "vcenter", "esxi", "k8s", "vsan", "vks", "ops", "api", "mcp", "cpu", "gpu"}
# A version is not a name ("ESXi-8.0", "vcf9.1"); "esx08" is a host.
_NOT_NAME_RE = re.compile(r"(?:top|bottom)\d+|(?:esxi?|vcf|nsx|vsphere|vcenter|vks|k8s)[-\s]?\d+\.\d[\d.]*|vcf\d+", re.I)


# 이름 낱말(하이픈·점·숫자가 든 ASCII, IPv4). 막는 낱말은 이름을 지운 뒤에 본다 -- "edge-ha-01 관계" 가
# \bha\b 에 걸려 HA 판단 표가, "ks-vsan-ds01 관계" 가 vsan 에 걸려 검색 경로의 invalid_arguments 가 나갔다
# (리팩토링 검수 2026-10-20). "top5" 같은 순위 낱말은 이름이 아니라 그대로 남긴다.
_NAME_TOKEN = re.compile(r"(?<![\w.\-])(?:\d{1,3}(?:\.\d{1,3}){3}|[A-Za-z][\w.\-]*[\d\-.][\w.\-]*[\w])(?![\w.\-])")


def _without_names(text: str, name: str = "") -> str:
    out = text.replace(name, " ") if name else text
    return _NAME_TOKEN.sub(lambda m: m.group(0) if _NOT_NAME_RE.fullmatch(m.group(0)) else " ", out)


def asks_relations(request: str, name: str = "") -> bool:
    low = (request or "").lower()
    return bool(_REL_WORDS.search(low)) and not _REL_NOT.search(_without_names(low, (name or "").lower()))


def name_in(request: str) -> str:
    """문장 속 대상 이름: 숫자나 하이픈·점이 든 ASCII 낱말 하나("ks-mgmt-cl01", "esx08.rainbow.lab",
    "openwebui-k8s"). 대소문자는 그대로 둔다 -- Operations 이름 비교에 쓴다. "top5", "ESXi-8.0",
    "T0" 같은 낱말은 이름이 아니다(QA 95299d7)."""
    for m in re.finditer(r"(?<![\w.\-])(?:\d{1,3}(?:\.\d{1,3}){3}(?![\w.\-])|[A-Za-z][\w.\-]*[\w])", request or ""):
        tok = m.group(0)
        if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", tok):
            return tok      # 호스트를 IP 로 등록한 환경(게이트웨이도 IP 를 이름으로 본다)
        if (tok.lower() in _NOT_NAME or len(tok) < 3 or _NOT_NAME_RE.fullmatch(tok)
                or not re.search(r"[\d\-.]", tok)):
            continue
        return tok
    return ""


def kind_word(kind: str) -> str:
    return KIND_WORD.get(kind or "", kind or "?")


def safe(text: str, limit: int = 44) -> str:
    """Mermaid 꼭지 글자. 괄호·따옴표·꺾쇠는 문법이라 지운다(따옴표로 감싸면 JSON 에서 \\" 로 늘어난다).
    "@" 는 mermaid 11 의 @{shape} 문법이라 그림 전체가 깨지고, "/" 로 시작하면 사다리꼴 문법이다(QA L1)."""
    t = re.sub(r"[^\w가-힣 .:/·×,+\-]", " ", str(text or ""))
    t = re.sub(r"\s+", " ", t).strip().lstrip("/").strip()
    return t if len(t) <= limit else t[:limit - 1] + "…"


def worst(healths) -> str:
    hs = [str(h or "").upper() for h in healths]
    return min(hs, key=lambda h: _HEALTH_RANK.get(h, 4)) if hs else ""


def _rid(r: Dict[str, Any]) -> str:
    return str(r.get("id") or r.get("identifier") or "")


def _exists(r: Dict[str, Any]) -> bool:
    return bool(_rid(r)) and str(r.get("state") or "").upper() != "NOT_EXISTING"


async def related(svc, rid: str, rel: str) -> Tuple[List[Dict[str, Any]], str]:
    """(지금 있는 부모 또는 자식, 실패 이유). 없어진 객체(NOT_EXISTING)와 Universe·K8S-World 는 뺀다."""
    from .tools import _as_records
    out = await svc._relationship(rid, rel)
    why = svc._read_failed(out)
    if why:
        return [], why
    recs = [r for r in _as_records(out.get("data")) if _exists(r) and r.get("kind") not in SKIP_KINDS
            and str(r.get("adapter") or "") not in SKIP_ADAPTERS]
    recs.sort(key=lambda r: (kind_word(r.get("kind")), str(r.get("name") or "")))
    return recs, ""


async def related_many(svc, rids: List[str], rel: str) -> Dict[str, Tuple[List[Dict[str, Any]], str]]:
    """여러 객체의 관계를 함께(동시 _PARALLEL 개까지)."""
    gate = asyncio.Semaphore(_PARALLEL)

    async def one(rid):
        async with gate:
            return rid, await related(svc, rid, rel)
    return dict(await asyncio.gather(*(one(r) for r in rids)))


async def refresh_health(svc, recs: List[Dict[str, Any]]) -> str:
    """레코드마다 그 객체 자신의 resourceHealth 를 써 넣는다(제자리). 관계 목록은 거의 모든 객체를 GREY 로
    준다(159, 2026-10-20: 클러스터 이웃 141개가 "수집 안 됨" 이었는데 /api/resources 는 같은 객체를 GREEN 으로
    줬다) -- 그래서 건강은 /api/resources?resourceId= 로 다시 읽는다. 돌려주는 값은 실패 이유(다 읽었으면 "").
    실패하면 건강 값을 비운다: 관계 목록의 GREY 는 읽은 값이 아니다."""
    from .tools import _as_records
    # 앞에서부터 _HEALTH_MAX 개만(부르는 쪽이 대상·1단계를 먼저 둔다). 2단계가 수천 개면 50개씩 순차로
    # 수 초가 걸렸다(QA 2회차 M3) -- 그 뒤는 건강 값 없음으로 남고 문장에 그렇게 적힌다.
    ids = list(dict.fromkeys(_rid(r) for r in recs if _rid(r)))[:_HEALTH_MAX]
    got: Dict[str, str] = {}
    gate = asyncio.Semaphore(_PARALLEL)

    async def chunk(part):
        async with gate:
            return await svc.invoke_api("getResources", query={"resourceId": part}, limit=100, budget=500000)
    outs = await asyncio.gather(*(chunk(ids[i:i + 50]) for i in range(0, len(ids), 50)))
    why = ""
    for out in outs:
        w = svc._read_failed(out)
        if w:
            why = why or w
            continue
        for r in _as_records(out.get("data")):
            if _rid(r):
                got[_rid(r)] = str(r.get("health") or "")
    for r in recs:
        r["health"] = got.get(_rid(r), "")
    return why


class Health:
    """그림에 오른 객체의 건강. 상태 문장은 여기서만 만든다(플릿·관계도가 같은 기준)."""

    def __init__(self):
        self.seen: Dict[str, Tuple[str, str, str]] = {}

    def add(self, r: Dict[str, Any], kind: str = "") -> None:
        if _rid(r):
            self.seen[_rid(r)] = (str(r.get("name") or "?"), kind or kind_word(r.get("kind")),
                                  str(r.get("health") or "").upper())

    def bad(self, only=None) -> List[Tuple[str, str, str]]:
        """GREEN 이 아닌(RED·ORANGE·YELLOW) 객체를 심한 색부터: (이름, 종류, 색). sentence 의 "상태 주의" 와 같은 목록.
        The not-GREEN objects worst first: (name, kind, colour) -- the same list sentence() prints."""
        seen = [v for k, v in self.seen.items() if only is None or k in only]
        out = [(n, k, h) for n, k, h in seen if h in ("RED", "ORANGE", "YELLOW")]
        out.sort(key=lambda x: _HEALTH_RANK.get(x[2], 4))
        return out

    def sentence(self, fails: List[str], health_why: str = "", only=None) -> str:
        """only: 그림·목록에 오른 객체 id. 그림에 없는 객체까지 세면 2단계를 다 생략한 답에 "vCenter YELLOW,
        수집 안 됨 238개" 가 나갔다(QA 2회차 M2)."""
        seen = [v for k, v in self.seen.items() if only is None or k in only]
        bad = [(n, k, h) for n, k, h in seen if h in ("RED", "ORANGE", "YELLOW")]
        bad.sort(key=lambda x: _HEALTH_RANK.get(x[2], 4))
        grey = [n for n, k, h in seen if h in ("GREY", "GRAY")]
        blank = [n for n, k, h in seen if h not in _HEALTH_RANK or h == ""]
        parts = []
        if bad:
            # "ks-vcs9-mgmt.rainbow.lab(vCenter, YELLOW)" 는 이름·종류·색이 괄호에 섞여 읽기 어려웠다(관리자 2026-10-21):
            # 종류를 앞에, 색을 뒤에, 나머지가 GREEN 인지까지 말해 범위가 보이게 한다.
            green = sum(1 for _, _, h in seen if h == "GREEN")
            parts.append("상태 주의(not GREEN): " + "; ".join(f"{k} {n} -- {h}" for n, k, h in bad[:5])
                         + (f" 외 {len(bad) - 5}개" if len(bad) > 5 else "") + "."
                         # 그림에 없는 호스트·접힌 칸까지 센 수라 "그림의 나머지" 가 아니다(QA #40 M4).
                         + (f" 읽은 객체 중 GREEN {green}개." if green else ""))
        if grey:
            parts.append(f"수집 안 됨(GREY, 판단 불가) {len(grey)}개: " + ", ".join(grey[:3])
                         + (" …" if len(grey) > 3 else "") + ".")
        if blank:
            parts.append(f"건강 값 없음(no health) {len(blank)}개.")
        if not parts:
            parts.append("상태 주의(not GREEN): 읽은 객체 중 없음(none among those read)." if fails or health_why
                         else "상태 주의(not GREEN): 없음(none) -- 그림의 객체가 모두 GREEN.")
        if fails:
            parts.append(f"관계 조회 실패(read failed) {len(fails)}건: {fails[0]} -- 그림에 빠진 객체가 있음.")
        if health_why:
            # 건강만 못 읽은 것이다 -- 그림에서 빠진 객체는 없다(QA 2회차 L3).
            parts.append(f"건강 값 읽기 실패(health read failed): {health_why} -- 색과 상태는 비어 있음.")
        return " ".join(parts)


def _title_text(text: str) -> str:
    """제목은 머리말의 큰따옴표 안에 들어간다: 따옴표·역슬래시 없이 한 줄로. / A title inside the frontmatter's double quotes."""
    return re.sub(r"\s+", " ", str(text or "").replace('"', "'").replace("\\", " ")).strip()


# 그림 아래 한 줄(dev-A 2026-11-04): 어느 쪽이 위·아래이고 색이 무엇인지. 그 아래의 부모·자식 목록과 범위·상태 줄은 줄마다 내용이
# 달라 그대로 둔다. / The line under the chart: which way it runs and what the colours mean. The parent/child lists and the scope and
# status lines under it differ line by line and stay.
RELATION_READING = (CAPTION_MARK + "읽는 법: 위에서 아래로 부모, 대상(파란 굵은 테두리), 자식 순이고 화살표는 부모에서 자식 방향, "
                    "색 있는 칸은 건강이 GREEN 이 아닌 객체(RED·ORANGE 분홍, YELLOW 노랑, 회색은 상태를 못 읽은 칸)입니다.")
FLEET_READING = (CAPTION_MARK + "읽는 법: 왼쪽에서 오른쪽으로 플릿, 인스턴스, 도메인, vCenter, 클러스터 순이고 "
                 "색 있는 칸은 건강이 GREEN 이 아닌 객체(RED·ORANGE 분홍, YELLOW 노랑, 회색은 상태를 못 읽은 칸)입니다.")


class Graph:
    """꼭지 이름은 n1, n2 … (짧게). 같은 객체는 한 꼭지."""

    def __init__(self, direction: str = "TB"):
        self.direction = direction
        self.ids: Dict[str, str] = {}
        self.lines: List[str] = []
        self.edges: List[Tuple[str, str]] = []
        self.classes: Dict[str, List[str]] = {}
        self.target = ""
        self.title = ""                 # 그림 제목(머리말 title). 비면 제목 없음 / the chart's frontmatter title; "" = none
        self.covered: set = set()       # 그림에 오른 객체 id(접힌 칸의 객체 포함) -- 상태 문장이 이것만 센다

    def node(self, key: str, label: str, cls: str = "", limit: int = 44) -> str:
        if key in self.ids:
            return self.ids[key]
        nid = f"n{len(self.ids) + 1}"
        self.ids[key] = nid
        self.covered.add(key)
        self.lines.append(f"{nid}[{safe(label, limit) or '?'}]")
        if cls:
            self.classes.setdefault(cls, []).append(nid)
        return nid

    def edge(self, a: str, b: str) -> None:
        if a != b and (a, b) not in self.edges:
            self.edges.append((a, b))

    def mermaid(self, titled: bool = True) -> str:
        body = [f"flowchart {self.direction}"] + self.lines + [f"{a}-->{b}" for a, b in self.edges]
        for cls, ids in self.classes.items():
            body.append(f"classDef {cls} {_CLASS_DEF[cls]}")
            body.append(f"class {','.join(ids)} {cls}")
        # 대상은 건강 색을 그대로 두고 그 위에 테두리를 두른다(QA L2: RED 대상이 GREEN 처럼 보였다).
        if self.target:
            body.append(f"style {self.target} {_TARGET_STYLE}")
        head = f'---\ntitle: "{TITLE_OPEN}{_title_text(self.title)}{TITLE_CLOSE}"\n---\n' if self.title and titled else ""
        return "```mermaid\n" + head + "\n".join(body) + "\n```"


def _worst_class(healths) -> str:
    return _HEALTH_CLASS.get(worst(healths), "")


def _hclass(r: Dict[str, Any]) -> str:
    return _HEALTH_CLASS.get(str(r.get("health") or "").upper(), "")


def _label(r: Dict[str, Any]) -> str:
    return f"{kind_word(r.get('kind'))}: {r.get('name') or '?'}"


def _groups(recs: List[Dict[str, Any]]) -> List[Tuple[str, List[Dict[str, Any]]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    for r in recs:
        out.setdefault(str(r.get("kind") or "?"), []).append(r)
    return sorted(out.items(), key=lambda kv: kind_word(kv[0]))


def _count_node(g: Graph, owner: str, kind: str, recs, side: str) -> str:
    g.covered.update(_rid(r) for r in recs)
    return g.node(f"{owner}|{side}|{kind}", f"{kind_word(kind)} ×{len(recs)}",
                  _worst_class(r.get("health") for r in recs))


def _summary(recs: List[Dict[str, Any]], why: str, names: int = 2) -> str:
    if why:
        return f"조회 실패(read failed): {why}"
    parts = []
    for kind, rs in _groups(recs):
        if not names:
            parts.append(f"{kind_word(kind)} {len(rs)}")
            continue
        shown = ", ".join(str(r.get("name")) for r in rs[:names]) + (" …" if len(rs) > names else "")
        parts.append(f"{kind_word(kind)} {len(rs)}({shown})")
    return "; ".join(parts) or "없음(none)"


# ---- 개체 하나의 관계도 ------------------------------------------------------------------------
_PREFER = ("VirtualMachine", "HostSystem", "ClusterComputeResource", "Datastore", "K8S-Minion",
           "KubernetesAdapter Instance", "K8S-Pod", "K8S-Namespace")
_EXPAND_ORDER = ("ClusterComputeResource", "HostSystem", "Datacenter", "VirtualMachine", "Datastore",
                 "KubernetesAdapter Instance", "K8S-Minion", "K8S-Namespace", "ResourcePool", "VirtualSANDCCluster",
                 "SupervisorCluster", "VMwareAdapter Instance")
_EXPAND = 8         # 2단계를 읽을 1단계 객체 수(호출 수 상한)
_FOLD = (5, 3, 2, 1)

# K8s 노드와 그 VM 은 이름이 같다(159, 2026-10-20) -- 종류 낱말로 고른다.
_K8S_KINDS = ((r"(?:k8s|쿠버네티스|kubernetes)\s*노드|k8s\s*node|\bminion", "K8S-Minion"),
              (r"파드|\bpods?\b", "K8S-Pod"), (r"네임스페이스|namespace", "K8S-Namespace"),
              (r"(?:k8s|쿠버네티스|kubernetes)\s*클러스터|k8s\s*cluster", "KubernetesAdapter Instance"))


def _k8s_kind(request: str) -> str:
    low = (request or "").lower()
    return next((kind for pat, kind in _K8S_KINDS if re.search(pat, low)), "")


async def _pick(svc, request: str, name: str):
    """(대상, 같은 이름의 다른 객체들, 이름 메모) 또는 (None, 이유, "")."""
    from .tools import _as_records
    find = await svc.invoke_api("getResources", query={"name": [name]}, limit=100, budget=200000)
    why = svc._read_failed(find)
    if why:
        return None, f"조회 실패(read failed): {why}", ""
    recs = [r for r in _as_records(find.get("data")) if _exists(r)]
    low = name.lower()
    exact = [r for r in recs if str(r.get("name") or "").lower() == low]
    note = ""
    if not exact:
        # "esx08" 로 esx08.rainbow.lab 을: 운영자는 짧은 이름을 쓰고 다른 Ops 경로도 받는다(tools.py
        # split(".")[0], QA 95299d7 H4). 짧은 이름이 객체 하나만 가리킬 때만.
        short = [r for r in recs if first_label(r.get("name")) == low]
        # 호스트의 vSAN 디스크는 이름이 "<호스트 FQDN>_EUI.…" 라 첫 라벨이 같다 -- 그 때문에 "esx08" 이 둘을 가리키는 것으로
        # 읽혀 "esx08 VMkernel 관계 보여줘" 가 "'esx08' 이름의 객체 0개" 였다(159 11-15, #658 O-31). 관계도가 먼저 고르는
        # 종류(_PREFER: VM·호스트·클러스터·데이터스토어·K8s) 가운데 이름이 하나면 그것이다.
        # A host's vSAN disks are named "<host FQDN>_EUI.…" and share its first label, so "esx08" read as two objects
        # and the relations answer was "no object named 'esx08'". One name among the kinds the diagram prefers decides.
        if len({str(r.get("name")).lower() for r in short}) > 1:
            main = {str(r.get("name")).lower() for r in short if r.get("kind") in _PREFER}
            if len(main) == 1:
                short = [r for r in short if str(r.get("name")).lower() in main]
        if len({str(r.get("name")).lower() for r in short}) == 1:
            exact, note = short, f"'{name}' 은 {short[0].get('name')} 으로 찾았습니다."
    if not exact:
        near = ", ".join(f"{r.get('name')}({kind_word(r.get('kind'))})" for r in recs[:4])
        return None, (f"'{name}' 이름의 객체 0개" + (f". 이름이 비슷한 것(similar): {near}" if near else ".")), ""
    asked = _k8s_kind(request) or svc._detect_resource_kind(request)

    def rank(r):
        k = r.get("kind")
        return (0 if asked and k == asked else 1, _PREFER.index(k) if k in _PREFER else 99,
                0 if (r.get("adapter") or "").upper() == "VMWARE" else 1)
    exact.sort(key=rank)
    return exact[0], exact[1:], note


async def relations(svc, request: str, name: str, budget: int, chart: bool = True) -> Optional[Dict[str, Any]]:
    """None: 대상 이름 없이 종류를 말한 문장 -- 다른 경로가 답한다("VM 과 데이터스토어 관계" 는 관계도가
    아니라 목록 질문). 종류도 이름도 없으면 이름을 묻는다(검색으로 가면 관계 API 를 인자 없이 불렀다)."""
    name = name or name_in(request)
    if not name:
        if svc._detect_resource_kind(request):
            return None
        return {"error": "needs_identifiers",
                "detail": "관계를 볼 대상 이름이 문장에 없습니다(no object name).",
                "suggested_reply": "관계를 볼 대상 이름을 함께 말해 주세요 (예: \"ks-mgmt-cl01 관계 보여줘\")."}
    target, others, name_note = await _pick(svc, request, name)
    if target is None:
        return {"error": "not_found", "detail": others, "next_step": "정확한 이름을 물어봐 달라고 안내."}
    tid = _rid(target)
    p1, pw = await related(svc, tid, "parents")
    c1, cw = await related(svc, tid, "children")
    p2: Dict[str, List[Dict[str, Any]]] = {}
    c2: Dict[str, List[Dict[str, Any]]] = {}
    fails = [w for w in (pw, cw) if w]
    skipped = 0
    # 2단계: 접히지 않을 만큼 작은 묶음의 1단계 객체만 읽는다(호스트 하나에 VM 70대면 70번 부르게 된다).
    for level1, out_map, rel in ((p1, p2, "parents"), (c1, c2, "children")):
        # 2단계를 읽을 순서는 종류의 중요도로(QA 2회차 L4: 이름 사전순이라 "NSX 전송 노드"·"vDS" 가 먼저
        # 뽑혀 클러스터 -> 데이터센터 경로가 밀렸다).
        small = sorted((r for _, rs in _groups(level1) if len(rs) <= _FOLD[0] for r in rs),
                       key=lambda r: _EXPAND_ORDER.index(r.get("kind")) if r.get("kind") in _EXPAND_ORDER else 99)
        skipped += max(0, len(small) - _EXPAND)
        got = await related_many(svc, [_rid(r) for r in small[:_EXPAND]], rel)
        for rid, (recs, w) in got.items():
            if w:
                fails.append(w)
            out_map[rid] = [x for x in recs if _rid(x) != tid]
    every = [target] + p1 + c1 + [x for v in list(p2.values()) + list(c2.values()) for x in v]
    health_why = await refresh_health(svc, every)
    health = Health()
    for r in every:
        health.add(r)

    def build(fold: int, deep_up: bool, deep_down: bool) -> Graph:
        g = Graph("TB")
        me = g.node(tid, _label(target), _hclass(target), limit=72)
        g.target = me
        g.title = f"{target.get('name')} 관계도 -- 부모 {len(p1)}개, 자식 {len(c1)}개"
        for side, level1, level2, deep in (("up", p1, p2, deep_up), ("down", c1, c2, deep_down)):
            def link(a, b):
                g.edge(a, b) if side == "up" else g.edge(b, a)
            for kind, rs in _groups(level1):
                if len(rs) > fold:
                    link(_count_node(g, tid, kind, rs, side), me)
                    continue
                for r in rs:
                    n = g.node(_rid(r), _label(r), _hclass(r))
                    link(n, me)
                    if not deep:
                        continue
                    for kind2, rs2 in _groups(level2.get(_rid(r), [])):
                        if len(rs2) > fold:
                            link(_count_node(g, _rid(r), kind2, rs2, side), n)
                        else:
                            for r2 in rs2:
                                link(g.node(_rid(r2), _label(r2), _hclass(r2)), n)
        return g

    head = (f"{target.get('name')}({kind_word(target.get('kind'))}) 의 관계입니다 -- 부모 쪽 2단계, 자식 쪽 2단계"
            f"(VCF Operations 관계)." + (f" {name_note}" if name_note else ""))

    listed = {tid} | {_rid(r) for r in p1 + c1}
    covered = set(listed)

    def facts(names: int) -> List[str]:
        out = [f"부모(parents) 1단계: {_summary(p1, pw, names)}", f"자식(children) 1단계: {_summary(c1, cw, names)}",
               health.sentence(fails, health_why, covered)]
        if skipped:
            out.append(f"2단계는 1단계 객체 {_EXPAND}개까지만 읽음(2nd level read for {_EXPAND}), {skipped}개는 생략")
        if others:
            out.append("같은 이름의 다른 객체(same name): "
                       + ", ".join(f"{kind_word(o.get('kind'))}" for o in others[:3])
                       + " -- 종류를 함께 말하면 그 객체로(예: \"… K8s 노드 관계\")")
        return out

    def reply(g: Optional[Graph], cut: str, names: int = 2, reading: bool = True) -> Dict[str, Any]:
        covered.clear()
        covered.update(listed | (g.covered if g is not None else set()))
        parts = [head]
        if g is not None:
            parts += [g.mermaid() + ("\n" + RELATION_READING if reading else "")]
        parts.append("\n".join(f"- {f}" for f in facts(names)))
        if cut:
            parts.append(cut)
        return {"status": "ok", "ok": True, "reply": "\n\n".join(parts),
                "used": {"op_id": "getRelationship", "resource": target.get("name"),
                         "kind": target.get("kind"), "depth": "parents 2, children 2"}}

    from .tools import wire_len

    def without_chart(cut: str) -> Dict[str, Any]:
        # 그림이 없어도 상한은 지킨다: API_TREND_CHART=off 에서 cap 300 에 552자가 나갔다(리팩토링 검수).
        for names in (2, 0):
            out = reply(None, cut, names)
            if wire_len(out) <= budget:
                return out
        facts_short = [f"부모(parents) 1단계: {_summary(p1, pw, 0)}", f"자식(children) 1단계: {_summary(c1, cw, 0)}"]
        return {"status": "ok", "ok": True, "note": "목록이 상한을 넘어 줄임(size limit).",
                "reply": "\n\n".join([head, "\n".join(f"- {f}" for f in facts_short)])[:max(200, budget - 200)],
                "used": {"op_id": "getRelationship", "resource": target.get("name"), "kind": target.get("kind")}}
    if not chart:
        return without_chart("")
    # 그림보다 아래 목록을 먼저 줄인다: 이름, 그다음 그림의 자세함(159 에서 부모 5종·자식 5종인 esx08 이
    # 1,500 에서 그림을 잃었다).
    steps = ([(f, True, True, 2) for f in _FOLD] + [(_FOLD[-1], True, True, 0), (_FOLD[-1], True, False, 0),
             (_FOLD[-1], False, False, 0), (0, False, False, 0)])
    for fold, up, down, names in steps:
        notes = []
        if fold == 0:
            notes.append("종류마다 한 칸으로 접음(folded per kind)")
        elif fold < _FOLD[0]:
            notes.append(f"같은 종류가 {fold}개를 넘으면 한 칸으로 접음(folded)")
        if not down:
            notes.append("자식 2단계 생략(children level 2 left out)")
        if not up:
            notes.append("부모 2단계 생략(parents level 2 left out)")
        # 읽는 법 줄은 그림을 접기 전에 빼지는 않고, 한 걸음마다 있는 판 -> 없는 판 순이다: 목록·그림이 줄기 전에 그 줄이 먼저 빠진다.
        # The reading line goes before the next fold step, after the lists have shortened: with it, then without it, at each step.
        for reading in (True, False):
            out = reply(build(fold, up, down), ("크기 제한(size limit): " + ", ".join(notes) + ".") if notes else "", names, reading)
            if wire_len(out) <= budget:
                return out
    return without_chart("그림은 크기 제한으로 생략(chart left out, size limit).")


# ---- VCF 플릿 구성도 ---------------------------------------------------------------------------
async def fleet(svc) -> Optional[Dict[str, Any]]:
    """플릿 -> VCF 인스턴스 -> 도메인 -> vCenter(+NSX) -> 클러스터(호스트 수)·단독 호스트, 그리고 K8s 클러스터.

    {"build": 그림 만드는 함수, "line": 단계마다 한 줄(이름), "line_short": 단계마다 한 줄(수만), "status": 상태 문장}.
    읽을 VCF 인스턴스가 없으면 None."""
    from .tools import _as_records
    listing = await svc.invoke_api("getResources", query={"resourceKind": "VcfAdapterInstance"},
                                   limit=50, budget=200000)
    if svc._read_failed(listing):
        return None
    insts = [r for r in _as_records(listing.get("data")) if _exists(r) and r.get("name")]
    if not insts:
        return None
    fleet_name = ""
    for r in insts:
        fleet_name = fleet_name or await svc._fleet_of(_rid(r))
    fails: List[str] = []
    # 단계마다 따로 기록한다: 실패를 하나로 묶으니 K8s 목록만 실패해도 클러스터 줄이 "확인 못 함" 이 됐다(QA #40 낮음).
    # 위 단계가 실패하면 그 아래도 다 읽은 것이 아니므로 아래 단계도 실패로 본다(scope 에서 이어 붙인다).
    lost = {"domain": False, "vcenter": False, "cluster": False}

    def took(pairs, level):
        for _, (recs, w) in pairs.items():
            if w:
                fails.append(w)
                lost[level] = True
        return {rid: recs for rid, (recs, w) in pairs.items()}

    dom_of = took(await related_many(svc, [_rid(i) for i in insts], "children"), "domain")
    domains = {_rid(i): [d for d in dom_of.get(_rid(i), []) if d.get("kind") == "VCFDomain"] for i in insts}
    all_domains = [d for ds in domains.values() for d in ds]
    dprops = await svc._latest_props({_rid(d): d.get("name") for d in all_domains}, ["configuration|DomainType"])
    kids_of = took(await related_many(svc, [_rid(d) for d in all_domains], "children"), "vcenter")
    vcs_all = {_rid(k): k for ks in kids_of.values() for k in ks if k.get("kind") == "VMwareAdapter Instance"}
    nsx_all = {_rid(k): k for ks in kids_of.values() for k in ks if "nsx" in str(k.get("kind") or "").lower()}
    dc_of = took(await related_many(svc, list(vcs_all), "children"), "cluster")
    dcs = {_rid(x): x for xs in dc_of.values() for x in xs if x.get("kind") == "Datacenter"}
    cl_of_dc = await related_many(svc, list(dcs), "children")
    for _, (recs, w) in cl_of_dc.items():
        if w:
            fails.append(w)
            lost["cluster"] = True
    clusters = {_rid(x): x for recs, _ in cl_of_dc.values() for x in recs if x.get("kind") == "ClusterComputeResource"}
    hosts_of = await related_many(svc, list(clusters), "children")
    # 저장소·네트워크·관리 평면(2026-11-04 사용자): "VCF 인프라 전체 현황" 에 vSAN 이 없었다 -- 158 랩의 vSAN 클러스터
    # 객체(VirtualSANDCCluster)가 RED 인데 답은 vCenter YELLOW 하나만 말했고, NSX 는 관리 노드가 YELLOW 여도 어댑터
    # 객체가 GREEN 이라 조용했다. 데이터센터 자식(이미 읽은 cl_of_dc)에서 데이터스토어·vDS·vSAN 을, NSX 어댑터 아래
    # 관리 클러스터 -> 관리 노드를, 인스턴스 자식에서 SDDC Manager(VCF_DEPLOYMENT)를, Automation 은 목록으로 읽는다.
    def dc_kids(kind):
        return {did: [x for x in recs if x.get("kind") == kind] for did, (recs, _) in cl_of_dc.items()}
    ds_of, vds_of, vsan_of = dc_kids("Datastore"), dc_kids("VmwareDistributedVirtualSwitch"), dc_kids("VirtualSANDCCluster")
    sddc_of = {_rid(i): [k for k in dom_of.get(_rid(i), []) if k.get("kind") == "VCF_DEPLOYMENT"] for i in insts}
    # NSX 어댑터 -> ManagementCluster -> ManagementAppliances -> ManagementNode(158, 2026-11-04 확인: 관리 클러스터의
    # 자식은 묶음(Edge·Segments·Certificates …) 16개이고 노드는 Management Appliances 묶음 아래다). 묶음 종류 이름으로
    # 한 단계씩 내려간다 -- 없으면 노드 없이 그린다(지어내지 않는다).
    owner: Dict[str, str] = {nid: nid for nid in nsx_all}
    for step in ("ManagementCluster", "ManagementAppliances"):
        nxt: Dict[str, str] = {}
        for rid, (recs, w) in (await related_many(svc, list(owner), "children")).items():
            if w:
                fails.append(w)
            for r in recs:
                if r.get("kind") == step:
                    nxt[_rid(r)] = owner[rid]
        owner = nxt
    nsx_nodes: Dict[str, List[Dict[str, Any]]] = {nid: [] for nid in nsx_all}
    for rid, (recs, w) in (await related_many(svc, list(owner), "children")).items():
        if w:
            fails.append(w)
        nsx_nodes[owner[rid]] += [r for r in recs if r.get("kind") == "ManagementNode"]
    auto_listing = await svc.invoke_api("getResources", query={"resourceKind": "AutomationAdapter Instance"},
                                        limit=50, budget=200000)
    auto_why = svc._read_failed(auto_listing)
    autos = [] if auto_why else [r for r in _as_records(auto_listing.get("data")) if _exists(r) and r.get("name")]
    if auto_why:
        fails.append(f"VCF Automation 목록: {auto_why}")
    k8s_listing = await svc.invoke_api("getResources", query={"resourceKind": "KubernetesAdapter Instance"},
                                       limit=100, budget=200000)
    k8s_why = svc._read_failed(k8s_listing)
    k8s_list = [] if k8s_why else [r for r in _as_records(k8s_listing.get("data")) if _exists(r)]
    if k8s_why:
        fails.append(f"K8s 클러스터 목록: {k8s_why}")
    k8s_kids = await related_many(svc, [_rid(k) for k in k8s_list], "children")

    drawn = (insts + all_domains + list(vcs_all.values()) + list(nsx_all.values()) + list(clusters.values())
             + [h for recs, _ in list(hosts_of.values()) + list(cl_of_dc.values()) for h in recs
                if h.get("kind") == "HostSystem"] + k8s_list
             + [n for ns in nsx_nodes.values() for n in ns] + [x for xs in sddc_of.values() for x in xs] + autos
             + [x for xs in vsan_of.values() for x in xs] + [x for xs in vds_of.values() for x in xs]
             # 데이터스토어는 맨 뒤: 건강을 다시 읽는 수의 상한(_HEALTH_MAX)에 걸리면 수만 세는 것부터 비운다.
             + [x for xs in ds_of.values() for x in xs])
    health_why = await refresh_health(svc, drawn)
    health = Health()
    # vCenter 마다: [(클러스터, 호스트들 또는 읽기 실패면 None)], 데이터센터 바로 아래의 단독 호스트.
    tree_vc: Dict[str, Dict[str, Any]] = {}
    n_hosts, unknown_hosts = 0, 0
    for vid in vcs_all:
        entry = {"clusters": [], "standalone": [], "vsan": [], "vds": [], "datastores": []}
        for dc in [x for x in dc_of.get(vid, []) if x.get("kind") == "Datacenter"]:
            recs, w = cl_of_dc.get(_rid(dc), ([], ""))
            for key, table in (("vsan", vsan_of), ("vds", vds_of), ("datastores", ds_of)):
                entry[key] += table.get(_rid(dc), [])
                for x in table.get(_rid(dc), []):
                    health.add(x)
            # witness 호스트는 데이터센터 바로 아래에 있다(QA M5): 세고 그린다.
            entry["standalone"] += [h for h in recs if h.get("kind") == "HostSystem"]
            for cl in [x for x in recs if x.get("kind") == "ClusterComputeResource"]:
                hs, host_why = hosts_of.get(_rid(cl), ([], ""))
                if host_why:
                    fails.append(host_why)
                hosts = None if host_why else [h for h in hs if h.get("kind") == "HostSystem"]
                entry["clusters"].append((cl, hosts))
                health.add(cl)
                for h in hosts or []:
                    health.add(h)
                n_hosts += len(hosts or [])
                unknown_hosts += hosts is None
        for h in entry["standalone"]:
            health.add(h, "단독 호스트")
        n_hosts += len(entry["standalone"])
        tree_vc[vid] = entry
    for r in insts + all_domains:
        health.add(r)
    for x in list(vcs_all.values()) + list(nsx_all.values()):
        health.add(x, "vCenter" if x.get("kind") == "VMwareAdapter Instance" else "NSX")
    for n in [n for ns in nsx_nodes.values() for n in ns] + [x for xs in sddc_of.values() for x in xs] + autos:
        health.add(n)
    k8s = []
    for kc in k8s_list:
        kids, w = k8s_kids.get(_rid(kc), ([], ""))
        if w:
            fails.append(w)
        k8s.append((kc, None if w else sum(1 for k in kids if k.get("kind") == "K8S-Minion")))
        health.add(kc, "K8s 클러스터")

    def cluster_label(cl, hosts, with_hosts):
        if not with_hosts:
            return str(cl.get("name"))
        return f"{cl.get('name')} · 호스트 {'미확인' if hosts is None else len(hosts)}"

    def role_label(head, parts):
        return f"{head}: " + " · ".join(f"{w} {len(rs)}" for w, rs in parts if rs)

    def build(fold: int, with_hosts: bool, fold_domains: int = 99, roles: bool = True) -> Graph:
        """roles: 저장소·네트워크 칸과 SDDC Manager·Automation 칸. 자리가 모자라면 이것부터 뺀다(범위 줄이 같은 내용을
        말한다) -- 클러스터·호스트 수를 접는 것보다 먼저."""
        g = Graph("LR")
        g.title = f"VCF 플릿 {fleet_name} 구성도" if fleet_name else "VCF 플릿 구성도"
        root = g.node("fleet", f"플릿: {fleet_name}" if fleet_name else "VCF 플릿")
        for inst in insts:
            i = g.node(_rid(inst), f"VCF 인스턴스: {inst.get('name')}", _hclass(inst))
            g.edge(root, i)
            for sm in sddc_of.get(_rid(inst), []) if roles else []:
                g.edge(i, g.node(_rid(sm), f"SDDC Manager: {sm.get('name')}", _hclass(sm)))
            ds = domains.get(_rid(inst), [])
            if len(ds) > fold_domains:
                # 큰 플릿(QA M1): 인스턴스마다 도메인을 한 칸으로.
                vids = {_rid(k) for d in ds for k in kids_of.get(_rid(d), []) if _rid(k) in vcs_all}
                ncl = sum(len(tree_vc[v]["clusters"]) for v in vids)
                h = worst([d.get("health") for d in ds]
                          + [c.get("health") for v in vids for c, _ in tree_vc[v]["clusters"]])
                g.edge(i, g.node(f"{_rid(inst)}|dom", f"도메인 ×{len(ds)} · vCenter {len(vids)} · 클러스터 {ncl}",
                                 _HEALTH_CLASS.get(h, "")))
                continue
            for d in ds:
                dtype = dprops.get(_rid(d), {}).get("configuration|DomainType", "")
                dn = g.node(_rid(d), f"{d.get('name')}{' · ' + dtype if dtype else ''}", _hclass(d))
                g.edge(i, dn)
                for k in kids_of.get(_rid(d), []):
                    if _rid(k) in nsx_all:
                        # NSX 칸의 색은 관리 노드까지 본다: 어댑터 객체는 GREEN 인데 노드 하나가 YELLOW 였다(158, 2026-11-04).
                        nodes = nsx_nodes.get(_rid(k), [])
                        g.edge(dn, g.node(_rid(k), f"NSX: {k.get('name')}" + (f" · 관리 노드 {len(nodes)}" if nodes else ""),
                                          _worst_class([k.get("health")] + [n.get("health") for n in nodes])))
                for k in kids_of.get(_rid(d), []):
                    if _rid(k) not in vcs_all:
                        continue
                    v = g.node(_rid(k), f"vCenter: {k.get('name')}", _hclass(k))
                    g.edge(dn, v)
                    entry = tree_vc[_rid(k)]
                    cls_list = entry["clusters"]
                    if len(cls_list) > fold:
                        h = worst([c.get("health") for c, _ in cls_list]
                                  + [x.get("health") for _, hs in cls_list for x in hs or []])
                        nh = sum(len(hs or []) for _, hs in cls_list)
                        g.edge(v, g.node(f"{_rid(k)}|cl", f"클러스터 ×{len(cls_list)} · 호스트 {nh}",
                                         _HEALTH_CLASS.get(h, "")))
                    else:
                        for cl, hosts in cls_list:
                            cls = _hclass(cl) or _worst_class(x.get("health") for x in hosts or [])
                            g.edge(v, g.node(_rid(cl), cluster_label(cl, hosts, with_hosts), cls))
                    if entry["standalone"]:
                        sa = entry["standalone"]
                        g.edge(v, g.node(f"{_rid(k)}|sa", f"단독 호스트 ×{len(sa)}",
                                         _worst_class(x.get("health") for x in sa)))
                    if roles and (entry["vsan"] or entry["datastores"]):
                        g.edge(v, g.node(f"{_rid(k)}|st",
                                         role_label("저장소", (("vSAN", entry["vsan"]), ("데이터스토어", entry["datastores"]))),
                                         _worst_class(x.get("health") for x in entry["vsan"] + entry["datastores"])))
                    if roles and entry["vds"]:
                        g.edge(v, g.node(f"{_rid(k)}|net", role_label("네트워크", (("VDS", entry["vds"]),)),
                                         _worst_class(x.get("health") for x in entry["vds"])))
        for a in autos if roles else []:
            g.edge(root, g.node(_rid(a), f"Automation: {a.get('name')}", _hclass(a)))
        for kc, nodes in k8s:
            g.edge(root, g.node(_rid(kc), f"K8s: {kc.get('name')} · 노드 {'미확인' if nodes is None else nodes}",
                                _hclass(kc)))
        return g

    # 한 줄에 "인스턴스 1, 도메인 1, vCenter 1, NSX 1, 클러스터 1, 호스트 4, K8s 클러스터 1" 을 늘어놓으니 무엇이 무엇
    # 아래인지 읽히지 않았다(관리자, 159 Open WebUI 2026-10-21). 위에서 아래로 한 줄씩, 한두 개면 이름을 쓴다.
    # 이름을 쓴 판(line)과 수만 쓴 판(line_short) 둘을 만든다: 이름이 그림 자리를 먹어 큰 플릿의 구성도가 접혔다
    # (QA #40 H2) -- 그림을 먼저 맞추고 남는 자리에 이름 판을 쓴다.
    dtypes = {_rid(d): dprops.get(_rid(d), {}).get("configuration|DomainType", "") for d in all_domains}
    clusters_all = [cl for e in tree_vc.values() for cl, _ in e["clusters"]]
    standalone = sum(len(e["standalone"]) for e in tree_vc.values())
    lost_dom = lost["domain"]
    lost_vc = lost_dom or lost["vcenter"]
    lost_cl = lost_vc or lost["cluster"]
    if lost_cl and not n_hosts:
        # 클러스터를 못 읽었으면 호스트도 못 읽은 것이다 -- "호스트 0대" 는 빈손을 없음으로 말하는 것(QA #40 M3).
        host_text = "호스트 확인 못 함"
    else:
        # 괄호는 하나로 모은다: "(…호스트 조회 실패)(단독 호스트 1대 포함)" 처럼 두 번 붙었다(QA #40 낮음).
        notes = ([f"클러스터 {unknown_hosts}개는 호스트 조회 실패"] if unknown_hosts else []) + \
                (["일부 관계 조회 실패"] if lost_cl and not unknown_hosts else []) + \
                ([f"단독 호스트 {standalone}대 포함"] if standalone else [])
        host_text = (f"{'확인된 ' if unknown_hosts or lost_cl else ''}호스트 {n_hosts}대"
                     + (f"({', '.join(notes)})" if notes else ""))
    by_type: Dict[str, int] = {}
    for d in all_domains:
        by_type[dtypes.get(_rid(d)) or "유형 미확인"] = by_type.get(dtypes.get(_rid(d)) or "유형 미확인", 0) + 1
    dom_types = ", ".join(f"{t} {n}" for t, n in sorted(by_type.items()))

    def scope(names: bool) -> str:
        def say(recs, failed, extra=lambda r: ""):
            return _names(recs, extra, failed) if names else _count(recs, failed)
        dom = (_names(all_domains, lambda d: f"({dtypes[_rid(d)]})" if dtypes.get(_rid(d)) else "", lost_dom)
               if names and len(all_domains) <= 2 else
               (f"{len(all_domains)}개({dom_types})" if all_domains else _count(all_domains, lost_dom)))
        lines = [f"구성 범위(scope) -- {'플릿 ' + fleet_name if fleet_name else 'VCF 플릿'} 아래:",
                 "- VCF 인스턴스: " + say(insts, False),
                 "- 도메인: " + dom,
                 "- vCenter: " + say(list(vcs_all.values()), lost_vc)
                 + (" · NSX: " + say(list(nsx_all.values()), lost_vc) if nsx_all else ""),
                 "- 클러스터: " + say(clusters_all, lost_cl) + f", {host_text}"]
        # 저장소·네트워크·관리 평면 줄(2026-11-04): 없으면(읽기 실패도 아니면) 줄을 내지 않는다 -- 지어내지 않는다.
        vsan_all = [x for e in tree_vc.values() for x in e["vsan"]]
        ds_all = [x for e in tree_vc.values() for x in e["datastores"]]
        vds_all = [x for e in tree_vc.values() for x in e["vds"]]
        if vsan_all or ds_all or lost_cl:
            lines.append("- 저장소: " + " · ".join(
                p for p in ((("vSAN 클러스터 " + say(vsan_all, lost_cl)) if vsan_all or lost_cl else ""),
                            (("데이터스토어 " + _count(ds_all, lost_cl)) if ds_all or lost_cl else "")) if p))
        if vds_all or lost_cl:
            lines.append("- 네트워크: VDS " + say(vds_all, lost_cl)
                         + (" · NSX 관리 노드 " + say([n for ns in nsx_nodes.values() for n in ns], False)
                            if any(nsx_nodes.values()) else ""))
        sddc_all = [x for xs in sddc_of.values() for x in xs]
        if sddc_all or autos or auto_why:
            lines.append("- 관리 평면(management): " + " · ".join(p for p in (
                ("SDDC Manager " + say(sddc_all, False)) if sddc_all else "",
                ("VCF Automation " + (f"목록 조회 실패(read failed: {auto_why})" if auto_why else say(autos, False)))
                if autos or auto_why else "") if p))
        # K8s 클러스터는 플릿 아래가 아니다 -- KubernetesAdapter Instance 를 모두 나열할 뿐이다(랩의 부모는 K8S-World,
        # QA #40 낮음). 그래서 "Operations 에 등록된" 이라 쓴다.
        if k8s_why:
            # 목록을 못 읽은 것을 줄에서 지우면 실패가 상태 문장의 첫 건 뒤에 묻힌다(QA #40 M5).
            lines.append(f"- Operations 에 등록된 K8s 클러스터: 목록 조회 실패(read failed: {k8s_why})")
        elif k8s:
            nodes = {id(kc): n for kc, n in k8s}
            lines.append("- Operations 에 등록된 K8s 클러스터: " + say(
                [kc for kc, _ in k8s], False,
                lambda kc: f"(노드 {'미확인' if nodes[id(kc)] is None else nodes[id(kc)]})"))
        return "\n".join(lines)
    return {"build": build, "line": scope(True), "line_short": scope(False), "name": fleet_name,
            "status": health.sentence(fails, health_why), "bad": health.bad()}


def _names(recs, extra=lambda r: "", failed: bool = False) -> str:
    """한두 개면 이름(그 뒤에 extra), 그보다 많으면 "N개(앞의 둘 …)". 0개는 조회 실패가 있었으면 "확인 못 함"."""
    named = [f"{r.get('name')}{extra(r)}" for r in recs]
    if not named:
        return _count(recs, failed)
    if len(named) <= 2:
        return ", ".join(named)
    return f"{len(named)}개({', '.join(named[:2])} …)"


def _count(recs, failed: bool = False) -> str:
    # 관계 조회가 실패했는데 "없음" 이라 쓰면 빈손을 없음으로 바꿔 말하는 것이다(QA #40 H3).
    if not recs:
        return "확인 못 함(관계 조회 실패)" if failed else "없음"
    return f"{len(recs)}개"


# (접을 클러스터 수, 호스트 수 표시, 접을 도메인 수, 저장소·네트워크·관리 칸). 역할 칸을 먼저 빼고 그다음 클러스터를 접는다.
_FLEET_STEPS = ((8, True, 99, True), (8, True, 99, False), (4, True, 99, False), (2, True, 99, False),
                (1, True, 99, False), (0, True, 99, False), (0, False, 99, False),
                (0, False, 4, False), (0, False, 2, False), (0, False, 0, False))
_FLEET_LEFT_OUT = "구성도는 크기 제한으로 생략(diagram left out, size limit)."


def fleet_charts(info: Dict[str, Any]) -> List[Tuple[str, str]]:
    """[(mermaid 블록, 접은 설명)] 자세한 것부터. 같은 그림은 한 번만(작은 플릿은 접어도 그림이 같아 "접음" 이
    거짓말이 된다 -- 처음 나온, 접지 않은 판을 남긴다). 호출하는 쪽이 그림마다 범위 줄을 넣고 빼며 잰다."""
    out, seen = [], set()
    for fold, hosts, fold_dom, roles in _FLEET_STEPS:
        graph = info["build"](fold, hosts, fold_dom, roles)
        what = ("도메인을 인스턴스마다 한 칸으로" if fold_dom < 99 else
                "클러스터가 많은 vCenter 는 한 칸으로" if fold < 8 else "저장소·네트워크·관리 칸은 범위 줄로")
        # 제목 있는 판 다음에 제목 없는 판: 작은 상한(4K 프로필의 900~1000)에서는 제목을 그림을 접기 전에 뺀다.
        # The titled chart, then the same without its title: a small cap (the 4K profile's 900-1000) sheds the title before it folds.
        for titled in (True, False):
            chart = graph.mermaid(titled=titled)
            if chart in seen:
                continue
            seen.add(chart)
            out.append((chart, "" if roles else f"{what} 접음(folded, size limit)."))
    return out


def fit_fleet(info: Dict[str, Any], room: int, measure) -> Tuple[str, str]:
    """(mermaid 블록, 접은 설명). room 안에 들어가는 가장 자세한 그림. 하나도 안 들어가면 ("", 이유)."""
    for chart, cut in fleet_charts(info):
        if measure(chart) <= room:
            return chart, cut
    return "", _FLEET_LEFT_OUT
