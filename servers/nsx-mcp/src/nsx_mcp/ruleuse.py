"""Two questions about distributed firewall rules that were answered with every rule of a policy, or with "which policy?".

"app 정책에서 안 쓰는 규칙 있어?" -- hit counts are not read by this server, and the whole policy read as "these are unused".
"22번 포트 여는 규칙" -- the port is in the service definitions, which one more read gives.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import rulesweep
from .shape import name_in_sentence

_I = re.IGNORECASE
Rule = Dict[str, Any]
_RULE = r"(?:규칙|룰|(?<![a-z])rules?(?![a-z]))"

# ---- hits -----------------------------------------------------------------------------------------------------------------
_UNUSED = (r"(?:안\s*(?:쓰는|쓰이는|쓰고\s*있는|쓰인|맞는|맞은|사용하는|사용되는|사용\s*중인)|사용\s*안\s*(?:하는|되는|된)"
           r"|(?:쓰지|쓰이지|맞지|사용하지|사용되지|쓰고\s*있지)\s*않(?:은|는)|(?<![가-힣])미사용(?:\s*중인|인)?|(?<![a-z])unused)")
_HIT = r"(?:히트(?:\s*(?:카운트|수))?|적중(?:\s*(?:횟수|수|건수))?|(?<![a-z])hits?(?:\s*counts?)?(?![a-z]))"
_NONE = r"(?:(?<!\d)0(?!\d)|없는|없었던|(?:한\s*번도\s*)?안\s*(?:된|되는)|zero)"
_UNUSED_RULE = re.compile(rf"{_UNUSED}\s*(?:분산\s*)?(?:방화벽\s*|firewall\s*|dfw\s*)*{_RULE}|{_RULE}\s*(?:들)?\s*중(?:에서?|에)?\s*{_UNUSED}"
                          rf"|{_HIT}\s*(?:이|가|은|는)?\s*{_NONE}|(?<![a-z])(?:zero|no|never)\s*hit", _I)
_HIT_SAID = re.compile(_HIT, _I)
_TURNED = re.compile(r"말고|빼고|뺀|제외|아닌|외에|이외|(?<![a-z])(?:except|excluding|without|other\s+than|not)(?![a-z])", _I)
# Rules of another kind are not the distributed firewall's, and no answer of its policies is theirs.
_OTHER_RULES = re.compile(r"(?<![a-z0-9_-])(?:s?nat|dnat|ipsec|vpn|lb|bgp|avi|ids|ips|idps|edge|gateway|t[01]|tier-?[01])(?![a-z0-9_-])|로드\s*밸런|라우팅|게이트웨이|엣지|에지|알람|알림", _I)


def asks_hits(request: str) -> str:
    """"unused" | "hits" | "": whether the sentence asks which rules traffic has met."""
    text = " ".join((request or "").split())
    if len(text) > 200 or not re.search(_RULE, text, _I) or _TURNED.search(text) or _OTHER_RULES.search(text):
        return ""
    return "unused" if _UNUSED_RULE.search(text) else "hits" if _HIT_SAID.search(text) else ""


NOT_READ = "규칙의 히트 카운트(적중 수)는 이 도구가 읽지 않습니다"
OFF = rulesweep.Ask(tuple(c for c in rulesweep._CONDITIONS if c.label == "비활성화된"))


def unused_line(off: int, read: int, where: str) -> str:
    """The first line: what is not known, then the one thing that is -- a rule switched off meets no traffic."""
    known = (f"아래는 {where}의 규칙 {read}개 중 비활성화되어 적용되지 않는 {off}개뿐이고" if off
             else f"{where}의 규칙 {read}개 중 비활성화된 것은 없고")
    return f"{NOT_READ} — 어느 규칙이 안 쓰이는지 답할 수 없습니다. {known}, 나머지가 쓰이고 있는지는 모릅니다. 히트 카운트는 NSX Manager 의 분산 방화벽 화면에서 규칙별로 확인하세요."


def hits_line(where: str) -> str:
    return f"{NOT_READ} — {where} 규칙별 적중 수를 답할 수 없습니다. NSX Manager 의 분산 방화벽 화면에서 규칙별로 확인하세요."


# ---- the policy said in words name_in_sentence does not take ("app 정책에서") ------------------------------------------------
_POLICY = re.compile(r"(?<![\w.-])(?P<name>[A-Za-z][\w.-]*)\s*(?:이라는\s*)?(?:정책|섹션|policy|section)\s*(?:에서|에|의|안에서?|중에서?)?(?![가-힣])", _I)
_NO_POLICY = {"dfw", "nsx", "firewall", "security", "distributed", "the", "a", "any", "all", "every", "which", "what", "each"}


# "이 정책에서", "운영 정책에서": which policy is said, in words that are looked up nowhere, so it is asked back.
_POLICY_KO = re.compile(r"([가-힣]+)\s*(?:정책|섹션)", _I)
_ANY_POLICY = re.compile(r"(?:분산|방화벽|보안|전체|모든|각|어느|어떤|모두|전부)+")


def policy_unknown(request: str) -> bool:
    m = _POLICY_KO.search(request or "")
    return bool(m and not policy_said(request) and not _ANY_POLICY.fullmatch(m[1]))


def policy_said(request: str) -> str:
    m = _POLICY.search(request or "")
    return m["name"] if m and m["name"].lower() not in _NO_POLICY else ""


# ---- a port ----------------------------------------------------------------------------------------------------------------
_PROTO = r"(?:tcp|udp)"
_PORT = re.compile(rf"(?<![\w.:/-])(?:(?P<p1>{_PROTO})\s*[/:-]?\s*)?(?P<n1>\d{{1,5}})\s*(?:번)?\s*(?:/?\s*(?P<p2>{_PROTO})\s*)?(?:포트|port(?![a-z]))"
                   rf"|(?:(?P<p3>{_PROTO})\s*)?(?:포트|(?<![a-z])port)\s*(?P<n2>\d{{1,5}})(?:\s*번)?(?![\w.:/~-])", _I)
_OPENS = re.compile(r"(?:여는|열어\s*(?:주는|둔|놓은)|열린|열려\s*있는|열고\s*있는|허용\s*(?:하는|된|한|하고\s*있는)?|(?<![a-z])(?:allow(?:s|ed|ing)?|open(?:s|ed|ing)?)(?![a-z]))", _I)
_BLOCKS = re.compile(r"(?:막는|막고\s*있는|차단\s*(?:하는|된|한|하고\s*있는)?|거부\s*(?:하는|된|한)?|(?<![a-z])(?:deny|den(?:ies|ying)|block(?:s|ed|ing)?|drops?)(?![a-z]))", _I)
_OF = re.compile(r"관련(?:된)?|(?:에\s*)?대한|(?:에\s*)?걸린|(?:에\s*)?적용(?:된|되는)|(?<![가-힣])(?:쓰는|사용하는|들어간|들어\s*있는|있는)(?![가-힣])|(?<![a-z])(?:for|on|with|that)(?![a-z])", _I)


class Port(NamedTuple):
    number: int
    proto: str                                             # "TCP", "UDP", "" where the sentence says neither
    verdict: str                                           # "opens" | "blocks" | ""


def asks_port(request: str) -> Optional[Port]:
    """The one port of a sentence that asks for the rules of it and says nothing else."""
    text = " ".join((request or "").split())
    if not text or len(text) > 120:
        return None
    if policy_said(text):
        text = _POLICY.sub(" ", text, count=1)
    else:
        # "app-3tier 에서 80번 포트 …": the one name of the sentence, which the reader of the rules looks up as a policy; "any-any" is a condition.
        name = name_in_sentence(text)
        if name and not re.fullmatch(r"any-any|(?:tcp|udp)-?\d+", name, _I):
            text = re.sub(rf"(?<![\w.-]){re.escape(name)}(?![A-Za-z0-9_-])\s*(?:에서는?|안에서|에|의)?", " ", text, count=1)
    found = list(_PORT.finditer(text))
    if len(found) != 1:
        return None
    m = found[0]
    text = f"{text[:m.start()]} {text[m.end():]}"
    text, opens = _OPENS.subn(" ", text)
    text, blocks = _BLOCKS.subn(" ", text)
    number = int(m["n1"] or m["n2"])
    rest, rules = rulesweep._RULE.subn(" ", rulesweep._EVERY.sub(" ", _OF.sub(" ", text)))
    if opens + blocks > 1 or rules != 1 or not 0 < number < 65536 or rulesweep._left(rest):
        return None
    return Port(number, (m["p1"] or m["p2"] or m["p3"] or "").upper(), "opens" if opens else "blocks" if blocks else "")


def _in(ports: Sequence[Any], number: int) -> bool:
    for p in ports:
        lo, _, hi = str(p).partition("-")
        if lo.strip().isdigit() and (hi.strip() or lo).strip().isdigit() and int(lo) <= number <= int(hi.strip() or lo):
            return True
    return False


def _entry(e: Rule, port: Port, services: Dict[str, Rule], depth: int) -> Optional[bool]:
    kind = str(e.get("resource_type") or "")
    if kind == "NestedServiceServiceEntry":
        return _service(str(e.get("nested_service_path") or ""), port, services, depth + 1)
    if kind == "IPProtocolServiceEntry":
        proto = {6: "TCP", 17: "UDP"}.get(e.get("protocol_number"), "")
        return bool(proto) and port.proto in ("", proto)
    if kind not in ("L4PortSetServiceEntry", "ALGTypeServiceEntry"):
        return False                                       # ICMP, IGMP, Ethernet: no port
    proto = str(e.get("l4_protocol") or "").upper()
    if port.proto and proto and proto != port.proto:
        return False
    ports = e.get("destination_ports") or []
    return _in(ports, port.number) if ports else True      # no destination port given is every one


def _any_of(answers: List[Optional[bool]]) -> Optional[bool]:
    return True if True in answers else None if None in answers else False


def _service(path: str, port: Port, services: Dict[str, Rule], depth: int = 0) -> Optional[bool]:
    svc = services.get(path)
    if svc is None or depth > 4:
        return None
    return _any_of([_entry(e, port, services, depth) for e in svc.get("service_entries") or []])


def of_port(rule: Rule, port: Port, services: Dict[str, Rule]) -> "str | None":
    """"port" | "any" (the rule names no service) | "l7" (nor a port, but an application) | "" | None where a service of it was not read."""
    paths, inline = rule.get("services") or [], rule.get("service_entries") or []
    if rulesweep._any(paths) and not inline:
        # A context profile (L7) lets one application through, on whatever port: not every port, and which is not told here.
        return "any" if rulesweep._any(rule.get("profiles")) else "l7"
    got = _any_of([_service(str(p), port, services) for p in paths if p != "ANY"] + [_entry(e, port, services, 0) for e in inline])
    return None if got is None else "port" if got else ""


_ACTIONS = {"opens": ("ALLOW",), "blocks": ("DROP", "REJECT")}


def port_rows(port: Port, policies: Sequence[Rule], answers: Dict[str, Any], services: Dict[str, Rule], shape: Any) -> Tuple[List[Rule], Dict[str, Any]]:
    """(the rows, what the first line counts), in the order NSX evaluates."""
    out: List[Rule] = []
    seen: Dict[str, Any] = {"read": 0, "any": 0, "off": 0, "unsure": [], "l7": []}
    for policy in policies:
        got = answers.get(str(policy.get("id")))
        if not isinstance(got, list):
            continue
        for r in sorted(got, key=lambda r: (r.get("sequence_number") is None, r.get("sequence_number") or 0)):
            seen["read"] += 1
            if port.verdict and str(r.get("action") or "").upper() not in _ACTIONS[port.verdict]:
                continue
            verdict = of_port(r, port, services)
            if verdict in ("any", "l7") and policy.get("category") == "Ethernet":
                continue                                   # a layer-2 rule: its ANY is no port
            if verdict == "":
                continue
            if verdict is None or verdict == "l7":
                seen["l7" if verdict else "unsure"].append(str(r.get("display_name") or r.get("id")))
                continue
            if r.get("disabled") and port.verdict:
                seen["off"] += 1                           # it neither opens nor blocks
                continue
            seen["any"] += verdict == "any"
            out.append({"policy": policy.get("display_name") or policy.get("id"), **shape(r)})
    return out, seen


def port_line(port: Port, found: int, seen: Dict[str, Any], where: str) -> str:
    said = f"{port.proto + ' ' if port.proto else ''}{port.number}번 포트"
    does = {"opens": "를 여는(ALLOW)", "blocks": "를 막는(DROP·REJECT)"}.get(port.verdict, "에 해당하는")
    head = f"{where}의 규칙 {seen['read']}개 중 {said}{does} 규칙 {found}개"
    if seen["any"]:
        head += f"(그중 서비스가 ANY 라 모든 포트인 것 {seen['any']}개)"
    head += " (평가 순서대로)." if found else "."
    if seen["off"]:
        head += f" 비활성화된 {seen['off']}개는 뺐습니다."
    if seen["unsure"]:
        names = seen["unsure"]
        head += f" 서비스의 포트를 읽지 못해 판단하지 못한 규칙 {len(names)}개: {', '.join(names[:3])}{' 등' if len(names) > 3 else ''}."
    if seen["l7"]:
        names = seen["l7"]
        head += f" 서비스는 ANY 이지만 컨텍스트 프로필(L7)이 붙어 이 포트가 해당하는지 판단하지 않은 규칙 {len(names)}개: {', '.join(names[:3])}{' 등' if len(names) > 3 else ''}."
    return head + (" 앞 순서의 규칙이 먼저 적용되고," if found else "") + " 게이트웨이 방화벽은 보지 않았습니다."
