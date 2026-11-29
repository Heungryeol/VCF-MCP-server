"""다음에 물어볼 만한 질문 2~3개.

답 아래에 붙여 주면 사용자가 무엇을 더 물을 수 있는지 알게 된다. 핵심은
**지어내지 않는 것**이다. 모델에게 "연관 질문을 만들어라" 고 시키면 그럴듯한데
답이 안 나오는 문장을 내놓는다 -- 시연에서 그걸 눌러 보면 빈손이 된다.

그래서 여기서는 서버가 방금 답한 것의 **실제 구조**에서만 만든다.

    문서 답   -> 그 문서에 실제로 있는 다른 절 이름, 이어보기, 요약
    목록 답   -> 그 표에 실제로 있는 열로 만든 정렬·조건 질문, 이어보기
    프로필 답 -> 그 대상에 실제로 있는 하위 항목

한 번 더: 없는 것은 제안하지 않는다. 제안한 질문은 전부 답이 나와야 한다.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Sequence

# 제안 전체가 먹는 글자 수 상한. 1,000자 응답에서 세 줄이 100자를 넘으면
# 정작 실어야 할 행을 밀어낸다.
BUDGET = 96
MAX = 3

MORE_KO = "나머지 보여줘"
MORE_EN = "show the rest"


# The same word in the other language: "ESXi Host 버전 정보 보여줘" got "ESXi 호스트 버전 정보 보여줘" as a thing to ask
# next -- its own question (#655 K-19). Whole words only ("ghost", "hostname" and "vmk" are other words), and only the
# two kinds the stock offers are written with.
_SAME_WORD = ((re.compile(r"(?<![a-z])hosts?(?![a-z])"), "호스트"),
              (re.compile(r"가상\s*머신|(?<![a-z])virtual\s+machines?(?![a-z])|(?<![a-z])vms(?![a-z])"), "vm"))


def _same_question(a: str, b: str) -> bool:
    """Two sentences that differ only in spacing, punctuation or the language a kind (host, VM) is written in."""
    def norm(t):
        t = (t or "").lower()
        for pattern, word in _SAME_WORD:
            t = pattern.sub(word, t)
        return re.sub(r"[\s\.\?!,·:;'\"“”‘’()\[\]]+", "", t)
    return bool(norm(a)) and norm(a) == norm(b)


def drop_asked(items: Sequence[str], request: str) -> List[str]:
    """The question just asked is not a thing to ask next. "VCF 9.1 문서
    p.790 요약해줘" came back under its own answer (2026-10-07)."""
    return [item for item in items if not _same_question(item, request)]


def _fit(items: Iterable[str], budget: int = BUDGET) -> List[str]:
    """상한 안에 들어가는 만큼만, 앞에서부터. 중복은 뺀다."""
    out: List[str] = []
    used = 0
    for item in items:
        text = (item or "").strip()
        if not text or text in out:
            continue
        cost = len(text) + 4          # 따옴표와 구분자
        if out and used + cost > budget:
            break
        out.append(text)
        used += cost
        if len(out) >= MAX:
            break
    return out


# ---------------------------------------------------------------- 문서

def for_document(*, siblings: Sequence[str] = (), has_more: bool = False,
                 summary_of: str = "", related: Sequence[str] = (),
                 korean: bool = True) -> List[str]:
    """문서 답에 붙일 질문.

    이어보기가 있으면 **그것도 이 목록의 첫 항목으로** 넣는다. 전에는 답
    아래에 "이어서 보려면 '나머지 보여줘'" 줄이 따로 붙고 그 아래 이 목록이
    또 붙어서, 모델이 꼬리 블록을 두 개 찍어야 했다. 4K 창에서는 그 둘을
    다 찍다가 턴이 죽었다 -- 서버는 767자로 정상 응답했는데 화면에는
    "An error has occurred" 만 떴고, 제안을 끄자(663자) 같은 질문이 살았다.
    블록 하나로 합치면 제안도 남고 꼬리도 하나다.

    Args:
        siblings: 같은 문서의 다른 절 이름(짧은 형태). 절 이름을 그대로 치면
            그 절이 열리므로 그대로 질문이 된다.
        has_more: 발췌가 잘렸는가. 참이면 "나머지 보여줘" 가 첫 항목이 된다.
        summary_of: 요약을 권할 문서의 이름(예: "KB 322249").
        related: 차점 문서의 제목.
        korean: 한국어로 물었는지.

    Returns:
        질문 문자열 0~3개.
    """
    items: List[str] = []
    if has_more:
        items.append("나머지 보여줘" if korean else "show the rest")
    items.extend(s for s in siblings if s)
    if summary_of:
        items.append(f"{summary_of} 요약해줘" if korean
                     else f"summarize {summary_of}")
    items.extend(r for r in related if r)
    return _fit(items)


