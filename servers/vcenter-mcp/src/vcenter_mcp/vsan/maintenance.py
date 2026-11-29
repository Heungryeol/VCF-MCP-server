"""Is a sentence vSAN's maintenance-mode pre-check question?

vcenter_query answers it here (moved from the separate vsan-mcp module,
2026-10-15, so the model needs no extra tool). The gateway decides the same
way for questions the model sent to ops_query/nsx_query and hands them to
vcenter_query. The products cannot import the gateway, so this is a copy of
gateway/src/brcm_mcp/handover.py's block, and test_gateway checks that every
pattern and function is the same.
"""
from __future__ import annotations

import re

_MAINT = re.compile(r"유지\s*보수|maintenance|메인터넌스|\bmm\b")
# Data movement itself: the pre-check's own question.
_MAINT_DATA = re.compile(r"이동량|데이터\s*이동|데이터[^.?!]{0,8}옮|옮길\s*데이터|evacuat|data\s*(?:to\s*)?move"
                         r"|data\s*migration|사전\s*점검|pre-?check")
# Duration / impact / capacity only count with a vSAN or data word: "NSX Edge 유지보수
# 영향", "vMotion 소요 시간" are not vSAN pre-checks (QA 2026-10-15).
_MAINT_SOFT = re.compile(r"소요\s*시간|얼마나\s*걸|영향|impact|how\s+(?:long|much)|남는\s*용량|용량\s*충분|옮[기겨길]"
                         r"|접근\s*불가|inaccessible|정책\s*위반|non-?compliant|resync|재동기화")
# "괜찮아?" alone is about the host or its VMs; only with a vSAN or data word is it the pre-check.
_MAINT_OK = re.compile(r"괜찮")
_MAINT_STORAGE = re.compile(r"vsan|데이터|data|스토리지|storage|객체|object")
# The state of a maintenance already under way ("resync 끝났어?", "진행 상황", "후 남은
# 데이터") is a question for Operations, not an entry pre-check (QA round 3).
_MAINT_NOW = re.compile(r"끝났|끝나고|진행|상황|상태|남은|나오면|(?:^|\s)후(?:\s|$|에)|\bafter\b|\bstatus\b|\bprogress\b")
_MAINT_VSAN = re.compile(_MAINT_STORAGE.pattern + r"|esx[\w.-]*\d|호스트|\bhost")
# Never the pre-check: other products, upgrades, how-to and documents, leaving
# maintenance, vMotion; since the full review (2026-10-15) also logs, causes,
# past tasks ("얼마나 걸렸어", "task 이력"), vLCM remediation and an explanation
# of the data-migration options. Narrow on purpose: a bare "vCenter" or "how
# much" is how operators ask for the pre-check itself, and "넣어도 실패할까?" is a
# pre-check question (QA re-check: failure words must not be here).
# vLCM image/compliance checks and HCX migration are not it either (QA V1).
# English words take boundaries: "how" must not drop "show data to move".
_MAINT_NOT = re.compile(r"nsx|\bedge\b|엣지|매니저|\bmanager\b|업그레이드|upgrade|패치|\bpatch"
                        r"|방법|절차|\bhow\s+to\b|\bkb\b|문서|해제|\bexit\b|에서\s*나오|빠져\s*나오"
                        r"|vmotion|일정|\bschedule\b|이미지|\bimage|compliance|규정\s*준수|hcx"
                        r"|로그|\blogs?\b|원인|걸렸|이력|\bhistory\b|\btask\b|vlcm|remediation|sddc"
                        r"|옵션[^.?!]*차이|차이[^.?!]*설명|(?:ensure\s*accessibility|full\s*data\s*migration)[^.?!]*차이"
                        r"|옵션\s*(?:은|이|들)?\s*(?:뭐|무엇|종류|의미)|무슨\s*(?:뜻|의미)|뜻이\s*뭐|의미(?:가|는)?\s*뭐")
# Tense, not more words (BACKLOG #42, QA round 3): a pre-check asks what WOULD
# happen ("넣으면", "넣어도 실패할까"); a past or running fault ("실패했어",
# "65% 에서 안 넘어가", "데이터 이동 중 에러", "어제 … 얼마였어") is a question
# about what happened, even with data-movement words in it.
# A finished or running event outranks every conditional: "진입 시 실패했어",
# "넣을 때 에러 났어", "들어가면 계속 65% 에서 멈춰" are reports (QA round 4).
_MAINT_PAST = re.compile(r"했어|했는데|했었|였어|였는데|났어|났는데|멈췄|멈춰|하던데|되던데|안\s*넘어|계속"
                         r"|중\s*(?:에러|오류)|\bfailed\b|\bstuck\b|\bwas\b")
