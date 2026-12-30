"""Sentences of the 12-29 sweep (#1195) whose condition was dropped without a word, or read as another thing.

Two answers for them, both for the **whole** sentence or not at all (docs/KOREAN-PHRASING-CHECKLIST.md: an allow-list; any word left over is read as before):

- `known_as`: the sentence this server already answers right, for one that says the same in other words. The caller asks that one in its place.
- `not_read`: what no route here reads (SSH and NTP of a host, the tasks that failed, what is left when a host is lost). Said, with no list: under "SSH 켜진
  호스트" the list of every host read as four hosts with SSH on.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import vm_counts

Row = Dict[str, Any]

_TELL = r"(?:\s*(?:좀\s*)?(?:(?:알려|보여|찾아|뽑아)\s*(?:줘요?|주세요|줄래요?)|(?:확인|조회|정리)\s*(?:해\s*(?:줘요?|주세요))?))?\s*[?.!~]*"
_HAVE = r"있(?:어요?|나요?|니|는지|습니까|을까요?)"
_LISTED = (rf"(?:\s*(?:은|는|이|가|을|를|만|도))?(?:\s*(?:목록|리스트|현황)(?:을|를|만)?)?(?:\s*(?:전부|모두|전체|다))?"
           rf"(?:\s*(?:{_HAVE}|뭐(?:야|예요|가\s*{_HAVE})|몇\s*(?:개|대)(?:야|예요|인가요|\s*{_HAVE}|나\s*{_HAVE})?))?{_TELL}")
_VM = r"(?:(?<![A-Za-z0-9_.-])vms?(?![A-Za-z0-9_-])|가상\s*머신)(?:\s*들)?"
_COUNT = r"(?P<{0}>\d{{1,2}})\s*(?:개|대)"
# A host by its usual name. No hyphen: "esx09-holodeck-911b" is a VM.
_ESX = r"(?<![A-Za-z0-9_.-])esxi?[-]?\d+[A-Za-z0-9]*(?:\.[A-Za-z0-9.-]+)?(?![A-Za-z0-9_-])"


def _line(request: Any) -> str:
    """The sentence with one space between its words; "" for one too long to be such a question."""
    text = " ".join(request.split()) if isinstance(request, str) else ""
    return text if len(text) <= 120 else ""


class Known(NamedTuple):
    request: str                                           # the sentence to ask in its place
    kind: str = ""                                         # what is said over its answer (`said_over`), "" for nothing


# ---- the disk a VM was given ------------------------------------------------
# "디스크 할당 용량 큰 VM 상위 5개" was sorted by vCPU and memory, with no disk in the table. The column with what a VM was given is in the table with the
# datastores alone, so that one is asked for. ("디스크를 가장 많이 할당받은 VM 5개" is vm_scope's.)
_GIVEN = (r"(?=[^?]*(?:디스크|스토리지|프로비저닝|provision))(?:디스크\s*(?:의\s*)?)?(?:할당|프로비저닝|provisioned)\s*(?:된\s*|받은\s*)?(?:디스크\s*|스토리지\s*)?"
          r"(?:용량|크기|공간|사이즈|량)?\s*(?:이|가)?")
_BIG = r"(?:가장\s*|제일\s*)?(?:큰|많은|높은)"
_GIVEN_SHAPES = [re.compile(p + _LISTED, re.I) for p in (
    rf"{_GIVEN}\s*{_BIG}\s*{_VM}\s*(?:(?:상위|top)\s*)?(?:{_COUNT.format('n')})?",
    rf"{_GIVEN}\s*(?:상위|top)\s*{_COUNT.format('n')}\s*{_VM}",
    rf"{_VM}\s*(?:의\s*)?{_GIVEN}\s*(?:상위|top)\s*{_COUNT.format('n')}",
    rf"(?:{_VM}\s*(?:을|를|의)?\s*)?{_GIVEN}\s*(?P<order>(?:큰|많은|높은)\s*(?:순서|순))(?:으로|대로)?\s*(?:{_VM})?\s*(?:{_COUNT.format('n')})?")]


def _given_disk(text: str) -> Optional[Known]:
    if not re.search(_VM, text, re.I):
        return None
    for shape in _GIVEN_SHAPES:
        m = shape.fullmatch(text)
        if m and m.group("n") != "0":
            many = m.group("n") or ("15" if m.groupdict().get("order") else "5")
            return Known(f"디스크를 가장 많이 할당받은 VM {int(many)}개와 그 VM들이 쓰는 데이터스토어", "given_disk")
    return None


# ---- may this host go into maintenance --------------------------------------
_MAY = (r"(?:(?:들어가|넣어|진입\s*해|전환\s*해|걸어)\s*도\s*(?:돼|되(?:나|니|는지|겠)|될까|괜찮(?:아|나|은지|을까)|문제\s*없(?:어|나|는지|을까))(?:요)?"
        r"|(?:들어갈|넣을|진입할|전환할)\s*수\s*있(?:어|나|는지|을까)(?:요)?|(?:진입|전환)\s*가능(?:해|한지|한가|할까)?(?:요)?)")
_CHECK = r"(?:사전\s*)?(?:점검|체크|확인)"
_BEFORE_WORK = rf"정비\s*(?:하기\s*|들어가기\s*|작업\s*)?전(?:에)?\s*{_CHECK}(?:\s*(?:좀\s*)?해\s*(?:줘요?|주세요))?"
_INTO_MAINTENANCE = re.compile(
    rf"(?:(?P<host>{_ESX})\s*(?:호스트)?\s*(?:를|을|은|는|이|가)?\s*)?(?:지금\s*)?(?:(?:유지\s*보수|메인터넌스|maintenance)\s*(?:모드|mode)?\s*(?:에|로|으로)?\s*{_MAY}(?:\s*(?:{_BEFORE_WORK}|{_CHECK}))?"
    rf"|{_BEFORE_WORK}){_TELL}", re.I)


def _into_maintenance(text: str, name: str) -> Optional[Known]:
    m = _INTO_MAINTENANCE.fullmatch(text)
    host = (m.group("host") or (name if re.fullmatch(_ESX, name, re.I) else "")) if m else ""
    same = not name or name.lower().split(".")[0] == host.lower().split(".")[0]
    return Known(f"{host} 유지보수 모드 사전 점검") if host and same else None


# ---- port groups by VLAN ------------------------------------------------------
_PORTGROUP = r"(?:분산\s*)?(?:포트\s*그룹|port\s*groups?)(?:\s*들)?"
_TRUNK = re.compile(rf"(?:(?:vlan\s*)?(?:트렁크|trunk)\s*(?:vlan)?)\s*(?:로|으로|를|을)?\s*(?:된|인|설정(?:된|한)|구성된|쓰는|사용하는|의)?\s*{_PORTGROUP}{_LISTED}", re.I)
_OF_VLAN = re.compile(rf"vlan\s*(?:id\s*)?(?P<id>\d{{1,4}})\s*(?:번)?\s*(?:을|를|로|으로|이|가)?\s*(?:쓰는|사용하는|인|된|설정된|의|에\s*(?:있는|속한))?\s*{_PORTGROUP}{_LISTED}", re.I)


def vlan_of(request: Any) -> str:
    """"trunk", a VLAN id, or "" for a sentence that picks port groups by neither."""
    text = _line(request)
    m = _OF_VLAN.fullmatch(text)
    return "trunk" if _TRUNK.fullmatch(text) else str(int(m.group("id"))) if m and int(m.group("id")) <= 4094 else ""


def _by_vlan(text: str) -> Optional[Known]:
    vlan = vlan_of(text)
    return Known(f"VLAN {'트렁크' if vlan == 'trunk' else vlan}{'인' if vlan == 'trunk' else ' 인'} 분산 포트그룹 목록 보여줘") if vlan else None


def _carries(vlan: str, wanted: int) -> bool:
    return any(int(a) <= wanted <= int(b or a) for a, b in re.findall(r"(\d+)(?:-(\d+))?", vlan)) if vlan.startswith("trunk") else False


def with_vlan(rows: Sequence[Row], request: Any) -> List[Row]:
    wanted = vlan_of(request)
    if not wanted:
        return list(rows)
    return [r for r in rows if str(r.get("vlan") or "").startswith("trunk") or wanted != "trunk" and str(r.get("vlan")) == wanted] if wanted == "trunk" else \
        [r for r in rows if str(r.get("vlan")) == wanted]


def vlan_line(before: Sequence[Row], request: Any) -> str:
    """The first line of port groups picked by VLAN: how many, what a trunk carries beside them, and how many gave no VLAN."""
    wanted = vlan_of(request)
    if not wanted:
        return ""
    of = [r for r in before if not r.get("uplink")]
    kept = with_vlan(of, request)
    unread = sum(1 for r in of if not str(r.get("vlan") or "").strip())
    what = "트렁크(trunk)인" if wanted == "trunk" else f"VLAN {wanted} 인"
    line = f"{what} 분산 포트그룹은 {len(kept)}개입니다(업링크 뺀 {len(of)}개 중)." if kept else f"{what} 분산 포트그룹은 없습니다(업링크 뺀 {len(of)}개 확인)."
    if wanted != "trunk":
        carried = [str(r.get("name")) for r in of if _carries(str(r.get("vlan") or ""), int(wanted))]
        if carried:
            line += f" VLAN {wanted} 이 범위에 드는 트렁크 포트그룹이 {len(carried)}개 있습니다({', '.join(carried[:3])}{' 등' if len(carried) > 3 else ''})."
    return line + (f" {unread}개는 VLAN 을 읽지 못했습니다." if unread else "") + " 표준 스위치 포트그룹의 VLAN 은 읽지 않습니다."


# ---- one VM ---------------------------------------------------------------------
_ONE = r"(?P<vm>[A-Za-z0-9\[][\w.\[\]-]*[\w\]])"
_MAC = re.compile(rf"{_ONE}\s*(?:vm\s*)?(?:의\s*)?(?:mac|맥)\s*(?:address|주소)?\s*(?:은|는|이|가|을|를)?\s*(?:뭐(?:야|예요|지)|무엇인가요)?{_TELL}", re.I)
_NIC_KIND = re.compile(rf"{_ONE}\s*(?:vm\s*)?(?:의\s*)?(?:네트워크\s*어댑터|(?<![a-z])v?nic|랜\s*카드)\s*(?:의\s*)?(?:종류|유형|타입|type)\s*(?:은|는|이|가|을|를)?\s*(?:뭐(?:야|예요|지)|무엇인가요)?{_TELL}", re.I)
_UP_SINCE = re.compile(rf"{_ONE}\s*(?:vm\s*)?(?:은|는|이|가)?\s*(?:부팅|재부팅|리부팅|재시작)\s*(?:한|된)\s*지\s*(?:얼마나|며칠|몇\s*(?:일|시간))\s*(?:이나\s*)?(?:됐|되었|지났|된\s*거|된\s*건)(?:어요?|나요?|는지|야|지|습니까)?{_TELL}", re.I)
_RESERVED = re.compile(rf"{_ONE}\s*(?:vm\s*)?(?:은|는|의)?\s*(?P<what>메모리|v?cpu)\s*(?:의\s*)?(?:예약|reservation)\s*(?:이|가|은|는|값|값은)?\s*(?:(?:걸려|설정돼|설정되어|잡혀)\s*)?(?:{_HAVE}|됐(?:어|나)요?|얼마(?:야|예요|인가요)?)?{_TELL}", re.I)


_FOLDER = re.compile(rf"{_ONE}\s*(?:vm\s*)?(?:은|는|이|가|의)?\s*(?:(?:어느|어떤|무슨)\s*(?:vm\s*)?폴더\s*(?:에\s*(?:{_HAVE}|들어\s*{_HAVE}|속해\s*(?:{_HAVE})?)|(?:야|예요))|(?:vm\s*)?폴더\s*(?:위치)?\s*(?:은|는|가)?\s*(?:어디(?:야|예요)?|뭐(?:야|예요))?){_TELL}", re.I)


def folder_of(request: Any) -> str:
    """The VM of "bvx-mcp 어느 폴더에 있어?"; its sizes came, and no folder."""
    m = _FOLDER.fullmatch(_line(request))
    return m.group("vm") if m else ""


def page_first(request: Any) -> str:
    """The short question the VM's own page is read for (vmnamed.asked_of_one): its MAC, the kind of its NICs. The REST record of the VM has neither, and came as the answer."""
    text = _line(request)
    mac, nic = _MAC.fullmatch(text), _NIC_KIND.fullmatch(text)
    return f"{mac.group('vm')} MAC 주소" if mac else f"{nic.group('vm')} 네트워크 어댑터" if nic else ""


