"""The table of the switch each host NIC is cabled to (host_uplinks): which rows come first and which columns a cut keeps.

158 (2026-12-28): "호스트들이 어느 상단 스위치에 연결되어 있어?" over 34 NICs came without the vmnic and the switch -- the
generic fit knew of `host` alone -- and half of its first page were NICs with no neighbour, rows of nothing but the
host. "vmnic0 이 어느 스위치에 연결돼 있어?" came without the host.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Sequence

Row = Dict[str, Any]

# What the answer is made of. Without one of them a row does not say which port is cabled where.
FIRST = ("host", "vmnic", "switch", "switch_port")
# A column more, only by the word for it. The generic reading takes every column with "switch" in its name for asked.
_MORE = (("link", re.compile(r"속도|speed|링크\s*상태|대역폭|bandwidth|(?<![a-z])link\s*(?:speed|state|status)", re.I)),
         ("switch_model", re.compile(r"모델|model|기종|제조사|vendor", re.I)),
         ("switch_os", re.compile(r"(?<![a-z])(?:os|eos|version|firmware)(?![a-z])|버전|펌웨어", re.I)),
         ("port_label", re.compile(r"설명|라벨|레이블|label|description", re.I)),
         ("protocol", re.compile(r"(?<![a-z])(?:lldp|cdp|protocol)(?![a-z])|프로토콜", re.I)))
# The sentences whose rows are put in another order than by host: nothing in them but these words (docs/KOREAN-PHRASING-
# CHECKLIST.md, an allow-list). "이웃 정보 없는 포트", "esx08 말고", "링크 다운" keep the order of the inventory.
_NIC = re.compile(r"(?<![a-z0-9])vmnic\s*(\d+)(?!\d)", re.I)
_HOST = re.compile(r"(?<![a-z0-9.-])esxi?-?\d+(?:\.[a-z0-9-]+)*(?![a-z0-9.-])", re.I)
_KNOWN = re.compile(
    r"호스트\s*(?:들|별|마다)?|서버\s*(?:들|별)?|esxi|hosts?|물리|physical|상단|상위|업링크|uplinks?|스위치|switch(?:es)?|포트|ports?"
    r"|(?<![a-z])(?:tor|nics?|vmnics?|lldp|cdp)(?![a-z])|top-of-rack|네트워크|링크(?:가|는|이|의)?(?![가-힣])|이웃|neighbou?rs?"
    r"|어느|어떤|무슨|어디|각각?|모든|전체|목록|현황|정보|리스트|list|show|which|what|to|the|is|are|of|all|me|connected"
    r"|연결\s*(?:돼|되어|된|됐|되|이)?\s*(?:있는지|있어요?|있나요?|있습니까|있는)?|꽂혀\s*(?:있는지|있어요?|있나요?|있는)?|물려\s*(?:있는지|있어요?|있나요?|있는)?"
    r"|붙어\s*(?:있는지|있어요?|있나요?|있는)?|보여\s*(?:줘요?|주세요|줄래)|알려\s*(?:줘요?|주세요|줄래)|조회\s*(?:해\s*줘|해\s*주세요)?|확인\s*(?:해\s*줘|해\s*주세요)?"
    r"|(?:이|가|은|는|을|를|의|에|에서|와|과|랑|이랑|로|으로|야|이야|지|인지|좀)(?![가-힣])", re.I)


# "esx08 말고 업링크", "esx08 업링크 말고 나머지 업링크", "업링크 esx08 빼고 보여줘": the host was read and the word that turns it down was not, and its uplinks alone were the answer.
_ESX = r"esxi?-?\d+(?:\.[a-z0-9-]+)*(?![a-z0-9.-])"
_NOT_IT = r"(?:말고(?!\s*도)|빼고|빼\s*(?:줘|주세요)|제외하고|제외한|제외(?![가-힣])|뺀|이?외(?:의|에)?(?![가-힣])|아닌)"
_ASIDE = re.compile(rf"(?<![a-z0-9.-])(?P<names>{_ESX}(?:\s*(?:,|와|과|이랑|랑|하고|및)\s*{_ESX})*)\s*(?:호스트|서버)?\s*(?:의|에\s*있는)?\s*(?:업링크|uplinks?|포트|스위치)?\s*(?:은|는|을|를|이|가)?\s*{_NOT_IT}", re.I)
_ASIDE_ENGLISH = re.compile(rf"(?<![a-z])(?:except(?:\s+for)?|excluding|other\s+than|but\s+not|without)\s+(?:the\s+)?(?:hosts?\s+)?(?P<names>{_ESX}(?:\s*(?:,|and|or)\s*{_ESX})*)", re.I)


def left_out(request: str) -> List[str]:
    """The hosts that the sentence leaves out, [] where it leaves out none, or names another besides ("esx08 말고 esx09 업링크")."""
    text = " ".join((request or "").split())
    found = (_ASIDE.search(text) or _ASIDE_ENGLISH.search(text)) if len(text) <= 160 else None
    if not found:
        return []
    return list(dict.fromkeys(re.findall(rf"(?<![a-z0-9.-]){_ESX}", found.group("names"), re.I)))


_UPLINKS_SAID = re.compile(r"업링크|uplink|스위치|switch|lldp|cdp|이웃", re.I)


def of_the_rest(request: str) -> str:
    """"esx08 를 뺀 호스트 업링크" of "esx08 를 뺀 나머지 호스트 업링크", "" for any other sentence: "나머지" are the other hosts there, and it was read as the next page of the
    list before it."""
    if not left_out(request) or not _UPLINKS_SAID.search(request) or "나머지" not in request:
        return ""
    return " ".join(re.sub(r"나머지(?:들)?(?:의|는|은|를|만)?", " ", request).split())


def instead(request: str) -> List[str]:
    """The hosts named besides those: "esx09" of "esx08 말고 esx09 업링크"."""
    out = left_out(request)
    return [n for n in dict.fromkeys(re.findall(rf"(?<![a-z0-9.-]){_ESX}", request or "", re.I)) if n not in out] if out else []


def plain(request: str) -> bool:
    """Whether the sentence asks where the NICs are cabled and says nothing else."""
    rest = _KNOWN.sub(" ", _HOST.sub(" ", _NIC.sub(" ", request or "")))
    return bool((request or "").strip()) and not re.search(r"[0-9a-z가-힣]", rest, re.I)


def in_order(rows: List[Row], request: str) -> List[Row]:
    """The NIC asked for by its number first, then those with a neighbour; by host and NIC within each. No row is left
    out, so that the counts of the first line and the pages after this one stay as they are."""
    if not plain(request):
        return rows
    asked = {f"vmnic{n}" for n in _NIC.findall(request)}
    return sorted(rows, key=lambda r: (str(r.get("vmnic") or "").lower() not in asked, not r.get("switch")))


def no_neighbour(rows: Sequence[Row], request: str) -> str:
    """"vmnic0 은 호스트 4대 모두 이웃 정보(LLDP/CDP)가 없습니다.": the answer where not one of the NICs asked for has a
    neighbour. The line of all the NICs names switches, and was read as vmnic0's."""
    asked = list(dict.fromkeys(_NIC.findall(request or "")))
    if len(asked) != 1 or not plain(request):
        return ""
    its = [r for r in rows if str(r.get("vmnic") or "").lower() == f"vmnic{asked[0]}"]
    if not its or any(r.get("switch") or unread(r) for r in its):
        return ""
    hosts = {r.get("host") for r in its}
    where = f"호스트 {len(hosts)}대 모두 " if len(hosts) > 1 else ""
    return f"vmnic{asked[0]} 은(는) {where}이웃 정보(LLDP/CDP)가 없어 어느 스위치인지 알 수 없습니다."


