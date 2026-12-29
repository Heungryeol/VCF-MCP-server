"""종류 목록으로 떨어지기 직전에, 다른 제품의 질문과 대상 없는 지시어를 거른다(#1134).
Just before a sentence falls to the bare kind list: another product's question, and a pointer with no object (#1134).

B 의 12-21 v1.1 스위프(158, 660문)에서 어느 전용 경로에도 걸리지 않은 24문이 `getResources` 종류 목록(이름·건강·상태)으로
떨어졌다. "Avi 컨트롤러 클러스터 상태" 가 vSphere 클러스터 ks-mgmt-cl01 GREEN 한 줄로, "이 VM 통신 중에 443 포트만" 이 VM 126개 중
10개로, "syslog 수집 안 되는 호스트 있어?" 가 호스트 4대 GREEN 으로 나갔다 -- 묻지 않은 객체의 초록 표다(규칙 1).
In B's 12-21 sweep 24 sentences no dedicated route took fell to the getResources kind list: an Avi controller question became
a vSphere cluster in GREEN, a VM flow question 10 of 126 VMs, a syslog question 4 hosts in GREEN -- green rows nobody asked for.

왜 topics.TOPICS(모든 경로 앞의 게이트)가 아니라 여기인가: 로그·포트·네트워크 낱말은 Operations 가 답하는 문장에도 있다
("vCenter 로그 파티션 사용률", "esx08 네트워크 사용률", "네트워크 알림 보여줘" -- A 의 #1134 의견 3). 앞의 게이트에 두면 그 문장들이
답을 잃는다(topics.ENCRYPTION 이 같은 이유로 비밀번호 표 자리에서만 본다). 여기까지 온 문장은 main 에서 종류 목록이 답이었으므로,
바뀌는 것은 그 목록뿐이다.
Why here and not in topics.TOPICS (the gate before every route): log, port and network words also sit in sentences Operations
answers (A's opinion 3 on #1134). At the gate they would lose those answers (topics.ENCRYPTION is checked late for the same
reason). A sentence that reaches this point got the kind list on main, so the list is all that changes.
"""
from __future__ import annotations

import re
from typing import Optional

from .topics import Topic

_NO_ROUTE = "이 Operations 서버(ops_query)에는 이 질문을 읽는 경로가 없습니다(no route in this server)."

# 게이트웨이는 owner 를 handover.owner_tool 로 읽는다: "VCF Operations for Logs" -> logs_query, "NSX" -> nsx_query,
# "VCF Operations for Networks"·"NSX Advanced …" -> 넘기지 않음(거절 문장이 그대로 답). 소유자 글을 바꾸면 그 넘김도 바뀐다.
# The gateway reads the owner through handover.owner_tool: Logs -> logs_query, NSX -> nsx_query, Networks and NSX Advanced
# -> no hand-over (the refusal is the answer). Changing an owner text changes that hand-over.
LOGS = Topic(key="logs", words=[], owner="VCF Operations for Logs", second=_NO_ROUTE)
NETWORK_FLOWS = Topic(key="network_flows", words=[], owner="VCF Operations for Networks (Network Insight)",
                      second="흐름·포트·통신 상대와 Network Insight 의 문제는 " + _NO_ROUTE)
AVI = Topic(key="avi", words=[], owner="NSX Advanced Load Balancer (Avi) 컨트롤러",
            second="Avi 컨트롤러·가상 서비스·서비스 엔진은 " + _NO_ROUTE)
SECURITY_GROUP = Topic(key="security_group", words=[], owner="NSX", second="보안 그룹은 " + _NO_ROUTE)

# 낱말 바로 뒤의 부정·제외("로그 말고 VM 목록", "syslog 빼고") -- 그 제품을 묻는 문장이 아니다(점검표 1꼴).
# A negation right after the word ("…말고", "…빼고") does not ask about that product (checklist shape 1).
# 낱말과 제외 꼴 사이에 묻는 말의 머리(상태·목록·수집·정보 …, 허용 목록)만 있어도 같다: "Avi 상태 말고 VM 상태"·"로그 수집 말고 VM
# 상태" 는 그 제품을 물리친 문장이다(#1134 F-1). 머리를 건너는 것은 물리치는 말(말고·빼고·except·other than)만이다 -- 제외·없이·아닌은
# 머리 자신의 상태를 말하는 꼴이 있어("로그 수집 제외 호스트", "로그 수집 없이 운영되는 호스트") 건너면 로그 질문이 전체 목록이 됐다
# (#1153 QA P2-5). 다른 말이 끼면("Avi 가상 서비스 중 비활성 빼고") 그 제품의 질문 그대로다.
# Only the head of what is asked (an allow-list) between the word and the exclusion is the same: "Avi 상태 말고 VM 상태"
# turns the product down (#1134 F-1). Only words that turn a subject down cross the head: 제외/없이/아닌 also state the
# head's own condition ("로그 수집 제외 호스트"), and crossing it made that log question the whole list (#1153 QA P2-5). With
# any other word between, the sentence stays the product's question.
_HEAD = (r"(?:\s*(?:은|는|을|를|이|가|의)?\s*(?:상태|목록|리스트|수집|정보|상세|현황|조회|건강|states?|status|list|health|info"
         r"|details?)(?![a-z]))")