def reservation_of(request: Any) -> Tuple[str, str]:
    """(the VM, "memory" or "cpu") of "bvx-mcp 메모리 예약 걸려 있어?", ("", "") for any other sentence."""
    m = _RESERVED.fullmatch(_line(request))
    return (m.group("vm"), "cpu" if "cpu" in m.group("what").lower() else "memory") if m else ("", "")


def reservation_line(vm: str, kind: str, detail: Row) -> str:
    what, unit = ("CPU", "MHz") if kind == "cpu" else ("메모리", "MB")
    held, cap = (detail.get(k) for k in (("cpu_reservation_MHz", "cpu_limit_MHz") if kind == "cpu" else ("mem_reservation_MB", "mem_limit_MB")))
    if not isinstance(held, int):
        return f"{vm} 의 {what} 예약 값은 읽지 못했습니다(예약이 없다는 뜻은 아닙니다)."
    line = f"{vm} 은(는) {what} 예약이 {held} {unit} 걸려 있습니다." if held > 0 else f"{vm} 은(는) {what} 예약이 걸려 있지 않습니다(0 {unit})."
    return line + (f" {what} 제한(limit)은 {cap} {unit} 입니다." if isinstance(cap, int) and cap >= 0 else "")


# ---- the VMs of a host, counted ----------------------------------------------------
_FEWEST = re.compile(rf"{_VM}\s*(?:이|가|을|를)?\s*(?:가장|제일)\s*(?P<way>적게|적은|많이|많은)\s*(?:(?:올라간|올라가\s*있는|올라와\s*있는|있는|떠\s*있는|돌아가는|배치된|가진|실행\s*중인)\s*)?(?:esxi\s*)?호스트"
                     rf"\s*(?:은|는|이|가)?\s*(?:어디(?:야|예요)?|뭐(?:야|예요)|누구(?:야)?)?{_TELL}", re.I)
_SUM = re.compile(rf"(?P<host>{_ESX})\s*(?:호스트)?\s*(?:에|에서|의)?\s*(?:(?:있는|올라간|올라가\s*있는|떠\s*있는|돌아가는)\s*)?{_VM}\s*(?:의\s*)?(?P<what>메모리|v?cpu)\s*(?:할당)?\s*(?:량|용량|크기|개수|수)?\s*(?:의\s*)?"
                  rf"(?:합계|총합|합|총량)\s*(?:은|는|이|가|을|를)?\s*(?:얼마(?:야|예요|나\s*돼|인가요)?|몇\s*(?:개|gb|기가)?(?:야|예요)?)?{_TELL}", re.I)


def sum_on_host(request: Any) -> Tuple[str, str]:
    """(the host, "cpu" or "memory") of "esx09 에 올라간 VM 메모리 할당 합계는?"."""
    m = _SUM.fullmatch(_line(request))
    return (m.group("host"), "cpu" if "cpu" in m.group("what").lower() else "memory") if m else ("", "")


def sum_line(host: str, kind: str, vms: Sequence[Row]) -> str:
    """`vms`: {"on": bool, "cpu": int or None, "memory": MiB or None}, templates not among them."""
    def total(rows: Sequence[Row]) -> str:
        got = sum(r[kind] for r in rows if isinstance(r.get(kind), int))
        return f"{got} vCPU" if kind == "cpu" else f"{round(got / 1024, 1):g} GiB"
    if vms and not any(isinstance(r.get(kind), int) for r in vms):
        return f"{host} 에 있는 VM {len(vms)}대의 {'vCPU' if kind == 'cpu' else '메모리'} 크기를 읽지 못해 합계를 낼 수 없습니다."
    on, unread = [r for r in vms if r.get("on")], sum(1 for r in vms if not isinstance(r.get(kind), int))
    what = "vCPU" if kind == "cpu" else "메모리"
    return (f"{host} 에 있는 VM {len(vms)}대에 할당된 {what} 합계는 {total(vms)} 입니다(켜진 VM {len(on)}대만 {total(on)}, 템플릿 제외). 실제 사용량이 아니라 할당한 크기입니다."
            + (f" {unread}대는 크기를 읽지 못해 합계에 없습니다." if unread else ""))


_COMPARED = re.compile(rf"(?P<a>[A-Za-z0-9\[][\w.\[\]-]*)\s*(?:와|과|랑|이랑|하고|,|vs\.?)\s*(?P<b>[A-Za-z0-9\[][\w.\[\]-]*)\s*(?:의\s*)?(?:vm\s*)?(?:사양|스펙|spec)\s*(?:을|를)?\s*(?:비교|차이)\s*(?:점)?(?:\s*(?:좀\s*)?해\s*(?:줘요?|주세요))?{_TELL}", re.I)


def compared(request: Any) -> Tuple[str, ...]:
    """The two names of "sc-fill01 과 sc-mig01 사양 비교해줘", which opened a document on customization specifications."""
    m = _COMPARED.fullmatch(_line(request))
    return (m.group("a"), m.group("b")) if m and m.group("a").lower() != m.group("b").lower() else ()


# ---- who did it, and the VMkernel addresses ------------------------------------------
_WHO = re.compile(rf"(?P<list>(?P<when>오늘|어제|이번\s*주(?:에)?|지난\s*주(?:에)?|이번\s*달(?:에)?|지난\s*달(?:에)?|최근(?:에)?)\s*(?:새로\s*)?(?:(?P<off>(?:전원\s*(?:이\s*)?)?꺼진)|(?P<on>(?:전원\s*(?:이\s*)?)?켜진)|만든|만들어진|생성(?:된|한))\s*{_VM})\s*(?:은|는|을|를)?\s*"
                  rf"(?:누가)\s*(?:껐|켰|만들었|생성했|만든\s*거|끈\s*거|켠\s*거)(?:어요?|나요?|는지|야|지|습니까)?{_TELL}", re.I)
_VMK_BY_HOST = re.compile(rf"(?P<of>vmotion|vsan|관리|management)\s*(?:용|전용)?\s*(?:vmkernel|vmk)\s*(?:어댑터\s*)?(?P<what>ip(?:\s*주소)?|주소)\s*(?:을|를)?\s*(?:호스트\s*별(?:로)?){_LISTED}", re.I)
WHO_LINE = "누가 했는지는 이 서버가 읽지 않습니다 — vSphere Client 에서 그 VM 의 모니터 > 이벤트(또는 작업)에서 확인해 주세요."


def known_as(request: Any, name: Any = "") -> Optional[Known]:
    """The sentence to ask in its place, None for any other."""
    text, name = _line(request), name.strip() if isinstance(name, str) else ""
    if not text:
        return None
    into = _into_maintenance(text, name)
    if into:
        return into
    since = _UP_SINCE.fullmatch(text)
    if since and (not name or name.lower() == since.group("vm").lower()):
        return Known(f"{since.group('vm')} 가동 시간")
    vm = backed_up(text)
    if vm and (not name or name.lower() == vm.lower()):
        return Known(f"{vm} 사양", "backup")
    if name:
        return None
    one, other = two_lists(text)
    if one:
        return Known(f"{one} 목록 보여줘", f"two:{one}|{other}")
    state = _CLUSTER_STATE.fullmatch(text)
    if state:
        return Known("클러스터 목록 보여줘", f"state:{state.group('of').lower()}")
    way = _FEWEST.fullmatch(text)
    if way:
        return Known("호스트별 VM 수", "fewest" if way.group("way").startswith("적") else "most")
    who = _WHO.fullmatch(text)
    if who:
        made = not (who.group("off") or who.group("on"))
        return Known(text if made else f"{who.group('when')} {'꺼진' if who.group('off') else '켜진'} VM 있어?", "who")
    vmk = _VMK_BY_HOST.fullmatch(text)
    if vmk:
        return Known(f"{vmk.group('of')} vmkernel IP 목록 보여줘")
    for kind, shape in _OVER_TABLE.items():
        m = shape.fullmatch(text)
        if m:
            return Known(text, f"{kind}:{m.groupdict().get('n') or m.groupdict().get('way') or ''}")
    return _given_disk(text) or _by_vlan(text)


# The list has the answer in a column, and the first line did not say it: "HA 꺼진 클러스터 있어?" over a cluster whose HA is on.
_OVER_TABLE = {
    "ha": re.compile(rf"(?:vsphere\s*)?ha\s*(?:가|이)?\s*(?P<way>꺼진|꺼져\s*있는|비활성화된|안\s*켜진)\s*(?:클러스터|clusters?)(?:들)?{_LISTED}", re.I),
    "drs": re.compile(rf"(?:vsphere\s*)?drs\s*(?:가|이)?\s*(?P<way>꺼진|꺼져\s*있는|비활성화된|안\s*켜진)\s*(?:클러스터|clusters?)(?:들)?{_LISTED}", re.I),
    "mtu": re.compile(rf"mtu\s*(?:가|값이)?\s*(?P<n>\d{{3,4}})\s*(?:인|짜리)?\s*(?:분산\s*(?:가상\s*)?스위치|v?ds(?![a-z]))(?:들)?{_LISTED}", re.I),
}


_HEADING = {"이름": "name", "drs_enabled": "drs", "ha_enabled": "ha"}


def _plain_headings(row: List[str]) -> List[str]:
    """The headings as these readers know them. The answer's table has its own ("이름", "HA", "DRS", "MTU"), and with those the line was left
    out on the server while every test here passed (159, 12-29)."""
    return [_HEADING.get(c.lower(), c.lower()) for c in row]


