"""The controller's VRF contexts (#1070): which exist, in which tenant and cloud, and which NSX VPC each stands for.

Why this answer exists: on a VCF 9.1.2 build (admin, 2026-12) the VrfContext of a VCF Automation organisation's VPC was
never created on Avi. AKO logged "VrfContext not found for /orgs/default/projects/<id>/vpcs/<vpc>", no LoadBalancer
service got an address, and nothing here could show the one table that says so. Avi makes a VIP in a VPC only when a
VrfContext carries that VPC's path in `attrs` (key "tier1path"); the Supervisor's own VPCs get theirs from Avi's NSX
import, an organisation's VPCs from VCF Automation.

Read-only (VrfContext is read with GET; the workaround of creating one by hand is told, never done). What this server
cannot know is said: which VPCs NSX has is NSX's to answer, and the AKO / controller / NSX policy logs are not read.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .api_client import AviError

PATH = "/api/vrfcontext"
# A VPC path as NSX and AKO write it; the sentence may carry the one from the AKO log line. ASCII only, and a dot only
# inside a name: "\w" took the Korean particle and the full stop glued to the path ("…/vpcs/v1가 없어", "…/vpcs/v1.")
# and the exact compare then said a context that exists is absent (#1071 review P1).
_SEG = r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*"
_VPC_PATH = re.compile(rf"/orgs/{_SEG}/projects/{_SEG}/vpcs/{_SEG}")
# The word itself, in the spellings seen: "VRF", "VRFs", "VrfContext", "vrf context", "VRF 컨텍스트", "VRF컨텍스트".
# An ASCII letter, digit, "_" or "-" on either side makes it part of a name ("vrf-blue-vs", "myvrf"), and so does a
# "." or ":" with a name character behind it ("vrf.web", "vrf:blue"); Korean right after it does not ("VRF가").
_VRF = re.compile(r"(?<![A-Za-z0-9_-])(?<![A-Za-z0-9][.:])vrfs?(?:[\s_-]*contexts?)?(?![A-Za-z0-9_-]|[.:][A-Za-z0-9])", re.I)
# Avi's own word for it, or Avi named: with these an NSX word beside it does not send the sentence away.
_AVI_SAID = re.compile(r"contexts?|컨텍스트|(?<![a-z])(?:avi|alb|ako)(?![a-z])", re.I)
# NSX has VRFs of its own (a Tier-0 VRF gateway, its BGP): not this table (#1071 review P3).
_NSX_VRF = re.compile(r"(?<![a-z])(?:nsx|tier-?0|t0|bgp|evpn|gateways?)(?![a-z])|게이트웨이|라우팅|routing", re.I)
# Another Avi object the sentence is about; a VRF named beside it is that object's scope, not the subject
# ("VRF 의 가상 서비스 목록", "VRF별 서비스 엔진 상태") -- the pool and engine words are the service's own (#1071 P2-1).
_VS_WORD = re.compile(r"가상\s*서비스|버추얼\s*서비스|virtual\s*services?|(?<![A-Za-z0-9_-])vs(?![A-Za-z0-9_-])", re.I)
# "안 만들어졌어", "없어", "not found", "빠진", "missing": the sentence is about one that is not there, or about the
# 5-minute VIP drop that followed the hand-made one. The guide below is added for these only.
_MISSING = re.compile(r"not\s*found|missing|없(?:어|다|음|는|습|나|네|대|길|으)|안\s*(?:만들|생기|생겼|생성|보이|보여|나와)|"
                      r"(?:만들어지|생성되|생기)지\s*않|빠[진졌져]|누락|끊[기겨김]|할당\s*(?:안|이\s*안|되지)|"
                      r"못\s*(?:받|만들|찾)|실패|fail", re.I)
# "이상 없어?" asks whether all is well, "VRF 없는 테넌트" filters tenants: neither says a context is missing.
_NOT_MISSING = re.compile(r"(?:이상|문제|장애|오류|에러|다운|down)\s*(?:이|가|은|는|된\s*(?:것|거|게))?\s*없\S*|없는\s*(?:테넌트|클라우드)", re.I)
# An order to change the controller. "만들어졌어?" / "생성됐어?" ask whether it happened and are not orders.
_WRITE = re.compile(r"(?:만들어|생성해|추가해|삭제해|지워|제거해|바꿔|변경해|수정해)\s*(?:줘|주세요|줄래\??|줄\s*수\s*있(?:어|나요|을까)\??|라|봐)?\s*[.!]?\s*$|"
                    r"^\s*(?:create|add|delete|remove|make)\b", re.I)
# "VRF 어떻게 만들어" ends like an order and asks how: the how-to stays out of scope.
_HOW_TO = re.compile(r"어떻게|방법|하려면|how\s+(?:to|do)", re.I)
# "만들어졌어?" asks whether one exists -- a state question the table answers, though "만들어" is an out-of-scope word.
_WAS_MADE = re.compile(r"만들어\s*(?:졌|진|지[는고])|생성\s*(?:됐|되었|된|되[는고])|생[겼긴기]")
_VPC_ONLY = re.compile(r"vpc", re.I)

GUIDE = ("참고(VCF 9.1.2 구축 사례 기준): Avi 는 VPC 마다 그 VPC 경로를 `tier1path` 로 가진 VrfContext 가 있어야 VIP 를 "
         "만듭니다. Supervisor 기본 프로젝트의 VPC 는 Avi 가 NSX 에서 가져오고, VCF Automation 조직 프로젝트의 VPC 는 "
         "VCF Automation 이 등록합니다. 없으면 AKO 로그에 `VrfContext not found for /orgs/…/vpcs/…` 가 남고 "
         "LoadBalancer 서비스가 외부 IP 를 받지 못합니다. 운영 환경에서는 손으로 만들기 전에 Broadcom 지원(SR)에 "
         "확인하세요 — 손으로 만든 VrfContext 만으로는 VIP 경로가 주기적으로 지워져 VIP 가 끊길 수 있습니다. "
         "이 서버는 AKO·컨트롤러·NSX 로그를 읽지 않고, NSX 에 어떤 VPC 가 있는지도 알지 못합니다.")
READ_ONLY = "이 서버는 읽기 전용이라 VRF 컨텍스트를 만들거나 지우지 않습니다 — 지금 있는 것만 보여 드립니다."
# "NSX 경로": tier1path holds a VPC's path or a plain Tier-1's ("/infra/tier-1s/…") -- 159 has one of the four so; the
# column said "VPC 경로" for both and the first line counted both as VPCs (A's review of #1071, P2).
COLS = [("name", "이름"), ("tenant", "테넌트"), ("cloud", "클라우드"), ("vpc", "NSX 경로(tier1path)"), ("by", "만든 주체")]
# A plain Tier-1's path, which a sentence may ask about as it asks about a VPC's.
# A project's Tier-1 is "/orgs/<org>/projects/<p>/infra/tier-1s/<id>": read whole -- cut to its tail it was looked
# for as another path and a context that exists was said absent (QA r4 P2-2).
# Not the tail of a longer path -- but a Korean particle glued before it is no path ("경로는/infra/…"), and NSX's API
# URL carries the very path ("/policy/api/v1/infra/tier-1s/…") (QA r5 P3-A).
_T1_PATH = re.compile(rf"(?:(?<=/policy/api/v1)|(?<![A-Za-z0-9_/-]))(?:/orgs/{_SEG}/projects/{_SEG})?/infra/tier-1s/{_SEG}")

# "VRF 목록에서 Tier-1 만 보여줘" got every row and no word of the condition. No filter: that was tried and took names that end
# in t1 (QA r6, 2026-12-15) -- so the condition is only said not to be applied, and only where "Tier-1" is written out by
# itself and the sentence ends in an ask for the list ("Tier-1 만 있어?" and "Tier-1 만 빼고" are other questions).
_T1_ONLY = re.compile(r"(?<![A-Za-z0-9_./-])(?:tier[- ]?1|티어[- ]?1)\s*(?:경로|게이트웨이)?\s*(?:인\s*)?(?:것|거)?\s*만\s*"
                      r"(?:(?:좀|목록|리스트|따로)\s*)*(?:(?:보여|알려|뽑아|골라|조회해|정리해)\s*(?:줘|주세요|줄래)?(?:요)?)?\s*[.?!~]*\s*$", re.I)
T1_NOT_APPLIED = "'Tier-1 만' 조건은 적용하지 않았습니다 — NSX 경로에 `/infra/tier-1s/` 가 있는 행이 Tier-1 입니다."


def is_vpc(path: Any) -> bool:
    return bool(_VPC_PATH.fullmatch(str(path or "").rstrip("/")))


def asks(text: str) -> bool:
    """The sentence says VRF, or carries a VPC path (the AKO line pasted without the word)."""
    text = text or ""
    return bool(_VRF.search(text) or _VPC_PATH.search(text))


def says_vrf(text: str) -> bool:
    return bool(_VRF.search(text or ""))


def says_missing(text: str) -> bool:
    return bool(_MISSING.search(_NOT_MISSING.sub(" ", text or "")))


# The log as the place the message was read ("AKO 로그에 VrfContext not found 가 나와"), not a request to show logs.
_LOG_SAYS = re.compile(r"로그\s*(?:에서|에는|에|(?:를|을)?\s*(?:보면|보니|봤더니))|\blogs?\s+(?:say|show|ha[sv]e?)s?\b", re.I)


# The VRF as the reason for another question: "VRF 없어서 web-vs 점검", "VrfContext not found 라서 Avi 상태 요약". Only a
# connective counts -- "VRF 컨텍스트 왜 없어?" ends there and asks about the VRF (#1072 review P2-1).
_BECAUSE = re.compile(r"없(?:어서|으니|으니까|는데|길래|다는데|다고\s*해서)|빠진\s*(?:후|뒤)|missing\s*,|안\s*(?:만들어져|생겨|생성돼|생성되어)서|빠져서|누락\s*(?:돼서|되어서|으로|뒤|후)|"
                      r"때문에|(?:not\s*found|missing)\s*(?:로|라서|인데|여서|이라)|뜨는데|뜨길래", re.I)


def after_the_reason(text: str) -> str:
    """What follows "VRF … 없어서": the question the sentence goes on to ask ("" when the VRF is no reason clause)."""
    text = text or ""
    w = _VRF.search(text)
    m = _BECAUSE.search(text, w.end()) if w else None
    return text[m.end():] if m else ""


# Whose reason the clause is. after_the_reason() finds the first connective anywhere after the VRF word, which is right for
# what is asked after it ("VRF 말고 다른 이유 때문에 Avi 상태 요약" still asks for the summary), but the chip then offered the VRF
# table to a sentence that had just set the VRF aside (#1072 follow-up). The clause is taken as the VRF's unless the
# words between say otherwise: a clause that ends there or turns away from the VRF, another object, "다른 이유". A list of
# the words a VRF's trouble may be said with was the first try and lost real ones -- "VRF 설정 때문에", "VRF 가 삭제됐기
# 때문에" (#1153 QA P3-6); a chip too many is the lesser miss.
_CLAUSE_BREAK = re.compile(r"[;.!?]\s|는데|인데|은데|던데|지만|말고|아니라|아니고|아닌|빼고|제외|대신|외에|이외|상관\s*없이|무관하게|"
                           r"다른\s*(?:이유|원인|문제|것|거|일)|(?<=[가-힣][가-힣])(?:고(?!\s*있)|니까|니|면|며)\s", re.I)
# Another object of Avi's or beside it. Not where the VRF is missing from ("VRF 가 SE 에 안 생겨서").
_OTHER_OBJECT = re.compile(r"(?:인증서|certificates?|(?<![a-z])(?:certs?|ssl|tls|waf|gslb|vip|dns|ipam|se|vs|pools?|members?|servers?|licenses?|controllers?)(?![a-z])|"
                           r"(?<![가-힣])풀(?![가-힣]{2})|멤버|백엔드|서버|서비스\s*엔진|service\s*engines?|가상\s*서비스|버추얼\s*서비스|virtual\s*services?|"
                           r"헬스\s*모니터|health\s*monitors?|라이[선센]스|컨트롤러|방화벽)(?!\s*(?:쪽)?에(?:서|는|서는)?(?![가-힣]))", re.I)
# "VRF 를 바꿨는데 그 때문에": the clause that ended is the reason, said again.
_THAT = re.compile(r"(?<![가-힣])(?:그|이|그것|이것|그거|이거)\s*$")


def the_vrf_is_the_reason(text: str) -> bool:
    """after_the_reason()'s clause, and nothing in it says that the reason is not the VRF."""
    text = text or ""
    w = _VRF.search(text)
    m = _BECAUSE.search(text, w.end()) if w else None
    if not m:
        return False
    for v in _VRF.finditer(text, w.end(), m.start()):      # the VRF word nearest the connective ("VRF 는 정상인데 VRF 가 …")
        w = v
    gap = text[w.end():m.start()]
    if _OTHER_OBJECT.search(gap):
        return False
    return not _CLAUSE_BREAK.search(gap) or bool(_THAT.search(gap))