# ---------------------------------------------------------------- 목록

# 제안 문장은 **그 자체로** 질문이어야 한다. "꺼져 있는 것만 보여줘" 는 앞 턴을
# 기억하는 사람에게는 질문이지만, 턴마다 새 MCP 세션을 여는 플랫폼의 모델에게는
# 주어 없는 문장이다. 2026-10-02 Gemma 4 는 "종류별로 ... 알려줘" 를 돌려받고
# 도구를 부르지 않은 채 "어떤 목록인지" 되물었고, 서버에 그대로 보냈더라도
# 검색은 클러스터 목록을 골랐다(주어가 없으니 아무 컬렉션에나 걸린다). 그래서
# 문장마다 주어(VM, 데이터스토어, 호스트)를 박는다. 주어가 들어간 문장은
# 전부 tests/demo_dryrun 픽스처에서 답이 나오는 것만 남겼다 -- "종류별로 몇
# 개씩", "클러스터별로 몇 대씩", "디스크를 가장 많이 쓰는" 은 주어를 붙여도
# 서버가 그 답을 못 만들어(목록만 다시 나옴) 뺐다.
SUBJECTS = {
    "vm": ("VM", "VMs"),
    "datastore": ("데이터스토어", "datastores"),
    "host": ("호스트", "hosts"),
    "cluster": ("클러스터", "clusters"),
    "network": ("네트워크", "networks"),
    "dvs": ("분산 스위치", "distributed switches"),
    "dvportgroup": ("분산 포트그룹", "distributed port groups"),
}

# 열 이름 -> (주어 후보, 한국어 문장, 영어 문장). {s} 가 주어 자리다. 여기
# 없는 열로는 제안하지 않는다.
_COLUMN_QUESTIONS = (
    # 조건 질문을 상위 N 질문보다 앞에 둔다. 세 자리 중 하나는 "나머지
    # 보여줘" 가 가져가므로, Tools 표에서 Tools 질문이 밀려나지 않게.
    # 영어 문장은 서버가 실제로 정렬·거르기까지 해 주는 꼴만 남겼다 --
    # "bottom 3 datastores by free space" 는 영어 파서가 못 받아 뺐다("" 는
    # 영어 제안 없음).
    ("power_state", ("vm", "host"), "꺼져 있는 {s}만 보여줘",
     "list powered-off {s}"),
    ("tools_status", ("vm",), "VMware Tools 가 안 도는 {s}만 보여줘",
     "list {s} where Tools is not running"),
    ("tools_version", ("vm",), "VMware Tools 가 안 도는 {s}만 보여줘",
     "list {s} where Tools is not running"),
    ("free_space", ("datastore",), "여유 공간이 가장 적은 {s} 3개 보여줘", ""),
    ("free_gb", ("datastore",), "여유 공간이 가장 적은 {s} 3개 보여줘", ""),
    ("free_pct", ("datastore",), "여유 공간이 가장 적은 {s} 3개 보여줘", ""),
    ("capacity", ("datastore",), "전체 용량이 가장 큰 {s} 3개 보여줘", ""),
    ("capacity_gb", ("datastore",), "전체 용량이 가장 큰 {s} 3개 보여줘", ""),
    ("memory_size_mib", ("vm",), "메모리를 가장 많이 쓰는 {s} 5개 보여줘",
     "top 5 {s} by memory"),
    ("memory_size_gib", ("vm",), "메모리를 가장 많이 쓰는 {s} 5개 보여줘",
     "top 5 {s} by memory"),
    ("memory_gib", ("vm",), "메모리를 가장 많이 쓰는 {s} 5개 보여줘",
     "top 5 {s} by memory"),
    ("cpu_count", ("vm",), "CPU를 가장 많이 쓰는 {s} 5개 보여줘",
     "top 5 {s} by vCPU"),
    ("host", ("vm",), "호스트별로 {s}이 몇 대씩인지 알려줘", ""),
    # vGPU 표 밑에는 사용률 질문을 ops 로 보내는 문장을 둔다. "VCF Operations
    # 에서" 로 시작하는 문장은 WHICH TOOL 이 ops_query 로 보낸다.
    ("vgpu_profile", ("vm",), "VCF Operations 에서 호스트별 GPU 사용률 알려줘",
     "GPU utilisation per host in VCF Operations"),
    # Physical layer (2026-10-16): the hardware table leads to the switch
    # table and back; "서버" in the question keeps WHICH TOOL on vcenter.
    ("serial", ("host",), "호스트 업링크가 어느 스위치 포트에 꽂혀 있어?",
     "which switch port is each host uplink cabled to?"),
    ("gpus", ("host",), "호스트별 BIOS 버전이랑 메모리 용량 보여줘",
     "BIOS version and memory per host"),
    ("switch_port", ("host",), "호스트 서버 모델이랑 시리얼 번호 알려줘",
     "host server model and serial number"),
)

