"""What a list question leaves out: "seg-web 빼고 세그먼트 목록", "t1-prod 에 연결 안 된 세그먼트", "VLAN 세그먼트 말고".

The one name of a sentence is the row asked for everywhere else, so the very object that was turned down came back alone
(12-28 sweep). Only a sentence that is a list request as a whole is read here -- the names and their "빼고" taken out, nothing
but the kinds and the words of asking may be left -- and any other keeps the reading it had. "말고도", "외에도" add, they do
not leave out, and "제외하지 말고" leaves nothing out.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any, Dict, List, Sequence

ROUTES = ("segments", "tier0s", "tier1s", "gateways", "groups", "security_policies", "gateway_policies", "transport_nodes",
          "edge_clusters", "transport_zones", "ip_pools", "edge_status", "security_rules", "group_members")

_NAME = r"(?<![\w.-])(?=[a-z0-9_.-]*[-_\d])[a-z][a-z0-9_-]*(?:\.[a-z0-9][a-z0-9_-]*)*"
_NAMES = rf"{_NAME}(?:\s*(?:,|·|와|과|이랑|랑|하고|및|and)\s*{_NAME})*"
_KIND = (r"(?:(?:엣지|에지|edge|트랜스포트|transport|호스트|보안|분산|방화벽|overlay|오버레이|vlan|nsx)\s*)?"
         r"(?:세그먼트|segments?|게이트웨이|gateways?|노드|nodes?|호스트|hosts?|엣지|에지|edges?|그룹|groups?|정책|policy|policies|클러스터|clusters?"
         r"|tier-?[01]|t[01]|트랜스포트\s*존|전송\s*존|존|zones?|풀|pools?)")
_TURN = (r"(?:말고(?!도)|빼고|빼줘|빼서|뺀|제외하고|제외한|제외해(?:줘|서)?|제외(?=\s|$)|이외(?:의|에)?(?!도)(?=\s|$)|외(?:의|에)?(?!도)(?=\s|$))")
TURNED = re.compile(_TURN + r"|아닌|않은|(?<![a-z])(?:except|excluding|without|not)(?![a-z])", re.I)
_KO = re.compile(rf"(?P<names>{_NAMES})\s*(?:{_KIND})?\s*(?:을|를|은|는|만)?\s*{_TURN}", re.I)
_EN = re.compile(rf"(?<![a-z])(?:except(?:\s+for)?|excluding|without|other\s+than|but\s+not)\s+(?:the\s+)?(?P<names>{_NAMES})(?:\s+{_KIND})?(?![\w.-])", re.I)
_OFF_GATEWAY = re.compile(rf"(?P<names>{_NAMES})\s*(?:게이트웨이|gateway)?\s*(?:에|에는|와|과|랑)?\s*"
                          r"(?:안\s*(?:붙은|연결된|붙어\s*있는)|(?:연결|붙어?)\s*(?:이\s*)?(?:안\s*(?:된|되어\s*있는|돼\s*있는)|(?:되지|되어\s*있지|돼\s*있지|있지)\s*않은))", re.I)

_PARTICLE = r"(?:들)?(?:은|는|이|가|을|를|의|에|만|도|에서)?"
_ASKING = re.compile(
    rf"(?:{_KIND}|(?:nsx|vlan|overlay|오버레이|엣지|에지|edge|트랜스포트|transport|호스트|보안|분산|방화벽|firewalls?|dfw|ip|security)|전체|모든|나머지|다른|그\s*밖|목록|리스트|현황|상태|정보|이름|전부|모두|다|좀"
    r"|규칙|룰|rules?|멤버|members?|그룹별|별|수|cpu|메모리|memory|사용[률율량]|부하|몇|개|대|있어(?:요)?|있나(?:요)?|뭐(?:가|야|뭐)?|어떤|것|거|보여\s*(?:줘(?:요)?|주세요|줄래)|알려\s*(?:줘(?:요)?|주세요)|조회\s*(?:해\s*줘|해)?|확인\s*(?:해\s*줘|해)?|줘(?:요)?|주세요"
    rf"|show|list|get|me|all|the|status|of|state){_PARTICLE}", re.I)


def one_blank(text: str) -> str:
    """Runs of blanks as one: the optional words of these patterns each take blanks, and a long run would be tried in every split."""
    return re.sub(r"\s{2,}", " ", text or "")


def _only_asks(text: str) -> bool:
    words = [w.strip(" ,.?？!~()\"'") for w in text.split()]
    return all(not w or _ASKING.fullmatch(w) for w in words)


class LeftOut:
    """The names turned down, the sentence without them, and whether they are gateways the rows hang off ("… 에 연결 안 된")."""

    def __init__(self, names: Sequence[str], rest: str, off_gateway: bool = False) -> None:
        self.names, self.rest, self.off_gateway = list(names), rest, off_gateway
        self.missing: List[str] = []                   # names of the sentence no object has


def read(request: str) -> "LeftOut | None":
    text = one_blank(request)
    if len(text) > 300 or re.search(r"(?:제외|빼)\s*하?지", text):
        return None
    for shape in (_OFF_GATEWAY, _KO, _EN):
        found = list(shape.finditer(text))
        if not found:
            continue
        rest = shape.sub(" ", text)
        if len(found) != 1 or not _only_asks(rest):
            return None
        names = [m.group(0) for m in re.finditer(_NAME, found[0]["names"], re.I)]
        if all(re.fullmatch(r"p\.?\s*\d+|(?:kb\s*)?\d{5,}", n, re.I) for n in names):
            return None                                # "p.529 말고 나머지 보여줘": a page of a document, no object
        return LeftOut(names, " ".join(rest.split()), shape is _OFF_GATEWAY)
    return None


def _called(row_name: Any, name: str, short: bool) -> bool:
    low = str(row_name or "").lower()
    return low == name.lower() or short and "." not in name and low.split(".")[0] == name.lower()


def named(rows: List[Dict[str, Any]], names: Sequence[str], field: str, short: bool = False) -> List[str]:
    """The names that are a row's own name; "esx1" is not esx10's."""
    return [n for n in names if any(_called(r.get(field), n, short) for r in rows)]


def without(rows: List[Dict[str, Any]], names: Sequence[str], field: str, short: bool = False) -> List[Dict[str, Any]]:
    return [r for r in rows if not any(_called(r.get(field), n, short) for n in names)]


# --- the conditions of a segment list -------------------------------------------------------------------------------------

_AFTER = (r"\s*(?:타입|유형|방식)?\s*(?:(?:인\s*)?(?:세그먼트|segments?)?\s*(?:것|거)?\s*(?:을|를|은|는|만)?\s*" + _TURN
          + r"|(?:이|가)?\s*아닌(?=\s*(?:(?:vlan|overlay|오버레이)\s*)?(?:세그먼트|segments?|것|거)))")
_BEFORE = r"(?<![a-z])(?:except(?:\s+for)?|excluding|without|non|not)[\s-]+(?:the\s+)?"
VLAN_OUT = re.compile(rf"(?<![\w.-])vlan(?!\s*\d){_AFTER}|{_BEFORE}vlan(?!\s*\d)(?![\w.-])", re.I)
OVERLAY_OUT = re.compile(rf"(?<![\w.-])(?:overlay|오버레이){_AFTER}|{_BEFORE}overlay(?![\w.-])", re.I)
VLAN_ID = re.compile(r"(?<![\w.-])vlan\s*(?:id\s*)?(?:가|이|=|:)?\s*(\d{1,4})(?![\w.:/-]|\s*(?:개|대|번째|~))(?:번)?", re.I)
VLAN_ID_OUT = re.compile(rf"(?<![\w.-])vlan\s*(?:id\s*)?(?P<id>\d{{1,4}})(?:번)?{_AFTER}", re.I)
_MORE_VLANS = re.compile(r"이상|이하|초과|미만|부터|까지|보다|넘는|번?대(?![가-힣])|(?<![a-z])(?:above|below|over|under|from|to|than)(?![a-z])", re.I)


def one_vlan(text: str) -> bool:
    """Whether the sentence says one VLAN number and no other: of "VLAN 100, 200" and "VLAN 100 이상" only the 100 was read. A count
    ("3개만") is no VLAN."""
    return len(re.findall(r"\d+", re.sub(r"(?<![\d,])\d+\s*(?:개|건|줄)", " ", text or ""))) == 1 and not _MORE_VLANS.search(text)


NO_GATEWAY = re.compile(r"(?<![\w.-])(?:게이트웨이|gateway)\s*(?:에|와|과|가|이)?\s*(?:연결\s*(?:이\s*)?)?(?:안\s*(?:된|연결된|붙은)|(?:연결)?되지\s*않은|(?:붙어\s*)?있지\s*않은|없는)\s*(?:세그먼트|segments?)"
                        r"|segments?\s+(?:that\s+are\s+)?(?:not\s+(?:connected|attached)\s+to|without)\s+(?:a|any)\s+gateway", re.I)
_ADDRESS = re.compile(r"(?<![\w.:-])((?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?)(?![\w-]|\.\d|[:/]\d)")


def has_vlan(row: Dict[str, Any], vlan: int) -> bool:
    """The segment's VLAN ids hold it: single ones and ranges ("100", "200-210")."""
    for part in re.split(r"\s*,\s*", str(row.get("vlan") or "")):
        m = re.fullmatch(r"(\d+)(?:\s*-\s*(\d+))?", part)
        if m and int(m[1]) <= vlan <= int(m[2] or m[1]):
            return True
    return False