# Weaker: a time in the past or a fault word decides only without a conditional
# ("어제 교체한 esx08 넣으면 데이터 이동량", "넣어도 실패할까?").
_MAINT_EARLIER = re.compile(r"어제|어젯밤|yesterday|걸린")
_MAINT_IF = re.compile(r"넣으면|넣어도|들어가면|들어가도|넣을\s*때|할까|될까|되나|되나요|가능해|진입\s*(?:시|전)|전에"
                       r"|없이|\bif\b|\bputting\b|\bwould\b|\bwhat\s+happens\b")
_MAINT_FAULT = re.compile(r"실패|오류|에러|\berror|\bfail")
# "Which hosts are in maintenance" is a list question, unless it also asks for data movement.
_MAINT_LIST = re.compile(r"목록|\blist\b|인\s*호스트")
# Compute, not vSAN data: HA, DRS, CPU/memory, where the VMs go. These lose to a
# data-movement word ("VM 데이터 이동량" is still the pre-check).
# Lookarounds, not \b: Korean particles are \w ("VM이", "HA가", QA re-check).
_MAINT_COMPUTE = re.compile(r"(?<![a-z0-9])(?:vms?|ha|cpu)(?![a-z0-9])|가상\s*머신|drs|메모리|memory|어디로"
                            r"|operations|오퍼레이션")


# What already happened ("지난주 데이터 이동량", "이동 기록") is Operations' history,
# and a datastore without a data-movement word is the datastore's own question
# ("유지보수 넣으면 NFS 데이터스토어 괜찮아?"). Here, not only on vcenter_query, so the
# gateway never hands vcenter_query a sentence it would not run (QA W1).
_MAINT_HISTORY = re.compile(r"이력|기록|지난\s*(?:주|달|번|\d)|history")
_MAINT_DSTORE = re.compile(r"datastore|데이터\s*스토어")


def asks_for_maintenance_precheck(request: str) -> bool:
    """A question about entering maintenance mode that vSAN's pre-check answers."""
    low = (request or "").lower()
    if not _MAINT.search(low) or _MAINT_NOT.search(low) or _MAINT_HISTORY.search(low):
        return False
    if _MAINT_DSTORE.search(low) and not _MAINT_DATA.search(low):
        return False
    if _MAINT_PAST.search(low):
        return False
    if (_MAINT_EARLIER.search(low) or _MAINT_FAULT.search(low)) and not _MAINT_IF.search(low):
        return False
    if _MAINT_DATA.search(low):
        return True
    if _MAINT_LIST.search(low) or _MAINT_NOW.search(low) or _MAINT_COMPUTE.search(low):
        return False
    if _MAINT_SOFT.search(low) and _MAINT_VSAN.search(low):
        return True
    return bool(_MAINT_OK.search(low) and _MAINT_STORAGE.search(low))


# --- vcenter_query only (not in the gateway copy) ---------------------------------
# On vcenter_query every vCenter question passes here, so without a
# maintenance word only an explicit vSAN request counts: vSAN or resync named,
# or "data migration pre-check" itself, with a host. "datastore pre-check",
# "evacuate 해줘", Storage vMotion and history questions are vCenter's own
# (QA V1, 2026-10-15: the vsan_query-era rule ran a check for them).
_VC_EXPLICIT = re.compile(r"(?<![a-z0-9])vsan(?![a-z])|resync|재동기화|data\s*migration"
                          r"|데이터\s*(?:이동|마이그레이션)\s*사전\s*점검")
_VC_HOST = re.compile(r"esx[\w.-]*\d|호스트|\bhost|(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])")
_VC_NOT = re.compile(r"datastore|데이터\s*스토어|evacuat|storage\s*vmotion|svmotion|vmnic|\bnic\b|vlcm")


def asks_for_precheck_on_vcenter(request: str) -> bool:
    """Asked of vcenter_query itself. The maintenance-mode question decides as
    the gateway does; without the word 유지보수 only an explicit vSAN request
    with a host runs the check ("esx08 vSAN 데이터 이동량", "esx08 data
    migration pre-check 돌려줘"), unless a rule above says it is a state, a
    list, a report of the past or another subject."""
    low = (request or "").lower()
    if _MAINT_HISTORY.search(low) or (_VC_NOT.search(low) and not _MAINT.search(low)):
        return False
    if asks_for_maintenance_precheck(request):
        return True
    if not (_VC_EXPLICIT.search(low) and _VC_HOST.search(low)):
        return False
    if _MAINT_NOT.search(low) or _MAINT_PAST.search(low) or _MAINT_LIST.search(low):
        return False
    if (_MAINT_EARLIER.search(low) or _MAINT_FAULT.search(low)) and not _MAINT_IF.search(low):
        return False
    if re.search(r"사전\s*점검|pre-?check", low):
        return True                      # asked for by name: wins over the resync words below
    if _MAINT_NOW.search(low) or _VSAN_NOW.search(low):
        return False
    return bool(_MAINT_DATA.search(low))


# Without a maintenance word, data moving NOW is resync ("vSAN 재동기화 데이터
# 이동량", "데이터 이동 중인 객체 수"): a state question (QA round 3).
_VSAN_NOW = re.compile(r"재동기화|resync|되고\s*있|중인")
