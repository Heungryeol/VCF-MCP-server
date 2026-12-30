"""Sentences of the second 12-29 sweep (#1195, 158) that were answered with another thing, or matched nothing, though the answer was here.

Each is an allow-list of the **whole** sentence (docs/KOREAN-PHRASING-CHECKLIST.md): a word outside it -- a how-to, a time, "말고" -- and the
sentence goes on as it was.
"""
from __future__ import annotations

import re
from typing import Any, List, NamedTuple, Optional, Sequence

from .routes import tunnel_status_lookup

_I = re.IGNORECASE
_TELL = r"(?:\s*(?:좀\s*)?(?:(?:알려|보여|찾아)\s*(?:줘요?|주세요|줄래요?)|(?:확인|조회)\s*(?:해\s*(?:줘요?|주세요))?))?\s*[?？.!~]*\s*"
_HAVE = r"있(?:어요?|나요?|니|는지|습니까|을까요?)"
_FIRST = r"\s*(?:지금\s*|현재\s*|혹시\s*)?(?:nsx\s*(?:의\s*|에\s*)?)?"

_EDGE_DOWN = re.compile(rf"{_FIRST}(?:엣지|에지|edge)\s*(?:노드|nodes?)?\s*(?:중에서?|중|가|이)?\s*(?:다운\s*(?:된|돼\s*있는)?|down\s*(?:된|인)?|죽은|죽어\s*있는|내려간|내려가\s*있는|꺼진)\s*"
                        rf"(?:거|것|게|곳|애|노드)?\s*(?:이|가)?\s*{_HAVE}{_TELL}", _I)
_TEP = re.compile(rf"{_FIRST}tep\s*(?:간|끼리|사이)?\s*(?:의\s*)?(?:연결|통신|터널)\s*(?:에|이|은|는|상태(?:에|가|는)?)?\s*"
                  rf"(?:(?:문제|이상|장애)\s*(?:가|는|이|은)?\s*(?:{_HAVE}|없(?:어|나|는지)요?)|(?:끊긴|안\s*되는|다운된)\s*(?:거|것|게|곳|데)\s*{_HAVE}|상태|괜찮(?:아|나|은지)요?|정상(?:이야|인가|인지)?요?){_TELL}", _I)
# "정상인 노드만": the transport nodes, whose table says that this condition is not applied. Without the kind it matched nothing.
_FINE_NODES = re.compile(rf"{_FIRST}(?P<state>비정상|정상)\s*(?:인|적인)?\s*(?:(?P<edge>엣지|에지|edges?)|노드|nodes?)\s*(?:들)?\s*(?:만|은|을|를|이|가)?\s*(?:목록|리스트)?\s*(?:{_HAVE}|몇\s*[개대](?:야|\s*{_HAVE})?)?{_TELL}", _I)
_PRODUCT = re.compile(r"\s*nsx\s*[?？.!~]*\s*", _I)


class Known(NamedTuple):
    request: str
    lead: str = ""


def known_as(request: str) -> Optional[Known]:
    """The sentence this server already answers, for one that says the same in other words."""
    text = request or ""
    if len(text) > 120:
        return None
    if _PRODUCT.fullmatch(text):
        return Known("NSX 상태")
    m = _FINE_NODES.fullmatch(text)
    if m:
        return (Known(f"{m['state']}인 엣지 노드 보여줘") if m["edge"] else
                Known(f"{m['state']}인 트랜스포트 노드 보여줘", "노드는 NSX 의 트랜스포트 노드(호스트·엣지)로 읽었습니다. "))
    if _EDGE_DOWN.fullmatch(text):
        return Known("다운된 엣지 노드 있어?")
    if _TEP.fullmatch(text) and not tunnel_status_lookup(text):      # "TEP 터널 상태" has its answer
        return Known("BFD 터널 상태 보여줘", "TEP 사이의 연결은 터널 상태로 답합니다. ")
    return None


# ---- "1번 원인이 뭐야?" under a table of alarms ------------------------------------------------------------
_ORDINALS = {"첫": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}
_NTH = re.compile(rf"\s*(?:그럼\s*)?(?:(?P<n>\d{{1,2}})\s*번(?:\s*째)?|(?P<word>첫|두|세|네|다섯)\s*번\s*째)\s*(?:알람|경보|거|것|게|줄)?\s*(?:의|은|는)?\s*(?:발생\s*)?"
                  rf"(?:원인|이유|상세|설명|권장\s*조치)\s*(?:이|은|는|가|을|를)?\s*(?:뭐(?:야|예요|지|죠)|무엇(?:인가요?|이야))?{_TELL}", _I)