def over_the_table(kind: str, table: str) -> str:
    """What the sentence asks, read off the whole list; "" where a cell it stands on was not given."""
    kind, _, said = kind.partition(":")
    lines = [[c.strip() for c in r.strip().strip("|").split("|")] for r in table.splitlines()]
    lines[:1] = [_plain_headings(r) for r in lines[:1]]
    column = {"ha": "ha", "drs": "drs", "mtu": "mtu"}[kind]
    if len(lines) < 3 or column not in lines[0] or "name" not in lines[0]:
        return ""
    at, name = lines[0].index(column), lines[0].index("name")
    each = [(r[name], r[at]) for r in lines[2:] if len(r) == len(lines[0])]
    if len(each) != len(lines) - 2:
        return ""
    if kind == "mtu":
        if not all(v.isdigit() for _n, v in each):
            return ""
        got = [n for n, v in each if int(v) == int(said)]
        return f"MTU {said} 인 분산 스위치는 {', '.join(got)} 입니다." if got else f"MTU {said} 인 분산 스위치는 없습니다({len(each)}개 확인, MTU {'·'.join(sorted({v for _n, v in each}, key=int))})."
    if not all(v in ("on", "off") for _n, v in each):
        return ""
    off = [n for n, v in each if v == "off"]
    return f"{kind.upper()} 가 꺼진 클러스터는 {', '.join(off)} 입니다({len(each)}개 중 {len(off)}개)." if off else f"{kind.upper()} 가 꺼진 클러스터는 없습니다({len(each)}개 확인)."


def host_with(table: str, kind: str) -> str:
    """"esx10.rainbow.lab 입니다(VM 19대)": the last or the first of the table of VMs by host; "" where the table is not that."""
    rows = [[c.strip() for c in r.strip().strip("|").split("|")] for r in (table or "").splitlines()[2:]]
    each = [(r[0], int(r[1])) for r in rows if len(r) == 2 and r[1].isdigit()]
    if not each or len(each) != len(rows):
        return ""
    n = (min if kind == "fewest" else max)(c for _h, c in each)
    return f"VM 이 가장 {'적은' if kind == 'fewest' else '많은'} 호스트는 {', '.join(h for h, c in each if c == n)} 입니다({n}대)." + (" VM 이 하나도 없는 호스트는 이 표에 없습니다." if kind == "fewest" else "")


# ---- what no route here reads ----------------------------------------------------------
_OF_SERVICE = r"(?P<ssh>ssh|(?:esxi\s*)?(?:쉘|셸|shell))|(?P<ntp>ntp)"
_ON_OFF = (r"(?:(?:안\s*)?(?:켜|꺼)(?:진|져\s*있(?:는|어요?|나요?|는지))|활성화(?:된|돼\s*있(?:는|어요?|나요?))?|비활성화(?:된|돼\s*있(?:는|어요?|나요?))?|(?:열|닫)(?:린|려\s*있(?:는|어요?|나요?))"
           r"|(?:안\s*)?(?:맞는|맞춰진|맞아|맞나요?|되는|된|돼(?:\s*있(?:는|어요?))?)|(?:어긋난|틀어진|끊긴|틀린)|(?:설정|지정)\s*(?:된|안\s*된|돼\s*있(?:는|어요?)|되어\s*있(?:는|어요?)))")
_SERVICE_WORDS = rf"(?:\s*(?:서비스|서버|상태|설정|동기화|시간|여부|주소|접속\s*가능|enabled|on|off))*(?:\s*(?:이|가|은|는|을|를|도))?(?:\s*{_ON_OFF})?"
_HOSTS = r"(?:(?:esxi|esx)\s*)?(?:호스트|(?<![a-z])hosts?(?![a-z]))(?:\s*들)?"
_ASKED = (rf"(?:\s*(?:거|것|게|곳|데|애))?(?:\s*(?:은|는|이|가|을|를|만|도))?(?:\s*(?:목록|리스트|현황|상태))?(?:\s*(?:전부|모두|전체|다|각각))?"
          rf"(?:\s*(?:{_HAVE}|(?:뭐|무엇|어디|어떤\s*(?:거|것))(?:야|예요|인가요|(?:로|으로)\s*(?:돼|되어)\s*있(?:어요?|나요?|는지))?|몇\s*(?:대|개)(?:야|예요|인가요|\s*{_HAVE})?|어때요?))?{_TELL}")
_HOST_SERVICE = [re.compile(p, re.I) for p in (
    rf"(?:{_OF_SERVICE}){_SERVICE_WORDS}\s*{_HOSTS}{_ASKED}",                                                              # SSH 서비스 켜진 호스트 전부 보여줘
    rf"(?:모든\s*|전체\s*|각\s*)?{_HOSTS}\s*(?:중에서?|중|의|에서|별(?:로)?|마다|가|이)?\s*(?:{_OF_SERVICE}){_SERVICE_WORDS}{_ASKED}",     # 호스트 중에 NTP 동기화 안 맞는 거 있어?
    rf"(?P<host>{_ESX})\s*(?:호스트)?\s*(?:의|에|에서|은|는)?\s*(?:{_OF_SERVICE}){_SERVICE_WORDS}{_ASKED}")]                       # esx09 NTP 서버 뭐로 돼 있어?
_BARE_SERVICE = re.compile(rf"(?:{_OF_SERVICE}){_SERVICE_WORDS}{_ASKED}", re.I)
_DISK_GROUPS = re.compile(rf"(?:vsan\s*)?디스크\s*그룹\s*(?:이|은|는|의)?\s*(?:(?:각\s*)?호스트\s*(?:마다|별(?:로)?|당))\s*(?:개수\s*)?(?:은|는)?{_LISTED}"
                          rf"|(?:각\s*)?호스트\s*(?:마다|별(?:로)?|당)\s*(?:vsan\s*)?디스크\s*그룹\s*(?:개수|수)?\s*(?:은|는|이|가)?{_LISTED}", re.I)
_FAILED_TASKS = re.compile(rf"(?:(?P<when>(?:최근|지난)?\s*\d{{1,3}}\s*(?:시간|일)(?:\s*(?:간|동안|이내|내))?|오늘|어제|최근|이번\s*주|지난\s*주)(?:에)?\s*)?(?:(?:vcenter|vsphere)(?:에서|의)?\s*)?실패(?:한|된|했던)\s*(?:vcenter\s*)?(?:작업|태스크|tasks?)(?:\s*들)?{_LISTED}", re.I)
_LOST = re.compile(rf"(?P<host>{_ESX}|호스트)\s*(?:호스트\s*)?(?:(?:한|1)\s*대\s*)?(?:가|이)?\s*(?:빠져도|빠지면|죽어도|죽으면|다운돼도|다운되면|다운되어도|꺼져도|꺼지면|내려가도|내려가면|없어도|장애\s*나도|장애\s*나면)\s*"
                   rf"(?:(?:[A-Za-z0-9][\w.-]*|나머지(?:\s*호스트)?|남은\s*호스트|클러스터)\s*(?:클러스터)?\s*(?:의|에서|가|이|은|는|로|들이)?\s*)?(?P<what>메모리|cpu|자원|리소스|용량)\s*(?:가|이|는|은|로|으로)?\s*"
                   rf"(?:버틸\s*수\s*{_HAVE}|버텨요?|버티(?:나|나요|는지)|버틸까요?|감당(?:돼|되나|할\s*수\s*{_HAVE}|될까)요?|충분(?:해|한가|한지|할까)요?|괜찮(?:아|나|은지|을까)요?|(?:안\s*)?(?:모자라|부족해|부족하지\s*않아)요?){_TELL}", re.I)


_WITH = {"자원": "자원으로", "용량": "용량으로", "CPU": "CPU 로"}


def not_read(request: Any, name: Any = "") -> str:
    """What is said to a question of what no route here reads, "" for any other sentence."""
    text, name = _line(request), name.strip() if isinstance(name, str) else ""
    if not text:
        return ""
    of_name = name if re.fullmatch(_ESX, name, re.I) else ""
    if not name or of_name:
        m = next((m for shape in _HOST_SERVICE for m in [shape.fullmatch(text)] if m), None) or (_BARE_SERVICE.fullmatch(text) if of_name else None)
        if m:
            host = (m.groupdict().get("host") or of_name)
            whose = f"{host} 의" if host else "ESXi 호스트의"
            if m.group("ssh"):
                return (f"{whose} SSH·ESXi Shell 서비스가 켜져 있는지는 이 서버가 읽지 않아 답할 수 없습니다(켜졌다는 뜻도, 꺼졌다는 뜻도 아닙니다). "
                        "vSphere Client 에서 호스트 > 구성 > 서비스에서 확인해 주세요.")
            return (f"{whose} NTP 서버 설정과 동기화 상태는 이 서버가 읽지 않아 답할 수 없습니다(어긋난 호스트가 있다는 뜻도, 없다는 뜻도 아닙니다). NTP 관련 알림은 VCF Operations 에 "
                    "\"NTP 알림 보여줘\" 로 물어보고, 설정은 vSphere Client 에서 호스트 > 구성 > 시간 구성에서 확인해 주세요.")
    if name and not of_name:
        return ""
    if _DISK_GROUPS.fullmatch(text):
        return ("호스트별 vSAN 디스크 그룹 수는 이 서버가 읽지 않아 답할 수 없습니다(디스크 그룹이 없다는 뜻은 아닙니다). vSphere Client 에서 클러스터 > 구성 > vSAN > 디스크 관리에서 확인해 주세요.")
    failed = _FAILED_TASKS.fullmatch(text)
    if failed:
        when = " ".join((failed.group("when") or "최근 24시간").split())
        return ("실패한 작업 전체의 목록은 이 서버가 읽지 않아 보여 드릴 수 없습니다(실패한 작업이 없다는 뜻은 아닙니다). 실패한 vMotion·마이그레이션 작업만은 "
                f"\"{when} vMotion 실패 보여줘\" 로 볼 수 있고, 나머지는 vSphere Client 의 최근 작업이나 개체의 모니터 > 작업에서 확인해 주세요.")
    if _DRS_ADVICE.fullmatch(text):
        return ("DRS 권장 사항은 이 서버가 읽지 않아 보여 드릴 수 없습니다(권장 사항이 없다는 뜻은 아닙니다). vSphere Client 에서 클러스터 > 모니터 > vSphere DRS > 권장 사항에서 확인해 주세요. "
                "DRS 가 켜져 있는지는 \"DRS 상태 알려줘\" 로 볼 수 있습니다.")
    if _DAILY_CHECK.fullmatch(text):
        return ("점검 항목을 따로 실행하는 기능은 없습니다. 진행 중인 알림·로그·vCenter 알람을 한 번에 모아 보려면 \"주요 이슈 정리해줘\" 로 물어 주세요. "
                "호스트와 데이터스토어의 상태는 \"호스트 정보 보여줘\", \"데이터스토어 목록 보여줘\" 로 볼 수 있습니다.")
    lost = _LOST.fullmatch(text)
    if lost:
        who = lost.group("host")
        return (f"{'호스트 한 대가' if who == '호스트' else who + ' 이(가)'} 빠졌을 때 남은 호스트의 {_WITH.get(lost.group('what').upper(), lost.group('what') + '로')} 버틸 수 있는지는 이 서버가 계산하지 않아 답할 수 없습니다. "
                "호스트별 CPU·메모리 사용률은 \"호스트 정보 보여줘\" 로 볼 수 있고, HA 가 남겨 두는 용량은 vSphere Client 의 클러스터 > 구성 > vSphere 가용성에서 확인해 주세요.")
    return ""


