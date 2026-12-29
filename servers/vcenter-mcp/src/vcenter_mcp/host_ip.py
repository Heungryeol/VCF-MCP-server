"""One host's own address: "esx08 관리 IP 알려줘", "esx08 IP", "esx08 vSAN IP", "esx08 의 vmk1 IP" (159, 12-25).

"IP" alone is the guests' table, and the host's name was dropped: 15 of 145 VMs' addresses. The hosts' addresses are their vmks', which the
VMkernel sweep reads. An allow-list of the whole sentence (docs/KOREAN-PHRASING-CHECKLIST.md): a host, which address, and a word that asks. "esx08 에
있는 VM IP", "esx08 게이트웨이 IP", "말고", "바꿔줘", "변경 방법" are not read, and a VM's address is asked as it was.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, NamedTuple, Optional

Row = Dict[str, Any]


class Asked(NamedTuple):
    who: str            # the host, "" for every host; several with "," between
    service: str        # "management", "vmotion", "vsan", "tep", or ""
    vmk: str            # "vmk1", or ""
    sure: bool          # `who` can only be a host: esx08, "호스트 ks-node-7". "rainbow-cluster 호스트" may be the hosts of a cluster


# "나머지 보여줘" after it.
NO_MORE = "이어서 보여줄 내용이 없습니다 — 그 호스트의 주소는 앞의 것이 전부입니다."
LABEL = {"management": "관리", "vmotion": "vMotion", "vsan": "vSAN", "tep": "NSX TEP"}
_CARRIES = {"management": "Management", "vmotion": "vMotion", "vsan": "vSAN", "tep": "NSX TEP"}
_NAME = r"(?P<who>(?<![\w.-])(?=[a-z0-9_.-]*[a-z])(?=[a-z0-9_.-]*[\d_.-])[a-z0-9][a-z0-9_.-]*[a-z0-9])"
_HOST = r"(?:(?:esxi?\s*)?(?:호스트|서버)|esxi?|hosts?)"
# Of several, "서버" alone may as well be the VMs: "서버 IP 목록 보여줘" keeps the guests' table.
_HOSTS = r"(?:(?:esxi?\s*)?호스트|esxi?\s*서버|esxi?|hosts?)"
_SERVICE = (r"(?:(?P<management>관리(?:용|망)?|매니지먼트|management|mgmt)|(?P<vmotion>v\s*motion|브이모션)|(?P<vsan>v\s*san)|(?P<tep>(?:nsx\s*)?v?tep|(?:nsx\s*)?오버레이)"
            r"|(?P<vmk>vmk\s*\d{1,2}))(?:\s*(?:네트워크|망|용|의))?")
_IP = r"(?:ip(?:\s*(?:주소|address))?|아이피(?:\s*주소)?|주소)"
_TELL = r"(?:좀\s*)?(?:(?:알려|보여|찾아|말해)\s*(?:줘요?|주세요|줄래요?)|(?:확인|조회)\s*(?:해\s*(?:줘요?|주세요))?)"
_ENDS = rf"(?:\s*(?:은|는|이|가|을|를|좀))?(?:\s*(?:{_TELL}|(?:뭐|무엇|몇\s*번)(?:야|지|예요|인가요|니|더라)|있(?:어요?|나요?|는지|습니까)|어떻게\s*(?:돼|되나)요?|어디(?:야|예요)))?\s*[?.!~]*\s*"
_ONE = tuple(re.compile(rx, re.I) for rx in (
    rf"(?:그럼\s+)?(?P<before>{_HOST}\s+)?{_NAME}(?P<after>\s*{_HOST})?(?:\s*(?:의|은|는))?\s*(?:{_SERVICE}\s*)?{_IP}{_ENDS}",
    rf"(?:what(?:'s|\s+is)\s+)?(?:the\s+)?(?:{_SERVICE}\s+)?ip(?:\s+address)?\s+(?:of|for)\s+(?:the\s+)?(?P<before>host\s+)?{_NAME}\s*[?.!]*\s*",
))
_NAMELESS = re.compile(rf"(?:(?:{_HOST})\s*(?:의\s*)?)?(?:{_SERVICE}\s*)?{_IP}{_ENDS}", re.I)
_EVERY = re.compile(rf"(?:(?:모든|전체|각)\s*)?{_HOSTS}(?:\s*(?:들|별|마다))?(?:\s*(?:의|별))?\s*(?:{_SERVICE}\s*)?{_IP}(?:\s*(?:목록|리스트|현황|전부|모두|다))?{_ENDS}", re.I)
_HOST_SHAPED = re.compile(r"(?:[a-z0-9]+-)*esxi?-?\d{1,4}[a-z]?(?:\.[\w.-]+)?", re.I)
_SHAPED = r"(?<![\w.-])(?:[a-z0-9]+-)*esxi?-?\d{1,4}[a-z]?(?:\.[a-z0-9.-]*[a-z0-9])?(?![a-z0-9_-])"
_SEVERAL = re.compile(rf"(?P<all>{_SHAPED}(?:\s*(?:,|/|와|과|이?랑|하고|및)\s*{_SHAPED}|\s+{_SHAPED}){{1,4}})(?:\s*{_HOST})?(?:\s*(?:의|은|는))?\s*(?:{_SERVICE}\s*)?{_IP}{_ENDS}", re.I)


def host_shaped(name: str) -> bool:
    """esx08, ks-esx01.lab -- and not "esx09-holodeck-911b", a VM's."""
    return bool(_HOST_SHAPED.fullmatch(name))