# What may stand beside the address: the asking, and where it lies. "10.1.0.0/24 안 쓰는 세그먼트" asks something else of it.
_WHERE = re.compile(rf"(?:어느|어디(?:에|야)?|속(?:한|하는|해)|포함(?:된|하는|돼)?|들어\s*(?:있는|가는)|들어가|있는|해당(?:하는)?|사용하는|쓰는|대역|서브넷|subnets?|주소|ip|which|is|in|for|with"
                    rf"|(?:세그먼트|segments?)(?:야|이야|인가요?|입니까|인지)?){_PARTICLE}|은|는|이|가|을|를|의|에|인", re.I)


def address(request: str) -> str:
    """The one IPv4 address or network of the sentence, "" when there is none, several, it is turned down or more is asked of it."""
    found = list(_ADDRESS.finditer(request or ""))
    if len(found) != 1 or re.search(_TURN + r"|아닌|않|대역\s*외", request):
        return ""
    rest = f"{request[:found[0].start()]} {request[found[0].end():]}"
    if not all(_WHERE.fullmatch(w) or _only_asks(w) for w in (x.strip(" ,.?？!~()\"'") for x in rest.split())):
        return ""
    try:
        ipaddress.ip_network(found[0][1], strict=False)
    except ValueError:
        return ""
    return found[0][1]


