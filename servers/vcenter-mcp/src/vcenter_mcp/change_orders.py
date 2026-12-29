"""A sentence that orders something changed ("VM 스냅샷 삭제해줘", "클러스터 만들어줘", "esx08 유지보수 모드로 바꿔줘").

This server only reads. Each of these was answered with the plain table of the thing it names, and nothing said that the order had not
been carried out (#1214): the notice was there for the power orders only. An allow-list, as docs/KOREAN-PHRASING-CHECKLIST.md asks for:
the order's verb ends its clause, and what stands right before it is something a vCenter has. "표로 만들어줘", "정렬 바꿔줘" and
"목록에서 빼줘" order the answer changed, not the vCenter, and "삭제해도 돼?", "삭제된 VM" order nothing. A word not listed here leaves the
answer as it was. Certificates, licences, alarms and upgrades have answers of their own and are not read here.
"""
from __future__ import annotations

import re
from typing import Iterable, List, Optional, Tuple

from . import plainask
from .objname import first_label

_GIVE = r"(?:줘요?(?![가-힣])|주세요|주십시오|주라(?![가-힣])|줄래요?|주실래요|주시겠\S*|(?:줄|주실)\s*수)"
# "삭제해" alone is an order too, but "삭제해?" asks.
_DO = (rf"\s*(?:좀\s*)?(?:(?:해|시켜)\s*{_GIVE}|(?:해라?|하세요|하십시오)(?=\s*[.!]*\s*$)|(?:을|를)?\s*부탁(?:해요?|드려요|드립니다|드릴게요|합니다)?(?![가-힣]))")
_CLAUSE_ENDS = r"\s*(?:있(?:어|나|을까|습니까|는지)요?|요)?\s*(?:$|[.!?~,;]|그리고)"
_NAME = r"(?<![a-z0-9_.-])(?=[\w.-]*[a-z])[a-z0-9](?=[\w.-]*[-_.\d])[\w.-]*(?<![-_.가-힣])"

_KIND = (r"(?:가상\s*머신|(?<![a-z0-9_.-])vms?(?![a-z])|호스트|데이터\s*(?:스토어|저장소)|네트워크|클러스터|데이터\s*센터|스냅샷|(?:스토리지|저장소)\s*정책|리소스\s*풀"
         r"|폴더|템플릿|포트\s*그룹|스위치|(?<![a-z])(?:vds|vss)|콘텐츠\s*라이브러리|(?:drs|선호도|어피니티)\s*규칙|(?:ntp|dns)\s*서버|사용자|계정|권한|역할|태그)")
# Of a machine or a datastore, and as well a column of the table ("메모리 추가해줘"): counted beside the thing it is part of.
_PART = r"(?:메모리|(?<![a-z])(?:v?cpu|nic)|코어|(?:가상\s*|하드\s*)?디스크|네트워크\s*어댑터|용량|크기)"
_SETTING = (r"(?:이름|설정|(?<![a-z])(?:drs|ha|evc|mtu|vlan)(?:\s*(?:설정|모드|값|id))?|(?:스토리지|저장소)\s*정책|포트\s*그룹|(?:ntp|dns)\s*서버(?:\s*(?:주소|설정))?|권한|역할"
            rf"|네트워크|{_PART})")
_PARTICLE = r"\s*(?:들)?\s*(?:을|를|만|도|은|는|이|가)?\s*$"