CHIP = "Avi VRF 컨텍스트 보여줘"


def chip_for(text: str) -> bool:
    """A sentence about another object that also says VRF and something missing ("VrfContext 없어서 VS VIP 가 할당 안 돼")
    keeps that object's answer and gets this table offered as the next question. Three review rounds tried to tell
    from the words which of the two is missing; each try took questions from the VS table (#1071 r1 P2, r2 P2-A,
    r3 P2-A), so the sentence is not read further than that."""
    text = text or ""
    if _NSX_VRF.search(text) and not _AVI_SAID.search(text):
        return False                      # NSX's own VRF ("NSX VRF 게이트웨이 없어"): this table is not its next step
    # The reason clause is read as takes() reads it: a sentence that after_the_reason() sends to the summary or a check
    # carries the chip too, when that reason is the VRF. _BECAUSE and _MISSING are two lists ("때문에", "안 생겨서" are only in the first), and
    # "VRF 때문에 Avi 상태 요약해줘" lost the VRF table and got no chip in its place (#1072 review r9 P3-2).
    # #1072 follow-up: the clause must give the VRF as the reason -- "VRF 말고 다른 이유 때문에 Avi 상태 요약" and "VRF 는
    # 정상인데 인증서 때문에 Avi 요약해줘" keep their answer and are offered no VRF table (the_vrf_is_the_reason).
    return bool(_VRF.search(text)) and (says_missing(text) or the_vrf_is_the_reason(text))