def holding(rows: List[Dict[str, Any]], said: str) -> "tuple[List[Dict[str, Any]], int]":
    """(the segments with a subnet the address lies in, how many segments have no subnet in NSX to tell by)."""
    asked, hits, blank = ipaddress.ip_network(said, strict=False), [], 0
    for r in rows:
        nets = []
        for part in f"{r.get('subnet') or ''},{r.get('gateway_ip') or ''}".split(","):
            try:
                nets.append(ipaddress.ip_network(part.strip(), strict=False))
            except ValueError:
                continue
        blank += not nets
        if any(n.version == 4 and n.overlaps(asked) for n in nets):
            hits.append(r)
    return hits, blank


# --- the one named is wanted too, the certificate alarms, and what the tables cannot tell ------------------------------------

_TOO = r"(?:말고도|빼고도|이?외에도|이외도|제외하지\s*(?:말고|마(?:세요|요)?(?![가-힣]))|빼지\s*(?:말고|마(?:세요|요)?(?![가-힣])))"
_ALSO = re.compile(rf"(?P<names>{_NAMES})\s*(?:{_KIND})?\s*(?:을|를|은|는|만)?\s*{_TOO}", re.I)


def also(request: str) -> "tuple[List[str], str]":
    """(the names, the rest) of "seg-web 외에도 세그먼트 있어?": the whole list is asked for, and it answered with seg-web alone."""
    text = one_blank(request)
    found = list(_ALSO.finditer(text)) if len(text) <= 300 else []
    if len(found) != 1:
        return [], ""
    rest = _ALSO.sub(" ", text)
    if not _only_asks(re.sub(r"(?<![가-힣])[더또](?![가-힣])", " ", rest)):
        return [], ""
    return [m.group(0) for m in re.finditer(_NAME, found[0]["names"], re.I)], " ".join(rest.split())


