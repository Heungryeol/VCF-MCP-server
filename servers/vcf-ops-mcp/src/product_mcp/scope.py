"""순위 질문의 범위: "ks-mgmt-cl01 에서 작동중인 VM 중 … top 5" (2026-10-21 관리자 요청, B 리뷰 필요).

왜 따로 두나: 159 bvx-merged 에서 이 질문이 "VM CPU 사용률 현재(current) 상위 5개 -- 대상 VM 66개(전체 78개 중
…)" 로 나갔다. 클러스터 이름과 "작동중인" 을 버리고 Operations 의 VM 전부로 순위를 매긴 것이다 -- 클러스터가
하나뿐인 랩에서는 숫자가 우연히 맞아도, 클러스터가 여럿이면 다른 클러스터의 VM 이 답에 섞인다. 조용히 틀린
표다(CLAUDE.md 1번).

- 범위: 문장에 이름처럼 생긴 낱말이 있고 그것이 클러스터·호스트 이름이면 그 안의 객체만. Operations 관계에서
  VM 은 호스트의 자식이고 호스트는 클러스터의 자식이다(capacity._vms_of 와 같은 길, 관계 조회는
  ToolService._relationship 하나). 없어진 객체(NOT_EXISTING)는 세지 않는다.
- 이름 뒤에 "에서/의/안/내/소속" 이 붙었는데(범위를 말한 것) 클러스터·호스트에서 못 찾으면 전체 순위로
  바꾸지 않고 그렇다고 답한다. 조사 없이 지나가는 이름(NSX-T 같은 낱말)은 범위로 보지 않는다.
- 켜진 VM: "작동중/켜진/running" 이면 summary|runtime|powerState 가 "Powered On" 인 VM 만(HA 질문의 슬롯
  계산과 같은 속성). 전원 상태를 하나도 못 읽으면 조건을 적용하지 못했다고 첫 줄에 적는다.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, Optional, Tuple

# 이름 안에는 한글이 없다. \w 를 쓰면 "ks-mgmt-cl01은" 이 한 낱말로 읽혀 범위가 조용히 빠졌다(QA #41 MED5) --
# 경계도 영문·숫자·_.- 로만 본다(한글 조사가 바로 붙어도 이름은 이름).
_C = r"A-Za-z0-9_.\-"
_NAME = rf"[A-Za-z0-9][{_C}]*[A-Za-z0-9]"
# 영어 datastore 는 띄어 쓸 때만 종류 낱말이다 -- "vsanDatastore"(vSAN 기본 데이터스토어 이름)가 vsan + Datastore 로
# 갈려 종류가 VM 으로 바뀌었다(독립 QA 10-25).
_KIND_WORD = r"(?:\s*(?:클러스터|호스트|데이터\s*스토어|cluster|host|esxi)|\s+datastore)?"
# 범위를 말하는 조사. "ks-mgmt-cl01 에서", "ks-mgmt-cl01 클러스터의", "esx08 호스트 안의", "esx08에 올라가 있는",
# "in ks-mgmt-cl01".
_SCOPED = re.compile(rf"(?<![{_C}])({_NAME}){_KIND_WORD}\s*(?:에서|의|안|내|에|소속|위)"
                     rf"|(?<![a-z])(?:in|on|within)\s+({_NAME})(?![{_C}])", re.I)
_LOOSE = re.compile(rf"(?<![{_C}])({_NAME})(?![{_C}])")
# 이름 뒤의 종류 낱말(조사 없이): "ks-mgmt-cl01 클러스터 VM …", "esx08호스트 VM …" (QA #41 MED6).
_NAME_KIND = re.compile(rf"(?<![{_C}])({_NAME})(?:\s*(?:클러스터|호스트|데이터\s*스토어|cluster|host)|\s+datastore)(?:의|에서|에|안|내)?",
                        re.I)
# "ks-mgmt-cl01 제외하고/빼고/말고", "except ks-mgmt-cl01" -- 범위의 반대다. 그 안으로 좁히면 거꾸로 답한다(QA #41 MED4).
_EXCLUDE = re.compile(rf"(?<![{_C}])({_NAME}){_KIND_WORD}\s*(?:을|를|은|는|만)?\s*(?:제외|빼고|뺀|말고|외에|외의|빼면)"
                      rf"|(?<![a-z])(?:except|excluding|other than|besides)\s+({_NAME})", re.I)
# 이름이 아닌 낱말: 순위·단위·기간·크기·제품 이름. "24h의 VM", "16GB의 VM" 이 "'24h' 0 match" 로 거절됐다(QA #41 MED4).
_NOT_NAME = re.compile(r"^(?:top|bottom|상위|하위)?\d*$|^(?:top|bottom)\d+$|^p\d+$|^vm\d*$|^vms$|^cpu$|^esxi$"
                       r"|^nsx(?:-t)?$|^vsan$|^vcf\d*$|^\d+(?:\.\d+)*$|^\d[\d\-]*$"
                       r"|^\d+(?:\.\d+)?(?:h|hr|hrs|hour|hours|d|day|days|w|wk|week|weeks|m|mo|min|mins|month|months|y|yr|year|years)$"
                       r"|^\d+(?:\.\d+)?(?:kb|mb|gb|tb|pb|kib|mib|gib|tib|mhz|ghz|ms|us|ns|kbps|mbps|gbps|iops|vcpu|cpu|core|cores)$"
                       # GPU 모델(A100·H100·L40S·L4·T4), 버전(8.0U3), 분기(Q3): "A100 의 GPU 사용률 상위 호스트" 가
                       # "'A100' 이름의 클러스터·호스트 0개" 로 거절됐다(A 리뷰 #41).
                       r"|^[ahlbt]\d{2,3}s?$|^[lt]4$|^\d+(?:\.\d+)+(?:u\d+[a-z]?)?$|^q[1-4]$",
                       re.I)
POWERED_ON = re.compile(r"작동\s*중|동작\s*중|가동\s*중|구동\s*중|실행\s*중|켜진|켜져|켜 진|전원\s*(?:이\s*)?(?:켜|on)"
                        r"|powered[\s_-]*on|(?<![a-z])running(?![a-z])", re.I)
_POWER_KEY = "summary|runtime|powerState"


# 클러스터·호스트 이름 모양: 하이픈·점이 든 5자 이상(ks-dev-cl99, esx08.lab) 또는 영문 2자 이상 + 숫자 2자리 이상(esx08).
_HOSTLIKE = re.compile(r"^(?=.{5,})[A-Za-z][A-Za-z0-9]*(?:[-.][A-Za-z0-9]+)+$|^[A-Za-z]{2,}\d{2,}$")


def _named(text: str) -> bool:
    return bool(re.search(r"[A-Za-z]", text)) and bool(re.search(r"[\d.\-_]", text)) and not _NOT_NAME.match(text)


def candidates(request: str) -> Tuple[list, list]:
    """(조사가 붙은 이름, 그 밖의 이름처럼 생긴 낱말)."""
    strong = [m.group(1) or m.group(2) for m in _SCOPED.finditer(request)]
    strong = [t for t in strong if t and _named(t)]
    loose = [t for t in _LOOSE.findall(request) if _named(t) and t not in strong]
    return strong, loose


def excluded(request: str) -> list:
    """"X 제외하고/빼고/말고" 로 뺀 이름들."""
    return [m.group(1) or m.group(2) for m in _EXCLUDE.finditer(request) if _named(m.group(1) or m.group(2) or "")]


# "<이름> (데이터스토어) 에서/안에서/의 … 개체/것" -- 종류 낱말 없이 그 안의 것을 묻는 문장. 이름 뒤에 안을 말하는 조사
# (에서·안에서·내에서·안·내·의, "에서는" 도)가 있고, 순위 대상이 "개체·객체·것·무엇·뭐·object" 다. 종류 낱말은 있어도
# 없어도 된다("esx09-datastore-bay8 에서 …", QA 10-29 중간) -- 그래서 이름이 정말 데이터스토어인지는 resolve() 가
# 목록에서 확인한 뒤에만 쓴다(vsanDatastore 처럼 범위를 못 잡는 이름이 범위 없는 전체 VM 순위로 새지 않게).
# "<name> (datastore) in/of … object": the ranked thing is nameless; used only once resolve() found the name as a datastore.
# 이름은 호출 때 끼운다(아래 _asks_inside_datastore). 한 정규식을 finditer 로 돌리면 앞의 "VCF Operations 에서 …" 가
# 뒤의 데이터스토어 이름까지 삼켜 못 찾았다(2차 QA 10-29). "것 같아/것 아니야/무엇보다" 의 "것·무엇" 은 순위 대상이
# 아니다 -- "사용률이 얼마나 되는 것 같아?" 가 VM 순위로 바뀌었다(2차 QA, 회귀).
# "것·무엇·뭐" 는 너무 흔한 낱말이라 제외 목록으로는 못 막는다("80% 넘는 것 맞아?", "것 아닌가?", "뭐라도 알려줘" --
# 3차 QA 10-29): 최상급 단서(가장·제일·top N·상위)가 그 낱말과 열 낱말 안에 붙어 있을 때만 순위 대상이다
# ("가장 큰 것은?", "가장 많은 공간을 스냅샷까지 포함해서 실제로 차지하고 있는 것은?", "무엇이 가장 …"). "최대·최고" 는
# 피크 질문 낱말(_PEAK_WORDS)이라 단서가 아니고, "높은·큰" 도 아니며, "가장 최근/최신/마지막/처음" 은 순위가 아니라
# 시점이다("가장 최근 사용률이 뭐야?" -- 5차 QA; "가장 빨리 커지는 것", "제일 먼저 정리할 것" 은 순위라 둔다 -- 6차 QA). 뒤에 "맞아/언제/때" 가 오면 데이터스토어 자신의 질문("사용률이 가장
# 높은 것 맞아?", "가장 높았던 것은 언제야?" -- 4차 QA). "개체·객체·object" 는 조건 없이 그 안의 것이다("prod-db 가 가장
# 큰 개체 맞아?" 는 VM 순위로 답해야 맞다/아니다를 읽는다 -- 5차 QA). 한계: "prod-db 가 가장 큰 것 맞아?" 는 "것 맞아"
# 라 데이터스토어 자신으로 읽힌다 -- "개체" 로 물으면 된다.
# "개체/객체/object" always mean the things inside. "것/무엇/뭐" count only next to a superlative cue (가장, 제일, top N,
# 상위; not 최대/최고 = peak words, not 가장 최근 = latest) within ten words, and not when followed by 같아/아니/맞아/언제/때.
_RANK_CUE = r"(?:(?:가장|제일)(?!\s*(?:최근|최신|마지막|처음))|(?<![a-z])top\s*\d*|상위)"
_NOT_OBJ = r"(?!(?:\S{{0,2}}\s*)?(?:같|아니|아닌|아닐|아냐|보다|처럼|맞|언제|때))"
_GENERIC_IN_DS = (r"(?<![{c}]){name}\s*(?:데이터\s*스토어|datastore)?\s*(?:안에서|내에서|에서|안에|내에|안의|내의|안|내|의)(?:는|도)?\s"
                  r"(?:.*?(?:개체|객체|object)"
                  + r"|.*?" + _RANK_CUE + r"\s*(?:\S+\s+){{0,10}}?(?:것|무엇|뭐)" + _NOT_OBJ
                  + r"|.*?(?:것|무엇|뭐)" + _NOT_OBJ + r"\S{{0,2}}\s+" + _RANK_CUE + r")")


def _asks_inside_datastore(request: str, found) -> bool:
    """문장이 found 의 데이터스토어 하나를 "<이름> 에서 … 개체" 로 묻는가."""
    for w in found:
        if w["what"] != "Datastore":
            continue
        rx = _GENERIC_IN_DS.format(c=_C, name=re.escape(w["label"]))
        if re.search(rx, request, re.I | re.S):
            return True
    return False


def ranked_kind(svc, request: str, kind: str) -> str:
    """순위를 매길 종류. "esx09 호스트의 VM 중 …" 은 앞의 "호스트" 가 먼저 잡혀 호스트 순위로 갔다 -- 범위를 말한
    구절("esx09 호스트의", 조사 없는 "ks-mgmt-cl01 클러스터")을 지우고 다시 읽는다. 지운 문장에서 종류를 못 읽으면
    처음 것 그대로. 모델이 kind=Datastore 로 보낸 "<데이터스토어> 에서 … 개체" 는 resolve() 가 바꾼다."""
    rest = _NAME_KIND.sub(" ", _SCOPED.sub(" ", request))
    if rest == request:
        return kind
    return svc._detect_resource_kind(rest) or kind


def asks_powered_on(request: str) -> bool:
    return bool(POWERED_ON.search(request))


# 이름 조건: "이름에 db 가 들어가는 VM", "db 로 시작하는 VM 목록", "web 으로 끝나는", "이름이 ks-ops 인". 걸러 달라는
# 말이 답 어디에도 반영·언급되지 않아 전체 순위·전체 목록이 그 조건의 답처럼 나갔다(#390, 158·159 11-09, 규칙 1).
# A name condition ("name contains db", "starts with db"): it was silently dropped and the whole ranking or list went
# out as if it were the answer (#390, rule 1).
_NAME_COND = re.compile(
    rf"이름에\s*['\"]?([{_C}]+)['\"]?\s*(?:가|이)?\s*(?:들어가|들어간|포함|붙은|있는|든)"
    rf"|['\"]?([{_C}]+)['\"]?\s*(?:로|으로)\s*시작(?:하는|되는)"
    rf"|['\"]?([{_C}]+)['\"]?\s*(?:로|으로)\s*끝나는"
    rf"|이름이\s*['\"]?([{_C}]+)['\"]?\s*(?:인|이란|라는|짜리)"
    rf"|name\s+(?:contains?|containing|includes?|with)\s+['\"]?([{_C}]+)['\"]?"
    rf"|(?:starting|starts|begins?|beginning)\s+with\s+['\"]?([{_C}]+)['\"]?"
    rf"|(?:ending|ends)\s+with\s+['\"]?([{_C}]+)['\"]?", re.I)
_COND_MODES = ("contains", "prefix", "suffix", "exact", "contains", "prefix", "suffix")


def name_filter(request: str) -> Optional[Tuple[str, str]]:
    """(조건, 낱말) 또는 None. / (mode, token) or None."""
    m = _NAME_COND.search(request or "")
    if not m:
        return None
    for i, tok in enumerate(m.groups()):
        if tok:
            return _COND_MODES[i], tok
    return None


def filter_names(id_to_name: Dict[str, str], cond: Tuple[str, str]) -> Dict[str, str]:
    mode, tok = cond
    low = tok.lower()

    def ok(nm: str) -> bool:
        n = str(nm).lower()
        return (n.startswith(low) if mode == "prefix" else n.endswith(low) if mode == "suffix"
                else n == low if mode == "exact" else low in n)
    return {rid: nm for rid, nm in id_to_name.items() if ok(nm)}


def filter_label(cond: Tuple[str, str]) -> str:
    mode, tok = cond
    return {"prefix": f"이름이 '{tok}' 로 시작(name starts with)", "suffix": f"이름이 '{tok}' 로 끝남(name ends with)",
            "exact": f"이름이 '{tok}'(name is)"}.get(mode, f"이름에 '{tok}' 포함(name contains)")


PAGE = 500          # 한 쪽에 받는 객체 수. 1,000 개짜리 쪽은 응답 크기(500,000자)에 잘릴 수 있다.
MAX_PAGES = 20      # 10,000 개까지. 그 이상은 "몇 개까지만 읽음" 으로 적는다.


async def list_kind(svc, kind: str, cache: Optional[dict] = None) -> Tuple[list, str, bool]:
    """(종류의 객체 레코드 전부, 실패 이유, 끝까지 못 읽었는지). 쪽을 넘겨 읽는다.

    limit=200 으로 한 번만 읽던 순위 경로는 VM 606개 랩에서 "있는 199개" 를 전체처럼 적었다(QA #41) --
    쪽을 넘기고, 다 못 읽었으면 그렇다고 돌려준다. 쪽 번호를 무시하는 서버(같은 쪽이 다시 오면)에서는 멈춘다."""
    # 한 질문 안에서 같은 종류 목록은 한 번만 읽는다(A 리뷰 #41: 범위 확인과 순위가 VM 목록을 두 번 읽었다).
    if cache is not None and kind in cache:
        return cache[kind]
    got = await _list_kind(svc, kind)
    if cache is not None:
        cache[kind] = got
    return got


async def _list_kind(svc, kind: str) -> Tuple[list, str, bool]:
    from .tools import _as_records
    rows, seen = [], set()
    op = svc.index.get("getResources")
    paged = op is not None and {"page", "pageSize"} <= {p["name"] for p in op.query_params()}
    for page in range(MAX_PAGES if paged else 1):
        # 쪽 인자가 없는 스펙(시험용 축소 스펙)에는 쪽 없이 한 번.
        query = dict({"resourceKind": kind}, **({"page": page, "pageSize": PAGE} if paged else {}))
        out = await svc.invoke_api("getResources", query=query, limit=0, budget=2_000_000)
        why = svc._read_failed(out)
        if why:
            return rows, why, bool(rows)
        got = _as_records(out.get("data"))
        new = [r for r in got if (r.get("id") or r.get("identifier")) not in seen]
        seen.update(r.get("id") or r.get("identifier") for r in new)
        rows += new
        if out.get("truncated"):
            return rows, "", True
        if not paged or len(got) < PAGE or not new:
            return rows, "", False
    return rows, "", True


async def _existing(svc, kind: str, cache: Optional[dict] = None) -> Tuple[Dict[str, str], str]:
    """(지금 있는 객체 id -> 이름, 실패 이유). 실패를 빈 목록으로 돌리면 "0 match" 로 읽혔다(QA #41 MED2)."""
    rows, why, _ = await list_kind(svc, kind, cache)
    if why and not rows:
        return {}, why
    return ({(r.get("id") or r.get("identifier")): str(r.get("name") or "")
             for r in rows
             if (r.get("id") or r.get("identifier")) and str(r.get("state") or "").upper() != "NOT_EXISTING"}, why)


def _match(objs: Dict[str, str], token: str) -> Dict[str, str]:
    t = token.lower()
    # 호스트는 짧은 이름으로 부른다("esx08" -> esx08.rainbow.lab). 앞부분 일치는 클러스터 이름이 데이터스토어
    # 이름의 앞부분인 랩(ks-mgmt-cl01 / ks-mgmt-cl01-ds-vsan01)에서 틀리므로 점 앞까지만.
    return {rid: nm for rid, nm in objs.items() if nm.lower() == t or nm.lower().split(".")[0] == t}


def _named_in(objs: Dict[str, str], tokens) -> bool:
    return any(_match(objs, t) for t in tokens)


async def find_all(svc, token_list, cache: Optional[dict] = None) -> Dict[str, Any]:
    """낱말들 중 클러스터·호스트 이름인 것 전부.

    {"found": [{"label", "what", "rid"}, …], "why": 목록 읽기 실패 이유, "ambiguous": [(낱말, 이름들)]}.
    "ks-mgmt-cl01 과 ks-prod-cl02 의 VM" 에서 첫 이름만 쓰고 둘째를 조용히 버렸다(QA #41 MED4) -- 다 모은다.
    짧은 호스트 이름이 둘 이상에 맞으면(같은 esx08 이 다른 도메인에) 고르지 않고 모호하다고 돌려준다."""
    res: Dict[str, Any] = {"found": [], "why": "", "ambiguous": [], "partial": ""}
    if not token_list:
        return res
    clusters, why = await _existing(svc, "ClusterComputeResource", cache)
    if why and not clusters:
        res["why"] = why
        return res
    # 앞 쪽만 읽고 실패했으면 못 찾은 이름을 "없다" 고 말할 수 없다(QA2 #41).
    res["partial"] = why
    hosts = None
    dstores = None
    seen = set()
    for tok in token_list:
        hit = _match(clusters, tok)
        if len(hit) > 1:
            # 같은 이름의 클러스터가 둘(다른 vCenter)이면 하나를 고르지 않는다(A 리뷰 #41).
            res["ambiguous"].append((tok, sorted(hit.values()), "클러스터"))
            continue
        if hit:
            rid, nm = next(iter(hit.items()))
            if rid not in seen:
                seen.add(rid)
                res["found"].append({"label": nm, "what": "ClusterComputeResource", "rid": rid})
            continue
        if hosts is None:
            hosts, why = await _existing(svc, "HostSystem", cache)
            if why and not hosts:
                res["why"] = why
                return res
            res["partial"] = res["partial"] or why
        hit = _match(hosts, tok)
        if len(hit) == 1:
            rid, nm = next(iter(hit.items()))
            if rid not in seen:
                seen.add(rid)
                res["found"].append({"label": nm, "what": "HostSystem", "rid": rid})
            continue
        elif len(hit) > 1:
            res["ambiguous"].append((tok, sorted(hit.values()), "호스트"))
            continue
        # 데이터스토어도 VM 의 범위다. "ks-mgmt-cl01-ds-vsan01 데이터스토어에서 가장 많은 용량을 차지하고 있는 VM" 이
        # "범위를 찾지 못해 전체 VM … 상위 5개" 로 나갔다(159 Open WebUI 2026-10-23 14:21). 이름이 정확히 같을 때만 --
        # 데이터스토어 이름은 클러스터 이름으로 시작한다(ks-mgmt-cl01 / ks-mgmt-cl01-ds-vsan01).
        if dstores is None:
            dstores, why = await _existing(svc, "Datastore", cache)
            # 못 읽은 목록을 "없다" 로 말하지 않는다(QA #41 MED2 와 같은 이유) -- 확인하지 못한 것으로 넘긴다.
            res["partial"] = res["partial"] or why
            if why and not dstores:
                continue
        hit = {rid: nm for rid, nm in dstores.items() if nm.lower() == tok.lower()}
        if len(hit) == 1:
            rid, nm = next(iter(hit.items()))
            if rid not in seen:
                seen.add(rid)
                res["found"].append({"label": nm, "what": "Datastore", "rid": rid})
        elif len(hit) > 1:
            res["ambiguous"].append((tok, sorted(hit.values()), "데이터스토어"))
    return res


async def find(svc, token_list) -> Optional[Dict[str, Any]]:
    """낱말들 중 클러스터 또는 호스트 이름인 첫 것. 없거나 목록을 못 읽으면 None."""
    got = await find_all(svc, token_list)
    return got["found"][0] if got["found"] else None


async def _children(svc, rid, kind: str, rel: str = "children") -> Tuple[Dict[str, str], int, str]:
    """(지금 있는 자식 id -> 이름, 없어진 자식 수, 실패 이유). 데이터스토어의 VM 은 자식이 아니라 부모라
    rel="parents" 로 읽는다(.158 ops-probe 2026-10-23: 데이터스토어의 children 은 비었고 parents 에 VM)."""
    from .tools import _as_records
    out = await svc._relationship(rid, rel)
    why = svc._read_failed(out)
    if why:
        return {}, 0, why
    kids, gone = {}, 0
    for r in _as_records(out.get("data")):
        cid = r.get("id") or r.get("identifier")
        if r.get("kind") != kind or not cid:
            continue
        if str(r.get("state") or "").upper() == "NOT_EXISTING":
            gone += 1
        else:
            kids[cid] = str(r.get("name") or cid)
    return kids, gone, ""


async def members(svc, where: Dict[str, Any], kind: str) -> Dict[str, Any]:
    """범위 안의 kind 객체: {"label", "members": id -> 이름, "gone": n} 또는 {"error": 답}."""
    label = where["label"]
    if kind == "HostSystem" and where["what"] == "ClusterComputeResource":
        hosts, gone, why = await _children(svc, where["rid"], "HostSystem")
        if why:
            return {"error": _failed(svc, label, why)}
        return {"label": label, "members": hosts, "gone": gone}
    if kind == "VirtualMachine" and where["what"] == "Datastore":
        vms, gone, why = await _children(svc, where["rid"], "VirtualMachine", rel="parents")
        if why:
            return {"error": _failed(svc, label, why)}
        return {"label": label, "members": vms, "gone": gone, "datastore": True}
    if kind == "VirtualMachine":
        if where["what"] == "ClusterComputeResource":
            hosts, _, why = await _children(svc, where["rid"], "HostSystem")
            if why:
                return {"error": _failed(svc, label, why)}
        else:
            hosts = {where["rid"]: label}
        vms, gone = {}, 0
        # 호스트마다 차례로 읽으면 16대 클러스터에 관계 조회 16번이 줄줄이 걸렸다(A 리뷰 #41) -- 함께 보낸다.
        for kids, g, why in await asyncio.gather(*(_children(svc, hid, "VirtualMachine") for hid in hosts)):
            if why:
                return {"error": _failed(svc, label, why)}
            vms.update(kids)
            gone += g
        return {"label": label, "members": vms, "gone": gone}
    what = {"ClusterComputeResource": "클러스터", "Datastore": "데이터스토어"}.get(where["what"], "호스트")
    kind_ko = svc._KIND_LABEL.get(kind, kind)
    return {"error": svc._cannot_answer(
        f"scope {label} ({where['what']}) cannot narrow {kind}",
        f"{label}({what}) 안의 {kind_ko} 로 좁히는 방법을 이 서버가 아직 모릅니다. 전체 {kind_ko} 순위로 바꿔 답하지 "
        f"않습니다 -- {kind_ko} 전체 순위를 원하면 이름을 빼고 물어봐 주세요.", prefix=False)}


def _failed(svc, label: str, why: str) -> Dict[str, Any]:
    return svc._cannot_answer(f"relationship read for {label} failed: {why}",
                              f"{label} 안의 객체 목록(관계 조회)을 읽지 못했습니다({why}). 범위 없이 전체로 바꿔 답하지 "
                              "않습니다.", prefix=False)


async def resolve(svc, request: str, kind: str, cache: Optional[dict] = None) -> Optional[Dict[str, Any]]:
    """문장이 말한 범위. 범위 없음 -> None, 범위 -> members() 의 결과, 말한 이름을 못 찾음 -> {"error": 답},
    말한 이름이 범위가 아니라 물은 종류의 객체 자신 -> {"itself": 그 이름(하나로 정해지지 않으면 "")}."""
    kind_ko = svc._KIND_LABEL.get(kind, kind)
    out_of = excluded(request)
    if out_of:
        # 뺀 범위는 아직 계산하지 않는다. 그 이름을 범위로 읽어 "그 안의" 순위를 내면 정반대 답이다.
        return {"error": svc._cannot_answer(
            f"exclusion scope {out_of[0]!r} is not supported",
            f"'{out_of[0]}' 를 뺀 {kind_ko} 순위는 이 서버가 아직 계산하지 못합니다. '{out_of[0]}' 안의 순위나 전체 순위로 "
            f"바꿔 답하지 않습니다 -- 범위 없이 전체를 묻거나, 보고 싶은 클러스터·호스트 이름을 말해 주세요.", prefix=False)}
    strong, loose = candidates(request)
    if not strong and not loose:
        return None
    # 문장에 나온 순서대로(이름표 "ks-mgmt-cl01·ks-prod-cl02" 가 질문과 같은 순서로).
    got = await find_all(svc, sorted(strong + loose, key=request.find), cache)
    if got["why"]:
        if not strong:
            return None
        return {"error": svc._cannot_answer(
            f"cluster/host list read failed: {got['why']}",
            f"클러스터·호스트 목록을 읽지 못했습니다({got['why']}). '{strong[0]}' 범위를 확인하지 못해 전체 {kind_ko} "
            "순위로 바꿔 답하지 않습니다.", prefix=False)}
    found = [w for w in got["found"] if w["what"] != kind]
    switched = False
    if got["found"] and not found:
        # "esx09-datastore-bay8 데이터스토어에서 가장 많은 공간을 차지하고 있는 개체는?" 를 모델이 문장의 "데이터스토어" 를
        # 종류로 읽어 kind=Datastore 로 보냈다 -- 이름이 그 종류 자신이라 범위가 아니게 되어 데이터스토어 11개 순위
        # (vsan01 20 TB 1위)가 나갔다(159 10-27 09:59 시연, 158 10-29). 데이터스토어 "에서" 의 이름 없는 "개체" 는
        # 그 안의 VM 이다: 종류를 VM 으로 바꾸고 그 데이터스토어를 범위로 쓴다. 호스트·클러스터의 "개체" 는 VM 일 수도
        # 로컬 데이터스토어일 수도 있어 바꾸지 않는다(QA 10-29).
        # The model sent kind=Datastore for "inside datastore X, which object takes the most space?"; the name was then
        # "the datastore itself", not a scope, and datastores got ranked. A nameless object inside a datastore is a VM.
        if kind == "Datastore" and _asks_inside_datastore(request, got["found"]):
            found, kind, switched = got["found"], "VirtualMachine", True
        else:
            # "ks-mgmt-cl01 클러스터의 cpu 사용량 추이" 를 클러스터 종류로 물으면 그 클러스터 자신의 질문이다 -- 범위가
            # 아니다(eval C1). 범위 없음(None)과 가르려고 그 이름을 돌려준다: 호출부가 한 대상의 추이로 답할 수 있게(#658 O-03).
            # Not a scope but the object itself; told apart from "no scope" (None) by giving its name back.
            return {"itself": got["found"][0]["label"] if len(got["found"]) == 1 else ""}
    if not found:
        if got["ambiguous"]:
            tok, names, what = got["ambiguous"][0]
            hint = "전체 이름(FQDN)" if what == "호스트" else "vCenter·도메인 이름"
            if len(set(names)) == 1:
                # Identical names (two vCenters each with ks-mgmt-cl01): no wording of the question picks one, so a
                # "add the vCenter name" hint was a dead end and "(ks-mgmt-cl01, ks-mgmt-cl01)" said nothing (A re-review #41).
                return {"error": svc._cannot_answer(
                    f"scope {tok!r} is ambiguous: {len(names)} {what} share the name",
                    f"'{tok}' 이름에 맞는 {what}가 {len(names)}개입니다. 이름이 같아 이 질문으로는 하나를 고를 수 없습니다.",
                    prefix=False)}
            return {"error": svc._cannot_answer(
                f"scope {tok!r} is ambiguous: {names}",
                f"'{tok}' 이름에 맞는 {what}가 {len(names)}개입니다({', '.join(names[:4])}). 하나를 고르지 않습니다 -- "
                f"{hint}과 함께 물어봐 주세요.", prefix=False)}
        # "ks-mgmt-cl01-ds-vsan01 의 Latency 10ms 초과" 를 데이터스토어 종류로 물으면 이름은 그 종류의 객체다(eval Q2b).
        partial = got["partial"]
        names = strong or [t for t in loose if _HOSTLIKE.match(t)]
        if names and kind not in ("ClusterComputeResource", "HostSystem"):
            same, why = await _existing(svc, kind, cache)
            if _named_in(same, names):
                own = sorted(set(_match(same, names[0]).values()))
                return {"itself": own[0] if len(names) == 1 and len(own) == 1 else ""}
            partial = partial or why
        if strong and partial:
            # 목록 일부만 읽었다 -- "0 match" 가 아니라 확인하지 못한 것이다(QA2 #41, VM 600개 중 500개 뒤 실패).
            return {"error": svc._cannot_answer(
                f"scope {strong[0]!r} not found in a partial list ({partial})",
                f"목록을 다 읽지 못해(다음 쪽 읽기 실패: {partial}) '{strong[0]}' 이 있는지 확인하지 못했습니다. "
                f"전체 {kind_ko} 순위로 바꿔 답하지 않습니다.", prefix=False)}
        if strong:
            also = "" if kind in ("ClusterComputeResource", "HostSystem") else f"·{kind_ko}"
            return {"error": svc._cannot_answer(
                f"scope {strong[0]!r} matched no cluster, host, datastore or {kind}",
                f"'{strong[0]}' 이름의 클러스터·호스트·데이터스토어{also} 0개(0 match) -- 범위를 좁히지 못했습니다. "
                f"전체 {kind_ko} 순위로 바꿔 답하지 않습니다. 이름을 확인해 주세요.", prefix=False)}
        # 조사 없이 지나간 낱말이 클러스터·호스트 이름 모양인데 어디에도 없으면 거절하지 않고, 범위 없이 전체로
        # 답한다고 첫 줄에 적는다("ks-dev-cl99 VM CPU 상위 5개" 가 아무 말 없이 전체 순위였다, QA2 #41).
        if names:
            return {"unmatched": names[0], "partial": partial}
        return None
    # 여럿이면 합친다("ks-mgmt-cl01 과 ks-prod-cl02 의 VM"). 이름표는 둘 다.
    merged: Dict[str, Any] = {"label": "·".join(w["label"] for w in found), "members": {}, "gone": 0}
    for where in found:
        part = await members(svc, where, kind)
        if "error" in part:
            return part
        merged["members"].update(part["members"])
        merged["gone"] += part["gone"]
        merged["datastore"] = merged.get("datastore") or part.get("datastore", False)
    # 호스트·클러스터 범위 표식 -- _topn_query 가 "그 호스트의 메모리를 가장 많이 점유하는 VM" 을 호스트 점유(GB)로 잰다.
    # A host/cluster scope: _topn_query ranks "the VM taking the most memory on this host" by host memory consumed.
    merged["compute"] = any(w["what"] in ("HostSystem", "ClusterComputeResource") for w in found)
    if switched:
        merged["kind"] = kind          # _topn_query 가 종류와 statKey 를 이 종류로 다시 맞춘다
    return merged


async def powered_on(svc, ids) -> Tuple[Optional[set], int, int]:
    """(켜진 id, 꺼진 수, 전원 상태 모름 수). 전원 상태를 하나도 못 읽으면 (None, 0, 0)."""
    props = await svc._latest_props(list(ids), [_POWER_KEY])
    states = {rid: str(p.get(_POWER_KEY, "")).strip().lower() for rid, p in props.items() if p.get(_POWER_KEY)}
    if not states:
        return None, 0, 0
    on = {rid for rid, s in states.items() if s in ("powered on", "poweredon", "powered_on", "on")}
    off = sum(1 for rid in ids if rid in states and rid not in on)
    unknown = sum(1 for rid in ids if rid not in states)
    return on, off, unknown


async def ranking_in_named(svc, request: str, name: str, budget) -> Optional[Dict[str, Any]]:
    """name 칸이 클러스터·호스트이고 문장이 VM 순위를 물으면 그 안의 VM 순위. 아니면 None(원래 경로).

    name 이 VM 자신이면("vm-a 에서 가장 높았던 CPU") 클러스터·호스트에서 못 찾아 None -- 그 VM 의 지표 경로로 간다."""
    if svc._detect_resource_kind(request) != "VirtualMachine" or svc._detect_top_n(request) is None:
        return None
    stat_key = svc._detect_stat_key(request)
    if stat_key is None:
        return None
    where = await find(svc, [name.strip()])
    if where is None:
        return None
    sentence = request if name.strip().lower() in request.lower() else f"{where['label']} 의 {request}"
    n, descending = svc._detect_top_n(request)
    return await svc._topn_query(sentence, stat_key, "VirtualMachine", n, descending, budget, as_reply=True)