# 열 이름으로 주어를 짐작한다. `used.op_id` 가 없는 vSphere SDK 답(VM 전수
# 조회, 데이터스토어 전수 조회)에 쓴다.
_COLUMN_HINTS = (
    (("tools_status", "tools_version", "guest_os", "cpu_count",
      "memory_gib", "memory_size_mib", "memory_size_gib", "vgpu_profile"), "vm"),
    (("free_pct", "free_gb", "free_space", "capacity", "capacity_gb"),
     "datastore"),
    (("product", "build", "connection_state", "serial", "bios", "gpus",
      "vmnic", "switch_port", "switch_os"), "host"),
    (("drs_enabled", "ha_enabled"), "cluster"),
    (("mtu", "uuid", "portgroups"), "dvs"),
    (("vlan", "binding", "switch"), "dvportgroup"),
)

_REQUEST_HINTS = (
    # Before "스토리지": a list of storage policies is not a list of datastores (#472).
    (("스토리지 정책", "스토리지정책", "저장소 정책", "storage polic"), "policy"),
    (("분산 포트그룹", "분산포트그룹", "dvportgroup", "distributed port"), "dvportgroup"),
    (("분산 스위치", "분산스위치", "distributed switch", "dvs", "vds"), "dvs"),
    (("데이터스토어", "datastore", "스토리지"), "datastore"),
    (("호스트", "host", "esxi"), "host"),
    (("클러스터", "cluster"), "cluster"),
    (("네트워크", "network", "포트그룹", "portgroup"), "network"),
    (("vm", "가상머신", "가상 머신", "virtual machine"), "vm"),
)


def subject_of(*, used: Any = None, columns: Sequence[str] = (),
               request: str = "") -> str:
    """이 답이 무엇의 목록인지: "vm" / "datastore" / "host" / "cluster" /
    "network", 모르면 "".

    세 가지를 차례로 본다. 답의 `used.op_id`·`used.path`(REST 경로에 컬렉션
    이름이 있다), 열 이름(SDK 답), 마지막으로 사용자의 문장.

    Args:
        used: 답의 `used` 항목.
        columns: 표의 열 이름.
        request: 사용자의 문장.

    Returns:
        SUBJECTS 의 키 하나, 또는 빈 문자열.
    """
    probe = ""
    if isinstance(used, dict):
        probe = " ".join(str(used.get(k) or "") for k in ("op_id", "path")).lower()
    if probe:
        for key, needles in (("policy", ("storage/polic",)),
                             ("datastore", ("datastore",)),
                             ("network", ("network",)),
                             ("cluster", ("cluster",)),
                             ("host", ("host",)),
                             ("vm", ("vcenter_vm", "/vm", "vcenter/vm"))):
            if any(n in probe for n in needles):
                return key
    have = {str(c).strip().lower() for c in columns}
    for names, key in _COLUMN_HINTS:
        if have & set(names):
            return key
    text = (request or "").lower()
    for words, key in _REQUEST_HINTS:
        if any(w in text for w in words):
            return key
    return ""