_ALARM = r"(?:알람|알림|경보|alarms?|alerts?)"
_CERT = r"(?<![A-Za-z0-9_.-])(?:인증서|certificates?)(?![A-Za-z0-9_.-])"
_ABOUT = r"(?:\s*(?:만료(?:\s*(?:임박|예정))?|관련(?:된)?|에\s*대한|의))*"
_CERT_OUT = re.compile(rf"(?:{_ALARM}\s*(?:중에서?|에서)\s*)?{_CERT}{_ABOUT}\s*{_ALARM}?\s*(?:을|를|은|는|만)?\s*{_TURN}"
                       rf"|(?<![a-z])(?:except(?:\s+for)?|excluding|without)\s+(?:the\s+)?{_CERT}(?:\s+{_ALARM})?", re.I)
_CERT_ONLY = re.compile(rf"(?:만료(?:\s*(?:임박|예정))?\s*)?{_CERT}{_ABOUT}\s*{_ALARM}(?:만)?", re.I)
_ALARM_WORD = re.compile(rf"(?:{_ALARM}|열린|해결된|미해결|현재|지금|open|critical|high|medium|low|심각한|중(?:에서?)?|상세|자세히|만){_PARTICLE}", re.I)


def certificate_alarms(request: str) -> "tuple[str, str]":
    """("only" | "out" | "", the sentence without it): "인증서 알람만" and "인증서 알람 빼고" were both every open alarm."""
    text = one_blank(request)
    if len(text) > 300 or re.search(r"(?:제외|빼)\s*하?지|" + _TOO, text):
        return "", ""
    for verdict, shape in (("out", _CERT_OUT), ("only", _CERT_ONLY)):
        found = list(shape.finditer(text))
        if not found:
            continue
        rest = " ".join(shape.sub(" ", text).split())
        words = (w.strip(" ,.?？!~()\"'") for w in re.sub(_NAME, " ", rest, flags=re.I).split())
        if len(found) != 1 or TURNED.search(rest) or not all(not w or _ALARM_WORD.fullmatch(w) or _ASKING.fullmatch(w) for w in words):
            return "", ""
        return verdict, f"{rest} 알람"
    return "", ""


def of_certificates(row: Dict[str, Any]) -> bool:
    return any(re.search(r"certificate|인증서", str(row.get(k) or ""), re.I) for k in ("feature_id", "feature", "event_id", "event"))


# --- 159, 12-29 (#1195) ----------------------------------------------------------------------------------------------------

def both_kinds(text: str) -> bool:
    """"VLAN 세그먼트랑 오버레이 세그먼트": the two kinds side by side, neither turned down."""
    return bool(re.search(r"(?<![\w.-])vlan(?!\s*\d)", text, re.I) and re.search(r"overlay|오버레이", text, re.I)
                and not re.search(r"\d", text) and not TURNED.search(text) and not re.search(r"말고|빼|제외|아닌", text)
                and re.search(r"(?:vlan|overlay|오버레이)\s*(?:세그먼트|segments?)?\s*(?:이랑|랑|와|과|하고|및|vs\.?|and|대|,|·|/)\s*(?:vlan|overlay|오버레이)", text, re.I))


def kinds_line(rows: List[Dict[str, Any]]) -> str:
    """How many of each kind, in the words of the table."""
    def n(kind: str) -> int:
        return sum(1 for r in rows if r.get("type") == kind)
    return f" VLAN {n('VLAN')}개 · 오버레이 {n('overlay')}개입니다."


_EMPTY = (r"(?:(?:(?:vm|가상\s*머신)\s*)?(?:멤버|members?)\s*(?:vm\s*)?(?:가|이|는)?\s*(?:하나도\s*|한\s*대도\s*)?(?:없는|0\s*(?:개|대|명)?\s*인|비어\s*있는)"
          r"|(?<![가-힣])(?:텅\s*)?(?:빈|비어\s*있는)(?![가-힣])|(?<![a-z])(?:empty(?![a-z])))")


def no_member_groups(request: str) -> bool:
    """"멤버 없는 보안 그룹 있어?" as the whole ask: every one of 464 groups came back (159, 12-29)."""
    text = one_blank(request)
    if len(text) > 120 or TURNED.search(text) or re.search(_TOO, text):
        return False
    rest, n = re.subn(_EMPTY + r"(?=\s*(?:nsx\s*)?(?:보안\s*|security\s*)?(?:그룹|groups?))", " ", text, flags=re.I)
    return n == 1 and _only_asks(re.sub(r"개(?:야|예요|인가요|인지|지)(?![가-힣])", " ", rest))