_NOT = (r"(?!\s*(?:은|는|을|를|이|가)?\s*(?:말고|빼고|제외|없이|아닌|아니라|except|other\s+than)"
        r"|" + _HEAD + r"+\s*(?:은|는|을|를|이|가)?\s*(?:말고|빼고|except|other\s+than))")

# "로그인·로그아웃" 은 로그가 아니다. 감사(audit) 로그는 Operations 자신의 기록일 수 있어 넣지 않는다. 한국어 낱말의 첫머리에서만 --
# "카탈로그"·"블로그"·"프로그램" 안에도 "로그" 가 있다(이 브랜치의 코퍼스 대조에서 "카탈로그 매칭 규칙" 이 Logs 로 갔다). 붙여 쓴 "에러로그" 는
# 받지 않는다(main 의 목록 그대로).
# "로그인"/"로그아웃" are no log; an audit log may be Operations' own record. Only at the head of a Korean word: "카탈로그",
# "블로그", "프로그램" hold it too (the corpus run sent "카탈로그 매칭 규칙" to Logs). A glued "에러로그" is left to main.
# 영어 제품 낱말은 이름 토큰 밖에서만: 영숫자·하이픈·밑줄·점이 붙은 "ks-ni-01", "avi-se-01", "ks-alb-se-01", "ks-logs-01" 은
# 객체 이름이다(#1141 QA R3, 점검표 8꼴). / English product words only outside a name token: "ks-ni-01", "avi-se-01" are names.
_OUT = r"(?<![a-z0-9_.\-])"
_END = r"(?![a-z0-9_\-]|\.[a-z0-9])"
_LOGS = re.compile(r"(?:(?<![가-힣])로그(?!인|아웃|온|램)|" + _OUT + r"(?:syslog|logs?|log\s*insight)" + _END + ")" + _NOT, re.I)
_AUDIT = re.compile(r"감사|(?<![a-z])audit", re.I)
# 흐름(flow)·통신·포트 번호·Network Insight. 맨 "흐름" 은 넣지 않는다 -- "CPU 사용률 흐름" 은 추이다(점검표 6꼴).
# 맨 "포트" 도 아니다 -- "포트그룹", "esx08 포트 상태"(물리 NIC). 포트는 번호와 붙을 때만.
# Flow, 통신, a port NUMBER, Network Insight. Not a bare "흐름" (a trend, shape 6) nor a bare "포트" (portgroup, pNIC).
# "통신" 은 통신 자체를 묻는 꼴만 -- 뒤에 조사·묻는 말·통신의 명사(상대·내역·량)가 오거나, 앞이 "주고받은" 일 때. "통신 장비 VM 목록" 의
# "통신" 은 장비를 꾸미는 말이다(#1141 QA R3, 점검표 6꼴). 포트 번호는 개수(개·대·건·%) 앞이 아닐 때만 -- "포트 10개 이상인 포트그룹" 은
# 포트 번호가 아니다. / "통신" only when the traffic itself is asked (a particle, an asking word or a traffic noun after it, or
# "주고받은" before it): in "통신 장비 VM 목록" it qualifies equipment. A port number is no count: "포트 10개 이상인 포트그룹".
_TRAFFIC = (r"(?:주고\s*받은)\s*통신"
            r"|통신(?=\s*(?:은|는|이|가|을|를|만|중|상대|흐름|내역|기록|량|보여|있|했|한|하|돼|되|[?.!]|$))")
_NO_COUNT = r"(?![\d,]*\s*(?:개|대|건|%|or\s+more|\+))"
_FLOWS = re.compile(
    r"(?:network\s*insight|operations\s*for\s*networks|" + _OUT + r"(?:ni|vrni)" + _END
    + r"|" + _TRAFFIC + r"|(?:트래픽|네트워크)\s*흐름|" + _OUT + r"flows?" + _END
    + r"|포트\s*(?:번호\s*)?\d{2,5}" + _NO_COUNT + r"|(?<!\d)\d{2,5}\s*번?\s*포트(?!\s*그룹)|" + _OUT + r"ports?\s*\d{2,5}" + _NO_COUNT
    # "<대상> 하고/와 연결 돼?" -- 두 객체 사이의 도달성. 맨 "연결" 은 아니다("esx08 연결 상태" 는 vCenter 연결).
    # Reachability between two objects; a bare "연결" is not ("esx08 연결 상태" is the vCenter connection).
    + r"|(?:하고|이랑|랑|와|과)\s*연결\s*(?:돼|되|됐|가능))" + _NOT,
    re.I)