def nth_alarm(request: str) -> int:
    """The row "2번 원인이 뭐야?" asks about, 0 for any other sentence."""
    m = _NTH.fullmatch(request or "")
    return 0 if not m else int(m.group("n")) if m.group("n") else _ORDINALS[m.group("word")]


def alarm_question(rows: Sequence[Any], nth: int) -> str:
    """The question whose answer is that alarm's card, "" where the row says no node or event to ask by."""
    if not 0 < nth <= len(rows):
        return ""
    node, event = rows[nth - 1]
    return f"{node} 에서 발생한 {event} 알람 상세 보여줘" if node and event else ""


# ---- "어제 BGP 다운됐었어?" -----------------------------------------------------------------------------------
_PAST = re.compile(r"어제|그제|엊그제|그저께|지난|아까|새벽|어젯밤|간밤|\d\s*(?:시간|일|주|달|개월)\s*(?:전|간|동안|사이|이내)|최근|"
                   r"(?:된|한|긴|진|간|던|은)\s*적|(?:됐|되었|였|었|갔|겼|졌|났)었|이력|yesterday|last\s+(?:night|week|month|\d)|history", _I)


def of_the_past(request: str) -> bool:
    """Whether the sentence asks what was, and not what is. The table is of now, and "4개 중 4개 ESTABLISHED" read as "not yesterday either"."""
    return bool(_PAST.search(request or ""))


def past_bgp(head: str, youngest: str, drops: List[Any]) -> str:
    """The first line of the BGP table for such a sentence. `youngest`: how long the newest session has been up."""
    lost = sum(int(d) for d in drops if str(d).isdigit())
    line = f"지금 상태만 읽습니다 — 지난 때에 BGP 가 끊겼는지의 기록은 이 답에 없습니다. {head}."
    if youngest:
        line += f" 가장 최근에 맺어진 세션은 since {youngest} 로, 그보다 앞에는 끊겨 있었을 수 있습니다."
    return line + (f" NSX 가 센 누적 끊김(drops)은 합계 {lost}회이고 언제였는지는 주지 않습니다." if lost else "")


# ---- "거기 연결된 세그먼트" -------------------------------------------------------------------------------------
_THERE = re.compile(rf"\s*(?:그럼\s*)?(?P<said>거기|그\s*곳|(?:그|이|저|해당)\s*(?:게이트웨이|t[01]|tier-?[01]))\s*(?:에|에서|의)?\s*(?:(?:연결된|붙은|붙어\s*있는|달린|있는|물린)\s*)?세그먼트(?:들)?\s*(?:은|는|이|가|을|를)?"
                    rf"\s*(?:목록|리스트)?\s*(?:{_HAVE}|뭐(?:야|가\s*{_HAVE}|\s*{_HAVE})?|몇\s*개(?:야|\s*{_HAVE})?)?{_TELL}", _I)


def there_note(request: str) -> str:
    m = _THERE.fullmatch(request or "")
    return f" 문장의 '{m.group('said')}' 은(는) 조건으로 적용하지 않았습니다 — 어느 게이트웨이인지 정할 수 없어 전체 세그먼트입니다. 게이트웨이 이름을 함께 말해 주세요." if m else ""


# ---- "어제 NSX 알람" ---------------------------------------------------------------------------------------------
# The API gives when an alarm was last reported, not when it was raised, so the rows cannot be cut to the period: an old alarm still open is reported again today.
_N = r"(?:\d{1,4}|한|두|세|네|몇|a|the)"
_PERIOD = re.compile(rf"(?<![가-힣])(?:엊그제|그저께|그제|어젯\s*밤|어제|간밤|오늘|금일|(?:지지난|저저번|지난|저번|이번)\s*(?:주말|주(?![가-힣]*요일)|달|해|분기)|금주|전월|금월|작년|올해|일주일|"
                     rf"(?:최근|지난)\s*{_N}\s*(?:분|시간|일|주일?|개월|달)|{_N}\s*(?:시간|일|주|달|개월)\s*(?:전|동안|사이))|(?<![\d.가-힣])\d{{1,2}}\s*월(?:\s*\d{{1,2}}\s*일)?(?![가-힣]*요일)|"
                     rf"(?<![a-z])(?:yesterday|today|last\s+night|(?:last|past|this)\s+(?:{_N}\s+)?(?:hour|day|week|month|year)s?)(?![a-z])", re.I)