def empty_groups(rows: List[Dict[str, Any]], head: str) -> "tuple[List[Dict[str, Any]], str]":
    """The groups read to have no VM, those of VMs before the ones of addresses: an IP or a country group never has one."""
    none = [r for r in rows if r.get("vms") == 0]
    of_ip = [r for r in none if "ipaddress" in str(r.get("type") or "").lower()]
    said = f"멤버 VM 이 0대인 보안 그룹 {len(none)}개(전체 {len(rows)}개)"
    if of_ip:
        said += f" · 그중 {len(of_ip)}개는 IP 주소·지역 그룹이라 VM 이 아닌 주소가 멤버이고, 표의 뒤에 둠"
    unread = sum(1 for r in rows if not isinstance(r.get("vms"), int))
    if unread:
        said += f" · 멤버를 읽지 못한 {unread}개는 빈 그룹인지 모름 — {head}"
    return [r for r in none if r not in of_ip] + of_ip, said


POOL_USE = re.compile(r"남은|남아|남았|여유|사용\s*(?:량|률|율|중)|가용|할당|소진|부족|몇\s*개\s*(?:써|쓰)|usage|available|free|used", re.I)
NO_ADVERTISING = re.compile(r"(?:라우트|라우팅|경로|route)\s*(?:광고|advertis(?:ement|ing))\s*(?:가|이|를|를\s*)?\s*(?:꺼진|꺼져\s*있는|안\s*(?:켜진|하는|되는|된)|없는|하지\s*않는|비활성화?(?:된)?)", re.I)


def no_advertising(request: str) -> bool:
    text = one_blank(request)
    rest, n = NO_ADVERTISING.subn(" ", text)
    return n == 1 and not TURNED.search(rest) and _only_asks(re.sub(r"개(?:야|예요|인가요|인지|지)(?![가-힣])", " ", rest))


_HOP = r"(?:next[\s-]*hop|넥스트\s*홉|다음\s*홉)"
_DEFAULT_ROUTE = r"(?:0\.0\.0\.0/0(?:\s*(?:경로|라우트|route))?|(?:기본|디폴트|default)\s*(?:경로|라우트|route|라우팅))"
_NEXT_HOP = re.compile(rf"\s*(?:nsx\s*(?:의|에서)?\s*)?(?:(?:tier-?0|t0)\s*(?:게이트웨이)?\s*(?:의|에서)?\s*)?{_DEFAULT_ROUTE}\s*(?:의|는|은)?\s*{_HOP}\s*(?:은|는|이|가|을|를)?\s*"
                       r"(?:어디(?:야|예요|인가요|로\s*돼\s*있어)?|뭐(?:야|예요)?|무엇|몇|알려\s*(?:줘(?:요)?|주세요)|보여\s*(?:줘(?:요)?|주세요))?\s*[?.!]*\s*", re.I)


def next_hop(request: str) -> bool:
    """"0.0.0.0/0 경로 next hop 이 어디야?" (159, 12-29: a page on Inter-VRF static routes)."""
    return bool(_NEXT_HOP.fullmatch(one_blank(request)))


NEXT_HOP_REPLY = ("이 서버는 라우팅·포워딩 테이블을 읽지 않아 0.0.0.0/0(기본 경로)의 next hop 을 답할 수 없습니다. "
                  "NSX Manager 의 Tier-0 게이트웨이 화면에서 라우팅 테이블로 확인하세요. BGP 이웃의 상태는 답합니다.")

# A NIC in words: "VM 안 붙은 세그먼트", "VM 없는 세그먼트".
_NO_VM = (r"(?<![a-z])(?:vms?|가상\s*머신)(?![a-z])\s*(?:이|가|은|는)?\s*(?:하나도\s*|한\s*대도\s*)?"
          r"(?:안\s*(?:붙은|붙어\s*있는|연결된|물린)|(?:붙지|연결되지|붙어\s*있지)\s*않은|없는)")