# ---- the second sweep of 12-29 ------------------------------------------------------------------------
_THAT = r"(?:그럼\s*|그러면\s*|지금\s*|현재\s*|혹시\s*)?"
_SPELLED = re.compile(r"(?<![\w.-])(?:데이타\s*(스토어|저장소|센터)|데이[터타]\s+(스토어))(?![A-Za-z0-9_.-])")


def spelled(request: Any) -> Any:
    """"데이타스토어 용량" as it is written in every rule: the search had "용량" alone left of it, and gave the deployment sizes of a vCenter.
    "데이터 스토어" too: half of the rules here know the word written as one, and "데이터 스토어 목록" was asked back what list it is."""
    return _SPELLED.sub(lambda m: f"데이터{m.group(1) or m.group(2)}", request) if isinstance(request, str) else request


# "꺼진 VM 이랑 스냅샷 있는 VM": two lists. Read as one condition on top of the other it was "0개가 해당합니다", with one of each there.
# "스냅샷 있는 꺼진 VM" and "꺼져 있고 …" are one list still. Not a count ("켜진 VM 과 꺼진 VM 몇 대야?"), which has both.
_PICKED = (r"(?:(?:전원\s*(?:이\s*)?)?(?:꺼진|켜진|꺼져\s*있는|켜져\s*있는)|스냅샷\s*(?:이|가)?\s*(?:있는|없는)|(?:ip|아이피)(?:\s*주소)?\s*(?:가|이)?\s*없는"
           r"|(?:vmware\s*)?(?:tools?|툴즈?)\s*(?:가|이)?\s*(?:안\s*(?:도는|돌아가는|깔린|켜진)|꺼진|없는|(?:설치|실행)\s*안\s*(?:된|되는)))")
_TWO_LISTS = re.compile(rf"{_THAT}(?P<a>{_PICKED}\s*{_VM})\s*(?:이랑|랑|하고|과|와|및)\s*(?P<b>{_PICKED}\s*{_VM})(?:\s*(?:을|를|은|는|도))?(?:\s*(?:목록|리스트))?(?:\s*(?:각각|둘\s*다|모두|다))?{_TELL}", re.I)


def two_lists(request: Any) -> Tuple[str, str]:
    m = _TWO_LISTS.fullmatch(_line(request))
    return (m.group("a"), m.group("b")) if m and m.group("a").replace(" ", "").lower() != m.group("b").replace(" ", "").lower() else ("", "")


def two_lists_line(a: str, b: str) -> str:
    return f"'{a}' 만 답했습니다. '{b}' 은(는) 따로 물어 주세요."


# "HA 켜져 있어?", "DRS 상태 알려줘": the clusters' table has both columns. With another word in it ("HA 설정 방법", "HA 때문에 …") it is another question.
_CLUSTER_STATE = re.compile(rf"{_THAT}(?:vsphere\s*)?(?P<of>ha|drs)\s*(?:은|는|이|가)?\s*(?:상태\s*(?:은|는|가|를)?\s*(?:어때요?)?|(?:사용|활성화|활성)\s*여부|(?:잘\s*)?(?:(?:켜져|꺼져|활성화\s*(?:돼|되어)|비활성화\s*(?:돼|되어)|설정\s*(?:돼|되어))\s*{_HAVE}|켜졌(?:어|나)요?|꺼졌(?:어|나)요?)){_TELL}", re.I)


def cluster_state_line(kind: str, table: str) -> str:
    """"HA 는 클러스터 1개 모두 켜져 있습니다(ks-mgmt-cl01)."; "" where a cell was not given."""
    lines = [[c.strip() for c in r.strip().strip("|").split("|")] for r in table.splitlines()]
    lines[:1] = [_plain_headings(r) for r in lines[:1]]
    if len(lines) < 3 or kind not in lines[0] or "name" not in lines[0]:
        return ""
    each = [(r[lines[0].index("name")], r[lines[0].index(kind)]) for r in lines[2:] if len(r) == len(lines[0])]
    if len(each) != len(lines) - 2 or not all(v in ("on", "off") for _n, v in each):
        return ""
    on, off = [n for n, v in each if v == "on"], [n for n, v in each if v == "off"]
    what = "HA 는" if kind == "ha" else "DRS 는"
    if not off or not on:
        return f"{what} 클러스터 {len(each)}개{' 모두' if len(each) > 1 else ''} {'켜져' if on else '꺼져'} 있습니다({', '.join((on or off)[:5])}{' 등' if len(each) > 5 else ''})."
    return f"{what} {', '.join(on[:5])}{' 등' if len(on) > 5 else ''} 에서 켜져 있고, {', '.join(off[:5])}{' 등' if len(off) > 5 else ''} 에서 꺼져 있습니다."


# "sc-fill01 어디 있어?", "sc-fill01 위치 알려줘". The caller looks the name up: a host's or a datastore's keeps its answer.
_WHERE = re.compile(rf"{_THAT}{_ONE}\s*(?:vm\s*)?(?:은|는|이|가)?\s*(?:지금\s*|현재\s*)?(?:어디(?:에|에서)?\s*(?:{_HAVE}|떠\s*{_HAVE}|돌고\s*{_HAVE}|올라가\s*{_HAVE})|(?P<spot>(?:의\s*)?위치)\s*(?:은|는|가|를)?\s*(?:어디(?:야|예요)?)?){_TELL}", re.I)


def where_of(request: Any) -> Tuple[str, str]:
    """(the name, the sentence to ask in its place); ("", "") for any other sentence."""
    m = _WHERE.fullmatch(_line(request))
    return (m.group("vm"), f"{m.group('vm')} {'사양' if m.group('spot') else '이 떠 있는 호스트 뭐야?'}") if m else ("", "")


# "sc-fill01 백업 돼 있어?": its sizes came, with no word on a backup.
_BACKED_UP = re.compile(rf"{_THAT}{_ONE}\s*(?:vm\s*)?(?:은|는|이|가|의)?\s*(?:최근\s*|마지막\s*)?백업\s*(?:은|는|이|가)?\s*(?:(?:잘\s*)?(?:돼|되어|되고|받고|하고)\s*{_HAVE}|(?:됐|되었|했)(?:어|나)요?|상태\s*(?:는|어때)?|여부(?:\s*확인)?|언제\s*(?:했|됐)(?:어|나|지)요?){_TELL}", re.I)
_A_PRODUCT = re.compile(r"(?:vcenter|vcsa|nsx|sddc|vcf|avi|esxi?|vsan|vks|ops|logs|vm|vms|db)(?:[-_ ]?(?:manager|mgr|server))?", re.I)
BACKUP_LINE = "백업돼 있는지는 이 서버가 읽지 않습니다(백업이 없다는 뜻은 아닙니다) — 백업 제품의 화면에서 확인해 주세요. 아래는 그 이름의 정보입니다."


def backed_up(request: Any) -> str:
    m = _BACKED_UP.fullmatch(_line(request))
    return m.group("vm") if m and not _A_PRODUCT.fullmatch(m.group("vm")) else ""


# "그 호스트 메모리는?" under one host's page: the REST record of a host has neither its memory nor its CPU. How much of it is used is Operations'.
_HOST_SIZE = re.compile(rf"(?:이|그|저|해당)\s*호스트\s*(?:의\s*)?(?:메모리|cpu|씨피유)(?:\s*(?:랑|이랑|하고|와|과)\s*(?:메모리|cpu|씨피유))?(?:\s*(?:용량|크기))?\s*(?:은|는|이|가)?\s*(?:얼마(?:야|예요|나\s*돼요?|인가요)?|몇\s*(?:gb|기가)(?:야|예요)?)?{_TELL}", re.I)


def host_size(request: Any) -> bool:
    return bool(_HOST_SIZE.fullmatch(_line(request)))


_DRS_ADVICE = re.compile(rf"{_THAT}(?:vsphere\s*)?drs\s*(?:의\s*)?(?:권장|추천|권고)\s*(?:사항|안|작업)?(?:\s*(?:이|가|은|는|을|를))?(?:\s*(?:목록|현황))?(?:\s*(?:{_HAVE}|뭐(?:야|가\s*{_HAVE})|몇\s*(?:개|건)(?:야|\s*{_HAVE})?))?{_TELL}", re.I)
# Only one that orders it done: "일일 점검 항목 알려줘" may be asked of the documents.
_DAILY_CHECK = re.compile(rf"(?:오늘\s*)?(?:일일|데일리|매일|아침|정기|일상)\s*점검\s*(?:항목|작업|리스트)?\s*(?:을|를)?\s*(?:좀\s*)?(?:돌려|실행\s*해|수행\s*해|진행\s*해|해)\s*(?:줘요?|주세요|줄래요?)\s*[?.!~]*", re.I)


# What a list was not cut by, for shapes vm_dropped.unread says nothing of. By the table it stands over.
_CUT_LINK = re.compile(rf"{_THAT}(?P<said>(?:(?:네트워크|v?nic|랜\s*카드|랜선)(?:\s*(?:어댑터|카드))?)\s*(?:이|가|에|은|는)?\s*(?:연결\s*(?:이|가)?\s*)?(?:끊긴|끊어진|끊겨\s*있는|안\s*된|안\s*붙은|안\s*돼\s*있는|해제된|되지\s*않은|빠진))\s*{_VM}{_LISTED}", re.I)
_SAME_IP = re.compile(rf"{_THAT}(?P<said>(?:(?:서로\s*)?(?:같은|동일한|똑같은)\s*(?:ip|아이피)(?:\s*주소)?\s*(?:를|을)?\s*(?:쓰는|사용하는|사용\s*중인|가진|갖고\s*있는)|(?:ip|아이피)(?:\s*주소)?\s*(?:가|이)?\s*(?:서로\s*)?(?:충돌\s*(?:하는|나는|난|된|한|중인|있는)?|중복\s*(?:된|되는|인)?|겹치는|겹친|똑같은|같은)))\s*{_VM}{_LISTED}", re.I)
_THERE = re.compile(rf"(?:그럼\s*|그러면\s*)?(?P<said>거기|그\s*곳|그\s*안|그\s*쪽)\s*(?:에|에는|엔|의)?\s*{_VM}(?:\s*(?:은|는|이|가)?\s*(?:뭐|뭐뭐|어떤\s*(?:거|것|게))\s*{_HAVE}{_TELL}|{_LISTED})", re.I)
_SE_VMS = re.compile(rf"(?:(?:avi|nsx\s*alb)\s*(?:의\s*)?)?(?P<said>se|서비스\s*엔진|service\s*engine)\s*{_VM}\s*(?:의\s*)?(?:정보|사양)?{_LISTED}", re.I)
_NOT_APPLIED = "문장의 '{}' 은(는) 조건으로 적용하지 않았습니다"