_CLOSED_TOO = re.compile(r"해결된|resolved|전체|모든|all ", re.I)            # as routes.refine_alarms: these keep the resolved ones


def alarms_of(request: str) -> str:
    """The first words of the alarm table for a sentence that says a period, "" for one that says none."""
    found = list(_PERIOD.finditer(request or ""))
    if not found:
        return ""
    kept = [m for m in found if not re.match(r"\s*(?:말고|빼고|제외)", request[m.end():])]          # "어제 말고 오늘 알람" is of today
    said = " ".join((kept or found)[0][0].split())
    if _CLOSED_TOO.search(request):
        return f"'{said}' 기간으로는 거르지 않았습니다 — last_reported 는 마지막으로 보고된 때이고, 발생한 때는 이 표에 없습니다. "
    return f"지금 열린 알람만 읽습니다 — '{said}' 기간으로는 거르지 않았고, 그사이 해결된 알람은 이 표에 없습니다(last_reported 는 마지막으로 보고된 때). "


def closed_too(request: str) -> bool:
    return bool(_CLOSED_TOO.search(request or ""))


# ---- "IDS 이벤트 있어?", "vDefend 알람" --------------------------------------------------------------------------------
# The table of every NSX alarm answered these as "해당합니다". The alarms of those features are here; what IDS detected is not read.
class Security(NamedTuple):
    label: str
    word: "re.Pattern[str]"                                # what the sentence, or `name`, calls it by
    features: "re.Pattern[str]"                            # feature_name of the alarms, as NSX's alarm catalogue has them
    not_read: str = ""                                     # what the sentence asks for beside the alarms, which this server does not read


_IDS = r"(?:ids\s*/\s*ips|idps|ids|침입\s*(?:탐지|방지|차단)?|intrusions?(?:\s*detections?)?)"
_IDS_FEATURE = r"intrusion|(?<![a-z])(?:ids|ips)(?![a-z])|idps"
_SECURITY = (
    Security("vDefend(IDS/IPS·방화벽·멀웨어 방지)", re.compile(r"(?<![\w.-])vdefend(?![a-z0-9_-])|브이\s*디펜드|v\s*디펜드", _I),
             re.compile(_IDS_FEATURE + r"|firewall|malware|service_insertion", _I)),
    Security("IDS/IPS", re.compile(rf"(?<![\w.-]){_IDS}(?![a-z0-9_-])", _I), re.compile(_IDS_FEATURE, _I)),
    Security("멀웨어 방지", re.compile(r"멀웨어|악성\s*코드|(?<![\w.-])malware(?![a-z0-9_-])", _I), re.compile(r"malware", _I)),
)
_ALARM_SAID = re.compile(r"알람|알림|경보|alarms?|alerts?", _I)
_EVENT_SAID = re.compile(r"이벤트|탐지|침입|공격|시도|건수|몇\s*건|(?<![a-z])(?:events?|intrusions?|detected)(?![a-z])", _I)
_EVENTS = "탐지된 침입·위협 이벤트는 이 도구가 읽지 않아 있었는지 답할 수 없습니다."
_STATE = "IDS/IPS·멀웨어 방지가 켜져 있는지, 정상인지는 이 도구가 읽지 않아 답할 수 없습니다."