# What the order does to a thing, and what may stand right before it.
_VERBS = (
    ("whole", re.compile(rf"(?:(?:삭제|제거|폐기|복제|이동|마이그레이션|배포|등록|생성|추가|확장|축소|마운트|언마운트){_DO}|(?:지워|없애|날려|옮겨|되돌려)\s*{_GIVE}){_CLAUSE_ENDS}", re.I)),
    ("made", re.compile(rf"(?:만들어|찍어)\s*{_GIVE}{_CLAUSE_ENDS}", re.I)),
    ("sized", re.compile(rf"(?:(?:증설|확장|축소|할당){_DO}|(?:늘려|줄여|올려|낮춰)\s*{_GIVE}){_CLAUSE_ENDS}", re.I)),
    ("set", re.compile(rf"(?:(?:변경|수정|교체|전환|설정|조정|활성화|비활성화){_DO}|바꿔\s*{_GIVE}){_CLAUSE_ENDS}", re.I)),
)
_FILL = re.compile(r"(?:^|\s+)(?:좀|다시|지금|바로|당장|빨리|얼른|즉시|그냥|강제로|전부|모두|다|싹|같이|모든|전체|하나|새로|추가로|한\s*(?:대|개)|\d+\s*(?:대|개))(?:을|를|만|도)?\s*$")
_AMOUNT = r"\d+(?:\.\d+)?\s*(?:[kmgt]i?b?|기가(?:바이트)?|테라(?:바이트)?|개|코어|vcpus?|%)?"
_TO = re.compile(rf"\s*(?:(?:다른|새|저)\s*{_KIND}|{_KIND}|{_NAME}|{_AMOUNT})\s*(?:으)?로\s*$", re.I)
_BY = re.compile(rf"\s+{_AMOUNT}\s*(?:을|를|만큼|까지|더)?\s*$", re.I)
# "추가해줘" adds to the table as well ("VM 이름이랑 호스트 추가해줘", "옆에 호스트도 추가해줘"): the thing alone, or put into one that is named.
_ADDED_TO = re.compile(rf"\s*(?:(?:{_NAME}|{_KIND})\s*(?:{_KIND})?\s*(?:에|에다|에다가)(?=\s))?\s*(?:(?:분산|표준|가상|새(?:로운)?|vmfs|nfs|vsan)\s*)*", re.I)
_ADDED = re.compile(r"추가(?:(?!\s*(?:된|한|할)))", re.I)
# "데이터스토어 3개로 줄여줘": the rows of the answer. A machine's CPUs and disks are counted so too.
_ROWS_TO = re.compile(r"(?<![a-z0-9_.-])\d+\s*개?\s*(?:으)?로\s*$", re.I)
_COUNTED_PART = re.compile(rf"(?:(?<![a-z])(?:v?cpu|nic)|코어|디스크|어댑터){_PARTICLE}", re.I)
_AND_THEN = re.compile(r"(?:하|찾|보|고르|끄|멈추|종료하)(?:고|고\s*나서|아서|여서|은\s*(?:뒤|다음|후)에?|ㄴ\s*뒤)$|(?:해서|찾아서|골라서|한\s*(?:뒤|다음|후)에?|끈\s*(?:뒤|다음|후)에?)$")
# The answer is what is to be changed, or the sentence asks for a page, or the thing has a notice or an answer of its own.
_NOT_AN_ORDER = re.compile(r"목록|리스트|(?<!대)표(?!준)|차트|그래프|그림|보고서|리포트|정렬|기준|단위|순서|순으로|순서대로|별로|별\s|토폴로지|구성도|요약|영어|영문|한글|한국어|형식|양식|컬럼|항목|제목|화면|엑셀"
                           r"|파일|필터|조건|답변|문장|이력|내역|방법|절차|어떻게|(?<![가-힣])왜(?![가-힣])|알람|알림|경보|인증서|라이선스|라이센스|업그레이드|업데이트|패치"
                           r"|(?<![a-z])(?:list|table|chart|graph|report|sort|csv|excel|column|how|why|licen[sc]es?|certificates?|alarms?)(?![a-z])", re.I)
_ENGLISH_KIND = (r"(?:(?:virtual\s+machine|vm|(?:esxi?\s+)?host|datastore|network|cluster|data\s*center|snapshot|storage\s+polic(?:y|ie)|resource\s+pool|folder|template|port\s*group"
                 r"|(?:distributed\s+|standard\s+)?switch(?:e)?)s?)")
_POLITE = r"\s*(?:please\s+|(?:can|could|would|will)\s+you\s+(?:please\s+)?)?"
_ENGLISH = re.compile(rf"{_POLITE}(?:delete|remove|create|add|expand|extend|rename|clone|migrate|move|deploy)\s+(?:(?:the|a|an|all|this|that|these|those|new|old|my|our|every|vm)\s+)*"
                      rf"(?:{_ENGLISH_KIND}(?:\s+{_NAME})?|{_NAME}(?:\s+{_ENGLISH_KIND})?)(?:\s+(?:please|now))*\s*[.!?]*\s*", re.I)

# ---- maintenance mode ----
_MODE = r"(?:유지\s*(?:보수|관리)\s*(?:모드|상태)?|(?<![a-z])maintenance(?:\s*(?:mode|모드))?)"
_MAINTENANCE = re.compile(
    rf"{_MODE}\s*(?:(?:으)?로|에|를|을)?\s*(?:(?:좀|다시|지금|바로|당장|즉시)\s*)*(?:(?:바꿔|넣어|켜|꺼|풀어|걸어|돌려)\s*{_GIVE}|(?:변경|전환|진입|해제|종료|설정|적용|활성화|비활성화){_DO}"
    rf"|(?:들어가|진입하)게\s*(?:해\s*)?{_GIVE}){_CLAUSE_ENDS}|{_MODE}\s*에서\s*(?:(?:빼|꺼내)\s*{_GIVE}|(?:해제|제거){_DO}|(?:나오|나가|빠지)게\s*(?:해\s*)?{_GIVE}){_CLAUSE_ENDS}", re.I)