def over_a_list(request: Any, query: str) -> str:
    """The note over a list of VMs, "" for none. `query`: the sweep it is of, "" for the plain list."""
    text = _line(request)
    link = _CUT_LINK.fullmatch(text) if query == "vm_network" else None
    if link:
        return f"{_NOT_APPLIED.format(link.group('said'))} — 이 표에는 어댑터가 연결돼 있는지가 없습니다. VM 이름으로 \"<VM> 정보\" 를 물으면 NIC 마다의 연결 상태가 나옵니다."
    twice = _SAME_IP.fullmatch(text) if query == "vm_guest" else None
    if twice:
        return f"{_NOT_APPLIED.format(twice.group('said'))} — VM 과 IP 의 목록이고, 주소가 겹치는 VM 을 골라내지 않았습니다."
    there = _THERE.fullmatch(text) if not query else None
    if there:
        return f"{_NOT_APPLIED.format(there.group('said'))} — 어디인지 정할 수 없어 전체 VM 의 목록입니다. 호스트·클러스터·데이터스토어 이름을 함께 말해 주세요."
    se = _SE_VMS.fullmatch(text) if not query else None
    return f"{_NOT_APPLIED.format(se.group('said'))} — Avi 서비스 엔진은 \"Avi 서비스 엔진 목록\" 으로 물어 주세요." if se else ""


# ---- an answer that is about another thing ---------------------------------------------------
_APPLIANCE = re.compile(r"vcenter|vcsa|어플라이언스|appliance|브이센터|vami|이\s*서버|시스템", re.I)
_ELSEWHERE = re.compile(rf"{_ESX}|호스트|클러스터|(?<![a-z])clusters?(?![a-z])|(?<![a-z])hosts?(?![a-z])|{_VM}|데이터\s*스토어", re.I)


def of_the_appliance_alone(request: Any, op_id: Any) -> bool:
    """Whether the answer is the vCenter appliance's own health or clock, and the sentence asks of a host, a cluster or a VM ("ks-mgmt-cl01 메모리 …" was "green"),
    or its "24시간" is a length of time and not the time of day."""
    text, op = request if isinstance(request, str) else "", str(op_id or "")
    if _APPLIANCE.search(text):
        return False
    if op.startswith("get_api_appliance_health"):
        return bool(_ELSEWHERE.search(text))
    return op == "get_api_appliance_system_time" and bool(re.search(r"\d\s*시간(?!대)", text)) and not re.search(r"몇\s*시|시각|시계|현재\s*시간|지금\s*시간|ntp", text, re.I)


NOT_THE_APPLIANCE = "물으신 내용을 읽는 길이 이 서버에 없어 답하지 못했습니다. 대상(VM·호스트·클러스터·데이터스토어)과 알고 싶은 값을 함께 말해 주세요."
NO_BACKUP = "vCenter 파일 기반 백업의 기록이 0건입니다(백업 작업 목록이 비어 있음). 이 vCenter 의 관리 화면(VAMI)에서 실행된 백업만 여기에 나오고, VM 백업 제품의 기록은 이 서버가 읽지 않습니다."


# ---- the datastores of one host -----------------------------------------------------------------
# The whole sentence, as above: "로컬 데이터스토어와 vSAN 데이터스토어 용량", "로컬 포함 전체" were cut to the local ones because the word was in them.
_AND = r"(?:,|와|과|랑|이랑|하고|및)"
_LOCAL = re.compile(rf"(?:(?P<hosts>{_ESX}(?:\s*{_AND}?\s*{_ESX})*)\s*(?:호스트)?\s*(?:의|에서만|에만|에서|에)?\s*(?:(?:쓰는|사용하는|있는|연결된|붙은)\s*)?(?:전용\s*)?)?"
                    r"(?:로컬|(?<![a-z])local)\s*(?P<none>(?:이\s*)?아닌\s*)?(?:데이터\s*스토어|datastores?|스토리지|디스크)(?:\s*들)?\s*(?:(?:은|는|을|를|만|의)(?![가-힣]))?\s*(?P<out>빼고|제외(?:하고|한)|말고(?!\s*도)|(?:(?:이|가)\s*)?아닌(?=\s*(?:것|거)))?", re.I)
# What may stand behind it: the columns, an order, a bound, how many, and the words that ask for a list.
_OF_LIST = re.compile(r"\s*(?:(?:전체\s*)?(?:용량|크기)|사용(?:률|량)|사용\s*(?:공간|용량)|(?:여유|남은)\s*(?:공간|용량)?|공간|이름|합계|총합|총량"
                      r"|(?:가장|제일)?\s*(?:큰|작은|많은|적은|높은|낮은)(?:\s*(?:순서|순)(?:으로|대로)?)?|순(?:으로)?|(?:상위|하위|top)|\d+(?:\.\d+)?\s*(?:개|gb|tb|%|퍼센트)|이상(?:인)?|이하(?:인)?|초과(?:인)?|미만(?:인)?|넘는|안\s*되는|중(?:에서?)?"
                      r"|목록|리스트|현황|상태|몇\s*개(?:야|예요|인가요)?|있(?:어요?|나요?|는지)|얼마(?:야|예요|나)?|뭐가|좀|(?:보여|알려|찾아|정리해?)\s*(?:줘요?|주세요|줄래요?)|(?:확인|조회|정리)\s*해\s*(?:줘요?|주세요)|tb\s*로"
                      r"|(?:은|는|이|가|을|를|만|의|인)(?=\s|[?.!~]|$)|(?:것|거)(?:만)?(?=\s|[?.!~]|$)|[?.!~])", re.I)


class Local(NamedTuple):
    out: bool                                              # those are left out
    hosts: Tuple[str, ...] = ()                            # of these hosts alone


def _hosts_of(m: Optional["re.Match[str]"]) -> Tuple[str, ...]:
    return tuple(dict.fromkeys(h.lower() for h in re.findall(_ESX, m.group("hosts") or "", re.I))) if m else ()


def _local_of(text: str) -> Optional[Local]:
    m = _LOCAL.match(text)
    if not m or m.group("none") and m.group("out"):
        return None
    at = m.end()
    while at < len(text):
        word = _OF_LIST.match(text, at)
        if not word:
            return None
        at = word.end()
    return Local(bool(m.group("out") or m.group("none")), _hosts_of(m))


def local_asked(request: Any) -> Optional[Local]:
    """Whether a list of datastores is to be cut by which are one host's own, None for a sentence with any other word in it."""
    local, bounds = _local_and_bound(request)
    return local if bounds else _local_in_order(request)[0] or _local_of(_line(request))


# "로컬 데이터스토어 중 여유 100GB 이하": a bound in % was read and one in GB was not, and every local one "해당합니다".
_BOUND_OF = r"(?:(?P<free>(?:여유|남은|빈|가용)\s*(?:공간|용량)?)|(?P<used>사용\s*(?:량|공간|용량|중인\s*(?:공간|용량)))|(?P<size>(?:(?:전체|총)\s*)?(?:용량|크기)))"
_ROOM_BOUND = re.compile(rf"{_BOUND_OF}\s*(?:이|가|은|는)?\s*(?P<n>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>gi?b|ti?b|기가|테라|g|t)(?:\s*바이트)?\s*(?P<op>이상|이하|초과|미만|넘는|넘게|안\s*되는|보다\s*(?:적은|작은|많은|큰))(?:인|\s*남은)?", re.I)
_AND_BOUND = re.compile(rf"\s*(?:,|이고|이며|이면서|고|그리고)?\s*{_ROOM_BOUND.pattern.replace(_BOUND_OF, _BOUND_OF + '?')}", re.I)      # "500GB 이상 2TB 이하": of the same
_TURNED_AGAIN = re.compile(r"\s*(?:것|거)?\s*(?:들)?\s*(?:은|는|을|를|이|가)?\s*(?:빼고|뺀|제외|말고|아닌|않)")
_BOUND_OP = {"이상": ">=", "이하": "<=", "초과": ">", "넘는": ">", "넘게": ">", "미만": "<", "안되는": "<", "보다적은": "<", "보다작은": "<", "보다많은": ">", "보다큰": ">", "보다낮은": "<", "보다높은": ">"}
_STORE_WORD = re.compile(r"(?:(?:전체|모든)\s*)*(?:데이터\s*스토어|datastores?)(?:\s*들)?", re.I)


class RoomBound(NamedTuple):
    of: str                                                # "free", "used", "size"
    op: str
    gib: float


_SHARE_BOUND = re.compile(r"(?:(?P<used>사용\s*(?:률|율|량))|(?P<free>(?:여유|남은)\s*(?:율|비율|공간|용량)?))\s*(?:이|가|은|는)?\s*(?P<n>\d{1,3}(?:\.\d+)?)\s*(?:%|％|퍼센트|프로)\s*(?P<op>이상|이하|초과|미만|넘는|안\s*되는|보다\s*(?:적은|작은|낮은|많은|큰|높은))(?:인)?", re.I)
_LINK = re.compile(r"\s*(?:,|이고|이며|이면서|(?<![말빼하])고|그리고)?\s*\x00\s*(?:,|이고|이며|이면서|고|그리고)?\s*")


def mixes_share(request: Any) -> bool:
    """A bound in % and one in GB in one sentence: tools.infer_threshold takes the one for "여유" by the word of the other, so neither is its to read."""
    text = _line(request)
    return bool(re.search(r"\d\s*(?:gi?b|ti?b|기가|테라|g|t)(?:\s*바이트)?\s*(?:이상|이하|초과|미만|넘|안\s*되|보다)", text, re.I) and re.search(r"\d\s*(?:%|％|퍼센트|프로)", text))


# A bound in % alone. "여유 20% 이하" and "사용률 80% 이상" are tools.infer_threshold's; it took every other one for room: "80% 이상 찬 데이터스토어" gave the empty one.
_ONE_SHARE = (r"(?:(?:(?P<used>사용\s*(?:률|율|량|공간|용량))|(?P<free>(?:여유|남은|빈|가용|잔여)\s*(?:율|비율|공간|용량)?))\s*(?:이|가|은|는)?\s*)?(?P<n>\d{1,3}(?:\.\d+)?)\s*(?:%|％|퍼센트|프로)\s*"
              r"(?P<op>이상|이하|초과|미만|넘는|넘게|안\s*되는|보다\s*(?:적은|작은|낮은|많은|큰|높은))(?:인)?(?:\s*(?:(?P<filled>찬|차\s*있는|채워진|쓴|쓰는|사용한|사용된|사용\s*중인)|(?P<left>남은|비어\s*있는|빈))(?![가-힣]))?")