def said(rows: List[Row]) -> List[Row]:
    """The switch cell of a NIC without a neighbour says so: an empty one read as a value that was lost on the way. Of a
    host that did not answer the question for its neighbours it says that instead."""
    return [r if r.get("switch") else {**r, "switch": NOT_READ, "protocol": ""} if unread(r) else
            r if r.get("switch_port") else {**r, "switch": NONE_HEARD}
            for r in rows]


def unread(row: Row) -> bool:
    return row.get("protocol") == NOT_READ


def without(rows: Sequence[Row]) -> str:
    """" 이웃 정보 없는 포트 18개.": how many have no neighbour, and apart from them how many were not read."""
    lost = sum(1 for r in rows if unread(r))
    none = sum(1 for r in rows if not r.get("switch")) - lost
    return (f" 이웃 정보 없는 포트 {none}개." if none else "") + (f" 이웃 정보를 읽지 못한 포트 {lost}개." if lost else "")


NONE_HEARD, NOT_READ = "(이웃 정보 없음)", "(읽지 못함)"


def columns(request: str, present: Sequence[str]) -> List[str]:
    """The columns a cut keeps, most wanted first."""
    return [c for c in (*FIRST, *(c for c, word in _MORE if word.search(request or ""))) if c in present]


def keeps(shown: Sequence[str], rows: Any) -> bool:
    """Whether a cut left the columns the answer is made of."""
    had = rows.get("columns") if isinstance(rows, dict) else list(rows[0]) if rows else []
    return all(c in shown for c in FIRST if c in had)


# Not "host": the gateway reads a first column of that name as host names, and "1번 호스트 상세 보여줘" looked for a host
# called "esx08.rainbow.lab vmnic2" (rowpick._HEAD).
IN_TWO = ("host·vmnic", "switch·port")


def in_two(rows: Any, request: str) -> Any:
    """The rows in two cells, for a cap that has room for five rows of no more than two columns: "esx08.rainbow.lab
    vmnic2" and "corelab-dc1 · Ethernet8". The fit gave up the switch there, and kept a list of NIC names."""
    if isinstance(rows, dict):
        rows = [dict(zip(rows.get("columns") or [], r)) for r in rows.get("rows") or []]
    more = [c for c in columns(request, list(rows[0]) if rows else []) if c not in FIRST]
    return [{IN_TWO[0]: f"{r.get('host') or ''} {r.get('vmnic') or ''}".strip(),
             IN_TWO[1]: " · ".join(str(r[c]) for c in ("switch", "switch_port", *more) if r.get(c))} for r in rows]