def for_rows(*, columns: Sequence[str] = (), has_more: bool = False,
             korean: bool = True, subject: str = "") -> List[str]:
    """목록·표 답에 붙일 질문.

    Args:
        columns: 그 표에 실제로 있는 열 이름.
        has_more: 안 보여준 행이 남았는지.
        korean: 한국어로 물었는지.
        subject: 이 표가 무엇의 목록인지(SUBJECTS 의 키). 비우면 열 이름으로
            짐작하고, 그래도 모르면 열 제안은 내지 않는다 -- 주어 없는 문장은
            눌렀을 때 엉뚱한 컬렉션으로 간다.

    이어보기가 있으면 **그것도 이 목록의 첫 항목으로** 넣는다. 문서 답에서
    먼저 겪은 일인데, 표 아래 "나머지 N대는 ..." 줄과 이 목록이 따로 붙으면
    모델이 꼬리 블록을 두 개 찍어야 한다. 4K 창에서는 그 둘을 다 찍다가 턴이
    죽었다. 블록 하나로 합치면 제안도 남고 꼬리도 하나다.

    Returns:
        질문 문자열 0~3개.
    """
    items: List[str] = []
    if has_more:
        items.append("나머지 보여줘" if korean else "show the rest")
    have = {str(c).strip().lower() for c in columns}
    subject = subject or subject_of(columns=columns)
    noun = SUBJECTS.get(subject)
    if noun:
        s = noun[0] if korean else noun[1]
        for key, subjects, ko, en in _COLUMN_QUESTIONS:
            if key in have and subject in subjects:
                template = ko if korean else en
                if template:
                    items.append(template.format(s=s))
    return _fit(items)


# ---------------------------------------------------------------- 프로필

# 한 대상의 프로필에서 더 파고들 수 있는 곳. 왼쪽 낱말이 답에 실제로
# 있을 때만 제안한다.
_PROFILE_QUESTIONS = (
    ("disk", "디스크 목록 보여줘", "show its disks"),
    ("ethernet", "네트워크 어댑터 보여줘", "show its network adapters"),
    ("nic", "네트워크 어댑터 보여줘", "show its network adapters"),
    ("tools", "VMware Tools 상태 확인해줘", "check its VMware Tools status"),
    ("guest", "게스트 OS랑 IP 알려줘", "show its guest OS and IP"),
    ("power_state", "전원 상태만 알려줘", "show its power state"),
    ("boot", "부팅 옵션 어떻게 되어 있어?", "show its boot options"),
)


def for_profile(*, fields: Iterable[str] = (), korean: bool = True,
                name: str = "") -> List[str]:
    """대상 한 개의 프로필 답에 붙일 질문.

    Args:
        fields: 답에 실린 필드 이름. 부분 일치로 본다
            (`hardware_disk`, `disks` 둘 다 "disk" 로 잡힌다).
        korean: 한국어로 물었는지.
        name: 그 대상의 이름. 있으면 문장 앞에 붙여 그 자체로 질문이 되게
            한다.

    Returns:
        질문 문자열 0~3개.
    """
    blob = " ".join(str(f).lower() for f in fields)
    items = [ko if korean else en
             for key, ko, en in _PROFILE_QUESTIONS if key in blob]
    if name:
        # 이름을 앞에 붙인다: "bvx-testvm01 디스크 목록 보여줘". 이름이 없는
        # "디스크 목록 보여줘" 는 턴마다 새 세션을 여는 플랫폼에서 주어
        # 없는 문장이 되어 엉뚱한 컬렉션으로 간다(목록 제안과 같은 이유).
        items = [f"{name} {q}" if korean else f"{q} for {name}" for q in items]
    return _fit(items)