_SHARE = re.compile(_ONE_SHARE, re.I)
_AND_SHARE = re.compile(rf"\s*(?:,|이고|이며|이면서|고|그리고)?\s*{_ONE_SHARE}", re.I)
_TURNED_STORE = re.compile(r"\s*(?:데이터\s*스토어|datastores?)(?:\s*들)?\s*(?:은|는|을|를|이|가)?(?=\s*(?:빼고|뺀|제외|말고|아닌))", re.I)


def _whose(m: "re.Match[str]") -> str:
    return "used_pct" if m.group("used") or m.group("filled") else "free_pct" if m.group("free") or m.group("left") else ""


def _share_alone(text: str) -> Optional["re.Match[str]"]:
    """The bound in % of a sentence that infer_threshold reads wrong: one that does not say of what, or says it behind, a second one, or one turned round."""
    m = _SHARE.search(text) if _STORE_WORD.search(text) and not mixes_share(text) else None
    if not m:
        return None
    turned = vm_counts.TURNED_ROUND.search(text, m.end())
    if m.group("filled") or turned or _SHARE.search(text, m.end()):
        return m
    return m if not _whose(m) and not re.search(r"여유|남은|남아|빈|비어|가용|잔여|사용|free|used", text, re.I) else None


def reads_share(request: Any) -> bool:
    """Whether the % of the sentence is room_bounds' to read, or to say it is not read, and not infer_threshold's."""
    text = _line(request)
    return mixes_share(text) or _share_alone(text) is not None


def _never(bounds: Sequence[RoomBound]) -> bool:
    """"여유 500GB 이하 2TB 이상": two of one figure that nothing is inside of."""
    for of in {b.of for b in bounds}:
        low = max(((b.gib, b.op == ">") for b in bounds if b.of == of and b.op[0] == ">"), default=None)
        high = min(((b.gib, b.op != "<") for b in bounds if b.of == of and b.op[0] == "<"), default=None)
        if low and high and (low[0] > high[0] or low[0] == high[0] and (low[1] or not high[1])):
            return True
    return False


def _rest_of(left: str) -> Tuple[bool, Optional[Local]]:
    """(whether every word beside the bounds is known, whose datastores they are)."""
    left = " ".join(left.split())
    if re.search(r"\d\s*(?:gb|tb|%|퍼센트)|이상|이하|초과|미만", left, re.I):
        return False, None
    local = _local_of(left)
    return local is not None or not (re.search(r"로컬|local", left, re.I) or not _STORE_WORD.search(left) or _OF_LIST.sub("", _STORE_WORD.sub(" ", left, count=1)).strip()), local


def _of_shares(text: str, m: "re.Match[str]") -> Tuple[Optional[Local], Tuple[RoomBound, ...]]:
    second = _AND_SHARE.match(text, m.end())
    end = (second or m).end()
    store = _TURNED_STORE.match(text, end)
    turned = vm_counts.TURNED_ROUND.match(text, store.end() if store else end)
    if turned and (second or _TURNED_AGAIN.match(text, turned.end())):
        return None, ()
    read, local = _rest_of(f"{text[:m.start()]} {'데이터스토어' if store and turned else ''} {text[turned.end() if turned else end:]}")
    if not read or local and local.out and not turned and re.search(r"(?:로컬|local).*(?:빼고|제외|말고)", text[end:], re.I):
        return None, ()                                    # "80% 이상 찬 로컬 데이터스토어 빼고": all but those, or the full ones that are not local
    first = _whose(m) or (_whose(second) if second else "") or "used_pct"
    bounds = []
    for b in filter(None, (m, second)):
        op = _BOUND_OP["".join(b.group("op").split())]
        bounds.append(RoomBound(_whose(b) or first, {">=": "<", "<": ">=", "<=": ">", ">": "<="}[op] if turned else op, float(b.group("n"))))
    return (None, ()) if _never(bounds) else (local, tuple(bounds))


def share_read_as(request: Any) -> str:
    """"데이터스토어 80% 이상" does not say of what: how it was read is said."""
    m = _share_alone(_line(request))
    return "%는 사용률로 읽었습니다." if m and not re.search(r"사용|여유|남은|남아|빈|비어|가용|잔여", _line(request)) and not _whose(m) and room_bounds(request) else ""


def _local_and_bound(request: Any) -> Tuple[Optional[Local], Tuple[RoomBound, ...]]:
    """Both read off one sentence: the bound is taken out first with the "빼고" behind it, and what is left says which datastores. Read apart, a bound that only one of
    the two knew ("1테라 이상") listed the vSAN one as local. (None, None) where any other word, a second bound, or a "로컬" not read is left."""
    text = _line(request)
    m = _ROOM_BOUND.search(text)
    if not m:
        alone = _share_alone(text)
        return _of_shares(text, alone) if alone else (None, ())
    share = _SHARE_BOUND.search(text) if mixes_share(text) else None
    if share:                                              # "사용률 50% 이하이고 여유 1TB 이상": the share is taken out, whose it is said right before it
        around = _LINK.sub(" ", f"{text[:share.start()]} \x00 {text[share.end():]}").replace("\x00", " ")
        if vm_counts.TURNED_ROUND.match(text, share.end()) or vm_counts.TURNED_ROUND.search(text, m.end()):
            return None, ()                                # of which of the two, or of both
        local, bounds = _local_and_bound(around)
        of = "used_pct" if share.group("used") else "free_pct"
        return (local, (*bounds, RoomBound(of, _BOUND_OP["".join(share.group("op").split())], float(share.group("n"))))) if bounds else (None, ())
    if mixes_share(text):
        return None, ()
    second = _AND_BOUND.match(text, m.end())
    end = (second or m).end()
    turned = vm_counts.TURNED_ROUND.match(text, end)
    if turned and (second or _TURNED_AGAIN.match(text, turned.end())):
        return None, ()                                    # what is outside of two bounds is not one list, and "아닌 것 말고" is not one turn
    read, local = _rest_of(f"{text[:m.start()]} {text[turned.end() if turned else end:]}")
    if not read:
        return None, ()
    first, bounds = next(k for k in ("free", "used", "size") if m.group(k)), []
    for b in filter(None, (m, second)):
        op = _BOUND_OP["".join(b.group("op").split())]
        size = float(b.group("n").replace(",", "")) * (1024 if b.group("unit").lower()[0] in "t테" else 1)
        bounds.append(RoomBound(next((k for k in ("free", "used", "size") if b.group(k)), first), {">=": "<", "<": ">=", "<=": ">", ">": "<="}[op] if turned else op, size))
    return (None, ()) if _never(bounds) else (local, tuple(bounds))


def room_bounds(request: Any) -> Tuple[RoomBound, ...]:
    """The bounds a list of datastores is cut by: in GB or TB, one or two, and one in % beside them."""
    return _local_and_bound(request)[1]


def room_bound(request: Any) -> Optional[RoomBound]:
    """The bound of a sentence that has one alone."""
    bounds = room_bounds(request)
    return bounds[0] if len(bounds) == 1 else None


def not_applied_line(request: Any) -> str:
    """A figure in GB or TB with a bound beside it that the list was not cut by: the list alone read as what fits it. Said, with a
    "로컬" that was not read either; "" where there is none."""
    text = _line(request)
    lost = bool(re.search(r"\d\s*(?:gi?b|ti?b|기가|테라|g|t)(?![a-z])", text, re.I) and re.search(r"이상|이하|초과|미만|넘|안\s*되|보다|~|사이", text)) and not room_bounds(text)
    share = reads_share(text) and not mixes_share(text) and not room_bounds(text)
    both = "로컬·" if re.search(r"로컬|(?<![a-z])local(?![a-z])", text, re.I) and local_asked(text) is None else ""
    if share:
        return f"문장의 {both}비율(%) 조건은 읽지 못했거나 함께 맞을 수 없어 적용하지 않았습니다."
    if lost:
        return f"문장의 {both}용량 조건은 읽지 못했거나 함께 맞을 수 없어 적용하지 않았습니다." if len(_ROOM_BOUND.findall(text)) + len(_SHARE_BOUND.findall(text)) > 1 or _AND_BOUND.search(text, getattr(_ROOM_BOUND.search(text), "end", lambda: len(text))()) else \
            f"문장의 {both}용량 조건은 읽지 못해 적용하지 않았습니다."
    # "esx08 에서 가장 여유 있는 로컬 데이터스토어", "로컬 빼고 가장 여유 있는 데이터스토어": every datastore came with no word of it.
    if both and (re.search(r"가장|제일", text) or re.search(r"(?:로컬|local)\s*(?:데이터스토어\s*)?(?:를|을|은)?\s*(?:빼고|제외|말고|(?:이\s*)?아닌)", text, re.I)):
        return f"문장의 '{'·'.join([*re.findall(_ESX, text, re.I), '로컬'])}' 은(는) 조건으로 적용하지 않았습니다."
    return ""


def within_room(rows: Sequence[Any], bound: RoomBound) -> Tuple[List[Any], int]:
    """(the datastores inside the bound, how many gave no such figure)."""
    def figure(r: Any) -> Optional[float]:
        cap, free = (r.get("capacity"), r.get("free_space")) if isinstance(r, dict) else (None, None)
        if not isinstance(cap, (int, float)) or not isinstance(free, (int, float)):
            got = {"free": free, "size": cap}.get(bound.of)
        elif bound.of.endswith("_pct"):
            return (round(100 * free / cap, 1) if bound.of == "free_pct" else round(100 - round(100 * free / cap, 1), 1)) if cap else None      # as the table says it
        else:
            got = {"free": free, "size": cap, "used": cap - free}[bound.of]
        return got / 1024 ** 3 if isinstance(got, (int, float)) else None
    inside = {"<": lambda x: x < bound.gib, "<=": lambda x: x <= bound.gib, ">": lambda x: x > bound.gib, ">=": lambda x: x >= bound.gib}[bound.op]
    each = [(r, figure(r)) for r in rows]
    return [r for r, f in each if f is not None and inside(f)], sum(1 for _r, f in each if f is None)


_FREE_TOTAL = re.compile(rf"(?:전체\s*|로컬\s*)?데이터\s*스토어\s*(?:의\s*)?(?:전체\s*)?(?:여유|남은)\s*(?:공간|용량)?\s*(?:합계|총합|총량)(?:\s*(?:을|를|은|는|이))?(?:\s*(?:tb|테라)\s*(?:로|단위로)?)?(?:\s*얼마(?:야|예요|나\s*돼)?)?{_TELL}", re.I)


