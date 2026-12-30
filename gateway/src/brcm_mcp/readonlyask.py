"""An order to change something, asked of Operations, NSX, Logs, Avi or NI: a line that nothing was changed, in front of the answer.

"critical 알림 전부 취소해줘", "seg-test 세그먼트 지워줘", "VS 꺼줘" were answered with the plain table of the thing they name (158 sweep,
12-29), and a table alone under an order reads as done. vCenter says it itself (tools.order_refused); the other products have no such line,
so the gateway puts it there. The answer under it is the product's, as it was: no row of it is given for the line (rowpick.led).

What is an order: vCenter's own reading (backends.vcenter_order_refused: VMs, hosts, networks, the power orders), and `_ORDER` for what
the other products hold -- alerts, firewall rules, segments, virtual services, certificates, passwords, logs. `_ORDER` is an allow-list of the thing (and its number
or name, "규칙 1005") right before the verb that ends the sentence. A how-to, a history, a list, "꺼진 …", "누가 껐어?", "꺼도 돼?" and an order about the answer itself ("표에서
로그는 지워줘", "차트 꺼줘") are none (docs/KOREAN-PHRASING-CHECKLIST.md).

BRCM_READ_ONLY_LINE=off: the answers as before.
"""
from __future__ import annotations

import re
from typing import Any

from . import backends, envswitch

LINE = "이 서버는 읽기 전용이라 아무것도 바꾸지 않습니다."
SHORT = "읽기 전용이라 바꾸지 않습니다."
_LONGEST = 120

_GIVE = r"(?:줘요?|주세요|주십시오|주라|줄래요?|주실래요?|주시겠\s*(?:어요|습니까)|(?:줄|주실)\s*수\s*있(?:어|나|니|을까|는지|습니까)요?)"
_DO = rf"\s*(?:(?:을|를)?\s*(?:좀\s*)?(?:(?:해|시켜)\s*{_GIVE}|부탁(?:해요?|드려요|드립니다|드릴게요|합니다)?)|(?:해라?|하세요|하십시오)(?=\s*[.!]*\s*$))"
_OFF = rf"(?:(?:꺼|지워|없애|닫아|멈춰)\s*{_GIVE}|(?:취소|해제|무시|삭제|제거|중지|종료|(?:확인|완료)\s*처리|음소거|비활성화){_DO})"
_CHANGE = rf"(?:(?:꺼|켜|지워|없애|바꿔|고쳐|만들어|내려|풀어)\s*{_GIVE}|(?:삭제|제거|생성|변경|수정|교체|갱신|재발급|연장|활성화|비활성화|초기화|재설정|리셋){_DO})"
_ADD = rf"(?:추가|등록){_DO}"
_SOME = r"(?:하나|한\s*개|\d{1,3}\s*개|새로)"
_FILL = rf"(?:\s*(?:들)?\s*(?:을|를|만|좀)?(?:\s+(?:전부|모두|다|싹|좀|다시|지금|바로|당장|빨리|즉시|그냥|{_SOME}))*\s*)"

_ALERT = r"(?:알림|알람|경보|얼럿|(?<![a-z])(?:alerts?|alarms?))"
_RULE = r"(?:(?:알림|알람|경보|방화벽|dfw|nat|보안)\s*(?:규칙|룰|정책|정의)|규칙|룰|(?<![a-z])rules?)"
_NO_COLUMN = rf"(?:{_RULE}|bgp\s*(?:이웃|네이버|피어|neighbou?r|peer))"
# A column too where it is added ("세그먼트 추가해줘" after a table of VMs): an order when one, a new one, is added.
_THING = (rf"(?:{_NO_COLUMN}|(?:보안|서비스)\s*그룹|세그먼트"
          r"|(?:nsx|방화벽|dfw|보안|(?<![a-z0-9_.-])[a-z][\w.-]*(?<![가-힣])\s)\s*정책|(?:t0|t1|tier-?[01])(?:\s*게이트웨이)?|(?<![a-z])vrf)")
# A column as well ("VIP 추가해줘", "인증서도 추가해줘"): no order when it is only added.
_PART = (r"(?:가상\s*서비스|(?<![a-z0-9_.-])(?:vs|vip)(?![a-z])|(?:서버\s*)?풀(?:\s*멤버)?|서비스\s*엔진|인증서|비밀번호|비번|암호|패스워드|라이선스(?:\s*키)?"
         r"|(?:syslog|시스로그|로그|백업|보존|알림|알람|방화벽|ntp|dns)\s*(?:서버\s*)?(?:설정|보존\s*기간|보관\s*기간|임계(?:값|치))|임계(?:값|치)|보존\s*기간)")