# 제안이 둘이 안 될 때 채우는 질문. 주어별로, 전부 데모 픽스처에서 답이
# 나오는 문장만(2026-10-07: "최소 2가지는 제안해 달라").
FALLBACK_QUESTIONS = {
    "vm": (["VM 목록 보여줘", "꺼져 있는 VM만 보여줘", "메모리를 가장 많이 쓰는 VM 5개 보여줘"],
           ["list VMs", "list powered-off VMs"]),
    "host": (["호스트 목록 보여줘", "ESXi 호스트 버전 정보 보여줘", "유지보수 모드인 호스트 있어?"],
             ["list hosts", "list powered-off hosts"]),
    "datastore": (["데이터스토어 목록 보여줘", "여유 공간이 가장 적은 데이터스토어 3개 보여줘"],
                  ["list datastores"]),
    "cluster": (["클러스터 목록 보여줘", "호스트 목록 보여줘"], ["list clusters", "list hosts"]),
    "network": (["네트워크 목록 보여줘", "분산 스위치 목록 보여줘"], ["list networks"]),
    "dvs": (["분산 스위치 목록 보여줘", "분산 포트그룹 목록 보여줘"], ["list distributed switches"]),
    "dvportgroup": (["분산 포트그룹 목록 보여줘", "분산 스위치 목록 보여줘"], ["list distributed port groups"]),
    # After a list of storage policies: the documents of the policy's own questions (both answer from the manual).
    # "스토리지 정책 준수 여부 확인 방법" opened "Define a Storage Policy" (p.2939): the manual's compliance page (p.3064) is not found by
    # a Korean sentence, so the chip said one thing and opened another (#482 admin QA, F4). Each offer opens the page it names.
    "policy": (["스토리지 정책 생성 방법", "기본 스토리지 정책 변경 방법"],
               ["how to change the default storage policy"]),
    "": (["VM 목록 보여줘", "데이터스토어 목록 보여줘", "호스트 목록 보여줘"],
         ["list VMs", "list datastores", "list hosts"]),
}


def fill_to_two(picked: Sequence[str], *, subject: str = "", korean: bool = True,
                request: str = "", skip: Any = None) -> List[str]:
    """Top the list up to two questions from the subject's stock, never the
    one just asked and never a repeat. `skip(line)` true leaves a stock line out
    (the caller knows which one would draw the table just shown, #655 K-18)."""
    out = list(picked)
    ko, en = FALLBACK_QUESTIONS.get(subject or "", FALLBACK_QUESTIONS[""])
    for line in (ko if korean else en) + (FALLBACK_QUESTIONS[""][0] if korean else FALLBACK_QUESTIONS[""][1]):
        if len(out) >= 2:
            break
        if line in out or _same_question(line, request) or (skip is not None and skip(line)):
            continue
        out.append(line)
    return out


_NOT_ENGLISH = {"kb", "vm", "vms", "nsx", "esxi", "esx", "vcf", "cpu", "gpu", "vgpu",
                "bgp", "dfw", "tep", "sddc", "ops", "vds", "dvs", "vsan", "drs", "ha",
                "cause", "resolution", "symptoms", "issue", "workaround"}


def wants_korean(text: str) -> bool:
    """질문이 한국어인지. 제안도 같은 말로 낸다.

    한글이 있으면 한국어. 한글이 없어도 "KB 456648", "KB 456648 Cause" 처럼
    번호와 제품어·절 이름뿐이면 한국어로 본다 -- 사용자는 한국어 사용자이고,
    그 답 밑에 "show the rest" 가 나왔다(2026-10-12). 영어 낱말이 둘 이상
    있어야 영어 질문이다("show the rest", "list powered-off VMs").
    """
    if re.search(r"[가-힣]", text or ""):
        return True
    words = [w.lower() for w in re.findall(r"[A-Za-z]{2,}", text or "")]
    english = [w for w in words if w not in _NOT_ENGLISH]
    return len(english) < 2


def attach(out: Dict[str, Any], questions: Sequence[str]) -> Dict[str, Any]:
    """제안이 있을 때만 `next` 를 단다. 빈 배열은 달지 않는다(글자 낭비)."""
    if questions:
        out["next"] = list(questions)
    return out