def free_total(rows: Sequence[Any], request: Any) -> str:
    """The sum "데이터스토어 여유 공간 합계" asks for, of every row there is and not of those that fit the answer; "" for any other sentence."""
    if not _FREE_TOTAL.fullmatch(_line(request)) or not rows:
        return ""
    got = [r["free_space"] / 1024 ** 4 if isinstance(r.get("free_space"), (int, float)) else r["free_GB"] / 1024 for r in rows
           if isinstance(r, dict) and (isinstance(r.get("free_space"), (int, float)) or isinstance(r.get("free_GB"), (int, float)))]
    if not got:
        return "데이터스토어의 여유 공간을 읽지 못해 합계를 낼 수 없습니다."
    return f"데이터스토어 {len(got)}개의 여유 공간 합계는 약 {sum(got):.1f} TiB 입니다." + (f" {len(rows) - len(got)}개는 여유 공간을 읽지 못해 합계에 없습니다." if len(got) < len(rows) else "")


# "제일 큰 데이터스토어", "여유 공간 많은 데이터스토어 3개" (159, 12-29). The first says no quantity, so the only word left to sort by was the kind
# itself and the rows went by the id column `datastore`; the second says no "제일"/"순", so only its 3 was read and the three FULLEST came back. The
# sentence is matched whole and without its blanks: a "말고", a type, a line ("1TB 이상"), a period or a how-to is not this and keeps what it had.
_ROOM_OF = (r"(?:(?P<free>(?:여유|남은|남아있는|빈|가용|잔여)(?:공간|용량)?|여유공간)|(?P<rate>사용률|사용율)|(?P<used>사용량|사용(?:공간|용량))|(?P<size>(?:전체|총)?용량|(?:전체)?크기|사이즈))(?:이|가|의)?")
_MOST = r"(?:가장|제일)"
_WITH_ROOM = ("있는", "로운", "넉넉한")                       # "가장 여유 있는", "여유로운": of the room alone. "여유 없는" keeps the fullest first, as it was
_WAY = r"(?:(?P<down>큰|많은|높은|있는|로운|넉넉한)|(?P<up>작은|적은|낮은|부족한))"
_STORES = r"데이[터타]스토어(?:들)?"
_ROOM_TAIL = (r"(?:상위)?(?:\d{1,3}개)?(?:만)?(?:은|는|이|가|을|를)?(?:목록|리스트)?(?:을|를)?(?:전부|모두|전체|다)?(?:뭐(?:야|예요|지|가있(?:어|나)요?)|무엇인가요|어디(?:야|예요|지|인가요)|어느거야|있어요?)?"
              r"(?:좀)?(?:(?:알려|보여|찾아|뽑아)(?:줘요?|주세요|줄래요?)|(?:확인|조회|정렬|정리)(?:해(?:줘요?|주세요))?)?[?.!~]*")
_DATASTORE_ORDER = [re.compile(p, re.I) for p in (
    rf"(?:지금|현재)?{_MOST}?(?:{_ROOM_OF})?{_MOST}?{_WAY}{_STORES}{_ROOM_TAIL}",
    rf"(?:지금|현재)?{_STORES}(?:중(?:에서?)?|의)?{_MOST}?(?:{_ROOM_OF})?{_MOST}?{_WAY}(?:거|것|게|건|곳|데|(?:순서|순)(?:으로|대로|로)?){_ROOM_TAIL}",
    r"(?:(?:what|which)(?:is|are)|(?:showme|list|show|find))?(?:the)?(?:top)?(?:\d{1,3})?(?:(?P<down>biggest|largest)|(?P<up>smallest))(?:\d{1,3})?datastores?[?.!]*",
    r"(?:(?:what|which)(?:is|are)?|showme|list|show|find)?(?:the)?datastores?(?:with|has|have)(?:the)?(?:(?P<down>most)|(?P<up>least))(?P<free>free(?:space)?|space)[?.!]*",
)]


def datastore_order(request: Any) -> Tuple[str, bool]:
    """("free" | "rate" | "used" | "size", the largest first) for a sentence that only asks the datastores in that order; ("", False) for any other."""
    glued = re.sub(r"\s+", "", str(request or ""))
    if len(glued) > 80:
        return "", False
    for shape in _DATASTORE_ORDER:
        found = shape.fullmatch(glued)
        if found is None:
            continue
        said = found.groupdict()
        what = next((k for k in ("free", "rate", "used", "size") if said.get(k)), "")
        way = said.get("down") or said.get("up")
        if not what and way not in ("큰", "작은") and not way.isascii():
            return "", False                               # "제일 많은 데이터스토어": of what, it does not say
        if way in ("부족한", *_WITH_ROOM) and what != "free" or what == "size" and way == "적은":
            return "", False                               # "용량 부족한 데이터스토어" is one short of room, not a small one: the fullest first, as it was
        return what or "size", bool(said.get("down"))
    return "", False


def _local_in_order(request: Any) -> Tuple[Optional[Local], Tuple[str, bool]]:
    """"가장 여유 있는 로컬 데이터스토어", "esx09 로컬 데이터스토어 중 가장 여유 있는 것": whose they are, and the order of the sentence without that."""
    text = _line(request)
    m = _LOCAL.match(text)
    if m and (m.group("out") or m.group("none")):
        return None, ("", False)
    plain = f"데이터스토어 {text[m.end():]}" if m else re.sub(r"(?:로컬|(?<![a-z])local)\s*(?=데이터스토어|datastore)", "", text, count=1, flags=re.I)
    order = datastore_order(plain) if plain != text else ("", False)
    return (Local(False, _hosts_of(m)), order) if order[0] else (None, order)


def order_asked(request: Any) -> Tuple[str, bool]:
    """datastore_order, of the local ones too."""
    order = datastore_order(request)
    return order if order[0] else _local_in_order(request)[1]


def in_datastore_order(rows: Sequence[Any], what: str, largest_first: bool) -> List[Any]:
    """The rows in the order asked, by the bytes (two of "3577 GB" are not one size); a row without the figures goes last."""
    def figure(row: Any) -> Optional[float]:
        cap, free = (row.get("capacity"), row.get("free_space")) if isinstance(row, dict) else (None, None)
        if not isinstance(cap, (int, float)) or what != "size" and not isinstance(free, (int, float)):
            return None
        return {"size": cap, "free": free, "used": cap - (free or 0), "rate": (cap - (free or 0)) / cap if cap else 0.0}[what]
    known = [(figure(r), r) for r in rows]
    return ([r for _, r in sorted(((f, r) for f, r in known if f is not None), key=lambda fr: fr[0], reverse=largest_first)]
            + [r for f, r in known if f is None])


# ---- a sum over every VM, or over the hosts, and vCPUs against cores (sweep of 12-29) ----------------------
# "VM 총 메모리" and "클러스터 총 메모리" were the plain list with no sum, "esx10 에 있는 VM 들 vCPU 합이 물리 코어 대비 몇 배" every VM. The whole sentence, as above: how much
# is used ("총 메모리 사용량"), an order ("총 메모리 큰 VM"), a "말고" and a period keep the route they had.
_A_PLACE = r"(?P<place>(?!(?:vms?|v?cpus?|esxi?|vcenter|vsphere|vsan|hosts?|clusters?|total)(?![A-Za-z0-9_.-]))[A-Za-z0-9][A-Za-z0-9_.-]*)"
_AT_PLACE = rf"(?:{_A_PLACE}\s*(?:(?P<as>호스트|클러스터)(?!\s*별))?\s*(?:의|에서|에)?\s*(?:(?:있는|올라간|올라가\s*있는|떠\s*있는|돌아가는)\s*)?)?"
_IN_ALL = r"(?:(?:vcenter|vsphere)\s*(?:의|에\s*있는|에서)?\s*)?(?:(?:전체|모든)\s*)?"
_OF_VMS = rf"(?:(?:전원\s*(?:이\s*)?)?(?P<power>켜진|꺼진|켜져\s*있는|꺼져\s*있는)\s*)?(?P<vms>{_VM})\s*(?:의|에)?\s*(?:(?:할당|배정)(?:된|한)\s*)?"
_OF_PLACES = r"(?P<kind>(?:esxi\s*)?호스트|클러스터)(?:\s*들)?\s*(?:의)?\s*"
_ADDED_UP = r"합계|총합|총량|총계|합"
_TOTAL = re.compile(rf"{_THAT}{_AT_PLACE}{_IN_ALL}(?:{_OF_VMS}|{_OF_PLACES})?(?:(?P<first>총)\s*)?(?:물리\s*)?(?:할당\s*)?(?P<what>메모리|v?cpu(?:\s*코어)?|코어)\s*(?:할당)?\s*(?P<size>용량|크기|개수|갯수|량|수)?"
                    rf"\s*(?:의\s*)?(?P<last>{_ADDED_UP})?\s*(?:은|는|이|가|을|를)?\s*(?:얼마(?:야|예요|나\s*돼요?|인가요)?|몇\s*(?:개|gb|기가|코어)?\s*(?:야|예요|인가요|인지)?)?{_TELL}", re.I)
_AGAINST_CORES = re.compile(
    rf"{_THAT}{_AT_PLACE}{_IN_ALL}(?:{_OF_PLACES}(?:에\s*)?(?:있는\s*)?)?(?:{_VM}\s*(?:의\s*)?)?(?:할당(?:된|한)\s*)?"
    rf"(?:v?cpu\s*(?:할당)?\s*(?:개수|수|량)?\s*(?:의\s*)?(?:{_ADDED_UP})?\s*(?:이|가|은|는)?\s*(?:대|:|/)?\s*(?:물리\s*(?:cpu\s*)?(?:코어|cpu)|p-?cpu|코어)\s*(?:수|개수)?\s*(?:의|에)?\s*(?:대비\s*)?(?:몇\s*배|비율|배수)"
    r"|v?cpu\s*(?:의\s*)?(?:오버\s*커밋(?:먼트)?|over-?commit(?:ment)?)\s*(?:비율|률|율|배수|정도|ratio)?)"
    rf"\s*(?:은|는|이|가|을|를)?\s*(?:(?:몇\s*배|얼마)(?:나\s*돼|야|예요|인가요|인지|이야|나\s*되는지)?|야|예요|인가요|인지|이야)?{_TELL}", re.I)


class Sum(NamedTuple):
    what: str                                              # "memory", "cpu" (vCPUs of VMs, cores of hosts), "ratio"
    of: str                                                # "vm", "host", "cluster", "" for what the place is
    place: str = ""
    power: str = ""                                        # "켜진", "꺼진"


def sum_asked(request: Any) -> Optional[Sum]:
    """What a sentence wants added up, None for any other."""
    text = _line(request)
    m = _AGAINST_CORES.fullmatch(text)
    if m:
        kind = m.group("as") or m.group("kind") or ""
        return Sum("ratio", "cluster" if kind == "클러스터" else "host" if kind else "", m.group("place") or "")
    m = _TOTAL.fullmatch(text)
    if not m or not (m.group("first") or m.group("last")):
        return None
    said, kind = m.group("what").lower(), m.group("as") or m.group("kind") or ""
    what = "memory" if said == "메모리" else "cpu"
    if said == "cpu" and m.group("size") in ("용량", "크기", "량") and not m.group("vms"):
        return None                                        # "클러스터 총 CPU 용량" is in GHz, not in cores
    power = (m.group("power") or "")[:1]
    power = f"{power}진" if power else ""
    if m.group("vms") or said == "vcpu":                   # only a VM has vCPUs
        return Sum(what, "vm", m.group("place") or "", power) if m.group("vms") or not m.group("kind") else Sum("vcpu", "cluster" if kind == "클러스터" else "host", m.group("place") or "")
    if not (kind or m.group("place")):
        return None                                        # "총 메모리": of the VMs or of the hosts, it does not say
    return Sum(what, "cluster" if kind == "클러스터" else "host" if kind else "", m.group("place") or "")