def takes(text: str, kind: str, others: Tuple["re.Pattern[str]", ...] = (), has_address: bool = False,
          out_of_scope=None, other_answer: bool = False) -> bool:
    """Whether this table is the answer. Not when the sentence is about another object (`others`: the service's pool and
    engine words; a VS word; an address, which is a VIP or a server to check) or about NSX's own VRFs.

    A sentence the service calls out of scope stays so ("VRF 설정 방법", "VRF 생긴 이후 트래픽") -- the table would let
    the agent invent the how-to or the metric (#1071 review P2, twice). The one way out: the out-of-scope word was only
    the "만들어" / "생성" of a missing-context, was-it-made or make-one phrase. `out_of_scope` is the service's own test;
    it is asked again with those phrases taken out, so every other out-of-scope word still decides."""
    text = text or ""
    if not asks(text) or kind == "alert" or has_address or other_answer:
        # other_answer: the service's summary or check is asked by its own words after the VRF as a reason ("VRF 없어서
        # web-vs 점검" names a service to check; the name is no VS word) -- #1071 review r4 P3-2, #1072 review P2-1.
        return False
    rest = _VPC_PATH.sub(" ", text)       # a project or VPC may be named "vs" or "gateway": the path is no word
    if _VS_WORD.search(rest) or any(rx.search(rest) for rx in others):
        return False
    if _NSX_VRF.search(rest) and not _AVI_SAID.search(rest):
        return False
    if kind == "out_of_scope":
        if _HOW_TO.search(rest) or not (says_missing(text) or _VPC_PATH.search(text) or _WAS_MADE.search(text)
                                        or _WRITE.search(text)):
            return False
        bare = rest
        for rx in (_LOG_SAYS, _MISSING, _WAS_MADE, _WRITE):
            bare = rx.sub(" ", bare)
        return not (out_of_scope(bare) if out_of_scope else False)
    return True