# "규칙 1005 삭제해줘", "DFW 규칙 1005 비활성화해줘": the number or the name of the thing behind its word, and what it is to become ("허용으로").
_ID = r"(?:\s*(?:id\s*|번호\s*)?#?(?=[a-z0-9_.-]{0,40}[\d_-])[a-z0-9][a-z0-9_.-]{0,60}(?![a-z0-9_.-])(?:\s*번)?(?:\s*(?:,|와|과|이랑|랑|하고)\s*#?\d{1,10}(?![a-z0-9_.-])(?:\s*번)?){0,9})?"
_BECOMES = r"(?:(?:허용|차단|거부|거절|allow|drop|reject|deny)\s*(?:으로|로)\s*)?"
_LOGS = r"(?:로그|(?<![a-z])logs?)"
# What a firewall is told to stop or let through, with the address or the port said: an order for a rule.
_TRAFFIC = r"(?:\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?|포트\s*\d{1,5}(?:\s*번)?|\d{1,5}\s*번?\s*포트)"
_STOP = rf"(?:(?:막아|열어)\s*{_GIVE}|(?:차단|허용){_DO})"
_VERBS = (rf"(?:{_ALERT}{_ID}{_FILL}{_OFF}|{_NO_COLUMN}{_FILL}{_ADD}|{_THING}{_ID}{_FILL}{_BECOMES}{_CHANGE}|{_PART}{_ID}{_FILL}{_CHANGE}|{_TRAFFIC}{_FILL}{_STOP}|(?:{_THING}|{_PART})\s*(?:을|를)?\s*{_SOME}\s*(?:{_ADD}|빼\s*{_GIVE})"
          rf"|{_LOGS}{_FILL}(?:(?:지워|비워|날려|없애)\s*{_GIVE}|(?:삭제|제거){_DO}))")
_ORDER = re.compile(rf"(?:\S+\s+){{0,6}}?(?:\S*[^\s가-힣a-z])?{_VERBS}\s*[.!~]*\s*", re.I)
_ENGLISH = re.compile(
    r"\s*(?:please\s+|(?:can|could|would|will)\s+you\s+(?:please\s+)?)?(?:delete|remove|create|add|disable|enable|cancel|clear(?!\s+text)|acknowledge|ack|dismiss|silence|mute|reset|change|renew|replace|turn\s+(?:off|on))"
    r"\s+(?:[\w.-]+\s+){0,5}?(?:alerts?|alarms?|(?:firewall|dfw|nat|alert)\s+(?:rules?|polic(?:y|ies))|rules?|security\s+(?:groups?|polic(?:y|ies))|segments?|bgp\s+(?:neighbou?rs?|peers?)|virtual\s+services?|vs"
    r"|pools?(?:\s+members?)?|certificates?|passwords?|licen[sc]es?(?:\s+keys?)?|logs?|syslog\s+(?:settings?|servers?))(?:\s+(?:[a-z][\w.]*[-_\d][\w.-]*|(?:id\s+)?#?\d+))?(?:\s+(?:please|now))*\s*[.!]*\s*", re.I)
# The sentence asks for a page, a history or a list, is about the answer's own form, leaves something out, or has a second ask in it.
_NOT = re.compile(r"중복|겹치|방법|절차|어떻게|(?<![가-힣])(?:왜|누가|누구|언제|안|못)(?![가-힣])|않|말고|빼고|제외|이력|내역|기록|목록|리스트|(?<!대)표(?!준)|차트|그래프|그림|보고서|리포트|정렬|기준|요약|화면|컬럼|항목|제목|필터|조건"
                  r"|답변|문장|결과|순위|알려|보여|조회|확인(?!\s*처리)|찾아|[?;]|(?<!\d),|,(?!\s*#?\d)|(?<![a-z])(?:how|why|who|when|list|show|table|chart|column|report|filter)(?![a-z])", re.I)
# "호스트 추가해줘", "esx09 추가해줘" after a table add to the table. vCenter reads them its own way; here only what is added to something, or one of it.
_ADDED = re.compile(rf"추가{_DO}\s*[.!~]*\s*$", re.I)
_ADDED_TO_IT = re.compile(rf"에(?:다|다가)?\s|(?<![가-힣]){_SOME}(?![가-힣])|(?<![가-힣])새(?:로운)?\s|\d\s*대")
_A_SERVICE = re.compile(r"(?<![a-z])vs(?![a-z])", re.I)
_POLITE_ASK = re.compile(rf"{_GIVE}\s*\?\s*$")
_NAME_LAST = re.compile(rf"(?P<order>.*{_GIVE})\s+(?P<name>(?=[\w.-]*\d)[a-z][\w.-]*)\s*[.!]*\s*", re.I)


def enabled() -> bool:
    return envswitch.on("BRCM_READ_ONLY_LINE")


def line(request: str, name: str = "", product: str = "ops") -> str:
    """The line in front of the answer of `product` to an order, or ""."""
    text = " ".join((request or "").split())
    if not enabled() or not text or len(text) > _LONGEST:
        return ""
    if _POLITE_ASK.search(text):
        text = text.rstrip(" ?")                          # "꺼줄래?", "지워줄 수 있어?" order it all the same
    if _NOT.search(text):
        return ""
    if _ORDER.fullmatch(text) or _ENGLISH.fullmatch(text):
        return LINE
    last = _NAME_LAST.fullmatch(text)
    if _ADDED.search(text) and not _ADDED_TO_IT.search(text):
        return ""
    refused = backends.vcenter_order_refused(f"{last.group('name')} {last.group('order')}" if last else text, name)
    # "web-vs 꺼줘": a virtual service is disabled, and vCenter's line for a name is about its power.
    return LINE if refused and (product != "ops" or _A_SERVICE.search(text)) else refused


def says_so(payload: Any) -> bool:
    """Whether the product's answer opens with it already. The opening only: a log line further down may say "읽기 전용" too."""
    return any(re.search(r"읽기\s*전용(?:이|입)|read-only", str(payload.get(k) or "")[:300], re.I) for k in ("reply", "suggested_reply", "headline"))