# 제외 꼴(말고·빼고·제외·아니라 …)이 바로 뒤에 오면 그 제품을 묻는 문장이 아니다 -- 로그만 막던 1회차는 "Avi 말고 VM 상태",
# "보안 그룹 말고 VM 상태" 를 그 제품으로 넘겼다(#1141 Codex P2, 점검표 1꼴). 네 낱말 모두 같은 _NOT.
# An exclusion right after the word is not a question about that product: only the log words had it, and "Avi 말고 VM
# 상태" went to Avi (#1141 Codex P2, shape 1). All four subjects share _NOT.
_AVI = re.compile(r"(?:" + _OUT + r"avi" + _END + r"|nsx\s*advanced\s*load(?:\s*balancer)?|" + _OUT + r"alb" + _END
                  + r"|가상\s*서비스|virtual\s*services?|서비스\s*엔진|service\s*engines?)" + _NOT, re.I)
_SECURITY_GROUP = re.compile(r"(?:보안\s*그룹|security\s*groups?)" + _NOT, re.I)


def owner_topic(request: str) -> Optional[Topic]:
    """The other product's subject a sentence on its way to the kind list asks about, or None.

    Only for the spot just before the kind list: the subject words are not safe at the topic gate (module docstring)."""
    text = request or ""
    for topic, rx in ((AVI, _AVI), (NETWORK_FLOWS, _FLOWS), (SECURITY_GROUP, _SECURITY_GROUP)):
        if rx.search(text):
            return topic
    if _LOGS.search(text) and not _AUDIT.search(text):
        return LOGS
    return None


# 대상 없는 지시어 "이 VM", "그 호스트", "this host" -- 종류 전체 목록은 그 하나의 답이 아니다. Ops 에는 대화 원장의 지시 대상을
# 읽는 길이 없다(원장의 object 묶음은 vCenter 몫, CLAUDE.md W-779 4단계). 모델이 name 인자를 채워 부르면 이 이름 없는 블록에
# 오지 않을 뿐이다(#1141 QA R4 -- 이전 주석은 게이트웨이가 원장에서 name 을 채운다고 잘못 적었다).
# A pointer with no object ("이 VM", "this host"): the whole kind list does not answer for that one. Ops has no way to read
# the conversation ledger's object (that group is vCenter's, CLAUDE.md W-779 step 4); only a call where the model fills
# `name` skips this name-less block (#1141 QA R4: the old comment said the gateway fills it from the ledger).
_KIND = r"(?:vm|가상\s*머신|호스트|host|클러스터|cluster|데이터\s*스토어|datastore|포트\s*그룹|portgroup)"
_POINTER = re.compile(r"(?:^|(?<=[\s,(\"']))(?:이|그|저|해당)\s*" + _KIND + r"(?![a-z])"
                      r"|(?<![a-z])(?:this|that)\s+" + _KIND + r"(?![a-z])", re.I)
# "VM 정보", "호스트 상세 보여줘" -- 종류와 정보·상세 낱말과 묻는 말뿐인 문장(허용 꼴, 전체 일치). 꼬리가 붙으면 main 그대로.
# "VM 정보", "호스트 상세 보여줘": only the kind, an info word and asking words (an allow-listed whole sentence).
_INFO_ONLY = re.compile(r"\s*" + _KIND + r"s?\s*(?:의\s*)?(?:상세\s*)?(?:정보|상세|details?|info(?:rmation)?)"
                        r"\s*(?:좀\s*)?(?:알려\s*(?:줘|주세요|줄래)|보여\s*(?:줘|주세요|줄래)|please)?\s*[?.!]*\s*", re.I)


# 이름 바로 뒤의 띄어 쓴 "이" 는 주격 조사다: "esx08 이 VM 몇 개 돌려?", "web-01 이 VM 맞아?"(#1141 QA R2, 점검표 3꼴).
# A spaced "이" right after a name token is the subject particle, not "this" (#1141 QA R2, shape 3).
_NAME_BEFORE = re.compile(r"[A-Za-z0-9_.\-)]\s*$")


def _points(text: str) -> bool:
    for m in _POINTER.finditer(text):
        if m.group(0).lstrip().startswith("이") and _NAME_BEFORE.search(text[:m.start()]):
            continue
        return True
    return False


def needs_an_object(request: str) -> bool:
    """A name-less sentence that points at one object ("이 VM …") or asks a kind's details ("VM 정보") -- ask which one."""
    text = request or ""
    return bool(_points(text) or _INFO_ONLY.fullmatch(text))