def _ref_name(ref: Any) -> str:
    if not isinstance(ref, str) or not ref:
        return "-"
    return ref.split("#", 1)[1] if "#" in ref else ref.rstrip("/").rsplit("/", 1)[-1]


def _attrs(item: Dict[str, Any]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for a in item.get("attrs") or []:
        if isinstance(a, dict) and a.get("key"):
            out[str(a["key"]).lower()] = str(a.get("value") or "")
    return out


def row(item: Dict[str, Any]) -> Dict[str, Any]:
    attrs = _attrs(item)
    return {"name": item.get("name") or "-", "tenant": _ref_name(item.get("tenant_ref")),
            "cloud": _ref_name(item.get("cloud_ref")), "vpc": attrs.get("tier1path") or "-",
            # Avi's NSX import marks its own with a `createdby` attribute; VrfContext.created_by is the API's field.
            "by": attrs.get("createdby") or item.get("created_by") or "-"}


async def _read_all(svc) -> Tuple[List[Dict[str, Any]], int, str]:
    """Every tenant's contexts ("*"); a role that may not read across tenants gets its own tenant's, and that is said."""
    params = {"include_name": "true", "page_size": 200, "fields": "name,tenant_ref,cloud_ref,attrs,created_by"}
    try:
        items, count = await svc._read(PATH, params, tenant="*")
        return items, count, "모든 테넌트"
    except AviError as e:
        if e.status not in (401, 403):
            raise
    items, count = await svc._read(PATH, params)
    return items, count, f"테넌트 {svc.config.tenant} 만 — 이 계정은 다른 테넌트를 읽지 못함"


async def answer(svc, request: str, name: str = "") -> Dict[str, Any]:
    text = request or ""
    try:
        items, count, scope = await _read_all(svc)
    except AviError as e:
        return svc.failed_text(svc.why(e, PATH), PATH)
    partial = len(items) < count
    rows = [row(i) for i in items]
    with_vpc = sum(1 for r in rows if is_vpc(r["vpc"]))
    other_paths = sum(1 for r in rows if r["vpc"] != "-" and not is_vpc(r["vpc"]))
    # Over a partial read the numbers count what was read, and say so (#1071 review P3).
    head = (f"Avi VRF 컨텍스트 {count}개 — {'읽은 ' + str(len(items)) + '개 중 ' if partial else ''}"
            f"VPC 경로(tier1path)가 있는 것 {with_vpc}개"
            + (f" · Tier-1 등 다른 NSX 경로 {other_paths}개" if other_paths else "") + f" ({scope})")
    if partial:
        head += f"\n\n주의: 전체 {count}개 중 {len(items)}개만 읽었습니다 — 나머지는 판단하지 않았습니다."
    notes: List[str] = []
    # Every path in the sentence gets its own line -- the first alone was answered and a second dropped in silence
    # (A's review of #1071, P3-1). A plain Tier-1's path is asked the same way.
    # In the sentence's order: "the first four" must be the first four written (QA r4 P3-2).
    asked_paths = list(dict.fromkeys(m.group(0).rstrip("/") for m in sorted(
        (m for rx in (_VPC_PATH, _T1_PATH) for m in rx.finditer(text)), key=lambda m: m.start())))
    wanted: Optional[str] = asked_paths[0] if asked_paths else None
    hit: List[Dict[str, Any]] = []
    missing_one = False
    for path in asked_paths[:4]:
        found = [r for r in rows if r["vpc"].rstrip("/") == path]
        hit += found
        if len(found) == 1:
            verdict = f"`{path}` 의 VrfContext 는 있습니다: {found[0]['name']} (테넌트 {found[0]['tenant']})."
        elif found:
            # Two for one VPC is itself what to look at -- one of them was likely made by hand (#1071 review P3).
            verdict = (f"`{path}` 의 VrfContext 가 {len(found)}개 있습니다 — 하나여야 합니다: "
                       + ", ".join(f"{r['name']} (테넌트 {r['tenant']})" for r in found[:5]) + ".")
        elif partial or "만" in scope:
            missing_one = missing_one or is_vpc(path)
            verdict = f"`{path}` 의 VrfContext 를 읽은 범위에서 찾지 못했습니다 — 읽지 못한 것이 있어 없다고 단정하지 않습니다."
        else:
            # The guide below is about a VPC's context (how the NSX import makes one): a plain Tier-1's missing
            # context gets its verdict and no guide that is not its own (QA r4 P3-3).
            missing_one = missing_one or is_vpc(path)
            # "*" may answer a limited role with its own tenants only; what was readable is all this can speak for.
            verdict = f"`{path}` 를 tier1path 로 가진 VrfContext 가 Avi 에 없습니다 (이 계정이 읽을 수 있는 테넌트 기준)."
        head += "\n\n" + verdict
    if len(asked_paths) > 4:
        head += f"\n\n(경로 {len(asked_paths)}개 중 앞의 4개만 판정했습니다.)"
    key = (name or "").strip().lower()
    if key:
        rows = [r for r in rows if any(key in str(r[k]).lower() for k in ("name", "tenant", "cloud", "vpc"))]
        notes.append(f"'{name[:60]}' 가 이름·테넌트·클라우드·경로에 든 것만")
    elif not wanted and _VPC_ONLY.search(_VRF.sub(" ", text)):
        rows = [r for r in rows if is_vpc(r["vpc"])]
        notes.append("VPC 경로가 있는 것만")
    if notes:
        head += f"\n\n({', '.join(notes)})"
    if _T1_ONLY.search(text) and not asked_paths and not key:     # a name was applied, and says so
        head += "\n\n" + T1_NOT_APPLIED
    # VPC contexts first: they are what the question is about; then by tenant and name so the table is stable.
    # The rows of an asked path lead: over 30 contexts the verdict named one the cut table did not show (P3-2).
    asked_set = set(asked_paths)
    rows.sort(key=lambda r: (r["vpc"].rstrip("/") not in asked_set, r["vpc"] == "-", r["tenant"], r["name"]))
    tail: List[str] = []
    if _WRITE.search(text) and not _HOW_TO.search(text):
        tail.append(READ_ONLY)
    # The symptom words bring the guide too -- but not over a path that is a plain Tier-1's alone: the guide is a
    # VPC's ("VrfContext not found for /infra/tier-1s/zz 왜 그래?" got it; same review, P3-2).
    only_t1 = bool(asked_paths) and not any(is_vpc(p) for p in asked_paths)
    if missing_one or (says_missing(text) and not only_t1):
        tail.append(GUIDE)
    reply, shown = _fit(svc, head, rows, tail)
    svc.last_rows = rows[:shown]
    out = {"reply": reply, "kind": "vrf", "count": count, "read": len(items), "shown": shown, "vpc_contexts": with_vpc,
           "source": "avi", "next": ["Avi 가상 서비스 목록 보여줘", "Avi 서비스 엔진 상태 보여줘", "Avi 알림 보여줘"],
           "used": {"path": PATH, "version": svc.client.version or "", "tenant": scope}}
    if partial:
        out["partial"] = True
    return out


def _fit(svc, head: str, rows: List[Dict[str, Any]], tail: List[str]) -> Tuple[str, int]:
    """The largest table that fits the cap with the notes kept: the guide is why a "not found" question was asked,
    and a cut text would drop it first."""
    from .service import ENVELOPE, _table
    cap = svc.config.max_response_chars - ENVELOPE
    n = min(len(rows), svc.config.max_rows)
    while True:
        text = head
        if rows:
            text += "\n\n" + _table(rows[:n], COLS)
            if len(rows) > n:
                text += f"\n\n…외 {len(rows) - n}개는 줄였습니다. 이름(name)으로 좁혀 물어보세요."
        else:
            text += "\n\n조건에 맞는 VRF 컨텍스트가 없습니다."
        for t in tail:
            text += "\n\n" + t
        if len(text) <= cap or n <= 1:
            return text, n
        n -= 1