def _machine_call(request: str) -> bool:
    """The gateway's own calls ("is this a VM?", "draw it", "does this vCenter have a Supervisor?", the where-is-the-log
    sentence under its mark) are answered with the value alone: nothing for a person to press, and nothing to add to
    what the gateway reads -- the "not a component" answer of the last one would otherwise get starting questions."""
    from .tools import LOG_PLACE_MARK      # here, not at the top: tools imports this module
    from .vks_certs import PRESENCE_MARK
    from .vmtopology import DRAW_MARK, PROBE_MARK
    return isinstance(request, str) and (request.startswith(LOG_PLACE_MARK)
                                         or any(mark in request for mark in (PROBE_MARK, DRAW_MARK, PRESENCE_MARK)))


def starter(result: Dict[str, Any], request: str, cap: int, measure, enabled: bool = True) -> Dict[str, Any]:
    """Three starting questions on an answer that has none: an error, a name that does not exist, a document that was not
    found, a table the product wrote no follow-ups for (159, 2026-11-23: 12 of 131 smoke questions came back without any, and a
    person who read "찾지 못했습니다" had nothing to press).

    The stock is the one `fill_to_two` ends with (VM, 호스트, 데이터스토어 목록 -- answered on every environment), minus the question
    just asked, in the language the question was asked in. Only added when the answer has no `next` and no finished list in
    its note, is not a hand-over (`redirect`: the model is sent to another tool and prints nothing) or one of the gateway's own
    marked calls, and still fits `cap`
    -- fewer questions, then none, never a shorter answer. Changed in place.

    Args:
        result: A finished (slimmed) answer.
        request: The user's sentence.
        cap: The answer's character limit as `measure` counts it.
        measure: wire_len.
        enabled: VC_STARTER_CHIPS.

    Returns:
        The same dict.
    """
    if not enabled or not cap or not isinstance(result, dict) or result.get("redirect"):
        return result
    if _machine_call(request):
        return result
    if result.get("next") or "이어서 물어볼 만한 것" in str(result.get("note") or ""):
        return result
    ko, en = FALLBACK_QUESTIONS[""]
    picked = drop_asked(ko if wants_korean(request) else en, request)[:MAX]
    while picked:
        if measure({k: v for k, v in dict(result, next=picked).items() if not str(k).startswith("_")}) <= cap:
            result["next"] = picked
            break
        picked = picked[:-1]
    return result


def own_next(result: Dict[str, Any], questions: Sequence[str], cap: int, measure) -> Dict[str, Any]:
    """The answer's own follow-ups in place of the generic ones. A continuation offer ("나머지 보여줘") stays first,
    and only as many are kept as fit under `cap` by `measure` -- rows and columns are never given up for them."""
    kept = [q for q in (result.get("next") or []) if q in ("나머지 보여줘", "show the rest")]
    result.pop("next", None)
    picked = kept + [q for q in questions if q and q not in kept]
    room = cap - measure(result)
    while picked:
        if measure({"next": picked}) - 2 <= room:
            result["next"] = picked
            break
        picked = picked[:-1]
    return result


def columns_of(data: Any) -> List[str]:
    """답에 실린 열 이름. 표(compact) 모양과 레코드 목록 모양 둘 다 받는다.

    Args:
        data: `{"columns": [...], "rows": [...]}` 또는 레코드(사전) 목록,
            또는 레코드 하나.

    Returns:
        열 이름 목록. 알아볼 수 없으면 빈 목록.
    """
    if isinstance(data, dict):
        cols = data.get("columns")
        if isinstance(cols, list):
            return [str(c) for c in cols]
        return [str(k) for k in data]
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return [str(k) for k in data[0]]
    return []


def row_count_of(data: Any) -> int:
    """답에 실린 행 수. 열 이름과 같은 두 모양을 받는다."""
    if isinstance(data, dict):
        rows = data.get("rows")
        if isinstance(rows, list):
            return len(rows)
        table = data.get("table")
        if isinstance(table, str) and data.get("_format") == "markdown":
            # 머리글과 구분선을 뺀 줄 수. 전에는 표 하나가 "행 1개" 로
            # 세어져 호스트 4대 목록에 프로필 제안이 붙었다.
            return max(0, table.count("\n") - 1)
        return 1
    if isinstance(data, list):
        return len(data)
    return 0