def asked(request: str, name: str = "") -> Optional[Asked]:
    text, sent = " ".join((request or "").split()), (name or "").strip()
    if not text or len(text) > 120 or len(sent) > 100:
        return None
    m = next((found for rx in _ONE if (found := rx.fullmatch(text))), None)
    if m:
        who, g = m.group("who"), m.groupdict()
        if sent and sent != text and sent.lower().split(".")[0] != who.lower().split(".")[0]:
            return None
        sure = bool(host_shaped(who) or g.get("before"))
        # "esx09-holodeck-911b", "261018-esx10-vcf911b-esx-02a": VMs, of nested hosts. Read, and the inventory says which it is.
        return _of(who, g, sure) if sure or g.get("after") or "esx" in who.lower() else None
    if sent and host_shaped(sent) and (m := _NAMELESS.fullmatch(text)):
        return _of(sent, m.groupdict(), True)                       # "관리 IP 알려줘" + name=esx08
    if sent and sent != text:
        return None
    m = _SEVERAL.fullmatch(text)
    if m:
        return _of(",".join(dict.fromkeys(re.findall(_SHAPED, m.group("all"), re.I))), m.groupdict(), True)
    m = _EVERY.fullmatch(text)
    return _of("", m.groupdict(), True) if m else None


def of_the_last(request: str) -> bool:
    """"관리 IP 는?", "vMotion IP 는?": which of a host's addresses, and no host. A bare "IP 는?" may be a VM's."""
    m = _NAMELESS.fullmatch(" ".join((request or "").split()))
    return bool(m and (m.group("vmk") or any(m.group(s) for s in LABEL)))


def _of(who: str, g: Dict[str, Any], sure: bool) -> Asked:
    return Asked(who, next((s for s in LABEL if g.get(s)), ""), re.sub(r"\s+", "", (g.get("vmk") or "").lower()), sure)


def carries(row: Row, service: str) -> bool:
    return _CARRIES[service].lower() in [s.strip().lower() for s in re.split(r"[,·/]", str(row.get("services") or ""))]


def _whose(row: Row) -> str:
    on = str(row.get("services") or "").strip()
    return f"{row.get('vmk')}, {on}" if on else str(row.get("vmk"))


def line(host: str, rows: List[Row], want: Asked) -> str:
    """The first line of one host's answer, of its vmk rows as the VMkernel table has them (vim_client._vmk_rows)."""
    if want.vmk or want.service:
        what = f"{want.vmk} " if want.vmk else f"{LABEL[want.service]} "
        its = [r for r in rows if (str(r.get("vmk")) == want.vmk if want.vmk else carries(r, want.service))]
        if not its:
            has = ", ".join(f"{r.get('vmk')}" + (f"({r['services']})" if r.get("services") else "") for r in rows)
            return f"{host} 에서 {what}vmk 를 찾지 못했습니다. 이 호스트의 vmk {len(rows)}개를 확인했습니다: {has}." if not want.vmk else \
                f"{host} 에 {want.vmk} 이(가) 없습니다. 이 호스트의 vmk 는 {has} 입니다."
        return f"{host} 의 {what}IP " + ", ".join(f"{r.get('ip') or '값 없음'} ({_whose(r)})" for r in its)
    return f"{host} 의 IP — " + ", ".join(f"{r.get('ip') or '값 없음'} ({_whose(r)})" for r in rows)