_UNUSED = (r"(?:안\s*(?:쓰는|쓰이는|쓰고\s*있는|사용하는|사용되는|사용\s*중인)|사용\s*안\s*(?:하는|되는|된)|(?:쓰지|쓰이지|사용하지|사용되지|사용\s*중이지|쓰고\s*있지)\s*않(?:은|는)"
           r"|(?<![가-힣])미사용(?:\s*중인|인)?|(?<![a-z])unused)")
_STATE = r"(?:(?<![A-Za-z0-9_.-])down|다운|비정상|(?<!비)정상)\s*(?:상태)?\s*(?:인|된|의|적인)?"
_DHCP = (r"(?<![A-Za-z0-9_.-])dhcp\s*(?:서버)?\s*(?:가|이|를|을)?\s*(?:(?:설정|구성|활성화|사용|적용|연결)\s*(?:이|가)?\s*)?"
         r"(?:안\s*(?:된|되어\s*있는|돼\s*있는|쓰는|하는|켜진)|된|되어\s*있는|돼\s*있는|되지\s*않은|하는|한|쓰는|켜진|꺼진|있는|없는)")
_WHY_NOT = {
    "segments": ((_DHCP, "세그먼트", "DHCP 설정은 이 표에 없습니다"), (_STATE, "세그먼트", "세그먼트의 동작 상태는 이 표에 없습니다"),
                 (_UNUSED, "세그먼트", "붙은 VM·포트는 이 표에 없습니다"),
                 (_NO_VM, "세그먼트", "붙은 VM 은 이 표에 없어 아래는 전체입니다 — vCenter 의 같은 이름 포트그룹에서 봅니다")),
    "groups": ((_UNUSED, "그룹", "그룹을 쓰는 규칙은 이 표에 없습니다"),),
    "transport_nodes": ((_STATE, "노드", "state 열은 설정을 적용한 결과이고, 노드가 정상인지의 판정이 아닙니다"),),
}
_ITS_KIND = {"세그먼트": r"(?:nsx\s*)?(?:(?:vlan|overlay|오버레이)\s*)?(?:세그먼트|segments?)", "그룹": r"(?:nsx\s*)?(?:보안\s*|security\s*)?(?:그룹|groups?)",
             "노드": r"(?:nsx\s*)?(?:(?:엣지|에지|edge|호스트|host|트랜스포트|transport|전송)\s*)?(?:노드|nodes?|엣지|edges?)"}


def not_applied(route: str, request: str) -> str:
    """The line for a condition the table has nothing to tell by, "" when the sentence has none: every row was the answer to
    "DHCP 설정된 세그먼트", as if each had it."""
    text = one_blank(request)
    for cond, kind, why in _WHY_NOT.get(route, ()):
        its = _ITS_KIND[kind]
        m = re.search(rf"(?P<said>{cond})\s*{its}(?![A-Za-z0-9_.-])|{its}\s*(?:들)?\s*중(?:에서?|에)?\s*(?P<of>{cond})\s*(?:것|거|게)", text, re.I)
        if m:
            return f" '{(m['said'] or m['of']).strip()}' 조건은 적용하지 않았습니다({why})."
    said = [m[1] for m in _ADDRESS.finditer(request or "")] if route == "groups" else []
    if said:
        # "172.30.0.2 가 들어 있는 그룹" was the first 15 of 464 (159, 12-29).
        return f" 그 IP({', '.join(said)})로는 거르지 못했습니다(그룹에 실제로 속한 IP 는 이 표에 없어 아래는 전체입니다)."
    return ""


def condition_word(route: str, request: str, name: str) -> bool:
    """Whether the `name` of the call is the word of a condition this table cannot apply ("DHCP"), and no object's name."""
    m = re.search(r"'(.+?)' 조건은", not_applied(route, request))
    return bool(m and re.fullmatch(r"[A-Za-z가-힣]+", name) and name.lower() in re.split(r"[^a-z가-힣]+", m[1].lower()))


def no_gateway_only(request: str) -> bool:
    """"게이트웨이 없는 세그먼트" as the whole ask: the segments, not the gateways beside them."""
    text = one_blank(request)
    rest = NO_GATEWAY.sub(" ", text)
    return rest != text and _only_asks(re.sub(r"개(?:야|예요|인가요|인지|지)(?![가-힣])", " ", rest)) and not re.search(r"게이트웨이|gateway|tier|(?<![a-z])t[01](?![a-z])", rest, re.I)