_MAINTENANCE_ENGLISH = re.compile(rf"{_POLITE}(?:(?:put|place|set|take|bring|move)\s+\S.*\s(?:in|into|to|out\s+of)\s+maintenance(?:\s+mode)?|(?:enter|exit|leave)\s+maintenance\s+mode\b.*)"
                                  r"(?:\s+(?:please|now))*\s*[.!?]*\s*", re.I)


# A datastore has a maintenance mode of its own: an order as well, and nothing the hosts' state answers.
_OF_A_DATASTORE = re.compile(r"데이터\s*(?:스토어|저장소)|(?<![a-z])datastores?(?![a-z])", re.I)
_OF_A_HOST = re.compile(r"호스트|(?<![a-z])(?:hosts?(?![a-z])|esx)", re.I)


def maintenance(request: str) -> bool:
    """Whether the sentence orders a host put into maintenance mode or taken out of it. The state is then what it is to become, and
    no filter: "esx08 유지보수 모드로 바꿔줘" was answered "전체 4대 중 0대가 해당합니다"."""
    text = request or ""
    return _orders_the_mode(text) and (not _OF_A_DATASTORE.search(text) or bool(_OF_A_HOST.search(text)))


def datastore_mode(request: str) -> bool:
    """"데이터스토어 rainbow-sr01-ds-01 유지보수 모드로 바꿔줘"."""
    return _orders_the_mode(request or "") and not maintenance(request)


def _orders_the_mode(text: str) -> bool:
    order = _MAINTENANCE.search(text) if len(text) <= 200 else None
    if order is None:
        return bool(len(text) <= 200 and _MAINTENANCE_ENGLISH.fullmatch(text))
    if re.search(r"방법|절차|어떻게", text):
        return False                                       # "… 바꿔줘. 안 되면 해결 방법 알려줘": a page answers it
    # Its own clause: "VM 목록 보여주고 유지보수 모드로 바꿔줘" orders it all the same, and asked_beside has the rest.
    return not _NOT_AN_ORDER.search(re.split(r"[,.;!?]\s*|(?<=고)\s+", text[:order.start()])[-1] + order.group())


def _is_changed(before: str, how: str, name: str) -> bool:
    """Whether what stands before the verb is a thing of the vCenter that `how` can change."""
    before = " " + before.strip()
    while (cut := _FILL.sub("", before)) != before:
        before = cut
    if how != "made":
        to = _TO.search(before) or (_BY.search(before) if how == "sized" else None)
        if to:
            rows = _ROWS_TO.search(before)
            before = before[:to.start()]
            if rows and not _COUNTED_PART.search(before):
                return False
            if not before.strip():
                return bool(name) and how != "set"        # "esx09 로 바꿔줘": the question before it, asked of esx09
    if not before.strip():
        return bool(name) and how in ("whole", "sized")
    thing = re.search(rf"(?:{_KIND}|{_NAME}){_PARTICLE}", before, re.I)
    if how == "made":
        return bool(re.search(_KIND + _PARTICLE, before, re.I))
    if how == "whole" and (thing or _AND_THEN.search(before) and re.search(rf"{_KIND}|{_NAME}", before, re.I)):
        return True
    if how == "sized" and re.search(rf"(?:{_PART}|데이터\s*스토어|클러스터){_PARTICLE}", before, re.I):
        return True
    of = re.search(_SETTING + _PARTICLE, before, re.I)
    if how == "whole":
        # A disk is added to a machine that is named; "메모리 추가해줘" is as well a column of the table.
        part = re.search(_PART + _PARTICLE, before, re.I)
        return bool(part and re.search(rf"{_NAME}|(?:{_KIND})\s*에\s", before[:part.start()] + " ", re.I))
    if not of:
        return False
    return bool(name or re.search(rf"{_KIND}|{_NAME}|(?<![a-z])(?:drs|ha|evc)(?![a-z])|(?:ntp|dns)\s*서버", before if how == "set" and not re.search(
        rf"네트워크{_PARTICLE}|포트\s*그룹{_PARTICLE}", before) else before[:of.start()], re.I))