def _amount(rows: Sequence[Row], key: str) -> str:
    got = sum(r[key] for r in rows if isinstance(r.get(key), (int, float)))
    return f"{got:,}개" if key == "cpu" else f"{got / 1024:,.1f}".removesuffix(".0") + " GiB "      # said right before 입니다


def _lacking(rows: Sequence[Row], key: str, of: str) -> str:
    n = sum(1 for r in rows if not isinstance(r.get(key), (int, float)))
    return f" {of} {n}대는 크기를 읽지 못해 합계에 없습니다." if n else ""


def vms_total_line(kind: str, vms: Sequence[Row], templates: int, power: str = "", where: str = "") -> str:
    """`vms`: {"on", "off", "cpu", "memory" in MiB}, templates not among them; `templates` is how many were left out."""
    rows = [r for r in vms if r.get("on" if power == "켜진" else "off")] if power else list(vms)
    what = "vCPU" if kind == "cpu" else "메모리"
    who = f"{where + ' 에 있는 ' if where else ''}{power + ' ' if power else '전체 ' if not where else ''}VM {len(rows)}대"
    if not rows:
        return f"{where + ' 에 ' if where else ''}{power + ' ' if power else ''}VM 이 없습니다."
    if not any(isinstance(r.get(kind), (int, float)) for r in rows):
        return f"{who}의 {what} 크기를 읽지 못해 합계를 낼 수 없습니다."
    on = [r for r in rows if r.get("on")]
    part = "" if power else f" 꺼진 VM 도 센 값이고, 켜진 VM {len(on)}대만은 {_amount(on, kind)}입니다."
    return (f"{who}에 할당된 {what} 합계는 {_amount(rows, kind)}입니다.{part}{f' 템플릿 {templates}대는 뺐습니다.' if templates else ''}"
            f" 실제 사용량이 아니라 할당한 크기입니다.{_lacking(rows, kind, 'VM')}")


def hosts_total_line(kind: str, hosts: Sequence[Row], clusters: Sequence[str] = (), where: str = "") -> str:
    """`hosts`: {"name", "cluster", "cpu" cores, "memory" in MiB, "lost"}. `clusters`: said one by one."""
    what = "물리 CPU 코어" if kind == "cpu" else "물리 메모리"
    if not any(isinstance(r.get(kind), (int, float)) for r in hosts):
        return f"{where or '호스트'} 의 {what} 크기를 읽지 못해 합계를 낼 수 없습니다."
    each = [(c, [h for h in hosts if h.get("cluster") == c]) for c in clusters]
    who = f"{where} {'호스트' if len(hosts) == 1 and first_part(where) == first_part(str(hosts[0].get('name'))) else f'클러스터의 호스트 {len(hosts)}대'}" if where else \
        f"{f'클러스터 {len(clusters)}개의 ' if clusters else ''}호스트 {len(hosts)}대"
    lost = sum(1 for h in hosts if h.get("lost"))
    split = f" ({', '.join(f'{c} {_amount(rows, kind).strip()}·호스트 {len(rows)}대' for c, rows in each[:8])}{' 등' if len(each) > 8 else ''})" if len(each) > 1 else ""
    return (f"{who}의 {what} 합계는 {_amount(hosts, kind)}입니다{split}. 장착된 전체 크기이고, 사용량이나 VM 에 할당한 크기가 아닙니다."
            f"{' 하이퍼스레딩은 세지 않았습니다.' if kind == 'cpu' else ''}{f' 연결이 끊긴 호스트 {lost}대도 넣은 값입니다.' if lost else ''}{_lacking(hosts, kind, '호스트')}")


def first_part(name: str) -> str:
    return name.lower().split(".")[0]


def ratio_line(where: str, vms: Sequence[Row], hosts: Sequence[Row]) -> str:
    """vCPUs given to the VMs there against the cores of its hosts; not a number where one side was not read whole."""
    cores = [h.get("cpu") for h in hosts]
    if not hosts or not all(isinstance(c, int) and c > 0 for c in cores):
        return f"{where} 의 물리 코어 수를 읽지 못해 몇 배인지 계산할 수 없습니다."
    if not vms:
        return f"{where} 에는 VM 이 없습니다(물리 코어 {sum(cores)}개)."
    if any(not isinstance(r.get("cpu"), int) for r in vms):
        return f"{where} 에 있는 VM 가운데 vCPU 수를 읽지 못한 것이 있어 몇 배인지 계산할 수 없습니다."
    on, lost = [r for r in vms if r.get("on")], sum(1 for h in hosts if h.get("lost"))
    def times(rows: Sequence[Row]) -> Tuple[int, str]:
        n = sum(r["cpu"] for r in rows)
        return n, f"{n / sum(cores):.2f}".rstrip("0").rstrip(".")
    (n, x), (n_on, x_on) = times(vms), times(on)
    return f"{where} 에 있는 VM {len(vms)}대의 vCPU 합계 {n}개는 물리 코어 {sum(cores)}개의 {x}배입니다(켜진 VM {len(on)}대만은 {n_on}개, {x_on}배)." + (f" 연결이 끊긴 호스트 {lost}대의 코어도 넣은 값입니다." if lost else "")


RATIO_BASIS = "템플릿과 하이퍼스레딩은 세지 않았고, 할당한 개수의 비율이지 CPU 사용률이 아닙니다."


# "호스트별 vCPU 오버커밋", "클러스터별 총 메모리", "호스트별 VM 메모리 합계": the same sums, a row each. They were the list of hosts with no figure in it.
_EACH = re.compile(rf"{_THAT}(?:(?:전체|모든|각)\s*)?(?:esxi\s*)?(?P<per>호스트|클러스터)\s*별(?:로|\s*의)?\s*(?P<rest>\S.*)", re.I)


def sums_by(request: Any) -> Tuple[str, str]:
    """("host" | "cluster", "ratio" | "vm_cpu" | "vm_memory" | "cpu" | "memory"), ("", "") for any other sentence."""
    m = _EACH.fullmatch(_line(request))
    asked = (sum_asked(f"{m.group('per')} {m.group('rest')}") or sum_asked(m.group("rest"))) if m else None
    if asked is None or asked.place or asked.power or asked.what in ("memory", "cpu") and asked.of == "cluster" and m.group("per") == "호스트":
        return "", ""
    what = "ratio" if asked.what == "ratio" else "vm_cpu" if asked.what == "vcpu" else f"vm_{asked.what}" if asked.of == "vm" else asked.what
    return ("host" if m.group("per") == "호스트" else "cluster"), what


_SUMS_SAID = {"ratio": ("vCPU 합계 ÷ 물리 코어", RATIO_BASIS), "vm_cpu": ("VM 에 할당된 vCPU 합계", "꺼진 VM 도 센 값이고 템플릿은 뺐습니다. 사용량이 아니라 할당한 크기입니다."),
              "vm_memory": ("VM 에 할당된 메모리 합계", "꺼진 VM 도 센 값이고 템플릿은 뺐습니다. 사용량이 아니라 할당한 크기입니다."),
              "cpu": ("물리 CPU 코어", "하이퍼스레딩은 세지 않았고, 사용량이 아니라 장착된 크기입니다."), "memory": ("물리 메모리", "사용량이나 VM 에 할당한 크기가 아니라 장착된 크기입니다.")}


def sums_table(per: str, what: str, places: Sequence[Tuple[str, Sequence[Row], Sequence[Row]]], room: int) -> Tuple[str, str]:
    """(the first line, the table) of `places` [(name, its VMs, its hosts)], the largest first; a figure not read whole is "-", and goes last. Rows past `room` characters are
    left off and said to be."""
    def total(rows: Sequence[Row], key: str) -> Optional[float]:
        got = [r.get(key) for r in rows]
        return sum(got) if all(isinstance(g, (int, float)) for g in got) else None
    def cell(v: Optional[float], key: str) -> str:
        return "-" if v is None else f"{v:,.0f}" if key == "cpu" else f"{v / 1024:,.1f}".removesuffix(".0")
    heads = {"ratio": ["VM 수", "vCPU 합계", "물리 코어", "배수", "켜진 VM 만의 배수"], "vm_cpu": ["VM 수", "vCPU 합계", "켜진 VM 만"], "vm_memory": ["VM 수", "메모리 합계(GiB)", "켜진 VM 만(GiB)"],
             "cpu": ["물리 코어"], "memory": ["물리 메모리(GiB)"]}[what]
    each = []
    for name, vms, hosts in places:
        on, key = [v for v in vms if v.get("on")], "memory" if what.endswith("memory") else "cpu"
        given, given_on, held = total(vms, key), total(on, key), total(hosts, key)
        if what == "ratio":
            times = [n / held if n is not None and held else None for n in (given, given_on)]
            each.append((times[0], [name, str(len(vms)), cell(given, key), cell(held, key), *("-" if t is None else f"{t:.2f}".rstrip("0").rstrip(".") for t in times)]))
        elif what.startswith("vm_"):
            each.append((given, [name, str(len(vms)), cell(given, key), cell(given_on, key)]))
        else:
            each.append((held, [name, *([str(len(hosts))] if per == "cluster" else []), cell(held, key)]))
    each.sort(key=lambda e: (e[0] is None, -(e[0] or 0), e[1][0]))
    if per == "cluster" and not (what == "ratio" or what.startswith("vm_")):
        heads = ["호스트 수", *heads]
    table = [f"| {'호스트' if per == 'host' else '클러스터'} | {' | '.join(heads)} |", "|" + "---|" * (len(heads) + 1)]
    size = len(table[0]) + len(table[1])
    for _v, row in each:
        line = f"| {' | '.join(row)} |"
        size += len(line) + 2
        if size > room and len(table) > 2:
            break
        table.append(line)
    shown, unread, lost = len(table) - 2, sum(1 for v, _ in each if v is None), sum(1 for _n, _v, hosts in places for h in hosts if h.get("lost"))
    title, basis = _SUMS_SAID[what]
    counted = f"{'호스트' if per == 'host' else '클러스터'} {len(each)}{'대' if per == 'host' else '개'}"
    return (f"{counted}의 {title}입니다(큰 순). {basis}"
            + (f" 길이 때문에 앞의 {shown}줄만 보였습니다." if shown < len(each) else "") + (f" '-' 는 읽지 못한 값입니다({unread}줄)." if unread else "")
            + (f" 연결이 끊긴 호스트 {lost}대도 넣은 값입니다." if lost and not what.startswith("vm_") else "")), "\n".join(table)