_NOT_ONLY = re.compile(r"말고|빼고|뺀|제외|아닌|아니면|포함|다른|나머지|그\s*밖|없으면|없을|(?<![가-힣])이?외(?=\s|에|의|$)|(?:전체|모든|전부)\s*(?:nsx\s*)?(?:열린\s*)?(?:알람|알림|경보)|끄고|(?<![a-z])(?:except|excluding|without|not|other|including)(?![a-z])", _I)
_JOINED = re.compile(r"(?:(?<=알람)|(?<=알림)|(?<=경보)|(?<=이벤트)|(?<=[a-z])|(?<=탐지)|(?<=멀웨어)|(?<=\s))\s*(?:이랑|랑|와|과|하고|이나|나|및|또는|그리고|[,·+&]|(?<![a-z])(?:and|or)(?![a-z]))(?=\s|$)", _I)
_BESIDE = re.compile(r"알람|알림|경보|이벤트|(?<![a-z])(?:alarms?|alerts?|events?|nsx|show|list|me|the|and|or)(?![a-z])|탐지(?:된)?|(?:보여|알려)\s*(?:줘|주세요|줄래)요?|있(?:어|나|었어|었나|는지)요?|몇\s*건(?:이야)?|둘\s*다|모두|같이|함께|목록|좀"
                     r"|(?<![가-힣])(?:은|는|이|가|을|를|의|도|만|들)(?![가-힣])", _I)


def security_alarms(request: str) -> Optional[Security]:
    """The security feature whose alarms the sentence asks for, None where it names none or turns it down. Two of them are vDefend's."""
    text = request or ""
    found = [s for s in _SECURITY if s.word.search(text)]
    if not found or _NOT_ONLY.search(text):
        return None
    if _JOINED.search(text) or len(_ALARM_SAID.findall(text)) > 1:
        # "IDS 알람이랑 인증서 알람": another topic beside it, and the table of that feature alone would leave it out.
        rest = _JOINED.sub(" ", text)
        for s in _SECURITY:
            rest = s.word.sub(" ", rest)
        if re.search(r"[A-Za-z0-9가-힣]", _BESIDE.sub(" ", rest)):
            return None
    return (found[0] if len(found) == 1 else _SECURITY[0])._replace(
        not_read="" if _ALARM_SAID.search(text) else _EVENTS if _EVENT_SAID.search(text) else _STATE)


def no_security_alarm(of: Security, others: int, closed: bool) -> str:
    said = "NSX 알람(해결된 것 포함)" if closed else "지금 열린 NSX 알람"
    line = f"{said} {others}건 중 {of.label} 기능의 것은 0건입니다."
    if of.not_read:
        return f"{of.not_read} {line} NSX Manager 의 보안 화면에서 확인하세요."
    return f"{line} 탐지된 침입·위협 이벤트는 알람과 다른 것으로, 이 도구가 읽지 않습니다."


# ---- "esx08 nsx 상태" --------------------------------------------------------------------------------------------
_ITS_STATE = re.compile(rf"\s*(?:호스트|서버|노드)?\s*(?:의|에|에서)?\s*(?:지금|현재)?\s*nsx\s*(?:의)?\s*(?:상태|status)\s*(?:은|는|이|가|를|을)?\s*(?:어때요?|어떤가요?|어떻게\s*돼요?|괜찮(?:아|나)요?|뭐야)?{_TELL}", _I)


def state_of_node(request: str, name: str) -> bool:
    """Is the sentence only that one name's NSX state? The words "NSX 상태" took it to the managers, and a host is none."""
    text, name = request or "", (name or "").strip()
    if not name or len(text) > 120:
        return False
    at = text.lower().find(name.lower())
    return bool(_ITS_STATE.fullmatch(text if at < 0 else text[:at] + text[at + len(name):]))


# ---- "KB 문서 몇 개야?" -------------------------------------------------------------------------------------------
# About the documents held, not the remedy of the answer before it. The whole sentence, as the gateway has it (handover._COUNTS_DOCUMENTS): "관련 문서 몇 개야?" is of that answer.
_COUNTS_DOCUMENTS = re.compile(r"\s*(?:(?:지금|현재|총|전체|이\s*서버(?:가|에|의)?|가진|가지고\s*있는|보유한|있는)\s*)*(?:(?:broadcom\s*)?kb\s*(?:문서|자료)?|문서|매뉴얼|자료)\s*(?:들)?\s*(?:은|는|이|가)?\s*(?:총|전부|모두|다)?\s*"
                               r"몇\s*(?:개|편|건)\s*(?:(?:나|이나)?\s*(?:야|예요|이야|인가요?|있어요?|있나요?|돼요?|되나요?|가지고\s*있어요?))?(?:\s*(?:알려|보여)\s*(?:줘요?|주세요))?\s*[?.!~]*\s*", _I)


def counts_documents(request: str) -> bool:
    return len(request or "") <= 120 and _COUNTS_DOCUMENTS.fullmatch(request or "") is not None