def ordered(request: str, name: str = "") -> bool:
    """Whether the sentence orders something of the vCenter changed. `name`: the object the call names ("삭제해줘" with name=web-01).
    The power orders are read elsewhere (tools.order_refused)."""
    text = request or ""
    if len(text) <= 300 and _orders_the_mode(text):
        return True
    if len(text) > 300 or _NOT_AN_ORDER.search(text):
        return False
    if _ENGLISH.fullmatch(text):
        return True
    return any(_is_changed(re.split(r"[.!?;]\s", text[:m.start()])[-1], how, name) for how, verb in _VERBS for m in verb.finditer(text)
               if not (_ADDED.match(m.group()) and _added_to_the_table(re.split(r"[.!?;]\s", text[:m.start()])[-1])))


def _added_to_the_table(before: str) -> bool:
    while (cut := _FILL.sub("", before)) != before:
        before = cut
    thing = re.search(rf"(?:{_KIND}|{_NAME}|{_PART}){_PARTICLE}", before, re.I)
    return bool(before.strip()) and not (thing and _ADDED_TO.fullmatch(before[:thing.start()]) and not (re.search(r"도\s*$", before)))


def subject(request: str, name: str = "") -> str:
    """The object an order names first ("web-01 을 esx09 로 옮겨줘" -> "web-01"), "" when it names none."""
    if name:
        return name.strip()
    return next((m.group() for m in re.finditer(_NAME, request or "", re.I) if not plainask._NO_NAME.fullmatch(m.group())
                 or plainask._HOST_BY_NUMBER.fullmatch(m.group())), "")


# ---- the answer to an order on maintenance mode: what the hosts are in now ----
# A word that is no name's shape is one only right before the mode ("apollo 유지보수 모드로 바꿔줘"), not "vSAN 데이터 유지하면서 …".
_BEFORE_THE_MODE = re.compile(rf"(?<![a-z0-9_.-])([a-z][a-z0-9_.-]*)\s*(?:호스트\s*)?(?:들)?\s*(?:를|을|은|는|도|만)?\s*{_MODE}", re.I)
_NO_HOST = re.compile(r"(?:esxi?|hosts?|vms?|vcenter|vsan|vsphere|drs|ha|vmotion|maintenance|in|into|to|of|the|all|this|that|enter|exit|leave)", re.I)


def hosts_named(names: Iterable[str], request: str, name: str = "") -> Tuple[List[str], List[str]]:
    """(the hosts the order names, the words it names that are no host's), by the whole name or its first label."""
    known = {}
    for host in names:
        for key in {host.lower(), first_label(host).lower()}:
            known.setdefault(key, []).append(host)
    found, unknown = [], []
    shaped = {m.group().lower() for m in re.finditer(_NAME, request or "", re.I) if not plainask._NO_NAME.fullmatch(m.group()) or plainask._HOST_BY_NUMBER.fullmatch(m.group())}
    shaped |= {w.lower() for w in _BEFORE_THE_MODE.findall(request or "") if not _NO_HOST.fullmatch(w)} | {name.strip().lower()}
    words = [w.rstrip(".-_") for w in re.findall(r"[a-z0-9][a-z0-9_.-]*", request or "", re.I)]
    for word in dict.fromkeys([name.strip(), *words]):
        hit = known.get(word.lower(), []) if word else []
        if hit:
            found += [h for h in hit if h not in found]
        elif word and word.lower() in shaped:
            unknown.append(word)
    return found, unknown


_ASKS = re.compile(r"보여|알려|확인|조회|점검|찾아|몇|어디|어느|얼마|뭐|무엇|목록|(?:있|되|돼|괜찮|가능)\S*\s*\?|(?<![a-z])(?:show|list|tell|what|which|how)(?![a-z])", re.I)


def asked_beside(request: str) -> str:
    """What the sentence asks beside the order on maintenance mode ("… 바꿔줘, 영향받는 VM 알려줘"), "" when nothing."""
    order = _MAINTENANCE.search(request or "")
    if not order:
        return ""
    before = re.split(r"[,.;!?]\s*|(?<=고)\s+", request[:order.start()])[:-1]      # the last piece is the order's own object
    parts = [p.strip(" ,.;!?") for p in [*before, re.sub(r"^\s*(?:그리고|그\s*다음에?|또)\s*", "", request[order.end():].lstrip(" ,.;!?"))]]
    return ", ".join(p for p in parts if _ASKS.search(p))[:80]


_LINK = {"connected": "연결됨", "disconnected": "연결 끊김", "notresponding": "응답 없음"}


def state_line(host: str, in_maintenance: Optional[bool], link: str) -> str:
    if in_maintenance is None:
        return f"{host}: 지금 유지보수 모드인지 읽지 못했습니다."
    said = _LINK.get(link.lower(), link)
    return f"{host}: 지금 유지보수 모드{'입니다' if in_maintenance else '가 아닙니다'}" + (f"({said})." if said else ".")
